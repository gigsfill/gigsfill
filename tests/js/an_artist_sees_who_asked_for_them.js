/**
 * An artist can see, and answer, a venue that has asked for them.
 *
 * 2026-12-02, the owner: *"on the artist page, the artist only sees this
 * in Activity Center. Since we implemented banners at the top of the
 * calendar page for important things, let's add a banner saying venue
 * has asked you to be preferred, and same thing in their My Venues tab,
 * list the venue that is asking and have the approve/decline buttons,
 * etc...Add a "Pending" badge so user can easily see something needs to
 * happen, maybe surround it in a green highlight"*.
 *
 * ALMOST ALL OF IT WAS ALREADY WRITTEN, and none of it was connected.
 * `my-venues-redesign.js:loadPreferredInvites()` has built the banner --
 * venue name, location, View venue, Accept and Decline wired to
 * `respondToInvite` -- since 2026-09-29, and **`#preferredInvitesBanner`
 * existed in no HTML file**, so the function's first line
 * (`if (!el) return;`) made the whole feature a no-op. Two further
 * reasons it could not have shown:
 *
 *   - `init()` runs only when the My Venues tab is ACTIVE at page load,
 *     and the default tab is Calendar, so even with a container the
 *     banner would have waited for the tab;
 *   - `${statusBadge}` was interpolated NOWHERE in this file, exactly as
 *     in its mirror `my-artists.js` -- so the list has never shown a
 *     status badge for any venue, and an `invited` arm added to that
 *     chain would have changed nothing.
 *
 * THE LAST ONE IS WHY THIS SUITE IS BEHAVIORAL. A source-text check
 * passes against a dead assignment: the branch is there, it says the
 * right words, the variable is assigned. On 2026-12-02 that is exactly
 * how a correct-looking badge shipped twice without ever appearing. So
 * every check below drives the real renderer and reads the markup that
 * comes out.
 *
 * Run: node tests/js/an_artist_sees_who_asked_for_them.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');

const EXPECTED_CHECKS = 39;
let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name
              + (extra === undefined ? '' : '  ' + extra));
};
process.on('unhandledRejection', (e) => {
  console.log('FAIL  unhandled rejection: ' + (e && e.stack || e));
  process.exit(1);
});
process.on('exit', () => {
  if (checks !== EXPECTED_CHECKS) {
    console.log('\nFAIL  ran ' + checks + ' checks, not ' + EXPECTED_CHECKS);
    process.exitCode = 1;
    return;
  }
  console.log(failed ? `\n${failed} FAILED of ${checks}`
                     : `\nALL PASS (${checks})`);
  process.exitCode = failed ? 1 : 0;
});

/* The shapes the two real endpoints return. */
const INVITES = [{
  id: 36, venue_id: 21, venue_name: 'The Aztec Shawnee Theater',
  city: 'Shawnee', state: 'KS', created_at: '2026-12-02 18:31:32',
  venue_absorbs_artist_fee: false, venue_books: '1', artist_books: '',
}];
const VENUES = [
  { venue_id: 21, venue_name: 'The Aztec Shawnee Theater', city: 'Shawnee',
    state: 'KS', preferred_status: 'invited', status: 'invited',
    gigs_count: 0 },
  { venue_id: 1, venue_name: 'Venue Demo', city: 'Thousand Oaks',
    state: 'CA', preferred_status: 'approved', status: 'approved',
    gigs_count: 0 },
];

function build() {
  const src = read('app/static/js/my-venues-redesign.js')
    + '\n;window.__MV = MyVenuesRedesign;';
  const dom = new JSDOM(
    '<!doctype html><html><body>'
    + '<div id="preferredInvitesBanner"></div>'
    + '<div id="myVenuesRedesigned"></div>'
    + '</body></html>',
    { url: 'http://localhost/app/artist-book-gigs.html?artist_id=3',
      runScripts: 'outside-only' });
  const w = dom.window;
  const posts = [];
  w.formatTime = (t) => t;
  w.fetch = (u, opts) => {
    const s = String(u);
    if (opts && opts.method === 'POST') { posts.push({ url: s, opts: opts }); }
    let body = [];
    if (s.indexOf('preferred-invitations') >= 0) body = INVITES;
    else if (/\/api\/artists\/\d+\/venues/.test(s)) body = VENUES;
    return Promise.resolve({ ok: true, status: 200,
                            json: () => Promise.resolve(body) });
  };
  w.eval(src);
  return { w, posts, mv: new w.__MV() };
}

