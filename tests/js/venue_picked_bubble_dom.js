/**
 * The venue calendar's gig bubble when the venue has pencilled an act in.
 *
 * 2026-11-21, the owner: *"venue calendar, when user picks artist, the gig
 * bubble should change color and show the artist name instead of Open"*.
 *
 * A pick is silent to the ARTIST -- Phase 1's rule, and it stands -- but it
 * was invisible to the VENUE that made it too: the only place it appeared
 * was inside the gig's own modal, so a venue scanning the month could not
 * see which nights it had already decided.
 *
 * `slotPickState` is sliced out of the real file by brace matching, the way
 * every test of this 252KB IIFE works. Nothing here says how the bubble
 * LOOKS (jsdom has no layout engine); what it settles is which state the
 * bubble is put in and what word it carries, and in particular the three
 * states that must BEAT a pick.
 *
 * Run: node tests/js/venue_picked_bubble_dom.js
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue.create-gigs.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
process.on('exit', () => {
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else console.log('\nALL PASS');
});

function slice(fnName) {
  const start = SRC.indexOf('function ' + fnName + '(');
  if (start < 0) throw new Error('not found: ' + fnName);
  let i = SRC.indexOf('{', start), depth = 0;
  for (; i < SRC.length; i++) {
    if (SRC[i] === '{') depth++;
    else if (SRC[i] === '}') { depth--; if (!depth) return SRC.slice(start, i + 1); }
  }
  throw new Error('unbalanced: ' + fnName);
}

// eslint-disable-next-line no-new-func
const slotPickState = new Function(slice('slotPickState')
  + '; return slotPickState;')();

const OPEN_GIG = { id: 1, status: 'open', is_draft: 0 };
const NO_STATE = {};

// ── the thing that was asked for ──────────────────────────────────────────
{
  const r = slotPickState(OPEN_GIG,
    { status: 'open', artist_name: null, picked_artist_name: 'Test Artist New' },
    NO_STATE);
  check('a pencilled-in slot is in its own state', r.picked === true);
  check('and the bubble says the act, not OPEN',
        r.label === 'Test Artist New', r.label);
}

// ── and the control: nothing picked is still OPEN ─────────────────────────
{
  const r = slotPickState(OPEN_GIG, { status: 'open' }, NO_STATE);
  check('an unanswered slot is untouched', r.picked === false && r.label === 'OPEN',
        JSON.stringify(r));
}

// ── the states that must BEAT a pick ──────────────────────────────────────
{
  // A booking has a contract behind it; a pick does not.
  const r = slotPickState(OPEN_GIG,
    { status: 'booked', artist_name: 'Booked Act', picked_artist_name: 'Picked Act' },
    { booked: true });
  check('a booked slot is not repainted as picked', r.picked === false);
  check('and it names the act that actually booked it',
        r.label === 'Booked Act', r.label);
}
{
  // An unpublished night is the louder fact, and `vl.pick` allows picking a
  // draft on purpose -- so this combination is reachable, not theoretical.
  const r = slotPickState({ id: 1, status: 'open', is_draft: 1 },
    { status: 'open', picked_artist_name: 'Picked Act' }, NO_STATE);
  check('a draft stays DRAFT even when picks exist',
        r.picked === false && r.label === 'DRAFT', JSON.stringify(r));
}
{
  const r = slotPickState({ id: 1, status: 'cancelled', is_draft: 0 },
    { status: 'open', picked_artist_name: 'Picked Act' }, NO_STATE);
  check('a cancelled gig is not repainted as picked', r.picked === false);
}
{
  const r = slotPickState(OPEN_GIG,
    { status: 'open', picked_artist_name: 'Picked Act' }, { started: true });
  check('a slot that has already started is not picked', r.picked === false);
}
{
  const r = slotPickState(OPEN_GIG,
    { status: 'pending_contract', picked_artist_name: 'Picked Act' },
    { parentPending: true });
  check('a slot waiting on a contract is not picked', r.picked === false);
}
{
  const r = slotPickState(OPEN_GIG,
    { status: 'pending_venue_approval', artist_name: 'Asker',
      picked_artist_name: 'Picked Act' },
    { pendingApproval: true });
  check('a slot awaiting the venue\'s approval is not picked',
        r.picked === false);
  check('and still names the act asking', r.label === 'Asker', r.label);
}

// ── defensive shapes ──────────────────────────────────────────────────────
{
  check('a missing slot does not throw',
        slotPickState(OPEN_GIG, null, NO_STATE).label === 'OPEN');
  check('a missing gig does not throw',
        slotPickState(null, { picked_artist_name: 'X' }, NO_STATE).picked === true);
  check('no state object behaves as all-false',
        slotPickState(OPEN_GIG, { picked_artist_name: 'X' }).picked === true);
}

// ── the pick must repaint the calendar, not only the panel ───────────────
// Source-level: `_gmRosterPost`'s venue branch `return`ed after re-rendering
// the roster panel, so the bubble kept saying OPEN until a reload -- the
// same "clicked it twice, something happened" shape this feature already
// produced once.
{
  const MODAL = fs.readFileSync(
    path.join(ROOT, 'app/static/js/gig-modal.js'), 'utf8');
  const at = MODAL.indexOf('async function _gmRosterPost');
  const body = MODAL.slice(at, MODAL.indexOf('window._gmPick', at));
  const mountBranch = body.slice(body.indexOf('_rosterMount && _rosterMount.el'));
  const beforeReturn = mountBranch.slice(0, mountBranch.indexOf('return;'));
  check('a pick invalidates the gig cache before returning',
        /invalidateGigs/.test(beforeReturn), beforeReturn.slice(-200));
  check('and redraws the calendar',
        /renderCalendar/.test(beforeReturn), beforeReturn.slice(-200));
}
