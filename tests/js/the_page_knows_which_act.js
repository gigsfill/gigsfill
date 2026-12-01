/**
 * The Showcases page knows WHICH act it is for.
 *
 * 2026-11-24, the owner: *"looking at Test Artist New, click Show
 * Showcases, takes me to showcases page. but im seeing Fridays Past
 * showcases."*
 *
 * Not a date bug -- `Fridays Past` is a different act on the same
 * account. The page sent no `artist_id`, so every endpoint fell back to
 * `_artist_for_user`'s documented guess (the account's lowest artist id)
 * and the page showed that act's showcases, that act's email list, and
 * header links to that act's calendar. User 1 has three acts, so the
 * guess was wrong two times in three, and the server had been logging it
 * the whole time.
 *
 * This drives the real inline script in jsdom. The server half is in
 * tests/test_showcases.py; what only exists here is the four requests
 * carrying the id, the act being NAMED (an invisible guess is what let
 * this survive), and the way to the other acts.
 *
 * Note what is NOT asserted: that clicking a switch link navigates. jsdom
 * has no navigation, and `window.location` is sealed there -- it cannot
 * be stubbed. That is why the switcher is links rather than a dropdown:
 * the destination is an href in the DOM, which is checkable, instead of a
 * string inside a change handler, which here would not be.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
/* 2026-12-01: Showcases is a TAB on the artist's calendar. The markup
   moved into `artist-book-gigs.html#showcases-tab` and the script into
   `artist-showcases-panel.js`; `artist-showcases.html` is a redirect. So
   this suite drives the panel where it now lives, and no longer has to
   slice an inline block out of a page to do it. The venue-discovery case
   at the bottom still asserts the OLD url, deliberately -- that page's
   header still links there and the redirect is what makes it land. */
const PAGE = fs.readFileSync(
  path.join(ROOT, 'app/artist-book-gigs.html'), 'utf8');
const ACTIONS = fs.readFileSync(
  path.join(ROOT, 'app/static/js/showcase-actions.js'), 'utf8');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/artist-showcases-panel.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) { console.log('  ok   ' + name); }
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
let crashed = null;
process.on('uncaughtException', (e) => { crashed = e; process.exitCode = 1; });
process.on('unhandledRejection', (e) => { crashed = e; process.exitCode = 1; });
process.on('exit', () => {
  if (crashed) {
    console.log('\nCRASHED after ' + failures + ' recorded failure(s): '
                + (crashed && crashed.stack || crashed));
    process.exitCode = 1;
    return;
  }
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else { console.log('\nALL PASS'); }
});

/* Three acts on one account -- the owner's real shape. 1 is the lowest
   id, which is exactly what the broken page showed for all three. */
const ACTS = [{ id: 1, name: 'Fridays Past' },
              { id: 3, name: 'Fifty Proof' },
              { id: 38, name: 'Test Artist New' }];

async function open(opts) {
  opts = opts || {};
  const qs = opts.artistId ? '?artist_id=' + opts.artistId : '';
  /* The page markup WITHOUT its scripts: this test supplies the few
     globals the inline script touches, and then evals that one script. */
  const html = PAGE.replace(/<script\s+src=[^>]*><\/script>/g, '')
                   .replace(/<script>[\s\S]*?<\/script>/g, '');
  const dom = new JSDOM(html, {
    url: 'https://gigsfill.com/app/artist-book-gigs.html' + qs,
    runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  const calls = { get: [], post: [], del: [], me: 0 };

  w.fetch = async (url) => {
    if (String(url).indexOf('/api/me') !== -1) {
      calls.me++;
      return { ok: true, json: async () => ({
        artists: opts.acts === undefined ? ACTS : opts.acts }) };
    }
    return { ok: false, json: async () => ({}) };
  };
  w.apiGetSafe = async (url) => {
    calls.get.push(url);
    if (url.indexOf('/api/showcases') === 0) {
      return { showcases: [], contact_count: 0, mailable_count: 0 };
    }
    return { contacts: [], limit: 50, offset: 0, matched: 0, total: 0,
             mailable: 0, max_import: 500 };
  };
  w.apiPostSafe = async (url, body) => {
    calls.post.push({ url: url, body: body });
    return { added: 1, updated: 0, skipped: [], over_cap: 0, ids: [99] };
  };
  w.apiDeleteSafe = async (url) => { calls.del.push(url); return {}; };
  w.showErrorModal = (t, m) => { calls.error = [t, m]; };
  w.showStyledModal = () => {};
  w.GfShowcase = { counts: () => ({ yes: 0, maybe: 0, no: 0, yesReplies: 0 }),
                   tallyHtml: () => '', badgeHtml: () => '',
                   emailList: () => {}, copyLink: () => false,
                   showReplies: () => {} };

  w.eval(SRC);
  /* The panel is LAZY now: nothing fetches until the tab is opened,
     because this page is the heaviest in the app and most visits never
     open it. `switchTab` calls this; so does `?tab=showcases`. Every
     assertion below is about what the panel ASKS FOR, so it has to be
     open for there to be anything to assert. */
  if (w.GfShowcasesPanel) w.GfShowcasesPanel.open();
  for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0));
  return { w, calls };
}

