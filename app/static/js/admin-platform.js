// ── Global admin modal/toast helpers ─────────────────────────────────────────

window._adminToast = function(msg, color) {
  const t = document.createElement('div');
  t.style.cssText = 'position:fixed;bottom:24px;left:50%;transform:translateX(-50%);background:#1a2235;border:1px solid ' + (color || 'var(--border)') + ';border-radius:8px;padding:10px 22px;color:' + (color || 'var(--cyan)') + ';font-size:0.82rem;font-weight:600;z-index:99999;box-shadow:0 4px 20px rgba(0,0,0,0.4);pointer-events:none;';
  t.textContent = msg;
  document.body.appendChild(t);
  setTimeout(function() { t.remove(); }, 2800);
};

window._adminConfirm = function(opts) {
  var title = opts.title || '';
  var titleColor = opts.titleColor || 'var(--text-white)';
  var body = opts.body || '';
  var cancelLabel = opts.cancelLabel || 'Cancel';
  var confirmLabel = opts.confirmLabel !== undefined ? opts.confirmLabel : 'Confirm';
  var confirmColor = opts.confirmColor || 'rgba(6,182,212,0.25)';
  var onConfirm = opts.onConfirm;
  var onCancel = opts.onCancel;

  var id = '_adminConfirmModal';
  var existing = document.getElementById(id);
  if (existing) existing.remove();

  var ccBorder = confirmColor.replace(/,[\d.]+\)$/, ',0.5)');
  var ccText = confirmColor.indexOf('239,68') > -1 ? '#f87171'
             : confirmColor.indexOf('245,158') > -1 ? '#fbbf24'
             : confirmColor.indexOf('16,185') > -1 ? '#34d399'
             : 'var(--cyan)';

  var confirmBtnHtml = confirmLabel
    ? '<button id="' + id + '_confirm" style="padding:8px 22px;background:' + confirmColor + ';border:1px solid ' + ccBorder + ';border-radius:6px;color:' + ccText + ';font-size:0.8rem;font-weight:700;cursor:pointer;">' + confirmLabel + '</button>'
    : '';

  var backdrop = document.createElement('div');
  backdrop.id = id;
  backdrop.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.72);z-index:10000;display:flex;align-items:center;justify-content:center;padding:20px;box-sizing:border-box;';
  backdrop.innerHTML =
    '<div style="background:#1a2235;border:1px solid var(--border);border-radius:10px;padding:28px 32px;max-width:420px;width:100%;box-shadow:0 20px 60px rgba(0,0,0,0.5);">' +
      '<div style="font-size:1rem;font-weight:700;color:' + titleColor + ';margin-bottom:12px;">' + title + '</div>' +
      '<div style="font-size:0.83rem;color:var(--text-gray);line-height:1.6;margin-bottom:22px;">' + body + '</div>' +
      '<div style="display:flex;gap:10px;justify-content:center;">' +
        '<button id="' + id + '_cancel" style="padding:8px 20px;background:transparent;border:1px solid rgba(255,255,255,0.15);border-radius:6px;color:var(--text-gray);font-size:0.8rem;cursor:pointer;">' + cancelLabel + '</button>' +
        confirmBtnHtml +
      '</div>' +
    '</div>';

  document.body.appendChild(backdrop);
  backdrop.addEventListener('click', function(e) { if (e.target === backdrop) { backdrop.remove(); if (onCancel) onCancel(); } });
  document.getElementById(id + '_cancel').onclick = function() { backdrop.remove(); if (onCancel) onCancel(); };
  var confirmBtn = document.getElementById(id + '_confirm');
  if (confirmBtn) confirmBtn.onclick = function() { backdrop.remove(); if (onConfirm) onConfirm(); };
  return backdrop;
};

/**
 * admin-platform.js
 * Platform Settings tab — Email Settings, Payment Settings, Venue Overrides,
 * Data Section (users/artists/venues/gigs bubbles), Accounting tab trigger.
 */

