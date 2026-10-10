/**
 * The header video on a public profile.
 *
 * Sits over the hero image, never instead of it. The image stays as the
 * poster and as the fallback, so the band is never blank while a video
 * decodes and never empty if one fails to load — which is the one thing
 * the reference implementation we looked at (dropcue.app) gets wrong: no
 * poster, so their header is empty until the file arrives.
 *
 * Silent, looping, muted and playsinline, because that is the only
 * combination every browser will autoplay. Nothing here ever asks for
 * sound.
 */
(function () {
  "use strict";

  /**
   * @param {Object} entity   the profile payload (artist or venue)
   * @param {Object} opts     {videoId, heroId}
   */
  window.gfHeroVideo = function (entity, opts) {
    opts = opts || {};
    if (!entity) return;

    // Drift on the still. Costs nothing — no upload, no transcode, no extra
    // bytes — so it runs whether or not a video is also set; a video simply
    // covers it. The animation scales from the profile's own zoom setting
    // upward, because starting from 1.0 would throw away a chosen crop.
    var bg = document.getElementById(opts.heroId || "v2HeroBg");
    var z = (entity.hero_zoom == null) ? 1 : Math.max(1, Math.min(4, Number(entity.hero_zoom)));
    if (bg && Number(entity.hero_motion) === 1) {
      bg.style.setProperty("--hero-z", String(z));
      // 18% travel, same as the reference clip. 12% read as "is that even
      // moving?" on a wide band.
      bg.style.setProperty("--hero-z-max", String(Math.round(z * 1.18 * 1000) / 1000));
      // The inline transform the still sets would beat the keyframes.
      bg.style.transform = "";
      bg.classList.add("v2-drift");
    }

    var vid = document.getElementById(opts.videoId || "v2HeroVideo");
    if (!vid || !entity.hero_video_path) return;

    // Someone who has asked their system to reduce motion should not get a
    // looping clip. They keep the still image, which is the whole point of
    // the poster being a real photo rather than a frame grab.
    var still = false;
    try {
      still = window.matchMedia &&
              window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    } catch (_) {}
    if (still) return;

    // Match the framing the profile owner chose for the still. The image
    // uses background-position + a scale transform; object-position is the
    // same idea for a video.
    var fx = (entity.hero_focal_x == null) ? 50 : Number(entity.hero_focal_x);
    var fy = (entity.hero_focal_y == null) ? 50 : Number(entity.hero_focal_y);
    var z = (entity.hero_zoom == null) ? 1 : Math.max(1, Math.min(4, Number(entity.hero_zoom)));
    vid.style.objectPosition = fx + "% " + fy + "%";
    vid.style.transformOrigin = fx + "% " + fy + "%";
    vid.style.transform = (z > 1) ? "scale(" + z + ")" : "none";

    if (entity.hero_video_poster) vid.poster = entity.hero_video_poster;
    vid.muted = true;              // set before play(), or iOS refuses
    vid.loop = true;
    vid.playsInline = true;
    vid.src = entity.hero_video_path;

    // Only reveal once there are real frames to show. Until then the hero
    // image underneath is what's on screen, so there is no flash of black.
    vid.addEventListener("loadeddata", function () {
      vid.hidden = false;
      var p = vid.play();
      if (p && typeof p.catch === "function") {
        // A refused autoplay is not a failure worth surfacing — the poster
        // and the image beneath it are already a finished-looking header.
        p.catch(function () { vid.hidden = false; });
      }
    }, { once: true });

    vid.addEventListener("error", function () { vid.hidden = true; }, { once: true });
    vid.load();
  };
})();
