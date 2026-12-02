/**
 * The hover card says what EACH slot is doing, and an offer out is not
 * an open slot.
 *
 * 2026-12-02, the owner, on the venue calendar: *"hovering on gig bubble
 * that has an offer out to artist, at the top says 'Open - 2 slots'.
 * Let's show each slot as it's own line on hover at the top. Slot 1:
 * Open, then below have 'Slot 2: Pending Offer - Test Artist New'"*,
 * then *"do the same for Artist Calendar also, make it consistent"*.
 *
 * TWO FAULTS IN ONE LINE. The header was a SUMMARY -- "Open — 2 slots"
 * -- which is wrong the moment the slots disagree with each other, which
 * is every night with an offer out on one of them. And the card could
 * not have known anyway: a slot with an offer out is `status='open'`
 * with a `source='hold'` waitlist row pointing at it, so every branch
 * read it as Open. That is the 2026-11-24 `source='hold'` blindness in
 * its last unfixed surface, and the same worst shape -- an accurate
 * column stating the opposite of the truth, on a slot nobody can book.
 *
 * ONE FILE, THREE PAGES. `gig-hover-card.js` is loaded by
 * venue-create-gigs, artist-book-gigs and public-gigs, so "make it
 * consistent" is satisfied by the shared file rather than by a second
 * implementation -- and the cache-buster check below covers all three,
 * because a fix served to two of them is the shape this repo keeps
 * finding.
 *
 * PRIVACY IS IN THE DATA, NOT IN A FLAG HERE. The venue's feed selects
 * `offered_artist_name`; the artist-facing `/gigs` answers only
 * `offer_out` / `offer_is_mine`, because another act's private
 * invitation is not this viewer's to read. The card renders whichever
 * it was given and invents nothing, so the checks below assert it
 * cannot print a name it was not handed.
 *
 * NOT WHAT THIS CHECKS: how it looks. jsdom has no layout engine. The
 * layout was measured in headless Chromium at the card's real 334px
 * inner width with the app's global `border-box`, and every state --
 * including a 44-character band name -- came back `scrollWidth ===
 * clientWidth`. That measurement is not repeatable here and is not
 * claimed.
 *
 * Run: node tests/js/each_slot_says_what_it_is.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const JS = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gig-hover-card.js'), 'utf8');
const CSS = fs.readFileSync(
  path.join(ROOT, 'app/static/css/gig-hover-card.css'), 'utf8');
const PAGES = ['app/venue-create-gigs.html', 'app/artist-book-gigs.html',
               'app/public-gigs.html'];

const EXPECTED_CHECKS = 49;
let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name
              + (extra === undefined ? '' : '  ' + extra));
};
process.on('unhandledRejection', (e) => {
  console.log('FAIL  unhandled rejection: ' + (e && e.stack || e));
  process.exit(1);
});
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

const dom = new JSDOM(
  '<!doctype html><html><body></body></html>',
  { url: 'http://localhost/app/venue-create-gigs.html?venue_id=21',
    runScripts: 'outside-only', pretendToBeVisual: true });
const w = dom.window;
/* The module no-ops itself on a coarse pointer, and jsdom's matchMedia
   would answer `matches: false` for everything anyway -- stubbed
   explicitly so a change to that guard cannot silently disable the whole
   suite into a pass. */
w.matchMedia = () => ({ matches: false,
                        addEventListener() {}, removeEventListener() {} });
/* The card resolves artist names to vanity URLs after render. Nothing
   here depends on the answer, but an unstubbed `fetch` throws INSIDE
   renderCard and the card never appears -- which reads as a content
   failure rather than a missing stub. */
w.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
w.eval(JS);

const sleep = (ms) => new Promise(r => setTimeout(r, ms));

