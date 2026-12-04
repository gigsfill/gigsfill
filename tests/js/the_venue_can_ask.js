/**
 * The chase list's Ask button: one act, one night, one email.
 *
 * 2026-11-21, the second of the three Phase 4 pieces. `awaiting_reply`
 * answers who has not replied; this is the asking. Driven in jsdom against
 * the real app/static/js/gig-modal.js, entered through the same
 * `_gmMountVenueRoster` the venue edit form calls, so the renderer and the
 * handler under test are the ones that ship.
 *
 * No layout engine here, so nothing below says anything about how the
 * button LOOKS (the standing note in CLAUDE.md). What a text-and-event
 * test can settle is the part that would break silently:
 *
 *   • the block renders when the roster is EMPTY -- which is the night the
 *     venue most needs it, and the early return used to skip it outright
 *   • Ask is offered only where the server said a nudge would work, so the
 *     venue is never handed a click that answers 429
 *   • the click posts the right thing to the right place, once
 *   • a refusal shows the server's own sentence and leaves the button
 *     usable, because most refusals are things the venue can fix
 *
 * Run: node tests/js/the_venue_can_ask.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'app/static/js/gig-modal.js'), 'utf8');
/* The shared row rules, loaded the way the page loads them -- a real
 * <script> before the module under test. Both surfaces now ASK this file
 * which control a row gets (`gf-lineup-row.js`, 2026-11-22) and throw
 * rather than degrade if it is missing, so a harness without it is
 * testing a page that cannot exist. */
const ROWSRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/gf-lineup-row.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
/* A crash must not be able to print ALL PASS.
   2026-11-22: a circular `JSON.stringify` in a check's `extra` argument
   threw after every assertion had passed, so `failures` was 0 and this
   handler cheerfully printed ALL PASS -- then node exited 1. The suite
   caught it (it reads the exit code) but a human reading the output would
   have been told the opposite of the truth. Same lesson as the mutation
   harness that reported CAUGHT for a test file that did not exist. */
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
  else console.log('\nALL PASS');
});

function waiting(i, over) {
  return Object.assign({
    artist_id: 400 + i, artist_name: 'Waiting ' + i,
    artist_type: 'Live Band', band_formats: 'Full Band',
    repertoire: 'Covers', styles: 'Rock', tribute_to: '',
    city: 'Shawnee', state: 'OK',
    matches_a_slot: true, can_nudge: true, nudged_at: null,
    matching_slots: [{ slot_id: 9701, slot_number: 1,
                       start_time: '19:00', end_time: '22:00' }],
  }, over || {});
}

function build() {
  const dom = new JSDOM('<!doctype html><html><body><div id="box"></div></body></html>', {
    url: 'http://localhost/app/venue-create-gigs.html?venue_id=20',
    runScripts: 'outside-only', pretendToBeVisual: true,
  });
  const w = dom.window;
  w.fetch = async () => ({ ok: false });
  dom.window.eval(ROWSRC);
  dom.window.eval(SRC);
  return w;
}

/* The mount GETs; the Ask button POSTs. One stub answers both, and records
   the POSTs so the click can be inspected. */
async function mount(w, gigId, roster, awaitingList, postAnswer, isDraft) {
  w.__posts = [];
  w.fetch = async (url, opts) => {
    if (opts && opts.method === 'POST') {
      w.__posts.push({ url: String(url), body: JSON.parse(opts.body) });
      const a = postAnswer || { ok: true, body: { ok: true, artist_name: 'Waiting 1', cooldown_hours: 48 } };
      return { ok: a.ok, status: a.status || (a.ok ? 200 : 409),
               json: async () => a.body };
    }
    return {
      ok: true,
      json: async () => ({
        gig_id: gigId, venue_id: 20, venue_books: true, is_draft: !!isDraft,
        responded: roster.length,
        picked: roster.filter(r => r.picked).length,
        roster: roster, awaiting: awaitingList,
      }),
    };
  };
  await w._gmMountVenueRoster(w.document.getElementById('box'), gigId, 20);
}

function panel(w) { return w.document.getElementById('gmRosterPanel'); }
function toggle(w) {
  /* Case-insensitive: this is a LOCATOR, not an assertion about the
     label, and pinning the case made four unrelated checks fail on a
     Title Case pass that changed nothing they are about (2026-12-04,
     the owner asked for the label capitalized). */
  return Array.from(panel(w).querySelectorAll('button'))
    .find(b => /you (have not heard from|could ask)/i.test(b.textContent));
}
function askButtons(w) {
  return Array.from(panel(w).querySelectorAll('button'))
    .filter(b => /^(Ask|Asking|Asked)/.test(b.textContent.trim()));
}
function status(w) {
  const el = w.document.getElementById('gigRosterStatus');
  return el ? el.textContent : '(no status element)';
}

