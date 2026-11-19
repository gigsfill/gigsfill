/* admin-flags.js — the Venue Flags admin tab: both halves of it.
 *
 * 1. PAYMENT TROUBLE (added 2026-11-18) — venues suspended for a payment
 *    problem, or with a charge still in payment_failed / charge_retry.
 *    Shows what each owes, who is unpaid, how many future dates are
 *    standing on them, and a Re-queue action.
 *      GET  /api/admin/payment-flagged-venues
 *      POST /api/admin/venues/{vid}/requeue-failed-charges
 *
 * 2. OFF-PLATFORM PAY — the original half.
 *
 * Lists venues that have booked artists at $0 pay (flat-$0 or pure-
 * door no-guarantee). Each row shows the venue, running count of $0
 * bookings, last-flagged timestamp, and an editable fee_pct_override
 * input that admin can use to raise this venue's platform fee on
 * FUTURE real bookings to recoup the lost cut.
 *
 * Backend:
 *   GET  /api/admin/zero-pay-flagged-venues   — list (auth: admin)
 *   PUT  /api/admin/venues/{vid}/fee-pct-override  — set/clear
 *
 * UX:
 *   - Inline number input; blur to save (with Esc to revert).
 *   - Green flash on save success, red border on validation error.
 *   - Empty value = clear override (revert to platform default).
 */
