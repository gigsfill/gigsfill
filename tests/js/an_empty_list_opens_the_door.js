/**
 * An empty list opens the dialog, it does not refuse it.
 *
 * 2026-11-24, the owner, testing the act with no contacts: *"clicking
 * Email My List, popup shows Not Right Now / Nobody to send to. Add
 * contacts, or everyone on your list has unsubscribed ... should show the
 * email section we already have from showcase, where can this fan email
 * list be curated?"*
 *
 * `check_allowed` is right -- a send to nobody must not go. What was
 * wrong is WHERE that answer was given: `blast-preview` returned it as
 * `blocked`, and the dialog treated every `blocked` the same way, so an
 * act with nobody on its list -- which is every act, before its first
 * send -- got a refusal telling it to add contacts, with the paste box
 * that adds them sitting behind the refusal.
 *
 * Two blocks, two behaviors, and the distinction is the whole fix:
 *
 *   - an EMPTY LIST is fixable in the dialog, so the dialog opens;
 *   - a RATE LIMIT is not (nothing typed in there makes the clock run
 *     faster), so that one still stops at the door.
 *
 * The server decides which is which (`blocked_fixable`) rather than the
 * frontend re-deriving it from `recipients === 0`, so the branch cannot
 * drift from the branch that produced the message.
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

const NEW1 = { id: 21, email: 'three@example.com', name: 'Three' };
const NEW2 = { id: 22, email: 'four@example.com', name: '' };

const EMPTY_LIST = 'Nobody to send to. Add contacts, or everyone on your '
                 + 'list has unsubscribed.';
const RATE = "You sent one a moment ago. Give it 10 minutes.";

/* The real module, in a page that provides what its header says it needs.
 *
 * `page` matters: the dialog is shared by the calendar's gig modal and
 * artist-showcases.html, and the pointer to "My Email List" must not be
 * offered to somebody already standing on that page. */
async function open(opts) {
  opts = opts || {};
  const page = opts.page || 'artist-book-gigs.html';
  const dom = new JSDOM(
    '<!doctype html><html><body><div id="host"></div></body></html>',
    { url: 'https://gigsfill.com/app/' + page,
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  const calls = { posted: [], blasted: [] };
  let people = opts.people || [];
  let total = opts.total === undefined ? people.length : opts.total;

  w.apiGetSafe = async (url) => {
    if (url.indexOf('/blast-preview') !== -1) {
      /* The server's own two fields, exactly as blast_preview builds
         them: `blocked` is check_allowed's string, `blocked_fixable` is
         true only for the empty-list one. */
      const blocked = opts.blocked !== undefined
        ? opts.blocked
        : (people.length ? null : EMPTY_LIST);
      return {
        recipients: people.length, contacts: people, total_contacts: total,
        default_subject: 'Come see us', last_subject: '', last_message: '',
        last_recipient_ids: null,
        blocked: blocked,
        blocked_fixable: !!blocked && blocked === EMPTY_LIST,
      };
    }
    return {};
  };
  w.apiPostSafe = async (url, body) => {
    if (url === '/api/artist/contacts') {
      calls.posted.push(body);
      people = people.concat([NEW1, NEW2]);
      total = people.length;
      return { added: 2, updated: 0, restored: 0, duplicates: 0,
               skipped: [], over_cap: 0, ids: [NEW1.id, NEW2.id] };
    }
    if (url.indexOf('/blast') !== -1) {
      calls.blasted.push(body);
      return { sent: people.length, recipients: people.length, failed: 0 };
    }
    return {};
  };

  const btns = [];
  w.showStyledModal = (title, html, buttons, _o) => {
    calls.opened = title;
    w.document.getElementById('host').innerHTML = html;
    buttons.forEach((b) => {
      const el = w.document.createElement('button');
      el.textContent = b.text;
      if (b.id) el.id = b.id;
      if (b.onClick) el.onclick = b.onClick;
      w.document.getElementById('host').appendChild(el);
      btns.push({ def: b, el: el });
    });
  };
  w.showErrorModal = (t, m) => { calls.error = [t, m]; };
  w.showSuccessModal = (t, m) => { calls.success = [t, m]; };
  w.closeAllModals = () => { calls.closed = true; };

  w.eval(SRC);
  await w.GfShowcase.emailList(77, (out) => { calls.done = out; });
  for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
  return { w, calls, btns };
}

const $ = (w, id) => w.document.getElementById(id);
const body = (w) => w.document.getElementById('host').innerHTML;
const send = (btns) => btns.find((b) => b.el.id === 'gfsc-sendbtn');

async function click(w, id) {
  $(w, id).dispatchEvent(new w.Event('click', { bubbles: true }));
  for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0));
}

