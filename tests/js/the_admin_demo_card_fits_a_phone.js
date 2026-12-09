/* The admin Demo Requests card is pressed with a finger, and every control
 * on it is a bare <button> or <a> with inline styles.
 *
 * 2026-12-09, the owner, viewing a SCHEDULED demo on an iPhone: *"admin
 * page for accepted demo looks bad"*, with the card's text pasted -- the
 * seven actions running together as one line, and the join links sitting
 * on the slot row beside a date that now carries two clocks.
 *
 * TWO FAULTS, and the first one I made myself the day before.
 *
 * 1. THE SLOT ROW COULD NOT BREAK. It is `display:flex` with no
 *    `flex-wrap`, and its right-hand group is `flex-shrink:0` holding two
 *    `white-space:nowrap` links plus the "Scheduled" marker. That fitted
 *    while the date read "Sat, Dec 12 - 12:00 PM"; since the dual-clock
 *    change it reads "Sat, Dec 12 - 12:00 PM CST (10:00 AM PST)", which
 *    is about 70% wider, and on a 390px screen the row can neither fit
 *    nor wrap. A longer string is a layout change.
 *
 * 2. SEVEN 26px BUTTONS SPACED BY `margin-right`. A margin cannot space
 *    ROWS, so the moment they wrapped the lines touched. The container is
 *    a `flex-wrap` row with a `gap` now, and the margins are gone rather
 *    than kept beside it -- `gap` plus a margin is double spacing on the
 *    first axis and still nothing on the second.
 *
 * `mobile.css`'s `(pointer: coarse)` block lists `.btn`, `button.tab` and
 * the form fields, and not one control here carries either -- so the
 * 44px rules are new, keyed on four classes this file adds, and every
 * property in them needs `!important` to beat an inline declaration.
 *
 * ── WHAT THIS CANNOT TELL YOU ─────────────────────────────────────────
 * There is no browser here and jsdom has no layout engine, so nothing
 * below measures a rendered pixel, a wrap, or a tap. It pins the
 * DECLARATIONS, the per-control CLASS (which is what makes the next
 * button somebody adds fail this suite rather than ship at 26px), and
 * the cache-busters, since a CSS fix behind a stale `?v=` is inert. A
 * green run here is not a screenshot.
 */

const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '../..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');
/* Strip comments first, always: the prose above the fix quotes the very
   patterns these checks search for, and this repo has shipped a sweep
   that matched its own explanation twice. */
