/* A member marked off is a WARNING on every surface, and one sentence.
 *
 * 2026-12-06. `everyone_off` had stayed a hard block in three places long
 * after the 2026-10-05 pass made partial absence a warning, and the three
 * were the wrong three: declaring availability (which commits nothing and
 * is reversible) refused, while booking, slot-booking and accepting an
 * offer all waved it through. The venue's own Offer Slot button was worse
 * than refused -- `invite_to_slot` goes through `finalize`, so it wrote
 * the pick, logged it, hit the skip, rolled everything back and 409'd with
 * nothing on screen (gig 790, reported live).
 *
 * The owner: *"instead of everyone is marked out, we hard block it, we
 * should just have the entire thing be a soft block, where the band is
 * notified and loudly reminded ... then, regardless, the band is notified
 * and can make a decision. Or, they can simply decline the offer knowing
 * someone is marked out ... it would be uniform across the entire site"*.
 *
 * So one sentence now reaches three surfaces in two languages -- the
 * artist's booking dialog, the offer email and the in-app offer row -- and
 * this suite compares the two spellers value by value.
 * `member_availability.members_off_notice` is the Python one,
 * `gfMembersOffNotice` in `gig-modal.js` is the JS one.
 *
 * The BEHAVIOR of the dialog (confirm-through, which button is primary) is
 * pinned by `band_availability_dialog.js`, which slices the real
 * `_gmMarkAvailable`. This file is about the WORDS and about the offer
 * email carrying them.
 *
 *   node tests/js/a_member_off_is_a_warning.js
 *
 * NO CLOCK, NO LAYOUT: every assertion is a string.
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
const MIN_CHECKS = 34;

/* `gig-modal.js` is not an IIFE that self-registers everything this needs,
   and it references globals at load. Slicing the one function out is what
   `band_availability_dialog.js` does for the same file; here the function
   is self-contained, so it evaluates cleanly on its own. */
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gig-modal.js'), 'utf8');
const START = 'function _membersOffNotice(';
const END = '\nwindow.gfMembersOffNotice';
check('the JS speller is still where this suite slices it',
      SRC.indexOf(START) >= 0 && SRC.indexOf(END) > SRC.indexOf(START));
const fnSrc = SRC.slice(SRC.indexOf(START), SRC.indexOf(END));
const dom = new JSDOM('<!doctype html><html><body></body></html>',
                      { runScripts: 'outside-only' });
dom.window.eval(fnSrc + '\nwindow.gfMembersOffNotice = _membersOffNotice;');
const JS = dom.window.gfMembersOffNotice;

/* Every shape both spellers must agree on. One name, two, three, because
   the joiner is where an off-by-one lives ("Ann, Bo and Cy" vs "Ann, Bo,
   and Cy"), and both severities crossed with both verbs. */
const NAMES = [['Scott'], ['Scott', 'Jim'], ['Scott', 'Jim', 'Dana']];
const CASES = [];
NAMES.forEach((names) => {
  [false, true].forEach((allOff) => {
    [false, true].forEach((forOffer) => {
      CASES.push({ names: names, allOff: allOff, forOffer: forOffer });
    });
  });
});

const PY = 'import json\n'
  + 'from backend.services.member_availability import members_off_notice as n\n'
  /* Through `json.loads`, not inlined: JSON's `false`/`true`/`null` are
     not Python literals, and inlining them is a `NameError` before the
     first assertion runs. */
  + 'CASES = json.loads(' + JSON.stringify(JSON.stringify(CASES)) + ')\n'
  + 'out = []\n'
  + 'for c in CASES:\n'
  + '    h, b = n(c["names"], c["allOff"], for_offer=c["forOffer"])\n'
  + '    out.append({"head": h, "body": b})\n'
  /* The empty case, which must be a pair of empty strings rather than a
     sentence about nobody -- every caller drops the block on it. */
  + 'e0 = n([], False)\n'
  + 'e1 = n(None, True)\n'
  + 'e2 = n(["", "  "], True)\n'
  + 'print(json.dumps({"cases": out, "empty": [e0, e1, e2]}))\n';
const py = JSON.parse(execFileSync(path.join(ROOT, 'venv/bin/python'),
  ['-c', PY], { cwd: ROOT, encoding: 'utf8' }));

