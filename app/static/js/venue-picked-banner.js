/* venue-picked-banner.js — "picked, but nobody has been told" banner on
 * venue-create-gigs.
 *
 * 2026-12-01, the owner: *"at the top of the calendar, we have a section
 * that shows the gigs that are Pending Hold, meaning venue sent these to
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
    st.textContent = [
      '@keyframes vpb-pulse {',
      '  0%, 100% { border-color: rgba(139,92,246,0.55);',
      '             box-shadow: 0 0 0 rgba(139,92,246,0); }',
      '  50%      { border-color: rgba(167,139,250,0.95);',
      '             box-shadow: 0 0 14px rgba(139,92,246,0.35); }',
      '}',
      '.vpb-card { animation: vpb-pulse 1.6s ease-in-out infinite; }',
      '.vpb-card:hover { animation: none; border-color:',
      '  rgba(167,139,250,0.95); }',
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
    var names = (g.picks || []).map(function (p) {
      return '<span style="display:inline-block;margin:2px 4px 0 0;'
        + 'padding:1px 8px;border-radius:10px;font-size:0.7rem;'
        + 'font-weight:700;background:rgba(139,92,246,0.16);'
        + 'border:1px solid rgba(139,92,246,0.45);color:#c4b5fd;">'
        + '✓ ' + _esc(p.artist_name || 'an artist') + '</span>';
    }).join('');
    /* A DRAFT night is flagged, because Finalize will not send one and a
       venue counting these rows as "ready to go" would be wrong about
       this one. Said here rather than silently filtered out: dropping it
       would leave a pick with nothing on screen to explain it. */
    var draft = g.is_draft
      ? '<span style="margin-left:6px;font-size:0.68rem;font-weight:700;'
        + 'color:#fbbf24;">DRAFT &mdash; publish it first</span>'
      : '';
    return '<div style="display:flex;align-items:baseline;gap:8px;'
      + 'flex-wrap:wrap;font-size:0.82rem;color:var(--text);">'
      + '<span style="font-weight:700;white-space:nowrap;">'
      + _esc(_fmtDate(g.date)) + '</span>'
      + (g.title ? '<span style="color:var(--text-muted);">'
                   + _esc(g.title) + '</span>' : '')
      + '<span>' + names + '</span>' + draft
      + '</div>';
  }

  function _goToLineup() {
    /* Button-optional, which both `switchTab`s have been since 11-18 --
       and it matters here, because `#lineupTabBtn` carries
       `style="display:none"` until the page decides to show it, so the
       button may not be findable at the moment this is clicked. */
    var btn = document.getElementById('lineupTabBtn');
    if (typeof window.switchTab === 'function') {
      try {
        window.switchTab(TAB, btn || undefined);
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
      '<div class="vpb-card" role="button" tabindex="0"'
      + ' aria-label="' + _esc(label)
      + '. Opens the Gig Line-Up tab to finalize."'
      + ' title="Nobody has been told yet. Click to open the Gig Line-Up'
      + ' tab and send these offers."'
      + ' style="background:rgba(139,92,246,0.08);'
      + 'border:1.5px solid rgba(139,92,246,0.55);border-radius:10px;'
      + 'padding:10px 14px;cursor:pointer;">'
      + '<div style="display:flex;align-items:center;gap:8px;'
      + 'margin-bottom:8px;flex-wrap:wrap;">'
      + '<span style="font-size:0.78rem;font-weight:700;color:#c4b5fd;'
      + 'text-transform:uppercase;letter-spacing:0.06em;">'
      + _esc(label) + '</span>'
      + '<span style="margin-left:auto;font-size:0.74rem;font-weight:700;'
      + 'color:#a78bfa;white-space:nowrap;">Finalize in Gig Line-Up '
      + '→</span>'
      + '</div>'
      + '<div style="display:flex;flex-direction:column;gap:6px;">'
      + gigs.map(_rowHtml).join('')
      + '</div></div>';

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
