/**
 * The unpublished-drafts banner, driven in jsdom against the REAL
 * `_renderDraftBanner` sliced out of app/static/js/venue.create-gigs.js.
 *
 * 2026-11-20, the owner: *"I like the calendar alert you created. Get rid
 * of the pencil icon and then add if you click on that line somewhere or
 * anywhere that it opens up and lists all of the gigs that you're about to
 * publish."*
 *
 * Sliced rather than imported: that file is one 252KB IIFE with a page's
 * worth of dependencies, so loading it whole in jsdom fails on globals
 * that have nothing to do with this. Slicing keeps the code under test
 * REAL -- a copy pasted into the test would pass forever after the
 * original changed.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue.create-gigs.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) { console.log('  ok   ' + name); }
  else { failures++; console.log('  FAIL ' + name + (extra ? '  — ' + extra : '')); }
}

// ── slice the function by brace matching ───────────────────────────────
function slice(fnName) {
  let start = SRC.indexOf('function ' + fnName + '(');
  if (start < 0) throw new Error('not found: ' + fnName);
  /* Keep an `async` prefix. Slicing it off leaves a body with `await`
     in it and no `async` on the function, which is a SyntaxError at
     eval time rather than a failed check -- the whole suite dies and
     reports nothing, which is how `_refreshUnpublishState` first
     showed up here (2026-12-03). */
  if (SRC.slice(Math.max(0, start - 6), start) === 'async ') start -= 6;
  let i = SRC.indexOf('{', start), depth = 0;
  for (; i < SRC.length; i++) {
    if (SRC[i] === '{') depth++;
    else if (SRC[i] === '}') { depth--; if (depth === 0) return SRC.slice(start, i + 1); }
  }
  throw new Error('unbalanced: ' + fnName);
}
const FN = slice('_renderDraftBanner');
check('sliced the real function', FN.length > 500 && FN.includes('venueDraftList'),
      FN.length + ' chars');

// ── the banner markup, lifted from the real page ───────────────────────
const HTML = fs.readFileSync(path.join(ROOT, 'app/venue-create-gigs.html'), 'utf8');
const bStart = HTML.indexOf('<div id="venueDraftBanner"');
const bEnd = HTML.indexOf('<!-- CALENDAR -->');
const BANNER = HTML.slice(bStart, bEnd);
check('lifted the real banner markup',
      BANNER.includes('venueDraftToggle') && BANNER.includes('venueDraftList'));

const dom = new JSDOM('<!doctype html><body>' + BANNER + '</body>',
                      { url: 'https://gigsfill.test/' });
const { document } = dom.window;
global.document = document;
global.window = dom.window;

// Stubs for everything the function closes over.
let published = null;
const venueId = 7;
const formatTime12Hour = (t) => String(t || '').replace(':00', '') + 'pm';
let venueGigsCache = [];
const invalidateGigs = () => {};
const renderCalendar = async () => {};
const showAlert = () => {};
global.fetch = async (url, opts) => {
  published = { url, body: JSON.parse(opts.body) };
  return { ok: true, json: async () => ({ published: published.body.gig_ids.length }) };
};

// `openGigModal` MUST be stubbed here. The row handler wraps the call in
// try/catch, so without a stub the click throws a ReferenceError, the
// catch swallows it, and a test that only checked "the click did not
// blow up" would pass having verified nothing. The spy below is what
// makes the assertion real.
let opened = [];
const openGigModal = (g) => { opened.push(g); };

// eslint-disable-next-line no-new-func
const make = new Function(
  'document', 'window', 'venueId', 'formatTime12Hour', 'venueGigsCache',
  'invalidateGigs', 'renderCalendar', 'showAlert', 'fetch', 'openGigModal',
  FN + '; return _renderDraftBanner;');

const today = new Date();
const iso = (d) => d.toISOString().slice(0, 10);
const plus = (n) => iso(new Date(today.getTime() + n * 864e5));

