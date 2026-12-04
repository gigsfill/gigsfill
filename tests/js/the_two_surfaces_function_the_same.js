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
  /* THE PANEL MAY NOT EXIST. `_availabilityRoster` returns '' for a
     draft as of 2026-12-04 -- the owner: *"remove the 'Available For
     This Date' section at the top, again, nobody sees this gig so there
     won't be any artists listed anyway"* -- so both of these lookups
     are null on a draft, and this helper crashed rather than failing a
     check. Returning '' is the right answer: the caller's assertions
     then read "the panel is absent", which is the behavior. */
  const _panel = () => w.document.getElementById('gmRosterPanel');
  if ((awaitingList || []).length && _panel()) {
    const t = Array.from(_panel().querySelectorAll('button'))
      .find((b) => /you (have not heard from|could ask)/i.test(b.textContent));
    if (t && /Show/.test(t.textContent)) w._gmAwaitingToggle();
  }
  return _panel() ? _panel().innerHTML : '';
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

/* Tags out, then ENTITIES back. Decoding matters for exactly one of the
   shared labels -- `publishAndAskLabel` contains an `&`, which the
   renderers escape -- and without it an assertion against that TEXT
   constant fails on a correct render, inviting somebody to hardcode
   `&amp;` into the test instead. */
const text = (h) => h.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ')
  .replace(/&amp;/g, '&').replace(/&rarr;/g, '\u2192')
  .replace(/&mdash;/g, '\u2014').replace(/&middot;/g, '\u00b7')
  .replace(/&nbsp;/g, ' ');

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

  /* A DRAFT GETS NO CHASE LIST, on both screens, with one sentence.
  
     2026-12-04. These two checks asserted both surfaces showed the
     `Publish To Ask` chip -- the state the owner called out: *"they
     can't ask anyone since it's a draft gig, so this option should go
     away."* He named the Line-Up tab; the cause is `ask_dates` refusing
     a draft, which is not surface-specific, so BOTH changed together --
     which is this file's whole premise. Repointed rather than deleted,
     because what matters is still that the two agree. */
  const mDraft = text(await modalHtml(w, [], [one], true));
  const tDraft = text(tabHtml(w, [], [one], true, []));
  /* Both surfaces show NOTHING about availability on a draft, which is
     the strongest form of "the two function the same". Nobody can be
     available on an unpublished date, so a heading, an empty-state
     sentence and a search button were all about a list that cannot
     exist -- the owner's *"i like that the Draft gig is basically
     worthless"*. */
  check('the modal shows no availability panel on a draft',
        mDraft === '', mDraft.slice(0, 200));
  check('and the tab shows no chase list either',
        !/you (could ask|have not heard from)/i.test(tDraft),
        tDraft.slice(-200));
  check('neither leaves the dead Publish To Ask chip behind',
        !mDraft.includes(T.draftLabel) && !tDraft.includes(T.draftLabel));
  check('and neither names an act it cannot reach',
        !/Waiting|Silent/.test(mDraft), mDraft.slice(0, 200));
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
  /* Neither says why in the panel any more, because neither HAS a
     panel on a draft (2026-12-04). The explanation moved to the
     `data-tooltip` on the Save as Draft and Hold Gig pills -- the
     owner: *"can you write this text in the appropriate hover text area
     over Draft and Hold Gig buttons"* -- which is read where the choice
     is made rather than on a card nobody asked a question of. The card
     keeps its one-line DRAFT GIG sentence and its Publish button, which
     the board's own suite pins. */
  check('the modal offers nothing at all on a draft', mDraft === '',
        mDraft.slice(-240));
  check('and the tab offers no send either',
        !tDraft.includes(T.sendNightLabel), tDraft.slice(-240));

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
                       'waitingLabel', 'newToListLabel',
                       'findArtistsLabel', 'manageRosterLabel']) {
      const lit = SHARED_TEXT[key];
      check(name + ' does not hardcode "' + lit + '"',
            !code.includes("'" + lit + "'")
            && !code.includes('"' + lit + '"')
            && !code.includes('>' + lit + '<'),
            'copied a label out of TEXT');
    }
  }
}

// ── the door out of a short chase list, and the "new" chip ────────────

