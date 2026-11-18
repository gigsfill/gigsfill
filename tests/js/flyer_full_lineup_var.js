/* A flyer for a two-band night can name both bands.
 *
 * 2026-11-18, the owner: "multi slot gigs, venue should always see all
 * artists on gig, emails and everywhere."
 *
 * `bill` -- every act in running order -- has been in `templateVarMap` and
 * in the built-in designs for a while. But the **Gig Variables menu offered
 * only "Artist Name"**, which resolves to `gigInfo.artist_name`: whichever
 * act happens to sit on `gigs.artist_id`, NULL on a gig booked slot by slot.
 * So a venue laying out its own template had no way to put both acts on the
 * poster, and the one text variable it was offered was the wrong one.
 *
 * `addGigVar('bill')` needed a `defs` entry; the hydration path needed
 * nothing, because the generic `varMap[v]` branch already fills any
 * `_tplVar` it has a value for. Both halves are checked here -- a menu
 * entry whose `defs` row is missing returns silently from `addGigVar` and
 * adds nothing to the canvas, which looks exactly like a broken button.
 *
 *   node tests/js/flyer_full_lineup_var.js
 */
const fs = require('fs');
const path = require('path');

const SRC = fs.readFileSync(
  path.resolve(__dirname, '../../app/static/js/flyer-editor.js'), 'utf8');

let failures = 0;
function check(label, ok) {
  if (!ok) failures++;
  console.log(`  ${ok ? 'ok  ' : 'FAIL'}  ${label}`);
}

console.log('flyer: the full lineup is an offered variable');

check("the Gig Variables menu offers it",
  /addGigVar\('bill'\)/.test(SRC));

check("the menu calls it something a venue would recognise",
  /addGigVar\('bill'\)[^<]*>\s*Full Lineup \(all acts\)/.test(SRC));

check("addGigVar has a defs row for it, so the button adds an object",
  /^\s*bill:\s*\{[^}]*fontSize:/m.test(SRC));

check("its default text comes from the bill, not one act",
  /bill:\s*\{\s*text:\s*templateVarMap\(\)\.bill/.test(SRC));

check("templateVarMap still builds the bill from every booked act",
  /bill:\s*gigActs\(\)\.map\(/.test(SRC));

check("gigActs reads the slots, not gigs.artist_id",
  /function gigActs\(\)[\s\S]{0,400}gigInfo\.slots/.test(SRC));

// The reason no hydration change was needed. If this generic branch ever
// goes, `bill` stops updating when the gig changes and the test above
// would still pass.
check("the generic hydration branch that fills it is still there",
  /varMap\[v\] !== undefined && obj\.type && obj\.type\.includes\('text'\)/.test(SRC));

// The single-act variable must keep working: existing saved templates use it.
check("Artist Name is still offered",
  /addGigVar\('artist_name'\)/.test(SRC));

console.log(failures ? `\n${failures} failure(s)` : '\nall ok');
process.exit(failures ? 1 : 0);
