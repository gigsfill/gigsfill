/* Showcase actions shared by the artist's calendar and the Showcases page.
 *
 * WHY THIS FILE EXISTS
 *     "Email A Venue" and "We Got A Venue" are reachable from two places:
 *     the gig modal on artist-book-gigs.html, which is where an artist
 *     naturally looks, and the cards on artist-showcases.html. They were
 *     written twice, and they drifted -- one dialog had the address
 *     optional while the other required it, and one wrote the
 *     announcement for the artist while the other left an empty box. The
 *     two pages do not share a module system, so this is a plain script
 *     hanging one object off window, loaded by both.
 *
 * WHAT A CALLER HAS TO PROVIDE
 *     showStyledModal / showSuccessModal / showErrorModal (gf-modals.js),
 *     apiGetSafe / apiPostSafe (api-globals.js), and -- for the state
 *     dropdown and the city autocomplete -- us-states.js and whatever
 *     defines window.initCityAutocomplete. Both are optional: without
 *     US_STATES the dropdown is just "State", and without the
 *     autocomplete the city is plain text.
 */
(function () {
  "use strict";

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function $(id) { return document.getElementById(id); }
  function val(id) { return (($(id) || {}).value || "").trim(); }

  function prettyDate(iso) {
    if (!iso) return "";
    var p = String(iso).slice(0, 10).split("-");
    if (p.length !== 3) return String(iso);
    var d = new Date(+p[0], +p[1] - 1, +p[2]);
    return isNaN(d) ? String(iso) : d.toLocaleDateString(undefined,
      { weekday: "long", month: "long", day: "numeric", year: "numeric" });
  }

  function time12(hhmm) {
    var m = /^(\d{1,2}):(\d{2})/.exec(String(hhmm || ""));
    if (!m) return "";
    var h = +m[1], ap = h >= 12 ? "PM" : "AM";
    return (h % 12 || 12) + ":" + m[2] + " " + ap;
  }

  /* Field chrome, declared once. Injected with each modal body rather than
     added to every page's stylesheet: it belongs to these two dialogs. */
  var CSS = [
    ".gfsc-f { margin-bottom: 11px; }",
    ".gfsc-f > label { display:block; font-size:0.72rem; font-weight:600;",
    "  letter-spacing:0.02em; color:#94a3b8; margin-bottom:5px; }",
    ".gfsc-f input, .gfsc-f select, .gfsc-f textarea {",
    "  width:100%; box-sizing:border-box; padding:9px 11px; border-radius:7px;",
    "  background:#0f1219; color:#f1f5f9; font-size:0.88rem; font-family:inherit;",
    "  border:1px solid rgba(255,255,255,0.14); }",
    ".gfsc-f input:focus, .gfsc-f select:focus, .gfsc-f textarea:focus {",
    "  outline:none; border-color:rgba(139,92,246,0.65); }",
    ".gfsc-f textarea { min-height:128px; line-height:1.55; resize:vertical; }",
    ".gfsc-row { display:flex; gap:9px; }",
    ".gfsc-row .gfsc-city { flex:1 1 auto; min-width:0; }",
    ".gfsc-row .gfsc-state { flex:0 0 86px; }",
    ".gfsc-req { color:#f87171; }",
    ".gfsc-hint { font-size:0.72rem; color:#94a3b8; margin-top:4px; }",
    ".gfsc-err { color:#fca5a5; font-size:0.78rem; min-height:16px; margin-top:4px; }"
  ].join("\n");

  function style() { return "<style>" + CSS + "</style>"; }

  function field(id, label, placeholder, opts) {
    opts = opts || {};
    return '<div class="gfsc-f"><label>' + label +
      (opts.required ? ' <span class="gfsc-req">*</span>' : "") + "</label>" +
      '<input id="' + id + '" type="' + (opts.type || "text") + '"' +
      (opts.maxlength ? ' maxlength="' + opts.maxlength + '"' : "") +
      ' placeholder="' + esc(placeholder) + '"' +
      ' value="' + esc(opts.value || "") + '"></div>';
  }

  function stateOptions(selected) {
    var opts = '<option value="">State</option>';
    if (typeof US_STATES !== "undefined") {
      opts += US_STATES.map(function (x) {
        return '<option value="' + x.code + '"' +
          (x.code === (selected || "") ? " selected" : "") + ">" + x.code + "</option>";
      }).join("");
    }
    return opts;
  }

  /* The error line inside a dialog, with the dialog kept open. Returning
     false from a gf-modals handler is what keeps it open (gf-modals.js:177),
     so everything the artist typed is still there to correct. */
  function fail(errId, message) {
    var el = $(errId);
    if (el) el.textContent = message;
    return false;
  }

  // ── The headcount, and the badge ────────────────────────────────────

  /* YES / MAYBE / NO, and nothing else.
   *
   * "Heads" used to sit beside "said yes" as a fourth figure, and nobody
   * could say what it was without being told. It is the same people plus
   * the friends they said they would bring, so it is folded into YES:
   * somebody who answers "yes, three of us" counts three, which is the
   * number the artist is going to quote to a venue anyway.
   *
   * NO is counted in REPLIES, not heads. The guests someone would have
   * brought are not separately declining, and three people did not say no
   * because one person did.
   *
   * None of this changes headcount_line() in services/venue_pitch.py,
   * which still spells both figures out for the venue email -- that is
   * the one place the distinction earns its keep.
   */
  function counts(tally) {
    var t = tally || {};
    var y = t.yes || {}, m = t.maybe || {}, n = t.no || {};
    return {
      yes: y.heads || 0,
      maybe: m.heads || 0,
      no: n.replies || 0,
      // Kept for anywhere that needs "people, not bodies".
      yesReplies: y.replies || 0
    };
  }

  var TALLY_CSS = [
    ".gfsc-tally { display:flex; gap:10px; flex-wrap:wrap; }",
    ".gfsc-tally > div {",
    "  flex:0 0 auto; min-width:74px; text-align:center; padding:7px 10px;",
    "  border-radius:9px; background:rgba(255,255,255,0.04);",
    "  border:1px solid rgba(255,255,255,0.08); }",
    ".gfsc-tally .n { font-size:1.45rem; font-weight:700; line-height:1.05;",
    "  font-variant-numeric: tabular-nums; }",
    ".gfsc-tally .l { font-size:0.62rem; letter-spacing:0.08em;",
    "  text-transform:uppercase; color:#94a3b8; margin-top:3px; font-weight:600; }",
    ".gfsc-tally .yes .n { color:#34d399; }",
    ".gfsc-tally .maybe .n { color:#fbbf24; }",
    ".gfsc-tally .no .n { color:#94a3b8; }",
    /* The badge. Deliberately loud: a showcase is not a booked gig and
       every surface that shows one has to say so before anything else. */
    ".gfsc-badge {",
    "  display:inline-flex; align-items:center; gap:7px;",
    "  padding:5px 12px; border-radius:999px;",
    "  font-size:0.68rem; font-weight:800; letter-spacing:0.12em;",
    "  text-transform:uppercase; color:#0b0b14;",
    "  background:linear-gradient(135deg,#f0abfc,#a855f7);",
    "  border:1px dashed rgba(255,255,255,0.55); }",
    ".gfsc-badge.confirmed {",
    "  background:linear-gradient(135deg,#6ee7b7,#10b981); border-style:solid; }"
  ].join("\n");

  /* Each number sits centred OVER its word -- the label is what the
     number means, so they belong in one column. */
  function tallyHtml(tally) {
    var c = counts(tally);
    var cell = function (cls, n, label) {
      return '<div class="' + cls + '"><div class="n">' + n +
             '</div><div class="l">' + label + "</div></div>";
    };
    return '<div class="gfsc-tally">' +
      cell("yes", c.yes, "Yes") +
      cell("maybe", c.maybe, "Maybe") +
      cell("no", c.no, "No") +
      "</div>";
  }

  /* "SHOWCASE GIG" until a room is locked in, then "SHOWCASE \u2014
     CONFIRMED". Same words everywhere, so the calendar, the hover card
     and the modal cannot describe the same gig differently. */
  function badgeHtml(showcase) {
    var confirmed = showcase && showcase.status === "confirmed";
    return '<span class="gfsc-badge' + (confirmed ? " confirmed" : "") + '">' +
      (confirmed ? "\u2605 Showcase \u2014 Confirmed" : "\u25C9 Showcase Gig") +
      "</span>";
  }

  // ── We Got A Venue ──────────────────────────────────────────────────

  /* Mirrors default_confirmation() in backend/services/venue_pitch.py,
     which is what the server writes when the artist clears the box. Built
     here as well because the venue and address it quotes are typed in this
     very dialog, so there is nothing for the server to prefill from yet. */
  function defaultAnnouncement(sc, venue, address) {
    sc = sc || {};
    var when = prettyDate(sc.target_date) ||
               (sc.window_text || "the date we asked you about");
    var a = time12(sc.start_time), b = time12(sc.end_time);
    var times = (a && b) ? (a + " – " + b) : (a || "");
    var where = [address, sc.city, sc.state].filter(Boolean).join(", ");
    return "Great news! We booked a venue, so the gig on " + when +
      (times ? ", " + times : "") +
      ", is happening at " + (venue || "the venue") +
      (where ? ", " + where : "") + ".\n\n" +
      "Let us know below if you can still make it — even if you already " +
      "told us, it helps to know for sure now there's a room and a time.";
  }

  function lockIn(showcaseId, showcase, onDone) {
    var sc = showcase || {};

    window.showStyledModal(
      "We Got A Venue",
      style() +
      '<p style="margin:0 0 14px;font-size:0.9rem;line-height:1.6;">' +
      "This turns the showcase into a real gig. Everyone who said " +
      "<strong>yes</strong> or <strong>maybe</strong> gets an email with the " +
      "venue, the address, the date and the time — and the same " +
      "yes / maybe / no buttons, so you find out who is still in now that " +
      "there is somewhere to go. People who said they couldn't make it are " +
      "left alone.</p>" +

      field("gfsc-venue", "Venue Name", "The Mint",
            { required: true, maxlength: 160 }) +
      field("gfsc-address", "Address", "6010 W Pico Blvd",
            { required: true, maxlength: 300 }) +

      '<div class="gfsc-f"><label>City / State</label><div class="gfsc-row">' +
      '<input id="gfsc-city" class="gfsc-city" type="text" maxlength="120" ' +
      'autocomplete="off" placeholder="e.g. Nashville" value="' +
      esc(sc.city || "") + '">' +
      '<select id="gfsc-state" class="gfsc-state">' +
      stateOptions(sc.state) + "</select></div></div>" +

      '<div class="gfsc-f"><label>Anything To Add?</label>' +
      '<textarea id="gfsc-message"></textarea>' +
      '<div class="gfsc-hint">Written for you from the venue and address ' +
      "above. Change any of it — once you type here we stop rewriting " +
      "it.</div></div>" +

      '<div class="gfsc-err" id="gfsc-err"></div>',
      [
        { text: "Cancel", style: "ghost" },
        { text: "Confirm & Tell Everyone", style: "primary", onClick: async function () {
            if (!val("gfsc-venue")) {
              return fail("gfsc-err", "Which venue? Your people need a name.");
            }
            if (!val("gfsc-address")) {
              return fail("gfsc-err", 'We need the address — "at The Mint" ' +
                          'is not an answer to "where do I go on Friday".');
            }
            fail("gfsc-err", "");
            try {
              var out = await window.apiPostSafe(
                "/api/showcases/" + showcaseId + "/announce-venue", {
                  venue_name: val("gfsc-venue"),
                  address: val("gfsc-address"),
                  city: val("gfsc-city"),
                  state: val("gfsc-state"),
                  message: ($("gfsc-message") || {}).value || ""
                });
              if (window.closeAllModals) window.closeAllModals();
              window.showSuccessModal("Locked In",
                out.venue_name + " is on the gig, and " + out.notified + " of " +
                out.recipients + " were told." +
                (out.failed ? " " + out.failed + " didn't go through." : ""));
              if (typeof onDone === "function") onDone(out);
            } catch (e) {
              return fail("gfsc-err", e.message || "Not confirmed.");
            }
          } }
      ],
      // tone:"" forces the neutral purple. Left to infer, gf-modals scans
      // the title and then the BODY for negative keywords, and the body it
      // gets is this module's own <style> block -- "display:block" matches,
      // so a routine form came up in the red error livery.
      { size: "md", tone: "" }
    );

    /* Keep rewriting the announcement until the artist types in it.
       A flag, not a value comparison: someone who deletes a word has
       edited it even if what is left still looks generated. */
    var edited = false;
    var msg = $("gfsc-message");
    var redraw = function () {
      if (edited || !msg) return;
      msg.value = defaultAnnouncement(sc, val("gfsc-venue"), val("gfsc-address"));
    };
    if (msg) msg.addEventListener("input", function () { edited = true; });
    ["gfsc-venue", "gfsc-address", "gfsc-city"].forEach(function (id) {
      var el = $(id);
      if (!el) return;
      el.addEventListener("input", redraw);
      // Clear the complaint as soon as they start answering it. Leaving it
      // up until the next submit reads as "still wrong".
      el.addEventListener("input", function () { fail("gfsc-err", ""); });
    });
    if ($("gfsc-state")) $("gfsc-state").addEventListener("change", redraw);
    /* Non-blocking, for the same reason the gig modal's is: the city list
       has real gaps and a blocking validator traps the artist in the field. */
    if (window.initCityAutocomplete) {
      window.initCityAutocomplete({
        inputId: "gfsc-city", stateId: "gfsc-state", validate: false
      });
    }
    redraw();
    if ($("gfsc-venue")) $("gfsc-venue").focus();
  }

  // ── Email A Venue ───────────────────────────────────────────────────

  async function pitchVenue(showcaseId, onDone) {
    var d;
    try {
      d = await window.apiGetSafe("/api/showcases/" + showcaseId + "/venue-pitch");
    } catch (e) {
      return window.showErrorModal("Could Not Load", e.message);
    }

    var already = (d.already || []).filter(function (x) { return x.sent; })
      .map(function (x) { return esc(x.venue_name || x.venue_email); }).join(", ");

    window.showStyledModal(
      "Email A Venue",
      style() +
      '<div style="background:rgba(139,92,246,0.10);border-left:3px solid #8b5cf6;' +
      'border-radius:0 7px 7px 0;padding:10px 13px;margin-bottom:12px;color:#c4b5fd;' +
      'font-size:0.8rem;line-height:1.6;">' + d.headcount_line +
      '<div style="color:#94a3b8;font-size:0.72rem;margin-top:5px;">Goes in the ' +
      "email exactly like that — replies, not ticket sales.</div></div>" +
      (already
        ? '<div style="font-size:0.75rem;color:#fbbf24;margin-bottom:10px;">' +
          "Already asked: " + already + "</div>"
        : "") +
      field("gfsc-vemail", "Venue Booking Email", "booking@thevenue.com",
            { required: true, type: "email" }) +
      field("gfsc-vname", "Venue Name", "The Mint") +
      field("gfsc-vcontact", "Who You Are Writing To", "Dana") +
      '<div class="gfsc-f"><label>Your Message</label>' +
      '<textarea id="gfsc-vmessage">' + esc(d.message) + "</textarea></div>" +
      '<p class="gfsc-hint" style="margin-bottom:0;">Sent from GigsFill with ' +
      "your name on it; replies come straight to you. " +
      esc(d.sent_today) + " of " + esc(d.daily_limit) + " sent today.</p>" +
      '<div class="gfsc-err" id="gfsc-err"></div>',
      [
        { text: "Cancel", style: "ghost" },
        { text: "Send", style: "primary", onClick: async function () {
            if (val("gfsc-vemail").indexOf("@") < 1) {
              return fail("gfsc-err", "We need the booker's email address.");
            }
            fail("gfsc-err", "");
            try {
              var out = await window.apiPostSafe(
                "/api/showcases/" + showcaseId + "/venue-pitch", {
                  venue_email: val("gfsc-vemail"),
                  venue_name: val("gfsc-vname"),
                  contact_name: val("gfsc-vcontact"),
                  message: ($("gfsc-vmessage") || {}).value || ""
                });
              if (window.closeAllModals) window.closeAllModals();
              window.showSuccessModal("Sent",
                "Your pitch went to " + out.venue_email + ". Replies come to you.");
              if (typeof onDone === "function") onDone(out);
            } catch (e) {
              return fail("gfsc-err", e.message || "Not sent.");
            }
          } }
      ],
      { size: "md", tone: "" }          // see the note in lockIn()
    );
    var em = $("gfsc-vemail");
    if (em) {
      em.addEventListener("input", function () { fail("gfsc-err", ""); });
      em.focus();
    }
  }

  // ── Copy Link ───────────────────────────────────────────────────────

  /* Returns false so the dialog it may have been clicked inside stays
     open: the artist still has to send the thing. */
  function copyLink(url, btn) {
    var label = btn ? btn.textContent : "";
    var done = function () {
      if (!btn) return;
      btn.textContent = "Copied ✓";
      setTimeout(function () { btn.textContent = label; }, 2200);
    };
    try {
      navigator.clipboard.writeText(url).then(done, function () {
        prompt("Copy this link:", url);
      });
    } catch (e) { prompt("Copy this link:", url); }
    return false;
  }

  window.GfShowcase = {
    TALLY_CSS: TALLY_CSS,
    counts: counts,
    tallyHtml: tallyHtml,
    badgeHtml: badgeHtml,
    lockIn: lockIn,
    pitchVenue: pitchVenue,
    copyLink: copyLink,
    defaultAnnouncement: defaultAnnouncement
  };
})();
