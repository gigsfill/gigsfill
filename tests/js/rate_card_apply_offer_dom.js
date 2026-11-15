/* The rate card's "apply to open gigs" offer, against the real page markup.
 *
 * 2026-11-15. Saving the card applies it to open gigs, so this offer is
 * normally absent. It is not absent for a card saved BEFORE that existed:
 * Wolfe Canyon Taphouse had all nine fees stored and not one of its sixteen
 * gigs showing them, which read as the feature being broken at that venue
 * while it worked at another. A save that failed leaves the same state.
 *
 * Run: node tests/js/rate_card_apply_offer_dom.js   (needs jsdom)
 */
const fs = require('fs');
const path = require('path');
const { JSDOM, VirtualConsole } = require('jsdom');
const PAGE = path.resolve(__dirname, '../../app/venue-edit.html');
const SRC = path.resolve(__dirname, '../../app/static/js/venue.edit.js');

let failed = 0;
const ok = (name, cond, extra) => {
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});
const wait = (ms) => new Promise(r => setTimeout(r, ms));

// This page loads a dozen unrelated sections on init (media, reviews,
// billing). Their stubbed responses make some of them throw, and an
// unhandled rejection from one of those would abort the whole run before a
// single assertion about the rate card ran -- which is what it did first
// time. Record and carry on; the assertions below are what pass or fail.
const strayErrors = [];
process.on('unhandledRejection', (e) => strayErrors.push(String(e && e.message)));

async function boot(unapplied) {
  const html = fs.readFileSync(PAGE, 'utf8')
    .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, '');
  const vc = new VirtualConsole();          // keep the page's noise quiet
  const dom = new JSDOM(html, {
    url: 'http://x/app/venue-edit.html?venue_id=19',
    runScripts: 'dangerously', virtualConsole: vc,
  });
  const win = dom.window;
  win.fetch = () => Promise.resolve({
    ok: true, status: 200, json: () => Promise.resolve({}),
    text: () => Promise.resolve(''),
  });
  win.puts = [];
  win.apiGetSafe = async (url) => {
    // [] rather than {}: most of this page's other loaders iterate what
    // they are given.
    if (!/rate-card/.test(url)) return [];
    return {
      lineups: ['Solo', 'Duo', 'Trio', 'Full Band'],
      artist_types: ['Live Band', 'DJ'],
      multi_lineup_type: 'Live Band',
      live_band: { Solo: 20000, Duo: 20000, Trio: 30000, 'Full Band': 40000 },
      single: { DJ: 20000 },
      default_pay_cents: 20000,
      configured: true,
      unapplied_gigs: unapplied,
    };
  };
  win.apiPutSafe = async (url, body) => {
    win.puts.push({ url, body });
    return { ok: true, cells: 5, applied: 5 };
  };
  win.apiPostSafe = async () => ({});
  win.getVenueId = () => 19;
  const tag = win.document.createElement('script');
  tag.textContent = fs.readFileSync(SRC, 'utf8');
  win.document.body.appendChild(tag);
  while (win.document.readyState === 'loading') await wait(20);
  await wait(120);                           // let the card's await settle
  return win;
}
const row = (w) => w.document.getElementById('rateCardApplyRow');
const text = (w) => (w.document.getElementById('rateCardApplyText') || {}).textContent;

(async () => {
  // 1. Wolfe Canyon's state: fees stored, gigs not using them.
  let w = await boot(5);
  ok('the offer appears when gigs are behind',
     row(w) && !row(w).classList.contains('hidden'), text(w));
  ok('it says how many', /5 open gigs/.test(text(w) || ''), text(w));

  // 2. One click applies it, through the same PUT the autosave uses.
  w.document.getElementById('rateCardApplyBtn').click();
  await wait(120);
  ok('the button PUTs the card', w.puts.length === 1,
     JSON.stringify(w.puts.map(p => p.url)));
  ok('it sends all nine cells, not a special payload',
     w.puts.length === 1 &&
     Object.keys(w.puts[0].body.live_band || {}).length === 4 &&
     Object.keys(w.puts[0].body.single || {}).length === 1,
     JSON.stringify(w.puts[0] && w.puts[0].body));
  ok('the offer clears once applied',
     row(w).classList.contains('hidden'));
  ok('and the status line says what happened',
     /applied to 5 open gigs/.test(
       w.document.getElementById('rateCardStatus').textContent),
     w.document.getElementById('rateCardStatus').textContent);

  // 3. Venue Demo's state: nothing outstanding, so no offer at all.
  let w2 = await boot(0);
  ok('no offer when nothing is behind',
     row(w2) && row(w2).classList.contains('hidden'));
  ok('and no PUT fires on load', w2.puts.length === 0,
     JSON.stringify(w2.puts.map(p => p.url)));

  // 4. Singular reads as one thing.
  let w3 = await boot(1);
  ok('one gig reads as one gig', /^1 open gig isn/.test(text(w3) || ''),
     text(w3));
})();
