/**
 * Hide calendar puts the section back to its default state.
 *
 * 2026-11-21, the owner: *"artist public calendar when user clicks show
 * Calendar and then clicks on a gig bubble it opens up the information at
 * the top there. But clicking the Hyde calendar button does not work
 * properly. It should simply hide everything as if we're in a default
 * state. The show calendar button should go back to the calendar."*
 *
 * The bug: `#v2CalDay` and `#v2CalMain` are siblings with the same
 * `.v2-cal-body` class, and `#sec-calendar.shut .v2-cal-body{display:none}`
 * hides both -- but only while nothing has set an INLINE display on them,
 * because an inline style outranks a stylesheet rule. That was fixed for
 * `#v2CalMain` on 2026-10-24 and the fix stopped one element short:
 * `v2OpenDay` sets `display:block` on `#v2CalDay`, so after clicking a gig
 * bubble, Hide collapsed the grid and left the day detail on screen.
 *
 * There is NO layout engine in jsdom (the standing note in CLAUDE.md), so
 * this cannot ask what is visible. What it CAN settle is the thing that
 * actually decided the bug: which inline `display` values are left behind,
 * and whether the stylesheet is therefore free to govern. The real
 * `v2ToggleCal`, `v2BackToCal` and `v2OpenDay` are sliced out and run.
 *
 * Run: node tests/js/calendar_hide_returns_to_default.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/artist-profile-v2.js'), 'utf8');
const HTML = fs.readFileSync(path.join(ROOT, 'app/artist-profile.html'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
process.on('exit', () => {
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else console.log('\nALL PASS');
});

function slice(name) {
  let at = SRC.indexOf('window.' + name + ' = function');
  if (at < 0) at = SRC.indexOf('window.' + name + ' = async function');
  if (at < 0) at = SRC.indexOf('function ' + name + '(');
  if (at < 0) throw new Error('not found: ' + name);
  let i = SRC.indexOf('{', at), depth = 0;
  for (let j = i; j < SRC.length; j++) {
    if (SRC[j] === '{') depth++;
    else if (SRC[j] === '}') { depth--; if (!depth) return SRC.slice(at, j + 1); }
  }
  throw new Error('unbalanced: ' + name);
}

/* The section's real markup, in the shape the page ships: the day body
   starts with an inline display:none, which is what made the original
   `#v2CalMain`-only fix look complete. */
function build() {
  const dom = new JSDOM(`<!doctype html><html><body>
    <section class="v2-sec shut" id="sec-calendar">
      <div class="v2-cal-head" id="v2ModalHead">
        <h3 id="v2ModalTitle" style="display:none;"></h3>
        <button type="button" id="v2CalToggle" aria-expanded="false"></button>
        <span id="v2CalNavGroup" style="display:inline-flex;"></span>
      </div>
      <div class="v2-cal-body" id="v2CalMain"><div id="v2CalGrid"></div></div>
      <div class="v2-cal-body" id="v2CalDay" style="display:none;">
        <div id="v2CalDayBody"></div>
      </div>
    </section></body></html>`, { pretendToBeVisual: true });
  const w = dom.window;
  const calls = [];
  const sb = {
    document: w.document, window: w, console: console,
    $: (id) => w.document.getElementById(id),
    renderCal: () => calls.push('renderCal'),
  };
  const names = Object.keys(sb);
  const body = slice('v2BackToCal') + ';\n' + slice('v2ToggleCal') + ';\n'
             + 'return {toggle: window.v2ToggleCal, back: window.v2BackToCal, '
             + 'calls: calls};';
  // eslint-disable-next-line no-new-func
  const api = new Function(...names, 'calls', body)(
    ...names.map(n => sb[n]), calls);
  return { w, doc: w.document, api, calls };
}

const inline = (doc, id) =>
  doc.getElementById(id).style.getPropertyValue('display');
const shut = (doc) =>
  doc.getElementById('sec-calendar').classList.contains('shut');

/* What `v2OpenDay` does to the DOM when a gig bubble is clicked. Copied
   from the three lines at the end of it rather than running the whole
   function, which fetches slots and formats dates -- those are not what
   this test is about, and the ASSERTION below is that the toggle undoes
   whatever `v2OpenDay` set, so the test pins the pair. If v2OpenDay grows
   a fourth inline display, `test_hide_clears_every_inline_display_in_the_section`
   in the Python half is what catches it. */
