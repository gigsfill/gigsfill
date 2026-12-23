/**
 * Everything about artists lives on the My Artists tab.
 *
 * 2026-11-24, the owner, having hunted for the button: *"where is the
 * Invite Artists button on the Venue page? I see it in the upper right
 * corner drop down menu, but i thought we had it listed on the My Artists
 * tab page too?"* — then: *"put it in the right corner of that page, on
 * the same line as 'My Artists' and the three buttons... Then, should we
 * combine this page with the Invite Artists tab under Settings? so
 * anthing dealing with Artists are on one page, 'My Artists' tab? this
 * makes the most sense. Maybe have 2 sections on this page, the first is
 * My Artists that we have now, show 10 artists, then have the page
 * scrolling...then below this in a new section have the current 'Invite
 * Artists' page that is now under Settings/Invite Artists."*
 *
 * It had never been on that page. The two live entry points were the user
 * dropdown and Settings → Invite Artists — buried under a tab called
 * "Settings", which is why it felt like it should be here. What IS on
 * this page is a per-artist "Invite as Preferred Artist", a different job
 * with a nearly identical name.
 *
 * The move keeps every element id, so `loadInvitedArtists` works
 * untouched; only its trigger moved onto `switchTab('artists')`.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const PAGE = fs.readFileSync(
  path.join(ROOT, 'app/venue-create-gigs.html'), 'utf8');
const MA = fs.readFileSync(
  path.join(ROOT, 'app/static/js/my-artists.js'), 'utf8');
const INIT = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-create-gigs-init.js'), 'utf8');

/* One function out of a big file, by balanced braces. */
function fn(src, header) {
  const i = src.indexOf(header);
  if (i < 0) throw new Error('not found: ' + header);
  let depth = 0, started = false;
  for (let j = i; j < src.length; j++) {
    const c = src[j];
    if (c === '{') { depth++; started = true; }
    else if (c === '}') {
      depth--;
      if (started && depth === 0) return src.slice(i, j + 1);
    }
  }
  throw new Error('unbalanced: ' + header);
}

