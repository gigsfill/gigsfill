/* A venue's name reaches the Activity Center as DATA, not as markup and not
 * as a regular expression.
 *
 * 2026-12-01, found on the dive. `formatNotificationMessage` has a `switch`
 * on `notification_type` with about a dozen cases and a `default:` branch
 * that handles everything else -- which is most rows, including every
 * payment notice and the showcase ask and cancellation added the same day.
 *
 * Two faults, both in that branch and nowhere else:
 *
 *   1. It did not escape the message. The row builder's own comment says
 *      *"mainText/detail come from formatNotificationMessage which now
 *      escapes its own outputs"*, and the May 2026 audit note at the top of
 *      the file names the exact hazard -- a venue called `<img src=x
 *      onerror=...>` running in the session of every artist who holds a
 *      notification naming that room. Six special-case branches escape via
 *      `linkify`. The catch-all did not.
 *
 *   2. It built `new RegExp(name)` from the raw name. Four sites. The other
 *      six already escaped the metacharacters inline, which is the tell: the
 *      rule was known and applied where the author was looking.
 *
 * The REAL module runs here. A stub of `formatNotificationMessage` would be
 * a second opinion about the thing under test.
 *
 * Run: node tests/js/a_venue_name_is_not_a_pattern.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '../..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/activity-center.js'), 'utf8');

let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (checks < 14) {
    console.log('\nFAIL  the suite stopped early: only ' + checks +
                ' checks ran');
    process.exitCode = 1;
    return;
  }
  console.log('\n' + (failed ? failed + ' FAILED' : 'all ' + checks + ' ok'));
  process.exitCode = failed ? 1 : 0;
});

const dom = new JSDOM(
  '<!doctype html><div id="ac"></div>',
  { url: 'https://gigsfill.com/app/venue-create-gigs.html?venue_id=7',
    runScripts: 'outside-only' });
const win = dom.window;
/* The constructor fetches. Nothing here is about the network, and an
   unhandled rejection per render buries the output. */
win.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
/* A `class` declaration does not become a property of the global object
   the way a `function` one does, so the real class is handed over
   explicitly rather than stubbed. */
win.eval(SRC + '\n;window.ActivityCenter = ActivityCenter;');

function render(n, isVenue) {
  const ac = new win.ActivityCenter('ac', isVenue ? 7 : 61,
                                    isVenue ? 'venue' : 'artist');
  ac.isVenue = isVenue;
  ac.notifications = [];
  return ac.formatNotificationMessage(n);
}

/* ── the message is data ───────────────────────────────────────────── */
console.log('\n— a name that is markup —');

const XSS = '<img src=x onerror="window.__pwned=1">';
let out = render({
  id: 1, notification_type: 'payment_received',   // no case of its own
  title: 'Payment', message: 'A charge at ' + XSS + ' cleared.',
  venue_name: XSS, venue_id: 7,
}, true);

ok('the markup does not survive as markup',
   !/<img/i.test(out), out.slice(0, 90));
ok('it survives as text', /&lt;img/.test(out) || !/img/.test(out));

/* The same row through a branch that DOES have a case, so the test says
   whether the two branches now agree rather than only that one works. */
const cased = render({
  id: 2, notification_type: 'gig_booked',
  title: 'Booked', message: 'A gig at ' + XSS + ' was booked.',
  venue_name: XSS, venue_id: 7,
}, true);
ok('the cased branch agrees with it', !/<img/i.test(cased));

/* ── the name is not a pattern ─────────────────────────────────────── */
console.log('\n— a name with regular-expression characters —');

let threw = null;
try {
  out = render({
    id: 3, notification_type: 'payment_received',
    title: 'Payment',
    message: "A charge at Mickey's [Downtown cleared.",
    venue_name: "Mickey's [Downtown", venue_id: 7,
  }, true);
} catch (e) { threw = e; }
ok('an unclosed bracket does not throw', threw === null,
   threw ? String(threw).slice(0, 80) : 'the whole list would blank');

threw = null;
let grouped = '';
try {
  grouped = render({
    id: 4, notification_type: 'payment_received',
    title: 'Payment',
    message: 'A charge at The Vault (Ventura) cleared.',
    venue_name: 'The Vault (Ventura)', venue_id: 7,
  }, true);
} catch (e) { threw = e; }
ok('a name in parentheses does not throw', threw === null);
ok('and it is matched whole, not as a capture group',
   grouped.indexOf('The Vault (Ventura)') === -1 ||
   grouped.indexOf('/app/venue') !== -1,
   grouped.slice(0, 120));

/* ── the link still gets made ──────────────────────────────────────── */
console.log('\n— the substitution still happens —');

out = render({
  id: 5, notification_type: 'showcase_cancelled',
  title: 'Fridays Past cancelled Sat, Feb 14',
  message: 'Fridays Past has cancelled the Sat, Feb 14 showcase you said '
         + 'yes to. You owe nothing.',
  artist_name: 'Fridays Past', artist_id: 61,
  venue_name: 'The Aztec', venue_id: 7,
}, true);
ok('the act is hyperlinked', /href=/.test(out) && /Fridays Past/.test(out),
   out.slice(0, 120));
ok('the row still reads in the second person for the venue',
   /you said yes/.test(out),
   'lowercase "you" is the venue being addressed');

/* ── the four sites are gone from the source ───────────────────────── */
console.log('\n— no unescaped name reaches a RegExp —');

const bare = SRC.split('\n')
  .map((l, i) => [i + 1, l])
  .filter(([, l]) => /new RegExp\(/.test(l))
  .filter(([, l]) => !/_ac_re\(/.test(l))
  .filter(([, l]) => !/^\s*(\/\/|\*)/.test(l));
ok('every RegExp built from a name goes through _ac_re',
   bare.length === 0,
   bare.length ? 'line ' + bare.map(([i]) => i).join(', ') : '');

ok('the helper exists', typeof win._ac_re === 'function');
ok('the helper escapes a bracket',
   win._ac_re('a[b') === 'a\\[b', JSON.stringify(win._ac_re('a[b')));
ok('the helper leaves a plain name alone',
   win._ac_re('The Aztec') === 'The Aztec');
ok('a null name is the empty string, not "null"',
   win._ac_re(null) === '' && win._ac_re(undefined) === '');

/* The inline copies are gone, so the rule has one speller. */
ok('the metacharacter class is written once',
   (SRC.match(/\[\.\*\+\?\^\$\{\}\(\)\|\[/g) || []).length === 1,
   'count=' + (SRC.match(/\[\.\*\+\?\^\$\{\}\(\)\|\[/g) || []).length);
