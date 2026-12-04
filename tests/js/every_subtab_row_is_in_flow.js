/* No sub-tab bar is pulled out of flow, so a banner above the tabs is in
 * the same place on every tab of every page.
 *
 * 2026-12-01, the owner, about the artist Legal/Taxes tab: *"how about on
 * the Legal/Taxes page, we put the two tabs under the banner, so the
 * banner never moves"* -- then, when told the other three bars could clip
 * a banner the same way: *"yes do the sweep on others"*.
 *
 * THE SHAPE OF THE BUG THIS CLOSES. The top of these pages is a stack of
 * out-of-flow bars:
 *
 *     .app-header   sticky   0 .. 61    (IN FLOW -- keeps its space)
 *     .tabs         fixed   60 .. 110
 *     sub-tab bar   fixed  110 .. 148   <- removed by this sweep
 *
 * A container starting at 61 with the shared 66px of padding puts its
 * first child's top at 127, which clears `.tabs` and lands 21px inside
 * the band a fixed sub-tab bar paints over, opaquely. So a banner in
 * normal flow above `.tabs` was fine on a tab with no sub-tabs and
 * clipped on a tab with them. It happened three times -- admin's system
 * alerts, the hidden-venue banner (2026-11-23), and the artist
 * "requested you" banner -- and each got a DIFFERENT patch:
 *
 *   1. admin raised its container padding 66 -> 104;
 *   2. the hidden-venue banner pushed every bar down by a measured
 *      `--hidden-banner-h`;
 *   3. the artist bar left the fixed stack (the owner's design).
 *
 * Only (3) addresses the cause, so this suite pins (3) applied to all
 * four and asserts (1) is gone. (2) STAYS: it moves `.tabs` too, and a
 * sticky `top` still has to clear `.tabs`' bottom edge wherever that is.
 *
 * ── WHAT THIS CANNOT TELL YOU ───────────────────────────────────────
 * There is no browser here and jsdom has no layout engine, so nothing
 * below measures a rendered pixel. Three halves are worth having anyway:
 * the DECLARATIONS (no bar is fixed, every bar is sticky at the one
 * offset), the DOCUMENT ORDER (a bar in flow renders where it sits, and
 * that is a real answer from a real DOM), and the OVERFLOW ANCESTRY that
 * decides whether `sticky` works at all. A green run here is not a
 * screenshot.
 *
 * Run: node tests/js/every_subtab_row_is_in_flow.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '../..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');
const decomment = (s) => s.replace(/\/\*[\s\S]*?\*\//g, (m) =>
  m.replace(/[^\n]/g, ' '));          // keep newlines, so line numbers hold

const SHARED = decomment(read('app/static/css/gigsfill.css'));

/* page -> the bar classes on it, and the in-flow banner above `.tabs` */
const SURFACES = [
  { page: 'app/artist-book-gigs.html',  bars: ['artist-legal-subtabs'],
    banner: 'holdOffersBanner' },
  { page: 'app/venue-create-gigs.html', bars: ['ec-subtabs', 'legal-subtabs'],
    banner: 'venueHiddenBanner' },
  { page: 'app/admin.html',             bars: ['ps-subtabs'],
    banner: 'systemAlertsBanner' },
];
/* FIVE bars since 2026-12-04: `ma-subtabs` is the venue's My Artists
   row (My Preferred Artists / Search Artists / Invite Artists). Adding
   one here is the whole maintenance cost of this suite -- every check
   below is per bar. */
const ALL_BARS = ['ec-subtabs', 'legal-subtabs', 'ps-subtabs',
                  'artist-legal-subtabs', 'ma-subtabs'];

const EXPECTED_CHECKS = 34;   /* 4 declarations + 8 workarounds-gone + 5 border + 5x2 order + 5 overflow + 2 */
let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
/* An exception must FAIL, never exit quietly as a pass: a suite with a
   check FLOOR printed ALL PASS after dying at 19 of 28 on 2026-12-01 and
   a real mutant survived it. Hence the exact count below, too. */
process.on('unhandledRejection', (e) => {
  console.log('FAIL  unhandled rejection: ' + (e && e.stack || e));
  process.exit(1);
});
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

function ruleBody(css, selList) {
  const m = new RegExp(selList.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
                       + '\\s*\\{([^}]*)\\}').exec(css);
  return m ? m[1] : null;
}
/* Every rule whose selector list mentions this class, from any sheet. */
function rulesFor(css, cls) {
  const out = [];
  const re = /([^{}]+)\{([^}]*)\}/g;
  let m;
  while ((m = re.exec(css))) {
    if (new RegExp('\\.' + cls + '(?![-\\w])').test(m[1])) {
      out.push({ sel: m[1].trim().replace(/\s+/g, ' '), decl: m[2] });
    }
  }
  return out;
}
function pageCss(html) {
  let css = '';
  const re = /<style[^>]*>([\s\S]*?)<\/style>/g;
  let m;
  while ((m = re.exec(html))) css += '\n' + m[1];
  return decomment(css);
}