(function () {
  // Dismiss the help banner on tab load if user already X'd it.
  function _restoreBannerState() {
    if (sessionStorage.getItem('flagsBannerDismissed') === '1') {
      const b = document.getElementById('flagsHelpBanner');
      if (b) b.style.display = 'none';
    }
  }

  function _fmtPct(v) {
    if (v == null) return '—';
    const n = Number(v);
    if (!isFinite(n)) return '—';
    // Trim trailing zeros for compact display: 25 → "25%", 12.5 → "12.5%"
    return (Math.round(n * 100) / 100).toString() + '%';
  }

  function _fmtTime(s) {
    if (!s) return '—';
    try {
      const d = new Date(s);
      if (isNaN(d.getTime())) return s;
      return d.toLocaleString();
    } catch (_) {
      return s;
    }
  }

  function _esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
  }

  function _money(cents) {
    const n = Number(cents || 0) / 100;
    return '$' + n.toLocaleString(undefined, { minimumFractionDigits: 2,
                                               maximumFractionDigits: 2 });
  }

  // ── Payment trouble ─────────────────────────────────────────────────────
  async function loadPaymentFlaggedVenues() {
    const container = document.getElementById('payFlagsTable');
    const empty = document.getElementById('payFlagsEmpty');
    if (!container) return;
    container.innerHTML = '<div style="padding:16px;color:var(--text-gray);font-size:0.8rem;">Loading…</div>';
    empty && (empty.style.display = 'none');

    let rows = [];
    try {
      const res = await fetch('/api/admin/payment-flagged-venues', { credentials: 'include' });
      if (res.status === 401 || res.status === 403) {
        container.innerHTML = '<div style="padding:16px;color:#f87171;font-size:0.8rem;">Not authorized.</div>';
        return;
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      rows = await res.json();
    } catch (e) {
      container.innerHTML = `<div style="padding:16px;color:#f87171;font-size:0.8rem;">Failed to load: ${_esc(e && e.message || 'unknown')}</div>`;
      return;
    }

    if (!Array.isArray(rows) || rows.length === 0) {
      container.innerHTML = '';
      empty && (empty.style.display = 'block');
      return;
    }

    const head = `
      <thead>
        <tr>
          <th style="text-align:left;">Venue</th>
          <th style="text-align:left;">State</th>
          <th style="text-align:right;">Exposure</th>
          <th style="text-align:left;">Unpaid acts</th>
          <th style="text-align:right;">Future dates</th>
          <th style="text-align:left;">Last attempt</th>
          <th></th>
        </tr>
      </thead>`;

    const body = rows.map(r => {
      const venueId = parseInt(r.venue_id, 10) || 0;
      const loc = [r.city, r.state].filter(Boolean).join(', ');
      const suspended = String(r.payment_status || '') === 'suspended';
      // A suspended venue with no payment method on file cannot recover on
      // its own; that is the row worth chasing, so it is called out.
      const stuck = suspended && !r.has_payment_method;
      const badge = suspended
        ? `<span style="display:inline-block;padding:1px 7px;border-radius:9px;font-size:0.63rem;font-weight:700;background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.45);color:#f87171;">SUSPENDED</span>`
        : `<span style="display:inline-block;padding:1px 7px;border-radius:9px;font-size:0.63rem;font-weight:700;background:rgba(245,158,11,0.15);border:1px solid rgba(245,158,11,0.45);color:#fbbf24;">RETRYING</span>`;
      const counts = [];
      if (parseInt(r.failed_count) > 0) counts.push(`${parseInt(r.failed_count)} failed`);
      if (parseInt(r.retry_count) > 0) counts.push(`${parseInt(r.retry_count)} retrying`);
      const acts = Array.isArray(r.unpaid_acts) ? r.unpaid_acts : [];
      const upcoming = parseInt(r.upcoming_booked) || 0;
      return `
        <tr data-venue-id="${venueId}">
          <td>
            <a href="/app/venue-profile.html?venue_id=${venueId}" target="_blank"
               style="color:var(--cyan);text-decoration:none;">${_esc(r.venue_name || ('Venue #' + venueId))}</a>
            <div style="color:var(--text-gray);font-size:0.68rem;">${_esc(loc || '—')}</div>
          </td>
          <td style="font-size:0.72rem;">
            ${badge}
            <div style="color:var(--text-gray);font-size:0.68rem;margin-top:2px;max-width:220px;">
              ${_esc(r.payment_suspension_reason || counts.join(', ') || '—')}
            </div>
            ${stuck ? '<div style="color:#f87171;font-size:0.66rem;font-weight:600;margin-top:2px;">no payment method on file</div>' : ''}
          </td>
          <td style="text-align:right;font-weight:700;color:${suspended ? '#f87171' : '#fbbf24'};">
            ${_money(r.exposure_cents)}
            <div style="color:var(--text-gray);font-size:0.66rem;font-weight:400;">${_esc(counts.join(' · ') || '—')}</div>
          </td>
          <td style="font-size:0.74rem;color:var(--text);max-width:200px;">
            ${acts.length ? _esc(acts.join(', ')) : '<span style="color:var(--text-gray);">—</span>'}
          </td>
          <td style="text-align:right;font-size:0.78rem;color:${upcoming ? '#fbbf24' : 'var(--text-gray)'};"
              title="Future booked dates at this venue. Freeze-never-cancel: these artists keep their dates and have been warned.">
            ${upcoming || '—'}
          </td>
          <td style="color:var(--text-gray);font-size:0.72rem;">${_esc(_fmtTime(r.last_attempt_at))}</td>
          <td style="white-space:nowrap;">
            <button class="payFlagsRequeueBtn" data-venue-id="${venueId}"
              data-vname="${_esc(r.venue_name || ('Venue #' + venueId))}"
              title="Reset this venue's failed charges to 'scheduled' so the next hourly sweep retries them. Does not call Stripe directly."
              style="padding:4px 10px;background:rgba(6,182,212,0.12);border:1px solid rgba(6,182,212,0.4);border-radius:5px;color:var(--cyan);cursor:pointer;font-size:0.7rem;font-weight:600;white-space:nowrap;">
              ↻ Re-queue
            </button>
            ${suspended ? `
            <button class="payFlagsLiftBtn" data-venue-id="${venueId}"
              data-vname="${_esc(r.venue_name || ('Venue #' + venueId))}"
              data-haspm="${r.has_payment_method ? '1' : '0'}"
              title="Reactivate this venue AND re-queue what it owes. Lifting the flag on its own would hand the venue its site back and leave the artists unpaid, so this always does both. Does not call Stripe."
              style="padding:4px 10px;margin-left:4px;background:rgba(34,197,94,0.12);border:1px solid rgba(34,197,94,0.45);border-radius:5px;color:#22c55e;cursor:pointer;font-size:0.7rem;font-weight:600;white-space:nowrap;">
              ⬆ Lift
            </button>` : ''}
            <span class="payFlagsStatus" style="display:block;font-size:0.66rem;color:var(--text-gray);margin-top:3px;white-space:normal;max-width:190px;"></span>
          </td>
        </tr>`;
    }).join('');

    container.innerHTML = `<table class="data-table" style="width:100%;">${head}<tbody>${body}</tbody></table>`;
    _wireRequeue();
    _wireLift();
  }

  // Lift a suspension by hand. Only rendered on a row that IS suspended --
  // a RETRYING venue has nothing to lift, and offering the button there
  // would imply the retry is a punishment rather than the normal path.
  function _wireLift() {
    document.querySelectorAll('.payFlagsLiftBtn').forEach(btn => {
      btn.addEventListener('click', async () => {
        const vid = parseInt(btn.getAttribute('data-venue-id'), 10);
        const vname = btn.getAttribute('data-vname') || ('Venue #' + vid);
        const hasPm = btn.getAttribute('data-haspm') === '1';
        const statusEl = btn.parentElement.querySelector('.payFlagsStatus');

        // One dialog, not two: it explains the consequence, carries the
        // no-card warning where that applies, and doubles as the optional
        // note. `null` is Cancel; an empty string is a deliberate "no note".
        const warn = hasPm ? '' :
          '\n\n⚠️  THIS VENUE HAS NO PAYMENT METHOD ON FILE. Lifting is ' +
          'allowed, but it will be able to book artists it cannot be ' +
          'charged for, and the next charge will fail.';
        const note = window.prompt(
          'Reactivate ' + vname + '?\n\n' +
          'This lifts the suspension AND re-queues every charge it still ' +
          'owes, so the artists waiting get paid when those clear. It does ' +
          'not call Stripe, and it does not reset the attempt counter — the ' +
          'same dead card suspends them again on the first failure.' + warn +
          '\n\nOptional note (shown to the venue, recorded in the admin log):',
          '');
        if (note === null) return;

        btn.disabled = true;
        if (statusEl) { statusEl.textContent = 'Lifting…'; statusEl.style.color = 'var(--text-gray)'; }
        try {
          const res = await fetch(`/api/admin/venues/${vid}/lift-suspension`, {
            method: 'POST', credentials: 'include',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ reason: note })
          });
          if (!res.ok) {
            let msg = `HTTP ${res.status}`;
            try { const j = await res.json(); if (j && j.detail) msg = j.detail; } catch (_) {}
            throw new Error(msg);
          }
          const j = await res.json();
          if (statusEl) {
            const bits = [j.lifted ? '✓ reactivated' : 'was already active'];
            if (j.requeued) bits.push(`${j.requeued} re-queued`);
            if (!j.payment_method_on_file) bits.push('still no card on file');
            statusEl.textContent = bits.join(' · ');
            statusEl.style.color = j.payment_method_on_file ? '#22c55e' : '#fbbf24';
          }
          // The row usually DISAPPEARS on refresh: this list holds venues
          // that are suspended or carrying failed/retry charges, and a
          // successful lift clears both. That is the correct feedback.
          setTimeout(loadPaymentFlaggedVenues, 1600);
        } catch (e) {
          btn.disabled = false;
          if (statusEl) { statusEl.textContent = String(e && e.message || 'Failed'); statusEl.style.color = '#f87171'; }
          console.error('[flags] lift failed:', e);
        }
      });
    });
  }

  function _wireRequeue() {
    document.querySelectorAll('.payFlagsRequeueBtn').forEach(btn => {
      btn.addEventListener('click', async () => {
        const vid = parseInt(btn.getAttribute('data-venue-id'), 10);
        const vname = btn.getAttribute('data-vname') || ('Venue #' + vid);
        const statusEl = btn.parentElement.querySelector('.payFlagsStatus');
        if (!window.confirm(
              'Re-queue every failed charge for ' + vname + '?\n\n' +
              'The next hourly sweep will attempt them. If the card still ' +
              'fails, the venue is suspended again on the first attempt.')) {
          return;
        }
        btn.disabled = true;
        if (statusEl) { statusEl.textContent = 'Re-queuing…'; statusEl.style.color = 'var(--text-gray)'; }
        try {
          const res = await fetch(`/api/admin/venues/${vid}/requeue-failed-charges`, {
            method: 'POST', credentials: 'include',
            headers: { 'Content-Type': 'application/json' },
            body: '{}'
          });
          if (!res.ok) {
            let msg = `HTTP ${res.status}`;
            try { const j = await res.json(); if (j && j.detail) msg = j.detail; } catch (_) {}
            throw new Error(msg);
          }
          const j = await res.json();
          if (statusEl) {
            statusEl.textContent = `✓ ${j.requeued} re-queued`;
            statusEl.style.color = '#22c55e';
          }
          setTimeout(loadPaymentFlaggedVenues, 1200);
        } catch (e) {
          btn.disabled = false;
          if (statusEl) { statusEl.textContent = String(e && e.message || 'Failed'); statusEl.style.color = '#f87171'; }
          console.error('[flags] requeue failed:', e);
        }
      });
    });
  }

  async function loadFlaggedVenues() {
    // One Refresh button and one tab activation; both halves of the tab load.
    loadPaymentFlaggedVenues();
    _restoreBannerState();
    const container = document.getElementById('flagsTable');
    const empty = document.getElementById('flagsEmpty');
    if (!container) return;
    container.innerHTML = '<div style="padding:20px;color:var(--text-gray);font-size:0.8rem;">Loading…</div>';
    empty && (empty.style.display = 'none');

    let rows = [];
    try {
      const res = await fetch('/api/admin/zero-pay-flagged-venues', { credentials: 'include' });
      if (res.status === 401 || res.status === 403) {
        container.innerHTML = '<div style="padding:20px;color:#f87171;font-size:0.8rem;">Not authorized.</div>';
        return;
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      rows = await res.json();
    } catch (e) {
      container.innerHTML = `<div style="padding:20px;color:#f87171;font-size:0.8rem;">Failed to load: ${_esc(e && e.message || 'unknown')}</div>`;
      return;
    }

    if (!Array.isArray(rows) || rows.length === 0) {
      container.innerHTML = '';
      empty && (empty.style.display = 'block');
      return;
    }

    // Render table. Each row's fee_pct_override cell is an inline
    // editable number input — change + blur (or Enter) saves; Esc
    // reverts. The save handler PUTs to the admin endpoint and
    // refreshes only that row's UI on success.
    const head = `
      <thead>
        <tr>
          <th style="text-align:left;">Venue</th>
          <th style="text-align:left;">Location</th>
          <th style="text-align:right;">$0 Bookings</th>
          <th style="text-align:left;">Last Flagged</th>
          <th style="text-align:left;">Fee % Override</th>
          <th></th>
        </tr>
      </thead>`;

    const body = rows.map(r => {
      const cur = r.fee_pct_override == null ? '' : String(r.fee_pct_override);
      const venueId = parseInt(r.venue_id, 10) || 0;
      const loc = [r.city, r.state].filter(Boolean).join(', ');
      const profileHref = `/app/venue-profile.html?venue_id=${venueId}`;
      return `
        <tr data-venue-id="${venueId}">
          <td>
            <a href="${profileHref}" target="_blank" style="color:var(--cyan);text-decoration:none;">
              ${_esc(r.venue_name || `Venue #${venueId}`)}
            </a>
          </td>
          <td style="color:var(--text-gray);font-size:0.78rem;">${_esc(loc || '—')}</td>
          <td style="text-align:right;font-weight:700;color:#fbbf24;">
            ${parseInt(r.zero_pay_booking_count) || 0}
          </td>
          <td style="color:var(--text-gray);font-size:0.78rem;">${_esc(_fmtTime(r.last_zero_pay_at))}</td>
          <td>
            <div style="display:flex;align-items:center;gap:6px;">
              <input type="number" class="flagsFeeInput" data-venue-id="${venueId}"
                value="${_esc(cur)}" min="0" max="100" step="0.5"
                placeholder="—"
                title="Per-venue platform fee % override. Leave blank to use the global default. Range 0–100. Press Enter or blur to save; Esc to cancel."
                style="width:72px;padding:4px 8px;background:#151b28;border:1px solid #333;border-radius:5px;color:var(--text-white);font-size:0.78rem;text-align:right;">
              <span style="color:var(--text-gray);font-size:0.78rem;">%</span>
              <span class="flagsRowStatus" style="font-size:0.7rem;color:var(--text-gray);min-width:64px;"></span>
            </div>
          </td>
          <td>
            <button class="flagsClearBtn" data-venue-id="${venueId}"
              title="Clear this venue's override and revert to the global platform fee %"
              style="padding:4px 10px;background:transparent;border:1px solid rgba(255,255,255,0.18);border-radius:5px;color:var(--text-gray);cursor:pointer;font-size:0.7rem;">
              Clear
            </button>
          </td>
        </tr>`;
    }).join('');

    container.innerHTML = `<table class="data-table" style="width:100%;">${head}<tbody>${body}</tbody></table>`;
    _wireInputs();
  }

  function _wireInputs() {
    document.querySelectorAll('.flagsFeeInput').forEach(inp => {
      // Track the value we saw on focus so Esc can revert.
      inp.addEventListener('focus', () => { inp.dataset._lastSaved = inp.value; });
      inp.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          inp.blur(); // triggers save via blur handler
        } else if (e.key === 'Escape') {
          inp.value = inp.dataset._lastSaved || '';
          inp.blur();
        }
      });
      inp.addEventListener('blur', () => _saveFeeOverride(inp));
    });
    document.querySelectorAll('.flagsClearBtn').forEach(btn => {
      btn.addEventListener('click', () => {
        const vid = parseInt(btn.getAttribute('data-venue-id'), 10);
        const inp = document.querySelector(`.flagsFeeInput[data-venue-id="${vid}"]`);
        if (inp) {
          inp.value = '';
          _saveFeeOverride(inp);
        }
      });
    });
  }

  async function _saveFeeOverride(inp) {
    const venueId = parseInt(inp.getAttribute('data-venue-id'), 10);
    const row = inp.closest('tr');
    const statusEl = row ? row.querySelector('.flagsRowStatus') : null;
    const raw = inp.value.trim();
    let payload;
    if (raw === '') {
      payload = { fee_pct_override: null };
    } else {
      const v = Number(raw);
      if (!isFinite(v) || v < 0 || v > 100) {
        inp.style.borderColor = '#ef4444';
        if (statusEl) { statusEl.textContent = 'Invalid'; statusEl.style.color = '#f87171'; }
        return;
      }
      payload = { fee_pct_override: v };
    }
    inp.style.borderColor = '#333';
    if (statusEl) { statusEl.textContent = 'Saving…'; statusEl.style.color = 'var(--text-gray)'; }
    try {
      const res = await fetch(`/api/admin/venues/${venueId}/fee-pct-override`, {
        method: 'PUT', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (!res.ok) {
        let msg = `HTTP ${res.status}`;
        try { const j = await res.json(); if (j && j.detail) msg = j.detail; } catch (_) {}
        throw new Error(msg);
      }
      inp.dataset._lastSaved = inp.value;
      if (statusEl) {
        statusEl.textContent = '✓ Saved';
        statusEl.style.color = '#22c55e';
        setTimeout(() => { if (statusEl.textContent === '✓ Saved') statusEl.textContent = ''; }, 1500);
      }
    } catch (e) {
      inp.style.borderColor = '#ef4444';
      if (statusEl) {
        statusEl.textContent = 'Failed';
        statusEl.style.color = '#f87171';
      }
      console.error('[flags] save override failed:', e);
    }
  }

  // Expose so switchTab() can call it on tab activation.
  window.loadFlaggedVenues = loadFlaggedVenues;
  window.loadPaymentFlaggedVenues = loadPaymentFlaggedVenues;
})();
