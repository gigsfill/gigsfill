/* Editing a booked gig must offer a way to save it.
 *
 * 2026-12-01, the owner: *"venue user clicks on this booked gig now,
 * clicks Edit gig, changes the time, but the modal doesn't have a SAve Gig
 * button, still only has Edit Gig and Cancel Gig and Close. should follow
 * same path as a normal gig that's booked."*
 *
 * The cause was a missing `const`. Inside `addBookedSlotRow`, three
 * sibling rows are each declared from `lastRow` -- `typeRow`,
 * `stylesRow`, `lineupRow` -- and `repertoireRow` was used without being
 * one of them. Reading an undeclared identifier is a ReferenceError, so
 * the function threw on EVERY booked gig and `openBookedGigEdit` aborted
 * two lines before the code that shows Save Changes and hides Edit Gig.
 * The slot rows had already been built, which is exactly why the venue
 * could change the time and then had nothing to save it with. Live since
 * the repertoire field shipped on 2026-11-19.
 *
 * WHY THIS HARNESS. `openBookedGigEdit` lives inside the page's
 * DOMContentLoaded closure and is on no namespace, so it cannot be
 * called. Booting the whole page in jsdom would mean stubbing dozens of
 * endpoints. Instead the function's source is isolated -- by asking the
 * ENGINE where it ends, after an indentation search and two hand-rolled
 * brace scanners each gave a different wrong answer (nested template
 * literals defeat both) -- and run against recorder stubs for the few
 * things it reaches outside itself.
 *
 * What that buys: a ReferenceError anywhere in this function fails this
 * test by name. `node --check` cannot catch one, and neither can any
 * source grep, because the identifier exists elsewhere in the file.
 *
 * The gig is the owner's real one: 776, multi-slot, slot 1 open, slot 2
 * booked, pay NULL throughout.
 *
 * Run: node tests/js/editing_a_booked_gig_offers_a_save_button.js
 */
const fs = require('fs');
const { JSDOM } = require('jsdom');
const src = fs.readFileSync('app/static/js/venue.create-gigs.js', 'utf8');

// exact span, by asking the engine when the text first parses as a function
const i = src.indexOf('async function openBookedGigEdit(gig)');
const lines = src.slice(i).split('\n');
let acc = '', body = null;
for (let n = 0; n < lines.length; n++) {
  acc += lines[n] + '\n';
  try { new Function('return (' + acc + ')'); body = acc; break; } catch (e) {}
}
if (!body) { console.log('could not isolate the function'); process.exit(1); }
console.log('isolated ' + body.split('\n').length + ' lines of openBookedGigEdit\n');

const ids = ['gigArtistInfo','saveGig','editGigBtn','deleteGig','modalTitle',
             'gigTitle','gigNotes','slotList','slotBuilder','recurringBlock',
             'recurringOptions','gigTemplatesRow','recurringGig'];
const html = '<!doctype html><div class="modal-section"></div>'
  + '<div class="modal-row"><input id="recurringGig"></div>'
  + ids.filter(x => x !== 'recurringGig')
      .map(x => `<div id="${x}"></div>`).join('');
const dom = new JSDOM(html, { url: 'https://gigsfill.com/app/venue-create-gigs.html?venue_id=21' });
const w = dom.window;

// does this jsdom understand :has()? a browser does.
let hasOK = true;
try { w.document.querySelector('.modal-row:has(#recurringGig)'); }
catch (e) { hasOK = false; console.log('NOTE: this jsdom cannot do :has() -> ' + e.message); }
console.log(':has() supported here:', hasOK, '\n');

const calls = [];
const stub = (name, ret) => (...a) => { calls.push(name); return ret; };
const sandbox = {
  document: w.document, window: w,
  _payParts: (v) => (v === null || v === undefined || v === '')
    ? { dollars: null, cents: null } : { dollars: String(Math.floor(v)), cents: '00' },
  /* A row with the four sub-rows a real one has, so the LOCKING is
     observable: a booked slot must not offer its artist type, styles,
     line-up or repertoire for editing -- the act agreed to those. Without
     these children the test only proves the function does not throw, and
     a mutation replacing the lookup with `null` passed. */
  addSlotRow: (...a) => {
    calls.push('addSlotRow');
    const d = w.document.createElement('div');
    d.className = 'slot-row';
    d.innerHTML = '<div><select class="slot-artist-type"></select></div>'
      + '<div class="slot-styles-row"></div>'
      + '<div class="slot-lineup-row"></div>'
      + '<div class="slot-repertoire-row"></div>';
    w.document.getElementById('slotList').appendChild(d);
  },
  api: async (u) => { calls.push('api:' + u); return []; },
  slotCounter: 0, selectedGig: null,
  isGigStartedToday: (g) => { calls.push('isGigStartedToday'); return false; },
  isGigEndPassed: (g) => { calls.push('isGigEndPassed'); return false; },
  /* The in-progress sweep (2026-12-05). This function's last statement
     calls it, and the lock's own behaviour is pinned by
     `tests/js/a_gig_in_progress_is_read_only.js`; here it only has to
     exist, or the ReferenceError this suite was built to catch fires on
     a name that is perfectly in scope in the real closure. */
  _lockGigModalIfUnderway: stub('_lockGigModalIfUnderway'),
  console,
};
w.gfGigSpec = { load: stub('gfGigSpec.load') };
w.gfGigPay  = { load: stub('gfGigPay.load') };

