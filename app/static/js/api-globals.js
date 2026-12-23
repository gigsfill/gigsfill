/**
 * GigsFill — Global Fetch Helpers (api-globals.js)
 * =================================================
 * Drop-in replacements for raw `fetch()` that surface real backend error
 * messages instead of generic ones. Available as `window.apiGetSafe`,
 * `window.apiPostSafe`, `window.apiPutSafe`, `window.apiDeleteSafe`.
 *
 * Use in non-ESM (IIFE-style) JS files where ES module imports aren't
 * available. ESM files should use `import { apiGet, apiPost, ... } from './api.js'`
 * which has the same behavior.
 *
 * Why these exist:
 *   FastAPI HTTPException returns JSON like {"detail": "..."}. Code that does
 *   `if (!res.ok) throw new Error('Failed to load')` discards that detail and
 *   shows the user a generic message. These helpers read the response body and
 *   throw an Error containing the backend's actual reason. So a 403 with
 *   "You have a blackout on this date: Vacation" reaches the user instead of
 *   "Failed to load".
 *
 * Usage:
 *   try {
 *     const data = await window.apiPostSafe('/api/foo', { ... });
 *     // data is parsed JSON
 *   } catch (e) {
 *     alert(e.message);  // shows the backend's actual error message
 *   }
 *
 * Loaded via <script src="/app/static/js/api-globals.js"></script> early
 * in the page so it's available to all subsequent scripts.
 */
