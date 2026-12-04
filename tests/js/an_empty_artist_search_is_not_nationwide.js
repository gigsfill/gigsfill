/**
 * Clearing the artist search must not show every artist on the site.
 *
 * 2026-12-04, the owner, on the Search Artists panel after pressing
 * Clear Filters: *"make sure if user 'Clear Filters' and don't have a
 * City or Mile Radius entered, that we only show 100 miles radius. right
 * now, we show every aritst on the site, don't want that!"*
 *
 * THE CAUSE was not the default radius, it was the ORIGIN. The distance
 * stage lived entirely inside `if (cityCoords)`, so with no city typed
 * there was nothing to measure from and the whole stage was skipped --
 * `parseInt('') || 20` dutifully produced 20 and then nothing used it.
 * And Clear Filters blanks the city, which is pre-filled from the venue
 * on load, so one press took the search nationwide.
 *
 * So the fix is an origin: with no city typed, measure from the VENUE's
 * own town, resolved through the same `cities` list the typed city uses
 * (`GET /api/venues/{id}` carries no coordinates, and a second source
 * for one lookup is how two distances come to disagree).
 *
 * TWO DEFAULTS, deliberately. A typed city means "who is near THAT
 * town" and keeps the 20 it has always given; no city means "who is near
 * ME", where 100 -- the top of the field's own 1-100 range -- is the
 * widest reasonable answer rather than no answer at all.
 *
 * Sliced out of a 252KB IIFE rather than copied: a copy would pass
 * forever after the original changed, which is the whole reason the
 * other suites here slice too.
 *
 * Run: node tests/js/an_empty_artist_search_is_not_nationwide.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue.create-gigs.js'), 'utf8');

const EXPECTED_CHECKS = 15;
let failed = 0, checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name
              + (extra === undefined ? '' : '  ' + extra));
};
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

function slice(fnName) {
  let start = SRC.indexOf('function ' + fnName + '(');
  if (start < 0) throw new Error('not found: ' + fnName);
  if (SRC.slice(Math.max(0, start - 6), start) === 'async ') start -= 6;
  let i = SRC.indexOf('{', start), depth = 0;
  for (; i < SRC.length; i++) {
    if (SRC[i] === '{') depth++;
    else if (SRC[i] === '}') { depth--; if (!depth) return SRC.slice(start, i + 1); }
  }
  throw new Error('unbalanced: ' + fnName);
}

const FN = slice('applyFilters');
ok('sliced the real applyFilters',
   FN.includes('cityCoords') && FN.includes('mileRadius'),
   FN.length + ' chars');

/* Great-circle miles, the same formula the page uses. Sliced too, so a
   change to one cannot leave this test measuring differently. */
const DIST = slice('calculateDistance');
ok('and the real distance function', DIST.includes('Math.'), DIST.length + '');

const dom = new JSDOM('<!doctype html><body></body>', { url: 'https://g.test/' });

/* Shawnee KS and three acts: one in town, one ~37 miles out, one 1300
   miles away in Ventura CA. The middle one is what separates "100 miles"
   from "20 miles", and the far one is what separates "100 miles" from
   "everybody". */
const CITIES = [
  { city: 'shawnee', lat: 39.0175, lon: -94.8058 },
  { city: 'topeka', lat: 39.0558, lon: -95.6890 },
  { city: 'ventura', lat: 34.2746, lon: -119.2290 },
  /* Nothing is near Fairbanks, which is what the empty-state checks
     need: pointing them at a town an act actually lives in means
     `narrowed` is never empty and the reason string is never set. */
  { city: 'fairbanks', lat: 64.8378, lon: -147.7164 },
];
/* DJs, not Live Bands, and that is not arbitrary. `applyFilters`'
   pill stage blocks a Live Band whenever no Lineup AND no Style pill is
   active (`_liveBandBlocked`), so a Live-Band fixture with stub pills
   comes back empty no matter what the distance stage decided -- which is
   exactly how the first draft of this suite failed every check while the
   code under test was correct. A DJ skips the lineup/style gates
   entirely, leaving distance as the only thing being measured. */
const ACTS = [
  { id: 1, name: 'In Town',  city: 'Shawnee', latitude: 39.0175, longitude: -94.8058, artist_type: 'DJ' },
  { id: 2, name: 'An Hour',  city: 'Topeka',  latitude: 39.0558, longitude: -95.6890, artist_type: 'DJ' },
  { id: 3, name: 'Far Away', city: 'Ventura', latitude: 34.2746, longitude: -119.2290, artist_type: 'DJ' },
];

