/**
 * Who signed in, and what they opened once inside.
 *
 * Two sources, because neither answers it alone: `login_events` (every
 * successful login — `users.last_login` keeps only the latest, so it cannot
 * tell you whether somebody came back) and the `app_*` rows in
 * `public_activity` (page arrivals and tab switches).
 *
 * Grouped by account-per-day rather than listed as raw events: a venue owner
 * who clicks six tabs is one visit, and a flat event log buries that.
 */
(function () {
  "use strict";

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

  function row(left, right, dim) {
    return '<div style="display:flex;gap:10px;align-items:baseline;padding:5px 0;' +
      'border-bottom:1px solid rgba(255,255,255,0.05);font-size:0.76rem;">' +
      '<span style="flex:1 1 auto;min-width:0;color:' + (dim ? "var(--text-gray)" : "var(--text-white)") + ';">' +
      left + "</span>" +
      '<span style="flex:0 0 auto;color:var(--text-muted);font-size:0.7rem;white-space:nowrap;">' +
      right + "</span></div>";
  }

  function render(d) {
    var box = document.getElementById("appActivityBody");
    if (!box) return;
    var html = "";

    html += '<div style="font-size:0.7rem;text-transform:uppercase;letter-spacing:.06em;' +
            'color:var(--text-gray);font-weight:700;margin-bottom:4px;">Signed in</div>';
    if (!(d.logins || []).length) {
      html += '<p style="margin:0 0 14px;color:var(--text-gray);font-size:0.76rem;">' +
              "Nobody has signed in during this window.</p>";
    } else {
      html += (d.logins || []).slice(0, 12).map(function (l) {
        var name = ((l.first_name || "") + " " + (l.last_name || "")).trim();
        return row(esc(name || l.email) +
                   (name ? ' <span style="color:var(--text-muted);">' + esc(l.email) + "</span>" : "") +
                   (l.is_admin ? ' <span style="color:#a78bfa;font-size:0.66rem;">you</span>' : ""),
                   esc(when(l.created_at)) + " · " + esc(device(l.user_agent)));
      }).join("");
      html += '<div style="height:14px;"></div>';
    }

    html += '<div style="font-size:0.7rem;text-transform:uppercase;letter-spacing:.06em;' +
            'color:var(--text-gray);font-weight:700;margin-bottom:4px;">Inside the app</div>';
    if (!(d.sessions || []).length) {
      html += '<p style="margin:0 0 14px;color:var(--text-gray);font-size:0.76rem;">' +
              "No in-app activity recorded yet.</p>";
    } else {
      html += (d.sessions || []).slice(0, 15).map(function (s) {
        return row(esc(s.who) +
                   (Number(s.is_internal) ? ' <span style="color:var(--text-muted);' +
                     'font-size:0.66rem;">(you)</span>' : ""),
                   s.events + " event" + (s.events === 1 ? "" : "s") + " · " +
                   esc(when(s.last_seen)));
      }).join("");
      html += '<div style="height:14px;"></div>';
    }

    if ((d.tabs || []).length) {
      html += '<div style="font-size:0.7rem;text-transform:uppercase;letter-spacing:.06em;' +
              'color:var(--text-gray);font-weight:700;margin-bottom:4px;">' +
              "Most-opened tabs</div>";
      html += (d.tabs || []).map(function (t) {
        return row(esc(t.tab), t.n + "×", true);
      }).join("");
    }

    box.innerHTML = html;
  }

  async function load() {
    var box = document.getElementById("appActivityBody");
    if (!box) return;
    try {
      render(await window.apiGetSafe("/api/analytics/admin/app-activity?days=14"));
    } catch (e) {
      box.innerHTML = '<p style="margin:0;color:#f87171;font-size:0.78rem;">' +
        esc((e && e.message) || "Couldn't load that.") + "</p>";
    }
  }

  document.addEventListener("click", function (e) {
    if (e.target && e.target.id === "appActivityRefresh") load();
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", load);
  } else {
    load();
  }
})();
