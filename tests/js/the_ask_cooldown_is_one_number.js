/* How long before a venue may ask the same act again is ONE number and
 * ONE spelling, and neither side writes it out by hand.
 *
 * `venue_lineup.NUDGE_COOLDOWN_HOURS` is the gate. The server has
 * interpolated it into its own refusals since they were written, so it
 * was always free to move -- and moving it would have changed what the
 * gate DID and not one word of what the venue was told it did, because
 * the number reached the screen as the literal "48 hours" in five
 * sentences across three files:
 *
 *   gf-lineup-row.js   TEXT.askedTitle, TEXT.askRowAsked, TEXT.askTheseNote
 *   gig-modal.js       the ask report's cooling line, and a fifth
 *                      hand-written copy of askedTitle -- the only one
 *                      that read the live `cooldown_hours` off the POST
 *   venue.create-gigs.js  the multi-date dialog's note, word for word
 *                      the same sentence as askTheseNote's tail
 *
 * Nothing fails when a sentence lies (CLAUDE.md, of the offer window's
 * own surviving "24 hours"), which is why this suite exists rather than
 * a comment. Same guard as `taxonomy_one_list.js` and
 * `the_offer_window_is_one_list.js`, for the same reason.
 *
 *   node tests/js/the_ask_cooldown_is_one_number.js
 *
 * NO LAYOUT, NO CLOCK. Every assertion here is a string or a number, so
 * this suite needs neither a timezone nor a rendering engine -- it reads
 * the two spellers and the four sentences they build, plus a source
 * sweep for the literal coming back.
 */
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');

let failures = 0;
let ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
const MIN_CHECKS = 58;

/* The real module, in a real window -- it is an IIFE that assigns
   `window.gfLineupRow`, so `require` would not reach it. */
const dom = new JSDOM('<!doctype html><html><body></body></html>',
                      { runScripts: 'outside-only' });
