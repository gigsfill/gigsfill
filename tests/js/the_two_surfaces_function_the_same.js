/**
 * The gig bubble's modal and the Line-up tab, driven side by side.
 *
 * 2026-11-22, the owner: *"im fine with lineup tab and gig bubbles both
 * having functionality on them, i just thought making them identical
 * functional would be easier for you, certainly it would be for user. so
 * keep it but just make sure they function the same"*.
 *
 * They had drifted in BOTH directions, which is why a test comparing them
 * exists rather than a note saying to keep them in step:
 *
 *   the tab had              | the modal had
 *   -------------------------|---------------------------------
 *   "Already booked"         | the chase list (who has not replied)
 *   "your artist"            | Ask and Offer Slot
 *   the act's town           | the response ordinal ("#3 · responded ...")
 *                            | a link to the act's profile
 *                            | Tribute's companion name in the axes line
 *
 * and the same gesture was labelled "Un-pick" on one and "Unpick" on the
 * other.
 *
 * The decisions now live in `app/static/js/gf-lineup-row.js` and both
 * surfaces ask it. This file feeds ONE act, in each of its states, to BOTH
 * renderers in one jsdom window and compares what comes out -- so it fails
 * if either surface starts answering for itself again, in either direction.
 * A source grep could not do that: both files would still contain the
 * module's name.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const ROWSRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-lineup-row.js'), 'utf8');
const MODAL = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gig-modal.js'), 'utf8');
const TAB = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-lineup.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
/* A crash must never be able to print ALL PASS -- the lesson from the
   circular-stringify crash that did exactly that on 2026-11-22. */
let crashed = null;
process.on('uncaughtException', (e) => { crashed = e; process.exitCode = 1; });
process.on('unhandledRejection', (e) => { crashed = e; process.exitCode = 1; });
process.on('exit', () => {
  if (crashed) {
    console.log('\nCRASHED after ' + failures + ' recorded failure(s): '
                + (crashed && crashed.stack || crashed));
    process.exitCode = 1;
    return;
  }
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else console.log('\nALL PASS');
});

// ── one window, both surfaces, exactly as the real page loads them ─────

const GIG_ID = 900;
const VENUE_ID = 20;

function build() {
  const dom = new JSDOM(`<!doctype html><html><body>
    <div id="box"></div>
    <div class="tab-content" id="lineup-tab"><div id="lineupBody"></div></div>
  </body></html>`, {
    url: 'http://localhost/app/venue-create-gigs.html?venue_id=' + VENUE_ID,
    runScripts: 'outside-only', pretendToBeVisual: true,
  });
  const w = dom.window;
  w.venueId = VENUE_ID;
  w.fetch = async () => ({ ok: false });
  w.apiGetSafe = async () => ({ gigs: [] });
  w.apiPostSafe = async () => ({ ok: true });
  w.eval(ROWSRC);
  w.eval(MODAL);
  w.eval(TAB);
  return w;
}

/* One act. `over` moves it between states, and BOTH surfaces are handed
   the same object -- which is the whole design of this file: the two feeds
   differ in only two spellings (`declared_at` vs `marked_at`, which the
   shared `declaredAt` normalizes), so one fixture can drive both. */
function act(over) {
  return Object.assign({
    waitlist_id: 1, artist_id: 310, artist_name: 'Headline Act',
    artist_type: 'Live Band', band_formats: 'Full Band',
    repertoire: 'Tribute', tribute_to: 'Petty', styles: 'Rock',
    city: 'Shawnee', state: 'KS',
    declared_at: '2026-11-20 10:00:00', marked_at: '2026-11-20 10:00:00',
    picked: false, picked_slot_number: null,
    is_preferred: false, already_on_this_gig: false,
    matching_slots: [{ slot_id: 9701, slot_number: 1,
                       start_time: '19:00', end_time: '21:00' }],
  }, over || {});
}

function chaseAct(over) {
  return Object.assign({
    artist_id: 410, artist_name: 'Not Replied',
    artist_type: 'Live Band', band_formats: 'Full Band',
    repertoire: 'Tribute', tribute_to: 'Petty', styles: 'Rock',
    city: 'Shawnee', state: 'KS',
    matches_a_slot: true, can_nudge: true, nudged_at: null,
    matching_slots: [{ slot_id: 9701, slot_number: 1,
                       start_time: '19:00', end_time: '21:00' }],
  }, over || {});
}

