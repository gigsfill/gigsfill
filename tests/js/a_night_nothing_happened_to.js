/**
 * "Open Gigs": the published night with nobody on it and nothing sent.
 *
 * 2026-12-04, the owner: *"add another button at the top of calendar, to
 * the right of Unpublished Gigs, name it 'Open Gigs', have it look the
 * same as the others and when clicked, it should display all gigs on the
 * calendar that are open but no artist picked yet. Easy way for the User
 * to see if any of the gigs have fallen through the cracks and they need
 * to assign artists to."* And, of Venue Demo: *"this venue type doesn't
 * have a need for Ready to Finalize, etc ... so they should have
 * 'Draft/Unpublished Gigs' and 'Open Gigs'."*
 *
 * WHAT IS WORTH PINNING HERE, in order of how quietly it would break:
 *
 *   1. THE PARTITION. A night with a pick belongs to Ready To Finalize
 *      and a night with an offer out to Pending Offers. A slot with
 *      either is still `status = 'open'` -- accepting is what books it,
 *      and a pick never changes the status at all -- so the naive
 *      reading of "open" counts both, and the same night then appears
 *      under two buttons. That is the 2026-11-24 `source='hold'`
 *      blindness, and it has been paid for on six surfaces.
 *   2. THE LEGACY ARM. A single-slot gig may have NO `gig_slots` rows
 *      and keeps its act on `gigs.artist_id`. Without that arm the
 *      oldest gigs on a calendar -- the likeliest to have been
 *      forgotten -- are the ones this panel never mentions.
 *   3. THE CLOCK. `gigs.date` is venue-local naive text and
 *      `toISOString().slice(0,10)` is UTC, which from about 4pm Pacific
 *      answers TOMORROW -- so tonight's unassigned gig would drop off
 *      this list during the hours the venue is most likely to be looking
 *      at it. Driven through a stubbed `gfToday` so it fails at every
 *      hour rather than only after 4pm (CLAUDE.md's rule for this).
 *   4. THE MODE FILTER, which has no visible symptom at a hand-booking
 *      venue at all: every assertion about the four buttons passes there
 *      whether or not the filter works.
 *
 * jsdom has no layout engine, so nothing here measures appearance.
 *
 * Run: node tests/js/a_night_nothing_happened_to.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const OG_SRC = path.join(ROOT, 'app/static/js/venue-open-gigs-panel.js');
const AS_SRC = path.join(ROOT, 'app/static/js/venue-alert-strip.js');
const ROW_SRC = path.join(ROOT, 'app/static/js/gf-lineup-row.js');
const PAGE = path.join(ROOT, 'app/venue-create-gigs.html');
const CG_SRC = path.join(ROOT, 'app/static/js/venue.create-gigs.js');
const INIT_SRC = path.join(ROOT, 'app/static/js/venue-create-gigs-init.js');

const EXPECTED_CHECKS = 86;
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
  if (checks !== EXPECTED_CHECKS) {
    console.log('\nFAIL  ran ' + checks + ' checks, not ' + EXPECTED_CHECKS);
    process.exitCode = 1;
    return;
  }
  console.log(failed ? `\n${failed} FAILED of ${checks}`
                     : `\nALL PASS (${checks})`);
  process.exitCode = failed ? 1 : 0;
});

const PAGE_HTML = fs.readFileSync(PAGE, 'utf8');
const OG = fs.readFileSync(OG_SRC, 'utf8');
const CG = fs.readFileSync(CG_SRC, 'utf8');
const INIT = fs.readFileSync(INIT_SRC, 'utf8');

/* Every window made here, so they can be CLOSED at the end.
   `venue-alert-strip.js` installs `setInterval(render, 4000)` on
   DOMContentLoaded, and a live jsdom timer keeps node running for ever
   -- the suite printed nothing and hung until it was killed. Closing the
   window stops its timers; the explicit exit at the foot of the file is
   the belt, because a future module could add a handle this does not
   reach. */
const WINS = [];

