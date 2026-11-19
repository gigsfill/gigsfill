/* The venue public profile's spec block printed raw database values.
 *
 * 2026-11-19, the owner, reading their own page:
 *   *"Arrival block isn't showing properly. Arrival no_earlier_than...
 *     should show No Earlier Than 2 PM"*
 *   *"Lighting, on public page capitalze the words 'No Stage Lighting'"*
 *   *"same with Typical Pay, capitalize 'Typical'. same with sound
 *     'Bring Your Own Sound Equipment'"*
 *
 * The Arrival one was a real bug, not a wording preference.
 * `arrival_time_type` stores the snake_case enum `no_earlier_than`, and
 * the formatter tested `indexOf("no earlier")` — with a SPACE. It never
 * matched, fell through to `return t`, and printed the column value onto
 * the page. `flexible` printed raw for the same reason. Every venue in
 * the database stores one of those two values, so that row had never
 * once rendered correctly.
 *
 * This suite EXECUTES the formatters rather than grepping the source,
 * because the broken version contained every expected word — "No earlier
 * than" was right there in the string it never reached.
 *
 *   node tests/js/venue_profile_spec_block.js
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-profile-v2.js'), 'utf8');
const HTML = fs.readFileSync(path.join(ROOT, 'app/venue-profile.html'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  — ' + extra : '')); }
}
function eq(name, got, want) {
  check(name + ' -> ' + JSON.stringify(want), got === want, JSON.stringify(got));
}

// Lift the two pure formatters out and run them for real.
function load(fromMarker, toMarker, names) {
  const i = SRC.indexOf(fromMarker), j = SRC.indexOf(toMarker);
  if (i === -1 || j === -1 || j <= i) {
    throw new Error('could not slice ' + fromMarker);
  }
  return new Function(
    'return (function(){' + SRC.slice(i, j) +
    '; return {' + names.map(n => n + ':' + n).join(',') + '};})()')();
}

const A = load('function formatArrival', 'function payLine',
               ['formatArrival', 'titleCase']);
const P = load('function payLine', '// ── media', ['payLine']);

console.log('— Arrival: the enum must never reach the page —');
{
  const f = A.formatArrival;
  eq('no_earlier_than 2 PM',
     f({ arrival_time_type: 'no_earlier_than',
         arrival_no_earlier_than_hour: 2,
         arrival_no_earlier_than_period: 'PM' }), 'No Earlier Than 2 PM');
  eq('a lowercase period is normalised',
     f({ arrival_time_type: 'no_earlier_than',
         arrival_no_earlier_than_hour: 3,
         arrival_no_earlier_than_period: 'pm' }), 'No Earlier Than 3 PM');
  eq('flexible', f({ arrival_time_type: 'flexible' }), 'Flexible');
  eq('no hour set',
     f({ arrival_time_type: 'no_earlier_than' }), 'No Earlier Than (Unspecified)');
  eq('a legacy spaced value still reads',
     f({ arrival_time_type: 'No earlier than',
         arrival_no_earlier_than_hour: 4,
         arrival_no_earlier_than_period: 'PM' }), 'No Earlier Than 4 PM');
  eq('nothing stored renders nothing', f({}), '');

  // The regression itself: no output may contain an underscore, which is
  // the only signature a raw enum leaves.
  const every = [
    { arrival_time_type: 'no_earlier_than', arrival_no_earlier_than_hour: 2,
      arrival_no_earlier_than_period: 'PM' },
    { arrival_time_type: 'no_earlier_than' },
    { arrival_time_type: 'flexible' },
    { arrival_time_type: 'some_future_value' },
  ].map(f);
  check('no rendered arrival contains an underscore',
        every.every(s => s.indexOf('_') === -1), every.join(' | '));
}

console.log('\n— every spec value is Title Case —');
{
  // Each of these is the whole value for its row, so a lowercase word in
  // the middle is visible next to its Title Case neighbours.
  const values = [
    'Stage Available', 'No Stage',
    'Sound Equipment Provided', 'Bring Your Own Sound Equipment',
    'Sound Engineer On Site',
    'Stage Lighting', 'No Stage Lighting',
  ];
  values.forEach(v => {
    check('"' + v + '" is in the spec block', SRC.indexOf('"' + v + '"') !== -1
          || SRC.indexOf('>' + v + '<') !== -1);
  });
  // The wordings these replaced must be gone, or both are shipping.
  ['No stage<', 'No stage lighting', 'Stage lighting"', 'PA Provided',
   'Bring your own PA', 'Bring Your Own PA', 'Sound engineer on site',
   'Stage available'].forEach(old => {
    check('the old "' + old.replace(/[<"]/g, '') + '" is gone',
          SRC.indexOf(old) === -1);
  });
}

console.log('\n— Typical pay —');
{
  eq('whole dollars', P.payLine({ default_pay_dollars: 300 }), '$300 Typical');
  eq('with cents',
     P.payLine({ default_pay_dollars: 300, default_pay_cents: 50 }), '$300.50 Typical');
  eq('nothing set renders nothing', P.payLine({}), '');
  check('the lowercase "typical" is gone', SRC.indexOf(' typical"') === -1);
}

console.log('\n— the cache-buster —');
{
  const m = HTML.match(/venue-profile-v2\.js\?v=(\d+)/);
  check('bumped past v39', m && Number(m[1]) > 39, m ? 'v=' + m[1] : 'absent');
}

console.log(failures ? `\n${failures} FAILED` : '\nall ok');
process.exit(failures ? 1 : 0);
