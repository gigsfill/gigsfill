/**
 * What a prospect does inside a demo venue.
 *
 * The mockups for Wolfe Canyon and Enegren are handed to real businesses, and
 * the only thing anyone wants to know afterwards is: did they open it, and
 * what did they look at? `users.last_login` answers neither — it is a single
 * overwritten column — and nothing on the logged-in pages reported anything
 * at all before this.
 *
 * Scope is deliberately small. Page arrivals and tab switches, nothing else:
 * which tabs a venue owner opens IS the story ("they went to Payments" means
 * something quite different from "they looked at the calendar and left"), and
 * logging every click would be both noisier and harder to justify.
 *
 * **Only demo venues are recorded.** The decision is made on the SERVER —
 * routes/analytics.py drops any `app_*` event whose venue is not `is_test` —
 * so this file could be loaded on every page in the app without ever
 * capturing what a paying venue does in its own calendar.
 */
(function () {
  "use strict";

  function venueId() {
    var v = new URLSearchParams(window.location.search).get("venue_id");
    return v ? parseInt(v, 10) : null;
  }

  function send(type, data) {
    var vid = venueId();
    if (!vid) return;
    try {
      fetch("/api/analytics/track", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        // keepalive so a tab switch that navigates away still reports.
        keepalive: true,
        body: JSON.stringify({
          event_type: type,
          venue_id: vid,
          event_data: data || {},
        }),
      }).catch(function () { /* tracking must never break the page */ });
    } catch (_) { /* same */ }
  }

  send("app_page_view", {
    page: (window.location.pathname.split("/").pop() || "").replace(".html", ""),
  });

  // Tab switches. The venue app is one page with a tab bar, so a plain
  // page_view would report a single event for a whole session.
  document.addEventListener("click", function (e) {
    var t = e.target && e.target.closest ? e.target.closest(".tab, [data-tab]") : null;
    if (!t) return;
    var label = (t.textContent || "").trim().replace(/\s+/g, " ").slice(0, 40);
    if (label) send("app_tab", { tab: label });
  }, true);

  window.addEventListener("pagehide", function () {
    send("app_leave", { seconds: Math.round(performance.now() / 1000) });
  });
})();
