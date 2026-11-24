/**
 * "We Got A Venue" says who it is about to tell, by name.
 *
 * 2026-11-24, the owner: *"we got a venu button, who does this message go
 * out to? we need to be clear, i think we should list all the people that
 * responded and will receive this message...but, at the same time, the
 * artist is announcing a gig, so wouldnt they want everyone to be told?
 * so we should have the option for them to choose everyone on the list
 * not just yes and maybe reaponses"*
 *
 * The dialog used to state the audience in a sentence -- "Everyone who
 * said yes or maybe gets an email" -- with no way to see who that was or
 * to widen it. Both halves are here now, in the shape the owner already
 * settled twice (2026-11-21 on the creation flow, 2026-11-23 on the ask
 * dialog): the list is always on screen, everyone ticked, Select All /
 * Clear with a live count, and anyone who CANNOT be mailed is shown
 * greyed with the reason rather than omitted -- *"That way 'everyone is
 * here' is literally true, and you learn why someone can't be asked
 * rather than wondering where they went."*
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/showcase-actions.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) { console.log('  ok   ' + name); }
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
let crashed = null;
process.on('uncaughtException', (e) => { crashed = e; process.exitCode = 1; });
process.on('unhandledRejection', (e) => { crashed = e; process.exitCode = 1; });
process.on('exit', () => {
  if (crashed) {
    console.log('\nCRASHED after ' + failures + ' recorded failure(s): '
                + (crashed && crashed.stack || crashed));
    process.exitCode = 1;
    return;
  }
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else { console.log('\nALL PASS'); }
});

/* Four people, one of each kind that matters:
     yes, maybe, a no, somebody on the list who never answered,
   plus one who said yes and then unsubscribed. */
const YES   = { email: 'y@example.com',  name: 'Yes Yolanda', answer: 'yes',   blocked: '',             on_list: true };
const MAYBE = { email: 'm@example.com',  name: 'Maybe Moe',   answer: 'maybe', blocked: '',             on_list: true };
const GONE  = { email: 'g@example.com',  name: 'Gone Gail',   answer: 'yes',   blocked: 'unsubscribed', on_list: true };
const NO    = { email: 'n@example.com',  name: 'No Nigel',    answer: 'no',    blocked: '',             on_list: true };
const QUIET = { email: 'q@example.com',  name: '',            answer: '',      blocked: '',             on_list: true };

const PREVIEW = {
  artist_id: 38,
  replied:  { people: [YES, MAYBE, GONE], count: 2, blocked: 1, refusal: null },
  everyone: { people: [YES, MAYBE, GONE, NO, QUIET], count: 4, blocked: 1,
              refusal: null },
};

async function open(opts) {
  opts = opts || {};
  const dom = new JSDOM(
    '<!doctype html><html><body><div id="host"></div></body></html>',
    { url: 'https://gigsfill.com/app/artist-showcases.html',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  const calls = { posted: [], previews: 0 };

  w.apiGetSafe = async (url) => {
    if (url.indexOf('/announce-preview') !== -1) {
      calls.previews++;
      if (opts.previewFails) throw new Error('nope');
      return opts.preview === undefined ? PREVIEW : opts.preview;
    }
    return {};
  };
  w.apiPostSafe = async (url, body) => {
    calls.posted.push({ url: url, body: body });
    return { venue_name: body.venue_name, notified: 2, recipients: 2,
             failed: 0 };
  };

  const btns = [];
  w.showStyledModal = (title, html, buttons, _o) => {
    calls.opened = title;
    w.document.getElementById('host').innerHTML = html;
    buttons.forEach((b) => {
      const el = w.document.createElement('button');
      el.textContent = b.text;
      if (b.id) el.id = b.id;
      w.document.getElementById('host').appendChild(el);
      btns.push({ def: b, el: el });
    });
  };
  w.showErrorModal = (t, m) => { calls.error = [t, m]; };
  w.showSuccessModal = (t, m) => { calls.success = [t, m]; };
  w.closeAllModals = () => { calls.closed = true; };
  w.initCityAutocomplete = () => {};
  w.US_STATES = [{ code: 'CA' }, { code: 'TN' }];

  w.eval(SRC);
  await w.GfShowcase.lockIn(77, { city: 'Ventura', state: 'CA',
                                  target_date: '2027-02-22',
                                  start_time: '20:00', end_time: '23:00' },
                            (out) => { calls.done = out; });
  for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 0));
  return { w, calls, btns };
}

