/* `?v=` on the SPECIFIER -- see the note in artist.book-gigs.js. The
 * number must match every other importer of this module, which
 * `tests/test_module_imports_are_versioned.py` sweeps for. This file
 * is the one the hand-written list of importers missed. */
import { apiGet, apiPost } from "./api.js?v=2";

// Jul 2026 full-site audit fix: HTML-escape helper for stored XSS prevention.
// Venue/artist names come from user input and get interpolated into innerHTML
// throughout this file. Without escaping, a venue named `<img src=x onerror=...>`
// runs on every artist's discovery view.
function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

document.addEventListener("DOMContentLoaded", async () => {
  const params = new URLSearchParams(window.location.search);
  let artistId = params.get("artist_id");

  // 2026-11-19: this page used to alert "No artist selected" and bounce to
  // the profile whenever `?artist_id=` was absent -- which is every
  // bookmark of it, and was every link to it until today.
  //
  // So resolve the caller's own act when the parameter is missing, but
  // ONLY when there is exactly one: every Request Preferred on this page
  // is sent AS the artist id, so defaulting between several would let
  // someone ask on behalf of the wrong band. The dropdown offers one
  // entry per act for that reason.
  if (!artistId) {
    try {
      const me = await apiGet("/api/me");
      const mine = (me && me.artists) || [];
      if (mine.length === 1) {
        artistId = String(mine[0].id);
      } else if (mine.length > 1) {
        alert("Choose which act is looking — pick one under Find Venues in the menu.");
        window.location.href = "/app/user-profile.html";
        return;
      }
    } catch (e) {
      console.error("venue discovery: could not resolve the viewer's artist", e);
    }
  }

  if (!artistId) {
    alert("No artist selected");
    window.location.href = "/app/user-profile.html";
    return;
  }

  let allVenues = [];
  let preferredVenues = [];
  // The one-of-N chip variable is retired (2026-11-19): the amenity
  // buttons are independent, so each is read from its own data-active
  // rather than from one shared "which chip is picked" variable.
  let searchTerm = "";
  // `stateFilter` retired 2026-11-19: the state travels to the server
  // with the city, as the pair the autocomplete produced.

  // 2026-09-29: populate the state filter from the shared us-states.js
  // list. It used to be four hard-coded options in the HTML, so venues
  // in the other 46 states could not be filtered by state at all.

  /** The act's own city, used as the opening search.
   *
   *  2026-11-19, the owner: *"make sure we default to the artist city for
   *  City, autofilled in and sorted."* An artist looking for somewhere to
   *  play starts where they live; a blank box returns nothing now, so an
   *  empty first screen would read as a broken page.
   */
  async function seedCityFromArtist() {
    const cityEl = document.getElementById("cityInput");
    if (!cityEl || cityEl.value.trim()) return;      // never overwrite typing
    try {
      const a = await apiGet(`/api/artists/${artistId}`);
      if (a && a.city) {
        cityEl.value = a.city;
        const st = document.getElementById("stateSelect");
        if (st && a.state) st.value = a.state;
      }
    } catch (e) {
      console.warn("venue search: could not read the act's city", e);
    }
  }

  // Load data
  async function loadVenues() {
    try {
      const city = (document.getElementById("cityInput") || {}).value || "";
      const st = (document.getElementById("stateSelect") || {}).value || "";
      const radius = (document.getElementById("radiusSelect") || {}).value || "20";

      // 2026-11-19: a blank city returns nothing, by design. The server
      // enforces it too -- this is the half that explains it, because an
      // empty list with no message is indistinguishable from a failure.
      if (!city.trim()) {
        allVenues = [];
        preferredVenues = [];
        updateStats();
        renderVenues();
        return;
      }

      allVenues = await apiGet("/api/venues/public?city="
        + encodeURIComponent(city.trim())
        + "&state=" + encodeURIComponent(st.trim())
        + "&radius=" + encodeURIComponent(radius));
      preferredVenues = await apiGet(`/api/artist/preferred-venues?artist_id=${artistId}`);
      updateStats();
      renderVenues();
    } catch (e) {
      console.error("Failed to load venues:", e);
    }
  }

  function updateStats() {
    const approved = preferredVenues.filter(v => v.status === "approved").length;
    const pending = preferredVenues.filter(v => v.status === "pending").length;
    
    document.getElementById("totalVenues").textContent = allVenues.length;
    document.getElementById("approvedVenues").textContent = approved;
    document.getElementById("pendingVenues").textContent = pending;
  }

  function getPreferredStatus(venueId) {
    const pref = preferredVenues.find(v => v.venue_id === venueId);
    return pref ? pref.status : null;
  }

  function filterVenues() {
    let filtered = allVenues;

    // Search filter
    if (searchTerm) {
      filtered = filtered.filter(v => 
        v.venue_name.toLowerCase().includes(searchTerm.toLowerCase())
      );
    }

    // City and state are no longer filtered here: the server returns only
    // venues within the radius of the searched city, so a second local
    // pass on `v.city` would drop the neighbouring towns the radius
    // exists to include (2026-11-19).

    // 2026-11-19: the amenity buttons are INDEPENDENT now, which is what
    // *"make these multi selectable, not just one as currently"* asked
    // for -- and it came free with the Search Gigs rows, whose
    // `.amenity-toggle` buttons have always worked this way. The chips
    // they replaced were one-of-N: picking Lighting silently dropped
    // Has Stage.
    const _on = (id) => {
      const el = document.getElementById(id);
      return !!el && el.getAttribute("data-active") === "true";
    };
    if (_on("hasStage")) filtered = filtered.filter(v => v.has_stage);
    if (_on("hasSoundEquipment")) filtered = filtered.filter(v => v.has_sound_equipment);
    if (_on("hasLighting")) filtered = filtered.filter(v => v.has_lighting);

    // Minimum pay, which came along with Row 2. A venue's typical pay is
    // one of the few numbers on these cards, so it is worth filtering on.
    // A venue that has not set one is kept: "unknown" is not "too low",
    // and dropping them would hide most of the catalog on any value
    // above zero.
    const _minPay = parseFloat((document.getElementById("minPay") || {}).value || "0") || 0;
    if (_minPay > 0) {
      filtered = filtered.filter(v => {
        const d = Number(v.default_pay_dollars);
        if (!d && d !== 0) return true;        // never stated
        const pay = d + (Number(v.default_pay_cents) || 0) / 100;
        return pay === 0 ? true : pay >= _minPay;
      });
    }

    return filtered;
  }

  function renderVenues() {
    const container = document.getElementById("venuesList");
    const filtered = filterVenues();

    if (filtered.length === 0) {
      const city = (document.getElementById("cityInput") || {}).value || "";
      // Say which of the two empty states this is. "No venues found" on a
      // page that has not been given a city reads as "there are none".
      container.innerHTML = city.trim()
        ? `<div class="no-results"><strong>No venues within that radius of
             ${esc(city.trim())}.</strong><br>Try a wider radius, or a
             nearby city.</div>`
        : `<div class="no-results"><strong>Enter a city to find venues.</strong><br>
             Venues are searched by city, so there is nothing to show yet.</div>`;
      return;
    }

    container.innerHTML = filtered.map(venue => {
      const status = getPreferredStatus(venue.id);
      const location = [venue.city, venue.state].filter(Boolean).join(", ") || "Location not set";
      
      let statusBadge = "";
      let actionButton = "";

      // 2026-11-19, the owner: *"What does button 'Approved' mean? artist
      // is Preferred? if so, say that."* It does, so it says so. The badge
      // named the row's status field, which meant something only if you
      // already knew the table.
      if (status === "approved") {
        statusBadge = `<span class="status-badge status-approved">✓ Preferred</span>`;
        // *"'View Gigs' button, this takes me to the calendar page, but is
        // misleading since I would think it would only show me this
        // venues gigs, but it shows my full calendar."* Now it does what
        // it says: the calendar opens filtered to this venue.
        actionButton = `<button class="btn primary small" onclick="window.location.href='/app/artist-book-gigs.html?artist_id=${artistId}&venue_id=${venue.id}'">View Their Gigs</button>`;
      } else if (status === "pending") {
        statusBadge = `<span class="status-badge status-pending">⏳ Pending</span>`;
        actionButton = `<button class="btn ghost small" disabled>Request Sent</button>`;
      } else {
        statusBadge = `<span class="status-badge status-none">Not Preferred</span>`;
        // 2026-11-19, the owner: *"Gig Details 'Ask Venue for Preferred
        // Status', use this same button on the Find Venue Page."* Same
        // words as the gig modal's button (artist.book-gigs.js), so the
        // two places that do the same thing say the same thing.
        actionButton = `<button class="btn primary small" onclick="requestPreferred(${venue.id}, ${artistId})">Ask Venue for Preferred Status</button>`;
      }

      // *"the last line with Stage, pay, capacity...i'm ok with this but
      // make it more useful, don't like the icons, just list them: Pay:
      // $150.00  Stage: No etc..."*
      //
      // Labelled values, and every one stated either way. The old row only
      // PUSHED a feature when the venue HAD it, so "no stage" and "never
      // filled it in" looked identical -- an artist could not tell them
      // apart. A plain "Stage: No" is the answer they needed.
      const yn = (v) => (v === 1 || v === true) ? "Yes" : "No";
      const fact = (label, value) =>
        `<span class="detail-item"><span class="detail-label">${label}:</span> ${esc(String(value))}</span>`;

      const pay = venue.default_pay_dollars
        ? `$${venue.default_pay_dollars}.${(venue.default_pay_cents || 0).toString().padStart(2, '0')}`
        : "Varies";

      // 2026-11-19, the owner: *"put all of these on one line now...put
      // Capacity right after Pay....Pay: $150.00 Stage: Yes Sound: No
      // Lighting: No Engineer: No Capacity: 75"*
      //
      // So: the two numbers an artist weighs first (what it pays, how
      // many it holds), then the four yes/nos. Capacity is stated either
      // way like the rest -- a venue that has not said is a different
      // answer from a small room, and the old row simply omitted it.
      const features = [
        fact("Pay", pay),
        fact("Capacity", venue.venue_size || "Not set"),
        fact("Stage", yn(venue.has_stage)),
        fact("Sound", yn(venue.has_sound_equipment)),
        fact("Lighting", yn(venue.has_lighting)),
        fact("Engineer", yn(venue.has_sound_engineer)),
      ];

      return `
        <div class="venue-card">
          <div class="venue-header">
            <div>
              <div class="venue-name">
                <a href="/app/venue-profile.html?venue_id=${venue.id}" target="_blank" style="color: inherit; text-decoration: none;">
                  ${esc(venue.venue_name)}
                </a>
              </div>
              <div class="venue-location">${esc(location)}</div>
            </div>
            <div style="display: flex; gap: 8px; align-items: center;">
              ${statusBadge}
              ${actionButton}
            </div>
          </div>

          <!-- The description is gone (2026-11-19): *"the Description for
               each venue is bright white, just remove this all together,
               no need for this line."* It was colored with
               --text-secondary, a token nothing defines, so it fell back
               to full brightness and dominated the card. The room's own
               description belongs on the profile this card links to. -->
          <div class="venue-details">
            ${features.join('')}
          </div>
        </div>
      `;
    }).join("");
  }

  // Request preferred status
  window.requestPreferred = async (venueId, artistId) => {
    try {
      // Same optional note as the calendar flow (see artist.book-gigs.js).
      let requestNote = '';
      if (typeof window.askForPreferredNote === 'function') {
        const answer = await window.askForPreferredNote();
        if (answer === null) return;      // backed out
        requestNote = answer;
      }
      await apiPost(`/api/venues/${venueId}/preferred/request?artist_id=${artistId}`,
                    { request_note: requestNote });
      await loadVenues(); // Reload to update status
      showNotification("Request sent successfully!");
    } catch (e) {
      alert("Failed to send request: " + e.message);
    }
  };

  function showNotification(message) {
    const notification = document.createElement("div");
    notification.style.cssText = `
      position: fixed;
      top: 80px;
      right: 20px;
      background: var(--accent-cyan);
      color: #000;
      padding: 16px 24px;
      border-radius: 8px;
      font-weight: 600;
      z-index: 10000;
      animation: slideIn 0.3s ease;
    `;
    notification.textContent = message;
    document.body.appendChild(notification);

    setTimeout(() => {
      notification.remove();
    }, 3000);
  }

  // Event listeners
  document.getElementById("searchInput").addEventListener("input", (e) => {
    searchTerm = e.target.value;
    renderVenues();
  });

  // 2026-11-19: the city is now a SERVER query, not a local filter --
  // nothing outside the searched city is ever sent to this page.
  // Debounced so a typed city is one request rather than one per
  // keystroke, and re-queried on `change` too, which is what the
  // autocomplete fires when someone picks "Shawnee, KS" from its list.
  let _cityTimer = null;
  const _requery = () => {
    clearTimeout(_cityTimer);
    _cityTimer = setTimeout(loadVenues, 350);
  };
  document.getElementById("cityInput").addEventListener("input", _requery);
  document.getElementById("cityInput").addEventListener("change", _requery);

  // The hidden state field is written by initCityAutocomplete when a
  // city/state pair is picked, so it re-queries as well -- that is how
  // "same city, two states" gets resolved.
  const _stateEl = document.getElementById("stateSelect");
  if (_stateEl) _stateEl.addEventListener("change", _requery);

  // A typed radius debounces like the city; `change` covers the spinner
  // and losing focus.
  const _radiusEl = document.getElementById("radiusSelect");
  if (_radiusEl) {
    _radiusEl.addEventListener("input", _requery);
    _radiusEl.addEventListener("change", _requery);
  }

  // The amenity buttons, with the same two states as the calendar's --
  // "Any" when off, "✓ Yes" when on. Copied rather than imitated so the
  // two panels cannot drift apart visually.
  document.querySelectorAll(".amenity-toggle").forEach(btn => {
    btn.addEventListener("click", function () {
      const on = this.getAttribute("data-active") === "true";
      if (on) {
        this.setAttribute("data-active", "false");
        this.textContent = "Any";
        this.style.background = "rgba(255,255,255,0.05)";
        this.style.borderColor = "rgba(255,255,255,0.2)";
        this.style.color = "var(--text-muted)";
      } else {
        this.setAttribute("data-active", "true");
        this.textContent = "✓ Yes";
        this.style.background = "rgba(16, 185, 129, 0.2)";
        this.style.borderColor = "#10b981";
        this.style.color = "#10b981";
      }
      renderVenues();     // local, so instant
    });
  });

  const _minPayEl = document.getElementById("minPay");
  if (_minPayEl) {
    // Local filter, so no debounce needed -- nothing is refetched.
    _minPayEl.addEventListener("input", renderVenues);
  }

  // Open on the act's own city, then search it.
  await seedCityFromArtist();
  await loadVenues();
});
