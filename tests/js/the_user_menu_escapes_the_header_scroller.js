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
const EXPECTED = 50;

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
                 menuW = 300, innerWidth = 390, innerHeight = 844,
                 visualHeight = null } = {}) {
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
  if (visualHeight !== null) {
    Object.defineProperty(window, 'visualViewport', {
      configurable: true,
      value: { height: visualHeight, addEventListener() {}, removeEventListener() {} },
    });
  }
  window.eval(SRC);

  const dd = window.document.querySelector('.user-dropdown');
  const trigger = dd.querySelector('.user-dropdown-trigger');
  const menu = dd.querySelector('.user-dropdown-menu');
  /* Mirror the portal `initUserDropdown` performs. Without it the menu
     is still a descendant of `.user-dropdown`, `dropdown.contains(item)`
     is true, and the click-away check below passes without ever
     exercising the predicate the portal made necessary -- the same
     vacuous shape this file already corrected once. */
  window.document.body.appendChild(menu);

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

  const read = () => ({
    open: dd.classList.contains('open'),
    viewportTop: originY + parseFloat(menu.style.top),
    viewportLeft: originX + parseFloat(menu.style.left),
    maxHeight: parseFloat(menu.style.maxHeight),
    styleTop: parseFloat(menu.style.top),
    innerHeight,
  });
  return Object.assign(read(), { window, dd, trigger, menu, read,
                                 retarget: (right, bottom) => {
    triggerRight = right; triggerBottom = bottom;
  } });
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

/* ── 5b. POSITION MUST NOT BE ANIMATED ───────────────────────────────── */
{
  /* This is the bug the first version of the fix shipped with, and it is
     the reason the owner came back the same day with *"i cant see full
     pulldown menu"*. The rule carried `transition: all 0.2s ease` from
     long before any of this -- harmless while `top`/`left` came from
     the stylesheet, fatal once JS writes them: the positioner parks the
     menu at its containing block's 0,0 and READS THE RECT BACK to learn
     where that origin is, and mid-transition `getBoundingClientRect`
     reports where the box currently IS, not where it was just sent. So
     the origin came back overstated by the previous offset and every
     open after the first put the menu at roughly the containing
     block's corner, behind the header with most of it off screen. The
     FIRST open looked perfect, because there was no previous offset to
     animate away from -- which is why hand-testing it once passed.

     jsdom runs no transitions, so NOTHING here can reproduce that
     behaviorally. Both halves are pinned as source facts instead. */
  const css = decomment(SRC);
  const rule = /\.user-dropdown-menu\s*\{([^}]*)\}/.exec(css);
  const body = rule ? rule[1] : '';
  const tr = /transition:\s*([^;]*)/.exec(body);
  ok('the menu declares a transition', !!tr, tr ? tr[1].trim() : '-');
  ok('and it is NOT `all` -- that animates the top/left JS writes',
     tr && !/\ball\b/.test(tr[1]), tr ? tr[1].trim() : '-');
  ok('and it names neither top nor left',
     tr && !/\btop\b/.test(tr[1]) && !/\bleft\b/.test(tr[1]), tr ? tr[1].trim() : '-');
  /* Belt and braces: even if somebody puts `all` back, the measurement
     itself must not be read through a running transition. */
  ok('the positioner suppresses transitions across the measurement',
     /menu\.style\.transition\s*=\s*['"]none['"]/.test(SRC) &&
     /menu\.style\.transition\s*=\s*wasTransition/.test(SRC));
}

/* ── 5c. the height follows what is VISIBLE, not the layout viewport ─── */
{
  /* iOS Safari's `innerHeight` is the LAYOUT viewport and includes the
     strip behind the collapsible bottom toolbar. Capping to it puts the
     end of a long menu under that toolbar -- and the end of this menu
     is Sign Out. */
  const r = place({ innerHeight: 844, visualHeight: 500, triggerBottom: 100 });
  ok('the cap uses visualViewport.height when the browser has one',
     r.maxHeight === 500 - 104 - 6, 'maxHeight = ' + r.maxHeight);
  const noVV = place({ innerHeight: 844, triggerBottom: 100 });
  ok('and falls back to innerHeight where it does not',
     noVV.maxHeight === 844 - 104 - 6, 'maxHeight = ' + noVV.maxHeight);
}

/* ── 5d. a scroll INSIDE the menu is not the menu moving ─────────────── */
{
  /* The menu is a scroll container itself, so a finger dragging through
     a long list fires scroll every frame. Re-placing it then means
     parking it at 0,0 and back, under the finger, on the one surface
     where that is most likely to be felt. */
  const r = place({ triggerBottom: 100 });
  const before = r.read().viewportTop;
  r.retarget(360, 300);                      // the trigger "moves"

  const inner = new r.window.Event('scroll', { bubbles: false });
  Object.defineProperty(inner, 'target', { value: r.menu, configurable: true });
  r.window.dispatchEvent(inner);
  ok('a scroll whose target is inside the menu does not re-place it',
     r.read().viewportTop === before, 'stayed at ' + r.read().viewportTop);

  const outer = new r.window.Event('scroll', { bubbles: false });
  Object.defineProperty(outer, 'target', { value: r.window.document, configurable: true });
  r.window.dispatchEvent(outer);
  ok('but a scroll from anywhere else does -- a fixed box does not follow its trigger',
     r.read().viewportTop === 304, 'moved to ' + r.read().viewportTop);
}

/* Slice the REAL click-away registration out of the source and run it.
   It lives inside `initUserDropdown`, which this harness never reaches
   (it awaits `/api/me`), and without it BOTH checks below pass for the
   worst possible reason: no close handler exists, so nothing can close
   the menu and "a selection does not close it" is vacuous. That is how
   the first draft of this section reported a pass. Sliced by brace
   matching, never a fixed window, so a change to the predicate is
   actually caught. */
function clickAwayRegistration() {
  const key = 'if (!window._userDropdownClickHandlerAdded) {';
  const i = SRC.indexOf(key);
  if (i < 0) return null;
  let depth = 0;
  for (let j = i + key.length - 1; j < SRC.length; j++) {
    if (SRC[j] === '{') depth++;
    else if (SRC[j] === '}' && --depth === 0) return SRC.slice(i, j + 1);
  }
  return null;
}

/* ── 5e. the selections are clickable ────────────────────────────────── */
{
  /* The click-away handler is on `document` and asks whether the click
     was outside `.user-dropdown`. The menu is still a DOM child of it,
     so a tap on a row must not read as "outside" -- if it did, every
     selection would close the menu and cancel its own navigation,
     which is this tree's dead-button signature. */
  const r = place();
  const reg = clickAwayRegistration();
  ok('the real click-away registration is found in the source', !!reg);
  r.window.eval(reg);

  const item = r.menu.querySelector('a');
  const ev = new r.window.MouseEvent('click', { bubbles: true, cancelable: true });
  item.dispatchEvent(ev);
  ok('a click on a selection is not swallowed', !ev.defaultPrevented);
  ok('and it does not close the menu out from under its own navigation',
     r.dd.classList.contains('open'));

  const away = new r.window.MouseEvent('click', { bubbles: true, cancelable: true });
  r.window.document.body.dispatchEvent(away);
  ok('while a click outside still closes it', !r.dd.classList.contains('open'));
}

/* ── 5f. a finger can hit them ───────────────────────────────────────── */
{
  /* mobile.css's coarse-pointer block lists `.btn`, `button.tab` and the
     form fields; `.user-dropdown-trigger` is a bare <button> with
     neither class, and the rows are anchors. So none of this menu was
     covered, and every row was under 44px -- the submenu rows, which are
     the venue and band NAMES and so the things actually aimed at, were
     33. Pinned as ARITHMETIC off the declarations, not as literals. */
  const css = decomment(SRC);
  const coarse = /@media\s*\(pointer:\s*coarse\)\s*\{([\s\S]*?)\n    \}/.exec(css);
  ok('the dropdown has its own coarse-pointer block', !!coarse);
  const body = coarse ? coarse[1] : '';
  const rowHeight = (sel) => {
    const m = new RegExp(sel.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') +
                         '\\s*\\{([^}]*)\\}').exec(body);
    if (!m) return 0;
    const g = (prop) => {
      const v = new RegExp(prop + ':\\s*(\\d+(?:\\.\\d+)?)px').exec(m[1]);
      return v ? Number(v[1]) : 0;
    };
    return g('padding-top') + g('line-height') + g('padding-bottom');
  };
  ok('a menu row reaches 44px on a touch screen',
     rowHeight('.user-dropdown-menu a') >= 44,
     rowHeight('.user-dropdown-menu a') + 'px');
  ok('and so does a SUBMENU row, which is the name you aim at',
     rowHeight('.user-dropdown-menu .gf-dd-sub a') >= 44,
     rowHeight('.user-dropdown-menu .gf-dd-sub a') + 'px');
  ok('the trigger too', /\.user-dropdown-trigger\s*\{[^}]*min-height:\s*44px/.test(body));
  /* The caret only EXPANDS a section; hitting it by accident instead of
     the label navigates away. It stretches to the row already, so it
     needs WIDTH. */
  ok('and the expand caret is 44 wide, since it stretches to the row already',
     /\.gf-dd-caret\s*\{[^}]*min-width:\s*44px/.test(body));
  /* `display: flex` + `align-items: center` is the obvious way to
     centre these and it would silently drop the ellipsis three rules
     above depend on: `text-overflow` applies to a block container's
     inline content and does nothing on a flex container. */
  ok('the rows are NOT centred with flex, which would kill text-overflow',
     !/\.user-dropdown-menu a\s*\{[^}]*display:\s*flex/.test(body));
}

/* ── 5g. THE PORTAL, and the two-places-open-state it creates ────────── */
{
  /* Third report of the same morning: *"the arrow changed but i cant
     see the menu options at all"*. `position: fixed` escapes an
     ancestor's overflow clip -- EXCEPT inside a legacy iOS accelerated
     scroller, which is what `-webkit-overflow-scrolling: touch` on
     `.header-actions` makes it. So the menu was placed perfectly,
     painted, and clipped to a 50px row.
     `initUserDropdown` therefore MOVES the menu to document.body, which
     does not depend on how any engine treats fixed-inside-a-scroller.

     That splits the open state in two: `.open` on the dropdown drives
     the ARROW, `.open` on the menu drives the MENU. Getting only the
     first is precisely the reported symptom, and a mutation doing
     exactly that survived this suite's first draft. */
  const css = decomment(SRC);
  ok('the visible state is a class ON THE MENU, not a descendant selector',
     /\.user-dropdown-menu\.open\s*\{/.test(css) &&
     !/\.user-dropdown\.open\s+\.user-dropdown-menu\s*\{/.test(css));
  ok('init parents the menu to document.body',
     /document\.body\.appendChild\(\s*_portalMenu\s*\)/.test(SRC));
  /* A menu left in body by a previous init is no longer inside the
     dropdown, so removing the dropdown would not take it with it -- and
     then two menus answer `querySelector`. */
  ok('and a stray menu from an earlier init is cleared first',
     /body\s*>\s*\.user-dropdown-menu/.test(SRC));

  const r = place();
  ok('opening turns the arrow', r.dd.classList.contains('open'));
  ok('AND makes the menu itself visible -- the arrow alone is the bug reported',
     r.menu.classList.contains('open'));
  ok('the menu really did leave the dropdown, so this is the shipped arrangement',
     !r.dd.contains(r.menu) && r.menu.parentElement === r.window.document.body);

  /* Four menu items (Help, Send Feedback, Recommend, Invite Artists)
     used to close this by clearing the dropdown's class by hand. After
     the portal that turns the arrow back and leaves the menu on screen,
     so they all go through one closer. */
  ok('there is ONE closer and no hand-rolled dropdown-only close left',
     /function closeUserDropdown\s*\(/.test(SRC) &&
     !/querySelector\('\.user-dropdown'\)\?\.classList\.remove\('open'\)/.test(SRC));
  r.window.eval('closeUserDropdown()');
  ok('and it clears BOTH halves',
     !r.dd.classList.contains('open') && !r.menu.classList.contains('open'));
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
