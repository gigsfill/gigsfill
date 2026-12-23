/* What a venue takes out of artist pay for its PRO licenses is ONE figure
 * and ONE sentence, and the browser does not recompute either.
 *
 * `services/pro_license.py` decides the amount -- the per-show figure, the
 * split across a night's acts, the 25% cap -- and words it. `gfProFeeNote`
 * in `gig-modal.js` is the browser's twin, and it reads the per-slot figures
 * off the payload rather than working them out again, because a second
 * implementation of the cap is a second thing to keep in step. This suite
 * holds the two constants together and then the shapes of the sentence, the
 * same guard `the_ask_cooldown_is_one_number.js` and
 * `the_offer_window_is_one_list.js` hold over their own speller pairs.
 *
 *   node tests/js/the_license_share_is_one_sentence.js
 *
 * NO LAYOUT, NO CLOCK. Every assertion is a string, a number or a null, so
 * this needs neither a timezone nor a rendering engine. There is no browser
 * in this suite and nothing here measures how any of it looks.
 *
 * THE SHAPE THAT MATTERS MOST is the third one: a `pro_fee` present with NO
 * per-slot figure -- a night nobody has priced, or a door deal, whose pay is
 * not known until the receipts are in. The deduction is still real on those
 * nights, so a version that rendered nothing would be silent on exactly the
 * bookings whose pay is least predictable. A mutation returning null there
 * passes every "does it say the amount" check.
 */
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');

const ROOT = path.resolve(__dirname, '..', '..');

let failures = 0;
let ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
const MIN_CHECKS = 35;

/* The speller is lifted out of `gig-modal.js` by brace-matched slice rather
   than by loading the whole file: that module reaches for a live DOM at
   import. Slicing to the next top-level `window.` assignment, never to a
   fixed line count (CLAUDE.md on slicing). */
function loadSpeller() {
  const src = fs.readFileSync(path.join(ROOT, 'app/static/js/gig-modal.js'), 'utf8');
  const i = src.indexOf('window.gfProFeeNote = function');
  if (i < 0) throw new Error('gfProFeeNote is gone from gig-modal.js');
  const j = src.indexOf('\nwindow.gfAvailabilityTitle', i);
  if (j < 0) throw new Error('could not find the end of the speller');
  const sandbox = { window: {} };
  const fn = new Function('window', src.slice(i, j));
  fn(sandbox.window);
  return sandbox.window.gfProFeeNote;
}

const note = loadSpeller();

const PY = `
import json
from backend.services import pro_license as pl
print(json.dumps({
  "cap": pl.MAX_SHARE_OF_PAY,
  "label": pl.LABEL,
  "pros": list(pl.PRO_NAMES),
}))
`;
const py = JSON.parse(execFileSync(path.join(ROOT, 'venv/bin/python'),
  ['-c', PY], { cwd: ROOT, encoding: 'utf8' }));

console.log('\n-- one cap, on both sides --');
/* The browser is HANDED the cap on the payload (`cap_pct`) rather than
   holding its own copy; the fallback in the speller is the only place it is
   written out, and if that drifts from the server a stale payload prints the
   wrong percentage in a sentence nobody can check. */
const noCap = note({ label: py.label, per_act_cents: 700, acts: 1,
                     venue_name: 'V' }, [{ pro_deduction_cents: 700 }], false);
check('the speller falls back to the server\'s own cap percentage',
      noCap.hover.indexOf(String(Math.round(py.cap * 100)) + '%') > -1,
      'py cap=' + py.cap + ' hover=' + noCap.hover);

console.log('\n-- one label --');
const basic = note({ label: py.label, per_act_cents: 700, acts: 1,
                     cap_pct: 25, venue_name: 'Aztec' },
                   [{ pro_deduction_cents: 700 }], false);
check('the label is the server\'s', basic.label === py.label,
      'js=' + basic.label + ' py=' + py.label);

console.log('\n-- nothing to say renders NOTHING --');
check('no pro_fee -> null', note(null, [], false) === null);
check('undefined pro_fee -> null', note(undefined, [], false) === null);
/* A "$0.00 licensing" line invents a charge, which is why the caller must
   treat null as render-nothing rather than render-a-zero. */
check('and the caller branches on it rather than on a zero',
      /if \(data\.pro_fee\)/.test(
        fs.readFileSync(path.join(ROOT, 'app/static/js/gig-modal.js'), 'utf8')));

console.log('\n-- the figure comes from the SLOTS, never recomputed --');
const capped = note({ label: py.label, per_act_cents: 1400, acts: 1,
                      cap_pct: 25, venue_name: 'Aztec' },
                    [{ pro_deduction_cents: 500 }], false);