const decssComment = (s) => s.replace(/\/\*[\s\S]*?\*\//g, ' ');
const dejsComment = (s) => s.split('\n')
  .map((l) => l.replace(/^\s*\/\/.*$/, ''))
  .join('\n');

const JS = dejsComment(read('app/static/js/admin-demos.js'));
const MOBILE = decssComment(read('app/static/css/mobile.css'));

const EXPECTED_CHECKS = 31;
let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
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

/* ── 0. the sweep can see its subject at all ─────────────────────────── */
ok('admin-demos.js is readable and holds the card renderer',
   /function _renderCard\(/.test(JS), JS.length + ' chars');
ok('mobile.css has a coarse-pointer block',
   /@media\s*\(pointer:\s*coarse\)/.test(MOBILE));

/* ── 1. the slot row may break ───────────────────────────────────────── */
{
  /* The row's own inline style, sliced from its opening tag rather than
     searched for loosely: `flex-wrap` appears elsewhere in this file. */
  const m = /ad-slot-row" style="([^"]*)"/.exec(JS);
  ok('the scheduled slot row is found by class', !!m);
  const st = m ? m[1] : '';
  ok('...and declares flex-wrap: wrap', /flex-wrap:\s*wrap/.test(st), st.slice(0, 60));
  ok('...and keeps a gap, which is the ROW gap once it wraps',
     /gap:\s*\d/.test(st), st);
}

/* ── 2. the action footer wraps, with a gap instead of margins ───────── */
{
  const m = /ad-row-actions" style="([\s\S]{0,400}?)">/.exec(JS);
  ok('the action footer is found by class', !!m);
  const st = m ? m[1].replace(/'\s*\+\s*\n?\s*'/g, '') : '';
  ok('...is a flex row', /display:\s*flex/.test(st), st.slice(0, 80));
  ok('...that wraps', /flex-wrap:\s*wrap/.test(st));
  ok('...with a gap', /gap:\s*\d/.test(st));
  /* `text-align:right` was the old spacing model's other half. It does
     nothing to flex children, so leaving it is only misleading -- but a
     reader who sees it will reach for `text-align` next time. */
  ok('...and no leftover text-align', !/text-align:\s*right/.test(st));
}
{
  /* The seven buttons must not re-grow a margin: that is what could not
     space the wrapped rows. Asked of the BUTTON style strings only -- the
     "#1" slot labels legitimately keep theirs. */
  const offenders = [];
  const re = /ad-act-btn[\s\S]{0,600}?<\/button>/g;
  let m;
  while ((m = re.exec(JS))) {
    if (/margin-(right|left|top|bottom):/.test(m[0])) offenders.push(m[0].slice(0, 70));
  }
  ok('no footer button spaces itself with a margin',
     offenders.length === 0, offenders.join(' | ') || '-');
}

/* ── 3. every control on the card carries a touch class ──────────────── */
{
  /* The sweep that matters: a new button added here without a class
     ships at 26px and nobody notices, which is how all seven got there.
     The outcome PILL is exempt and named, with its reason. */
  const EXEMPT = {
    _demosSetOutcome: 'a status pill, not a button: 1px padding by design, '
                    + 'and only on completed/no_show rows',
  };
  const handlers = [...JS.matchAll(/<button([^>]*?)onclick="window\.(_demos\w+)\(/g)];
  ok('the button sweep finds every control', handlers.length >= 9,
     handlers.length + ' buttons');
  const bare = [];
  for (const [, attrs, name] of handlers) {
    if (EXEMPT[name]) continue;
    if (!/class="ad-(act|accept)-btn"/.test(attrs)) bare.push(name);
  }
  ok('every pressable control carries a touch class',
     bare.length === 0, bare.join(',') || '-');
  ok('the exemption is still the pill only',
     handlers.some(([, , n]) => EXEMPT[n]),
     'if _demosSetOutcome is gone, drop the exemption');
  /* the two join links are <a>, so they are swept separately */
  ok('the join links carry their own class',
     /class="ad-join-btn'/.test(JS));
}

/* ── 3b. the Teams APP link is not offered where it cannot work ──────── */
{
  /* `msteams://` is a custom scheme, and iOS answers an unclaimed one
     with "Safari cannot open the page because the address is invalid".
     Nothing in a page can ask whether an app is installed, so the link
     is hidden on a finger -- the https link beside it is a universal
     link and reaches the app anyway. */
  ok('the app-scheme link is marked', /ad-join-app/.test(JS));
  /* Marked from its OWN argument, never from `solid`: hanging "hide on a
     phone" off a styling flag means restyling the browser button
     silently hides the one link that always works. */
  ok('...by an explicit isApp argument, not by the solid flag',
     /isApp \? ' ad-join-app'/.test(JS));
  ok('...and only the app link is given it',
     /btn\(appUrl,[^)]*,\s*true\)/.test(JS)
     && /btn\(url,[^)]*,\s*false\)/.test(JS));
  const i = MOBILE.search(/@media\s*\(pointer:\s*coarse\)/);
  let depth = 0, end = i;
  for (let k = MOBILE.indexOf('{', i); k < MOBILE.length; k++) {
    if (MOBILE[k] === '{') depth++;
    else if (MOBILE[k] === '}') { depth--; if (!depth) { end = k; break; } }
  }
  const blk = MOBILE.slice(i, end);
  ok('a finger does not see the app-scheme link',
     /\.ad-join-app[^{}]*\{[^}]*display:\s*none\s*!important/.test(blk));
  /* ...and the one that DOES work is never hidden with it. A rule
     naming `.ad-join-btn` would take both, which is the mutation that
     leaves a scheduled demo on a phone with no way in at all. */
  const hides = [...blk.matchAll(/([^{}]+)\{([^}]*display:\s*none[^}]*)\}/g)]
    .map((m) => m[1].trim());
  ok('...while the browser link survives',
     !hides.some((sel) => /\.ad-join-btn\b/.test(sel)
                          && !/\.ad-join-app/.test(sel)),
     hides.join(' | ') || '-');
}

/* ── 4. the rules exist, are 44px, and can beat an inline style ──────── */
{
  const i = MOBILE.search(/@media\s*\(pointer:\s*coarse\)/);
  /* Brace-matched, never a fixed window: the block is ~60 lines and a
     slice to the next `@media` would swallow the rule that follows it. */
  let depth = 0, end = i;
  for (let k = MOBILE.indexOf('{', i); k < MOBILE.length; k++) {
    if (MOBILE[k] === '{') depth++;
    else if (MOBILE[k] === '}') { depth--; if (!depth) { end = k; break; } }
  }
  const blk = MOBILE.slice(i, end);
  ok('the coarse block was sliced', blk.length > 200, blk.length + ' chars');
  for (const cls of ['ad-act-btn', 'ad-accept-btn', 'ad-join-btn']) {
    const re = new RegExp('\\.' + cls + '\\b');
    ok('.' + cls + ' has a coarse-pointer rule', re.test(blk));
  }
  /* Per RULE, not per block. Searching the whole block for
     `!important` passes while any ONE rule still has it -- a mutation
     dropping it from `.ad-act-btn` alone survived the first draft,
     borrowing the `.ad-join-btn` rule's. Same correction
     `test_modal_backdrop.py` made when one `closeAllModals` anywhere in
     a file passed every handler in it.

     `!important` here is specificity, not emphasis: the style being
     beaten is INLINE on the element, so a plain declaration loses every
     time. */
  const rules = [...blk.matchAll(/([^{}]+)\{([^}]*)\}/g)]
    .map((m) => ({ sel: m[1].trim(), body: m[2] }))
    .filter((r) => /\.ad-(act|accept|join)-btn/.test(r.sel));
  ok('the touch rules parse as rules', rules.length >= 2, rules.length + ' rules');
  const weak = [];
  let saw44 = false;
  for (const r of rules) {
    for (const m of r.body.matchAll(/(min-height|padding|font-size|line-height)\s*:\s*([^;]+);/g)) {
      if (!/!important/.test(m[2])) weak.push(r.sel.split(',')[0].trim() + ' ' + m[1]);
      if (m[1] === 'min-height' && /\b44px\b/.test(m[2])) saw44 = true;
    }
  }
  ok('every sizing declaration is !important', weak.length === 0,
     weak.join(' | ') || '-');
  ok('the touch rules are 44px', saw44);
  ok('the wrapped rows start at the left edge on a finger',
     /\.ad-row-actions[^{}]*\{[^}]*justify-content:\s*flex-start\s*!important/
       .test(blk));
}

/* ── 5. a stale cache-buster is an inert fix ──────────────────────────── */
{
  const pages = fs.readdirSync(path.join(ROOT, 'app'))
    .filter((f) => f.endsWith('.html'));
  const css = new Set();
  let demosV = null;
  for (const f of pages) {
    /* Matched on `href=`, not on the file's NAME: `venue-interest.html`
       discusses `mobile.css` in an HTML comment, and a plain name search
       reports it as a page loading the sheet bare. Same correction the
       `gigsfill-modern.css` page list needed on 2026-12-08. */
    const src = read('app/' + f);
    const link = /href="[^"]*\/mobile\.css([^"]*)"/.exec(src);
    if (link) css.add(/^\?v=(\d+)$/.test(link[1])
                      ? Number(/^\?v=(\d+)$/.exec(link[1])[1]) : 'bare');
    const d = /src="[^"]*\/admin-demos\.js\?v=(\d+)"/.exec(src);
    if (d) demosV = Number(d[1]);
  }
  ok('every page agrees on mobile.css?v=', css.size === 1, [...css].join(','));
  ok('...and it moved for these rules', Math.max(...[...css].filter(Number.isFinite)) >= 13,
     [...css].join(','));
  ok('admin-demos.js carries a ?v= and it moved', demosV !== null && demosV >= 31,
     String(demosV));
}
