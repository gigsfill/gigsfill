/**
 * A stranger replying to a showcase from the artist's public calendar.
 *
 * 2026-11-21, the owner: *"artist public calendar, show if a gig is a
 * showcase, now it just says TBD. use same gig bubble styling. when
 * hovered or clicked on, show whocount tally, on gig modal allow random
 * people to enter name email and choose yes/maybe/no"*.
 *
 * The functions are sliced out of the real app/static/js/artist-profile-v2.js
 * and run in jsdom, the way every test of that module works -- the page
 * itself needs an artist, a fetch stack and a modal to boot.
 *
 * There is no layout engine here (the standing note in CLAUDE.md), so
 * nothing below says anything about how the form LOOKS. What a
 * text-and-event test settles is the part that would break silently:
 *
 *   • the hover text carries the count, and names HEADS rather than
 *     replies -- a yes from somebody bringing three is four people in the
 *     room, and the room is what the number is about
 *   • all three answers are reachable, because a `no` is the difference
 *     between "nobody answered" and "they answered and cannot come"
 *   • the request goes to the gig-scoped public door, which is what files
 *     the reply as a walk-up
 *   • the tally repaints from the SERVER's answer, not from a local guess,
 *     because changing a previous reply moves a count without adding to it
 *   • an email is required, and a refusal leaves the buttons usable
 *   • nothing is offered on an ordinary booking or a confirmed showcase
 *
 * Run: node tests/js/showcase_rsvp_on_the_public_profile.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/artist-profile-v2.js'), 'utf8');
const HTML = fs.readFileSync(path.join(ROOT, 'app/artist-profile.html'), 'utf8');

/* The REAL shared party-size list, put on the window the module reads it
   from. The form falls back to a single "1" option when it is absent, so a
   harness that left it out would have been testing the fallback -- and it
   was, until this was added: the two party-size assertions failed the
   moment the form started using `window.gfPartyOptions`. That is the
   page's own risk too, which `test_both_pages_load_the_party_list` pins. */
const PARTY = require(path.join(ROOT, 'app/static/js/gf-party-size.js'));

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
process.on('exit', () => {
  if (failures) { console.log('\n' + failures + ' FAILED'); process.exitCode = 1; }
  else console.log('\nALL PASS');
});

/* Sliced to the function's own braces, not a fixed window: a comment added
   above a checked line has silently pushed it out of a fixed slice three
   times in this repo. */
function slice(name) {
  let at = SRC.indexOf('function ' + name + '(');
  if (at < 0) at = SRC.indexOf('window.' + name + ' = async function');
  if (at < 0) at = SRC.indexOf('window.' + name + ' = function');
  if (at < 0) throw new Error('not found: ' + name);
  if (SRC.slice(at - 6, at) === 'async ') at -= 6;
  let i = SRC.indexOf('{', at), depth = 0;
  for (let j = i; j < SRC.length; j++) {
    if (SRC[j] === '{') depth++;
    else if (SRC[j] === '}') { depth--; if (!depth) return SRC.slice(at, j + 1); }
  }
  throw new Error('unbalanced: ' + name);
}

