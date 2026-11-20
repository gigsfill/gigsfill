/* The artist taxonomy lists are defined ONCE.
 *
 * 2026-11-19. The owner asked for two one-line changes: *"change 'Indie'
 * to 'Rap'. Move 'Rock' to the far left"* and a new Repertoire axis. The
 * first had to be made in SIX places, because the Styles list had been
 * pasted into four JS files (artist.edit.js, artist.book-gigs.js,
 * venue.create-gigs.js TWICE, artist-external-gigs.js), the signup page's
 * hand-written checkboxes, and a validation set in
 * backend/routes/artist_external_gigs.py.
 *
 * Miss one and the gig modal offers a style the artist editor cannot
 * store, or the server rejects a value its own form just produced. That
 * is the `flyers.check_venue_access` lesson in CLAUDE.md, one layer out.
 *
 * Both lists now live in app/static/js/gf-taxonomy.js and
 * backend/services/gig_pay.py, and this suite fails if a copy returns or
 * the two definitions drift.
 *
 *   node tests/js/taxonomy_one_list.js
 */
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');

const ROOT = path.resolve(__dirname, '..', '..');
const read = p => fs.readFileSync(path.join(ROOT, p), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  — ' + extra : '')); }
}

// The single JS definition, loaded for real.
global.window = {};
require(path.join(ROOT, 'app/static/js/gf-taxonomy.js'));
const STYLES = global.window.GF_STYLES;
const REP = global.window.GF_REPERTOIRE;

console.log('— the shared module defines both —');
{
  check('GF_STYLES is an array', Array.isArray(STYLES) && STYLES.length > 0);
  check('GF_REPERTOIRE.OPTIONS is an array',
        Array.isArray(REP.OPTIONS) && REP.OPTIONS.length === 3);
  check('Rock is first, then Pop, then Country',
        STYLES[0] === 'Rock' && STYLES[1] === 'Pop' && STYLES[2] === 'Country',
        STYLES.slice(0, 3).join(', '));
  check('Indie is gone from the offered list', STYLES.indexOf('Indie') === -1);
  check('Rap replaced it', STYLES.indexOf('Rap') !== -1);
  check('Covers is left of Originals',
        REP.OPTIONS.indexOf('Covers') < REP.OPTIONS.indexOf('Originals'),
        REP.OPTIONS.join(', '));
}

console.log('\n— the server agrees, value for value and order for order —');
{
  const PY = [
    'import json, sys; sys.path.insert(0, ".")',
    'from backend.services.gig_pay import REPERTOIRE_OPTIONS',
    'from backend.routes.artist_external_gigs import _STYLES',
    'print(json.dumps({"rep": list(REPERTOIRE_OPTIONS), "styles": sorted(_STYLES)}))',
  ].join('\n');
  const py = JSON.parse(execFileSync(path.join(ROOT, 'venv/bin/python'),
    ['-c', PY], { cwd: ROOT, encoding: 'utf8' }));

  check('REPERTOIRE_OPTIONS matches exactly, in order',
        JSON.stringify(py.rep) === JSON.stringify(REP.OPTIONS),
        'py=' + py.rep.join(',') + '  js=' + REP.OPTIONS.join(','));

  // The server's styles set is a VALIDATION set, so it is a superset:
  // it still accepts retired values that rows carry. Every offered value
  // must be in it, and no offered value may be missing.
  const missing = STYLES.filter(s => py.styles.indexOf(s) === -1);
  check('every offered style is accepted by the server', missing.length === 0,
        missing.join(', '));
  check('the retired "Indie" is still ACCEPTED (rows carry it)',
        py.styles.indexOf('Indie') !== -1,
        'rejecting it would drop it on the next save');
}

console.log('\n— no file keeps its own copy —');
{
  const consumers = [
    'app/static/js/artist.edit.js',
    'app/static/js/artist.book-gigs.js',
    'app/static/js/venue.create-gigs.js',
    'app/static/js/artist-external-gigs.js',
  ];
  consumers.forEach(f => {
    const src = read(f);
    check(f.split('/').pop() + ' reads window.GF_STYLES',
          src.indexOf('window.GF_STYLES') !== -1);
    // The old list, in the shape it was pasted in.
    check('  ...and keeps no literal Indie list',
          src.indexOf("'Indie'") === -1 && src.indexOf('"Indie"') === -1);
  });
  // Repertoire's consumers.
  ['app/static/js/artist.edit.js', 'app/static/js/venue.create-gigs.js'].forEach(f => {
    check(f.split('/').pop() + ' reads window.GF_REPERTOIRE',
          read(f).indexOf('window.GF_REPERTOIRE') !== -1);
  });
}

