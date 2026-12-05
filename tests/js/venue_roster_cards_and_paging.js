/**
 * The venue gig modal's availability roster: a card per act, 20 at a time.
 *
 * 2026-11-21, the owner: *"venue gig modal, lets make this look better, put
 * each artist with a border around it so they sepraye from each other...how
 * many do we show on this modal at a time before page scrolling? im thinking
 * 20 should be enough, but have a show more button below it that shows an
 * additional 10 artists, keep it all on one modal."*
 *
 * Driven in jsdom against the REAL app/static/js/gig-modal.js, loaded whole
 * (it is a top-level script, not an IIFE) and entered through the same
 * `_gmMountVenueRoster` the venue edit form calls. So the renderer under
 * test is the renderer that ships.
 *
 * There is no layout engine here, so nothing below says anything about how
 * the cards LOOK -- the standing jsdom note in CLAUDE.md. What a
 * text-reading test can settle is the part that would break silently:
 *
 *   • 20 on arrival, not all 34 and not 10
 *   • Show More adds exactly 10, then the remainder, then goes away
 *   • the count survives a re-render for the SAME gig (Pick re-opens the
 *     modal, and a venue that expanded to 40 must not land back on 20)
 *   • and resets for a DIFFERENT gig
 *   • a picked act is on page one, because the server orders picks first --
 *     a pick hiding behind Show More is the one failure that would have the
 *     venue re-picking an act it had already chosen
 *   • every act is in its own bordered box
 *
 * Run: node tests/js/venue_roster_cards_and_paging.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'app/static/js/gig-modal.js'), 'utf8');
/* The shared row rules, loaded the way the page loads them -- a real
 * <script> before the module under test. Both surfaces now ASK this file
 * which control a row gets (`gf-lineup-row.js`, 2026-11-22) and throw
 * rather than degrade if it is missing, so a harness without it is
 * testing a page that cannot exist. */
const ROWSRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-lineup-row.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
process.on('exit', () => {
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else console.log('\nALL PASS');
});

function act(i, picked) {
  return {
    waitlist_id: 100 + i, artist_id: 300 + i,
    artist_name: 'Act ' + i,
    artist_type: 'Live Band', band_formats: 'Full Band',
    repertoire: 'Covers', styles: 'Rock', tribute_to: '',
    // Distinct, ascending, so the response ordinal is checkable.
    declared_at: '2026-11-01 ' + String(Math.floor(i / 60) + 8).padStart(2, '0')
                 + ':' + String(i % 60).padStart(2, '0') + ':00',
    picked: !!picked,
    picked_slot_id: picked ? 9701 : null,
    picked_slot_number: picked ? 2 : null,
    matching_slots: [{ slot_id: 9701, slot_number: 1,
                       start_time: '19:00', end_time: '22:00' }],
  };
}

/* One harness, one mount. `_gmMountVenueRoster` fetches, so the payload is
   served from the stub rather than passed in -- same path as production. */
function build() {
  const dom = new JSDOM('<!doctype html><html><body><div id="box"></div></body></html>', {
    url: 'http://localhost/app/venue-create-gigs.html?venue_id=20',
    runScripts: 'outside-only', pretendToBeVisual: true,
  });
  const w = dom.window;
  w.fetch = async () => ({ ok: false });   // replaced per mount below
  dom.window.eval(ROWSRC);
  dom.window.eval(SRC);
  return w;
}

async function mount(w, gigId, roster) {
  w.fetch = async () => ({
    ok: true,
    json: async () => ({
      gig_id: gigId, venue_id: 20, venue_books: true, is_draft: false,
      responded: roster.length,
      picked: roster.filter(r => r.picked).length,
      roster: roster,
    }),
  });
  await w._gmMountVenueRoster(w.document.getElementById('box'), gigId, 20);
}

function cards(w) {
  // One bordered box per act. Identified by the artist link it contains,
  // then checked for the border that was the whole request.
  return Array.from(w.document.querySelectorAll('#gmRosterPanel a[href*="artist-profile"]'))
    .map(a => a.closest('div[style*="border-radius:8px"]'));
}
function names(w) {
  return Array.from(w.document.querySelectorAll('#gmRosterPanel a[href*="artist-profile"]'))
    .map(a => a.textContent.trim());
}
function moreBtn(w) {
  return Array.from(w.document.querySelectorAll('#gmRosterPanel button'))
    .find(b => /Show \d+ more/.test(b.textContent));
}

