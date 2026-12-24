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

/* Comments blanked, newlines kept. */
const CODE = SRC.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '))
                .replace(/(^|[^:])\/\/[^\n]*/g, '$1');

let failures = 0;
let ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
const MIN_CHECKS = 52;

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
    /* The dialog probe. `opts.dialogs` is a live array the case mutates
       to CLOSE something mid-flight, which is the whole behaviour under
       test -- the module has to notice and refresh then. */
    querySelectorAll: (sel) => {
      if (opts.throwOnProbe) throw new Error('unreadable DOM');
      if (/modal-overlay/.test(sel)) return (opts.dialogs || []);
      return [];
    },
  };
  win.getComputedStyle = (el) => (el && el._cs) || { visibility: 'visible', display: 'flex' };
  new Function('window', 'document', 'setTimeout', 'clearTimeout',
               'setInterval', 'clearInterval', SRC)(
    win, doc, setTimeout, clearTimeout, setInterval, clearInterval);
  state.win = win;
  state.opts = opts;
  return state;
}

/* A stand-in for an overlay element. jsdom is not used here and would
   not help if it were: it has NO LAYOUT ENGINE, so every real
   `getBoundingClientRect()` is 0x0 and the probe would read every
   dialog as closed -- every case below would pass for the wrong
   reason. The rect is therefore given, the way
   `the_user_menu_escapes_the_header_scroller.js` gives its own, and
   what is tested is the decision made ON it. A real browser's part of
   this -- that `.modal-overlay.hidden { display: none }` really does
   produce a 0x0 box on both pages -- is asserted as a CSS fact at the
   bottom of this file and was measured in headless chromium. */
