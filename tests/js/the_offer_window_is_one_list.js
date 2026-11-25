/* How long an offer may stay open is defined ONCE on each side, and the
 * two sides agree.
 *
 * 2026-11-23, the owner: *"can we make the timeframe user adjustable? 24
 * hours is too fast. the user might be ok with 2 weeks! if we have it on
 * this offer popup, default to 7 days, but make it editable."*
 *
 * The choices live in `venue_lineup.OFFER_WINDOW_CHOICES_HOURS` and in
 * `gf-lineup-row.js`. Drift between them is not cosmetic: the route
 * validates against the Python bounds, so a choice only the dialog knows
 * about is a 400 the venue cannot act on, and a Python bound the dialog
 * does not know about is a setting the venue can never reach. Same guard
 * as `taxonomy_one_list.js`, for the same reason.
 *
 *   node tests/js/the_offer_window_is_one_list.js
 */
/* THIS SUITE RUNS IN A VENUE'S TIMEZONE, not the droplet's.
 *
 * Set before anything constructs a `Date`, and it has to be: node
 * re-reads TZ per call, so this changes what `daysUntil` computes. UTC
 * is the one timezone in which `new Date('2026-11-26')` and
 * `new Date(2026, 10, 26)` agree, so a suite running there cannot tell
 * the two apart -- and that is exactly the bug `daysUntil` is written
 * field-by-field to avoid. A mutation run proved the point: swapped for
 * `new Date(dateStr)` under UTC, every assertion here still passed.
 *
 * Every US venue is 5-8 hours behind this droplet (CLAUDE.md, three
 * clocks), so Pacific is the honest place to test from. */
process.env.TZ = 'America/Los_Angeles';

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
const MIN_CHECKS = 47;

/* Declared up here because two blocks below use it, and a `const`
   cannot be read before its own line. */
const iso = (d) => d.getFullYear() + '-'
  + String(d.getMonth() + 1).padStart(2, '0') + '-'
  + String(d.getDate()).padStart(2, '0');

/* The real module, in a real window -- it is an IIFE that assigns
   `window.gfLineupRow`, so `require` would not reach it. */
const dom = new JSDOM('<!doctype html><html><body></body></html>',
                      { runScripts: 'outside-only' });
