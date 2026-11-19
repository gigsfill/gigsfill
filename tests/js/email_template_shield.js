/* The WYSIWYG round-trip must not destroy {{mustache}} conditionals.
 *
 * 2026-11-16. Every email template is an HTML table and the conditional
 * blocks wrap table ROWS:
 *
 *     {{#band_formats}}<tr>…</tr>{{/band_formats}}
 *
 * HTML5's "in table" insertion mode foster-parents character tokens OUT of
 * the table. TinyMCE sets content with innerHTML and reads it back with
 * getContent(), so opening such a template and pressing Save rewrote it as
 * `{{#band_formats}}{{/band_formats}}` above the table with the row left
 * unconditional. Measured against the real templates when this was
 * written (69 of them): 36 collapse at least one conditional this way. None had been saved through the editor
 * yet, so nothing needed repairing -- this is the guard, not a cleanup.
 *
 * Driven against the REAL templates, through a spec-compliant parser, so
 * "it works" means the shipped bodies survive, not that a toy string does.
 *
 *   node tests/js/email_template_shield.js
 */
const path = require('path');
const { execFileSync } = require('child_process');

let JSDOM;
try { ({ JSDOM } = require('jsdom')); }
catch (e) {
  console.log('SKIP: jsdom not installed (npm install jsdom)');
  process.exit(0);
}

const S = require(path.resolve(__dirname, '../../app/static/js/email-template-shield.js'));
const dom = new JSDOM('<!doctype html><body>').window.document;

// The shipped templates, straight out of the Python module.
const BODIES = JSON.parse(execFileSync(
  path.resolve(__dirname, '../../venv/bin/python'),
  ['-c',
   'import sys, json; sys.path.insert(0, "' + path.resolve(__dirname, '../..') + '");' +
   'from backend.email_templates import TEMPLATES;' +
   'print(json.dumps({k: v["body"] for k, v in TEMPLATES.items()}))'],
  { encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 }));

// What TinyMCE does to content: innerHTML in, innerHTML out.
function tinymce(html) {
  const el = dom.createElement('div');
  el.innerHTML = html;
  return el.innerHTML;
}
const save = html => S.fromEditor(tinymce(S.toEditor(html, dom)), dom);

let failures = 0;
function check(label, ok, detail) {
  if (!ok) { failures++; if (detail) console.log('        ' + detail); }
  console.log(`  ${ok ? 'ok  ' : 'FAIL'}  ${label}`);
}

const keys = Object.keys(BODIES);
console.log(`\ndriving ${keys.length} real templates\n`);

// ── the bug this exists to stop ───────────────────────────────────────────
let unshielded = 0;
keys.forEach(k => {
  const out = tinymce(BODIES[k]);
  if (S.emptyConditionals(out).length > S.emptyConditionals(BODIES[k]).length) unshielded++;
});
check(`the unshielded round-trip really does collapse conditionals (${unshielded} templates)`,
      unshielded > 20,
      'if this ever reads 0 the premise is gone and the shield may be removable');

// ── and that it is stopped ────────────────────────────────────────────────
const broken = [];
keys.forEach(k => {
  const out = save(BODIES[k]);
  if (S.emptyConditionals(out).length !== S.emptyConditionals(BODIES[k]).length)
    broken.push([k, 'conditional collapsed']);
  else if (S.unbalancedConditionals(out).length)
    broken.push([k, 'unbalanced: ' + S.unbalancedConditionals(out).join(',')]);
});
check('no template loses a conditional through the shielded editor',
      broken.length === 0, broken.slice(0, 5).map(b => b.join(' - ')).join('\n        '));

// ── every tag survives, in order ──────────────────────────────────────────
const drifted = keys.filter(k => S.tags(save(BODIES[k])).join('|') !== S.tags(BODIES[k]).join('|'));
check('every {{tag}} survives in document order', drifted.length === 0,
      drifted.slice(0, 5).join(', '));

