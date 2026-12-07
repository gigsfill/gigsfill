/* The app header wraps below 1024, and the chrome stack follows it.
 *
 * 2026-12-07, the owner: *"lets take a look at our iphone views for the
 * site...there are pages that are not displaying great, text is outside
 * section boundaries etc"*, then *"portrait and landscape views"* and
 * *"if you want to do ipad at the same time thats fine too"*.
 *
 * Measured in headless Chromium at four real device sizes against live
 * pages: `.header-inner` is one flex row that never wrapped, and on the
 * venue calendar it is ~955px wide. Against a 390px iPhone that is 565px
 * of header hanging off the right edge -- and what hangs off is the part
 * that matters, because `.header-actions` is last: "Edit Venue Profile",
 * "Messages", and the user menu, which is the only way to Sign Out.
 *
 * FOUR THINGS THIS FILE EXISTS FOR, each one a mistake already made:
 *
 *  1. THE BREAKPOINT IS NOT 768. A 955px row also overflows iPad
 *     PORTRAIT (820, by 151px) and iPhone LANDSCAPE (844, by 127px).
 *     The obvious phone-only breakpoint fixes the screenshot somebody
 *     sends and leaves half the orientations broken, which is the
 *     failure that is hardest to see afterwards -- the report that
 *     prompted the fix now looks fine.
 *
 *  2. ORDER IN THE FILE IS THE WHOLE FIX. The override and the base
 *     rule are both plain `.app-header` -- equal specificity -- so the
 *     later one wins. The first version of this block was inserted
 *     ABOVE the HEADER section and did nothing at all: `--gf-header-h`
 *     resolved, `.tabs` moved to 100 because its own rule is
 *     `!important`, and the header stayed 60px tall with its contents
 *     spilling out of it. Everything measured correct except the one
 *     thing being fixed.
 *
 *  3. TWO ROWS, NEVER THREE. `.tabs` is position:FIXED at the header's
 *     height, five sub-tab bars are sticky below that, and the
 *     containers reserve space for the tab row. All three read
 *     `--gf-header-h`, so that number has to be TRUE -- and it is only
 *     true because row 1 ellipsises and row 2 scrolls sideways instead
 *     of wrapping. Let `.header-actions` wrap and the header grows to
 *     whatever it likes, slides under the tab bar, and takes the
 *     content padding with it.
 *
 *  4. A STALE `?v=` IS AN INERT FIX. This repo's standing one. A CSS
 *     change is not live until every page's cache-buster moves, and a
 *     returning browser -- which is every browser that has a problem
 *     worth reporting -- keeps the old copy.
 *
 * There is no browser here and jsdom has no layout engine, so nothing
 * below measures rendering: it pins declarations, their ORDER in the
 * file, and the cache-busters. The measurements are in the session log.
 *
 *   node tests/js/the_header_fits_the_phone.js
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');
const decomment = (s) => s.replace(/\/\*[\s\S]*?\*\//g, '');

const SHARED = read('app/static/css/gigsfill.css');
const MODERN = read('app/static/css/gigsfill-modern.css');
const MOBILE = read('app/static/css/mobile.css');

let failed = 0, checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
const EXPECTED = 25;

/* Slice a balanced `@media (...) { ... }` block out of a sheet, by brace
   matching. A fixed window or a slice to the next `@media` would widen
   or truncate silently -- this tree's own documented trap. */
