/**
 * Who a showcase asks: the list is the control.
 *
 * 2026-11-21, the owner: *"artist creating showcase gig, option is Everyone
 * on my list (2), but user cant see these names or choose to unselect
 * some"*, then *"just list them and user can uncheck the ones they dont
 * want"*, then *"get rid of everyone on my lost...choose who has them all
 * and preselected"*.
 *
 * The picker already existed, behind a "Choose Who" radio, and nothing said
 * the names were in there -- so the artist had a count and no roster. The
 * three radios (Everyone On My List / Choose Who / Nobody Yet) are gone and
 * the list is always on screen with everyone ticked.
 *
 * The one thing the radios genuinely carried, and what most of this file
 * checks: "Everyone On My List" sent NO `contact_ids`, which let the SERVER
 * reach everyone mailable. The browser fetches at most 500 contacts, so an
 * artist with 600 who changed nothing must not be converted into 500
 * explicit ids -- that silently drops a hundred people.
 *
 * The functions are sliced out of the real file rather than booting the
 * page, the way every test of this module works.
 *
 * Run: node tests/js/showcase_recipient_list_dom.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/artist-external-gigs.js'), 'utf8');
const HTML = fs.readFileSync(
  path.join(ROOT, 'app/artist-book-gigs.html'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
process.on('exit', () => {
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else console.log('\nALL PASS');
});

function slice(name) {
  let at = SRC.indexOf('function ' + name + '(');
  if (at < 0) throw new Error('not found: ' + name);
  if (SRC.slice(at - 6, at) === 'async ') at -= 6;
  let i = SRC.indexOf('{', at), depth = 0;
  for (let j = i; j < SRC.length; j++) {
    if (SRC[j] === '{') depth++;
    else if (SRC[j] === '}') { depth--; if (!depth) return SRC.slice(at, j + 1); }
  }
  throw new Error('unbalanced: ' + name);
}

/* `_scMode` and `_renderScPicker` read module state, so the sandbox owns
   that state and hands it in -- the functions under test are the real ones. */
function build(contacts, chosenIds, truncated) {
  const dom = new JSDOM(`<!doctype html><html><body>
    <div id="extGigScAllLabel"></div>
    <div id="extGigScPicker">
      <input id="extGigScSearch" type="text">
      <span id="extGigScCount"></span>
      <div id="extGigScList"></div>
    </div></body></html>`, { pretendToBeVisual: true });
  const w = dom.window;
  const sb = {
    document: w.document, window: w, console: console,
    _scContacts: contacts,
    _scChosen: new Set(chosenIds),
    _scTruncated: !!truncated,
    _scMailable: truncated ? 600 : contacts.length,
    _scLoading: false,
  };
  const names = Object.keys(sb);
  const body = slice('_renderScPicker') + ';\n' + slice('_setScCount') + ';\n'
             + slice('_scMode') + ';\n'
             + 'return {render: _renderScPicker, mode: _scMode, '
             + 'count: _setScCount, state: {get chosen(){return _scChosen;}}};';
  // eslint-disable-next-line no-new-func
  const api = new Function(...names, body)(...names.map(n => sb[n]));
  return { w, doc: w.document, api, sb };
}

const TWO = [
  { id: 1, email: 'john@johncarta.com', name: '' },
  { id: 2, email: 'jcarta@backendmusiclibrary.com', name: 'Jim' },
];

/* A LIVE harness: the module's own state declared inside the sandbox, so
   `_refreshShowcaseListCount` -- the thing that actually preselects everyone
   -- is the code under test. The harness above hands state in, which meant a
   mutant setting `_scChosen = new Set()` survived: nothing was exercising the
   line that fills it. That is the whole of what the owner asked for, so it
   needed driving rather than describing. */
function buildLive(contacts, mailable) {
  const dom = new JSDOM(`<!doctype html><html><body>
    <div id="extGigScAllLabel"></div>
    <div id="extGigScPicker">
      <input id="extGigScSearch" type="text">
      <span id="extGigScCount"></span>
      <div id="extGigScList"></div>
    </div></body></html>`, { pretendToBeVisual: true });
  const w = dom.window;
  w.fetch = async () => ({
    ok: true,
    json: async () => ({ contacts: contacts,
                         mailable: mailable == null ? contacts.length : mailable }),
  });
  const sb = { document: w.document, window: w, console: console, fetch: w.fetch };
  const names = Object.keys(sb);
  const body = 'let _scContacts = [], _scMailable = 0, _scTruncated = false, '
             + '_scLoading = false; let _scChosen = new Set();\n'
             + slice('_renderScPicker') + ';\n' + slice('_setScCount') + ';\n'
             + slice('_scMode') + ';\n' + slice('_refreshShowcaseListCount') + ';\n'
             + 'return {refresh: _refreshShowcaseListCount, mode: _scMode, '
             + 'untick: (id) => _scChosen.delete(id), '
             + 'ticked: () => [..._scChosen]};';
  // eslint-disable-next-line no-new-func
  const api = new Function(...names, body)(...names.map(n => sb[n]));
  return { w, doc: w.document, api };
}

