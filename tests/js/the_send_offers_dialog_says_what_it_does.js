/**
 * The send-offers confirmation says what sending does, shows the whole
 * line-up with each name's state, and lets the venue choose how long the
 * acts have to answer.
 *
 * 2026-11-23, the owner, on the "Send Offers for This Night" button:
 *
 *   *"what's this for? Is this the nudge button we talked about? It
 *   should have the same functionality as other modal that shows all
 *   preferred artists, and show any results next to their name (No
 *   Reply) or (Marked as Available), etc... 'Send offers to Test Artist
 *   New for this date? Each one gets an email they can accept or
 *   decline. This cannot be un-sent.' this text doesn't say what this
 *   is for. i guess this let's the artist have the date if they
 *   respond? don't like that."*
 *
 * and, choosing to keep the accept step:
 *
 *   *"can we make the timeframe user adjustable? 24 hours is too fast.
 *   the user might be ok with 2 weeks! if we have it on this offer
 *   popup, default to 7 days, but make it editable."*
 *
 * The fear came from a sentence that never said what happens when an act
 * does NOT accept. An act can only accept the slot this venue picked it
 * for, and a decline offers the slot to nobody -- the hold rotation only
 * sees `source='hold'` rows, and the acts that were not picked are still
 * `source='availability'`. Both facts are copy now, and asserted here.
 *
 * Driven through `window.gfSendOffersDialog`, the one function BOTH
 * surfaces open (the gig modal's bubble and the Line-up tab).
 *
 * Run: node tests/js/the_send_offers_dialog_says_what_it_does.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const ROWSRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-lineup-row.js'), 'utf8');
const MODAL = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gig-modal.js'), 'utf8');

let failures = 0;
let ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
const MIN_CHECKS = 45;
let crashed = null;
process.on('uncaughtException', (e) => { crashed = e; process.exitCode = 1; });
process.on('exit', () => {
  if (crashed) {
    console.log('\nCRASHED after ' + failures + ' failure(s): ' + crashed.stack);
    process.exitCode = 1;
    return;
  }
  if (ran < MIN_CHECKS) {
    console.log('\nONLY ' + ran + ' of ' + MIN_CHECKS + ' assertions ran '
                + '-- the file stopped early, so a pass means nothing');
    process.exitCode = 1;
    return;
  }
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else console.log('\nALL PASS');
});

const GIG_ID = 900;
const VENUE_ID = 20;

/* A night far enough out that the window is never clamped, unless a
   block says otherwise. */
const FAR = '2099-06-01';
const iso = (d) => d.getFullYear() + '-'
  + String(d.getMonth() + 1).padStart(2, '0') + '-'
  + String(d.getDate()).padStart(2, '0');

/* An act that answered. Defaults to available-but-not-picked, which is
   the state that must NOT be sendable: you pick a slot first. */
function answered(over) {
  return Object.assign({
    artist_id: 410, artist_name: 'Answered Act',
    artist_type: 'Live Band', band_formats: 'Full Band', styles: 'Rock',
    city: 'Shawnee', state: 'KS',
    picked: false, picked_slot_number: null, picked_slot_start: null,
    needs_reaffirm: false, already_on_this_gig: false,
    matches_a_slot: true,
    matching_slots: [{ slot_id: 9701, slot_number: 1,
                       start_time: '19:00', end_time: '21:00' }],
  }, over || {});
}

/* An act that has not answered. */
function waiting(over) {
  return Object.assign({
    artist_id: 420, artist_name: 'Silent Act',
    artist_type: 'Live Band', band_formats: 'Full Band', styles: 'Rock',
    city: 'Shawnee', state: 'KS',
    matches_a_slot: true, can_nudge: true, nudged_at: null,
    matching_slots: [{ slot_id: 9701, slot_number: 1,
                       start_time: '19:00', end_time: '21:00' }],
  }, over || {});
}

function build() {
  const dom = new JSDOM('<!doctype html><html><body></body></html>', {
    url: 'http://localhost/app/venue-create-gigs.html?venue_id=' + VENUE_ID,
    runScripts: 'outside-only', pretendToBeVisual: true,
  });
  const w = dom.window;
  w.eval(ROWSRC);
  w.eval(MODAL);
  return w;
}

/* Opens the dialog without answering it, so the rendered content can be
   read while the promise is still pending. */
function open(w, roster, awaitingList, date) {
  let seen = null;
  w.showConfirm = function (title, message, onConfirm, onCancel, o) {
    seen = { title: title, opts: o || {} };
  };
  const promise = w.gfSendOffersDialog({
    id: GIG_ID, venue_id: VENUE_ID, date: date || FAR, is_draft: false,
    availability_roster: roster || [],
    availability_awaiting: awaitingList || [],
  });
  return { seen: seen, promise: promise,
           content: (seen && seen.opts.content) || null };
}

