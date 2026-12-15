/* The Payments tab describes ONE arrangement, and the venue may be on
 * the other.
 *
 * 2026-12-15, the owner, looking at a venue that pays its artists
 * directly: *"Payments tab, wording is a little off: How Payments Work:
 * The artist is paid automatically the day after the gig is completed.
 * The payment includes the Gig Pay plus a GigsFill service fee of 10%
 * ($10 minimum)."*
 *
 * Two faults, and only one of them was about self-pay.
 *
 *   1. It CONFLATED the two sides of the money. The artist receives the
 *      Gig Pay; the VENUE is charged the Gig Pay plus the fee. "The
 *      payment includes the Gig Pay plus a GigsFill service fee" reads,
 *      to a venue, as though the fee were handed to the act. Wrong for
 *      every venue, self-pay or not.
 *
 *   2. For a self-pay venue the whole sentence is false, and the TAX
 *      note under it is worse than false: "Good news: you do not need to
 *      file 1099-NEC forms" is written for money moving through
 *      GigsFill, and a venue paying every artist in cash is left with
 *      the carve-out -- in small italics, at the end, under a green
 *      headline saying the opposite. That is advice a venue may act on.
 *
 * WHAT THIS FILE PINS is that the static copy is true for the DEFAULT
 * arrangement (so a panel that never loads still reads correctly) and
 * that a self-pay venue has both notices rewritten -- and that the price
 * in the rewrite is the SAME STRING the option card prints, never a
 * second spelling of it.
 *
 *   node tests/js/the_payments_tab_knows_who_pays.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const JS = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-billing-mode.js'), 'utf8');
const PAGE = fs.readFileSync(
  path.join(ROOT, 'app/venue-create-gigs.html'), 'utf8');

let failures = 0;
let ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
const MIN_CHECKS = 19;

/* The two notices, lifted from the page so this cannot pass against
   markup that no longer carries the ids. */
function noticesFromPage() {
  const how = PAGE.match(/<span id="venuePaymentsHow">([\s\S]*?)<\/span>\s*$/m);
  return {
    hasHow: /id="venuePaymentsHow"/.test(PAGE),
    hasTax: /id="venueTaxNote"/.test(PAGE),
    hasTaxHead: /id="venueTaxNoteHead"/.test(PAGE),
    howText: how ? how[1] : '',
  };
}

const SELF_PAY_STATE = {
  mode: 'self_pay',
  changeable: true,
  has_card: true,
  full_service: { rate_percent: 10, min_fee_dollars: 10, max_fee_dollars: 0,
                  example_gig_dollars: 300, example_fee_dollars: 30 },
  self_pay: { summary: '$10 per booking', billing_day: 1,
              min_invoice_dollars: 0, example_gig_dollars: 300,
              example_fee_dollars: 10 },
};

function run(state) {
  const dom = new JSDOM(
    '<!doctype html><html><body>'
    + '<div><strong id="venueTaxNoteHead">\u{1F9FE} Year-End Tax Reporting — Good news:</strong>'
    + '<span id="venueTaxNote">Because GigsFill processes artist payments through Stripe '
    + '(a Third-Party Settlement Organization), <b>you do not need to file 1099-NEC forms</b> '
    + 'for artists paid via GigsFill.</span></div>'
    + '<div><span id="venuePaymentsHow">After the gig we charge your saved payment method '
    + 'for the Gig Pay plus a GigsFill service fee of <span id="venueFeePercent">10% ($10 minimum)</span>, '
    + 'then pay the artist automatically the next day.</span></div>'
    + '<div id="venueBillingModeBody"></div>'
    + '</body></html>', { runScripts: 'outside-only' });

  /* `paintPaymentNotices` is a pure function of the state object and is
     exported, so this drives the real production path rather than
     prising `state` and `render` out of the module's closure. */
  dom.window.eval(JS);
  dom.window.gfPaintPaymentNotices(state);
  return dom.window.document;
}

