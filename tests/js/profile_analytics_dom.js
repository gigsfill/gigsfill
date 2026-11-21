/* The Analytics tab, rendered.
 *
 * 2026-11-21, the owner: *"Venue Analytic tab, same with Artist Analytic
 * tab, let's make these bubbles do more, show more to the user. now they
 * are pretty useless. make this robust and fairly detailed...if a known
 * artist or venue is on their pages, tell them, etc...who is looking at
 * them, etc..."*
 *
 * They were useless for a concrete reason: both tabs counted `gig_click`
 * events only -- 28 rows in the whole table -- while the hundreds of page
 * views carrying a venue_id or artist_id went unread. Wolfe Canyon's four
 * bubbles read 0, 0, 0, 0 against 33 real profile views.
 *
 * What this file pins is the half a Python test cannot reach: that the
 * payload becomes a readable tab, that an EMPTY list says why it is empty
 * rather than showing nothing, and that the two sides render from one
 * function so they cannot drift apart again.
 *
 * Run: node tests/js/profile_analytics_dom.js   (needs jsdom)
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const SRC = fs.readFileSync(
  path.resolve(__dirname, '../../app/static/js/profile-analytics.js'), 'utf8');

let failed = 0;
const ok = (name, cond, extra) => {
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});

function boot() {
  const dom = new JSDOM('<div id="panel"></div>',
                        { url: 'http://x/app/venue-create-gigs.html',
                          runScripts: 'outside-only' });
  dom.window.eval(SRC);
  return dom.window;
}

/* The shape `services/profile_analytics.py` returns. */
const DAYS = (function () {
  const out = [];
  for (let i = 29; i >= 0; i--) {
    out.push({ date: '2026-10-' + String(((i % 28) + 1)).padStart(2, '0'),
               views: i % 5 });
  }
  return out;
})();

const FULL = {
  kind: 'venue', entity_id: 21,
  views_total: 412, views_7d: 24, views_prev_7d: 8, views_30d: 96,
  viewers_30d: 41, trend_pct: 200,
  views_by_day: DAYS,
  known_viewer_count: 2,
  known_viewers: [
    { kind: 'artist', id: 1, name: 'Fridays Past', city: 'Shawnee',
      state: 'KS', views: 11, last_seen: '2026-11-20 18:00:00',
      first_seen: '2026-11-01 12:00:00', is_preferred: true },
    { kind: 'venue', id: 19, name: 'Wolfe Canyon Taphouse', city: null,
      state: null, views: 2, last_seen: '2026-11-19 09:00:00',
      first_seen: '2026-11-19 09:00:00', is_preferred: false },
  ],
  signed_in_views_90d: 13, anonymous_views_90d: 83,
  cities: [{ city: 'Shawnee', state: 'KS', views: 25 }],
  referrers: [{ source: 'GigsFill', views: 30 },
              { source: 'facebook.com', views: 4 }],
  total_clicks: 7,
  clicks_by_gig: [{ gig_date: '2026-12-05', gig_status: 'open',
                    clicks: 4, unique_clicks: 3 }],
};

const EMPTY = {
  kind: 'artist', entity_id: 1,
  views_total: 0, views_7d: 0, views_prev_7d: 0, views_30d: 0,
  viewers_30d: 0, trend_pct: null, views_by_day: [],
  known_viewer_count: 0, known_viewers: [],
  signed_in_views_90d: 0, anonymous_views_90d: 0,
  cities: [], referrers: [], total_clicks: 0, clicks_by_gig: [],
};

const SIGNED_OUT_ONLY = Object.assign({}, EMPTY, {
  views_total: 33, views_30d: 5, viewers_30d: 2,
  signed_in_views_90d: 0, anonymous_views_90d: 33,
});

const text = (w) => w.document.getElementById('panel')
  .textContent.replace(/\s+/g, ' ');