function mediaBlocks(src) {
  const out = [];
  const re = /@media\s*([^{]+)\{/g;
  let m;
  while ((m = re.exec(src))) {
    const open = m.index + m[0].length - 1;
    let depth = 0;
    for (let i = open; i < src.length; i++) {
      if (src[i] === '{') depth++;
      else if (src[i] === '}') {
        depth--;
        if (!depth) {
          out.push({ start: m.index, cond: m[1].trim(), body: src.slice(open + 1, i) });
          re.lastIndex = i + 1;
          break;
        }
      }
    }
  }
  return out;
}
/* Pick a block by what is INSIDE it. A lookahead on the `@media` line
   runs past the block's own closing brace, so it happily matches an
   earlier, unrelated block -- which it did, reporting the 768px block
   as the header fix. */
function headerWrapBlock(src) {
  return mediaBlocks(src).find((b) =>
    /\.header-inner\s*\{[^}]*flex-wrap:\s*wrap/.test(b.body)) || null;
}
function maxWidthOf(cond) {
  const m = /max-width:\s*(\d+)px/.exec(cond);
  return m ? Number(m[1]) : 0;
}

/* ── 1. the breakpoint reaches iPad portrait and landscape phones ────── */
{
  const blk = headerWrapBlock(decomment(SHARED));
  ok('gigsfill.css wraps .header-inner in a max-width block', !!blk);
  const bp = blk ? maxWidthOf(blk.cond) : 0;
  /* 844 = an iPhone in landscape; 820 = an iPad in portrait. Both
     overflowed, so a breakpoint at or below either leaves them broken. */
  ok('and the breakpoint clears an iPad in portrait (820) and a phone in landscape (844)',
     bp >= 844, 'breakpoint is ' + bp + 'px');
}

/* ── 2. it comes AFTER the base rule, or it does nothing ─────────────── */
{
  const src = decomment(SHARED);
  const base = src.search(/^\.app-header\s*\{/m);
  const blk  = headerWrapBlock(src);
  ok('the base .app-header rule is found', base >= 0, String(base));
  ok('the responsive block is found', !!blk);
  ok('and the responsive block comes AFTER it -- equal specificity, later wins',
     blk && base >= 0 && blk.start > base,
     blk ? 'base@' + base + ' override@' + blk.start : '-');
}

/* ── 3. two rows, never three ────────────────────────────────────────── */
{
  const blk = headerWrapBlock(decomment(SHARED));
  const body = blk ? blk.body : '';
  const actions = /\.header-actions\s*\{([^}]*)\}/.exec(body);
  ok('.header-actions is in the responsive block', !!actions);
  ok('and it does NOT wrap -- wrapping is what makes a third row',
     actions && /flex-wrap:\s*nowrap/.test(actions[1]),
     actions ? actions[1].replace(/\s+/g, ' ').trim().slice(0, 70) : '-');
  ok('so it scrolls sideways instead',
     actions && /overflow-x:\s*auto/.test(actions[1]));
  const nameSpan = /\.logo\s*>\s*span\s*\{([^}]*)\}/.exec(body);
  ok('the venue name ellipsises rather than wrapping',
     nameSpan && /text-overflow:\s*ellipsis/.test(nameSpan[1]) &&
     /white-space:\s*nowrap/.test(nameSpan[1]));
  /* Without `min-width: 0` a flex item refuses to shrink below its
     content, the ellipsis never engages, and the row overflows exactly
     as it did before the fix. */
  const logo = /\.logo\s*\{([^}]*)\}/.exec(body);
  ok('and .logo can actually shrink (min-width: 0)',
     logo && /min-width:\s*0/.test(logo[1]),
     logo ? logo[1].replace(/\s+/g, ' ').trim().slice(0, 60) : '-');
}

