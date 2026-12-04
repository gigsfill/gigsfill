/**
 * The three `_pub*` helpers, and the scope they are declared in.
 *
 * 2026-12-04, the owner, having un-ticked Draft on the Edit Gig screen
 * and saved:
 *
 *     *"error '_pubAskRoster is not defined' ... i changed a Draft gig,
 *     unclicked Draft button on Edit Gig. Saved Gig, sent email to my
 *     list of preferred artists...got this error."*
 *
 * `_pubLoadRoster`, `_pubConfirm` and `_pubAskRoster` were declared
 * INSIDE `_renderDraftBanner`, and a function declared inside another
 * function is invisible to that function's SIBLINGS. `publishAllDrafts`
 * and `publishOneGig` are siblings, and both call them -- so Publish All
 * Gigs threw `_pubLoadRoster is not defined` before publishing anything,
 * and publishing one gig threw `_pubAskRoster is not defined` the moment
 * the venue chose anybody to email. The journal has the exact shape:
 * `PUT /gigs/790` 200, `POST /api/gigs/790/publish` 200, and then NO
 * `POST /api/venues/21/lineup/ask-dates` at all -- the publish landed and
 * the emails the venue had just picked recipients for never went.
 *
 * It came out of the 2026-12-03 lift-out, when `publishAllDrafts` was
 * moved out of `#venueDraftPublishBtn`'s click handler so the Line-Up
 * tab's strip could share one publish sequence: the body went out and
 * these three did not, so `_renderDraftBanner`'s closing brace landed
 * after them. NOTHING FAILED AT LOAD -- the file parses either way, and
 * `_renderDraftBanner` quietly re-declared all three on every calendar
 * render for eleven days.
 *
 * WHY THIS TEST READS DEPTH. Both arrangements contain exactly the same
 * lines, in the same order, with the same text. Every "is it declared?",
 * "is it called?" and "is the name spelled right?" check passes against
 * the bug -- which is why eleven days of a green suite said nothing. The
 * only thing that differs is the brace DEPTH of the declaration, so that
 * is what is pinned: each helper must be declared at the same depth as
 * the functions that call it, and `_renderDraftBanner` must close before
 * the first of them.
 *
 * There is no jsdom here and nothing is rendered: this is a source
 * reading, and it says so.
 *
 * Run: node tests/js/the_publish_helpers_are_in_scope.js
 */
'use strict';

const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = path.join(ROOT, 'app/static/js/venue.create-gigs.js');

const EXPECTED_CHECKS = 19;
let failed = 0, checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name
              + (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (checks !== EXPECTED_CHECKS) {
    console.log('\nFAIL  ran ' + checks + ' checks, not ' + EXPECTED_CHECKS);
    process.exitCode = 1;
    return;
  }
  console.log(failed ? `\n${failed} FAILED of ${checks}`
                     : `\nALL PASS (${checks})`);
  process.exitCode = failed ? 1 : 0;
});

const src = fs.readFileSync(SRC, 'utf8');
const lines = src.split('\n');

/* Brace depth at the START of every line. Skips the four things that
   hold braces which are not scope -- line comments, block comments,
   quoted strings and template literals, whose `${...}` holes are real
   code and are counted. A regex literal is detected from the previous
   significant character, which is how `/` is told from division; get
   that wrong and the whole count drifts, so the final depth is asserted
   to be 0 below and that is the tripwire for this scanner itself. */
function depthByLine(text) {
  const out = new Array(text.length ? 2 : 2).fill(0);
  const res = [0, 0];            // res[1] = depth at the start of line 1
  let depth = 0, i = 0, line = 1, mode = null, prev = '';
  const tmpl = [];
  const n = text.length;
  while (i < n) {
    const c = text[i];
    if (c === '\n') {
      line++; res[line] = depth;
      if (mode === 'line') mode = null;
      i++; continue;
    }
    if (mode === 'line') { i++; continue; }
    if (mode === 'block') {
      if (c === '*' && text[i + 1] === '/') { mode = null; i += 2; continue; }
      i++; continue;
    }
    if (mode === "'" || mode === '"') {
      if (c === '\\') { i += 2; continue; }
      if (c === mode) mode = null;
      i++; continue;
    }
    if (mode === '`') {
      if (c === '\\') { i += 2; continue; }
      if (c === '`') { mode = null; i++; continue; }
      if (c === '$' && text[i + 1] === '{') {
        tmpl.push(depth); mode = null; depth++; i += 2; continue;
      }
      i++; continue;
    }
    if (c === '/' && text[i + 1] === '/') { mode = 'line'; i += 2; continue; }
    if (c === '/' && text[i + 1] === '*') { mode = 'block'; i += 2; continue; }
    if (c === "'" || c === '"' || c === '`') { mode = c; i++; continue; }
    if (c === '/') {
      if (prev === '' || '([{=,:;!&|?+-*%~^'.indexOf(prev) >= 0) {
        let j = i + 1, good = false;
        while (j < n) {
          if (text[j] === '\\') { j += 2; continue; }
          if (text[j] === '\n') break;
          if (text[j] === '[') {
            while (j < n && text[j] !== ']') {
              if (text[j] === '\\') j++;
              j++;
            }
          }
          if (text[j] === '/') { good = true; break; }
          j++;
        }
        if (good) { i = j + 1; prev = '/'; continue; }
      }
      i++; prev = '/'; continue;
    }
    if (c === '{') depth++;
    else if (c === '}') {
      depth--;
      if (tmpl.length && depth === tmpl[tmpl.length - 1]) {
        tmpl.pop(); mode = '`'; i++; continue;
      }
    }
    if (!/\s/.test(c)) prev = c;
    i++;
  }
  res.final = depth;
  void out;
  return res;
}

