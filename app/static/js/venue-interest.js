/**
 * "Run a venue? We'll call you."
 *
 * The lightest possible way for a venue to raise its hand. Everything the
 * signup form asks for — password, payment details, artist pay defaults —
 * is a reason for a bar manager to close the tab, and none of it is needed
 * before a phone call.
 *
 * Validation is deliberately forgiving: a venue name and one way to reach
 * them. Somebody filling this in behind the bar on their phone shouldn't be
 * bounced for leaving the city blank.
 */
(function () {
  "use strict";

  var form = document.getElementById("vi-form");
  var msg = document.getElementById("vi-msg");
  var btn = document.getElementById("vi-submit");
  if (!form) return;

  function val(id) { var el = document.getElementById(id); return el ? el.value.trim() : ""; }
  function fail(text, focusId) {
    msg.className = "vi-msg vi-err";
    msg.textContent = text;
    var el = document.getElementById(focusId);
    if (el) el.focus();
  }

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    msg.className = "vi-msg";
    msg.textContent = "";

    var name = val("vi-name");
    if (!name) { fail("What's the venue called?", "vi-name"); return; }

    var phone = val("vi-phone");
    var email = val("vi-email");
    if (!phone && !email) {
      fail("Leave a phone number or an email so we can reach you.", "vi-phone");
      return;
    }
    if (email && (email.indexOf("@") < 1 || email.indexOf(".") < 0)) {
      fail("That email doesn’t look right — mind checking it?", "vi-email");
      return;
    }

    btn.disabled = true;
    btn.textContent = "Sending…";

    // The submit is the conversion on this page. Reported before the request
    // so an attempt that fails server-side still counts as intent.
    try { window.gfTrack && window.gfTrack("venue_lead_submit", {}); } catch (_) {}

    fetch("/api/venue-leads", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: name, city: val("vi-city"), contact_name: val("vi-contact"),
        phone: phone, email: email, note: val("vi-note"), _hp: val("vi-hp")
      })
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) {
        if (!r.ok) {
          // FastAPI sends a list of objects for a 422; only a string is a
          // message a person should ever be shown.
          var detail = typeof data.detail === "string" ? data.detail : null;
          throw new Error(detail || "That didn't go through — try again in a moment.");
        }
        return data;
      });
    }).then(function () {
      document.getElementById("vi-card").innerHTML =
        '<div class="vi-done"><h2>Got it — thanks.</h2>' +
        "<p>We'll be in touch within a day about <b>" +
        name.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;") +
        "</b>. Nothing else to do for now.</p></div>";
    }).catch(function (err) {
      fail((err && err.message) || "That didn't go through — try again in a moment.", "vi-name");
      btn.disabled = false;
      btn.textContent = "Have someone call me";
    });
  });
})();
