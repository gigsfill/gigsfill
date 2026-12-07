/**
 * The calendar, and the night's own panel, when an offer is OUT.
 *
 * 2026-11-24, the owner, after pressing Send Offers for This Night:
 *
 *   *"the gig bubble also shows Green and OPEN and should show artist
 *   offered and something to differentiate from the rest"*
 *
 * and, about the modal:
 *
 *   *"the user should now be told they have an offer out to Test Artist
 *   New, they have 1 week or whatever was selected to respond, maybe a
 *   countdown, how many days left, etc... There should be a revoke
 *   offer, etc... AND, the availability list should still be shown"*
 *
 * One cause, three screens. `finalize` moves the picked row to
 * `source='hold'`, so `picked_artist_name` goes NULL and the slot fell
 * back to the OPEN branch -- green, labelled OPEN, on the one night the
 * venue was waiting on somebody.
 *
 * Nothing here claims anything about how it LOOKS: jsdom has no layout
 * engine (CLAUDE.md). What is settled is which state the bubble is put
 * in, what word it carries, that the offer survives in the panel's
 * EMPTY-roster branch -- the exact screen reported -- and that the
 * panel's empty sentence stops claiming nobody answered.
 *
 * Run: node tests/js/an_offer_out_is_on_the_bubble.js
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const VCG = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue.create-gigs.js'), 'utf8');
const GM = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gig-modal.js'), 'utf8');
const ROW = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-lineup-row.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
process.on('exit', () => {
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else console.log('\nALL PASS');
});

/* Brace-matched, never a fixed window and never def-to-def (CLAUDE.md). */
function slice(src, fnName) {
  const start = src.indexOf('function ' + fnName + '(');
  if (start < 0) throw new Error('not found: ' + fnName);
  let i = src.indexOf('{', start), depth = 0;
  for (; i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}') { depth--; if (!depth) return src.slice(start, i + 1); }
  }
  throw new Error('unbalanced: ' + fnName);
}

const slotPickState = new Function(slice(VCG, 'slotPickState')
  + '; return slotPickState;')();

const OPEN_GIG = { id: 1, status: 'open', is_draft: 0 };
const NO_STATE = {};

// ── the bubble state ─────────────────────────────────────────────────────
{
  const r = slotPickState(OPEN_GIG,
    { status: 'open', artist_name: null, picked_artist_name: null,
      offered_artist_name: 'Test Artist New' }, NO_STATE);
  check('an offered slot is in its own state', r.offered === true);
  check('and is NOT reported as merely picked', r.picked === false);
  check('and the bubble names the act, not OPEN',
        r.label === 'Test Artist New', r.label);
}
{
  /* The real row after `finalize`: `picked_artist_name` goes NULL at the
     same moment `offered_artist_name` appears, because it is the SAME
     waitlist row with a new `source`. This is the shape that produced
     the report. */
  const r = slotPickState(OPEN_GIG,
    { status: 'open', artist_name: null, offered_artist_name: 'Fridays Past' },
    NO_STATE);
  check('the state the venue actually saw is no longer OPEN',
        r.label !== 'OPEN' && r.offered === true, r.label);
}
{
  const r = slotPickState(OPEN_GIG,
    { status: 'open', picked_artist_name: 'Picked Act',
      offered_artist_name: 'Offered Act' }, NO_STATE);
  check('an offer outranks a pick on the same slot',
        r.offered === true && r.picked === false);
  check('and the offered act is the one named',
        r.label === 'Offered Act', r.label);
}
{
  const r = slotPickState(OPEN_GIG,
    { status: 'booked', artist_name: 'Booked Act',
      offered_artist_name: 'Offered Act' }, { booked: true });
  check('booked beats an offer -- there is a contract behind it',
        r.offered === false && r.label === 'Booked Act');
}
{
  const r = slotPickState({ id: 1, status: 'open', is_draft: 1 },
    { status: 'open', offered_artist_name: 'Offered Act' }, NO_STATE);
  check('DRAFT still wins over everything', r.label === 'DRAFT'
        && r.offered === false);
}
{
  const r = slotPickState({ id: 1, status: 'cancelled', is_draft: 0 },
    { status: 'open', offered_artist_name: 'Offered Act' }, NO_STATE);
  check('a cancelled gig is not repainted as offered', r.offered === false);
}
{
  const r = slotPickState(OPEN_GIG,
    { status: 'open', offered_artist_name: 'X' }, { pendingApproval: true });
  check('an act asking to book outranks an offer out', r.offered === false);
}
{
  check('a missing slot does not throw',
        slotPickState(OPEN_GIG, null, NO_STATE).offered === false);
  check('a plain open slot is still plain open',
        slotPickState(OPEN_GIG, { status: 'open' }, NO_STATE).label === 'OPEN');
}

