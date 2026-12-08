/* The user menu is clipped by the header row it lives in, unless it is
 * FIXED and placed from a measured origin.
 *
 * 2026-12-08, the owner, on an iPhone: *"clicking on name in upper
 * right corner pulldown, the pulldown is not on top so it is hidden
 * under the tabs below it"*.
 *
 * ── WHAT IT ACTUALLY WAS ────────────────────────────────────────────
 * Not stacking. `.user-dropdown-menu` has carried `z-index: 9999` for
 * months, and it never needed even that: `.app-header` is a stacking
 * context at `z-index: 100` and `.tabs` is 90, so this menu has always
 * PAINTED above the tab bar.
 *
 * It was CLIPPING, and the cause was one day old. The 2026-12-07 header
 * wrap gave `.header-actions` `overflow-x: auto` at <=1024px, because a
 * sideways scroll on row 2 is the only thing holding the header to two
 * rows -- and `--gf-header-h` has to be a fact, since `.tabs`, five
 * sub-tab bars and every container's padding are derived from it. But
 * `overflow-x: auto` beside an `overflow-y: visible` makes the VISIBLE
 * axis compute to `auto` as well (the same clause `mobile.css` already
 * names, where `.ma-subtabs` sets `overflow-y: hidden` on purpose), so
 * that row became a scroll container on BOTH axes. A scroll container
 * clips every descendant whose containing block is inside it, and this
 * menu hangs entirely BELOW the row -- so at every width a phone or an
 * iPad in portrait has, the whole menu was clipped away. Not merely
 * dimmed: the only way to it was to drag the header row itself upward,
 * and `scrollbar-width: none` three rules up means nothing says so.
 * Sign Out is in that menu.
 *
 * The fix is `position: fixed`, which an ancestor's overflow does not
 * clip, because that ancestor is not in a fixed box's containing-block
 * chain.
 *
 * ── WHY THE ORIGIN IS MEASURED, WHICH IS THE HALF WORTH PINNING ─────
 * A fixed box's containing block is usually the viewport -- but not
 * always, and not here. This file ships on NINE pages and they do not
 * share a base stylesheet. Eight load `gigsfill.css`.
 * `notifications-all.html` loads `gigsfill-modern.css` instead, whose
 * `.app-header` carries `backdrop-filter: blur(20px)`, and a
 * `backdrop-filter` makes that element the containing block for its
 * fixed-position descendants. So `top: 0` means the viewport's top edge
 * on eight pages and the header's on the ninth.
 *
 * `positionUserDropdownMenu` therefore parks the menu at its containing
 * block's 0,0, reads back where that landed, and offsets by the
 * difference. The two cases below are the whole point of this file: the
 * naive version -- write `rect.bottom + 4` straight into `style.top` --
 * passes the eight-page case and puts the menu a header's height too
 * low on the ninth. That is the mutation this suite exists to catch,
 * and it is invisible to any check that only reads the stylesheet.
 *
 * ── WHAT THIS CANNOT TELL YOU ───────────────────────────────────────
 * jsdom has no layout engine, so every rect here is a STUB and nothing
 * below measures rendering. What it measures is the arithmetic done on
 * top of the rects, which is where the per-page bug would live. The
 * clip itself is a CSS fact, pinned as a declaration; Chromium would
 * not start in this environment on the day of the fix, so the rendering
 * was reasoned from the overflow spec rather than screenshotted.
 *
 *   node tests/js/the_user_menu_escapes_the_header_scroller.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');
const SRC = read('app/static/js/user-dropdown.js');
const SHARED = read('app/static/css/gigsfill.css');
/* The CSS lives inside a template literal in the JS, and its comments
   are `/ * ... * /` blocks. Strip them, or the prose explaining the fix
   satisfies every check about the fix. This tree's standing trap. */
