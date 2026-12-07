/**
 * The gig modal's upper section, on a multi-slot night.
 *
 * 2026-12-03, the owner, comparing a booked single-slot night (gig 783,
 * Dec 5) with a booked multi-slot one (gig 780, Dec 3):
 *
 *   "like the Single slot gig on Dec 5, when a slot is booked, in the
 *    upper section, that artist will show 'Accepted-booked' (capitalize
 *    this) ... each artist though should have the pulldown and 'Pick'
 *    button so the user can easily choose which one they want ... even
 *    if one slot was booked, let's say slot 2 ... the pulldown menus at
 *    the top on all the artist rows should still be there, but only slot
 *    1 should show up in pulldown. Then, after slot 1 is booked, the top
 *    artist section remains, but the pulldowns are gone since the slots
 *    are all booked ... Same flow for single and multi-slot gigs."
 *
 * Three separate holes, and the Dec 5 night passed the first one only by
 * luck:
 *
 *  1. `_offersBlock` names an act whose OFFER was accepted. A night
 *     booked by any other door -- a cancellation rotation, a direct
 *     hold, an invite whose waitlist rows have since been swept -- has
 *     no offer row at all, which is gig 780 exactly (its only
 *     `gig_waitlist` row is somebody else's `source='availability'`).
 *     So the booked act was named nowhere above the fold.
 *  2. A bare Pick button never says WHICH slot it is for. `pickState`
 *     returned 'one' whenever a single slot matched, so on a two-slot
 *     night with one slot left the control was an unlabelled button.
 *  3. With every slot taken the matched list is empty and the row read
 *     "No matching slot" -- a sentence about the ACT, on a night where
 *     the act fits perfectly and there is simply nothing left to fill.
 *
 * Driven against the REAL renderers, sliced out of gig-modal.js by brace
 * matching, with the real gf-lineup-row.js behind them. There is no
 * layout engine here: this reads rendered text, element ids and option
 * values, and says nothing about how any of it looks.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const GM = fs.readFileSync(path.join(ROOT, 'app/static/js/gig-modal.js'), 'utf8');
const ROW = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-lineup-row.js'), 'utf8');
const VL = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-lineup.js'), 'utf8');

let failures = 0;
let checks = 0;
function check(name, cond, extra) {
  checks++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}

/* Brace-matched slice of a named function, so a window that happens to
   contain the right lines cannot pass for the function itself. */
function slice(src, name) {
  const m = new RegExp('(?:^|\\n)(?:function|const|let|var)\\s+'
                       + name + '\\b').exec(src);
  if (!m) throw new Error('no ' + name);
  let i = src.indexOf('{', m.index);
  if (i < 0) throw new Error('no body for ' + name);
  let depth = 0;
  for (let j = i; j < src.length; j++) {
    if (src[j] === '{') depth++;
    else if (src[j] === '}') {
      depth--;
      if (depth === 0) return src.slice(m.index, j + 1);
    }
  }
  throw new Error('unbalanced ' + name);
}

const dom = new JSDOM('<!doctype html><html><body></body></html>', {
  url: 'https://gigsfill.com/app/venue-create-gigs.html?venue_id=21',
  runScripts: 'outside-only' });
const w = dom.window;
new Function('window', 'document', ROW)(w, w.document);

/* `_awaitingNotShownAbove` comes WITH `_awaitingBlock` -- see the
   sibling suite's note. The chase list is de-duplicated against the
   roster through a shared helper as of 2026-12-04. */
const PARTS = ['_esc', '_R', '_offerDeclineNote', '_offersBlock', '_pickOpts',
               '_availabilityRoster', '_awaitingNotShownAbove',
               '_awaitingBlock', '_askArtistsRow',
               '_fmtT'];
