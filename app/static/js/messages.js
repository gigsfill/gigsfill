/**
 * GigsFill — In-App Gig Messaging
 * ================================
 * Renders message threads per gig.
 * Handles sending, polling for new messages, and unread badge in nav.
 *
 * Usage:
 *   await openMessageThread(gigId, containerId);
 *   startUnreadBadgePolling();   // call once on page load
 */

let _messageThreadGigId = null;
let _messageThreadContainer = null;
let _messagePoller = null;
let _lastMessageId = 0;

// ── OPEN MESSAGE THREAD ────────────────────────────────────────────────────

async function openMessageThread(gigId, containerId, artistId, venueId) {
  _messageThreadGigId = gigId;
  _messageThreadContainer = containerId;
  _messageThreadArtistId = artistId || null;
  _messageThreadVenueId = venueId || null;
  _lastMessageId = 0;

  const container = document.getElementById(containerId);
  if (!container) return;

  container.innerHTML = `
    <div style="height:400px;display:flex;flex-direction:column;border:1px solid var(--border);border-radius:10px;overflow:hidden;">
      <div id="msgHeader_${gigId}" style="background:var(--card);padding:10px 14px;border-bottom:1px solid var(--border);font-size:0.8rem;font-weight:600;color:var(--text);">
        Loading...
      </div>
      <div id="msgList_${gigId}" style="flex:1;overflow-y:auto;padding:14px;display:flex;flex-direction:column;gap:8px;background:var(--bg);">
        <div style="color:var(--text-gray);font-size:0.8rem;text-align:center;">Loading messages...</div>
      </div>
      <div style="padding:10px;background:var(--card);border-top:1px solid var(--border);display:flex;gap:8px;">
        <textarea id="msgInput_${gigId}" placeholder="Type a message..."
          style="flex:1;background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:8px 10px;
                 color:var(--text);font-size:0.8rem;resize:none;height:38px;font-family:inherit;"
          onkeydown="if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();sendGigMessage(${gigId});}"></textarea>
        <button onclick="sendGigMessage(${gigId})"
          style="background:var(--cyan);color:#fff;border:none;border-radius:8px;padding:0 16px;
                 font-weight:600;font-size:0.8rem;cursor:pointer;white-space:nowrap;">
          Send
        </button>
      </div>
    </div>
  `;

  await _loadMessages(gigId);
  await _markThreadRead(gigId);
  _startMessagePolling(gigId);
}


// ── LOAD / REFRESH MESSAGES ────────────────────────────────────────────────

async function _loadMessages(gigId) {
  try {
    const _aid = window._messageThreadArtistId;
    const res = await fetch(`/api/gigs/${gigId}/messages${_aid ? '?artist_id=' + _aid : ''}`, { credentials: 'include' });
    if (!res.ok) {
      if (res.status === 401) {
        const body = document.getElementById(`msgBody_${gigId}`);
        if (body) body.innerHTML = '<div style="text-align:center;padding:32px;"><div style="color:#f59e0b;font-size:0.9rem;font-weight:600;margin-bottom:10px;">Session expired</div><div style="color:#888;font-size:0.82rem;margin-bottom:16px;">Please log in again.</div><button onclick="window.location.href=\'/app/index.html\'" class="btn primary" style="font-size:0.82rem;">Go to Login</button></div>';
        return;
      }
      let detail = `Failed to load (${res.status})`;
      try { const j = await res.json(); if (j && j.detail) detail = j.detail; } catch (_) {}
      throw new Error(detail);
    }
    const data = await res.json();

    // Update header
    const header = document.getElementById(`msgHeader_${gigId}`);
    if (header && data.gig) {
      header.innerHTML = `
        <span>💬 Messages</span>
        <span style="font-weight:400;color:var(--text-gray);margin-left:8px;">
          ${esc(data.gig.venue_name || '')} &amp; ${esc(data.gig.artist_name || 'Artist')}
          · ${esc((data.gig.gig_date || data.gig.date || '').slice(0, 10))}
        </span>
      `;
    }

    // Render messages
    const list = document.getElementById(`msgList_${gigId}`);
    if (!list) return;

    const msgs = data.messages || [];
    if (msgs.length === 0) {
      list.innerHTML = `<div style="color:var(--text-gray);font-size:0.8rem;text-align:center;padding:20px 0;">No messages yet. Start the conversation!</div>`;
      return;
    }

    list.innerHTML = msgs.map(m => _renderMessage(m)).join('');

    // Track last message ID for polling
    if (msgs.length > 0) {
      _lastMessageId = msgs[msgs.length - 1].id;
    }

    // Scroll to bottom
    list.scrollTop = list.scrollHeight;

  } catch (e) {
    const list = document.getElementById(`msgList_${gigId}`);
    const detail = (e && e.message) || 'Could not load messages';
    if (list) {
      // Escape the detail to prevent any backend-controlled text from
      // breaking out of the error chip.
      const safe = String(detail).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
      list.innerHTML = `<div style="color:#ef4444;font-size:0.8rem;text-align:center;padding:12px;">${safe}</div>`;
    }
  }
}


// ── RENDER A SINGLE MESSAGE ────────────────────────────────────────────────

/* `esc` is a global from `security.js`, which every page carrying this file
 * loads -- but this bubble is now shared by the gig thread AND the
 * pre-booking thread, so a page that loads one without the other would
 * throw here instead of rendering a message. Escaping is the one thing
 * that must not depend on load order. */