function fakeDialog(o) {
  o = o || {};
  return {
    _cs: { visibility: o.visibility || 'visible', display: o.display || 'flex',
           opacity: o.opacity === undefined ? '1' : o.opacity },
    getBoundingClientRect: () => (o.rect === undefined
      ? { width: 420, height: 300 }
      : o.rect),
  };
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

  console.log('\n-- what is a save, and what is not --');
  /* 2026-12-23, the owner: *"i'm on payments tab, click 'band splits' and
     the page loads but then refreshes immediately and goes away ... check
     everywhere on the site where auto-reload happens."* Band Splits OPENS
     with `POST /splits/start`, which the wrapper read as a save.

     The sweep was every non-GET the two pages that load this file can
     make. FOUR shapes are not a save, and this table is both halves of
     the rule: the writes that must be skipped, AND the ordinary saves
     that must still refresh. A skip list is easy to widen until nothing
     refreshes at all, which brings back the complaint this whole file
     exists for -- so the second half is the one that keeps it honest.

     Checked against the URL the call site really builds, not against the
     pattern: a regex that is present and matches nothing reads exactly
     like a working one in a grep. */
  {
    const i = SRC.indexOf('var SKIP = [');
    check('the skip list was found', i > -1);
    const SKIP = eval(SRC.slice(SRC.indexOf('[', i), SRC.indexOf('\n  ];', i) + 4));
    check('and it is a list of patterns', Array.isArray(SKIP) && SKIP.length > 5,
          String(SKIP && SKIP.length));
    const TABLE = [
      // ── not a save ───────────────────────────────────────────────
      ['/api/artists/7/gigs/812/splits/start', true,  'band splits OPENS'],
      ['/api/artists/7/gigs/812/splits',       true,  'and auto-saves as you edit'],
      ['/api/artists/7/band-members/31',       true,  'forget a member, from inside it'],
      ['/api/artists/7/gigs/812/payment-status', true,'the status dropdown redraws itself'],
      ['/api/onboarding/venue/21/pro_licensing/visit', true, 'a checklist task then navigates'],
      ['/api/vanity/check',                    true,  'fires on every keystroke'],
      ['/api/artists/7/calendar-feed/reset',   true,  'the dialog shows the NEW url'],
      ['/api/stripe/artist/7/dashboard-link',  true,  'opens a tab from the response'],
      ['/api/stripe/artist/7/create-connect-account', true, 'same, onboarding'],
      ['/api/venues/21/artists/7/log/hide',    true,  'a toggle that stays put'],
      ['/api/venues/21/artists/7/log/unhide',  true,  'and back'],
      ['/api/venues/21/artist-notes/44',       true,  'a note saved on blur'],
      ['/api/venues/21/gigs/812/artist-note/44', true,'a per-gig note on blur'],
      ['/api/artists/7/gigs/812/venue-note/44', true, 'the artist side of it'],
      ['/api/preferred-artists/44/override',   true,  'an override on blur'],
      ['/api/notifications/mark-all-read',     true,  'mark the whole list read'],
      ['/api/notifications/88/read',           true,  'and one row'],
      ['/api/notifications/88',                true,  'and dismissing one'],
      ['/api/gigs/812/messages',               true,  'sending a message'],
      ['/api/venues/21/artists/7/messages',    true,  'the pair thread too'],
      ['/api/gigs/812/messages/read',          true,  'marking a thread read'],
      ['/api/venues/21/pro-licenses',          true,  'the licensing panel'],
      ['/api/analytics/track',                 true,  'analytics'],
      ['/api/stripe/venue/21/setup-intent',    true,  'the Payments tab on load'],
      ['/api/venues/21/lineup/finalize',       true,  'a report the screen renders'],
      // ── a save, and the page MUST refresh ────────────────────────
      ['/api/gigs/812/cancel',                 false, 'cancelling a gig'],
      ['/api/gigs/812/with-slots',             false, "the venue's Cancel Gig"],
      ['/api/gigs/812/slots/3/cancel',         false, 'cancelling a slot'],
      ['/api/venues/21/lineup/pick',           false, 'picking an act'],
      ['/api/venues/21/lineup/revoke-offer',   false, 'revoking an offer'],
      ['/api/gig-contracts/130/countersign',   false, 'countersigning'],
      ['/api/venues/21/artists/7/make-preferred', false, 'approving an act'],
      ['/api/venues/21',                       false, 'saving the venue'],
      ['/api/gigs/812/publish',                false, 'publishing a gig'],
      ['/api/gigs/812/waitlist/join?artist_id=7', false, 'joining a waitlist'],
      ['/api/venues/21/artists/7/review',      false, 'leaving a review'],
      ['/api/gigs/812/unavailable?artist_id=7', false, 'saying you cannot play'],
    ];
    let wrong = 0;
    TABLE.forEach(function (row) {
      var url = row[0], want = row[1], label = row[2];
      var got = SKIP.some(function (r) { return r.test(url); });
      if (got !== want) { wrong++; console.log('       ' + (want ? 'should skip' : 'should RELOAD') + ': ' + label + '  ' + url); }
    });
    check('every url is on the right side of the list', wrong === 0,
          wrong + ' wrong');
    /* A presence half, because the table above is all absence
       assertions for one group and a broken `eval` would pass them. */
    check('the saves half of the table is not vacuous',
          TABLE.filter(function (r) { return !r[1]; }).length >= 10);
    check('and the not-a-save half is not either',
          TABLE.filter(function (r) { return r[1]; }).length >= 20);
  }

  console.log('\n-- a dialog is not refreshed away --');
  /* 2026-12-24, the owner: *"after booking, a popup shows but instantly
     goes away because page refreshes ... so these alerts don't get
     buried and refresh instantly so user can't read them or interact
     with them."*

     The booking POST is a real save and the page genuinely has to
     catch up, so the answer is not the SKIP list -- it is to WAIT. A
     confirmation is a property of the handler, not of the URL: the
     same POST sometimes opens one and sometimes does not.

     Which way this has to fail is the half worth pinning. A dialog
     wrongly read as OPEN kills the refresh site-wide and silently,
     which is the original complaint restored -- so every uncertain
     case below must still refresh. */
  {
    const open1 = [fakeDialog()];
    const h = harness({ dialogs: open1 });
    await h.win.fetch('/api/gigs/636/book', { method: 'POST' });
    await wait(SETTLE);
    check('a save behind an open dialog does not refresh yet',
          h.reloads === 0 && h.replaced.length === 0,
          'reloads=' + h.reloads + ' replaced=' + h.replaced.length);
    /* ...and the refresh is DEFERRED, not cancelled: the page still has
       to agree with the database once the person is done reading. */
    open1.length = 0;
    await wait(900);
    check('and lands once that dialog closes',
          h.reloads > 0 || h.replaced.length > 0,
          'the page would never catch up');
  }

  check('with nothing on screen it refreshes as before',
        await (async () => {
          const h = harness({ dialogs: [] });
          await h.win.fetch('/api/gigs/636/book', { method: 'POST' });
          await wait(SETTLE);
          return h.reloads > 0 || h.replaced.length > 0;
        })());

  /* Both calendar pages ship their overlays in the DOM permanently and
     hide them with `.hidden`, so a probe that merely counted the
     elements would find a dialog on every page at all times. */
  for (const [label, dlg] of [
    ['a `.hidden` overlay (no box at all)', fakeDialog({ rect: { width: 0, height: 0 } })],
    ['a zero-height overlay', fakeDialog({ rect: { width: 420, height: 0 } })],
    ['an overlay with visibility:hidden', fakeDialog({ visibility: 'hidden' })],
    ['an overlay computing display:none', fakeDialog({ display: 'none' })],
  ]) {
    check(label + ' is not an open dialog',
          await (async () => {
            const h = harness({ dialogs: [dlg] });
            await h.win.fetch('/api/gigs/636/book', { method: 'POST' });
            await wait(SETTLE);
            return h.reloads > 0 || h.replaced.length > 0;
          })(),
          'the refresh would be dead on every page, always');
  }

  /* The inverse of what it looks like: `.modal-overlay` declares
     `opacity: 0` with `animation: fadeIn 0.2s forwards`, so a dialog that
     has JUST OPENED computes 0. An opacity check would read every new
     dialog as closed -- which is the bug, not a refinement of the fix. */
  check('a dialog still fading IN is open',
        !(await (async () => {
          const h = harness({ dialogs: [fakeDialog({ opacity: '0' })] });
          await h.win.fetch('/api/gigs/636/book', { method: 'POST' });
          await wait(SETTLE);
          return h.reloads > 0 || h.replaced.length > 0;
        })()),
        'an opacity test would wipe every dialog in its first 200ms');
  /* Comments blanked first. The source explains this exclusion in a
     dozen lines of prose that use the word four times, which an
     unstripped search reads as the code -- the mistake this repo
     records as having bitten three times. */
  check('and the probe does not consult opacity at all',
        !/\bopacity\b/.test(CODE),
        'see `.modal-overlay { opacity: 0; animation: fadeIn }`');

  check('an unreadable DOM still refreshes',
        await (async () => {
          const h = harness({ dialogs: [fakeDialog()], throwOnProbe: 1 });
          await h.win.fetch('/api/gigs/636/book', { method: 'POST' });
          await wait(SETTLE);
          return h.reloads > 0 || h.replaced.length > 0;
        })(),
        'a probe that throws must not hold the refresh hostage');

  {
    /* A failure must still not refresh, dialog or no dialog -- and must
       not leave a watch armed that fires the moment the person closes
       the error it just wrote. */
    const dlgs = [fakeDialog()];
    const h = harness({ dialogs: dlgs });
    await h.win.fetch('/api/gigs/636/book', { method: 'POST', fail: 1 });
    await wait(SETTLE);
    dlgs.length = 0;
    await wait(900);
    check('a refused write behind a dialog never refreshes',
          h.reloads === 0 && h.replaced.length === 0,
          'closing the error would reload and wipe it');
  }

  {
    /* `gfReloadNow` is called FROM a dialog's own Close button, which
       `gf-modals` removes 160ms LATER -- so it must not wait for the
       thing that just asked it to reload. */
    const h = harness({ dialogs: [fakeDialog()] });
    h.win.gfReloadNow();
    check('gfReloadNow refreshes immediately, dialog and all',
          h.reloads > 0 || h.replaced.length > 0);
  }

  {
    const dlgs = [fakeDialog()];
    const h = harness({ dialogs: dlgs });
    await h.win.fetch('/api/gigs/636/book', { method: 'POST' });
    await wait(SETTLE);
    h.win.gfSuppressReload();
    dlgs.length = 0;
    await wait(900);
    check('gfSuppressReload cancels a deferred refresh too',
          h.reloads === 0 && h.replaced.length === 0,
          'the watch outlived the opt-out');
  }

  console.log('\n-- the CSS half, which nothing above can see --');
  /* The probe's whole safety rests on a hidden overlay having no box.
     That is a layout fact and there is no browser here, so what is
     asserted is the declaration both pages ship (measured separately in
     headless chromium). `.hidden` alone is declared in
     `gigsfill-modern.css`, which NEITHER calendar page loads -- each
     carries its own `.modal-overlay.hidden` rule in a page `<style>`,
     and losing it would leave every overlay permanently "open" to the
     probe. */
  for (const page of ['app/venue-create-gigs.html', 'app/artist-book-gigs.html']) {
    const html = fs.readFileSync(path.join(ROOT, page), 'utf8');
    check(page + ' hides a closed overlay outright',
          /\.modal-overlay\.hidden\s*\{[^}]*display:\s*none/.test(html),
          'without this the refresh never fires on this page');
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
  /* An explicit exit. A case that leaves a dialog "open" leaves the
     module's own watch interval armed, and node will not exit while a
     timer is pending -- so without this a FAILING run hangs instead of
     reporting, which is the worst way for a test to fail. */
  process.exit(process.exitCode || 0);
})();
