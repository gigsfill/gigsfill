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

  /* Can this act actually answer this night?

     `can_declare_availability` comes from `GET /gigs`, resolved per venue
     by the same `booking_mode.roster_block_reason` that
     `block_if_not_roster` raises -- so this list and the door cannot
     disagree (2026-12-03).

     It exists because `roster_only_sql` came off that feed the same day.
     Until then a hand-booking venue's dates reached only its approved
     roster, so every row here was a row the door would accept and no
     check was needed. Now a nearby non-roster act gets those rows, and
     this screen draws an "I'm Available" button PER DATE -- fifty dead
     buttons on one screen, each one a 403.

     Absent means YES, deliberately and in two cases that both need it:
     an older payload (served before the field existed, when the act
     could not have seen these rows at all), and a venue-side or
     anonymous feed that never resolves it. The gate itself falls open on
     a lookup failure for the same reason -- an act that cannot answer a
     calendar is the expensive failure, a button that 409s is not. */
  function canAnswer(g) {
    return !g || g.can_declare_availability === undefined
           || g.can_declare_availability === null
           || Number(g.can_declare_availability) === 1;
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
      /* A venue whose list this act is not on has nothing for it to mark,
         so it does not belong in the picker -- the button that opens the
         picker is gated on this count, and "Mark Available Dates" leading
         to a screen with no usable control is the dead end the count
         exists to prevent.

         Unless the act ALREADY holds availability there: an approval
         revoked after the answer leaves a live row on the venue's picking
         list, withdrawal has no roster gate, and this list is the only
         place with a way out of it. */
      if (!canAnswer(g) && !(window._myAvailabilityGigIds
                             && window._myAvailabilityGigIds.has(g.id))) return;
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
  /* ALL VENUES, ORDERED BY DATE (2026-12-04).
   *
   * The owner: *"What happens when there are multiple venues that have
   * availability that they are trying to get from these artists? Are
   * they all mixed together based on date which would make the most
   * sense to me but then the header of the top of the pop-up would not
   * make sense since this listing Aztec theater."*
   *
   * Mixed, and he spotted the consequence before asking: the header
   * named one venue because the list WAS one venue -- a picker chose it
   * first. The act's question is "what am I free for", which is a
   * calendar question, so the list is now every hand-booking venue's
   * dates in date order with the venue on each row, and the venue picker
   * became a filter rather than a gate.
   *
   * The real reason it matters is the clash: two venues wanting the same
   * Friday is exactly what the act has to SEE, because saying yes to
   * both is correct and only one of them can end in a booking. Marked
   * per date below.
   *
   * `venueId` falsy means every venue; a real id still filters, which is
   * what the gig modal's "Show All Dates" passes and what the filter
   * chips set.
   */
  /* Venue ids this act may answer for, whatever the distance.
   *
   * 2026-12-04. The mixed list reads the artist's CALENDAR feed, and
   * that feed is distance-filtered to their Mile Radius since the same
   * week. So a hand-booking venue 150 miles away that has APPROVED this
   * act and is collecting availability would not appear here -- while
   * the gig modal would happily let them answer it, because
   * `within_radius_sql` exempts an approved preferred roster from the
   * radius on purpose.
   *
   * The act could answer the date from the calendar and not find it in
   * the list built to collect answers. Invisible before, because the
   * picker was per-venue and you picked the venue you already knew
   * about. `pickerVenues()` had already merged the approved roster in
   * for exactly this reason; the mixed view needs the same merge, which
   * is what this is. Same rule the server applies, in one place both
   * readers use. */
  function _answerableVenueIds() {
    const out = {};
    try {
      (handBookingVenuesApproved() || []).forEach(function (r) {
        if (r && r.venue_id) out[String(parseInt(r.venue_id, 10))] = 1;
      });
    } catch (e) { /* the roster feed is a courtesy; the gigs still list */ }
    return out;
  }

  function rowsForVenue(venueId) {
    const gigs = (typeof window._abgAllGigs !== 'undefined' && window._abgAllGigs) || [];
    const today = todayStr();
    const vid = parseInt(venueId, 10) || 0;
    const approved = vid ? null : _answerableVenueIds();
    return gigs
      .filter(g => (vid
                      ? parseInt(g.venue_id, 10) === vid
                      : Number(g.venue_books) === 1
                        && (canAnswer(g)
                            || !!approved[String(parseInt(g.venue_id, 10))]))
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
  /* `venuesWithDates()` plus every approved hand-booking venue that has
     posted nothing, so the picker matches the button that opened it
     (2026-12-02). A button that is always shown and a picker that
     sometimes says "nothing to mark" is the same inconsistency one step
     later; the per-venue list already has an honest empty state
     ("This venue has no upcoming dates posted"), so the right answer is
     to let the act reach it. */
  function pickerVenues() {
    const out = venuesWithDates();
    const seen = {};
    out.forEach(function (v) { seen[String(v.venue_id)] = 1; });
    handBookingVenuesApproved().forEach(function (r) {
      const k = String(r.venue_id);
      if (seen[k]) return;
      seen[k] = 1;
      out.push({ venue_id: r.venue_id, venue_name: r.venue_name || 'Venue',
                 total: 0, marked: 0 });
    });
    return out.sort(function (a, b) {
      return String(a.venue_name || '').localeCompare(String(b.venue_name || ''));
    });
  }

  function openPicker() {
    const vs = pickerVenues();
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
      /* "no dates posted yet" rather than "0 dates", which reads as a
         count that failed to load. A venue reaches this row by having
         approved the act, not by having a calendar. */
      const tally = v.total
        ? (v.total + ' date' + (v.total === 1 ? '' : 's')
           + (v.marked
               ? ' · <span style="color:#5eead4;">' + v.marked + ' marked</span>'
               : ''))
        : 'no dates posted yet';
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
      /* Named only when the list IS one venue. The owner's point
         exactly: "Dates at Aztec Theater" over a mixed list is a header
         that contradicts its own contents. */
      + (STATE.venueId
          ? '\u270B Dates at ' + esc(STATE.venueName || 'this venue')
          : '\u270B Mark Your Available Dates')
      + '</div>'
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
    const noN = rows.filter(r => isUnavailable(r.g.id)
                                 && r.cls !== 'available-mine').length;
    /* "Still to answer" has to mean it. It counted every open night,
       including the ones the act had already said no to -- the same
       conflation of silence and a no that the buttons exist to end,
       printed as a number (2026-12-02). */
    const openN = rows.filter(r => isUntaken(r.cls)
                                   && !isUnavailable(r.g.id)).length;
    if (sub) {
      sub.style.color = '';
      sub.textContent = rows.length
        ? (markedN + ' available'
           + (noN ? ' · ' + noN + ' not available' : '')
           + ' · ' + openN + ' still to answer')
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
      + _venueChips(rows)
      + (function () {
          const cl = _clashDates(rows);
          return rows.map((r) => rowHtml(r, cl)).join('');
        })();
  }

  /* One chip per venue with dates in range, plus All.
   *
   * The per-venue view survives as a FILTER rather than the gate it used
   * to be -- a venue that posted fifty dates is still worth reading on
   * its own, and that is the view this feature was built in. Drawn only
   * when there is more than one venue to choose between: two chips where
   * one says "All" and the other names the only venue is a control with
   * no choice in it.
   *
   * Reads the unfiltered set, never `rows` -- `rows` is already narrowed
   * by the current chip, so deriving the chips from it would make every
   * other venue disappear the moment one was picked, with no way back.
   */
  function _venueChips() {
    /* `pickerVenues()`, not `venuesWithDates()`: it already merges the
       approved hand-booking venues that the distance-filtered calendar
       feed leaves out, which is the same set `rowsForVenue` now shows.
       Chips derived from the narrower list would offer no way to reach a
       venue whose dates are in the list. */
    const all = pickerVenues();
    if (all.length < 2) return '';
    const chip = (id, label, on) =>
      '<button type="button" onclick="window._abgAvailBulkFilter(' + id + ')" '
      + 'style="font-size:0.72rem;padding:4px 10px;border-radius:999px;'
      + 'cursor:pointer;white-space:nowrap;'
      + (on ? 'background:#0d9488;border:1px solid #0d9488;color:#000000;'
            + 'font-weight:700;'
            : 'background:transparent;border:1px solid rgba(255,255,255,0.18);'
            + 'color:#94a3b8;font-weight:600;') + '">'
      + esc(label) + '</button>';
    return '<div style="display:flex;gap:6px;flex-wrap:wrap;margin:0 0 10px;">'
      + chip(0, 'All venues', !STATE.venueId)
      + all.map(v => chip(v.venue_id, v.venue_name,
                          STATE.venueId === v.venue_id)).join('')
      + '</div>';
  }

  /* Dates this act is being asked about by MORE THAN ONE venue.
   *
   * The whole reason for mixing the list. Said in WORDS on the row, not
   * by a colour: the owner is colour-blind, and this is the one piece of
   * information the old per-venue list could not show at all. */
  function _clashDates(rows) {
    const byDay = {};
    (rows || []).forEach((r) => {
      const d = String((r.g && r.g.date) || '').slice(0, 10);
      if (!d) return;
      (byDay[d] = byDay[d] || new Set()).add(String(r.g.venue_id));
    });
    const out = {};
    Object.keys(byDay).forEach((d) => {
      if (byDay[d].size > 1) out[d] = byDay[d].size;
    });
    return out;
  }

  /* A filled night somebody ELSE holds, which a cancellation reopens --
     as opposed to a night that is over, or one this act is already
     waiting on. Listed rather than tested as "not open", because the
     default has to be the conservative one: a new class arriving in this
     module gets the dead chip, not a button that may 409. */
  const FILLED_BUT_ASKABLE = ['booked', 'booked-other', 'pending-contract'];

  /* THE THREE-STATE CONTROL (2026-12-02).
   *
   * The owner: *"artists don't have a way to say 'I'm Not Available', so
   * nobody knows if the artist hasn't seen this date yet so hasn't
   * responded or they have but can't play... So, maybe we have 'I'm
   * Available' and 'Un-Available' buttons, both are unclicked by default.
   * When clicked, they glow bright so artist can easily see that's what
   * they've chosen."*
   *
   * Three states, and the MIDDLE one is the feature: "has not answered"
   * and "answered no" were indistinguishable before, which is why a venue
   * kept asking acts that had already said no.
   *
   * ONLY THE ANSWER NOT GIVEN IS SHOWN (2026-12-02). The owner, having
   * counted five buttons across the gig modal's footer: *"if new gig,
   * artist hasn't responded have 'I'm Available' and 'Can't Play'
   * buttons. If artist clicks 'I'm Available', just show the 'Can't Play'
   * button... If they click 'Can't Play', only show the 'I'm Available'
   * button."* So the blank slate offers both and every answered state
   * offers one -- the way to change your mind, never a third control. The
   * state you are IN is carried by the row's note and tint, in words,
   * which is what a colour-blind reader needs anyway.
   *
   * `isUnavailable` is a separate set from `isAvailable`, not its
   * inverse: the server keeps them mutually exclusive (a decline
   * withdraws any availability row first) and the UI reads both rather
   * than deriving one, so a half-applied write shows as neither lit
   * instead of as the opposite answer.
   *
   * GLOW, not just colour: the owner is colour-blind, so the lit state
   * carries a ring and a check as well as a fill, and the unlit pair are
   * plain outlines of equal weight -- neither is the default.
   *
   * "CAN'T PLAY", not "Un-Available", which is what the owner's sketch
   * called it. That phrase is already taken, by an explicit decision of
   * his own: the gig modal's footer button reads "Mark as Un-Available"
   * and means WITHDRAW MY YES -- *"change button label to Mark as
   * Un-Available"*, 2026-11-21, pinned by
   * `tests/test_gig_modal_buttons.py`. Withdrawing a yes and saying you
   * cannot play are different acts -- the first returns to silence, the
   * second is an answer the venue reads and every sender skips -- so they
   * cannot share a name. This is the wording the reminder email's own
   * decline link already uses: *"Can't play this one"*.
   */
  function stateBtns(gid, opts) {
    const o = opts || {};
    const yes = !!o.isAvailable;
    const no = !!o.isUnavailable;
    const availTitle = (typeof window.gfAvailabilityTitle === 'function')
      ? window.gfAvailabilityTitle(!!o.full, false) : '';
    /* SOLID, and no longer borrowed from `TONES` -- which they were for a
       day, on the reasoning that a button and the badge it becomes should
       be one continuous colour. The owner found the real problem with
       that: *"the notification on the left 'You Said You Can't Play'
       looks exactly like the 'Can't Play', so user will think they are
       all buttons to push."* A badge that matches its button IS a button
       to the eye. Filled means pressable; hollow means "this is true". */
    const YES_ON = 'background:' + GREEN + ';border:1px solid ' + GREEN
      + ';color:' + ON_GREEN + ';font-weight:700;';
    const NO_ON = 'background:' + RED + ';border:1px solid ' + RED
      + ';color:' + ON_RED + ';font-weight:700;';
    const BASE = 'font-size:0.7rem;padding:4px 10px;border-radius:6px;'
      + 'cursor:pointer;white-space:nowrap;line-height:1.3;';
    /* Declaring availability CLEARS a prior decline, server side and
       unconditionally (`join_waitlist` -> `clear_decline`), which is what
       keeps the two answers exclusive in this direction -- otherwise an
       act that changed its mind would hold both. */
    const yesClick = 'window._abgAvailBulkMark(' + gid + ')';
    const noClick = 'window._abgAvailBulkNo(' + gid + ',1)';
    const yesTitle = availTitle;
    /* From `gig-modal.js`'s `gfCantPlayTitle`, which the modal's own
       footer button reads too -- this control exists on both surfaces and
       a second spelling is how they come to describe one button
       differently. No local fallback copy: a wording that surfaces only
       when a script is missing is the drift being avoided, and a button
       with no tooltip still works. */
    const noTitle = (typeof window.gfCantPlayTitle === 'function')
      ? window.gfCantPlayTitle() : '';
    /* The answer NOT given. Both when neither has been. */
    const showYes = !yes;
    const showNo = !no;
    return '<div style="display:flex;gap:6px;flex-wrap:wrap;">'
      + (showYes
          ? '<button type="button" style="' + BASE + YES_ON + '" '
            + (yesTitle ? 'title="' + esc(yesTitle) + '" ' : '')
            + 'onclick="' + yesClick + '">I\u2019m Available</button>'
          : '')
      + (showNo
          ? '<button type="button" style="' + BASE + NO_ON + '" '
            + (noTitle ? 'title="' + esc(noTitle) + '" ' : '')
            + 'onclick="' + noClick + '">Can\u2019t Play</button>'
          : '')
      + '</div>';
  }

  function isUnavailable(gid) {
    return !!(window._myUnavailableGigIds
              && window._myUnavailableGigIds.has(parseInt(gid, 10)));
  }

  /* HAS THIS ACT SAID YES -- asked of the SET, not of the row's class.
     `r.cls === 'available-mine'` was the test, and it stopped being
     equivalent the moment a booked night came to outrank the act's own
     answer (`getGigClass`'s `_nightTakenByOthers`, the same day): on a
     filled row the class is `booked-other`, so the act's own yes became
     invisible to this file and the row dropped the badge it had pressed
     for. `isUnavailable` always read its set directly, which is why the
     decline half of the same row was unaffected -- the asymmetry is what
     hid it. */
  function isAvailable(gid) {
    return !!(window._myAvailabilityGigIds
              && window._myAvailabilityGigIds.has(parseInt(gid, 10)));
  }

  /* Who is on this night, for a row the act does not hold. Reads the
     slots `/gigs` already returns rather than `gigs.artist_id`, which is
     NULL on every slot-booked gig -- and never `artist_name` at gig
     level, which is the same NULL one step along. Returns '' rather than
     a placeholder: a row saying "Booked -- Artist" is worse than one
     saying "Filled". */
  function _bookedName(g) {
    const taken = ['booked', 'pending_contract', 'awaiting_venue_contract',
                   'pending_venue_approval'];
    const names = ((g && g.slots) || [])
      .filter(function (s) { return taken.indexOf(String(s.status || '')) >= 0; })
      .map(function (s) { return String(s.artist_name || '').trim(); })
      .filter(Boolean);
    if (!names.length) return '';
    return names.length === 1 ? names[0] : names.join(', ');
  }

  /* A STATUS, drawn as a HOLLOW pill -- and the hollowness is the whole
     point (2026-12-03, the owner: *"here's the problem...the notification
     on the left 'You Said You Can't Play' looks exactly like the 'Can't
     Play', so user will think they are all buttons to push. not good. so,
     let's make the notifications on the Left, hollow, not filled in like
     button. Just make the Red and Green hollow buttons look like the
     bubbles on My Venues for 'Preferred' for green, and the same but Red
     for the others."*).

     This REVERSES the day before, when these were given the buttons' own
     geometry *"so a row reads as one control strip"*. That was the wrong
     goal: a filled badge beside a filled button is two buttons, and the
     one that does nothing is the one the eye lands on first. FILLED means
     pressable; HOLLOW means "this is what is true".

     The geometry is `my-venues-redesign.js`'s `statusBadge` -- 4px
     radius, 0.8rem, weight 500 against the buttons' 6px, 0.7rem, 700 --
     so the difference is shape and weight as well as fill, which is what
     a colour-blind reader has to go on.

     The word is always spelled out, never carried by the colour alone,
     which is the owner's own constraint. The tick is the second cue on
     the two answers the act gave itself. */
  const BADGE = 'display:inline-block;font-size:0.8rem;padding:4px 8px;'
    + 'border-radius:4px;white-space:nowrap;line-height:1.3;'
    + 'font-weight:500;';
  /* 2026-12-03, the owner: *"Make the button 'You Said You Are
     Available' and the actual button 'I'm Available' bright green like
     other pages, so it's obvious. then, Make 'You Said You Can't Play'
     and 'Can't Play', more red."*

     `#10b981` IS "like other pages": it is `.gig.open`'s green on all
     three calendars and the "✓ CONNECTED" pill on this one, so the
     numbers are copied rather than picked. `#ef4444` is the matching red,
     `.gig.booked`'s own.

     SOLID for an answer, TINTED for a fact about the night. That is the
     one distinction the two reds carry: `no` is what the act pressed and
     `booked` is who holds the date, and a venue's booking must not shout
     as loudly as the act's own decision. Kept as a pair of opposites
     deliberately -- on an unanswered row both buttons show, and they are
     two equal answers rather than a primary and a secondary. */
  const GREEN = '#10b981';
  const RED = '#ef4444';
  /* BLACK ON THE GREEN, WHITE ON THE RED, which is not an inconsistency
     -- it is the calendar's own pair, copied (2026-12-03, the owner:
     *"i like the green bubbles, but we need the text to be black, same as
     on the calendar."*).
     `.calendar .gig.open` sets `color: #000000` and `.calendar .gig.booked`
     sets no colour at all, leaving the light default, for the reason
     `test_booked_is_red_on_both_calendars.py` already records: black on a
     dark red is unreadable and light text on this green is washed out.
     The fill decides the text, so the two go together or neither does. */
  const ON_GREEN = '#000000';
  const ON_RED = '#ffffff';
  /* THE BADGES' tints, from `my-venues-redesign.js`'s own `statusBadge`
     pair -- "Preferred" and "Denied" -- so the hollow pills on this page
     and that one are one look. Its green is `#22c55e`, which is NOT the
     buttons' `#10b981`: a consequence of the owner naming that bubble as
     the model, and a second reason the two cannot be confused. */
  const BADGE_GREEN = '#22c55e';
  const BADGE_RED = '#ef4444';
  const TONES = {
    yes:     'background:rgba(34,197,94,0.2);border:1px solid rgba(34,197,94,0.5);color:' + BADGE_GREEN + ';',
    no:      'background:rgba(239,68,68,0.2);border:1px solid rgba(239,68,68,0.5);color:' + BADGE_RED + ';',
    booked:  'background:rgba(239,68,68,0.14);border:1px solid rgba(239,68,68,0.45);color:#fca5a5;',
    mine:    'background:rgba(59,130,246,0.18);border:1px solid rgba(59,130,246,0.5);color:#bfdbfe;',
    quiet:   'background:rgba(148,163,184,0.12);border:1px solid rgba(148,163,184,0.30);color:#cbd5e1;',
  };
  function badge(text, tone) {
    return '<span style="' + BADGE + (TONES[tone] || TONES.quiet) + '">'
      + esc(text) + '</span>';
  }

  /* AN UNTAKEN NIGHT, whatever the act has said about it.
   *
   * 2026-12-04: `getGigClass` gained `unavailable-mine` that morning, and
   * every arm here asked `r.cls === 'open' || r.cls === 'blast-open'`.
   * So a night the act had declined stopped matching its own arm and fell
   * through to the catch-all -- the one for *"the night is taken or
   * gone"* -- which tinted the row red and badged it **"Filled"** about a
   * night nobody had booked. The owner, the same afternoon: *"a December
   * 5 gig from Aztec when I clicked the modal that shows all available
   * dates to Mark shows December 5 gig as filled and then also shows that
   * I marked it as unavailable."* Both badges were on the row, and one of
   * them was a lie.
   *
   * `unavailable-mine` belongs here BY CONSTRUCTION: `getGigClass`
   * returns it only when `!_nightTakenByOthers(gig)` and only when this
   * act is not on the night itself, so it is an open date the act has
   * answered -- exactly what `open` was before the class existed.
   *
   * This is CLAUDE.md's *"ask the SETS, not the class"* in its other
   * direction. `marked = r.cls === 'available-mine'` stopped meaning "the
   * act said yes" the moment a booking came to outrank the act's answer;
   * here a new class for the answer itself stopped a predicate meaning
   * "this night is open". A list of class names is a predicate that has
   * to be revisited every time the paint gains a state, so the list lives
   * once, named for the QUESTION it answers. */
  const UNTAKEN = ['open', 'blast-open', 'unavailable-mine'];
  const isUntaken = (cls) => UNTAKEN.indexOf(cls) >= 0;

  function rowHtml(r, clashes) {
    const g = r.g;
    const gid = parseInt(g.id, 10) || 0;
    const marked = (r.cls === 'available-mine');
    const time = fmtTime(g.start_time)
      + (g.end_time ? ' – ' + fmtTime(g.end_time) : '');

    const said = isUnavailable(gid);
    /* `badges` is what the night IS and what the act has SAID; `action`
       is only ever real buttons. They were mixed before -- the filled row
       carried a dead "Booked" chip in the action slot directly above its
       "I'm Available" button, which is what the owner was looking at:
       *"you have Booked button above 'I'm Available' button. let's lose
       that, since you put Booked - Test artist New after Price."* */
    const badges = [];
    let action = '';
    let tint = '';
    let why = '';

    if (marked) {
      tint = 'background:rgba(13,148,136,0.09);box-shadow:inset 3px 0 0 #0d9488;';
      action = stateBtns(gid, { isAvailable: true, full: false });
      badges.push(badge('\u2713 You Said You Are Available', 'yes'));
    } else if (said && isUntaken(r.cls)) {
      /* They answered NO. Its own tint and its own badge, because this is
         the state the whole feature exists to make visible: an act
         scanning this list has to see at a glance which nights it has
         dealt with, in either direction, and which it has not looked at. */
      tint = 'background:rgba(239,68,68,0.07);box-shadow:inset 3px 0 0 #ef4444;';
      action = stateBtns(gid, { isUnavailable: true, full: false });
      badges.push(badge("\u2713 You Said You Can't Play", 'no'));
    } else if (isUntaken(r.cls) && !canAnswer(g)) {
      /* Open, and not this act's to answer: the venue picks from its own
         list. A badge rather than a disabled button, because the thing to
         do about it is not on this screen -- it is "ask them to add you",
         which the gig modal's own footer offers. Hollow, like every other
         badge here: filled means pressable. */
      badges.push(badge('Not On Their List', 'quiet'));
      why = '<span style="color:#94a3b8;">'
            + esc('This venue picks its line-up from its own artists. Ask '
                  + 'them to add you as a preferred artist.') + '</span>';
    } else if (isUntaken(r.cls)) {
      /* Nothing said, so no badge: the blank slate IS the state, and a
         badge reading "no answer yet" would be a label on every untouched
         night in a year of them. */
      action = stateBtns(gid, { full: false });
    } else if (r.cls === 'booked-mine' || r.cls === 'pending-contract-mine') {
      badges.push(badge('You\u2019re Booked', 'mine'));
    } else if (r.cls === 'blocked') {
      // The calendar's own sentence, so the two screens give one reason.
      badges.push(badge('Not Open To You', 'quiet'));
      why = r.why ? '<span style="color:#94a3b8;">' + esc(r.why) + '</span>' : '';
    } else {
      // booked-other / pending-contract / started / waitlist-*: the night
      // is taken or gone. Shown rather than dropped, because a venue's
      // year of dates with silent holes in it reads as a loading bug.
      /* NAMED (2026-12-02, the owner: *"the popup list should still show
         this gig as red, 'Booked - Test Artist New'"*). It said "Filled"
         and the row looked like every other -- so a night the act had
         marked itself available for gave no hint that somebody else
         already had it, which is the same fact the calendar bubble was
         hiding by painting itself teal.

         The name comes off the gig's own slots, which `/gigs` already
         returns; absent (a legacy single-slot gig whose act is on
         `gigs.artist_id` with no slot rows) it stays the bare word rather
         than inventing one. ONE badge, not a chip beside it: the chip in
         the action slot was the duplicate the owner asked to lose. */
      const who = _bookedName(g);
      const alsoYes = isAvailable(gid);
      tint = 'background:rgba(239,68,68,0.08);box-shadow:inset 3px 0 0 #ef4444;';
      badges.push(badge(who ? 'Booked \u2014 ' + who : 'Filled', 'booked'));
      /* AND the act's own answer, if it gave one -- a filled night still
         takes availability at a hand-booking venue, so both facts are
         true at once and the row has to carry both. `isAvailable`, not
         `marked`: on this row the class is the BOOKING, so the act's own
         yes is only in the set. */
      if (alsoYes) badges.push(badge('\u2713 You Said You Are Available', 'yes'));
      else if (said) badges.push(badge("\u2713 You Said You Can't Play", 'no'));
      /* The buttons (2026-12-02: *"so user can see this gig is filled,
         but can still mark it as Available for them too"*).
         `join_waitlist`'s own `venue_books` branch: *"availability is the
         point here, so the booked/open distinction does not apply"*.

         NOT every state in this arm. `started` is a night underway or
         over -- there is nothing to be available for, and a gig whose
         date has passed is 409'd anyway. `pending-venue-approval` and
         `waitlisted-mine` are this act's OWN pending states, where the
         answer has already been given in another form. The arm that gets
         it is the one the owner is looking at: somebody else holds the
         night, and a cancellation would reopen it. */
      if (FILLED_BUT_ASKABLE.indexOf(r.cls) >= 0) {
        action = stateBtns(gid, { isAvailable: alsoYes, isUnavailable: said,
                                  full: true });
      }
    }

    const statusRow = badges.length
      ? '<div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:6px;">'
        + badges.join('') + '</div>'
      : '';

    return '<div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap;'
      + 'padding:10px 12px;margin-bottom:7px;border:1px solid rgba(255,255,255,0.07);'
      + 'border-radius:9px;' + tint + '">'
      + '<div style="flex:1;min-width:0;">'
      + '<div style="font-size:0.86rem;font-weight:700;color:#e2e8f0;">'
      + esc(fmtDate(g.date)) + (g.title ? ' <span style="font-weight:500;'
        + 'font-style:italic;color:#94a3b8;font-size:0.78rem;">'
        + esc(g.title) + '</span>' : '') + '</div>'
      /* THE VENUE, whenever the list is not already one venue's. Without
         it a mixed list is a column of dates with no way to tell whose
         they are -- which is the only thing the per-venue header used to
         supply. */
      + (!STATE.venueId
          ? '<div style="font-size:0.78rem;font-weight:600;color:#e2e8f0;'
            + 'margin-top:1px;">' + esc(g.venue_name || 'Venue') + '</div>'
          : '')
      + '<div style="font-size:0.74rem;color:#94a3b8;margin-top:2px;">'
      + esc(time) + ' · <span style="color:#22c55e;font-weight:600;">'
      + esc(fmtPay(g)) + '</span>'
      + (why ? ' · ' + why : '') + '</div>'
      /* TWO VENUES WANT THIS NIGHT. Said in words, because the owner is
         colour-blind and because this is the fact the per-venue list
         could not show at all. Saying yes to both is CORRECT -- it is
         how a venue gets a choice -- so this states the position rather
         than warning against it, and names what happens when one of them
         books: `availability_release` drops the others. */
      + ((clashes && clashes[String(g.date || '').slice(0, 10)] && !STATE.venueId)
          ? '<div style="font-size:0.72rem;color:#fbbf24;margin-top:3px;'
            + 'font-weight:600;">\u26A0 '
            + clashes[String(g.date || '').slice(0, 10)]
            + ' venues want this night. You can tell them all you are '
            + 'free \u2014 whoever books you first gets it, and we take '
            + 'you off the others.</div>'
          : '')
      + statusRow + '</div>'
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

  /* "I can't play this one", and the way back out of it.
     Through `window._abgSetUnavailable`, the calendar's own door -- the
     same decision as `mark`/`unmark` delegating to `_gmMarkAvailable` /
     `_gmUnmarkAvailable` rather than calling the API here. A second copy
     of the write path is how this screen and the gig modal would come to
     disagree about what a press does. */
  async function setNo(gigId, on) {
    if (STATE.busy) return;
    STATE.busy = true;
    let res = null;
    try {
      if (typeof window._abgSetUnavailable === 'function') {
        res = await window._abgSetUnavailable(gigId, !!Number(on));
      }
    } finally { STATE.busy = false; }
    renderList();
    /* The SERVER's own refusal, shown in place. Each one names the
       control that would work instead -- "cancel your slot from the gig
       itself", "decline that offer" -- so a generic failure message would
       send the act hunting for a button already on screen. */
    if (res && !res.ok && res.message) {
      const sub2 = document.getElementById('availBulkSub');
      if (sub2) {
        sub2.textContent = res.message;
        sub2.style.color = '#fca5a5';
      }
    }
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

  /* Every hand-booking venue that has APPROVED this act, whether or not
     it has posted a date yet.

     2026-12-02, the owner: *"if artist is a preferred artist of any venue
     that curates their own dates, this button should always be shown."*
     The old rule needed an upcoming gig in the loaded set, which made the
     button's presence depend on a fetch -- and on an init-order bug that
     left `_abgAllGigs` undefined for the first paint (see
     artist.book-gigs.js, where these exports are now published before the
     first `await`). A venue that approved this act and has posted nothing
     yet is still a venue the act should be able to open and read "no
     dates posted" about.

     `approved` only: a pending or denied row grants nothing, and
     `declare_availability` would refuse. */
  function handBookingVenuesApproved() {
    const pv = (typeof window._abgPreferredVenues !== 'undefined'
                && window._abgPreferredVenues) || [];
    return pv.filter(function (r) {
      return r && String(r.status || '') === 'approved'
             && Number(r.venue_books) === 1;
    });
  }

  /* Reveal the header button only when there is something behind it.
     Called from `renderCalendar`, so it re-decides on every paint: the
     feeds arrive after the button is in the DOM, and a venue switching
     its booking mode should bring the button with it on the next load.
     Hidden-by-default and revealed is the safe direction -- a JS error
     here leaves a button that does nothing out of sight, rather than
     offering every artist on the platform an empty modal.

     EITHER source will do. The preferred list is the owner's rule and the
     race-free one; the gig list is kept as the second arm because an act
     can hold availability at a venue whose preferred status was later
     revoked -- those dates stay visible on purpose, *"someone who
     answered before losing preferred status must not watch the date
     disappear"*, which was `roster_only_sql`'s engagement carve-out
     until that rule came off the feed on 2026-12-03 and every nearby
     hand-booking venue became visible anyway -- and that act still needs
     the way back in to withdraw. */
  window._abgSyncAvailBulkBtn = function () {
    const btn = document.getElementById('artistMarkAvailBtn');
    if (!btn) return;
    let n = 0;
    try { n = handBookingVenuesApproved().length; } catch (_) { n = 0; }
    if (!n) { try { n = venuesWithDates().length; } catch (_) { n = 0; } }
    btn.style.display = n ? '' : 'none';
  };

  /* A chip re-renders the same overlay rather than reopening it: the
     overlay carries the header, and reopening would reset the scroll
     position the act was reading from. */
  window._abgAvailBulkFilter = function (venueId) {
    const vid = parseInt(venueId, 10) || 0;
    STATE.venueId = vid;
    if (vid) {
      const hit = pickerVenues().filter(v => v.venue_id === vid)[0];
      STATE.venueName = (hit && hit.venue_name) || '';
    } else {
      STATE.venueName = '';
    }
    /* The HEADER changes with the filter (named venue vs "Mark Your
       Available Dates"), and it lives outside `#availBulkBody`, so a
       body-only re-render would leave it contradicting the list -- the
       exact fault the owner reported about the old header. */
    openList(STATE.venueId, STATE.venueName);
  };

  /* The header button opens the MIXED list, not the picker (2026-12-04).
     The picker was a gate: pick a venue before you can answer anything.
     The chips inside the list do the same job without standing between
     the act and the dates. `openPicker` stays exported below -- nothing
     calls it now, and it is the way back if the mixed list turns out to
     be the wrong default. */
  window.openArtistAvailabilityBulk = function () {
    const vs = pickerVenues();
    if (!vs.length) return openPicker();   // its empty state is the right one
    openList(0, '');
  };
  window._abgAvailBulkPicker = openPicker;
  window._abgAvailBulkOpen = openList;
  window._abgAvailBulkClose = close;
  window._abgAvailBulkMark = mark;
  window._abgAvailBulkUnmark = unmark;
  window._abgAvailBulkNo = setNo;
  /* Called after a withdrawal that started elsewhere, same contract as
     `_abgRefreshAvailabilityLists` in the booked-gigs modal. */
  window._abgAvailBulkRefresh = function () {
    if (document.getElementById('availBulkBody')) renderList();
  };
})();
