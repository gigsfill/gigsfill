/* A pick nobody sent is visible above the calendar, and says so.
 *
 * 2026-12-01, the owner: *"when venue user has selected an artist but
 * hasn't finalized it in Line-up tab or sent them a direct offer yet, so
 * only they know they selected an artist, right now the gig bubble is
 * blue. let's make it a blinking blue, so user can easily tell that they
 * need to do something with these blinking gig bubbles. And, at the same
 * time, at the top of the calendar, we have a section that shows the
 * gigs that are Pending Hold... Let's add another section above this
 * one, same format, that shows all the gigs that have artists selected
 * but the offer hasn't gone out. make the entire section clickable and
 * if clicked take user to the Line-up tab page so they can finalize
 * these gigs."*
 *
 * The two sections are the two halves of one question -- what is waiting
 * on ME, then what is waiting on an ARTIST -- so the new one is ABOVE,
 * and that order is asserted here rather than left to whoever edits the
 * page next.
 *
 * THE FEED IS THE ONE FINALIZE READS: `/api/venues/{id}/lineup/picks` is
 * `venue_lineup.picks_for_venue`, which `finalize` re-reads when it
 * sends. A banner with its own predicate would eventually count nights
 * Finalize would not send, and the failure that feature cannot have
 * (its route docstring says so) is a venue pressing Finalize and finding
 * out afterwards which nine of its twelve went out.
 *
 * ── WHAT THIS CANNOT TELL YOU ───────────────────────────────────────
 * jsdom has no layout engine and no CSS animation, so nothing here sees
 * a bubble blink. The blink is pinned as a DECLARATION in
 * `tests/test_the_picked_bubble_asks_to_be_finalized.py`. What runs for
 * real here is the banner's own JavaScript: the fetch it makes, what it
 * renders, and where a click goes.
 *
 * Run: node tests/js/a_pick_nobody_sent_is_on_the_calendar.js
 */
/* TZ FIRST, BEFORE ANYTHING READS A CLOCK.
 *
 * This droplet's process timezone is UTC, and jsdom reads the PROCESS
 * zone -- so under UTC `new Date('2026-12-05')` (UTC midnight) and
 * `new Date(2026, 11, 5)` (local midnight) give the same day, the
 * off-by-one cannot happen, and the date assertion below passes against
 * the bug. It did: that mutant was the only one of fourteen to survive
 * the first run. `tests/js/every_clock_is_the_viewers.js` pins the zone
 * for the same reason, and CLAUDE.md records a vacuously-passing clock
 * test as the same mistake inverted. */
process.env.TZ = 'America/Los_Angeles';

const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '../..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');
const JS = read('app/static/js/venue-picked-banner.js');
const PAGE = read('app/venue-create-gigs.html');

const EXPECTED_CHECKS = 21;   /* 5 page + 9 populated + 4 edge */
let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('unhandledRejection', (e) => {
  console.log('FAIL  unhandled rejection: ' + (e && e.stack || e));
  process.exit(1);
});
process.on('exit', () => {
  if (checks !== EXPECTED_CHECKS) {
    console.log('\nFAIL  ran ' + checks + ' checks, not ' + EXPECTED_CHECKS);
    process.exitCode = 1;
    return;
  }
  console.log(failed ? `\n${failed} FAILED of ${checks}`
                     : `\nALL PASS (${checks})`);
  process.exitCode = failed ? 1 : 0;
});

/* ── 1. the page: the container, above the pending-hold one ───────────── */

{
  const d = new JSDOM(PAGE.replace(/<script[\s\S]*?<\/script>/g, ''))
              .window.document;
  const mine = d.getElementById('venuePickedBanner');
  const hold = d.getElementById('venueHoldOffersBanner');
  const FOLLOWING = 4;   // Node.DOCUMENT_POSITION_FOLLOWING
  ok('the page has a container for the new section', !!mine);
  ok('and the pending-hold one it sits above', !!hold);
  ok('the new section comes FIRST -- what is waiting on the venue',
     !!(mine && hold && (mine.compareDocumentPosition(hold) & FOLLOWING)));
  /* "At the top of the calendar" means the top of the CALENDAR TAB,
     which is where the pending-hold banner already lives -- the first
     draft of this check asserted the opposite (outside any tab panel)
     and failed against correct markup. What matters is that it is in
     that panel and above the month grid. */
  const cal = d.querySelector('.calendar');
  ok('it sits in the calendar tab, above the month grid',
     !!(mine && mine.closest('.tab-content')
        && mine.closest('.tab-content').id === 'calendar-tab'
        && cal && (mine.compareDocumentPosition(cal) & FOLLOWING)),
     mine && mine.closest('.tab-content')
       ? '#' + mine.closest('.tab-content').id : '(no panel)');
  ok('and the script is loaded with a cache-buster',
     /venue-picked-banner\.js\?v=\d+/.test(PAGE),
     (PAGE.match(/venue-picked-banner\.js\?v=\d+/) || ['missing'])[0]);
}