(async () => {
  // ── 1. the bubbles carry real numbers ───────────────────────────────
  let w = boot();
  w.gfRenderProfileAnalytics(w.document.getElementById('panel'), FULL, 'venue');
  const bubbles = Array.from(
    w.document.querySelectorAll('[data-gfa-section]'));
  ok('four bubbles render', bubbles.length === 4, '| ' + bubbles.length);
  const t = text(w);
  ok('views over 30 days is shown', /96/.test(t), '| ' + t.slice(0, 120));
  ok('unique visitors is shown', /41/.test(t));
  // No space between the figure and the label: they are two divs, and
  // textContent runs them together ("2Artists Looking"). Asserted as the
  // DOM gives it rather than as it reads on screen.
  ok('the count of known viewers is a bubble of its own',
     /2\s*Artists Looking/.test(t), '| ' + t.slice(0, 200));
  ok('the trend against last week is shown, with a direction',
     /200%/.test(t) && /▲/.test(w.document.getElementById('panel').innerHTML));

  // ── 2. who is looking ───────────────────────────────────────────────
  ok('a known artist is named', /Fridays Past/.test(t));
  ok('a known venue is named too', /Wolfe Canyon Taphouse/.test(t));
  ok('each viewer is labeled by what they are',
     /Artist/.test(t) && /Venue/.test(t));
  ok('a preferred artist is starred',
     /★/.test(w.document.getElementById('panel').innerHTML));
  ok('the name links to their profile', (() => {
    const a = Array.from(w.document.querySelectorAll('#panel a'))
      .find(x => x.textContent.indexOf('Fridays Past') !== -1);
    return a && /artist-profile\.html\?artist_id=1/.test(a.getAttribute('href'));
  })());
  ok('"last seen" reads as a human interval, not a timestamp',
     /days ago|yesterday|today|last month|months ago/.test(t),
     '| ' + t.slice(0, 200));
  ok('the signed-out remainder is stated, so the list reads in proportion',
     /83/.test(t), '| ' + t.slice(-200));

  // ── 3. the 30-day shape ─────────────────────────────────────────────
  w.document.querySelector('[data-gfa-section="trend"]')
    .dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  const trendPanel = w.document.querySelector('[data-gfa-panel="trend"]');
  ok('clicking a bubble opens its section', trendPanel.hidden === false);
  ok('and closes the others',
     w.document.querySelector('[data-gfa-panel="viewers"]').hidden === true);
  const bars = trendPanel.querySelectorAll('div[title]');
  ok('one bar per day, quiet days included', bars.length === 30,
     '| ' + bars.length);
  ok('each bar says its own date and count',
     /\d: \d+ views?$/.test(bars[0].getAttribute('title')),
     '| ' + bars[0].getAttribute('title'));
  ok('the week-on-week sentence is there',
     /24 views in the last 7 days, against 8/.test(
       trendPanel.textContent.replace(/\s+/g, ' ')),
     '| ' + trendPanel.textContent.replace(/\s+/g, ' ').slice(0, 160));

  // ── 4. where from ───────────────────────────────────────────────────
  w.document.querySelector('[data-gfa-section="places"]')
    .dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  const places = w.document.querySelector('[data-gfa-panel="places"]');
  ok('cities are listed', /Shawnee/.test(places.textContent));
  ok('referrers are grouped to a host',
     /facebook\.com/.test(places.textContent) &&
     /GigsFill/.test(places.textContent));

  // ── 5. gig clicks, venue only ───────────────────────────────────────
  ok('the venue tab has a gig-clicks section',
     !!w.document.querySelector('[data-gfa-panel="gigs"]'));
  let w2 = boot();
  w2.gfRenderProfileAnalytics(w2.document.getElementById('panel'), FULL,
                              'artist');
  ok('the artist tab does NOT -- an act has no gigs of its own to click',
     !w2.document.querySelector('[data-gfa-panel="gigs"]'));
  ok('and its viewer section is worded for an act',
     /Who Is Looking At Your Profile/.test(text(w2)), '| ' + text(w2).slice(0, 90));
  ok('the venue section is worded for a room',
     /Who Is Looking At Your Venue/.test(t), '| ' + t.slice(0, 90));

  // ── 6. the empty states say WHY ─────────────────────────────────────
  // The thing that made the old tab useless was four zeros with no
  // explanation. An empty list has to account for itself.
  let w3 = boot();
  w3.gfRenderProfileAnalytics(w3.document.getElementById('panel'), EMPTY,
                              'artist');
  ok('with no data at all it says the tab fills in later',
     /fills in as people open your page/.test(text(w3)),
     '| ' + text(w3).slice(0, 160));

  let w4 = boot();
  w4.gfRenderProfileAnalytics(w4.document.getElementById('panel'),
                              SIGNED_OUT_ONLY, 'artist');
  const t4 = text(w4);
  ok('with views but nobody signed in, it says so and gives the numbers',
     /No signed-in venues have opened your page/.test(t4) &&
     /33 of 33/.test(t4), '| ' + t4.slice(0, 260));
  ok('and it explains that a signed-out visitor cannot be named',
     /cannot be named/.test(t4));

  // ── 7. nothing from the payload is injected raw ─────────────────────
  let w5 = boot();
  w5.gfRenderProfileAnalytics(w5.document.getElementById('panel'),
    Object.assign({}, FULL, { known_viewers: [{
      kind: 'artist', id: 1, name: '<img src=x onerror=alert(1)>',
      views: 1, last_seen: '2026-11-20 10:00:00', is_preferred: false }] }),
    'venue');
  ok('a viewer name is escaped, not parsed',
     !w5.document.querySelector('#panel img') &&
     /&lt;img/.test(w5.document.getElementById('panel').innerHTML),
     '| ' + w5.document.getElementById('panel').innerHTML.slice(0, 120));

  // ── 8. a missing payload does not throw ─────────────────────────────
  let w6 = boot();
  let threw = null;
  try {
    w6.gfRenderProfileAnalytics(w6.document.getElementById('panel'), null,
                                'venue');
  } catch (e) { threw = e; }
  ok('an absent payload renders an empty tab rather than throwing',
     !threw, threw && threw.message);
})();