async function theInviteDoor() {
  console.log('\n- somewhere to add artists, on both -');
  const w = build();
  const T = w.gfLineupRow.TEXT;

  /* The jump lives in `venue.create-gigs.js`, which neither renderer
     loads here. Both surfaces must render the control when it exists, and
     the modal must NOT when it does not -- it is also loaded on the
     artist page, where those tabs are absent. */
  const seen = [];
  w.gfFindArtistsForGig = function (gig) { seen.push(gig); };
  w.switchTab = function () {};

  /* THE TWO SURFACES DIVERGE HERE, deliberately, since 2026-11-23.
     Everything else in this file exists to stop them drifting; this is
     the one place they are supposed to differ, so it is written down
     rather than left for the next reader to "fix".

     The owner, on the two buttons the modal used to carry: *"draft gig
     gig modal, Find artists to add / My Artists, these buttons arent
     doing what i want. they remove user from this page and dont think
     they can choose artists to notify."*

     The Line-up TAB is a roster screen -- growing the roster is what it
     is for, and its own multi-date ask already lives there. The gig
     MODAL is about one night, and from it the venue wants to notify
     people about that night, not be moved somewhere else. So the modal
     now carries the ask itself and keeps the search as a demoted link;
     the tab keeps both buttons. */

  /* Both surfaces offer the artist search, with the SAME label -- the
     owner renamed it on 2026-11-23 (*"maybe call this button 'Search
     For New Artists', maybe more clear this way"*) and made it a real
     button, which it had not been on the modal: *"is it blacked out for
     a reason? it still works though, so it is misleading."* */
  const mEmpty = await modalHtml(w, [], []);
  const tEmpty = tabHtml(w, [], [], false, []);
  check('the modal offers the artist search when nobody is to ask',
        text(mEmpty).includes(T.findArtistsLabel), text(mEmpty).slice(-320));
  check('as a real button, not muted text',
        /<button[^>]*>[^<]*Search For New Artists/.test(mEmpty)
        || /Search For New Artists[^<]*<\/button>/.test(mEmpty),
        mEmpty.slice(-320));
  check('and offers no ask it would have to refuse',
        !text(mEmpty).includes(T.askTheseLabel), text(mEmpty).slice(-320));
  check('the tab still offers its own way to add artists',
        text(tEmpty).includes(T.findArtistsLabel), text(tEmpty).slice(-320));
  check('and the tab still points at My Artists',
        text(tEmpty).includes(T.manageRosterLabel));

  /* Somebody to ask, on a PUBLISHED date: the modal's gesture is the
     ask, in place. */
  const one = chaseAct({});
  const mOne = text(await modalHtml(w, [], [one]));
  check('the modal asks about the night from the panel',
        mOne.includes(T.askTheseLabel), mOne.slice(-320));
  check('and keeps the search beside it',
        mOne.includes(T.findArtistsLabel));
  check('and no longer sends the venue to the My Artists tab',
        !mOne.includes(T.manageRosterLabel), mOne.slice(-320));
  check('the tab keeps its door on a non-empty list',
        text(tabHtml(w, [], [one], false, [])).includes(T.findArtistsLabel));

  /* ONE DOOR PER STATE (2026-11-23, third round). The owner, reading
     the pair the second round left: *"why do we need the button
     towards the top 'Publish & Ask About This Date', it's redundant. I
     can see after the gig is published, to have a button to 'nudge'
     artists... But, in general, Publish This Gig, let's the user
     publish and choose who to send email to."*

     Correct, and it had become literally redundant: once the bottom
     `#publishGigBtn` opened the same dialog it ran the same publish
     and sent the same asks, while the panel's copy additionally hid
     itself whenever nobody was askable -- a strict subset of the
     button below it. `_applyDraftModalState` shows that button on a
     draft and hides it once the date is live, so the two states each
     have exactly one door and the panel's ask is purely the nudge. */
  const mDraft = text(await modalHtml(w, [], [one], true));
  check('a draft offers no ask in the panel, under either label',
        !mDraft.includes(T.publishAndAskLabel)
        && !mDraft.includes(T.askTheseLabel), mDraft.slice(-400));
  /* The search went too, on 2026-12-04: *"remove the button 'Search For
     New Artists'"*. It led to inviting somebody, which a draft cannot
     do. This check previously read "so the panel is not empty" -- the
     panel being empty IS the decision now. */
  check('and no Search For New Artists, which leads nowhere on a draft',
        !mDraft.includes(T.findArtistsLabel), mDraft.slice(-400));
  check('the whole panel is absent, not merely button-less',
        mDraft === '', mDraft.slice(0, 200));
  /* The tab agrees by not drawing the chase list at all. */
  check('the tab agrees that a draft cannot be asked about',
        !/you (could ask|have not heard from)/i.test(
          text(tabHtml(w, [], [one], true, []))));

  /* An act inside the 48-hour cooldown is not askable, so the button
     must not appear for it alone -- it would be a click the server
     answers 429 to, which is this panel's oldest failure shape. */
  const cooling = chaseAct({ can_nudge: false, nudged_at: '2026-11-22 10:00:00' });
  const mCool = text(await modalHtml(w, [], [cooling]));
  check('an act inside its cooldown is not offered an ask',
        !mCool.includes(T.askTheseLabel), mCool.slice(-320));
  check('and the search is still offered',
        mCool.includes(T.findArtistsLabel));

  /* Pressing it hands over the gig, not just the tab. A search that
     ignores the night would make the venue retype what it was looking
     at. */
  w.gfLineup.onFindArtists(GIG_ID);
  check('the tab hands the gig to the search',
        seen.length === 1 && Number(seen[0].gig_id) === GIG_ID,
        JSON.stringify(seen[0] || null));
  w._gmFindArtists(GIG_ID);
  check('and so does the modal',
        seen.length === 2 && Number(seen[1].id || seen[1].gig_id) === GIG_ID,
        JSON.stringify(seen[1] || null));

  /* The modal is shared with the artist page, where the search panel and
     those tabs do not exist. A control that cannot work must not render --
     it is the complaint this change answers, one page over. */
  const w2 = build();
  delete w2.gfFindArtistsForGig;
  const mNoJump = text(await modalHtml(w2, [], [chaseAct({})]));
  check('the modal renders no door where the jump does not exist',
        !mNoJump.includes(w2.gfLineupRow.TEXT.findArtistsLabel),
        mNoJump.slice(-200));
  /* ...and no ask either. The whole row is gated on the venue page's
     own function, because on the artist page there is no venue to ask on
     behalf of -- the same reason the previous row was gated. */
  check('nor an ask it has no venue for',
        !mNoJump.includes(w2.gfLineupRow.TEXT.askTheseLabel));
}