/* ── 2. the banner's own behavior, run for real ───────────────────────── */

/* Every window made here is tracked and closed at the end. The banner
   installs a 60-second poll, and a jsdom window's timers keep node's
   event loop alive -- the first run of this suite simply never exited,
   which from the outside is indistinguishable from a hang in the code
   under test. */
const WINDOWS = [];

function makeDom(picks, search) {
  const dom = new JSDOM(
    '<!doctype html><body>'
    + '<div id="venuePickedBanner"></div>'
    + '<div id="venueHoldOffersBanner"></div>'
    + '<button class="tab" id="lineupTabBtn" style="display:none;">'
    + 'Gig Line-Up</button>'
    + '</body>',
    { url: 'https://gigsfill.com/app/venue-create-gigs.html'
           + (search === undefined ? '?venue_id=21' : search),
      runScripts: 'outside-only' });
  const w = dom.window;
  const calls = [];
  w.fetch = (url) => {
    calls.push(String(url));
    return Promise.resolve({
      ok: picks !== null,
      json: () => Promise.resolve(picks || []),
    });
  };
  const switched = [];
  w.switchTab = (name, btn) => switched.push({ name: name, btn: !!btn });
  w.scrollTo = () => {};
  w.eval(JS);
  WINDOWS.push(w);
  return { w, calls, switched,
           banner: () => w.document.getElementById('venuePickedBanner') };
}

/* THE ENDPOINT'S REAL SHAPE. `/api/venues/{id}/lineup/picks` returns
   `{venue_id, gig_count, pick_count, draft_gig_count, gigs: [...]}`, not
   a bare array -- the first version of this suite stubbed an array, so
   the only path it ever tested was the banner's fallback arm and the
   shape production actually sends went unexercised. `ARRAY_PICKS` below
   keeps that arm covered deliberately. */
function envelope(gigs) {
  return {
    venue_id: 21,
    gig_count: gigs.length,
    pick_count: gigs.reduce(function (n, g) {
      return n + (g.picks || []).length;
    }, 0),
    draft_gig_count: gigs.filter(function (g) { return g.is_draft; }).length,
    gigs: gigs,
  };
}

const GIGS = [
  { gig_id: 701, date: '2026-12-05', start_time: '19:00', title: 'Friday',
    is_draft: false,
    picks: [{ artist_id: 38, artist_name: 'Test Artist New' }] },
  { gig_id: 702, date: '2026-12-12', start_time: '20:00', title: null,
    is_draft: true,
    picks: [{ artist_id: 3, artist_name: 'Fifty Proof' },
            { artist_id: 1, artist_name: 'Fridays Past' }] },
];
const PICKS = envelope(GIGS);

