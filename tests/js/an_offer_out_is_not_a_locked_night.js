/**
 * An offer out does not lock the night for everybody else, and MY night
 * is blue again.
 *
 * 2026-12-02, the owner, in one message:
 *
 *   *"on the artist calendar, the gig bubbles for Aztec that have offers
 *   out show up Black, this isn't right. they are technically still
 *   collecting 'are you available' data, so we don't want to discourage
 *   artists from clicking on them. They should show green until they are
 *   officially booked which they show as Red. So, brings up another
 *   point, i fucked up the gig bubble colors earlier. Now I know why we
 *   had Blue as this artist's booked gigs, so they stand out from Red
 *   that show booked gigs with OTHER artists booked. So, let's change
 *   this back on artist page. when they have an offer out to them,
 *   blinking blue, when they book it, solid blue like before."*
 *
 * `getGigClass`'s first branch returned `'started'` -- the grey-black
 * struck-through paint -- for ANY gig with `hold_status` set. That paint
 * means "there is nothing you can do here", and the branch was written
 * for the case where that is true: a CANCELLATION rotation, where
 * `book_gig` and `book_slot` both 403 a held gig, so a green bubble would
 * be a Book button that cannot work.
 *
 * It is false for a line-up offer at a `venue_books` venue. Nobody books
 * anything there -- the only gesture is "I'm Available",
 * `declare_availability` takes it whatever the hold state is, and a
 * fallback for a decline is exactly what the venue wants. So the
 * discriminator is the venue's BOOKING MODE and not the hold, and the one
 * artist who still gets the locked base is the offeree, who has the blue
 * blink painted over it.
 *
 * Run: node tests/js/an_offer_out_is_not_a_locked_night.js
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');
const SRC = read('app/static/js/artist.book-gigs.js');
const HTML = read('app/artist-book-gigs.html');

const EXPECTED_CHECKS = 36;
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
  console.log(failed ? '\n' + failed + ' FAILED of ' + checks
                     : '\nALL PASS (' + checks + ')');
  process.exitCode = failed ? 1 : 0;
});

/* Brace-matched, never a fixed window or a def-to-def slice (CLAUDE.md). */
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

/* The real `getGigClass`, lifted out of the page with only the page state
   it reads supplied -- everything empty but the one axis each case is
   about, so a failure names its own cause. `holdOfferGigIds` is the set
   this fix turns on and the sibling suite's sandbox does not carry it. */
function sandbox(over) {
  const s = Object.assign({
    artistId: '38',
    myGigs: [],
    holdOffers: new Set(),
    waitlist: new Set(),
    availability: new Set(),
    preferredVenues: [],
    freqBlocked: null,
    started: false,
    ended: false,
  }, over || {});
  const win = {};
  win.window = win;
  win._myWaitlistGigIds = s.waitlist;
  win._myAvailabilityGigIds = s.availability;
  const scope = {
    artistId: s.artistId,
    myGigs: s.myGigs,
    holdOfferGigIds: s.holdOffers,
    preferredVenues: s.preferredVenues,
    isGigBlockedByFrequency: () => s.freqBlocked,
    isGigStartedToday: () => s.started,
    isGigEndPassed: () => s.ended,
    window: win,
  };
  const names = Object.keys(scope);
  /* `_nightTakenByOthers` comes WITH it: `getGigClass` calls it, and a
     slice of one without the other throws `ReferenceError` on the first
     case that reaches the availability branch -- which the harness
     reports as 11 checks instead of 25 rather than as a failure, so the
     check count guard above is what makes that legible. */
  const body = sliceFn(SRC, '_nightTakenByOthers') + '\n'
             + sliceFn(SRC, 'getGigClass') + '\nreturn getGigClass;';
  // eslint-disable-next-line no-new-func
  return new Function(names.join(','), body).apply(null, names.map(n => scope[n]));
}

