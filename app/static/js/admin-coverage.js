/**
 * The demand map: towns people asked for and GigsFill isn't in yet.
 *
 * Every row began as somebody searching a named city, finding nothing, and
 * choosing to leave an email anyway. That is a stronger signal than a page
 * view — it is a person saying "come here" — and it was write-only until
 * now, readable only from a SQL prompt.
 *
 * Grouped by town rather than listed by date, because the actionable unit
 * is a place: three people asking for Ojai is a reason to go to Ojai, and a
 * chronological list buries that.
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
    return d.toLocaleDateString([], { month: "short", day: "numeric" });
  }

  function place(t) {
    var city = (t.city || "").trim(), state = (t.state || "").trim();
    if (city && state) return city + ", " + state.toUpperCase();
    return city || state.toUpperCase() || "(no town given)";
  }

  function render(data) {
    var box = document.getElementById("coverageBody");
    if (!box) return;
    var towns = data.towns || [], reqs = data.requests || [];

    if (!towns.length) {
      box.innerHTML = '<p style="margin:0;color:var(--text-gray);">' +
        "Nobody has asked yet. This fills in when someone searches a town with no gigs " +
        "and leaves their email.</p>";
      return;
    }

    var rows = towns.map(function (t) {
      var people = Number(t.people) || 0;
      var venues = Number(t.venues) || 0;
      return '<div style="display:flex;gap:10px;align-items:baseline;padding:6px 0;' +
        'border-bottom:1px solid rgba(255,255,255,0.05);">' +
        '<span style="flex:0 0 auto;min-width:2.2rem;font-weight:800;color:var(--cyan);' +
        'font-variant-numeric:tabular-nums;">' + people + "</span>" +
        '<span style="flex:1 1 auto;color:var(--text-white);">' + esc(place(t)) +
        // A venue asking is worth far more than an artist asking, so it is
        // called out rather than folded into the count.
        (venues ? ' <span style="color:#34d399;font-weight:700;font-size:0.7rem;">' +
                  venues + " venue" + (venues === 1 ? "" : "s") + "</span>" : "") +
        "</span>" +
        '<span style="flex:0 0 auto;color:var(--text-muted);font-size:0.7rem;">last ' +
        esc(when(t.latest)) + "</span></div>";
    }).join("");

    var emails = reqs.slice(0, 12).map(function (r) {
      return '<div style="padding:3px 0;color:var(--text-gray);">' +
        '<span style="color:var(--text-white);">' + esc(r.email) + "</span> · " +
        esc(place(r)) + (r.role ? " · " + esc(r.role) : "") +
        ' <span style="color:var(--text-muted);">' + esc(when(r.created_at)) + "</span></div>";
    }).join("");

    box.innerHTML = rows +
      '<div style="margin-top:12px;font-size:0.7rem;text-transform:uppercase;' +
      'letter-spacing:.06em;color:var(--text-gray);font-weight:700;">Who asked</div>' +
      '<div style="margin-top:5px;font-size:0.73rem;">' + emails + "</div>" +
      (reqs.length > 12
        ? '<div style="margin-top:6px;color:var(--text-muted);font-size:0.7rem;">' +
          "+ " + (reqs.length - 12) + " more</div>"
        : "");
  }

  async function load() {
    var box = document.getElementById("coverageBody");
    if (!box) return;
    try {
      render(await window.apiGetSafe("/api/coverage/requests"));
    } catch (e) {
      box.innerHTML = '<p style="margin:0;color:#f87171;">' +
        esc((e && e.message) || "Couldn't load that.") + "</p>";
    }
  }

  document.addEventListener("click", function (e) {
    if (e.target && e.target.id === "covRefresh") load();
  });

  // The Analytics tab is rendered once on load; this lives inside it.
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", load);
  } else {
    load();
  }
})();
