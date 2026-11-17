/* The artist page's tab switcher, against the real page.
 *
 * 2026-11-17, reported immediately after finishing Stripe onboarding on a
 * brand-new artist: "stripe took me back to the gigsfill page:
 * ...artist-book-gigs.html?artist_id=38&tab=payments....the headers are all
 * there, but the page is blank."
 *
 * `checkStripeReturn` calls switchTab('payments') with NO button -- it is
 * reacting to a URL and has no element to hand -- and switchTab cleared
 * `active` from every tab and every panel BEFORE dereferencing `button`.
 * The TypeError landed in between, so the page kept its header and its tab
 * strip and showed no content at all. Every request that pageload made
 * returned 200, so there was nothing in the server log to find.
 *
 * Run: node tests/js/artist_tab_switch_dom.js   (needs jsdom)
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const PAGE = path.resolve(__dirname, '../../app/artist-book-gigs.html');
const INIT = path.resolve(__dirname, '../../app/static/js/artist-book-gigs-init.js');

let failed = 0;
const ok = (name, cond, extra) => {
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});

/* Only switchTab is under test, so it is sliced out of the init file rather
   than running 1000-odd lines of page bootstrap. Brace-matched from the
   real source, so a change to the function is a change to this test. */
function sliceFn(src, name) {
  const at = src.indexOf('function ' + name + '(');
  if (at === -1) throw new Error('no ' + name);
  let i = src.indexOf('{', at), depth = 0;
  for (let j = i; j < src.length; j++) {
    if (src[j] === '{') depth++;
    else if (src[j] === '}') { depth--; if (!depth) return src.slice(at, j + 1); }
  }
  throw new Error('unbalanced ' + name);
}

function boot(url) {
  const dom = new JSDOM(fs.readFileSync(PAGE, 'utf8'),
                        { url: url, runScripts: 'outside-only' });
  const win = dom.window;
  // The tab bodies load data when shown; none of that is this test's
  // business, so the loaders are stubs that only record.
  win.called = [];
  ['loadPaymentNotice', 'loadArtistEarningsHistory', 'loadW9',
   'loadArtistContracts', 'loadArtistAnalytics', 'updateVenuesBadge']
    .forEach(function (fn) {
      win[fn] = function () { win.called.push(fn); };
    });
  win.entityUsersManager = null;
  win.eval(sliceFn(fs.readFileSync(INIT, 'utf8'), 'switchTab'));
  return win;
}

const active = (win) =>
  Array.from(win.document.querySelectorAll('.tab-content.active'))
    .map(c => c.id);
const activeTabBtn = (win) =>
  Array.from(win.document.querySelectorAll('.tab.active'))
    .map(b => (b.getAttribute('onclick') || '').replace(/[^a-z]/g, ''));

(() => {
  const URL_ = 'http://x/app/artist-book-gigs.html?artist_id=38&tab=payments';
  let w = boot(URL_);
  ok('the real page has the payments panel',
     !!w.document.getElementById('payments-tab'));
  ok('and starts on the calendar', active(w).join() === 'calendar-tab',
     JSON.stringify(active(w)));

  // 1. THE REPORT: no button, because a URL cannot hand you one.
  w.switchTab('payments');
  ok('a buttonless switch still shows a panel', active(w).length === 1,
     JSON.stringify(active(w)));
  ok('and it is the right one', active(w).join() === 'payments-tab',
     JSON.stringify(active(w)));
  ok('the tab strip follows it',
     activeTabBtn(w).join().indexOf('payments') !== -1,
     JSON.stringify(activeTabBtn(w)));
  ok('and the panel loaded its data',
     w.called.indexOf('loadPaymentNotice') !== -1, JSON.stringify(w.called));

  // 2. A click still works exactly as before.
  const taxBtn = w.document.querySelector('.tab[onclick*="taxes"]');
  w.switchTab('taxes', taxBtn);
  ok('a clicked switch still works', active(w).join() === 'taxes-tab');
  ok('the clicked button is the active one',
     taxBtn.classList.contains('active'));
  ok('and only one tab is lit',
     w.document.querySelectorAll('.tab.active').length === 1);

  // 3. An unknown tab must leave the page ALONE rather than empty it --
  //    the clearing used to happen before anything was checked.
  w.switchTab('nope-not-a-tab');
  ok('an unknown tab changes nothing', active(w).join() === 'taxes-tab',
     JSON.stringify(active(w)));
  ok('and leaves the tab strip alone',
     w.document.querySelectorAll('.tab.active').length === 1);
  w.switchTab(undefined);
  ok('and so does no tab at all', active(w).join() === 'taxes-tab');

  // 4. Every tab in the strip resolves to a panel, by name. The buttonless
  //    path looks the button up from the name, so a strip whose onclick
  //    names drift from the panel ids would quietly stop lighting up.
  const names = Array.from(w.document.querySelectorAll('.tab'))
    .map(b => (b.getAttribute('onclick') || '').match(/switchTab\('([^']+)'/))
    .filter(Boolean).map(m => m[1]);
  ok('the strip has every tab', names.length >= 8, names.join());
  names.forEach(function (n) {
    w.switchTab(n);
    ok('tab ' + n + ' opens with no button given',
       active(w).join() === n + '-tab' &&
       w.document.querySelectorAll('.tab.active').length === 1,
       JSON.stringify(active(w)));
  });
})();
