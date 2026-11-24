/**
 * "Email My List" can add people to the list without leaving.
 *
 * 2026-11-24, the owner: *"email my list button, need to add that back
 * where user can add emails, keep track, store their contact list etc"*
 *
 * The list was never lost -- `artist_contacts`, the paste box, the search
 * and the pager are all on artist-showcases.html, and the showcase
 * CREATION flow has an "Add New People" box. What had no way to add
 * anybody is the **send** dialog: the one reachable from both pages, and
 * the only one used for the second and third send, which is exactly when
 * an artist has new addresses.
 *
 * The part worth a runtime test is the rule the creation flow learned the
 * hard way: **a pasted address counts as chosen.** In "Choose Who" mode
 * the new ids are not in the picker that was drawn a minute ago, so
 * without ticking them, typing somebody in saves them to the list and
 * then leaves them out of the send -- which looks like it worked.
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

const P1 = { id: 11, email: 'one@example.com', name: 'One' };
const P2 = { id: 12, email: 'two@example.com', name: '' };
const NEW1 = { id: 21, email: 'three@example.com', name: 'Three' };
const NEW2 = { id: 22, email: 'four@example.com', name: '' };

/* The real module, in a page that provides what its header says it needs. */
async function open(opts) {
  opts = opts || {};
  const dom = new JSDOM(
    '<!doctype html><html><body><div id="host"></div></body></html>',
    { url: 'https://gigsfill.com/app/artist-showcases.html',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  const calls = { posted: [], blasted: [], previews: 0 };
  let people = [P1, P2];

  w.apiGetSafe = async (url) => {
    if (url.indexOf('/blast-preview') !== -1) {
      calls.previews++;
      return {
        recipients: people.length, contacts: people,
        default_subject: 'Come see us', last_subject: '', last_message: '',
        last_recipient_ids: opts.lastChosen || null, blocked: null,
      };
    }
    return {};
  };
  w.apiPostSafe = async (url, body) => {
    if (url === '/api/artist/contacts') {
      calls.posted.push(body);
      if (opts.addFails) throw new Error('Nothing pasted');
      people = people.concat([NEW1, NEW2]);
      return { added: 2, updated: 0, restored: 0, duplicates: 0,
               skipped: [], over_cap: 0, ids: [NEW1.id, NEW2.id], total: 4 };
    }
    if (url.indexOf('/blast') !== -1) {
      calls.blasted.push(body);
      return { sent: body.contact_ids ? body.contact_ids.length : people.length,
               recipients: people.length, failed: 0 };
    }
    return {};
  };

  /* A minimal stand-in for gf-modals: it renders the body and the buttons
     into the page, which is all this dialog touches. */
  const btns = [];
  w.showStyledModal = (title, html, buttons, _o) => {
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
  return { w, calls, btns, people: () => people };
}

const $ = (w, id) => w.document.getElementById(id);
const ticked = (w) =>
  Array.from(w.document.querySelectorAll('.gfsc-cb:checked')).map((b) => +b.value).sort();
const rows = (w) => w.document.querySelectorAll('.gfsc-cb').length;

async function click(w, id) {
  $(w, id).dispatchEvent(new w.Event('click', { bubbles: true }));
  for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0));
}
function setMode(w, value) {
  const r = w.document.querySelector('input[name="gfsc-who"][value="' + value + '"]');
  r.checked = true;
  r.dispatchEvent(new w.Event('change', { bubbles: true }));
}

(async () => {
  console.log('\n-- the door is there, and shut --');
  {
    const { w } = await open();
    check('an add control exists', !!$(w, 'gfsc-add-open'));
    check('it starts collapsed', $(w, 'gfsc-add-body').style.display === 'none');
    check('the paste box is in the dialog', !!$(w, 'gfsc-add-emails'));
    await click(w, 'gfsc-add-open');
    check('clicking opens it', $(w, 'gfsc-add-body').style.display !== 'none');
  }

  console.log('\n-- pasting saves to the list straight away --');
  {
    const { w, calls } = await open();
    await click(w, 'gfsc-add-open');
    $(w, 'gfsc-add-emails').value = 'three@example.com, four@example.com';
    await click(w, 'gfsc-add-save');
    check('it posted to the contacts API', calls.posted.length === 1,
          JSON.stringify(calls.posted));
    check('with what was pasted',
          (calls.posted[0] || {}).contacts === 'three@example.com, four@example.com');
    check('it said what happened', /added/.test($(w, 'gfsc-add-msg').textContent),
          $(w, 'gfsc-add-msg').textContent);
    check('the box is cleared', $(w, 'gfsc-add-emails').value === '');
    check('nothing was sent', calls.blasted.length === 0);
  }

  console.log('\n-- the new people appear in the picker --');
  {
    const { w } = await open();
    check('two to start', rows(w) === 2, String(rows(w)));
    await click(w, 'gfsc-add-open');
    $(w, 'gfsc-add-emails').value = 'three@example.com';
    await click(w, 'gfsc-add-save');
    check('four after', rows(w) === 4, String(rows(w)));
    check('the new address is on screen',
          /three@example.com/.test(w.document.getElementById('host').innerHTML));
  }

  console.log('\n-- a pasted address counts as chosen --');
  {
    /* The trap. Choose Who, untick everybody, paste one in: the send must
       carry the pasted person, not an empty list. */
    const { w, calls, btns } = await open();
    setMode(w, 'some');
    await click(w, 'gfsc-pick-none');
    check('nobody ticked', ticked(w).length === 0, JSON.stringify(ticked(w)));
    await click(w, 'gfsc-add-open');
    $(w, 'gfsc-add-emails').value = 'three@example.com, four@example.com';
    await click(w, 'gfsc-add-save');
    check('the pasted people are ticked',
          JSON.stringify(ticked(w)) === JSON.stringify([21, 22]),
          JSON.stringify(ticked(w)));
    check('and still in Choose Who',
          w.document.querySelector('input[name="gfsc-who"]:checked').value === 'some');
    $(w, 'gfsc-blast').value = 'Come down.';
    const send = btns.find((b) => b.el.id === 'gfsc-sendbtn');
    await send.def.onClick();
    for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
    check('the send carries them',
          JSON.stringify((calls.blasted[0] || {}).contact_ids) === JSON.stringify([21, 22]),
          JSON.stringify(calls.blasted));
  }

  console.log('\n-- an earlier choice is not wiped by adding --');
  {
    const { w } = await open({ lastChosen: [12] });
    check('opens on the remembered choice',
          w.document.querySelector('input[name="gfsc-who"]:checked').value === 'some');
    check('with that person ticked', JSON.stringify(ticked(w)) === JSON.stringify([12]),
          JSON.stringify(ticked(w)));
    await click(w, 'gfsc-add-open');
    $(w, 'gfsc-add-emails').value = 'three@example.com';
    await click(w, 'gfsc-add-save');
    check('the old tick survives and the new ones join it',
          JSON.stringify(ticked(w)) === JSON.stringify([12, 21, 22]),
          JSON.stringify(ticked(w)));
  }

  console.log('\n-- Everyone stays Everyone --');
  {
    const { w, calls, btns } = await open();
    check('starts on Everyone',
          w.document.querySelector('input[name="gfsc-who"]:checked').value === 'all');
    await click(w, 'gfsc-add-open');
    $(w, 'gfsc-add-emails').value = 'three@example.com';
    await click(w, 'gfsc-add-save');
    check('still Everyone',
          w.document.querySelector('input[name="gfsc-who"]:checked').value === 'all');
    /* The button is a promise about how many emails one click sends. In
       Everyone mode it reads the mailable count, so a stale count makes
       the button say 2 while the server mails 4. */
    const label = () => btns.find((b) => b.el.id === 'gfsc-sendbtn').el.textContent;
    check('the Send button counts the people just added',
          label() === 'Send To 4', label());
    $(w, 'gfsc-blast').value = 'Come down.';
    const send = btns.find((b) => b.el.id === 'gfsc-sendbtn');
    await send.def.onClick();
    for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
    check('and the send names nobody, so the server mails whoever is mailable',
          !('contact_ids' in (calls.blasted[0] || {})),
          JSON.stringify(calls.blasted));
  }

  console.log('\n-- the half-written message is never touched --');
  {
    const { w } = await open();
    $(w, 'gfsc-blast').value = 'Half a thought';
    await click(w, 'gfsc-add-open');
    $(w, 'gfsc-add-emails').value = 'three@example.com';
    await click(w, 'gfsc-add-save');
    check('the message survives the redraw',
          $(w, 'gfsc-blast').value === 'Half a thought', $(w, 'gfsc-blast').value);
  }

  console.log('\n-- failures say so and send nothing --');
  {
    const { w, calls } = await open({ addFails: true });
    await click(w, 'gfsc-add-open');
    $(w, 'gfsc-add-emails').value = 'nonsense';
    await click(w, 'gfsc-add-save');
    check('it reports the server message',
          /Nothing pasted/.test($(w, 'gfsc-add-msg').textContent),
          $(w, 'gfsc-add-msg').textContent);
    check('the picker is unchanged', rows(w) === 2, String(rows(w)));
    check('nothing was sent', calls.blasted.length === 0);
    check('and the paste is kept so it can be fixed',
          $(w, 'gfsc-add-emails').value === 'nonsense');
  }
  {
    const { w, calls } = await open();
    await click(w, 'gfsc-add-open');
    await click(w, 'gfsc-add-save');
    check('an empty paste asks for one, without a request',
          calls.posted.length === 0 && /first/.test($(w, 'gfsc-add-msg').textContent),
          $(w, 'gfsc-add-msg').textContent);
  }
})();