const GIGS = [
  { id: 1, date: plus(10),  start_time: '19:00', title: 'Friday Night', artist_type: 'Live Band', is_draft: 1 },
  { id: 2, date: plus(200), start_time: '20:00', title: 'Far Out',      artist_type: 'DJ',        is_draft: 1 },
  { id: 3, date: plus(-5),  start_time: '21:00', title: 'Gone By',      artist_type: 'Live Band', is_draft: 1 },
  { id: 4, date: plus(14),  start_time: '19:00', title: 'Published',    artist_type: 'Live Band', is_draft: 0 },
];
venueGigsCache = GIGS;
const render = make(document, dom.window, venueId, formatTime12Hour,
                    venueGigsCache, invalidateGigs, renderCalendar,
                    showAlert, global.fetch, openGigModal);
render(GIGS);

const banner = document.getElementById('venueDraftBanner');
const head = document.getElementById('venueDraftHeadline');
const list = document.getElementById('venueDraftList');
const toggle = document.getElementById('venueDraftToggle');
const caret = document.getElementById('venueDraftCaret');

// ── 1. it counts only drafts ───────────────────────────────────────────
check('banner shows', banner.hidden === false);
check('counts the 3 drafts, not the published one',
      /\b3 Unpublished Gigs\b/.test(head.textContent), head.textContent);
check('no pencil in the headline',
      !head.textContent.includes('✏'), JSON.stringify(head.textContent));

// 2026-11-21, the owner: *"let's capitalize this and make the number a
// different color, green, or purple or something to make it stand out....
// and make the arrow to the right of this a little bigger so user can
// easily see it."*
check('the headline is capitalized',
      /Unpublished Gigs/.test(head.textContent) &&
      /Artists Cannot See Them/.test(head.textContent), head.textContent);
const _countEl = head.querySelector('span[style*="color"]');
check('the count is picked out in its own element', !!_countEl,
      head.innerHTML);
check('and it is the count, not the words',
      _countEl && _countEl.textContent.trim() === '3',
      _countEl && _countEl.textContent);
check('the count carries the platform accent, not the Publish green',
      _countEl && /#7c6bff/i.test(_countEl.getAttribute('style') || '') &&
      !/10b981/i.test(_countEl.getAttribute('style') || ''),
      _countEl && _countEl.getAttribute('style'));
// `innerHTML` is only safe here because every value interpolated is a
// number this code computed. A gig title reaching it would be an XSS.
check('the headline interpolates numbers only',
      !/<[^>]*>/.test(head.textContent), head.textContent);
const _caretSize = parseFloat(caret.style.fontSize);
check('the arrow is big enough to notice', _caretSize >= 1,
      caret.style.fontSize);
check('the arrow is bigger than it was (0.7rem)', _caretSize > 0.7,
      caret.style.fontSize);

// ── 2. the list is closed until the line is clicked ────────────────────
check('list starts closed', list.hidden === true);
check('aria-expanded starts false', toggle.getAttribute('aria-expanded') === 'false');
check('caret points right when closed', caret.innerHTML.includes('9656')
      || caret.textContent === '▸', caret.innerHTML);

// ── 3. clicking the line opens it and lists the drafts ─────────────────
toggle.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true }));
check('clicking the line opens the list', list.hidden === false);
check('aria-expanded flips to true', toggle.getAttribute('aria-expanded') === 'true');
const rows = list.children;
check('one row per draft (3), published gig excluded', rows.length === 3,
      'got ' + rows.length);
const text = list.textContent;
check('names each draft', text.includes('Friday Night') && text.includes('Far Out')
      && text.includes('Gone By'), text);
check('published gig is NOT listed', !text.includes('Published'), text);
check('a past-dated draft is flagged', text.includes('date passed'), text);
check('rows are date-ordered (oldest first)',
      rows[0].textContent.includes('Gone By'), rows[0].textContent);

// The date matches the headline's size, read off it rather than
// duplicated -- so the two cannot drift (2026-11-20).
const _headEl = document.getElementById('venueDraftHeadline');
check('headline still declares a size', !!_headEl.style.fontSize,
      _headEl.style.fontSize);
