/**
 * Nothing solid-green on the venue calendar wears light text.
 *
 * 2026-12-03, the owner, three messages in a row: *"Publish This Gig
 * buttons, text needs to be black with this green button. do this for
 * all."* / *"make sure black text over green buttons are on gig lineup
 * too, check everywhere"* / *"don't foreget about 'Publish This Gig'
 * buttons on both pages too"*.
 *
 * Three asks for one rule is the signal that a per-button fix was never
 * going to hold -- so this is the rule, swept, rather than a list of the
 * buttons that existed when it was written.
 *
 * IT IS NOT A NEW RULE. `.calendar .gig.open` on this very page fills
 * with `#10b981` and sets `color:#000000`, and
 * `artist-availability-bulk.js` names the pair `ON_GREEN`/`ON_RED`
 * because light text on this green is washed out -- the same reason white
 * is right on the red beside it. It had simply never reached the buttons.
 *
 * TWO THINGS THIS SWEEP LEARNED THE HARD WAY, both worth keeping:
 *
 *   1. IT CANNOT READ A STYLESHEET. The first version flagged
 *      `.gig.open { background:#10b981 }` because the base `.gig` rule
 *      300 characters above it sets `color:#fff` -- which is overridden
 *      by `.calendar .gig.open`'s own `color:#000000 !important`. Text
 *      cannot resolve specificity, so this reads INLINE styles only (the
 *      page's `<style>` blocks are stripped) and the two static buttons
 *      are checked by id instead.
 *
 *   2. IT WAS NEARLY BLIND TO THE BUTTONS IT GUARDS. They are built from
 *      `gf-lineup-row.js`'s named `publishFill`/`publishOnFill`, which is
 *      the right way to write them and means the literal hex does not
 *      appear at the call site. A sweep for `#10b981` alone found four
 *      fills, none of them the three buttons on the board. So a
 *      reference to the named fill counts as a green fill here -- and the
 *      count assertion below is what caught that, since a sweep that
 *      finds nothing reports a clean tree.
 *
 * SCOPE, deliberately narrow: the files that render the venue calendar
 * page and its Gig Line-Up tab. The sweep found light-on-green on eight
 * other surfaces too -- signup, the venue profile, admin, Stripe
 * payment, band splits, the payment guard, My Venues, the showcase reply
 * page -- and those are pages the owner has not asked about, several with
 * gradient fills of their own. Reported to him rather than changed here:
 * widening a colour rule across a product unasked is how a "consistency"
 * pass becomes a regression somebody reports a week later.
 *
 * Run: node tests/js/no_green_button_wears_white.js
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');

/* The venue calendar page and everything it draws its own controls with.
   `gig-modal.js` is deliberately absent: it renders on the artist page
   too and styles its buttons through `gig-modal.css` classes rather than
   inline fills, so it is a different question with a different answer
   (and its own test forbids a footer button that paints itself). */
const FILES = [
  'app/venue-create-gigs.html',
  'app/static/js/venue-lineup.js',
  'app/static/js/venue.create-gigs.js',
  'app/static/js/venue-hold-offers-banner.js',
  'app/static/js/venue-picked-banner.js',
];

/* SOLID fills only. A gradient is a separate design decision (its two
   stops may be any pair) and a low-alpha `rgba()` tint is a background
   wash with ordinary body text on it, which is what most of this page's
   panels use. */
const GREENS = ['#10b981', '#059669', '#22c55e', '#16a34a', '#15803d'];
/* …plus the named pair, which is how the buttons actually spell it. */
const NAMED_FILL = ['publishFill', 'GFILL'];
const LIGHT = /color\s*:\s*(#fff\b|#ffffff\b|white\b)/i;

let failed = 0, checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name
              + (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  console.log(failed ? `\n${failed} FAILED of ${checks}`
                     : `\nALL PASS (${checks})`);
  process.exitCode = failed ? 1 : 0;
});

