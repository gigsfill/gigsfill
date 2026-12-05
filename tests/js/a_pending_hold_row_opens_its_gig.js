/**
 * Every line in the Pending Offers banner opens that night's gig modal.
 *
 * (The banner was labelled PENDING HOLDS when this file was written and
 * is labelled PENDING OFFERS now -- 2026-12-02, the owner. The filename
 * keeps the old word for the same reason the element id and the feed URL
 * do: it is the address `tests/test_the_two_banners_line_up.py` and the
 * commit history point at, not the label.)
 *
 * 2026-12-02, the owner: *"the banner '1 Pending Hold', let's make each
 * line that is displayed clickable, it should open up the gig bubble for
 * that gig so the user can change it easily."*
 *
 * Driven against the REAL app/static/js/venue-hold-offers-banner.js, so
 * the module under test is the module that ships. There is no layout
 * engine here, so this says nothing about how the rows LOOK -- it checks
 * what a press does, which is the part that can actually be wrong.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-hold-offers-banner.js'), 'utf8');
/* The shared row rules, loaded the way the page loads them: a real
   <script> before every panel script. This banner reads three things
   from it -- `timeSpan` for the night's hours, `PANEL_ACCENT` for its
   chrome and `fmtDay` for the date -- so a window without it exercises
   three degraded fallbacks instead of the page. */
const ROWSRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-lineup-row.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}

function offer(over) {
  return Object.assign({
    gig_id: 783, venue_id: 21, gig_date: '2026-12-05',
    gig_title: 'No Draft Gig', hold_status: 'active',
    recurring_group_id: null, queued_count: 0,
    booked_slot_count: 0, total_slot_count: 1, open_slot_count: 1,
    /* The night's SPAN, which this feed has carried since 2026-12-05 --
       `services/gig_span.py` resolves it in SQL because this payload is
       one row per held gig across every venue a user manages and
       hydrates no slots. */
    span_start: '19:00', span_end: '23:00',
    current_offer: { artist_name: 'Test Artist New', hours_remaining: 15 },
  }, over || {});
}