check('the row date matches the headline size',
      rows[0].firstChild.style.fontSize === _headEl.style.fontSize,
      rows[0].firstChild.style.fontSize + ' vs ' + _headEl.style.fontSize);
check('the detail stays smaller than the date',
      parseFloat(rows[0].children[1].style.fontSize)
        < parseFloat(_headEl.style.fontSize),
      rows[0].children[1].style.fontSize);

// ── 3b. each row opens that gig (2026-11-20) ─────────────────────────
//
// The owner: *"make them each clickable and if the user clicks one of
// them open up the gig bubble or model so they can see that gig."*
check('rows are real buttons (keyboard-reachable)',
      Array.from(rows).every(r => r.tagName === 'BUTTON'),
      Array.from(rows).map(r => r.tagName).join(','));
check('rows look clickable', rows[0].style.cursor === 'pointer',
      rows[0].style.cursor);

opened = [];
rows[1].dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true }));
check('clicking a row opens a gig', opened.length === 1, 'got ' + opened.length);
check('it opens THAT row\'s gig, by identity not by copy',
      opened[0] === GIGS.find(g => g.title === 'Friday Night'),
      opened[0] && opened[0].title);

// Every row, so none is inert.
opened = [];
Array.from(rows).forEach(r =>
  r.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true })));
check('every row opens its own gig', opened.length === rows.length
      && new Set(opened.map(g => g.id)).size === rows.length,
      'opened ' + opened.length + ' of ' + rows.length);

// Hover affordance, since these are built in JS with no stylesheet hook.
rows[0].dispatchEvent(new dom.window.MouseEvent('mouseenter', { bubbles: true }));
const hovered = rows[0].style.background;
rows[0].dispatchEvent(new dom.window.MouseEvent('mouseleave', { bubbles: true }));
check('rows highlight on hover and clear after',
      hovered !== 'none' && hovered !== '' && rows[0].style.background === 'none',
      JSON.stringify([hovered, rows[0].style.background]));

// ── 4. clicking again closes it ────────────────────────────────────────
toggle.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true }));
check('clicking again closes it', list.hidden === true);
check('aria-expanded back to false', toggle.getAttribute('aria-expanded') === 'false');

// ── 5. Publish All sends exactly the drafts that were listed ───────────
dom.window.confirm = () => true;
const pubBtn = document.getElementById('venueDraftPublishBtn');
pubBtn.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true }));

setTimeout(() => {
  check('Publish All posted', published !== null);
  if (published) {
    check('posts to the bulk publish endpoint',
          published.url.includes('/gigs/publish'), published.url);
    check('sends exactly the 3 draft ids, not the published one',
          JSON.stringify((published.body.gig_ids || []).slice().sort())
            === JSON.stringify([1, 2, 3]),
          JSON.stringify(published.body.gig_ids));
  }
  console.log(failures ? `\n${failures} FAILURE(S)` : '\nall checks passed');
  process.exit(failures ? 1 : 0);
}, 30);

