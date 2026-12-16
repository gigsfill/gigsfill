/* Every id a script dereferences ON THE SPOT exists in the pages it
 * ships with.
 *
 * `document.getElementById('x').foo` THROWS when `#x` is absent, taking
 * the rest of the branch with it. `document.querySelector('#x .y')`
 * returns null and is usually guarded, so it fails silently instead --
 * which is why this sweep is deliberately limited to IMMEDIATE derefs.
 * A lookup assigned and then guarded is safe however absent the id is.
 *
 * This repo has shipped that bug three times, each time because an id
 * belongs to ONE page: `venue.create-gigs.js` reached for
 * `#modalOverlay`, which exists only on `artist-book-gigs.html`, so the
 * venue calendar's cancelled-gig branch threw AFTER setting the title
 * and the modal never appeared (2026-12-02); `modals.js`'s
 * `sendPasswordReset` reached for the same id on `index.html`
 * (2026-12-13).
 *
 * `tests/js/a_cancelled_gig_still_opens.js` pins that rule for ONE
 * file. This is the same rule for the whole tree -- written after a
 * 2026-12-16 sweep found two more, both of them dead code holding a
 * guaranteed TypeError:
 *
 *   - `admin-logs.js`'s `window.initLogsTab`, whose first two lines
 *     were `if (getElementById('logsInitialized')) return;` followed by
 *     `getElementById('logsInitialized').value = '1'` -- so the guard
 *     could only fall through to a null deref, and `fetchLogs` was
 *     never reached. Nothing called it (the tab starts from
 *     `admin.html`'s tab switch), but it sat on `window` under the name
 *     somebody wiring that tab would reach for.
 *   - `user-profile.js`'s v82 delete-confirm cluster, driving
 *     `#deleteConfirmModal` / `#deleteConfirmMessage`, neither of which
 *     is on that page; superseded by the Jul 2026 flow below it.
 *
 * Both were deleted, which is why the sweep is kept: dead code with a
 * confident name is what the next reader calls.
 *
 *   node tests/js/an_id_a_branch_derefs_must_exist.js
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const JSDIR = path.join(ROOT, 'app/static/js');

let failures = 0, ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}

/* Comments stripped LINE-WISE. The char-scanning stripper used
   elsewhere here reads `/` + quote as a string start, so a regex
   literal like /'/g desynchronises everything after it (2026-12-15). */
function stripJs(src) {
  const out = [];
  let inBlock = false;
  for (const raw of src.split('\n')) {
    const t = raw.trim();
    if (inBlock) { if (t.includes('*/')) inBlock = false; continue; }
    if (t.startsWith('/*')) { if (!t.includes('*/')) inBlock = true; continue; }
    if (t.startsWith('//')) continue;
    out.push(raw);
  }
  return out.join('\n');
}

/* Brace-matched body of a named function, so an exemption covers
   exactly that function and not a fixed window around it. */
function fnBody(src, name) {
  const start = src.indexOf('function ' + name);
  if (start < 0) return null;
  let i = src.indexOf('{', start), depth = 0;
  for (; i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}') { depth--; if (!depth) return src.slice(start, i + 1); }
  }
  return null;
}

/* DEAD CODE, EXEMPT BY NAME AND WITH ITS REASON. `openVenueDayGigsModal`
   was copied wholesale from the artist page and is called by nothing. It
   is left in place deliberately (CLAUDE.md), so its ids must not count
   against the live check -- but a_cancelled_gig_still_opens.js fails if
   it ever gains a caller, which is what keeps this exemption honest. */
const DEAD = { 'venue.create-gigs.js': ['openVenueDayGigsModal'] };

const js = {};
for (const f of fs.readdirSync(JSDIR).filter(n => n.endsWith('.js'))) {
  let src = stripJs(fs.readFileSync(path.join(JSDIR, f), 'utf8'));
  for (const fn of (DEAD[f] || [])) {
    const body = fnBody(src, fn);
    if (body) src = src.replace(body, '');
  }
  js[f] = src;
}

const DEREF = /getElementById\(\s*['"]([A-Za-z_][\w-]*)['"]\s*\)\s*\./g;
const derefs = {};
let totalIds = 0;
for (const [f, src] of Object.entries(js)) {
  const ids = new Set();
  let m;
  DEREF.lastIndex = 0;
  while ((m = DEREF.exec(src))) ids.add(m[1]);
  if (ids.size) { derefs[f] = ids; totalIds += ids.size; }
}

const pages = fs.readdirSync(path.join(ROOT, 'app')).filter(n => n.endsWith('.html'));
const bad = [];
let pairs = 0;
for (const p of pages) {
  const html = fs.readFileSync(path.join(ROOT, 'app', p), 'utf8');
  const loaded = [...html.matchAll(/<script[^>]+src="[^"]*\/static\/js\/([^"?]+)/g)].map(x => x[1]);
  const ids = new Set([...html.matchAll(/\bid="([^"]+)"/g)].map(x => x[1]));
  // ids the page's own scripts build at runtime
  for (const j of loaded) {
    const s = js[j] || '';
    for (const re of [/\.id\s*=\s*['"]([\w-]+)['"]/g, /id="([\w-]+)"/g, /id='([\w-]+)'/g]) {
      for (const x of s.matchAll(re)) ids.add(x[1]);
    }
  }
  for (const j of loaded) {
    for (const id of (derefs[j] || [])) {
      pairs++;
      if (!ids.has(id)) bad.push(`${p}  ${j}  #${id}`);
    }
  }
}

console.log('\n-- the sweep can see something --');
check('scripts with immediate derefs were found',
      Object.keys(derefs).length >= 20 && totalIds >= 200,
      Object.keys(derefs).length + ' files, ' + totalIds + ' ids'
      + ' -- an absence assertion over an empty scan passes for free');
check('and it checked them against real pages',
      pairs >= 300, pairs + ' (page, id) pairs checked');
check('the dead-code exemption removed something',
      !/openVenueDayGigsModal/.test(js['venue.create-gigs.js'] || ''),
      'if that function is gone or renamed, drop it from DEAD');

console.log('\n-- no branch derefs an id its page does not have --');
check('every immediately-dereferenced id exists', bad.length === 0,
      '\n    ' + bad.join('\n    '));

console.log('');
console.log(failures ? '\n' + failures + ' FAILED' : '\nALL PASS');
process.exit(failures ? 1 : 0);
