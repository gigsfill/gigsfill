/**
 * An act that answered is not on the list of acts you have not heard from.
 *
 * 2026-12-04, the owner, reading Aztec's Gig Line-Up:
 *
 *   "Both are showing Fifty Proof, but on the Fifty Proof line it shows
 *    'Responded-Can't Play' and Slot pulldown, Offer Slot button and
 *    'Asked' ... Test Artist New with 'Responded - Can't Play' shows up
 *    under 'Show the 2 You Have Not Heard From', which both of these
 *    shouldn't be true, if we have a response from them!"
 *
 * and, of the multi-date picker on the same board:
 *
 *   "Again, 1 could answer, i believe the artists have already answered.
 *    ... 'already asked', maybe we make this red letters, capitalize all
 *    words in these phrases, and add how much time user has to wait
 *    before sending again, 48 hours is default time"
 *
 * WHY THIS IS A FRONTEND SPLIT AND NOT A SERVER FILTER. `awaiting_reply`
 * returns a declined act on purpose (2026-12-02): "a chase list that
 * silently shrinks makes a venue wonder where somebody went", and the
 * refusal is what the venue wants when it decides who to ask next. The
 * GIG MODAL already excluded it, by dropping anyone shown in the roster
 * above -- its `roster_for_gig` folds declines in. This board cannot
 * borrow that: its roster is `get_venue_availability`'s `available`,
 * which filters `source = 'availability'` and so has never held a
 * refusal. Two surfaces, one rule, two different lists -- which is why
 * `gfLineupRow.splitAwaiting` is shared and asserted here.
 *
 * THREE PLACES read the raw array and all three were wrong by the same
 * act: the card's counts line, the chase disclosure, and the picker. A
 * test that checks only the disclosure passes against two of the three.
 *
 * No layout engine in jsdom, so nothing here measures appearance; the
 * colour checks read the declaration in the markup, which is the most a
 * text test can settle (the standing note in CLAUDE.md).
 *
 * Run: node tests/js/an_answered_act_is_not_chased.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const ROW_SRC = path.join(ROOT, 'app/static/js/gf-lineup-row.js');
const VL_SRC = path.join(ROOT, 'app/static/js/venue-lineup.js');

const EXPECTED_CHECKS = 40;
let failed = 0, checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name
              + (extra === undefined ? '' : '  ' + extra));
};
let crashed = null;
process.on('uncaughtException', (e) => { crashed = e; process.exitCode = 1; });
process.on('unhandledRejection', (e) => { crashed = e; process.exitCode = 1; });
process.on('exit', () => {
  if (crashed) {
    console.log('\nCRASHED: ' + ((crashed && crashed.stack) || crashed));
    process.exitCode = 1;
    return;
  }
  /* A count, so a check lost to a rename cannot read as a pass. */
  if (checks !== EXPECTED_CHECKS) {
    console.log('\nFAIL  ran ' + checks + ' checks, not ' + EXPECTED_CHECKS);
    process.exitCode = 1;
    return;
  }
  console.log(failed ? `\n${failed} FAILED of ${checks}`
                     : `\nALL PASS (${checks})`);
  process.exitCode = failed ? 1 : 0;
});

const dom = new JSDOM(
  '<!doctype html><html><body>'
  + '<div id="venueUnpublishedPanel"></div>'
  + '<div id="lineupBody"></div></body></html>',
  { url: 'https://g.test/app/venue-create-gigs.html?venue_id=21',
    runScripts: 'outside-only' });
const w = dom.window;
/* `new Function`, not `w.eval`: eval inside jsdom gives the script no
   `window` binding of its own, so a module that assigns to `window.x`
   throws ReferenceError (the repo's convention, CLAUDE.md). */
function load(p) {
  new Function('window', 'document', fs.readFileSync(p, 'utf8'))(w, w.document);
}
load(ROW_SRC);
load(VL_SRC);
const VL = w.gfLineup;
const R = w.gfLineupRow;

/* One silent act and one that answered "can't play". Shaped like
   `awaiting_reply`'s rows, including the two fields this is about:
   `said_no` and the server-computed `nudge_again_in_hours`. */
function act(i, over) {
  return Object.assign({
    artist_id: 500 + i, artist_name: 'Act ' + i,
    artist_type: 'Live Band', band_formats: 'Full Band',
    repertoire: 'Covers', styles: 'Rock', tribute_to: '',
    city: 'Shawnee', state: 'OK',
    matches_a_slot: true, can_nudge: false, said_no: false,
    anyone_asked: true, never_asked: false, nudged_at: '2026-12-04 19:36:43',
    nudge_again_in_hours: 44.6,
    matching_slots: [{ slot_id: 9701, slot_number: 1,
                       start_time: '19:00', end_time: '22:00' }],
  }, over || {});
}
const SILENT = act(1);
const REFUSED = act(2, { said_no: true, artist_name: 'Refused Act' });

