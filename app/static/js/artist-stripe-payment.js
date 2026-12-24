/**
 * Artist Stripe Connect Payment Management
 * Handles: Connect Express onboarding, payout status, earnings history
 */

// Styled modal (reuse if venue loaded first, otherwise define)
if (typeof showPaymentModal !== 'function') {
  window.showPaymentModal = function(title, message, type) {
    type = type || 'info';
    var colors = {
      info: { border: 'rgba(99,91,255,0.4)', title: '#635bff' },
      success: { border: 'rgba(16,185,129,0.4)', title: '#10b981' },
      error: { border: 'rgba(239,68,68,0.4)', title: '#ef4444' },
      warning: { border: 'rgba(245,158,11,0.4)', title: '#f59e0b' }
    };
    var c = colors[type] || colors.info;
    var existing = document.getElementById('paymentModal');
    if (existing) existing.remove();
    var modal = document.createElement('div');
    modal.id = 'paymentModal';
    modal.innerHTML =
      '<div style="position:fixed;inset:0;background:rgba(0,0,0,0.6);z-index:10000;display:flex;align-items:center;justify-content:center;" onclick="if(event.target===this)event.stopPropagation()">' +
        '<div style="background:#1a1f2e;border:1px solid ' + c.border + ';border-radius:12px;padding:28px;max-width:420px;width:90%;text-align:center;box-shadow:0 20px 60px rgba(0,0,0,0.5);">' +
          '<h3 style="color:' + c.title + ';font-size:1rem;font-weight:700;margin:0 0 12px 0;">' + title + '</h3>' +
          '<p style="color:#9ca3af;font-size:0.85rem;line-height:1.6;margin:0 0 20px 0;">' + message + '</p>' +
          '<button onclick="this.closest(\'#paymentModal\').remove()" style="padding:10px 32px;background:' + c.title + ';color:white;border:none;border-radius:6px;font-size:0.85rem;font-weight:600;cursor:pointer;">OK</button>' +
        '</div>' +
      '</div>';
    document.body.appendChild(modal);
  };
}

function getArtistId() {
  var params = new URLSearchParams(window.location.search);
  return params.get("artist_id") || window.currentArtistId;
}

// Start Stripe Connect onboarding - redirects to Stripe's hosted page
async function artistStartConnect() {
  var artistId = getArtistId();
  if (!artistId) return;
  var btn = document.getElementById('artistConnectBtn');
  if (btn) { btn.disabled = true; btn.textContent = 'Connecting to Stripe...'; }
  try {
    var res = await fetch('/api/stripe/artist/' + artistId + '/create-connect-account', { method: 'POST', credentials: 'include' });
    if (!res.ok) {
      var err = await res.json().catch(function() { return {}; });
      var msg = err.detail || 'Failed to start Stripe onboarding.';
      // 2026-08-23: was `msg.indexOf('Stripe') > -1` — that matched
      // basically ANY error containing the word "Stripe" and rewrote
      // it to the "keys missing" copy, sending users down a false
      // debug path when the real cause was e.g. an invalid Tax ID.
      // Tightened to only fire on the specific "not configured" text
      // (from init_stripe's HTTPException at stripe_connect.py:57).
      if (msg.indexOf('not configured') > -1) {
        msg = 'Stripe is not configured yet. The platform admin needs to add Stripe API keys in Admin → Payments before onboarding can begin.';
      }
      showPaymentModal('Setup Error', msg, 'error');
      return;
    }
    var data = await res.json();
    // Redirect to Stripe's hosted onboarding page
    window.location.href = data.url;
  } catch (e) {
    console.error('Connect error:', e);
    showPaymentModal('Connection Error', 'Unable to reach the payment server. Please check your internet connection and try again.', 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '🔗 Connect with Stripe'; }
  }
}

// Check Connect status and show appropriate UI
async function loadArtistConnectStatus() {
  var artistId = getArtistId();
  if (!artistId) return;
  var notSetup = document.getElementById('artistConnectNotSetup');
  var pending = document.getElementById('artistConnectPending');
  var complete = document.getElementById('artistConnectComplete');
  if (!notSetup) return;
  try {
    var res = await fetch('/api/stripe/artist/' + artistId + '/connect-status', { credentials: 'include' });
    if (!res.ok) return;
    var data = await res.json();
    window._artistConnectReady = !!(data.connected && data.onboarding_complete);
    // 2026-11-17: only the act's OWNER may set or change the payout account —
    // it carries their legal name, SSN and bank (backend:
    // check_artist_payout_owner). A co-manager sees the status and the
    // earnings, with a note in place of the three controls, rather than
    // buttons that come back 403. `can_manage` absent (an older cached
    // response) is treated as allowed, so a stale script never locks the
    // owner out of their own setup.
    window._artistPayoutOwner = (data.can_manage !== false);
    var ownerOnlyNote = document.getElementById('artistPayoutOwnerOnly');
    if (ownerOnlyNote) {
      ownerOnlyNote.style.display = window._artistPayoutOwner ? 'none' : 'block';
    }
    ['artistConnectBtn', 'artistConnectPendingBtn', 'artistDashboardBtn',
     'artistRemovePayoutBtn']
      .forEach(function (id) {
        var el = document.getElementById(id);
        if (el) el.style.display = window._artistPayoutOwner ? '' : 'none';
      });
    if (!data.connected) {
      notSetup.style.display = 'block'; pending.style.display = 'none'; complete.style.display = 'none';
    } else if (!data.onboarding_complete) {
      notSetup.style.display = 'none'; pending.style.display = 'block'; complete.style.display = 'none';
    } else {
      notSetup.style.display = 'none'; pending.style.display = 'none'; complete.style.display = 'block';
      var bankName = document.getElementById('artistBankName');
      var bankLast4 = document.getElementById('artistBankLast4');
      if (bankName && data.bank_name) bankName.textContent = data.bank_name;
      if (bankLast4 && data.bank_last4) bankLast4.textContent = data.bank_last4;
    }
  } catch (e) { console.error('Connect status error:', e); }
}

// Open Stripe Express dashboard
async function artistOpenDashboard() {
  var artistId = getArtistId();
  if (!artistId) return;
  try {
    var res = await fetch('/api/stripe/artist/' + artistId + '/dashboard-link', { method: 'POST', credentials: 'include' });
    if (!res.ok) {
      showPaymentModal('Error', 'Unable to open Stripe dashboard. Please try again.', 'error');
      return;
    }
    var data = await res.json();
    window.open(data.url, '_blank');
  } catch (e) { console.error('Dashboard link error:', e); }
}

