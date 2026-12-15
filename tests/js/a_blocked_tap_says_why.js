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
const MIN_CHECKS = 35;
const lum = (c) => 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];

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
  /* THIS CHECK WAS READ AS "nothing disables the pill" AND IS NOT THAT.
     The readiness gate reaches the pill by the SHARED class
     (`closest('.recurring-master-pill')`), so it was invisible to a
     sweep for this name -- and a comment asserting no gate existed was
     written on the strength of exactly this assertion passing. All it
     says is that the amber class itself is styling only.
     `tests/js/the_hold_pill_is_never_dead.js` is what actually holds
     the pill usable, by running the gate. */
  check('the amber class is styling only, not a JS handle',
        !/hold-master-pill/.test(SRC_CODE),
        'NB: a gate can still reach the pill via .recurring-master-pill');
  check('and the behavioural guard that covers that exists',
        fs.existsSync(path.join(ROOT, 'tests/js/the_hold_pill_is_never_dead.js')),
        'without it this file reads as proof of something it never tested');
  /* The sanity half has to anchor on a string that lives ONLY in a
     comment. It used to use `hold-master-pill`, which stopped appearing
     in this file at all once the 12-15 comments were rewritten -- so the
     check would have failed for a reason unrelated to what it tests.
     "blackened out" is the owner's own phrase and is comment-only. */
  check('(the stripper really is removing comments, not everything)',
        SRC_CODE.length > SRC.length * 0.4
        && /blackened out/.test(SRC) && !/blackened out/.test(SRC_CODE)
        && SRC_CODE.includes('showSlotError'),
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

  console.log('\n-- the three master pills are exempt from the lock --');
  /* 2026-12-15, after the explanation shipped: *"yes exempt it ... i had
     meeting with Aztec, Hold gig is still blackend out"*. Explaining a
     refusal is not the same as lifting it. Save as Draft, Hold Gig and
     Recurring configure the gig being built -- none of them saves,
     submits or discards -- so the lock has nothing to protect there, and
     a draft is EXPLICITLY an incomplete gig. */
  check('the lock lets a master pill through',
        /_cfgPill/.test(LOCK) && /closest\('\.recurring-master-pill'\)/.test(LOCK),
        'blocking them is what made Hold Gig unresponsive');
  check('and the exemption is part of the blocking condition',
        /invalidRow && !invalidRow\.contains\(e\.target\) && !_cfgPill/.test(LOCK),
        'computed but never consulted is the inert-fix shape');
  check('all three pills, not just the one asked about',
        !/hold-master-pill|gigSaveAsDraft/.test(
          LOCK.replace(/\/\*[\s\S]*?\*\//g, '')),
        'the exemption keys on the shared class, so none is left dead');
  check('Save / Create is still blocked',
        /e\.preventDefault\(\)/.test(LOCK) && /e\.stopPropagation\(\)/.test(LOCK),
        'the lock still exists; only the config pills step out of it');
  check('and a blocked tap still says why',
        /showSlotError\(/.test(LOCK));

  console.log('\n-- a lock you cannot walk away from is not a lock --');
  /* `#cancelGig` is the gig modal's Close button and lives in the
     FOOTER, outside `#slotList`, so the lock blocked it like everything
     else: pick "Live Band", change your mind, and the modal could not
     be shut at all -- the backdrop is outside the row too, and there is
     no global Escape handler for `#gigModal`. `_ipStaysLive` (the Gig
     In Progress lock) had this right from the start and is where the
     by-id-AND-by-word shape is copied from. */
  check('the lock lets the Close button through',
        /_wayOut/.test(LOCK) && /cancelGig/.test(LOCK),
        'otherwise an incomplete slot traps the venue in the modal');
  check('and the way out is part of the blocking condition',
        /&& !_wayOut\) \{/.test(LOCK),
        'computed but never consulted is the inert-fix shape');
  check('it recognises a close control by WORD as well as by id',
        /'close'/.test(LOCK) && /\\u00d7|\u00d7/.test(LOCK),
        'the modals this file builds by hand carry an unnamed glyph');
  check('the Close button really is outside the slot list',
        PAGE.indexOf('id="cancelGig"') > PAGE.indexOf('id="slotList"'),
        'if it moved inside, this exemption is dead weight');
  check('finding the way out cannot throw out of the handler',
        /try \{[\s\S]*_wayOut[\s\S]*catch/.test(LOCK),
        'an exception here would kill the shake and the message too');

  console.log('\n-- a resting pill must not composite to grey --');
  /* THE OTHER HALF of the same report, and the half a computed-style
     comparison cleared. All three pills declare the same structure --
     same opacity, no filter -- and composite differently over the card:
     amber at 0.06 over rgb(21,27,40) lands on rgb(34,35,38), a 4-point
     chroma spread, which is flat grey. The purple pills' rgb(26,31,51)
     keeps 25 and still reads blue. Amber was the BRIGHTER of the two by
     luminance and still read as a hole, so luminance is not the test:
     CHROMA is. Pin the rule, not the hexes. */
  const CARD = [21, 27, 40];           // --card, the modal surface
  function composite(rgb, a) {
    return rgb.map((c, i) => Math.round(a * c + (1 - a) * CARD[i]));
  }
  const chroma = (c) => Math.max(...c) - Math.min(...c);

  /* Read the alpha straight out of the page's own rule, so this cannot
     pass against a stylesheet that was reverted. Brace-matched, because
     a fixed window silently truncates. */
  const BG_RE =
    /background:\s*rgba\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*([\d.]+)\)/;
  /* A selector appears in SEVERAL rules here -- `.hold-master-pill` is
     also in the shared `min-width: 170px` rule and in the <=640px media
     query -- so take the first block that actually declares a
     background, not the first textual match. */
  function bgAlpha(selector) {
    let from = 0;
    for (;;) {
      const i = PAGE.indexOf(selector + ' {', from);
      if (i < 0) break;
      const end = PAGE.indexOf('}', i);
      const m = PAGE.slice(i, end).match(BG_RE);
      if (m) return parseFloat(m[1]);
      from = end;
    }
    throw new Error('no rgba background found for ' + selector);
  }

  const AMBER = [245, 158, 11], VIOLET = [124, 107, 255];
  const amberRest  = bgAlpha('.hold-master-pill');
  const violetRest = bgAlpha('.recurring-master-pill');

  check('the amber pill keeps real chroma at rest',
        chroma(composite(AMBER, amberRest)) >= 12,
        'alpha=' + amberRest + ' -> rgb(' + composite(AMBER, amberRest)
        + ') chroma=' + chroma(composite(AMBER, amberRest))
        + '; at 0.06 it was 4, which renders as black');
  check('and so does the violet one',
        chroma(composite(VIOLET, violetRest)) >= 12,
        'alpha=' + violetRest);
  check('neither pill is far brighter than its neighbour',
        Math.abs(lum(composite(AMBER, amberRest))
                 - lum(composite(VIOLET, violetRest))) < 12,
        'one pill reading as the only live control is the same bug mirrored');

  console.log('\n-- ticked vs unticked does not ride on the hue --');
  /* The owner is colour-blind. Amber-vs-violet is precisely the axis
     that collapses, so on/off needs a second cue that is not colour. */
  check('ticked is a real luminance step above resting',
        lum(composite(AMBER, bgAlpha('.hold-master-pill:has(input:checked)')))
          - lum(composite(AMBER, amberRest)) >= 10,
        'an alpha nudge alone is not a state anyone can read');
  check('and ticked carries a glyph, not just a tint',
        /\.recurring-master-pill:has\(input:checked\)::after\s*\{[^}]*content:/
          .test(PAGE),
        'colour is the second cue here, never the only one');
  check('the cue is on the SHARED class, so both pills get it',
        !/\.hold-master-pill:has\(input:checked\)::after/.test(PAGE),
        'a per-theme copy is how one of them loses it');

  check('the page still ships a bumped cache-buster for the handler',
        /venue\.create-gigs\.js\?v=(\d+)/.test(PAGE)
        && parseInt(PAGE.match(/venue\.create-gigs\.js\?v=(\d+)/)[1], 10) >= 351,
        'the exemption is inert behind a stale script');

  console.log('');
  if (ran < MIN_CHECKS) {
    console.log('FAIL only ' + ran + ' checks ran, expected >= ' + MIN_CHECKS);
    failures++;
  }
  console.log(failures ? '\n' + failures + ' FAILED' : '\nALL PASS');
  process.exit(failures ? 1 : 0);
})();
