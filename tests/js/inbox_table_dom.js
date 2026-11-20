/* The header Messages inbox: one name column, and which way each message
 * went.
 *
 * 2026-11-20, over four messages, the owner looking at the same table:
 *
 *   *"opening message from aztec to test artist new, i still see this:
 *   Nov 20, 26 03:13 PM | The Aztec Shawnee Theater | The Aztec Shawnee
 *   Theater | Direct | Test Message to Test Artist"*
 *
 *   *"not sure what the With column is even??"*
 *
 *   *"maybe remove With column, move other columns to the left, and extend
 *   the Latest Message column width so user can see more of the message"*
 *
 * There were two name columns, From and With. In a two-party thread they
 * say the same thing whenever the OTHER side spoke last -- which is most of
 * the time, because that is when you go looking at your messages. Both were
 * accurate, and together they read as the artist messaging itself.
 *
 * One name column now, holding the party the conversation is with and
 * headed by what that party is -- "Artist" in a venue's inbox, "Venue" in
 * an artist's -- and the direction lives in the preview, which reads
 * "You: ..." on the rows you sent.
 *
 * Driven under jsdom against the real file because every one of those is
 * rendered markup, and a string test on the renderer would have passed
 * through all four of those messages.
 *
 * Run: node tests/js/inbox_table_dom.js   (needs jsdom)
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const SRC = fs.readFileSync(
  path.resolve(__dirname, '../../app/static/js/messages.js'), 'utf8');
/* `esc` is a global that `security.js` installs, and every page carrying
   messages.js loads it. Reproduced here in one line rather than evaluating
   that file, which installs timers and would keep node alive after the
   checks finish. `_msgEsc` in messages.js makes the shared bubble work
   without it either way -- escaping must not depend on load order -- but
   the inbox table itself still renders through the global, so the harness
   provides it the way the page does. */
const ESC = (v) => String(v === null || v === undefined ? '' : v)
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

let failed = 0;
const ok = (name, cond, extra) => {
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});

/* One row per thread, in the shape `GET /api/me/messages` returns -- a
   direct (pre-booking) row has no gig, which is the case all four reports
   were about. */
const DIRECT_FROM_VENUE = {
  id: 3, gig_id: null, is_direct: 1,
  body: 'Test Message to Test Artist New',
  sender_type: 'venue', sender_name: 'The Aztec Shawnee Theater',
  is_read: 0, created_at: '2026-11-20 23:13:38',
  gig_date: null, start_time: null, end_time: null, gig_title: null,
  venue_id: 21, venue_name: 'The Aztec Shawnee Theater',
  artist_id: 38, artist_name: 'Test Artist New',
  unread_count: 1, is_hidden: false,
};
const DIRECT_FROM_ARTIST = Object.assign({}, DIRECT_FROM_VENUE, {
  id: 4, body: 'Message back to Aztec', sender_type: 'artist',
  sender_name: 'Test Artist New', created_at: '2026-11-20 23:14:53',
  unread_count: 0,
});
const GIG_ROW = {
  id: 9, gig_id: 775, body: 'See you Friday', sender_type: 'venue',
  sender_name: 'The Aztec Shawnee Theater', is_read: 1,
  created_at: '2026-11-19 10:00:00', gig_date: '2026-12-05',
  start_time: '20:00', end_time: '23:00', gig_title: 'Friday Night',
  venue_id: 21, venue_name: 'The Aztec Shawnee Theater',
  artist_id: 38, artist_name: 'Test Artist New',
  unread_count: 0, is_hidden: false,
};

function boot(rows, unread) {
  const dom = new JSDOM(
    '<button id="headerMsgBtn" class="btn ghost">Messages' +
    '<span class="msg-unread-badge" style="display:none"></span></button>',
    { url: 'http://x/app/venue-create-gigs.html?venue_id=21',
      runScripts: 'outside-only' });
  const w = dom.window;
  w.calls = [];
  w.fetch = async (url, opts) => {
    w.calls.push({ url: String(url), method: (opts && opts.method) || 'GET' });
    const u = String(url);
    if (u.indexOf('/unread-count') !== -1) {
      return { ok: true, json: async () => ({ unread: unread || 0 }) };
    }
    if (u.indexOf('/api/me/messages') !== -1) {
      return { ok: true, json: async () => rows };
    }
    return { ok: true, json: async () => ({}) };
  };
  w.esc = ESC;
  w.escAttr = ESC;
  w.eval(SRC);
  return w;
}

