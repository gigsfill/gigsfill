/**
 * Book a demo with someone you've already spoken to.
 *
 * The public form on the homepage serves people who find GigsFill and ask.
 * The more useful half of the pipeline runs the other way — a venue met in
 * person who says "sure, show me" — and that had to be faked by filling in
 * the prospect's own form on their behalf.
 *
 * This creates the request already scheduled and fires the same
 * confirmation email and .ics the normal path sends, so what lands in their
 * inbox is identical however the demo was booked.
 */
(function () {
  "use strict";

  var $ = function (id) { return document.getElementById(id); };

  function msg(text, ok) {
    var el = $("demoDirectMsg");
    if (!el) return;
    el.textContent = text || "";
    el.style.color = ok ? "#34d399" : "#f87171";
  }

  function form() { return $("demoDirectForm"); }

  function setOpen(open) {
    var f = form(), btn = $("demoDirectToggle");
    if (!f || !btn) return;
    f.style.display = open ? "" : "none";
    btn.textContent = open ? "Close" : "+ New demo";
    if (open) {
      msg("");
      // Default to tomorrow at 2pm — a demo booked for five minutes from
      // now is almost always a mis-tap, and tomorrow afternoon is the
      // commonest real answer.
      var d = $("ddDate");
      if (d && !d.value) {
        var t = new Date(Date.now() + 86400000);
        d.value = t.getFullYear() + "-" +
                  String(t.getMonth() + 1).padStart(2, "0") + "-" +
                  String(t.getDate()).padStart(2, "0");
      }
      var tm = $("ddTime");
      if (tm && !tm.value) tm.value = "14:00";
      var n = $("ddName");
      if (n) n.focus();
    }
  }

  function clear() {
    ["ddName", "ddEmail", "ddPhone", "ddEntityName", "ddCity", "ddNotes", "ddDate", "ddTime"]
      .forEach(function (id) { var el = $(id); if (el) el.value = ""; });
  }

  async function submit() {
    var btn = $("demoDirectSubmit");
    var name = ($("ddName").value || "").trim();
    var email = ($("ddEmail").value || "").trim();
    var date = ($("ddDate").value || "").trim();
    var time = ($("ddTime").value || "").trim();

    if (!name) { msg("Who's the demo with?"); $("ddName").focus(); return; }
    if (!email || email.indexOf("@") < 1) {
      msg("They need a real email to get the invite."); $("ddEmail").focus(); return;
    }
    if (!date) { msg("Pick a date."); $("ddDate").focus(); return; }
    if (!time) { msg("Pick a time."); $("ddTime").focus(); return; }

    btn.disabled = true;
    var label = btn.textContent;
    btn.textContent = "Booking…";
    msg("");

    try {
      var data = await window.apiPostSafe("/api/admin/demo-requests/direct", {
        name: name,
        email: email,
        phone: ($("ddPhone").value || "").trim(),
        entity_type: $("ddEntityType").value,
        entity_name: ($("ddEntityName").value || "").trim(),
        city: ($("ddCity").value || "").trim(),
        notes: ($("ddNotes").value || "").trim(),
        date: date,
        time: time.slice(0, 5)
      });
      // email_sent false means the demo is on the calendar but the invite
      // isn't — say which, rather than a blanket "done".
      msg(data.message || "Booked.", data.email_sent !== false);
      clear();
      if (data.email_sent !== false) setOpen(false);
      if (window.loadDemoRequests) window.loadDemoRequests();
    } catch (e) {
      msg((e && e.message) || "Couldn't book that — try again.");
    } finally {
      btn.disabled = false;
      btn.textContent = label;
    }
  }

  document.addEventListener("click", function (e) {
    var t = e.target;
    if (!t || !t.id) return;
    if (t.id === "demoDirectToggle") { setOpen(form() && form().style.display === "none"); }
    else if (t.id === "demoDirectCancel") { setOpen(false); }
    else if (t.id === "demoDirectSubmit") { submit(); }
  });
})();
