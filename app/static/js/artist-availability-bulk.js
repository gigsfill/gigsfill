/**
 * Artist — bulk availability: one venue's dates, line by line.
 * ============================================================
 * 2026-11-21, the owner: *"Bulk availability, i like that idea, like a
 * simple list showing the dates from a particular venue, line by line,
 * with the I'm Available button, or the button to turn it off again."*
 *
 * The gap it closes: a hand-booking venue publishes a year at once (that
 * is the whole premise of `booking_mode` — see its docstring), and the
 * only way to answer was one gig modal per night. Fifty-two modals.
 *
 * **No new endpoint, and no second copy of the eligibility rule.** The
 * rows come from the calendar's own `allGigs` (`window._abgAllGigs`) and
 * every row's state comes from `window._abgGigClass` — the function that
 * paints the bubbles. A locally re-derived "can this act mark this date"
 * is how the bulk screen and the calendar would start disagreeing about
 * the same night, and the artist would have no way to tell which was
 * lying. Same reason the Un-Available button delegates to
 * `window._gmUnmarkAvailable` rather than calling DELETE itself.
 *
 * Two doors in: the "Mark Available Dates" button on the calendar header
 * (which asks which venue when there is more than one), and the
 * "All dates at this venue" link inside a gig modal, which knows already.
 */
