// admin-directory.js — Directory tab (Users / Artists / Venues).
//
// Fetches the rich payloads from /api/admin/directory/{type}, keeps them
// cached client-side, and renders sortable/filterable/paginated tables per
// sub-tab. Row click → detail modal that shows every field and (for artists
// + venues) a link to the public profile page. Users get a delete button on
// each row that fires the admin cascade endpoint added in the same batch.
//
// Kept in its own file (not folded into admin-init.js or admin-platform.js)
// because both of those are already ~1000+ lines each and this feature
// has enough per-type surface area to warrant separation.
(function () {
  'use strict';

  // Per-type state. Cache the last server response so sub-tab switches
  // and pagination don't re-hit the endpoint.
  const state = {
    users:   { data: [], filtered: [], page: 1, perPage: 25, search: '', sort: { col: 'created_at', dir: -1 } },
    artists: { data: [], filtered: [], page: 1, perPage: 25, search: '', sort: { col: 'created_at', dir: -1 } },
    venues:  { data: [], filtered: [], page: 1, perPage: 25, search: '', sort: { col: 'created_at', dir: -1 } },
  };
  let activeType = 'users';

  const $ = id => document.getElementById(id);
  const esc = s => String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  const jsAttr = s => String(s == null ? '' : s).replace(/\\/g, '\\\\').replace(/'/g, "\\'");
  /* Lineup / Styles are multi-selects stored with bare commas
     ("Solo,Duo,Trio"). `window.gfCsvText` is the one speller
     (`gig-lineup-text.js`), now loaded on admin.html too rather than a
     fourth hand-rolled split -- the owner has asked for this spacing twice
     and the first fix went in at one call site only. */
  const _csvText = v => (window.gfCsvText
    ? window.gfCsvText(v)
    : String(v == null ? '' : v).split(',').map(x => x.trim())
        .filter(Boolean).join(', '));
  const dollars = c => '$' + ((c || 0) / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const fmtDate = d => {
    if (!d) return '—';
    // Server returns ISO with or without Z; normalize.
    try {
      const dt = new Date(String(d).includes('T') ? d : d + 'Z');
      if (isNaN(dt.getTime())) return String(d).slice(0, 10);
      return dt.toLocaleDateString([], { year: 'numeric', month: 'short', day: 'numeric' });
    } catch (_) { return String(d).slice(0, 10); }
  };
  const fmtDateTime = d => {
    if (!d) return '—';
    try {
      const dt = new Date(String(d).includes('T') ? d : d + 'Z');
      if (isNaN(dt.getTime())) return String(d);
      return dt.toLocaleString([], { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
    } catch (_) { return String(d); }
  };
  const yesNo = v => v ? '<span style="color:#22c55e;">✓</span>' : '<span style="color:#ef4444;">✕</span>';
  const stars = r => {
    if (r == null) return '<span style="color:var(--text-muted);">—</span>';
    const rounded = Math.round(r);
    return '<span style="color:#f59e0b;">' + '★'.repeat(rounded) + '<span style="color:var(--text-muted);">' + '☆'.repeat(5 - rounded) + '</span></span> <span style="color:var(--text-muted);font-size:0.7rem;">' + r.toFixed(1) + '</span>';
  };

  // "2 (Fridays Past, Fifty Proof)" — the count alone makes you go and
  // look. Detail view only: the table column would get very wide for a
  // user with half a dozen acts.
  const entityNames = (list, kind) => {
    const items = list || [];
    if (!items.length) return '';
    const q = kind === 'artist' ? 'artist_id' : 'venue_id';
    const col = kind === 'artist' ? '#c4b5fd' : 'var(--cyan)';
    // /fiftyproof when the entity has a vanity slug, the legacy query-string
    // URL when it does not — that one keeps working forever by design.
    const href = e => e.slug ? `/${encodeURIComponent(e.slug)}`
                             : `/app/${kind}-profile.html?${q}=${e.id}`;
    const links = items.map(e =>
      `<a href="${href(e)}" target="_blank"` +
      ` onclick="event.stopPropagation();"` +
      ` style="color:${col};text-decoration:none;border-bottom:1px solid rgba(255,255,255,0.18);">` +
      `${esc(e.name || 'Unnamed')}</a>`).join(', ');
    return ` <span style="color:var(--text-gray);font-weight:400;">(${links})</span>`;
  };

  // Column definitions per type.
  //   [key, label, renderer?, sortAccessor?, detailRenderer?]
  // detailRenderer, when present, replaces renderer inside the detail
  // modal — for columns that want more room than a table cell allows.
  const COLS = {
    users: [
      ['last_name',   'Name',       r => esc(((r.first_name || '') + ' ' + (r.last_name || '')).trim() || '—') + (r.is_admin ? ' <span style="color:#a78bfa;font-size:0.68rem;font-weight:700;">ADMIN</span>' : ''), r => (r.last_name || '') + ' ' + (r.first_name || '')],
      ['email',       'Email',      r => `<a href="mailto:${esc(r.email)}" onclick="event.stopPropagation();" style="color:var(--cyan);text-decoration:none;">${esc(r.email)}</a>`],
      ['phone',       'Phone',      r => esc(r.phone || '—')],
      ['messages_unread', 'Messages', r => {
        const n = r.messages_unread || 0, tot = r.messages_total || 0;
        if (!tot) return '<span style="color:var(--text-muted);">—</span>';
        if (!n) return `<span style="color:var(--text-gray);">${tot}</span>`;
        return `<span style="color:var(--text-gray);">${tot}</span>` +
          ` <span style="background:#fbbf24;color:#1a1200;border-radius:9px;` +
          `padding:1px 7px;font-size:0.66rem;font-weight:800;">${n} new</span>`;
      }, r => (r.messages_unread || 0) * 100000 + (r.messages_total || 0)],
      ['artist_count','Artists',    r => `<span style="color:${r.artist_count ? '#a78bfa' : 'var(--text-muted)'};font-weight:600;">${r.artist_count || 0}</span>`, r => r.artist_count || 0,
        r => `<span style="color:${r.artist_count ? '#a78bfa' : 'var(--text-muted)'};font-weight:600;">${r.artist_count || 0}</span>` + entityNames(r.artists, 'artist')],
      ['venue_count', 'Venues',     r => `<span style="color:${r.venue_count ? 'var(--cyan)' : 'var(--text-muted)'};font-weight:600;">${r.venue_count || 0}</span>`, r => r.venue_count || 0,
        r => `<span style="color:${r.venue_count ? 'var(--cyan)' : 'var(--text-muted)'};font-weight:600;">${r.venue_count || 0}</span>` + entityNames(r.venues, 'venue')],
      ['gigs_booked_as_artist', 'Gigs (A)', r => r.gigs_booked_as_artist || 0, r => r.gigs_booked_as_artist || 0],
      ['gigs_posted_as_venue',  'Gigs (V)', r => r.gigs_posted_as_venue  || 0, r => r.gigs_posted_as_venue  || 0],
      ['lifetime_venue_spend_cents', 'Lifetime Spend',    r => `<span style="color:#10b981;">${dollars(r.lifetime_venue_spend_cents)}</span>`,   r => r.lifetime_venue_spend_cents || 0],
      ['lifetime_artist_earnings_cents', 'Lifetime Earn', r => `<span style="color:#06b6d4;">${dollars(r.lifetime_artist_earnings_cents)}</span>`, r => r.lifetime_artist_earnings_cents || 0],
      ['last_login',  'Last Login', r => fmtDateTime(r.last_login), r => r.last_login || ''],
      ['created_at',  'Joined',     r => fmtDate(r.created_at),     r => r.created_at || ''],
    ],
    artists: [
      ['name',         'Artist Name', r => esc(r.name)],
      ['artist_type',  'Type',        r => esc(r.artist_type || '—')],
      ['band_formats', 'Lineup',      r => esc(_csvText(r.band_formats) || '—')],
      ['styles',       'Styles',      r => esc(_csvText(r.styles) || '—')],
      ['city',         'City',        r => esc(r.city || '—')],
      ['state',        'State',       r => esc(r.state || '—')],
      ['avg_rating',   'Rating',      r => stars(r.avg_rating), r => r.avg_rating || 0],
      ['review_count', '# Reviews',   r => r.review_count || 0, r => r.review_count || 0],
      ['gigs_booked',  'Gigs Booked', r => r.gigs_booked || 0,  r => r.gigs_booked || 0],
      ['lifetime_payouts_cents', 'Lifetime Payouts', r => `<span style="color:#06b6d4;">${dollars(r.lifetime_payouts_cents)}</span>`, r => r.lifetime_payouts_cents || 0],
      ['stripe_connect_ok', 'Stripe', r => yesNo(r.stripe_connect_ok), r => r.stripe_connect_ok ? 1 : 0],
      ['owner_email',  'Owner',       r => esc(r.owner_email || '—')],
      ['created_at',   'Joined',      r => fmtDate(r.created_at), r => r.created_at || ''],
    ],
    venues: [
      ['venue_name',   'Venue Name',  r => esc(r.venue_name) + (Number(r.is_test) === 1
        ? ' <span style="color:#c4b5fd;background:rgba(139,92,246,0.18);border:1px solid rgba(139,92,246,0.45);border-radius:999px;padding:1px 6px;font-size:0.62rem;font-weight:700;letter-spacing:.04em;white-space:nowrap;">🧪 TEST</span>'
        : '')],
      // Toggle in the list itself — flagging a venue shouldn't mean opening
      // it first. stopPropagation or the click opens the detail modal.
      ['is_test',      'Test?',       r => `<input type="checkbox" ${Number(r.is_test) === 1 ? 'checked' : ''}
        onclick="event.stopPropagation();window._dirToggleTestVenue(${r.id}, this.checked ? 1 : 0, null, this)"
        title="Hide this venue from the public. It stays fully usable for you — listed, bookable, chargeable."
        style="width:16px;height:16px;padding:0;margin:0;cursor:pointer;vertical-align:middle;
               appearance:none;-webkit-appearance:none;border-radius:4px;
               background:${Number(r.is_test) === 1 ? '#8b5cf6' : '#151b28'};
               border:1px solid ${Number(r.is_test) === 1 ? '#8b5cf6' : '#333'};
               background-image:${Number(r.is_test) === 1
                 ? "url(&quot;data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'><path d='M3.5 8.5l3 3 6-6' stroke='white' stroke-width='2.2' fill='none' stroke-linecap='round' stroke-linejoin='round'/></svg>&quot;)"
                 : 'none'};
               background-size:contain;background-repeat:no-repeat;">`, r => Number(r.is_test) || 0],
      ['city',         'City',        r => esc(r.city || '—')],
      ['state',        'State',       r => esc(r.state || '—')],
      ['venue_size',   'Size',        r => esc(r.venue_size || '—')],
      ['default_pay',  'Default Pay', r => `$${r.default_pay_dollars || 0}.${String(r.default_pay_cents || 0).padStart(2, '0')}`, r => (r.default_pay_dollars || 0) * 100 + (r.default_pay_cents || 0)],
      ['avg_rating',   'Rating',      r => stars(r.avg_rating), r => r.avg_rating || 0],
      ['review_count', '# Reviews',   r => r.review_count || 0, r => r.review_count || 0],
      ['gigs_posted',  'Gigs Posted', r => r.gigs_posted || 0,  r => r.gigs_posted || 0],
      ['gigs_booked',  'Gigs Booked', r => r.gigs_booked || 0,  r => r.gigs_booked || 0],
      ['lifetime_spend_cents', 'Lifetime Spend', r => `<span style="color:#10b981;">${dollars(r.lifetime_spend_cents)}</span>`, r => r.lifetime_spend_cents || 0],
      ['payment_method_ok', 'Payment', r => yesNo(r.payment_method_ok), r => r.payment_method_ok ? 1 : 0],
      ['zero_pay_booking_count', 'Zero-Pay', r => r.zero_pay_booking_count > 0 ? `<span style="color:#ef4444;">${r.zero_pay_booking_count}</span>` : '—', r => r.zero_pay_booking_count || 0],
      ['owner_email',  'Owner',       r => esc(r.owner_email || '—')],
      ['created_at',   'Joined',      r => fmtDate(r.created_at), r => r.created_at || ''],
    ],
  };

  // ── Fetch + cache ────────────────────────────────────────────────────────
  window._dirLoad = async function (type, forceReload) {
    const s = state[type];
    if (!s) return;
    if (s.data.length > 0 && !forceReload) { _applyAndRender(type); return; }
    const container = $('dir' + capitalize(type) + 'Table');
    if (container) container.innerHTML = '<p style="color:var(--text-muted);text-align:center;padding:24px;">Loading…</p>';
    try {
      const res = await fetch('/api/admin/directory/' + type, { credentials: 'include' });
      if (!res.ok) {
        if (container) container.innerHTML = `<p style="color:#ef4444;text-align:center;padding:24px;">Failed to load (HTTP ${res.status}).</p>`;
        return;
      }
      s.data = await res.json();
      s.page = 1;
      _applyAndRender(type);
      // Update sub-tab counts.
      const badge = $('dir' + capitalize(type) + 'Count');
      if (badge) badge.textContent = '(' + s.data.length + ')';
    } catch (e) {
      if (container) container.innerHTML = `<p style="color:#ef4444;text-align:center;padding:24px;">${esc(e.message)}</p>`;
    }
  };

  // Called from the search input.
  window._dirFilter = function (type, val) {
    const s = state[type];
    if (!s) return;
    s.search = (val || '').toLowerCase();
    s.page = 1;
    _applyAndRender(type);
  };

  function _applyAndRender(type) {
    const s = state[type];
    const q = s.search;
    s.filtered = q
      ? s.data.filter(row => Object.values(row).some(v => v != null && String(v).toLowerCase().includes(q)))
      : [...s.data];
    if (s.sort.col) {
      const accessor = (COLS[type].find(c => c[0] === s.sort.col) || [])[3]
        || (r => r[s.sort.col]);
      s.filtered.sort((a, b) => {
        const av = accessor(a) ?? '';
        const bv = accessor(b) ?? '';
        if (typeof av === 'number' && typeof bv === 'number') return s.sort.dir * (av - bv);
        return s.sort.dir * String(av).localeCompare(String(bv));
      });
    }
    // Unread mail pins a user to the top whatever the sort is, and the
    // pinned block keeps the chosen sort inside itself. Applied after the
    // sort rather than folded into it so the column arrows keep meaning
    // what they say — this is a pin, not a different ordering.
    if (type === 'users') {
      s.filtered.sort((a, b) => ((b.messages_unread || 0) > 0) - ((a.messages_unread || 0) > 0));
    }
    _renderTable(type);
  }

  window._dirSort = function (type, col) {
    const s = state[type];
    if (!s) return;
    if (s.sort.col === col) s.sort.dir *= -1;
    else { s.sort.col = col; s.sort.dir = 1; }
    _applyAndRender(type);
  };

  window._dirPage = function (type, delta) {
    const s = state[type];
    if (!s) return;
    const totalPages = Math.max(1, Math.ceil(s.filtered.length / s.perPage));
    s.page = Math.max(1, Math.min(s.page + delta, totalPages));
    _renderTable(type);
  };

  function _renderTable(type) {
    const s = state[type];
    const cols = COLS[type];
    const container = $('dir' + capitalize(type) + 'Table');
    const pager = $('dir' + capitalize(type) + 'Pagination');
    if (!container) return;
    if (!s.filtered.length) {
      container.innerHTML = '<p style="color:var(--text-muted);text-align:center;padding:24px;">No ' + type + ' match this search.</p>';
      if (pager) pager.innerHTML = '';
      return;
    }
    const totalPages = Math.max(1, Math.ceil(s.filtered.length / s.perPage));
    if (s.page > totalPages) s.page = totalPages;
    const start = (s.page - 1) * s.perPage;
    const slice = s.filtered.slice(start, start + s.perPage);
    const hdr = 'padding:7px 8px;text-align:left;font-size:0.65rem;font-weight:700;color:var(--text-gray);text-transform:uppercase;letter-spacing:0.05em;border-bottom:1px solid var(--border);white-space:nowrap;cursor:pointer;user-select:none;';
    const arrow = key => s.sort.col === key ? (s.sort.dir === 1 ? ' ▲' : ' ▼') : '';
    let head = cols.map(([key, label]) =>
      `<th style="${hdr}" onclick="window._dirSort('${type}','${key}')">${label}${arrow(key)}</th>`
    ).join('');
    // Trailing "actions" column: trash for users only.
    if (type === 'users') head += `<th style="${hdr}text-align:right;"></th>`;
    const td = 'padding:6px 8px;font-size:0.72rem;color:var(--text);border-bottom:1px solid rgba(255,255,255,0.04);white-space:nowrap;';
    const body = slice.map(row => {
      const unread = type === 'users' && (row.messages_unread || 0) > 0;
      const rowTd = unread
        ? td + 'background:rgba(251,191,36,0.10);box-shadow:inset 3px 0 0 #fbbf24;'
        : td;
      const cells = cols.map(([key, , render], i) => {
        const html = render ? render(row) : esc(String(row[key] ?? '—'));
        // The inset bar is drawn once, on the first cell, so it reads as one
        // stripe down the row rather than a repeat on every column.
        return `<td style="${i === 0 ? rowTd : rowTd.replace('box-shadow:inset 3px 0 0 #fbbf24;', '')}">${html}</td>`;
      }).join('');
      let actions = '';
      if (type === 'users') {
        const uid = parseInt(row.id, 10) || 0;
        const email = jsAttr(row.email || '');
        actions = `<td style="padding:6px 4px;text-align:right;border-bottom:1px solid rgba(255,255,255,0.04);">
          <button onclick="event.stopPropagation();window.adminDeleteUser(${uid}, '${email}')"
                  title="Force-delete this user (cascades to their artists / venues)"
                  style="background:transparent;border:0;color:#94a3b8;font-size:0.85rem;cursor:pointer;padding:2px 6px;border-radius:4px;line-height:1;"
                  onmouseover="this.style.color='#fca5a5';this.style.background='rgba(239,68,68,0.1)';"
                  onmouseout="this.style.color='#94a3b8';this.style.background='transparent';">🗑</button>
        </td>`;
      }
      return `<tr onclick="window._dirShowDetail('${type}', ${parseInt(row.id, 10) || 0})" style="cursor:pointer;" onmouseover="this.style.background='rgba(255,255,255,0.03)';" onmouseout="this.style.background='';">${cells}${actions}</tr>`;
    }).join('');
    container.innerHTML = `<table style="width:100%;border-collapse:collapse;font-size:0.72rem;">
      <thead><tr style="background:rgba(255,255,255,0.02);">${head}</tr></thead>
      <tbody>${body}</tbody>
    </table>`;
    if (pager) {
      const from = start + 1;
      const to = Math.min(start + s.perPage, s.filtered.length);
      const btn = (label, delta, disabled) =>
        `<button onclick="${disabled ? '' : `window._dirPage('${type}',${delta})`}" ${disabled ? 'disabled' : ''}
                 style="padding:4px 10px;background:rgba(255,255,255,0.05);border:1px solid var(--border);border-radius:5px;color:var(--text-white);font-size:0.7rem;cursor:${disabled ? 'not-allowed' : 'pointer'};opacity:${disabled ? '0.4' : '1'};">${label}</button>`;
      pager.innerHTML = `<span>${from}–${to} of ${s.filtered.length.toLocaleString()}</span>
        ${btn('‹ Prev', -1, s.page <= 1)}
        <span>Page ${s.page} of ${totalPages}</span>
        ${btn('Next ›', +1, s.page >= totalPages)}`;
    }
  }

  // ── Detail modal ─────────────────────────────────────────────────────────
  window._dirShowDetail = function (type, id) {
    const row = state[type].data.find(r => r.id === id);
    if (!row) return;
    let profileLink = '';
    let title = '';
    if (type === 'users') {
      title = ((row.first_name || '') + ' ' + (row.last_name || '')).trim() || row.email || 'User';
    } else if (type === 'artists') {
      title = row.name || 'Artist';
      // Note: handler looks up the entity name from state cache — passing
      // it inline would require JSON-encoded quote escaping that doesn't
      // survive the onclick="..." attribute cleanly and breaks the DOM.
      // event.stopPropagation on button click — without it the click
      // bubbles to the detail-modal backdrop and closes the modal
      // before the transfer flow starts.
      profileLink = `<a href="/app/artist-profile.html?artist_id=${row.id}" target="_blank" style="display:inline-block;padding:6px 14px;background:rgba(139,92,246,0.2);border:1px solid rgba(139,92,246,0.45);border-radius:6px;color:#c4b5fd;font-size:0.78rem;font-weight:600;text-decoration:none;">Open Profile ↗</a>
        <button onclick="event.stopPropagation();window._dirAdminTransferOwner('artist', ${row.id})" style="padding:6px 14px;background:rgba(245,158,11,0.15);border:1px solid rgba(245,158,11,0.45);border-radius:6px;color:#fbbf24;font-size:0.78rem;font-weight:600;cursor:pointer;">⚡ Transfer Owner</button>`;
    } else if (type === 'venues') {
      title = row.venue_name || 'Venue';
      profileLink = `<a href="/app/venue-profile.html?venue_id=${row.id}" target="_blank" style="display:inline-block;padding:6px 14px;background:rgba(6,182,212,0.2);border:1px solid rgba(6,182,212,0.45);border-radius:6px;color:var(--cyan);font-size:0.78rem;font-weight:600;text-decoration:none;">Open Profile ↗</a>
        <button onclick="event.stopPropagation();window._dirAdminTransferOwner('venue', ${row.id})" style="padding:6px 14px;background:rgba(245,158,11,0.15);border:1px solid rgba(245,158,11,0.45);border-radius:6px;color:#fbbf24;font-size:0.78rem;font-weight:600;cursor:pointer;">⚡ Transfer Owner</button>
        <button onclick="event.stopPropagation();window._dirToggleTestVenue(${row.id}, ${Number(row.is_test) === 1 ? 0 : 1}, this)" title="A test venue keeps working for you — listed, bookable, chargeable — but nobody else can see it or book it." style="padding:6px 14px;background:${Number(row.is_test) === 1 ? 'rgba(139,92,246,0.25)' : 'rgba(255,255,255,0.06)'};border:1px solid ${Number(row.is_test) === 1 ? 'rgba(139,92,246,0.6)' : 'rgba(255,255,255,0.2)'};border-radius:6px;color:${Number(row.is_test) === 1 ? '#c4b5fd' : 'var(--text-gray)'};font-size:0.78rem;font-weight:600;cursor:pointer;">${Number(row.is_test) === 1 ? '🧪 Test venue — hidden' : 'Mark as test venue'}</button>`;
    }
    // Build field list — one row per key, formatted per column definitions.
    const cols = COLS[type];
    const rowsHtml = cols.map(([key, label, render, _sort, detailRender]) => {
      const fn = detailRender || render;
      const val = fn ? fn(row) : esc(String(row[key] ?? '—'));
      return `<div style="display:grid;grid-template-columns:180px 1fr;gap:12px;padding:8px 0;border-bottom:1px solid rgba(255,255,255,0.04);">
        <div style="font-size:0.72rem;color:var(--text-gray);text-transform:uppercase;letter-spacing:0.04em;font-weight:600;">${label}</div>
        <div style="font-size:0.85rem;color:var(--text);">${val}</div>
      </div>`;
    }).join('');
    // Extra useful keys not shown in the row (mostly IDs).
    const extras = [
      ['ID',        row.id],
      type === 'users'   ? ['Admin?', yesNo(row.is_admin)] : null,
      type === 'artists' ? ['Owner ID', row.owner_user_id || '—'] : null,
      type === 'venues'  ? ['Owner ID', row.owner_user_id || '—'] : null,
      type === 'venues'  ? ['Payment Status', esc(row.payment_status || '—')] : null,
    ].filter(Boolean);
    const extrasHtml = extras.map(([label, val]) =>
      `<div style="display:grid;grid-template-columns:180px 1fr;gap:12px;padding:8px 0;border-bottom:1px solid rgba(255,255,255,0.04);">
        <div style="font-size:0.72rem;color:var(--text-gray);text-transform:uppercase;letter-spacing:0.04em;font-weight:600;">${label}</div>
        <div style="font-size:0.85rem;color:var(--text);">${val}</div>
      </div>`
    ).join('');
    const modal = document.createElement('div');
    modal.id = 'dirDetailModal';
    modal.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.75);z-index:10009;display:flex;align-items:center;justify-content:center;padding:16px;';
    modal.innerHTML = `
      <div style="background:var(--bg,#0f1117);border:1px solid var(--border);border-radius:14px;max-width:720px;width:100%;max-height:88vh;display:flex;flex-direction:column;box-shadow:0 24px 64px rgba(0,0,0,0.6);overflow:hidden;">
        <div style="display:flex;justify-content:space-between;align-items:center;padding:18px 22px;border-bottom:1px solid var(--border);gap:12px;flex-wrap:wrap;">
          <div>
            <div style="font-size:0.68rem;color:var(--text-muted);text-transform:uppercase;letter-spacing:0.05em;font-weight:700;margin-bottom:2px;">${type.charAt(0).toUpperCase() + type.slice(1, -1)} detail</div>
            <div style="font-weight:700;font-size:1.05rem;color:var(--text);">${esc(title)}</div>
          </div>
          <div style="display:flex;align-items:center;gap:10px;">
            ${profileLink}
            <button onclick="window._dirStopCommsPoll&&window._dirStopCommsPoll();document.getElementById('dirDetailModal').remove()" style="background:none;border:none;color:var(--text-gray);font-size:1.4rem;cursor:pointer;line-height:1;">✕</button>
          </div>
        </div>
        <div id="dirDetailBody" style="overflow-y:auto;flex:1;padding:8px 22px 22px;">
          ${rowsHtml}
          ${extrasHtml}
          ${type === 'users' ? `<div id="dirCommsWrap" data-user="${row.id}"></div>` : ''}
        </div>
      </div>
    `;
    modal.addEventListener('click', e => { if (e.target === modal) e.stopPropagation(); });
    document.body.appendChild(modal);
    // Escape to close.
    const escHandler = e => {
      if (e.key === 'Escape') {
        window._dirStopCommsPoll();
        modal.remove();
        document.removeEventListener('keydown', escHandler);
      }
    };
    document.addEventListener('keydown', escHandler);
    if (type === 'users') {
      window._dirLoadComms(row.id);
      window._dirStartCommsPoll(row.id);
    }
  };

  // ── Correspondence with one user ───────────────────────────────────────
  //
  // Threads, not a flat list: a back-and-forth from a year ago is not the
  // same conversation as one started today, and the subject belongs to
  // the thread — which is what lets a reply continue rather than open a
  // second conversation beside the first.
  //
  // Newest first throughout, in the list and inside each thread, because
  // that is the order you read mail in and the order the email itself
  // quotes the history.
  //
  // Fetched on open rather than folded into /api/admin/directory/users:
  // that endpoint returns every user unpaginated, and carrying each
  // one's correspondence would make a list page pay for a detail view.
  window._dirCommsOpenId = null;
  window._dirCommsSig = null;
  window._dirCommsTimer = null;

  // What the panel is currently showing, as one comparable string. A poll
  // that matches it re-renders nothing — otherwise every 15 seconds would
  // reset scroll and steal focus from someone mid-sentence.
  function _dirCommsSignature(threads) {
    return (threads || []).map(t => {
      const ms = t.messages || [];
      return [t.id, ms.length, (ms[0] || {}).id || 0, t.subject || ''].join(':');
    }).join('|');
  }

  // A re-render replaces the panel's markup wholesale, so anything half
  // typed has to be carried across it by hand — drafts, the caret, the
  // open compose box, and where the reader had scrolled to.
  function _dirCommsCapture(wrap) {
    const st = { fields: {}, bodyScroll: null, focus: null, caret: null, newBox: false };
    wrap.querySelectorAll('textarea[id], input[id]').forEach(el => { st.fields[el.id] = el.value; });
    // The thread no longer scrolls inside its own box — the modal body is
    // the scroller, and it is an ancestor of the markup being replaced, so
    // its position has to be put back by hand after the content reflows.
    const body = document.getElementById('dirDetailBody');
    st.bodyScroll = body ? body.scrollTop : null;
    const box = wrap.querySelector('#dirNewThreadBox');
    st.newBox = !!(box && box.innerHTML.trim());
    const act = document.activeElement;
    if (act && act.id && wrap.contains(act)) {
      st.focus = act.id;
      try { st.caret = act.selectionStart; } catch (e) { st.caret = null; }
    }
    return st;
  }

  function _dirCommsRestore(wrap, st, userId) {
    if (st.newBox && !wrap.querySelector('#dirNewThreadBox').innerHTML.trim()) {
      window._dirNewThread(userId);
    }
    Object.keys(st.fields).forEach(id => {
      const el = document.getElementById(id);
      if (el && !el.value) el.value = st.fields[id];
    });
    const body = document.getElementById('dirDetailBody');
    if (body && st.bodyScroll != null) body.scrollTop = st.bodyScroll;
    if (st.focus) {
      const el = document.getElementById(st.focus);
      if (el) {
        el.focus();
        if (st.caret != null) { try { el.setSelectionRange(st.caret, st.caret); } catch (e) {} }
      }
    }
  }

  window._dirLoadComms = async function (userId, quiet) {
    const wrap = document.getElementById('dirCommsWrap');
    if (!wrap) return;
    if (!quiet) {
      window._dirCommsSig = null;
      wrap.innerHTML = `<div style="margin-top:18px;color:var(--text-gray);font-size:0.78rem;">Loading…</div>`;
    }
    let data;
    try {
      data = await window.apiGetSafe(`/api/admin/users/${userId}/threads`);
    } catch (e) {
      if (quiet) return;
      wrap.innerHTML = `<div style="margin-top:18px;color:#fca5a5;font-size:0.78rem;">${esc(e.message || 'Could not load messages.')}</div>`;
      return;
    }
    const to = (data.user || {}).email || '';
    const threads = data.threads || [];
    const sig = _dirCommsSignature(threads);
    if (quiet && sig === window._dirCommsSig) return;
    window._dirCommsSig = sig;
    const keep = quiet ? _dirCommsCapture(wrap) : null;
    const when = (v) => v ? new Date(String(v).replace(' ', 'T') + 'Z')
      .toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '';

    // Full width, no bubbles. Chat bubbles cost roughly a quarter of the
    // line length to the alignment gutter and another slice to the
    // rounded padding, which is the wrong trade for correspondence that
    // runs to paragraphs rather than one-liners. Who sent it is carried
    // by the name and the color of the header line instead of by which
    // side of the panel it sits on.
    const bubble = (m) => {
      const mine = m.kind === 'admin';
      // Yours sits on the plain modal ground; theirs gets a violet wash and
      // an accent rule down the left, so a long conversation can be read as
      // alternating sides at a glance without going back to bubbles. The
      // transparent left border on your own keeps both left edges aligned.
      const skin = mine
        ? 'border-left:3px solid transparent;'
        : 'background:rgba(139,92,246,0.10);border-left:3px solid rgba(139,92,246,0.55);';
      return `
        <div style="padding:10px 12px;border-bottom:1px solid rgba(255,255,255,0.05);${skin}">
          <div style="font-size:0.68rem;margin-bottom:5px;color:${mine ? 'var(--cyan)' : '#c4b5fd'};font-weight:600;">
            ${mine ? 'You' : esc(m.sender_name || 'Them')}
            <span style="color:var(--text-gray);font-weight:400;"> · ${esc(when(m.created_at))}</span>
            ${m.emailed === 0 && mine ? ' <span style="color:#fbbf24;font-weight:400;">· not delivered</span>' : ''}
          </div>
          <div style="font-size:0.84rem;line-height:1.6;color:var(--text);
                      white-space:pre-wrap;word-break:break-word;">${esc(m.body)}</div>
        </div>`;
    };

    const threadBlock = (t) => {
      const open = window._dirCommsOpenId === t.id;
      const last = (t.messages || [])[0];
      return `
        <div style="border:1px solid rgba(148,163,184,0.32);border-radius:10px;margin-bottom:10px;overflow:hidden;">
          <div style="display:flex;align-items:center;gap:10px;padding:10px 12px;background:rgba(255,255,255,0.02);">
            <div style="flex:1;cursor:pointer;min-width:0;" onclick="window._dirToggleThread(${t.id}, ${userId})">
              <div style="font-size:0.82rem;font-weight:600;color:var(--text);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(t.subject)}${(!open && t.unread) ? ` <span style="background:#fbbf24;color:#1a1200;border-radius:9px;padding:1px 7px;font-size:0.62rem;font-weight:800;vertical-align:middle;">${t.unread} new</span>` : ''}</div>
              <div style="font-size:0.68rem;color:var(--text-gray);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
                ${esc(when(t.last_message_at))} · ${(t.messages || []).length} message${(t.messages || []).length === 1 ? '' : 's'}
                ${last ? ' · ' + esc(String(last.body).slice(0, 60)) : ''}
              </div>
            </div>
            <button onclick="window._dirDeleteThread(${t.id}, ${userId})" title="Delete this conversation"
              style="background:none;border:none;color:var(--text-gray);font-size:0.95rem;cursor:pointer;padding:2px 6px;">🗑</button>
            <button onclick="window._dirToggleThread(${t.id}, ${userId})"
              style="background:none;border:none;color:var(--cyan);font-size:0.75rem;cursor:pointer;">${open ? 'Hide' : 'Open'}</button>
          </div>
          ${open ? `
          <div style="padding:12px;border-top:1px solid rgba(148,163,184,0.32);">
            <textarea id="dirReplyBody_${t.id}" rows="3" maxlength="8000" placeholder="Reply…"
              style="width:100%;background:rgba(0,0,0,0.25);color:var(--text);
                     border:1px solid var(--border);border-radius:8px;padding:9px 10px;
                     font-size:0.82rem;font-family:inherit;resize:vertical;box-sizing:border-box;"></textarea>
            <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:8px;">
              <span id="dirReplyHint_${t.id}" style="font-size:0.7rem;color:var(--text-gray);">Emails the whole conversation${to ? ` to ${esc(to)}` : ''}.</span>
              <button onclick="window._dirSendReply(${t.id}, ${userId})"
                style="padding:7px 16px;border-radius:6px;background:rgba(6,182,212,0.2);
                       border:1px solid rgba(6,182,212,0.5);color:var(--cyan);
                       font-size:0.78rem;font-weight:600;cursor:pointer;">Send</button>
            </div>
            <div id="dirThreadScroll_${t.id}" style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border);">${(t.messages || []).map(bubble).join('')}</div>
          </div>` : ''}
        </div>`;
    };

    wrap.innerHTML = `
      <div style="margin-top:22px;padding-top:16px;border-top:1px solid var(--border);">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:10px;">
          <div style="font-size:0.72rem;color:var(--cyan);text-transform:uppercase;letter-spacing:.05em;font-weight:700;">
            Messages${to ? ` · ${esc(to)}` : ''}
          </div>
          <button onclick="window._dirNewThread(${userId})"
            style="padding:6px 13px;border-radius:6px;background:rgba(139,92,246,0.2);
                   border:1px solid rgba(139,92,246,0.5);color:#c4b5fd;
                   font-size:0.75rem;font-weight:600;cursor:pointer;">+ New conversation</button>
        </div>
        <div id="dirNewThreadBox"></div>
        ${threads.length ? threads.map(threadBlock).join('')
          : `<div style="color:var(--text-gray);font-size:0.78rem;padding:4px 2px;">No conversations yet.</div>`}
      </div>`;
    if (keep) _dirCommsRestore(wrap, keep, userId);
    const openT = threads.find(t => t.id === window._dirCommsOpenId && t.unread);
    if (openT) window._dirMarkThreadRead(openT.id, userId);
  };

  // Poll while the detail modal is open. Replies arrive by email and land
  // in the thread whenever the user gets round to writing one, so the
  // panel has to notice on its own rather than only at open time.
  window._dirStartCommsPoll = function (userId) {
    window._dirStopCommsPoll();
    window._dirCommsTimer = setInterval(() => {
      if (!document.getElementById('dirCommsWrap')) { window._dirStopCommsPoll(); return; }
      if (document.hidden) return;          // nobody is looking; don't spend the request
      window._dirLoadComms(userId, true);
    }, 15000);
  };

  window._dirStopCommsPoll = function () {
    if (window._dirCommsTimer) clearInterval(window._dirCommsTimer);
    window._dirCommsTimer = null;
  };

  window._dirToggleThread = function (threadId, userId) {
    const opening = window._dirCommsOpenId !== threadId;
    window._dirCommsOpenId = opening ? threadId : null;
    window._dirLoadComms(userId);
    if (opening) window._dirMarkThreadRead(threadId, userId);
  };

  // Nothing else ever cleared read_by_admin, so without this the Messages
  // column would stick on the first reply and never go back down. The cached
  // directory row is adjusted in place rather than refetched — the table is
  // sitting right behind the modal and a reload of every user is a lot of
  // work to move one number.
  window._dirMarkThreadRead = async function (threadId, userId) {
    try {
      const res = await window.apiPostSafe(`/api/admin/threads/${threadId}/read`, {});
      if (!res || !res.cleared) return;
      const row = (state.users.data || []).find(r => r.id === userId);
      if (!row) return;
      row.messages_unread = Math.max(0, (row.messages_unread || 0) - res.cleared);
      _applyAndRender('users');
    } catch (e) { /* the count corrects itself on the next load */ }
  };

  window._dirNewThread = function (userId) {
    const box = document.getElementById('dirNewThreadBox');
    if (!box) return;
    if (box.innerHTML.trim()) { box.innerHTML = ''; return; }
    box.innerHTML = `
      <div style="border:1px solid rgba(139,92,246,0.4);border-radius:10px;padding:12px;margin-bottom:12px;">
        <input id="dirNewSubject" type="text" maxlength="150" placeholder="Subject"
          style="width:100%;box-sizing:border-box;background:rgba(0,0,0,0.25);color:var(--text);
                 border:1px solid var(--border);border-radius:8px;padding:8px 10px;font-size:0.82rem;">
        <textarea id="dirNewBody" rows="4" maxlength="8000" placeholder="Write to them…"
          style="width:100%;box-sizing:border-box;margin-top:8px;background:rgba(0,0,0,0.25);color:var(--text);
                 border:1px solid var(--border);border-radius:8px;padding:9px 10px;
                 font-size:0.82rem;font-family:inherit;resize:vertical;"></textarea>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:8px;">
          <span id="dirNewHint" style="font-size:0.7rem;color:var(--text-gray);">Starts a separate conversation with its own subject.</span>
          <button onclick="window._dirSendNewThread(${userId})"
            style="padding:7px 16px;border-radius:6px;background:rgba(139,92,246,0.25);
                   border:1px solid rgba(139,92,246,0.6);color:#c4b5fd;
                   font-size:0.78rem;font-weight:600;cursor:pointer;">Send</button>
        </div>
      </div>`;
  };

  window._dirSendNewThread = async function (userId) {
    const subj = document.getElementById('dirNewSubject');
    const body = document.getElementById('dirNewBody');
    const hint = document.getElementById('dirNewHint');
    if (!body || !body.value.trim()) {
      if (hint) { hint.textContent = 'Write something first.'; hint.style.color = '#fbbf24'; }
      return;
    }
    try {
      const res = await window.apiPostSafe(`/api/admin/users/${userId}/threads`,
        { subject: subj ? subj.value : '', body: body.value });
      window._dirCommsOpenId = (res.threads || [])[0] ? res.threads[0].id : null;
      await window._dirLoadComms(userId);
    } catch (e) {
      if (hint) { hint.textContent = e.message || 'Could not send.'; hint.style.color = '#fca5a5'; }
    }
  };

  window._dirSendReply = async function (threadId, userId) {
    const body = document.getElementById(`dirReplyBody_${threadId}`);
    const hint = document.getElementById(`dirReplyHint_${threadId}`);
    if (!body || !body.value.trim()) {
      if (hint) { hint.textContent = 'Write something first.'; hint.style.color = '#fbbf24'; }
      return;
    }
    try {
      await window.apiPostSafe(`/api/admin/threads/${threadId}/messages`, { body: body.value });
      window._dirCommsOpenId = threadId;
      await window._dirLoadComms(userId);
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

  window._dirDeleteThread = function (threadId, userId) {
    const go = async () => {
      try {
        await window.apiDeleteSafe(`/api/admin/threads/${threadId}`);
      } catch (e) {
        _confirmError(e.message || 'Could not delete. Please try again.');
        return;                                   // leave the dialog up to retry
      }
      if (window.closeAllModals) window.closeAllModals();
      if (window._dirCommsOpenId === threadId) window._dirCommsOpenId = null;
      await window._dirLoadComms(userId);
    };
    // The site's own modal, not the browser's — gf-modals.js is already
    // loaded on admin.html. Native confirm() is also the one dialog the
    // user cannot style, and it sits on top of the detail modal looking
    // like it came from somewhere else.
    if (window.showConfirm) {
      const ov = window.showConfirm(
        'Delete conversation',
        'This removes the conversation and every message in it. It cannot be undone.',
        go, null,
        { tone: 'warning', confirmLabel: 'Delete', confirmStyle: 'danger' });
      // `.modal-overlay` sits at z-index 10000 and the detail modal at
      // 10009, so the confirmation opens *behind* the panel that raised it
      // and the page just looks frozen. Raise it above its opener.
      if (ov && ov.style) ov.style.zIndex = '10020';
      return;
    }
    if (confirm('Delete this conversation and every message in it?')) go();
  };

  // ── Admin transfer-owner (bypasses team-member requirement) ─────────────
  // Any user in the system can be the target — the Directory tab's Users
  // sub-tab already holds the full user list (cached). We build a dropdown
  // from that cache; if it hasn't loaded yet, fetch it inline.
  window._dirAdminTransferOwner = async function (entityType, entityId) {
    // Close the detail modal first so we don't stack two modals — the
    // detail modal's backdrop-click handler would fire when the user
    // clicks inside the transfer modal.
    const _dm = document.getElementById('dirDetailModal');
    if (_dm) _dm.remove();
    // Look up the entity name from the cached state (avoids inline
    // JSON-encoded name in the onclick attribute, which breaks the
    // double-quoted onclick when the name contains quotes).
    const typeKey = entityType === 'venue' ? 'venues' : 'artists';
    const entityRow = (state[typeKey] && state[typeKey].data || []).find(r => r.id === entityId) || {};
    const entityName = entityRow.venue_name || entityRow.name || (entityType + ' #' + entityId);
    // Ensure users list is loaded so the picker has options.
    if (!state.users.data.length) await window._dirLoad('users', false);
    const users = state.users.data.filter(u => u.id).sort((a, b) =>
      String(a.email || '').localeCompare(String(b.email || ''))
    );
    if (!users.length) {
      window.showStyledModal('No users', '<p style="margin:0;">No users in the directory to transfer to.</p>',
        [{ text: 'OK', style: 'primary' }], { size: 'sm', tone: 'error' });
      return;
    }
    const options = users.map(u => {
      const name = ((u.first_name || '') + ' ' + (u.last_name || '')).trim();
      const label = (name ? name + ' — ' : '') + (u.email || 'user #' + u.id);
      return `<option value="${u.id}">${esc(label)}</option>`;
    }).join('');
    const body =
      `<p style="margin:0 0 10px;">Force-transfer <strong style="color:var(--cyan);">${esc(entityName || (entityType + ' #' + entityId))}</strong> to a different owner. The current owner keeps <strong>admin</strong> team access; the new owner gets full control.</p>` +
      `<label style="display:block;font-size:0.8rem;color:var(--text-gray);margin-bottom:6px;">New owner</label>` +
      `<select id="_dirTransferSelect" style="width:100%;padding:10px 12px;border-radius:8px;border:1px solid rgba(255,255,255,0.2);background:rgba(255,255,255,0.05);color:var(--text);font-size:0.95rem;">${options}</select>` +
      `<p style="margin:12px 0 0;font-size:0.78rem;color:var(--text-gray);font-style:italic;">Admin override. Logged to admin_audit_log.</p>`;

    window.showStyledModal(
      '⚡ Transfer Ownership (Admin)',
      body,
      [
        { text: 'Cancel', style: 'ghost' },
        {
          text: 'Transfer', style: 'primary',
          onClick: async () => {
            const sel = document.getElementById('_dirTransferSelect');
            const newOwnerId = sel ? parseInt(sel.value, 10) : 0;
            if (!newOwnerId) return;
            try {
              const res = await fetch(`/api/admin/${entityType}/${entityId}/transfer-owner`, {
                method: 'POST', credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ new_owner_user_id: newOwnerId })
              });
              let b = null; try { b = await res.json(); } catch (_) {}
              if (!res.ok) {
                window.showStyledModal('Transfer failed',
                  `<p style="margin:0;">${esc((b && b.detail) || ('HTTP ' + res.status))}</p>`,
                  [{ text: 'OK', style: 'primary' }], { size: 'sm', tone: 'error' });
                return;
              }
              // Full reload so Directory tab + counters everywhere refresh.
              window.location.reload();
            } catch (_e) {
              window.showStyledModal('Network error',
                '<p style="margin:0;">Could not reach the server.</p>',
                [{ text: 'OK', style: 'primary' }], { size: 'sm', tone: 'error' });
            }
          }
        },
      ],
      { tone: 'warning' }
    );
  };

  // ── Sub-tab switching ────────────────────────────────────────────────────
  window.switchDirectorySubTab = function (name) {
    activeType = name;
    const container = document.getElementById('directory-tab');
    if (!container) return;
    container.querySelectorAll('.ps-subtab').forEach(b => b.classList.remove('active'));
    container.querySelectorAll('.ps-subtab-content').forEach(c => c.classList.remove('active'));
    const btn = container.querySelector('.ps-subtab[onclick*="' + name + '"]');
    if (btn) btn.classList.add('active');
    const panel = document.getElementById('directory-' + name);
    if (panel) panel.classList.add('active');
    window._dirLoad(name, false);
  };

  // Called by switchTab('directory') in admin.html. Load ALL three
  // types in parallel so sub-tab count badges ("Artists (127)") populate
  // immediately — otherwise the two inactive tabs would sit at "(–)"
  // until clicked. Cached responses keep sub-tab switches instant.
  // 2026-08-13: also force the Users sub-tab to be the active one on
  // every tab entry (was persisting whichever sub-tab the admin last
  // clicked). Snap-back-to-Users matches the requested default.
  window._dirActivate = function () {
    const container = document.getElementById('directory-tab');
    if (container) {
      container.querySelectorAll('.ps-subtab').forEach(b => b.classList.remove('active'));
      container.querySelectorAll('.ps-subtab-content').forEach(c => c.classList.remove('active'));
      const btn = container.querySelector('.ps-subtab[onclick*="users"]');
      if (btn) btn.classList.add('active');
      const panel = document.getElementById('directory-users');
      if (panel) panel.classList.add('active');
      activeType = 'users';
    }
    Promise.all([
      window._dirLoad('users',   false),
      window._dirLoad('artists', false),
      window._dirLoad('venues',  false),
    ]);
  };

  function capitalize(s) { return s.charAt(0).toUpperCase() + s.slice(1); }
})();


// Flip a venue between live and test. Test venues stay fully usable for an
// admin — the point is to exercise the real booking and payment flow — but
// they vanish from the public pages and from every non-admin's gig list.
window._dirToggleTestVenue = async function (venueId, makeTest, btn, box) {
  var original = btn ? btn.textContent : "";
  if (btn) { btn.disabled = true; btn.textContent = "Saving\u2026"; }
  if (box) box.disabled = true;
  try {
    var data = await window.apiPutSafe("/api/admin/venues/" + venueId + "/test-flag",
                                       { is_test: makeTest });
    if (window.showToast) window.showToast(data.message);
    // Repaint from the server's answer rather than from what was clicked.
    if (window._dirLoad) await window._dirLoad("venues", true);
    else window.location.reload();
  } catch (e) {
    // Put the control back the way it was — a checkbox left ticked after a
    // failed save claims the venue is hidden when it isn't.
    if (btn) { btn.disabled = false; btn.textContent = original; }
    if (box) { box.checked = !makeTest; box.disabled = false; }
    alert((e && e.message) || "Couldn't change that.");
  }
};