function openDay(doc) {
  doc.getElementById('v2ModalTitle').style.display = 'block';
  doc.getElementById('v2ModalHead').classList.add('day');
  doc.getElementById('v2CalNavGroup').style.display = 'none';
  doc.getElementById('v2CalDayBody').innerHTML = '<div>a gig</div>';
  doc.getElementById('v2CalMain').style.display = 'none';
  doc.getElementById('v2CalDay').style.display = 'block';
}

// ── the default state, before anything is clicked ───────────────────────
{
  const { doc } = build();
  check('the section starts shut', shut(doc));
  check('and the grid has no inline display of its own',
        inline(doc, 'v2CalMain') === '', inline(doc, 'v2CalMain'));
}

// ── show, then hide, with no day ever opened ────────────────────────────
{
  const { doc, api, calls } = build();
  api.toggle();
  check('Show opens the section', !shut(doc));
  check('and renders the grid', calls.indexOf('renderCal') >= 0);
  check('the button becomes Hide',
        /Hide calendar/.test(doc.getElementById('v2CalToggle').innerHTML),
        doc.getElementById('v2CalToggle').innerHTML);

  api.toggle();
  check('Hide shuts the section', shut(doc));
  check('and leaves no inline display for the stylesheet to lose to',
        inline(doc, 'v2CalMain') === '' && inline(doc, 'v2CalDay') === '',
        'main=' + inline(doc, 'v2CalMain') + ' day=' + inline(doc, 'v2CalDay'));
  check('the button goes back to Show',
        /Show calendar/.test(doc.getElementById('v2CalToggle').innerHTML),
        doc.getElementById('v2CalToggle').innerHTML);
  check('and says so to a screen reader',
        doc.getElementById('v2CalToggle').getAttribute('aria-expanded') === 'false');
}

// ── the reported sequence: show, click a night, hide ───────────────────
{
  const { doc, api } = build();
  api.toggle();
  openDay(doc);
  check('clicking a night shows the detail', inline(doc, 'v2CalDay') === 'block');
  check('and the header carries the date', doc.getElementById('v2ModalHead')
          .classList.contains('day'));

  api.toggle();                      // Hide
  check('Hide shuts the section', shut(doc));
  // THE BUG: this was 'block', which outranks `.shut .v2-cal-body` and
  // left the night's detail on screen with the grid collapsed around it.
  check('the day detail no longer pins itself open with an inline display',
        inline(doc, 'v2CalDay') === '', inline(doc, 'v2CalDay'));
  check('and neither does the grid',
        inline(doc, 'v2CalMain') === '', inline(doc, 'v2CalMain'));
  check('the date heading is put away',
        doc.getElementById('v2ModalTitle').style.display === 'none');
  check('the header is no longer in day mode',
        !doc.getElementById('v2ModalHead').classList.contains('day'));
  check('and the month nav is back for the next open',
        doc.getElementById('v2CalNavGroup').style.display === 'inline-flex');
}

// ── and Show goes back to the CALENDAR, not to that night ──────────────
{
  const { doc, api, calls } = build();
  api.toggle();
  openDay(doc);
  api.toggle();                      // Hide
  calls.length = 0;
  api.toggle();                      // Show again
  check('Show reopens the section', !shut(doc));
  check('on the month grid', inline(doc, 'v2CalMain') === 'block',
        inline(doc, 'v2CalMain'));
  check('with the day detail closed',
        inline(doc, 'v2CalDay') === 'none', inline(doc, 'v2CalDay'));
  check('and the grid redrawn', calls.indexOf('renderCal') >= 0);
}

// ── forcing it open twice is not a toggle ─────────────────────────────
{
  // `v2OpenCal` and the nav link both call `toggle(true)`, and a deep link
  // that lands on an already-open calendar must not close it.
  const { doc, api } = build();
  api.toggle(true);
  api.toggle(true);
  check('toggle(true) is idempotent', !shut(doc));
  api.toggle(false);
  check('and toggle(false) shuts it', shut(doc));
}

// ── the stylesheet half of the contract ───────────────────────────────
{
  check('.shut hides every .v2-cal-body, which is why the inline styles matter',
        /#sec-calendar\.shut \.v2-cal-body/.test(HTML));
  check('and both bodies carry that class',
        /class="v2-cal-body" id="v2CalMain"/.test(HTML)
        && /class="v2-cal-body" id="v2CalDay"/.test(HTML));
}
