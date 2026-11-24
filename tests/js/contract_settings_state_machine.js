/**
 * The Contract Settings tab's state machine, run rather than read.
 *
 * 2026-11-24. Three things the owner hit in one afternoon, in order:
 *
 *   *"i refreshed, now i can't navigate anywhere"*  -- the navigation
 *   lock fired while the four contact fields were still being fetched,
 *   so a venue was held on the tab by boxes that were about to fill
 *   themselves in.
 *
 *   *"i click require contracts, brings up contact...then i choose a
 *   contract type, and contact area goes away and the require artist
 *   checkbox is unchecked...so something not right"*
 *
 *   *"if i clicked pdf contract, then closed the file dialog without
 *   selecting anything, things went weird...just make sure all the flow
 *   is correct with whatever user clicks"*
 *
 * All three were the same shape: five branches each deciding enforcement
 * for itself, some of them AFTER changing the thing enforcement depends
 * on. The fix was to derive it once, in `reconcileContractState`.
 *
 * `tests/test_venue_settings_tabs.py` pins that structurally -- no branch
 * may call `startEnforcement` outside that function. What it cannot do is
 * say what the rule ANSWERS, and a mutation pass proved it: deleting the
 * `if (!_ccLoaded) return [];` line -- the live bug above, exactly --
 * left the whole suite green. So this file runs the predicates against a
 * real DOM.
 *
 * Run: node tests/js/contract_settings_state_machine.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue.contracts.js'), 'utf8');
const PAGE = fs.readFileSync(
  path.join(ROOT, 'app/venue-create-gigs.html'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
process.on('exit', () => {
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else console.log('\nALL PASS');
});

/* Brace-matched (CLAUDE.md: never a fixed window, never def-to-def). */
function slice(src, fnName) {
  const m = new RegExp('function\\s+' + fnName + '\\s*\\(').exec(src);
  if (!m) throw new Error('not found: ' + fnName);
  let i = src.indexOf('{', m.index), depth = 0;
  for (; i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}') { depth--; if (!depth) return src.slice(m.index, i + 1); }
  }
  throw new Error('unbalanced: ' + fnName);
}

/* The declarations the predicates close over, taken from the real file so
   the field list and the loaded flag cannot drift from production. */
function decls() {
  const a = SRC.indexOf('  let _ccLoaded = false;');
  const b = SRC.indexOf('  function missingContactFields()');
  if (a < 0 || b < 0 || b < a) throw new Error('the declarations moved');
  return SRC.slice(a, b);
}

function build(dom) {
  const w = dom.window;
  const code = decls()
    + slice(SRC, 'missingContactFields') + '\n'
    + slice(SRC, 'isContractEnforcementNeeded') + '\n'
    + slice(SRC, 'flagMissingContactFields') + '\n'
    + slice(SRC, 'reconcileContractState') + '\n'
    + 'function startEnforcement() { calls.push("start"); }\n'
    + 'function stopEnforcement()  { calls.push("stop"); }\n'
    + 'return { missing: missingContactFields,'
    + '  needed: isContractEnforcementNeeded,'
    + '  flag: flagMissingContactFields,'
    + '  reconcile: reconcileContractState,'
    + '  loaded: function (v) { _ccLoaded = v; } };';
  const calls = [];
  const api = new Function('window', 'document', 'calls', code)(
    w, w.document, calls);
  api.calls = calls;
  return api;
}

function dom(opts) {
  opts = opts || {};
  const vals = opts.values || {};
  const html = '<!doctype html><html><body>'
    + '<input type="checkbox" id="contractRequireForBooking"'
    + (opts.required === false ? '' : ' checked') + '>'
    + '<select id="contractType"><option value="">Select a Contract Type</option>'
    + '<option value="pdf_upload">PDF</option>'
    + '<option value="auto">Auto</option></select>'
    + '<div id="contractContactBlock"'
    + (opts.blockHidden ? ' style="display:none"' : '') + '>'
    + ['ccFirst', 'ccLast', 'ccEmail', 'ccPhone'].map(
        id => '<input id="' + id + '" value="'
              + (vals[id] == null ? '' : vals[id]) + '">').join('')
    + '<div id="ccMsg"></div></div></body></html>';
  const d = new JSDOM(html, { url: 'https://gigsfill.com/app/venue-create-gigs.html',
                              runScripts: 'outside-only' });
  if (opts.type) d.window.document.getElementById('contractType').value = opts.type;
  return d;
}

const FILLED = { ccFirst: 'Venue', ccLast: 'Booking',
                 ccEmail: 'booking@x.test', ccPhone: '555-9999' };

