/* The band overrides "I'm Available This Date".
 *
 * 2026-11-21, the owner: *"we need to check availability with bands. Bands
 * override everything."*
 *
 * `_gmMarkAvailable` is the one door for BOTH availability surfaces -- the
 * gig modal's button and the bulk list, which calls it per row -- so the
 * branch below is the whole client side of this.
 *
 * What makes it worth a test rather than reading the diff: in the
 * `everyone_off` case the function must NOT reach `go()`. `join_waitlist`
 * answers that case with a 409, so an "I'm Available Anyway" button there is
 * one that can only fail. That is a gate, and the pattern this repo keeps
 * getting wrong in the other direction is a client gate on something the
 * server allows -- so the partial case is asserted just as hard: one member
 * away still has to be able to answer.
 *
 * The real function is sliced out of the real file, so a change to it is a
 * change to this test.
 *
 * Run: node tests/js/band_availability_dialog.js
 */
const fs = require('fs');
const path = require('path');

const SRC = fs.readFileSync(
  path.resolve(__dirname, '../../app/static/js/gig-modal.js'), 'utf8');

let failed = 0;
const ok = (name, cond, extra) => {
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});

function sliceAssign(src, name) {
  /* `window._gmMarkAvailable = async function (...) { ... };` */
  const at = src.indexOf('window.' + name + ' =');
  if (at === -1) throw new Error('no ' + name);
  let i = src.indexOf('{', at), depth = 0;
  for (let j = i; j < src.length; j++) {
    if (src[j] === '{') depth++;
    else if (src[j] === '}') { depth--; if (!depth) return src.slice(at, j + 1); }
  }
  throw new Error('unbalanced ' + name);
}

function sliceFn(src, name) {
  const at = src.indexOf('function ' + name + '(');
  if (at === -1) throw new Error('no ' + name);
  let i = src.indexOf('{', at), depth = 0;
  for (let j = i; j < src.length; j++) {
    if (src[j] === '{') depth++;
    else if (src[j] === '}') { depth--; if (!depth) return src.slice(at, j + 1); }
  }
  throw new Error('unbalanced ' + name);
}

/* One run of the dialog. `payload` is what `/date-conflicts` answered. */
async function run(payload, opts) {
  opts = opts || {};
  const calls = { joined: 0, modals: [], tabs: [] };
  const win = {
    _gmCbs: { joinWaitlist: () => { calls.joined++; } },
  };
  const sb = {
    window: win,
    document: {
      getElementById: () => null,
    },
    fetch: async () => ({
      ok: payload !== null,
      json: async () => payload,
    }),
    showStyledModal: (title, html, btns, o) => {
      calls.modals.push({ title: title, html: html, btns: btns, tone: o });
      /* The viewer's own click, if the case asks for one. */
      if (opts.press) {
        const b = (btns || []).find(x => x.text === opts.press);
        if (b && b.onClick) b.onClick();
      }
    },
    switchTab: opts.noSwitchTab ? undefined : ((t) => calls.tabs.push(t)),
    _esc: (s) => String(s === undefined || s === null ? '' : s),
    _fmtT: (t) => String(t),
    console: console,
    encodeURIComponent: encodeURIComponent,
    parseInt: parseInt,
  };
  /* `_membersOffNotice` joined the slice on 2026-12-06: both arms of the
     dialog read it now, so a harness without it throws
     `ReferenceError` rather than failing an assertion -- which is how
     this suite reported the change. */
  const body = sliceAssign(SRC, '_gmMarkAvailable') + ';\n'
             + sliceFn(SRC, '_offList') + ';\n'
             + sliceFn(SRC, '_membersOffNotice') + ';\n'
             + 'return window._gmMarkAvailable;';
  const names = Object.keys(sb);
  // eslint-disable-next-line no-new-func
  const fn = new Function(...names, body)(...names.map(n => sb[n]));
  await fn(970, 10, '2099-07-04');
  return calls;
}

