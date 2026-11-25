/* "Take This Offer Back?" has to leave the screen.
 *
 * 2026-11-25, the owner: *"aztec revoked offer, popup was clicked but didnr
 * go away so dont know if it worked?"*, then *"looks like revoke worked, the
 * modal didnt close after pressing button"*. The journal agreed with both
 * halves -- a 200, then a second POST seven seconds later answered 404,
 * because with nothing on screen to say otherwise the venue pressed again.
 *
 * `tests/test_modal_backdrop.py` has the static half: every async handler a
 * gf-modal button can fire must close something. This is the behavioral
 * half, and it exists because the static one has now been fooled twice --
 * once by being file-level, once by not reading `showConfirm`'s positional
 * third argument.
 *
 * What makes it worth the setup: THE REAL `gf-modals.js` RUNS HERE. Every
 * other dialog suite in this repo installs a `showConfirm` stub, and a stub
 * is a second opinion about the contract under test -- the one thing this
 * test must not supply. So the dialog is the real one, the close is the real
 * `_closeOne`, and `the contract still keeps a promise open` below fails if
 * `_buildModal` ever stops behaving the way the fix assumes, which would
 * make every other check here vacuously green.
 *
 * Run: node tests/js/a_revoked_offer_closes_its_dialog.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '../..');
const J = (n) => fs.readFileSync(path.join(ROOT, 'app/static/js', n), 'utf8');
const SRC = J('gig-modal.js');
const GF_MODALS = J('gf-modals.js');
const LINEUP_ROW = J('gf-lineup-row.js');

let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  /* A suite that silently stops running its cases is the failure this file
     is itself a guard against. */
  if (checks < 12) {
    console.log('FAIL  only ' + checks + ' checks ran');
    process.exitCode = 1;
    return;
  }
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});

/* Brace-matched, never a fixed window: a def-to-def slice widens or
   truncates silently (CLAUDE.md). */
function slice(src, anchor) {
  const at = src.indexOf(anchor);
  if (at === -1) throw new Error('no ' + anchor);
  let depth = 0;
  for (let j = src.indexOf('{', at); j < src.length; j++) {
    if (src[j] === '{') depth++;
    else if (src[j] === '}') { depth--; if (!depth) return src.slice(at, j + 1); }
  }
  throw new Error('unbalanced ' + anchor);
}

const MODULE = [
  'let _rosterMount = null;',
  slice(SRC, 'function _R()'),
  slice(SRC, 'window._gmRevokeOffer ='),
  slice(SRC, 'async function _gmRevokeNow'),
].join('\n');

const tick = (ms) => new Promise(r => setTimeout(r, ms === undefined ? 0 : ms));

/* One run. `answer` is what the POST replies; `press` is the button text the
   venue clicks. */
