/**
 * The YES screen is the gig form, not a second confirm click.
 *
 * 2026-11-24, the owner: *"venue clicks yes, taken to confirmation page,
 * but i thought we were going to have this let venue input terms, pay,
 * etc? seems like that this just adds steps?"* -- then, choosing the
 * shape: *"have the full gig creation fields here so the venue user
 * fills in pay, can edit the times if they want, choose the lineup they
 * want (present the lineups the artist has only), make this complete so
 * when Yes is clicked, the gig is actually created on the site."*
 *
 * The screen asked nothing and existed only to be clicked through. Now it
 * carries pay, the times (editable), and a line-up chosen from the ones
 * THIS act offers -- offering a venue "Full Band" for a solo act would
 * invent a booking neither of them made.
 *
 * Also here: the way back for a venue whose GigsFill account uses a
 * different address from the one the artist pitched. That venue was sent
 * to signup, where a duplicate email is deliberately refused without
 * confirming it exists -- a dead end with no route to the night.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const PAGE = fs.readFileSync(
  path.join(ROOT, 'app/showcase-reply.html'), 'utf8');

function pageScript() {
  const open = '<script>\n(function () {\n  "use strict";';
  const i = PAGE.indexOf(open);
  if (i < 0) throw new Error('the page script marker moved');
  const j = PAGE.indexOf('</script>', i);
  return PAGE.slice(i + '<script>'.length, j);
}
const SRC = pageScript();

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

const VIEW = {
  artist_name: 'Cannons', artist_id: 7, contact_name: 'Dana',
  venue_name: 'The Mint', date_label: 'Saturday, June 6, 2027',
  time_label: '8 PM – 11 PM', town: 'Ventura, CA',
  yes_count: 14, maybe_count: 3, already: null, already_note: '',
  venue: null,
  date: '2027-06-06', start_time: '20:00', end_time: '23:00',
  artist_type: 'Live Band', lineups: ['Solo', 'Duo'], agreed: null,
};

async function open(opts) {
  opts = opts || {};
  const view = Object.assign({}, VIEW, opts.view || {});
  const html = PAGE.replace(/<script\s+src=[^>]*><\/script>/g, '')
                   .replace(/<script>[\s\S]*?<\/script>/g, '');
  const dom = new JSDOM(html, {
    url: 'https://gigsfill.com/app/showcase-reply.html?t=TOK123'
         + (opts.r ? '&r=' + opts.r : ''),
    runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  const calls = { posts: [] };

  w.fetch = async (url, init) => {
    if (!init) {   // the initial GET of the pitch
      return { ok: true, json: async () => view };
    }
    const body = JSON.parse(init.body);
    calls.posts.push(body);
    if (opts.postRefuses) {
      return { ok: false,
               json: async () => ({ detail: opts.postRefuses }) };
    }
    return { ok: true, json: async () => Object.assign({}, view, {
      already: body.reply,
      already_note: body.note || '',
      next: opts.next === undefined
        ? { kind: 'signup', url: '/app/signup-new.html?role=venue&pitch=TOK123',
            label: 'Set up your venue on GigsFill' }
        : opts.next,
    }) };
  };

  w.eval(SRC);
  for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0));
  return { w, calls };
}

const $ = (w, id) => w.document.getElementById(id);
const body = (w) => w.document.getElementById('prCard').innerHTML;
async function click(w, id) {
  $(w, id).dispatchEvent(new w.Event('click', { bubbles: true }));
  for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 0));
}

(async () => {
  console.log('\n-- the YES screen asks for the gig --');
  {
    const { w } = await open({ r: 'yes' });
    check('there is a pay field', !!$(w, 'prPay'));
    check('and the times, editable', !!$(w, 'prStart') && !!$(w, 'prEnd'));
    check('prefilled with what the act asked for',
          $(w, 'prStart').value === '20:00' && $(w, 'prEnd').value === '23:00',
          $(w, 'prStart').value + '/' + $(w, 'prEnd').value);
    check('and a line-up picker', !!$(w, 'prLineup'));
    check('it still shows the headcount', /14 people have/.test(body(w)));
  }

  console.log('\n-- the lede says what to do --');
  {
    /* 2026-11-24: *"Change 'Fill these in...' to 'Fill in the details
       below'"*. A mutation pass caught that nothing asserted this. */
    const { w } = await open({ r: 'yes' });
    check('it opens with the owner\'s wording',
          /Fill in the details below/.test(body(w)), body(w).slice(0, 180));
    check('and not the old wording', !/Fill these in/.test(body(w)));
  }

  console.log('\n-- the pay is the venue\'s own default, not an invented one --');
  {
    /* *"For Pay, default enter their default pay, right now you have
       suggested text of 350."* Only venues carry a pay on file, so the
       default is the venue's -- and its rate card per line-up when it has
       one. Four mutants survived the first pass here: nothing drove the
       prefill in the browser at all. */
    const { w } = await open({ r: 'yes', view: {
      default_pay: { '': 300, 'Solo': 200, 'Duo': 450 } } });
    check('no invented placeholder',
          !/placeholder="350"/.test(body(w)), body(w).slice(0, 400));
    check('the flat default is filled in', $(w, 'prPay').value === '300',
          $(w, 'prPay').value);
  }

  console.log('\n-- and it follows the line-up the venue picks --');
  {
    const { w } = await open({ r: 'yes', view: {
      default_pay: { '': 300, 'Solo': 200, 'Duo': 450 } } });
    const sel = $(w, 'prLineup');
    sel.value = 'Duo';
    sel.dispatchEvent(new w.Event('change', { bubbles: true }));
    await new Promise((r) => setTimeout(r, 0));
    check('picking Duo shows the Duo rate', $(w, 'prPay').value === '450',
          $(w, 'prPay').value);
    sel.value = 'Solo';
    sel.dispatchEvent(new w.Event('change', { bubbles: true }));
    await new Promise((r) => setTimeout(r, 0));
    check('and Solo shows the Solo rate', $(w, 'prPay').value === '200',
          $(w, 'prPay').value);
  }

  console.log('\n-- once the venue types, we stop rewriting it --');
  {
    const { w } = await open({ r: 'yes', view: {
      default_pay: { '': 300, 'Solo': 200, 'Duo': 450 } } });
    $(w, 'prPay').value = '375';
    $(w, 'prPay').dispatchEvent(new w.Event('input', { bubbles: true }));
    const sel = $(w, 'prLineup');
    sel.value = 'Duo';
    sel.dispatchEvent(new w.Event('change', { bubbles: true }));
    await new Promise((r) => setTimeout(r, 0));
    check('their own figure survives a line-up change',
          $(w, 'prPay').value === '375', $(w, 'prPay').value);
  }

  console.log('\n-- a default of 0 is a figure, not a blank --');
  {
    /* A charity night is an answer. `||` would turn it into "" which
       means "nobody has said" -- a different answer entirely. */
    const { w } = await open({ r: 'yes', view: { default_pay: { '': 0 } } });
    check('0 shows as 0', $(w, 'prPay').value === '0',
          JSON.stringify($(w, 'prPay').value));
  }

  console.log('\n-- a venue with no account gets no figure at all --');
  {
    const { w } = await open({ r: 'yes', view: { default_pay: {} } });
    check('the field is empty', $(w, 'prPay').value === '',
          JSON.stringify($(w, 'prPay').value));
    check('and still no placeholder', !/placeholder="350"/.test(body(w)));
  }

  console.log('\n-- the line-ups are the act\'s own, and nothing else --');
  {
    const { w } = await open({ r: 'yes' });
    const opts = Array.from($(w, 'prLineup').options).map((o) => o.value);
    check('only Solo and Duo are offered',
          JSON.stringify(opts) === JSON.stringify(['', 'Solo', 'Duo']),
          JSON.stringify(opts));
    check('Full Band is not on the list', opts.indexOf('Full Band') === -1);
    check('and it says what the act offers',
          /Cannons offers Solo, Duo/.test(body(w)), body(w).slice(0, 200));
  }

  console.log('\n-- one line-up needs no "no preference" --');
  {
    const { w } = await open({ r: 'yes', view: { lineups: ['Solo'] } });
    const opts = Array.from($(w, 'prLineup').options).map((o) => o.value);
    check('just the one', JSON.stringify(opts) === JSON.stringify(['Solo']),
          JSON.stringify(opts));
  }

  console.log('\n-- an act with no line-ups gets no picker --');
  {
    const { w } = await open({ r: 'yes', view: { lineups: [] } });
    check('no empty select', !$(w, 'prLineup'));
    check('but the pay field is still there', !!$(w, 'prPay'));
  }

  console.log('\n-- a blank pay is refused before anything is sent --');
  {
    const { w, calls } = await open({ r: 'yes' });
    await click(w, 'prGo');
    check('nothing was sent', calls.posts.length === 0,
          JSON.stringify(calls.posts));
    check('and it says what is missing',
          /what the night pays/.test($(w, 'prErr').textContent),
          $(w, 'prErr').textContent);
    check('the form is still there to correct', !!$(w, 'prPay'));
  }

  console.log('\n-- 0 is a real answer, not a blank --');
  {
    const { w, calls } = await open({ r: 'yes' });
    $(w, 'prPay').value = '0';
    await click(w, 'prGo');
    check('it was sent', calls.posts.length === 1, JSON.stringify(calls.posts));
    check('as a zero', String(calls.posts[0].pay) === '0',
          JSON.stringify(calls.posts[0]));
  }

  console.log('\n-- what it posts --');
  {
    const { w, calls } = await open({ r: 'yes' });
    $(w, 'prPay').value = '275';
    $(w, 'prStart').value = '21:30';
    $(w, 'prEnd').value = '23:30';
    $(w, 'prLineup').value = 'Duo';
    await click(w, 'prGo');
    const p = calls.posts[0] || {};
    check('the answer', p.reply === 'yes', JSON.stringify(p));
    check('the pay', String(p.pay) === '275', JSON.stringify(p));
    check('the times', p.start_time === '21:30' && p.end_time === '23:30',
          JSON.stringify(p));
    check('the line-up', p.band_formats === 'Duo', JSON.stringify(p));
  }

  console.log('\n-- a refusal from the server keeps the form --');
  {
    const { w } = await open({ r: 'yes',
                               postRefuses: 'Duo is not a line-up this act offers.' });
    $(w, 'prPay').value = '275';
    await click(w, 'prGo');
    check('the reason is shown in the form',
          /not a line-up this act offers/.test($(w, 'prErr').textContent),
          $(w, 'prErr').textContent);
    check('the pay they typed is still there', $(w, 'prPay').value === '275');
    check('and the button works again', $(w, 'prGo').disabled === false);
  }

  console.log('\n-- a second visit shows the terms back --');
  {
    const { w } = await open({ r: 'yes',
      view: { agreed: { pay: 275, start_time: '21:30', end_time: '23:30',
                        band_formats: 'Duo' } } });
    check('the pay is filled in', $(w, 'prPay').value === '275',
          $(w, 'prPay').value);
    check('the times too', $(w, 'prStart').value === '21:30');
    check('and the line-up is selected', $(w, 'prLineup').value === 'Duo',
          $(w, 'prLineup').value);
  }

  console.log('\n-- a NO carries no terms --');
  {
    const { w, calls } = await open({ r: 'no' });
    check('no pay field on the no screen', !$(w, 'prPay'));
    await click(w, 'prGo');
    const p = calls.posts[0] || {};
    check('it sent a no', p.reply === 'no', JSON.stringify(p));
    check('with no pay key at all', !('pay' in p), JSON.stringify(p));
  }

  console.log('\n-- the already-signed-up way back --');
  {
    const { w } = await open({ r: 'yes' });
    $(w, 'prPay').value = '275';
    await click(w, 'prGo');
    check('the done screen offers a sign-in',
          /Already have a GigsFill venue/.test(body(w)), body(w).slice(0, 600));
    check('and it carries the token through login',
          /index\.html\?redirect=.*pitch%3DTOK123/.test(body(w)) ||
          /index\.html\?redirect=.*pitch.*TOK123/.test(body(w)),
          body(w).match(/href="[^"]*index\.html[^"]*"/) || 'no sign-in href');
    check('it also offers signup',
          /signup-new\.html/.test(body(w)));
    check('and says the terms are waiting on the other side',
          /you will not type them again/.test(body(w)), body(w).slice(0, 900));
  }

  console.log('\n-- a matched venue is sent to its own calendar instead --');
  {
    const { w } = await open({ r: 'yes', next: {
      kind: 'venue', url: '/app/venue-create-gigs.html?venue_id=21&pitch=TOK123',
      label: 'Open The Mint' } });
    $(w, 'prPay').value = '275';
    await click(w, 'prGo');
    check('it links to the calendar',
          /venue-create-gigs\.html\?venue_id=21/.test(body(w)));
    check('and does not also offer a sign-in',
          !/Already have a GigsFill venue/.test(body(w)));
    check('the step says what is already on it',
          /already on it/.test(body(w)), body(w).slice(0, 700));
  }
})();