check('a capped slot shows the capped figure, not the venue\'s',
      capped.line.indexOf('$5.00') > -1 && capped.line.indexOf('$14.00') === -1,
      capped.line);
const spread = note({ label: py.label, per_act_cents: 1400, acts: 1,
                      cap_pct: 25, venue_name: 'Aztec' },
                    [{ pro_deduction_cents: 500 },
                     { pro_deduction_cents: 1400 }], false);
check('slots that cap differently show as a RANGE',
      spread.line.indexOf('$5.00') > -1 && spread.line.indexOf('$14.00') > -1,
      spread.line);
check('a single figure is not dressed up as a range',
      capped.line.indexOf('–') === -1, capped.line);
/* An opener at $60 and a headliner at $400 cap differently, so one figure
   quoted for both is the headliner's-fee-on-the-opener's-contract fault in
   miniature. */
check('a zero or missing per-slot figure is not counted into the range',
      note({ label: py.label, per_act_cents: 700, acts: 1, cap_pct: 25,
             venue_name: 'Aztec' },
           [{ pro_deduction_cents: 700 }, {}, { pro_deduction_cents: 0 }],
           false).line.indexOf('$0.00') === -1);

console.log('\n-- a split night says it is split --');
const three = note({ label: py.label, per_act_cents: 300, acts: 3,
                     cap_pct: 25, venue_name: 'Aztec' },
                   [{ pro_deduction_cents: 300 }], false);
check('it names how many acts', three.hover.indexOf('3 acts') > -1, three.hover);
check('and the WHOLE night\'s figure, or a third reads as a mistake',
      three.hover.indexOf('$9.00') > -1, three.hover);
check('a one-act night carries no split clause',
      basic.hover.indexOf('acts on it') === -1, basic.hover);

console.log('\n-- the venue reads it as recovering, not as losing --');
const vv = note({ label: py.label, per_act_cents: 700, acts: 1, cap_pct: 25,
                  venue_name: 'Aztec' }, [{ pro_deduction_cents: 700 }], true);
check('the two viewers get different sentences', vv.line !== basic.line);
check('the venue\'s says recover', /recover/i.test(vv.line), vv.line);
check('the artist\'s names the venue', basic.line.indexOf('Aztec') > -1,
      basic.line);
check('the venue\'s does NOT address itself as the venue',
      vv.line.indexOf('Aztec') === -1, vv.line);
check('the venue is pointed at where the setting lives',
      vv.hover.indexOf('Licensing') > -1, vv.hover);

console.log('\n-- a night with no figure yet still discloses --');
/* THE one a careless version drops. A door deal and an unpriced night both
   arrive with a `pro_fee` and no per-slot amount; rendering nothing there is
   a silent omission on exactly the bookings whose pay is least predictable. */
const _tbdRaw = note({ label: py.label, per_act_cents: 300, acts: 1,
                       cap_pct: 25, venue_name: 'Aztec' }, [{}], false);
check('it is not null', _tbdRaw !== null && _tbdRaw !== undefined,
      'a null here is silence on exactly the bookings whose pay is least '
      + 'predictable');
/* Fall back to empty strings rather than dereferencing a null: a suite that
   CRASHES on a mutation still exits nonzero, but it stops reporting the
   other checks, and the next reader cannot tell a broken harness from a
   broken feature. */
const tbd = _tbdRaw || { line: '', hover: '' };
check('it says UP TO rather than a settled figure',
      /up to/i.test(tbd.line), tbd.line);
check('and names the share', tbd.line.indexOf('$3.00') > -1, tbd.line);
check('and says when the real figure arrives',
      /set once/i.test(tbd.hover), tbd.hover);
check('while a priced night does NOT hedge',
      !/up to/i.test(basic.line) && !/set once/i.test(basic.hover),
      basic.line);
const tbdVenue = note({ label: py.label, per_act_cents: 300, acts: 1,
                        cap_pct: 25, venue_name: 'Aztec' }, [{}], true)
  || { line: '', hover: '' };
check('the venue\'s unpriced copy hedges too',
      /up to|once this night is priced/i.test(tbdVenue.line), tbdVenue.line);

console.log('\n-- nothing promises a contract --');
/* 2026-12-23, the owner, reading the artist-side hover on a Venue Demo
   booking: *"it says 'Is is stated in your contract...', if venue doesn't
   use contracts this doesn't work. just take this out."* A venue may book
   without a document -- the auto-contract builder is opt-in -- so the
   sentence was false for exactly the nights that have no contract, and a
   screen that asserts a document the reader does not have reads as a
   broken screen. Where there IS one, `pro_license.contract_clause` still
   puts the figure in it; what may not come back is the PROMISE. Both
   arms, because the venue's copy carried its own version of the same
   claim ("the figure is stated in the contract"), and the Payments tab,
   which carried a third ("Your contract for this gig states it too"). */
