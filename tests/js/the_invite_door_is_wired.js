/**
 * The two "go and add some artists" buttons in the venue's gig modal.
 *
 * 2026-11-23, the owner, reading them off the screen: *"Find artists to
 * add -> . My Artists"* ... *"these buttons not working in venue edit gig
 * modal"*.
 *
 * Two defects, and the first is the interesting one.
 *
 * 1. **`window._gmFindArtists` and `window._gmManageRoster` were declared
 *    INSIDE `_awaitingBlock`, after its empty-list `return`.** Both sit at
 *    column 0, which is why it read as top-level code, but JavaScript does
 *    not care about indentation. `_findArtistsRow` is a *function
 *    declaration*, so it hoisted within that body and the buttons rendered
 *    perfectly; the two `window.` lines are *statements*, so the empty
 *    path returned before reaching them and both buttons were wired to
 *    `undefined`. The empty chase list is the state this door exists FOR,
 *    so it was dead in exactly the case it was built for -- and alive
 *    afterwards, if the venue had first opened a night that did have acts
 *    to chase. That is why it looked intermittent.
 *
 * 2. **`window._gmClose` does not close this modal.** It is assigned by
 *    `renderGigModal`, and the venue calendar never routes an OPEN gig
 *    through it -- it opens its own `#gigModal` edit form and mounts the
 *    roster panel into that. So `_gmClose` was undefined on the one page
 *    these buttons exist, the `try` swallowed it, and the search panel
 *    scrolled into view behind a modal still covering the screen. The
 *    comment above the handler predicted this failure precisely; it just
 *    named the wrong closer.
 *
 * Both are invisible to a source grep -- the file contains every name it
 * is supposed to contain. So this file loads the real module and asks the
 * runtime.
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
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
/* A crash must never be able to print ALL PASS. */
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

const GIG_ID = 900;

/* The venue calendar page as the modal really finds it: its own
   `#gigModal` overlay (NOT the shared `#modalOverlay`, which this page
   does not have), the tab strip, and the panels the two buttons aim at. */
function build(opts) {
  opts = opts || {};
  const dom = new JSDOM(`<!doctype html><html><body>
    <div class="modal-overlay" id="gigModal">
      <div class="modal-section">the edit form</div>
    </div>
    <button class="tab active" onclick="switchTab('calendar', this)">Calendar</button>
    <button class="tab" onclick="switchTab('artists', this)">My Artists</button>
    <div class="tab-content active" id="calendar-tab">
      <div id="searchArtistsSection" style="display:none"></div>
      <span id="searchToggleIcon">&#9658;</span>
    </div>
    <div class="tab-content" id="artists-tab"></div>
  </body></html>`, {
    url: 'http://localhost/app/venue-create-gigs.html?venue_id=20',
    runScripts: 'outside-only', pretendToBeVisual: true,
  });
  const w = dom.window;
  w.venueId = 20;
  w.fetch = async () => ({ ok: false });
  w.eval(ROWSRC);
  w.eval(MODAL);
  /* The jump and the tab switcher belong to `venue.create-gigs.js` and
     `venue-create-gigs-init.js`; stubbed here so what is recorded is the
     HANDOVER, which is this module's half of the contract. */
  w.__handed = [];
  w.__tabbed = [];
  if (!opts.noJump) {
    w.gfFindArtistsForGig = (gig) => w.__handed.push(gig);
  }
  w.switchTab = (tab) => {
    w.__tabbed.push(tab);
    w.document.querySelectorAll('.tab-content')
      .forEach(c => c.classList.remove('active'));
    const el = w.document.getElementById(tab + '-tab');
    if (el) el.classList.add('active');
  };
  return w;
}

function shut(w) {
  return w.document.getElementById('gigModal').classList.contains('hidden');
}

console.log('\n── the handlers exist as soon as the file is loaded ──');