(async () => {
  const many = [];
  for (let i = 1; i <= 34; i++) many.push(act(i, i === 3));

  // ── arrival ────────────────────────────────────────────────────────────
  const w = build();
  await mount(w, 970, many);

  check('the panel rendered at all', !!w.document.getElementById('gmRosterPanel'));
  check('twenty acts on arrival, not all thirty-four',
        names(w).length === 20, names(w).length + ' shown');
  check('each act is in its own bordered box',
        cards(w).length === 20 && cards(w).every(c => c && /border:1px solid/.test(c.getAttribute('style'))),
        JSON.stringify(cards(w).map(c => !!c)));
  check('the picked act is tinted differently from the rest',
        (() => {
          const picked = cards(w).filter(c => /34,197,94/.test(c.getAttribute('style')));
          return picked.length === 1;
        })());
  check('the header says how many are showing',
        /showing 20/.test(w.document.getElementById('gmRosterPanel').textContent),
        w.document.getElementById('gmRosterPanel').textContent.slice(0, 120));
  check('and the panel still explains that picking is private',
        /Picking is private and reversible/.test(
          w.document.getElementById('gmRosterPanel').textContent));

  // ── Show More ──────────────────────────────────────────────────────────
  let b = moreBtn(w);
  check('a Show More button is offered', !!b, 'no button');
  check('it says how many it will add and how many are left',
        b && /Show 10 more \(14 not shown\)/.test(b.textContent),
        b && b.textContent.trim());

  w._gmRosterMore();
  check('pressing it adds exactly ten', names(w).length === 30,
        names(w).length + ' shown');
  check('the first twenty are still there, in the order the server sent',
        names(w)[0] === 'Act 1' && names(w)[19] === 'Act 20'
        && names(w)[29] === 'Act 30',
        JSON.stringify([names(w)[0], names(w)[19], names(w)[29]]));
  b = moreBtn(w);
  check('and the button now offers the remainder',
        b && /Show 4 more \(4 not shown\)/.test(b.textContent),
        b && b.textContent.trim());

  w._gmRosterMore();
  check('a second press shows the rest', names(w).length === 34);
  check('and the button goes away', !moreBtn(w));
  w._gmRosterMore();
  check('pressing past the end does nothing', names(w).length === 34);

  // ── a re-render for the SAME gig keeps the place ───────────────────────
  // Pick and Unpick both re-open the modal from a fresh read.
  await mount(w, 970, many);
  check('a re-render of the same gig does not collapse back to twenty',
        names(w).length === 34, names(w).length + ' shown');

  // ── a DIFFERENT gig starts over ────────────────────────────────────────
  await mount(w, 971, many);
  check('a different night starts at twenty again',
        names(w).length === 20, names(w).length + ' shown');

  // ── the picked act is never behind Show More ──────────────────────────
  // The server orders `picked_at IS NULL, created_at`, so picks come first.
  const w2 = build();
  const picksLast = [];
  for (let i = 1; i <= 34; i++) picksLast.push(act(i, i === 34));
  // Mimic the server's ordering rather than trusting the array as given.
  picksLast.sort((a, bb) => (a.picked ? 0 : 1) - (bb.picked ? 0 : 1));
  await mount(w2, 972, picksLast);
  check('a picked act appears on page one however late it answered',
        names(w2).includes('Act 34'), JSON.stringify(names(w2).slice(0, 3)));

  // ── small rosters are unchanged ───────────────────────────────────────
  const w3 = build();
  await mount(w3, 973, [act(1), act(2), act(3)]);
  check('three acts render three cards and no button',
        names(w3).length === 3 && !moreBtn(w3));
  check('and the header does not say "showing"',
        !/showing/.test(w3.document.getElementById('gmRosterPanel').textContent));

  // ── the empty state still works ───────────────────────────────────────
  const w4 = build();
  await mount(w4, 974, []);
  check('an empty roster still renders its explanation',
        /No act has marked itself available/.test(
          w4.document.getElementById('gmRosterPanel').textContent),
        w4.document.getElementById('box').textContent.slice(0, 120));
})();

