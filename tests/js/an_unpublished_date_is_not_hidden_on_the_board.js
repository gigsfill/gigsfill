/**
 * The unpublished dates on the Gig Line-Up board, and what the header
 * over them claims.
 *
 * 2026-12-03, the owner, having wiped Aztec's calendar, created a
 * recurring Fri+Sat for two weeks (published) and one gig on Wed Dec 9
 * (draft), with nobody having answered anything:
 *
 *     *"Gig Line-Up shows this text at the top 'Every published date
 *     someone has said they can play...' ...Not correct because no artist
 *     has responded to these gigs yet. AND, there's one gig that is a
 *     draft and doesn't show up on artist's calendars yet."*
 *
 *     *"i think we need to make the un-published gigs stand out more on
 *     Gig Line-Up tab so user can see which gigs are not published yet,
 *     so nothing falls in the cracks. now, on calendar page we have a
 *     banner at the top which i like."*
 *
 *     *"in the banner, the date lines, let's add the start and end time
 *     of the gig too, now we just show the start time. and can we make
 *     this banner section more colorful..."*
 *
 * THE SUBTITLE had been true once, which is why nobody caught it. The
 * board listed only nights with availability until 2026-11-21, when it
 * began listing EVERY upcoming date -- `_emptyState` was rewritten that
 * day for exactly that reason and the heading was not. "Published" was
 * never true: drafts are on this board deliberately, flagged rather than
 * filtered, because a pick on a night nobody can see is the thing most
 * likely to fall through the cracks.
 *
 * THE STRIP is not the calendar's banner re-rendered, and that is
 * deliberate: `_renderDraftBanner` owns `#venueDraftBanner`,
 * `#venueDraftList` and `#venueDraftPublishBtn`, and an element id
 * belongs to ONE place on a page (CLAUDE.md, the `#modalOverlay`
 * report) -- two nodes per id with a wired handler on whichever
 * `getElementById` returns first is the bug that report was. So it is a
 * strip of its own, reading the board's own rows so the count and the
 * cards cannot disagree, with no Publish button of its own.
 *
 * Run: node tests/js/an_unpublished_date_is_not_hidden_on_the_board.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const ROW_SRC = path.join(ROOT, 'app/static/js/gf-lineup-row.js');
const VL_SRC = path.join(ROOT, 'app/static/js/venue-lineup.js');
const PAGE = path.join(ROOT, 'app/venue-create-gigs.html');
const CG_SRC = path.join(ROOT, 'app/static/js/venue.create-gigs.js');

const EXPECTED_CHECKS = 99;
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
  console.log(failed ? `\n${failed} FAILED of ${checks}`
                     : `\nALL PASS (${checks})`);
  process.exitCode = failed ? 1 : 0;
});

const dom = new JSDOM(
  /* `#venueUnpublishedPanel` is where the strip renders from 2026-12-04:
     the owner moved it out of the section and into the Unpublished Gigs
     button's panel at the top of the calendar. The element lives on the
     PAGE, not inside the section, which is why it is a sibling here. */
  '<!doctype html><html><body>'
  + '<div id="venueUnpublishedPanel"></div>'
  + '<div id="lineup-tab">'
  + '<div id="lineupBody"></div></div></body></html>',
  { url: 'https://g.test/app/venue-create-gigs.html?venue_id=21',
    runScripts: 'outside-only' });
const w = dom.window;
w.eval(fs.readFileSync(ROW_SRC, 'utf8'));
w.eval(fs.readFileSync(VL_SRC, 'utf8'));
const VL = w.gfLineup;

const PAGE_HTML = fs.readFileSync(PAGE, 'utf8');
const CG = fs.readFileSync(CG_SRC, 'utf8');

function night(over) {
  return Object.assign({
    gig_id: 801, date: '2026-12-12', start_time: '19:00', end_time: '23:00',
    title: '', is_multi_slot: false, open_slots: 1,
    is_draft: false, available: [], awaiting: [], offers: [], booked: [],
  }, over || {});
}

/* `_draftStrip` returns a string; parse it so assertions ask the DOM. */
function strip(gigs) {
  const d = w.document.createElement('div');
  d.innerHTML = VL._draftStrip(gigs);
  return d.firstElementChild;
}
const flat = (el) => (el ? el.textContent : '').replace(/\s+/g, ' ').trim();