const contractish = /contract|agreement/i;
check('the artist-side hover promises no contract',
      !contractish.test(basic.hover), basic.hover);
check('nor the artist-side line', !contractish.test(basic.line), basic.line);
const venueArm = note({ label: py.label, per_act_cents: 300, acts: 1,
                        cap_pct: 25, venue_name: 'Aztec' },
                      [{ pro_deduction_cents: 300, pay: 100 }], true)
  || { line: '', hover: '' };
check('the venue-side hover promises no contract',
      !contractish.test(venueArm.hover), venueArm.hover);
/* It still has to SAY something about disclosure, or the fix is a
   deletion rather than a correction -- the act being told before it
   books is the part that is true whatever the venue does about
   paperwork. */
check('but the venue is still told the act hears first',
      /told before it books/i.test(venueArm.hover), venueArm.hover);
/* The third surface. Read out of the Payments tab's own source, because
   that tooltip is built inline rather than by the shared speller -- a
   check on `gfProFeeNote` alone cannot see it. */
const paySrc = fs.readFileSync(
  path.join(ROOT, 'app/static/js/artist-stripe-payment.js'), 'utf8');
const tipI = paySrc.indexOf("var _proTip =");
check('the Payments tab tooltip was found', tipI > -1);
const tipEnd = paySrc.indexOf("';", paySrc.indexOf("cost.", tipI));
/* STRIP COMMENTS FIRST. The comment recording why the claim was removed
   says the word "contract" itself, so an unstripped slice reads the
   explanation as the live sentence -- this repo's standing trap, and it
   caught this very assertion on its first run. */
const tipSrc = (tipI > -1 ? paySrc.slice(tipI, tipEnd > -1 ? tipEnd : tipI + 800) : '')
  .replace(/\/\*[\s\S]*?\*\//g, ' ')
  .replace(/^\s*\/\/.*$/gm, ' ');
check('and it promises no contract either',
      !contractish.test(tipSrc), tipSrc.slice(0, 160));
check('while still naming where the act CAN see it',
      /deduction|after that/i.test(tipSrc), tipSrc.slice(0, 160));

console.log('\n-- the obligation is not transferred --');
/* `legal.html` and the signup warranty both say maintaining the licenses is
   solely the venue's responsibility. Recovering part of the cost does not
   change that, and the act is the party that needs telling. */
check('the artist is told the license is still the venue\'s',
      /responsibility/i.test(basic.hover), basic.hover);

console.log('\n-- every surface is reachable --');
const cal = fs.readFileSync(path.join(ROOT, 'app/venue-create-gigs.html'), 'utf8');
check('the panel ships with a cache-buster',
      /venue-pro-licensing\.js\?v=\d+/.test(cal),
      'a typeof guard with no ?v= is an inert fix');
check('and the sub-tab button exists to open it',
      cal.indexOf("switchEmailSubTab('licensing'") > -1);
const init = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-create-gigs-init.js'), 'utf8');
check('the switcher calls the panel\'s opener',
      init.indexOf('gfOpenLicensingPanel') > -1);
/* Sliced to the FUNCTION, not searched across the file: `switchTab` above
   it contains the same `.forEach(... remove('active'))` line, so a
   whole-file indexOf compares against the wrong occurrence and the check
   fails against correct code. Brace-matched from the signature. */
function _jsFn(src, sig) {
  const i = src.indexOf(sig);
  if (i < 0) return '';
  let depth = 0, started = false;
  for (let k = src.indexOf('{', i); k < src.length; k++) {
    if (src[k] === '{') { depth++; started = true; }
    else if (src[k] === '}') { depth--; if (started && depth === 0) return src.slice(i, k + 1); }
  }
  return '';
}
const _sw = _jsFn(init, 'function switchEmailSubTab(');
check('the sub-tab switcher was found', _sw.length > 0);
check('the switcher resolves the panel before moving `active`',
      _sw.indexOf("document.getElementById('ec-' + subTab)") > -1 &&
      _sw.indexOf("document.getElementById('ec-' + subTab)") <
      _sw.indexOf(".forEach(t => t.classList.remove('active'))"),
      'moving active first and then throwing is the blank-page bug');
check('and bails on a name it cannot resolve',
      /if \(!panel\) return/.test(_sw),
      'without the bail every tab is deactivated and nothing is shown');

console.log('');
if (ran < MIN_CHECKS) {
  console.log('FAIL: only ' + ran + ' checks ran, expected at least ' + MIN_CHECKS);
  process.exit(1);
}
if (failures) {
  console.log(failures + ' of ' + ran + ' checks FAILED');
  process.exit(1);
}
console.log('all ' + ran + ' checks passed');