console.log('\n-- one sentence, both languages --');
CASES.forEach((c, i) => {
  const j = JS(c.names.map((n) => ({ name: n })), c.allOff, c.forOffer);
  const p = py.cases[i];
  const label = c.names.length + ' name(s), allOff=' + c.allOff
    + ', forOffer=' + c.forOffer;
  check(label + ': headline agrees', j.head === p.head,
        'js=' + JSON.stringify(j.head) + ' py=' + JSON.stringify(p.head));
  check(label + ': body agrees', j.body === p.body,
        'js=' + JSON.stringify(j.body) + '\n        py='
        + JSON.stringify(p.body));
});

console.log('\n-- nobody off says nothing at all --');
check('the JS empty case is two empty strings',
      JS([], false).head === '' && JS([], false).body === '');
check('and so is the Python one',
      py.empty[0][0] === '' && py.empty[0][1] === '');
check('a null list is empty too, both sides',
      JS(null, true).head === '' && py.empty[1][0] === '');
check('and names that are only whitespace do not make a sentence',
      JS([{ name: '' }, { name: '  ' }], true).head === ''
      && py.empty[2][0] === '');

console.log('\n-- it warns, and never refuses --');
/* The whole point of the change. A sentence that tells the act it CANNOT
   play is the hard block coming back as copy. */
const loud = JS([{ name: 'Scott' }], true, true);
const soft = JS([{ name: 'Scott' }], false, true);
check('the loud arm says the act may still go ahead',
      /you can still accept/i.test(loud.body), loud.body);
check('and recommends the calendar instead',
      /availability calendar/i.test(loud.body), loud.body);
check('the soft arm leaves the judgement with the band',
      /yours to judge/i.test(soft.body), soft.body);
check('neither says the act cannot play',
      !/cannot (play|accept|book)/i.test(loud.body)
      && !/cannot (play|accept|book)/i.test(soft.body));
check('the two severities are different sentences',
      loud.head !== soft.head && loud.body !== soft.body);
check('the verb follows the gesture: offers say accept',
      /accept/i.test(loud.body) && !/do not book/i.test(loud.body),
      loud.body);
check('and the booking dialog says book',
      /do not book/i.test(JS([{ name: 'Scott' }], true, false).body));

console.log('\n-- the reader\'s own row reads "you" --');
/* The substitution is in the JS only, on purpose: the offer email goes to
   every member of the band, where "you" would be wrong about all but one
   of them. So the shared speller stays name-based and this is the one
   caller that knows who is reading. */
const selfOnly = JS([{ name: 'Alice Artist', is_self: true }], true, false);
check('a self row is "you", not the name back',
      /\(you\)/.test(selfOnly.body) && !/Alice/.test(selfOnly.body),
      selfOnly.body);
const mixed = JS([{ name: 'Alice', is_self: true }, { name: 'Bo' }],
                 false, false);
check('and it still names the others beside it',
      /you and Bo/.test(mixed.body), mixed.body);
check('the Python speller does NOT do this substitution',
      !/\(you\)/.test(py.cases[0].body), py.cases[0].body);

console.log('\n-- the offer email carries it, behind a POSITIVE flag --');
/* This renderer has no `{{^var}}` pass: an inverted section mails as
   literal text (CLAUDE.md). So the block is wrapped in `{{#members_off_any}}`
   and the sender supplies the flag. */
const TPL = fs.readFileSync(
  path.join(ROOT, 'backend/email_templates.py'), 'utf8');
