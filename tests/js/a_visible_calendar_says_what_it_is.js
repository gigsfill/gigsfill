/**
 * A hand-booking venue's calendar is visible, and the screen says what
 * the act can do with it.
 *
 * 2026-12-03. `roster_only_sql` came off `GET /gigs`, so a nearby act
 * sees a `venue_books` venue's published dates whether or not it is on
 * that venue's approved list. The owner asked for exactly this shape:
 *
 *     *"do all published gigs show up, but when clicked they get the
 *     'need to be preferred artist to add availability banner on each gig
 *     modal'? This makes the most sense, this way Aztec doesn't ever show
 *     a blank calendar."*
 *
 * WHAT WAS ALREADY WRONG, latently, before any of that
 *     The three `venue_books` banners each promised *"You can still tell
 *     them you're available"*. True when they were written on 11-21, and
 *     FALSE from 11-23, when `block_if_not_roster` went on
 *     `declare_availability` on the owner's *"artists have to be
 *     preferred to add their availability for venue calendar too."*
 *     Nothing noticed, because the rule now removed was hiding those
 *     dates from precisely the acts the door refuses -- the only reader
 *     of the false sentence was an act whose approval had been revoked
 *     while it still held a live availability row.
 *
 *     So removing the hiding does not CREATE this bug, it makes it the
 *     common path. Which is why the fix is a server field
 *     (`availability_block`, from the same `roster_block_reason` the gate
 *     raises) and not a branch on `preferred_status` written here: a
 *     second rule in the client is how the first one came to be wrong.
 *
 * Drives the REAL `renderGigModal` and reads the HTML it returns, because
 * a source-text check cannot tell a branch that is taken from one that is
 * not.
 *
 * Run: node tests/js/a_visible_calendar_says_what_it_is.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');
const SRC = read('app/static/js/gig-modal.js');
const ROWSRC = read('app/static/js/gf-lineup-row.js');
const BULK = read('app/static/js/artist-availability-bulk.js');

const EXPECTED_CHECKS = 32;
let failed = 0, checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name
              + (extra === undefined ? '' : '  ' + extra));
};
process.on('unhandledRejection', (e) => {
  console.log('FAIL  unhandled rejection: ' + ((e && e.stack) || e));
  process.exit(1);
});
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

const dom = new JSDOM(
  '<!doctype html><html><body><div id="box"></div></body></html>',
  { url: 'http://localhost/app/artist-book-gigs.html?artist_id=38',
    runScripts: 'outside-only', pretendToBeVisual: true });
const w = dom.window;
w.formatTime = (t) => t;
w.jsAttr = (v) => JSON.stringify(String(v == null ? '' : v));
w.eval(ROWSRC);
w.eval(SRC);

/* The door's own sentence, as the server sends it. Quoted here once
   because the client must never compose it. */
const BLOCK = 'This venue picks its line-up from its own list of artists, '
  + 'so you need to be one of theirs before you can mark yourself '
  + 'available for their dates. Ask them to add you as a preferred artist.';

function night(over) {
  return Object.assign({
    id: 780, venue_id: 21, viewer_id: 38, viewer_type: 'artist',
    venue_name: 'The Aztec Shawnee Theater',
    date: '2099-12-05', is_past: false, is_in_progress: false,
    artist_type: 'Live Band', venue_books: true,
    preferred_status: null,
    availability_block: BLOCK,
    waitlist_status: { on_waitlist: false, total: 0 },
    availability_status: { declared: false },
    freq_check: null,
    slots: [{
      id: 8801, slot_number: 1, status: 'open',
      relationship: 'open_bookable',
      start_time: '20:00', end_time: '23:00',
      start_time_fmt: '8:00 PM', end_time_fmt: '11:00 PM',
      artist_type: 'Live Band',
    }],
  }, over || {});
}

const CB = { onBook: () => {}, onJoinWaitlist: () => {},
             onLeaveWaitlist: () => {}, onClose: () => {},
             onRequestPreferred: () => {} };

async function render(data) {
  const r = await w.renderGigModal(data, CB);
  return (r.html || '') + (r.actionsHtml || '');
}

/* Ignoring case and entity-escaping, because the promise is a SENTENCE
   and an assertion that a paraphrase slipped past is worthless. */