function win() {
  const dom = new JSDOM(
    '<!doctype html><html><body>'
    + '<div id="venueAlertStrip" class="vas-strip" hidden></div>'
    + '<div id="venueUnpublishedPanel"></div>'
    + '<div id="venueOpenGigsPanel"></div>'
    + '<div id="venuePickedBanner"></div>'
    + '<div id="venueHoldOffersBanner"></div>'
    + '</body></html>',
    { url: 'https://g.test/app/venue-create-gigs.html?venue_id=21',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  /* `new Function`, not `w.eval`: eval inside jsdom gives the script no
     `window` binding, so a module that assigns to `window.x` throws
     ReferenceError (the repo's convention). */
  /* `gf-lineup-row.js` FIRST, as the page loads it (line 5230, before
     every panel script). It owns `timeSpan`, the one speller for a
     night's hours, so a window without it exercises each panel's
     degraded fallback rather than what the venue sees. */
  new Function('window', 'document', fs.readFileSync(ROW_SRC, 'utf8'))(
    w, w.document);
  new Function('window', 'document', OG)(w, w.document);
  WINS.push(w);
  return w;
}

/* A gig row shaped like `list_venue_gigs`' -- which is the array
   `venue.create-gigs.js` hands the renderer. A fixture richer than the
   feed tests a different program (CLAUDE.md), so nothing here invents a
   field the feed does not send. */
function gig(over) {
  return Object.assign({
    id: 900, venue_id: 21, date: '2026-12-20',
    start_time: '19:00', end_time: '23:00', status: 'open',
    is_draft: 0, is_multi_slot: 1, title: '',
    artist_id: null, offers_out_count: 0,
    booked_slots_count: 0, total_slots_count: 2,
    venue_books: 1,
    /* 2026-12-05: the feed answers both of these now, so the fixture
       has to. A fixture POORER than the feed is the same mistake as a
       richer one -- it tests a program the venue never runs. */
    available_count: 0, said_no_count: 0,
    slots: [bare(1), bare(2)],
  }, over || {});
}
function bare(n, over) {
  return Object.assign({
    slot_id: 1000 + n, slot_number: n, status: 'open',
    start_time: '19:00', end_time: '21:00', artist_id: null,
    artist_name: null, picked_artist_id: null, picked_artist_name: null,
    offered_artist_id: null, offered_artist_name: null,
  }, over || {});
}

const W = win();
const OGP = W.GfVenueOpenGigs;
/* The clock, stubbed so every date assertion below is deterministic. The
   module reads `window.gfToday` at CALL time, so this takes effect for
   the whole suite. */
W.gfToday = function () { return '2026-12-10'; };

/* ── 1. what counts as an open night ─────────────────────────────────── */
{
  const inc = (g) => OGP._needsAnArtist(g);
  ok('[what] a published night with two bare slots counts', inc(gig()));
  ok('[what] a draft does not -- that is the other button',
     !inc(gig({ is_draft: 1 })));
  ok('[what] a cancelled gig does not',
     !inc(gig({ status: 'cancelled' })));
  ok('[what] a date already past does not',
     !inc(gig({ date: '2026-12-09' })));
  ok('[what] today still counts', inc(gig({ date: '2026-12-10' })));

  /* The partition. Each of these belongs to another button, and each of
     them is a slot whose status is STILL 'open'. */
  ok('[what] a booked slot is not bare',
     !inc(gig({ slots: [bare(1, { status: 'booked', artist_id: 7 })] })));
  ok('[what] a PICKED slot is not bare -- Ready To Finalize owns it',
     !inc(gig({ slots: [bare(1, { picked_artist_id: 7,
                                  picked_artist_name: 'Act' })] })));
  ok('[what] a slot with an OFFER out is not bare -- Pending Offers owns it',
     !inc(gig({ slots: [bare(1, { offered_artist_id: 7,
                                  offered_artist_name: 'Act' })] })));
  ok('[what] a pending-approval slot is not bare',
     !inc(gig({ slots: [bare(1, { status: 'pending_venue_approval',
                                  artist_id: 7 })] })));
  /* Part-worked still counts: one slot settled and one empty is a night
     that still needs filling, which is the whole subject. */
  ok('[what] one booked and one bare still counts',
     inc(gig({ slots: [bare(1, { status: 'booked', artist_id: 7 }), bare(2)] })));
  /* A cancelled slot is neither done nor outstanding. */
  ok('[what] a cancelled slot beside a bare one does not change the answer',
     inc(gig({ slots: [bare(1, { status: 'cancelled' }), bare(2)] })));
  ok('[what] a night of only cancelled slots does not count',
     !inc(gig({ slots: [bare(1, { status: 'cancelled' })] })));

  /* The legacy arm. */
  ok('[legacy] a single-slot gig with no slot rows counts',
     inc(gig({ slots: [], total_slots_count: 0 })));
  ok('[legacy] unless somebody is on gigs.artist_id',
     !inc(gig({ slots: [], total_slots_count: 0, artist_id: 7 })));
  ok('[legacy] unless an offer is out on it',
     !inc(gig({ slots: [], total_slots_count: 0, offers_out_count: 1 })));
  ok('[legacy] and a non-open status does not count',
     !inc(gig({ slots: [], total_slots_count: 0, status: 'booked' })));
}

/* ── 2. the clock is the viewer's ────────────────────────────────────── */
{
  /* Driven through the stub, so this fails at any hour rather than only
     between 4pm and midnight Pacific -- the vacuous-passing trap
     CLAUDE.md records for exactly this comparison. */
  W.gfToday = function () { return '2026-12-20'; };
  ok('[clock] it asks gfToday, not the UTC date',
     !OGP._needsAnArtist(gig({ date: '2026-12-19' }))
       && OGP._needsAnArtist(gig({ date: '2026-12-20' })));
  W.gfToday = function () { return '2026-12-10'; };
  ok('[clock] and moving the clock moves the answer',
     OGP._needsAnArtist(gig({ date: '2026-12-19' })));
  /* The fallback arm must not be the bug either: a stale
     `timezone-utils.js` has no `gfToday`, and a `typeof` guard falling
     through to `toISOString` is how a clock fix ships inert. */
  /* COMMENTS STRIPPED FIRST. This module's own comment explains the UTC
     bug by quoting `toISOString().slice(0,10)`, so a bare source search
     finds the prose and reports the fix as the bug -- the mistake
     CLAUDE.md records as having bitten twice on `date('now')`. */
  const code = OG.replace(/\/\*[\s\S]*?\*\//g, '')
                 .split('\n').map((l) => l.replace(/\/\/.*$/, ''))
                 .join('\n');
  ok('[clock] no CODE line calls toISOString',
     code.indexOf('toISOString') < 0,
     (code.split('\n').filter((l) => l.indexOf('toISOString') >= 0)[0] || ''));
  ok('[clock] and the stripper did not eat the file',
     code.indexOf('function _today') > 0 && code.length > 1200,
     String(code.length));
  ok('[clock] it does call gfToday', code.indexOf('gfToday') > 0);
}

/* ── 3. the panel ────────────────────────────────────────────────────── */
{
  const w = win();
  w.gfToday = function () { return '2026-12-10'; };
  const panel = w.document.getElementById('venueOpenGigsPanel');
  w.GfVenueOpenGigs.render([
    gig({ id: 901, date: '2026-12-22' }),
    gig({ id: 900, date: '2026-12-20' }),
    gig({ id: 902, date: '2026-12-21', is_draft: 1 }),   // other button
  ]);
  const txt = panel.textContent.replace(/\s+/g, ' ').trim();
  ok('[panel] it counts the two open nights',
     panel.getAttribute('data-gf-count') === '2',
     panel.getAttribute('data-gf-count'));
  ok('[panel] and says so in words', /2 Open Dates/.test(txt), txt.slice(0, 160));
  ok('[panel] it says nobody is booked and nothing is sent',
     /Nobody Booked And Nothing Sent/.test(txt), txt.slice(0, 160));
  ok('[panel] the draft is not listed',
     txt.indexOf('Dec 21') < 0, txt.slice(0, 300));
  const rows = panel.querySelectorAll('.vog-row');
  ok('[panel] one row per night', rows.length === 2, String(rows.length));
  /* Soonest first: a panel about dates falling through the cracks is
     read in the order they arrive. */
  ok('[panel] soonest first',
     rows[0].dataset.gig === '900' && rows[1].dataset.gig === '901',
     [rows[0].dataset.gig, rows[1].dataset.gig].join(','));
  ok('[panel] each row says what is missing',
     /2 of 2 Slots Still Open/.test(rows[0].textContent),
     rows[0].textContent);
  /* THE SHARED GRID, not four pasted column widths. `venue-banners.css`
     owns the date and time tracks for all four panels, so a row here
     declaring its own width is the drift that stylesheet exists to stop
     (`tests/test_the_two_banners_line_up.py` pins the same rule for the
     other two). There is no layout engine here, so this reads the
     CLASSES and the absence of an inline width -- it measures nothing. */
  ok('[panel] the row is on the shared grid',
     rows[0].classList.contains('vb-grid')
     && rows[0].classList.contains('vb-grid-3'),
     rows[0].className);
  ok('[panel] and declares no width of its own',
     !/min-width:\s*\d/.test(rows[0].getAttribute('style') || ''),
     rows[0].getAttribute('style'));
  /* NO YEAR (2026-12-05, the owner: *"make the dates on all buttons look
     like 'Fri, Dec 4'"*). `gfLineupRow.fmtDay` is the one speller for all
     four panels -- two of them carried a year and two did not, which also
     made the shared fixed-width date column a different size in two
     places. */
  ok('[panel] the date and the span sit in their own cells',
     (rows[0].querySelector('.vb-date') || {}).textContent === 'Sun, Dec 20'
     && (rows[0].querySelector('.vb-time') || {}).textContent
        === '7:00 PM \u2013 9:00 PM',
     [(rows[0].querySelector('.vb-date') || {}).textContent,
      (rows[0].querySelector('.vb-time') || {}).textContent].join(' | '));
  ok('[panel] and tells the venue to click a date',
     /Click a date to open the gig/.test(txt), txt.slice(0, 300));

  /* Zero must still be WRITTEN, or a count left over from a busy
     calendar keeps the button lit over an empty panel. */
  w.GfVenueOpenGigs.render([gig({ is_draft: 1 })]);
  ok('[panel] an empty pass writes zero',
     panel.getAttribute('data-gf-count') === '0',
     panel.getAttribute('data-gf-count'));
  ok('[panel] and renders nothing', panel.innerHTML === '', panel.innerHTML);
  ok('[panel] and hides itself', panel.hidden === true);
}

/* ── 4. what a row says is missing ──────────────────────────────────── */
{
  const wi = (g) => OGP._whatIsMissing(g);
  /* ONE SHAPE FOR EVERY CASE (2026-12-05). Two grammars for one fact is
     what the owner was reading: "1 of 2 slots still open" beside "All 2
     slots open, nobody on them", so the numbers in a column of these
     rows could not be compared. Title Case like every other label on
     these panels.

     The first number is the count STILL OPEN -- which is what it has
     always been in the "1 of 2" row he asked this to match, and why a
     wholly open two-slot night reads 2 and not the 0 his example gave.
     If he meant the count FILLED, both numbers invert together. */
  ok('[missing] a one-slot night',
     wi(gig({ slots: [bare(1)] })) === '1 of 1 Slot Still Open',
     wi(gig({ slots: [bare(1)] })));
  ok('[missing] a wholly open two-slot night',
     wi(gig()) === '2 of 2 Slots Still Open', wi(gig()));
  ok('[missing] a part-worked night names both halves',
     wi(gig({ slots: [bare(1, { status: 'booked', artist_id: 7 }), bare(2)] }))
       === '1 of 2 Slots Still Open',
     wi(gig({ slots: [bare(1, { status: 'booked', artist_id: 7 }), bare(2)] })));
  ok('[missing] a cancelled slot is neither open nor filled',
     wi(gig({ slots: [bare(1), bare(2, { status: 'cancelled' })] }))
       === '1 of 1 Slot Still Open',
     wi(gig({ slots: [bare(1), bare(2, { status: 'cancelled' })] })));
  ok('[missing] a legacy gig with no slot rows',
     wi(gig({ slots: [] })) === 'Nobody Booked', wi(gig({ slots: [] })));
}

/* ── 4b. the availability pair ───────────────────────────────────────── */
{
  const w = win();
  w.gfToday = function () { return '2026-12-10'; };
  const panel = w.document.getElementById('venueOpenGigsPanel');
  const row = (over) => {
    w.GfVenueOpenGigs.render([gig(over)]);
    return panel.querySelector('.vog-row');
  };

  let r = row({ available_count: 4, said_no_count: 3 });
  ok('[avail] it names both answers',
     /4 Available/.test(r.textContent) && /3 Can.t Play/.test(r.textContent),
     r.textContent);
  /* The owner is colour-blind, so the WORDS carry it and the hue only
     has to agree with every other surface saying the same thing: the
     board's available green and the declined-offer red. Pinned because
     a hex changed in one place and not the other is exactly how two
     surfaces come to disagree about one answer. */
  ok('[avail] green for yes, red for no',
     /#4ade80/.test(r.innerHTML) && /#f87171/.test(r.innerHTML),
     r.innerHTML.slice(0, 400));

  /* A ZERO IS AN ANSWER HERE. The panel's question is "has anyone
     offered to play this night", so nobody-yet is the most important
     thing on the row -- CLAUDE.md: hiding a zero is right for a filter
     and wrong for a question. Not green, though: it is not good news. */
  r = row({ available_count: 0, said_no_count: 0 });
  ok('[avail] zero available is still printed',
     /0 Available/.test(r.textContent), r.textContent);
  ok('[avail] and is not painted as good news',
     !/#4ade80/.test(r.innerHTML), r.innerHTML.slice(0, 400));
  /* AND SO IS A ZERO REFUSAL (2026-12-05, the owner: *"0 Available, then
     add a little more space, and show '0 Can't Play'"*). The first draft
     dropped it as "the default state of every published night"; his
     reading is better here, because this is a COLUMN of rows and a cell
     that disappears slides the next one left, so two rows stop lining up
     and the numbers cannot be compared at a glance -- which is the whole
     point of the panel. */
  ok('[avail] zero refusals is printed too',
     /0 Can.t Play/.test(r.textContent), r.textContent);
  ok('[avail] and is not painted as news either',
     !/#f87171/.test(r.innerHTML), r.innerHTML.slice(0, 400));

  /* AN artist_books VENUE HAS NO AVAILABILITY AT ALL -- the gesture is
     `declare_availability`, which `block_direct_booking`'s mode gates
     off, so those nights have no rows to count and "0 Available" would
     be a tally of something that cannot happen. The mode rides on the
     payload, never on the body dataset. */
  r = row({ venue_books: 0, available_count: 4, said_no_count: 3 });
  ok('[avail] an artist_books venue shows neither',
     !/Available/.test(r.textContent) && !/Can.t Play/.test(r.textContent),
     r.textContent);
  ok('[avail] but still says what is open',
     /2 of 2 Slots Still Open/.test(r.textContent), r.textContent);
}

/* ── 4c. the four cells are COLUMNS, not a flex row ──────────── */
/* 2026-12-05, the owner: *"make sure each column in these buttons line up
   vertically. now i see in the Open Gigs button, that 0 Can't Play column
   is not quite right veritcally, same with 2 of 2 Slot Still Open, just
   give them each a little more room to always stay veritcally aligned."*

   `.vb-rest` was a flex row with a gap, so every item was content-sized:
   "4 Available" is wider than "0 Available", which moved the refusal
   count, which moved the slot count, which moved the title. One row looks
   right and no two rows agree -- the same defect the time column had
   before it became a track, one level further in.

   jsdom has no layout engine, so this cannot measure alignment. What it
   CAN pin is the mechanism: tracks declared once in the stylesheet, the
   right number of them for the mode, and no width typed into the script.
   The arithmetic that would actually move a column is in the CSS. */
{
  const w = win();
  w.gfToday = function () { return '2026-12-10'; };
  const panel = w.document.getElementById('venueOpenGigsPanel');
  const row = (over) => {
    w.GfVenueOpenGigs.render([gig(over)]);
    return panel.querySelector('.vog-row');
  };

  let r = row({ available_count: 4, said_no_count: 3 });
  let cell = r.querySelector('.vb-rest');
  ok('[cols] the info cell asks for tracks',
     !!cell && cell.classList.contains('vb-rest-open'),
     cell ? cell.className : 'no .vb-rest');
  /* FOUR CELLS, in reading order, so each one lands in its own track.
     A fifth child, or a wrapper around two of them, would put two
     things in one track and the column would stop reading down. */
  ok('[cols] four cells at a hand-booking venue',
     cell.children.length === 4, String(cell.children.length));
  ok('[cols] in the owner\'s order',
     /^4 Available$/.test(cell.children[0].textContent)
     && /^3 Can.t Play$/.test(cell.children[1].textContent)
     && /^2 of 2 Slots Still Open$/.test(cell.children[2].textContent)
     && cell.children[3].classList.contains('vb-title'),
     [].map.call(cell.children, (c) => c.textContent).join(' | '));

  /* THE TITLE CELL EXISTS EVEN WITH NO TITLE. An absent fourth child is
     fine on its own row and wrong in a column: nothing else moves, but
     the row above it had four and this one has three, which is how a
     grid stops being a grid. */
  r = row({ title: '', available_count: 1, said_no_count: 0 });
  cell = r.querySelector('.vb-rest');
  ok('[cols] an untitled night keeps its fourth cell',
     cell.children.length === 4
     && cell.children[3].textContent === '',
     String(cell.children.length));

  /* TWO TRACK COUNTS. At an `artist_books` venue `_availChips` prints
     nothing, and two empty tracks there would indent the slot count and
     the title by the width of both for no reason. */
  r = row({ venue_books: 0 });
  cell = r.querySelector('.vb-rest');
  ok('[cols] the narrow variant at an artist_books venue',
     cell.classList.contains('vb-rest-noavail'),
     cell.className);
  ok('[cols] and only two cells there',
     cell.children.length === 2, String(cell.children.length));
  ok('[cols] while a hand-booking night does NOT take the narrow variant',
     !row({ venue_books: 1 }).querySelector('.vb-rest')
        .classList.contains('vb-rest-noavail'));

  /* THE WIDTHS LIVE IN ONE FILE, with the date and time tracks the other
     three panels read. A number typed into this script would align on the
     day it was written and drift the first time either file was touched,
     with nothing failing. */
  const css = fs.readFileSync(path.join(ROOT, 'app/static/css/venue-banners.css'), 'utf8');
  ok('[cols] the stylesheet declares both widths',
     /--vb-col-avail:\s*[\d.]+rem/.test(css)
     && /--vb-col-open:\s*[\d.]+rem/.test(css), 'missing a variable');
  const wide = css.match(/\.vb-rest\.vb-rest-open\s*\{[^}]*\}/);
  const narrow = css.match(
    /\.vb-rest\.vb-rest-open\.vb-rest-noavail\s*\{[^}]*\}/);
  ok('[cols] the wide variant is a grid of four tracks',
     !!wide && /display:\s*grid/.test(wide[0])
     && (wide[0].match(/var\(--vb-col-avail\)/g) || []).length === 2
     && /var\(--vb-col-open\)/.test(wide[0]),
     wide ? wide[0].replace(/\s+/g, ' ') : 'no rule');
  ok('[cols] and the narrow one drops exactly the availability pair',
     !!narrow && !/--vb-col-avail/.test(narrow[0])
     && /var\(--vb-col-open\)/.test(narrow[0]),
     narrow ? narrow[0].replace(/\s+/g, ' ') : 'no rule');
  /* A row of tracks this wide cannot hold on a phone, and the
     alternative to stacking is a sideways scroll -- which the page
     contract forbids outright. */
  const phone = css.slice(css.indexOf('@media (max-width: 760px)'));
  ok('[cols] and it flattens on a phone',
     /vb-rest-open[\s\S]{0,160}display:\s*flex/.test(phone),
     phone.slice(0, 40));
  /* COMMENTS STRIPPED FIRST. The script names both variables in a
     comment, on purpose -- the comment is where the next reader is told
     the widths are not here. CLAUDE.md records this trap biting four
     times: an assertion of the form `"x" not in source` is about CODE
     and keeps catching PROSE. */
  const ogCode = fs.readFileSync(OG_SRC, 'utf8')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '');
  ok('[cols] with no width typed into the script',
     !/--vb-col-|grid-template-columns/.test(ogCode),
     'the panel declares its own widths');
}

/* ── 5. the row of buttons ───────────────────────────────────────────── */
/* A window with `gf-lineup-row.js` in it, for the one shared value this
   section needs to compare against. */
function w0() {
  if (!w0._w) w0._w = win();
  return w0._w;
}

function strip(mode) {
  const w = win();
  new Function('window', 'document', fs.readFileSync(AS_SRC, 'utf8'))(w, w.document);
  if (mode) w.document.body.dataset.gfBookingMode = mode;
  /* Give each panel something, so no button is greyed for lack of
     content -- this section is about which buttons EXIST. */
  ['venueUnpublishedPanel', 'venueOpenGigsPanel', 'venuePickedBanner',
   'venueHoldOffersBanner'].forEach((id) => {
    w.document.getElementById(id).setAttribute('data-gf-count', '2');
  });
  w.GfVenueAlertStrip.render();
  return w.document.getElementById('venueAlertStrip');
}
{
  const s = strip('venue_books');
  const labels = [].map.call(s.querySelectorAll('.vas-btn'),
                             (b) => b.textContent.replace(/[▶▸\s]+/g, ' ').trim());
  ok('[row] a hand-booking venue gets four buttons',
     labels.length === 4, JSON.stringify(labels));
  ok('[row] the first is Draft/Unpublished Gigs',
     /^Draft\/Unpublished Gigs/.test(labels[0]), labels[0]);
  ok('[row] Open Gigs is second -- to its right, as asked',
     /^Open Gigs/.test(labels[1]), labels[1]);
  ok('[row] then Ready To Finalize', /^Ready To Finalize/.test(labels[2]),
     labels[2]);
  ok('[row] then Pending Offers', /^Pending Offers/.test(labels[3]),
     labels[3]);
  ok('[row] the old bare "Unpublished Gigs" label is gone',
     !labels.some((l) => /^Unpublished Gigs/.test(l)),
     JSON.stringify(labels));
  ok('[row] Open Gigs has its own panel to open',
     !!s.querySelector('#vasBtn_open'));
}
{
  const s = strip('artist_books');
  const labels = [].map.call(s.querySelectorAll('.vas-btn'),
                             (b) => b.textContent.replace(/[▶▸\s]+/g, ' ').trim());
  ok('[row] an auto-booking venue loses Ready To Finalize',
     !labels.some((l) => /Ready To Finalize/.test(l)),
     JSON.stringify(labels));
  ok('[row] but keeps Draft/Unpublished Gigs',
     labels.some((l) => /^Draft\/Unpublished Gigs/.test(l)),
     JSON.stringify(labels));
  ok('[row] and Open Gigs', labels.some((l) => /^Open Gigs/.test(l)),
     JSON.stringify(labels));
  /* KEPT deliberately: the cancellation rotation sends real hold offers
     at an `artist_books` venue, so this panel can hold something there
     and hiding it would hide a date waiting on an artist. */
  ok('[row] and Pending Offers, which a cancellation rotation does fill',
     labels.some((l) => /^Pending Offers/.test(l)), JSON.stringify(labels));
  ok('[row] three buttons, not four', labels.length === 3,
     JSON.stringify(labels));
  /* The panel with no button must be actively hidden, or its own
     renderer leaves a card on screen that nothing can collapse. */
  ok('[row] and the finalize panel is hidden outright',
     s.ownerDocument.getElementById('venuePickedBanner').style.display === 'none',
     s.ownerDocument.getElementById('venuePickedBanner').style.display);
}
{
  /* Mode UNKNOWN shows everything: hiding a control the venue does have
     is the worse failure, and the attribute lands a tick after load. */
  const s = strip(null);
  ok('[row] an unknown mode shows every button',
     s.querySelectorAll('.vas-btn').length === 4,
     String(s.querySelectorAll('.vas-btn').length));

  /* ── BLUE BUTTONS, GREEN COUNTS (2026-12-05) ────────────────────────
     The owner: *"make the buttons themselves, the blue color instead of
     Green. but maybe the numbers inside the buttons showing how many are
     in can be green if you think it looks good."*

     Pinned as the RULE, not as two hexes: the button is painted from the
     SHARED panel accent (so a palette change moves the buttons and the
     four panels together, which is the whole point of there being one
     value), and the count pill carries a hue of its own. There is no
     layout engine here, so these read the custom properties the markup
     sets -- the one thing a text reader can settle about colour. */
  const btn = s.querySelector('.vas-btn');
  const bs = btn.getAttribute('style') || '';
  const accent = (/--vas-accent:\s*([^;]+);/.exec(bs) || [])[1];
  const count = (/--vas-count:\s*([^;]+);/.exec(bs) || [])[1];
  ok('[hue] the buttons take the shared panel accent',
     accent && accent.trim() === (w0().gfLineupRow
       ? w0().gfLineupRow.PANEL_ACCENT : '124, 107, 255'),
     String(accent));
  ok('[hue] and are no longer the old green',
     !/34,\s*197,\s*94/.test(bs), bs);
  /* The count is the one element in the row with its own colour, and it
     is also the half that survives any colour vision: the number is
     what a venue scans for. */
  ok('[hue] the count pill is green', count && /74,\s*222,\s*128/.test(count),
     String(count));
  ok('[hue] and the two are not the same colour',
     accent && count && accent.trim() !== count.trim(),
     accent + ' / ' + count);
  /* A ZERO IS NOT NEWS, so it is not green either: a green 0 would be
     the one cue in the row that lies. The pill's own rule greys with
     `.vas-empty`, which is asserted as a declaration since there is
     nothing here to compute it. */
  const css = fs.readFileSync(AS_SRC, 'utf8');
  /* The declaration must be `color:` and NOT `border-color:`, which an
     earlier version of this check matched by substring -- so a mutant
     that deleted the text colour outright survived it. The source builds
     this sheet from an array of quoted declaration lines, which is what
     the two-space prefix anchors on. */
  ok('[hue] a zero count is greyed with its button',
     /vas-btn\.vas-empty \.vas-n \{[\s\S]{0,240}?'  color:/.test(css),
     'no .vas-empty .vas-n text colour');
}

/* ── 6. the wiring, which has no visible symptom when it breaks ─────── */
{
  ok('[wire] the page carries the panel element',
     PAGE_HTML.indexOf('id="venueOpenGigsPanel"') > 0);
  ok('[wire] and loads the renderer',
     /venue-open-gigs-panel\.js\?v=\d+/.test(PAGE_HTML));
  /* The element must come after the unpublished one and before the
     picked one, so document order matches the button order. */
  ok('[wire] the element sits between Unpublished and Ready To Finalize',
     PAGE_HTML.indexOf('id="venueUnpublishedPanel"')
       < PAGE_HTML.indexOf('id="venueOpenGigsPanel"')
     && PAGE_HTML.indexOf('id="venueOpenGigsPanel"')
       < PAGE_HTML.indexOf('id="venuePickedBanner"'));
  /* The calendar must actually CALL it. Guarded, and handed the gigs --
     `_draftStrip` once returned '' because it was called bare, and the
     only symptom was a button that looked dead. */
  ok('[wire] renderCalendar calls it with the gig array',
     /GfVenueOpenGigs\.render\(gigs\)/.test(CG));
  ok('[wire] guarded, so a stale page still renders its calendar',
     /window\.GfVenueOpenGigs\s*\n?\s*&&/.test(CG)
       || /window\.GfVenueOpenGigs &&/.test(CG));
  /* And the mode has to be published, or the filter above never fires
     and every venue sees all four buttons -- which looks exactly like
     the code working at a hand-booking venue. */
  ok('[wire] the init publishes the booking mode',
     /gfBookingMode/.test(INIT), 'not in venue-create-gigs-init.js');
  ok('[wire] the strip reads it',
     /gfBookingMode/.test(fs.readFileSync(AS_SRC, 'utf8')));
}

/* ── teardown ───────────────────────────────────────────────────────── */
WINS.forEach(function (w) { try { w.close(); } catch (e) { /* done */ } });
process.exit(failed || checks !== EXPECTED_CHECKS ? 1 : 0);
