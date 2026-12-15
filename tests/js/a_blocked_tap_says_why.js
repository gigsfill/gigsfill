/* Two refusals on the Create Gig form that explained nothing.
 *
 * 1. "HOLD GIG OPTION IS BLACKENED OUT, NOT SURE WHY" (2026-12-15).
 *
 *    Nothing greys that pill. Measured in a real Chromium at 820px: the
 *    three master pills -- Save as Draft, Hold Gig, Recurring -- compute
 *    identical colour, background, border, opacity, height and
 *    pointer-events. Nothing in `venue.create-gigs.js` so much as names
 *    `.hold-master-pill`, and the "stays muted/inactive until the gig
 *    has enough info" comment near the top of that file describes a gate
 *    that was never built.
 *
 *    The real cause is the capture-phase mousedown lock: while any slot
 *    is a Live Band with no lineup or no styles, every click OUTSIDE
 *    that slot is `preventDefault()`ed. It lands hardest on these three
 *    pills, because each is a <label> wrapping a hidden checkbox --
 *    cancelling the mousedown cancels the label's own activation, so the
 *    pill does not toggle, while a real <button> elsewhere still
 *    receives its `click`. One control looks dead on a form that looks
 *    alive.
 *
 *    The shake and the red line were the whole explanation and both live
 *    ON THE SLOT, which on a tablet is usually scrolled out of view
 *    behind the modal. So the block now also writes to `#slotError`, the
 *    modal-level role="alert" that already exists for slot problems --
 *    and it READS the sentence back out of the inline element rather
 *    than composing a second one, because `_updateLiveBandSlotError`
 *    names the gaps in the display order of the pill groups and two
 *    spellings would disagree about which gap to name first.
 *
 * 2. THE SEARCH ARTISTS PANEL OPENED EMPTY. Filtering on load was
 *    switched off on purpose -- for an Apply button that no longer
 *    exists -- and the zero-active-types branch was the one empty result
 *    with nothing to say for itself.
 *
 *   node tests/js/a_blocked_tap_says_why.js
 *
 * Source facts, not rendering: the handler lives inside a 252KB IIFE
 * behind DOMContentLoaded, so the functions are sliced out by brace
 * matching -- never a fixed window or a def-to-def cut.
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue.create-gigs.js'), 'utf8');
const PAGE = fs.readFileSync(
  path.join(ROOT, 'app/venue-create-gigs.html'), 'utf8');

/* Comments stripped before any ABSENCE assertion. This file's own fix
   discusses `.hold-master-pill` in a comment inside the very handler it
   checks, so a raw search reports the class as present in code -- the
   trap this tree has recorded twice (a comment quoting the thing a
   sweep looks for). Block comments first, then line comments, and only
   outside string literals so a URL's `//` survives. */
function stripComments(src) {
  let out = '', i = 0, n = src.length;
  while (i < n) {
    const c = src[i], d = src[i + 1];
    if (c === '/' && d === '*') { const e = src.indexOf('*/', i + 2); i = e < 0 ? n : e + 2; continue; }
    if (c === '/' && d === '/') { const e = src.indexOf('\n', i); i = e < 0 ? n : e; continue; }
    if (c === '"' || c === "'" || c === '`') {
      const q = c; out += c; i++;
      while (i < n && src[i] !== q) { if (src[i] === '\\') { out += src[i]; i++; } out += src[i]; i++; }
      out += src[i] || ''; i++; continue;
    }
    out += c; i++;
  }
  return out;
}
const SRC_CODE = stripComments(SRC);

let failures = 0, ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
const MIN_CHECKS = 17;

/* Brace-matched slice from an anchor to the end of its block. A fixed
   window truncates or overruns silently; a cut to the next `function`
   swallows whatever follows. */
function sliceFrom(anchor) {
  const start = SRC.indexOf(anchor);
  if (start < 0) throw new Error('anchor not found: ' + anchor);
  let i = SRC.indexOf('{', start), depth = 0;
  for (; i < SRC.length; i++) {
    if (SRC[i] === '{') depth++;
    else if (SRC[i] === '}') { depth--; if (!depth) return SRC.slice(start, i + 1); }
  }
  throw new Error('unbalanced: ' + anchor);
}