let code = '';
for (const p of PARTS) {
  try { code += slice(GM, p) + '\n'; }
  catch (e) { check('slices ' + p + ' out of gig-modal.js', false, e.message); }
}
const SEC = fs.readFileSync(path.join(ROOT, 'app/static/js/security.js'), 'utf8');
const jsAttr = new Function(slice(SEC, 'jsAttr') + '; return jsAttr;')();
const api = new Function('window', 'document', 'jsAttr', '_rosterShown',
  '_rosterShownGig', '_rosterData', '_ROSTER_FIRST', '_ROSTER_MORE',
  '_awaitingOpen', 'formatUTC',
  code + '; return { panel: _availabilityRoster, opts: _pickOpts };')(
  w, w.document, jsAttr, 20, null, null, 20, 10, false, () => '');

/* Gig 780: slot 1 open (Solo/Duo), slot 2 booked by Test Artist New,
   Fifty Proof available and matching only slot 1 on this fixture. */
const SLOT1 = { slot_id: 1134, slot_number: 1,
                start_time: '19:00', end_time: '21:00' };
const SLOT2 = { slot_id: 1135, slot_number: 2,
                start_time: '21:00', end_time: '23:00' };

function act(over) {
  return Object.assign({
    waitlist_id: 227, artist_id: 3, artist_name: 'Fifty Proof',
    artist_type: 'Live Band', band_formats: 'Full Band',
    repertoire: 'Covers', styles: 'Rock', city: 'Thousand Oaks', state: 'CA',
    is_preferred: true, already_on_this_gig: false, picked: false,
    declared_at: '2026-12-03 16:08:01', matching_slots: [SLOT1],
  }, over || {});
}

/* How `_add_committed_acts` hands over an act that is simply ON the
   night: no waitlist row, no answer, a slot number and nothing to pick. */
function booked(over) {
  return Object.assign({
    waitlist_id: null, artist_id: 38, artist_name: 'Test Artist New',
    artist_type: 'Live Band', band_formats: 'Solo,Duo,Trio,Full Band',
    repertoire: 'Covers', styles: 'Rock', city: 'Shawnee', state: 'OK',
    is_preferred: true, already_on_this_gig: true, picked: false,
    declared_at: null, matching_slots: [],
    booked_slot_number: 2, booked_slot_status: 'booked',
  }, over || {});
}

function gig(over) {
  return Object.assign({
    id: 780, venue_id: 21, venue_books: true, is_draft: false,
    status: 'open', artist_id: null,
    /* Gig 780's real slots, axes included: slot 1 asks for Solo/Duo and
       Fifty Proof is a Full Band, which is why that row legitimately
       says No Matching Slot. A fixture without the axes tests a
       different program -- it would make every slot ask for "anything"
       (CLAUDE.md: a fixture richer, or poorer, than the feed). */
    slots: [
      { slot_number: 1, start_time: '19:00', end_time: '21:00',
        status: 'open', artist_id: null, artist_type: 'Live Band',
        band_formats: 'Solo,Duo', styles: 'Rock,Pop,Country' },
      { slot_number: 2, start_time: '21:00', end_time: '23:00',
        status: 'booked', artist_id: 38, artist_name: 'Test Artist New',
        artist_type: 'Live Band', band_formats: 'Full Band',
        styles: 'Rock,Pop,Country' }],
    availability_roster: [act()], availability_awaiting: [],
    availability_offers: [],
  }, over || {});
}

const el = (html) => {
  const d = w.document.createElement('div');
  d.innerHTML = html;
  return d;
};

