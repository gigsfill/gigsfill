/* "Preferred Status Revoked/Banned" on the venue's My Artists page.
 *
 * 2026-11-20, the owner: *"venue side, My Artists, we should add 'Preferred
 * Status Revoked/Banned' and put these artists in this button. that way
 * venue user can always easily see who they've revoked or banned."*
 *
 * Two bubbles existed and each hid the artists it was named after:
 *
 *   - Revoked rendered only `${stats.revoked > 0 ? ...}`, and the counter
 *     behind it counted a revoked artist ONLY if `gigs_count > 0` -- so a
 *     venue that revoked somebody it had never booked (Aztec / Fridays
 *     Past, 2026-11-20) got no bubble and no row. Exactly the artist the
 *     question is about.
 *   - Banned rendered only `${stats.banned > 0 ? ...}`.
 *
 * Both are now one bubble, rendered unconditionally like Denied, because a
 * bubble reading 0 answers "who have I revoked?" and a missing bubble does
 * not.
 *
 * Driven under jsdom against the real file: the counters, the filter
 * predicate and the template are three separate places to get this wrong,
 * and a string test on any one of them would pass while the page stayed
 * blank.
 *
 * Run: node tests/js/revoked_banned_bubble_dom.js   (needs jsdom)
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const SRC = fs.readFileSync(
  path.resolve(__dirname, '../../app/static/js/my-artists.js'), 'utf8');

let failed = 0;
const ok = (name, cond, extra) => {
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});

/* The roster the endpoint really answers with. Three row SHAPES, which is
   why this is a DOM test: `preferred_artists` rows, the synthetic
   `preferred_status: 'banned'` rows appended for banned artists whose
   preferred row `ban_artist` deleted, and the `non_preferred` rows. */
const A = (over) => Object.assign({
  preferred_id: 1, artist_id: 1, artist_name: 'Nobody',
  artist_city: 'Shawnee', artist_state: 'OK',
  preferred_status: 'approved', is_banned: false,
  gigs: [], gigs_count: 0, waitlist_gig_id: null,
  has_completed_gig: false,
  venue_default_pay_dollars: 0, venue_default_pay_cents: 0,
  venue_default_freq_days: 0,
}, over || {});

const ROSTER = [
  A({ preferred_id: 11, artist_id: 11, artist_name: 'Still Preferred',
      preferred_status: 'approved', gigs_count: 2, has_completed_gig: true,
      gigs: [{ id: 1, date: '2026-10-01', pay: 300, status: 'booked' },
             { id: 2, date: '2026-12-24', pay: 300, status: 'booked' }] }),
  A({ preferred_id: 12, artist_id: 12, artist_name: 'Asking Now',
      preferred_status: 'pending' }),
  A({ preferred_id: 13, artist_id: 13, artist_name: 'Turned Down',
      preferred_status: 'denied' }),
  // The production case: revoked, and never booked here.
  A({ preferred_id: 14, artist_id: 14, artist_name: 'Fridays Past',
      preferred_status: 'revoked', gigs_count: 0, gigs: [] }),
  A({ preferred_id: 15, artist_id: 15, artist_name: 'Revoked With History',
      preferred_status: 'revoked', gigs_count: 1, has_completed_gig: true,
      gigs: [{ id: 3, date: '2026-09-05', pay: 250, status: 'booked' }] }),
  // What the endpoint appends for a ban: no preferred row at all.
  { artist_id: 16, artist_name: 'Banned Outright', preferred_id: null,
    preferred_status: 'banned', is_banned: true, email: 'b@x.test',
    waitlist_gig_id: null, has_completed_gig: false },
  // Defensive: a row carrying BOTH. `ban_artist` deletes the preferred
  // row so this should not occur -- but if it ever does, a banned artist
  // must not be counted or listed as Preferred.
  A({ preferred_id: 17, artist_id: 17, artist_name: 'Banned But Approved',
      preferred_status: 'approved', is_banned: true }),
  A({ preferred_id: null, artist_id: 18, artist_name: 'Played Once',
      preferred_status: 'non_preferred', gigs_count: 1,
      gigs: [{ id: 4, date: '2026-08-02', pay: 150, status: 'booked' }] }),
];