/* Comments go first: several of these files quote the owner's words
   about colours and name the hexes on purpose, so a sweep that reads
   prose reports its own documentation. `<style>` blocks go too -- see
   lesson 1 above. */
function code(src) {
  return src.replace(/<style[\s\S]*?<\/style>/gi, '')
            .replace(/\/\*[\s\S]*?\*\//g, '')
            .replace(/<!--[\s\S]*?-->/g, '')
            .replace(/^\s*\/\/.*$/gm, '');
}

const offenders = [];
let greenFills = 0;

FILES.forEach((rel) => {
  const src = code(fs.readFileSync(path.join(ROOT, rel), 'utf8'));
  const re = /background(?:-color)?\s*:\s*(\$\{[^}]*\}|[^;'"`\n]*)/g;
  let m;
  while ((m = re.exec(src)) !== null) {
    const val = m[1];
    const low = val.toLowerCase();
    if (low.includes('gradient')) continue;
    const isGreen = GREENS.some((g) => low.includes(g))
      || NAMED_FILL.some((n) => val.includes(n));
    /* `background:' + R().TEXT.publishFill` -- the value runs past the
       quote, so the capture stops early and the name is just after it. */
    const after = src.slice(m.index, m.index + 90);
    const isGreenNamed = NAMED_FILL.some((n) => after.includes(n));
    if (!isGreen && !isGreenNamed) continue;
    greenFills++;
    /* The window either side, because a declaration may set `color`
       before or after its `background` -- the board's buttons do both. */
    const win = src.slice(Math.max(0, m.index - 300),
                          Math.min(src.length, m.index + 300));
    const light = LIGHT.exec(win);
    if (light) {
      const line = src.slice(0, m.index).split('\n').length;
      offenders.push(`${rel}:${line}  background:${val.trim().slice(0, 40)}`
                     + `  ${light[0]}`);
    }
  }
});

/* The sweep has to FIND something, or an empty file list and a clean
   tree are indistinguishable -- which is exactly how the first draft of
   this suite passed while being blind to all three board buttons. */
ok('the sweep sees the green fills at all', greenFills >= 5,
   greenFills + ' found; if this drops, check whether the buttons moved '
   + 'to a fill name this sweep does not know');
ok('no solid-green control on these surfaces wears light text',
   offenders.length === 0,
   offenders.length ? '\n        ' + offenders.join('\n        ') : '');

/* The pair is declared once rather than typed at each button, which is
   what stops the next one being added in white. */
const ROW = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-lineup-row.js'), 'utf8');
ok('the fill and its text colour are named together',
   /publishFill:\s*'#10b981'/.test(ROW)
   && /publishOnFill:\s*'#000000'/.test(ROW),
   'so a change to one cannot leave the other behind');

/* The two static buttons, by id, since CSS cannot reach that module. */
const PAGE = code(fs.readFileSync(
  path.join(ROOT, 'app/venue-create-gigs.html'), 'utf8'));
['publishGigBtn', 'venueDraftPublishBtn'].forEach((id) => {
  const btn = new RegExp('<button[^>]*id="' + id + '"[^>]*>').exec(PAGE);
  ok('[' + id + '] is black on its green',
     btn && /#10b981/.test(btn[0]) && /color:\s*#000000/.test(btn[0]),
     btn ? btn[0].replace(/\s+/g, ' ').slice(0, 130) : 'button not found');
});

/* And the stylesheet rule the whole thing descends from, read as a
   single rule rather than a character window. */
const RAW = fs.readFileSync(
  path.join(ROOT, 'app/venue-create-gigs.html'), 'utf8');
const openRule = (() => {
  const i = RAW.indexOf('.calendar .gig.open {');
  return i < 0 ? '' : RAW.slice(i, RAW.indexOf('}', i));
})();
ok('the calendar bubble still sets black on this green, which is where '
   + 'the rule comes from',
   /#10b981/.test(openRule) && /#000000/.test(openRule),
   openRule.replace(/\s+/g, ' ').slice(0, 150));
