/* "Venue(s) have specifically requested you for the following gigs:" is
 * in the same place on all nine tabs.
 *
 * 2026-12-01, the owner: *"this banner at the top of artist page is
 * great...but, clicking 'Legal/Taxes' tab, has another row of tabs under
 * it so this banner gets hidden. let's move it down a little on this tab
 * only so it's not cut off"*.
 *
 * The third banner to land under these bars (the hidden-venue one on
 * 11-23, admin's system alerts earlier the same day) and the arithmetic
 * was the admin one to the pixel:
 *
 *   .app-header         0 .. 61   sticky, IN FLOW (keeps its space)
 *   .tabs              60 .. 110  fixed, opaque, z-index 90
 *   subtab row        110 .. 148  fixed, opaque, z-index 85, ONE tab only
 *   container content  127 ..     61 header + 66 reserved for .tabs
 *
 * 127 clears `.tabs`, which is why the banner was fine on eight tabs and
 * lost its top 21px on Legal/Taxes.
 *
 * THAT THIRD ROW NO LONGER EXISTS ANYWHERE. Later the same day the owner
 * said *"yes do the sweep on others"*, so all four sub-tab bars left the
 * fixed stack. This suite is about THIS banner on THIS page and keeps
 * only what that needs; the four-bar sweep is
 * `tests/js/every_subtab_row_is_in_flow.js`, which also walks the
 * overflow ancestry that decides whether `sticky` works at all. Two
 * checks here used to pin the other three bars AS FIXED -- that is a
 * test pinning the leftovers of the bug (the shape `test_review_gate.py`
 * had when it pinned `date('now')`), so they are repointed, not kept.
 *
 * **The first fix was a 30px offset on that one tab, and the owner's
 * answer was better:** *"how about on the Legal/Taxes page, we put the
 * two tabs under the banner, so the banner never moves"*. So
 * `.artist-legal-subtabs` left the fixed stack entirely and renders where
 * it sits in the document -- after the banner, after `.tabs`, at the top
 * of its own panel. There is no per-tab special case left to keep in
 * step, which is why this suite asserts the ABSENCE of one.
 *
 * ── WHAT THIS CANNOT TELL YOU ───────────────────────────────────────
 * There is no browser here and jsdom has no layout engine, so nothing
 * below measures a rendered pixel. Two halves are worth having anyway:
 * the DOCUMENT ORDER (a bar in flow renders where it sits, and that is a
 * real answer from a real DOM) and the ARITHMETIC that made the old
 * approach necessary, kept so the three bars still in the fixed stack
 * cannot change size unnoticed. A green run here is not a screenshot.
 *
 * Run: node tests/js/the_requested_you_banner_clears_the_subtabs.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '../..');
const PAGE = fs.readFileSync(path.join(ROOT, 'app/artist-book-gigs.html'),
                             'utf8');
/* CSS comments stripped FIRST. These rules' own comments spell out the
   arithmetic, braces and `px` values included, so an unstripped search
   matches the explanation instead of the declaration -- which is how the
   admin sibling's first draft failed against correct code. */
const CSS = fs.readFileSync(
  path.join(ROOT, 'app/static/css/gigsfill.css'), 'utf8')
  .replace(/\/\*[\s\S]*?\*\//g, '');

const EXPECTED_CHECKS = 14;
let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (checks !== EXPECTED_CHECKS) {
    console.log('\nFAIL  ran ' + checks + ' checks, not ' + EXPECTED_CHECKS);
    process.exitCode = 1;
    return;
  }
  console.log(failed ? `\n${failed} FAILED of ${checks}`
                     : `\nALL PASS (${checks})`);
  process.exitCode = failed ? 1 : 0;
});

/* The body of whichever rule lists this selector -- anywhere in its
   list, not only last.
   
   The old version required the selector to be followed directly by `{`,
   so it silently stopped finding the shared sub-tab rule the moment a
   FIFTH bar was appended after `.artist-legal-subtabs` on 2026-12-04
   (`.ma-subtabs`, when My Artists gained three sub-tabs). Four checks
   then failed as though the rule had been deleted. A test that can only
   see the last selector in a list is a test that breaks every time the
   list grows, which is the opposite of what a shared rule is for. */
function rule(sel) {
  const re = /([^{}]+)\{([^}]*)\}/g;
  let m;
  while ((m = re.exec(CSS)) !== null) {
    const selectors = m[1]
      .replace(/\/\*[\s\S]*?\*\//g, '')   /* comments are not selectors */
      .split(',')
      .map((x) => x.trim());
    if (selectors.includes(sel)) return m[2];
  }
  return null;
}

/* ── 1. the bar is in flow, under the banner ──────────────────────────── */