// 2026-08-15: one popup surface. Previously this had its own separate
// "Setup Required Before Booking" modal which stacked on top of the
// Artist Setup Checklist popup that shows on every page load — two
// competing popups saying the same thing. Now this just re-triggers
// the checklist (via window.showOnboardingChecklist, exposed from
// onboarding-checklist.js) so the artist sees the same familiar list
// they already see everywhere else. The checklist's subtitle already
// spells out that these items must be complete before booking.
// Kept sync so the caller in artist.book-gigs.js stays sync too.
// 2026-11-16: the W-9 came OUT of this gate.
//
// It used to require `_artistW9Ready` as well, which made a W-9 mandatory
// for every artist at every venue — including the ones that ask for none
// (of the 4 live venues, 2 require a W-9; one has no venue_tax_settings
// row and one has it switched off). The
// backend has always enforced it per-venue (require_w9=1) at the moment of
// booking: routes/gigs.py book_gig / book_slot / _run_prebooking_checks and
// services/gig_hold.py accept / series-pick. This gate was the stricter of
// the two layers and the only one artists actually hit.
//
// It also sat on "Ask Venue for Preferred Status", so an artist had to file
// a tax form before they could ask to be considered — with 16 of 20 real
// artists holding no W-9, that was the supply gate. A W-9 exists so the
// VENUE can issue a 1099, which is exactly why require_w9 is a per-venue
// setting; the per-venue warning now lives in runBookingPrecheck, keyed off
// routes/tax.py:w9_gate_state, and fires before the contract step.
//
// The payout account stays: nobody can be paid without it.
function checkArtistPaymentMethod() {
  var payoutReady = window._artistConnectReady || false;
  if (!payoutReady) {
    var complete = document.getElementById('artistConnectComplete');
    payoutReady = complete && complete.style.display !== 'none';
  }
  if (payoutReady) return true;
  // 2026-08-15: close the gig-detail modal underneath so the checklist
  // popup isn't buried under a stacked modal. Both entry points (Book
  // slot button + Ask Venue for Preferred Status button) live inside
  // that modal — hiding it here means every caller benefits without
  // repeating the class-toggle in each callback. #modalOverlay is the
  // shared gig-modal container on artist-book-gigs.html.
  var _gm = document.getElementById('modalOverlay');
  if (_gm) _gm.classList.add('hidden');
  // Re-fire the checklist. If it's already open from page load, showModal
  // inside onboarding-checklist.js removes the prior instance before
  // rebuilding — no double-render.
  if (typeof window.showOnboardingChecklist === 'function') {
    window.showOnboardingChecklist();
  }
  // 2026-11-15: NEVER a silent dead end.
  //
  // The checklist renders nothing at all when the server says setup is
  // complete (onboarding-checklist.js:440, `if (!data || data.all_complete)
  // return`). This gate reads two window flags instead, set by fetches on
  // page load. When they disagree — which a half-loaded page produces
  // reliably — the artist clicked Book, the gig modal vanished, no checklist
  // appeared, and they were left looking at the calendar with no idea why.
  // Reported exactly that way: "clicking book button just goes to calendar".
  //
  // So if nothing came up, say what this gate is waiting on. The delay is
  // longer than the checklist's own 600ms render delay so a checklist that
  // IS coming wins and this stays quiet.
  var _why = [];
  if (!payoutReady) _why.push('connect your payout account');
  setTimeout(function () {
    if (document.getElementById('onboardingOverlay')) return;   // checklist is up
    if (typeof window.showStyledModal !== 'function') return;
    var msg = _why.length
      ? 'Before you can book a gig you need to ' + _why.join(' and ') + '. ' +
        (_why.length > 1 ? 'Both live' : 'It lives') + ' in the Payments tab.'
      : "We couldn't confirm your payout setup just now. Open the Payments " +
        'tab to check it, then try booking again.';
    window.showStyledModal(
      'Finish your payout setup',
      '<p style="margin:0;line-height:1.6;">' + msg + '</p>',
      [
        { text: 'Not now', style: 'ghost' },
        { text: 'Open Payments', style: 'primary', onClick: function () {
            if (typeof window.goToPaymentSettings === 'function') {
              window.goToPaymentSettings();
            }
          } }
      ]
    );
  }, 900);
  return false;
}
window.checkArtistPaymentMethod = checkArtistPaymentMethod;

