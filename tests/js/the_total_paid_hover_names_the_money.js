/* The artist's Total Paid cell had no tooltip at all.
 *
 * 2026-12-24. The venue's half of this table has carried a Total Paid
 * hover since Jul 2026 -- and gained a licensing clause the day before
 * this, on the owner's report that *"the Total Paid hover text shows gig
 * fee of $199. + $20 platform fee. but it should also show the licensing
 * fee held back"*. The ARTIST's cell was a bare green number: three
 * figures in a row with nothing saying how they relate, which on a night
 * carrying a licensing recovery is exactly where the arithmetic needs
 * explaining.
 *
 * The property this file exists for is the BRANCH, not the presence.
 * "GigsFill takes nothing out of artist pay" is the policy and is true
 * of every current row -- and it is FALSE on 15 real `artist_payout`
 * rows whose `amount_cents` exceeds their `artist_payout_cents` (gigs
 * 496 through 591, from before the fee moved wholly onto the venue).
 * Those rows are still in somebody's Earnings History. So the copy has
 * to read the row's own figure, and a source assertion that merely finds
 * the policy sentence passes against a version that asserts it at
 * everybody.
 *
 * It is RENDERED here, not grepped: the block is sliced out of the real
 * file and run against fabricated rows, because every interesting case
 * is a different arm of the same `if`. A grep for "platform fee" matches
 * whichever arm happens to be first.
 *
 * jsdom is not involved and nothing here measures layout -- the cell is
 * a `title` attribute, which is text.
 */
'use strict';
const fs = require('fs');
const path = require('path');
const ROOT = path.resolve(__dirname, '../..');

let pass = 0, fail = 0;
function check(name, cond, detail) {
  if (cond) { pass++; console.log('  ok   ' + name); }
  else { fail++; console.log('  FAIL ' + name + (detail ? '\n       ' + detail : '')); }
}

const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/artist-stripe-payment.js'), 'utf8');
const VSRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-stripe-payment.js'), 'utf8');

/* Comments blanked for every absence assertion. This file's own prose and
   the source's own comments both quote the sentences being asserted
   about -- the standing trap in this repo, hit four times now. */
