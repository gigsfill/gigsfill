/**
 * The lit row in the lineup picker is the one the artist CHOSE.
 *
 * 2026-12-24, the owner, booking a test gig: *"artist popup: Which
 * lineup are you bringing? ... it defaults to FullBand and that line is
 * highlighted. but, when user switches to Duo, solo, Trio, the checkbox
 * changes, but the line doesn't change the highlight ... FullBand always
 * stays highlighted, checkbox unchecks though ... highlight should
 * follow choice."*
 *
 * The amber was baked into each `<label>` at render time off `rec`
 * (`c.lineup === info.recommended`), so it marked the HIGHEST-PAYING
 * lineup and never moved. `recommended` is also the row that starts
 * `checked`, so the two coincided on the first paint and parted company
 * the instant anybody chose anything else -- which is why the bug
 * survives being looked at and only shows up when somebody clicks.
 *
 * WHY IT MATTERS MORE HERE THAN IT LOOKS. This dialog's own words are
 * *"this is what you are agreeing to"*: the rung decides the fee ($200
 * as a solo, $400 as a full band) and the booking is written with it. A
 * screen whose loudest cue says Full Band while the radio says Duo is
 * the fee disagreeing with itself at the moment of consent.
 *
 * WHAT IS NOT LOST. `recommended` is `gig_pay.best_for` -- simply the
 * lineup that pays most -- and every row already prints its own figure,
 * so repurposing the fill costs no information. The radio stays the
 * primary cue; the fill is the second one, which is the rule this
 * codebase follows because the owner is colour-blind.
 *
 * ── WHAT THIS CANNOT TELL YOU ───────────────────────────────────────
 * jsdom has no layout engine and paints nothing. What is checked is the
 * inline style each label really carries after a real `change` event
 * through the real listener -- not that anything looked amber.
 *
 * Run: node tests/js/the_lit_lineup_is_the_chosen_one.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/artist.book-gigs.js'), 'utf8');

let failures = 0, ran = 0;
const check = (name, cond, extra) => {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
};
const MIN_CHECKS = 18;

/* Brace-matched from the declaration, never a fixed window and never
   def-to-def: the function is ~110 lines and both of those slice
   silently wrong when the file moves. */
function sliceFn(src, decl) {
  const i = src.indexOf(decl);
  if (i < 0) throw new Error('declaration not found: ' + decl);
  let j = src.indexOf('{', i), depth = 0;
  for (let k = j; k < src.length; k++) {
    if (src[k] === '{') depth++;
    else if (src[k] === '}') { depth--; if (depth === 0) return src.slice(i, k + 1); }
  }
  throw new Error('unbalanced: ' + decl);
}

const FN = sliceFn(SRC, 'async function askLineupIfNeeded(');

/* Comments blanked, newlines kept -- the function carries ~25 lines of
   prose that quote the colour constants and the word "highlight" by
   name, which an unstripped search reads as the code. */
const code = (s) => s.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '))
                     .replace(/(^|[^:])\/\/[^\n]*/g, '$1');
const FN_CODE = code(FN);

/* ── a real DOM, a real listener, a real change event ─────────────── */
async function openPicker(choices, recommended) {
  const dom = new JSDOM('<!doctype html><body></body>',
                        { pretendToBeVisual: true });
  const win = dom.window;
  const captured = { buttons: null, overlay: null };

  /* The one thing stubbed is the modal shell. `gf-modals._buildModal`
     appends synchronously and hands back the overlay, which is the
     property the wiring depends on, so the stub does the same. */
  const showStyledModal = (title, content, buttons, opts) => {
    const ov = win.document.createElement('div');
    ov.className = 'gfm-modal-overlay';
    ov.innerHTML = content;
    win.document.body.appendChild(ov);
    captured.buttons = buttons;
    captured.overlay = ov;
    return ov;
  };
  const apiGetSafe = async () => ({
    has_ladder: true, ask: true,
    choices: choices,
    recommended: recommended,
  });

  const fn = new Function(
    'document', 'window', 'showStyledModal', 'apiGetSafe',
    FN_CODE + '\nreturn askLineupIfNeeded;'
  )(win.document, Object.assign(win, { apiGetSafe }), showStyledModal, apiGetSafe);

  const promise = fn(636, 900, 3);
  await new Promise(r => setTimeout(r, 0));
  return { win, captured, promise, fn };
}

const CH = [
  { lineup: 'Solo', pay_cents: 20000 },
  { lineup: 'Duo', pay_cents: 28000 },
  { lineup: 'Trio', pay_cents: 34000 },
  { lineup: 'Full Band', pay_cents: 40000 },
];

const lit = (win) => [...win.document.querySelectorAll('label.gf-lineup-opt')]
  .filter(l => /245,\s*158,\s*11/.test(l.style.background || ''))
  .map(l => l.querySelector('input').value);
