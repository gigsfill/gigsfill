/* Nothing GigsFill emails a user may be missing from the Email Templates
 * dropdown.
 *
 * 2026-11-19, the owner: *"suspension emails, yeah, i should have them
 * listed in email templates, all communications to users should be in
 * email templates so I can always see what is going out to all the users
 * of gigsfill."*
 *
 * Two different ways an email can be invisible, and this repo had both:
 *
 *   1. It is not a template at all -- an f-string in a sender. That was
 *      the five payment-trouble emails, and
 *      tests/test_a_suspension_that_actually_suspends.py section 12
 *      guards against it coming back.
 *   2. It IS a template, but the hand-written <option> list in admin.html
 *      does not mention it, so it cannot be selected and cannot be read.
 *      74 templates shipped and 45 were listed: self-pay invoices, the
 *      ACH settlement pair, hold offers, door settlements and password
 *      resets were all being sent with no way to see them here.
 *
 * This is (2). `_syncSelectorWithApi` folds everything `GET
 * /api/email-templates` returns into the dropdown, so the list cannot
 * fall behind the file again. The hand-written options stay because they
 * carry the readable labels and the grouping.
 *
 *   node tests/js/email_template_dropdown_completeness.js
 */
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');

let JSDOM;
try { ({ JSDOM } = require('jsdom')); }
catch (e) {
  console.log('SKIP: jsdom not installed (npm install jsdom)');
  process.exit(0);
}

const ROOT = path.resolve(__dirname, '..', '..');
const HTML = fs.readFileSync(path.join(ROOT, 'app/admin.html'), 'utf8');
const JS = fs.readFileSync(path.join(ROOT, 'app/static/js/admin-templates.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  — ' + extra : '')); }
}

// Every template key the backend would serve.
const KEYS = JSON.parse(execFileSync(
  path.join(ROOT, 'venv/bin/python'),
  ['-c', 'import json,sys; sys.path.insert(0,"."); '
       + 'from backend.email_templates import TEMPLATES; '
       + 'print(json.dumps(sorted(TEMPLATES)))'],
  { cwd: ROOT, encoding: 'utf8' }));

console.log('— the five the owner asked for are selectable by name —');
{
  // These five carry hand-written labels on purpose: they are the ones
  // being read, and "Venue Charge Failed Retry" is not a name anybody
  // would look for.
  const wanted = {
    venue_charge_failed_retry: 'Payment Failed',
    venue_suspended_payment: 'Venue Suspended',
    artist_venue_charge_failed: 'Artist Unpaid',
    artist_venue_suspended_upcoming: 'Upcoming Gig',
    artist_payout_onboarding_required: 'Stripe Setup',
  };
  Object.keys(wanted).forEach(key => {
    const m = HTML.match(new RegExp('<option value="' + key + '">([^<]+)<'));
    check(key + ' has a hand-written label', !!m, 'not in admin.html');
    if (m) {
      check('  ...and it reads as "' + wanted[key] + '"',
            m[1].indexOf(wanted[key]) !== -1, m[1]);
    }
  });
  check('each is in TEMPLATES too',
        Object.keys(wanted).every(k => KEYS.indexOf(k) !== -1));
}

