/**
 * What people actually do inside the app.
 *
 * Page arrivals, tab switches and time on page, for venues and artists alike.
 * Started life on 2026-10-15 as demo-only tracking, to answer whether a
 * prospect had opened the mockup built for them; widened the same day, by
 * decision, to every account: "turn it all on, I want to know what people are
 * doing."
 *
 * Scope is still deliberately narrow. Tabs, not clicks. Which tabs someone
 * opens IS the story -- "they went to Payments" means something very
 * different from "looked at the calendar and left" -- and logging every click
 * would be noisier, heavier and no more informative.
 *
 * What it does NOT collect: no form contents, no keystrokes, no element text
 * beyond a tab's own label, no addresses (the server stores a one-way hash).
 * An admin's own browsing is stored but flagged `is_internal`, so it stays
 * out of the counts by default -- see routes/analytics.py.
 */
(function () {
  "use strict";

  // Whichever entity this page is about. Artist pages carry artist_id, venue
  // pages venue_id; a page with neither (a settings screen, say) still
  // reports, just without an entity attached.
  function entity() {
    var p = new URLSearchParams(window.location.search);
    var v = p.get("venue_id"), a = p.get("artist_id");
    return {
      venue_id: v ? parseInt(v, 10) : null,
      artist_id: a ? parseInt(a, 10) : null,
    };
  }

  // The same key gf-track.js and public-gigs.js use, so one person moving
  // from the public site into the app is ONE session rather than two
  // unrelated halves. Until 2026-10-26 this file sent no session id at all,
  // so in-app events could not be grouped into a visit, could not be tied to
  // the public page view that preceded them, and could not be de-duplicated
  // server-side -- that check keys on the session.
  function sessionId() {
    var k = "gf_session_id";
    try {
      var v = sessionStorage.getItem(k);
      if (!v) {
        v = "sess_" + Math.random().toString(36).slice(2) + Date.now().toString(36);
        sessionStorage.setItem(k, v);
      }
      return v;
    } catch (_) {
      return null;   // private mode: still track, just unsessioned
    }
  }

  function send(type, data) {
    var e = entity();
    try {
      fetch("/api/analytics/track", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        // keepalive so a tab switch that navigates away still reports.
        keepalive: true,
        body: JSON.stringify({
          event_type: type,
          session_id: sessionId(),
          venue_id: e.venue_id,
          artist_id: e.artist_id,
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
  function tabLabel(el) {
    return (el && el.textContent || "").trim().replace(/\s+/g, " ").slice(0, 40);
  }

  document.addEventListener("click", function (e) {
    var t = e.target && e.target.closest ? e.target.closest(".tab, [data-tab]") : null;
    if (!t) return;
    var label = tabLabel(t);
    if (label) send("app_tab", { tab: label });
  }, true);

  /* A DEEP LINK IS SOMEBODY OPENING A TAB (2026-12-01).
   *
   * Only a click reported one, so arriving at `?tab=payments` from an
   * email recorded the page and nothing about which tab was actually on
   * screen. That became a real loss of signal the day Showcases stopped
   * being its own page: a venue's pitch email links to
   * `?tab=showcases`, and before the move that arrival was recorded as
   * `app_page_view: artist-showcases`.
   *
   * The LABEL, resolved off the tab's own button, so a deep-linked
   * arrival and a click are the same string in the data rather than
   * "Showcases" and "showcases" -- the raw query value is only the
   * fallback for a tab whose button this page does not carry.
   *
   * `?tab=` is the convention on both calendar pages (there is no hash
   * handling anywhere in this app), and this fires once on arrival, so
   * it cannot double-count a tab the visitor then clicks. */
  try {
    var want = (new URLSearchParams(window.location.search).get("tab") || "")
                 .trim().slice(0, 40);
    if (want) {
      var btn = document.querySelector('.tab[onclick*="\'' + want + '\'"]')
             || document.querySelector('[data-tab="' + want + '"]');
      send("app_tab", { tab: tabLabel(btn) || want });
    }
  } catch (e) { /* analytics must never be the reason a page fails */ }

  window.addEventListener("pagehide", function () {
    send("app_leave", { seconds: Math.round(performance.now() / 1000) });
  });
})();
