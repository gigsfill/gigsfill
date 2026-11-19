/* The venue finder's header must look like the calendar page's.
 *
 * 2026-11-19, the owner: *"i don't see next to logo at the very top
 * 'Fridays Past' like the other headers show."*
 *
 * They were right, and I looked in the wrong place twice: the act's name
 * is in no page's markup, its `<title>` or any heading.
 * `artist-book-gigs-init.js` REPLACES `.logo`'s innerHTML after fetching
 * the artist, appending a cyan `[Name]` span.
 *
 * This suite EXECUTES venue-discovery-init.js, because a source grep
 * cannot tell working code from code sitting behind an early return --
 * a mutant that added `if (true) return;` above the injection passed the
 * pytest version of this check.
 *
 *   node tests/js/venue_discovery_header.js
 */
const fs = require('fs');
const path = require('path');

let JSDOM;
try { ({ JSDOM } = require('jsdom')); }
catch (e) {
  console.log('SKIP: jsdom not installed (npm install jsdom)');
  process.exit(0);
}

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-discovery-init.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  — ' + extra : '')); }
}

async function run(artistName, artistId) {
  const dom = new JSDOM(
    '<!doctype html><html><body>'
    + '<header class="app-header"><div class="header-inner">'
    + '<div class="logo"><img src="/app/static/img/gigsfill-logo.png" alt="GigsFill"></div>'
    + '<div class="header-actions">'
    + '<a class="btn ghost" id="artistCalendarBtn">My Calendar</a>'
    + '<a class="btn ghost" id="artistProfileBtn">Artist Profile</a>'
    + '<a class="btn ghost" id="artistEditBtn">Edit Artist Profile</a>'
    + '</div></div></header>'
    + '<input id="cityInput"><select id="stateSelect"></select>'
    + '</body></html>',
    { url: 'https://gigsfill.com/app/venue-discovery.html?artist_id=' + artistId,
      runScripts: 'outside-only' });

  const w = dom.window;
  w.fetch = async (url) => ({
    ok: true,
    json: async () => url.indexOf('/api/artists/') === 0
      ? { id: artistId, name: artistName }
      : {},
  });
  w.eval(SRC);
  // The script wires itself on DOMContentLoaded; jsdom has already fired
  // it by the time eval runs, so dispatch one.
  w.document.dispatchEvent(new w.Event('DOMContentLoaded'));
  // Let the fetch promise settle.
  await new Promise(r => setTimeout(r, 30));
  return w;
}

(async () => {
  console.log('— the act name lands beside the logo —');
  {
    const w = await run('Fridays Past', 1);
    const logo = w.document.querySelector('.logo');
    check('the logo still holds the GigsFill image',
          !!logo.querySelector('img'));
    check('and the act name is there',
          logo.textContent.indexOf('Fridays Past') > -1,
          JSON.stringify(logo.textContent));
    check('bracketed, as on the other pages',
          logo.textContent.indexOf('[Fridays Past]') > -1,
          JSON.stringify(logo.textContent));
    const span = logo.querySelector('span');
    check('in the same cyan', !!span
          && (span.getAttribute('style') || '').indexOf('var(--cyan)') > -1);
  }

  console.log('\n— the header links carry this page\'s artist —');
  {
    const w = await run('Fifty Proof', 7);
    const href = (id) => (w.document.getElementById(id) || {}).getAttribute
      ? w.document.getElementById(id).getAttribute('href') : null;
    check('My Calendar points at the artist calendar',
          (href('artistCalendarBtn') || '').indexOf('artist-book-gigs.html?artist_id=7') > -1,
          href('artistCalendarBtn'));
    check('Edit Artist Profile points at the editor',
          (href('artistEditBtn') || '').indexOf('artist-edit.html?artist_id=7') > -1,
          href('artistEditBtn'));
    check('Artist Profile gets a profile link',
          (href('artistProfileBtn') || '').indexOf('artist_id=7') > -1,
          href('artistProfileBtn'));
  }

  console.log('\n— a name that is markup stays text —');
  {
    const w = await run('<img src=x onerror=alert(1)>', 1);
    const logo = w.document.querySelector('.logo');
    check('no injected element', logo.querySelectorAll('img').length === 1,
          'got ' + logo.querySelectorAll('img').length + ' imgs');
    check('the name reads as text',
          logo.textContent.indexOf('onerror') > -1);
  }

  console.log('\n— no artist in the url —');
  {
    const dom = new JSDOM(
      '<!doctype html><html><body><div class="logo"><img></div>'
      + '<a id="artistCalendarBtn"></a></body></html>',
      { url: 'https://gigsfill.com/app/venue-discovery.html',
        runScripts: 'outside-only' });
    const w = dom.window;
    let fetched = false;
    w.fetch = async () => { fetched = true; return { ok: true, json: async () => ({}) }; };
    w.eval(SRC);
    w.document.dispatchEvent(new w.Event('DOMContentLoaded'));
    await new Promise(r => setTimeout(r, 30));
    check('it does not fetch an artist it does not have', !fetched);
    check('and leaves the logo alone',
          w.document.querySelector('.logo').textContent.trim() === '');
  }

  console.log(failures ? `\n${failures} FAILED` : '\nall ok');
  process.exit(failures ? 1 : 0);
})();