/* The shape `GET /gigs` really returns. `total_slots_count` and
   `booked_slots_count` were in this fixture and are NOT selected by that
   endpoint -- they belong to `/api/artists/{id}/booked-gigs`. Carrying
   them here made two branches of `getGigClass` behave in the test the
   way they never do in production: the fix under test read them (and so
   answered "not taken" for every real gig), and the `status ===
   'booked'` branch downgraded a booked night to 'open' off a `0 of 2`
   that no payload contains. A fixture richer than the feed is a fixture
   that tests a different program. */
const HELD = (over) => Object.assign({
  id: 776, venue_id: 21, date: '2099-12-01', status: 'open',
  artist_type: 'Live Band', hold_status: 'active', venue_books: 1,
  slots: [],
}, over || {});

// ── 1. the bubble the owner was looking at ─────────────────────────────
{
  const g = sandbox({});
  ok('a held night at a venue_books venue is NOT the locked black',
     g(HELD()) !== 'started', g(HELD()));
  ok('it is green, so an artist is not discouraged from clicking it',
     g(HELD()) === 'open', g(HELD()));
  ok('and an exhausted rotation reads the same -- the night reopened',
     g(HELD({ hold_status: 'exhausted' })) === 'open',
     g(HELD({ hold_status: 'exhausted' })));
}

// ── 2. but the lock stays where it is real ─────────────────────────────
{
  /* THE CASE THE BRANCH EXISTS FOR. `book_gig` and `book_slot` both 403 a
     gig with `hold_status` in ('active','exhausted'), so at a venue the
     artist books directly a green bubble is a Book button that answers
     403 -- the gate-does-not-match-the-control bug, inverted. */
  const g = sandbox({});
  ok('an ordinary venue keeps the locked paint',
     g(HELD({ venue_books: 0 })) === 'started',
     g(HELD({ venue_books: 0 })));
  ok('absent venue_books is treated as an ordinary venue, not assumed',
     g(HELD({ venue_books: undefined })) === 'started',
     g(HELD({ venue_books: undefined })));
}

// ── 3. the offeree still gets the locked base + the blink over it ──────
{
  const g = sandbox({ holdOffers: new Set([776]) });
  ok('the act holding the offer keeps started, which the blink paints over',
     g(HELD()) === 'started', g(HELD()));
  /* And that is not an accident of the venue mode: it is the one artist
     for whom the night really is Accept-or-Decline only. */
  const g2 = sandbox({ holdOffers: new Set([776]) });
  ok('same at an ordinary venue',
     g2(HELD({ venue_books: 0 })) === 'started',
     g2(HELD({ venue_books: 0 })));
  const g3 = sandbox({ holdOffers: new Set([999]) });
  ok('an offer on ANOTHER gig does not lock this one',
     g3(HELD()) === 'open', g3(HELD()));
}

// ── 4. a booked slot on a held night still outranks all of it ──────────
{
  /* The pre-existing exception, kept: a hold can have one act accept
     while other slots cycle, and the act that just signed must not read
     its own night as locked-and-done. */
  const mine = [{ id: 776, artist_id: 38,
                  slots: [{ artist_id: 38, status: 'booked' }] }];
  const g = sandbox({ myGigs: mine, holdOffers: new Set([776]) });
  ok('my booked slot beats the offer branch',
     g(HELD()) === 'booked-mine', g(HELD()));
  const mine2 = [{ id: 776, artist_id: 38,
                   slots: [{ artist_id: 38, status: 'pending_contract' }] }];
  const g2 = sandbox({ myGigs: mine2 });
  ok('and my pending contract does too',
     g2(HELD()) === 'pending-contract-mine', g2(HELD()));
}

// ── 5. a FULL held night is red, which is what the owner asked for ─────
{
  const g = sandbox({});
  const full = HELD({
    status: 'booked',
    slots: [{ slot_id: 1, slot_number: 1, status: 'booked', artist_id: 99 }],
  });
  ok('fully booked reads as somebody else’s night',
     g(full) === 'booked' || g(full) === 'booked-other', g(full));
}