['hold_offer_artist', 'hold_offer_reminder_artist'].forEach((key) => {
  const i = TPL.indexOf('"' + key + '": {');
  check(key + ' is still in the file', i >= 0);
  const seg = TPL.slice(i, i + 6000);
  check(key + ' opens the section', seg.indexOf('{{#members_off_any}}') >= 0);
  check(key + ' closes it', seg.indexOf('{{/members_off_any}}') >= 0);
  check(key + ' prints both halves',
        seg.indexOf('{{members_off_head}}') >= 0
        && seg.indexOf('{{members_off_body}}') >= 0);
  check(key + ' uses no inverted section for it',
        seg.indexOf('{{^members_off') < 0);
});
/* A var the admin dropdown does not list is a var admin is told to use
   that mails as literal `{{text}}` (CLAUDE.md).

   REPOINTED 2026-12-18. This used to read a line `hold_offer_artist: [...]`
   out of `admin-templates.js`'s hand-written `TEMPLATE_VARS` map and require
   the three vars to be listed there. That map was DELETED on 2026-12-16,
   because 25 of its 61 entries named at least one variable the body lacked —
   the hint is now DERIVED from the body being edited, by
   `_varsFromTemplate(tpl)`, which was already the authority. So the old
   assertion was pinning a mechanism that no longer exists, which is the
   `test_review_gate.py` mistake (it pinned the literal `date('now')` and
   broke when the bug was fixed).

   The property that replaced it needs no per-key list: every `{{var}}` in
   the body IS hinted. So the body assertions above are now the whole of it,
   and what is left to check here is that the derivation is still what runs —
   a static map coming back would silently reintroduce the drift.
   `tests/test_the_admin_hint_is_the_body.py` pins the derivation itself,
   including the POSITION that made the old map the only readable source. */
const HINTS = fs.readFileSync(
  path.join(ROOT, 'app/static/js/admin-templates.js'), 'utf8');
check('the admin hint is still derived from the body, not a hand-written map',
      /_varsFromTemplate\s*\(/.test(HINTS) && !/const\s+TEMPLATE_VARS\s*=/.test(HINTS),
      'a static TEMPLATE_VARS map is back, so these three vars are hinted only '
      + 'if somebody remembered to add them');

console.log('\n-- and nothing refuses on it any more --');
/* The three hard blocks, swept. Comments and docstrings are stripped
   because all three files explain at length why the gate is gone -- a
   sweep that could not tell prose from code would have to choose between
   failing on those and being deleted. */
const PY_SWEEP = 'import ast, json\n'
  + 'def code(p):\n'
  + '    src = open(p).read()\n'
  + '    drop = set()\n'
  + '    for n in ast.walk(ast.parse(src)):\n'
  + '        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef,\n'
  + '                          ast.AsyncFunctionDef)):\n'
  + '            if ast.get_docstring(n, clean=False) is not None and n.body:\n'
  + '                e = n.body[0]\n'
  + '                drop.update(range(e.lineno, (e.end_lineno or e.lineno) + 1))\n'
  + '    return "\\n".join(l.split("#")[0] for i, l in\n'
  + '                      enumerate(src.splitlines(), 1) if i not in drop)\n'
  + 'wl = code("backend/routes/waitlist.py")\n'
  + 'vl = code("backend/services/venue_lineup.py")\n'
  + 'ma = code("backend/services/member_availability.py")\n'
  + 'gr = code("backend/services/gig_reminders.py")\n'
  + 'print(json.dumps({\n'
  + '  "waitlist_refuses": "_all_members_off" in wl,\n'
  + '  "finalize_skips": "everyone_off" in vl,\n'
  + '  "recheck_withdraws": "_withdraw_stale" in ma,\n'
  + '  "ask_still_suppresses": "everyone_off" in gr,\n'
  + '  "speller_exists": "def members_off_notice" in ma,\n'
  + '}))\n';
const sw = JSON.parse(execFileSync(path.join(ROOT, 'venv/bin/python'),
  ['-c', PY_SWEEP], { cwd: ROOT, encoding: 'utf8' }));
check('declaring availability does not refuse', !sw.waitlist_refuses);
check('finalize does not skip the send', !sw.finalize_skips);
check('the recheck does not withdraw the band\'s own answer',
      !sw.recheck_withdraws);
/* THE PRESENCE HALF, twice. Those absences are vacuous if the stripper ate
   the files, and the one gate the owner KEPT has to still be there: the
   venue's bulk ask, which is a mass send the venue is told about by name
   rather than a gesture of the band's -- *"Leave it excluded"*. */
check('the shared speller exists at all', sw.speller_exists);
check('and the venue\'s bulk ask still suppresses, as the owner chose',
      sw.ask_still_suppresses);

if (ran < MIN_CHECKS) {
  console.log('\nONLY ' + ran + ' of ' + MIN_CHECKS + ' assertions ran');
  process.exitCode = 1;
} else if (failures) {
  console.log('\n' + failures + ' FAILED');
  process.exitCode = 1;
} else {
  console.log('\nALL PASS');
}