function _msgEsc(v) {
  if (typeof window.esc === 'function') return window.esc(v);
  return String(v === null || v === undefined ? '' : v)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function _renderMessage(m) {
  const isMine = m.is_mine === 1 || m.is_mine === true;
  /* SQLite hands back "2026-11-20 23:14:53". A space instead of a T is
   * not an ISO datetime and Safari returns Invalid Date for it, so the
   * separator is normalized here rather than at each call site -- the
   * pre-booking thread had its own copy of this line for that reason, and
   * now shares this renderer instead. */
  const _at = m.created_at
    ? new Date(String(m.created_at).replace(' ', 'T') + 'Z') : null;
  const _ok = _at && !isNaN(_at.getTime());
  const time = _ok ? _at.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '';
  const date = _ok ? _at.toLocaleDateString([], { month: 'short', day: 'numeric' }) : '';

  return `
    <div style="display:flex;flex-direction:column;align-items:${isMine ? 'flex-end' : 'flex-start'};">
      <div style="max-width:75%;">
        ${!isMine ? `<div style="font-size:0.68rem;color:var(--text-gray);margin-bottom:2px;padding-left:4px;">${_msgEsc(m.sender_name)}</div>` : ''}
        <div style="
          background:${isMine ? 'var(--cyan)' : 'var(--card)'};
          color:${isMine ? '#fff' : 'var(--text)'};
          border:${isMine ? 'none' : '1px solid var(--border)'};
          border-radius:${isMine ? '12px 12px 4px 12px' : '12px 12px 12px 4px'};
          padding:8px 12px;font-size:0.82rem;line-height:1.5;
          word-break:break-word;
        ">${_msgEsc(m.body).replace(/\n/g, '<br>')}</div>
        <div style="font-size:0.65rem;color:var(--text-gray);margin-top:2px;padding:0 4px;">${date} ${time}</div>
      </div>
    </div>
  `;
}


// ── SEND MESSAGE ──────────────────────────────────────────────────────────

window.sendGigMessage = async function(gigId) {
  const input = document.getElementById(`msgInput_${gigId}`);
  const body = input?.value?.trim();
  if (!body) return;

  input.value = '';
  input.disabled = true;

  try {
    const payload = { body };
    // Include artist_id so the backend knows which artist this venue message targets
    const _aid = window._messageThreadArtistId;
    if (_aid) payload.artist_id = _aid;
    // Include venue_id so the backend knows which venue is sending (multi-venue users)
    const _vid = window._messageThreadVenueId;
    if (_vid) payload.venue_id = _vid;
    // Use apiPostSafe so the user sees the real backend `detail` message
    // (booking conflict, venue access revoked, frequency cap, etc.) rather
    // than a generic "Failed to send".
    if (typeof window.apiPostSafe === 'function') {
      await window.apiPostSafe(`/api/gigs/${gigId}/messages`, payload);
    } else {
      const res = await fetch(`/api/gigs/${gigId}/messages`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify(payload)
      });
      if (!res.ok) {
        let detail = `Failed to send (${res.status})`;
        try { const j = await res.json(); if (j && j.detail) detail = j.detail; } catch (_) {}
        throw new Error(detail);
      }
    }
    await _loadMessages(gigId);
    await _markThreadRead(gigId);
  } catch (e) {
    if (input) input.value = body; // restore on failure
    console.error('Send failed:', e);
    // Surface the real backend reason in a toast/alert so the user knows
    // why the message didn't go through.
    try {
      const msg = (e && e.message) || 'Failed to send message';
      if (typeof window.showAlert === 'function') window.showAlert(msg);
      else alert(msg);
    } catch (_) {}
  } finally {
    if (input) input.disabled = false;
    if (input) input.focus();
  }
};


// ── MARK AS READ ──────────────────────────────────────────────────────────

async function _markThreadRead(gigId) {
  try {
    await fetch(`/api/gigs/${gigId}/messages/read`, {
      method: 'PUT',
      credentials: 'include'
    });
    updateUnreadBadge(); // refresh nav badge
  } catch (e) {}
}


// ── POLLING ───────────────────────────────────────────────────────────────

function _startMessagePolling(gigId, intervalMs = 15000) {
  if (_messagePoller) clearInterval(_messagePoller);
  _messagePoller = setInterval(async () => {
    if (_messageThreadGigId !== gigId) {
      clearInterval(_messagePoller);
      return;
    }
    await _loadMessages(gigId);
    await _markThreadRead(gigId);
  }, intervalMs);
}

function stopMessagePolling() {
  if (_messagePoller) {
    clearInterval(_messagePoller);
    _messagePoller = null;
  }
}


// ── NAV UNREAD BADGE ──────────────────────────────────────────────────────

let _unreadBadgePoller = null;
/* The scope the page started polling with, remembered so anything that
   changes the unread state can ask for an immediate refresh.

   `window.refreshUnreadBadge` was CALLED in two places in this file --
   after reading a pre-booking thread, and when that modal closes -- and
   was never DEFINED anywhere, so both calls did nothing and the badge sat
   stale for up to 30 seconds. */
let _badgeScope = {};

async function updateUnreadBadge(scope = {}) {
  if (scope && (scope.venue_id || scope.artist_id)) _badgeScope = scope;
  else scope = _badgeScope || {};
  try {
    const p = new URLSearchParams();
    if (scope.venue_id)  p.set('venue_id',  scope.venue_id);
    if (scope.artist_id) p.set('artist_id', scope.artist_id);
    const url = '/api/me/messages/unread-count' + (p.toString() ? '?' + p.toString() : '');
    const res = await fetch(url, { credentials: 'include' });
    if (!res.ok) return;
    const { unread } = await res.json();

    // Update all elements with class 'msg-unread-badge'
    document.querySelectorAll('.msg-unread-badge').forEach(el => {
      if (unread > 0) {
        el.textContent = unread > 99 ? '99+' : String(unread);
        el.style.display = '';
      } else {
        el.style.display = 'none';
      }
    });

    /* 2026-11-20, the owner: *"Messages in the header doesn't show the (1)
     * and light up like we had it before, so the user can easily see
     * something is there...do this on artist and venue side"*
     *
     * The count was the bug (see `unread_count` -- it excluded messages
     * from the user's OWN other entity). This is the "light up" half: a
     * 16px red dot in the corner of a ghost button is easy to miss, so the
     * button itself takes the accent while anything is waiting. Applied by
     * id, which is the same on every page that has the button, and
     * reversed rather than toggled off a class so a page that never had
     * unread mail is left exactly as its own stylesheet drew it. */
    document.querySelectorAll('#headerMsgBtn').forEach(btn => {
      if (unread > 0) {
        btn.style.borderColor = '#ef4444';
        btn.style.color = '#fca5a5';
        btn.style.background = 'rgba(239,68,68,0.12)';
        btn.title = unread === 1 ? '1 unread message'
                                 : unread + ' unread messages';
      } else {
        btn.style.borderColor = '';
        btn.style.color = '';
        btn.style.background = '';
        btn.title = 'Messages';
      }
    });
  } catch (e) {}
}

/** Refresh the badge now, at the scope this page is polling with. */
window.refreshUnreadBadge = function () { updateUnreadBadge(); };

/**
 * Start polling for unread count (for nav badge).
 * Call once on page load for authenticated users.
 * @param {number} intervalMs  Poll interval in ms (default 30s)
 * @param {object} scope       { venue_id } or { artist_id } to scope the count
 */
function startUnreadBadgePolling(intervalMs = 30000, scope = {}) {
  updateUnreadBadge(scope); // immediate
  if (_unreadBadgePoller) clearInterval(_unreadBadgePoller);
  _unreadBadgePoller = setInterval(() => updateUnreadBadge(scope), intervalMs);
}


