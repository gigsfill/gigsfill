/**
 * A booked night on the Gig Line-Up tab is RED, and it names the act.
 *
 * 2026-12-02, the owner, looking at Aztec's Dec 5:
 *
 *   *"aztec, dec 5 gig is booked. gig lineup tab, this gig should be
 *   colored red, so user sees its booked, and we should show the artist
 *   in a bubble like the other pending dates shown, use the red color so
 *   we are consistent"*
 *
 * THE BUG WAS A TRIPLE SILENCE. Every feed this card had goes quiet the
 * moment an offer is accepted: `available` filters `source='availability'`
 * and a booked act's waitlist row is `source='hold'`; `offers_for_gig`
 * reports an accepted offer as `accepted`, not `out`; and `open_slots` is
 * 0. So a settled night drew the plain grey undecided border and its
 * counts line read *"Nobody available yet - nobody on your list to ask -
 * 0 open slots"* about a date with an act on stage. Each clause was true
 * and the sentence was the opposite of the truth -- the same shape as the
 * `source='availability'` blindness of 2026-11-24, one state further on.
 *
 * `gig.booked` is the fourth feed, filled from `gig_artists.slots_on` so
 * the name in the bubble is the name on the calendar.
 *
 * WHAT IS PINNED HERE
 *   - a FULL night is red, in the calendar's own booked red;
 *   - a PART-booked night keeps the actionable edge (an open slot still
 *     wants the venue's attention) while the booked act still gets its
 *     red bubble -- reddening it would say "finished" about a date that
 *     needs filling, and a venue that believes a night is done stops
 *     working on it;
 *   - the counts line and the disclosure label stop giving advice about
 *     a date nothing can be added to;
 *   - the three in-flight taken statuses name themselves, and the JS
 *     copy of those names matches `gig_artists._STATUS_NOTE`.
 *
 * NOT WHAT THIS CHECKS: how any of it looks. jsdom has no layout engine
 * and these are declarations, not pixels (CLAUDE.md,
 * `no_browser_so_no_css_geometry`). It drives the REAL `_gigCard` and
 * `_bookedBlock` out of `venue-lineup.js` rather than a copy of them.
 *
 * Run: node tests/js/a_booked_night_is_red.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const ROW_SRC = path.join(ROOT, 'app/static/js/gf-lineup-row.js');
const VL_SRC = path.join(ROOT, 'app/static/js/venue-lineup.js');
const PY_SRC = path.join(ROOT, 'backend/services/gig_artists.py');
const PAGE = path.join(ROOT, 'app/venue-create-gigs.html');

const EXPECTED_CHECKS = 50;
let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name
              + (extra === undefined ? '' : '  ' + extra));
};
/* A crash must FAIL, never exit quietly as a pass -- the correction
   `every_subtab_row_is_in_flow.js` had to make on 2026-12-01, when a
   suite died at 19 of 28 and printed ALL PASS with a live mutant in it.
   Hence the exact count, not a floor. */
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

// ── the real modules, in a real document ────────────────────────────────

const dom = new JSDOM(
  '<!doctype html><html><body><div id="lineup-tab"></div></body></html>',
  { url: 'https://g.test/app/venue-create-gigs.html?venue_id=21',
    runScripts: 'outside-only' });
const w = dom.window;
w.eval(fs.readFileSync(ROW_SRC, 'utf8'));
w.eval(fs.readFileSync(VL_SRC, 'utf8'));

const VL = w.gfLineup;
const R = w.gfLineupRow;

function act(over) {
  return Object.assign({
    artist_id: 38, artist_name: 'Test Artist New', slot_id: 1125,
    slot_number: 1, slot_status: 'booked',
    start_time: '19:00', end_time: '22:00',
  }, over || {});
}

function night(over) {
  return Object.assign({
    gig_id: 783, date: '2026-12-05', start_time: '19:00',
    title: 'No Draft Gig', is_multi_slot: true, open_slots: 0,
    is_draft: false, available: [], awaiting: [], offers: [], booked: [],
  }, over || {});
}

/* `_gigCard` returns a string; parse it so every assertion asks the DOM
   rather than a substring of markup. */