/* ── who the venue has NOT heard from ─────────────────────────────────── */
/* 2026-11-21. The panel said who answered yes and had no way to say who
 * never replied -- which is the list the venue chases. "Nobody has answered"
 * and "I asked four and heard from one" looked identical on this screen.
 *
 * Collapsed and below the roster on purpose: the acts who DID answer are
 * what the venue came here to act on. */
(async () => {
  const w = build();
  const roster = [act(1), act(2)];
  const awaiting = [
    { artist_id: 501, artist_name: 'Silent Act', artist_type: 'Live Band',
      band_formats: 'Full Band', styles: 'Rock,Pop', city: 'Shawnee',
      state: 'OK', matches_a_slot: true, matching_slots: [{ slot_id: 9701 }] },
    { artist_id: 502, artist_name: 'Wrong Type', artist_type: 'DJ',
      band_formats: '', styles: '', city: '', state: '',
      matches_a_slot: false, matching_slots: [] },
  ];
  w.fetch = async () => ({
    ok: true,
    json: async () => ({ gig_id: 970, venue_id: 20, venue_books: true,
                         is_draft: false, roster: roster,
                         awaiting: awaiting, awaiting_count: 2 }),
  });
  await w._gmMountVenueRoster(w.document.getElementById('box'), 970, 20);

  const panel = () => w.document.getElementById('gmRosterPanel');
  let txt = panel().textContent.replace(/\s+/g, ' ');
  /* "Artist(s)" after the count since 2026-12-04 (the owner: *"with
     these pulldowns add Artist(s) after the number"*) -- the bare number
     read as a count of DATES on a board whose every other count is one.
     This pin was missed in that pass and asserted the old spelling. */
  check('the panel offers the not-answered list',
     /Show The 2 Artist\(s\) You (Have Not Heard From|Could Ask)/i.test(txt),
     txt.slice(-160));
  check('and keeps it closed, since the answers are the point',
     !/Silent Act/.test(txt), txt.slice(-200));

  w._gmAwaitingToggle();
  txt = panel().textContent.replace(/\s+/g, ' ');
  check('opening it names them', /Silent Act/.test(txt) && /Wrong Type/.test(txt),
     txt.slice(-250));
  /* 2026-11-21: it now offers to ASK them. The old assertion here was
     "No Reply Yet", which is still what the row says once the venue has
     asked or the server refuses -- `tests/js/the_venue_can_ask.js` covers
     both of those. What matters on THIS payload (nothing asked yet, the
     act fits a slot) is that the venue is given the action. */
  check('an act that could be picked is offered an Ask',
     /Ask/.test(txt) && !/No Reply Yet/.test(txt), txt.slice(-250));
  check('an act that cannot be picked tonight says so instead',
     /Does not fit this night/.test(txt), txt.slice(-250));
  check('the axes are comma-spaced like everywhere else',
     /Rock, Pop/.test(txt), txt.slice(-250));
  check('it closes again', (w._gmAwaitingToggle(),
      !/Silent Act/.test(panel().textContent)));

  /* The roster itself must be untouched by any of this. */
  check('the acts who answered are still listed',
     /Act 1/.test(panel().textContent));
})();

(async () => {
  /* Nobody outstanding: no control at all, rather than one that opens onto
     an empty box. */
  const w = build();
  w.fetch = async () => ({
    ok: true,
    json: async () => ({ gig_id: 971, venue_id: 20, venue_books: true,
                         is_draft: false, roster: [act(1)],
                         awaiting: [], awaiting_count: 0 }),
  });
  await w._gmMountVenueRoster(w.document.getElementById('box'), 971, 20);
  const txt = w.document.getElementById('gmRosterPanel').textContent;
  check('with nobody outstanding there is no control',
     !/have not heard from/.test(txt), txt.slice(-160));
})();