console.log('\n— and nothing else is left out, whoever adds it —');
{
  // Drive the real sync against the real markup and the real key list.
  const selectHtml = HTML.slice(HTML.indexOf('<select id="templateSelector"'));
  const dom = new JSDOM('<body>'
    + selectHtml.slice(0, selectHtml.indexOf('</select>') + 9) + '</body>');
  const { document } = dom.window;

  const listed = new Set([...document.querySelectorAll('option')]
    .map(o => o.value).filter(Boolean));
  const missing = KEYS.filter(k => !listed.has(k));
  // Not a failure -- it is the condition the sync exists for. If this ever
  // reaches zero the sync is still correct, just idle.
  console.log('  info the hand-written list covers ' + listed.size + ' of '
              + KEYS.length + ' templates; ' + missing.length + ' need the sync');

  // Extract the two functions under test and run them for real.
  const src = JS.slice(JS.indexOf('function _humanize('),
                       JS.indexOf('// ── Called when dropdown changes'));
  const _templates = {};
  KEYS.forEach(k => { _templates[k] = { template_type: k }; });
  const fn = new Function('document', '_templates', 'console',
    src + '\n_syncSelectorWithApi(); return true;');
  fn(document, _templates, { info: () => {} });

  const after = new Set([...document.querySelectorAll('option')]
    .map(o => o.value).filter(Boolean));
  const still = KEYS.filter(k => !after.has(k));
  check('every template is selectable after the sync', still.length === 0,
        still.join(', '));

  check('the hand-written options are untouched',
        [...listed].every(k => after.has(k)));
  check('the added ones are marked as auto',
        missing.length === 0 || missing.every(k => {
          const o = document.querySelector('option[value="' + k + '"]');
          return o && o.dataset.gfAuto === '1';
        }));
  check('no option is duplicated',
        [...document.querySelectorAll('option')].map(o => o.value)
          .filter(Boolean).length === after.size);

  // A second run must be a no-op, because fetchAllTemplates runs on every
  // entry to the tab.
  fn(document, _templates, { info: () => {} });
  check('running it twice does not double the list',
        [...document.querySelectorAll('option')].map(o => o.value)
          .filter(Boolean).length === after.size);

  // Grouping: an added key lands with its siblings, not in a second
  // optgroup of the same name.
  const labels = [...document.querySelectorAll('optgroup')].map(g => g.label);
  check('no optgroup label appears twice',
        new Set(labels).size === labels.length, labels.join(' | '));
  if (missing.indexOf('self_pay_invoice_paid') !== -1) {
    const o = document.querySelector('option[value="self_pay_invoice_paid"]');
    check('a self-pay invoice is grouped with the venue emails',
          o && o.parentNode.label === 'Venue Emails',
          o ? o.parentNode.label : 'absent');
  }
  check('a readable label is generated for an unlabelled key',
        missing.length === 0 || missing.every(k => {
          const o = document.querySelector('option[value="' + k + '"]');
          return o && o.textContent && o.textContent.indexOf('_') === -1;
        }));
}

console.log('\n— and it is actually wired to the fetch —');
{
  // Mutation found this gap: the block above extracts `_syncSelectorWithApi`
  // and calls it directly, so commenting out the ONE call site left every
  // assertion passing while the dropdown silently stopped completing
  // itself. Test the wiring, not just the function.
  const i = JS.indexOf('async function fetchAllTemplates()');
  check('fetchAllTemplates exists', i !== -1);
  // Its body, up to the next top-level function.
  const body = JS.slice(i, JS.indexOf('\n  }', i) + 4)
    // strip line comments, so a commented-out call does not count
    .split('\n').map(l => l.replace(/\/\/.*$/, '')).join('\n');
  check('it calls _syncSelectorWithApi after loading the templates',
        /_syncSelectorWithApi\s*\(\s*\)\s*;/.test(body),
        'the dropdown would stop completing itself');
  check('...and only after _templates is populated',
        body.indexOf('_templates[t.template_type]')
          < body.indexOf('_syncSelectorWithApi'));
  // It runs on every entry to the Templates tab, which is why the sync
  // has to be idempotent (asserted above).
  check('fetchAllTemplates runs when the Templates tab is opened',
        /if \(tab === 'templates'\) fetchAllTemplates\(\)/.test(JS));
}