/* ── 1. the subtitle says what the board is ──────────────────────────── */
{
  /* Read out of the page, not out of a comment: the sentence ships in
     the HTML and a source check on the JS would never see it. */
  /* `#lineup-tab` is gone (2026-12-04): the board became a collapsible
     section at the top of the Calendar page. `indexOf` returned -1 and
     `slice(-1)` quietly handed back one character, so all five subtitle
     checks failed on a sentence that is still there -- a locator miss
     reading as a copy regression. Anchored on the section's body now,
     and asserted non-empty so the next rename fails loudly here. */
  const _i = PAGE_HTML.indexOf('id="lineupSectionBody"');
  ok('[subtitle] the Line-Up section is findable', _i > 0,
     'anchor #lineupSectionBody not in the page');
  const tab = PAGE_HTML.slice(_i);
  const head = tab.slice(0, tab.indexOf('id="lineupBody"'));
  const words = head.replace(/<!--[\s\S]*?-->/g, '')
                    .replace(/<[^>]+>/g, ' ')
                    .replace(/&mdash;/g, '-').replace(/\s+/g, ' ');

  ok('[subtitle] the old claim is gone',
     !/someone has said they can play/.test(words), words.slice(0, 200));
  ok('[subtitle] it no longer says "Every published date"',
     !/Every published date/.test(words), words.slice(0, 200));
  ok('[subtitle] it says every UPCOMING date',
     /[Ee]very upcoming date/.test(words), words.slice(0, 160));
  ok('[subtitle] and says answers are not required for a date to be here',
     /whether or not anybody has answered/i.test(words), words.slice(0, 220));
  ok('[subtitle] drafts are named, since they are on the board',
     /not published are here too/i.test(words)
     && /DRAFT/.test(words), words.slice(0, 320));
  ok('[subtitle] and it says artists cannot answer them',
     /cannot\s+see those or answer them/i.test(words), words.slice(0, 400));
  ok('[subtitle] the Finalize promise survives, which is the part that '
     + 'was true',
     /nothing is sent until you press Finalize Calendar/i.test(words));
}

/* ── 2. the strip appears only when there is a draft ─────────────────── */
{
  ok('[strip] nothing at all with no drafts',
     VL._draftStrip([night(), night({ gig_id: 802 })]) === '');
  ok('[strip] nothing for an empty board', VL._draftStrip([]) === '');
  ok('[strip] and a missing array is not a crash',
     VL._draftStrip(undefined) === '' && VL._draftStrip(null) === '');

  const el = strip([night(), night({ gig_id: 809, date: '2026-12-09',
                                     is_draft: true })]);
  ok('[strip] one draft among three published nights draws it', !!el);
  ok('[strip] and counts ONE, not the whole board',
     /\b1 Unpublished Date\b/.test(flat(el)), flat(el).slice(0, 120));
  /* "CANNOT SEE ... YET" since 2026-12-04, the owner: *"change text '1
     Unpublished Date On This Board — Artists Cannot Answer It' to
     '...Artists Cannot See These Yet'"*. His wording is the stronger
     fact and the earlier one in the chain -- `block_if_draft` gates all
     four artist doors, so a draft is absent from every artist calendar
     rather than merely unanswerable.

     No trailing `\b`: `textContent` runs the heading straight into the
     next line and letter-to-letter is not a word boundary, so the
     obvious assertion fails against correct output. Anchored on what
     follows instead. */
  ok('[strip] singular reads "It", not "These"',
     /Cannot See It Yet[^a-z]/.test(flat(el))
     && !/Cannot See These/.test(flat(el)), flat(el).slice(0, 160));
}

