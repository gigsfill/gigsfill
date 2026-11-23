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

/* Titles go through `_esc`, so compare against the escaped form rather
   than decoding the whole document -- a title containing an `&` or a
   quote would otherwise look absent on a correct render. */
const _esc_amp = (t) => String(t).replace(/&/g, '&amp;')
  .replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');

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

console.log('\n── the labels are capitalized the way the owner asked ──');

{
  /* 2026-11-23, the owner: *"the button 'Find artist to add' (and the
     other button to the left), capitalize each word."* Each WORD, which
     is stricter than editorial title case -- "For", "About" and "This"
     are capitalized too. Asserted over the TEXT constants rather than
     over rendered markup, because that is where a label can be changed
     without anyone reading it. */
  const w = build();
  const T = w.gfLineupRow.TEXT;
  const titled = ['askTheseLabel', 'findArtistsLabel', 'manageRosterLabel',
                  'publishAndAskLabel'];
  for (const key of titled) {
    const lit = String(T[key] || '');
    const words = lit.split(/\s+/).filter((x) => /[A-Za-z]/.test(x));
    const lower = words.filter((x) => /^[a-z]/.test(x));
    check(key + ' capitalizes every word ("' + lit + '")',
          words.length > 0 && lower.length === 0, JSON.stringify(lower));
  }
  /* And the one the owner renamed, by name -- a capitalization check
     alone would pass on the old wording. */
  check('the search button is called what they asked for',
        T.findArtistsLabel === 'Search For New Artists', T.findArtistsLabel);
  check('and it is no longer a navigation arrow',
        !/\u2192/.test(T.findArtistsLabel), T.findArtistsLabel);
}

console.log('\n── the handlers exist as soon as the file is loaded ──');

