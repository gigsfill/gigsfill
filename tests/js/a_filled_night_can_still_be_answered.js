/**
 * The bulk list asks about a filled night too, and says why.
 *
 * 2026-12-02, the owner, in the "Mark Available Dates" list: *"the booked
 * gig on the right says 'Filled', we should still see the 'I'm Available'
 * button here also. So, put this after the 'Filled' icon, so user can see
 * this gig is filled, but can still mark it as Available for them
 * too...while we're here, add hover text for 'I'm Available' and
 * different text for 'I'm Available' after the 'Filled' icon that says
 * 'This Gig is currently filled, but if you can play too, mark it so the
 * Venue knows if there is a cancellation or change.'"*
 *
 * Same request as the gig modal's, one surface along: at a hand-booking
 * venue a booked night still takes availability -- `join_waitlist`'s own
 * `venue_books` branch says *"availability is the point here, so the
 * booked/open distinction does not apply"* -- and the list was showing a
 * dead chip where the one useful control belongs.
 *
 * ONE PAIR OF SENTENCES, read from `gig-modal.js`. Both surfaces offer
 * the same gesture, and the modal's footer button already had to grow a
 * full-night tooltip the same day; a second copy here is how two screens
 * come to describe one button differently, which is most of what
 * CLAUDE.md is a list of. So the text lives with the function that owns
 * the gesture (`_availabilityBtn`, `_gmMarkAvailable`) and this file
 * holds none of it.
 *
 * NOT EVERY non-open state gets the button. `started` means the night is
 * underway or over, and `pending-venue-approval` / `waitlisted-mine` are
 * this act's own pending states -- answering "I'm available" to any of
 * them is either nonsense or a second answer to a question already
 * answered. The arm that gets it is the one the owner is looking at:
 * somebody else holds the night.
 *
 * Run: node tests/js/a_filled_night_can_still_be_answered.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');
const BULK = read('app/static/js/artist-availability-bulk.js');
const MODAL = read('app/static/js/gig-modal.js');
const PAGE = read('app/artist-book-gigs.html');

/* Comments blanked, newlines kept. Both files explain these controls in
   prose directly above them, and several of those explanations quote the
   other surface's labels and sentences by name -- so an unstripped search
   finds the explanation and calls it the code. */
const code = (s) => s.replace(/\/\*[\s\S]*?\*\//g,
                              (m) => m.replace(/[^\n]/g, ' '))
                     .replace(/(^|[^:])\/\/[^\n]*/g, '$1');

const EXPECTED_CHECKS = 75;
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
  console.log(failed ? '\n' + failed + ' FAILED of ' + checks
                     : '\nALL PASS (' + checks + ')');
  process.exitCode = failed ? 1 : 0;
});

/* The real list, rendered through its real opener. `_abgAllGigs` and
   `_abgGigClass` are the calendar's own, which is the point of this
   module -- it re-derives no eligibility of its own -- so the harness
   supplies a class per gig id rather than a second copy of the rules. */
