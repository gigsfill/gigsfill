/* The REAL `jsAttr` out of security.js, round-tripped the way a browser
 * does it: the attribute's HTML entities are decoded BEFORE the JS inside
 * it is parsed.
 *
 * This is why `esc()` alone is wrong, and quiet about it. It turns `'` into
 * `&#39;`, which decodes back to a bare apostrophe and closes the
 * single-quoted JS string -- so a venue called "Joe's Bar" gave a
 * SyntaxError and a button that silently did nothing. security.js calls
 * this *"the recurring XSS sink across the codebase"*; the availability
 * handlers added 2026-11-21 walked straight into it, and the first fix
 * added three LOCAL copies of the escaper, which is the other mistake
 * CLAUDE.md warns about.
 *
 * Both halves asserted here: `jsAttr` survives the round trip, and bare
 * `esc()` does NOT -- or this file would stop distinguishing them.
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const ROOT = path.resolve(__dirname, '..', '..');

// Load the real file, globals and all.
const ctx = { window: {} };
vm.createContext(ctx);
vm.runInContext(
  fs.readFileSync(path.join(ROOT, 'app/static/js/security.js'), 'utf8'), ctx);
const jsAttr = ctx.window.jsAttr;
const esc = ctx.window.esc;
if (typeof jsAttr !== 'function') {
  console.log('FAIL security.js no longer exports jsAttr');
  process.exit(1);
}

// What a browser does to an attribute value before the JS in it is parsed.
function htmlUnescape(s) {
  return s.replace(/&quot;/g, '"').replace(/&#39;/g, "'")
          .replace(/&#96;/g, '`').replace(/&lt;/g, '<')
          .replace(/&gt;/g, '>').replace(/&amp;/g, '&');
}

const NAMES = [
  "Joe's Bar",                      // the one that was broken
  'The "Spot"',
  "O'Malley\\'s",
  'A & B <Pub>',
  'back\\slash',
  'plain name',
  'it\'s a "mix" & more',
  "');alert(1);//",                 // the injection the sink allowed
  'tab\there',
];

let failures = 0;

// 1. jsAttr round-trips. It emits its OWN quotes, so the token is evaluated
//    as written -- no surrounding `'...'`.
for (const n of NAMES) {
  const token = htmlUnescape(jsAttr(n));
  let got;
  try { got = vm.runInNewContext('(' + token + ')'); }
  catch (e) { got = '<<SyntaxError: ' + e.message + '>>'; }
  if (got !== n) {
    console.log('FAIL jsAttr ' + JSON.stringify(n) + ' -> ' + JSON.stringify(got));
    failures++;
  }
}

// 2. ...and the sink it replaces really is broken, so (1) means something.
const bareBroken = NAMES.some(n => {
  try { return vm.runInNewContext("'" + htmlUnescape(esc(n)) + "'") !== n; }
  catch (e) { return true; }
});
if (!bareBroken) {
  console.log('FAIL bare esc() passes the same round trip, so this test '
              + 'does not distinguish the two');
  failures++;
}

// 3. The three availability handlers use it, as the whole token.
/* `window._gmUnmarkAvailable(` is NOT on this list any more, and that is
   a removal rather than a gap. It was the gig modal footer's "Mark as
   Un-Available" button, retired on 2026-12-02 when the owner collapsed
   the two controls -- *"Un-Available and 'Can't Play' are the same
   thing"* -- so the footer now shows only the answer not yet given and no
   longer builds an inline handler carrying a venue name.

   The FUNCTION still exists and still has live callers
   (`artist-booked-gigs-modal.js`, `artist-availability-bulk.js`), but
   neither interpolates a venue name into an attribute, which is the only
   thing this file is about. Listing a call that no inline handler makes
   fails here forever and says nothing about escaping. */
const SITES = [
  ['app/static/js/gig-modal.js', 'window._abgAvailBulkOpen('],
  ['app/static/js/artist-booked-gigs-modal.js', 'window._artistBookedGigsUnavail('],
  ['app/static/js/artist-availability-bulk.js', 'window._abgAvailBulkOpen('],
];
for (const [rel, call] of SITES) {
  const src = fs.readFileSync(path.join(ROOT, rel), 'utf8');
  // The call site inside an inline handler, not the one in a comment.
  const lines = src.split('\n').filter(
    l => l.includes(call) && l.includes('onclick='));
  if (!lines.length) {
    console.log('FAIL ' + rel + ': no inline handler calls ' + call);
    failures++;
    continue;
  }
  for (const l of lines) {
    if (!l.includes('jsAttr(')) {
      console.log('FAIL ' + rel + ': ' + call + ' passes an argument without '
                  + 'jsAttr -- ' + l.trim().slice(0, 120));
      failures++;
    }
    if (/'\$\{\s*jsAttr\(/.test(l)) {
      console.log('FAIL ' + rel + ': jsAttr wrapped in extra quotes -- it '
                  + 'emits its own');
      failures++;
    }
  }
}

if (failures) { console.log('FAILURES: ' + failures); process.exit(1); }
console.log('OK: jsAttr round-trips ' + NAMES.length + ' names; '
            + SITES.length + ' handler sites use it');