{
  /* The whole defect, in one assertion. Nothing has been rendered and
     nothing has been called: loading the module is all a page does before
     an inline `onclick` can fire. */
  const w = build();
  check('window._gmFindArtists is a function at load',
        typeof w._gmFindArtists === 'function', typeof w._gmFindArtists);
  check('window._gmManageRoster is a function at load',
        typeof w._gmManageRoster === 'function', typeof w._gmManageRoster);

  /* The general form, so the NEXT one is caught by the same file. Every
     `window.x = ...` written at column 0 in this module must really be at
     top level -- a column-0 assignment nested inside a renderer is exactly
     what shipped, and it is unreadable from the source. */
  const declared = [...new Set(
    [...MODAL.matchAll(/^window\.([A-Za-z_]\w*) = /gm)].map(m => m[1]))];
  check('the scan found the column-0 assignments at all',
        declared.length >= 10, String(declared.length));
  const dead = declared.filter(n => typeof w[n] !== 'function');
  check('every column-0 window assignment really is top level',
        dead.length === 0,
        'declared at column 0 but undefined after load: ' + JSON.stringify(dead));
}

console.log('\n── the empty chase list is the state the door exists for ──');

{
  /* `_awaitingBlock` with nobody to chase: the branch that returns early,
     which is the branch that used to skip the handler assignments. Driven
     through `w.eval` because the function is module-private. */
  const w = build();
  const html = w.eval(
    "_awaitingBlock({id:" + GIG_ID + ",venue_id:20,is_draft:false,"
    + "availability_awaiting:[],availability_roster:[]})");
  const T = w.gfLineupRow.TEXT;
  check('the empty state still offers both doors',
        html.includes(T.findArtistsLabel) && html.includes(T.manageRosterLabel),
        html.slice(0, 160));

  /* Every handler the rendered buttons NAME is callable. Read out of the
     markup rather than hardcoded, so renaming a button's target without
     defining it fails here. */
  const named = [...new Set(
    [...html.matchAll(/onclick="window\.([A-Za-z_]\w*)\(/g)].map(m => m[1]))];
  check('the empty state names two handlers', named.length === 2,
        JSON.stringify(named));
  const dead = named.filter(n => typeof w[n] !== 'function');
  check('and both are defined, so neither click is a no-op',
        dead.length === 0, JSON.stringify(dead));
}

console.log('\n── pressing them ──');

{
  const w = build();
  check('the modal starts open', !shut(w));
  w._gmFindArtists(GIG_ID);
  check('Find artists hands over the gig',
        w.__handed.length === 1
        && Number(w.__handed[0].id) === GIG_ID, JSON.stringify(w.__handed));
  /* The destination is the search panel on the page UNDERNEATH this
     modal. Leaving the modal up scrolls a covered element into view,
     which is indistinguishable from the button doing nothing -- and is
     what `_gmClose` being undefined on this page actually did. */
  check('and closes the venue gig modal so the panel is visible', shut(w));
}

{
  const w = build();
  w._gmManageRoster();
  check('My Artists switches to the roster tab',
        w.__tabbed.length === 1 && w.__tabbed[0] === 'artists',
        JSON.stringify(w.__tabbed));
  check('the My Artists panel is the active one',
        w.document.getElementById('artists-tab').classList.contains('active'));
  check('and it closes the modal too', shut(w));
}

{
  /* `.modal-overlay.hidden` is `display:none !important` on this page, so
     the class is the whole close. Pinned because the fix relies on it:
     if that rule ever loses `!important`, an inline display on the
     overlay would outrank it (the standing lesson about inline display
     beating a collapse class). */
  const css = fs.readFileSync(
    path.join(ROOT, 'app/venue-create-gigs.html'), 'utf8');
  check('the hidden class really hides the overlay on this page',
        /\.modal-overlay\.hidden\s*\{[^}]*display:\s*none\s*!important/
          .test(css));
}

console.log('\n── and nothing is offered where it cannot work ──');

{
  /* The same module loads on the artist page, where neither the search
     panel nor those tabs exist. */
  const w = build({ noJump: true });
  const html = w.eval(
    "_awaitingBlock({id:" + GIG_ID + ",venue_id:20,is_draft:false,"
    + "availability_awaiting:[],availability_roster:[]})");
  check('no door is rendered where the jump does not exist',
        !html.includes(w.gfLineupRow.TEXT.findArtistsLabel), html.slice(0, 160));
}