(function () {
  'use strict';

  // A gateway error never came from the app, so its body is nginx's HTML
  // page and says nothing a person can act on. What they need to know is
  // whether their change went through, and that differs by status: 502/503
  // mean the request never reached the app, while 504 means it did and the
  // answer was lost — so the first is safe to retry and the second is not.
  function _gatewayMessage(status) {
    if (status === 502 || status === 503) {
      return 'The server is unavailable right now — it may be restarting. ' +
             'Nothing was saved. Try again in a moment.';
    }
    if (status === 504) {
      return 'The server took too long to answer. The change may still have gone ' +
             'through — refresh and check before retrying.';
    }
    return null;
  }

  // 2026-11-21: this used to return only the sentence, and a caller that
  // needed the STRUCTURED half of a FastAPI detail could not get at it.
  // `venue-lineup.js` tried: it POSTed a pick with no slot, caught the 409
  // that answers with `{detail: {message, slots: [...]}}`, and asked which
  // slot from `e.detail` -- which was always undefined, because the Error
  // carried a string and nothing else. The slot question could never be
  // asked, and the refusal read as a dead end.
  //
  // So the reader now hands back the message AND the parsed detail, and
  // `_apiError` below attaches both to the Error. Purely additive: every
  // existing caller reads `e.message` and is unaffected.
  async function _readError(res) {
    const gateway = _gatewayMessage(res.status);
    if (gateway) return { message: gateway, detail: null };
    try {
      const ct = res.headers.get('content-type') || '';
      if (ct.includes('application/json')) {
        const body = await res.json();
        // FastAPI HTTPException: { "detail": "string" } or { "detail": { ... } }
        if (typeof body.detail === 'string') {
          return { message: body.detail, detail: body.detail };
        }
        if (body.detail && typeof body.detail === 'object') {
          // Structured detail (e.g. waitlist_conflict, an ambiguous pick)
          return {
            message: body.detail.message || body.detail.error
                     || JSON.stringify(body.detail),
            detail: body.detail,
          };
        }
        if (typeof body.message === 'string') {
          return { message: body.message, detail: body };
        }
        if (typeof body.error === 'string') {
          return { message: body.error, detail: body };
        }
      } else {
        const text = (await res.text() || '').trim();
        // An HTML body is an error page from something in front of the app
        // (nginx, a proxy, a captive portal). Showing the markup to a person
        // is worse than showing nothing — a user reported a dialog full of
        // "<html><head><title>502 Bad Gateway</title>..." as its message.
        const looksHtml = /^<(!doctype|html|head|body)\b/i.test(text) || /<html[\s>]/i.test(text);
        if (text && !looksHtml) return { message: text.slice(0, 300), detail: null };
      }
    } catch (_e) {
      // Body wasn't readable — fall through
    }
    return {
      message: res.statusText ? `${res.statusText} (HTTP ${res.status})`
                              : ('HTTP ' + res.status),
      detail: null,
    };
  }

  // One Error shape for all four helpers. `status` rides along because a
  // caller branching on 409-vs-403 otherwise has to parse the message.
  async function _apiError(res) {
    const read = await _readError(res);
    const err = new Error(read.message);
    err.status = res.status;
    err.detail = read.detail;
    return err;
  }

  // Audit fix (May 2026 part 6/7): wrap fetch with AbortController + timeout.
  // GET uses 45s; state-changing methods (POST/PUT/DELETE) use 90s. Slow
  // backend operations (Stripe round-trips, PDF render, email blasts) can
  // exceed 45s and would otherwise leave the server running while the client
  // retries — risking duplicate bookings/charges. 90s is long enough for the
  // slowest legit operation without making genuinely hung calls feel forever.
  // 204 handling: calling .json() on an empty body throws — _parseBodyOr204
  // returns null instead.
  const _TIMEOUT_GET_MS  = 45000;
  const _TIMEOUT_WRITE_MS = 90000;
  async function _fetchWithTimeout(url, opts, isWrite) {
    const ctrl = new AbortController();
    const ms = isWrite ? _TIMEOUT_WRITE_MS : _TIMEOUT_GET_MS;
    const timer = setTimeout(() => ctrl.abort(), ms);
    try {
      return await fetch(url, Object.assign({ signal: ctrl.signal }, opts || {}));
    } catch (e) {
      if (e && e.name === 'AbortError') {
        const _secs = Math.round(ms / 1000);
        throw new Error(`Request timed out after ${_secs}s. The operation may still have completed on the server — refresh before retrying.`);
      }
      throw e;
    } finally {
      clearTimeout(timer);
    }
  }
  // 2026-08-15: intercept the backend's email-verification lock
  // (main.py EmailVerificationMiddleware returns 403 + detail:
  // "EMAIL_NOT_VERIFIED" on state-changing calls from unverified sessions).
  // When that fires from a page like user-profile that IS reachable while
  // unverified, we bounce the user to the verify wall instead of surfacing
  // a raw "EMAIL_NOT_VERIFIED" alert. Clones the response so the body is
  // still readable by _readError on the false-negative path.
  async function _bounceIfUnverified(res) {
    if (res.status !== 403) return false;
    try {
      const body = await res.clone().json();
      if (body && body.detail === 'EMAIL_NOT_VERIFIED') {
        const ret = encodeURIComponent(window.location.pathname + window.location.search + window.location.hash);
        window.location.href = '/app/verify-email.html?redirect=' + ret;
        return true;
      }
    } catch (_) { /* not JSON, or clone failed — fall through */ }
    return false;
  }

  async function _parseBodyOr204(res) {
    if (res.status === 204) return null;
    const _len = res.headers.get('content-length');
    if (_len === '0') return null;
    try {
      return await res.json();
    } catch (_) {
      // Empty / non-JSON 2xx body — treat as success-with-no-payload.
      return null;
    }
  }

  async function apiGetSafe(url) {
    const res = await _fetchWithTimeout(url, { credentials: 'include', cache: 'no-store' }, false);
    if (!res.ok) {
      if (await _bounceIfUnverified(res)) throw new Error('EMAIL_NOT_VERIFIED');
      throw await _apiError(res);
    }
    return _parseBodyOr204(res);
  }

  async function apiPostSafe(url, body) {
    const res = await _fetchWithTimeout(url, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {})
    }, true);
    if (!res.ok) {
      if (await _bounceIfUnverified(res)) throw new Error('EMAIL_NOT_VERIFIED');
      throw await _apiError(res);
    }
    return _parseBodyOr204(res);
  }

  async function apiPutSafe(url, body) {
    const res = await _fetchWithTimeout(url, {
      method: 'PUT',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {})
    }, true);
    if (!res.ok) {
      if (await _bounceIfUnverified(res)) throw new Error('EMAIL_NOT_VERIFIED');
      throw await _apiError(res);
    }
    return _parseBodyOr204(res);
  }

  async function apiDeleteSafe(url, body) {
    // Audit fix (May 2026 part 4): accept an optional JSON body. The
    // cancel endpoints (gigs / slots / with-slots) all take payloads
    // (cancelled_by, cancellation_reason, keep_open) — callers that
    // hand-rolled raw fetch were doing it because this helper didn't
    // support that, which left them out of the {detail: "..."} error
    // surface. Now they can migrate cleanly.
    const opts = { method: 'DELETE', credentials: 'include' };
    if (body !== undefined && body !== null) {
      opts.headers = { 'Content-Type': 'application/json' };
      opts.body = JSON.stringify(body);
    }
    const res = await _fetchWithTimeout(url, opts, true);
    if (!res.ok) {
      if (await _bounceIfUnverified(res)) throw new Error('EMAIL_NOT_VERIFIED');
      throw await _apiError(res);
    }
    return _parseBodyOr204(res);
  }

  // Expose globally
  window.apiGetSafe    = apiGetSafe;
  window.apiPostSafe   = apiPostSafe;
  window.apiPutSafe    = apiPutSafe;
  window.apiDeleteSafe = apiDeleteSafe;

  /* "No price set yet", as every surface renders it. The backend's copy is
     `gig_pay.PAY_TBD`, defined beside the three-state rule it belongs to;
     `tests/test_pay_tbd.py` fails if the two drift.

     Carries no "$": a gig with no figure has no amount, and "$TBD" reads as
     a currency with a name. */
  var GF_PAY_TBD = 'TBD';
  window.GF_PAY_TBD = GF_PAY_TBD;

  /* window.gfMoneyInput(el) -- constrain a pay field as it is typed.

     2026-11-20, the owner: *"all of the Pay by Lineup text boxes are just
     one text box, make sure user can only enter two digits after decimal."*
     They were `<input type="text" inputmode="decimal">` with no limit, so
     "200.555" was accepted and then stored rounded -- the venue typed one
     figure and the gig carried another.

     The rules, in the order they matter:
       * EMPTY STAYS EMPTY. Blank means TBD now, so a formatter that
         refuses to leave the box empty takes the state away -- which is
         exactly the bug the slot pay field had ("erasing it to empty the
         default pay on slot to shows 8").
       * at most ONE "." and at most TWO digits after it
       * digits and one dot only; everything else is dropped as typed
       * commas are for READING, so they go in on blur and come out while
         the field has focus -- a thousands separator mid-keystroke fights
         the cursor, which is the other half of that same bug.

     Deliberately NOT the ATM-style right-shift that `.slot-pay-amount`
     uses. That one is established on the calendar where a venue types
     fast, but it means "500" becomes "5.00", and on a profile form that
     reads as the field mangling what you typed. */
  function gfMoneyInput(el) {
    if (!el) return;
    var v = String(el.value == null ? '' : el.value).replace(/[^0-9.]/g, '');
    var dot = v.indexOf('.');
    if (dot !== -1) {
      v = v.slice(0, dot + 1) + v.slice(dot + 1).replace(/\./g, '');
      var head = v.slice(0, dot);
      var tail = v.slice(dot + 1, dot + 3);   // at most two decimals
      v = head + '.' + tail;
    }
    el.value = v;
  }
  /* The same value with commas, for display when the field loses focus.
     Returns '' for empty so TBD's placeholder shows through.

     By DEFAULT it keeps the precision that was typed -- "100" stays
     "100" -- which is right for a pay field, where forcing cents onto a
     round number reads as the box rewriting what you entered. A field
     may opt IN to always showing cents with `data-gf-money-fixed="2"`
     (`gfBindMoneyInput(el, {fixed: 2})`), which is what the PRO
     licensing panel's annual-fee and per-show boxes do: those are
     ANNUAL accounting figures copied off an invoice, where "100" beside
     a "0.00" placeholder reads as half-entered (2026-12-23, the owner:
     *"i just put 100 in and it kept it. have it auto make it 100.00"*).
     Opt-in rather than a second formatter, and opt-in rather than a
     change of default, because every pay box on the calendar reads the
     same helper. */
  function gfMoneyBlur(el) {
    if (!el) return;
    var raw = String(el.value == null ? '' : el.value).replace(/,/g, '').trim();
    if (raw === '' || raw === '.') { el.value = ''; return; }
    var n = Number(raw);
    if (isNaN(n)) { el.value = ''; return; }
    var dec = raw.indexOf('.') !== -1 ? raw.split('.')[1].length : 0;
    var fixed = el.dataset && el.dataset.gfMoneyFixed === '2';
    el.value = n.toLocaleString('en-US', {
      minimumFractionDigits: fixed ? 2 : Math.min(dec, 2),
      maximumFractionDigits: 2 });
  }
  /* Attach both to a field, once. Idempotent so a re-render cannot
     double-bind -- but the OPTION is applied before that guard, so a
     field that was bound plainly and is later asked for cents gets
     them. */
  function gfBindMoneyInput(el, opts) {
    if (!el) return;
    if (opts && opts.fixed === 2) el.dataset.gfMoneyFixed = '2';
    if (el.dataset.gfMoneyBound === '1') return;
    el.dataset.gfMoneyBound = '1';
    el.addEventListener('input', function () { gfMoneyInput(el); });
    el.addEventListener('blur', function () { gfMoneyBlur(el); });
    el.addEventListener('focus', function () {
      el.value = String(el.value || '').replace(/,/g, '');
    });
  }
  window.gfMoneyInput = gfMoneyInput;
  window.gfMoneyBlur = gfMoneyBlur;
  window.gfBindMoneyInput = gfBindMoneyInput;

  /* window.gfPayText(value) -- a raw pay figure as a human reads it.

     The three-state rule for the callers that format a bare number
     themselves instead of handing a row to `formatPaySummary`. There were a
     dozen, each written `'$' + (Number(x) || 0).toFixed(2)` or gated on
     `x > 0`, and both shapes printed the wrong thing for the two states
     that are not a positive number: `|| 0` says "free" where nothing was
     set, and `> 0` hides a charity night entirely.

     Takes DOLLARS. `gfPayTextCents` is the other one. Mirrors
     `gig_pay.pay_text` on the server, and should not drift from it.

     NOT for settled money: "charged $0.00" is a true receipt. */
  function gfPayText(v) {
    if (v === null || v === undefined || v === '') return GF_PAY_TBD;
    var n = Number(v);
    if (isNaN(n)) return GF_PAY_TBD;
    return '$' + n.toLocaleString('en-US',
      { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function gfPayTextCents(c) {
    if (c === null || c === undefined || c === '') return GF_PAY_TBD;
    var n = Number(c);
    if (isNaN(n)) return GF_PAY_TBD;
    return gfPayText(n / 100);
  }
  /* The first value that STATES a figure, or null when none does.
     Replaces the `a || b || 0` chain, which had two faults at once: the
     `|| 0` turned "nobody said" into "free", and an earlier ZERO fell
     through to a later figure -- so a charity slot on a $200 gig showed
     $200. */
  function gfFirstStated() {
    for (var i = 0; i < arguments.length; i++) {
      var v = arguments[i];
      if (v === null || v === undefined || v === '') continue;
      if (isNaN(Number(v))) continue;
      return v;
    }
    return null;
  }
  window.gfPayText = gfPayText;
  window.gfPayTextCents = gfPayTextCents;
  window.gfFirstStated = gfFirstStated;

  // ── window.formatPaySummary(slotOrGig) ────────────────────────────────
  // Single source of truth for rendering a slot/gig's pay amount with
  // door-split awareness. Mirrors backend/services/email_dispatch.py's
  // format_pay_summary_with_sign. Returns "$60.00" for flat pay or
  // "$50.00 guarantee + 20% of door" for door-split slots.
  //
  // Inputs handled (any of these may be present):
  //   - pay_summary    → backend pre-computed string (preferred — return as-is)
  //   - deal_type      → 'flat' | 'door'
  //   - guarantee_cents (int) / door_pct (int) → for door deals
  //   - pay (number, dollars) → flat amount or door floor
  //
  // Falls back gracefully: never throws, returns "$0.00" if nothing usable.
  function formatPaySummary(slot) {
    if (!slot || typeof slot !== 'object') return '$0.00';
    const dealType = String(slot.deal_type || 'flat').toLowerCase();
    if (dealType === 'door') {
      const gua = Math.max(0, Number(slot.guarantee_cents) || 0);
      const pct = Math.max(0, Math.min(100, parseInt(slot.door_pct, 10) || 0));
      if (gua > 0 || pct > 0) {
        const guaDollars = (gua / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
        // SETTLED door deal: show the actual dollar share that came
        // from the door, not the booking-time percentage. Once
        // settled_at is set + receipts are recorded, the artist
        // wants to see "$10.00 guarantee + $120.00 from door"
        // rather than the abstract "+50% of door" deal terms.
        // Falls back to the unsettled format if settle fields aren't
        // available (e.g. on an unsettled future gig). Note: this
        // takes precedence over backend-precomputed pay_summary
        // because that string was computed at booking time and
        // doesn't know about subsequent settlement.
        if (slot.settled_at && slot.door_receipts_cents != null) {
          const shareCents = Math.floor((Number(slot.door_receipts_cents) || 0) * pct / 100);
          const shareDollars = (shareCents / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
          return `$${guaDollars} guarantee + $${shareDollars} from door`;
        }
        // Honor backend pre-computed string only when unsettled —
        // it matches the deal-terms form.
        if (typeof slot.pay_summary === 'string' && slot.pay_summary) return slot.pay_summary;
        return `$${guaDollars} guarantee + ${pct}% of door`;
      }
    }
    if (typeof slot.pay_summary === 'string' && slot.pay_summary) return slot.pay_summary;
    // NO FIGURE is its own answer, and `Number(null) || 0` is the line that
    // made it "$0.00" (2026-11-20). The owner: "it should behave like any
    // other pay. pay everywhere just says tbd instead of dollar amt. this
    // is an understanding between venue and artists."
    //
    // Three states on this one value: null/undefined is TBD, 0 is a night
    // both sides agreed is free, anything else is a figure. Most rows
    // arrive with `pay_summary` already computed by the backend's
    // `format_pay_summary_with_sign`, which says TBD too -- this is the
    // fallback for rows that carry none, and the two have to agree.
    if (slot.pay === null || slot.pay === undefined || slot.pay === '') {
      return GF_PAY_TBD;
    }
    const pay = Number(slot.pay);
    if (isNaN(pay)) return GF_PAY_TBD;
    return '$' + pay.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  window.formatPaySummary = formatPaySummary;

  // ── window.hasDoorDeal(slotOrGig) ─────────────────────────────────────
  // True if the slot uses door split AND has at least one usable term set.
  // Use for showing a 🎯 badge or door-specific UI.
  window.hasDoorDeal = function (slot) {
    if (!slot || typeof slot !== 'object') return false;
    if (String(slot.deal_type || 'flat').toLowerCase() !== 'door') return false;
    const gua = Number(slot.guarantee_cents) || 0;
    const pct = parseInt(slot.door_pct, 10) || 0;
    return gua > 0 || pct > 0;
  };

  // ── window.buildPaySlotTooltip(slots, counterparty) ──────────────────
  // Shared hover-popover builder for the Payments tables (venue +
  // artist). Renders a styled tooltip listing one row per slot:
  //
  //   Slot N · Artist Name   $XX.XX    breakdown
  //
  // Where `breakdown` is "flat" (muted) for flat-pay slots, or
  // "$10.00 guarantee + 50% of door ($10.00)" for door deals (with
  // the door share computed from receipts × pct). Pre-settle door
  // slots show "not yet settled" in amber.
  //
  // Returns HTML that should be placed INSIDE a relatively-positioned
  // host span carrying class .gf-pay-hover-host. The :hover rule
  // injected below flips display:none → block.
  // Per-slot payment status pill renderer — shared between the
  // tooltip + future inline UI. Reads (payout_status,
  // bank_settlement_status, payout_expected_at) from a slot_details
  // entry. Returns null when no payout data available (slot booked
  // but not yet charged → pay isn't owed yet).
  //
  // States mirror what the artist's earnings UI shows so the venue
  // can speak the artist's language:
  //
  //   paid                             → "Paid ✓"             green
  //   transferred + bss='pending'      → "At Stripe (hold)"   amber
  //   transferred + bss='available'    → "Payout queued Jun 24" blue
  //   transferred + bss=null/unknown   → "Transferring"        amber
  //   pending_transfer / charged       → "Processing"          amber
  //   scheduled                        → "Awaiting payout"     purple
  //   transfer_failed / payment_failed → "✗ Failed"            red
  function _payoutStatusForSlot(sd) {
    const ps = sd && sd.payout_status;
    if (!ps) return null;
    const bss = sd.bank_settlement_status;
    if (ps === 'paid') {
      return { label: 'Paid ✓', color: '#10b981' };
    }
    if (ps === 'transferred') {
      if (bss === 'pending') {
        return { label: 'At Stripe (hold)', color: '#f59e0b' };
      }
      if (bss === 'available') {
        let dateStr = '';
        if (sd.payout_expected_at) {
          try {
            const d = new Date(sd.payout_expected_at + 'T00:00:00');
            dateStr = ' ' + d.toLocaleDateString(undefined, {month:'short', day:'numeric'});
          } catch (_) {}
        }
        return { label: 'Payout queued' + dateStr, color: '#3b82f6' };
      }
      return { label: 'Transferring', color: '#f59e0b' };
    }
    if (ps === 'pending_transfer' || ps === 'charged') {
      return { label: 'Processing', color: '#f59e0b' };
    }
    if (ps === 'scheduled' || ps === 'test') {
      return { label: 'Awaiting payout', color: '#8b5cf6' };
    }
    if (ps === 'transfer_failed' || ps === 'payment_failed') {
      return { label: '✗ Failed', color: '#ef4444' };
    }
    if (ps === 'charge_retry') {
      return { label: 'Retrying', color: '#f97316' };
    }
    return null;
  }
  window._payoutStatusForSlot = _payoutStatusForSlot;

  window.buildPaySlotTooltip = function (slots, counterparty) {
    if (!Array.isArray(slots) || !slots.length) return '';
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({
      '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
    }[c]));
    const money = (c) => '$' + ((Number(c) || 0) / 100).toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:2});
    const dollars = (d) => '$' + (Number(d) || 0).toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:2});
    // Only render the 4th "Status" column if at least one slot has
    // a payout_status (i.e. has been booked + had a transaction
    // created). For pre-booking gigs the column is dead weight.
    const showStatusCol = slots.some(sd => _payoutStatusForSlot(sd) !== null);
    const rows = slots.map((sd) => {
      const slotN = sd.slot_number != null ? `Slot ${parseInt(sd.slot_number, 10)}` : '';
      const who = sd.artist_name || counterparty || '';
      const label = slotN + (slotN && who ? ' · ' : '') + who;
      const isDoor = String(sd.deal_type || '').toLowerCase() === 'door';
      const payStr = sd.pay != null ? dollars(sd.pay)
                  : (sd.settled_pay_cents != null ? money(sd.settled_pay_cents) : '');
      let detail = '';
      if (isDoor) {
        const gua = money(sd.guarantee_cents || 0);
        const pct = parseInt(sd.door_pct, 10) || 0;
        if (sd.settled_at && sd.door_receipts_cents != null) {
          // Door share = receipts × pct / 100 (mirrors backend math).
          const shareCents = Math.floor((Number(sd.door_receipts_cents) || 0) * pct / 100);
          detail = `${gua} guarantee + ${pct}% of door (${money(shareCents)})`;
        } else {
          detail = `${gua} guarantee + ${pct}% of door · <span style="color:#fbbf24;">not yet settled</span>`;
        }
      } else {
        detail = '<span style="color:var(--text-muted, #94a3b8);">flat</span>';
      }
      // Public performance licensing (2026-12-23). Shown in BOTH Payments
      // tables because this one builder serves both: the act needs to know
      // why the payout is under the quoted fee, and the venue needs to see
      // what it recovered. `sd.pay` above is the GROSS the venue set, so
      // this line is the difference between that and what actually moves.
      const proC = parseInt(sd.pro_license_deduction_cents, 10) || 0;
      if (proC > 0) {
        detail += `<span style="color:#f59e0b;"> &middot; less ${money(proC)} licensing</span>`;
      }
      let statusCell = '';
      if (showStatusCol) {
        const st = _payoutStatusForSlot(sd);
        statusCell = st
          ? `<div style="color:${st.color};font-weight:600;padding:3px 0 3px 18px;text-align:right;white-space:nowrap;">${esc(st.label)}</div>`
          : `<div style="color:var(--text-muted, #94a3b8);padding:3px 0 3px 18px;text-align:right;">—</div>`;
      }
      return ''
        + '<div style="display:contents;">'
        +   `<div style="color:#a78bfa;font-weight:600;padding:3px 0;white-space:nowrap;">${esc(label)}</div>`
        +   `<div style="color:var(--text, #e4e7eb);font-weight:700;padding:3px 0 3px 18px;text-align:right;white-space:nowrap;">${payStr}</div>`
        +   `<div style="color:var(--text-muted, #94a3b8);padding:3px 0 3px 18px;white-space:nowrap;">${detail}</div>`
        +   statusCell
        + '</div>';
    }).join('');
    const gridTemplate = showStatusCol
      ? 'max-content max-content 1fr max-content'
      : 'max-content max-content 1fr';
    const headerRow = showStatusCol
      ? '<div style="display:contents;">'
      + '<div style="font-size:0.62rem;text-transform:uppercase;letter-spacing:0.06em;color:var(--text-muted, #94a3b8);padding:0 0 4px 0;">Slot</div>'
      + '<div style="font-size:0.62rem;text-transform:uppercase;letter-spacing:0.06em;color:var(--text-muted, #94a3b8);padding:0 0 4px 18px;text-align:right;">Pay</div>'
      + '<div style="font-size:0.62rem;text-transform:uppercase;letter-spacing:0.06em;color:var(--text-muted, #94a3b8);padding:0 0 4px 18px;">Deal</div>'
      + '<div style="font-size:0.62rem;text-transform:uppercase;letter-spacing:0.06em;color:var(--text-muted, #94a3b8);padding:0 0 4px 18px;text-align:right;">Payout</div>'
      + '</div>'
      : '';
    return ''
      + '<div class="gf-pay-hover-popover" style="'
      +   'position:absolute;bottom:100%;left:50%;transform:translateX(-50%);'
      +   'margin-bottom:8px;display:none;z-index:9000;pointer-events:none;'
      +   'background:#151b28;border:1px solid rgba(6,182,212,0.35);border-radius:8px;'
      +   'box-shadow:0 10px 24px rgba(0,0,0,0.45);padding:10px 14px;'
      +   'font-size:0.74rem;line-height:1.35;min-width:280px;max-width:640px;'
      +   '">'
      +   '<div style="font-size:0.66rem;text-transform:uppercase;letter-spacing:0.06em;color:var(--cyan, #06b6d4);font-weight:700;margin-bottom:6px;">Pay Breakdown</div>'
      +   `<div style="display:grid;grid-template-columns:${gridTemplate};column-gap:14px;row-gap:2px;align-items:baseline;">${headerRow}${rows}</div>`
      + '</div>';
  };

  // CSS that powers the hover trigger. Injected once on module load.
  (function _injectPayHoverCss() {
    if (document.getElementById('gfPayHoverCss')) return;
    const s = document.createElement('style');
    s.id = 'gfPayHoverCss';
    s.textContent =
      '.gf-pay-hover-host:hover .gf-pay-hover-popover { display: block !important; }';
    document.head.appendChild(s);
  })();
})();
