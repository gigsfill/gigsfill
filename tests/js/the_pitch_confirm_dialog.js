/**
 * The venue's confirm screen for a showcase pitch it said yes to.
 *
 * 2026-11-24. Reached by `?pitch=<token>` from the YES button in the
 * artist's pitch email. Two things here are invisible to a grep:
 *
 *   1. **Confirm is disabled until the venue is ready.** Three
 *      prerequisites -- payments, tax settings, and being LIVE -- and the
 *      third is the one the owner did not name: a new venue is created
 *      `is_live = 0`, so without it the offer is refused by a gate three
 *      files away, after the venue has typed a pay figure.
 *   2. **A blank pay is refused in the dialog.** `create_gig` defaults a
 *      slot's pay to 0, and 0 is a charity night, not "unset" -- so a
 *      blank would quietly offer the act an unpaid gig.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM, VirtualConsole } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/venue-create-gigs-init.js'), 'utf8');

/* Only the last block is under test; the rest of this file expects a whole
   calendar page. Sliced at the comment that opens it, so the slice cannot
   silently widen if blocks are added after it. */
const MARK = '/* ── ?pitch=<token>: a showcase pitch this venue said yes to';
if (SRC.indexOf(MARK) === -1) {
  console.log('  FAIL the pitch block is gone from venue-create-gigs-init.js');
  process.exit(1);
}
const BLOCK = SRC.slice(SRC.indexOf(MARK));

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
    console.log('\nCRASHED after ' + failures + ' failure(s): '
                + (crashed && crashed.stack || crashed));
    process.exitCode = 1;
    return;
  }
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else { console.log('\nALL PASS'); }
});

const READY = [
  { key: 'payments', done: true, title: 'Payments', why: 'card', url: '/p' },
  { key: 'tax_settings', done: true, title: 'Tax Settings', why: 'w9', url: '/t' },
  { key: 'is_live', done: true, title: 'Make my venue live', why: 'hidden', url: '/l' },
];

function proposal(over) {
  return Object.assign({
    token: 'TOK', venue_id: 7, artist_id: 3, artist_name: 'Cannons',
    date: '2027-02-22', start_time: '19:00', end_time: '22:00',
    town: 'Shawnee, KS', yes_count: 2, reply: 'yes', reply_note: '',
    gig_id: null, lineup: { artist_type: 'Live Band', band_formats: 'Trio' },
    ready: READY, all_ready: true,
  }, over || {});
}

async function open(opts) {
  opts = opts || {};
  const qs = opts.search === undefined ? '?venue_id=7&pitch=TOK' : opts.search;
  /* jsdom seals `window.location` -- it cannot be stubbed -- but it DOES
     report a navigation attempt as a jsdomError ("Not implemented:
     navigation to another Document"). Capturing that is the only way to
     tell "it redirected" from "it did nothing", and a mutation pass
     found that distinction mattered: replacing the redirect with a no-op
     left the previous assertions (no pitch request, no dialog) passing. */
  const vc = new VirtualConsole();
  const navigations = [];
  vc.on('jsdomError', (e) => {
    if (/navigation/i.test(String((e && e.message) || ''))) navigations.push(1);
  });
  const dom = new JSDOM('<!doctype html><html><body></body></html>', {
    url: 'https://gigsfill.com/app/venue-create-gigs.html' + qs,
    runScripts: 'outside-only', virtualConsole: vc,
  });
  const w = dom.window;
  const seen = { gets: [], posts: [], modals: [], success: 0, errors: [] };
  const btns = [];

  w.apiGetSafe = async (url) => {
    seen.gets.push(url);
    /* Arriving from the reply page's sign-in there is no ?venue_id=, so
       the block resolves it from the account's own venues. A bare array
       is what /api/my/venues returns. */
    if (url.indexOf('/api/my/venues') !== -1) {
      if (opts.myVenuesFails) throw new Error('nope');
      return opts.myVenues === undefined
        ? [{ id: 7, venue_name: 'The Room' }] : opts.myVenues;
    }
    if (opts.getFails) throw new Error('That link has expired.');
    return opts.proposal || proposal();
  };
  w.apiPostSafe = async (url, body) => {
    seen.posts.push({ url: url, body: body });
    if (opts.postFails) throw new Error('Finish these first: Payments.');
    return { ok: true, gig_id: 99 };
  };
  w.showStyledModal = (title, html, buttons, _o) => {
    seen.modals.push({ title: title, html: html });
    w.document.body.innerHTML = html;
    (buttons || []).forEach((b) => btns.push(b));
  };
  w.showSuccessModal = () => { seen.success++; };
  w.showErrorModal = (t, m) => { seen.errors.push([t, m]); };
  w.closeAllModals = () => { seen.closed = true; };

  w.eval(BLOCK);
  /* the block waits ~400ms before asking, so it does not fight first paint */
  for (let i = 0; i < 60; i++) await new Promise((r) => setTimeout(r, 10));
  seen.navigated = navigations.length > 0;
  return { w, seen, btns };
}

