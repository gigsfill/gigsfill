/**
 * "Publish This Gig" opens the same confirmation the panel's button does.
 *
 * 2026-11-23, the owner:
 *
 *   *"clicking the button 'Publish & Ask About This Date', brings up a
 *   confirmation modal...Make sure the 'Publish This Gig' button at the
 *   bottom of modal brings up the same confirmation modal."*
 *
 * And, in the same message, a belief worth recording because it was
 * wrong in a way the screen caused:
 *
 *   *"after publishing gig, the user needs to now that publishing sends
 *   an email to all of their preferred artists...so i think we have this
 *   backwards."*
 *
 * It does not. `process_open_gig_notifications` and
 * `process_radius_blast` both carry `booking_mode.not_venue_books_sql`
 * in their venue query (2026-11-21), and `fire_catchup_blasts` calls the
 * first of those -- so publishing at a hand-booking venue selects no
 * venues and mails nobody. The only mail it can produce is a hold
 * rotation the venue staged itself.
 *
 * So nothing was backwards in the code. What was backwards was what the
 * screen let them infer: a button called "Publish This Gig" that
 * silently did nothing visible, beside one that published AND emailed,
 * with no copy saying which of the two sends mail. Both now open the one
 * dialog, and it says which.
 *
 * `venue.create-gigs.js` is one 252KB IIFE with a page's worth of
 * dependencies, so the two functions are sliced out by brace matching
 * and run against stubs. Sliced, not copied: a copy pasted in here would
 * pass forever after the original changed.
 *
 * Run: node tests/js/the_publish_button_confirms_the_same_way.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue.create-gigs.js'), 'utf8');

let failures = 0;
let ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
const MIN_CHECKS = 35;
let crashed = null;
process.on('uncaughtException', (e) => { crashed = e; process.exitCode = 1; });
process.on('unhandledRejection', (e) => { crashed = e; process.exitCode = 1; });
process.on('exit', () => {
  if (crashed) {
    console.log('\nCRASHED after ' + failures + ' failure(s): '
                + (crashed && crashed.stack || crashed));
    process.exitCode = 1;
    return;
  }
  /* An async file that stops early otherwise prints a verdict over a run
     that did nothing -- it happened to a sibling the day both were
     written. */
  if (ran < MIN_CHECKS) {
    console.log('\nONLY ' + ran + ' of ' + MIN_CHECKS + ' assertions ran');
    process.exitCode = 1;
    return;
  }
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else console.log('\nALL PASS');
});

function slice(fnName) {
  let start = SRC.indexOf('function ' + fnName + '(');
  if (start < 0) throw new Error('not found: ' + fnName);
  /* A leading `async` sits BEFORE the match, and dropping it slices an
     async function into a sync one -- which then throws "await is only
     valid in async functions" from inside an eval, blaming the test.
     CLAUDE.md's standing note, met here. */
  if (SRC.slice(start - 6, start) === 'async ') start -= 6;
  let depth = 0;
  for (let i = SRC.indexOf('{', start); i < SRC.length; i++) {
    if (SRC[i] === '{') depth++;
    else if (SRC[i] === '}') { depth--; if (!depth) return SRC.slice(start, i + 1); }
  }
  throw new Error('unbalanced: ' + fnName);
}

const AWAITING_FN = slice('_awaitingForGig');
/* The SEQUENCE moved out of the wiring function on 2026-12-03, into
   `publishOneGig`, because the owner asked for the same button on three
   more surfaces -- the Line-Up tab's unpublished strip, its date rows and
   its draft cards -- and *"the user can do everything in all places so
   they don't have to click around everywhere."* Four buttons calling four
   copies of confirm/publish/ask/refresh is four places for the roster ask
   to drift, and he had already asked on 11-23 that the confirmation be
   the same modal everywhere.

   So `_wirePublishOneGig` is now just the button's disabled state, and
   everything this file is about lives in the function below it. Sliced in
   rather than stubbed: a stub would pass forever after the real sequence
   changed, which is the whole reason this suite slices at all. */