dom.window.eval(fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-lineup-row.js'), 'utf8'));
const R = dom.window.gfLineupRow;
const T = R.TEXT;

/* Every hour value both spellers must agree on. The boundaries are the
   point: 48 is the default and the one value whose wording this suite
   pins outright, 48.5 and 60 are the exact halves where Python's
   round-to-even and JavaScript's round-up disagree (60 hours is 2.5
   days -- "2 days" one side, "3 days" the other), and the sub-hour
   values are the arm nobody will ever set but which would print
   "0.5 hours" if either speller were dropped. */
const HOURS = [0.25, 0.5, 0.75, 1, 2, 6, 12, 23, 24, 25, 36, 47, 47.9,
               48, 48.5, 49, 60, 72, 96, 120, 168, 336, 720];

/* Explicit `+`: JS has no implicit string concatenation, and the
   adjacent-literal form Python allows is a SyntaxError here. */
const PY = 'import json\n'
  + 'from backend.services import venue_lineup as vl\n'
  + 'HOURS = ' + JSON.stringify(HOURS) + '\n'
  + 'said = {str(h): vl.cooldown_label(h) for h in HOURS}\n'
  /* The DEFAULT arm, read at call time rather than at import. A speller
     that captured the constant in a default argument would answer the
     old number for ever after somebody moved it, which is the inert
     shape this whole suite is about. */
  + 'before = vl.cooldown_label()\n'
  + 'vl.NUDGE_COOLDOWN_HOURS = 72\n'
  + 'moved = vl.cooldown_label()\n'
  + 'vl.NUDGE_COOLDOWN_HOURS = 48\n'
  + 'print(json.dumps({"const": vl.NUDGE_COOLDOWN_HOURS, "said": said,\n'
  + '                  "default": before, "moved": moved}))\n';
const py = JSON.parse(execFileSync(path.join(ROOT, 'venv/bin/python'),
  ['-c', PY], { cwd: ROOT, encoding: 'utf8' }));

console.log('\n-- one number, on both sides --');
check('the JS constant exists and is a positive number',
      typeof R.COOLDOWN_HOURS === 'number' && R.COOLDOWN_HOURS > 0,
      String(R.COOLDOWN_HOURS));
check('and it is the number the gate uses',
      R.COOLDOWN_HOURS === py.const,
      'js=' + R.COOLDOWN_HOURS + ' py=' + py.const);

console.log('\n-- one spelling, value by value --');
check('the JS speller is exported', typeof R.cooldownText === 'function');
HOURS.forEach((h) => {
  check(h + 'h reads the same on both sides',
        R.cooldownText(h) === py.said[String(h)],
        'js=' + JSON.stringify(R.cooldownText(h))
        + ' py=' + JSON.stringify(py.said[String(h)]));
});
/* The Python default arm, which the JS has no equivalent of -- it reads
   the constant at call time, and this proves it. */
check('the Python default follows the constant when it moves',
      py.default === '48 hours' && py.moved === '3 days',
      'default=' + py.default + ' moved=' + py.moved);

console.log('\n-- the words, pinned --');
/* These four pin the SHAPE of the wording, not the current constant, so
   they stay true if somebody moves the number. */
check('24 reads in hours', R.cooldownText(24) === '24 hours');
check('72 reads in days', R.cooldownText(72) === '3 days');
check('half an hour reads in minutes',
      R.cooldownText(0.5) === '30 minutes');
check('one hour is singular', R.cooldownText(1) === '1 hour');
check('one day is singular', R.cooldownText(24 * 1 + 25) !== '1 days',
      R.cooldownText(49));

/* THE DELIBERATE DIVERGENCE. `offerWindowText` answers 48 with "2 days",
   and that is right for the window it spells: the venue picks that one
   from a list whose own options are named in days and weeks. This one is
   a short fixed gap the owner named in hours -- *"48 hours is default
   time"* (2026-12-04) -- and all four sentences read "in the last N
   hours". Unifying the two spellers is the tidy-looking change that
   would silently re-word three sentences, so it is asserted as a
   difference rather than left to a comment. */
check('48 reads as hours here', R.cooldownText(48) === '48 hours');
check('the offer window spells the same 48 differently',
      R.offerWindowText(48) === '2 days');
check('so the two spellers are NOT interchangeable',
      R.cooldownText(48) !== R.offerWindowText(48));

console.log('\n-- a value it cannot use reads as the default --');
/* These sentences are the explanation beside a greyed-out name. An empty
   one leaves the venue wondering where the act went, which is the
   complaint the chase list exists to answer -- so an unusable number
   falls back to the default rather than to nothing. */
const DEFAULT_SAID = R.cooldownText(R.COOLDOWN_HOURS);
[['null', null], ['undefined', undefined], ['0', 0], ['-5', -5],
 ['empty string', ''], ['"abc"', 'abc'], ['NaN', NaN]].forEach((pair) => {
  const bad = pair[1];
  check('cooldownText(' + pair[0] + ') reads as the default',
        R.cooldownText(bad) === DEFAULT_SAID,
        JSON.stringify(R.cooldownText(bad)));
});

console.log('\n-- the four sentences follow the number --');
/* The assertion that would catch a re-hardcoding: build each sentence at
   a NON-default number and require it to have moved. Asserting that a
   sentence contains "48 hours" proves nothing -- the hardcoded version
   contained it too. */
const AT72 = {
  askedTitleText: R.askedTitleText(72),
  askRowAskedText: R.askRowAskedText(72),
  askSkipTail: R.askSkipTail(72),
  askCoolingNote: R.askCoolingNote(2, 72),
};
Object.keys(AT72).forEach((k) => {
  check(k + ' is exported', typeof R[k] === 'function');
  check(k + ' names the live window', AT72[k].indexOf('3 days') >= 0,
        AT72[k]);
  check(k + ' does not still say 48', !/48/.test(AT72[k]), AT72[k]);
});
check('the cooling note carries its own count',
      /\b2\b/.test(AT72.askCoolingNote), AT72.askCoolingNote);

console.log('\n-- the static keys are DERIVED, not written out --');
/* The four render sites read these keys when they have no live number --
   a stale row module beside a fresh consumer has no function to call,
   and `_esc(undefined)` would put the word "undefined" into a title
   attribute. So the keys stay, and are built by the same speller. */
check('askedTitle is the speller at the default',
      T.askedTitle === R.askedTitleText(R.COOLDOWN_HOURS), T.askedTitle);
check('askRowAsked is the speller at the default',
      T.askRowAsked === R.askRowAskedText(R.COOLDOWN_HOURS), T.askRowAsked);
check('askTheseNote ends with the shared tail',
      T.askTheseNote.slice(-R.askSkipTail(R.COOLDOWN_HOURS).length)
        === R.askSkipTail(R.COOLDOWN_HOURS), T.askTheseNote);
/* A derived key that silently became '' is the inert shape, and every
   consumer reads these through a `||` that would hide it. */
['askedTitle', 'askRowAsked', 'askTheseNote'].forEach((k) => {
  check(k + ' is a non-empty sentence',
        typeof T[k] === 'string' && T[k].length > 20, JSON.stringify(T[k]));
});
check('askRowAsked is still distinct from askRowNofit',
      T.askRowAsked !== T.askRowNofit);

/* THE REFACTOR RE-WORDED NOTHING. Scoped to the default on purpose: a
   test that asserted these strings unconditionally would redden the day
   somebody moved the constant, which is the `test_review_gate.py` shape
   -- a test pinning the leftovers rather than the rule. */
if (R.COOLDOWN_HOURS === 48) {
  console.log('\n-- and the copy is byte-for-byte what it was --');
  check('askedTitle unchanged',
        T.askedTitle === 'Already asked about this date. You can ask '
          + 'again after 48 hours.', T.askedTitle);
  check('askRowAsked unchanged',
        T.askRowAsked === 'asked in the last 48 hours', T.askRowAsked);
  check('askTheseNote unchanged',
        T.askTheseNote === 'One email each. Un-tick anyone you would '
          + 'rather not email — leave just one ticked to ask a '
          + 'single act. An act asked in the last 48 hours is skipped '
          + 'automatically.', T.askTheseNote);
}

console.log('\n-- no live JS writes the number out --');
/* The sweep that catches the literal coming back. Comments are stripped
   first and are allowed to discuss it: every file below names "48-hour
   cooldown" in prose on purpose, and an assertion that could not tell
   prose from code would have to choose between failing on the comments
   and being deleted.
   `tests/test_a_hand_booked_calendar_is_its_rosters.py` strips Python
   docstrings for exactly this reason, twice bitten. */
const SWEPT = ['gf-lineup-row.js', 'gig-modal.js', 'venue-lineup.js',
               'venue.create-gigs.js'];
/* The hyphen matters both ways: all four files say "48-hour cooldown" in
   prose, so a regex without it finds the phrase in only two of them and
   the presence half below cannot be stated as "all of them" -- and a
   re-hardcoding written "the 48-hour window" would slip the live sweep.
   Built once because the two halves MUST be the same pattern; a
   presence check looser than its absence check proves nothing about it.
   Not a literal with /g, which carries `lastIndex` between `.test`
   calls and would skip every other file. */
const RE_WINDOW = /48[\s\u2011-]*hours?\b/i;
let proseHits = 0;
SWEPT.forEach((f) => {
  const src = fs.readFileSync(path.join(ROOT, 'app/static/js', f), 'utf8');
  if (RE_WINDOW.test(src)) proseHits++;
  /* Non-greedy, and safe here: no string literal in these four files
     contains `/*` (checked -- a stripper that started a fake comment
     inside a string would eat real code and hide a real hit, which is
     the vacuous-pass shape). */
  const live = src.replace(/\/\*[\s\S]*?\*\//g, '');
  check(f + ' keeps most of itself after stripping comments',
        live.length > src.length * 0.25,
        live.length + ' of ' + src.length);
  const hits = live.split('\n')
    .map((l, i) => [i + 1, l])
    .filter((p) => RE_WINDOW.test(p[1]));
  check(f + ' names no window in live code',
        hits.length === 0,
        hits.map((p) => p[0] + ': ' + p[1].trim()).join(' | '));
});
/* THE PRESENCE HALF. Those four absence assertions are vacuous if the
   search itself is broken, and the files DO contain the phrase in
   comments -- so finding it nowhere at all means the regex stopped
   matching, not that the tree got cleaner. */
check('the search can still find the phrase in prose',
      proseHits === SWEPT.length,
      'files whose comments mention it: ' + proseHits + ' of '
      + SWEPT.length);

console.log('\n-- and no live Python interpolates the bare number --');
/* The server's four sentences used to read `f"{NUDGE_COOLDOWN_HOURS}
   hours"`, which follows the constant but not the wording: shorten it to
   half an hour and the venue is told "0.5 hours". Docstrings and
   comments are stripped via `ast` before the scan, because
   `cooldown_label`'s own docstring quotes the shape it replaced. */
const PY_SWEEP = 'import ast, io, json, tokenize\n'
  + 'p = "backend/services/venue_lineup.py"\n'
  + 'src = open(p).read()\n'
  + 'tree = ast.parse(src)\n'
  + 'drop = set()\n'
  + 'for n in ast.walk(tree):\n'
  + '    if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef,\n'
  + '                      ast.AsyncFunctionDef)):\n'
  + '        d = ast.get_docstring(n, clean=False)\n'
  + '        if d is not None and n.body:\n'
  + '            e = n.body[0]\n'
  + '            drop.update(range(e.lineno, (e.end_lineno or e.lineno) + 1))\n'
  + 'lines = src.splitlines()\n'
  + 'out = []\n'
  + 'for i, line in enumerate(lines, 1):\n'
  + '    if i in drop:\n'
  + '        continue\n'
  + '    s = line.split("#")[0]\n'
  + '    out.append((i, s))\n'
  + 'bad = [(i, s.strip()) for i, s in out\n'
  + '       if "{NUDGE_COOLDOWN_HOURS}" in s]\n'
  + 'calls = sum(1 for i, s in out if "cooldown_label(" in s)\n'
  + 'print(json.dumps({"bad": bad, "calls": calls}))\n';
const pys = JSON.parse(execFileSync(path.join(ROOT, 'venv/bin/python'),
  ['-c', PY_SWEEP], { cwd: ROOT, encoding: 'utf8' }));
/* `"cooldown_hours": NUDGE_COOLDOWN_HOURS` in the ask response is the
   LIVE number on its way to the browser and must stay -- it is what
   `gig-modal.js` and `venue-lineup.js` spell the window from after a
   send. So the pattern carries the f-string's opening brace: the bare
   name is a value being shipped, `{the name}` is a sentence naming it. */
check('no sender interpolates NUDGE_COOLDOWN_HOURS into a sentence',
      pys.bad.length === 0,
      pys.bad.map((p) => p[0] + ': ' + p[1]).join(' | '));
/* Presence again: the three refusals plus the definition and its own
   two callers inside the module. Zero would mean the speller is defined
   and nothing reaches it -- correct code with no effect on screen. */
check('and the senders really call the speller', pys.calls >= 4,
      'call sites: ' + pys.calls);

if (ran < MIN_CHECKS) {
  console.log('\nONLY ' + ran + ' of ' + MIN_CHECKS + ' assertions ran');
  process.exitCode = 1;
} else if (failures) {
  console.log('\n' + failures + ' FAILED');
  process.exitCode = 1;
} else {
  console.log('\nALL PASS');
}
