/* "Hold Gig is blackened out ... it doesn't do anything."
 *
 * Reported three times from an iPad (2026-12-15) and misdiagnosed twice
 * before the cause was found, so this file exists to stop all three
 * mistakes coming back.
 *
 * THE BUG. `_updateHoldPillState()` set `opacity: 0.4`,
 * `cursor: not-allowed` and `pointer-events: none` on the pill whenever
 * `_gigReadyForHold()` was false. A freshly-opened Create Gig modal has
 * ONE EMPTY SLOT, so that is false the instant the modal opens: the pill
 * was dead on arrival, every time, for every venue. Its only explanation
 * was `pill.title` -- a hover tooltip, which a touch device never shows,
 * and every report came from an iPad.
 *
 * WHY TWO EARLIER PASSES MISSED IT, both worth keeping:
 *
 *   1. A COMPUTED-STYLE COMPARISON CLEARED IT. The pill was measured in
 *      a real Chromium and came back `opacity: 1, pointer-events: auto`
 *      -- because the harness was a static page with no slots and no JS
 *      running, so the gate never executed. Measuring the stylesheet
 *      says nothing about what JS writes to `.style` at runtime. Hence
 *      this file drives the REAL function body instead.
 *
 *   2. A SOURCE SWEEP FOR `hold-master-pill` REPORTED THE FILE CLEAN.
 *      The gate reaches the pill through
 *      `holdCheckbox.closest('.recurring-master-pill')` -- the shared
 *      class -- so the sweep was blind to the only code that touched
 *      it, and a comment claiming no such gate existed was written on
 *      the strength of that. A sweep reports coverage of exactly the
 *      spellings it can see.
 *
 *   node tests/js/the_hold_pill_is_never_dead.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue.create-gigs.js'), 'utf8');

let failures = 0, ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
const MIN_CHECKS = 20;

/* Brace-matched slice: these live inside a 252KB IIFE, so a fixed
   window truncates and a cut to the next `function` overruns. */
function fn(name) {
  const start = SRC.indexOf('function ' + name + '(');
  if (start < 0) throw new Error('not found: ' + name);
  let i = SRC.indexOf('{', start), depth = 0;
  for (; i < SRC.length; i++) {
    if (SRC[i] === '{') depth++;
    else if (SRC[i] === '}') { depth--; if (!depth) return SRC.slice(start, i + 1); }
  }
  throw new Error('unbalanced: ' + name);
}

/* A slot row with whichever fields the case fills in. */
function slotRow(doc, o) {
  const row = doc.createElement('div');
  row.className = 'slot-row';
  row.innerHTML =
    '<input class="slot-start" value="' + (o.start || '') + '">'
    + '<input class="slot-end" value="' + (o.end || '') + '">'
    + '<select class="slot-artist-type"><option value=""></option>'
    + '<option value="Live Band">Live Band</option>'
    + '<option value="DJ">DJ</option></select>'
    + '<input type="checkbox" class="slot-door-checkbox">'
    + '<input class="slot-pay-amount" value="' + (o.pay || '') + '">'
    + '<input class="slot-door-guarantee" value="">'
    + '<input class="slot-door-pct" value="">';
  if (o.type) row.querySelector('.slot-artist-type').value = o.type;
  (o.lineup ? [1] : []).forEach(() => {
    const c = doc.createElement('input');
    c.type = 'checkbox'; c.className = 'slot-lineup-cb'; c.checked = true;
    row.appendChild(c);
  });
  (o.style ? [1] : []).forEach(() => {
    const c = doc.createElement('input');
    c.type = 'checkbox'; c.className = 'slot-style-cb'; c.checked = true;
    row.appendChild(c);
  });
  return row;
}

function world(slots) {
  const dom = new JSDOM(
    '<!doctype html><html><body>'
    + '<div id="slotList"></div>'
    + '<div class="recurring-toggle-row">'
    + '  <label class="recurring-master-pill hold-master-pill" id="pill">'
    + '    <input type="checkbox" id="holdGigCheckbox"><span>Hold Gig</span>'
    + '  </label></div>'
    + '<div id="holdGigPanel" style="display:none"><p id="existing">x</p></div>'
    + '</body></html>', { runScripts: 'outside-only' });
  const doc = dom.window.document;
  (slots || []).forEach(o => doc.getElementById('slotList').appendChild(slotRow(doc, o)));

  const ctx = dom.window;
  ctx.eval(`
    var holdCheckbox = document.getElementById('holdGigCheckbox');
    var holdPanel = document.getElementById('holdGigPanel');
    function _slot24Get(el){ return el && el.value ? el.value : ''; }
    function _escHtml(s){ return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;'); }
    ${fn('_holdReadinessGaps')}
    ${fn('_renderHoldReadinessNote')}
    ${fn('_updateHoldPillState')}
  `);
  return ctx;
}

const EMPTY = [{}];                                   // the modal as it opens
const PARTIAL = [{ start: '19:00', end: '22:00' }];   // times only
const READY = [{ start: '19:00', end: '22:00', type: 'DJ', pay: '200' }];

