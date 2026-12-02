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

const EXPECTED_CHECKS = 37;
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

// ── a part-booked night keeps the edge that means "work remains" ─────────
{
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
  ok('its edge is still the cyan of the offer that is out',
     st.indexOf(CYAN) >= 0, st);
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

// ── the body names the slot, even with no offer row behind it ───────────
{
  /* The case `_offersBlock` cannot cover: an artist who booked the date
     DIRECTLY leaves no offer row, so without `_bookedBlock` the body held
     nothing but the chase list's empty state under a header reading
     "Show Act(s)". */
  const html = VL._bookedBlock(night({ booked: [act()] }));
  const d = w.document.createElement('div');
  d.innerHTML = html;
  const txt = flat(d);
  ok('the opened night names the booked act',
     txt.indexOf('Test Artist New') >= 0, txt);
  ok('and which slot, at what time',
     /Slot 1/.test(txt) && /7:00/.test(txt), txt);
  ok('a night with nobody booked renders no block at all',
     VL._bookedBlock(night()) === '');
  ok('the block is drawn before the offers it explains',
     VL_ORDER() === 'booked-first', VL_ORDER());
}

function VL_ORDER() {
  const src = fs.readFileSync(VL_SRC, 'utf8');
  const b = src.indexOf('body += _bookedBlock(gig);');
  const o = src.indexOf('body += _offersBlock(gig);');
  if (b < 0) return 'no _bookedBlock call';
  if (o < 0) return 'no _offersBlock call';
  return b < o ? 'booked-first' : 'offers-first';
}

// ── an in-flight taken slot names itself ────────────────────────────────
{
  const el = card(night({ gig_id: 791,
    booked: [act({ slot_status: 'pending_venue_approval' })] }));
  const txt = flat(el);
  ok('a slot awaiting the VENUE says so in the bubble',
     txt.indexOf('awaiting your approval') >= 0, txt);
  const body = w.document.createElement('div');
  body.innerHTML = VL._bookedBlock(night({
    booked: [act({ slot_status: 'awaiting_venue_contract' })] }));
  ok('and the opened block spells the other statuses too',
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
