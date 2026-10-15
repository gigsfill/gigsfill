/**
 * One searchable, sortable table in an overlay — the "View all" behind every
 * list card on the Analytics tab.
 *
 * Extracted from admin-app-activity.js on 2026-10-15, when the dashboard's
 * own six list cards needed the same thing. A card answers "is anything
 * happening"; it never answers "what happened", because it shows the first
 * eight or ten rows of a list that is longer. This is the rest of the list.
 *
 * Usage:
 *   AdminTablePopup.open({
 *     id: 'bookings',                  // remembers its sort between opens
 *     title: 'Every booking',
 *     subtitle: 'newest first',        // optional, muted, beside the title
 *     cols: [{ key, label, get, show, num }],
 *     rows: [...],
 *     empty: 'Nothing booked yet.'
 *   });
 *
 * A column's `get` returns the value to sort and search on; `show` returns
 * the HTML to print (and is responsible for its own escaping — use
 * AdminTablePopup.esc). `num` right-aligns and sorts numerically. Omit
 * `show` and the escaped `get` value is printed.
 */
(function () {
  "use strict";

  var sortState = {};   // per popup id: {key, dir} — survives close/reopen

  function esc(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  /** "Oct 12, 3:40 PM" from a UTC SQL timestamp. */
  function when(ts) {
    if (!ts) return "";
    var d = new Date(String(ts).replace(" ", "T") + "Z");
    if (isNaN(d.getTime())) return String(ts);
    return d.toLocaleString([], { month: "short", day: "numeric",
                                  hour: "numeric", minute: "2-digit" });
  }

  /** "Oct 12, 2026" from a plain YYYY-MM-DD gig date — parsed as local, so
      a date never slides a day backwards the way new Date('2026-10-12') does. */
  function day(s) {
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(s || ""));
    if (!m) return String(s || "");
    var d = new Date(+m[1], +m[2] - 1, +m[3]);
    return d.toLocaleDateString([], { month: "short", day: "numeric", year: "numeric" });
  }

  function cell(c, r) {
    return c.show ? c.show(r) : esc(c.get(r));
  }

  function sorted(cfg, rows) {
    var st = sortState[cfg.id];
    if (!st) return rows;
    var col = cfg.cols.filter(function (c) { return c.key === st.key; })[0];
    if (!col) return rows;
    var sign = st.dir === "asc" ? 1 : -1;
    return rows.slice().sort(function (a, b) {
      var x = col.get(a), y = col.get(b);
      if (col.num) return (Number(x || 0) - Number(y || 0)) * sign;
      return String(x).localeCompare(String(y), undefined, { numeric: true }) * sign;
    });
  }

  function matches(cfg, r, needle) {
    if (!needle) return true;
    return cfg.cols.some(function (c) {
      return String(c.get(r)).toLowerCase().indexOf(needle) >= 0;
    });
  }

  function close() {
    var ov = document.getElementById("atpOverlay");
    if (ov) {
      if (ov._key) document.removeEventListener("keydown", ov._key);
      ov.remove();
    }
  }

  function draw(cfg) {
    var wrap = document.getElementById("atpTableWrap");
    if (!wrap) return;
    var box = document.getElementById("atpSearch");
    var needle = ((box && box.value) || "").trim().toLowerCase();
    var rows = sorted(cfg, cfg.rows.filter(function (r) {
      return matches(cfg, r, needle);
    }));
    var st = sortState[cfg.id] || {};

    var head = cfg.cols.map(function (c) {
      var arrow = st.key === c.key ? (st.dir === "asc" ? " ▲" : " ▼") : "";
      return '<th data-sort="' + esc(c.key) + '" style="text-align:' +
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
              ';color:var(--text);white-space:nowrap;' +
              (c.num ? "font-variant-numeric:tabular-nums;" : "") +
              '">' + cell(c, r) + "</td>";
          }).join("") + "</tr>";
        }).join("")
      : '<tr><td colspan="' + cfg.cols.length + '" style="padding:18px 10px;' +
        'color:var(--text-gray);">' +
        esc(needle ? "Nothing matches that." : (cfg.empty || "Nothing here yet.")) +
        "</td></tr>";

    wrap.innerHTML = '<table style="width:100%;border-collapse:collapse;font-size:0.76rem;">' +
      "<thead><tr>" + head + "</tr></thead><tbody>" + body + "</tbody></table>";

    var n = document.getElementById("atpCount");
    if (n) n.textContent = rows.length + (rows.length === 1 ? " row" : " rows");
  }

  function open(cfg) {
    close();
    cfg = cfg || {};
    cfg.id = cfg.id || cfg.title || "default";
    cfg.rows = cfg.rows || [];
    cfg.cols = cfg.cols || [];

    var ov = document.createElement("div");
    ov.id = "atpOverlay";
    ov.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,0.75);" +
      "z-index:10030;display:flex;align-items:flex-start;justify-content:center;" +
      "padding:48px 16px 16px;";
    ov.innerHTML =
      '<div style="background:var(--bg,#0f1117);border:1px solid rgba(148,163,184,0.32);' +
      'border-radius:14px;max-width:900px;width:100%;max-height:80vh;display:flex;' +
      'flex-direction:column;box-shadow:0 24px 64px rgba(0,0,0,0.6);overflow:hidden;">' +
        '<div style="display:flex;align-items:center;gap:10px;padding:14px 16px;' +
        'border-bottom:1px solid var(--border);">' +
          '<div style="font-weight:700;font-size:0.9rem;color:var(--text);flex:1;' +
          'min-width:0;">' + esc(cfg.title || "") +
          (cfg.subtitle
            ? ' <span style="color:var(--text-muted);font-weight:600;' +
              'font-size:0.74rem;">' + esc(cfg.subtitle) + "</span>"
            : "") +
          "</div>" +
          '<span id="atpCount" style="color:var(--text-gray);font-size:0.72rem;' +
          'white-space:nowrap;"></span>' +
          '<button id="atpClose" aria-label="Close" style="background:none;border:none;' +
          'color:var(--text-gray);font-size:1.3rem;cursor:pointer;line-height:1;">' +
          "✕</button>" +
        "</div>" +
        '<div style="padding:12px 16px 8px;">' +
          '<input id="atpSearch" type="text" placeholder="Search…" autocomplete="off" ' +
          'style="width:100%;box-sizing:border-box;background:rgba(0,0,0,0.3);' +
          'color:var(--text);border:1px solid var(--border);border-radius:8px;' +
          'padding:9px 11px;font-size:0.85rem;">' +
        "</div>" +
        '<div id="atpTableWrap" style="overflow:auto;flex:1;padding:0 6px 12px;"></div>' +
      "</div>";

    ov.addEventListener("click", function (e) { if (e.target === ov) close(); });
    document.body.appendChild(ov);
    ov._key = function (e) { if (e.key === "Escape") close(); };
    document.addEventListener("keydown", ov._key);

    document.getElementById("atpClose").onclick = close;
    document.getElementById("atpSearch").oninput = function () { draw(cfg); };
    document.getElementById("atpTableWrap").addEventListener("click", function (e) {
      var th = e.target && e.target.closest ? e.target.closest("th[data-sort]") : null;
      if (!th) return;
      var key = th.getAttribute("data-sort");
      var st = sortState[cfg.id];
      sortState[cfg.id] = (st && st.key === key)
        ? { key: key, dir: st.dir === "asc" ? "desc" : "asc" }
        : { key: key, dir: "asc" };
      draw(cfg);
    });

    draw(cfg);
    document.getElementById("atpSearch").focus();
  }

  window.AdminTablePopup = { open: open, close: close, esc: esc, when: when, day: day };
})();
