/**
 * The hold panel's buttons must not promise what the server will refuse,
 * and the destructive one must say it deletes.
 *
 * 2026-12-03, the owner, looking at gig 780 -- an Aztec night
 * (`venue_books`) with slot 2 booked and slot 1 still open:
 *
 *   "technically, venue that curates own calendar, the button 'Open
 *    Empty Slots To All' makes no sense, since they don't allow
 *    auto-booking. but regular venues will find this useful. ... is the
 *    easiest fix to add another button 'Leave Slot Un-Filled'?"
 *
 * It is the same button, not another one. `open_all`'s whole server-side
 * effect is `UPDATE gigs SET hold_status = NULL`. At an `artist_books`
 * venue that genuinely opens the empty slots, because `book_gig` and
 * `book_slot` 403 a held gig. At a `venue_books` venue it opens nothing
 * an artist can use, because `block_direct_booking` 409s all three
 * booking doors on the MODE, whatever `hold_status` says. So a second
 * button would be a second control with one effect -- two buttons a
 * venue cannot tell apart -- and what was wrong was the label.
 *
 * The other half is worse and was found on the way. `cancel_empty` has
 * DELETEd the empty slot rows since the Jul 2026 spec rewrite, and
 * deletes the WHOLE GIG when no booked or in-flight slot survives. The
 * series sibling in `venue-hold-offers-banner.js` was updated to say so;
 * this per-gig dialog was not, and still promised "The slot rows
 * themselves stay on the gig -- they just become non-bookable." An
 * exhausted hold usually means nothing is booked yet, so the common path
 * deleted the venue's gig after a dialog that said nothing would be
 * removed.
 *
 * Driven against the REAL app/static/js/hold-mgmt.js. There is no layout
 * engine here, so this says nothing about how the panel LOOKS; it reads
 * the rendered labels, the hover text and the words the confirm dialog is
 * actually called with.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'app/static/js/hold-mgmt.js'), 'utf8');

let failures = 0;
let checks = 0;
function check(name, cond, extra) {
  checks++;
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}

function status(over) {
  return Object.assign({
    is_held: true,
    from_lineup: false,
    venue_books: false,
    hold_status: 'exhausted',
    offer_window_hours: 24,
    current_offer: null,
    waitlist: [],
    buckets: [],
    open_slot_count: 1,
    booked_slot_count: 1,
    open_slots: [{ slot_number: 1, start_time: '19:00', end_time: '21:00',
                   status: 'open', artist_id: null, artist_type: 'Live Band' }],
    booked_slots: [{ slot_number: 2, start_time: '21:00', end_time: '23:00',
                     status: 'booked', artist_id: 38 }],
    venue_id: 21,
    date: '2026-12-03',
    recurring_group_id: null,
  }, over || {});
}

/* Every call the panel makes to window.showConfirm, so a dialog's real
   words can be read rather than inferred from the source. */
