/* venue-picked-banner.js — "picked, but nobody has been told" banner on
 * venue-create-gigs.
 *
 * 2026-12-01, the owner: *"at the top of the calendar, we have a section
 * that shows the gigs that are Pending Offers, meaning venue sent these to
 * artists and are waiting for them to respond. Let's add another section
 * above this one, same format, that shows all the gigs that have artists
 * selected but the offer hasn't gone out. make the entire section
 * clickable and if clicked take user to the Line-up tab page so they can
 * finalize these gigs."*
 *
 * ABOVE the pending-hold banner, and the order is the substance: the two
 * sections are the two halves of one question. This one is waiting on
 * the VENUE and on nothing else; the one below is waiting on an ARTIST.
 * A venue can only act on the first, so it reads first.
 *
 * ── THE FEED IS THE ONE FINALIZE READS ──────────────────────────────
 * `GET /api/venues/{id}/lineup/picks` is `venue_lineup.picks_for_venue`,
 * which `finalize` re-reads when it sends. That is deliberate and not
 * merely convenient: a banner with its own predicate would eventually
 * count nights Finalize would not send, and the failure that feature
 * cannot have (its route docstring says so) is a venue pressing Finalize
 * and finding out afterwards which nine of its twelve went out. So this
 * banner cannot disagree with the button it points at.
 *
 * ── WHAT IT DOES NOT DO ─────────────────────────────────────────────
 * It sends nothing. Every control here is navigation -- the whole card
 * opens the Gig Line-Up tab, where Finalize lives behind its own
 * confirmation that names each night. A one-click "send them all" from a
 * banner is the shape the owner's *"if the user is actively building
 * their calendar i don't want to bombard them"* rules out.
 */
