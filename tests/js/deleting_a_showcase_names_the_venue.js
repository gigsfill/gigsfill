/* "You are deleting a night The Aztec agreed to."
 *
 * 2026-12-01, the owner: *"deleting a showcase gig by artist, if offer is
 * out to venue or venue agreed to it, we need to alert artist with a popup,
 * youre deleting a gig that you asked abc venue about or that abc venue
 * agreed to, are you sure you want to delete? if they click delete again,
 * remove it completely and alert the venue also."*
 *
 * Why this is a behavioral suite and not three source assertions:
 *
 *   1. THERE ARE TWO DELETE DOORS and they are in different files -- the
 *      Showcases panel's own button (`shDelete`, in
 *      artist-showcases-panel.js) and the calendar's Delete on the gig
 *      (`_confirmDelete` in artist-external-gigs.js). Both reach the same
 *      `showcase_cleanup` chokepoint, so a warning on one is the half-fix
 *      `showcase_cleanup` was created for on 11-11. A source scan can see
 *      that each file mentions the helper; only running them shows that
 *      each one's FIRST dialog carries the venue's name.
 *
 *   2. The dangerous mutation is the SILENT one. Delete still works with
 *      the warning removed -- the row goes, the venue is still emailed by
 *      the server -- so nothing fails, and the artist is simply surprised.
 *      That is invisible to every test that checks the delete happened.
 *
 *   3. The two-step has to be a real second press. A "confirm twice" that
 *      deletes on the first press is indistinguishable from the fix until
 *      somebody loses a night, so this drives the first button and asserts
 *      NOTHING was deleted yet.
 *
 * The real `showcase-actions.js` supplies the sentence; `showStyledModal`
 * is captured rather than stubbed from gf-modals, because what is under
 * test is the ARGUMENTS each door passes, not the dialog.
 *
 * Run: node tests/js/deleting_a_showcase_names_the_venue.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '../..');

/* An async case that throws must be a FAILURE, not an early exit. */
process.on('unhandledRejection', (e) => {
  console.log('FAIL  an async case rejected: ' + (e && e.message));
  process.exitCode = 1;
  process.exit(1);
});
const J = (n) => fs.readFileSync(path.join(ROOT, 'app/static/js', n), 'utf8');

let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
/* The EXACT count, not a floor.
 *
 * A floor of 18 let a real mutant survive: making `deleteImpact` rethrow
 * instead of failing open made the async door cases reject, node exited
 * early at 19 checks, 19 >= 18, and this handler printed ALL PASS. A
 * suite that can stop early and still say pass is the
 * verify-the-harness-before-its-verdict failure, from inside the harness.
 * Bump this number when a case is added -- that is the point of it. */
const EXPECTED_CHECKS = 41;

process.on('exit', () => {
  if (checks !== EXPECTED_CHECKS) {
    console.log('\nFAIL  the suite ran ' + checks + ' checks, not '
                + EXPECTED_CHECKS + ' -- it stopped early, or a case was '
                + 'added without updating EXPECTED_CHECKS');
    process.exitCode = 1;
    return;
  }
  console.log(failed ? `\n${failed} FAILED of ${checks}`
                     : `\nALL PASS (${checks})`);
  process.exitCode = failed ? 1 : 0;
});

/* ── a window with the real helper and a captured dialog ──────────────── */

function makeWindow(impact) {
  const dom = new JSDOM('<body></body>',
    { url: 'https://gigsfill.com/app/x.html?artist_id=38',
      runScripts: 'outside-only' });
  const w = dom.window;
  const opened = [];
  const deleted = [];

  w.showStyledModal = (title, body, buttons, opts) => {
    opened.push({ title, body, buttons, opts });
  };
  w.showErrorModal = (t, m) => opened.push({ title: t, body: m, error: true });
  w.closeAllModals = () => { opened.push({ closed: true }); };
  /* The server's answer. `null` is the fail-open case. */
  w.apiGetSafe = async (url) => {
    if (!/delete-impact/.test(url)) throw new Error('unexpected GET ' + url);
    if (impact === 'boom') throw new Error('network');
    return impact;
  };
  w.apiDeleteSafe = async (url) => { deleted.push(url); return { success: true }; };
  w.eval(J('showcase-actions.js'));
  return { w, opened, deleted };
}

