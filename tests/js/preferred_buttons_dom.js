/* Approve / Deny on a preferred-status request, driven for real.
 *
 * 2026-11-20, the owner: *"venue-create-gigs page, Activity Center, not
 * sure Approve/Deny buttons work on artist asking for preferred status."*
 *
 * They did nothing visible. The two near-identical handlers had FOUR silent
 * exits each -- `if (response.ok)` with no else, `artists.find()` not found
 * with no else, a `catch` that only reached the console, and worst of all
 * the approve/deny PUT's own response never being read, so a FAILED
 * approval still deleted the notification and reloaded the list. The
 * request vanished as though it had been handled.
 *
 * The one that actually fired in production is the second: notification
 * 1613 is a `preferred_request` for an artist whose `preferred_artists` row
 * no longer exists, so the lookup came back empty and the button was inert
 * forever with nothing on screen.
 *
 * Run: node tests/js/preferred_buttons_dom.js   (needs jsdom)
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const SRC = path.resolve(__dirname, '../../app/static/js/activity-center.js');

let failed = 0;
const ok = (name, cond, extra) => {
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});

/* One Activity Center, with every outward call recorded. `lookup` is what
   /preferred-artists-with-gigs answers; `putFails` makes the approve/deny
   PUT reject the way `apiPutSafe` does on a non-2xx. */
function build({ lookup, putFails }) {
  const dom = new JSDOM('<div id="ac"></div>', {
    url: 'http://x/app/venue-create-gigs.html?venue_id=1',
    runScripts: 'outside-only',
  });
  const w = dom.window;
  const calls = { puts: [], deletes: [], modals: [], reloads: 0 };

  w.apiGetSafe = async () => lookup;
  w.apiPutSafe = async (url) => {
    calls.puts.push(url);
    if (putFails) throw new Error('You no longer have access to this venue');
    return { ok: true };
  };
  w.fetch = async (url, opts) => {
    if (opts && opts.method === 'DELETE') calls.deletes.push(url);
    // An ARRAY: the constructor kicks off its own `loadNotifications`,
    // which does `notifications.filter(...)`. Returning `{}` made that
    // throw into the console on every case -- noise that would hide a real
    // failure in this suite's own output.
    return { ok: true, json: async () => [] };
  };
  w.showSuccessModal = (t, m) => calls.modals.push(['success', m]);
  w.showErrorModal = (t, m) => calls.modals.push(['error', m]);
  w.showAlert = (m) => calls.modals.push(['other', m]);

  // A top-level `class` declaration creates a global LEXICAL binding, not
  // a property of `window` -- so `w.ActivityCenter` is undefined however
  // the file is loaded. Export it explicitly rather than reaching for it.
  w.eval(fs.readFileSync(SRC, 'utf8')
         + '\n;window.__AC = ActivityCenter;');

  // Stub on the PROTOTYPE, before constructing. The constructor kicks off
  // its own `loadNotifications`, and stubbing the instance afterwards left
  // a race: that await resolved after the seed below and overwrote
  // `notifications` with the empty list, so the happy-path delete
  // intermittently found nothing to delete. A flake in a test for a silent
  // failure is the last thing this suite should have.
  w.__AC.prototype.loadNotifications = async function () { calls.reloads++; };
  w.__AC.prototype.render = function () {};

  const ac = new w.__AC('ac', 1, 'venue');
  calls.reloads = 0;                       // ignore the constructor's own
  ac.notifications = [{
    id: 1613, notification_type: 'preferred_request',
    artist_id: 10, venue_id: 1, message: 'X has requested preferred status',
  }];
  return { ac, calls, w };
}

const PENDING = [{ artist_id: 10, preferred_id: 77,
                   artist_name: 'Test Artist', preferred_status: 'pending' }];

(async () => {
  // ── 1. the request is gone: say so, and clear the dead notification ──
  {
    const { ac, calls } = build({ lookup: [], putFails: false });
    await ac.approvePreferred(10, 1);
    ok('stale request: nothing is approved',
       calls.puts.length === 0, JSON.stringify(calls.puts));
    ok('stale request: the venue is TOLD, not left guessing',
       calls.modals.length === 1, JSON.stringify(calls.modals));
    ok('stale request: the message explains it',
       /no longer open/i.test((calls.modals[0] || [])[1] || ''),
       JSON.stringify(calls.modals[0]));
    ok('stale request: the dead notification is cleared',
       calls.deletes.length === 1 &&
       /\/api\/notifications\/1613$/.test(calls.deletes[0]),
       JSON.stringify(calls.deletes));
  }

  // ── 2. the PUT fails: the request must SURVIVE ───────────────────────
  {
    const { ac, calls } = build({ lookup: PENDING, putFails: true });
    await ac.approvePreferred(10, 1);
    ok('failed approve: the PUT was attempted',
       calls.puts.length === 1 &&
       /\/api\/preferred-artists\/77\/approve$/.test(calls.puts[0]),
       JSON.stringify(calls.puts));
    ok('failed approve: the notification is NOT deleted',
       calls.deletes.length === 0,
       'deleting it made a failed approval look handled: ' +
       JSON.stringify(calls.deletes));
    ok('failed approve: an error is shown',
       (calls.modals[0] || [])[0] === 'error', JSON.stringify(calls.modals));
    ok("failed approve: it carries the backend's own reason",
       /no longer have access/i.test((calls.modals[0] || [])[1] || ''),
       JSON.stringify(calls.modals[0]));
  }

  // ── 3. the happy path still works end to end ─────────────────────────
  {
    const { ac, calls } = build({ lookup: PENDING, putFails: false });
    await ac.approvePreferred(10, 1);
    ok('approve: the right row is approved',
       calls.puts.length === 1 &&
       /\/api\/preferred-artists\/77\/approve$/.test(calls.puts[0]),
       JSON.stringify(calls.puts));
    ok('approve: the notification is cleared',
       calls.deletes.length === 1, JSON.stringify(calls.deletes));
    ok('approve: the list is reloaded',
       calls.reloads === 1, String(calls.reloads));
    ok('approve: success is confirmed by name',
       (calls.modals[0] || [])[0] === 'success' &&
       /Test Artist/.test((calls.modals[0] || [])[1] || ''),
       JSON.stringify(calls.modals[0]));
  }

  // ── 4. deny goes to the deny route, not the approve one ──────────────
  {
    const { ac, calls } = build({ lookup: PENDING, putFails: false });
    await ac.denyPreferred(10, 1);
    ok('deny: hits the deny route',
       calls.puts.length === 1 &&
       /\/api\/preferred-artists\/77\/deny$/.test(calls.puts[0]),
       JSON.stringify(calls.puts));
    ok('deny: confirms the denial, not an approval',
       /denied/i.test((calls.modals[0] || [])[1] || ''),
       JSON.stringify(calls.modals[0]));
  }

  // ── 5. a string id from the DOM still matches an int from the API ────
  {
    const { ac, calls } = build({ lookup: PENDING, putFails: false });
    await ac.approvePreferred('10', '1');
    ok('a string artist id still finds the row',
       calls.puts.length === 1, JSON.stringify(calls.puts));
  }
})();
