/* A gig that has started is read-only, and the screen has to say so.
 *
 * 2026-12-05, the owner: *"Venue Page, 'Gig In Progress' modal, the
 * buttons still work, we should either blacken them once the gig starts,
 * or have a popup saying 'this gig has started, all functionality is
 * turned off', or something..."*
 *
 * Three controls were already dealt with one at a time -- Save Changes,
 * Edit Gig and Cancel/Delete each have their own branch, and the server
 * refuses an edit with 409 GIG_IN_PROGRESS behind them. Nothing covered
 * everything else the modal draws: the per-slot cancel, Rate Artist,
 * Publish This Gig, Remind Artists, the Flyer editor. The half-fixed
 * state is the worst of the three -- the venue reads three missing
 * buttons as "this is locked" and then finds one that still fires.
 *
 * WHAT THIS SUITE IS FOR. The lock is a SWEEP with an allowlist, so the
 * two things that can go wrong are (a) something that should stay live
 * gets locked and (b) the lock LATCHES onto the next gig opened in the
 * same modal element. (b) is the one CLAUDE.md warns about by name for
 * this file: a capture-phase handler in it once preventDefaulted more
 * than it meant to, and a field in that predicate killed Delete rather
 * than warning about it. So the state is re-read from `selectedGig` at
 * every paint and every click, and this suite opens a second night to
 * prove the first one's grey came off.
 *
 * WHY THE SOURCE IS ISOLATED. The whole block lives inside the page's
 * DOMContentLoaded closure and reads `selectedGig`, `isGigStartedToday`
 * and `isGigEndPassed` from it. Booting the page would mean stubbing
 * dozens of endpoints, so the block is cut out and run with a `var
 * selectedGig` of its own and stub clocks -- which is also the point:
 * the clock predicates have their own tests, and what is under test here
 * is which controls the lock reaches.
 *
 * Run: node tests/js/a_gig_in_progress_is_read_only.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const CG = path.join(ROOT, 'app/static/js/venue.create-gigs.js');
const PAGE = path.join(ROOT, 'app/venue-create-gigs.html');
const EXPECTED_CHECKS = 34;

let pass = 0, fail = 0;
function ok(label, cond, got) {
  if (cond) { pass++; console.log('PASS  ' + label); }
  else { fail++; console.log('FAIL  ' + label + (got !== undefined ? '  ' + got : '')); }
}

const src = fs.readFileSync(CG, 'utf8');

/* ── the block, cut at its two ends ──────────────────────────────────── */
const from = src.indexOf('  const _IP_LIVE_FNS = [');
const tailMark = 'window._gfGigIsUnderway = _gigIsUnderway;';
const to = src.indexOf(tailMark);
if (from < 0 || to < 0) {
  console.log('FAIL  could not find the in-progress lock in ' + CG);
  process.exit(1);
}
const block = src.slice(from, to + tailMark.length);
console.log('isolated ' + block.split('\n').length + ' lines of the lock\n');

