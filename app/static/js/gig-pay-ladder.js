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
 *   1. PREFILL. Pick an act type and the pay box fills from the venue's rate
 *      card; tick a lineup and that lineup's own fee box fills from it.
 *      Never overwrites a figure the venue typed — `_payTouched` for the pay
 *      box, and the "never overwrite a figure already there" guard in
 *      `syncLadder` for the rungs. A venue with no rate card is completely
 *      unaffected.
 *   2. THE LADDER. Every ticked lineup on a Live Band slot grows a fee box
 *      DIRECTLY UNDER its own pill -- the venue's words: "under the actual
 *      solo button, then under duo button etc, not an entire new section",
 *      and "if i click only one choice we should still show the price under
 *      the button same as when 2 are selected, consistent". Those are the
 *      rungs, and they go up as `pay_ladder` on the gig. The slot's own pay
 *      box then shows what they come to -- one figure or a range -- rather
 *      than a number nobody set.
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
    // A Live Band slot is priced under its lineup buttons -- every ticked
    // lineup, including a lone one -- and the pay box then shows what that
    // comes to. Writing a figure in here as well would give one price two
    // editable homes that could disagree.
    if (type === MULTI_TYPE) return;
    var cents = rateFor(type, null);
    if (cents === null || cents === undefined) return;
    amt.value = _money(cents);
  }

  /* ── 2. the fee under each lineup pill ───────────────────────────────── */

  /* The venue: "under the actual solo button, then under duo button etc,
     not an entire new section". So the fee for a lineup lives directly
     under that lineup's own pill, and there is no separate labelled strip
     to read against the pills by eye.

     Each lineup pill gets wrapped once in a two-row column: the pill, then
     its fee. Wrapping leaves the pill itself untouched -- same <label>,
     same hidden checkbox, same native label->input toggling -- so slot
     validation, the save path and the selected-state CSS
     (`.slot-pill:has(input:checked)`) all keep working on the same nodes. */
  function _lineupCols(row) {
    var out = [];
    var cbs = row.querySelectorAll(".slot-lineup-row .slot-lineup-cb");
    Array.prototype.forEach.call(cbs, function (cb) {
      var pill = cb.closest ? cb.closest(".slot-pill") : null;
      if (!pill) return;
      var col = pill.parentNode;
      if (!col || !col.classList || !col.classList.contains("slot-lineup-col")) {
        col = document.createElement("div");
        col.className = "slot-lineup-col";
        pill.parentNode.insertBefore(col, pill);
        col.appendChild(pill);
      }
      out.push({ cb: cb, col: col, lineup: cb.value });
    });
    return out;
  }

  function syncLadder(row) {
    var type = _typeOf(row);
    var lineups = _checkedLineups(row);
    var cols = _lineupCols(row);

    // ONE ticked lineup shows its price too. The venue: "if i click only one
    // choice we should still show the price under the button same as when 2
    // are selected, consistent." It also removes a duplicate the earlier
    // rule created: with one lineup the price sat in the pay box, with two
    // it moved under the buttons, so where to type depended on how many
    // pills were lit.
    //
    // Zero lineups is an unfinished slot the existing validation catches,
    // and Door Split drives what the artist gets, so the rungs are moot
    // there -- the same reason the read-only modal skips a door slot.
    var door = row.querySelector(".slot-door-checkbox");
    var show = (type === MULTI_TYPE && lineups.length >= 1 &&
                !(door && door.checked));

    var payPill = row.querySelector(".slot-pay-amount");
    var fallback = payPill ? payPill.value.replace(/,/g, "") : "";

    cols.forEach(function (c) {
      var box = c.col.querySelector(".slot-rung-pill");
      // Only a lineup the gig actually accepts gets a price. Pricing a
      // lineup the venue has not ticked is the confusion it objected to:
      // `band_formats` decides what is offered, the ladder only prices it.
      if (!show || !c.cb.checked) {
        if (box) box.parentNode.removeChild(box);
        return;
      }
      if (box) return;              // never overwrite a figure already there
      var cents = rateFor(MULTI_TYPE, c.lineup);
      var v = (cents === null || cents === undefined) ? fallback : _money(cents);
      // The same green box as the slot's own pay field, per the venue:
      // "wrap the prices the same as the default pay, green box etc". It
      // reuses `.slot-pay-pill` itself rather than copying its colours, so
      // the two cannot drift apart; `.slot-rung-pill` only narrows it.
      box = document.createElement("span");
      box.className = "slot-pay-pill slot-rung-pill";
      box.innerHTML =
        '<span class="slot-pay-symbol">$</span>' +
        '<input type="text" class="slot-pay-rung" data-rung="' + _esc(c.lineup) +
        '" inputmode="decimal" maxlength="12" placeholder="0"' +
        ' title="What this gig pays a ' + _esc(c.lineup) +
        '" value="' + _esc(v) + '">';
      c.col.appendChild(box);
    });
  }

  /* ── 3. the slot's own pay field shows the range ─────────────────────── */

  /* The venue: "the default pay should show range of gigs not just a random
     number, confusing". Right -- on a gig open to four lineups at four
     prices, one figure in the pay box is not the pay. Nobody knows what the
     gig pays until an artist picks a lineup, so the box shows the span the
     gig can settle in.

     The `.slot-pay-amount` input stays in the DOM, hidden, carrying the
     LOWEST rung. Four other places read it -- slot validation, the live
     formatter, the type-change prefill and the save itself -- and the
     lowest rung is also the honest value for it to hold: a lineup the venue
     leaves unpriced falls back to this figure, and falling back to the
     cheapest rung cannot over-promise. */
  function _rungAmounts(row) {
    var out = [];
    Array.prototype.forEach.call(
      row.querySelectorAll(".slot-pay-rung[data-rung]"), function (i) {
        var n = parseFloat(String(i.value || "").replace(/,/g, ""));
        if (!isNaN(n)) out.push(n);
      });
    return out;
  }

  function _dollars(n) {
    return "$" + n.toFixed(2).replace(/\.00$/, "");
  }

  function syncRangePill(row) {
    var pill = row.querySelector(".slot-pay-pill:not(.slot-rung-pill)");
    if (!pill) return;
    var amt = pill.querySelector(".slot-pay-amount");
    var sym = pill.querySelector(".slot-pay-symbol");
    var range = pill.querySelector(".slot-pay-range");
    var vals = _rungAmounts(row);

    if (!vals.length) {
      // No rungs: restore the editable field exactly as it was.
      if (range) range.parentNode.removeChild(range);
      if (amt) amt.style.display = "";
      if (sym) sym.style.display = "";
      if (pill.getAttribute("data-flat-title") !== null) {
        pill.title = pill.getAttribute("data-flat-title");
      }
      return;
    }

    var lo = Math.min.apply(null, vals);
    var hi = Math.max.apply(null, vals);
    var txt = (lo === hi) ? _dollars(lo) : _dollars(lo) + " – " + _dollars(hi);
    if (!range) {
      if (pill.getAttribute("data-flat-title") === null) {
        pill.setAttribute("data-flat-title", pill.title || "");
      }
      range = document.createElement("span");
      range.className = "slot-pay-range";
      pill.appendChild(range);
    }
    range.textContent = txt;
    if (sym) sym.style.display = "none";
    if (amt) {
      amt.style.display = "none";
      amt.value = lo.toFixed(2).replace(/\.00$/, "");
    }
    pill.title = "This gig pays by lineup (" + txt + "). Set each fee under " +
      "its lineup below; untick lineups to go back to one price.";
  }

  function syncRow(row) {
    if (!row) return;
    syncPayPill(row);
    syncLadder(row);
    syncRangePill(row);
  }

  function syncAll() {
    Array.prototype.forEach.call(
      document.querySelectorAll("#slotList .slot-row"), syncRow);
  }

  /* ── the payload ─────────────────────────────────────────────────────── */

  /* ONE row's rungs as {lineup: dollars}, or null when it shows none.
     `getSlotData` attaches this to each slot it collects, so a slot can
     carry its own prices.

     2026-11-16. Until now only the FIRST slot's rungs were read, on the
     reasoning that a trio costs what a trio costs. A two-band night is the
     ordinary multi-slot shape -- an opener at 7 and a headliner at 10 --
     and the headliner's boxes were editable, prefilled and then silently
     thrown away: the venue typed $400, the gig stored the opener's $150,
     and the headliner was published, quoted, booked and paid at $150. */
  function rowLadder(row) {
    if (!row) return null;
    var inputs = row.querySelectorAll(".slot-pay-rung[data-rung]");
    if (!inputs.length) return null;
    var ladder = {};
    Array.prototype.forEach.call(inputs, function (inp) {
      var v = (inp.value || "").replace(/,/g, "").trim();
      if (v !== "") ladder[inp.getAttribute("data-rung")] = v;
    });
    return Object.keys(ladder).length ? ladder : null;
  }

  /* { pay_ladder: {lineup: dollars} } or {} when no slot shows a ladder.
     {} matters: it means "say nothing", and the backend then leaves a flat
     gig flat rather than writing a ladder nobody asked for.

     Still read from the first slot showing rungs, because this is the GIG's
     ladder: the figure a slot falls back to, what a single-slot gig is
     priced by, and what the venue's rate card pushes onto its open gigs.
     A slot whose own rungs match it stores nothing (see
     gig_pay.save_slot_ladder), which is what keeps that push working. */
  function payload() {
    var rows = document.querySelectorAll("#slotList .slot-row");
    for (var i = 0; i < rows.length; i++) {
      var ladder = rowLadder(rows[i]);
      if (ladder) return { pay_ladder: ladder };
    }
    return {};
  }

  /* Fill the rungs from a gig being edited, so opening an existing tiered
     gig shows what it actually pays rather than the rate card's current
     idea of it — the gig carries its own snapshot for exactly that reason. */
  /* A slot's rungs as {lineup: dollars-string}, from either shape:
     `pay_solo...pay_full_band` in CENTS (a gig or slot row from the API) or
     `pay_ladder` in DOLLARS (what the form posts, and what a saved template
     stores verbatim in slots_json). Returns null when it carries neither. */
  function _rungsOf(src) {
    if (!src) return null;
    var cols = {"Solo": "pay_solo", "Duo": "pay_duo",
                "Trio": "pay_trio", "Full Band": "pay_full_band"};
    var out = null;
    Object.keys(cols).forEach(function (lineup) {
      var c = src[cols[lineup]];
      if (c !== null && c !== undefined && c !== "") {
        out = out || {};
        out[lineup] = _money(c);
      }
    });
    if (out) return out;
    if (src.pay_ladder && typeof src.pay_ladder === "object") {
      Object.keys(src.pay_ladder).forEach(function (lineup) {
        var v = src.pay_ladder[lineup];
        if (v !== null && v !== undefined && String(v).trim() !== "") {
          out = out || {};
          out[lineup] = String(v).replace(/[$,]/g, "").trim();
        }
      });
    }
    return out;
  }

  /* Write each slot's own rungs into its row, falling back to `fallback`
     (the gig's) for a slot that prices nothing itself. Deferred by a tick
     because the rung inputs are built by syncLadder, which the
     MutationObserver below schedules the same way. */
  function _fillRows(slots, fallback) {
    slots = Array.isArray(slots) ? slots : [];
    setTimeout(function () {
      syncAll();
      Array.prototype.forEach.call(
        document.querySelectorAll("#slotList .slot-row"), function (row, i) {
          var map = _rungsOf(slots[i]) || fallback;
          if (!map) return;
          Array.prototype.forEach.call(
            row.querySelectorAll("[data-rung]"), function (inp) {
              var v = map[inp.getAttribute("data-rung")];
              if (v !== null && v !== undefined) inp.value = v;
            });
          syncRangePill(row);
        });
    }, 0);
  }

  /* A saved template's slots, applied to the rows just built from it. The
     template stores what the form posted, so its figures are already
     dollars; no gig fallback, because applying a template to a blank
     create form has no gig to fall back to and the rate card has already
     prefilled every rung. */
  function fillRows(slots) {
    _fillRows(slots, null);
  }

  function load(gig, slots) {
    if (!gig) return;
    var mapOf = function (src) {
      return {
        "Solo": src.pay_solo, "Duo": src.pay_duo,
        "Trio": src.pay_trio, "Full Band": src.pay_full_band
      };
    };
    var gigMap = mapOf(gig);
    // Per-slot rungs (2026-11-16). A slot that prices itself must reopen
    // showing ITS figures; one that does not shows the gig's. Filling every
    // row from the gig is what used to make the headliner's $400 vanish on
    // the next edit -- it was never stored, so reopening quietly agreed
    // with the gig and the venue had no way to see what had happened.
    var fallback = {};
    Object.keys(gigMap).forEach(function (l) {
      if (gigMap[l] !== null && gigMap[l] !== undefined) {
        fallback[l] = _money(gigMap[l]);
      }
    });
    _fillRows(slots, Object.keys(fallback).length ? fallback : null);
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
      if (!e.target.classList) return;
      if (e.target.classList.contains("slot-pay-amount")) {
        e.target.dataset._payTouched = "1";
      } else if (e.target.classList.contains("slot-pay-rung")) {
        // Retype a rung and the range follows it immediately, or the box
        // above would sit there contradicting the figures below it.
        syncRangePill(e.target.closest(".slot-row"));
      }
    });
    list.addEventListener("change", function (e) {
      if (e.target.classList &&
          e.target.classList.contains("slot-door-checkbox")) {
        syncRow(e.target.closest(".slot-row"));
      }
    });

    // Slot rows arrive after this runs -- when the editor opens an existing
    // gig, when the venue adds a slot, when a recurring series or a saved
    // template populates the list. `childList` on #slotList ITSELF (no
    // subtree) sees a row appear without seeing the pill columns this
    // module then builds inside it, so it cannot observe its own writes.
    if (typeof MutationObserver === "function") {
      var pending = null;
      new MutationObserver(function () {
        clearTimeout(pending);
        pending = setTimeout(syncAll, 0);
      }).observe(list, { childList: true });
    }
    syncAll();
  }

  window.gfGigPay = {
    mount: mount,
    load: load,
    payload: payload,
    rowLadder: rowLadder,
    fillRows: fillRows,
    sync: syncAll,
    rateFor: rateFor,
    _state: function () { return { card: _card, defaultCents: _defaultCents }; }
  };
})();