(function () {
  console.log('\n-- the static copy states the DEFAULT arrangement, correctly --');
  const n = noticesFromPage();
  check('the How-Payments sentence is wrapped in an id', n.hasHow);
  check('the tax note is wrapped in an id', n.hasTax);
  check('and so is its headline', n.hasTaxHead,
        'the green "Good news" has to change too, not just the body');
  check('the static sentence charges the VENUE, not the artist',
        /charge your saved payment method/i.test(PAGE));
  check('and still says the artist is paid the next day',
        /pay the artist automatically the next day/i.test(PAGE));
  check('the old conflation is gone',
        !/The payment includes the Gig Pay plus a GigsFill service fee/i.test(PAGE),
        'that sentence read as though the fee went to the act');
  check('the fee rate is still a span the pricing feed fills',
        /id="venueFeePercent"/.test(PAGE),
        'the rate is tiered and must not be written into the copy');
  check('and no literal rate is hardcoded beside it',
        !/service fee of \d+%/i.test(PAGE),
        'platform_fee_tiers is 1000:10,2500:7.5,0:5 -- a flat 10% is wrong');

  console.log('\n-- a full-service venue is left alone --');
  {
    const d = run(Object.assign({}, SELF_PAY_STATE, { mode: 'full_service' }));
    check('the How-Payments sentence is untouched',
          /charge your saved payment method/i.test(
            d.getElementById('venuePaymentsHow').textContent));
    check('the rate span survives, so the pricing feed can still fill it',
          !!d.getElementById('venueFeePercent'));
    check('the tax headline still says Good news',
          /Good news/.test(d.getElementById('venueTaxNoteHead').textContent));
  }

  console.log('\n-- a self-pay venue has both notices rewritten --');
  {
    const d = run(SELF_PAY_STATE);
    const how = d.getElementById('venuePaymentsHow').textContent;
    const tax = d.getElementById('venueTaxNote').textContent;
    const head = d.getElementById('venueTaxNoteHead').textContent;

    check('it says the venue pays the artist directly',
          /pay your artists directly/i.test(how), how);
    check('and that GigsFill never handles the gig pay',
          /never handles the gig pay/i.test(how), how);
    check('it no longer claims the artist is paid the next day',
          !/next day/i.test(how), how);
    check('the price is the option card\'s OWN string, not a second spelling',
          how.indexOf(SELF_PAY_STATE.self_pay.summary) !== -1, how);
    check('billed monthly rather than per gig',
          /once a month on the 1st/i.test(how) && /rather than per gig/i.test(how),
          how);

    check('the tax headline drops "Good news"',
          !/Good news/.test(head), head);
    check('the tax note says those payments do not go through GigsFill',
          /do not go through GigsFill/i.test(tax), tax);
    check('it no longer says no 1099-NEC is needed',
          !/do not need to file 1099-NEC/i.test(tax), tax);
    check('it points at an accountant rather than giving the answer',
          /accountant/i.test(tax), tax);
  }

  check('render() still calls it, so the export is not the only caller',
        /paintPaymentNotices\(state\)/.test(JS),
        'an exported painter nobody calls is not a feature');

  console.log('\n-- a venue GigsFill has LOCKED still gets the right notice --');
  {
    /* `render` returns early when the arrangement is not changeable, and
       a locked self-pay venue is the last one that should be told
       GigsFill pays its artists. */
    const d = run(Object.assign({}, SELF_PAY_STATE,
                                { changeable: false, locked_reason: 'Set by GigsFill.' }));
    check('the notice is repainted before the early return',
          /pay your artists directly/i.test(
            d.getElementById('venuePaymentsHow').textContent),
          d.getElementById('venuePaymentsHow').textContent);
  }

  console.log('');
  if (ran < MIN_CHECKS) {
    console.log('FAIL only ' + ran + ' checks ran, expected >= ' + MIN_CHECKS);
    failures++;
  }
  console.log(failures ? '\n' + failures + ' FAILED' : '\nALL PASS');
  process.exit(failures ? 1 : 0);
})();