const PUBLISH_ONE_FN = slice('publishOneGig');
const WIRE_FN = slice('_wirePublishOneGig');
check('sliced the real functions',
      AWAITING_FN.includes('/availability')
      && WIRE_FN.includes('publishGigBtn'),
      AWAITING_FN.length + ' / ' + WIRE_FN.length + ' chars');
/* 2026-11-23: the lookup hands over the WHOLE awaiting list and the
   dialog filters it, so this button is no longer a second place that
   has to agree with `_askableNow`. Pinned, because reintroducing the
   filter here is exactly how the greyed rows would silently vanish
   again from this one of the two entry points. */
check('and the lookup filters nobody',
      !AWAITING_FN.includes('gfAskableNow')
      && !AWAITING_FN.includes('askState'), AWAITING_FN);

const GIG_ID = 901;
const VENUE_ID = 20;

function build(opts) {
  opts = opts || {};
  const dom = new JSDOM(`<!doctype html><html><body>
    <div class="modal-overlay" id="gigModal"></div>
    <button id="publishGigBtn">Publish This Gig</button>
  </body></html>`, { url: 'http://localhost/app/venue-create-gigs.html',
                     runScripts: 'outside-only' });
  const w = dom.window;
  const log = { posts: [], asked: [], dialogs: [], success: [], errors: [] };
  w.__log = log;

  w.venueId = VENUE_ID;
  w.selectedGig = { id: GIG_ID };
  w.venueGigsCache = [{ id: GIG_ID, venue_books: opts.venueBooks === false ? 0 : 1 }];
  w.invalidateGigs = () => { log.invalidated = true; };
  w.renderCalendar = async () => { log.repainted = true; };
  w.showSuccessModal = (t, m) => log.success.push(t + ' | ' + m);
  w.showErrorModal = (m) => log.errors.push(String(m));
  w.showAlert = (m) => log.errors.push(String(m));
  w._pubAskRoster = async (ids, artistIds) => {
    log.asked.push({ gig_ids: ids, artist_ids: artistIds,
                     publishedFirst: log.posts.length > 0 });
    return ' Asked ' + artistIds.length + '.';
  };
  /* The modal's own rule and its own dialog. The dialog now does the
     filtering itself -- it is handed everyone awaiting an answer and
     greys whoever cannot be asked -- so the stub filters too, and
     records BOTH numbers. A stub that counted only what it was given
     would pass whether or not the whole list arrived, which is the
     thing this round changed. */
  w.gfAskableNow = (data) => (data.is_draft
    ? []
    : (data.availability_awaiting || []).filter(
        (a) => a.can_nudge !== false && a.matches_a_slot !== false));
  w.gfAskArtistsDialog = async (data) => {
    const shown = data.availability_awaiting || [];
    const tickable = shown.filter(
      (a) => a.can_nudge !== false && a.matches_a_slot !== false);
    log.dialogs.push({ shown: shown.length, count: tickable.length,
                       names: shown.map((a) => a.artist_name),
                       is_draft: data.is_draft,
                       venue_books: data.venue_books,
                       gig: data.id, venue: data.venue_id });
    if (opts.dialogThrows) throw new Error('modal layer missing');
    return opts.answer === undefined ? tickable.map((a) => a.artist_id)
                                     : opts.answer;
  };
  if (opts.noModalHelpers) {
    delete w.gfAskableNow;
    delete w.gfAskArtistsDialog;
  }

  w.fetch = async (url, init) => {
    const u = String(url);
    if (init && init.method === 'POST') {
      log.posts.push(u);
      if (opts.failPublish) {
        return { ok: false, status: 409,
                 json: async () => ({ detail: 'Could not publish.' }) };
      }
      return { ok: true, status: 200,
               json: async () => ({ ok: true,
                                    already_published: !!opts.already }) };
    }
    if (opts.availFails) return { ok: false, status: 500, json: async () => ({}) };
    if (opts.availThrows) throw new Error('network down');
    return { ok: true, json: async () => ({
      gig_id: GIG_ID, venue_id: VENUE_ID,
      venue_books: opts.venueBooks === false ? false : true,
      is_draft: true, roster: [],
      awaiting: opts.awaiting === undefined
        ? [{ artist_id: 410, artist_name: 'Not Replied', can_nudge: true }]
        : opts.awaiting,
    }) };
  };

  w.eval(AWAITING_FN + '\n' + PUBLISH_ONE_FN
         + '\nwindow.gfPublishOneGig = publishOneGig;\n'
         + WIRE_FN + '\n_wirePublishOneGig();');
  return w;
}

