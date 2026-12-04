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
  var TAB = 'lineup';          // the tab's ADDRESS, not its label
  var _busy = false;

  function _esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;',
               "'": '&#39;' }[c];
    });
  }

  /* Dates here are venue-local naive strings, so they are split and fed
     to the Date constructor as LOCAL parts. `new Date('2026-12-05')`
     parses as UTC midnight and prints Dec 4 for every viewer west of
     Greenwich -- the clock bug this tree keeps finding. */
  function _fmtDate(d) {
    if (!d) return '';
    var p = String(d).slice(0, 10).split('-');
    if (p.length !== 3) return String(d);
    var dt = new Date(+p[0], +p[1] - 1, +p[2]);
    if (isNaN(dt.getTime())) return String(d);
    return dt.toLocaleDateString(undefined, {
      weekday: 'short', month: 'short', day: 'numeric',
    });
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
    st.textContent = [
      '@keyframes vpb-pulse {',
      '  0%, 100% { box-shadow: 0 0 0 rgba(34,197,94,0); }',
      '  50%      { box-shadow: 0 0 18px rgba(34,197,94,0.45); }',
      '}',
      '.vpb-card { animation: vpb-pulse 1.6s ease-in-out infinite; }',
      '.vpb-card:hover { animation: none; border-color:',
      '  rgba(74,222,128,0.95); }',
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
        + 'white-space:nowrap;">DRAFT &mdash; publish it first</span>'
      : '';
    return '<div class="vb-row"><div class="vb-grid">'
      + '<span class="vb-date">' + _esc(_fmtDate(g.date)) + '</span>'
      + '<span class="vb-info">' + names + draft + '</span>'
      + '<span class="vb-title">'
      + (g.title ? _esc(g.title) : '') + '</span>'
      + '</div></div>';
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
    var label = nights + ' night' + (nights === 1 ? '' : 's')
      + ' with ' + acts + ' artist' + (acts === 1 ? '' : 's')
      + ' picked · no offer sent yet';

    banner.innerHTML =
      '<div class="vb-card vpb-card" role="button" tabindex="0"'
      + ' aria-label="' + _esc(label)
      + '. Opens the Gig Line-Up tab to finalize."'
      + ' title="Nobody has been told yet. Click to open the Gig Line-Up'
      + ' tab and send these offers." style="cursor:pointer;">'
      + '<div class="vb-head">'
      + '<span class="vb-head-label">' + _esc(label) + '</span>'
      + '<span class="vb-head-cta">Finalize in Gig Line-Up \u2192</span>'
      + '</div>'
      + '<div class="vb-rows">' + gigs.map(_rowHtml).join('') + '</div>'
      + '</div>';
    var card = banner.querySelector('.vpb-card');
    if (!card) return;
    card.addEventListener('click', _goToLineup);
    /* `role="button"` promises the keyboard works, so it has to. */
    card.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ' || e.key === 'Spacebar') {
        e.preventDefault();
        _goToLineup();
      }
    });
  }

  window.GfVenuePickedBanner = { reload: load };

  document.addEventListener('DOMContentLoaded', function () {
    load();
    setInterval(load, POLL_MS);
  });
})();
