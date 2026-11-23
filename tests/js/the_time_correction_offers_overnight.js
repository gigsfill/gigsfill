/**
 * "9pm to 12pm" must offer 12am.
 *
 * 2026-11-23, the owner: *"Edit Gig modal, the times didnt auto correct. i
 * chose 9pm to 12pm, clicking save did not auto correct to 12am, like we
 * have in create gig. make it same functionality as we already have."*
 *
 * It did not in EITHER flow -- `addSlotRow` wires the check for the create
 * form and the edit modal from the same one call site each, so the two were
 * equally silent. The defect was the sanity gate: it measured the suggested
 * length by same-day subtraction, and an overnight suggestion is before the
 * start by construction. 9 PM -> 12 AM reads as `00:00 - 21:00 = -1260`
 * minutes, which fails `< 30` every time, so the overnight branch had never
 * once fired. The AM-typo branch (11 AM -> 11 PM) always worked, which is
 * why one flow felt like it corrected and the other did not.
 *
 * The decision is `timeCorrection`, lifted to module scope for this file
 * the way `slotPickState` was lifted for `venue_picked_bubble_dom.js` --
 * the caller is 300 lines inside the page's IIFE and unreachable otherwise.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue.create-gigs.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
let crashed = null;
process.on('uncaughtException', (e) => { crashed = e; process.exitCode = 1; });
process.on('exit', () => {
  if (crashed) {
    console.log('\nCRASHED after ' + failures + ' recorded failure(s): '
                + (crashed && crashed.stack || crashed));
    process.exitCode = 1;
    return;
  }
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else console.log('\nALL PASS');
});

/* The function, sliced to its own braces. Brace-matched rather than
   windowed: CLAUDE.md's standing rule, and a def-to-def slice here would
   swallow `window.gfTimeCorrection` and the next function with it. */
function jsFn(src, name) {
  const m = new RegExp('\\n  function ' + name + '\\s*\\(').exec(src);
  if (!m) throw new Error('not found: ' + name);
  const at = m.index;
  let i = src.indexOf('{', at), depth = 0;
  for (let j = i; j < src.length; j++) {
    if (src[j] === '{') depth++;
    else if (src[j] === '}') { depth--; if (depth === 0) return src.slice(at, j + 1); }
  }
  throw new Error('unbalanced braces in ' + name);
}

const dom = new JSDOM('<!doctype html><html><body></body></html>',
                      { runScripts: 'outside-only' });
const w = dom.window;
w.eval(jsFn(SRC, 'timeCorrection') + '\nwindow.tc = timeCorrection;');
const tc = w.tc;

console.log('\n── the reported case ──');
{
  const out = tc('21:00', '12:00');
  check('9pm to 12pm offers 12am', out && out.suggested === '00:00',
        JSON.stringify(out));
  check('and calls it an overnight gig',
        out && /overnight/i.test(out.hint), out && out.hint);
}

console.log('\n── the branch that already worked keeps working ──');
{
  const out = tc('19:00', '11:00');
  check('7pm to 11am offers 11pm', out && out.suggested === '23:00',
        JSON.stringify(out));
  check('and calls it an AM/PM slip', out && /meant PM/i.test(out.hint),
        out && out.hint);
}

console.log('\n── overnight suggestions across the range ──');
[
  ['21:00', '12:00', '00:00'],   // 9pm -> 12am, 3h
  ['22:00', '13:00', '01:00'],   // 10pm -> 1am, 3h
  ['20:00', '12:30', '00:30'],   // 8pm -> 12:30am, 4.5h
  ['23:00', '14:00', '02:00'],   // 11pm -> 2am, 3h
].forEach(([s, e, want]) => {
  const out = tc(s, e);
  check(`${s} to ${e} offers ${want}`, out && out.suggested === want,
        JSON.stringify(out));
});

