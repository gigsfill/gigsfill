/**
 * Venue profile — redesign, 2026-10-01.
 *
 * The artist-side counterpart shipped first; this mirrors its structure
 * (one scroll, anchored nav, calendar in a modal, context-aware action)
 * with one addition that is the real point of the page.
 *
 * GigsFill already collects stage width and depth, PA, whether there's a
 * sound engineer, lighting, load-in notes, arrival window, typical pay and
 * bar/food tabs — and the old profile showed none of it. That data is
 * exactly what an artist decides on, so it leads here as a spec block.
 *
 * It stays behind the existing artist-only gate in
 * /api/venues/{id}/public. That gate is a deliberate audit fix (an
 * anonymous scraper could otherwise harvest every venue's ops catalogue),
 * so this renders what the server chose to send rather than asking for
 * more.
 */
(function () {
  "use strict";

  var esc = window.esc || function (s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  };

  // Belt and braces with the inline guard in <head>: content loads async,
  // so the page grows after first paint and the browser can shift the
  // viewport again. On a reload we pin the top; a hash followed from a
  // shared link is a fresh navigation and still scrolls to its section.
  var _navEntry = (performance.getEntriesByType &&
                   performance.getEntriesByType("navigation")[0]) || null;
  var _isReload = _navEntry ? _navEntry.type === "reload"
                            : (performance.navigation && performance.navigation.type === 1);

  function v2PinTop() {
    if (!_isReload && window.location.hash) return;   // honour a shared link
    window.scrollTo(0, 0);
  }
  v2PinTop();
  window.addEventListener("load", v2PinTop);

  var params = new URLSearchParams(window.location.search);
  // window._VANITY is injected by the slug resolver for pretty URLs like
  // gigsfill.com/venuedemo, which carry no query string. It takes
  // precedence over ?venue_id=N.
  var venueId = (window._VANITY && window._VANITY.type === "venue"
                   ? window._VANITY.id : null)
                || params.get("venue_id");

  // Report the visit. This call went missing in a refactor: the page kept
  // loading gf-analytics.js but nothing called it, so public profile views
  // stopped being tagged after 2026-10-01 and a visit from a vanity URL like
  // /fridayspast showed up only as an untagged app_page_view. Fired as soon
  // as the id is known, not after the profile loads, so a slow fetch cannot
  // lose it. 2026-10-19.
  if (venueId && typeof window.gfTrackPageView === "function") {
    window.gfTrackPageView("venue_profile", {
      venue_id: parseInt(venueId, 10) || null,
    });
  }

  var SECTIONS = [
    // An anchor like the rest. It was an action because the calendar lived
    // in a modal; it is on the page now (2026-10-04).
    { id: "sec-calendar", label: "Calendar" },
    { id: "sec-specs",   label: "The Room" },
    { id: "sec-photos",  label: "Photos" },
    { id: "sec-watch",   label: "Video" },
    { id: "sec-about",   label: "About" },
    { id: "sec-dates",   label: "Gigs" },
    { id: "sec-reviews", label: "Reviews" },
    { id: "sec-contact", label: "Contact" }
  ];
  var present = {};

  function $(id) { return document.getElementById(id); }
  function show(id, on) { var el = $(id); if (el) el.style.display = on ? "" : "none"; }

  async function getJSON(url) {
    try {
      var r = await fetch(url, { credentials: "include" });
      if (!r.ok) return null;
      return await r.json();
    } catch (e) { return null; }
  }

  // ── hero ────────────────────────────────────────────────────────────
  function renderHero(v, media) {
    var name = v.venue_name || "Venue";
    document.title = name + " – GigsFill";
    window.__v2VenueName = name;
    $("v2Name").textContent = name;

    var pics = media.filter(function (m) { return m.media_type === "picture" && m.file_path; });
    var chosen = null;
    if (v.hero_media_id) {
      chosen = media.filter(function (m) {
        return Number(m.id) === Number(v.hero_media_id) && m.file_path;
      })[0] || null;
    }
    // Explicit opt-in only. Falling back to "whatever picture is first"
    // meant a profile that had never chosen a cover still got a 420px band
    // built from an arbitrary image — and no way to turn it off. No cover
    // selected now means no band at all.
    var heroSrc = (chosen && chosen.file_path) || "";
    if (heroSrc) {
      $("v2HeroBg").style.backgroundImage = 'url("' + heroSrc + '")';
      var fx = (v.hero_focal_x == null) ? 50 : Number(v.hero_focal_x);
      var fy = (v.hero_focal_y == null) ? 50 : Number(v.hero_focal_y);
      var z = (v.hero_zoom == null) ? 1 : Math.max(1, Math.min(4, Number(v.hero_zoom)));
      $("v2HeroBg").style.backgroundPosition = fx + "% " + fy + "%";
      // Zoom via transform with the focal point as origin, so pushing in
      // keeps the chosen subject where the user put it instead of drifting
      // toward the centre. 1 = exactly "cover", so the default is a no-op.
      $("v2HeroBg").style.transformOrigin = fx + "% " + fy + "%";
      $("v2HeroBg").style.transform = (z > 1) ? "scale(" + z + ")" : "none";
      // Chosen hero height, as width/height. Lower is taller.
      var r = (v.hero_ratio == null) ? null : Math.max(1.6, Math.min(5, Number(v.hero_ratio)));
      if (r) $("v2Hero").style.aspectRatio = String(r);

      // After the still's own transform is set, so the drift class
      // isn't immediately overwritten by it.
      if (window.gfHeroVideo) window.gfHeroVideo(v);

      // Logo laid over the background — the standard EPK header, letting
      // one band carry both identity and atmosphere. Only when a logo
      // actually exists and the background isn't already that logo.
      var _logo = media.filter(function (m) {
        return m.media_type === "profile" && m.file_path;
      })[0];
      var _overlayOn = !!v.hero_logo_overlay && _logo &&
                       Number(_logo.id) !== Number(v.hero_media_id);
      var ov = $("v2HeroLogo");
      if (ov) {
        if (_overlayOn) {
          ov.src = _logo.file_path;
          ov.style.opacity = (v.hero_logo_opacity == null)
            ? 1 : Math.max(0.1, Math.min(1, Number(v.hero_logo_opacity)));
          // Size was being ignored here, so the mark always rendered at the
          // stylesheet's 46% no matter what the editor previewed.
          var _ls = (v.hero_logo_scale == null)
            ? 0.46 : Math.max(0.15, Math.min(1, Number(v.hero_logo_scale)));
          ov.style.maxWidth = Math.round(_ls * 100) + "%";
          ov.style.maxHeight = Math.round(_ls * 135) + "%";
          // Placement, defaulting to centre. A wordmark often reads better
          // off to one side of whatever the photo's subject is.
          var _lx = (v.hero_logo_x == null) ? 50 : Math.max(0, Math.min(100, Number(v.hero_logo_x)));
          var _ly = (v.hero_logo_y == null) ? 50 : Math.max(0, Math.min(100, Number(v.hero_logo_y)));
          ov.style.left = _lx + "%";
          ov.style.top = _ly + "%";
          ov.style.display = "block";
          // The small corner plate would then show the same mark twice.
          var plate = $("v2Logo");
          if (plate) plate.style.display = "none";
        } else {
          ov.style.display = "none";
        }
      }
    } else {
      // No cover chosen: collapse the band entirely rather than render a
      // tall empty panel. The name, chips and action still need somewhere
      // to live, so the hero shrinks to its content instead of vanishing.
      $("v2Hero").classList.add("no-photo");
    }
    // Venues have no logo, so the hero plate carries their first photo —
    // better than an empty frame next to the name.
    if (pics[0]) $("v2Logo").src = pics[0].file_path;
    else $("v2Logo").style.display = "none";

    // 2026-10-05: the hero carries the full street address, not just city and
    // state. An artist deciding whether to take a gig wants to know where
    // they are actually driving, and this is the first line they read.
    // Capacity came out of here at the same time -- it is a detail for the
    // facts list, not an identifier for the top of the page.
    // Venues that never entered a street still get city/state rather than a
    // blank line.
    var cityState = [v.city, v.state].filter(Boolean).join(", ");
    var street = [v.address_line_1, v.address_line_2].filter(Boolean).join(", ");
    var where = [street, cityState].filter(Boolean).join(", ");
    if (where && v.postal_code) where += " " + v.postal_code;
    // Tappable through to maps. The universal Google Maps URL opens the app
    // on a phone when it is installed and the web map otherwise, which is
    // what someone works out how to get there on. Searching the formatted
    // address rather than lat/lng keeps it right for a venue whose pin has
    // not been geocoded.
    $("v2Sub").innerHTML = where
      ? '<a class="v2-sub-link" href="https://www.google.com/maps/search/?api=1&query=' +
        encodeURIComponent(where) + '" target="_blank" rel="noopener noreferrer">' +
        esc(where) + "</a>"
      : "";

    var chips = "";
    // 2026-10-05: the "★ PRO Certified" chip is gone. It was the loudest
    // thing in the hero on every venue that ticked a self-declared box, which
    // read as a GigsFill endorsement we don't actually verify. The claim
    // still appears as a Status row in the facts list.
    // Free-trial venues pay artists directly, which changes what the artist
    // should expect — worth saying up front, not at payment time.
    if (v.is_free_trial) chips += '<span class="v2-chip">Pays artists directly</span>';
    $("v2Chips").innerHTML = chips ? '<div class="v2-chip-row">' + chips + "</div>" : "";

    var cta = "";
    var rating = Number(v.avg_rating || 0), count = Number(v.review_count || 0);
    if (rating > 0 && count > 0) {
      var full = Math.round(rating);
      // The stars are the most-clicked-looking thing in the hero, so make
      // them actually go somewhere: the Reviews section further down, the
      // same target as the nav link. It only renders when there are reviews,
      // and the rating only shows when count > 0, so the anchor is never dead.
      cta += '<a class="v2-rating v2-rating-link" href="#sec-reviews" ' +
             'title="Read the reviews"><span class="v2-stars">' +
             "★".repeat(full) + "☆".repeat(Math.max(0, 5 - full)) +
             "</span><strong>" + rating.toFixed(1) + "</strong>" +
             '<span style="color:var(--v2-dim);">(' + count + ")</span></a>";
    }
    $("v2Cta").innerHTML = cta;
  }

  // ── the spec block ──────────────────────────────────────────────────
  // Only what the server sent. Fields the artist-only gate stripped are
  // simply absent, so nothing has to be hidden client-side.
  function renderSpecs(v) {
    // Not an artist? The section does not exist for you. It used to show
    // "Sign in as an artist to see stage size..." and keep its nav link,
    // which advertises a door most readers have no reason to open and
    // makes a public page feel locked. Leaving `present["sec-specs"]`
    // unset drops the section AND the nav link (see renderNav). 2026-10-14.
    if (!v.viewer_is_artist) return;

    var rows = [];

    // Stage. Dimensions matter more than the yes/no — "has a stage" tells a
    // five-piece nothing about whether they fit on it.
    if (v.has_stage) {
      var dims = (v.stage_width_ft && v.stage_depth_ft)
        ? v.stage_width_ft + " ft × " + v.stage_depth_ft + " ft"
        : "Stage Available";
      rows.push(["Stage", dims, v.setup_location_description]);
    } else {
      rows.push(["Stage", '<span class="no">No Stage</span>',
                 v.setup_location_description]);
    }

    rows.push(["Sound",
      v.has_sound_equipment ? "Sound Equipment Provided" : '<span class="no">Bring Your Own Sound Equipment</span>',
      v.sound_equipment_description]);

    if (v.has_sound_engineer) {
      rows.push(["Engineer", "Sound Engineer On Site", v.sound_engineer_details]);
    }

    rows.push(["Lighting",
      v.has_lighting ? "Stage Lighting" : '<span class="no">No Stage Lighting</span>',
      v.lighting_description]);

    if (v.load_in_out_details) rows.push(["Load in / out", "", v.load_in_out_details]);

    var arrival = formatArrival(v);
    if (arrival) rows.push(["Arrival", arrival, null]);

    var pay = payLine(v);
    if (pay) rows.push(["Typical pay", pay, null]);

    if (v.bar_tab_details)  rows.push(["Bar tab", "", v.bar_tab_details]);
    if (v.food_tab_details) rows.push(["Food", "", v.food_tab_details]);

    // The venue's house policies, in its own words (2026-11-16). Last,
    // because it is prose rather than a spec, and a paragraph between two
    // one-line rows reads like the layout broke. Only reaches an artist:
    // the endpoint strips the field for everyone else, and this whole
    // section is already behind `viewer_is_artist` above.
    // Last, on its own full-width line: it is a paragraph, and a paragraph
    // squeezed into one column of three reads as a broken layout.
    if (v.notes_to_artists) {
      rows.push(["Notes to artists", "", v.notes_to_artists, true]);
    }

    // Label, then body text. Value and detail share one treatment — the
    // mix of white values and muted details made rows that happened to
    // have both look like a different kind of row from those that didn't.
    $("v2Specs").innerHTML = rows.map(function (r) {
      return '<div class="v2-spec' + (r[3] ? " v2-spec-wide" : "") + '">' +
        '<div class="v2-spec-label">' + esc(r[0]) + "</div>" +
        (r[1] ? '<div class="v2-spec-value">' + r[1] + "</div>" : "") +
        (r[2] ? '<div class="v2-spec-value">' + esc(r[2]) + "</div>" : "") +
        "</div>";
    }).join("");
    present["sec-specs"] = true;
  }

  function formatArrival(v) {
    // 2026-11-19, the owner: *"Arrival block isn't showing properly.
    // Arrival no_earlier_than...should show No Earlier Than 2 PM."*
    //
    // The stored value is the snake_case enum `no_earlier_than`. This
    // tested `indexOf("no earlier")` -- with a SPACE -- so it never
    // matched, fell through to `return t`, and printed the raw column
    // value onto the page. `flexible` printed raw for the same reason.
    // Every venue in the database stores one of those two, so the row
    // has never once rendered correctly.
    //
    // Underscores are normalised rather than compared exactly, so a
    // legacy row holding "No earlier than" reads the same.
    var t = (v.arrival_time_type || "").trim().toLowerCase().replace(/_/g, " ");
    if (!t) return "";
    if (t === "flexible") return "Flexible";
    if (t !== "no earlier than") return titleCase(t);
    var h = v.arrival_no_earlier_than_hour, p = v.arrival_no_earlier_than_period;
    if (!h) return "No Earlier Than (Unspecified)";
    return "No Earlier Than " + h + (p ? " " + String(p).toUpperCase() : "");
  }

  /** Title Case for a value shown in the spec block. Used for the enum
   *  fallback only; the fixed strings above are written out in full. */
  function titleCase(s) {
    return String(s).replace(/\b([a-z])/g, function (m, c) {
      return c.toUpperCase();
    });
  }

  function payLine(v) {
    var d = Number(v.default_pay_dollars || 0), c = Number(v.default_pay_cents || 0);
    if (!d && !c) return "";
    return "$" + d + (c ? "." + String(c).padStart(2, "0") : "") + " Typical";
  }

  // ── media ───────────────────────────────────────────────────────────
  function platformOf(url) {
    var u = String(url || "");
    if (/instagram\.com/i.test(u))          return { name: "Instagram", noThumb: true };
    if (/tiktok\.com/i.test(u))             return { name: "TikTok",    noThumb: true };
    if (/facebook\.com|fb\.watch/i.test(u)) return { name: "Facebook",  noThumb: true };
    if (/youtube\.com|youtu\.be/i.test(u))  return { name: "YouTube",   noThumb: false };
    if (/vimeo\.com/i.test(u))              return { name: "Vimeo",     noThumb: false };
    return { name: "Video", noThumb: true };
  }

  function renderVideos(media) {
    var vids = media.filter(function (m) { return m.media_type === "video" && m.video_url; });
    $("v2VideoCount").textContent = vids.length ? vids.length + " videos" : "";
    if (!vids.length) { show("v2VideosEmpty", true); return; }
    present["sec-watch"] = true;

    $("v2Videos").innerHTML = vids.map(function (v) {
      var plat = platformOf(v.video_url);
      var inner = plat.noThumb
        ? '<div class="v2-thumb-blank"><span class="v2-badge">' + esc(plat.name) + "</span></div>"
        : '<img data-video-url="' + esc(v.video_url) + '" alt="">';
      return '<a class="v2-card" href="' + esc(v.video_url) + '" target="_blank" rel="noopener">' +
        '<div class="v2-thumb">' + inner + '<div class="v2-play"><span></span></div></div>' +
        '<div class="v2-card-body"><div class="v2-card-title">' + esc(v.title || "Untitled") + "</div>" +
        (v.caption ? '<div class="v2-card-sub">' + esc(v.caption) + "</div>" : "") +
        "</div></a>";
    }).join("");

    if (window.attachVideoThumb) {
      $("v2Videos").querySelectorAll("img[data-video-url]").forEach(function (img) {
        window.attachVideoThumb(img, img.getAttribute("data-video-url"));
      });
    }
  }

  function renderPhotos(media) {
    var pics = media.filter(function (m) { return m.media_type === "picture" && m.file_path; });
    $("v2PhotoCount").textContent = pics.length ? pics.length + " photos" : "";
    if (!pics.length) { show("v2PhotosEmpty", true); return; }
    present["sec-photos"] = true;
    $("v2Photos").innerHTML = pics.map(function (p) {
      return '<figure class="v2-photo" onclick="v2OpenLb(\'' + esc(p.file_path) + '\')">' +
        '<img src="' + esc(p.file_path) + '" alt="' + esc(p.title || "") + '" loading="lazy">' +
        (p.title ? "<figcaption>" + esc(p.title) + "</figcaption>" : "") + "</figure>";
    }).join("");
  }

  // ── about ───────────────────────────────────────────────────────────
  function renderAbout(v) {
    present["sec-about"] = true;
    $("v2Bio").textContent = v.description || "No description yet.";
    var street = [v.address_line_1, v.address_line_2].filter(Boolean).join(", ");
    var facts = [];
    if (street) facts.push(["Address", street]);
    if (v.city || v.state) facts.push(["City", [v.city, v.state].filter(Boolean).join(", ")]);
    if (v.postal_code) facts.push(["ZIP", v.postal_code]);
    if (v.venue_size) facts.push(["Capacity", v.venue_size]);
    if (v.pro_certified) facts.push(["Status", "PRO Certified"]);
    $("v2Facts").innerHTML = facts.map(function (f) {
      return '<div class="v2-fact"><dt>' + esc(f[0]) + "</dt><dd>" + esc(f[1]) + "</dd></div>";
    }).join("");
  }

  // ── dates ───────────────────────────────────────────────────────────
  var MON = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];

  // Two readers now ask "has this venue got a night an artist could take":
  // the Upcoming Gigs list and the hero button above it. One definition,
  // because a button that says "See Open Gigs" and scrolls to a section
  // that lists none is worse than no button.
  function upcomingGigs(gigs) {
    var today = new Date(); today.setHours(0, 0, 0, 0);
    return (gigs || []).filter(function (g) {
      if (!g.date) return false;
      return new Date(String(g.date) + "T00:00:00") >= today;
    }).sort(function (a, b) { return String(a.date).localeCompare(String(b.date)); });
  }

  function isOpen(g) {
    return (g.status === "open") || (g.booked_slots_count < g.total_slots_count);
  }

  function renderDates(gigs) {
    var upcoming = upcomingGigs(gigs);

    $("v2DateCount").textContent = upcoming.length ? upcoming.length + " listed" : "";
    if (!upcoming.length) { show("v2DatesEmpty", true); return; }
    present["sec-dates"] = true;

    $("v2Dates").innerHTML = upcoming.slice(0, 8).map(function (g) {
      var d = new Date(String(g.date) + "T00:00:00");
      var t = "";
      if (g.start_time && window.formatTime12Hour) {
        t = window.formatTime12Hour(g.start_time);
        if (g.end_time) t += " – " + window.formatTime12Hour(g.end_time);
      }
      // An open slot is the actionable one for an artist reading this, so
      // say which it is rather than listing every date identically.
      var open = isOpen(g);
      // 2026-11-15: the server resolves which lineups to name --
      // `display_lineup_text` is the booked one on a booked gig and
      // the accepted list while a slot is open. This printed the
      // gig's whole accepted list on gigs booked months ago. See
      // gig_pay.gig_display_lineups.
      var fmt = (g.display_lineup_text || g.band_formats || "")
                .split(",").map(function (x) { return x.trim(); })
                 .filter(Boolean).join(" / ");

      // 2026-10-05: a booked date names who is playing, with their picture,
      // linked to their profile. It used to read a bare "Booked", which told
      // a visitor nothing and wasted the one line that could sell the night.
      var who, pic = "";
      if (open) {
        who = "Open";
      } else if (g.artist_name) {
        var href = g.artist_slug
          ? "/" + encodeURIComponent(g.artist_slug)
          : (g.booked_artist_id ? "/app/artist-profile.html?id=" + g.booked_artist_id : "");
        // The picture is rendered outside the text line (see below) so it can
        // stand as tall as the whole row rather than as tall as one line.
        pic = g.artist_image
          ? '<a class="v2-date-piclink"' + (href ? ' href="' + esc(href) + '"' : "") +
            ' tabindex="-1" aria-hidden="true">' +
            '<img class="v2-date-pic" src="' + esc(g.artist_image) + '" alt="" loading="lazy">' +
            "</a>"
          : "";
        var label = '<span class="v2-date-booked">Booked</span>' +
                    '<span class="v2-date-dash">—</span>' +
                    "<span>" + esc(g.artist_name) + "</span>";
        // A multi-slot night can have more than one act; name the first and
        // count the rest rather than silently showing one of several.
        var extra = Math.max(0, Number(g.booked_slots_count || 0) - 1);
        if (extra) label += '<span class="v2-date-more">+' + extra + " more</span>";
        who = href
          ? '<a class="v2-date-artist" href="' + esc(href) + '">' + label + "</a>"
          : '<span class="v2-date-artist">' + label + "</span>";
      } else {
        who = "Booked";
      }

      return '<div class="v2-date">' +
        '<div class="v2-date-when"><div class="v2-date-mon">' + MON[d.getMonth()] + "</div>" +
        '<div class="v2-date-day">' + d.getDate() + "</div></div>" +
        '<div class="v2-date-main">' +
          '<div class="v2-date-venue">' + (open ? esc(who) : who) + "</div>" +
          '<div class="v2-date-meta">' + esc(t) + "</div>" +
        "</div>" + pic +
        (fmt ? '<span class="v2-date-fmt">' + esc(fmt) + "</span>" : "") +
        "</div>";
    }).join("");
  }

  // ── reviews ─────────────────────────────────────────────────────────
  async function renderReviewsSection() {
    var summary = await getJSON("/api/venues/" + venueId + "/reviews/summary");
    if (!summary || !Number(summary.review_count)) return;
    present["sec-reviews"] = true;
    if (typeof window.renderVenueRatingSummary === "function") {
      window.renderVenueRatingSummary("v2RatingSummary", parseInt(venueId, 10));
    }
    if (typeof window.renderVenueReviews === "function") {
      window.renderVenueReviews("v2ReviewsList", parseInt(venueId, 10));
    }
  }

  // ── social + contact ────────────────────────────────────────────────
  var SOCIAL = [
    ["website",     "website_url",     "Website"],
    ["instagram",   "instagram_url",   "Instagram"],
    ["facebook",    "facebook_url",    "Facebook"],
    ["twitter",     "twitter_url",     "X"],
    ["youtube",     "youtube_url",     "YouTube"],
    ["tiktok",      "tiktok_url",      "TikTok"],
    ["yelp",        "yelp_url",        "Yelp"],
    ["google_maps", "google_maps_url", "Directions"]
  ];

  function renderContact(v) {
    present["sec-contact"] = true;
    var order = (v.social_order || "").split(",").map(function (x) { return x.trim(); }).filter(Boolean);
    var list = SOCIAL.slice().sort(function (a, b) {
      var ia = order.indexOf(a[0]), ib = order.indexOf(b[0]);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
    });

    var icon = window.gfSocialIcon || function () { return ""; };
    var color = window.gfBrandColor || function () { return "#9ca3af"; };
    var safe = window.gfSafeHref || function (u) { return u; };

    var html = "";
    list.forEach(function (s) {
      var url = safe(v[s[1]]);
      if (!url) return;
      if (s[0] === "website" && !v.website_public) return;
      var label = (s[0] === "website") ? (v.venue_name || "Website") : s[2];
      html += '<a class="v2-social-tile" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer" ' +
              'style="--brand:' + color(s[0]) + '" title="' + esc(label) + '">' +
              '<span class="v2-social-ico">' + icon(s[0]) + "</span><span>" + esc(label) + "</span></a>";
    });
    $("v2Social").innerHTML = html || '<span class="v2-empty">No links yet.</span>';

    var addr = [v.address_line_1, v.address_line_2, v.city, v.state, v.postal_code]
      .filter(Boolean).join(", ");
    $("v2Contact").innerHTML =
      '<div class="v2-contact-line">' +
        '<span class="v2-contact-label">Address:</span>' +
        '<span class="v2-contact-value">' + (addr ? esc(addr) : "Not listed") + "</span>" +
      "</div>" +
      '<span id="v2ContactAction"></span>';
  }

  // ── nav ─────────────────────────────────────────────────────────────
  function renderNav() {
    var html = "";
    SECTIONS.forEach(function (s) {
      if (s.action) {
        html += '<a role="button" tabindex="0" class="act" onclick="' + s.action + '">' +
                esc(s.label) + "</a>";
        return;
      }
      var el = $(s.id);
      if (!present[s.id]) {
        if (el) el.style.display = "none";
        return;
      }
      // Re-show explicitly. renderNav runs more than once on the artist
      // page (Reviews and Venues resolve after the first pass), and that
      // first pass has already hidden them. Without this the section keeps
      // display:none while gaining a nav link — and a hidden element
      // reports a rect of all zeros, so the scroll-sync below picked it as
      // "in view" even at the very top of the page.
      if (el) el.style.display = "";
      html += '<a href="#' + s.id + '">' + esc(s.label) + "</a>";
    });
    $("v2NavInner").innerHTML = html;

    var links = Array.prototype.slice.call($("v2NavInner").querySelectorAll("a"))
      .filter(function (l) {
        var h = l.getAttribute("href") || "";
        return h.charAt(0) === "#" && h.length > 1;
      });
    function sync() {
      var best = null, bestTop = -Infinity;
      links.forEach(function (l) {
        var sec = document.querySelector(l.getAttribute("href"));
        if (!sec) return;
        // A display:none section has a rect of all zeros, which would
        // otherwise always win this comparison.
        if (sec.offsetParent === null) return;
        var top = sec.getBoundingClientRect().top - 80;
        if (top <= 0 && top > bestTop) { bestTop = top; best = l; }
      });
      links.forEach(function (l) { l.classList.toggle("on", l === best); });
    }
    // renderNav can run more than once; each call was stacking another
    // scroll listener on the page.
    if (window.__v2NavSync) window.removeEventListener("scroll", window.__v2NavSync);
    window.__v2NavSync = sync;
    window.addEventListener("scroll", sync, { passive: true });
    sync();
  }

  // ── calendar ────────────────────────────────────────────────────────
  var calGigs = [];
  var calCursor = new Date();
  var CAL_MONTHS = ["January","February","March","April","May","June",
                    "July","August","September","October","November","December"];

  function iso(d) {
    return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") +
           "-" + String(d.getDate()).padStart(2, "0");
  }

  // "7:00 PM · Venue Demo". Either half can be missing — a gig with no start
  // time still belongs on the grid, and so does one whose venue or artist has
  // not resolved — so the separator only appears when there are two sides to
  // separate. The cell ellipsises what will not fit; the tooltip keeps it all.
  // Who is actually playing. A single-slot gig carries the artist on the gig
  // row; a multi-slot one leaves `artist_name` null and keeps every artist in
  // `slots` — the split this codebase branches on in ~70 places. Reading only
  // the gig row showed a bare time on exactly the nights a venue has filled.
  function bookedArtists(g) {
    var slots = Array.isArray(g.slots) ? g.slots : [];
    var names = slots.filter(function (sl) {
      return sl.status === "booked" && sl.artist_name;
    }).map(function (sl) { return sl.artist_name; });
    if (!names.length) return g.artist_name || "";
    // One name plus a count: a four-slot night would otherwise fill the cell
    // with a list nothing can read at this size.
    return names.length > 1 ? names[0] + " +" + (names.length - 1) : names[0];
  }

  // Same map the city calendar uses, so one kind of act is one icon wherever
  // it shows up. A type we do not have an icon for still gets the generic
  // note rather than nothing, which would make that bubble sit a character
  // out of line with every other.
  var CAL_ICONS = {
    "Live Band": "\ud83c\udfb8", "DJ": "\ud83c\udfa7", "Comedian": "\ud83c\udfa4",
    "Trivia Host": "\ud83e\udde0", "Open Mic MC": "\ud83c\udf99\ufe0f",
    "Karaoke MC": "\ud83c\udfb6"
  };

  // "🎧 7:00 PM · Fridays Past". Either half can be missing — a gig with no
  // start time still belongs on the grid, and so does one whose artist has
  // not resolved — so the separator only appears when there are two sides to
  // separate. The cell ellipsises what will not fit; the tooltip keeps it all.
  // One line, exactly the venue calendar's own chip: icon, start time, who.
  // `${icon} ${start} . ${artist}` is what venue.create-gigs.js:3042 builds,
  // and this page should not invent a second format for the same thing. A
  // two-line version carrying the full slot was tried on 2026-10-14 and
  // rejected -- "make these look exactly like real calendar gig bubbles,
  // they are one line". The end time lives in the tooltip and the day view.
  function calLabel(g, name) {
    var t = g.start_time && window.formatTime12Hour
              ? window.formatTime12Hour(g.start_time) : "";
    var who = (name || "").trim();
    var icon = (CAL_ICONS[g.artist_type] || "\ud83c\udfb5") + " ";
    if (t && who) return icon + t + " \u00b7 " + who;
    return icon + (t || who || "Booked");
  }

  function renderCal() {
    var y = calCursor.getFullYear(), m = calCursor.getMonth();
    $("v2CalMonth").textContent = CAL_MONTHS[m] + " " + y;
    var first = new Date(y, m, 1).getDay();
    var days = new Date(y, m + 1, 0).getDate();
    var prevLast = new Date(y, m, 0).getDate();
    var todayStr = iso(new Date());
    var html = "";

    /* One builder for every cell, the days either side of this month
       included. They used to be a number and nothing else, so an open
       night on the 1st was invisible in the previous month's grid with
       the cell for it sitting right there. They stay dimmed -- they are
       not this month -- they just carry what is on them. Same change as
       artist-profile-v2.js, made at the same time; the two grids are
       near-copies and this is exactly the kind of thing that drifts. */
    function cell(ds, num, other) {
      var onDay = calGigs.filter(function (g) { return String(g.date) === ds; });
      var cls = "v2-cal-cell" + (other ? " other" : "") +
                (onDay.length ? " booked" : "") + (ds === todayStr ? " today" : "");
      var click = onDay.length ? ' onclick="v2OpenDay(\'' + ds + '\')"' : "";
      var out = '<div class="' + cls + '"' + click +
                '><div class="v2-cal-num">' + num + "</div>";
      onDay.forEach(function (g) {
        // Open nights are the ones an artist can act on, so they read
        // differently from nights already filled.
        var isOpen = (g.status === "open");
        // Time and who is playing, the way the venue's own calendar reads. An
        // open night has nobody to name, so it names the state instead — a
        // bare time said a night had something on it without saying that the
        // something is a slot an artist can still take, which is the only
        // thing on this calendar a visitor can act on.
        // "OPEN" in caps, because that is the word on the venue's own
        // calendar (venue.create-gigs.js:3042) and the two should be
        // indistinguishable.
        var who = isOpen ? "OPEN" : (bookedArtists(g) || "Artist TBC");
        // The tooltip carries the full slot, which a one-line chip cannot.
        var _f = window.formatTime12Hour;
        var span = (g.start_time && g.end_time && _f)
          ? (_f(g.start_time) + " \u2013 " + _f(g.end_time) + " \u00b7 ") : "";
        out += '<div class="v2-cal-gig' + (isOpen ? " ext" : "") + '" title="' +
               esc(span + (isOpen ? "Open \u2014 an artist can still take this night"
                                  : ("Booked \u2014 " + who))) + '">' +
               esc(calLabel(g, who)) + "</div>";
      });
      return out + "</div>";
    }

    for (var i = first - 1; i >= 0; i--) {
      html += cell(iso(new Date(y, m, -i)), prevLast - i, true);
    }
    for (var d = 1; d <= days; d++) {
      html += cell(
        y + "-" + String(m + 1).padStart(2, "0") + "-" + String(d).padStart(2, "0"),
        d, false);
    }
    var cells = first + days, trail = (7 - (cells % 7)) % 7;
    for (var k = 1; k <= trail; k++) {
      html += cell(iso(new Date(y, m + 1, k)), k, true);
    }
    $("v2CalGrid").innerHTML = html;
  }

  window.v2ShowAllBooked = function () {
    if (typeof window.openPublicGigsListModal !== "function") return;
    window.v2CloseCal();
    var rows = (calGigs || []).map(function (g) {
      return {
        date: g.date, venue_id: g.venue_id, venue_name: g.venue_name || "",
        artist_name: g.artist_name || (g.status === "open" ? "Open" : "Booked"),
        address_line_1: g.address_line_1 || "", address_line_2: g.address_line_2 || "",
        city: g.city || "", state: g.state || "",
        start_time: g.start_time, end_time: g.end_time,
        title: g.title || "", is_multi_slot: !!g.is_multi_slot, slot_number: null
      };
    });
    var name = window.__v2VenueName || "venue";
    var slug = name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
    window.openPublicGigsListModal({
      title: "📅 All Gigs — " + name,
      rows: rows,
      exportBasename: slug + "_gigs",
      columns: ["date", "time", "artist", "address"]
    });
  };

  window.v2OpenDay = async function (ds) {
    var dayGigs = calGigs.filter(function (g) { return String(g.date) === ds; });
    if (!dayGigs.length) return;

    await Promise.all(dayGigs.map(async function (g) {
      if (g._slots) return;
      g._slots = (await getJSON("/api/gigs/" + g.id + "/slots/public")) || [];
    }));

    var parts = ds.split("-").map(Number);
    var pretty = new Date(parts[0], parts[1] - 1, parts[2]).toLocaleDateString("en-US", {
      weekday: "long", month: "long", day: "numeric", year: "numeric"
    });

    $("v2CalDayBody").innerHTML = dayGigs.map(function (g) {
      var t = g.start_time && window.formatTime12Hour ? window.formatTime12Hour(g.start_time) : "";
      if (g.end_time && window.formatTime12Hour) t += " – " + window.formatTime12Hour(g.end_time);
      var booked = (g._slots || []).filter(function (sl) {
        return sl.status === "booked" && sl.artist_name;
      }).map(function (sl) {
        return '<a href="/app/artist-profile.html?artist_id=' + Number(sl.artist_id) +
               '" target="_blank" rel="noopener">' + esc(sl.artist_name) + "</a>";
      });
      // 2026-11-15: the server resolves which lineups to name --
      // `display_lineup_text` is the booked one on a booked gig and
      // the accepted list while a slot is open. This printed the
      // gig's whole accepted list on gigs booked months ago. See
      // gig_pay.gig_display_lineups.
      var fmt = (g.display_lineup_text || g.band_formats || "")
                .split(",").map(function (x) { return x.trim(); })
                 .filter(Boolean).join(" / ");
      return '<div class="v2-day-gig">' +
        '<div class="v2-day-time">' + esc(t || "Time TBC") + "</div>" +
        '<div class="v2-day-main">' +
          '<div class="v2-day-venue">' +
            (booked.length ? booked.join(", ") : (g.status === "open" ? "Open slot" : "Booked")) +
          "</div>" +
          '<div class="v2-day-meta">' + esc(g.artist_type || "") +
            (fmt ? '<span class="v2-day-sep">·</span>' + esc(fmt) : "") +
          "</div>" +
        "</div></div>";
    }).join("");

    $("v2ModalTitle").textContent = pretty;
    $("v2ModalTitle").style.display = "block";
    $("v2ModalHead").classList.add("day");
    $("v2CalNavGroup").style.display = "none";
    $("v2CalMain").style.display = "none";
    $("v2CalDay").style.display = "block";
  };

  window.v2BackToCal = function () {
    $("v2CalDay").style.display = "none";
    $("v2CalMain").style.display = "block";
    $("v2ModalTitle").style.display = "none";
    $("v2ModalHead").classList.remove("day");
    $("v2CalNavGroup").style.display = "inline-flex";
  };

  // Kept for any caller that still asks for the calendar by name. There is
  // nothing to open now, so it puts the section back on the month grid and
  // scrolls there.
  window.v2OpenCal = function () {
    window.v2BackToCal();
    renderCal();
    var sec = $("sec-calendar");
    if (sec) sec.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  // v2ShowAllBooked calls this before handing off to the list modal, so that
  // closing the list did not reveal a calendar modal the user had finished
  // with. Inline, there is nothing to dismiss — but the day detail should not
  // be what they come back to, so it returns to the month grid.
  window.v2CloseCal = function () { window.v2BackToCal(); };
  window.v2CalStep = function (n) {
    calCursor = new Date(calCursor.getFullYear(), calCursor.getMonth() + n, 1);
    renderCal();
  };

  // ── lightbox ────────────────────────────────────────────────────────
  window.v2OpenLb = function (src) {
    $("v2LbImg").src = src;
    $("v2Lb").classList.add("open");
  };
  window.v2CloseLb = function () { $("v2Lb").classList.remove("open"); };
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") { window.v2CloseLb(); window.v2CloseCal(); }
  });
  document.addEventListener("click", function (e) {
    if (e.target && e.target.id === "v2Lb") window.v2CloseLb();
  });

  // ── the action ──────────────────────────────────────────────────────
  // Mirrors the artist page: say something useful to whoever is reading,
  // rather than one generic button that fits nobody.
  async function renderAction(v, gigs) {
    var slot = document.createElement("span");
    $("v2Cta").appendChild(slot);

    var me = await getJSON("/api/me");
    var artists = (me && me.artists) || [];
    var contactCta =
      '<a class="v2-btn primary" data-noMirror="1" href="#sec-contact">Find This Venue</a>';
    if (!artists.length) {
      slot.outerHTML = contactCta;
      return;
    }
    // An artist reading this wants the open nights, not a contact card --
    // and THIS venue's open nights, which is the bug this replaces.
    //
    // 2026-11-19, the owner: *"venue public profile page, the 'See Open
    // Gigs' button, takes user to the user account."* It did, and it could
    // not do anything else: it pointed at
    // `artist-book-gigs.html?artist_id=<me>`, and that page reads only
    // `artist_id` and `tab` -- it has no venue filter at all. So the
    // artist landed on their own calendar, showing every venue's gigs,
    // with nothing tying it back to the venue whose page they had just
    // been reading.
    //
    // The open nights are already ON this page, in #sec-dates, already
    // marked open vs booked. So the button goes there. It is also the only
    // destination that stays honest for a logged-in artist reading a demo
    // venue's page, whose gigs the artist calendar does not list.
    var openCount = upcomingGigs(gigs).filter(isOpen).length;
    if (!openCount) {
      // Nothing to see. Saying so beats scrolling them to "No public
      // dates on the calendar right now."
      slot.outerHTML = contactCta;
      return;
    }
    slot.outerHTML = '<a class="v2-btn primary" href="#sec-dates">See Open Gigs' +
                     (openCount > 1 ? ' (' + openCount + ')' : '') + '</a>';
  }

  // ── boot ────────────────────────────────────────────────────────────
  (async function init() {
    if (!venueId) {
      document.querySelector("main").innerHTML =
        '<div class="v2-wrap" style="padding:60px 0;"><p class="v2-empty">No venue specified.</p></div>';
      return;
    }

    var results = await Promise.all([
      getJSON("/api/venues/" + venueId + "/public"),
      getJSON("/api/venues/" + venueId + "/media"),
      // Scoped to this venue, not the whole site. Two reasons: it is the
      // only form that returns a demo venue's gigs to a visitor holding the
      // link (see list_public_gigs), and a profile page has no business
      // pulling every gig on the platform to then throw almost all of them
      // away.
      getJSON("/api/gigs/public?venue_id=" + encodeURIComponent(venueId))
    ]);
    var venue = results[0], media = results[1] || [], allGigs = results[2] || [];

    if (!venue) {
      document.querySelector("main").innerHTML =
        '<div class="v2-wrap" style="padding:60px 0;"><p class="v2-empty">Venue not found.</p></div>';
      return;
    }

    // /api/gigs/public is site-wide, so narrow to this venue here.
    var gigs = allGigs.filter(function (g) { return Number(g.venue_id) === Number(venueId); });

    renderHero(venue, media);
    renderSpecs(venue);
    renderPhotos(media);
    renderVideos(media);
    renderAbout(venue);
    renderDates(gigs);
    renderContact(venue);

    calGigs = gigs;
    // The calendar is on the page now, so it has to be drawn on load rather
    // than when a modal opens. It is always present — an empty month is the
    // honest answer to "when are they free", which is the point of showing
    // the grid at all, and the nav link would otherwise disappear for exactly
    // the artists a venue is most likely to be able to book.
    present["sec-calendar"] = true;
    renderCal();
    renderNav();
    await renderReviewsSection();
    renderNav();
    await renderAction(venue, gigs);

    var mirror = $("v2ContactAction");
    var heroAction = $("v2Cta").lastElementChild;
    if (mirror && heroAction && !heroAction.hasAttribute("data-noMirror")) {
      mirror.innerHTML = heroAction.outerHTML;
    }
  })();
})();
