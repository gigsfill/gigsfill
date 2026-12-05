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
/* The shared row rules, loaded the way the page loads them -- a real
 * <script> before the module under test. Both surfaces now ASK this file
 * which control a row gets (`gf-lineup-row.js`, 2026-11-22) and throw
 * rather than degrade if it is missing, so a harness without it is
 * testing a page that cannot exist. */
const ROWSRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-lineup-row.js'), 'utf8');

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
  w.eval(ROWSRC);
  w.eval(SRC);
  return { w, calls, doc: w.document };
}

const GIG = {
  gig_id: 900, date: '2099-06-01', start_time: '20:00',
  title: 'Saturday Night', pay: 400, artist_type: 'Live Band',
  is_multi_slot: true, open_slots: 2,
  available: [
    // One matching slot: a plain Pick that carries the slot id.
    { waitlist_id: 1, artist_id: 310, artist_name: 'Headline Act',
      artist_type: 'Live Band', band_formats: 'Full Band',
      repertoire: 'Originals', styles: 'Rock', city: 'Shawnee',
      state: 'OK', is_preferred: true, already_on_this_gig: false,
      matching_slots: [{ slot_id: 951, slot_number: 2,
                         start_time: '21:30', end_time: '23:00' }] },
    // TWO matching slots: the dropdown, which is what the owner asked for.
    { waitlist_id: 2, artist_id: 311, artist_name: 'Opening Act',
      artist_type: 'Live Band', band_formats: 'Duo,Trio',
      repertoire: 'Covers', styles: 'Rock', city: 'Shawnee',
      state: 'OK', is_preferred: false, already_on_this_gig: false,
      matching_slots: [{ slot_id: 950, slot_number: 1,
                         start_time: '20:00', end_time: '21:00' },
                       { slot_id: 951, slot_number: 2,
                         start_time: '21:30', end_time: '23:00' }] },
    { waitlist_id: 3, artist_id: 312, artist_name: 'Booked Already',
      artist_type: 'Live Band', band_formats: 'Full Band',
      styles: 'Rock', is_preferred: false, already_on_this_gig: true,
      matching_slots: [] },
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
/* THE FINALIZE BUTTON LEFT THE SECTION (2026-12-04).
 *
 * `_finalizeBar` and `_draftStrip` moved out of the Gig Line-Up section
 * and into the two panels at the top of the calendar -- the owner: *"then,
 * we can lose the banners under Gig Line-Up all together"*. So
 * `#lineupFinalizeBtn` is no longer inside `#lineupBody` and
 * `getElementById` returned null here.
 *
 * `_finalizeBar` is STILL the only renderer of that button and `onFinalize`
 * still the only handler, so this mounts the real markup into a host the
 * delegated listener covers and clicks it there. That keeps these checks on
 * the real button and the real handler rather than calling `onFinalize`
 * directly, which would stop testing whether the button is `disabled`, what
 * its title says, or that the click is wired at all.
 */
function finalizeBar(w, doc) {
  var existing = doc.getElementById('lineupFinalizeBar');
  if (existing) return existing;
  var host = doc.getElementById('lineupBody');
  if (!host) throw new Error('no #lineupBody to mount the finalize bar in');
  var holder = doc.createElement('div');
  holder.innerHTML = w.gfLineup._finalizeBar();
  host.appendChild(holder);
  return doc.getElementById('lineupFinalizeBar');
}

/* The bar's HTML, for the checks that used to read it out of the rendered
   board. Same repoint as `finalizeBar` and for the same reason: it is no
   longer in the board, and `_finalizeBar` is still its only renderer. */
function finalizeHtml(w) {
  return w.gfLineup._finalizeBar();
}

function finalizeBtn(w, doc) {
  var existing = doc.getElementById('lineupFinalizeBtn');
  if (existing) return existing;
  var host = doc.getElementById('lineupBody');
  if (!host) throw new Error('no #lineupBody to mount the finalize bar in');
  var holder = doc.createElement('div');
  holder.innerHTML = w.gfLineup._finalizeBar();
  host.appendChild(holder);
  var btn = doc.getElementById('lineupFinalizeBtn');
  if (!btn) throw new Error('_finalizeBar rendered no #lineupFinalizeBtn');
  return btn;
}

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
  /* TWO, not three: 'Booked Already' is on the night, not available for
     it (2026-12-03). `available` now carries the acts booked on the
     date as well -- the owner: *"show booked acts at the top, then list
     all other artists in order from earliest first"* -- so the count
     beside the date has to exclude them, or one availability plus one
     booking reads as two acts free that evening. The act is still
     LISTED when the night is opened; it is the COUNT that changed. */
  check('and says how many acts are actually available',
        /2 available/.test(collapsed), collapsed.slice(0, 200));
  check('and does not count the one already booked on it',
        !/3 available/.test(collapsed), collapsed.slice(0, 200));
  check('with a control that says what it does',
        /Show Act\(s\)/.test(collapsed),
        'the header control no longer names its action');

  openNight(w, doc, 900);
  /* THE BOARD PLUS THE BAR (2026-12-04). `_finalizeBar` and
     `_draftStrip` render into the two panels at the top of the calendar
     now, not into `#lineupBody` -- the owner: *"then, we can lose the
     banners under Gig Line-Up all together"*. Both are still produced by
     these same two functions and nothing about their output changed, so
     the checks below are pinned against what they RENDER rather than
     against where it is mounted. Reading the board alone turned fourteen
     true checks red about a move that broke nothing. */
  const html = doc.getElementById('lineupBody').innerHTML
    + w.gfLineup._finalizeBar()
    + w.gfLineup._draftStrip((w.gfLineup._state.avail || {}).gigs || []);
  check('it lists each act', html.includes('Headline Act')
        && html.includes('Opening Act'));
  check('it shows the act\'s axes', html.includes('Full Band')
        && html.includes('Rock'));
  check('an act already booked cannot be picked',
        /Already Booked/.test(html));
  check('...and gets no pick control at all',
        ![...doc.querySelectorAll('.lineup-pick-btn')]
          .some(b => b.dataset.artist === '312'),
        'a clickable Pick was rendered for an act already on the gig');
  check('a preferred act is marked', html.includes('your artist'));
  check('nothing was POSTed by rendering', calls.post.length === 0);
  /* 2026-12-03, the owner, reading this bar on a board whose one pick
     had been finalized and booked days earlier: *"this is wrong,
     nothing to finalize! And 'nothing picked yet' is wrong, there are
     picks! So, maybe we don't need this line at all ... I say lose
     it!"*

     Both halves of that were fair. `pick_count` counts picks still
     WAITING to be sent, so it really was 0 and the Finalize button was
     correctly absent -- but no wording of that count survives a screen
     full of bookings: "none outstanding" to the code reads as "none at
     all". The bar says nothing now when there is nothing to send, and
     the Finalize-is-what-sends sentence stays attached to the button,
     which is still rendered whenever there IS a pick (pinned below). */
  check('the bar is silent when there is nothing to finalize',
        !/nothing is sent until you press Finalize/i.test(html)
        && !/Nothing picked yet/i.test(html),
        html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').slice(0, 200));
  /* THE BUTTON CAME BACK on 2026-12-04, the bar's WORDS did not. The
     owner: *"we lost the Finalize Calendar button we had before at the
     very top upper right corner of the page"* and then *"Let's always
     show the Final Calendar button, but hover text can explain why it's
     blackened out."*
  
     Re-reading his 12-03 message, the objection was to the LINE -- *"no
     real reason to clutter the page"* -- and returning `''` took the
     control with it. So what this check pins now is the distinction he
     drew: the element and the button exist, the panel CHROME and the
     sentence do not. An empty bordered box was the clutter; a lone
     right-justified button is not. */
  /* Mounted, because the bar left the section on 2026-12-04 -- see
     `finalizeBar`. What it RENDERS is unchanged and is what these pin. */
  const bar = finalizeBar(w, doc);
  check('the bar is still there, holding just the button', !!bar);
  check('with no border or fill, so it is not an empty panel',
        bar && !/border:/.test(bar.getAttribute('style') || '')
        && !/background:/.test(bar.getAttribute('style') || ''),
        bar && bar.getAttribute('style'));
  check('and nothing in it but the Finalize button',
        bar && bar.querySelectorAll('button').length === 1
        && /Finalize Calendar/.test(bar.textContent),
        bar && bar.textContent.trim());
  check('which is disabled, with the reason in its tooltip',
        bar && bar.querySelector('button').disabled === true
        && /pick an act/i.test(
             bar.querySelector('button').getAttribute('title') || ''),
        bar && bar.querySelector('button').getAttribute('title'));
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
  /* THE BOARD PLUS THE BAR (2026-12-04). `_finalizeBar` and
     `_draftStrip` render into the two panels at the top of the calendar
     now, not into `#lineupBody` -- the owner: *"then, we can lose the
     banners under Gig Line-Up all together"*. Both are still produced by
     these same two functions and nothing about their output changed, so
     the checks below are pinned against what they RENDER rather than
     against where it is mounted. Reading the board alone turned fourteen
     true checks red about a move that broke nothing. */
  const html = doc.getElementById('lineupBody').innerHTML
    + w.gfLineup._finalizeBar()
    + w.gfLineup._draftStrip((w.gfLineup._state.avail || {}).gigs || []);
  check('the row says PICKED — NOT SENT', html.includes('PICKED')
        && /NOT SENT/.test(html));
  /* 2026-11-22: the label comes from `gfLineupRow.TEXT`, not from this
     file. The two surfaces had drifted -- this screen said "Un-pick" and
     the gig modal said "Unpick" for the identical gesture -- and the
     owner asked for them to function the same. One constant now decides,
     so the assertion reads it rather than restating a spelling that can
     only go stale. */
  const _T = w.gfLineupRow.TEXT;
  check('and offers the un-pick control', html.includes(_T.unpickLabel),
        _T.unpickLabel);
  check('under the one label both surfaces use',
        _T.unpickLabel === 'Unpick', _T.unpickLabel);
  /* 2026-11-21, the owner: *"this is lame...highlight the numbers. 1 act
     picked across 10 nights, show the number here of total nights
     available."* */
  const barText = html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
  check('the bar counts the picks', /1 act picked/.test(barText), barText.slice(0, 160));
  check('and says how many nights there are in total',
        /across 1 of 1 night/.test(barText), barText.slice(0, 200));
  check('the figures are visually lifted out of the sentence',
        (html.match(/font-weight:800/g) || []).length >= 3,
        (html.match(/font-weight:800/g) || []).length + ' highlighted');
  check('the hint below does not repeat the total',
        !/nights have acts available/.test(barText), barText.slice(0, 200));
  check('the bar repeats that nothing has gone out',
        /Nothing has gone out/i.test(html));
  check('Finalize is offered', !!finalizeBtn(w, doc));
}

console.log('\n— the bar separates nights picked from nights available —');
{
  /* The single-gig fixture renders "1 of 1", which cannot tell the two
     numbers apart: a bar printing the PICKED count twice would read exactly
     the same. Three available, one picked. */
  const three = { venue_id: 900, mode: 'venue_books', gig_count: 3,
    gigs: [900, 901, 902].map((id, i) => Object.assign({}, GIG, {
      gig_id: id, date: '2099-06-0' + (1 + i),
    })) };
  const picks = {
    venue_id: 900, gig_count: 1, pick_count: 1, draft_gig_count: 0,
    gigs: [{ gig_id: 900, date: '2099-06-01', is_draft: false,
             picks: [{ artist_id: 310, artist_name: 'Headline Act' }] }],
  };
  const { w, doc } = build(three, picks);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();
  /* The bar's own HTML: it renders to the top panels now, not into
     `#lineupBody`. `_finalizeBar` is still what produces this sentence. */
  const txt = (doc.getElementById('lineupBody').innerHTML
               + w.gfLineup._finalizeBar())
    .replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
  check('one act picked, one night of three',
        /1 act picked across 1 of 3 nights/.test(txt), txt.slice(0, 200));
  check('it still says nothing has gone out',
        /Nothing has gone out yet/.test(txt));
}

{
  // And with nothing picked at all, the total is still offered -- that is
  // the number telling the venue how much there is to do.
  const three = { venue_id: 900, mode: 'venue_books', gig_count: 3,
    gigs: [900, 901, 902].map((id, i) => Object.assign({}, GIG, {
      gig_id: id, date: '2099-06-0' + (1 + i),
    })) };
  const { w, doc } = build(three, NO_PICKS);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();
  const txt = doc.getElementById('lineupBody').innerHTML
    .replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
  /* The counts this used to assert lived in the summary bar, removed
     2026-12-03. They are on each night's own card, where they describe
     something the venue can act on; what matters here is that all
     three nights reached the board at all, which is the regression
     this block was really guarding (the INNER JOIN of 2026-11-21). */
  check('an untouched board still shows all three nights waiting',
        (txt.match(/Saturday Night/g) || []).length === 3,
        txt.slice(0, 200));
  check('and says nothing about picks that do not exist',
        !/Nothing picked yet/i.test(txt), txt.slice(0, 200));
}

console.log('\n— a night nobody has answered is still on the board —');
{
  /* 2026-11-21, the owner: *"lineup tab, all gigs should show here even if
     no artists have marked available"*. The feed used to INNER JOIN the
     availability rows, so a silent night did not exist on the one screen
     the venue plans the month on -- and "nobody is free that Friday" was
     indistinguishable from "I never posted that Friday". */
  const mixed = { venue_id: 900, mode: 'venue_books', gig_count: 3, gigs: [
    Object.assign({}, GIG, { gig_id: 900, date: '2099-06-01' }),
    { gig_id: 901, date: '2099-06-08', start_time: '20:00',
      title: 'Quiet Night', is_multi_slot: true, open_slots: 2,
      available: [] },
    { gig_id: 902, date: '2099-06-15', start_time: '20:00',
      title: 'Also Quiet', is_multi_slot: true, open_slots: 1,
      available: [] },
  ] };
  const { w, doc } = build(mixed, NO_PICKS);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();

  const cards = [...doc.querySelectorAll('.lineup-gig')];
  check('every night is on the board, answered or not', cards.length === 3,
        cards.length + ' cards');
  check('including the silent ones by name',
        /Quiet Night/.test(doc.getElementById('lineupBody').textContent)
        && /Also Quiet/.test(doc.getElementById('lineupBody').textContent));

  const quiet = cards.find(c => c.dataset.gig === '901');
  const qtxt = quiet.textContent.replace(/\s+/g, ' ');
  check('a silent night says so rather than printing a zero',
        /Nobody available yet/.test(qtxt) && !/0 available/.test(qtxt), qtxt);
  check('and still names its open slots', /2 open slots/.test(qtxt), qtxt);
  /* 2026-11-22: this used to assert the OPPOSITE -- that a silent night
     offered no disclosure, because "do not offer a control that opens
     onto nothing". That was right while the body held only the available
     acts. It no longer can open onto nothing: the body now carries the
     chase list, or the sentence saying which kind of empty this is, and
     either way a way to add artists.
     And the old rule hid exactly the state the owner reported -- *"we
     need all these places a place for user to invite more artists"*. A
     venue with no approved preferred artists has an empty chase list on
     EVERY night, so gating the disclosure made every date on a new
     venue's board a dead row that named no action. */
  check('a silent night still opens, because there is something inside',
        !!quiet.querySelector('.lineup-gig-toggle'),
        'a silent night cannot be opened, so its invite door is unreachable');
  check('and its control names the action rather than the situation',
        /Add artists/.test(qtxt) && !/Waiting on artists/.test(qtxt), qtxt);
  check('it says there is nobody on the list to ask',
        /nobody on your list to ask/.test(qtxt), qtxt);

  /* Opened, it offers the door. The assertion that matters: the reported
     complaint was reachability, not wording. */
  w.gfLineup.toggleChase(901);
  w.gfLineup.toggleGig(901);
  const qOpen = [...doc.querySelectorAll('.lineup-gig')]
    .find(c => c.dataset.gig === '901');
  check('and opening it reveals a way to add artists',
        !!qOpen.querySelector('.lineup-find-artists'),
        qOpen.textContent.replace(/\s+/g, ' ').slice(0, 220));

  const busy = cards.find(c => c.dataset.gig === '900');
  check('the answered night still has its control',
        !!busy.querySelector('.lineup-gig-toggle'));

  /* The bar used to say "3 upcoming nights, 1 with acts available" --
     the gap between a board and the part of it with acts on it. It was
     removed on 2026-12-03 (see the note above), so what is pinned here
     is the DISTINCTION itself, which is now carried per night: the
     silent card says nobody is available on it, the busy one counts
     who is. That is the fact the bar was summarising, and it is still
     on screen. */
  /* The SUMMARY is gone; the button is not (2026-12-04 -- see the
     longer note at the first of these checks). The distinction the bar
     used to carry is per night now, which is what the check below
     pins. */
  check('the empty summary bar carries no counts',
        !/upcoming nights/i.test(doc.body.textContent)
        && !/with acts available/i.test(doc.body.textContent));
  /* Mounted from the builder: the bar renders to the top panel now, and
     the fact under test -- that an empty board still OFFERS Finalize,
     disabled with a reason, rather than hiding the control -- is a fact
     about `_finalizeBar`. */
  check('but the Finalize button is on screen, disabled',
        !!finalizeBar(w, doc).querySelector('button[disabled]'));
  check('and each night still says which kind of empty it is',
        /Nobody available yet/.test(qOpen.textContent)
        && /available/.test(busy.textContent),
        qOpen.textContent.replace(/\s+/g, ' ').slice(0, 160));
}

{
  // Every night silent: the hint must not tell the venue to click and pick.
  const silent = { venue_id: 900, mode: 'venue_books', gig_count: 1, gigs: [
    { gig_id: 901, date: '2099-06-08', start_time: '20:00',
      title: 'Quiet Night', is_multi_slot: true, open_slots: 2,
      available: [] },
  ] };
  const { w, doc } = build(silent, NO_PICKS);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();
  const txt = doc.getElementById('lineupBody').textContent.replace(/\s+/g, ' ');
  check('the board still lists the night', /Quiet Night/.test(txt), txt.slice(0, 160));
  check('and does not tell the venue to pick from nobody',
        !/Click a night to see who/.test(txt), txt.slice(0, 200));
  check('it says what it is waiting on',
        /Nobody has marked themselves available yet/.test(txt), txt.slice(0, 200));
}

{
  // The genuinely empty board -- no dates at all -- is a different sentence.
  const none = { venue_id: 900, mode: 'venue_books', gig_count: 0, gigs: [] };
  const { w, doc } = build(none, NO_PICKS);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();
  const txt = doc.getElementById('lineupBody').textContent;
  check('no dates at all reads as no dates, not as nobody available',
        /No upcoming dates on your calendar/.test(txt), txt.slice(0, 200));
}

console.log('\n— the slot is chosen on the row, never from an error —');
{
  /* 2026-11-21, the owner: *"clicking pick button, user needs which slot
     option"*, then *"just add the same slot pulldown we use on the gig modal
     now, keep it consistent"*.
     The old path POSTed with no slot, caught `vl.pick`'s 409 and tried to
     ask from the error. It could never work: `apiPostSafe` throws
     `new Error(message)` and drops the structured detail, so the slots
     array never arrived and the venue read the refusal as a dead end. */
  const { w, calls, doc } = build(AVAIL, NO_PICKS);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();
  openNight(w, doc, 900);

  /* One matching slot on a night that HAS several. 2026-12-03, the
     owner: *"each artist though should have the pulldown and 'Pick'
     button ... but only slot 1 should show up in pulldown"*. A bare
     button here never said WHICH slot it was about, which is the whole
     reason it reads as no control at all, so the one-option dropdown
     names it. The slot still reaches the POST -- that is the contract
     this check has always been about. */
  const oneSel = doc.getElementById('lineupSlot_900_310');
  check('one matching slot on a multi-slot night still gets a pulldown',
        !!oneSel);
  check('with exactly the open slot in it',
        oneSel && oneSel.options.length === 1
        && oneSel.options[0].value === '951',
        oneSel ? [...oneSel.options].map(o => o.value).join(',') : 'none');
  check('named, which the bare button never was',
        oneSel && /Slot 2/.test(oneSel.options[0].textContent),
        oneSel && oneSel.options[0].textContent);
  const one = [...doc.querySelectorAll('.lineup-pick-btn')]
    .find(b => b.dataset.artist === '310');
  check('a single-slot act still gets a Pick', one && one.textContent === 'Pick');
  one.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  await sleep(); await sleep();
  check('the POST carries that slot, so the 409 never fires',
        calls.post.length === 1 && calls.post[0].body.slot_id === 951,
        JSON.stringify(calls.post));

  // Two matching slots -> the dropdown.
  const { w: w2, calls: c2, doc: d2 } = build(AVAIL, NO_PICKS);
  w2.gfLineup.init();
  await w2.gfLineup.load();
  await sleep();
  openNight(w2, d2, 900);
  const sel = d2.getElementById('lineupSlot_900_311');
  check('a multi-slot act gets the pulldown', !!sel);
  check('with one option per matching slot',
        sel && sel.options.length === 2, sel && sel.options.length);
  check('naming the slot and its time',
        /Slot 1/.test(sel.options[0].textContent)
        && /8:00 PM/.test(sel.options[0].textContent),
        sel.options[0].textContent);

  const two = [...d2.querySelectorAll('.lineup-pick-btn')]
    .find(b => b.dataset.artist === '311');
  check('its Pick has no hardcoded slot', !two.dataset.slot);
  // The venue chooses the SECOND one -- the default would pass by accident.
  sel.value = '951';
  two.dispatchEvent(new w2.MouseEvent('click', { bubbles: true }));
  await sleep(); await sleep();
  check('the POST carries what the venue chose, not the first option',
        c2.post.length === 1 && c2.post[0].body.slot_id === 951,
        JSON.stringify(c2.post));

  check('nothing used window.prompt', c2.prompt === undefined);
}

{
  // An act matching NO open slot: say so rather than offer a Pick the
  // server would refuse. Same sentence as the gig modal's.
  const { w, doc } = build(AVAIL, NO_PICKS);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();
  openNight(w, doc, 900);
  const row = [...doc.querySelectorAll('.lineup-act')]
    .find(r => r.dataset.artist === '312');
  check('an act with no matching slot is told so, not offered a Pick',
        /Already Booked/.test(row.textContent), row.textContent.trim());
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
  /* The instruction line is gone (2026-12-03, the owner: *"lose this
     text line 'Click a night to see who is available, and pick one.',
     no need"*). What it was really guarding is that a closed row is
     discoverable AS a control, and the two assertions above -- a real
     `<button>` with `aria-expanded` that flips -- say that better than
     a sentence did. */
  check('the instruction line is gone',
        !/Click a night to see who is available/.test(
          doc.getElementById('lineupBody').textContent));
  check('and the row is still discoverable as a control',
        doc.querySelector('.lineup-gig-toggle').tagName === 'BUTTON');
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
  /* No YEAR since 2026-12-05 -- `gfLineupRow.fmtDay` is now the one
     date speller for this board and the four summary panels, and the
     owner asked for *"Fri, Dec 4"*. These screens only ever list
     upcoming nights, so the year was the one part carrying no
     information and the part costing the most column width. */
  check('it names each date', txt.includes('Jun 1')
        && txt.includes('Jun 8'), txt);
  check('it gives the count', /2 acts/.test(txt));
  check('it says this cannot be undone', /cannot be un-sent/i.test(txt));

  // Declining the confirm must send nothing.
  calls.confirmAnswer = false;
  await w.gfLineup._state && null;
  finalizeBtn(w, doc)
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
  /* THE BOARD PLUS THE BAR (2026-12-04). `_finalizeBar` and
     `_draftStrip` render into the two panels at the top of the calendar
     now, not into `#lineupBody` -- the owner: *"then, we can lose the
     banners under Gig Line-Up all together"*. Both are still produced by
     these same two functions and nothing about their output changed, so
     the checks below are pinned against what they RENDER rather than
     against where it is mounted. Reading the board alone turned fourteen
     true checks red about a move that broke nothing. */
  const html = doc.getElementById('lineupBody').innerHTML
    + w.gfLineup._finalizeBar()
    + w.gfLineup._draftStrip((w.gfLineup._state.avail || {}).gigs || []);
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
  finalizeBtn(w, doc)
     .dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  await sleep(); await sleep();
  check('nothing was sent',
        !calls.post.some(c => c.url.includes('finalize')));
  check('and the venue is told why',
        /draft/i.test(calls.alert || ''), calls.alert);
}

console.log('\n— both send paths say what happens to the unpicked nights —');
{
  /* 2026-11-30, the owner: *"what happens to gigs that dont have an
     artist selected? do they go live and any artist can book? dont think
     so as this user curates own calendar. i would like these two paths to
     tell user exactly what happens when pushing"*.

     The answer is that nothing happens to them, and the reason this is
     worth a test rather than a sentence is the direction the old silence
     ran: a venue that assumes pressing Finalize publishes the rest of its
     calendar to whoever books first will not press it. Three nights on the
     board, one picked, so the other two are the subject. */
  const N3 = { venue_id: 900, mode: 'venue_books', from: '2099-05-31',
               to: '2100-07-05', gig_count: 3, artist_count: 3,
               gigs: [GIG,
                      Object.assign({}, GIG, { gig_id: 902,
                                               date: '2099-06-15' }),
                      Object.assign({}, GIG, { gig_id: 903,
                                               date: '2099-06-22' })] };
  const picks = {
    venue_id: 900, gig_count: 1, pick_count: 1, draft_gig_count: 0,
    gigs: [{ gig_id: 900, date: '2099-06-01', is_draft: false,
             picks: [{ artist_id: 310, artist_name: 'Headline Act' }] }],
  };
  const { w, doc } = build(N3, picks);
  w.gfLineup.init();
  await w.gfLineup.load();
  await sleep();

  /* THE BOARD PLUS THE BAR (2026-12-04). `_finalizeBar` and
     `_draftStrip` render into the two panels at the top of the calendar
     now, not into `#lineupBody` -- the owner: *"then, we can lose the
     banners under Gig Line-Up all together"*. Both are still produced by
     these same two functions and nothing about their output changed, so
     the checks below are pinned against what they RENDER rather than
     against where it is mounted. Reading the board alone turned fourteen
     true checks red about a move that broke nothing. */
  const html = doc.getElementById('lineupBody').innerHTML
    + w.gfLineup._finalizeBar()
    + w.gfLineup._draftStrip((w.gfLineup._state.avail || {}).gigs || []);
  check('the bar counts the nights nobody is picked for',
        /2 nights with nobody picked/.test(html), html.slice(0, 900));
  check('and says they are not opened up to other artists',
        /not opened up for other artists to book/.test(html));

  const txt = w.gfLineup._confirmText();
  check('the confirmation says it too, at the moment of the press',
        /2 nights with nobody picked/.test(txt), txt);

  /* The hover the owner asked for, on the button itself. Mounted
     through `finalizeBtn`, since the bar left the section on 2026-12-04
     -- see that helper. */
  const fin = finalizeBtn(w, doc);
  check('Finalize Calendar carries a hover',
        fin && fin.getAttribute('title'), fin && fin.outerHTML);
  check('and the hover is the shared constant, not a typed copy',
        fin.getAttribute('title') === w.gfLineupRow.TEXT.finalizeTitle);
  check('which says the unpicked nights are left alone',
        /left alone/.test(fin.getAttribute('title')));

  /* The per-night button lives INSIDE the card's disclosure, in
     `_actionRow` since 2026-12-05 -- it moved out of `_sendNightBar` to
     join Search For New Artists and My Artists on one line at the
     bottom of the night. Read off the exported builder rather than the
     rendered board: expanding a card here would be testing the
     accordion, not the hover. */
  const bar = w.gfLineup._actionRow(
    { gig_id: 900, is_draft: false },
    [{ artist_id: 310, artist_name: 'Headline Act' }]);
  const T = w.gfLineupRow.TEXT;
  /* Parsed, not substring-matched: `_esc` entity-encodes the quotes and
     the dash, so comparing raw strings would pass on a bar with no title
     at all as readily as it fails on a real one. */
  const host = doc.createElement('div');
  host.innerHTML = bar;
  const night = host.querySelector('.lineup-send-night');
  check('the per-night Send Offer carries one as well',
        night && night.getAttribute('title'), bar);
  check('also from the constant, not a typed copy',
        night.getAttribute('title') === T.sendNightTitle,
        night.getAttribute('title'));
  check('and it says the night is not opened up either',
        /not opened up for other artists to book/.test(T.sendNightTitle));
  /* THE SENTENCE IS THE TOOLTIP NOW, NOT A LINE ON THE CARD
     (2026-12-05, the owner: *"This text should be removed and put as
     the hover text for 'Send Offer For this NIght'"*). It was printed
     beside this button on every expanded night, which is a paragraph
     the venue re-reads once per date on its calendar. */
  check('and the privacy line is no longer printed beside it',
        !host.textContent.includes('Picking is private'),
        host.textContent);
  check('a draft night offers no send button to hover at all',
        !w.gfLineup._actionRow({ gig_id: 900, is_draft: true },
                               [{ artist_id: 310 }])
           .includes('lineup-send-night'));
  /* BUT THE OTHER TWO ARE THERE WHATEVER THE NIGHT'S STATE -- the
     owner's *"A gig with no picked artists ... doesn't have the Search
     For New Artists and My Artists buttons like the others, they
     probably should for consistency."* With no pick there is nothing to
     send, and that is the only one of the three that goes. */
  const none = w.gfLineup._actionRow({ gig_id: 900, is_draft: false }, []);
  check('an unpicked night still offers both artist doors',
        none.includes('lineup-find-artists')
        && none.includes('lineup-manage-roster'), none);
  check('and offers no send, since nobody is chosen',
        !none.includes('lineup-send-night'), none);
  /* THEY LOOK LIKE BUTTONS (*"should be made into buttons similar to
     the buttons at the top of the calendar page, not as big though,
     keep the smaller font, this way user knows these are buttons"*).
     They were `background:transparent;border:0;padding:0` -- a link.
     Pinned as the RULE, not the literals: a tinted fill and a real
     edge, at a smaller size than `.vas-btn`'s 0.78rem. */
  const h2 = doc.createElement('div');
  h2.innerHTML = none;
  ['lineup-find-artists', 'lineup-manage-roster'].forEach((cls) => {
    const b = h2.querySelector('.' + cls);
    const st = (b && b.getAttribute('style')) || '';
    check(cls + ' is painted as a button',
          /background:rgba\(/.test(st) && /border:1px solid rgba\(/.test(st)
          && !/border:0/.test(st), st);
    check(cls + ' keeps the smaller font', /font-size:0\.74rem/.test(st), st);
  });
}

console.log('\n— the unpicked sentence degrades instead of saying "undefined" —');
{
  /* Built by CONCATENATION around a number, which is the one shape where
     a stale copy of `gf-lineup-row.js` beside a fresh `venue-lineup.js`
     puts the literal word "undefined" next to a real count of real
     nights. `the_dialogs_work_against_the_real_modal_layer.js` makes the
     same check for the row labels. */
  const { w } = build(AVAIL, NO_PICKS);
  delete w.gfLineupRow.TEXT.unpickedNoteTail;
  const out = w.gfLineupRow.unpickedNote(2);
  check('it still names the count', /^2 nights with nobody picked/.test(out));
  check('and says nothing about undefined', !/undefined/.test(out), out);
  check('nothing to say for zero', w.gfLineupRow.unpickedNote(0) === '');
  check('nor for a negative, which a half-loaded board can produce',
        w.gfLineupRow.unpickedNote(-3) === '');
  check('one night reads in the singular',
        /^1 night with nobody picked is /.test(w.gfLineupRow.unpickedNote(1)));

  /* And a row module too old to HAVE the function is not a TypeError that
     takes the Finalize bar down with it. A missing constant degrades; a
     missing function would not, which is the one failure worse than the
     silence this sentence exists to end. */
  const { w: w2, doc: d2 } = build(AVAIL, {
    venue_id: 900, gig_count: 1, pick_count: 1, draft_gig_count: 0,
    gigs: [{ gig_id: 900, date: '2099-06-01', is_draft: false,
             picks: [{ artist_id: 310, artist_name: 'Headline Act' }] }] });
  delete w2.gfLineupRow.unpickedNote;
  w2.gfLineup.init();
  await w2.gfLineup.load();
  await sleep();
  /* Mounted from the builder -- the bar is not in the board any more.
     The point of this block is that a MISSING `unpickedNote` does not
     take the bar down with it, and that is a fact about `_finalizeBar`,
     so reading it straight from there is if anything the sharper test. */
  const bar = finalizeBar(w2, d2);
  check('the bar still renders without the function', !!bar,
        String(w2.gfLineup._finalizeBar()).slice(0, 300));
  check('and still carries its button',
        !!d2.getElementById('lineupFinalizeBtn'));
  check('the confirmation still builds',
        typeof w2.gfLineup._confirmText() === 'string');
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
  /* AND NO YEAR (2026-12-05, the owner: *"make the dates on all buttons
     look like 'Fri, Dec 4'"*). Pinned as an ABSENCE as well as a
     presence: the four panels' date column is a fixed width in
     `venue-banners.css`, and two of them carrying a year made that
     column a different size in two places, which is the alignment the
     shared grid exists for. */
  check('Jan 1 renders as Jan 1',
        w.gfLineup._fmtDate('2099-01-01').includes('Jan 1'),
        w.gfLineup._fmtDate('2099-01-01'));
  check('and carries no year',
        !/2099/.test(w.gfLineup._fmtDate('2099-01-01')),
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
  /* NO TAB ANY MORE (2026-12-04). The board is a collapsible section at
     the top of the Calendar page -- the owner: *"the tab 'Gig Line-Up'
     can move to the top of the Calendar page, where 'Search Artists'
     section is currently. Have an arrow next to it just like Search
     Artists have now."* So the pane is `#lineupSectionBody` and the
     reveal targets `#lineupSection`.

     The four checks below are the same four properties, repointed: the
     board has a home, it has a render host, it starts hidden, and what
     reveals it is still `booking_mode`. */
  check('the section exists', page.includes('id="lineupSection"'));
  check('with the host the module renders into',
        page.includes('id="lineupBody"'));
  check('and a disclosure to open it, arrow and all',
        page.includes('id="toggleLineupSection"')
        && page.includes('id="lineupToggleIcon"'));
  check('the section starts hidden, since most venues have nothing to pick',
        /id="lineupSection"[\s\S]{0,160}?display:\s*none/.test(page));
  check('and its body starts collapsed',
        /id="lineupSectionBody"[^>]*display:\s*none/.test(page));
  check('the old tab is gone, not merely hidden',
        !page.includes('id="lineup-tab"')
        && !page.includes('id="lineupTabBtn"'));
  const init = fs.readFileSync(
    path.join(ROOT, 'app/static/js/venue-create-gigs-init.js'), 'utf8');
  check('the section is revealed off booking_mode',
        init.includes('lineupSection') && init.includes('_vbooks'));
  /* And the delegated click handler has somewhere to hang. This is the
     check that would have caught the whole board going inert: the one
     listener every control runs through was attached to `#lineup-tab`,
     and when that element stopped existing the guarded lookup quietly
     attached nothing -- reported as *"clicking doesn't do anything"* on
     one button. */
  const vl = fs.readFileSync(
    path.join(ROOT, 'app/static/js/venue-lineup.js'), 'utf8');
  check('the module delegates clicks from a container that EXISTS',
        /_el\('lineupSection'\)/.test(vl)
        && page.includes('id="lineupSection"'));
  check('and says so loudly if it ever finds none',
        /no container to delegate clicks from/.test(vl),
        'a silent no-op here reads as a dead button');
  /* `tabName === 'lineup'` survives as the ADDRESS: old `?tab=lineup`
     links (in mail already sent, and in the Picked-nights banner) now
     resolve to "open the Calendar and expand the section" rather than
     bailing on an unknown tab. */
  check('the lineup address still resolves somewhere',
        /tabName === 'lineup'/.test(init)
        && /gfOpenLineupSection/.test(init));
  // The cache-buster IS the deploy (CLAUDE.md): a fix to the init file
  // is not live until the page's ?v= moves.
  const m = page.match(/venue-create-gigs-init\.js\?v=(\d+)/);
  check('the init file\'s cache-buster is past the version that lacked this',
        m && parseInt(m[1], 10) >= 21, m && m[0]);
}

console.log(failures ? `\n${failures} FAILED` : '\nall ok');
process.exit(failures ? 1 : 0);

})();
