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
  var A = '124, 107, 255';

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

  function _fmtDate(iso) {
    var p = String(iso || '').slice(0, 10).split('-');
    if (p.length !== 3) return String(iso || '');
    /* Local parts, never `new Date('YYYY-MM-DD')` -- that parses as UTC
       midnight and prints the day before west of Greenwich. */
    var d = new Date(+p[0], +p[1] - 1, +p[2]);
    return d.toLocaleDateString('en-US', {
      weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' });
  }

  function _fmtTime(t) {
    var m = /^(\d{1,2}):(\d{2})/.exec(String(t || ''));
    if (!m) return '';
    var h = +m[1], ap = h >= 12 ? 'PM' : 'AM';
    h = h % 12; if (!h) h = 12;
    return h + ':' + m[2] + ' ' + ap;
  }

  /* What is missing on this night, in words. A COUNT is not enough on a
     part-worked night: "3 slots" says nothing about which of them the
     venue still has to fill, and the whole point of the panel is the
     work that remains. */
  function _whatIsMissing(g) {
    var slots = g.slots || [];
    if (!slots.length) return 'Nobody booked';
    var bare = slots.filter(_slotIsBare).length;
    var live = slots.filter(function (s) {
      return String(s.status || '') !== 'cancelled';
    }).length;
    if (bare >= live) {
      return bare === 1 ? 'Slot open, nobody on it'
                        : 'All ' + bare + ' slots open, nobody on them';
    }
    /* Part-worked: say both halves, because a venue reading "1 open"
       on a two-slot night needs to know the other one is settled rather
       than wondering whether the row is wrong. */
    return bare + ' of ' + live + ' slots still open';
  }

  function _rowHtml(g) {
    var gid = parseInt(g.gig_id || g.id, 10) || 0;
    return '<div class="vog-row" data-gig="' + gid + '"'
      + ' role="button" tabindex="0"'
      + ' style="display:flex;gap:10px;align-items:center;'
      + 'flex-wrap:wrap;padding:5px 2px;cursor:pointer;'
      + 'border-top:1px solid rgba(255,255,255,0.05);">'
      + '<div style="flex:1;min-width:150px;font-size:0.78rem;'
      + 'font-weight:600;color:var(--text,#e2e8f0);">'
      + _esc(_fmtDate(g.date))
      + (g.start_time
          ? '<span style="font-weight:400;color:var(--text-gray,#94a3b8);">'
            + ' · ' + _esc(_fmtTime(g.start_time)) + '</span>'
          : '')
      + (g.title
          ? '<span style="font-weight:400;color:var(--text-gray,#94a3b8);">'
            + ' · ' + _esc(g.title) + '</span>'
          : '')
      + '</div>'
      + '<div style="font-size:0.74rem;font-weight:700;color:#c4b5fd;'
      + 'white-space:nowrap;">' + _esc(_whatIsMissing(g)) + '</div>'
      + '</div>';
  }

  function render(gigs) {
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