(function () {
  'use strict';

  var POLL_MS = 60000;
  var BANNER_ID = 'venuePickedBanner';
  /* THE PANEL'S CHROME IS THE SHARED BLUE (2026-12-05, the owner: *"I
     prefer the soothing blue color pallette we have for 'Open Gigs'
     section button...make them all have them save pleasant color
     pallette."*). `gfLineupRow.PANEL_ACCENT` is the one definition --
     see its comment for why the four panels stopped colour-coding
     themselves.

     WHAT KEEPS GREEN: the act CHIPS, which mean PICKED and share that
     colour with the calendar bubble, the board's own card edge and the
     tick inside them; and the Finalize Calendar button, which is a
     primary action the site paints green everywhere
     (`no_green_button_wears_white.js` pins its pair). Those are facts
     and actions; the card around them is furniture. */
  function _accent() {
    try {
      if (window.gfLineupRow && window.gfLineupRow.PANEL_ACCENT) {
        return window.gfLineupRow.PANEL_ACCENT;
      }
    } catch (e) { /* fall through */ }
    return '124, 107, 255';
  }
  var TAB = 'lineup';          // the tab's ADDRESS, not its label
  var _busy = false;

  function _esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;',
               "'": '&#39;' }[c];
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

  /* WHEN THE NIGHT RUNS, through the one speller (2026-12-05).
   *
   * This file had its own `_fmtTime` and built the span as
   * `start_time \u2013 end_time` -- the GIG's own two columns, which on a
   * multi-slot night are the first set's start and the first set's end.
   * Worse, `end_time` was never in `picks_for_venue`'s SELECT at all, so
   * the `if (when && g.end_time)` arm could not fire and every row here
   * printed a bare start time. Correct-looking code reading a column its
   * query never selected -- the taxonomy trap CLAUDE.md records, in the
   * one shape where nothing fails.
   *
   * `gfLineupRow.timeSpan` now answers it from the slot rows where they
   * exist and from `span_start` / `span_end` (resolved by
   * `services/gig_span.py`) where they do not. Guarded: a stale cached
   * `gf-lineup-row.js` must cost this panel its time column, not its
   * rows. */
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

  function _currentVenueId() {
    try {
      var v = parseInt(new URLSearchParams(window.location.search)
                         .get('venue_id'), 10);
      return Number.isFinite(v) && v > 0 ? v : null;
    } catch (e) { return null; }
  }

  function _installStyles() {
    if (document.getElementById('vpb-styles')) return;
    var st = document.createElement('style');
    st.id = 'vpb-styles';
    /* The same pulse the calendar bubble got, so the banner and the
       bubbles it is about read as one signal rather than two unrelated
       bits of motion. Reduced-motion drops it; nothing here depends on
       it, since the section states its own count in words. */
    /* THE PULSE IS A GLOW, NOT AN EDGE. It animated `border-color`
       between 0.5 and 0.95 green, and the rows inside are bordered at
       0.6 of that same green -- so the card's own edge spent most of
       every cycle brighter than theirs, in the same hue, and the rows
       stopped reading as separate sections. Four reports came out of
       that, each one answered by measuring the two banners as identical
       (they are) rather than by watching one move.

       `box-shadow` alone keeps the attention signal -- this card is
       the thing waiting on the venue -- without touching any edge the
       rows have to be told apart from. */
    var A = _accent();
    st.textContent = [
      '@keyframes vpb-pulse {',
      '  0%, 100% { box-shadow: 0 0 0 rgba(' + A + ',0); }',
      '  50%      { box-shadow: 0 0 18px rgba(' + A + ',0.45); }',
      '}',
      '.vpb-card { animation: vpb-pulse 1.6s ease-in-out infinite; }',
      '.vpb-card:hover { animation: none; border-color:',
      '  rgba(' + A + ',0.95); }',
      '@media (prefers-reduced-motion: reduce) {',
      '  .vpb-card { animation: none; }',
      '}',
    ].join('\n');
    document.head.appendChild(st);
  }

  /* One row per night, listing the acts picked for it.

     NO PENCIL ICON. 2026-12-02, the owner: *"i like the banner above
     calendar, but remove the pencil icons."* The date is the row's own
     label and the section heading already says what these nights are;
     an icon per row was repeating it twice over. The tick on each act
     chip stays -- that marks the act, not the row. */
  function _rowHtml(g) {
    /* ONE NIGHT = ONE SECTION, and three columns that line up with the
       Pending Offers banner below.

       2026-12-02, the owner: *"let's put each line with a date in it's
       own little section, exactly as you have the Pending Hold section
       below it... the Date area, then line up the Gig Name... then, the
       bubble with info after this, these three columns of info should
       vertically align... the gig title is probably the longest
       potential column, so let's move it after the bubbles so they can
       all line up."*

       So: DATE, then the act chips, then the TITLE last. The widths live
       in `venue-banners.css` and the hold banner reads the same ones --
       the alignment asked for is BETWEEN the two banners, and numbers
       pasted into both scripts would align the day they were written
       and drift silently afterwards. */
    var names = (g.picks || []).map(function (p) {
      return '<span style="display:inline-block;'
        + 'padding:1px 8px;border-radius:10px;font-size:0.7rem;'
        + 'font-weight:700;background:rgba(34,197,94,0.16);'
        + 'border:1px solid rgba(34,197,94,0.45);color:#4ade80;'
        + 'white-space:nowrap;">'
        + '\u2713 ' + _esc(p.artist_name || 'an artist') + '</span>';
    }).join('');
    /* A DRAFT night is flagged, because Finalize will not send one and a
       venue counting these rows as "ready to go" would be wrong about
       this one. Said here rather than silently filtered out: dropping it
       would leave a pick with nothing on screen to explain it. */
    var draft = g.is_draft
      ? '<span style="font-size:0.68rem;font-weight:700;color:#fbbf24;'
        + 'border:1px dashed rgba(251,191,36,0.6);border-radius:10px;'
        + 'padding:1px 7px;white-space:nowrap;">DRAFT \u2014 publish '
        + 'first</span>'
      : '';
    /* THE DRAFT STRIP'S ROW, value for value (2026-12-04). The `.vb-*`
       grid this used to be aligned these rows with the Pending Offers
       banner below, three columns at shared widths; matching the
       Unpublished Gigs panel instead means matching ITS rows, which are
       a flex line with a 132px date column and a 1px bottom rule in the
       accent at 0.18.

       A BUTTON, not a div: these rows open their gig, and the draft
       strip's rows are buttons for the keyboard and the announced role
       that gives for free. The whole row is the button and the chips sit
       inside it -- there is no second control on a picked row, so
       nothing has to be hoisted out the way Publish This Gig is over
       there. */
    var gid = parseInt(g.gig_id || g.id, 10) || 0;
    /* THE SHARED GRID (2026-12-05). Date and time are fixed tracks whose
       widths live in `venue-banners.css` and are read by all four
       summary panels, so no panel can drift from the others and nothing
       here declares a width -- which is what
       `tests/test_the_two_banners_line_up.py` has pinned since 12-02.
       Before this the date column was an inline `min-width:132px` and
       the time was a free-floating span, so a night with no end time
       pulled every chip after it leftwards and no two rows agreed. */
    return '<div style="display:flex;gap:10px;align-items:baseline;'
      + 'border-bottom:1px solid rgba(' + _accent() + ',0.18);">'
      + '<button type="button" class="vpb-row vb-grid vb-grid-3"'
      + ' data-gig="' + gid + '"'
      + ' title="Open this gig"'
      + ' style="flex:1;min-width:0;padding:5px 0;background:none;'
      + 'border:0;text-align:left;font:inherit;cursor:pointer;'
      + 'color:inherit;">'
      + '<span class="vb-date">' + _esc(_fmtDate(g.date)) + '</span>'
      + '<span class="vb-time">' + _esc(_span(g)) + '</span>'
      + '<span class="vb-rest">'
      + names
      + draft
      + (g.title ? '<span class="vb-title">' + _esc(g.title) + '</span>'
                 : '')
      + '</span>'
      + '</button>'
      + '</div>';
  }

  function _goToLineup() {
    /* Button-optional, which both `switchTab`s have been since 11-18 --
       and as of 2026-12-04 there is no button at all: the Gig Line-Up
       TAB became a collapsible section at the top of the Calendar page,
       so `#lineupTabBtn` is gone. Nothing here changed, which is the
       point of having routed through `switchTab` in the first place --
       it now resolves the name `lineup` by opening the Calendar and
       expanding that section. `TAB` is still the right constant: it is
       the ADDRESS, as its own comment says, not the label. */
    if (typeof window.switchTab === 'function') {
      try {
        window.switchTab(TAB);
        window.scrollTo(0, 0);
        return;
      } catch (e) { /* fall through to the hard navigation */ }
    }
    /* No `switchTab` on the page (a stale cached bundle) -- carry the
       venue through, because this page with no `venue_id` errors out. */
    var vid = _currentVenueId();
    window.location.href = '/app/venue-create-gigs.html'
      + (vid ? '?venue_id=' + encodeURIComponent(vid) + '&' : '?')
      + 'tab=' + TAB;
  }

  async function load() {
    var banner = document.getElementById(BANNER_ID);
    if (!banner || _busy) return;
    var vid = _currentVenueId();
    /* No venue in the URL means this page cannot say whose picks these
       are, and guessing is the `_artist_for_user` trap one entity over.
       Render nothing rather than another venue's nights. */
    if (vid == null) { banner.innerHTML = ''; return; }
    _busy = true;
    var gigs;
    try {
      var res = await fetch('/api/venues/' + encodeURIComponent(vid)
                            + '/lineup/picks', { credentials: 'include' });
      if (!res.ok) { _busy = false; return; }   // leave what is on screen
      gigs = await res.json();
    } catch (e) { _busy = false; return; }
    _busy = false;
    /* THE ENDPOINT RETURNS AN OBJECT, and its own counts are used rather
       than recomputed: `{venue_id, gig_count, pick_count,
       draft_gig_count, gigs: [...]}`. Recomputing them here is a second
       place for the same two numbers to be worked out, and `finalize`
       reads the same rows -- if the server ever filters something this
       banner does not know about, the count should follow the server,
       not this file.

       The bare-array arm stays as a fallback and is NOT the real shape;
       the first version of the test stubbed an array, so the object path
       -- the one production actually takes -- was never exercised. */
    var counts = (gigs && !Array.isArray(gigs)) ? gigs : null;
    if (!Array.isArray(gigs)) gigs = (gigs && gigs.gigs) || [];
    if (!gigs.length) {
      /* Empty means nothing is waiting on the venue, and a section
         saying "0" trains you to stop reading it -- the same rule the
         digests follow. */
      banner.innerHTML = '';
      banner.style.marginBottom = '';
      /* The count `venue-alert-strip.js` reads for this panel's button.
         Published here rather than recomputed there, because this number
         is `picks_for_venue`'s and `finalize` re-reads the same rows -- a
         second place working it out is how a surface comes to disagree
         with the button it points at, the one failure that feature
         cannot have. Set on BOTH paths, or a count left over from a busy
         night keeps a button lit over an empty panel. */
      banner.setAttribute('data-gf-count', '0');
      return;
    }
    _installStyles();
    banner.style.marginBottom = '12px';

    var nights = (counts && typeof counts.gig_count === 'number')
      ? counts.gig_count : gigs.length;
    var acts = (counts && typeof counts.pick_count === 'number')
      ? counts.pick_count
      : gigs.reduce(function (n, g) {
          return n + ((g.picks || []).length);
        }, 0);
    banner.setAttribute('data-gf-count', String(nights));

    /* ── THE SAME SHAPE AS THE UNPUBLISHED GIGS PANEL ──────────────
       2026-12-04, the owner: *"Ready To Finalize button, the banner that
       shows, make it look exactly like the Unpublished Gigs banner, the
       text, colors, dashed outline, etc."*

       So this is `venue-lineup.js:_draftStrip`'s structure, value for
       value: the dashed tinted card, the headline as a big number plus
       words with the action button right-justified beside it, one
       explanatory line, then a dashed rule and a scrolling list of rows
       each of which opens its gig.

       THE SAME ACCENT, TOO, since 2026-12-05. It was green where the
       drafts panel was amber, on the reasoning that a venue with both
       open needed to know which list it had scrolled to -- but
       `venue-alert-strip.js` opens exactly ONE panel at a time, and the
       headline says which list this is in a full sentence. So the
       chrome is `gfLineupRow.PANEL_ACCENT` here and in all four, and
       the green that is left in these rows is the PICKED chips', which
       is a state and shares its value with the calendar bubble and the
       board's own card edge.

       The card itself carries no `.vb-*` class -- that sheet's four-track
       grid is the Pending Offers ROW shape, and the dashed card here is
       the drafts panel's. `.vpb-card` stays as the handle this file's
       own code queries; the ROWS do take the shared three-track grid,
       which is what lines their columns up with the other three.

       Rows open their gig through `window.openGigById`, the same door the
       draft strip's rows, the act rows and the Pending Offers banner use,
       so a night opens one way from every surface here. The card is no
       longer clickable as a whole: that was navigation to a tab that no
       longer exists, and a wholly-clickable card beside an identical one
       that is not would be two panels behaving differently while looking
       the same. */
    var A = _accent();
    var rows = gigs.slice().sort(function (x, y) {
      return String(x.date || '').localeCompare(String(y.date || ''));
    }).map(_rowHtml).join('');

    banner.innerHTML =
      '<div class="vpb-card" style="margin:0 0 12px;border-radius:10px;'
      + 'background:rgba(' + A + ',0.07);'
      + 'border:1px dashed rgba(' + A + ',0.55);padding:10px 12px;">'
      + '<div style="display:flex;gap:12px;align-items:center;'
      + 'flex-wrap:wrap;">'
      + '<div style="flex:1;min-width:220px;font-size:0.85rem;'
      + 'font-weight:700;line-height:1.5;color:var(--text,#e2e8f0);">'
      /* `margin-right` AND the space, exactly as the drafts headline
         does it: the number is a size and a weight above the words, so
         one word-space reads as none -- and dropping the space makes
         `textContent` say "1Dates", which is what a screen reader
         speaks and what every test here matches on. */
      + '<span style="color:#a78bfa;font-size:1.02rem;font-weight:800;'
      + 'margin-right:4px;">'
      + nights + '</span> '
      + (nights === 1 ? 'Date' : 'Dates')
      + ' Ready To Finalize &mdash; Nothing Has Gone Out Yet'
      + '</div>'
      + '<button type="button" class="vpb-finalize"'
      + ' title="Send these offers. You will see every date listed'
      + ' before anything goes out."'
      + ' style="padding:6px 12px;font-size:0.78rem;flex-shrink:0;'
      + 'font-weight:700;color:#000000;background:#10b981;'
      + 'border:none;border-radius:7px;cursor:pointer;'
      + 'white-space:nowrap;">Finalize Calendar</button>'
      + '</div>'
      /* What has happened, what has not, and what the button does -- the
         same three-part shape the drafts line uses, in the venue's own
         order of reasoning. */
      + '<div style="font-size:0.76rem;color:var(--text-gray,#94a3b8);'
      + 'margin-top:3px;line-height:1.5;">'
      + (acts === 1 ? 'You have picked an act for '
                    : 'You have picked acts for ')
      + (nights === 1 ? 'this date' : 'these dates') + ', but '
      + '<strong style="color:#c4b5fd;">they haven\u2019t been told'
      + '</strong> \u2014 '
      + (nights === 1 ? 'the date is' : 'the dates are')
      + ' not booked yet. '
      + '<span style="color:#86efac;">Finalize Calendar</span> sends '
      + (acts === 1 ? 'the offer' : 'the offers')
      + ' to artists and lists all dates, making them ready for artists '
      + 'to mark their availability. '
      + 'Click a date to open the gig.</div>'
      + '<div style="margin-top:8px;max-height:220px;overflow-y:auto;'
      + 'border-top:1px dashed rgba(' + A + ',0.3);padding-top:4px;">'
      + rows + '</div>'
      + '</div>';
    var fin = banner.querySelector('.vpb-finalize');
    if (fin) {
      fin.addEventListener('click', function (e) {
        e.preventDefault();
        /* `gfLineup.onFinalize`, the SAME handler the Gig Line-Up
           section's own button calls -- never a second sender. That
           function owns the confirmation naming every date, reads the
           offer-window selector BEFORE the dialog is torn down (a bug
           once caused by one line's ordering), and skips drafts with its
           own sentence.

           Guarded: `venue-lineup.js` may not have loaded, or may be a
           stale cached copy from before this was exported. Falling back
           to opening the section lands the venue on the one other button
           that finalizes, rather than on a control that does nothing. */
        if (window.gfLineup && typeof window.gfLineup.onFinalize === 'function') {
          window.gfLineup.onFinalize(fin);
          return;
        }
        _goToLineup();
      });
    }
    /* Delegated on the panel, because the rows are rebuilt on every
       poll and a listener per row would be lost on the first rebuild. */
    banner.addEventListener('click', function (e) {
      var row = e.target && e.target.closest
        ? e.target.closest('.vpb-row') : null;
      if (!row || !row.dataset.gig) return;
      e.preventDefault();
      if (typeof window.openGigById !== 'function') {
        console.warn('openGigById missing; picked row cannot open');
        return;
      }
      try { window.openGigById(parseInt(row.dataset.gig, 10)); }
      catch (err) { console.error('openGigById failed from picked row:', err); }
    });
  }

  window.GfVenuePickedBanner = { reload: load };

  document.addEventListener('DOMContentLoaded', function () {
    load();
    setInterval(load, POLL_MS);
  });
})();