(async () => {
  /* ── populated ── */
  {
    const t = makeDom(PICKS);
    await t.w.GfVenuePickedBanner.reload();
    const html = t.banner().innerHTML;
    ok('it asks the endpoint Finalize reads, scoped to the venue in the URL',
       t.calls.some((u) => u.indexOf('/api/venues/21/lineup/picks') >= 0),
       t.calls.join(' '));
    ok('it counts the nights AND the acts, not just rows',
       /2 nights with 3 artists picked/.test(html),
       (html.match(/\d+ nights? with \d+ artists? picked[^<]*/) || ['-'])[0]);
    ok('it says nobody has been told yet', /no offer sent yet/.test(html));
    ok('it names every act picked, because one user owns several',
       html.indexOf('Test Artist New') > 0
       && html.indexOf('Fifty Proof') > 0
       && html.indexOf('Fridays Past') > 0);
    /* A draft cannot be finalized, so counting it as ready would be
       wrong about that one night. Flagged rather than filtered: dropping
       it would leave a pick with nothing on screen to explain it. */
    ok('a DRAFT night says it has to be published first',
       /DRAFT &mdash; publish it first|DRAFT — publish it first/.test(html));
    ok('and it points at the tab by its new name',
       /Gig Line-Up/.test(html), 'renamed 2026-12-01');
    /* 2026-12-02, the owner: *"i like the banner above calendar, but
       remove the pencil icons."* Both of them -- the section heading's
       and one per row. The tick on each act chip is a different mark and
       stays: it labels the ACT, not the row. */
    ok('no pencil icons anywhere in the section',
       html.indexOf('\u270F') < 0,
       html.indexOf('\u270F') < 0 ? 'none'
         : html.slice(Math.max(0, html.indexOf('\u270F') - 30),
                      html.indexOf('\u270F') + 10));
    ok('but each act still carries its tick',
       html.indexOf('\u2713') > 0);

    /* The whole section is the control, which is what was asked for. */
    const card = t.banner().querySelector('.vpb-card');
    ok('the whole section is one clickable control', !!card
       && card.getAttribute('role') === 'button'
       && card.getAttribute('tabindex') === '0');
    card.dispatchEvent(new t.w.MouseEvent('click', { bubbles: true }));
    ok('clicking it opens the Line-up tab',
       t.switched.length === 1 && t.switched[0].name === 'lineup',
       JSON.stringify(t.switched));
    /* `role="button"` promises the keyboard works. */
    card.dispatchEvent(new t.w.KeyboardEvent('keydown',
                                             { key: 'Enter', bubbles: true }));
    ok('and so does Enter, which role="button" promises',
       t.switched.length === 2);
  }

  /* ── empty, and unscoped ── */
  {
    const t = makeDom(envelope([]));
    await t.w.GfVenuePickedBanner.reload();
    ok('nothing picked renders NOTHING -- a section saying 0 trains you '
       + 'to stop reading it', t.banner().innerHTML === '',
       JSON.stringify(t.banner().innerHTML.slice(0, 40)));
  }
  {
    /* No venue in the URL: it must not ask, because the endpoint would
       answer for whichever venue the session resolves to -- the
       `_artist_for_user` trap one entity over. */
    const t = makeDom(PICKS, '');
    await t.w.GfVenuePickedBanner.reload();
    ok('with no venue_id it asks nothing and shows nothing',
       t.calls.length === 0 && t.banner().innerHTML === '',
       t.calls.join(' ') || '(no fetch)');
  }
  {
    /* A failed fetch must not blank a section the venue was reading. */
    const t = makeDom(PICKS);
    await t.w.GfVenuePickedBanner.reload();
    const before = t.banner().innerHTML;
    t.w.fetch = () => Promise.resolve({ ok: false, json: () =>
      Promise.resolve([]) });
    await t.w.GfVenuePickedBanner.reload();
    ok('a failed poll leaves what is on screen alone',
       t.banner().innerHTML === before && before.length > 0);
  }
  {
    /* The FALLBACK arm, covered on purpose. A bare array has no
       `gig_count`, so the banner must count the rows itself -- and the
       first version of this suite tested ONLY this arm while believing
       it was testing production. */
    const t = makeDom(GIGS);
    await t.w.GfVenuePickedBanner.reload();
    ok('a bare array still renders, counting the rows itself',
       /2 nights with 3 artists picked/.test(t.banner().innerHTML),
       (t.banner().innerHTML.match(/\d+ nights? with \d+ artists? picked/)
        || ['-'])[0]);
  }
  {
    /* Dates are venue-local naive strings. `new Date('2026-12-05')` is
       UTC midnight and prints Dec 4 west of Greenwich -- the clock bug
       this tree keeps finding. */
    const t = makeDom(envelope([{ gig_id: 9, date: '2026-12-05',
      picks: [{ artist_name: 'A' }] }]));
    await t.w.GfVenuePickedBanner.reload();
    ok('a date is read as LOCAL parts, so it is not off by one',
       /Dec 5/.test(t.banner().innerHTML),
       (t.banner().innerHTML.match(/\u270F\uFE0F [A-Z]\w\w \d+/)
        || ['-'])[0]);
  }

  WINDOWS.forEach(function (w) { try { w.close(); } catch (e) {} });
  /* Explicit: `process.on('exit')` above still prints the verdict and
     sets the code, and anything left pending must not delay it. */
  process.exit(failed || checks !== EXPECTED_CHECKS ? 1 : 0);
})().catch(function (e) {
  /* An async failure must FAIL, not exit quietly as a pass. */
  console.log('FAIL  threw: ' + (e && e.stack || e));
  process.exit(1);
});
