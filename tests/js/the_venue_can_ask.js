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

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
process.on('exit', () => {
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
  return Array.from(panel(w).querySelectorAll('button'))
    .find(b => /you have not heard from/.test(b.textContent));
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
    check('and it counts the acts it could ask',
          toggle(w) && /the 2 you have not heard from/.test(toggle(w).textContent),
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
          (txt.match(/No reply yet/g) || []).length === 1, txt.slice(-500));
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

  // ── a draft offers neither button ─────────────────────────────────────
  // Both doors refuse a draft with the same sentence, because an artist
  // cannot SEE an unpublished date: Ask would mail a link that 404s and
  // Offer Slot would hand them an offer for a gig that exists for nobody.
  // The server has said so since the Ask shipped; this is the screen
  // stopping two clicks that both come back 409.
  {
    const w = build();
    await mount(w, 980, [], [waiting(1)], null, true);
    openChase(w);
    check('a draft offers no Ask and no Offer Slot',
          askButtons(w).length === 0
          && !/Offer Slot/.test(panel(w).textContent),
          panel(w).textContent.slice(-300));
    check('and says what to do about it',
          /Publish to ask/.test(panel(w).textContent),
          panel(w).textContent.slice(-300));
    check('the chase list itself still renders, which is the reason to publish',
          /Waiting 1/.test(panel(w).textContent),
          panel(w).textContent.slice(-300));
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
          !/Publish to ask/.test(panel(w).textContent));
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