const names = Object.keys(sandbox);
const fn = new Function(...names, 'return (' + body + ')')(...names.map(n => sandbox[n]));

const gig = { id: 776, date: '2026-12-01', start_time: '19:00', end_time: '23:00',
  pay: null, status: 'open', is_draft: 0, is_multi_slot: 1, artist_id: null,
  hold_status: 'exhausted', title: 'Test Draft Gig', notes: '', venue_id: 21,
  artist_type: 'Live Band', band_formats: 'Full Band', styles: '', repertoire: 'Covers',
  slots: [
    { id: 1121, slot_id: 1121, slot_number: 1, start_time: '19:00', end_time: '21:00',
      status: 'open', artist_id: null, pay: null, deal_type: 'flat' },
    { id: 1122, slot_id: 1122, slot_number: 2, start_time: '21:00', end_time: '23:00',
      status: 'booked', artist_id: 38, pay: null, deal_type: 'flat' },
  ],
};

(async () => {
  const saveBtn = w.document.getElementById('saveGig');
  const editBtn = w.document.getElementById('editGigBtn');
  saveBtn.style.display = 'none';   // as _showBookedGigModal leaves them
  editBtn.style.display = '';
  let threw = null;
  try { await fn(gig); } catch (e) { threw = e; }
  let failed = 0;
  const ok = (name, cond, extra) => {
    if (!cond) failed++;
    console.log((cond ? 'PASS  ' : 'FAIL  ') + name
                + (extra === undefined ? '' : '  ' + extra));
  };

  console.log('');
  ok('it did not throw', threw === null,
     threw ? threw.constructor.name + ': ' + threw.message
             + '  [last calls: ' + calls.slice(-4).join(' -> ') + ']'
           : 'a ReferenceError here aborts before the buttons are set');
  ok('Save Changes is shown', saveBtn.style.display === 'block',
     JSON.stringify(saveBtn.style.display));
  ok('Edit Gig is hidden', editBtn.style.display === 'none',
     JSON.stringify(editBtn.style.display));
  ok('the modal says Edit Gig',
     w.document.getElementById('modalTitle').textContent === 'Edit Gig',
     JSON.stringify(w.document.getElementById('modalTitle').textContent));
  ok('a row was built for each slot',
     calls.filter((c) => c === 'addSlotRow').length === 2,
     calls.filter((c) => c === 'addSlotRow').length + ' rows');
  ok('the slot builder was revealed',
     w.document.getElementById('slotBuilder').style.display === 'block');
  ok('the pay panel was loaded AFTER the rows exist',
     calls.indexOf('gfGigPay.load') > calls.lastIndexOf('addSlotRow'),
     calls.join(' -> '));

  /* The BOOKED slot is the last row added, and its four locked sub-rows
     are what the throwing line was there to hide. Asserted because "it
     did not throw" is satisfied by a lookup that finds nothing. */
  const rows = w.document.getElementById('slotList').children;
  const booked = rows[rows.length - 1];
  for (const sel of ['.slot-styles-row', '.slot-lineup-row',
                     '.slot-repertoire-row']) {
    const el = booked.querySelector(sel);
    ok('a booked slot locks ' + sel,
       el && el.style.display === 'none',
       el ? JSON.stringify(el.style.display) : 'missing from the row');
  }
  const typeEl = booked.querySelector('.slot-artist-type');
  ok('a booked slot locks its artist type',
     typeEl && typeEl.closest('div').style.display === 'none',
     typeEl ? JSON.stringify(typeEl.closest('div').style.display) : 'missing');
  ok('the booked row is marked so validation skips it',
     booked.dataset.isBooked === 'true', booked.dataset.isBooked);

  console.log('\n' + (failed ? failed + ' FAILED' : 'all ok'));
  process.exitCode = failed ? 1 : 0;
})();
