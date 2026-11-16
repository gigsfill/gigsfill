/* The payout gate on the artist Book button, against a real DOM.
 *
 * 2026-11-15. This gate silently swallowed every Book click for an artist
 * whose payout account and W-9 were both complete: the flags it reads are
 * set by fetches that a page-load race skipped, it hides the gig modal, and
 * the onboarding checklist it then calls renders NOTHING when the server
 * says setup is complete. The artist was left on the calendar with no
 * explanation and never reached the lineup picker.
 *
 * Run: node tests/js/artist_payout_gate_dom.js   (needs jsdom)
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');
const SRC = path.resolve(__dirname, '../../app/static/js/artist-stripe-payment.js');

let failed = 0;
const ok = (name, cond, extra) => {
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});

function boot({ connectReady, w9Ready, checklistRenders }) {
  const dom = new JSDOM(
    `<div class="modal-overlay" id="modalOverlay">gig modal</div>
     <div id="artistConnectComplete" style="display:none"></div>`,
    { url: 'http://x/app/artist-book-gigs.html?artist_id=1',
      runScripts: 'dangerously' });
  const win = dom.window;
  win._artistConnectReady = connectReady;
  win._artistW9Ready = w9Ready;
  // Stand-ins for the two globals the gate reaches for.
  win.shown = [];
  win.showStyledModal = (title, body, buttons) => {
    win.shown.push({ title, body, buttons });
  };
  win.goToPaymentSettings = () => { win.wentToPayments = true; };
  win.showOnboardingChecklist = () => {
    win.checklistCalled = true;
    // The real one renders nothing when the server says all_complete.
    if (!checklistRenders) return;
    const o = win.document.createElement('div');
    o.id = 'onboardingOverlay';
    win.document.body.appendChild(o);
  };
  const tag = win.document.createElement('script');
  tag.textContent = fs.readFileSync(SRC, 'utf8');
  win.document.body.appendChild(tag);
  return win;
}
const wait = (ms) => new Promise(r => setTimeout(r, ms));

(async () => {
  // 1. A set-up artist is let through, and nothing is touched on the way.
  let w = boot({ connectReady: true, w9Ready: true });
  ok('a ready artist passes the gate',
     w.checkArtistPaymentMethod() === true);
  ok('a ready artist keeps the gig modal open',
     !w.document.getElementById('modalOverlay').classList.contains('hidden'));
  await wait(1100);
  ok('a ready artist is shown nothing', w.shown.length === 0);

  // 2. The reported bug: blocked, checklist renders nothing -> must explain.
  w = boot({ connectReady: false, w9Ready: false, checklistRenders: false });
  ok('an unready artist is blocked', w.checkArtistPaymentMethod() === false);
  ok('the checklist is still offered first', w.checklistCalled === true);
  await wait(1100);
  ok('a silent block is impossible now', w.shown.length === 1,
     JSON.stringify(w.shown.map(s => s.title)));
  // 2026-11-16: this used to assert the dialog named BOTH the payout account
  // and the W-9. The W-9 left this gate that day -- it is per-venue now
  // (venue_tax_settings.require_w9, warned about in runBookingPrecheck), and
  // demanding it here blocked every artist at every venue. The payout
  // account is the only thing this gate still speaks for. The test was
  // skipping at the time for want of jsdom, which is why it went stale.
  ok('it names the payout account',
     /payout account/.test(w.shown[0].body), w.shown[0] && w.shown[0].body);
  ok('it does not ask for a W-9 any more',
     !/W-9/.test(w.shown[0].body), w.shown[0] && w.shown[0].body);
  ok('the copy matches the one place it sends them',
     /It lives in the Payments tab/.test(w.shown[0].body),
     w.shown[0] && w.shown[0].body);
  const openBtn = (w.shown[0].buttons || []).find(b => /Payments/.test(b.text));
  ok('it offers a way to fix it', !!openBtn);
  openBtn.onClick();
  ok('that button opens the Payments tab', w.wentToPayments === true);

  // 3. When the checklist DOES render, this must stay quiet -- one surface.
  w = boot({ connectReady: false, w9Ready: false, checklistRenders: true });
  w.checkArtistPaymentMethod();
  await wait(1100);
  ok('no second dialog when the checklist is up', w.shown.length === 0,
     JSON.stringify(w.shown.map(s => s.title)));

  // 4. Payout done, no W-9 -> the gate has nothing to say. Before 2026-11-16
  //    this was "only the W-9 missing, so name only that"; now a missing
  //    W-9 is the venue's business and is raised at booking, per venue, by
  //    runBookingPrecheck. This gate must let them straight through.
  w = boot({ connectReady: true, w9Ready: false, checklistRenders: false });
  ok('a W-9-less artist with a payout account passes the gate',
     w.checkArtistPaymentMethod() === true);
  await wait(1100);
  ok('and is shown nothing by this gate', w.shown.length === 0,
     JSON.stringify(w.shown.map(s => s.title)));

  // 5. Flags never loaded (the race this file was written for). The gate
  //    falls back to the DOM, and the answer now turns entirely on what it
  //    finds there, since the payout account is the only thing left to ask
  //    about. Both directions, because getting either wrong is the original
  //    bug: block with no explanation, or let a payout-less artist book.
  w = boot({ connectReady: undefined, w9Ready: undefined,
             checklistRenders: false });
  w.document.getElementById('artistConnectComplete').style.display = 'block';
  ok('the DOM fallback credits a connected payout account',
     w.checkArtistPaymentMethod() === true);
  await wait(1100);
  ok('and says nothing, having nothing to say', w.shown.length === 0,
     JSON.stringify(w.shown.map(s => s.title)));

  w = boot({ connectReady: undefined, w9Ready: undefined,
             checklistRenders: false });            // element stays hidden
  ok('unloaded flags with no DOM evidence still block',
     w.checkArtistPaymentMethod() === false);
  await wait(1100);
  ok('and that block is explained, not silent', w.shown.length === 1,
     JSON.stringify(w.shown.map(s => s.title)));
  ok('the explanation is about the payout account',
     /payout account/.test(w.shown[0].body), w.shown[0] && w.shown[0].body);
})();
