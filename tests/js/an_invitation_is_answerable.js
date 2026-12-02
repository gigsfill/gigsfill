/**
 * The `invited` status is visible to the venue, and answerable by the act.
 *
 * 2026-12-02, three reports with one cause. `preferred_artists.status =
 * 'invited'` has existed since 2026-09-29 and **no venue-facing surface
 * read it**:
 *
 *   - `venue.create-gigs.js` kept only the `approved` ids, so the Search
 *     Artists row offered "Invite as Preferred…" again to somebody
 *     already invited -- and pressing it re-sends the email, because
 *     `make-preferred` happily re-invites.
 *   - `my-artists.js` had no filter arm and no `statusBadge` branch, so
 *     the artist was fetched and discarded.
 *   - the invitation email's button pointed at the act's OWN profile.
 *
 * Source-text checks, deliberately. These three are each one branch in a
 * 250KB render function that cannot be reached without the whole page,
 * and the Python half (`tests/test_an_invitation_is_a_two_way_door.py`)
 * already drives the endpoints behind them. What is pinned here is that
 * the branches EXIST and name the right status -- which is exactly what
 * was missing.
 *
 * Run: node tests/js/an_invitation_is_answerable.js
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');

/* Comments blanked, newlines kept. Every one of these files explains the
   bug in prose directly above the fix, so an unstripped search finds the
   explanation and calls it the code -- the trap this repo has hit four
   times (CLAUDE.md). */
function code(src) {
  src = src.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '));
  return src.replace(/(^|[^:])\/\/[^\n]*/g, '$1');
}

const EXPECTED_CHECKS = 32;
let failed = 0;
let checks = 0;
const ok = (name, cond, extra) => {
  checks++;
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name
              + (extra === undefined ? '' : '  ' + extra));
};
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