async function loadArtistEarningsHistory() {
  var artistId = getArtistId();
  if (!artistId) return;
  try {
    var res = await fetch('/api/stripe/artist/' + artistId + '/transactions', { credentials: 'include' });
    if (!res.ok) return;
    var txns = await res.json();
    var container = document.getElementById('artistEarningsHistory');
    if (!txns || txns.length === 0) { container.innerHTML = '<p style="color:var(--text-muted);font-size:0.875rem;">No earnings history yet</p>'; return; }

    // Store data for sorting/pagination/export
    var nowMs = Date.now();
    // Note: pre-gig cancellations DELETE the transaction entirely (in
    // cleanup_gig_records) so they never reach this list. Rows here with
    // status='payment_cancelled' are post-gig payment cancellations — venue
    // refused to pay after the gig. Artist should see these as "Cancelled red".
    window._artistEarnData = txns.map(function(t) {
      // Audit fix (May 2026 part 9): distinguish payment-failure states
      // (transfer_failed, payment_failed) from in-flight "Processing" rather
      // than burying them under the same orange "Processing" pill. Failed
      // payouts need the artist to contact support; calling them "Processing"
      // hid real problems for days. Now failure rows render distinctly.
      var statusMap = { paid:'Paid', transferred:'Processing', test:'Test', scheduled:'Upcoming', pending:'Upcoming', charged:'Processing', pending_transfer:'Processing', charge_retry:'Retrying', payment_failed:'Payment Issue', transfer_failed:'Transfer Issue', payment_cancelled:'Cancelled', free_trial:'Venue pays you' };
      var colorMap = { paid:'#10b981', transferred:'#f59e0b', test:'#60a5fa', scheduled:'#8b5cf6', pending:'#8b5cf6', charged:'#f59e0b', pending_transfer:'#f59e0b', charge_retry:'#f97316', payment_failed:'#dc2626', transfer_failed:'#dc2626', payment_cancelled:'#f97316', free_trial:'#f59e0b' };
      var statusTip = { transferred:'Transfer sent to your Stripe account — funds held while the venue payment settles, then released to your bank (typically 5–7 business days after the gig)', paid:'Deposited in your bank account', scheduled:'Scheduled for processing after the gig', pending:'Pending processing', charged:'Venue charged — transfer in progress (bank deposit typically 5–7 business days after the gig)', pending_transfer:'Payment processing — payout typically arrives within 5–7 business days of the gig', charge_retry:'Retrying — last attempt failed, scheduler will try again soon', payment_failed:'⚠ Venue charge failed — contact GigsFill support to resolve', transfer_failed:'⚠ Transfer to your Stripe account failed — your bank/account info may need updating. Contact GigsFill support.', upcoming:'Gig is upcoming — payout will process after the gig completes', free_trial:'The venue pays you directly for this gig — GigsFill is not processing this payment.' };
      window._artistEarnStatusTip = statusTip;
      // Jun 2026: split "transferred" into 3 sub-states using the
      // bank_settlement_status snapshot the payout poller writes hourly.
      // Lets the artist see WHY a payout is taking days instead of the
      // opaque "Processing" they used to see.
      //   bank_settlement_status='pending'   → 'At Stripe (review hold)'
      //   bank_settlement_status='available' → 'Available — payout {date}'
      //   (no snapshot yet)                  → 'Processing' (fallback)
      //
      // hasKnownLabel:true tells the TERMINAL lifecycle override below
      // to leave our label alone — without that flag, the override
      // forces every non-terminal past-dated row to "Processing",
      // erasing the work above.
      var hasDetailedTransferredLabel = false;
      if (t.status === 'transferred') {
        var bss = t.bank_settlement_status;
        if (bss === 'pending') {
          statusMap.transferred = 'At Stripe (review hold)';
          colorMap.transferred = '#f59e0b';
          statusTip.transferred = 'Money transferred to your Stripe Connect account on the gig day. Stripe is holding the funds during their standard review period (typically 2–7 days for new accounts). Once released, the next scheduled payout to your bank will follow automatically. Track on Stripe Dashboard → Connect → your account → Balance.';
          hasDetailedTransferredLabel = true;
        } else if (bss === 'available') {
          var expIso = t.payout_expected_at;
          var dateStr = '';
          if (expIso) {
            try {
              var d = new Date(expIso + 'T00:00:00');
              dateStr = ' (arrives ' + d.toLocaleDateString(undefined, {month:'short', day:'numeric'}) + ')';
            } catch (_) {}
          }
          statusMap.transferred = 'Available — payout queued' + dateStr;
          colorMap.transferred = '#3b82f6'; // blue — closer to done than "processing" orange
          statusTip.transferred = 'Funds have cleared Stripe\'s hold and are queued for the next payout to your bank' + (expIso ? ', expected on ' + expIso + '.' : '. Watch your bank account in the next 1–3 business days.');
          hasDetailedTransferredLabel = true;
        }
      }
      // Format time from "HH:MM" 24h or similar to 12h display
      var rawTime = t.gig_time || t.start_time || '';
      var displayTime = rawTime;
      if (rawTime && rawTime.indexOf(':') > -1) {
        var parts = rawTime.split(':');
        var h = parseInt(parts[0], 10);
        var m = parts[1] || '00';
        var ampm = h >= 12 ? 'PM' : 'AM';
        h = h % 12 || 12;
        displayTime = h + ':' + m + ' ' + ampm;
      }
      var artistPayout = (t.artist_payout_cents || 0) / 100;
      var gigFee = (t.amount_cents || 0) / 100;
      var rawTimeSort = t.gig_time || t.start_time || '00:00';
      var timeParts = rawTimeSort.split(':');
      var timeSortVal = parseInt(timeParts[0] || 0) * 60 + parseInt(timeParts[1] || 0);
      var dateTimeSort = (t.gig_date ? new Date(t.gig_date + 'T00:00:00').getTime() : 0) + timeSortVal * 60000;

      // Lifecycle:
      //   Future (dateTimeSort > nowMs): "Upcoming" purple
      //   Past + non-terminal status: "Processing" orange (gig started, payout pending)
      //   Terminal: use status map (Paid green, Cancelled red)
      // free_trial is terminal — no money will ever move through GigsFill for
      // this row. The Upcoming/Processing override doesn't apply; the label
      // says who pays instead (and never that the venue is on a trial, which
      // is between GigsFill and them).
      // `suspended` is terminal too (2026-12-01): `convert_to_self_pay`
      // leaves the artist's row typed `artist_payout` and suspended --
      // "no money moves for this" -- and without it here a past row fell
      // through to the lifecycle override and read "Processing" for ever.
      // The `self_paid` branch below already skips that override, so this
      // is belt-and-braces for a row the server fails to flag.
      var TERMINAL = { paid:1, payment_cancelled:1, payment_failed:1, transfer_failed:1, free_trial:1, fee_accrued:1, suspended:1 };
      var displayStatus = statusMap[t.status] || 'Pending';
      var displayColor  = colorMap[t.status] || '#f59e0b';
      // 2026-11-17: on a gig the VENUE pays, the only true status is the
      // act's own. Set here as well as in the table cell, because this is
      // what the Status column sorts on and what the CSV and PDF exports
      // print -- "Processing" would claim GigsFill is doing something with
      // money it never touches.
      if (t.self_paid) {
        displayStatus = t.tracked_status === 'paid' ? 'Paid by venue'
                                                    : 'Pending — venue pays';
        displayColor  = t.tracked_status === 'paid' ? '#10b981' : '#f59e0b';
      }
      // Skip the lifecycle override (Upcoming/Processing) when:
      //   1. The row is in a TERMINAL status (paid/cancelled/etc) — by design
      //   2. The 'transferred' row has a known bank-settlement sub-state —
      //      our label above is more specific than "Processing"
      var skipLifecycleOverride = TERMINAL[t.status] || hasDetailedTransferredLabel
        || t.self_paid;
      if (!skipLifecycleOverride) {
        if (dateTimeSort > nowMs) {
          displayStatus = 'Upcoming';
          displayColor  = '#8b5cf6';  // purple
        } else {
          displayStatus = 'Processing';
          displayColor  = '#f59e0b';  // orange
        }
      }

      return {
        venue_name: t.venue_name || 'Venue',
        venue_id: t.resolved_venue_id || '',
        gig_id: t.gig_id || 0,
        // 2026-11-17: the venue pays this one itself (free trial or Venue
        // Pays), so GigsFill has no status to report and the only one worth
        // showing is the act's own -- Pending until they say they were paid.
        self_paid: !!t.self_paid,
        payer: t.payer || '',
        tracked_status: t.tracked_status || 'pending',
        // Pending until every band member line is ticked.
        splits_state: t.splits_state || 'pending',
        gig_date: t.gig_date || '',
        gig_date_sort: dateTimeSort,
        gig_time: displayTime,
        gig_fee: gigFee,
        platform_fee: gigFee - artistPayout,
        total_paid: artistPayout,
        amount: artistPayout,
        status: displayStatus,
        statusColor: displayColor,
        rawStatus: t.status || 'pending',
        cancel_reason: t.cancel_reason || '',
        // Slot deal info — present when the artist's slot is a door
        // deal; null/undefined for flat-pay rows. Powers the
        // "$10 guarantee + 50% door · $15 receipts" sub-line under
        // the Gig Pay column.
        slot_detail: t.slot_detail || null,
        // What the venue took out of this booking for its public
        // performance licenses (2026-12-23). `gig_fee` above is already
        // NET of it -- `amount_cents` carries the net, which is what the
        // payout really moves -- so this is the only thing on the row that
        // can explain why the figure is lower than the gig said. A snapshot
        // taken at booking, so it stays true after the venue's settings
        // change.
        pro_deduction: (t.pro_license_deduction_cents || 0) / 100
      };
    });
    window._artistEarnSort = { col: 'gig_date_sort', dir: -1 };  // descending: most recent first
    window._artistEarnFilter = 'all';
    window._artistEarnPage = 1;
    renderArtistEarningsTable();
  } catch (e) { console.error('Load earnings error:', e); }
}