console.log('\n— the variables guide is derived from the body —');
{
  // REPOINTED 2026-12-16. This block read `const TEMPLATE_VARS` out of
  // admin-templates.js and asserted, for eight pinned keys, that the
  // hand-written hint named every variable the body declares and none it
  // does not. The map is GONE. Measured against the bodies it describes,
  // **25 of its 61 entries advertised at least one variable the template
  // does not have** -- `welcome` offered {{login_url}}, supplied nowhere in
  // the tree -- and 29 of the 90 templates had no entry at all, so their
  // editor showed no variables whatsoever. An admin following such a hint
  // inserts a tag that mails as literal braces to a real person.
  //
  // `_varsFromTemplate(tpl)` reads the list off the body being edited now,
  // so hint == body holds for every template by construction and cannot be
  // asserted per key any more. The eight keys below were pinned here
  // because each carried something an editor must not miss -- the two
  // interpolated deadlines, the artist's own words -- and that fact now
  // lives where it is still falsifiable: in the BODY. A body that stops
  // declaring {{offer_window_label}} makes the derived guide stop offering
  // it, with nothing else to notice.
  const MUST_DECLARE = {
    hold_offer_artist:          ['offer_window_label'],
    hold_offer_reminder_artist: ['time_left_label'],
    // 2026-12-07: the decline email carries the artist's own words behind
    // the positive {{artist_note_any}} flag (this renderer has no inverted
    // {{^var}} form), and a guide that stops offering them hides the one
    // new thing on the page from whoever edits it.
    hold_decline_venue:         ['artist_note', 'artist_note_any'],
  };
  const PY = [
    'import json, sys; sys.path.insert(0, ".")',
    'from backend.email_templates import TEMPLATES as T',
    'def vs(s):',
    '    out, i = set(), 0',
    '    while True:',
    '        a = s.find("{{", i)',
    '        if a < 0: break',
    '        b = s.find("}}", a)',
    '        if b < 0: break',
    '        tok = s[a+2:b].lstrip("#/")',
    '        if tok and tok.replace("_", "").isalnum(): out.add(tok)',
    '        i = b + 2',
    '    return sorted(out)',
    'print(json.dumps({k: vs(t["subject"] + t["body"]) for k, t in T.items()}))',
  ].join('\n');
  const declared = JSON.parse(execFileSync(
    path.join(ROOT, 'venv/bin/python'), ['-c', PY],
    { cwd: ROOT, encoding: 'utf8' }));

  check('no hand-written TEMPLATE_VARS map is back',
        JS.split('\n').filter(l => !l.trim().startsWith('//'))
          .join('\n').indexOf('TEMPLATE_VARS') === -1);
  check('the guide derives from the fetched template',
        JS.indexOf('const vars = _varsFromTemplate(tpl);') !== -1);

  Object.keys(MUST_DECLARE).forEach(k => {
    const real = declared[k] || [];
    MUST_DECLARE[k].forEach(v => {
      check(k + ' still declares {{' + v + '}}, so the guide offers it',
            real.indexOf(v) !== -1, real.join(', '));
    });
  });
  // Every template must give the guide SOMETHING: an empty list hides the
  // row, which reads as a template with no variables rather than one whose
  // variables went missing.
  const empty = Object.keys(declared).filter(k => (declared[k] || []).length === 0);
  check('every template declares at least one variable', empty.length === 0,
        empty.join(', '));
}

console.log('\n\u2014 no offer email states a deadline it cannot know \u2014');
{
  // The bug this pins: `hold_offer_artist` said "You have 24 hours" on an
  // offer whose real window was seven days, because the sentence was
  // written when 24 hours was the only window. A literal hour count in
  // either body is that bug coming back.
  const PY2 = [
    'import json, sys; sys.path.insert(0, ".")',
    'from backend.email_templates import TEMPLATES as T',
    // 2026-11-27: the night-changed notice joins them. It is the third
    // email that names an offer's deadline, and it is sent mid-window,
    // so it is the one most likely to be re-written with a round number
    // by somebody who has only ever seen a 24-hour offer.
    'ks = ["hold_offer_artist", "hold_offer_reminder_artist", "venue_offer_night_changed"]',
    'print(json.dumps({k: T[k]["subject"] + T[k]["body"] for k in ks}))',
  ].join('\n');
  const bodies = JSON.parse(execFileSync(
    path.join(ROOT, 'venv/bin/python'), ['-c', PY2],
    { cwd: ROOT, encoding: 'utf8' }));
  Object.keys(bodies).forEach(k => {
    const hits = bodies[k].match(/\b\d+\s*hours?\b/gi) || [];
    check(k + ' names no fixed number of hours', hits.length === 0, hits.join(', '));
    const days = bodies[k].match(/\b\d+\s*days?\b/gi) || [];
    check(k + ' names no fixed number of days', days.length === 0, days.join(', '));
  });
  check('the offer email interpolates the window it was actually sent with',
        bodies.hold_offer_artist.indexOf('{{offer_window_label}}') !== -1);
  check('the reminder interpolates what is left of that window',
        bodies.hold_offer_reminder_artist.indexOf('{{time_left_label}}') !== -1);
  check('the night-changed notice counts down from the row too',
        bodies.venue_offer_night_changed.indexOf('{{time_left_label}}') !== -1);
}

console.log(failures ? `\n${failures} FAILED` : '\nall ok');
process.exit(failures ? 1 : 0);