function build(roster) {
  const dom = new JSDOM('<div id="myArtists"></div>', {
    url: 'http://x/app/venue-create-gigs.html?venue_id=21',
    runScripts: 'outside-only',
  });
  const w = dom.window;
  w.fetch = async (url) => ({
    ok: true,
    json: async () => (String(url).includes('preferred-artists-with-gigs')
      ? roster : []),
  });
  w.apiGetSafe = async () => roster;
  w.puts = [];
  w.apiPutSafe = async (url, body) => { w.puts.push({ url: String(url), body: body }); return { ok: true }; };
  /* `api-globals.js` installs these on every page that carries
     my-artists.js. Reproduced in the harness rather than evaluated,
     because that file opens a session-expiry timer and node would never
     exit (the lesson from tests/js/inbox_table_dom.js). */
  w.gfMoneyInput = (el) => {
    var v = String(el.value == null ? '' : el.value).replace(/[^0-9.]/g, '');
    var dot = v.indexOf('.');
    if (dot !== -1) v = v.slice(0, dot + 1) + v.slice(dot + 1, dot + 3).replace(/\./g, '');
    el.value = v;
  };
  w.gfBindMoneyInput = (el) => {
    if (!el || el.dataset.gfMoneyBound === '1') return;
    el.dataset.gfMoneyBound = '1';
    el.addEventListener('input', () => w.gfMoneyInput(el));
  };
  /* The trashcan goes through `showStyledModal`, which lives on the page
     rather than in this file. Stubbed to press the destructive button, so
     the test exercises the handler and not a dialog. */
  w.deleted = [];
  w.apiDeleteSafe = async (url) => { w.deleted.push(String(url)); return { ok: true }; };
  w.closeAllModals = () => {};
  w.showErrorModal = (t, m) => { w.lastError = t + ': ' + m; };
  w.showStyledModal = (title, body, buttons) => {
    w.lastModal = { title: title, body: body };
    const go = (buttons || []).find(b => b.style === 'danger');
    if (go && go.onClick) go.onClick();
  };
  w.eval(SRC);
  return w;
}

const settle = () => new Promise(r => setTimeout(r, 30));
const text = (w) => w.document.getElementById('myArtists').textContent
  .replace(/\s+/g, ' ');

/* The bubble, found by its label rather than by position. */
function bubble(w, label) {
  return Array.from(w.document.querySelectorAll('#myArtists .stat-bubble'))
    .find(d => d.textContent.replace(/\s+/g, ' ').includes(label)) || null;
}
function bubbleCount(w, label) {
  const b = bubble(w, label);
  if (!b) return null;
  return parseInt(b.querySelector('span').textContent.trim(), 10);
}