function stripComments(s) {
  return s.replace(/\/\*[\s\S]*?\*\//g, ' ').replace(/^[ \t]*\/\/.*$/gm, ' ');
}
const CODE = stripComments(SRC);

/* ── the renderer ──────────────────────────────────────────────────── */

const SLICE_START = 'var _apFeeNote;';
const SLICE_END = 'var _apTipEsc =';
const i = SRC.indexOf(SLICE_START);
const j = SRC.indexOf(SLICE_END);
console.log('-- the block is where the test thinks it is --');
check('the Total Paid tooltip block was found', i > -1 && j > i,
      `start=${i} end=${j}`);
const BLOCK = SRC.slice(i, j);

/* `_asp_esc` is defined further up the real file and the block does not
   use it (the escape happens on the line after the slice), so the only
   free names are `t` and `isCancelled`. */
const renderTip = new Function('t', 'isCancelled',
  BLOCK + '\n return _apTip;');

function row(o) {
  return Object.assign({
    gig_fee: 199, platform_fee: 0, total_paid: 199,
    pro_deduction: 0, self_paid: false, rawStatus: 'scheduled',
  }, o);
}
const tip = (o, cx) => renderTip(row(o), !!cx);

/* ── 1. the platform-fee sentence follows the ROW ──────────────────── */

console.log('\n-- the platform fee is read, not asserted --');
const modern = tip({ platform_fee: 0 });
check('a current row says GigsFill took nothing',
      /takes nothing out of artist pay/i.test(modern), modern);
check('and names the venue as the payer of the fee',
      /venue pays the platform fee/i.test(modern), modern);

const legacy = tip({ platform_fee: 2.0, total_paid: 8.0, gig_fee: 10.0 });
check('a legacy row names the amount that WAS taken',
      /\$2\.00 was taken out as a platform fee/.test(legacy), legacy);
check('and does NOT claim nothing was taken',
      !/takes nothing/i.test(legacy), legacy);
/* The 15 rows this exists for. Without this pair a version that printed
   the policy unconditionally passes everything above. */
check('the two arms really differ',
      modern !== legacy, 'one sentence serves both, so the branch is dead');

/* ── 2. who is paying ──────────────────────────────────────────────── */

console.log('\n-- GigsFill is not always the payer --');
const selfPay = tip({ self_paid: true, rawStatus: 'free_trial' });
check('a self-pay night says the VENUE pays directly',
      /venue pays you this \$199\.00 directly/i.test(selfPay), selfPay);
check('and does not promise a GigsFill transfer',
      !/GigsFill will pay/i.test(selfPay), selfPay);
check('and tells the act what to do about it',
      /mark it as paid/i.test(selfPay), selfPay);
/* The act still needs telling that nothing came out of its pay -- but
   NOT that "the venue pays the platform fee", because a free trial or a
   Venue Pays night is charged no platform fee at all and that sentence
   would describe a charge nobody made. Third arm, and the first draft
   had only two: this is the accuracy the branch exists for, the same
   shape as the legacy-row pair above. */
check('a self-pay row still says nothing came out of the pay',
      /Nothing was taken out of your pay/i.test(selfPay), selfPay);
check('but does NOT name a platform fee nobody was charged',
      !/platform fee/i.test(selfPay), selfPay);
check('the self-pay note differs from the ordinary one',
      selfPay.indexOf('Nothing was taken out of your pay') > -1
        && modern.indexOf('Nothing was taken out of your pay') === -1,
      'one note serves both, so the self-pay arm is dead');

const scheduled = tip({});
check('an upcoming night is future tense',
      /will pay you/i.test(scheduled), scheduled);
const paid = tip({ rawStatus: 'paid' });
check('a settled night is past tense',
      /was paid out to you/i.test(paid), paid);
check('the two tenses are not the same sentence',
      scheduled !== paid, 'tense branch is dead');

const failed = tip({ rawStatus: 'transfer_failed' });
check('a failed transfer says what is OWED, not what was paid',
      /is what you are owed/i.test(failed), failed);
check('and points at the Status column rather than repeating it',
      /Status column/i.test(failed), failed);
/* The Status column already carries `statusTip` for every state. Two
   tooltips in one row explaining the same thing is worse than one, so
   this must not restate the bank timings. */
check('the money hover does not duplicate the status tooltip',
      !/business days/i.test(failed) && !/business days/i.test(paid),
      'the payout timeline belongs to the Status column');

/* ── 3. the licensing clause ───────────────────────────────────────── */

console.log('\n-- the licensing clause closes the arithmetic --');
const withPro = tip({ gig_fee: 199, total_paid: 199, pro_deduction: 1 });
check('it names the GROSS the act agreed to',
      /gig pays \$200\.00/.test(withPro), withPro);
check('and the share held back',
      /less \$1\.00/.test(withPro), withPro);
check('and whose licenses they are',
      /venue's public performance licenses/i.test(withPro), withPro);
/* The order matters: gross, then the deduction. Reversed, the sentence
   reads as though $1 were being added. */
check('gross before deduction',
      withPro.indexOf('$200.00') < withPro.indexOf('$1.00'), withPro);

const noPro = tip({ pro_deduction: 0 });
check('no recovery says NOTHING about licensing',
      !/licens/i.test(noPro), noPro);
/* A "$0.00 licensing" line invents a charge -- the rule `pro_license.explain`
   follows, where None renders nothing. */
check('not even a zero clause',
      !/\$0\.00/.test(noPro), noPro);

/* Half the licensing surfaces take the deduction from a slot and half
   from the transaction. This cell reads `t.pro_deduction`, which the row
   builder fills from `pro_license_deduction_cents` -- so a legacy gig
   with no `gig_slots` row still explains itself. */
check('the row builder carries the deduction off the transaction',
      /pro_deduction:\s*\(t\.pro_license_deduction_cents\s*\|\|\s*0\)\s*\/\s*100/
        .test(CODE),
      'the hover would be blank on every row');

/* ── 4. a cancelled row describes nothing moving ───────────────────── */

console.log('\n-- a cancelled payment moved no money --');
const cx = tip({ rawStatus: 'payment_cancelled', total_paid: 0 }, true);
check('it says the venue cancelled the payment',
      /venue cancelled the payment/i.test(cx), cx);
check('and sends the act to the venue',
      /contact the venue/i.test(cx), cx);
/* Neither clause may appear: no pay is owed, so a platform-fee sentence
   and a licensing deduction both describe money that is not moving. */
check('no platform-fee sentence on a cancelled row',
      !/platform fee/i.test(cx), cx);
const cxPro = tip({ rawStatus: 'payment_cancelled', total_paid: 0,
                    pro_deduction: 1 }, true);
check('and no licensing clause either',
      !/licens/i.test(cxPro), cxPro);

/* ── 5. it is actually on the cell ─────────────────────────────────── */

console.log('\n-- the tooltip reaches the DOM --');
/* Sliced to the assignment, because `totalPaidCell` is built in two arms
   and a file-wide search for `title=` matches the Gig Pay cell above. */
const tpI = CODE.indexOf('var totalPaidCell =');
const tpEnd = CODE.indexOf('html +=', tpI);
const tpBlock = CODE.slice(tpI, tpEnd);
check('the Total Paid cell assignment was found', tpI > -1 && tpEnd > tpI);
check('both arms carry the title',
      (tpBlock.match(/title="' \+ _apTipEsc/g) || []).length === 2,
      tpBlock);
check('and both are escaped through _asp_esc',
      /_apTipEsc = _asp_esc\(_apTip\)/.test(CODE),
      'an unescaped venue name or reason closes the attribute');
check('both arms show the hover affordance',
      (tpBlock.match(/cursor:help/g) || []).length === 2, tpBlock);

/* An inert fix otherwise: the browser keeps serving v40. */
const PAGE = fs.readFileSync(
  path.join(ROOT, 'app/artist-book-gigs.html'), 'utf8');
const m = PAGE.match(/artist-stripe-payment\.js\?v=(\d+)/);
check('the page ships a cache-buster for it', !!m, 'no ?v= at all');
check('and it is at least v41', m && parseInt(m[1], 10) >= 41,
      m ? 'v=' + m[1] : 'absent');

/* ── 6. the two sides agree about the licensing figure ─────────────── */

console.log('\n-- both sides name the same gross --');
/* The venue's clause shipped yesterday and the artist's today. They
   describe ONE deduction from two directions, so if they ever disagree
   about the gross one of them is wrong. Both compute it as
   `gig_fee + pro_deduction`, because `gig_fee` is already net on both
   feeds -- that is the fact worth pinning, not the wording. */
const VCODE = stripComments(VSRC);
check('the venue clause builds the gross from gig_fee + pro_deduction',
      /t\.gig_fee \+ t\.pro_deduction/.test(VCODE), 'venue side');
check('and so does the artist clause',
      /t\.gig_fee \+ t\.pro_deduction/.test(CODE), 'artist side');
/* The venue's says the platform fee is on the gross; the artist's must
   NOT, because the artist is not charged one -- repeating it there
   would tell an act it had been charged a fee on money it never saw. */
check('only the venue mentions the fee being on the gross',
      /platform fee is charged on the/i.test(VCODE)
        && !/platform fee is charged on the/i.test(CODE),
      'the artist pays no platform fee; that clause is the venue\'s');

console.log(`\n${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
