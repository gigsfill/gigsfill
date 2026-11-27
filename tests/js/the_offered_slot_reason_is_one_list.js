/* Why an offered slot cannot be taken is defined ONCE on each side, and
 * the two sides agree.
 *
 * 2026-11-27. Four surfaces tell an act that the slot its venue picked
 * cannot be taken -- the acceptance handler's refusal, the email link's
 * landing page, the Pending Offers banner and the gig modal's panel --
 * and every one of them said the same wrong thing: *"the slot you were
 * offered has already been filled"*. There are three reasons, not one:
 *
 *   filled   somebody else is playing it
 *   retyped  still open, but the act no longer matches it
 *   gone     there is no such slot row any more
 *
 * `gone` is the one that mattered, and the one nothing had. `update_gig`
 * DELETEs every open slot and re-INSERTs it on every save, so a live
 * offer whose pick was not re-aimed points at a row that does not exist
 * -- and the act was told its set had been taken, of a slot nobody had
 * booked, on a night the venue had merely re-timed. It reads as "you
 * lost the gig" when the truth is "nothing happened, we broke a
 * pointer", and it sends the act away from a date still theirs.
 *
 * So the sentences live in `gig_hold._PICKED_SLOT_MESSAGES` and in
 * `gf-lineup-row.js`, once each, and this compares them value by value.
 * Same guard as `the_offer_window_is_one_list.js` and
 * `taxonomy_one_list.js`, for the same reason: the Python half answers
 * the server's refusals and the JS half draws the two artist panels, so
 * a reason only one side knows about is a surface that says the wrong
 * thing with total confidence.
 *
 *   node tests/js/the_offered_slot_reason_is_one_list.js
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
const MIN_CHECKS = 22;

/* The real module, in a real window -- an IIFE assigning its globals, so
   `require` would not reach it. */
const dom = new JSDOM('<!doctype html><html><body></body></html>',
                      { runScripts: 'outside-only' });
dom.window.eval(fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-lineup-row.js'), 'utf8'));
const S = dom.window.gfOfferedSlot;
const T = dom.window.gfLineupRow.TEXT;

const PY = 'import json\n'
  + 'from backend.services import gig_hold as gh\n'
  + 'print(json.dumps({"msgs": dict(gh._PICKED_SLOT_MESSAGES),\n'
  + '                  "heads": dict(gh._PICKED_SLOT_HEADINGS)}))\n';
const py = JSON.parse(execFileSync(path.join(ROOT, 'venv/bin/python'),
  ['-c', PY], { cwd: ROOT, encoding: 'utf8' }));

console.log('\n-- the module is reachable at all --');
check('gfOfferedSlot is exported', !!S && typeof S.message === 'function');
check('and the short form too', !!S && typeof S.short === 'function');

console.log('\n-- three reasons, both sides --');
const REASONS = ['filled', 'retyped', 'gone'];
check('Python has exactly the three reasons',
      JSON.stringify(Object.keys(py.msgs).sort())
      === JSON.stringify(REASONS.slice().sort()),
      Object.keys(py.msgs).join(','));
check('the JS table has exactly the same keys',
      JSON.stringify(Object.keys(S.reasons).sort())
      === JSON.stringify(Object.keys(py.msgs).sort()),
      'js=' + Object.keys(S.reasons).join(',')
      + ' py=' + Object.keys(py.msgs).join(','));
for (const r of REASONS) {
  check('"' + r + '" reads identically on both sides',
        S.message(r) === py.msgs[r],
        'js=' + JSON.stringify(S.message(r))
        + ' py=' + JSON.stringify(py.msgs[r]));
}

console.log('\n-- each reason says its own thing --');
/* The whole defect was three reasons sharing one sentence, so a table
   whose values are equal is the same bug wearing a dictionary. */
const seen = new Set();
for (const r of REASONS) seen.add(S.message(r));
check('no two reasons share a sentence', seen.size === REASONS.length,
      [...seen].join(' | '));
const shorts = new Set(REASONS.map((r) => S.short(r)));
check('nor a short form', shorts.size === REASONS.length,
      [...shorts].join(' | '));

console.log('\n-- and none of them lies --');
/* Only the REASON clause, which is the first sentence: every one of them
   closes with "Nothing has been booked", and a check over the whole
   string would read that reassurance as a claim about the slot. */
const why = (r) => S.message(r).split('.')[0];
/* `gone` is the night being rewritten. It must not claim anybody took
   the slot, which is the sentence it used to be given. */
check('"gone" does not say the slot was taken or filled',
      !/\b(taken|filled|booked)\b/i.test(why('gone')), why('gone'));
check('"gone" does not say it was taken, in the short form either',
      !/\b(taken|filled|booked)\b/i.test(S.short('gone')),
      S.short('gone'));
check('"filled" does say somebody has it',
      /\b(taken|filled|booked)\b/i.test(why('filled')), why('filled'));
check('"retyped" talks about matching, not about being taken',
      /match/i.test(why('retyped'))
      && !/\b(taken|filled|booked)\b/i.test(why('retyped')),
      why('retyped'));
/* Every reason has to say the act is not out of pocket: each of these is
   reached while the act is looking at a Book button that just failed. */
for (const r of REASONS) {
  check('"' + r + '" says nothing has been booked',
        /nothing has been booked/i.test(S.message(r)), S.message(r));
}

console.log('\n-- an unknown reason is silent, not wrong --');
/* The server may grow a fourth reason before the page is re-deployed, and
   a stale page must then say nothing rather than pick one of the three.
   The callers treat '' as "no note", so this is the fail-quiet path. */
check('an unknown reason gives no sentence', S.message('wat') === '');
check('nor a short form', S.short('wat') === '');
check('and neither does undefined', S.message(undefined) === ''
      && S.short(undefined) === '');

console.log('\n-- the venue half is a different sentence --');
/* The same three reasons are shown to the VENUE, which can act on them,
   so the wording is not shared -- but it must exist for all three and
   must not be the artist's. */
check('the venue note exists', typeof T.offerDeadNote === 'function');
for (const r of REASONS) {
  check('the venue is told about "' + r + '"',
        !!T.offerDeadNote(r) && T.offerDeadNote(r) !== S.message(r),
        T.offerDeadNote(r));
}
check('the venue note says they cannot accept',
      REASONS.every((r) => /cannot accept/i.test(T.offerDeadNote(r))));

console.log('\n-- the headings line up too --');
check('Python has a heading per reason',
      JSON.stringify(Object.keys(py.heads).sort())
      === JSON.stringify(REASONS.slice().sort()),
      Object.keys(py.heads).join(','));
check('and no two reasons share a heading',
      new Set(Object.values(py.heads)).size === REASONS.length,
      Object.values(py.heads).join(' | '));

console.log('');
if (ran < MIN_CHECKS) {
  console.log('FAIL only ' + ran + ' checks ran, expected at least '
              + MIN_CHECKS + ' -- did a block throw?');
  failures++;
}
console.log(failures ? failures + ' FAILED of ' + ran
            : 'all ' + ran + ' checks passed');
process.exit(failures ? 1 : 0);
