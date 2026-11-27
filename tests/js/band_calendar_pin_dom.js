/* The availability calendar: the day you click stays the day the panel acts on.
 *
 * 2026-11-17, reported: "Availability tab on artist page...clicking a day,
 * doesn't lock that day in, so the mouse changes the day when i move it down
 * to the lower left of page to uncheck my other bands or make selections."
 *
 * Exactly right, and for two reasons at once. `selected` was tracked but
 * never drawn, so nothing on the grid said which day was in. And the panel
 * sits BELOW the grid, so the pointer crosses other cells on its way to the
 * band checkboxes -- each one firing `peek`, which repoints the panel. On an
 * unmarked day that panel has no checkboxes at all, so the controls being
 * reached for vanished mid-reach.
 *
 * Run: node tests/js/band_calendar_pin_dom.js   (needs jsdom)
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');
const SRC = path.resolve(__dirname, '../../app/static/js/band-calendar.js');

let failed = 0;
const ok = (name, cond, extra) => {
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});

const iso = (d) => d.toISOString().slice(0, 10);

/* THE CLOCK IS PINNED, and it has to be (2026-11-27).
 *
 * This suite used to read the real `new Date()` and then click days
 * `+3`, `+4` and `+5` from it, under a comment claiming they were "two
 * future days in the current month". They are not, for the last few days
 * of every month: the grid renders the CURRENT month, so on 2026-11-27
 * the test asked for a `2026-12-01` cell, got null, and died on
 * `dispatchEvent` of null -- four days of red per month, every month,
 * with nothing wrong with the calendar.
 *
 * A date in the middle of a 31-day month leaves `+5` comfortably inside
 * it, and the calendar refuses a day in the past (`band-calendar.js` ~580),
 * so the three clicked days have to be today or later as well. Pinning
 * rather than clamping, because the same test then exercises the same
 * cells every run -- CLAUDE.md's rule for anything that reads a clock. */
const FIXED = new Date(2026, 5, 10, 12, 0, 0);   // Wed 10 June 2026, local
const TODAY = FIXED;
const dayIn = (n) => {
  const d = new Date(TODAY.getFullYear(), TODAY.getMonth(), TODAY.getDate() + n);
  return [d.getFullYear(),
          String(d.getMonth() + 1).padStart(2, '0'),
          String(d.getDate()).padStart(2, '0')].join('-');
};

/* The module reads `new Date()` in a dozen places -- for the month it
   opens on, for "is this day in the past", for the ring on today -- and
   resolves it against the WINDOW's global, so the stub goes in before the
   script is eval'd. A subclass rather than a plain object: the module also
   calls `new Date(y, m, d)` and compares instances. */
function pinClock(win) {
  const Real = win.Date;
  function Fake(...args) {
    return args.length ? new Real(...args) : new Real(FIXED.getTime());
  }
  Fake.prototype = Real.prototype;
  Fake.now = () => FIXED.getTime();
  Fake.parse = Real.parse;
  Fake.UTC = Real.UTC;
  win.Date = Fake;
}

/* Two future days in the current month, far enough apart to be different
   cells, with the first already marked off for every band. */
const MARKED = dayIn(3);
const OTHER = dayIn(4);
const THIRD = dayIn(5);

function boot(bands) {
  const dom = new JSDOM(
    '<div id="myCalendar" data-gfbc-mode="me"></div>',
    { url: 'http://x/app/user-profile.html', runScripts: 'outside-only' });
  const win = dom.window;
  win.posted = [];
  win.esc = (s) => String(s === undefined || s === null ? '' : s);
  const payload = {
    days: {},
    bands: bands || [{ id: 2, name: 'Stage 5 Clinger' },
                     { id: 37, name: 'Begin the Begin' }],
    members: [], gigs: {}
  };
  payload.days[MARKED] = [{ scope: 'all', user_id: 3, is_self: true,
                            name: 'Jeff' }];
  win.fetch = async (url, opts) => {
    const u = String(url);
    if (opts && opts.method === 'POST') {
      win.posted.push({ url: u, body: JSON.parse(opts.body) });
      if (u.indexOf('/toggle') !== -1) {
        const day = JSON.parse(opts.body).day;
        payload.days[day] = [{ scope: 'all', user_id: 3, is_self: true,
                               name: 'Jeff' }];
        return { ok: true, json: async () => ({ off: true, scope: 'all' }) };
      }
      return { ok: true, json: async () => ({ ok: true }) };
    }
    return { ok: true, json: async () => payload };
  };
  pinClock(win);
  win.eval(fs.readFileSync(SRC, 'utf8'));
  return win;
}

