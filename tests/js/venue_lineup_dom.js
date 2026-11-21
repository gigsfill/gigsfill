/**
 * Phase 3's picking surface, driven in jsdom against the REAL
 * app/static/js/venue-lineup.js.
 *
 * Loaded whole rather than sliced: unlike `venue.create-gigs.js` this is
 * a small self-contained IIFE whose only page dependencies are the
 * `apiGetSafe`/`apiPostSafe` helpers and the DOM, both of which the
 * harness supplies. So the module under test is the module that ships.
 *
 * There is no browser in this environment, so none of this says anything
 * about how the panel LOOKS (CLAUDE.md / the standing note about jsdom
 * having no layout engine). What it does check is the part a text-reading
 * test can actually settle, and the part that matters most here: that
 * **nothing on this screen sends anything until Finalize**, and that the
 * confirmation names what is about to go out.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-lineup.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) { console.log('  ok   ' + name); }
  else { failures++; console.log('  FAIL ' + name + (extra ? '  — ' + extra : '')); }
}

// ── the harness ────────────────────────────────────────────────────────

function build(avail, picks) {
  const dom = new JSDOM(`<!doctype html><html><body>
    <div class="tab-content" id="lineup-tab">
      <div id="lineupBody"></div>
    </div></body></html>`,
    { url: 'http://localhost/app/venue-create-gigs.html?venue_id=900',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  const calls = { get: [], post: [] };

  w.apiGetSafe = async (url) => {
    calls.get.push(url);
    if (url.includes('/availability')) return avail;
    if (url.includes('/lineup/picks')) return picks;
    throw new Error('unexpected GET ' + url);
  };
  w.apiPostSafe = async (url, body) => {
    calls.post.push({ url, body });
    return { ok: true };
  };
  w.venueId = 900;
  w.alert = (m) => { calls.alert = m; };
  w.confirm = (m) => { calls.confirm = m; return calls.confirmAnswer !== false; };
  w.prompt = (m) => { calls.prompt = m; return calls.promptAnswer; };

  // Run the module in the page's own global scope.
  w.eval(SRC);
  return { w, calls, doc: w.document };
}

const GIG = {
  gig_id: 900, date: '2099-06-01', start_time: '20:00',
  title: 'Saturday Night', pay: 400, artist_type: 'Live Band',
  is_multi_slot: true, open_slots: 2,
  available: [
    { waitlist_id: 1, artist_id: 310, artist_name: 'Headline Act',
      artist_type: 'Live Band', band_formats: 'Full Band',
      repertoire: 'Originals', styles: 'Rock', city: 'Shawnee',
      state: 'OK', is_preferred: true, already_on_this_gig: false },
    { waitlist_id: 2, artist_id: 311, artist_name: 'Opening Act',
      artist_type: 'Live Band', band_formats: 'Duo,Trio',
      repertoire: 'Covers', styles: 'Rock', city: 'Shawnee',
      state: 'OK', is_preferred: false, already_on_this_gig: false },
    { waitlist_id: 3, artist_id: 312, artist_name: 'Booked Already',
      artist_type: 'Live Band', band_formats: 'Full Band',
      styles: 'Rock', is_preferred: false, already_on_this_gig: true },
  ],
};

const AVAIL = { venue_id: 900, mode: 'venue_books', from: '2099-05-31',
                to: '2100-07-05', gig_count: 1, artist_count: 3,
                gigs: [GIG] };
const NO_PICKS = { venue_id: 900, gig_count: 0, pick_count: 0,
                   draft_gig_count: 0, gigs: [] };

const sleep = () => new Promise(r => setTimeout(r, 0));

/* 2026-11-21: the nights are COLLAPSED on arrival. The owner: *"hide the
   list of artists, add the arrow, show 20 artists when opened"* -- his own
   earlier worry about this screen was *"not sure how this is gonna work
   with 50 gigs"*, and fifty nights of twenty names is a thousand rows.
   Every block below that wants an act row has to open the night first,
   which is also the honest shape of the interaction now. */
function openNight(w, doc, gigId) {
  const head = [...doc.querySelectorAll('.lineup-gig-toggle')]
    .find(b => b.dataset.gig === String(gigId));
  if (!head) throw new Error('no header for gig ' + gigId);
  head.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
}

