/**
 * A booked night at a hand-booking venue asks "can you play it", not
 * "shall I notify you".
 *
 * 2026-12-02, the owner, on Aztec's Dec 5 -- booked to one act, opened by
 * another: *"Fifty Proof sees it as red bubble, clicks it, opens popup.
 * Has Join Waitlist button and 'Get notified if this slot opens up.'...
 * this is inaccurate, instead should just have the I'm available button,
 * etc since this venue curates own calendar. on a normal venue setup,
 * this is perfect."*
 *
 * Both halves of that control were false at a `venue_books` venue. The
 * BUTTON writes a `source='cancellation'` row, which only the hold
 * rotation reads -- and the rotation is the thing a hand-booking venue
 * has opted out of; it picks from availability and sends through
 * `finalize`. The SENTENCE promises a notification nothing would send.
 *
 * And the honest replacement was being suppressed too: `_availabilityBtn`
 * early-returned on a night with no open slot, so the footer went empty
 * and the modal offered nothing at all. `join_waitlist`'s own
 * `venue_books` branch says why that guard was wrong -- *"availability is
 * the point here, so the booked/open distinction does not apply"* -- it
 * checks cancelled, past and suspended, and nothing about slots.
 *
 * WHY THIS ONE ARM SURVIVED 2026-11-21's sweep, when `open_bookable`,
 * `already_have_slot`, `freq_blocked`, `not_preferred` and `wrong_type`
 * all grew a `venue_books` branch that day: it is the only arm whose
 * control is not a Book button, so nothing about it looked like booking.
 *
 * Drives the REAL `renderGigModal` and reads the HTML it returns. A
 * source-text check cannot tell a branch that is taken from one that is
 * not, which is the mistake this repo made twice in the last two days
 * (a dead `${statusBadge}`, three inert `$0 -> TBD` fixes).
 *
 * Run: node tests/js/a_booked_night_still_takes_availability.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');
const SRC = read('app/static/js/gig-modal.js');
const ROWSRC = read('app/static/js/gf-lineup-row.js');

const EXPECTED_CHECKS = 19;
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

/* An artist viewer on a night another act is booked for. `venue_books` is
   the one axis the cases vary, so a failure names its own cause. */
function night(over) {
  return Object.assign({
    id: 759, venue_id: 21, viewer_id: 38, viewer_type: 'artist',
    venue_name: 'The Aztec Shawnee Theater',
    date: '2099-12-05', is_past: false, is_in_progress: false,
    artist_type: 'Live Band', venue_books: true,
    preferred_status: 'approved',
    waitlist_status: { on_waitlist: false, total: 0 },
    availability_status: { declared: false },
    freq_check: null,
    slots: [{
      id: 8801, slot_number: 1, status: 'booked',
      relationship: 'other_booked',
      artist_id: 77, artist_name: 'Test Artist New',
      start_time: '21:00', end_time: '23:00',
      start_time_fmt: '9:00 PM', end_time_fmt: '11:00 PM',
      artist_type: 'Live Band',
    }],
  }, over || {});
}

const CB = { onBook: () => {}, onJoinWaitlist: () => {},
             onLeaveWaitlist: () => {}, onClose: () => {} };

async function render(data) {
  const r = await w.renderGigModal(data, CB);
  return (r.html || '') + (r.actionsHtml || '');
}

(async () => {
  // ── 1. the hand-booking venue ─────────────────────────────────────────
  {
    const h = await render(night());
    ok('no Join Waitlist on a booked night at a venue_books venue',
       !/Join Waitlist/.test(h));
    ok('and not the sentence either',
       !/Get notified if this slot opens up/.test(h));
    ok('the act is offered the thing that actually works',
       /I&#039;m Available|I'm Available/.test(h));
    ok('which calls the availability door, not joinWaitlist directly',
       /_gmMarkAvailable\(759,38/.test(h));
    ok('the booked slot still names who has it',
       /Test Artist New/.test(h));
    /* The tooltip must not imply a set is going spare -- the night IS
       full, and the answer is a fallback the venue reads on a cancel.
       Asserted against `gfAvailabilityTitle`'s own output rather than a
       quoted sentence: the bulk list reads the same pair, and a literal
       here pins one surface's copy of a string that is deliberately
       shared (this check already broke once on exactly that). */
    const full = w.gfAvailabilityTitle(true, false);
    ok('the button says the night is full rather than inviting a claim',
       h.indexOf(full.slice(0, 40)) >= 0, full.slice(0, 60));
    ok('and that sentence really is about a filled night',
       /currently filled/.test(full) && /cancellation/.test(full), full);
  }

  // ── 2. an ordinary venue is untouched ────────────────────────────────
  {
    const h = await render(night({ venue_books: false }));
    ok('an artist_books venue still offers the waitlist',
       /Join Waitlist/.test(h));
    ok('with its own sentence',
       /Get notified if this slot opens up/.test(h));
    ok('and no availability button, which would 409 there',
       !/_gmMarkAvailable/.test(h));
  }

  // ── 3. the half-booked case, which must not regress ──────────────────
  {
    const h = await render(night({
      slots: [
        night().slots[0],
        { id: 8802, slot_number: 2, status: 'open',
          relationship: 'open_bookable', start_time: '19:00',
          end_time: '20:30', start_time_fmt: '7:00 PM',
          end_time_fmt: '8:30 PM', artist_type: 'Live Band' },
      ],
    }));
    ok('an open slot still gets the availability button',
       /_gmMarkAvailable\(759,38/.test(h));
    ok('and its tooltip does NOT claim the night is full',
       !/currently filled/.test(h));
    ok('still no waitlist control in this mode',
       !/Join Waitlist/.test(h));
  }

  // ── 4. an act already on the night ───────────────────────────────────
  {
    /* It has answered, so the control is the way OUT. That path was
       already correct and is pinned because the guard this fix relaxed
       sits directly above it. */
    const h = await render(night({
      availability_status: { declared: true },
    }));
    /* RELABELLED 2026-12-02: *"Un-Available and 'Can't Play' are the
       same thing."* The footer shows only the answer NOT given, so an act
       that said yes is offered the decline rather than a withdraw button.
       The invariant -- an answered night is never a dead end -- is the
       same one this check has always made. */
    ok('an act that already answered is offered the other answer',
       /Can’t Play/.test(h) && !/Mark as Un-Available/.test(h));
    ok('and is not offered the answer twice',
       !/I&#039;m Available|I'm Available/.test(h));
  }

  // ── 5. my own booked slot still wins ─────────────────────────────────
  {
    const h = await render(night({
      slots: [Object.assign({}, night().slots[0], {
        is_my_slot: true, artist_id: 38, artist_name: 'Fifty Proof',
        relationship: 'my_booked',
      })],
    }));
    ok('an act on the night is not asked whether it is available',
       !/_gmMarkAvailable/.test(h));
    ok('nor offered a waitlist for its own slot',
       !/Join Waitlist/.test(h));
  }

  // ── 6. a past night takes nothing ────────────────────────────────────
  {
    const h = await render(night({ is_past: true }));
    ok('a past booked night offers no availability answer',
       !/_gmMarkAvailable/.test(h));
    ok('and no waitlist',
       !/Join Waitlist/.test(h));
  }
})();