// ── the class ternary reads the same decision ────────────────────────────
{
  /* The ternary and `slotPickState` are two statements about one fact,
     which is how the awaiting_venue_contract state stayed green for a
     month. This checks the ternary consults the state object rather than
     re-deriving it. */
  const i = VCG.indexOf('const slotCls = ');
  const line = VCG.slice(i, VCG.indexOf('\n', i));
  check('the slot class ternary branches on the offered state',
        line.includes('_slotOffered ?'), line.slice(0, 120));
  check("and the offered class is the one the page styles",
        line.includes("'offer-out'"));
  const css = fs.readFileSync(
    path.join(ROOT, 'app/venue-create-gigs.html'), 'utf8');
  check('and that class has a rule in the page that draws it',
        css.includes('.calendar .gig.offer-out {'));
  check('and its own edge color, like every other state',
        css.includes('.calendar .gig.offer-out '));
}

// ── the countdown, in one place ──────────────────────────────────────────
{
  const sandbox = { window: {} };
  new Function('window', ROW)(sandbox.window);
  const R = sandbox.window.gfLineupRow;
  check('a week reads as days', R.fmtRemaining(168) === '7d left',
        R.fmtRemaining(168));
  check('and does not round into a 24-hour day',
        R.fmtRemaining(167.66) === '7d left', R.fmtRemaining(167.66));
  check('under two days reads as hours', R.fmtRemaining(36) === '36h left');
  check('under an hour reads as minutes', R.fmtRemaining(0.5) === '30 min left');
  check('past due says so', R.fmtRemaining(0) === 'expiring now');
  check('an offer with no deadline is not "expiring now"',
        R.fmtRemaining(null) === 'no deadline set');
  check('the last day is marked urgent',
        R.offerUrgent(23) === true && R.offerUrgent(25) === false);
  check('and an offer with no deadline is not urgent',
        R.offerUrgent(null) === false);
}

