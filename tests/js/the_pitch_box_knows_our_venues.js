/* The venue-name box on the showcase pitch, against our own venues.
 *
 * 2026-12-01, the owner: *"when the artist starts typing a venue name, we
 * need to auto fill venue names based on our database if it exists.
 * Hopefully the artist doesn't send this email out unless the venue has
 * signed up. Maybe we can have a check for this so the button is not active
 * until the venue actually signs up"*.
 *
 * Suggestions yes; the gate deliberately not. `venue_pitch.py` opens by
 * explaining this email exists FOR venues that have never heard of GigsFill,
 * so a send blocked until the venue joins would switch it off for every
 * venue it was written for. The real hazard it points at is cold-pitching a
 * room that is ALREADY a member, so a match warns and offers the in-platform
 * route, and Send stays live -- a name can belong to a different room in
 * another town.
 *
 * Run: node tests/js/the_pitch_box_knows_our_venues.js   (needs jsdom)
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const SRC = path.resolve(__dirname, '../../app/static/js/showcase-actions.js');

let failed = 0;
const ok = (name, cond, extra) => {
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  — ' + extra));
};
process.on('exit', () => {
  if (failed) { console.log('\n' + failed + ' FAILED'); process.exitCode = 1; }
});

const VENUES = [
  { id: 21, venue_name: 'The Aztec Shawnee Theater', city: 'Shawnee', state: 'KS' },
  { id: 19, venue_name: 'Wolfe Canyon Taphouse', city: 'Ventura', state: 'CA' },
];

function boot(answer) {
  const dom = new JSDOM(
    `<!doctype html><html><body>
       <div class="gfsc-f" style="position:relative;">
         <input id="gfsc-vname" type="text">
         <div id="gfsc-vname-dd" style="display:none;"></div>
         <div id="gfsc-vname-note" style="display:none;"></div>
       </div>
       <!-- The address box, which the lookup RELABELS (never fills) when a
            member is matched, so it has to be here or syncSendMode bails. -->
       <div class="gfsc-f">
         <label>Venue Booking Email <span class="gfsc-req">*</span></label>
         <input id="gfsc-vemail" type="email">
       </div>
     </body></html>`,
    { url: 'https://gigsfill.com/app/artist-showcases.html',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  w.asked = [];
  w.fetch = async (url) => {
    w.asked.push(String(url));
    return { ok: true, json: async () => answer(String(url)) };
  };
  // The real module, evaluated whole. Its IIFE exports what the page uses;
  // the lookup is reached through the export below.
  w.eval(fs.readFileSync(SRC, 'utf8'));
  return w;
}

const byName = (url) => {
  const m = /q=([^&]*)/.exec(url);
  const q = decodeURIComponent((m && m[1]) || '').toLowerCase();
  return VENUES.filter(v => v.venue_name.toLowerCase().includes(q));
};

const dd = (w) => w.document.getElementById('gfsc-vname-dd');
const note = (w) => w.document.getElementById('gfsc-vname-note');
const type = (w, text) => {
  const i = w.document.getElementById('gfsc-vname');
  i.value = text;
  i.dispatchEvent(new w.Event('input'));
};
const wait = (ms) => new Promise(r => setTimeout(r, ms));

(async () => {
  console.log('\n— the module exposes the lookup —');
  let w = boot(byName);
  ok('wireVenueNameLookup is reachable',
     typeof w.gfShowcaseWireVenueLookup === 'function',
     'the test cannot drive it otherwise');
  if (typeof w.gfShowcaseWireVenueLookup !== 'function') return;

  console.log('\n— typing a partial name —');
  w.gfShowcaseWireVenueLookup('gfsc-vname');
  type(w, 'az');
  await wait(400);
  ok('it asked our own venue search',
     w.asked.some(u => u.indexOf('/api/venues/public?q=') === 0),
     w.asked.join(' | '));
  ok('a suggestion is offered', dd(w).style.display === 'block',
     'display=' + dd(w).style.display);
  ok('and it names the venue', dd(w).innerHTML.indexOf('Aztec') > -1);
  ok('marked as being on GigsFill',
     dd(w).innerHTML.indexOf('on GigsFill') > -1);

  console.log('\n— one character is not a search —');
  w = boot(byName);
  w.gfShowcaseWireVenueLookup('gfsc-vname');
  type(w, 'a');
  await wait(400);
  ok('nothing is fetched for a single character', w.asked.length === 0,
     w.asked.join(' | '));

  console.log('\n— picking a suggestion —');
  w = boot(byName);
  let picked = 0;
  w.gfShowcaseWireVenueLookup('gfsc-vname', () => { picked++; });
  type(w, 'wolfe');
  await wait(400);
  const cell = dd(w).querySelector('[data-i]');
  ok('there is a row to click', !!cell);
  cell.dispatchEvent(new w.MouseEvent('mousedown', { bubbles: true }));
  ok('the box is filled with the venue name',
     w.document.getElementById('gfsc-vname').value === 'Wolfe Canyon Taphouse',
     w.document.getElementById('gfsc-vname').value);
  ok('the dropdown closes', dd(w).style.display === 'none');
  ok('the message redraw was told', picked === 1, 'picked=' + picked);

  console.log('\n— the warning, which is the point —');
  ok('a notice is shown', note(w).style.display !== 'none');
  ok('it says the venue is on GigsFill',
     note(w).innerHTML.indexOf('is on GigsFill') > -1);
  ok('and says the ask goes INSIDE GigsFill, which is the new path',
     /inside/i.test(note(w).innerHTML)
     && note(w).innerHTML.indexOf('Approve button') > -1,
     'the note no longer says which of the two paths will happen');
  ok('and that no address is needed',
     note(w).innerHTML.indexOf('no email address is needed') > -1);
  ok('it names the town, so a same-named room elsewhere is tellable',
     note(w).innerHTML.indexOf('Ventura') > -1);
  ok('it links to their page',
     note(w).innerHTML.indexOf('/venues/19') > -1,
     note(w).innerHTML.slice(0, 120));
  ok('and it does NOT say sending is blocked',
     !/cannot send|not allowed|disabled|cannot be sent/i.test(note(w).innerHTML),
     'the pitch exists for venues that have NOT signed up');
  ok('the address field is relabelled, not filled',
     w.document.getElementById('gfsc-vemail').value === ''
     && /not needed/i.test(
          w.document.querySelector('#gfsc-vemail').parentNode
           .querySelector('label').innerHTML),
     'an artist must never be handed a venue person\'s address');

  console.log('\n— an exact typed match warns without a dropdown —');
  w = boot(byName);
  w.gfShowcaseWireVenueLookup('gfsc-vname');
  type(w, 'The Aztec Shawnee Theater');
  await wait(400);
  ok('the notice appears', note(w).style.display !== 'none');
  ok('and the dropdown stays shut, there being nothing to choose',
     dd(w).style.display === 'none');

  console.log('\n— a venue we have never heard of —');
  w = boot(() => []);
  w.gfShowcaseWireVenueLookup('gfsc-vname');
  type(w, 'The Mint');
  await wait(400);
  ok('no suggestion', dd(w).style.display === 'none');
  ok('no warning', note(w).style.display === 'none',
     'the ordinary case: a cold pitch to a room not on the platform');

  console.log('\n— typing on past a match clears the warning —');
  w = boot(byName);
  w.gfShowcaseWireVenueLookup('gfsc-vname');
  type(w, 'The Aztec Shawnee Theater');
  await wait(400);
  ok('warned first', note(w).style.display !== 'none');
  type(w, 'The Aztec Shawnee Theater Annex');
  ok('the warning goes the moment the name changes',
     note(w).style.display === 'none',
     'a stale warning about a different room is worse than none');

  if (!failed) console.log('\nall ok');
})();
