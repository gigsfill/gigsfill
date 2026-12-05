/* A gig that runs past midnight is still on, and for an hour it was on
 * neither calendar's clock.
 *
 * 2026-12-05, reported with the Gig In Progress lock: the lock, the
 * "Gig In Progress" title, the hidden Delete and the calendar's black
 * bubble all hang off `isGigStartedToday(g) && !isGigEndPassed(g)`, and
 * `isGigStartedToday` required the gig's date to be exactly TODAY. So a
 * night booked 11:00 PM - 1:00 AM answered:
 *
 *     23:30 on the gig date   started YES   ended NO    -> under way
 *     00:30 the next morning  started NO    ended NO    -> NEITHER
 *     01:30 the next morning  started NO    ended YES   -> over
 *
 * That middle row is the bug, and it is the hour the band is actually on
 * stage: every control the lock turns off came back live, and the
 * artist calendar stopped saying the night had begun. The direction
 * matters -- an under-inclusive clock here does not show a stale row, it
 * silently reports a live gig as nothing at all (CLAUDE.md's standing
 * note on this class).
 *
 * WHAT IS UNDER TEST. Three functions, two of them duplicated per page:
 * `gfGigRunsOvernight` (timezone-utils.js, the one shared spelling of
 * "wraps past midnight"), and `isGigStartedToday` / `isGigEndPassed` in
 * BOTH `venue.create-gigs.js` and `artist.book-gigs.js`. The sibling
 * rule is the point -- CLAUDE.md records a fix applied to one of these
 * two files and not the other staying live and latent for a day -- so
 * every behavioural case below runs against BOTH pages' copies and the
 * answers must match.
 *
 * WHY THE CLOCK IS FAKED. The hole is open only between midnight and
 * the gig's end, so a suite that used the real clock would test the
 * fixed behaviour for about an hour a day and the unfixed path for the
 * other twenty-three -- a suite that passes against the bug most of the
 * time. `Date` is replaced in the sandbox so every row is checked at
 * the instant that row is about.
 *
 * Run: node tests/js/a_night_that_runs_past_midnight_is_still_on.js
 */
/* Pinned before the first Date exists: these functions read LOCAL date
 * parts, and a run under UTC would still exercise them, but Pacific is
 * where the venues are and it is the zone the DST rows below are
 * computed in. */
process.env.TZ = 'America/Los_Angeles';

const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ROOT = path.resolve(__dirname, '..', '..');
const TZU = path.join(ROOT, 'app/static/js/timezone-utils.js');
const VENUE = path.join(ROOT, 'app/static/js/venue.create-gigs.js');
const ARTIST = path.join(ROOT, 'app/static/js/artist.book-gigs.js');
const PAGES = [
  path.join(ROOT, 'app/venue-create-gigs.html'),
  path.join(ROOT, 'app/artist-book-gigs.html'),
];
const EXPECTED_CHECKS = 42;

let pass = 0, fail = 0;
function ok(label, cond, got) {
  if (cond) { pass++; console.log('PASS  ' + label); }
  else { fail++; console.log('FAIL  ' + label + (got !== undefined ? '  ' + got : '')); }
}

/* ── brace-matched slice, never def-to-def ───────────────────────────── */
function fn(src, header) {
  const i = src.indexOf(header);
  if (i < 0) throw new Error('not found: ' + header);
  const open = src.indexOf('{', i);
  let depth = 0;
  for (let j = open; j < src.length; j++) {
    if (src[j] === '{') depth++;
    else if (src[j] === '}') { depth--; if (depth === 0) return src.slice(i, j + 1); }
  }
  throw new Error('unbalanced: ' + header);
}

const tzuSrc = fs.readFileSync(TZU, 'utf8');
const venueSrc = fs.readFileSync(VENUE, 'utf8');
const artistSrc = fs.readFileSync(ARTIST, 'utf8');

const SHARED = fn(tzuSrc, 'function gfGigRunsOvernight');

/* A sandbox per page, with the clock frozen at `nowMs`. */
function clockAt(pageSrc, nowMs) {
  const RD = Date;
  function FakeDate(...a) {
    /* A constructor that returns an object makes `new` yield it, so no
       `instanceof` dance is needed and every consumer gets a REAL Date
       to compare and call setHours on. */
    return a.length === 0 ? new RD(nowMs) : new RD(...a);
  }
  FakeDate.prototype = RD.prototype;
  FakeDate.now = () => nowMs;
  const ctx = { Date: FakeDate };
  vm.createContext(ctx);
  vm.runInContext(
    SHARED + '\n'
    + fn(pageSrc, 'function isGigStartedToday') + '\n'
    + fn(pageSrc, 'function isGigEndPassed') + '\n'
    + 'function __started(g) { return isGigStartedToday(g); }\n'
    + 'function __ended(g)   { return isGigEndPassed(g); }\n'
    + 'function __wraps(g)   { return gfGigRunsOvernight(g); }\n',
    ctx);
  return ctx;
}