/* ── a pick repaints the CALENDAR, not just the panel ─────────────────── */
/* 2026-11-21, the owner: *"venue calendar, when user picks artist, the gig
 * bubble should change color and show the artist name instead of Open"*.
 *
 * `_gmRosterPost`'s venue branch re-rendered the roster panel and returned,
 * so the bubble kept saying OPEN until a reload -- the same shape as the
 * report this feature already produced once ("clicked it twice, something
 * happened"). Driven rather than grepped: a source check for
 * `invalidateGigs` passes just as well on `if (false) invalidateGigs()`,
 * which is precisely the mutant it let through. */
(async () => {
  const w = build();
  const seen = [];
  w.invalidateGigs = () => seen.push('invalidate');
  w.renderCalendar = () => seen.push('render');
  await mount(w, 990, [act(1)]);

  // The POST, then the panel re-read, then the calendar.
  let posts = 0;
  const prevFetch = w.fetch;
  w.fetch = async (url, o) => {
    if ((o || {}).method === 'POST') { posts++; return { ok: true, json: async () => ({}) }; }
    return prevFetch(url, o);
  };
  await w._gmPick(20, 990, 301, 9701);
  // `_gmPick` does not return the promise, so let the chain settle.
  await new Promise(r => setTimeout(r, 30));

  check('the pick was actually sent', posts === 1, 'posts=' + posts);
  check('a pick drops the calendar cache',
        seen.includes('invalidate'), JSON.stringify(seen));
  check('and redraws the calendar',
        seen.includes('render'), JSON.stringify(seen));
  check('cache first, then redraw -- the other order paints stale bubbles',
        seen.indexOf('invalidate') < seen.indexOf('render'),
        JSON.stringify(seen));
})();

/* ── the response order is stated, not just implied ───────────────────── */
(async () => {
  const w = build();
  const roster = [];
  for (let i = 1; i <= 5; i++) roster.push(act(i));
  // The server hoists picks: act 5 answered last but was picked, so it
  // arrives first. Its ordinal must still say 5.
  roster[4].picked = true;
  roster[4].picked_slot_number = 2;
  const hoisted = [roster[4]].concat(roster.slice(0, 4));
  await mount(w, 980, hoisted);

  const txt = w.document.getElementById('gmRosterPanel').textContent
    .replace(/\s+/g, ' ');
  /* The "oldest answer first, your picks at the top" line is gone
     (2026-12-03, the owner: *"remove the text line 'oldest answer
     first', no reason, de-clutter"*). It described abstractly what the
     two checks below demonstrate concretely -- every row states its own
     position, so the ordering was on screen twice. Those checks are
     what this block was really for, and they are unchanged. */
  check('the abstract ordering line is gone',
        !/oldest answer first/.test(txt) && !/your picks at the top/.test(txt),
        txt.slice(0, 160));
  /* Moved here from under the Send button, and recoloured, so the venue
     reads it while deciding rather than after. */
  check('the privacy note sits above the list instead',
        txt.indexOf('Picking is private and reversible')
          < txt.indexOf('Act 5'),
        txt.slice(0, 200));

  const cardsNow = Array.from(
    w.document.querySelectorAll('#gmRosterPanel a[href*="artist-profile"]'))
    .map(a => {
      const box = a.closest('div[style*="border-radius:8px"]');
      return { name: a.textContent.trim(),
               body: box.textContent.replace(/\s+/g, ' ') };
    });
  check('a picked act hoisted to the top still shows its true position',
        /#5/.test(cardsNow[0].body) && cardsNow[0].name === 'Act 5',
        JSON.stringify(cardsNow[0]));
  check('the earliest answer is numbered one',
        cardsNow[1].name === 'Act 1' && /#1/.test(cardsNow[1].body),
        JSON.stringify(cardsNow[1]));
  check('every act carries a position',
        cardsNow.every(c => /#\d/.test(c.body)),
        JSON.stringify(cardsNow.map(c => c.body.slice(-30))));

  /* No timezone-utils.js on this page, so there is no clock -- the ordinal
     must survive that, because `created_at` is UTC and a raw print would
     read hours off and show the wrong DAY for part of every evening. */
  check('with no timezone helper it degrades to the ordinal alone',
        /#1 to respond/.test(cardsNow[1].body), cardsNow[1].body);
})();
