/**
 * While an offer is out, nobody else is offered that slot -- and Ask
 * stays.
 *
 * 2026-12-02, the owner: *"venue calendar, clicking a gig bubble, the Edit
 * Gig shows the 'Offer Out' (capitalize this by the way), and below, for
 * other artists, we still have the 'Offer Slot' and 'Ask' button. I don't
 * think these should be visible because we currently have an offer out!
 * However, the Ask button is just letting the artist know about this date
 * and for them to say if they are available or not. So, maybe we keep the
 * Ask button visible, but alter the text in the artist email making it
 * clear that the venue is simply getting availability."*
 *
 * The server half is `tests/test_a_promised_slot_is_not_on_offer.py`: a
 * slot with a live offer out is `status='open'`, so every "which slots are
 * free" query read it as offerable, including `pick`'s own clash check
 * (which filters `source='availability'`, and `finalize` flips a sent row
 * to `'hold'`) -- so two acts could hold live offers for one slot.
 *
 * This is the screen half, and the division of labour is the one
 * `askState` already documented: *"canOffer is separate from kind on
 * purpose: Offer Slot is offered whether or not Ask is, because the two
 * are refused for different reasons."* `canOffer` reads `matching_slots`,
 * which the server narrows; `matches_a_slot` / `can_nudge` read the
 * unnarrowed list, so Ask survives -- which is the owner's own split.
 *
 * BOTH SURFACES, because the modal's roster and the Line-up tab's rows
 * each render these states from the same constants and have drifted
 * before (2026-11-22, when the modal had no 'booked' case at all).
 *
 * Run: node tests/js/an_offer_out_takes_the_slot_off_the_table.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');
const SRC = read('app/static/js/gig-modal.js');
const ROWSRC = read('app/static/js/gf-lineup-row.js');
const VLSRC = read('app/static/js/venue-lineup.js');

const EXPECTED_CHECKS = 22;
let failed = 0, checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name
              + (extra === undefined ? '' : '  ' + extra));
};
process.on('unhandledRejection', (e) => {
  console.log('FAIL  unhandled rejection: ' + ((e && e.stack) || e));
  process.exit(1);
});
process.on('exit', () => {
  if (checks !== EXPECTED_CHECKS) {
    console.log('\nFAIL  ran ' + checks + ' checks, not ' + EXPECTED_CHECKS);
    process.exitCode = 1;
    return;
  }
  console.log(failed ? '\n' + failed + ' FAILED of ' + checks
                     : '\nALL PASS (' + checks + ')');
  process.exitCode = failed ? 1 : 0;
});

const SLOT = { slot_id: 451, slot_number: 2,
               start_time: '21:30', end_time: '23:00' };

/* An act the venue has NOT heard from: the chase row, which is where
   Offer Slot and Ask live. `matching_slots` arrives pre-narrowed by the
   server, and `blocked_by_offer` is what says why it is empty. */
function chaser(over) {
  return Object.assign({
    artist_id: 412, artist_name: 'Chase Act',
    artist_type: 'Live Band', band_formats: 'Full Band',
    repertoire: 'Covers', styles: 'Rock', tribute_to: '',
    city: 'Shawnee', state: 'OK',
    matches_a_slot: true, can_nudge: true, nudged_at: null,
    anyone_asked: true, never_asked: false, joined_after_ask: false,
    matching_slots: [SLOT], blocked_by_offer: false,
  }, over || {});
}

/* An act that answered: the roster row, where Pick lives. */
function responder(over) {
  return Object.assign({
    waitlist_id: 461, artist_id: 411, artist_name: 'Other Act',
    artist_type: 'Live Band', band_formats: 'Full Band',
    repertoire: 'Covers', styles: 'Rock', tribute_to: '',
    city: 'Shawnee', state: 'OK', declared_at: '2026-12-01 09:00:00',
    picked: false, already_on_this_gig: false,
    matching_slots: [SLOT], blocked_by_offer: false,
  }, over || {});
}

const OFFER_OUT = [{
  waitlist_id: 460, artist_id: 410, artist_name: 'Headline Act',
  slot_id: 451, slot_number: 2, slot_start: '21:30', slot_end: '23:00',
  state: 'out', hours_left: 120, reminder_sent: false,
  from_lineup: true, picked_unavailable: null,
}];