/* jsdom with `runScripts: 'outside-only'` does not run inline `onclick`
   attributes, so a `.click()` here would silently do nothing and every
   assertion after it would pass against an unchanged DOM. Both helpers
   below therefore read the attribute the renderer wrote -- which is the
   wiring worth checking -- and then invoke the real handler with the real
   arguments. `tests/js/venue_roster_cards_and_paging.js` calls
   `_gmRosterMore()` directly for the same reason. */
function openChase(w) { w._gmAwaitingToggle(); }

function askArgs(btn) {
  const m = /_gmNudge\((\d+),\s*(\d+),\s*(\d+),\s*this\)/
    .exec(btn.getAttribute('onclick') || '');
  return m ? m.slice(1, 4).map(Number) : null;
}

async function pressAsk(w, btn) {
  const a = askArgs(btn);
  if (!a) throw new Error('Ask button is not wired to _gmNudge: '
                          + btn.getAttribute('onclick'));
  await w._gmNudge(a[0], a[1], a[2], btn);
  return a;
}

(async () => {
  // ── a night nobody has answered still shows who to ask ────────────────
  // This is the regression: `_availabilityRoster`'s empty-roster return
  // skipped the chase block, so the one night the venue needs the list is
  // the night it got a sentence and nothing else.
  {
    const w = build();
    await mount(w, 971, [], [waiting(1), waiting(2)]);
    check('an empty roster still offers the chase list',
          !!toggle(w), panel(w).textContent.slice(0, 200));
    // "Artist(s)" since 2026-12-04, the owner: *"with these pulldowns
    // add Artist(s) after the number"*. Repointed rather than loosened --
    // the count and the word are both part of what he asked for.
    check('and it counts the acts it could ask',
          toggle(w) && /the 2 artist\(s\) you (have not heard from|could ask)/i
            .test(toggle(w).textContent),
          toggle(w) && toggle(w).textContent.trim());
    check('the empty state still says nobody has answered',
          /No act has marked itself available/.test(panel(w).textContent));
    check('a status line exists for the Ask to report into',
          !!w.document.getElementById('gigRosterStatus'));
  }

  // ── the block is collapsed; opening it offers Ask ─────────────────────
  {
    const w = build();
    await mount(w, 972, [], [waiting(1, { repertoire: 'Tribute',
                                          tribute_to: 'Petty',
                                          styles: 'Rock,Pop' })]);
    check('the chase list starts collapsed', askButtons(w).length === 0);
    openChase(w);
    check('opening it offers one Ask button per askable act',
          askButtons(w).length === 1, askButtons(w).length + ' found');
    check('the offer button is labelled Offer Slot, not Invite',
          /Offer Slot/.test(panel(w).textContent)
          && !/>Invite</.test(panel(w).innerHTML || ''),
          panel(w).textContent.slice(-200));
    check('the button explains that nothing is held',
          /nothing is booked/i.test(askButtons(w)[0].getAttribute('title') || ''),
          askButtons(w)[0].getAttribute('title'));
    /* Lineup -> Repertoire -> Styles, the same four axes in the same order
       as the roster row eight lines up the panel. The chase row omitted
       Repertoire, so one act read differently in the two halves of one
       screen -- and a Tribute act lost the only field that says who it is
       a tribute to. */
    check('the chase row names all four axes, in the usual order',
          /Live Band · Full Band · Tribute \(Petty\) · Rock, Pop/
            .test(panel(w).textContent.replace(/\s+/g, ' ')),
          panel(w).textContent.replace(/\s+/g, ' ').slice(-300));
  }

  // ── Ask is offered only where the server said it would work ───────────
  {
    const w = build();
    await mount(w, 973, [], [
      waiting(1),                                              // askable
      waiting(2, { can_nudge: false, nudged_at: '2026-11-21 10:00:00' }),
      waiting(3, { matches_a_slot: false, can_nudge: false }),
      // A server that refused for a reason that is NOT the cooldown. The
      // row must not claim the act was asked -- `nudged_at` is the only
      // thing that says that, and a screen that infers it from a refused
      // button tells the venue it chased somebody it never contacted.
      waiting(4, { can_nudge: false, nudged_at: null }),
    ]);
    openChase(w);
    const txt = panel(w).textContent;
    check('only the askable act gets a button',
          askButtons(w).length === 1, askButtons(w).length + ' buttons');
    check('an act already asked says so instead',
          (txt.match(/Asked/g) || []).length === 1, txt.slice(-500));
    check('an act that fits nothing says that instead',
          /Does not fit this night/.test(txt), txt.slice(-500));
    check('an act refused for some other reason is not called Asked',
          (txt.match(/No Reply Yet/g) || []).length === 1, txt.slice(-500));
  }

  // ── an act nobody has asked yet, with no can_nudge in the payload ─────
  // A cached page talking to an older API. The honest degradation is to
  // offer the button and let the server's sentence carry the cooldown.
  {
    const w = build();
    await mount(w, 974, [], [waiting(1, { can_nudge: undefined })]);
    openChase(w);
    check('an older payload still offers the button rather than hiding it',
          askButtons(w).length === 1, askButtons(w).length + '');
    check('and does not claim it was already asked',
          !/Asked/.test(panel(w).textContent), panel(w).textContent.slice(-300))
  }

  // ── the click ─────────────────────────────────────────────────────────
  {
    const w = build();
    await mount(w, 975, [], [waiting(1)]);
    openChase(w);
    const btn = askButtons(w)[0];
    const wired = askArgs(btn);
    check('the button is wired with the venue, the night and the act',
          wired && wired[0] === 20 && wired[1] === 975 && wired[2] === 401,
          JSON.stringify(wired));
    await pressAsk(w, btn);
    check('clicking posts exactly once', w.__posts.length === 1,
          JSON.stringify(w.__posts));
    check('to the venue it belongs to',
          w.__posts[0].url === '/api/venues/20/lineup/nudge',
          w.__posts[0].url);
    check('naming the night and the act',
          w.__posts[0].body.gig_id === 975 && w.__posts[0].body.artist_id === 401,
          JSON.stringify(w.__posts[0].body));
    check('the button then says Asked and refuses a second click',
          btn.textContent.trim() === 'Asked' && btn.disabled === true,
          btn.textContent + ' disabled=' + btn.disabled);
    check('and the venue is told where the act will see it',
          /Activity Center/.test(status(w)), status(w));
  }

  // ── a refusal shows the server's sentence, button still usable ────────
  {
    const w = build();
    await mount(w, 976, [], [waiting(1)],
                { ok: false, status: 409,
                  body: { detail: 'This date is still a draft, so the act '
                                + 'cannot see it yet.' } });
    openChase(w);
    const btn = askButtons(w)[0];
    await pressAsk(w, btn);
    check('the refusal is the server\'s own sentence, not a generic one',
          /still a draft/.test(status(w)), status(w));
    check('and the button is usable again, because that is fixable',
          btn.disabled === false && btn.textContent.trim() === 'Ask',
          btn.textContent + ' disabled=' + btn.disabled);
  }

  // ── a cooldown refusal, same shape ────────────────────────────────────
  {
    const w = build();
    await mount(w, 977, [], [waiting(1)],
                { ok: false, status: 429,
                  body: { detail: 'You asked them about this date in the '
                                + 'last 48 hours.' } });
    openChase(w);
    await pressAsk(w, askButtons(w)[0]);
    check('a cooldown reads as "you already asked", not as a failure',
          /last 48 hours/.test(status(w)), status(w));
  }

  // ── the answer survives a re-render of the panel ──────────────────────
  {
    const w = build();
    await mount(w, 978, [], [waiting(1), waiting(2)]);
    openChase(w);
    await pressAsk(w, askButtons(w)[0]);
    // Collapsing and re-opening re-renders from the same payload, which
    // still says `can_nudge: true` -- the page has not re-fetched. Without
    // the local record the button would come back offering a click the
    // server now refuses.
    openChase(w);
    openChase(w);
    /* `closest('div')` is the Invite/Ask wrapper now that the row carries
       both buttons, so walk out to the act's own card -- the bordered box
       that holds the name. */
    const card = (b) => b.closest('div[style*="border-radius:7px"]')
                     || b.parentNode.parentNode;
    check('a re-render keeps saying Asked for the act just asked',
          askButtons(w).length === 1
          && /Waiting 2/.test(card(askButtons(w)[0]).textContent),
          askButtons(w).map(b => card(b).textContent.trim()).join(' | '));
  }

  // ── the Offer Slot confirmation ───────────────────────────────────────
  // 2026-11-22, the owner: *"Offer Test Artist NewLive Band \u00b7 Solo,
  // Duo, Tr this slot? ... this modal sucks. make it look like all other
  // modals on site ... and the text sucks and showing info not needed."*
  //
  // Two faults. The name was scraped from the DOM
  // (`btn.closest('div').parentNode.textContent`) and swept up the row's
  // axes line with it. And it used `window.confirm`, the browser's own
  // dialog, while every other confirmation on the site goes through
  // `gf-modals`.
  {
    const w = build();
    await mount(w, 984, [], [waiting(1)]);
    openChase(w);
    const btn = [...panel(w).querySelectorAll('button')]
      .find(b => /Offer Slot/.test(b.textContent));
    check('the Offer Slot button exists', !!btn);

    const onclick = btn.getAttribute('onclick') || '';
    check('the act name is passed to the handler, not scraped from the row',
          /_gmInvite\(\d+,\d+,\d+,[^,]+,this,'Waiting 1'/.test(onclick),
          onclick);
    check('and the slot is named without its parentheses',
          /,'Slot 1, 7:00 PM'\)/.test(onclick), onclick);

    // Drive it with the site's modal present.
    let asked = null;
    w.showConfirm = (title, message, onConfirm, onCancel, opts) => {
      asked = { title, message, opts };
      onConfirm();                      // the venue says yes
    };
    let confirmed = false;
    w.confirm = () => { confirmed = true; return false; };
    await w._gmInvite(20, 984, 401, 9701, btn, 'Waiting 1', 'Slot 1, 7:00 PM');

    check('it uses the site modal, not the browser dialog',
          !!asked && confirmed === false, JSON.stringify(asked));
    check('the title names the act and nothing else',
          asked.title === 'Offer this slot to Waiting 1?', asked.title);
    check('the act type and line-up are NOT in the text',
          !/Live Band/.test(asked.message) && !/Solo/.test(asked.message),
          asked.message);
    check('it names the slot being offered',
          /Slot 1, 7:00 PM/.test(asked.message), asked.message);
    check('and says the one thing the venue has to weigh',
          /books them/.test(asked.message) && /no un-send/.test(asked.message),
          asked.message);
    check('the buttons are labelled for the action',
          asked.opts.confirmLabel === 'Send Offer'
          && asked.opts.cancelLabel === 'Not Yet',
          JSON.stringify(asked.opts));
    check('and it is toned as a warning, like the other commit-shaped ones',
          asked.opts.tone === 'warning', JSON.stringify(asked.opts));
    check('saying yes sends it', w.__posts.length === 1,
          JSON.stringify(w.__posts));
  }

  // ── saying no sends nothing ───────────────────────────────────────────
  {
    const w = build();
    await mount(w, 985, [], [waiting(1)]);
    openChase(w);
    const btn = [...panel(w).querySelectorAll('button')]
      .find(b => /Offer Slot/.test(b.textContent));
    w.showConfirm = () => {};           // the venue never confirms
    await w._gmInvite(20, 985, 401, 9701, btn, 'Waiting 1', 'Slot 1');
    check('nothing is sent until the venue confirms', w.__posts.length === 0,
          JSON.stringify(w.__posts));
    check('and the button is still usable', btn.disabled === false);
  }

  // ── a quote in an act's name cannot break the attribute ───────────────
  {
    const w = build();
    await mount(w, 986, [], [waiting(1, { artist_name: "O'Malley \"The\" Band" })]);
    openChase(w);
    const btn = [...panel(w).querySelectorAll('button')]
      .find(b => /Offer Slot/.test(b.textContent));
    check('a name with quotes still produces a working button', !!btn,
          'the onclick attribute was broken by the name');
    /* EXECUTE the attribute, do not just read it. jsdom does not run
       inline handlers and calling `_gmInvite` directly skips the very
       thing under test -- an unescaped apostrophe would end the JS string
       early and break the button in a real browser while every
       direct-call assertion still passed. (It did: the no-op-escaper
       mutant survived until this check ran the attribute.) */
    const src = btn.getAttribute('onclick') || '';
    let got = null;
    const run = new Function('window', 'return function () { ' + src + ' };');
    run({ _gmInvite: function () { got = [...arguments]; } })();
    /* Not `JSON.stringify(got)`: argument 5 is the handler's `this`,
       which in a function built from an attribute is the global object --
       circular, so stringifying it throws. And the `extra` argument is
       evaluated EAGERLY, so it threw even while the check passed. */
    check('the onclick attribute parses and carries the name whole',
          !!got && got[5] === "O'Malley \"The\" Band",
          got ? String(got[5]) : 'the handler was never called');

    let asked = null;
    w.showConfirm = (t) => { asked = t; };
    await w._gmInvite(20, 986, 401, 9701, btn, "O'Malley \"The\" Band", 'Slot 1');
    check('and the name reaches the dialog intact',
          /O'Malley/.test(asked || ''), asked);
  }

  // ── a draft gets NO chase list at all ─────────────────────────────────
  // Both doors refuse a draft, because an artist cannot SEE an
  // unpublished date: Ask would mail a link that 404s and Offer Slot
  // would hand them an offer for a gig that exists for nobody.
  //
  // THE WHOLE PANEL IS GONE for a draft as of 2026-12-04, in two steps
  // the same day. First the chase list went, because it rendered a
  // `Publish To Ask` chip where each Ask button goes -- the owner:
  // *"they can't ask anyone since it's a draft gig, so this option
  // should go away."* Then the panel around it went too: *"remove the
  // button 'Search For New Artists', and remove the 'Available For This
  // Date' section at the top, again, nobody sees this gig so there won't
  // be any artists listed anyway ... i like that the Draft gig is
  // basically worthless."*
  //
  // So `_availabilityRoster` returns '' and `#gmRosterPanel` does not
  // exist. That is what crashed this block when the second step landed:
  // every assertion here dereferenced `panel(w)`, which is now null.
  // Worth keeping as a note -- the suite reported "CRASHED after 0
  // recorded failures" rather than a failed check, and a crash that
  // exits non-zero is the only reason it was not read as a pass.
  {
    const w = build();
    await mount(w, 980, [], [waiting(1)], null, true);
    check('a draft gets no availability panel at all', !panel(w),
          'nobody can be available on an unpublished date, so the '
          + 'heading, its empty-state sentence and the search button were '
          + 'all about a list that cannot exist');
    check('so there is no Ask, no Offer Slot and no chase disclosure',
          !panel(w), 'all three live inside that panel');
    /* The modal is not EMPTY -- editing the night and publishing it are
       what a draft's modal is for, and both controls are elsewhere in
       it. Checked on the page rather than in this fragment, since
       `#publishGigBtn` is static markup. */
    const pageSrc = fs.readFileSync(
      path.join(ROOT, 'app/venue-create-gigs.html'), 'utf8');
    check('and the modal still has its Publish This Gig button',
          /id="publishGigBtn"/.test(pageSrc));
  }

  // ── a published gig is unaffected ─────────────────────────────────────
  {
    const w = build();
    await mount(w, 981, [], [waiting(1)], null, false);
    openChase(w);
    check('a published date still offers both',
          askButtons(w).length === 1
          && /Offer Slot/.test(panel(w).textContent),
          panel(w).textContent.slice(-300));
    check('and does not tell them to publish',
          !/Publish To Ask/.test(panel(w).textContent));
  }

  // ── an empty chase list SAYS it is empty ──────────────────────────────
  // Returning '' here is why a picked night read as having lost its
  // controls: nothing had been taken away, the one approved preferred act
  // had simply already answered. An empty section that draws nothing is
  // indistinguishable from a broken one.
  {
    const w = build();
    await mount(w, 979, [], []);
    check('no chase list and no buttons when nobody is waiting',
          !toggle(w) && askButtons(w).length === 0);
    check('but it says why, rather than rendering nothing',
          /preferred list/.test(panel(w).textContent),
          panel(w).textContent.slice(-240));
  }

  // ── the two empties are different situations ──────────────────────────
  {
    // Somebody answered, so there is nothing left to chase.
    const w = build();
    await mount(w, 982, [{
      waitlist_id: 1, artist_id: 400, artist_name: 'Answered Act',
      artist_type: 'Live Band', band_formats: 'Full Band', styles: 'Rock',
      repertoire: '', tribute_to: '', declared_at: '2026-11-01 10:00:00',
      picked: false, picked_slot_id: null, picked_slot_number: null,
      matching_slots: [{ slot_id: 1, slot_number: 1,
                         start_time: '19:00', end_time: '22:00' }],
    }], []);
    check('with an answer on file it says you have heard from everyone',
          /heard back from everyone/.test(panel(w).textContent),
          panel(w).textContent.slice(-240));
  }
  {
    // Nobody answered AND nobody to chase: the prompt is to approve acts.
    const w = build();
    await mount(w, 983, [], []);
    check('with nothing on file it points at approving artists',
          /Nobody is on your preferred list/.test(panel(w).textContent),
          panel(w).textContent.slice(-240));
  }
})();
