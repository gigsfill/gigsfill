/**
 * One venue in view still gets a button.
 *
 * 2026-11-23, the owner: *"fridays past calendar, show all venues, the
 * arrow doesnt show Venue Dmoe but its gigs show on calendar."*
 *
 * Measured against the live database before changing anything:
 * `GET /api/gigs?artist_id=1` returns 32 gigs and every one of them is
 * at Venue Demo -- Wolfe Canyon is hidden and the Aztec hand-books, so
 * both are correctly absent for that artist. One venue in view, and
 * `_renderVenueToggles` had an early return at `venues.length < 2`
 * ("one venue is not a choice") that emptied the list. The arrow opened
 * onto nothing while the calendar was full of gigs.
 *
 * The second failure was the silent one. `_venueIdsInView` is recorded
 * ABOVE that return, so Show All Venues switched the single venue off,
 * emptied the calendar, and left the list closed -- `_setVenueListOpen`
 * refuses to open a wrap with no children. A blank calendar, no visible
 * cause, and the only way back is the button that caused it.
 *
 * The real `_renderVenueToggles` is sliced out and run, so this fails if
 * the early return comes back in any form.
 *
 * Run: node tests/js/one_venue_is_still_a_choice.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/artist.book-gigs.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
process.on('exit', () => {
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else console.log('\nALL PASS');
});

/* Brace-bounded, never a fixed window: a def-to-def or N-character
   slice widens or truncates silently (CLAUDE.md). */
function slice(decl) {
  const at = SRC.indexOf(decl);
  if (at < 0) throw new Error('not found: ' + decl);
  let depth = 0;
  for (let j = SRC.indexOf('{', at); j < SRC.length; j++) {
    if (SRC[j] === '{') depth++;
    else if (SRC[j] === '}') { depth--; if (!depth) return SRC.slice(at, j + 1); }
  }
  throw new Error('unbalanced: ' + decl);
}

const FN = slice('function _renderVenueToggles(');

/* Run it for real: the function plus one call, with the rows injected as
   a JSON literal so nothing about the page's own loading is involved. */
function render(rows) {
  const dom = new JSDOM(
    '<!doctype html><html><body>'
    + '<div id="venueToggles" style="display:none;" data-wanted="1"></div>'
    + '</body></html>');
  const vm = require('vm');
  const sandbox = {
    document: dom.window.document,
    _venueOff: new Set(),
    _venueIdsInView: [],
    applyFilters: function () {},
    esc: function (s) { return String(s); },
  };
  const ctx = vm.createContext(sandbox);
  vm.runInContext(FN + '\n_renderVenueToggles(' + JSON.stringify(rows) + ');',
                  ctx);
  const wrap = dom.window.document.getElementById('venueToggles');
  return {
    wrap: wrap,
    names: [...wrap.querySelectorAll('.venue-toggle')]
      .map(b => b.textContent.trim()),
    ids: [...wrap.querySelectorAll('.venue-toggle')]
      .map(b => b.getAttribute('data-venue-id')),
    inView: sandbox._venueIdsInView,
  };
}

/* ---- the reported state: one venue, many gigs ---- */
const ONE = Array.from({ length: 13 }, (_, i) => (
  { id: 100 + i, venue_id: 1, venue_name: 'Venue Demo' }));
const one = render(ONE);

check('one venue renders one button', one.ids.length === 1,
      'got ' + one.ids.length + ' buttons: ' + JSON.stringify(one.names));
check('the button names the venue',
      one.names.length === 1 && one.names[0].indexOf('Venue Demo') === 0,
      JSON.stringify(one.names));
check('the button carries the gig count',
      one.names.length === 1 && /\(13\)/.test(one.names[0]),
      JSON.stringify(one.names));
check('the list is no longer emptied', one.wrap.innerHTML.trim() !== '');
/* The exact condition `_setVenueListOpen` tests before it will open the
   row. With no children the arrow is inert however many times it is
   clicked, which is what the owner saw. */
check('the arrow now has something to open', one.wrap.children.length > 0);
check('the list is displayed when wanted',
      one.wrap.style.display === 'flex', one.wrap.style.display);
check('Show All Venues knows about that venue',
      one.inView.length === 1 && one.inView[0] === '1',
      JSON.stringify(one.inView));

/* ---- positive control: the multi-venue case still works ----
   An assertion that only ever sees one venue would pass just as well
   against a function that renders exactly one button and drops the
   rest. */
const TWO = [
  { id: 1, venue_id: 1, venue_name: 'Venue Demo' },
  { id: 2, venue_id: 19, venue_name: 'Wolfe Canyon Taphouse' },
  { id: 3, venue_id: 19, venue_name: 'Wolfe Canyon Taphouse' },
];
const two = render(TWO);
check('two venues render two buttons', two.ids.length === 2,
      JSON.stringify(two.names));
check('sorted by name',
      two.names[0].indexOf('Venue Demo') === 0
      && two.names[1].indexOf('Wolfe Canyon') === 0,
      JSON.stringify(two.names));
check('counts are per venue',
      /\(1\)/.test(two.names[0]) && /\(2\)/.test(two.names[1]),
      JSON.stringify(two.names));

/* ---- and nothing at all still renders nothing ----
   "One is a choice" must not become "zero is a choice": an empty
   calendar has no venues to offer, and a bare row under it would be a
   control for nothing. */
const none = render([]);
check('no gigs renders no buttons', none.ids.length === 0);
check('no gigs leaves the row hidden',
      none.wrap.style.display === 'none', none.wrap.style.display);

/* ---- a row with no venue_id is still skipped ---- */
const bad = render([{ id: 1, venue_id: null, venue_name: 'Nowhere' }]);
check('a gig with no venue_id contributes no button', bad.ids.length === 0,
      JSON.stringify(bad.names));