(function () {
  console.log('\n-- the pill is not styled dead, so the lock must speak --');
  check('no rule anywhere disables or dims the hold pill',
        !/\.hold-master-pill[^{]*\{[^}]*(opacity|filter|pointer-events)/.test(PAGE),
        'if one is ever added, this test is the wrong fix for it');
  check('and no JS touches that class',
        !/hold-master-pill/.test(SRC_CODE),
        'a muted-pill gate would belong here, and there is none');
  check('(the stripper really is removing comments, not everything)',
        SRC_CODE.length > SRC.length * 0.4
        && /hold-master-pill/.test(SRC) && SRC_CODE.includes('showSlotError'),
        'an absence assertion over an empty string passes for free');

  /* The capture-phase handler. Anchored on its own comment so a renamed
     variable cannot make this test silently measure nothing. */
  const LOCK = sliceFrom("document.addEventListener('mousedown', (e) => {");
  check('sliced the real capture-phase lock',
        LOCK.includes('preventDefault') && LOCK.includes('_isLiveBandSlotValid'),
        LOCK.length + ' chars');
  check('it still runs in the capture phase',
        /\}, true\);/.test(SRC.slice(SRC.indexOf(LOCK) + LOCK.length - 2,
                                     SRC.indexOf(LOCK) + LOCK.length + 12)),
        'bubble phase would let the Save handler run first');

  console.log('\n-- a blocked tap writes the reason where it can be seen --');
  check('the blocked branch calls showSlotError',
        /showSlotError\(/.test(LOCK),
        'the shake and the inline line are both ON the slot, often off screen');
  check('and names which slot',
        /'Slot ' \+ _n/.test(LOCK), 'a bare reason does not say where to look');
  check('the reason is READ from the inline element, not written again',
        /\.slot-pill-error/.test(LOCK) && /textContent/.test(LOCK),
        'two spellings disagree about which gap to name first');
  check('it still shakes and scrolls the offending slot',
        /slot-shake/.test(LOCK) && /scrollIntoView/.test(LOCK),
        'the modal-level line is in ADDITION to those, not instead');
  check('the inline error is refreshed before the reason is read',
        LOCK.indexOf('_updateLiveBandSlotError(invalidRow, true)')
          < LOCK.indexOf('.slot-pill-error'),
        'reading it first gets the PREVIOUS gap, or an empty string');
  check('reading the reason cannot throw out of the handler',
        /try \{[\s\S]*slot-pill-error[\s\S]*catch/.test(LOCK),
        'an exception here would kill the shake as well');
  check('and the line is cleared once nothing is locked',
        /if \(!invalidRow\) clearSlotError\(\);/.test(LOCK),
        'otherwise it outlives the problem, which reads as broken inverted');

  console.log('\n-- #slotError is a real, announced surface --');
  check('the element exists on the page',
        /id="slotError"/.test(PAGE));
  check('and is a live region, so it is announced rather than just drawn',
        /id="slotError"[^>]*role="alert"/.test(PAGE)
        && /id="slotError"[^>]*aria-live/.test(PAGE));

  console.log('\n-- the search panel opens filtered --');
  check('both feeds are awaited together before filtering',
        /Promise\.all\(\[loadCities\(\), loadArtists\(\)\]\)/.test(SRC),
        'applyFilters places the city through `cities`; filtering first goes national');
  check('and an empty list is left to the loader to explain',
        /if \(allArtists\.length > 0\) applyFilters\(\);/.test(SRC),
        'both loaders swallow their own errors, so Promise.all resolves on a dead API');
  {
    const AF = sliceFrom('function applyFilters()');
    check('an unanswered Artist Type says so',
          /Choose an Artist Type above/.test(AF),
          'it was the one empty result with nothing to say for itself');
    check('but never over a better reason',
          /if \(!_vcgEmptyReason\)/.test(AF),
          '"No artists within 20 miles of Orange" is the more useful sentence');
  }

  console.log('');
  if (ran < MIN_CHECKS) {
    console.log('FAIL only ' + ran + ' checks ran, expected >= ' + MIN_CHECKS);
    failures++;
  }
  console.log(failures ? '\n' + failures + ' FAILED' : '\nALL PASS');
  process.exit(failures ? 1 : 0);
})();
