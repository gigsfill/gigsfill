/**
 * The two confirmation dialogs, driven against the REAL `gf-modals.js`.
 *
 * 2026-11-24, the owner: *"well you keep finding issues, so go again, do
 * another deep dive, think about it differently, click every possible
 * path, go through it."*
 *
 * The blind spot every other suite shares: they all install a
 * `showConfirm` STUB. So the option combinations these dialogs pass --
 * an HTMLElement `content`, an overriding `buttons` array, `tone: ''`,
 * `size: 'md'` -- had never once been handed to the module that has to
 * honor them, and neither had the module's own dismiss paths.
 *
 * Reading `_buildModal` found the bug this file now pins: the X and
 * Escape run NO button handler. Both go straight to `_closeOne`, which
 * calls `opts.onClose` and nothing else -- so a dialog that resolves its
 * Promise from a button's `onClick` closed with that promise PENDING,
 * and the `await` in `_gmAskArtists`, `_gmSendNight` and
 * `_wirePublishOneGig` never continued. Invisible, because not sending
 * is what cancelling does too.
 *
 * Run: node tests/js/the_dialogs_work_against_the_real_modal_layer.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const src = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');
const MODALS = src('app/static/js/gf-modals.js');
const ROWSRC = src('app/static/js/gf-lineup-row.js');
const MODAL = src('app/static/js/gig-modal.js');

let failures = 0;
let ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
const MIN_CHECKS = 55;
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
const FAR = '2099-06-01';

function act(over) {
  return Object.assign({
    artist_id: 410, artist_name: 'Askable Act',
    artist_type: 'Live Band', band_formats: 'Full Band', styles: 'Rock',
    city: 'Shawnee', state: 'KS',
    matches_a_slot: true, can_nudge: true, nudged_at: null,
    picked: false, needs_reaffirm: false, already_on_this_gig: false,
    matching_slots: [{ slot_id: 9701, slot_number: 1,
                       start_time: '19:00', end_time: '21:00' }],
  }, over || {});
}

/* A real window with the real modal layer in it. `pretendToBeVisual` so
   gf-modals' safety-net IIFE can call `getComputedStyle`. */
function build() {
  const dom = new JSDOM('<!doctype html><html><body></body></html>', {
    url: 'http://localhost/app/venue-create-gigs.html?venue_id=' + VENUE_ID,
    runScripts: 'outside-only', pretendToBeVisual: true,
  });
  const w = dom.window;
  w.eval(MODALS);
  w.eval(ROWSRC);
  w.eval(MODAL);
  return w;
}

const overlays = (w) =>
  Array.from(w.document.querySelectorAll('.gfm-modal-overlay'));
const top = (w) => overlays(w)[overlays(w).length - 1] || null;
const footerButtons = (w) => {
  const o = top(w);
  return o ? Array.from(o.querySelectorAll('.gfm-modal-footer button')) : [];
};
const pressByText = (w, re) => {
  const b = footerButtons(w).find((x) => re.test(x.textContent));
  if (!b) {
    check('a footer button matching ' + re + ' exists', false,
          footerButtons(w).map((x) => x.textContent).join(' | '));
    return false;
  }
  b.click();
  return true;
};
/* `_closeOne` removes the overlay on a 160ms timer. */
const settle = (w) => new Promise((r) => w.setTimeout(r, 260));

/* A promise that must NOT resolve. Returns the sentinel when it does
   not -- which is how a pending `await` is detected rather than hung
   on, the failure that made this whole bug invisible. */
const PENDING = Symbol('pending');
function within(w, promise, ms) {
  return Promise.race([
    promise,
    new Promise((r) => w.setTimeout(() => r(PENDING), ms || 500)),
  ]);
}