const wait = (ms) => new Promise(r => setTimeout(r, ms));
const cell = (win, day) =>
  win.document.querySelector('.gfbc-cell[data-day="' + day + '"]');
const panel = (win) => win.document.querySelector('.gfbc-detail');
const ringed = (win) =>
  Array.from(win.document.querySelectorAll('.gfbc-cell.gfbc-sel'))
    .map(c => c.dataset.day);
const boxes = (win) =>
  Array.from(win.document.querySelectorAll('.gfbc-band'));

(async () => {
  let w = boot();
  await wait(30);
  ok('the calendar mounted', !!w.document.querySelector('.gfbc-grid'));
  ok('the month has cells', !!cell(w, OTHER), OTHER);

  // 1. The ring. A click has to leave something on screen saying which day
  //    the panel belongs to -- "doesn't lock that day in".
  ok('today starts as the pinned day', ringed(w).join() === dayIn(0),
     JSON.stringify(ringed(w)));
  cell(w, OTHER).dispatchEvent(new w.Event('click', { bubbles: true }));
  await wait(30);
  ok('clicking a day marks it off',
     w.posted.some(p => p.url.indexOf('/toggle') !== -1 && p.body.day === OTHER),
     JSON.stringify(w.posted));
  ok('and that day is now the only ringed one',
     ringed(w).join() === OTHER, JSON.stringify(ringed(w)));
  ok('the panel is on it',
     panel(w).textContent.indexOf(String(Number(OTHER.slice(8)))) !== -1,
     panel(w).querySelector('h4') && panel(w).querySelector('h4').textContent);
  ok('and it offers the band checkboxes', boxes(w).length === 2,
     boxes(w).length);
  ok('which are live', boxes(w).every(b => b.disabled === false));

  // 2. THE REPORT. Travelling to those checkboxes crosses other cells.
  cell(w, THIRD).dispatchEvent(new w.Event('mouseenter', { bubbles: true }));
  ok('crossing a cell previews it',
     /preview/i.test(panel(w).textContent), panel(w).textContent.slice(0, 80));
  ok('the ring does NOT follow the pointer', ringed(w).join() === OTHER,
     JSON.stringify(ringed(w)));
  // ...and the moment the pointer is off the grid, the clicked day is back --
  // which is before it can reach anything in the panel below.
  w.document.querySelector('.gfbc-grid')
    .dispatchEvent(new w.Event('mouseleave', { bubbles: true }));
  ok('leaving the grid restores the clicked day',
     !/preview/i.test(panel(w).textContent) &&
     panel(w).querySelector('h4').textContent.indexOf(
       String(Number(OTHER.slice(8)))) !== -1,
     panel(w).querySelector('h4').textContent);
  ok('the checkboxes are the clicked day\'s, and live',
     boxes(w).length === 2 && boxes(w).every(b => b.disabled === false));
  ok('and the panel is not labelled a preview',
     !panel(w).querySelector('.gfbc-peek') &&
     !/stays selected/i.test(panel(w).textContent) &&
     /All ticked means every band/i.test(panel(w).textContent),
     panel(w).textContent.slice(-90));

  // 3. Unchecking a band now saves THAT day -- the whole point of the report.
  boxes(w)[0].checked = false;
  boxes(w)[0].dispatchEvent(new w.Event('change', { bubbles: true }));
  await wait(30);
  const scope = w.posted.filter(p => p.url.indexOf('/scope') !== -1);
  ok('the scope save went to the clicked day',
     scope.length === 1 && scope[0].body.day === OTHER,
     JSON.stringify(scope));
  ok('and carries the band still ticked',
     scope.length === 1 && JSON.stringify(scope[0].body.bands) === '[37]',
     scope.length && JSON.stringify(scope[0].body.bands));

  // 4. A preview is read-only, and says so. Hover inspects and changes
  //    nothing -- which is what the calendar already claimed to do, while
  //    rendering live controls on a day nobody had chosen.
  w = boot();
  await wait(30);
  cell(w, MARKED).dispatchEvent(new w.Event('mouseenter', { bubbles: true }));
  ok('a marked day previews its scope', boxes(w).length === 2, boxes(w).length);
  ok('and it is labelled a preview',
     !!panel(w).querySelector('.gfbc-peek'));
  // The boxes stay enabled on purpose: `disabled` inside an editable day is
  // the dead end the old "All bands" radio created, and the pointer cannot
  // reach a preview's controls anyway -- leaving the grid restores the
  // clicked day first. What the panel owes the reader is which day is which.
  ok('and names the day still selected',
     /stays selected/i.test(panel(w).textContent),
     panel(w).textContent.slice(-110));
  ok('hovering changed nothing on the server', w.posted.length === 0,
     JSON.stringify(w.posted));
  ok('and did not move the ring', ringed(w).join() === dayIn(0),
     JSON.stringify(ringed(w)));

  // 5. Reading a day still works: the pointer rests on the cell and the
  //    panel describes it. (The regression would be a panel that refuses to
  //    show anything but the pinned day.)
  ok('the preview still names the hovered day',
     panel(w).querySelector('h4').textContent.indexOf(
       String(Number(MARKED.slice(8)))) !== -1,
     panel(w).querySelector('h4').textContent);

  // 6. With two bands a click must never CLEAR a day. 2026-11-17, the
  //    owner: "clicking on a day should not auto clear the day if there are
  //    more than one artist... the user should uncheck the bands for each
  //    day if they want to toggle between options." A marked day carries a
  //    scope, and a stray click threw it away wholesale with no undo.
  w = boot();
  await wait(30);
  cell(w, MARKED).dispatchEvent(new w.Event('click', { bubbles: true }));
  await wait(30);
  ok('clicking a marked day posts nothing', w.posted.length === 0,
     JSON.stringify(w.posted));
  ok('it is still marked',
     cell(w, MARKED).className.indexOf('gfbc-mine') !== -1,
     cell(w, MARKED).className);
  ok('it becomes the pinned day instead', ringed(w).join() === MARKED,
     JSON.stringify(ringed(w)));
  ok('with its bands on screen to untick', boxes(w).length === 2);
  ok('and the status says why nothing cleared',
     /untick bands/i.test(w.document.querySelector('.gfbc-status').textContent),
     w.document.querySelector('.gfbc-status').textContent);

  // An UNMARKED day still marks in one click -- the frequent, bulk action.
  cell(w, OTHER).dispatchEvent(new w.Event('click', { bubbles: true }));
  await wait(30);
  ok('an unmarked day still marks in one click',
     w.posted.some(p => p.url.indexOf('/toggle') !== -1 && p.body.day === OTHER),
     JSON.stringify(w.posted));

  // Unticking every band is the way to clear it, and the panel says so.
  boxes(w).forEach(b => { b.checked = false; });
  boxes(w)[0].dispatchEvent(new w.Event('change', { bubbles: true }));
  await wait(30);
  const cleared = w.posted.filter(p => p.url.indexOf('/scope') !== -1);
  ok('unticking every band clears the day',
     cleared.length === 1 && JSON.stringify(cleared[0].body.bands) === '[]',
     JSON.stringify(cleared));
  ok('and the panel told them that was the way',
     /Untick them all to clear the day/i.test(panel(w).textContent));

  // 7. ONE band keeps the toggle: nothing to narrow, so click-to-undo is
  //    the whole interaction and the panel says as much.
  w = boot([{ id: 2, name: 'Stage 5 Clinger' }]);
  await wait(30);
  cell(w, MARKED).dispatchEvent(new w.Event('click', { bubbles: true }));
  await wait(30);
  ok('one band still clears by clicking',
     w.posted.some(p => p.url.indexOf('/toggle') !== -1 && p.body.day === MARKED),
     JSON.stringify(w.posted));
  ok('and shows no scope checkboxes at all', boxes(w).length === 0);
  ok('the multi-band note is only shown when it applies',
     !/untick bands to narrow/i.test(w.document.body.textContent));
})();
