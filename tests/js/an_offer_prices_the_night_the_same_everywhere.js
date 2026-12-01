/* An unpriced offer reads TBD on all three of the artist's surfaces.
 *
 * 2026-12-01, the owner, having clicked "respond to this offer" in the
 * Activity Center and landed on gig 783's Gig Details:
 *
 *     🔒 Pending Offer   17 hours left to book
 *     🎸 7:00 PM – 10:00 PM   $0
 *
 * *"The pay says $0, but it should be TBD."* Both `gigs.pay` and the
 * slot's `gig_slots.pay` were NULL on that night.
 *
 * PAY HAS THREE STATES: NULL is "nobody has priced it", 0 is a night
 * both sides agreed is free, and anything else is a figure. `Number(x)
 * || 0` collapses the first two, and $0 is the worst possible collapse
 * -- it is not a blank, it is a WRONG figure, and the act is being asked
 * to accept an offer on it.
 *
 * WHY THIS SUITE EXISTS RATHER THAN A ONE-LINE FIX. The identical bug
 * was reported on 2026-11-20 -- *"pay everywhere just says tbd instead
 * of dollar amt. this is an understanding between venue and artists"* --
 * and fixed in TWO of the three places an act can read its own offer:
 *
 *   1. the Pending Offers banner      `hold-offers-banner.js`   fixed
 *   2. `/hold/respond/{token}`'s picker  `gigs._hold_slot_picker_page`
 *                                        fixed (uses `gig_pay.pay_text`)
 *   3. the gig modal's Pending Offer panel  `gig-modal.js:_payStr`  MISSED
 *
 * Three surfaces for one question, one of them missed, reported eleven
 * days later -- the same shape CLAUDE.md records for `switchTab`, for
 * the four email renderers' safe-key sets, and for `picked_slot_id`. So
 * the assertion worth having is not "the modal says TBD" but "all three
 * give the SAME answer", which is what fails when the next copy drifts.
 *
 * Run: node tests/js/an_offer_prices_the_night_the_same_everywhere.js
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '../..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');

const EXPECTED_CHECKS = 19;   /* 6 canonical + 7 modal + 2 banner + 3 picker + 1 agreement */
let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('unhandledRejection', (e) => {
  console.log('FAIL  unhandled rejection: ' + (e && e.stack || e));
  process.exit(1);
});
process.on('exit', () => {
  if (checks !== EXPECTED_CHECKS) {
    console.log('\nFAIL  ran ' + checks + ' checks, not ' + EXPECTED_CHECKS);
    process.exitCode = 1;
    return;
  }
  console.log(failed ? `\n${failed} FAILED of ${checks}`
                     : `\nALL PASS (${checks})`);
  process.exitCode = failed ? 1 : 0;
});

/* Slice a JS expression by feeding the engine one more line until it
   parses. Brace matching is defeated by the nested template literals
   these builders are full of, and a fixed window or a slice to the next
   `const` truncates or overshoots silently -- the trap CLAUDE.md records
   as "slice to braces, never to the next definition". */
function exprAt(src, anchor) {
  const start = src.indexOf(anchor);
  if (start < 0) return null;
  const lines = src.slice(start + anchor.length - 1).split('\n');
  let acc = '';
  for (let i = 0; i < 400; i++) {
    if (i >= lines.length) return null;
    acc += (i ? '\n' : '') + lines[i];
    try {
      const fn = new Function('window', 'return (' + acc + ')');
      return fn;
    } catch (e) { /* not a complete expression yet */ }
  }
  return null;
}

/* ── the canonical answer ─────────────────────────────────────────────── */

/* `api-globals.js` is RUN, not sliced. The first draft cut `gfPayText`
   out with a seven-line slice and the slice landed mid-function -- a
   SyntaxError, not a failed assertion, which is the shape that exits
   before the verdict is printed. Running the real file is both more
   robust and a stronger claim: it is the file the browser loads. */
const { JSDOM } = require('jsdom');
const API = read('app/static/js/api-globals.js');
const dom = new JSDOM('<!doctype html><body></body>', {
  runScripts: 'outside-only',
});
dom.window.eval(API);
const gfPayText = dom.window.gfPayText;
const TBD = dom.window.GF_PAY_TBD || 'TBD';

ok('api-globals.js exposes one gfPayText', typeof gfPayText === 'function');
ok('and one TBD string', typeof TBD === 'string' && TBD.length > 0, TBD);
ok('gfPayText: NULL is TBD, not a figure', gfPayText(null) === TBD,
   String(gfPayText(null)));
ok('gfPayText: 0 is a real $0.00 -- a night agreed to be free',
   gfPayText(0) === '$0.00', String(gfPayText(0)));
ok('gfPayText: a figure is the figure', gfPayText(250) === '$250.00',
   String(gfPayText(250)));
ok('gfPayText: undefined and "" are TBD too',
   gfPayText(undefined) === TBD && gfPayText('') === TBD);

/* ── surface 1: the gig modal's Pending Offer panel ───────────────────── */