/* ── 3. the count is the thing that falls through the cracks ─────────── */
{
  const el = strip([
    night({ gig_id: 809, date: '2026-12-09', is_draft: true }),
    night({ gig_id: 810, date: '2026-12-16', is_draft: true }),
    night(),
  ]);
  const txt = flat(el);
  ok('[strip] two drafts count two', /\b2 Unpublished Dates\b/.test(txt), txt.slice(0, 120));
  ok('[strip] plural reads "These"', /Cannot See These Yet/.test(txt)
     && !/Cannot See It Yet[^a-z]/.test(txt), txt.slice(0, 160));
  /* IT SAYS THE WORD DRAFT, which the old sentence never did (2026-12-04,
     the owner: *"this text is wrong ... they are still Drafts, right?
     make this say DRAFT so the user knows these are draft gigs and they
     need to publish them so artists will add availability."*). */
  ok('[strip] it says the word DRAFT',
     /\bDRAFTS?\b/.test(txt), txt.slice(0, 300));
  ok('[strip] and that nobody can mark availability until published',
     /nobody can mark themselves available/i.test(txt)
     && /start adding availability/i.test(txt), txt.slice(0, 300));
  /* Kept, as the LAST clause rather than the first: it is still the
     thing that bites at send time, it just no longer leads. */
  ok('[strip] it still says Finalize SKIPS them -- the actual trap',
     /Finalize Calendar skips them/i.test(txt), txt.slice(0, 400));
  /* It used to say "publish on the Calendar tab first"; since the strip
     grew its own buttons the fix is HERE, so the sentence says so. */
  ok('[strip] and that the fix is on this screen',
     /publish them right here/i.test(txt)
     && !/Calendar.{0,10}tab first/i.test(txt), txt.slice(0, 340));
  /* REVERSED THE SAME DAY. This asserted the strip carried no Publish
     button, on the reasoning that publishing was the Calendar tab's job
     and the link below went there. The owner's next message: *"in the
     banner we just added, let's add the 'Publish All' button right
     justified, just like we have it on the Calendar banner"* and *"the
     user can do everything in all places so they don't have to click
     around everywhere."* Repointed rather than deleted, because the pair
     is the decision: it HAS the buttons, and it still does not duplicate
     the calendar banner's element ids (checked below). */
  ok('[strip] it DOES carry the bulk button now',
     /Publish All Gigs/.test(el.innerHTML));
  ok('[strip] nor any of the calendar banner\'s element ids',
     !/venueDraft/.test(el.innerHTML),
     'an element id belongs to one place on a page');

  /* Soonest first: the order the venue acts in. */
  const dates = Array.from(el.querySelectorAll('.vl-draft-row'))
    .map(r => r.dataset.gig);
  ok('[strip] one row per draft', dates.length === 2, String(dates));
  ok('[strip] soonest first', dates[0] === '809' && dates[1] === '810',
     String(dates));
}

/* ── 4. the rows carry the SPAN, not the start alone ─────────────────── */
{
  const el = strip([night({ gig_id: 809, is_draft: true,
                            start_time: '19:00', end_time: '23:00' })]);
  const row = el.querySelector('.vl-draft-row');
  ok('[row] both ends of the night are printed',
     /7:00 PM/.test(row.textContent) && /11:00 PM/.test(row.textContent),
     flat(row));
  ok('[row] joined by an en dash, the spelling headTime already uses',
     /7:00 PM\s*–\s*11:00 PM/.test(row.textContent), flat(row));

  const noEnd = strip([night({ gig_id: 809, is_draft: true,
                               start_time: '19:00', end_time: null })]);
  const r2 = noEnd.querySelector('.vl-draft-row');
  ok('[row] a night with no end keeps the bare start',
     /7:00 PM/.test(r2.textContent) && !/–/.test(r2.textContent),
     flat(r2));
}

/* ── 5. a draft title is escaped ─────────────────────────────────────── */
{
  const el = strip([night({ gig_id: 809, is_draft: true,
                            title: '<img src=x onerror=alert(1)>' })]);
  ok('[row] a venue-typed title is escaped, not injected',
     !/<img/.test(el.innerHTML) && /&lt;img/.test(el.innerHTML),
     el.innerHTML.slice(0, 120));
}

/* ── 6. the strip is wired, and ABOVE the guard that would eat it ───── */
{
  /* These rows are <button>s, and `_onClick`'s
     `closest('button, a, select, input, textarea, label')` bail sits
     between the controls and the act rows -- so a handler added after it
     never runs and the row silently does nothing, which is
     indistinguishable from a dead button. Positional, because both
     orderings contain the same lines. */
  const VLS = fs.readFileSync(VL_SRC, 'utf8');
  const arm = VLS.indexOf(".closest('.vl-draft-row')");
  const guard = VLS.indexOf("closest('button, a, select, input, textarea, label')");
  ok('[wiring] the strip has a click arm', arm > 0);
  ok('[wiring] and it is ABOVE the button bail',
     arm > 0 && guard > 0 && arm < guard,
     'arm=' + arm + ' guard=' + guard);
  ok('[wiring] it opens through window.openGigById, not a second modal',
     /draftRow\.dataset\.gig[\s\S]{0,400}openGigById/.test(VLS));
}