const decomment = (s) => s.replace(/\/\*[\s\S]*?\*\//g, '');

let failed = 0, checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
const EXPECTED = 24;

/* ── 1. the menu is FIXED, not absolute ──────────────────────────────── */
{
  const css = decomment(SRC);
  const rule = /\.user-dropdown-menu\s*\{([^}]*)\}/.exec(css);
  ok('the .user-dropdown-menu rule is found', !!rule);
  const body = rule ? rule[1] : '';
  ok('it is position: fixed -- an absolute box is clipped by the scrolling header row',
     /position:\s*fixed/.test(body),
     (/position:\s*\w+/.exec(body) || ['-'])[0]);
  ok('and it no longer leans on top: 100% / right: 0, which only make sense inside the row',
     !/top:\s*calc\(100%/.test(body) && !/right:\s*0/.test(body));
}

/* ── 2. the cause is still there, so the fix is still needed ─────────── */
{
  /* If somebody ever lets `.header-actions` wrap instead of scroll, the
     header's height stops being a fact and three other rules break --
     so this is pinned in `the_header_fits_the_phone.js` as a rule of
     its own. It is re-read here only so that THIS file states its own
     premise rather than assuming it. */
  const m = /@media\s*\(max-width:\s*1024px\)\s*\{[\s\S]*?\.header-actions\s*\{([^}]*)\}/
    .exec(decomment(SHARED));
  ok('.header-actions still scrolls sideways below 1024, which is what clips',
     m && /overflow-x:\s*auto/.test(m[1]));
  /* Only the TOP of the badge was lost: overflow past the inline END of
     a scroll container is scrollable, overflow past the top never is. */
  ok('and the unread badge stops straddling that row top edge',
     /\.header-actions\s+\.msg-unread-badge\s*\{[^}]*top:\s*0\s*!important/
       .test(decomment(SHARED)));
}

/* ── 2b. nothing may re-introduce a `right` on this menu ─────────────── */
{
  /* `left` (set inline by the positioner) + a non-auto `width` + a
     `right` is OVER-CONSTRAINED, and the LTR tie-break discards
     `right` -- so such a rule places the menu correctly by accident and
     would move it the moment the width changed. `mobile.css` carried
     `right: 0 !important` from the absolute days until 2026-12-08. */
  const sheets = ['app/static/css/gigsfill.css', 'app/static/css/mobile.css',
                  'app/static/css/gigsfill-modern.css'];
  const offenders = [];
  for (const f of sheets) {
    const css = decomment(read(f));
    const re = /\.user-dropdown-menu[^{}]*\{([^}]*)\}/g;
    let m;
    while ((m = re.exec(css))) if (/(?:^|;)\s*right\s*:/.test(m[1])) offenders.push(f);
  }
  ok('no stylesheet sets `right` on .user-dropdown-menu any more',
     offenders.length === 0, offenders.join(',') || '-');
  ok('and the positioner states right: auto itself, so a new one cannot over-constrain',
     /menu\.style\.right\s*=\s*['"]auto['"]/.test(SRC));
}

/* ── 3. the open path actually places it ─────────────────────────────── */
{
  const src = decomment(SRC);
  const toggle = /function toggleUserDropdown\s*\([^)]*\)\s*\{([\s\S]*?)\n\}/.exec(src);
  ok('toggleUserDropdown is found', !!toggle);
  ok('and it positions the menu when it OPENS -- a fixed box placed by nobody sits at 0,0',
     toggle && /positionUserDropdownMenu\s*\(/.test(toggle[1]));
  ok('and it re-places it while open, since a fixed box does not follow its trigger',
     /window\.addEventListener\(\s*['"]scroll['"]/.test(src) &&
     /window\.addEventListener\(\s*['"]resize['"]/.test(src));
  /* The trigger sits INSIDE the element that scrolls, and a scroll
     there does not bubble to window. */
  ok('the scroll listener is on the CAPTURE phase, or a scroll of the header row is unheard',
     /addEventListener\(\s*['"]scroll['"][\s\S]{0,80}capture:\s*true/.test(src));
}

/* ── 4. the arithmetic, against both containing blocks ───────────────── */
function place({ originX = 0, originY = 0, triggerRight = 360, triggerBottom = 100,
                 menuW = 300, innerWidth = 390, innerHeight = 844 } = {}) {
  const dom = new JSDOM(`<!doctype html><html><body>
    <header class="app-header"><div class="header-inner">
      <div class="header-actions"><div class="user-dropdown">
        <button class="user-dropdown-trigger"><span class="user-name">Jeff</span></button>
        <div class="user-dropdown-menu"><a href="#">Sign Out</a></div>
      </div></div>
    </div></header></body></html>`, { runScripts: 'outside-only' });
  const { window } = dom;
  window.fetch = () => new Promise(() => {});          // the file's init must not run
  Object.defineProperty(window, 'innerWidth', { value: innerWidth, configurable: true });
  Object.defineProperty(window, 'innerHeight', { value: innerHeight, configurable: true });
  window.eval(SRC);

  const dd = window.document.querySelector('.user-dropdown');
  const trigger = dd.querySelector('.user-dropdown-trigger');
  const menu = dd.querySelector('.user-dropdown-menu');

  trigger.getBoundingClientRect = () => ({
    top: triggerBottom - 30, bottom: triggerBottom,
    left: triggerRight - 90, right: triggerRight, width: 90, height: 30 });

  /* The menu reports its position the way a real browser would: its own
     `top`/`left` are offsets INSIDE its containing block, whose 0,0 sits
     at (originX, originY) in viewport coordinates. originY = 0 models
     the eight pages whose containing block is the viewport; originY = 60
     models notifications-all, where `.app-header`'s backdrop-filter is
     the containing block. */
  menu.getBoundingClientRect = () => {
    const t = parseFloat(menu.style.top) || 0;
    const l = parseFloat(menu.style.left) || 0;
    return { top: originY + t, left: originX + l, width: menuW, height: 320,
             right: originX + l + menuW, bottom: originY + t + 320 };
  };

  window.toggleUserDropdown({ stopPropagation() {}, target: trigger });

  return {
    open: dd.classList.contains('open'),
    viewportTop: originY + parseFloat(menu.style.top),
    viewportLeft: originX + parseFloat(menu.style.left),
    maxHeight: parseFloat(menu.style.maxHeight),
    styleTop: parseFloat(menu.style.top),
    innerHeight,
  };
}

{
  const viewportCB = place({ originY: 0 });
  ok('the menu opens', viewportCB.open);
  ok('it lands 4px under the trigger when the containing block IS the viewport',
     viewportCB.viewportTop === 104, 'viewport y = ' + viewportCB.viewportTop);
  ok('and its right edge meets the trigger\u2019s',
     viewportCB.viewportLeft + 300 === 360, 'viewport x = ' + viewportCB.viewportLeft);

  /* THE CASE THAT CATCHES THE NAIVE FIX. Same trigger, same intended
     place on screen -- but the browser is measuring `top` from the
     header's top edge, 60px down. A version that writes `rect.bottom +
     4` straight into `style.top` lands at 164 instead of 104. */
  const headerCB = place({ originY: 60 });
  ok('it lands in the SAME place on screen when the header is the containing block',
     headerCB.viewportTop === 104, 'viewport y = ' + headerCB.viewportTop);
  ok('and it got there by writing a SMALLER offset, not the same one',
     headerCB.styleTop === 44 && headerCB.styleTop !== 104,
     'style.top = ' + headerCB.styleTop + 'px');
  ok('the horizontal origin is corrected too',
     place({ originX: 25, originY: 60 }).viewportLeft + 300 === 360);
}

/* ── 5. it stays on screen ───────────────────────────────────────────── */
{
  /* The trigger lives in a row that scrolls sideways, so its right edge
     is not necessarily on screen at all. */
  const offRight = place({ triggerRight: 900, innerWidth: 390 });
  ok('a trigger scrolled off the right does not take the menu with it',
     offRight.viewportLeft + 300 <= 390, 'right edge at ' + (offRight.viewportLeft + 300));
  const narrow = place({ triggerRight: 120, menuW: 300, innerWidth: 390 });
  ok('and a trigger near the left edge does not push the menu off it',
     narrow.viewportLeft >= 0, 'left edge at ' + narrow.viewportLeft);

  /* 78vh measured from BELOW an 86px header runs off the bottom of a
     landscape phone, and the menu's own overflow-y then has nothing to
     scroll inside. */
  const landscape = place({ triggerBottom: 86, innerHeight: 390 });
  ok('the menu is capped to the room actually below the trigger',
     landscape.maxHeight > 0 && landscape.maxHeight <= 390 - 90,
     'maxHeight = ' + landscape.maxHeight + 'px of ' + (390 - 90));
  ok('but never to nothing, however short the screen',
     place({ triggerBottom: 380, innerHeight: 390 }).maxHeight >= 160);
}

/* ── 6. a stale cache-buster is an inert fix ─────────────────────────── */
{
  /* The stylesheet half of this change is INSIDE the JS file, so the two
     halves can never skew -- but the file still has to reach the browser,
     and a returning browser is every browser with a problem worth
     reporting. */
  const pages = fs.readdirSync(path.join(ROOT, 'app')).filter((f) => f.endsWith('.html'));
  const vs = new Set(); let carriers = 0, bare = [];
  for (const f of pages) {
    const src = read('app/' + f);
    if (!/js\/user-dropdown\.js/.test(src)) continue;
    carriers++;
    const m = /js\/user-dropdown\.js\?v=(\d+)/.exec(src);
    if (m) vs.add(m[1]); else bare.push(f);
  }
  ok('every page loading the dropdown is found', carriers >= 9, carriers + ' pages');
  ok('and none of them loads it without a ?v= at all', bare.length === 0, bare.join(',') || '-');
  ok('and they all agree on it, so no page serves a stale copy',
     vs.size === 1, '[' + [...vs].join(', ') + ']');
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