/* One run of the withdraw confirmation. `res` is what the DELETE answers. */
async function runUnmark(res) {
  const calls = { closed: 0, deleted: 0, modals: [], closedBeforeFetch: null };
  const win = {
    loadArtistAvailability: async () => {},
    renderCalendar: () => {},
    _gmClose: () => {},
  };
  const sb = {
    window: win,
    document: { getElementById: () => null },
    closeAllModals: () => { calls.closed++; },
    fetch: async (url, o) => {
      if ((o || {}).method === 'DELETE') {
        calls.deleted++;
        /* Was the dialog already gone by the time the request went out? */
        if (calls.closedBeforeFetch === null) calls.closedBeforeFetch = calls.closed > 0;
      }
      return { ok: !!res.ok, json: async () => ({ detail: res.detail }) };
    },
    showStyledModal: (title, html, btns) => {
      calls.modals.push({ title: title, html: html, btns: btns });
      const b = (btns || []).find(x => /Un-Available/.test(x.text));
      if (b && b.onClick) return b.onClick();
      return undefined;
    },
    _esc: (x) => String(x === undefined || x === null ? '' : x),
    console: console,
    parseInt: parseInt,
  };
  const body = sliceAssign(SRC, '_gmUnmarkAvailable') + ';\n'
             + 'return window._gmUnmarkAvailable;';
  const names = Object.keys(sb);
  // eslint-disable-next-line no-new-func
  const fn = new Function(...names, body)(...names.map(n => sb[n]));
  await fn(970, 10, '2099-07-04', 'The Aztec Shawnee Theater');
  /* The confirmation's own dialog is the first one recorded; drop it so the
     assertions above are about what the HANDLER showed. */
  calls.modals = calls.modals.filter(m => !/Take Back This Date/.test(m.title));
  return calls;
}

const CLEAR = { booked: [], available: [], members_off: [], everyone_off: false };
const ONE_AWAY = {
  booked: [], available: [], everyone_off: false,
  members_off: [{ name: 'Scott Drums', scope: 'all', is_self: false }],
};
const NOBODY = {
  booked: [], available: [], everyone_off: true,
  members_off: [
    { name: 'Alice Artist', scope: 'all', is_self: true },
    { name: 'Scott Drums', scope: 'all', is_self: false },
    { name: 'Jim Bass', scope: 'all', is_self: false },
  ],
};
const SOLO = {
  booked: [], available: [], everyone_off: true,
  members_off: [{ name: 'Charlie Both', scope: 'all', is_self: true }],
};