const promises = (h) =>
  /tell them (?:you(?:&#39;|'|’)re|you can play)|you can still tell them/i
    .test(h.replace(/\s+/g, ' '));

(async () => {
  // ── 1. a stranger: shown, explained, offered the one live control ────
  {
    const h = await render(night());
    ok('the night still renders -- no blank calendar',
       /8:00 PM/.test(h) && h.length > 400);
    ok('the banner names the mode',
       /books its own line-up/.test(h));
    ok('and tells the act how to get on the list',
       /add you\s+as a preferred artist/.test(h.replace(/\s+/g, ' ')),
       h.replace(/\s+/g, ' ').slice(0, 300));
    ok('it does NOT promise availability',
       !promises(h), h.replace(/\s+/g, ' ').slice(0, 400));
    ok('no availability button, which would 403',
       !/_gmMarkAvailable/.test(h));
    ok('no Show All Dates either -- that picker drops this venue',
       !/_abgAvailBulkOpen/.test(h));
    ok('the Ask button IS offered',
       /Ask Venue for Preferred Status/.test(h));
  }

  // ── 2. the same act once approved ────────────────────────────────────
  {
    const h = await render(night({ preferred_status: 'approved',
                                   availability_block: null }));
    ok('[approved] the availability button is back',
       /_gmMarkAvailable\(780,38/.test(h));
    ok('[approved] and the refusal sentence is gone',
       !/add you as a preferred artist/.test(h.replace(/\s+/g, ' ')));
    ok('[approved] no Ask button -- they are already on the list',
       !/Ask Venue for Preferred Status/.test(h));
  }

  // ── 3. pending: the banner that lied loudest ─────────────────────────
  {
    const h = await render(night({ preferred_status: 'pending' }));
    ok('[pending] the wait is named',
       /Preferred Status Pending/.test(h));
    ok('[pending] no "available either way" promise',
       !promises(h), h.replace(/\s+/g, ' ').slice(0, 400));
    ok('[pending] it says what happens once they are added',
       /Once .{0,60} adds you/.test(h.replace(/\s+/g, ' ')),
       h.replace(/\s+/g, ' ').slice(0, 300));
    ok('[pending] no control that 403s', !/_gmMarkAvailable/.test(h));
  }

  // ── 4. revoked / denied ──────────────────────────────────────────────
  for (const pref of ['revoked', 'denied']) {
    const h = await render(night({ preferred_status: pref }));
    ok('[' + pref + '] the state is named',
       new RegExp(pref === 'revoked' ? 'Revoked' : 'Denied').test(h));
    ok('[' + pref + '] no promise of availability',
       !promises(h), h.replace(/\s+/g, ' ').slice(0, 300));
    ok('[' + pref + '] the calendar being visible is stated, not claimed '
       + 'as a privilege',
       /calendar stays visible to you/.test(h.replace(/\s+/g, ' ')));
  }

  // ── 5. the way OUT survives for an act holding a live row ────────────
  {
    /* An approval revoked AFTER the act answered. The row is on the
       venue's picking list, `withdraw_availability` has no roster gate,
       and this modal is where the act gets off it. Taking the control
       away here is the one direction of this fix that would destroy
       work. */
    const h = await render(night({ preferred_status: 'revoked',
                                   availability_status: { declared: true } }));
    ok('[revoked, already answered] there is still a control',
       /Can’t Play|Can&#39;t Play/.test(h),
       h.replace(/\s+/g, ' ').slice(-300));
    ok('[revoked, already answered] and it is wired to a real handler',
       /_gmCantPlay\(780,|_gmReaffirm\(780,/.test(h),
       'the decline writes through gig-modal.js\'s own global, so there '
       + 'is no other script to be missing');
  }

  // ── 6. a blast at a hand-booking venue does not lift the gate ────────
  {
    const h = await render(night({ is_blast_open: true }));
    ok('[blast] it does not say preferred status is unnecessary',
       !/don(?:&#39;|'|’)t need Preferred Artist status/.test(h),
       h.replace(/\s+/g, ' ').slice(0, 400));
    ok('[blast] it still points at the list',
       /add you as a preferred artist/.test(h.replace(/\s+/g, ' ')));
  }

  // ── 7. an older payload must not lose the control ────────────────────
  {
    /* `availability_block` absent. An older server is an older
       `roster_only_sql`, which means this act could not have opened the
       modal at all -- so the honest degradation is the behavior that
       shipped before today, not a silent lockout. */
    const n = night({ preferred_status: 'approved' });
    delete n.availability_block;
    const h = await render(n);
    ok('[no field] the availability button is drawn',
       /_gmMarkAvailable\(780,38/.test(h));
    ok('[no field] and nothing prints "undefined"',
       !/undefined/.test(h));
  }

  // ── 8. an artist_books venue is untouched ────────────────────────────
  {
    const h = await render(night({ venue_books: false,
                                   preferred_status: 'approved',
                                   availability_block: null }));
    ok('[artist_books] no hand-booking banner',
       !/books its own line-up/.test(h));
    ok('[artist_books] and no availability control',
       !/_gmMarkAvailable/.test(h));
  }

  // ── 9. the bulk list reads the SERVER's answer ───────────────────────
  {
    /* The second surface. It is built entirely from `/gigs` rows and
       never fetches again, so one blocked venue is a screenful of dead
       buttons. `canAnswer` is the reader; absent means yes. */
    ok('[bulk] the module asks the row, not preferred_status',
       /can_declare_availability/.test(BULK)
       && !/preferred_status/.test(BULK),
       'a second rule in the client is how the first one went wrong');
    ok('[bulk] absent is treated as YES',
       /can_declare_availability === undefined/.test(BULK));
    ok('[bulk] a blocked venue is dropped from the picker UNLESS the act '
       + 'already holds a row there',
       /!canAnswer\(g\) && !\(window\._myAvailabilityGigIds/.test(BULK));
    ok('[bulk] and a blocked open row gets a badge, not a button',
       /Not On Their List/.test(BULK));
  }
})();
