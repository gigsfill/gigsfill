/* The artist's own switch for the weekly update, in the real page.
 *
 * 2026-12-01, the owner, after the weekly update shipped: *"i dont see the
 * setting for weekly update in artist page"*.
 *
 * He was right in the way that matters. The toggle DOES render -- a
 * source-text check confirmed `buildRow(DIGEST_KEY, ...)` is still called,
 * which is exactly the kind of check that looks like coverage and proves
 * nothing. Three real reasons he could not find it:
 *
 *   1. it is not on the artist page at all. `artist-edit.html` carries ZERO
 *      notification settings; the switch lives on user-profile.html's
 *      Notifications tab;
 *   2. inside that tab it sat under a heading reading "Venue Blast Emails",
 *      which stopped describing the first thing under it the moment the
 *      daily digest became a weekly update;
 *   3. the whole block is gated on `hasArtists`, so a user with no act sees
 *      none of it -- correct, but worth pinning so the gate cannot widen.
 *
 * So this drives the REAL page and the REAL script and asserts the row is in
 * the DOM, named, wired to the right notification type, and under a heading
 * that mentions it.
 *
 * Run: node tests/js/the_weekly_update_toggle_is_findable.js   (needs jsdom)
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const PAGE = path.resolve(__dirname, '../../app/user-profile.html');
const SRC = path.resolve(__dirname, '../../app/static/js/user-profile.js');
const TAX = path.resolve(__dirname, '../../app/static/js/gf-taxonomy.js');

let failed = 0;
const ok = (name, cond, extra) => {
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  — ' + extra));
};
process.on('exit', () => {
  if (failed) { console.log('\n' + failed + ' FAILED'); process.exitCode = 1; }
});

function boot(routes) {
  const dom = new JSDOM(fs.readFileSync(PAGE, 'utf8'), {
    url: 'http://x/app/user-profile.html?tab=email',
    runScripts: 'outside-only'
  });
  const win = dom.window;
  win.esc = (s) => String(s === undefined || s === null ? '' : s);
  win.fetch = async (url) => {
    for (const [frag, answer] of routes) {
      if (String(url).indexOf(frag) !== -1) {
        return { ok: answer.ok !== false, status: 200,
                 json: async () => answer.json, text: async () => '' };
      }
    }
    return { ok: true, status: 200, json: async () => ([]), text: async () => '' };
  };
  win.eval(fs.readFileSync(TAX, 'utf8'));
  win.eval(fs.readFileSync(SRC, 'utf8'));
  return win;
}

/* An artist account with no stored preferences at all, which is every real
 * artist on the platform right now: the row has to be drawn from the
 * DEFAULTS, not from a preference row that happens to exist. */
const ARTIST_ROUTES = [
  ['/api/my/artists', { json: [{ id: 61, name: 'The Act' }] }],
  ['/api/my/venues', { json: [] }],
  ['/api/public/texting-status', { json: { enabled: false } }],
  // Both endpoints return a BARE ARRAY. Wrapping it in {preferences: ...}
  // made the first draft of this file fail with "emailPrefs.find is not a
  // function" -- a harness bug that looked exactly like the reported one.
  ['/api/user-email-preferences', { json: [] }],
  ['/api/user-sms-preferences', { json: [] }],
  ['/api/me', { json: { email: 'act@x.test', first_name: 'A' } }],
];

const wait = (ms) => new Promise(r => setTimeout(r, ms));