const $ = (w, id) => w.document.getElementById(id);
const confirmBtn = (btns) => btns.find((b) => /Confirm|Finish setup/.test(b.text));

(async () => {
  console.log('\n-- it only runs when asked --');
  {
    const { seen } = await open({ search: '?venue_id=7' });
    check('no ?pitch, no request', seen.gets.length === 0);
  }
  {
    /* 2026-11-24: this used to assert that ?pitch= with no venue_id did
       NOTHING. It is now the sign-in path -- the owner asked *"what
       happens if user is already signed up on gigsfill?"*, and a venue
       whose account uses a different address from the one the artist
       pitched arrives here with the token and no venue. */
    const { seen } = await open({ search: '?pitch=TOK' });
    check('no venue_id: it asks what venues this account has',
          seen.gets.some((u) => u.indexOf('/api/my/venues') !== -1),
          JSON.stringify(seen.gets));
    /* One venue is unambiguous, so it REDIRECTS to the real URL rather
       than carrying on here: `venue.create-gigs.js` has already replaced
       the body with "Missing venue_id parameter" by this point, and
       anything drawn here lands on that wiped page -- the owner's *"quick
       flash of 'No venue-id'"* (2026-11-24).
       jsdom has no navigation and seals `window.location`, so what is
       checkable is that it does NOT draw: no pitch request, no modal. */
    check('it REDIRECTS to the working URL',
          seen.navigated === true,
          'no navigation was attempted');
    check('it does not ask for the night on the broken URL',
          !seen.gets.some((u) => u.indexOf('/showcase-pitch/') !== -1),
          JSON.stringify(seen.gets));
    check('and draws no dialog on the wiped page',
          seen.modals.length === 0,
          JSON.stringify(seen.modals.map((m) => m.title)));
  }
  {
    /* Several venues is ambiguous, and guessing which one a night belongs
       to is how the Showcases page served the wrong act's data all day
       (`_artist_for_user`). So it asks. */
    const { seen } = await open({ search: '?pitch=TOK',
      myVenues: [{ id: 7, venue_name: 'The Room' },
                 { id: 9, venue_name: 'The Mint' }] });
    check('two venues: it never guesses which',
          !seen.gets.some((u) => u.indexOf('/showcase-pitch/') !== -1),
          JSON.stringify(seen.gets));
    check('it asks instead',
          seen.modals.some((m) => /Which venue/.test(m.title)),
          JSON.stringify(seen.modals.map((m) => m.title)));
    check('and does NOT redirect anywhere', seen.navigated === false,
          'it navigated with several venues to choose from');
    check('offering each one with the token',
          seen.modals.some((m) => /venue_id=7&pitch=TOK/.test(m.html)
                               && /venue_id=9&pitch=TOK/.test(m.html)),
          JSON.stringify(seen.modals.map((m) => (m.html || '').slice(0, 160))));
  }
  {
    const { seen } = await open({ search: '?pitch=TOK', myVenues: [] });
    check('no venue at all: it says so rather than failing silently',
          seen.errors.some((e) => /No venue on this account/.test(e[0])),
          JSON.stringify(seen.errors));
    check('and asks the server for nothing',
          !seen.gets.some((u) => u.indexOf('/showcase-pitch/') !== -1),
          JSON.stringify(seen.gets));
  }
  {
    const { seen } = await open();
    check('with both, it asks the server once', seen.gets.length === 1, seen.gets.join());
    check('for this venue and token',
          /\/api\/venues\/7\/showcase-pitch\/TOK$/.test(seen.gets[0]), seen.gets[0]);
  }

  console.log('\n-- the terms the venue already agreed are prefilled --');
  {
    /* They typed these on the reply page when they said yes. Asking again
       is the "just adds steps" the owner objected to. */
    const { w } = await open({ proposal: proposal({
      agreed_pay: 275, agreed_at: '2026-11-24 12:00:00',
      agreed_band_formats: 'Duo', start_time: '21:30', end_time: '23:30' }) });
    check('the pay is filled in', $(w, 'pitchPay').value === '275',
          $(w, 'pitchPay').value);
    check('and the screen says where it came from',
          /figure you entered when you said yes/.test(w.document.body.innerHTML),
          w.document.body.innerHTML.slice(0, 300));
  }
  {
    /* An agreed 0 is a charity night, and `||` would turn it into a blank
       -- which reads as "nobody has said", a different answer entirely.
       See `pay_has_three_states`. */
    const { w } = await open({ proposal: proposal({
      agreed_pay: 0, agreed_at: '2026-11-24 12:00:00' }) });
    check('an agreed 0 comes up as 0, not blank',
          $(w, 'pitchPay').value === '0', JSON.stringify($(w, 'pitchPay').value));
  }
  {
    const { w } = await open();   // nothing agreed
    check('with nothing agreed it is still empty',
          $(w, 'pitchPay').value === '', JSON.stringify($(w, 'pitchPay').value));
    check('and says the act has not seen a figure',
          /has not seen a figure yet/.test(w.document.body.innerHTML));
  }

  console.log('\n-- the night, as the act asked for it --');
  {
    const { w, seen, btns } = await open();
    const html = seen.modals[0].html;
    check('it names the act', /Cannons/.test(html));
    check('it shows the date', /2027-02-22/.test(html));
    check('the times', /19:00/.test(html) && /22:00/.test(html));
    check('the town', /Shawnee/.test(html));
    check('the act type and lineup', /Live Band/.test(html) && /Trio/.test(html));
    check('the headcount, as replies not sales',
          /2 people/.test(html) && /not ticket sales/i.test(html));
    check('there is a pay field', !!$(w, 'pitchPay'));
    check('it is empty, because the act has never seen a figure',
          $(w, 'pitchPay').value === '');
    check('and the screen says so', /not seen a figure/.test(html));
    check('it says the act accepts, not that it is booked',
          /offer to accept|accept or decline|they confirm/i.test(html), html.slice(0, 200));
    check('Confirm is offered', /Confirm/.test(confirmBtn(btns).text),
          confirmBtn(btns).text);
  }

  console.log('\n-- a blank pay never reaches the server --');
  {
    const { w, seen, btns } = await open();
    const out = await confirmBtn(btns).onClick();
    check('nothing was posted', seen.posts.length === 0);
    check('the dialog stays open', out === false);
    check('and it says what to do', /pays/.test($(w, 'pitchErr').textContent),
          $(w, 'pitchErr').textContent);
  }
  {
    /* 0 is a real answer -- a benefit night -- and must go through. */
    const { w, seen, btns } = await open();
    $(w, 'pitchPay').value = '0';
    await confirmBtn(btns).onClick();
    check('an explicit 0 is sent', seen.posts.length === 1
          && String(seen.posts[0].body.pay) === '0', JSON.stringify(seen.posts));
  }
  {
    const { w, seen, btns } = await open();
    $(w, 'pitchPay').value = '350';
    const out = await confirmBtn(btns).onClick();
    check('a figure is posted to the confirm endpoint',
          /\/showcase-pitch\/TOK\/confirm$/.test(seen.posts[0].url), seen.posts[0].url);
    check('with the pay', String(seen.posts[0].body.pay) === '350');
    check('the dialog closes', seen.closed === true);
    check('and it says what happens next', seen.success === 1);
    check('the handler reports success', out === true);
  }

  console.log('\n-- an unready venue cannot type a pay at all --');
  {
    const notLive = READY.map((r) =>
      r.key === 'is_live' ? Object.assign({}, r, { done: false }) : r);
    const { w, seen, btns } = await open({
      proposal: proposal({ ready: notLive, all_ready: false }) });
    const html = seen.modals[0].html;
    check('the missing one is named', /Make my venue live/.test(html));
    check('with a link to fix it', /href="\/l"/.test(html), html);
    check('and the reason', /hidden/.test(html));
    check('the pay field is disabled', $(w, 'pitchPay').disabled === true);
    check('the button says setup first', /Finish setup/.test(confirmBtn(btns).text),
          confirmBtn(btns).text);
    check('and it cannot be pressed', !confirmBtn(btns).onClick);
    check('nothing was posted', seen.posts.length === 0);
    check('the satisfied ones are not nagged about',
          !/Payments/.test(html) && !/Tax Settings/.test(html), html);
  }
  {
    const none = READY.map((r) => Object.assign({}, r, { done: false }));
    const { seen } = await open({
      proposal: proposal({ ready: none, all_ready: false }) });
    const html = seen.modals[0].html;
    check('all three can be listed at once',
          /Payments/.test(html) && /Tax Settings/.test(html)
          && /Make my venue live/.test(html));
    check('and the link is said to keep working', /keeps working/.test(html));
  }

  console.log('\n-- a night already created is not created twice --');
  {
    const { seen, btns } = await open({ proposal: proposal({ gig_id: 42 }) });
    check('it says so', /Already on your calendar/.test(seen.modals[0].title),
          seen.modals[0].title);
    check('there is no pay field', !/pitchPay/.test(seen.modals[0].html));
    check('and no confirm button', !confirmBtn(btns));
  }

  console.log('\n-- failures are reported, not swallowed --');
  {
    const { seen } = await open({ getFails: true });
    check('a dead link says so', seen.errors.length === 1, JSON.stringify(seen.errors));
    check('with the server message', /expired/.test(seen.errors[0][1]));
    check('and no dialog was opened', seen.modals.length === 0);
  }
  {
    const { w, seen, btns } = await open({ postFails: true });
    $(w, 'pitchPay').value = '100';
    const out = await confirmBtn(btns).onClick();
    check('a refused confirm surfaces the real reason',
          /Payments/.test($(w, 'pitchErr').textContent),
          $(w, 'pitchErr').textContent);
    check('the dialog stays open so the pay is not retyped', out === false);
    check('and nothing is claimed as done', seen.success === 0);
  }

  console.log('\n-- the token leaves the address bar --');
  {
    const { w } = await open();
    check('a refresh cannot re-open it',
          w.location.search.indexOf('pitch=') === -1, w.location.search);
    check('but venue_id stays', w.location.search.indexOf('venue_id=7') !== -1,
          w.location.search);
  }
})();

