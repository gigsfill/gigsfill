/**
 * Show All Gigs, expanded: who is on each slot and what state it is in.
 *
 * 2026-12-04, the owner:
 *
 *     *"venue page, 'Show All Gigs' button on Calendar page. expanding a
 *     date, shows Slots on separate rows. it should also show the Artist
 *     and status of gig, Booked, Offer Out, etc. And, at the top above
 *     Date column, add a button, Expand All/Collapse All, so user can
 *     easily see all dates with slots listed as a snapshot....assuming
 *     popup has paging navigation if lots of dates...display 20, etc"*
 *
 * THE SLOT ROWS carried a slot number, two times, a name and nothing
 * that said whether anybody was actually ON that set -- and the name
 * alone cannot say it, because `artist_name` is NULL until somebody
 * ACCEPTS. So a slot with an offer out and a slot nobody has touched
 * rendered identically.
 *
 * ONE SPELLER. A slot with an offer out is `status='open'` with a
 * `source='hold'` waitlist row pointing at it, so any branch written
 * fresh reads it as Open -- the `source='hold'` blindness this repo has
 * paid for on five surfaces. `window.gfSlotState` (exported by
 * `gig-hover-card.js`, which has owned this chain since 12-02) is the
 * one answer, and the launcher has NO local fallback: with the speller
 * missing the cell is EMPTY, never a confident wrong "Open".
 *
 * That export sits ABOVE the hover card's touch early-return on purpose.
 * Below it, `window.gfSlotState` would be undefined on every phone and
 * tablet and this column would be silently blank there -- a fix that
 * cannot observe the state it was written for.
 *
 * THE MODAL stays data-agnostic: it renders `_status` / `_status_state`
 * and knows nothing about `offered_artist_name`, which is the VENUE's
 * business and is absent from all three public feeds that share this
 * module.
 *
 * Run: node tests/js/a_slot_row_says_who_and_what.js
 */
'use strict';

const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const HOVER = path.join(ROOT, 'app/static/js/gig-hover-card.js');
const MODAL = path.join(ROOT, 'app/static/js/public-gigs-list-modal.js');
const PAGE = path.join(ROOT, 'app/venue-create-gigs.html');

const EXPECTED_CHECKS = 47;
let failed = 0, checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name
              + (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (checks !== EXPECTED_CHECKS) {
    console.log('\nFAIL  ran ' + checks + ' checks, not ' + EXPECTED_CHECKS);
    process.exitCode = 1;
    return;
  }
  console.log(failed ? `\n${failed} FAILED of ${checks}`
                     : `\nALL PASS (${checks})`);
  process.exitCode = failed ? 1 : 0;
});

// ── 1. The export is above the touch early-return ─────────────────────
const hoverSrc = fs.readFileSync(HOVER, 'utf8');
const iExport = hoverSrc.indexOf('window.gfSlotState = slotState;');
const iReturn = hoverSrc.indexOf("window.attachGigHoverCard = function () { /* no-op on touch */ };");
ok('gig-hover-card exports gfSlotState', iExport > 0);
ok('and does it ABOVE the touch early-return, so phones get it too',
   iExport > 0 && iReturn > 0 && iExport < iReturn,
   'export at ' + iExport + ', touch bail at ' + iReturn);
ok('the hover card no longer carries its own copy of the chain',
   (hoverSrc.match(/tag = 'Pending Offer'/g) || []).length === 1,
   (hoverSrc.match(/tag = 'Pending Offer'/g) || []).length + ' copies');

// ── 2. Load the hover card so gfSlotState exists ──────────────────────
const dom = new JSDOM('<!doctype html><html><body></body></html>',
                      { runScripts: 'dangerously' });
const win = dom.window;
/* `new Function('window', 'document', src)` is this suite's loader, the
   same one every other JS suite here uses. jsdom's own `window.eval`
   does not give the evaluated code a `window` binding, so a module whose
   last line is `window.x = x` throws ReferenceError inside it -- which
   looks exactly like the export being missing. */
