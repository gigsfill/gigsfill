/**
 * What an artist is told about an offer's deadline.
 *
 * 2026-11-25, the owner, forwarding the offer email: *"artist email,
 * location still bad..."*. The Address row was already fixed; reading
 * the rest of that email turned up the deadline, which three surfaces
 * were each getting wrong in their own way now that the window is
 * venue-chosen (2026-11-23, the owner: *"24 hours is too fast. the user
 * might be ok with 2 weeks!"*):
 *
 *   * the email template said "24 hours" as LITERAL TEXT;
 *   * the venue's waitlist banner said "167 hours to respond";
 *   * and this one, the act's own calendar, said "167 hours to book"
 *     AND parsed the stored naive-UTC expiry as LOCAL -- so a Pacific
 *     act was told it had eight hours MORE than it did. That is the
 *     dangerous direction: an act can click a dead link believing the
 *     offer is live.
 *
 * Nothing here is a source-text check. The real `getGigHoverTitle` is
 * sliced out and RUN, in a venue's timezone, against injected expiries.
 *
 * Run: node tests/js/the_offer_deadline_is_one_sentence.js
 */
/* Before any Date is constructed: node re-reads TZ per call, and UTC is
   the one zone in which the bug under test is invisible (CLAUDE.md,
   three clocks -- every US venue is 5-8 hours behind this droplet). */
process.env.TZ = 'America/Los_Angeles';

const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const ABG = fs.readFileSync(
  path.join(ROOT, 'app/static/js/artist.book-gigs.js'), 'utf8');
const TZU = fs.readFileSync(
  path.join(ROOT, 'app/static/js/timezone-utils.js'), 'utf8');
const ROW = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-lineup-row.js'), 'utf8');

let failures = 0;
let ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}

/* Brace-matched, never a fixed window and never def-to-def (CLAUDE.md). */
function slice(src, fnName) {
  const i = src.indexOf('function ' + fnName);
  if (i < 0) throw new Error('no function ' + fnName);
  let depth = 0, start = -1;
  for (let j = src.indexOf('{', i); j < src.length; j++) {
    if (src[j] === '{') { if (!depth) start = j; depth++; }
    else if (src[j] === '}') { depth--; if (!depth) return src.slice(i, j + 1); }
  }
  throw new Error('unbalanced ' + fnName);
}

/* The page's own helpers, not stand-ins: `parseUTC`/`_utcMs` are what
   both calendars load, and `remainingText` is the shared speller. */
const win = {};
new Function('window', ROW)(win);
const tz = new Function(
  slice(TZU, 'parseUTC') + '\n' + slice(TZU, '_utcMs') + '\n; return _utcMs;')();

const hover = new Function(
  'artistId', 'myWaitlistOfferGigIds', 'myWaitlistOfferExpiry',
  'myWaitlistGigIds', '_utcMs', 'window',
  slice(ABG, 'getGigHoverTitle') + '\n; return getGigHoverTitle;');

/* A stored timestamp, the way the database holds it: naive, UTC, no
   offset suffix, space separator. */
function stored(hoursFromNow) {
  return new Date(Date.now() + hoursFromNow * 3600000)
    .toISOString().replace('T', ' ').slice(0, 19);
}

function titleFor(expiry, gigId) {
  const gid = gigId || 7;
  const fn = hover('3', new Set([gid]),
                   expiry === undefined ? {} : { [gid]: expiry },
                   new Set(), tz, win);
  return fn({ id: gid, venue_id: 1 }, 'waitlist-pending');
}

console.log('— the window the venue actually chose —');
{
  const wk = titleFor(stored(168));
  check('a week-long offer reads as a week', /1 week to book/.test(wk), wk);
  check('and never as a count of hours', !/\d+ hours to book/.test(wk), wk);

  const day = titleFor(stored(24));
  check('a 24-hour offer still reads as 24 hours',
        /24 hours to book/.test(day), day);
  /* The whole point of the UTC parse. Read as local, a Pacific browser
     puts this instant eight hours later and the sentence says 32. */
  check('...and not as the venue-offset-inflated 32',
        !/3[0-9] hours/.test(day), day);

  const two = titleFor(stored(48));
  check('48 hours reads as 2 days', /2 days to book/.test(two), two);
}

console.log('\n— the last few hours are a clock time, not a duration —');
{
  const soon = titleFor(stored(2));
  check('an offer inside three hours names the hour',
        /until \d{1,2}:\d{2}/.test(soon), soon);
  /* Pacific, so the hour printed must be the UTC instant converted --
     the same `_utcMs` as above, not a re-parse. */
  const expected = new Date(Date.now() + 2 * 3600000)
    .toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  check('and names the right hour in the venue\'s clock',
        soon.indexOf(expected) !== -1, soon + ' want ' + expected);
}

console.log('\n\u2014 an expiry in the past is not a deadline \u2014');
{
  const gone = titleFor(stored(-2));
  check('a lapsed offer says so', /has closed/.test(gone), gone);
  check('and never counts down past zero',
        !/until/.test(gone) && !/-\d/.test(gone), gone);
  check('the speller refuses it too',
        win.gfLineupRow.remainingText(-2) === 'no time left');
  check('...and the boundary itself',
        win.gfLineupRow.remainingText(0) === 'no time left');
}

console.log('\n\u2014 a deadline it cannot read is not a deadline \u2014');
{
  const none = titleFor(undefined);
  check('no expiry: the sentence drops the deadline',
        /Check your email to book/.test(none), none);
  const junk = titleFor('not-a-timestamp');
  check('an unparseable expiry does the same, never "NaN hours"',
        !/NaN/.test(junk) && /Check your email to book/.test(junk), junk);
}

const MIN_CHECKS = 13;
if (ran < MIN_CHECKS) {
  console.log('\nONLY ' + ran + ' of ' + MIN_CHECKS + ' assertions ran');
  process.exitCode = 1;
} else if (failures) {
  console.log('\n' + failures + ' FAILED');
  process.exitCode = 1;
} else {
  console.log('\nALL PASS');
}
