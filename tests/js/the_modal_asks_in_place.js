/**
 * The gig modal asks the artists it names, and does not publish.
 *
 * 2026-11-23, in two rounds. First, on the two buttons that panel used
 * to carry:
 *
 *   *"draft gig gig modal, Find artists to add / My Artists, these
 *   buttons arent doing what i want. they remove user from this page and
 *   dont think they can choose artists to notify."*
 *
 * So the row got the gesture itself -- a multi-select ask -- and, on a
 * draft, published first so the ask was possible at all. Then:
 *
 *   *"At the bottom of this modal is 'Publish This Gig' button, but
 *   clicking it just publishes it, when at the top we have the 'Ask
 *   Artists About This Date' button, so it's confusing... we need to get
 *   these buttons and functions in line with each other."*
 *
 * Right: two buttons in one window that both published, one doing more.
 * They are split by what they are ABOUT, which is how the window is
 * already laid out -- the top panel is PEOPLE, the bottom is the GIG's
 * own state. So:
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
let ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
/* Three guards, and the third was earned. A crash must not print ALL
   PASS -- but `main()` is async, so an exception in it rejects a promise
   and node reports that AFTER the event loop drains, which means 'exit'
   can fire first and print a verdict over a run that executed nothing.
   That happened on 2026-11-23: a stub stopped resolving the dialog, the
   await hung, and this file reported ALL PASS having run ZERO
   assertions. Hence the explicit `.catch` at the bottom and this floor. */
const MIN_CHECKS = 50;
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
  if (ran < MIN_CHECKS) {
    console.log('\nONLY ' + ran + ' of ' + MIN_CHECKS + ' assertions ran '
                + '-- the file stopped early, so a pass means nothing');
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

/* The dialog passes its own `buttons` array, which is how the publish
 * variant gets a third answer. A stub that called `onConfirm` would
 * never resolve -- that is the hang described above -- so it clicks a
 * real button by its label, the way a person does. */
function clickButton(o, label) {
  const b = (o.buttons || []).find((x) => new RegExp(label, 'i').test(x.text));
  if (!b) {
    /* A FAILED ASSERTION, not a throw. Three mutants that removed a
       button crashed this harness instead of failing it, and the runner
       then reported "invalid mutant" where the honest answer was
       "caught, bluntly". A crash also stops every later block in the
       file, which is how a harness lies by omission. */
    check('a button matching /' + label + '/ exists', false,
          JSON.stringify((o.buttons || []).map((x) => x.text)));
    const cancel = (o.buttons || [])
      .find((x) => /cancel/i.test(x.text));
    if (cancel) cancel.onClick();
    return;
  }
  b.onClick();
}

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
  w.gfFindArtistsForGig = function () {};
  w.switchTab = function () {};
  w.invalidateGigs = function () { w.__invalidated = true; };
  w.renderCalendar = function () { w.__repainted = true; };

  const posts = [];
  w.__posts = posts;
  w.fetch = async (url, init) => {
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
      return { ok: true, status: 200,
               json: async () => (opts.askReport || {
                 ok: true, asked_count: 1,
                 asked: [{ artist_id: 410, artist_name: 'Not Replied' }],
                 cooling_count: 0, failed_count: 0 }) };
    }
    return {
      ok: true,
      json: async () => ({
        gig_id: GIG_ID, venue_id: VENUE_ID, venue_books: true,
        is_draft: !!opts.draft, roster: [],
        awaiting: opts.awaiting === undefined
          ? [chaseAct({})] : opts.awaiting,
      }),
    };
  };
  w.eval(ROWSRC);
  w.eval(MODAL);
  await w._gmMountVenueRoster(w.document.getElementById('box'), GIG_ID,
                              VENUE_ID);
  w.__dialogs = [];
  w.showConfirm = function (title, message, onConfirm, onCancel, o) {
    w.__dialogs.push({ title: title, opts: o || {} });
    clickButton(o, opts.press || 'Send Asks');
  };
  /* The chase list is a collapsed disclosure and the controls live
     inside it, so a test reading the collapsed panel reads the toggle
     button and nothing else. Opened through the real handler. */
  if ((opts.awaiting === undefined ? 1 : opts.awaiting.length)
      && !opts.leaveCollapsed) {
    w._gmAwaitingToggle();
  }
  posts.length = 0;
  return w;
}

const shut = (w) =>
  w.document.getElementById('gigModal').classList.contains('hidden');
const status = (w) =>
  (w.document.getElementById('gigRosterStatus') || {}).textContent || '';
