/* Showcases as a tab panel, driven for real.
 *
 * 2026-12-01, the owner, hours after asking for it in the tab row:
 * *"embed s pnel"*. It was an anchor out to `artist-showcases.html`; it is
 * a real `#showcases-tab` now, and that page is a redirect, so there is
 * exactly ONE copy of the UI.
 *
 * Four things only running it can show:
 *
 *   1. NOTHING FETCHES UNTIL THE TAB IS OPENED. `artist-book-gigs.html` is
 *      the heaviest page in the app and most visits never open this tab.
 *      Two requests on every page load is invisible to any source test and
 *      invisible in use -- it just makes the calendar slower for everyone.
 *   2. OPENING IT TWICE MUST NOT RE-FETCH. A silent reload would discard a
 *      half-typed paste box, which reads as the app eating your work.
 *   3. THE PANEL'S IDS MUST BE THE ONES ITS SCRIPT LOOKS FOR. The markup
 *      moved pages and the script moved files, in opposite directions; a
 *      typo'd id is a panel that renders nothing with no error at all,
 *      because `$()` returning null is only dereferenced on the error
 *      path.
 *   4. THE PANEL MUST NOT RESTYLE THE REST OF THE CALENDAR. Its sheet
 *      declares `.panel`, and ten elements on this page use that class.
 *
 * Run: node tests/js/the_showcases_tab_is_the_only_copy.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '../..');
const J = (n) => fs.readFileSync(path.join(ROOT, 'app/static/js', n), 'utf8');
const PAGE = fs.readFileSync(path.join(ROOT, 'app/artist-book-gigs.html'),
                             'utf8');

const EXPECTED_CHECKS = 32;
let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('unhandledRejection', (e) => {
  console.log('FAIL  an async case rejected: ' + (e && e.message));
  process.exitCode = 1;
  process.exit(1);
});
process.on('exit', () => {
  /* The exact count, not a floor: a floor let a real mutant survive in the
     sibling suite earlier today by exiting early and still printing pass. */
  if (checks !== EXPECTED_CHECKS) {
    console.log('\nFAIL  ran ' + checks + ' checks, not ' + EXPECTED_CHECKS
                + ' -- stopped early, or a case was added without updating '
                + 'EXPECTED_CHECKS');
    process.exitCode = 1;
    return;
  }
  console.log(failed ? `\n${failed} FAILED of ${checks}`
                     : `\nALL PASS (${checks})`);
  process.exitCode = failed ? 1 : 0;
});

/* `switchTab` out of the page's init, isolated by asking the ENGINE where
   the function ends. Brace matching is defeated by the nested template
   literals these files are full of (CLAUDE.md). */
function switchTabSource() {
  const src = J('artist-book-gigs-init.js');
  const at = src.indexOf('function switchTab(tabName, button)');
  if (at < 0) return '';
  const lines = src.slice(at).split('\n');
  let acc = '';
  for (const ln of lines) {
    acc += ln + '\n';
    try { new Function('return (' + acc + ')'); return acc; } catch (e) { /* grow */ }
  }
  return '';
}

function makeWindow(url, acts) {
  const html = PAGE
    .replace(/<script\s+src=[^>]*><\/script>/g, '')
    .replace(/<script>[\s\S]*?<\/script>/g, '');
  const dom = new JSDOM(html, { url, runScripts: 'outside-only',
                                pretendToBeVisual: true });
  const w = dom.window;
  const calls = [];
  w.apiGetSafe = async (u) => {
    calls.push(u);
    if (/\/api\/showcases\b/.test(u)) {
      return { showcases: [{ id: 9, title: 'Spring run', slug: 'spring',
                             target_date: '2027-03-03', city: 'Ventura',
                             state: 'CA', status: 'open',
                             tally: { yes: { replies: 4, heads: 9 },
                                      maybe: { replies: 1, heads: 2 },
                                      no: { replies: 0 }, total_replies: 5 } }],
               mailable_count: 12 };
    }
    if (/contacts/.test(u)) {
      return { contacts: [{ id: 1, name: 'Ana', email: 'ana@example.com' }],
               matched: 1, total: 1, mailable: 1 };
    }
    return {};
  };
  w.apiPostSafe = async () => ({});
  w.apiDeleteSafe = async () => ({});
  w.fetch = async (u) => ({
    ok: true,
    json: async () => (/\/api\/me/.test(String(u))
      ? { artists: acts || [{ id: 38, name: 'The Cannons' }] } : {}),
  });
  w.showStyledModal = () => {};
  w.showErrorModal = () => {};
  w.closeAllModals = () => {};
  w.GfTooltip = { attach: () => {} };
  w.initCityAutocomplete = () => {};
  w.eval(J('showcase-actions.js'));
  w.eval(J('artist-showcases-panel.js'));
  const st = switchTabSource();
  if (st) w.eval(st);
  return { w, calls };
}