dom.window.eval(fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-lineup-row.js'), 'utf8'));
const R = dom.window.gfLineupRow;

/* Explicit `+`: JS has no implicit string concatenation, and the
   adjacent-literal form Python allows is a SyntaxError here. */
const PY = 'import json\n'
  + 'from backend.services import venue_lineup as vl\n'
  + 'print(json.dumps({"choices": list(vl.OFFER_WINDOW_CHOICES_HOURS),\n'
  + '                  "default": vl.OFFER_WINDOW_DEFAULT_HOURS,\n'
  + '                  "min": vl.MIN_OFFER_WINDOW_HOURS,\n'
  + '                  "max": vl.MAX_OFFER_WINDOW_HOURS}))\n'
/* The SPELLING is a second definition of the same thing. The dialog
   names the window the venue picks; `gig_hold._window_label` names it
   again in the email the act actually reads. 2026-11-25 they disagreed
   on the first choice in the list -- the dialog said "1 day" where the
   email said "24 hours" -- and on the whole upper half, because the
   email had no speller at all and the template said "24 hours" as
   literal text whatever the venue chose. */
const PY_SAY = 'import json\n'
  + 'from backend.services.gig_hold import _window_label as w\n'
  + 'HOURS = [1, 2, 23, 24, 25, 36, 47, 48, 72, 84, 96, 167.5, 168, 169,\n'
  + '         240, 336, 504, 720]\n'
  + 'print(json.dumps({str(h): w(h) for h in HOURS}))\n';
const py = JSON.parse(execFileSync(path.join(ROOT, 'venv/bin/python'),
  ['-c', PY], { cwd: ROOT, encoding: 'utf8' }));

console.log('\n-- the two definitions agree --');
check('the JS list exists', Array.isArray(R.OFFER_WINDOW_CHOICES_HOURS)
      && R.OFFER_WINDOW_CHOICES_HOURS.length > 0);
check('the choices match exactly, in order',
      JSON.stringify(py.choices)
      === JSON.stringify(R.OFFER_WINDOW_CHOICES_HOURS),
      'py=' + py.choices.join(',') + '  js='
      + R.OFFER_WINDOW_CHOICES_HOURS.join(','));
check('the default matches', py.default === R.OFFER_WINDOW_DEFAULT_HOURS,
      'py=' + py.default + ' js=' + R.OFFER_WINDOW_DEFAULT_HOURS);
check('the floor matches', py.min === R.MIN_OFFER_WINDOW_HOURS,
      'py=' + py.min + ' js=' + R.MIN_OFFER_WINDOW_HOURS);
/* Every choice must be one the route will accept, or the dialog offers a
   setting that 400s. */
check('every choice is inside the route\'s bounds',
      R.OFFER_WINDOW_CHOICES_HOURS.every((h) => h >= py.min && h <= py.max),
      R.OFFER_WINDOW_CHOICES_HOURS.join(','));
check('the default is one of the choices',
      R.OFFER_WINDOW_CHOICES_HOURS.indexOf(
        R.OFFER_WINDOW_DEFAULT_HOURS) >= 0);
/* The owner's two numbers, both reachable from the dialog. */
check('a week is offered, and is the default',
      R.OFFER_WINDOW_DEFAULT_HOURS === 168);
check('a fortnight is offered',
      R.OFFER_WINDOW_CHOICES_HOURS.indexOf(336) >= 0);
check('and it is longer than the old fixed 24 hours',
      R.OFFER_WINDOW_DEFAULT_HOURS > 24);

console.log('\n-- one speller for the window --');
/* 2026-11-25: was `=== '1 day'`. The email the artist reads says
   "24 hours", the owner's own words say "24 hours", and this assertion
   was the one thing pinning the dialog to the other wording. */
check('24 hours reads as 24 hours', R.offerWindowText(24) === '24 hours');
check('168 reads as a week', R.offerWindowText(168) === '1 week');
check('336 reads as a fortnight', R.offerWindowText(336) === '2 weeks');
check('the floor reads in hours', /hour/.test(R.offerWindowText(2)));
/* Every choice must produce a distinct label, or the selector shows the
   same word twice and the venue cannot tell the options apart. */
const labels = R.OFFER_WINDOW_CHOICES_HOURS.map(R.offerWindowText);
check('every choice has its own label',
      new Set(labels).size === labels.length, labels.join(' | '));

console.log('\n-- whole local days, from a venue\'s clock --');
{
  /* The direct assertion, in a timezone where the two ways of parsing
     a date string disagree. Pacific is 8 hours behind UTC, so
     `new Date('YYYY-MM-DD')` -- which parses as UTC midnight -- lands
     on the PREVIOUS local day and every count comes out one short. */
  check('the suite really is west of UTC',
        new Date().getTimezoneOffset() > 0,
        String(new Date().getTimezoneOffset()));
  const plus = (n) => iso(new Date(Date.now() + n * 86400000));
  check('a night three days out counts as three',
        R.daysUntil(plus(3)) === 3, String(R.daysUntil(plus(3))));
  check('a night tomorrow counts as one',
        R.daysUntil(plus(1)) === 1, String(R.daysUntil(plus(1))));
  check('a night today counts as zero',
        R.daysUntil(plus(0)) === 0, String(R.daysUntil(plus(0))));
  check('a night ten days out counts as ten',
        R.daysUntil(plus(10)) === 10, String(R.daysUntil(plus(10))));
  check('an unreadable date counts as nothing at all',
        R.daysUntil('soon') === null && R.daysUntil('') === null);
}

console.log('\n-- the dialog and the email name the window the same way --');
{
  const say = JSON.parse(execFileSync(path.join(ROOT, 'venv/bin/python'),
    ['-c', PY_SAY], { cwd: ROOT, encoding: 'utf8' }));
  Object.keys(say).forEach((h) => {
    check(h + 'h reads the same on both sides: ' + say[h],
          R.remainingText(Number(h)) === say[h],
          'py=' + say[h] + '  js=' + R.remainingText(Number(h)));
  });
  /* Every choice the dialog offers, through the dialog's own speller. */
  R.OFFER_WINDOW_CHOICES_HOURS.forEach((h) => {
    check('the selector and the email agree on ' + h + 'h',
          R.offerWindowText(h) === say[String(h)],
          'selector=' + R.offerWindowText(h) + '  email=' + say[String(h)]);
  });
  /* Below an hour they diverge ON PURPOSE: a screen counts minutes
     because it is read now, an email cannot know when it is opened. */
  check('a screen counts the last minutes',
        R.remainingText(0.75) === '45 minutes', R.remainingText(0.75));
}

console.log('\n-- the dialog never offers what the server would shorten --');
{
  const far = R.offerWindowOptions('2099-06-01');
  check('a distant night offers every choice',
        JSON.stringify(far.choices)
        === JSON.stringify(R.OFFER_WINDOW_CHOICES_HOURS));
  check('and is not marked as capped', far.capped === false);

  const near = R.offerWindowOptions(iso(new Date(Date.now() + 3 * 86400000)));
  check('a night three days out offers nothing longer than three days',
        near.choices.every((h) => h <= 72) && near.choices.indexOf(72) >= 0,
        JSON.stringify(near));
  check('and says it was capped', near.capped === true);

  const today = R.offerWindowOptions(iso(new Date()));
  check('a night today falls back to the floor',
        JSON.stringify(today.choices) === JSON.stringify([py.min]),
        JSON.stringify(today));
}

if (ran < MIN_CHECKS) {
  console.log('\nONLY ' + ran + ' of ' + MIN_CHECKS + ' assertions ran');
  process.exitCode = 1;
} else if (failures) {
  console.log('\n' + failures + ' FAILED');
  process.exitCode = 1;
} else {
  console.log('\nALL PASS');
}
