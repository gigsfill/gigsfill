/**
 * Both of an artist's answers are on the bubble, and the no is the SAME
 * colour crossed out.
 *
 * 2026-12-04, the owner: *"Fifty Proof, for aztec gigs marked 4th as
 * available and the 5th as unavailable. gig bubble on 5th still shows
 * green, so artist has no indication they responded. how can we make
 * this obvious?"* -- then, offered a slate fill, his own better answer:
 * *"what about coloring at the same as if the artist marked it as they
 * are available but put white stripes through it so it's like crossed
 * out?"*
 *
 * The bug was not the colour, it was that there WAS no class.
 * `window._myUnavailableGigIds` has been populated since 2026-12-02 (same
 * fetch as the availability set, so the two cannot disagree), and
 * `gig-modal.js` and `artist-availability-bulk.js` both read it -- but
 * `getGigClass` never did, so a night the act had refused fell through to
 * plain `open` and painted GREEN. Worst direction for this screen: green
 * means "there is work here", so the act's own no read as an open
 * invitation it had not yet answered, on the one screen where it had.
 *
 * WHY STRIPES AND NOT A COLOUR. The owner is colour-blind, so colour is
 * always the second cue here. Both bubbles are the act's OWN ANSWER, so
 * they belong to one colour and the difference is a PATTERN -- which is
 * the one cue that survives any colour vision, where slate-versus-teal is
 * exactly the comparison that does not. It also keeps this calendar's red
 * honest: the act's no is `#ef4444` everywhere else on the site, but HERE
 * that red is `booked-other` (a night somebody else has), and reusing it
 * would make "I said no" and "taken" the same bubble -- two different
 * facts needing two different actions.
 *
 * THE CHECKS ASK THE RULE, NOT THE HEX. The teal is read out of
 * `available-mine`'s own declaration and required to appear in the other,
 * so recolouring the yes and forgetting the no fails here rather than in
 * his browser -- `an_offer_out_is_not_a_locked_night.js` records that a
 * colour change on this calendar forgets two of its three sites.
 *
 * ── WHAT THIS CANNOT TELL YOU ───────────────────────────────────────
 * There is no browser and jsdom has no layout engine, so nothing below
 * sees a stripe. It reads the declaration the branch really builds and
 * the class the real `getGigClass` really returns. A green run is not a
 * screenshot.
 *
 * Run: node tests/js/an_answered_night_shows_its_answer.js
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');
const SRC = read('app/static/js/artist.book-gigs.js');
const PAGE = read('app/artist-book-gigs.html');

/* Comments blanked, newlines kept. The branch under test is explained in
   ~20 lines of prose directly above it that quote the colours, the class
   names and the rejected alternative by name, so an unstripped search
   finds the explanation and calls it the code -- the mistake CLAUDE.md
   records as having bitten twice. */
const code = (s) => s.replace(/\/\*[\s\S]*?\*\//g,
                              (m) => m.replace(/[^\n]/g, ' '))
                     .replace(/(^|[^:])\/\/[^\n]*/g, '$1');
const CODE = code(SRC);

const EXPECTED_CHECKS = 31;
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

/* Brace-matched, never a fixed window or a def-to-def slice (CLAUDE.md).
   The sibling suite's paint check uses a 400-char window; this one does
   not, because these two blocks sit next to each other and a window wide
   enough for one reaches into the other -- which would let the yes paint
   satisfy a check about the no. */
function fnBody(src, name) {
  const at = src.indexOf('function ' + name + '(');
  if (at === -1) throw new Error('no ' + name);
  let i = src.indexOf('{', at), depth = 0;
  for (let j = i; j < src.length; j++) {
    if (src[j] === '{') depth++;
    else if (src[j] === '}') { depth--; if (!depth) return src.slice(at, j + 1); }
  }
  throw new Error('unbalanced ' + name);
}