function build(answer) {
  const dom = new JSDOM(
    '<!doctype html><html><body><div id="gigRosterStatus"></div></body></html>',
    { runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  w.eval(GF_MODALS);
  w.eval(LINEUP_ROW);
  const calls = { posts: [], overlayAtPost: null };
  w.fetch = function (url, o) {
    calls.posts.push({ url: url, body: JSON.parse((o || {}).body || '{}') });
    /* Was the confirmation already on its way out when the request went
       out? `_closeOne` marks the overlay and removes it 160ms later, so
       "closing" is the honest question, not "gone". */
    const ov = w.document.querySelector('.gfm-modal-overlay');
    if (calls.overlayAtPost === null) {
      calls.overlayAtPost = !ov ? 'gone'
        : (ov.classList.contains('gfm-modal-closing') ? 'closing' : 'up');
    }
    if (answer.reject) return Promise.reject(new Error(answer.detail));
    return Promise.resolve({
      ok: !!answer.ok,
      json: () => Promise.resolve(answer.body || {}),
    });
  };
  w.eval(MODULE);
  return { w, calls };
}

function buttons(w) {
  return Array.from(w.document.querySelectorAll('.gfm-modal-footer .btn'));
}
function status(w) {
  const el = w.document.getElementById('gigRosterStatus');
  return el ? el.textContent : null;
}

(async () => {
  const TEXT = new JSDOM('<!doctype html><html><body></body></html>',
                         { runScripts: 'outside-only' });
  TEXT.window.eval(LINEUP_ROW);
  const T = TEXT.window.gfLineupRow.TEXT;

  // ── the happy path ─────────────────────────────────────────────────────
  let { w, calls } = build({ ok: true, body: { message: 'Offer withdrawn.' } });
  w._gmRevokeOffer(21, 776, 38, 'Test Artist New');

  const overlay = w.document.querySelector('.gfm-modal-overlay');
  ok('the confirmation opens', !!overlay);
  ok('with the title the row names it by',
     !!overlay && overlay.textContent.indexOf(T.revokeConfirmTitle) !== -1,
     JSON.stringify(T.revokeConfirmTitle));
  ok('and it names the act', !!overlay
     && /Test Artist New/.test(overlay.textContent));
  ok('nothing is sent before the venue answers', calls.posts.length === 0);

  const press = buttons(w).find(b => b.textContent === T.revokeLabel);
  ok('the confirm button is the one the row labels', !!press,
     JSON.stringify(buttons(w).map(b => b.textContent)));
  press.click();
  await tick();
  await tick();

  ok('one POST goes out, to the revoke route', calls.posts.length === 1
     && /\/api\/venues\/21\/lineup\/revoke-offer$/.test(calls.posts[0].url),
     JSON.stringify(calls.posts.map(p => p.url)));
  ok('naming the gig and the act', calls.posts.length === 1
     && calls.posts[0].body.gig_id === 776
     && calls.posts[0].body.artist_id === 38,
     JSON.stringify(calls.posts[0] && calls.posts[0].body));
  ok('and the dialog was ALREADY going when it did',
     calls.overlayAtPost === 'closing' || calls.overlayAtPost === 'gone',
     'overlay was ' + calls.overlayAtPost);

  await tick(220);
  ok('so the screen is clear afterwards',
     !w.document.querySelector('.gfm-modal-overlay'));
  ok('and the panel behind it says what happened',
     /withdrawn/i.test(status(w) || ''), JSON.stringify(status(w)));

  // ── the server refuses ─────────────────────────────────────────────────
  ({ w, calls } = build({ ok: false, body: { detail: 'No offer is out.' } }));
  w._gmRevokeOffer(21, 776, 38, 'Test Artist New');
  buttons(w).find(b => b.textContent === T.revokeLabel).click();
  await tick(); await tick(); await tick(220);
  ok('a refusal also leaves no dialog behind',
     !w.document.querySelector('.gfm-modal-overlay'));
  ok('and the reason is readable, not swallowed',
     /No offer is out/.test(status(w) || ''), JSON.stringify(status(w)));

  // ── the venue changes its mind ─────────────────────────────────────────
  ({ w, calls } = build({ ok: true, body: {} }));
  w._gmRevokeOffer(21, 776, 38, 'Test Artist New');
  const leave = buttons(w).find(b => /Leave It Out/.test(b.textContent));
  ok('the way out is labelled', !!leave,
     JSON.stringify(buttons(w).map(b => b.textContent)));
  leave.click();
  await tick(220);
  ok('cancelling sends nothing', calls.posts.length === 0);
  ok('and closes', !w.document.querySelector('.gfm-modal-overlay'));

  // ── the assumption every check above rests on ──────────────────────────
  ({ w } = build({ ok: true, body: {} }));
  w.showConfirm('Probe', 'Probe', () => Promise.resolve(), null, {});
  buttons(w).find(b => /Confirm/.test(b.textContent)).click();
  await tick(220);
  ok('the contract still keeps a promise-returning handler open',
     !!w.document.querySelector('.gfm-modal-overlay'),
     'if gf-modals ever auto-closes on resolve, every check above is '
     + 'vacuous and this file must be rewritten, not deleted');
})();