const panel = (w) =>
  w.document.getElementById('box').innerHTML.replace(/<[^>]*>/g, ' ')
    .replace(/\s+/g, ' ').replace(/&amp;/g, '&');

(async function main() {
  console.log('\n── a published date is only asked about ──');
  {
    const w = await build({ draft: false });
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    const urls = w.__posts.map((p) => p.url);
    check('one call, to the ask', urls.length === 1
          && urls[0].includes('/lineup/ask-dates'), JSON.stringify(urls));
    /* Nothing to publish, so nothing is published. The publish happens
       only on a draft, where the button says it will. */
    check('an already-published date is not published again',
          !urls.some((u) => u.includes('/publish')), JSON.stringify(urls));
    /* Guarded: an unguarded `w.__posts[0].body` crashed this file under
       a mutant that stopped anything being sent, which stopped every
       later block -- the harness lying by omission. */
    const body = (w.__posts[0] || {}).body || {};
    check('about only this night',
          JSON.stringify(body.gig_ids) === '[900]', JSON.stringify(body));
    check('naming the artist it was told to',
          JSON.stringify(body.artist_ids) === '[410]', JSON.stringify(body));
    check('and the modal is still open', !shut(w));
    check('the panel says what happened', /Asked 1 act/.test(status(w)),
          status(w));
    check('the acts are remembered as asked',
          w.gfLineupRow.wasAsked(GIG_ID, 410) === true);
    check('the calendar is repainted',
          w.__repainted === true && w.__invalidated === true);
  }

  console.log('\n── a draft offers no ask, and the handler still works ──');
  {
    const w = await build({ draft: true, press: 'Publish & Ask' });
    const T = w.gfLineupRow.TEXT;
    /* 2026-11-23, the owner: *"why do we need the button towards the
       top 'Publish & Ask About This Date', it's redundant."* It was:
       the bottom `#publishGigBtn` opens the same dialog and sends the
       same asks, and that button is shown on exactly the draft state
       this one was. So the panel offers no ask here at all -- both
       spellings are checked, since either is how it could come back. */
    check('the panel offers no ask on a draft',
          !panel(w).includes(T.publishAndAskLabel)
          && !panel(w).includes(T.askTheseLabel), panel(w).slice(-320));
    /* THE SEARCH WENT TOO, on 2026-12-04: *"On Draft Gig modal also
       remove the button 'Search For New Artists', and remove the
       'Available For This Date' section at the top, again, nobody sees
       this gig so there won't be any artists listed anyway."* It led to
       inviting somebody, which a draft cannot do. So the panel is not
       merely button-less, it is absent. */
    check('the draft panel offers no artist search',
          !panel(w).includes(T.findArtistsLabel), panel(w).slice(-320));
    /* By HANDLER as well as by label, because a button carrying a third
       spelling of the same gesture would pass a label check and still be
       there. A draft's modal wires NOTHING in this panel now. */
    check('and wires nothing at all in that panel',
          [...new Set([...panel(w).matchAll(
            /onclick="window\.([A-Za-z_]\w*)\(/g)].map((m) => m[1]))]
            .length === 0,
          panel(w).slice(-320));

    /* The handler's publish-first branch is kept as a belt and is
       asserted directly, because nothing in the UI reaches it now. It
       is what makes restoring a draft ask a one-line change instead of
       a 409: an artist cannot answer about a date it cannot see, so
       asking from a draft has to publish first or not happen. */

    await w._gmAskArtists(VENUE_ID, GIG_ID);
    const urls = w.__posts.map((p) => p.url);
    check('it publishes this date',
          urls.some((u) => u.includes('/api/venues/20/gigs/publish')),
          JSON.stringify(urls));
    check('and then asks', urls.some((u) => u.includes('/lineup/ask-dates')),
          JSON.stringify(urls));
    /* ORDER, not just presence. `ask_dates` refuses a draft, so asking
       first is a 409 and an email linking to a date nobody can open. */
    check('publish comes first',
          urls.findIndex((u) => u.includes('/gigs/publish'))
          < urls.findIndex((u) => u.includes('/ask-dates')),
          JSON.stringify(urls));
    const body = (i) => (w.__posts[i] && w.__posts[i].body) || {};
    check('it publishes only this night',
          JSON.stringify(body(0).gig_ids) === '[900]', JSON.stringify(body(0)));
    check('and asks about only this night',
          JSON.stringify(body(1).gig_ids) === '[900]', JSON.stringify(body(1)));
    check('the dialog said it would publish',
          /Publish/.test((w.__dialogs[0] || {}).title || ''),
          JSON.stringify((w.__dialogs[0] || {}).title));
    check('and the modal is still open', !shut(w));
  }

  console.log('\n── a publish that fails does not ask ──');
  {
    const w = await build({ draft: true, press: 'Publish & Ask',
                            failPublish: true });
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    const urls = w.__posts.map((p) => p.url);
    check('the ask is not attempted',
          !urls.some((u) => u.includes('/ask-dates')), JSON.stringify(urls));
    /* The venue is NOT told here, and cannot be: `#gigRosterStatus`
       lives inside the availability panel, which a draft no longer
       renders. `say()` looks that element up on every call and no-ops
       when it is absent, so this is a silent no-op rather than a crash
       -- and it is unreachable in the product, because the only button
       that calls `_gmAskArtists` was in that panel. What matters is the
       half that still holds: a failed publish does not go on to ask. */
    check('and nothing is written into a panel that is not there',
          status(w) === '', status(w));
  }

  console.log('\n── the venue chooses who ──');
  {
    const w = await build({
      draft: false,
      awaiting: [chaseAct({}), chaseAct({ artist_id: 411,
                                          artist_name: 'Second Act' })],
    });
    w.showConfirm = function (t, m, onConfirm, onCancel, o) {
      const boxes = o.content.querySelectorAll('input[type=checkbox]');
      check('every askable act is listed', boxes.length === 2,
            String(boxes.length));
      check('and all start ticked, which is the common answer',
            [...boxes].every((b) => b.checked));
      boxes[0].checked = false;
      clickButton(o, 'Send Asks');
    };
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    check('only the ticked act is asked',
          JSON.stringify((w.__posts[0] || {}).body
                         && w.__posts[0].body.artist_ids) === '[411]',
          JSON.stringify(w.__posts.map((x) => x.body)));
  }

  console.log('\n── cancel, and nothing at all ──');
  {
    const w = await build({ draft: false, press: 'Cancel' });
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    check('nothing is sent', w.__posts.length === 0,
          JSON.stringify(w.__posts));
    check('the modal is untouched', !shut(w));
  }

  console.log('\n── every box un-ticked is not "ask everybody" ──');
  {
    const w = await build({ draft: false });
    w.showConfirm = function (t, m, onConfirm, onCancel, o) {
      o.content.querySelectorAll('input[type=checkbox]')
        .forEach((cb) => { cb.checked = false; });
      clickButton(o, 'Send Asks');
    };
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    check('nothing is sent', w.__posts.length === 0,
          JSON.stringify(w.__posts.map((p) => p.url)));
  }

  console.log('\n── the report names the skips ──');
  {
    const w = await build({
      draft: false,
      askReport: { ok: true, asked_count: 1, asked: [{ artist_id: 410 }],
                   cooling_count: 2, failed_count: 1 },
    });
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    /* `ask_dates` builds a report for a reason: a send that quietly
       covered three of the five acts the venue ticked is this feature's
       worst failure. A UI printing only the success count undoes that. */
    check('the cooldown skips are reported',
          /2 asked in the last 48/.test(status(w)), status(w));
    check('and so are the failures',
          /1 could not be emailed/.test(status(w)), status(w));
  }

  console.log('\n── a refused ask is reported, not swallowed ──');
  {
    const w = await build({ draft: false, failAsk: true });
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    check('the server sentence is shown',
          /Nobody can be asked/.test(status(w)), status(w));
    check('and the modal stays open so they can read it', !shut(w));
  }

  console.log('\n── nobody to ask: no dialog, and no button either ──');
  {
    const w = await build({ draft: false, awaiting: [] });
    const T = w.gfLineupRow.TEXT;
    check('no ask button is rendered',
          !panel(w).includes(T.askTheseLabel), panel(w).slice(-260));
    check('the search button still is', panel(w).includes(T.findArtistsLabel));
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
    const T = w.gfLineupRow.TEXT;
    check('no ask button for an act that cannot be asked',
          !panel(w).includes(T.askTheseLabel), panel(w).slice(-260));
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    check('the dialog is not even offered', w.__dialogs.length === 0);
    check('and no ask is sent', w.__posts.length === 0);
  }

  console.log('\n── the dialog names the gesture on its own button ──');
  {
    /* A generic "Confirm" over a publish is what made the old pair
       unreadable, so the confirm carries the label itself -- and the
       ask-only variant must NOT offer a publish. This is now the only
       surface that says "Publish & Ask": the dialog's confirm button,
       which the bottom `#publishGigBtn` opens. */
    const w = await build({ draft: true, press: 'Publish & Ask' });
    const T = w.gfLineupRow.TEXT;
    let seen = null;
    w.showConfirm = function (t, m, c, x, o) {
      seen = o; clickButton(o, 'Cancel');
    };
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    check('cancel publishes nothing', w.__posts.length === 0,
          JSON.stringify(w.__posts.map((p) => p.url)));
    const labels = ((seen || {}).buttons || []).map((b) => b.text);
    check('the draft dialog confirms with the full gesture',
          labels.includes(T.publishAndAskLabel), JSON.stringify(labels));
    check('and offers exactly two answers', labels.length === 2,
          JSON.stringify(labels));

    const w2 = await build({ draft: false });
    let seen2 = null;
    w2.showConfirm = function (t, m, c, x, o) {
      seen2 = o; clickButton(o, 'Cancel');
    };
    await w2._gmAskArtists(VENUE_ID, GIG_ID);
    const labels2 = ((seen2 || {}).buttons || []).map((b) => b.text);
    check('a published date is never offered a publish',
          !labels2.some((x) => /Publish/.test(x)), JSON.stringify(labels2));
  }

  console.log('\n── the dialog says what publishing does, and does not ──');
  {
    /* 2026-11-23, the owner: *"after publishing gig, the user needs to
       now that publishing sends an email to all of their preferred
       artists...so i think we have this backwards."*

       It does not send one. `process_open_gig_notifications` and
       `process_radius_blast` both carry `not_venue_books_sql`, so
       publishing at a hand-booking venue mails nobody -- which is
       exactly why the ask exists. The screen had never said so, and a
       silent Publish button beside one that emails is enough to infer
       the opposite. So the copy has to separate the two consequences in
       as many words. */
    const w = await build({ draft: true, press: 'Publish & Ask' });
    const T = w.gfLineupRow.TEXT;
    let body = '';
    w.showConfirm = function (t, m, c, x, o) {
      body = (o.content && o.content.textContent) || '';
      clickButton(o, 'Cancel');
    };
    await w._gmAskArtists(VENUE_ID, GIG_ID);
    check('the dialog says publishing makes the date visible',
          /visible/i.test(body), body.slice(0, 200));
    check('and that it emails nobody by itself',
          /does not email/i.test(body), body.slice(0, 200));
    check('and that the ticks are the only mail',
          /only emails/i.test(body), body.slice(0, 260));
    /* The two halves must not be collapsed into one sentence that could
       be read as "publishing emails everyone", which is the belief this
       copy exists to correct. */
    check('it does not claim publishing notifies the roster',
          !/publishing (emails|notifies|tells)/i.test(body),
          body.slice(0, 260));
    check('the note is the shared constant, not typed here',
          body.includes(T.publishFirstNote.slice(0, 40)),
          T.publishFirstNote.slice(0, 40));
  }

  console.log('\n── nobody to tick still confirms the publish ──');
  {
    /* A real state now that the bottom Publish button opens this same
       dialog: an empty roster, or everyone already asked inside the
       cooldown. Publishing is still what makes the date visible, so it
       still confirms -- and the confirm says Publish, not Publish & Ask
       over a list that is not there. */
    const w = await build({ draft: true, awaiting: [] });
    const T = w.gfLineupRow.TEXT;
    let seen = null;
    let body = '';
    w.showConfirm = function (t, m, c, x, o) {
      seen = o;
      body = (o.content && o.content.textContent) || '';
      clickButton(o, 'Publish This Gig');
    };
    const answer = await w.gfAskArtistsDialog(
      { id: GIG_ID, venue_id: VENUE_ID, is_draft: true,
        availability_awaiting: [] }, []);
    const labels = ((seen || {}).buttons || []).map((b) => b.text);
    check('it still confirms with nobody to tick', labels.length === 2,
          JSON.stringify(labels));
    check('and the confirm reads as a plain publish',
          labels.includes('Publish This Gig'), JSON.stringify(labels));
    check('it says why no email goes out',
          body.includes(T.publishNoAskNote.slice(0, 40)), body.slice(0, 200));
    /* `[]`, not null: publish and email nobody is an answer, cancelling
       is a different one. */
    check('and answers with an empty list, not a cancel',
          Array.isArray(answer) && answer.length === 0,
          JSON.stringify(answer));
  }

})().catch((e) => {
  /* Without this the rejection is reported after 'exit' has printed. */
  crashed = e;
  process.exitCode = 1;
});