/* ── 1. the one rule, covering all four bars ──────────────────────────── */

{
  const sel = ALL_BARS.map((c) => '.' + c).join(',\n');
  const body = ruleBody(SHARED, sel);
  ok('every sub-tab bar shares ONE rule in gigsfill.css', !!body,
     body ? body.replace(/\s+/g, ' ').trim().slice(0, 60) : 'not found');
  ok('and it is sticky at top:110 -- the bottom of .tabs',
     body && /position:\s*sticky/.test(body) && /top:\s*110px/.test(body));
  ok('with an opaque background, since content scrolls under a pinned bar',
     body && /background:/.test(body));
  ok('and no height, which only an out-of-flow bar needs',
     body && !/height:/.test(body));
}

/* ── 2. one answer to "where does this bar sit", and only one ─────────── */

for (const cls of ALL_BARS) {
  const bad = [];
  /* A PAGE-LOCAL sheet may not place these bars at all -- not even with
     `sticky`, which the fixed/absolute check alone would wave through.
     That is not hypothetical tidiness: `venue-create-gigs.html` carried
     `position: sticky; top: calc(60px + 48px); z-index: 80` on
     `.ec-subtabs` from 2026-08-11 until this sweep, i.e. a second answer
     resolving to 108 -- 2px above `.tabs`' real bottom edge, so content
     slid under its border -- kept alive and invisible because the shared
     rule's `!important` beat it. A page `<style>` loses to `!important`
     and wins against everything else, so the drift reappears the moment
     the shared rule stops shouting. Layout below the bar (display, gap,
     padding, margin, borders) stays the page's own. */
  for (const { page } of SURFACES) {
    for (const r of rulesFor(pageCss(read(page)), cls)) {
      const placed = (r.decl.match(/(?:^|;)\s*(position|top|z-index)\s*:/g)
                      || []).map((s) => s.replace(/[^a-z-]/g, ''));
      if (placed.length) {
        bad.push(path.basename(page) + ' "' + r.sel + '" sets ' +
                 [...new Set(placed)].join('/'));
      }
    }
  }
  for (const r of rulesFor(SHARED, cls)) {
    if (/position:\s*fixed|position:\s*absolute/.test(r.decl)) {
      bad.push('gigsfill.css "' + r.sel + '"');
    }
  }
  ok('only gigsfill.css places .' + cls, bad.length === 0,
     bad.length ? bad.join(' | ') : '-');
}

{
  /* A bar in flow occupies its own space; reserving more leaves a hole. */
  const holes = ALL_BARS.filter((c) =>
    new RegExp('\\.tab-content:has\\(\\.' + c + '\\)').test(SHARED));
  ok('no 48px reservation survives for any bar', holes.length === 0,
     holes.length ? holes.join(', ') : '-');

  /* `.tabs` is still fixed, so the container clearance still matters --
     but 66, the shared number, not admin's 104 for a bar that is gone. */
  const admin = pageCss(read('app/admin.html'));
  const base = ruleBody(admin, '.admin-container');
  ok('admin.html\'s container is back to the shared 66px clearance',
     base && /padding:\s*66px/.test(base),
     base ? (base.match(/padding:[^;]*/) || ['none'])[0] : 'rule gone');
  ok('and its 104px :has() override is gone',
     !/\.admin-container:has\(>\s*\.tabs\)\s*\{[^}]*104/.test(admin));
  ok('the hidden-venue push SURVIVES -- it moves .tabs too',
     /body\.venue-hidden\s+\.tabs/.test(SHARED)
     && ALL_BARS.every((c) =>
          new RegExp('body\\.venue-hidden\\s+\\.' + c + '(?![-\\w])')
            .test(SHARED)));
}

/* ── 2b. what the old shared rule used to supply ──────────────────────── */

{
  /* The fixed rule carried `border-bottom`, `height`, `align-items:
     center` and `margin: 0 !important`. Dropping it hands three of those
     back to the pages, which is right -- a bar with no height is as tall
     as its buttons, so `center` and `stretch` agree, and the pages' own
     `margin-bottom` (12/20/24px) now APPLIES where the `!important` zero
     used to crush it, which is the gap an in-flow bar needs below it.

     The underline is the one that does NOT come back for free: it was
     the shared rule's, and now every bar has to declare its own or it
     quietly loses the line separating it from the panel. Each does, in
     a page rule or an inline style; this fails if one stops. */
  for (const cls of ALL_BARS) {
    let found = false;
    for (const { page } of SURFACES) {
      const html = read(page);
      if (rulesFor(pageCss(html), cls).some((r) =>
            /border-bottom:/.test(r.decl))) { found = true; break; }
      /* or on the element itself, which is how three of the four do it */
      const re = new RegExp('class="[^"]*\\b' + cls +
                            '\\b[^"]*"[^>]*style="([^"]*)"');
      const m = re.exec(html);
      if (m && /border-bottom:/.test(m[1])) { found = true; break; }
    }
    ok('.' + cls + ' still declares its own border-bottom', found);
  }
}

