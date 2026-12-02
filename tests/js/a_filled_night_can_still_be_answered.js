/**
 * The bulk list asks about a filled night too, and says why.
 *
 * 2026-12-02, the owner, in the "Mark Available Dates" list: *"the booked
 * gig on the right says 'Filled', we should still see the 'I'm Available'
 * button here also. So, put this after the 'Filled' icon, so user can see
 * this gig is filled, but can still mark it as Available for them
 * too...while we're here, add hover text for 'I'm Available' and
 * different text for 'I'm Available' after the 'Filled' icon that says
 * 'This Gig is currently filled, but if you can play too, mark it so the
 * Venue knows if there is a cancellation or change.'"*
 *
 * Same request as the gig modal's, one surface along: at a hand-booking
 * venue a booked night still takes availability -- `join_waitlist`'s own
 * `venue_books` branch says *"availability is the point here, so the
 * booked/open distinction does not apply"* -- and the list was showing a
 * dead chip where the one useful control belongs.
 *
 * ONE PAIR OF SENTENCES, read from `gig-modal.js`. Both surfaces offer
 * the same gesture, and the modal's footer button already had to grow a
 * full-night tooltip the same day; a second copy here is how two screens
 * come to describe one button differently, which is most of what
 * CLAUDE.md is a list of. So the text lives with the function that owns
 * the gesture (`_availabilityBtn`, `_gmMarkAvailable`) and this file
 * holds none of it.
 *
 * NOT EVERY non-open state gets the button. `started` means the night is
 * underway or over, and `pending-venue-approval` / `waitlisted-mine` are
 * this act's own pending states -- answering "I'm available" to any of
 * them is either nonsense or a second answer to a question already
 * answered. The arm that gets it is the one the owner is looking at:
 * somebody else holds the night.
 *
 * Run: node tests/js/a_filled_night_can_still_be_answered.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');
const BULK = read('app/static/js/artist-availability-bulk.js');
const MODAL = read('app/static/js/gig-modal.js');
const PAGE = read('app/artist-book-gigs.html');

const EXPECTED_CHECKS = 21;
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

/* The real list, rendered through its real opener. `_abgAllGigs` and
   `_abgGigClass` are the calendar's own, which is the point of this
   module -- it re-derives no eligibility of its own -- so the harness
   supplies a class per gig id rather than a second copy of the rules. */
function build(classes) {
  const dom = new JSDOM(
    '<!doctype html><html><body></body></html>',
    { url: 'http://localhost/app/artist-book-gigs.html?artist_id=38',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  w.formatTime = (t) => t;
  w.jsAttr = (v) => JSON.stringify(String(v == null ? '' : v));
  w.eval(MODAL);
  w.eval(BULK);
  w._abgAllGigs = Object.keys(classes).map((id, i) => ({
    id: parseInt(id, 10), venue_id: 400, venue_name: 'The Aztec',
    venue_books: 1, date: '2099-12-0' + (i + 1), start_time: '21:00',
    end_time: '23:00', pay: 400, status: 'open',
  }));
  w._myAvailabilityGigIds = new Set();
  w._abgGigClass = (g) => classes[String(g.id)] || 'open';
  w._abgGigHoverTitle = () => 'why';
  w._abgAvailBulkOpen(400, 'The Aztec');
  return w.document.getElementById('artistAvailBulkOverlay').innerHTML;
}

/* The rows, in render order (the list sorts by date, and the harness
   dates each gig in id order). Split on the row container rather than
   searched by date, because the row prints `fmtDate`'s output and not
   the YMD it was built from -- an anchor on '2099-12-01' finds nothing
   and the helper then throws instead of reporting a failure. */
const ROW_OPEN = '<div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap;';
function rows(html) {
  const parts = html.split(ROW_OPEN).slice(1);
  if (!parts.length) throw new Error('no rows rendered at all');
  return parts.map((s) => ROW_OPEN + s);
}

// ── 1. the row the owner is looking at ─────────────────────────────────
{
  const h = build({ 1: 'booked-other' });
  ok('the Filled chip is still there, so the state is visible',
     /Filled/.test(h));
  ok('and the answer is offered as well', /I’m Available/.test(h));
  ok('through the same mark handler the open rows use',
     /_abgAvailBulkMark\(1\)/.test(h));
  /* AFTER the chip, as asked -- the chip says what the night IS and the
     button is what you may do about it. */
  const row = rows(h)[0];
  ok('the chip comes first in document order',
     row.indexOf('Filled') < row.indexOf('I’m Available'),
     row.indexOf('Filled') + ' vs ' + row.indexOf('I’m Available'));
}

// ── 2. the two hover texts ─────────────────────────────────────────────
{
  const h = build({ 1: 'booked-other', 2: 'open' });
  const [filled, open] = rows(h);
  ok('the filled row explains what answering is FOR',
     /cancellation or change/.test(filled), filled.slice(0, 80));
  ok('and says the night is currently filled',
     /currently filled/.test(filled));
  ok('the open row has a hover text too, which it had none of before',
     /title="[^"]+"/.test(open.replace(/title="Take back[^"]*"/, '')));
  ok('and it is NOT the filled one',
     !/currently filled/.test(open));
  ok('the open one says nothing is booked by answering',
     /nothing is booked/i.test(open), open.slice(0, 200));
}

// ── 3. the states that must NOT grow the button ────────────────────────
{
  const h = build({ 1: 'started' });
  ok('a night already underway or over is not answerable',
     !/I’m Available/.test(h));
  ok('and still reads as Filled rather than vanishing', /Filled/.test(h));
}
{
  const h = build({ 1: 'pending-venue-approval' });
  ok('this act’s own pending request is not re-answered',
     !/I’m Available/.test(h));
}
{
  const h = build({ 1: 'available-mine' });
  ok('an answered night offers the way OUT, not the answer again',
     /Un-Available/.test(h) && !/I’m Available/.test(h));
}
{
  const h = build({ 1: 'booked-mine' });
  ok('a night this act is booked on says so',
     /You’re booked/.test(h));
  ok('and is not asked about', !/I’m Available/.test(h));
}
{
  const h = build({ 1: 'blocked' });
  ok('a night not open to this act is unchanged',
     /Not open to you/.test(h) && !/I’m Available/.test(h));
}

// ── 4. one pair of sentences, not two ──────────────────────────────────
{
  const strip = (s) => s.replace(/\/\*[\s\S]*?\*\//g,
                                 (m) => m.replace(/[^\n]/g, ' '))
                        .replace(/(^|[^:])\/\/[^\n]*/g, '$1');
  const bulk = strip(BULK);
  ok('the bulk list spells neither sentence itself',
     !/currently filled/.test(bulk) && !/nothing is booked/i.test(bulk));
  ok('it asks gig-modal.js, which owns the gesture',
     /gfAvailabilityTitle/.test(bulk));
  ok('and gig-modal.js exports it',
     /window\.gfAvailabilityTitle\s*=/.test(strip(MODAL)));
  /* The modal's own footer button must read from the same place, or the
     two tooltips drift the moment one is edited. */
  ok('the modal’s footer button reads it too',
     /gfAvailabilityTitle\(/.test(strip(MODAL).slice(
       strip(MODAL).indexOf('function _availabilityBtn'))));
}

// ── 5. the cache-buster, without which a typeof-guarded fix is inert ──
{
  const m = /artist-availability-bulk\.js\?v=(\d+)/.exec(PAGE);
  ok('the bulk module’s ?v= moved past the version that lacked this',
     !!m && parseInt(m[1], 10) >= 3, m && m[0]);
}