/* ── 4. the three dependent numbers are DERIVED, not rewritten ───────── */
{
  const blk = headerWrapBlock(decomment(SHARED));
  const body = blk ? blk.body : '';
  ok('the block declares --gf-header-h', /--gf-header-h\s*:/.test(body));
  ok('and --gf-tabs-h, so the short-screen arm needs no third number',
     /--gf-tabs-h\s*:/.test(body));
  ok('.tabs reads the variable rather than a literal',
     /\.tabs\s*\{[^}]*top:\s*var\(--gf-header-h\)/.test(body));
  ok('the sub-tab bars read it too',
     /\.ma-subtabs\s*\{[^}]*top:\s*calc\(\s*var\(--gf-header-h\)/.test(body));
  /* The container reserves the TAB row only: `.app-header` is sticky,
     so it stays in flow and the container already starts below it. The
     first version added the header's height on top and pushed the
     calendar 100px down the page. */
  ok('and the container reserves the TAB row only, not the header twice',
     /padding-top:\s*calc\(\s*var\(--gf-tabs-h\)\s*\+/.test(body),
     /padding-top:[^;]*/.exec(body) ? /padding-top:[^;]*/.exec(body)[0] : '-');
  ok('no literal 60px or 110px survives in the block -- those are the numbers it replaces',
     !/\b(?:60|110)px\b/.test(body),
     (body.match(/\b(?:60|110)px\b/g) || []).join(',') || '-');
}

/* ── 5. the other sheet, for the two pages that use it ───────────────── */
{
  const blk = headerWrapBlock(decomment(MODERN));
  ok('gigsfill-modern.css wraps its header too', !!blk);
  ok('and its .header-actions does not wrap either',
     blk && /\.header-actions\s*\{[^}]*flex-wrap:\s*nowrap/.test(blk.body));
  /* notifications-all and preferred-invite are the only two pages on
     this sheet, and NEITHER has a `.tabs` bar -- which is why this
     block carries no chrome arithmetic. If one ever gains tabs, that
     stops being true. */
  const onModern = fs.readdirSync(path.join(ROOT, 'app'))
    .filter((f) => f.endsWith('.html'))
    .filter((f) => /css\/gigsfill-modern\.css/.test(read('app/' + f)));
  ok('no page on that sheet has a .tabs bar, so it needs no header-height math',
     onModern.every((f) => !/class="tabs"/.test(read('app/' + f))),
     onModern.join(','));
}

/* ── 6. the badge stopped SHOUTING ───────────────────────────────────── */
{
  /* `.logo`'s `letter-spacing: 0.25em` was written for a TEXT wordmark.
     Every header is an <img> now, so it only reaches the spans JS
     injects beside it -- and the free-trial badge, which never reset it
     by hand, rendered "F r e e   T r i a l" at every width. */
  ok('.logo > span resets letter-spacing, so the trial badge reads normally',
     /\.logo\s*>\s*span\s*\{[^}]*letter-spacing:\s*normal/.test(decomment(SHARED)));
  const logos = fs.readdirSync(path.join(ROOT, 'app'))
    .filter((f) => f.endsWith('.html'))
    .filter((f) => /class="logo"/.test(read('app/' + f)));
  ok('and every .logo really is an image, so nothing wanted that spacing',
     logos.length > 0 && logos.every((f) => {
       const m = /<div class="logo"[^>]*>([\s\S]{0,400}?)<\/div>/.exec(read('app/' + f));
       return !m || /<img|<a|<picture|<svg/i.test(m[1]);
     }), logos.length + ' pages');
}

/* ── 7. the component overflows, and a PRESENCE half ─────────────────── */
{
  const m = decomment(MOBILE);
  for (const [what, re] of [
    ['the Team Members grid stops being seven columns',
     /\.entity-item\s*>\s*div\[style\*="grid-template-columns"\]\s*\{[^}]*grid-template-columns:[^;]*!important/],
    ['Recent Emails stacks',
     /\.history-item\s*\{[^}]*grid-template-columns:[^;]*!important/],
    ['the Find Venues filter rows stack',
     /\.vd-card\s*>\s*div\[style\*="grid-template-columns"\]\s*\{[^}]*grid-template-columns:\s*1fr\s*!important/],
    ['a URL breaks mid-token, which `break-word` cannot do',
     /overflow-wrap:\s*anywhere/],
    /* The sub-tab bars scroll sideways like `.tabs` already does: My
       Artists is three of them and the last sat 6px past the edge at
       390px. `overflow-y: hidden` goes with it -- with `overflow-x` set
       to anything but `visible`, a `visible` `overflow-y` computes to
       `auto` and the bar grows a stray vertical scrollbar. */
    ['the sub-tab bars scroll sideways',
     /\.ma-subtabs\s*\{[^}]*overflow-x:\s*auto[^}]*overflow-y:\s*hidden/],
  ]) ok('mobile.css: ' + what, re.test(m));
}

/* ── 8. a stale cache-buster is an inert fix ─────────────────────────── */
{
  const pages = fs.readdirSync(path.join(ROOT, 'app')).filter((f) => f.endsWith('.html'));
  for (const sheet of ['gigsfill.css', 'mobile.css', 'gigsfill-modern.css']) {
    const vs = new Set();
    for (const f of pages) {
      const re = new RegExp('css/' + sheet.replace('.', '\\.') + '\\?v=(\\d+)', 'g');
      let m; const src = read('app/' + f);
      while ((m = re.exec(src))) vs.add(m[1]);
    }
    ok(sheet + ' carries ONE ?v= across every page that loads it',
       vs.size <= 1, '[' + [...vs].join(', ') + ']');
  }
}

if (checks < EXPECTED) {
  console.log('\nONLY ' + checks + ' of ' + EXPECTED + ' checks ran');
  process.exitCode = 1;
} else if (failed) {
  console.log('\n' + failed + ' FAILED of ' + checks);
  process.exitCode = 1;
} else {
  console.log('\nALL PASS (' + checks + ')');
}