/* ── 7. render puts it above the Finalize bar ────────────────────────── */
{
  VL._state.avail = { gigs: [night({ gig_id: 809, date: '2026-12-09',
                                     is_draft: true }), night()] };
  VL._state.picks = { gigs: [], pick_count: 0 };
  VL.render();
  const host = w.document.getElementById('lineupBody');
  const panel = w.document.getElementById('venueUnpublishedPanel');
  /* IN THE PANEL, NOT THE BOARD (2026-12-04): *"unpublished button, when
     clicked show the banner we have already under Gig Line-Up ... then,
     we can lose the banners under Gig Line-Up all together."* Same
     renderer, same markup, different mount -- so what this pins is that
     `render()` writes it to the panel and that it is NOT left in the
     board as well, which would be the duplication the move removed. */
  ok('[render] the strip is in the top panel',
     /Unpublished Date/.test(panel.textContent), panel.textContent.slice(0, 120));
  ok('[render] and no longer duplicated in the board',
     !/Unpublished Date/.test(host.textContent));
  /* The count the alert strip's button reads, published by the same
     pass. Without it the button says 0 over a full panel. */
  ok('[render] and the panel publishes its count',
     panel.getAttribute('data-gf-count') === '1',
     panel.getAttribute('data-gf-count'));

  VL._state.avail = { gigs: [night(), night({ gig_id: 802 })] };
  VL.render();
  ok('[render] and absent when nothing is a draft',
     !/Unpublished Date/.test(
       w.document.getElementById('venueUnpublishedPanel').textContent)
     && !/Unpublished Date/.test(
       w.document.getElementById('lineupBody').textContent));
}