(function () {
  'use strict';

  const STATE = { venueId: null, venueName: '', busy: false };

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  /* Inline-handler arguments go through the SHARED `jsAttr` from
   * security.js, never the HTML escaper.
 *
   * `esc()` turns `'` into `&#39;`, the browser decodes the attribute
   * BEFORE parsing the JS inside it, and the apostrophe comes back as a
   * bare quote that closes the string -- so a venue called "Joe's Bar"
   * gave a SyntaxError and a button that silently did nothing. security.js
   * calls this *"the recurring XSS sink across the codebase"* and has
   * carried the fix since May 2026; three local copies of it were the
   * wrong answer (CLAUDE.md: a local copy of a rule is correct exactly
   * until the real one is tightened). `jsAttr` INCLUDES its own quotes, so
   * it is used as the whole token: `fn(${jsAttr(name)})`, never
   * `fn('${jsAttr(name)}')`.
   */

  // Local calendar date as YYYY-MM-DD. `gigs.date` is venue-local naive
  // text and the artist's browser clock is a far better guess at it than
  // this server's UTC one — CLAUDE.md, the three clocks. Compared as
  // strings, never parsed into a Date for the comparison.
  function todayStr() {
    const d = new Date();
    return d.getFullYear() + '-'
      + String(d.getMonth() + 1).padStart(2, '0') + '-'
      + String(d.getDate()).padStart(2, '0');
  }

  function fmtDate(ymd) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(ymd || ''));
    if (!m) return String(ymd || '');
    const dt = new Date(+m[1], +m[2] - 1, +m[3]);
    if (isNaN(dt.getTime())) return String(ymd);
    const days = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
    const mos = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    return days[dt.getDay()] + ', ' + mos[dt.getMonth()] + ' ' + dt.getDate();
  }

  function fmtTime(t) {
    const m = /^(\d{1,2}):(\d{2})/.exec(String(t || ''));
    if (!m) return '';
    let h = +m[1];
    const ap = h >= 12 ? 'pm' : 'am';
    h = h % 12 || 12;
    return m[2] === '00' ? (h + ap) : (h + ':' + m[2] + ap);
  }

  function fmtPay(g) {
    if (g.pay_summary) return String(g.pay_summary);
    // Pay has three states and `float(x || 0)` collapses two of them:
    // NULL is "to be discussed", 0 is a charity/door night. Neither is
    // "$0.00". See CLAUDE.md.
    if (g.pay == null || g.pay === '') return 'TBD';
    const n = Number(g.pay);
    if (!isFinite(n)) return '';
    return '$' + n.toFixed(n % 1 ? 2 : 0);
  }

  /* Every hand-booked venue this act can see upcoming dates at.
     Built off the calendar's rows, so it inherits every visibility rule
     the server applied to them — drafts, test venues, suspensions. */
  function venuesWithDates() {
    const gigs = (typeof window._abgAllGigs !== 'undefined' && window._abgAllGigs) || [];
    const today = todayStr();
    const byId = {};
    gigs.forEach(g => {
      if (Number(g.venue_books) !== 1) return;
      if (String(g.date || '') < today) return;
      const k = String(g.venue_id);
      if (!byId[k]) {
        byId[k] = { venue_id: g.venue_id, venue_name: g.venue_name || 'Venue',
                    total: 0, marked: 0 };
      }
      byId[k].total += 1;
      if (window._myAvailabilityGigIds
          && window._myAvailabilityGigIds.has(g.id)) byId[k].marked += 1;
    });
    return Object.keys(byId).map(k => byId[k])
      .sort((a, b) => (a.venue_name || '').localeCompare(b.venue_name || ''));
  }

  /* One venue's upcoming dates, soonest first, each with the state the
     calendar would paint it. */
  function rowsForVenue(venueId) {
    const gigs = (typeof window._abgAllGigs !== 'undefined' && window._abgAllGigs) || [];
    const today = todayStr();
    const vid = parseInt(venueId, 10);
    return gigs
      .filter(g => parseInt(g.venue_id, 10) === vid
                && String(g.date || '') >= today)
      .map(g => {
        let cls = 'open';
        try {
          if (typeof window._abgGigClass === 'function') cls = window._abgGigClass(g);
        } catch (_) { cls = 'open'; }
        let why = '';
        if (cls === 'blocked') {
          try {
            if (typeof window._abgGigHoverTitle === 'function') {
              why = window._abgGigHoverTitle(g, cls) || '';
            }
          } catch (_) { why = ''; }
        }
        return { g: g, cls: cls, why: why };
      })
      .sort((a, b) => (String(a.g.date) + (a.g.start_time || ''))
                      .localeCompare(String(b.g.date) + (b.g.start_time || '')));
  }

  function overlay(innerHtml, maxW) {
    let o = document.getElementById('artistAvailBulkOverlay');
    if (o) o.remove();
    o = document.createElement('div');
    o.id = 'artistAvailBulkOverlay';
    o.style.cssText = 'position:fixed;inset:0;z-index:9100;background:rgba(0,0,0,0.72);'
      + 'display:flex;align-items:center;justify-content:center;padding:20px;';
    o.innerHTML = '<div style="background:#1a1f2e;border:1px solid #2a3040;border-radius:14px;'
      + 'width:100%;max-width:' + (maxW || 760) + 'px;max-height:92vh;display:flex;'
      + 'flex-direction:column;box-shadow:0 20px 60px rgba(0,0,0,0.55);">' + innerHtml + '</div>';
    document.body.appendChild(o);
    return o;
  }

  function close() {
    const o = document.getElementById('artistAvailBulkOverlay');
    if (o) o.remove();
  }

  // ── Venue picker ────────────────────────────────────────────────────
  function openPicker() {
    const vs = venuesWithDates();
    if (!vs.length) {
      if (typeof showStyledModal === 'function') {
        showStyledModal('Nothing To Mark Yet',
          '<p style="margin:0;line-height:1.6;">None of the venues on your '
          + 'calendar book their own line-up right now, so there are no dates '
          + 'to mark yourself available for. When one posts its calendar, '
          + 'its open dates show up here.</p>',
          [{ text: 'OK', style: 'ghost' }]);
      }
      return;
    }
    // One venue is the common case and a picker with a single row is a
    // click that asks nothing. Straight in.
    if (vs.length === 1) { openList(vs[0].venue_id, vs[0].venue_name); return; }
    // A template literal rather than concatenation, so the handler and the
    // `jsAttr` that makes its argument safe stay on ONE line -- which is
    // what `tests/js/onclick_venue_name_escaping.js` can actually see.
    const rows = vs.map(v => {
      const tally = v.total + ' date' + (v.total === 1 ? '' : 's')
        + (v.marked
            ? ' · <span style="color:#5eead4;">' + v.marked + ' marked</span>'
            : '');
      return `<button onclick="window._abgAvailBulkOpen(${parseInt(v.venue_id, 10) || 0}, ${jsAttr(v.venue_name)})" style="display:flex;width:100%;align-items:center;justify-content:space-between;gap:12px;padding:12px 14px;margin-bottom:8px;background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.10);border-radius:9px;cursor:pointer;text-align:left;color:#e2e8f0;font-size:0.9rem;font-weight:600;" onmouseover="this.style.borderColor='rgba(94,234,212,0.5)'" onmouseout="this.style.borderColor='rgba(255,255,255,0.10)'">`
        + `<span>${esc(v.venue_name)}</span>`
        + `<span style="font-size:0.75rem;font-weight:500;color:#94a3b8;white-space:nowrap;">${tally}</span>`
        + `</button>`;
    }).join('');
    overlay(
      '<div style="display:flex;align-items:center;justify-content:space-between;'
      + 'padding:16px 22px;border-bottom:1px solid #2a3040;">'
      + '<div style="font-size:1.05rem;font-weight:700;color:#e2e8f0;">'
      + '✋ Mark Available Dates</div>'
      + '<button onclick="window._abgAvailBulkClose()" style="background:transparent;'
      + 'border:none;color:#94a3b8;font-size:1.3rem;cursor:pointer;line-height:1;'
      + 'padding:0 6px;" title="Close">✕</button></div>'
      + '<div style="overflow:auto;padding:16px 20px 20px;">'
      + '<p style="margin:0 0 12px;font-size:0.82rem;color:#94a3b8;line-height:1.5;">'
      + 'These venues choose their own line-ups. Pick one to go through its '
      + 'dates and tell it which nights you can play.</p>'
      + rows + '</div>', 520);
  }

  // ── One venue's list ────────────────────────────────────────────────
  function openList(venueId, venueName) {
    STATE.venueId = parseInt(venueId, 10) || 0;
    STATE.venueName = venueName || '';
    overlay(
      '<div style="display:flex;align-items:center;justify-content:space-between;'
      + 'padding:16px 22px;border-bottom:1px solid #2a3040;gap:10px;flex-wrap:wrap;">'
      + '<div><div style="font-size:1.05rem;font-weight:700;color:#e2e8f0;">'
      + '✋ Dates at ' + esc(STATE.venueName || 'this venue') + '</div>'
      + '<div id="availBulkSub" style="font-size:0.75rem;color:#94a3b8;margin-top:2px;"></div></div>'
      + '<button onclick="window._abgAvailBulkClose()" style="background:transparent;'
      + 'border:none;color:#94a3b8;font-size:1.3rem;cursor:pointer;line-height:1;'
      + 'padding:0 6px;" title="Close">✕</button></div>'
      + '<div id="availBulkBody" style="overflow:auto;padding:14px 18px 18px;flex:1;"></div>');
    renderList();
  }

  function renderList() {
    const body = document.getElementById('availBulkBody');
    if (!body) return;
    const rows = rowsForVenue(STATE.venueId);
    const sub = document.getElementById('availBulkSub');
    const markedN = rows.filter(r => r.cls === 'available-mine').length;
    const openN = rows.filter(r => r.cls === 'open').length;
    if (sub) {
      sub.textContent = rows.length
        ? (markedN + ' marked available · ' + openN + ' still to answer')
        : '';
    }
    if (!rows.length) {
      body.innerHTML = '<div style="text-align:center;color:#94a3b8;padding:36px 20px;'
        + 'font-size:0.88rem;">This venue has no upcoming dates posted.</div>';
      return;
    }
    body.innerHTML =
      '<p style="margin:0 0 12px;font-size:0.8rem;color:#94a3b8;line-height:1.5;">'
      + 'Telling them you are available does not book anything. They pick the '
      + 'line-up for each night, and you will hear from us if they confirm you.'
      + '</p>'
      + rows.map(rowHtml).join('');
  }

  /* A filled night somebody ELSE holds, which a cancellation reopens --
     as opposed to a night that is over, or one this act is already
     waiting on. Listed rather than tested as "not open", because the
     default has to be the conservative one: a new class arriving in this
     module gets the dead chip, not a button that may 409. */
  const FILLED_BUT_ASKABLE = ['booked', 'booked-other', 'pending-contract'];

  /* The one button, in its two states. Both sentences come from
     `gig-modal.js`'s `gfAvailabilityTitle` -- that file owns this gesture
     and its footer button reads the same pair, so the two surfaces cannot
     describe one button differently. No local fallback copy on purpose:
     a second spelling that only appears when a script is missing is the
     drift this is avoiding, and a button with no tooltip still works. */
  function availBtn(gid, full) {
    const t = (typeof window.gfAvailabilityTitle === 'function')
      ? window.gfAvailabilityTitle(full, false) : '';
    return '<button class="_gig-btn _gig-btn-sm _gig-btn-cyan" '
      + (t ? 'title="' + esc(t) + '" ' : '')
      + 'onclick="window._abgAvailBulkMark(' + gid + ')"'
      + '>I\u2019m Available</button>';
  }

  function rowHtml(r) {
    const g = r.g;
    const gid = parseInt(g.id, 10) || 0;
    const marked = (r.cls === 'available-mine');
    const time = fmtTime(g.start_time)
      + (g.end_time ? ' – ' + fmtTime(g.end_time) : '');

    let action, tint = '', note = '';
    if (marked) {
      tint = 'background:rgba(13,148,136,0.09);box-shadow:inset 3px 0 0 #0d9488;';
      action = '<button class="_gig-btn _gig-btn-sm _gig-btn-danger" '
        + 'onclick="window._abgAvailBulkUnmark(' + gid + ')" '
        + 'title="Take back &quot;I can play this date&quot;">Un-Available</button>';
      note = '<span style="color:#5eead4;">✓ You said you can play</span>';
    } else if (r.cls === 'open') {
      action = availBtn(gid, false);
    } else if (r.cls === 'booked-mine' || r.cls === 'pending-contract-mine') {
      action = '<span style="padding:3px 9px;font-size:0.7rem;background:rgba(59,130,246,0.16);'
        + 'border:1px solid rgba(59,130,246,0.4);border-radius:5px;color:#93c5fd;'
        + 'white-space:nowrap;">You’re booked</span>';
    } else if (r.cls === 'blocked') {
      // The calendar's own sentence, so the two screens give one reason.
      action = '<span style="padding:3px 9px;font-size:0.7rem;background:rgba(148,163,184,0.12);'
        + 'border:1px solid rgba(148,163,184,0.25);border-radius:5px;color:#94a3b8;'
        + 'white-space:nowrap;">Not open to you</span>';
      note = r.why ? '<span style="color:#94a3b8;">' + esc(r.why) + '</span>' : '';
    } else {
      // booked-other / pending-contract / started / waitlist-*: the night
      // is taken or gone. Shown rather than dropped, because a venue's
      // year of dates with silent holes in it reads as a loading bug.
      action = '<span style="padding:3px 9px;font-size:0.7rem;background:rgba(148,163,184,0.12);'
        + 'border:1px solid rgba(148,163,184,0.25);border-radius:5px;color:#94a3b8;'
        + 'white-space:nowrap;">Filled</span>';
      /* AND the answer, AFTER the chip (2026-12-02, the owner: *"put this
         after the 'Filled' icon, so user can see this gig is filled, but
         can still mark it as Available for them too"*). At a hand-booking
         venue a filled night still takes availability --
         `join_waitlist`'s own `venue_books` branch: *"availability is the
         point here, so the booked/open distinction does not apply"* -- so
         the chip says what the night IS and the button is what the act
         may do about it. The same change the gig modal's footer got the
         same day, one surface along.

         NOT every state in this arm. `started` is a night underway or
         over -- there is nothing to be available for, and a gig whose
         date has passed is 409'd anyway. `pending-venue-approval` and
         `waitlisted-mine` are this act's OWN pending states, where the
         answer has already been given in another form. The arm that gets
         it is the one the owner is looking at: somebody else holds the
         night, and a cancellation would reopen it. */
      if (FILLED_BUT_ASKABLE.indexOf(r.cls) >= 0) {
        action += availBtn(gid, true);
      }
    }

    return '<div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap;'
      + 'padding:10px 12px;margin-bottom:7px;border:1px solid rgba(255,255,255,0.07);'
      + 'border-radius:9px;' + tint + '">'
      + '<div style="flex:1;min-width:0;">'
      + '<div style="font-size:0.86rem;font-weight:700;color:#e2e8f0;">'
      + esc(fmtDate(g.date)) + (g.title ? ' <span style="font-weight:500;'
        + 'font-style:italic;color:#94a3b8;font-size:0.78rem;">'
        + esc(g.title) + '</span>' : '') + '</div>'
      + '<div style="font-size:0.74rem;color:#94a3b8;margin-top:2px;">'
      + esc(time) + ' · <span style="color:#22c55e;font-weight:600;">'
      + esc(fmtPay(g)) + '</span>'
      + (note ? ' · ' + note : '') + '</div></div>'
      + '<div>' + action + '</div></div>';
  }

  /* Both actions go through the calendar's own handlers, then re-render
     this list off the refreshed id set. `joinWaitlist` is the mark path at
     a `venue_books` venue — the same POST the gig modal makes, which is
     why `source='availability'` is decided on the SERVER from the venue's
     mode rather than by whichever button was pressed. */
  async function mark(gigId) {
    if (STATE.busy) return;
    const g = (window._abgAllGigs || []).find(x => parseInt(x.id, 10) === parseInt(gigId, 10));
    STATE.busy = true;
    try {
      if (typeof window._gmMarkAvailable === 'function') {
        await window._gmMarkAvailable(gigId, _artistId(), (g && g.date) || '');
      }
    } finally { STATE.busy = false; }
    // `_gmMarkAvailable` may stop on the conflict dialog and resolve before
    // the artist answers it, so the refresh is deferred rather than awaited.
    setTimeout(renderList, 400);
    setTimeout(renderList, 1400);
  }

  async function unmark(gigId) {
    if (STATE.busy) return;
    STATE.busy = true;
    try {
      if (typeof window._gmUnmarkAvailable === 'function') {
        await window._gmUnmarkAvailable(gigId, _artistId(), '', STATE.venueName);
      }
    } finally { STATE.busy = false; }
    setTimeout(renderList, 400);
    setTimeout(renderList, 1400);
  }

  function _artistId() {
    return parseInt(new URLSearchParams(window.location.search)
      .get('artist_id'), 10) || 0;
  }

  /* Reveal the header button only when there is something behind it.
     Called from `renderCalendar`, so it re-decides on every paint: the
     gigs arrive after the button is in the DOM, and a venue switching
     its booking mode should bring the button with it on the next load.
     Hidden-by-default and revealed is the safe direction -- a JS error
     here leaves a button that does nothing out of sight, rather than
     offering every artist on the platform an empty modal. */
  window._abgSyncAvailBulkBtn = function () {
    const btn = document.getElementById('artistMarkAvailBtn');
    if (!btn) return;
    let n = 0;
    try { n = venuesWithDates().length; } catch (_) { n = 0; }
    btn.style.display = n ? '' : 'none';
  };

  window.openArtistAvailabilityBulk = openPicker;
  window._abgAvailBulkOpen = openList;
  window._abgAvailBulkClose = close;
  window._abgAvailBulkMark = mark;
  window._abgAvailBulkUnmark = unmark;
  /* Called after a withdrawal that started elsewhere, same contract as
     `_abgRefreshAvailabilityLists` in the booked-gigs modal. */
  window._abgAvailBulkRefresh = function () {
    if (document.getElementById('availBulkBody')) renderList();
  };
})();