(async () => {
  console.log('\n— an artist with no stored preferences —');
  const w = boot(ARTIST_ROUTES);
  await w.loadEmailPreferences();
  await wait(0);

  const pane = w.document.getElementById('artistEmailPreferences');
  ok('the artist notifications pane was filled', !!pane && pane.innerHTML.length > 100,
     pane ? pane.innerHTML.length + ' chars' : 'no pane');

  const html = pane.innerHTML;

  // 1. The row exists, by NAME. This is the assertion the owner's report is.
  ok('a row named "Weekly Gig Update" is on the page',
     html.indexOf('Weekly Gig Update') > -1,
     'the switch is unfindable by its own name');

  // 2. It is a real toggle wired to the type the sender gates on, not just
  //    a label. A label with no input is the shape that reads as present
  //    and does nothing.
  const inputs = Array.from(pane.querySelectorAll('input[type="checkbox"]'));
  const digestInput = inputs.find(i =>
    (i.getAttribute('onchange') || '').indexOf("'open_gig_daily_digest'") > -1);
  ok('it is a working checkbox wired to open_gig_daily_digest',
     !!digestInput,
     'found ' + inputs.length + ' checkboxes, none for the digest');

  // 3. Default ON with no preference row, matching the sender, whose own
  //    check also defaults ON. A UI that defaulted OFF would tell an artist
  //    they were opted out of mail they are in fact being sent.
  ok('with no stored preference it shows ON',
     !!digestInput && digestInput.checked === true,
     digestInput ? 'checked=' + digestInput.checked : 'n/a');

  // 4. The heading above it has to mention it. "Venue Blast Emails" is
  //    where nobody looks for a weekly update, which is reason 2 above.
  const headings = Array.from(pane.querySelectorAll('h3'))
    .map(h => h.textContent.trim());
  const owning = headings.find(h => /gig/i.test(h));
  ok('a heading above it mentions gig emails', !!owning, headings.join(' | '));
  const sectionText = pane.textContent;
  ok('the section intro says the word "weekly"',
     /weekly/i.test(sectionText),
     'nothing in the section scans as being about a weekly email');

  // 5. Nothing still calls it daily, on the page the weekly email links to.
  ok('nothing on the pane still says "daily"',
     !/daily/i.test(sectionText),
     (sectionText.match(/[^.]*daily[^.]*/i) || [''])[0].trim());

  // 6. And the children are hidden when the master is off, which is the
  //    existing contract -- they are filters, not senders.
  const wrap = w.document.getElementById('digestChildrenWrap');
  ok('the window filters sit in their own wrapper', !!wrap);
  ok('they are visible while the master is on',
     !!wrap && wrap.style.display !== 'none',
     wrap ? 'display=' + wrap.style.display : 'n/a');

  console.log('\n— the same account with the update switched OFF —');
  const w2 = boot(ARTIST_ROUTES.map(r =>
    r[0] === '/api/user-email-preferences'
      ? [r[0], { json: [
          { notification_type: 'open_gig_daily_digest', enabled: false }] }]
      : r));
  await w2.loadEmailPreferences();
  await wait(0);
  const pane2 = w2.document.getElementById('artistEmailPreferences');
  const off = Array.from(pane2.querySelectorAll('input[type="checkbox"]'))
    .find(i => (i.getAttribute('onchange') || '')
                 .indexOf("'open_gig_daily_digest'") > -1);
  ok('a stored OFF shows as OFF', !!off && off.checked === false,
     off ? 'checked=' + off.checked : 'no input');
  const wrap2 = w2.document.getElementById('digestChildrenWrap');
  ok('and the window filters are hidden with it',
     !!wrap2 && wrap2.style.display === 'none',
     wrap2 ? 'display=' + wrap2.style.display : 'n/a');

  console.log('\n— a VENUE user, for the venue weekly update —');
  {
    const w4 = boot(ARTIST_ROUTES.map(r =>
      r[0] === '/api/my/artists' ? [r[0], { json: [] }]
      : r[0] === '/api/my/venues' ? [r[0], { json: [{ id: 19, venue_name: 'The Room' }] }]
      : r));
    await w4.loadEmailPreferences();
    await wait(0);
    const pane = w4.document.getElementById('venueEmailPreferences')
              || w4.document.getElementById('artistEmailPreferences');
    const html = pane ? pane.innerHTML : '';
    ok('the venue notifications pane was filled', html.length > 100,
       html.length + ' chars');
    ok('a row named "Weekly Venue Update" is on the page',
       html.indexOf('Weekly Venue Update') > -1,
       'the venue has no switch for the email it gets every Monday');
    const inputs = Array.from(pane ? pane.querySelectorAll('input[type="checkbox"]') : []);
    const vd = inputs.find(i =>
      (i.getAttribute('onchange') || '').indexOf("'venue_weekly_digest'") > -1);
    ok('it is a working checkbox wired to venue_weekly_digest', !!vd,
       'found ' + inputs.length + ' checkboxes, none for the venue update');
    ok('with no stored preference it shows ON', !!vd && vd.checked === true,
       vd ? 'checked=' + vd.checked : 'n/a');
    ok('and it says a quiet week still arrives',
       /quiet week it still arrives/i.test(html),
       'the description does not warn that it comes every Monday regardless');
  }

  console.log('\n— the same venue user with it switched OFF —');
  {
    const w5 = boot(ARTIST_ROUTES.map(r =>
      r[0] === '/api/my/artists' ? [r[0], { json: [] }]
      : r[0] === '/api/my/venues' ? [r[0], { json: [{ id: 19, venue_name: 'The Room' }] }]
      : r[0] === '/api/user-email-preferences' ? [r[0], { json: [
          { notification_type: 'venue_weekly_digest', enabled: false }] }]
      : r));
    await w5.loadEmailPreferences();
    await wait(0);
    const pane = w5.document.getElementById('venueEmailPreferences')
              || w5.document.getElementById('artistEmailPreferences');
    const off = Array.from(pane.querySelectorAll('input[type="checkbox"]'))
      .find(i => (i.getAttribute('onchange') || '')
                   .indexOf("'venue_weekly_digest'") > -1);
    ok('a stored OFF shows as OFF', !!off && off.checked === false,
       off ? 'checked=' + off.checked : 'no input');
  }

  console.log('\n— a user with no act at all —');
  const w3 = boot(ARTIST_ROUTES.map(r =>
    r[0] === '/api/my/artists' ? [r[0], { json: [] }] : r));
  await w3.loadEmailPreferences();
  await wait(0);
  const pane3 = w3.document.getElementById('artistEmailPreferences');
  ok('sees no artist blast section',
     pane3.innerHTML.indexOf('Weekly Gig Update') === -1,
     'the gate on hasArtists has widened');

  if (!failed) console.log('\nall ok');
})();