(function () {
  console.log('\n-- the pill is never taken away --');
  for (const [label, slots] of [['a freshly-opened modal (one empty slot)', EMPTY],
                                ['a half-filled slot', PARTIAL],
                                ['no slots at all', []]]) {
    const w = world(slots);
    w.eval('_updateHoldPillState();');
    const pill = w.document.getElementById('pill');
    check(label + ': pointer-events is not disabled',
          pill.style.pointerEvents !== 'none',
          'pointer-events=' + JSON.stringify(pill.style.pointerEvents)
          + ' -- the element then never receives the event at all');
    check(label + ': it is not dimmed',
          pill.style.opacity !== '0.4' && pill.style.opacity !== '0.4',
          'opacity=' + JSON.stringify(pill.style.opacity));
  }
  {
    const w = world(EMPTY);
    w.eval('_updateHoldPillState();');
    check('and the cursor still says it is pressable',
          w.document.getElementById('pill').style.cursor === 'pointer',
          w.document.getElementById('pill').style.cursor);
  }

  console.log('\n-- ticking it is not silently undone --');
  {
    /* Editing the pay of a gig you had already set a hold on used to
       force the checkbox off and close the panel without a word. */
    const w = world(PARTIAL);
    w.document.getElementById('holdGigCheckbox').checked = true;
    w.eval('_updateHoldPillState();');
    check('an incomplete gig does not un-tick the box',
          w.document.getElementById('holdGigCheckbox').checked === true);
  }

  console.log('\n-- the reason is on screen, not in a tooltip --');
  /* Every one of the three reports came from an iPad, where `title`
     never renders. The panel is the surface a finger can read. */
  {
    const w = world(EMPTY);
    w.eval('_updateHoldPillState();');
    const note = w.document.getElementById('holdReadinessNote');
    check('a gap draws a visible note in the panel', !!note);
    check('and it names what is missing, in words',
          !!note && /time/i.test(note.textContent)
          && /artist type/i.test(note.textContent)
          && /pay/i.test(note.textContent),
          note && note.textContent);
    check('it says the hold can still be set up now',
          !!note && /can line this up now/i.test(note.textContent),
          'otherwise it reads as another refusal');
    check('the note is first in the panel, not below the fold',
          !!note && w.document.getElementById('holdGigPanel').firstChild === note);
  }
  {
    const w = world(READY);
    w.eval('_updateHoldPillState();');
    check('a ready gig draws no note at all',
          !w.document.getElementById('holdReadinessNote'),
          'a permanent banner is noise');
    check('and the title is cleared with it',
          w.document.getElementById('pill').title === '');
  }
  {
    /* The note must not pile up: the watcher fires on every keystroke
       in the slot list. */
    const w = world(EMPTY);
    w.eval('_updateHoldPillState(); _updateHoldPillState(); _updateHoldPillState();');
    check('repeated refreshes keep exactly one note',
          w.document.querySelectorAll('#holdReadinessNote').length === 1,
          'found ' + w.document.querySelectorAll('#holdReadinessNote').length);
  }

  console.log('\n-- an unset type means NOT NARROWED, not nothing matches --');
  /* Opening the panel early is only safe if the picker behaves. The
     type filter opens with `if (!slot.artist_type) return false`, so a
     slot whose type is unchosen used to filter out EVERY artist and the
     empty state read "None of your preferred artists match the artist
     type set on the slot(s) above" -- about a slot with no type set.
     Unreachable while the pill was dead; reachable now. */
  {
    const w = world(EMPTY);
    w.eval(`
      function _csvSet(v){ return v ? new Set(String(v).split(',')) : null; }
      function getSlotData(){ return _SLOTS; }
      var _SLOTS = [];
      ${fn('_artistMatchesSlot')}
      ${fn('_artistMatchesAnySlot')}
    `);
    const band = JSON.stringify({ artist_type: 'Live Band' });
    w.eval('_SLOTS = [{}];');
    check('no type on the slot shows every act',
          w.eval('_artistMatchesAnySlot(' + band + ')') === true,
          'otherwise the picker says nothing matches a type nobody set');
    w.eval("_SLOTS = [{artist_type:'DJ'}];");
    check('once a type IS set the filter applies again',
          w.eval('_artistMatchesAnySlot(' + band + ')') === false,
          'the narrowing is the point of the picker');
    w.eval("_SLOTS = [{artist_type:'Live Band'}];");
    check('and a matching act still comes through',
          w.eval('_artistMatchesAnySlot(' + band + ')') === true);
  }

  console.log('\n-- one definition of "ready" --');
  {
    const w = world(READY);
    check('a complete slot has no gaps',
          w.eval('_holdReadinessGaps().length') === 0,
          JSON.stringify(w.eval('JSON.stringify(_holdReadinessGaps())')));
    const w2 = world([{ start: '19:00', end: '22:00', type: 'Live Band', pay: '200' }]);
    check('a Live Band with no lineup or styles still has gaps',
          w2.eval('_holdReadinessGaps().length') === 2,
          w2.eval('JSON.stringify(_holdReadinessGaps())'));
  }

  console.log('');
  if (ran < MIN_CHECKS) {
    console.log('FAIL only ' + ran + ' checks ran, expected >= ' + MIN_CHECKS);
    failures++;
  }
  console.log(failures ? '\n' + failures + ' FAILED' : '\nALL PASS');
  process.exit(failures ? 1 : 0);
})();