const MODAL = read('app/static/js/gig-modal.js');
let modalPay = null;
{
  /* `_pay1` and `_payStr` are closures nested inside a render function,
     so they are taken as one TEXT BLOCK between two anchors and
     evaluated together -- not sliced individually. An expression-by-
     expression slice of an arrow function returns the arrow's BODY
     value rather than the function, which is how the first draft of
     this suite reported "could not build" against correct code. */
  const from = MODAL.indexOf('const _pay1 = (v) => (');
  const payStrAt = MODAL.indexOf('const _payStr = (s) => {', from);
  const to = MODAL.indexOf('\n        };', payStrAt);
  ok('gig-modal.js still has both pay formatters, in order',
     from > 0 && payStrAt > from && to > payStrAt);
  if (from > 0 && to > payStrAt) {
    const block = MODAL.slice(from, to + '\n        };'.length);
    ok('and the block is a single parseable unit',
       (() => { try { new Function('window', block + '\nreturn _payStr;');
                      return true; } catch (e) { return false; } })(),
       block.length + ' chars');
    try {
      modalPay = new Function('window', block + '\nreturn _payStr;')(
        { gfPayText: gfPayText, GF_PAY_TBD: TBD });
    } catch (e) { modalPay = null; }
  } else {
    ok('and the block is a single parseable unit', false, 'anchors missing');
  }

  ok('MODAL: an unpriced slot reads TBD, not $0 -- the owner\'s report',
     !!modalPay && modalPay({ pay: null }) === TBD,
     modalPay ? String(modalPay({ pay: null })) : 'could not build');
  ok('MODAL: a free night still reads $0.00',
     !!modalPay && modalPay({ pay: 0 }) === '$0.00',
     modalPay ? String(modalPay({ pay: 0 })) : '-');
  ok('MODAL: a priced slot reads its figure',
     !!modalPay && modalPay({ pay: 250 }) === '$250.00',
     modalPay ? String(modalPay({ pay: 250 })) : '-');
  /* A door deal with no guarantee really IS $0 plus a share, so that one
     branch keeps `|| 0` deliberately. Pinned so a later sweep for
     `|| 0` does not "fix" it into TBD, which would read as the terms
     being unknown when they are fully stated. */
  ok('MODAL: a door deal with no guarantee is $0 + a share, NOT TBD',
     !!modalPay && modalPay({ pay: null, deal_type: 'door', door_pct: 50 })
       === '$0 + 50% door',
     modalPay ? String(modalPay({ pay: null, deal_type: 'door',
                                  door_pct: 50 })) : '-');
  /* The scalar arm is a separate code path and had the same `|| 0`. */
  ok('MODAL: the scalar back-compat arm answers TBD too',
     !!modalPay && modalPay(null) === TBD && modalPay(250) === '$250.00',
     modalPay ? String(modalPay(null)) : '-');
}

/* ── surface 2: the Pending Offers banner ─────────────────────────────── */

const BANNER = read('app/static/js/hold-offers-banner.js');
{
  /* This one was fixed on 11-20 and is the reference the modal was
     brought into line with, so what matters is that it still delegates
     rather than carrying its own arithmetic. */
  ok('BANNER: still defers to gfPayText for the flat case',
     /payStr\s*=\s*\(window\.gfPayText\s*\?\s*window\.gfPayText\(s\.pay\)/
       .test(BANNER));
  ok('BANNER: and its own fallback answers TBD, never 0',
     /s\.pay === null \|\| s\.pay === undefined \? 'TBD'/.test(BANNER));
}

/* ── surface 3: the /hold/respond picker, which is Python ─────────────── */

{
  const GIGS = read('backend/routes/gigs.py');
  const i = GIGS.indexOf('def _hold_slot_picker_page');
  const body = i < 0 ? '' : GIGS.slice(i, i + 4000);
  ok('PICKER: exists', i > 0);
  ok('PICKER: formats through gig_pay.pay_text, the Python three-state one',
     /_gp\.pay_text\(/.test(body));
  /* The exact collapse `gig_pay.pay_text` exists to end. The first
     draft also carried a second, looser pattern that matched the
     comment explaining the fix -- the comments-are-not-code trap. */
  const pickerCode = body.replace(/#[^\n]*/g, '');
  ok('PICKER: and does not collapse an absent figure to 0',
     !/\(\s*s\.get\(["']pay["']\)\s+or\s+0\s*\)/.test(pickerCode));
}

/* ── the point of the suite: the three agree ──────────────────────────── */

{
  /* The two JS surfaces are compared value by value. The Python one
     cannot be called from here, so it is pinned by delegation above --
     `gig_pay.pay_text` is asserted against `gfPayText` in
     `tests/test_pay_says_which_state_it_is.py`, which runs both. */
  const sameAsCanonical = [null, undefined, '', 0, 250, 37.5].every((v) => {
    try { return modalPay({ pay: v }) === gfPayText(v); }
    catch (e) { return false; }
  });
  ok('the modal and the canonical formatter agree on every state',
     sameAsCanonical);
}
