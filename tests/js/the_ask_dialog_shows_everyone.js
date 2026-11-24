/**
 * Everyone awaiting an answer is IN the ask dialog, and whoever cannot
 * be asked says why.
 *
 * 2026-11-23, the owner, having asked what the dialog lists and then
 * approved all three answers:
 *
 *   *"Select All / Select None toggle above the list, with a live count
 *   ('8 of 12 selected')... Raise the scroll window to ~10 rows and
 *   make it obvious it scrolls... Show the non-matching acts, greyed
 *   and unticked, with the reason -- 'Mike's DJ Set - doesn't fit any
 *   open slot on this night' -- instead of omitting them. That way
 *   'everyone is here' is literally true, and you learn why someone
 *   can't be asked rather than wondering where they went."*
 *
 * The third is the behavior change: the dialog used to be handed an
 * ALREADY-FILTERED list, so an act that did not fit the night, or was
 * asked yesterday, simply was not there -- indistinguishable from not
 * being on the venue's list at all.
 *
 * Driven through `window.gfAskArtistsDialog`, which is the exported
 * contract BOTH buttons use (the panel's nudge and the modal's Publish
 * This Gig), rather than through either caller -- so what is asserted
 * is the thing they share.
 *
 * Run: node tests/js/the_ask_dialog_shows_everyone.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const ROWSRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-lineup-row.js'), 'utf8');
const MODAL = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gig-modal.js'), 'utf8');

let failures = 0;
let ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
/* The floor and the explicit catch, both earned on 2026-11-23: an async
   file whose dialog stub stopped resolving hung, and `process.on('exit')`
   printed ALL PASS over a run that had executed nothing. */
const MIN_CHECKS = 55;
let crashed = null;
process.on('uncaughtException', (e) => { crashed = e; process.exitCode = 1; });
process.on('exit', () => {
  if (crashed) {
    console.log('\nCRASHED after ' + failures + ' failure(s): ' + crashed.stack);
    process.exitCode = 1;
    return;
  }
  if (ran < MIN_CHECKS) {
    console.log('\nONLY ' + ran + ' of ' + MIN_CHECKS + ' assertions ran '
                + '-- the file stopped early, so a pass means nothing');
    process.exitCode = 1;
    return;
  }
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else console.log('\nALL PASS');
});

const GIG_ID = 900;
const VENUE_ID = 20;

/* An act awaiting an answer. The defaults are askable; each override
   below turns exactly one reason on, so a row's state is readable from
   the fixture. */
function act(over) {
  return Object.assign({
    artist_id: 410, artist_name: 'Askable Act',
    artist_type: 'Live Band', band_formats: 'Full Band', styles: 'Rock',
    city: 'Shawnee', state: 'KS',
    matches_a_slot: true, can_nudge: true, nudged_at: null,
    matching_slots: [{ slot_id: 9701, slot_number: 1,
                       start_time: '19:00', end_time: '21:00' }],
  }, over || {});
}

function build() {
  const dom = new JSDOM('<!doctype html><html><body></body></html>', {
    url: 'http://localhost/app/venue-create-gigs.html?venue_id=' + VENUE_ID,
    runScripts: 'outside-only', pretendToBeVisual: true,
  });
  const w = dom.window;
  w.eval(ROWSRC);
  w.eval(MODAL);
  return w;
}

/* Opens the dialog and returns what `showConfirm` was handed, WITHOUT
   answering it -- the promise stays pending so the rendered content can
   be read. `_askArtistsDialog` calls `showConfirm` synchronously inside
   its Promise constructor, so `seen` is populated by the time this
   returns. */
function open(w, awaiting, isDraft) {
  let seen = null;
  w.showConfirm = function (title, message, onConfirm, onCancel, o) {
    seen = { title: title, opts: o || {} };
  };
  const promise = w.gfAskArtistsDialog({
    id: GIG_ID, venue_id: VENUE_ID, is_draft: !!isDraft,
    availability_awaiting: awaiting, availability_roster: [],
  });
  return { seen: seen, promise: promise,
           content: (seen && seen.opts.content) || null };
}

