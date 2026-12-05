/**
 * The Gig Line-Up card, read as SECTIONS -- against the real
 * `venue-lineup.js` and the real `gf-lineup-row.js`.
 *
 * 2026-12-05, the owner, of one expanded date: *"Gig Line-Up section, i
 * like this, but we need to break up the font color a bit more. When
 * Show Act(s) is expanded, make sure Picked acts show at the top ...
 * [the heard-back sentence] should be italics and a different lighter
 * red color ... the buttons Search For New Artists and My Artists,
 * should be made into buttons similar to the buttons at the top of the
 * calendar page ... [the privacy sentence] should be removed and put as
 * the hover text for 'Send Offer For this NIght' ... these are little
 * section headers, let's make them a brighter color so they stand out.
 * Same with these pulldowns ... and wrap the contents under these
 * pulldowns in it's own outline color so user can see what the info we
 * are displaying is and why ... put these three buttons on the same line
 * at the bottom of each date section."*
 *
 * WHAT A TEST CAN SETTLE HERE AND WHAT IT CANNOT. There is no browser in
 * this environment and jsdom has no layout engine, so nothing below
 * measures a single pixel (CLAUDE.md / `no_browser_so_no_css_geometry`).
 * What it reads is the rendered DOM: which element a row sits inside,
 * what order the rows come in, which declarations each section carries,
 * and the words. "On one line" is pinned as "in one flex container",
 * which is the part a text reader can honestly check.
 *
 * The EXPECTED count is deliberate: a check lost to a rename would
 * otherwise read as a pass.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-lineup.js'), 'utf8');
const ROWSRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-lineup-row.js'), 'utf8');

const EXPECTED_CHECKS = 29;
let checks = 0;
let failed = 0;
function ok(label, cond, got) {
  checks += 1;
  if (cond) { console.log('  ok   ' + label); return; }
  failed += 1;
  console.log('  FAIL ' + label + (got === undefined ? '' : '  ' + got));
}

function build(avail, picks) {
  const dom = new JSDOM(`<!doctype html><html><body>
    <div class="tab-content" id="lineup-tab"><div id="lineupBody"></div></div>
    </body></html>`,
    { url: 'http://localhost/app/venue-create-gigs.html?venue_id=900',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  w.apiGetSafe = async (url) => {
    if (url.includes('/availability')) return avail;
    if (url.includes('/lineup/picks')) return picks;
    throw new Error('unexpected GET ' + url);
  };
  w.apiPostSafe = async () => ({ ok: true });
  w.venueId = 900;
  w.eval(ROWSRC);
  w.eval(SRC);
  return { w, doc: w.document };
}

function act(over) {
  return Object.assign({
    waitlist_id: 1, artist_id: 310, artist_name: 'An Act',
    artist_type: 'Live Band', band_formats: 'Full Band',
    repertoire: 'Covers', styles: 'Rock', city: 'Shawnee', state: 'OK',
    is_preferred: true, already_on_this_gig: false, marked_at: '2026-12-01',
    matching_slots: [{ slot_id: 951, slot_number: 2,
                       start_time: '21:30', end_time: '23:00' }],
  }, over || {});
}

function waiting(over) {
  return Object.assign({
    artist_id: 400, artist_name: 'Never Answered',
    artist_type: 'Live Band', band_formats: 'Full Band', styles: 'Rock',
    matches_a_slot: true, can_nudge: true, said_no: false,
    anyone_asked: true, matching_slots: [],
  }, over || {});
}

function gig(over) {
  return Object.assign({
    gig_id: 900, date: '2099-06-01', start_time: '20:00',
    title: 'Saturday Night', pay: 400, artist_type: 'Live Band',
    is_draft: false, is_multi_slot: true, open_slots: 2,
    available: [], awaiting: [], offers: [], booked: [], slots: [],
  }, over || {});
}

const GIG_ID = 900;

async function render(g, picks) {
  const { w, doc } = build(
    { venue_id: 900, mode: 'venue_books', gigs: [g] },
    picks || { venue_id: 900, gig_count: 0, pick_count: 0, gigs: [] });
  w.gfLineup.init();
  await w.gfLineup.load();
  /* EXPANDED, because that is the state the owner is describing -- "when
     Show Act(s) is expanded". A collapsed card renders none of the
     sections below. */
  w.gfLineup.toggleGig(GIG_ID);
  return { w, doc, card: doc.querySelector('.lineup-gig') };
}

