/**
 * The Invite Artists starting note says what will actually happen to the
 * act reading it.
 *
 * 2026-11-24, the owner, as The Aztec Shawnee Theater -- a `venue_books`
 * room -- goes out to the acts it already books: the prefilled note said
 * *"auto-book the dates that work for you"*, and auto-booking is the one
 * thing that does not happen there. The acts fill in availability and the
 * venue curates. His replacement wording is pinned below.
 *
 * The part worth a runtime test rather than a grep: the dialog is
 * MULTI-VENUE. It lists every venue the account controls, ticked, and
 * sends ONE note covering all of them -- and the founder's own account
 * holds two `artist_books` venues and one `venue_books` one, so the
 * DEFAULT state of that dialog spans both processes and neither sentence
 * about who books is true of the whole send. A source grep sees three
 * string constants and cannot tell which one reaches the box.
 *
 * Driven against the real app/static/js/user-dropdown.js in jsdom.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/user-dropdown.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) { console.log('  ok   ' + name); }
  else { failures++; console.log('  FAIL ' + name + (extra ? '  -- ' + extra : '')); }
}
/* A crash must never be able to print ALL PASS. */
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
  if (failures) {
    console.log('\n' + failures + ' FAILED');
    process.exitCode = 1;
  } else { console.log('\nALL PASS'); }
});

const HAND = { id: 21, venue_name: 'The Aztec Shawnee Theater', name: 'The Aztec Shawnee Theater',
               city: 'Shawnee', state: 'KS', venue_books: true };
const OPEN1 = { id: 19, venue_name: 'Wolfe Canyon Taphouse', name: 'Wolfe Canyon Taphouse',
                city: 'Westlake Village', state: 'CA', venue_books: false };
const OPEN2 = { id: 1, venue_name: 'Venue Demo', name: 'Venue Demo',
                city: 'Los Angeles', state: 'CA', venue_books: false };

async function open(venues, opts) {
  opts = opts || {};
  const dom = new JSDOM(
    '<!doctype html><html><head></head><body>' +
    '<div class="header-actions"></div></body></html>',
    { url: 'https://gigsfill.com/app/venue-create-gigs.html?venue_id=21',
      runScripts: 'outside-only' });
  const w = dom.window;
  w.fetch = async (url) => {
    if (String(url).indexOf('/api/my/venues') === 0) {
      if (opts.venuesFail) return { ok: false, json: async () => ({}) };
      return { ok: true, json: async () => venues };
    }
    if (String(url).indexOf('/api/me') === 0) {
      return { ok: true, json: async () => ({ id: 1, first_name: 'Jo', is_admin: 'false' }) };
    }
    return { ok: true, json: async () => ({}) };
  };
  w.eval(SRC);
  w.injectGlobalModals();
  w.openInviteArtistsModal();
  /* let the venue fetch and its .then chain settle */
  for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 0));
  return w;
}

const box = (w) => w.document.getElementById('invMessage').value;
const hint = (w) => {
  const el = w.document.getElementById('invNoteModeHint');
  return { shown: el && el.style.display !== 'none', text: (el && el.textContent) || '' };
};
const rows = (w) =>
  Array.from(w.document.querySelectorAll('#invVenuesList label')).map((l) => l.textContent);
function untick(w, id) {
  const cb = w.document.querySelector('#invVenuesList input.inv-venue-cb[value="' + id + '"]');
  cb.checked = false;
  w._updateInviteVenueCount();
}