async function theNeverAskedChip() {
  console.log('\n- an act approved after the asks went out -');
  const w = build();
  const T = w.gfLineupRow.TEXT;

  const fresh = chaseAct({ never_asked: true });
  const silent = chaseAct({ never_asked: false, nudged_at: '2026-11-21 10:00:00',
                            can_nudge: false });

  check('the modal flags the act that was never asked',
        text(await modalHtml(w, [], [fresh])).includes(T.newToListLabel));
  check('and so does the tab',
        text(tabHtml(w, [], [fresh], false, [])).includes(T.newToListLabel));

  /* The other direction, which is the whole point of the flag: an act that
     WAS asked and stayed silent must not wear it, or the chip marks
     everyone and says nothing. */
  check('the modal does not flag an act that was asked and stayed silent',
        !text(await modalHtml(w, [], [silent])).includes(T.newToListLabel));
  check('nor does the tab',
        !text(tabHtml(w, [], [silent], false, []))
          .includes(T.newToListLabel));

  /* And nothing is sent on their behalf -- the owner chose flagging over
     an automatic ask. Pressing Ask is still the only thing that mails. */
  check('the flagged act still has to be asked by hand',
        text(await modalHtml(w, [], [fresh])).includes(T.askLabel));
}

// ── the disclosure says whether a question was ever put ───────────────

async function theChaseLabel() {
  console.log('\n- "not heard from" vs "could ask" -');
  const w = build();

  /* 2026-11-22, the owner, on a gig he had just created: *"it is showing
     'Show the 1 you have not heard from'...when no artists have been
     notified yet"*. On a brand-new night nobody was asked, so the list is
     who the venue COULD ask -- a different sentence, and a different
     thing to do about it. */
  const fresh = chaseAct({ anyone_asked: false });
  const mFresh = text(await modalHtml(w, [], [fresh]));
  const tFresh = text(tabHtml(w, [], [fresh], false, []));
  check('the modal says "you could ask" before anyone has been asked',
        /you could ask/i.test(mFresh) && !/not heard from/i.test(mFresh),
        mFresh.slice(0, 260));
  check('and so does the tab',
        /you could ask/i.test(tFresh) && !/not heard from/i.test(tFresh),
        tFresh.slice(0, 260));

  /* And the other way, which is what makes this a test of the state and
     not of one string: once the venue HAS asked somebody about the night,
     the acts still silent really have not been heard from. */
  const after = chaseAct({ anyone_asked: true, never_asked: true });
  const mAfter = text(await modalHtml(w, [], [after]));
  const tAfter = text(tabHtml(w, [], [after], false, []));
  check('the modal says "not heard from" once somebody has been asked',
        /you have not heard from/i.test(mAfter), mAfter.slice(0, 260));
  check('and so does the tab',
        /you have not heard from/i.test(tAfter), tAfter.slice(0, 260));

  /* One act asked, one not: the list is mixed, and "not heard from" is
     right for it -- the question WAS put about this night. */
  const mixed = text(await modalHtml(w, [], [
    chaseAct({ artist_id: 411, anyone_asked: true, nudged_at: '2026-11-21 10:00:00', can_nudge: false }),
    chaseAct({ artist_id: 412, anyone_asked: true, never_asked: true }),
  ]));
  check('a mixed list reads as not heard from',
        // "Artist(s)" after the number since 2026-12-04, the owner's own
        // request on both pulldowns. The COUNT is still the point of this
        // check -- two silent acts, both counted.
        /the 2 artist\(s\) you have not heard from/i.test(mixed),
        mixed.slice(0, 300));
}

(async () => {
  await rosterStates();
  await chaseStates();
  await sendingOneNight();
  await sharedAskedMemory();
  await theInviteDoor();
  await theNeverAskedChip();
  await theChaseLabel();
  neitherRestatesTheRules();
})();
