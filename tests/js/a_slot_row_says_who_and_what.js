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
const GLT = path.join(ROOT, 'app/static/js/gig-lineup-text.js');
const APIG = path.join(ROOT, 'app/static/js/api-globals.js');
const PAGE = path.join(ROOT, 'app/venue-create-gigs.html');

const EXPECTED_CHECKS = 92;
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
ok('it asks for the owner\u2019s eight columns, in his order, no venue',
   /columns: \['date', 'time', 'artist', 'pay',\s*'artist_type', 'lineup', 'styles', 'status'\]/
     .test(launcher),
   (launcher.match(/columns: \[[\s\S]*?\]/) || ['none'])[0]);
ok('and it stopped printing a count in the Artist cell on the date line',
   !/_artist_summary/.test(launcher),
   'the count read artist_name, which is NULL until an act accepts');
ok('it reads the shared speller and keeps NO local chain',
   /window\.gfSlotState/.test(launcher)
   && !/'Pending Offer'/.test(launcher.replace(/\/\*[\s\S]*?\*\//g, '')),
   'no second copy of the branch');

// ── 4. Drive the real modal with the launcher's real rows ─────────────
load(MODAL);
/* The pay column's two dependencies, in the order the page loads them.
   `gfSlotPayText` (gig-lineup-text.js) is the one place a RAW calendar row
   is priced -- the ladder, a door deal and the three states of a bare
   figure -- and it defers the flat and door cases to `formatPaySummary`
   (api-globals.js), so neither is optional for a Pay column to say
   anything. */
load(GLT);
load(APIG);
ok('the list modal loaded', typeof win.openPublicGigsListModal === 'function');
ok('and the pay resolver and its formatter are both there',
   typeof win.gfSlotPayText === 'function'
   && typeof win.formatPaySummary === 'function');

const GIGS = [{
  id: 701, venue_id: 21, venue_name: 'Aztec', date: '2099-01-09',
  start_time: '19:00', end_time: '23:00', status: 'open', venue_books: 1,
  slots: [
    // A booked slot has SETTLED, so its own figure is the answer and a
    // range would describe a night no longer on offer.
    { slot_number: 1, start_time: '19:00', end_time: '21:00',
      status: 'booked', artist_name: 'Fifty Proof', artist_id: 3,
      pay: 150, artist_type: 'Live Band', booked_lineup: 'Duo',
      band_formats: 'Solo,Duo,Trio,Full Band', styles: 'Rock,Blues' },
    // Laddered and unbooked: Solo 200, Full Band 400, in CENTS, the shape
    // `/api/venues/{id}/gigs` really sends. `band_formats` names only the
    // two lineups that are priced, or one unpriced ACCEPTED lineup would
    // make the whole range untrue and this would read TBD.
    { slot_number: 2, start_time: '21:00', end_time: '23:00',
      status: 'open', offered_artist_name: 'Test Artist New',
      offered_artist_id: 9, artist_type: 'Live Band',
      band_formats: 'Solo,Full Band', styles: 'Country,Pop',
      pay_solo: 20000, pay_full_band: 40000 },
  ],
}, {
  id: 702, venue_id: 21, venue_name: 'Aztec', date: '2099-01-10',
  start_time: '20:00', end_time: '22:00', status: 'open', venue_books: 1,
  slots: [{ slot_number: 1, start_time: '20:00', end_time: '22:00',
            status: 'open', picked_artist_name: 'Pencilled In',
            artist_type: 'Live Band', band_formats: 'Trio',
            styles: 'Jazz' }],
}, {
  /* A MIXED night -- a band at 7, a DJ at 10 -- which is what the date
     line's blank arms are for: it has no single act type and no single
     style list, and the gig's umbrella describes neither set. */
  id: 703, venue_id: 21, venue_name: 'Aztec', date: '2099-01-11',
  start_time: '19:00', end_time: '23:00', status: 'open', venue_books: 1,
  artist_type: 'Live Band', band_formats: 'Solo,Duo', styles: 'Rock',
  slots: [
    { slot_number: 1, start_time: '19:00', end_time: '21:00',
      status: 'open', artist_type: 'Live Band', band_formats: 'Duo',
      styles: 'Rock' },
    { slot_number: 2, start_time: '21:00', end_time: '23:00',
      status: 'open', artist_type: 'DJ', styles: 'House,Techno' },
  ],
}];

win._vcgGigsCache = () => GIGS;
win._vcgVenueName = 'Aztec';
new Function('window', 'document', launcher)(win, win.document);
win.openVenueCreateGigsList();

const body = win.document.getElementById('publicGigsListBody');
ok('the modal rendered', !!body && body.innerHTML.length > 100);
const head = body.querySelectorAll('thead th');
/* The owner's order, column by column (2026-12-04): *"lose the Venue
   Column. have columns in this order: Date, Time, Artist, Pay, Status"*
   then *"after Pay add column Artist Type, then add Lineup, then add
   Styles, then Status"*. Read off the RENDERED header in order, because
   a set-membership check passes on any arrangement of the same eight. */
const WANT = ['Date', 'Time', 'Artist', 'Pay',
              'Artist Type', 'Lineup', 'Styles', 'Status'];
ok('eight columns, in the owner’s order',
   head.length === WANT.length
   && WANT.every((w, i) => head[i].textContent.trim().indexOf(w) === 0),
   Array.from(head).map(h => h.textContent.trim()).join(' | '));
ok('Repertoire is NOT one of them -- it was not asked for',
   !Array.from(head).some(h => /Repertoire/i.test(h.textContent)));
/* LAYOUT, read as declarations -- jsdom has no layout engine, so this
   pins which column is allowed to absorb the slack, not any measured
   width. Artist was the flex column and swallowed every spare pixel,
   pushing Pay and the three axes to the far right of a wide modal
   (*"move the pay over closer to artist column"*). Styles takes it
   instead: it is the longest cell on the row anyway and the last thing
   before Status. And all three axes are `nowrap`, so "Solo, Full Band"
   stops becoming two lines of six characters. */
const sty = (i) => head[i].getAttribute('style') || '';
ok('Styles is the only column with no width -- it absorbs the slack',
   !/width:1%/.test(sty(6)), sty(6));
ok('Artist is held tight beside Pay, not stretched',
   /width:1%/.test(sty(2)), sty(2));
/* ONE LINE. Asserted as the ABSENCE of `white-space: normal`, not the
   presence of `nowrap`: `_thBase` already ends in `nowrap`, so these
   headers were only wrapping because they appended `normal` after it --
   and a check for `nowrap` in the result passes either way round. That
   is a vacuous assertion, and a mutation run caught it as one. */
ok('no axis header re-enables wrapping',
   [4, 5, 6].every(i => !/white-space:\s*normal/.test(sty(i))),
   [4, 5, 6].map(sty).join(' || '));
const _anySlotRow = Array.from(body.querySelectorAll('tbody tr'))
  .find(tr => /\u21b3/.test(tr.textContent));
ok('and the axis CELLS say nowrap outright -- they have no base to inherit',
   !!_anySlotRow
   && [4, 5, 6].every(i => /white-space:nowrap/
        .test(_anySlotRow.children[i].getAttribute('style') || '')),
   _anySlotRow ? [4, 5, 6]
     .map(i => _anySlotRow.children[i].getAttribute('style')).join(' || ')
     : 'no row');
ok('and no Venue column at all',
   !Array.from(head).some(h => /Venue/.test(h.textContent)));

const txt = () => body.textContent.replace(/\s+/g, ' ');

/* The ROLL-UPS are asserted on the COLLAPSED row further down, not here:
   this list opens expanded and an expanded date row is a header, so
   "Partly Booked" is deliberately not on screen yet. A check for it here
   would have passed VACUOUSLY -- `txt().indexOf('Partly Booked') <
   txt().indexOf('Picked')` is true when the first is -1, which is the
   shape of an assertion that stops testing anything. The single-slot
   night is never folded away, so its own status is readable from the
   start. */
ok('a night whose only slot is merely picked reads Picked',
   /Picked/.test(txt()), txt().slice(0, 190));
/* The Picked badge is GREEN, the artist-name green, and shares it with
   Booked exactly -- the owner is colour-blind, so the WORD is the cue
   and two nearly-matching greens would read as a fault where two
   identical ones under different words do not. */
const pickedBadge = Array.from(body.querySelectorAll('tbody span'))
  .find(sp => sp.textContent.trim() === 'Picked');
const bookedBadge = Array.from(body.querySelectorAll('tbody span'))
  .find(sp => sp.textContent.trim() === 'Booked');
ok('the Picked badge is the artist-name green, not violet',
   !!pickedBadge && /#22c55e/.test(pickedBadge.getAttribute('style'))
   && !/#c4b5fd/.test(pickedBadge.getAttribute('style')),
   pickedBadge ? pickedBadge.getAttribute('style') : 'no badge');
ok('exactly the same green Booked uses, with the word as the cue',
   !!bookedBadge && /#22c55e/.test(bookedBadge.getAttribute('style')));

/* NOTHING in the Artist cell on the date line. The old summary counted
   `artist_name`, which is NULL until an act ACCEPTS -- so a night with
   an offer out read "All 2 open" beside a Status column saying Offer
   Out, which is the contradiction the owner reported. */
const dateRows = Array.from(body.querySelectorAll('tbody tr'))
  .filter(tr => !/↳/.test(tr.textContent));
ok('the date line says nothing in the Artist cell',
   dateRows.length >= 1
   && !/open|booked/i.test(dateRows[0].children[2].textContent),
   JSON.stringify(dateRows[0].children[2].textContent.trim()));
ok('and no row anywhere claims "All 2 open"', !/All 2 open/.test(txt()));

// ── 4b. Expanded by default ──────────────────────────────────────────
ok('the slots are ALREADY open -- this list is read as a snapshot',
   /Slot 1/.test(txt()) && /Slot 2/.test(txt()), txt().slice(0, 220));
const collapseBtn = Array.from(body.querySelectorAll('button'))
  .find(b => /Collapse All/.test(b.textContent));
ok('so the button offers to Collapse All, not Expand All', !!collapseBtn);
ok('and it sits in the DATE header, where the per-row arrows are',
   !!collapseBtn && collapseBtn.closest('th') === head[0]);
const arrows = body.querySelectorAll('button[aria-expanded="true"]');
ok('every multi-slot date’s own arrow agrees that it is open',
   arrows.length >= 1, arrows.length + ' open arrows');

ok('the slot row NAMES the booked act', /Fifty Proof/.test(txt()));
ok('THE SLOT ROW SAYS Booked, which the name alone never did',
   /Slot 1[^|]*?Fifty Proof[\s\S]*?Booked/.test(txt()), txt().slice(0, 320));
ok('and the offered slot says Pending Offer, not Open',
   /Test Artist New/.test(txt()) && /Pending Offer/.test(txt()));
ok('the offered act on a slot row is a profile link, id and all',
   !!body.querySelector('a[href*="artist_id=9"]'));

// ── 4c. Pay ──────────────────────────────────────────────────────────
/* Three things the Pay column has to get right, all of them states this
   repo has shipped wrong before: a laddered gig is a RANGE (a single
   figure reads as the solo rate), an unpriced slot on a priced gig
   quotes the GIG's figure rather than $0.00, and NULL is TBD while 0 is
   a night both sides agreed is free. */
ok('a flat slot shows its own figure', /\$150\.00/.test(txt()), txt().slice(0, 400));
ok('a laddered slot shows the RANGE, not one rung',
   /\$200\.00 – \$400\.00/.test(txt()), txt().slice(0, 460));
ok('an unpriced night reads TBD, never $0.00',
   /TBD/.test(txt()) && !/\$0\.00/.test(txt()), txt().slice(0, 460));

// ── 4d. The three axes ───────────────────────────────────────────────
const rowFor = (needle) => Array.from(body.querySelectorAll('tbody tr'))
  .find(tr => tr.textContent.indexOf(needle) >= 0);

const slot1 = rowFor('Fifty Proof');
ok('a BOOKED slot names the lineup it settled at, not all four',
   !!slot1 && slot1.children[5].textContent.trim() === 'Duo',
   slot1 ? JSON.stringify(slot1.children[5].textContent.trim()) : 'no row');
const slot2 = rowFor('Test Artist New');
ok('an OPEN slot still advertises what it accepts',
   !!slot2 && slot2.children[5].textContent.trim() === 'Solo, Full Band',
   slot2 ? JSON.stringify(slot2.children[5].textContent.trim()) : 'no row');
ok('styles read with a space after each comma, not as stored',
   !!slot2 && slot2.children[6].textContent.trim() === 'Country, Pop',
   slot2 ? JSON.stringify(slot2.children[6].textContent.trim()) : 'no row');
ok('and each slot carries its own act type',
   !!slot1 && slot1.children[4].textContent.trim() === 'Live Band');

const mixed = rowFor('Jan 11 2099');
ok('a MIXED night leaves Artist Type blank on the date line',
   !!mixed && mixed.children[4].textContent.trim() === '',
   mixed ? JSON.stringify(mixed.children[4].textContent.trim()) : 'no row');
ok('and leaves Styles blank there too -- the slot rows carry each',
   !!mixed && mixed.children[6].textContent.trim() === '');
const djRow = rowFor('House, Techno');
ok('while the DJ slot under it says DJ',
   !!djRow && djRow.children[4].textContent.trim() === 'DJ',
   djRow ? JSON.stringify(djRow.children[4].textContent.trim()) : 'no row');
ok('a DJ slot has no lineup at all -- only Live Band splits',
   !!djRow && djRow.children[5].textContent.trim() === '');

// ── 4e. The booked slot's own label, and the profile link ────────────
/* EVERY slot with an act attached is green in the Date column -- booked,
   pending paperwork, an offer out or a pick (2026-12-04, the owner: *"yes
   make those green too"*). So the column means "somebody is on this set"
   and the Status cell says which of the four, in words. Only an empty
   slot stays grey. */
ok('a BOOKED slot label is GREEN in the Date column',
   !!slot1 && /color:#22c55e/.test(slot1.children[0].getAttribute('style')),
   slot1 ? slot1.children[0].getAttribute('style') : 'no row');
ok('an OFFERED slot label is green too',
   !!slot2 && /color:#22c55e/.test(slot2.children[0].getAttribute('style')),
   slot2 ? slot2.children[0].getAttribute('style') : 'no row');
const emptySlot = rowFor('House, Techno');
ok('but an EMPTY slot label stays grey -- nobody is on it',
   !!emptySlot && !/#22c55e/.test(emptySlot.children[0].getAttribute('style')),
   emptySlot ? emptySlot.children[0].getAttribute('style') : 'no row');
const link = slot1 && slot1.querySelector('a');
ok('the booked act is a link to its PUBLIC profile',
   !!link && /\/app\/artist-profile\.html\?artist_id=3/.test(link.getAttribute('href')),
   link ? link.getAttribute('href') : 'no link');
ok('in a NEW TAB, with rel=noopener',
   !!link && link.getAttribute('target') === '_blank'
   && /noopener/.test(link.getAttribute('rel') || ''),
   link ? link.getAttribute('target') + ' / ' + link.getAttribute('rel') : '-');

// ── 4f. The group boundary, and the span that gets out of the way ────
/* There is no browser here and jsdom has no layout engine, so these read
   DECLARATIONS, not rendering -- the same honest limit every CSS suite in
   this repo states. What they pin is the relationship: a rule above each
   date, a rule under the last row of its group, a rail down the left of
   both, and no rule between a date and the sets that belong to it. */
const dateRow = rowFor('Fifty Proof') && body.querySelectorAll('tbody tr')[0];
ok('each date opens its group with a rule ABOVE it',
   !!dateRow && /border-top:2px solid/.test(dateRow.getAttribute('style')),
   dateRow ? dateRow.getAttribute('style') : 'no row');
ok('and no heavy rule BETWEEN a date and its own slots',
   !!dateRow && !/border-bottom:2px/.test(dateRow.getAttribute('style')),
   dateRow ? dateRow.getAttribute('style') : 'no row');
ok('the LAST slot of a date closes the group',
   !!slot2 && /border-bottom:2px solid/.test(slot2.getAttribute('style')),
   slot2 ? slot2.getAttribute('style') : 'no row');
ok('a slot that is not the last keeps the faint hairline',
   !!slot1 && !/border-bottom:2px/.test(slot1.getAttribute('style')),
   slot1 ? slot1.getAttribute('style') : 'no row');
ok('and the rail runs down the left of the date AND its slots',
   !!dateRow && /border-left:3px solid/.test(dateRow.children[0].getAttribute('style'))
   && /border-left:3px solid/.test(slot1.children[0].getAttribute('style')));

/* AN EXPANDED DATE ROW IS A HEADER: the date (and its title), and
   nothing else. Its values are roll-ups of the rows right beneath it,
   so once those are on screen the roll-up is the least precise thing
   there. Collapsed, it is the only row and carries all of it. */
ok('an EXPANDED date shows only the date -- every other cell is empty',
   !!dateRow && [1, 2, 3, 4, 5, 6, 7]
     .every(i => dateRow.children[i].textContent.trim() === ''),
   dateRow ? JSON.stringify(Array.from(dateRow.children)
     .map(td => td.textContent.trim())) : 'no row');
ok('while each slot still shows its own hours',
   !!slot1 && /7:00 PM/.test(slot1.children[1].textContent));
ok('and its own pay, type, lineup, styles and status',
   !!slot1 && /\$150\.00/.test(slot1.children[3].textContent)
   && slot1.children[4].textContent.trim() === 'Live Band'
   && slot1.children[5].textContent.trim() === 'Duo'
   && /Rock, Blues/.test(slot1.children[6].textContent)
   && /Booked/.test(slot1.children[7].textContent),
   slot1 ? JSON.stringify(Array.from(slot1.children)
     .map(td => td.textContent.trim())) : 'no row');

collapseBtn.dispatchEvent(new win.Event('click', { bubbles: true }));
const closedDateRow = body.querySelectorAll('tbody tr')[0];
ok('COLLAPSED, the span comes back -- nothing else is showing the hours',
   /7:00 PM \u2013 11:00 PM/.test(closedDateRow.children[1].textContent),
   JSON.stringify(closedDateRow.children[1].textContent.trim()));
ok('and so do the roll-ups it is the only row for',
   /\$150\.00 \u2013 \$400\.00/.test(closedDateRow.children[3].textContent)
   && /Partly Booked/.test(closedDateRow.children[7].textContent),
   JSON.stringify(Array.from(closedDateRow.children)
     .map(td => td.textContent.trim())));
ok('a COLLAPSED date row\u2019s axis cells sit on one line too',
   [4, 5, 6].every(i => /white-space:nowrap/
     .test(closedDateRow.children[i].getAttribute('style') || '')),
   [4, 5, 6].map(i => closedDateRow.children[i].getAttribute('style'))
     .join(' || '));
ok('and a date standing alone closes its own group',
   /border-bottom:2px solid/.test(closedDateRow.getAttribute('style')),
   closedDateRow.getAttribute('style'));
ok('collapsing closes them all',
   !/Slot 2/.test(body.textContent.replace(/\s+/g, ' ')));
ok('without re-sorting the column it lives in',
   /^Date ▲/.test(body.querySelectorAll('thead th')[0].textContent.trim()),
   JSON.stringify(body.querySelectorAll('thead th')[0].textContent.trim()));
const expandBtn = Array.from(body.querySelectorAll('button'))
  .find(b => /Expand All/.test(b.textContent));
ok('and the button swaps back to Expand All', !!expandBtn);
expandBtn.dispatchEvent(new win.Event('click', { bubbles: true }));
ok('which opens them again', /Slot 2/.test(body.textContent));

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
ok('a handful of dates gets no pager -- furniture over eleven rows is noise',
   !/page 1 of/.test(body3.textContent));
ok('a fresh open starts EXPANDED again, every time',
   /Slot 2/.test(body3.textContent.replace(/\s+/g, ' ')));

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

// ── 6b. The exports, in the owner's order ────────────────────────────
/* 2026-12-04: *"Export to Excel and Export to PDF, make these columns in
   this order: Venue, Date, Title, Slot, Start, End, Status, Pay, Artist,
   Artist Type, Lineup, Styles"*. ONE spec drives both files now -- they
   were two hand-written lists and already disagreed, the CSV carrying
   Artist, Title and Slot and the PDF carrying none of them. So the order
   is read off the CSV and the PDF is asserted to match it header for
   header, which is the only check that keeps them from drifting apart
   again. */
const EXPORT_ORDER = ['Venue', 'Date', 'Title', 'Slot', 'Start', 'End',
                      'Status', 'Pay', 'Artist', 'Artist Type', 'Lineup',
                      'Styles'];
let csvText = '';
let pdfHtml = '';
{
  const dom3 = new JSDOM('<!doctype html><html><body></body></html>',
                         { runScripts: 'dangerously' });
  const w3 = dom3.window;
  w3.matchMedia = () => ({ matches: false, addListener() {}, removeListener() {} });
  /* `Blob` and `URL` go in as PARAMETERS, not as properties of `window`.
     The loader is `new Function(...)`, whose body runs in Node's global
     scope, so a bare `new Blob(...)` inside the module reaches NODE's
     Blob and never the one set on this jsdom window -- the first version
     of this block stubbed `w3.Blob` and captured an empty string, which
     is the same shape of mistake as a fix that cannot observe the state
     it was written for. */
  const FakeBlob = function (parts) { this._text = (parts || []).join(''); };
  const FakeURL = {
    createObjectURL: (b) => { csvText = (b && b._text) || ''; return 'blob:x'; },
    revokeObjectURL: () => {},
  };
  const ld = (f) => new Function('window', 'document', 'Blob', 'URL',
    fs.readFileSync(f, 'utf8'))(w3, w3.document, FakeBlob, FakeURL);
  ld(HOVER); ld(MODAL); ld(GLT); ld(APIG);
  const realCreate = w3.document.createElement.bind(w3.document);
  w3.document.createElement = (tag) => {
    const el = realCreate(tag);
    if (String(tag).toLowerCase() === 'a') el.click = () => {};
    return el;
  };
  // The PDF opens a window and writes into it.
  w3.open = () => ({
    document: {
      open() {}, close() {},
      write(h) { pdfHtml += h; },
    },
  });
  w3._vcgGigsCache = () => GIGS;
  w3._vcgVenueName = 'Aztec';
  new Function('window', 'document', 'Blob', 'URL',
               launcher)(w3, w3.document, FakeBlob, FakeURL);
  w3.openVenueCreateGigsList();
  w3._publicGigsListExportCsv();
  w3._publicGigsListExportPdf();
}

const csvHeader = (csvText.split('\n')[0] || '').trim();
ok('the CSV header is exactly the owner’s order',
   csvHeader === EXPORT_ORDER.join(','), JSON.stringify(csvHeader));
ok('no City or State on a venue’s own list -- it knows where it is',
   !/City|State/.test(csvHeader), csvHeader);
const pdfHeads = (pdfHtml.match(/<th>([^<]*)<\/th>/g) || [])
  .map(h => h.replace(/<\/?th>/g, ''));
ok('and the PDF carries the SAME columns, header for header',
   pdfHeads.join(',') === EXPORT_ORDER.join(','), JSON.stringify(pdfHeads));
/* ONE LINE PER SLOT in both, whatever is open or closed on screen: a
   schedule somebody downloads has to name every set. */
const csvLines = csvText.trim().split('\n');
ok('one CSV line per SLOT, not per date -- five slots plus the header',
   csvLines.length === 6, csvLines.length + ' lines');
ok('each slot line carries its own slot number',
   /Slot 1/.test(csvText) && /Slot 2/.test(csvText), csvLines[1]);
ok('and its own pay and status, not the night’s roll-up',
   /\$150\.00/.test(csvText) && /Pending Offer/.test(csvText),
   csvLines.slice(1, 3).join(' || '));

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