(async () => {

console.log('\n── picked acts sit at the top ──');
{
  /* THE SERVER SORT CANNOT DO THIS ON THIS FEED.
     `_add_committed_acts`'s second tier is the pick, but
     `get_venue_availability` builds its rows with no `picked` key at
     all, so `r.get("picked")` is None for every one of them and the
     board collapses to one tier. The pick this board draws is
     `state.picks`, a SEPARATE feed, which is why the hoist is done here
     off the same index the chips and `pickState` read. */
  const g = gig({
    available: [
      /* DISTINCT `waitlist_id`s, because that is the key
         `responseOrder` indexes on (`orderKey`). Three acts sharing one
         id all read "#3 to respond", which is a fixture fault that
         looks exactly like a re-numbering bug. */
      act({ waitlist_id: 11, artist_id: 310,
            artist_name: 'Answered First', marked_at: '2026-12-01' }),
      act({ waitlist_id: 12, artist_id: 311,
            artist_name: 'The Picked One', marked_at: '2026-12-02' }),
      act({ waitlist_id: 13, artist_id: 312, artist_name: 'On The Bill',
            already_on_this_gig: true, marked_at: '2026-12-03',
            matching_slots: [] }),
    ],
  });
  const picks = { venue_id: 900, gig_count: 1, pick_count: 1,
                  gigs: [{ gig_id: GIG_ID, date: '2099-06-01',
                           is_draft: false,
                           picks: [{ artist_id: 311,
                                     artist_name: 'The Picked One' }] }] };
  const { card } = await render(g, picks);
  const names = [...card.querySelectorAll('.lineup-gig-body a')]
    .map((a) => a.textContent.trim());
  ok('all three acts are listed', names.length === 3, names.join(' | '));
  /* Booked still outranks picked -- a booking is a fact, a pick is a
     plan, which is the order the calendar resolves its own classes in. */
  ok('the booked act is first', names[0] === 'On The Bill', names.join(' | '));
  ok('then the picked one', names[1] === 'The Picked One', names.join(' | '));
  ok('and the merely-available act last, whatever time it answered',
     names[2] === 'Answered First', names.join(' | '));
  /* STABLE, AND THE ORDINALS ARE NOT RE-NUMBERED. `responseOrder` runs
     over the WHOLE night and prints "#N to respond" beside each row, so
     an act hoisted to the top for being picked still says it answered
     third. Hoisting and re-numbering would make the one thing the venue
     asked for on 11-21 -- who replied first -- read as wrong. */
  const ords = [...card.querySelectorAll('.lineup-act')].map((r) => {
    const m = /#(\d+) to respond/.exec(r.textContent);
    return m ? m[1] : '-';
  });
  ok('the ordinals follow answer time, not display order',
     ords.join(',') === '3,2,1', ords.join(','));
}

console.log('\n── the chase pulldown is a section of its own ──');
{
  const g = gig({ awaiting: [waiting(), waiting({ artist_id: 401 })] });
  const { w, card } = await render(g);
  const toggle = card.querySelector('.lineup-chase-toggle');
  ok('the pulldown is there', !!toggle);
  const st = toggle.getAttribute('style') || '';
  /* IT WAS GREY ON `--border`, which is the colour of a disabled
     control, so the one pulldown on the card looked like the one thing
     that could not be pressed. Pinned as the RULE -- it has a fill and
     a colour that is not the body grey -- rather than as a hex. */
  ok('it carries a fill of its own', /background:rgba\(/.test(st), st);
  ok('and is not painted in the body grey',
     !/color:var\(--text-gray/.test(st), st);
  ok('and says Artist(s), with the count',
     /Show The 2 Artist\(s\)/.test(toggle.textContent), toggle.textContent);

  w.gfLineup.toggleChase(GIG_ID);
  const card2 = w.document.querySelector('.lineup-gig');
  const rows = [...card2.querySelectorAll('.lineup-ask-btn, .lineup-offer-btn')];
  ok('opening it reveals the acts', rows.length > 0, String(rows.length));
  /* WRAPPED, so the venue can see where the list starts and stops --
     *"wrap the contents under these pulldowns in it's own outline color
     so user can see what the info we are displaying is and why."* The
     box is the sibling right after the toggle. */
  const box = card2.querySelector('.lineup-chase-toggle').nextElementSibling;
  const bst = (box && box.getAttribute('style')) || '';
  ok('the contents sit in their own outlined box',
     /border:1px solid rgba\(/.test(bst) && /border-radius/.test(bst), bst);
  ok('and the rows are inside it, not loose under the button',
     box.contains(rows[0]), box.outerHTML.slice(0, 120));
  /* THE "WHY": how these acts got onto this list, which is what decides
     whether the venue asks or offers. One reader (`chaseWhy`) so the
     caption and the toggle's own label cannot describe two lists. */
  ok('it says why these acts are listed',
     box.textContent.includes(w.gfLineupRow.TEXT.chaseWhyAsked),
     box.textContent.slice(0, 200));
  ok('and the caption splits on the same fact the label does',
     w.gfLineupRow.chaseWhy([waiting({ anyone_asked: false })])
       === w.gfLineupRow.TEXT.chaseWhyUnasked);
}

console.log('\n── a refusal is its own bright section ──');
{
  const g = gig({ awaiting: [waiting({ said_no: true, can_nudge: false })] });
  const { w, card } = await render(g);
  const txt = card.textContent.replace(/\s+/g, ' ');
  ok('the refusal is named, outside any disclosure',
     /1 Artist\(s\) Answered/.test(txt), txt.slice(0, 300));
  /* `#f87171` is the red `_offersBlock` prints a DECLINED offer in, so
     the two ways a venue learns "no" read as the same answer. It was
     `--text-gray`: the one heading that changes what the venue does next
     was the least visible thing in the section. */
  const head = [...card.querySelectorAll('div')].find(
    (d) => /Answered/.test(d.textContent) && d.children.length === 0);
  ok('the heading is bright, not the body grey',
     /#f87171/.test(head.getAttribute('style') || ''),
     head.getAttribute('style'));
  ok('it is the same red a declined offer is printed in',
     w.gfLineup._offersBlock({
       gig_id: GIG_ID,
       offers: [{ artist_id: 9, artist_name: 'X', state: 'declined' }],
     }).includes('#f87171'));
  ok('and the section says nothing more is emailed to them',
     txt.includes('Nothing more is emailed'), txt.slice(0, 400));
}

console.log('\n── the two empties are not the same news ──');
{
  /* "Everybody answered" is a LIMIT -- rose and italic, as asked.
     "Nobody is on the list yet" is a PROMPT, and the buttons below it
     are the answer, so it stays grey: painting an invitation like a
     limit reads as "you cannot do this". */
  const limit = gig({ available: [act()], awaiting: [] });
  const { card } = await render(limit);
  const line = [...card.querySelectorAll('div')].find(
    (d) => /heard back from everyone/.test(d.textContent)
           && d.children.length === 0);
  ok('the heard-back-from-everyone line is there', !!line,
     card.textContent.slice(0, 300));
  ok('it is italic', /font-style:italic/.test(line.getAttribute('style')),
     line.getAttribute('style'));
  ok('and a lighter red than the refusals themselves',
     /#fda4af/.test(line.getAttribute('style')), line.getAttribute('style'));

  const prompt = gig({ available: [], awaiting: [] });
  const r2 = await render(prompt);
  const line2 = [...r2.card.querySelectorAll('div')].find(
    (d) => /Nobody is on your preferred list/.test(d.textContent)
           && d.children.length === 0);
  ok('the empty-roster prompt is there', !!line2,
     r2.card.textContent.slice(0, 300));
  ok('and is not painted as a limit',
     !/font-style:italic/.test(line2.getAttribute('style')),
     line2.getAttribute('style'));
}

console.log('\n── three buttons, one line, bottom of the night ──');
{
  const picked = { venue_id: 900, gig_count: 1, pick_count: 1,
                   gigs: [{ gig_id: GIG_ID, date: '2099-06-01',
                            is_draft: false,
                            picks: [{ artist_id: 310,
                                      artist_name: 'An Act' }] }] };
  const { card } = await render(gig({ available: [act()] }), picked);
  const find = card.querySelector('.lineup-find-artists');
  const roster = card.querySelector('.lineup-manage-roster');
  const send = card.querySelector('.lineup-send-night');
  ok('all three are rendered', !!find && !!roster && !!send);
  /* ONE LINE: one flex container holding all three. There is no layout
     engine here, so "same line" is pinned as "same flex parent" -- which
     is the part that actually broke, not the pixels. */
  ok('they share one flex row',
     find.parentElement === roster.parentElement
     && roster.parentElement === send.parentElement
     && /display:flex/.test(find.parentElement.getAttribute('style') || ''),
     find.parentElement.getAttribute('style'));
  /* AT THE BOTTOM: nothing in the body comes after that row. */
  const body = card.querySelector('.lineup-gig-body');
  const kids = [...body.children];
  ok('and the row is the last thing in the night, bar the status line',
     kids.indexOf(find.parentElement) >= kids.length - 2,
     kids.indexOf(find.parentElement) + ' of ' + kids.length);
  /* THE PRIVACY SENTENCE IS THE TOOLTIP NOW. It used to be printed
     beside this button on every expanded night. */
  ok('the privacy sentence is not printed on the card',
     !card.textContent.includes('Picking is private'),
     card.textContent.slice(0, 400));
  ok('and the button carries the owner’s own wording as its hover',
     /Emails your selected artist\(s\) above an offer to book this gig/
       .test(send.getAttribute('title')), send.getAttribute('title'));
  ok('which still says the date is not opened up to other artists',
     /not opened up for other artists to book/.test(send.getAttribute('title')),
     send.getAttribute('title'));
}

console.log('');
if (failed) console.log(failed + ' FAILED of ' + checks);
else if (checks !== EXPECTED_CHECKS) {
  console.log('FAIL  ran ' + checks + ' checks, not ' + EXPECTED_CHECKS);
} else console.log('ALL PASS (' + checks + ')');
process.exit(failed || checks !== EXPECTED_CHECKS ? 1 : 0);

})();