const $ = (w, id) => w.document.getElementById(id);
const scCalls = (calls) =>
  calls.get.filter((u) => u.indexOf('/api/showcases') === 0);
const ctCalls = (calls) =>
  calls.get.filter((u) => u.indexOf('/api/artist/contacts') === 0);
const alts = (w) => Array.from(w.document.querySelectorAll('.whose-alt'));
const hrefs = (w) => alts(w).map((a) => a.getAttribute('href')).sort();
const said = (w) => {
  const row = $(w, 'whoseRow');
  return row ? ((row.querySelector('span') || {}).textContent || '') : '';
};

(async () => {
  console.log('\n-- the id in the URL is carried on every request --');
  {
    const { w, calls } = await open({ artistId: 38 });
    check('the showcase list asks for act 38',
          /artist_id=38/.test(scCalls(calls)[0] || ''), scCalls(calls)[0]);
    check('the contact list asks for act 38',
          /artist_id=38/.test(ctCalls(calls)[0] || ''), ctCalls(calls)[0]);

    $(w, 'pasteBox').value = 'fan@example.com';
    $(w, 'importBtn').dispatchEvent(new w.Event('click', { bubbles: true }));
    for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 0));
    check('a pasted address is filed under act 38',
          calls.post.length === 1 && calls.post[0].body.artist_id === 38,
          JSON.stringify(calls.post));

    await w.shDropContact(7);
    for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
    check('the x button names act 38',
          /artist_id=38/.test(calls.del[0] || ''), calls.del[0]);
  }

  console.log('\n-- and the page says whose it is --');
  {
    const { w } = await open({ artistId: 38 });
    const row = $(w, 'whoseRow');
    check('the row is shown', !!row && row.style.display === 'flex',
          row && row.style.display);
    check('it names the act the URL asked for',
          /Test Artist New/.test(said(w)), said(w));
    check('and not the account\'s first act', !/Fridays Past/.test(said(w)),
          said(w));
  }

  console.log('\n-- the other acts are one click away --');
  {
    const { w } = await open({ artistId: 38 });
    check('the other two are offered', alts(w).length === 2,
          String(alts(w).length));
    check('each linking to that act\'s own page',
          /* The switch links point at the TAB now, not at the redirect:
             going through it would cost every switch a round trip
             through /api/me. */
          hrefs(w).join(' ') ===
            '/app/artist-book-gigs.html?artist_id=1&tab=showcases ' +
            '/app/artist-book-gigs.html?artist_id=3&tab=showcases',
          hrefs(w).join(' '));
    check('the act on screen is not among them',
          !hrefs(w).some((h) => /artist_id=38/.test(h)), hrefs(w).join(' '));
    check('named, not numbered',
          alts(w).map((a) => a.textContent).sort().join('|')
            === 'Fifty Proof|Fridays Past',
          alts(w).map((a) => a.textContent).join('|'));
  }

  console.log('\n-- one act has nothing to switch to --');
  {
    const { w } = await open({ artistId: 38,
                               acts: [{ id: 38, name: 'Test Artist New' }] });
    check('no switch links', alts(w).length === 0, String(alts(w).length));
    check('but still named', /Test Artist New/.test(said(w)), said(w));
  }

  console.log('\n-- arriving with no id resolves, names, and loads once --');
  {
    const { w, calls } = await open({});
    check('it asked who the account is', calls.me === 1, String(calls.me));
    check('the showcase list was fetched once', scCalls(calls).length === 1,
          JSON.stringify(scCalls(calls)));
    check('for the account\'s first act, deterministically',
          /artist_id=1\b/.test(scCalls(calls)[0] || ''), scCalls(calls)[0]);
    check('and it SAYS which act, so a wrong guess is answerable',
          /Fridays Past/.test(said(w)), said(w));
    check('with the other two acts one click away', alts(w).length === 2,
          String(alts(w).length));
  }

  console.log('\n-- an account with no act at all still paints --');
  {
    const { w, calls } = await open({ acts: [] });
    check('the list was still asked for', scCalls(calls).length === 1,
          JSON.stringify(calls.get));
    check('with no artist named, so the server answers', scCalls(calls)[0]
            === '/api/showcases', scCalls(calls)[0]);
    check('and no whose-row is claimed',
          $(w, 'whoseRow').style.display !== 'flex',
          $(w, 'whoseRow').style.display);
  }

  console.log('\n-- an id that is not on the account is not honored --');
  {
    const { w, calls } = await open({ artistId: 999 });
    const sc = scCalls(calls);
    check('the list it ends up showing is not act 999\'s',
          !/artist_id=999/.test(sc[sc.length - 1] || ''), JSON.stringify(sc));
    check('it fell back to the first act and fetched again',
          /artist_id=1\b/.test(sc[sc.length - 1] || ''), JSON.stringify(sc));
    check('the contact list followed it back',
          /artist_id=1\b/.test(ctCalls(calls).slice(-1)[0] || ''),
          JSON.stringify(ctCalls(calls)));
    check('and the act it settled on is named',
          /Fridays Past/.test(said(w)), said(w));
  }

  console.log('\n-- the blast dialog scopes its writes to the showcase --');
  {
    /* showcase-actions.js, not the page: blast-preview resolves the act
       from the showcase ROW, and wireAdd has to post that -- otherwise
       /api/artist/contacts guesses, and the address is filed under a
       different act than the one the send reads. That was true for every
       act but the account's first. */
    const dom = new JSDOM(
      '<!doctype html><html><body><div id="host"></div></body></html>',
      { url: 'https://gigsfill.com/app/artist-book-gigs.html?artist_id=38',
        runScripts: 'outside-only', pretendToBeVisual: true });
    const w = dom.window;
    const posted = [];
    w.apiGetSafe = async () => ({
      artist_id: 38, recipients: 0, contacts: [], total_contacts: 0,
      default_subject: 'Come see us', last_subject: '', last_message: '',
      last_recipient_ids: null,
      blocked: 'Nobody to send to. Add contacts, or everyone on your list '
             + 'has unsubscribed.',
      blocked_fixable: true });
    w.apiPostSafe = async (url, body) => {
      posted.push({ url: url, body: body });
      return { added: 1, ids: [99] };
    };
    w.showStyledModal = (t, html, buttons) => {
      w.document.getElementById('host').innerHTML = html;
      buttons.forEach((b) => {
        const el = w.document.createElement('button');
        el.textContent = b.text;
        if (b.id) el.id = b.id;
        w.document.getElementById('host').appendChild(el);
      });
    };
    w.showErrorModal = () => {};
    w.showSuccessModal = () => {};
    w.closeAllModals = () => {};
    w.eval(ACTIONS);
    await w.GfShowcase.emailList(77, () => {});
    for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
    w.document.getElementById('gfsc-add-emails').value = 'fan@example.com';
    w.document.getElementById('gfsc-add-save')
      .dispatchEvent(new w.Event('click', { bubbles: true }));
    for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0));
    const add = posted.filter((p) => p.url === '/api/artist/contacts')[0];
    check('it posted the paste', !!add, JSON.stringify(posted));
    check('naming the act the SHOWCASE belongs to',
          add && add.body.artist_id === 38, JSON.stringify(add));
  }

  await inboundLinks();
})();