/* The body of `if (gigClass === '<cls>') { ... }` in the render pass. */
function paintFor(cls) {
  const at = CODE.indexOf("gigClass === '" + cls + "')");
  if (at === -1) throw new Error('no paint branch for ' + cls);
  let i = CODE.indexOf('{', at), depth = 0;
  for (let j = i; j < CODE.length; j++) {
    if (CODE[j] === '{') depth++;
    else if (CODE[j] === '}') { depth--; if (!depth) return CODE.slice(i, j + 1); }
  }
  throw new Error('unbalanced paint for ' + cls);
}

/* ── 1. the class exists at all -- the actual bug ────────────────────── */

{
  /* The real `getGigClass`, with only the page state it reads supplied.
     `_nightTakenByOthers` comes WITH it: `getGigClass` calls it, and a
     slice of one without the other throws on the first case that reaches
     the availability branch -- which the harness reports as a short check
     count rather than as a failure, so the guard above is what makes
     that legible. */
  function sandbox(over) {
    const s = Object.assign({
      artistId: '38', myGigs: [], holdOffers: new Set(),
      waitlist: new Set(), availability: new Set(), unavailable: new Set(),
      preferredVenues: [], freqBlocked: null, started: false, ended: false,
    }, over || {});
    const win = {};
    win.window = win;
    win._myWaitlistGigIds = s.waitlist;
    win._myAvailabilityGigIds = s.availability;
    win._myUnavailableGigIds = s.unavailable;
    const scope = {
      artistId: s.artistId, myGigs: s.myGigs,
      holdOfferGigIds: s.holdOffers, preferredVenues: s.preferredVenues,
      isGigBlockedByFrequency: () => s.freqBlocked,
      isGigStartedToday: () => s.started,
      isGigEndPassed: () => s.ended,
      window: win,
    };
    const names = Object.keys(scope);
    const body = fnBody(SRC, '_nightTakenByOthers') + '\n'
               + fnBody(SRC, 'getGigClass') + '\nreturn getGigClass;';
    // eslint-disable-next-line no-new-func
    return new Function(names.join(','), body)
             .apply(null, names.map((n) => scope[n]));
  }

  /* The shape `GET /gigs` really returns -- NOT `total_slots_count` /
     `booked_slots_count`, which that endpoint does not select and which
     made an earlier fixture test a different program. */
  const GIG = (over) => Object.assign({
    id: 801, venue_id: 21, date: '2099-12-05', status: 'open',
    artist_type: 'Live Band', venue_books: 1, slots: [],
  }, over || {});

  const no = new Set([801]);
  const yes = new Set([801]);

  ok('a night the act refused is NOT the plain open green -- the report',
     sandbox({ unavailable: no })(GIG()) !== 'open',
     sandbox({ unavailable: no })(GIG()));
  ok('it is its own class',
     sandbox({ unavailable: no })(GIG()) === 'unavailable-mine',
     sandbox({ unavailable: no })(GIG()));
  ok('a night nobody answered is still open',
     sandbox({})(GIG()) === 'open', sandbox({})(GIG()));
  ok('and the yes still reads available-mine',
     sandbox({ availability: yes })(GIG()) === 'available-mine',
     sandbox({ availability: yes })(GIG()));

  /* A missing set must not throw. `loadArtistAvailability` leaves it
     undefined until its first fetch answers, and the calendar paints
     before that -- the `_abgAllGigs` export bug of 12-02 is what happens
     when a module reads a global that is not there yet. */
  const bare = sandbox({ unavailable: undefined });
  ok('an undefined set paints open rather than throwing',
     bare(GIG()) === 'open', bare(GIG()));

  /* ── the outranking order, which is the same rule the yes follows ──
     A night somebody else filled outranks the act's own answer about it:
     the act reads its own answer as the state of the NIGHT, and a no
     over a taken night hides that the work is gone. The answer is not
     lost -- the bulk list keeps the row and the way to withdraw it. */
  const TAKEN = GIG({
    status: 'booked',
    slots: [{ slot_id: 1, slot_number: 1, status: 'booked',
              artist_id: 77, artist_name: 'Another Act' }],
  });
  ok('a night another act holds outranks this act\'s no',
     sandbox({ unavailable: no })(TAKEN) !== 'unavailable-mine',
     sandbox({ unavailable: no })(TAKEN));
  ok('and outranks the yes the same way -- one rule, not two',
     sandbox({ availability: yes })(TAKEN) !== 'available-mine',
     sandbox({ availability: yes })(TAKEN));

  /* `isMyGig` reads `myGigs`, a SEPARATE fetch -- not the `slots` on the
     `/gigs` row -- so staging this act's own booking means staging BOTH.
     A fixture that puts the act only in `slots` reports a pass about the
     wrong mechanism: `_nightTakenByOthers` excludes the viewer's own slot
     and then nothing else objects. The asymmetry matters in production
     too, because a paint between the two feeds landing is exactly when
     `isMyGig` is false for a night this act really holds. */
  const MINE = GIG({
    status: 'booked',
    slots: [{ slot_id: 1, slot_number: 1, status: 'booked',
              artist_id: 38, artist_name: 'Fifty Proof' }],
  });
  const asMine = { unavailable: no, myGigs: [{
    id: 801, artist_id: 38,
    slots: [{ slot_id: 1, artist_id: 38, status: 'booked' }] }] };
  ok('this act\'s OWN booking outranks its no',
     sandbox(asMine)(MINE) !== 'unavailable-mine', sandbox(asMine)(MINE));

  /* A live offer to THIS act is the one thing waiting on the artist, so
     it must not be buried under an older no. */
  ok('a live offer to this act outranks a no it left earlier',
     sandbox({ unavailable: no, holdOffers: new Set([801]) })(
       GIG({ hold_status: 'active' })) !== 'unavailable-mine');
}