(async () => {
  const LABEL = 'Preferred Status Revoked/Banned';

  // ── 1. the bubble exists, and says both words ────────────────────────
  let w = build(ROSTER);
  await settle();
  const ma = w.myArtists;
  ok('the page instantiated against the real file', !!ma);

  ok('a "' + LABEL + '" bubble is on the page', !!bubble(w, LABEL),
     '| bubbles: ' + Array.from(
       w.document.querySelectorAll('#myArtists .stat-bubble'))
       .map(d => d.textContent.trim().replace(/\s+/g, ' ')).join(' / '));

  ok('the two separate Revoked / Banned bubbles are gone',
     !bubble(w, 'Preferred Status Revoked<') &&
     !bubble(w, 'Banned Artists'));

  // ── 2. the count covers revoked AND banned, gigs or none ─────────────
  // revoked: Fridays Past (no gigs) + Revoked With History = 2
  // banned:  Banned Outright + Banned But Approved        = 2
  ok('the count is revoked + banned', bubbleCount(w, LABEL) === 4,
     '| got ' + bubbleCount(w, LABEL));

  const stats = ma.calculateStats();
  ok('a revoked artist with NO gigs is counted', stats.revoked === 2,
     '| revoked=' + stats.revoked);
  ok('a banned artist is counted even with a preferred row',
     stats.banned === 2, '| banned=' + stats.banned);
  ok('a banned artist is NOT counted as Preferred', stats.preferred === 1,
     '| preferred=' + stats.preferred);
  ok('revokedOrBanned is the sum',
     stats.revokedOrBanned === stats.revoked + stats.banned);

  // ── 3. clicking it lists them ────────────────────────────────────────
  await ma.toggleFilter('revoked');
  const shown = text(w);
  ok('clicking it shows the revoked artist with no gig history',
     shown.includes('Fridays Past'), '| ' + shown.slice(0, 220));
  ok('clicking it shows the revoked artist with history',
     shown.includes('Revoked With History'));
  ok('clicking it shows the banned artist',
     shown.includes('Banned Outright'));
  ok('clicking it shows a banned-and-approved row too',
     shown.includes('Banned But Approved'));
  ok('clicking it does NOT show the still-preferred artist',
     !shown.includes('Still Preferred'));
  ok('clicking it does NOT show the pending request',
     !shown.includes('Asking Now'));
  ok('clicking it does NOT show the denied artist',
     !shown.includes('Turned Down'));
  ok('clicking it does NOT show a non-preferred artist',
     !shown.includes('Played Once'));

  ok('a banned row carries a Banned badge, not a Preferred one',
     /Banned/.test(shown) && !/Banned But Approved[^]*?Preferred</.test(
       w.document.getElementById('myArtists').innerHTML));

  // ── 4. the Preferred bubble no longer claims a banned artist ─────────
  await ma.toggleFilter('preferred');
  const pref = text(w);
  ok('the Preferred list excludes the banned-and-approved row',
     pref.includes('Still Preferred') &&
     !pref.includes('Banned But Approved'), '| ' + pref.slice(0, 200));

  // ── 5. `banned` still works as a filter key ──────────────────────────
  await ma.toggleFilter('banned');
  const viaAlias = text(w);
  ok('the old `banned` key is still accepted, and shows the same set',
     viaAlias.includes('Banned Outright') &&
     viaAlias.includes('Fridays Past'), '| ' + viaAlias.slice(0, 200));

  // ── 6. a venue with nothing revoked still sees the bubble ────────────
  const w2 = build([ROSTER[0]]);
  await settle();
  ok('the bubble renders at zero, so the question can still be asked',
     !!bubble(w2, LABEL) && bubbleCount(w2, LABEL) === 0,
     '| count=' + bubbleCount(w2, LABEL));
  await w2.myArtists.toggleFilter('revoked');
  ok('and clicking it then says so rather than showing the roster',
     text(w2).includes('No artists match your filters'),
     '| ' + text(w2).slice(0, 160));

  // ── 7. the trashcan: on a settled row, and nowhere else ──────────────
  // 2026-11-20, the owner: *"on each row we should give the venue user a
  // delete/trashcan button so they can remove artists they don't want to
  // see there anymore?"*
  //
  // On revoked and denied rows only. A pending row is a question waiting
  // on this venue and an approved row is a live permission -- the server
  // refuses both, naming Deny and Revoke, and a button that always errors
  // is worse than no button.
  const wT = build(ROSTER);
  await settle();
  const rowHtml = (name) => {
    const cards = Array.from(
      wT.document.querySelectorAll('#myArtists > div > div'));
    const hit = cards.find(d => d.textContent.includes(name));
    return hit ? hit.innerHTML : '';
  };
  const hasTrash = (name) => /forgetPreferred\(/.test(rowHtml(name));

  await wT.myArtists.toggleFilter('revoked');
  ok('a revoked row offers the trashcan', hasTrash('Fridays Past'));
  await wT.myArtists.toggleFilter('denied');
  ok('a denied row offers it too', hasTrash('Turned Down'));
  await wT.myArtists.toggleFilter('preferred');
  ok('an approved row does NOT -- Revoke is the door there',
     !hasTrash('Still Preferred'));
  await wT.myArtists.toggleFilter('pending');
  ok('a pending row does NOT -- Deny is how you answer it',
     !hasTrash('Asking Now'));
  await wT.myArtists.toggleFilter('revoked');
  ok('a banned row does NOT -- its only record IS the ban, so Remove Ban '
     + 'is the button', !hasTrash('Banned Outright') &&
     /unbanArtist\(/.test(rowHtml('Banned Outright')));

  // And it calls the right endpoint, by preferred_id.
  await wT.myArtists.forgetPreferred(14, 'Fridays Past');
  ok('it DELETEs the preferred record by id',
     wT.deleted.length === 1 &&
     wT.deleted[0] === '/api/preferred-artists/14',
     '| ' + JSON.stringify(wT.deleted));
  ok('and it says what will and will not happen before doing it',
     /ask to be a preferred artist again/i.test(wT.lastModal.body) &&
     /unaffected/i.test(wT.lastModal.body),
     '| ' + (wT.lastModal && wT.lastModal.body || '').slice(0, 200));

  // ── 8. the Rate Artist slot holds its place ──────────────────────────
  // 2026-11-21, the owner: *"the first two artists have the 'Rate Artist'
  // button, since they've played a gig. but the new artist Test Artist
  // New, has not, so doesn't have Rate Artist button, so the other fields
  // are moved to the right...Keep the place holder for the Rate Artist
  // button, and either blacken it out... with hover text, "You can't rate
  // this artist until they've played at your venue.""*
  //
  // Rendering nothing let every button to its right slide along, so no two
  // rows lined up. The eligibility rule is real -- a booked slot on a gig
  // whose date has passed, which `reviews.has_completed_gig` decides and
  // the POST enforces -- so the dead twin also answers the question the
  // gap raised.
  const wR = build([
    A({ preferred_id: 21, artist_id: 21, artist_name: 'Has Played',
        preferred_status: 'approved', gigs_count: 1, has_completed_gig: true,
        gigs: [{ id: 7, date: '2026-09-01', pay: 200, status: 'booked' }] }),
    A({ preferred_id: 22, artist_id: 22, artist_name: 'Brand New',
        preferred_status: 'approved', has_completed_gig: false }),
  ]);
  await settle();
  const cardOf = (name) => Array.from(
    wR.document.querySelectorAll('#myArtists > div > div'))
    .find(d => d.textContent.includes(name));

  const played = cardOf('Has Played');
  const fresh = cardOf('Brand New');
  ok('an artist who has played gets the live button',
     !!played.querySelector('button._rateArtistBtn'));
  ok('an artist who has not gets no live button',
     !fresh.querySelector('button._rateArtistBtn'));
  const ph = fresh.querySelector('._rateArtistPlaceholder');
  ok('but the slot is still there, so the row below lines up', !!ph);
  ok('it still reads "Rate Artist", so the column is recognisable',
     ph && /Rate Artist/.test(ph.textContent), ph && ph.textContent);
  ok('it is blacked out rather than invisible',
     ph && /background:\s*rgba\(0,\s*0,\s*0/.test(ph.getAttribute('style') || ''),
     ph && (ph.getAttribute('style') || '').slice(0, 90));
  ok('it says why it cannot be used',
     ph && /until they(&#39;|')ve played at your venue/.test(ph.getAttribute('title') || ''),
     ph && ph.getAttribute('title'));
  ok('and it is not a button, so it cannot be clicked or tabbed to',
     ph && ph.tagName.toLowerCase() === 'span');

  // The thing the owner actually noticed: the row AFTER it keeps its
  // shape. Both action rows hold the same number of slots.
  const slots = (card) => card.querySelectorAll(
    'div[onclick] > button, div[onclick] > span').length;
  ok('both rows hold the same number of action slots',
     slots(played) === slots(fresh),
     '| played=' + slots(played) + ' fresh=' + slots(fresh));

  // ── 9. the pay override is ONE money box ─────────────────────────────
  // 2026-11-21, the owner: *"same page, Override Settings, we have dollar
  // field and cents field. we changed this earlier today, should we change
  // this to one text field, limit 2 digits after the decimal, etc...so
  // it's the same as everywhere else?"*
  //
  // And the two boxes saved SEPARATELY, one PUT per field on blur, so
  // tabbing from dollars to cents stored a half-figure in between.
  const wO = build([
    A({ preferred_id: 31, artist_id: 31, artist_name: 'Has An Override',
        preferred_status: 'approved',
        pay_dollars_override: 250, pay_cents_override: 50 }),
    A({ preferred_id: 32, artist_id: 32, artist_name: 'No Override',
        preferred_status: 'approved' }),
  ]);
  await settle();
  const boxes = Array.from(
    wO.document.querySelectorAll('#myArtists ._payOverrideBox'));
  ok('there is ONE pay box per artist, not two',
     boxes.length === 2 &&
     wO.document.querySelectorAll('[data-field="pay_cents"]').length === 0,
     '| boxes=' + boxes.length);
  ok('an existing override shows as one figure with its cents',
     boxes[0].value === '250.50', '| ' + JSON.stringify(boxes[0].value));
  ok('no override shows BLANK, not 0.00',
     boxes[1].value === '', '| ' + JSON.stringify(boxes[1].value));
  ok('and the blank box says what blank means',
     /placeholder/.test(boxes[1].outerHTML) &&
     /Blank = no override/.test(boxes[1].getAttribute('title') || ''),
     '| ' + (boxes[1].getAttribute('title') || '').slice(0, 60));

  // The shared two-decimal constraint, not a fourth hand-rolled copy.
  ok('the box is bound to the shared money constraint',
     boxes[0].dataset.gfMoneyBound === '1');
  boxes[0].value = '200.5555';
  boxes[0].dispatchEvent(new wO.Event('input', { bubbles: true }));
  ok('so it accepts at most two decimals as you type',
     boxes[0].value === '200.55', '| ' + boxes[0].value);

  // One PUT carrying BOTH columns.
  wO.puts.length = 0;
  await wO.myArtists.savePayOverride(31, '1,250.75');
  ok('saving sends ONE request', wO.puts.length === 1,
     '| ' + JSON.stringify(wO.puts));
  ok('with both columns in it, split by rounding not truncation',
     wO.puts[0].body.pay_dollars_override === 1250 &&
     wO.puts[0].body.pay_cents_override === 75,
     '| ' + JSON.stringify(wO.puts[0].body));

  wO.puts.length = 0;
  await wO.myArtists.savePayOverride(31, '');
  ok('clearing the box clears BOTH columns -- that is "no override"',
     wO.puts[0].body.pay_dollars_override === null &&
     wO.puts[0].body.pay_cents_override === null,
     '| ' + JSON.stringify(wO.puts[0].body));

  wO.puts.length = 0;
  await wO.myArtists.savePayOverride(31, '0');
  ok('and a typed 0 clears it too, because the override is a FLOOR '
     + 'applied with max() and zero can never win',
     wO.puts[0].body.pay_dollars_override === null,
     '| ' + JSON.stringify(wO.puts[0].body));

  wO.puts.length = 0;
  await wO.myArtists.savePayOverride(31, '150.999');
  ok('rounding, not truncating: 150.999 is 151.00, in one place and all',
     wO.puts[0].body.pay_dollars_override === 151 &&
     wO.puts[0].body.pay_cents_override === 0,
     '| ' + JSON.stringify(wO.puts[0].body));

  // ── 10. the default view is unchanged ────────────────────────────────
  const w3 = build(ROSTER);
  await settle();
  const first = text(w3);
  ok('on load it still shows preferred + pending only',
     first.includes('Still Preferred') && first.includes('Asking Now') &&
     !first.includes('Fridays Past'), '| ' + first.slice(0, 200));
})();