/* Drive the REAL attach + hover, then read the card out of the DOM. */
async function card(gig) {
  const anchor = w.document.createElement('div');
  w.document.body.appendChild(anchor);
  w.attachGigHoverCard(anchor, gig);
  anchor.dispatchEvent(new w.MouseEvent('mouseenter', { bubbles: true }));
  await sleep(320);
  const el = w.document.querySelector('body > .gf-gig-hover-card');
  const html = el ? el.innerHTML : '';
  const text = el ? el.textContent.replace(/\s+/g, ' ').trim() : '';
  /* The HEADER's own text. `textContent` of the whole card runs the
     elements together -- "OpenThu, Dec 3 2026" -- so `\bOpen\b` never
     matches and an assertion about the header silently tests nothing. */
  const hdrEl = el && el.querySelector('.gf-ghc-header');
  const header = hdrEl ? hdrEl.textContent.replace(/\s+/g, ' ').trim() : '';
  /* And its CLASS. `isOpenHere` drives `gf-ghc-open-header` (the green
     styling) and NOTHING else, so a mutant that stopped it noticing an
     offer left the words right and the colour wrong -- invisible to
     every text assertion here. That mutant survived the first run. */
  const openStyled = !!(hdrEl && hdrEl.classList.contains('gf-ghc-open-header'));
  anchor.dispatchEvent(new w.MouseEvent('mouseleave', { bubbles: true }));
  await sleep(240);
  anchor.remove();
  return { el, html, text, header, openStyled };
}

const base = {
  id: 780, date: '2026-12-03', status: 'open', is_draft: 0,
  venue_name: 'The Aztec Shawnee Theater', artist_type: 'Live Band',
};
const openSlot = {
  slot_number: 1, start_time: '19:00', end_time: '21:00',
  status: 'open', artist_type: 'Live Band',
};

