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
  const start = SRC.indexOf('function ' + fnName + '(');
  if (start < 0) throw new Error('not found: ' + fnName);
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

// eslint-disable-next-line no-new-func
const make = new Function(
  'document', 'window', 'venueId', 'formatTime12Hour', 'venueGigsCache',
  'invalidateGigs', 'renderCalendar', 'showAlert', 'fetch',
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
                    showAlert, global.fetch);
render(GIGS);

const banner = document.getElementById('venueDraftBanner');
const head = document.getElementById('venueDraftHeadline');
const list = document.getElementById('venueDraftList');
const toggle = document.getElementById('venueDraftToggle');
const caret = document.getElementById('venueDraftCaret');

// ── 1. it counts only drafts ───────────────────────────────────────────
check('banner shows', banner.hidden === false);
check('counts the 3 drafts, not the published one',
      /\b3 unpublished gigs\b/.test(head.textContent), head.textContent);
check('no pencil in the headline',
      !head.textContent.includes('✏'), JSON.stringify(head.textContent));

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