(async () => {

console.log('— the board renders what is available —');
{
  const { w, calls, doc } = build(AVAIL, NO_PICKS);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();
  const collapsed = doc.getElementById('lineupBody').innerHTML;
  check('the night arrives collapsed', !collapsed.includes('Headline Act'),
        'an act name is on screen before the night was opened');
  check('and says how many acts are behind it',
        /3 available/.test(collapsed));
  check('with a control that says what it does',
        /Show acts/.test(collapsed));

  openNight(w, doc, 900);
  const html = doc.getElementById('lineupBody').innerHTML;
  check('it lists each act', html.includes('Headline Act')
        && html.includes('Opening Act'));
  check('it shows the act\'s axes', html.includes('Full Band')
        && html.includes('Rock'));
  check('an act already booked cannot be picked',
        /Already booked/.test(html));
  check('...and its button is disabled',
        [...doc.querySelectorAll('.lineup-pick-btn')]
          .some(b => b.dataset.artist === '312' && b.disabled));
  check('a preferred act is marked', html.includes('your artist'));
  check('nothing was POSTed by rendering', calls.post.length === 0);
  check('it says nothing has gone out',
        /nothing is sent until you press Finalize/i.test(html));
}

console.log('\n— picking sends nothing to an artist —');
{
  const { w, calls, doc } = build(AVAIL, NO_PICKS);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();
  openNight(w, doc, 900);
  const btn = [...doc.querySelectorAll('.lineup-pick-btn')]
    .find(b => b.dataset.artist === '310');
  check('the row offers Pick', btn && btn.textContent === 'Pick');
  btn.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  await sleep(); await sleep();
  check('exactly one POST, to lineup/pick', calls.post.length === 1
        && calls.post[0].url.endsWith('/lineup/pick'),
        JSON.stringify(calls.post));
  check('it carries the gig and the artist',
        calls.post[0].body.gig_id === 900
        && calls.post[0].body.artist_id === 310);
  check('it did NOT hit finalize',
        !calls.post.some(c => c.url.includes('finalize')));
}

console.log('\n— a picked act reads as picked, and NOT SENT —');
{
  const picks = {
    venue_id: 900, gig_count: 1, pick_count: 1, draft_gig_count: 0,
    gigs: [{ gig_id: 900, date: '2099-06-01', start_time: '20:00',
             title: 'Saturday Night', is_draft: false,
             picks: [{ artist_id: 310, artist_name: 'Headline Act',
                       slot_id: 951, slot_number: 2,
                       slot_status: 'open', picked_at: '2026-11-20' }] }],
  };
  const { w, doc } = build(AVAIL, picks);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();
  /* The decision has to be legible WITHOUT opening the night. Hiding the
     list must not hide what the venue already chose, or it would have to
     open all fifty to find the three it had filled. */
  const shut = doc.getElementById('lineupBody').innerHTML;
  check('a picked night names its act while still collapsed',
        /Headline Act/.test(shut), shut.slice(0, 300));
  check('and counts the pick in the header', /1 picked/.test(shut));

  openNight(w, doc, 900);
  const html = doc.getElementById('lineupBody').innerHTML;
  check('the row says PICKED — NOT SENT', html.includes('PICKED')
        && /NOT SENT/.test(html));
  check('and offers Un-pick', html.includes('Un-pick'));
  check('the bar counts it', /1 act picked/.test(html));
  check('the bar repeats that nothing has gone out',
        /Nothing has gone out/i.test(html));
  check('Finalize is offered', !!doc.getElementById('lineupFinalizeBtn'));
}

console.log('\n— twenty at a time, same as the modal —');
{
  const many = [];
  for (let i = 1; i <= 34; i++) {
    many.push({ waitlist_id: i, artist_id: 400 + i, artist_name: 'Act ' + i,
                artist_type: 'Live Band', band_formats: 'Full Band',
                styles: 'Rock', is_preferred: false,
                already_on_this_gig: false });
  }
  const avail = { venue_id: 900, mode: 'venue_books', gig_count: 1,
                  gigs: [Object.assign({}, GIG, { available: many })] };
  const { w, doc } = build(avail, NO_PICKS);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();
  const rows = () => doc.querySelectorAll('.lineup-act').length;
  const more = () => [...doc.querySelectorAll('.lineup-more-btn')][0];

  check('nothing is listed while shut', rows() === 0);
  openNight(w, doc, 900);
  check('opening shows twenty, not thirty-four', rows() === 20, rows() + '');
  check('and offers the next ten',
        more() && /Show 10 more \(14 not shown\)/.test(more().textContent),
        more() && more().textContent.trim());

  more().dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  check('Show More adds exactly ten', rows() === 30, rows() + '');
  more().dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  check('a second press shows the rest', rows() === 34, rows() + '');
  check('and the button goes away', !more());

  /* A Pick re-runs `load()`, which re-renders everything. The night the
     venue is working in must not shut, and the page it had reached must
     not reset -- it would throw away the scroll AND the place. */
  await w.gfLineup.load();
  await sleep();
  check('a reload leaves the night open', rows() === 34, rows() + '');

  w.gfLineup.toggleGig(900);
  check('and it still closes on a second click', rows() === 0);
}

console.log('\n— the nights are separated and scannable —');
{
  const picks = {
    venue_id: 900, gig_count: 1, pick_count: 1, draft_gig_count: 0,
    gigs: [{ gig_id: 900, date: '2099-06-01', is_draft: false,
             picks: [{ artist_id: 310, artist_name: 'Headline Act' }] }],
  };
  const { w, doc } = build(AVAIL, picks);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();
  const card = doc.querySelector('.lineup-gig');
  check('each night is its own card', !!card);
  check('a decided night is edged differently from an undecided one',
        /border-left:3px solid rgba\(34,197,94/.test(card.getAttribute('style')),
        card.getAttribute('style'));
  const head = doc.querySelector('.lineup-gig-toggle');
  check('the whole header is the control, not a tiny arrow',
        head && head.tagName === 'BUTTON');
  check('and it reports its state for a screen reader',
        head.getAttribute('aria-expanded') === 'false');
  openNight(w, doc, 900);
  check('which flips when it opens',
        doc.querySelector('.lineup-gig-toggle')
          .getAttribute('aria-expanded') === 'true');
  check('the screen says how to use it',
        /Click a night to see who/.test(
          doc.getElementById('lineupBody').textContent));
}

{
  // An undecided night must NOT get the green edge -- a test that only
  // checked the picked one would pass with every night green.
  const { w, doc } = build(AVAIL, NO_PICKS);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();
  const card = doc.querySelector('.lineup-gig');
  check('an undecided night is not edged as decided',
        !/rgba\(34,197,94/.test(card.getAttribute('style')),
        card.getAttribute('style'));
}

console.log('\n— Finalize names the acts and the dates before sending —');
{
  const picks = {
    venue_id: 900, gig_count: 2, pick_count: 2, draft_gig_count: 0,
    gigs: [
      { gig_id: 900, date: '2099-06-01', is_draft: false,
        picks: [{ artist_id: 310, artist_name: 'Headline Act' }] },
      { gig_id: 901, date: '2099-06-08', is_draft: false,
        picks: [{ artist_id: 311, artist_name: 'Opening Act' }] }],
  };
  const { w, calls, doc } = build(AVAIL, picks);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();
  const txt = w.gfLineup._confirmText();
  check('it names each act', txt.includes('Headline Act')
        && txt.includes('Opening Act'));
  check('it names each date', txt.includes('Jun 1, 2099')
        && txt.includes('Jun 8, 2099'), txt);
  check('it gives the count', /2 acts/.test(txt));
  check('it says this cannot be undone', /cannot be un-sent/i.test(txt));

  // Declining the confirm must send nothing.
  calls.confirmAnswer = false;
  await w.gfLineup._state && null;
  doc.getElementById('lineupFinalizeBtn')
     .dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  await sleep(); await sleep();
  check('saying no sends nothing',
        !calls.post.some(c => c.url.includes('finalize')),
        JSON.stringify(calls.post));
}

console.log('\n— a draft among the picks is said BEFORE the button —');
{
  const picks = {
    venue_id: 900, gig_count: 2, pick_count: 2, draft_gig_count: 1,
    gigs: [
      { gig_id: 900, date: '2099-06-01', is_draft: false,
        picks: [{ artist_id: 310, artist_name: 'Headline Act' }] },
      { gig_id: 901, date: '2099-06-08', is_draft: true,
        picks: [{ artist_id: 311, artist_name: 'Opening Act' }] }],
  };
  const { w, doc } = build(AVAIL, picks);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();
  const html = doc.getElementById('lineupBody').innerHTML;
  check('the bar warns about the draft', /still a draft/i.test(html));
  check('and says to publish it first', /publish/i.test(html));
  const txt = w.gfLineup._confirmText();
  check('the confirm counts only the sendable acts', /1 act/.test(txt), txt);
  check('and says the draft is skipped', /skipped/i.test(txt));
  check('it does not name the draft\'s act as being sent',
        !txt.split('cannot be un-sent')[0].includes('Opening Act')
        || /skipped/.test(txt));
}

console.log('\n— every picked night being a draft is refused, not sent —');
{
  const picks = {
    venue_id: 900, gig_count: 1, pick_count: 1, draft_gig_count: 1,
    gigs: [{ gig_id: 901, date: '2099-06-08', is_draft: true,
             picks: [{ artist_id: 311, artist_name: 'Opening Act' }] }],
  };
  const { w, calls, doc } = build(AVAIL, picks);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();
  check('_confirmText has nothing to confirm',
        w.gfLineup._confirmText() === null);
  doc.getElementById('lineupFinalizeBtn')
     .dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  await sleep(); await sleep();
  check('nothing was sent',
        !calls.post.some(c => c.url.includes('finalize')));
  check('and the venue is told why',
        /draft/i.test(calls.alert || ''), calls.alert);
}

console.log('\n— the three empty states are distinguishable —');
{
  const { w } = build({ ...AVAIL, gigs: [] }, NO_PICKS);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();
  const msg = w.gfLineup._emptyState();
  check('it explains that only published dates collect availability',
        /published/i.test(msg), msg);

  // ...and a venue in the other mode is told that instead.
  const b = build({ ...AVAIL, mode: 'artist_books', gigs: [] }, NO_PICKS);
  b.w.gfLineup.init();
  await b.w.gfLineup.load();
  await sleep();
  const m2 = b.w.gfLineup._emptyState();
  check('a venue taking direct bookings is pointed at the toggle',
        /Book my own line-up/i.test(m2), m2);
  check('...and not told to publish something',
        !/still in draft/i.test(m2));
}

console.log('\n— a venue-local date is not run through new Date(string) —');
{
  const { w } = build(AVAIL, NO_PICKS);
  // 'YYYY-MM-DD' through `new Date(str)` is parsed as UTC midnight and
  // renders the PREVIOUS day for every viewer west of Greenwich. The
  // gig date is venue-local naive text, so it has to be split.
  check('Jun 1 renders as Jun 1',
        w.gfLineup._fmtDate('2099-06-01').includes('Jun 1'),
        w.gfLineup._fmtDate('2099-06-01'));
  check('Jan 1 renders as Jan 1 of its own year',
        w.gfLineup._fmtDate('2099-01-01').includes('Jan 1')
        && w.gfLineup._fmtDate('2099-01-01').includes('2099'),
        w.gfLineup._fmtDate('2099-01-01'));
  check('a malformed date does not throw',
        typeof w.gfLineup._fmtDate('') === 'string');
}

console.log('\n— an act\'s name is escaped —');
{
  const { w } = build(AVAIL, NO_PICKS);
  const row = w.gfLineup._actRow(
    GIG, { artist_id: 1, artist_name: '<img src=x onerror=1>',
           artist_type: 'Live Band' }, false);
  check('the name is not injected as markup',
        !row.includes('<img src=x'), row.slice(0, 120));
}

console.log('\n— the page actually wires it up —');
{
  const page = fs.readFileSync(
    path.join(ROOT, 'app/venue-create-gigs.html'), 'utf8');
  check('the module is loaded', /venue-lineup\.js\?v=\d+/.test(page));
  check('the pane exists', page.includes('id="lineup-tab"'));
  check('with the host the module renders into',
        page.includes('id="lineupBody"'));
  check('the tab button exists', page.includes('id="lineupTabBtn"'));
  check('and starts hidden, since most venues have nothing to pick',
        /id="lineupTabBtn"[^>]*display:none/.test(page));
  const init = fs.readFileSync(
    path.join(ROOT, 'app/static/js/venue-create-gigs-init.js'), 'utf8');
  check('the tab is revealed off booking_mode',
        init.includes('lineupTabBtn') && init.includes('_vbooks'));
  check('switchTab loads the board on entry',
        /tabName === 'lineup'/.test(init));
  // The cache-buster IS the deploy (CLAUDE.md): a fix to the init file
  // is not live until the page's ?v= moves.
  const m = page.match(/venue-create-gigs-init\.js\?v=(\d+)/);
  check('the init file\'s cache-buster is past the version that lacked this',
        m && parseInt(m[1], 10) >= 21, m && m[0]);
}

console.log(failures ? `\n${failures} FAILED` : '\nall ok');
process.exit(failures ? 1 : 0);

})();