// ── conditionals still wrap the same rows ─────────────────────────────────
const wraps = h => (h.match(/\{\{#\w+\}\}\s*<tr/g) || []).length;
const unwrapped = keys.filter(k => wraps(save(BODIES[k])) !== wraps(BODIES[k]));
check('conditional rows are still conditional', unwrapped.length === 0,
      unwrapped.slice(0, 5).join(', '));

// ── stable under repeated saves ───────────────────────────────────────────
// The bug that caught this: tags inside an ATTRIBUTE value (the CTA button's
// href carries {{artist_id}}) were being shielded too, escaped on the way
// out and re-shielded on the next open, nesting one layer deeper per save.
const unstable = keys.filter(k => { const a = save(BODIES[k]); return save(a) !== a; });
check('saving the same template twice changes nothing the second time',
      unstable.length === 0, unstable.slice(0, 5).join(', '));

const grew = keys.filter(k => { const a = save(BODIES[k]); return save(a).length > a.length; });
check('a repeated save does not grow the body', grew.length === 0, grew.slice(0, 5).join(', '));

// ── tags outside tables stay visible ──────────────────────────────────────
// Hiding {{artist_name}} inside a comment would make the editor useless for
// the thing it is actually for.
// A tag inside a <td> is ordinary content and must stay READABLE -- as text
// the admin can see, whether or not it is wrapped in an atomic chip. A bare
// tag sitting in table context ({{slots_html}}, {{slots_table_rows}},
// {{line_items}}) has nowhere valid to live and is SUPPOSED to ride as a
// comment.
// The placeholders that sit inside a cell in the SOURCE -- these are the
// ones the admin reads and edits, so every one must still be visible text in
// the editor. Tags that only ever appear bare in table context are excluded:
// those are the row emitters, and riding as a comment is the point of them.
const inCellNames = h => new Set(
  (String(h).match(/<t[dh][^>]*>[^<]*(\{\{\w[^{}]*\}\})/g) || [])
    .map(m => m.match(/\{\{\w[^{}]*\}\}/)[0]));
const uncommented = h => String(h).replace(/<!--[\s\S]*?-->/g, '');
const hidden = keys.filter(k => {
  const ed = uncommented(S.toEditor(BODIES[k], dom));
  return [...inCellNames(BODIES[k])].some(tag => ed.indexOf(tag) === -1);
});
check('ordinary {{vars}} in text stay visible in the editor', hidden.length === 0,
      hidden.slice(0, 5).join(', '));

// ── the editable shape ────────────────────────────────────────────────────
const asRows = keys.filter(k => /\{\{#\w+\}\}\s*<tr/.test(BODIES[k]))
                   .filter(k => !/data-gf-if=/.test(S.toEditor(BODIES[k], dom)));
check('conditional rows reach the editor as tr[data-gf-if], not hidden comments',
      asRows.length === 0, asRows.slice(0, 5).join(', '));

// ── deleting a conditional row takes its condition with it ────────────────
(function () {
  const k = keys.find(x => /\{\{#\w+\}\}\s*<tr/.test(BODIES[x]));
  const el = dom.createElement('div');
  el.innerHTML = S.toEditor(BODIES[k], dom);
  const row = el.querySelector('tr[data-gf-if]');
  const name = row.getAttribute('data-gf-if');
  row.parentNode.removeChild(row);                       // what the admin does
  const out = S.fromEditor(el.innerHTML, dom);
  check('deleting a conditional row leaves no orphaned {{#x}}{{/x}}',
        S.emptyConditionals(out).indexOf(name) === -1 &&
        S.unbalancedConditionals(out).indexOf(name) === -1,
        'orphans: ' + JSON.stringify(S.emptyConditionals(out)));
})();

// ── adding a row is what the owner asked for ──────────────────────────────
(function () {
  const k = keys.find(x => /\{\{#\w+\}\}\s*<tr/.test(BODIES[x]));
  const el = dom.createElement('div');
  el.innerHTML = S.toEditor(BODIES[k], dom);
  const row = el.querySelector('tr[data-gf-if]');
  const fresh = dom.createElement('tr');
  fresh.innerHTML = '<td>Doors</td><td>{{doors_time}}</td>';
  row.parentNode.insertBefore(fresh, row);
  const out = S.fromEditor(el.innerHTML, dom);
  check('a row added in the editor comes back out as a plain <tr>',
        out.indexOf('{{doors_time}}') !== -1 &&
        S.unbalancedConditionals(out).length === 0);
})();

// ── detectors ─────────────────────────────────────────────────────────────
check('emptyConditionals spots the exact damage this prevents',
      S.emptyConditionals('{{#a}}{{/a}}x').join() === 'a');
check('unbalancedConditionals spots a missing close',
      S.unbalancedConditionals('{{#a}}<tr></tr>').join() === 'a');
check('unbalancedConditionals accepts a well-formed pair',
      S.unbalancedConditionals('{{#a}}<tr></tr>{{/a}}').length === 0);
check('toEditor is idempotent', (function () {
  // Every template, not just one: a second open must not chip a chip.
  const bad = keys.filter(k => {
    const once = S.toEditor(BODIES[k], dom);
    return S.toEditor(once, dom) !== once;
  });
  if (bad.length) console.log('        ' + bad.slice(0, 5).join(', '));
  return bad.length === 0;
})());

// ── atomic placeholders (known issue 25) ──────────────────────────────────
(function () {
  const withVar = keys.filter(k => /<t[dh][^>]*>[^<]*\{\{\w+\}\}/.test(BODIES[k]));
  check('text placeholders reach the editor as atomic chips',
        withVar.length > 0 &&
        withVar.every(k => /data-gf-var/.test(S.toEditor(BODIES[k], dom))));
  check('the chip is the class TinyMCE treats as one unit',
        /mceNonEditable/.test(S.toEditor(BODIES[withVar[0]], dom)));
  check('chips do not survive into the saved body',
        !/data-gf-var|mceNonEditable/.test(save(BODIES[withVar[0]])));

  // The reported damage, in all three shapes it takes.
  const shapes = {
    'span between the braces': '<p>{<span style="font-size:18px">{venue_name}}</span></p>',
    'span around the tail':    '<p>{{venue_name<b>}}</b></p>',
    'span inside the name':    '<p>{{venue<i>_name</i>}}</p>',
  };
  Object.keys(shapes).forEach(name => {
    check('a placeholder split by a ' + name + ' is detected',
          S.splitPlaceholders(shapes[name]).length === 1,
          JSON.stringify(S.splitPlaceholders(shapes[name])));
  });
  check('a clean body has no split placeholders',
        keys.every(k => S.splitPlaceholders(BODIES[k]).length === 0),
        JSON.stringify(keys.filter(k => S.splitPlaceholders(BODIES[k]).length).slice(0, 4)));

  // A style applied INSIDE a chip is discarded rather than saved into the
  // middle of a placeholder.
  const ed = dom.createElement('div');
  ed.innerHTML = S.toEditor('<p>Hello {{venue_name}}</p>', dom);
  const chip = ed.querySelector('[data-gf-var]');
  chip.innerHTML = '{<span style="font-size:18px">{venue_name}}</span>';
  const saved = S.fromEditor(ed.innerHTML, dom);
  check('a style forced inside a chip does not reach the saved body',
        saved.indexOf('{{venue_name}}') !== -1 && saved.indexOf('<span') === -1,
        JSON.stringify(saved));
})();

// ── the save guard, driven rather than grepped ────────────────────────────
// Sliced out of the shipped file and run for real. A text-presence test let
// a mutant that replaced the guard's condition with `false` through.
(function () {
  const fs = require('fs');
  const src = fs.readFileSync(
    path.resolve(__dirname, '../../app/static/js/admin-templates.js'), 'utf8');
  const start = src.indexOf('function _guardConditionals(body)');
  if (start === -1) { check('the save guard is a function a test can drive', false); return; }
  // brace-match out of the closure
  let i = src.indexOf('{', start), depth = 0, end = -1;
  for (let j = i; j < src.length; j++) {
    if (src[j] === '{') depth++;
    else if (src[j] === '}') { depth--; if (!depth) { end = j + 1; break; } }
  }
  const fn = new Function('_shield', src.slice(start, end) + '; return _guardConditionals;')
             (() => S);

  check('a healthy body saves', fn('{{#a}}<tr></tr>{{/a}}') === null);
  check('a real template saves', fn(BODIES[keys[0]]) === null);

  const collapsed = fn('{{#band_formats}}{{/band_formats}}<table><tr></tr></table>');
  check('a collapsed conditional is refused', typeof collapsed === 'string');
  check('...and the refusal names it', !!collapsed && collapsed.indexOf('band_formats') !== -1);

  const unbal = fn('{{#a}}<tr></tr>');
  check('an unclosed conditional is refused', typeof unbal === 'string');
  check('...and the refusal names it', !!unbal && unbal.indexOf('a') !== -1);

  check('a mismatched close is refused', typeof fn('{{#a}}<tr></tr>{{/b}}') === 'string');

  // The exact damage the shield prevents, as it would arrive from TinyMCE.
  const wrecked = tinymce(BODIES[keys.find(k =>
    S.emptyConditionals(tinymce(BODIES[k])).length)]);
  check('the unshielded round-trip output is refused by the guard',
        typeof fn(wrecked) === 'string');
})();

console.log(failures ? `\n${failures} failure(s)` : '\nall good');
process.exit(failures ? 1 : 0);