function renderArtistEarningsTable() {
  var container = document.getElementById('artistEarningsHistory');
  var data = (window._artistEarnData || []).slice();
  var sort = window._artistEarnSort || { col: 'gig_date_sort', dir: 1 };
  var page = window._artistEarnPage || 1;
  var perPage = 10;
  var now = Date.now();

  // Apply pending/completed/all filter
  var filterMode = window._artistEarnFilter || 'all';
  data = data.filter(function(t) {
    if (filterMode === 'all') return true;
    var isPast = t.gig_date_sort < now;
    return filterMode === 'completed' ? isPast : !isPast;
  });

  // Sort
  data.sort(function(a, b) {
    var av = a[sort.col], bv = b[sort.col];
    if (typeof av === 'string') av = av.toLowerCase();
    if (typeof bv === 'string') bv = bv.toLowerCase();
    if (av < bv) return -1 * sort.dir;
    if (av > bv) return 1 * sort.dir;
    return 0;
  });

  var totalPages = Math.max(1, Math.ceil(data.length / perPage));
  if (page > totalPages) page = totalPages;
  window._artistEarnPage = page;
  var start = (page - 1) * perPage;
  var pageData = data.slice(start, start + perPage);

  var arrow = function(col) {
    if (sort.col !== col) return ' <span style="opacity:0.3;font-size:0.65rem;">⇅</span>';
    return sort.dir === 1 ? ' <span style="font-size:0.65rem;">▲</span>' : ' <span style="font-size:0.65rem;">▼</span>';
  };

  var hdrStyle = 'cursor:pointer;user-select:none;padding:8px 10px;font-size:0.75rem;font-weight:700;color:var(--text-muted);text-transform:uppercase;letter-spacing:0.05em;border-bottom:1px solid rgba(255,255,255,0.08);white-space:nowrap;';
  var html = '<table style="width:100%;border-collapse:collapse;table-layout:fixed;">';
  // 2026-11-17: Band Splits is its own column, to the right of Status --
  // the owner: *"let's add another column to the right of STATUS, called
  // Band Splits, then move the button... on the same line as Paid but under
  // new column Band Splits."*
  // Date and Venue give up a little so the pair above fits on one line.
  html += '<colgroup><col style="width:9%"><col style="width:8%"><col style="width:15%"><col style="width:11%"><col style="width:12%"><col style="width:11%"><col style="width:14%"><col style="width:20%"></colgroup>';
  html += '<thead><tr>';
  html += '<th style="' + hdrStyle + 'text-align:left;" onclick="artistEarnSortBy(\'gig_date_sort\')">Date' + arrow('gig_date_sort') + '</th>';
  html += '<th style="' + hdrStyle + 'text-align:left;">Time</th>';
  html += '<th style="' + hdrStyle + 'text-align:left;" onclick="artistEarnSortBy(\'venue_name\')">Venue' + arrow('venue_name') + '</th>';
  html += '<th style="' + hdrStyle + 'text-align:left;" onclick="artistEarnSortBy(\'gig_fee\')">Gig Pay' + arrow('gig_fee') + '</th>';
  html += '<th style="' + hdrStyle + 'text-align:left;" onclick="artistEarnSortBy(\'platform_fee\')">Platform Fee' + arrow('platform_fee') + '</th>';
  html += '<th style="' + hdrStyle + 'text-align:left;" onclick="artistEarnSortBy(\'total_paid\')">Total Paid' + arrow('total_paid') + '</th>';
  html += '<th style="' + hdrStyle + 'text-align:left;" onclick="artistEarnSortBy(\'status\')">Status' + arrow('status') + '</th>';
  html += '<th style="' + hdrStyle + 'text-align:left;" onclick="artistEarnSortBy(\'splits_state\')">Band Splits' + arrow('splits_state') + '</th>';
  html += '</tr></thead><tbody>';

  // Audit fix (May 2026 part 8): escape venue_name; clamp id.
  var _asp_esc = function(s){return String(s == null ? '' : s).replace(/[&<>"']/g, function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];});};
  pageData.forEach(function(t) {
    var link = t.venue_id
      // 2026-11-17: a new tab, like the By Venue list below already does.
      // Earnings History is a page people read down; following a venue link
      // in place loses their sort, their filter and their page number.
      ? '<a href="/app/venue-profile.html?venue_id=' + (parseInt(t.venue_id, 10) || 0) + '" target="_blank" rel="noopener" style="color:var(--text-white);text-decoration:none;border-bottom:1px dashed rgba(255,255,255,0.3);" onmouseover="this.style.color=\'#a78bfa\'" onmouseout="this.style.color=\'var(--text-white)\'">' + _asp_esc(t.venue_name) + '</a>'
      : _asp_esc(t.venue_name);
    var isCancelled = t.rawStatus === 'payment_cancelled';
    // Door-deal breakdown — moved from an inline sub-line to a hover
    // tooltip. The Gig Pay number stays compact; hovering reveals the
    // slot breakdown. Built only when this row's slot is a door deal;
    // flat-pay rows have no tooltip (the amount IS the whole story).
    // Hover tooltip — render for EVERY row, not just door deals.
    // For flat-pay rows the breakdown column reads "flat" in muted
    // color so the user can still see at a glance that the listed
    // amount IS the whole story. For legacy rows that pre-date the
    // gig_slots table (slot_detail null), synthesize a minimal slot
    // from the row's own data so the hover bubble still appears.
    var hoverHtml = '';
    if (window.buildPaySlotTooltip) {
      var slotForHover = t.slot_detail || {
        slot_number: null,
        artist_name: null,         // counterparty handled by 2nd arg
        pay: t.gig_fee,            // dollars, helper detects via sd.pay
        deal_type: 'flat',
        // A legacy row has no gig_slots entry, and the license deduction
        // lives on the transaction either way -- so it has to be carried
        // onto the synthesized slot as well, or the hover explains the
        // figure on modern rows and not on old ones.
        pro_license_deduction_cents: t.pro_deduction * 100,
      };
      hoverHtml = window.buildPaySlotTooltip([slotForHover], t.venue_name);
    }
    // Gig fee cell. When a hover tooltip is present, wrap the amount
    // in a positioning host with cursor:help + dashed-underline so
    // the user knows there's detail to peek at.
    var feeAmt = '$' + t.gig_fee.toFixed(2);
    var feeStyled = isCancelled
      ? '<span style="color:#9ca3af;text-decoration:line-through;">' + feeAmt + '</span>'
      : feeAmt;
    var gigFeeCell = hoverHtml
      ? '<span class="gf-pay-hover-host" style="position:relative;cursor:help;border-bottom:1px dashed rgba(255,255,255,0.25);">' + feeStyled + hoverHtml + '</span>'
      : feeStyled;
    // Public performance licensing (2026-12-23). The venue recovered part
    // of its ASCAP/BMI fees from this booking, and `gig_fee` is ALREADY the
    // net -- so without this line the act sees a smaller number than the
    // gig quoted and nothing that says why. The sub-line names the amount
    // and the `title` carries the whole explanation.
    if (t.pro_deduction > 0) {
      var _proTip = 'The venue recovered $' + t.pro_deduction.toFixed(2)
        + ' of its public performance license fees (ASCAP, BMI and the like)'
        + ' from this booking. The pay shown here is after that deduction.'
        /* No claim about a contract: a venue may not use one, and the
           sentence was false for exactly those nights (2026-12-23). The
           deduction is disclosed before booking and here; where there is
           a contract it carries the clause too, but this is not the
           place that can promise it. */
        + ' Keeping those licenses'
        + ' is the venue\'s own responsibility; this is a share of what they'
        + ' cost.';
      gigFeeCell += '<div style="font-size:0.7rem;color:#f59e0b;margin-top:2px;cursor:help;'
        + 'border-bottom:1px dotted rgba(245,158,11,0.5);display:inline-block;" title="'
        + _asp_esc(_proTip) + '">&minus;$' + t.pro_deduction.toFixed(2)
        + ' licensing \u24D8</div>';
    }
    /* Total Paid hover (2026-12-24). The venue's side of this table has
       carried one since Jul 2026 and the artist's cell had none at all,
       so the act could see three numbers in a row and nothing saying how
       they relate -- which on a night with a licensing recovery is the
       one place the arithmetic needs explaining.

       It answers the MONEY question only. The Status column already
       carries a per-state tooltip from `statusTip` (where the money is,
       when the bank will see it, what to do if it failed), and two
       tooltips in one row explaining the same thing is worse than one.

       The platform-fee sentence is BRANCHED, not asserted. "GigsFill
       takes nothing out of artist pay" is the policy and is true of
       every current row -- and it is FALSE on 15 real `artist_payout`
       rows whose `amount_cents` exceeds their `artist_payout_cents`
       (gigs 496 through 591, before the fee moved wholly onto the
       venue). Those rows are still in somebody's Earnings History, so
       the copy reads the row's own figure rather than restating the
       policy at it. */
    var _apFeeNote;
    if (t.platform_fee > 0) {
      _apFeeNote = ' $' + t.platform_fee.toFixed(2)
        + ' was taken out as a platform fee.';
    } else if (t.self_paid) {
      /* A free trial or a Venue Pays night is charged NO platform fee at
         all, so naming the venue as the one who pays it would describe a
         charge nobody made. The half that is true, and the half the act
         is actually asking about, is that nothing came out of the pay. */
      _apFeeNote = ' Nothing was taken out of your pay.';
    } else {
      _apFeeNote = ' GigsFill takes nothing out of artist pay \u2014 the'
        + ' venue pays the platform fee.';
    }
    var _apTip;
    if (isCancelled) {
      /* No fee note and no licensing clause: nothing moved, so there is
         nothing for either to describe. */
      _apTip = 'The venue cancelled the payment for this gig, so no payout'
        + ' was made. If you played it, contact the venue directly.';
    } else if (t.self_paid) {
      /* Free trial or Venue Pays -- GigsFill is not the payer, so a
         sentence about transfers and bank accounts would be wrong. The
         platform fee note is still right: it is about artist pay, not
         about who hands it over. */
      _apTip = 'The venue pays you this $' + t.total_paid.toFixed(2)
        + ' directly \u2014 GigsFill is not processing a payment for this'
        + ' gig, so mark it as paid once you have the money.'
        + _apFeeNote;
    } else if (t.rawStatus === 'paid') {
      _apTip = '$' + t.total_paid.toFixed(2) + ' was paid out to you for'
        + ' this gig.' + _apFeeNote;
    } else if (t.rawStatus === 'payment_failed'
               || t.rawStatus === 'transfer_failed') {
      _apTip = '$' + t.total_paid.toFixed(2) + ' is what you are owed for'
        + ' this gig. The payment has not gone through \u2014 see the'
        + ' Status column.' + _apFeeNote;
    } else {
      _apTip = '$' + t.total_paid.toFixed(2) + ' is what GigsFill will pay'
        + ' you for this gig.' + _apFeeNote;
    }
    /* The licensing clause, and it names the GROSS for the same reason
       the venue's does: the act agreed to a figure and this cell shows a
       smaller one. The Gig Pay column's own sub-line explains WHAT the
       deduction is; this closes the arithmetic, so it stays one
       sentence rather than repeating that paragraph. Off a cancelled
       row, where no pay is owed at all. */
    if (t.pro_deduction > 0 && !isCancelled) {
      _apTip += ' The gig pays $' + (t.gig_fee + t.pro_deduction).toFixed(2)
        + ', less $' + t.pro_deduction.toFixed(2)
        + ' toward the venue\'s public performance licenses.';
    }
    var _apTipEsc = _asp_esc(_apTip);
    var totalPaidCell = isCancelled
      ? '<span title="' + _apTipEsc + '" style="color:#ef4444;font-weight:700;cursor:help;border-bottom:1px dashed rgba(239,68,68,0.4);">$0.00</span>'
      : '<span title="' + _apTipEsc + '" style="color:#10b981;font-weight:700;cursor:help;border-bottom:1px dashed rgba(16,185,129,0.4);">$' + t.total_paid.toFixed(2) + '</span>';
    html += '<tr style="border-bottom:1px solid rgba(255,255,255,0.04);">';
    html += '<td style="padding:10px;font-size:0.85rem;color:var(--text-gray);">' + t.gig_date + '</td>';
    html += '<td style="padding:10px;font-size:0.85rem;color:var(--text-gray);">' + (t.gig_time || '') + '</td>';
    html += '<td style="padding:10px;font-size:0.85rem;color:var(--text-white);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + link + '</td>';
    html += '<td style="padding:10px;font-size:0.85rem;color:var(--text-white);">' + gigFeeCell + '</td>';
    html += '<td style="padding:10px;font-size:0.85rem;color:var(--text-muted);">$' + t.platform_fee.toFixed(2) + '</td>';
    html += '<td style="padding:10px;font-size:0.85rem;">' + totalPaidCell + '</td>';
    if (isCancelled) {
      var baseMsg = "Venue has cancelled the payment for this gig. If you disagree, reach out directly to the venue to settle dispute.";
      var reasonTip = ' title="' + baseMsg + (t.cancel_reason ? ' Reason for cancellation: ' + t.cancel_reason.replace(/"/g, '&quot;') : '') + '"';
      html += '<td style="padding:10px;font-size:0.75rem;font-weight:600;color:#f97316;cursor:help;"' + reasonTip + '>Cancelled ⓘ</td>';
    } else if (t.self_paid) {
      // The venue pays this one directly, so the status is the band's own
      // record. "Calculate Band Splits" is an action rather than a state --
      // it opens the panel and the dropdown snaps back (2026-11-17, the
      // owner: *"have a small dropdown that says Pending (should be
      // default), Calculate Band Splits and Mark as Paid"*).
      // 2026-11-17: one sentence for both, naming neither arrangement. The
      // owner: *"this info is not for anyone to know but me and the
      // venue."* What the artist needs is who pays them, which this says.
      var _payerWord = 'This venue pays its artists directly';
      html += '<td style="padding:10px;">'
        + '<select class="gf-dark-select" style="font-size:0.72rem;padding:5px 26px 5px 8px;"'
        + ' data-tooltip="' + _payerWord + ', so GigsFill never handles this money.&#10;'
        + 'Keep your own record here: Pending until they have paid you."'
        + ' onchange="artistEarnStatusPick(this, ' + (parseInt(t.gig_id, 10) || 0) + ')">'
        + '<option value="pending"' + (t.tracked_status === 'paid' ? '' : ' selected') + '>Pending</option>'
        + '<option value="paid"' + (t.tracked_status === 'paid' ? ' selected' : '') + '>Mark as Paid</option>'
        // "Calculate Band Splits" was a third entry here until the splits
        // got a column of their own (2026-11-17). One way in beats two, and
        // an action in a list of states always read oddly.
        + '</select>'
        + (t.tracked_status === 'paid'
            ? '<div style="font-size:0.66rem;color:#10b981;margin-top:3px;">✓ Venue paid</div>'
            : '<div style="font-size:0.66rem;color:var(--text-muted);margin-top:3px;">Venue pays you</div>')
        + '</td>';
    } else {
      var tip = (window._artistEarnStatusTip && window._artistEarnStatusTip[t.rawStatus]) || '';
      var tipAttr = tip ? ' title="' + tip + '" style="padding:10px;font-size:0.75rem;font-weight:600;color:' + t.statusColor + ';cursor:help;"' : ' style="padding:10px;font-size:0.75rem;font-weight:600;color:' + t.statusColor + ';"';
      var statusIcon = t.rawStatus === 'transferred' ? ' ⓘ' : (t.rawStatus === 'paid' ? ' ✓' : '');
      html += '<td' + tipAttr + '>' + t.status + statusIcon + '</td>';
    }
    // ── Band Splits: the button, with how far along it is underneath ──────
    var _gid = parseInt(t.gig_id, 10) || 0;
    if (_gid) {
      var _paidOut = t.splits_state === 'paid';
      // Side by side on one line, on the owner's second look: *"i do like
      // having everything on one line, so on the Band Split column we are
      // adding, let's put the two buttons next to each other."*
      html += '<td style="padding:10px 6px;">'
        + '<div style="display:flex;gap:6px;align-items:center;flex-wrap:nowrap;">'
        + '<button onclick="artistToggleSplits(' + _gid + ')" class="btn ghost-outline"'
        + ' style="font-size:0.66rem;padding:4px 8px;white-space:nowrap;"'
        + ' data-tooltip="Work out what each band member is owed from this gig,&#10;'
        + 'and tick them off as you pay them.">Band Splits</button>'
        + '<span id="splitsState-' + _gid + '"'
        + ' data-tooltip="Paid once every band member line is ticked."'
        + ' style="font-size:0.66rem;font-weight:600;white-space:nowrap;padding:3px 7px;'
        + 'border-radius:10px;border:1px solid ' + (_paidOut ? 'rgba(16,185,129,0.45)' : 'var(--border)')
        + ';color:' + (_paidOut ? '#10b981' : 'var(--text-muted)') + ';">'
        + (_paidOut ? '✓ Paid' : 'Pending') + '</span>'
        + '</div></td>';
    } else {
      html += '<td style="padding:10px;"></td>';
    }
    html += '</tr>';
    // The splits panel lives in a row of its own underneath, so the table's
    // seven columns are untouched by it.
    if (t.gig_id) {
      html += '<tr id="splitsRow-' + (parseInt(t.gig_id, 10) || 0) + '" style="display:none;">'
        + '<td colspan="8" style="padding:0 10px 14px;"><div id="splitsBody-'
        + (parseInt(t.gig_id, 10) || 0) + '"></div></td></tr>';
    }
  });
  html += '</tbody></table>';

  // Pagination
  if (totalPages > 1) {
    var btnStyle = 'background:rgba(255,255,255,0.05);border:1px solid var(--glass-border,rgba(255,255,255,0.1));color:var(--text);padding:4px 10px;border-radius:4px;font-size:0.75rem;cursor:pointer;';
    var disStyle = btnStyle + 'opacity:0.3;cursor:default;';
    html += '<div style="display:flex;justify-content:flex-end;align-items:center;gap:8px;margin-top:10px;font-size:0.75rem;color:var(--text-muted);">';
    html += '<span>Page ' + page + ' of ' + totalPages + '</span>';
    html += '<button onclick="artistEarnGoPage(' + (page - 1) + ')" style="' + (page <= 1 ? disStyle : btnStyle) + '" ' + (page <= 1 ? 'disabled' : '') + '>◀ Prev</button>';
    html += '<button onclick="artistEarnGoPage(' + (page + 1) + ')" style="' + (page >= totalPages ? disStyle : btnStyle) + '" ' + (page >= totalPages ? 'disabled' : '') + '>Next ▶</button>';
    html += '</div>';
  }
  container.innerHTML = html;
}

function artistEarnSortBy(col) {
  var s = window._artistEarnSort;
  if (s.col === col) { s.dir *= -1; } else { s.col = col; s.dir = col === 'gig_date_sort' ? -1 : 1; }
  window._artistEarnPage = 1;
  renderArtistEarningsTable();
}
function artistEarnGoPage(p) { window._artistEarnPage = p; renderArtistEarningsTable(); }

function exportArtistEarnings(format) {
  var data = window._artistEarnData;
  if (!data || data.length === 0) return;
  if (format === 'excel') {
    // 2026-09-16: same formatting pass as venue export. $ prefix on
    // every money column, strip ✓/🎟 glyphs from Status (mojibake in
    // Excel's default Windows-1252 CSV import), UTF-8 BOM so any
    // remaining accents render correctly.
    var _stripDecor = function(s) {
      return String(s == null ? '' : s)
        .replace(/[✓✔✅]/g, '')
        .replace(/\uD83C[\uDF9F\uDFAB]/g, '')
        .replace(/\s+/g, ' ')
        .trim();
    };
    var BOM = '﻿';
    var csv = BOM + 'Date,Time,Venue,Gig Pay,Platform Fee,Total Paid,Status\n';
    data.forEach(function(t) {
      var totalPaid = t.rawStatus === 'payment_cancelled' ? 0 : t.total_paid;
      csv += t.gig_date + ',' +
             (t.gig_time || '') + ',' +
             '"' + t.venue_name.replace(/"/g,'""') + '",' +
             '$' + t.gig_fee.toFixed(2)         + ',' +
             '$' + t.platform_fee.toFixed(2)    + ',' +
             '$' + totalPaid.toFixed(2)         + ',' +
             _stripDecor(t.status) + '\n';
    });
    var blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    var a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'earnings_history.csv'; a.click();
  } else if (format === 'pdf') {
    // Audit fix (May 2026 part 8): escape every interpolated field in the
    // print-export popup. Previously venue_name + status went into the popup
    // raw, allowing same-origin XSS via a malicious venue name.
    var _esc_pe = function(s){return String(s == null ? '' : s).replace(/[&<>"']/g, function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];});};
    var w = window.open('', '_blank');
    w.document.write('<html><head><title>Earnings History</title><style>' +
      '@page{size:landscape;margin:10mm 12mm;}' +
      'body{font-family:Arial,sans-serif;padding:10px 15px;}' +
      // Same grid + date-boundary treatment as the venue billing PDF.
      'table{width:100%;border-collapse:collapse;margin-top:12px;border:1px solid #333;}' +
      'th,td{border:1px solid #666;padding:6px 8px;text-align:left;font-size:12px;white-space:nowrap;}' +
      'th{background:#f4f4f4;font-weight:bold;border-bottom:2px solid #333;}' +
      'tr:nth-child(even){background:#fafafa;}' +
      'tr.date-boundary td{border-top:2px solid #333;}' +
      '.right{text-align:right;}' +
      '.cancelled{color:#ef4444;}' +
      '</style></head><body>');
    w.document.write('<h2 style="margin-bottom:4px;">Earnings History</h2><p style="margin-top:0;font-size:12px;color:#666;">Exported: ' + _esc_pe(new Date().toLocaleDateString()) + '</p>');
    w.document.write('<table><tr><th>Date</th><th>Time</th><th>Venue</th><th class="right">Gig Pay</th><th class="right">Platform Fee</th><th class="right">Total Paid</th><th>Status</th></tr>');
    // Same date-boundary tracker as the venue PDF export — every row
    // that starts a new date group gets a thicker top border via the
    // .date-boundary class.
    var _prevDate = null;
    data.forEach(function(t) {
      var isCancelled = t.rawStatus === 'payment_cancelled';
      var totalPaidStr = isCancelled ? '<span class="cancelled">$0.00</span>' : '$' + t.total_paid.toFixed(2);
      // Strip ✓ / 🎟 from status same as CSV — the print sheet colors
      // Cancelled red, so bare "Paid" / "Free Trial" reads cleanly.
      var _statusPlain = String(t.status || '').replace(/[✓✔✅]/g, '').replace(/\uD83C[\uDF9F\uDFAB]/g, '').replace(/\s+/g, ' ').trim();
      var statusStr = isCancelled ? '<span class="cancelled">Cancelled</span>' : _esc_pe(_statusPlain);
      var rowClass = (_prevDate !== t.gig_date) ? ' class="date-boundary"' : '';
      _prevDate = t.gig_date;
      w.document.write('<tr' + rowClass + '><td>' + _esc_pe(t.gig_date) + '</td><td>' + _esc_pe(t.gig_time || '') + '</td><td>' + _esc_pe(t.venue_name) + '</td><td class="right">$' + t.gig_fee.toFixed(2) + '</td><td class="right">$' + t.platform_fee.toFixed(2) + '</td><td class="right">' + totalPaidStr + '</td><td>' + statusStr + '</td></tr>');
    });
    w.document.write('</table></body></html>');
    w.document.close();
    w.print();
  }
  var dd = document.getElementById('artistEarnExportDD');
  if (dd) dd.style.display = 'none';
}

async function loadArtistW9Status() {
  var artistId = getArtistId();
  if (!artistId) return;
  try {
    var res = await fetch('/api/artists/' + artistId + '/w9', { credentials: 'include' });
    if (!res.ok) { window._artistW9Ready = false; return; }
    var data = await res.json();
    // W9 exists if no 'status: not_filed' and not needing recertification
    window._artistW9Ready = !(data.status === 'not_filed') && !data.needs_recertification;
  } catch (e) { window._artistW9Ready = false; }
}

async function loadArtistPaymentSettings() {
  if (window._artistAccessDenied) return;
  // Fetch artist fee percentage
  try {
    var cfgRes = await fetch('/api/stripe/config', { credentials: 'include' });
    if (cfgRes.ok) {
      var cfg = await cfgRes.json();
      // The clause is ADDED when a fee exists rather than removed when it
      // does not. Built the other way round, a failed config fetch left the
      // static markup asserting a deduction — the page would tell an artist
      // they are charged precisely when it could not find out whether they
      // are. Failing to the simpler true sentence is the safe direction.
      var clauseEl = document.getElementById('artistFeeClause');
      var pct = Number(cfg.artist_fee_percent || 0);
      if (clauseEl && pct > 0) {
        var shown = pct % 1 === 0 ? String(pct) : pct.toFixed(1);
        clauseEl.textContent = ' (minus the GigsFill service fee of ' + shown + '%)';
      }
    }
  } catch(e) {}
  await loadArtistConnectStatus();
  // Offered beside the Connect button, so it loads with it. Its own endpoint
  // decides whether there is anything to offer; the block stays hidden when
  // there is not, which is the common case of one act per user.
  if (typeof loadReusablePayoutAccounts === 'function') {
    loadReusablePayoutAccounts();
  }
  await loadArtistW9Status();
  loadArtistEarningsHistory();
  loadArtistPayoutSummary();
  if (typeof window.loadArtistWaitlists === 'function') window.loadArtistWaitlists();
}

// Handle return from Stripe onboarding
// 2026-08-23: also actively poll /connect-status which live-fetches from
// Stripe and writes stripe_connect_onboarding_complete=1 into our DB when
// charges_enabled+payouts_enabled. Previously we relied on the Stripe
// webhook (account.updated) to update the DB, but the webhook can lag
// behind the user's browser redirect by a few seconds — during that
// window the onboarding checklist popup still showed Payments as
// "Need To Do" even though the artist had just finished onboarding.
// After the sync completes, re-fire the checklist so its display reflects
// the newly-complete status without requiring a page refresh.
function checkStripeReturn() {
  var params = new URLSearchParams(window.location.search);
  if (params.get('stripe_return') !== '1' && params.get('stripe_refresh') !== '1') return;

  var url = new URL(window.location);
  url.searchParams.delete('stripe_return');
  url.searchParams.delete('stripe_refresh');
  url.searchParams.set('tab', 'payments');
  window.history.replaceState({}, '', url);
  if (typeof switchTab === 'function') {
    setTimeout(function() { switchTab('payments'); }, 100);
  }

  // Active sync: hit /connect-status → Stripe API → DB write. Then
  // re-render the checklist so Payments shows as ✓ Completed.
  var artistId = getArtistId();
  if (!artistId) return;
  fetch('/api/stripe/artist/' + artistId + '/connect-status', { credentials: 'include' })
    .then(function(res) { return res.ok ? res.json() : null; })
    .then(function() {
      // Re-render the checklist (showModal removes any prior instance
      // before rebuilding — safe even if the popup was already open).
      if (typeof window.showOnboardingChecklist === 'function') {
        window.showOnboardingChecklist();
      }
      // Refresh the on-page Payments panel so the Stripe Connect status
      // block reflects the newly-complete state too.
      if (typeof loadArtistConnectStatus === 'function') loadArtistConnectStatus();
    })
    .catch(function() { /* silent — popup will still refresh on next tab click */ });
}

window.artistStartConnect = artistStartConnect;
window.artistOpenDashboard = artistOpenDashboard;
window.loadArtistPaymentSettings = loadArtistPaymentSettings;
window.loadArtistEarningsHistory = loadArtistEarningsHistory;

window.setArtistEarnShow = function(mode) {
  window._artistEarnFilter = mode;
  window._artistEarnPage = 1;
  // Flip sort direction: pending = ascending (soonest first), completed = descending (most recent first)
  window._artistEarnSort = { col: 'gig_date_sort', dir: (mode === 'completed' || mode === 'all') ? -1 : 1 };
  renderArtistEarningsTable();
};

// Set dropdown to "pending" on page load
document.addEventListener('DOMContentLoaded', function() {
  var sel = document.getElementById('artistEarnShowFilter');
  if (sel) sel.value = 'all';
});
window.checkStripeReturn = checkStripeReturn;
window.artistEarnSortBy = artistEarnSortBy;
window.artistEarnGoPage = artistEarnGoPage;
window.exportArtistEarnings = exportArtistEarnings;

document.addEventListener('DOMContentLoaded', checkStripeReturn);

// Close export dropdown on outside click
document.addEventListener('click', function(e) {
  var dd = document.getElementById('artistEarnExportDD');
  if (dd && dd.style.display === 'block' && !e.target.closest('[onclick*="artistEarnExportDD"]') && !dd.contains(e.target)) {
    dd.style.display = 'none';
  }
});

async function loadArtistPayoutSummary() {
  var artistId = getArtistId();
  if (!artistId) return;
  try {
    var res = await fetch('/api/stripe/artist/' + artistId + '/earnings-summary', { credentials: 'include' });
    if (!res.ok) return;
    var d = await res.json();

    var fmt = function(n) { return '$' + (n || 0).toLocaleString('en-US', { minimumFractionDigits: 0, maximumFractionDigits: 0 }); };

    // KPI bubbles
    var el = document.getElementById('payKpiThisMonth');
    if (el) el.textContent = fmt(d.earned_this_month);
    el = document.getElementById('payKpiThisYear');
    if (el) el.textContent = fmt(d.earned_this_year);
    el = document.getElementById('payKpiAllTime');
    if (el) el.textContent = fmt(d.total_earned);
    el = document.getElementById('payKpiPending');
    if (el) el.textContent = fmt(d.pending_payout);
    el = document.getElementById('payKpiGigs');
    if (el) el.textContent = (d.gigs_completed || 0);

    // Monthly bar chart
    var byMonthEl = document.getElementById('payByMonth');
    if (byMonthEl) {
      if (d.by_month && d.by_month.length > 0) {
        var maxEarned = Math.max.apply(null, d.by_month.map(function(m) { return m.earned; }));
        byMonthEl.innerHTML = d.by_month.map(function(m) {
          var pct = maxEarned ? Math.round((m.earned / maxEarned) * 100) : 0;
          return '<div style="margin-bottom:8px;">' +
            '<div style="display:flex;justify-content:space-between;font-size:0.72rem;color:var(--text-gray);margin-bottom:3px;">' +
              '<span>' + (m.month || '') + '</span>' +
              '<span style="color:var(--text);font-weight:600;">' + fmt(m.earned) + ' &middot; ' + m.gigs + ' gig' + (m.gigs !== 1 ? 's' : '') + '</span>' +
            '</div>' +
            '<div style="background:var(--border);border-radius:4px;height:8px;">' +
              '<div style="background:linear-gradient(90deg,#8b5cf6,#10b981);border-radius:4px;height:8px;width:' + pct + '%;transition:width 0.5s;"></div>' +
            '</div>' +
          '</div>';
        }).join('');
      } else {
        byMonthEl.innerHTML = '<p style="color:var(--text-gray);font-size:0.8rem;">No completed payouts yet</p>';
      }
    }

    // Per-venue breakdown
    var byVenueEl = document.getElementById('payByVenue');
    if (byVenueEl) {
      if (d.per_venue && d.per_venue.length > 0) {
        byVenueEl.innerHTML = d.per_venue.map(function(v, i) {
          var link = v.venue_id
            ? '<a href="/app/venue-profile.html?venue_id=' + v.venue_id + '" target="_blank" style="color:var(--cyan);text-decoration:none;">' + esc(v.venue_name) + '</a>'
            : esc(v.venue_name);
          return '<div style="display:flex;justify-content:space-between;align-items:center;padding:7px 0;border-bottom:1px solid var(--border);font-size:0.82rem;">' +
            '<div style="display:flex;align-items:center;gap:8px;">' +
              '<span style="color:var(--text-gray);font-size:0.7rem;width:16px;">' + (i + 1) + '</span>' +
              link +
            '</div>' +
            '<div style="text-align:right;">' +
              '<span style="font-weight:700;color:#10b981;">' + fmt(v.total_earned) + '</span>' +
              '<span style="color:var(--text-gray);font-size:0.7rem;margin-left:6px;">' + v.gig_count + ' gig' + (v.gig_count !== 1 ? 's' : '') + '</span>' +
            '</div>' +
          '</div>';
        }).join('');
      } else {
        byVenueEl.innerHTML = '<p style="color:var(--text-gray);font-size:0.8rem;">No completed payouts yet</p>';
      }
    }

  } catch(e) { console.error('Payout summary error:', e); }
}

window.loadArtistPayoutSummary = loadArtistPayoutSummary;

// Same auto-refresh wiring as venue side — only useful if the
// artist's browser hears the event (e.g. they're the same user
// viewing both pages locally during dev). Safe no-op otherwise.
window.addEventListener('gigsfill:payments-stale', function () {
  if (document.getElementById('artistEarningsHistory')) {
    loadArtistEarningsHistory();
  }
});

/* ── one payout account, several bands ──────────────────────────────────────
 *
 * 2026-11-17, the owner: "user has multiple artists, when setting up band 2,
 * let's give them the option to use the payment info from payment band 1 that
 * they can use."
 *
 * Shown only when there is something to reuse: the endpoint answers with an
 * empty list for the common case (one act per user), and this leaves the
 * block hidden rather than offering an empty dropdown. It is also hidden once
 * this act has an account of its own -- re-pointing one that may be holding
 * an unlanded payout is refused by the endpoint, so it must not be on offer.
 */
const _REMOVE_TIP_BASE =
  'Takes this payout account off this act. GigsFill would have\n'
  + 'nowhere to send your money, so you could not book gigs or ask\n'
  + 'venues for preferred status until you set one up again.';
const _REMOVE_TIP_SWITCH =
  '\n\nRemove it and you can pick one of your other acts\u2019 payout\n'
  + 'accounts from the dropdown instead, without entering any\n'
  + 'bank details again.';

async function loadReusablePayoutAccounts() {
  const wrap = document.getElementById('artistReuseAccount');
  const sel = document.getElementById('artistReuseSelect');
  const blocked = document.getElementById('artistReuseBlocked');
  const removeBtn = document.getElementById('artistRemovePayoutBtn');
  if (!wrap || !sel) return;
  if (blocked) { blocked.style.display = 'none'; blocked.textContent = ''; }
  if (removeBtn) removeBtn.setAttribute('data-tooltip', _REMOVE_TIP_BASE);
  const artistId = getArtistId();
  if (!artistId) return;
  let data;
  try {
    const r = await fetch(`/api/artists/${artistId}/payout-account/reusable`,
                          { credentials: 'include' });
    if (!r.ok) return;
    data = await r.json();
  } catch (e) { return; }
  if (!data) { wrap.style.display = 'none'; return; }

  const options = data.options || [];

  // 2026-11-17, the owner: *"the hover text over 'remove' can add that
  // explanation if the user has multiple artists to choose from."* So the
  // tooltip grows only when there is actually something to pick afterwards.
  // `data-tooltip` rather than `title` because gf-tooltip.js stashes and
  // restores `title` around a hover, and would put the old text back.
  if (removeBtn && data.has_own_account && options.length && data.can_manage) {
    removeBtn.setAttribute('data-tooltip',
                           _REMOVE_TIP_BASE + _REMOVE_TIP_SWITCH);
  }

  // Why Remove will not work yet, said before it is clicked rather than
  // after. An act that already has an account only ever sees this one.
  if (data.blocked_reason && blocked) {
    blocked.textContent = data.blocked_reason;
    blocked.style.display = 'block';
  }

  // The dropdown belongs to the empty state only: an act WITH an account
  // gets Stripe Dashboard and Remove, and switching is Remove-then-choose.
  if (!data.can_reuse || !options.length) {
    wrap.style.display = 'none';
    return;
  }

  // The first row is the prompt, not an act, so no act is ever linked by a
  // stray scroll or arrow key over a focused select.
  sel.innerHTML = '<option value="">Choose Existing Account</option>'
    + options.map(function (o) {
      // "(2 acts)" tells them the account is already shared, which is the
      // thing someone might otherwise be surprised by later.
      const shared = (o.shared_with_count > 1)
        ? ` \u2014 shared by ${o.shared_with_count} acts` : '';
      return `<option value="${parseInt(o.artist_id, 10) || 0}">` +
             `${esc(o.artist_name)}${esc(shared)}</option>`;
    }).join('');
  sel.value = '';
  wrap.style.display = 'block';
}

/**
 * Link the act chosen in the dropdown. The button is what commits it --
 * 2026-11-17, the owner: *"i had you remove the button to lock in the
 * dropdown payment method, add it back but make it a button"* -- so a
 * deliberate click is the confirmation, and no dialog is stacked on top of
 * it. What it means is on the panel above and in the button's own hover text.
 */
async function artistUseChosenAccount() {
  const sel = document.getElementById('artistReuseSelect');
  const btn = document.getElementById('artistReuseBtn');
  const err = document.getElementById('artistReuseErr');
  const artistId = getArtistId();
  if (!sel || !btn || !artistId) return;
  const sourceId = parseInt(sel.value, 10) || 0;
  if (err) { err.style.display = 'none'; err.textContent = ''; }
  if (!sourceId) {
    // The first row is a prompt, not an act. Say so rather than doing
    // nothing, which reads as a dead button.
    if (err) {
      err.style.display = 'block';
      err.textContent = 'Pick which act\u2019s payout account to use.';
    }
    return;
  }

  btn.disabled = true;
  sel.disabled = true;
  const label = btn.textContent;
  btn.textContent = 'Linking\u2026';
  try {
    const r = await fetch(`/api/artists/${artistId}/payout-account/reuse`, {
      method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source_artist_id: sourceId })
    });
    if (!r.ok) {
      let detail = 'Could not link that account.';
      try { const d = await r.json(); if (d && d.detail) detail = d.detail; } catch (e) {}
      throw new Error(detail);
    }
    // The panel it belongs to is now the wrong one: this act is set up.
    await loadArtistConnectStatus();
    await loadReusablePayoutAccounts();
    if (typeof window.showOnboardingChecklist === 'function') {
      window.showOnboardingChecklist();
    }
  } catch (e) {
    if (err) { err.style.display = 'block'; err.textContent = e.message; }
  } finally {
    // Always back, with its label: the stuck-"Creating…" lesson from the
    // profile modal earlier today.
    btn.disabled = false;
    sel.disabled = false;
    btn.textContent = label;
  }
}

/**
 * Remove this act's payout account.
 *
 * 2026-11-17, the owner: *"payment option, should also have remove payment
 * option, this puts them back into the checklist popup, can't ask for
 * preferred, book gigs, etc"*. So the confirmation says exactly that, rather
 * than asking "are you sure?" about a consequence the person cannot see.
 *
 * The refusals live on the endpoint -- a payment on the way, or a booked gig
 * where GigsFill does the paying -- and its sentence is shown as it comes
 * back, because it says which of the two it is and when to come back.
 */
function artistRemovePayoutAccount() {
  if (typeof window.showStyledModal !== 'function') { _artistDoRemove(); return; }
  window.showStyledModal(
    'Remove your payout account?',
    '<p style="margin:0;line-height:1.6;">GigsFill will have nowhere to send '
      + 'your money, so this act goes back to the setup checklist: you '
      + '<strong>won\u2019t be able to book gigs or ask venues for preferred '
      + 'status</strong> until you set a payout account up again.</p>'
      + '<p style="margin:10px 0 0;font-size:0.82rem;color:var(--text-gray);">'
      + 'Nothing is closed on Stripe\u2019s side, and payouts already sent are '
      + 'unaffected. You can connect the same account again, or reuse another '
      + 'act\u2019s.</p>',
    [{ text: 'Keep it', style: 'ghost' },
     { text: 'Remove', style: 'danger', onClick: function () { _artistDoRemove(); } }],
    { tone: 'warning' }
  );
}

async function _artistDoRemove() {
  const btn = document.getElementById('artistRemovePayoutBtn');
  const artistId = getArtistId();
  if (!artistId) return;
  if (btn) { btn.disabled = true; btn.textContent = 'Removing\u2026'; }
  try {
    const r = await fetch(`/api/artists/${artistId}/payout-account/unlink`, {
      method: 'POST', credentials: 'include' });
    if (!r.ok) {
      let detail = 'Could not remove the payout account.';
      try { const d = await r.json(); if (d && d.detail) detail = d.detail; } catch (e) {}
      throw new Error(detail);
    }
    await loadArtistConnectStatus();
    await loadReusablePayoutAccounts();
    if (typeof window.showOnboardingChecklist === 'function') {
      window.showOnboardingChecklist();
    }
  } catch (e) {
    // Its own dialog, not the reuse panel's error line: that panel is hidden
    // while an act has an account, which is exactly when this runs.
    if (typeof window.showStyledModal === 'function') {
      window.showStyledModal(
        'Not yet',
        '<p style="margin:0;line-height:1.6;">' + esc(e.message) + '</p>',
        [{ text: 'OK', style: 'primary' }], { tone: 'warning' });
    }
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = 'Remove'; }
  }
}

window.artistRemovePayoutAccount = artistRemovePayoutAccount;
window.loadReusablePayoutAccounts = loadReusablePayoutAccounts;
window.artistUseChosenAccount = artistUseChosenAccount;