const press = async (w) => {
  w.document.getElementById('publishGigBtn').click();
  /* The handler is async and click() does not await it. */
  for (let i = 0; i < 25; i++) await Promise.resolve();
  await new Promise((r) => setTimeout(r, 0));
  for (let i = 0; i < 25; i++) await Promise.resolve();
};

(async function main() {
  console.log('\n── it opens the same confirmation the panel opens ──');
  {
    const w = build();
    await press(w);
    const L = w.__log;
    /* The ONE thing asked for outright. Identity, not a lookalike: it
       calls `window.gfAskArtistsDialog`, which is the panel's own
       dialog, so the two cannot word the same consequences
       differently. */
    check('the shared dialog is opened', L.dialogs.length === 1,
          JSON.stringify(L.dialogs));
    const dlg = L.dialogs[0] || {};
    check('about this gig and venue',
          dlg.gig === GIG_ID && dlg.venue === VENUE_ID, JSON.stringify(dlg));
    check('as a draft, so it carries the publish copy',
          dlg.is_draft === true, JSON.stringify(dlg));
    /* The dialog hardcodes `draft: false` in its own filter, for the
       reason it documents: on a draft `askState` answers 'draft' for
       everybody, which is true of today and useless to a dialog whose
       first step is to publish. */
    check('and lists who WILL be askable once it is live',
          dlg.count === 1, JSON.stringify(dlg));
    check('the gig is published', L.posts.some((u) => /\/publish$/.test(u)),
          JSON.stringify(L.posts));
    check('and the ask follows', L.asked.length === 1,
          JSON.stringify(L.asked));
    /* ORDER: `ask_dates` refuses a draft, so asking first is a 409 and
       an email linking to a date nobody can open. */
    const ask0 = L.asked[0] || {};
    check('publish before ask', ask0.publishedFirst === true,
          JSON.stringify(ask0));
    check('about this night only',
          JSON.stringify(ask0.gig_ids) === '[901]', JSON.stringify(ask0));
    check('naming the chosen act',
          JSON.stringify(ask0.artist_ids) === '[410]', JSON.stringify(ask0));
    check('the calendar is repainted',
          L.repainted === true && L.invalidated === true);
    /* "and book" is false at a hand-booking venue -- nobody books
       anything there, the venue picks. */
    check('the success line does not promise booking',
          L.success.length === 1 && !/book/.test(L.success[0]),
          JSON.stringify(L.success));
    check('and it reports the ask', /Asked 1/.test(L.success[0] || ''),
          JSON.stringify(L.success));
  }

  console.log('\n── everyone awaiting arrives, askable or not ──');
  {
    /* 2026-11-23, the owner: *"Show the non-matching acts, greyed and
       unticked, with the reason... That way 'everyone is here' is
       literally true, and you learn why someone can't be asked rather
       than wondering where they went."* This button used to filter
       before handing over, so the greyed rows could never appear on
       THIS of the two entry points. */
    const w = build({ awaiting: [
      { artist_id: 410, artist_name: 'Fits', can_nudge: true },
      { artist_id: 411, artist_name: 'Wrong Act Type',
        can_nudge: true, matches_a_slot: false },
      { artist_id: 412, artist_name: 'Asked Yesterday', can_nudge: false },
    ] });
    await press(w);
    const L = w.__log;
    const dlg = L.dialogs[0] || {};
    check('all three reach the dialog', dlg.shown === 3, JSON.stringify(dlg));
    check('including the one that does not fit the night',
          (dlg.names || []).includes('Wrong Act Type'), JSON.stringify(dlg));
    check('and the one inside its cooldown',
          (dlg.names || []).includes('Asked Yesterday'), JSON.stringify(dlg));
    check('but only one of them is tickable', dlg.count === 1,
          JSON.stringify(dlg));
    check('and only that one is emailed',
          JSON.stringify((L.asked[0] || {}).artist_ids) === '[410]',
          JSON.stringify(L.asked));
  }

  console.log('\n── emailing nobody is not the same as cancelling ──');
  {
    const w = build({ answer: [] });
    await press(w);
    const L = w.__log;
    check('an empty tick list still publishes', L.posts.length === 1,
          JSON.stringify(L.posts));
    check('and emails nobody', L.asked.length === 0, JSON.stringify(L.asked));
  }
  {
    const w = build({ answer: null });
    await press(w);
    const L = w.__log;
    check('cancel publishes nothing', L.posts.length === 0,
          JSON.stringify(L.posts));
    check('and asks nobody', L.asked.length === 0);
    check('and leaves the modal open, so it is still a draft',
          !w.document.getElementById('gigModal').classList.contains('hidden'));
  }

  console.log('\n── an artist-books venue still says "book" ──');
  {
    const w = build({ venueBooks: false });
    await press(w);
    const L = w.__log;
    check('the gig is published', L.posts.length === 1);
    /* There, publishing really does solicit artists -- the open-gig
       sweep and the radius blast are not gated for that mode. */
    check('and the success line mentions booking, which is true there',
          /book/.test(L.success[0] || ''), JSON.stringify(L.success));
    /* 2026-11-24: and the DIALOG has to know, or it captions the
       publish with the hand-booking note and tells this venue that
       nothing is emailed immediately before the blast emails
       everyone nearby. The lookup used to answer `[]` here and throw
       the mode away. */
    check('the dialog is told this venue is not hand-booking',
          (L.dialogs[0] || {}).venue_books === false,
          JSON.stringify(L.dialogs));
  }

  console.log('\n── and a hand-booking venue is reported as one ──');
  {
    const w = build();
    await press(w);
    check('the dialog is told the venue hand-books',
          (w.__log.dialogs[0] || {}).venue_books === true,
          JSON.stringify(w.__log.dialogs));
  }

  console.log('\n── a lookup that fails reports neither mode ──');
  {
    /* Not `true` and not `false`: claiming either would caption the
       publish with a sentence that may be the opposite of the truth. */
    for (const [label, opts] of [
      ['a failed lookup', { availFails: true }],
      ['a lookup that throws', { availThrows: true }],
    ]) {
      const w = build(opts);
      await press(w);
      const d = w.__log.dialogs[0] || {};
      check(label + ' reports the mode as unknown',
            d.venue_books !== true && d.venue_books !== false,
            JSON.stringify(d));
      check(label + ' still publishes', w.__log.posts.length === 1);
    }
  }

  console.log('\n── nothing the lookup cannot answer blocks a publish ──');
  {
    /* This button existed before the ask did, and must keep working
       when the extra question cannot be asked. */
    for (const [label, opts] of [
      ['a failed availability lookup', { availFails: true }],
      ['a lookup that throws outright', { availThrows: true }],
      ['a page without the modal helpers', { noModalHelpers: true }],
    ]) {
      const w = build(opts);
      await press(w);
      check(label + ' still publishes', w.__log.posts.length === 1,
            JSON.stringify(w.__log.posts));
    }
  }

  console.log('\n── a confirmation that cannot open publishes nothing ──');
  {
    /* The lookup is a courtesy and may fail silently; the DIALOG is not.
       If the venue confirmed nothing, nothing may be published --
       publishing is not undoable from here. A mutation run found the
       whole click handler rejecting with no publish AND no message,
       which is the worst of both. */
    const w = build({ dialogThrows: true });
    await press(w);
    const L = w.__log;
    check('nothing is published', L.posts.length === 0,
          JSON.stringify(L.posts));
    check('and the venue is told why', L.errors.length === 1,
          JSON.stringify(L.errors));
  }

  console.log('\n── a publish that fails is reported ──');
  {
    const w = build({ failPublish: true });
    await press(w);
    const L = w.__log;
    check('the venue is told', L.errors.length === 1, JSON.stringify(L.errors));
    check('and no ask is sent for a date that is still a draft',
          L.asked.length === 0, JSON.stringify(L.asked));
  }
})().catch((e) => { crashed = e; process.exitCode = 1; });
