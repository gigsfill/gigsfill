/**
 * The band calendar's corner marks, driven in jsdom against the REAL
 * app/static/js/band-calendar.js.
 *
 * 2026-11-18, the owner, on Fifty Proof's calendar: *"i see red JC in lower
 * left corner, which is there because Fridays Past has a gig booked, not that
 * JC is unavailable, so this is confusing... it should show 'Fridays Past -
 * Booked', since I know I'm in that band!"* And: *"the JC is availability, and
 * is only there when JC is unavailable."*
 *
 * So the member square means AVAILABILITY. A square whose only cause is a
 * booking with a band the VIEWER controls is replaced, for that viewer, by
 * that band's name. Everyone else still sees the bare square with no cause —
 * the rule this calendar is built on, and the half this must not break.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/band-calendar.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) { console.log('  ok   ' + name); }
  else { failures++; console.log('  FAIL ' + name + (extra ? '  — ' + extra : '')); }
}

// The day is DERIVED, not pinned. `mount()` takes no `month` option at all
// -- `band-calendar.js` always renders the CURRENT month -- so a hard-coded
// '2026-11-17' was green only while the real month was November 2026 and went
// red on December 1st, with `[data-day=...]` matching nothing and the whole
// file dying on a null cell. Same lesson as the three backend tests that
// passed only between 5pm and 1am Pacific: a test that cannot control the
// clock has to build its dates FROM it.
const _NOW = new Date();
const MONTH = _NOW.getFullYear() + '-'
            + String(_NOW.getMonth() + 1).padStart(2, '0');
const DAY = MONTH + '-17';

// One member of Fifty Proof: John Carta, who also plays in Fridays Past.
function payload(entry, extra) {
  return Object.assign({
    days: entry ? { [DAY]: [entry] } : {},
    members: [{ user_id: 1, name: 'John Carta', is_self: true },
              { user_id: 2, name: 'Scott Larson', is_self: false }],
    my_bands: [{ id: 3, name: 'Fifty Proof' }, { id: 1, name: 'Fridays Past' }],
    my_scope: {},
    gigs: {},
    artist_id: 3,
  }, extra || {});
}

async function build(data) {
  const dom = new JSDOM(
    '<!doctype html><html><body><div id="cal"></div></body></html>',
    { url: 'https://gigsfill.com/app/artist-book-gigs.html?artist_id=3',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  w.fetch = async () => ({ ok: true, json: async () => data });
  w.eval(SRC);
  const cal = w.gfBandCalendar.mount({
    el: w.document.getElementById('cal'), mode: 'band', artistId: 3,
    month: MONTH,   // accepted and ignored; see the note on DAY
  });
  // mount() kicks off load(); give the microtasks a turn.
  await new Promise(r => setTimeout(r, 0));
  await new Promise(r => setTimeout(r, 0));
  return { w, cal };
}

function cell(w, day) {
  return w.document.querySelector('[data-day="' + day + '"]');
}
function marksOf(w, day) {
  const c = cell(w, day);
  const m = c && c.querySelector('.gfbc-marks');
  return m ? m.innerHTML : '';
}

(async () => {
  console.log('\n— a booking with one of my own bands —');
  {
    const { w } = await build(payload({
      user_id: 1, name: 'John Carta', locked: true, marked: false,
      with_artist: 'Fridays Past', is_self: true,
    }));
    const marks = marksOf(w, DAY);
    const cellOf = cell(w, DAY);
    check('the band is named', marks.indexOf('Fridays Past') > -1, marks);
    check('and it says booked', marks.indexOf('Booked') > -1);
    check('the JC square is gone',
          cellOf.querySelectorAll('.gfbc-dot').length === 0,
          'the owner: "the JC is availability, and is only there when JC is '
          + 'unavailable"');
    check('the chip is an outline, not this band’s BOOKED badge',
          marks.indexOf('gfbc-otherband') > -1
          && marks.indexOf('gfbc-gig-tag') === -1,
          'a badge here would read as Fifty Proof being booked');
  }

  console.log('\n— the same day, also marked off —');
  {
    const { w } = await build(payload({
      user_id: 1, name: 'John Carta', locked: true, marked: true,
      scope: 'all', with_artist: 'Fridays Past', is_self: true,
    }));
    const marks = marksOf(w, DAY);
    check('the square stays',
          cell(w, DAY).querySelectorAll('.gfbc-dot').length === 1,
          'they really are away: they clicked the day as well');
    check('and the tooltip says so', marks.indexOf('marked this day off') > -1);
  }

  console.log('\n— somebody else, unavailable —');
  {
    const { w } = await build(payload({
      user_id: 2, name: 'Scott Larson', locked: true, marked: false,
      with_artist: null, is_self: false,
    }));
    const marks = marksOf(w, DAY);
    check('their square is still shown', marks.indexOf('gfbc-dot') > -1);
    check('with no cause attached', marks.indexOf('Booked') === -1
          && marks.indexOf('gfbc-otherband') === -1,
          'band A is never told who its members play with');
    check('and the tooltip says unavailable, not marked off',
          marks.indexOf('unavailable this day') > -1
          && marks.indexOf('marked this day off') === -1,
          'they did not click anything, and the band only needs the fact');
  }

  console.log('\n— a band I do NOT control —');
  {
    // `with_artist` arrives null from the server in this case; the chip must
    // not appear from the client inventing one.
    const { w } = await build(payload({
      user_id: 1, name: 'John Carta', locked: true, marked: false,
      with_artist: null, is_self: true,
    }));
    const marks = marksOf(w, DAY);
    check('the square is kept', marks.indexOf('gfbc-dot') > -1);
    check('and nothing is named', marks.indexOf('gfbc-otherband') === -1);
  }

  console.log('\n— this band’s own booking is unaffected —');
  {
    const { w } = await build(payload(null, {
      gigs: { [DAY]: [{ venue_name: 'The Room' }] },
    }));
    const c = cell(w, DAY);
    check('the BOOKED badge still shows',
          c.innerHTML.indexOf('gfbc-gig-tag') > -1);
    check('and no other-band chip', c.innerHTML.indexOf('gfbc-otherband') === -1);
  }

  console.log('\n— the day panel —');
  {
    const { w, cal } = await build(payload({
      user_id: 1, name: 'John Carta', locked: true, marked: false,
      with_artist: 'Fridays Past', is_self: true,
    }));
    cal.showDetail(DAY);
    const panel = w.document.querySelector('.gfbc-detail');
    const txt = panel ? panel.textContent : '';
    check('it names the band', txt.indexOf('Fridays Past is booked this day') > -1,
          txt.slice(0, 160));
    check('and says why there is nothing to clear',
          txt.indexOf('you have not marked it off') > -1, txt.slice(0, 220));
    check('the old causeless line is gone',
          txt.indexOf('committed elsewhere') === -1);
  }

  // ── the OTHER calendar: the booking grid ────────────────────────────────
  // Same payload, same confusion. The owner: *"i'm on fifty proof calendar
  // and today, i see the JC, shouldn't i see the fridays past marker we just
  // added instead?"* -- he was on the booking grid, not the Availability tab.
  const MARKS = fs.readFileSync(
    path.join(ROOT, 'app/static/js/artist-availability-marks.js'), 'utf8');

  async function bookingGrid(entry) {
    const dom = new JSDOM(
      '<!doctype html><html><body><div id="calendar">'
      + '<div class="calendar-day" data-date="' + DAY + '"></div>'
      + '<div class="calendar-day" data-date="2026-11-19"></div>'
      + '</div></body></html>',
      { url: 'https://gigsfill.com/app/artist-book-gigs.html?artist_id=3',
        runScripts: 'outside-only', pretendToBeVisual: true });
    const w = dom.window;
    w.fetch = async () => ({ ok: true,
      json: async () => ({ days: entry ? { [DAY]: [entry] } : {} }) });
    w.requestAnimationFrame = (fn) => setTimeout(fn, 0);
    w.cancelAnimationFrame = () => {};
    // The module reads the artist from the URL and starts itself on load.
    w.eval(MARKS);
    await w.gfAvailabilityMarks.forceRefresh();
    await new Promise(r => setTimeout(r, 0));
    return w;
  }
  function mark(w) {
    const cell = w.document.querySelector('[data-date="' + DAY + '"]');
    return cell && cell.querySelector('.gf-unavail-mark');
  }
  // Counted from the DOM, not matched as a string: `indexOf('<b>')` never
  // finds `<b title="...">`, so a string check here passes whether the
  // square is drawn or not. It did, in the first draft of this file.
  function squareCount(w) {
    const m = mark(w);
    return m ? m.querySelectorAll('b').length : 0;
  }
  function chipText(w) {
    const m = mark(w);
    const u = m && m.querySelector('u');
    return u ? u.textContent : '';
  }
  function markHtml(w) {
    const m = mark(w);
    return m ? m.outerHTML : '';
  }

  console.log('\n— the booking grid, my own band booked —');
  {
    const w = await bookingGrid({
      user_id: 1, name: 'John Carta', locked: true, marked: false,
      with_artist: 'Fridays Past', is_self: true,
    });
    check('the band is named', chipText(w).indexOf('Fridays Past') > -1,
          markHtml(w));
    check('and it says booked', chipText(w).indexOf('Booked') > -1);
    check('and the red JC square is gone', squareCount(w) === 0,
          'the owner: shouldn\'t i see the fridays past marker instead?');
    check('the row claims nobody is unavailable',
          markHtml(w).indexOf('is unavailable') === -1, markHtml(w));
  }

  console.log('\n— the booking grid, somebody else away —');
  {
    const w = await bookingGrid({
      user_id: 2, name: 'Scott Larson', locked: false, marked: true,
      is_self: false,
    });
    check('the square is drawn', squareCount(w) === 1
          && markHtml(w).indexOf('SL') > -1, markHtml(w));
    check('and nothing names a band', chipText(w) === ''
          && markHtml(w).indexOf('Booked') === -1);
  }

  console.log('\n— the booking grid, a quiet day —');
  {
    const w = await bookingGrid(null);
    check('no marks at all', markHtml(w) === '');
  }

  console.log('\n— the chip is not cut off —');
  {
    // 2026-11-18, the owner: *"the little block 'Fridays Past-Booked' is
    // cutting off, let's make it wider so all the text shows."* A fixed
    // pixel cap truncated every band name; the cap is the cell now.
    const band = fs.readFileSync(
      path.join(ROOT, 'app/static/js/band-calendar.js'), 'utf8');
    const marks = fs.readFileSync(
      path.join(ROOT, 'app/static/js/artist-availability-marks.js'), 'utf8');
    // Cut before the media query: `@media (max-width:620px)` matches the
    // "no pixel cap" check below, which is how this test first passed while
    // claiming to prove something about the chip.
    const bandChip = band.slice(band.indexOf('".gfbc-otherband {'),
                                band.indexOf('"@media (max-width:620px) { .gfbc-otherband'));
    check('the band calendar chip has no pixel cap',
          bandChip.indexOf('max-width:100%') > -1
          && !/max-width:\d+px/.test(bandChip), bandChip.slice(0, 120));
    check('and its row has a right edge to be 100% of',
          band.indexOf('".gfbc-marks { position:absolute; left:4px; right:4px;') > -1);
    const gridChip = marks.slice(marks.indexOf('" u { text-decoration:none'),
                                 marks.indexOf('@media (max-width:620px)'));
    check('the booking grid chip has no pixel cap either',
          gridChip.indexOf('max-width:100%') > -1
          && !/max-width:\d+px/.test(gridChip), gridChip.slice(0, 120));
    check('its row spans the cell too',
          marks.indexOf('left:4px; right:4px; bottom:3px') > -1);
    check('and on a phone the label wraps rather than truncating',
          /max-width:620px[\s\S]*white-space:normal/.test(marks)
          && /max-width:620px[\s\S]*white-space:normal/.test(band),
          'three short lines beat a name ending in an ellipsis');
  }

  console.log(failures ? `\n${failures} FAILED` : '\nall ok');
  process.exit(failures ? 1 : 0);
})();