console.log('\n— every page that renders pills loads the module first —');
{
  [['app/artist-edit.html', 'artist.edit.js'],
   ['app/venue-create-gigs.html', 'venue.create-gigs.js'],
   ['app/artist-book-gigs.html', 'artist.book-gigs.js']].forEach(([page, consumer]) => {
    const html = read(page);
    const iTax = html.indexOf('gf-taxonomy.js');
    const iUse = html.indexOf(consumer + '?v=');
    check(page.split('/').pop() + ' loads gf-taxonomy.js', iTax !== -1);
    check('  ...before ' + consumer, iTax !== -1 && iUse !== -1 && iTax < iUse);
  });
  // artist-external-gigs.js lives on the artist calendar page too.
  const bg = read('app/artist-book-gigs.html');
  check('and before artist-external-gigs.js',
        bg.indexOf('gf-taxonomy.js') < bg.indexOf('artist-external-gigs.js'));
}

console.log('\n— the signup page is hand-written markup, so pin it —');
{
  const html = read('app/signup-new.html');
  const styleVals = [...html.matchAll(/name="artist_style" type="checkbox" value="([^"]+)"/g)]
    .map(m => m[1]);
  check('its Styles checkboxes match GF_STYLES exactly, in order',
        JSON.stringify(styleVals) === JSON.stringify(STYLES),
        styleVals.join(', '));
  const repVals = [...html.matchAll(/name="artist_repertoire" type="checkbox" value="([^"]+)"/g)]
    .map(m => m[1]);
  check('its Repertoire checkboxes match GF_REPERTOIRE, in order',
        JSON.stringify(repVals) === JSON.stringify(REP.OPTIONS),
        repVals.join(', '));
}

console.log('\n— the Add Artist modal renders, it does not hard-code —');
{
  // 2026-11-20. This page was the SIXTH copy of the Styles list and the
  // only one this file did not scan, so it drifted unnoticed: it still
  // offered `Indie`, retired on 2026-11-19, and never offered `Rap`,
  // which replaced it. A new act tagged `Indie` could match no gig and
  // opened Search Gigs on a blank calendar, because the filter seeds
  // from the act's own styles and finds no pill to activate.
  //
  // It renders from GF_STYLES / GF_REPERTOIRE now, so the check is that
  // there is nothing left to drift.
  const html = read('app/user-profile.html');
  check('it loads gf-taxonomy.js', html.includes('gf-taxonomy.js'));
  // Compare the SCRIPT TAGS, not the first mention of each name: both
  // files are named in comments higher up the page, and a bare indexOf
  // compares against prose.
  const _tagAt = (f) => {
    const m = html.match(new RegExp('<script[^>]+src="[^"]*' + f + '[^"]*"'));
    return m ? html.indexOf(m[0]) : -1;
  };
  check('before user-profile.js, which renders from it',
        _tagAt('gf-taxonomy\\.js') > -1
        && _tagAt('user-profile\\.js') > -1
        && _tagAt('gf-taxonomy\\.js') < _tagAt('user-profile\\.js'),
        'taxonomy@' + _tagAt('gf-taxonomy\\.js')
        + ' profile@' + _tagAt('user-profile\\.js'));
  check('no hand-written style checkboxes remain',
        !/name="modal_artist_style"[^>]*value="/.test(html),
        (html.match(/name="modal_artist_style"[^>]*value="[^"]*"/g) || []).join(', '));
  check('no hand-written lineup checkboxes remain',
        !/name="modal_band_format"[^>]*value="/.test(html));
  check('no hand-written repertoire checkboxes remain',
        !/name="modal_artist_repertoire"[^>]*value="/.test(html));
  for (const id of ['modal_stylesOptions', 'modal_lineupOptions',
                    'modal_repertoireOptions']) {
    check('it has the ' + id + ' container to render into',
          html.includes('id="' + id + '"'));
  }
  // The retired value must not come back anywhere on the page.
  check('the page does not mention the retired Indie',
        !/value="Indie"/.test(html));

  // And the renderer reads the globals rather than a literal list.
  const js = read('app/static/js/user-profile.js');
  check('the renderer reads window.GF_STYLES', js.includes('window.GF_STYLES'));
  check('the renderer reads window.GF_REPERTOIRE',
        js.includes('window.GF_REPERTOIRE'));
  check('the modal sends repertoire', /repertoire:\s*repertoire/.test(js));
  check('the modal sends tribute_to', /tribute_to:\s*tributeTo/.test(js));
  check('the modal sends has_own_equipment',
        js.includes('has_own_equipment:'));
}

console.log('\n— the helpers canonicalise —');
{
  check('list() drops a value that is not offered',
        REP.list('Polka').length === 0);
  check('list() sorts to display order',
        REP.list('Tribute,Originals,Covers').join(',') === 'Covers,Originals,Tribute',
        REP.list('Tribute,Originals,Covers').join(','));
  check('list() is case-insensitive', REP.list('covers').join(',') === 'Covers');
  check('text() reads for a human', REP.text('Tribute,Covers') === 'Covers, Tribute');
  check('appliesTo is Live Band only',
        REP.appliesTo('Live Band') && !REP.appliesTo('DJ') && !REP.appliesTo(''));
}

console.log(failures ? `\n${failures} FAILED` : '\nall ok');
process.exit(failures ? 1 : 0);
