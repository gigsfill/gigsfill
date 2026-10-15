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
  var sortState = {};        // per view: {key, dir}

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

  function sorted(view, rows) {
    var st = sortState[view];
    if (!st) return rows;
    var col = VIEWS[view].cols.filter(function (c) { return c.key === st.key; })[0];
    if (!col) return rows;
    var out = rows.slice();
    out.sort(function (a, b) {
      var x = col.get(a), y = col.get(b);
      if (col.num) { x = Number(x) || 0; y = Number(y) || 0; }
      else { x = String(x).toLowerCase(); y = String(y).toLowerCase(); }
      return (x < y ? -1 : x > y ? 1 : 0) * (st.dir === "asc" ? 1 : -1);
    });
    return out;
  }

  function matches(view, r, needle) {
    if (!needle) return true;
    return VIEWS[view].cols.some(function (c) {
      return String(c.get(r)).toLowerCase().indexOf(needle) >= 0;
    });
  }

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
  function closeAA() {
    var ov = document.getElementById("aaOverlay");
    if (ov) { if (ov._key) document.removeEventListener("keydown", ov._key); ov.remove(); }
  }

  function drawTable(view) {
    var wrap = document.getElementById("aaTableWrap");
    if (!wrap || !cache) return;
    var needle = (document.getElementById("aaSearch") || {}).value || "";
    needle = needle.trim().toLowerCase();
    var cfg = VIEWS[view];
    var rows = sorted(view, cfg.rows(cache).filter(function (r) {
      return matches(view, r, needle);
    }));
    var st = sortState[view] || {};

    var head = cfg.cols.map(function (c) {
      var arrow = st.key === c.key ? (st.dir === "asc" ? " ▲" : " ▼") : "";
      return '<th data-sort="' + c.key + '" style="text-align:' +
        (c.num ? "right" : "left") +
        ';padding:6px 10px;position:sticky;top:0;background:var(--bg,#0f1117);' +
        'border-bottom:1px solid var(--border);cursor:pointer;white-space:nowrap;' +
        'font-size:0.68rem;text-transform:uppercase;letter-spacing:.05em;' +
        'color:var(--text-gray);">' + esc(c.label) + arrow + "</th>";
    }).join("");

    var body = rows.length
      ? rows.map(function (r) {
          return "<tr>" + cfg.cols.map(function (c) {
            return '<td style="padding:6px 10px;border-bottom:1px solid ' +
              'rgba(255,255,255,0.04);text-align:' + (c.num ? "right" : "left") +
              ';color:var(--text);white-space:nowrap;">' + c.show(r) + "</td>";
          }).join("") + "</tr>";
        }).join("")
      : '<tr><td colspan="' + cfg.cols.length + '" style="padding:18px 10px;' +
        'color:var(--text-gray);">' +
        esc(needle ? "Nothing matches that." : cfg.empty) + "</td></tr>";

    wrap.innerHTML = '<table style="width:100%;border-collapse:collapse;font-size:0.76rem;">' +
                     "<thead><tr>" + head + "</tr></thead><tbody>" + body + "</tbody></table>";
    var n = document.getElementById("aaCount");
    if (n) n.textContent = rows.length + (rows.length === 1 ? " row" : " rows");
  }

  function openAA(view) {
    closeAA();
    var ov = document.createElement("div");
    ov.id = "aaOverlay";
    ov.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,0.75);z-index:10030;" +
                       "display:flex;align-items:flex-start;justify-content:center;padding:48px 16px 16px;";
    ov.innerHTML =
      '<div style="background:var(--bg,#0f1117);border:1px solid rgba(148,163,184,0.32);' +
      'border-radius:14px;max-width:900px;width:100%;max-height:80vh;display:flex;' +
      'flex-direction:column;box-shadow:0 24px 64px rgba(0,0,0,0.6);overflow:hidden;">' +
        '<div style="display:flex;align-items:center;gap:10px;padding:14px 16px;' +
        'border-bottom:1px solid var(--border);">' +
          '<div style="font-weight:700;font-size:0.9rem;color:var(--text);flex:1;">' +
          esc(VIEWS[view].title) +
          ' <span style="color:var(--text-muted);font-weight:600;font-size:0.74rem;">last ' +
          DAYS + ' days</span></div>' +
          '<span id="aaCount" style="color:var(--text-gray);font-size:0.72rem;"></span>' +
          '<button id="aaClose" style="background:none;border:none;color:var(--text-gray);' +
          'font-size:1.3rem;cursor:pointer;line-height:1;">✕</button>' +
        "</div>" +
        '<div style="padding:12px 16px 8px;">' +
          '<input id="aaSearch" type="text" placeholder="Search…" autocomplete="off" ' +
          'style="width:100%;box-sizing:border-box;background:rgba(0,0,0,0.3);color:var(--text);' +
          'border:1px solid var(--border);border-radius:8px;padding:9px 11px;font-size:0.85rem;">' +
        "</div>" +
        '<div id="aaTableWrap" style="overflow:auto;flex:1;padding:0 6px 12px;"></div>' +
      "</div>";
    ov.addEventListener("click", function (e) { if (e.target === ov) closeAA(); });
    document.body.appendChild(ov);
    ov._key = function (e) { if (e.key === "Escape") closeAA(); };
    document.addEventListener("keydown", ov._key);

    document.getElementById("aaClose").onclick = closeAA;
    document.getElementById("aaSearch").oninput = function () { drawTable(view); };
    document.getElementById("aaTableWrap").addEventListener("click", function (e) {
      var th = e.target.closest ? e.target.closest("th[data-sort]") : null;
      if (!th) return;
      var key = th.getAttribute("data-sort");
      var st = sortState[view];
      sortState[view] = (st && st.key === key)
        ? { key: key, dir: st.dir === "asc" ? "desc" : "asc" }
        : { key: key, dir: "asc" };
      drawTable(view);
    });
    drawTable(view);
    document.getElementById("aaSearch").focus();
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