function build(opts) {
  opts = opts || {};
  const dom = new JSDOM('<!doctype html><html><body><div id="day"></div></body></html>',
                        { pretendToBeVisual: true });
  const w = dom.window;
  const posts = [];
  w.fetch = async (url, init) => {
    posts.push({ url: String(url), body: JSON.parse(init.body) });
    const a = opts.answer || {
      ok: true,
      body: { ok: true, showcase: { tally: {
        yes: { replies: 3, heads: 7 }, maybe: { replies: 1, heads: 1 },
        no: { replies: 0, heads: 0 }, total_replies: 4 } } },
    };
    return { ok: a.ok, status: a.status || (a.ok ? 200 : 400),
             json: async () => a.body };
  };
  w.gfPartyOptions = PARTY.options;
  w.gfPartySizes = PARTY.sizes;

  const sb = {
    document: w.document, window: w, console: console, fetch: w.fetch,
    artistId: 1,
    $: (id) => w.document.getElementById(id),
    esc: (x) => String(x == null ? '' : x)
          .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
          .replace(/"/g, '&quot;'),
    isGathering: (g) => !!g && !!g.showcase_status && g.showcase_status !== 'confirmed',
    calLabel: (g, n) => String(n || ''),
  };
  const names = Object.keys(sb);
  const body = slice('showcaseCount') + ';\n' + slice('calLabelExt') + ';\n'
             + slice('calTitleExt') + ';\n' + slice('showcaseBlock') + ';\n'
             + slice('v2ShowcaseReply') + ';\n'
             + 'return {count: showcaseCount, title: calTitleExt, '
             + 'block: showcaseBlock, reply: window.v2ShowcaseReply};';
  // eslint-disable-next-line no-new-func
  const api = new Function(...names, body)(...names.map(n => sb[n]));
  return { w, doc: w.document, api, posts };
}

const GATHERING = {
  _gathering: true, _extId: 7,
  _scYesReplies: 2, _scYesHeads: 5, _scMaybe: 1, _scTotal: 3,
  _scDeadline: '2026-11-18',
};

(async () => {
  // ── the hover text ─────────────────────────────────────────────────────
  {
    const { api } = build();
    const t = api.count({ showcase_yes_heads: 5, showcase_yes_replies: 2,
                          showcase_maybe_replies: 1 });
    check('the count names people in the room, not replies',
          /5 people coming/.test(t), t);
    check('and still says how many replies that came from',
          /\(2 replies\)/.test(t), t);
    check('maybes are named separately, not folded in',
          /1 maybe/.test(t), t);

    check('one head from one reply does not repeat itself',
          api.count({ showcase_yes_heads: 1, showcase_yes_replies: 1 })
            === '1 person coming',
          api.count({ showcase_yes_heads: 1, showcase_yes_replies: 1 }));
    check('nothing yet says so rather than showing a zero',
          /no replies yet/.test(api.count({})), api.count({}));

    const title = api.title({ showcase_status: 'gathering', venue_city: 'Ventura',
                              showcase_yes_heads: 5, showcase_yes_replies: 2 });
    check('the bubble tooltip carries SHOWCASE and the count',
          /SHOWCASE/.test(title) && /5 people coming/.test(title), title);
    check('and tells the visitor the day is clickable',
          /Click the day to reply/.test(title), title);
    check('a confirmed showcase gets the ordinary label with no count',
          !/people coming/.test(
            api.title({ showcase_status: 'confirmed', venue_name: 'The Mint' })),
          api.title({ showcase_status: 'confirmed', venue_name: 'The Mint' }));
  }

  // ── nothing is offered where it would be wrong ────────────────────────
  {
    const { api } = build();
    check('an ordinary booking gets no reply form',
          api.block({ _gathering: false, _extId: 4 }) === '',
          api.block({ _gathering: false, _extId: 4 }));
    check('and neither does a confirmed showcase, which is just a gig',
          api.block({ _gathering: false, _extId: 7, _scYesHeads: 9 }) === '');
  }

  // ── the form ──────────────────────────────────────────────────────────
  {
    const { doc, api } = build();
    doc.getElementById('day').innerHTML = api.block(GATHERING);
    const box = doc.getElementById('scR7');
    check('a gathering showcase gets the block', !!box);
    check('it shows the tally',
          /5 people coming/.test(box.querySelector('.v2-sc-tally').textContent),
          box.querySelector('.v2-sc-tally').textContent);
    check('it says why replying matters',
          /gets it booked/i.test(box.querySelector('.v2-sc-ask').textContent),
          box.querySelector('.v2-sc-ask').textContent);
    check('there is a name field and an email field',
          !!doc.getElementById('scR7n') && !!doc.getElementById('scR7e'));
    check('the email field is typed as an email',
          doc.getElementById('scR7e').getAttribute('type') === 'email');
    const labels = [...box.querySelectorAll('button')].map(b => b.textContent.trim());
    check('all three answers are offered', labels.length === 3, labels.join(' | '));
    check("including a can't-make-it, which is real information",
          /Can't make it/.test(labels.join(' ')), labels.join(' | '));
    /* 2026-11-22, the owner: *"instead of one to whatever do it like we
       did on the other page"*. The hand-made list here stopped at "5+ of
       us" and -- worse -- gave that option the VALUE 6, so a visitor
       bringing eight was recorded as six. */
    const sel = doc.getElementById('scR7p');
    check('the party picker offers the shared list, not a short hand-made one',
          !!sel && sel.options.length === PARTY.sizes.length,
          sel ? sel.options.length + ' options' : 'no select');
    check('reaching the server\'s own cap',
          !!sel && Number(sel.options[sel.options.length - 1].value) === PARTY.max,
          sel ? sel.options[sel.options.length - 1].value : '');
    check('with a + on the last one, because it is a ceiling not a count',
          !!sel && /\+$/.test(sel.options[sel.options.length - 1].textContent),
          sel ? sel.options[sel.options.length - 1].textContent : '');
    check('every option worth its own value: nine is reachable as eight or ten',
          !!sel && [...sel.options].some(o => Number(o.value) === 8)
                && [...sel.options].some(o => Number(o.value) === 10));
    check('and the question is asked in words, not left to a bare dropdown',
          /How many of you/.test(box.textContent), box.textContent.slice(0, 200));
  }

  // ── replying ──────────────────────────────────────────────────────────
  {
    const { doc, api, posts } = build();
    doc.getElementById('day').innerHTML = api.block(GATHERING);
    doc.getElementById('scR7e').value = 'stranger@example.com';
    doc.getElementById('scR7n').value = 'A Stranger';
    doc.getElementById('scR7p').value = '8';
    await api.reply(7, 'yes');

    check('it posts once', posts.length === 1, JSON.stringify(posts));
    check('to the gig-scoped public door, which is what files it as a walk-up',
          posts[0].url === '/api/public/artists/1/gigs/7/rsvp', posts[0].url);
    check('carrying the email, the name, the answer and the party size',
          posts[0].body.email === 'stranger@example.com'
          && posts[0].body.name === 'A Stranger'
          && posts[0].body.answer === 'yes'
          && posts[0].body.party_size === 8,
          JSON.stringify(posts[0].body));
    check('and does NOT claim a source, which is the server\'s to decide',
          posts[0].body.source === undefined, JSON.stringify(posts[0].body));

    const box = doc.getElementById('scR7');
    check('the tally repaints from the server, not from a local guess',
          /7 people coming/.test(box.querySelector('.v2-sc-tally').textContent),
          box.querySelector('.v2-sc-tally').textContent);
    check('the form is put away once answered',
          box.querySelector('.v2-sc-form').style.display === 'none');
    check('and the visitor is told what happens next',
          /email you when there is a room/.test(
            doc.getElementById('scR7m').textContent),
          doc.getElementById('scR7m').textContent);
  }

  // ── a no, and a maybe, each get their own acknowledgement ─────────────
  for (const [ans, want] of [['no', /letting them know/],
                             ['maybe', /Noted as a maybe/]]) {
    const { doc, api, posts } = build();
    doc.getElementById('day').innerHTML = api.block(GATHERING);
    doc.getElementById('scR7e').value = 'x@example.com';
    await api.reply(7, ans);
    check('a ' + ans + ' is sent like any other answer',
          posts.length === 1 && posts[0].body.answer === ans,
          JSON.stringify(posts));
    check('and acknowledged in its own words',
          want.test(doc.getElementById('scR7m').textContent),
          doc.getElementById('scR7m').textContent);
  }

  // ── an email is required ──────────────────────────────────────────────
  {
    const { doc, api, posts } = build();
    doc.getElementById('day').innerHTML = api.block(GATHERING);
    await api.reply(7, 'yes');
    check('no email means nothing is sent', posts.length === 0,
          JSON.stringify(posts));
    check('and the reason is on screen',
          /need an email/.test(doc.getElementById('scR7m').textContent),
          doc.getElementById('scR7m').textContent);
    check('the buttons stay usable',
          [...doc.querySelectorAll('#scR7 button')].every(b => !b.disabled));

    doc.getElementById('scR7e').value = 'not-an-address';
    await api.reply(7, 'yes');
    check('and an address with no @ is caught before the round trip',
          posts.length === 0, JSON.stringify(posts));
  }

  // ── a refusal from the server ─────────────────────────────────────────
  {
    const { doc, api } = build({ answer: { ok: false, status: 404,
      body: { detail: "This date isn't taking replies" } } });
    doc.getElementById('day').innerHTML = api.block(GATHERING);
    doc.getElementById('scR7e').value = 'x@example.com';
    await api.reply(7, 'yes');
    check("the server's own sentence is shown, not a generic one",
          /isn't taking replies/.test(doc.getElementById('scR7m').textContent),
          doc.getElementById('scR7m').textContent);
    check('and the buttons go back to being usable',
          [...doc.querySelectorAll('#scR7 button')].every(b => !b.disabled));
    check('the form is still there to try again',
          doc.querySelector('#scR7 .v2-sc-form').style.display !== 'none');
  }

  // ── the markup carries the styles it needs ────────────────────────────
  {
    // gig-modal.js taught this lesson once already: shared JS whose styles
    // live in one page's <style> renders as default buttons on the other.
    // This block is only on this page, so the check is that the page HAS
    // the rules, not that two pages agree.
    /* A RULE, not a mention. `.v2-sc-form input { ... }` in the media
       query satisfies a bare name match for `.v2-sc-form`, so a check
       that only greps the name passes with the class's own rule deleted --
       which is the whole layout gone. Anchor on the selector being
       followed by `{`. */
    for (const cls of ['v2-sc-rsvp', 'v2-sc-tally', 'v2-sc-form',
                       'v2-sc-btn', 'v2-sc-msg']) {
      check('the page has a rule for .' + cls,
            new RegExp('\\.' + cls + '\\s*\\{').test(HTML), 'no rule');
    }
    check('the form is laid out as a row that can wrap',
          /\.v2-sc-form\s*\{[^}]*display:\s*flex[^}]*flex-wrap:\s*wrap/
            .test(HTML));
    check('and stacks the form to one column on a phone',
          /max-width:\s*520px/.test(HTML));
  }
})();
