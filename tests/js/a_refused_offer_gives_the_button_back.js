/* A refused Offer Slot leaves the button pressable.
 *
 * 2026-12-06. `_gmInvite`'s `send` disabled the button and relabelled it
 * "Offering…" so a second press could not send a second offer, and
 * nothing put it back on a refusal -- so a 409 left a dead button under a
 * red message. The two sibling handlers, `onAsk` in `venue-lineup.js` and
 * `_gmNudge` here, both restore and both carry the same comment about
 * why: the common refusals are temporary from the venue's side (a draft
 * it can publish, a card it can fix) and a dead button beside advice is
 * where the venue gets stranded.
 *
 * Found while tracing the gig 790 report, where the refusal itself was
 * the bug. It is the same class as the revoke-offer report of 2026-11-25:
 * the work does not land, nothing visibly changes, and the user presses
 * again.
 *
 * The caller could not fix this itself -- `_gmRosterPost` is async and
 * the press handler does not await it, so there is no catch on that
 * side -- which is why the restore is a callback `_gmRosterPost` invokes.
 *
 *   node tests/js/a_refused_offer_gives_the_button_back.js
 *
 * It drives the REAL `_gmInvite` and the REAL `_gmRosterPost`, sliced out
 * of `gig-modal.js`, because the defect was entirely in the interaction
 * between them: either one read on its own looks correct.
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');

let failures = 0;
let ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
const MIN_CHECKS = 14;

const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gig-modal.js'), 'utf8');

/* Brace-matched from a named start, never a fixed window or a slice to
   the next `function` -- both widen or truncate silently (CLAUDE.md). */
function sliceFrom(src, needle, openChar) {
  const at = src.indexOf(needle);
  if (at < 0) throw new Error('not found: ' + needle);
  let i = src.indexOf(openChar, at);
  let depth = 0;
  for (let j = i; j < src.length; j++) {
    if (src[j] === '{') depth++;
    else if (src[j] === '}') {
      depth--;
      if (depth === 0) return src.slice(at, j + 1);
    }
  }
  throw new Error('unbalanced: ' + needle);
}

const inviteSrc = sliceFrom(SRC, 'window._gmInvite = function', '{');
const postSrc = sliceFrom(SRC, 'async function _gmRosterPost', '{');
check('the two real functions were found',
      inviteSrc.length > 200 && postSrc.length > 200);
/* The restore has to reach the button through `_gmRosterPost`; if the
   parameter is gone the slice still evaluates and every behavioral
   assertion below would pass against a hardcoded restore in `send`. */
check('_gmRosterPost still takes the restore callback',
      /async function _gmRosterPost\(path, payload, verb, onFail\)/
        .test(postSrc));

/* One run. `status` is what the fetch answers; a non-ok response is the
   refusal path. Returns the button's state after everything settles. */
async function run(status, detail) {
  const btn = { disabled: false, textContent: 'Offer Slot', title: '' };
  const statusEl = { textContent: '', style: { color: '' } };
  const seen = { posts: [], confirmed: false, reopened: 0 };
  const sb = {
    document: {
      getElementById: (id) => (id === 'gigRosterStatus' ? statusEl : null),
    },
    fetch: async (url, o) => {
      seen.posts.push({ url: url, body: JSON.parse(o.body) });
      return {
        ok: status >= 200 && status < 300,
        status: status,
        json: async () => (detail ? { detail: detail } : {}),
      };
    },
    parseInt: parseInt,
    JSON: JSON,
    console: console,
    /* A module-level `let` in gig-modal.js that the slice does not carry.
       Passed explicitly because `_gmRosterPost`'s SUCCESS branch reads it
       before anything else -- left out, that read is a `ReferenceError`
       which lands in the same catch as a refusal, and the success case
       silently exercises the failure path instead. Null is the real shape
       on the shared modal, where the panel is not separately mounted. */
    _rosterMount: null,
  };
  sb.window = {
    /* Auto-confirm, so the test exercises the SEND and not the dialog --
       `a_hand_booked_venue_opens_nothing.js` covers the wording. */
    showConfirm: (title, body, onYes) => { seen.confirmed = true; onYes(); },
    _gmReopen: () => { seen.reopened++; },
    gfLineupRow: { markAsked: () => {}, TEXT: { offerLabel: 'Offer Slot' } },
  };
  const names = Object.keys(sb);
  const body = postSrc + ';\n' + inviteSrc + ';\n'
             + 'return window._gmInvite;';
  // eslint-disable-next-line no-new-func
  const invite = new Function(...names, body)(...names.map((n) => sb[n]));
  invite(21, 790, 3, 1157, btn, 'Fifty Proof', 'Slot 2');
  /* The press handler does not await the POST -- that is the whole reason
     the restore cannot live in `send` -- so settle the microtasks. */
  for (let i = 0; i < 20; i++) await Promise.resolve();
  await new Promise((r) => setTimeout(r, 0));
  return { btn: btn, status: statusEl, seen: seen };
}

