/**
 * The banner a hidden venue sees, and the prefill that decides it.
 *
 * 2026-11-23, the owner: *"if Hiden, we need a banner at the top header
 * letting them kmow."*
 *
 * The prefill is the part worth driving. The venue payload's `is_live`
 * is absent on a row written before the column existed and `null` where
 * the column was added without a value, and BOTH have to read as live --
 * otherwise a venue that is perfectly visible opens its page to a banner
 * saying nobody can find it. `undefined` is also what the field looks
 * like when the API has not been restarted after the column shipped,
 * which is the standing deploy trap in this repo.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const INIT = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-create-gigs-init.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
let crashed = null;
process.on('uncaughtException', (e) => { crashed = e; process.exitCode = 1; });
process.on('exit', () => {
  if (crashed) {
    console.log('\nCRASHED after ' + failures + ' recorded failure(s): '
                + (crashed && crashed.stack || crashed));
    process.exitCode = 1;
    return;
  }
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else console.log('\nALL PASS');
});

/* Brace-matched slice, CLAUDE.md's standing rule. */
function jsFn(src, name) {
  /* `async` allowed: `saveVenueIsLive` is one, and the first draft of
     this slice silently failed to find it. */
  const m = new RegExp('\\n(?:async )?function ' + name + '\\s*\\(').exec(src);
  if (!m) throw new Error('not found at top level: ' + name);
  const at = m.index;
  let i = src.indexOf('{', at), depth = 0;
  for (let j = i; j < src.length; j++) {
    if (src[j] === '{') depth++;
    else if (src[j] === '}') { depth--; if (depth === 0) return src.slice(at, j + 1); }
  }
  throw new Error('unbalanced braces in ' + name);
}

const dom = new JSDOM(`<!doctype html><html><body>
  <div id="venueHiddenBanner" hidden></div>
</body></html>`, { runScripts: 'outside-only' });
const w = dom.window;

console.log('\n── the painter ──');
{
  /* Top-level, verified by slicing it as such: a column-0 function that
     is actually nested is invisible to the eye and fatal to an inline
     handler (2026-11-23, the two dead invite buttons). */
  w.eval(jsFn(INIT, '_paintHiddenBanner') + '\nwindow.paint = _paintHiddenBanner;');
  const banner = () => w.document.getElementById('venueHiddenBanner');
  w.paint(false);
  check('a hidden venue sees the banner', banner().hidden === false);
  w.paint(true);
  check('a live venue does not', banner().hidden === true);
  w.paint(0);
  check('and 0 counts as hidden', banner().hidden === false);
}

console.log('\n── the prefill decides which, and errs towards live ──');
{
  /* The real expression, lifted from the prefill. */
  const m = /const _isLive = \(v\.is_live === undefined \|\| v\.is_live === null\)\s*\n?\s*\? true : !!Number\(v\.is_live\);/
    .exec(INIT);
  check('the prefill expression is still there to test',
        !!m, 'if it moved, update this slice rather than deleting the check');
  if (m) {
    w.eval('window.isLive = function (v) { ' + m[0] + ' return _isLive; };');
    const f = w.isLive;
    check('an absent field reads as LIVE', f({}) === true);
    check('a null field reads as LIVE', f({ is_live: null }) === true);
    check('1 is live', f({ is_live: 1 }) === true);
    check('"1" is live', f({ is_live: '1' }) === true);
    check('0 is hidden', f({ is_live: 0 }) === false);
    check('"0" is hidden', f({ is_live: '0' }) === false);
  }
}

