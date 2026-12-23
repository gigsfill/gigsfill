/* A figure typed into a money box has to come back as money.
 *
 * 2026-12-23, the owner, testing the PRO licensing panel: *"the annual fee
 * text box, make it auto enter a correct number. i just put 100 in and it
 * kept it. have it auto make it 100.00."*
 *
 * `gfBindMoneyInput` was already on those boxes, so this is not a missing
 * binding -- `gfMoneyBlur`'s DEFAULT is to keep the precision that was
 * typed, which is deliberate for a pay field (forcing cents onto a round
 * number there reads as the box rewriting what you entered) and wrong for
 * an annual fee copied off an invoice. So the field OPTS IN with
 * `{fixed: 2}` / `data-gf-money-fixed="2"` rather than the default moving
 * under every pay box on the calendar.
 *
 *   node tests/js/an_annual_fee_is_dollars_and_cents.js
 *
 * TWO HALVES, and the first is the one that matters more. The default must
 * still keep what was typed: a change there is invisible here and visible
 * on every slot-pay box in the tree, so a mutation making the formatter
 * unconditional has to go RED. The second half runs the panel's own
 * `_renderRows` in jsdom rather than asserting the string `{ fixed: 2 }`
 * appears in the source -- an option that is passed and ignored, or a call
 * that never runs, reads identically to a working one in a grep.
 *
 * NO LAYOUT. jsdom has no rendering engine; every assertion here is the
 * VALUE of an input after a real `blur` event.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
let failures = 0, ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
const MIN_CHECKS = 18;

const dom = new JSDOM('<!doctype html><html><body></body></html>',
                      { url: 'https://gigsfill.com/app/venue-create-gigs.html?venue_id=1' });
const { window } = dom;
global.window = window;
global.document = window.document;
global.navigator = window.navigator;
global.URLSearchParams = window.URLSearchParams;
global.fetch = function () { return Promise.resolve({ ok: true, json: () => ({}) }); };
window.fetch = global.fetch;

/* The REAL helper, not a restatement of it. */
const globalsSrc = fs.readFileSync(
  path.join(ROOT, 'app/static/js/api-globals.js'), 'utf8');
new Function('window', 'document', 'navigator', 'fetch', globalsSrc)(
  window, window.document, window.navigator, global.fetch);

check('api-globals exports the money binder',
      typeof window.gfBindMoneyInput === 'function');
check('api-globals exports the blur formatter',
      typeof window.gfMoneyBlur === 'function');

function box(value, opts) {
  const el = window.document.createElement('input');
  el.type = 'text';
  window.document.body.appendChild(el);
  window.gfBindMoneyInput(el, opts);
  el.value = value;
  el.dispatchEvent(new window.Event('blur'));
  return el.value;
}

/* ── 1. the DEFAULT keeps what was typed ───────────────────────────────
   This is the half a careless fix breaks. Every slot-pay box on the
   calendar reads this same helper, and the comment above it says why
   "500" must not become "500.00" there. */
check('a round number is left alone by default', box('100') === '100',
      box('100'));
/* The default keeps the precision TYPED, so "100.5" stays "100.5" -- it
   does not pad to two places. That is the behavior the opt-in exists to
   override, and asserting it here is what makes the opt-in's own cases
   mean something. */
check('a half-dollar keeps exactly what was typed, by default',
      box('100.5') === '100.5', box('100.5'));
check('thousands are grouped by default', box('1234') === '1,234',
      box('1234'));
check('empty stays empty by default', box('') === '', JSON.stringify(box('')));

/* ── 2. the OPT-IN always shows cents ─────────────────────────────────── */
const F = { fixed: 2 };
check('100 becomes 100.00', box('100', F) === '100.00', box('100', F));
check('100.5 becomes 100.50', box('100.5', F) === '100.50', box('100.5', F));
check('100.00 is left as it is', box('100.00', F) === '100.00', box('100.00', F));
check('1234 becomes 1,234.00', box('1234', F) === '1,234.00', box('1234', F));
check('a third decimal is dropped, not rounded up a place',
      box('100.567', F) === '100.57', box('100.567', F));
