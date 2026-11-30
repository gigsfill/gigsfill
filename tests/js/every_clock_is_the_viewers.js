/**
 * The browser half of the UTC sweep, driven against the REAL
 * app/static/js/timezone-utils.js.
 *
 * `new Date().toISOString().slice(0, 10)` was being used to mean "today"
 * in four places, and `toISOString` is always UTC: from about 4pm Pacific
 * it answers TOMORROW. Every one of those comparisons was against
 * `gigs.date`, which is venue-local naive text, so for the last hours of
 * every day the venue's own screen called tonight's gig past -- filtered
 * out of the booked-nights list, moved into Completed Contracts, and (on
 * the artist side) a showcase deadline closing about eight hours early.
 *
 * The browser needs no venue lookup for this: it is already sitting in
 * the user's timezone. So the fix is `gfToday()`, built from the LOCAL
 * date parts.
 *
 * This file runs with TZ pinned by the caller, and fakes the clock, so it
 * discriminates at any real hour -- the same requirement the Python side
 * has (CLAUDE.md: three tests once failed only between 5pm and 1am
 * Pacific, and a vacuously-passing one is the same mistake inverted).
 */
/* Pinned here rather than left to the caller's environment: jsdom reads
 * the PROCESS timezone, so a run under UTC would have `gfToday()` and
 * `toISOString()` agree and every assertion below would pass without
 * testing anything. Set before the first Date is constructed. */
process.env.TZ = 'America/Los_Angeles';

const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const TZU = fs.readFileSync(
  path.join(ROOT, 'app/static/js/timezone-utils.js'), 'utf8');

let failures = 0;
function check(name, fn) {
  try {
    fn();
  } catch (e) {
    failures++;
    console.log('FAIL: ' + name + '\n   ' + (e && e.message));
  }
}
function eq(a, b, msg) {
  if (a !== b) throw new Error((msg || '') + ' expected ' + JSON.stringify(b)
    + ', got ' + JSON.stringify(a));
}

/* 02:00 UTC on a fixed day. In Los Angeles that is 18:00 the day BEFORE,
 * which is exactly the window the bug lived in. */
const INSTANT = Date.UTC(2026, 10, 30, 2, 0, 0);   // 2026-11-30T02:00Z
const UTC_DATE = '2026-11-30';
const LA_DATE = '2026-11-29';

function withClock(fn) {
  const dom = new JSDOM('<!doctype html><html><body></body></html>',
                         { runScripts: 'outside-only' });
  const w = dom.window;
  // Freeze "now" without touching date arithmetic: a Date built with no
  // arguments answers INSTANT, everything else behaves normally.
  const RealDate = w.Date;
  function FakeDate(...args) {
    if (args.length === 0) return new RealDate(INSTANT);
    return new RealDate(...args);
  }
  FakeDate.prototype = RealDate.prototype;
  FakeDate.UTC = RealDate.UTC;
  FakeDate.parse = RealDate.parse;
  FakeDate.now = () => INSTANT;
  w.Date = FakeDate;
  w.eval(TZU);
  return fn(w);
}

/* ── the helper ──────────────────────────────────────────────────────── */

check('gfToday answers the VIEWERS date, not UTCs', () => {
  withClock((w) => {
    if (typeof w.gfToday !== 'function') {
      throw new Error('gfToday is not exported from timezone-utils.js');
    }
    const got = w.gfToday();
    eq(got, LA_DATE, 'gfToday()');
    // And the thing it replaces, for contrast -- this is the bug.
    eq(new w.Date().toISOString().slice(0, 10), UTC_DATE,
       'the harness is not reproducing the disagreement');
    if (got === new w.Date().toISOString().slice(0, 10)) {
      throw new Error('gfToday still agrees with toISOString, so it is '
        + 'not reading the local parts');
    }
  });
});

