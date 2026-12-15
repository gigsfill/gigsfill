/* A Yes/No question is a button, and the <select> is still the value.
 *
 * 2026-12-15, the owner: *"any Yes/No dropdowns, lets change these to
 * just buttons that togglt back and forth, no reason for dropdown menue
 * on these"*.
 *
 * WHAT THIS FILE IS REALLY FOR is the reason the dropdowns were not
 * simply replaced with buttons. The thirteen of them DO NOT AGREE ON
 * THEIR VALUES -- `venue-edit.html` and `gig-spec-overrides.js` use
 * "false"/"true", `signup-new.html` and the venue modal in
 * `user-profile.html` use "0"/"1" -- and they are read by ~40 sites
 * spelled `=== "true"`, `=== '1'` and `parseInt(...)`, written by bare
 * `.value =` assignments that fire no event, and four of them carry an
 * inline `onchange` that reveals a details panel.
 *
 * So the three things that must stay true, whatever the button looks
 * like:
 *
 *   1. the select survives, with its id, and flips in ITS OWN spelling
 *      -- a module that normalised everything to true/false would break
 *      `parseInt(...)` readers silently, returning NaN for "true";
 *   2. pressing it fires a real bubbling `change`, or
 *      `toggleStageDetails()` and `venue.edit.js`'s own change listener
 *      stop running and a details panel never opens again;
 *   3. a programmatic `.value =` repaints the button, because that is
 *      how every one of these is populated and `.value` is a PROPERTY,
 *      so no MutationObserver can see it. A button that does not
 *      repaint shows "No" over a stored Yes, which is worse than a
 *      dropdown.
 *
 *   node tests/js/a_yes_no_question_is_a_button.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-yesno-toggle.js'), 'utf8');

let failures = 0;
let ran = 0;
function check(name, cond, extra) {
  ran++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
const MIN_CHECKS = 28;

/* A page with one select per value spelling, plus the shapes that must
   be LEFT ALONE. */
function page(bodyHtml) {
  const dom = new JSDOM(
    '<!doctype html><html><head></head><body>' + bodyHtml + '</body></html>',
    { runScripts: 'outside-only' });
  dom.window.eval(SRC);
  /* jsdom reports `readyState === "loading"` at eval time, so the
     module's own init correctly defers to DOMContentLoaded -- which has
     not fired yet when these synchronous cases run. Scanning explicitly
     is what the exported `scan` is for; the deferred path has its own
     case at the end of this file, so skipping the wait here does not
     leave it untested. */
  dom.window.gfYesNoToggle.scan();
  return dom.window;
}

const TRUE_FALSE = `
  <label for="has_stage">Stage?</label>
  <select id="has_stage" onchange="window.__fired = (window.__fired||0)+1">
    <option value="false">No</option>
    <option value="true">Yes</option>
  </select>`;

const ZERO_ONE = `
  <select id="venueHasStage">
    <option selected value="0">No</option>
    <option value="1">Yes</option>
  </select>`;

const btnFor = (win, id) =>
  win.document.querySelector('.gf-yesno[data-for="' + id + '"]');

