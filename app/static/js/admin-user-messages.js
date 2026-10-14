/* ──────────────────────────────────────────────────────────────────────────
 * Admin → "Messages" tab → "User Messages" sub-tab
 *
 * The same admin<->user conversations the Directory's user-detail modal
 * shows, gathered across every user and ordered by who is waiting longest.
 * The detail modal answers "what have I said to this person"; this answers
 * "who is waiting on me", which is the question you open the Messages tab
 * to ask. Both read and write the same `user_message_threads` rows, so a
 * reply sent from either place shows up in the other.
 *
 * Endpoints (all in backend/routes/admin.py):
 *   GET    /api/admin/user-threads            every thread, newest first
 *   POST   /api/admin/threads/{id}/messages   reply (emails the whole thread)
 *   POST   /api/admin/threads/{id}/read       opening a thread is reading it
 *   DELETE /api/admin/threads/{id}            delete thread + messages
 *   POST   /api/admin/users/{uid}/threads     start a new conversation
 * ────────────────────────────────────────────────────────────────────────── */
(function () {
  'use strict';

  const esc = (v) => String(v == null ? '' : v)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

  const when = (v) => v
    ? new Date(String(v).replace(' ', 'T') + 'Z')
        .toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
    : '';

  let threads = [];
  let openId = null;
  let users = null;          // lazily loaded, only for the new-conversation picker
  let chosen = null;         // the user picked for a new conversation

  // ── Message block ───────────────────────────────────────────────────────
  // Full width, no bubbles; the other party carries a violet wash and an
  // accent rule, your own sits plain. Same rule as the user-detail panel,
  // the email and the /m/ reply page.
  function message(m) {
    const mine = m.kind === 'admin';
    const skin = mine
      ? 'border-left:3px solid transparent;'
      : 'background:rgba(139,92,246,0.10);border-left:3px solid rgba(139,92,246,0.55);';
    return `
      <div style="padding:10px 12px;border-bottom:1px solid rgba(255,255,255,0.05);${skin}">
        <div style="font-size:0.68rem;margin-bottom:5px;font-weight:600;color:${mine ? 'var(--cyan)' : '#c4b5fd'};">
          ${mine ? 'You' : esc(m.sender_name || 'Them')}
          <span style="color:var(--text-gray);font-weight:400;"> · ${esc(when(m.created_at))}</span>
          ${m.emailed === 0 && mine ? ' <span style="color:#fbbf24;font-weight:400;">· not delivered</span>' : ''}
        </div>
        <div style="font-size:0.84rem;line-height:1.6;color:var(--text);
                    white-space:pre-wrap;word-break:break-word;">${esc(m.body)}</div>
      </div>`;
  }

  function threadBlock(t) {
    const open = openId === t.id;
    const last = (t.messages || [])[0];
    const badge = (!open && t.unread)
      ? ` <span style="background:#fbbf24;color:#1a1200;border-radius:9px;padding:1px 7px;font-size:0.62rem;font-weight:800;vertical-align:middle;">${t.unread} new</span>`
      : '';
    return `
      <div id="umThread_${t.id}" style="border:1px solid rgba(148,163,184,0.32);border-radius:10px;margin-bottom:10px;overflow:hidden;">
        <div style="display:flex;align-items:center;gap:10px;padding:10px 12px;background:rgba(255,255,255,0.02);">
          <div style="flex:1;cursor:pointer;min-width:0;" onclick="window._umToggle(${t.id})">
            <div style="font-size:0.82rem;font-weight:600;color:var(--text);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
              ${esc(t.user_name)}<span style="color:var(--text-gray);font-weight:400;"> · ${esc(t.subject)}</span>${badge}
            </div>
            <div style="font-size:0.68rem;color:var(--text-gray);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
              ${esc(t.email || '')} · ${esc(when(t.last_message_at))} · ${(t.messages || []).length} message${(t.messages || []).length === 1 ? '' : 's'}
              ${last ? ' · ' + esc(String(last.body).slice(0, 60)) : ''}
            </div>
          </div>
          <button onclick="window._umDelete(${t.id})" title="Delete this conversation"
            style="background:none;border:none;color:var(--text-gray);font-size:0.95rem;cursor:pointer;padding:2px 6px;">🗑</button>
          <button onclick="window._umToggle(${t.id})"
            style="background:none;border:none;color:var(--cyan);font-size:0.75rem;cursor:pointer;">${open ? 'Hide' : 'Open'}</button>
        </div>
        ${open ? `
        <div style="padding:12px;border-top:1px solid rgba(148,163,184,0.32);">
          <textarea id="umReply_${t.id}" rows="3" maxlength="8000" placeholder="Reply…"
            style="width:100%;background:rgba(0,0,0,0.25);color:var(--text);
                   border:1px solid var(--border);border-radius:8px;padding:9px 10px;
                   font-size:0.82rem;font-family:inherit;resize:vertical;box-sizing:border-box;"></textarea>
          <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:8px;">
            <span id="umHint_${t.id}" style="font-size:0.7rem;color:var(--text-gray);">Emails the whole conversation to ${esc(t.email || '')}.</span>
            <button onclick="window._umSendReply(${t.id})"
              style="padding:7px 16px;border-radius:6px;background:rgba(6,182,212,0.2);
                     border:1px solid rgba(6,182,212,0.5);color:var(--cyan);
                     font-size:0.78rem;font-weight:600;cursor:pointer;">Send</button>
          </div>
          <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border);">
            ${(t.messages || []).map(message).join('')}
          </div>
        </div>` : ''}
      </div>`;
  }

  function render() {
    const el = document.getElementById('userMessagesList');
    if (!el) return;
    el.innerHTML = `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:12px;">
        <div style="font-size:0.72rem;color:var(--text-gray);">
          ${threads.length} conversation${threads.length === 1 ? '' : 's'}
        </div>
        <button onclick="window._umNewThread()"
          style="padding:6px 13px;border-radius:6px;background:rgba(139,92,246,0.2);
                 border:1px solid rgba(139,92,246,0.5);color:#c4b5fd;
                 font-size:0.75rem;font-weight:600;cursor:pointer;">+ New conversation</button>
      </div>
      <div id="umNewBox"></div>
      ${threads.length ? threads.map(threadBlock).join('')
        : '<div style="color:var(--text-gray);font-size:0.78rem;padding:8px 2px;">No conversations with users yet.</div>'}`;
  }

  // ── Load ────────────────────────────────────────────────────────────────
  //
  // What the panel is currently showing, as one comparable string. A poll
  // that matches it renders nothing — otherwise every 15 seconds would
  // reset the page scroll and take the caret off someone mid-sentence.
  let sig = null;
  function signature(list) {
    return (list || []).map(t => {
      const ms = t.messages || [];
      return [t.id, ms.length, (ms[0] || {}).id || 0, t.unread || 0, t.subject || ''].join(':');
    }).join('|');
  }

  // A render replaces the list wholesale, so anything half-typed has to be
  // carried across by hand: drafts, the caret, the page scroll, and the open
  // compose box — which is restored as markup rather than rebuilt, because
  // rebuilding it would clear the user already picked for it.
  function capture() {
    const el = document.getElementById('userMessagesList');
    const st = { fields: {}, focus: null, caret: null, newBox: '', scrollY: window.scrollY };
    if (!el) return st;
    el.querySelectorAll('textarea[id], input[id]').forEach(n => { st.fields[n.id] = n.value; });
    const box = el.querySelector('#umNewBox');
    st.newBox = box ? box.innerHTML : '';
    const act = document.activeElement;
    if (act && act.id && el.contains(act)) {
      st.focus = act.id;
      try { st.caret = act.selectionStart; } catch (e) { st.caret = null; }
    }
    return st;
  }

  function restore(st) {
    if (st.newBox) {
      const box = document.getElementById('umNewBox');
      if (box && !box.innerHTML.trim()) box.innerHTML = st.newBox;
    }
    Object.keys(st.fields).forEach(id => {
      const n = document.getElementById(id);
      if (n && !n.value) n.value = st.fields[id];
    });
    if (st.scrollY) window.scrollTo(0, st.scrollY);
    if (st.focus) {
      const n = document.getElementById(st.focus);
      if (n) {
        n.focus();
        if (st.caret != null) { try { n.setSelectionRange(st.caret, st.caret); } catch (e) {} }
      }
    }
  }

  window.loadUserMessages = async function (quiet) {
    const el = document.getElementById('userMessagesList');
    if (!el) return;
    if (!quiet && !threads.length) {
      el.innerHTML = '<div style="color:var(--text-gray);font-size:0.78rem;padding:8px 2px;">Loading…</div>';
    }
    let data;
    try {
      data = await window.apiGetSafe('/api/admin/user-threads');
    } catch (e) {
      if (quiet) return;          // a dropped poll is no reason to wipe the list
      el.innerHTML = `<div style="color:#fca5a5;font-size:0.78rem;padding:8px 2px;">${esc(e.message || 'Could not load conversations.')}</div>`;
      return;
    }
    const next = data.threads || [];
    const nextSig = signature(next);
    if (quiet && nextSig === sig) return;
    sig = nextSig;
    const keep = capture();
    threads = next;
    render();
    restore(keep);
    _setBadge(data.unread_total || 0);
    _deepLink();
    startPolling();
  };

  // Replies arrive by email whenever the person gets round to writing one, so
  // the list has to notice on its own. Idempotent: loadUserMessages calls it.
  let timer = null;
  function startPolling() {
    if (timer) return;
    timer = setInterval(() => {
      const el = document.getElementById('userMessagesList');
      if (!el) { clearInterval(timer); timer = null; return; }
      if (document.hidden) return;              // nobody is looking
      if (el.offsetParent === null) return;     // another tab is on top
      window.loadUserMessages(true);
    }, 15000);
  }

  function _setBadge(n) {
    const b = document.getElementById('userMessagesBadge');
    if (b) {
      b.textContent = n || '';
      b.style.display = n ? 'inline-block' : 'none';
    }
    if (typeof window._updateMessagesTotalBadge === 'function') window._updateMessagesTotalBadge();
  }

  // The notification email links to #usermsg-<id>; open that thread once.
  let _deepLinked = false;
  function _deepLink() {
    if (_deepLinked) return;
    const m = /^#usermsg-(\d+)$/.exec(window.location.hash || '');
    if (!m) return;
    _deepLinked = true;
    const id = parseInt(m[1], 10);
    if (!threads.some(t => t.id === id)) return;
    window._umToggle(id);
    const node = document.getElementById('umThread_' + id);
    if (node) node.scrollIntoView({ block: 'center' });
  }

  // ── Actions ─────────────────────────────────────────────────────────────
  window._umToggle = function (id) {
    const opening = openId !== id;
    openId = opening ? id : null;
    render();
    if (opening) _markRead(id);
  };

  async function _markRead(id) {
    const t = threads.find(x => x.id === id);
    if (!t || !t.unread) return;
    try {
      await window.apiPostSafe(`/api/admin/threads/${id}/read`, {});
      (t.messages || []).forEach(m => { if (m.kind === 'user') m.read_by_admin = 1; });
      t.unread = 0;
      _setBadge(threads.reduce((n, x) => n + (x.unread || 0), 0));
    } catch (e) { /* corrects itself on the next load */ }
  }

  window._umSendReply = async function (id) {
    const box  = document.getElementById('umReply_' + id);
    const hint = document.getElementById('umHint_' + id);
    if (!box || !box.value.trim()) {
      if (hint) { hint.textContent = 'Write something first.'; hint.style.color = '#fbbf24'; }
      return;
    }
    if (hint) { hint.textContent = 'Sending…'; hint.style.color = 'var(--text-gray)'; }
    try {
      await window.apiPostSafe(`/api/admin/threads/${id}/messages`, { body: box.value });
      box.value = '';
      await window.loadUserMessages();
    } catch (e) {
      if (hint) { hint.textContent = e.message || 'Could not send.'; hint.style.color = '#fca5a5'; }
    }
  };


  // gf-modals keeps a confirm open when the handler returns a Promise: an
  // async handler owns closing it, so that a failure can be shown in place
  // instead of the modal vanishing over a delete that did not happen. Ours
  // were async and closed nothing, so a successful delete left the dialog
  // sitting there with no sign anything had occurred.
  function _confirmError(msg) {
    const ovs = document.querySelectorAll('.gfm-modal-overlay');
    const body = ovs.length ? ovs[ovs.length - 1].querySelector('.gfm-modal-body') : null;
    if (!body) { alert(msg); return; }
    let line = body.querySelector('.gfm-inline-error');
    if (!line) {
      line = document.createElement('p');
      line.className = 'gfm-inline-error';
      line.style.cssText = 'color:#fca5a5;font-size:0.82rem;margin:10px 0 0;';
      body.appendChild(line);
    }
    line.textContent = msg;
  }

  window._umDelete = function (id) {
    const go = async () => {
      try {
        await window.apiDeleteSafe(`/api/admin/threads/${id}`);
      } catch (e) {
        _confirmError(e.message || 'Could not delete. Please try again.');
        return;                                   // leave the dialog up to retry
      }
      if (window.closeAllModals) window.closeAllModals();
      if (openId === id) openId = null;
      await window.loadUserMessages();
    };
    if (window.showConfirm) {
      window.showConfirm('Delete conversation',
        'This removes the conversation and every message in it. It cannot be undone.',
        go, null, { tone: 'warning', confirmLabel: 'Delete', confirmStyle: 'danger' });
      return;
    }
    if (confirm('Delete this conversation and every message in it?')) go();
  };

  // ── New conversation ────────────────────────────────────────────────────
  window._umNewThread = async function () {
    const box = document.getElementById('umNewBox');
    if (!box) return;
    if (box.innerHTML.trim()) { box.innerHTML = ''; return; }
    if (!users) {
      box.innerHTML = '<div style="color:var(--text-gray);font-size:0.78rem;padding:6px 2px;">Loading users…</div>';
      try {
        users = await window.apiGetSafe('/api/admin/directory/users');
      } catch (e) {
        box.innerHTML = `<div style="color:#fca5a5;font-size:0.78rem;">${esc(e.message || 'Could not load users.')}</div>`;
        return;
      }
    }
    // No pre-selected user. Picking the first row by accident is one click
    // away from mailing the wrong person, and the list is long enough that
    // scanning a dropdown is the wrong tool — hence the searchable picker.
    chosen = null;
    box.innerHTML = `
      <div style="border:1px solid rgba(139,92,246,0.4);border-radius:10px;padding:12px;margin-bottom:12px;">
        <button id="umPickBtn" onclick="window._umPickUser()"
          style="width:100%;box-sizing:border-box;text-align:left;background:rgba(0,0,0,0.25);
                 color:var(--text-gray);border:1px solid var(--border);border-radius:8px;
                 padding:9px 10px;font-size:0.82rem;font-family:inherit;cursor:pointer;">
          Choose user to email…
        </button>
        <input id="umNewSubject" type="text" maxlength="150" placeholder="Subject"
          style="width:100%;box-sizing:border-box;margin-top:8px;background:rgba(0,0,0,0.25);color:var(--text);
                 border:1px solid var(--border);border-radius:8px;padding:8px 10px;font-size:0.82rem;">
        <textarea id="umNewBody" rows="4" maxlength="8000" placeholder="Write to them…"
          style="width:100%;box-sizing:border-box;margin-top:8px;background:rgba(0,0,0,0.25);color:var(--text);
                 border:1px solid var(--border);border-radius:8px;padding:9px 10px;
                 font-size:0.82rem;font-family:inherit;resize:vertical;"></textarea>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:8px;">
          <span id="umNewHint" style="font-size:0.7rem;color:var(--text-gray);">Starts a separate conversation with its own subject.</span>
          <button onclick="window._umSendNew()"
            style="padding:7px 16px;border-radius:6px;background:rgba(139,92,246,0.25);
                   border:1px solid rgba(139,92,246,0.6);color:#c4b5fd;
                   font-size:0.78rem;font-weight:600;cursor:pointer;">Send</button>
        </div>
      </div>`;
  };

  // ── User picker ─────────────────────────────────────────────────────────
  // A searchable list rather than a <select>: 11 users today, and the whole
  // point of the dialog is finding one person quickly.
  const _umLabel = (u) => {
    const nm = ((u.first_name || '') + ' ' + (u.last_name || '')).trim();
    return nm ? nm + ' — ' + (u.email || '') : (u.email || ('User ' + u.id));
  };

  window._umPickUser = function () {
    if (!users) return;
    const prev = document.getElementById('umPickOverlay');
    if (prev) prev.remove();
    const ov = document.createElement('div');
    ov.id = 'umPickOverlay';
    ov.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.75);z-index:10015;' +
                       'display:flex;align-items:flex-start;justify-content:center;padding:60px 16px 16px;';
    ov.innerHTML = `
      <div style="background:var(--bg,#0f1117);border:1px solid rgba(148,163,184,0.32);border-radius:14px;
                  max-width:520px;width:100%;max-height:70vh;display:flex;flex-direction:column;
                  box-shadow:0 24px 64px rgba(0,0,0,0.6);overflow:hidden;">
        <div style="display:flex;align-items:center;gap:10px;padding:14px 16px;border-bottom:1px solid var(--border);">
          <div style="font-weight:700;font-size:0.9rem;color:var(--text);flex:1;">Choose user to email</div>
          <button onclick="window._umClosePick()"
            style="background:none;border:none;color:var(--text-gray);font-size:1.3rem;cursor:pointer;line-height:1;">✕</button>
        </div>
        <div style="padding:12px 16px 8px;">
          <input id="umPickSearch" type="text" placeholder="Search name or email…" autocomplete="off"
            oninput="window._umFilterPick(this.value)"
            style="width:100%;box-sizing:border-box;background:rgba(0,0,0,0.3);color:var(--text);
                   border:1px solid var(--border);border-radius:8px;padding:9px 11px;font-size:0.85rem;">
        </div>
        <div id="umPickList" style="overflow-y:auto;flex:1;padding:4px 10px 12px;"></div>
      </div>`;
    ov.addEventListener('click', e => { if (e.target === ov) window._umClosePick(); });
    document.body.appendChild(ov);
    ov._key = (e) => { if (e.key === 'Escape') window._umClosePick(); };
    document.addEventListener('keydown', ov._key);
    window._umFilterPick('');
    const q = document.getElementById('umPickSearch');
    if (q) q.focus();
  };

  window._umClosePick = function () {
    const ov = document.getElementById('umPickOverlay');
    if (!ov) return;
    if (ov._key) document.removeEventListener('keydown', ov._key);
    ov.remove();
  };

  // Picker paging state. Alphabetical order was fine at 11 users and is the
  // wrong order now: the people worth writing to are the ones who just
  // joined, and sorting by name scatters them through the list. Newest first,
  // 15 to a page.
  const UM_PAGE_SIZE = 15;
  let _umPage = 0;
  let _umQuery = '';

  function _umJoined(u) {
    const t = Date.parse(String(u.created_at || '').replace(' ', 'T') + 'Z');
    return isNaN(t) ? 0 : t;
  }

  function _umJoinedLabel(u) {
    const t = _umJoined(u);
    if (!t) return '';
    const days = Math.floor((Date.now() - t) / 86400000);
    if (days <= 0) return 'joined today';
    if (days === 1) return 'joined yesterday';
    if (days < 30) return 'joined ' + days + 'd ago';
    return 'joined ' + new Date(t).toLocaleDateString([], { month: 'short', day: 'numeric' });
  }

  function _umMatches(u, needle) {
    return !needle || _umLabel(u).toLowerCase().includes(needle);
  }

  window._umFilterPick = function (q, keepPage) {
    const list = document.getElementById('umPickList');
    if (!list) return;
    if (!keepPage) _umPage = 0;              // a new search starts at page 1
    if (q !== undefined) _umQuery = String(q || '').trim().toLowerCase();

    const hits = (users || [])
      .filter(u => _umMatches(u, _umQuery))
      .sort((a, b) => _umJoined(b) - _umJoined(a) || _umLabel(a).localeCompare(_umLabel(b)));

    if (!hits.length) {
      list.innerHTML = '<div style="color:var(--text-gray);font-size:0.8rem;padding:14px 6px;">Nobody matches that.</div>';
      return;
    }

    const pages = Math.max(1, Math.ceil(hits.length / UM_PAGE_SIZE));
    if (_umPage > pages - 1) _umPage = pages - 1;
    if (_umPage < 0) _umPage = 0;
    const start = _umPage * UM_PAGE_SIZE;
    const page = hits.slice(start, start + UM_PAGE_SIZE);

    const rows = page.map(u => {
      // "Sent" rather than "Sent Message": the badge sits inside a 520px
      // dialog beside a name and an address, and the one word carries the
      // whole meaning. Title text holds the detail.
      const sent = Number(u.messages_sent || 0);
      const badge = sent
        ? `<span title="${sent} message${sent === 1 ? '' : 's'} sent to this user"
                 style="margin-left:7px;padding:1px 7px;border-radius:999px;font-size:0.66rem;
                        font-weight:700;background:rgba(139,92,246,0.18);color:#a78bfa;
                        border:1px solid rgba(139,92,246,0.4);white-space:nowrap;">Sent</span>`
        : '';
      const unread = Number(u.messages_unread || 0);
      const unreadBadge = unread
        ? `<span title="${unread} unread repl${unread === 1 ? 'y' : 'ies'}"
                 style="margin-left:5px;padding:1px 7px;border-radius:999px;font-size:0.66rem;
                        font-weight:700;background:rgba(245,158,11,0.18);color:#fbbf24;
                        border:1px solid rgba(245,158,11,0.45);white-space:nowrap;">${unread} new</span>`
        : '';
      return `
      <div onclick="window._umChoose(${u.id})"
        onmouseover="this.style.background='rgba(255,255,255,0.05)';"
        onmouseout="this.style.background='';"
        style="padding:9px 10px;border-radius:8px;cursor:pointer;font-size:0.84rem;color:var(--text);
               display:flex;align-items:center;gap:4px;flex-wrap:wrap;">
        <span style="min-width:0;">
          ${esc(((u.first_name || '') + ' ' + (u.last_name || '')).trim() || u.email)}
          <span style="color:var(--text-gray);font-size:0.74rem;"> · ${esc(u.email || '')}</span>
        </span>
        ${badge}${unreadBadge}
        <span style="margin-left:auto;color:var(--text-muted);font-size:0.68rem;white-space:nowrap;">
          ${esc(_umJoinedLabel(u))}</span>
      </div>`;
    }).join('');

    const nav = pages > 1 ? `
      <div style="display:flex;align-items:center;gap:8px;padding:10px 10px 2px;
                  border-top:1px solid var(--border);margin-top:8px;">
        <button onclick="window._umPickPage(-1)" ${_umPage === 0 ? 'disabled' : ''}
          style="padding:4px 11px;border-radius:6px;font-size:0.72rem;font-weight:600;cursor:pointer;
                 background:rgba(255,255,255,0.06);border:1px solid var(--border);
                 color:${_umPage === 0 ? 'var(--text-muted)' : 'var(--text)'};">← Prev</button>
        <span style="flex:1;text-align:center;color:var(--text-gray);font-size:0.72rem;">
          ${start + 1}–${start + page.length} of ${hits.length}
          <span style="color:var(--text-muted);"> &middot; page ${_umPage + 1}/${pages}</span></span>
        <button onclick="window._umPickPage(1)" ${_umPage >= pages - 1 ? 'disabled' : ''}
          style="padding:4px 11px;border-radius:6px;font-size:0.72rem;font-weight:600;cursor:pointer;
                 background:rgba(255,255,255,0.06);border:1px solid var(--border);
                 color:${_umPage >= pages - 1 ? 'var(--text-muted)' : 'var(--text)'};">Next →</button>
      </div>` : '';

    list.innerHTML = rows + nav;
  };

  window._umPickPage = function (delta) {
    _umPage += delta;
    window._umFilterPick(undefined, true);   // keep the query, keep the new page
    const l = document.getElementById('umPickList');
    if (l) l.scrollTop = 0;                  // page 2 should start at the top
  };

  window._umChoose = function (id) {
    chosen = (users || []).find(u => u.id === id) || null;
    window._umClosePick();
    const btn = document.getElementById('umPickBtn');
    if (btn && chosen) {
      btn.textContent = _umLabel(chosen);
      btn.style.color = 'var(--text)';
    }
    const hint = document.getElementById('umNewHint');
    if (hint) {
      hint.textContent = 'Starts a separate conversation with its own subject.';
      hint.style.color = 'var(--text-gray)';
    }
  };

  window._umSendNew = async function () {
    const subj = document.getElementById('umNewSubject');
    const body = document.getElementById('umNewBody');
    const hint = document.getElementById('umNewHint');
    if (!chosen) { if (hint) { hint.textContent = 'Choose who this goes to first.'; hint.style.color = '#fbbf24'; } return; }
    if (!body || !body.value.trim()) { if (hint) { hint.textContent = 'Write something first.'; hint.style.color = '#fbbf24'; } return; }
    if (hint) { hint.textContent = 'Sending…'; hint.style.color = 'var(--text-gray)'; }
    try {
      await window.apiPostSafe(`/api/admin/users/${chosen.id}/threads`,
        { subject: subj ? subj.value : '', body: body.value });
      const box = document.getElementById('umNewBox');
      if (box) box.innerHTML = '';
      await window.loadUserMessages();
    } catch (e) {
      if (hint) { hint.textContent = e.message || 'Could not send.'; hint.style.color = '#fca5a5'; }
    }
  };
})();