(async () => {
  console.log('\n-- a 409 gives the button back --');
  let r = await run(409, 'The invite did not go out: the slot is no longer open.');
  check('the offer was actually attempted',
        r.seen.posts.length === 1
        && /\/lineup\/invite$/.test(r.seen.posts[0].url),
        JSON.stringify(r.seen.posts));
  check('the button is pressable again', r.btn.disabled === false,
        'disabled=' + r.btn.disabled);
  check('and it says what it said before, not "Offering…"',
        r.btn.textContent === 'Offer Slot', r.btn.textContent);
  /* The message is the half that already worked, and it must survive the
     restore -- it is the only thing telling the venue what happened. */
  check('the server\'s own sentence is on screen',
        /no longer open/.test(r.status.textContent), r.status.textContent);
  check('in red', r.status.style.color === '#ef4444', r.status.style.color);

  console.log('\n-- any refusal, not just the one with a detail --');
  r = await run(500, null);
  check('a bare 500 restores it too', r.btn.disabled === false
        && r.btn.textContent === 'Offer Slot',
        r.btn.textContent + ' disabled=' + r.btn.disabled);
  check('and still says something', r.status.textContent.length > 0,
        r.status.textContent);

  console.log('\n-- but a SENT offer does not get the button back --');
  /* The opposite error, and the reason the restore is on the failure path
     only: on success the panel is re-read and the row is replaced
     wholesale, so re-enabling would briefly re-offer a send that has
     already gone -- a second press being exactly what the disable is for. */
  r = await run(200, null);
  check('the offer went', r.seen.posts.length === 1);
  check('the button was NOT re-enabled', r.btn.disabled === true,
        'disabled=' + r.btn.disabled);
  check('and still reads "Offering…" until the panel repaints',
        /Offering/.test(r.btn.textContent), r.btn.textContent);
  check('the panel was re-read', r.seen.reopened === 1,
        'reopened=' + r.seen.reopened);

  console.log('\n-- the siblings still restore, which is the rule --');
  /* Pinned so the three handlers cannot drift apart again. `onAsk` is in
     another file; both are read as source because their restores sit in
     `catch` blocks that a behavioral harness would have to fake three
     different transports to reach. */
  const nudge = sliceFrom(SRC, 'window._gmNudge = async function', '{');
  check('_gmNudge re-enables its button',
        /btn\.disabled = false/.test(nudge), 'the modal nudge strands it');
  const VL = fs.readFileSync(
    path.join(ROOT, 'app/static/js/venue-lineup.js'), 'utf8');
  const onAsk = sliceFrom(VL, 'async function onAsk(btn)', '{');
  check('venue-lineup.js onAsk re-enables its button',
        /btn\.disabled = false/.test(onAsk), 'the board ask strands it');
  const onOffer = sliceFrom(VL, 'function onOffer(btn)', '{');
  check('venue-lineup.js onOffer re-enables its button',
        /btn\.disabled = false/.test(onOffer), 'the board offer strands it');

  if (ran < MIN_CHECKS) {
    console.log('\nONLY ' + ran + ' of ' + MIN_CHECKS + ' assertions ran');
    process.exitCode = 1;
  } else if (failures) {
    console.log('\n' + failures + ' FAILED');
    process.exitCode = 1;
  } else {
    console.log('\nALL PASS');
  }
})();
