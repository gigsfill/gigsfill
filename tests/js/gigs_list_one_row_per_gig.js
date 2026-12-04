/**
 * The "Show All Gigs" list: one row per GIG, slots indented behind an arrow.
 *
 * 2026-11-21, the owner: *"Let's change this so it only shows one row per
 * gig, even if there's multi slots. If multi slots have an arrow button that
 * the user can show or hide all of the slots below it indented."*
 *
 * Driven in jsdom against the REAL app/static/js/public-gigs-list-modal.js,
 * loaded whole -- it is a self-contained IIFE whose only dependency is the
 * DOM. There is no layout engine here, so nothing below says anything about
 * how the list LOOKS (the standing note about jsdom in CLAUDE.md). What it
 * does settle is what a text-reading test can:
 *
 *   • one row per gig, not per slot
 *   • the slots are hidden until the arrow is pressed, and hidden again
 *     after a second press
 *   • they come back in slot order, under their own gig
 *   • the children stay with their parent across a SORT -- the reason they
 *     hang off the parent row instead of sitting in STATE.rows, and the one
 *     thing that would break silently and look fine on first open
 *   • the EXPORT still has a line per slot. Collapsing the screen must not
 *     quietly shorten the CSV, which is what someone downloading a schedule
 *     is actually after.
 *   • and the three callers that pass FLAT rows are untouched.
 *
 * Run: node tests/js/gigs_list_one_row_per_gig.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/public-gigs-list-modal.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
process.on('exit', () => {
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else console.log('\nALL PASS');
});

// Far-future dates, so "past gigs" never collapses the rows under test.
const D1 = '2099-06-05';
const D2 = '2099-06-12';

function build() {
  const dom = new JSDOM('<!doctype html><html><body></body></html>', {
    url: 'http://localhost/app/venue-create-gigs.html?venue_id=20',
    runScripts: 'outside-only', pretendToBeVisual: true,
  });
  const w = dom.window;
  w.Blob = class { constructor(parts) { this.parts = parts; } };
  w.URL.createObjectURL = () => 'blob:x';
  w.URL.revokeObjectURL = () => {};
  const saved = [];
  // Catch the CSV without touching the filesystem.
  const realCreate = w.document.createElement.bind(w.document);
  w.document.createElement = function (tag) {
    const el = realCreate(tag);
    if (String(tag).toLowerCase() === 'a') {
      Object.defineProperty(el, 'click', { value: () => saved.push(el._csv || '') });
    }
    return el;
  };
  w.Blob = class { constructor(parts) { saved.push(String(parts[0])); } };
  dom.window.eval(SRC);
  return { w, dom, saved };
}

function rowsText(w) {
  return Array.from(w.document.querySelectorAll('#publicGigsListBody tbody tr'))
    .map(tr => tr.textContent.replace(/\s+/g, ' ').trim())
    .filter(Boolean);
}

/* One three-slot night and one ordinary single-slot night, shaped exactly
   as the venue launcher in venue-create-gigs.html shapes them. */
function grouped() {
  return [
    {
      date: D1, venue_id: 20, venue_name: 'Bobs Bar', title: 'Saturday',
      start_time: '19:00', end_time: '23:30', is_multi_slot: true,
      _row_id: 970, _slot_count: 3, _artist_summary: '2 of 3 booked',
      artist_name: '', artist_id: null, _no_venue_link: true,
      _children: [
        { slot_number: 1, start_time: '19:00', end_time: '20:00',
          artist_name: 'Opening Act', artist_id: 311 },
        { slot_number: 2, start_time: '20:30', end_time: '22:00',
          artist_name: '', artist_id: null },
        { slot_number: 3, start_time: '22:00', end_time: '23:30',
          artist_name: 'Headline Act', artist_id: 310 },
      ],
    },
    {
      date: D2, venue_id: 20, venue_name: 'Bobs Bar', title: '',
      start_time: '20:00', end_time: '23:00', is_multi_slot: false,
      _row_id: 971, artist_name: 'Solo Act', artist_id: 312,
      _no_venue_link: true,
    },
  ];
}

const COLUMNS = ['date', 'venue', 'artist', 'time'];

/* EXPANDED BY DEFAULT since 2026-12-04, the owner: *"default this popup
   as Expand All defaulted on."* This block used to assert the opposite
   and is repointed, not loosened -- it was pinning the arrangement an
   owner decision replaced, the same correction `test_review_gate.py`
   needed when it pinned `date('now')`. What still matters is unchanged:
   ONE row per gig with its slots attached as children, never one row per
   slot, so the footer's "N gigs total" counts gigs. */
// ── expanded by default ───────────────────────────────────────────────────
{
  const { w } = build();
  w.openPublicGigsListModal({ title: 'All Gigs', rows: grouped(), columns: COLUMNS });
  const rows = rowsText(w);
  check('one row per gig plus its own slots, never one row per slot',
        rows.length === 5,
        rows.length + ' rows: ' + JSON.stringify(rows));
  check('the multi-slot night says how many slots it has',
        /3 slots/.test(rows[0]), rows[0]);
  check('its slots are already showing',
        /Slot 1/.test(rows[1]) && /Slot 3/.test(rows[3]), JSON.stringify(rows));
  /* `_artist_summary` is read COLLAPSED. An expanded date row is a header
     from 2026-12-04 -- every value cell goes empty while its own slot rows
     are on screen, because the date line's values are roll-ups of exactly
     those rows. Date and Venue stay, being identity rather than value,
     which is why the "3 slots" chip above is still readable. The summary
     lives in the Artist cell, so it is a value. */
  w._publicGigsListToggleRow('970');
  const closed = rowsText(w);
  check('collapsed, it summarises the line-up instead of naming one act',
        /2 of 3 booked/.test(closed[0]), closed[0]);
  w._publicGigsListToggleRow('970');
  check('the single-slot night still names its act',
        /Solo Act/.test(rows[4]), rows[4]);
  check('the footer counts GIGS, not the rows on screen',
        /2 gigs total/.test(w.document.getElementById('publicGigsListBody').textContent)
        && /3 slots/.test(w.document.getElementById('publicGigsListBody').textContent));
}