(async () => {
  // ── the venue's view: the act is named ──────────────────────────────
  {
    const { text, html } = await card(Object.assign({}, base, { slots: [
      openSlot,
      { slot_number: 2, start_time: '21:00', end_time: '23:00',
        status: 'open', artist_type: 'Live Band',
        offered_artist_name: 'Test Artist New', offered_artist_id: 38 },
    ]}));
    ok('each slot is named by number', /Slot 1/.test(text) && /Slot 2/.test(text),
       text);
    /* 2026-12-02: *"get rid of the icons in the multi slot lines"*. */
    ok('and carries no type icon', !/gf-ghc-slot-icon/.test(html),
       (html.match(/gf-ghc-slot-icon/g) || []).length + ' icons');
    ok('the open one says Open', /Slot 1\s*7pm – 9pm\s*Open/.test(text), text);
    ok('the offered one says Pending Offer',
       /Slot 2[^|]*Pending Offer/.test(text), text);
    ok('and names the act, because this is the venue\'s own business',
       /Pending Offer\s*Test Artist New/.test(text), text);
    ok('the offered act is a link, like every other name on this card',
       /data-artist-id="38"/.test(html) || /gf-ghc-artist-link/.test(html),
       html.slice(0, 200));
    /* The sentence this replaced. */
    ok('the "Open — N slots" summary is gone',
       !/Open — 2 slots/.test(text) && !/2 slots/.test(text), text);
    ok('the offer tag carries its own class, not the pending-contract one',
       /gf-ghc-slot-tag-offer/.test(html) && !/slot-tag-pending/.test(html),
       html.match(/gf-ghc-slot-tag[^"]*/g));
  }

  // ── the artist's view: the same shape, no name ──────────────────────
  {
    const { text, html } = await card(Object.assign({}, base, { slots: [
      Object.assign({}, openSlot, { offer_out: 0 }),
      { slot_number: 2, start_time: '21:00', end_time: '23:00',
        status: 'open', artist_type: 'Live Band',
        offer_out: 1, offer_is_mine: 0 },
    ]}));
    ok('an artist sees the same per-slot shape',
       /Slot 1/.test(text) && /Slot 2/.test(text), text);
    ok('and that slot 2 has an offer out', /Pending Offer/.test(text), text);
    /* THE PRIVACY CHECK. The feed gave no name, so the card must have
       none to print -- and must not fall back to inventing one. */
    ok('but NOT who holds it',
       !/Test Artist New/.test(text) && !/artist-id/.test(html), text);
    ok('nor the word You, which is not true for someone else\'s offer',
       !/\bYou\b/.test(text), text);
    /* 2026-12-02, the owner: *"it should just show 'Pending Offer -
       TBD', so artists can't see other pending offers to other
       artists"*. A bare tag reads as a name that failed to load; TBD
       says the answer is withheld. */
    ok('it says TBD in place of the name',
       /Pending Offer\s*TBD/.test(text), text);
    ok('slot 1 is still plainly open', /Slot 1\s*7pm – 9pm\s*Open/.test(text), text);
  }

  // ── the artist's own offer ──────────────────────────────────────────
  {
    const { text } = await card(Object.assign({}, base, { slots: [
      Object.assign({}, openSlot, { offer_out: 0 }),
      { slot_number: 2, start_time: '21:00', end_time: '23:00',
        status: 'open', artist_type: 'Live Band',
        offer_out: 1, offer_is_mine: 1 },
    ]}));
    ok('an offer to ME says so', /Pending Offer\s*You/.test(text), text);
  }

  // ── a pick, which was equally invisible ─────────────────────────────
  {
    const { text, html } = await card(Object.assign({}, base, { slots: [
      openSlot,
      { slot_number: 2, start_time: '21:00', end_time: '23:00',
        status: 'open', artist_type: 'Live Band',
        picked_artist_name: 'Fifty Proof' },
    ]}));
    ok('a pencilled-in slot says Picked, not Open',
       /Picked\s*Fifty Proof/.test(text), text);
    ok('in the violet the calendar bubble already uses',
       /gf-ghc-slot-tag-picked/.test(html), html.match(/slot-tag[^"]*/g));
    /* An offer OUTRANKS a pick -- it is the same row one step further
       on, and `finalize` leaves both columns readable for a moment. */
    const both = await card(Object.assign({}, base, { slots: [
      openSlot,
      { slot_number: 2, start_time: '21:00', end_time: '23:00',
        status: 'open', artist_type: 'Live Band',
        picked_artist_name: 'Fifty Proof',
        offered_artist_name: 'Test Artist New' },
    ]}));
    ok('and an offer out beats a stale pick on the same slot',
       /Pending Offer\s*Test Artist New/.test(both.text)
       && !/Picked/.test(both.text), both.text);
  }

  // ── booked and in-flight states still read as before ────────────────
  {
    const { text } = await card(Object.assign({}, base, { slots: [
      { slot_number: 1, start_time: '19:00', end_time: '21:00',
        status: 'booked', artist_type: 'Live Band',
        artist_name: 'Fridays Past', artist_id: 1 },
      { slot_number: 2, start_time: '21:00', end_time: '23:00',
        status: 'pending_venue_approval', artist_type: 'Live Band',
        artist_name: 'Fifty Proof', artist_id: 3 },
    ]}));
    ok('a booked slot still says Booked', /Booked\s*Fridays Past/.test(text), text);
    ok('and one awaiting the venue still says so',
       /Pending Approval\s*Fifty Proof/.test(text), text);
  }

  // ── a single-slot gig keeps its summary header ──────────────────────
  {
    const { text } = await card(Object.assign({}, base, {
      status: 'booked', artist_name: 'Test Artist New', artist_id: 38,
      slots: [{ slot_number: 1, start_time: '19:00', end_time: '22:00',
                status: 'booked', artist_type: 'Live Band',
                artist_name: 'Test Artist New', artist_id: 38 }],
    }));
    ok('one slot has nothing to disagree with, so the header stays',
       /Booked\s*—\s*Test Artist New/.test(text), text);
    ok('and it gets no Slot 1 line', !/Slot 1/.test(text), text);
  }

  // ── the PER-SLOT bubble's own hover, which takes the other branch ───
  {
    /* The venue calendar draws one bubble per slot on a multi-slot
       night and hands the card `slots: [slot]`, routing it through the
       single-slot header branch deliberately. That branch read
       `artist_id` / `artist_name` and nothing else -- both NULL on an
       offered slot -- so it said "Open" under a bubble the calendar had
       just painted cyan and labelled OFFERED. */
    const offered = { slot_number: 2, start_time: '21:00', end_time: '23:00',
                      status: 'open', artist_type: 'Live Band',
                      offered_artist_name: 'Test Artist New',
                      offered_artist_id: 38 };
    const r = await card(Object.assign({}, base, {
      slots: [offered], artist_name: null, artist_id: null,
      start_time: '21:00', end_time: '23:00', status: 'open' }));
    const { text, html } = r;
    ok('one offered slot does not read as Open', r.header !== 'Open', r.header);
    ok('it reads Pending Offer and names the act',
       /Pending Offer\s*—\s*Test Artist New/.test(r.header), r.header);
    ok('and is not styled as an open slot',
       r.openStyled === false, 'gf-ghc-open-header present');
    ok('and the act is a link here too',
       /data-artist-id="38"/.test(html), html.slice(0, 300));

    /* The artist side of the same bubble: flag, no name. */
    const mine = await card(Object.assign({}, base, {
      slots: [{ slot_number: 2, start_time: '21:00', end_time: '23:00',
                status: 'open', artist_type: 'Live Band',
                offer_out: 1, offer_is_mine: 1 }],
      artist_name: null, artist_id: null, status: 'open' }));
    ok('an artist with the offer sees it is theirs',
       /Pending Offer\s*—\s*You/.test(mine.header), mine.header);
    const other = await card(Object.assign({}, base, {
      slots: [{ slot_number: 2, start_time: '21:00', end_time: '23:00',
                status: 'open', artist_type: 'Live Band',
                offer_out: 1, offer_is_mine: 0 }],
      artist_name: null, artist_id: null, status: 'open' }));
    ok('and another artist sees TBD in place of the name',
       /Pending Offer\s*—\s*TBD/.test(other.header), other.header);
    ok('with no link to resolve for a name that is not one',
       !/data-artist-id/.test(other.html), other.html.slice(0, 200));

    /* A pick on a single-slot bubble, same branch. */
    const picked = await card(Object.assign({}, base, {
      slots: [{ slot_number: 2, start_time: '21:00', end_time: '23:00',
                status: 'open', artist_type: 'Live Band',
                picked_artist_name: 'Fifty Proof' }],
      artist_name: null, artist_id: null, status: 'open' }));
    ok('a pencilled-in single slot says Picked',
       /Picked\s*—\s*Fifty Proof/.test(picked.header), picked.header);
    ok('and is not styled open either',
       picked.openStyled === false, 'gf-ghc-open-header present');

    /* And a genuinely open one still says Open -- the guard against
       "fixing" this by never saying Open again. */
    const plain = await card(Object.assign({}, base, {
      slots: [{ slot_number: 1, start_time: '19:00', end_time: '21:00',
                status: 'open', artist_type: 'Live Band' }],
      artist_name: null, artist_id: null, status: 'open' }));
    ok('a slot with nothing on it still says Open',
       plain.header === 'Open', plain.header);
    /* The guard the other way: a genuinely open slot must KEEP the
       green styling, or "not styled open" would pass by never
       applying it. */
    ok('and keeps the open styling',
       plain.openStyled === true, 'gf-ghc-open-header missing');
  }

  // ── the TRIMMED per-slot payload, which is what was reported ───────
  {
    /* 2026-12-02, after the per-slot lines shipped: *"Slot 2 isn't
       showing 'Pending Offer - Test Artist New', it is still showing
       Open"*. The owner was hovering slot 2's OWN bubble.
       `venue.create-gigs.js` builds those with `slots: [slot]` and says
       in its comment that the trim is meant to route the card through
       the single-slot branch -- but the "slots not hydrated yet"
       fallback was guarded on `total_slots_count > 1` ALONE, which a
       trimmed payload still satisfies. So it printed the whole night's
       count, "Open — 2 slots", on a bubble standing for one slot with
       an offer out. */
    const slot2 = { slot_number: 2, start_time: '21:00', end_time: '23:00',
                    status: 'open', artist_type: 'Live Band',
                    offered_artist_name: 'Test Artist New',
                    offered_artist_id: 38 };
    const trimmed = await card(Object.assign({}, base, {
      slots: [slot2], total_slots_count: 2, booked_slots_count: 0,
      artist_name: null, artist_id: null,
      start_time: '21:00', end_time: '23:00', status: 'open' }));
    ok('a trimmed per-slot payload does not report the gig\'s slot count',
       !/\d+ slots/.test(trimmed.header), trimmed.header);
    ok('it names the offer on THAT slot',
       /Pending Offer\s*—\s*Test Artist New/.test(trimmed.header),
       trimmed.header);

    /* And the fallback still does its job when the slots really are
       missing -- which is the whole reason that branch exists. */
    const unhydrated = await card(Object.assign({}, base, {
      slots: undefined, total_slots_count: 2, booked_slots_count: 0,
      artist_name: null, artist_id: null }));
    ok('a genuinely un-hydrated gig still summarises its slots',
       /Open — 2 slots/.test(unhydrated.header), unhydrated.header);
    const partBooked = await card(Object.assign({}, base, {
      slots: undefined, total_slots_count: 2, booked_slots_count: 1,
      artist_name: null, artist_id: null }));
    ok('and still reports a part-booked one',
       /Booked — 1\/2/.test(partBooked.header), partBooked.header);
  }

  // ── a gig with no slots at all still renders ────────────────────────
  {
    const { text } = await card(Object.assign({}, base, { slots: [] }));
    ok('a slotless payload does not blank the card',
       /Aztec Shawnee/.test(text), text);
  }

  // ── the CSS the new markup needs ────────────────────────────────────
  {
    const need = ['gf-ghc-slot-row', 'gf-ghc-slot-head', 'gf-ghc-slot-label',
                  'gf-ghc-slot-state', 'gf-ghc-slot-tag-offer',
                  'gf-ghc-slot-tag-picked'];
    for (const cls of need) {
      ok('the stylesheet defines .' + cls,
         new RegExp('\\.' + cls + '\\b').test(CSS));
    }
    /* The names inside a slot row are links and must LOOK like links.
       This rule was scoped to `.gf-ghc-slot-line`, the class the rows
       had before they became two-line blocks, so it stopped matching
       and every name in a slot row lost its colour and its pointer
       while still being clickable. A screenshot does not catch a rule
       that quietly stopped applying. */
    ok('an artist name inside a slot row is still styled as a link',
       /\.gf-ghc-slot-row\s+\.gf-ghc-artist-link\s*\{[^}]*color/.test(CSS),
       'no .gf-ghc-slot-row .gf-ghc-artist-link colour rule');
    /* The fixed-width card cannot grow, so a long unbroken act name has
       to be allowed to break mid-word. `break-word` has no effect on a
       single long token; `anywhere` does. */
    ok('a long act name can break inside the fixed-width card',
       /overflow-wrap:\s*anywhere/.test(CSS));
  }

  // ── and all THREE pages are served the new file ─────────────────────
  for (const rel of PAGES) {
    const page = fs.readFileSync(path.join(ROOT, rel), 'utf8');
    const js = /gig-hover-card\.js\?v=(\d+)/.exec(page);
    const css = /gig-hover-card\.css\?v=(\d+)/.exec(page);
    ok(rel.replace('app/', '') + ' serves the new js and css',
       js && Number(js[1]) >= 30 && css && Number(css[1]) >= 13,
       'js=' + (js && js[1]) + ' css=' + (css && css[1]));
  }
})();
