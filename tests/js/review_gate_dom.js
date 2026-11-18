/**
 * The Rate Artist gate, driven in jsdom against the REAL
 * app/static/js/venue-create-gigs-init.js.
 *
 * 2026-11-17, the owner: *"Put a gate on it, everywhere this button is
 * shown."* Everywhere, on the venue page, is four places that each build the
 * button from slot data — and slot data does not say whether the date has
 * passed. What the four share is one call, `_checkAndMarkArtistReviewed`,
 * which was only ever relabelling a button that already had a review. So the
 * gate went there, and asks `/api/reviews/eligibility`: the same answer the
 * POST enforces, from the same function.
 *
 * What this drives, with a fake transport standing in for the server:
 *   - a definite "no" hides the button, and costs only the one request,
 *   - a "yes" leaves it, and goes on to the label check,
 *   - an unreadable answer leaves the button as built (the POST still
 *     refuses) — a dropped request must not erase Edit Review for a night
 *     the venue really did host.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-create-gigs-init.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) { console.log('  ok   ' + name); }
  else { failures++; console.log('  FAIL ' + name + (extra ? '  — ' + extra : '')); }
}

// Only the helper. The rest of the init file reaches for page elements and
// starts pollers that have nothing to do with this gate.
const HELPER = SRC.slice(SRC.indexOf('window._checkAndMarkArtistReviewed'));
const FN = HELPER.slice(0, HELPER.indexOf('\n};') + 3);

async function run(responses) {
  const dom = new JSDOM(
    '<!doctype html><body><button class="_rateArtistBtn" data-artist-id="7"' +
    ' style="color:#f59e0b">Rate Artist</button></body>',
    { url: 'http://localhost/app/venue-create-gigs.html?venue_id=98', runScripts: 'outside-only' });
  const w = dom.window;
  const calls = [];
  w.fetch = function (url) {
    calls.push(String(url));
    for (const [frag, resp] of responses) {
      if (String(url).indexOf(frag) !== -1) {
        if (resp === 'throw') return Promise.reject(new Error('offline'));
        if (resp === 'error') return Promise.resolve({ ok: false, json: () => Promise.resolve({}) });
        return Promise.resolve({ ok: true, json: () => Promise.resolve(resp) });
      }
    }
    return Promise.resolve({ ok: false, json: () => Promise.resolve({}) });
  };
  w.eval(FN);
  const btn = w.document.querySelector('._rateArtistBtn');
  await w._checkAndMarkArtistReviewed(btn, 7);
  return { btn, calls, w };
}

(async () => {
  console.log('Rate Artist gate');

  // 1. Never played here: the button goes away.
  {
    const { btn, calls } = await run([['eligibility', { eligible: false, reason: 'no completed gig at this venue' }]]);
    check('an ineligible pair hides the button',
          btn.style.display === 'none', 'display=' + btn.style.display);
    check('and the label request is never spent',
          calls.length === 1 && calls[0].indexOf('eligibility') !== -1,
          JSON.stringify(calls));
    check('the venue and artist ids both reach the endpoint',
          /venue_id=98/.test(calls[0]) && /artist_id=7/.test(calls[0]), calls[0]);
  }

  // 2. Played here, not yet reviewed: button stays, label unchanged.
  {
    const { btn, calls } = await run([
      ['eligibility', { eligible: true, reason: null }],
      ['/artists/7/review', { reviewed: false }],
    ]);
    check('an eligible pair keeps the button',
          btn.style.display !== 'none', 'display=' + btn.style.display);
    check('with no review yet the label stays Rate Artist',
          btn.textContent === 'Rate Artist', btn.textContent);
    check('both requests are made, eligibility first',
          calls.length === 2 && calls[0].indexOf('eligibility') !== -1,
          JSON.stringify(calls));
  }

  // 3. Played here and already reviewed: relabelled, which is the behaviour
  //    that existed before the gate and must survive it.
  {
    const { btn } = await run([
      ['eligibility', { eligible: true }],
      ['/artists/7/review', { reviewed: true, rating: 4, review_text: 'good set' }],
    ]);
    check('an existing review still relabels to Edit Review',
          /Edit Review/.test(btn.textContent), btn.textContent);
    check('and the button is not hidden by the relabel',
          btn.style.display !== 'none', btn.style.display);
  }

  // 4. Unreadable answers leave the button alone, both ways it can fail.
  for (const [label, resp] of [['a rejected request', 'throw'],
                               ['a 5xx', 'error']]) {
    const { btn } = await run([
      ['eligibility', resp],
      ['/artists/7/review', { reviewed: true }],
    ]);
    check(label + ' leaves the button as built',
          btn.style.display !== 'none', btn.style.display);
    check(label + ' does not stop the label check',
          /Edit Review/.test(btn.textContent), btn.textContent);
  }

  // 5. A missing id asks nothing at all: these buttons are built from slot
  //    data, and a slot with no artist has no pair to ask about.
  {
    const { calls } = await (async () => {
      const dom = new JSDOM('<!doctype html><body><button class="_rateArtistBtn">x</button></body>',
        { url: 'http://localhost/app/venue-create-gigs.html?venue_id=98', runScripts: 'outside-only' });
      const w = dom.window;
      const calls = [];
      w.fetch = (u) => { calls.push(String(u)); return Promise.resolve({ ok: true, json: () => Promise.resolve({}) }); };
      w.eval(FN);
      await w._checkAndMarkArtistReviewed(w.document.querySelector('._rateArtistBtn'), null);
      return { calls };
    })();
    check('no artist id, no request', calls.length === 0, JSON.stringify(calls));
  }

  // 6. No venue_id in the URL either — the My Artists tab renders before the
  //    page sets window.venueId on some loads.
  {
    const dom = new JSDOM('<!doctype html><body><button class="_rateArtistBtn">x</button></body>',
      { url: 'http://localhost/app/venue-create-gigs.html', runScripts: 'outside-only' });
    const w = dom.window;
    const calls = [];
    w.fetch = (u) => { calls.push(String(u)); return Promise.resolve({ ok: true, json: () => Promise.resolve({}) }); };
    w.eval(FN);
    await w._checkAndMarkArtistReviewed(w.document.querySelector('._rateArtistBtn'), 7);
    check('no venue id, no request', calls.length === 0, JSON.stringify(calls));
  }

  console.log(failures ? '\n' + failures + ' FAILED' : '\nall ok');
  process.exit(failures ? 1 : 0);
})();
