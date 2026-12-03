/**
 * The "Mark Available Dates" button does not depend on a fetch, or on
 * where its exports sit in the file.
 *
 * 2026-12-02, the owner: *"Mark Available Dates button sometimes shows up
 * and sometimes doesn't. when i refresh page it goes away. So, if artist
 * is a preferred artist of any venue that curates their own dates, this
 * button should always be shown."*
 *
 * TWO FAULTS, and the data was not one of them. The journal showed
 * `GET /gigs?artist_id=3` answering 200 every sixty seconds and the
 * database had all three Aztec nights with the act approved on the
 * roster.
 *
 * 1. AN INIT-ORDER BUG. `artist.book-gigs.js` is one big async IIFE.
 *    `Object.defineProperty(window, '_abgAllGigs', ...)` sat ~300 lines
 *    BELOW `await loadGigs()`, with the rest of the exports -- which in
 *    an async IIFE means it runs only after every `await` above it has
 *    resolved. So the first paint called `_abgSyncAvailBulkBtn()`, which
 *    read `window._abgAllGigs` while it was still `undefined`, found
 *    nothing behind the button and left it hidden; the property was
 *    defined a moment later, so the 60-second poll or any interaction
 *    revealed it. Both halves of the symptom, exactly.
 *
 *    `window._abgGigClass` was published on the next line and is worse
 *    than a missing button: `artist-availability-bulk.js` falls back to
 *    `cls = 'open'` when it cannot reach that function, so a bulk list
 *    opened in that window offered "I'm Available" on every row, booked
 *    and blocked ones included.
 *
 * 2. THE RULE WAS TOO NARROW. It needed an upcoming gig in the loaded
 *    set, so a hand-booking venue that had approved the act and posted
 *    nothing had no button -- and no way for the act to see that was the
 *    reason.
 *
 * WHAT IS CHECKED HERE. The export ORDER is read out of the file (a
 * position, which no behavioral test can see without booting the whole
 * page), and the button's decision is DRIVEN against the real
 * `_abgSyncAvailBulkBtn` with each feed present and absent in turn.
 *
 * Run: node tests/js/the_mark_available_button_is_not_a_race.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');
const ABG = read('app/static/js/artist.book-gigs.js');
const BULK = read('app/static/js/artist-availability-bulk.js');
const PAGE = read('app/artist-book-gigs.html');
const PREF = read('backend/routes/preferred_artists.py');

const EXPECTED_CHECKS = 26;
let failed = 0, checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name
              + (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (checks !== EXPECTED_CHECKS) {
    console.log('\nFAIL  ran ' + checks + ' checks, not ' + EXPECTED_CHECKS);
    process.exitCode = 1;
    return;
  }
  console.log(failed ? '\n' + failed + ' FAILED of ' + checks
                     : '\nALL PASS (' + checks + ')');
  process.exitCode = failed ? 1 : 0;
});

const code = (s) => s.replace(/\/\*[\s\S]*?\*\//g,
                              (m) => m.replace(/[^\n]/g, ' '))
                     .replace(/(^|[^:])\/\/[^\n]*/g, '$1');

