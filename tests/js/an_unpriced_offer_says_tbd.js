/**
 * The artist banner's Book confirmation, in all three pay states.
 *
 * 2026-12-02, the owner: *"artist page clicks book on banner, popup shows
 * Book this slot? Slot 2 - 9:00 PM - 11:00 PM at The Aztec Shawnee
 * Theater on 2026-12-03 for $0.00 ... pay should be TBD"*.
 *
 * The CAUSE was server-side -- `gig_hold._effective_pay_for_artist` ends
 * in `float(slot.pay or 0)`, so the feed sent 0.0 and this banner's
 * formatter, which has answered TBD for a null since 2026-11-20, never
 * received one. `tests/test_an_unpriced_slot_says_tbd.py` pins that half.
 *
 * This is the other half, and it exists because fixing the feed changed
 * the sentence: *"on 2026-12-03 for TBD."* is not English. The
 * preposition only works in front of a figure, so the clause is labelled
 * now -- "Pay: TBD" / "Pay: $400.00" -- which reads correctly in all
 * three states and uses the word every email row and the gig modal
 * already use.
 *
 * It drives the REAL `hold-offers-banner.js` and the real Book click,
 * capturing `showConfirm`'s arguments, rather than re-deriving the
 * template by string surgery: two attempts at that failed on the nested
 * template literals inside it, and a regex that mis-slices reports
 * correct code as broken.
 *
 * Run: node tests/js/an_unpriced_offer_says_tbd.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/hold-offers-banner.js'), 'utf8');
const PAGE = path.join(ROOT, 'app/artist-book-gigs.html');

const EXPECTED_CHECKS = 14;
let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name
              + (extra === undefined ? '' : '  ' + extra));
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

/* `pay` is what the SERVER now sends: null for a night nobody priced,
   0 for a charity night, a number for a figure. */
async function build(pay, over) {
  const dom = new JSDOM(
    '<!doctype html><html><body><div id="holdOffersBanner"></div>'
    + '</body></html>',
    { url: 'http://localhost/app/artist-book-gigs.html?artist_id=38',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  const confirms = [];
  w.scrollTo = () => {};
  w.GF_PAY_TBD = 'TBD';
  /* The real three-state formatter, copied in from api-globals.js's
     contract rather than stubbed loosely: a stub that answered TBD for
     everything would pass every check below. */
  w.gfPayText = (v) => {
    if (v === null || v === undefined || v === '') return 'TBD';
    const n = Number(v);
    if (isNaN(n)) return 'TBD';
    return '$' + n.toLocaleString('en-US',
      { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  };
  w.showConfirm = (title, message) => { confirms.push({ title, message }); };
  const offer = Object.assign({
    offer_token: 'tok1', gig_id: 780, venue_id: 21, artist_id: 38,
    gig_date: '2026-12-03', gig_title: 'New Draft Gig',
    venue_name: 'The Aztec Shawnee Theater',
    hours_remaining: 20, recurring_group_id: null,
    slots: [{ id: 1135, slot_number: 2, time: '9:00 PM – 11:00 PM',
              pay: pay, artist_type: 'Live Band', deal_type: 'flat',
              door_pct: 0, guarantee_cents: 0, apply_override: 0 }],
  }, over || {});
  w.fetch = () => Promise.resolve({
    ok: true, status: 200,
    json: () => Promise.resolve({ offers: [offer] }) });
  w.eval(SRC);
  if (w.refreshHoldOffersBanner) await w.refreshHoldOffersBanner();
  await new Promise(r => setTimeout(r, 30));
  return { w, confirms, dom };
}

function pressBook(w) {
  const btn = w.document.querySelector('.hob-slot-book');
  if (!btn) return null;
  btn.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  return btn;
}

(async () => {
  // ── nobody priced it ────────────────────────────────────────────────
  {
    const { w, confirms, dom } = await build(null);
    const btn = pressBook(w);
    ok('the Book button rendered', !!btn);
    ok('the bubble itself reads TBD',
       /TBD/.test(w.document.querySelector('.hob-slot-bubble').textContent),
       w.document.querySelector('.hob-slot-bubble').textContent.trim());
    ok('and carries TBD on data-pay, which is what the dialog reads',
       btn && btn.dataset.pay === 'TBD', btn && btn.dataset.pay);
    ok('the dialog opened', confirms.length === 1, JSON.stringify(confirms));
    const m = confirms[0] ? confirms[0].message : '';
    ok('it says Pay: TBD', /Pay:\s*TBD/.test(m), m);
    ok('it does not say $0.00', !/\$0\.00/.test(m), m);
    /* The sentence this replaced. "for TBD" is the shape that appears if
       someone puts the preposition back without re-reading it. */
    ok('and not the ungrammatical "for TBD"', !/for\s+TBD/.test(m), m);
    ok('the night and the slot are still named',
       /Slot 2/.test(m) && /2026-12-03/.test(m)
       && /The Aztec Shawnee Theater/.test(m), m);
    dom.window.close();
  }

  // ── a real figure ───────────────────────────────────────────────────
  {
    const { w, confirms, dom } = await build(400);
    pressBook(w);
    const m = confirms[0] ? confirms[0].message : '';
    ok('a priced night still quotes the figure', /Pay:\s*\$400\.00/.test(m), m);
    ok('and reads as a sentence', /on 2026-12-03\. Pay:/.test(m), m);
    dom.window.close();
  }

  // ── a charity night, which must NOT become TBD ───────────────────────
  {
    const { w, confirms, dom } = await build(0);
    pressBook(w);
    const m = confirms[0] ? confirms[0].message : '';
    ok('a charity night says $0.00, not TBD',
       /Pay:\s*\$0\.00/.test(m) && !/TBD/.test(m), m);
    dom.window.close();
  }

  // ── a door deal is a stated term ────────────────────────────────────
  {
    const { w, confirms, dom } = await build(null, {
      slots: [{ id: 1135, slot_number: 2, time: '9:00 PM – 11:00 PM',
                pay: 0, artist_type: 'Live Band', deal_type: 'door',
                door_pct: 20, guarantee_cents: 0, apply_override: 0 }],
    });
    pressBook(w);
    const m = confirms[0] ? confirms[0].message : '';
    ok('a door deal with no guarantee reads $0 + 20% door, not TBD',
       /\$0 \+ 20% door/.test(m) && !/TBD/.test(m), m);
    dom.window.close();
  }

  // ── and it is being served ──────────────────────────────────────────
  {
    const page = fs.readFileSync(PAGE, 'utf8');
    const m = /hold-offers-banner\.js\?v=(\d+)/.exec(page);
    ok('hold-offers-banner.js is on a cache-buster past this change',
       m && Number(m[1]) >= 23, m && m[1]);
    ok('and the page still loads the three-state formatter it calls',
       /api-globals\.js/.test(page));
  }
})();