/* Local-time epoch ms, built from parts so the pinned TZ applies. */
function at(y, m, d, h, mi) { return new Date(y, m - 1, d, h, mi, 0).getTime(); }

const OVERNIGHT = { date: '2026-12-04', start_time: '23:00', end_time: '01:00' };
const SAME_DAY  = { date: '2026-12-04', start_time: '19:00', end_time: '22:00' };
const NO_END    = { date: '2026-12-04', start_time: '23:00', end_time: null };
/* BOTH no-end shapes reach the browser -- a NULL column arrives as JSON
   null, a cleared form field as "". They are not interchangeable here:
   the comparison is on STRINGS, so `"null" <= "23:00"` is false by
   character code while `"" <= "23:00"` is true. A suite with only the
   null row cannot see a falsy guard being dropped, which is how a
   mutation of exactly that survived the first version of this file. */
const NO_END_EMPTY = { date: '2026-12-04', start_time: '23:00', end_time: '' };

/* ── 1. the hole, on both pages ──────────────────────────────────────── */
/* started, ended -- the pair, because every caller composes them and the
   two wrong answers are opposites: `started && !ended` is the lock,
   `started || ended` is the black bubble. */
const ROWS = [
  ['before the set, on the gig date',   OVERNIGHT, at(2026, 12, 4, 22,  0), false, false],
  ['during the set, before midnight',   OVERNIGHT, at(2026, 12, 4, 23, 30), true,  false],
  ['DURING THE SET, AFTER MIDNIGHT',    OVERNIGHT, at(2026, 12, 5,  0, 30), true,  false],
  ['after it ended, same morning',      OVERNIGHT, at(2026, 12, 5,  1, 30), false, true],
  ['a whole day later',                 OVERNIGHT, at(2026, 12, 6,  0, 30), false, true],
  ['the day before',                    OVERNIGHT, at(2026, 12, 3, 23, 30), false, false],
  /* The control: a night that does NOT wrap must answer exactly as it
     did before, or the widening has leaked into every ordinary gig. */
  ['a same-day night, next morning',    SAME_DAY,  at(2026, 12, 5,  0, 30), false, true],
  ['a same-day night, mid-set',         SAME_DAY,  at(2026, 12, 4, 20,  0), true,  false],
  ['a same-day night, before doors',    SAME_DAY,  at(2026, 12, 4, 18,  0), false, false],
  /* No end time is deliberately NOT overnight: `isGigEndPassed` falls
     back to the start, so it reads as over, and wrapping it would hold a
     timeless gig "in progress" for an extra day. */
  ['no end time, next morning',         NO_END,    at(2026, 12, 5,  0, 30), false, true],
  ['an EMPTY end time, next morning',   NO_END_EMPTY, at(2026, 12, 5, 0, 30), false, true],
];

ROWS.forEach(([label, gig, now, wantStarted, wantEnded]) => {
  const v = clockAt(venueSrc, now);
  const a = clockAt(artistSrc, now);
  ok('[venue] ' + label + ' -> started=' + wantStarted + ' ended=' + wantEnded,
     v.__started(gig) === wantStarted && v.__ended(gig) === wantEnded,
     'got started=' + v.__started(gig) + ' ended=' + v.__ended(gig));
  /* THE SIBLING RULE. Not "the artist page is also right" but "the two
     agree": a fix applied to one of these files and not the other is
     the failure CLAUDE.md records for this exact pair. */
  ok('[both] ' + label + ' -- the two pages agree',
     a.__started(gig) === v.__started(gig) && a.__ended(gig) === v.__ended(gig),
     'artist started=' + a.__started(gig) + ' ended=' + a.__ended(gig));
});

/* ── 2. the DST rows ─────────────────────────────────────────────────── */
/* `(todayMid - gigDay) / 86400000` is 1.0416 across the fall-back and
   0.9583 across the spring-forward, so a bare division answers "not
   yesterday" on both of the two nights a year it matters. Nov 1 2026 is
   the fall back, Mar 8 2026 the spring forward. */
{
  const fallBack = { date: '2026-11-01', start_time: '23:00', end_time: '01:00' };
  const v1 = clockAt(venueSrc, at(2026, 11, 2, 0, 30));
  ok('[dst] a 25-hour day: the night before is still yesterday',
     v1.__started(fallBack) === true && v1.__ended(fallBack) === false,
     'started=' + v1.__started(fallBack) + ' ended=' + v1.__ended(fallBack));

  const springFwd = { date: '2026-03-08', start_time: '23:00', end_time: '01:00' };
  const v2 = clockAt(venueSrc, at(2026, 3, 9, 0, 30));
  ok('[dst] a 23-hour day too',
     v2.__started(springFwd) === true && v2.__ended(springFwd) === false,
     'started=' + v2.__started(springFwd) + ' ended=' + v2.__ended(springFwd));

  const a1 = clockAt(artistSrc, at(2026, 11, 2, 0, 30));
  ok('[dst] and the artist page agrees on both',
     a1.__started(fallBack) === true
     && clockAt(artistSrc, at(2026, 3, 9, 0, 30)).__started(springFwd) === true);
}