/* ── 2. the paint: same teal, crossed out ────────────────────────────── */

{
  const yes = paintFor('available-mine');
  const nope = paintFor('unavailable-mine');

  /* The teal is READ OUT of the yes, so the two cannot be changed apart.
     A hardcoded hex here would pass while the yes moved on. */
  const teal = (yes.match(/#[0-9a-fA-F]{6}/g) || [])[0];
  ok('the yes paint declares a colour to share', !!teal, String(teal));
  ok('the no is painted in that SAME colour -- one answer, one hue',
     !!teal && nope.indexOf(teal) !== -1, teal + ' in no: '
     + String(!!teal && nope.indexOf(teal) !== -1));

  ok('the no is striped, which is the cue that survives colour blindness',
     /repeating-linear-gradient/.test(nope));
  ok('and the stripes are white, as asked',
     /rgba\(\s*255\s*,\s*255\s*,\s*255/.test(nope));
  ok('at -45deg, the angle both calendars already use for cancelled',
     /-45deg/.test(nope));
  ok('the yes is NOT striped, or the two answers look alike',
     !/repeating-linear-gradient/.test(yes));

  /* Teal keeps the majority of each band. A 50/50 hatch lightens the
     ground until the 0.7rem venue name stops being readable, which would
     trade one invisible answer for another. Read the two stop positions
     out of the gradient rather than pinning the numbers. */
  /* The gradient parsed into its four colour stops, IN ORDER. Two
     cheaper versions of this check were wrong in opposite ways: a bare
     /\d+px/ sweep over the whole declaration also collects the
     text-shadow's blur radii (it read `3px of 3px` against correct
     code), and a min/max over the gradient's own lengths cannot see a
     band whose two edges disagree -- `white 0..9px` beside `teal
     3px..13px` is a malformed hatch that min/max reports as a healthy
     3-of-13. Order is the whole content of the rule, so read it. */
  const grad = (nope.match(/repeating-linear-gradient\(([\s\S]*?)\)\s*!important/)
                || [])[1] || '';
  const segs = grad.replace(/'\s*\+\s*'/g, '')     /* the concatenation */
                   .split(/,(?![^(]*\))/)            /* not rgba's commas */
                   .map((x) => x.trim())
                   .filter((x) => x && !/^-?\d+deg$/.test(x));
  const px = (seg) => { const m = seg.match(/(-?\d+)px|\s(0)$/);
                        return m ? parseInt(m[1] || m[2], 10) : null; };
  ok('the gradient declares four colour stops', segs.length === 4,
     JSON.stringify(segs));
  ok('the white band ends where the colour begins -- one band edge, not '
     + 'two that disagree',
     segs.length === 4 && px(segs[1]) !== null && px(segs[1]) === px(segs[2]),
     segs.length === 4 ? px(segs[1]) + ' vs ' + px(segs[2]) : '-');
  ok('and the colour keeps most of the band, so the words stay readable',
     segs.length === 4 && px(segs[1]) * 2 < px(segs[3]),
     segs.length === 4 ? 'white ' + px(segs[1]) + 'px of '
                         + px(segs[3]) + 'px' : '-');

  ok('the words get their own ground over the stripes',
     /text-shadow/.test(nope));

  /* NOT struck through: `started` owns strike-through on this calendar
     and it means "nothing you can do here", while this is a decision the
     act can reverse in two clicks. */
  ok('it is not ALSO struck through -- that is `started`\'s meaning',
     !/line-through/.test(nope));

  /* No animation. A still screenshot cannot see one, so two states
     differing only by blinking are two states a bug report cannot tell
     apart -- and this one arrives by screenshot. */
  ok('and it does not blink', !/animation/.test(nope));

  ok('it stays clickable, since the answer is reversible',
     /cursor:\s*pointer/.test(nope));
  ok('and says so in the hover text',
     /div\.title\s*=/.test(nope)
     && /change your answer/i.test(nope), nope.slice(-120).trim());
}

/* ── 3. the cue that needs no colour at all ──────────────────────────── */

{
  /* The bubble text is an icon, a time and a venue name -- it never says
     who is playing, so on this calendar colour carries more than it
     should. A character prefix is the half a colour-blind reader, a
     greyscale screenshot and a screen reader all get. */
  const at = CODE.indexOf("gigClass === 'unavailable-mine' ?");
  ok('the no bubble carries a text prefix, not colour alone', at !== -1);
  const line = CODE.slice(at, CODE.indexOf('\n', at));
  ok('and it is a cross, pairing with the tick on the yes',
     /\\u2715|✕/.test(line), line.trim().slice(0, 60));
  ok('the yes keeps its tick', /\\u2713|✓/.test(CODE));

  /* Three sites, far apart, and a colour change on this calendar forgets
     the last two (CLAUDE.md). The day-list accent is the third. */
  ok('the day-list accent is the answer\'s colour too',
     /gigClass === 'unavailable-mine'\s*\?\s*'#0d9488'/.test(CODE));
}

/* ── 4. the edge, in the page's own map ──────────────────────────────── */

{
  const edge = (cls) => {
    const m = PAGE.match(new RegExp(
      '\\.calendar \\.gig\\.' + cls + '\\s*\\{[^}]*--gig-edge:\\s*(#[0-9a-fA-F]{3,6})'));
    return m ? m[1].toLowerCase() : null;
  };
  ok('the yes has an edge in the map', !!edge('available-mine'));
  ok('the no has one too -- a missing entry falls back to the default',
     !!edge('unavailable-mine'));
  ok('and they are the SAME edge: the stripes tell them apart, not a '
     + 'second signal saying the same thing',
     edge('available-mine') === edge('unavailable-mine'),
     edge('available-mine') + ' vs ' + edge('unavailable-mine'));

  /* The guard that makes the rest of this file worth anything: the fix
     is inert unless every page carrying this script serves a fresh copy
     (CLAUDE.md -- the cache-buster IS the deploy). */
  const vs = (PAGE.match(/artist\.book-gigs\.js\?v=(\d+)/g) || []);
  ok('the calendar page cache-busts this script', vs.length >= 1,
     JSON.stringify(vs));
}