// ── 6. my own declared availability still shows through ────────────────
{
  const g = sandbox({ availability: new Set([776]) });
  ok('a night I have answered reads available-mine, not open',
     g(HELD()) === 'available-mine', g(HELD()));
}

// ── 6b. unless somebody else has the whole night ───────────────────────
{
  /* 2026-12-02, the owner, about Aztec's Dec 5: *"I marked it as I'm
     Available, but it's also currently booked by another artist, so
     should show Red gig bubble"*. The availability branch sits ABOVE the
     booked branch, and its comment claimed it ran "after the booked
     states" -- true of the two pending ones, which have their own
     branches higher up, and false of a plain booked night. So answering a
     night turned it teal and hid that it was gone.

     THE SECOND VERSION of these checks. The first fed the fixture
     `total_slots_count` / `booked_slots_count`, which `GET /gigs` DOES
     NOT SELECT -- they live on `/api/artists/{id}/booked-gigs`. So the
     fix read two undefined fields, answered "not taken" for every gig in
     production, and the test passed because it had invented its own
     payload. The owner found it the way anyone would: *"the gig from
     aztec on dec 5 is still not showing red even though it is booked."*

     Every case below is now staged with `slots`, which `list_gigs`
     attaches to every row unconditionally. The guard against the same
     mistake is the last check in this block: the payload shape is
     asserted against what the endpoint really sends. */
  const SLOT = (over) => Object.assign(
    { slot_id: 1, slot_number: 1, status: 'open', artist_id: null }, over);

  const g = sandbox({ availability: new Set([776]) });
  const full = { status: 'booked',
                 slots: [SLOT({ status: 'booked', artist_id: 99 })] };
  ok('a filled night outranks my own answer',
     g(HELD(full)) !== 'available-mine', g(HELD(full)));
  ok('and reads as somebody else\u2019s',
     ['booked', 'booked-other'].indexOf(g(HELD(full))) >= 0, g(HELD(full)));

  /* PART-booked is the case a blunt fix breaks: one act on a two-slot
     night still leaves work, and reddening it says "finished" about a
     slot the venue is still filling. */
  const part = { status: 'open',
                 slots: [SLOT({ slot_id: 1, status: 'booked', artist_id: 99 }),
                         SLOT({ slot_id: 2, slot_number: 2 })] };
  ok('a part-booked night still shows my answer',
     g(HELD(part)) === 'available-mine', g(HELD(part)));

  /* A pending contract or a same-day approval request holds the slot as
     firmly as a booking does -- the four statuses are one list, the same
     one `member_availability.COMMITTED_SLOT_STATUSES` holds server side. */
  for (const st of ['pending_contract', 'awaiting_venue_contract',
                    'pending_venue_approval']) {
    const held = { status: 'open',
                   slots: [SLOT({ status: st, artist_id: 99 })] };
    ok('a slot held as ' + st + ' counts as taken',
       g(HELD(held)) !== 'available-mine', g(HELD(held)));
  }

  /* The legacy single-slot shape: the act is on `gigs.artist_id` and the
     gig may have NO slot rows at all. */
  const legacy = { status: 'booked', slots: [], artist_id: 99 };
  ok('a legacy single-slot booking outranks it too',
     g(HELD(legacy)) !== 'available-mine', g(HELD(legacy)));

  /* And it must not fire on MY OWN booking. `isMyGig` above catches that
     from `myGigs` -- a SEPARATE fetch -- so this is the window between
     the two feeds landing, where calling the act's own night somebody
     else's would paint it red instead of blue. */
  const mineSlot = { status: 'booked',
                     slots: [SLOT({ status: 'booked', artist_id: 38 })] };
  ok('a slot booked by ME is not "taken by others"',
     g(HELD(mineSlot)) === 'available-mine', g(HELD(mineSlot)));
  const mineLegacy = { status: 'booked', slots: [], artist_id: 38 };
  ok('nor is my own legacy booking',
     g(HELD(mineLegacy)) === 'available-mine', g(HELD(mineLegacy)));

  /* THE CHECK THAT WOULD HAVE CAUGHT THE FIRST VERSION. The fields this
     function reads must be ones `GET /gigs` actually selects -- a filter
     reading a column its query never selected looks perfectly correct
     and filters nothing. */
  const fn = sliceFn(SRC, '_nightTakenByOthers');
  ok('it does not read a field the feed never sends',
     !/total_slots_count|booked_slots_count/.test(fn),
     'those two are on /api/artists/{id}/booked-gigs, not /gigs');
  ok('it reads the slots array, which list_gigs does attach',
     /gig\.slots/.test(fn));
}

