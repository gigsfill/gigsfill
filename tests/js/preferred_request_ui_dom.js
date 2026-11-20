/* Two surfaces a preferred-status request lands on.
 *
 * 2026-11-17, from the owner, in one message:
 *
 *   "artist page, Venues tab, shouldn't we list venues that the artist is
 *    asking for preferred status here? It would make sense, displayed
 *    exactly like other venues are, just have the Preferred Pending button
 *    or something"
 *
 *   "Venue page, in Activity Center, I'm showing two events for same
 *    action?" -- with both rows offering Approve/Deny.
 *
 * The pending venue was already in the API response and `filterVenues`
 * already knew the filter; nothing turned it on and there was no bubble to
 * turn it on with. The two activity rows are the venue's notification and
 * the artist's own, which share a notification_type AND a venue_id -- so
 * the venue center's filter, which excluded artist-side rows by TYPE, let
 * the artist's through and rendered it with Approve/Deny.
 *
 * Run: node tests/js/preferred_request_ui_dom.js   (needs jsdom)
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const MV = path.resolve(__dirname, '../../app/static/js/my-venues-redesign.js');
const AC = path.resolve(__dirname, '../../app/static/js/activity-center.js');

let failed = 0;
const ok = (name, cond, extra) => {
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});

const VENUES = [
  { venue_id: 1, venue_name: 'Venue Demo', city: 'Thousand Oaks', state: 'CA',
    status: 'pending', preferred_status: 'pending', gigs_count: 0 },
  { venue_id: 7, venue_name: 'Wolfe Canyon', city: 'Simi Valley', state: 'CA',
    status: 'approved', preferred_status: 'approved', gigs_count: 0 },
  { venue_id: 9, venue_name: 'The Refused Room', city: 'Oxnard', state: 'CA',
    status: 'denied', preferred_status: 'denied', gigs_count: 0 }
];

function mvBoot(venues) {
  const dom = new JSDOM(
    '<div id="myVenuesContainer"></div>',
    { url: 'http://x/app/artist-book-gigs.html?artist_id=38',
      runScripts: 'outside-only' });
  const win = dom.window;
  // Both files are classic scripts: a top-level `class` lands in the global
  // LEXICAL scope, not on `window`, so an eval'd copy has to hand its own
  // class out. `window._MyVenuesRedesignClass` already exists for exactly
  // this reason (switchTab instantiates on demand), and the appended line
  // is the same trick for the other file.
  win.eval(fs.readFileSync(MV, 'utf8'));
  const Klass = win._MyVenuesRedesignClass;
  const inst = new Klass();
  inst.venues = venues.map(v => Object.assign({}, v));
  win.myVenuesRedesign = inst;
  // render() writes into whichever container the page gives it; find the id
  // the class itself looks for rather than assuming.
  return { win: win, inst: inst };
}

(() => {
  // ── 1. The Venues tab ──────────────────────────────────────────────────
  let { win, inst } = mvBoot(VENUES);
  ok('the class is the real one', typeof inst.filterVenues === 'function');
  ok('pending is on by default',
     inst.activeFilters.has('pending') && inst.activeFilters.has('preferred'),
     JSON.stringify(Array.from(inst.activeFilters)));

  const shown = inst.filterVenues().map(v => v.venue_name);
  ok('a venue awaiting an answer is listed',
     shown.indexOf('Venue Demo') !== -1, JSON.stringify(shown));
  ok('alongside the approved ones',
     shown.indexOf('Wolfe Canyon') !== -1, JSON.stringify(shown));
  ok('and a denied one still is not, by default',
     shown.indexOf('The Refused Room') === -1, JSON.stringify(shown));

  const stats = inst.calculateStats();
  ok('the pending count is counted', stats.pending === 1, stats.pending);

  const card = inst.renderVenue(VENUES[0]);
  ok('the card says Preferred Pending', /Preferred Pending/.test(card));
  ok('and not a bare "Pending", which reads as a pending gig',
     !/>Pending</.test(card));
  ok('the card is the same shape as any other venue',
     card.indexOf('Venue Demo') !== -1 &&
     /Thousand Oaks/.test(card));

  // The bubbles are single-select: clicking one narrows to it, and clicking
  // an active one clears every filter (which this screen renders as "all").
  // Not changed here -- just pinned, so "pending is on by default" cannot be
  // mistaken for "pending is stuck on".
  inst.toggleFilter('pending');
  ok('clicking an ACTIVE bubble clears the filters, which shows everything',
     inst.activeFilters.size === 0 &&
     inst.filterVenues().length === 3,
     JSON.stringify(inst.filterVenues().map(v => v.venue_name)));
  inst.toggleFilter('pending');
  ok('clicking it again narrows to pending only',
     JSON.stringify(inst.filterVenues().map(v => v.venue_name)) ===
       '["Venue Demo"]',
     JSON.stringify(inst.filterVenues().map(v => v.venue_name)));
  inst.toggleFilter('denied');
  ok('and another bubble takes over from it',
     JSON.stringify(inst.filterVenues().map(v => v.venue_name)) ===
       '["The Refused Room"]',
     JSON.stringify(inst.filterVenues().map(v => v.venue_name)));

  // ── 2. The Activity Center ─────────────────────────────────────────────
  // The two rows a request writes, exactly as the endpoint stores them.
  const VENUE_SIDE = {
    id: 1658, notification_type: 'preferred_request',
    title: 'New Preferred Artist Request',
    message: 'Test Artist New has requested to become a preferred artist at Venue Demo.',
    venue_id: 1, artist_id: 38, entity_type: 'venue', entity_id: 1, is_read: 0
  };
  const ARTIST_SIDE = {
    id: 1659, notification_type: 'preferred_request',
    title: 'Preferred Status Requested',
    message: 'You requested preferred status at Venue Demo.',
    venue_id: 1, artist_id: 38, entity_type: 'artist', entity_id: 38, is_read: 0
  };

  function acBoot(entityType, entityId, rows) {
    const dom = new JSDOM(
      '<div id="activityCenter"></div>',
      { url: 'http://x/app/x.html', runScripts: 'outside-only' });
    const win = dom.window;
    win.fetch = async () => ({ ok: true, json: async () => rows });
    win.eval(fs.readFileSync(AC, 'utf8') +
             ';window.__ActivityCenter = ActivityCenter;');
    const ac = new win.__ActivityCenter('activityCenter', entityId, entityType);
    // render/displayFiltered touch a lot of page furniture that is not what
    // this test is about; the filtering is.
    ac.render = function () {};
    ac.displayFiltered = function () {};
    return ac;
  }

  return Promise.resolve().then(async () => {
    let ac = acBoot('venue', 1, [VENUE_SIDE, ARTIST_SIDE]);
    await ac.loadNotifications();
    ok('the venue sees ONE event for one action',
       ac.notifications.length === 1,
       JSON.stringify(ac.notifications.map(n => n.title)));
    ok('and it is the one it can act on',
       ac.notifications[0] && ac.notifications[0].title === 'New Preferred Artist Request');

    ac = acBoot('artist', 38, [VENUE_SIDE, ARTIST_SIDE]);
    await ac.loadNotifications();
    ok('the artist sees ONE event too', ac.notifications.length === 1,
       JSON.stringify(ac.notifications.map(n => n.title)));
    ok('and it is their own',
       ac.notifications[0] && ac.notifications[0].title === 'Preferred Status Requested');

    // A different venue must not see it at all.
    ac = acBoot('venue', 99, [VENUE_SIDE, ARTIST_SIDE]);
    await ac.loadNotifications();
    ok('another venue sees neither', ac.notifications.length === 0,
       JSON.stringify(ac.notifications.map(n => n.title)));

    // Rows written before entity_type existed must keep working: the old
    // heuristics are still the fallback.
    const LEGACY_VENUE = Object.assign({}, VENUE_SIDE,
      { entity_type: null, entity_id: null });
    const LEGACY_ARTIST = Object.assign({}, ARTIST_SIDE,
      { entity_type: null, entity_id: null });
    ac = acBoot('artist', 38, [LEGACY_VENUE, LEGACY_ARTIST]);
    await ac.loadNotifications();
    ok('a legacy pair still resolves on the artist side',
       ac.notifications.length === 1 &&
       ac.notifications[0].title === 'Preferred Status Requested',
       JSON.stringify(ac.notifications.map(n => n.title)));

    // ...and on the VENUE side, which is where the doubled event was
    // reported -- twice. Stamping entity_type fixed only rows written after
    // it; the two being looked at carried NULL and landed in the legacy
    // path, where the venue filter checked TYPE while its own comment said
    // TITLE. Both rows share the type, so it let the artist's through.
    ac = acBoot('venue', 1, [LEGACY_VENUE, LEGACY_ARTIST]);
    await ac.loadNotifications();
    ok('a legacy pair resolves on the venue side too',
       ac.notifications.length === 1 &&
       ac.notifications[0].title === 'New Preferred Artist Request',
       JSON.stringify(ac.notifications.map(n => n.title)));

    // A user-level notification is shown wherever you are standing.
    const INVITE = { id: 2000, notification_type: 'entity_invite',
                     title: 'You were invited', message: 'x',
                     venue_id: null, artist_id: null,
                     entity_type: 'venue', entity_id: 4, action_token: 'tok' };
    ac = acBoot('artist', 38, [INVITE]);
    await ac.loadNotifications();
    ok('an invite is still shown on the other side',
       ac.notifications.length === 1, JSON.stringify(ac.notifications));
  });
})();