// ── the live bug: the lock must not fire during the fetch ────────────────
{
  const api = build(dom({ type: 'auto' }));         // fields empty, not loaded
  check('nothing is missing before the prefill lands',
        api.missing().length === 0,
        'the owner: "i refreshed, now i can\'t navigate anywhere"');
  check('and the page is not held', api.needed() === false);
  api.reconcile();
  check('so enforcement is not started mid-fetch',
        api.calls.join(',') === 'stop', api.calls.join(','));
}
{
  const api = build(dom({ type: 'auto' }));
  api.loaded(true);
  check('once the values have arrived, empty fields ARE missing',
        api.missing().length === 4, JSON.stringify(api.missing()));
  check('and the page is held', api.needed() === true);
  api.reconcile();
  check('and enforcement starts', api.calls.join(',') === 'start');
}
{
  const api = build(dom({ type: 'auto', values: FILLED }));
  api.loaded(true);
  check('a complete contact releases the page', api.missing().length === 0
        && api.needed() === false);
}
{
  const api = build(dom({ type: 'auto',
                          values: { ...FILLED, ccPhone: '   ' } }));
  api.loaded(true);
  check('whitespace is not a phone number',
        api.missing().join() === 'Phone', api.missing().join());
}
{
  /* The owner: *"i'm on wolfe canyon and i have contract checked, and
     nothing is in the four fields, they are blank and i can click
     away."* Every one of the four is demanded, not just the first --
     a mutant trimming the list to First Name survived the suite. */
  for (const [id, label] of [['ccFirst', 'First Name'], ['ccLast', 'Last Name'],
                             ['ccEmail', 'Email'], ['ccPhone', 'Phone']]) {
    const v = { ...FILLED }; v[id] = '';
    const api = build(dom({ type: 'auto', values: v }));
    api.loaded(true);
    check('a blank ' + label + ' alone holds the page',
          api.missing().join() === label && api.needed() === true,
          api.missing().join());
  }
}

// ── a hidden block demands nothing ───────────────────────────────────────
{
  const api = build(dom({ blockHidden: true, type: 'auto' }));
  api.loaded(true);
  check('a hidden contact block holds nobody',
        api.missing().length === 0,
        'contracts off means there is no contact to demand');
  check('and the page is free', api.needed() === false);
}
{
  const api = build(dom({ required: false, values: {} }));
  api.loaded(true);
  check('contracts not required: the page is free whatever is blank',
        api.needed() === false);
}

// ── no type chosen is still the original rule ───────────────────────────
{
  const api = build(dom({ type: '', values: FILLED }));
  api.loaded(true);
  check('Require ticked with no type chosen still holds the page',
        api.needed() === true,
        'the rule that existed before the contact fields');
}

// ── the message names the fields, so the lock is actionable ─────────────
{
  const d = dom({ type: 'auto', values: { ...FILLED, ccEmail: '' } });
  const api = build(d);
  api.loaded(true);
  const missing = api.flag();
  check('the flag returns what is missing', missing.join() === 'Email');
  check('and says so on screen',
        /Email/.test(d.window.document.getElementById('ccMsg').textContent),
        d.window.document.getElementById('ccMsg').textContent);
  /* jsdom normalizes the hex to `rgb(...)`, so the assertion is on
     there being a red border at all, not on how it is spelled. */
  check('and marks the field itself',
        /2px solid rgb\(239, 68, 68\)|ef4444/.test(
          d.window.document.getElementById('ccEmail').style.border),
        d.window.document.getElementById('ccEmail').style.border);
  check('and leaves the filled ones alone',
        !d.window.document.getElementById('ccFirst').style.border);
}

// ── the funnel the page has to actually have ─────────────────────────────
{
  /* `toggleContractOptions` reads `#contractOptionsContainer`. That id
     did not exist in the page until 2026-11-24, so the function had
     always been a no-op -- and a mutant deleting the id again survived
     the suite. */
  check('the page has the container the toggle hides',
        PAGE.includes('id="contractOptionsContainer"'),
        'without it toggleContractOptions is a no-op, as it was for months');
  /* RUN it, do not read it. The first draft of this check asserted that
     the function's text contained `showTypeSection('')` -- and the
     function's own COMMENT contains that string, so deleting the line
     left the check passing. A mutant proved it. */
  const d2 = dom({ type: 'pdf_upload', values: FILLED });
  const w2 = d2.window;
  const host = w2.document.body;
  const box = w2.document.createElement('div');
  box.id = 'contractOptionsContainer';
  host.appendChild(box);
  const seen = [];
  const toggle = new Function(
    'window', 'document', 'seen',
    slice(SRC, 'toggleContractOptions')
    + '\nfunction showTypeSection(t) { seen.push("type:" + t); }'
    + '\nfunction loadContractContact() { seen.push("load"); }'
    + '\nreturn toggleContractOptions;')(w2, w2.document, seen);

  toggle(false);
  check('switching contracts off hides the whole options block',
        box.style.display === 'none', box.style.display);
  check('and clears the type-specific panels under it',
        seen.indexOf('type:') >= 0,
        'the PDF row and the builder lingered under a switched-off section');
  check('and hides the contact block with it',
        w2.document.getElementById('contractContactBlock').style.display
          === 'none');

  seen.length = 0;
  toggle(true);
  check('switching it on shows the options block',
        box.style.display === '');
  check('and reveals the contact block', 
        w2.document.getElementById('contractContactBlock').style.display === '');
  check('and fetches the prefill, so the fields are never blank for long',
        seen.indexOf('load') >= 0);
  check('and does NOT wipe the chosen type on the way in',
        seen.indexOf('type:') < 0, seen.join(','));
  check('and it is the one place that does, not six call sites',
        (SRC.match(/getElementById\('contractContactBlock'\)/g) || []).length
          <= 3, 'a reveal wired per call site is one a call site forgets');
}
