/* "See Open Gigs" on a venue's public profile must show THAT venue's gigs.
 *
 * 2026-11-19, the owner: *"venue public profile page, the 'See Open Gigs'
 * button, takes user to the user account."*
 *
 * It did, and it could not have done anything else. The button pointed at
 * `artist-book-gigs.html?artist_id=<me>` — the artist's OWN calendar —
 * and that page reads only `artist_id` and `tab`. There is no venue
 * filter anywhere in it, so no amount of query string would have scoped
 * it to the venue whose page the artist had just been reading. They
 * landed on their own account showing every venue's gigs.
 *
 * The open nights are already on the profile page, in #sec-dates, already
 * marked open vs booked. The button goes there.
 *
 *   node tests/js/venue_profile_open_gigs_cta.js
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const JS = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-profile-v2.js'), 'utf8');
const HTML = fs.readFileSync(path.join(ROOT, 'app/venue-profile.html'), 'utf8');
const ARTIST_INIT = fs.readFileSync(
  path.join(ROOT, 'app/static/js/artist-book-gigs-init.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  — ' + extra : '')); }
}

console.log('— the button goes to this venue\'s gigs, not the artist\'s account —');
{
  const i = JS.indexOf('async function renderAction(');
  check('renderAction exists', i !== -1);
  const body = JS.slice(i, JS.indexOf('\n  }', i) + 4);
  const code = body.split('\n')
    .filter(l => !/^\s*\/\//.test(l)).join('\n');   // drop comment lines

  check('it no longer links to the artist calendar',
        !/artist-book-gigs\.html/.test(code),
        'that page has no venue filter, so it can only show the artist themselves');
  check('the open-gigs CTA targets the page\'s own gigs section',
        /href="#sec-dates"/.test(code));
  check('and that section exists in the markup',
        /id="sec-dates"/.test(HTML));
  check('a non-artist still gets the contact CTA',
        /href="#sec-contact"/.test(code));
}

console.log('\n— it does not promise gigs that are not there —');
{
  const i = JS.indexOf('async function renderAction(');
  const body = JS.slice(i, JS.indexOf('\n  }', i) + 4);
  check('the label is gated on a real open count',
        /openCount/.test(body) && /if \(!openCount\)/.test(body),
        'a button that scrolls to "No public dates" is worse than none');
  check('renderAction is given the gigs to count',
        /async function renderAction\(v, gigs\)/.test(JS));
  check('...and the caller passes them',
        /renderAction\(venue, gigs\)/.test(JS));
  // Order matters: renderDates sets present["sec-dates"], and the nav link
  // to that section has to exist before the button points at it.
  check('the gigs are rendered before the action is decided',
        JS.indexOf('renderDates(gigs);') < JS.indexOf('renderAction(venue, gigs)'));
}

console.log('\n— one definition of "open", not two —');
{
  // The list and the button must agree, or the count in the label
  // contradicts the rows underneath it.
  const occurrences = (JS.match(/g\.booked_slots_count < g\.total_slots_count/g) || []).length;
  check('the open-slot test is written exactly once', occurrences === 1,
        occurrences + ' copies');
  check('it is a named helper', /function isOpen\(g\)/.test(JS));
  check('the gig list uses it', /var open = isOpen\(g\);/.test(JS));
  const upc = (JS.match(/T00:00:00"\) >= today/g) || []).length;
  check('the upcoming-date test is written exactly once', upc === 1,
        upc + ' copies');
  check('it is a named helper', /function upcomingGigs\(gigs\)/.test(JS));
}

console.log('\n— the premise: the artist calendar really has no venue filter —');
{
  // If this ever stops being true, scoping the deep link becomes an
  // option again and this fix is worth revisiting.
  //
  // A param that NAMES a venue is not automatically the thing this
  // guards. 2026-11-22: `avail_venue` arrived with the digest's
  // "venues waiting on your availability" link, and it opens
  // `artist-availability-bulk.js`'s one-venue list -- dates to mark
  // availability FOR at a `venue_books` venue, not gigs to book. The
  // calendar is untouched; the overlay renders over the top. So the CTA
  // still has nowhere to send an artist.
  //
  // Classified rather than allow-listed, so a genuinely scoping param
  // cannot be waved through by adding its name. Mirrors
  // `_CALENDAR_PARAMS` in tests/test_venue_profile.py.
  const CLASSIFIED = {
    artist_id: false,    // which of the user's acts the page is for
    tab: false,          // which tab to open
    avail_venue: false,  // opens the availability overlay, not a filter
  };
  const params = [...ARTIST_INIT.matchAll(/params\.get\(['"]([a-z_]+)['"]\)/g)]
    .map(m => m[1]);
  const uniq = [...new Set(params)].sort();
  const unknown = uniq.filter(p => !(p in CLASSIFIED));
  check('every param the calendar reads is classified', unknown.length === 0,
        'unclassified: ' + unknown.join(',') + ' -- does a link using it '
        + "scope the calendar to ONE venue's bookable gigs?");
  const scoping = uniq.filter(p => CLASSIFIED[p]);
  check('none of them scopes the calendar to one venue',
        scoping.length === 0, scoping.join(','));
}

console.log('\n— the cache-buster —');
{
  const m = HTML.match(/venue-profile-v2\.js\?v=(\d+)/);
  check('venue-profile.html references a version', !!m);
  check('and it is past v38 (the broken one)', m && Number(m[1]) > 38,
        m ? 'v=' + m[1] : 'absent');
}

console.log(failures ? `\n${failures} FAILED` : '\nall ok');
process.exit(failures ? 1 : 0);
