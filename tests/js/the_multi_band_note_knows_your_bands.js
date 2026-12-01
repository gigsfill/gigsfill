/* The "out for ONE band only" instruction, shown only when it applies.
 *
 * 2026-12-01, the owner, reading his own Availability tab: *"most users wont
 * have multiple bands, so can we only show this if user has multiple bands
 * or remove completely"*.
 *
 * With one act, "Mark it on that band's own calendar: My Artists -> pick the
 * artist -> Availability" sends the reader looking for a choice they do not
 * have. Hidden by DEFAULT, so a slow or failed `/api/my/artists` errs toward
 * not showing instructions for a case the reader is probably not in.
 *
 * Run: node tests/js/the_multi_band_note_knows_your_bands.js   (needs jsdom)
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const PAGE = path.resolve(__dirname, '../../app/user-profile.html');
const SRC = path.resolve(__dirname, '../../app/static/js/user-profile.js');
const TAX = path.resolve(__dirname, '../../app/static/js/gf-taxonomy.js');

let failed = 0;
const ok = (name, cond, extra) => {
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  — ' + extra));
};
process.on('exit', () => {
  if (failed) { console.log('\n' + failed + ' FAILED'); process.exitCode = 1; }
});

function boot(artists) {
  const dom = new JSDOM(fs.readFileSync(PAGE, 'utf8'), {
    url: 'http://x/app/user-profile.html?tab=availability',
    runScripts: 'outside-only'
  });
  const win = dom.window;
  win.esc = (s) => String(s === undefined || s === null ? '' : s);
  win.fetch = async (url) => {
    const u = String(url);
    if (u.indexOf('/api/my/artists') !== -1) {
      return { ok: true, status: 200, json: async () => artists };
    }
    return { ok: true, status: 200, json: async () => ([]), text: async () => '' };
  };
  win.eval(fs.readFileSync(TAX, 'utf8'));
  win.eval(fs.readFileSync(SRC, 'utf8'));
  return win;
}

const shown = (w) => {
  const el = w.document.getElementById('availMultiBandNote');
  return el ? el.style.display !== 'none' : null;
};
const wait = (ms) => new Promise(r => setTimeout(r, ms));

(async () => {
  console.log('\n— before anything loads —');
  {
    const w = boot([]);
    ok('the note exists on the page', !!w.document.getElementById('availMultiBandNote'));
    ok('and starts hidden', shown(w) === false,
       'a failed fetch would leave multi-band instructions on screen');
  }

  console.log('\n— one band —');
  {
    const w = boot([{ id: 1, name: 'Fridays Past' }]);
    await w.loadArtistsCount();
    await wait(0);
    ok('the note stays hidden', shown(w) === false,
       'a single-band user is told to pick between bands');
    ok('the Availability tab is still available',
       !!w.document.getElementById('availability-tab'));
  }

  console.log('\n— two bands —');
  {
    const w = boot([{ id: 1, name: 'Fridays Past' },
                    { id: 3, name: 'Fifty Proof' }]);
    await w.loadArtistsCount();
    await wait(0);
    ok('the note is shown', shown(w) === true,
       'the one configuration it is written for');
    const txt = w.document.getElementById('availMultiBandNote').textContent;
    ok('and it still names where to go',
       /My Artists/.test(txt) && /Availability/.test(txt), txt.trim().slice(0, 80));
  }

  console.log('\n— three bands —');
  {
    const w = boot([{ id: 1 }, { id: 3 }, { id: 38 }]);
    await w.loadArtistsCount();
    await wait(0);
    ok('still shown', shown(w) === true);
  }

  console.log('\n— no bands at all —');
  {
    const w = boot([]);
    await w.loadArtistsCount();
    await wait(0);
    ok('the note is hidden', shown(w) === false);
    const panel = w.document.getElementById('availability-tab');
    ok('and the whole tab is hidden, as before',
       panel.style.display === 'none',
       'the existing rule for a venue-only user');
  }

  console.log('\n— the how-it-works sentence picks its branch —');
  {
    const one = boot([{ id: 1 }]);
    await one.loadArtistsCount();
    await wait(0);
    const vis = (w, id) => {
      const el = w.document.getElementById(id);
      return el ? el.style.display !== 'none' : null;
    };
    ok('one band sees "click it again to undo"', vis(one, 'availOneBandHow'));
    ok('and not the untick-a-band branch',
       vis(one, 'availManyBandsHow') === false);

    const many = boot([{ id: 1 }, { id: 3 }]);
    await many.loadArtistsCount();
    await wait(0);
    ok('several bands see the untick branch', vis(many, 'availManyBandsHow'));
    ok('and NOT "click it again to undo", which is wrong for them',
       vis(many, 'availOneBandHow') === false,
       'a marked day OPENS for a multi-band user, it does not toggle off');

    const none = boot([]);
    ok('before the fetch resolves, neither branch is on screen',
       vis(none, 'availOneBandHow') === false &&
       vis(none, 'availManyBandsHow') === false,
       'a failed fetch would guess, and one of the guesses is wrong advice');
  }

  if (!failed) console.log('\nall ok');
})();