// ── the arrow ─────────────────────────────────────────────────────────────
{
  const { w } = build();
  w.openPublicGigsListModal({ title: 'All Gigs', rows: grouped(), columns: COLUMNS });

  const btns = Array.from(w.document.querySelectorAll('#publicGigsListBody tbody button'));
  check('only the multi-slot gig gets an arrow', btns.length === 1,
        btns.length + ' arrows');
  check('and it reports itself expanded',
        btns[0] && btns[0].getAttribute('aria-expanded') === 'true');

  let rows = rowsText(w);
  check('every slot is listed', rows.length === 5,
        rows.length + ' rows: ' + JSON.stringify(rows));
  check('in slot order, under their own gig',
        /Slot 1/.test(rows[1]) && /Slot 2/.test(rows[2]) && /Slot 3/.test(rows[3]),
        JSON.stringify(rows));
  check('an unbooked slot reads Open rather than blank',
        /Open/.test(rows[2]), rows[2]);
  check('a booked slot names its act', /Headline Act/.test(rows[3]), rows[3]);
  check('the slot rows do not repeat the venue name',
        !/Bobs Bar/.test(rows[1]), rows[1]);

  w._publicGigsListToggleRow('970');
  check('pressing the arrow hides them', rowsText(w).length === 2);
  check('and it reports itself collapsed',
        w.document.querySelector('#publicGigsListBody tbody button')
          .getAttribute('aria-expanded') === 'false');
  w._publicGigsListToggleRow('970');
  check('pressing it again brings them back', rowsText(w).length === 5);
}

// ── sorting must not separate a gig from its slots ───────────────────────
{
  const { w } = build();
  w.openPublicGigsListModal({ title: 'All Gigs', rows: grouped(), columns: COLUMNS });
  w._publicGigsListSort('artist');   // any sort that is not the date default
  const rows = rowsText(w);
  const parentAt = rows.findIndex(r => /3 slots/.test(r));
  check('the gig is still in the list after a sort', parentAt !== -1,
        JSON.stringify(rows));
  check('and its slots are still the rows directly beneath it',
        parentAt !== -1
        && /Slot 1/.test(rows[parentAt + 1] || '')
        && /Slot 2/.test(rows[parentAt + 2] || '')
        && /Slot 3/.test(rows[parentAt + 3] || ''),
        JSON.stringify(rows));
  check('the expansion survived the sort', rows.length === 5, rows.length + '');
}

// ── the export keeps every slot ───────────────────────────────────────────
{
  const { w, saved } = build();
  w.openPublicGigsListModal({ title: 'All Gigs', rows: grouped(),
                              columns: COLUMNS, exportBasename: 'x' });
  /* The export reads `_flatRows`, never the screen: one line per SLOT,
     whatever is open or closed. Collapsing first is the case that used to
     be the default and is still the one worth proving. */
  w._publicGigsListToggleRow('970');
  w._publicGigsListExportCsv();
  const csv = saved.join('\n');
  const lines = csv.trim().split('\n');
  check('the CSV has a line per slot, not per gig', lines.length === 5,
        (lines.length - 1) + ' data lines');
  check('including the slot numbers',
        /Slot 1/.test(csv) && /Slot 2/.test(csv) && /Slot 3/.test(csv));
  check('and both acts on the multi-slot night',
        /Opening Act/.test(csv) && /Headline Act/.test(csv));
  check('and the single-slot gig exactly once',
        (csv.match(/Solo Act/g) || []).length === 1);
}

// ── a flat caller is untouched ────────────────────────────────────────────
{
  const { w } = build();
  // artist-profile / public-gigs / venue-profile all pass rows like this.
  w.openPublicGigsListModal({
    title: 'All Gigs',
    rows: [
      { date: D1, venue_name: 'Room A', venue_id: 1, city: 'Nashville', state: 'TN',
        start_time: '19:00', end_time: '22:00' },
      { date: D1, venue_name: 'Room B', venue_id: 2, city: 'Austin', state: 'TX',
        start_time: '20:00', end_time: '23:00', is_multi_slot: true, slot_number: 2 },
    ],
  });
  const rows = rowsText(w);
  check('flat rows render one per row as before', rows.length === 2,
        JSON.stringify(rows));
  check('no arrow appears on a row with no children',
        w.document.querySelectorAll('#publicGigsListBody tbody button').length === 0);
  check('a lone slot row still says which slot it is',
        /Slot 2/.test(rows[1]), rows[1]);
}

// ── a row with children but no id cannot be expanded ─────────────────────
{
  const { w } = build();
  w.openPublicGigsListModal({
    title: 'All Gigs', columns: COLUMNS,
    rows: [{ date: D1, venue_name: 'Room A', start_time: '19:00',
             _children: [{ slot_number: 1, start_time: '19:00' }] }],
  });
  check('no id means no arrow, rather than an arrow that toggles the wrong gig',
        w.document.querySelectorAll('#publicGigsListBody tbody button').length === 0);
}
