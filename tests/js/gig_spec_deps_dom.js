/**
 * Per-gig room spec overrides: the rows that only make sense given another
 * answer. Driven in jsdom against the REAL
 * app/static/js/gig-spec-overrides.js.
 *
 * 2026-11-17, the owner: *"Choosing the option 'This gig differs from my
 * usual venue setup', all the options that display, the pulldowns show/hide
 * text boxes and info depending on if activated, like Stage?, it shouldn't
 * show Width, Depth, Setup Location if No is selected. it currently does.
 * same with Sound Equipment, Sound Engineer?, Lighting?, Load/In/Out."*
 *
 * The rules are the venue edit page's, copied so the two forms hide the same
 * things -- a venue filling in one and then the other should not meet two
 * different forms.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gig-spec-overrides.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) { console.log('  ok   ' + name); }
  else { failures++; console.log('  FAIL ' + name + (extra ? '  — ' + extra : '')); }
}

// A venue with the full kit, so every dependent row starts visible.
const LOADED_VENUE = {
  has_stage: 1, stage_width_ft: 16, stage_depth_ft: 12,
  setup_location_description: 'Back corner, by the window',
  has_sound_equipment: 1, sound_equipment_description: 'Full PA, 4 monitors',
  has_sound_engineer: 1, sound_engineer_details: 'Dave, from 7pm',
  has_lighting: 1, lighting_description: 'Four-can wash',
  load_in_out_details: 'Alley door, ring the bell',
  arrival_time_type: 'no_earlier_than',
  arrival_no_earlier_than_hour: '6',
  arrival_no_earlier_than_period: 'PM',
  bar_tab_details: '$40', food_tab_details: 'Staff meal',
};

function build(venue) {
  const dom = new JSDOM(
    '<!doctype html><html><body>'
    + '<input type="checkbox" id="gigSpecOn" checked>'
    + '<span id="gigSpecCount"></span>'
    + '<div id="gigSpecPanel"><div id="gigSpecFields"></div></div>'
    + '</body></html>',
    { url: 'https://gigsfill.com/app/venue-create-gigs.html',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  w.eval(SRC);
  w.gfGigSpec.mount({ venue: venue || LOADED_VENUE });
  return w;
}

// The REAL page starts with the checkbox UNCHECKED and the panel hidden, and
// `syncPanel()` only calls `syncDeps()` when the box is on. So the sequence a
// venue actually performs -- open the modal, tick the box, then answer No --
// went through a different path than `build()` above exercises. 2026-11-19,
// the owner: *"on the venue Create Gig modal, if they use that option, the
// options should behave like they do on venue edit page."* They already did;
// this is the proof, on the path the page takes.
function buildUnticked(venue) {
  const dom = new JSDOM(
    '<!doctype html><html><body>'
    + '<input type="checkbox" id="gigSpecOn">'
    + '<div id="gigSpecPanel" style="display:none"><div id="gigSpecFields"></div></div>'
    + '</body></html>',
    { url: 'https://gigsfill.com/app/venue-create-gigs.html',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  w.eval(SRC);
  w.gfGigSpec.mount({ venue: venue || LOADED_VENUE });
  return w;
}

function tick(w) {
  const c = w.document.getElementById('gigSpecOn');
  c.checked = true;
  c.dispatchEvent(new w.Event('change', { bubbles: true }));
}

function setField(w, key, value) {
  const el = w.document.getElementById('ovr_' + key);
  el.value = value;
  el.dispatchEvent(new w.Event('change', { bubbles: true }));
}

function shown(w, key) {
  const row = w.document.querySelector('.gf-spec-row[data-row="' + key + '"]');
  if (!row) return null;
  return row.style.display !== 'none';
}
function ctrl(w, key) { return w.document.getElementById('ovr_' + key); }
function set(w, key, value) {
  const el = ctrl(w, key);
  el.value = value;
  el.dispatchEvent(new w.Event('change', { bubbles: true }));
}

const STAGE_KIDS = ['stage_width_ft', 'stage_depth_ft',
                    'setup_location_description'];

(async () => {
  console.log('\n— a venue with the full kit —');
  {
    const w = build();
    check('every row is present',
          w.document.querySelectorAll('.gf-spec-row').length === 16,
          String(w.document.querySelectorAll('.gf-spec-row').length));
    check('and every one is visible',
          STAGE_KIDS.concat(['sound_equipment_description',
                             'has_sound_engineer', 'sound_engineer_details',
                             'lighting_description', 'load_in_out_details',
                             'arrival_no_earlier_than_hour'])
            .every(k => shown(w, k) === true));
  }

  console.log('\n— Stage? No —');
  {
    const w = build();
    set(w, 'has_stage', 'false');
    check('Width goes', shown(w, 'stage_width_ft') === false);
    check('Depth goes', shown(w, 'stage_depth_ft') === false);
    check('Setup location goes', shown(w, 'setup_location_description') === false);
    check('the question itself stays', shown(w, 'has_stage') === true);
    check('and unrelated rows are untouched',
          shown(w, 'bar_tab_details') === true
          && shown(w, 'lighting_description') === true);
    check('the hidden values are emptied too',
          STAGE_KIDS.every(k => ctrl(w, k).value === ''),
          'a gig must not carry a stage width with no stage');
    set(w, 'has_stage', 'true');
    check('and they come back when it is Yes again',
          STAGE_KIDS.every(k => shown(w, k) === true));
    check('empty, not with the old numbers',
          ctrl(w, 'stage_width_ft').value === '',
          'cleared is cleared -- the venue re-enters what is true tonight');
  }

  console.log('\n— Sound equipment? No —');
  {
    const w = build();
    set(w, 'has_sound_equipment', 'false');
    check('what’s provided goes',
          shown(w, 'sound_equipment_description') === false);
    check('and so does the engineer question',
          shown(w, 'has_sound_engineer') === false,
          'no PA, no engineer to ask about -- the venue edit page groups them '
          + 'the same way');
    check('with the engineer details under it',
          shown(w, 'sound_engineer_details') === false,
          'hidden through its parent, not just its own answer');
  }

  console.log('\n— Sound engineer? No, with a PA —');
  {
    const w = build();
    set(w, 'has_sound_engineer', 'false');
    check('the engineer details go',
          shown(w, 'sound_engineer_details') === false);
    check('but the PA description stays',
          shown(w, 'sound_equipment_description') === true);
  }

  console.log('\n— Lighting? No —');
  {
    const w = build();
    set(w, 'has_lighting', 'false');
    check('the lighting details go', shown(w, 'lighting_description') === false);
    check('and nothing else moves',
          shown(w, 'sound_equipment_description') === true
          && shown(w, 'stage_width_ft') === true);
  }

  console.log('\n— Arrival: Flexible —');
  {
    const w = build();
    set(w, 'arrival_time_type', 'flexible');
    check('the hour goes', shown(w, 'arrival_no_earlier_than_hour') === false);
    check('the AM/PM goes',
          shown(w, 'arrival_no_earlier_than_period') === false);
    check('and the load in/out line goes with them',
          shown(w, 'load_in_out_details') === false,
          'the venue edit page hides it on the same condition');
    set(w, 'arrival_time_type', 'no_earlier_than');
    check('all three return', shown(w, 'arrival_no_earlier_than_hour') === true
          && shown(w, 'load_in_out_details') === true);
  }

  console.log('\n— a venue with no kit at all —');
  {
    const w = build({ has_stage: 0, has_sound_equipment: 0,
                      has_sound_engineer: 0, has_lighting: 0,
                      arrival_time_type: 'flexible' });
    check('the dependent rows start hidden, not shown-then-hidden',
          STAGE_KIDS.concat(['sound_equipment_description',
                             'has_sound_engineer', 'sound_engineer_details',
                             'lighting_description', 'load_in_out_details'])
            .every(k => shown(w, k) === false),
          'the reported bug: they were visible on open');
    check('the questions themselves are all there',
          ['has_stage', 'has_sound_equipment', 'has_lighting']
            .every(k => shown(w, k) === true));
  }

  console.log('\n— loading a gig that already has its own copy —');
  {
    const w = build();
    w.gfGigSpec.load({ ovr_enabled: 1, ovr_has_stage: 0,
                       ovr_stage_width_ft: 20,
                       ovr_has_sound_equipment: 1,
                       ovr_sound_equipment_description: 'House PA',
                       ovr_has_sound_engineer: 0,
                       ovr_has_lighting: 0,
                       ovr_arrival_time_type: 'flexible' });
    check('what it says No to is hidden',
          shown(w, 'stage_width_ft') === false
          && shown(w, 'sound_engineer_details') === false
          && shown(w, 'lighting_description') === false);
    check('what it says Yes to is not',
          shown(w, 'sound_equipment_description') === true);
    check('and loading does NOT wipe the stored values',
          ctrl(w, 'stage_width_ft').value === '20',
          'only a change the venue makes clears a field');
  }

  console.log('\n— the payload still carries every field —');
  {
    const w = build();
    set(w, 'has_stage', 'false');
    const out = w.gfGigSpec.payload();
    check('including the hidden ones', 'ovr_stage_width_ft' in out,
          'the gig keeps a complete copy; hidden means empty, not absent');
    check('as the cleared value', out.ovr_stage_width_ft === null,
          JSON.stringify(out.ovr_stage_width_ft));
    check('and the answer that hid them', out.ovr_has_stage === 0);
  }

  // ── the path the page actually takes ──────────────────────────────────────
  console.log('\nfrom an unticked box, as the modal opens it:');
  {
    const w = buildUnticked();
    tick(w);
    check('ticking shows the dependent rows a full-kit venue has',
          shown(w, 'stage_width_ft') && shown(w, 'sound_equipment_description'));

    setField(w, 'has_stage', 'false');
    check('Stage? = No hides Width, Depth and Setup location',
          !shown(w, 'stage_width_ft') && !shown(w, 'stage_depth_ft')
          && !shown(w, 'setup_location_description'));

    setField(w, 'has_sound_equipment', 'false');
    check('Sound equipment? = No hides its details AND the engineer question',
          !shown(w, 'sound_equipment_description')
          && !shown(w, 'has_sound_engineer')
          && !shown(w, 'sound_engineer_details'),
          'the engineer question belongs to sound equipment, as on venue edit');

    setField(w, 'arrival_time_type', 'flexible');
    check('Arrival = Flexible hides the hour, the AM/PM and Load in / out',
          !shown(w, 'arrival_no_earlier_than_hour')
          && !shown(w, 'arrival_no_earlier_than_period')
          && !shown(w, 'load_in_out_details'));

    setField(w, 'has_stage', 'true');
    check('switching back to Yes brings the rows back',
          shown(w, 'stage_width_ft') && shown(w, 'setup_location_description'));
  }

  console.log('\na venue whose own defaults are already No:');
  {
    const w = buildUnticked({ has_stage: 0, has_sound_equipment: 0,
                              has_lighting: 0, arrival_time_type: 'flexible' });
    tick(w);
    check('nothing dependent is shown on the first tick',
          !shown(w, 'stage_width_ft') && !shown(w, 'sound_equipment_description')
          && !shown(w, 'has_sound_engineer') && !shown(w, 'load_in_out_details'),
          'the venue should not be asked for a stage width it has no stage for');
  }

  console.log('\nre-opening a gig that already carries its own copy:');
  {
    const w = buildUnticked({ has_stage: 1, stage_width_ft: 16,
                              has_sound_equipment: 1,
                              arrival_time_type: 'no_earlier_than' });
    w.gfGigSpec.load({ ovr_enabled: 1, ovr_has_stage: 0,
                       ovr_has_sound_equipment: 0,
                       ovr_arrival_time_type: 'flexible' });
    check('a saved override of No hides its rows on load, without a click',
          !shown(w, 'stage_width_ft') && !shown(w, 'sound_equipment_description')
          && !shown(w, 'load_in_out_details'));

    const w2 = buildUnticked({ has_stage: 0, has_sound_equipment: 0,
                               arrival_time_type: 'flexible' });
    w2.gfGigSpec.load({ ovr_enabled: 1, ovr_has_stage: 1, ovr_stage_width_ft: 20,
                        ovr_has_sound_equipment: 1,
                        ovr_arrival_time_type: 'no_earlier_than' });
    check('a saved override of Yes shows its rows on load',
          shown(w2, 'stage_width_ft') && shown(w2, 'sound_equipment_description')
          && shown(w2, 'load_in_out_details'));
  }

  console.log(failures ? `\n${failures} FAILED` : '\nall ok');
  process.exit(failures ? 1 : 0);
})();