(async () => {
  // ── the banner at the top of the page ────────────────────────────────
  {
    const { w, mv } = build();
    await mv.loadPreferredInvites();
    const html = w.document.getElementById('preferredInvitesBanner').innerHTML;
    ok('the banner renders at all', html.length > 0,
       'empty -- is #preferredInvitesBanner still in the page?');
    ok('it names the venue that asked', /Aztec Shawnee Theater/.test(html));
    ok('it says what this is', /Preferred Artist Invitation/i.test(html));
    ok('Accept is wired to THIS invitation',
       /respondToInvite\(36, 'accept'\)/.test(html));
    ok('Decline is too', /respondToInvite\(36, 'decline'\)/.test(html));
    ok('and the venue page is one click away, to check them out',
       /venue-profile\.html\?venue_id=21/.test(html));
    /* 2026-12-02: *"change 'View venue' to 'View Venue' and make it look
       the same as 'Decline' button, that it has an outline around it"*.
       It sat in a row of buttons as a bare hyperlink. */
    ok('View Venue is capitalised as the owner asked',
       /View Venue</.test(html) && !/View venue</.test(html), 'still lower case');
    ok('and is outlined like the Decline button beside it',
       /border:1px solid[^"]*View Venue|View Venue/.test(html)
       && /border:1px solid[\s\S]{0,260}?View Venue</.test(html),
       'no border on the View Venue control');
    /* It must open in a NEW TAB or the banner it sits in -- with the
       Accept and Decline on it -- goes away when they check the venue
       out, which is the opposite of the owner's stated workflow. */
    ok('and opens in a new tab so the invitation survives the detour',
       /target="_blank"[\s\S]{0,420}?View Venue</.test(html),
       'no target=_blank before View Venue');
    ok('it names where they are', /Shawnee, KS/.test(html));
  }

  // ── it empties itself when there is nothing ──────────────────────────
  {
    const { w, mv } = build();
    w.fetch = () => Promise.resolve({ ok: true, status: 200,
                                      json: () => Promise.resolve([]) });
    w.document.getElementById('preferredInvitesBanner').innerHTML = 'stale';
    await mv.loadPreferredInvites();
    ok('an answered or withdrawn invitation leaves nothing behind',
       w.document.getElementById('preferredInvitesBanner').innerHTML === '',
       'the banner kept its old contents');
  }

  // ── answering it calls the endpoint that exists ──────────────────────
  {
    const { posts, mv } = build();
    await mv.respondToInvite(36, 'accept');
    ok('accepting posts to the respond endpoint',
       posts.some(p => /\/api\/preferred-invitations\/36\/respond/.test(p.url)),
       JSON.stringify(posts.map(p => p.url)));
    ok('with the action in the body',
       posts.some(p => /"action"\s*:\s*"accept"/.test(p.opts.body || '')),
       JSON.stringify(posts.map(p => p.opts && p.opts.body)));
  }

  // ── the My Venues row ────────────────────────────────────────────────
  {
    const { mv } = build();
    const invited = mv.renderVenue(VENUES[0]);
    const approved = mv.renderVenue(VENUES[1]);
    /* THE CHECK THAT WAS MISSING TWICE TODAY: does the badge reach the
       markup? `statusBadge` was assigned and interpolated nowhere in
       both this file and `my-artists.js`. */
    ok('an invited venue shows a Pending badge',
       />Pending[^<]*</.test(invited),
       'no >Pending< in the rendered row');
    ok('the badge says what to do about it',
       /Answer Above/.test(invited), 'the badge does not point anywhere');
    ok('in the green the owner asked for',
       /rgba\(34, 197, 94, 0\.22\)/.test(invited), 'not the green fill');
    ok('and an approved venue still shows Preferred',
       />Preferred</.test(approved),
       'no >Preferred< -- the interpolation may be gone again');
    /* EXACTLY ONE, not at least one. On 2026-12-02 a second
       interpolation was added to this file on the strength of a grep
       that could never match (a dollar sign anchors end-of-line in a
       basic regex), and every "is the badge there?" check passed --
       because the real one was doing the work. The row printed the
       badge twice and nothing said so. */
    for (const [label, html] of [['invited', invited], ['approved', approved]]) {
      const n = (html.match(/>(Pending[^<]*|Preferred[^<]*|Denied|Non-Preferred)</g)
                 || []).length;
      ok('a ' + label + ' row shows its badge exactly once', n === 1,
         'found ' + n);
    }
    /* The mirror state must stay distinguishable: `pending` is the
       artist having asked a VENUE, which needs nothing from them. */
    const pending = mv.renderVenue(
      Object.assign({}, VENUES[0], { preferred_status: 'pending',
                                     status: 'pending' }));
    ok('a venue the ARTIST asked still reads Preferred Pending',
       />Preferred Pending</.test(pending), 'the two waits are not told apart');
    ok('and is not dressed as something to answer',
       !/Answer Above/.test(pending));
  }

  // ── the list and its counters ────────────────────────────────────────
  {
    const { mv } = build();
    mv.venues = VENUES.slice();
    ok('invited is on by default, so it is not hidden behind a filter',
       mv.activeFilters.has('invited'), [...mv.activeFilters].join(','));
    const stats = mv.calculateStats();
    ok('it is counted', stats.invited === 1, JSON.stringify(stats));
    ok('and initialised, so it is a number not undefined',
       typeof stats.invited === 'number');
    const shown = mv.filterVenues ? mv.filterVenues() : null;
    ok('and the invited venue survives the filter',
       !shown || shown.some(v => v.preferred_status === 'invited'),
       shown ? shown.map(v => v.venue_name).join(',') : '(no filterVenues)');
  }

  // ── a bubble is a filter, so none of them reads zero ─────────────────
  {
    /* 2026-12-02, the owner, seeing "0 Preferred Status Denied" beside
       two real counts: *"yes fix that"*. A bubble is a FILTER, so one
       reading 0 offers a control that yields an empty list -- the
       dead-button failure this repo keeps finding. Most were already
       gated on a count; `preferred` and `denied` were the odd ones out
       here, and `preferred`, `denied` and `revoked` in the mirror
       file. */
    const { mv } = build();
    mv.venues = [];
    mv.render();
    const empty = mv.container
      ? mv.container.innerHTML
      : (mv.render() || '');
    ok('an artist with no venues gets no bubbles at all',
       (String(empty).match(/stat-bubble/g) || []).length === 0,
       String(empty).match(/stat-bubble/g) || []);

    const { mv: mv2, w: w2 } = build();
    mv2.venues = VENUES.slice();
    mv2.render();
    const some = w2.document.getElementById('myVenuesRedesigned').innerHTML;
    const n = (some.match(/stat-bubble/g) || []).length;
    ok('and exactly one bubble per non-zero count', n === 2, 'found ' + n);
    ok('the zero ones are not among them',
       !/>0</.test(some.replace(/>0 of /g, '>')), 'a bubble still reads 0');

    /* NOT "every bubble is gated" -- that rule was too broad and it
       broke a documented decision. `test_my_artists_revoked_banned.py`
       pins the Revoked/Banned bubble as rendering AT ZERO, because "a
       bubble hidden at zero cannot answer the question it is named
       after -- and a venue only goes looking for this list because it
       is not sure who is on it". That is the distinction: a bubble that
       answers a QUESTION is useful at zero (is anyone banned?), one
       that merely offers a FILTER is not (0 denied requests). Only the
       one the owner named is asserted here. */
    for (const f of ['app/static/js/my-venues-redesign.js',
                     'app/static/js/my-artists.js']) {
      const src = read(f);
      ok(f.replace('app/static/js/', '') + ' hides the Denied bubble at zero',
         /\$\{stats\.denied > 0 \? `<div class="stat-bubble"/.test(src),
         'the 0-count Denied chip is back');
    }

    /* A BACKTICK INSIDE AN HTML COMMENT INSIDE A TEMPLATE LITERAL opens
       a nested literal and the file stops parsing. I did it four times
       on 2026-12-02, including once in the comment warning about the
       previous three, so this is mechanical now rather than
       remembered. `node --check` catches it, but only once it is
       already written; this says which comment. */
    for (const f of ['app/static/js/my-venues-redesign.js',
                     'app/static/js/my-artists.js',
                     'app/static/js/gig-hover-card.js']) {
      const bad = (read(f).match(/<!--[\s\S]*?-->/g) || [])
        .filter(c => c.indexOf('`') >= 0 || c.indexOf('${') >= 0);
      ok(f.replace('app/static/js/', '')
         + ' has no backtick or dollar-brace in an HTML comment',
         bad.length === 0,
         bad.length ? bad[0].replace(/\s+/g, ' ').slice(0, 90) : '');
    }
  }

  // ── and the page actually carries the container + the load ───────────
  {
    const page = read('app/artist-book-gigs.html');
    ok('the page has the banner container the code looks for',
       /id="preferredInvitesBanner"/.test(page),
       'this is what was missing for three months');
    ok('above the tabs, so it is the page\'s banner and not a tab\'s',
       page.indexOf('id="preferredInvitesBanner"')
         < page.indexOf('<div class="tabs">'));
    ok('and below the hold-offer banner, which has a clock on it',
       page.indexOf('id="holdOffersBanner"')
         < page.indexOf('id="preferredInvitesBanner"'));
    const js = read('app/static/js/my-venues-redesign.js');
    /* `init()` only fires when the My Venues tab is active at load, and
       the default tab is Calendar -- so a page-level banner has to be
       loaded on the other branch too. */
    ok('the invites load even when My Venues is not the open tab',
       /else \{[\s\S]{0,400}?loadPreferredInvites\(\)/.test(js),
       'the banner would wait for the tab');
    ok('and the heavier venue list still waits for the tab',
       /classList\.contains\('active'\)\)[\s\S]{0,80}?init\(\)/.test(js));
    const m = /my-venues-redesign\.js\?v=(\d+)/.exec(page);
    ok('the script is on a cache-buster past this change',
       m && Number(m[1]) >= 26, m && m[1]);
  }
})();