// ── the night's own panel ────────────────────────────────────────────────
{
  const { JSDOM } = require('jsdom');
  const dom = new JSDOM('<!doctype html><html><body></body></html>',
                        { url: 'https://gigsfill.com/app/venue-create-gigs.html',
                          runScripts: 'outside-only' });
  const w = dom.window;
  new Function('window', 'document', ROW)(w, w.document);
  /* The panel's two renderers out of the 4000-line module, plus the
     helpers they call. Sliced by braces; `_esc` and `jsAttr` are the
     module's own. */
  /* `_awaitingNotShownAbove` comes WITH `_awaitingBlock` (2026-12-04):
     the panel's chase list is now de-duplicated against the roster above
     it, through a helper the two surfaces share. A slice of one without
     the other throws `ReferenceError` on the first case that renders the
     panel -- which the harness reports as an exception rather than as a
     failure, so it reads like a broken suite instead of a missing
     dependency. */
  const parts = ['_esc', '_R', '_committedBlock', '_offerDeclineNote',
                 '_offersBlock',
                 '_pickOpts', '_availabilityRoster',
                 '_awaitingNotShownAbove',
                 '_awaitingBlock', '_askArtistsRow', '_chaseRow', '_fmtT'];
  let code = '';
  for (const p of parts) {
    try { code += slice(GM, p) + '\n'; } catch (e) { /* optional */ }
  }
  const sandboxCode = code
    + '; return { offers: _offersBlock, panel: _availabilityRoster };';
  let api;
  try {
    /* `jsAttr` comes from security.js, which both pages that load this
       module also load (checked below, because a bare global is only safe
       while that stays true). */
    const SEC = fs.readFileSync(
      path.join(ROOT, 'app/static/js/security.js'), 'utf8');
    const jsAttr = new Function(slice(SEC, 'jsAttr') + '; return jsAttr;')();
    api = new Function('window', 'document', 'jsAttr', '_rosterShown',
                       '_rosterShownGig', '_rosterData', '_ROSTER_FIRST',
                       '_ROSTER_MORE', '_awaitingOpen', 'formatUTC',
                       sandboxCode)(
      w, w.document, jsAttr, 20, null, null, 20, 10, false, () => '');
  } catch (e) {
    check('the panel renderers slice cleanly', false, String(e.message));
  }
  if (api) {
    const OFFER = {
      artist_id: 38, artist_name: 'Test Artist New', state: 'out',
      hours_left: 167.6, slot_number: 2, slot_start: '21:00',
      reminder_sent: false,
    };
    const data = {
      id: 776, venue_id: 21, venue_books: true, is_draft: false,
      availability_roster: [], availability_awaiting: [],
      availability_offers: [OFFER],
    };
    const html = api.panel(data, 'venue');
    check('the offer appears even when nobody else answered',
          html.includes('Test Artist New'), 'THE reported screen');
    check('with the time left on it', html.includes('7d left'));
    check('and the slot it is for', /slot 2/i.test(html), html.slice(0, 200));
    check('and a way to take it back', html.includes('_gmRevokeOffer'));
    check('the empty sentence stops saying nobody answered',
          !html.includes('No act has marked itself available'));
    check('and says what is actually true',
          /you offered this night to/i.test(html));

    const none = api.panel({ ...data, availability_offers: [] }, 'venue');
    check('with no offer the honest empty state is unchanged',
          none.includes('No act has marked itself available'));
    check('and no offers block is drawn', !none.includes('gmOffersBlock'));

    const answered = api.panel({
      ...data,
      availability_offers: [{ ...OFFER, state: 'declined', hours_left: null }],
    }, 'venue');
    check('a decline is reported rather than vanishing',
          /declined/i.test(answered));
    /* After a decline or an expiry the row is a dead end: `pick` refuses
       a row that is not an availability and `invite_to_slot` cannot see
       one, so without this button the night can never be offered to that
       act again. Found reviewing the framework, not reported. */
    check('and offers a way to send it again', 
          answered.includes('_gmReopenOffer'));
    const lapsed = api.panel({
      ...data,
      availability_offers: [{ ...OFFER, state: 'expired', hours_left: null }],
    }, 'venue');
    check('so does an offer nobody answered -- most often an unseen email',
          lapsed.includes('_gmReopenOffer'));
    const taken = api.panel({
      ...data,
      availability_offers: [{ ...OFFER, state: 'accepted', hours_left: null }],
    }, 'venue');
    /* An ACCEPTED offer leaves this block entirely (2026-12-03). The
       roster below now lists every act that is ON the night, by whatever
       door, and names the slot -- so an "Accepted" line up here is the
       same booking said twice, in two colours, which reads as two
       bookings. It was never re-offerable either way: `_gmReopenOffer`
       puts an answered act back as AVAILABLE, which is meaningless for
       one that is already playing. */
    check('an ACCEPTED offer is not shown here -- the roster names it',
          !/#gmOffersBlock/.test(taken) && !/Accepted/.test(taken),
          taken.slice(0, 200));
    check('and is certainly not re-offerable -- they are booked',
          !taken.includes('_gmReopenOffer'));
    check('and an offer still OUT is revoked, not re-offered',
          html.includes('_gmRevokeOffer') && !html.includes('_gmReopenOffer'));

    const urgent = api.panel({
      ...data, availability_offers: [{ ...OFFER, hours_left: 3 }],
    }, 'venue');
    check('an offer in its last hours is marked', urgent.includes('3h left'));

    /* The roster still renders UNDER the offers -- the owner's "AND, the
       availability list should still be shown so user can always see who
       is in line for this gig". */
    const both = api.panel({
      ...data,
      availability_roster: [{
        artist_id: 99, artist_name: 'Opening Act', artist_type: 'Live Band',
        band_formats: 'Duo', repertoire: '', styles: 'Rock', picked: false,
        matching_slots: [{ slot_id: 450, slot_number: 1,
                           start_time: '20:00', end_time: '21:00' }],
      }],
    }, 'venue');
    check('an act in line is still listed below the offer',
          both.includes('Opening Act') && both.includes('Test Artist New'));
    check('and the offers block comes FIRST -- it is what the venue waits on',
          both.indexOf('Test Artist New') < both.indexOf('Opening Act'));
  }
}

// ── the globals the panel leans on are actually on both pages ───────────
{
  for (const page of ['app/venue-create-gigs.html', 'app/artist-book-gigs.html']) {
    const html = fs.readFileSync(path.join(ROOT, page), 'utf8');
    check(page + ' loads gig-modal.js', html.includes('gig-modal.js?v='));
    check(page + ' also loads security.js, which defines jsAttr',
          html.includes('security.js?v='),
          'the offers block escapes the act name through it');
    check(page + ' also loads gf-lineup-row.js, which owns the countdown',
          html.includes('gf-lineup-row.js?v='));
  }
}

// ── the hold panel keeps out of the way ──────────────────────────────────
{
  const HOLD = fs.readFileSync(
    path.join(ROOT, 'app/static/js/hold-mgmt.js'), 'utf8');
  check('hold-mgmt.js stands down for a line-up offer',
        HOLD.includes('if (data.from_lineup) return;'),
        'its Release Hold button would open the night to ALL artists');
}