/* EMPTY STAYS EMPTY even here. A fee nobody has entered is not $0.00 --
   the server stores NULL for it, and a formatter that refuses to leave
   the box empty invents a figure of zero. */
check('empty stays empty', box('', F) === '', JSON.stringify(box('', F)));
check('a lone dot stays empty', box('.', F) === '', JSON.stringify(box('.', F)));
check('nonsense clears rather than reading as a number',
      box('abc', F) === '', JSON.stringify(box('abc', F)));

/* The option has to survive being asked for AFTER a plain bind, because
   `_renderRows` rebuilds the row and binds again on every render. */
(function () {
  const el = window.document.createElement('input');
  window.document.body.appendChild(el);
  window.gfBindMoneyInput(el);            // bound plainly first
  window.gfBindMoneyInput(el, { fixed: 2 });
  el.value = '100';
  el.dispatchEvent(new window.Event('blur'));
  check('a re-bind can still ask for cents', el.value === '100.00', el.value);
})();

/* ── 3. the PANEL actually asks for it ─────────────────────────────────
   Run the module's own `_renderRows`, which is where the binding lives.
   A source assertion passes on an option that is passed and ignored. */
const panelSrc = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-pro-licensing.js'), 'utf8');
const anchor = '  window.gfOpenLicensingPanel = function () {';
if (panelSrc.indexOf(anchor) < 0) {
  throw new Error('the hook point in venue-pro-licensing.js has moved');
}
const hooked = panelSrc.replace(anchor,
  '  globalThis.__gfPanel = { renderRows: _renderRows, setRows: _setRows,\n' +
  '                           boxFromCents: _boxFromCents };\n' + anchor);
const host = window.document.createElement('div');
host.id = 'proLicenseRows';
window.document.body.appendChild(host);
new Function('window', 'document', 'navigator', 'fetch', hooked)(
  window, window.document, window.navigator, global.fetch);

const panel = globalThis.__gfPanel;
check('the panel exposed its renderer to this test', !!panel && !!panel.renderRows);
panel.setRows(['Jukebox license']);
panel.renderRows();

const fee = window.document.getElementById('pro_ascap_fee');
check('a fee box was rendered', !!fee);
if (fee) {
  check('the panel asked for cents on the fee box',
        fee.dataset.gfMoneyFixed === '2', String(fee.dataset.gfMoneyFixed));
  fee.value = '100';
  fee.dispatchEvent(new window.Event('blur'));
  check('typing 100 into the annual fee leaves 100.00', fee.value === '100.00',
        fee.value);
}
/* A license the venue added gets the same treatment -- the binding runs
   per row, and a loop that only reached the fixed four would pass every
   assertion above. */
const custom = window.document.getElementById('pro_jukebox_license_fee');
check('a venue-added license has a fee box too', !!custom);
if (custom) {
  custom.value = '250';
  custom.dispatchEvent(new window.Event('blur'));
  check('its fee formats the same way', custom.value === '250.00', custom.value);
}

/* ── 4. a figure WRITTEN in reads like one typed in ─────────────────────
   Otherwise loading the panel and touching nothing shows a different
   string from the one the venue just tabbed out of. */
(function () {
  const el = window.document.createElement('input');
  window.document.body.appendChild(el);
  panel.boxFromCents(el, 123450);
  check('a loaded figure is grouped and carries its cents',
        el.value === '1,234.50', el.value);
  panel.boxFromCents(el, null);
  check('no fee stored leaves the box empty', el.value === '',
        JSON.stringify(el.value));
  /* and it has to survive the round trip back through the parser */
  const el2 = window.document.createElement('input');
  window.document.body.appendChild(el2);
  window.gfBindMoneyInput(el2, { fixed: 2 });
  el2.value = el.value;
  panel.boxFromCents(el2, 123450);
  el2.dispatchEvent(new window.Event('blur'));
  check('and blurring it again does not mangle the commas',
        el2.value === '1,234.50', el2.value);
})();

if (ran < MIN_CHECKS) {
  console.log('\nFAIL: only ' + ran + ' checks ran, expected at least ' + MIN_CHECKS);
  process.exit(1);
}
console.log('\n' + (failures ? failures + ' FAILED' : 'all ' + ran + ' checks passed'));
process.exit(failures ? 1 : 0);