const litEdge = (win) => [...win.document.querySelectorAll('label.gf-lineup-opt')]
  .filter(l => /245,\s*158,\s*11/.test(l.style.borderColor || ''))
  .map(l => l.querySelector('input').value);

(async () => {
  console.log('\n-- the first paint still lights the recommended row --');
  {
    const { win } = await openPicker(CH, 'Full Band');
    check('four rows render', win.document.querySelectorAll('label.gf-lineup-opt').length === 4);
    check('Full Band starts checked',
          win.document.querySelector('input[name="gfLineupPick"]:checked').value === 'Full Band');
    check('and it is the only lit fill', JSON.stringify(lit(win)) === '["Full Band"]',
          JSON.stringify(lit(win)));
    check('and the only lit border', JSON.stringify(litEdge(win)) === '["Full Band"]',
          JSON.stringify(litEdge(win)));
  }

  console.log('\n-- and the light FOLLOWS the choice, which is the bug --');
  for (const pick of ['Duo', 'Solo', 'Trio']) {
    const { win } = await openPicker(CH, 'Full Band');
    const radio = [...win.document.querySelectorAll('input[name="gfLineupPick"]')]
      .find(r => r.value === pick);
    radio.checked = true;
    radio.dispatchEvent(new win.Event('change', { bubbles: true }));
    check('choosing ' + pick + ' lights ' + pick,
          JSON.stringify(lit(win)) === JSON.stringify([pick]),
          'lit=' + JSON.stringify(lit(win)));
    check('...and nothing else',
          lit(win).length === 1 && litEdge(win).length === 1,
          'fills=' + JSON.stringify(lit(win)) + ' edges=' + JSON.stringify(litEdge(win)));
  }

  console.log('\n-- moving back and forth leaves exactly one lit --');
  {
    const { win } = await openPicker(CH, 'Full Band');
    const by = (v) => [...win.document.querySelectorAll('input[name="gfLineupPick"]')]
      .find(r => r.value === v);
    for (const v of ['Solo', 'Trio', 'Full Band', 'Duo']) {
      by(v).checked = true;
      by(v).dispatchEvent(new win.Event('change', { bubbles: true }));
    }
    check('ends on Duo', JSON.stringify(lit(win)) === '["Duo"]', JSON.stringify(lit(win)));
    check('and Full Band has gone dark',
          !lit(win).includes('Full Band') && !litEdge(win).includes('Full Band'),
          'the reported symptom exactly');
  }

  console.log('\n-- the Continue button answers with what is checked --');
  {
    const { win, captured, promise } = await openPicker(CH, 'Full Band');
    const radio = [...win.document.querySelectorAll('input[name="gfLineupPick"]')]
      .find(r => r.value === 'Trio');
    radio.checked = true;
    radio.dispatchEvent(new win.Event('change', { bubbles: true }));
    const cont = captured.buttons.find(b => b.text === 'Continue');
    cont.onClick();
    check('it returns the chosen lineup, not the recommended one',
          (await promise) === 'Trio');
  }

  console.log('\n-- the fill and the border are one decision --');
  /* Two constants changed apart is two shades that nearly match, which
     reads as a rendering fault. They are named beside each other so a
     recolour cannot move one and miss the other. */
  check('the selected edge is named once',
        (FN_CODE.match(/SEL_EDGE\s*=/g) || []).length === 1);
  check('the selected fill is named once',
        (FN_CODE.match(/SEL_FILL\s*=/g) || []).length === 1);
  check('and the unselected edge is named once',
        (FN_CODE.match(/OFF_EDGE\s*=/g) || []).length === 1);
  /* The paint must be driven off `checked` and not off the event's
     target: the browser clears the previously-checked radio WITHOUT
     firing anything on it, so a handler that only touched `e.target`
     would light the new row and leave the old one lit as well. */
  check('the repaint reads :checked, not the event target',
        /:checked/.test(FN_CODE) && !/_paintLineupRows\s*\(\s*e\s*[.,)]/.test(FN_CODE));
  /* A single dialog's rows only -- scoping to the document would reach
     a second picker if one were ever stacked. */
  check('it is scoped to the overlay it was given',
        /overlay\s*&&\s*overlay\.querySelector\(\s*'#gfLineupPicker'/.test(FN_CODE));
  check('and the listener is wired to that picker',
        /picker\.addEventListener\(\s*'change'/.test(FN_CODE));

  if (ran < MIN_CHECKS) {
    console.log('\nONLY ' + ran + ' of ' + MIN_CHECKS + ' assertions ran');
    process.exitCode = 1;
  } else if (failures) {
    console.log('\n' + failures + ' FAILED');
    process.exitCode = 1;
  } else {
    console.log('\nALL PASS (' + ran + ' checks)');
  }
})();