(async function main() {
  const w0 = build();
  check('the real modal layer is loaded',
        typeof w0.showConfirm === 'function'
        && typeof w0.showStyledModal === 'function');
  check('and both dialogs are exported',
        typeof w0.gfAskArtistsDialog === 'function'
        && typeof w0.gfSendOffersDialog === 'function');

  const DIALOGS = [
    ['the ask dialog', (w) => w.gfAskArtistsDialog({
      id: GIG_ID, venue_id: VENUE_ID, is_draft: false, date: FAR,
      availability_awaiting: [act({})], availability_roster: [] }),
      /Send Asks/i, (a) => Array.isArray(a) && a.length === 1],
    ['the send-offers dialog', (w) => w.gfSendOffersDialog({
      id: GIG_ID, venue_id: VENUE_ID, is_draft: false, date: FAR,
      availability_roster: [act({ picked: true, picked_slot_number: 1,
                                  picked_slot_start: '19:00' })],
      availability_awaiting: [] }),
      /Send Offers/i, (a) => a && Array.isArray(a.artist_ids)
                            && a.artist_ids.length === 1],
  ];

  for (const [name, open, confirmRe, goodAnswer] of DIALOGS) {
    console.log('\n-- ' + name + ': it really reaches the modal layer --');
    {
      const w = build();
      const p = open(w);
      check(name + ' puts one overlay in the document',
            overlays(w).length === 1, String(overlays(w).length));
      const o = top(w);
      /* `content` is an HTMLElement, which `_buildModal` appends rather
         than assigning as innerHTML. If that branch were ever changed
         to a string assignment the rows would vanish. */
      check(name + ' has its real body in the DOM',
            o.querySelectorAll('.gfm-modal-body input[type="checkbox"]')
              .length === 1);
      /* `opts.buttons` must OVERRIDE the pair `showConfirm` builds --
         otherwise the venue is offered a generic "Confirm". */
      const labels = footerButtons(w).map((b) => b.textContent);
      check(name + ' shows its own buttons, not Cancel/Confirm',
            labels.length === 2 && !labels.includes('Confirm'),
            JSON.stringify(labels));
      check(name + ' names the action on the primary button',
            confirmRe.test(labels[1]), JSON.stringify(labels));
      /* `tone: ''` must not produce a class of its own. */
      check(name + ' has no bogus tone class',
            !/gfm-modal--(undefined|null|$)/.test(
              o.querySelector('.gfm-modal').className),
            o.querySelector('.gfm-modal').className);
      check(name + ' is sized as asked',
            /gfm-modal--md/.test(o.querySelector('.gfm-modal').className),
            o.querySelector('.gfm-modal').className);

      pressByText(w, confirmRe);
      const answer = await within(w, p);
      check(name + ' answers when confirmed', goodAnswer(answer),
            JSON.stringify(answer));
      await settle(w);
      check(name + ' and the overlay is gone', overlays(w).length === 0,
            String(overlays(w).length));
    }

    console.log('\n-- ' + name + ': every way out answers it --');
    {
      /* Cancel. */
      const w = build();
      const p = open(w);
      pressByText(w, /Cancel|Not Yet/i);
      check(name + ' cancel answers null',
            (await within(w, p)) === null);
    }
    {
      /* ESCAPE. The bug this file was written for: `_buildModal` wires
         it straight to `_closeOne`, which runs no button handler. */
      const w = build();
      const p = open(w);
      const ev = new w.KeyboardEvent('keydown', { key: 'Escape' });
      w.document.dispatchEvent(ev);
      const answer = await within(w, p, 600);
      check(name + ' Escape answers null, rather than leaving the '
            + 'await pending forever',
            answer === null,
            answer === PENDING ? 'PENDING -- the promise never settled'
                               : JSON.stringify(answer));
      await settle(w);
      check(name + ' and Escape really closed it', overlays(w).length === 0);
    }
    {
      /* The X. Same path, different trigger. */
      const w = build();
      const p = open(w);
      const x = top(w).querySelector('.gfm-modal-close');
      check(name + ' offers an X', !!x);
      x.click();
      const answer = await within(w, p, 600);
      check(name + ' the X answers null',
            answer === null,
            answer === PENDING ? 'PENDING -- the promise never settled'
                               : JSON.stringify(answer));
    }
  }

  console.log('\n-- Select All does not close the modal --');
  {
    /* A `<button>` inside a modal body that closed the dialog, or
       submitted something, would make the toggle unusable -- and no
       stubbed test could see it, because the stub has no modal to
       close. */
    const w = build();
    const p = w.gfAskArtistsDialog({
      id: GIG_ID, venue_id: VENUE_ID, is_draft: false, date: FAR,
      availability_awaiting: [act({ artist_id: 410, artist_name: 'One' }),
                              act({ artist_id: 411, artist_name: 'Two' })],
      availability_roster: [] });
    const o = top(w);
    const toggle = Array.from(o.querySelectorAll('.gfm-modal-body button'))
      .find((b) => /select/i.test(b.textContent));
    check('the toggle is in the real modal body', !!toggle);
    const boxes = () => Array.from(
      o.querySelectorAll('.gfm-modal-body input[type="checkbox"]'));
    check('both acts start ticked',
          boxes().filter((b) => b.checked).length === 2);
    toggle.click();
    check('clicking it does NOT close the modal', overlays(w).length === 1,
          String(overlays(w).length));
    check('and it cleared the ticks',
          boxes().filter((b) => b.checked).length === 0);
    check('the count in the real DOM followed',
          /0 of 2 selected/.test(o.textContent), o.textContent.slice(0, 200));
    toggle.click();
    check('and again re-ticks them',
          boxes().filter((b) => b.checked).length === 2);

    /* Un-tick one through the real DOM, the way a person does: click the
       label, not the box. */
    const row = Array.from(o.querySelectorAll('.gfm-modal-body label'))
      .find((l) => /Two/.test(l.textContent));
    const box2 = row.querySelector('input');
    box2.click();
    check('clicking a row un-ticks that act', box2.checked === false);
    check('and the count followed',
          /1 of 2 selected/.test(o.textContent), o.textContent.slice(0, 200));
    pressByText(w, /Send Asks/i);
    const answer = await within(w, p);
    check('only the still-ticked act is answered',
          JSON.stringify(answer) === '[410]', JSON.stringify(answer));
  }

  console.log('\n-- a greyed row cannot be ticked in the real DOM --');
  {
    const w = build();
    const p = w.gfSendOffersDialog({
      id: GIG_ID, venue_id: VENUE_ID, is_draft: false, date: FAR,
      availability_roster: [
        act({ artist_id: 410, artist_name: 'Picked',
              picked: true, picked_slot_number: 1 }),
        act({ artist_id: 411, artist_name: 'Not Picked' })],
      availability_awaiting: [] });
    const o = top(w);
    const row = Array.from(o.querySelectorAll('.gfm-modal-body label'))
      .find((l) => /Not Picked/.test(l.textContent));
    const box = row.querySelector('input');
    check('the un-picked act is disabled', box.disabled === true);
    box.click();                      /* a real click on a disabled box */
    check('and clicking it changes nothing', box.checked === false);
    row.click();                      /* and on its label */
    check('nor does clicking its row', box.checked === false);
    pressByText(w, /Send Offers/i);
    const answer = await within(w, p);
    check('it is not in the answer',
          JSON.stringify(answer.artist_ids) === '[410]',
          JSON.stringify(answer));
  }

  console.log('\n-- the window selector is read from the real DOM --');
  {
    const w = build();
    const p = w.gfSendOffersDialog({
      id: GIG_ID, venue_id: VENUE_ID, is_draft: false, date: FAR,
      availability_roster: [act({ picked: true, picked_slot_number: 1 })],
      availability_awaiting: [] });
    const o = top(w);
    const sel = o.querySelector('.gfm-modal-body select');
    check('the selector is in the modal body', !!sel);
    check('and defaults to a week', Number(sel.value) === 168, sel.value);
    /* Change it the way a person does, then confirm: the value must be
       read at CONFIRM time, not captured when the dialog was built. */
    sel.value = '336';
    sel.dispatchEvent(new w.Event('change'));
    pressByText(w, /Send Offers/i);
    const answer = await within(w, p);
    check('the changed window is what comes back',
          answer.window_hours === 336, JSON.stringify(answer));
  }

  console.log('\n-- nothing picked: the real dialog offers no send --');
  {
    const w = build();
    const p = w.gfSendOffersDialog({
      id: GIG_ID, venue_id: VENUE_ID, is_draft: false, date: FAR,
      availability_roster: [act({ artist_id: 411, artist_name: 'Not Picked' })],
      availability_awaiting: [] });
    const labels = footerButtons(w).map((b) => b.textContent);
    check('one way out, and it is not a send',
          labels.length === 1 && !/send/i.test(labels[0]),
          JSON.stringify(labels));
    check('no selector over a send that cannot happen',
          !top(w).querySelector('.gfm-modal-body select'));
    footerButtons(w)[0].click();
    check('and it answers null', (await within(w, p)) === null);
  }

  console.log('\n-- an older row module degrades, it does not say undefined --');
  {
    /* The mixed cache: the server serves the current file whatever
       version the URL names, so a page held from before a deploy can
       pair a STALE `gf-lineup-row.js` with a freshly fetched
       `gig-modal.js`. Simulated by removing the keys the older module
       would not have.

       `textContent = undefined` renders blank, so most labels degrade
       on their own -- but the greyed rows' reasons are built by
       CONCATENATION, where undefined stringifies. That is the one that
       put "undefined" beside an artist's name. */
    const w = build();
    const T = w.gfLineupRow.TEXT;
    ['askRowNofit', 'askRowAsked', 'sendRowAvailable', 'sendRowNoReply',
     'sendRowPlaying', 'sendRowReaffirm', 'sendOffersNote',
     'sendBlockedNote', 'askBlockedNote'].forEach((k) => { delete T[k]; });

    const p1 = w.gfAskArtistsDialog({
      id: GIG_ID, venue_id: VENUE_ID, is_draft: false, date: FAR,
      availability_awaiting: [
        act({ artist_id: 410, artist_name: 'Can Be Asked' }),
        act({ artist_id: 411, artist_name: 'Wrong Type',
              matches_a_slot: false, matching_slots: [] })],
      availability_roster: [] });
    const o1 = top(w);
    check('the ask dialog says nothing about undefined',
          !/undefined/i.test(o1.textContent), o1.textContent.slice(0, 240));
    check('and still names both acts',
          /Can Be Asked/.test(o1.textContent)
          && /Wrong Type/.test(o1.textContent));
    check('and still greys the one that does not fit',
          Array.from(o1.querySelectorAll('.gfm-modal-body input'))
            .filter((b) => b.disabled).length === 1);
    pressByText(w, /Send Asks/i);
    check('and still answers with the askable act only',
          JSON.stringify(await within(w, p1)) === '[410]');
    await settle(w);

    const p2 = w.gfSendOffersDialog({
      id: GIG_ID, venue_id: VENUE_ID, is_draft: false, date: FAR,
      availability_roster: [
        act({ artist_id: 410, artist_name: 'Picked',
              picked: true, picked_slot_number: 1 }),
        act({ artist_id: 411, artist_name: 'Not Picked' })],
      availability_awaiting: [] });
    const o2 = top(w);
    check('the send dialog says nothing about undefined',
          !/undefined/i.test(o2.textContent), o2.textContent.slice(0, 240));
    check('and still offers the window selector',
          !!o2.querySelector('.gfm-modal-body select'));
    pressByText(w, /Send Offers/i);
    const a2 = await within(w, p2);
    check('and still sends only the picked act',
          JSON.stringify(a2.artist_ids) === '[410]', JSON.stringify(a2));
    check('with a real window', a2.window_hours === 168,
          JSON.stringify(a2));
  }

  console.log('\n-- two dialogs in a row do not leak into each other --');
  {
    /* `_stack` is module state in gf-modals, and Escape only closes the
       TOPMOST overlay. A dialog opened while another is up must not
       answer the wrong promise. */
    const w = build();
    const first = w.gfAskArtistsDialog({
      id: GIG_ID, venue_id: VENUE_ID, is_draft: false, date: FAR,
      availability_awaiting: [act({ artist_id: 410 })],
      availability_roster: [] });
    const second = w.gfAskArtistsDialog({
      id: 901, venue_id: VENUE_ID, is_draft: false, date: FAR,
      availability_awaiting: [act({ artist_id: 411 })],
      availability_roster: [] });
    check('both overlays are up', overlays(w).length === 2);
    w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Escape' }));
    check('Escape answered the topmost one',
          (await within(w, second, 600)) === null);
    await settle(w);
    check('and left the first one open', overlays(w).length === 1);
    check('whose promise is still waiting',
          (await within(w, first, 300)) === PENDING);
    pressByText(w, /Send Asks/i);
    check('until it is answered itself',
          JSON.stringify(await within(w, first)) === '[410]');
  }
})().catch((e) => { crashed = e; process.exitCode = 1; });
