/* `?v=` on the SPECIFIER, not just on the <script> tag that pulls
 * this file in. An ES module import is its own cached request and
 * carries no version of its own, so bumping this importer's `?v=`
 * does nothing for `api.js` -- a returning browser keeps serving the
 * copy it already has, and a fix in there is silently not live
 * (2026-11-22; `_readError` had been edited the day before).
 *
 * The number must match in EVERY importer. Two different values
 * instantiate the module twice, which is harmless here because it is
 * stateless helpers -- and would not be the moment it holds state.
 * `tests/test_module_imports_are_versioned.py` pins both. */
import { apiGet, apiPost } from "./api.js?v=3";
// REMOVED: notifications.js - now using activity-center.js

// Global closeModal function
window.closeModal = function() {
  const overlay = document.getElementById('modalOverlay');
  if (overlay) {
    overlay.classList.add("hidden");
    overlay.style.display = ""; // reset inline styles
  }
};

document.addEventListener("DOMContentLoaded", async () => {
  const calendarEl = document.getElementById("calendar");
  const monthLabel = document.getElementById("monthLabel");
  const prevBtn = document.getElementById("prevMonth");
  const nextBtn = document.getElementById("nextMonth");
  
  // Second calendar for search tab
  const calendarEl2 = document.getElementById("calendar2");
  const monthLabel2 = document.getElementById("monthLabel2");
  const prevBtn2 = document.getElementById("prevMonth2");
  const nextBtn2 = document.getElementById("nextMonth2");

  const params = new URLSearchParams(window.location.search);
  const artistId = params.get("artist_id");
  
  if (!artistId) {
    alert("No artist selected");
    return;
  }

  // Set access-denied flag immediately (synchronously) so all other scripts
  // that run via DOMContentLoaded/setTimeout see it before their fetches fire.
  // Will be cleared below once access is confirmed.
  window._artistAccessDenied = true;

  // Stamp the Find Venues link NOW, not after the artist loads.
  //
  // 2026-11-19, the owner: *"logged in as fridays past, Find Venues
  // error: Choose which act is looking — pick one under Find Venues in
  // the menu."* A race in this file: the stamp lived inside
  // `loadArtistData()`, behind an `await apiGet(...)`, so between first
  // paint and that round-trip finishing the button still carried its bare
  // fallback href. Click it in that window and the destination sees no
  // `artist_id` and -- for someone with more than one act -- refuses to
  // guess, which is the message above.
  //
  // `artistId` comes straight off the URL two lines up, so it never
  // needed the network at all. Coupling a URL-derived value to an
  // unrelated fetch was the whole bug.
  (function _stampFindVenuesLink() {
    var _bv = document.getElementById('browseVenuesLink');
    if (_bv) {
      _bv.href = '/app/venue-discovery.html?artist_id=' + encodeURIComponent(artistId);
    }
  })();

  if (!calendarEl) {
    console.error("❌ calendar element not found");
    return;
  }

  // Upfront access check: if user doesn't own this artist (or have entity_users access),
  // show modal and stop before any other loads. This runs before loadCities/loadGigs/etc.
  const accessRes = await fetch(`/api/artists/${artistId}/access-check`, { credentials: "include" });
  if (!accessRes.ok) {
    const overlay = document.getElementById("modalOverlay");
    const modalTitle = document.getElementById("modalTitle");
    const modalBody = document.getElementById("modalBody");
    const modalActions = document.getElementById("modalActions");
    if (overlay && modalTitle && modalBody && modalActions) {
      modalTitle.textContent = "No Access to This Artist";
      modalBody.innerHTML = `
        <p style="margin-bottom: 16px; line-height: 1.6;">You’re logged in, but your account doesn’t have permission to manage this artist profile.</p>
        <p style="margin-bottom: 16px; line-height: 1.6; color: var(--text-muted); font-size: 0.9rem;">If you think this is a mistake, ask the artist owner to invite you from their <strong>Users</strong> tab.</p>
      `;
      if (modalActions) { modalActions.innerHTML = ''; modalActions.style.display = 'none'; }
      modalBody.innerHTML += '<div style="display:flex;justify-content:flex-end;margin-top:16px;"><button class="_gig-btn _gig-btn-ghost" onclick="window.location.href=\'/app/index.html\'">Close</button></div>';
      overlay.classList.remove("hidden");
    } else {
      document.body.innerHTML = `
        <div style="min-height:100vh;display:flex;align-items:center;justify-content:center;background:#020617;color:#e5e7eb;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
          <div style="max-width:460px;padding:32px 28px;border-radius:16px;background:rgba(15,23,42,0.95);border:1px solid rgba(148,163,184,0.35);text-align:center;">
            <div style="font-size:0.85rem;font-weight:600;letter-spacing:0.18em;color:#38bdf8;margin-bottom:8px;">GIGSFILL</div>
            <h1 style="margin:0 0 12px;font-size:1.2rem;font-weight:600;color:#e5e7eb;">No Access to This Artist</h1>
            <p style="margin:0 0 20px;font-size:0.9rem;line-height:1.6;color:#9ca3af;">You’re logged in, but your account doesn’t have permission to manage this artist profile.</p>
            <div style="display:flex;gap:10px;justify-content:center;">
            <button onclick="window.location.href='/app/index.html';" style="display:inline-block;padding:10px 28px;border-radius:8px;background:#635bff;color:white;font-weight:600;cursor:pointer;border:none;font-size:0.95rem;">Close</button>
            </div>
          </div>
        </div>
      `;
    }
    window._artistAccessDenied = true;
    return;
  }

  // Access confirmed — clear the flag so other scripts can proceed normally
  window._artistAccessDenied = false;

  let currentDate = new Date();
  let gigs = [];
  let allGigs = []; // Store unfiltered gigs
  let preferredVenues = [];
  let myGigs = [];
  let myWaitlistGigIds = new Set(); // gig IDs where this artist is on the waitlist
  let myWaitlistOfferGigIds = new Set(); // gig IDs where this artist has an active offer
  let myWaitlistOfferExpiry = {}; // gig_id -> offer_expires_at ISO string
  let venueFrequencies = {};
  let venuePayOverrides = {}; // venue_id -> override pay amount
  let venueBlastSettings = {}; // venue_id -> blast/blink settings from public endpoint
  // Set of gig_ids that have an ACTIVE hold offer for THIS artist
  // (current offerer status, not just queued). Populated by
  // loadHoldOfferGigIds() before the calendar first renders so the
  // bubble can blink immediately instead of flipping black→blue
  // after async load. See shouldBlinkForArtist().
  let holdOfferGigIds = new Set();
  let artistDefaultCity = null; // v73: Store artist's city for Clear Filters

  // Search/Filter state
  let filters = {
    venue: '',
    city: '',
    cityCoords: null, // {lat, lon}
    minPay: 0,
    mileRadius: 20
  };

  let allCities = []; // US cities for autocomplete
  let artistData = null; // v94: Store artist's type and formats for gig matching
    window._artistData = artistData;

  // v96: tracks last venue+city key so auto-populate only fires when the
  // narrowing inputs change — user's subsequent deselections of Type/Lineup/
  // Style pills are never overwritten.
  let _lastAutoPopKey = '';

  // Helper: set a filter pill's active/inactive visual state.
  function _setPillActive(btn, active) {
    if (!btn) return;
    if (active) {
      btn.setAttribute('data-active', 'true');
      btn.style.background = 'rgba(34, 197, 94, 0.2)';
      btn.style.borderColor = 'rgba(34, 197, 94, 0.5)';
      btn.style.color = '#22c55e';
    } else {
      btn.setAttribute('data-active', 'false');
      btn.style.background = 'rgba(255,255,255,0.05)';
      btn.style.borderColor = 'rgba(255,255,255,0.2)';
      btn.style.color = 'var(--text-muted)';
    }
  }

  // v96: Given a narrowed gig set (post venue+city filter), activate the
  // Type/Lineup/Style pills that appear in ANY of those gigs and deactivate
  // the rest. Also toggle the Lineup + Styles bubble containers based on
  // whether Live Band ends up active.
  /** Pre-select the Type / Lineup / Style pills from the logged-in
   *  artist's own profile.
   *
   *  2026-11-19, the owner: *"we have defaulted unchecked all options for
   *  artist type, lineup, styles. I feel like we did this on purpose, but
   *  I'm thinking it should be the opposite. I think we should auto-select
   *  these options based on the artist that is logged in and searching.
   *  so, i'm a Live Band, Trio and Full Band selected, Rock and Pop band,
   *  these should be pre-selected, since these are the gigs I can
   *  actually book."*
   *
   *  There was no recorded reason for starting unchecked, and the state it
   *  produced was worse than "no filter": the filters BLOCK, so an empty
   *  Type set renders an empty calendar reading "Select an Artist Type to
   *  see gigs". A first-time artist met a blank page.
   *
   *  Only ever widens nothing: it selects exactly what this act is, so
   *  the first screen answers "what can I play" rather than "what
   *  exists". Runs ONCE, before any search, and `_autoPopulatePillsFromGigs`
   *  still takes over when a venue or city narrows the set -- which is
   *  what stops an act with Rock+Pop from seeing a permanently empty
   *  calendar in a country town.
   */
  let _pillsSeededFromProfile = false;
  function _seedPillsFromArtist(a) {
    if (_pillsSeededFromProfile || !a) return;
    const type = (a.artist_type || '').trim();
    if (!type) return;                 // nothing to seed from
    _pillsSeededFromProfile = true;

    const lineups = String(a.band_formats || '').split(',')
      .map(x => x.trim()).filter(Boolean);
    const styles = String(a.styles || '').split(',')
      .map(x => x.trim()).filter(Boolean);

    document.querySelectorAll('.artist-type-filter-toggle').forEach(btn => {
      _setPillActive(btn, btn.getAttribute('data-type') === type);
    });
    // A non-Live-Band act has no lineup or style of its own, so leave
    // those pills ON rather than off -- all-off would block its own
    // results through `_liveBandBlocked`-style emptiness downstream.
    document.querySelectorAll('.band-format-filter-toggle').forEach(btn => {
      _setPillActive(btn, lineups.length
        ? lineups.includes(btn.getAttribute('data-format')) : true);
    });
    document.querySelectorAll('.style-filter-toggle').forEach(btn => {
      _setPillActive(btn, styles.length
        ? styles.includes(btn.getAttribute('data-style')) : true);
    });

    const lbActive = type === 'Live Band';
    const lineupEl = document.getElementById('bandFormatBubblesArtist');
    const stylesEl = document.getElementById('styleBubblesArtist');
    if (lineupEl) lineupEl.style.display = lbActive ? 'block' : 'none';
    if (stylesEl) stylesEl.style.display = lbActive ? 'block' : 'none';
  }

  // Venues the artist has switched OFF, by id as a string. OFF rather
  // than ON so that an empty set means "show everything", which is what
  // a fresh page must do.
  const _venueOff = new Set();

  // Every venue currently in range, kept so the Show All Venues button
  // can switch the whole set at once. Refreshed by _renderVenueToggles,
  // which is the only thing that knows what "all" currently means.
  let _venueIdsInView = [];

  /** Drop gigs at venues switched off in the venue list.
   *
   *  2026-11-19, the owner: *"currently, clicking off a venue nothing
   *  changes on calendar."*
   *
   *  `applyFilters` has TWO exits: when the Search Gigs panel is
   *  collapsed -- the default -- it matches on the artist's profile,
   *  renders and RETURNS, never reaching the filters below. The venue
   *  filter started life down there, so it only ran in the one state
   *  where the panel was open. Now it is a helper called on both exits,
   *  because the control that drives it is navigation on the calendar
   *  line and has nothing to do with that panel.
   */
  function _applyVenueScope(rows) {
    if (!_venueOff.size) return rows;
    return rows.filter(g => !_venueOff.has(String(g.venue_id)));
  }

  /** The Show All Venues button's own highlight. Called from both exits
   *  of `applyFilters`.
   *
   *  2026-11-19, the owner: *"under Search Gigs section, i'm seeing
   *  'Hiding 1 venue  Show all venues'...just remove this line here, we
   *  now have this info on the calendar section, no need here."*
   *
   *  Right: the venue buttons show which venues are on at a glance, and
   *  this button's highlight says whether any are off. A sentence saying
   *  the same thing, in a panel the person may not even have open, was
   *  the third place telling them. Clearing moved to the button itself --
   *  clicking it while venues are hidden puts them all back.
   */
  function _renderVenueScopeButton() {
    const allBtn = document.getElementById('venueScopeAllBtn');
    const hidden = _venueOff.size;

    // The button is ON only while nothing is excluded -- it is a
    // statement of fact, not a mode. Unclicking it is what OPENS the
    // list (see the handler below), which is the owner's asked-for
    // behavior: *"user clicks arrow, or unclicks the button 'Show All
    // Venues', we should open another line below."*
    // 2026-11-19, the owner: *"when unchecking a venue, just un highlight
    // the 'Show All Venues' button, don't change it's text."* So the
    // label is fixed and only the highlight moves. The count it used to
    // announce is already on the line below, and a button whose words
    // change under the pointer reads as a different button.
    if (allBtn) {
      const on = hidden === 0;
      allBtn.setAttribute('data-active', on ? 'true' : 'false');
      allBtn.style.background = on ? 'rgba(34,197,94,0.2)' : 'rgba(255,255,255,0.05)';
      allBtn.style.borderColor = on ? 'rgba(34,197,94,0.5)' : 'rgba(255,255,255,0.2)';
      allBtn.style.color = on ? '#22c55e' : 'var(--text-muted)';
    }

  }

  /** Open or close the per-venue list. */
  function _setVenueListOpen(open) {
    const wrap = document.getElementById('venueToggles');
    const arrow = document.getElementById('venueScopeArrow');
    if (wrap) {
      // `_renderVenueToggles` decides whether there is anything to show;
      // this only governs whether the person asked to see it.
      wrap.dataset.wanted = open ? '1' : '0';
      wrap.style.display = (open && wrap.children.length) ? 'flex' : 'none';
    }
    if (arrow) {
      arrow.textContent = open ? '\u25bc' : '\u25b6';
      arrow.setAttribute('aria-expanded', open ? 'true' : 'false');
    }
  }

  // The arrow opens the list; the button does too, because unclicking
  // "Show All Venues" has to lead somewhere -- on its own it would just
  // be a switch that turns the calendar off.
  (function _wireVenueScopeControls() {
    const arrow = document.getElementById('venueScopeArrow');
    const allBtn = document.getElementById('venueScopeAllBtn');
    const wrap = document.getElementById('venueToggles');
    if (arrow) {
      arrow.addEventListener('click', () => {
        _setVenueListOpen(!(wrap && wrap.dataset.wanted === '1'));
      });
    }
    if (allBtn) {
      allBtn.addEventListener('click', () => {
        // A true on/off toggle, and it drives the list with it:
        //
        //   ON  -> OFF : every venue unchecked, list OPENED  (so they can
        //                pick the ones they actually want)
        //   OFF -> ON  : every venue checked,  list CLOSED   (nothing left
        //                to choose, so the row collapses again)
        //
        // "All venues" also has to undo the venue BOX in Search Gigs,
        // which is what a `?venue_id=` deep link fills in -- this button
        // is the only way back from that since the banner with the clear
        // link was removed.
        const _vBox = document.getElementById('searchVenue');
        const _isOn = _venueOff.size === 0 && !(_vBox && _vBox.value.trim());

        if (_isOn) {
          // Turn it off: nothing selected. If the list has never been
          // rendered there is nothing to switch off, so open it and let
          // the render populate -- better than a button that silently
          // does nothing on the first click.
          if (!_venueIdsInView.length) { _setVenueListOpen(true); applyFilters(); return; }
          _venueIdsInView.forEach(id => _venueOff.add(id));
          applyFilters();
          _setVenueListOpen(true);
        } else {
          // Turn it on: everything selected, and the list is no longer
          // needed.
          _venueOff.clear();
          if (_vBox) _vBox.value = '';
          applyFilters();
          _setVenueListOpen(false);
        }
      });
    }
  })();

  /** The venue buttons under the calendar.
   *
   *  2026-11-19, the owner: *"it would be good if user can click all
   *  venues that are in this area and have gigs...maybe this current line
   *  is expandable, and all venues would be listed as buttons, user can
   *  click on and off to show on calendar instantly."*
   *
   *  Built from the gigs that survived the city/radius narrowing -- so
   *  the list is exactly "venues in this area with gigs", which is what
   *  was asked for, and it shrinks as the search tightens. A venue with
   *  nothing posted never appears here; that is what Find Venues is for.
   *
   *  `inRange` is passed in rather than read from `gigs`, because `gigs`
   *  has already had the venue filter applied by the time this runs --
   *  building from it would delete a venue's own button the moment you
   *  switched it off, and there would be no way back.
   */
  function _renderVenueToggles(inRange) {
    const wrap = document.getElementById('venueToggles');
    if (!wrap) return;

    const byId = new Map();
    (inRange || []).forEach(g => {
      if (!g.venue_id) return;
      const k = String(g.venue_id);
      if (!byId.has(k)) byId.set(k, { id: k, name: g.venue_name || 'Untitled', n: 0 });
      byId.get(k).n += 1;
    });
    const venues = [...byId.values()].sort((a, b) => a.name.localeCompare(b.name));

    // Recorded before the early return below, or a one-venue view would
    // leave the Show All Venues button acting on a stale list.
    _venueIdsInView = venues.map(v => v.id);

    // One venue IS still a choice, and suppressing it broke two things.
    //
    // 2026-11-23, the owner: *"fridays past calendar, show all venues,
    // the arrow doesnt show Venue Demo but its gigs show on calendar."*
    // Measured: `GET /api/gigs?artist_id=1` returns 32 gigs at Venue
    // Demo and nothing else -- Wolfe Canyon is hidden and the Aztec
    // hand-books, so both are correctly gone for that artist. One venue
    // in view, so this early return emptied the list and the arrow
    // opened onto nothing while the calendar was full of gigs.
    //
    // The second failure was worse and silent: `_venueIdsInView` is
    // recorded ABOVE this return, so Show All Venues happily switched
    // that one venue off, emptied the calendar, and left the list
    // closed -- `_setVenueListOpen` will not open a wrap with no
    // children. A blank calendar with no visible cause and no control
    // to undo it.
    //
    // Both go away by rendering the single button: it carries the
    // venue's name and gig count, says plainly what the calendar is
    // showing, and is its own way back.
    //
    // ZERO is still not a choice, and that half of the old return
    // stays: the wrap carries its own bottom padding, so an empty flex
    // row leaves a strip of dead space under a calendar that has
    // nothing on it anyway.
    if (!venues.length) {
      wrap.innerHTML = '';
      wrap.style.display = 'none';
      return;
    }
    const _wanted = wrap.dataset.wanted === '1';

    // Drop stale entries so a venue that left the area is not still off.
    [..._venueOff].forEach(id => { if (!byId.has(id)) _venueOff.delete(id); });

    wrap.innerHTML = venues.map(v => {
      const on = !_venueOff.has(v.id);
      return '<button type="button" class="venue-toggle" data-venue-id="' + v.id + '"'
        + ' data-active="' + (on ? 'true' : 'false') + '"'
        + ' title="' + (on ? 'Hide' : 'Show') + ' gigs at ' + esc(v.name) + '">'
        + esc(v.name) + ' <span style="opacity:0.65;">(' + v.n + ')</span></button>';
    }).join('');
    // Only visible once the person has asked for it, via the arrow or by
    // unclicking Show All Venues.
    wrap.style.display = _wanted ? 'flex' : 'none';

    wrap.querySelectorAll('.venue-toggle').forEach(btn => {
      btn.addEventListener('click', () => {
        const id = btn.getAttribute('data-venue-id');
        if (_venueOff.has(id)) _venueOff.delete(id); else _venueOff.add(id);
        applyFilters();          // instant, as asked
      });
    });
  }

  function _autoPopulatePillsFromGigs(gigList) {
    const foundTypes = new Set();
    const foundLineups = new Set();
    const foundStyles = new Set();
    const collect = (row) => {
      const t = (row.artist_type || '').trim();
      if (t && t !== 'Any') foundTypes.add(t);
      if (row.band_formats) row.band_formats.split(',').map(x => x.trim()).forEach(f => f && foundLineups.add(f));
      if (row.styles) row.styles.split(',').map(x => x.trim()).forEach(s => s && foundStyles.add(s));
    };
    gigList.forEach(g => {
      if (g.slots && g.slots.length > 0) g.slots.forEach(collect);
      else collect(g);
    });

    document.querySelectorAll('.artist-type-filter-toggle').forEach(btn => {
      _setPillActive(btn, foundTypes.has(btn.getAttribute('data-type')));
    });
    document.querySelectorAll('.band-format-filter-toggle').forEach(btn => {
      _setPillActive(btn, foundLineups.has(btn.getAttribute('data-format')));
    });
    document.querySelectorAll('.style-filter-toggle').forEach(btn => {
      _setPillActive(btn, foundStyles.has(btn.getAttribute('data-style')));
    });

    const lbActive = foundTypes.has('Live Band');
    const lineupEl = document.getElementById('bandFormatBubblesArtist');
    const stylesEl = document.getElementById('styleBubblesArtist');
    if (lineupEl) lineupEl.style.display = lbActive ? 'block' : 'none';
    if (stylesEl) stylesEl.style.display = lbActive ? 'block' : 'none';
  }

  // Centralized handler when the logged-in user doesn't have access
  // to the artist profile (e.g. URL artist_id was edited).
  function showNoArtistAccessAndStop() {
    const overlay = document.getElementById("modalOverlay");
    const modalTitle = document.getElementById("modalTitle");
    const modalBody = document.getElementById("modalBody");
    const modalActions = document.getElementById("modalActions");

    if (overlay && modalTitle && modalBody && modalActions) {
      modalTitle.textContent = "No Access to This Artist";
      modalBody.innerHTML = `
        <p style="margin-bottom: 16px; line-height: 1.6;">
          You’re logged in, but your account doesn’t have permission to manage this artist profile.
        </p>
        <p style="margin-bottom: 16px; line-height: 1.6; color: var(--text-muted); font-size: 0.9rem;">
          If you think this is a mistake, ask the artist owner to invite you from their <strong>Users</strong> tab.
        </p>
      `;
      if (modalActions) { modalActions.innerHTML = ''; modalActions.style.display = 'none'; }
      modalBody.innerHTML += '<div style="display:flex;justify-content:flex-end;margin-top:16px;"><button class="_gig-btn _gig-btn-ghost" onclick="window.location.href=\'/app/index.html\'">Close</button></div>';
      overlay.classList.remove("hidden");
    } else {
      // Fallback: full-page message if modal elements aren't present
      document.body.innerHTML = `
        <div style="min-height:100vh;display:flex;align-items:center;justify-content:center;background:#020617;color:#e5e7eb;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
          <div style="max-width:460px;padding:32px 28px;border-radius:16px;background:rgba(15,23,42,0.95);box-shadow:0 20px 40px rgba(15,23,42,0.8);border:1px solid rgba(148,163,184,0.35);text-align:center;">
            <div style="font-size:0.85rem;font-weight:600;letter-spacing:0.18em;color:#38bdf8;margin-bottom:8px;">GIGSFILL</div>
            <h1 style="margin:0 0 12px;font-size:1.2rem;font-weight:600;color:#e5e7eb;">No Access to This Artist</h1>
            <p style="margin:0 0 20px;font-size:0.9rem;line-height:1.6;color:#9ca3af;">
              You’re logged in, but your account doesn’t have permission to manage this artist profile.
            </p>
            <div style="display:flex;gap:10px;justify-content:center;">
            <button onclick="window.location.href='/app/index.html';" style="display:inline-block;padding:10px 28px;border-radius:8px;background:#635bff;color:white;font-weight:600;cursor:pointer;border:none;font-size:0.95rem;">Close</button>
            </div>
          </div>
        </div>
      `;
    }
  }

  /* ---------------- UTIL ---------------- */

  function formatTime12Hour(timeStr) {
    if (!timeStr) return "";
    const [h, m] = timeStr.split(":").map(Number);
    const period = h >= 12 ? "PM" : "AM";
    const hour = ((h + 11) % 12) + 1;
    return `${hour}:${m.toString().padStart(2, "0")} ${period}`;
  }

  function getMonthDays(year, month) {
    const days = [];
    
    // Get first day of month
    const firstDay = new Date(year, month, 1);
    const firstDayOfWeek = firstDay.getDay(); // 0 = Sunday
    
    // Add days from previous month to fill the week
    for (let i = firstDayOfWeek - 1; i >= 0; i--) {
      const d = new Date(year, month, 0 - i); // 0 = last day of previous month
      days.push(d);
    }
    
    // Add all days of current month
    const d = new Date(year, month, 1);
    while (d.getMonth() === month) {
      days.push(new Date(d));
      d.setDate(d.getDate() + 1);
    }
    
    // Add days from next month to complete the last week
    const lastDay = days[days.length - 1];
    const lastDayOfWeek = lastDay.getDay();
    if (lastDayOfWeek < 6) { // If not Saturday
      for (let i = 1; i <= 6 - lastDayOfWeek; i++) {
        const d = new Date(year, month + 1, i);
        days.push(d);
      }
    }
    
    return days;
  }

  // Phase 2 migration: was a page-local helper that toggled visibility on
  // the static #modalOverlay element. Now delegates to the canonical
  // window.showSuccessModal in gf-modals.js so artist-side success toasts
  // (booking confirmations, slot release, etc.) render with the unified
  // green-stripe look. The static #modalOverlay HTML markup in
  // artist-book-gigs.html is now unused for this path and can be deleted
  // in Phase 4 cleanup.
  function showSuccessModal(title, message) {
    return window.showSuccessModal(title, message);
  }

  function daysBetween(date1Str, date2Str) {
    const d1 = new Date(date1Str);
    const d2 = new Date(date2Str);
    const diffTime = Math.abs(d2 - d1);
    const diffDays = Math.ceil(diffTime / (1000 * 60 * 60 * 24));
    return diffDays;
  }

  function isGigBlockedByFrequency(gig) {
    
    // CRITICAL FIX: Only check frequency for venues where this artist has BOOKED gigs
    const venueGigs = myGigs.filter(g => g.venue_id === gig.venue_id);
    
    // If artist has never booked at this venue, frequency doesn't apply
    if (venueGigs.length === 0) {
      return false;
    }

    const freqLimit = venueFrequencies[gig.venue_id];
    // 0 days = no restriction (venue override allows any booking)
    if (freqLimit === 0 || freqLimit === undefined || freqLimit === null) {
      return false;
    }

    for (const bookedGig of venueGigs) {
      // Calculate days between - DON'T use abs() yet, we need the sign!
      const gigDate = (() => { const _m = gig.date.match(/(\d{4})-(\d{2})-(\d{2})/); return _m ? new Date(parseInt(_m[1]), parseInt(_m[2])-1, parseInt(_m[3])) : new Date(gig.date); })();
      const bookedDate = (() => { const _m = bookedGig.date.match(/(\d{4})-(\d{2})-(\d{2})/); return _m ? new Date(parseInt(_m[1]), parseInt(_m[2])-1, parseInt(_m[3])) : new Date(bookedGig.date); })();
      const daysDiff = Math.floor((gigDate - bookedDate) / (1000 * 60 * 60 * 24));
      const absDays = Math.abs(daysDiff);
      
      if (absDays <= freqLimit) {
        return {
          blocked: true,
          lastGigDate: bookedGig.date,
          daysBetween: daysDiff, // Can be negative (before) or positive (after)
          absDaysBetween: absDays,
          daysRequired: freqLimit,
          isBeforeBookedGig: daysDiff < 0 // Negative means gig is BEFORE booked gig
        };
      }
    }

    return false;
  }

  /* The sibling of `venue.create-gigs.js`'s predicate, and it has to
     move with it: a gig that runs past midnight is still under way on
     the morning after its date, so `getGigClass` reads it as started
     rather than letting it fall through to a bookable green bubble for
     the hour it is actually on stage (2026-12-05). The widening is one
     day wide, only for a gig that wraps, and only until it ends.
     `gfGigRunsOvernight` lives in `timezone-utils.js`. */
  function isGigStartedToday(gig) {
    if (!gig.date || !gig.start_time) return false;
    const now = new Date();
    const [y, m, d] = gig.date.split('-').map(Number);
    const gigDay = new Date(y, m - 1, d);
    gigDay.setHours(0, 0, 0, 0);
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    /* Rounded, not divided: a DST boundary between the two midnights
       makes the gap 23 or 25 hours. */
    const dayDiff = Math.round((today - gigDay) / 86400000);
    if (dayDiff !== 0) {
      if (dayDiff !== 1) return false;
      if (typeof gfGigRunsOvernight !== 'function') return false;
      if (!gfGigRunsOvernight(gig)) return false;
      return !isGigEndPassed(gig);
    }
    const [h, min] = gig.start_time.split(':').map(Number);
    const startTime = new Date(y, m - 1, d, h, min, 0);
    return now >= startTime;
  }

  function formatDateForDisplay(dateStr) {
    if (!dateStr) return '';
    const [year, month, day] = dateStr.split('-').map(Number);
    const d = new Date(year, month - 1, day);
    return d.toLocaleDateString('en-US', { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' });
  }

  /* How far the calendar reaches before the artist narrows it.
   *
   * 2026-11-22, the owner, on seeing a Kansas venue from Thousand Oaks:
   * *"set default to 50 miles"*.
   *
   * The collapsed view -- what every artist sees on arrival -- filtered on
   * artist type and lineup and NOTHING else, so it showed every matching
   * open gig on the platform at any distance. That was invisible while the
   * venues were all in one metro; with venues in KS and artists in CA it
   * put a 1,370-mile gig on the calendar.
   *
   * One constant, because the Search panel has its own default (20) and
   * two numbers in two places is how they come to disagree. They are
   * deliberately different: 20 is what an artist gets when they go looking
   * and can see the control, 50 is what the page assumes before they have
   * said anything.
   *
   * A gig with no coordinates is KEPT. The failure direction matters here:
   * dropping it would silently hide a real gig because a venue's city did
   * not geocode, and an artist cannot debug an absence. Over-inclusion is
   * recoverable -- the artist sees one gig too many and narrows. */
  const DEFAULT_RADIUS_MILES = 50;

  function withinDefaultRadius(gig) {
    if (!artistData || artistData.latitude == null || artistData.longitude == null) {
      return true;    // we do not know where they are; show everything
    }
    if (gig.venue_lat == null || gig.venue_lon == null) return true;
    return haversineMiles(artistData.latitude, artistData.longitude,
                          gig.venue_lat, gig.venue_lon) <= DEFAULT_RADIUS_MILES;
  }

  function haversineMiles(lat1, lon1, lat2, lon2) {
    const R = 3958.8;
    const dLat = (lat2 - lat1) * Math.PI / 180;
    const dLon = (lon2 - lon1) * Math.PI / 180;
    const a = Math.sin(dLat/2)**2 + Math.cos(lat1 * Math.PI/180) * Math.cos(lat2 * Math.PI/180) * Math.sin(dLon/2)**2;
    return R * 2 * Math.asin(Math.sqrt(a));
  }

  function isBlastOpenForArtist(gig) {
    // is_blast_open means radius_blast_token is set — an actual blast has fired.
    // frequency_exempt alone just means frequency limits are waived for booking;
    // it does NOT mean the gig should glow amber on the calendar.
    if (!gig.is_blast_open) return false;
    // is_blast_open with no artist location — show amber (conservative: let them try)
    if (!artistData || !artistData.latitude || !artistData.longitude) return true;
    if (!gig.venue_lat || !gig.venue_lon) return true;
    const dist = haversineMiles(artistData.latitude, artistData.longitude, gig.venue_lat, gig.venue_lon);
    return dist <= (gig.blast_radius_miles || 20);
  }

  function isGigToday(gig) {
    if (!gig.date) return false;
    const [y, mo, d] = gig.date.split('-').map(Number);
    const today = new Date();
    return y === today.getFullYear() && mo === today.getMonth() + 1 && d === today.getDate();
  }

  function isGigEndPassed(gig) {
    if (!gig.date) return false;
    const [y, mo, d] = gig.date.split('-').map(Number);
    const endTimeStr = gig.end_time || gig.start_time || '23:59';
    const [h, min] = endTimeStr.split(':').map(Number);
    // An end at or before the start lands on the NEXT day. One spelling,
    // shared with `isGigStartedToday` and the venue calendar's pair.
    const dayOffset = (typeof gfGigRunsOvernight === 'function'
                       && gfGigRunsOvernight(gig)) ? 1 : 0;
    const endDate = new Date(y, mo - 1, d + dayOffset, h, min, 0);
    return new Date() > endDate;
  }

  // ── Artist blink logic ────────────────────────────────────────────────────
  // Returns {blink: true, color: '#xxx'} if this gig bubble should blink
  // for this artist, or {blink: false} if not.
  //
  // Rules:
  //  0. Active hold offer for THIS artist → ALWAYS blink purple
  //     (highest priority — they're on the clock right now).
  //  1. Cancelled/radius blast: only blink when the blast has already fired
  //     (g.is_blast_open set). No date-proximity blinking for these.
  //  2. Open gig windows (1w, 36h): blink if gig date is within the venue's
  //     configured window AND blink_enabled is on AND:
  //       a. artist is a preferred artist at this venue, OR
  //       b. venue has blast_all_enabled for that key and artist is within radius.
  function shouldBlinkForArtist(gig) {
    if (!gig || isGigEndPassed(gig)) return {blink: false};
    // Case 0: artist has an active pending offer on this gig.
    // Bypass status check since held gigs technically stay
    // status='open' but are hidden from search.
    if (gig.id && holdOfferGigIds.has(gig.id)) {
      // Blue, not the banner's purple (2026-12-02, the owner: *"when
      // they have an offer out to them, blinking blue, when they book it,
      // solid blue like before"*). The banner keeps #7c6bff -- it has no
      // neighbouring bubbles to contrast against, and the thing that had
      // to change is the calendar's own vocabulary.
      return {blink: true, color: '#3b82f6'};
    }
    if (gig.status !== 'open') return {blink: false};

    const bs = venueBlastSettings[gig.venue_id];
    const isPreferred = preferredVenues.some(
      pv => pv.venue_id === gig.venue_id && pv.status === 'approved'
    );

    // ── Case 1: actual radius blast fired (radius_blast_token set on gig) ──
    if (gig.is_blast_open) {
      const firedKey = gig.last_notification_key || 'radius_blast';
      const s = bs && bs[firedKey];
      const color = (s && s.blink_color) || '#f59e0b';
      const blinkOn = s ? s.blink_enabled : true;
      if (blinkOn) return {blink: true, color};
      return {blink: false};
    }

    if (!bs) return {blink: false}; // no settings loaded yet

    // ── Case 2: open-gig notification windows (1w and 36h only) ──────────
    const now = new Date();
    now.setHours(0, 0, 0, 0);
    const gigDate = new Date(gig.date + 'T00:00:00');
    const daysUntil = Math.round((gigDate - now) / 86400000);
    if (daysUntil < 0) return {blink: false};

    function toDays(val, unit) {
      if (unit === 'hours') return val / 24;
      if (unit === 'days')  return val;
      return val * 7;
    }

    function artistInRadius(radiusMiles) {
      if (!artistData || !artistData.latitude || !artistData.longitude) return true; // no location = show it
      if (!gig.venue_lat || !gig.venue_lon) return true;
      return haversineMiles(artistData.latitude, artistData.longitude, gig.venue_lat, gig.venue_lon) <= radiusMiles;
    }

    // Only 1w and 36h notify open gigs; check in urgency order
    for (const key of ['open_gig_36h', 'open_gig_1w']) {
      const s = bs[key];
      if (!s || !s.enabled || !s.blink_enabled) continue;
      const windowDays = toDays(s.time_value || 1, s.time_unit || 'weeks');
      if (daysUntil > windowDays) continue;

      // Preferred artist: always blink
      if (isPreferred) return {blink: true, color: s.blink_color || '#f59e0b'};

      // Non-preferred: blink only if blast_all is enabled and within radius
      if (s.blast_all_enabled && artistInRadius(s.blast_all_radius || 20)) {
        return {blink: true, color: s.blink_color || '#f59e0b'};
      }
    }

    return {blink: false};
  }

  /* Has somebody else filled this night? (2026-12-02)
   *
   * FROM THE SLOTS, which is the second version of this function. The
   * first read `gig.total_slots_count` and `gig.booked_slots_count` --
   * and `GET /gigs` does not select either. They exist on
   * `/api/artists/{id}/booked-gigs`, a different endpoint, which is how
   * they came to be in `getGigClass` at all: the `status === 'booked'`
   * branch below reads them too and is harmless when they are absent
   * (`undefined || 0` is 0, the downgrade-to-open test fails, and it
   * returns 'booked' anyway). Here the same absence inverted the answer:
   * `total > 0` was false for every gig, so no night was ever taken and
   * Aztec's Dec 5 stayed teal. CLAUDE.md names this exactly -- *"a filter
   * reading a column its query never selected looks perfectly correct and
   * filters nothing, because .get() returns None and None means 'not
   * answered'"*. The test passed because its fixture supplied the two
   * fields the real feed does not.
   *
   * `slots` IS attached to every row by `list_gigs`, unconditionally,
   * with `status` and `artist_id` per slot -- the same source
   * `artist-availability-bulk.js` names the booked act from.
   *
   * NOT `gigs.status`: it stays 'open' while every slot sits in
   * `pending_venue_approval`, and this calendar already has four other
   * readings of "is this booked" that would then disagree.
   *
   * FULLY taken, not partly: a two-slot night with one act on it still
   * needs filling, and reddening it would say "finished" about work that
   * remains.
   */
  function _nightTakenByOthers(gig) {
    const aid = parseInt(artistId, 10);
    /* The one definition of "taken", the same four statuses
       `member_availability.COMMITTED_SLOT_STATUSES` holds server-side. */
    const TAKEN = ['booked', 'pending_contract', 'awaiting_venue_contract',
                   'pending_venue_approval'];
    const slots = (gig && gig.slots) || [];
    if (slots.length) {
      let free = 0;
      let mine = 0;
      for (const s of slots) {
        if (TAKEN.indexOf(String(s.status || '')) < 0) { free++; continue; }
        if ((parseInt(s.artist_id, 10) || 0) === aid) mine++;
      }
      /* `mine` is not dead weight. `isMyGig` above would catch the
         viewer's own booking -- but it reads `myGigs`, a SEPARATE fetch
         (`/api/my/gigs`), and a paint between the two feeds landing would
         otherwise call the act's own booked night somebody else's and
         paint it red instead of blue. */
      return free === 0 && mine === 0;
    }
    /* No slot rows at all: a legacy single-slot gig keeps its act on
       `gigs.artist_id`, which is NULL on every slot-booked gig. */
    const legacy = parseInt(gig.artist_id, 10) || 0;
    return !!legacy && legacy !== aid;
  }

  function getGigClass(gig) {
    // Held gig (Jun 2026): hold_status='active'|'exhausted'. The
    // gig isn't bookable by clicking the calendar bubble — the
    // current offerer responds via the banner + inline gig-modal
    // Book/Decline; queued + declined artists can't book at all.
    // Render as 'started' (black) so the bubble looks locked. The
    // current offerer ALSO gets a blinking purple overlay via
    // shouldBlinkForArtist Case 0, which paints on top of the
    // black base — purple-blink on black reads as 'live offer'.
    if (gig.hold_status === 'active' || gig.hold_status === 'exhausted') {
      // EXCEPTION (Jun 2026): if THIS artist already booked a slot on
      // the held gig (a hold can have one artist accept while other
      // slots still cycle), paint the bubble to reflect THIS artist's
      // slot state — booked-mine (blue), pending-contract-mine
      // (awaiting venue countersign for digital contracts), or
      // pending-venue-approval (same-day approval). Without this the
      // bubble looked black/locked even to the artist who just signed
      // their contract and was actively waiting on the venue.
      const _aidHeld = parseInt(artistId);
      const _myHeldEntry = myGigs.find(mg => mg.id === gig.id);
      const _myHeldSlot = _myHeldEntry && (_myHeldEntry.slots || []).find(
        s => parseInt(s.artist_id) === _aidHeld &&
             (s.status === 'booked' || s.status === 'pending_contract' || s.status === 'awaiting_venue_contract')
      );
      if (_myHeldSlot) {
        if (_myHeldSlot.status === 'awaiting_venue_contract' || _myHeldSlot.status === 'pending_contract') {
          return 'pending-contract-mine';
        }
        return 'booked-mine';
      }
      if (_myHeldEntry && parseInt(_myHeldEntry.artist_id) === _aidHeld) {
        if (_myHeldEntry.status === 'awaiting_venue_contract' || _myHeldEntry.status === 'pending_contract') {
          return 'pending-contract-mine';
        }
        if (_myHeldEntry.status === 'booked') return 'booked-mine';
      }
      /* THE OFFEREE still gets the locked base plus the blue blink the
         render loop paints over it -- that is the one artist for whom
         this night really is closed to anything but Accept or Decline. */
      if (gig.id && holdOfferGigIds.has(gig.id)) return 'started';
      /* EVERYBODY ELSE, at a venue that books its own line-up, falls
         through to the ordinary states (2026-12-02).
         The owner: *"on the artist calendar, the gig bubbles for Aztec
         that have offers out show up Black, this isn't right. they are
         technically still collecting 'are you available' data, so we
         don't want to discourage artists from clicking on them. They
         should show green until they are officially booked which they
         show as Red."*

         He is right, and the reason the branch was written is the reason
         it has to split. The grey-black `started` paint means "there is
         nothing you can do here", which is true of a CANCELLATION
         rotation -- `book_slot` and `book_gig` both 403 a held gig, so a
         green bubble there would be a Book button that cannot work. It
         is false of a line-up offer at a `venue_books` venue, where
         nobody books anything anyway: the only gesture is "I'm
         Available", `declare_availability` takes it whatever the night's
         hold state is, and the venue wants exactly that -- a fallback
         for a decline.

         So the discriminator is the venue's booking mode, not the hold.
         `venue_books` is on this payload already (`list_gigs` selects it
         from `booking_mode.venue_books_sql`) because the bulk
         availability list needs it synchronously. */
      if (gig.venue_books) {
        // Fall through. A fully booked night still resolves to red
        // below; an unfilled one goes back to green.
      } else {
        return 'started';
      }
    }

    // Pending venue approval (same-day booking) — show cyan pulse for the requesting artist,
    // show as booked (with waitlist option) for all other artists
    const aid = parseInt(artistId);

    // Check if THIS artist has a pending_venue_approval slot — works for both
    // single-slot gigs (gig.status = pending_venue_approval, gig.artist_id = aid)
    // AND multi-slot gigs (parent gig.status stays 'open', but slot status is pending)
    const myPendingEntry = myGigs.find(mg => mg.id === gig.id && (
      mg.status === "pending_venue_approval" ||
      (mg.slots || []).some(s => s.artist_id === aid && s.status === 'pending_venue_approval')
    ));
    if (myPendingEntry) return "pending-venue-approval";

    if (gig.status === "pending_venue_approval") {
      const isMyPending = gig.artist_id && parseInt(gig.artist_id) === aid;
      if (isMyPending) return "pending-venue-approval";
      // Another artist has a pending booking — treat as booked so others see waitlist
      return "booked-other";
    }

    // For open multi-slot gigs: detect pending contract via contract_status or contract_hold.
    //
    // BUG FIX (May 15 2026): previously this short-circuited for EVERY other
    // artist viewing the gig — even on multi-slot gigs where other slots
    // were still open. So if Fridays Past held Slot 1's contract, Fifty
    // Proof saw the entire gig in pending-contract state and couldn't
    // book Slot 2. Now we only short-circuit if:
    //   (a) THIS viewer holds the pending contract  → show "mine"
    //   (b) it's a single-slot gig and ALL slots are booked or pending →
    //       the gig is effectively locked, show "pending-contract"
    // Otherwise fall through so the gig keeps rendering as open and
    // bookable for whichever slots are still available.
    if (gig.status === "open") {
      const _pendingContractStates = ['artist_signed', 'pending', 'awaiting_venue_upload'];
      const _hasPendingContract = gig.contract_hold_artist_id ||
        (gig.contract_status && _pendingContractStates.includes(gig.contract_status));
      if (_hasPendingContract) {
        const myGigEntryPC = myGigs.find(mg => mg.id === gig.id);
        const myPendingSlotPC = myGigEntryPC && (myGigEntryPC.slots || []).some(s =>
          s.artist_id === aid && (s.status === 'pending_contract' || s.status === 'awaiting_venue_contract')
        );
        const isContractHolder = gig.contract_artist_id && gig.contract_artist_id === aid;
        if (myPendingSlotPC || isContractHolder) return "pending-contract-mine";
        // Other artist: only lock the gig out if there are NO open slots
        // left. /gigs returns the full slots array, so count directly.
        const _gigSlots = gig.slots || [];
        const _openSlotsRemaining = _gigSlots.filter(s => s.status === 'open').length;
        if (_gigSlots.length === 0 || _openSlotsRemaining === 0) {
          return "pending-contract";
        }
        // Fall through — gig still has bookable open slots; render as open.
      }
    }

    // Pending contract — verify THIS specific artist holds it (not a sibling on same account)
    if (gig.status === "pending_contract" || gig.status === "awaiting_venue_contract") {
      const isArtist = gig.artist_id && parseInt(gig.artist_id) === aid;
      const isHolder = (gig.contract_hold_artist_id && parseInt(gig.contract_hold_artist_id) === aid);
      const myGigEntry2 = myGigs.find(mg => mg.id === gig.id);
      const mySlotPending = myGigEntry2 && (myGigEntry2.slots || []).some(s =>
        s.artist_id === aid && (s.status === 'pending_contract' || s.status === 'booked')
      );
      const isMyPending = isArtist || isHolder || mySlotPending;
      return isMyPending ? "pending-contract-mine" : "pending-contract";
    }

    // Check if THIS specific artist has a booked slot (not a sibling artist on same account)
    const myGigEntry = myGigs.find(mg => mg.id === gig.id);
    const isMyGig = myGigEntry && (
      (myGigEntry.artist_id && parseInt(myGigEntry.artist_id) === aid) ||
      (myGigEntry.slots || []).some(s => s.artist_id === aid && (s.status === 'booked' || s.status === 'pending_contract'))
    );

    // If THIS artist is on the waitlist — blinking blue "waitlisted"
    if (window._myWaitlistGigIds && window._myWaitlistGigIds.has(gig.id) && !isMyGig) {
      return "waitlisted-mine";
    }

    /* This artist has said they can play this date, at a venue that books
     * its own line-up (2026-11-21). Deliberately NOT blinking: a blink on
     * this calendar means "something is waiting on YOU" (a contract to
     * upload, an offer to answer), and this is the opposite -- the artist
     * has done their part and the venue has the next move. Checked after
     * the booked/pending states and `!isMyGig`, so an act that was
     * actually booked sees the booking rather than its own old answer.
     *
     * BUT NOT over a night somebody ELSE has filled (2026-12-02, the
     * owner, about Aztec's Dec 5: *"I marked it as I'm Available, but
     * it's also currently booked by another artist, so should show Red
     * gig bubble"*). "After the booked states" above was true of
     * `pending_contract` and `pending_venue_approval`, which have their
     * own branches higher up -- and false of a plain booked night, whose
     * branch is BELOW this one. So answering a night turned it teal and
     * hid the fact that it was gone, which is the worst direction for
     * this screen: the act reads its own answer as the state of the night
     * and stops looking for work that evening.
     *
     * The answer is not lost, it is outranked: the bulk list's row still
     * shows it (and still lets the act withdraw it), and this is the one
     * place the two surfaces are allowed to differ, because a calendar
     * bubble has one colour and a list row has a line of text. */
    if (window._myAvailabilityGigIds
        && window._myAvailabilityGigIds.has(gig.id) && !isMyGig
        && !_nightTakenByOthers(gig)) {
      return "available-mine";
    }

    /* AND THE OTHER ANSWER (2026-12-04). The owner: *"Fifty Proof, for
     * aztec gigs marked 4th as available and the 5th as unavailable. gig
     * bubble on 5th still shows green, so artist has no indication they
     * responded. how can we make this obvious?"*
     *
     * `window._myUnavailableGigIds` has been populated since 12-02 --
     * the bulk list reads it, the gig modal reads it for its button
     * state -- and `getGigClass` never did. So a night the act had
     * explicitly said it could not play fell through to plain `open` and
     * painted green, indistinguishable from a night nobody had looked
     * at. That is the exact conflation of silence and a no that the
     * three-state control was built to end, surviving on the one surface
     * the act actually scans.
     *
     * Same guards as `available-mine` directly above, for the same
     * reasons: `isMyGig` and `_nightTakenByOthers` both outrank the
     * act's own answer, because what the night IS matters more than what
     * the act said about it. The answer is not lost when outranked --
     * the bulk list's row still carries it and still lets them change
     * it. */
    if (window._myUnavailableGigIds
        && window._myUnavailableGigIds.has(gig.id) && !isMyGig
        && !_nightTakenByOthers(gig)) {
      return "unavailable-mine";
    }

    // For open gigs with active waitlist — check BEFORE isMyGig so a cancelled artist
    // sees the waitlist bubble, not their old booked-mine bubble
    if (gig.status === "open" && gig.has_active_waitlist && !isMyGig) {
      return "waitlist-pending";
    }

    if (isMyGig) {
      // If the gig has started (or ended), show black "started" bubble — no more actions
      if (isGigStartedToday(gig) || isGigEndPassed(gig)) return "started";
      // Check if artist's slot is pending_contract — show blinking pending, not solid booked
      const myGigE = myGigs.find(mg => mg.id === gig.id);
      const myPendingSlot = myGigE && (myGigE.slots || []).some(s =>
        s.artist_id === aid && (s.status === 'pending_contract' || s.status === 'awaiting_venue_contract')
      );
      if (myPendingSlot) return "pending-contract-mine";
      return "booked-mine";
    }

    if (gig.status === "booked") {
      // Only show red "booked" bubble when ALL slots are booked
      const totalSlots = gig.total_slots_count || 0;
      const bookedSlots = gig.booked_slots_count || 0;
      if (totalSlots > 0 && bookedSlots < totalSlots) {
        return "open";
      }
      // If gig started, show black regardless
      if (isGigStartedToday(gig) || isGigEndPassed(gig)) return "started";
      return "booked-other";
    }

    if (gig.status === "open" && isGigStartedToday(gig)) {
      if (!isGigEndPassed(gig)) return "open";
      return "started";
    }

    const venueStatus = preferredVenues.find(v => v.venue_id === gig.venue_id);

    if (gig.status === "open" && !isGigEndPassed(gig)) {
      if (gig.has_active_waitlist) {
        return "waitlist-pending";
      }
      // blast-open removed — all open gigs show as green regardless of blast status
    }

    /* Two booking gates that are not gates here (2026-11-21).
     *
     * `blocked` means "this date is not available to you", and the bulk
     * availability list reads this same function for its per-row state --
     * so a wrong `blocked` does not merely mislabel a bubble, it refuses
     * a date the server would accept. At a venue that books its own
     * line-up neither of these reasons holds:
     *
     *   - revoked/denied preferred status: the date is still THERE for
     *     this act, which is what `blocked` (grey, struck through) would
     *     deny. It is no longer answerable by them -- 2026-11-23 put
     *     `block_if_not_roster` on `declare_availability`, and the
     *     reasoning written here on 11-21 (and the sentence
     *     `venue_preferred_revoked` carried to the venue) went stale that
     *     day; both were corrected on 12-03. The CONTROL is now gated on
     *     the server's own `availability_block` / the row's
     *     `can_declare_availability`, in `gig-modal.js` and
     *     `artist-availability-bulk.js`, so a wrong answer there is a
     *     missing button and not a mislabelled night. This branch keeps
     *     deciding only the paint, and `open` is the honest paint: the
     *     venue may still pick this act, and an act holding a live
     *     availability row from before the revocation needs the night
     *     reachable to withdraw it.
     *   - the frequency limit (below): it governs artist self-booking,
     *     and `venue_lineup.finalize` has no frequency gate -- the venue
     *     may pick whoever it likes, however recently they played.
     *
     * Type and lineup mismatch still block, and so does a ban: those are
     * the venue's own stated requirements, not artifacts of a booking
     * mechanism this venue does not use. */
    if (venueStatus && !gig.venue_books
        && (venueStatus.status === "revoked" || venueStatus.status === "denied")) {
      return "blocked";
    }

    if (gig.status === "open") {
      if (venueStatus && venueStatus.status === "approved" && !gig.venue_books) {
        // Check freq exemption — multiple sources:
        // 1. gig.frequency_exempt: set when a blast email fired for this gig
        // 2. gig.is_blast_open: radius blast token present
        // 3. blastWindowExempt: gig is within venue's configured notification window
        //    (open_gig_36h or open_gig_1w). When a preferred artist would be notified
        //    by the blast, frequency limits are waived — they should be able to book.
        const gigFreqExempt = !!(gig.frequency_exempt || gig.is_blast_open);

        let blastWindowExempt = false;
        if (!gigFreqExempt) {
          const bs = venueBlastSettings[gig.venue_id];
          if (bs) {
            const _now = new Date(); _now.setHours(0, 0, 0, 0);
            const _gd  = new Date(gig.date + 'T00:00:00');
            const _days = Math.round((_gd - _now) / 86400000);
            if (_days >= 0) {
              for (const _k of ['open_gig_36h', 'open_gig_1w']) {
                const _s = bs[_k];
                if (!_s || !_s.enabled) continue;
                const _w = _s.time_unit === 'hours' ? _s.time_value / 24
                         : _s.time_unit === 'days'  ? _s.time_value
                         : _s.time_value * 7;
                if (_days <= _w) { blastWindowExempt = true; break; }
              }
            }
          }
        }

        const freqExempt = gigFreqExempt || blastWindowExempt;
        const freqCheck  = freqExempt ? null : isGigBlockedByFrequency(gig);
        if (freqCheck && freqCheck.blocked === true) {
          return "blocked";
        }
      }
      return "open";
    }

    return "blocked";
  }

  // Returns a descriptive tooltip for each calendar bubble
  function getGigHoverTitle(g, gigClass) {
    const aid = parseInt(artistId);
    switch (gigClass) {
      case 'booked-mine':
        return '💙 Your Gig is Booked!';
      case 'booked-other': {
        // Check if a slot (not just parent gig) has pending_venue_approval status
        const hasPendingSlot = (g.slots || []).some(s => s.status === 'pending_venue_approval');
        if (g.status === 'pending_venue_approval' || hasPendingSlot) {
          const artistName = g.artist_name || (g.slots||[]).find(s=>s.status==='pending_venue_approval')?.artist_name || 'an artist';
          return `⏳ ${artistName} has a booking request pending venue approval — join the waitlist!`;
        }
        const artistName = g.artist_name || 'another artist';
        if (myWaitlistGigIds.has(g.id)) {
          return `🔴 This gig is booked by ${artistName} — but you are on the waitlist!`;
        }
        return `🔴 This gig is booked by ${artistName}`;
      }
      case 'open':
        /* 2026-11-21, the owner: *"get rid of the book this gig now
         * language when it doesn't make sense."* At a venue that books its
         * own line-up this bubble is the one an act has NOT answered yet,
         * and "book it now" is the single thing it cannot do -- all three
         * booking doors 409. The action is the "I'm Available" button
         * inside the modal this bubble opens. */
        return g.venue_books
          ? '🟢 Open — this venue picks its own line-up. Click to tell them you can play.'
          : '🟢 This gig is Open — book it now!';
      case 'started':
        return '⏱️ This gig has already started';
      case 'pending-venue-approval':
        return '⏳ Awaiting venue approval for your booking request';
      case 'pending-contract-mine': {
        const cs = g.contract_status || '';
        return (cs === 'artist_signed' || cs === 'fully_signed') ? '📋 Waiting on Venue to countersign...' : '📋 Upload your signed contract!';
      }
      case 'pending-contract':
        return '📋 Contract in progress with another artist';
      case 'waitlist-pending':
        if (myWaitlistOfferGigIds.has(g.id)) {
          const _exp = myWaitlistOfferExpiry[g.id];
          /* 2026-11-25, two defects in one sentence.
             `new Date(_exp)` parsed a stored naive-UTC timestamp as
             LOCAL, so a Pacific act was told its offer had eight hours
             MORE than it did -- the dangerous direction, and the same
             bug the venue's copy of this banner fixed in Jun 2026, on a
             page that loads the very same `_utcMs`. And the window has
             been venue-chosen since 11-23, so `${hours} hours` read
             "167 hours to book"; `remainingText` is the one speller,
             shared with the offer email the act is being sent to. */
          const _expMs = _exp
            ? ((typeof _utcMs === 'function') ? _utcMs(_exp) : Date.parse(String(_exp).replace(' ', 'T') + 'Z'))
            : NaN;
          /* An expiry in the PAST is not a deadline either. The
             sweep clears the row within the hour, but until it runs
             `_hoursLeft` is negative, which fell into the `<= 3` arm and
             told the act it had "until 4:30 PM" to book a gig whose
             offer had already lapsed. */
          if (_exp && !isNaN(_expMs) && _expMs <= Date.now()) {
            return '⌛ Your window to book this gig has closed — the venue has been told.';
          }
          if (_exp && !isNaN(_expMs)) {
            const _expDate = new Date(_expMs);
            const _hoursLeft = (_expMs - Date.now()) / 3600000;
            const _timeStr = _expDate.toLocaleTimeString([], {hour: 'numeric', minute:'2-digit'});
            const _window = _hoursLeft <= 3
              ? `until ${_timeStr}`
              : ((window.gfLineupRow && window.gfLineupRow.remainingText)
                  ? window.gfLineupRow.remainingText(_hoursLeft)
                  : `${Math.round(_hoursLeft)} hours`);
            return `🎯 Gig just opened and you're next on the waitlist! You have ${_window} to book — check your email!`;
          }
          return '🎯 Gig just opened and you\'re next on the waitlist! Check your email to book!';
        }
        if (myWaitlistGigIds.has(g.id)) {
          return '⏳ You are on the waitlist! Another artist is being contacted first — you will be notified if they decline.';
        }
        return '🔴 Gig just opened — waitlisted artists are being contacted first. Check back soon!';
      case 'blast-open':
        return ''; // handled separately with detailed blast info
      case 'blocked': {
        // Determine WHY it's blocked
        const venueStatus = preferredVenues.find(v => v.venue_id === g.venue_id);
        if (venueStatus && venueStatus.status === 'banned') {
          return g.venue_books
            ? `🚫 You are not permitted to perform at this venue`
            : `🚫 You are not permitted to book at this venue`;
        }
        if (venueStatus && (venueStatus.status === 'revoked' || venueStatus.status === 'denied')) {
          return `⛔ ${venueStatus.status === 'revoked' ? 'Your preferred status was revoked' : 'Your preferred status request was denied'} at this venue`;
        }
        if (artistData && g.artist_type && artistData.artist_type !== g.artist_type) {
          return `⛔ You are not the right type of Artist for this gig — requires ${g.artist_type}`;
        }
        if (g.artist_type === 'Live Band' && g.band_formats && artistData && artistData.band_formats) {
          const reqFmts = g.band_formats.split(',').map(f => f.trim());
          const myFmts = artistData.band_formats.split(',').map(f => f.trim());
          if (!reqFmts.some(rf => myFmts.includes(rf))) {
            return `⛔ Your lineup doesn't match — this gig requires: ${reqFmts.join(', ')}`;
          }
        }
        if (venueStatus && venueStatus.status === 'approved') {
          // Check if frequency is waived — same logic as getGigClass
          const _gigFE = !!(g.frequency_exempt || g.is_blast_open);
          let _blastWE = false;
          if (!_gigFE) {
            const _bs = venueBlastSettings[g.venue_id];
            if (_bs) {
              const _now2 = new Date(); _now2.setHours(0,0,0,0);
              const _gd2  = new Date(g.date + 'T00:00:00');
              const _days2 = Math.round((_gd2 - _now2) / 86400000);
              if (_days2 >= 0) {
                for (const _k2 of ['open_gig_36h', 'open_gig_1w']) {
                  const _s2 = _bs[_k2];
                  if (!_s2 || !_s2.enabled) continue;
                  const _w2 = _s2.time_unit === 'hours' ? _s2.time_value / 24
                            : _s2.time_unit === 'days'  ? _s2.time_value
                            : _s2.time_value * 7;
                  if (_days2 <= _w2) { _blastWE = true; break; }
                }
              }
            }
          }
          if (_gigFE || _blastWE) {
            // Unreachable at a venue_books venue now that `getGigClass`
            // stops returning "blocked" for a frequency reason there, but
            // worded for the mode anyway: this switch is also the bulk
            // list's reason text, and a tooltip that outlives its branch
            // is how the wrong word gets back in.
            return g.venue_books
              ? `🟢 Open — tell this venue you can play it; they pick the line-up.`
              : `🟢 Frequency limits waived — book this gig now!`;
          }
          const freqCheck = isGigBlockedByFrequency(g);
          if (freqCheck && freqCheck.blocked === true) {
            const freqDays = freqCheck.daysRequired;
            const lastDate = freqCheck.lastGigDate ? new Date(freqCheck.lastGigDate + 'T00:00:00').toLocaleDateString('en-US', {month:'short', day:'numeric'}) : 'recently';
            return `⛔ Frequency limit: this venue allows 1 gig every ${freqDays} day${freqDays !== 1 ? 's' : ''}. You have a gig booked on ${lastDate}`;
          }
        }
        return '⛔ This gig is not available to you';
      }
      default:
        return '';
    }
  }

  function renderMyGigs() {
    const el = document.getElementById("myGigs");
    if (!el) return;
  
    if (!myGigs.length) {
      el.innerHTML = "<em>No gigs booked yet.</em>";
      return;
    }
  
    el.innerHTML = myGigs.map(g => {
      const time =
        g.start_time && g.end_time
          ? `${formatTime12Hour(g.start_time)} – ${formatTime12Hour(g.end_time)}`
          : g.start_time
          ? formatTime12Hour(g.start_time)
          : "";
  
      // Build address parts, filtering out null/empty values
      const addressParts = [
        g.address_line_1,
        g.address_line_2,
        g.city && g.state ? `${g.city}, ${g.state}` : (g.city || g.state),
        g.postal_code && g.postal_code !== 'null' ? g.postal_code : null
      ].filter(Boolean).join(", ");
  
      return `
        <div class="my-gig" style="padding: 12px; margin-bottom: 8px; background: rgba(255,255,255,0.03); border-radius: 8px;">
          <strong>${esc(g.date || '')}</strong>
          · ${esc(time || '')}
          · <a href="/app/venue-profile.html?venue_id=${parseInt(g.venue_id, 10) || 0}" target="_blank">
              <strong>${esc(g.venue_name || '')}</strong>
            </a>
          ${addressParts ? `· ${esc(addressParts)}` : ''}
        </div>
      `;
    }).join("");
  }
  
  /* ---------------- LOAD DATA ---------------- */

  /* HOW FAR THIS ACT WILL TRAVEL, read off the box beside the month.
   *
   * Saved on the ARTIST, not in `localStorage` (2026-12-03, the owner:
   * *"make it stick to that artist, if i'm logged in and set it to 100,
   * always default that setting to 100."*). One account can own several
   * acts, so browser storage would hand a three-band account one radius
   * for all three and lose it on the next device -- the
   * `_artist_for_user` trap in another costume. The server resolves the
   * default from the same column, so the FIRST paint is already at the
   * saved number instead of rendering at 20 and then jumping.
   *
   * Clamped here as well as on the server. Not belt-and-braces for its
   * own sake: a `number` input lets a person type 500, and sending it
   * would read as a national search that silently became 100. It clamps
   * UP to 1 -- 0 never means "no limit".
   */
  function _abgRadius() {
    const el = document.getElementById('calRadius');
    const v = el && el.value !== '' ? parseInt(el.value, 10) : NaN;
    if (!Number.isFinite(v)) return 20;
    return Math.max(1, Math.min(100, v));
  }

  /* Put the act's saved number IN the box. The server has already
     filtered this load by it, so this only makes the control agree with
     the calendar it produced -- without it the box would read 20 over a
     calendar filtered at 100. Failure leaves the markup's 20, which is
     what the server falls back to as well. */
  async function _abgShowSavedRadius() {
    const el = document.getElementById('calRadius');
    if (!el || !artistId || el.dataset.synced) return;
    try {
      const r = await fetch('/api/artists/' + encodeURIComponent(artistId)
                            + '/calendar-radius', { credentials: 'include' });
      if (!r.ok) return;
      const d = await r.json();
      const v = parseInt(d && d.radius_miles, 10);
      if (Number.isFinite(v)) {
        el.value = String(Math.max(1, Math.min(100, v)));
        el.dataset.synced = '1';
      }
    } catch (e) { /* the markup's 20 stands, as it does on the server */ }
  }

  async function _abgSaveRadius(v) {
    if (!artistId) return;
    try {
      await fetch('/api/artists/' + encodeURIComponent(artistId)
                  + '/calendar-radius', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ radius_miles: v })
      });
    } catch (e) {
      /* The filter still applies to THIS visit -- `loadGigs` sends the
         number regardless. Only the remembering failed, and an alert
         over a calendar preference would be noise. */
      console.warn('could not save calendar radius:', e);
    }
  }

  /* Wired once.
   *
   * `change` rather than `input`, so typing "100" does not fire three
   * fetches on the way (1, 10, 100) -- the middle of which would
   * briefly empty the calendar. ENTER commits explicitly (the owner:
   * *"make the Mile Radius text box lock in with ENTER key pressed"*):
   * most browsers fire `change` on Enter in a number input, but not all
   * do it reliably, and somebody who presses Enter and sees nothing
   * happen has been told the control is broken. Both paths run the one
   * `commit`, guarded by `_busy`, so Enter followed by the blur's own
   * `change` cannot fetch the calendar twice.
   */
  function _abgWireRadius() {
    const el = document.getElementById('calRadius');
    if (!el || el.dataset.wired) return;
    el.dataset.wired = '1';

    let _busy = false;
    const commit = async () => {
      if (_busy) return;
      _busy = true;
      try {
        const v = _abgRadius();
        el.value = String(v);
        await _abgSaveRadius(v);
        await loadGigs();
        if (typeof renderCalendar === 'function') renderCalendar();
      } finally { _busy = false; }
    };

    el.addEventListener('change', commit);
    el.addEventListener('keydown', (ev) => {
      if (ev.key !== 'Enter') return;
      /* A number input inside a form would submit the page. */
      ev.preventDefault();
      el.blur();
      commit();
    });
  }

  async function loadGigs() {
    /* `?artist_id=` so the server can answer per ARTIST, not per account
       (2026-11-22). A hand-booking venue's dates belong to its preferred
       roster, and the owner's own account holds three artists AND one such
       venue -- so an account-level answer said "you own the place" and
       left the venue's calendar sitting on an unrelated artist's. */
    /* ...and `radius_miles`, so the calendar is about a PLACE
       (2026-12-03). It had no distance rule at all until this date --
       the owner assumed one existed, and `roster_only_sql` hiding
       hand-booking venues had been reading as one. The server clamps
       to 0-100 and treats 0 as no limit, so a tampered or stale value
       cannot empty the calendar; this only has to send what the box
       says. */
    allGigs = await apiGet(
      `/gigs?artist_id=${artistId}&radius_miles=${_abgRadius()}`);
    // 2026-11-20: belt to the server's braces. `GET /api/gigs` filters
    // unpublished gigs now, but it did not when drafts shipped -- it
    // SELECTs `hold_status` and leaves the held-gig decision to
    // `getGigClass` below, so there was no server-side visibility rule
    // here to extend and a draft reached this calendar. Unlike a held
    // gig, which is rendered as locked, a draft must not appear at all:
    // nobody outside the venue is supposed to know the date exists.
    allGigs = (allGigs || []).filter(g => Number(g.is_draft) !== 1);
    _abgWireRadius();
    _abgShowSavedRadius();
    gigs = [...allGigs]; // Copy for filtering
    // Fetch blast/blink settings for any new venues not yet cached
    await loadVenueBlastSettings();
    // Hold-offer gig ids for THIS artist — drives the immediate
    // blue-blink on the calendar bubble (vs. waiting for the banner's
    // 60s poll to fire). Filter by artist_id since /api/me/hold-offers
    // returns offers across every artist the user has access to.
    await loadHoldOfferGigIds();
  }

  async function loadHoldOfferGigIds() {
    try {
      const res = await fetch('/api/me/hold-offers', { credentials: 'include' });
      if (!res.ok) { holdOfferGigIds = new Set(); return; }
      const data = await res.json();
      const aid = parseInt(artistId, 10);
      holdOfferGigIds = new Set(
        (data.offers || [])
          .filter(o => parseInt(o.artist_id, 10) === aid)
          .map(o => parseInt(o.gig_id, 10))
      );
    } catch (_) {
      holdOfferGigIds = new Set();
    }
  }

  async function loadMyGigs() {
    myGigs = await apiGet(`/api/my/gigs?artist_id=${artistId}`);
    renderMyGigs();
    // Also refresh waitlist membership for hover titles
    try {
      const wlRes = await fetch(`/api/artists/${artistId}/waitlist`, { credentials: 'include' });
      if (wlRes.ok) {
        const wlItems = await wlRes.json();
        myWaitlistGigIds = new Set((wlItems || []).map(w => w.gig_id));
        myWaitlistOfferGigIds = new Set((wlItems || []).filter(w => w.has_offer || w.offer_sent).map(w => w.gig_id));
        myWaitlistOfferExpiry = {};
        (wlItems || []).filter(w => (w.has_offer || w.offer_sent) && w.offer_expires_at).forEach(w => {
          myWaitlistOfferExpiry[w.gig_id] = w.offer_expires_at;
        });
      }
    } catch (_e) {}
  }  

  async function loadVenueFrequencies() {
    const venueIds = [...new Set(gigs.map(g => g.venue_id))];
    
    for (const venueId of venueIds) {
      try {
        const res = await fetch(`/api/venues/${venueId}/frequency`, {
          credentials: "include"
        });
        if (res.ok) {
          const data = await res.json();
          venueFrequencies[venueId] = data.artist_frequency_days;
        }
      } catch (e) {
        console.error(`Failed to load frequency for venue ${venueId}:`, e);
      }
    }
  }

  async function loadPreferredVenues() {
    try {
      preferredVenues = await apiGet(`/api/artist/preferred-venues?artist_id=${artistId}`);
      // Build pay override lookup
      venuePayOverrides = {};
      preferredVenues.forEach(pv => {
        if (pv.status === 'approved' && pv.pay_dollars_override != null) {
          venuePayOverrides[pv.venue_id] = parseFloat(pv.pay_dollars_override) + parseFloat(pv.pay_cents_override || 0) / 100;
        }
      });
      // Use venue's frequency override for this artist when set (0 = no restriction)
      preferredVenues.forEach(pv => {
        if (pv.venue_id != null && pv.frequency_days_override !== undefined && pv.frequency_days_override !== null) {
          venueFrequencies[pv.venue_id] = Number(pv.frequency_days_override);
        }
      });
      // renderPreferredSection(); // DISABLED - Preferred status now shown in Activity Center
    } catch (e) {
      console.error('❌ v97: Failed to load preferred venues:', e);
      // If this call is forbidden, treat it as no access to this artist
      showNoArtistAccessAndStop();
      throw e;
    }
  }

  // Get effective pay: MAX of published gig pay vs venue's override for this artist
  /* The gig's figure, override-aware -- or `null` when the gig states
     none. 2026-11-20: `parseFloat(gig.pay) || 0` made "no price set" and
     "a charity night" into the same zero, which the three `> 0` gates
     below then rendered as an em dash. An override is a MAX over a figure
     and cannot rescue an absent base. */
  function getEffectivePay(gig) {
    const stated = window.gfFirstStated
      ? window.gfFirstStated(gig.pay) : (gig.pay == null ? null : gig.pay);
    if (stated === null || stated === undefined) return null;
    const gigPay = Number(stated);
    const overridePay = venuePayOverrides[gig.venue_id] || 0;
    return Math.max(gigPay, overridePay);
  }

  // Fetch blast/blink settings for all unique venues in gig list
  async function loadVenueBlastSettings() {
    const venueIds = [...new Set(gigs.map(g => g.venue_id).filter(Boolean))];
    await Promise.all(venueIds.map(async vid => {
      if (venueBlastSettings[vid]) return; // already cached
      try {
        const res = await fetch(`/api/venues/${vid}/blast-settings/public`, { credentials: 'include' });
        if (res.ok) venueBlastSettings[vid] = await res.json();
      } catch (_e) {}
    }));
  }

  // v94: Load artist data for type matching
  async function loadArtistData() {
    try {
      artistData = await apiGet(`/api/artists/${artistId}`);
      window._artistData = artistData;
      // Set timezone from artist's state
      if (artistData && artistData.state && typeof setTimezoneFromState === 'function') {
        setTimezoneFromState(artistData.state);
      }
      // Seed the search filters from this act, so the first screen shows
      // the gigs they can actually book (2026-11-19).
      _seedPillsFromArtist(artistData);
      // (The Find Venues href is stamped at the top of this module, from
      // the URL, before any fetch -- see _stampFindVenuesLink. It used to
      // be here, which made it lose a race against first paint.)
    } catch (e) {
      console.error('v94: Failed to load artist data:', e);
      artistData = null;
    }
  }

  async function getPreferredStatus(venueId) {
    const res = await fetch(`/venues/${venueId}/preferred-status?artist_id=${artistId}`, {
      credentials: "include"
    });
    if (!res.ok) return { status: null };
    return res.json();
  }

  /* ---------------- PREFERRED SECTION ---------------- */

  function renderPreferredSection() {
    if (!preferredEl) return;

    const pending = preferredVenues.filter(v => v.status === "pending");
    const approved = preferredVenues.filter(v => v.status === "approved");
    const denied = preferredVenues.filter(v => v.status === "denied");

    preferredEl.innerHTML = `
      <h3>Preferred Artist Status</h3>

      <div class="preferred-status-section">
        <div class="status-row" onclick="togglePreferredList('approved')" style="cursor: pointer; padding: 12px; background: rgba(16, 185, 129, 0.1); border: 1px solid rgba(16, 185, 129, 0.3); border-radius: 8px; margin-bottom: 8px;">
          <div style="display: flex; justify-content: space-between; align-items: center;">
            <span style="color: #10b981; font-weight: 600;">✓ Approved (${approved.length})</span>
            <span id="approved-arrow" style="color: #10b981;">▼</span>
          </div>
        </div>
        <div id="approved-list" class="venue-list" style="display: none; margin-bottom: 16px; padding-left: 12px;">
          ${approved.length ? approved.map(v => `
            <div style="padding: 6px 0;">
              <a href="/app/venue-profile.html?venue_id=${parseInt(v.venue_id, 10) || 0}" target="_blank" style="color: var(--accent-cyan);">
                ${(typeof esc === 'function' ? esc(v.venue_name) : String(v.venue_name || '').replace(/[<>&"']/g, c => ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'}[c])))}
              </a>
            </div>
          `).join("") : "<em style='color: var(--text-muted);'>None</em>"}
        </div>

        <div class="status-row" onclick="togglePreferredList('pending')" style="cursor: pointer; padding: 12px; background: rgba(245, 158, 11, 0.1); border: 1px solid rgba(245, 158, 11, 0.3); border-radius: 8px; margin-bottom: 8px;">
          <div style="display: flex; justify-content: space-between; align-items: center;">
            <span style="color: #f59e0b; font-weight: 600;">⏳ Pending (${pending.length})</span>
            <span id="pending-arrow" style="color: #f59e0b;">▼</span>
          </div>
        </div>
        <div id="pending-list" class="venue-list" style="display: none; margin-bottom: 16px; padding-left: 12px;">
          ${pending.length ? pending.map(v => `
            <div style="padding: 6px 0;">
              <a href="/app/venue-profile.html?venue_id=${parseInt(v.venue_id, 10) || 0}" target="_blank" style="color: var(--accent-cyan);">
                ${(typeof esc === 'function' ? esc(v.venue_name) : String(v.venue_name || '').replace(/[<>&"']/g, c => ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'}[c])))}
              </a>
            </div>
          `).join("") : "<em style='color: var(--text-muted);'>None</em>"}
        </div>

        <div class="status-row" onclick="togglePreferredList('denied')" style="cursor: pointer; padding: 12px; background: rgba(239, 68, 68, 0.1); border: 1px solid rgba(239, 68, 68, 0.3); border-radius: 8px; margin-bottom: 8px;">
          <div style="display: flex; justify-content: space-between; align-items: center;">
            <span style="color: #ef4444; font-weight: 600;">✗ Denied (${denied.length})</span>
            <span id="denied-arrow" style="color: #ef4444;">▼</span>
          </div>
        </div>
        <div id="denied-list" class="venue-list" style="display: none; margin-bottom: 16px; padding-left: 12px;">
          ${denied.length ? denied.map(v => `
            <div style="padding: 6px 0;">
              <a href="/app/venue-profile.html?venue_id=${parseInt(v.venue_id, 10) || 0}" target="_blank" style="color: var(--accent-cyan);">
                ${(typeof esc === 'function' ? esc(v.venue_name) : String(v.venue_name || '').replace(/[<>&"']/g, c => ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'}[c])))}
              </a>
            </div>
          `).join("") : "<em style='color: var(--text-muted);'>None</em>"}
        </div>
      </div>
    `;
  }

  // Toggle function for collapsible lists
  window.togglePreferredList = function(status) {
    const list = document.getElementById(`${status}-list`);
    const arrow = document.getElementById(`${status}-arrow`);
    
    if (list.style.display === "none") {
      list.style.display = "block";
      arrow.textContent = "▲";
    } else {
      list.style.display = "none";
      arrow.textContent = "▼";
    }
  };

  /* ---------------- RENDER CALENDAR ---------------- */

  function renderCalendar() {
    // Reveal (or hide) the "Mark Available Dates" header button for the
    // gigs now loaded. Here rather than in the init file because this is
    // the one function that runs after every load, filter and refresh;
    // the init file runs once, before any gig exists. See
    // artist-availability-bulk.js.
    if (typeof window._abgSyncAvailBulkBtn === 'function') {
      try { window._abgSyncAvailBulkBtn(); } catch (_) {}
    }
    calendarEl.innerHTML = "";

    const year = currentDate.getFullYear();
    const month = currentDate.getMonth();

    monthLabel.textContent = currentDate.toLocaleString("default", {
      month: "long",
      year: "numeric"
    });
    
    // Get today's date for comparison
    const today = new Date();
    today.setHours(0, 0, 0, 0);

    getMonthDays(year, month).forEach((day, _dayIdx) => {
      const iso = `${day.getFullYear()}-${String(day.getMonth()+1).padStart(2,'0')}-${String(day.getDate()).padStart(2,'0')}`;
      const cell = document.createElement("div");
      cell.className = "day calendar-day";        // .calendar-day is the hook the external-gig injector looks for (2026-08-01)
      cell.setAttribute("data-date", iso);        // date the ext-gig injector needs to target this cell
      
      // Check if day is in current month
      const isCurrentMonth = day.getMonth() === month;
      if (!isCurrentMonth) {
        cell.classList.add("other-month");
      }
      
      // Check if this date is in the past
      const dayDate = new Date(day);
      dayDate.setHours(0, 0, 0, 0);
      const isPast = dayDate < today;
      
      if (isPast) {
        cell.classList.add("past-date");
      }
      
      if (dayDate.getTime() === today.getTime()) {
        cell.classList.add("today");
      }
      
      // Outlook-style month boundary label — prefix "Aug" (etc.) on:
      //   • the 1st of every visible month (target + spillover), AND
      //   • the very first cell in the grid so top-left spillover
      //     (e.g. "Jul 26" when viewing August) reads its month.
      const dayNumber = document.createElement("div");
      dayNumber.className = "day-number";
      const _isFirstCell = _dayIdx === 0;
      if (day.getDate() === 1 || _isFirstCell) {
        const monAbbr = day.toLocaleString("default", { month: "short" });
        dayNumber.textContent = monAbbr + " " + day.getDate();
        dayNumber.classList.add("month-boundary");
      } else {
        dayNumber.textContent = day.getDate();
      }
      cell.appendChild(dayNumber);

      // Get and sort gigs for this day (earliest to latest)
      const dayGigs = gigs.filter(g => g.date === iso).sort((a, b) => {
        return a.start_time.localeCompare(b.start_time);
      });

      if (dayGigs.length > 0) {
        // Create scrollable container for gigs
        const gigsContainer = document.createElement("div");
        gigsContainer.className = "gigs-container";
        
        dayGigs.forEach(g => {
          const div = document.createElement("div");
          const gigClass = getGigClass(g);
          div.className = `gig ${gigClass}`;
          const icons = { 'Live Band': '🎸', 'DJ': '🎧', 'Comedian': '🎤', 'Trivia Host': '🧠', 'Open Mic MC':'🎙️', 'Karaoke MC':'🎶' };
          const icon = icons[g.artist_type] || '🎵';
          // For booked gigs, show the artist's actual slot time
          let bubbleTime = g.start_time;
          if (gigClass === 'booked-mine') {
            const myGigEntry = myGigs.find(mg => mg.id === g.id);
            if (myGigEntry && myGigEntry.start_time) bubbleTime = myGigEntry.start_time;
          }
          /* A LEADING MARKER FOR THE ACT'S OWN ANSWER (2026-12-04).
           * The bubble is an icon, a time and a venue -- it never says
           * what the act did, so colour was the only cue and the owner
           * is colour-blind. These two glyphs are the same pair the bulk
           * list uses in words ("You Said You Are Available" / "You Said
           * You Can't Play"), so the two surfaces agree. */
          const _answered = gigClass === 'available-mine' ? '\u2713 '
                          : gigClass === 'unavailable-mine' ? '\u2715 '
                          : '';
          div.textContent =
            `${_answered}${icon} ${formatTime12Hour(bubbleTime)} · ${g.venue_name}`;
          // Set hover title for all bubble types (blast-open handled separately below)
          if (gigClass !== 'blast-open') {
            const ht = getGigHoverTitle(g, gigClass);
            if (ht) div.title = ht;
          }
          if (gigClass === 'pending-contract-mine') {
            const cs = g.contract_status;
            // For multi-slot: check myGigs slot status too
            const _myGigE = myGigs.find(mg => mg.id === g.id);
            const _mySlot = _myGigE && (_myGigE.slots || []).find(s =>
              s.artist_id === parseInt(artistId) &&
              (s.status === 'pending_contract' || s.status === 'awaiting_venue_contract')
            );
            const _waitingOnVenue = cs === 'artist_signed' || cs === 'fully_signed' ||
              g.status === 'awaiting_venue_contract' ||
              (_mySlot && _mySlot.status === 'pending_contract');
            div.title = _waitingOnVenue ? 'Waiting on Venue...' : 'Upload Contract!';
          }
          // Availability declared — steady teal, no animation. See
          // `getGigClass`: a blink here would read as "act now".
          if (gigClass === 'available-mine') {
            div.style.cssText = 'background: linear-gradient(135deg, #0d9488, #0f766e) !important; color: #fff !important; cursor: pointer;';
            div.title = "You told this venue you can play this date. They choose the line-up.";
          }
          /* SAID NO: THE SAME TEAL, CROSSED OUT IN WHITE.
           *
           * 2026-12-04, the owner's own design: *"what about coloring at
           * the same as if the artist marked it as they are available
           * but put white stripes through it so it's like crossed out?"*
           *
           * Better than the slate this replaced, for a reason worth
           * keeping: both bubbles are the act's OWN ANSWER, so they
           * belong to the same colour, and the difference between yes
           * and no is carried by a PATTERN rather than a hue. The owner
           * is colour-blind -- stripes are the one cue that survives any
           * colour vision, where slate-versus-teal is exactly the
           * comparison that does not.
           *
           * It also keeps the calendar's reds honest. The act's no is
           * `#ef4444` everywhere else on the site, but on THIS calendar
           * that red is `booked-other` -- a night somebody else has --
           * and reusing it would make "I said no" and "taken" the same
           * bubble: two different facts needing two different actions.
           *
           * `repeating-linear-gradient` at -45deg is the technique
           * `.calendar .gig.cancelled` already uses on both calendars,
           * so this is that page's own vocabulary rather than a new one.
           *
           * The teal keeps the MAJORITY of each band (3px of white per
           * 13px) and the words carry a shadow, because this bubble is
           * 0.7rem text over its own background: a 50/50 hatch lightens
           * the ground until the venue name stops being readable, which
           * would trade one invisible answer for another. The stripes
           * only have to be unmistakable, not dominant.
           *
           * NB the comment sits ABOVE the statement rather than inside
           * the concatenation. A `/* *\/` in the middle of a built-up
           * string is valid JS and breaks every source matcher that
           * reads this file -- that has cost three suites here already. */
          if (gigClass === 'unavailable-mine') {
            div.style.cssText =
              'background: repeating-linear-gradient(-45deg,'
              + ' rgba(255,255,255,0.72) 0, rgba(255,255,255,0.72) 3px,'
              + ' #0d9488 3px, #0d9488 13px) !important;'
              + ' color: #ffffff !important; cursor: pointer;'
              + ' text-shadow: 0 1px 2px rgba(0,0,0,0.95),'
              + ' 0 0 4px rgba(0,0,0,0.85) !important;'
              + ' font-weight: 700;';
            div.title = "You told this venue you cannot play this date. "
              + "Open it to change your answer.";
          }
          // Waitlist active — red blinking bubble
          if (gigClass === 'waitlisted-mine') {
            div.style.cssText = 'background: linear-gradient(135deg, #3b82f6, #2563eb) !important; animation: gig-blast-pulse 1.2s ease-in-out infinite !important; color: #fff !important; cursor: pointer;';
            div.title = "You're waitlisted for this gig!";
          }
          if (gigClass === 'waitlist-pending') {
            div.style.cssText = 'background: linear-gradient(135deg, #ef4444, #dc2626) !important; animation: gig-blast-pulse 1.2s ease-in-out infinite !important; color: #fff !important; cursor: pointer;';
            div.title = getGigHoverTitle(g, gigClass);
            div.onmouseenter = function() { this.style.animationPlayState = 'paused'; };
            div.onmouseleave = function() { this.style.animationPlayState = 'running'; };
          }
          // Held gig where THIS artist is the current offeree: paint a
          // blinking BLUE overlay on top of the 'started' base so it
          // reads as 'live offer waiting on you'. Without this the
          // bubble looked locked-and-done to the very artist who needs
          // to act.
          //
          // Blue since 2026-12-02 (it was purple): the owner's pairing
          // is *"offer out to them, blinking blue... when they book it,
          // solid blue"*, so an offer and the booking it becomes are one
          // hue with the blink as the difference. A step lighter than
          // `.booked-mine`'s cyan on purpose -- a still cannot see an
          // animation, so two states differing only by blinking are two
          // states a bug report cannot tell apart.
          if (gigClass === 'started' && holdOfferGigIds.has(g.id)) {
            // Keeps the `started` class for every other purpose, but needs its
            // own so the bubble border matches the blue it is repainted with
            // instead of inheriting the grey `started` edge.
            div.classList.add('hold-offer');
            div.style.cssText = 'background: linear-gradient(135deg, #3b82f6, #2563eb) !important; animation: gig-blast-pulse 1.2s ease-in-out infinite !important; color: #fff !important; cursor: pointer;';
            div.title = '🎯 You\'re up — open to accept or decline this offer';
            div.onmouseenter = function() { this.style.animationPlayState = 'paused'; };
            div.onmouseleave = function() { this.style.animationPlayState = 'running'; };
          }
          // Apply custom blink color when venue set a non-default color
          if (gigClass === 'blast-open') {
            const blinkInfo = shouldBlinkForArtist(g);
            const color = blinkInfo.color || '#f59e0b';
            if (color !== '#f59e0b') {
              const colorEnd = color === '#10b981' ? '#059669' : color;
              div.style.setProperty('--blink-bg', color);
              div.style.setProperty('--blink-bg-end', colorEnd);
            }
            // Build a meaningful hover title
            const bs = venueBlastSettings[g.venue_id] || {};
            let hoverTitle;
            if (g.is_blast_open) {
              const radius = g.blast_radius_miles || (bs.radius_blast && bs.radius_blast.blast_all_radius) || 20;
              hoverTitle = g.venue_books
                ? `⚡ Blasted to all artists within ${radius} miles — tell them you can play!`
                : `⚡ Blasted to all artists within ${radius} miles — book now!`;
            } else {
              const isPreferredHere = preferredVenues.some(pv => pv.venue_id === g.venue_id && pv.status === 'approved');
              if (isPreferredHere) {
                hoverTitle = g.venue_books
                  ? `📢 You were notified as a Preferred Artist — tell them you can play!`
                  : `📢 You were notified as a Preferred Artist — frequency limits waived, book now!`;
              } else {
                let blastRadius = null;
                for (const key of ['open_gig_36h', 'open_gig_1w']) {
                  const s = bs[key]; if (s && s.blast_all_enabled) { blastRadius = s.blast_all_radius || 20; break; }
                }
                hoverTitle = blastRadius
                  ? (g.venue_books
                      ? `📢 Blasted to all artists within ${blastRadius} miles — tell them you can play!`
                      : `📢 Blasted to all artists within ${blastRadius} miles — book now!`)
                  : `📢 Open gig — notification sent to Preferred Artists`;
              }
            }
            div.title = hoverTitle;
            div.onmouseenter = function() { this.style.animationPlayState = 'paused'; };
            div.onmouseleave = function() { this.style.animationPlayState = 'running'; };
          }
          div.onclick = e => {
            e.stopPropagation();
            openGigModal(g);
          };
          if (typeof window.attachGigHoverCard === 'function') {
            /* 2026-11-21, the owner: *"'You responded you can play'... Let's
             * add this to the top of the Hover modal that comes up too."*
             *
             * `gig-hover-card.js` renders `bannerHtml` above the header and
             * does NOT escape it -- that is its documented contract, the
             * caller escapes. Nothing user-typed is in this string.
             *
             * A shallow COPY, not a mutation of `g`: `g` is a row in the
             * `allGigs` array the whole page renders from, and a key added
             * here would travel into the gig modal, the day modal and the
             * filters. Cheap -- `slots` and the rest ride along by
             * reference, and the card only reads. */
            /* `gigClass`, not the id set directly: `isMyGig` is local to
             * `getGigClass` and reading it here would be a ReferenceError
             * that kills the whole render loop. `available-mine` IS that
             * function's answer to this question, already computed. */
            const _declaredHere = (gigClass === 'available-mine');
            const _refusedHere = (gigClass === 'unavailable-mine');
            window.attachGigHoverCard(div, _declaredHere
              ? Object.assign({}, g, { bannerHtml:
                  '<div style="display:flex;align-items:center;gap:6px;'
                  + 'font-size:0.78rem;font-weight:700;color:#5eead4;">'
                  + '\u2713 You responded you can play</div>'
                  + '<div style="margin-top:3px;font-size:0.7rem;'
                  + 'line-height:1.4;color:#94a3b8;">This venue picks its own '
                  + 'line-up. Nothing is booked until they confirm it.</div>' })
              : g);
          }
          gigsContainer.appendChild(div);
        });
        
        cell.appendChild(gigsContainer);
      }

      // Day-click handler — 2026-08-01 fix: previously nested inside the
      // "if (dayGigs.length > 0)" block above, so empty days never got a
      // click handler. Moved out so any day cell (with or without gigs)
      // opens the Add External Gig modal on background click. Real gig
      // bubbles keep their own click handlers (openGigModal), and the
      // e.target === cell || dayNumber guard makes sure a click on a
      // bubble doesn't also fire this one.
      cell.onclick = (e) => {
        if (e.target === cell || e.target === dayNumber) {
          if (typeof window.openAddExternalGigModal === 'function') {
            window.openAddExternalGigModal(iso);
          }
        }
      };

      calendarEl.appendChild(cell);
    });
    
    // Clone calendar to calendar2 if it exists (for search tab)
    if (calendarEl2) {
      calendarEl2.innerHTML = calendarEl.innerHTML;
      monthLabel2.textContent = monthLabel.textContent;
    }
  }

  /* ---------------- DAY GIGS MODAL ---------------- */
  
  function openDayGigsModal(day, dayGigs) {
    const overlay = document.getElementById("modalOverlay");
    const modal = overlay.querySelector(".modal");

    modal.classList.add("day-modal");
    // Shrink-to-fit width so the modal hugs its content. minWidth=0
    // clears the legacy `min-width: min(860px, 98vw)` rule on
    // .modal.day-modal in modals-legacy.css which would otherwise
    // force the modal to ~860px even when content is much narrower.
    modal.style.minWidth = '0';
    modal.style.width = 'max-content';
    modal.style.maxWidth = '92vw';

    const title = document.getElementById("modalTitle");
    const body = document.getElementById("modalBody");
    
    // Format date as "Monday, January 21, 2026"
    const dateStr = day.toLocaleDateString('en-US', { 
      weekday: 'long', 
      year: 'numeric', 
      month: 'long', 
      day: 'numeric' 
    });
    
    title.textContent = dateStr;

    // Today as YYYY-MM-DD, for the "who pays" pill below: it is shown only
    // on gigs that have not ended, where the venue's current arrangement is
    // still the one that will govern. Built from local parts, not
    // toISOString(), which would shift the date by a day for anyone west of
    // UTC for most of their evening.
    const _t = new Date();
    const _todayIso = `${_t.getFullYear()}-${String(_t.getMonth()+1).padStart(2,'0')}-${String(_t.getDate()).padStart(2,'0')}`;

    let content = `
      <div class="day-modal-content" style="
        display: flex;
        flex-direction: column;
        row-gap: 10px;
        width: max-content;
        max-width: 620px;
        font-size: 0.78rem;
      ">
    `;

    
    dayGigs.forEach(g => {
      const gigClass = getGigClass(g);

      let gigBg = '';
      let gigBorder = '';
      let gigTextColor = '#ffffff';

      // Subtle accent-tinted theme — matches the Gig Details modal
      // aesthetic. Each status colors only the left border + a faint
      // background wash, with the same dark card surface as the rest
      // of the site so text stays light-on-dark and readable.
      const _accent = (
        gigClass === 'open'                   ? '#10b981' :
        gigClass === 'booked-mine'            ? '#00d9ff' :
        gigClass === 'pending-contract-mine'  ? '#3b82f6' :
        gigClass === 'pending-venue-approval' ? '#06b6d4' :
        /* Teal, like `available-mine`: same answer, same family. The
           day-list row carries the words, so it needs no stripe. */
        gigClass === 'unavailable-mine'       ? '#0d9488' :
        gigClass === 'booked-other'           ? '#ef4444' :
        gigClass === 'pending-contract'       ? '#ef4444' :
        gigClass === 'blocked'                ? '#6b7280' :
        gigClass === 'started'                ? '#374151' :
        (gigClass === 'blast-open' || gigClass === 'waitlist-pending') ? '#f59e0b' :
        '#10b981'
      );
      // background tint + border alpha derived from the accent for a
      // consistent feel across statuses. The card surface itself stays
      // dark so text reads cleanly.
      const _accentRGB = (() => {
        const m = _accent.match(/^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i);
        return m ? `${parseInt(m[1],16)}, ${parseInt(m[2],16)}, ${parseInt(m[3],16)}` : '16,185,129';
      })();
      gigBg = `linear-gradient(180deg, rgba(${_accentRGB},0.08), rgba(${_accentRGB},0.03))`;
      gigBorder = `rgba(${_accentRGB},0.35)`;
      gigTextColor = 'var(--text, #e4e7eb)';

      
      // Format lineup with spaces
      let bandFormatsDisplay = '';
      if (g.artist_type === 'Live Band' && g.band_formats) {
        // 2026-11-15: a gig this artist has booked names the lineup they
        // booked, not everything the gig accepted. gfGigLineups
        // (api-globals.js) carries that rule for every surface.
        const _lineups = window.gfGigLineups
          ? window.gfGigLineups(g, { mine: true })
          : g.band_formats.split(',').map(f => f.trim());
        const formatsWithSpaces = _lineups.filter(Boolean).join(', ');
        bandFormatsDisplay = `<span style="margin-left: 8px; color: var(--text-muted);">• ${formatsWithSpaces}</span>`;
      }
      if (g.artist_type === 'Live Band' && g.styles) {
        const stylesWithSpaces = g.styles.split(',').map(s => s.trim()).join(', ');
        bandFormatsDisplay += `<span style="margin-left: 8px; color: var(--text-muted);">• ${stylesWithSpaces}</span>`;
      }
      
      // For booked gigs, use the artist's actual slot time from myGigs
      let displayStartTime = g.start_time;
      let displayEndTime = g.end_time;
      if (gigClass === 'booked-mine') {
        const myGigEntry = myGigs.find(mg => mg.id === g.id);
        if (myGigEntry && myGigEntry.start_time) {
          displayStartTime = myGigEntry.start_time;
          displayEndTime = myGigEntry.end_time;
        }
      }

      // Hover title from same logic as calendar bubbles
      const rowTooltip = gigClass === 'blast-open' ? '' : getGigHoverTitle(g, gigClass);

      // Pay: only show for own booked gig or open/bookable gig.
      // For multi-slot gigs, gig.pay is just slot 1's pay — misleading. So:
      //   - if artist is booked into a specific slot, show that slot's pay
      //     (preferring effective override the venue may have set for them)
      //   - otherwise, show a $min – $max range across slots if they differ;
      //     a single value if all slots have the same pay
      const canSeeDayPay = gigClass === 'booked-mine' || gigClass === 'open' || gigClass === 'blast-open' || gigClass === 'pending-venue-approval';
      let payDisplay = '—';
      if (canSeeDayPay) {
        const slots = g.slots || [];
        const isMulti = slots.length > 1;
        const effectivePay = getEffectivePay(g);
        // Door-deal aware formatter — returns "$60.00" for flat or
        // "$50.00 guarantee + 20% of door" for door split.
        const _fmt = window.formatPaySummary || ((s) => `$${parseFloat(s && s.pay || 0).toFixed(2)}`);
        if (isMulti) {
          if (gigClass === 'booked-mine') {
            const mySlot = slots.find(s => parseInt(s.artist_id) === parseInt(artistId));
            if (mySlot && (mySlot.pay_summary || mySlot.deal_type === 'door' || mySlot.pay)) {
              payDisplay = _fmt(mySlot);
            } else {
              // TBD / $0.00 / $N.NN -- never the em dash, which hid a
              // charity night and an unpriced one behind one glyph.
              payDisplay = window.gfPayText
                ? window.gfPayText(effectivePay)
                : (effectivePay === null ? 'TBD'
                   : '$' + effectivePay.toFixed(2));
            }
          } else {
            // For mixed slots, show range based on flat-equivalent pay (door
            // floors at guarantee). A row that mixes door + flat reads as a
            // range so the artist sees "from $40 to $50 guarantee + 20% of door"
            // wouldn't fit — we keep range view but tag door rows in the modal.
            // A slot's ZERO belongs in the range (a free opener on a paid
            // night is a real spread); only an ABSENT figure is excluded,
            // and if every slot is absent the row says TBD below.
            const pays = slots
              .map(s => (window.gfFirstStated
                         ? window.gfFirstStated(s.pay) : s.pay))
              .filter(p => p !== null && p !== undefined && !isNaN(Number(p)))
              .map(Number);
            // 2026-11-15: on a gig that prices by lineup, the slots' own
            // `pay` is the flat fallback, not what this artist would get —
            // so this row read "$200" while the modal one click later read
            // "$400". `pay_summary` is resolved server-side against the
            // asking artist's own lineups (_enrich_pay_summary), so it is
            // the figure to trust. `pay_lineups` marks a laddered gig.
            if (Array.isArray(g.pay_lineups) && g.pay_lineups.length && g.pay_summary) {
              payDisplay = g.pay_summary;
            } else if (pays.length) {
              const min = Math.min(...pays), max = Math.max(...pays);
              const _pt = window.gfPayText
                || ((v) => '$' + Number(v).toFixed(2));
              payDisplay = (min === max)
                ? _pt(min) : _pt(min) + ' – ' + _pt(max);
              // If any slot is a door deal, add a 🎯 hint so the artist
              // knows the row isn't flat-pay across the board.
              if (slots.some(s => window.hasDoorDeal && window.hasDoorDeal(s))) {
                payDisplay = `${payDisplay} 🎯`;
              }
            } else {
              // Every slot unpriced.
              payDisplay = window.gfPayText ? window.gfPayText(null) : 'TBD';
            }
          }
        } else {
          // Single-slot path. If the gig's only slot is a door deal, render
          // the deal terms; otherwise the override-aware effective pay.
          const onlySlot = slots[0];
          const _pt = window.gfPayText
            || ((v) => (v === null || v === undefined
                        ? 'TBD' : '$' + Number(v).toFixed(2)));
          if (onlySlot && window.hasDoorDeal && window.hasDoorDeal(onlySlot)) {
            payDisplay = _fmt(onlySlot);
          } else if (effectivePay !== null
                     && effectivePay > (parseFloat(g.pay) || 0)) {
            // Purple marks an override above the listed figure.
            payDisplay = '<span style="color:#a855f7;">'
              + _pt(effectivePay) + '</span>';
          } else {
            payDisplay = _pt(effectivePay);
          }
        }
      }

      // Artist column: show who is booked, or OPEN, for any gig state.
      // Multi-slot needs to surface every booked artist (not just the first)
      // and indicate when some slots are still open. Mirrors venue day-list.
      let artistDisplay = '';
      // `available-mine` is an OPEN gig the artist has answered about --
      // the slots are still open and the list must say so, or the one act
      // who raised their hand is the one told the night is taken.
      /* `unavailable-mine` is in this list for the same reason
         `available-mine` is: it is an OPEN gig the act has answered
         about, not a closed one. Leaving it out would take the modal's
         own controls away from the one night the act most likely opened
         to change its mind. */
      const isOpenState = gigClass === 'open' || gigClass === 'blast-open' || gigClass === 'waitlist-pending' || gigClass === 'waitlisted-mine' || gigClass === 'available-mine' || gigClass === 'unavailable-mine';

      const _slots = g.slots || [];
      const _isMulti = _slots.length > 1;
      const _bookedSlots = _slots.filter(s => s.artist_id && (s.status === 'booked' || s.status === 'pending_contract'));
      const _openCount = _slots.filter(s => s.status === 'open').length;
      // Escape aName before innerHTML injection — protects against malicious
      // registered names. esc() comes from security.js loaded on this page.
      const _renderArtistLink = (aId, aName) => aId
        ? `<a href="/app/artist-profile.html?artist_id=${aId}" target="_blank" onclick="event.stopPropagation()" style="color:${gigTextColor || '#fff'};text-decoration:underline;font-weight:600;">${esc(aName)}</a>`
        : `<span style="font-weight:600;">${esc(aName)}</span>`;

      if (_isMulti && _bookedSlots.length > 0) {
        const _names = _bookedSlots.map(s => _renderArtistLink(s.artist_id, s.artist_name || 'Booked')).join(', ');
        const _openBadge = _openCount > 0
          ? `<span style="opacity:0.7;font-weight:500;margin-left:6px;">· ${_openCount} open</span>`
          : '';
        artistDisplay = _names + _openBadge;
      } else if (_isMulti && _bookedSlots.length === 0 && _openCount > 0) {
        artistDisplay = `<span style="opacity:0.75;">OPEN · ${_openCount} slots</span>`;
      } else if (isOpenState) {
        artistDisplay = `<span style="opacity:0.75;">OPEN</span>`;
      } else {
        const resolvedArtistId = g.artist_id || (_bookedSlots[0] && _bookedSlots[0].artist_id) || null;
        const resolvedArtistName = g.artist_name || (_bookedSlots[0] && _bookedSlots[0].artist_name) || null;
        if (resolvedArtistName) {
          artistDisplay = _renderArtistLink(resolvedArtistId, resolvedArtistName);
        } else if (gigClass === 'booked-other' || gigClass === 'pending-contract') {
          artistDisplay = `<span style="opacity:0.75;">Booked</span>`;
        }
      }

      // Rebuilt card (Jun 2026): the old 6-column grid jammed multi-
      // slot data ("Fifty Proof, Fridays Past" in a 120px artist cell,
      // umbrella time, etc.) into a single row with `nowrap + ellipsis`
      // — text overlapped and times misrepresented per-slot reality.
      // New layout: every gig is a card with a header strip (icon +
      // venue + location + umbrella time on the right for multi-slot),
      // and multi-slot gigs get nested per-slot rows below the header
      // showing each slot's own time + artist + pay + status. Single-
      // slot gigs render one compact details row instead.
      const _typeIconMap = {'Live Band':'🎸','DJ':'🎧','Comedian':'🎤','Trivia Host':'🧠', 'Open Mic MC':'🎙️', 'Karaoke MC':'🎶'};
      const _typeIcon = _typeIconMap[g.artist_type] || '🎵';
      const _aid = parseInt(artistId);
      const _slotsList = g.slots || [];
      const _isMultiSlot = _slotsList.length > 1;
      const _venueLocation = `${esc(g.city || '')}${g.state ? ', ' + esc(g.state) : ''}`;
      const _gigTimeLabel = `${formatTime12Hour(displayStartTime)}${displayEndTime ? ' – ' + formatTime12Hour(displayEndTime) : ''}`;

      // Type/lineup/styles as one dim line. Chips would be too heavy here.
      let _typeLine = esc(g.artist_type || 'Any');
      if (g.artist_type === 'Live Band' && g.band_formats) {
        const _lineups = window.gfGigLineups
          ? window.gfGigLineups(g, { mine: true })
          : g.band_formats.split(',').map(f => f.trim());
        _typeLine += ' &middot; ' + esc(_lineups.filter(Boolean).join(', '));
      }
      if (g.artist_type === 'Live Band' && g.styles) {
        _typeLine += ' &middot; ' + esc(g.styles.split(',').map(s => s.trim()).filter(Boolean).join(', '));
      }

      // Per-slot tiny status badge.
      const _slotBadge = (s) => {
        if (s.status === 'booked') return `<span style="background:rgba(34,197,94,0.18);color:#86efac;border:1px solid rgba(34,197,94,0.4);padding:1px 7px;border-radius:999px;font-size:0.66rem;font-weight:600;">Booked</span>`;
        if (s.status === 'pending_contract' || s.status === 'awaiting_venue_contract')
          return `<span style="background:rgba(245,158,11,0.18);color:#fcd34d;border:1px solid rgba(245,158,11,0.4);padding:1px 7px;border-radius:999px;font-size:0.66rem;font-weight:600;">Pending</span>`;
        if (s.status === 'pending_venue_approval')
          return `<span style="background:rgba(124,107,255,0.18);color:#c4b5fd;border:1px solid rgba(124,107,255,0.4);padding:1px 7px;border-radius:999px;font-size:0.66rem;font-weight:600;">Approval</span>`;
        if (s.status === 'open')
          return `<span style="background:rgba(52,211,153,0.14);color:#34d399;border:1px solid rgba(52,211,153,0.4);padding:1px 7px;border-radius:999px;font-size:0.66rem;font-weight:600;">Open</span>`;
        return `<span style="opacity:0.7;font-size:0.66rem;font-weight:600;">${esc(s.status || '')}</span>`;
      };
      const _fmtSlotPay = (s) => {
        if (!s) return '';
        if (window.formatPaySummary) return window.formatPaySummary(s);
        return s.pay != null ? `$${parseFloat(s.pay || 0).toFixed(2)}` : '';
      };

      /* Who pays the artist — the pill, next to the pay figure.
       *
       * 2026-11-14. This list prints a dollar amount, and the whole pitch
       * is that GigsFill handles the contract AND the payment. On a
       * self-pay venue, and on a free trial, only the first half is true:
       * the venue pays the artist on the night and no payout is ever sent.
       * The modal has carried that sentence since 2026-11-13, but an
       * artist scanning a day of gigs decides which one to open from this
       * card, so the figure must not sit here unqualified.
       *
       * Shown only while the gig has NOT ended. `pays_mode` is the venue's
       * CURRENT arrangement, which is what governs an upcoming gig —
       * precisely because the venue may change it right up to the end. For
       * a gig already past, the arrangement in force when it ended is the
       * one that counts, and only the modal (`disclosure`, via
       * `mode_for_gig`) reads that history. So a past card says nothing
       * rather than risk asserting the wrong thing about money.
       *
       * Amber matches the modal's treatment of the same fact. Both modes
       * get one wording here; the modal names which it is.
       */
      const _paysPill = (() => {
        const mode = g.pays_mode || 'full_service';
        if (mode === 'full_service') return '';
        if (!g.date || g.date < _todayIso) return '';
        return `<span title="GigsFill is not processing payment for this gig — the venue pays you directly. Open the gig for details."
          style="background:rgba(245,158,11,0.18);color:#fcd34d;border:1px solid rgba(245,158,11,0.4);padding:1px 7px;border-radius:999px;font-size:0.66rem;font-weight:600;white-space:nowrap;">Venue pays you direct</span>`;
      })();

      let _inner;
      if (_isMultiSlot) {
        const _sortedSlots = [..._slotsList].sort(
          (a, b) => (a.start_time || '').localeCompare(b.start_time || '')
        );
        // Parent grid with display:contents on each row — names line up
        // vertically across ALL slots because the time column is sized
        // to the LONGEST time in the data (max-content), then name,
        // then pay, then status. No more per-row independent grids.
        _inner = `
          <div style="display:grid;grid-template-columns:max-content max-content 1fr max-content max-content;column-gap:14px;row-gap:6px;align-items:center;margin-top:10px;padding:10px 12px;background:rgba(0,0,0,0.28);border:1px solid rgba(255,255,255,0.05);border-radius:6px;font-size:0.78rem;">
            ${_sortedSlots.map((s, i) => {
              const _myMatch = parseInt(s.artist_id) === _aid;
              const _slotIsOpen = s.status === 'open';
              const _who = s.artist_name
                ? (s.artist_id
                    ? `<a href="/app/artist-profile.html?artist_id=${s.artist_id}" target="_blank" onclick="event.stopPropagation()" style="color:#67e8f9;text-decoration:none;font-weight:600;">${esc(s.artist_name)}</a>`
                    : `<span style="font-weight:600;color:var(--text, #e4e7eb);">${esc(s.artist_name)}</span>`)
                : `<span style="color:var(--text-muted, #94a3b8);font-weight:600;">Open</span>`;
              const _slotTime = `${formatTime12Hour(s.start_time || '')}${s.end_time ? ' – ' + formatTime12Hour(s.end_time) : ''}`;
              const _payVisible = _slotIsOpen || _myMatch;
              const _slotPay = _payVisible ? _fmtSlotPay(s) : '';
              const _myStyle = _myMatch ? 'background:rgba(6,182,212,0.10);border-radius:4px;' : '';
              return `
                <div style="display:contents;">
                  <div style="font-weight:700;color:#a855f7;letter-spacing:0.3px;padding:4px 6px;${_myStyle}">Slot ${s.slot_number || (i + 1)}</div>
                  <div style="font-size:0.74rem;color:#cbd5e1;white-space:nowrap;padding:4px 0;${_myStyle}">${_slotTime}</div>
                  <div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;padding:4px 6px;${_myStyle}">${_who}</div>
                  <div style="font-weight:700;white-space:nowrap;text-align:right;padding:4px 6px;color:#22c55e;${_myStyle}">${_slotPay}</div>
                  <div style="padding:4px 6px;${_myStyle}">${_slotBadge(s)}</div>
                </div>`;
            }).join('')}
          </div>`;
      } else {
        _inner = `
          <div style="display:flex;align-items:center;gap:14px;margin-top:6px;flex-wrap:wrap;font-size:0.78rem;">
            <span style="color:rgba(255,255,255,0.85);">${_gigTimeLabel}</span>
            <span>${artistDisplay || '<span style="opacity:0.75;">Open</span>'}</span>
            <span style="font-weight:700;">${payDisplay}</span>
            ${_paysPill}
          </div>`;
      }

      content += `
        <div
          onclick="openGigFromDayModal(${g.id})"
          class="gig ${gigClass} gig-row"
          ${rowTooltip ? `title="${rowTooltip.replace(/"/g, '&quot;')}"` : ''}
          style="
            display: block;
            width: 100%;
            box-sizing: border-box;
            white-space: normal;
            padding: 10px 12px;
            line-height: 1.35;
            background: ${gigBg};
            border: 1px solid ${gigBorder};
            border-radius: 8px;
            color: ${gigTextColor};
            cursor: pointer;
          "
        >
          <div style="display:flex;align-items:center;gap:10px;font-weight:600;font-size:0.95rem;flex-wrap:wrap;color:var(--text, #e4e7eb);">
            <span style="font-size:1.05rem;">${_typeIcon}</span>
            <span style="color:var(--text, #e4e7eb);">${esc(g.venue_name)}</span>
            ${_venueLocation ? `<span style="color:var(--text-muted, #94a3b8);font-weight:500;font-size:0.82rem;">${_venueLocation}</span>` : ''}
            ${_isMultiSlot ? _paysPill : ''}
            ${_isMultiSlot ? `<span style="font-size:0.78rem;color:var(--text-muted, #94a3b8);margin-left:auto;">${_gigTimeLabel}</span>` : ''}
          </div>
          <div style="font-size:0.76rem;color:var(--text-muted, #94a3b8);margin-top:4px;font-weight:500;">${_typeLine}</div>
          ${_inner}
        </div>
      `;
    });

    content += '</div>';

    body.innerHTML = content;

    // Put Close in #modalActions — same as all other modals, gives border-top + lower-right positioning
    const _dayMA = document.getElementById("modalActions");
    if (_dayMA) {
      _dayMA.innerHTML = `<button onclick="closeModal()" class="btn ghost">Close</button>`;
      _dayMA.style.display = '';
    }

    overlay.classList.remove("hidden");
  }
  
  
  // Helper function to open individual gig from day modal
  window.openGigFromDayModal = function(gigId) {
    const gig = gigs.find(g => g.id === gigId);
    if (gig) {
      // Close day modal first
      const overlay = document.getElementById("modalOverlay");
      const modal = overlay.querySelector(".modal");
      
      // Remove day-modal class to reset width
      modal.classList.remove("day-modal");
      
      // Close the overlay briefly, then open regular gig modal
      overlay.classList.add("hidden");
      
      // Open regular gig modal after a tiny delay to ensure clean transition
      setTimeout(() => {
        openGigModal(gig);
      }, 50);
    }
  };

  // Open gig modal for contract upload (e.g. from Activity Center "Upload Signed PDF" link)
  window.openGigModalForContractUpload = async function(gigId) {
    // Always reload to get fresh status (gig may have transitioned since page load)
    if (typeof loadGigs === 'function') await loadGigs();
    let gig = gigs.find(g => g.id === parseInt(gigId, 10));
    if (gig) openGigModal(gig);
  };

  /* ---------------- MODAL ---------------- */


  function formatBookingError(rawMsg) {
    if (!rawMsg) return 'An unexpected error occurred.';
    if (rawMsg.startsWith('You have a blackout on this date')) {
      const reason = rawMsg.replace('You have a blackout on this date:', '').trim();
      return `<strong>YOU HAVE BLOCK-OUT DAYS SET!</strong><br/><br/>You cannot book this gig because you have marked yourself unavailable${reason && reason !== 'marked as unavailable' ? ': <em>' + reason + '</em>' : ' on this date'}.<br/><br/>Remove your block-out days in your availability settings to book this gig.`;
    }
    if (rawMsg.startsWith('W9_REQUIRED')) {
      return `<strong>W-9 Required</strong><br/>${rawMsg.replace('W9_REQUIRED: ', '')}`;
    }
    return rawMsg;
  }

  async function openGigModal(gig) {
    const overlay = document.getElementById("modalOverlay");
    const modal   = overlay.querySelector(".modal");
    const body    = document.getElementById("modalBody");
    const titleEl = document.getElementById("modalTitle");
    const modalActions = document.getElementById("modalActions");
    if (modalActions) { modalActions.innerHTML = ''; modalActions.style.display = 'none'; }
    modal.classList.remove("day-modal");
    // BUG FIX (Jul 2026): openDayGigsModal sets inline width/max-width/
    // min-width on this shared .modal element so the day-view can render
    // as `max-content`. Those inline styles persist on the element after
    // the day-modal closes — the next openGigModal call would inherit the
    // 92vw cap and render the single-gig modal at nearly full viewport
    // width. Clear them so we fall back to the CSS rule .modal { max-width: 680px }.
    modal.style.width = '';
    modal.style.maxWidth = '';
    modal.style.minWidth = '';

    // Show loading state immediately
    overlay.classList.remove("hidden");
    body.innerHTML = '<div style="text-align:center;padding:24px;color:var(--text-muted);">Loading...</div>';

    // ── Fetch unified modal data from backend ──────────────────────────
    let data;
    try {
      data = await window.fetchModalData(gig.id, 'artist', artistId);
    } catch (e) {
      body.innerHTML = `<p style="color:#ef4444;padding:16px;">Failed to load gig details: ${e.message}</p>`;
      return;
    }

    // Series-hold redirect (Jul 2026 Phase 5). If THIS gig is part of
    // a series hold AND the artist has the active offer, close this
    // gig modal and open the bundled picker modal instead — clicking
    // any individual series gig should land in the same bundled-pick
    // UX as the email link / banner CTA. Per-gig accept on a series
    // token only books ONE slot and leaves the rest orphaned.
    if (data && data.hold_info && data.hold_info.is_series
        && data.hold_info.my_state === 'current_offer'
        && data.hold_info.series_offer_token
        && typeof window.openSeriesHoldModal === 'function') {
      overlay.classList.add('hidden');
      setTimeout(() => window.openSeriesHoldModal(data.hold_info.series_offer_token), 30);
      return;
    }

    // Update in-memory gigs array with fresh data
    const idx = gigs.findIndex(g => g.id === gig.id);
    if (idx >= 0) {
      gigs[idx] = { ...gigs[idx],
        status: data.status, has_active_waitlist: data.has_active_waitlist,
        is_blast_open: data.is_blast_open, slots: data.slots,
        contract_hold_artist_id: data.contract_hold_artist_id,
      };
      gig = gigs[idx];
    }

    // ── Title ──────────────────────────────────────────────────────────
    const titleText = data.is_past ? 'Past Gig Details'
                    : data.is_in_progress ? 'Gig In Progress'
                    : 'Gig Details';

    // ── Render via shared module ───────────────────────────────────────
    const result = await window.renderGigModal(data, {
      onClose: () => overlay.classList.add('hidden'),
      onBook:  (slotId, slotNum) => { /* handled by .book-slot-btn delegation below */ },
      onCancelSlot: (slotId, slotNum) => { /* handled by #cancelSlotBtn below */ },
      onCancelGig:  () => { /* handled by #cancelGig below */ },
      onMessage:    (gigId, venueName, aid) => openMessageModal(gigId, venueName, aid),
      onJoinWaitlist:  (gigId, aid) => joinWaitlist(gigId, aid),
      onLeaveWaitlist: (gigId, aid) => leaveWaitlist(gigId, aid),
      onRequestPreferred: async (venueId, btnId) => {
        // 2026-08-15: was a no-op stub — the old code path attached its
        // handler to id="requestPreferred", but gig-modal.js renders the
        // button as id="reqPref_${gigId}", so the handler never fired
        // and the button did nothing. Also gate on setup-complete per
        // the checklist copy ("Complete these items before requesting
        // preferred artist status") — an incomplete artist should see
        // the checklist popup, not a silent no-op API call.
        if (typeof window.checkArtistPaymentMethod === 'function'
            && !window.checkArtistPaymentMethod()) return;
        const btn = document.getElementById(btnId);
        if (!btn) return;
        btn.disabled = true;
        btn.textContent = 'Sending Request...';
        // 2026-10-08: offer an optional note. A venue deciding on a cold
        // request otherwise sees nothing but a name; this is the artist's
        // one chance to make a case. Skippable — "Send without a note" is a
        // real button, because most artists just want to book.
        let requestNote = '';
        if (typeof window.askForPreferredNote === 'function') {
          const answer = await window.askForPreferredNote();
          if (answer === null) {           // cancelled
            btn.disabled = false;
            btn.textContent = 'Ask Venue for Preferred Status';
            return;
          }
          requestNote = answer;
        }
        try {
          await apiPost(`/api/venues/${venueId}/preferred/request?artist_id=${artistId}`,
                        { request_note: requestNote });
          overlay.classList.add('hidden');
          await loadPreferredVenues();
          if (window.activityCenter) await window.activityCenter.loadNotifications();
          if (window.myVenuesRedesign) { await myVenuesRedesign.loadVenues(); myVenuesRedesign.render(); }
          showSuccessModal('Request Sent!', 'Preferred status request sent to venue!');
          renderCalendar();
        } catch (e) {
          btn.disabled = false;
          btn.textContent = 'Ask Venue for Preferred Status';
          if (typeof window.showErrorModal === 'function') {
            window.showErrorModal('Request Failed', (e && e.message) || 'Could not send request.');
          } else {
            alert('Request failed: ' + (e && e.message));
          }
        }
      },
      onRate: null,  // handled via _rate-venue-btn delegation
      onCountersign: (contractId) => window._doCountersign && window._doCountersign(contractId),
    });

    window.mountGigModal(result, body, titleText);
    window._gmCurrentGigId = data.id;

    // Separator after title
    setTimeout(() => {
      if (!titleEl.nextElementSibling?.classList.contains('modal-separator')) {
        const sep = document.createElement('div');
        sep.className = 'modal-separator';
        titleEl.after(sep);
      }
    }, 10);

    // ── Async venue rating ─────────────────────────────────────────────
    if (data.venue_id) {
      fetch(`/api/venues/${data.venue_id}/reviews/summary`, { credentials: 'include' })
        .then(r => r.ok ? r.json() : null)
        .then(s => {
          if (!s || !s.review_count) return;
          const el = body.querySelector(`#_venueRatingInline_${data.venue_id}`);
          if (el) el.textContent = `★ ${parseFloat(s.avg_rating).toFixed(1)} (${s.review_count})`;
        }).catch(() => {});
    }

    // ── Async flyer button ─────────────────────────────────────────────
    fetch(`/api/gigs/${data.id}/flyer/public`, { credentials: 'include' })
      .then(r => r.json()).then(flyerData => {
        if (!flyerData || (!flyerData.thumbnail_data && !flyerData.canvas_data && !flyerData.use_builtin)) return;
        window._abgFlyerData = window._abgFlyerData || {};
        window._abgFlyerData[data.id] = flyerData;
        window._abgShowFlyer = (gigId) => {
          if (typeof _showFlyerOverlay === 'function') _showFlyerOverlay((window._abgFlyerData||{})[gigId], 'flyerFullModal');
        };
        const actionsDiv = body.querySelector('#gigModalActionsRow > div') || body.querySelector('#gigModalActionsRow');
        const flyerBtn = document.createElement('button');
        flyerBtn.className = '_gig-btn _gig-btn-purple';
        flyerBtn.textContent = 'View Event Flyer';
        flyerBtn.onclick = () => window._abgShowFlyer(data.id);
        if (actionsDiv) {
          const cancelBtn = Array.from(actionsDiv.querySelectorAll('button')).find(b => b.id === 'cancelSlotBtn' || b.id === 'cancelGig');
          const closeBtn  = Array.from(actionsDiv.querySelectorAll('button')).find(b => b.textContent.trim() === 'Close');
          if (cancelBtn) actionsDiv.insertBefore(flyerBtn, cancelBtn);
          else if (closeBtn) actionsDiv.insertBefore(flyerBtn, closeBtn);
          else actionsDiv.appendChild(flyerBtn);
        }
      }).catch(() => {});

    // ── Wire event handlers after DOM is set ──────────────────────────
    // (Request Preferred Status is now handled via the onRequestPreferred
    //  callback above — was pointing at id="requestPreferred" which the
    //  shared gig-modal.js never renders; the button is reqPref_<gigId>.)

    // Book slot buttons (delegated — rendered per slot row)
    body.querySelectorAll('.book-slot-btn').forEach(btn => {
      btn.onclick = async () => {
        if (typeof window.checkArtistPaymentMethod === 'function' && !window.checkArtistPaymentMethod()) return;
        const slotId  = btn.dataset.slotId;
        const slotNum = btn.dataset.slotNum;

        // Time-conflict precheck: hard-block on overlap, confirm on proximity.
        // Single gateway — applies to direct book + all 3 contract flows below.
        const _pc = await runBookingPrecheck(data.id, artistId, slotId);
        if (!_pc) return;

        // Lineup choice (2026-11-15). On a gig that prices per lineup, the
        // rung decides the fee, so it has to be settled BEFORE the contract
        // is rendered — otherwise a full band signs an agreement stating the
        // solo fee. Resolved server-side: the menu is the intersection of
        // what the gig prices and what this artist declares, so a
        // full-band-only or solo-only act has exactly one answer and is
        // never asked (`ask: false`). Most bookings stay one click.
        const _lineup = await askLineupIfNeeded(data.id, slotId, artistId);
        if (_lineup === false) return;              // artist backed out
        const _lineupQS = _lineup ? '&lineup=' + encodeURIComponent(_lineup) : '';

        // Contract check
        let contractInfo = null;
        try {
          const cRes = await fetch(`/api/venues/${data.venue_id}/contracts/active`, { credentials: 'include' });
          if (cRes.ok) {
            const cd = await cRes.json();
            if (cd.has_contract) contractInfo = { venueId: data.venue_id, contractType: cd.contract_type, required: cd.require_for_booking };
          }
        } catch (_) {}

        if (contractInfo && contractInfo.required) {
          btn.disabled = true; btn.textContent = 'Loading...';
          try {
            const prevRes = await fetch(`/api/gigs/${data.id}/contract-preview?artist_id=${artistId}${slotId ? '&slot_id=' + slotId : ''}${_lineupQS}`, { credentials: 'include' });
            if (!prevRes.ok) throw new Error(await window.gfErrText?.(prevRes, 'Failed to load contract') || 'Failed to load contract');
            const preview = await prevRes.json();
            window._pendingSlotBooking = { gigId: data.id, slotId, slotNum, artistId, lineup: _lineup || null };
            if (preview.contract_type === 'custom_builder' || preview.contract_type === 'auto_generated') {
              overlay.classList.add("hidden"); showContractSigningModal(gig, preview, artistId); return;
            } else if (preview.contract_type === 'pdf_upload' && preview.per_gig_pdf) {
              overlay.classList.add("hidden"); showPerGigPdfModal(gig, artistId); return;
            } else if (preview.contract_type === 'pdf_upload') {
              overlay.classList.add("hidden"); showPdfContractModal(gig, preview, artistId); return;
            }
          } catch (e) {
            btn.disabled = false; btn.textContent = 'Book';
            showStyledModal('Error', `<p style="color:#ef4444;">Failed to load contract: ${e.message}</p>`, [{text:'OK',style:'ghost'}]);
            return;
          }
        }

        // Standard slot book
        btn.disabled = true; btn.textContent = 'Booking...';
        try {
          const res = await apiPost(`/api/gigs/${data.id}/slots/${slotId}/book?artist_id=${artistId}${_lineupQS}${window._blastToken ? "&blast_token=" + window._blastToken : ""}`, {});
          overlay.classList.add("hidden");
          await loadGigs(); await loadMyGigs();
          if (window.activityCenter) await window.activityCenter.loadNotifications();
          if (window.myVenuesRedesign) { await myVenuesRedesign.loadVenues(); myVenuesRedesign.render(); }
          if (res && res.pending_approval) {
            showSuccessModal("Request Sent!", `Your booking request for Slot ${slotNum} has been sent to the venue for approval.`);
          } else {
            showSuccessModal("Slot Booked!", `You booked Slot ${slotNum}!`);
          }
          renderCalendar();
          if (typeof window.loadArtistEarningsHistory === 'function') window.loadArtistEarningsHistory();
        } catch (e) {
          btn.disabled = false; btn.textContent = 'Book';
          const msg = e.message || 'Booking failed';
          const formatted = typeof formatBookingError === 'function' ? formatBookingError(msg) : msg;
          showStyledModal('Booking Unavailable',
            `<div style="background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.3);border-radius:8px;padding:16px;"><p style="color:#ef4444;margin:0;text-align:center;">${formatted}</p></div>`,
            [{text:'OK',style:'ghost'}]);
        }
      };
    });

    // Cancel My Slot
    const cancelSlotBtn = document.getElementById('cancelSlotBtn');
    if (cancelSlotBtn) {
      cancelSlotBtn.onclick = async () => {
        const slotId  = cancelSlotBtn.dataset.slotId;
        const slotNum = cancelSlotBtn.dataset.slotNum;
        const slotCancelOverlay = document.getElementById('slotCancelModalOverlay');
        document.getElementById('slotCancelReason').value = '';
        slotCancelOverlay.classList.remove('hidden');
        document.getElementById('confirmSlotCancelBtn').onclick = async () => {
          const reason = (document.getElementById('slotCancelReason').value || '').trim() || 'No reason provided';
          slotCancelOverlay.classList.add('hidden');
          cancelSlotBtn.disabled = true; cancelSlotBtn.textContent = 'Cancelling...';
          try {
            // Audit fix (May 2026 part 4): migrated to window.apiDeleteSafe
            // — same error-surfacing behavior as the manual try/catch
            // (parses FastAPI's {detail: "..."} body), less code.
            await window.apiDeleteSafe(`/api/gigs/${data.id}/slots/${slotId}/cancel`, {
              cancelled_by: 'artist', cancellation_reason: reason
            });
            overlay.classList.add("hidden");
            await loadGigs(); await loadMyGigs();
            if (window.myVenuesRedesign) { await myVenuesRedesign.loadVenues(); myVenuesRedesign.render(); }
            if (window.activityCenter) await window.activityCenter.loadNotifications();
            showSuccessModal("Slot Cancelled", `Slot ${slotNum} has been released.`);
            renderCalendar();
          } catch (e) {
            cancelSlotBtn.disabled = false; cancelSlotBtn.textContent = 'Cancel My Slot';
            showStyledModal('Cancellation Failed',
              `<p style="color:#ef4444;">${(e && e.message) || 'Could not cancel the slot. Please try again.'}</p>`,
              [{text:'OK',style:'ghost'}]);
          }
        };
      };
    }

    // Cancel Gig (whole gig — single-slot or pending contract)
    const cancelGigBtn = document.getElementById("cancelGig");
    if (cancelGigBtn) {
      cancelGigBtn.onclick = () => {
        overlay.classList.add("hidden");
        const cancelModal  = document.getElementById("cancelModalOverlay");
        const cancelReason = document.getElementById("cancelReason");
        const confirmBtn   = document.getElementById("confirmCancelBtn");
        cancelReason.value = "";
        cancelModal.classList.remove("hidden");
        confirmBtn.onclick = async () => {
          const reason = cancelReason.value.trim() || "No reason provided";
          confirmBtn.disabled = true; confirmBtn.textContent = 'Cancelling...';
          try {
            // Audit fix (May 2026 part 4): migrated to window.apiDeleteSafe.
            await window.apiDeleteSafe(`/api/gigs/${data.id}/cancel`, {
              cancelled_by: "artist", cancellation_reason: reason,
              artist_id: parseInt(artistId)
            });
            cancelModal.classList.add("hidden");
            await loadGigs(); await loadMyGigs();
            await new Promise(r => setTimeout(r, 200));
            await loadGigs(); await loadMyGigs();
            if (typeof window.loadArtistEarningsHistory === 'function') await window.loadArtistEarningsHistory();
            if (typeof loadArtistContracts === 'function') await loadArtistContracts();
            if (window.myVenuesRedesign) { await myVenuesRedesign.loadVenues(); myVenuesRedesign.render(); }
            if (window.activityCenter) await window.activityCenter.loadNotifications();
            showSuccessModal("Gig Cancelled", "The gig has been cancelled.");
            renderCalendar();
          } catch (e) {
            console.error(e);
            showStyledModal('Cancellation Failed',
              `<p style="color:#ef4444;">${(e && e.message) || 'Could not cancel the gig. Please try again.'}</p>`,
              [{text:'OK',style:'ghost'}]);
          } finally {
            // Audit fix (May 2026): always re-enable the button so users
            // aren't stuck staring at "Cancelling…" if anything in the
            // success path hangs.
            confirmBtn.disabled = false; confirmBtn.textContent = 'Confirm Cancellation';
          }
        };
      };
    }

    // Waitlist leave buttons (._wl-decline-btn)
    body.querySelectorAll('._wl-decline-btn').forEach(btn => {
      btn.addEventListener('click', async () => {
        btn.disabled = true; btn.textContent = 'Leaving…';
        try {
          // Audit fix (May 2026 part 5): use apiDeleteSafe so FastAPI's {detail}
          // surfaces consistently (matches the rest of the migration to safe
          // helpers). Falls back to raw fetch when api-globals isn't loaded.
          if (typeof window.apiDeleteSafe === 'function') {
            await window.apiDeleteSafe(`/api/gigs/${btn.dataset.gigId}/waitlist?artist_id=${btn.dataset.artistId}`);
          } else {
            const res = await fetch(`/api/gigs/${btn.dataset.gigId}/waitlist?artist_id=${btn.dataset.artistId}`,
              { method: 'DELETE', credentials: 'include' });
            if (!res.ok) {
              let detail = `HTTP ${res.status}`;
              try { const j = await res.json(); if (j && j.detail) detail = j.detail; } catch(_) {}
              throw new Error(detail);
            }
          }
          overlay.classList.add('hidden');
          await loadGigs(); renderCalendar();
          if (typeof window.loadArtistWaitlists === 'function') window.loadArtistWaitlists();
        } catch (e) {
          showStyledModal('Could Not Leave Waitlist',
            `<p style="color:#ef4444;">${(e && e.message) || 'Network error.'}</p>`,
            [{text:'OK',style:'ghost'}]);
        } finally {
          btn.disabled = false; btn.textContent = 'Leave Waitlist';
        }
      });
    });

    // Rate venue buttons
    body.querySelectorAll('._rate-venue-btn').forEach(rateVenueBtn => {
      const _rGigId    = rateVenueBtn.dataset.gigId;
      const _rVenueId  = rateVenueBtn.dataset.venueId;
      const _rArtistId = rateVenueBtn.dataset.artistId;
      const _rVenueName = rateVenueBtn.dataset.venueName || 'Venue';
      (async () => {
        try {
          const chk = await fetch(`/api/artists/${_rArtistId}/venues/${_rVenueId}/review`, { credentials: 'include' });
          if (chk.ok) {
            const d = await chk.json();
            if (d.reviewed) {
              rateVenueBtn.textContent = '✏️ Edit Review';
              rateVenueBtn.dataset.existingRating = d.rating;
              rateVenueBtn.dataset.existingText = d.review_text || '';
            }
          }
        } catch (_) {}
      })();
      rateVenueBtn.addEventListener('click', () => {
        if (typeof openVenueRateModal === 'function') {
          openVenueRateModal(parseInt(_rVenueId), _rVenueName, parseInt(_rArtistId),
            parseInt(rateVenueBtn.dataset.existingRating)||0,
            rateVenueBtn.dataset.existingText||'', rateVenueBtn);
        }
      });
    });
  }

  /* ---------------- INIT ---------------- */

  prevBtn.onclick = () => {
    currentDate.setDate(1); // Fix: Set to 1st to prevent month skipping
    currentDate.setMonth(currentDate.getMonth() - 1);
    renderCalendar();
  };

  nextBtn.onclick = () => {
    currentDate.setDate(1); // Fix: Set to 1st to prevent month skipping
    currentDate.setMonth(currentDate.getMonth() + 1);
    renderCalendar();
  };
  
  // Second calendar buttons (for search tab)
  if (prevBtn2) {
    prevBtn2.onclick = () => {
      currentDate.setDate(1); // Fix: Set to 1st to prevent month skipping
      currentDate.setMonth(currentDate.getMonth() - 1);
      renderCalendar();
    };
  }
  
  if (nextBtn2) {
    nextBtn2.onclick = () => {
      currentDate.setDate(1); // Fix: Set to 1st to prevent month skipping
      currentDate.setMonth(currentDate.getMonth() + 1);
      renderCalendar();
    };
  }

  // Search/Filter functionality - v96: Apply Filters button removed (auto-apply on every change)
  document.getElementById('clearFilters').onclick = () => {
    document.getElementById('searchVenue').value = '';
    document.getElementById('searchCity').value = '';
    document.getElementById('minPay').value = '0';
    document.getElementById('mileRadius').value = ''; // Clear mile radius
    
    // Reset amenity toggle buttons
    document.querySelectorAll('.amenity-toggle').forEach(btn => {
      btn.setAttribute('data-active', 'false');
      btn.textContent = 'Any';
      btn.style.background = 'rgba(255,255,255,0.05)';
      btn.style.borderColor = 'rgba(255,255,255,0.2)';
      btn.style.color = 'var(--text-muted)';
    });
    
    // Reset artist type filters
    document.querySelectorAll('.artist-type-filter-toggle').forEach(btn => {
      btn.setAttribute('data-active', 'false');
      btn.style.background = 'rgba(255,255,255,0.05)';
      btn.style.borderColor = 'rgba(255,255,255,0.2)';
      btn.style.color = 'var(--text-muted)';
    });
    
    // Hide and reset band format + style filters
    const bandFormatContainer = document.getElementById('bandFormatBubblesArtist');
    if (bandFormatContainer) {
      bandFormatContainer.style.display = 'none';
    }
    const styleContainer = document.getElementById('styleBubblesArtist');
    if (styleContainer) {
      styleContainer.style.display = 'none';
    }

    document.querySelectorAll('.band-format-filter-toggle').forEach(btn => {
      btn.setAttribute('data-active', 'false');
      btn.style.background = 'rgba(255,255,255,0.05)';
      btn.style.borderColor = 'rgba(255,255,255,0.2)';
      btn.style.color = 'var(--text-muted)';
    });
    document.querySelectorAll('.style-filter-toggle').forEach(btn => {
      btn.setAttribute('data-active', 'false');
      btn.style.background = 'rgba(255,255,255,0.05)';
      btn.style.borderColor = 'rgba(255,255,255,0.2)';
      btn.style.color = 'var(--text-muted)';
    });
    
    filters.venue = '';
    filters.city = '';
    filters.cityCoords = null;
    filters.minPay = 0;
    filters.mileRadius = 20;
    gigs = [...allGigs];
    
    // Auto-apply filters after clearing
    applyFilters();
  };

  // v93: Auto-apply filters on text input changes (with debounce)
  const searchVenueInput = document.getElementById('searchVenue');
  const searchCityInput = document.getElementById('searchCity');
  const minPayInput = document.getElementById('minPay');
  const mileRadiusInput = document.getElementById('mileRadius');
  
  searchVenueInput.addEventListener('input', () => {
    clearTimeout(searchVenueInput.filterTimeout);
    searchVenueInput.filterTimeout = setTimeout(() => {
      applyFilters();
    }, 300);
  });
  
  searchCityInput.addEventListener('input', () => {
    clearTimeout(searchCityInput.filterTimeout);
    searchCityInput.filterTimeout = setTimeout(() => {
      applyFilters();
    }, 300);
  });
  
  minPayInput.addEventListener('input', () => {
    clearTimeout(minPayInput.filterTimeout);
    minPayInput.filterTimeout = setTimeout(() => {
      applyFilters();
    }, 300);
  });
  
  mileRadiusInput.addEventListener('input', () => {
    applyFilters();
  });
  
  // v73: Enter key applies filters
  const filterInputs = ['searchVenue', 'searchCity', 'minPay', 'mileRadius'];
  filterInputs.forEach(id => {
    const input = document.getElementById(id);
    if (input) {
      input.addEventListener('keypress', (e) => {
        if (e.key === 'Enter') {
          applyFilters();
        }
      });
    }
  });
  
  // v73: Clear min pay on focus (using existing minPayInput const)
  minPayInput.addEventListener('focus', () => {
    if (minPayInput.value === '0') {
      minPayInput.value = '';
    }
  });
  minPayInput.addEventListener('blur', () => {
    if (minPayInput.value === '') {
      minPayInput.value = '0';
    }
  });

  // Venue autocomplete
  const venueInput = document.getElementById('searchVenue');
  const autocompleteDiv = document.getElementById('venueAutocomplete');
  let allVenues = []; // Store unique venue names

  // Extract unique venues from gigs
  function updateVenueList() {
    const venueSet = new Set();
    allGigs.forEach(gig => {
      if (gig.venue_name) {
        venueSet.add(gig.venue_name);
      }
    });
    allVenues = Array.from(venueSet).sort();
  }

  venueInput.addEventListener('input', (e) => {
    const value = e.target.value.toLowerCase().trim();
    
    if (!value) {
      autocompleteDiv.style.display = 'none';
      return;
    }

    const matches = allVenues.filter(venue => 
      venue.toLowerCase().includes(value)
    );

    if (matches.length === 0) {
      autocompleteDiv.style.display = 'none';
      return;
    }

    // Audit fix (May 2026 part 8): DOM-build with addEventListener (matching
    // public-gigs autocomplete fix from part 7). Previous escape was bypassed
    // by backslash-in-name.
    autocompleteDiv.innerHTML = '';
    matches.forEach(venue => {
      const opt = document.createElement('div');
      opt.style.cssText = 'padding: 10px 12px; cursor: pointer; border-bottom: 1px solid rgba(255,255,255,0.05); transition: background 0.2s;';
      opt.textContent = venue;
      opt.addEventListener('mouseover', () => { opt.style.background = 'rgba(255,255,255,0.08)'; });
      opt.addEventListener('mouseout',  () => { opt.style.background = 'transparent'; });
      opt.addEventListener('click', () => { window.selectVenue(venue); });
      autocompleteDiv.appendChild(opt);
    });

    autocompleteDiv.style.display = 'block';
  });

  // v94: Add Enter key support for venue search
  venueInput.addEventListener('keypress', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      autocompleteDiv.style.display = 'none';
      applyFilters();
    }
  });

  // Close autocomplete when clicking outside
  document.addEventListener('click', (e) => {
    if (!venueInput.contains(e.target) && !autocompleteDiv.contains(e.target)) {
      autocompleteDiv.style.display = 'none';
    }
  });

  // Global function to select venue from autocomplete
  window.selectVenue = function(venueName) {
    venueInput.value = venueName;
    autocompleteDiv.style.display = 'none';
    // v94: Auto-apply filters when venue is selected
    applyFilters();
  };

  // City autocomplete with arrow key navigation
  const cityInput = document.getElementById('searchCity');
  const cityAutocompleteDiv = document.getElementById('cityAutocomplete');
  let cityAutocompleteIndex = -1;
  let cityAutocompleteMatches = [];

  // Load cities on page load
  async function loadCities() {
    try {
      allCities = await apiGet('/api/cities/all');
    } catch (error) {
      console.error('Failed to load cities:', error);
      allCities = [];
    }
  }

  cityInput.addEventListener('input', (e) => {
    const value = e.target.value.toLowerCase().trim();
    
    if (!value || value.length < 2) {
      cityAutocompleteDiv.style.display = 'none';
      cityAutocompleteIndex = -1;
      cityAutocompleteMatches = [];
      return;
    }

    const matches = allCities.filter(city => 
      city.city.toLowerCase().includes(value) ||
      city.state.toLowerCase() === value
    ).slice(0, 10); // Limit to 10 results

    if (matches.length === 0) {
      cityAutocompleteDiv.style.display = 'none';
      cityAutocompleteIndex = -1;
      cityAutocompleteMatches = [];
      return;
    }

    cityAutocompleteMatches = matches;
    cityAutocompleteIndex = -1; // Reset selection when new matches appear
    
    renderCityAutocomplete();
    cityAutocompleteDiv.style.display = 'block';
  });
  
  // Helper function to render city autocomplete with highlight
  function renderCityAutocomplete() {
    cityAutocompleteDiv.innerHTML = cityAutocompleteMatches.map((city, index) => {
      const isHighlighted = index === cityAutocompleteIndex;
      return `
        <div 
          data-city-index="${index}"
          style="
            padding: 10px 12px;
            cursor: pointer;
            border-bottom: 1px solid rgba(255,255,255,0.05);
            transition: background 0.2s;
            background: ${isHighlighted ? 'rgba(255,255,255,0.08)' : 'transparent'};
          "
          onmouseover="this.style.background='rgba(255,255,255,0.08)'"
          onmouseout="this.style.background='${isHighlighted ? 'rgba(255,255,255,0.08)' : 'transparent'}'"
          onclick="selectCity('${city.city}', '${city.state}', ${city.lat}, ${city.lon})">
          <strong>${city.city}</strong>, ${city.state}
        </div>
      `;
    }).join('');
  }
  
  // Add keyboard navigation for city autocomplete
  cityInput.addEventListener('keydown', (e) => {
    if (cityAutocompleteDiv.style.display === 'none' || cityAutocompleteMatches.length === 0) {
      return;
    }
    
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      cityAutocompleteIndex = (cityAutocompleteIndex + 1) % cityAutocompleteMatches.length;
      renderCityAutocomplete();
      
      // Scroll into view if needed
      const highlighted = cityAutocompleteDiv.querySelector(`[data-city-index="${cityAutocompleteIndex}"]`);
      if (highlighted) {
        highlighted.scrollIntoView({ block: 'nearest' });
      }
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      cityAutocompleteIndex = cityAutocompleteIndex <= 0 
        ? cityAutocompleteMatches.length - 1 
        : cityAutocompleteIndex - 1;
      renderCityAutocomplete();
      
      // Scroll into view if needed
      const highlighted = cityAutocompleteDiv.querySelector(`[data-city-index="${cityAutocompleteIndex}"]`);
      if (highlighted) {
        highlighted.scrollIntoView({ block: 'nearest' });
      }
    } else if (e.key === 'Enter') {
      e.preventDefault();
      
      if (cityAutocompleteIndex >= 0 && cityAutocompleteIndex < cityAutocompleteMatches.length) {
        // Select the highlighted city
        const selectedCity = cityAutocompleteMatches[cityAutocompleteIndex];
        selectCity(selectedCity.city, selectedCity.state, selectedCity.lat, selectedCity.lon);
      } else {
        // No selection, just close and apply filters
        cityAutocompleteDiv.style.display = 'none';
        applyFilters();
      }
    } else if (e.key === 'Escape') {
      e.preventDefault();
      cityAutocompleteDiv.style.display = 'none';
      cityAutocompleteIndex = -1;
    }
  });

  // Close city autocomplete when clicking outside
  document.addEventListener('click', (e) => {
    if (!cityInput.contains(e.target) && !cityAutocompleteDiv.contains(e.target)) {
      cityAutocompleteDiv.style.display = 'none';
    }
  });

  // Global function to select city from autocomplete
  window.selectCity = function(cityName, state, lat, lon) {
    cityInput.value = cityName;
    filters.city = cityName.toLowerCase();
    filters.cityCoords = { lat, lon };
    cityAutocompleteDiv.style.display = 'none';
    // v94: Auto-apply filters when city is selected
    applyFilters();
  };

  function applyFilters() {
    // v96: If Search Gigs section is collapsed, ignore the filter panel and
    // show gigs that match the artist's own profile type (from artist-edit).
    // Only when the artist expands Search Gigs do the panel choices take over.
    const _searchSection = document.getElementById('searchGigsSection');
    const _searchExpanded = _searchSection && _searchSection.style.display !== 'none';
    if (!_searchExpanded) {
      const _profileType = artistData && artistData.artist_type;
      const _profileFormats = artistData && artistData.band_formats
        ? artistData.band_formats.split(',').map(f => f.trim()).filter(Boolean)
        : [];
      const _slotMatchesProfile = (s) => {
        const st = (s.artist_type || '').trim();
        if (!st || st === 'Any') return true;
        if (!_profileType) return true;
        if (st !== _profileType) return false;
        // Live Band → also require slot lineup overlap when artist has lineups set
        if (_profileType === 'Live Band' && _profileFormats.length > 0 && s.band_formats) {
          const sf = s.band_formats.split(',').map(f => f.trim()).filter(Boolean);
          if (sf.length > 0 && !sf.some(f => _profileFormats.includes(f))) return false;
        }
        return true;
      };
      /* Distance FIRST, then the type match. Either order gives the same
         set; this one reads as "near me, and something I can play", which
         is the question the collapsed view is answering. */
      const _inRange = (allGigs || []).filter(withinDefaultRadius);
      gigs = _profileType
        ? _inRange.filter(g => {
            if (g.slots && g.slots.length > 0) {
              return g.slots.some(_slotMatchesProfile);
            }
            if (!g.artist_type || g.artist_type === 'Any') return true;
            if (g.artist_type !== _profileType) return false;
            if (_profileType === 'Live Band' && _profileFormats.length > 0 && g.band_formats) {
              const gf = g.band_formats.split(',').map(f => f.trim()).filter(Boolean);
              if (gf.length > 0 && !gf.some(f => _profileFormats.includes(f))) return false;
            }
            return true;
          })
        : [..._inRange];
      // The venue list is built from what is in range BEFORE the venue
      // scope is applied, or switching a venue off would delete its own
      // button and leave no way back.
      _renderVenueToggles(gigs);
      gigs = _applyVenueScope(gigs);
      _renderVenueScopeButton();
      renderCalendar();
      /* Say that the view is narrowed. A filter the artist never chose and
         cannot see is indistinguishable from an empty platform -- and an
         absence is the one thing they cannot debug. Only when it is
         actually narrowing something, so a line about 50 miles does not
         appear on an account we have no location for. */
      const _resEl = document.getElementById('searchResults');
      if (_resEl) {
        const _hidden = (allGigs || []).length - _inRange.length;
        _resEl.textContent = _hidden > 0
          ? `Showing gigs within ${DEFAULT_RADIUS_MILES} miles. `
            + `${_hidden} further away ${_hidden === 1 ? 'is' : 'are'} hidden `
            + `\u2014 open Search Gigs to change the distance.`
          : '';
      }
      return;
    }

    const cityInput = document.getElementById('searchCity').value.trim();

    filters = {
      venue: document.getElementById('searchVenue').value.toLowerCase(),
      city: cityInput.toLowerCase(),
      minPay: parseFloat(document.getElementById('minPay').value) || 0,
      mileRadius: parseFloat(document.getElementById('mileRadius').value) || 20,
      hasStage: document.getElementById('hasStage').getAttribute('data-active') === 'true',
      hasSoundEquipment: document.getElementById('hasSoundEquipment').getAttribute('data-active') === 'true',
      hasLighting: document.getElementById('hasLighting').getAttribute('data-active') === 'true'
    };

    // If city was typed but we don't have coords, look it up
    if (filters.city && !filters.cityCoords) {
      const cityMatch = allCities.find(c => 
        c.city.toLowerCase() === filters.city
      );
      if (cityMatch) {
        filters.cityCoords = { lat: cityMatch.lat, lon: cityMatch.lon };
      }
    }

    let filtered = [...allGigs];

    // v96: Venue narrows the set first (was: early return that bypassed all pill
    // filters). Pill filters still apply afterward so unchecking a Type/Lineup/
    // Style hides matching gigs at the typed venue too.
    // Everything that survived the city/radius narrowing, kept aside for
    // the venue buttons below -- see _renderVenueToggles for why it must
    // be the pre-venue-filter set.
    const _beforeVenueFilter = filtered.slice();

    if (filters.venue) {
      filtered = filtered.filter(g => g.venue_name && g.venue_name.toLowerCase().includes(filters.venue));
    }

    // The venue scope, through the same helper the collapsed exit uses.
    filtered = _applyVenueScope(filtered);

    // v96: City + radius narrows first as well (moved from later in the pipeline).
    if (filters.city && filters.cityCoords) {
      filtered = filtered.filter(g => {
        if (!g.venue_lat || !g.venue_lon) return true;
        const distance = calculateDistance(
          filters.cityCoords.lat, filters.cityCoords.lon,
          g.venue_lat, g.venue_lon
        );
        return distance <= filters.mileRadius;
      });
    } else if (filters.city) {
      filtered = filtered.filter(g => {
        if (!g.city) return false;
        const gigCity = g.city.toLowerCase().trim();
        return gigCity.includes(filters.city) || filters.city.includes(gigCity);
      });
    }

    // v96: When venue or city changes, auto-populate the Type/Lineup/Style pills
    // to whichever values appear in the venue/city-narrowed set. User then
    // deselects pills to further narrow.
    const _autoPopKey = `${filters.venue}|${filters.city}`;
    if (_autoPopKey !== _lastAutoPopKey) {
      _lastAutoPopKey = _autoPopKey;
      if (filters.venue || filters.city) {
        _autoPopulatePillsFromGigs(filtered);
      }
    }

    // v96: If no Artist Type selected, calendar is blank (nothing to show)
    const activeArtistTypes = Array.from(document.querySelectorAll('.artist-type-filter-toggle[data-active="true"]')).map(btn => btn.getAttribute('data-type'));
    if (activeArtistTypes.length === 0) {
      gigs = [];
      renderCalendar();
      document.getElementById('searchResults').textContent = 'Select an Artist Type to see gigs';
      return;
    }

    // Filter by minimum pay (uses effective pay including venue overrides)
    if (filters.minPay > 0) {
      filtered = filtered.filter(g => {
        const effectivePay = getEffectivePay(g);
        return effectivePay >= filters.minPay;
      });
    }
    
    // Filter by amenities
    if (filters.hasStage) {
      filtered = filtered.filter(g => {
        const hasStage = g.has_stage === 1 || g.has_stage === true;
        return hasStage;
      });
    }
    if (filters.hasSoundEquipment) {
      filtered = filtered.filter(g => g.has_sound_equipment === 1 || g.has_sound_equipment === true);
    }
    if (filters.hasLighting) {
      filtered = filtered.filter(g => g.has_lighting === 1 || g.has_lighting === true);
    }
    
    // v96: Live Band lineup + style rules used by single-slot and multi-slot paths.
    const isLiveBandActive = document.querySelector('.artist-type-filter-toggle[data-type="Live Band"]')?.getAttribute('data-active') === 'true';
    const activeBandFormats = Array.from(document.querySelectorAll('.band-format-filter-toggle[data-active="true"]')).map(btn => btn.getAttribute('data-format'));
    const activeStyles = Array.from(document.querySelectorAll('.style-filter-toggle[data-active="true"]')).map(btn => btn.getAttribute('data-style'));
    // Live Band selected but zero lineups OR zero styles → no Live Band results allowed.
    const _liveBandBlocked = isLiveBandActive && (activeBandFormats.length === 0 || activeStyles.length === 0);

    const _slotMatchesActive = (s) => {
      const st = (s.artist_type || '').trim();
      const effectiveType = st && st !== 'Any' ? st : null;
      if (effectiveType && !activeArtistTypes.includes(effectiveType)) return false;
      if (effectiveType === 'Live Band') {
        if (_liveBandBlocked) return false;
        if (activeBandFormats.length > 0 && s.band_formats) {
          const sf = s.band_formats.split(',').map(f => f.trim()).filter(Boolean);
          if (sf.length > 0 && !sf.some(f => activeBandFormats.includes(f))) return false;
        }
        if (activeStyles.length > 0 && s.styles) {
          const ss = s.styles.split(',').map(x => x.trim()).filter(Boolean);
          if (ss.length > 0 && !ss.some(x => activeStyles.includes(x))) return false;
        }
      }
      return true;
    };

    // Filter by artist type + band format + styles (unified for single- and multi-slot).
    filtered = filtered.filter(g => {
      if (g.slots && g.slots.length > 0) {
        return g.slots.some(_slotMatchesActive);
      }
      const gt = (g.artist_type || '').trim();
      const effectiveType = gt && gt !== 'Any' ? gt : null;
      if (effectiveType && !activeArtistTypes.includes(effectiveType)) return false;
      if (effectiveType === 'Live Band') {
        if (_liveBandBlocked) return false;
        if (activeBandFormats.length > 0 && g.band_formats) {
          const gf = g.band_formats.split(',').map(f => f.trim()).filter(Boolean);
          if (gf.length > 0 && !gf.some(f => activeBandFormats.includes(f))) return false;
        }
        if (activeStyles.length > 0 && g.styles) {
          const gs = g.styles.split(',').map(x => x.trim()).filter(Boolean);
          if (gs.length > 0 && !gs.some(x => activeStyles.includes(x))) return false;
        }
      }
      return true;
    });

    gigs = filtered;
    renderCalendar();
    
    const resultsEl = document.getElementById('searchResults');

    // 2026-11-19: say so when the calendar is scoped to ONE venue, and
    // give a one-click way out.
    //
    // The owner's point was that a venue-filtered calendar is useful --
    // *"maybe i only want to see Venue Demo's gigs, not the rest. this is
    // a way to simplify the calendar view"* -- but the filter that does it
    // lives inside a panel that is collapsed by default. A calendar
    // quietly showing one venue's nights, with no visible reason, reads as
    // a calendar missing gigs. This banner is the visible half.
    // Built from the set BEFORE the venue scope narrowed it.
    _renderVenueToggles(_beforeVenueFilter);
    _renderVenueScopeButton();

    if (filters.city) {
      // Capitalize city name for display (filters.city is lowercase for matching)
      const cityDisplay = filters.city.split(' ').map(word => 
        word.charAt(0).toUpperCase() + word.slice(1)
      ).join(' ');
      resultsEl.textContent = `Found ${filtered.length} gig${filtered.length !== 1 ? 's' : ''} within ${filters.mileRadius} miles of ${cityDisplay}`;
    } else {
      resultsEl.textContent = `Found ${filtered.length} gig${filtered.length !== 1 ? 's' : ''} matching your filters`;
    }
  }

  // Haversine distance calculation (miles)
  function calculateDistance(lat1, lon1, lat2, lon2) {
    const R = 3956; // Earth radius in miles
    const dLat = (lat2 - lat1) * Math.PI / 180;
    const dLon = (lon2 - lon1) * Math.PI / 180;
    const a = Math.sin(dLat/2) * Math.sin(dLat/2) +
              Math.cos(lat1 * Math.PI / 180) * Math.cos(lat2 * Math.PI / 180) *
              Math.sin(dLon/2) * Math.sin(dLon/2);
    const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1-a));
    return R * c;
  }

  // REMOVED: renderNotifications - now handled by activity-center.js

  // Load cities for autocomplete
  await loadCities();

  // v73: Load artist info and APPLY city filter by default
  try {
    const artistInfo = await apiGet(`/api/artists/${artistId}`);
    if (artistInfo && artistInfo.city) {
      // Set default city in the input field (visible to user)
      const cityMatch = allCities.find(c => 
        c.city.toLowerCase() === artistInfo.city.toLowerCase()
      );
      
      if (cityMatch) {
        // v73: Store for Clear Filters
        artistDefaultCity = {
          name: cityMatch.city,
          coords: { lat: cityMatch.lat, lon: cityMatch.lon }
        };
        
        document.getElementById('searchCity').value = cityMatch.city;
        // v73: SET filters to activate by default
        filters.city = cityMatch.city.toLowerCase();
        filters.cityCoords = { lat: cityMatch.lat, lon: cityMatch.lon };
      }
    }
  } catch (error) {
  }

  /* PUBLISHED BEFORE THE FIRST AWAIT, and that placement is the whole
   * fix for a button that appeared only sometimes (2026-12-02, the owner:
   * *"Mark Available Dates button sometimes shows up and sometimes
   * doesn't. when i refresh page it goes away."*).
   *
   * This module is one big async IIFE. These three used to be published
   * ~300 lines below, at the bottom of the file with every other export
   * -- which in an async IIFE means AFTER every `await` above them has
   * resolved. So the order on a fresh load was: load everything, then
   * `applyFilters()` -> `renderCalendar()` -> `_abgSyncAvailBulkBtn()`,
   * which read `window._abgAllGigs` while it was still `undefined`,
   * found no venues behind the button and left it hidden. The
   * `defineProperty` ran a moment later, so any LATER paint -- the
   * 60-second poll, a month change, a filter tweak -- revealed it. That
   * is both halves of the symptom: it turns up if you wait or interact,
   * and a fresh load hides it again.
   *
   * `_abgGigClass` had the same hole one line down, which is worse than a
   * missing button: `artist-availability-bulk.js` falls back to
   * `cls = 'open'` when it cannot reach the function, so a bulk list
   * opened in that window would offer "I'm Available" on every row,
   * booked and blocked ones included.
   *
   * Safe to hoist: all three are `get:` accessors over `let` bindings
   * declared at the top of the module, so they read whatever the current
   * value is rather than capturing an empty array.
   *
   * The UNFILTERED list, deliberately -- `_abgGigs` is the
   * search-filtered copy, and an artist who had typed a city into the
   * filter would have got a bulk list missing the dates they came to
   * mark, with nothing on screen saying why. And the bulk list reuses
   * `getGigClass` rather than re-deciding who may mark what: a second
   * copy of that rule is how the two screens would start disagreeing
   * about the same night. */
  Object.defineProperty(window, '_abgAllGigs',
                        { get: () => allGigs, configurable: true });
  window._abgGigClass = getGigClass;
  /* The act's preferred rows, for the same button. It must not depend on
     a gig existing at all (2026-12-02, the owner: *"if artist is a
     preferred artist of any venue that curates their own dates, this
     button should always be shown"*) -- a hand-booking venue that has
     approved this act and posted nothing yet is a venue the act should
     still be able to open and see "no dates posted" about, rather than
     wonder where the button went. */
  Object.defineProperty(window, '_abgPreferredVenues',
                        { get: () => preferredVenues, configurable: true });

  await loadGigs();
  await loadMyGigs();
  await loadArtistAvailability();   // 2026-11-21: colours the bubbles
  /* THE ANSWERS HAVE LANDED, which is a different fact from "the gigs
     have landed" and the one a deep link has to wait for (2026-12-04,
     the owner, following the ask-dates email's button: *"it opened up
     the popup that wasn't showing the correct current responses"*).

     `?avail_venue=` opened the bulk list as soon as `_abgAllGigs` held a
     gig for that venue -- but every ANSWER on that screen comes from
     somewhere else: `_myAvailabilityGigIds` and `_myUnavailableGigIds`
     from `loadArtistAvailability`, and `isMyGig` from `myGigs`, which is
     `loadMyGigs`. Open between those fetches and every row reads
     "nothing said" about a night the act had already answered -- which
     is worse than a slow screen, because the act then presses the answer
     it already gave.

     A FLAG, not "are the sets non-empty": an act with no answers yet has
     two legitimately empty sets, and waiting for content would hang on
     the commonest case. It is set whether the fetch succeeded or not --
     it means "the first pass is done", and `loadArtistAvailability`
     swallows its own failure by design (an empty set costs a colour;
     guessing would tell an act it had answered something it had not). */
  window._abgAnswersReady = true;
  await loadVenueFrequencies();
  await loadPreferredVenues();
  await loadArtistData(); // v94: Load artist data for type matching
  await loadVenueBlastSettings(); // fetch blink/blast prefs for all venues in gig list
  
  // If the authenticated user doesn't have access to this artist profile
  // (e.g. URL was edited to another artist_id), show a blocking message and stop.
  if (!artistData) {
    showNoArtistAccessAndStop();
    return;
  }
  
  // Update venue autocomplete list
  updateVenueList();
  
  // v73: Apply filters immediately on page load
  applyFilters();

  // ── Deep link: declined_gig param — artist just clicked "Not Available" in email ──
  const declinedGigId = params.get('declined_gig');
  if (declinedGigId) {
    // Close any stale modal, clear URL param, reload gigs fresh
    const _ov = document.getElementById('modalOverlay');
    if (_ov) _ov.classList.add('hidden');
    // Strip URL params so refresh doesn't re-trigger
    window.history.replaceState({}, '', window.location.pathname + (params.get('artist_id') ? '?artist_id=' + params.get('artist_id') : ''));
    // Reload gigs to get fresh has_active_waitlist state
    await loadGigs();
    await loadArtistWaitlists();
    renderCalendar();
  }

  // ── Deep link: auto-open gig modal if open_gig param is in URL ─────────
  const openGigId = params.get('open_gig');
  const blastToken = params.get('blast_token');
  if (openGigId) {
    if (blastToken) window._blastToken = blastToken;
    let targetGig = gigs.find(g => g.id === parseInt(openGigId, 10));
    if (targetGig) {
      const gigDate = new Date(targetGig.date + 'T12:00:00');
      currentDate = new Date(gigDate.getFullYear(), gigDate.getMonth(), 1);
      renderCalendar();
      setTimeout(() => openGigModal(targetGig), 150);
    } else {
      // Gig not in local array — fetch it directly (may be a past/booked/different-month gig)
      console.warn(`[deep-link] Gig ${openGigId} not found locally, fetching directly`);
      apiGet(`/api/gigs/${openGigId}/detail`).then(gig => {
        if (gig && gig.id) {
          const gigDate = new Date(gig.date + 'T12:00:00');
          currentDate = new Date(gigDate.getFullYear(), gigDate.getMonth(), 1);
          renderCalendar();
          setTimeout(() => openGigModal(gig), 150);
        } else {
          console.warn(`[deep-link] Gig ${openGigId} not found via direct fetch either`);
        }
      }).catch(e => console.warn('[deep-link] Direct fetch failed:', e));
    }
  }

  // =====================================================
  // LOAD MY VENUES
  // =====================================================
  
  let allVenuesData = [];
  let filteredVenuesData = [];
  
  document.querySelectorAll('.amenity-toggle').forEach(btn => {
    btn.addEventListener('click', function() {
      const isActive = this.getAttribute('data-active') === 'true';
      
      if (isActive) {
        // Turn off - show "Any" again
        this.setAttribute('data-active', 'false');
        this.textContent = 'Any';
        this.style.background = 'rgba(255,255,255,0.05)';
        this.style.borderColor = 'rgba(255,255,255,0.2)';
        this.style.color = 'var(--text-muted)';
      } else {
        // Turn on - show "✓ Yes"
        this.setAttribute('data-active', 'true');
        this.textContent = '✓ Yes';
        this.style.background = 'rgba(16, 185, 129, 0.2)';
        this.style.borderColor = '#10b981';
        this.style.color = '#10b981';
      }
      
      // v73: Auto-apply filters when amenity is toggled
      applyFilters();
    });
  });
  
  // Artist Type Filter Handling (for Search Gigs)
  document.querySelectorAll('.artist-type-filter-toggle').forEach(btn => {
    btn.addEventListener('click', function() {
      const isActive = this.getAttribute('data-active') === 'true';
      const type = this.getAttribute('data-type');
      
      if (isActive) {
        // Turn off
        this.setAttribute('data-active', 'false');
        this.style.background = 'rgba(255,255,255,0.05)';
        this.style.borderColor = 'rgba(255,255,255,0.2)';
        this.style.color = 'var(--text-muted)';
      } else {
        // Turn on
        this.setAttribute('data-active', 'true');
        this.style.background = 'rgba(34, 197, 94, 0.2)';
        this.style.borderColor = 'rgba(34, 197, 94, 0.5)';
        this.style.color = '#22c55e';
      }
      
      // Show/hide band format + style bubbles
      const bandFormatContainer = document.getElementById('bandFormatBubblesArtist');
      const styleContainer = document.getElementById('styleBubblesArtist');
      const liveBandBtn = document.querySelector('.artist-type-filter-toggle[data-type="Live Band"]');
      const isLiveBandActive = liveBandBtn && liveBandBtn.getAttribute('data-active') === 'true';

      if (bandFormatContainer) {
        bandFormatContainer.style.display = isLiveBandActive ? 'block' : 'none';
      }
      if (styleContainer) {
        styleContainer.style.display = isLiveBandActive ? 'block' : 'none';
      }

      applyFilters();
    });
  });

  // v96: Populate + wire Styles pills (parallel to Lineup)
  const _STYLE_OPTIONS_SG = (window.GF_STYLES || ['Rock','Pop','Country','Hip-Hop','Jazz','Latin','Rap','Reggae']);
  const _styleListEl = document.getElementById('styleBubblesArtistList');
  if (_styleListEl) {
    _styleListEl.innerHTML = _STYLE_OPTIONS_SG.map(s =>
      `<button class="style-filter-toggle" data-active="false" data-style="${s}" style="`
      + `padding: 4px 6px;`
      + `background: rgba(255,255,255,0.05);`
      + `border: 1px solid rgba(255,255,255,0.2);`
      + `color: var(--text-muted);`
      + `border-radius: 6px;`
      + `cursor: pointer;`
      + `transition: all 0.2s;`
      + `font-size: 0.75rem;`
      + `font-weight: 500;`
      + `">${s}</button>`
    ).join('');
    _styleListEl.querySelectorAll('.style-filter-toggle').forEach(btn => {
      btn.addEventListener('click', function() {
        const isActive = this.getAttribute('data-active') === 'true';
        if (isActive) {
          this.setAttribute('data-active', 'false');
          this.style.background = 'rgba(255,255,255,0.05)';
          this.style.borderColor = 'rgba(255,255,255,0.2)';
          this.style.color = 'var(--text-muted)';
        } else {
          this.setAttribute('data-active', 'true');
          this.style.background = 'rgba(34, 197, 94, 0.2)';
          this.style.borderColor = 'rgba(34, 197, 94, 0.5)';
          this.style.color = '#22c55e';
        }
        applyFilters();
      });
    });
  }

  // Band Format Filter Handling (for Search Gigs)
  document.querySelectorAll('.band-format-filter-toggle').forEach(btn => {
    btn.addEventListener('click', function() {
      const isActive = this.getAttribute('data-active') === 'true';
      
      if (isActive) {
        // Turn off
        this.setAttribute('data-active', 'false');
        this.style.background = 'rgba(255,255,255,0.05)';
        this.style.borderColor = 'rgba(255,255,255,0.2)';
        this.style.color = 'var(--text-muted)';
      } else {
        // Turn on
        this.setAttribute('data-active', 'true');
        this.style.background = 'rgba(34, 197, 94, 0.2)';
        this.style.borderColor = 'rgba(34, 197, 94, 0.5)';
        this.style.color = '#22c55e';
      }
      
      applyFilters();
    });
  });
  
  // Set default artist type filters based on artist's profile
  // v96: Clear the HTML-preset Live Band+Full Band defaults first, then activate
  // ONLY the artist's own type — keeps Search Gigs consistent with the artist profile.
  document.querySelectorAll('.artist-type-filter-toggle').forEach(btn => {
    btn.setAttribute('data-active', 'false');
    btn.style.background = 'rgba(255,255,255,0.05)';
    btn.style.borderColor = 'rgba(255,255,255,0.2)';
    btn.style.color = 'var(--text-muted)';
  });
  document.querySelectorAll('.band-format-filter-toggle').forEach(btn => {
    btn.setAttribute('data-active', 'false');
    btn.style.background = 'rgba(255,255,255,0.05)';
    btn.style.borderColor = 'rgba(255,255,255,0.2)';
    btn.style.color = 'var(--text-muted)';
  });
  document.querySelectorAll('.style-filter-toggle').forEach(btn => {
    btn.setAttribute('data-active', 'false');
    btn.style.background = 'rgba(255,255,255,0.05)';
    btn.style.borderColor = 'rgba(255,255,255,0.2)';
    btn.style.color = 'var(--text-muted)';
  });
  const _bandFormatContainer = document.getElementById('bandFormatBubblesArtist');
  const _styleContainer = document.getElementById('styleBubblesArtist');
  if (_bandFormatContainer) _bandFormatContainer.style.display = 'none';
  if (_styleContainer) _styleContainer.style.display = 'none';

  if (artistData && artistData.artist_type) {
    const typeBtn = document.querySelector(`.artist-type-filter-toggle[data-type="${artistData.artist_type}"]`);
    if (typeBtn) {
      typeBtn.setAttribute('data-active', 'true');
      typeBtn.style.background = 'rgba(34, 197, 94, 0.2)';
      typeBtn.style.borderColor = 'rgba(34, 197, 94, 0.5)';
      typeBtn.style.color = '#22c55e';
    }

    // Show band format + style bubbles, activate artist's lineups/styles if Live Band
    if (artistData.artist_type === 'Live Band') {
      if (_bandFormatContainer) _bandFormatContainer.style.display = 'block';
      if (_styleContainer) _styleContainer.style.display = 'block';
      if (artistData.band_formats) {
        artistData.band_formats.split(',').map(f => f.trim()).forEach(format => {
          const formatBtn = document.querySelector(`.band-format-filter-toggle[data-format="${format}"]`);
          if (formatBtn) {
            formatBtn.setAttribute('data-active', 'true');
            formatBtn.style.background = 'rgba(34, 197, 94, 0.2)';
            formatBtn.style.borderColor = 'rgba(34, 197, 94, 0.5)';
            formatBtn.style.color = '#22c55e';
          }
        });
      }
      if (artistData.styles) {
        artistData.styles.split(',').map(s => s.trim()).forEach(style => {
          const styleBtn = document.querySelector(`.style-filter-toggle[data-style="${style}"]`);
          if (styleBtn) {
            styleBtn.setAttribute('data-active', 'true');
            styleBtn.style.background = 'rgba(34, 197, 94, 0.2)';
            styleBtn.style.borderColor = 'rgba(34, 197, 94, 0.5)';
            styleBtn.style.color = '#22c55e';
          }
        });
      }
    }
  }
  
  // Auto-apply filters on page load to show filtered calendar
  applyFilters();
  
  // Load venues on page load
  // v73: Removed - using my-venues-redesign.js
  
  // v73: Expose openGigModal on window for My Venues
  window.openGigModal = openGigModal;
  // Expose applyFilters globally for preferred venue search
  window.applyFilters = applyFilters;
  // NOTE (Phase 2 May 2026): no longer publishing showSuccessModal /
  // showStyledModal to window. The canonical versions are gf-modals.js's
  // window.showSuccessModal / window.showStyledModal; this module's local
  // versions are now thin adapters that delegate there. Reassigning to
  // window would point window at the adapter, causing infinite recursion
  // when the adapter calls window's version. External callers
  // (gig-modal.js etc.) get the canonical helpers directly from window —
  // they don't need the adapter's mapping logic.
  window.loadGigs = loadGigs;
  window.loadMyGigs = loadMyGigs;
  window.renderCalendar = renderCalendar;
  // Compound refresh used by the hold-offers banner after a Book/
  // Decline — reloads gigs (refreshes the holdOfferGigIds set as a
  // side effect) and re-paints the calendar so the bubble color
  // matches the new offer state.
  window.refreshArtistGigs = async function () {
    try {
      await loadGigs();
      if (typeof renderCalendar === 'function') renderCalendar();
    } catch (_) {}
  };
  // Exposed so the contract signing modal (and any other post-action
  // handler) can refresh the per-artist hold-blink set immediately
  // after a state change — banner Book / contract sign / decline.
  // Without this the gig bubble keeps its purple "you're on the
  // clock" overlay until the 60s poll.
  window.loadHoldOfferGigIds = loadHoldOfferGigIds;
  // Expose gigs array so waitlist functions (defined on window) can access it
  Object.defineProperty(window, '_abgGigs', { get: () => gigs, configurable: true });
  /* `_abgAllGigs`, `_abgGigClass` and `_abgPreferredVenues` are published
     EARLY now -- see the block above `await loadGigs()`. Left here as a
     signpost because this is where every other export lives, and the
     next reader will look for them here. */
  /* The same sentence the calendar bubble's tooltip carries. Exposed so the
     bulk list can say WHY a date it is showing cannot be marked -- "wrong
     type of artist for this gig", "your preferred status was revoked" --
     instead of a bare greyed row the artist has to guess at. */
  window._abgGigHoverTitle = getGigHoverTitle;

  // Auto-refresh gig data every 60s so waitlist changes, cancellations, and new bookings
  // are reflected without requiring a manual page refresh.
  // v96: applyFilters() (not renderCalendar) so the current filter state — including
  // Search Gigs panel choices when expanded, or the artist's profile-type default when
  // collapsed — is preserved across auto-refreshes.
  setInterval(async () => {
    try {
      await loadGigs();
      await loadMyGigs();
      await loadVenueBlastSettings();
      applyFilters();
    } catch (_e) {}
  }, 60000);
});

// Phase 2 migration (May 2026): the old dom-builder version of this helper
// shipped its own inline cssText. Now a thin adapter that delegates to the
// canonical window.showStyledModal in gf-modals.js. Only adapts the legacy
// button shape ({text, style, action} → {text, style, onClick}). Auto-tone
// based on title text is handled centrally inside gf-modals._buildModal,
// so every call site across the app gets consistent tones without each
// caller needing to pass {tone:'error'} explicitly.
/**
 * Pre-booking time-conflict check. Calls /api/gigs/{id}/booking-precheck.
 * Returns:
 *   true   → no conflict OR user confirmed proximity warning → proceed with booking
 *   false  → hard overlap with existing booking, alert shown → caller MUST abort
 *
 * Soft-fails to true on network/server error — the backend's _enforce check
 * is the authoritative gate; the precheck is just for UX.
 *
 * Why a single helper: the slot-book button gates ALL booking flows
 * (direct, contract-signing modal, PDF contract, per-gig PDF), so one
 * precheck call up-front covers every downstream path.
 */
async function runBookingPrecheck(gigId, artistId, slotId) {
  try {
    const url = `/api/gigs/${gigId}/booking-precheck?artist_id=${artistId}` +
                (slotId ? '&slot_id=' + slotId : '');
    const res = await fetch(url, { credentials: 'include' });
    if (!res.ok) return true; // backend will hard-block real conflicts anyway
    const data = await res.json();

    if (data.overlap && data.other) {
      const o = data.other;
      const _fmt = (t) => {
        if (!t || typeof t !== 'string' || !t.includes(':')) return t || '';
        const [h, m] = t.split(':').map(n => parseInt(n, 10));
        if (isNaN(h)) return t;
        const ampm = h >= 12 ? 'PM' : 'AM';
        return `${((h + 11) % 12) + 1}:${String(m||0).padStart(2,'0')} ${ampm}`;
      };
      window.showAlert(
        `You're already booked at ${o.venue_name} on ${o.gig_date} from ${_fmt(o.start_time)} to ${_fmt(o.end_time)}. ` +
        `Cancel that booking first if you want to take this one instead.`,
        'Time Conflict — Cannot Book'
      );
      return false;
    }

    // W-9 (2026-11-16). Hard stop, and placed BEFORE the proximity confirm
    // and the contract step: the backend 403s this booking at book_slot /
    // book_gig / book-with-contract, so there is nothing to confirm and no
    // reason to make the artist read a contract first. Reported by
    // /booking-precheck from routes/tax.py:w9_gate_state — the same helper
    // those gates' logic mirrors, so this never promises a block that
    // wouldn't happen or stays quiet about one that would.
    //
    // Only `blocked` is branched on: true means THIS venue requires a
    // current W-9 and this artist's newest filing is older than the venue's
    // calendar year. An artist at a venue with no requirement never sees it.
    if (data.w9 && data.w9.blocked) {
      const _vName = (typeof data.w9.venue_name === 'string' && data.w9.venue_name)
        ? data.w9.venue_name : 'This venue';
      const _stale = data.w9.tax_year
        ? `Your most recent W-9 is from <strong>${data.w9.tax_year}</strong>, so it needs recertifying for ${data.w9.venue_year}.`
        : `You don't have a W-9 on file yet.`;
      window.showStyledModal(
        'W-9 Required by This Venue',
        `<p style="margin:0 0 12px 0;line-height:1.6;">${_vName} requires an up-to-date W-9 on file before you can book. ` +
        `They need it to issue your 1099 at year end.</p>` +
        `<p style="margin:0 0 12px 0;line-height:1.6;">${_stale}</p>` +
        `<p style="margin:0;line-height:1.6;color:var(--text-muted);font-size:0.9rem;">` +
        `It takes a couple of minutes, and it only has to be done once a year. ` +
        `Not every venue asks for one.</p>`,
        [
          { text: 'Not now', style: 'ghost' },
          { text: 'File My W-9', style: 'primary', onClick: function () {
              if (typeof window.goToArtistTaxInfo === 'function') window.goToArtistTaxInfo();
            } }
        ]
      );
      return false;
    }

    if (data.within_window && data.other) {
      const o = data.other;
      const mins = data.minutes_apart || 0;
      const hoursDisplay = mins < 60
        ? `${mins} minute${mins === 1 ? '' : 's'}`
        : `${(mins / 60).toFixed(1).replace(/\.0$/, '')} hours`;
      const whenPhrase = data.direction === 'before'
        ? `ends ${hoursDisplay} before this one starts`
        : `starts ${hoursDisplay} after this one ends`;
      const proceed = await new Promise(resolve => {
        window.showConfirm(
          '⏰ Close to Another Booking',
          `You're already booked at ${o.venue_name} on ${o.gig_date} (${formatTime12Hour(o.start_time)}–${formatTime12Hour(o.end_time)}). That gig ${whenPhrase}. Book this gig anyway?`,
          () => resolve(true),
          () => resolve(false),
          { tone: 'warning', confirmLabel: 'Book Anyway', cancelLabel: 'Never Mind', confirmStyle: 'primary' }
        );
      });
      if (!proceed) return false;
    }

    /* Availability this act has already given another venue that night
     * (2026-11-21). A soft warning with a way out, which is what the
     * owner asked for: *"should be alerted when booking that they already
     * marked available for another gig, then the popup can allow them to
     * unmark them as available."*
     *
     * Placed after the hard blocks and the proximity confirm, and before
     * the blackout warning: there is no point asking an act to tidy its
     * availability for a booking the next check is going to refuse.
     *
     * Why it matters rather than being noise: an availability the act has
     * forgotten about can still be PICKED and finalized by the other
     * venue, which is how a double booking arrives with nobody having done
     * anything wrong. Withdrawing is one call -- `leaveWaitlist` -- and it
     * tells that venue nothing, by design.
     */
    if (data.availability_elsewhere && data.availability_elsewhere.length) {
      const _rows = data.availability_elsewhere;
      const _esc2 = s => String(s == null ? '' : s).replace(/[&<>"']/g, c =>
        ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
      const _when = r => r.start_time
        ? ' (' + formatTime12Hour(r.start_time)
          + (r.end_time ? '–' + formatTime12Hour(r.end_time) : '') + ')'
        : '';
      /* TWO GROUPS, because only one of them is a choice (2026-12-04).
       *
       * The server flags each row with `clashes` -- asked through
       * `availability_release`'s own predicate, so this screen and the
       * automatic release cannot disagree. A clashing night is one the act
       * genuinely cannot play, so "Keep It" was a button whose effect
       * `release_other_venues` undid a second later. The owner, asked
       * whether to drop the button or let the choice win: *"yes first
       * option"*.
       *
       * `clashes !== true` and not `!r.clashes`: an older payload has no
       * such field, and absent must mean "no clash claimed" -- the
       * pre-fix behaviour, where every row is a free choice. The same
       * direction the server fails in.
       */
      const _clash = _rows.filter(r => r.clashes === true);
      const _free  = _rows.filter(r => r.clashes !== true);
      const _li = rs => `<ul style="margin:6px 0 0;padding-left:20px;line-height:1.6;">`
        + rs.map(r => `<li>${_esc2(r.venue_name)}${_esc2(_when(r))}</li>`).join('')
        + `</ul>`;
      const _s = (rs, one, many) => (rs.length > 1 ? many : one);

      let _body = '';
      if (_clash.length) {
        _body +=
          `<p style="margin:0 0 4px;line-height:1.6;">`
          + `${_s(_clash, 'This venue', 'These venues')} ${_s(_clash, 'is', 'are')} `
          + `expecting you might play, and the set you are booking `
          + `overlaps ${_s(_clash, 'it', 'them')}:</p>`
          + _li(_clash)
          + `<p style="margin:8px 0 0;line-height:1.6;color:var(--text-muted);font-size:0.9rem;">`
          + `You cannot be in two places, so ${_s(_clash, 'it', 'they')} will be `
          + `marked <strong>Can’t Play</strong> — not left blank, so `
          + `${_s(_clash, 'that venue', 'those venues')} ${_s(_clash, 'knows', 'know')} `
          + `to pick somebody else.</p>`;
      }
      if (_free.length) {
        _body +=
          `<p style="margin:${_clash.length ? '14px' : '0'} 0 4px;line-height:1.6;">`
          + `${_s(_free, 'This one', 'These')} ${_s(_free, 'does', 'do')} not overlap, `
          + `so you could still play ${_s(_free, 'it', 'them')}:</p>`
          + _li(_free)
          + `<p style="margin:8px 0 0;line-height:1.6;color:var(--text-muted);font-size:0.9rem;">`
          + `Booking this gig does not change that on its own, and `
          + `${_s(_free, 'that venue', 'those venues')} can still put you on the `
          + `night. Keep it if you can play both.</p>`;
      }

      /* The title follows the groups: with nothing keepable this dialog is
         a confirmation, not a question, and calling it "you are free
         elsewhere" would be describing the state it is about to end. */
      const _title = _free.length
        ? 'You Told Another Venue You Are Free'
        : (_clash.length > 1 ? 'These Dates Clash' : 'That Date Clashes');

      /* Declared BEFORE the handlers that close over it. They only CALL it
         at click time, by which point the promise executor below has
         assigned it -- but a `let` read before its declaration has
         executed is a TDZ ReferenceError, and `node --check` cannot see
         the difference. Hoisting the declaration makes the order explicit
         rather than merely lucky. */
      let resolve_;
      const _buttons = [
        { text: 'Never Mind', style: 'ghost',
          onClick: () => resolve_('cancel'), action: () => resolve_('cancel') },
      ];
      /* NO "Keep It" WHEN NOTHING IS KEEPABLE. Offering it for a night the
         act cannot play is a button the automatic release immediately
         undoes -- a control that lies about its own effect, which is the
         shape CLAUDE.md records under "a dead button". */
      if (_free.length) {
        _buttons.push({ text: 'Book & Keep It', style: 'ghost',
          onClick: () => resolve_('keep'), action: () => resolve_('keep') });
      }
      /* "Can't Play" and not "Withdraw": since 2026-12-04 this arm RECORDS
         AN ANSWER rather than deleting one, and the two read completely
         differently to the venue. It is also the label the gig modal's own
         red button and the bulk list's badge already use
         (`gfCantPlayTitle`), so one gesture has one name across all three
         surfaces. */
      _buttons.push({ text: 'Book & Can’t Play', style: 'primary',
        onClick: () => resolve_('withdraw'), action: () => resolve_('withdraw') });

      const _choice = await new Promise(resolve => {
        resolve_ = resolve;
        showStyledModal(_title, _body, _buttons,
                        { tone: 'warning', onClose: () => resolve('cancel') });
      });
      if (_choice === 'cancel') return false;
      /* A CLASHING NIGHT IS ANSWERED EITHER WAY, and the dialog is what
         answers it -- not `release_other_venues` afterwards. Both would
         reach the same state, but leaving it to the sweep means a failure
         there shows as the act still advertised for a set it cannot play,
         with the booking already committed and nothing on screen to say
         so. Here the act is told and the booking is cancelled.

         So the CHOICE is only ever about the nights that do not clash:
         "Keep It" keeps those and still answers the clashing ones. */
      const _toAnswer = _choice === 'keep' ? _clash : _rows;
      if (_toAnswer.length && (_choice === 'withdraw' || _choice === 'keep')) {
        /* Awaited, and a failure CANCELS the booking rather than
         * proceeding: the act asked to not be on two hooks, and booking
         * while the withdrawal silently failed delivers the opposite of
         * what they pressed. */
        /* `POST /unavailable`, NOT `DELETE /waitlist` (2026-12-04).
         *
         * The owner: *"it deletes my prior response so it's blank when we
         * really wanted to say that I'm not available now ... instead of
         * having to go blank, just have it reverse my selection."*
         *
         * Deleting the availability row returns the night to SAID
         * NOTHING, and that state means "this act has not looked at the
         * date" -- so the venue was told something false, with no
         * explanation and no act on its picking list. The three states
         * are available / said nothing / can't play, and the one this
         * gesture means is the third.
         *
         * This door already does both halves and in the right order:
         * `mark_unavailable` withdraws the availability FIRST through
         * `withdraw_availability` -- which notifies the venue when the act
         * had been PICKED, the case where this costs it its line-up -- and
         * only then records the decline. A local DELETE plus a second call
         * would be a fourth copy of a rule that has one home, and would
         * leave the act both declined and available for the moment
         * between, which the venue's board reads as both.
         *
         * Idempotent (`record_decline` is ON CONFLICT DO NOTHING), so the
         * second press of a button that looked dead is harmless.
         */
        for (const r of _toAnswer) {
          try {
            const _r = await fetch(
              `/api/gigs/${r.gig_id}/unavailable?artist_id=${artistId}`,
              { method: 'POST', credentials: 'include' });
            if (!_r.ok) {
              /* The SERVER's sentence. Each refusal names the control
                 that would work instead -- "decline that offer", "cancel
                 your slot from the gig itself" -- and a generic failure
                 would send the act hunting for a button already on
                 screen. */
              let _d = null;
              try { _d = await _r.json(); } catch (_je) { _d = null; }
              throw new Error((_d && _d.detail) || ('HTTP ' + _r.status));
            }
          } catch (_we) {
            /* The booking is CANCELLED on failure, which is deliberate:
               the act asked not to be on two hooks, and booking while the
               answer silently failed to save delivers the opposite of
               what was pressed. */
            showStyledModal('Could Not Save That',
              `<p style="line-height:1.6;">We could not tell `
              + `${_esc2(r.venue_name)} you cannot play that date, so `
              + `nothing has been booked.</p>`
              + `<p style="line-height:1.6;margin-top:10px;color:var(--text-muted);font-size:0.9rem;">`
              + `${_esc2((_we && _we.message) || 'Try again in a moment.')}</p>`,
              [{ text: 'OK', style: 'ghost' }]);
            return false;
          }
        }
        /* RELOAD AND REPAINT. The loader only refreshes the two sets;
           nothing on screen changes until something renders, and this arm
           called no renderer -- so the act pressed "Book & Withdraw",
           the row really went (verified in the journal and the database
           on 2026-12-04), and both the bubble and the bulk list kept the
           answer that had just been taken back. The owner: *"I chose
           withdraw my availability and nothing happened on my
           availability with Aztec. It still shows it as the same."*

           `gfSetUnavailable` in `gig-modal.js` is the shape to copy -- it
           calls the loader AND `renderCalendar`, which is why the other
           two answers have never been reported this way. A write whose
           effect is invisible is indistinguishable from a write that
           failed, and the user presses again: he booked this gig TWICE.

           Guarded and wrapped, because this runs mid-booking: the
           withdrawal has already committed by here, and a repaint that
           throws must not be what stops the booking that the act is
           three dialogs into. The bulk list, if it is open, redraws off
           the same sets through its own refresh hook. */
        if (typeof window.loadArtistAvailability === 'function') {
          await window.loadArtistAvailability();
        }
        try {
          if (typeof renderCalendar === 'function') renderCalendar();
          if (typeof window._abgAvailBulkRefresh === 'function') {
            window._abgAvailBulkRefresh();
          }
        } catch (_pe) {
          console.warn('[book] repaint after withdrawal failed', _pe);
        }
      }
    }

    // Member blackouts — soft warning. Two flavors:
    //   • SELF (the booker themself has a blackout on this date): personalized
    //     copy + a "Cancel Blackout Date(s)" button that deep-links to their
    //     profile's My Availability tab. No "Book Anyway" — they're being
    //     asked to clear their own block first.
    //   • OTHER (one or more bandmates blocked, but not the booker): the
    //     original "perform without them?" Book Anyway flow.
    // If both are true, treat as SELF — the booker can't reasonably book a gig
    // they've personally blacked out without cancelling their own block first.
    if (data.member_blackouts && data.member_blackouts.length) {
      const _escTxt = s => String(s == null ? '' : s).replace(/[&<>"']/g, c =>
        ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
      const selfRows = data.member_blackouts.filter(b => b.is_self);
      // 2026-11-17: a row can be a day somebody MARKED OFF, or one DERIVED
      // from a booking (`locked`). The two need different words and
      // different buttons. The owner, refused a booking: *"i'm getting a
      // member is unavailable popup, go to availability, and it doesn't show
      // John Carta as marked off, so not sure what's up."* He was playing
      // that night with another of his own bands — nothing to clear, and the
      // popup sent him to a page with nothing on it.
      const selfMarked = selfRows.filter(b => !b.locked);
      const selfBooked = selfRows.filter(b => b.locked);
      const isSelf = selfMarked.length > 0;
      const isSelfBooked = !isSelf && selfBooked.length > 0;
      const rowsToShow = isSelf ? selfMarked
                       : (isSelfBooked ? selfBooked : data.member_blackouts);

      const itemsHtml = rowsToShow.map(b => {
        const range = b.blackout_end && b.blackout_end !== b.blackout_start
          ? `${b.blackout_start} – ${b.blackout_end}` : `${b.blackout_start}`;
        // A booking says what it is; `with_artist` is filled in only for the
        // person it is about, so this never tells a band who its own members
        // play with elsewhere.
        // A booking says what it is, with enough detail to judge whether
        // both fit in one day -- the owner: *"i could play venue A at 12-3pm
        // then another venue B on the same day at 7-9pm... just alert me,
        // hey you already have a gig today, are you sure you can play this
        // one too?"* `with_*` is filled in only for the person it is about,
        // so this never tells a band where its own members play.
        const when = b.with_time
          ? ', ' + _escTxt(window.formatTime12Hour
                             ? window.formatTime12Hour(b.with_time)
                             : b.with_time)
          : '';
        const where = b.with_venue ? ' at ' + _escTxt(b.with_venue) : '';
        const what = b.locked
          ? (b.with_artist
              ? `playing with <strong>${_escTxt(b.with_artist)}</strong>${where}${when}`
              : 'already booked that day')
          : _escTxt(range) + (b.reason ? ` — <em>${_escTxt(b.reason)}</em>` : '');
        return `<li style="margin:4px 0;"><strong>${_escTxt(b.name || 'Member')}</strong>: ${what}</li>`;
      }).join('');

      let body, buttons;
      if (isSelfBooked) {
        // Their own booking elsewhere. Nothing to cancel on the availability
        // page, so it is not offered — and this stays SOFT, like every other
        // member row: two of your own bands playing 7pm and 8pm at the same
        // venue is a real night, and the band decides, not the gate.
        // An alert, not a gate. Two gigs in a day is a normal day: a lunch
        // set and an evening one, or two of your own bands back to back at
        // the same venue. Only the person reading this knows whether they
        // fit, so it tells them what they already have and asks.
        body =
          '<p style="margin:0 0 6px;">You already have a gig that day:</p>' +
          `<ul style="margin:0;padding-left:20px;font-size:0.88rem;color:var(--text);">${itemsHtml}</ul>` +
          '<p style="margin-top:10px;font-size:0.82rem;color:var(--text-gray);">' +
          'Are you sure you can play this one too? Nothing is marked off on ' +
          'your availability — this is just the booking you already have.</p>';
        buttons = [
          { text: 'Never Mind',  style: 'ghost',   onClick: null },
          { text: 'Book Anyway', style: 'primary', onClick: 'proceed' },
        ];
      } else if (isSelf) {
        body =
          '<p style="margin:0 0 6px;">You have these dates blocked:</p>' +
          `<ul style="margin:0;padding-left:20px;font-size:0.88rem;color:var(--text);">${itemsHtml}</ul>` +
          '<p style="margin-top:10px;font-size:0.82rem;color:var(--text-gray);">Cancel this blackout date to book this gig.</p>';
        const cancelLabel = selfRows.length > 1 ? 'Cancel Blackout Dates' : 'Cancel Blackout Date';
        buttons = [
          { text: 'Never Mind', style: 'ghost', onClick: () => { /* resolves false below */ } },
          { text: cancelLabel,  style: 'primary', onClick: () => {
              window.location.href = '/app/user-profile.html#availability';
            } },
        ];
      } else {
        body =
          '<p style="margin:0 0 6px;">One or more members have these dates blocked:</p>' +
          `<ul style="margin:0;padding-left:20px;font-size:0.88rem;color:var(--text);">${itemsHtml}</ul>` +
          '<p style="margin-top:10px;font-size:0.82rem;color:var(--text-gray);">Book anyway? (e.g. if performing without them.)</p>';
        buttons = [
          { text: 'Never Mind',  style: 'ghost',   onClick: null  /* resolves false */ },
          { text: 'Book Anyway', style: 'primary', onClick: 'proceed' /* sentinel */ },
        ];
      }

      const proceedMember = await new Promise(resolve => {
        // Wire button handlers — only "Book Anyway" (other-member case)
        // resolves true. Everything else resolves false; the "Cancel
        // Blackout Date(s)" button has already navigated away by then.
        const wired = buttons.map(b => ({
          text: b.text, style: b.style,
          onClick: () => {
            if (b.onClick === 'proceed') { resolve(true); return; }
            if (typeof b.onClick === 'function') { try { b.onClick(); } catch(_){} }
            resolve(false);
          },
        }));
        window.showStyledModal(
          '⚠️ Member Unavailable',
          body,
          wired,
          { tone: 'warning', size: 'md' }
        );
      });
      if (!proceedMember) return false;
    }

    return true;
  } catch (_e) {
    return true; // network glitch — backend will catch a true overlap
  }
}

function showStyledModal(title, content, buttons, opts) {
  const adapted = (buttons || []).map(b => ({
    text:    b.text,
    style:   b.style || 'primary',
    onClick: b.action || b.onClick,
  }));
  return window.showStyledModal(title, content, adapted, opts);
}

// ============================================
// CONTRACT SIGNING MODALS — shown during booking flow
// ============================================

/**
 * Digital Contract Signing Modal (builder / auto_generated)
 */
function showContractSigningModal(gig, preview, artistId) {
  const modal = document.createElement('div');
  // Phase 2 migration: was an inline-styled modal with custom layout for
  // the contract body + signature input + status message. Replaced with
  // showStyledModal — body uses gf-panel for the contract scroll area,
  // input is bare (modal CSS styles it), status message is a div in the
  // body that the button's onClick updates in place during async work.
  const bodyHtml =
    '<p>Read the contract below carefully. Type your full legal name to sign and confirm your booking.</p>' +
    '<div class="gf-panel" style="background:var(--bg);font-size:0.85rem;line-height:1.7;color:#e5e5e5;max-height:50vh;overflow-y:auto;margin-top:12px;">' +
      (preview.rendered_body || '') +
    '</div>' +
    '<label style="font-size:0.85rem;color:var(--cyan);display:block;margin:18px 0 8px;">Sign by typing your full legal name:</label>' +
    '<input type="text" id="contractSignatureName" placeholder="Your Full Legal Name" style="font-style:italic;font-size:1rem;">' +
    '<div id="contractSignStatus" style="font-size:0.82rem;margin-top:10px;text-align:right;min-height:20px;"></div>';

  window.showStyledModal(
    '📋 Contract — Review & Sign to Book',
    bodyHtml,
    [
      { text: 'Cancel', style: 'ghost' },
      {
        text: 'Sign & Book This Gig', style: 'primary',
        onClick: async () => {
          // (Server-side guard duplicates this — see book_with_contract:
          // "Signature name is required for digital contracts" — but the
          // button is also disabled in the DOM until ≥2 chars are typed,
          // so this branch only fires if someone manipulates the DOM.)
          const overlay = document.querySelector('.gfm-modal-overlay');
          if (!overlay) return;
          const sigInput = overlay.querySelector('#contractSignatureName');
          const statusEl = overlay.querySelector('#contractSignStatus');
          const btns = overlay.querySelectorAll('.gfm-modal-footer .btn');
          const signBtn = btns[btns.length - 1];
          const sigName = (sigInput?.value || '').trim();
          const setStatus = (msg, color) => { if (statusEl) { statusEl.textContent = msg; statusEl.style.color = color; } };

          if (!sigName) { setStatus('Please type your full legal name to sign.', '#ef4444'); return false; }
          if (sigName.length < 2) { setStatus('Please enter your full name.', '#ef4444'); return false; }

          signBtn.disabled = true;
          signBtn.textContent = 'Signing & Booking...';
          setStatus('', '');

          try {
            const bookingPayload = { artist_id: artistId, signature_name: sigName };
            if (window._pendingSlotBooking) {
              bookingPayload.slot_id = window._pendingSlotBooking.slotId;
              // The rung the artist picked before signing — the signed
              // contract names this fee, so the booking must use it.
              if (window._pendingSlotBooking.lineup) bookingPayload.lineup = window._pendingSlotBooking.lineup;
              // Hold integration (Jun 2026): thread the hold token
              // through so book-with-contract can clean up the hold
              // waitlist row + advance rotation after the booking lands.
              if (window._pendingSlotBooking.holdToken) {
                bookingPayload.hold_token = window._pendingSlotBooking.holdToken;
              }
            }
            const res = await fetch(`/api/gigs/${gig.id}/book-with-contract${window._blastToken ? "?blast_token=" + window._blastToken : ""}`, {
              method: 'POST', credentials: 'include',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(bookingPayload)
            });
            if (!res.ok) {
              const err = await res.json().catch(() => ({}));
              throw new Error(err.detail || 'Booking failed');
            }
            window.closeAllModals();
            window._pendingContractInfo = null;
            const wasSlotBooking = !!window._pendingSlotBooking;
            window._pendingSlotBooking = null;
            // Also dismiss the underlying Gig Details modal (#modalOverlay)
            // — closeAllModals only tracks gfm-modal-* stack, not the
            // legacy #modalOverlay that the Pending Offer panel lives
            // in. Without this the Gig Details modal stayed open with
            // a stale Book/Decline panel even after success. (Jun 2026)
            try { document.getElementById('modalOverlay')?.classList.add('hidden'); } catch (_) {}
            // Digital contract flow: artist's signature is recorded but
            // the slot moves to `awaiting_venue_contract` — the venue
            // still needs to countersign before the booking is locked
            // in. The prior copy ("Your slot booking is confirmed")
            // overstated finality. (Jun 2026 user report.)
            window.showSuccessModal(
              'Contract Signed — Awaiting Venue',
              wasSlotBooking
                ? "You're done on your side. The venue still needs to countersign — you'll get a confirmation email the moment they do, and the slot locks in."
                : "Your signature is in. The venue still needs to countersign — you'll get a confirmation email the moment they do, and the booking locks in."
            );
            if (typeof window.loadGigs === 'function') await window.loadGigs();
            if (typeof window.loadMyGigs === 'function') await window.loadMyGigs();
            if (window.activityCenter) await window.activityCenter.loadNotifications();
            if (typeof window.renderCalendar === 'function') window.renderCalendar();
            if (typeof window.loadArtistEarningsHistory === 'function') window.loadArtistEarningsHistory();
            // Auto-refresh the Pending Offers banner + the artist's
            // blink-set so a held gig the artist JUST accepted via
            // contract signing disappears from the banner / loses its
            // purple blink overlay immediately, instead of waiting up
            // to 60s for the next poll. (Jun 2026 user report.)
            if (typeof window.loadHoldOffersBanner === 'function') {
              try { await window.loadHoldOffersBanner(); } catch (_) {}
            }
            if (typeof window.loadHoldOfferGigIds === 'function') {
              try { await window.loadHoldOfferGigIds(); } catch (_) {}
            }
          } catch (e) {
            signBtn.disabled = false;
            signBtn.textContent = 'Sign & Book This Gig';
            setStatus(e.message, '#ef4444');
          }
          return false; // we close manually on success
        }
      },
    ],
    { size: 'xl' }
  );

  // Disable the Sign & Book button until the artist types ≥ 2 chars of
  // their name. setTimeout(0) defers until the modal DOM is in place
  // (showStyledModal builds + appends synchronously, but querying right
  // after the call returns races with the layout pass on some browsers).
  setTimeout(() => {
    const overlay = document.querySelector('.gfm-modal-overlay');
    if (!overlay) return;
    const sigInput = overlay.querySelector('#contractSignatureName');
    const footerBtns = overlay.querySelectorAll('.gfm-modal-footer .btn');
    const signBtn = footerBtns[footerBtns.length - 1]; // primary = last btn
    if (!sigInput || !signBtn) return;
    const _setEnabled = (on) => {
      signBtn.disabled = !on;
      signBtn.style.opacity = on ? '' : '0.45';
      signBtn.style.cursor = on ? '' : 'not-allowed';
      signBtn.title = on
        ? 'Click to sign the contract and confirm your booking.'
        : 'Type your full legal name above to enable signing.';
    };
    _setEnabled(false); // start disabled — name field is empty
    sigInput.addEventListener('input', () => {
      _setEnabled(sigInput.value.trim().length >= 2);
    });
    sigInput.focus();
  }, 0);
}

/**
 * Standard PDF Contract Modal - Books gig with 24hr hold
 */
function showPdfContractModal(gig, preview, artistId) {
  // Phase 3 migration: was a 150-line inline modal that morphed between two
  // visual states ("hold the gig" → "download + upload"). Now each state is
  // a separate showStyledModal call with a closeAllModals + reopen in
  // between. Auto-tone picks 'warning' on state 1 (24h deadline language)
  // and 'success' on state 2 ("Gig Held Successfully").
  const pdfUrl = preview.pdf_url || '';
  const contractName = preview.name || 'Contract';

  // Helper: refresh all gig-related views after a successful upload.
  async function _refreshAfterUpload() {
    if (typeof window.loadGigs === 'function') await window.loadGigs();
    if (typeof window.loadMyGigs === 'function') await window.loadMyGigs();
    if (typeof window.renderCalendar === 'function') window.renderCalendar();
    if (window.activityCenter) await window.activityCenter.loadNotifications();
  }

  // ── State 2: gig is held; show download + upload UI ─────────────────────
  function showState2(contractId) {
    const body =
      '<div class="gf-bubble" style="background:rgba(234,179,8,0.1);border:1px solid rgba(234,179,8,0.3);">' +
        '<p style="color:#eab308;margin:0 0 6px 0;font-size:0.9rem;font-weight:600;">✓ Gig Held Successfully</p>' +
        '<p style="color:var(--text-muted);margin:0 0 4px 0;font-size:0.85rem;line-height:1.5;">' +
          'Download, print, sign, and upload the contract PDF to confirm your booking.</p>' +
        '<p style="color:var(--text-muted);margin:0 0 14px 0;font-size:0.8rem;font-style:italic;opacity:0.8;">' +
          '(This gig is held for 24 hours so you can sign and upload completed contract.)</p>' +
        '<div style="display:flex;flex-direction:column;gap:10px;align-items:center;">' +
          `<a href="${pdfUrl}" download class="btn" style="padding:8px 24px;font-size:0.85rem;background:rgba(139,92,246,0.2);border:1px solid rgba(139,92,246,0.4);color:#c4b5fd;border-radius:8px;text-decoration:none;display:inline-block;">⬇ Download Contract PDF</a>` +
          '<label class="btn primary" style="padding:8px 24px;font-size:0.85rem;cursor:pointer;border-radius:8px;">' +
            '⬆ Upload Signed Contract PDF' +
            '<input type="file" accept=".pdf" id="pdfSignedUploadInput" style="display:none;">' +
          '</label>' +
          '<span style="font-size:0.75rem;color:var(--text-muted);opacity:0.7;">PDF files only</span>' +
        '</div>' +
        '<div id="pdfUploadStatus" style="font-size:0.8rem;margin-top:8px;text-align:center;"></div>' +
      '</div>';

    window.showStyledModal(
      '📋 Contract Signature Required',
      body,
      [{ text: 'Close', style: 'ghost' }],
      { tone: 'success', size: 'md' }
    );

    // Trigger download automatically (preserves original behavior)
    if (pdfUrl) {
      const a = document.createElement('a');
      a.href = pdfUrl; a.download = '';
      document.body.appendChild(a); a.click(); a.remove();
    }

    // Wire up the upload input after the modal mounts.
    setTimeout(() => {
      const overlay = document.querySelector('.gfm-modal-overlay');
      if (!overlay) return;
      const uploadInput = overlay.querySelector('#pdfSignedUploadInput');
      const statusEl    = overlay.querySelector('#pdfUploadStatus');
      if (!uploadInput) return;
      uploadInput.onchange = async () => {
        if (!uploadInput.files.length) return;
        statusEl.innerHTML = '<span style="color:var(--text-gray);">Uploading...</span>';
        const fd = new FormData();
        fd.append('file', uploadInput.files[0]);
        try {
          const r = await fetch(`/api/gig-contracts/${contractId}/upload-signed`, {
            method: 'POST', credentials: 'include', body: fd
          });
          if (!r.ok) {
            const e = await r.json().catch(() => ({}));
            const msg = Array.isArray(e.detail) ? (e.detail[0] && e.detail[0].msg) || 'Upload failed' : (e.detail || 'Upload failed');
            throw new Error(msg);
          }
          statusEl.innerHTML = '<span style="color:#22c55e;">✓ Contract uploaded! Booking confirmed. Waiting for the venue to countersign and confirm.</span> <span style="color:var(--text-muted);font-size:0.78rem;display:block;margin-top:6px;">(Closing in 5 seconds, or click Close.)</span>';
          setTimeout(() => { if (window.closeAllModals) window.closeAllModals(); }, 5000);
          await _refreshAfterUpload();
        } catch (e) {
          statusEl.innerHTML = `<span style="color:#ef4444;">✗ ${esc(e.message)}</span>`;
        }
      };
    }, 50);
  }

  // ── State 1: confirm hold (initial entry point) ─────────────────────────
  const state1Body =
    '<div class="gf-bubble" style="background:rgba(234,179,8,0.1);border:1px solid rgba(234,179,8,0.3);">' +
      '<p style="color:#eab308;margin:0;font-size:0.85rem;line-height:1.6;">' +
        '<strong>You have 24 hours</strong> to download, sign, and upload this contract to confirm your booking.</p>' +
    '</div>' +
    `<p style="font-size:0.85rem;color:var(--text-gray);margin:14px 0 0 0;">Contract: <strong style="color:#fff;">${esc(contractName)}</strong></p>` +
    '<div id="pdfBookStatus" style="font-size:0.8rem;margin-top:8px;text-align:right;"></div>';

  window.showStyledModal(
    '📋 Contract Required — PDF Signature',
    state1Body,
    [
      { text: 'Cancel', style: 'ghost' },
      {
        text: 'Hold Gig & Download Contract', style: 'primary',
        onClick: async () => {
          const overlay = document.querySelector('.gfm-modal-overlay');
          const statusEl = overlay && overlay.querySelector('#pdfBookStatus');
          const holdBtn = overlay && overlay.querySelectorAll('.gfm-modal-footer .btn')[1];
          if (holdBtn) { holdBtn.disabled = true; holdBtn.textContent = 'Booking...'; }
          try {
            const pdfPayload = { artist_id: artistId };
            if (window._pendingSlotBooking) {
              pdfPayload.slot_id = window._pendingSlotBooking.slotId;
              // The rung the artist picked before signing — the signed
              // contract names this fee, so the booking must use it.
              if (window._pendingSlotBooking.lineup) pdfPayload.lineup = window._pendingSlotBooking.lineup;
              if (window._pendingSlotBooking.holdToken) pdfPayload.hold_token = window._pendingSlotBooking.holdToken;
            }
            const res = await fetch(`/api/gigs/${gig.id}/book-with-contract${window._blastToken ? "?blast_token=" + window._blastToken : ""}`, {
              method: 'POST', credentials: 'include',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(pdfPayload)
            });
            if (!res.ok) {
              const err = await res.json().catch(() => ({}));
              throw new Error(err.detail || 'Booking failed');
            }
            const data = await res.json();
            window._pendingContractInfo = null;
            await _refreshAfterUpload();
            // Swap to state 2 — close current modal and open the next.
            if (window.closeAllModals) window.closeAllModals();
            // Also dismiss the legacy #modalOverlay (Gig Details modal
            // with the Pending Offer panel). Mirror of the digital-sign
            // close fix above.
            try { document.getElementById('modalOverlay')?.classList.add('hidden'); } catch (_) {}
            showState2(data.contract_id);
          } catch (e) {
            if (holdBtn) { holdBtn.disabled = false; holdBtn.textContent = 'Hold Gig & Download Contract'; }
            if (statusEl) statusEl.innerHTML = `<span style="color:#ef4444;">${esc(e.message)}</span>`;
            return false; // keep modal open so user can see the error
          }
        }
      }
    ],
    { tone: 'warning', size: 'md' }
  );
}

/**
 * Per-Gig PDF Contract Modal - 48hr hold, venue uploads
 */
function showPerGigPdfModal(gig, artistId) {
  // Phase 3 migration: was a self-built modal. Now uses showStyledModal.
  // Cyan info bubble — informational tone, not warning. The default neutral
  // tone is correct here (we're not asking for an immediate action under
  // pressure — venue has 48h to respond).
  const body =
    '<div class="gf-bubble" style="background:rgba(6,182,212,0.08);border:1px solid rgba(6,182,212,0.2);">' +
      '<p style="color:#67e8f9;margin:0;font-size:0.85rem;line-height:1.6;">' +
        'This venue prepares a <strong>unique contract for each gig</strong>. ' +
        'The venue will have <strong>48 hours</strong> to upload your contract. ' +
        "You'll be notified when it's ready.</p>" +
    '</div>' +
    '<p style="font-size:0.8rem;color:var(--text-gray);line-height:1.5;margin:14px 0 0 0;">' +
      'After the venue uploads the contract, you\'ll have <strong>24 hours</strong> ' +
      'to download, sign, and upload it.</p>' +
    '<div id="perGigBookStatus" style="font-size:0.8rem;margin-top:8px;text-align:right;"></div>';

  window.showStyledModal(
    '📋 Contract Required — Venue-Specific',
    body,
    [
      { text: 'Cancel', style: 'ghost' },
      {
        text: 'Request Booking', style: 'primary',
        onClick: async () => {
          const overlay = document.querySelector('.gfm-modal-overlay');
          const statusEl = overlay && overlay.querySelector('#perGigBookStatus');
          const reqBtn = overlay && overlay.querySelectorAll('.gfm-modal-footer .btn')[1];
          if (reqBtn) { reqBtn.disabled = true; reqBtn.textContent = 'Requesting...'; }
          try {
            const pgPayload = { artist_id: artistId };
            if (window._pendingSlotBooking) {
              pgPayload.slot_id = window._pendingSlotBooking.slotId;
              // The rung the artist picked before signing — the signed
              // contract names this fee, so the booking must use it.
              if (window._pendingSlotBooking.lineup) pgPayload.lineup = window._pendingSlotBooking.lineup;
              if (window._pendingSlotBooking.holdToken) pgPayload.hold_token = window._pendingSlotBooking.holdToken;
            }
            const res = await fetch(`/api/gigs/${gig.id}/book-with-contract${window._blastToken ? "?blast_token=" + window._blastToken : ""}`, {
              method: 'POST', credentials: 'include',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(pgPayload)
            });
            if (!res.ok) {
              const err = await res.json().catch(() => ({}));
              throw new Error(err.detail || 'Request failed');
            }
            window._pendingContractInfo = null;
            if (window.closeAllModals) window.closeAllModals();
            // Also dismiss the legacy Gig Details modal (Pending Offer
            // panel) so the artist doesn't see a stale Book/Decline
            // pair after a successful booking request.
            try { document.getElementById('modalOverlay')?.classList.add('hidden'); } catch (_) {}
            if (typeof window.showSuccessModal === 'function') {
              window.showSuccessModal('Booking Requested!', 'The venue has been notified to upload your contract.');
            }
            if (typeof window.loadGigs === 'function') await window.loadGigs();
            if (typeof window.loadMyGigs === 'function') await window.loadMyGigs();
            if (typeof window.renderCalendar === 'function') window.renderCalendar();
          } catch (e) {
            if (reqBtn) { reqBtn.disabled = false; reqBtn.textContent = 'Request Booking'; }
            if (statusEl) statusEl.innerHTML = `<span style="color:#ef4444;">${esc(e.message)}</span>`;
            return false; // keep modal open
          }
        }
      }
    ],
    { size: 'md' }
  );
}

/**
 * Upload signed PDF from gig detail modal
 */
window._uploadSignedPdf = async function(input, contractId) {
  if (!input.files.length) return;
  const statusEl = document.getElementById('uploadSignedStatus');
  if (statusEl) statusEl.innerHTML = '<span style="color:var(--text-gray);">Uploading...</span>';
  const formData = new FormData();
  formData.append('file', input.files[0]);
  try {
    const res = await fetch(`/api/gig-contracts/${contractId}/upload-signed`, {
      method: 'POST', credentials: 'include', body: formData
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Upload failed');
    }
    if (statusEl) statusEl.innerHTML = '<span style="color:#22c55e;">✓ Contract uploaded! Booking confirmed. Waiting for the venue to countersign and confirm.</span> <span style="color:var(--text-muted);font-size:0.78rem;display:block;margin-top:6px;">(Closing in 5 seconds, or click Close.)</span>';
    // Refresh data immediately so it's ready when modal closes.
    if (typeof window.loadGigs === 'function') await window.loadGigs();
    if (typeof window.loadMyGigs === 'function') await window.loadMyGigs();
    if (typeof window.renderCalendar === 'function') window.renderCalendar();
    if (window.activityCenter) await window.activityCenter.loadNotifications();
    // Auto-close the gig modal after 5s. User can also dismiss via the
    // modal's own Close button at any point.
    setTimeout(() => {
      const gm = document.getElementById('gigModal');
      if (gm) gm.classList.add('hidden');
    }, 5000);
  } catch (e) {
    if (statusEl) statusEl.innerHTML = `<span style="color:#ef4444;">✗ ${esc(e.message)}</span>`;
  }
};
// ─── WAITLIST ────────────────────────────────────────────────────────────────

function showWaitlistError(msg, gigId) {
  // Show styled error inside the modal if open, else fallback
  const body = document.getElementById('modalBody');
  if (body) {
    const existing = body.querySelector('#waitlistErrorBanner');
    if (existing) existing.remove();
    const banner = document.createElement('div');
    banner.id = 'waitlistErrorBanner';
    banner.style.cssText = 'background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.4);border-radius:8px;padding:10px 14px;margin-top:10px;display:flex;align-items:center;justify-content:space-between;gap:10px;';
    // Audit fix (May 2026 part 6): escape msg — defense-in-depth even though
    // it comes from FastAPI server-controlled detail strings, the field could
    // include user-controlled fragments (venue/artist names in some errors).
    const _esc_msg = String(msg||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
    banner.innerHTML = `<span style="color:#ef4444;font-size:0.85rem;">⚠️ ${_esc_msg}</span><button onclick="this.parentElement.remove()" style="background:none;border:none;color:#ef4444;cursor:pointer;font-size:1.1rem;padding:0;">×</button>`;
    body.appendChild(banner);
  }
}

window.joinWaitlist = async function(gigId, artistId) {
  try {
    const res = await fetch(`/api/gigs/${gigId}/waitlist/join?artist_id=${artistId}`, {
      method: 'POST', credentials: 'include'
    });
    const data = await res.json();
    if (res.ok && (data.status === 'joined' || data.status === 'already_on_waitlist')) {
      /* The availability set and the calendar FIRST, and awaited, so the
       * modal that re-opens below is drawn over a calendar that already
       * agrees with it. 2026-11-21: this path used to refresh only the
       * cancellation-queue list, which never contains an availability row,
       * so the bubble kept its old colour until a full reload. */
      if (typeof window.loadArtistAvailability === 'function') {
        await window.loadArtistAvailability();
        if (typeof renderCalendar === 'function') renderCalendar();
      }
      /* Re-open the gig modal to reflect updated state (it re-fetches
       * modal-data on open) -- but ONLY if that is where this started.
       * 2026-11-21: the bulk-availability list calls the same mark path,
       * and re-opening the gig modal from there stacks an overlay on top
       * of the list the artist is working through. Asked of the DOM, not
       * passed in, so a third call site cannot forget. */
      const _ovJW = document.getElementById('modalOverlay');
      if (_ovJW && !_ovJW.classList.contains('hidden')
          && typeof window.openGigFromDayModal === 'function') {
        window.openGigFromDayModal(gigId);
      }
      if (typeof window._abgAvailBulkRefresh === 'function') {
        window._abgAvailBulkRefresh();
      }
      if (typeof window._abgRefreshAvailabilityLists === 'function') {
        window._abgRefreshAvailabilityLists();
      }
      if (typeof window.loadArtistWaitlists === 'function') window.loadArtistWaitlists();
      if (window.myVenuesRedesign) { await window.myVenuesRedesign.loadVenues(); window.myVenuesRedesign.render(); }
    } else {
      if (typeof showErrorModal === 'function') showErrorModal(data.detail || 'Could not join waitlist');
      else showWaitlistError(data.detail || 'Could not join waitlist', gigId);
    }
  } catch(e) {
    if (typeof showErrorModal === 'function') showErrorModal('Error joining waitlist');
    else showWaitlistError('Error joining waitlist', gigId);
  }
};

window.leaveWaitlist = async function(gigId, artistId) {
  // Audit fix (May 2026 part 4): migrated to window.apiDeleteSafe so
  // backend `{"detail": "..."}` errors surface in the error modal
  // instead of the generic "Failed to leave waitlist". Same UI shape on
  // success — the error path now shows the actual reason.
  try {
    await window.apiDeleteSafe(`/api/gigs/${gigId}/waitlist?artist_id=${artistId}`);
    const _ov = document.getElementById('modalOverlay');
    if (_ov) _ov.classList.add('hidden');
    if (window._myWaitlistGigIds) window._myWaitlistGigIds.delete(gigId);
    if (typeof renderCalendar === 'function') renderCalendar();
    if (typeof loadGigs === 'function') await loadGigs();
    if (typeof renderCalendar === 'function') renderCalendar();
    if (typeof window.loadArtistWaitlists === 'function') window.loadArtistWaitlists();
  } catch (e) {
    const msg = (e && e.message) || 'Something went wrong. Please try again.';
    if (typeof showStyledModal === 'function') {
      showStyledModal('Error',
        `<p style="color:#ef4444;text-align:center;">${msg}</p>`,
        [{ text: 'OK', style: 'ghost' }]);
    } else { alert(msg); }
  }
};

/* Dates this act has told a venue it can play (Phase 1, `venue_books`).
 *
 * 2026-11-21, the owner: *"after artist clicks this, the gig bubble should
 * change colors for the artist so they know they responded."*
 *
 * Its own loader and its own id set, because `_myWaitlistGigIds` comes from
 * the cancellation queue and an availability row is excluded from that
 * endpoint on purpose -- see `GET /api/artists/{id}/availability`.
 *
 * Failure is silent and leaves the set EMPTY, which loses a colour. The
 * other direction -- guessing that a gig is available-mine -- would tell the
 * artist they had answered a venue they had not. */
window.loadArtistAvailability = async function () {
  const params = new URLSearchParams(window.location.search);
  const artistId = params.get('artist_id');
  if (!artistId) return;
  try {
    const res = await fetch(`/api/artists/${artistId}/availability`,
                            { credentials: 'include' });
    if (!res.ok) return;
    const data = await res.json();
    window._myAvailabilityGigIds = new Set(
      (data.gig_ids || []).map(id => parseInt(id, 10)));
    /* THE THIRD STATE (2026-12-02). Available / said nothing / can't play
       are three facts, and the middle one is the point of the feature:
       before `gig_artist_declines` reached a screen, a venue could not
       tell an act that had not looked at a date from one that had and
       could not play it.
       Same fetch as the availability set so the two cannot disagree about
       the same night, and the same silent-empty failure mode -- losing a
       button state costs a glow, while guessing would tell the act it had
       said no to a night it had not. */
    window._myUnavailableGigIds = new Set(
      (data.unavailable_gig_ids || []).map(id => parseInt(id, 10)));
  } catch (e) {
    /* leave whatever was there; an empty set is the safe default */
  }
};

/* The calendar's wrapper over `gig-modal.js`'s `gfSetUnavailable`, which
 * owns the write. Thin, and it exists only to supply the act from the URL
 * -- the bulk list calls this, the modal's footer calls the owner
 * directly.
 *
 * The write moved OUT of this file on 2026-12-02: the modal footer's
 * decline button was gated on this global, and on a night the act had
 * already answered that button is the footer's ONLY availability control,
 * so a stale or missing copy of this script left a dead end. A control
 * whose existence depends on another file is the cross-file version of a
 * disabled button.
 */
window._abgSetUnavailable = async function (gigId, on) {
  const params = new URLSearchParams(window.location.search);
  const artistId = parseInt(params.get('artist_id'), 10) || 0;
  if (typeof window.gfSetUnavailable !== 'function') {
    return { ok: false, message: 'Page is still loading \u2014 try again.' };
  }
  return window.gfSetUnavailable(gigId, artistId, on);
};

window.loadArtistWaitlists = async function() {
  const params = new URLSearchParams(window.location.search);
  const artistId = params.get('artist_id');
  const container = document.getElementById('artistWaitlistSection');
  if (!artistId || !container) return;

  try {
    const res = await fetch(`/api/artists/${artistId}/waitlist`, { credentials: 'include' });
    if (!res.ok) return;
    const items = await res.json();

    if (!items || items.length === 0) {
      window._myWaitlistGigIds = new Set();
      container.innerHTML = '<p style="color:var(--text-gray);font-size:0.85rem;">You\'re not on any waitlists.</p>';
      return;
    }

    // Store waitlisted gig IDs for bubble color logic
    window._myWaitlistGigIds = new Set(items.map(w => w.gig_id));

    container.innerHTML = items.map(w => {
      const pos = w.position || '?';
      const total = w.total_waiting || 1;
      const dateStr = w.date || '';
      const pay = w.pay ? `$${parseFloat(w.pay).toFixed(0)}` : '';
      const time = w.start_time ? formatTime12Hour(w.start_time) : '';
      return `
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;padding:10px 14px;background:rgba(139,92,246,0.08);border:1px solid rgba(139,92,246,0.2);border-radius:8px;margin-bottom:8px;">
          <div>
            <div style="font-size:0.85rem;font-weight:600;color:var(--text);">${esc(w.venue_name || 'Venue')}</div>
            <div style="font-size:0.75rem;color:var(--text-gray);margin-top:2px;">${dateStr}${time ? ' · ' + time : ''}${pay ? ' · ' + pay : ''}${w.artist_type ? ' · ' + w.artist_type : ''}</div>
          </div>
          <div style="display:flex;align-items:center;gap:10px;">
            <span style="font-size:0.75rem;color:#a78bfa;">${pos} of ${total}</span>
            <button onclick="leaveWaitlist(${w.gig_id}, ${artistId})" style="background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.3);color:#ef4444;padding:4px 10px;border-radius:5px;font-size:0.72rem;cursor:pointer;">Leave</button>
          </div>
        </div>`;
    }).join('');
  } catch(e) { console.error('Waitlist load error:', e); }
};

// ───────────────────────────────────────────────────────────────────
// Hold integration (Jun 2026) — expose the three contract-signing
// modals globally so hold-offers-banner.js can route a Hold-accept
// through the same signing flow as a regular Book click. They all
// read window._pendingSlotBooking for slot context (and now hold_token
// — see the modal bodies above) and POST to /book-with-contract.
// ───────────────────────────────────────────────────────────────────
window.showContractSigningModal = showContractSigningModal;
window.showPdfContractModal     = showPdfContractModal;
window.showPerGigPdfModal       = showPerGigPdfModal;



/* ── Lineup choice at booking (2026-11-15) ──────────────────────────────
   On a gig that prices per lineup, the rung the artist brings decides the
   fee — $200 as a solo, $400 as a full band. The menu is resolved
   server-side as the intersection of what the gig prices and what this
   artist declares, so a solo-only act is never offered the full-band fee.

   Most bookings are untouched: a flat gig returns has_ladder false, and an
   artist with exactly one valid lineup gets ask:false and is auto-resolved
   server-side, so booking stays one click. Only a genuinely flexible act
   on a tiered gig sees this.

   Returns the chosen lineup string, null when nothing needs asking, or
   false when the artist backed out. */
async function askLineupIfNeeded(gigId, slotId, artistId) {
  let info;
  try {
    const qs = new URLSearchParams({ artist_id: artistId });
    if (slotId) qs.set('slot_id', slotId);
    info = await window.apiGetSafe(`/api/gigs/${gigId}/lineup-choices?${qs}`);
  } catch (_) {
    // Never block a booking on this lookup. The server resolves the lineup
    // itself and refuses with LINEUP_REQUIRED if it genuinely needs one, so
    // the worst case is the artist sees that message instead of this modal.
    return null;
  }
  if (!info || !info.ask || !Array.isArray(info.choices) || info.choices.length < 2) {
    return null;
  }

  const money = (c) => '$' + (Number(c || 0) / 100).toFixed(2).replace(/\.00$/, '');

  /* The amber row is the SELECTED one, not the recommended one.
     2026-12-24, the owner: *"it defaults to FullBand and that line is
     highlighted. but, when user switches to Duo, solo, Trio, the
     checkbox changes, but the line doesn't change the highlight ...
     highlight should follow choice."*

     It was baked in at render time off `rec`, so it marked the
     highest-paying lineup and never moved -- and because the
     recommended row is also the one that starts checked, the two
     coincided on the first paint and parted company the moment anybody
     chose anything else. The artist then read the amber as "this is
     what I am agreeing to" while the radio said otherwise, which is the
     one thing this dialog exists to get right: it is the rung the fee
     is locked to.

     Nothing is lost by repurposing the colour. `recommended` is
     `gig_pay.best_for` -- simply the lineup that pays most -- and that
     is already on the row in figures, which is the cue a colour-blind
     reader has anyway. The radio stays the primary cue for selection;
     the fill is the second one. */
  const SEL_EDGE = 'rgba(245,158,11,0.5)';
  const OFF_EDGE = 'rgba(255,255,255,0.14)';
  const SEL_FILL = 'rgba(245,158,11,0.10)';

  const rows = info.choices.map((c) => {
    const rec = c.lineup === info.recommended;
    return (
      '<label class="gf-lineup-opt" style="display:flex;align-items:center;justify-content:space-between;gap:14px;' +
      'padding:11px 13px;border:1px solid ' + (rec ? SEL_EDGE : OFF_EDGE) +
      ';border-radius:9px;margin-bottom:7px;cursor:pointer;' +
      'background:' + (rec ? SEL_FILL : 'transparent') + ';">' +
        '<span style="display:flex;align-items:center;gap:9px;">' +
          '<input type="radio" name="gfLineupPick" value="' +
            String(c.lineup).replace(/"/g, '&quot;') + '"' + (rec ? ' checked' : '') + ' />' +
          '<span style="font-weight:600;">' + String(c.lineup).replace(/</g, '&lt;') + '</span>' +
        '</span>' +
        '<span style="font-variant-numeric:tabular-nums;font-weight:700;">' + money(c.pay_cents) + '</span>' +
      '</label>'
    );
  }).join('');

  /* Repaint every row from its own radio, so exactly one is ever lit --
     driven off `input.checked` rather than off the event's target,
     because the browser clears the previously-checked radio without
     firing anything on it. */
  function _paintLineupRows(root) {
    if (!root) return;
    const labels = root.querySelectorAll('label.gf-lineup-opt');
    for (let i = 0; i < labels.length; i++) {
      const on = !!labels[i].querySelector('input[name="gfLineupPick"]:checked');
      labels[i].style.borderColor = on ? SEL_EDGE : OFF_EDGE;
      labels[i].style.background = on ? SEL_FILL : 'transparent';
    }
  }

  return new Promise((resolve) => {
    // Resolve exactly once. `onClose` fires on EVERY close path — the X, Esc
    // and a backdrop click included — so without it an artist who dismisses
    // the dialog instead of pressing a button leaves this promise pending
    // and the Book button stuck mid-flow forever.
    let done = false;
    const settle = (v) => { if (!done) { done = true; resolve(v); } };
    const overlay = showStyledModal(
      'Which lineup are you bringing?',
      '<p style="margin:0 0 12px;opacity:0.85;">This venue pays by lineup. ' +
      'Pick the lineup you will bring — this is what you are agreeing to.</p>' +
      '<div id="gfLineupPicker">' + rows + '</div>',
      [
        { text: 'Cancel', style: 'ghost', onClick: () => settle(false) },
        {
          text: 'Continue', style: 'primary', onClick: () => {
            const sel = document.querySelector('input[name="gfLineupPick"]:checked');
            settle(sel ? sel.value : (info.recommended || false));
          }
        }
      ],
      { onClose: () => settle(false) }
    );
    /* `showStyledModal` appends synchronously and hands back the
       overlay, so the picker is reachable here -- and scoping to that
       overlay rather than to the document keeps a second dialog's rows
       out of it. */
    try {
      const picker = overlay && overlay.querySelector('#gfLineupPicker');
      if (picker) {
        picker.addEventListener('change', () => _paintLineupRows(picker));
        _paintLineupRows(picker);
      }
    } catch (_) { /* the radio still works; only the fill would be stale */ }
  });
}
window.askLineupIfNeeded = askLineupIfNeeded;