// ── 1. the Search Artists row ───────────────────────────────────────────
{
  const vcg = code(read('app/static/js/venue.create-gigs.js'));
  ok('it keeps the invited ids, not just the approved ones',
     /invitedArtistIds\s*=\s*new Set\([\s\S]{0,200}?status === 'invited'/.test(vcg));
  ok('the row has a branch for them',
     /invitedArtistIds\.has\(artist\.id\)/.test(vcg));
  ok('which says Invitation Sent',
     /Invitation Sent/.test(vcg));
  /* The point of the branch: the green button must not be offered to
     somebody already invited, because pressing it re-sends the email. */
  const rowStart = vcg.indexOf("invitedArtistIds.has(artist.id) ?");
  const rowEnd = vcg.indexOf("isPreferred ?", rowStart);
  const branch = rowStart >= 0 && rowEnd > rowStart
    ? vcg.slice(rowStart, rowEnd) : '';
  ok('and that branch does not offer Invite again',
     !!branch && !/invitePreferredFromSearch/.test(branch),
     branch ? 'branch found' : 'BRANCH NOT FOUND');
  ok('it still offers Ban, like the other states',
     /banArtistFromSearch/.test(branch));
  /* 2026-12-02: *"let's add the Withdraw Invitation button also, no need
     to have users clicking around to find functions"*. The chip without
     it was a state with nothing to do about it. */
  ok('and a Withdraw Invitation button, right there on the row',
     /withdrawInviteFromSearch\(/.test(branch));
  ok('the handler exists', /async function withdrawInviteFromSearch\(/.test(vcg));
  ok('it uses the same server door as My Artists',
     /withdraw-invitation/.test(vcg));
  /* The row id, not the artist id. Every action on this relationship is
     keyed by `preferred_artists.id`, and this feed returned the artist
     id and the status and not the row. */
  ok('the page keeps the invitation row id',
     /invitedPreferredIds\s*=\s*new Map\(/.test(vcg));
  ok('and the button refuses to act without one',
     /if \(!preferredId\)/.test(vcg));
  /* NEITHER dialog may claim the act can still book. At a venue_books
     venue `block_direct_booking` 409s all three doors -- the owner:
     *"lose the line 'and they can still find and play your gigs.' not
     true"*. */
  ok('the search dialog makes no booking promise',
     !/still find and play/.test(vcg), 'the untrue line is back');
}

// ── 2. My Artists ───────────────────────────────────────────────────────
{
  const ma = code(read('app/static/js/my-artists.js'));
  ok('invited is on by default, like pending',
     /activeFilters\s*=\s*new Set\(\[[^\]]*'invited'[^\]]*\]\)/.test(ma));
  ok('the list filter has an arm for it',
     /activeFilters\.has\('invited'\)[\s\S]{0,80}?preferred_status === 'invited'/
       .test(ma));
  ok('it is counted',
     /preferred_status === 'invited'\) stats\.invited\+\+/.test(ma));
  ok('and the counter is initialised, so it is a number not undefined',
     /invited:\s*0/.test(ma));
  ok('there is a stat bubble to toggle it',
     /toggleFilter\('invited'\)/.test(ma));
  ok('the row carries a badge',
     /status === 'invited'[\s\S]{0,1400}?Invitation Sent/.test(ma));
  ok('and a Withdraw action, since it had no buttons at all',
     /myArtists\.withdrawInvitation\(/.test(ma));
  ok('the handler exists',
     /async withdrawInvitation\(/.test(ma));
  ok('it posts to the withdraw door, not the generic DELETE',
     /withdraw-invitation/.test(ma)
     && !/apiDeleteSafe\(`\/api\/preferred-artists\/\$\{preferredId\}`\)[\s\S]{0,200}?withdrawInvitation/
          .test(ma));
  /* "Withdraw", not "Revoke": the act never had preferred status, so
     Revoke's own confirmation copy ("Revoke the preferred status for X")
     would be false here. The owner asked for "a Revoke button"; this is
     the same button under the true word. */
  const h = ma.indexOf('async withdrawInvitation(');
  const _next = h >= 0 ? ma.indexOf('\n  async ', h + 10) : -1;
  const body = h >= 0 ? ma.slice(h, _next > h ? _next : h + 5000) : '';
  ok('its dialog says the act will be emailed',
     /email/i.test(body), body ? 'handler found' : 'HANDLER NOT FOUND');
  ok('and closes before the request, so the result does not stack on it',
     /closeAllModals[\s\S]{0,700}?withdraw-invitation/.test(body));
  ok('its dialog makes no booking promise either',
     !/still find and play/.test(body), 'the untrue line is back');
}

// ── and nor does the email, which is the half the ARTIST reads ─────────
{
  const tpl = read('backend/email_templates.py');
  const i = tpl.indexOf('"artist_preferred_invite_withdrawn"');
  const body = i >= 0 ? tpl.slice(i, i + 3000) : '';
  ok('the withdrawal template exists', !!body);
  /* The claim was false for exactly the venue that prompted the feature:
     a `venue_books` room refuses every artist-initiated booking. What is
     true in every mode is the narrower thing -- an invitation grants
     nothing, so withdrawing takes nothing away. */
  ok('the withdrawal email makes no booking promise',
     !!body && !/still find and play/.test(body), 'the untrue line is back');
  ok('it still says nothing was taken away',
     /nothing (here )?that has been taken away|nothing to take away/i.test(body),
     'the reassurance went with the false clause');
}

// ── 3. the splash page ──────────────────────────────────────────────────
{
  const page = read('app/preferred-invite.html');
  const js = code(read('app/static/js/preferred-invite.js'));
  ok('the page is behind the session, like every other app page',
     /auth\.guard\.js\?v=/.test(page));
  /* The act has to be named. `/api/showcases` with no artist_id does not
     fail -- it GUESSES the account's lowest artist id -- so a page that
     let the server choose would show, and let somebody ACCEPT, another
     act's invitation. */
  ok('it refuses to ask without knowing which act',
     /if \(!ART\)[\s\S]{0,120}?bail\(/.test(js));
  ok('the venue name is a link to the venue page',
     /venue-profile\.html\?venue_id=/.test(js));
  ok('which opens in a new tab, so the decision is still here on return',
     /target="_blank"/.test(js));
  ok('both buttons are disabled while an answer is in flight',
     /querySelectorAll\('button'\)\.forEach\(b => \{ b\.disabled = true; \}\)/
       .test(js));
  ok('and it shows the server\'s own refusal, not a generic one',
     /e\.message[\s\S]{0,120}?statusEl\.textContent|statusEl\.textContent = \(e && e\.message\)/
       .test(js));
}
