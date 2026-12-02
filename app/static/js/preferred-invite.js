/* preferred-invite.js — the Accept / Decline splash page.
 *
 * 2026-12-02, the owner: *"i think we should have a splash page with
 * Accept and Decline buttons, and the [venue] name with it obviously
 * hotlinked to their public profile, so the artist can do everything in
 * one window, immediately accept, or open the venue page in another tab,
 * check them out, then go back and decide."*
 *
 * The endpoints already existed and nothing pointed at them:
 *   GET  /api/artists/{artist_id}/preferred-invitations
 *   POST /api/preferred-invitations/{preferred_id}/respond  {action}
 *
 * See `app/preferred-invite.html` for why this LISTS rather than taking
 * an invitation id, and why it sits behind the session rather than a
 * one-click token.
 */
(function () {
  'use strict';

  const esc = (s) => String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

  const qs = new URLSearchParams(window.location.search);
  const ART = parseInt(qs.get('artist_id'), 10) || 0;
  /* Only chooses which card is highlighted. An invitation the venue has
     since withdrawn simply is not in the list, and the empty state says
     so -- which is the whole reason this page is a list. */
  const FOCUS_VENUE = parseInt(qs.get('venue_id'), 10) || 0;

  const el = (id) => document.getElementById(id);

  function setLead(html) {
    const n = el('piLead');
    if (n) n.innerHTML = html;
  }

  /* THE ACT HAS TO BE NAMED. `/api/artists/{id}/preferred-invitations`
     is scoped by `check_artist_access`, so a missing id is not a
     security hole -- it is a page that cannot ask the question. Asking
     the server to pick would repeat the `_artist_for_user` mistake:
     it resolves the account's LOWEST artist id, so a three-act user
     would be shown, and could ACCEPT, another act's invitation. */
  function bail(message) {
    setLead('');
    el('piList').innerHTML =
      '<div class="pi-empty"><p style="margin:0 0 10px 0;font-size:1.02rem;'
      + 'color:var(--text);">' + esc(message) + '</p>'
      + '<p style="margin:0;font-size:0.9rem;">Open the link in your '
      + 'invitation email again, or find it under Activity on your '
      + 'calendar.</p></div>';
  }

  function meansText(inv) {
    /* The same branch the invitation email carries (`booking_vars`).
       Four emails once told an act they could "auto-book gigs at this
       venue", which is exactly what `block_direct_booking` refuses at a
       hand-booking venue -- and this is the page with the Accept button
       on it, so it is the worst place to get that wrong. */
    if (String(inv.venue_books) === '1') {
      return 'This venue books its own line-up, so being preferred does '
           + 'not let you book their dates — it means you are on their '
           + 'short list. You mark the nights you can play and they '
           + 'choose who plays.';
    }
    if (String(inv.artist_books) === '1') {
      return 'Being preferred here means you can book their open gigs '
           + 'directly, without waiting on approval each time.';
    }
    /* Neither flag arrived (an older payload, or `booking_vars` threw
       and was logged). Say the part that is true either way rather than
       guessing which venue this is. */
    return 'Being preferred means this venue has you on their short list '
         + 'for upcoming dates.';
  }

  function cardHtml(inv) {
    const vid = parseInt(inv.venue_id, 10) || 0;
    const where = [inv.city, inv.state].filter(Boolean).join(', ');
    const rating = (inv.avg_rating && inv.review_count)
      ? `<span class="pi-where" style="margin-left:10px;">&#9733; ${esc(Number(inv.avg_rating).toFixed(1))} `
        + `(${esc(inv.review_count)})</span>`
      : '';
    const note = inv.venue_note
      ? `<div class="pi-note"><p class="pi-note-label">A note from `
        + `${esc(inv.venue_name)}</p>`
        + `<p class="pi-note-body">${esc(inv.venue_note)}</p></div>`
      : '';
    const focus = (FOCUS_VENUE && vid === FOCUS_VENUE) ? ' pi-focus' : '';
    return `
      <div class="pi-card${focus}" data-inv="${parseInt(inv.id, 10) || 0}">
        <div class="pi-eyebrow">You've been invited</div>
        <h2 class="pi-venue">
          <a href="/app/venue-profile.html?venue_id=${vid}" target="_blank"
             rel="noopener"
             title="Open ${esc(inv.venue_name)}'s page in a new tab — this invitation stays here">
            ${esc(inv.venue_name)}</a>
        </h2>
        <div>
          ${where ? `<span class="pi-where">${esc(where)}</span>` : ''}
          ${rating}
        </div>
        ${note}
        <p class="pi-means">${esc(meansText(inv))}</p>
        <p class="pi-means" style="margin-top:8px;">
          <a href="/app/venue-profile.html?venue_id=${vid}" target="_blank"
             rel="noopener" style="color:#22d3ee;">
            Take a look at the venue first &rsaquo;</a>
          <span style="opacity:0.75;"> (opens in a new tab)</span>
        </p>
        <div class="pi-actions">
          <button type="button" class="btn primary pi-accept"
                  data-inv="${parseInt(inv.id, 10) || 0}"
                  data-venue="${esc(inv.venue_name)}">Accept</button>
          <button type="button" class="btn ghost-outline pi-decline"
                  data-inv="${parseInt(inv.id, 10) || 0}"
                  data-venue="${esc(inv.venue_name)}">Decline</button>
        </div>
        <div class="pi-status" data-status="${parseInt(inv.id, 10) || 0}"></div>
      </div>`;
  }

  async function respond(invId, action, venueName, btn) {
    const statusEl = document.querySelector(`[data-status="${invId}"]`);
    const card = document.querySelector(`.pi-card[data-inv="${invId}"]`);
    /* Both buttons, not just the one pressed: a decline landing while an
       accept is in flight would answer the same invitation twice, and
       the server's second answer is a 409 the act reads as an error
       about a decision that did in fact go through. */
    if (card) {
      card.querySelectorAll('button').forEach(b => { b.disabled = true; });
    }
    if (statusEl) {
      statusEl.style.color = 'var(--text-gray,#94a3b8)';
      statusEl.textContent = action === 'accept' ? 'Accepting…'
                                                 : 'Declining…';
    }
    try {
      if (window.apiPostSafe) {
        await window.apiPostSafe(`/api/preferred-invitations/${invId}/respond`,
                                 { action: action });
      } else {
        const r = await fetch(`/api/preferred-invitations/${invId}/respond`, {
          method: 'POST', credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: action })
        });
        if (!r.ok) throw new Error(await r.text());
      }
      if (card) {
        card.classList.remove('pi-focus');
        card.querySelectorAll('.pi-actions').forEach(n => n.remove());
      }
      if (statusEl) {
        statusEl.style.color = action === 'accept' ? '#4ade80' : '#94a3b8';
        statusEl.textContent = action === 'accept'
          ? `You are now a Preferred Artist at ${venueName}.`
          : `Declined. ${venueName} has been told, and nothing else changed.`;
      }
    } catch (e) {
      console.error('preferred invitation respond failed', e);
      if (card) {
        card.querySelectorAll('button').forEach(b => { b.disabled = false; });
      }
      if (statusEl) {
        statusEl.style.color = '#fca5a5';
        /* The server's own message, not a generic one: the 409 it
           answers for an invitation that has already been withdrawn or
           answered says WHICH, and that sentence is the whole value of
           `apiPostSafe` over a bare fetch. */
        statusEl.textContent = (e && e.message)
          ? e.message
          : 'Could not send your answer. Please try again.';
      }
    }
  }

  async function load() {
    if (!ART) {
      bail('This link is missing which of your acts it is for.');
      return;
    }
    const back = el('piBackLink');
    if (back) back.href = `/app/artist-book-gigs.html?artist_id=${ART}`;

    let list;
    try {
      const data = window.apiGetSafe
        ? await window.apiGetSafe(`/api/artists/${ART}/preferred-invitations`)
        : await (await fetch(`/api/artists/${ART}/preferred-invitations`,
                             { credentials: 'include' })).json();
      list = Array.isArray(data) ? data : (data && data.invitations) || [];
    } catch (e) {
      console.error('preferred invitations load failed', e);
      bail((e && e.message) || 'Could not load your invitations.');
      return;
    }

    if (!list.length) {
      setLead('');
      el('piList').innerHTML =
        '<div class="pi-empty"><p style="margin:0 0 10px 0;font-size:1.02rem;'
        + 'color:var(--text);">You have no invitations waiting.</p>'
        + '<p style="margin:0;font-size:0.9rem;">If you were invited, it may '
        + 'have been withdrawn, or you may have already answered it. '
        + 'Nothing about your account has changed either way.</p></div>';
      return;
    }

    setLead(list.length === 1
      ? 'A venue would like you on their Preferred Artists list. '
        + 'Nothing changes until you accept.'
      : `${list.length} venues would like you on their Preferred Artists `
        + 'list. Nothing changes until you accept.');
    el('piList').innerHTML = list.map(cardHtml).join('');

    /* Delegated, so a card replaced after a response keeps working. */
    el('piList').addEventListener('click', (ev) => {
      const accept = ev.target.closest('.pi-accept');
      const decline = ev.target.closest('.pi-decline');
      const btn = accept || decline;
      if (!btn) return;
      const invId = parseInt(btn.dataset.inv, 10) || 0;
      if (!invId) return;
      respond(invId, accept ? 'accept' : 'decline',
              btn.dataset.venue || 'the venue', btn);
    });

    const focused = document.querySelector('.pi-card.pi-focus');
    if (focused && list.length > 1) {
      try { focused.scrollIntoView({ block: 'center' }); } catch (_e) { /* old browser */ }
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', load);
  } else {
    load();
  }
})();