function build(classes) {
  const dom = new JSDOM(
    '<!doctype html><html><body></body></html>',
    { url: 'http://localhost/app/artist-book-gigs.html?artist_id=38',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  w.formatTime = (t) => t;
  w.jsAttr = (v) => JSON.stringify(String(v == null ? '' : v));
  w.eval(MODAL);
  w.eval(BULK);
  /* `slots` is part of the shape, not decoration: `list_gigs` attaches it
     to every row and `_bookedName` reads it to name the act on a filled
     night. A fixture without it made that function answer '' and the
     badge read a bare "Filled" -- the test agreeing with a payload the
     endpoint never sends, which is the mistake that let a broken
     `_nightTakenByOthers` ship earlier the same day. A taken slot is
     staged for every class that means somebody holds the night. */
  const TAKEN_BY_OTHERS = ['booked', 'booked-other', 'pending-contract'];
  w._abgAllGigs = Object.keys(classes).map((id, i) => {
    const cls = classes[id];
    const g = {
      id: parseInt(id, 10), venue_id: 400, venue_name: 'The Aztec',
      venue_books: 1, date: '2099-12-0' + (i + 1), start_time: '21:00',
      end_time: '23:00', pay: 400, status: 'open', slots: [],
    };
    if (TAKEN_BY_OTHERS.indexOf(cls) >= 0) {
      g.status = 'booked';
      g.slots = [{ slot_id: 1, slot_number: 1, status: 'booked',
                   artist_id: 77, artist_name: 'Test Artist New' }];
    } else if (cls === 'booked-mine' || cls === 'pending-contract-mine') {
      g.status = 'booked';
      g.slots = [{ slot_id: 1, slot_number: 1, status: 'booked',
                   artist_id: 38, artist_name: 'Fifty Proof' }];
    } else {
      g.slots = [{ slot_id: 1, slot_number: 1, status: 'open',
                   artist_id: null, artist_name: null }];
    }
    return g;
  });
  w._myAvailabilityGigIds = new Set();
  w._abgGigClass = (g) => classes[String(g.id)] || 'open';
  w._abgGigHoverTitle = () => 'why';
  w._abgAvailBulkOpen(400, 'The Aztec');
  return w.document.getElementById('artistAvailBulkOverlay').innerHTML;
}

/* The rows, in render order (the list sorts by date, and the harness
   dates each gig in id order). Split on the row container rather than
   searched by date, because the row prints `fmtDate`'s output and not
   the YMD it was built from -- an anchor on '2099-12-01' finds nothing
   and the helper then throws instead of reporting a failure. */
const ROW_OPEN = '<div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap;';
function rows(html) {
  const parts = html.split(ROW_OPEN).slice(1);
  if (!parts.length) throw new Error('no rows rendered at all');
  return parts.map((s) => ROW_OPEN + s);
}

// ── 1. the row the owner is looking at ─────────────────────────────────
{
  const h = build({ 1: 'booked-other' });
  ok('the state is still visible, and now names who has it',
     /Booked — Test Artist New/.test(h));
  ok('and the answer is offered as well', /I’m Available/.test(h));
  ok('through the same mark handler the open rows use',
     /_abgAvailBulkMark\(1\)/.test(h));
  /* AFTER the chip, as asked -- the chip says what the night IS and the
     button is what you may do about it. */
  const row = rows(h)[0];
  ok('the chip comes first in document order',
     row.indexOf('Filled') < row.indexOf('I’m Available'),
     row.indexOf('Filled') + ' vs ' + row.indexOf('I’m Available'));
}

// ── 2. the two hover texts ─────────────────────────────────────────────
{
  const h = build({ 1: 'booked-other', 2: 'open' });
  const [filled, open] = rows(h);
  ok('the filled row explains what answering is FOR',
     /cancellation or change/.test(filled), filled.slice(0, 80));
  ok('and says the night is currently filled',
     /currently filled/.test(filled));
  ok('the open row has a hover text too, which it had none of before',
     /title="[^"]+"/.test(open.replace(/title="Take back[^"]*"/, '')));
  ok('and it is NOT the filled one',
     !/currently filled/.test(open));
  ok('the open one says nothing is booked by answering',
     /nothing is booked/i.test(open), open.slice(0, 200));
}