const AGREED = { asked: ['The Aztec'], agreed: ['The Aztec'], waiting: [],
                 passed: [], needs_warning: true };
const WAITING = { asked: ['Bar None'], agreed: [], waiting: ['Bar None'],
                  passed: [], needs_warning: true };
const BOTH = { asked: ['The Aztec', 'Bar None'], agreed: ['The Aztec'],
               waiting: ['Bar None'], passed: [], needs_warning: true };
const NOBODY = { asked: [], agreed: [], waiting: [], passed: [],
                 needs_warning: false };
/* `silent` -- asked, never answered, no GigsFill account. The one group
   `notify_asked_venues_of_cancellation` deliberately does NOT mail, so
   the dialog's "we will email them" must not be said over it
   (2026-12-03: the owner deleted a showcase, the dialog promised the
   venue would be told, and nothing was sent). */
const SILENT = { asked: ['Quiet Room'], agreed: [], waiting: [],
                 silent: ['Quiet Room'], passed: [], needs_warning: true };
const MIXED = { asked: ['The Aztec', 'Quiet Room'], agreed: ['The Aztec'],
                waiting: [], silent: ['Quiet Room'], passed: [],
                needs_warning: true };

/* ── 1. the sentence itself ───────────────────────────────────────────── */

{
  const { w } = makeWindow(NOBODY);
  const G = w.GfShowcase;

  ok('nobody asked -> no warning at all', G.deleteWarningHtml(NOBODY) === '');
  ok('a missing answer -> no warning (fails OPEN)',
     G.deleteWarningHtml(null) === '');

  const agreed = G.deleteWarningHtml(AGREED);
  ok('an agreed night names the room', /The Aztec/.test(agreed));
  ok('and says it AGREED, not merely that it was asked',
     /agreed to this night/.test(agreed) && !/not answered/.test(agreed));

  const waiting = G.deleteWarningHtml(WAITING);
  ok('an unanswered ask names the room', /Bar None/.test(waiting));
  ok('and says the question is still out',
     /not answered/.test(waiting) && !/agreed to this night/.test(waiting));

  const both = G.deleteWarningHtml(BOTH);
  ok('both states appear when both exist',
     /The Aztec/.test(both) && /Bar None/.test(both)
     && /agreed to this night/.test(both) && /not answered/.test(both));

  ok('every warning says the venue will be emailed',
     /will email/.test(agreed) && /will email/.test(waiting),
     agreed.slice(-120));

  /* ---- the promise is only made about the rooms it is true of ---- */

  const silent = G.deleteWarningHtml(SILENT);
  ok('[silent] the room is still named -- the question IS withdrawn',
     /Quiet Room/.test(silent));
  ok('[silent] and it is NOT promised an email',
     /will not email/.test(silent) && !/We will email/.test(silent),
     silent.slice(-240));
  ok('[silent] the artist is told to say so themselves',
     /know yourself/.test(silent), silent.slice(-200));

  const mixed = G.deleteWarningHtml(MIXED);
  ok('[mixed] the promise NAMES the rooms it covers',
     /We will email The Aztec/.test(mixed), mixed.slice(-400));
  ok('[mixed] and the silent room is excluded from it',
     !/We will email[^<]*Quiet Room/.test(mixed), mixed.slice(-400));
  ok('[mixed] both paragraphs are present',
     /agreed to this night/.test(mixed) && /will not email/.test(mixed));

  /* A server that predates the field answers `undefined`, and the
     sentence has to degrade to the way it has always read rather than
     printing "undefined" or dropping the promise entirely. */
  ok('[old server] no `silent` key -> the promise still appears',
     /will email/.test(agreed) && !/undefined/.test(agreed)
     && !/will not email/.test(agreed));

  /* The name in the new paragraph is artist-typed free text too. */
  const nastySilent = G.deleteWarningHtml({
    asked: ['<img src=x onerror=alert(1)>'], agreed: [], waiting: [],
    silent: ['<img src=x onerror=alert(1)>'], needs_warning: true });
  ok('[silent] a venue name is escaped there as well',
     !/<img/.test(nastySilent) && /&lt;img/.test(nastySilent),
     nastySilent.slice(0, 80));

  /* A venue name is artist-typed free text and lands in the dialog as
     HTML. `onclick_venue_name_escaping.js` is the sibling for this on the
     venue side. */
  const nasty = G.deleteWarningHtml({
    asked: ['<img src=x onerror=alert(1)>'],
    agreed: ['<img src=x onerror=alert(1)>'], waiting: [],
    needs_warning: true });
  ok('a venue name is escaped, not injected',
     !/<img/.test(nasty) && /&lt;img/.test(nasty), nasty.slice(0, 80));

  /* No half-finished pluralization: the first draft had three ternaries
     whose arms were identical. */
  ok('two rooms read as a list, not "venue(s)"',
     G.joinNames(['A', 'B']) === 'A and B' &&
     G.joinNames(['A', 'B', 'C']) === 'A, B and C' &&
     G.joinNames(['A']) === 'A');
}

