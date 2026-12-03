/* "Book it now" on a date nobody can book, and the worse half of the same bug.
 *
 * 2026-11-21, the owner: *"get rid of the book this gig now language when
 * it doesn't make sense."*
 *
 * At a venue that books its own line-up (`booking_mode.VENUE_BOOKS`) every
 * booking door 409s -- `block_direct_booking` refuses all three -- and the
 * act's only move is to say which nights it can play. Two things in this
 * file were still written for the other mode:
 *
 *  1. `getGigHoverTitle` told the act to "book it now" on exactly the
 *     bubble it had not answered yet. Cosmetic, and the reported symptom.
 *
 *  2. `getGigClass` returned "blocked" for two reasons that are not gates
 *     here -- a revoked/denied preferred status, and the venue's frequency
 *     limit. That one is NOT cosmetic: the bulk availability list reads
 *     this same function for its per-row state, so a wrong "blocked"
 *     refuses a date `routes/waitlist.declare_availability` would have
 *     accepted. It checks the gig's state and the venue's suspension and
 *     nothing else, and `venue_lineup.finalize` has no frequency gate at
 *     all -- the venue may pick whoever it likes, however recently they
 *     played. The revoked case also contradicted mail we had already sent:
 *     `venue_preferred_revoked` tells the venue *"they can still mark
 *     themselves available for your dates."*
 *
 * Both functions are sliced out of the real file rather than booting the
 * page, so a change to either is a change to this test.
 *
 * Run: node tests/js/book_language_matches_mode.js
 */
const fs = require('fs');
const path = require('path');

const SRC = fs.readFileSync(
  path.resolve(__dirname, '../../app/static/js/artist.book-gigs.js'), 'utf8');

let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
/* A COUNT, not just the failure tally. This suite died mid-run on
   2026-12-02 (a sliced function calling a helper that was not sliced with
   it) and exited 0, because nothing had been marked failed -- so the
   crash was indistinguishable from a clean run. */
const EXPECTED_CHECKS = 13;
process.on('exit', () => {
  if (checks !== EXPECTED_CHECKS) {
    console.log('\nFAIL  ran ' + checks + ' checks, not ' + EXPECTED_CHECKS
                + ' -- did the suite throw?');
    process.exitCode = 1;
    return;
  }
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});

function sliceFn(src, name) {
  const at = src.indexOf('function ' + name + '(');
  if (at === -1) throw new Error('no ' + name);
  let i = src.indexOf('{', at), depth = 0;
  for (let j = i; j < src.length; j++) {
    if (src[j] === '{') depth++;
    else if (src[j] === '}') { depth--; if (!depth) return src.slice(at, j + 1); }
  }
  throw new Error('unbalanced ' + name);
}

/* The page state these two functions read. Everything is empty except the
   one axis a case is about, so a failure names its own cause. */
function sandbox(over) {
  const s = Object.assign({
    artistId: '38',
    artistData: { artist_type: 'Live Band', band_formats: 'Full Band' },
    myGigs: [],
    preferredVenues: [],
    venueBlastSettings: {},
    myWaitlistGigIds: new Set(),
    myWaitlistOfferGigIds: new Set(),
    myWaitlistOfferExpiry: {},
    freqBlocked: null,
    availability: new Set(),
  }, over || {});

  const win = {};
  win.window = win;
  win._myWaitlistGigIds = s.myWaitlistGigIds;
  win._myAvailabilityGigIds = s.availability;
  const scope = {
    artistId: s.artistId, artistData: s.artistData, myGigs: s.myGigs,
    preferredVenues: s.preferredVenues,
    venueBlastSettings: s.venueBlastSettings,
    myWaitlistGigIds: s.myWaitlistGigIds,
    myWaitlistOfferGigIds: s.myWaitlistOfferGigIds,
    myWaitlistOfferExpiry: s.myWaitlistOfferExpiry,
    isGigBlockedByFrequency: () => s.freqBlocked,
    isGigStartedToday: () => false,
    isGigEndPassed: () => false,
    window: win,
  };
  const names = Object.keys(scope);
  /* `_nightTakenByOthers` comes WITH `getGigClass`, which calls it
     (2026-12-02). Slicing one without the other throws
     `ReferenceError` on the first case that reaches the availability
     branch -- and a THROW is not a FAIL: this file's `process.on('exit')`
     only inspects the failure counter, so the suite died mid-run and
     said nothing, and a sweep that greps output rather than checking
     exit codes called it green. */
  const body = sliceFn(SRC, '_nightTakenByOthers') + '\n'
             + sliceFn(SRC, 'getGigClass') + '\n'
             + sliceFn(SRC, 'getGigHoverTitle') + '\n'
             + 'return { getGigClass: getGigClass, getGigHoverTitle: getGigHoverTitle };';
  // eslint-disable-next-line no-new-func
  return new Function(names.join(','), body).apply(null, names.map(n => scope[n]));
}