{
  /* The whole defect, in one assertion. Nothing has been rendered and
     nothing has been called: loading the module is all a page does before
     an inline `onclick` can fire. */
  const w = build();
  check('window._gmFindArtists is a function at load',
        typeof w._gmFindArtists === 'function', typeof w._gmFindArtists);
  check('window._gmAskArtists is a function at load',
        typeof w._gmAskArtists === 'function', typeof w._gmAskArtists);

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
  /* 2026-11-23: with nobody to chase there is nobody to ask, so what
     this state offers is the way to go and approve somebody -- and ONLY
     that. The owner, on the two buttons that used to be here: *"these
     buttons arent doing what i want. they remove user from this page and
     dont think they can choose artists to notify."* An ask offered here
     would be a click the server refuses. */
  check('the empty state offers the artist search',
        html.includes(T.findArtistsLabel), html.slice(0, 200));
  check('and offers no ask it would have to refuse',
        !html.includes(T.askTheseLabel) && !html.includes(T.publishAndAskLabel),
        html.slice(0, 200));
  check('and no longer sends the venue to the My Artists tab',
        !html.includes(T.manageRosterLabel), html.slice(0, 200));

  /* Every handler the rendered markup NAMES is callable. Read out of the
     markup rather than hardcoded, so renaming a control's target without
     defining it fails here -- which is the bug this file was written
     for: three `window.` assignments sat below an early `return`, so the
     buttons rendered and every one of them was wired to `undefined`. */
  const named = [...new Set(
    [...html.matchAll(/onclick="window\.([A-Za-z_]\w*)\(/g)].map(m => m[1]))];
  check('the empty state names a handler', named.length === 1,
        JSON.stringify(named));
  const dead = named.filter(n => typeof w[n] !== 'function');
  check('and it is defined, so the click is not a no-op',
        dead.length === 0, JSON.stringify(dead));
}

{
  /* A DRAFT with acts left to chase. Every per-act Ask and Offer is
     refused on a draft (an artist cannot answer about a date it cannot
     see), and the panel's own bulk ask is gone too -- so what this
     block pins is that the one control left here is the search, and
     that publishing lives in the button below the modal rather than
     being offered twice. */
  const w = build();
  const act = '{artist_id:410,artist_name:"Not Replied",matches_a_slot:true,'
    + 'can_nudge:true,nudged_at:null,matching_slots:[{slot_id:9701,'
    + 'slot_number:1,start_time:"19:00",end_time:"21:00"}]}';
  /* `_askArtistsRow`, not `_awaitingBlock`: the row lives inside a
     collapsed disclosure, and `_awaitingOpen` cannot be reached from
     here -- `w.eval` is an INDIRECT eval, so the module's `let`
     bindings live in a declarative environment that later evals do not
     share (its function declarations do become global properties, which
     is why calling them works at all). The expanded render is driven
     through the real mount in
     `tests/js/the_two_surfaces_function_the_same.js`; this asserts the
     unit. */
  const html = w.eval(
    "_askArtistsRow({id:" + GIG_ID + ",venue_id:20,is_draft:true,"
    + "availability_awaiting:[" + act + "],availability_roster:[]})");
  const T = w.gfLineupRow.TEXT;
  /* Entities decoded before comparing: a label containing an `&` is
     escaped to `&amp;` by the renderer, so a raw `includes` against the
     TEXT constant fails on a correct render and invites somebody to
     hardcode the escaped form into the test. */
  const txt = (h) => String(h).replace(/&amp;/g, '&')
    .replace(/&rarr;/g, '\u2192').replace(/&mdash;/g, '\u2014');
  /* ONE DOOR PER STATE (2026-11-23). The panel offers NO ask on a
     draft: publishing is the bottom `#publishGigBtn`, which opens the
     same dialog and sends the same asks, so a second button here was
     a strict subset of it. The owner: *"why do we need the button
     towards the top 'Publish & Ask About This Date', it's redundant."*

     Both labels are checked for, because the button's two historical
     spellings are the two ways it could come back. */
  check('a draft offers no ask at all',
        !txt(html).includes(T.publishAndAskLabel)
        && !txt(html).includes(T.askTheseLabel), html.slice(0, 300));
  /* The positive control. Without it this block would pass on an
     `_askArtistsRow` that had stopped rendering anything whatsoever,
     which is the failure the owner reported in the first place: *"on a
     draft those two were the only live controls in the panel."* */
  check('but still offers the search', txt(html).includes(T.findArtistsLabel),
        html.slice(0, 300));
  check('and the dialog keeps the publish-and-ask wording',
        /Publish/.test(T.publishAndAskLabel), T.publishAndAskLabel);
  const named = [...new Set(
    [...html.matchAll(/onclick="window\.([A-Za-z_]\w*)\(/g)].map(m => m[1]))];
  const dead = named.filter(n => typeof w[n] !== 'function');
  check('every control it names is defined', dead.length === 0,
        JSON.stringify(dead));
}

{
  /* The ask, on a PUBLISHED date -- which is the only state it exists
     in now. Asserted through the row renderer, because the row lives
     inside a collapsed disclosure whose flag cannot be reached from an
     indirect eval. */
  const w = build();
  const act = '{artist_id:410,artist_name:"Not Replied",matches_a_slot:true,'
    + 'can_nudge:true,nudged_at:null,matching_slots:[{slot_id:9701,'
    + 'slot_number:1,start_time:"19:00",end_time:"21:00"}]}';
  const html = w.eval(
    "_askArtistsRow({id:" + GIG_ID + ",venue_id:20,is_draft:false,"
    + "availability_awaiting:[" + act + "],availability_roster:[]})");
  const T = w.gfLineupRow.TEXT;
  check('a published date offers the ask', html.includes(T.askTheseLabel),
        html.slice(0, 240));
  /* Its TOOLTIP too, which a mutation run found unpinned: the button
     could carry `publishAndAskTitle` -- *"This date is not published
     yet..."* -- on a date that is published, and nothing noticed. The
     hover text is the longest explanation either button gives, so a
     wrong one is worse than none. */
  check('under the ask-only tooltip', html.includes(_esc_amp(T.askTheseTitle)),
        html.slice(0, 400));
  check('and not the one that says it is unpublished',
        !html.includes(_esc_amp(T.publishAndAskTitle)), html.slice(0, 400));
  const named = [...new Set(
    [...html.matchAll(/onclick="window\.([A-Za-z_]\w*)\(/g)].map(m => m[1]))];
  check('and the ask handler is one of the two it names',
        named.includes('_gmAskArtists') && named.includes('_gmFindArtists'),
        JSON.stringify(named));
  const dead = named.filter(n => typeof w[n] !== 'function');
  check('both are defined', dead.length === 0, JSON.stringify(dead));
  /* Both are real buttons now, which is half of what the owner asked
     for: *"make it a real button, is it blacked out for a reason?"* */
  check('both are rendered as buttons',
        (html.match(/<button/g) || []).length === 2,
        String((html.match(/<button/g) || []).length));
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
  /* `_gmManageRoster` is GONE (2026-11-23), and this pins the removal.
     It closed the modal and switched to the My Artists tab, which is
     navigation dressed as an action: it did nothing about the night the
     venue was looking at. The one thing it was for -- approving somebody
     when there is nobody to ask -- is what the link above does, from the
     panel that knows there is nobody to ask. */
  const w = build();
  check('the My Artists jump is gone, not just unused',
        typeof w._gmManageRoster !== 'function');
  check('and nothing in the panel still names it',
        !w.eval("_awaitingBlock({id:" + GIG_ID + ",venue_id:20,"
                + "is_draft:false,availability_awaiting:[],"
                + "availability_roster:[]})").includes('_gmManageRoster'));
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