/* ── the modal's panel, through its real mount ─────────────────────────── */
function build() {
  const dom = new JSDOM(
    '<!doctype html><html><body><div id="box"></div></body></html>',
    { url: 'http://localhost/app/venue-create-gigs.html?venue_id=400',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  w.formatTime = (t) => t;
  w.formatUTC = (t) => t;
  w.jsAttr = (v) => JSON.stringify(String(v == null ? '' : v));
  w.eval(ROWSRC);
  w.eval(SRC);
  return w;
}

async function panel(w, payload) {
  w.fetch = async () => ({
    ok: true,
    json: async () => Object.assign({
      gig_id: 400, venue_id: 400, venue_books: true, is_draft: false,
      roster: [], awaiting: [], offers: [],
    }, payload),
  });
  await w._gmMountVenueRoster(w.document.getElementById('box'), 400, 400);
  /* THE CHASE LIST IS COLLAPSED BY DEFAULT, so open it through the real
     toggle. Not by clicking the button: `runScripts: 'outside-only'`
     means jsdom never executes an inline `onclick` ATTRIBUTE, so a
     `.click()` here silently does nothing -- and every assertion about a
     chase row would then pass by finding an empty panel, which is the
     vacuously-green test this repo keeps catching. The guard below is
     what makes that failure loud instead. */
  const before = w.document.getElementById('box').innerHTML;
  w._gmAwaitingToggle();
  const after = w.document.getElementById('box').innerHTML;
  if (payload.awaiting && payload.awaiting.length && after === before) {
    throw new Error('the chase list never opened, so its rows were never '
                    + 'rendered -- every check below would pass vacuously');
  }
  return after;
}

(async () => {
  // ── 1. the heading ────────────────────────────────────────────────────
  {
    const w = build();
    const h = await panel(w, { offers: OFFER_OUT });
    ok('the heading is capitalized', /Offer Out/.test(h));
    ok('and not the old lower-case form', !/Offer out/.test(h));
    ok('the act holding it is named', /Headline Act/.test(h));
    ok('one constant, so the tab cannot say it differently',
       /offerOutHeading:\s*'Offer Out'/.test(ROWSRC));
  }

  // ── 2. the chase row: Offer Slot goes, Ask stays ──────────────────────
  {
    const w = build();
    const h = await panel(w, {
      offers: OFFER_OUT,
      awaiting: [chaser({ matching_slots: [], blocked_by_offer: true })],
    });
    ok('Offer Slot is gone', !/Offer Slot/.test(h));
    ok('no slot dropdown is left behind either', !/chaseSlot_412/.test(h));
    ok('THE OWNER’S OTHER HALF: Ask is still there', /&gt;Ask&lt;|>Ask</.test(h));
    ok('and it still points at the nudge door', /_gmNudge\(400,400,412/.test(h));
    ok('the row says why the offer button is missing',
       /Ask still works/.test(h));
    ok('it does not read as a type mismatch',
       !/Does not fit this night/.test(h));
  }

  // ── 3. nothing changes on a night with no offer out ───────────────────
  {
    const w = build();
    const h = await panel(w, { awaiting: [chaser()] });
    ok('Offer Slot is offered normally', /Offer Slot/.test(h));
    ok('and the explanation is not shown when there is nothing to explain',
       !/Ask still works/.test(h));
    ok('Ask too', /_gmNudge\(400,400,412/.test(h));
  }

  // ── 4. the roster row's Pick ──────────────────────────────────────────
  {
    const w = build();
    const h = await panel(w, {
      offers: OFFER_OUT,
      roster: [responder({ matching_slots: [], blocked_by_offer: true })],
    });
    ok('no Pick button on a slot that is already out',
       !/data-action="pick"/.test(h) && !/_gmPick\(/.test(h));
    ok('and the reason given is the offer, not the act',
       /Slot Offered Out/.test(h));
    ok('NOT the false one', !/No Matching Slot/.test(h));
  }

  // ── 5. a genuine misfit keeps the true sentence ────────────────────────
  {
    const w = build();
    const h = await panel(w, {
      roster: [responder({ matching_slots: [], blocked_by_offer: false })],
    });
    ok('an act that fits nothing is told so', /No Matching Slot/.test(h));
    ok('and is not blamed on an offer', !/Slot Offered Out/.test(h));
  }

  // ── 6. the Line-up tab says the same, from the same constants ─────────
  {
    /* Source-text, and deliberately: `venue-lineup.js` renders inside a
       board that needs the whole page. What has drifted between these two
       surfaces before is which CONSTANT each reads, so that is what is
       pinned -- neither may spell its own sentence. */
    const code = VLSRC.replace(/\/\*[\s\S]*?\*\//g,
                               (m) => m.replace(/[^\n]/g, ' '))
                      .replace(/(^|[^:])\/\/[^\n]*/g, '$1');
    ok('the tab asks blockedByOffer on its roster row',
       /st\.blockedByOffer \? T\.promisedTitle/.test(code));
    ok('and on its chase row', /else if \(st\.blockedByOffer\)/.test(code));
    ok('it spells neither sentence itself',
       !/Slot Offered Out/.test(code) && !/Ask still works/.test(code));
    const mcode = SRC.replace(/\/\*[\s\S]*?\*\//g,
                              (m) => m.replace(/[^\n]/g, ' '))
                     .replace(/(^|[^:])\/\/[^\n]*/g, '$1');
    ok('nor does the modal',
       !/Slot Offered Out/.test(mcode) && !/Ask still works/.test(mcode));
  }
})();