check('gfToday pads a single-digit month and day', () => {
  // Built by concatenation around numbers, which is the shape that
  // silently produces '2026-1-5' and then compares wrong as a string.
  const dom = new JSDOM('', { runScripts: 'outside-only' });
  const w = dom.window;
  const RealDate = w.Date;
  function FakeDate(...a) {
    return a.length === 0 ? new RealDate(Date.UTC(2026, 0, 5, 20, 0))
                          : new RealDate(...a);
  }
  FakeDate.prototype = RealDate.prototype;
  FakeDate.UTC = RealDate.UTC; FakeDate.parse = RealDate.parse;
  FakeDate.now = () => Date.UTC(2026, 0, 5, 20, 0);
  w.Date = FakeDate;
  w.eval(TZU);
  const got = w.gfToday();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(got)) {
    throw new Error('gfToday is not zero-padded: ' + got);
  }
});

check('gfToday is a string that sorts against a gig date', () => {
  withClock((w) => {
    // The whole point: these are compared with `<` as strings.
    if (!(w.gfToday() < '2026-12-01')) throw new Error('ordering is wrong');
    if (!('2026-11-28' < w.gfToday())) throw new Error('ordering is wrong');
  });
});

/* ── the four call sites ask the helper ──────────────────────────────── */

const SITES = [
  ['app/static/js/venue.create-gigs.js', 'the Rate Artist past-gig gate'],
  ['app/static/js/venue-create-gigs-init.js', 'the booked-nights list'],
  ['app/static/js/venue.contracts.js', 'Pending vs Completed contracts'],
  ['app/static/js/artist-external-gigs.js', 'the showcase deadline'],
];

SITES.forEach(([rel, what]) => {
  check(what + ' uses gfToday, with a fallback', () => {
    const src = fs.readFileSync(path.join(ROOT, rel), 'utf8');
    // Comments are stripped first: every one of these carries a comment
    // QUOTING the old expression to explain what was wrong, and a
    // substring search would match the prose. CLAUDE.md records that
    // trap biting twice on the Python side.
    const code = src.split('\n')
      .filter(l => !l.trim().startsWith('//'))
      .join('\n');
    if (!/typeof gfToday === 'function'/.test(code)) {
      throw new Error(rel + ' does not ask for gfToday');
    }
    // The raw expression may survive ONLY as the fallback arm, i.e. on a
    // line that also mentions gfToday.
    code.split('\n').forEach((line, i) => {
      if (/new Date\(\)\.toISOString\(\)\.slice\(0, 10\)/.test(line)
          && !/gfToday/.test(line)) {
        throw new Error(rel + ':' + (i + 1)
          + ' still reads UTC for "today" outside the fallback: '
          + line.trim());
      }
    });
  });
});

/* ── and the deploy ──────────────────────────────────────────────────── */

check('every page that loads timezone-utils.js busts its cache', () => {
  // Without a `?v=`, a viewer's stale copy has no gfToday, the `typeof`
  // guard falls through to the UTC fallback, and the fix is silently
  // inert -- the exact shape of "the cache-buster IS the deploy".
  const pages = fs.readdirSync(path.join(ROOT, 'app'))
    .filter(f => f.endsWith('.html'));
  const bad = [];
  const versions = new Set();
  pages.forEach((pg) => {
    const html = fs.readFileSync(path.join(ROOT, 'app', pg), 'utf8');
    const m = html.match(/timezone-utils\.js(\?v=(\d+))?/);
    if (!m) return;
    if (!m[2]) bad.push(pg);
    else versions.add(m[2]);
  });
  if (bad.length) {
    throw new Error('these load timezone-utils.js with no cache-buster, so '
      + 'gfToday may never reach the viewer: ' + bad.join(', '));
  }
  if (versions.size !== 1) {
    throw new Error('pages disagree on the timezone-utils version: '
      + [...versions].join(', '));
  }
});

console.log('---- ' + failures + ' failing of 8 ----');
process.exit(failures ? 1 : 0);