async function build(payload) {
  const dom = new JSDOM(
    '<!doctype html><html><body><div id="gigModal">'
    + '<section class="modal-section"></section></div></body></html>',
    { url: 'http://localhost/app/venue-create-gigs.html?venue_id=21',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  const confirms = [];
  const posts = [];
  const successes = [];
  w.showConfirm = (title, body, onYes, onNo, opts) => {
    confirms.push({ title, body, opts: opts || {} });
    onYes();                       // always accept, so the POST is observable
  };
  w.showSuccessModal = (title, msg) => { successes.push({ title, msg }); };
  w.scrollTo = () => {};
  w.fetch = (url, init) => {
    if (String(url).indexOf('/hold-status') >= 0) {
      return Promise.resolve({ ok: true, status: 200,
        json: () => Promise.resolve(payload) });
    }
    posts.push({ url: String(url), body: init && init.body });
    return Promise.resolve({ ok: true, status: 200,
      json: () => Promise.resolve({ ok: true, message: 'server said so' }) });
  };
  w.eval(SRC);
  await w._renderHoldMgmtPanel(780);
  await new Promise(r => setTimeout(r, 20));
  return { w, dom, confirms, posts, successes };
}

function press(w, el) {
  el.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
}
const txt = el => (el && el.textContent || '').trim();
const ttl = el => (el && el.getAttribute('title') || '');

(async () => {
  // ---------------------------------------------------------------
  console.log('\n--- a hand-booking venue, night still empty ---');
  {
    /* The hand-booked night the panel still renders on. A hand-booked
       night with somebody ON it renders nothing at all -- see the
       section below -- so this is where the owner's own label lives. */
    const { w, dom, confirms, posts } = await build(status({
      venue_books: true, booked_slot_count: 0, booked_slots: [] }));
    const open = w.document.getElementById('holdResolveOpenBtn');
    const del = w.document.getElementById('holdResolveCancelBtn');
    check('the panel rendered its two actions', !!open && !!del);
    check('the primary action is the owner\'s own words',
          txt(open) === 'Leave Slot Un-Filled', JSON.stringify(txt(open)));
    check('and does NOT promise to open the night to anybody',
          !/open/i.test(txt(open)) && !/all artists/i.test(txt(open)),
          JSON.stringify(txt(open)));
    check('its hover text says nothing is sent',
          /nothing is sent/i.test(ttl(open)), ttl(open));
    check('and that the venue stays the only one who can fill it',
          /only one who can fill/i.test(ttl(open)), ttl(open));
    check('and points at the tab that does it',
          /Gig Line-Up/.test(ttl(open)), ttl(open));

    check('the lead sentence does not claim a hold list declined',
          !/hold list/i.test(w.document.getElementById('holdMgmtPanel').textContent),
          w.document.getElementById('holdMgmtPanel').textContent.slice(0, 160));
    check('it says the venue books its own line-up instead',
          /book your own line-up/i.test(
            w.document.getElementById('holdMgmtPanel').textContent));

    press(w, open);
    await new Promise(r => setTimeout(r, 20));
    check('its dialog asks about leaving it un-filled',
          /un-filled/i.test(confirms[0].title), JSON.stringify(confirms[0].title));
    check('and the dialog does not say the night opens to artists',
          !/open to (all|any)/i.test(confirms[0].body), confirms[0].body);
    check('and its confirm button is not labelled Open to All',
          confirms[0].opts.confirmLabel === 'Leave Un-Filled',
          JSON.stringify(confirms[0].opts.confirmLabel));
    check('it still POSTs open_all, because that IS the action',
          posts.length === 1 && /resolve-exhausted/.test(posts[0].url)
          && /"action":"open_all"/.test(posts[0].body || ''),
          JSON.stringify(posts));
    dom.window.close();
  }

  // ---------------------------------------------------------------
  console.log('\n--- a normal venue, where the old label was true ---');
  {
    const { w, dom, confirms } = await build(status({
      venue_books: false,
      waitlist: [{ artist_id: 9, artist_name: 'Someone', state: 'declined' }] }));
    const open = w.document.getElementById('holdResolveOpenBtn');
    check('the primary action opens the night to all',
          txt(open) === 'Open Empty Slots To All', JSON.stringify(txt(open)));
    check('its hover text says any artist can book it',
          /any matching artist/i.test(ttl(open)), ttl(open));
    check('and that nothing is deleted',
          /nothing is cancelled or deleted/i.test(ttl(open)), ttl(open));
    check('with a hold list present, the lead sentence names it',
          /hold list/i.test(
            w.document.getElementById('holdMgmtPanel').textContent));
    press(w, open);
    await new Promise(r => setTimeout(r, 20));
    check('and its dialog keeps the open-to-all wording',
          /open empty slots to all/i.test(confirms[0].title), confirms[0].title);
    dom.window.close();
  }
  {
    /* A normal venue whose hold rows have ALSO been swept -- gig 780's
       shape without the hand-booking mode. The lead sentence must not
       claim a list declined when there is no list, and this is the only
       configuration that distinguishes `hadList` from a constant: with
       a waitlist present, or at a venue_books venue, the inner arm is
       never reached and a mutation to it survives (it did). */
    const { w, dom } = await build(status({
      venue_books: false, waitlist: [], booked_slot_count: 0,
      booked_slots: [] }));
    const body = w.document.getElementById('holdMgmtPanel').textContent;
    check('with no hold list, it does not say one declined',
          !/hold list/i.test(body), body.slice(0, 170));
    check('it says the rotation has finished instead',
          /rotation on this date has finished/i.test(body), body.slice(0, 170));
    /* This arm is the ONE that still asks for a decision, and it says why
       rather than nagging: at an `artist_books` venue `hold_status` is
       what keeps `book_gig` / `book_slot` 403ing, so an untouched night
       stays shut to every artist. ("your call" was the old wording for
       all four combinations and is deliberately gone.) */
    check('and says why this one does need a decision',
          /stays unfilled until you/i.test(body), body.slice(0, 260));
    check('because the date is shut to artists while it is held',
          /no artist can book/i.test(body), body.slice(0, 260));
    dom.window.close();
  }

  // ---------------------------------------------------------------
  console.log('\n--- a booked, hand-booked night has no panel at all ---');
  {
    /* 2026-12-03, the owner, of this exact night: *"why do we need the
       top section ... why can't we make this behave the same way single
       slot gigs do"*. All three conditions matter, and the three blocks
       below take one away each. */
    const { w, dom } = await build(status({
      venue_books: true, booked_slot_count: 1 }));
    check('the panel is not rendered at all',
          !w.document.getElementById('holdMgmtPanel'),
          (w.document.getElementById('holdMgmtPanel') || {}).textContent);
    dom.window.close();
  }
  {
    // Take away `venue_books`: there the hold really is shutting slot 1.
    const { w, dom } = await build(status({
      venue_books: false, booked_slot_count: 1 }));
    const panel = w.document.getElementById('holdMgmtPanel');
    check('a NORMAL venue keeps it on the same night', !!panel);
    check('and is told the date is shut while it is held',
          /no artist can book/i.test((panel && panel.textContent) || ''),
          (panel && panel.textContent || '').slice(0, 300));
    /* The branch this replaced said "nothing here needs doing" here,
       which was false: slot 2 being booked does nothing for slot 1,
       which `book_gig` / `book_slot` are still 403ing. */
    check('and NOT that nothing needs doing',
          !/nothing here needs doing/i.test((panel && panel.textContent) || ''),
          (panel && panel.textContent || '').slice(0, 300));
    dom.window.close();
  }
  {
    // Take away the booking: the hand-booked night keeps its quiet panel.
    const { w, dom } = await build(status({
      venue_books: true, booked_slot_count: 0, booked_slots: [] }));
    const panel = w.document.getElementById('holdMgmtPanel');
    const body = (panel && panel.textContent) || '';
    check('an empty hand-booked night keeps its panel', !!panel);
    check('and says nothing is waiting on them',
          /nothing is waiting on you/i.test(body), body.slice(0, 300));
    check('and never demands action', !/action needed/i.test(body),
          body.slice(0, 160));
    /* jsdom re-serializes an inline style, so the colour comes back as
       `rgba(245, 158, 11, 0.06)` WITH spaces. A comma-packed regex never
       matches it, and `!/245,158,11/` therefore passed on an amber panel
       as happily as on a quiet one -- a check that could not fail. Both
       halves are asserted, so neither can pass by accident. */
    const AMBER = /245,\s*158,\s*11/;
    const SLATE = /148,\s*163,\s*184/;
    check('it drops the amber alert styling',
          !AMBER.test((panel && panel.getAttribute('style')) || ''),
          panel && panel.getAttribute('style'));
    check('and takes the quiet one instead',
          SLATE.test((panel && panel.getAttribute('style')) || ''),
          panel && panel.getAttribute('style'));
    check('both actions are still offered, just not demanded',
          !!w.document.getElementById('holdResolveOpenBtn')
          && !!w.document.getElementById('holdResolveCancelBtn'));
    dom.window.close();
  }
  {
    // Take away `exhausted`: an ACTIVE hold has offers out to show.
    const { w, dom } = await build(status({
      venue_books: true, booked_slot_count: 1, hold_status: 'active' }));
    check('an ACTIVE hold still renders on a booked hand-booked night',
          !!w.document.getElementById('holdMgmtPanel'));
    dom.window.close();
  }
  {
    // And an empty night at a NORMAL venue keeps the notice styling.
    const { w, dom } = await build(status({
      venue_books: false, booked_slot_count: 0, booked_slots: [] }));
    const panel = w.document.getElementById('holdMgmtPanel');
    check('an empty normal night keeps the notice styling',
          /245,\s*158,\s*11/.test(panel.getAttribute('style') || ''),
          panel.getAttribute('style'));
    dom.window.close();
  }

  console.log('\n--- the destructive button tells the truth ---');
  {
    // A booked slot survives, so only the empty row goes.
    const { w, dom, confirms } = await build(status({ booked_slot_count: 1 }));
    const del = w.document.getElementById('holdResolveCancelBtn');
    check('it is named for what it does', /^Delete Empty Slot$/.test(txt(del)),
          JSON.stringify(txt(del)));
    check('its hover text says the gig stays',
          /gig stays on your calendar/i.test(ttl(del)), ttl(del));
    check('and that it cannot be undone',
          /cannot be undone/i.test(ttl(del)), ttl(del));
    press(w, del);
    await new Promise(r => setTimeout(r, 20));
    check('the dialog says DELETE, not cancel-in-place',
          /DELETES/.test(confirms[0].body), confirms[0].body);
    check('and never claims the rows stay on the gig',
          !/rows themselves stay/i.test(confirms[0].body)
          && !/non-bookable/i.test(confirms[0].body), confirms[0].body);
    check('and says the booked slot survives',
          /booked slot stays/i.test(confirms[0].body), confirms[0].body);
    dom.window.close();
  }

  {
    // Nothing booked -- the whole gig goes. This is the common exhausted
    // shape and the one the old dialog was most wrong about.
    const { w, dom, confirms } = await build(status({
      booked_slot_count: 0, booked_slots: [],
      open_slot_count: 2,
      open_slots: [
        { slot_number: 1, start_time: '19:00', end_time: '21:00', status: 'open' },
        { slot_number: 2, start_time: '21:00', end_time: '23:00', status: 'open' }] }));
    const del = w.document.getElementById('holdResolveCancelBtn');
    check('its hover text warns the whole gig goes',
          /WHOLE GIG|whole gig/.test(ttl(del)) || /removes the whole gig/i.test(ttl(del)),
          ttl(del));
    press(w, del);
    await new Promise(r => setTimeout(r, 20));
    check('the dialog TITLE says a gig is being deleted',
          /delete this gig/i.test(confirms[0].title),
          JSON.stringify(confirms[0].title));
    check('the body says the whole gig is removed',
          /whole gig is removed/i.test(confirms[0].body), confirms[0].body);
    check('and the confirm button says Delete Gig',
          confirms[0].opts.confirmLabel === 'Delete Gig',
          JSON.stringify(confirms[0].opts.confirmLabel));
    check('it is still styled as destructive',
          confirms[0].opts.confirmStyle === 'danger',
          JSON.stringify(confirms[0].opts.confirmStyle));
    dom.window.close();
  }

  // ---------------------------------------------------------------
  console.log('\n--- the success message reads the field the server sends ---');
  {
    const { w, dom, successes } = await build(status({ booked_slot_count: 1 }));
    press(w, w.document.getElementById('holdResolveCancelBtn'));
    await new Promise(r => setTimeout(r, 30));
    check('it prefers the server\'s own sentence',
          successes.length === 1 && successes[0].msg === 'server said so',
          JSON.stringify(successes));
    dom.window.close();
  }
  {
    /* `cancelled_count` is not a field this endpoint returns, so the old
       message always fell through its `|| 'the'` arm AND always lost the
       singular/plural test. Drop the server's message to reach the
       local fallback and check it reads `deleted_count`. */
    const dom = new JSDOM(
      '<!doctype html><html><body><div id="gigModal">'
      + '<section class="modal-section"></section></div></body></html>',
      { url: 'http://localhost/app/venue-create-gigs.html?venue_id=21',
        runScripts: 'outside-only', pretendToBeVisual: true });
    const w = dom.window;
    const successes = [];
    w.showConfirm = (t, b, yes) => { yes(); };
    w.showSuccessModal = (title, msg) => { successes.push({ title, msg }); };
    w.scrollTo = () => {};
    w.fetch = (url, init) => {
      if (String(url).indexOf('/hold-status') >= 0) {
        return Promise.resolve({ ok: true, status: 200,
          json: () => Promise.resolve(status({ booked_slot_count: 1 })) });
      }
      return Promise.resolve({ ok: true, status: 200,
        json: () => Promise.resolve({ ok: true, deleted_count: 1,
                                      gig_deleted: false }) });
    };
    w.eval(SRC);
    await w._renderHoldMgmtPanel(780);
    await new Promise(r => setTimeout(r, 20));
    press(w, w.document.getElementById('holdResolveCancelBtn'));
    await new Promise(r => setTimeout(r, 30));
    check('the fallback counts with deleted_count, singular',
          successes.length === 1 && /Deleted 1 empty slot;/.test(successes[0].msg),
          JSON.stringify(successes));
    check('and does not say the rows stay in a cancelled state',
          successes.length === 1 && !/cancelled state/i.test(successes[0].msg),
          JSON.stringify(successes));
    dom.window.close();
  }
  {
    // gig_deleted must change the heading, not just the body.
    const dom = new JSDOM(
      '<!doctype html><html><body><div id="gigModal">'
      + '<section class="modal-section"></section></div></body></html>',
      { url: 'http://localhost/app/venue-create-gigs.html?venue_id=21',
        runScripts: 'outside-only', pretendToBeVisual: true });
    const w = dom.window;
    const successes = [];
    w.showConfirm = (t, b, yes) => { yes(); };
    w.showSuccessModal = (title, msg) => { successes.push({ title, msg }); };
    w.scrollTo = () => {};
    w.fetch = (url) => {
      if (String(url).indexOf('/hold-status') >= 0) {
        return Promise.resolve({ ok: true, status: 200,
          json: () => Promise.resolve(status({ booked_slot_count: 0,
                                               booked_slots: [] })) });
      }
      return Promise.resolve({ ok: true, status: 200,
        json: () => Promise.resolve({ ok: true, deleted_count: 1,
                                      gig_deleted: true }) });
    };
    w.eval(SRC);
    await w._renderHoldMgmtPanel(780);
    await new Promise(r => setTimeout(r, 20));
    press(w, w.document.getElementById('holdResolveCancelBtn'));
    await new Promise(r => setTimeout(r, 30));
    check('a deleted gig says so in the heading',
          successes.length === 1 && successes[0].title === 'Gig deleted',
          JSON.stringify(successes));
    dom.window.close();
  }

  // ---------------------------------------------------------------
  console.log('\n--- every button in the panel has hover text ---');
  {
    const { w, dom } = await build(status({
      venue_books: true, booked_slot_count: 0, booked_slots: [] }));
    const btns = Array.from(
      w.document.querySelectorAll('#holdMgmtPanel button'));
    check('there are buttons to check', btns.length >= 2, String(btns.length));
    const bare = btns.filter(b => !(b.getAttribute('title') || '').trim());
    check('none of them is missing a title', bare.length === 0,
          bare.map(txt).join(' | '));
    /* Title Case: every word of a button label starts upper-case, bar the
       small words a title legitimately lower-cases. The owner's ask was
       "First Capitalize the words in these buttons". */
    const SMALL = new Set(['to', 'a', 'the', 'of', 'and', 'or', 'for', 'on', 'in']);
    const bad = [];
    btns.forEach(b => {
      const label = txt(b).replace(/^[+•\s]+/, '');
      label.split(/[\s–—]+/).forEach((word, i) => {
        const w0 = word.replace(/[^A-Za-z-]/g, '');
        if (!w0) return;
        if (i > 0 && SMALL.has(w0.toLowerCase())) return;
        if (w0[0] !== w0[0].toUpperCase()) bad.push(txt(b) + ' -> ' + word);
      });
    });
    check('and every label is Title Case', bad.length === 0, bad.join(' | '));
    dom.window.close();
  }

  // ---------------------------------------------------------------
  console.log('\n--- the active state carries the same mode split ---');
  {
    const { w, dom, confirms } = await build(status({
      venue_books: true, hold_status: 'active',
      current_offer: { artist_name: 'Someone', hours_remaining: 10 },
      waitlist: [{ artist_id: 9, artist_name: 'Someone', state: 'offered' }] }));
    const rel = w.document.getElementById('holdReleaseBtn');
    check('the release button drops the open-to-all promise',
          rel && !/open to all/i.test(txt(rel)), JSON.stringify(txt(rel)));
    check('and its hover says the date does NOT open to others',
          /does NOT open/i.test(ttl(rel)), ttl(rel));
    press(w, rel);
    await new Promise(r => setTimeout(r, 20));
    check('its dialog says so too',
          confirms.length === 1 && /does NOT open to/i.test(confirms[0].body),
          JSON.stringify(confirms.map(c => c.body)));
    dom.window.close();
  }
  {
    const { w, dom } = await build(status({
      venue_books: false, hold_status: 'active',
      current_offer: { artist_name: 'Someone', hours_remaining: 10 },
      waitlist: [{ artist_id: 9, artist_name: 'Someone', state: 'offered' }] }));
    const rel = w.document.getElementById('holdReleaseBtn');
    check('a normal venue keeps the open-to-all release',
          rel && /Open to All/.test(txt(rel)), JSON.stringify(txt(rel)));
    dom.window.close();
  }

  /* A crashing suite exits 0 and reads as green to a grep-based sweep,
     and a `const` reached before its declaration has killed one of these
     mid-run before. The count is what makes that visible. */
  const EXPECTED = 55;
  if (checks < EXPECTED) {
    console.log('\nFAIL only ' + checks + ' checks ran, expected at least '
                + EXPECTED + ' -- the suite died part way through');
    failures++;
  }
  console.log(failures ? '\n' + failures + ' FAILING' : '\nall ok (' + checks + ' checks)');
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.log('THREW: ' + (e && e.stack || e)); process.exit(1); });