function run({ city = '', radius = '', venueCity = 'Shawnee',
               cityList = CITIES } = {}) {
  const w = dom.window;
  const env = {
    searchArtistInput: { value: '' },
    searchCityInput: { value: city },
    mileRadiusInput: { value: radius },
    allArtists: ACTS.slice(),
    cities: cityList,
    venueData: venueCity ? { city: venueCity } : null,
    filteredArtists: [],
    _vcgEmptyReason: '',
    _vcgLastAutoPopKey: '',
    /* One active type pill, or the stage after the distance filter
       short-circuits to an empty list and every assertion below reads as
       a distance failure. */
    artistTypeButtons: [{ dataset: { active: 'true', type: 'DJ' } }],
    bandFormatButtons: [],
    shown: null,
    warned: [],
  };
  /* The pill stage and the auto-populate are stubbed: this suite is
     about the DISTANCE stage, and both of those only ever narrow
     further. `displayArtists` captures what the function decided. */
  const body = `
    let _vcgEmptyReason = env._vcgEmptyReason;
    let _vcgLastAutoPopKey = env._vcgLastAutoPopKey;
    let filteredArtists = env.filteredArtists;
    const searchArtistInput = env.searchArtistInput;
    const searchCityInput = env.searchCityInput;
    const mileRadiusInput = env.mileRadiusInput;
    const allArtists = env.allArtists;
    const cities = env.cities;
    const venueData = env.venueData;
    const artistTypeButtons = env.artistTypeButtons;
    const bandFormatButtons = env.bandFormatButtons;
    const _vcgAutoPopulateFromArtists = () => {};
    const displayArtists = () => {
      env.shown = filteredArtists.slice();
      env.reason = _vcgEmptyReason;
    };
    const document = { querySelectorAll: () => [] };
    const console = { warn: (m) => env.warned.push(String(m)) };
    ${DIST}
    ${FN}
    applyFilters();
  `;
  // eslint-disable-next-line no-new-func
  new Function('env', body)(env);
  return env;
}

const names = (e) => (e.shown || []).map(a => a.name).sort().join(',');

/* ── the reported bug ─────────────────────────────────────────────────── */
{
  const e = run({ city: '', radius: '' });
  ok('[no city, no radius] the 1300-mile act is NOT shown',
     !names(e).includes('Far Away'), names(e));
  ok('[no city, no radius] and it is not every artist on the site',
     (e.shown || []).length < ACTS.length, names(e));
  ok('[no city, no radius] 100 miles reaches the 37-mile act',
     names(e) === 'An Hour,In Town', names(e));
}

/* ── the two defaults ─────────────────────────────────────────────────── */
{
  /* A typed city keeps the tight 20 it has always given: the 37-mile act
     drops out. This is the half that must NOT change. */
  const e = run({ city: 'shawnee', radius: '' });
  ok('[city typed, no radius] still 20 miles, not 100',
     names(e) === 'In Town', names(e));
}
{
  const e = run({ city: '', radius: '25' });
  ok('[no city, radius 25] measures 25 from the VENUE, not nothing',
     names(e) === 'In Town', names(e));
}
{
  const e = run({ city: '', radius: '100' });
  ok('[no city, radius 100] same as the default', names(e) === 'An Hour,In Town',
     names(e));
}

/* ── the origin is the venue's own town ───────────────────────────────── */
{
  /* Move the venue to Ventura and the near acts drop out instead -- which
     proves the origin is the venue and not a hardcoded Shawnee. */
  const e = run({ city: '', radius: '', venueCity: 'Ventura' });
  ok('[venue in Ventura] only the Ventura act is within 100 miles',
     names(e) === 'Far Away', names(e));
}
{
  const e = run({ city: 'ventura', radius: '' });
  ok('[city typed] the typed city still wins over the venue',
     names(e) === 'Far Away', names(e));
}

/* ── the edges ────────────────────────────────────────────────────────── */
{
  /* The venue's town is not in the list, so there is no origin. The list
     stays national -- nothing better is possible -- but it SAYS so,
     because this is the one path that still does the reported thing. */
  const e = run({ city: '', radius: '', cityList: [{ city: 'topeka', lat: 39.0558, lon: -95.689 }] });
  ok('[venue unplaceable] it warns rather than going quietly national',
     e.warned.some(m => /cannot place venue city/i.test(m)),
     JSON.stringify(e.warned));
}
{
  const e = run({ city: '', radius: '', venueCity: null });
  ok('[no venue data] does not throw', Array.isArray(e.shown));
}
{
  /* An act with no coordinates is KEPT, not dropped: the panel exists to
     find acts, and hiding one because it never typed a city is the
     under-inclusive failure. Same fail-open direction as
     `within_radius_sql`. */
  const e = (() => {
    const saved = ACTS[2];
    /* DJ, like the rest: a Live Band here is dropped by the pill stage
       and reads as a distance failure. */
    ACTS[2] = { id: 3, name: 'No Coords', city: '', artist_type: 'DJ' };
    const r = run({ city: '', radius: '' });
    ACTS[2] = saved;
    return r;
  })();
  ok('[act with no coordinates] is kept, not hidden',
     names(e).includes('No Coords'), names(e));
}

/* ── the empty state names the origin it measured from ───────────────── */
{
  const e = run({ city: '', radius: '50', venueCity: 'Fairbanks' });
  ok('[nothing in range] the reason names the radius',
     /within 50 miles/.test(e.reason || ''), e.reason);
  /* The empty-state sentence used to interpolate `cityFilter`, which is
     EMPTY on this path -- it would have read "No artists within 50 miles
     of ." So the message takes `originLabel`, which is the venue's town
     when no city was typed. */
  ok('[nothing in range] and names the VENUE town, not an empty string',
     /of Fairbanks/i.test(e.reason || ''), e.reason);
}