/* ── 2. door one: the Showcases page's own button ──────────────────────── */

async function showcasesPanelDoor(impact) {
  /* `shDelete` lived in `artist-showcases.html`'s inline block until
     2026-12-01, when Showcases became a TAB -- the owner: *"embed s
     pnel"*. Same function and same dialog, now in the panel's own
     script, with that page reduced to a redirect. */
  const { w, opened, deleted } = makeWindow(impact);
  /* The REAL panel markup, not a hand-made stub. This script wires
     listeners and paints into a dozen ids, and a stub that happens to
     carry the ones it needs today breaks on the next id -- and the
     failure would read as a bug in the panel. */
  const page = fs.readFileSync(path.join(ROOT, 'app/artist-book-gigs.html'),
                               'utf8');
  w.document.body.innerHTML = page
    .replace(/[\s\S]*?<body[^>]*>/i, '')
    .replace(/<\/body>[\s\S]*/i, '')
    .replace(/<script[^>]*>[\s\S]*?<\/script>/g, '');
  ok('the panel markup is in the page',
     !!w.document.getElementById('showcases-tab'));
  w.initCityAutocomplete = () => {};
  w.initStateSelect = () => {};
  w.GfTooltip = { attach: () => {} };
  w.VanityUrlEditor = { mount: () => {} };
  w.fetch = async () => ({ ok: true,
                           json: async () => ({ artists: [{ id: 38 }] }),
                           text: async () => '' });
  try { w.eval(J('artist-showcases-panel.js')); } catch (e) {
    ok('the panel script evaluates', false, e.message);
    return null;
  }
  if (typeof w.shDelete !== 'function') {
    ok('shDelete is defined', false, typeof w.shDelete);
    return null;
  }
  await w.shDelete(7);
  return { w, opened, deleted };
}

/* ── 3. door two: the calendar's Delete on the gig ─────────────────────── */

async function calendarDoor(impact) {
  const src = J('artist-external-gigs.js');
  const { w, opened, deleted } = makeWindow(impact);
  w.document.body.innerHTML =
    '<div id="extGigModal" class="hidden"></div>' +
    '<div id="extGigViewModal" class="hidden"></div>';
  w.initCityAutocomplete = () => {};
  w.fetch = async () => ({ ok: true, json: async () => ({}) });
  w.eval(src);
  /* The module is an IIFE and `_confirmDelete` is private, so it is driven
     through the public door that calls it: `deleteExternalGig`. That is
     also the thing a user actually presses. The module needs `_artistId`
     and `_editingId`, both set by opening the edit modal on a row. */
  w.__scInject = { id: 55, tally: { total_replies: 3 } };
  if (typeof w.openExternalGigModal !== 'function') {
    ok('the calendar module exposes its edit modal', false);
    return null;
  }
  return { w, opened, deleted };
}