/* ── 3. document order, which a real DOM really can answer ────────────── */

const DOMS = {};
for (const { page, bars, banner } of SURFACES) {
  const dom = new JSDOM(read(page).replace(/<script[\s\S]*?<\/script>/g, ''));
  const d = dom.window.document;
  DOMS[page] = d;
  const name = path.basename(page);
  const b = d.getElementById(banner);
  const tabs = d.querySelector('.tabs');
  const FOLLOWING = 4;   // Node.DOCUMENT_POSITION_FOLLOWING

  ok(name + ': the banner sits above the tab bar, in flow',
     !!(b && tabs && (b.compareDocumentPosition(tabs) & FOLLOWING))
     && !b.closest('.tab-content'));

  const found = [];
  for (const cls of bars) {
    d.querySelectorAll('.' + cls).forEach((el) => found.push([cls, el]));
  }
  ok(name + ': found its ' + bars.length + ' bar class(es), ' +
     found.length + ' instance(s)', found.length >= bars.length,
     found.map((f) => f[0]).join(','));
  ok(name + ': every bar instance comes AFTER the banner -- the fix',
     found.every(([, el]) =>
       !!(b.compareDocumentPosition(el) & FOLLOWING)));
  ok(name + ': and every one is inside a tab panel, not above the tabs',
     found.every(([, el]) => !!el.closest('.tab-content')));
}

/* ── 4. what makes `sticky` degrade to `static`, silently ─────────────── */

{
  /* `position: sticky` stops working inside an ancestor whose `overflow`
     is not `visible`. `body` here declares `overflow-y: scroll` (and
     `overflow-x: hidden` on two pages) and is NOT a breaker: `html` sets
     no overflow in this tree, so the body's value propagates to the
     viewport and the body's own used value becomes `visible`. Add an
     overflow to `html` and that propagation stops -- which is why the
     first assertion here is about `html` and not about any bar. */
  const htmlOverflow = [];
  for (const [label, css] of [['gigsfill.css', SHARED]].concat(
        SURFACES.map((s) => [path.basename(s.page), pageCss(read(s.page))]))) {
    const re = /(^|[}])\s*([^{}]*)\{([^}]*)\}/g;
    let m;
    while ((m = re.exec(css))) {
      if (/(^|,)\s*html\s*(,|$)/.test(m[2]) && /overflow/.test(m[3])) {
        htmlOverflow.push(label + ' "' + m[2].trim() + '"');
      }
    }
  }
  ok('`html` declares no overflow, so the body\'s propagates to the viewport',
     htmlOverflow.length === 0,
     htmlOverflow.length ? htmlOverflow.join(' | ')
                         : 'none -- all four bars can pin');

  /* Now every ancestor BETWEEN a bar and `body`. One of these is the
     real breaker, and it would be invisible: the banners stay correct,
     the bar just stops pinning. */
  for (const { page, bars } of SURFACES) {
    const d = DOMS[page];
    const css = SHARED + '\n' + pageCss(read(page));
    const breakers = new Set();
    const re = /([^{}]+)\{([^}]*)\}/g;
    let m;
    while ((m = re.exec(css))) {
      if (/overflow(-x|-y)?\s*:\s*(hidden|auto|scroll|clip)/.test(m[2])
          || /\bcontain\s*:\s*[^;]*paint/.test(m[2])) {
        m[1].split(',').forEach((s) => {
          const t = s.trim();
          if (t && t !== 'body' && t !== 'html') breakers.add(t);
        });
      }
    }
    const hits = [];
    for (const cls of bars) {
      d.querySelectorAll('.' + cls).forEach((el) => {
        for (let p = el.parentElement; p && p.tagName !== 'BODY';
             p = p.parentElement) {
          const style = p.getAttribute('style') || '';
          if (/overflow(-x|-y)?\s*:\s*(hidden|auto|scroll|clip)/.test(style)) {
            hits.push('.' + cls + ' under inline-overflow <' +
                      p.tagName.toLowerCase() + '>');
          }
          for (const sel of breakers) {
            try {
              if (p.matches(sel)) hits.push('.' + cls + ' under "' + sel + '"');
            } catch (e) { /* a selector jsdom cannot parse */ }
          }
        }
      });
    }
    ok(path.basename(page) + ': no overflow ancestor between a bar and body',
       hits.length === 0,
       hits.length ? [...new Set(hits)].join(' | ') : '-');
  }
}