/* ── the way IN carries the act too ──────────────────────────────────
 *
 * The destination now honors `?artist_id=`, which is worth nothing if no
 * link sends one. These four hrefs were hard-coded, which is how the page
 * came to be guessing in the first place. venue-discovery-init.js is
 * driven for real below (it is 67 lines and self-contained); the other
 * two inits are too entangled to eval here, so tests/test_showcases.py
 * holds the scan that no unstamped link to this page exists anywhere.
 */
async function inboundLinks() {
  console.log('\n-- the header link carries the act (venue-discovery) --');
  const INIT = fs.readFileSync(
    path.join(ROOT, 'app/static/js/venue-discovery-init.js'), 'utf8');
  const html = fs.readFileSync(
    path.join(ROOT, 'app/venue-discovery.html'), 'utf8')
    .replace(/<script\s+src=[^>]*><\/script>/g, '')
    .replace(/<script>[\s\S]*?<\/script>/g, '');

  for (const q of ['?artist_id=38', '']) {
    const dom = new JSDOM(html, {
      url: 'https://gigsfill.com/app/venue-discovery.html' + q,
      runScripts: 'outside-only', pretendToBeVisual: true });
    const w = dom.window;
    w.fetch = async () => ({ ok: false, json: async () => ({}) });
    w.initCityAutocomplete = () => {};
    w.eval(INIT);
    w.document.dispatchEvent(new w.Event('DOMContentLoaded'));
    for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
    const a = w.document.getElementById('artistShowcasesHdrBtn');
    check('the Showcases link exists' + (q ? '' : ' (no id in the URL)'), !!a);
    if (q) {
      check('and it names act 38',
            a.getAttribute('href') ===
              '/app/artist-showcases.html?artist_id=38',
            a.getAttribute('href'));
    } else {
      /* Nothing to stamp with, so it stays bare and the destination's own
         fallback answers -- which it now does out loud. */
      check('it is left bare rather than stamped with a guess',
            a.getAttribute('href') === '/app/artist-showcases.html',
            a.getAttribute('href'));
    }
  }
}