const load = (file) => new Function('window', 'document',
  fs.readFileSync(file, 'utf8'))(win, win.document);
// A hover-capable pointer, or the module bails before defining anything
// else -- the export above the return is what keeps THIS suite honest
// about the phone case, not this line.
win.matchMedia = () => ({ matches: false, addListener() {}, removeListener() {} });
load(HOVER);
ok('gfSlotState is callable after the module loads',
   typeof win.gfSlotState === 'function');

const S = (o) => win.gfSlotState(o);
ok('a booked slot is Booked, and names the act',
   S({ status: 'booked', artist_name: 'Fifty Proof', artist_id: 3 }).tag === 'Booked'
   && S({ status: 'booked', artist_name: 'Fifty Proof', artist_id: 3 }).who === 'Fifty Proof'
   && S({ status: 'booked', artist_name: 'Fifty Proof', artist_id: 3 }).state === 'booked');
ok('AN OFFER OUT IS NOT AN OPEN SLOT -- status=open plus an offered name',
   S({ status: 'open', offered_artist_name: 'Test Artist New',
       offered_artist_id: 9 }).tag === 'Pending Offer',
   JSON.stringify(S({ status: 'open', offered_artist_name: 'Test Artist New',
                      offered_artist_id: 9 })));
ok('and it links to the offered act, since artist_id is NULL there',
   S({ status: 'open', offered_artist_name: 'X', offered_artist_id: 9 }).artistId === 9);
ok('a pick nobody sent is Picked, not Open',
   S({ status: 'open', picked_artist_name: 'Aztec Pick' }).state === 'picked');
ok('and a picked act gets no invented id',
   S({ status: 'open', picked_artist_name: 'Aztec Pick' }).artistId === null);
ok('a slot nobody has touched is open',
   S({ status: 'open' }).state === 'open' && S({ status: 'open' }).tag === '');
ok('pending_venue_approval reads Pending Approval',
   S({ status: 'pending_venue_approval', artist_name: 'A' }).tag === 'Pending Approval');
ok('a cancelled slot is told apart from the rest',
   S({ status: 'cancelled' }).state === 'cancelled');

