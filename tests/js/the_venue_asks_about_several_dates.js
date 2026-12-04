/**
 * The batch ask: tick several nights, one email per artist.
 *
 * 2026-11-22, the owner, on a night nobody had been asked about: *"this is
 * where we need ability to send this out, or choose multiple new gigs to
 * send out?"* — and, on which nights to offer: published ones nobody has
 * been asked about.
 *
 * What this drives is the PICKER, because its defaults are the whole
 * design and they are the part a Python test cannot see: which boxes come
 * up ticked, which come up disabled, and what the POST carries.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const ROWSRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-lineup-row.js'), 'utf8');
const TAB = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-lineup.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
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

const VENUE_ID = 20;

function waitingAct(i, over) {
  return Object.assign({
    artist_id: 400 + i, artist_name: 'Waiting ' + i,
    artist_type: 'Live Band', band_formats: 'Full Band',
    repertoire: 'Covers', styles: 'Rock', tribute_to: '',
    city: 'Shawnee', state: 'KS',
    matches_a_slot: true, can_nudge: true, nudged_at: null,
    anyone_asked: false, never_asked: false,
    matching_slots: [{ slot_id: 9701, slot_number: 1,
                       start_time: '19:00', end_time: '22:00' }],
  }, over || {});
}

function night(id, over) {
  return Object.assign({
    gig_id: id, date: '2099-06-0' + (id % 9 || 1), start_time: '20:00',
    end_time: '23:00', title: 'Night ' + id, pay: 400,
    artist_type: 'Live Band', is_multi_slot: true, open_slots: 1,
    is_draft: false, available: [], awaiting: [waitingAct(1)],
  }, over || {});
}

function build(gigs) {
  const dom = new JSDOM(`<!doctype html><html><body>
    <div class="tab-content" id="lineup-tab"><div id="lineupBody"></div></div>
  </body></html>`, {
    url: 'http://localhost/app/venue-create-gigs.html?venue_id=' + VENUE_ID,
    runScripts: 'outside-only', pretendToBeVisual: true,
  });
  const w = dom.window;
  const posts = [];
  w.venueId = VENUE_ID;
  w.apiGetSafe = async () => ({ gigs: [] });
  w.apiPostSafe = async (url, body) => {
    posts.push({ url, body });
    return { ok: true, night_count: (body.gig_ids || []).length,
             asked_count: 1, asked: [], cooling: [], skipped: [],
             failed: [] };
  };
  /* Auto-confirm, so the send path runs. The dialog itself is the site's
     own and is covered where every other confirmation is. */
  w.showConfirm = (t, m, onOk) => { onOk(); };
  w.closeAllModals = () => {};
  w.eval(ROWSRC);
  w.eval(TAB);
  const L = w.gfLineup;
  L._state.venueId = VENUE_ID;
  L._state.avail = { gigs: gigs, mode: 'venue_books' };
  L._state.picks = { gigs: [], pick_count: 0, gig_count: 0,
                     draft_gig_count: 0 };
  L._state.askOpen = true;
  L.render();
  return { w, doc: w.document, posts, L };
}

const boxes = (doc) =>
  [...doc.querySelectorAll('.lineup-ask-date')];
const ticked = (doc) => boxes(doc).filter(b => b.checked).map(b => b.value);

console.log('\n- which nights come up ticked -');
{
  /* The owner's choice: published nights nobody has been asked about.
     Night 1 is fresh, night 2 has already been asked about, night 3 is a
     draft. */
  const { doc } = build([
    night(1),
    night(2, { awaiting: [waitingAct(1, { anyone_asked: true })] }),
    night(3, { is_draft: true }),
  ]);
  check('the fresh night is pre-ticked', ticked(doc).includes('1'),
        ticked(doc).join(','));
  check('a night already asked about is listed but not pre-ticked',
        boxes(doc).some(b => b.value === '2') && !ticked(doc).includes('2'),
        ticked(doc).join(','));
  /* Listed rather than hidden: re-asking after a few days is legitimate,
     and a date missing from the list reads as a bug. */
  // Title Case since 2026-12-04 (the owner: *"capitalize all words in
  // these phrases"*), and red, and carrying the wait.
  check('and it says so', /Already Asked/.test(
    doc.getElementById('lineupBody').textContent));

  /* A draft cannot be asked about -- `ask_dates` refuses one, because an
     artist cannot SEE an unpublished date. Shown disabled so the venue
     knows to publish rather than wondering where it went. */
  const draftBox = [...doc.querySelectorAll('input[type=checkbox]')]
    .find(b => b.disabled);
  check('a draft is shown but cannot be ticked', !!draftBox);
  check('and it says to publish first',
        /PUBLISH FIRST/.test(doc.getElementById('lineupBody').textContent));
  check('the draft is not a tickable date', !ticked(doc).includes('3'));
}

console.log('\n- what the POST carries -');
{
  const { doc, posts, w } = build([night(1), night(2)]);
  const send = doc.getElementById('lineupAskSend');
  check('there is a send button', !!send);
  w.gfLineup.onAskDates(send);
  // onAskDates awaits; let the microtasks drain.
  setTimeout(() => {
    check('it posts to ask-dates', posts.length === 1
          && /\/lineup\/ask-dates$/.test(posts[0].url),
          JSON.stringify(posts[0] || null));
    check('with exactly the ticked dates',
          JSON.stringify((posts[0] || {}).body) === '{"gig_ids":[1,2]}',
          JSON.stringify((posts[0] || {}).body));

    console.log('\n- nothing ticked -');
    const two = build([night(1)]);
    boxes(two.doc).forEach(b => { b.checked = false; });
    two.w.gfLineup.onAskDates(two.doc.getElementById('lineupAskSend'));
    setTimeout(() => {
      check('sends nothing when no date is ticked', two.posts.length === 0,
            JSON.stringify(two.posts));
      check('and says so rather than failing silently',
            /Tick at least one date/.test(
              two.doc.getElementById('lineupAskStatus').textContent),
            two.doc.getElementById('lineupAskStatus').textContent);

      console.log('\n- a night with nobody waiting is not offered -');
      const three = build([night(1, { awaiting: [] }), night(2)]);
      check('it is left out of the picker',
            !boxes(three.doc).some(b => b.value === '1'),
            boxes(three.doc).map(b => b.value).join(','));
      check('the night that does have someone is offered',
            boxes(three.doc).some(b => b.value === '2'));

      console.log('\n- the panel is collapsed until asked for -');
      const four = build([night(1)]);
      four.L._state.askOpen = false;
      four.L.render();
      check('no checkboxes while collapsed',
            boxes(four.doc).length === 0);
      check('but the way in is there',
            !!four.doc.getElementById('lineupAskToggle'));
      check('and it names the gesture',
            new RegExp(four.w.gfLineupRow.TEXT.askDatesOpenLabel
                         .replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
              .test(four.doc.getElementById('lineupBody').textContent));
    }, 0);
  }, 0);
}
