/* The way back into an account has to say something.
 *
 * 2026-12-13: a real artist (user 38) hit the sign-in screen repeatedly over
 * two weeks with ZERO failed login attempts and no password reset ever
 * requested -- he never submitted anything. That prompted a read of the one
 * door back in, and it had this in it.
 *
 * `modals.js` wires every footer button as `onClick(); closeModal();`, so a
 * handler fired from a dialog is running INSIDE the call stack that is
 * already closing that dialog. `sendPasswordReset`'s empty-email branch runs
 * entirely before its first `await`, so its `showError` built an alert,
 * `_renderModal` removed the dialog and appended the alert in its place --
 * and the caller's `closeModal()`, running next, found the alert, because the
 * alert was now the dynamic modal, and closed THAT. Press Send Reset Link
 * with an empty box and the explanation flashed and vanished.
 *
 * Same family as the gf-modals rule in CLAUDE.md ("closeAllModals after a
 * showAlert drains the whole stack, including the alert just opened"), and
 * the same failure this tree has shipped twice: the user presses again
 * because nothing visibly happened.
 *
 * THE REAL `modals.js` RUNS HERE. A `showError` stub would be a second
 * opinion about the contract under test, which is exactly the thing that
 * must not be supplied -- the bug IS the contract. `the dialog still closes
 * itself` below fails if `_renderModal` ever stops auto-closing, which would
 * make every other case here vacuously green.
 *
 * Run: node tests/js/a_reset_dialog_keeps_its_own_alert.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '../..');
const SRC = fs.readFileSync(path.join(ROOT, 'app/static/js/index-init.js'), 'utf8');
const MODALS = fs.readFileSync(path.join(ROOT, 'app/static/js/modals.js'), 'utf8');
const INDEX = fs.readFileSync(path.join(ROOT, 'app/index.html'), 'utf8');

let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (checks < 16) {
    console.log('FAIL  only ' + checks + ' checks ran');
    process.exitCode = 1;
    return;
  }
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});

/* Brace-matched, never a fixed window (CLAUDE.md). */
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

/* The absence check below would otherwise match the comment that EXPLAINS
   the fix -- this repo's standing trap, hit twice before. */
function stripComments(src) {
  return src.replace(/\/\*[\s\S]*?\*\//g, '')
            .split('\n').filter(l => !/^\s*\/\//.test(l)).join('\n');
}

const MODULE = [
  slice(SRC, 'function _afterClose'),
  slice(SRC, 'function showForgotPasswordModal'),
  slice(SRC, 'async function sendPasswordReset'),
].join('\n');

const tick = (ms) => new Promise(r => setTimeout(r, ms === undefined ? 0 : ms));

function build(answer) {
  const dom = new JSDOM('<!doctype html><html><body></body></html>',
                        { runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  w.eval(MODALS);
  const calls = { posts: [] };
  w.fetch = function (url, o) {
    calls.posts.push({ url: url, body: JSON.parse((o || {}).body || '{}') });
    if (answer && answer.reject) return Promise.reject(new Error('network'));
    return Promise.resolve({ ok: true, json: () => Promise.resolve({ ok: true }) });
  };
  w.eval(MODULE);
  return { w, calls };
}

const dialog = (w) => w.document.querySelector('.modal-overlay[data-legacy-modal]');
const dialogText = (w) => { const d = dialog(w); return d ? d.textContent : null; };
const press = (w, label) => {
  const b = Array.from(w.document.querySelectorAll('.modal-footer .btn'))
    .find(x => x.textContent === label);
  if (!b) throw new Error('no button ' + label + ' in ' +
    JSON.stringify(Array.from(w.document.querySelectorAll('.modal-footer .btn'))
      .map(x => x.textContent)));
  b.click();
  return b;
};

(async () => {
  // ── the contract this fix is built on ──────────────────────────────────
  // If this stops holding, every case below passes for the wrong reason.
  {
    const { w } = build({});
    let ranInside = null;
    w.showModalHTML('T', '<p>x</p>', [
      { text: 'Go', primary: true, onClick: () => { ranInside = !!dialog(w); } },
    ]);
    ok('a dialog opens', !!dialog(w));
    press(w, 'Go');
    ok('the handler runs while its own dialog is still up', ranInside === true);
    await tick(260);
    ok('the dialog still closes itself after the handler',
       !dialog(w), 'if this fails, _renderModal stopped auto-closing');
  }

  // ── the bug: an empty box must still be explained ──────────────────────
  {
    const { w, calls } = build({});
    w.showForgotPasswordModal();
    ok('the reset dialog opens', !!dialog(w));
    press(w, 'Send Reset Link');
    await tick(300);
    const t = dialogText(w);
    ok('an empty email leaves an alert ON SCREEN', !!t,
       'this is the regression: it used to flash and vanish');
    ok('and the alert says what to do',
       !!t && /enter your email/i.test(t), JSON.stringify(t));
    ok('nothing was sent', calls.posts.length === 0);
  }

  // ── the ordinary path ──────────────────────────────────────────────────
  {
    const { w, calls } = build({});
    w.showForgotPasswordModal();
    w.document.getElementById('resetEmail').value = '  Someone@Example.com  ';
    press(w, 'Send Reset Link');
    await tick(300);
    ok('exactly one request goes out', calls.posts.length === 1,
       JSON.stringify(calls.posts));
    ok('to the reset route',
       calls.posts.length === 1 && calls.posts[0].url === '/api/forgot-password');
    ok('carrying the trimmed address',
       calls.posts.length === 1 && calls.posts[0].body.email === 'Someone@Example.com',
       JSON.stringify(calls.posts[0] && calls.posts[0].body));
    const t = dialogText(w);
    ok('and the confirmation is left on screen', !!t);
    ok('saying a link has been sent if the account exists',
       !!t && /reset link has been sent/i.test(t), JSON.stringify(t));
  }

  // ── a failed send must not vanish either ───────────────────────────────
  {
    const { w } = build({ reject: true });
    w.showForgotPasswordModal();
    w.document.getElementById('resetEmail').value = 'a@b.com';
    press(w, 'Send Reset Link');
    await tick(300);
    const t = dialogText(w);
    ok('a network failure leaves an alert on screen', !!t);
    ok('telling them to try again',
       !!t && /try again/i.test(t), JSON.stringify(t));
  }

  // ── the id that was never there ────────────────────────────────────────
  {
    const clean = stripComments(SRC);
    ok('index-init.js no longer reaches for #modalOverlay',
       clean.indexOf('#modalOverlay') === -1,
       'the dynamic modal is .modal-overlay[data-legacy-modal]');
    ok('and the page it ships with really has no such id',
       INDEX.indexOf('modalOverlay') === -1);
    /* Presence half: four absence assertions are vacuous if the search
       itself breaks. */
    ok('the sweep can still see a real id in that file',
       clean.indexOf('resetEmail') !== -1);
  }

  // ── a fix nobody receives is not a fix ─────────────────────────────────
  {
    const m = INDEX.match(/index-init\.js\?v=(\d+)/);
    ok('index.html carries a cache-buster for it', !!m);
    ok('and it moved past the version that shipped the bug',
       !!m && parseInt(m[1], 10) >= 11, m && m[1]);
  }
})();