/* The modal's roster panel, rendered through its real mount. */
async function modalHtml(w, roster, awaitingList, isDraft) {
  w.fetch = async (url, opts) => {
    if (opts && opts.method === 'POST') {
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    }
    return {
      ok: true,
      json: async () => ({
        gig_id: GIG_ID, venue_id: VENUE_ID, venue_books: true,
        is_draft: !!isDraft, responded: roster.length,
        picked: roster.filter(r => r.picked).length,
        roster: roster, awaiting: awaitingList || [],
      }),
    };
  };
  await w._gmMountVenueRoster(w.document.getElementById('box'), GIG_ID,
                              VENUE_ID);
  /* The chase half is a collapsed disclosure on both surfaces, so it is
     opened here -- the tab's equivalent is `chaseOpen` in `tabHtml`. A
     test that read the collapsed panel would compare two empties and
     pass whatever either surface rendered. */
  if ((awaitingList || []).length) {
    const t = Array.from(w.document.getElementById('gmRosterPanel')
      .querySelectorAll('button'))
      .find((b) => /you have not heard from/.test(b.textContent));
    if (t && /Show/.test(t.textContent)) w._gmAwaitingToggle();
  }
  return w.document.getElementById('gmRosterPanel').innerHTML;
}

/* The Line-up tab's card for the same night, expanded, with its chase
   list open -- which is the state the modal's panel renders in. */
function tabHtml(w, available, awaitingList, isDraft, pickedArtistIds) {
  const gig = {
    gig_id: GIG_ID, date: '2099-06-01', start_time: '20:00',
    end_time: '23:00', title: 'Saturday Night', pay: 400,
    artist_type: 'Live Band', is_multi_slot: true, open_slots: 2,
    is_draft: !!isDraft,
    available: available, awaiting: awaitingList || [],
  };
  const L = w.gfLineup;
  L._state.venueId = VENUE_ID;
  L._state.avail = { gigs: [gig], mode: 'venue_books' };
  L._state.picks = {
    gigs: [{ gig_id: GIG_ID, date: gig.date, is_draft: !!isDraft,
             picks: (pickedArtistIds || []).map((id) => ({
               artist_id: id, artist_name: 'Headline Act',
               slot_id: 9701, slot_number: 1 })) }],
    pick_count: (pickedArtistIds || []).length,
    gig_count: (pickedArtistIds || []).length ? 1 : 0,
    draft_gig_count: isDraft && (pickedArtistIds || []).length ? 1 : 0,
  };
  L._state.expanded[GIG_ID] = true;
  L._state.chaseOpen[GIG_ID] = true;
  L.render();
  return w.document.getElementById('lineupBody').innerHTML;
}

const text = (h) => h.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');

// ── the states a roster row can be in ─────────────────────────────────