/* ── 8. the calendar banner's own date lines ─────────────────────────── */
{
  /* Source-level, because `_renderDraftBanner` lives inside a 252KB IIFE
     that `venue_draft_banner_dom.js` slices; that suite drives the
     function and this one pins the two decisions it cannot see. */
  ok('[banner] it formats an end time, not just a start',
     /g\.end_time \? ' \\u2013 ' \+ formatTime12Hour\(g\.end_time\)/.test(CG)
     || /end_time[\s\S]{0,80}formatTime12Hour\(g\.end_time\)/.test(CG),
     'the owner asked for the span, not the start');
  ok('[banner] through formatTime12Hour on BOTH ends, so one formatter '
     + 'spells the pair',
     (CG.match(/formatTime12Hour\(g\.(start|end)_time\)/g) || []).length >= 2);
  ok('[banner] a gig title still goes through textContent',
     /r\.textContent = \(_when \? ' \\u00b7 ' : ''\) \+ _rest\.join/.test(CG),
     'a venue-typed title must never reach innerHTML');
  /* The box itself. Green as asked, and STILL dashed: the dash is the
     channel a colour-blind reader has, and `.calendar .gig.draft` is
     dashed for the same reason. */
  const box = PAGE_HTML.slice(PAGE_HTML.indexOf('id="venueDraftBanner"'),
                              PAGE_HTML.indexOf('id="venueDraftToggle"'));
  ok('[banner] the outline is green', /border:1px dashed rgba\(16,185,129/.test(box),
     box.replace(/\s+/g, ' ').slice(0, 220));
  ok('[banner] and still DASHED, which is the colour-blind channel',
     /dashed/.test(box) && !/border:1px solid/.test(box));
}

/* ── 9. the publish buttons the owner asked for on every surface ─────── */
{
  /* 2026-12-03: *"the user can do everything in all places so they don't
     have to click around everywhere."* Four surfaces now carry a publish
     control, and the point of these checks is that they carry the SAME
     one -- four buttons calling four copies of confirm/publish/ask is
     four places for the roster ask to drift, and the owner specifically
     asked on 11-23 that the confirmation be shared. */
  const R = w.gfLineupRow;
  ok('[labels] the bulk label is the owner\'s rename',
     R.TEXT.publishAll === 'Publish All Gigs', R.TEXT.publishAll);
  ok('[labels] and the per-gig one is spelled once',
     R.TEXT.publishOne === 'Publish This Gig', R.TEXT.publishOne);

  const el = strip([night({ gig_id: 809, date: '2026-12-09', is_draft: true }),
                    night({ gig_id: 810, date: '2026-12-16', is_draft: true })]);

  const all = el.querySelector('#lineupPublishAllBtn');
  ok('[strip] it has a Publish All Gigs button', !!all);
  ok('[strip] reading the shared label, not a local spelling',
     all && all.textContent.trim() === R.TEXT.publishAll,
     all && all.textContent);
  /* Right-justified: the heading takes `flex:1` beside it, which is the
     same shape the calendar banner uses. There is no layout engine here,
     so this reads the declaration -- stated plainly, as
     `every_subtab_row_is_in_flow.js` does. */
  const headRow = all && all.parentElement;
  ok('[strip] the heading flexes and the button does not, so the button '
     + 'sits right',
     /display:flex/.test(headRow.getAttribute('style') || '')
     && /flex:1/.test(headRow.firstElementChild.getAttribute('style') || '')
     && /flex-shrink:0/.test(all.getAttribute('style') || ''),
     headRow.getAttribute('style'));

  const perDate = Array.from(el.querySelectorAll('.vl-draft-pub'));
  ok('[strip] one Publish This Gig per date', perDate.length === 2,
     String(perDate.length));
  ok('[strip] each names its own gig',
     perDate.map(b => b.dataset.gig).join(',') === '809,810',
     perDate.map(b => b.dataset.gig).join(','));
  /* A button cannot nest inside a button -- the browser drops one, which
     is why the calendar banner's Publish All already sat OUTSIDE its
     headline toggle. So the date line is a wrapper holding two
     siblings. */
  ok('[strip] the publish button is a SIBLING of the row, not inside it',
     perDate.every(b => !b.closest('.vl-draft-row')),
     'a button inside a button is dropped by the browser');
  ok('[strip] and the row still flexes so the button lands right',
     perDate.every(b => /flex-shrink:0/.test(b.getAttribute('style') || '')));
}

/* ── 10. a draft CARD says what it is, and offers the fix ────────────── */
{
  const draftCard = (over) => {
    const d = w.document.createElement('div');
    d.innerHTML = VL._gigCard(night(Object.assign({ is_draft: true }, over)),
                              {});
    return d.querySelector('.lineup-gig');
  };
  const el = draftCard();
  const txt = flat(el);

  /* The counts line used to read "Nobody available yet · nobody on your
     list to ask · 1 open slot" on a night nobody could see. Every count
     on it was zero BECAUSE the night was unpublished, so it reported the
     consequence of the state instead of the state. */
  ok('[card] the worthless counts line is gone',
     !/Nobody available yet/.test(txt), txt.slice(0, 200));
  ok('[card] replaced by the owner\'s sentence',
     txt.indexOf(w.gfLineupRow.TEXT.draftCardLine) >= 0, txt.slice(0, 220));
  ok('[card] which still says DRAFT in WORDS -- the chip is gone and the '
     + 'amber edge is no use to a colour-blind reader',
     /DRAFT GIG/.test(txt), txt.slice(0, 160));
  ok('[card] and says what publishing achieves, not just that it is needed',
     /add their availability/.test(txt));

  /* The chip beside the title: *"remove the DRAFT you have to the right
     of the gig title"*. One mention, not two. */
  ok('[card] exactly one DRAFT in the card, not a chip as well',
     (txt.match(/DRAFT/g) || []).length === 1,
     JSON.stringify(txt.match(/DRAFT/g)));

  const pub = el.querySelector('.vl-draft-pub');
  ok('[card] it carries its own Publish This Gig', !!pub);
  ok('[card] naming this gig', pub && pub.dataset.gig === '801',
     pub && pub.dataset.gig);
  ok('[card] with the shared label',
     pub && pub.textContent.trim() === w.gfLineupRow.TEXT.publishOne);

  /* And a published night is untouched by all of it. */
  const open = (() => {
    const d = w.document.createElement('div');
    d.innerHTML = VL._gigCard(night(), {});
    return d.querySelector('.lineup-gig');
  })();
  ok('[card] a published night keeps its counts line',
     /Nobody available yet/.test(flat(open)), flat(open).slice(0, 160));
  ok('[card] and gets no publish button',
     !open.querySelector('.vl-draft-pub'));
  ok('[card] and says nothing about drafts',
     !/DRAFT/.test(flat(open)));
}

/* ── 11. all four surfaces reach ONE sequence ────────────────────────── */
{
  const VLS = fs.readFileSync(VL_SRC, 'utf8');
  ok('[one door] the board calls the shared per-gig publish',
     /window\.gfPublishOneGig/.test(VLS));
  ok('[one door] and the shared bulk publish',
     /window\.gfPublishAllDrafts/.test(VLS));
  ok('[one door] the board does not POST to the publish endpoint itself',
     !/gigs\/publish/.test(VLS) && !/\/publish'/.test(VLS),
     'a second copy of the sequence is a second place for the roster ask '
     + 'to drift');
  /* The publish arms must sit above the `closest('button, ...')` bail,
     for the same reason the strip rows do: they ARE buttons, so a handler
     added after it never runs. Positional -- both orderings contain the
     same lines. */
  const pubArm = VLS.indexOf(".closest('.vl-draft-pub')");
  const guard = VLS.indexOf("closest('button, a, select, input, textarea, label')");
  ok('[one door] and the publish arm is above the button bail',
     pubArm > 0 && guard > 0 && pubArm < guard,
     'arm=' + pubArm + ' guard=' + guard);

  /* The calendar banner's own copy, and its rename. */
  /* Comments stripped first: several of them quote the owner saying
     "Publish All", and one quotes the rename itself -- so the naive
     positive check passes on prose while the button still reads the old
     label. The same strip-before-asserting rule that has bitten the
     Python side twice. */
  const PAGE_CODE = PAGE_HTML.replace(/<!--[\s\S]*?-->/g, '');
  ok('[banner] the bulk button is renamed',
     />\s*Publish All Gigs\s*</.test(PAGE_CODE)
     && !/>\s*Publish All\s*</.test(PAGE_CODE),
     'the owner: "rename button to Publish All Gigs wherever we use this"');
  ok('[banner] its expanded rows carry a per-date publish',
     /_R\.publishOne \|\| 'Publish This Gig'/.test(CG),
     'with the literal as the fallback arm, since a stale cached '
     + 'gf-lineup-row.js would otherwise print "undefined"');
  ok('[banner] through the same global door, not a local closure',
     /window\.gfPublishOneGig\(g\.id\)/.test(CG),
     'a closure reference also breaks the sliced jsdom suite');
  ok('[banner] and it stops propagation so it does not also open the gig',
     /stopPropagation/.test(CG));
}

/* ── 12. the fill decides the text, and the button sits right ────────── */
{
  /* 2026-12-03, the owner: *"Publish This Gig buttons, text needs to be
     black with this green button. do this for all. same with calendar
     page 'Publish This Gig' button"*.
  
     He is restating a rule this tree already has: `.calendar .gig.open`
     fills with this same `#10b981` and sets `color:#000000`, and
     `artist-availability-bulk.js` names the pair `ON_GREEN`/`ON_RED`
     because light text on this green is washed out. So the check is on
     the PAIR, not on a hex in isolation -- a future change to the fill
     has to move the text with it. */
  const R = w.gfLineupRow;
  ok('[colour] the pair is named, not typed at each button',
     R.TEXT.publishFill === '#10b981'
     && R.TEXT.publishOnFill === '#000000',
     R.TEXT.publishFill + ' / ' + R.TEXT.publishOnFill);
  /* The rule's origin: `.calendar .gig.open` fills with this same green
     and sets this same text colour. Sliced to the end of the RULE rather
     than a fixed character window -- that block carries a gradient, a
     box-shadow and a long comment, so 400 chars lands short of the
     declaration and the check fails against correct CSS. */
  const openRule = (() => {
    const i = PAGE_HTML.indexOf('.calendar .gig.open {');
    return i < 0 ? '' : PAGE_HTML.slice(i, PAGE_HTML.indexOf('}', i));
  })();
  ok('[colour] and it is the calendar\'s own pair for this fill',
     openRule.indexOf(R.TEXT.publishFill) >= 0
     && openRule.indexOf(R.TEXT.publishOnFill) >= 0,
     'the green bubble sets this same pair, which is where the rule '
     + 'comes from: ' + openRule.replace(/\s+/g, ' ').slice(0, 160));

  const els = [];
  {
    const st = strip([night({ gig_id: 809, is_draft: true })]);
    els.push(...Array.from(st.querySelectorAll('.vl-draft-pub')));
    els.push(st.querySelector('#lineupPublishAllBtn'));
  }
  {
    const d = w.document.createElement('div');
    d.innerHTML = VL._gigCard(night({ is_draft: true }), {});
    els.push(...Array.from(d.querySelectorAll('.vl-draft-pub')));
  }
  ok('[colour] three green buttons on this board', els.length === 3,
     String(els.length));
  ok('[colour] every one of them is black on green',
     els.every(b => {
       const st = b.getAttribute('style') || '';
       return st.indexOf('color:' + R.TEXT.publishOnFill) >= 0
           && st.indexOf('background:' + R.TEXT.publishFill) >= 0;
     }),
     els.map(b => (b.getAttribute('style') || '').slice(0, 70)).join(' | '));
  ok('[colour] and none of them is white on it',
     els.every(b => !/color:#fff/i.test(b.getAttribute('style') || '')));

  /* The calendar page's two static ones, which CSS cannot inherit from
     `gf-lineup-row.js`. `.btn.primary` sets a light text colour, so the
     override has to sit with the fill. */
  const PC = PAGE_HTML.replace(/<!--[\s\S]*?-->/g, '');
  const oneBtn = /<button[^>]*id="publishGigBtn"[^>]*>/.exec(PC);
  ok('[colour] the gig modal\'s Publish This Gig is black on green',
     oneBtn && /background:#10b981/.test(oneBtn[0])
     && /color:#000000/.test(oneBtn[0]),
     oneBtn && oneBtn[0]);
  const allBtn = /<button[^>]*id="venueDraftPublishBtn"[^>]*>/.exec(PC);
  ok('[colour] and so is the banner\'s Publish All Gigs',
     allBtn && /color:#000000/.test(allBtn[0]), allBtn && allBtn[0]);
  ok('[colour] no green publish button is left on white text',
     !/background:#10b981;[^>"]*color:#fff/i.test(PC));

  /* THE DRAFT CARD'S BUTTON SITS RIGHT, on the DRAFT GIG line rather
     than under it. No layout engine here, so this reads the declared
     flex shape -- stated plainly, the way `every_subtab_row_is_in_flow`
     does. */
  const d2 = w.document.createElement('div');
  d2.innerHTML = VL._gigCard(night({ is_draft: true }), {});
  const btn = d2.querySelector('.vl-draft-pub');
  const row = btn.parentElement;
  ok('[layout] the button shares a row with the DRAFT GIG line',
     /DRAFT GIG/.test(row.textContent),
     'it was on its own line under the text');
  ok('[layout] that row is a flex row',
     /display:flex/.test(row.getAttribute('style') || ''),
     row.getAttribute('style'));
  ok('[layout] the sentence takes the slack and the button does not, '
     + 'so the button lands right',
     /flex:1/.test(row.firstElementChild.getAttribute('style') || '')
     && /flex-shrink:0/.test(btn.getAttribute('style') || ''),
     row.firstElementChild.getAttribute('style'));
  ok('[layout] and the button is LAST in the row, not first',
     row.lastElementChild === btn);

  /* A published card keeps its single-line counts row and gains no flex
     wrapper -- the branch has two arms and only one was asserted. */
  const d3 = w.document.createElement('div');
  d3.innerHTML = VL._gigCard(night(), {});
  ok('[layout] a published card has no publish row',
     !d3.querySelector('.vl-draft-pub')
     && /Nobody available yet/.test(flat(d3.querySelector('.lineup-gig'))));
}

/* ── 13. a draft cannot be asked about, so it is not offered the list ── */
{
  /* 2026-12-04, the owner: *"what's confusing is the DRAFT gigs have the
     'Show the 2 you could ask' ... But, they can't ask anyone since it's
     a draft gig, so this option should go away, that will help."*
  
     He is right about the cause: `ask_dates` and `nudge_for_availability`
     both refuse a draft -- an act cannot SEE an unpublished date -- so
     every row of that list rendered a dead chip where the Ask button
     goes. A disclosure whose entire contents are refusals teaches the
     venue nothing except that the screen is broken. */
  const chase = [{ artist_id: 1, artist_name: 'Act One', can_nudge: true },
                 { artist_id: 2, artist_name: 'Act Two', can_nudge: true }];
  const openCard = (over) => {
    VL._state.expanded = { 801: true };
    VL._state.chaseOpen = {};
    const d = w.document.createElement('div');
    d.innerHTML = VL._gigCard(night(Object.assign({ awaiting: chase }, over)),
                              {});
    return d.querySelector('.lineup-gig');
  };

  const draft = flat(openCard({ is_draft: true }));
  ok('[draft] no "You Could Ask" disclosure',
     !/You Could Ask/i.test(draft) && !/You Have Not Heard/i.test(draft),
     draft.slice(0, 200));
  ok('[draft] and no dead Publish To Ask chip',
     !/Publish To Ask/.test(draft));
  /* The explanation MOVED TO THE TOOLTIPS (2026-12-04, the owner: *"i
     like this but it's also confusing. can you write this text in the
     appropriate hover text area over Draft and Hold Gig buttons"*), so
     the card carries no paragraph -- his *"i like that the Draft gig is
     basically worthless"*. What is left is the one line and its
     button. */
  ok('[draft] no explanatory paragraph on the card',
     !/Two ways on/i.test(draft) && !/cannot see it at all/i.test(draft),
     draft.slice(0, 260));
  ok('[draft] and no Search For New Artists, which leads nowhere here',
     !/Search For New Artists/.test(draft));
  ok('[draft] the DRAFT GIG line and its Publish button are what remain',
     /DRAFT GIG/.test(draft) && /Publish This Gig/.test(draft),
     draft.slice(0, 200));
  ok('[draft] and the retired sentence is gone from the shared labels',
     w.gfLineupRow.TEXT.draftWhy === undefined,
     'it lives in the two pills\' data-tooltip now');

  /* A PUBLISHED night keeps the list -- the branch has two arms. */
  const live = flat(openCard({ is_draft: false }));
  ok('[published] the chase disclosure is still there',
     /You Could Ask/i.test(live), live.slice(0, 200));
  ok('[published] Title Cased, as asked',
     /Show The 2 Artist\(s\) You Could Ask/.test(live),
     live.slice(0, 200));
  ok('[published] and no draft sentence',
     !/cannot see it at all/.test(live));
  VL._state.expanded = {};
}

/* ── 14. Finalize Calendar is always on screen ───────────────────────── */
{
  /* 2026-12-04, the owner: *"Gig Lineup tab, we lost the Finalize
     Calendar button we had before at the very top upper right corner of
     the page."*
  
     It had been removed with the counts line on 12-03, when he asked to
     *"lose this LINE"* -- the sentence, not the control. A whole button
     vanishing is indistinguishable from the screen having failed to
     render it, so with nothing picked it is drawn and DISABLED with the
     reason in its tooltip. Both states are pinned because a disabled
     button that never enables is the other half of this bug. */
  VL._state.avail = { gigs: [night(), night({ gig_id: 802 })] };
  VL._state.picks = { gigs: [], pick_count: 0 };
  VL.render();
  const host = w.document.getElementById('lineupBody');
  /* THE BAR LEFT THE BOARD TOO (2026-12-04): *"then, we can lose the
     banners under Gig Line-Up all together."* `_finalizeBar` is still
     its only renderer, and every fact below -- drawn, disabled, the
     reason in the tooltip, right-justified, no counts line -- is a fact
     about what that function produces. So they are read off the builder,
     the same way this suite already reads `_sendNightBar`. Reading the
     board instead turned seven true checks red about a move that changed
     none of them. */
  const barHost = w.document.createElement('div');
  barHost.innerHTML = VL._finalizeBar();
  const bar = barHost.querySelector('#lineupFinalizeBar');
  const btn = barHost.querySelector('#lineupFinalizeBtn');
  ok('[finalize] the button is on screen with nothing picked', !!btn);
  ok('[finalize] disabled, not live-and-sending-nothing',
     btn && btn.disabled === true);
  ok('[finalize] and it says what to do instead of just being grey',
     btn && /pick an act/i.test(btn.getAttribute('title') || ''),
     btn && btn.getAttribute('title'));
  ok('[finalize] no counts line came back with it',
     !/acts? picked across/i.test(barHost.textContent),
     'the 12-03 decision stands: the sentence stays gone');
  ok('[finalize] the bar is all the builder emits, so it sits top-right',
     barHost.children.length === 1 && bar
     && bar.id === 'lineupFinalizeBar',
     barHost.innerHTML.slice(0, 120));
  ok('[finalize] and the board does not carry it any more',
     !host.querySelector('#lineupFinalizeBar'));
  ok('[finalize] right-justified with nothing beside it',
     /justify-content:flex-end/.test(bar.getAttribute('style') || ''),
     bar.getAttribute('style'));

  VL._state.picks = { gigs: [{ gig_id: 801, picks: [{ artist_name: 'A' }] }],
                      pick_count: 1, gig_count: 1 };
  VL.render();
  const barHost2 = w.document.createElement('div');
  barHost2.innerHTML = VL._finalizeBar();
  const btn2 = barHost2.querySelector('#lineupFinalizeBtn');
  ok('[finalize] a pick enables it', btn2 && btn2.disabled === false);
  ok('[finalize] and the panel and its sentence come back with the pick',
     /acts? picked across|act picked across/i.test(barHost2.textContent),
     barHost2.textContent.slice(0, 160));
}
