import { apiGet, apiPost } from "./api.js";

/**
 * Search Artists — the venue-side mirror of venue.discovery.js.
 * Named to match the Search Artists panel on the venue calendar, which is
 * the same panel: one name for one thing.
 *
 * 2026-09-29. Until now discovery was one-directional: artists had a
 * dedicated "Find Venues" page with a Request Preferred button, while
 * venues had no browse surface at all — artist search existed only
 * inside the gig-creation flow, with no way to act on what you found.
 * A venue could not invite an artist it had never worked with, because
 * only artists already carrying a `preferred_artists` row appeared
 * anywhere in the venue UI.
 *
 * Invitations here write `status='invited'`, which grants nothing until
 * the artist accepts. See routes/preferred_artists.py.
 */

// HTML-escape everything interpolated into innerHTML. Artist names are
// user input; without this an artist named `<img src=x onerror=...>`
// would execute on every venue's discovery view. Same reasoning as the
// Jul 2026 audit fix in venue.discovery.js.
function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

document.addEventListener("DOMContentLoaded", async () => {
  const params = new URLSearchParams(window.location.search);
  const venueId = params.get("venue_id");

  if (!venueId) {
    window.location.href = "/app/user-profile.html";
    return;
  }

  let allArtists = [];
  let related = [];          // this venue's existing preferred_artists rows
  let banned = new Set();    // artist ids this venue has banned
  // One filter per control in the Search Artists panel, which is the same
  // panel the venue calendar uses. Sets rather than single values for the
  // pill rows: those are multi-select there, and behaving differently here
  // is exactly the inconsistency this page was changed to remove.
  let searchTerm = "";
  let cityFilter = "";
  let radiusMiles = null;      // needs cityFilter to mean anything
  const typeFilter = new Set();     // artist_type
  const formatFilter = new Set();   // band_formats
  const styleFilter = new Set();    // styles

  async function loadArtists() {
    try {
      allArtists = await apiGet("/api/artists/search");
      // Every preferred_artists row for this venue, any status — the
      // endpoint deliberately has no status filter, which is what lets
      // us show approved / invited / pending / denied distinctly.
      related = await apiGet(`/api/venues/${venueId}/preferred-artists-with-gigs`);
      // Bans live in their own table, so a banned artist can carry any
      // preferred status at the same time. The ban wins in the UI: it is the
      // one state where every other action is meaningless.
      banned = new Set(((await apiGet(`/api/venues/${venueId}/banned-artists`)) || [])
        .map(b => Number(b.artist_id)));
      buildStyleOptions();
      updateStats();
      renderArtists();
    } catch (e) {
      console.error("Failed to load artists:", e);
      const c = document.getElementById("artistsList");
      if (c) c.innerHTML = `<div class="no-results"><h3>Couldn't load artists</h3><p>Please refresh and try again.</p></div>`;
    }
  }

  function rowFor(artistId) {
    return related.find(r => Number(r.artist_id) === Number(artistId)) || null;
  }
  function statusFor(artistId) {
    const row = rowFor(artistId);
    return row ? row.preferred_status : null;
  }

  // Approve and deny straight from this list, the same PUTs the venue's
  // Artists tab issues. This used to be a "Review" button that only
  // navigated there, which meant finding the artist again in a second list.
  async function refreshRelations() {
    related = await apiGet(`/api/venues/${venueId}/preferred-artists-with-gigs`);
    banned = new Set(((await apiGet(`/api/venues/${venueId}/banned-artists`)) || [])
      .map(b => Number(b.artist_id)));
    updateStats();
    renderArtists();
  }

  function actionFailed(what, artistName, e) {
    console.error(what + " failed", e);
    const msg = `Could not ${what} ${artistName}. Please try again.`;
    window.showErrorModal ? window.showErrorModal("Could not save", msg) : alert(msg);
  }

  // The destructive actions ask first. showStyledModal is callback based, so
  // it is wrapped into something awaitable to keep the handlers flat.
  function confirmAction(title, body) {
    return new Promise(resolve => {
      if (!window.showStyledModal) { resolve(window.confirm(title)); return; }
      window.showStyledModal(title,
        `<p style="margin:0;font-size:0.9rem;line-height:1.55;">${body}</p>`,
        [
          { text: "Cancel", style: "ghost", onClick: () => resolve(false) },
          { text: "Confirm", style: "primary", onClick: () => resolve(true) }
        ]);
    });
  }

  // approve / deny / revoke all take a preferred_artists row id and differ
  // only in the verb, so they share one call.
  window.prefDecide = async (preferredId, decision, artistName) => {
    if (decision === "revoke" || decision === "deny") {
      const ok = await confirmAction(
        decision === "revoke" ? "Remove preferred status?" : "Deny this request?",
        decision === "revoke"
          ? `${esc(artistName)} will no longer be able to book your gigs directly. They can be made preferred again later.`
          : `${esc(artistName)} will be told the request was declined. They can ask again later.`);
      if (!ok) return;
    }
    try {
      await apiPut(`/api/preferred-artists/${preferredId}/${decision}`, {});
      await refreshRelations();
    } catch (e) { actionFailed(decision, artistName, e); }
  };

  window.banArtistHere = async (artistId, artistName) => {
    const ok = await confirmAction("Ban this artist?",
      `${esc(artistName)} will not be able to book any gig at your venue. This can be undone.`);
    if (!ok) return;
    try {
      await apiPost(`/api/venues/${venueId}/ban-artist/${artistId}`, { reason: "" });
      await refreshRelations();
    } catch (e) { actionFailed("ban", artistName, e); }
  };

  window.unbanArtistHere = async (artistId, artistName) => {
    try {
      await apiDelete(`/api/venues/${venueId}/ban-artist/${artistId}`);
      await refreshRelations();
    } catch (e) { actionFailed("unban", artistName, e); }
  };

  function updateStats() {
    document.getElementById("totalArtists").textContent = allArtists.length;
    document.getElementById("preferredArtists").textContent =
      related.filter(r => r.preferred_status === "approved").length;
    document.getElementById("invitedArtists").textContent =
      related.filter(r => r.preferred_status === "invited").length;
  }

  // All 50 states from the shared us-states.js list, not just the ones
  // that happen to have artists today — otherwise a venue searching a
  // state with no artists yet sees no option and can't tell whether it
  // filtered to zero or the filter simply doesn't exist.
  // Styles are whatever the artists actually carry, so a new style never
  // becomes unfilterable. Type and lineup are fixed lists in the markup,
  // matching the calendar page exactly.
  function buildStyleOptions() {
    const wrap = document.getElementById("styleBubblesList");
    if (!wrap) return;
    const styles = [...new Set(
      allArtists.flatMap(a => (a.styles || "").split(",").map(x => x.trim()))
    )].filter(Boolean).sort();
    wrap.innerHTML = styles.map(st =>
      `<button class="style-toggle" data-active="false" data-style="${esc(st)}" style="` +
      "padding:4px 8px;background:rgba(255,255,255,0.05);" +
      "border:1px solid rgba(255,255,255,0.2);color:var(--text-muted);" +
      "border-radius:12px;font-size:0.75rem;cursor:pointer;\">" +
      `${esc(st)}</button>`
    ).join("");
  }

  // The pill rows share one handler: identical behaviour, and the only
  // thing that differs is which set the value lands in.
  function wirePills(selector, attr, set) {
    document.addEventListener("click", (e) => {
      const btn = e.target.closest(selector);
      if (!btn) return;
      const on = btn.dataset.active !== "true";
      btn.dataset.active = on ? "true" : "false";
      btn.style.background = on ? "rgba(34,211,238,0.18)" : "rgba(255,255,255,0.05)";
      btn.style.borderColor = on ? "var(--cyan)" : "rgba(255,255,255,0.2)";
      btn.style.color = on ? "var(--cyan)" : "var(--text-muted)";
      const val = btn.dataset[attr];
      if (on) set.add(val); else set.delete(val);
      renderArtists();
    });
  }

  // Great-circle miles. The endpoint returns lat/lon on every artist, which
  // is what lets the radius filter run here without another request.
  function milesBetween(lat1, lon1, lat2, lon2) {
    const R = 3958.8, rad = Math.PI / 180;
    const dLat = (lat2 - lat1) * rad, dLon = (lon2 - lon1) * rad;
    const a = Math.sin(dLat / 2) ** 2 +
              Math.cos(lat1 * rad) * Math.cos(lat2 * rad) * Math.sin(dLon / 2) ** 2;
    return 2 * R * Math.asin(Math.sqrt(a));
  }

  // The centre of the radius is whatever city was typed, resolved from the
  // artists already loaded. No extra lookup, and if the city matches nothing
  // the radius quietly does not apply rather than emptying the list.
  function radiusOrigin() {
    if (!cityFilter) return null;
    const q = cityFilter.toLowerCase().trim();
    const hit = allArtists.find(a =>
      (a.city || "").toLowerCase() === q && a.lat != null && a.lon != null);
    return hit ? { lat: Number(hit.lat), lon: Number(hit.lon) } : null;
  }

  function filterArtists() {
    let out = allArtists;
    if (searchTerm) {
      const q = searchTerm.toLowerCase();
      out = out.filter(a =>
        (a.name || "").toLowerCase().includes(q) ||
        (a.styles || "").toLowerCase().includes(q) ||
        (a.band_formats || "").toLowerCase().includes(q)
      );
    }

    // City and radius work together: with a radius and a city we can place,
    // distance replaces the name match, so "within 20 miles of Austin" also
    // returns the surrounding towns rather than only artists typed as Austin.
    const origin = radiusMiles ? radiusOrigin() : null;
    if (origin) {
      out = out.filter(a => a.lat != null && a.lon != null &&
        milesBetween(origin.lat, origin.lon, Number(a.lat), Number(a.lon)) <= radiusMiles);
    } else if (cityFilter) {
      const q = cityFilter.toLowerCase();
      out = out.filter(a => (a.city || "").toLowerCase().includes(q));
    }

    // Each pill row is OR within itself and AND across rows: picking Live
    // Band and DJ means either, picking Live Band and Rock means both.
    if (typeFilter.size) {
      out = out.filter(a => typeFilter.has(a.artist_type || ""));
    }
    if (formatFilter.size) {
      out = out.filter(a => (a.band_formats || "").split(",")
        .map(x => x.trim()).some(f => formatFilter.has(f)));
    }
    if (styleFilter.size) {
      out = out.filter(a => (a.styles || "").split(",")
        .map(x => x.trim()).some(st => styleFilter.has(st)));
    }
    return out;
  }

  function renderArtists() {
    const container = document.getElementById("artistsList");
    if (!container) return;
    const filtered = filterArtists();

    // The count line the calendar panel carries, so the filters visibly do
    // something even when the list below is long enough to scroll away.
    const countEl = document.getElementById("artistSearchResults");
    if (countEl) {
      countEl.textContent = filtered.length === allArtists.length
        ? `${allArtists.length} artist${allArtists.length === 1 ? "" : "s"}`
        : `${filtered.length} of ${allArtists.length} artists`;
    }

    if (filtered.length === 0) {
      container.innerHTML = `
        <div class="no-results">
          <h3>No artists found</h3>
          <p>Try adjusting your filters or search terms</p>
        </div>
      `;
      return;
    }

    container.innerHTML = filtered.map(artist => {
      const status = statusFor(artist.id);
      const location = [artist.city, artist.state].filter(Boolean).join(", ") || "No location";

      let statusBadge = "";
      let actionButton = "";

      // Wording matches the venue's Artists tab (my-artists.js) exactly —
      // Preferred / Pending / Denied / Preferred Status Revoked. This page
      // had invented "They Requested" and "Review", which named the same
      // two things a second way.
      //
      // Every state offers the full set of actions that state allows, so a
      // venue never has to leave for the Artists tab to finish a decision.
      const safeName = esc(artist.name).replace(/'/g, "\\'");
      const nameArg = `${Number(artist.id)}, '${safeName}'`;
      const row = rowFor(artist.id);
      const pid = row ? Number(row.preferred_id) : null;

      const btn = (label, fn, style, title) =>
        `<button class="btn ${style} small"${title ? ` title="${esc(title)}"` : ""} ` +
        `onclick="${fn}">${label}</button>`;
      const banBtn = btn("Ban", `banArtistHere(${nameArg})`, "ghost danger",
                         "Ban from booking any gig at this venue");

      if (banned.has(Number(artist.id))) {
        // A ban outranks whatever else is on record: nothing else can happen
        // while it stands, so nothing else is offered.
        statusBadge = `<span class="status-badge status-banned">Banned</span>`;
        actionButton = btn("Remove Ban", `unbanArtistHere(${nameArg})`, "ghost");
      } else if (status === "approved") {
        statusBadge = `<span class="status-badge status-approved">Preferred</span>`;
        // "Revoke" is what the Artists tab calls it, and it is short enough
        // that the row does not wrap — "Remove Preferred" pushed the actions
        // onto a second line on every approved artist.
        actionButton = btn("Revoke", `prefDecide(${pid}, 'revoke', '${safeName}')`,
                           "ghost", "Remove preferred status — they can still book open gigs, just not directly") + banBtn;
      } else if (status === "invited") {
        statusBadge = `<span class="status-badge status-invited">Invited</span>`;
        actionButton = `<button class="btn ghost small" disabled>Awaiting Artist</button>` + banBtn;
      } else if (status === "pending" && pid) {
        // The artist asked first, so the venue decides here rather than
        // being sent somewhere else to find them again.
        statusBadge = `<span class="status-badge status-pending">Pending</span>`;
        actionButton =
          btn("Approve", `prefDecide(${pid}, 'approve', '${safeName}')`, "primary") +
          btn("Deny", `prefDecide(${pid}, 'deny', '${safeName}')`, "ghost") + banBtn;
      } else if (status === "denied") {
        statusBadge = `<span class="status-badge status-denied">Denied</span>`;
        actionButton = btn("Invite", `invitePreferred(${nameArg})`, "primary") + banBtn;
      } else if (status === "revoked") {
        statusBadge = `<span class="status-badge status-revoked">Preferred Status Revoked</span>`;
        actionButton = btn("Invite", `invitePreferred(${nameArg})`, "primary") + banBtn;
      } else {
        statusBadge = `<span class="status-badge status-none">Not Invited</span>`;
        actionButton = btn("Invite", `invitePreferred(${nameArg})`, "primary") + banBtn;
      }

      // Attributes as badges rather than a bordered grid of icon+text. The
      // emoji were doing the work of a label on a value that is already
      // self-describing — "🎤 Live Band" says nothing "Live Band" does not.
      const tag = (cls, text) => `<span class="ac-tag ${cls}">${esc(text)}</span>`;
      const split = v => (v || "").split(",").map(x => x.trim()).filter(Boolean);

      // Two lines, fixed order: what they are and how many of them on the
      // first, what they play underneath. Mixed into one wrapping row the
      // break landed wherever the name length put it, so no two cards agreed
      // on where styles began.
      const line1 = [];
      if (artist.artist_type) line1.push(tag("type", artist.artist_type));
      split(artist.band_formats).forEach(f => line1.push(tag("fmt", f)));

      // Styles are the long tail — a band can carry six. Three plus a count
      // fits the column; four pushed the counter onto a third line, which is
      // the one thing the two fixed lines exist to prevent. The rest are on
      // the counter's title.
      const styles = split(artist.styles);
      const line2 = styles.slice(0, 3).map(st => tag("style", st));
      if (styles.length > 3) {
        line2.push(`<span class="ac-tag more" title="${esc(styles.slice(3).join(", "))}">` +
                   `+${styles.length - 3}</span>`);
      }

      return `
        <div class="artist-card">
          <div class="ac-main">
            <a class="ac-name" href="/app/artist-profile.html?artist_id=${Number(artist.id)}"
               target="_blank" rel="noopener">${esc(artist.name)}</a>
            <span class="ac-loc">${esc(location)}</span>
          </div>
          <div class="ac-tags">
            <div class="ac-tagrow">${line1.join("")}</div>
            ${line2.length ? `<div class="ac-tagrow">${line2.join("")}</div>` : ""}
          </div>
          <div class="ac-actions">${statusBadge}${actionButton}</div>
        </div>
      `;
    }).join("");
  }

  // Invite → status='invited'. The artist gets an in-app notification and
  // an email, and becomes preferred only if they accept.
  window.invitePreferred = (artistId, artistName) => {
    const safeName = esc(artistName || "this artist");
    window.showStyledModal(
      "Invite as Preferred Artist",
      `<p style="margin:0 0 12px 0;">Invite <strong>${safeName}</strong> to become a Preferred Artist at your venue.</p>` +
      `<p style="margin:0 0 14px 0;color:var(--text-gray);font-size:0.85rem;">They'll get an email and can review your venue before accepting. They become preferred only once they accept.</p>` +
      `<label style="display:block;font-size:0.75rem;text-transform:uppercase;letter-spacing:0.04em;color:var(--text-gray);margin-bottom:6px;">Add a note (optional)</label>` +
      `<textarea id="prefInviteMsg" rows="3" maxlength="500" placeholder="Caught your set last month — we'd love to have you on our regular list."
         style="width:100%;box-sizing:border-box;padding:9px 11px;border-radius:6px;border:1px solid var(--border);background:var(--bg-dark,#0f1419);color:var(--text);font-size:0.85rem;resize:vertical;"></textarea>`,
      [
        { text: "Cancel", style: "ghost" },
        { text: "Send Invitation", style: "primary", onClick: async () => {
            const el = document.getElementById("prefInviteMsg");
            const message = el ? el.value.trim() : "";
            try {
              await apiPost(`/api/venues/${venueId}/artists/${artistId}/make-preferred`, { message });
              await loadArtists();
              window.showSuccessModal && window.showSuccessModal(
                "Invitation Sent",
                `${artistName} has been invited and will get an email. They'll show as Preferred once they accept.`
              );
            } catch (e) {
              console.error("invitePreferred failed", e);
              window.showErrorModal && window.showErrorModal(
                "Could not send invitation", (e && e.message) || "Please try again.");
              return false;  // keep the modal open
            }
          }
        }
      ]
    );
  };

  // Wire the Search Artists panel.
  const on = (id, ev, fn) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener(ev, fn);
  };
  on("searchArtist", "input", (e) => { searchTerm = e.target.value; renderArtists(); });
  on("searchArtistCity", "input", (e) => { cityFilter = e.target.value; renderArtists(); });
  on("artistMileRadius", "input", (e) => {
    const n = parseFloat(e.target.value);
    radiusMiles = Number.isFinite(n) && n > 0 ? n : null;
    renderArtists();
  });
  // Enter in a filter box should not submit anything or leave the field
  // highlighted — same behaviour as the calendar page.
  ["searchArtist", "searchArtistCity", "artistMileRadius"].forEach(id =>
    on(id, "keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); e.target.blur(); } }));

  // Lineup and Styles belong to Live Band and are hidden until it is picked —
  // the same rule the calendar page follows. A DJ has no lineup, so offering
  // the row would be offering a filter that can only empty the list.
  function syncLiveBandRows() {
    const live = typeFilter.has("Live Band");
    ["bandFormatBubbles", "styleBubbles"].forEach(id => {
      const el = document.getElementById(id);
      if (el) el.style.display = live ? "block" : "none";
    });
    if (!live && (formatFilter.size || styleFilter.size)) {
      // Clear what is no longer reachable, or the list stays filtered by a
      // control nobody can see.
      formatFilter.clear(); styleFilter.clear();
      document.querySelectorAll(".band-format-toggle,.style-toggle").forEach(b => {
        b.dataset.active = "false";
        b.style.background = "rgba(255,255,255,0.05)";
        b.style.borderColor = "rgba(255,255,255,0.2)";
        b.style.color = "var(--text-muted)";
      });
    }
  }

  wirePills(".artist-type-toggle", "type", typeFilter);
  document.addEventListener("click", (e) => {
    if (e.target.closest(".artist-type-toggle")) syncLiveBandRows();
  });
  wirePills(".band-format-toggle", "format", formatFilter);
  wirePills(".style-toggle", "style", styleFilter);

  on("clearArtistFilters", "click", () => {
    searchTerm = ""; cityFilter = ""; radiusMiles = null;
    typeFilter.clear(); formatFilter.clear(); styleFilter.clear();
    ["searchArtist", "searchArtistCity", "artistMileRadius"].forEach(id => {
      const el = document.getElementById(id); if (el) el.value = "";
    });
    document.querySelectorAll(".artist-type-toggle,.band-format-toggle,.style-toggle")
      .forEach(b => {
        b.dataset.active = "false";
        b.style.background = "rgba(255,255,255,0.05)";
        b.style.borderColor = "rgba(255,255,255,0.2)";
        b.style.color = "var(--text-muted)";
      });
    syncLiveBandRows();
    renderArtists();
  });

  // Point the way out at the venue this page was opened for, and name it so
  // a venue with several rooms knows which calendar it goes back to.
  const back = document.getElementById("backToCalendar");
  if (back && venueId) {
    back.href = `/app/venue-create-gigs.html?venue_id=${encodeURIComponent(venueId)}`;
    back.style.display = "inline-flex";
    try {
      const vs = await apiGet("/api/my/venues");
      const v = (vs || []).find(x => String(x.id) === String(venueId));
      const label = document.getElementById("backToCalendarLabel");
      if (v && v.venue_name && label) label.textContent = `Back to ${v.venue_name}`;
    } catch (e) {
      /* the link still works without the name */
    }
  }

  await loadArtists();
  syncLiveBandRows();
});
