/**
 * "View all" for the Analytics tab's list cards.
 *
 * The cards themselves are rendered by admin-init.js from the dashboard
 * payload, where every one of these queries carries a LIMIT 8 or LIMIT 10.
 * That is the right amount for a card and the wrong amount for a question —
 * "has this venue booked anyone besides the two I know about" cannot be
 * answered from a top-eight list. Clicking View all fetches the untruncated
 * list from /api/analytics/admin/top-lists and hands it to AdminTablePopup.
 *
 * Fetched on first click, not on page load: the dashboard call is already
 * heavy and most visits never open one of these.
 *
 * Each view declares its own columns once, so the popup's table, its search
 * and its sorting can never disagree about what a column means.
 */
(function () {
  "use strict";

  var P = window.AdminTablePopup;
  var esc = P.esc, when = P.when, day = P.day;

  var cache = null;      // the whole payload, all five lists
  var loading = null;    // in-flight promise, so a double-click fetches once

  /* Three states (2026-11-20). `Number(v || 0)` printed "$0" for both a
     charity night and a gig nobody had priced, in the admin column used to
     spot venues routing pay off-platform -- the one place the difference is
     the whole signal. Whole dollars here on purpose: this is a scan-the-
     column list, not a receipt. */
  function money(v) {
    if (v === null || v === undefined || v === "" || isNaN(Number(v))) {
      return (window.GF_PAY_TBD || "TBD");
    }
    return "$" + Number(v).toLocaleString("en-US", { maximumFractionDigits: 0 });
  }

  /** Demo venues and placeholder acts are real rows in these lists; marking
      them keeps "Most Active Venues" honest about what is a real booking. */
  function testFlag(r) {
    return Number(r.is_test)
      ? ' <span style="color:#f59e0b;font-size:0.62rem;font-weight:700;">DEMO</span>'
      : "";
  }

  function place(r) {
    return r.city ? r.city + (r.state ? ", " + r.state : "") : "";
  }

  var VIEWS = {
    bookings: {
      title: "Every booking",
      subtitle: "one row per booked slot, newest first",
      rows: function (d) { return d.bookings || []; },
      empty: "Nothing has been booked yet.",
      cols: [
        { key: "booked_at", label: "Booked", get: function (r) { return r.booked_at || ""; },
          show: function (r) { return esc(when(r.booked_at)); } },
        { key: "date", label: "Gig date", get: function (r) { return r.date || ""; },
          show: function (r) { return esc(day(r.date)); } },
        { key: "artist_name", label: "Artist", get: function (r) { return r.artist_name || ""; } },
        { key: "venue_name", label: "Venue", get: function (r) { return r.venue_name || ""; },
          show: function (r) { return esc(r.venue_name || "") + testFlag(r); } },
        { key: "place", label: "Where", get: place },
        { key: "pay", label: "Pay", num: true, get: function (r) { return Number(r.pay || 0); },
          show: function (r) { return esc(money(r.pay)); } },
      ],
    },
    artists: {
      title: "Artists by bookings",
      subtitle: "every artist with at least one",
      rows: function (d) { return d.artists || []; },
      empty: "No artist has been booked yet.",
      cols: [
        { key: "bookings", label: "Bookings", num: true,
          get: function (r) { return Number(r.bookings || 0); } },
        { key: "name", label: "Artist", get: function (r) { return r.name || ""; },
          show: function (r) { return esc(r.name || "") + testFlag(r); } },
        { key: "place", label: "Based in", get: place },
        { key: "last_gig", label: "Latest gig", get: function (r) { return r.last_gig || ""; },
          show: function (r) { return esc(day(r.last_gig)); } },
      ],
    },
    venues: {
      title: "Venues by bookings",
      subtitle: "every venue with at least one",
      rows: function (d) { return d.venues || []; },
      empty: "No venue has booked anyone yet.",
      cols: [
        { key: "bookings", label: "Bookings", num: true,
          get: function (r) { return Number(r.bookings || 0); } },
        { key: "venue_name", label: "Venue", get: function (r) { return r.venue_name || ""; },
          show: function (r) { return esc(r.venue_name || "") + testFlag(r); } },
        { key: "place", label: "Where", get: place },
        { key: "last_gig", label: "Latest gig", get: function (r) { return r.last_gig || ""; },
          show: function (r) { return esc(day(r.last_gig)); } },
      ],
    },
    signups: {
      title: "Every account",
      subtitle: "newest first",
      rows: function (d) { return d.signups || []; },
      empty: "No accounts yet.",
      cols: [
        { key: "created_at", label: "Joined", get: function (r) { return r.created_at || ""; },
          show: function (r) { return esc(when(r.created_at)); } },
        { key: "email", label: "Email", get: function (r) { return r.email || ""; } },
        { key: "name", label: "Name", get: function (r) { return r.name || ""; } },
        { key: "role", label: "Role", get: function (r) { return r.role || ""; },
          show: function (r) {
            var c = r.role === "artist" ? "#06b6d4"
                  : r.role === "venue"  ? "#f59e0b" : "#6b7280";
            return '<span style="color:' + c + ';font-weight:600;text-transform:uppercase;' +
                   'font-size:0.65rem;">' + esc(r.role || "") + "</span>";
          } },
        { key: "email_verified", label: "Verified", get: function (r) { return Number(r.email_verified || 0); },
          show: function (r) {
            return Number(r.email_verified)
              ? '<span style="color:#10b981;">yes</span>'
              : '<span style="color:#f87171;">no</span>';
          } },
        { key: "last_login", label: "Last seen", get: function (r) { return r.last_login || ""; },
          show: function (r) {
            return r.last_login ? esc(when(r.last_login))
              : '<span style="color:var(--text-muted);">never</span>';
          } },
      ],
    },
    cities: {
      title: "Where people are searching",
      subtitle: "city searches, last 30 days",
      rows: function (d) { return d.cities || []; },
      empty: "Nobody has run a search yet.",
      cols: [
        { key: "searches", label: "Searches", num: true,
          get: function (r) { return Number(r.searches || 0); } },
        { key: "city", label: "City", get: function (r) { return r.city || ""; } },
        { key: "state", label: "State", get: function (r) { return r.state || ""; } },
        { key: "last_search", label: "Most recent", get: function (r) { return r.last_search || ""; },
          show: function (r) { return esc(when(r.last_search)); } },
      ],
    },
  };

  function load() {
    if (cache) return Promise.resolve(cache);
    if (loading) return loading;
    loading = window.apiGetSafe("/api/analytics/admin/top-lists?limit=5000")
      .then(function (d) { cache = d; loading = null; return d; })
      .catch(function (e) { loading = null; throw e; });
    return loading;
  }

  function openView(head) {
    var view = head && head.getAttribute("data-viewall");
    var cfg = VIEWS[view];
    if (!cfg) return;

    // Only the arrow gets the loading state. Writing to the header itself
    // would erase the icon, the title and the row count along with it.
    var arrow = head.querySelector(".an-va");
    var was = arrow ? arrow.innerHTML : "";
    if (arrow) arrow.innerHTML = "loading\u2026";

    load().then(function (d) {
      if (arrow) arrow.innerHTML = was;
      P.open({
        id: view,
        title: cfg.title,
        subtitle: cfg.subtitle,
        cols: cfg.cols,
        rows: cfg.rows(d),
        empty: cfg.empty,
      });
    }).catch(function (e) {
      if (arrow) arrow.innerHTML = was;
      alert((e && e.message) || "Couldn\u2019t load that list.");
    });
  }

  function trigger(e) {
    return e.target && e.target.closest ? e.target.closest("[data-viewall]") : null;
  }

  document.addEventListener("click", function (e) {
    var head = trigger(e);
    if (!head) return;
    e.preventDefault();
    openView(head);
  });

  // The headers carry role="button" and tabindex="0", so they have to answer
  // the keyboard too.
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Enter" && e.key !== " ") return;
    var head = trigger(e);
    if (!head) return;
    e.preventDefault();
    openView(head);
  });
})();
