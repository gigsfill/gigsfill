/**
 * Subscribe-to-calendar dialog.
 *
 * Replaced the .ics export button, which handed over a file: add it to Google
 * or Apple and it never changed again, so a gig booked tomorrow never showed
 * up. This hands over a URL the calendar app re-reads on its own schedule.
 *
 * The URL is the credential — a calendar app sends no cookies — and the
 * events carry pay, so the dialog says so plainly and offers a reset that
 * really does revoke every link handed out before it.
 *
 * window.openCalendarSubscribe('artist'|'venue', id)
 */
(function () {
  "use strict";

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  var KIND_PATH = { artist: "artists", venue: "venues" };

  function el(id) { return document.getElementById(id); }

  function close() {
    var o = el("gfCalSubOverlay");
    if (o) o.remove();
    document.removeEventListener("keydown", onKey);
  }
  function onKey(e) { if (e.key === "Escape") close(); }

  async function load(kind, id, reset) {
    var base = "/api/" + KIND_PATH[kind] + "/" + id + "/calendar-feed";
    var res = await fetch(reset ? base + "/reset" : base, {
      method: reset ? "POST" : "GET",
      credentials: "include"
    });
    if (!res.ok) {
      var detail = "";
      try { var j = await res.json(); detail = (j && j.detail) || ""; } catch (_) {}
      throw new Error(detail || ("HTTP " + res.status));
    }
    return res.json();
  }

  function render(data, kind, id) {
    var body = el("gfCalSubBody");
    if (!body) return;
    body.innerHTML =
      '<p style="margin:0 0 14px;font-size:0.85rem;color:#cbd5e1;line-height:1.6;">' +
        "Add this link to Google Calendar, Apple Calendar or Outlook and your " +
        "gigs stay up to date automatically — new bookings appear, cancellations " +
        "disappear, time changes follow. You only add it once." +
      "</p>" +
      '<label style="display:block;font-size:0.7rem;text-transform:uppercase;' +
        'letter-spacing:0.08em;color:#94a3b8;font-weight:700;margin-bottom:6px;">' +
        "Your private calendar link</label>" +
      '<div style="display:flex;gap:8px;margin-bottom:10px;">' +
        '<input id="gfCalSubUrl" readonly value="' + esc(data.url) + '" ' +
          'style="flex:1;min-width:0;font-size:0.78rem;padding:9px 11px;' +
          'background:rgba(255,255,255,0.04);border:1px solid rgba(255,255,255,0.12);' +
          'border-radius:7px;color:#e2e8f0;font-family:ui-monospace,monospace;">' +
        '<button id="gfCalSubCopy" type="button" style="flex:0 0 auto;font-size:0.78rem;' +
          'font-weight:700;padding:9px 14px;border-radius:7px;cursor:pointer;' +
          'background:#7c3aed;border:1px solid #7c3aed;color:#fff;">Copy</button>' +
      "</div>" +
      // Google's ?cid= shortcut is only dependable for calendars Google
      // itself hosts; pointed at an arbitrary .ics it tends to answer with a
      // flat "check URL". The reliable path is their add-by-URL settings
      // page with the link pasted in, so the button copies first and then
      // opens exactly that page. webcal:// is genuine one-click on Apple and
      // Outlook, which do register the scheme.
      '<div style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:16px;">' +
        '<button id="gfCalSubGoogle" type="button" style="font-size:0.78rem;' +
          'font-weight:600;padding:8px 12px;border-radius:7px;cursor:pointer;' +
          'background:rgba(56,189,248,0.1);border:1px solid rgba(56,189,248,0.35);' +
          'color:#38bdf8;">Copy &amp; open Google Calendar</button>' +
        '<a href="' + esc(data.webcal) + '" ' +
          'style="font-size:0.78rem;font-weight:600;padding:8px 12px;border-radius:7px;' +
          'background:rgba(56,189,248,0.1);border:1px solid rgba(56,189,248,0.35);' +
          'color:#38bdf8;text-decoration:none;">Add to Apple / Outlook</a>' +
      "</div>" +
      '<p style="margin:0 0 16px;font-size:0.72rem;color:#94a3b8;line-height:1.5;">' +
        "In Google Calendar, paste it into <em>Other calendars → From URL</em>. " +
        "It can take Google a few hours to show the first events." +
      "</p>" +
      '<p style="margin:0 0 10px;font-size:0.75rem;color:#94a3b8;line-height:1.55;">' +
        "<strong style=\"color:#cbd5e1;\">Keep this link private.</strong> " +
        "Anyone who has it can see your schedule and pay, without logging in." +
      "</p>" +
      '<button id="gfCalSubReset" type="button" style="font-size:0.75rem;' +
        'background:transparent;border:1px solid rgba(248,113,113,0.4);color:#fca5a5;' +
        'padding:7px 12px;border-radius:6px;cursor:pointer;">Reset link</button>' +
      '<span id="gfCalSubMsg" style="margin-left:10px;font-size:0.75rem;color:#94a3b8;"></span>';

    el("gfCalSubCopy").addEventListener("click", async function () {
      var input = el("gfCalSubUrl");
      try {
        await navigator.clipboard.writeText(input.value);
      } catch (_) {
        // Clipboard API needs a secure context and a permission; selecting the
        // text at least leaves one keystroke between the user and the link.
        input.select();
      }
      this.textContent = "Copied";
      var btn = this;
      setTimeout(function () { btn.textContent = "Copy"; }, 1600);
    });

    var g = el("gfCalSubGoogle");
    if (g) g.addEventListener("click", async function () {
      var input = el("gfCalSubUrl");
      try { await navigator.clipboard.writeText(input.value); } catch (_) { input.select(); }
      window.open("https://calendar.google.com/calendar/u/0/r/settings/addbyurl",
                  "_blank", "noopener");
    });

    el("gfCalSubReset").addEventListener("click", function () {
      var btn = this;
      var doReset = async function () {
        // Close the confirmation first. `gf-modals` keeps a dialog open
        // when the handler returns a Promise and leaves closing to the
        // handler; this one is async, so "Reset this link?" stayed up while
        // everything below wrote its progress into the sheet BEHIND it --
        // the same "the button looked dead" this block already fought once
        // as a z-index problem (see the note on the overlay's z-index).
        if (typeof window.closeAllModals === "function") window.closeAllModals();
        var msg = el("gfCalSubMsg");
        btn.disabled = true;
        msg.textContent = "Resetting…";
        try {
          render(await load(kind, id, true), kind, id);
          el("gfCalSubMsg").textContent = "New link ready — re-add it below.";
        } catch (e) {
          btn.disabled = false;
          msg.textContent = "Couldn't reset: " + e.message;
        }
      };
      // The site's own modal, not window.confirm -- a browser dialog shows
      // the bare domain and none of the branding, which reads like the page
      // was hijacked at exactly the moment we are asking about a credential.
      if (typeof window.showStyledModal === "function") {
        window.showStyledModal(
          "Reset this link?",
          "<p style=\"margin:0;line-height:1.6;\">Every calendar already " +
          "subscribed to the old link <strong>stops updating</strong> until " +
          "you add the new one.</p>" +
          "<p style=\"margin:12px 0 0;line-height:1.6;\">Do this if the link " +
          "has been shared or posted somewhere it shouldn't be.</p>",
          [
            { text: "Keep current link", style: "ghost" },
            { text: "Reset link", style: "danger", onClick: doReset }
          ],
          { tone: "warning", size: "sm" }
        );
      } else {
        // gf-modals.js not on the page: still ask, rather than resetting
        // someone's live subscriptions on a single click.
        if (window.confirm("Reset this link? Calendars using the old link " +
                           "will stop updating.")) doReset();
      }
    });
  }

  window.openCalendarSubscribe = async function (kind, id) {
    if (!KIND_PATH[kind] || !id) return;
    close();
    var o = document.createElement("div");
    o.id = "gfCalSubOverlay";
    o.style.cssText =
      // Below .gfm-modal-overlay (z-index 10000) on purpose: the Reset
      // confirmation is a gf-modal, and at 12000 this sheet covered it, so
      // the button looked dead. Still above the page's own modals (~9000).
      "position:fixed;inset:0;z-index:9500;background:rgba(2,6,23,0.72);" +
      "display:flex;align-items:center;justify-content:center;padding:20px;";
    o.innerHTML =
      '<div role="dialog" aria-modal="true" aria-label="Subscribe to calendar" ' +
        'style="width:min(560px,100%);max-height:88vh;overflow:auto;' +
        'background:#0f172a;border:1px solid rgba(255,255,255,0.12);' +
        'border-radius:14px;padding:22px 24px;box-shadow:0 20px 60px rgba(0,0,0,0.5);">' +
        '<div style="display:flex;align-items:baseline;justify-content:space-between;gap:12px;margin-bottom:14px;">' +
          '<h3 style="margin:0;font-size:1.05rem;color:#f1f5f9;">Subscribe to your calendar</h3>' +
          '<button id="gfCalSubClose" type="button" aria-label="Close" ' +
            'style="background:transparent;border:none;color:#94a3b8;font-size:1.4rem;' +
            'line-height:1;cursor:pointer;">&times;</button>' +
        "</div>" +
        '<div id="gfCalSubBody"><p style="color:#94a3b8;font-size:0.85rem;">Loading…</p></div>' +
      "</div>";
    document.body.appendChild(o);
    el("gfCalSubClose").addEventListener("click", close);
    o.addEventListener("click", function (e) { if (e.target === o) close(); });
    document.addEventListener("keydown", onKey);

    try {
      render(await load(kind, id, false), kind, id);
    } catch (e) {
      el("gfCalSubBody").innerHTML =
        '<p style="color:#fca5a5;font-size:0.85rem;">Couldn\'t load your link: ' +
        esc(e.message) + "</p>";
    }
  };
})();
