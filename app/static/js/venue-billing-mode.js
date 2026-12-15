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

  /* ── the two notices ABOVE this panel describe one arrangement each ──
     2026-12-15, the owner, about a venue that pays its artists directly:
     *"Payments tab, wording is a little off: How Payments Work: The
     artist is paid automatically the day after the gig is completed.
     The payment includes the Gig Pay plus a GigsFill service fee..."*.

     Two things were wrong with that sentence and only one of them was
     about self-pay. It also CONFLATED the two sides of the money: the
     artist receives the Gig Pay, while the venue is CHARGED the Gig Pay
     plus the fee -- so "the payment includes ... plus a service fee"
     read, to a venue, as though the fee were being handed to the act.
     The static copy now states the full-service case correctly, which
     is also the platform default, so a venue whose panel never loads
     still reads something true.

     For a self-pay venue the first notice was simply false -- GigsFill
     touches none of that money -- and the SECOND notice was worse than
     false, because it is tax copy a venue may act on. Its "Good news:
     you do not need to file 1099-NEC forms" is written for payments
     made THROUGH GigsFill, and it does say so; but when a venue pays
     every artist directly, the carve-out at the end ("payments made
     outside GigsFill ... are still your responsibility") is the whole
     of their situation, in small italics, under a green headline
     telling them the opposite. It is reworded rather than hidden: a
     venue still needs to know where it stands, and silence on a tax
     question reads as "nothing to do here".

     Deliberately NOT a sentence written in this file for both arms. The
     self-pay price comes from `state.self_pay.summary`, the same string
     the option card below prints and the same one
     `platform_fees.self_pay_summary` gives the admin screen and the
     monthly biller -- a second spelling of a price is how two of them
     come to disagree. The full-service rate stays in `#venueFeePercent`,
     filled by `venue-stripe-payment.js` from `/api/pricing`.

     Runs BEFORE the `changeable` early-return below: a venue GigsFill
     has locked to one arrangement still has one, and is the last venue
     that should be told the wrong thing about it. */
  function paintPaymentNotices(st) {
    st = st || state;
    if (!st) return;
    var how = document.getElementById("venuePaymentsHow");
    var tax = document.getElementById("venueTaxNote");
    var taxHead = document.getElementById("venueTaxNoteHead");
    if (st.mode !== "self_pay") return;   // static copy is already right

    var sp = st.self_pay || {};
    if (how) {
      how.textContent =
        "You pay your artists directly, so GigsFill never handles the gig "
        + "pay \u2014 settle with them however you like. We bill only the "
        + "booking fee"
        + (sp.summary ? " (" + sp.summary + ")" : "")
        + (sp.billing_day
            ? ", once a month on the " + ordinal(sp.billing_day)
            : ", once a month")
        + " rather than per gig.";
    }
    if (taxHead) {
      taxHead.textContent = "\ud83e\uddfe Year-End Tax Reporting:";
    }
    if (tax) {
      tax.textContent =
        "Because you pay your artists directly, those payments do not go "
        + "through GigsFill or Stripe, so no Form 1099-K is issued for "
        + "them and reporting them is your responsibility \u2014 check with "
        + "your accountant which forms apply to you. What we invoice you "
        + "for is the booking fee, and those receipts are in your billing "
        + "history.";
    }
  }

  /* Exported because it is a pure function of the state object: the two
     notices live ABOVE this panel in the page, so anything that learns
     the arrangement can repaint them, and a test can drive it without
     reaching into this closure for `state` and `render`. */
  window.gfPaintPaymentNotices = paintPaymentNotices;

  function render() {
    var box = document.getElementById("venueBillingModeBody");
    if (!box || !state) return;
    paintPaymentNotices(state);

    if (!state.changeable) {
      box.innerHTML = '<div class="gf-bill-locked">' +
        esc(state.locked_reason || "This is set by GigsFill for your venue.") +
        "</div>";
      return;
    }

    var fs = state.full_service, sp = state.self_pay;
    var rate = fs.rate_percent;
    var fsPrice = "Your published Gig Fee + " + rate + "% of Gig Fee" +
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
             "money the following day. You can switch a gig to direct pay " +
             "any time before it ends. On a " + money(fs.example_gig_dollars) +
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
        tip: "You pay the artist however you like — cash, check, your own " +
             "transfer — and GigsFill never touches that money. We charge only " +
             "for the booking tools: " + sp.summary + ", billed once a month on " +
             "the " + ordinal(sp.billing_day) + " rather than per gig" +
             (sp.min_invoice_dollars
               ? " (nothing is billed below " + money(sp.min_invoice_dollars) +
                 "; it rolls into the next month)" : "") +
             ". You can hand a gig back to GigsFill any time before it " +
             "ends. On a " + money(sp.example_gig_dollars) + " gig that is " +
             money(sp.example_fee_dollars) + ". Artists see on the listing that " +
             "you pay directly, before they book.",
      });

    html += '<div class="gf-bill-foot">' +
      "<b>This applies to every gig that hasn't finished yet</b>, including " +
      "ones already booked. You can change it right up until a gig ends — " +
      "a gig that ends at 10:00 PM counts whatever this says at 9:59. " +
      "Once a gig is over that night is settled, and the change applies to " +
      "the next one. We email the artists when it changes." +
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
  /* The rule, set by the owner 2026-11-12: the arrangement in force when a
     gig ENDS governs that gig. So this is not a change that starts with the
     next booking -- it moves every gig that has not finished yet, and those
     are the sentences that matter. */
  function consequences(want) {
    var m = state.mid_flight || {}, out = [];
    if (want === "self_pay") {
      if (m.gigsfill_pays_gigs) {
        out.push("<b>Your " + m.gigsfill_pays_gigs + " booked " +
          plural(m.gigsfill_pays_gigs, "gig") + " " +
          (m.gigsfill_pays_gigs === 1 ? "moves" : "move") +
          " to direct pay too</b> \u2014 " + money(m.gigsfill_pays_cents / 100) +
          " in artist pay that <b>you will now owe the " +
          plural(m.gigsfill_pays_gigs, "artist") + " yourself</b>, on the night. " +
          "GigsFill will not charge your card for it and will not pay them.");
        out.push("Those artists booked expecting GigsFill to pay them, so we " +
          "will email them that it has changed.");
      }
      out.push("You pay the artist directly; GigsFill bills only the booking fee.");
      out.push("Every listing of yours still open for booking will show " +
        "artists that you pay directly, before they book.");
    } else {
      if (m.you_pay_gigs) {
        out.push("<b>Your " + m.you_pay_gigs + " booked " +
          plural(m.you_pay_gigs, "gig") + " " +
          (m.you_pay_gigs === 1 ? "moves" : "move") +
          " to GigsFill paying too.</b> We will charge your card after each " +
          "one and pay the artist the next day \u2014 <b>so do not pay them " +
          "on the night as well.</b>");
        out.push("Those artists were expecting to collect from you, so we " +
          "will email them that it has changed.");
      }
      if (m.accrued_fee_count) {
        out.push("Your " + m.accrued_fee_count + " unbilled booking " +
          plural(m.accrued_fee_count, "fee") + " (" +
          money(m.accrued_fee_cents / 100) + ") for gigs already played will " +
          "still appear on your next monthly invoice.");
      }
      out.push("GigsFill charges your card after the gig and pays the artist " +
        "for you.");
      out.push("Your open listings will stop telling artists that you pay " +
        "directly.");
    }
    out.push("Gigs that have already finished are settled and do not change.");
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

  /* How this venue's card actually behaves, in one sentence.
   *
   * 2026-11-15. The card pane, the save confirmation and the "add a card
   * before creating gigs" gate all said "charged the day after each gig" --
   * true on full service, and the opposite of the truth on self-pay, where
   * the venue pays the artist on the night and the card carries only the
   * monthly booking fee. Exported rather than re-derived in each place, and
   * it reads the mode this panel has already fetched, so there is one
   * request and one answer. Unknown mode falls back to the full-service
   * sentence: that is the default arrangement, and it is the direction that
   * does not promise a venue that GigsFill will stay out of its money. */
  function cardChargeSentence() {
    if (window._venueBillingMode === "self_pay")
      return "You pay your artists directly, so this card is billed monthly " +
             "for your GigsFill booking fees.";
    if (window._venueBillingMode === "free_trial")
      return "Nothing is charged to this card while your free trial runs.";
    return "Your card is charged the day after each gig. The artist is paid " +
           "right after.";
  }
  window.gfCardChargeSentence = cardChargeSentence;

  function syncCardCopy() {
    var el = document.getElementById("venueCardChargeNote");
    if (el) el.textContent = cardChargeSentence();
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
    await load();      // the panel re-renders; it IS the confirmation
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
      window._venueBillingMode = (state && state.mode) || null;
      syncCardCopy();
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