/* ── the token has to survive signup ──────────────────────────────────
 *
 * `showcase-reply.html` sends a venue that is not on GigsFill to
 * `signup-new.html?role=venue&pitch=<token>`. If the redirect drops it,
 * they land on an empty calendar and have to go back to the email --
 * which is the step this whole change exists to remove.
 */
(async () => {
  const SIGNUP = fs.readFileSync(
    path.join(ROOT, 'app/static/js/signup-new-init.js'), 'utf8');
  console.log('\n-- the pitch token survives signup --');

  /* The guard and the wrap, exercised as functions rather than read as
     text: a regex that accepts the wrong things is the risk here. */
  const m = SIGNUP.match(/if \(\/\^\[A-Za-z0-9_-\]\{20,80\}\$\/\.test\(_raw\)\)/);
  check('the token is validated before use', !!m);

  const re = /^[A-Za-z0-9_-]{20,80}$/;
  const good = 'A'.repeat(43);
  check('a real token passes', re.test(good));
  check('an injected query is refused', !re.test(good + '&admin=1'));
  check('a path traversal is refused', !re.test('../../etc/passwd'));
  check('a short string is refused', !re.test('abc'));
  check('an empty string is refused', !re.test(''));
  check('a quote is refused', !re.test(good.slice(0, 40) + '"><'));

  check('it is only appended to a venue dashboard',
        /url\.indexOf\('venue-create-gigs'\) !== -1/.test(SIGNUP), 'guard missing');
  check('it is url-encoded', /encodeURIComponent\(_pitchToken\)/.test(SIGNUP));
  check('and applied where the url is used, not per branch',
        /dashboardUrl = _withPitch\(dashboardUrl\);/.test(SIGNUP));
  /* An artist signup must never carry a venue's pitch token. */
  check('an artist dashboard is left alone',
        !/artist-book-gigs[^\n]*pitch/.test(SIGNUP));
})();