(async () => {
  // ---------------------------------------------------------------
  console.log('\n--- gig 780: every act on the night, in ONE list ---');
  {
    /* The booked act now arrives IN the roster, from
       `venue_lineup._add_committed_acts`, so the fixture carries it the
       way the feed does: `already_on_this_gig`, a slot number, and no
       `declared_at` -- it never answered, it was simply booked. */
    const html = api.panel(gig({
      availability_roster: [act(), booked()] }), 'venue');
    const t = el(html).textContent;
    check('the booked act is listed with the one who answered',
          /Test Artist New/.test(t) && /Fifty Proof/.test(t),
          'THE reported screen -- only Fifty Proof was on it');
    check('and names the slot it holds', /Booked for Slot 2/.test(t),
          t.slice(0, 500));
    check('instead of a pulldown', !el(html).querySelector('#rosterSlot_38'));
    check('while the act that answered keeps its pulldown',
          !!el(html).querySelector('#rosterSlot_3'));
    check('nothing offers to Pick an act that is already on',
          !/_gmPick\(21,780,38,/.test(html), 'pick would be refused');
  }
  {
    /* An act that answered AND was then booked keeps its one row --
       the union is by artist, not an append. */
    const html = api.panel(gig({
      availability_roster: [act({ already_on_this_gig: true,
                                  booked_slot_number: 1,
                                  booked_slot_status: 'booked',
                                  matching_slots: [] })] }), 'venue');
    const t = el(html).textContent;
    check('an act that answered and was booked appears once',
          t.split('Fifty Proof').length - 1 === 1,
          String(t.split('Fifty Proof').length - 1) + ' mentions');
    check('and its row names the slot too', /Booked for Slot 1/.test(t),
          t.slice(0, 400));
  }
  {
    /* `pending_venue_approval` is waiting on this very venue, so the row
       says so rather than reading as a settled booking. */
    const html = api.panel(gig({
      availability_roster: [booked({ booked_slot_status:
                                       'pending_venue_approval' })] }),
      'venue');
    const t = el(html).textContent;
    check('an in-flight slot says what it is waiting on',
          /Booked for Slot 2/.test(t) && /awaiting your approval/i.test(t),
          t.slice(0, 400));
  }
  {
    /* A legacy single-slot gig has no slot NUMBER to name. The label has
       to degrade rather than print "Slot null". */
    const html = api.panel(gig({
      availability_roster: [booked({ booked_slot_number: null })] }),
      'venue');
    const t = el(html).textContent;
    check('a slot-less booking still reads as booked',
          /Already Booked/.test(t) && !/Slot null/.test(t)
          && !/Slot undefined/.test(t), t.slice(0, 400));
  }
  {
    /* The offers block no longer repeats a booking the list names. */
    const html = api.panel(gig({
      availability_roster: [booked({ booked_slot_number: 1 })],
      slots: [{ slot_number: 1, start_time: '19:00', end_time: '22:00',
                status: 'booked', artist_id: 38,
                artist_name: 'Test Artist New' }],
      availability_offers: [{ artist_id: 38, artist_name: 'Test Artist New',
                              state: 'accepted', slot_number: 1,
                              slot_start: '19:00' }] }), 'venue');
    const t = el(html).textContent;
    check('an accepted offer is not said twice',
          t.split('Test Artist New').length - 1 === 1,
          String(t.split('Test Artist New').length - 1) + ' mentions');
    check('and the offers card does not render empty',
          !el(html).querySelector('#gmOffersBlock'),
          'a heading with nothing under it reads as a fault');
  }
  {
    /* A DECLINE still belongs up there: the act is not on the night and
       the venue needs to know it already asked. */
    const html = api.panel(gig({
      availability_offers: [{ artist_id: 77, artist_name: 'Said No',
                              state: 'declined', slot_number: 1,
                              slot_start: '19:00' }] }), 'venue');
    check('a declined offer is still shown',
          /Said No/.test(el(html).textContent),
          el(html).textContent.slice(0, 300));
  }
  {
    /* An act that never answered takes no place in the response order --
       with an empty `declared_at` it sorted first and stole #1. */
    const ord = w.gfLineupRow.responseOrder([booked(), act()]);
    check('a booked act with no answer gets no ordinal',
          ord.get(38) === undefined, JSON.stringify([...ord]));
    check('and the act that did answer is still first',
          ord.get(227) === 1, JSON.stringify([...ord]));
  }

  console.log('\n--- the pulldown names the slot it is about ---');
  {
    const d = el(api.panel(gig(), 'venue'));
    const sel = d.querySelector('#rosterSlot_3');
    check('one matching slot on a MULTI-slot night still gets a dropdown',
          !!sel, 'the bare Pick button never said which slot');
    check('and it offers only the open slot',
          !!sel && sel.options.length === 1
          && sel.options[0].value === '1134',
          sel ? Array.from(sel.options).map(o => o.value).join(',') : 'none');
    check('named for the venue to read',
          !!sel && /Slot 1/.test(sel.options[0].textContent),
          sel ? sel.options[0].textContent : 'none');
    check('with a live Pick beside it',
          /_gmPick\(21,780,3,/.test(d.innerHTML));
  }
  {
    const d = el(api.panel(gig({
      availability_roster: [act({ matching_slots: [SLOT1, SLOT2] })] }),
      'venue'));
    const sel = d.querySelector('#rosterSlot_3');
    check('two matching slots still list both',
          !!sel && sel.options.length === 2,
          sel ? String(sel.options.length) : 'none');
  }
  {
    /* A genuinely single-slot night gets the dropdown TOO (2026-12-03,
       the owner: *"let's be consistent, even though there is only one
       slot open, show the pulldown and default to that slot, as it's
       the only one available"*). The bare-Pick case shipped that
       morning, was narrowed that afternoon, and is now gone: a bare
       button never NAMES the slot, so two nights side by side gave the
       venue two different controls for one gesture. */
    const d = el(api.panel(gig({
      slots: [{ slot_number: 1, start_time: '19:00', end_time: '22:00',
                status: 'open', artist_id: null, artist_type: 'Live Band',
                band_formats: 'Solo,Duo', styles: 'Rock' }] }), 'venue'));
    const sel = d.querySelector('#rosterSlot_3');
    check('a single-slot night gets the dropdown as well', !!sel,
          d.innerHTML.slice(0, 300));
    check('with its one slot in it, named',
          !!sel && sel.options.length === 1
          && /Slot 1/.test(sel.options[0].textContent),
          sel ? sel.options[0].textContent : 'none');
  }

  // ---------------------------------------------------------------
  console.log('\n--- a full night says so, instead of blaming the act ---');
  {
    const d = el(api.panel(gig({
      slots: [{ slot_number: 1, start_time: '19:00', end_time: '21:00',
                status: 'booked', artist_id: 7, artist_name: 'Someone' },
              { slot_number: 2, start_time: '21:00', end_time: '23:00',
                status: 'booked', artist_id: 38,
                artist_name: 'Test Artist New' }],
      availability_roster: [act({ matching_slots: [] })] }), 'venue'));
    const t = d.textContent;
    check('no pulldown survives a full night', !d.querySelector('#rosterSlot_3'));
    check('the act is still LISTED -- a list that shrinks hides people',
          /Fifty Proof/.test(t), t.slice(0, 300));
    check('and the reason given is the night, not the act',
          /Night is full/i.test(t), t.slice(0, 500));
    check('so it does not say the act does not fit',
          !/No matching slot/i.test(t), t.slice(0, 500));
  }
  {
    /* Not full -- slot 1 is open, this act simply cannot play it. That
       sentence is about the ACT and must survive. */
    const d = el(api.panel(gig({
      availability_roster: [act({ matching_slots: [] })] }), 'venue'));
    check('an unfillable act on an open night still reads as a bad fit',
          /No Matching Slot/i.test(d.textContent)
          && !/Night Is Full/i.test(d.textContent),
          d.textContent.slice(0, 500));
    /* 2026-12-03, the owner, of exactly this row: *"slot 1 is unbooked
       and Fifty Proof says same thing ... it should have dropdown so
       user can choose slot 1 for them"*. The label was TRUE -- slot 1
       asks Solo/Duo and the act is a Full Band -- and explained
       nothing, so a correct refusal read as a broken screen. The rule
       stands (the owner's own call); the tooltip now has to carry the
       reason, or the same report comes back. */
    const ttl = (d.querySelector('span[title]') || {}).getAttribute
      ? d.querySelector('span[title]').getAttribute('title') : '';
    check('and the hover says what the open slot asks for',
          /Slot 1 asks for:.*Solo, Duo/.test(ttl), ttl);
    check('and what this act actually is',
          /This act is:.*Full Band/.test(ttl), ttl);
    check('and how to resolve it',
          /Edit the gig/.test(ttl), ttl);
  }
  {
    /* Purely descriptive: it must not invent a verdict when there is
       nothing open to describe, or a full night gets a tooltip arguing
       about a slot that is gone. */
    const R = w.gfLineupRow;
    check('no open slots means no explanation to give',
          R.noMatchWhy(act(), []) === '',
          JSON.stringify(R.noMatchWhy(act(), [])));
  }
  {
    /* And the third reason, which is neither: the slot is promised to
       somebody else while their offer is live. */
    const d = el(api.panel(gig({
      availability_roster: [act({ matching_slots: [],
                                  blocked_by_offer: true })] }), 'venue'));
    check('a promised slot still reads as promised',
          /Slot offered out/i.test(d.textContent),
          d.textContent.slice(0, 500));
  }
  {
    /* A legacy gig with no slot rows at all is NOT full -- its single
       slot lives on `gigs`. */
    check('a slot-less gig is not reported as full',
          api.opts({ slots: [] }).nightFull === false,
          JSON.stringify(api.opts({ slots: [] })));
    check('and a cancelled-only night IS full -- nothing can be picked',
          api.opts({ slots: [{ status: 'cancelled' }] }).nightFull === true,
          JSON.stringify(api.opts({ slots: [{ status: 'cancelled' }] })));
  }

  // ---------------------------------------------------------------
  console.log('\n--- the heading, and the two surfaces together ---');
  {
    const t = el(api.panel(gig(), 'venue')).textContent;
    check('the roster heading is Title Case', /Available For This Date/.test(t),
          t.slice(0, 200));
    const empty = el(api.panel(gig({ availability_roster: [] }), 'venue'))
      .textContent;
    check('including the empty state, which is a separate copy',
          /Available For This Date/.test(empty), empty.slice(0, 200));
  }
  {
    /* The Line-up tab draws the same rows from the same rules. A fix on
       one surface and not the other is how these two came to disagree
       before (CLAUDE.md), so the tab is required to feed the same two
       facts in rather than restate the branches. */
    check('venue-lineup.js asks pickState for the night, not just the act',
          /pickState\(a, picked, \{/.test(VL) && /nightFull:/.test(VL),
          'the tab would show the wrong sentence on a full night');
    check('and it reads the shared nightFull copy, not a local one',
          /T\.nightFullLabel/.test(VL) && /T\.nightFullTitle/.test(VL));
    check('neither surface spells the sentence out itself',
          !/Night is full/.test(VL) && !/Night is full/.test(GM),
          'a second spelling is the drift the shared module exists to end');
  }
  {
    /* The one-matching-slot case is the one that changed, so the rule
       is pinned directly too: the act is unchanged and only the NIGHT
       decides which control it gets. */
    const one = { matching_slots: [SLOT1] };
    check('pickState: one matching slot is still the dropdown',
          w.gfLineupRow.pickState(one).kind === 'choose',
          'there is no bare-Pick case any more');
    check('pickState: and it resolves the slot id for a single option',
          w.gfLineupRow.pickState(one).slotId === 1134,
          String(w.gfLineupRow.pickState(one).slotId));
    check('pickState: several matching slots leave the choice open',
          w.gfLineupRow.pickState({ matching_slots: [SLOT1, SLOT2] }).slotId === 0,
          'picking FOR the venue is the auto-booking it asked not to have');
    check('no surface still draws a bare Pick branch',
          !/kind === 'one'/.test(GM) && !/kind === 'one'/.test(VL),
          'a dead branch reads as the thing keeping the screen working');
    check('pickState: nightFull outranks blocked_by_offer',
          w.gfLineupRow.pickState({ matching_slots: [], blocked_by_offer: true },
                                  null, { nightFull: true }).blockedByOffer === false,
          'nothing can be promised on a night with nothing open');
  }

  // ---------------------------------------------------------------
  const EXPECTED = 43;
  if (checks < EXPECTED) {
    failures++;
    console.log('  FAIL only ' + checks + ' checks ran, expected at least '
                + EXPECTED + ' -- the suite died part way through');
  }
  console.log(failures ? '\n' + failures + ' FAILING'
                       : '\nall ok (' + checks + ' checks)');
  process.exit(failures ? 1 : 0);
})();