const depth = depthByLine(src);

ok('the brace scanner balances the whole file, so its depths mean something',
   depth.final === 0, 'final=' + depth.final);

// ── Where each name is declared, and where each is called ────────────
const DECL = {
  _renderDraftBanner: /^\s*(?:async\s+)?function _renderDraftBanner\s*\(/,
  _pubLoadRoster:     /^\s*(?:async\s+)?function _pubLoadRoster\s*\(/,
  _pubConfirm:        /^\s*(?:async\s+)?function _pubConfirm\s*\(/,
  _pubAskRoster:      /^\s*(?:async\s+)?function _pubAskRoster\s*\(/,
  publishAllDrafts:   /^\s*(?:async\s+)?function publishAllDrafts\s*\(/,
  publishOneGig:      /^\s*(?:async\s+)?function publishOneGig\s*\(/,
};
const declAt = {};
Object.keys(DECL).forEach(k => {
  const hits = [];
  lines.forEach((l, idx) => { if (DECL[k].test(l)) hits.push(idx + 1); });
  declAt[k] = hits;
});

Object.keys(DECL).forEach(k => {
  ok(k + ' is declared exactly once',
     declAt[k].length === 1, JSON.stringify(declAt[k]));
});

const HELPERS = ['_pubLoadRoster', '_pubConfirm', '_pubAskRoster'];
const CALLERS = ['publishAllDrafts', 'publishOneGig'];

/* THE RULE. A helper has to be declared at the same depth as the
   functions that call it -- siblings in one scope -- and all five sit
   directly inside the page's one DOMContentLoaded handler, which is
   depth 1. Pinning the relationship rather than the number 1 would pass
   if somebody nested ALL of them together, which still works; pinning
   the number as well is what catches the next lift-out that drags one
   half out and leaves the other behind. */
const callerDepths = CALLERS.map(k => depth[declAt[k][0]]);
ok('both publish entry points are declared at the same depth',
   callerDepths[0] === callerDepths[1], callerDepths.join(' vs '));
ok('and that depth is 1 -- directly inside the page’s DOMContentLoaded',
   callerDepths[0] === 1, 'depth=' + callerDepths[0]);

HELPERS.forEach(h => {
  const d = depth[declAt[h][0]];
  ok(h + ' is a SIBLING of the functions that call it, not nested in one',
     d === callerDepths[0],
     'helper depth=' + d + ', caller depth=' + callerDepths[0]);
});

/* And the specific arrangement that broke: `_renderDraftBanner` must be
   CLOSED before the first helper is declared. Its own depth being 1 is
   not enough -- that was true on 2026-12-03 too, while its closing brace
   sat 540 lines further down with all three helpers inside it. */
const bannerAt = declAt._renderDraftBanner[0];
let bannerEnd = -1;
for (let k = bannerAt; k < lines.length; k++) {
  if (depth[k + 1] === 1 && k + 1 > bannerAt) { bannerEnd = k + 1; break; }
}
ok('_renderDraftBanner’s body ends somewhere', bannerEnd > bannerAt,
   'opens ' + bannerAt + ', back to depth 1 at ' + bannerEnd);
HELPERS.forEach(h => {
  ok(h + ' is declared AFTER _renderDraftBanner has closed',
     declAt[h][0] > bannerEnd,
     h + ' at ' + declAt[h][0] + ', banner closed by ' + bannerEnd);
});

/* The calls themselves still have to be there: a "fix" that deleted the
   ask would pass every depth check above. */
HELPERS.forEach(h => {
  const called = new RegExp('(?:await\\s+)?' + h + '\\s*\\(')
    .test(src.replace(DECL[h], ''));
  ok(h + ' is still actually called by something', called);
});

console.log('\n(Source reading only — no DOM, nothing rendered.)');
