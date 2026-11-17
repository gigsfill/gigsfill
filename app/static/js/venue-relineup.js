/* Correcting the lineup after the show (2026-11-17).
 *
 * `POST /api/gigs/{id}/slots/{slot_id}/relineup` has existed since
 * 2026-11-15 with no way to reach it. A venue books a full band at $400,
 * a duo turns up, and the only control that re-prices the night had zero
 * callers -- so the gig paid $400 for a duo and the venue's own log line
 * in gigs.py pointed at "/relineup", a thing nobody could click.
 *
 * The window is money-state, not time-state: the parent venue_charge must
 * still be 'scheduled'. In practice that reads as the venue described it --
 * "before 5pm the next day" -- because the sweep charges the card at
 * `payment_processing_hour` venue-local the day after the gig. So the
 * backend gates on the charge and this dialog NAMES the deadline, from the
 * charge row's own `scheduled_process_at` rather than a hardcoded 5 PM
 * (see lineup_fees._window_text). Both halves matter: without the gate a
 * clock skew corrupts the books, and without the deadline the manager
 * counting the till has no idea the window exists at all.
 *
 * Why its own file and its own modal DOM: the door-settle dialog it sits
 * beside is 70 lines of markup in venue-create-gigs.html plus handlers in
 * a 252KB venue.create-gigs.js. This one builds its overlay on first open
 * using the same `.modal-overlay` / `.modal` / `.btn` classes, so it
 * inherits the page's styling without either file growing.
 */
