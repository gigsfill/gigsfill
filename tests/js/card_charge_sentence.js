/* What a venue is told its card does, per billing arrangement.
 *
 * 2026-11-15. Three places said "charged the day after each gig" — the
 * card pane, the save confirmation and the create-gig gate. That is true
 * on full service and the OPPOSITE of the truth on self-pay, where the
 * venue pays the artist on the night and the card carries only the monthly
 * booking fee. The first real venue on the platform is self-pay, so this
 * is the sentence it reads first.
 *
 * Runs the SHIPPED file, under plain node — no jsdom — because the only
 * DOM this exercise needs is two stubs. A source-string assertion would
 * pass on a function that returns the wrong branch.
 *
 *   node tests/js/card_charge_sentence.js
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const SRC = path.resolve(__dirname, '../../app/static/js/venue-billing-mode.js');

let failures = 0;
function check(label, got, want) {
  const ok = got === want;
  if (!ok) failures++;
  console.log(`  ${ok ? 'ok  ' : 'FAIL'}  ${label}`);
  if (!ok) {
    console.log(`        want: ${want}`);
    console.log(`        got : ${got}`);
  }
}
function contains(label, got, needle) {
  const ok = String(got).includes(needle);
  if (!ok) failures++;
  console.log(`  ${ok ? 'ok  ' : 'FAIL'}  ${label}`);
  if (!ok) console.log(`        ${JSON.stringify(got)} lacks ${JSON.stringify(needle)}`);
}

// Minimal host: the file is an IIFE that ends by registering a
// DOMContentLoaded listener and looking for its panel. Neither fires here.
const noteEl = { textContent: 'UNTOUCHED' };
const bodyEl = { innerHTML: '', querySelector() { return null; } };
const sandbox = {
  console,
  document: {
    addEventListener() {},
    getElementById(id) {
      if (id === 'venueCardChargeNote') return noteEl;
      if (id === 'venueBillingModeBody') return bodyEl;
      return null;
    },
    createElement() { return { style: {}, querySelector() { return null; } }; },
    querySelectorAll() { return []; },
    body: { appendChild() {} },
  },
  location: { search: '?venue_id=19' },
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(SRC, 'utf8'), sandbox, { filename: SRC });

const say = sandbox.window.gfCardChargeSentence;

console.log('card-charge sentence by billing mode:');
if (typeof say !== 'function') {
  console.log('  FAIL  venue-billing-mode.js did not export gfCardChargeSentence');
  process.exit(1);
}

// Self-pay: the venue pays the artist, the card carries the monthly fee.
sandbox.window._venueBillingMode = 'self_pay';
const self_pay = say();
contains('self-pay says the venue pays the artists directly',
         self_pay, 'pay your artists directly');
contains('self-pay says the card is billed monthly', self_pay, 'monthly');
check('self-pay never claims a per-gig charge',
      /day after each gig/.test(self_pay), false);

// Free trial: nothing is charged at all.
sandbox.window._venueBillingMode = 'free_trial';
const trial = say();
contains('free trial says nothing is charged', trial, 'Nothing is charged');
check('free trial never claims a per-gig charge',
      /day after each gig/.test(trial), false);

// Full service: unchanged, and it is also the fallback.
sandbox.window._venueBillingMode = 'full_service';
contains('full service keeps the per-gig wording', say(), 'day after each gig');
sandbox.window._venueBillingMode = null;
contains('an unknown mode falls back to full service', say(), 'day after each gig');
sandbox.window._venueBillingMode = undefined;
contains('an absent mode falls back to full service', say(), 'day after each gig');

// And the wiring: loading the panel must publish the mode and rewrite the
// card pane's own <p>, which ships with the full-service sentence in the
// HTML. This drives the exported loader with the endpoint stubbed, so a
// change that stops calling syncCardCopy fails here.
sandbox.window._venueBillingMode = null;
check('the pane note starts as the static HTML', noteEl.textContent, 'UNTOUCHED');
sandbox.window.apiGetSafe = async function (url) {
  if (!/\/api\/venues\/19\/billing-mode$/.test(url)) throw new Error('wrong url: ' + url);
  return { mode: 'self_pay', changeable: false, locked_reason: 'set by GigsFill' };
};

sandbox.window.loadVenueBillingMode().then(function () {
  check('loading publishes the mode for the other panes',
        sandbox.window._venueBillingMode, 'self_pay');
  contains('loading rewrites the card pane note', noteEl.textContent,
           'pay your artists directly');
  console.log(failures ? `\n${failures} failure(s)` : '\nall good');
  process.exit(failures ? 1 : 0);
}).catch(function (err) {
  console.log('  FAIL  loadVenueBillingMode threw: ' + err);
  process.exit(1);
});