const $ = (w, id) => w.document.getElementById(id);
const rows = (w) => Array.from(w.document.querySelectorAll('.gfsc-ann-cb'));
const labels = (w) => Array.from(
  w.document.querySelectorAll('#gfsc-ann-rows label'));
const ticked = (w) => rows(w).filter((b) => b.checked).map((b) => b.value).sort();
const send = (btns) => btns.find((b) => b.el.id === 'gfsc-ann-send');

async function click(w, id) {
  $(w, id).dispatchEvent(new w.Event('click', { bubbles: true }));
  for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
}
async function pick(w, value) {
  const r = w.document.querySelector(
    'input[name="gfsc-ann"][value="' + value + '"]');
  r.checked = true;
  r.dispatchEvent(new w.Event('change', { bubbles: true }));
  for (let i = 0; i < 4; i++) await new Promise((r2) => setTimeout(r2, 0));
}

(async () => {
  console.log('\n-- the people are named, not summarised --');
  {
    const { w, calls } = await open();
    check('it asked who would be told', calls.previews === 1,
          String(calls.previews));
    check('three rows for the repliers', rows(w).length === 3,
          String(rows(w).length));
    check('each one by name',
          /Yes Yolanda/.test(w.document.body.innerHTML) &&
          /Maybe Moe/.test(w.document.body.innerHTML));
    check('with the address too', /y@example\.com/.test(w.document.body.innerHTML));
  }

  console.log('\n-- each row says what that person answered --');
  {
    const { w } = await open();
    const chip = (name) => {
      const l = labels(w).find((x) => x.textContent.indexOf(name) >= 0);
      const a = l && l.querySelector('.ans');
      return a ? a.textContent.trim() : (l ? '(no chip)' : '(no row)');
    };
    check('yes is marked yes', chip('Yes Yolanda') === 'yes', chip('Yes Yolanda'));
    check('maybe is marked maybe', chip('Maybe Moe') === 'maybe',
          chip('Maybe Moe'));
  }

  console.log('\n-- whoever cannot be mailed is shown, with the reason --');
  {
    const { w } = await open();
    const gail = labels(w).find((x) => x.textContent.indexOf('Gone Gail') >= 0);
    check('the unsubscribed person is still listed', !!gail);
    check('greyed out', !!gail && gail.className === 'off', gail && gail.className);
    check('saying why',
          !!gail && /unsubscribed/.test(
            (gail.querySelector('.why') || {}).textContent || ''),
          gail && gail.innerHTML);
    const box = gail && gail.querySelector('input');
    check('not ticked', !!box && box.checked === false);
    check('and not tickable', !!box && box.disabled === true);
    check('so the ticks are the two who can be mailed',
          JSON.stringify(ticked(w)) ===
            JSON.stringify(['m@example.com', 'y@example.com']),
          JSON.stringify(ticked(w)));
  }

  console.log('\n-- the count beside each pool is the server\'s --');
  {
    const { w } = await open();
    const txt = w.document.querySelector('.gfsc-who').textContent;
    check('said yes or maybe shows 2', /yes or maybe \(2\)/.test(txt), txt);
    check('everyone on my list shows 4', /Everyone on my list \(4\)/.test(txt),
          txt);
    check('and the live count is of the tickable ones',
          /2 of 2 selected/.test($(w, 'gfsc-ann-n').textContent),
          $(w, 'gfsc-ann-n').textContent);
  }

  console.log('\n-- switching to everyone widens it, without a refetch --');
  {
    const { w, calls } = await open();
    await pick(w, 'everyone');
    check('five rows now', rows(w).length === 5, String(rows(w).length));
    check('the one who never answered is there',
          /q@example\.com/.test(w.document.body.innerHTML));
    check('and is marked as not having replied',
          labels(w).some((l) => l.textContent.indexOf('q@example.com') >= 0 &&
                                /no reply/.test(l.textContent)),
          labels(w).map((l) => l.textContent).join(' | '));
    check('the no is there, marked as a no',
          labels(w).some((l) => l.textContent.indexOf('No Nigel') >= 0 &&
                                /said no/.test(l.textContent)),
          labels(w).map((l) => l.textContent).join(' | '));
    check('four ticked, the unsubscribed one still not',
          JSON.stringify(ticked(w)) === JSON.stringify(
            ['m@example.com', 'n@example.com', 'q@example.com', 'y@example.com']),
          JSON.stringify(ticked(w)));
    check('no second request -- both pools came in one payload',
          calls.previews === 1, String(calls.previews));
  }

  console.log('\n-- switching does not lose what was typed --');
  {
    const { w } = await open();
    $(w, 'gfsc-venue').value = 'The Mint';
    $(w, 'gfsc-address').value = '6010 W Pico';
    $(w, 'gfsc-message').value = 'My own words.';
    await pick(w, 'everyone');
    check('the venue survives', $(w, 'gfsc-venue').value === 'The Mint');
    check('the address survives', $(w, 'gfsc-address').value === '6010 W Pico');
    check('the message survives', $(w, 'gfsc-message').value === 'My own words.',
          $(w, 'gfsc-message').value);
  }

  console.log('\n-- Select All / Clear, and what the button says --');
  {
    const { w, btns } = await open();
    check('the button names the number',
          /Confirm & Tell 2/.test(send(btns).el.textContent),
          send(btns).el.textContent);
    await click(w, 'gfsc-ann-none');
    check('clear unticks everybody', ticked(w).length === 0);
    check('the button says nobody',
          /Tell Nobody/.test(send(btns).el.textContent),
          send(btns).el.textContent);
    check('and is still pressable -- the venue locks in either way',
          send(btns).el.disabled === false);
    await click(w, 'gfsc-ann-all');
    check('select all re-ticks the mailable ones', ticked(w).length === 2,
          String(ticked(w).length));
    check('but never the unsubscribed one',
          ticked(w).indexOf('g@example.com') === -1,
          JSON.stringify(ticked(w)));
  }

  console.log('\n-- what it posts --');
  {
    const { w, calls, btns } = await open();
    $(w, 'gfsc-venue').value = 'The Mint';
    $(w, 'gfsc-address').value = '6010 W Pico';
    await pick(w, 'everyone');
    await send(btns).def.onClick();
    for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
    const body = (calls.posted[0] || {}).body || {};
    check('one post', calls.posted.length === 1, JSON.stringify(calls.posted));
    check('it names the pool', body.audience === 'everyone',
          JSON.stringify(body.audience));
    check('and the ticked addresses',
          JSON.stringify((body.emails || []).slice().sort()) ===
            JSON.stringify(['m@example.com', 'n@example.com',
                            'q@example.com', 'y@example.com']),
          JSON.stringify(body.emails));
    check('never the unsubscribed one',
          (body.emails || []).indexOf('g@example.com') === -1,
          JSON.stringify(body.emails));
  }

  console.log('\n-- unticking one person narrows the post --');
  {
    const { w, calls, btns } = await open();
    $(w, 'gfsc-venue').value = 'The Mint';
    $(w, 'gfsc-address').value = '6010 W Pico';
    rows(w).find((b) => b.value === 'm@example.com').checked = false;
    await send(btns).def.onClick();
    for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
    check('only the one still ticked',
          JSON.stringify(((calls.posted[0] || {}).body || {}).emails) ===
            JSON.stringify(['y@example.com']),
          JSON.stringify(calls.posted));
  }

  console.log('\n-- the venue is still lockable if the roster will not load --');
  {
    /* A venue said yes. Whatever else is broken, that has to be
       recordable -- and then the SERVER picks the pool, exactly as it did
       before this roster existed. */
    const { w, calls, btns } = await open({ previewFails: true });
    check('the dialog opened anyway', calls.opened === 'We Got A Venue',
          String(calls.opened));
    check('with no roster', rows(w).length === 0, String(rows(w).length));
    check('and the venue fields are there', !!$(w, 'gfsc-venue'));
    $(w, 'gfsc-venue').value = 'The Mint';
    $(w, 'gfsc-address').value = '6010 W Pico';
    await send(btns).def.onClick();
    for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
    const body = (calls.posted[0] || {}).body || {};
    check('it posted', calls.posted.length === 1, JSON.stringify(calls.posted));
    check('sending NO emails list, so the server mails its own pool',
          body.emails === undefined, JSON.stringify(body.emails));
  }

  console.log('\n-- the venue and address are still required --');
  {
    const { w, calls, btns } = await open();
    await send(btns).def.onClick();
    for (let i = 0; i < 3; i++) await new Promise((r) => setTimeout(r, 0));
    check('nothing posted', calls.posted.length === 0,
          JSON.stringify(calls.posted));
    check('and it says which venue is missing',
          /Which venue/.test($(w, 'gfsc-err').textContent),
          $(w, 'gfsc-err').textContent);
  }
})();