/* ── 3. the shared predicate ─────────────────────────────────────────── */
{
  const c = clockAt(venueSrc, at(2026, 12, 5, 0, 30));
  ok('[wraps] an end at or before the start wraps', c.__wraps(OVERNIGHT) === true);
  ok('[wraps] a same-day night does not', c.__wraps(SAME_DAY) === false);
  ok('[wraps] no end time does not', c.__wraps(NO_END) === false);
  ok('[wraps] nor an empty end time, which compares as LESS than any '
     + 'real start time and so would wrap on a string test alone',
     c.__wraps(NO_END_EMPTY) === false);
  ok('[wraps] nor does a missing gig', c.__wraps(null) === false);
  /* Equal times are a data error either way; it reads as wrapping,
     which is the safe direction -- the night reads as under way (locked)
     rather than as nothing at all (every control live). */
  ok('[wraps] equal start and end wraps, the safe direction',
     c.__wraps({ date: '2026-12-04', start_time: '20:00', end_time: '20:00' }) === true);
}

/* ── 4. one spelling, and it is reachable ────────────────────────────── */
{
  const strip = (s) => s.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
  ok('[one] gfGigRunsOvernight is defined once, in timezone-utils.js',
     (tzuSrc.match(/function gfGigRunsOvernight/g) || []).length === 1
     && !/function gfGigRunsOvernight/.test(venueSrc)
     && !/function gfGigRunsOvernight/.test(artistSrc));
  ok('[one] and exported on window', /window\.gfGigRunsOvernight\s*=/.test(tzuSrc));

  /* The raw comparison is what drifted: it was written out in three
     places and absent from the fourth, which is the whole bug. Scoped to
     the two CLOCK predicates, not the whole file -- `venue.create-
     gigs.js`'s slot validator compares one slot's end against its own
     start to decide whether two SLOTS can overlap, which is a different
     question about different rows, and it is reached from the capture-
     phase save guard CLAUDE.md warns about for this file. Converting it
     would also change its answer for an empty time string, where
     `"" <= ""` is true and a falsy-guarded helper is false. */
  const raw = /end_time\s*<=\s*\w*\.?start_time/;
  [[venueSrc, 'venue'], [artistSrc, 'artist']].forEach(([src, who]) => {
    ok('[one] ' + who + ': neither clock predicate spells the comparison out',
       !raw.test(strip(fn(src, 'function isGigStartedToday')))
       && !raw.test(strip(fn(src, 'function isGigEndPassed'))));
  });

  [[venueSrc, 'venue'], [artistSrc, 'artist']].forEach(([src, who]) => {
    ok('[one] ' + who + ": both predicates consult the shared one",
       (fn(src, 'function isGigStartedToday').match(/gfGigRunsOvernight/g) || []).length >= 1
       && (fn(src, 'function isGigEndPassed').match(/gfGigRunsOvernight/g) || []).length >= 1);
    ok('[one] ' + who + ': behind a typeof guard, so a stale shared '
       + 'script falls back rather than throwing mid-render',
       /typeof gfGigRunsOvernight === 'function'/.test(fn(src, 'function isGigEndPassed')));
  });

  /* A typeof guard with a stale cache-buster is an inert fix -- CLAUDE.md
     records exactly this for `gfToday`, where nine pages carried no
     `?v=` at all. `timezone-utils.js` changed, so every page's version
     has to have moved WITH it, and the two calendars must agree. */
  const vers = PAGES.map((p) => {
    const m = fs.readFileSync(p, 'utf8').match(/timezone-utils\.js\?v=(\d+)/);
    return m ? parseInt(m[1], 10) : null;
  });
  ok('[v] both calendars bust the timezone-utils cache', vers.every((v) => v !== null),
     JSON.stringify(vers));
  ok('[v] and agree on the version', new Set(vers).size === 1, JSON.stringify(vers));
  ok('[v] which is past the gfToday-era 3, since the file changed again',
     vers[0] >= 4, String(vers[0]));
}

console.log('');
if (fail === 0 && pass !== EXPECTED_CHECKS) {
  console.log('FAIL  ran ' + pass + ' checks, not ' + EXPECTED_CHECKS);
  process.exit(1);
}
console.log(fail === 0 ? 'ALL PASS (' + pass + ')' : fail + ' FAILED');
process.exit(fail === 0 ? 0 : 1);