const settle = () => new Promise(r => setTimeout(r, 30));
const headers = (w) => Array.from(
  w.document.querySelectorAll('#msgInboxTable thead th'))
  .map(th => th.textContent.replace(/[↕▼▲\s]+/g, ' ').trim())
  .filter(t => t.length);
const cells = (w, rowIdx) => Array.from(
  w.document.querySelectorAll('#msgInboxTable tbody tr'))[rowIdx || 0]
  .querySelectorAll('td');
const cellText = (w, rowIdx) => Array.from(cells(w, rowIdx))
  .map(td => td.textContent.replace(/\s+/g, ' ').trim());

(async () => {
  // ── 1. one name column, named for what it holds ────────────────────
  let w = boot([DIRECT_FROM_VENUE]);
  await w.openInboxModal({ side: 'venue', venueId: 21 });
  await settle();

  const hv = headers(w);
  ok('a venue inbox heads its name column "Artist"',
     hv.indexOf('Artist') !== -1, '| ' + hv.join(' | '));
  ok('there is no "With" column', hv.indexOf('With') === -1,
     '| ' + hv.join(' | '));
  ok('and no "From" column either -- it was the duplicate',
     hv.indexOf('From') === -1, '| ' + hv.join(' | '));
  ok('four columns plus the action cell', hv.length === 4,
     '| ' + hv.join(' | '));

  // The report, exactly: the same name twice in one row.
  const txt = cellText(w);
  const aztec = txt.filter(c => c.indexOf('Aztec') !== -1);
  ok('the counterparty name appears ONCE in a row, not twice',
     aztec.length <= 1, '| row: ' + txt.join(' | '));
  ok('the row names the artist, which is who this venue is talking to',
     txt.some(c => c.indexOf('Test Artist New') !== -1),
     '| row: ' + txt.join(' | '));

  let w2 = boot([DIRECT_FROM_VENUE]);
  await w2.openInboxModal({ side: 'artist', artistId: 38 });
  await settle();
  ok('an artist inbox heads the same column "Venue"',
     headers(w2).indexOf('Venue') !== -1, '| ' + headers(w2).join(' | '));
  ok('and names the venue in the row',
     cellText(w2).some(c => c.indexOf('Aztec') !== -1),
     '| row: ' + cellText(w2).join(' | '));

  // ── 2. direction, which is what the second column was failing to say
  w = boot([DIRECT_FROM_VENUE]);
  await w.openInboxModal({ side: 'artist', artistId: 38 });
  await settle();
  ok('a message FROM the other side has no "You:" prefix',
     !/You:/.test(cellText(w).join(' | ')), '| ' + cellText(w).join(' | '));

  w = boot([DIRECT_FROM_ARTIST]);
  await w.openInboxModal({ side: 'artist', artistId: 38 });
  await settle();
  ok('a message you sent reads "You: ..." in the preview',
     /You: Message back to Aztec/.test(cellText(w).join(' | ')),
     '| ' + cellText(w).join(' | '));

  w = boot([DIRECT_FROM_ARTIST]);
  await w.openInboxModal({ side: 'venue', venueId: 21 });
  await settle();
  ok('and the same row read from the OTHER side does not',
     !/You:/.test(cellText(w).join(' | ')),
     '| ' + cellText(w).join(' | '));

  // ── 3. the message column takes the slack ──────────────────────────
  w = boot([Object.assign({}, DIRECT_FROM_ARTIST, {
    body: 'x'.repeat(400) })]);
  await w.openInboxModal({ side: 'venue', venueId: 21 });
  await settle();
  const prev = Array.from(cells(w)).pop().previousElementSibling;
  ok('the message cell claims the leftover width',
     /width:\s*100%/.test(prev.getAttribute('style') || ''),
     '| ' + (prev.getAttribute('style') || '').slice(0, 90));
  const shown = (prev.textContent.match(/x+/) || [''])[0].length;
  ok('and shows ~180 characters of it, not 90',
     shown > 150 && shown <= 200, '| ' + shown + ' chars');

  // ── 4. a direct row still opens the pair thread, with the side ─────
  w = boot([DIRECT_FROM_VENUE]);
  await w.openInboxModal({ side: 'artist', artistId: 38 });
  await settle();
  const onclick = w.document.querySelector('#msgInboxTable tbody tr')
    .getAttribute('onclick') || '';
  ok('a direct row opens the pair modal by (venue, artist)',
     /openArtistChatModal\(21,\s*38/.test(onclick), '| ' + onclick.slice(0, 160));
  ok('and tells it which side is reading -- the fix for a reply being '
     + 'filed as the venue', /,\s*'artist'\)/.test(onclick),
     '| ' + onclick.slice(0, 160));

  // A gig row keeps its own route untouched.
  w = boot([GIG_ROW]);
  await w.openInboxModal({ side: 'venue', venueId: 21 });
  await settle();
  const gigClick = w.document.querySelector('#msgInboxTable tbody tr')
    .getAttribute('onclick') || '';
  ok('a gig row still opens the gig thread',
     /openMessageModal\(775/.test(gigClick), '| ' + gigClick.slice(0, 140));
  ok('a gig row shows its date where a direct row says Direct',
     cellText(w).some(c => c.indexOf('2026-12-05') !== -1),
     '| ' + cellText(w).join(' | '));

  // ── 5. the pre-booking thread looks like the gig thread ────────────
  // 2026-11-20, the owner: *"in the message popup that user types
  // messages, do it similar to the other place we do this, can't remember
  // where, but it looks like text messages...messages that the user types
  // are in blue bubbles, the received messages are like now, black"*
  //
  // The other place is the gig thread, and `_renderMessage` is its bubble.
  // This modal had its own faint tinted copy, so the two conversations
  // looked like different products -- the opposite of why it reuses the
  // modal chrome. One renderer now, so the look cannot drift again.
  w = boot([]);
  w.fetch = async (url, opts) => {
    w.calls.push({ url: String(url), method: (opts && opts.method) || 'GET' });
    if (String(url).indexOf('/artists/38/messages') !== -1) {
      return { ok: true, json: async () => ({
        my_role: 'artist',
        messages: [
          { id: 3, sender_type: 'venue', sender_name: 'The Aztec Shawnee Theater',
            body: 'Test Message to Test Artist New',
            created_at: '2026-11-20 23:13:38' },
          { id: 4, sender_type: 'artist', sender_name: 'Test Artist New',
            body: 'Message back to Aztec',
            created_at: '2026-11-20 23:14:53' },
        ] }) };
    }
    return { ok: true, json: async () => ({ unread: 0 }) };
  };
  w.openArtistChatModal(21, 38, 'The Aztec Shawnee Theater', 'artist');
  await settle();

  const bubbles = Array.from(
    w.document.querySelectorAll('#pairMsgList > div'));
  ok('both messages render as bubbles', bubbles.length === 2,
     '| ' + bubbles.length);

  /* The bubble is the div that carries the fill, inside a width wrapper
     that also holds the sender name and the timestamp. Found by the
     property that makes it the bubble rather than by position. */
  const inner = (i) => Array.from(bubbles[i].querySelectorAll('div'))
    .find(d => /border-radius/.test(d.getAttribute('style') || ''));
  const styleOf = (i) => (inner(i).getAttribute('style') || '').replace(/\s+/g, '');
  ok('the received message keeps the bordered card',
     /background:var\(--card\)/.test(styleOf(0)) &&
     /border:1pxsolidvar\(--border\)/.test(styleOf(0)),
     '| ' + styleOf(0).slice(0, 110));
  ok('the one you sent is a solid accent bubble with white text',
     /background:var\(--cyan\)/.test(styleOf(1)) &&
     /color:#fff/.test(styleOf(1)),
     '| ' + styleOf(1).slice(0, 110));
  ok('yours sits on the right, theirs on the left',
     /align-items:flex-start/.test(bubbles[0].getAttribute('style') || '') &&
     /align-items:flex-end/.test(bubbles[1].getAttribute('style') || ''));
  ok('the corner nearest the sender is squared off, as in the gig thread',
     /border-radius:12px12px12px4px/.test(styleOf(0)) &&
     /border-radius:12px12px4px12px/.test(styleOf(1)),
     '| ' + styleOf(1).slice(0, 110));
  ok('the sender is named on theirs and not on yours',
     bubbles[0].textContent.indexOf('Aztec') !== -1 &&
     bubbles[1].textContent.indexOf('Test Artist New') === -1,
     '| ' + bubbles[1].textContent.replace(/\s+/g, ' ').trim());
  // SQLite's "2026-11-20 23:13:38" is not an ISO datetime; a Date built
  // from it with the space left in returns Invalid Date on Safari.
  ok('the timestamp parsed rather than reading "Invalid Date"',
     !/Invalid/.test(bubbles[0].textContent) &&
     /\d/.test(bubbles[0].textContent),
     '| ' + bubbles[0].textContent.replace(/\s+/g, ' ').trim());

  // The modal polls every 15s while it is open; closing it clears that,
  // or node never exits and this file looks like a hang rather than a
  // result.
  w.closeArtistChatModal();

  // ── 6. the name column has room for a long name ────────────────────
  w = boot([Object.assign({}, DIRECT_FROM_VENUE, {
    artist_name: 'Classic Rock Revival Band' })]);
  await w.openInboxModal({ side: 'venue', venueId: 21 });
  await settle();
  const nameCell = cells(w)[1];
  ok('the name column reserves width for a long name',
     /min-width:\s*190px/.test(nameCell.getAttribute('style') || ''),
     '| ' + (nameCell.getAttribute('style') || '').slice(-60));
  ok('and the long name is not cut',
     nameCell.textContent.indexOf('Classic Rock Revival Band') !== -1,
     '| ' + nameCell.textContent.trim());

  // ── 7. the badge: the number AND the button ────────────────────────
  w = boot([], 2);
  await w.updateUnreadBadge({ venue_id: 21 });
  await settle();
  const badge = w.document.querySelector('.msg-unread-badge');
  const btn = w.document.getElementById('headerMsgBtn');
  ok('the badge shows the count', badge.textContent === '2',
     '| ' + JSON.stringify(badge.textContent));
  ok('the badge is visible', badge.style.display !== 'none');
  ok('and the button itself lights up, since a 16px dot is easy to miss',
     /ef4444|239,\s*68,\s*68/.test(btn.getAttribute('style') || ''),
     '| ' + (btn.getAttribute('style') || ''));
  ok('with a tooltip saying how many', /2 unread/.test(btn.title),
     '| ' + btn.title);

  w = boot([], 0);
  await w.updateUnreadBadge({ venue_id: 21 });
  await settle();
  ok('at zero the badge hides',
     w.document.querySelector('.msg-unread-badge').style.display === 'none');
  ok('and the button is left as its own stylesheet drew it',
     !/ef4444/.test(w.document.getElementById('headerMsgBtn')
       .getAttribute('style') || ''));

  // `refreshUnreadBadge` was CALLED in two places in this file and defined
  // in none, so the badge sat stale for up to 30 seconds after you read
  // something.
  w = boot([], 1);
  ok('refreshUnreadBadge exists', typeof w.refreshUnreadBadge === 'function');
  await w.updateUnreadBadge({ artist_id: 38 });
  w.calls.length = 0;
  await w.refreshUnreadBadge();
  await settle();
  ok('and it re-asks at the scope this page polls with',
     w.calls.some(c => c.url.indexOf('artist_id=38') !== -1),
     '| ' + JSON.stringify(w.calls.map(c => c.url)));

  // Explicit, because anything in this file that opens a modal starts a
  // poller: a stray timer would leave node running and the suite would
  // read it as a 120s hang instead of a pass. `process.on('exit')` still
  // fires, so a failure still prints its count.
  process.exit(failed ? 1 : 0);
})();