const settle = (w, n = 8) =>
  new Promise((r) => { let i = 0;
    const tick = () => (++i >= n ? r() : setTimeout(tick, 0)); tick(); });

(async () => {
  ok('switchTab can be isolated from the init', switchTabSource().length > 0);

  /* ── 1. nothing fetches on page load ─────────────────────────────── */
  {
    const { w, calls } = makeWindow(
      'https://gigsfill.com/app/artist-book-gigs.html?artist_id=38');
    await settle(w);
    ok('the panel exposes an open() hook',
       !!(w.GfShowcasesPanel && typeof w.GfShowcasesPanel.open === 'function'));
    ok('nothing is fetched before the tab is opened',
       calls.length === 0, JSON.stringify(calls));
    ok('and the panel knows which act it is for',
       w.GfShowcasesPanel.artistId() === 38, w.GfShowcasesPanel.artistId());

    /* ── 2. opening it loads, and renders into the real markup ─────── */
    w.switchTab('showcases', w.document.querySelector(
      '.tab[onclick*="showcases"]'));
    await settle(w);
    ok('opening the tab fetches the showcases',
       calls.some((u) => /^\/api\/showcases\?artist_id=38/.test(u)),
       JSON.stringify(calls));
    ok('and the contact list', calls.some((u) => /contacts/.test(u)),
       JSON.stringify(calls));
    ok('the panel is the active tab-content',
       w.document.getElementById('showcases-tab')
         .classList.contains('active'));
    ok('the Showcases tab button is highlighted',
       w.document.querySelector('.tab[onclick*="showcases"]')
         .classList.contains('active'));
    ok('every other panel is closed',
       [...w.document.querySelectorAll('.tab-content.active')].length === 1);

    /* ── where the panel SITS, which is a width bug (2026-12-01) ──────
     *
     * The owner, within the hour of the embed going up: *"the top
     * section 'Showcases and email list for...' section is stretech all
     * the way left and right, it should be constrained like the 'My
     * email List' section below it"*.
     *
     * Cause: the panel was inserted OUTSIDE `.book-gigs-container`, so
     * it got none of that container's max-width, centering or 20px side
     * padding. The visible half was that `#contactsPanel` is a
     * `<section class="panel">` and this page's one width rule is
     * `.tab-content section.panel`, so the email list was constrained on
     * its own while `#whoseRow`, the lead paragraphs and `#list` -- all
     * bare, and `#list` paints `div.panel` cards, not `section.panel` --
     * ran the full window.
     *
     * The first fix was a bespoke `#showcases-tab { max-width }` rule,
     * which treated the symptom and left the panel outside the
     * container; it is a SIBLING of the other eight now. Asserted as
     * DOM placement, not geometry: jsdom has no layout engine, so a CSS
     * test here can only read text and would prove nothing about
     * rendering (CLAUDE.md). This measures no pixels and says so.
     */
    const panel = w.document.getElementById('showcases-tab');
    const peer = w.document.getElementById('payments-tab');
    ok('the panel is inside the page container, like every other tab',
       panel.parentElement === peer.parentElement,
       panel.parentElement.className || panel.parentElement.tagName);
    ok('and the container is the one that sets the measure',
       /book-gigs-container/.test(panel.parentElement.className),
       panel.parentElement.className);
    ok('no bespoke width rule is left behind treating the symptom',
       !/#showcases-tab\s*\{[^}]*max-width/.test(PAGE));

    /* Point 3: the ids really line up. A typo'd id renders nothing and
       throws nothing, because `$()` returning null is only dereferenced
       on the error path. */
    const list = w.document.getElementById('list').innerHTML;
    ok('the showcase actually renders into #list',
       /Spring run/.test(list), list.slice(0, 120));
    ok('and its reply tally is drawn', /gfsc-tally|\b4\b/.test(list));
    ok('the email list renders into #contactsList',
       /ana@example\.com/.test(
         w.document.getElementById('contactsList').innerHTML));
    ok('the act is named in #whoseRow',
       /Cannons/.test(w.document.getElementById('whoseRow').innerHTML),
       w.document.getElementById('whoseRow').innerHTML.slice(0, 90));

    ok('a single-act account is offered no switch',
       !/whose-alt/.test(w.document.getElementById('whoseRow').innerHTML));

    /* ── 3. away and back must not re-fetch ────────────────────────── */
    const before = calls.length;
    w.switchTab('calendar', w.document.querySelector('.tab[onclick*="calendar"]'));
    w.switchTab('showcases', w.document.querySelector('.tab[onclick*="showcases"]'));
    await settle(w);
    ok('switching away and back does not re-fetch',
       calls.length === before, calls.slice(before).join(','));
    ok('reload() is the explicit way to refresh instead',
       typeof w.GfShowcasesPanel.reload === 'function');
  }

  /* ── 3b. the act switcher, which needs a SECOND act to exist at all ─
   *
   * With one act `renderWhose` draws no links, so asserting on them there
   * is vacuous -- the first version of this check passed against an empty
   * string. The switcher must point at the TAB: linking back to the
   * retired page would cost every switch a round trip through /api/me,
   * and that is the whole reason the page is a redirect. */
  {
    const { w } = makeWindow(
      'https://gigsfill.com/app/artist-book-gigs.html?artist_id=38',
      [{ id: 38, name: 'The Cannons' }, { id: 41, name: 'Driftwood' }]);
    w.switchTab('showcases', w.document.querySelector(
      '.tab[onclick*="showcases"]'));
    await settle(w);
    const whose = w.document.getElementById('whoseRow').innerHTML;
    ok('a two-act account IS offered the switch',
       /whose-alt/.test(whose) && /Driftwood/.test(whose),
       whose.slice(0, 140));
    /* The HREF ATTRIBUTE, not the serialized HTML: innerHTML escapes the
       `&` to `&amp;`, so a regex over the markup reported this correct
       URL as wrong. */
    const alt = w.document.querySelector('#whoseRow a.whose-alt');
    const href = alt ? alt.getAttribute('href') : '';
    ok('and the switch goes to the TAB, not the retired page',
       href === '/app/artist-book-gigs.html?artist_id=41&tab=showcases', href);
  }

  /* ── 4. the deep link ─────────────────────────────────────────────── */
  {
    const { w, calls } = makeWindow(
      'https://gigsfill.com/app/artist-book-gigs.html?artist_id=38&tab=showcases');
    /* The page's own deep-link handler runs on DOMContentLoaded and calls
       switchTab, which is what wires this up; driven here through that
       same call rather than re-implementing it. */
    w.switchTab('showcases', w.document.querySelector(
      '.tab[onclick*="showcases"]'));
    await settle(w);
    ok('?tab=showcases reaches the same open()',
       calls.some((u) => /\/api\/showcases/.test(u)), JSON.stringify(calls));
  }

  /* ── 5. the panel's CSS must not reach the rest of the page ───────── */
  {
    /* `.panel` is the one class this sheet declares that other elements
       on this page use -- ten of them. Asserted on the SHEET rather than
       on layout, because jsdom has no layout engine and a CSS test here
       can only read text (CLAUDE.md). */
    const sheet = PAGE.slice(PAGE.indexOf('the Showcases tab panel'));
    const end = sheet.indexOf('</style>');
    const css = sheet.slice(0, end > 0 ? end : 4000);
    ok('the panel sheet scopes .panel to the panel',
       /#showcases-tab \.panel/.test(css));
    ok('and does not declare a bare .panel rule',
       !/(^|\n)\s*\.panel[\s,{]/.test(css),
       (css.match(/(^|\n)\s*\.panel[\s,{].*/) || [''])[0]);
    ok('.gfsc-tally is scoped too (the gig modal draws one on this page)',
       /#showcases-tab \.gfsc-tally/.test(css)
       && !/(^|\n)\s*\.gfsc-tally[\s,{]/.test(css));
    /* The standalone page's own chrome rules came along with the sheet the
       first time and had no business here. */
    ok('the retired page\'s header rules did not come with it',
       !/header-actions|#backBtn/.test(css));
  }

  /* ── 5b. the arrival is still RECORDED ────────────────────────────
   *
   * `artist-showcases.html` had its own tracker and its own
   * `APP_PAGE_NAMES` entry; it is a redirect now, and
   * `tests/test_analytics_dedupe.py` exempts it. That is only acceptable
   * if the arrival is still measured, and "exempt a page" and "silently
   * stop measuring a feature" look identical from inside a source sweep
   * -- two mutants proved it, surviving assertions that read
   * `'get("tab")' in src` and `"switchTab('showcases'" in src` (the
   * latter being a PREFIX of `switchTab('showcasesX'`). So this runs the
   * real `app-activity.js` and reads what it actually sends. */
  {
    const ACT = J('app-activity.js');
    const run = async (qs, clickIt) => {
      const html = PAGE
        .replace(/<script\s+src=[^>]*><\/script>/g, '')
        .replace(/<script>[\s\S]*?<\/script>/g, '');
      const dom = new JSDOM(html, {
        url: 'https://gigsfill.com/app/artist-book-gigs.html' + qs,
        runScripts: 'outside-only', pretendToBeVisual: true });
      const w = dom.window;
      const sent = [];
      w.fetch = async (u, o) => { sent.push(JSON.parse(o.body));
                                  return { ok: true, json: async () => ({}) }; };
      w.navigator.sendBeacon = (u, b) => { sent.push(JSON.parse(b)); return true; };
      w.switchTab = () => {};
      w.eval(ACT);
      if (clickIt) {
        w.document.querySelector('.tab[onclick*="showcases"]')
          .dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
      }
      await settle(w);
      return sent.map((e) => [e.event_type,
                              (e.event_data || {}).tab
                              || (e.event_data || {}).page]);
    };

    const deep = await run('?artist_id=38&tab=showcases', false);
    ok('arriving at ?tab=showcases records the page',
       deep.some(([t, v]) => t === 'app_page_view'
                             && v === 'artist-book-gigs'), JSON.stringify(deep));
    ok('and records the TAB, with no click -- how a pitch email arrives',
       deep.some(([t, v]) => t === 'app_tab' && v === 'Showcases'),
       JSON.stringify(deep));

    const clicked = await run('?artist_id=38', true);
    ok('clicking the tab records it too',
       clicked.some(([t, v]) => t === 'app_tab' && v === 'Showcases'),
       JSON.stringify(clicked));

    const plain = await run('?artist_id=38', false);
    ok('and a plain arrival invents no tab event',
       !plain.some(([t]) => t === 'app_tab'), JSON.stringify(plain));
  }

  /* ── 6. one copy, not two ─────────────────────────────────────────── */
  {
    const redirect = fs.readFileSync(
      path.join(ROOT, 'app/artist-showcases.html'), 'utf8');
    ok('artist-showcases.html is a redirect, not a second copy',
       /location\.replace/.test(redirect)
       && !/contactsList/.test(redirect),
       redirect.length + ' bytes');
    ok('and it carries the act through',
       /artist_id=/.test(redirect) && /tab=showcases/.test(redirect));
  }
})();