(async function () {
  console.log('\n-- the dropdown becomes a button, and survives as the value --');
  {
    const win = page(TRUE_FALSE);
    const sel = win.document.getElementById('has_stage');
    const btn = btnFor(win, 'has_stage');
    check('a button is drawn', !!btn);
    check('the select is still in the DOM', !!sel);
    check('and keeps its id, so every reader still finds it',
          !!win.document.getElementById('has_stage'));
    check('the select is hidden', sel.style.display === 'none');
    check('and out of the tab order', sel.tabIndex === -1);
    check('the button is a switch for assistive tech',
          btn.getAttribute('role') === 'switch');
    check('it borrows its name from the <label for>',
          btn.getAttribute('aria-label') === 'Stage?',
          'got ' + JSON.stringify(btn.getAttribute('aria-label')));
  }

  console.log('\n-- the state is in WORDS, not only in colour --');
  /* The owner is colour-blind; a tint that agrees with the word is the
     second cue, never the only one. */
  {
    const win = page(TRUE_FALSE);
    const sel = win.document.getElementById('has_stage');
    const btn = btnFor(win, 'has_stage');
    check('starts on No, and says so', /\bNo\b/.test(btn.textContent));
    check('aria-checked agrees', btn.getAttribute('aria-checked') === 'false');
    btn.dispatchEvent(new win.Event('click'));
    check('after pressing it says Yes', /\bYes\b/.test(btn.textContent),
          'textContent=' + JSON.stringify(btn.textContent));
    check('and aria-checked follows', btn.getAttribute('aria-checked') === 'true');
    check('the word is never the empty string',
          btn.textContent.replace(/[⇄\s]/g, '').length > 0);
    check('the title says which way it will go',
          /press to change to No/.test(btn.title), btn.title);
    void sel;
  }

  console.log('\n-- it flips in the select\'s OWN spelling --');
  /* Normalising these to true/false would hand `parseInt(...)` readers a
     NaN, and normalising to 0/1 would break every `=== "true"`. */
  {
    const win = page(TRUE_FALSE);
    const sel = win.document.getElementById('has_stage');
    check('true/false select starts "false"', sel.value === 'false', sel.value);
    btnFor(win, 'has_stage').dispatchEvent(new win.Event('click'));
    check('and flips to "true", not 1', sel.value === 'true', sel.value);
  }
  {
    const win = page(ZERO_ONE);
    const sel = win.document.getElementById('venueHasStage');
    check('0/1 select starts "0"', sel.value === '0', sel.value);
    btnFor(win, 'venueHasStage').dispatchEvent(new win.Event('click'));
    check('and flips to "1", not "true"', sel.value === '1', sel.value);
    check('so parseInt still answers a number',
          win.parseInt(sel.value, 10) === 1);
  }

  console.log('\n-- pressing it fires a real, bubbling change --');
  /* Four of these carry `onchange="toggleStageDetails()"`, and
     `venue.edit.js` attaches its own change listener to clear the
     dependent fields. Both must keep running. */
  {
    const win = page(TRUE_FALSE);
    const sel = win.document.getElementById('has_stage');
    let heard = 0, bubbled = 0;
    sel.addEventListener('change', () => { heard++; });
    win.document.body.addEventListener('change', () => { bubbled++; });
    btnFor(win, 'has_stage').dispatchEvent(new win.Event('click'));
    check('a change listener on the select hears it', heard === 1, 'heard=' + heard);
    check('and it bubbles, which delegated handlers rely on',
          bubbled === 1, 'bubbled=' + bubbled);
  }
  {
    /* The inline `onchange="toggleStageDetails()"` on four of these is
       the half that reveals a details panel, and jsdom only runs an
       inline handler attribute with scripts fully enabled -- under
       `outside-only` it is parsed and never invoked, so testing it
       there would pass against a module that dispatched nothing. */
    const dom = new JSDOM(
      '<!doctype html><html><head></head><body>' + TRUE_FALSE + '</body></html>',
      { runScripts: 'dangerously' });
    dom.window.eval(SRC);
    dom.window.gfYesNoToggle.scan();
    btnFor(dom.window, 'has_stage')
      .dispatchEvent(new dom.window.Event('click'));
    check('the inline onchange attribute ran too',
          dom.window.__fired === 1, '__fired=' + dom.window.__fired);
  }

  console.log('\n-- a programmatic write repaints it --');
  /* `venue.edit.js:565` and `user-profile.js:1826` populate with a bare
     `.value =` and no event. `.value` is a property, so a
     MutationObserver sees nothing. */
  {
    const win = page(TRUE_FALSE);
    const sel = win.document.getElementById('has_stage');
    const btn = btnFor(win, 'has_stage');
    sel.value = 'true';
    check('setting .value = "true" turns the button to Yes',
          /\bYes\b/.test(btn.textContent)
          && btn.getAttribute('aria-checked') === 'true',
          'textContent=' + JSON.stringify(btn.textContent));
    sel.value = 'false';
    check('and back to No', /\bNo\b/.test(btn.textContent)
          && btn.getAttribute('aria-checked') === 'false');
    check('reading .value back still works', sel.value === 'false', sel.value);
    sel.selectedIndex = 1;
    check('writing selectedIndex repaints as well',
          btn.getAttribute('aria-checked') === 'true');
  }

  console.log('\n-- what must be LEFT ALONE --');
  {
    /* Three states cannot be a two-state button, and collapsing one
       would silently discard "not answered". */
    const win = page(`<select id="three">
        <option value="">-- select --</option>
        <option value="false">No</option>
        <option value="true">Yes</option>
      </select>`);
    check('a select with a blank placeholder is not touched',
          !btnFor(win, 'three')
          && win.document.getElementById('three').style.display !== 'none');
  }
  {
    const win = page(`<select id="arrive">
        <option value="flexible">Flexible</option>
        <option value="no_earlier_than">No Earlier Than:</option>
      </select>`);
    check('a two-option select that is not Yes/No is not touched',
          !btnFor(win, 'arrive'),
          'the Arrive-by select starts with the word "No" and must survive');
  }
  {
    const win = page(TRUE_FALSE);
    const before = win.document.querySelectorAll('.gf-yesno').length;
    win.gfYesNoToggle.scan();
    win.gfYesNoToggle.scan();
    check('re-scanning does not add a second button',
          win.document.querySelectorAll('.gf-yesno').length === before,
          'before=' + before + ' after=' +
          win.document.querySelectorAll('.gf-yesno').length);
  }

  console.log('\n-- and it wires itself up without being asked --');
  {
    /* The production path: the script tag is in <head>, so the document
       is still parsing and the module must wait for DOMContentLoaded.
       An exported `scan` that nobody calls is not a feature. */
    const dom = new JSDOM(
      '<!doctype html><html><head></head><body>' + TRUE_FALSE + '</body></html>',
      { runScripts: 'outside-only' });
    dom.window.eval(SRC);
    check('nothing has happened while the document is still parsing',
          dom.window.document.readyState === 'loading'
          && dom.window.document.querySelectorAll('.gf-yesno').length === 0);
    await new Promise(r => setTimeout(r, 60));
    check('the button appears once the document is ready, with no scan() call',
          dom.window.document.querySelectorAll('.gf-yesno').length === 1,
          'found ' + dom.window.document.querySelectorAll('.gf-yesno').length);
  }

  console.log('\n-- every page that has one of these loads the module --');
  /* A guarded fix with no script tag is the inert-fix shape this tree
     has shipped more than once. */
  const PAGES = ['app/signup-new.html', 'app/user-profile.html',
                 'app/venue-edit.html', 'app/venue-create-gigs.html'];
  for (const p of PAGES) {
    const html = fs.readFileSync(path.join(ROOT, p), 'utf8');
    check(p + ' loads gf-yesno-toggle.js',
          /gf-yesno-toggle\.js\?v=\d+/.test(html),
          'a ?v= is required or a stale cache leaves the dropdowns');
  }
  {
    const html = fs.readFileSync(
      path.join(ROOT, 'app/venue-create-gigs.html'), 'utf8');
    check('and loads it BEFORE gig-spec-overrides.js, which calls scan()',
          html.indexOf('gf-yesno-toggle.js')
            < html.indexOf('gig-spec-overrides.js'));
    const ov = fs.readFileSync(
      path.join(ROOT, 'app/static/js/gig-spec-overrides.js'), 'utf8');
    check('the overrides panel scans after prefill()',
          ov.indexOf('prefill();') < ov.indexOf('gfYesNoToggle.scan')
          && /gfYesNoToggle\.scan\(host\)/.test(ov),
          'painting before prefill shows the first <option>, not the value');
  }

  console.log('');
  if (ran < MIN_CHECKS) {
    console.log('FAIL only ' + ran + ' checks ran, expected >= ' + MIN_CHECKS);
    failures++;
  }
  console.log(failures ? '\n' + failures + ' FAILED' : '\nALL PASS');
  process.exit(failures ? 1 : 0);
})();
