/**
 * The gig modal asks the artists it names, without sending the venue away.
 *
 * 2026-11-23, the owner, on the two buttons that used to be there:
 *
 *   *"draft gig gig modal, Find artists to add / My Artists, these
 *   buttons arent doing what i want. they remove user from this page and
 *   dont think they can choose artists to notify...lets rethink these
 *   buttons"*
 *
 * Both complaints were right, and on a draft they compounded. Every
 * per-act Ask and Offer in that panel is refused on a draft -- an act
 * cannot see an unpublished date -- so the two navigation buttons were
 * the ONLY live controls on the one screen that could not ask anybody.
 * The screen's entire offer was a way out of itself.
 *
 * So the row carries the gesture now: pick who to email, and on a draft
 * publish as part of the same step. This file drives
 * `window._gmAskArtists` against a stubbed transport and asserts the two
 * calls, their order, and that the modal stays put.
 *
 * Run: node tests/js/the_modal_asks_in_place.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const ROWSRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-lineup-row.js'), 'utf8');
const MODAL = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gig-modal.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
/* A crash must never be able to print ALL PASS. */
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
  else console.log('\nALL PASS');
});

const GIG_ID = 900;
const VENUE_ID = 20;

function chaseAct(over) {
  return Object.assign({
    artist_id: 410, artist_name: 'Not Replied',
    artist_type: 'Live Band', band_formats: 'Full Band', styles: 'Rock',
    city: 'Shawnee', state: 'KS',
    matches_a_slot: true, can_nudge: true, nudged_at: null,
    matching_slots: [{ slot_id: 9701, slot_number: 1,
                       start_time: '19:00', end_time: '21:00' }],
  }, over || {});
}

/* One window, loaded the way the venue page loads it, with the roster
 * mounted for real -- so `_rosterData` and `_rosterMount` are whatever
 * the module itself put there rather than values a test poked in.
 */
async function build(opts) {
  opts = opts || {};
  const dom = new JSDOM(`<!doctype html><html><body>
    <div class="modal-overlay" id="gigModal"></div>
    <div id="box"></div>
  </body></html>`, {
    url: 'http://localhost/app/venue-create-gigs.html?venue_id=' + VENUE_ID,
    runScripts: 'outside-only', pretendToBeVisual: true,
  });
  const w = dom.window;
  w.venueId = VENUE_ID;
  /* The venue page's own functions. Their presence is what tells the
     shared module it is on the venue side at all. */
  w.gfFindArtistsForGig = function () {};
  w.switchTab = function () {};
  w.invalidateGigs = function () { w.__invalidated = true; };
  w.renderCalendar = function () { w.__repainted = true; };

  const posts = [];
  w.__posts = posts;
  w.__fetches = 0;
  w.fetch = async (url, init) => {
    w.__fetches += 1;
    if (init && init.method === 'POST') {
      posts.push({ url: String(url), body: JSON.parse(init.body || '{}') });
      if (opts.failPublish && String(url).includes('/gigs/publish')) {
        return { ok: false, status: 409,
                 json: async () => ({ detail: 'Could not publish.' }) };
      }
      if (opts.failAsk && String(url).includes('/ask-dates')) {
        return { ok: false, status: 409,
                 json: async () => ({ detail: 'Nobody can be asked.' }) };
      }
      if (String(url).includes('/ask-dates')) {
        return { ok: true, status: 200,
                 json: async () => (opts.askReport || {
                   ok: true, asked_count: 1,
                   asked: [{ artist_id: 410, artist_name: 'Not Replied' }],
                   cooling_count: 0, failed_count: 0 }) };
      }
      return { ok: true, status: 200, json: async () => ({ published: 1 }) };
    }
    /* The availability GET the panel mounts from. `draftNow` lets the
       refetch answer "published" the second time, which is what really
       happens once the publish lands. */
    const draft = w.__mounted && opts.draftNow === false
      ? false : !!opts.draft;
    w.__mounted = true;
    return {
      ok: true,
      json: async () => ({
        gig_id: GIG_ID, venue_id: VENUE_ID, venue_books: true,
        is_draft: draft, roster: [],
        awaiting: opts.awaiting === undefined
          ? [chaseAct({})] : opts.awaiting,
      }),
    };
  };
  w.eval(ROWSRC);
  w.eval(MODAL);
  await w._gmMountVenueRoster(w.document.getElementById('box'), GIG_ID,
                              VENUE_ID);
  /* The dialog. `showConfirm` is gf-modals' on the real page; here it
     records what it was handed and answers however the case wants. */
  w.__dialogs = [];
  w.showConfirm = function (title, message, onConfirm, onCancel, o) {
    w.__dialogs.push({ title: title, opts: o || {},
                       content: (o && o.content) ? o.content : null });
    if (opts.cancel) { onCancel && onCancel(); return; }
    if (opts.untickAll && o && o.content) {
      o.content.querySelectorAll('input[type=checkbox]')
        .forEach((cb) => { cb.checked = false; });
    }
    onConfirm && onConfirm();
  };
  w.__posts.length = 0;        /* the mount's GET is not a post anyway */
  return w;
}