// ── 1. the exports run before the first await ──────────────────────────
{
  /* A POSITION, not a presence. Both orderings contain the same lines,
     so every "is it exported?" check passes against the bug -- which is
     why this one measures where. */
  const c = code(ABG);
  /* THE MAIN INIT BLOCK'S OWN await, not `await loadGigs();` -- that
     string occurs ELEVEN times in this file, ten of them inside
     functions, and the first is a thousand lines above the init block.
     Anchoring on it made this check compare the exports against an
     unrelated call site and fail on correct code, which is the third
     time in two days a check here has been anchored on the wrong
     occurrence of a string (CLAUDE.md: slice to braces, never to the
     next definition). This line appears once. */
  const firstAwait = c.indexOf('await loadArtistAvailability();');
  const allGigs = c.indexOf("defineProperty(window, '_abgAllGigs'");
  const gigClass = c.indexOf('window._abgGigClass = getGigClass;');
  const prefVenues = c.indexOf("defineProperty(window, '_abgPreferredVenues'");
  ok('the init block still awaits where we think it does',
     firstAwait > 0 && c.split('await loadArtistAvailability();').length === 2,
     String(firstAwait));
  /* And at TOP LEVEL. Without this the position check is satisfiable by
     moving the exports into a function that is never called. */
  ok('the exports sit at the module\u2019s own indentation',
     /\n  Object\.defineProperty\(window, '_abgAllGigs'/.test(ABG)
     && /\n  window\._abgGigClass = getGigClass;/.test(ABG));
  ok('_abgAllGigs is published BEFORE that await',
     allGigs > 0 && allGigs < firstAwait, allGigs + ' vs ' + firstAwait);
  ok('_abgGigClass too, which falls back to "open" for every row',
     gigClass > 0 && gigClass < firstAwait, gigClass + ' vs ' + firstAwait);
  ok('and _abgPreferredVenues, the new feed the button reads',
     prefVenues > 0 && prefVenues < firstAwait,
     prefVenues + ' vs ' + firstAwait);
  ok('they are accessors, so hoisting cannot capture an empty array',
     /defineProperty\(window, '_abgAllGigs',\s*\{\s*get:/.test(c));
  ok('only one definition of each, so a leftover cannot shadow it',
     (c.match(/defineProperty\(window, '_abgAllGigs'/g) || []).length === 1);
}

// ── 2. the button's decision, driven ───────────────────────────────────
function btnDisplay(state) {
  const dom = new JSDOM(
    '<!doctype html><html><body>'
    + '<button id="artistMarkAvailBtn" style="display:none"></button>'
    + '</body></html>',
    { url: 'http://localhost/app/artist-book-gigs.html?artist_id=3',
      runScripts: 'outside-only' });
  const w = dom.window;
  w.eval(BULK);
  if (state.gigs !== undefined) w._abgAllGigs = state.gigs;
  if (state.pref !== undefined) w._abgPreferredVenues = state.pref;
  w._abgGigClass = () => 'open';
  w._abgSyncAvailBulkBtn();
  return w.document.getElementById('artistMarkAvailBtn').style.display;
}

const FUTURE = '2099-06-01';
const GIG = { id: 1, venue_id: 21, venue_name: 'The Aztec', venue_books: 1,
              date: FUTURE };
const APPROVED = [{ venue_id: 21, venue_name: 'The Aztec',
                    status: 'approved', venue_books: 1 }];

{
  ok('THE BUG: no feeds at all leaves it hidden rather than throwing',
     btnDisplay({}) === 'none', btnDisplay({}));
  ok('approved at a hand-booking venue shows it with NO gigs loaded',
     btnDisplay({ gigs: [], pref: APPROVED }) === '',
     btnDisplay({ gigs: [], pref: APPROVED }));
  ok('and with the gig feed not yet defined at all',
     btnDisplay({ pref: APPROVED }) === '',
     btnDisplay({ pref: APPROVED }));
  ok('a loaded hand-booking date still shows it on its own',
     btnDisplay({ gigs: [GIG], pref: [] }) === '',
     btnDisplay({ gigs: [GIG], pref: [] }));
}

// ── 3. and it stays hidden where there is nothing behind it ────────────
{
  ok('a PENDING preferred row is not enough',
     btnDisplay({ gigs: [], pref: [{ venue_id: 21, status: 'pending',
                                     venue_books: 1 }] }) === 'none');
  ok('nor a DENIED one',
     btnDisplay({ gigs: [], pref: [{ venue_id: 21, status: 'denied',
                                     venue_books: 1 }] }) === 'none');
  ok('nor an ordinary venue that approved the act',
     btnDisplay({ gigs: [], pref: [{ venue_id: 22, status: 'approved',
                                     venue_books: 0 }] }) === 'none');
  ok('nor a past date at a hand-booking venue',
     btnDisplay({ gigs: [Object.assign({}, GIG, { date: '2000-01-01' })],
                  pref: [] }) === 'none');
  ok('nor an ordinary venue’s future date',
     btnDisplay({ gigs: [Object.assign({}, GIG, { venue_books: 0 })],
                  pref: [] }) === 'none');
}

// ── 4. the picker matches the button that opened it ────────────────────
{
  /* A button that is always shown and a picker that says "nothing to
     mark" is the same inconsistency one step later. The per-venue list
     already has an honest empty state, so the act has to be able to
     reach it. */
  const c = code(BULK);
  ok('openPicker reads the merged list, not the gig-derived one',
     /function openPicker\(\)\s*\{\s*const vs = pickerVenues\(\);/.test(c));
  ok('which folds in approved venues with nothing posted',
     /function pickerVenues\(\)[\s\S]{0,400}?handBookingVenuesApproved\(\)/
       .test(c));
  ok('deduplicated, so a venue with dates is not listed twice',
     /seen\[k\]/.test(c));
  ok('a zero-date venue says so instead of printing "0 dates"',
     /no dates posted yet/.test(c));
  ok('and the per-venue list keeps its own empty state',
     /no upcoming dates posted/.test(c));
}

// ── 5. the server has to answer venue_books, or none of it works ───────
{
  const py = PREF;
  const i = py.indexOf('@router.get("/api/artist/preferred-venues")');
  ok('the preferred-venues endpoint exists', i > 0);
  const fn = py.slice(i, i + 4000);
  ok('it returns venue_books', /AS venue_books/.test(fn));
  ok('through booking_mode.venue_books_sql, never a bare comparison',
     /venue_books_sql\("v"\)/.test(fn)
     && !/=\s*'venue_books'/.test(fn.replace(/--[^\n]*/g, '')));
}

// ── 6. the cache-busters, or a correct fix is inert ────────────────────
{
  const a = /artist\.book-gigs\.js\?v=(\d+)/.exec(PAGE);
  const b = /artist-availability-bulk\.js\?v=(\d+)/.exec(PAGE);
  ok('artist.book-gigs.js moved', !!a && parseInt(a[1], 10) >= 211, a && a[0]);
  ok('artist-availability-bulk.js moved',
     !!b && parseInt(b[1], 10) >= 4, b && b[0]);
}
