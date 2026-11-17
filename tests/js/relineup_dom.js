/* The lineup-correction dialog, against a real DOM.
 *
 * 2026-11-17. The endpoint it drives re-prices a gig that has already been
 * played, so the dialog's refusals matter as much as its save: it must not
 * offer a control on a flat gig (nothing to re-price), and it must not let
 * a venue pick a lineup when the charge has already left 'scheduled' --
 * that save would 400 after the show, with no second chance.
 *
 * Run: node tests/js/relineup_dom.js   (needs jsdom)
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');
const SRC = path.resolve(__dirname, '../../app/static/js/venue-relineup.js');

let failed = 0;
const ok = (name, cond, extra) => {
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});

const LADDERED = {
  slot_number: 1,
  artist_name: 'Flexible Act',
  booked_lineup: 'Full Band',
  current_pay_cents: 40000,
  has_ladder: true,
  choices: [
    { lineup: 'Solo', pay_cents: 20000, priced: true },
    { lineup: 'Duo', pay_cents: 20000, priced: true },
    { lineup: 'Trio', pay_cents: 30000, priced: true },
    { lineup: 'Full Band', pay_cents: 40000, priced: true }
  ],
  editable: true,
  blocked_reason: null,
  closes_at: '2026-11-17T17:00:00-08:00',
  closes_at_text: '5:00 PM Tue, Nov 17'
};

function boot(opts, postResult) {
  const dom = new JSDOM('<div id="root"></div>', {
    url: 'http://x/app/venue-create-gigs.html?venue_id=96',
    runScripts: 'dangerously'
  });
  const win = dom.window;
  win.alerts = [];
  win.posted = [];
  win.events = [];
  win.showAlert = (msg, title) => win.alerts.push({ msg, title });
  win.apiGetSafe = async () => {
    if (opts instanceof Error) throw opts;
    return opts;
  };
  win.apiPostSafe = async (url, body) => {
    win.posted.push({ url, body });
    if (postResult instanceof Error) throw postResult;
    return postResult || { ok: true, lineup: body.lineup, pay_cents: 20000 };
  };
  win.invalidateGigs = () => { win.invalidated = true; };
  win.refreshGigs = async () => { win.refreshed = true; };
  win.addEventListener('gigsfill:payments-stale', (e) => win.events.push(e.detail));

  const tag = win.document.createElement('script');
  tag.textContent = fs.readFileSync(SRC, 'utf8');
  win.document.body.appendChild(tag);
  return win;
}

const wait = (ms) => new Promise(r => setTimeout(r, ms));
const txt = (win, id) => {
  const el = win.document.getElementById(id);
  return el ? (el.textContent || '') : '';
};
const visible = (win) => {
  const m = win.document.getElementById('relineupModal');
  return !!m && !m.classList.contains('hidden');
};

(async () => {
  // 1. It exports the one entry point the slot-row button calls by name.
  let w = boot(LADDERED);
  ok('exports window.gfOpenRelineup',
     typeof w.gfOpenRelineup === 'function');

  // 2. The happy path: four rungs, the booked one marked and preselected.
  await w.gfOpenRelineup(960, 9600);
  ok('the dialog opens', visible(w));
  const radios = Array.from(
    w.document.querySelectorAll('input[name="relineupPick"]'));
  ok('offers every lineup', radios.length === 4, radios.length);
  ok('preselects the booked lineup',
     radios.filter(r => r.checked).map(r => r.value).join() === 'Full Band');
  ok('marks which one was booked',
     txt(w, 'relineupChoices').indexOf('booked') !== -1);
  ok('names the artist',
     txt(w, 'relineupSubtitle').indexOf('Flexible Act') !== -1);

  // 3. The deadline the venue asked about, as the backend worded it.
  ok('names the deadline',
     txt(w, 'relineupDeadline').indexOf('5:00 PM Tue, Nov 17') !== -1);
  ok('the deadline hint is shown',
     w.document.getElementById('relineupDeadline').style.display !== 'none');

  // 4. The delta. A venue correcting a full band down to a duo is cutting
  //    an artist's pay after the show; the figure must be on screen before
  //    the click, not discovered in the confirmation.
  ok('no delta before a change is picked',
     txt(w, 'relineupDelta').indexOf('stays at') !== -1,
     txt(w, 'relineupDelta'));
  const duo = radios.filter(r => r.value === 'Duo')[0];
  duo.checked = true;
  duo.dispatchEvent(new w.Event('change', { bubbles: true }));
  const delta = txt(w, 'relineupDelta');
  ok('shows the old figure', delta.indexOf('$400.00') !== -1, delta);
  ok('shows the new figure', delta.indexOf('$200.00') !== -1, delta);
  ok('says which way it moves', delta.indexOf('down') !== -1, delta);

  // 5. Saving posts the picked lineup to the slot it was opened on.
  w.document.getElementById('relineupSaveBtn').click();
  await wait(20);
  ok('posts once', w.posted.length === 1, w.posted.length);
  ok('posts to the right slot',
     w.posted[0].url === '/api/gigs/960/slots/9600/relineup', w.posted[0].url);
  ok('posts the picked lineup', w.posted[0].body.lineup === 'Duo');
  ok('closes on success', !visible(w));
  ok('tells the venue the artist was emailed',
     w.alerts.some(a => /emailed/i.test(a.msg)), JSON.stringify(w.alerts));

  // 6. Both caches. The correction moves the artist_payout AND, through
  //    _recompute_gig_fees, the parent venue_charge -- so an open Payments
  //    tab and the gig cache are both stale.
  ok('broadcasts payments-stale',
     w.events.some(e => e && e.reason === 'relineup'), JSON.stringify(w.events));
  ok('invalidates the gig cache', w.invalidated === true);
  ok('reloads the gigs', w.refreshed === true);

  // 7. A flat gig: nothing to re-price. No dialog at all.
  w = boot(Object.assign({}, LADDERED, { has_ladder: false }));
  await w.gfOpenRelineup(960, 9600);
  ok('a flat gig opens no dialog', !visible(w));
  ok('a flat gig says why', w.alerts.length === 1 &&
     /per-lineup|same figure/i.test(w.alerts[0].msg), JSON.stringify(w.alerts));

  // 8. The money has moved. The dialog must refuse BEFORE the venue picks
  //    anything -- letting them save a correction that 400s on a gig
  //    already played is the failure this check exists for.
  w = boot(Object.assign({}, LADDERED, {
    editable: false,
    blocked_reason: "The venue charge has already moved past 'scheduled' " +
                    "(currently 'charged') — contact admin to revise this booking."
  }));
  await w.gfOpenRelineup(960, 9600);
  ok('a closed window opens no dialog', !visible(w));
  ok('a closed window shows the reason verbatim',
     w.alerts.length === 1 && w.alerts[0].msg.indexOf("'charged'") !== -1,
     JSON.stringify(w.alerts));
  ok('a closed window posts nothing', w.posted.length === 0);

  // 9. A lineup the gig never priced per-lineup still has a figure -- the
  //    gig's base -- and picking it MOVES the money (2026-11-17; before
  //    that it resolved to the booked figure and the correction changed
  //    nothing but a label). So the rung is still flagged, because nobody
  //    typed that fee against this lineup, and the delta is real.
  w = boot(Object.assign({}, LADDERED, {
    choices: LADDERED.choices.map(c => c.lineup === 'Duo'
      ? { lineup: 'Duo', pay_cents: 20000, priced: false } : c)
  }));
  await w.gfOpenRelineup(960, 9600);
  const unpriced = txt(w, 'relineupChoices');
  ok('flags a lineup the gig never priced',
     /no per-lineup fee set/i.test(unpriced), unpriced.slice(0, 180));
  ok('says what it pays instead',
     /base figure/i.test(unpriced));
  ok('shows that figure beside it', unpriced.indexOf('$200.00') !== -1);
  const duoUnpriced = Array.from(
    w.document.querySelectorAll('input[name="relineupPick"]'))
    .filter(r => r.value === 'Duo')[0];
  duoUnpriced.checked = true;
  duoUnpriced.dispatchEvent(new w.Event('change', { bubbles: true }));
  ok('and the delta shows the real cut',
     /down/.test(txt(w, 'relineupDelta')) &&
     txt(w, 'relineupDelta').indexOf('$200.00') !== -1,
     txt(w, 'relineupDelta'));

  // 10. Cancel changes nothing.
  w = boot(LADDERED);
  await w.gfOpenRelineup(960, 9600);
  w.document.getElementById('relineupCancelBtn').click();
  ok('cancel closes', !visible(w));
  ok('cancel posts nothing', w.posted.length === 0);

  // 11. A failed save keeps the dialog open with the error on it, so the
  //     venue can retry rather than lose what they picked.
  w = boot(LADDERED, new Error('Slot not found'));
  await w.gfOpenRelineup(960, 9600);
  w.document.getElementById('relineupSaveBtn').click();
  await wait(20);
  ok('a failed save stays open', visible(w));
  ok('a failed save surfaces the backend message',
     txt(w, 'relineupErrorMsg').indexOf('Slot not found') !== -1,
     txt(w, 'relineupErrorMsg'));
  ok('a failed save re-enables the button',
     w.document.getElementById('relineupSaveBtn').disabled === false);

  // 12. A dead options fetch is reported, not swallowed into a blank
  //     dialog the venue cannot act on.
  w = boot(new Error('500'));
  await w.gfOpenRelineup(960, 9600);
  ok('a failed load opens no dialog', !visible(w));
  ok('a failed load says so', w.alerts.length === 1);

  // 13. Reopening rebuilds the rows rather than stacking a second set --
  //     the overlay is built once and reused.
  w = boot(LADDERED);
  await w.gfOpenRelineup(960, 9600);
  w.document.getElementById('relineupCancelBtn').click();
  await w.gfOpenRelineup(960, 9600);
  ok('reopening does not duplicate the rows',
     w.document.querySelectorAll('input[name="relineupPick"]').length === 4);
  ok('only ever one overlay',
     w.document.querySelectorAll('#relineupModal').length === 1);
})();
