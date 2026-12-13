/* "Not signed in" has to mean they were not signed in.
 *
 * 2026-12-13, the owner, reading the user log: *"i see lots of these
 * entries from other people...concerning that something is wrong? can
 * people get back into their accounts?"* They could -- 107 `auth_bounce`
 * rows ever, 50 of them bots and 11 internal, and 36 of the 46 real ones
 * were followed by a successful login inside 30 minutes. But the rows
 * could not have said so, because EVERY failure in this guard reported
 * `no_session`, which the admin trail prints as "not signed in".
 *
 * So a 502 while the API restarts, and a phone losing signal mid-
 * navigation, were both filed as somebody who was not logged in -- about
 * a session that was very probably fine, since `session_token` is
 * httpOnly and nothing here can clear it.
 *
 * The `timeout` count reading zero was the same artifact rather than good
 * news: `_ctrl.abort()` fires at 10s and `_guard_timeout` at 12s, so the
 * abort always won and its rejection was labelled `no_session`. A hung
 * request could not be reported as one. That is the case this file cares
 * most about, because it is the one that looked like evidence.
 *
 * Behavior is deliberately NOT under test here beyond one assertion: every
 * arm must still redirect. The pre-paint script hides <html>, so a failure
 * that does not navigate is a blank screen.
 *
 * Run: node tests/js/a_bounce_says_why_it_bounced.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM, VirtualConsole } = require('jsdom');

const ROOT = path.resolve(__dirname, '../..');
const SRC = fs.readFileSync(path.join(ROOT, 'app/static/js/auth.guard.js'), 'utf8');
const PAGES = fs.readdirSync(path.join(ROOT, 'app'))
  .filter(f => f.endsWith('.html'))
  .map(f => [f, fs.readFileSync(path.join(ROOT, 'app', f), 'utf8')])
  .filter(([, html]) => /auth\.guard\.js\?v=/.test(html));

let failed = 0, checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (checks < 18) {
    console.log('FAIL  only ' + checks + ' checks ran');
    process.exitCode = 1;
    return;
  }
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});

const quiet = new VirtualConsole();   // jsdom has no navigation; that is fine

/* `answer` decides how /api/me behaves. Returns the beacons the guard
   sent and where it tried to go. */
function run(answer) {
  const dom = new JSDOM('<!doctype html><html><body></body></html>', {
    runScripts: 'outside-only',
    pretendToBeVisual: true,
    url: 'https://x.test/app/user-profile.html',
    virtualConsole: quiet,
  });
  const w = dom.window;
  const beacons = [];
  /* Captured as the raw string rather than a real Blob: reading one back
     is async, and the guard is fire-and-forget by design. */
  w.Blob = function (parts) { this.body = parts[0]; };
  Object.defineProperty(w.navigator, 'sendBeacon', {
    configurable: true,
    value: function (url, blob) {
      try { beacons.push(JSON.parse(blob.body)); } catch (_) {}
      return true;
    },
  });
  w.fetch = function () {
    if (answer.reject) {
      const e = new Error(answer.reject);
      e.name = answer.reject;
      return Promise.reject(e);
    }
    return Promise.resolve({
      ok: answer.status === 200,
      status: answer.status,
      json: () => answer.badBody
        ? Promise.reject(new Error('bad json'))
        : Promise.resolve(answer.user),
    });
  };
  w.eval(SRC);
  return { w, dom, beacons };
}

const settle = () => new Promise(r => setTimeout(r, 50));

(async () => {
  const cases = [
    ['a real 401 is the only thing that means not signed in',
     { status: 401 }, 'no_session'],
    ['a 403 counts as that too', { status: 403 }, 'no_session'],
    ['a 502 while the API restarts is a SERVER error, not a sign-out',
     { status: 502 }, 'server_502'],
    ['a 500 likewise', { status: 500 }, 'server_500'],
    ['a request that never reached the server is a network failure',
     { reject: 'TypeError' }, 'network'],
    ['and the 10s abort is a TIMEOUT -- the case that read as evidence',
     { reject: 'AbortError' }, 'timeout'],
    ['a 200 with an unreadable body blames the payload',
     { status: 200, badBody: true }, 'bad_payload'],
    ['a 200 with no user in it, likewise',
     { status: 200, user: {} }, 'bad_payload'],
    ['an unverified account still says so',
     { status: 200, user: { id: 7, email_verified: 0 } }, 'unverified'],
  ];

  for (const [name, answer, want] of cases) {
    const { dom, beacons } = run(answer);
    await settle();
    const got = beacons.length === 1 ? beacons[0].event_data.why : null;
    ok(name, got === want, JSON.stringify({ got: got, want: want }));
    dom.window.close();
  }

  // Every arm still reports, and still as an auth_bounce.
  {
    const { dom, beacons } = run({ status: 502 });
    await settle();
    ok('the event type is unchanged',
       beacons.length === 1 && beacons[0].event_type === 'auth_bounce');
    ok('and it still names where it sent them',
       beacons.length === 1 && beacons[0].event_data.to === 'login');
    ok('and the page they were trying to open',
       beacons.length === 1 && beacons[0].event_data.from === 'user-profile.html',
       JSON.stringify(beacons[0] && beacons[0].event_data));
    dom.window.close();
  }

  // The one case that must NOT report.
  {
    const { dom, w, beacons } = run({ status: 200, user: { id: 7, email_verified: 1 } });
    await settle();
    ok('a good session reports nothing at all', beacons.length === 0,
       JSON.stringify(beacons));
    ok('and the page is made visible',
       w.document.documentElement.style.visibility === 'visible');
    dom.window.close();
  }

  // ── the inert cookie clearing ──────────────────────────────────────────
  {
    const code = SRC.replace(/\/\*[\s\S]*?\*\//g, '')
                    .split('\n').filter(l => !/^\s*\/\//.test(l)).join('\n');
    ok('nothing here writes document.cookie',
       !/document\.cookie\s*=/.test(code),
       'session_token is httpOnly and no user_id cookie is ever set, so '
       + 'both deletions were inert and read as load-bearing');
    /* Presence half: an absence assertion is worthless if the search broke. */
    ok('the sweep can still see real code in that file',
       code.indexOf('__gfAuthBounce') !== -1);
  }

  // ── a fix nobody receives is not a fix ─────────────────────────────────
  {
    ok('every page that loads the guard was found', PAGES.length >= 13,
       String(PAGES.length));
    const stale = PAGES
      .map(([f, html]) => [f, (html.match(/auth\.guard\.js\?v=(\d+)/) || [])[1]])
      .filter(([, v]) => !v || parseInt(v, 10) < 6);
    ok('and all of them carry a bumped cache-buster', stale.length === 0,
       JSON.stringify(stale));
  }
})();