// ══════════════════════════════════════════════════════════════════════
// The Edit Gig modal's draft state (2026-11-20)
//
// The owner: *"the edit gig modal of a gig that is in draft mode when I
// click it it doesn't show the same as draft button as highlighted as
// clicked. It probably should show that as selected and then there
// should be a banner saying this is an unpublished gig. In addition,
// maybe we have a new button at the bottom that says publish this gig."*
//
// The third test here is the one that is not in the request: one modal
// serves create AND edit, so opening a draft and then creating a gig
// must not carry the ticked, disabled checkbox into the create form.
// ══════════════════════════════════════════════════════════════════════
(function modalDraftState() {
  /* `_refreshUnpublishState` too (2026-12-03): the published arm now
     asks the server whether the night may come off the calendar, and a
     slice without it throws on every published gig while shipping
     fine. `selectedGig` is the module-scope variable that helper reads
     to check the modal has not moved on; both are passed in. */
  const FN2 = slice('_refreshUnpublishState') + '\n'
    + slice('_applyDraftModalState');
  check('sliced _applyDraftModalState', FN2.includes('publishGigBtn'));

  // The three elements, lifted from the real page by id so the test
  // cannot pass against markup that no longer exists.
  const page = fs.readFileSync(path.join(ROOT, 'app/venue-create-gigs.html'), 'utf8');
  for (const id of ['gigSaveAsDraft', 'gigDraftNotice', 'publishGigBtn']) {
    check('page still has #' + id, page.includes('id="' + id + '"'));
  }

  const d2 = new JSDOM(`<!doctype html><body>
    <div id="gigDraftNotice" hidden></div>
    <label class="recurring-master-pill" data-tooltip="x">
      <input type="checkbox" id="gigSaveAsDraft" hidden>
    </label>
    <button id="publishGigBtn" style="display:none">Publish This Gig</button>
  </body>`);
  const doc2 = d2.window.document;
  // eslint-disable-next-line no-new-func
  /* `fetch` is stubbed to never resolve: this block is about the
     SYNCHRONOUS state `_applyDraftModalState` leaves behind, and the
     server's verdict arriving mid-assertion would make it flaky. The
     refusal path has its own coverage in
     `tests/test_a_published_gig_can_come_back.py`. */
  const apply = new Function('document', 'selectedGig', 'fetch',
    FN2 + '; return _applyDraftModalState;')(
      doc2, null, () => new Promise(() => {}));

  const chk = doc2.getElementById('gigSaveAsDraft');
  const note = doc2.getElementById('gigDraftNotice');
  const btn = doc2.getElementById('publishGigBtn');
  const pill = chk.closest('.recurring-master-pill');

  // ── a draft gig ──────────────────────────────────────────────────
  apply({ id: 42, is_draft: 1 });
  check('draft: checkbox shows as selected', chk.checked === true);
  check('draft: checkbox is read-only (Publish is the action)', chk.disabled === true);
  check('draft: the banner shows', note.hidden === false);
  check('draft: Publish This Gig shows', btn.style.display !== 'none');
  check('draft: the tooltip points at the Publish button',
        /Publish This Gig/.test(pill.getAttribute('data-tooltip')),
        pill.getAttribute('data-tooltip'));

  // ── a published gig ──────────────────────────────────────────────
  apply({ id: 43, is_draft: 0 });
  check('published: checkbox unticked', chk.checked === false);
  check('published: no banner', note.hidden === true);
  check('published: no Publish button', btn.style.display === 'none');
  /* 2026-12-03, the owner: *"the button 'Save as Draft' has hover text
     saying this gig is already published ... the user should be able to
     un-publish it if they want to"*. It was a dead end -- the control
     was disabled and only described the state, while
     `POST /api/gigs/{id}/unpublish` had existed since drafts shipped
     with nothing calling it. The published arm is now a live control
     that says what ticking it will DO. */
  check('published: the control is live, not a read-only label',
        chk.disabled === false);
  check('published: the tooltip says what ticking it does',
        /take the gig off the calendar/.test(pill.getAttribute('data-tooltip')),
        pill.getAttribute('data-tooltip'));
  check('published: and that nothing is deleted by it',
        /availability already collected is kept/
          .test(pill.getAttribute('data-tooltip')),
        pill.getAttribute('data-tooltip'));

  // ── a NEW gig, straight after viewing a draft ────────────────────
  apply({ id: 42, is_draft: 1 });        // leave the modal dirty
  apply({ date: '2027-01-01' });          // then open it to create
  check('new gig: checkbox reset to unticked', chk.checked === false);
  check('new gig: checkbox is live again (it is a choice here)',
        chk.disabled === false);
  check('new gig: no banner', note.hidden === true);
  check('new gig: no Publish button', btn.style.display === 'none');

  // ── a draft with is_draft as a string, as JSON can deliver it ────
  apply({ id: 44, is_draft: '1' });
  check('string "1" is still a draft', chk.checked === true && note.hidden === false);
  apply({ id: 45, is_draft: null });
  check('null is not a draft', chk.checked === false && note.hidden === true);
})();