// ── everyone arrives ticked, which is what makes unticking the gesture ───
(async () => {
  const { doc, api } = buildLive(TWO);
  await api.refresh();

  const boxes = [...doc.querySelectorAll('#extGigScList input[type="checkbox"]')];
  check('opening the showcase lists the whole list', boxes.length === 2,
        boxes.length + ' listed');
  check('with every one of them already ticked',
        boxes.length === 2 && boxes.every(b => b.checked),
        boxes.map(b => b.checked).join(','));
  check('the module agrees that everyone is chosen',
        api.ticked().length === 2, api.ticked().join(','));
  check('the label explains unticking rather than counting',
        /untick anyone you do not want/i.test(
          doc.getElementById('extGigScAllLabel').textContent),
        doc.getElementById('extGigScAllLabel').textContent);
  check('and no longer says "Everyone On My List (2)"',
        !/Everyone On My List/i.test(
          doc.getElementById('extGigScAllLabel').textContent));

  api.untick(2);
  check('unticking one leaves the other chosen',
        api.ticked().join(',') === '1', api.ticked().join(','));
})();

// ── an empty list, live ──────────────────────────────────────────────────
(async () => {
  const { doc, api } = buildLive([], 0);
  await api.refresh();
  check('an empty list says so rather than showing a bare zero',
        /Nobody saved yet/i.test(
          doc.getElementById('extGigScAllLabel').textContent),
        doc.getElementById('extGigScAllLabel').textContent);
  check('and nothing is chosen', api.ticked().length === 0);
})();

// ── the markup no longer hides the list ──────────────────────────────────
{
  check('the three radios are gone from the page',
        !/name="extGigScWho"/.test(HTML),
        'a recipient radio is still rendered');
  check('and the list is not display:none any more',
        !/id="extGigScPicker" style="display:none;"/.test(HTML));
  check('the page says what to do with it',
        /untick anyone you do not want/i.test(HTML));
}

// ── the names are on screen, ticked ──────────────────────────────────────
{
  const { doc, api } = build(TWO, [1, 2], false);
  api.render();
  const boxes = [...doc.querySelectorAll('#extGigScList input[type="checkbox"]')];
  check('every contact is listed', boxes.length === 2, boxes.length + ' listed');
  check('and all of them start ticked', boxes.every(b => b.checked));
  const txt = doc.getElementById('extGigScList').textContent;
  check('by name where there is one', /Jim/.test(txt), txt);
  check('and by address where there is not',
        /john@johncarta\.com/.test(txt), txt);
  check('the count says how many are selected',
        /2 Selected/.test(doc.getElementById('extGigScCount').textContent),
        doc.getElementById('extGigScCount').textContent);
}

// ── unticking is the gesture ─────────────────────────────────────────────
{
  const { api, sb } = build(TWO, [1, 2], false);
  check('all ticked on a short list sends explicit ids',
        api.mode() === 'some', api.mode());
  sb._scChosen.delete(2);
  check('unticking one still sends explicit ids', api.mode() === 'some');
  sb._scChosen.clear();
  check('unticking everybody means nobody is emailed',
        api.mode() === 'none', api.mode());
}

// ── the case the removed radio was really for ────────────────────────────
{
  // 600 contacts, the browser holds 500. Untouched, this must send NO ids so
  // the server reaches all 600 -- converting it to 500 ids would drop 100
  // people with nothing on screen to say so.
  const many = [];
  for (let i = 1; i <= 500; i++) many.push({ id: i, email: 'c' + i + '@x.test', name: '' });
  const { api, sb } = build(many, many.map(c => c.id), true);
  check('an untouched truncated list sends no ids, so the server sends to all',
        api.mode() === 'all', api.mode());
  sb._scChosen.delete(7);
  check('once anyone is unticked it must send ids, capped or not',
        api.mode() === 'some', api.mode());
}

{
  // And the note must not name a control that no longer exists.
  const many = [];
  for (let i = 1; i <= 500; i++) many.push({ id: i, email: 'c' + i + '@x.test', name: '' });
  const { doc, api } = build(many, many.map(c => c.id), true);
  api.render();
  const note = doc.getElementById('extGigScCount').textContent;
  check('the truncation note explains the real choice',
        /first 500 of 600/.test(note) && /Leave them all ticked/.test(note), note);
  check('and does not point at the deleted option',
        !/Everyone On My List/i.test(note), note);
}

// ── search still narrows without losing the ticks ────────────────────────
{
  const { doc, api, sb } = build(TWO, [1, 2], false);
  doc.getElementById('extGigScSearch').value = 'jim';
  api.render();
  const boxes = [...doc.querySelectorAll('#extGigScList input[type="checkbox"]')];
  check('searching narrows the rows', boxes.length === 1, boxes.length + '');
  check('and the hidden one keeps its tick',
        sb._scChosen.has(1) && sb._scChosen.size === 2,
        [...sb._scChosen].join(','));
  check('the count still reflects everyone selected, not just the matches',
        /2 Selected/.test(doc.getElementById('extGigScCount').textContent),
        doc.getElementById('extGigScCount').textContent);
}

// ── an empty list says what to do ────────────────────────────────────────
{
  const { doc, api } = build([], [], false);
  api.render();
  const txt = doc.getElementById('extGigScList').textContent;
  check('an empty list points at Add New People',
        /Add New People/.test(txt), txt);
  check('and sends to nobody', api.mode() === 'none');
}
