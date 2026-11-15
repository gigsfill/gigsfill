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
  ok('it names BOTH missing steps',
     /payout account/.test(w.shown[0].body) && /W-9/.test(w.shown[0].body),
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

  // 4. Only the W-9 missing -> say only that.
  w = boot({ connectReady: true, w9Ready: false, checklistRenders: false });
  w.checkArtistPaymentMethod();
  await wait(1100);
  ok('one missing step is named alone',
     w.shown.length === 1 && /W-9/.test(w.shown[0].body) &&
     !/payout account/.test(w.shown[0].body), w.shown[0] && w.shown[0].body);
  ok('and reads as one thing, not two',
     /It lives in the Payments tab/.test(w.shown[0].body),
     w.shown[0] && w.shown[0].body);

  // 5. Flags never loaded (the race) -> blocked, but still explained, and
  //    the DOM fallback for the payout half is still consulted.
  w = boot({ connectReady: undefined, w9Ready: undefined,
             checklistRenders: false });
  w.document.getElementById('artistConnectComplete').style.display = 'block';
  ok('unloaded flags still block', w.checkArtistPaymentMethod() === false);
  await wait(1100);
  ok('unloaded flags are explained, not silent', w.shown.length === 1,
     JSON.stringify(w.shown.map(s => s.title)));
  ok('the DOM fallback credits a connected payout account',
     !/payout account/.test(w.shown[0].body), w.shown[0] && w.shown[0].body);
})();
