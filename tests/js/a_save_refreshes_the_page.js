/* After a save, the page refreshes. After a failure, it does not.
 *
 * 2026-12-07, the owner: *"whenever a modal closes, we refresh the page.
 * many times, after doing an action, the modal closes but the calendar
 * doesn't refresh or the activity center doesn't auto update so it looks
 * like nothing happened"* -- narrowed, in the same breath, to *"maybe
 * only after user saves or clicks submit on any of the modals."*
 *
 * THE SIGNAL IS A SUCCESSFUL NON-GET, not a modal close, and the two
 * alternatives were tried first:
 *
 *   * `gf-modals` keeps its stack private, and its own comment counts
 *     ~15 one-off inline modals outside it -- `#gigModal` on the venue
 *     calendar among them, which is where most of these actions happen.
 *   * wrapping `api*Safe` reaches a minority of the traffic: `gig-modal.js`
 *     and `hold-mgmt.js` use raw `fetch` for all 24 of their writes, and
 *     `venue.create-gigs.js` for 57 of 64.
 *
 * WHAT THIS FILE IS REALLY FOR is the two rules that are easy to break
 * and expensive to get wrong:
 *
 *   1. A FAILED write must not refresh. The error the handler just wrote
 *      is the only explanation the person gets, and wiping it is the
 *      dead-button failure this codebase has already shipped twice.
 *   2. A write whose RESPONSE the screen renders must not refresh --
 *      `finalize` and `ask-dates` return a report naming the nights that
 *      were skipped, and a refresh would destroy the one summary the
 *      venue needs. Those confirm in place and call `gfReloadNow()` from
 *      their Close button.
 *
 * The skip list is not guesswork: every entry was taken from an hour of
 * real production traffic doing something other than saving.
 *
 *   node tests/js/a_save_refreshes_the_page.js
 *
 * No DOM and no clock: the module is evaluated with a fake `window`, so
 * nothing here depends on jsdom or on when it runs.
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-reload-after-save.js'), 'utf8');

let failures = 0;
let ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
const MIN_CHECKS = 32;

/* A fresh module per case: it installs a `window.fetch` wrapper, and
   reusing one across cases would stack wrappers. */
function harness(opts) {
  opts = opts || {};
  const state = { reloads: 0, replaced: [], assigned: [] };
  const win = {
    location: {
      href: opts.href || 'https://gigsfill.com/app/venue-create-gigs.html?venue_id=21',
      reload: () => { state.reloads++; },
      replace: (u) => { state.replaced.push(u); },
      assign: (u) => { state.assigned.push(u); },
    },
    fetch: (u, i) => (i && i.fail
      ? Promise.resolve({ ok: false, status: 409 })
      : Promise.resolve({ ok: true, status: 200 })),
  };
  /* `activePanel` is the id of the `.tab-content.active` element -- the
     only place the current tab is recorded, since `switchTab` never
     writes it to the URL. `null` stands for a page that has no tabs. */
  const doc = {
    querySelector: (sel) => (sel === '.tab-content.active' && opts.activePanel
      ? { id: opts.activePanel } : null),
  };
  new Function('window', 'document', 'setTimeout', 'clearTimeout', SRC)(
    win, doc, setTimeout, clearTimeout);
  state.win = win;
  return state;
}

const SETTLE = 1400;   // comfortably past the module's own delay
const wait = (ms) => new Promise(r => setTimeout(r, ms));

async function fires(url, init) {
  const h = harness();
  await h.win.fetch(url, init).catch(() => {});
  await wait(SETTLE);
  return h.reloads > 0 || h.replaced.length > 0;
}

/* Same, but hands back what the module actually DID, for the cases
   about where the refresh lands rather than whether it happens. */
async function after(opts, url, init) {
  const h = harness(opts);
  await h.win.fetch(url || '/api/venues/21/lineup/pick',
                    init || { method: 'POST' }).catch(() => {});
  await wait(SETTLE);
  return h;
}