(function () {

  // Show/hide the amber "no default meeting URL set" warning under the
  // Demo Pipeline settings header. Called after loadSettings populates
  // the field AND on every blur/input of the URL field so the banner
  // disappears the instant admin types a value in.
  function _updateDemoMeetingUrlWarn() {
    var warn = document.getElementById('demoMeetingUrlWarn');
    var input = document.getElementById('demoMeetingUrl');
    if (!warn || !input) return;
    warn.style.display = (input.value || '').trim() ? 'none' : 'block';
  }
  window._updateDemoMeetingUrlWarn = _updateDemoMeetingUrlWarn;
  document.addEventListener('DOMContentLoaded', function () {
    var input = document.getElementById('demoMeetingUrl');
    if (input) {
      input.addEventListener('input', _updateDemoMeetingUrlWarn);
      // Initial state after DOM is ready but before loadSettings runs —
      // loadSettings will re-call this once the value is populated.
      _updateDemoMeetingUrlWarn();
    }
  });

  // ── Data Section (ps-stat bubbles) ─────────────────────────────────────────
  let _dsType    = '';
  let _dsData    = [];
  let _dsFiltered = [];
  let _dsPage    = 1;
  const DS_PER_PAGE = 20;

  window.toggleDataSection = async function (type) {
    const section = document.getElementById('dataSection');
    const title   = document.getElementById('dataTitle');
    const search  = document.getElementById('searchInput');

    if (_dsType === type && section && section.style.display !== 'none') {
      section.style.display = 'none';
      _dsType = '';
      return;
    }

    _dsType = type;
    if (section) section.style.display = '';
    if (search)  search.value = '';

    const labels = { users: 'Users', artists: 'Artists', venues: 'Venues', gigs: 'Gigs', booked_gigs: 'Booked Gigs' };
    if (title) title.textContent = labels[type] || type;

    const endpoint = `/api/admin/${type === 'booked_gigs' ? 'gigs' : type}`;
    const container = document.getElementById('dataTableContainer');
    if (container) container.innerHTML = '<div style="color:var(--text-gray);padding:20px;text-align:center;">Loading…</div>';

    try {
      const r = await fetch(endpoint, { credentials: 'include' });
      if (!r.ok) throw new Error(await r.text());
      let rawData = await r.json();
      // Use local date (not UTC) so today's gigs always appear
      const _now = new Date();
      const today = _now.getFullYear() + '-'
        + String(_now.getMonth() + 1).padStart(2, '0') + '-'
        + String(_now.getDate()).padStart(2, '0');
      if (type === 'booked_gigs') {
        _dsData = rawData.filter(g => g.status === 'booked' && g.date >= today);
      } else if (type === 'gigs') {
        _dsData = rawData.filter(g => ['open','booked','pending_contract'].includes(g.status) && g.date >= today);
      } else {
        _dsData = rawData;
      }
      // Init default sort for this type
      const defCols = DS_COLS[type];
      if (defCols) {
        const defCol = defCols.find(d => d[2]);  // find defaultSort=true
        if (defCol) {
          _dsSort = { col: defCol[0], dir: defCol[3] || 'asc' };
        } else {
          _dsSort = { col: null, dir: 'asc' };
        }
      } else {
        _dsSort = { col: null, dir: 'asc' };
      }
      _dsFiltered = [..._dsData];
      _dsPage = 1;
      _applyFilterSort();
      renderDsTable();
    } catch (e) {
      if (container) container.innerHTML = `<div style="color:#ef4444;padding:20px;">Error: ${e.message}</div>`;
    }
  };

  // Sort state per type
  let _dsSort = { col: null, dir: 'asc' };

  // Column definitions per type: [key, label, defaultSort, defaultDir]
  const DS_COLS = {
    users: [
      ['last_name',    'Last Name',   true,  'asc'],
      ['first_name',   'First Name',  false, 'asc'],
      ['email',        'Email',       false, 'asc'],
      ['artist_count', 'Artists',     false, 'asc'],
      ['venue_count',  'Venues',      false, 'asc'],
      ['created_at',   'Joined',      false, 'desc'],
    ],
    artists: [
      ['name',         'Artist Name', true,  'asc'],
      ['artist_type',  'Type',        false, 'asc'],
      ['city',         'City',        false, 'asc'],
      ['state',        'State',       false, 'asc'],
      ['owner_email',  'Email',       false, 'asc'],
      ['created_at',   'Joined',      false, 'desc'],
    ],
    venues: [
      ['venue_name',   'Venue Name',  true,  'asc'],
      ['city',         'City',        false, 'asc'],
      ['state',        'State',       false, 'asc'],
      ['owner_email',  'Email',       false, 'asc'],
      ['created_at',   'Joined',      false, 'desc'],
    ],
    gigs: [
      ['date',         'Date',        true,  'asc'],
      ['start_time',   'Time',        false, 'asc'],
      ['venue_name',   'Venue',       false, 'asc'],
      ['artist_name',  'Artist',      false, 'asc'],
      ['status',       'Status',      false, 'asc'],
      ['pay_dollars',  'Pay',         false, 'desc'],
    ],
    booked_gigs: [
      ['date',         'Date',        true,  'asc'],
      ['start_time',   'Time',        false, 'asc'],
      ['venue_name',   'Venue',       false, 'asc'],
      ['artist_name',  'Artist',      false, 'asc'],
      ['pay_dollars',  'Pay',         false, 'desc'],
    ],
  };

  window.dsSortBy = function(col) {
    if (_dsSort.col === col) {
      _dsSort.dir = _dsSort.dir === 'asc' ? 'desc' : 'asc';
    } else {
      _dsSort.col = col;
      // default dir: desc for dates/pay, asc for names
      const isDesc = ['date','created_at','pay_dollars','last_login'].includes(col);
      _dsSort.dir = isDesc ? 'asc' : 'asc';  // user can toggle after
    }
    _dsPage = 1;
    _applyFilterSort();
    renderDsTable();
  };

  function _applyFilterSort() {
    const q = (document.getElementById('searchInput')?.value || '').toLowerCase();
    let data = q
      ? _dsData.filter(row => Object.values(row).some(v => v && String(v).toLowerCase().includes(q)))
      : [..._dsData];

    if (_dsSort.col) {
      const col = _dsSort.col;
      const dir = _dsSort.dir === 'asc' ? 1 : -1;
      data.sort((a, b) => {
        let va = a[col] ?? '';
        let vb = b[col] ?? '';
        if (col === 'date' || col === 'created_at' || col === 'last_login') {
          va = va ? new Date(va).getTime() : 0;
          vb = vb ? new Date(vb).getTime() : 0;
          return (va - vb) * dir;
        }
        if (col === 'pay_dollars') {
          return (Number(va) - Number(vb)) * dir;
        }
        return String(va).toLowerCase().localeCompare(String(vb).toLowerCase()) * dir;
      });
    }
    _dsFiltered = data;
  }

  function renderDsTable() {
    const container = document.getElementById('dataTableContainer');
    const pageInfo  = document.getElementById('pageInfo');
    const prevBtn   = document.getElementById('prevBtn');
    const nextBtn   = document.getElementById('nextBtn');
    if (!container) return;

    const totalPages = Math.max(1, Math.ceil(_dsFiltered.length / DS_PER_PAGE));
    if (_dsPage > totalPages) _dsPage = totalPages;
    const slice = _dsFiltered.slice((_dsPage - 1) * DS_PER_PAGE, _dsPage * DS_PER_PAGE);

    if (pageInfo) pageInfo.textContent = `Page ${_dsPage} of ${totalPages} (${_dsFiltered.length})`;
    if (prevBtn)  prevBtn.disabled = _dsPage <= 1;
    if (nextBtn)  nextBtn.disabled = _dsPage >= totalPages;

    if (!slice.length) {
      container.innerHTML = '<div style="color:var(--text-gray);padding:20px;text-align:center;">No results</div>';
      return;
    }

    const cols = DS_COLS[_dsType];
    if (!cols) {
      // Fallback: generic display
      const keys = Object.keys(slice[0]);
      const th = keys.map(k => `<th style="padding:6px 10px;text-align:left;font-size:0.7rem;color:var(--text-gray);border-bottom:1px solid var(--border);white-space:nowrap;">${k}</th>`).join('');
      const rows = slice.map(row => '<tr>' + keys.map(k => {
        const v = row[k]; const d = v == null ? '' : String(v);
        return `<td style="padding:5px 10px;font-size:0.75rem;border-bottom:1px solid rgba(255,255,255,0.04);white-space:nowrap;max-width:220px;overflow:hidden;text-overflow:ellipsis;">${esc(d)}</td>`;
      }).join('') + '</tr>').join('');
      container.innerHTML = `<table style="width:100%;border-collapse:collapse;"><thead><tr>${th}</tr></thead><tbody>${rows}</tbody></table>`;
      return;
    }

    const thStyle = 'padding:6px 10px;text-align:left;font-size:0.7rem;color:var(--text-gray);border-bottom:1px solid var(--border);white-space:nowrap;cursor:pointer;user-select:none;';
    const th = cols.map(([key, label]) => {
      const arrow = _dsSort.col === key ? (_dsSort.dir === 'asc' ? ' ▲' : ' ▼') : '';
      return `<th style="${thStyle}" onclick="dsSortBy('${key}')">${label}${arrow}</th>`;
    }).join('');
    // Jul 21 2026: Users drill-down grows a trailing trash column that
    // fires a full cascade delete. Only the 'users' section has it — the
    // other types (artists / venues / gigs) already have their own
    // delete paths in the venue/artist-facing UIs.
    const showDelete = (_dsType === 'users');
    const trashHead = showDelete
      ? '<th style="padding:6px 4px;text-align:center;font-size:0.7rem;color:var(--text-gray);border-bottom:1px solid var(--border);white-space:nowrap;"></th>'
      : '';

    const _fmt12h = (t) => {
      if (!t) return '';
      const parts = String(t).substring(0,5).split(':');
      let h = parseInt(parts[0]), m = parts[1] || '00';
      const ampm = h >= 12 ? 'PM' : 'AM';
      h = h % 12 || 12;
      return h + ':' + m + ' ' + ampm;
    };
    const tdStyle = 'padding:5px 10px;font-size:0.75rem;border-bottom:1px solid rgba(255,255,255,0.04);white-space:nowrap;max-width:220px;overflow:hidden;text-overflow:ellipsis;';
    const rows = slice.map(row => {
      const cells = cols.map(([key]) => {
        let v = row[key] ?? '';
        if ((key === 'date' || key === 'created_at') && v) v = String(v).substring(0, 10);
        if (key === 'start_time') v = _fmt12h(v);
        if (key === 'pay_dollars' && v !== '') v = '$' + v;
        if (key === 'is_admin') v = v ? '✓' : '';
        return `<td style="${tdStyle}">${esc(String(v))}</td>`;
      }).join('');
      let trashCell = '';
      if (showDelete) {
        const uid = parseInt(row.id, 10) || 0;
        const email = String(row.email || '').replace(/'/g, "\\'").replace(/"/g, '&quot;');
        trashCell = `<td style="padding:5px 4px;text-align:center;border-bottom:1px solid rgba(255,255,255,0.04);">
          <button onclick="window.adminDeleteUser(${uid}, '${email}')"
                  title="Force-delete this user (cascades to their artists / venues)"
                  style="background:transparent;border:0;color:#94a3b8;font-size:0.85rem;cursor:pointer;padding:2px 6px;border-radius:4px;line-height:1;"
                  onmouseover="this.style.color='#fca5a5';this.style.background='rgba(239,68,68,0.1)';"
                  onmouseout="this.style.color='#94a3b8';this.style.background='transparent';">🗑</button>
        </td>`;
      }
      return '<tr>' + cells + trashCell + '</tr>';
    }).join('');

    container.innerHTML = `<table style="width:100%;border-collapse:collapse;"><thead><tr>${th}${trashHead}</tr></thead><tbody>${rows}</tbody></table>`;
  }

  // Force-delete a user from the Users drill-down. Two-step confirm
  // (branded modal → then a "type DELETE" text guard) because this
  // action cascades to every artist/venue the user owns.
  window.adminDeleteUser = function(userId, email) {
    if (!userId) return;
    const doDelete = async () => {
      try {
        const res = await fetch('/api/admin/users/' + userId,
                                 { method: 'DELETE', credentials: 'include' });
        let body = null;
        try { body = await res.json(); } catch (_) {}
        if (!res.ok) {
          if (window.showStyledModal) {
            window.showStyledModal('Could not delete',
              '<p style="margin:0;font-size:0.9rem;color:var(--text-gray,#94a3b8);">' +
                esc((body && body.detail) || ('HTTP ' + res.status)) + '</p>',
              [{ text: 'OK', style: 'ghost' }], { size: 'sm', tone: 'error' });
          } else {
            alert('Delete failed: ' + ((body && body.detail) || res.status));
          }
          return;
        }
        // Full page reload so every surface (Platform Settings
        // drill-down, Directory tab Users sub-tab, dashboard counters,
        // etc.) reflects the delete without partial state drift.
        // Delete is destructive + rare — one reload is the simplest
        // correct thing.
        window.location.reload();
      } catch (_e) {
        if (window.showStyledModal) {
          window.showStyledModal('Network error',
            '<p style="margin:0;font-size:0.9rem;color:var(--text-gray,#94a3b8);">Could not reach the server.</p>',
            [{ text: 'OK', style: 'ghost' }], { size: 'sm', tone: 'error' });
        }
      }
    };
    // First confirm — explain the blast radius.
    if (window.showStyledModal) {
      window.showStyledModal('Delete user?',
        '<p style="margin:0 0 12px;color:var(--text-gray,#94a3b8);font-size:0.9rem;line-height:1.5;">' +
          'Permanently delete <strong style="color:var(--text,#e5e7eb);">' + esc(email || ('user #' + userId)) + '</strong>?' +
        '</p>' +
        '<p style="margin:0 0 8px;color:var(--text-gray,#94a3b8);font-size:0.82rem;line-height:1.5;">' +
          'This cascades to every <strong>artist and venue</strong> they own — including booked gigs (counterparties will be notified), contracts, flyers, W-9 data, reviews, and media. ' +
          '<strong style="color:#fca5a5;">Cannot be undone.</strong>' +
        '</p>' +
        '<p style="margin:0;color:var(--text-gray,#94a3b8);font-size:0.78rem;line-height:1.5;font-style:italic;">' +
          'Blocked if any transaction is still charged/pending — refund those first.' +
        '</p>',
        [
          { text: 'Keep it', style: 'ghost' },
          { text: '🗑 Delete', style: 'danger', onClick: function () { doDelete(); } },
        ], { size: 'sm', tone: 'error' });
    } else {
      if (confirm('DELETE user "' + email + '" and all their artists/venues? Cannot be undone.')) doDelete();
    }
  };

  // Search box wired via oninput in HTML
  window.filterDsSearch = function (val) {
    _dsPage = 1;
    _applyFilterSort();
    renderDsTable();
  };

  window.changePage = function (dir) {
    _dsPage += dir;
    renderDsTable();
  };

  // Wire up search input (in case oninput="filterDsSearch(this.value)" isn't set in HTML)
  document.addEventListener('DOMContentLoaded', function () {
    const si = document.getElementById('searchInput');
    if (si && !si.getAttribute('oninput')) {
      si.addEventListener('input', function () { window.filterDsSearch(this.value); });
    }
  });

  // ── Load stat bubble counts ────────────────────────────────────────────────
  async function loadDashboardStats() {
    try {
      const [users, artists, venues, gigs] = await Promise.all([
        fetch('/api/admin/users',   { credentials: 'include' }).then(r => r.ok ? r.json() : []),
        fetch('/api/admin/artists', { credentials: 'include' }).then(r => r.ok ? r.json() : []),
        fetch('/api/admin/venues',  { credentials: 'include' }).then(r => r.ok ? r.json() : []),
        fetch('/api/admin/gigs',    { credentials: 'include' }).then(r => r.ok ? r.json() : []),
      ]);
      const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
      set('totalUsers',   users.length);
      set('totalArtists', artists.length);
      set('totalVenues',  venues.length);
      set('totalGigs',    gigs.length);
      set('bookedGigs',   gigs.filter(g => g.status === 'booked').length);
    } catch (e) { console.error('loadDashboardStats:', e); }
  }

  // ── Server Health ──────────────────────────────────────────────────────────
  window.loadServerHealth = async function() {
    try {
      const r = await fetch('/api/admin/system-health', { credentials: 'include' });
      if (!r.ok) return;
      const d = await r.json();

      const panel   = document.getElementById('serverHealthPanel');
      const alerts  = document.getElementById('serverAlerts');
      const warns   = document.getElementById('serverWarnings');
      if (!panel) return;
      panel.style.display = '';

      // ── Alerts ──────────────────────────────────────────────────────────
      if (d.alerts && d.alerts.length) {
        alerts.style.display = '';
        alerts.innerHTML = d.alerts.map(a =>
          `<div style="background:rgba(239,68,68,0.1);border:1px solid rgba(239,68,68,0.4);border-radius:7px;padding:10px 14px;font-size:0.82rem;color:#fca5a5;margin-bottom:6px;">
            ${a}
            ${d.upgrade_path ? `<div style="margin-top:6px;font-size:0.75rem;color:#f87171;">💡 ${d.upgrade_path}</div>` : ''}
          </div>`
        ).join('');
      } else {
        alerts.style.display = 'none';
        alerts.innerHTML = '';
      }

      // ── Warnings ────────────────────────────────────────────────────────
      if (d.warnings && d.warnings.length) {
        warns.style.display = '';
        warns.innerHTML = d.warnings.map(w =>
          `<div style="background:rgba(245,158,11,0.08);border:1px solid rgba(245,158,11,0.35);border-radius:7px;padding:10px 14px;font-size:0.82rem;color:#fcd34d;margin-bottom:6px;">${w}</div>`
        ).join('');
      } else {
        warns.style.display = 'none';
        warns.innerHTML = '';
      }

      // ── Metric bars ─────────────────────────────────────────────────────
      function _bar(pct, label) {
        const col = pct >= 90 ? '#ef4444' : pct >= 70 ? '#f59e0b' : '#22c55e';
        return `<span style="display:inline-flex;align-items:center;gap:6px;">
          <span style="color:var(--text-muted);font-size:0.7rem;">${label}</span>
          <span style="display:inline-block;width:60px;height:6px;background:rgba(255,255,255,0.1);border-radius:3px;overflow:hidden;">
            <span style="display:block;width:${pct}%;height:100%;background:${col};border-radius:3px;transition:width .3s;"></span>
          </span>
          <span style="color:${col};font-weight:600;">${pct}%</span>
        </span>`;
      }

      const mem  = document.getElementById('shMemBar');
      const cpu  = document.getElementById('shCpuBar');
      const disk = document.getElementById('shDiskBar');
      const db   = document.getElementById('shDbBar');
      const red  = document.getElementById('shRedisBar');
      const dbt  = document.getElementById('shDbType');

      if (mem && d.memory_pct !== null)
        mem.innerHTML = _bar(d.memory_pct, `RAM ${d.memory_used_mb}/${d.memory_total_mb}MB`);
      if (cpu && d.cpu_pct !== null)
        cpu.innerHTML = _bar(d.cpu_pct, 'CPU');
      if (disk && d.disk_pct !== null)
        disk.innerHTML = _bar(d.disk_pct, 'Disk');
      if (db) {
        if (d.db_size_mb !== null)
          db.innerHTML = `<span style="color:var(--text-muted);font-size:0.7rem;">DB</span> <span style="color:var(--text);font-size:0.78rem;">${d.db_size_mb}MB</span>`;
        else
          db.innerHTML = '';
      }
      if (red)
        red.innerHTML = d.redis
          ? `<span style="color:#22c55e;font-size:0.78rem;">● Redis</span>`
          : `<span style="color:#f59e0b;font-size:0.78rem;">● Redis offline</span>`;
      if (dbt)
        dbt.innerHTML = d.db_type === 'postgresql'
          ? `<span style="color:#22c55e;font-size:0.78rem;">● PostgreSQL</span>`
          : `<span style="color:#f59e0b;font-size:0.78rem;">● SQLite</span>`;

      const wkEl = document.getElementById('shWorkers');
      if (wkEl && d.workers)
        wkEl.innerHTML = `<span style="color:var(--text-muted);font-size:0.7rem;">Workers</span> <span style="color:var(--text);font-size:0.78rem;">${d.workers}</span>`;

      // ── Upgrade nudge in metrics bar ─────────────────────────────────────
      const existingNudge = document.getElementById('_shUpgradeNudge');
      if (existingNudge) existingNudge.remove();
      if (d.upgrade_recommended && d.upgrade_path) {
        const nudge = document.createElement('div');
        nudge.id = '_shUpgradeNudge';
        nudge.style.cssText = 'width:100%;margin-top:8px;padding-top:8px;border-top:1px solid rgba(255,255,255,0.08);font-size:0.75rem;color:#fcd34d;';
        nudge.innerHTML = `💡 <strong>Upgrade recommended:</strong> ${d.upgrade_path}`;
        document.getElementById('serverMetrics').appendChild(nudge);
      }

    } catch(e) { console.error('loadServerHealth:', e); }
  };

  // ── Email Settings ──────────────────────────────────────────────────────────
  // 2026-07-25: autoSaveSettings is gated on a "loaded" flag set after the
  // initial GET populates the inputs. Prevents the race where a blur (or a
  // stray autofill) fires before the fetch resolves, snapshots empty inputs,
  // and PUTs empty strings for every email/SMTP/demo field at once. That
  // race actually happened on 2026-07-21 (audit log row #82) and wiped 15
  // settings in one shot.
  // Renders which transport mail actually leaves through, and which Zoho
  // account owns each sending identity. Reads live state from the server
  // rather than describing it statically, so it can't drift out of date.
  function renderMailTransport(t) {
    const el = document.getElementById('mailTransportStatus');
    if (!el) return;
    if (!t || t.mode !== 'zoho_api') {
      el.innerHTML =
        '<span style="color:#f59e0b;font-weight:600;">⚠ SMTP fallback</span> ' +
        '<span style="color:var(--text-muted);">— no Zoho credentials found in .env. ' +
        'Outbound mail will fail on this server, because DigitalOcean blocks SMTP.</span>';
      return;
    }
    const accts = t.accounts || [];
    const rows = accts.map(a => {
      const ok = a.ok && a.sends_as;
      const mark  = ok ? '<span style="color:#22c55e;">●</span>'
                       : '<span style="color:#ef4444;">●</span>';
      const addr  = ok ? a.sends_as
                       : '<span style="color:#ef4444;">unreachable — check credentials</span>';
      return '<div style="margin:2px 0 0 14px;font-family:monospace;font-size:0.75rem;">' +
             mark + ' ' + a.name + ' → ' + addr + '</div>';
    }).join('');
    const bad = accts.filter(a => !(a.ok && a.sends_as)).length;
    const head = bad
      ? '<span style="color:#f59e0b;font-weight:600;">Zoho Mail API — ' + bad + ' account(s) failing</span>'
      : '<span style="color:#22c55e;font-weight:600;">✓ Zoho Mail API</span>';
    el.innerHTML = head +
      ' <span style="color:var(--text-muted);">(' + accts.length + ' sending identit' +
      (accts.length === 1 ? 'y' : 'ies') + ')</span>' + rows;
  }

  window._settingsLoaded = false;
  async function loadEmailSettings() {
    try {
      const r = await fetch('/api/admin/settings', { credentials: 'include' });
      if (!r.ok) return;
      const d = await r.json();
      const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = v || ''; };
      set('automatedEmailMode', d.automated_email_mode || 'hold');
      if (typeof gfPaintMailModeNote === 'function') gfPaintMailModeNote();
      set('openGigDigestFrequency', d.open_gig_digest_frequency || 'weekly');
      set('weeklyDigestWeekday', d.weekly_digest_weekday || '0');
      set('artistDigestEnabled', d.open_gig_daily_digest_enabled || 'true');
      set('artistDigestHour',    d.open_gig_daily_digest_hour || '6');
      set('venueDigestEnabled',  d.venue_weekly_digest_enabled || 'true');
      set('venueDigestHour',     d.venue_weekly_digest_hour || '6');
      if (typeof gfPaintDigestNote === 'function') gfPaintDigestNote();
      set('platformEmailFromName', d.platform_email_from_name);
      set('platformEmail',         d.platform_email);
      set('platformSmtpServer',    d.platform_smtp_server);
      set('platformSmtpPort',      d.platform_smtp_port);
      set('supportEmailFromName',  d.support_email_from_name);
      set('supportEmail',          d.support_email);
      set('supportSmtpServer',     d.support_smtp_server);
      set('supportSmtpPort',       d.support_smtp_port);
      set('adminAlertEmail',       d.admin_alert_email);
      set('farBookingAlertMiles',  d.far_booking_alert_miles);
      renderMailTransport(d.mail_transport);
      // Demo pipeline — notify address + default video-call URL.
      set('demoRequestAdminEmail', d.demo_request_admin_email);
      set('demoMeetingUrl',        d.demo_meeting_url);
      _updateDemoMeetingUrlWarn();
      // Rate limits — integer requests/minute per IP. See backend/rate_limiter.py
      // for the callable getters that read these live (30s TTL, plus immediate
      // invalidation on PUT in admin.py).
      set('rateLogin',         d.rate_login);
      set('rateSignup',        d.rate_signup);
      set('ratePasswordReset', d.rate_password_reset);
      set('rateSupport',       d.rate_support);
      set('rateEmailSend',     d.rate_email_send);
      set('rateAffTrack',      d.rate_aff_track);
      // Part 10p Phase 3: bounce-check fields. Password is masked as dots from
      // the API so we don't overwrite the real value with the mask on next save —
      // the PUT endpoint skips any value starting with "•".
      const cb = document.getElementById('bounceCheckEnabled');
      if (cb) cb.checked = !!d.bounce_check_enabled;
      const bs = document.getElementById('bounceCheckSource');
      if (bs) bs.value = d.bounce_check_source || 'platform';
      if (typeof window.updateBounceSourceUI === 'function') window.updateBounceSourceUI();
      const tx = document.getElementById('textingEnabled');
      if (tx) tx.checked = !!d.texting_enabled;
      set('bounceImapServer',   d.bounce_check_imap_server);
      set('bounceImapPort',     d.bounce_check_imap_port);
      set('bounceImapUsername', d.bounce_check_imap_username);
      set('bounceImapPassword', d.bounce_check_imap_password);
      // Show "last run" status line if the scheduler has ever polled
      const statusEl = document.getElementById('bounceCheckStatus');
      if (statusEl) {
        if (d.bounce_check_last_run_at) {
          statusEl.textContent = 'Last poll: ' + d.bounce_check_last_run_at + ' — ' + (d.bounce_check_last_result || 'n/a');
        } else {
          statusEl.textContent = 'Never polled. Click "Test & Poll Now" to verify your IMAP config.';
        }
      }
      // Fields populated — safe to let autoSaveSettings write from now on.
      window._settingsLoaded = true;
    } catch (e) { console.error('loadEmailSettings:', e); }
  }

  // Part 10p Phase 3: manual trigger for the bounce-inbox poll. Hits the same
  // code path the scheduler runs every 30 minutes; result is shown inline.
  // Show / hide the Custom IMAP username + password cells based on the
  // Credentials Source dropdown. When using Platform or Support email
  // credentials, those cells aren't needed (backend reuses the chosen
  // account's stored creds). 'custom' reveals them for a separate inbox.
  window.updateBounceSourceUI = function () {
    const sel  = document.getElementById('bounceCheckSource');
    const uCol = document.getElementById('bounceCheckCustomCredsCol');
    const pCol = document.getElementById('bounceCheckCustomCredsRow');
    const isCustom = sel && sel.value === 'custom';
    if (uCol) uCol.style.display = isCustom ? '' : 'none';
    if (pCol) pCol.style.display = isCustom ? '' : 'none';
  };

  window.bounceCheckTestNow = async function () {
    const statusEl = document.getElementById('bounceCheckStatus');
    if (statusEl) {
      statusEl.style.color = 'var(--text-gray)';
      statusEl.textContent = 'Saving settings…';
    }
    // Race fix: a user may toggle the enable checkbox or type IMAP creds and
    // immediately click Test before autoSaveSettings's debounced PUT has flushed.
    // Force a save NOW so the server tests against the values currently in the
    // form, not the last-saved snapshot.
    try {
      if (typeof window.autoSaveSettings === 'function') {
        await window.autoSaveSettings();
      }
    } catch (_) { /* non-fatal — try the test anyway */ }
    if (statusEl) statusEl.textContent = 'Polling IMAP…';
    try {
      const r = await fetch('/api/admin/bounce-check/run-now', {
        method: 'POST', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
      });
      if (!r.ok) {
        const b = await r.json().catch(() => ({}));
        throw new Error(b.detail || ('HTTP ' + r.status));
      }
      const d = await r.json();
      if (statusEl) {
        if (d.reason === 'disabled') {
          statusEl.style.color = '#fbbf24';
          statusEl.textContent = 'Bounce polling is disabled — flip the checkbox above to enable.';
        } else if (d.reason && d.reason !== 'disabled') {
          statusEl.style.color = '#ef4444';
          statusEl.textContent = '✗ ' + d.reason;
        } else {
          statusEl.style.color = '#22c55e';
          statusEl.textContent = `✓ Scanned ${d.scanned}, bounced ${d.bounced}, skipped ${d.skipped}, errors ${d.errors}.`;
        }
      }
      // Refresh "last run" timestamp from the freshly-written settings
      setTimeout(loadEmailSettings, 200);
    } catch (err) {
      if (statusEl) {
        statusEl.style.color = '#ef4444';
        statusEl.textContent = '✗ ' + (err.message || 'Test failed');
      }
    }
  };

  window.autoSaveSettings = async function () {
    // 2026-07-25 wipe-prevention: refuse to fire until loadEmailSettings has
    // populated the inputs. A blur before the initial GET returns would
    // otherwise snapshot empty inputs and blank every stored setting.
    if (!window._settingsLoaded) return;
    // Only include a field if its element is present. Password fields
    // additionally skip when showing the placeholder mask (either the
    // backend "•" marker or an empty box + the input renderer's own dots).
    const push = (payload, id, key, opts) => {
      opts = opts || {};
      const el = document.getElementById(id);
      if (!el) return;
      const v = String(el.value || '').trim();
      if (opts.isPassword && (v === '' || v.startsWith('•'))) return;
      payload[key] = v;
    };
    const payload = {};
    push(payload, 'automatedEmailMode',    'automated_email_mode');
    push(payload, 'openGigDigestFrequency', 'open_gig_digest_frequency');
    push(payload, 'weeklyDigestWeekday',    'weekly_digest_weekday');
    push(payload, 'artistDigestEnabled',    'open_gig_daily_digest_enabled');
    push(payload, 'artistDigestHour',       'open_gig_daily_digest_hour');
    push(payload, 'venueDigestEnabled',     'venue_weekly_digest_enabled');
    push(payload, 'venueDigestHour',        'venue_weekly_digest_hour');
    push(payload, 'platformEmailFromName', 'platform_email_from_name');
    push(payload, 'platformEmail',         'platform_email');
    push(payload, 'platformSmtpServer',    'platform_smtp_server');
    push(payload, 'platformSmtpPort',      'platform_smtp_port');
    push(payload, 'supportEmailFromName',  'support_email_from_name');
    push(payload, 'supportEmail',          'support_email');
    push(payload, 'supportSmtpServer',     'support_smtp_server');
    push(payload, 'supportSmtpPort',       'support_smtp_port');
    push(payload, 'adminAlertEmail',       'admin_alert_email');
    // Demo pipeline — include always (clearing the field IS the way to
    // clear the stored value), but only if the element exists.
    push(payload, 'demoRequestAdminEmail', 'demo_request_admin_email');
    push(payload, 'demoMeetingUrl',        'demo_meeting_url');
    // Legacy shim: some downstream code still expects the raw `get` closure.
    // Dollar inputs are `type="text"` so they can display a thousands
    // separator, which means the value read here may be "1,500". The PUT
    // endpoint does float(value) and would 400 on the comma, so strip it on
    // the way out for any field marked data-money.
    const get = id => {
      const el = document.getElementById(id);
      if (!el) return '';
      const raw = el.value.trim();
      return (el.dataset && el.dataset.money) ? raw.replace(/,/g, '') : raw;
    };
    const _farMi = get('farBookingAlertMiles');
    if (_farMi !== '') payload.far_booking_alert_miles = _farMi;
    // Rate limits — only include if the field has a value. The PUT endpoint
    // rejects non-positive-integers with a 400, so an empty field stays untouched.
    [
      ['rateLogin',         'rate_login'],
      ['rateSignup',        'rate_signup'],
      ['ratePasswordReset', 'rate_password_reset'],
      ['rateSupport',       'rate_support'],
      ['rateEmailSend',     'rate_email_send'],
      ['rateAffTrack',      'rate_aff_track'],
    ].forEach(([id, key]) => {
      const v = get(id);
      if (v !== '') payload[key] = v;
    });
    // Part 10p Phase 3: bounce-check fields. Checkbox always sends true/false;
    // text fields only sent when non-blank (so blanking a field doesn't wipe
    // the stored value unintentionally — clear via empty string explicitly if
    // the user actually clears it).
    const cb = document.getElementById('bounceCheckEnabled');
    if (cb) payload.bounce_check_enabled = cb.checked ? 'true' : 'false';
    // Credentials source — picks where the bounce poller logs in.
    // 'platform' / 'support' reuse the corresponding email account's
    // username + password (no duplicate entry). 'custom' falls through
    // to the manual bounce_check_imap_username / _password fields.
    const bs = document.getElementById('bounceCheckSource');
    if (bs) payload.bounce_check_source = bs.value || 'platform';
    // Texting (SMS) master switch — admin-only toggle that gates all
    // user-facing SMS UI site-wide. See /api/public/texting-status for
    // the public read endpoint the frontend uses to hide the SMS section.
    const tx = document.getElementById('textingEnabled');
    if (tx) payload.texting_enabled = tx.checked ? 'true' : 'false';
    [
      ['bounceImapServer',   'bounce_check_imap_server'],
      ['bounceImapPort',     'bounce_check_imap_port'],
      ['bounceImapUsername', 'bounce_check_imap_username'],
      ['bounceImapPassword', 'bounce_check_imap_password'],
    ].forEach(([id, key]) => {
      const el = document.getElementById(id);
      if (!el) return;
      const v = el.value || '';
      // Never overwrite the real password with the masked placeholder dots.
      if (key === 'bounce_check_imap_password' && v.startsWith('•')) return;
      payload[key] = v;
    });
    try {
      await fetch('/api/admin/settings', {
        method: 'PUT', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      flashSaved('autoSaveIndicator');
    } catch (e) { console.error('autoSaveSettings:', e); }
  };

  // ── Payment Settings ───────────────────────────────────────────────────────
  window.loadPaymentSettings = async function () {
    try {
      const r = await fetch('/api/admin/payment-settings', { credentials: 'include' });
      if (!r.ok) return;
      const d = await r.json();

      // Test Mode removed (Jul 1 2026): payments are always live.
      const mirror = document.getElementById('paymentStatusMirror');
      if (mirror) {
        mirror.textContent = '✅ Live Payments';
        mirror.style.color = '#10b981';
      }

      const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = v || ''; };
      set('stripePublishableKey', d.admin_stripe_publishable_key);
      set('stripeSecretKey',      d.admin_stripe_secret_key);
      set('stripeWebhookSecret',  d.admin_stripe_webhook_secret);
      set('platformFeeVenuePercent',  d.platform_fee_venue_percent);
      set('platformFeeArtistPercent', d.platform_fee_artist_percent);
      set('platformFeePercent',   d.platform_fee_percent);
      set('platformMinFee',       d.platform_min_fee);
      set('platformMaxFee',       d.platform_max_fee);
      set('platformFeeTiers',          d.platform_fee_tiers);
      set('platformFeeMinMargin',      d.platform_fee_min_margin);
      set('stripeConnectFeePercent',   d.stripe_connect_fee_percent);
      set('stripeConnectPerPayoutFee', d.stripe_connect_per_payout_fee);
      set('stripeProcessingFeePercent', d.stripe_processing_fee_percent);
      set('stripePerTransactionFee',    d.stripe_per_transaction_fee);
      set('selfPayFlatFee',    d.self_pay_flat_fee);
      set('selfPayFeePercent', d.self_pay_fee_percent);
      set('selfPayBillingDay', d.self_pay_billing_day);
      set('selfPayMinInvoice', d.self_pay_min_invoice);
      (function (v) {
        var el = document.getElementById('selfPayBillingEnabled');
        // Unset means ON: the fees are owed either way, and a switch that
        // defaults to "never collect" is how they went unbilled before.
        if (el) el.checked = String(v == null ? 'true' : v).toLowerCase() !== 'false';
      })(d.self_pay_billing_enabled);
      (function (t) {
        var flat = document.getElementById('selfPayFeeTypeFlat');
        var pct = document.getElementById('selfPayFeeTypePercent');
        // Default to flat when unset — never to a percentage of a
        // number GigsFill cannot verify.
        if (flat) flat.checked = (t !== 'percent');
        if (pct) pct.checked = (t === 'percent');
      })(d.self_pay_fee_type);
      if (window.gfSelfPayReadout) window.gfSelfPayReadout();
      // Settings have landed — rebuild the schedule rows and reprice
      // the preview from them.
      if (window.gfFeeScheduleSync) window.gfFeeScheduleSync();
      set('paymentDelayDays',     d.payment_processing_delay_days);


      const hour = document.getElementById('paymentProcessingHour');
      if (hour && d.payment_processing_hour) hour.value = d.payment_processing_hour;

      // 2026-09-29 (ACH). Checkbox, not a text field — everything else here
      // is a value, this is a rail being switched on.
      const achEl = document.getElementById('achPaymentsEnabled');
      if (achEl) {
        const v = String(d.ach_payments_enabled || '').trim().toLowerCase();
        achEl.checked = ['1', 'true', 'yes', 'on'].includes(v);
      }
    } catch (e) { console.error('loadPaymentSettings:', e); }
  };

  function _syncDerivedTotal() {
    const n = id => {
      const el = document.getElementById(id);
      const v = el ? parseFloat(el.value) : NaN;
      return isNaN(v) ? 0 : v;
    };
    const tot = document.getElementById('platformFeePercent');
    if (tot) {
      // Round to kill float noise: 7.5 + 2.5 must read 10, not 9.999999.
      tot.value = String(Math.round(
        (n('platformFeeVenuePercent') + n('platformFeeArtistPercent')) * 1000) / 1000);
    }
  }
  ['platformFeeVenuePercent', 'platformFeeArtistPercent'].forEach(function (id) {
    document.addEventListener('input', function (e) {
      if (e.target && e.target.id === id) _syncDerivedTotal();
    });
  });

  window.autoSavePaymentSettings = async function () {
    // Dollar inputs are `type="text"` so they can display a thousands
    // separator, which means the value read here may be "1,500". The PUT
    // endpoint does float(value) and would 400 on the comma, so strip it on
    // the way out for any field marked data-money.
    const get = id => {
      const el = document.getElementById(id);
      if (!el) return '';
      const raw = el.value.trim();
      return (el.dataset && el.dataset.money) ? raw.replace(/,/g, '') : raw;
    };
    // Test Mode removed (Jul 1 2026): no longer sends payments_enabled.
    const payload = {};
    // Only include fee fields if they have a non-empty value — prevents wiping DB values
    // when user hasn't opened the Payment subtab yet and fields are blank
    // The total is derived server-side from these two, so it is never sent.
    const venuePct  = get('platformFeeVenuePercent');
    const artistPct = get('platformFeeArtistPercent');
    const minFee     = get('platformMinFee');
    // platformMaxFee and platformFeePercent were removed from the UI on
    // 2026-11-07. `get` returns '' for a missing element, so these simply
    // stop being sent and the stored values are left alone — but be explicit
    // rather than relying on that.
    const maxFee     = document.getElementById('platformMaxFee') ? get('platformMaxFee') : '';
    // The fee schedule. Sent even when BLANK — unlike the numeric fields
    // above, an empty tier string is a meaningful choice ("go back to the
    // flat percentage"), so skipping it would make the box impossible to
    // clear from the UI.
    const tiers      = get('platformFeeTiers');
    // Removed from the UI 2026-11-07; the server-side default stands.
    const minMargin  = document.getElementById('platformFeeMinMargin')
                         ? get('platformFeeMinMargin') : '';
    const connPct    = get('stripeConnectFeePercent');
    const connFixed  = get('stripeConnectPerPayoutFee');
    const cardPct    = get('stripeProcessingFeePercent');
    const cardFixed  = get('stripePerTransactionFee');
    const spType     = (document.getElementById('selfPayFeeTypePercent') || {}).checked
                         ? 'percent' : 'flat';
    const spFlat     = get('selfPayFlatFee');
    const spPct      = get('selfPayFeePercent');
    const spDay      = get('selfPayBillingDay');
    const spMinInv   = get('selfPayMinInvoice');
    const spBillOn   = (document.getElementById('selfPayBillingEnabled') || {}).checked;
    const delayDays  = get('paymentDelayDays');
    const payHour    = get('paymentProcessingHour');
    if (venuePct !== '')    payload.platform_fee_venue_percent     = venuePct;
    if (artistPct !== '')   payload.platform_fee_artist_percent    = artistPct;
    if (minFee !== '')      payload.platform_min_fee               = minFee;
    if (maxFee !== '')      payload.platform_max_fee               = maxFee;
    if (tiers !== null && tiers !== undefined)
                            payload.platform_fee_tiers             = tiers;
    if (minMargin !== '')   payload.platform_fee_min_margin        = minMargin;
    if (connPct !== '')     payload.stripe_connect_fee_percent     = connPct;
    if (connFixed !== '')   payload.stripe_connect_per_payout_fee  = connFixed;
    if (cardPct !== '')     payload.stripe_processing_fee_percent   = cardPct;
    if (cardFixed !== '')   payload.stripe_per_transaction_fee      = cardFixed;
    if (document.getElementById('selfPayFeeTypeFlat'))
                            payload.self_pay_fee_type              = spType;
    if (spDay !== '')       payload.self_pay_billing_day           = spDay;
    if (spMinInv !== '')    payload.self_pay_min_invoice           = spMinInv;
    if (document.getElementById('selfPayBillingEnabled'))
                            payload.self_pay_billing_enabled       = spBillOn ? 'true' : 'false';
    if (spFlat !== '')      payload.self_pay_flat_fee              = spFlat;
    if (spPct !== '')       payload.self_pay_fee_percent           = spPct;
    if (delayDays !== '')   payload.payment_processing_delay_days  = delayDays;
    if (payHour)            payload.payment_processing_hour        = payHour;
    // Only include Stripe keys if they are non-empty and not masked (avoid overwriting with blanks)
    const pub = get('stripePublishableKey');
    const sec = get('stripeSecretKey');
    const whk = get('stripeWebhookSecret');
    if (pub && !pub.startsWith('•')) payload.admin_stripe_publishable_key = pub;
    if (sec && !sec.startsWith('•')) payload.admin_stripe_secret_key      = sec;
    if (whk && !whk.startsWith('•')) payload.admin_stripe_webhook_secret  = whk;
    const achEl = document.getElementById('achPaymentsEnabled');
    if (achEl) payload.ach_payments_enabled = achEl.checked ? '1' : '0';
    try {
      await fetch('/api/admin/payment-settings', {
        method: 'PUT', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      flashSaved('paymentSaveIndicator');
    } catch (e) { console.error('autoSavePaymentSettings:', e); }
  };

  // Test Mode removed (Jul 1 2026): togglePaymentsEnabled + setToggle
  // are no longer used. Retained as no-ops so any legacy caller
  // (e.g. cached onclick handlers) can't throw.
  window.togglePaymentsEnabled = function () {};
  window.setToggle = function () {};

  // ── Venue Payment Overrides ────────────────────────────────────────────────
  window.loadVenuePaymentOverrides = async function () {
    await Promise.all([loadLetterBar(), searchVenueOverrides('')]);
  };

  window.gfReloadLetterBar = function () { return loadLetterBar(); };

  async function loadLetterBar() {
    const bar = document.getElementById('letterBar');
    if (!bar) return;
    try {
      const r = await fetch('/api/admin/venue-payment-overrides/letters', { credentials: 'include' });
      if (!r.ok) return;
      const letters = await r.json();

      // Which letter is selected is read from state, not from a CSS class.
      // The previous version added `.ltr-active`, which is styled NOWHERE in
      // the codebase — so clicking a letter changed nothing visible — and the
      // bar re-renders on every refresh, which dropped the class regardless.
      const sel = window.__venueLetter || '';
      const SELECTED = 'background:rgba(6,182,212,0.28);border:1px solid var(--cyan);' +
                       'color:#fff;font-weight:700;box-shadow:0 0 7px rgba(6,182,212,0.5);';
      const PLAIN = 'background:rgba(255,255,255,0.04);border:1px solid var(--border);color:var(--text-gray);';
      // The API's `active` flag (letters holding a venue with a payment
      // override) is deliberately NOT painted any more. It kept "V" amber
      // forever — Venue Demo 2 is suspended — which read as a stuck
      // selection, and the Status dropdown answers that question properly.
      // Only the chosen letter is highlighted now; one bar, one meaning.

      let html = `<button data-letter="" onclick="setActiveLetter(this,'')"
        style="padding:2px 7px;font-size:0.7rem;border-radius:4px;cursor:pointer;${sel === '' ? SELECTED : PLAIN}">All</button> `;
      html += letters.map(l => {
        const style = (sel === l.letter) ? SELECTED : PLAIN;
        return `<button data-letter="${l.letter}" onclick="setActiveLetter(this,'${l.letter}')"
          style="padding:2px 7px;font-size:0.7rem;border-radius:4px;cursor:pointer;${style}">${l.letter}</button>`;
      }).join('');

      // Show/Hide Deleted sits at the right-hand end of the letter row:
      // it narrows the same list the letters do, so it belongs with them
      // rather than in the table header.
      const showDel = !!window.__venueShowDeleted;
      html += `<button onclick="toggleDeletedVenues()" id="venueDeletedToggle"
        title="Deleted venues are hidden by default"
        style="margin-left:auto;padding:2px 8px;font-size:0.66rem;border-radius:4px;cursor:pointer;
               background:${showDel ? 'rgba(239,68,68,0.15)' : 'transparent'};
               border:1px solid ${showDel ? 'rgba(239,68,68,0.45)' : 'var(--border)'};
               color:${showDel ? '#ef4444' : 'var(--text-gray)'};">${
          showDel ? 'Hide' : 'Show'} Deleted</button>`;
      bar.innerHTML = html;
    } catch (e) { console.error('loadLetterBar:', e); }
  }

  window.searchVenueOverrides = async function (query, letter) {
    const list = document.getElementById('venueOverrideList');
    const info = document.getElementById('venueResultsInfo');
    if (!list) return;
    list.innerHTML = '<div style="color:var(--text-gray);padding:10px;font-size:0.75rem;">Loading…</div>';
    try {
      const url = letter
        ? `/api/admin/venues/search?letter=${encodeURIComponent(letter)}`
        : query
          ? `/api/admin/venues/search?q=${encodeURIComponent(query)}`
          : '/api/admin/venue-payment-overrides';
      const r = await fetch(url, { credentials: 'include' });
      if (!r.ok) throw new Error(await r.text());
      // `let`, not `const`: the filters below reassign it.
      let venues = await r.json();
      if (info) {
        // Set AFTER filtering, further down — this ran before the deleted
        // rows were removed and so reported 10 when 4 were shown.
        info.style.display = '';
      }
      if (!venues.length) {
        list.innerHTML = '<div style="color:var(--text-gray);padding:10px;font-size:0.75rem;">No venues found</div>';
        return;
      }
      // ── Filter, sort, and the deleted toggle ───────────────────────
      //
      // Sorting and filtering are client-side over the rows already fetched
      // (the endpoint returns the whole list), so no extra round trip. The
      // chosen state lives on `window` because this panel is a tab inside
      // admin.html with no route of its own, and it must survive the
      // re-render that follows every toggle.
      const order = window.__venueSortMode || 'date';
      const statusFilter = window.__venueStatusFilter || 'all';
      const showDeleted = !!window.__venueShowDeleted;

      const rank = v => v.billing_mode === 'self_pay' ? 0
                      : (v.payments_suspended ? 1 : 2);
      const statusOf = v => rank(v) === 0 ? 'self_pay'
                          : (rank(v) === 1 ? 'free_trial' : 'standard');

      const deletedCount = venues.filter(v => v.is_deleted).length;
      if (!showDeleted) venues = venues.filter(v => !v.is_deleted);

      // Counts for the header and the status dropdown: taken after the
      // deleted toggle, so they match what is on screen, but BEFORE the
      // status filter -- a count taken after it would read (0) for every
      // option except the one currently selected, and picking an option
      // would then hide the very rows whose number it quoted.
      const counts = venues.reduce((acc, v) => {
        acc[statusOf(v)]++; return acc;
      }, { self_pay: 0, free_trial: 0, standard: 0 });
      counts.all = venues.length;

      if (statusFilter !== 'all') venues = venues.filter(v => statusOf(v) === statusFilter);

      const byName = (a, b) =>
        String(a.venue_name || '').localeCompare(String(b.venue_name || ''));
      // Newest first is the default: the question this panel answers most
      // often is "who just signed up and how should they be billed?"
      const byDate = (a, b) =>
        String(b.created_at || '').localeCompare(String(a.created_at || '')) || byName(a, b);
      if (order === 'selfpay') venues.sort((a, b) => rank(a) - rank(b) || byDate(a, b));
      else if (order === 'name') venues.sort(byName);
      else venues.sort(byDate);

      // ── Column geometry, defined ONCE ─────────────────────────────
      //
      // The header and the rows previously carried their own copies of these
      // widths and had drifted apart (Status was 126px in the header and
      // 86px in the row), so values sat out from under their labels. Both
      // now read the same constants, and everything is left-aligned except
      // the trailing action button — a column of dates or words reads from
      // its left edge, and that edge has to be the label's edge.
      const COL = {
        // flex-grow, so this cell absorbs every spare pixel in the row and
        // the text inside it gets that room: the name and the
        // "city - state - email" sub-line only ellipsis once the window is
        // genuinely narrow, instead of at a fixed 232px with empty space
        // beside them. Growing here also keeps Added / Self-Pay / Status /
        // button right-justified as one block -- the cell does the job the
        // separate spacer used to do.
        venue:  'flex:1 1 232px;min-width:0;',
        added:  'flex:0 0 auto;width:92px;text-align:left;',
        // Wide enough for the longest label this cell ever holds —
        // "Venue Self-Pay? ($5.00)" — with room to spare. At 196px the
        // price ran into the Status column as soon as self-pay was ticked.
        selfpay:'flex:0 0 auto;width:214px;text-align:left;',
        status: 'flex:0 0 auto;width:104px;text-align:left;',
        // COL.action is worn by the button itself, not a wrapper, so
        // text-align here is the LABEL's alignment: centered. The button
        // lands on the row's right edge because the spacer precedes it.
        action: 'flex:0 0 auto;width:128px;text-align:center;',
      };

      const caret = m => order === m ? ' &#9660;' : '';
      // "$5.00 per booking" -> "$5.00";  "5% of gig pay" -> "5%"
      const shortPrice = t => String(t || '')
        .replace(/\s+per booking$/, '').replace(/\s+of gig pay$/, '');
      const hdr = `
        <div style="display:flex;align-items:center;gap:10px;padding:5px 10px;
                    border-bottom:1px solid rgba(255,255,255,0.12);
                    font-size:0.63rem;color:var(--text-gray);text-transform:uppercase;
                    letter-spacing:0.04em;position:sticky;top:0;background:#12131c;z-index:2;">
          <span style="${COL.venue}cursor:pointer;" onclick="setVenueSort('name')"
                title="Sort by venue name">Venue${caret('name')}</span>
          <span style="${COL.added}cursor:pointer;" onclick="setVenueSort('date')"
                title="Sort by when the venue was added">Added${caret('date')}</span>
          <span style="${COL.selfpay}cursor:pointer;" onclick="setVenueSort('selfpay')"
                title="Sort self-pay venues to the top">Self-Pay${caret('selfpay')}
            <span style="text-transform:none;letter-spacing:0;">(${counts.self_pay})</span></span>
          <span style="${COL.status}text-transform:none;letter-spacing:0;">
            <select onchange="setVenueStatusFilter(this.value)" title="Filter by billing status"
                    style="width:100%;padding:2px 4px;font-size:0.63rem;border-radius:4px;background:#15161f;
                           color:var(--text-white);border:1px solid rgba(255,255,255,0.18);cursor:pointer;">
              <option value="all"${statusFilter === 'all' ? ' selected' : ''}>All (${counts.all})</option>
              <option value="standard"${statusFilter === 'standard' ? ' selected' : ''}>Standard (${counts.standard})</option>
              <option value="free_trial"${statusFilter === 'free_trial' ? ' selected' : ''}>Free Trial (${counts.free_trial})</option>
              <option value="self_pay"${statusFilter === 'self_pay' ? ' selected' : ''}>Self-Pay (${counts.self_pay})</option>
            </select>
          </span>
          <span style="${COL.action}"></span>
        </div>`;

      if (info) {
        const bits = [`${venues.length} venue${venues.length !== 1 ? 's' : ''}`];
        if (!showDeleted && deletedCount) bits.push(`${deletedCount} deleted hidden`);
        if (statusFilter !== 'all') bits.push('filtered');
        info.textContent = bits.join(' · ');
        info.style.display = '';
      }

      if (!venues.length) {
        list.innerHTML = hdr +
          '<div style="color:var(--text-gray);padding:12px;font-size:0.72rem;">' +
          'No venues match this filter.</div>';
        return;
      }

      list.innerHTML = hdr + venues.map(v => {
        const suspended = v.payments_suspended;
        // Self-pay also suspends payments, so `suspended` alone cannot tell
        // the two apart — reading it as "free trial" labelled self-pay venues
        // wrongly on first render.
        const selfPay = v.billing_mode === 'self_pay';
        // Suspended WITHOUT self_pay is a free trial: no payments, no fee.
        const freeTrial = suspended && !selfPay;
        const sub = [v.city, v.state, v.owner_email].filter(Boolean).join(' · ');
        return `
          <div style="display:flex;align-items:center;gap:10px;padding:7px 10px;border-bottom:1px solid rgba(255,255,255,0.05);">
            <span style="${COL.venue}">
              <span style="font-size:0.78rem;color:${v.is_deleted ? 'var(--text-gray)' : 'var(--text-white)'};font-weight:500;${v.is_deleted ? 'text-decoration:line-through;' : ''}">${window.esc ? window.esc(v.venue_name || '') : (v.venue_name || '')}</span>
              ${sub ? `<span style="display:block;font-size:0.65rem;color:var(--text-gray);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${window.esc ? window.esc(sub) : sub}</span>` : ''}
              ${suspended && v.notes ? `<span style="display:block;font-size:0.63rem;color:#f59e0b;font-style:italic;margin-top:1px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${window.esc ? window.esc(v.notes) : v.notes}</span>` : ''}
            </span>
            <!-- Restored to the original Free Trial status + button on
                 2026-11-09. The three-way <select> that briefly replaced it
                 crowded the row and buried the free-trial action. Self-pay
                 is a separate checkbox instead: it is an independent fact
                 about a venue, not a third value of the same field. -->
            <span style="${COL.added}font-size:0.66rem;color:var(--text-gray);white-space:nowrap;font-variant-numeric:tabular-nums;">${
              v.created_at ? String(v.created_at).slice(0, 10) : '—'}</span>
            <!-- On a free trial GigsFill handles no payments and charges
                 nothing, so "self-pay" has nothing to add — the checkbox is
                 omitted rather than shown inert. The cell keeps its width so
                 the column still lines up down the list. -->
            ${v.is_deleted ? `<span style="${COL.selfpay}font-size:0.63rem;color:var(--text-gray);font-style:italic;white-space:nowrap;">deleted venue</span>`
              : freeTrial ? `<span style="${COL.selfpay}font-size:0.63rem;color:var(--text-gray);font-style:italic;white-space:nowrap;">n/a on free trial</span>` : `
            <label title="Venue pays its artists directly; GigsFill bills only the platform fee set in Payment Settings above."
                   style="display:flex;align-items:center;gap:5px;font-size:0.68rem;white-space:nowrap;cursor:pointer;${COL.selfpay}color:${selfPay ? '#34d399' : 'var(--text-gray)'};">
              <input type="checkbox" ${selfPay ? 'checked' : ''}
                     onchange="setVenueSelfPay(${v.id}, this.checked, this.dataset.vname)"
                     data-vname="${window.escAttr ? window.escAttr(v.venue_name || '') : (v.venue_name||'')}"
                     style="margin:0;cursor:pointer;">
              Venue Self-Pay?${selfPay && v.self_pay_price ? ` <span style="color:var(--text-gray);">(${
                // "$5.00 per booking" / "5% of gig pay" are right for the
                // settings readout but too long beside a checkbox — the
                // trailing words pushed the label into the Status column.
                window.esc ? window.esc(shortPrice(v.self_pay_price)) : shortPrice(v.self_pay_price)})</span>` : ''}
            </label>`}
            <span style="font-size:0.7rem;white-space:nowrap;${COL.status}color:${
              selfPay ? '#34d399' : (suspended ? '#f59e0b' : 'var(--text-gray)')};">${
              selfPay ? '💳 Self-Pay' : (suspended ? '🎟 Free Trial' : 'Standard')}</span>
            <button ${selfPay || v.is_deleted ? 'disabled' : ''} onclick="toggleVenueOverride(${v.id}, ${!suspended}, this.dataset.vname)" data-vname="${window.escAttr ? window.escAttr(v.venue_name || '') : (v.venue_name||'')}"
              title="${v.is_deleted ? 'This venue is deleted — billing settings would apply to nothing.' : (selfPay ? 'Untick Venue Self-Pay? first — a venue cannot be both self-pay (a fee accrues) and free trial (no fee).' : '')}"
              style="white-space:nowrap;padding:3px 10px;font-size:0.7rem;border-radius:5px;${COL.action}
                     cursor:${selfPay || v.is_deleted ? 'not-allowed' : 'pointer'};opacity:${selfPay || v.is_deleted ? '0.35' : '1'};
                     background:${suspended ? 'rgba(239,68,68,0.15)' : 'rgba(245,158,11,0.15)'};
                     border:1px solid ${suspended ? 'rgba(239,68,68,0.4)' : 'rgba(245,158,11,0.4)'};
                     color:${suspended ? '#ef4444' : '#f59e0b'};">
              ${freeTrial ? 'Remove Free Trial' : 'Set Free Trial'}
            </button>
          </div>`;
      }).join('');
    } catch (e) {
      list.innerHTML = `<div style="color:#ef4444;padding:10px;font-size:0.75rem;">Error: ${e.message}</div>`;
    }
  };

  async function _refreshVenueList() {
    await loadLetterBar();
    const search = document.getElementById('venueOverrideSearch');
    const q = search ? search.value.trim() : '';
    await window.searchVenueOverrides(q, window.__venueLetter || '');
  }

  window.toggleVenueOverride = async function (venueId, suspend, venueName) {
    const name = venueName || 'This venue';
    if (suspend) {
      window._adminConfirm({
        title: '🎟 Set Free Trial',
        titleColor: '#f59e0b',
        body: '<strong style="color:var(--text-white);">' + name + '</strong> will have automated payments suspended.',
        cancelLabel: 'Cancel',
        confirmLabel: '✓ Enable Free Trial',
        confirmColor: 'rgba(245,158,11,0.25)',
        onConfirm: async function() {
          const inp = document.getElementById('_ftNote');
          const notes = inp ? inp.value.trim() : '';
          try {
            const r = await fetch('/api/admin/venue-payment-overrides', {
              method: 'POST', credentials: 'include',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ venue_id: venueId, payments_suspended: true, notes: notes })
            });
            if (!r.ok) throw new Error(await r.text());
            await _refreshVenueList();
          } catch (e) { window._adminToast('Error: ' + e.message, 'rgba(239,68,68,0.8)'); }
        }
      });
      // Inject notes input below the body text
      setTimeout(function() {
        const bd = document.querySelector('#_adminConfirmModal div[style*="line-height:1.6"]');
        if (bd && !document.getElementById('_ftNote')) {
          const d = document.createElement('div');
          d.style.cssText = 'margin-top:12px;';
          d.innerHTML = '<label style="font-size:0.72rem;color:var(--text-gray);display:block;margin-bottom:4px;">Notes (optional)</label>' +
            '<input id="_ftNote" type="text" placeholder="e.g. Free trial through June 2026" ' +
            'style="width:100%;padding:8px 10px;background:#0f1624;border:1px solid var(--border);border-radius:6px;color:var(--text-white);font-size:0.78rem;box-sizing:border-box;">';
          bd.parentNode.insertBefore(d, bd.nextSibling);
          document.getElementById('_ftNote').focus();
        }
      }, 40);
    } else {
      window._adminConfirm({
        title: '🔓 Remove Free Trial',
        titleColor: '#06b6d4',
        body: 'Remove free trial from <strong style="color:var(--text-white);">' + name + '</strong>?<br><br>Automated payments will resume.',
        cancelLabel: 'Keep Free Trial',
        confirmLabel: '✓ Remove Free Trial',
        confirmColor: 'rgba(239,68,68,0.25)',
        onConfirm: async function() {
          try {
            const r = await fetch('/api/admin/venue-payment-overrides', {
              method: 'POST', credentials: 'include',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ venue_id: venueId, payments_suspended: false })
            });
            if (!r.ok) throw new Error(await r.text());
            await _refreshVenueList();
          } catch (e) { window._adminToast('Error: ' + e.message, 'rgba(239,68,68,0.8)'); }
        }
      });
    }
  };

  // Wire venue search input
  document.addEventListener('DOMContentLoaded', function () {
    const vs = document.getElementById('venueOverrideSearch');
    if (vs && !vs.getAttribute('oninput')) {
      vs.addEventListener('input', function () {
        // Typing drops the letter filter and repaints the bar, so the
        // highlight cannot claim a letter that is no longer applied.
        if (window.__venueLetter) { window.__venueLetter = ''; loadLetterBar(); }
        window.searchVenueOverrides(this.value.trim());
      });
    }
  });


  window.setActiveLetter = async function(btn, letter) {
    window.__venueLetter = letter || '';
    // Clicking a letter clears the text search — they are two ways of
    // narrowing the same list and would otherwise fight.
    const si = document.getElementById('venueOverrideSearch');
    if (si) si.value = '';
    await loadLetterBar();                       // repaint the highlight
    await window.searchVenueOverrides('', window.__venueLetter);
  };

  // ── Helpers ────────────────────────────────────────────────────────────────
  window.flashSaved = function flashSaved(id) {
    const el = document.getElementById(id);
    if (!el) return;
    el.style.opacity = '1';
    clearTimeout(el._t);
    el._t = setTimeout(() => { el.style.opacity = '0'; }, 2000);
  }

  // ── Init on platform / serverstats tab open ────────────────────────────────
  // Hook into switchTab. As of 2026-08-13 the Server Health metrics and
  // Site Status toggle strip live under their own "Server Stats" tab
  // (see admin.html #serverstats-tab). loadServerHealth() only paints
  // when Server Stats is opened; loadSiteStatusToggles() still fires on
  // Platform Settings too because it also pre-populates the Payment
  // Settings form fields (avoids the blank-fields-wipe-DB bug).
  const _origSwitchTab = window.switchTab;
  if (typeof _origSwitchTab === 'function') {
    window.switchTab = function (tab) {
      _origSwitchTab(tab);
      if (tab === 'platform') {
        loadDashboardStats();
        loadEmailSettings();
        loadSiteStatusToggles();
        // Payment settings load when user clicks Payment subtab (via switchPsTab)
      }
      if (tab === 'serverstats') {
        loadServerHealth();
        loadSiteStatusToggles();
      }
    };
  }

  // ── Site Status Toggles ───────────────────────────────────────────────────────
  // Quick-access toggles in the status strip at the top of Platform Settings.

  async function loadSiteStatusToggles() {
    try {
      // Load payment settings — populate the form fields.
      // Test Mode removed (Jul 1 2026): no toggle to sync.
      const pay = await fetch('/api/admin/payment-settings', { credentials: 'include' })
        .then(r => r.ok ? r.json() : {});

      // Pre-populate payment form fields so they're ready when user clicks Payment subtab
      // (avoids the "blank fields wipe DB values" bug)
      const setField = (id, v) => { const el = document.getElementById(id); if (el && v) el.value = v; };
      setField('stripePublishableKey', pay.admin_stripe_publishable_key);
      setField('stripeSecretKey',      pay.admin_stripe_secret_key);
      setField('stripeWebhookSecret',  pay.admin_stripe_webhook_secret);
      setField('platformFeeVenuePercent',  pay.platform_fee_venue_percent);
      setField('platformFeeArtistPercent', pay.platform_fee_artist_percent);
      setField('platformFeePercent',   pay.platform_fee_percent);
      setField('platformMinFee',       pay.platform_min_fee);
      setField('platformMaxFee',       pay.platform_max_fee);
      setField('platformFeeTiers',          pay.platform_fee_tiers);
      setField('platformFeeMinMargin',      pay.platform_fee_min_margin);
      setField('stripeConnectFeePercent',   pay.stripe_connect_fee_percent);
      setField('stripeConnectPerPayoutFee', pay.stripe_connect_per_payout_fee);
      setField('stripeProcessingFeePercent', pay.stripe_processing_fee_percent);
      setField('stripePerTransactionFee',    pay.stripe_per_transaction_fee);
      setField('selfPayFlatFee',    pay.self_pay_flat_fee);
      setField('selfPayFeePercent', pay.self_pay_fee_percent);
      setField('selfPayBillingDay', pay.self_pay_billing_day);
      setField('selfPayMinInvoice', pay.self_pay_min_invoice);
      (function (v) {
        var el = document.getElementById('selfPayBillingEnabled');
        if (el) el.checked = String(v == null ? 'true' : v).toLowerCase() !== 'false';
      })(pay.self_pay_billing_enabled);
      (function (t) {
        var flat = document.getElementById('selfPayFeeTypeFlat');
        var pct = document.getElementById('selfPayFeeTypePercent');
        // Default to flat when unset — never to a percentage of a
        // number GigsFill cannot verify.
        if (flat) flat.checked = (t !== 'percent');
        if (pct) pct.checked = (t === 'percent');
      })(pay.self_pay_fee_type);
      if (window.gfSelfPayReadout) window.gfSelfPayReadout();
      // Settings have landed — rebuild the schedule rows and reprice
      // the preview from them.
      if (window.gfFeeScheduleSync) window.gfFeeScheduleSync();
      setField('paymentDelayDays',     pay.payment_processing_delay_days);
      const hour = document.getElementById('paymentProcessingHour');
      if (hour && pay.payment_processing_hour) hour.value = pay.payment_processing_hour;

      // Load affiliate enabled state
      const aff = await fetch('/api/admin/affiliate/settings', { credentials: 'include' })
        .then(r => r.ok ? r.json() : {});
      const affEnabled = aff.affiliate_enabled === 'true' || aff.affiliate_enabled === '1';
      _setQuickToggle('affQuick', affEnabled, 'ON', 'OFF', '#10b981', '#ef4444');

      // Load signups & maintenance from platform settings
      const ps = await fetch('/api/admin/settings', { credentials: 'include' })
        .then(r => r.ok ? r.json() : {});
      const signupsOpen = ps.signups_enabled !== false && ps.signups_enabled !== 'false' && ps.signups_enabled !== '0';
      _setQuickToggle('signups', signupsOpen, 'OPEN', 'CLOSED', '#10b981', '#ef4444', true);
      const maintOn = ps.maintenance_mode === true || ps.maintenance_mode === 'true' || ps.maintenance_mode === '1';
      _setQuickToggle('maint', maintOn, 'ON', 'OFF', '#f59e0b', '#6b7280');
      const maintMsgEl = document.getElementById('maintMessage');
      if (maintMsgEl) maintMsgEl.value = ps.maintenance_message || '';
    } catch(e) { console.error('loadSiteStatusToggles:', e); }
  }

  window._setQuickToggle = function(prefix, enabled, onLabel, offLabel, onColor, offColor, invertTrack) {
    const label = document.getElementById(prefix + 'QuickLabel') || document.getElementById(prefix + 'Label');
    const track = document.getElementById(prefix + 'ToggleTrack') || document.getElementById(prefix + 'Track');
    const thumb = document.getElementById(prefix + 'ToggleThumb') || document.getElementById(prefix + 'Thumb');
    const cb    = document.getElementById(prefix + 'QuickEnabled') || document.getElementById(prefix + 'Enabled');
    if (label) { label.textContent = enabled ? onLabel : offLabel; label.style.color = enabled ? onColor : offColor; }
    if (track) track.style.background = enabled ? onColor : (invertTrack ? offColor : '#333');
    if (thumb) thumb.style.left = enabled ? 'calc(100% - 17px)' : '3px';
    if (cb)    cb.checked = enabled;
  }


  // Also load on DOMContentLoaded since platform is the default active tab
  document.addEventListener('DOMContentLoaded', function () {
    loadDashboardStats();
    loadServerHealth();
    loadEmailSettings();
    loadSiteStatusToggles();
    // ...and the default SUB-tab, which is Payment Settings as of
    // 2026-11-19. Nothing calls `switchTab('platform')` on a page load --
    // the tab is active in the markup -- so the sub-tab's lazy loaders
    // never ran and "Venue Free Trials" came up empty on every refresh.
    //
    // This is not cosmetic. `autoSavePaymentSettings` skips the numeric fee
    // fields when they are blank, precisely so an unopened panel cannot
    // wipe them, but `platform_fee_tiers` is sent even when BLANK on
    // purpose (an empty tier string means "go back to the flat
    // percentage", so skipping it would make the box impossible to
    // clear). An unpopulated default panel plus one Save would therefore
    // have erased the live declining fee schedule. Same for the two
    // self-pay checkboxes, which always send `.checked`.
    //
    // Routed through `switchPsTab` rather than calling the two loaders
    // directly: it is the one place that knows what each sub-tab needs,
    // and it keeps the button highlight, the visible panel and the loaded
    // data from disagreeing.
    if (typeof switchPsTab === 'function') switchPsTab('payment');
  });

})();




window.toggleAffQuick = async function() {
  const enabled = document.getElementById('affQuickEnabled')?.checked;
  _setQuickToggle('affQuick', enabled, 'ON', 'OFF', '#10b981', '#ef4444');
  try {
    const affR = await fetch('/api/admin/affiliate/settings', {
      method: 'PUT', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ affiliate_enabled: enabled ? 'true' : 'false' })
    });
    if (!affR.ok) { window._adminToast('Save failed: ' + affR.status, 'rgba(239,68,68,0.8)'); return; }
    // Mirror to the affiliate settings tab toggle if it exists
    const affCb = document.getElementById('affEnabled');
    const affLabel = document.getElementById('affEnabledLabel');
    const affTrack = document.getElementById('affEnabledTrack');
    const affThumb = document.getElementById('affEnabledThumb');
    if (affCb) affCb.checked = enabled;
    if (affLabel) { affLabel.textContent = enabled ? 'ON' : 'OFF'; affLabel.style.color = enabled ? '#10b981' : '#ef4444'; }
    if (affTrack) affTrack.style.background = enabled ? '#10b981' : '#4b5563';
    if (affThumb) affThumb.style.left = enabled ? '19px' : '3px';
    window.flashSaved('siteStatusSaved');
  } catch(e) { window._adminToast('Save failed: ' + e.message, 'rgba(239,68,68,0.8)'); }
};

window.toggleSignupsEnabled = async function() {
  const enabled = document.getElementById('signupsEnabled')?.checked;
  _setQuickToggle('signups', enabled, 'OPEN', 'CLOSED', '#10b981', '#ef4444', true);
  try {
    const sigR = await fetch('/api/admin/settings', {
      method: 'PUT', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ signups_enabled: enabled ? 'true' : 'false' })
    });
    if (!sigR.ok) { window._adminToast('Save failed: ' + sigR.status, 'rgba(239,68,68,0.8)'); return; }
    window.flashSaved('siteStatusSaved');
    if (!enabled) {
      window._adminToast('⚠ Signups are now CLOSED — new users cannot register', 'rgba(239,68,68,0.8)');
    }
  } catch(e) { window._adminToast('Save failed: ' + e.message, 'rgba(239,68,68,0.8)'); }
};

window.toggleMaintenance = async function() {
  const enabled = document.getElementById('maintEnabled')?.checked;
  _setQuickToggle('maint', enabled, 'ON', 'OFF', '#f59e0b', '#6b7280');
  try {
    const _maintMsg = document.getElementById('maintMessage')?.value || '';
    const maintR = await fetch('/api/admin/settings', {
      method: 'PUT', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ maintenance_mode: enabled ? 'true' : 'false', maintenance_message: _maintMsg })
    });
    if (!maintR.ok) { window._adminToast('Save failed: ' + maintR.status, 'rgba(239,68,68,0.8)'); return; }
    window.flashSaved('siteStatusSaved');
    if (enabled) {
      window._adminToast('🚧 Maintenance mode ON — users will see maintenance page', 'rgba(245,158,11,0.9)');
    }
  } catch(e) { window._adminToast('Save failed: ' + e.message, 'rgba(239,68,68,0.8)'); }
};

window.saveMaintMessage = async function() {
  const msg = document.getElementById('maintMessage')?.value || '';
  try {
    const r = await fetch('/api/admin/settings', {
      method: 'PUT', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ maintenance_message: msg })
    });
    if (!r.ok) { window._adminToast('Save failed: ' + r.status, 'rgba(239,68,68,0.8)'); return; }
    window.flashSaved('siteStatusSaved');
  } catch(e) { window._adminToast('Save failed: ' + e.message, 'rgba(239,68,68,0.8)'); }
};

// Expose flashSaved for the status strip
window._flashSiteStatusSaved = function() { flashSaved('siteStatusSaved'); };

// ── SMTP Test ─────────────────────────────────────────────────────────────────

window.testSmtp = async function () {
  const toEmail  = (document.getElementById('smtpTestEmail')?.value || '').trim();
  const btn      = document.getElementById('smtpTestBtn');
  const resultEl = document.getElementById('smtpTestResult');

  if (!toEmail || !toEmail.includes('@')) {
    if (resultEl) { resultEl.style.color = '#ef4444'; resultEl.textContent = 'Enter a valid email address first.'; }
    return;
  }

  const origText = btn ? btn.textContent : 'Send Test';
  if (btn) { btn.disabled = true; btn.textContent = 'Sending…'; }
  if (resultEl) { resultEl.style.color = 'var(--text-gray)'; resultEl.textContent = 'Sending test email…'; }

  try {
    const r = await fetch('/api/admin/test-smtp', {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ to: toEmail }),
    });
    const d = await r.json();
    if (resultEl) {
      if (d.ok) {
        resultEl.style.color = '#10b981';
        resultEl.textContent = '✓ ' + (d.message || 'Test email sent!');
      } else {
        resultEl.style.color = '#ef4444';
        resultEl.textContent = '✗ ' + (d.error || d.detail || 'Send failed — check SMTP settings.');
      }
    }
  } catch (e) {
    if (resultEl) { resultEl.style.color = '#ef4444'; resultEl.textContent = '✗ Request failed: ' + e.message; }
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = origText; }
  }
};

// ── Show/hide on the password fields ────────────────────────────────────
// These fields are loaded with a mask, never the real value: the GET
// endpoint returns "••••••••" and the PUT skips anything starting with "•"
// so a save cannot overwrite a stored secret with the placeholder. So
// revealing a field that still holds the mask would show dots and teach
// nobody anything — the button says so instead of pretending. Once you
// type a replacement, it shows what you typed, which is the case where
// seeing it actually helps.
window._togglePw = function (id, btn) {
  const el = document.getElementById(id);
  if (!el) return;
  const masked = !el.value || /^[•*]+$/.test(el.value);
  if (masked) {
    let note = btn.parentNode.querySelector('.pw-note');
    if (!note) {
      note = document.createElement('div');
      note.className = 'pw-note';
      note.style.cssText = 'font-size:0.68rem;color:var(--text-muted);margin-top:4px;';
      btn.parentNode.appendChild(note);
    }
    note.textContent = 'Stored value is never sent to the browser. Type a new one to replace it.';
    setTimeout(() => { if (note.parentNode) note.remove(); }, 6000);
    return;
  }
  const showing = el.type === 'text';
  el.type = showing ? 'password' : 'text';
  btn.textContent = showing ? '👁' : '🙈';
  btn.style.opacity = showing ? '0.65' : '1';
};

/* ── Fee schedule editor + live "how we charge" panel ──────────────────
 *
 * The schedule used to be one text box containing "500:10,1500:7,0:5",
 * which is unreadable and was in fact misread. It is rows now; the string
 * is regenerated into the hidden #platformFeeTiers input so the existing
 * save path is untouched.
 *
 * The panel underneath is rendered from GET /api/admin/fee-preview, which
 * prices every sample with the SAME call the booking path makes. Nothing
 * here does fee arithmetic — a second implementation in JavaScript is how
 * the screen starts disagreeing with what venues are charged.
 */
(function () {
  "use strict";

  function esc(v) {
    return String(v == null ? "" : v)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;")
      .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }
  function money(n) {
    return "$" + Number(n).toLocaleString(undefined,
      { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  // Thousands separators in the dollar inputs, so 1500 reads as 1,500.
  // `type="number"` cannot display a comma — the browser rejects the value
  // and the box goes blank — so those fields are `type="text"` with
  // inputmode, and every read strips the separators again.
  function fmt(n) {
    if (n === null || n === undefined || n === "") return "";
    var v = Number(String(n).replace(/[^0-9.\-]/g, ""));
    if (isNaN(v)) return "";
    return v.toLocaleString(undefined, { maximumFractionDigits: 2 });
  }
  function num(v) {
    var n = parseFloat(String(v === null || v === undefined ? "" : v)
                         .replace(/[^0-9.\-]/g, ""));
    return isNaN(n) ? null : n;
  }

  // ── the rows ────────────────────────────────────────────────────────
  // Internal shape: [{upto: <dollars|null>, pct: <number>}], last upto null.

  function parseSpec(spec) {
    var out = [];
    String(spec || "").split(",").forEach(function (part) {
      part = part.trim();
      if (!part) return;
      var bits = part.split(":");
      if (bits.length !== 2) return;
      var upto = num(bits[0]), pct = num(bits[1]);
      if (isNaN(pct)) return;
      out.push({ upto: (!upto || upto <= 0) ? null : upto, pct: pct });
    });
    if (out.length) out[out.length - 1].upto = null;
    return out;
  }

  function toSpec(rows) {
    if (!rows.length) return "";
    return rows.map(function (r, i) {
      var last = i === rows.length - 1;
      return (last || !r.upto ? "0" : String(r.upto)) + ":" + String(r.pct);
    }).join(",");
  }

  var rows = [];

  function render() {
    var host = document.getElementById("feeTierRows");
    if (!host) return;
    if (!rows.length) {
      host.innerHTML = '<div style="color:var(--text-gray);font-size:0.66rem;">' +
        "No schedule — the flat Venue % + Artist % above is used instead." +
        "</div>";
    } else {
      // Each band shows BOTH ends of its range, because one number per row
      // read as a mystery. The LOW end is derived and read-only: it is always
      // where the previous band stopped, so making it editable would allow a
      // gap or an overlap that the fee engine cannot express. The HIGH end is
      // the only threshold you set.
      //
      // Shown as $0 – $1,000 then $1,000 – $2,500 rather than 1,001: these
      // are marginal brackets over continuous dollars, so a $1,000.50 gig has
      // 50c taxed in the second band. There is no gap to skip past, and
      // printing 1,001 would imply one.
      var prev = 0;
      host.innerHTML = rows.map(function (r, i) {
        var last = i === rows.length - 1;
        var lowBox =
          '<span data-tier-low="' + i + '" title="Where the band above stopped — set by that band" ' +
          'style="display:inline-block;padding:5px 7px;width:92px;font-size:0.68rem;text-align:center;' +
          'border:1px dashed rgba(255,255,255,.14);border-radius:5px;color:var(--text-gray);' +
          'background:rgba(255,255,255,0.02);cursor:not-allowed;">$' + fmt(prev) + "</span>";
        var highBox = last
          ? '<span data-tier-derived="1" style="display:inline-block;padding:5px;width:92px;' +
            'border:1px solid transparent;font-size:0.68rem;color:var(--text-white);' +
            'font-weight:600;">and above</span>'
          : '<input type="text" inputmode="numeric" data-money="1" data-tier-upto="' + i +
            '" value="' + esc(fmt(r.upto)) + '" aria-label="band ' + (i + 1) +
            ' upper limit in dollars" style="padding:5px;width:92px;font-size:0.68rem;text-align:center;">';
        if (!last) prev = r.upto || prev;
        return '<div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;' +
            'background:rgba(255,255,255,0.02);border:1px solid rgba(255,255,255,0.07);' +
            'border-radius:6px;padding:5px 8px;">' +
          '<span style="color:var(--text-gray);font-size:0.68rem;min-width:62px;">Band ' + (i + 1) + "</span>" +
          lowBox +
          '<span style="color:var(--text-gray);font-size:0.68rem;">to</span>' +
          // The "$" shows on every row including the last, which reads
          // "$2,500 to $ and above". Keeping the same glyph in the same slot
          // is what makes charge / % / delete line up down the column —
          // hiding it on the last row left everything after it 2px adrift.
          '<span style="color:var(--text-gray);font-size:0.68rem;">$</span>' + highBox +
          '<span style="color:var(--text-gray);font-size:0.68rem;margin-left:8px;">charge</span>' +
          '<input type="number" min="0" max="100" step="0.5" value="' + esc(r.pct) +
            '" data-tier-pct="' + i + '" aria-label="band ' + (i + 1) +
            ' percent" style="padding:5px;width:66px;font-size:0.68rem;text-align:center;">' +
          '<span style="color:var(--text-gray);font-size:0.68rem;">%</span>' +
          (rows.length > 1
            ? '<button type="button" data-tier-del="' + i + '" title="Remove this band" ' +
              'style="margin-left:auto;padding:3px 8px;font-size:0.68rem;background:transparent;border:1px solid rgba(255,255,255,.18);color:var(--text-gray);border-radius:5px;cursor:pointer;">&times;</button>'
            : "") +
          "</div>";
      }).join("");
    }
    var hint = document.getElementById("feeTierHint");
    if (hint) {
      var rising = rows.some(function (r, i) {
        return i > 0 && r.pct > rows[i - 1].pct;
      });
      hint.innerHTML = !rows.length ? "No schedule set."
        : "Bands apply in order, like tax brackets &mdash; a $2,000 gig pays each band on its own slice." +
          (rising ? ' <span style="color:var(--amber,#fbbf24);">Heads up: a later band charges MORE than an earlier one, so bigger gigs pay a higher rate.</span>' : "");
      hint.title = rows.length ? "Stored as: " + toSpec(rows) : "";
    }
    var hidden = document.getElementById("platformFeeTiers");
    if (hidden) hidden.value = toSpec(rows);
    // Whenever a schedule is active, the Venue/Artist % boxes set only who
    // pays — not how much. Say so next to them rather than leaving a field
    // labelled "Venue Fee (%)" that does not set the fee.
    document.querySelectorAll(".fee-split-note").forEach(function (el) {
      el.style.display = rows.length ? "" : "none";
    });
    document.querySelectorAll(".fee-flat-note").forEach(function (el) {
      el.style.display = rows.length ? "none" : "";
    });
  }

  function commit() {
    render();
    if (typeof window.autoSavePaymentSettings === "function") {
      window.autoSavePaymentSettings();
    }
    setTimeout(loadPreview, 400);   // after the save round-trips
  }

  document.addEventListener("input", function (e) {
    var t = e.target;
    if (!t || !t.dataset) return;
    if (t.dataset.tierUpto !== undefined) {
      var i = +t.dataset.tierUpto;
      if (rows[i]) rows[i].upto = num(t.value) || null;
    } else if (t.dataset.tierPct !== undefined) {
      var j = +t.dataset.tierPct;
      if (rows[j]) rows[j].pct = num(t.value) || 0;
    } else { return; }
    var hidden = document.getElementById("platformFeeTiers");
    if (hidden) hidden.value = toSpec(rows);
    // Band N's low end IS band N-1's high end, so it has to move as you
    // type rather than waiting for the save to come back.
    var prev = 0;
    rows.forEach(function (r, i) {
      var low = document.querySelector('[data-tier-low="' + i + '"]');
      if (low) low.textContent = "$" + fmt(prev);
      if (i < rows.length - 1) prev = r.upto || prev;
    });
  });

  document.addEventListener("change", function (e) {
    var t = e.target;
    if (t && t.dataset &&
        (t.dataset.tierUpto !== undefined || t.dataset.tierPct !== undefined)) {
      commit();
    }
  });

  document.addEventListener("click", function (e) {
    var t = e.target;
    if (!t) return;
    if (t.id === "feeTierAdd") {
      // Insert below the unbounded top band, INHERITING its rate, so adding
      // a band changes nothing until a number is edited. Picking a lower
      // rate here produced schedules that rose with gig size — backwards,
      // since the whole point is a discount on bigger gigs.
      var lastUpto = rows.length > 1 ? (rows[rows.length - 2].upto || 0) : 0;
      var next = lastUpto ? lastUpto * 2 : 500;
      var inherit = rows.length ? rows[rows.length - 1].pct : 10;
      rows.splice(Math.max(rows.length - 1, 0), 0, { upto: next, pct: inherit });
      commit();
    } else if (t.id === "feeTierFlat") {
      rows = [{ upto: null, pct: rows.length ? rows[0].pct : 10 }];
      commit();
    } else if (t.dataset && t.dataset.tierDel !== undefined) {
      rows.splice(+t.dataset.tierDel, 1);
      if (rows.length) rows[rows.length - 1].upto = null;
      commit();
    }
  });

  // ── the panel ───────────────────────────────────────────────────────

  function loadPreview() {
    var get = window.apiGetSafe || function (u) {
      return fetch(u, { credentials: "same-origin" }).then(function (r) { return r.json(); });
    };
    get("/api/admin/fee-preview").then(renderPreview).catch(function () {
      var h = document.getElementById("feePreviewHeadline");
      if (h) h.textContent = "Could not load the fee preview.";
    });
  }

  function renderPreview(d) {
    if (!d || !d.samples) return;
    var head = document.getElementById("feePreviewHeadline");
    if (head) {
      head.innerHTML =
        "<strong>" + esc(d.headline) + "</strong> &middot; " + esc(d.who_pays) +
        " &middot; minimum " + money(d.min_fee) +
        (d.max_fee > 0 ? " &middot; promo cap " + money(d.max_fee) : "") +
        (d.percents_are_split_only
          ? '<div style="color:var(--text-gray);margin-top:4px;">The Venue % and Artist % boxes above are only the <em>split</em> while a schedule is set — the schedule decides the amount.</div>'
          : "");
    }
    var v = document.getElementById("feePreviewVerdict");
    if (v) {
      v.innerHTML = d.all_profitable
        ? '<span style="color:#34d399;">&#10003; every gig size profitable &middot; thinnest ' +
          money(d.worst_net) + "</span>"
        : '<span style="color:#f87171;font-weight:700;">&#9888; loses money at some gig sizes (' +
          money(d.worst_net) + ")</span>";
    }
    var t = document.getElementById("feePreviewTable");
    if (t) {
      var th = function (x, al) {
        return '<th style="text-align:' + (al || "right") +
          ';padding:4px 6px;border-bottom:1px solid rgba(255,255,255,.12);' +
          'color:var(--text-gray);font-weight:600;white-space:nowrap;">' + x + "</th>";
      };
      var td = function (x, col) {
        // Right, not centered: these are columns of money and the digits must
        // line up. Only the fee-schedule inputs are centered.
        return '<td style="text-align:right;padding:4px 6px;border-bottom:1px solid rgba(255,255,255,.05);' +
          (col ? "color:" + col + ";" : "") + 'white-space:nowrap;">' + x + "</td>";
      };
      t.innerHTML =
        "<thead><tr>" + th("Gig pay") + th("Our fee") + th("Blended") +
        th("Venue pays") + th("Artist gets") + th("Stripe cost") + th("We keep") +
        "</tr></thead><tbody>" +
        d.samples.map(function (r) {
          return "<tr>" +
            td("<strong>" + money(r.gig_pay) + "</strong>") +
            // The arithmetic under the number, so a blended 8.9% on a
            // schedule of 10 / 7.5 / 5 reads as a sum rather than a mistake.
            td("<strong>" + money(r.fee) + "</strong>" +
               (r.backstop_applied ? " *" : "") +
               ((r.breakdown && r.breakdown.length > 1)
                 ? '<div style="color:var(--text-gray);font-size:0.58rem;font-weight:400;">' +
                   r.breakdown.map(function (x) {
                     return x.percent + "%&times;" + money(x.on).replace(".00", "");
                   }).join(" + ") + "</div>"
                 : "")) +
            td(r.effective_pct.toFixed(1) + "%") +
            td(money(r.venue_pays)) +
            td(money(r.artist_gets)) +
            td("&minus;" + money(r.processing_cost), "var(--text-gray)") +
            td("<strong>" + money(r.net) + "</strong>",
               r.net > 0 ? "#34d399" : "#f87171") +
            "</tr>";
        }).join("") + "</tbody>";
    }
    var f = document.getElementById("feePreviewFootnote");
    if (f) {
      var p = d.processing || {};
      var anyBackstop = d.samples.some(function (r) { return r.backstop_applied; });
      f.innerHTML =
        "<strong>Blended</strong> is the fee as a share of the whole gig &mdash; each band " +
        "applies only to its own slice, so it lands between your band rates and is never " +
        "one of them. " +
        "Stripe: " + p.card_pct + "% + " + money(p.card_fixed) +
        " on the whole charge (gig pay <em>plus</em> our fee), and " +
        p.connect_pct + "% + " + money(p.connect_fixed) + " on the payout." +
        (anyBackstop
          ? ' <strong>*</strong> the ' + money(d.loss_buffer) +
            " loss buffer had to raise this fee — the schedule or the promo cap would have priced it below cost."
          : " The " + money(d.loss_buffer) +
            " loss buffer is not needed at any size shown, which is how it should look.");
    }
  }

  // Populate from whatever the settings loader put in the hidden input.
  function syncFromHidden() {
    var hidden = document.getElementById("platformFeeTiers");
    rows = parseSpec(hidden ? hidden.value : "");
    render();
  }
  window.gfFeeScheduleSync = function () {
    syncFromHidden();
    loadPreview();
    if (window.gfFormatMoneyFields) window.gfFormatMoneyFields();
    if (window.gfShareReadout) window.gfShareReadout();
  };

  document.addEventListener("DOMContentLoaded", function () {
    syncFromHidden();
    // The settings fetch may land after DOMContentLoaded; re-read shortly.
    setTimeout(function () { syncFromHidden(); loadPreview(); }, 900);
  });
})();

/* ── Dollar fields: commas while reading, plain numbers while typing ───
 *
 * Applies to every input marked data-money. Format on blur and on load;
 * strip on focus so editing is not fighting the cursor. The save path reads
 * these with get(), so the comma has to come out before the value is sent —
 * done here rather than in each caller.
 */
(function () {
  "use strict";
  function strip(v) { return String(v || "").replace(/[^0-9.\-]/g, ""); }
  function pretty(v) {
    var n = parseFloat(strip(v));
    if (isNaN(n)) return "";
    return n.toLocaleString(undefined, { maximumFractionDigits: 2 });
  }
  function all() { return document.querySelectorAll("input[data-money]"); }

  document.addEventListener("focusin", function (e) {
    if (e.target && e.target.matches && e.target.matches("input[data-money]")) {
      e.target.value = strip(e.target.value);
    }
  });
  document.addEventListener("focusout", function (e) {
    if (e.target && e.target.matches && e.target.matches("input[data-money]")) {
      e.target.value = pretty(e.target.value);
    }
  });
  // The settings loader writes raw values straight into these, so reformat
  // shortly after load and whenever the schedule editor re-syncs.
  function reformat() { all().forEach(function (el) {
    if (document.activeElement !== el) el.value = pretty(el.value);
  }); }
  window.gfFormatMoneyFields = reformat;
  document.addEventListener("DOMContentLoaded", function () {
    reformat(); setTimeout(reformat, 950); setTimeout(reformat, 2000);
  });
})();

/* ── Venue / Artist shares: always add to 100 ─────────────────────────
 *
 * They are two halves of one decision, so editing either one sets the other.
 * Previously they were free numbers and only their RATIO mattered, which
 * meant 70/0 behaved identically to 100/0 — legal, but the pair no longer
 * said what it appeared to say. Complementing them removes the ambiguity
 * instead of warning about it.
 */
(function () {
  "use strict";
  function el(id) { return document.getElementById(id); }

  function clamp(n) {
    if (isNaN(n)) return null;
    return Math.min(100, Math.max(0, n));
  }

  function complement(changed) {
    var vEl = el("platformFeeVenuePercent"), aEl = el("platformFeeArtistPercent");
    if (!vEl || !aEl) return;
    var other = (changed === "venue") ? aEl : vEl;
    var src = (changed === "venue") ? vEl : aEl;
    var n = clamp(parseFloat(src.value));
    if (n === null) { render(); return; }
    if (String(n) !== src.value) src.value = String(n);
    other.value = String(Math.round((100 - n) * 100) / 100);
    render();
  }

  function render() {
    var out = el("feeShareReadout");
    if (!out) return;
    var v = parseFloat((el("platformFeeVenuePercent") || {}).value);
    var a = parseFloat((el("platformFeeArtistPercent") || {}).value);
    if (isNaN(v)) v = 0;
    if (isNaN(a)) a = 0;
    if (v + a <= 0) {
      out.innerHTML = '<span style="color:#fbbf24;">Both shares are 0 &mdash; nobody is charged. ' +
        "That is how a free platform is configured; set one above 0 to charge a fee.</span>";
      return;
    }
    out.innerHTML = "Of each gig fee, the <strong>venue pays " + v + "%</strong>" +
      (a > 0 ? " and the <strong>artist pays " + a + "%</strong>" : " and the artist pays nothing") + ".";
  }

  window.gfShareReadout = render;

  ["input", "change"].forEach(function (ev) {
    document.addEventListener(ev, function (e) {
      if (!e.target || !e.target.id) return;
      if (e.target.id === "platformFeeVenuePercent") complement("venue");
      else if (e.target.id === "platformFeeArtistPercent") complement("artist");
    });
  });

  document.addEventListener("DOMContentLoaded", function () {
    render(); setTimeout(render, 950); setTimeout(render, 2000);
  });
})();

/* ── Self-pay price readout ───────────────────────────────────────────── */
(function () {
  "use strict";
  function render() {
    var out = document.getElementById("selfPayReadout");
    if (!out) return;
    var pct = (document.getElementById("selfPayFeeTypePercent") || {}).checked;
    var flatV = (document.getElementById("selfPayFlatFee") || {}).value || "0";
    var pctV = (document.getElementById("selfPayFeePercent") || {}).value || "0";
    var n = parseFloat(String(flatV).replace(/,/g, "")) || 0;
    out.innerHTML = pct
      ? "A self-pay venue is billed <strong>" + pctV + "% of gig pay</strong> per booking " +
        "&mdash; $" + (3 * parseFloat(pctV || 0)).toFixed(2) + " on a $300 gig. " +
        '<span style="color:#fbbf24;">We never see their gig money, so this percentage ' +
        "rests on a pay figure we cannot verify.</span>"
      : "A self-pay venue is billed <strong>$" + n.toFixed(2) + " per booking</strong>, " +
        "whatever the gig pays. Nothing to under-report, which is why this is the default.";
  }
  window.gfSelfPayReadout = render;
  ["change", "input"].forEach(function (ev) {
    document.addEventListener(ev, function (e) {
      if (e.target && e.target.id && /^selfPay/.test(e.target.id)) render();
    });
  });
  document.addEventListener("DOMContentLoaded", function () {
    render(); setTimeout(render, 950); setTimeout(render, 2000);
  });
})();

/* ── Self-pay billing: when the accrued fees actually get collected ───
 *
 * The readout exists because the three inputs are easy to read as three
 * independent switches when they are really one sentence about money.
 */
(function () {
  "use strict";
  function render() {
    var out = document.getElementById("selfPayBillingReadout");
    if (!out) return;
    var on = (document.getElementById("selfPayBillingEnabled") || {}).checked;
    var day = parseInt((document.getElementById("selfPayBillingDay") || {}).value, 10) || 1;
    var minV = parseFloat(String((document.getElementById("selfPayMinInvoice") || {}).value || "0")
                 .replace(/[$,]/g, "")) || 0;
    if (!on) {
      out.innerHTML = '<span style="color:#fbbf24;">Collection is off. ' +
        "Fees keep accruing on every self-pay booking and nothing is ever " +
        "charged &mdash; which is the state this feature was built to end.</span>";
      return;
    }
    var suffix = (day % 10 === 1 && day !== 11) ? "st"
               : (day % 10 === 2 && day !== 12) ? "nd"
               : (day % 10 === 3 && day !== 13) ? "rd" : "th";
    out.innerHTML =
      "On the <strong>" + day + suffix + "</strong> each month, every self-pay venue is " +
      "charged once for the bookings it made the month before" +
      (minV > 0
        ? ", unless the total is under <strong>$" + minV.toFixed(2) + "</strong> &mdash; " +
          "that month waits and rides along with the next one."
        : ". No minimum, so even a single booking is billed on its own " +
          '<span style="color:#fbbf24;">(Stripe takes 8.9% of a lone $5 fee).</span>') +
      " A declined card is retried daily; after 3 the venue stops showing to artists.";
  }
  window.gfSelfPayBillingReadout = render;
  ["change", "input"].forEach(function (ev) {
    document.addEventListener(ev, function (e) {
      if (e.target && e.target.id && /^selfPay/.test(e.target.id)) render();
    });
  });
  document.addEventListener("DOMContentLoaded", function () {
    render(); setTimeout(render, 950); setTimeout(render, 2000);
  });
})();

/* ── Self-pay billing panel: what is owed and what has been billed ──── */
(function () {
  "use strict";
  var money = function (c) { return "$" + ((c || 0) / 100).toFixed(2); };
  var esc = function (x) { return (window.esc || String)(x == null ? "" : x); };

  function statusChip(st) {
    var map = {
      paid:   ["#34d399", "Paid"],
      open:   ["#fbbf24", "Open"],
      failed: ["#ef4444", "Failed"],
      "void": ["var(--text-gray)", "Void"],
    };
    var m = map[st] || ["var(--text-gray)", st || "?"];
    return '<span style="color:' + m[0] + ';font-weight:600;">' + esc(m[1]) + "</span>";
  }

  window.gfLoadSelfPayBilling = async function () {
    var box = document.getElementById("selfPayBillingPanel");
    var sum = document.getElementById("selfPayBillingSummary");
    if (!box) return;
    box.innerHTML = '<div style="color:var(--text-gray);font-size:0.72rem;padding:8px 0;">Loading…</div>';
    try {
      var d = window.apiGetSafe
        ? await window.apiGetSafe("/api/admin/self-pay-billing")
        : await (await fetch("/api/admin/self-pay-billing", { credentials: "include" })).json();

      var owed = d.accrued_total_cents || 0;
      if (sum) {
        sum.textContent = owed
          ? money(owed) + " owed across " + d.accrued.length +
            " venue" + (d.accrued.length === 1 ? "" : "s")
          : "nothing owed";
      }

      var html = "";

      // ── what is owed but not yet invoiced ──
      html += '<div style="font-size:0.68rem;color:var(--text-gray);text-transform:uppercase;' +
              'letter-spacing:0.04em;margin:4px 0 6px;">Accrued, not yet invoiced</div>';
      if (!d.accrued.length) {
        html += '<div style="font-size:0.72rem;color:var(--text-gray);margin-bottom:12px;">' +
                "No self-pay bookings are waiting to be billed.</div>";
      } else {
        html += '<div style="display:flex;flex-direction:column;gap:4px;margin-bottom:12px;">';
        d.accrued.forEach(function (r) {
          // A venue with no card on file is the one case that matters
          // before the sweep runs: the invoice will be built and will fail.
          var noCard = !r.has_card;
          html += '<div style="display:flex;align-items:center;gap:10px;font-size:0.72rem;' +
                  'padding:5px 8px;background:rgba(255,255,255,0.03);border-radius:5px;">' +
            '<span style="flex:1 1 auto;min-width:0;color:var(--text-white);">' + esc(r.venue_name) +
              (noCard ? ' <span style="color:#ef4444;font-size:0.66rem;">&#9888; no card on file</span>' : "") +
            "</span>" +
            '<span style="flex:0 0 auto;color:var(--text-gray);">' + r.fee_count +
              " booking" + (r.fee_count === 1 ? "" : "s") + "</span>" +
            '<span style="flex:0 0 auto;width:86px;text-align:right;font-variant-numeric:tabular-nums;' +
              'color:var(--text-white);font-weight:600;">' + money(r.amount_cents) + "</span>" +
            '<button onclick="gfSelfPayBillNow(' + r.venue_id + ')" ' +
              'style="flex:0 0 auto;padding:3px 10px;font-size:0.68rem;border-radius:5px;cursor:pointer;' +
              'background:rgba(139,92,246,0.15);border:1px solid rgba(139,92,246,0.4);color:#a78bfa;">' +
              "Bill now</button>" +
            "</div>";
        });
        html += "</div>";
      }

      // ── invoices ──
      html += '<div style="font-size:0.68rem;color:var(--text-gray);text-transform:uppercase;' +
              'letter-spacing:0.04em;margin:4px 0 6px;">Invoices</div>';
      if (!d.invoices.length) {
        html += '<div style="font-size:0.72rem;color:var(--text-gray);">None yet.</div>';
      } else {
        html += '<div style="display:flex;flex-direction:column;gap:4px;">';
        d.invoices.forEach(function (i) {
          html += '<div style="display:flex;align-items:center;gap:10px;font-size:0.72rem;' +
                  'padding:5px 8px;background:rgba(255,255,255,0.03);border-radius:5px;">' +
            '<span style="flex:0 0 auto;width:34px;color:var(--text-gray);">#' + i.id + "</span>" +
            '<span style="flex:1 1 auto;min-width:0;color:var(--text-white);">' + esc(i.venue_name || ("venue " + i.venue_id)) + "</span>" +
            '<span style="flex:0 0 auto;width:172px;white-space:nowrap;color:var(--text-gray);' +
              'font-variant-numeric:tabular-nums;">' +
              esc(i.period_start) + " &ndash; " + esc(i.period_end) + "</span>" +
            '<span style="flex:0 0 auto;width:72px;text-align:right;font-variant-numeric:tabular-nums;' +
              'color:var(--text-white);">' + money(i.amount_cents) + "</span>" +
            '<span style="flex:0 0 auto;width:60px;">' + statusChip(i.status) + "</span>" +
            '<span style="flex:0 0 auto;width:150px;font-size:0.66rem;color:#ef4444;' +
              'overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="' +
              esc(i.failure_reason || "") + '">' + esc(i.failure_reason || "") + "</span>" +
            '<span style="flex:0 0 auto;width:168px;text-align:right;">' +
              (i.status === "paid" || i.status === "void" ? ""
                : '<button onclick="gfSelfPayRetry(' + i.id + ')" style="padding:3px 9px;font-size:0.66rem;' +
                  'border-radius:5px;cursor:pointer;background:rgba(139,92,246,0.15);' +
                  'border:1px solid rgba(139,92,246,0.4);color:#a78bfa;margin-right:5px;">Charge now</button>' +
                  '<button onclick="gfSelfPayVoid(' + i.id + ')" style="padding:3px 9px;font-size:0.66rem;' +
                  'border-radius:5px;cursor:pointer;background:rgba(239,68,68,0.12);' +
                  'border:1px solid rgba(239,68,68,0.35);color:#ef4444;">Void</button>') +
            "</span></div>";
        });
        html += "</div>";
      }
      box.innerHTML = html;
    } catch (e) {
      box.innerHTML = '<div style="color:#ef4444;font-size:0.72rem;">Error: ' + esc(e.message) + "</div>";
    }
  };

  // All three use showStyledModal/showErrorModal, the site's own dialogs.
  // gf-modals keeps a modal open when an onClick returns a Promise
  // (gf-modals.js:166), so each handler closes its own.
  function _say(title, message) {
    if (window.showAlert) window.showAlert(message, title);
    else alert(title + "\n\n" + message);
  }

  window.gfSelfPayBillNow = function (venueId) {
    var apply = async function () {
      if (window.closeAllModals) window.closeAllModals();
      try {
        var r = await window.apiPostSafe("/api/admin/self-pay-billing/run",
                                         { venue_id: venueId });
        var charged = (r.charged || [])[0];
        var built = (r.built || [])[0];
        if (charged) {
          _say(charged.ok ? "Collected" : "Charge failed",
               charged.ok ? "Collected " + money(charged.amount_cents) + "."
                          : charged.reason);
        } else if (built && built.status === "rolled_forward") {
          _say("Nothing billed",
               money(built.amount_cents) + " is under the minimum invoice, so it " +
               "stays in the backlog. Set the minimum to 0 to bill it anyway.");
        } else {
          _say("Nothing to bill", "This venue has no accrued fees waiting.");
        }
      } catch (e) {
        _say("Error", e.message);
      }
      window.gfLoadSelfPayBilling();
    };
    window.showStyledModal(
      "Bill This Venue Now?",
      '<p style="margin:0;">Builds an invoice for everything accrued and charges ' +
      "the card on file immediately, without waiting for the billing day.</p>",
      [{ text: "Cancel", style: "ghost" },
       { text: "Bill Now", style: "primary", onClick: apply }],
      { size: "sm" }
    );
  };

  window.gfSelfPayRetry = async function (invoiceId) {
    try {
      var r = await window.apiPostSafe(
        "/api/admin/self-pay-invoices/" + invoiceId + "/retry", {});
      _say(r.success ? "Collected" : "Still failing", r.message || "");
    } catch (e) {
      _say("Error", e.message);
    }
    window.gfLoadSelfPayBilling();
  };

  window.gfSelfPayVoid = function (invoiceId) {
    var apply = async function () {
      if (window.closeAllModals) window.closeAllModals();
      try {
        await window.apiPostSafe(
          "/api/admin/self-pay-invoices/" + invoiceId + "/void", {});
      } catch (e) {
        _say("Error", e.message);
      }
      window.gfLoadSelfPayBilling();
    };
    window.showStyledModal(
      "Void This Invoice?",
      '<p style="margin:0;">Nothing is written off. The bookings on it go back ' +
      "into the backlog and bill again on the next sweep.</p>",
      [{ text: "Cancel", style: "ghost" },
       { text: "Void Invoice", style: "danger", onClick: apply }],
      { size: "sm", tone: "warning" }
    );
  };
})();

/* ── Venue Self-Pay checkbox ──────────────────────────────────────────
 *
 * Independent of the Free Trial button. Self-pay also stops GigsFill moving
 * money for the gig, so ticking it sets payments_suspended too — but it is
 * NOT the same thing as a free trial, because a fee still accrues. The
 * confirm spells out the money consequence, since the single most important
 * effect is that GigsFill stops guaranteeing this venue's artists get paid.
 */
window.setVenueSelfPay = async function (venueId, on, venueName) {
  const name = venueName || 'This venue';
  const esc = window.esc || (x => String(x == null ? '' : x));

  // The site's own dialog (gf-modals.js, already loaded on admin.html), not
  // a native confirm(): every other destructive action here is branded, and
  // `confirm()` is also suppressed outright in some embedded views.
  const body = on
    ? '<p style="margin:0 0 10px;">They pay their artists themselves, outside GigsFill. ' +
      'We bill only the platform fee set in <strong>Payment Settings</strong> above.</p>' +
      '<p style="margin:0;padding:9px 11px;border-radius:6px;background:rgba(245,158,11,0.10);' +
      'border-left:3px solid #f59e0b;color:#fcd34d;">Artists will be told on the gig listing ' +
      'that <strong>' + esc(name) + '</strong> pays directly &mdash; GigsFill does not ' +
      'guarantee their pay.</p>'
    : '<p style="margin:0;">GigsFill goes back to charging their card for gig pay + fee ' +
      'and paying the artist the day after the gig.</p>';

  const apply = async () => {
    // gf-modals keeps a modal open when onClick returns a Promise, so the
    // handler owns closing it — that is documented at gf-modals.js:166 and
    // is why "Set Self-Pay" appeared to do nothing.
    try {
      const r = await fetch('/api/admin/venue-payment-overrides', {
        method: 'POST', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          venue_id: venueId,
          payments_suspended: on,
          billing_mode: on ? 'self_pay' : null,
          notes: on ? 'Self-pay — venue pays artists directly' : '',
        }),
      });
      if (!r.ok) {
        const d = await r.json().catch(() => ({}));
        throw new Error(d.detail || 'Failed');
      }
      if (window.closeAllModals) window.closeAllModals();
    } catch (e) {
      // Close first, then report: leaving the confirm open behind an error
      // modal stacks two dialogs over each other.
      if (window.closeAllModals) window.closeAllModals();
      if (window.showErrorModal) window.showErrorModal('Could not change self-pay', e.message);
      else alert('Could not change self-pay: ' + e.message);
    }
    await _reloadVenues();
  };

  if (window.showStyledModal) {
    window.showStyledModal(
      on ? 'Set ' + name + ' to Self-Pay?' : 'Turn Off Self-Pay for ' + name + '?',
      body,
      [
        // Re-render on cancel so the checkbox snaps back to the real state
        // rather than keeping the click the admin just backed out of.
        { text: 'Cancel', style: 'ghost', onClick: () => { _reloadVenues(); } },
        { text: on ? 'Set Self-Pay' : 'Turn Off Self-Pay',
          style: on ? 'primary' : 'danger', onClick: apply },
      ],
      { size: 'sm', tone: on ? 'warning' : undefined,
        onClose: () => { /* reload already handled by either button */ } }
    );
    return;
  }
  // No modal helper on the page (should not happen on admin.html) — fall
  // back rather than silently doing nothing.
  if (confirm((on ? 'Set ' : 'Turn off ') + 'self-pay for ' + name + '?')) await apply();
  else await _reloadVenues();
};

async function _reloadVenues() {
  const search = document.getElementById('venueOverrideSearch');
  const q = search ? search.value.trim() : '';
  if (window.searchVenueOverrides) await window.searchVenueOverrides(q, window.__venueLetter || '');
}


/* Sort control for the venue override list. Stored on window rather than in
 * the URL because this panel is a tab inside admin.html and has no route of
 * its own; it survives the re-render that follows a toggle. */
window.setVenueSort = function (mode) {
  // Clicking the active header returns to the default (newest first) rather
  // than doing nothing, so every header is a toggle.
  window.__venueSortMode =
    (window.__venueSortMode || 'date') === mode && mode !== 'date' ? 'date' : mode;
  _reloadVenues();
};

/* Filter by billing status. 'all' also shows free trials and self-pay. */
window.setVenueStatusFilter = function (mode) {
  window.__venueStatusFilter = mode || 'all';
  _reloadVenues();
};

/* Deleted venues are hidden by default — six of ten rows were tombstones,
 * which buried the live ones. */
window.toggleDeletedVenues = function () {
  window.__venueShowDeleted = !window.__venueShowDeleted;
  // The button lives in the letter bar now, so that has to repaint too.
  if (window.gfReloadLetterBar) window.gfReloadLetterBar();
  _reloadVenues();
};


// ── what the delivery mode means, said next to the control ─────────────
//
// 2026-12-01. "Hold" is a state where real mail is NOT going out, and a
// select showing one word is not enough to tell somebody that. The note
// changes with the choice so the consequence is on screen rather than in a
// commit message.
function gfPaintMailModeNote() {
  var el = document.getElementById('mailModeNote');
  var sel = document.getElementById('automatedEmailMode');
  if (!el || !sel) return;
  if (sel.value === 'live') {
    el.innerHTML = '<strong style="color:#fbbf24;">Live.</strong> Digests, '
      + 'blasts, reminders and payment notices go to real artists and '
      + 'venues. This is the setting for a running platform.';
  } else {
    el.innerHTML = '<strong style="color:#10b981;">Held.</strong> Every '
      + 'automated email is delivered to the admin address instead, with '
      + 'the intended recipient shown in the subject as '
      + '<code>[HELD &rarr; someone@example.com]</code>, so you can read '
      + 'exactly what would have gone out. Password resets and address '
      + 'verifications still reach the person who asked for them.';
  }
}
window.gfPaintMailModeNote = gfPaintMailModeNote;

/* The weekly-update beat, in words. Two things an operator cannot see from
   the two dropdowns alone and will get wrong without being told:

   the weekday applies ONLY to the weekly setting -- a daily beat sends
   every morning and ignores it, so the day box would otherwise read as a
   promise it does not keep;

   and the hour is the READER's 6am, not the droplet's. This platform runs
   UTC, which is already Monday for eight hours of every US Sunday evening,
   so "Monday at 6" without whose clock is the bug CLAUDE.md's three-clocks
   note is about. */
function gfPaintDigestNote() {
  var el = document.getElementById('digestBeatNote');
  var freq = document.getElementById('openGigDigestFrequency');
  var day = document.getElementById('weeklyDigestWeekday');
  if (!el || !freq || !day) return;
  var names = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday',
               'Saturday', 'Sunday'];
  var dayName = names[parseInt(day.value, 10)] || 'Monday';

  /* THE HOURS ARE READ, NOT ASSUMED (2026-12-01, found on the sweep).
     This note said "at 6am" in the same card that had just gained two
     editable hour fields -- so setting 7 made the note lie, and it implied
     ONE hour when the artist's and the venue's can differ. The same sweep
     is why the hour inputs now repaint this note at all; they only called
     autoSaveSettings before, so the sentence kept whatever it said when
     the page loaded. */
  var aEl = document.getElementById('artistDigestHour');
  var vEl = document.getElementById('venueDigestHour');
  var hr = function (v) {
    var n = parseInt(v, 10);
    if (isNaN(n) || n < 0 || n > 23) return null;
    if (n === 0) return 'midnight';
    if (n === 12) return 'noon';
    return (n % 12 === 0 ? 12 : n % 12) + (n < 12 ? 'am' : 'pm');
  };
  var aH = hr(aEl && aEl.value), vH = hr(vEl && vEl.value);
  /* Each sentence names whose clock it is on. This droplet runs UTC, which
     is already Monday for eight hours of every US Sunday evening, so an
     hour without an owner is CLAUDE.md's three-clocks bug waiting. The
     artist's is the READER's own zone; the venue's is the VENUE's, through
     VenueClock. */
  var when;
  if (aH && vH && aH === vH) {
    when = 'at <strong>' + aH + '</strong>, each in their own timezone '
         + "&mdash; the reader's for an artist, the venue's for a venue "
         + "&mdash; not this server's";
  } else if (aH && vH) {
    // The leading dash matters: this clause does not start with "at", and
    // without it the weekly sentence read "go out on Monday artists at
    // 7am". Checked by driving every hour/frequency combination.
    when = '&mdash; artists at <strong>' + aH + "</strong> in the reader's own "
         + 'timezone and venues at <strong>' + vH + "</strong> in the "
         + "venue's, neither on this server's clock";
  } else {
    when = "in each reader's own timezone, not this server's";
  }

  if (freq.value === 'daily') {
    el.innerHTML = '<strong style="color:#fbbf24;">Daily.</strong> '
      + 'Artists get the open-gig digest every day ' + when + ', and the '
      + 'day above is ignored. Venues still get theirs once a week, on '
      + dayName + '. An artist with nothing matching them gets nothing on '
      + 'a daily beat &mdash; the reach-out version is the weekly one.';
  } else {
    el.innerHTML = '<strong style="color:#10b981;">Once a week.</strong> '
      + 'Both updates go out on <strong>' + dayName + '</strong> ' + when
      + '. An artist with nothing matching them still gets theirs, so '
      + 'every artist hears from GigsFill weekly; a venue with an empty '
      + 'calendar gets a shorter one, and an operator-quiet week sends '
      + 'nothing to nobody else.';
  }
}
window.gfPaintDigestNote = gfPaintDigestNote;