console.log('\n── the switch puts itself back if the save fails ──');
{
  /* A checkbox left where the venue clicked would say "you are live"
     about a venue that is not -- the one thing this feature must never
     say. */
  const save = jsFn(INIT, 'saveVenueIsLive');
  check('a failed response reverts the checkbox',
        (save.match(/el\.checked = !el\.checked;/g) || []).length === 2,
        'expected the revert on both the !res.ok and the catch paths');
  check('and repaints the banner from the reverted value',
        (save.match(/_paintHiddenBanner\(el\.checked\)/g) || []).length >= 2);
  check('it posts the flag as a boolean',
        /JSON\.stringify\(\{ is_live: !!el\.checked \}\)/.test(save), save);
}

console.log('\n── it is painted from page load, not only from Settings ──');
{
  /* 2026-11-23, the owner: *"refreshing page the calendar page, banner
     goes away, then comes back when clicking other tabs, should always
     show no matter what."*

     It was painted only inside `loadVenueEmailNotifications`, which
     `switchTab` calls from ONE branch (`tabName === 'emailcenter'`). So a
     fresh load left it hidden and a venue learned it was invisible only
     by wandering into Settings. `_revealLineupTab` carries the same
     lesson three lines away, from 2026-11-20.

     Counted, because the defect is a MISSING call site and only
     something that counts them can see one missing. */
  const calls = (INIT.match(/_paintHiddenBanner\(/g) || []).length;
  check('painted from page load, the Settings load and the save',
        calls >= 5, '_paintHiddenBanner( appears ' + calls
        + ' times (1 declaration + call sites)');
  const load = jsFn(INIT, '_syncLineupTabOnLoad');
  check('the page-load sync paints it',
        /_paintHiddenBanner\(/.test(load), load.slice(0, 200));
  check('and reads the same absent-means-live rule there',
        /data\.is_live === undefined \|\| data\.is_live === null/.test(load));
  /* The load path must not be gated on the Settings flag, which is the
     thing that made it late in the first place. */
  check('the page-load sync is not gated on _emailNotifLoaded',
        !/_emailNotifLoaded/.test(load), load);
}

console.log('\n── and it is outside every tab panel ──');
{
  const HTML = fs.readFileSync(
    path.join(ROOT, 'app/venue-create-gigs.html'), 'utf8');
  const i = HTML.indexOf('id="venueHiddenBanner"');
  check('the banner is in the page', i > 0);
  /* It was first placed above the draft banner, which lives INSIDE
     #calendar-tab -- so it showed on one tab and nowhere else. A venue
     that is invisible to the platform needs telling on every tab. */
  const before = HTML.slice(0, i);
  const panels = before.match(/class="tab-content/g) || [];
  check('no tab panel has been opened before it', panels.length === 0,
        panels.length + ' tab-content panel(s) open above the banner');
  check('it sits above the tab strip',
        i < HTML.indexOf('<!-- Tabs -->'));
  check('and above the draft banner, which is inside the calendar tab',
        i < HTML.indexOf('id="venueDraftBanner"'));
  /* 2026-11-23: *"lets put the banner just under header so its visible
     no matter where the user goes."* Directly under `</header>` and
     OUTSIDE `.book-gigs-container`, so no tab, panel or container can
     take it off the screen. */
  check('it is directly under the header',
        i > HTML.indexOf('</header>'));
  check('and outside the page container',
        i < HTML.indexOf('class="book-gigs-container"'));
  /* Out there it inherits none of the container's padding, so it needs
     its own -- and its text needs the container's max-width or it runs
     the full window. */
  const blk = HTML.slice(i, HTML.indexOf('class="book-gigs-container"'));
  check('it carries its own side padding',
        /padding:\s*10px\s+max\(16px/.test(blk), blk.slice(0, 200));
  check('and keeps its text within the container width',
        /max-width:\s*var\(--container-max\)/.test(blk));

  /* ── and it joins the fixed stack rather than hiding under it ──
     2026-11-23: *"banner is now cut off under header...and tabs that
     have row of tabs under, banner is gone."* This page's top is three
     bars pulled OUT of flow -- sticky header at 0 (60px), fixed .tabs at
     60 (50px), fixed sub-tabs at 110 (38px) -- so an in-flow banner
     renders UNDERNEATH them. */
  const CSS = fs.readFileSync(
    path.join(ROOT, 'app/static/css/gigsfill.css'), 'utf8');
  check('the banner is fixed in that stack, above the tabs',
        /#venueHiddenBanner\s*\{[^}]*position:\s*fixed/.test(CSS)
        && /#venueHiddenBanner\s*\{[^}]*z-index:\s*95/.test(CSS));
  check('the tab bar is pushed down by its height',
        /body\.venue-hidden \.tabs\s*\{[^}]*top:\s*calc\(60px \+ var\(--hidden-banner-h\)\)/
          .test(CSS));
  check('and so is any sub-tab bar -- the "banner is gone" case',
        /body\.venue-hidden \.ec-subtabs[\s\S]{0,200}?top:\s*calc\(110px \+ var\(--hidden-banner-h\)\)/
          .test(CSS));
  check('and the content below clears it',
        /body\.venue-hidden \.book-gigs-container:has\(> \.tabs\)[\s\S]{0,120}?padding-top:\s*calc\(66px \+ var\(--hidden-banner-h\)\)/
          .test(CSS));
  check('the height defaults to 0 so every other page is untouched',
        /:root\s*\{\s*--hidden-banner-h:\s*0px;\s*\}/.test(CSS));

  /* MEASURED, not hardcoded: the copy wraps on a narrow window and a
     fixed number would clip it -- the same bug one breakpoint down.
     jsdom has no layout engine, so the mechanism is what is asserted
     here, never the geometry. */
  const paint = jsFn(INIT, '_paintHiddenBanner');
  check('the painter toggles the body class',
        /classList\.toggle\('venue-hidden', !isLive\)/.test(paint), paint);
  check('and sets the height from the real box',
        /b\.offsetHeight/.test(paint)
        && /setProperty\('--hidden-banner-h'/.test(paint));
  check('and it re-measures on resize, because the copy rewraps',
        /addEventListener\('resize'/.test(INIT)
        && /venue-hidden/.test(INIT.slice(INIT.indexOf("addEventListener('resize'"))));
  check('its markup is balanced',
        (blk.match(/<div/g) || []).length === (blk.match(/<\/div>/g) || []).length,
        (blk.match(/<div/g) || []).length + ' open vs '
        + (blk.match(/<\/div>/g) || []).length + ' close');
}

console.log('\n── nothing scrolls through it, and it leaves a gap ──');
{
  const CSS2 = fs.readFileSync(
    path.join(ROOT, 'app/static/css/gigsfill.css'), 'utf8');
  const blk = /#venueHiddenBanner\s*\{([^}]*)\}/.exec(CSS2);
  check('the banner rule is still findable', !!blk);
  if (blk) {
    /* 2026-11-23: *"the page scolling shows the page under the banner, we
       had it not showing under tabs etc."* A flat rgba tint is
       see-through; `.tabs` and `.app-header` both use a solid var(--bg)
       for exactly this reason. The amber stays a tint by riding as a
       background-IMAGE layer over an opaque background-COLOR. */
    check('it has an opaque background colour',
          /background-color:\s*var\(--bg\)/.test(blk[1]), blk[1]);
    check('and the amber is a layer over it, not the background itself',
          /background-image:\s*linear-gradient\(rgba\(251,191,36/.test(blk[1]));
    check('so no flat rgba background remains',
          !/background:\s*rgba\(/.test(blk[1]), blk[1]);
  }
  /* *"add just a little more space under the banner"* -- added to the one
     number all three shift rules read. */
  const paint2 = jsFn(INIT, '_paintHiddenBanner');
  check('the measured height carries a gap',
        /\(b\.offsetHeight \|\| 0\) \+ 10/.test(paint2), paint2);
  check('and a live venue still reports zero, not the gap',
        /isLive \? 0 :/.test(paint2));
}