// ── 7. the colours ─────────────────────────────────────────────────────
{
  /* Comments blanked first: the `booked-mine` rule's own prose quotes the
     colours it replaced, and the hold-offer edge's prose names
     `.booked-mine`. Tenth time a check in this repo has read its own
     explanation (CLAUDE.md). */
  const css = HTML.replace(/\/\*[\s\S]*?\*\//g,
                           (m) => m.replace(/[^\n]/g, ' '));
  const rule = (sel) => {
    const i = css.indexOf(sel);
    if (i < 0) throw new Error('no rule ' + sel);
    return css.slice(i, css.indexOf('}', i));
  };

  const mine = rule('.calendar .gig.booked-mine {');
  ok('my booked night is cyan again', /#00d9ff/.test(mine), mine.trim());
  ok('and not the venue calendar’s red',
     !/#ef4444/.test(mine) && !/#b91c1c/.test(mine), mine.trim());
  ok('with its black text back, since the fill is light',
     /#000000/.test(mine));

  const other = rule('.calendar .gig.booked-other {');
  ok('somebody else’s booked night is still red', /#ef4444/.test(other));
  ok('THE DISTINCTION: the two booked states are two fills',
     /#00d9ff/.test(mine) && !/#00d9ff/.test(other));

  /* The offer blink. Blue as asked, and NOT the same blue as booked-mine:
     a still screenshot cannot see an animation, so two states differing
     only by blinking are two states a report cannot tell apart -- four
     reports went on that in this repo already. */
  const code = SRC.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '))
                  .replace(/(^|[^:])\/\/[^\n]*/g, '$1');
  const i = code.indexOf("classList.add('hold-offer')");
  ok('the offer overlay is still applied', i > 0);
  const paint = code.slice(i, i + 400);
  ok('an offer out to me blinks BLUE, not purple',
     /#3b82f6/.test(paint) && !/#7c6bff/.test(paint), paint.slice(0, 160));
  ok('and it still blinks at all',
     /animation:\s*gig-blast-pulse/.test(paint));
  ok('the blink hue differs from the booked fill, so a still tells them apart',
     !/#00d9ff/.test(paint));
  ok('the blink map agrees with the paint',
     /return \{blink: true, color: '#3b82f6'\}/.test(code),
     'shouldBlinkForArtist still answers purple');

  const edge = rule('.calendar .gig.hold-offer ');
  ok('the hold-offer edge follows the blue it is drawn over',
     /#93c5fd/.test(edge), edge.trim());
  const mineEdge = rule('.calendar .gig.booked-mine  ');
  ok('and booked-mine’s edge followed its fill back to cyan',
     /#a5f3fc/.test(mineEdge), mineEdge.trim());

  /* The list row is painted by a JS accent map a thousand lines from the
     stylesheet, in another file -- the half a colour revert forgets. */
  const m = /gigClass === 'booked-mine'\s*\?\s*'(#[0-9a-fA-F]{3,8})'/.exec(code);
  ok('the day-list accent agrees with the bubble',
     !!m && m[1].toLowerCase() === '#00d9ff', m && m[1]);
}