(async () => {
  /* ── nobody is free: WARN, and let the band decide ────────────────────
     Was "refuse, and never reach the POST" until 2026-12-06, when
     `join_waitlist`'s 409 was removed: the owner's rule is *"the entire
     thing be a soft block, where the band is notified and loudly
     reminded ... regardless, the band is notified and can make a
     decision"*. An "available anyway" button used to be forbidden here
     precisely because the server would refuse it. */
  let c = await run(NOBODY);
  ok('a fully-unavailable band still stops to read the warning',
     c.joined === 0, 'joined=' + c.joined);
  ok('and it is told why', c.modals.length === 1
     && /nobody in your line-up is free/i.test(c.modals[0].title),
     JSON.stringify(c.modals.map(m => m.title)));
  ok('with a way through, because nothing refuses this any more',
     (c.modals[0].btns || []).some(b => /Anyway/i.test(b.text)),
     JSON.stringify((c.modals[0].btns || []).map(b => b.text)));
  ok('and a way to go fix it',
     (c.modals[0].btns || []).some(b => /Availability/i.test(b.text)));
  /* The RECOMMENDED path keeps the primary styling and the way through is
     a ghost -- the owner: *"We recommend changing availability first
     before booking"*. A confirm that outshouts the recommendation is the
     warning dismissing itself. */
  ok('fixing the calendar is what is recommended',
     (c.modals[0].btns || []).find(b => /Availability/i.test(b.text)).style
       === 'primary'
     && (c.modals[0].btns || []).find(b => /Anyway/i.test(b.text)).style
       === 'ghost',
     JSON.stringify((c.modals[0].btns || []).map(b => b.text + ':' + b.style)));
  ok('and it says what to do about it',
     /availability calendar/i.test(c.modals[0].html), c.modals[0].html);

  c = await run(NOBODY, { press: 'I\u2019m Available Anyway' });
  ok('pressing it answers the venue -- the band knows its line-up',
     c.joined === 1, 'joined=' + c.joined);

  c = await run(NOBODY, { press: 'Open My Availability' });
  ok('that button opens the Availability tab',
     c.tabs.length === 1 && c.tabs[0] === 'availability',
     JSON.stringify(c.tabs));

  c = await run(NOBODY, { noSwitchTab: true });
  ok('and is left out where switchTab does not exist, rather than throwing',
     c.modals.length === 1
     && !(c.modals[0].btns || []).some(b => /Availability/i.test(b.text)));

  // ── a solo act reads the first person ────────────────────────────────
  c = await run(SOLO);
  /* The first-person switch lives in the DIALOG, not the shared speller:
     the offer email goes to every member, where "you" would be wrong
     about all but one of them. So the title is the shared one and the
     NAMES read "you". */
  ok('a solo act reads its own row as "you", not its own name back',
     /\(you\)/.test(c.modals[0].html) && !/Alice/.test(c.modals[0].html),
     c.modals[0].html);

  // ── one member away: warn, and still let them answer ─────────────────
  c = await run(ONE_AWAY);
  ok('one member away does not mark it on its own',
     c.joined === 0, 'joined=' + c.joined);
  ok('it warns instead', c.modals.length === 1
     && /Someone In Your Line-Up Is Away/.test(c.modals[0].title),
     c.modals[0].title);
  ok('naming who', /Scott Drums/.test(c.modals[0].html));
  c = await run(ONE_AWAY, { press: "I'm Available Anyway" });
  ok('and the band can go ahead -- a trio is still a trio',
     c.joined === 1, 'joined=' + c.joined);

  // ── the asker reads "You", not their own name back ───────────────────
  c = await run({
    booked: [], available: [], everyone_off: false,
    members_off: [{ name: 'Alice Artist', scope: 'all', is_self: true }],
  });
  ok('the asker is "You"',
     /<li>You<\/li>/.test(c.modals[0].html) && !/Alice/.test(c.modals[0].html),
     c.modals[0].html);

  // ── nothing wrong: no dialog at all ──────────────────────────────────
  c = await run(CLEAR);
  ok('a clear night is marked with no dialog',
     c.joined === 1 && c.modals.length === 0,
     'joined=' + c.joined + ' modals=' + c.modals.length);

  // ── the lookup failing must not refuse the answer ────────────────────
  c = await run(null);
  ok('a failed lookup marks it anyway and lets the server decide',
     c.joined === 1 && c.modals.length === 0,
     'joined=' + c.joined + ' modals=' + c.modals.length);

  // ── the other-venue warning still works, and keeps its own title ─────
  c = await run({
    booked: [{ venue_name: 'Other Room', start_time: '20:00' }],
    available: [], members_off: [], everyone_off: false,
  });
  ok('a same-night booking still warns under its own title',
     /You Already Have Something That Night/.test(c.modals[0].title),
     c.modals[0].title);
  c = await run({
    booked: [{ venue_name: 'Other Room', start_time: '20:00' }],
    available: [], everyone_off: false,
    members_off: [{ name: 'Scott Drums', scope: 'all', is_self: false }],
  }, { press: "I'm Available Anyway" });
  ok('both reasons land in one dialog',
     /Other Room/.test(c.modals[0].html) && /Scott Drums/.test(c.modals[0].html));
  ok('and that dialog still goes through',
     c.joined === 1, 'joined=' + c.joined);

  // ── withdrawing: the confirmation has to LEAVE ───────────────────────
  /* Reported 2026-11-21: *"button not working, modal should close after
   * clicking"*. It was not the button -- `gf-modals` keeps a dialog open
   * when the handler returns a Promise and leaves closing to the handler,
   * and this handler is async. Behavioral rather than source-text, because
   * the order matters: the close has to happen before the request, or the
   * failure dialog stacks on top of a confirmation still on screen. */
  let u = await runUnmark({ ok: true });
  ok('withdrawing closes the confirmation',
     u.closed === 1, 'closeAllModals calls=' + u.closed);
  ok('and before the request, not after',
     u.closedBeforeFetch === true);
  ok('and the withdrawal actually fires',
     u.deleted === 1, 'DELETEs=' + u.deleted);

  u = await runUnmark({ ok: false, detail: 'Already confirmed for this date.' });
  ok('a refusal still closes the confirmation first',
     u.closed === 1 && u.closedBeforeFetch === true);
  ok('and surfaces the server\'s own reason',
     u.modals.length === 1 && /Already confirmed/.test(u.modals[0].html),
     JSON.stringify(u.modals.map(m => m.title)));

  if (!failed) console.log('\nALL PASS');
})();