async function rosterStates() {
  console.log('\n- an available act reads the same on both surfaces -');
  const w = build();
  const T = w.gfLineupRow.TEXT;

  const cases = [
    ['already holds a slot tonight',
     { already_on_this_gig: true }, [], T.bookedLabel],
    ['nothing open fits it',
     { matching_slots: [] }, [], T.noSlotLabel],
    ['one slot fits, so there is no choice to make',
     {}, [], T.pickLabel],
    ['pencilled in',
     { picked: true, picked_slot_number: 1 }, [310], T.unpickLabel],
  ];

  for (const [name, over, picks, label] of cases) {
    const a = act(over);
    const m = text(await modalHtml(w, [a], []));
    const t = text(tabHtml(w, [a], [], false, picks));
    check('the modal says "' + label + '" when it ' + name,
          m.includes(label), m.slice(0, 260));
    check('and so does the tab',
          t.includes(label), t.slice(0, 260));
  }

  /* The badges each surface used to have alone. */
  const pickedAct = act({ picked: true, picked_slot_number: 1 });
  check('the modal now carries PICKED - NOT SENT, which only the tab had',
        text(await modalHtml(w, [pickedAct], [])).includes(T.pickedBadge));
  check('and the tab still does',
        text(tabHtml(w, [pickedAct], [], false, [310]))
          .includes(T.pickedBadge));

  const pref = act({ is_preferred: true });
  check('the modal now says "your artist", which only the tab had',
        text(await modalHtml(w, [pref], [])).includes(T.preferredLabel));
  check('and the tab still does',
        text(tabHtml(w, [pref], [], false, [])).includes(T.preferredLabel));

  /* The things only the modal had. */
  const plain = act({});
  const mPlain = await modalHtml(w, [plain], []);
  const tPlain = tabHtml(w, [plain], [], false, []);
  const LINK = '/app/artist-profile.html?artist_id=310';
  check('the modal links the act to its profile', mPlain.includes(LINK));
  check('and the tab now does too, which it did not',
        tPlain.includes(LINK), text(tPlain).slice(0, 200));
  check('the modal states what number this act answered',
        /#1/.test(text(mPlain)));
  check('and the tab now does too, which it did not',
        /#1/.test(text(tPlain)), text(tPlain).slice(0, 240));

  /* Tribute's companion name, which the tab's own axes builder dropped. */
  check('the modal names the tribute act',
        /Tribute \(Petty\)/.test(text(mPlain)));
  check('and the tab now does, rather than a bare "Tribute"',
        /Tribute \(Petty\)/.test(text(tPlain)), text(tPlain).slice(0, 240));

  /* Multi-slot: both must ask WHICH slot rather than choosing for the
     venue, and both must label the options identically. */
  const two = act({ matching_slots: [
    { slot_id: 9701, slot_number: 1, start_time: '19:00', end_time: '21:00' },
    { slot_id: 9702, slot_number: 2, start_time: '21:00', end_time: '23:00' },
  ] });
  const mTwo = await modalHtml(w, [two], []);
  const tTwo = tabHtml(w, [two], [], false, []);
  check('the modal asks which slot', /<select/i.test(mTwo));
  check('the tab asks which slot', /<select/i.test(tTwo));
  const OPT = w.gfLineupRow.slotLabel(
    { slot_number: 2, start_time: '21:00' });
  check('and both spell the option the same way',
        mTwo.includes(OPT) && tTwo.includes(OPT), OPT);
}

// ── the chase list, which the tab did not have at all ─────────────────

async function chaseStates() {
  console.log('\n- the chase list, now on both -');
  const w = build();
  const T = w.gfLineupRow.TEXT;

  const one = chaseAct({});
  const m = await modalHtml(w, [], [one]);
  const t = tabHtml(w, [], [one], false, []);
  for (const [label, key] of [['Ask', 'askLabel'], ['Offer Slot', 'offerLabel']]) {
    check('the modal offers ' + label, text(m).includes(T[key]));
    check('and the tab now does, which it did not',
          text(t).includes(T[key]), text(t).slice(0, 300));
  }
  check('the tab links the waiting act to its profile',
        t.includes('/app/artist-profile.html?artist_id=410'));

  const nofit = chaseAct({ matches_a_slot: false, matching_slots: [] });
  check('the modal says it does not fit the night',
        text(await modalHtml(w, [], [nofit])).includes(T.nofitLabel));
  check('and the tab says the same thing',
        text(tabHtml(w, [], [nofit], false, [])).includes(T.nofitLabel));

  const asked = chaseAct({ can_nudge: false, nudged_at: '2026-11-22 01:00:00' });
  check('the modal says Asked rather than offering a click that 429s',
        text(await modalHtml(w, [], [asked])).includes(T.askedLabel));
  check('and the tab says the same thing',
        text(tabHtml(w, [], [asked], false, [])).includes(T.askedLabel));

  /* A draft refuses BOTH gestures, with one sentence, on both screens. */
  const mDraft = text(await modalHtml(w, [], [one], true));
  const tDraft = text(tabHtml(w, [], [one], true, []));
  check('the modal tells a draft to publish first',
        mDraft.includes(T.draftLabel));
  check('and the tab does too',
        tDraft.includes(T.draftLabel), tDraft.slice(0, 300));
  check('the modal offers no Ask on a draft', !mDraft.includes(T.askTitle));
  check('the tab offers no Ask on a draft', !tDraft.includes(T.askTitle));
}

// ── sending one night ─────────────────────────────────────────────────

async function sendingOneNight() {
  console.log('\n- this night\'s own send, now on both -');
  const w = build();
  const T = w.gfLineupRow.TEXT;
  const picked = act({ picked: true, picked_slot_number: 1 });

  const m = text(await modalHtml(w, [picked], []));
  const t = text(tabHtml(w, [picked], [], false, [310]));
  check('the modal can send this night, which it could not',
        m.includes(T.sendNightLabel), m.slice(-300));
  check('and so can the tab', t.includes(T.sendNightLabel), t.slice(-300));

  /* `finalize` refuses a draft, so neither may offer the button there --
     a control that can only fail is worse than none. */
  const mDraft = text(await modalHtml(w, [picked], [], true));
  const tDraft = text(tabHtml(w, [picked], [], true, [310]));
  check('the modal withholds it on a draft',
        !mDraft.includes(T.sendNightLabel));
  check('the tab withholds it on a draft',
        !tDraft.includes(T.sendNightLabel));
  check('the modal says why instead',
        /[Pp]ublish this date/.test(mDraft), mDraft.slice(-240));
  check('the tab says why instead',
        /[Pp]ublish this date/.test(tDraft), tDraft.slice(-240));

  /* Nothing picked, nothing to send -- on both. */
  const plain = act({});
  check('no send button when nothing is picked (modal)',
        !text(await modalHtml(w, [plain], [])).includes(T.sendNightLabel));
  check('no send button when nothing is picked (tab)',
        !text(tabHtml(w, [plain], [], false, [])).includes(T.sendNightLabel));
}

// ── the asked-memory is shared, because both live on one page ─────────

async function sharedAskedMemory() {
  console.log('\n- asking on one surface is remembered on the other -');
  const w = build();
  const T = w.gfLineupRow.TEXT;
  const one = chaseAct({});

  /* Press Ask in the modal. The POST is stubbed to succeed. */
  await modalHtml(w, [], [one]);
  const btn = Array.from(
    w.document.getElementById('gmRosterPanel').querySelectorAll('button'))
    .find((b) => b.textContent.trim() === T.askLabel);
  check('the modal rendered an Ask button to press', !!btn);
  w.fetch = async () => ({
    ok: true, status: 200,
    json: async () => ({ ok: true, artist_name: 'Not Replied',
                         cooldown_hours: 48 }),
  });
  await w._gmNudge(VENUE_ID, GIG_ID, 410, btn);

  check('the page remembers the ask',
        w.gfLineupRow.wasAsked(GIG_ID, 410) === true);
  /* And the TAB, rendering the same act from a payload that still says
     `can_nudge: true` (it was fetched before the click), must not offer
     the same Ask -- it would answer 429 and read as a broken button. */
  const t = text(tabHtml(w, [], [one], false, []));
  check('so the tab says Asked, not Ask',
        t.includes(T.askedLabel), t.slice(0, 300));
}

// ── neither surface may decide for itself again ───────────────────────

function neitherRestatesTheRules() {
  console.log('\n- the decisions live in one file -');
  /* Read out of the real module, not retyped here, so this file is not
     itself a third copy of the label list. */
  const SHARED_TEXT = build().gfLineupRow.TEXT;
  /* Comments stripped first, so this cannot match the prose explaining
     the rule it is looking for -- the self-match that has caught checks
     in this repo nine times. */
  const strip = (src) => src
    .replace(/\/\*[\s\S]*?\*\//g, ' ')
    .replace(/(^|[^:])\/\/[^\n]*/g, '$1 ');

  for (const [name, src] of [['gig-modal.js', MODAL],
                             ['venue-lineup.js', TAB]]) {
    const code = strip(src);
    check(name + ' asks the shared module for the pick state',
          /pickState\s*\(/.test(code));
    check(name + ' asks it for the ask state',
          /askState\s*\(/.test(code));
    check(name + ' takes its labels from TEXT',
          /\.TEXT\b/.test(code));
    /* The two DECISIONS that were written out in both files. A surface
       that starts testing either itself has begun to drift again.
       Deliberately not the slot COUNT: both files still read
       `matching_slots` to build a dropdown's options, which is drawing,
       not deciding -- `pickState` and `askState` are what say whether a
       dropdown belongs there at all. Asserting on the count would have
       forbidden the rendering too and pushed option-building into a
       module that has no business holding markup. */
    check(name + ' no longer branches on already_on_this_gig itself',
          !/already_on_this_gig/.test(code), 'restated the booked test');
    check(name + ' no longer reads can_nudge itself',
          !/can_nudge/.test(code), 'restated the cooldown test');
    /* Not a single shared LABEL may be typed into either surface.
       "Un-pick" against "Unpick" is how this drift was visible to the
       owner in the first place, and a copied string is correct exactly
       until the constant changes -- the same rule `taxonomy_one_list.js`
       enforces for the Styles list.
       (The first version of this check asserted that neither file read
       `slots.length === 1`. That was wrong: both still read the slot list
       to build a dropdown's OPTIONS, which is drawing. It happened to
       match one file's `if (...) {` and not the other's ternary, so it
       was penalizing a code style rather than a divergence.) */
    for (const key of ['bookedLabel', 'noSlotLabel', 'offerLabel',
                       'askLabel', 'askedLabel', 'draftLabel',
                       'nofitLabel', 'unpickLabel', 'pickedBadge',
                       'preferredLabel', 'sendNightLabel',
                       'waitingLabel']) {
      const lit = SHARED_TEXT[key];
      check(name + ' does not hardcode "' + lit + '"',
            !code.includes("'" + lit + "'")
            && !code.includes('"' + lit + '"')
            && !code.includes('>' + lit + '<'),
            'copied a label out of TEXT');
    }
  }
}

(async () => {
  await rosterStates();
  await chaseStates();
  await sendingOneNight();
  await sharedAskedMemory();
  neitherRestatesTheRules();
})();
