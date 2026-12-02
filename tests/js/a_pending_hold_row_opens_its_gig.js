/**
 * Every line in the Pending Hold banner opens that night's gig modal.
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

  console.log(failures ? '\n' + failures + ' FAILING' : '\nall ok');
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.log('THREW: ' + (e && e.stack || e)); process.exit(1); });