(async () => {
  /* Fail-open, on the helper itself. A door that swallows the throw would
   * hide a rethrow here, and a rethrow is a Delete button that does
   * nothing -- the dead-button failure this repo keeps finding. */
  {
    const { w } = makeWindow('boom');
    let threw = false;
    let answer = 'unset';
    try { answer = await w.GfShowcase.deleteImpact(9); }
    catch (e) { threw = true; }
    ok('deleteImpact never rethrows', !threw);
    ok('and answers null so the caller skips the warning', answer === null,
       String(answer));
  }

  /* Door one, with a room that agreed. */
  const r1 = await showcasesPanelDoor(AGREED);
  if (r1) {
    const first = r1.opened.filter((o) => !o.closed)[0] || {};
    ok('[panel] the FIRST dialog names the room',
       /The Aztec/.test(String(first.body)), String(first.title));
    ok('[panel] and its title says a venue is waiting',
       /waiting/i.test(String(first.title)), String(first.title));
    ok('[panel] nothing is deleted before a second press',
       r1.deleted.length === 0, JSON.stringify(r1.deleted));

    /* Press "Delete anyway" -> a second dialog, still no delete. */
    const anyway = (first.buttons || []).find((b) => /anyway/i.test(b.text));
    ok('[panel] the danger button is "Delete anyway"', !!anyway,
       (first.buttons || []).map((b) => b.text).join(' | '));
    if (anyway) {
      anyway.onClick();
      const second = r1.opened.filter((o) => !o.closed)[1] || {};
      ok('[panel] the second dialog says the venue is emailed',
         /emailed/i.test(String(second.body)), String(second.title));
      ok('[panel] still nothing deleted on the second screen',
         r1.deleted.length === 0);
      const go = (second.buttons || []).find((b) => b.style === 'danger');
      if (go) {
        await go.onClick();
        ok('[panel] the second press deletes',
           r1.deleted.some((u) => /\/api\/showcases\/7$/.test(u)),
           JSON.stringify(r1.deleted));
      } else {
        ok('[panel] the second dialog has a delete button', false);
      }
    }
  }

  /* Door one, with nobody asked: one step, as it always was. */
  const r2 = await showcasesPanelDoor(NOBODY);
  if (r2) {
    const first = r2.opened.filter((o) => !o.closed)[0] || {};
    ok('[panel] no venue asked -> the old single confirmation',
       /Delete This Showcase/i.test(String(first.title)), String(first.title));
    const go = (first.buttons || []).find((b) => b.style === 'danger');
    if (go) {
      await go.onClick();
      ok('[panel] and ONE press deletes it',
         r2.deleted.some((u) => /\/api\/showcases\/7$/.test(u)),
         JSON.stringify(r2.deleted));
    } else {
      ok('[panel] the plain confirmation has a delete button', false);
    }
  }

  /* Door one, fail-open: the impact call blows up. Deleting your own
     showcase must not be blocked by a network blip -- a Delete button
     that does nothing is the dead-button failure this repo keeps
     finding. */
  const r3 = await showcasesPanelDoor('boom');
  if (r3) {
    const first = r3.opened.filter((o) => !o.closed)[0] || {};
    ok('[panel] a failed impact call still opens a dialog',
       !!first.title, String(first.title));
    const go = (first.buttons || []).find((b) => b.style === 'danger');
    ok('[panel] and it can still be deleted', !!go);
  }

  /* Door two: the calendar. Asserted at the source level for the wiring
     (the module is an IIFE whose delete needs a loaded row), plus the
     shared helper is driven above for the sentence itself. */
  const cal = J('artist-external-gigs.js');
  const at = cal.indexOf('async function _confirmDelete(');
  ok('[calendar] _confirmDelete is async, so it can ask the server',
     at > 0);
  const body = (() => {
    const lines = cal.slice(at).split('\n');
    let acc = '';
    for (const ln of lines) {
      acc += ln + '\n';
      try { new Function('return (' + acc + ')'); return acc; } catch (e) { /* grow */ }
    }
    return '';
  })();
  ok('[calendar] and the engine can isolate its body', body.length > 0);
  ok('[calendar] it asks for the impact', /deleteImpact\(/.test(body));
  ok('[calendar] it builds the warning from the SHARED helper',
     /GfShowcase\.deleteWarningHtml\(/.test(body));
  ok('[calendar] the warning is in the FIRST dialog body, not a later one',
     /warn \+ main \+ tail/.test(body), 'warn must be concatenated first');
  ok('[calendar] a second press is required when a room is waiting',
     /Delete anyway/.test(body) && /showStyledModal/.test(body.slice(
       body.indexOf('Delete anyway'))));
  ok('[calendar] and a gig with no showcase keeps its one-step confirm',
     /Delete This Gig\?/.test(body));
})();
