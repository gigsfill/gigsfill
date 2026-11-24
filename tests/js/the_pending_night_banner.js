/**
 * "Put This Gig on the Calendar" does the work, in one click.
 *
 * 2026-11-24, the owner: *"i see the 'put it on the calendar' button...
 * change this 'Put This Gig on the Calendar'. clicking made the page
 * refresh, but no gig on the calendar. So, question is, this button I
 * would think should add the gig with all the details correctly into the
 * venue calendar."*
 *
 * It was a LINK to `?pitch=<token>`, which opened the Confirm dialog --
 * and that dialog is redundant now: the venue typed the pay, the times
 * and the line-up on the reply page before saying yes, so it re-asked
 * nothing. It was also the failure. The journal shows the proposal
 * fetched `200 OK` and the modal never appeared, twice, on a browser
 * this cannot reproduce; so the button posts the confirm itself and the
 * broken component is gone rather than debugged.
 *
 * The pay is omitted on purpose: `confirm()` falls back to `agreed_pay`,
 * which is the figure the venue already agreed and the one on the row.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-create-gigs-init.js'), 'utf8');

/* Just the banner block, sliced by its own header so the slice cannot
   drift onto a neighbouring IIFE (CLAUDE.md: slice to braces). */
function block() {
  const marker = '/* ── nights this venue said yes to, not yet on the calendar ─';
  const i = SRC.indexOf(marker);
  if (i < 0) throw new Error('the banner block marker moved');
  return SRC.slice(i);
}
const BLOCK = block();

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

const NIGHT = {
  token: 'TOK123', artist_name: 'Test Artist New', artist_id: 38,
  showcase_id: 3, date: '2026-12-03', start_time: '19:00', end_time: '22:00',
  town: 'Thousand Oaks, CA', agreed_pay: 200,
  url: '/app/venue-create-gigs.html?venue_id=1&pitch=TOK123',
};

async function open(opts) {
  opts = opts || {};
  const dom = new JSDOM(
    '<!doctype html><html><body><div id="pitchPendingBanner"></div></body></html>',
    { url: 'https://gigsfill.com/app/venue-create-gigs.html?venue_id=1',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  const calls = { gets: [], posts: [], errors: [] };

  w.apiGetSafe = async (url) => {
    calls.gets.push(url);
    if (opts.getFails) throw new Error('nope');
    return { pending: opts.pending === undefined ? [NIGHT] : opts.pending };
  };
  w.apiPostSafe = async (url, body) => {
    calls.posts.push({ url: url, body: body });
    if (opts.postFails) throw new Error(opts.postFails);
    return { ok: true, gig_id: 99 };
  };
  w.showErrorModal = (t, m) => { calls.errors.push([t, m]); };
  /* The reload is NOT asserted. jsdom seals `window.location` -- it
     cannot be stubbed or redefined -- so a real reload is unobservable
     here and jsdom logs "Not implemented: navigation" instead. What is
     checkable, and what matters, is that the confirm was POSTed; the
     reload is a one-liner after it. Claiming to test it would be the
     same mistake as the dropdown-navigation assertion that had to be
     removed from `the_page_knows_which_act.js`. */

  w.eval(BLOCK);
  for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0));
  return { w, calls };
}

const host = (w) => w.document.getElementById('pitchPendingBanner');
const btn = (w) => w.document.querySelector('.pitch-go');

(async () => {
  console.log('\n-- the night is on the calendar page, before any click --');
  {
    const { w, calls } = await open();
    check('it asked for the pending list',
          calls.gets.some((u) => /showcase-pitches\/pending/.test(u)),
          JSON.stringify(calls.gets));
    check('the act is named', /Test Artist New/.test(host(w).innerHTML));
    check('with the date and town',
          /Dec 3, 2026/.test(host(w).innerHTML)
          && /Thousand Oaks, CA/.test(host(w).innerHTML),
          host(w).textContent);
    check('and the figure already agreed',
          /\$200 agreed/.test(host(w).textContent), host(w).textContent);
  }

  console.log('\n-- the button says what it does --');
  {
    const { w } = await open();
    check('there is a button, not a link', !!btn(w) && btn(w).tagName === 'BUTTON',
          btn(w) && btn(w).tagName);
    check('labelled as the owner asked',
          btn(w).textContent === 'Put This Gig on the Calendar',
          JSON.stringify(btn(w).textContent));
  }

  console.log('\n-- one click puts it on the calendar --');
  {
    const { w, calls } = await open();
    btn(w).dispatchEvent(new w.Event('click', { bubbles: true }));
    for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0));
    check('it posted the confirm', calls.posts.length === 1,
          JSON.stringify(calls.posts));
    check('to this venue and this pitch',
          (calls.posts[0] || {}).url
            === '/api/venues/1/showcase-pitch/TOK123/confirm',
          JSON.stringify((calls.posts[0] || {}).url));
    check('sending no pay, so the agreed figure stands',
          !('pay' in ((calls.posts[0] || {}).body || {})),
          JSON.stringify((calls.posts[0] || {}).body));
    check('and no Confirm dialog in the way', calls.errors.length === 0,
          JSON.stringify(calls.errors));
  }

  console.log('\n-- a refusal leaves the button usable and says why --');
  {
    const { w, calls } = await open({ postFails: 'Finish Payments first.' });
    btn(w).dispatchEvent(new w.Event('click', { bubbles: true }));
    for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0));
    check('the reason is surfaced',
          calls.errors.some((e) => /Finish Payments first/.test(e[1])),
          JSON.stringify(calls.errors));
    check('the button comes back', btn(w).disabled === false);
    check('with its label restored',
          btn(w).textContent === 'Put This Gig on the Calendar',
          JSON.stringify(btn(w).textContent));
  }

  console.log('\n-- nothing pending, nothing shown --');
  {
    const { w } = await open({ pending: [] });
    check('the banner is empty', host(w).innerHTML === '',
          JSON.stringify(host(w).innerHTML.slice(0, 80)));
  }

  console.log('\n-- a failed read is silent, not shouty --');
  {
    const { w, calls } = await open({ getFails: true });
    check('no error modal', calls.errors.length === 0,
          JSON.stringify(calls.errors));
    check('and no banner', host(w).innerHTML === '');
  }

  console.log('\n-- two nights get two buttons --');
  {
    const second = Object.assign({}, NIGHT, {
      token: 'TOK456', artist_name: 'Fridays Past', date: '2026-12-10' });
    const { w } = await open({ pending: [NIGHT, second] });
    const all = w.document.querySelectorAll('.pitch-go');
    check('one button each', all.length === 2, String(all.length));
    check('each carrying its own pitch',
          all[0].getAttribute('data-token') === 'TOK123'
          && all[1].getAttribute('data-token') === 'TOK456',
          Array.from(all).map((b) => b.getAttribute('data-token')).join(','));
  }
})();
