/* A `title`-only explanation reaches a finger -- because gf-tooltip.js
 * is on the page, and for no other reason.
 *
 * `title` renders on HOVER, and a tablet has no hover. This tree's
 * answer is `gf-tooltip.js`: it promotes every `[title]` and
 * `[data-tooltip]` element and carries `touchstart` and `focusin` arms
 * so a tap or a keyboard focus shows the same text. That makes a
 * hover-only attribute acceptable here -- and makes the SCRIPT TAG
 * load-bearing in a way nothing was checking. Drop it from a page and
 * every greyed control on it silently stops explaining itself, with no
 * error anywhere.
 *
 * WHY THIS FILE EXISTS. On 2026-12-15 the "Rate Artist" placeholder was
 * reported as a refusal that could not be read on an iPad, and a second
 * explanation (an onclick opening a dialog) was wired up before the
 * first was checked. It already worked: the tap built a `.gf-tooltip`
 * carrying the sentence. The second route was backed out -- two
 * explanations firing on one tap is worse than one -- and this file
 * pins what actually makes the first one work.
 *
 * Contrast with the Hold Gig pill of the same day, which was genuinely
 * unreachable: `pointer-events: none` stops an element receiving ANY
 * event, the tooltip's own touchstart included. That is the difference
 * between "explained only on hover" and "cannot be touched at all", and
 * it is why one needed un-blocking and this one needed nothing.
 *
 *   node tests/js/a_refusal_reaches_a_finger.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'app/static/js/my-artists.js'), 'utf8');
const TIP = fs.readFileSync(path.join(ROOT, 'app/static/js/gf-tooltip.js'), 'utf8');
const PAGE = fs.readFileSync(path.join(ROOT, 'app/venue-create-gigs.html'), 'utf8');

let failures = 0, ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
const MIN_CHECKS = 16;

/* The placeholder is built inside a template literal in a big render
   function, so it is lifted by its class name and evaluated with the
   real escaper rather than pattern-matched. */
function fnSrc(name) {
  const start = SRC.indexOf('function ' + name + '(');
  if (start < 0) throw new Error('not found: ' + name);
  let i = SRC.indexOf('{', start), depth = 0;
  for (; i < SRC.length; i++) {
    if (SRC[i] === '{') depth++;
    else if (SRC[i] === '}') { depth--; if (!depth) return SRC.slice(start, i + 1); }
  }
  throw new Error('unbalanced: ' + name);
}

function world() {
  const i = SRC.indexOf('_rateArtistPlaceholder"');
  if (i < 0) throw new Error('placeholder not found');
  const tpl = SRC.slice(SRC.lastIndexOf('`', i), SRC.indexOf('`', i) + 1);
  const dom = new JSDOM('<!doctype html><html><body><div id="h"></div></body></html>',
                        { runScripts: 'outside-only', pretendToBeVisual: true });
  dom.window.eval(fnSrc('_ma_esc')
    + '\ndocument.getElementById("h").innerHTML = ' + tpl + ';');
  dom.window.eval(TIP);           // the REAL tooltip module, not a stub
  return dom.window;
}

(function () {
  const win = world();
  const el = win.document.querySelector('._rateArtistPlaceholder');

  console.log('\n-- the placeholder is what the owner asked for --');
  /* 2026-11-21: "either blacken it out or have the space just empty.
     blackened out would look better. with hover text, '...'" */
  check('it renders', !!el);
  check('it still reads "Rate Artist", so the column width is held',
        el.textContent.trim() === 'Rate Artist',
        JSON.stringify(el.textContent) + ' -- a longer, self-explaining '
        + 'label is this tree\'s usual answer and is WRONG here: it brings '
        + 'back the misalignment the placeholder exists to prevent');
  check('it is blackened out', /rgba\(0,0,0,0\.35\)/.test(el.getAttribute('style')));
  check('it reads as refused, not as an action',
        /cursor: ?not-allowed/.test(el.getAttribute('style')),
        'pointer would promise something that cannot happen');
  check('it carries the hover text', /can.{0,6}t rate this artist/
        .test(el.getAttribute('title') || ''), el.getAttribute('title'));
  check('it is a <span>, not a disabled <button>',
        el.tagName === 'SPAN' && !el.hasAttribute('disabled'),
        'a disabled button swallows hover in some browsers');

  console.log('\n-- a TAP shows the reason, via the real gf-tooltip --');
  {
    const ev = new win.Event('touchstart', { bubbles: true });
    ev.touches = [{ clientX: 100, clientY: 100 }];
    el.dispatchEvent(ev);
    const tip = win.document.querySelector('.gf-tooltip');
    check('a tooltip is built on touch', !!tip,
          'title is hover-only; without this arm a tablet reads nothing');
    check('and it carries the sentence',
          !!tip && /can.{0,6}t rate this artist/.test(tip.textContent),
          tip && tip.textContent);
    check('the native title is suppressed while it shows',
          el.getAttribute('title') === null,
          'otherwise the browser draws its own white tooltip over it');
  }

  console.log('\n-- and a keyboard can reach the same sentence --');
  check('the span is focusable',
        el.getAttribute('tabindex') === '0',
        'a bare <span> is not, so gf-tooltip\'s focusin arm never fires on it');

  console.log('\n-- exactly ONE explanation on a tap --');
  check('the placeholder opens no dialog of its own',
        !el.hasAttribute('onclick'),
        'gf-tooltip already answers the tap; a second route fires both');
  check('and nothing re-adds a second explainer',
        !/_maRateWhy/.test(SRC),
        'backed out 2026-12-15 -- it duplicated the tooltip');

  console.log('\n-- the dependency that makes all of this work --');
  /* The whole site leans on this script for every title-only
     explanation. Removing it from a page is silent. */
  {
    const tagOf = (f) => PAGE.search(
      new RegExp('<script[^>]+src="[^"]*' + f.replace('.', '\\.') + '\\?'));
    check('venue-create-gigs.html loads gf-tooltip.js',
          tagOf('gf-tooltip.js') > -1,
          'drop it and every greyed control stops explaining itself, silently');
  }
  check('gf-tooltip promotes plain [title], not just [data-tooltip]',
        /\[data-tooltip\],\s*\[title\]/.test(TIP),
        'the placeholder uses title; data-tooltip only would miss it');
  check('it still has a touchstart arm',
        /addEventListener\('touchstart'/.test(TIP));
  check('and a focusin arm',
        /addEventListener\('focusin'/.test(TIP));

  console.log('');
  if (ran < MIN_CHECKS) {
    console.log('FAIL only ' + ran + ' checks ran, expected >= ' + MIN_CHECKS);
    failures++;
  }
  console.log(failures ? '\n' + failures + ' FAILED' : '\nALL PASS');
  process.exit(failures ? 1 : 0);
})();
