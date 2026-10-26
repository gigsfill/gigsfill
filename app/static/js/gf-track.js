/**
 * Anonymous public-traffic tracking.
 *
 * Extracted from public-gigs.js so the homepage can use it too — until
 * 2026-10-09 every tracked page_view came from the public gigs pages, so
 * "who is looking at the homepage?" had no data behind it at all.
 *
 * Deliberately anonymous. The server hashes the caller's IP (salted SHA-256,
 * truncated) and never stores the raw address, which is what keeps this out
 * of GDPR/CCPA personal-data territory. Nothing here identifies a person —
 * it answers "how many, from where, arriving from what, and what did they
 * do", which is the question a founder actually has.
 *
 * Fire-and-forget by contract: tracking must never break a page or slow one
 * down, so every failure is swallowed.
 */
(function () {
  "use strict";

  function sessionId() {
    try {
      var k = "gf_session_id";
      var id = sessionStorage.getItem(k);
      if (!id) {
        id = "sess_" + Math.random().toString(36).substring(2, 15) + Date.now().toString(36);
        sessionStorage.setItem(k, id);
      }
      return id;
    } catch (_) {
      // Private mode / blocked storage: still track, just without a session
      // thread. A visit with no session is better than no visit at all.
      return null;
    }
  }

  window.gfTrack = function (eventType, data) {
    try {
      var body = { event_type: eventType, session_id: sessionId() };
      var d = data || {};

      // Where the visitor actually came from. The server also records a
      // `referrer` column, but that is filled from the Referer header of
      // this POST — i.e. the page the event fired on, never the traffic
      // source. Only document.referrer answers "how did they find us", so
      // page views carry it explicitly.
      if (eventType === "page_view" && d.referrer === undefined) {
        try {
          var ref = document.referrer || "";
          // A self-referrer is not a traffic source. The service worker
          // re-navigates the main frame after serving its cached copy, so the
          // SECOND page_view of one visit cites this very page as where the
          // visitor came from. Noise on its own, and it also made the payload
          // differ from the first event just enough to slip past the server
          // de-duplication -- one visit, two page_views. 2026-10-26.
          var here = location.origin + location.pathname;
          if (ref && ref.split("?")[0].split("#")[0] !== here) {
            d.referrer = ref;
          }
        } catch (_) {}
      }

      // The browser's own timezone and language. Coarse, free, needs no IP
      // lookup, and is never wrong about itself — for a homepage visitor
      // with no city search to go on, this is the only region signal there
      // is. A timezone is a region, not a city; the admin panel labels it
      // that way rather than passing it off as a location.
      if (eventType === "page_view") {
        try {
          if (d.tz === undefined) {
            d.tz = Intl.DateTimeFormat().resolvedOptions().timeZone || undefined;
          }
          if (d.lang === undefined) d.lang = navigator.language || undefined;
        } catch (_) {}
      }
      // The endpoint takes city/state/venue_id/artist_id/gig_id as columns
      // and everything else as free-form event_data.
      ["city", "state", "venue_id", "artist_id", "gig_id"].forEach(function (k) {
        if (d[k] !== undefined && d[k] !== null) { body[k] = d[k]; delete d[k]; }
      });
      if (Object.keys(d).length) body.event_data = d;

      fetch("/api/analytics/track", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
        keepalive: true,   // survives the navigation that often follows a click
      }).catch(function () {});
    } catch (_) { /* never let tracking break the page */ }
  };

  // Auto-report arrival when the page declares a name on the script tag:
  //
  //   <script src="/app/static/js/gf-track.js?v=4" data-page="contract_sign"></script>
  //
  // This file only ever DEFINED window.gfTrack; every page had to remember to
  // call it, and most never did -- which is how seven pages ended up with no
  // tracking at all. Declaring the name on the tag makes arrival the default
  // rather than something to remember. A page that wants to report anything
  // else still calls window.gfTrack itself. 2026-10-26.
  try {
    var _tag = document.currentScript ||
               document.querySelector('script[src*="gf-track.js"][data-page]');
    var _page = _tag && _tag.getAttribute("data-page");
    if (_page) {
      var _fire = function () { window.gfTrack("page_view", { page: _page }); };
      if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", _fire);
      } else {
        _fire();
      }
    }
  } catch (_) { /* tracking must never break the page */ }
})();
