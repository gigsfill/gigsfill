/* A cancelled gig's bubble opens, and the ids it reaches for exist.
 *
 * 2026-12-01, the owner, about The Aztec Shawnee Theater's cancelled
 * Dec 1 night: *"venue deleted gig and chose to show as Cancelled
 * instead of removing. But, now the user can't do anything with this gig
 * bubble. they should still be able to open it and permanently delete it
 * if they want."*
 *
 * THE CAUSE: `venue.create-gigs.js`'s cancelled branch was written
 * against `#modalOverlay`, which is `artist-book-gigs.html`'s id. It
 * does not exist on `venue-create-gigs.html` -- that page's modal is
 * `#gigModal` -- so the branch's last line,
 *
 *     document.getElementById('modalOverlay').classList.remove('hidden')
 *
 * threw `TypeError: Cannot read properties of null`, AFTER setting the
 * title and inserting the cancelled banner and before showing anything.
 * `#gigModal` stayed hidden and the bubble looked dead.
 *
 * HOW THAT READS TO A PERSON, from the journal:
 *
 *     23:45:22  GET /api/gigs/776/hold-status 200
 *     23:45:24  GET /api/gigs/776/hold-status 200
 *     23:45:25  GET /api/gigs/776/hold-status 200
 *     23:45:26  GET /api/gigs/776/hold-status 200
 *
 * Four clicks in four seconds: the handler ran, fetched, threw, and
 * changed nothing. The same signature as the revoke-offer report of
 * 2026-11-25 -- the work lands, the screen does not move, the user
 * presses again.
 *
 * Three sibling derefs in that branch carried the same id and failed
 * QUIETLY, because `querySelector` returns null instead of throwing:
 * the watermark cleanup and the watermark's host, which is why the
 * diagonal CANCELLED stamp never drew on the venue page at all. The
 * fourth was the Restore button's own close, which would have thrown
 * after a successful restore.
 *
 * WHY THE MISTAKE WAS AVAILABLE: `openVenueDayGigsModal`, directly above,
 * is dead code -- nothing in the tree calls it -- copied from the artist
 * page together with `#modalBody` and `#modalActions`, neither of which
 * exists here either. It is deliberately left alone; this suite knows
 * about it by name so its ids do not count against the live check below.
 *
 * ── WHAT THIS CANNOT TELL YOU ───────────────────────────────────────
 * This does not run `openGigModal`; the module is 252KB and needs the
 * whole page plus a server. What it pins is the fact the bug was made
 * of -- an id that is not on the page -- which is checkable exactly, and
 * generalises: every id this script dereferences must exist in the HTML
 * it ships with.
 *
 * Run: node tests/js/a_cancelled_gig_still_opens.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '../..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');

const JS = read('app/static/js/venue.create-gigs.js');
const PAGE = read('app/venue-create-gigs.html');

const EXPECTED_CHECKS = 11;   /* 2 premise + 6 branch + 3 file */
let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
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

/* Comments blanked, newlines kept so the dead-function span still lines
   up. The fix's own comment quotes the broken expression verbatim --
   including `getElementById('modalOverlay')` -- so an unstripped scan
   finds the explanation and calls it the bug. That trap has bitten this
   repo six times in one day. */
const CODE = JS.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '))
               .replace(/(^|[^:])\/\/[^\n]*/g, (m, p) => p + ' ');

/* ── 1. the premise: which ids the page really has ─────────────────────── */

const dom = new JSDOM(PAGE.replace(/<script[\s\S]*?<\/script>/g, ''));
const doc = dom.window.document;

ok('venue-create-gigs.html has #gigModal, this page\'s real modal',
   !!doc.getElementById('gigModal'));
ok('and has NO #modalOverlay -- that id is the artist page\'s',
   !doc.getElementById('modalOverlay'),
   'artist page: ' + (/id="modalOverlay"/.test(read('app/artist-book-gigs.html'))
                      ? 'has it' : 'does not'));

/* ── 2. the cancelled branch reaches only ids that exist ──────────────── */

{
  const at = CODE.indexOf('gig.status === "cancelled"');
  ok('the cancelled branch is still there', at > 0);
  /* To the next sibling branch, which is `status === "booked"`. Not a
     fixed window and not to the next `if`: the branch contains several. */
  const end = CODE.indexOf('gig.status === "booked"', at);
  const branch = at > 0 && end > at ? CODE.slice(at, end) : '';
  ok('and it is sliced to the next sibling branch, not a fixed window',
     branch.length > 400 && branch.length < 9000, branch.length + ' chars');

  /* IMMEDIATE derefs only -- `getElementById('x').foo`, which is the
     shape that throws. A lookup assigned to a name and then guarded
     (`const b = getElementById('x'); if (b) ...`) is safe however
     absent the id is, and this branch legitimately has three such:
     `recurringBlock`, plus `venue-blast-banner` and
     `restoreCancelledGigBtn`, which the branch CREATES before looking
     them up. A first draft flagged all three, which would have made
     this check noise rather than a guard. */
  const deref = (re) => [...branch.matchAll(re)].map((m) => m[1]);
  const hot = [
    ...deref(/getElementById\(\s*['"]([^'"]+)['"]\s*\)\s*\./g),
    ...deref(/querySelector(?:All)?\(\s*['"]#([\w-]+)[^'"]*['"]\s*\)\s*\./g),
  ];
  const missing = [...new Set(hot)].filter((id) => !doc.getElementById(id));
  ok('every id the branch DEREFERENCES on the spot exists on the page',
     missing.length === 0,
     missing.length ? 'MISSING, so this line throws: ' + missing.join(', ')
                    : (hot.length ? 'derefs: ' + [...new Set(hot)].join(', ')
                                  : 'none -- it uses the `modal` in scope'));

  ok('it shows the modal through the `modal` already in scope',
     /modal\.classList\.remove\('hidden'\)/.test(branch));
  ok('the Restore button closes the same way',
     /modal\.classList\.add\('hidden'\)/.test(branch));
  ok('and Delete is offered, which is what the owner asked for',
     /deleteBtn\.classList\.remove\("hidden"\)/.test(branch));
}

/* ── 3. the whole file, minus the one dead function ───────────────────── */

{
  /* `openVenueDayGigsModal` is dead -- nothing calls it -- and still
     holds the artist page's ids. Excluded BY NAME rather than by
     pattern, so a live function that acquires one of those ids fails
     here instead of hiding behind the exemption. */
  const deadAt = CODE.indexOf('async function openVenueDayGigsModal');
  const deadEnd = CODE.indexOf('\n  async function', deadAt + 10);
  ok('the dead day-modal function is still identifiable, to exempt it',
     deadAt > 0 && deadEnd > deadAt);
  const live = deadAt > 0 && deadEnd > deadAt
    ? CODE.slice(0, deadAt) + CODE.slice(deadEnd)
    : CODE;
  ok('nothing calls it, so its ids cannot reach a user',
     !/[^n]\s*openVenueDayGigsModal\s*\(/.test(
       CODE.replace(/async function openVenueDayGigsModal/, '')));
  ok('no LIVE code in this file reaches #modalOverlay any more',
     !/modalOverlay/.test(live),
     (live.match(/.{0,40}modalOverlay.{0,30}/) || ['clean'])[0].trim());
}