let failures = 0;
function check(name, cond, extra) {
  if (cond) { console.log('  ok   ' + name); }
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
let crashed = null;
process.on('uncaughtException', (e) => { crashed = e; process.exitCode = 1; });
process.on('unhandledRejection', (e) => { crashed = e; process.exitCode = 1; });
process.on('exit', () => {
  if (crashed) {
    console.log('\nCRASHED after ' + failures + ' recorded failure(s): '
                + (crashed && crashed.stack || crashed));
    process.exitCode = 1;
    return;
  }
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else { console.log('\nALL PASS'); }
});

function roster(n) {
  const out = [];
  for (let i = 1; i <= n; i++) {
    /* `filterArtists` keys off `preferred_status`, and the default
       filters are preferred+pending -- a roster built with the wrong key
       renders zero rows and every assertion about the cap passes
       vacuously. */
    out.push({ artist_id: i, artist_name: 'Act ' + i,
               preferred_status: 'approved', gigs_count: 0,
               gigs: [], past_gigs: [] });
  }
  return out;
}

/* The real page markup, scripts stripped, with only what the roster
   renderer touches supplied. */
function page() {
  return PAGE.replace(/<script\s+src=[^>]*><\/script>/g, '')
             .replace(/<script>[\s\S]*?<\/script>/g, '');
}

async function open(opts) {
  opts = opts || {};
  const dom = new JSDOM(page(), {
    url: 'https://gigsfill.com/app/venue-create-gigs.html?venue_id=7',
    runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  const calls = { invited: [], modalOpens: 0, fetched: [] };

  w.fetch = async (url) => {
    calls.fetched.push(String(url));
    return { ok: true, json: async () => roster(opts.count === undefined ? 3 : opts.count) };
  };
  w.openInviteArtistsModal = () => { calls.modalOpens++; };
  w.loadInvitedArtists = (vid) => { calls.invited.push(vid); };
  w.apiGetSafe = async () => ({});
  w.apiPostSafe = async () => ({});
  w.showStyledModal = () => {};
  w.showErrorModal = () => {};
  w.venueId = '7';

  w.eval(MA);
  for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0));
  return { w, calls };
}

const $ = (w, id) => w.document.getElementById(id);
const rows = (w) => w.document.querySelectorAll('[onclick*="toggleFilter"]').length;
const header = (w) => $(w, 'myArtists').querySelector('div');

(async () => {
  console.log('\n-- exactly ONE Invite Artists button on the page --');
  {
    /* It was put on the roster header on request and taken off the same
       day, once both sections shared the page: *"lose the Invite Artist
       button in the top section, no need to have it twice."* So this
       asserts the COUNT, not just the presence -- the failure being
       guarded is two of them, which is what the owner saw. */
    const { w } = await open();
    const all = Array.from(w.document
      .querySelectorAll('[onclick*="openInviteArtistsModal"]'));
    check('one on the page, not two', all.length === 1,
          all.map((b) => b.textContent.trim()).join(' | '));
    check('none in the roster header',
          !$(w, 'myArtists').querySelector('[onclick*="openInviteArtistsModal"]'));
    const inside = (el, anc) => { while (el) { if (el === anc) return true; el = el.parentElement; } return false; };
    check('the one that stays is beside the invited list',
          inside(all[0], $(w, 'artists-tab'))
          && !inside(all[0], $(w, 'myArtists')),
          all[0].getAttribute('onclick'));
    check('wired to the shared invite modal',
          (all[0].getAttribute('onclick') || '')
            .indexOf('openInviteArtistsModal') === 0,
          all[0].getAttribute('onclick'));
    check('and the roster heading still leads its row',
          header(w).querySelector('h2').textContent.trim() === 'My Artists');
  }

  console.log('\n-- ten rows, then the rest behind one click --');
  {
    const { w } = await open({ count: 25 });
    const shown = () => $(w, 'myArtists')
      .querySelectorAll('[onclick*="toggleExpand"], .artist-row').length;
    const more = () => Array.from($(w, 'myArtists').querySelectorAll('button'))
      .filter((b) => /Show \d+ more/.test(b.textContent))[0];
    /* Positive control first: if the fixture does not render rows, every
       assertion below passes for the wrong reason. */
    check('the roster rendered rows at all',
          /Act 1</.test($(w, 'myArtists').innerHTML),
          $(w, 'myArtists').innerHTML.slice(0, 200));
    check('only ten of the twenty-five are on screen',
          /Act 10</.test($(w, 'myArtists').innerHTML)
          && !/Act 11</.test($(w, 'myArtists').innerHTML),
          'Act10=' + /Act 10</.test($(w, 'myArtists').innerHTML)
          + ' Act11=' + /Act 11</.test($(w, 'myArtists').innerHTML));
    check('a "show more" control appears', !!more(),
          Array.from($(w, 'myArtists').querySelectorAll('button'))
            .map((b) => b.textContent.trim()).join(' | '));
    check('it names how many are hidden', /Show 15 more artists/.test(
            more().textContent), more().textContent.trim());
    /* The toggle is an inline onclick too, so call the method the
       attribute names. */
    w.myArtists.toggleShowAll();
    await new Promise((r) => setTimeout(r, 0));
    check('expanding shows the rest',
          /Act 25</.test($(w, 'myArtists').innerHTML),
          'Act25=' + /Act 25</.test($(w, 'myArtists').innerHTML));
    const fewer = Array.from($(w, 'myArtists').querySelectorAll('button'))
      .filter((b) => /Show fewer/.test(b.textContent))[0];
    check('expanding offers to collapse again', !!fewer);
    check('and the show-more control is gone', !more());
  }

  console.log('\n-- a short roster needs no control --');
  {
    const { w } = await open({ count: 4 });
    const any = Array.from($(w, 'myArtists').querySelectorAll('button'))
      .filter((b) => /Show \d+ more|Show fewer/.test(b.textContent));
    check('no show-more, no show-fewer', any.length === 0,
          any.map((b) => b.textContent.trim()).join(' | '));
  }

  console.log('\n-- exactly ten needs no control either --');
  {
    const { w } = await open({ count: 10 });
    const any = Array.from($(w, 'myArtists').querySelectorAll('button'))
      .filter((b) => /Show \d+ more|Show fewer/.test(b.textContent));
    check('boundary: ten is not "more"', any.length === 0,
          any.map((b) => b.textContent.trim()).join(' | '));
  }

  console.log('\n-- Invited Artists moved onto this tab --');
  {
    const { w } = await open();
    const d = w.document;
    const inside = (el, anc) => { while (el) { if (el === anc) return true; el = el.parentElement; } return false; };
    check('the invited list is in the artists tab',
          inside($(w, 'invitedArtistsList'), $(w, 'artists-tab')));
    check('and not in the Settings tab any more',
          !inside($(w, 'invitedArtistsList'), $(w, 'emailcenter-tab')));
    check('its counters came with it',
          !!$(w, 'invTotalCount') && !!$(w, 'invPendingCount')
          && !!$(w, 'invSignedUpCount'));
    check('the old sub-tab panel is gone', !$(w, 'ec-inviteartists'));
    check('and so is its sub-tab button',
          !d.querySelector('[onclick*="switchEmailSubTab(\'inviteartists\'"]'));
    /* The other Settings sub-tabs are untouched. Asserted by NAME rather
       than by count (2026-12-23): this was `length === 3`, which pins the
       number of sub-tabs that happened to be left after Invite Artists was
       removed -- so adding Licensing reddened a test about a different
       feature, and a future removal of one of the three would keep it
       green if something else were added in the same change. The property
       is which panels are reachable, not how many. */
    ['preferences', 'notifications', 'sendemail'].forEach(function (name) {
      check('the ' + name + ' sub-tab is still reachable',
            !!d.querySelector('[onclick*="switchEmailSubTab(\'' + name + '\'"]')
            && !!$(w, 'ec-' + name));
    });
    /* `lineup-tab` is NOT in this list any more: the Gig Line-Up tab
       became a collapsible section at the top of the Calendar page on
       2026-12-04, so the panel is `#lineupSectionBody` and there is no
       tab button. Asserted positively below rather than just dropped,
       so this check still fails if the board loses its home. */
    check('every other tab panel still exists',
          ['calendar-tab', 'activity-tab', 'emailcenter-tab',
           'users-tab', 'payments-tab', 'analytics-tab', 'taxes-tab']
            .every((id) => !!$(w, id)));
    check('and the Line-Up board lives in the calendar section now',
          !$(w, 'lineup-tab') && !!$(w, 'lineupSectionBody')
          && !!$(w, 'lineupBody'));
  }

  console.log('\n-- opening the tab loads the invited list --');
  {
    /* The DOM moved, so its loader has to be triggered from the new home
       or the section renders into nothing. */
    const dom = new JSDOM(page(), {
      url: 'https://gigsfill.com/app/venue-create-gigs.html?venue_id=7',
      runScripts: 'outside-only', pretendToBeVisual: true });
    const w = dom.window;
    const got = [];
    w.loadInvitedArtists = (vid) => { got.push(vid); };
    w.fetch = async () => ({ ok: true, json: async () => ({}) });
    w.apiGetSafe = async () => ({});
    w.apiPostSafe = async () => ({});
    w.showStyledModal = () => {};
    w.showErrorModal = () => {};
    /* Just `switchTab`, sliced to its own braces: the whole init file
       boots the Activity Center and other page machinery, and eval'ing it
       here fails on `ActivityCenter is not defined`. Brace-matched rather
       than cut to the next `function`, which would truncate or overrun
       (CLAUDE.md: slice to braces, never to the next definition). */
    /* switchTab touches a few of the page's other loaders; stub the
       ones it calls so the assertion is about the artists branch. */
    ['loadPaymentNotice', 'loadActivityCenter', 'loadAnalytics',
     'loadTaxSettings', 'loadUsers', 'initEmailCenterForVenue',
     'loadLineupTab'].forEach((k) => { w[k] = () => {}; });
    w.eval(fn(INIT, 'function switchTab('));
    w.switchTab('artists');
    check('switchTab("artists") asks for the invited list',
          got.length === 1 && String(got[0]) === '7', JSON.stringify(got));
    w.switchTab('payments');
    check('and another tab does not', got.length === 1, JSON.stringify(got));
  }
})();
