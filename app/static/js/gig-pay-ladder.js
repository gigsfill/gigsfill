/* Per-lineup pay in the venue's gig editor (2026-11-15).
 *
 * The problem the venue hit: picking "DJ" on a slot left the pay pill showing
 * the same number as before, because `getDefaultSlotPay()` read one figure off
 * the venue — `default_pay_dollars` — whatever the act type was. And a Live
 * Band slot with all four lineups ticked still had a single pay input, so
 * "7-10pm, $200, any lineup" was still the only thing a venue could express.
 * That is the whole bug this feature exists to fix, still present on the
 * screen where the gig is actually created.
 *
 * Two jobs, deliberately kept separate:
 *
 *   1. PREFILL. Pick an act type, or narrow a Live Band slot to one lineup,
 *      and the pay pill fills from the venue's rate card. Never overwrites a
 *      figure the venue typed — see `_payTouched`. A venue with no rate card
 *      is completely unaffected.
 *   2. THE LADDER. A Live Band slot with two or more lineups ticked grows one
 *      small input per lineup. Those are the rungs, and they go up as
 *      `pay_ladder` on the gig.
 *
 * Why the ladder is gig-level while the inputs live in a slot row: a trio
 * costs what a trio costs on that night. `gigs.pay_solo/duo/trio/full_band`
 * is one ladder per gig, shared by its slots, and each slot still decides
 * which lineups IT accepts via its own `band_formats`. So the inputs are
 * collected from the first slot that shows them.
 *
 * Mirrors `gig-spec-overrides.js`: a global with mount/payload, so the save
 * path spreads `...window.gfGigPay.payload()` next to the spec's.
 */