function card(gig, ix) {
  const d = w.document.createElement('div');
  d.innerHTML = VL._gigCard(gig, ix || {});
  return d.querySelector('.lineup-gig');
}
const styleOf = (el) => el.getAttribute('style') || '';
const flat = (el) => el.textContent.replace(/\s+/g, ' ').trim();
/* The chips are the only `border-radius:10px` spans in the header. */
const chips = (el) => Array.from(
  el.querySelectorAll('span[style*="border-radius:10px"]'));

const RED = '239,68,68';
const GREEN = '34,197,94';
const CYAN = '6,182,212';
const AMBER = '251,191,36';

// ── a FULL night is red ─────────────────────────────────────────────────
{
  const el = card(night({ booked: [act()] }));
  const st = styleOf(el);
  ok('a booked night surrounds itself in red',
     /border:1px solid rgba\(239,68,68,0?\.\d+\)/.test(st), st);
  ok("and its left bar is the same hue at the bar's own weight",
     /border-left:3px solid rgba\(239,68,68,0\.8\)/.test(st), st);

  const c = chips(el);
  ok('the booked act gets exactly one bubble', c.length === 1,
     JSON.stringify(c.map(flat)));
  ok('the bubble names the act', flat(c[0]).indexOf('Test Artist New') >= 0,
     flat(c[0]));
  /* Every part of the bubble, not "the hue appears somewhere in the
     declaration": a mutant that recoloured only the FILL left the border
     red and `indexOf(RED)` passed it. A chip with a red edge and a cyan
     body is the state-colour bug this whole card is about. */
  ok('the bubble is filled red',
     /background:rgba\(239,68,68,0?\.\d+\)/.test(styleOf(c[0])),
     styleOf(c[0]));
  ok('and edged red',
     /border:1px solid rgba\(239,68,68,0?\.\d+\)/.test(styleOf(c[0])),
     styleOf(c[0]));
  ok("and its text is the calendar's own booked edge colour",
     /color:#fca5a5/.test(styleOf(c[0])), styleOf(c[0]));
  ok('and it carries the shared sentence as its title',
     c[0].getAttribute('title') === R.TEXT.boardBookedTitle,
     c[0].getAttribute('title'));

  const txt = flat(el);
  ok('the counts line says the night is booked',
     txt.indexOf(R.TEXT.boardBookedLabel) >= 0, txt);
  /* The three clauses that were each true and together a lie. */
  ok('it no longer claims nobody is available',
     txt.indexOf('Nobody available yet') < 0, txt);
  ok('it no longer offers a count of open slots',
     txt.indexOf('open slot') < 0, txt);
  ok('and the disclosure stops saying "Add artists"',
     txt.indexOf('Add artists') < 0, txt);
}

// ── a part-booked night is YELLOW: somebody is on it, work remains ──────
{
  /* 2026-12-03, the owner, of Aztec's Dec 3 -- slot 2 booked, slot 1
     open: *"Dec 3 gig is booked but isn't showing as red like Dec 5
     gig. probably because Slot 1 is still unbooked? ... maybe dec 3, a
     partially booked night can show color yellow, meaning it's partial
     filled. Red means fully booked."*

     This REPOINTS the 2026-12-02 decision above it, which gave this
     night the actionable edge (green for a pick, cyan for an offer out)
     on the grounds that reddening it would say "finished" about a date
     that needs filling. That reasoning stands and yellow honours it --
     somebody is on the night AND something remains, which neither red
     nor cyan could say. An owner decision reversing an owner decision,
     repointed rather than worked around (CLAUDE.md, the
     `Mark as Un-Available` precedent). */
  const el = card(night({
    gig_id: 790, open_slots: 1,
    booked: [act({ slot_number: 1 })],
    offers: [{ waitlist_id: 230, artist_id: 39, artist_name: 'Second Act',
               slot_number: 2, slot_start: '21:00', slot_end: '23:00',
               state: 'out', hours_left: 9, from_lineup: true }],
  }));
  const st = styleOf(el);
  ok('a night with a slot still open is NOT reddened',
     st.indexOf(RED) < 0, st);
  ok('it is yellow -- partly filled, not finished',
     st.indexOf(AMBER) >= 0, st);
  ok('and the yellow outranks the offer-out cyan, as booked outranks it',
     st.indexOf(CYAN) < 0, st);
  const c = chips(el);
  ok('the booked act still gets its red bubble',
     c.length === 2 && styleOf(c[0]).indexOf(RED) >= 0,
     JSON.stringify(c.map(flat)));
  ok('settled first, then in flight',
     flat(c[0]).indexOf('Test Artist New') >= 0
     && flat(c[1]).indexOf('Second Act') >= 0,
     JSON.stringify(c.map(flat)));
  const txt = flat(el);
  ok('and the counts line still reports the work that remains',
     txt.indexOf('1 booked') >= 0 && txt.indexOf('1 open slot') >= 0, txt);
}

// ── the slot strip: what still needs to happen, in words ────────────────
{
  /* 2026-12-03, the owner: *"maybe on this page, we can show all the
     slots as well, so it's easy for user to see gig to gig what still
     needs to happen"* -- and, of a two-slot night headed "7:00 PM",
     *"7:00 PM is weird, since there are two slots"*.

     `open_slots` is a COUNT, so the card could say how many slots were
     free and never which ones; `booked` covers only the taken half.
     The strip is also the half that survives colour-blindness: the
     owner reads words first and the card's edge second (CLAUDE.md). */
  const el = card(night({
    gig_id: 780, date: '2026-12-03', start_time: '19:00', open_slots: 1,
    booked: [act({ slot_number: 2 })],
    slots: [
      { slot_number: 1, start_time: '19:00', end_time: '21:00',
        status: 'open', artist_id: null, artist_name: null },
      { slot_number: 2, start_time: '21:00', end_time: '23:00',
        status: 'booked', artist_id: 38, artist_name: 'Test Artist New' }],
  }));
  const txt = flat(el);
  ok('the open slot is named, not just counted',
     /Slot 1: 7:00 PM \u00b7 Open/.test(txt), txt);
  ok('and the taken one names the act',
     /Slot 2: 9:00 PM \u00b7 Test Artist New/.test(txt), txt);
  ok('the header shows the SPAN, not one slot\'s start',
     txt.indexOf('7:00 PM \u2013 11:00 PM') >= 0, txt);
  ok('so it no longer reads as a single set time',
     !/2026 7:00 PM \u00b7/.test(txt), txt);
}
{
  /* An in-flight slot says what it is waiting on, through the same map
     the bubbles use -- `pending_venue_approval` waits on this venue. */
  const el = card(night({
    gig_id: 781, open_slots: 0,
    booked: [act({ slot_number: 1 })],
    slots: [
      { slot_number: 1, start_time: '19:00', end_time: '21:00',
        status: 'pending_venue_approval', artist_id: 38,
        artist_name: 'Test Artist New' },
      { slot_number: 2, start_time: '21:00', end_time: '23:00',
        status: 'booked', artist_id: 39, artist_name: 'Second Act' }],
  }));
  ok('an in-flight slot names what it waits on',
     /awaiting your approval/.test(flat(el)), flat(el));
}
{
  /* 2026-12-03, the owner: *"on Dec 5, only 1 slot gig, display the
     bubble on the line in Gig Line-Up tab same as multi slot"*. It was
     gated on `length > 1` for a day, on the grounds that a single-slot
     night says the same thing three times; two nights side by side
     reading the same way is the better rule.

     NOTE for anyone repointing this: the check that used to live here
     searched for `Slot 1 7:00 PM`, and the colon added the same day
     made that string unfindable -- so it kept PASSING against a strip
     that was now being drawn. A negative check whose needle you have
     just changed is a check that cannot fail. */
  const el = card(night({
    gig_id: 782, open_slots: 0,
    booked: [act({ slot_number: 1 })],
    slots: [{ slot_number: 1, start_time: '19:00', end_time: '22:00',
              status: 'booked', artist_id: 38,
              artist_name: 'Test Artist New' }],
  }));
  const txt = flat(el);
  ok('a single-slot night draws the strip too',
     /Slot 1: 7:00 PM \u00b7 Test Artist New/.test(txt), txt);
  ok('and keeps its plain start time, having nothing to span',
     txt.indexOf('7:00 PM') >= 0 && txt.indexOf('\u2013') < 0, txt);
}
{
  /* A legacy gig whose single slot lives on `gigs` has no slot rows at
     all, so there is nothing to list and the strip stays away. */
  const el = card(night({ gig_id: 785, open_slots: 0,
                          booked: [act({ slot_number: null })] }));
  ok('a gig with no slot rows draws no strip',
     flat(el).indexOf('Slot') < 0 || !/Slot \d+:/.test(flat(el)), flat(el));
}
{
  /* A feed that could not read the slots must not empty the card: the
     colour and the counts line come from `booked` and `open_slots`. */
  const el = card(night({ gig_id: 784, open_slots: 0,
                          booked: [act({ slot_number: 1 })] }));
  ok('a card with no slot list still renders', !!el);
  ok('and is still red when the night is full',
     styleOf(el).indexOf(RED) >= 0, styleOf(el));
}

// ── booked outranks picked, the way the calendar resolves its classes ───
{
  /* A booked night can still carry a pick row until
     `_sweep_stale_picked_slots` clears it. A pick is a plan; a booking is
     a fact. */
  const a = { waitlist_id: 1, artist_id: 38, artist_name: 'Test Artist New',
              artist_type: 'Live Band', band_formats: 'Solo', styles: 'Rock',
              repertoire: 'Covers', city: 'T', state: 'CA',
              marked_at: '2026-12-01 10:00:00', is_preferred: true,
              already_on_this_gig: false, matching_slots: [] };
  const el = card(night({ booked: [act()], available: [a] }),
                  { '783:38': { slot_number: 1 } });
  const st = styleOf(el);
  ok('a booked night that also has a pick is red, not green',
     st.indexOf(RED) >= 0 && st.indexOf(GREEN) < 0, st);
}

// ── a draft still outranks everything ───────────────────────────────────
{
  const el = card(night({ is_draft: true, booked: [act()] }));
  const st = styleOf(el);
  ok('a draft is still amber, which is the one pick Finalize refuses',
     st.indexOf('251,191,36') >= 0 && st.indexOf(RED) < 0, st);
}

// ── a night with nobody on it is untouched ──────────────────────────────
{
  const el = card(night({ gig_id: 777, open_slots: 2 }));
  const st = styleOf(el);
  ok('an undecided night draws no red at all', st.indexOf(RED) < 0, st);
  ok('and still falls back to the plain card border',
     st.indexOf('var(--border,#334155)') >= 0, st);
  ok('with no bubbles', chips(el).length === 0);
  /* The guard against the opposite mistake: an empty `booked` list must
     not be able to redden a night just because nothing is open. A
     single-slot gig with no `gig_slots` rows has `open_slots` 0 and is
     wide open. */
  const legacy = card(night({ gig_id: 778, open_slots: 0, booked: [] }));
  ok('nor does an empty booked list plus zero open slots',
     styleOf(legacy).indexOf(RED) < 0, styleOf(legacy));
  ok('and that card does not claim to be booked',
     flat(legacy).indexOf(R.TEXT.boardBookedLabel) < 0, flat(legacy));
}

// ── the act ROW is what names the booking now ───────────────────────────
{
  /* `_bookedBlock` is GONE (2026-12-03, the owner: *"when we expand
     date and show acts, don't show the 'Booked' line, it's redundant.
     since you now show the artist row and it shows Booked for slot 1 at
     the top of the list ... maybe outline the artist that is booked in
     Red so it stands out more too"*).

     It existed because `available` could not see an act booked outside
     the line-up, so the opened body held nothing but a chase list. That
     hole is closed at the SOURCE -- `_add_committed_acts` unions those
     acts into the list itself -- and two renderings of one fact, the
     second of which can neither send nor change anything, is one too
     many. The function and its export were deleted with the call, since
     unexercised code reads as the thing keeping the screen working. */
  const src = fs.readFileSync(VL_SRC, 'utf8');
  ok('the separate booked block is gone from the body',
     src.indexOf('body += _bookedBlock(gig);') < 0);
  ok('and the dead function went with it',
     src.indexOf('function _bookedBlock') < 0);

  /* What replaces it: the act's own row, red, naming its slot. */
  const booked = { waitlist_id: null, artist_id: 38,
    artist_name: 'Test Artist New', artist_type: 'Live Band',
    band_formats: 'Full Band', styles: 'Rock', is_preferred: true,
    already_on_this_gig: true, declared_at: null, matching_slots: [],
    booked_slot_number: 1, booked_slot_status: 'booked' };
  const d = w.document.createElement('div');
  d.innerHTML = VL._actRow(night({ booked: [act()] }), booked, null, 0);
  const row = d.firstElementChild;
  ok('the row names the act', flat(row).indexOf('Test Artist New') >= 0,
     flat(row));
  ok('and says which slot it holds',
     /Booked for Slot 1/.test(flat(row)), flat(row));
  ok('the row is outlined in the calendar\'s booked red',
     styleOf(row).indexOf(RED) >= 0, styleOf(row));
  ok('and offers no pulldown for an act already on the night',
     !row.querySelector('select'), styleOf(row));
}

// ── an in-flight taken slot names itself ────────────────────────────────
{
  const el = card(night({ gig_id: 791,
    booked: [act({ slot_status: 'pending_venue_approval' })] }));
  const txt = flat(el);
  ok('a slot awaiting the VENUE says so in the bubble',
     txt.indexOf('awaiting your approval') >= 0, txt);
  const body = w.document.createElement('div');
  body.innerHTML = VL._actRow(night(), {
    artist_id: 38, artist_name: 'Test Artist New', artist_type: 'Live Band',
    already_on_this_gig: true, matching_slots: [],
    booked_slot_number: 1,
    booked_slot_status: 'awaiting_venue_contract' }, null, 0);
  ok('and the act row spells the other statuses too',
     flat(body).indexOf('awaiting your signature') >= 0, flat(body));
  ok('a plain booking adds no note',
     R.bookedNote('booked') === '' && R.bookedNote(null) === '',
     JSON.stringify([R.bookedNote('booked'), R.bookedNote(null)]));
}

// ── one list, two languages ─────────────────────────────────────────────
{
  /* `gig_artists._STATUS_NOTE` is the Python half. A note that reads one
     way in an email and another on this board is the drift this pins --
     the `four_email_renderers_one_allowlist` lesson applied to a map that
     now has a JS copy. */
  const py = fs.readFileSync(PY_SRC, 'utf8');
  const m = /_STATUS_NOTE\s*=\s*\{([\s\S]*?)\}/.exec(py);
  ok('gig_artists._STATUS_NOTE is still there to compare against', !!m);
  const pyMap = {};
  if (m) {
    const re = /'([a-z_]+)'\s*:\s*'([^']+)'/g;
    let g;
    while ((g = re.exec(m[1]))) pyMap[g[1]] = g[2];
  }
  const jsMap = R.BOOKED_SLOT_NOTES;
  ok('the same statuses are named on both sides',
     JSON.stringify(Object.keys(pyMap).sort())
     === JSON.stringify(Object.keys(jsMap).sort()),
     JSON.stringify(Object.keys(pyMap)) + ' vs '
     + JSON.stringify(Object.keys(jsMap)));
  ok('and with the same words',
     Object.keys(pyMap).every((k) => pyMap[k] === jsMap[k]),
     JSON.stringify(pyMap) + ' vs ' + JSON.stringify(jsMap));
  /* The three in-flight statuses, and no more: `booked` itself must stay
     OUT, or every bubble on the board would carry a redundant note. */
  ok('plain "booked" is not in the map', !('booked' in jsMap),
     JSON.stringify(Object.keys(jsMap)));
}

// ── and it is actually being served ─────────────────────────────────────
{
  const page = fs.readFileSync(PAGE, 'utf8');
  const vl = /venue-lineup\.js\?v=(\d+)/.exec(page);
  const row = /gf-lineup-row\.js\?v=(\d+)/.exec(page);
  ok('venue-lineup.js is on a cache-buster past this change',
     vl && Number(vl[1]) >= 22, vl && vl[1]);
  ok('and so is gf-lineup-row.js, which holds the sentence and the map',
     row && Number(row[1]) >= 16, row && row[1]);
}
