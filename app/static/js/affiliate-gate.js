/**
 * One switch, every affiliate surface.
 *
 * `platform_settings.affiliate_enabled` already stopped the money — clicks,
 * accrual, attribution and quarterly payouts all check it. It did not stop
 * the *promise*: the Affiliates tab, both homepage bullets, the "Affiliate
 * Perk" pitch and the legal section stayed visible and kept offering a
 * commission nobody would ever be paid. Promising and not paying is worse
 * than either state, so this hides them together with the money.
 *
 * Mark any affiliate-only element `data-aff-only` and give it the `hidden`
 * attribute in the markup. Hidden is the DEFAULT and this script only ever
 * REVEALS: if the fetch fails, the request is slow, or the script never
 * loads at all, the page shows nothing about an affiliate program. The
 * opposite default would flash a commission offer on every page load and
 * leave it up whenever the API hiccuped.
 *
 * Pages that need to act on the answer themselves can await
 * `window.affiliateEnabled()`.
 */
(function () {
  "use strict";

  var cached = null;

  function enabled() {
    if (cached) return cached;
    cached = fetch("/api/affiliate/program-settings", { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d) return false;
        // The endpoint returns `enabled` (a real boolean). `affiliate_enabled`
        // is the platform_settings key name and is accepted as a fallback, so
        // this keeps working if the payload is ever renamed back.
        var v = (d.enabled !== undefined) ? d.enabled : d.affiliate_enabled;
        return v === true || v === "true" || v === 1 || v === "1";
      })
      .catch(function () { return false; });   // stay hidden on any failure
    return cached;
  }

  function apply() {
    enabled().then(function (on) {
      if (!on) return;                          // already hidden; nothing to do
      var els = document.querySelectorAll("[data-aff-only]");
      for (var i = 0; i < els.length; i++) els[i].hidden = false;
      document.documentElement.setAttribute("data-affiliate", "on");
    });
  }

  // Markup injected after load (the Recommend modal is built by
  // user-dropdown.js) misses the initial pass, so callers re-apply.
  window.affiliateGateApply = apply;
  window.affiliateEnabled = enabled;

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", apply);
  } else {
    apply();
  }
})();