/* ── a modal with one of each kind of control ────────────────────────── */
function boot() {
  const dom = new JSDOM(
    '<!doctype html><div id="gigModal" class="hidden">'
    + '<div id="gigArtistInfo">'
    /* Locked: the per-slot cancel (its glyph is U+2715, deliberately not
       the U+00D7 a close button uses), Rate Artist, and a bare button
       with no handler at all -- the shape of whatever gets added next. */
    + '<button id="slotCancel" onclick="cancelSlotBooking(1,2,3,4)">✕</button>'
    + '<button id="rate" class="_rateArtistBtn" onclick="if(typeof openReviewModal===\'function\') openReviewModal({})">Rate Artist</button>'
    + '<button id="future">Something New</button>'
    /* Live: the four keepers reached by the name in their onclick. */
    + '<button id="msgSlot" onclick="if(typeof openMessageModal===\'function\') openMessageModal(1,2,3)">Message Artist</button>'
    + '<button id="door" onclick="event.stopPropagation(); if (window._openDoorSettleModal) window._openDoorSettleModal({})">Add Door Receipts</button>'
    + '<button id="wl" onclick="openWaitlistModal(1,2,\'Slot 1\')">View Waitlist</button>'
    + '<button id="notes" onclick="updateBookedGigNotes(1)">Update Notes</button>'
    + '</div>'
    + '<div class="modal-actions">'
    + '<button id="msgArtistGigBtn" data-ip-keep="1">Message Artist</button>'
    + '<button id="publishGigBtn">Publish This Gig</button>'
    + '<button id="flyerGigBtn" data-ip-keep="1">Flyer</button>'
    + '<button id="saveGig">Save</button>'
    + '<button id="cancelGig">Close</button>'
    + '</div></div>',
    { url: 'https://gigsfill.com/app/venue-create-gigs.html?venue_id=21',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  /* `w.eval`, not `new Function`: the block has to see a `selectedGig`
     binding it can re-read, and the stubs have to be the ones it finds. */
  w.eval(
    'var selectedGig = null;\n'
    /* NOT `__alerts`: a `var` at eval top level becomes a window
       property, and the accessor below would overwrite the array with
       itself. */
    + 'var _ipAlerts = [];\n'
    + 'function isGigStartedToday(g) { return !!(g && g.started); }\n'
    + 'function isGigEndPassed(g) { return !!(g && g.ended); }\n'
    + 'function showAlert(m, t) { _ipAlerts.push({ m: m, t: t }); }\n'
    + block + '\n'
    + 'window.__setGig = function (g) { selectedGig = g; };\n'
    + 'window.__alerts = function () { return _ipAlerts; };\n');
  return w;
}

const UNDERWAY = { date: '2026-12-05', start_time: '19:00', started: true };
const OVER = { date: '2026-12-04', start_time: '19:00', started: true, ended: true };
const LATER = { date: '2026-12-20', start_time: '19:00' };

const off = (w, id) =>
  w.document.getElementById(id).classList.contains('gig-ip-off');

function press(w, id) {
  const before = w.__alerts().length;
  const el = w.document.getElementById(id);
  const ev = new w.MouseEvent('click', { bubbles: true, cancelable: true });
  el.dispatchEvent(ev);
  return { prevented: ev.defaultPrevented,
           alerted: w.__alerts().length > before,
           alert: w.__alerts()[w.__alerts().length - 1] };
}

/* ── 1. a night under way: everything off but the keepers ───────────── */
{
  const w = boot();
  w.__setGig(UNDERWAY);
  w._gfLockGigModalIfUnderway();

  ok('[off] the per-slot cancel is greyed', off(w, 'slotCancel'));
  ok('[off] Rate Artist too -- the review gate wants a PAST gig, so it '
     + 'could only ever 403 tonight', off(w, 'rate'));
  ok('[off] Publish This Gig', off(w, 'publishGigBtn'));
  /* 2026-12-05, the owner: keep the Flyer. A flyer is the night's
     poster, not a term of the booking, and tonight is exactly when a
     venue wants it on a screen. */
  ok('[live] the Flyer editor, kept by data-ip-keep in the markup',
     !off(w, 'flyerGigBtn'));
  /* A sweep, not a list: a control this file has not met yet is locked
     by default, which is the whole reason it is a sweep. */
  ok('[off] and a button added tomorrow, with no handler to recognise',
     off(w, 'future'));
  ok('[off] it is aria-disabled, not `disabled`',
     w.document.getElementById('rate').getAttribute('aria-disabled') === 'true'
     && w.document.getElementById('rate').disabled === false,
     String(w.document.getElementById('rate').disabled));
  ok('[off] and carries the reason as hover text',
     /has started/.test(w.document.getElementById('rate').getAttribute('title') || ''),
     w.document.getElementById('rate').getAttribute('title'));

  ok('[live] Close stays -- a modal whose dismiss is greyed is a trap',
     !off(w, 'cancelGig'));
  ok('[live] Message Artist, per slot', !off(w, 'msgSlot'));
  ok('[live] Message Artist, the modal-level one kept by data-ip-keep',
     !off(w, 'msgArtistGigBtn'));
  ok('[live] Add Door Receipts -- it APPEARS because the slot started, '
     + 'and it is how the night settles', !off(w, 'door'));
  ok('[live] View Waitlist, a read-only list', !off(w, 'wl'));
  ok('[live] Update Notes, which posts to its own ungated endpoint',
     !off(w, 'notes'));

  /* THE WAY OUT IS RECOGNISED TWICE, by id and by word, and both arms
     are load-bearing: `#cancelGig` is relabelled by several paths
     ("Close", "Cancel"), and the dialogs this file builds by hand carry
     an unnamed × with no id at all. Either arm alone leaves some
     modal with a greyed dismiss, which is a trap. */
  w.document.getElementById('cancelGig').textContent = 'Cancel';
  const bare = w.document.createElement('button');
  bare.textContent = '×';
  w.document.querySelector('.modal-actions').appendChild(bare);
  w._gfLockGigModalIfUnderway();
  ok('[live] Close stays live under another label',
     !off(w, 'cancelGig'), w.document.getElementById('cancelGig').className);
  ok('[live] and an unnamed × with no id stays live too',
     !bare.classList.contains('gig-ip-off'), bare.className);
}

/* ── 2. pressing one says why ────────────────────────────────────────── */
{
  const w = boot();
  w.__setGig(UNDERWAY);
  w._gfLockGigModalIfUnderway();

  let r = press(w, 'slotCancel');
  ok('[press] a locked control does not fire', r.prevented);
  ok('[press] and says why', r.alerted && /has started/.test(r.alert.m),
     r.alert && r.alert.m);
  ok('[press] under the title the modal already uses',
     r.alert && r.alert.t === 'Gig In Progress', r.alert && r.alert.t);
  /* A refusal that explains nothing reads as a broken screen, and the
     three live controls have to be NAMED or the sentence reads as "you
     can do nothing" while three things still work. */
  ok('[press] naming what still works',
     /message the artist/i.test(r.alert.m) && /door receipts/i.test(r.alert.m)
     && /flyer/i.test(r.alert.m), r.alert.m);

  r = press(w, 'msgSlot');
  ok('[press] a keeper is not intercepted', !r.prevented && !r.alerted);
  r = press(w, 'cancelGig');
  ok('[press] and neither is Close', !r.prevented && !r.alerted);
}

/* ── 3. it must not latch ────────────────────────────────────────────── */
/* The same `#gigModal` serves every night. A lock left on is the inverse
   of the bug being fixed, and the worse direction: the venue cannot
   cancel a gig NEXT MONTH and nothing on screen explains it. */
{
  const w = boot();
  w.__setGig(UNDERWAY);
  w._gfLockGigModalIfUnderway();
  ok('[latch] locked while the gig is on', off(w, 'slotCancel'));

  w.__setGig(LATER);
  w._gfLockGigModalIfUnderway();
  ok('[latch] a later night clears the grey', !off(w, 'slotCancel'));
  ok('[latch] and the hover text with it',
     !w.document.getElementById('slotCancel').getAttribute('title'),
     w.document.getElementById('slotCancel').getAttribute('title'));
  ok('[latch] and the aria flag',
     !w.document.getElementById('slotCancel').getAttribute('aria-disabled'));
  let r = press(w, 'slotCancel');
  ok('[latch] and the click goes through', !r.prevented && !r.alerted);

  /* A night that has ENDED is not "in progress" either -- that is the
     state Rate Artist and the cancel-payment window are FOR. */
  w.__setGig(OVER);
  w._gfLockGigModalIfUnderway();
  ok('[latch] a finished night is not locked', !off(w, 'rate'));
  /* And no gig at all falls OPEN: the server still refuses the edit, and
     a dead modal is worse than a button that 409s. */
  w.__setGig(null);
  w._gfLockGigModalIfUnderway();
  r = press(w, 'slotCancel');
  ok('[latch] an unknown gig falls open', !r.prevented && !r.alerted);
}

/* ── 4. it is actually called, and from inside a function ───────────── */
/* The lock is unreachable unless each render path calls it, and the first
   draft of one call landed one brace too late -- at the top of the
   page's DOMContentLoaded body, where it runs ONCE at load and never
   again. Both orderings contain the same line, so this has to measure
   where it is, not whether it is there. */
{
  const lines = src.split('\n');
  const calls = [];
  lines.forEach((l, i) => {
    if (l.indexOf('_lockGigModalIfUnderway();') >= 0) {
      calls.push({ n: i + 1, indent: l.length - l.replace(/^\s+/, '').length });
    }
  });
  ok('[wire] three render paths call it', calls.length === 3,
     JSON.stringify(calls));
  ok('[wire] every call is nested inside a function, not at the top of '
     + 'the page closure', calls.every((c) => c.indent >= 4),
     JSON.stringify(calls));

  const page = fs.readFileSync(PAGE, 'utf8');
  ok('[wire] the page paints the locked state',
     /#gigModal\s+\.gig-ip-off\s*\{[^}]*opacity/.test(page),
     'no #gigModal .gig-ip-off rule');
  /* THREE CUES. The owner is colour-blind, so a grey wash alone is the
     weakest of them: the opacity drops it out of the reading order,
     `grayscale` kills the red/green/cyan that tell these buttons apart,
     and `not-allowed` answers before the press. */
  const rule = (page.match(/#gigModal\s+\.gig-ip-off\s*\{[^}]*\}/) || [''])[0];
  ok('[wire] with all three cues, not just the colour',
     /opacity/.test(rule) && /grayscale/.test(rule)
     && /cursor:\s*not-allowed/.test(rule), rule.replace(/\s+/g, ' '));
  ok('[wire] and the modal-level Message Artist is marked a keeper in '
     + 'the markup', /id="msgArtistGigBtn"[^>]*data-ip-keep="1"/.test(page));
  /* The Flyer's handler IS a function name in an onclick, but not one on
     `_IP_LIVE_FNS` -- it opens `window.flyerEditor`, not a named page
     function -- so the attribute is the only thing keeping it live, and
     the fixture above would go on passing with it gone from the page. */
  ok('[wire] and so is the Flyer',
     /id="flyerGigBtn"[^>]*data-ip-keep="1"/.test(page));
}

console.log('');
if (fail === 0 && pass !== EXPECTED_CHECKS) {
  console.log('FAIL  ran ' + pass + ' checks, not ' + EXPECTED_CHECKS);
  process.exit(1);
}
console.log(fail === 0 ? 'ALL PASS (' + pass + ')' : fail + ' FAILED');
process.exit(fail === 0 ? 0 : 1);