// ── MESSAGE THREAD IN A MODAL ─────────────────────────────────────────────

/**
 * Open a message thread in a modal overlay.
 * @param {number} gigId
 * @param {string} title  Optional modal title
 */
function openMessageModal(gigId, title, artistId, venueId) {
  // If venueId not passed, try to read from URL (venue page)
  if (!venueId) {
    const _urlP = new URLSearchParams(window.location.search);
    const _urlVid = _urlP.get('venue_id');
    if (_urlVid) venueId = parseInt(_urlVid);
  }
  // Remove existing modal if any
  const existing = document.getElementById('gigMessageModal');
  if (existing) existing.remove();
  stopMessagePolling();

  const modal = document.createElement('div');
  modal.id = 'gigMessageModal';
  // FIX (May 21 2026): z-index was 9999, but .modal-overlay (gig modal) is
  // at z-index 10000 — so opening a message thread from inside the gig
  // modal put the message modal BEHIND and looked like the Message Artist
  // button "did nothing." Bumped above the gig modal.
  modal.style.cssText = `
    position:fixed;top:0;left:0;right:0;bottom:0;
    background:rgba(0,0,0,0.7);z-index:10010;
    display:flex;align-items:center;justify-content:center;
    padding:20px;box-sizing:border-box;
  `;

  modal.innerHTML = `
    <div style="background:var(--bg, #0f1117);border-radius:12px;width:100%;max-width:600px;
                max-height:90vh;overflow:hidden;display:flex;flex-direction:column;
                box-shadow:0 20px 60px rgba(0,0,0,0.5);">
      <div style="display:flex;align-items:center;justify-content:space-between;padding:14px 16px;
                  border-bottom:1px solid var(--border);">
        <span style="font-size:0.9rem;font-weight:600;color:var(--text);">
          💬 ${title ? esc(title) : 'Message Thread'}
        </span>
        <button onclick="closeMessageModal(); if(window._msgInboxSide) openInboxModal({side:window._msgInboxSide, artistId:window._msgInboxArtistId||null, venueId:window._msgInboxVenueId||null});"
          style="background:none;border:none;color:var(--text-gray);font-size:1.2rem;cursor:pointer;" title="Back to Messages">← Back</button>
      </div>
      <div id="msgModalBody" style="flex:1;overflow:hidden;padding:0;">
      </div>
    </div>
  `;

  document.body.appendChild(modal);

  // Use a container div inside the modal
  const body = document.getElementById('msgModalBody');
  const threadDiv = document.createElement('div');
  threadDiv.id = `msgModalThread_${gigId}`;
  threadDiv.style.cssText = 'height:100%;';
  body.appendChild(threadDiv);

  // Render thread without outer border (since modal provides it)
  openMessageThread(gigId, `msgModalThread_${gigId}`, artistId, venueId);

  // Close on backdrop click
  modal.addEventListener('click', (e) => {
    if (e.target === modal) e.stopPropagation();
  });
}

window.closeMessageModal = function() {
  stopMessagePolling();
  const modal = document.getElementById('gigMessageModal');
  if (modal) modal.remove();
};