function night(over) {
  return Object.assign({
    gig_id: 790, date: '2026-12-09', start_time: '19:00', end_time: '23:00',
    title: 'Test Draft Gig', is_multi_slot: true, open_slots: 2,
    is_draft: false, available: [], awaiting: [], offers: [], booked: [],
    slots: [{ slot_number: 1, status: 'open' },
            { slot_number: 2, status: 'open' }],
  }, over || {});
}
const parse = (html) => {
  const d = w.document.createElement('div');
  d.innerHTML = html;
  return d;
};
const flat = (el) => (el ? el.textContent : '').replace(/\s+/g, ' ').trim();

/* ── 1. the shared split ─────────────────────────────────────────────── */
{
  const p = R.splitAwaiting([SILENT, REFUSED], []);
  ok('[split] the silent act is the one to chase',
     p.chase.length === 1 && p.chase[0].artist_id === 501,
     JSON.stringify(p.chase.map(a => a.artist_id)));
  ok('[split] the refusal is kept, in its own half',
     p.saidNo.length === 1 && p.saidNo[0].artist_id === 502,
     JSON.stringify(p.saidNo.map(a => a.artist_id)));
  /* Not dropped on the floor: both halves together are the whole list,
     which is the 2026-12-02 decision this must not undo. */
  ok('[split] nobody is lost', p.chase.length + p.saidNo.length === 2);
  /* The modal's rule, same helper: an act already shown above wins over
     its answer, because a row in two places is the duplicate reported
     the same day. */
  const p2 = R.splitAwaiting([SILENT, REFUSED], [501, 502]);
  ok('[split] anyone shown above drops out of both halves',
     p2.chase.length === 0 && p2.saidNo.length === 0,
     JSON.stringify(p2));
}

/* ── 2. the disclosure counts and names the chase half only ──────────── */
{
  const html = VL._chaseBlock(night({ awaiting: [SILENT, REFUSED] }));
  const doc = parse(html);
  const btn = doc.querySelector('.lineup-chase-toggle');
  ok('[chase] the disclosure renders', !!btn);
  const label = flat(btn);
  ok('[chase] it counts ONE, not both', /The 1 Artist\(s\)/.test(label), label);
  ok('[chase] and does not say two', !/The 2 /.test(label), label);
  ok('[chase] the label carries "Artist(s)"',
     /Artist\(s\)/.test(label), label);
  ok('[chase] it says you have not heard from them',
     /You Have Not Heard From/.test(label), label);

  /* The refusal still appears -- outside the disclosure, under its own
     heading, so it is visible whether or not the venue opens the list. */
  const text = flat(doc);
  ok('[chase] the refusal is still on screen',
     text.indexOf('Refused Act') >= 0, text.slice(0, 240));
  ok('[chase] under a heading that says they answered',
     /1 Artist\(s\) Answered .+ Can.t Play This Date/.test(text),
     text.slice(0, 240));
  /* Collapsed by default, so the silent act is NOT drawn yet -- which is
     how we know the refusal above is outside the toggle rather than
     inside it. */
  ok('[chase] the chase rows are still collapsed',
     text.indexOf('Act 1') < 0, text.slice(0, 240));
}

/* ── 3. opened, the refusal is not among the chase rows ─────────────── */
{
  VL._state.chaseOpen[790] = true;
  const doc = parse(VL._chaseBlock(night({ awaiting: [SILENT, REFUSED] })));
  const groups = doc.querySelectorAll('div');
  const text = flat(doc);
  ok('[open] the silent act is listed', text.indexOf('Act 1') >= 0);
  ok('[open] the refusal is listed too', text.indexOf('Refused Act') >= 0);
  /* Order is the substance: whoever is left to chase comes first, and the
     answered group sits after it. A refusal above the chase list reads as
     the list. */
  ok('[open] the chase half comes first',
     text.indexOf('Act 1') < text.indexOf('Refused Act'),
     text.slice(0, 300));
  ok('[open] the heading sits between them',
     text.indexOf('Act 1') < text.indexOf('Answered')
       && text.indexOf('Answered') < text.indexOf('Refused Act'),
     text.slice(0, 300));
  ok('[open] the refusal says what it answered',
     /Responded .+ Can.t Play/.test(text), text.slice(0, 300));
  VL._state.chaseOpen[790] = false;
}