const GIG = (over) => Object.assign({
  id: 776, venue_id: 21, date: '2026-12-01', status: 'open',
  artist_type: 'Live Band', band_formats: 'Full Band',
  venue_books: 1,
}, over || {});

const FREQ = { blocked: true, daysRequired: 14, lastGigDate: '2026-11-25' };
const APPROVED = [{ venue_id: 21, status: 'approved' }];

/* ── 1. the tooltip, both modes ─────────────────────────────────────────── */
{
  const vb = sandbox({});
  const t = vb.getGigHoverTitle(GIG(), 'open');
  ok('venue_books open bubble does not say book',
     !/book/i.test(t), JSON.stringify(t));
  ok('venue_books open bubble says what the act CAN do',
     /can play/i.test(t), JSON.stringify(t));

  const t2 = vb.getGigHoverTitle(GIG({ venue_books: 0 }), 'open');
  ok('an ordinary venue still says book it now',
     /book it now/i.test(t2), JSON.stringify(t2));
}

/* ── 2. the frequency limit is not a gate on availability ──────────────── */
{
  const vb = sandbox({ preferredVenues: APPROVED, freqBlocked: FREQ });
  ok('venue_books + frequency-blocked is still answerable',
     vb.getGigClass(GIG()) === 'open', vb.getGigClass(GIG()));

  const ab = sandbox({ preferredVenues: APPROVED, freqBlocked: FREQ });
  ok('an ordinary venue still blocks on frequency',
     ab.getGigClass(GIG({ venue_books: 0 })) === 'blocked',
     ab.getGigClass(GIG({ venue_books: 0 })));
}

/* ── 3. revoked / denied preferred status likewise ─────────────────────── */
['revoked', 'denied'].forEach(st => {
  const vb = sandbox({ preferredVenues: [{ venue_id: 21, status: st }] });
  ok('venue_books + preferred ' + st + ' is still answerable',
     vb.getGigClass(GIG()) === 'open', vb.getGigClass(GIG()));

  const ab = sandbox({ preferredVenues: [{ venue_id: 21, status: st }] });
  ok('an ordinary venue still blocks on preferred ' + st,
     ab.getGigClass(GIG({ venue_books: 0 })) === 'blocked',
     ab.getGigClass(GIG({ venue_books: 0 })));
});

/* ── 4. the ban tooltip, which is the other place the word appeared ──── */
{
  /* Worth being exact about what this does and does not prove.
     `getGigClass` has NO branch for a ban or for a type/lineup mismatch --
     both of those live only in `getGigHoverTitle`'s "blocked" case, and
     nothing routes a ban there (a `preferredVenues` row reaches that case
     only via the revoked/denied check, which "banned" is not). So the ban
     reason is reachable today only as the text of an already-blocked
     bubble. It is still worded per mode, because this switch is also the
     bulk availability list's reason text and an unreachable branch is
     exactly how the wrong word comes back. Asserting the tooltip, not a
     class, so this test cannot pass on a condition that never runs. */
  const vb = sandbox({ preferredVenues: [{ venue_id: 21, status: 'banned' }] });
  const t = vb.getGigHoverTitle(GIG(), 'blocked');
  ok('a banned act at a hand-booking venue is not told about booking',
     /not permitted to perform/.test(t) && !/book/i.test(t), JSON.stringify(t));

  const ab = sandbox({ preferredVenues: [{ venue_id: 21, status: 'banned' }] });
  const t2 = ab.getGigHoverTitle(GIG({ venue_books: 0 }), 'blocked');
  ok('an ordinary venue still says not permitted to book',
     /not permitted to book/.test(t2), JSON.stringify(t2));
}

/* ── 5. the already-answered bubble keeps its own class ────────────────── */
{
  const vb = sandbox({ availability: new Set([776]) });
  ok('a declared date reads available-mine, not open',
     vb.getGigClass(GIG()) === 'available-mine', vb.getGigClass(GIG()));
}

/* ── 6. no tooltip in this switch tells a hand-booking act to book ─────── */
{
  const vb = sandbox({ preferredVenues: APPROVED,
                       myWaitlistGigIds: new Set(),
                       freqBlocked: FREQ });
  const classes = ['open', 'blocked', 'booked-mine', 'booked-other',
                   'started', 'pending-venue-approval', 'waitlist-pending',
                   'available-mine', 'pending-contract', 'blast-open'];
  const offenders = [];
  classes.forEach(c => {
    const t = vb.getGigHoverTitle(GIG(), c) || '';
    // "booked" is a state, not an instruction; only the imperative is wrong.
    if (/book (it|this|now)|book now/i.test(t)) offenders.push(c + ': ' + t);
  });
  ok('no venue_books tooltip carries a book instruction',
     offenders.length === 0, offenders.join(' | '));
}