(function () {
  "use strict";

  var _modal = null;
  var _state = null;   // { gigId, slotId, opts, picked }

  function _esc(v) {
    return String(v === null || v === undefined ? "" : v)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;")
      .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function _money(cents) {
    return "$" + (Number(cents || 0) / 100).toFixed(2);
  }

  function _say(msg, title) {
    (typeof window.showAlert === "function" ? window.showAlert : window.alert)(
      msg, title);
  }

  /* ── the overlay, built once ─────────────────────────────────────────── */

  function _build() {
    if (_modal) return _modal;
    var el = document.createElement("div");
    el.className = "modal-overlay hidden";
    el.id = "relineupModal";
    // Above the gig modal, matching doorSettleModal's 10002 — this opens
    // from a button inside that modal and has to sit on top of it.
    el.style.zIndex = "10002";
    el.innerHTML =
      '<div class="modal" style="max-width:520px;">' +
        '<h2 style="font-size:1.1rem;margin-bottom:6px;color:var(--text);">' +
          'Correct the Lineup</h2>' +
        '<div id="relineupSubtitle" style="font-size:0.78rem;color:var(--text-gray);margin-bottom:10px;"></div>' +
        '<div id="relineupDeadline" style="display:none;font-size:0.74rem;color:#fbbf24;background:rgba(245,158,11,0.08);border:1px solid rgba(245,158,11,0.3);border-radius:6px;padding:6px 10px;margin-bottom:14px;line-height:1.4;"></div>' +
        '<div id="relineupChoices" style="display:flex;flex-direction:column;gap:8px;margin-bottom:16px;"></div>' +
        '<div id="relineupDelta" style="font-size:0.8rem;color:var(--text-gray);margin-bottom:16px;line-height:1.5;"></div>' +
        '<div style="background:rgba(245,158,11,0.06);border:1px solid rgba(245,158,11,0.25);border-radius:6px;padding:8px 12px;margin-bottom:18px;font-size:0.72rem;color:#fbbf24;line-height:1.5;">' +
          '<strong>Heads up:</strong> this changes what the artist is paid for ' +
          'a gig they have already played, so they are emailed the corrected ' +
          'lineup and figure.' +
        '</div>' +
        '<div class="modal-actions" style="display:flex;gap:10px;justify-content:flex-end;">' +
          '<button class="btn ghost" id="relineupCancelBtn" ' +
            'title="Close without changing anything. The booking stays exactly as it is.">Cancel</button>' +
          '<button class="btn primary" id="relineupSaveBtn" ' +
            'title="Re-price this slot for the lineup that actually turned up. Updates the scheduled payout before it fires.">Save Correction</button>' +
        '</div>' +
        '<div id="relineupErrorMsg" style="display:none;margin-top:10px;color:#ef4444;font-size:0.78rem;text-align:right;"></div>' +
      '</div>';
    document.body.appendChild(el);
    _modal = el;

    el.querySelector("#relineupCancelBtn").addEventListener("click", _close);
    el.querySelector("#relineupSaveBtn").addEventListener("click", _save);
    // Delegated: the rows are rebuilt on every open.
    el.querySelector("#relineupChoices").addEventListener("change", function (e) {
      if (e.target && e.target.name === "relineupPick") {
        _state.picked = e.target.value;
        _renderDelta();
      }
    });
    return el;
  }

  function _close() {
    if (_modal) _modal.classList.add("hidden");
    _state = null;
  }

  /* ── rendering ───────────────────────────────────────────────────────── */

  function _renderChoices() {
    var opts = _state.opts;
    var host = _modal.querySelector("#relineupChoices");
    var booked = String(opts.booked_lineup || "").trim().toLowerCase();
    host.innerHTML = (opts.choices || []).map(function (c) {
      var isBooked = String(c.lineup).trim().toLowerCase() === booked;
      var checked = String(c.lineup) === _state.picked ? " checked" : "";
      // An unpriced rung is still a real figure -- the gig's base pay --
      // but it is not a fee the venue typed against this lineup, and the
      // difference matters when the number beside it is lower than the one
      // on the row above. Said plainly rather than left to be inferred
      // from two figures that happen to match. (Before 2026-11-17 picking
      // one did not move the money at all; see gig_pay.complete_ladder.)
      var note = c.priced
        ? ""
        : ' <span style="color:var(--text-muted);font-style:italic;font-size:0.72rem;">' +
          '(no per-lineup fee set for this on this gig — it pays the gig\'s ' +
          'base figure)</span>';
      var tag = isBooked
        ? ' <span style="color:#22c55e;font-size:0.7rem;font-weight:700;' +
          'background:rgba(34,197,94,0.12);border:1px solid rgba(34,197,94,0.3);' +
          'border-radius:4px;padding:1px 6px;">booked</span>'
        : "";
      return '' +
        '<label style="display:flex;align-items:center;gap:10px;cursor:pointer;' +
          'padding:8px 12px;border-radius:6px;border:1px solid rgba(255,255,255,0.10);' +
          'background:rgba(255,255,255,0.02);">' +
          '<input type="radio" name="relineupPick" value="' + _esc(c.lineup) + '"' +
            checked + ' style="cursor:pointer;">' +
          '<span style="flex:1;font-size:0.85rem;color:var(--text);font-weight:600;">' +
            _esc(c.lineup) + tag + '</span>' +
          '<span style="color:#22c55e;font-weight:700;font-size:0.82rem;">' +
            _money(c.pay_cents) + '</span>' +
        '</label>' +
        (note ? '<div style="margin:-4px 0 2px 34px;">' + note + '</div>' : '');
    }).join("");
  }

  function _payFor(lineup) {
    var hit = (_state.opts.choices || []).filter(function (c) {
      return String(c.lineup) === String(lineup);
    })[0];
    return hit ? Number(hit.pay_cents || 0) : null;
  }

  function _renderDelta() {
    var opts = _state.opts;
    var el = _modal.querySelector("#relineupDelta");
    var now = Number(opts.current_pay_cents || 0);
    var next = _payFor(_state.picked);
    if (next === null) { el.textContent = ""; return; }
    if (next === now) {
      el.innerHTML = 'Pay stays at <strong style="color:#22c55e;">' +
        _money(now) + '</strong>.';
      return;
    }
    var dir = next < now ? "down" : "up";
    var color = next < now ? "#fbbf24" : "#22c55e";
    el.innerHTML =
      'Artist pay goes <strong style="color:' + color + ';">' + dir + '</strong> from ' +
      '<strong>' + _money(now) + '</strong> to ' +
      '<strong style="color:' + color + ';">' + _money(next) + '</strong>' +
      ' — a difference of <strong>' + _money(Math.abs(next - now)) + '</strong>.';
  }

  /* ── open ────────────────────────────────────────────────────────────── */

  async function open(gigId, slotId) {
    if (!gigId || !slotId) return;
    var opts;
    try {
      var url = "/api/gigs/" + gigId + "/slots/" + slotId + "/relineup-options";
      opts = window.apiGetSafe
        ? await window.apiGetSafe(url)
        : await (await fetch(url, { credentials: "include" })).json();
    } catch (err) {
      _say("Couldn't load the lineup options: " +
           ((err && err.message) || "unknown error"));
      return;
    }
    if (!opts) return;

    if (!opts.has_ladder) {
      _say("This gig pays the same figure whatever the lineup, so there is " +
           "nothing to re-price. Set a fee per lineup on the gig to use this.",
           "No per-lineup pay");
      return;
    }
    if (!opts.editable) {
      _say(opts.blocked_reason || "This booking can no longer be corrected.",
           "Too late to correct");
      return;
    }

    _build();
    _state = {
      gigId: gigId, slotId: slotId, opts: opts,
      picked: opts.booked_lineup || null
    };

    var who = opts.artist_name ? _esc(opts.artist_name) : "this artist";
    _modal.querySelector("#relineupSubtitle").innerHTML =
      "Slot " + _esc(opts.slot_number) + " — booked " + who +
      (opts.booked_lineup
        ? " as <strong>" + _esc(opts.booked_lineup) + "</strong>"
        : "") +
      ". Pick what actually turned up.";

    var dl = _modal.querySelector("#relineupDeadline");
    if (opts.closes_at_text) {
      dl.innerHTML = "You can correct this until <strong>" +
        _esc(opts.closes_at_text) + "</strong>, when the payout sweep " +
        "charges your card. After that the amount is locked.";
      dl.style.display = "";
    } else {
      dl.style.display = "none";
    }

    var err = _modal.querySelector("#relineupErrorMsg");
    err.style.display = "none";
    err.textContent = "";
    _renderChoices();
    _renderDelta();
    _modal.classList.remove("hidden");
  }

  /* ── save ────────────────────────────────────────────────────────────── */

  async function _save() {
    if (!_state || !_state.picked) return;
    var btn = _modal.querySelector("#relineupSaveBtn");
    var err = _modal.querySelector("#relineupErrorMsg");
    err.style.display = "none";
    err.textContent = "";
    btn.disabled = true;
    btn.textContent = "Saving…";
    try {
      var url = "/api/gigs/" + _state.gigId + "/slots/" + _state.slotId +
                "/relineup";
      var body = { lineup: _state.picked };
      var res = window.apiPostSafe
        ? await window.apiPostSafe(url, body)
        : await (await fetch(url, {
            method: "POST", credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body)
          })).json();

      var gigId = _state.gigId;
      _close();

      // Same stale-data broadcast door settle fires: this moves the
      // artist_payout amount AND, through _recompute_gig_fees, the parent
      // venue_charge, so an open Payments tab is showing last load's
      // numbers until it reloads.
      try {
        window.dispatchEvent(new CustomEvent("gigsfill:payments-stale", {
          detail: { reason: "relineup", gig_id: gigId }
        }));
      } catch (_) {}

      // The gig cache holds the old slot pay, so the calendar and the gig
      // modal would both keep showing it until a manual refresh.
      try {
        if (typeof window.invalidateGigs === "function") window.invalidateGigs();
        if (typeof window.refreshGigs === "function") await window.refreshGigs();
      } catch (_) {}

      if (res && res.lineup) {
        _say("Corrected to " + res.lineup + " — the artist will be paid $" +
             (Number(res.pay_cents || 0) / 100).toFixed(2) +
             ". They've been emailed the change.", "Lineup Corrected");
      }
    } catch (e) {
      err.textContent = "Couldn't save: " + ((e && e.message) || "unknown error");
      err.style.display = "block";
    } finally {
      btn.disabled = false;
      btn.textContent = "Save Correction";
    }
  }

  window.gfOpenRelineup = open;
})();
