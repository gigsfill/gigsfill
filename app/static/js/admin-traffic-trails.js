/**
 * Public Traffic drill-in — the click-through behind the stat bubbles.
 *
 * Every number in the Public Traffic row was a dead end: 1,056 events and
 * no way to ask "who, from where, and what did they do?". Clicking a bubble
 * now opens the same population as visit trails, read top-to-bottom in the
 * order things happened.
 *
 * Named where it can be. A visit behind the login carries the account that
 * produced it (`public_activity.user_id`), so a trail that used to read as
 * "~Frederick, OK \u00b7 Charter \u00b7 Safari / iPhone" now leads with the
 * person. Rows written before that column existed fall back to matching the
 * address hash against `login_events`, which is a guess about a shared
 * address and is labelled "likely" rather than stated.
 *
 * Still honest about its limits: anonymous traffic genuinely has no name,
 * because `public_activity` keeps a salted hash of the address and nothing
 * else identifying. The footer says so rather than leaving the reader
 * wondering whether it's a bug.
 */
(function () {
  "use strict";

  var PANEL_ID = "an-trails-panel";
  // How many event rows a trail shows before it scrolls inside itself. A
  // visitor row merges every session from that browser, so one row can hold
  // weeks of history and would otherwise push every other visitor off the
  // page.
  var EVENTS_BEFORE_SCROLL = 10;
  // Measured, not derived: a rendered row is ~30.5px once the chip's border
  // and line-height are counted. The arithmetic guess of 23 capped the list
  // at seven and a half rows.
  var EVENT_ROW_PX = 31;
  var EVENT_COLORS = {
    page_view:    "#60a5fa",
    city_search:  "#06b6d4",
    filter_apply: "#a78bfa",
    gig_click:    "#34d399",
    home_click:   "#fbbf24",
    home_scroll:  "#9ca3af",
  };

  var current = null;   // the bubble whose trails are showing, if any

  function esc(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // Stored timestamps are UTC with no zone marker, which `new Date()` reads
  // as local — that shifted every trail by the browser's offset before the
  // explicit "Z" was appended here.
  function when(ts) {
    if (!ts) return "";
    var d = new Date(String(ts).replace(" ", "T") + "Z");
    if (isNaN(d.getTime())) return String(ts);
    return d.toLocaleString([], {
      month: "short", day: "numeric",
      hour: "numeric", minute: "2-digit",
    });
  }

  function timeOnly(ts) {
    if (!ts) return "";
    var d = new Date(String(ts).replace(" ", "T") + "Z");
    if (isNaN(d.getTime())) return String(ts);
    return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  }

  function spanMinutes(a, b) {
    var s = new Date(String(a).replace(" ", "T") + "Z").getTime();
    var e = new Date(String(b).replace(" ", "T") + "Z").getTime();
    if (isNaN(s) || isNaN(e) || e <= s) return null;
    var mins = Math.round((e - s) / 60000);
    if (mins < 1) return "under a minute";
    if (mins < 60) return mins + " min";
    return Math.round(mins / 60) + " hr";
  }

  function chip(text, color) {
    return '<span style="display:inline-block;font-size:0.6rem;font-weight:700;' +
      "text-transform:uppercase;letter-spacing:.05em;padding:1px 6px;border-radius:999px;" +
      "background:" + color + '22;color:' + color + ';border:1px solid ' + color + '44;' +
      'white-space:nowrap;">' + esc(text) + "</span>";
  }

  function dayOf(ts) {
    var d = new Date(String(ts || "").replace(" ", "T") + "Z");
    return isNaN(d.getTime()) ? "" : d.toDateString();
  }

  function dateAndTime(ts) {
    if (!ts) return "";
    var d = new Date(String(ts).replace(" ", "T") + "Z");
    if (isNaN(d.getTime())) return String(ts);
    return d.toLocaleString([], {
      month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
    });
  }

  // Visits merged by visitor can span weeks, and a bare "4:17 PM" on every
  // row is then meaningless — so a trail covering more than one day stamps
  // each row with its date. Within a single day the date would be noise, so
  // the time alone is kept.
  function renderEvent(ev, withDate) {
    var color = EVENT_COLORS[ev.event_type] || "#9ca3af";
    var stamp = withDate ? dateAndTime(ev.at) : timeOnly(ev.at);
    return '<div style="display:flex;gap:8px;align-items:baseline;padding:3px 0;">' +
      '<span style="color:var(--text-gray);font-size:0.65rem;min-width:' +
      (withDate ? "104" : "54") + "px;" +
      'font-variant-numeric:tabular-nums;white-space:nowrap;">' + esc(stamp) + "</span>" +
      '<span style="min-width:92px;">' + chip(String(ev.event_type || "").replace(/_/g, " "), color) + "</span>" +
      '<span style="color:var(--text-white);font-size:0.72rem;">' + esc(ev.headline) +
      (ev.detail ? '<span style="color:var(--text-gray);"> — ' + esc(ev.detail) + "</span>" : "") +
      "</span></div>";
  }

  // The identity line. Two grades, and the wording draws the line between
  // them: `signed_in` is the account that made the request, `same_device` is
  // whoever logged in from the same address hash — right building, possibly
  // the wrong person in it, so it reads "likely" and says why on hover.
  function renderVisitor(v) {
    if (!v) return "";
    var certain = v.how === "signed_in";
    var label = (v.name || v.email || "Account #" + v.user_id);
    var title = certain
      ? "Signed in as this account when the events were recorded"
      : "No account recorded on these events \u2014 but this account logged in " +
        "from the same address" + (v.login_at ? " on " + dateAndTime(v.login_at) : "") +
        ". A shared address can name the wrong person.";

    var bits = '<span style="color:' + (certain ? "var(--text-white)" : "var(--text-gray)") +
      ';font-weight:' + (certain ? "700" : "600") + ';font-size:0.76rem;">' +
      (certain ? "" : "likely ") + esc(label) + "</span>";
    if (v.email) {
      bits += '<a href="mailto:' + esc(v.email) + '" style="color:var(--cyan);' +
        'font-size:0.7rem;text-decoration:none;">' + esc(v.email) + "</a>";
    }
    if (v.is_admin) bits += chip("admin", "#fbbf24");
    if (!certain) bits += chip("inferred", "#9ca3af");
    // A second account on the same trail means a shared browser, which is
    // worth seeing rather than silently picking one.
    if (v.also && v.also.length) {
      bits += '<span style="color:var(--text-gray);font-size:0.66rem;">also ' +
        esc(v.also.join(", ")) + "</span>";
    }
    return '<div title="' + esc(title) + '" style="display:flex;gap:8px;' +
      'align-items:baseline;flex-wrap:wrap;margin-bottom:5px;padding-bottom:5px;' +
      'border-bottom:1px solid rgba(6,182,212,0.15);">' +
      '<span style="font-size:0.78rem;">\ud83d\udc64</span>' + bits + "</div>";
  }

  function renderTrail(t) {
    var meta = [];
    // Three grades of certainty, and the wording says which you're reading:
    // a city someone typed into the search is a fact about intent; a city
    // derived from their address is a good guess about the metro and often
    // wrong about the suburb; a timezone is only a region.
    if (t.location) meta.push("📍 " + esc(t.location));
    else if (t.geo_place) meta.push("📍 ~" + esc(t.geo_place));
    else if (t.timezone) meta.push("🕐 " + esc(t.timezone) +
      (t.locale_country ? " · " + esc(t.locale_country) : ""));
    else if (t.locale_country) meta.push(esc(t.locale_country));
    // The network is the only thing that gives away a crawler wearing a
    // normal browser's user-agent.
    if (t.network) meta.push(esc(t.network));
    var dev = t.device ? esc(t.device) : "";
    if (t.device_class) dev += (dev ? " · " : "") + esc(t.device_class);
    if (dev) meta.push(dev);
    // A campaign beats a bare referrer: the click id proves which platform's
    // link they followed even when the referrer is generic.
    if (t.campaign) meta.push(esc(t.campaign));
    if (t.came_from) meta.push("came from " + esc(t.came_from));
    else if (t.landed_on) meta.push("on " + esc(t.landed_on));
    var dur = spanMinutes(t.started_at, t.last_at);
    if (dur) meta.push(dur);
    if (t.session_count > 1) meta.push("returned — " + t.session_count + " visits");

    // Trails are sorted by most recent activity, so that is the date the
    // header leads with. A trail that also started on an earlier day says
    // when — "returned — 4 visits" is only useful next to how long they've
    // been coming back.
    var multiDay = dayOf(t.started_at) !== dayOf(t.last_at);
    var heading = esc(when(t.last_at)) +
      (multiDay ? '<span style="color:var(--text-gray);font-weight:400;"> · since ' +
                  esc(when(t.started_at)) + "</span>" : "");

    // Newest first inside the trail too. A single visitor's row can hold
    // weeks of their own history, and the ten rows that fit before the
    // scroll must be the ten that just happened — oldest-first would show
    // their first ever page view and hide everything since.
    var events = t.events.slice().reverse();
    var scrolls = events.length > EVENTS_BEFORE_SCROLL;

    return '<div style="border:1px solid rgba(6,182,212,0.18);background:rgba(6,182,212,0.04);' +
      'border-radius:8px;padding:10px 12px;margin-bottom:8px;">' +
      // Who, before when: the name is what the reader is scanning for, and a
      // trail nobody can name renders exactly as it did before.
      renderVisitor(t.visitor) +
      '<div style="display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;' +
      'align-items:baseline;margin-bottom:6px;">' +
        '<span style="color:var(--cyan);font-weight:700;font-size:0.74rem;">' +
          heading + "</span>" +
        '<span style="color:var(--text-gray);font-size:0.66rem;">' +
          meta.join(" · ") + " · " + t.event_count +
          " event" + (t.event_count === 1 ? "" : "s") +
          (scrolls ? " (newest " + EVENTS_BEFORE_SCROLL + " shown — scroll for more)" : "") +
          "</span>" +
      "</div>" +
      '<div style="' + (scrolls
        ? "max-height:" + (EVENTS_BEFORE_SCROLL * EVENT_ROW_PX) + "px;overflow-y:auto;" +
          "padding-right:4px;border-top:1px solid rgba(255,255,255,0.05);" +
          "border-bottom:1px solid rgba(255,255,255,0.05);"
        : "") + '">' +
      events.map(function (ev) { return renderEvent(ev, multiDay); }).join("") +
      "</div></div>";
  }

  function renderPanel(data, title) {
    var head = '<div style="display:flex;justify-content:space-between;align-items:baseline;' +
      'gap:10px;flex-wrap:wrap;margin-bottom:10px;">' +
      '<div style="font-size:0.78rem;font-weight:700;color:var(--text-white);">' +
        esc(title) +
        '<span style="color:var(--text-gray);font-weight:400;"> — showing ' + data.shown +
        " of " + data.total_groups + " " +
        (data.group_by === "visitor" ? "visitors" : "visits") + "</span></div>" +
      '<button type="button" id="an-trails-close" style="background:none;border:1px solid ' +
      'rgba(255,255,255,0.18);color:var(--text-gray);border-radius:6px;padding:3px 10px;' +
      'font-size:0.68rem;cursor:pointer;">Close</button></div>';

    var body = data.trails.length
      ? data.trails.map(renderTrail).join("")
      : '<p style="color:var(--text-gray);font-size:0.72rem;margin:0;">' +
        "Nothing recorded in this window yet.</p>";

    var notes = [];
    if (data.bots_hidden) {
      notes.push(data.bots_hidden + " bot/crawler " +
        (data.bots_hidden === 1 ? "visit" : "visits") + " hidden");
    }
    var named = (data.trails || []).filter(function (t) { return t.visitor; }).length;
    if (named) {
      notes.push(named + " of " + (data.trails || []).length +
        " named \u2014 a visit behind the login carries its account; " +
        "\"likely\" means no account was recorded on the events and the name comes " +
        "from a login on the same address, which a household or office can share");
    }
    notes.push("Signed-out visitors stay anonymous by design \u2014 no name or IP address is stored. " +
      "The address is resolved to a city and network at the moment of the visit and then discarded; " +
      "only a one-way hash is kept. A derived city is marked ~ because it's a guess at the metro area.");

    return head + body +
      '<p style="color:var(--text-gray);font-size:0.64rem;margin:8px 0 0;line-height:1.5;">' +
      esc(notes.join(" · ")) + "</p>";
  }

  function get(url) {
    if (typeof window.apiGetSafe === "function") return window.apiGetSafe(url);
    return fetch(url, { credentials: "same-origin" }).then(function (r) {
      if (!r.ok) {
        return r.json().catch(function () { return {}; }).then(function (b) {
          throw new Error(b.detail || "Request failed (" + r.status + ")");
        });
      }
      return r.json();
    });
  }

  function close(panel) {
    panel.style.display = "none";
    panel.innerHTML = "";
    if (current) { current.classList.remove("active"); current = null; }
  }

  function open(stat) {
    var panel = document.getElementById(PANEL_ID);
    if (!panel) return;

    // Clicking the open bubble again closes it, so the panel never has to be
    // dismissed from somewhere else on the page.
    if (current === stat) { close(panel); return; }
    if (current) current.classList.remove("active");
    current = stat;
    stat.classList.add("active");

    var period = stat.getAttribute("data-trail-period") || "all";
    var evType = stat.getAttribute("data-trail-event") || "";
    var group = stat.getAttribute("data-trail-group") || "session";
    var title = stat.getAttribute("data-trail-title") || "Visits";

    var qs = ["group_by=" + encodeURIComponent(group), "limit=60"];
    if (period && period !== "all") qs.push("period=" + encodeURIComponent(period));
    if (evType) qs.push("event_type=" + encodeURIComponent(evType));

    panel.style.display = "";
    panel.className = "content-card";
    panel.style.padding = "14px";
    panel.innerHTML = '<p style="color:var(--text-gray);font-size:0.72rem;margin:0;">Loading visits…</p>';
    panel.scrollIntoView({ behavior: "smooth", block: "nearest" });

    get("/api/analytics/stats/trails?" + qs.join("&")).then(function (data) {
      if (current !== stat) return;   // a different bubble was clicked mid-flight
      panel.innerHTML = renderPanel(data, title);
    }).catch(function (err) {
      if (current !== stat) return;
      panel.innerHTML = '<p style="color:#f87171;font-size:0.72rem;margin:0;">' +
        esc(err && err.message ? err.message : "Couldn't load visit details.") + "</p>";
    });
  }

  // Delegated, because the Analytics tab is re-rendered on refresh and
  // per-element handlers would be lost each time.
  document.addEventListener("click", function (e) {
    var panel = document.getElementById(PANEL_ID);
    if (panel && e.target && e.target.id === "an-trails-close") {
      close(panel);
      return;
    }
    var stat = e.target && e.target.closest ? e.target.closest("[data-trail-group]") : null;
    if (stat) open(stat);
  });
})();