const boxes = (c) =>
  Array.from(c.querySelectorAll('input[type="checkbox"]'));
const buttons = (c) => Array.from(c.querySelectorAll('button'));
const selects = (c) => Array.from(c.querySelectorAll('select'));
const flat = (c) => String(c.textContent || '').replace(/\s+/g, ' ').trim();
const rowFor = (c, name) => {
  const r = Array.from(c.querySelectorAll('label')).find(
    (x) => String(x.textContent || '').includes(name));
  return String((r || {}).textContent || '').replace(/\s+/g, ' ');
};

(async function main() {
  const w0 = build();
  const T = w0.gfLineupRow.TEXT;
  check('the dialog is exported',
        typeof w0.gfSendOffersDialog === 'function');

  console.log('\n-- it says what sending actually does --');
  {
    const w = build();
    const o = open(w, [answered({ picked: true, picked_slot_number: 1,
                                  picked_slot_start: '19:00' })], []);
    const txt = flat(o.content);
    /* The one thing the old sentence never said, and the only thing the
       venue needs at that moment. */
    check('it says accepting is what BOOKS them',
          /Accepting is what BOOKS them/.test(txt), txt);
    /* The owner's fear -- *"i guess this let's the artist have the date
       if they respond? don't like that"* -- was about what happens when
       they do NOT. */
    check('it says the slot is held for them',
          /slot is held for them/.test(txt), txt);
    check('it says nobody else can take it meanwhile',
          /Nobody else can take it/.test(txt), txt);
    check('it says a decline offers the slot to nobody automatically',
          /offered to nobody automatically/.test(txt), txt);
    check('it still says this cannot be un-sent',
          /cannot be un-sent/.test(txt), txt);
    check('the sentence is the shared constant, not typed here',
          txt.includes(T.sendOffersNote.slice(0, 60)), txt);
    /* It must not claim the act can take a date it was not picked for,
       which is the thing that is NOT true. */
    check('it does not say an artist can claim the date',
          !/claim/i.test(txt), txt);
    /* 2026-11-30, the owner: *"i would like these two paths to tell user
       exactly what happens when pushing"*. `sendOffersNote` covers the
       acts that ARE ticked and what a decline does; every other name in
       this dialog was unaccounted for, and those are the ones the venue
       is looking at while it decides. */
    check('it says what happens to the acts left un-ticked',
          /un-ticked are not told/.test(txt), txt);
    check('and that they stay available for the date',
          /stay on your list as available for this date/.test(txt), txt);
    check('that sentence is the shared constant too',
          txt.includes(T.untickedNote.slice(0, 50)), txt);
  }

  console.log('\n-- the whole line-up, with each state beside the name --');
  {
    const w = build();
    const o = open(w, [
      answered({ artist_id: 410, artist_name: 'Picked Act',
                 picked: true, picked_slot_number: 2,
                 picked_slot_start: '21:30' }),
      answered({ artist_id: 411, artist_name: 'Just Available' }),
      answered({ artist_id: 412, artist_name: 'Already Playing',
                 already_on_this_gig: true }),
      answered({ artist_id: 413, artist_name: 'Changed Night',
                 picked: true, picked_slot_number: 1,
                 picked_slot_start: '19:00', needs_reaffirm: true }),
    ], [
      waiting({ artist_id: 420, artist_name: 'No Reply' }),
      waiting({ artist_id: 421, artist_name: 'Wrong Type',
                matches_a_slot: false, matching_slots: [] }),
    ]);
    check('all six are listed', boxes(o.content).length === 6,
          String(boxes(o.content).length));

    const byId = {};
    boxes(o.content).forEach((b) => { byId[b.value] = b; });
    check('the picked act is ticked and sendable',
          byId['410'].checked === true && byId['410'].disabled === false);
    check('and its row names the slot',
          /Slot 2/.test(rowFor(o.content, 'Picked Act')),
          rowFor(o.content, 'Picked Act'));

    /* Available but not picked: `finalize` sends to PICKS, so a tick
       here would be an offer that never goes out. */
    check('an available act that was not picked cannot be sent',
          byId['411'].disabled === true && byId['411'].checked === false);
    check('and is told to pick a slot first',
          rowFor(o.content, 'Just Available').includes(T.sendRowAvailable),
          rowFor(o.content, 'Just Available'));

    check('an act already playing cannot be sent',
          byId['412'].disabled === true);
    check('and its row says so',
          rowFor(o.content, 'Already Playing').includes(T.sendRowPlaying),
          rowFor(o.content, 'Already Playing'));

    /* `_why_not_sendable` refuses a pick whose night changed after the
       act answered, so offering the tick would be a silent skip in the
       report. */
    check('a pick that must confirm again cannot be sent',
          byId['413'].disabled === true && byId['413'].checked === false);
    check('and its row says why',
          rowFor(o.content, 'Changed Night').includes(T.sendRowReaffirm),
          rowFor(o.content, 'Changed Night'));

    check('an act that has not answered cannot be sent',
          byId['420'].disabled === true);
    check('and its row says so',
          rowFor(o.content, 'No Reply').includes(T.sendRowNoReply),
          rowFor(o.content, 'No Reply'));

    check('an act that does not fit the night cannot be sent',
          byId['421'].disabled === true);
    /* The same sentence the ask dialog uses for the same verdict -- one
       speller, so the two dialogs cannot describe one act differently. */
    check('and its row carries the shared no-fit reason',
          rowFor(o.content, 'Wrong Type').includes(T.askRowNofit),
          rowFor(o.content, 'Wrong Type'));

    check('the sendable act is first in the list',
          boxes(o.content)[0].value === '410',
          boxes(o.content).map((b) => b.value).join(','));
    check('the count is denominated in the sendable one',
          /1 of 1 selected/.test(flat(o.content)), flat(o.content));
    check('and the greyed list is explained',
          flat(o.content).includes(T.sendBlockedNote.slice(0, 40)),
          flat(o.content));

    const confirm = (o.seen.opts.buttons || [])
      .find((b) => /send offers/i.test(b.text));
    confirm.onClick();
    const answer = await o.promise;
    check('only the picked act is sent an offer',
          JSON.stringify(answer.artist_ids) === '[410]',
          JSON.stringify(answer));
  }

  console.log('\n-- how long they have to answer --');
  {
    const w = build();
    const o = open(w, [answered({ picked: true, picked_slot_number: 1 })], []);
    const sel = selects(o.content)[0];
    check('a window selector is offered', !!sel);
    check('its label is the shared one',
          flat(o.content).includes(T.sendWindowLabel), flat(o.content));
    /* The owner's number. */
    check('it defaults to a week, not 24 hours',
          Number(sel.value) === 168, sel.value);
    check('and a fortnight is selectable',
          Array.from(sel.options).some((op) => Number(op.value) === 336),
          Array.from(sel.options).map((op) => op.value).join(','));
    check('every option is one of the shared choices',
          Array.from(sel.options).every((op) =>
            w.gfLineupRow.OFFER_WINDOW_CHOICES_HOURS
              .indexOf(Number(op.value)) >= 0),
          Array.from(sel.options).map((op) => op.value).join(','));
    check('the options are spelled by the shared speller',
          Array.from(sel.options).every((op) =>
            op.textContent === w.gfLineupRow.offerWindowText(Number(op.value))),
          Array.from(sel.options).map((op) => op.textContent).join(','));
    /* Far-off night: nothing is shortened, so the cap note must not
       appear -- a warning shown when nothing was capped is noise. */
    check('no cap note on a distant night',
          !flat(o.content).includes(T.sendWindowCapNote.slice(0, 30)),
          flat(o.content));

    sel.value = '336';
    const confirm = (o.seen.opts.buttons || [])
      .find((b) => /send offers/i.test(b.text));
    confirm.onClick();
    const answer = await o.promise;
    check('the chosen window is what comes back',
          answer.window_hours === 336, JSON.stringify(answer));
  }

  console.log('\n-- an offer cannot still be open after the night --');
  {
    /* Three days out: the server clamps whatever arrives, and the dialog
       must not offer a setting that would be silently shortened. */
    const w = build();
    const soon = iso(new Date(Date.now() + 3 * 86400000));
    const o = open(w, [answered({ picked: true, picked_slot_number: 1 })],
                   [], soon);
    const sel = selects(o.content)[0];
    const vals = Array.from(sel.options).map((op) => Number(op.value));
    check('nothing longer than the night itself is offered',
          vals.every((v) => v <= 72), vals.join(','));
    check('three days is still offered', vals.indexOf(72) >= 0, vals.join(','));
    check('and it defaults to the longest that fits',
          Number(sel.value) === 72, sel.value);
    check('the venue is told it was shortened',
          flat(o.content).includes(T.sendWindowCapNote.slice(0, 30)),
          flat(o.content));
  }

  console.log('\n-- Select All / Select None --');
  {
    const w = build();
    const o = open(w, [
      answered({ artist_id: 410, artist_name: 'One',
                 picked: true, picked_slot_number: 1 }),
      answered({ artist_id: 411, artist_name: 'Two',
                 picked: true, picked_slot_number: 2 }),
      answered({ artist_id: 412, artist_name: 'Not Picked' }),
    ], []);
    const toggle = buttons(o.content).find((b) =>
      new RegExp(T.selectAllLabel + '|' + T.selectNoneLabel)
        .test(b.textContent));
    check('a toggle is offered', !!toggle);
    check('both picks are ticked by default',
          boxes(o.content).filter((b) => b.checked).length === 2);
    check('the count says so', /2 of 2 selected/.test(flat(o.content)),
          flat(o.content));
    toggle.click();
    check('Select None clears them',
          boxes(o.content).filter((b) => b.checked).length === 0);
    check('and the count follows', /0 of 2 selected/.test(flat(o.content)),
          flat(o.content));
    toggle.click();
    check('Select All brings them back',
          boxes(o.content).filter((b) => b.checked).length === 2);
    check('and never ticks the act that was not picked',
          boxes(o.content).find((b) => b.value === '412').checked === false);

    const one = boxes(o.content).find((b) => b.value === '411');
    one.checked = false;
    one.dispatchEvent(new w.Event('change'));
    check('un-ticking one updates the count',
          /1 of 2 selected/.test(flat(o.content)), flat(o.content));
    const confirm = (o.seen.opts.buttons || [])
      .find((b) => /send offers/i.test(b.text));
    confirm.onClick();
    const answer = await o.promise;
    check('and only the ticked one is sent',
          JSON.stringify(answer.artist_ids) === '[410]',
          JSON.stringify(answer));
  }

  console.log('\n-- nothing picked: it says so and offers no send --');
  {
    const w = build();
    const o = open(w, [answered({ artist_name: 'Just Available' })],
                   [waiting({ artist_name: 'No Reply' })]);
    const txt = flat(o.content);
    check('it says nothing is picked yet',
          txt.includes(T.sendOffersNobody.slice(0, 40)), txt);
    check('and does not claim anything will be emailed',
          !/Accepting is what BOOKS them/.test(txt), txt);
    /* Nor advice about un-ticking, on a dialog with nothing to tick:
       the un-ticked sentence is about a choice this state does not
       offer, and a true sentence in the wrong place still reads as
       something the venue has to act on. */
    check('and no advice about un-ticking, where there is no ticking',
          !/un-ticked are not told/.test(txt), txt);
    /* The list still renders: it is what tells the venue who they could
       pick, which is the thing to do next. */
    check('the acts are still listed', boxes(o.content).length === 2);
    check('no window selector over a send that cannot happen',
          selects(o.content).length === 0);
    check('no Select All either',
          !buttons(o.content).some((b) =>
            new RegExp(T.selectAllLabel).test(b.textContent)));
    const labels = (o.seen.opts.buttons || []).map((b) => b.text);
    check('and no Send button at all', !labels.some((l) => /send/i.test(l)),
          JSON.stringify(labels));
    (o.seen.opts.buttons || [])[0].onClick();
    check('closing it answers null', (await o.promise) === null);
  }

  console.log('\n-- picked, but nothing sendable: still the nobody state --');
  {
    /* The other way into this branch, and the reason its sentence was
       rewritten. `_pickedNames` is non-empty here, so the button IS
       shown and the dialog opens -- but the pick cannot be sent,
       because `_why_not_sendable` refuses one whose night changed
       after the act answered. The old wording claimed nothing was
       picked, which was false. */
    const w = build();
    const o = open(w, [
      answered({ artist_id: 410, artist_name: 'Changed Night',
                 picked: true, picked_slot_number: 1,
                 picked_slot_start: '19:00', needs_reaffirm: true }),
    ], []);
    const txt = flat(o.content);
    check('it does not claim nothing is picked',
          !/Nothing is picked/i.test(txt), txt.slice(0, 200));
    check('it says nothing can be SENT yet',
          /can be sent an offer yet/i.test(txt), txt.slice(0, 200));
    check('and still no advice about un-ticking',
          !/un-ticked are not told/.test(txt), txt.slice(0, 300));
    check('and the row gives the real reason',
          rowFor(o.content, 'Changed Night').includes(T.sendRowReaffirm),
          rowFor(o.content, 'Changed Night'));
    check('no send button over a send that cannot happen',
          !(o.seen.opts.buttons || []).some((b) => /send/i.test(b.text)),
          JSON.stringify((o.seen.opts.buttons || []).map((b) => b.text)));
    (o.seen.opts.buttons || [])[0].onClick();
    check('and it answers null', (await o.promise) === null);
  }

  console.log('\n-- cancelling sends nothing --');
  {
    const w = build();
    const o = open(w, [answered({ picked: true, picked_slot_number: 1 })], []);
    const not = (o.seen.opts.buttons || [])
      .find((b) => /not yet/i.test(b.text));
    check('the cautious answer is offered', !!not);
    not.onClick();
    check('and it answers null', (await o.promise) === null);
  }
})().catch((e) => { crashed = e; process.exitCode = 1; });
