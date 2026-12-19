/* An unverified artist pressing Book must not read `EMAIL_NOT_VERIFIED`.
 *
 * `main.py`'s EmailVerificationMiddleware answers a WRITE from an unverified
 * session with
 *
 *     403 {"detail": "EMAIL_NOT_VERIFIED", "message": "Please verify ..."}
 *
 * and every error reader in this tree prefers `detail` when it is a string --
 * correctly, for every other refusal -- so the sibling `message`, written to
 * be read by a person, reached nobody. `api-globals.js` has intercepted the
 * code since 2026-08-15 and bounces to `/app/verify-email.html`. `api.js`,
 * the ES-module helper `artist.book-gigs.js` books slots through, did not:
 * it is the calendar's main write path, and `email-verify-banner.js` lives
 * on `user-profile.html` alone, so nothing on the calendar explained it.
 * Three real artists are unverified today, each emailed the weekly digest.
 *
 * Why behavioral and not a grep: the bounce is the fix. A source assertion
 * passes on a `_bounceIfUnverified` that is defined and never called, which
 * is the inert-fix shape this repo keeps shipping -- so THE REAL api.js RUNS
 * HERE, with a stubbed `fetch` and a `location` whose assignment is
 * recorded. The module is ESM and this harness is CJS, so `export` is
 * stripped and the file is evaluated in a `vm` context; nothing else about
 * it is altered.
 *
 * Run: node tests/js/an_unverified_write_lands_on_the_verify_wall.js
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ROOT = path.resolve(__dirname, '../..');
const J = (n) => fs.readFileSync(path.join(ROOT, 'app/static/js', n), 'utf8');

let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (checks < 12) {
    console.log(`\nFAIL  only ${checks} checks ran — the suite stopped early`);
    process.exitCode = 1;
    return;
  }
  console.log(failed ? `\n${failed} FAILED` : '\nall ok');
  process.exitCode = failed ? 1 : 0;
});

/* ── load the real module ───────────────────────────────────────────────── */

function loadApi(nav) {
  const src = J('api.js').replace(/^export /gm, '');
  const sandbox = {
    window: { location: nav },
    console,
    Response,
    URLSearchParams,
    encodeURIComponent,
    setTimeout,
    clearTimeout,
    JSON,
    fetch: null,            // each case installs its own
  };
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(
    src + '\n;globalThis.__api = { apiGet, apiPost, apiPut, apiDelete };',
    sandbox, { filename: 'api.js' });
  return sandbox;
}

function jsonRes(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

/** A location object that records where the page was sent. */
function fakeLocation() {
  return {
    pathname: '/app/artist-book-gigs.html',
    search: '?artist_id=21',
    hash: '#messages',
    href: '',
  };
}

/* ── the bounce ─────────────────────────────────────────────────────────── */

const VERB_BODY = { detail: 'EMAIL_NOT_VERIFIED', message: 'Please verify your email address to continue.' };

(async () => {
  for (const verb of ['apiGet', 'apiPost', 'apiPut', 'apiDelete']) {
    const nav = fakeLocation();
    const box = loadApi(nav);
    box.fetch = async () => jsonRes(403, VERB_BODY);
    let threw = null;
    try {
      await box.__api[verb]('/api/gigs/1/slots/2/book', {});
    } catch (e) {
      threw = e;
    }
    ok(`${verb} sends an unverified session to the verify wall`,
       nav.href.startsWith('/app/verify-email.html?redirect='),
       nav.href || '(no navigation)');
    // NOT `instanceof Error`: the module runs in its own `vm` realm, so the
    // Error it throws is that realm's constructor and the check is false
    // across the boundary however correct the code is. A cross-realm
    // `instanceof` is a harness artifact wearing a failure.
    ok(`${verb} still rejects, so no caller treats it as success`,
       !!threw && threw.message === 'EMAIL_NOT_VERIFIED', threw && threw.message);
  }

  /* The redirect has to come back to where the person was, or the wall is a
     dead end -- path, query AND hash, which is what auth.guard.js carries. */
  {
    const nav = fakeLocation();
    const box = loadApi(nav);
    box.fetch = async () => jsonRes(403, VERB_BODY);
    try { await box.__api.apiPost('/x', {}); } catch (_) {}
    const back = decodeURIComponent((nav.href.split('redirect=')[1] || ''));
    ok('the redirect carries path, query and hash',
       back === '/app/artist-book-gigs.html?artist_id=21#messages', back);
  }

  /* An ORDINARY 403 must behave exactly as before: no navigation, and the
     server's own sentence surfaced. A bounce that swallows every refusal is
     worse than the bug it fixes. */
  {
    const nav = fakeLocation();
    const box = loadApi(nav);
    box.fetch = async () => jsonRes(403, { detail: 'This gig is already booked.' });
    let msg = null;
    try { await box.__api.apiPost('/x', {}); } catch (e) { msg = e.message; }
    ok('an ordinary 403 does not navigate', nav.href === '', nav.href);
    ok('an ordinary 403 still surfaces the server sentence',
       msg === 'This gig is already booked.', msg);
  }

  /* And a success must not touch location either. */
  {
    const nav = fakeLocation();
    const box = loadApi(nav);
    box.fetch = async () => jsonRes(200, { ok: true });
    const out = await box.__api.apiPost('/x', {});
    ok('a 200 is returned untouched', out && out.ok === true);
    ok('a 200 does not navigate', nav.href === '', nav.href);
  }

  /* The two helpers must agree. This file's own header says a caller moving
     between them "must not find one of them silently poorer", and that is
     exactly how this defect survived: one of two was fixed. */
  {
    const a = J('api.js');
    const g = J('api-globals.js');
    for (const [name, src] of [['api.js', a], ['api-globals.js', g]]) {
      ok(`${name} intercepts the code`, src.includes("'EMAIL_NOT_VERIFIED'"));
      ok(`${name} bounces to the verify wall`,
         src.includes('/app/verify-email.html?redirect='));
    }
  }

  /* The wall must be somewhere the person can act, or the bounce just moves
     the dead end. */
  {
    const html = fs.readFileSync(path.join(ROOT, 'app/verify-email.html'), 'utf8');
    ok('verify-email.html offers a resend',
       html.includes('/api/resend-verification-email'));
    ok('and reads the refusal rather than printing "failed"',
       html.includes('gfErrText'));
    ok('and loads the reader it calls',
       html.includes('gf-error-text.js'));
  }
})();
