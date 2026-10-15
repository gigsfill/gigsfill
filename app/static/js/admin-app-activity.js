/**
 * Who signed in, what they opened, and which tabs they used.
 *
 * Three cards in the Analytics grid, each a preview. Clicking a card's title
 * opens everything recorded in the window -- scrollable, searchable, and
 * sortable by any column -- because a card that shows the newest eight rows
 * answers "is anything happening" but never "what happened".
 *
 * Sources: `login_events` (every successful login; `users.last_login` keeps
 * only the latest, so it cannot say whether someone came back) and the
 * `app_*` rows in `public_activity` (page arrivals and tab switches).
 */
(function () {
  "use strict";

  var DAYS = 14;
  var PREVIEW = 8;
  var cache = null;          // last full payload, reused by the popup

  function esc(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function when(ts) {
    if (!ts) return "";
    var d = new Date(String(ts).replace(" ", "T") + "Z");
    if (isNaN(d.getTime())) return String(ts);
    return d.toLocaleString([], { month: "short", day: "numeric",
                                  hour: "numeric", minute: "2-digit" });
  }

  function device(ua) {
    ua = String(ua || "");
    if (/iPhone|Android.*Mobile/.test(ua)) return "phone";
    if (/iPad|Tablet/.test(ua)) return "tablet";
    if (/curl|python|bot|spider/i.test(ua)) return "script";
    return "desktop";
  }

  function who(l) {
    var n = ((l.first_name || "") + " " + (l.last_name || "")).trim();
    return n || l.email || ("user " + l.user_id);
  }

  // ── the three views, each describing its own columns ───────────────────
  // One definition drives the card preview, the popup table, the sorting and
  // the search, so they can never disagree about what a column means.
  var VIEWS = {
    logins: {
      title: "Every sign-in",
      rows: function (d) { return d.logins || []; },
      cols: [
        { key: "created_at", label: "When", get: function (r) { return r.created_at; },
          show: function (r) { return esc(when(r.created_at)); } },
        { key: "who", label: "Who", get: who,
          show: function (r) { return esc(who(r)) +
            (Number(r.is_admin) ? ' <span style="color:#a78bfa;">you</span>' : ""); } },
        { key: "email", label: "Email", get: function (r) { return r.email || ""; },
          show: function (r) { return esc(r.email || ""); } },
        { key: "device", label: "Device", get: function (r) { return device(r.user_agent); },
          show: function (r) { return esc(device(r.user_agent)); } },
      ],
      empty: "Nobody has signed in during this window.",
      // Which column leads the card preview, and which trails it as the
      // muted detail on the right. Declared because assuming [1] and [0]
      // printed the Tabs card backwards -- "31x ... Calendar".
      main: 1, meta: 0,
    },
    sessions: {
      title: "Every visit inside the app",
      rows: function (d) { return d.sessions || []; },
      cols: [
        { key: "last_seen", label: "Last seen", get: function (r) { return r.last_seen; },
          show: function (r) { return esc(when(r.last_seen)); } },
        { key: "who", label: "Account", get: function (r) { return r.who || ""; },
          show: function (r) { return esc(r.who) +
            (Number(r.is_internal) ? ' <span style="color:var(--text-muted);">(you)</span>' : ""); } },
        { key: "day", label: "Day", get: function (r) { return r.day || ""; },
          show: function (r) { return esc(r.day || ""); } },
        { key: "events", label: "Events", num: true,
          get: function (r) { return Number(r.events) || 0; },
          show: function (r) { return r.events; } },
      ],
      empty: "No in-app activity recorded yet.",
      main: 1, meta: 0,
    },
    tabs: {
      title: "Every tab opened",
      rows: function (d) { return d.tabs || []; },
      cols: [
        { key: "tab", label: "Tab", get: function (r) { return r.tab || ""; },
          show: function (r) { return esc(r.tab); } },
        { key: "n", label: "Opened", num: true,
          get: function (r) { return Number(r.n) || 0; },
          show: function (r) { return r.n + "×"; } },
      ],
      empty: "No tab switches recorded yet.",
      main: 0, meta: 1,
    },
  };


  // ── card previews ──────────────────────────────────────────────────────
  function renderCards(d) {
    Object.keys(VIEWS).forEach(function (view) {
      var box = document.getElementById("aa-" + view);
      var count = document.getElementById("aa-" + view + "-count");
      if (!box) return;
      var rows = VIEWS[view].rows(d);
      if (count) count.textContent = rows.length ? "(" + rows.length + ")" : "";
      if (!rows.length) {
        box.innerHTML = '<span style="color:var(--text-gray);">' +
                        esc(VIEWS[view].empty) + "</span>";
        return;
      }
      var cfg = VIEWS[view], cols = cfg.cols;
      var mainCol = cols[cfg.main === undefined ? 1 : cfg.main];
      var metaCol = cols[cfg.meta === undefined ? 0 : cfg.meta];
      box.innerHTML = rows.slice(0, PREVIEW).map(function (r) {
        return '<div style="display:flex;gap:8px;align-items:baseline;padding:4px 0;' +
          'border-bottom:1px solid rgba(255,255,255,0.05);">' +
          '<span style="flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;' +
          'white-space:nowrap;color:var(--text-white);">' + mainCol.show(r) + "</span>" +
          '<span style="flex:0 0 auto;color:var(--text-muted);font-size:0.68rem;' +
          'white-space:nowrap;">' + metaCol.show(r) + "</span></div>";
      }).join("") +
      (rows.length > PREVIEW
        ? '<div style="margin-top:6px;color:var(--text-muted);font-size:0.68rem;">+ ' +
          (rows.length - PREVIEW) + " more — click the title</div>"
        : "");
    });
  }

  // ── the popup ──────────────────────────────────────────────────────────
  // Search, sort and the overlay itself live in admin-table-popup.js, shared
  // with the dashboard's own list cards. Each view here already declares its
  // columns in the shape that popup wants, so this is just the hand-off.
  function openAA(view) {
    var cfg = VIEWS[view];
    if (!cfg || !cache) return;
    window.AdminTablePopup.open({
      id: view,
      title: cfg.title,
      subtitle: "last " + DAYS + " days",
      cols: cfg.cols,
      rows: cfg.rows(cache),
      empty: cfg.empty,
    });
  }

  async function load() {
    try {
      cache = await window.apiGetSafe(
        "/api/analytics/admin/app-activity?days=" + DAYS + "&limit=2000");
      renderCards(cache);
    } catch (e) {
      Object.keys(VIEWS).forEach(function (v) {
        var box = document.getElementById("aa-" + v);
        if (box) box.innerHTML = '<span style="color:#f87171;">' +
          esc((e && e.message) || "Couldn't load that.") + "</span>";
      });
    }
  }

  document.addEventListener("click", function (e) {
    var head = e.target && e.target.closest ? e.target.closest(".aa-head") : null;
    if (head) { openAA(head.getAttribute("data-aa")); return; }
    if (e.target && e.target.id === "appActivityRefresh") load();
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", load);
  } else {
    load();
  }
})();
