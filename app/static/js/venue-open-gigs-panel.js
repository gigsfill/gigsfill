/* venue-open-gigs-panel.js — "Open Gigs": the published nights with
 * nobody on them and nothing in flight.
 *
 * 2026-12-04, the owner: *"add another button at the top of calendar, to
 * the right of Unpublished Gigs, name it "Open Gigs", have it look the
 * same as the others and when clicked, it should display all gigs on the
 * calendar that are open but no artist picked yet. Easy way for the User
 * to see if any of the gigs have fallen through the cracks and they need
 * to assign artists to."*
 *
 * ── WHY IT IS THE FOURTH BUTTON AND NOT A FILTER ────────────────────
 * The other three summaries each answer "what is waiting, and on whom":
 * Draft/Unpublished is waiting on the venue to publish, Ready To
 * Finalize on the venue to send, Pending Offers on an artist to answer.
 * This one is the state BEFORE all three -- a live date that nothing has
 * happened to -- and it was the one state with no summary at all. On a
 * year-long calendar that is the night that gets forgotten, which is
 * exactly what he described.
 *
 * ── THE FOUR BUTTONS PARTITION, DELIBERATELY ────────────────────────
 * A night with a pick is under Ready To Finalize; a night with an offer
 * out is under Pending Offers; a draft is under Draft/Unpublished. So
 * `_needsAnArtist` excludes all three rather than counting a night
 * twice: a number that appears under two buttons makes the row read as
 * four overlapping views instead of four states, and the venue cannot
 * tell what to do about it. The price is that this count drops as soon
 * as a night is picked, which is the correct behavior -- it is no longer
 * falling through the cracks.
 *
 * ── NO SECOND FETCH, AND NO SECOND PREDICATE ────────────────────────
 * `venue.create-gigs.js` hands us the calendar's own `venueGigsCache`,
 * the same array Publish All sends and the bubbles are drawn from. A
 * self-fetching panel would be a second opinion about what is on this
 * calendar, and the two would disagree the moment either one's filter
 * moved. `render(gigs)` is the whole interface.
 *
 * ── THE CLOCK ───────────────────────────────────────────────────────
 * `gigs.date` is venue-local naive text and this script runs in the
 * venue's own browser, so "today" comes from `gfToday()` -- the LOCAL
 * date parts, never `toISOString().slice(0,10)`, which is UTC and from
 * about 4pm Pacific answers TOMORROW. That is the browser half of
 * CLAUDE.md's three-clocks rule, and it matters here in the direction
 * that hides work: tonight's unassigned gig would drop off this list
 * during the hours the venue is most likely to be looking at it.
 */