async function build(offers) {
  const dom = new JSDOM(
    '<!doctype html><html><body><div id="venueHoldOffersBanner"></div>'
    + '</body></html>',
    { url: 'http://localhost/app/venue-create-gigs.html?venue_id=21',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  const opened = [];
  w.openGigById = (id) => { opened.push(id); };
  w.scrollTo = () => {};
  w.fetch = () => Promise.resolve({
    ok: true, status: 200,
    json: () => Promise.resolve({ offers: offers }) });
  w.eval(ROWSRC);
  w.eval(SRC);
  if (w.refreshVenueHoldOffersBanner) await w.refreshVenueHoldOffersBanner();
  await new Promise(r => setTimeout(r, 30));
  return { w, opened, dom };
}

function click(w, el) {
  el.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
}

(async () => {
  console.log('\n--- a plain pending row ---');
  {
    const { w, opened, dom } = await build([offer()]);
    const rows = w.document.querySelectorAll('#venueHoldOffersBanner .vb-row');
    check('the row rendered', rows.length === 1, 'got ' + rows.length);
    const row = rows[0];
    check('it carries its gig id', row.getAttribute('data-gig') === '783',
          JSON.stringify(row.getAttribute('data-gig')));
    check('it announces itself as pressable',
          row.getAttribute('role') === 'button'
          && row.getAttribute('tabindex') === '0');
    check('it names the night for a screen reader',
          /Open the gig/.test(row.getAttribute('aria-label') || ''),
          JSON.stringify(row.getAttribute('aria-label')));
    check('it shows a pointer', /cursor:\s*pointer/.test(
          row.getAttribute('style') || ''), row.getAttribute('style'));

    click(w, row);
    check('pressing it opens THAT gig', opened.length === 1 && opened[0] === 783,
          JSON.stringify(opened));

    // A press on the text inside must still open it -- that is where a
    // real press usually lands.
    opened.length = 0;
    click(w, row.querySelector('.vb-date'));
    check('pressing the date inside opens it too',
          opened.length === 1 && opened[0] === 783, JSON.stringify(opened));

    opened.length = 0;
    row.dispatchEvent(new w.KeyboardEvent('keydown',
      { key: 'Enter', bubbles: true }));
    check('Enter opens it', opened.length === 1 && opened[0] === 783,
          JSON.stringify(opened));
    dom.window.close();
  }

  console.log('\n--- an exhausted row, which carries its own buttons ---');
  {
    const { w, opened, dom } = await build([offer({
      hold_status: 'exhausted', current_offer: null,
      declined_artists: [{ artist_id: 9, artist_name: 'Someone' }] })]);
    const row = w.document.querySelector('#venueHoldOffersBanner .vb-row');
    check('the exhausted row still opens its gig',
          row && row.getAttribute('data-gig') === '783');

    const btns = row.querySelectorAll('button');
    check('it has its two actions', btns.length === 2, 'got ' + btns.length);

    /* THE POINT OF THE FILTER. `Open to All` opens the remaining slots
       to every artist in radius -- it must NOT also open the gig modal
       behind it. Its own handler asks for confirmation and this press
       answers no, so nothing but the row handler could reach
       `openGigById`.

       `Cancel Gig/Slots` is deliberately NOT asserted the same way: it
       has called `window.openGigById` itself since Jun 2026 -- that IS
       its behaviour, routing the venue into the Edit Gig modal to
       choose between the slots and the night. Lumping the two together
       is what the first draft of this test did, and it reported the
       Cancel button's own correct behaviour as a leak from the row. */
    opened.length = 0;
    w.showConfirm = (t, b, onYes, onNo) => { if (onNo) onNo(); };
    click(w, row.querySelector('.vhob-open'));
    await new Promise(r => setTimeout(r, 10));
    check('pressing Open to All does NOT open the gig modal too',
          opened.length === 0,
          'the row handler fired ' + opened.length + ' time(s) as well');

    opened.length = 0;
    click(w, row.querySelector('.vhob-cancel'));
    await new Promise(r => setTimeout(r, 10));
    check('Cancel Gig/Slots still routes to the Edit Gig modal itself',
          opened.length === 1 && opened[0] === 783, JSON.stringify(opened));
    dom.window.close();
  }

  console.log('\n--- several nights ---');
  {
    const { w, opened, dom } = await build([
      offer({ gig_id: 783, gig_date: '2026-12-05' }),
      offer({ gig_id: 791, gig_date: '2026-12-06' }),
    ]);
    const rows = w.document.querySelectorAll('#venueHoldOffersBanner .vb-row');
    check('both rows rendered', rows.length === 2, 'got ' + rows.length);
    click(w, rows[1]);
    check('each row opens its OWN gig, not the first',
          opened.length === 1 && opened[0] === 791, JSON.stringify(opened));
    dom.window.close();
  }

  console.log('\n--- the calendar script is missing ---');
  {
    const { w, dom } = await build([offer()]);
    w.openGigById = undefined;
    const warned = [];
    w.console.warn = (m) => warned.push(String(m));
    let threw = false;
    try { click(w, w.document.querySelector('.vb-row')); }
    catch (e) { threw = true; }
    check('a press without the opener does not throw', !threw);
    /* ASSERT THE WARNING, not just the absence of a throw: the call is
       wrapped in try/catch anyway, so deleting the guard entirely still
       passes a throw-only check -- which a mutant proved. The guard
       exists to say WHY nothing happened, in a console somebody will
       read, instead of a bare TypeError. */
    check('it says plainly why nothing opened',
          warned.some(m => /openGigById/.test(m)),
          JSON.stringify(warned));
    dom.window.close();
  }

  console.log('\n--- the heading the venue actually reads ---');
  {
    /* 2026-12-02, the owner: *"venue calendar, banner say PENDING HOLDS,
       change to PENDING OFFERS"*. Rendered, not grepped: a source-text
       check on a label is the shape that once looked like coverage over
       a helper that had never run. */
    const { w, dom } = await build([offer()]);
    const head = w.document.querySelector(
      '#venueHoldOffersBanner .vb-head-label');
    const txt = (head && head.textContent || '').trim();
    check('the heading is on screen', !!head, txt);
    /* TITLE CASE since 2026-12-05, and `.vb-head-label` no longer
       uppercases it: it was the one heading in a row of four that
       SHOUTED, while the other three read like sentences ("1 Date Ready
       To Finalize -- Nothing Has Gone Out Yet"). The count stays INSIDE
       this element -- it is rendered as the big number every panel's
       headline opens with, in a nested span -- so what a venue reads is
       still one string and this still reads it. */
    check('it says Pending Offer', /^1 Pending Offer$/.test(txt), txt);
    check('and no longer says hold', !/hold/i.test(txt), txt);
    dom.window.close();
  }
  {
    const { w, dom } = await build([offer(), offer({ gig_id: 791 })]);
    const txt = (w.document.querySelector(
      '#venueHoldOffersBanner .vb-head-label').textContent || '').trim();
    check('two of them pluralises', /^2 Pending Offers$/.test(txt), txt);
    dom.window.close();
  }
  {
    /* The OTHER arm. A mutant changing only the plain count leaves the
       wording depending on whether anything is exhausted, which reads
       correctly most of the time -- the hardest kind of copy bug to
       notice. */
    const { w, dom } = await build([offer({
      hold_status: 'exhausted', current_offer: null,
      needs_action: true, queued_count: 0, open_slot_count: 1 })]);
    const txt = (w.document.querySelector(
      '#venueHoldOffersBanner .vb-head-label').textContent || '').trim();
    check('the needs-your-call arm says offer too',
          /Pending Offer\b/.test(txt) && !/hold/i.test(txt), txt);
    check('and still says what wants a decision',
          /Your Call/.test(txt), txt);
    dom.window.close();
  }

  console.log('\n--- it reads like the other three panels ---');
  {
    /* 2026-12-05, the owner: *"Pending Offers button, make this look
       exactly like the other buttons like 'Ready to Finalize' button.
       don't need the first line 'Recurring series - Fri, Dec 4 -> Fri,
       Dec 4 (1 of 1 date in rotation - 0/2 slots booked)', instead just
       have the same info as Ready to Finalize 'Sat, Dec 5  7:00 PM -
       9:00PM  Test Artist New (2 hours left)'."*

       There is no layout engine here, so none of this measures the look.
       What it reads is the structure that WAS the difference: a series
       wrapper standing for several nights, a solid card, an uppercase
       label and no time column at all. */
    const { w, dom } = await build([
      offer({ gig_id: 801, gig_date: '2026-12-04',
              recurring_group_id: 'rg-1' }),
      offer({ gig_id: 802, gig_date: '2026-12-11',
              recurring_group_id: 'rg-1' })]);
    const b = w.document.getElementById('venueHoldOffersBanner');
    const rows = b.querySelectorAll('.vb-row');
    /* FLAT. Both nights of the "series" are rows; neither is hidden
       behind a toggle that says "1 of 2 dates in rotation". */
    check('a recurring series is two plain rows, not a wrapper',
          rows.length === 2, 'got ' + rows.length);
    check('and nothing says Recurring series any more',
          !/Recurring series/i.test(b.textContent), b.textContent.slice(0, 200));
    check('no expand toggle survives',
          !b.querySelector('.vhob-toggle'));
    /* Each night still opens its own gig -- the wrapper was the only
       thing that could not. */
    check('each row carries its own gig id',
          rows[0].getAttribute('data-gig') === '801'
          && rows[1].getAttribute('data-gig') === '802',
          [rows[0].getAttribute('data-gig'),
           rows[1].getAttribute('data-gig')].join(','));

    /* THE READY TO FINALIZE ROW SHAPE: date | span | who. The date and
       time cells are the shared fixed-width tracks from
       `venue-banners.css`, which is what lines all four panels up. */
    check('the date reads like the others, with no year',
          (rows[0].querySelector('.vb-date') || {}).textContent === 'Fri, Dec 4',
          (rows[0].querySelector('.vb-date') || {}).textContent);
    check('the full span is its own cell',
          (rows[0].querySelector('.vb-time') || {}).textContent
            === '7:00 PM \u2013 11:00 PM',
          (rows[0].querySelector('.vb-time') || {}).textContent);
    check('and the act and its clock follow',
          /Test Artist New/.test(rows[0].textContent)
          && /15 hours left/.test(rows[0].textContent),
          rows[0].textContent.replace(/\s+/g, ' ').trim());

    /* THE CARD. Dashed and tinted like the other three, in the shared
       accent, with an explanatory line under the headline -- which this
       panel had none of. */
    const card = b.querySelector('.vb-card');
    const cst = card.getAttribute('style') || '';
    check('the card is dashed, like the other three',
          /border:\s*1px dashed/.test(cst), cst);
    check('in the shared panel accent, not its own cyan',
          cst.includes(w.gfLineupRow.PANEL_ACCENT)
          && !/6,\s*182,\s*212/.test(cst), cst);
    check('the padlock is gone',
          !b.textContent.includes('\u{1F512}'), b.textContent.slice(0, 80));
    check('and it says what an offer does and does not do',
          /not booked until an act accepts/.test(b.textContent),
          b.textContent.slice(0, 400));
    dom.window.close();
  }

  console.log(failures ? '\n' + failures + ' FAILING' : '\nall ok');
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.log('THREW: ' + (e && e.stack || e)); process.exit(1); });