(async () => {
  console.log('\n-- an empty list opens the dialog --');
  {
    const { w, calls } = await open();
    check('no refusal modal', !calls.error, JSON.stringify(calls.error));
    check('the dialog opened', calls.opened === 'Email My List',
          String(calls.opened));
    check('the paste box is there', !!$(w, 'gfsc-add-emails'));
    check('and it is already open, not collapsed',
          $(w, 'gfsc-add-body').style.display !== 'none',
          JSON.stringify($(w, 'gfsc-add-body').style.display));
    check('the toggle says Hide, not Add',
          /Hide/.test($(w, 'gfsc-add-open').textContent),
          $(w, 'gfsc-add-open').textContent);
  }

  console.log('\n-- it says the list is empty, and where the list lives --');
  {
    const { w } = await open();
    const note = $(w, 'gfsc-nolist');
    check('there is a notice', !!note);
    check('it says nobody is on the list yet',
          /Nobody on your list yet/.test(note ? note.textContent : ''),
          note && note.textContent);
    check('it names My Email List',
          /My Email List/.test(note ? note.textContent : ''),
          note && note.textContent);
    check('and links to that panel',
          /artist-showcases\.html#contactsPanel/.test(body(w)));
  }

  console.log('\n-- on the Showcases page it does not point at itself --');
  {
    const { w } = await open({ page: 'artist-showcases.html' });
    const note = $(w, 'gfsc-nolist');
    check('the notice is still shown',
          !!note && /Nobody on your list yet/.test(note.textContent));
    check('but offers no link to the page already open',
          !/artist-showcases\.html#contactsPanel/.test(body(w)),
          body(w).slice(0, 400));
  }

  console.log('\n-- a list of unsubscribers is not an empty list --');
  {
    /* `total_contacts` 3, `recipients` 0: the artist HAS a list and every
       address on it has opted out or bounced. Telling them "nobody on
       your list yet" would be telling them something they know is
       untrue. */
    const { w } = await open({ people: [], total: 3 });
    const note = $(w, 'gfsc-nolist');
    check('it does not claim the list is empty',
          !/Nobody on your list yet/.test(note ? note.textContent : ''),
          note && note.textContent);
    check('it says none of them can be emailed',
          /Nobody on your list can be emailed/.test(note ? note.textContent : ''),
          note && note.textContent);
    check('and counts them', /All 3 addresses/.test(note ? note.textContent : ''),
          note && note.textContent);
  }

  console.log('\n-- send is dead until somebody is on the list --');
  {
    const { w, calls, btns } = await open();
    const s = send(btns);
    check('the send button is disabled', s.el.disabled === true);
    check('and reads Send To 0', /Send To 0/.test(s.el.textContent),
          s.el.textContent);
    $(w, 'gfsc-add-emails').value = 'three@example.com, four@example.com';
    await click(w, 'gfsc-add-save');
    check('it saved them', calls.posted.length === 1);
    check('the send button comes back to life', s.el.disabled === false);
    check('and reads Send To 2', /Send To 2/.test(s.el.textContent),
          s.el.textContent);
  }

  console.log('\n-- the notice stops claiming an empty list once it is not --');
  {
    const { w } = await open();
    $(w, 'gfsc-add-emails').value = 'three@example.com';
    await click(w, 'gfsc-add-save');
    const note = $(w, 'gfsc-nolist');
    check('the stale claim is gone',
          !/Nobody on your list yet/.test(note ? note.textContent : ''),
          note && note.textContent);
    check('replaced by the line the dialog would have opened with',
          /This goes to the people you pick below/.test(note ? note.textContent : ''),
          note && note.textContent);
    check('and the two new people are in the picker',
          w.document.querySelectorAll('.gfsc-cb').length === 2,
          String(w.document.querySelectorAll('.gfsc-cb').length));
  }

  console.log('\n-- then it actually sends --');
  {
    const { w, calls, btns } = await open();
    $(w, 'gfsc-add-emails').value = 'three@example.com, four@example.com';
    await click(w, 'gfsc-add-save');
    $(w, 'gfsc-blast').value = 'Come down Friday.';
    await send(btns).def.onClick();
    for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
    check('one blast went', calls.blasted.length === 1,
          JSON.stringify(calls.blasted));
    check('it named nobody, so the server mails whoever is mailable',
          calls.blasted.length === 1 &&
          !('contact_ids' in calls.blasted[0]),
          JSON.stringify(calls.blasted));
    check('and it said so', !!calls.success, JSON.stringify(calls.success));
  }

  console.log('\n-- a rate limit still stops at the door --');
  {
    const { w, calls } = await open({ blocked: RATE });
    check('it refused', !!calls.error, JSON.stringify(calls.error));
    check('under the old heading',
          (calls.error || [])[0] === 'Not Right Now',
          JSON.stringify(calls.error));
    check('quoting the server, not a paraphrase',
          (calls.error || [])[1] === RATE, JSON.stringify(calls.error));
    check('and no dialog opened', !calls.opened, String(calls.opened));
    check('so there is no paste box', !$(w, 'gfsc-add-emails'));
  }

  console.log('\n-- the positive control: a list that works is untouched --');
  {
    const { w, calls, btns } = await open({
      people: [{ id: 11, email: 'one@example.com', name: 'One' }] });
    check('no refusal', !calls.error);
    check('no empty-list notice', !$(w, 'gfsc-nolist'));
    check('the add box is collapsed again',
          $(w, 'gfsc-add-body').style.display === 'none',
          JSON.stringify($(w, 'gfsc-add-body').style.display));
    check('the toggle offers to add',
          /Add people to my list/.test($(w, 'gfsc-add-open').textContent),
          $(w, 'gfsc-add-open').textContent);
    check('send is live', send(btns).el.disabled === false);
    check('and the opening line is the normal one',
          /This goes to the people you pick below/.test(body(w)));
  }
})();