/* ── the api helpers keep the structured half of an error ─────────────── */
/* 2026-11-21: `apiPostSafe` threw `new Error(message)` and discarded the
 * rest, so a caller could not act on a structured FastAPI detail.
 * `venue-lineup.js` tried -- it caught the 409 that answers an ambiguous
 * pick with `{detail: {message, slots: [...]}}` and read `e.detail`, which
 * was always undefined. Its slot question was unreachable for as long as it
 * existed. Both helper files are fixed, because `api-globals.js`'s own
 * header promises they behave the same. */
(async () => {
  const api = fs.readFileSync(
    path.resolve(__dirname, '../../app/static/js/api-globals.js'), 'utf8');
  const esm = fs.readFileSync(
    path.resolve(__dirname, '../../app/static/js/api.js'), 'utf8');

  for (const [name, src] of [['api-globals.js', api], ['api.js', esm]]) {
    ok(name + ': the Error carries the parsed detail',
       /err\.detail\s*=\s*read\.detail/.test(src), 'no detail on the Error');
    ok(name + ': and the status, so a caller need not parse the message',
       /err\.status\s*=\s*res\.status/.test(src));
    ok(name + ': no throw site builds a bare Error from the message',
       !/const msg = await _readError[^;]*;\s*\n\s*throw new Error\(msg\)/.test(src),
       'a helper still discards the detail');
  }

  /* Driven in jsdom, not just read: a regex would pass on a function that
     assigns `err.detail` and never throws it. The module touches the DOM at
     load (`_injectPayHoverCss`), so a hand-rolled stub is not enough. */
  const { JSDOM } = require('jsdom');
  const dom = new JSDOM('<!doctype html><html><body></body></html>', {
    url: 'http://localhost/app/venue-create-gigs.html?venue_id=20',
    runScripts: 'outside-only', pretendToBeVisual: true,
  });
  const w = dom.window;
  w.fetch = async () => ({
    ok: false, status: 409, statusText: 'Conflict',
    headers: { get: () => 'application/json' },
    json: async () => ({ detail: { message: 'Say which one.',
                                   slots: [{ slot_id: 950 },
                                           { slot_id: 951 }] } }),
    text: async () => '',
  });
  w.eval(api);

  let caught = null;
  try { await w.apiPostSafe('/api/x', {}); } catch (e) { caught = e; }
  ok('a structured 409 reaches the caller with its slots',
     caught && caught.detail && Array.isArray(caught.detail.slots)
     && caught.detail.slots.length === 2,
     caught && JSON.stringify(caught.detail));
  ok('and the message is still the sentence a person reads',
     caught && caught.message === 'Say which one.', caught && caught.message);
  ok('and the status rides along',
     caught && caught.status === 409, caught && caught.status);

  /* A STRING detail still behaves as it always did -- that is the common
     case and the one every existing caller reads as `e.message`. */
  w.fetch = async () => ({
    ok: false, status: 403, statusText: 'Forbidden',
    headers: { get: () => 'application/json' },
    json: async () => ({ detail: 'You have a blackout on this date.' }),
    text: async () => '',
  });
  let plain = null;
  try { await w.apiGetSafe('/api/y'); } catch (e) { plain = e; }
  ok('a plain string detail is unchanged for every existing caller',
     plain && plain.message === 'You have a blackout on this date.',
     plain && plain.message);
  ok('and is offered as the detail too, rather than null',
     plain && plain.detail === 'You have a blackout on this date.',
     plain && JSON.stringify(plain.detail));
})();