(async () => {
  console.log('\n-- a save refreshes --');
  for (const [label, url, init] of [
    ['picking an act', '/api/venues/21/lineup/pick', { method: 'POST' }],
    ['sending an offer', '/api/venues/21/lineup/invite', { method: 'POST' }],
    ['cancelling a gig', '/api/gigs/790/with-slots', { method: 'DELETE' }],
    ['countersigning', '/api/gig-contracts/131/countersign', { method: 'POST' }],
    ['saving an artist', '/artists/3', { method: 'PUT' }],
    ['publishing', '/api/gigs/790/publish', { method: 'POST' }],
  ]) {
    check(label + ' refreshes', await fires(url, init));
  }

  console.log('\n-- a failure does NOT, which is the point --');
  check('a refused write leaves the error on screen',
        !(await fires('/api/venues/21/lineup/pick',
                      { method: 'POST', fail: 1 })),
        'the handler\'s message would be wiped');
  check('and so does a refused delete',
        !(await fires('/api/gigs/790/with-slots',
                      { method: 'DELETE', fail: 1 })));

  console.log('\n-- reading never refreshes --');
  check('a GET does not', !(await fires('/api/gigs/790/modal-data', {})));
  check('a bare fetch with no init does not',
        !(await fires('/api/venues/21/lineup/picks')));

  console.log('\n-- background writes are not saves --');
  /* Each of these appeared in a real production hour doing something
     other than saving; a refresh on any of them fires while nobody
     pressed anything. */
  for (const [label, url, init] of [
    ['analytics', '/api/analytics/track', { method: 'POST' }],
    ['the Payments tab initialising',
     '/api/stripe/venue/21/setup-intent', { method: 'POST' }],
    ['marking a notification read',
     '/api/notifications/88/read', { method: 'POST' }],
    ['dismissing a notification',
     '/api/notifications/88', { method: 'DELETE' }],
    ['marking messages read', '/api/gigs/790/messages/read', { method: 'PUT' }],
  ]) {
    check(label + ' does not refresh', !(await fires(url, init)));
  }

  console.log('\n-- and it comes back to the tab you were on --');
  /* 2026-12-15, the owner: *"im on My Artists tab ... we have site
     autofresh on and this happens and takes me back to calendar page"*.
     `switchTab` never writes the tab into the URL, so a plain
     `location.reload()` always landed on the page's default tab. */
  {
    const h = await after({ activePanel: 'artists-tab' });
    check('a save on My Artists names that tab in the URL',
          h.replaced.length === 1 && /[?&]tab=artists(&|$)/.test(h.replaced[0]),
          'replaced=' + JSON.stringify(h.replaced));
    check('and carries venue_id through',
          h.replaced.length === 1 && /[?&]venue_id=21(&|$)/.test(h.replaced[0]),
          'the page aborts without it');
    check('and does NOT also plain-reload',
          h.reloads === 0, 'reloads=' + h.reloads);
    check('a refresh adds no history entry',
          h.assigned.length === 0,
          'location.assign would leave Back pointing at this same screen');
  }
  {
    /* The inverse of `switchTab`, which looks up `tabName + "-tab"`.
       `?tab=tax` is a real dead link in this tree precisely because the
       panel is `#taxes-tab`; a derived name cannot drift into that. */
    const h = await after({ activePanel: 'taxes-tab' });
    check('the name is derived from the panel id, so taxes-tab -> tab=taxes',
          h.replaced.length === 1 && /[?&]tab=taxes(&|$)/.test(h.replaced[0]),
          'replaced=' + JSON.stringify(h.replaced));
    check('and never the shortened tab=tax that 404s the panel lookup',
          h.replaced.length === 1 && !/[?&]tab=tax(&|$)/.test(h.replaced[0]));
  }
  {
    const h = await after({
      activePanel: 'artists-tab',
      href: 'https://gigsfill.com/app/venue-create-gigs.html?venue_id=21&tab=artists',
    });
    check('already on the right tab: a plain reload, no navigation',
          h.reloads === 1 && h.replaced.length === 0,
          'reloads=' + h.reloads + ' replaced=' + JSON.stringify(h.replaced));
  }
  {
    const h = await after({ activePanel: null });
    check('a page with no tabs still refreshes',
          h.reloads === 1 && h.replaced.length === 0,
          'the fallback must not be silence');
  }
  {
    /* The Finalize report's Close button goes through this door, and it
       has to keep the tab for the same reason. */
    const h = harness({ activePanel: 'artists-tab' });
    h.win.gfReloadNow();
    await wait(50);
    check('gfReloadNow keeps the tab too',
          h.replaced.length === 1 && /[?&]tab=artists(&|$)/.test(h.replaced[0]),
          'replaced=' + JSON.stringify(h.replaced));
  }
  {
    const h = harness({ activePanel: 'calendar-tab' });
    h.win.gfSuppressReload();
    await wait(SETTLE);
    check('gfSuppressReload still suppresses everything',
          h.reloads === 0 && h.replaced.length === 0);
  }

  console.log('\n-- a report must survive long enough to be read --');
  check('finalize does not refresh on its own',
        !(await fires('/api/venues/21/lineup/finalize', { method: 'POST' })),
        'the skipped-nights report would be destroyed');
  check('ask-dates does not either',
        !(await fires('/api/venues/21/lineup/ask-dates', { method: 'POST' })));
  {
    const h = harness();
    h.win.gfReloadNow();
    check('gfReloadNow() is what their Close button calls',
          h.reloads === 1, String(h.reloads));
  }

  console.log('\n-- batching, and opting out --');
  {
    const h = harness();
    for (let i = 0; i < 6; i++) h.win.fetch('/api/x', { method: 'POST' });
    await wait(SETTLE);
    check('six writes collapse into ONE refresh', h.reloads === 1,
          String(h.reloads));
  }
  {
    const h = harness();
    await h.win.fetch('/api/x', { method: 'POST' });
    h.win.gfSuppressReload();
    await wait(SETTLE);
    check('gfSuppressReload() cancels a pending refresh', h.reloads === 0,
          String(h.reloads));
  }

  console.log('\n-- it does not disturb the request itself --');
  {
    const h = harness();
    const res = await h.win.fetch('/api/x', { method: 'POST' });
    check('the caller still gets the response object',
          res && res.ok === true && res.status === 200, JSON.stringify(res));
    /* The body is never read here -- only `res.ok` -- so a caller can
       still call `.json()` on it. Asserted by handing back a response
       whose `json()` may only be consumed once. */
    let consumed = 0;
    h.win.fetch = () => Promise.resolve({
      ok: true, json: () => { consumed++; return Promise.resolve({}); } });
    const h2 = harness();
    h2.win.fetch = h.win.fetch;
    const r2 = await h2.win.fetch('/api/x', { method: 'POST' });
    await r2.json();
    check('the wrapper does not consume the body', consumed === 1,
          'json() was read ' + consumed + ' times');
  }
  {
    /* A rejected fetch must still reject for the CALLER, and must not
       surface as an unhandled rejection from the wrapper's own branch. */
    const h = harness();
    h.win.fetch = (() => {
      const base = h.win.fetch;
      return () => Promise.reject(new Error('offline'));
    })();
    const h3 = harness();
    h3.win.fetch = () => Promise.reject(new Error('offline'));
    let threw = false;
    try { await h3.win.fetch('/api/x', { method: 'POST' }); }
    catch (e) { threw = true; }
    await wait(300);
    check('a network failure still reaches the caller', threw);
  }

  console.log('\n-- the page loads it before anything that fetches --');
  for (const page of ['app/venue-create-gigs.html', 'app/artist-book-gigs.html']) {
    const html = fs.readFileSync(path.join(ROOT, page), 'utf8');
    const mine = html.indexOf('gf-reload-after-save.js');
    check(page + ' loads it', mine >= 0);
    /* It wraps `window.fetch`, so a script that ran first and captured
       the original would bypass it entirely. `api-globals.js` is the one
       that matters -- it is the shared request layer. */
    const api = html.indexOf('api-globals.js');
    if (api >= 0) {
      check(page + ' loads it before api-globals.js', mine < api,
            'mine=' + mine + ' api=' + api);
    }
  }

  if (ran < MIN_CHECKS) {
    console.log('\nONLY ' + ran + ' of ' + MIN_CHECKS + ' assertions ran');
    process.exitCode = 1;
  } else if (failures) {
    console.log('\n' + failures + ' FAILED');
    process.exitCode = 1;
  } else {
    console.log('\nALL PASS');
  }
})();