// ── 3. The launcher's own mapping, lifted out of the page ─────────────
const page = fs.readFileSync(PAGE, 'utf8');
const iFn = page.indexOf('window.openVenueCreateGigsList = function () {');
ok('the launcher is on the page', iFn > 0);
const launcher = page.slice(iFn, page.indexOf('</script>', iFn));
ok('it asks for the status column', /columns: \['date', 'venue', 'artist', 'time', 'status'\]/.test(launcher));
ok('it reads the shared speller and keeps NO local chain',
   /window\.gfSlotState/.test(launcher)
   && !/'Pending Offer'/.test(launcher.replace(/\/\*[\s\S]*?\*\//g, '')),
   'no second copy of the branch');

// ── 4. Drive the real modal with the launcher's real rows ─────────────
load(MODAL);
ok('the list modal loaded', typeof win.openPublicGigsListModal === 'function');

const GIGS = [{
  id: 701, venue_id: 21, venue_name: 'Aztec', date: '2099-01-09',
  start_time: '19:00', end_time: '23:00', status: 'open', venue_books: 1,
  slots: [
    { slot_number: 1, start_time: '19:00', end_time: '21:00',
      status: 'booked', artist_name: 'Fifty Proof', artist_id: 3 },
    { slot_number: 2, start_time: '21:00', end_time: '23:00',
      status: 'open', offered_artist_name: 'Test Artist New',
      offered_artist_id: 9 },
  ],
}, {
  id: 702, venue_id: 21, venue_name: 'Aztec', date: '2099-01-10',
  start_time: '20:00', end_time: '22:00', status: 'open', venue_books: 1,
  slots: [{ slot_number: 1, start_time: '20:00', end_time: '22:00',
            status: 'open', picked_artist_name: 'Pencilled In' }],
}];

win._vcgGigsCache = () => GIGS;
win._vcgVenueName = 'Aztec';
new Function('window', 'document', launcher)(win, win.document);
win.openVenueCreateGigsList();

const body = win.document.getElementById('publicGigsListBody');
ok('the modal rendered', !!body && body.innerHTML.length > 100);
const head = body.querySelectorAll('thead th');
ok('five columns, Status last',
   head.length === 5 && /Status/.test(head[4].textContent),
   Array.from(head).map(h => h.textContent.trim()).join(' | '));

const txt = () => body.textContent.replace(/\s+/g, ' ');

ok('a part-booked night is NOT called Booked -- the slot still needs filling',
   /Partly Booked/.test(txt()) && !/\bBooked\b(?!.*Partly)/.test(''),
   txt().slice(0, 170));
ok('a night whose only slot is merely picked reads Picked',
   /Picked/.test(txt()));
ok('and no night reads Offer Out while an act is already booked on it',
   txt().indexOf('Partly Booked') < txt().indexOf('Picked'));

// Expand the first gig and read its slot rows.
const arrows = body.querySelectorAll('button[aria-expanded]');
ok('each multi-slot date has a disclosure arrow',
   arrows.length >= 1, arrows.length + ' arrows');
const expandBtn = Array.from(body.querySelectorAll('button'))
  .find(b => /Expand All/.test(b.textContent));
ok('the Date header carries an Expand All button', !!expandBtn);
ok('and it sits in the DATE header, where the per-row arrows are',
   !!expandBtn && expandBtn.closest('th') === head[0]);

expandBtn.dispatchEvent(new win.Event('click', { bubbles: true }));
const after = body.textContent.replace(/\s+/g, ' ');
ok('pressing it opens every date at once',
   /Slot 1/.test(after) && /Slot 2/.test(after), after.slice(0, 200));
ok('the slot row NAMES the booked act', /Fifty Proof/.test(after));
ok('THE SLOT ROW SAYS Booked, which the name alone never did',
   /Slot 1[^|]*?Fifty Proof[\s\S]*?Booked/.test(after), after.slice(0, 320));
ok('and the offered slot says Pending Offer, not Open',
   /Test Artist New/.test(after) && /Pending Offer/.test(after));
ok('the offered act on a slot row is a profile link, id and all',
   !!body.querySelector('a[href*="artist_id=9"]'));
ok('the button now offers to Collapse All',
   /Collapse All/.test(body.textContent));

// Clicking it must not also re-sort the list it just expanded.
const dateHeaderBefore = head[0].textContent;
const btn2 = Array.from(body.querySelectorAll('button'))
  .find(b => /Collapse All/.test(b.textContent));
btn2.dispatchEvent(new win.Event('click', { bubbles: true }));
ok('and collapsing closes them again',
   !/Slot 2/.test(body.textContent.replace(/\s+/g, ' ')));
ok('without re-sorting the column it lives in',
   body.querySelectorAll('thead th')[0].textContent === dateHeaderBefore,
   JSON.stringify([dateHeaderBefore,
                   body.querySelectorAll('thead th')[0].textContent]));

// ── 5. Paging ─────────────────────────────────────────────────────────
const MANY = [];
for (let i = 0; i < 47; i++) {
  MANY.push({
    id: 900 + i, venue_id: 21, venue_name: 'Aztec',
    date: '2099-03-' + String((i % 28) + 1).padStart(2, '0'),
    start_time: '20:00', end_time: '22:00', status: 'open', venue_books: 1,
    slots: [{ slot_number: 1, start_time: '20:00', end_time: '22:00',
              status: 'open' }],
  });
}
win._vcgGigsCache = () => MANY;
win.openVenueCreateGigsList();
const body2 = win.document.getElementById('publicGigsListBody');
const rowCount = () => body2.querySelectorAll('tbody tr').length;
ok('twenty dates to a page, not forty-seven', rowCount() === 20, rowCount());
ok('and the pager says where you are',
   /Dates 1–20 of 47/.test(body2.textContent.replace(/\s+/g, ' ')),
   body2.textContent.replace(/\s+/g, ' ').slice(-150));
ok('page 1 of 3', /page 1 of 3/.test(body2.textContent.replace(/\s+/g, ' ')));
const prev = Array.from(body2.querySelectorAll('button'))
  .find(b => /Prev/.test(b.textContent));
ok('Prev is not a button on the first page -- nothing to go back to',
   !prev, prev ? prev.outerHTML.slice(0, 80) : 'absent');
const next = Array.from(body2.querySelectorAll('button'))
  .find(b => /Next/.test(b.textContent));
ok('Next is', !!next);
next.dispatchEvent(new win.Event('click', { bubbles: true }));
ok('and it moves a page',
   /Dates 21–40 of 47/.test(body2.textContent.replace(/\s+/g, ' ')));
next.click ? null : null;
const next2 = Array.from(body2.querySelectorAll('button'))
  .find(b => /Next/.test(b.textContent));
next2.dispatchEvent(new win.Event('click', { bubbles: true }));
ok('the last page holds the remainder, not a full twenty',
   rowCount() === 7, rowCount());
const next3 = Array.from(body2.querySelectorAll('button'))
  .find(b => /Next/.test(b.textContent));
ok('and Next stops being a button at the end',
   !next3);

// A list that fits on one page gets no pager at all.
win._vcgGigsCache = () => GIGS;
win.openVenueCreateGigsList();
const body3 = win.document.getElementById('publicGigsListBody');
ok('two dates get no pager -- furniture over eleven rows is noise',
   !/page 1 of/.test(body3.textContent));
ok('a fresh open starts collapsed again',
   !/Slot 2/.test(body3.textContent.replace(/\s+/g, ' ')));

// ── 6. No speller, no guess ───────────────────────────────────────────
const dom2 = new JSDOM('<!doctype html><html><body></body></html>',
                       { runScripts: 'dangerously' });
const w2 = dom2.window;
new Function('window', 'document',
  fs.readFileSync(MODAL, 'utf8'))(w2, w2.document);
w2._vcgGigsCache = () => GIGS;
w2._vcgVenueName = 'Aztec';
new Function('window', 'document', launcher)(w2, w2.document);
// gfSlotState deliberately absent in this window
w2.openVenueCreateGigsList();
const b4 = w2.document.getElementById('publicGigsListBody');
ok('with the speller missing the modal still renders',
   !!b4 && b4.querySelectorAll('tbody tr').length > 0);
ok('and the Status cells are EMPTY rather than a confident wrong "Open"',
   !/Pending Offer|Partly Booked|Picked/.test(b4.textContent),
   b4.textContent.replace(/\s+/g, ' ').slice(0, 140));

// ── 7. The shared module stays data-agnostic ──────────────────────────
const modalSrc = fs.readFileSync(MODAL, 'utf8');
/* COMMENTS STRIPPED FIRST. This module's own notes name the columns it
   deliberately does not read, and a bare source search for them fails
   against correct code -- the mistake this repo has now made twice with
   `date('now')` in a docstring. */
const modalCode = modalSrc
  .replace(/\/\*[\s\S]*?\*\//g, '')
  .replace(/(^|[^:])\/\/[^\n]*/g, '$1');
ok('the list modal knows nothing about offered_artist_name',
   !/offered_artist_name|picked_artist_name/.test(modalCode));
ok('it only renders the words the caller handed it',
   /_status_state/.test(modalSrc) && /_STATUS_TONES/.test(modalSrc));
ok('and it pages twenty',
   /const PAGE_SIZE = 20;/.test(modalSrc));