const boxes = (content) =>
  Array.from(content.querySelectorAll('input[type="checkbox"]'));
const buttons = (content) => Array.from(content.querySelectorAll('button'));
const flat = (content) =>
  String(content.textContent || '').replace(/\s+/g, ' ').trim();
/* A row is the <label> that holds a checkbox. */
const rows = (content) =>
  Array.from(content.querySelectorAll('label'));

(async function main() {
  const w0 = build();
  const T = w0.gfLineupRow.TEXT;
  check('the dialog is exported',
        typeof w0.gfAskArtistsDialog === 'function');

  console.log('\n── everyone is here, and the greyed ones say why ──');
  {
    const w = build();
    /* The askable act is deliberately LAST in the input. A fixture with
       it first makes the ordering assertion below vacuous -- dropping
       the sort then changes nothing, which is exactly what a mutation
       run reported. The server orders by name, so this is also the
       realistic case: Z-named act, A-named acts that cannot be asked. */
    const o = open(w, [
      act({ artist_id: 411, artist_name: 'Mikes DJ Set',
            artist_type: 'DJ', matches_a_slot: false, matching_slots: [] }),
      act({ artist_id: 412, artist_name: 'Asked Yesterday',
            can_nudge: false, nudged_at: '2026-11-22 10:00:00' }),
      act({ artist_id: 410, artist_name: 'Fits Fine' }),
    ], false);
    const txt = flat(o.content);
    check('the askable act is listed', txt.includes('Fits Fine'), txt);
    /* The two the dialog used to drop silently. */
    check('so is the act that does not fit the night',
          txt.includes('Mikes DJ Set'), txt);
    check('and the act inside its cooldown',
          txt.includes('Asked Yesterday'), txt);
    /* PER ROW, not document-wide. Asserting that both sentences appear
       somewhere passes just as well when they are attached to the wrong
       acts -- a mutation run swapped them and this suite said nothing.
       The reason is the entire point of showing a greyed row, so the
       row it sits in is the thing to pin. */
    const rowFor = (name) => {
      const r = rows(o.content).find((x) =>
        String(x.textContent || '').includes(name));
      return String((r || {}).textContent || '').replace(/\s+/g, ' ');
    };
    check('the non-fitting act carries the no-fit reason',
          rowFor('Mikes DJ Set').includes(T.askRowNofit),
          rowFor('Mikes DJ Set'));
    check('and not the cooldown one',
          !rowFor('Mikes DJ Set').includes(T.askRowAsked),
          rowFor('Mikes DJ Set'));
    check('the cooled act carries the cooldown reason',
          rowFor('Asked Yesterday').includes(T.askRowAsked),
          rowFor('Asked Yesterday'));
    check('and not the no-fit one',
          !rowFor('Asked Yesterday').includes(T.askRowNofit),
          rowFor('Asked Yesterday'));
    check('the askable act is given no reason at all',
          !rowFor('Fits Fine').includes(T.askRowNofit)
          && !rowFor('Fits Fine').includes(T.askRowAsked),
          rowFor('Fits Fine'));
    /* The two sentences must stay distinguishable. Checked on the
       CONSTANTS, because every assertion above compares against them --
       collapsing the two to one string would otherwise satisfy all of
       them at once. */
    check('and the two reasons are different sentences',
          T.askRowAsked !== T.askRowNofit, T.askRowAsked);

    const bs = boxes(o.content);
    check('three rows, three boxes', bs.length === 3, String(bs.length));
    const byId = {};
    bs.forEach((b) => { byId[b.value] = b; });
    check('the askable one is ticked and enabled',
          byId['410'].checked === true && byId['410'].disabled === false);
    check('the non-fitting one is unticked and disabled',
          byId['411'].checked === false && byId['411'].disabled === true);
    check('the cooled one is unticked and disabled',
          byId['412'].checked === false && byId['412'].disabled === true);

    /* ORDER: the act the venue can act on must not sit below three it
       cannot, which is the scrolling the count exists to warn about. */
    check('the tickable act is moved to the top of the list',
          bs[0].value === '410', bs.map((b) => b.value).join(','));
    /* And the greyed two keep their own order below it, so the list is
       not merely shuffled. */
    check('the greyed acts follow, in the order the server sent them',
          bs[1].value === '411' && bs[2].value === '412',
          bs.map((b) => b.value).join(','));

    /* A greyed row explains itself on hover with the fuller sentence,
       and the two sentences are not the same one. */
    const titles = rows(o.content).map((r) => r.getAttribute('title') || '');
    check('the greyed rows carry the fuller sentence as a tooltip',
          titles.includes(T.nofitTitle) && titles.includes(T.askedTitle),
          JSON.stringify(titles));
    check('and the askable row carries none',
          titles.filter((t) => !t).length === 1, JSON.stringify(titles));

    /* It must still be possible to send. A dialog that shows everyone
       and can email nobody would be a worse version of the old one. */
    const confirm = (o.seen.opts.buttons || [])
      .find((b) => /ask|send/i.test(b.text));
    confirm.onClick();
    const answer = await o.promise;
    check('only the tickable act is returned',
          JSON.stringify(answer) === '[410]', JSON.stringify(answer));
  }

  console.log('\n── Select All / Select None, and a live count ──');
  {
    const w = build();
    const o = open(w, [
      act({ artist_id: 410, artist_name: 'One' }),
      act({ artist_id: 411, artist_name: 'Two' }),
      act({ artist_id: 412, artist_name: 'Three' }),
      /* Present, not tickable -- so the count's denominator is tested
         against the TICKABLE total rather than the rows on screen. A
         denominator the venue can never reach reads as a bug. */
      act({ artist_id: 413, artist_name: 'Cannot Ask',
            matches_a_slot: false, matching_slots: [] }),
    ], false);
    const txt = () => flat(o.content);
    check('four rows are shown', boxes(o.content).length === 4);
    check('the count is denominated in the askable three',
          /3 of 3 selected/.test(txt()), txt());
    const toggle = buttons(o.content)
      .find((b) => new RegExp(T.selectAllLabel + '|' + T.selectNoneLabel)
        .test(b.textContent));
    check('a toggle is offered', !!toggle);
    check('and reads Select None while everything is ticked',
          toggle.textContent === T.selectNoneLabel, toggle.textContent);
    /* The two labels must not be the same string. Every assertion in
       this block compares the button against a constant, so spelling
       both of them "Select All" satisfies all of them while leaving the
       venue a button that never says what it will do -- which is what a
       mutation run demonstrated. */
    check('and the two labels are actually different words',
          T.selectAllLabel !== T.selectNoneLabel,
          T.selectAllLabel + ' / ' + T.selectNoneLabel);
    check('each naming the action it performs',
          /all/i.test(T.selectAllLabel) && /none/i.test(T.selectNoneLabel),
          T.selectAllLabel + ' / ' + T.selectNoneLabel);

    toggle.click();
    check('clicking it unticks every askable act',
          boxes(o.content).filter((b) => b.checked).length === 0);
    check('the count follows', /0 of 3 selected/.test(txt()), txt());
    check('and the label flips to Select All',
          toggle.textContent === T.selectAllLabel, toggle.textContent);
    /* The disabled row must not be swept up by Select All -- it would
       send an id the server refuses. */
    toggle.click();
    check('clicking again re-ticks the askable acts',
          boxes(o.content).filter((b) => b.checked).length === 3);
    check('and never the one that cannot be asked',
          boxes(o.content).find((b) => b.value === '413').checked === false);
    check('the count is back', /3 of 3 selected/.test(txt()), txt());

    /* The count is derived from the boxes on every change, never from a
       counter of its own -- which is how a count comes to disagree with
       the list above it. */
    const one = boxes(o.content).find((b) => b.value === '411');
    one.checked = false;
    one.dispatchEvent(new w.Event('change'));
    check('un-ticking one act updates the count',
          /2 of 3 selected/.test(txt()), txt());
    check('and the toggle offers Select All again',
          toggle.textContent === T.selectAllLabel, toggle.textContent);

    const confirm = (o.seen.opts.buttons || [])
      .find((b) => /ask|send/i.test(b.text));
    confirm.onClick();
    const answer = await o.promise;
    check('the two still ticked are the ones returned',
          JSON.stringify(answer.slice().sort()) === '[410,412]',
          JSON.stringify(answer));
  }

  console.log('\n── about ten rows before it scrolls ──');
  {
    const w = build();
    const many = [];
    for (let i = 0; i < 14; i++) {
      many.push(act({ artist_id: 500 + i, artist_name: 'Act ' + i }));
    }
    const o = open(w, many, false);
    check('every act is rendered, not a page of them',
          boxes(o.content).length === 14, String(boxes(o.content).length));
    /* The DECLARED height, not a computed one: jsdom has no layout
       engine, so a geometry assertion here would be vacuous
       (CLAUDE.md). What is pinned is the value this file controls. */
    const box = Array.from(o.content.querySelectorAll('div'))
      .find((d) => /max-height/.test(d.getAttribute('style') || ''));
    check('the list has a scroll window', !!box);
    const px = parseInt((box.getAttribute('style')
      .match(/max-height:\s*(\d+)px/) || [])[1], 10);
    check('about ten rows tall, not eight', px >= 240 && px <= 300,
          String(px));
    check('and it scrolls rather than clipping',
          /overflow-y:\s*auto/.test(box.getAttribute('style')));
    check('the count tells them there is more than fits',
          /14 of 14 selected/.test(flat(o.content)), flat(o.content));
  }

  console.log('\n── nobody can be asked: the list says why ──');
  {
    const w = build();
    const o = open(w, [
      act({ artist_id: 411, artist_name: 'Wrong Type',
            matches_a_slot: false, matching_slots: [] }),
      act({ artist_id: 412, artist_name: 'Asked Yesterday',
            can_nudge: false, nudged_at: '2026-11-22 10:00:00' }),
    ], true);
    const txt = flat(o.content);
    /* This is the case the old dialog answered with an empty box and a
       sentence. Showing the two names and their reasons is the whole
       point of the change. */
    check('the acts are still listed',
          txt.includes('Wrong Type') && txt.includes('Asked Yesterday'), txt);
    check('with their reasons',
          txt.includes(T.askRowNofit) && txt.includes(T.askRowAsked), txt);
    check('it says nobody is waiting to be asked',
          txt.includes(T.publishNoAskNote.slice(0, 40)), txt);
    check('and explains the greyed list',
          txt.includes(T.askBlockedNote.slice(0, 40)), txt);
    check('no tick box is enabled',
          boxes(o.content).every((b) => b.disabled), txt);
    check('and no Select All is offered over nothing',
          !buttons(o.content).some((b) =>
            new RegExp(T.selectAllLabel).test(b.textContent)),
          buttons(o.content).map((b) => b.textContent).join(','));
    /* It still confirms, because publishing is still what makes the
       date visible -- and it says PUBLISH, not publish-and-ask. */
    const labels = (o.seen.opts.buttons || []).map((b) => b.text);
    check('the confirm is a plain publish',
          labels.some((l) => /^Publish This Gig$/.test(l)),
          JSON.stringify(labels));
    check('and not publish-and-ask over an empty list',
          !labels.includes(T.publishAndAskLabel), JSON.stringify(labels));
    const go = (o.seen.opts.buttons || [])
      .find((b) => /^Publish This Gig$/.test(b.text));
    go.onClick();
    const answer = await o.promise;
    check('answering it publishes and emails nobody',
          Array.isArray(answer) && answer.length === 0,
          JSON.stringify(answer));
  }

  console.log('\n── the note matches the venue\'s booking mode ──');
  {
    /* 2026-11-24. `_wirePublishOneGig` opens this dialog at BOTH kinds
       of venue, and `publishFirstNote` is only true at one of them:
       `not_venue_books_sql` excludes hand-booking venues from the
       open-gig sweep, so an artist-books venue IS in it and publishing
       really does blast. The note written to stop a venue mis-guessing
       about email was telling half of them the opposite. */
    const noteOf = (books) => {
      const w = build();
      let seen = null;
      w.showConfirm = function (t, m, c, x, o) { seen = o; };
      w.gfAskArtistsDialog(Object.assign(
        { id: GIG_ID, venue_id: VENUE_ID, is_draft: true,
          availability_awaiting: [act({})], availability_roster: [] },
        books === 'absent' ? {} : { venue_books: books }));
      return flat(seen.content);
    };

    const hand = noteOf(true);
    check('a hand-booking venue is told publishing emails nobody',
          hand.includes(T.publishFirstNote.slice(0, 50)), hand.slice(0, 200));

    const open = noteOf(false);
    /* Not `includes(T.publishOpenNote)`: that compares the output
       against the very constant a change would alter, so it passes
       whatever the sentence says. A mutation run proved it -- rewriting
       the note to "Publishing emails nobody." passed every check here.
       So the assertion is on the CLAIM, in every phrasing of it that
       would be wrong at an artist-books venue. */
    const NO_EMAIL_CLAIM =
      /does not email|emails nobody|no email|nobody is emailed|sends no open-gig/i;
    check('an artist-books venue is not told publishing emails nobody',
          !NO_EMAIL_CLAIM.test(open), open.slice(0, 240));
    check('it is told GigsFill DOES email the artists nearby',
          /GigsFill emails the artists nearby/i.test(open),
          open.slice(0, 240));
    check('and names the blast',
          /open-gig blast/i.test(open), open.slice(0, 240));
    check('and that it does not choose who',
          /do not choose who/i.test(open), open.slice(0, 240));
    check('and that any of them can book it',
          /can book this date/i.test(open), open.slice(0, 240));
    /* The two notes must not be the same sentence, or this whole block
       passes on a copy that never branched. */
    check('the two notes really differ',
          T.publishFirstNote !== T.publishOpenNote);

    const unknown = noteOf('absent');
    check('an unknown mode claims nothing about email',
          !/does not email anyone/.test(unknown)
          && !/GigsFill emails/.test(unknown), unknown.slice(0, 240));
    check('but still says publishing makes it visible',
          /visible to artists/i.test(unknown), unknown.slice(0, 240));
    check('and that is its own third sentence',
          T.publishPlainNote !== T.publishFirstNote
          && T.publishPlainNote !== T.publishOpenNote);
  }

  console.log('\n── the ask-panel line is for the venue that has one ──');
  {
    /* `publishNoAskNote` ends *"You can ask them from this panel
       afterwards"* -- a panel an artist-books venue does not have. */
    const nobodyFor = (books) => {
      const w = build();
      let seen = null;
      w.showConfirm = function (t, m, c, x, o) { seen = o; };
      w.gfAskArtistsDialog({
        id: GIG_ID, venue_id: VENUE_ID, is_draft: true,
        venue_books: books, availability_awaiting: [],
        availability_roster: [] });
      return flat(seen.content);
    };
    check('a hand-booking venue with nobody to ask is told why',
          nobodyFor(true).includes(T.publishNoAskNote.slice(0, 40)),
          nobodyFor(true).slice(0, 240));
    check('an artist-books venue is not pointed at a panel it lacks',
          !nobodyFor(false).includes(T.publishNoAskNote.slice(0, 40)),
          nobodyFor(false).slice(0, 240));
  }

  console.log('\n── an empty preferred list has nothing to show ──');
  {
    const w = build();
    const o = open(w, [], true);
    check('no rows', boxes(o.content).length === 0);
    check('but it still says why no email goes out',
          flat(o.content).includes(T.publishNoAskNote.slice(0, 40)),
          flat(o.content));
    /* The blocked-list sentence would be a lie here: there is no list. */
    check('and does not explain a greyed list that is not there',
          !flat(o.content).includes(T.askBlockedNote.slice(0, 40)),
          flat(o.content));
  }
})().catch((e) => { crashed = e; process.exitCode = 1; });