{
  const sub = rule('.artist-legal-subtabs');
  /* Since the sweep this resolves to the SHARED four-bar rule, which is
     the point: there is no artist-only rule left to drift. */
  ok('the artist Legal/Taxes sub-tabs are placed by a rule at all', !!sub);
  ok('and are NOT fixed -- that is what moved the banner',
     sub && !/position:\s*fixed/.test(sub),
     sub ? sub.replace(/\s+/g, ' ').slice(0, 70) : '-');
  /* `sticky` keeps the pinning the fixed rule was added for, and is the
     safe choice because of how it FAILS: a sticky element that cannot
     stick behaves as a static one, so the worst case is the bar scrolling
     away with its content. Both outcomes leave the banner where it is. */
  ok('they are sticky, so they still pin under .tabs when scrolling',
     sub && /position:\s*sticky/.test(sub) && /top:\s*110px/.test(sub),
     sub ? sub.replace(/\s+/g, ' ').slice(0, 70) : '-');
  ok('with an opaque background, since content scrolls under a pinned bar',
     sub && /background:/.test(sub));

  /* Nothing may pull THIS bar out of flow -- and since the sweep, there
     is no fixed sub-tab rule left for it to be folded back into. */
  const anyFixedSubtab = /\.(ec|legal|ps|artist-legal)-subtabs[^{}]*\{[^}]*position:\s*fixed/
                           .test(CSS);
  ok('no sub-tab bar is pulled out of flow any more', !anyFixedSubtab,
     anyFixedSubtab ? 'a fixed sub-tab rule is back' : 'none fixed');

  /* A bar IN FLOW occupies its own space, so reserving 48px more would
     leave a 48px hole above the tax forms. */
  ok('and no space is reserved for it any more',
     !/\.tab-content:has\(\.artist-legal-subtabs\)/.test(CSS));

  /* The point of the whole change: no per-tab special case survives. */
  ok('the banner has NO per-tab offset left to keep in step',
     !/#holdOffersBanner[^{]*\{[^}]*margin-top/.test(CSS),
     (CSS.match(/#holdOffersBanner[^{]*\{[^}]*\}/) || ['none'])[0].slice(0, 60));
}

/* ── 2. document order, which a real DOM really can answer ────────────── */

{
  const dom = new JSDOM(PAGE
    .replace(/<script\s+src=[^>]*><\/script>/g, '')
    .replace(/<script>[\s\S]*?<\/script>/g, ''));
  const d = dom.window.document;
  const banner = d.getElementById('holdOffersBanner');
  const tabs = d.querySelector('.tabs');
  const sub = d.querySelector('.artist-legal-subtabs');
  const FOLLOWING = 4;   // Node.DOCUMENT_POSITION_FOLLOWING

  ok('the banner is above the tab bar in the document',
     !!(banner.compareDocumentPosition(tabs) & FOLLOWING));
  ok('and the sub-tab row comes AFTER the banner -- the owner\'s fix',
     !!(banner.compareDocumentPosition(sub) & FOLLOWING));
  ok('and after the tab bar too',
     !!(tabs.compareDocumentPosition(sub) & FOLLOWING));
  ok('the sub-tab row is the first thing inside its own panel',
     sub.closest('.tab-content').id === 'taxes-tab'
     && sub.closest('.tab-content').firstElementChild === sub);
  ok('both sub-tabs are there to be put under it',
     d.querySelectorAll('.artist-legal-subtab').length === 2,
     String(d.querySelectorAll('.artist-legal-subtab').length));
}

/* ── 3. the bars still in the fixed stack ─────────────────────────────── */

{
  /* Kept because three surfaces still stack this way, and the same
     overlap is possible on each. A bar changing height should fail here
     rather than in somebody's browser. */
  const tabs = rule('.tabs');
  ok('.tabs is still fixed at top:60, 50px tall',
     tabs && /top:\s*60px/.test(tabs) && /height:\s*50px/.test(tabs),
     tabs ? tabs.replace(/\s+/g, ' ').slice(0, 60) : 'rule gone');
  /* `.tabs` above is the ONLY out-of-flow bar left over the container,
     which is why 66px of clearance is enough again everywhere. This bar
     is no longer a special case: it shares one rule with the other
     three, and that rule's own regressions are the other suite's job. */
  /* Asked by SELECTOR rather than by the exact list text: the list grew
     a fifth bar on 2026-12-04 (`.ma-subtabs`) and a hardcoded four-name
     string stopped matching, which read as "rule gone" about a rule
     that was fine. `every_subtab_row_is_in_flow.js` owns the full
     membership; this only needs to know THIS bar is in it. */
  const shared = rule('.artist-legal-subtabs');
  ok('this bar now shares ONE in-flow rule with the others',
     shared && /position:\s*sticky/.test(shared) && /top:\s*110px/.test(shared),
     shared ? shared.replace(/\s+/g, ' ').trim().slice(0, 60) : 'rule gone');
}