// ── 3. the states that must NOT grow the button ────────────────────────
{
  const h = build({ 1: 'started' });
  ok('a night already underway or over is not answerable',
     !/I’m Available/.test(h));
  ok('and still reads as Filled rather than vanishing', /Filled/.test(h));
}
{
  const h = build({ 1: 'pending-venue-approval' });
  ok('this act’s own pending request is not re-answered',
     !/I’m Available/.test(h));
}
{
  /* ONLY THE ANSWER NOT GIVEN. The shape changed twice in one day: the
     owner first sketched two buttons with the chosen one glowing, then,
     counting the gig modal's footer -- *"If artist clicks 'I'm
     Available', just show the 'Can't Play' button, no need for
     'Un-Available'. If they click 'Can't Play', only show the 'I'm
     Available' button... Un-Available and 'Can't Play' are the same
     thing."*

     So the button on screen is the answer you have NOT given, and the
     state you are IN is said in words by the row's note and tint, which
     is what a colour-blind reader needs anyway. */
  const h = build({ 1: 'available-mine' });
  ok('an answered night offers only the other answer',
     /Can’t Play/.test(h) && !/I’m Available/.test(h));
  /* RELABELLED and re-shaped 2026-12-02: *"change '✓ You said you can
     play' to '✓ You Said You Are Available'. And put this response and
     'You Said You Can't Play' and 'Booked-Test Artist New' and any other
     response you have for this page, put these in a button looking
     button, colored, so the user can easily see what the status is of
     each."* The words are what carry it -- the owner is colour-blind, so
     the badge's colour is the second cue and the sentence the first. */
  ok('and says in WORDS which answer it gave',
     /✓ You Said You Are Available/.test(h));
  /* A HOLLOW pill, not a filled one and not bare text. 2026-12-03, the
     owner: *"the notification on the left 'You Said You Can't Play' looks
     exactly like the 'Can't Play', so user will think they are all
     buttons to push. not good."* So the badge must be a pill AND must not
     look like the button beside it -- see section 3f, which pins the
     distinction itself. */
  ok('as a pill, not bare coloured text',
     /border-radius:4px[^"]*"[^>]*>✓ You Said You Are Available/.test(h));
  ok('with no chosen-state button to press back to silence',
     !/✓ I’m Available/.test(h));
}
{
  const h = build({ 1: 'booked-mine' });
  ok('a night this act is booked on says so',
     /You’re Booked/.test(h));
  ok('and is not asked about', !/I’m Available/.test(h));
}
{
  const h = build({ 1: 'blocked' });
  ok('a night not open to this act is unchanged',
     /Not Open To You/.test(h) && !/I’m Available/.test(h));
}

// ── 3b. THE THREE-STATE CONTROL ────────────────────────────────────────
{
  /* 2026-12-02: *"maybe we have 'I'm Available' and 'Un-Available'
     buttons, both are unclicked by default. When clicked, they glow
     bright so artist can easily see that's what they've chosen."*

     The middle state is the feature. Before `gig_artist_declines` reached
     a screen, "has not answered" and "answered no" were the same thing to
     every venue-facing surface -- which is why a venue kept asking acts
     that had already said no. */
  const h = build({ 1: 'open' });
  ok('an unanswered open night offers BOTH halves',
     /I’m Available/.test(h) && /Can’t Play/.test(h));
  ok('and neither is marked chosen, so there is no default answer',
     !/✓ I’m Available/.test(h) && !/✓ Can’t Play/.test(h));
  ok('the decline half points at the toggle door with 1',
     /_abgAvailBulkNo\(1,1\)/.test(h));
  /* "Can't Play", NOT "Un-Available": that phrase is taken by the gig
     modal's withdraw button, by the owner's own 2026-11-21 decision,
     which `tests/test_gig_modal_buttons.py` pins. Withdrawing a yes
     returns to silence; saying you cannot play is an answer. */
  ok('the bulk list does not reuse the withdraw button’s words',
     !/Un-Available/.test(h), 'two controls now share one name');
}
{
  const dom2 = new JSDOM('<!doctype html><html><body></body></html>',
    { url: 'http://localhost/app/artist-book-gigs.html?artist_id=38',
      runScripts: 'outside-only' });
  const w2 = dom2.window;
  w2.formatTime = (t) => t;
  w2.jsAttr = (v) => JSON.stringify(String(v == null ? '' : v));
  w2.eval(MODAL);
  w2.eval(BULK);
  w2._abgAllGigs = [{ id: 1, venue_id: 400, venue_name: 'The Aztec',
                      venue_books: 1, date: '2099-12-01', start_time: '21:00',
                      end_time: '23:00', pay: 400, status: 'open' }];
  w2._myAvailabilityGigIds = new Set();
  /* THE SET THE WHOLE STATE HANGS ON. Supplied here rather than derived,
     because it is loaded by a separate fetch on the real page -- and a
     test that never populates it would pass against a control that can
     only ever render unlit. */
  w2._myUnavailableGigIds = new Set([1]);
  w2._abgGigClass = () => 'open';
  w2._abgGigHoverTitle = () => '';
  w2._abgAvailBulkOpen(400, 'The Aztec');
  const h = w2.document.getElementById('artistAvailBulkOverlay').innerHTML;
  ok('a declined night offers only the other answer',
     /I’m Available/.test(h) && !/Can’t Play/.test(h));
  ok('and the way to change it declares availability',
     /_abgAvailBulkMark\(1\)/.test(h));
  ok('the row says which answer it gave, in words',
     /You Said You Can't Play/.test(h));
  /* "Still to answer" has to mean it: the tally counted every open night,
     including the ones already declined -- the same conflation of silence
     and a no, printed as a number. */
  ok('and the tally does not count it as still to answer',
     /0 still to answer/.test(h), h.match(/still to answer/) && 'present');
}

// ── 3c. the gig modal's footer carries it too ──────────────────────────
{
  /* Otherwise an act that opens a single night cannot say no, which
     defeats the tracking the feature exists for. */
  const m = code(MODAL);
  ok('the footer renders a Can’t Play button',
     /id="gmCantPlayBtn"/.test(m));
  ok('whose title comes from the shared speller',
     /gfCantPlayTitle\(/.test(m));
  /* NOT gated on another file. It was, for an afternoon -- and on a night
     the act had already answered, the decline is the footer's ONLY
     availability control, so a stale or missing calendar script left a
     dead end. The write lives in this module now. */
  ok('the write door lives in the module that renders the button',
     /window\.gfSetUnavailable = async function/.test(m));
  ok('so the button is not gated on the calendar script',
     !/typeof window\._abgSetUnavailable === 'function'/.test(m));
  ok('the retired withdraw button is gone from the footer',
     !/id="gmUnavailBtn"/.test(m), 'three availability controls again');
  ok('and an answered night still gets the other answer',
     /return _cantPlay;/.test(m));
  ok('neither surface spells the decline sentence itself',
     !/cannot play this date\. Press again/.test(code(BULK)));
}

// ── 3d. every status is a badge, and the duplicate chip is gone ───────
{
  /* 2026-12-02: *"you have Booked button above 'I'm Available' button.
     let's lose that, since you put Booked - Test artist New after
     Price."* The filled row carried the state TWICE -- a dead "Booked"
     chip in the action slot, directly above the live button, and the
     named sentence in the sub-line. */
  const h = build({ 1: 'booked-other' });
  /* ONCE, anywhere in the row. Counting is what catches it: the chip and
     the badge both say "Booked", so an absence test on one of them passes
     while the other duplicates it -- and the first version of this check
     was satisfied by a mutant whose chip was simply overwritten a few
     lines later, which is an equivalent mutant rather than a pass. */
  ok('the word Booked appears once in the row, not twice',
     (h.match(/>\s*Booked(?:\s|<|—)/g) || []).length === 1,
     JSON.stringify(h.match(/>\s*Booked[^<]*/g)));
  ok('the state is still named, once, with the act',
     (h.match(/Booked — Test Artist New/g) || []).length === 1,
     'named zero times, or twice');
  ok('and the live button is still there',
     /_abgAvailBulkMark\(1\)/.test(h));
}
{
  /* *"put these in a button looking button, colored, so the user can
     easily see what the status is of each."* Asserted as a PROPERTY of
     every status this page can show, rather than one example: each is a
     pill with the same geometry the real buttons use, and each spells its
     state in words -- the owner is colour-blind, so the colour is the
     second cue and never the only one. */
  /* 4px is the badge radius, copied from `my-venues-redesign.js`'s
     `statusBadge`; the buttons are 6px. The difference is deliberate and
     is what section 3f asserts. */
  const BADGE_RE = /<span style="[^"]*border-radius:4px[^"]*">([^<]+)<\/span>/g;
  const cases = [
    ['booked-other', 'Booked — Test Artist New'],
    ['available-mine', '✓ You Said You Are Available'],
    ['booked-mine', 'You’re Booked'],
    ['blocked', 'Not Open To You'],
    ['started', 'Filled'],
  ];
  for (const [cls, text] of cases) {
    const h = build({ 1: cls });
    const found = [];
    let m;
    BADGE_RE.lastIndex = 0;
    while ((m = BADGE_RE.exec(h)) !== null) found.push(m[1].trim());
    ok('a ' + cls + ' row shows its status as a badge',
       found.indexOf(text) >= 0, JSON.stringify(found));
  }
  /* And the one state that must NOT get a badge: nothing said. A label
     reading "no answer yet" on every untouched night in a year of them
     is noise, and the blank slate IS the state. */
  const open = build({ 1: 'open' });
  const openBadges = [];
  let m2;
  BADGE_RE.lastIndex = 0;
  while ((m2 = BADGE_RE.exec(open)) !== null) openBadges.push(m2[1].trim());
  ok('an unanswered night carries no status badge',
     !openBadges.some(t => /You Said|Booked|Filled|Not Open/.test(t)),
     JSON.stringify(openBadges));
}

// ── 3e. a filled night the act has also answered carries BOTH ────────
{
  /* Both facts are true at once at a hand-booking venue: somebody else
     holds the night, and this act has said it could play it (which is
     what the venue reads when that booking falls through). A row showing
     only one of the two loses whichever it drops -- and the answer is
     the half the act itself pressed.

     THE GAP A MUTATION FOUND: nothing combined the two states, so
     deleting the second badge passed every check. */
  const dom3 = new JSDOM('<!doctype html><html><body></body></html>',
    { url: 'http://localhost/app/artist-book-gigs.html?artist_id=38',
      runScripts: 'outside-only' });
  const w3 = dom3.window;
  w3.formatTime = (t) => t;
  w3.jsAttr = (v) => JSON.stringify(String(v == null ? '' : v));
  w3.eval(MODAL);
  w3.eval(BULK);
  const filled = {
    id: 1, venue_id: 400, venue_name: 'The Aztec', venue_books: 1,
    date: '2099-12-01', start_time: '21:00', end_time: '23:00', pay: 400,
    status: 'booked',
    slots: [{ slot_id: 1, slot_number: 1, status: 'booked', artist_id: 77,
              artist_name: 'Test Artist New' }],
  };
  w3._abgAllGigs = [filled];
  w3._abgGigClass = () => 'booked-other';
  w3._abgGigHoverTitle = () => '';

  w3._myAvailabilityGigIds = new Set([1]);
  w3._myUnavailableGigIds = new Set();
  w3._abgAvailBulkOpen(400, 'The Aztec');
  const yes = w3.document.getElementById('artistAvailBulkOverlay').innerHTML;
  ok('a filled night names who has it',
     /Booked — Test Artist New/.test(yes));
  ok('AND carries the answer this act gave',
     /✓ You Said You Are Available/.test(yes));

  w3._myAvailabilityGigIds = new Set();
  w3._myUnavailableGigIds = new Set([1]);
  w3._abgAvailBulkOpen(400, 'The Aztec');
  const no = w3.document.getElementById('artistAvailBulkOverlay').innerHTML;
  ok('and the other answer, when that is the one given',
     /Booked — Test Artist New/.test(no)
     && /You Said You Can't Play/.test(no));
  ok('never both answers at once',
     !(/You Said You Are Available/.test(no)));
}

// ── 3f. the two answers are loud, and the same loud on both surfaces ──
{
  /* 2026-12-03, the owner: *"Make the button 'You Said You Are Available'
     and the actual button 'I'm Available' bright green like other pages,
     so it's obvious. then, Make 'You Said You Can't Play' and 'Can't
     Play', more red."*

     The numbers are COPIED, not picked: #10b981 is `.gig.open`'s green on
     all three calendars and the "CONNECTED" pill on the artist page, and
     #ef4444 is `.gig.booked`'s red. Asserted against the stylesheet that
     ships with the page, so "like other pages" stays a fact about one
     pair of values rather than a resemblance. */
  const GREEN = '#10b981';
  const RED = '#ef4444';

  const bulk = code(BULK);
  ok('the bulk list uses the site green',
     new RegExp("GREEN = '" + GREEN + "'").test(bulk), 'green drifted');
  ok('and the site red',
     new RegExp("RED = '" + RED + "'").test(bulk), 'red drifted');

  /* THE TEXT COLOUR GOES WITH THE FILL (2026-12-03, the owner: *"i like
     the green bubbles, but we need the text to be black, same as on the
     calendar."*). Not an inconsistency between the two: it is the
     calendar's own pair. `.calendar .gig.open` sets `color: #000000` on
     this same green; `.calendar .gig.booked` sets none at all, leaving
     the light default, because black on a dark red is unreadable --
     `test_booked_is_red_on_both_calendars.py` records that already. */
  const calOpen = (function () {
    /* Its own stripped copy: `page` is declared further down this block,
       and a `const` is not hoisted -- reaching it from here throws
       `Cannot access 'page' before initialization`, which killed the
       suite mid-run rather than failing a check. The count guard above is
       what made that visible instead of silent. */
    const html = PAGE.replace(/\/\*[\s\S]*?\*\//g,
                              (m) => m.replace(/[^\n]/g, ' '));
    const i = html.indexOf('.calendar .gig.open {');
    return i < 0 ? '' : html.slice(i, html.indexOf('}', i));
  })();
  ok('the calendar\u2019s green bubble still uses black text',
     /color:\s*#000000/.test(calOpen), calOpen.trim().slice(0, 120));
  /* THE BADGES ARE HOLLOW, and that is what this block is about now
     (2026-12-03). They were given the buttons' own fill the day
     before, which made the status indistinguishable from the control
     beside it -- the owner: *"the notification on the left 'You Said
     You Can't Play' looks exactly like the 'Can't Play', so user will
     think they are all buttons to push. not good."* FILLED means
     pressable; HOLLOW means "this is true".

     The tints are `my-venues-redesign.js`'s `statusBadge` pair, named
     by the owner as the model -- so the badge green is `#22c55e` and
     NOT the buttons' `#10b981`, a second reason the two cannot be
     mistaken for each other. RENDERED, never read off the source:
     those lines build their colours from constants, so a source search
     for a hex finds only the constant's name, which is how the first
     version of this check failed against correct code. */
  const yesInk = build({ 1: 'available-mine' })
    .match(/<span style="([^"]*)">\u2713 You Said You Are Available<\/span>/);
  ok('the green badge is HOLLOW, not a solid fill',
     !!yesInk && /background:rgba\(34,197,94,0\.2\)/.test(yesInk[1])
     && yesInk[1].indexOf('background:' + GREEN) < 0,
     yesInk && yesInk[1]);
  ok('and matches the My Venues Preferred bubble',
     !!yesInk && /border:1px solid rgba\(34,197,94,0\.5\)/.test(yesInk[1])
     && /color:#22c55e/.test(yesInk[1]), yesInk && yesInk[1]);
  const MV = fs.readFileSync(
    path.join(ROOT, 'app/static/js/my-venues-redesign.js'), 'utf8');
  ok('which is still what that page draws, so the pair is one look',
     /rgba\(34, 197, 94, 0\.2\)[\s\S]{0,160}?>Preferred</.test(MV),
     'the My Venues bubble moved; resync');
  const noInk = (function () {
    const dom = new JSDOM('<!doctype html><html><body></body></html>',
      { url: 'http://localhost/app/artist-book-gigs.html?artist_id=38',
        runScripts: 'outside-only' });
    const w = dom.window;
    w.formatTime = (t) => t;
    w.jsAttr = (v) => JSON.stringify(String(v == null ? '' : v));
    w.eval(MODAL);
    w.eval(BULK);
    w._abgAllGigs = [{ id: 1, venue_id: 400, venue_name: 'The Aztec',
                       venue_books: 1, date: '2099-12-01',
                       start_time: '21:00', end_time: '23:00', pay: 400,
                       status: 'open',
                       slots: [{ slot_id: 1, slot_number: 1,
                                 status: 'open', artist_id: null }] }];
    w._myAvailabilityGigIds = new Set();
    w._myUnavailableGigIds = new Set([1]);
    w._abgGigClass = () => 'open';
    w._abgGigHoverTitle = () => '';
    w._abgAvailBulkOpen(400, 'The Aztec');
    return w.document.getElementById('artistAvailBulkOverlay').innerHTML
      .match(/<span style="([^"]*)">\u2713 You Said You Can't Play<\/span>/);
  })();
  ok('the red badge is hollow too, like that page\u2019s Denied bubble',
     !!noInk && /background:rgba\(239,68,68,0\.2\)/.test(noInk[1])
     && /color:#ef4444/.test(noInk[1]), noInk && noInk[1]);

  /* The CALENDAR is where those two values already live. A page that
     changed its open-gig green without changing this would leave the
     owner's "like other pages" false. */
  const page = PAGE.replace(/\/\*[\s\S]*?\*\//g,
                            (m) => m.replace(/[^\n]/g, ' '));
  ok('the calendar\u2019s open bubble is still that green',
     page.indexOf(GREEN) >= 0, 'the page green moved; resync');

  /* Rendered, not just declared: the badge and the button the act presses
     have to be the same colour, or pressing one and seeing the other is
     two shades that nearly match. */
  const yes = build({ 1: 'available-mine' });
  const yesBadge = (yes.match(/<span style="[^"]*">\u2713 You Said You Are Available<\/span>/) || [])[0] || '';
  /* THE RULE, generalised: no badge may share a button's fill. This is
     the one check that would have caught what the owner reported, and
     it holds whatever the two palettes become. */
  const unanswered = build({ 1: 'open' });
  const solidFills = (unanswered.match(/background:#[0-9a-f]{6}/gi) || []);
  ok('the buttons carry solid fills',
     solidFills.length >= 2, JSON.stringify(solidFills));
  const allBadges = (unanswered + build({ 1: 'available-mine' })
                     + build({ 1: 'booked-other' }))
    .match(/<span style="[^"]*border-radius:4px[^"]*"/gi) || [];
  ok('and not one badge does',
     allBadges.length > 0
     && !allBadges.some(s => /background:#[0-9a-f]{6}/i.test(s)),
     JSON.stringify(allBadges.filter(
       s => /background:#[0-9a-f]{6}/i.test(s))));
  const no = build({ 1: 'open' });
  ok('the unanswered row\u2019s I\u2019m Available button is that green too',
     new RegExp('background:' + GREEN + '[^"]*"[^>]*>I\u2019m Available').test(no)
     || /background:#10b981/.test(no), 'the button and its badge disagree');
  ok('and its Can\u2019t Play button is the red',
     /background:#ef4444/.test(no));
  /* A fact about the NIGHT stays tinted, so the act's own decision is the
     loudest thing in its row. Two solid reds would make a venue's booking
     shout as loudly as the act's answer. */
  const filled = build({ 1: 'booked-other' });
  const bookedBadge = (filled.match(/<span style="[^"]*">Booked \u2014 Test Artist New<\/span>/) || [])[0] || '';
  ok('but a Booked badge stays tinted, not solid',
     !!bookedBadge && bookedBadge.indexOf('background:' + RED) < 0
     && /rgba\(239,68,68/.test(bookedBadge), bookedBadge.slice(0, 120));

  /* THE SECOND SURFACE. The gig modal's footer offers the same two
     answers and was on the purple primary and the grey ghost -- real
     classes rather than inline, because the footer's own test forbids a
     button that sizes or paints itself. */
  const css = fs.readFileSync(
    path.join(ROOT, 'app/static/css/gig-modal.css'), 'utf8');
  for (const [cls, hex, ink] of [['_gig-btn-green', GREEN, '#000000'],
                                 ['_gig-btn-red', RED, '#ffffff']]) {
    const i = css.indexOf('.' + cls + ' {');
    ok('gig-modal.css defines .' + cls, i >= 0);
    const rule = i >= 0 ? css.slice(i, css.indexOf('}', i)) : '';
    ok('.' + cls + ' is ' + hex, rule.indexOf(hex) >= 0);
    /* Comments stripped: this rule explains its own text colour by
       quoting the calendar's, so an unstripped search finds the sentence
       and calls it the declaration. */
    const decls = rule.replace(/\/\*[\s\S]*?\*\//g, ' ');
    ok('.' + cls + ' writes its text ' + ink,
       new RegExp('color:\\s*' + ink).test(decls), decls.trim().slice(0, 140));
  }
  const m = code(MODAL);
  ok('the footer\u2019s offer button takes the green class',
     /_gig-btn-green"[\s\S]{0,200}?_gmMarkAvailable/.test(m));
  ok('and its decline takes the red one',
     /_gig-btn-red"[\s\S]{0,200}?gmCantPlayDateBtn/.test(m));
  /* NOT `_gig-btn-danger`, which is the tinted red of a destructive
     action (Cancel My Slot). Answering "I can't play" is not destructive,
     and borrowing that look would equate the two. */
  ok('the decline is not dressed as a destructive action',
     !/_gig-btn-danger"[\s\S]{0,120}?gmCantPlayDateBtn/.test(m));
  /* A CSS change is not live until every page's ?v= moves. */
  for (const mm of PAGE.matchAll(/gig-modal\.css\?v=(\d+)/g)) {
    ok('the stylesheet\u2019s cache-buster moved', parseInt(mm[1], 10) >= 4,
       mm[0]);
  }
}

// ── 4. one pair of sentences, not two ──────────────────────────────────
{
  const bulk = code(BULK);
  ok('the bulk list spells neither sentence itself',
     !/currently filled/.test(bulk) && !/nothing is booked/i.test(bulk));
  ok('it asks gig-modal.js, which owns the gesture',
     /gfAvailabilityTitle/.test(bulk));
  ok('and gig-modal.js exports it',
     /window\.gfAvailabilityTitle\s*=/.test(code(MODAL)));
  /* The modal's own footer button must read from the same place, or the
     two tooltips drift the moment one is edited. */
  ok('the modal’s footer button reads it too',
     /gfAvailabilityTitle\(/.test(code(MODAL).slice(
       code(MODAL).indexOf('function _availabilityBtn'))));
}

// ── 5. the cache-buster, without which a typeof-guarded fix is inert ──
{
  const m = /artist-availability-bulk\.js\?v=(\d+)/.exec(PAGE);
  ok('the bulk module’s ?v= moved past the version that lacked this',
     !!m && parseInt(m[1], 10) >= 3, m && m[0]);
}