// ── INBOX MODAL (shared: venue + artist) ─────────────────────────────────────
// Call: openInboxModal({ side: 'venue'|'artist', artistId: null })
window.openInboxModal = async function({ side = 'venue', artistId = null, venueId = null } = {}) {
  window._msgInboxSide = side;  // remember for Back button
  window._msgInboxArtistId = artistId;  // remember for Back button
  window._msgInboxVenueId = venueId;  // remember for Back button
  const existing = document.getElementById('msgInboxModal');
  if (existing) existing.remove();

  // Jul 2026: "Show hidden" toggle in the header lets the user
  // resurface threads they previously trashed and restore them.
  // Persist the toggle state on window so it survives re-open of
  // the modal (matches the sort state).
  const showHidden = !!window._msgInboxShowHidden;

  // Create modal skeleton with loading state
  const modal = document.createElement('div');
  modal.id = 'msgInboxModal';
  modal.style.cssText = 'position:fixed;top:0;left:0;right:0;bottom:0;background:rgba(0,0,0,0.75);z-index:10009;display:flex;align-items:center;justify-content:center;padding:16px;box-sizing:border-box;';
  modal.innerHTML = `
    <div id="msgInboxInner" style="background:var(--bg,#0f1117);border-radius:14px;width:100%;max-width:860px;max-height:88vh;display:flex;flex-direction:column;box-shadow:0 24px 64px rgba(0,0,0,0.6);overflow:hidden;">
      <div style="display:flex;justify-content:space-between;align-items:center;padding:18px 22px;border-bottom:1px solid var(--border,#1e2433);gap:12px;flex-wrap:wrap;">
        <span style="font-weight:700;font-size:1.05rem;color:var(--text,#f0f0f0);">Messages</span>
        <div style="display:flex;align-items:center;gap:14px;">
          <label style="display:inline-flex;align-items:center;gap:6px;font-size:0.75rem;color:var(--text-gray,#888);cursor:pointer;user-select:none;" title="Show conversations you previously deleted from your inbox. Deletes are per-user only — the other party never notices, and a new incoming message auto-restores the thread. Toggle this on to un-delete manually.">
            <input type="checkbox" id="msgInboxShowHidden" ${showHidden ? 'checked' : ''}
                   onchange="window._msgInboxToggleHidden(this.checked)"
                   style="margin:0;cursor:pointer;">
            Show hidden
          </label>
          <button onclick="document.getElementById('msgInboxModal').remove()" style="background:none;border:none;color:var(--text-gray,#888);font-size:1.4rem;cursor:pointer;line-height:1;">✕</button>
        </div>
      </div>
      <div id="msgInboxBody" style="overflow-y:auto;flex:1;padding:16px 22px;">
        <div style="color:var(--text-muted,#666);text-align:center;padding:32px;">Loading messages…</div>
      </div>
    </div>
  `;
  document.body.appendChild(modal);
  modal.addEventListener('click', e => { if (e.target === modal) e.stopPropagation(); });

  // Toggle re-opens the modal with the new state.
  window._msgInboxToggleHidden = function (checked) {
    window._msgInboxShowHidden = !!checked;
    document.getElementById('msgInboxModal').remove();
    window.openInboxModal({ side: side, artistId: artistId, venueId: venueId });
  };

  try {
    const _inboxParams = new URLSearchParams();
    if (artistId) _inboxParams.set('artist_id', artistId);
    if (venueId)  _inboxParams.set('venue_id', venueId);
    if (showHidden) _inboxParams.set('include_hidden', '1');
    const msgUrl = '/api/me/messages' + (_inboxParams.toString() ? '?' + _inboxParams.toString() : '');
    const res = await fetch(msgUrl, { credentials: 'include' });
    const body = document.getElementById('msgInboxBody');
    if (!res.ok) {
      if (res.status === 401) {
        body.innerHTML = '<div style="text-align:center;padding:32px;"><div style="color:#f59e0b;font-size:0.95rem;font-weight:600;margin-bottom:12px;">Session expired</div><div style="color:#888;font-size:0.85rem;margin-bottom:18px;">Please log in again to view your messages.</div><button onclick="window.location.href=\'/app/index.html\'" class="btn primary" style="font-size:0.85rem;">Go to Login</button></div>';
      } else {
        body.innerHTML = '<div style="color:#ef4444;text-align:center;padding:32px;">Failed to load messages. Please try again.</div>';
      }
      return;
    }
    const msgs = await res.json();

    // left-aligned header + td styles
    const hdrStyle = 'padding:8px 10px;font-size:0.7rem;font-weight:700;text-transform:uppercase;letter-spacing:0.05em;color:var(--text-gray,#888);border-bottom:1px solid var(--border,#1e2433);white-space:nowrap;cursor:pointer;user-select:none;text-align:left;';
    const hdrActive = hdrStyle + 'color:var(--cyan,#06b6d4);';
    const td  = 'padding:10px 10px;font-size:0.8rem;color:var(--text,#f0f0f0);border-bottom:1px solid rgba(255,255,255,0.05);vertical-align:middle;text-align:left;';

    // Audit fix (May 2026 part 7): also escape apostrophes for JS-string-in-attr
    // contexts. Otherwise a name like `Bob');alert(1);//` could end an inline
    // onclick's JS string and inject code.
    const esc = s => String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
    const _jsAttr = s => String(s||'').replace(/\\/g, '\\\\').replace(/'/g, "\\'");

    // Profile URL helpers — artist page on venue side, venue page on artist side
    const artistProfileUrl = id => id ? `/app/artist-profile.html?artist_id=${id}` : null;
    const venueProfileUrl  = id => id ? `/app/venue-profile.html?venue_id=${id}`   : null;

    // Each row = latest message per gig thread (grouped inbox)
    /* Columns: Msg Date | Artist-or-Venue (profile link) | Gig Date | Latest Message
     *
     * 2026-11-20, the owner: *"not sure what the With column is even??"*
     * -- after seeing *"Nov 20, 26 03:14 PM | Test Artist New | Test Artist
     * New | Direct | Message back to Aztec"*.
     *
     * There were two name columns, From and With, and in a two-party
     * thread they say the same thing whenever the other side spoke last --
     * which is most of the time, because that is when you go looking. Both
     * were accurate and together they read as the artist messaging itself.
     * Naming your own side "You" only fixed the rows you sent.
     *
     * So: ONE name column, holding the party the conversation is with, and
     * headed by what that party IS -- "Artist" in a venue's inbox,
     * "Venue" in an artist's. No heading anyone has to interpret. The
     * direction moved to the preview, which now reads "You: ..." on the
     * rows you sent, the way every mail client does it.
     */

    if (!msgs.length) {
      body.innerHTML = `<table style="width:100%;border-collapse:collapse;">
        <thead><tr>
          <th style="${hdrStyle}">Msg Date</th>
          <th style="${hdrStyle}">${side === 'venue' ? 'Artist' : 'Venue'}</th>
          <th style="${hdrStyle}">Gig Date</th>
          <th style="${hdrStyle}">Latest Message</th>
        </tr></thead>
        <tbody><tr><td colspan="4" style="padding:32px;text-align:center;color:var(--text-muted,#666);font-size:0.85rem;">
          No messages yet. Open a booked gig and click "Message ${side === 'venue' ? 'Artist' : 'Venue'}" to start a conversation.
        </td></tr></tbody></table>`;
      return;
    }

    let sortCol = 'msg_date';
    let sortDir = -1;

    function _renderInbox(data, col, dir) {
      const sorted = [...data].sort((a, b) => {
        let av, bv;
        if      (col === 'msg_date')  { av = a.created_at || ''; bv = b.created_at || ''; }
        else if (col === 'gig_date')  { av = a.gig_date   || ''; bv = b.gig_date   || ''; }
        else if (col === 'to')        { av = side === 'venue' ? (a.artist_name||'') : (a.venue_name||''); bv = side === 'venue' ? (b.artist_name||'') : (b.venue_name||''); }
        else                          { av = a.body || '';         bv = b.body || ''; }
        return dir * (av < bv ? -1 : av > bv ? 1 : 0);
      });

      const mkArrow = c => c !== col ? ' <span style="opacity:0.3;">↕</span>' : (dir === -1 ? ' ▼' : ' ▲');
      const th = (c, label, extra) => `<th style="${c===col?hdrActive:hdrStyle}${extra||''}" onclick="window._msgInboxSort('${c}')">${label}${mkArrow(c)}</th>`;

      let h = `<table style="width:100%;border-collapse:collapse;" id="msgInboxTable">
        <thead><tr>
          ${th('msg_date','Msg Date')}
          <!-- A little wider than it needs to be (2026-11-20, the owner:
               "make the Artist or Venue column a little wider to handle
               longer names"). The cell is nowrap, so a long name was never
               cut -- it just pushed the next column against it. The
               min-width and the right padding keep the gap even whether
               the name is "DJ Kay" or "Classic Rock Revival Band". -->
          ${th('to', side === 'venue' ? 'Artist' : 'Venue',
               'min-width:190px;padding-right:20px;')}
          ${th('gig_date','Gig Date')}
          ${th('msg','Latest Message')}
          <th style="${hdrStyle}"></th>
        </tr></thead><tbody>`;

      for (const m of sorted) {
        // "To" = the counterparty (who the current user is messaging)
        const toName = side === 'venue'
          ? (m.artist_name || 'Artist')
          : (m.venue_name  || 'Venue');
        const toUrl = side === 'venue'
          ? artistProfileUrl(m.artist_id)
          : venueProfileUrl(m.venue_id);

        /* Did this side write the latest message? `side` is the hat this
         * inbox was opened with, `sender_type` the hat the message was
         * written in -- which is why `_pair_role` had to stop guessing the
         * second one (see the changelog for 2026-11-20y). It decides the
         * "You: " prefix on the preview below, and that prefix is all the
         * direction this table needs now that there is one name column. */
        const _mine = (m.sender_type === side);

        let msgDt = '—';
        if (m.created_at) {
          const d = new Date(m.created_at.includes('T') ? m.created_at : m.created_at + 'Z');
          msgDt = d.toLocaleDateString([], {month:'short',day:'numeric',year:'2-digit'}) + ' ' +
                  d.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'});
        }

        /* A direct (pre-booking) thread has no gig (2026-11-20). The
         * owner: *"I sent Test Artist New a Message from the Activity
         * Center alert when they asked for preferred status. it sent, but
         * Test Artist New did not receive it in the Messages."* It had
         * sent; this inbox read only `gig_messages`, so a thread with no
         * gig between the two sides appeared in nobody's list -- while the
         * header badge counted it all along, so the artist could see that
         * something had arrived with no way to open it. */
        const _isDirect = !m.gig_id;
        const gigDate = _isDirect
          ? '<span style="font-size:0.7rem;color:#a78bfa;" title="A direct conversation, not about a booking">Direct</span>'
          : (m.gig_date ? m.gig_date.slice(0,10) : '—');
        const _rawBody = m.body || '';
        /* 2026-11-20, the owner: *"maybe remove With column, move other
         * columns to the left, and extend the Latest Message column width
         * so user can see more of the message"*. The removed column was
         * ~180px of an 860px modal, so the cut goes from 90 characters to
         * 180 and the cell claims the slack below. */
        const _cut = _rawBody.length > 180 ? _rawBody.slice(0, 180) + '…' : _rawBody;
        // "You: " on the rows you sent -- the direction that the second
        // name column used to (badly) convey.
        const preview = (_mine ? 'You: ' : '') + _cut;
        const unread  = (m.unread_count > 0)
          ? `<span style="display:inline-flex;align-items:center;justify-content:center;min-width:18px;height:18px;padding:0 4px;background:#635bff;border-radius:9999px;font-size:0.65rem;font-weight:700;color:#fff;margin-left:6px;">${m.unread_count}</span>`
          : '';

        const toCell = toUrl
          ? `<a href="${toUrl}" target="_blank" style="color:var(--cyan,#06b6d4);text-decoration:none;" onclick="event.stopPropagation()">${esc(toName)}</a>`
          : esc(toName);

        const gigTitle = m.gig_title ? `<div style="font-size:0.7rem;color:var(--text-muted,#666);margin-top:2px;">${esc(m.gig_title)}</div>` : '';

        // Jul 21 2026: per-row trash — hide-for-me delete. Stops
        // propagation so the click doesn't also open the thread.
        // Uses window._msgInboxHideThread which fires the DELETE endpoint
        // and re-renders the modal in place on success.
        //
        // Jul 22 2026: when "Show hidden" is toggled on and this row is
        // already hidden (backend returns is_hidden=true), swap the
        // trash for a restore ↩ button that undoes the hide.
        const _gigIdSafe    = parseInt(m.gig_id, 10)    || 0;
        const _artistIdSafe = parseInt(m.artist_id, 10) || 0;
        let trashCell;
        if (_isDirect) {
          /* 2026-11-21: direct threads can be deleted too, keyed
           * (user, venue, artist) in `pair_message_hides` -- the gig
           * hide table's key has a NOT NULL gig_id and this row has no
           * gig. Until today this cell was deliberately EMPTY rather
           * than a trash that would silently do nothing. */
          const _vid = parseInt(m.venue_id, 10) || 0;
          trashCell = m.is_hidden
            ? `<td style="${td}text-align:right;padding:6px 4px;">
                <button onclick="event.stopPropagation();window._msgInboxRestorePair(${_vid}, ${_artistIdSafe})"
                        title="Restore this conversation to your inbox"
                        style="background:transparent;border:0;color:#94a3b8;font-size:0.85rem;cursor:pointer;padding:2px 6px;border-radius:4px;line-height:1;"
                        onmouseover="this.style.color='#22c55e';this.style.background='rgba(34,197,94,0.1)';"
                        onmouseout="this.style.color='#94a3b8';this.style.background='transparent';">↩︎</button>
              </td>`
            : `<td style="${td}text-align:right;padding:6px 4px;">
                <button onclick="event.stopPropagation();window._msgInboxDeletePair(${_vid}, ${_artistIdSafe}, '${_jsAttr(toName)}')"
                        title="Delete this conversation"
                        style="background:transparent;border:0;color:#94a3b8;font-size:0.85rem;cursor:pointer;padding:2px 6px;border-radius:4px;line-height:1;"
                        onmouseover="this.style.color='#fca5a5';this.style.background='rgba(239,68,68,0.1)';"
                        onmouseout="this.style.color='#94a3b8';this.style.background='transparent';">🗑</button>
              </td>`;
        } else if (m.is_hidden) {
          trashCell = `<td style="${td}text-align:right;padding:6px 4px;">
            <button onclick="event.stopPropagation();window._msgInboxRestoreThread(${_gigIdSafe}, ${_artistIdSafe})"
                    title="Restore this conversation to your inbox"
                    style="background:transparent;border:0;color:#94a3b8;font-size:0.85rem;cursor:pointer;padding:2px 6px;border-radius:4px;line-height:1;"
                    onmouseover="this.style.color='#22c55e';this.style.background='rgba(34,197,94,0.1)';"
                    onmouseout="this.style.color='#94a3b8';this.style.background='transparent';">↩︎</button>
          </td>`;
        } else {
          trashCell = `<td style="${td}text-align:right;padding:6px 4px;">
            <button onclick="event.stopPropagation();window._msgInboxHideThread(${_gigIdSafe}, ${_artistIdSafe})"
                    title="Remove this conversation from your inbox (won't affect the other party; will re-appear if they send a new message)"
                    style="background:transparent;border:0;color:#94a3b8;font-size:0.85rem;cursor:pointer;padding:2px 6px;border-radius:4px;line-height:1;"
                    onmouseover="this.style.color='#fca5a5';this.style.background='rgba(239,68,68,0.1)';"
                    onmouseout="this.style.color='#94a3b8';this.style.background='transparent';">🗑</button>
          </td>`;
        }
        // Slightly dim hidden rows so users know they're browsing the "trash" view.
        const rowStyle = m.is_hidden
          ? 'cursor:pointer;opacity:0.55;'
          : 'cursor:pointer;';
        // A direct row opens the pair thread, which is keyed on
        // (venue, artist) rather than a gig. `toName` is the
        // counterparty either way, so the modal is titled correctly for
        // the artist reading it as well as the venue.
        const _venueIdSafe = parseInt(m.venue_id, 10) || 0;
        const _openCall = _isDirect
          ? `openArtistChatModal(${_venueIdSafe}, ${_artistIdSafe}, '${_jsAttr(toName)}', '${side}')`
          : `openMessageModal(${_gigIdSafe}, '${_jsAttr(toName)}', ${_artistIdSafe || 'null'})`;
        h += `<tr style="${rowStyle}" onclick="document.getElementById('msgInboxModal').remove(); ${_openCall}" onmouseover="this.style.background='rgba(255,255,255,0.04)'" onmouseout="this.style.background=''">
          <td style="${td}white-space:nowrap;font-size:0.75rem;">${msgDt}</td>
          <td style="${td}white-space:nowrap;min-width:190px;padding-right:20px;">${toCell}${unread}${gigTitle}</td>
          <td style="${td}white-space:nowrap;">${gigDate}</td>
          <td style="${td}width:100%;color:var(--text-muted,#aaa);font-style:italic;">${esc(preview)}</td>
          ${trashCell}
        </tr>`;
      }
      h += '</tbody></table>';
      return h;
    }

    window._msgInboxSort = function(col) {
      if (sortCol === col) sortDir *= -1;
      else { sortCol = col; sortDir = col === 'msg_date' ? -1 : 1; }
      const b2 = document.getElementById('msgInboxBody');
      if (b2) b2.innerHTML = _renderInbox(msgs, sortCol, sortDir);
    };

    // Jul 21 2026: per-user thread hide. Fires DELETE endpoint, then
    // drops the row from the in-memory `msgs` list and re-renders in
    // place — no reload flicker. Backend only marks it hidden for this
    // user; the counterparty is unaffected and a new incoming message
    // will re-surface it in the inbox.
    /* The warning the owner asked for: *"with a warning, are you sure you
     * want to delete this message thread?"*. It applies to BOTH kinds of
     * thread -- the gig trash had been one unconfirmed click since Jul
     * 2026. `showConfirm` comes from gf-modals.js, which is loaded on all
     * three pages that load this file; the `confirm()` fallback is there
     * because a missing modal helper must not turn a guarded action into
     * an unguarded one. */
    function _askThenDelete(name, scope, run) {
      const msg = `Delete your copy of this conversation with ${name}?`
        + ` ${scope}`;
      /* Wrapped, not passed straight through: both `run`s here are async,
         and `gf-modals` keeps a dialog open when the handler returns a
         Promise, leaving the close to the handler. So the confirmation
         stayed on screen while the row disappeared behind it -- and the
         row disappearing is the ONLY feedback either delete has.
         Closed before the request, for the reason `_gmUnmarkAvailable`
         and `_gmRevokeNow` were. The wrapper also swallows the promise,
         so the dialog goes even where `closeAllModals` is absent. */
      const _go = () => {
        if (typeof window.closeAllModals === 'function') {
          try { window.closeAllModals(); } catch (_e) { /* none open */ }
        }
        run();
      };
      if (typeof window.showConfirm === 'function') {
        window.showConfirm('Delete This Conversation?', msg, _go, null, {
          tone: 'warning', confirmLabel: 'Delete', confirmStyle: 'danger',
        });
      } else if (window.confirm(msg)) {
        _go();
      }
    }

    window._msgInboxHideThread = function (gigId, artistId) {
      if (!gigId || !artistId) return;
      const _row = msgs.find(m => parseInt(m.gig_id, 10) === gigId
                                  && parseInt(m.artist_id, 10) === artistId);
      const _who = (_row && (side === 'venue' ? _row.artist_name : _row.venue_name))
        || 'this contact';
      _askThenDelete(_who,
        'It stays in their inbox, and a new message will bring it back.',
        () => window._msgInboxHideThreadNow(gigId, artistId));
    };

    window._msgInboxHideThreadNow = async function(gigId, artistId) {
      if (!gigId || !artistId) return;
      try {
        const _res = await fetch('/api/me/messages/threads/' + gigId + '/' + artistId,
                                 { method: 'DELETE', credentials: 'include' });
        if (!_res.ok) return;
        // Drop from the local list (match on both gig_id + artist_id
        // since one gig can have separate threads per artist).
        for (let i = msgs.length - 1; i >= 0; i--) {
          if (parseInt(msgs[i].gig_id, 10) === gigId
              && parseInt(msgs[i].artist_id, 10) === artistId) {
            msgs.splice(i, 1);
          }
        }
        const b2 = document.getElementById('msgInboxBody');
        if (b2) {
          if (msgs.length === 0) {
            // Fall back to the empty-state markup rendered on initial load.
            b2.innerHTML = `<table style="width:100%;border-collapse:collapse;">
              <thead><tr>
                <th style="${hdrStyle}">Msg Date</th>
                <th style="${hdrStyle}">${side === 'venue' ? 'Artist' : 'Venue'}</th>
                <th style="${hdrStyle}">Gig Date</th>
                <th style="${hdrStyle}">Latest Message</th>
                <th style="${hdrStyle}"></th>
              </tr></thead>
              <tbody><tr><td colspan="5" style="padding:32px;text-align:center;color:var(--text-muted,#666);font-size:0.85rem;">
                No messages yet.
              </td></tr></tbody></table>`;
          } else {
            b2.innerHTML = _renderInbox(msgs, sortCol, sortDir);
          }
        }
      } catch (_e) { /* silent — user will notice if the row didn't disappear */ }
    };

    /* Delete a DIRECT (pre-booking) thread. Per-party, and purged for
     * good once both sides have deleted it -- the owner, 2026-11-21:
     * *"just for the person deleting. then if the other side deletes by
     * chance too, it'll be gone for good."* The server decides whether
     * this delete was the second one; the client is told, because
     * "deleted for both of you" and "deleted for you" are different
     * promises and only one of them is reversible. */
    window._msgInboxDeletePair = function (venueId, artistId, name) {
      if (!venueId || !artistId) return;
      _askThenDelete(name || 'this contact',
        'It stays in their inbox unless they delete it too — if they do, '
        + 'it is gone for both of you.',
        () => window._msgInboxDeletePairNow(venueId, artistId));
    };

    window._msgInboxDeletePairNow = async function (venueId, artistId) {
      try {
        const _res = await fetch('/api/me/messages/pair/' + venueId + '/' + artistId
          + '?as_side=' + encodeURIComponent(side === 'artist' ? 'artist' : 'venue'),
          { method: 'DELETE', credentials: 'include' });
        if (!_res.ok) return;
        for (let i = msgs.length - 1; i >= 0; i--) {
          if (msgs[i].is_direct
              && parseInt(msgs[i].venue_id, 10) === venueId
              && parseInt(msgs[i].artist_id, 10) === artistId) {
            msgs.splice(i, 1);
          }
        }
        const b2 = document.getElementById('msgInboxBody');
        if (b2) b2.innerHTML = _renderInbox(msgs, sortCol, sortDir);
        if (typeof window.refreshUnreadBadge === 'function') {
          window.refreshUnreadBadge();
        }
      } catch (_e) { /* the row staying put is the signal */ }
    };

    window._msgInboxRestorePair = async function (venueId, artistId) {
      if (!venueId || !artistId) return;
      try {
        const _res = await fetch('/api/me/messages/pair/' + venueId + '/' + artistId
          + '/restore?as_side=' + encodeURIComponent(side === 'artist' ? 'artist' : 'venue'),
          { method: 'POST', credentials: 'include' });
        if (!_res.ok) return;
        for (let i = 0; i < msgs.length; i++) {
          if (msgs[i].is_direct
              && parseInt(msgs[i].venue_id, 10) === venueId
              && parseInt(msgs[i].artist_id, 10) === artistId) {
            msgs[i].is_hidden = false;
          }
        }
        const b2 = document.getElementById('msgInboxBody');
        if (b2) b2.innerHTML = _renderInbox(msgs, sortCol, sortDir);
      } catch (_e) { /* silent */ }
    };

    // Restore a previously hidden thread. Swaps the row's is_hidden flag
    // in-place and re-renders so the row's action button flips from
    // ↩︎ to 🗑 without a full refetch.
    window._msgInboxRestoreThread = async function (gigId, artistId) {
      if (!gigId || !artistId) return;
      try {
        const _res = await fetch('/api/me/messages/threads/' + gigId + '/' + artistId + '/restore',
                                 { method: 'POST', credentials: 'include' });
        if (!_res.ok) return;
        for (let i = 0; i < msgs.length; i++) {
          if (parseInt(msgs[i].gig_id, 10) === gigId
              && parseInt(msgs[i].artist_id, 10) === artistId) {
            msgs[i].is_hidden = false;
          }
        }
        const b2 = document.getElementById('msgInboxBody');
        if (b2) b2.innerHTML = _renderInbox(msgs, sortCol, sortDir);
      } catch (_e) { /* silent */ }
    };

    body.innerHTML = _renderInbox(msgs, sortCol, sortDir);
  } catch(e) {
    const body = document.getElementById('msgInboxBody');
    if (body) body.innerHTML = '<div style="color:#ef4444;text-align:center;padding:32px;">Error loading messages.</div>';
  }
};

function _fmt12(t) {
  if (!t) return '';
  const parts = String(t).split(':');
  let h = parseInt(parts[0], 10);
  const m = parts[1] || '00';
  const ampm = h >= 12 ? 'PM' : 'AM';
  h = h % 12 || 12;
  return `${h}:${m} ${ampm}`;
}

/* ───────────────────────────────────────────────────────────────────────────
 * PRE-BOOKING CHAT: a venue and an artist, with no gig between them
 *
 * 2026-11-17, the owner: "it would be great if the venue can have the message
 * artist button on the Activity Center and My Artists tab... so they can start
 * a dialog before making a decision if they want to."
 *
 * Everything above is keyed on a gig id, all the way down to the endpoints.
 * This talks to /api/venues/{venue_id}/artists/{artist_id}/messages instead,
 * and deliberately reuses the SAME modal chrome and the same bubbles: the
 * venue should not be able to tell that one conversation is filed under a gig
 * and the other is not.
 * ─────────────────────────────────────────────────────────────────────────── */

let _pairPoller = null;
let _pairLastId = 0;
/* Which side the person reading this modal is sitting on.
 *
 * 2026-11-20, the owner, reading their own reply back: *"i'm on Test
 * Artist New messages popup, replied to it and it shows: The Aztec
 * Shawnee Theater | The Aztec Shawnee Theater | Direct | Message back
 * from Test Artist New"*
 *
 * The reply was filed as the VENUE's. The server used to resolve the
 * sender's side by looking the user up, venue first -- and one user can
 * hold both sides, which is not an edge case here: multi-entity accounts
 * are the product. Only the page knows which hat its user is wearing, so
 * it says so, on every call in this thread. */
let _pairSide = null;

function _pairEsc(s) {
  return String(s === null || s === undefined ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function stopPairPolling() {
  if (_pairPoller) { clearInterval(_pairPoller); _pairPoller = null; }
}

/** Open the pre-booking thread with one artist. */
window.openArtistChatModal = function (venueId, artistId, artistName, asSide) {
  const vId = parseInt(venueId, 10) || 0;
  const aId = parseInt(artistId, 10) || 0;
  if (!vId || !aId) return;

  /* The venue-side buttons (Activity Center, My Artists) pass nothing and
   * mean 'venue', which is also what the server falls back to -- so those
   * callers keep working untouched. The inbox passes the side it was
   * opened with, which is the only place an artist reaches this. */
  _pairSide = (asSide === 'artist' || asSide === 'venue') ? asSide : 'venue';

  const existing = document.getElementById('pairMessageModal');
  if (existing) existing.remove();
  stopPairPolling();
  _pairLastId = 0;

  const modal = document.createElement('div');
  modal.id = 'pairMessageModal';
  // Above the gig modal (10000) and level with the gig message modal, for the
  // same reason: opened from inside a modal, anything lower looks like the
  // button did nothing.
  modal.style.cssText = `
    position:fixed;top:0;left:0;right:0;bottom:0;
    background:rgba(0,0,0,0.7);z-index:10010;
    display:flex;align-items:center;justify-content:center;
    padding:20px;box-sizing:border-box;
  `;
  modal.innerHTML = `
    <div style="background:var(--bg, #0f1117);border-radius:12px;width:100%;max-width:600px;
                max-height:90vh;overflow:hidden;display:flex;flex-direction:column;
                box-shadow:0 20px 60px rgba(0,0,0,0.5);">
      <div style="display:flex;align-items:center;justify-content:space-between;padding:14px 16px;
                  border-bottom:1px solid var(--border);">
        <span style="font-size:0.9rem;font-weight:600;color:var(--text);">
          💬 ${_pairEsc(artistName || 'Artist')}
        </span>
        <button onclick="closeArtistChatModal()"
          style="background:none;border:none;color:var(--text-gray);font-size:1.3rem;
                 cursor:pointer;line-height:1;" title="Close">&times;</button>
      </div>
      <div style="padding:8px 16px;border-bottom:1px solid var(--border);
                  color:var(--text-muted);font-size:0.72rem;">
        Not about a booking &mdash; this is a direct conversation.
      </div>
      <div id="pairMsgList" style="flex:1;overflow-y:auto;padding:14px;display:flex;
                  flex-direction:column;gap:8px;background:var(--bg);min-height:220px;">
        <div style="color:var(--text-gray);font-size:0.8rem;text-align:center;">Loading…</div>
      </div>
      <div id="pairMsgErr" style="display:none;padding:0 16px 6px;color:#ef4444;font-size:0.75rem;"></div>
      <div style="padding:10px;background:var(--card);border-top:1px solid var(--border);
                  display:flex;gap:8px;">
        <textarea id="pairMsgInput" placeholder="Type a message…"
          style="flex:1;background:var(--bg);border:1px solid var(--border);border-radius:8px;
                 padding:8px 10px;color:var(--text);font-size:0.8rem;resize:none;height:38px;
                 font-family:inherit;"></textarea>
        <button id="pairMsgSend"
          style="background:var(--cyan);color:#fff;border:none;border-radius:8px;padding:0 16px;
                 font-weight:600;font-size:0.8rem;cursor:pointer;white-space:nowrap;">Send</button>
      </div>
    </div>`;
  document.body.appendChild(modal);

  // The backdrop swallows clicks: the box holds an unsent draft, and losing
  // one to a stray click is the complaint that closed the Add Artist modal's
  // outside-click on this same day.
  modal.addEventListener('click', (e) => { if (e.target === modal) e.stopPropagation(); });

  const send = () => _pairSend(vId, aId);
  document.getElementById('pairMsgSend').addEventListener('click', send);
  document.getElementById('pairMsgInput').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
  });

  _pairLoad(vId, aId, true);
  _pairPoller = setInterval(() => _pairLoad(vId, aId, false), 15000);
};

window.closeArtistChatModal = function () {
  stopPairPolling();
  const m = document.getElementById('pairMessageModal');
  if (m) m.remove();
  // The badge and any open list were counting this thread as unread.
  if (typeof window.refreshUnreadBadge === 'function') window.refreshUnreadBadge();
};

async function _pairLoad(venueId, artistId, markRead) {
  const list = document.getElementById('pairMsgList');
  if (!list) { stopPairPolling(); return; }
  let data;
  try {
    const r = await fetch(
      `/api/venues/${venueId}/artists/${artistId}/messages`
        + `?as_side=${encodeURIComponent(_pairSide || 'venue')}`,
      { credentials: 'include' });
    if (!r.ok) throw new Error('load failed');
    data = await r.json();
  } catch (e) {
    list.innerHTML = '<div style="color:#ef4444;font-size:0.8rem;text-align:center;">' +
                     'Could not load this conversation.</div>';
    stopPairPolling();
    return;
  }
  const msgs = data.messages || [];
  // Only repaint when something arrived, so a poll cannot scroll the reader
  // away mid-sentence.
  const newest = msgs.length ? msgs[msgs.length - 1].id : 0;
  if (newest === _pairLastId && !markRead) return;
  _pairLastId = newest;

  /* 2026-11-20, the owner: *"in the message popup that user types
   * messages, do it similar to the other place we do this, can't remember
   * where, but it looks like text messages...messages that the user types
   * are in blue bubbles, the received messages are like now, black"*
   *
   * The other place is the gig thread, and `_renderMessage` is its bubble:
   * a solid accent fill with white text for yours, a bordered card for
   * theirs, and the corner nearest the sender squared off. This modal had
   * its own faint tinted version, so the two conversations looked like
   * different products -- which is the opposite of why it reuses the
   * modal chrome. ONE renderer now, for the same reason the taxonomy
   * lists live in one file.
   *
   * The pair API answers `sender_type` + `my_role`, the gig API answers
   * `is_mine`; translated here rather than in either API, since both
   * shapes are already stored and read elsewhere. */
  list.innerHTML = msgs.length
    ? msgs.map(m => _renderMessage({
        body: m.body,
        sender_name: m.sender_name,
        created_at: m.created_at,
        is_mine: String(m.sender_type) === String(data.my_role),
      })).join('')
    : '<div style="color:var(--text-gray);font-size:0.8rem;text-align:center;">' +
      'No messages yet. Say hello.</div>';
  list.scrollTop = list.scrollHeight;

  if (markRead) {
    try {
      // The side matters most here: resolved wrongly this marks the
      // reader's OWN messages read and leaves the ones they just looked
      // at unread forever.
      await fetch(
        `/api/venues/${venueId}/artists/${artistId}/messages/read`
          + `?as_side=${encodeURIComponent(_pairSide || 'venue')}`,
        { method: 'PUT', credentials: 'include' });
      if (typeof window.refreshUnreadBadge === 'function') window.refreshUnreadBadge();
    } catch (e) { /* the badge catches up on its next poll */ }
  }
}

async function _pairSend(venueId, artistId) {
  const input = document.getElementById('pairMsgInput');
  const btn = document.getElementById('pairMsgSend');
  const err = document.getElementById('pairMsgErr');
  if (!input || !btn) return;
  const body = (input.value || '').trim();
  if (!body) return;
  btn.disabled = true;
  const label = btn.textContent;
  btn.textContent = 'Sending…';
  if (err) { err.style.display = 'none'; err.textContent = ''; }
  try {
    const r = await fetch(`/api/venues/${venueId}/artists/${artistId}/messages`, {
      method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      // `as` is the hat, not an identity claim: the server honors it only
      // where this user really holds that side.
      body: JSON.stringify({ body: body, as: _pairSide || 'venue' })
    });
    if (!r.ok) {
      let detail = 'Could not send that.';
      try { const d = await r.json(); if (d && d.detail) detail = d.detail; } catch (e) {}
      throw new Error(detail);
    }
    // Only clear the box once it is really sent -- a draft is the one thing
    // in here that cannot be recovered.
    input.value = '';
    await _pairLoad(venueId, artistId, false);
  } catch (e) {
    if (err) { err.style.display = 'block'; err.textContent = e.message; }
  } finally {
    // Always, and with its label back: a button left on "Sending…" is the
    // bug that made the Add Artist modal unusable for a second create.
    btn.disabled = false;
    btn.textContent = label;
  }
}
