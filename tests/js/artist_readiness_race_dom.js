/* The page-load race that emptied the artist's readiness flags.
 *
 * 2026-11-15. `loadArtistPaymentSettings` early-returns on
 * `window._artistAccessDenied`, which the artist page sets TRUE
 * synchronously and clears only when the access-check fetch returns. Firing
 * the loader on a flat 300ms timer meant it usually returned immediately,
 * neither `_artistConnectReady` nor `_artistW9Ready` was ever set, and the
 * Book button then refused to book for a fully set-up artist.
 *
 * Run: node tests/js/artist_readiness_race_dom.js   (needs jsdom)
 */
const fs = require('fs');
const path = require('path');
const { JSDOM, VirtualConsole } = require('jsdom');
const INIT = path.resolve(__dirname, '../../app/static/js/artist-book-gigs-init.js');

let failed = 0;
const ok = (name, cond, extra) => {
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});
const wait = (ms) => new Promise(r => setTimeout(r, ms));

(async () => {
  const errs = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errs.push(String(e.message).split('\n')[0]));
  // The REAL page markup, with its own <script> tags stripped: this file
  // reaches for a long list of elements at top level and throws on the
  // first one missing, so a hand-made fixture tests nothing. Only the file
  // under test is injected afterwards.
  const PAGE = path.resolve(__dirname, '../../app/artist-book-gigs.html');
  const html = fs.readFileSync(PAGE, 'utf8')
    .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, '');
  const dom = new JSDOM(html,
    { url: 'http://x/app/artist-book-gigs.html?artist_id=1',
      runScripts: 'dangerously', virtualConsole: vc });
  const win = dom.window;
  // jsdom has no fetch, and this file calls it at top level inside an IIFE.
  // Without a stub that throw aborts the whole script and the
  // DOMContentLoaded listener under test is never even registered -- which
  // is how the first version of this test "failed" for the wrong reason.
  win.fetch = () => Promise.resolve({
    ok: true, status: 200, json: () => Promise.resolve({}),
    text: () => Promise.resolve(''),
  });
  win.calls = 0;
  win.loadArtistPaymentSettings = () => { win.calls++; };
  win._artistAccessDenied = true;            // as the artist page sets it

  const tag = win.document.createElement('script');
  tag.textContent = fs.readFileSync(INIT, 'utf8');
  win.document.body.appendChild(tag);
  ok('the script loads far enough to register its listener',
     !errs.length, errs.slice(0, 2).join(' | '));
  // No manual dispatch: the document is still parsing when the script is
  // injected, so jsdom fires DOMContentLoaded itself. Dispatching one as
  // well ran the handler twice and the first version of this test read that
  // as the poll misfiring.
  while (win.document.readyState === 'loading') await wait(20);

  await wait(500);
  ok('it does NOT load readiness while access is pending', win.calls === 0,
     'calls=' + win.calls);
  win._artistAccessDenied = false;           // the access check returns
  await wait(400);
  ok('it loads readiness as soon as access is confirmed', win.calls === 1,
     'calls=' + win.calls);
  await wait(400);
  ok('and only once', win.calls === 1, 'calls=' + win.calls);
})();