(function () {
  "use strict";

  var LINEUPS = ["Solo", "Duo", "Trio", "Full Band"];
  var MULTI_TYPE = "Live Band";

  var _card = null;        // { live_band: {lineup: cents}, single: {type: cents} }
  var _defaultCents = null;
  var _venueId = null;

  function _money(cents) {
    if (cents === null || cents === undefined || cents === "") return "";
    return (Number(cents) / 100).toFixed(2).replace(/\.00$/, "");
  }

  function _esc(v) {
    return String(v === null || v === undefined ? "" : v)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;")
      .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  /* The rate-card figure for one act type (and lineup, for Live Band), in
     cents, or null when the venue has not set one. Null means "leave the pay
     pill alone" — a venue with no rate card must behave exactly as before. */
  function rateFor(artistType, lineup) {
    if (!_card) return null;
    var at = String(artistType || "").trim();
    if (!at) return null;
    if (at === MULTI_TYPE) {
      if (!lineup) return null;
      var v = (_card.live_band || {})[lineup];
      return (v === null || v === undefined) ? _defaultCents : v;
    }
    var s = (_card.single || {})[at];
    return (s === null || s === undefined) ? null : s;
  }

  function _checkedLineups(row) {
    return Array.prototype.slice
      .call(row.querySelectorAll(".slot-lineup-cb:checked"))
      .map(function (cb) { return cb.value; })
      .filter(function (v) { return LINEUPS.indexOf(v) !== -1; });
  }

  function _typeOf(row) {
    var sel = row.querySelector(".slot-artist-type");
    return sel ? sel.value : "";
  }

  /* ── 1. prefill the single pay pill ──────────────────────────────────── */

  function syncPayPill(row) {
    var amt = row.querySelector(".slot-pay-amount");
    if (!amt) return;
    // A figure the venue typed is theirs. Silently replacing it because they
    // then adjusted a lineup checkbox would be the worst kind of helpful.
    if (amt.dataset._payTouched === "1") return;

    var type = _typeOf(row);
    var lineups = _checkedLineups(row);
    var cents = null;
    if (type === MULTI_TYPE) {
      // Only when the slot is down to ONE lineup is there a single right
      // answer for a single input. Two or more and the ladder below owns it.
      if (lineups.length === 1) cents = rateFor(type, lineups[0]);
    } else {
      cents = rateFor(type, null);
    }
    if (cents === null || cents === undefined) return;
    amt.value = _money(cents);
  }

  /* ── 2. the ladder inputs ────────────────────────────────────────────── */

  function _ladderHost(row) {
    var host = row.querySelector(".slot-pay-ladder-row");
    if (host) return host;
    host = document.createElement("div");
    host.className = "slot-pay-ladder-row";
    host.style.cssText =
      "display:none;flex-wrap:wrap;align-items:center;gap:6px 10px;" +
      "margin-top:6px;padding-top:6px;";
    var anchor = row.querySelector(".slot-lineup-row");
    if (anchor && anchor.parentNode) {
      anchor.parentNode.insertBefore(host, anchor.nextSibling);
    } else {
      row.appendChild(host);
    }
    return host;
  }

  function syncLadder(row) {
    var host = _ladderHost(row);
    var type = _typeOf(row);
    var lineups = _checkedLineups(row);

    // One lineup needs no ladder — the pay pill says it. Zero is an
    // unfinished slot the existing validation already complains about.
    if (type !== MULTI_TYPE || lineups.length < 2) {
      host.style.display = "none";
      host.innerHTML = "";
      return;
    }

    var existing = {};
    Array.prototype.forEach.call(host.querySelectorAll("[data-rung]"), function (i) {
      existing[i.getAttribute("data-rung")] = i.value;
    });

    var payPill = row.querySelector(".slot-pay-amount");
    var fallback = payPill ? payPill.value.replace(/,/g, "") : "";

    host.innerHTML =
      '<span style="font-size:0.68rem;color:var(--text-muted);letter-spacing:0.06em;' +
      'text-transform:uppercase;white-space:nowrap;">Pay per lineup</span>' +
      lineups.map(function (l) {
        var v = existing[l];
        if (v === undefined || v === "") {
          var c = rateFor(MULTI_TYPE, l);
          v = (c === null || c === undefined) ? fallback : _money(c);
        }
        return '<span style="display:inline-flex;align-items:center;gap:3px;">' +
          '<span style="font-size:0.7rem;color:var(--text-muted);white-space:nowrap;">' +
          _esc(l) + '</span>' +
          '<span class="slot-pay-pill" style="min-width:0;">' +
            '<span class="slot-pay-symbol">$</span>' +
            '<input type="text" class="slot-pay-rung" data-rung="' + _esc(l) + '"' +
            ' inputmode="decimal" maxlength="12" placeholder="0.00"' +
            ' style="width:62px;" value="' + _esc(v) + '">' +
          '</span></span>';
      }).join("");
    host.style.display = "flex";
  }

  function syncRow(row) {
    if (!row) return;
    syncPayPill(row);
    syncLadder(row);
  }

  function syncAll() {
    Array.prototype.forEach.call(
      document.querySelectorAll("#slotList .slot-row"), syncRow);
  }

  /* ── the payload ─────────────────────────────────────────────────────── */

  /* { pay_ladder: {lineup: dollars} } or {} when no slot shows a ladder.
     {} matters: it means "say nothing", and the backend then leaves a flat
     gig flat rather than writing a ladder nobody asked for.

     Read from the FIRST slot showing rungs. A multi-slot night shares one
     ladder because a trio costs what a trio costs; which lineups each slot
     accepts is still that slot's own band_formats. */
  function payload() {
    var host = document.querySelector("#slotList .slot-pay-ladder-row");
    if (!host || host.style.display === "none") return {};
    var inputs = host.querySelectorAll("[data-rung]");
    if (!inputs.length) return {};
    var ladder = {};
    Array.prototype.forEach.call(inputs, function (i) {
      var v = (i.value || "").replace(/,/g, "").trim();
      if (v !== "") ladder[i.getAttribute("data-rung")] = v;
    });
    return Object.keys(ladder).length ? { pay_ladder: ladder } : {};
  }

  /* Fill the rungs from a gig being edited, so opening an existing tiered
     gig shows what it actually pays rather than the rate card's current
     idea of it — the gig carries its own snapshot for exactly that reason. */
  function load(gig) {
    if (!gig) return;
    var map = {
      "Solo": gig.pay_solo, "Duo": gig.pay_duo,
      "Trio": gig.pay_trio, "Full Band": gig.pay_full_band
    };
    setTimeout(function () {
      syncAll();
      Array.prototype.forEach.call(
        document.querySelectorAll("#slotList [data-rung]"), function (inp) {
          var c = map[inp.getAttribute("data-rung")];
          if (c !== null && c !== undefined) inp.value = _money(c);
        });
    }, 0);
  }

  async function mount(opts) {
    opts = opts || {};
    _venueId = opts.venueId || window.venueId ||
      new URLSearchParams(location.search).get("venue_id");
    if (!_venueId) return;
    try {
      var card = await window.apiGetSafe(
        "/api/venues/" + _venueId + "/rate-card");
      _card = card || null;
      _defaultCents = card ? card.default_pay_cents : null;
    } catch (err) {
      // No rate card, no prefill, no ladder. The editor keeps working
      // exactly as it did — this feature is additive or it is nothing.
      _card = null;
      return;
    }
    if (!_card || !_card.configured) return;

    var list = document.getElementById("slotList");
    if (!list) return;

    // Delegated, so slot rows added later are covered without touching
    // addSlotRow in a 250KB file.
    list.addEventListener("change", function (e) {
      if (!e.target.closest) return;
      if (e.target.classList.contains("slot-artist-type") ||
          e.target.classList.contains("slot-lineup-cb")) {
        syncRow(e.target.closest(".slot-row"));
      }
    });
    list.addEventListener("input", function (e) {
      if (e.target.classList && e.target.classList.contains("slot-pay-amount")) {
        e.target.dataset._payTouched = "1";
      }
    });
    syncAll();
  }

  window.gfGigPay = {
    mount: mount,
    load: load,
    payload: payload,
    sync: syncAll,
    rateFor: rateFor,
    _state: function () { return { card: _card, defaultCents: _defaultCents }; }
  };
})();
