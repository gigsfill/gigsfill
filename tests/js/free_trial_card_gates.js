/* A free-trial venue must not be asked for a card — in the browser.
 *
 * 2026-11-15, the owner's rule: "ideally, free trial bypasses card. then as
 * soon as I turn free trial off, the venue user should get the popup
 * checklist, with Payments as the one thing not done."
 *
 * Two gates stand between a venue and posting a gig, in two different
 * files, and they have disagreed before: venue-payment-guard.js carries a
 * comment about the day every demo venue opened on "Venue Suspended"
 * because `!data.has_card` fired even though the status it had just read
 * said active. Both now read `card_required` from the server. Source
 * assertions cannot tell a passing branch from a failing one, so this runs
 * the SHIPPED files under plain node with the endpoints stubbed.
 *
 *   node tests/js/free_trial_card_gates.js
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const APP = path.resolve(__dirname, '../../app/static/js');

let failures = 0;
function check(label, got, want) {
  const ok = got === want;
  if (!ok) failures++;
  console.log(`  ${ok ? 'ok  ' : 'FAIL'}  ${label}`);
  if (!ok) console.log(`        want ${JSON.stringify(want)}, got ${JSON.stringify(got)}`);
}

/* A host just rich enough for these two files: the DOM calls they make are
   getElementById, createElement/appendChild and a couple of listeners. */
function makeHost({ paymentStatus, onboarding, cardPaneVisible }) {
  const modals = [];
  const els = {
    // The gate's "is a card rendered?" test.
    venueCurrentCard: { style: { display: cardPaneVisible ? 'block' : 'none' } },
  };
  const host = {
    console,
    URLSearchParams,
    setTimeout, clearTimeout, setInterval, clearInterval,
    document: {
      readyState: 'complete',
      addEventListener() {},
      getElementById(id) { return els[id] || null; },
      querySelector() { return null; },
      querySelectorAll() { return []; },
      createElement() {
        return { style: { cssText: '' }, id: '', innerHTML: '', textContent: '',
                 remove() {}, closest() { return null; },
                 querySelector() { return null; },
                 addEventListener() {}, appendChild() {} };
      },
      body: { appendChild() {} },
    },
    location: { search: '?venue_id=19', pathname: '/app/venue-create-gigs.html' },
    fetch: async function (url) {
      if (/payment-status/.test(url))
        return { ok: true, json: async () => paymentStatus };
      if (/onboarding/.test(url))
        return { ok: true, json: async () => onboarding };
      return { ok: true, json: async () => ({}) };
    },
  };
  host.window = host;
  host.addEventListener = () => {};   // the file registers a stale-cache listener
  // Both files call these; record rather than render.
  host.showStyledModal = (title) => { modals.push(String(title)); };
  host.closeAllModals = () => {};
  host.modalsShown = modals;
  vm.createContext(host);
  return host;
}

function load(host, file) {
  vm.runInContext(fs.readFileSync(path.join(APP, file), 'utf8'), host,
                  { filename: file });
}

// ── gate 1: the suspension modal (venue-payment-guard.js) ────────────────
async function guard(label, paymentStatus, onboarding, wantModal) {
  const host = makeHost({ paymentStatus, onboarding, cardPaneVisible: false });
  load(host, 'venue-payment-guard.js');
  await host.window.checkVenuePaymentStatus();
  const shown = host.modalsShown.some(t => /Suspended/i.test(t));
  check(label, shown, wantModal);
}

/* The early-return path has two jobs beyond not showing the modal: clear a
   modal that is ALREADY up (the status is polled, and the modal is
   deliberately not dismissible by the person looking at it), and still
   publish the status for the rest of the page — returning early without it
   would trade a modal for a dead create-gig button. Both were pinned by
   string assertions in tests/test_demo_venue_not_suspended.py until this
   harness could check them for real. */
async function guardEarlyReturn(label, paymentStatus) {
  let dismissed = 0;
  const host = makeHost({ paymentStatus, onboarding: { all_complete: true },
                          cardPaneVisible: false });
  load(host, 'venue-payment-guard.js');
  host.closeAllModals = () => { dismissed++; };
  await host.window.checkVenuePaymentStatus();
  check(`${label}: clears a modal already up`, dismissed > 0, true);
  check(`${label}: still publishes the status`,
        host.window._venuePaymentStatus === paymentStatus, true);
  check(`${label}: reports not suspended`, host.window.isVenueSuspended(), false);
}

// ── gate 2: "add a card before creating gigs" (venue-stripe-payment.js) ──
function createGate(label, status, cardPaneVisible, wantAllowed) {
  const host = makeHost({ paymentStatus: status, onboarding: {},
                          cardPaneVisible });
  load(host, 'venue-stripe-payment.js');
  // showPaymentModal is defined by the file itself and builds DOM; record
  // the call instead so the assertion is about the decision, not the HTML.
  const calls = [];
  host.showPaymentModal = (t) => calls.push(String(t));
  host.window._venuePaymentStatus = status;
  const allowed = host.window.checkVenuePaymentMethod();
  check(label, allowed, wantAllowed);
  check(`   …and ${wantAllowed ? 'no' : 'a'} "Payment Method Required" modal`,
        calls.length > 0, !wantAllowed);
}

(async () => {
  console.log('the suspension modal:');
  // A free trial owes nothing, so no card and no modal.
  await guard('free trial, no card -> no modal',
    { payment_status: 'active', card_required: false, has_card: false,
      is_test: false, booked_gigs_affected: 0 },
    { all_complete: true }, false);
  // A demo venue, unchanged.
  await guard('demo venue, no card -> no modal',
    { payment_status: 'active', card_required: false, has_card: false,
      is_test: true, booked_gigs_affected: 0 },
    { all_complete: true }, false);
  // A real venue that IS billed, with setup finished: the modal is correct.
  await guard('billed venue, finished setup, no card -> modal',
    { payment_status: 'suspended', card_required: true, has_card: false,
      is_test: false, suspension_reason: 'No payment card on file',
      booked_gigs_affected: 0 },
    { all_complete: true }, true);
  // Same venue mid-setup: the checklist owns that moment, not the modal.
  await guard('billed venue, setup incomplete -> checklist handles it',
    { payment_status: 'suspended', card_required: true, has_card: false,
      is_test: false, booked_gigs_affected: 0 },
    { all_complete: false }, false);

  console.log('\nthe early-return path:');
  await guardEarlyReturn('free trial',
    { payment_status: 'active', card_required: false, has_card: false,
      is_test: false, booked_gigs_affected: 0 });
  await guardEarlyReturn('demo venue',
    { payment_status: 'suspended', card_required: false, has_card: false,
      is_test: true, suspension_reason: 'No payment card on file',
      booked_gigs_affected: 0 });

  console.log('\nthe create-gig gate:');
  createGate('free trial, no card -> allowed',
    { card_required: false, has_card: false, is_test: false }, false, true);
  createGate('demo venue, no card -> allowed',
    { card_required: false, has_card: false, is_test: true }, false, true);
  createGate('billed venue, no card -> blocked',
    { card_required: true, has_card: false, is_test: false }, false, false);
  createGate('billed venue with a card rendered -> allowed',
    { card_required: true, has_card: true, is_test: false }, true, true);

  console.log(failures ? `\n${failures} failure(s)` : '\nall good');
  process.exit(failures ? 1 : 0);
})();