const shut = (w) =>
  w.document.getElementById('gigModal').classList.contains('hidden');
const status = (w) =>
  (w.document.getElementById('gigRosterStatus') || {}).textContent || '';

(async function main() {
  console.log('\n── a draft publishes and asks, in that order ──');
  {
    const w = await build({ draft: true, draftNow: false });
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    const urls = w.__posts.map((p) => p.url);
    check('it publishes this date',
          urls.some((u) => u.includes('/api/venues/20/gigs/publish')),
          JSON.stringify(urls));
    check('and then asks', urls.some((u) => u.includes('/lineup/ask-dates')),
          JSON.stringify(urls));
    /* ORDER, not just presence. `ask_dates` refuses a draft, so asking
       first is a 409 and a dialog that did nothing -- which is the
       failure this change exists to end. */
    check('publish comes first',
          urls.findIndex((u) => u.includes('/gigs/publish'))
          < urls.findIndex((u) => u.includes('/ask-dates')),
          JSON.stringify(urls));
    /* Read defensively. Not politeness: a mutation run showed that one
       block throwing on `w.__posts[0].body` of an undefined post hid
       EVERY later assertion in this file, so two mutants came back
       "assertion not found" instead of caught. A harness that stops
       early reports a pass it never made. */
    const body = (i) => (w.__posts[i] && w.__posts[i].body) || {};
    check('it publishes only this night',
          JSON.stringify(body(0).gig_ids) === '[900]',
          JSON.stringify(body(0)));
    check('and asks about only this night',
          JSON.stringify(body(1).gig_ids) === '[900]',
          JSON.stringify(body(1)));
    check('naming the artist it was told to',
          JSON.stringify(body(1).artist_ids) === '[410]',
          JSON.stringify(body(1)));
    /* The whole complaint, as an assertion. */
    check('and the modal is still open', !shut(w));
    check('the panel says what happened', /Asked 1 act/.test(status(w)),
          status(w));
    check('the calendar is repainted, because the bubble changed',
          w.__repainted === true && w.__invalidated === true);
    check('the acts are remembered as asked, so the row Ask does not '
          + 'offer a click the cooldown refuses',
          w.gfLineupRow.wasAsked(GIG_ID, 410) === true);
    check('the dialog said it would publish',
          /Publish/.test(w.__dialogs[0].opts.confirmLabel || ''),
          JSON.stringify(w.__dialogs[0].opts.confirmLabel));
  }

  console.log('\n── a published date just asks ──');
  {
    const w = await build({ draft: false });
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    const urls = w.__posts.map((p) => p.url);
    check('nothing is published',
          !urls.some((u) => u.includes('/gigs/publish')),
          JSON.stringify(urls));
    check('and the ask still goes',
          urls.length === 1 && urls[0].includes('/lineup/ask-dates'),
          JSON.stringify(urls));
    check('the confirm does not promise a publish',
          !/Publish/.test(w.__dialogs[0].opts.confirmLabel || ''),
          JSON.stringify(w.__dialogs[0].opts.confirmLabel));
    check('the modal stays open here too', !shut(w));
  }

  console.log('\n── the venue chooses who ──');
  {
    const w = await build({
      draft: false,
      awaiting: [chaseAct({}), chaseAct({ artist_id: 411,
                                          artist_name: 'Second Act' })],
    });
    /* Un-tick the first, which is the owner's actual ask: *"choose
       artists to notify"*, not "notify everybody". */
    w.showConfirm = function (t, m, onConfirm, onCancel, o) {
      const boxes = o.content.querySelectorAll('input[type=checkbox]');
      check('every askable act is listed', boxes.length === 2,
            String(boxes.length));
      check('and all start ticked, which is the common answer',
            [...boxes].every((b) => b.checked));
      boxes[0].checked = false;
      onConfirm();
    };
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    check('only the ticked act is asked',
          JSON.stringify((w.__posts[0] || {}).body
                         && w.__posts[0].body.artist_ids) === '[411]',
          JSON.stringify(w.__posts.map((x) => x.body)));
  }

  console.log('\n── cancel, and nothing at all ──');
  {
    const w = await build({ draft: true, cancel: true });
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    check('nothing is published', w.__posts.length === 0,
          JSON.stringify(w.__posts));
    check('the modal is untouched', !shut(w));
    /* Cancel on a DRAFT is the one that matters: publishing is not
       undoable from this dialog, so a cancel that published anyway would
       put the venue's calendar in front of artists it had just declined
       to show it to. */
    check('and the date is still a draft as far as this panel knows',
          !/Asked/.test(status(w)), status(w));
  }

  console.log('\n── every box un-ticked is not "ask everybody" ──');
  {
    const w = await build({ draft: true, untickAll: true });
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    check('nothing is sent', w.__posts.length === 0,
          JSON.stringify(w.__posts.map((p) => p.url)));
  }

  console.log('\n── a publish that fails does not ask ──');
  {
    const w = await build({ draft: true, failPublish: true });
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    const urls = w.__posts.map((p) => p.url);
    check('the ask is not attempted',
          !urls.some((u) => u.includes('/ask-dates')), JSON.stringify(urls));
    check('and the venue is told why',
          /Could not publish/.test(status(w)), status(w));
    check('the modal stays open so they can read it', !shut(w));
  }

  console.log('\n── the report names the skips ──');
  {
    const w = await build({
      draft: false,
      askReport: { ok: true, asked_count: 1,
                   asked: [{ artist_id: 410 }],
                   cooling_count: 2, failed_count: 1 },
    });
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    /* `ask_dates` builds a report for a reason: a send that quietly
       covered three of the five acts the venue ticked is this feature's
       worst failure. A UI that printed only the success count would undo
       that. */
    check('the cooldown skips are reported', /2 asked in the last 48/
          .test(status(w)), status(w));
    check('and so are the failures', /1 could not be emailed/
          .test(status(w)), status(w));
  }

  console.log('\n── a refused ask is reported, not swallowed ──');
  {
    const w = await build({ draft: false, failAsk: true });
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    check('the server sentence is shown',
          /Nobody can be asked/.test(status(w)), status(w));
  }

  console.log('\n── nobody to ask: no dialog to open ──');
  {
    const w = await build({ draft: false, awaiting: [] });
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    check('no dialog is opened', w.__dialogs.length === 0);
    check('and nothing is sent', w.__posts.length === 0);
  }

  console.log('\n── an act inside its cooldown is not asked ──');
  {
    const w = await build({
      draft: false,
      awaiting: [chaseAct({ can_nudge: false,
                            nudged_at: '2026-11-22 10:00:00' })],
    });
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    check('the dialog is not even offered', w.__dialogs.length === 0);
    check('and no ask is sent', w.__posts.length === 0);
  }
})();