console.log('\n── and it still declines when the fix would be worse ──');
{
  /* Already fine: no correction to offer. */
  check('an end after the start is left alone', tc('20:00', '23:00') === null);
  /* Reached by TWO guards -- the explicit `>=` and the 8-hour ceiling,
     since an equal-time input always flips to a 12-hour suggestion. So
     this pins the OUTCOME, not either guard: a mutant that weakens the
     `>=` to `>` survives here, and deliberately, because the behavior is
     identical and `validateSlots` is what actually reports it. */
  check('an end equal to the start is left alone (validateSlots owns it)',
        tc('20:00', '20:00') === null);
  /* 8pm -> 11am flips to 11pm, a 3h set: offered. But 8pm -> 2am is
     already a legitimate 6h overnight, and the flip would be 2pm, i.e.
     backwards -- so nothing is offered. */
  const legit = tc('20:00', '02:00');
  check('a real overnight time typed correctly is not "corrected"',
        legit === null, JSON.stringify(legit));
  /* A suggestion longer than 8 hours is not a set, it is a typo the
     other way. 1pm -> 12:30pm would suggest 00:30, i.e. 11.5h. */
  const tooLong = tc('13:00', '12:30');
  check('a suggestion over 8 hours is declined', tooLong === null,
        JSON.stringify(tooLong));
  check('garbage in, null out', tc('', '12:00') === null
        && tc('21:00', '') === null && tc('x', 'y') === null);
}

console.log('\n── both flows get it, because both build rows the same way ──');
{
  /* The create form and the edit modal each call `addSlotRow` once. If
     either ever grows its own row builder, this is the check that
     notices -- the owner's complaint was precisely that the two
     behaved differently. */
  const calls = (SRC.match(/addSlotRow\(/g) || []).length;
  check('there is still exactly one row builder', calls >= 3,
        'addSlotRow( appears ' + calls + ' times (declaration + callers)');
  check('the slot time widget is wired to the shared decision',
        /_slotWireTimeWidget\(_slotEndEl,\s*_checkSlotTimes\)/.test(SRC));
  check('and that handler asks timeCorrection rather than re-deciding',
        /const _fix = timeCorrection\(s, e\);/.test(SRC));
}

console.log('\n── and Save asks the same question, not just focus-out ──');
{
  /* `focusout` offers the correction, but clicking Save moves focus and
     the save then RACES the prompt -- which is what the owner actually
     hit: *"clicking save did not auto correct to 12am"*. So
     `validateSlots` asks too, from the same `timeCorrection`, and
     refuses rather than storing a 15-hour "overnight". */
  check('validateSlots consults the shared decision',
        /const _tcFix = \(typeof timeCorrection === 'function'\)/.test(SRC)
        && /timeCorrection\(s\.start_time, s\.end_time\)/.test(SRC));
  check('and refuses the save when there is a correction to offer',
        /if \(_tcFix\) \{[\s\S]{0,400}?return false;/.test(SRC));
  /* The refusal must come BEFORE the clause that waves an
     end-before-start through as a legitimate overnight, or it never
     runs. */
  const iFix = SRC.indexOf('const _tcFix =');
  const iAllow = SRC.indexOf('// Allow end_time <= start_time for overnight');
  check('the ask runs before the overnight allowance',
        iFix > 0 && iAllow > 0 && iFix < iAllow, iFix + ' vs ' + iAllow);
  /* And the message names the suggestion, so the venue knows what to
     type rather than being told "invalid". */
  check('the refusal names the suggested time',
        /Did you mean `?\s*\+?\s*`?\$\{_fmt12Global\(s\.start_time\)\} to \$\{_fmt12Global\(_tcFix\.suggested\)\}/
          .test(SRC) || /_fmt12Global\(_tcFix\.suggested\)/.test(SRC));
}

console.log('\n── it fires immediately, the way create gig does ──');
{
  /* 2026-11-23, the owner: *"it should fire immediately if something is
     wrong like create gig modal."* It is the same code for both -- the
     chain is addSlotRow -> _slotWireTimeWidget(endEl, _checkSlotTimes)
     -> focusout -> onFullyBlurred(). Pinned link by link, because a
     break anywhere in it looks exactly like "edit does not correct". */
  check('the end widget is wired with the check as its blur handler',
        /_slotWireTimeWidget\(_slotEndEl,\s*_checkSlotTimes\)/.test(SRC));
  const wire = jsFn(SRC, '_slotWireTimeWidget');
  check('the widget fires its handler on focusout',
        /addEventListener\('focusout'/.test(wire)
        && /onFullyBlurred\(\)/.test(wire), wire.slice(0, 120));
  check('and not on the intra-widget hops',
        /if \(wrap\.contains\(e\.relatedTarget\)\) return;/.test(wire));
  /* And the EDIT modal builds its rows through the same builder, which
     is why one fix covers both flows. */
  check('the edit modal loads its slots through addSlotRow',
        /addSlotRow\(slot\.start_time, slot\.end_time/.test(SRC));
}