(function () {
  'use strict';

  var PANEL_ID = 'venueOpenGigsPanel';
  /* The platform purple. Amber is Draft/Unpublished, green is Ready To
     Finalize and cyan is Pending Offers, so this is the one accent left
     that no other panel uses -- and the panels keeping their own accents
     is what tells a venue which of four lists it has scrolled to, since
     all four BUTTONS are the same green. The owner is colour-blind, so
     the heading says the word "Open" and the rows say what is missing;
     the hue is the second cue, not the message. */
  /* THE SHARED PANEL ACCENT (2026-12-05). This blue started here -- the
     owner: *"I prefer the soothing blue color pallette we have for 'Open
     Gigs' section button...make them all have them save pleasant color
     pallette"* -- and it now lives in `gfLineupRow.PANEL_ACCENT` so the
     other three panels can read the same value. Read rather than typed
     even here, because the one place a value is pasted twice is where it
     drifts; the literal below is the stale-script fallback arm. */
  function _accent() {
    try {
      if (window.gfLineupRow && window.gfLineupRow.PANEL_ACCENT) {
        return window.gfLineupRow.PANEL_ACCENT;
      }
    } catch (e) { /* fall through */ }
    return '124, 107, 255';
  }
  /* THE TWO ANSWERS, in the values the rest of the app already uses for
     them: `#4ade80` is the picked/available green on the Gig Line-Up
     board and in the Ready To Finalize panel, `#f87171` is the red
     `_offersBlock` prints a decline in. Copied rather than picked again
     -- the owner is colour-blind, so the WORDS "Available" and "Can't
     Play" carry the meaning and the hue only has to agree with every
     other surface saying the same thing. `DIM` is for a zero: it is the
     answer "nobody yet", which is not good news to be shown in green. */
  var GREEN = '#4ade80';
  var RED = '#f87171';
  var DIM = 'var(--text-gray,#94a3b8)';

  function _esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;',
               "'": '&#39;' }[c];
    });
  }

  /* Local date parts. `gfToday` is `timezone-utils.js`'s, guarded the way
     every other call site guards it -- and the fallback is built from
     LOCAL parts too rather than `toISOString`, because a stale copy of
     that file is exactly how a `typeof` guard ends up silently restoring
     the UTC bug it was added to fix. */
  function _today() {
    if (typeof window.gfToday === 'function') return window.gfToday();
    var d = new Date();
    return d.getFullYear() + '-'
      + String(d.getMonth() + 1).padStart(2, '0') + '-'
      + String(d.getDate()).padStart(2, '0');
  }

  function _num(v) { return Number(v) || 0; }

  /* Has this slot got nobody on it and nothing in flight?
   *
   * `status === 'open'` is NOT enough on its own: a slot with an offer
   * out is still `open` -- accepting is what books it -- and a slot the
   * venue has picked for is `open` too. Both are the 2026-11-24
   * `source='hold'` blindness, and reading either as free is what would
   * put a night on this list that is already being worked. */
  function _slotIsBare(s) {
    s = s || {};
    if (String(s.status || '') !== 'open') return false;
    if (s.artist_id) return false;
    if (s.picked_artist_id || s.picked_artist_name) return false;
    if (s.offered_artist_id || s.offered_artist_name) return false;
    return true;
  }

  /* A published, upcoming night with at least one bare slot. */
  function _needsAnArtist(g) {
    g = g || {};
    if (_num(g.is_draft) === 1) return false;        // the other button
    var st = String(g.status || '');
    if (st === 'cancelled') return false;
    if (String(g.date || '') < _today()) return false;
    var slots = g.slots || [];
    if (slots.length) return slots.some(_slotIsBare);
    /* LEGACY SINGLE-SLOT, with no `gig_slots` rows at all: the act lives
       on `gigs.artist_id`. Without this arm every such night reads as
       "nothing bare" and the oldest gigs on a calendar -- the likeliest
       to have been forgotten -- would be the ones this panel never
       mentions. `offers_out_count` is the gig-level answer to "is
       anything in flight", since there is no slot row to carry it. */
    return st === 'open' && !g.artist_id && !_num(g.offers_out_count);
  }

  function openNights(gigs) {
    return (gigs || []).filter(_needsAnArtist).slice().sort(function (x, y) {
      return String(x.date || '').localeCompare(String(y.date || ''));
    });
  }

  /* "Fri, Dec 4", through `gfLineupRow.fmtDay` -- the ONE date speller
     for all four summary panels since 2026-12-05 (the owner: *"make the
     dates on all buttons look like 'Fri, Dec 4'"*). There were four
     copies and they disagreed on the year and on the locale, which also
     made the shared date COLUMN a different width in two of the panels.
     The local fallback keeps the same shape and the same local-parts
     rule, because a stale `gf-lineup-row.js` must cost the format, not
     the date. */
  function _fmtDate(ymd) {
    try {
      if (window.gfLineupRow
          && typeof window.gfLineupRow.fmtDay === 'function') {
        return window.gfLineupRow.fmtDay(ymd);
      }
    } catch (e) { /* fall through */ }
    var p = String(ymd == null ? '' : ymd).slice(0, 10).split('-');
    if (p.length !== 3) return String(ymd == null ? '' : ymd);
    var d = new Date(+p[0], +p[1] - 1, +p[2]);
    if (isNaN(d.getTime())) return String(ymd);
    return d.toLocaleDateString('en-US', {
      weekday: 'short', month: 'short', day: 'numeric',
    });
  }

  /* `gfLineupRow.timeSpan` is the ONE speller for "when does this night
     run" and all four panels now print it (2026-12-05). This file had
     its own `_fmtTime` and printed the gig's bare `start_time`, so a
     two-set evening read as one set starting at 7. Guarded the way every
     other cross-file call here is guarded, with the gig's own start as
     the degraded answer -- a missing time is a cosmetic loss, while
     throwing here would take the whole panel down and the panel is the
     list of nights nobody is working on. */
  function _span(g) {
    try {
      if (window.gfLineupRow
          && typeof window.gfLineupRow.timeSpan === 'function') {
        return window.gfLineupRow.timeSpan(g);
      }
    } catch (e) { /* fall through */ }
    var m = /^(\d{1,2}):(\d{2})/.exec(String((g || {}).start_time || ''));
    if (!m) return '';
    var h = +m[1], ap = h >= 12 ? 'PM' : 'AM';
    h = h % 12; if (!h) h = 12;
    return h + ':' + m[2] + ' ' + ap;
  }

  /* What is missing on this night, in words -- ONE shape for every case.
   *
   * 2026-12-05, the owner: *"'All 2 slots open, nobody on them' ...
   * Change this to be like the others '0 of 2 Slots Still Open',
   * capitalize the other like this too."*
   *
   * Two sentences for one fact was the problem: a part-worked night read
   * "1 of 2 slots still open" and a wholly open one read "All 2 slots
   * open, nobody on them", so a column of these rows had two grammars in
   * it and the numbers did not line up to be compared. One shape, Title
   * Case like every other label on these panels.
   *
   * NOTE THE NUMBER HE WROTE AND THE ONE THIS PRINTS. His example is "0
   * of 2" for a night with both slots open; this prints "2 of 2",
   * because the first number has always been the count STILL OPEN -- it
   * is 1 in the "1 of 2" row he asked this to match. Printing 0 beside
   * two empty slots would make the panel's own rows contradict each
   * other. If he meant the count FILLED, both numbers invert together
   * and that is the only change.
   *
   * A count is still not enough on its own, which is why the row also
   * carries the availability pair: "1 of 2 Slots Still Open" says what
   * remains and nothing about whether anybody has offered to play it. */
  function _whatIsMissing(g) {
    var slots = g.slots || [];
    if (!slots.length) return 'Nobody Booked';
    var bare = slots.filter(_slotIsBare).length;
    var live = slots.filter(function (s) {
      return String(s.status || '') !== 'cancelled';
    }).length;
    return bare + ' of ' + live + (live === 1 ? ' Slot' : ' Slots')
      + ' Still Open';
  }

  /* HAS ANYBODY ANSWERED THIS NIGHT -- the two counts, green and red.
   *
   * 2026-12-05, the owner: *"if venue cultivates calendar like Aztec,
   * add the availability results in here too, in the middle of this
   * line, use Green For '4 Available', Red for '3 Can't Play'. If other
   * type of venue, don't have availability obviously."*
   *
   * THE MODE RIDES ON THE PAYLOAD. `list_venue_gigs` stamps
   * `venue_books` on every gig it returns, which is the pattern CLAUDE.md
   * records for the Pending Offers banner's own buttons -- a branch
   * written off the page's body dataset would take whichever arm the
   * dataset happened to hold when this panel first drew. At an
   * `artist_books` venue there is nothing to show and not merely nothing
   * to say: `declare_availability` is the venue_books gesture, so those
   * nights have no availability rows at all and a "0 Available" chip
   * there would be a count of a thing that cannot happen.
   *
   * BOTH ZEROS ARE PRINTED (2026-12-05, the owner: *"0 Available, then
   * add a little more space, and show '0 Can't Play'"*). The first draft
   * dropped a zero refusal count on the grounds that it is the default
   * state of every published night; his reading is the better one here,
   * because this is a COLUMN of rows and a cell that disappears makes
   * the next one slide left, so two rows no longer line up and the
   * numbers cannot be compared at a glance -- which is the whole point
   * of the panel. CLAUDE.md's rule is that hiding a zero is right for a
   * filter and wrong for a question; both of these are questions.
   *
   * A ZERO IS NOT PAINTED AS NEWS, though: the hue only arrives with a
   * count, so "0 Available" is grey and "4 Available" is green. The
   * owner is colour-blind, so the number and the word carry it either
   * way and the colour is the second cue.
   */
  function _availChips(g) {
    if (!_num(g.venue_books)) return '';
    var yes = _num(g.available_count);
    var no = _num(g.said_no_count);
    return '<span style="font-size:0.7rem;font-weight:700;'
      + 'white-space:nowrap;color:' + (yes ? GREEN : DIM) + ';">'
      + yes + ' Available</span>'
      + '<span style="font-size:0.7rem;font-weight:700;'
      + 'white-space:nowrap;color:' + (no ? RED : DIM) + ';">'
      + no + ' Can\u2019t Play</span>';
  }

  function _rowHtml(g) {
    var gid = parseInt(g.gig_id || g.id, 10) || 0;
    /* THE SHARED GRID (2026-12-05, the owner: *"use Ready To Finalize as
       your guide ... do these fixes on all the buttons"*). The three
       tracks and both widths live in `venue-banners.css`, read by all
       four panels, so the date and time columns cannot drift apart
       between them -- the reason that file exists at all. The row's own
       chrome (the bottom rule, the accent) stays this panel's. */
    return '<div class="vog-row vb-grid vb-grid-3" data-gig="' + gid + '"'
      + ' role="button" tabindex="0"'
      + ' title="Open this gig"'
      + ' style="padding:5px 2px;cursor:pointer;'
      + 'border-top:1px solid rgba(255,255,255,0.05);">'
      + '<span class="vb-date">' + _esc(_fmtDate(g.date)) + '</span>'
      + '<span class="vb-time">' + _esc(_span(g)) + '</span>'
      /* Availability first, then what is still open, then the title --
         the order the venue reads in, and the title last for the reason
         it is last in the two banners: it is the longest and least
         predictable column, so nothing has to line up after it.
         `vb-rest-open` gives each of them a TRACK (see
         `--vb-col-avail` / `--vb-col-open`); `vb-rest-noavail` is the
         variant without the availability pair, which exists only at a
         hand-booking venue. The two class names are the only thing
         this file says about the widths -- they live in the
         stylesheet, with the date and time widths the other panels
         read, so a column cannot move in one panel and not another. */
      + '<span class="vb-rest vb-rest-open'
      + (_num(g.venue_books) ? '' : ' vb-rest-noavail') + '">'
      + _availChips(g)
      + '<span style="font-size:0.74rem;font-weight:700;color:#c4b5fd;'
      + 'white-space:nowrap;">' + _esc(_whatIsMissing(g)) + '</span>'
      + (g.title
          ? '<span class="vb-title">' + _esc(g.title) + '</span>'
          /* An empty 4th cell, so a row with no title still has its
             three columns where the rows around it have theirs. */
          : '<span class="vb-title"></span>')
      + '</span>'
      + '</div>';
  }

  function render(gigs) {
    var A = _accent();
    var panel = document.getElementById(PANEL_ID);
    if (!panel) return;                      // stale cached page
    var nights = openNights(gigs);
    var n = nights.length;
    /* Written on EVERY render, zero included, or a count left over from
       a busy calendar keeps the button lit over an empty panel. */
    panel.setAttribute('data-gf-count', String(n));
    if (!n) {
      panel.innerHTML = '';
      panel.hidden = true;
      return;
    }
    panel.hidden = false;
    /* The Draft/Unpublished panel's structure, value for value, with the
       accent changed -- the shape the owner asked every one of these to
       share: dashed tinted card, a big number and words, one explanatory
       line, a dashed rule, then a scrolling list of rows that each open
       their gig. No action button: there is no one gesture that fills a
       night, which is why the rows go to the gig instead. */
    panel.innerHTML =
      '<div class="vog-card" style="margin:0 0 12px;border-radius:10px;'
      + 'background:rgba(' + A + ',0.07);'
      + 'border:1px dashed rgba(' + A + ',0.55);padding:10px 12px;">'
      + '<div style="font-size:0.85rem;font-weight:700;line-height:1.5;'
      + 'color:var(--text,#e2e8f0);">'
      + '<span style="color:#a78bfa;font-size:1.02rem;font-weight:800;'
      + 'margin-right:4px;">' + n + '</span> '
      + (n === 1 ? 'Open Date' : 'Open Dates')
      + ' — Nobody Booked And Nothing Sent'
      + '</div>'
      + '<div style="font-size:0.76rem;color:var(--text-gray,#94a3b8);'
      + 'margin-top:3px;line-height:1.5;">'
      + (n === 1 ? 'This date is ' : 'These dates are ')
      + 'published and <strong style="color:#c4b5fd;">open</strong>, with '
      + (n === 1 ? 'nobody on it' : 'nobody on them')
      + ' — no artist booked, nobody picked and no offer out. '
      + '<span style="color:#86efac;">Click a date to open the gig</span> '
      + 'and pick or book someone.</div>'
      + '<div style="margin-top:8px;max-height:220px;overflow-y:auto;'
      + 'border-top:1px dashed rgba(' + A + ',0.3);padding-top:4px;">'
      + nights.map(_rowHtml).join('')
      + '</div>'
      + '</div>';
  }

  /* Delegated on the document, because the rows are rebuilt on every
     calendar render and a listener per row would be lost on the first
     rebuild. `openGigById` is the same door the draft strip's rows, the
     act rows and the Pending Offers banner use, so a night opens one way
     from every surface on this page. */
  document.addEventListener('click', function (e) {
    var row = e.target && e.target.closest
      ? e.target.closest('.vog-row') : null;
    if (!row || !row.dataset.gig) return;
    e.preventDefault();
    if (typeof window.openGigById === 'function') {
      window.openGigById(parseInt(row.dataset.gig, 10));
    }
  });
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    var row = e.target && e.target.closest
      ? e.target.closest('.vog-row') : null;
    if (!row || !row.dataset.gig) return;
    e.preventDefault();
    if (typeof window.openGigById === 'function') {
      window.openGigById(parseInt(row.dataset.gig, 10));
    }
  });

  window.GfVenueOpenGigs = {
    render: render,
    // For the jsdom suite, which drives the real predicate rather than a
    // copy of it.
    openNights: openNights,
    _needsAnArtist: _needsAnArtist,
    _whatIsMissing: _whatIsMissing,
  };
})();
