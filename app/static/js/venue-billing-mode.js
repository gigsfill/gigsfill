/* Who pays the artist — the venue's own billing preference.
 *
 * 2026-11-12. `venue_payment_overrides.billing_mode` has existed since
 * 2026-11-09 but only an admin could set it. The feature video says the
 * venue chooses, so here it does. The admin control stays: both write the
 * same column, and support still needs to set it for a venue on the phone.
 *
 * Every number on this panel comes from /api/venues/{id}/billing-mode,
 * which reads platform_settings through backend/services/platform_fees.
 * Nothing here is hard-coded — change the fee in Admin and this changes.
 *
 * The confirmation is the point of the design, not decoration. Switching
 * does NOT change the gigs already booked: an artist accepted those on the
 * understanding that GigsFill pays, and the payout scheduler honours them
 * (see `suspends_charge` there). A venue that is not told that will assume
 * the opposite, and either double-pay an artist or leave one unpaid.
 */
(function () {
  "use strict";

  var state = null;

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;",
               '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function money(dollars) {
    var n = Number(dollars || 0);
    return "$" + n.toLocaleString("en-US", {
      minimumFractionDigits: n % 1 ? 2 : 0, maximumFractionDigits: 2 });
  }

  function plural(n, one, many) { return n === 1 ? one : (many || one + "s"); }

  /* A tooltip that works on a phone too: hover on a pointer device, tap
     to toggle elsewhere. `title=` would have been one attribute, but it
     cannot hold the fee breakdown and never appears on touch. */
  function tip(text) {
    return '<span class="gf-tip" tabindex="0" role="note" aria-label="' +
           esc(text) + '">&#9432;<span class="gf-tip-body">' +
           esc(text) + "</span></span>";
  }

  function optionHtml(o) {
    return '' +
      '<label class="gf-bill-opt' + (o.checked ? " is-on" : "") +
             (o.disabled ? " is-off" : "") + '" for="' + o.id + '">' +
        '<input type="radio" name="venueBillingMode" id="' + o.id +
               '" value="' + o.value + '"' + (o.checked ? " checked" : "") +
               (o.disabled ? " disabled" : "") + '>' +
        '<span class="gf-bill-main">' +
          '<span class="gf-bill-title">' + esc(o.title) + tip(o.tip) + '</span>' +
          '<span class="gf-bill-sub">' + esc(o.sub) + '</span>' +
          '<span class="gf-bill-price">' + o.price + '</span>' +
          (o.note ? '<span class="gf-bill-note">' + esc(o.note) + "</span>" : "") +
        "</span>" +
      "</label>";
  }

  function render() {
    var box = document.getElementById("venueBillingModeBody");
    if (!box || !state) return;

    if (!state.changeable) {
      box.innerHTML = '<div class="gf-bill-locked">' +
        esc(state.locked_reason || "This is set by GigsFill for your venue.") +
        "</div>";
      return;
    }

    var fs = state.full_service, sp = state.self_pay;
    var rate = fs.rate_percent;
    var fsPrice = rate + "% of the gig fee" +
      (fs.min_fee_dollars ? " (" + money(fs.min_fee_dollars) + " minimum)" : "") +
      (fs.max_fee_dollars ? ", capped at " + money(fs.max_fee_dollars) : "");

    var needCard = !state.has_card;
    var html =
      optionHtml({
        id: "billModeFull", value: "full_service",
        checked: state.mode === "full_service",
        title: "GigsFill pays the artist",
        sub: "We charge your card after the gig and pay the artist the next day.",
        price: esc(fsPrice),
        tip: "We charge your saved payment method for the artist's pay plus our " +
             "fee once the gig has been played, then transfer the artist their " +
             "money the following day. On a " + money(fs.example_gig_dollars) +
             " gig our fee is " + money(fs.example_fee_dollars) + ". Artists are " +
             "never charged. Contracts, receipts and 1099-K reporting are handled " +
             "for you.",
      }) +
      optionHtml({
        id: "billModeSelf", value: "self_pay",
        checked: state.mode === "self_pay",
        disabled: needCard,
        title: "I pay my artists directly",
        sub: "You settle with the artist yourself. We bill a booking fee monthly.",
        price: esc(sp.summary),
        note: needCard
          ? "Add a payment method above first — the monthly booking fee is billed to it."
          : "",
        tip: "You pay the artist however you like — cash, cheque, your own " +
             "transfer — and GigsFill never touches that money. We charge only " +
             "for the booking tools: " + sp.summary + ", billed once a month on " +
             "the " + ordinal(sp.billing_day) + " rather than per gig" +
             (sp.min_invoice_dollars
               ? " (nothing is billed below " + money(sp.min_invoice_dollars) +
                 "; it rolls into the next month)" : "") +
             ". On a " + money(sp.example_gig_dollars) + " gig that is " +
             money(sp.example_fee_dollars) + ". Artists see on the listing that " +
             "you pay directly, before they book.",
      });

    html += '<div class="gf-bill-foot">' +
      "Changing this affects gigs you book from now on. " +
      "Gigs already booked keep the arrangement they were booked under." +
      "</div>";
    box.innerHTML = html;

    Array.prototype.forEach.call(
      box.querySelectorAll('input[name="venueBillingMode"]'),
      function (el) { el.addEventListener("change", onPick); });
  }

  function ordinal(n) {
    n = parseInt(n, 10) || 1;
    var s = ["th", "st", "nd", "rd"], v = n % 100;
    return n + (s[(v - 20) % 10] || s[v] || s[0]);
  }

  /* What actually happens to work already in flight. Returns a list of
     plain sentences; an empty list means nothing is affected and the
     confirmation can be a short one. */
  function consequences(want) {
    var m = state.mid_flight || {}, out = [];
    if (want === "self_pay") {
      if (m.gigsfill_pays_gigs) {
        out.push("<b>GigsFill will still pay the " + m.gigsfill_pays_gigs + " " +
          plural(m.gigsfill_pays_gigs, "gig") + " you have already booked</b> — " +
          money(m.gigsfill_pays_cents / 100) + " in artist pay. Those artists " +
          "accepted on that basis, so your card will still be charged for them " +
          "after each gig. <b>Do not pay those artists yourself.</b>");
      }
      out.push("From your next booking on, you pay the artist directly and " +
        "GigsFill bills only the booking fee.");
      // Not just new ones: /api/gigs/public computes venue_pays_direct
      // live from billing_mode, so every gig of yours still open to be
      // booked starts carrying the label the moment this is saved.
      out.push("Every listing of yours still open for booking will show " +
        "artists that you pay directly, before they book.");
    } else {
      if (m.you_pay_gigs) {
        out.push("<b>You still pay the " + m.you_pay_gigs + " " +
          plural(m.you_pay_gigs, "gig") + " you booked while on direct pay.</b> " +
          "GigsFill never collected that money and will not pay those artists.");
      }
      if (m.accrued_fee_count) {
        out.push("Your " + m.accrued_fee_count + " unbilled booking " +
          plural(m.accrued_fee_count, "fee") + " (" +
          money(m.accrued_fee_cents / 100) + ") will still appear on your next " +
          "monthly invoice.");
      }
      out.push("From your next booking on, we charge your card after the gig " +
        "and pay the artist for you.");
      out.push("Your open listings will stop telling artists that you pay " +
        "directly.");
    }
    return out;
  }

  function affectsExistingWork(want) {
    var m = state.mid_flight || {};
    return want === "self_pay"
      ? !!m.gigsfill_pays_gigs
      : !!(m.you_pay_gigs || m.accrued_fee_count);
  }

  function onPick(e) {
    var want = e.target.value;
    if (want === state.mode) return;
    confirmSwitch(want, function (ok) {
      if (!ok) { render(); return; }      // put the radio back
      save(want);
    });
  }

  function confirmSwitch(want, done) {
    var items = consequences(want);
    var heavy = affectsExistingWork(want);
    var title = want === "self_pay"
      ? "Pay your artists directly?"
      : "Let GigsFill pay your artists?";

    var old = document.getElementById("venueBillingModeModal");
    if (old) old.remove();
    // The scrim IS the element, rather than a bare wrapper around it: a
    // wrapper div has no box of its own, so it measures as hidden even
    // with a visible fixed-position child -- which is how this first got
    // reported as a modal that never opened.
    var wrap = document.createElement("div");
    wrap.id = "venueBillingModeModal";
    wrap.className = "gf-bm-scrim";
    wrap.innerHTML =
      '' +
        '<div class="gf-bm-box" role="dialog" aria-modal="true" aria-label="' +
             esc(title) + '">' +
          '<h3 class="gf-bm-title' + (heavy ? " is-warn" : "") + '">' +
            (heavy ? "&#9888;&#65039; " : "") + esc(title) + "</h3>" +
          (heavy
            ? '<p class="gf-bm-lead">You have gigs in progress. Read this before ' +
              "you change how you are billed.</p>"
            : "") +
          '<ul class="gf-bm-list">' +
            items.map(function (t) { return "<li>" + t + "</li>"; }).join("") +
          "</ul>" +
          '<div class="gf-bm-actions">' +
            '<button type="button" class="gf-bm-cancel">Cancel</button>' +
            '<button type="button" class="gf-bm-ok">' +
              (want === "self_pay" ? "Yes, I'll pay directly" : "Yes, GigsFill pays") +
            "</button>" +
          "</div>" +
        "</div>";
    document.body.appendChild(wrap);
    wrap.querySelector(".gf-bm-cancel").onclick = function () {
      wrap.remove(); done(false);
    };
    wrap.querySelector(".gf-bm-ok").onclick = function () {
      wrap.remove(); done(true);
    };
    wrap.querySelector(".gf-bm-ok").focus();
  }

  function venueId() {
    var m = /[?&]venue_id=(\d+)/.exec(window.location.search);
    if (m) return m[1];
    return window.VENUE_ID || window.venueId || null;
  }

  async function save(mode) {
    var id = venueId();
    if (!id) return;
    var body = { mode: mode };
    var res = window.apiPutSafe
      ? await window.apiPutSafe("/api/venues/" + id + "/billing-mode", body)
          .then(function (d) { return { ok: true, data: d }; })
          .catch(function (err) { return { ok: false, err: err }; })
      : await fetch("/api/venues/" + id + "/billing-mode", {
          method: "PUT", credentials: "include",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }).then(async function (r) {
          var d = await r.json().catch(function () { return {}; });
          return r.ok ? { ok: true, data: d }
                      : { ok: false, err: new Error(d.detail || "Could not save") };
        });

    if (!res.ok) {
      if (window.showPaymentModal) {
        window.showPaymentModal("Could not change this",
          esc(res.err && res.err.message ? res.err.message : "Please try again."),
          "error");
      }
      render();                                   // the radio goes back
      return;
    }
    await load();
    if (window.showPaymentModal) {
      window.showPaymentModal("Saved",
        mode === "self_pay"
          ? "You pay your artists directly from your next booking on."
          : "GigsFill pays your artists from your next booking on.",
        "success");
    }
  }

  async function load() {
    var id = venueId();
    var box = document.getElementById("venueBillingModeBody");
    if (!id || !box) return;
    try {
      state = window.apiGetSafe
        ? await window.apiGetSafe("/api/venues/" + id + "/billing-mode")
        : await fetch("/api/venues/" + id + "/billing-mode",
                      { credentials: "include" }).then(function (r) {
            if (!r.ok) throw new Error("load failed");
            return r.json();
          });
      render();
    } catch (err) {
      box.innerHTML = '<div class="gf-bill-locked">Could not load your billing ' +
        "preference just now.</div>";
    }
  }

  window.loadVenueBillingMode = load;
  document.addEventListener("DOMContentLoaded", function () {
    if (document.getElementById("venueBillingModeBody")) load();
  });
})();