(async () => {
  console.log('\n-- a hand-booking venue does not promise auto-booking --');
  {
    const w = await open([HAND]);
    const t = box(w);
    check('the box is filled', t.length > 60, JSON.stringify(t.slice(0, 40)));
    check('it does not say auto-book', t.indexOf('auto-book') === -1, t);
    check('it says fill in your availability',
          t.indexOf('fill in your availability') !== -1, t);
    check('it says the venue curates the calendar',
          /curate the calendar/.test(t), t);
    check('it keeps the "if any" the owner wrote',
          t.indexOf('what dates you are playing, if any') !== -1, t);
    check('it still names support', t.indexOf('GigsFill support') !== -1, t);
    check('no mixed-selection line for one process', !hint(w).shown, hint(w).text);
  }

  console.log('\n-- an artist-books venue keeps the 11-16 wording --');
  {
    const w = await open([OPEN1, OPEN2]);
    const t = box(w);
    check('it says auto-book', t.indexOf('auto-book') !== -1, t);
    check('it does not talk about curating',
          t.indexOf('curate') === -1, t);
    check('it still names support', t.indexOf('GigsFill support') !== -1, t);
    check('no mixed-selection line', !hint(w).shown);
  }

  console.log('\n-- both processes in one send: claim neither --');
  {
    const w = await open([OPEN1, HAND, OPEN2]);
    const t = box(w);
    check('the box is filled', t.length > 60);
    check('it does not promise auto-booking', t.indexOf('auto-book') === -1, t);
    check('nor does it promise curation', t.indexOf('curate') === -1, t);
    check('it still says what changes',
          /see all of our open dates/.test(t), t);
    check('it still names support', t.indexOf('GigsFill support') !== -1, t);
    check('and the dialog says why it is vague', hint(w).shown, hint(w).text);
    check('the line names both processes',
          /artists book themselves/.test(hint(w).text)
          && /curate/.test(hint(w).text), hint(w).text);
  }

  console.log('\n-- the note follows the ticks, not the account --');
  {
    const w = await open([OPEN1, HAND, OPEN2]);
    check('starts mixed', box(w).indexOf('auto-book') === -1);
    untick(w, 21);
    check('unticking the hand-booked venue restores auto-book',
          box(w).indexOf('auto-book') !== -1, box(w));
    check('and the mixed line goes away', !hint(w).shown, hint(w).text);
  }
  {
    const w = await open([OPEN1, HAND]);
    untick(w, 19);
    const t = box(w);
    check('unticking the open venue leaves only curation wording',
          t.indexOf('auto-book') === -1 && /curate the calendar/.test(t), t);
  }
  {
    /* Nothing ticked says nothing about process, and must not blank the
       box -- Send already refuses an empty selection. */
    const w = await open([OPEN1, HAND]);
    untick(w, 19);
    /* Snapshot AFTER the first untick: that one legitimately rewrote the
       note. The claim is only about the tick that empties the list. */
    const before = box(w);
    untick(w, 21);
    check('unticking everything leaves the words alone',
          box(w) === before && before.length > 60, box(w));
  }

  console.log('\n-- words the venue typed are never overwritten --');
  {
    const w = await open([OPEN1, HAND]);
    w.document.getElementById('invMessage').value = 'Guys, come play our room.';
    untick(w, 21);
    check('a ticked change does not eat an edit',
          box(w) === 'Guys, come play our room.', box(w));
  }

  console.log('\n-- each row says which process it runs --');
  {
    const w = await open([OPEN1, HAND]);
    const r = rows(w);
    check('two rows', r.length === 2, String(r.length));
    const aztec = r.find((x) => /Aztec/.test(x)) || '';
    const wolfe = r.find((x) => /Wolfe/.test(x)) || '';
    check('the hand-booking room says you curate', /you curate/.test(aztec), aztec);
    check('the open room says artists book', /artists book/.test(wolfe), wolfe);
    check('and they are not both labelled the same',
          /you curate/.test(aztec) && !/you curate/.test(wolfe), wolfe);
  }

  console.log('\n-- a failed venue load still leaves something to send --');
  {
    const w = await open([], { venuesFail: true });
    const t = box(w);
    check('the box is not empty', t.length > 60, JSON.stringify(t));
    check('and it claims no process', t.indexOf('auto-book') === -1
          && t.indexOf('curate') === -1, t);
  }

  console.log('\n-- positive control: the picker is really being asked --');
  {
    const w = await open([HAND]);
    const hand = box(w);
    const w2 = await open([OPEN1]);
    check('the two processes get different notes', hand !== box(w2));
  }
})();