/* ── 4. everyone answered: no chase list, the refusal still shows ────── */
{
  const doc = parse(VL._chaseBlock(night({ awaiting: [REFUSED] })));
  const text = flat(doc);
  ok('[all answered] no disclosure is offered',
     !doc.querySelector('.lineup-chase-toggle'), text.slice(0, 200));
  ok('[all answered] it says you have heard back from everyone',
     /heard back from everyone/i.test(text), text.slice(0, 200));
  /* The empty state is the one place a dropped refusal would vanish
     completely, because there is no disclosure to put it under. */
  ok('[all answered] the refusal is STILL on screen',
     text.indexOf('Refused Act') >= 0, text.slice(0, 300));
  ok('[all answered] with its heading',
     /Answered .+ Can.t Play This Date/.test(text), text.slice(0, 300));
  ok('[all answered] and the way to add somebody new',
     /Find|Approve|approve/.test(text), text.slice(0, 300));
}

/* ── 5. the card's counts line ───────────────────────────────────────── */
{
  const doc = parse(VL._gigCard(night({ awaiting: [SILENT, REFUSED] })));
  const text = flat(doc);
  ok('[card] it counts one to ask, not two',
     /1 you could ask/.test(text), text.slice(0, 300));
  ok('[card] and not two', !/2 you could ask/.test(text), text.slice(0, 300));
}
{
  /* Everybody refused: there is nobody to ask, and the line must say that
     rather than counting the refusals. */
  const doc = parse(VL._gigCard(night({ awaiting: [REFUSED] })));
  const text = flat(doc);
  ok('[card] all-refused says nobody is on your list to ask',
     /nobody on your list to ask/.test(text), text.slice(0, 300));
  ok('[card] and does not offer a count',
     !/could ask/.test(text.replace('nobody on your list to ask', '')),
     text.slice(0, 300));
}

/* ── 6. the multi-date picker ────────────────────────────────────────── */
{
  VL._state.avail = { gigs: [night({ awaiting: [SILENT, REFUSED] })] };
  VL._state.askOpen = true;
  const doc = parse(VL._askPanel());
  const text = flat(doc);
  ok('[picker] it counts one, not two',
     /1 Artist\(s\) Could Answer/.test(text), text.slice(0, 300));
  ok('[picker] and not two',
     !/2 Artist\(s\) Could Answer/.test(text), text.slice(0, 300));
  ok('[picker] Title Case, as asked',
     !/could answer/.test(text), text.slice(0, 300));
  ok('[picker] it says the night was already asked about',
     /Already Asked/.test(text), text.slice(0, 300));
  ok('[picker] Title Case there too',
     !/already asked/.test(text), text.slice(0, 300));
  /* RED. jsdom has no layout engine, so this reads the declaration --
     and the inline style is where it is set, since this row has no class
     of its own. */
  const red = doc.innerHTML.indexOf('--danger') >= 0
            || /#ef4444/i.test(doc.innerHTML);
  ok('[picker] the already-asked note is declared red', red,
     doc.innerHTML.slice(0, 400));
  /* The wait, from the SERVER's hours. Past a day it reads in days, so
     44.6 is "1d 21h" -- rounded UP on the hours, because a venue told
     "1d 20h" that is then refused for another 36 minutes reads as a
     broken gate. */
  ok('[picker] it says how long until the venue may ask again',
     /Can Ask Again In 1d 21h/.test(text), text.slice(0, 300));
}
{
  /* Nobody left to chase on the only night: the picker has nothing to
     offer and must not list the date at all. */
  VL._state.avail = { gigs: [night({ awaiting: [REFUSED] })] };
  VL._state.askOpen = true;
  const text = flat(parse(VL._askPanel()));
  ok('[picker] a night where everyone answered is not offered',
     text.indexOf('Dec') < 0 && !/Could Answer/.test(text),
     text.slice(0, 300) || '(empty)');
}

/* ── 7. the wait formatter ───────────────────────────────────────────── */
{
  ok('[wait] null prints nothing', R.nudgeAgainText(null) === '',
     JSON.stringify(R.nudgeAgainText(null)));
  /* 0 and null are both "no wait" and must print nothing; a `|| 0`
     here would turn null into "0h" on an act the venue CAN ask. */
  ok('[wait] zero prints nothing too', R.nudgeAgainText(0) === '');
  ok('[wait] under a day reads in hours, rounded up',
     R.nudgeAgainText(23.2) === 'Can Ask Again In 24h',
     R.nudgeAgainText(23.2));
  ok('[wait] over a day reads in days and hours',
     R.nudgeAgainText(44.6) === 'Can Ask Again In 1d 21h',
     R.nudgeAgainText(44.6));
  ok('[wait] minutes, not "0h", in the last hour',
     /\dm$/.test(R.nudgeAgainText(0.4)), R.nudgeAgainText(0.4));
  ok('[wait] a day and change reads as days',
     /2d/.test(R.nudgeAgainText(47.5)), R.nudgeAgainText(47.5));
}
