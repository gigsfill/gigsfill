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

/* Comments blanked, newlines kept. Both files explain these controls in
   prose directly above them, and several of those explanations quote the
   other surface's labels and sentences by name -- so an unstripped search
   finds the explanation and calls it the code. */
const code = (s) => s.replace(/\/\*[\s\S]*?\*\//g,
                              (m) => m.replace(/[^\n]/g, ' '))
                     .replace(/(^|[^:])\/\/[^\n]*/g, '$1');

const EXPECTED_CHECKS = 38;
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
  /* ONLY THE ANSWER NOT GIVEN. The shape changed twice in one day: the
     owner first sketched two buttons with the chosen one glowing, then,
     counting the gig modal's footer -- *"If artist clicks 'I'm
     Available', just show the 'Can't Play' button, no need for
     'Un-Available'. If they click 'Can't Play', only show the 'I'm
     Available' button... Un-Available and 'Can't Play' are the same
     thing."*

     So the button on screen is the answer you have NOT given, and the
     state you are IN is said in words by the row's note and tint, which
     is what a colour-blind reader needs anyway. */
  const h = build({ 1: 'available-mine' });
  ok('an answered night offers only the other answer',
     /Can’t Play/.test(h) && !/I’m Available/.test(h));
  ok('and says in WORDS which answer it gave',
     /You said you can play/.test(h));
  ok('with no chosen-state button to press back to silence',
     !/✓ I’m Available/.test(h));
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

// ── 3b. THE THREE-STATE CONTROL ────────────────────────────────────────
{
  /* 2026-12-02: *"maybe we have 'I'm Available' and 'Un-Available'
     buttons, both are unclicked by default. When clicked, they glow
     bright so artist can easily see that's what they've chosen."*

     The middle state is the feature. Before `gig_artist_declines` reached
     a screen, "has not answered" and "answered no" were the same thing to
     every venue-facing surface -- which is why a venue kept asking acts
     that had already said no. */
  const h = build({ 1: 'open' });
  ok('an unanswered open night offers BOTH halves',
     /I’m Available/.test(h) && /Can’t Play/.test(h));
  ok('and neither is marked chosen, so there is no default answer',
     !/✓ I’m Available/.test(h) && !/✓ Can’t Play/.test(h));
  ok('the decline half points at the toggle door with 1',
     /_abgAvailBulkNo\(1,1\)/.test(h));
  /* "Can't Play", NOT "Un-Available": that phrase is taken by the gig
     modal's withdraw button, by the owner's own 2026-11-21 decision,
     which `tests/test_gig_modal_buttons.py` pins. Withdrawing a yes
     returns to silence; saying you cannot play is an answer. */
  ok('the bulk list does not reuse the withdraw button’s words',
     !/Un-Available/.test(h), 'two controls now share one name');
}
{
  const dom2 = new JSDOM('<!doctype html><html><body></body></html>',
    { url: 'http://localhost/app/artist-book-gigs.html?artist_id=38',
      runScripts: 'outside-only' });
  const w2 = dom2.window;
  w2.formatTime = (t) => t;
  w2.jsAttr = (v) => JSON.stringify(String(v == null ? '' : v));
  w2.eval(MODAL);
  w2.eval(BULK);
  w2._abgAllGigs = [{ id: 1, venue_id: 400, venue_name: 'The Aztec',
                      venue_books: 1, date: '2099-12-01', start_time: '21:00',
                      end_time: '23:00', pay: 400, status: 'open' }];
  w2._myAvailabilityGigIds = new Set();
  /* THE SET THE WHOLE STATE HANGS ON. Supplied here rather than derived,
     because it is loaded by a separate fetch on the real page -- and a
     test that never populates it would pass against a control that can
     only ever render unlit. */
  w2._myUnavailableGigIds = new Set([1]);
  w2._abgGigClass = () => 'open';
  w2._abgGigHoverTitle = () => '';
  w2._abgAvailBulkOpen(400, 'The Aztec');
  const h = w2.document.getElementById('artistAvailBulkOverlay').innerHTML;
  ok('a declined night offers only the other answer',
     /I’m Available/.test(h) && !/Can’t Play/.test(h));
  ok('and the way to change it declares availability',
     /_abgAvailBulkMark\(1\)/.test(h));
  ok('the row says which answer it gave, in words',
     /You said you cannot play/.test(h));
  /* "Still to answer" has to mean it: the tally counted every open night,
     including the ones already declined -- the same conflation of silence
     and a no, printed as a number. */
  ok('and the tally does not count it as still to answer',
     /0 still to answer/.test(h), h.match(/still to answer/) && 'present');
}

// ── 3c. the gig modal's footer carries it too ──────────────────────────
{
  /* Otherwise an act that opens a single night cannot say no, which
     defeats the tracking the feature exists for. */
  const m = code(MODAL);
  ok('the footer renders a Can’t Play button',
     /id="gmCantPlayBtn"/.test(m));
  ok('whose title comes from the shared speller',
     /gfCantPlayTitle\(/.test(m));
  /* NOT gated on another file. It was, for an afternoon -- and on a night
     the act had already answered, the decline is the footer's ONLY
     availability control, so a stale or missing calendar script left a
     dead end. The write lives in this module now. */
  ok('the write door lives in the module that renders the button',
     /window\.gfSetUnavailable = async function/.test(m));
  ok('so the button is not gated on the calendar script',
     !/typeof window\._abgSetUnavailable === 'function'/.test(m));
  ok('the retired withdraw button is gone from the footer',
     !/id="gmUnavailBtn"/.test(m), 'three availability controls again');
  ok('and an answered night still gets the other answer',
     /return _cantPlay;/.test(m));
  ok('neither surface spells the decline sentence itself',
     !/cannot play this date\. Press again/.test(code(BULK)));
}

// ── 4. one pair of sentences, not two ──────────────────────────────────
{
  const bulk = code(BULK);
  ok('the bulk list spells neither sentence itself',
     !/currently filled/.test(bulk) && !/nothing is booked/i.test(bulk));
  ok('it asks gig-modal.js, which owns the gesture',
     /gfAvailabilityTitle/.test(bulk));
  ok('and gig-modal.js exports it',
     /window\.gfAvailabilityTitle\s*=/.test(code(MODAL)));
  /* The modal's own footer button must read from the same place, or the
     two tooltips drift the moment one is edited. */
  ok('the modal’s footer button reads it too',
     /gfAvailabilityTitle\(/.test(code(MODAL).slice(
       code(MODAL).indexOf('function _availabilityBtn'))));
}

// ── 5. the cache-buster, without which a typeof-guarded fix is inert ──
{
  const m = /artist-availability-bulk\.js\?v=(\d+)/.exec(PAGE);
  ok('the bulk module’s ?v= moved past the version that lacked this',
     !!m && parseInt(m[1], 10) >= 3, m && m[0]);
}
