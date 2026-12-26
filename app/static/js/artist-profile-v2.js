/**
 * Artist profile — redesign prototype (2026-10-01).
 *
 * Same endpoints as artist-profile.html; no backend changes. The difference
 * is structural: one scroll with anchored sections instead of tab panels, so
 * nothing a venue needs is reachable only by clicking.
 *
 * Sections render in decision order — see them, read them, check they're
 * free, see what they play, contact them. Empty sections remove themselves
 * from the nav rather than offering a link to nothing.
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
  // gigsfill.com/fridayspast, which carry no query string. It takes
  // precedence over ?artist_id=N.
  var artistId = (window._VANITY && window._VANITY.type === "artist"
                    ? window._VANITY.id : null)
                 || params.get("artist_id");

  // Report the visit. This call went missing in a refactor: the page kept
  // loading gf-analytics.js but nothing called it, so public profile views
  // stopped being tagged after 2026-10-01 and a visit from a vanity URL like
  // /fridayspast showed up only as an untagged app_page_view. Fired as soon
  // as the id is known, not after the profile loads, so a slow fetch cannot
  // lose it. 2026-10-19.
  if (artistId && typeof window.gfTrackPageView === "function") {
    window.gfTrackPageView("artist_profile", {
      artist_id: parseInt(artistId, 10) || null,
    });
  }

  // Nav is built from what actually rendered, so a band with no setlist
  // doesn't get a "What They Play" link that scrolls to an empty block.
  var SECTIONS = [
    // An anchor like the rest. It was an action because the calendar lived
    // in a modal; it is on the page now (2026-10-04).
    { id: "sec-calendar", label: "Calendar" },
    { id: "sec-listen",  label: "Listen" },
    { id: "sec-watch",   label: "Watch" },
    { id: "sec-photos",  label: "Photos" },
    { id: "sec-about",   label: "About" },
    { id: "sec-dates",   label: "Dates" },
    { id: "sec-setlist", label: "Setlist" },
    { id: "sec-reviews", label: "Reviews" },
    { id: "sec-venues",  label: "Venues" },
    { id: "sec-tips",    label: "Tips" },
    { id: "sec-contact", label: "Contact" }
  ];
  var present = {};

  function $(id) { return document.getElementById(id); }

  async function getJSON(url) {
    try {
      var r = await fetch(url, { credentials: "include" });
      if (!r.ok) return null;
      return await r.json();
    } catch (e) { return null; }
  }

  function show(id, on) { var el = $(id); if (el) el.style.display = on ? "" : "none"; }

  // ── hero ────────────────────────────────────────────────────────────
  function renderHero(a, media) {
    document.title = (a.name || "Artist") + " – GigsFill";
    window.__v2ArtistName = a.name || "Artist";
    $("v2Name").textContent = a.name || "Artist";

    // The artist's own photo becomes the page, not a thumbnail on ours.
    // Prefer a real picture; fall back to the profile image; failing both,
    // the CSS gradient stands in rather than a flat block.
    var pics = media.filter(function (m) { return m.media_type === "picture" && m.file_path; });
    var profile = media.filter(function (m) { return m.media_type === "profile" && m.file_path; })[0];
    // The artist's own pick wins. Falling back to "first picture" is a
    // guess, and it picked a dark backstage shot over a far better photo
    // for the first band we looked at.
    var chosen = null;
    if (a.hero_media_id) {
      chosen = media.filter(function (m) {
        return Number(m.id) === Number(a.hero_media_id) && m.file_path;
      })[0] || null;
    }
    // Explicit opt-in only. Falling back to "whatever picture is first"
    // meant a profile that had never chosen a cover still got a 420px band
    // built from an arbitrary image — and no way to turn it off. No cover
    // selected now means no band at all.
    var heroSrc = (chosen && chosen.file_path) || "";
    if (heroSrc) {
      $("v2HeroBg").style.backgroundImage = 'url("' + heroSrc + '")';
      // The hero is a wide band and uploads are usually 4:3, so `cover`
      // crops top and bottom -- which is how heads get cut off. The focal
      // point says which part has to stay in frame. Unset = centered.
      var fx = (a.hero_focal_x == null) ? 50 : Number(a.hero_focal_x);
      var fy = (a.hero_focal_y == null) ? 50 : Number(a.hero_focal_y);
      var z = (a.hero_zoom == null) ? 1 : Math.max(1, Math.min(4, Number(a.hero_zoom)));
      $("v2HeroBg").style.backgroundPosition = fx + "% " + fy + "%";
      // Zoom via transform with the focal point as origin, so pushing in
      // keeps the chosen subject where the user put it instead of drifting
      // toward the center. 1 = exactly "cover", so the default is a no-op.
      $("v2HeroBg").style.transformOrigin = fx + "% " + fy + "%";
      $("v2HeroBg").style.transform = (z > 1) ? "scale(" + z + ")" : "none";
      // Chosen hero height, as width/height. Lower is taller.
      var r = (a.hero_ratio == null) ? null : Math.max(1.6, Math.min(5, Number(a.hero_ratio)));
      if (r) $("v2Hero").style.aspectRatio = String(r);

      // After the still's own transform is set, so the drift class
      // isn't immediately overwritten by it.
      if (window.gfHeroVideo) window.gfHeroVideo(a);

      // Logo laid over the background — the standard EPK header, letting
      // one band carry both identity and atmosphere. Only when a logo
      // actually exists and the background isn't already that logo.
      var _logo = media.filter(function (m) {
        return m.media_type === "profile" && m.file_path;
      })[0];
      var _overlayOn = !!a.hero_logo_overlay && _logo &&
                       Number(_logo.id) !== Number(a.hero_media_id);
      var ov = $("v2HeroLogo");
      if (ov) {
        if (_overlayOn) {
          ov.src = _logo.file_path;
          ov.style.opacity = (a.hero_logo_opacity == null)
            ? 1 : Math.max(0.1, Math.min(1, Number(a.hero_logo_opacity)));
          // Size was being ignored here, so the mark always rendered at the
          // stylesheet's 46% no matter what the editor previewed.
          var _ls = (a.hero_logo_scale == null)
            ? 0.46 : Math.max(0.15, Math.min(1, Number(a.hero_logo_scale)));
          ov.style.maxWidth = Math.round(_ls * 100) + "%";
          ov.style.maxHeight = Math.round(_ls * 135) + "%";
          // Placement, defaulting to center. A wordmark often reads better
          // off to one side of whatever the photo's subject is.
          var _lx = (a.hero_logo_x == null) ? 50 : Math.max(0, Math.min(100, Number(a.hero_logo_x)));
          var _ly = (a.hero_logo_y == null) ? 50 : Math.max(0, Math.min(100, Number(a.hero_logo_y)));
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
    if (profile && profile.file_path) $("v2Logo").src = profile.file_path;
    else if (pics[0]) $("v2Logo").src = pics[0].file_path;
    $("v2Logo").alt = (a.name || "Artist") + " logo";

    var loc = [a.city, a.state].filter(Boolean).join(", ");
    var bits = [];
    if (loc) bits.push(esc(loc));
    if (a.artist_type) bits.push(esc(a.artist_type));
    $("v2Sub").innerHTML = bits.join('<span class="dot">•</span>');

    // Styles and lineups as chips. These are what a venue filters on, so
    // they belong beside the name rather than inside a tab.
    // Two rows, styles above lineups. They answer different questions —
    // "what do they sound like" then "how many of them turn up" — and
    // running them together as one wrapped row blurs the distinction.
    function chipRow(csv, cls) {
      var items = (csv || "").split(",").map(function (x) { return x.trim(); }).filter(Boolean);
      if (!items.length) return "";
      return '<div class="v2-chip-row">' + items.map(function (x) {
        return '<span class="v2-chip ' + cls + '">' + esc(x) + "</span>";
      }).join("") + "</div>";
    }
    // 2026-11-19: Repertoire first — above Styles on every surface, which
    // is the order the owner asked for in the editors. It answers the
    // question a venue asks before genre: whose songs are these.
    // `GF_REPERTOIRE` is not loaded on this page, so the raw CSV is
    // chipped as-is; the server stores only canonical values.
    $("v2Chips").innerHTML = chipRow(a.repertoire, "accent")
                           + chipRow(a.styles, "accent")
                           + chipRow(a.band_formats, "");

    // Rating only when it exists. "0 reviews" reads as a negative signal
    // for a new artist who simply hasn't been reviewed yet.
    var cta = "";
    var rating = Number(a.avg_rating || 0);
    var count = Number(a.review_count || 0);
    if (rating > 0 && count > 0) {
      var full = Math.round(rating);
      cta += '<span class="v2-rating"><span class="v2-stars">' +
             "★".repeat(full) + "☆".repeat(Math.max(0, 5 - full)) +
             "</span><strong>" + rating.toFixed(1) + "</strong>" +
             '<span style="color:var(--v2-dim);">(' + count + ")</span></span>";
    }
    $("v2Cta").innerHTML = cta;   // action is appended by renderAction()
  }

  // Relationship badge sits with the name, where a venue reads it as a fact
  // about this artist rather than as another button to weigh up.
  function setNameBadge(text, tone) {
    var el = $("v2NameBadge");
    if (!el) return;
    el.className = "v2-name-badge" + (tone ? " " + tone : "");
    el.textContent = text;
    el.style.display = "inline-flex";
  }

  // ── the action ──────────────────────────────────────────────────────
  // What this says depends entirely on who's reading it. A generic "Book
  // This Artist" is wrong for everyone: a venue that already works with
  // them doesn't want to be sold, and a logged-out visitor can't act on it.
  //
  //   venue, already approved  → state the relationship, no action
  //   venue, invitation sent   → say so; nothing more to do
  //   venue, artist applied    → send them to the approval screen
  //   venue, no relationship   → invite
  //   anyone else              → point at the contact details
  async function renderAction(a) {
    var slot = document.createElement("span");
    $("v2Cta").appendChild(slot);

    function fallback() {
      // Anchors down to the contact block. Marked so it is NOT mirrored
      // there — beside the actual phone number and email it would read
      // "Contact for Booking" directly under "Contact: ...".
      slot.outerHTML = '<a class="v2-btn primary" data-noMirror="1" href="#sec-contact">Contact for Booking</a>';
    }

    var me = await getJSON("/api/me");
    var venues = (me && me.venues) || [];
    if (!venues.length) { fallback(); return; }

    var venueId = me.venue_id || venues[0].id;
    var rel = await getJSON("/api/venues/" + venueId + "/preferred-artists-with-gigs");
    if (!rel) { fallback(); return; }

    var row = rel.filter(function (r) {
      return Number(r.artist_id) === Number(artistId);
    })[0];
    var status = row ? row.preferred_status : null;

    if (status === "approved") {
      // Already a fact beside the name — repeating it as a CTA-sized block
      // would be the page telling them something they just read.
      setNameBadge("★ Your Preferred Artist", "");
      slot.outerHTML = "";
    } else if (status === "invited") {
      setNameBadge("Invitation Sent", "wait");
      slot.outerHTML = "";
    } else if (status === "pending") {
      // They asked first — approving is the right move, not inviting.
      slot.outerHTML = '<a class="v2-btn primary" href="/app/venue-create-gigs.html?venue_id=' +
        encodeURIComponent(venueId) + '&tab=artists">Review Their Request</a>';
    } else {
      slot.outerHTML = '<button class="v2-btn primary" id="v2InviteBtn" ' +
        'onclick="v2Invite(' + Number(venueId) + ')">Invite as Preferred Artist</button>';
    }
  }

  window.v2Invite = async function (venueId) {
    var btn = $("v2InviteBtn");
    if (btn) { btn.disabled = true; btn.textContent = "Sending…"; }
    try {
      var r = await fetch("/api/venues/" + venueId + "/artists/" + artistId + "/make-preferred", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ message: "" })
      });
      if (!r.ok) throw new Error((await r.json().catch(function () { return {}; })).detail || "Failed");
      // Invitations grant nothing until the artist accepts, so the label
      // says "sent", not "preferred".
      if (btn) btn.outerHTML = '<span class="v2-status wait">Invitation Sent</span>';
    } catch (e) {
      if (btn) { btn.disabled = false; btn.textContent = "Invite as Preferred Artist"; }
      alert("Could not send the invitation: " + (e.message || "please try again"));
    }
  };

  // Which platform a video lives on, and whether it serves a public still.
  function platformOf(url) {
    var u = String(url || "");
    if (/instagram\.com/i.test(u))               return { name: "Instagram", noThumb: true };
    if (/tiktok\.com/i.test(u))                  return { name: "TikTok",    noThumb: true };
    if (/facebook\.com|fb\.watch/i.test(u))      return { name: "Facebook",  noThumb: true };
    if (/youtube\.com|youtu\.be/i.test(u))       return { name: "YouTube",   noThumb: false };
    if (/vimeo\.com/i.test(u))                   return { name: "Vimeo",     noThumb: false };
    return { name: "Video", noThumb: true };
  }

  // ── videos ──────────────────────────────────────────────────────────
  function renderVideos(media) {
    var vids = media.filter(function (m) { return m.media_type === "video" && m.video_url; });
    $("v2VideoCount").textContent = vids.length ? vids.length + " videos" : "";
    if (!vids.length) { show("v2VideosEmpty", true); return; }
    present["sec-watch"] = true;

    $("v2Videos").innerHTML = vids.map(function (v) {
      var plat = platformOf(v.video_url);
      // Instagram, TikTok and Facebook expose no public thumbnail. The shared
      // helper fills that gap with a full-bleed branded gradient, which is
      // fine once and shouting when four sit in a row — identical loud tiles
      // that say nothing about the clip. Here they get a quiet plate with a
      // small badge instead, so the titles carry the information.
      var thumbInner = plat.noThumb
        ? '<div class="v2-thumb-blank"><span class="v2-badge">' + esc(plat.name) + "</span></div>"
        : '<img data-video-url="' + esc(v.video_url) + '" alt="">';
      return '<a class="v2-card" href="' + esc(v.video_url) + '" target="_blank" rel="noopener">' +
        '<div class="v2-thumb">' + thumbInner +
        '<div class="v2-play"><span></span></div></div>' +
        '<div class="v2-card-body">' +
          '<div class="v2-card-title">' + esc(v.title || "Untitled") + "</div>" +
          (v.caption ? '<div class="v2-card-sub">' + esc(v.caption) + "</div>" : "") +
        "</div></a>";
    }).join("");

    // Real stills only where a platform actually serves one.
    if (window.attachVideoThumb) {
      $("v2Videos").querySelectorAll("img[data-video-url]").forEach(function (img) {
        window.attachVideoThumb(img, img.getAttribute("data-video-url"));
      });
    }
  }


  // ── audio ───────────────────────────────────────────────────────────
  // Two shapes: uploaded files (media_type "audio", file_path) and linked
  // tracks ("audio_link", video_url). Files get a native player; links to
  // SoundCloud/Bandcamp can't be embedded blind, so they get a clear link.
  function renderAudio(media) {
    var files = media.filter(function (m) { return m.media_type === "audio" && m.file_path; });
    var links = media.filter(function (m) { return m.media_type === "audio_link" && m.video_url; });
    var total = files.length + links.length;
    $("v2AudioCount").textContent = total ? total + " tracks" : "";
    if (!total) return;            // section hides itself via renderNav
    present["sec-listen"] = true;

    var html = files.map(function (m) {
      return '<div class="v2-track">' +
        '<span class="v2-track-name">' + esc(m.title || "Untitled") + "</span>" +
        '<audio controls preload="none" src="' + esc(m.file_path) + '"></audio>' +
        "</div>";
    }).join("");

    html += links.map(function (m) {
      var url = (window.gfSafeHref || function (u) { return u; })(m.video_url);
      if (!url) return "";
      var direct = /\.(mp3|wav|ogg|m4a|aac|flac)(\?|$)/i.test(url);
      return '<div class="v2-track">' +
        '<span class="v2-track-name">' + esc(m.title || "Untitled") + "</span>" +
        (direct
          ? '<audio controls preload="none" src="' + esc(url) + '"></audio>'
          : '<a class="v2-track-link" href="' + esc(url) + '" target="_blank" rel="noopener">Open track &#8599;</a>') +
        "</div>";
    }).join("");

    $("v2Audio").innerHTML = html;
  }

  // ── reviews + venues played ─────────────────────────────────────────
  // Both have working modules already; mount them rather than reimplement.
  // Each hides its own section when there's nothing to show, so a new
  // artist doesn't get a "Reviews" link to an empty block.
  async function renderReviewsSection() {
    var summary = await getJSON("/api/artists/" + artistId + "/reviews/summary");
    if (!summary || !Number(summary.review_count)) return;
    present["sec-reviews"] = true;
    if (typeof window.renderRatingSummary === "function") {
      window.renderRatingSummary("v2RatingSummary", parseInt(artistId, 10));
    }
    if (typeof window.renderReviews === "function") {
      window.renderReviews("v2ReviewsList", parseInt(artistId, 10));
    }
  }

  async function renderVenuesSection() {
    if (typeof window.renderVenuesPlayed !== "function") return;
    await window.renderVenuesPlayed("v2VenuesPlayed", parseInt(artistId, 10));
    // The module owns its own markup, so presence is judged by what it
    // actually rendered rather than by assuming it found something.
    var root = $("v2VenuesPlayed");
    if (root && root.textContent.trim()) present["sec-venues"] = true;
  }

  // ── photos ──────────────────────────────────────────────────────────
  function renderPhotos(media) {
    var pics = media.filter(function (m) { return m.media_type === "picture" && m.file_path; });
    $("v2PhotoCount").textContent = pics.length ? pics.length + " photos" : "";
    if (!pics.length) { show("v2PhotosEmpty", true); return; }
    present["sec-photos"] = true;

    $("v2Photos").innerHTML = pics.map(function (p) {
      return '<figure class="v2-photo" onclick="v2OpenLb(\'' + esc(p.file_path) + '\')">' +
        '<img src="' + esc(p.file_path) + '" alt="' + esc(p.title || "") + '" loading="lazy">' +
        (p.title ? "<figcaption>" + esc(p.title) + "</figcaption>" : "") +
        "</figure>";
    }).join("");
  }

  // ── about ───────────────────────────────────────────────────────────
  function renderAbout(a) {
    present["sec-about"] = true;
    $("v2Bio").textContent = a.bio || "No bio yet.";

    var facts = [];
    if (a.artist_type) facts.push(["Type", a.artist_type]);
    if (a.band_formats) facts.push(["Lineups", a.band_formats.split(",").join(", ")]);
    if (a.repertoire) facts.push(["Repertoire", a.repertoire.split(",").join(", ")]);
    // Only when they actually are one. A blank "Tribute to" row on an
    // originals act is an unanswered question, not information.
    if (a.tribute_to && String(a.tribute_to).trim()) {
      facts.push(["Tribute to", String(a.tribute_to).trim()]);
    }
    if (a.styles) facts.push(["Styles", a.styles.split(",").join(", ")]);
    if (a.city || a.state) facts.push(["Based in", [a.city, a.state].filter(Boolean).join(", ")]);
    // Only state equipment when it's a yes — "No" invents an objection the
    // venue may not have had.
    if (a.has_own_equipment) facts.push(["Own PA", "Yes"]);
    $("v2Facts").innerHTML = facts.map(function (f) {
      return '<div class="v2-fact"><dt>' + esc(f[0]) + "</dt><dd>" + esc(f[1]) + "</dd></div>";
    }).join("");
  }

  // ── dates ───────────────────────────────────────────────────────────
  var MON = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];

  function renderDates(gigs) {
    var today = new Date(); today.setHours(0, 0, 0, 0);
    // 2026-10-09: self-reported dates belong here too. The calendar grid,
    // the day view, the all-dates list and both feeds already carry them;
    // this list was the one place still showing GigsFill bookings only, so
    // it disagreed with the calendar sitting right above it. Same normaliser
    // the rest of the page uses, so the two cannot drift.
    var all = (gigs || []).concat((calExternal || []).map(extAsGig));
    var upcoming = all.filter(function (g) {
      if (!g.date) return false;
      var d = new Date(String(g.date) + "T00:00:00");
      return d >= today;
    }).sort(function (x, y) {
      var c = String(x.date).localeCompare(String(y.date));
      return c !== 0 ? c : String(x.start_time || "").localeCompare(String(y.start_time || ""));
    });

    // "dates", not "booked" — some of these the artist entered themselves.
    $("v2DateCount").textContent = upcoming.length ? upcoming.length + " dates" : "";
    if (!upcoming.length) { show("v2DatesEmpty", true); return; }
    present["sec-dates"] = true;

    $("v2Dates").innerHTML = upcoming.slice(0, 8).map(function (g) {
      var d = new Date(String(g.date) + "T00:00:00");
      var where = [g.venue_name, [g.city, g.state].filter(Boolean).join(", ")]
                  .filter(Boolean).join(" — ");
      var time = "";
      if (g.start_time && window.formatTime12Hour) {
        time = window.formatTime12Hour(g.start_time);
        if (g.end_time) time += " – " + window.formatTime12Hour(g.end_time);
      } else if (g.start_time) {
        time = g.start_time;
      }
      // Which lineup is booked for this date — a venue comparing dates
      // cares whether it's a solo set or the full band, and the gig row
      // already carries it.
      // 2026-11-15: the server resolves which lineups to name --
      // `display_lineup_text` is the booked one on a booked gig and
      // the accepted list while a slot is open. This printed the
      // gig's whole accepted list on gigs booked months ago. See
      // gig_pay.gig_display_lineups.
      var fmt = (g.display_lineup_text
        ? g.display_lineup_text.split(",").map(function (x) { return x.trim(); })
            .filter(Boolean).join(" / ")
        : (g.band_formats || g.artist_band_formats || "")
            .split(",").map(function (x) { return x.trim(); }).filter(Boolean).join(" / "));
      // Format lives in the pill on the right, so keep it out of the meta
      // line — it was printing twice on the same row.
      var meta = time;
      return '<div class="v2-date">' +
        '<div class="v2-date-when"><div class="v2-date-mon">' + MON[d.getMonth()] + "</div>" +
        '<div class="v2-date-day">' + d.getDate() + "</div></div>" +
        '<div class="v2-date-main"><div class="v2-date-venue">' + esc(where || "Private booking") + "</div>" +
        '<div class="v2-date-meta">' + esc(meta) + "</div></div>" +
        (fmt ? '<span class="v2-date-fmt">' + esc(fmt) + "</span>" : "") +
        "</div>";
    }).join("");
  }


  // ── availability calendar ───────────────────────────────────────────
  // Opens from the nav. Keeps the month grid, because "are they free on
  // the 17th" is a spatial question, without letting an empty month own
  // the page the way the old layout did.
  var calGigs = [];
  var calExternal = [];
  var calCursor = new Date();
  var CAL_MONTHS = ["January","February","March","April","May","June",
                    "July","August","September","October","November","December"];

  function iso(d) {
    return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") +
           "-" + String(d.getDate()).padStart(2, "0");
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

  // "🎸 7:00 PM · Venue Demo". Either half can be missing — a gig with no
  // start time still belongs on the grid, and so does one whose venue or
  // artist has not resolved — so the separator only appears when there are
  // two sides to separate. The cell ellipsises what will not fit; the tooltip
  // keeps the text in full.
  function calLabel(g, name) {
    var t = g.start_time && window.formatTime12Hour
              ? window.formatTime12Hour(g.start_time) : "";
    var who = (name || "").trim();
    var icon = (CAL_ICONS[g.artist_type] || "\ud83c\udfb5") + " ";
    if (t && who) return icon + t + " \u00b7 " + who;
    return icon + (t || who || "Booked");
  }

  // A showcase with no room yet is not a booking at a venue called "TBD",
  // which is how it was reading here. Same word, same violet, same dash as
  // the artist's own calendar, so a visitor and the band are looking at the
  // same thing. A CONFIRMED showcase has a venue and a date and renders as
  // any other gig -- which is also what the artist's calendar does with it.
  function isGathering(g) {
    return !!g && !!g.showcase_status && g.showcase_status !== "confirmed";
  }

  function calLabelExt(g) {
    if (!isGathering(g)) return calLabel(g, g.venue_name);
    var t = g.start_time && window.formatTime12Hour
              ? window.formatTime12Hour(g.start_time) : "";
    return "\u25C9 " + (t ? t + " \u00b7 " : "") +
           "SHOWCASE \u00b7 " + (g.venue_city || "TBD");
  }

  /* How many have said yes, for the bubble's hover text (2026-11-21, the
   * owner: *"when hovered or clicked on, show whocount tally"*).
   *
   * The counts ride along on the gigs the calendar already fetched, so a
   * hover answers instantly. Fetching per bubble would show an empty
   * tooltip for as long as the round trip takes, which on the one surface
   * whose job is a NUMBER reads as "nobody".
   *
   * HEADS, not replies, is the figure named first: a yes from somebody
   * bringing three people is four people in the room, and the room is
   * what the number is about. The reply count is still there in the
   * parenthetical, because "12 heads" from 2 replies and from 12 replies
   * are different kinds of evidence.
   */
  function showcaseCount(g) {
    var heads = Number(g.showcase_yes_heads || 0);
    var replies = Number(g.showcase_yes_replies || 0);
    var maybe = Number(g.showcase_maybe_replies || 0);
    if (!replies && !maybe) return "no replies yet";
    var bits = [];
    if (replies) {
      bits.push(heads + (heads === 1 ? " person" : " people") + " coming"
                + (heads !== replies
                    ? " (" + replies + (replies === 1 ? " reply" : " replies") + ")"
                    : ""));
    }
    if (maybe) bits.push(maybe + " maybe");
    return bits.join(", ");
  }

  function calTitleExt(g) {
    var label = calLabelExt(g);
    if (!isGathering(g)) return label;
    return label + " \u2014 " + showcaseCount(g)
         + ". Click the day to reply.";
  }

  // The public feed needs no credential -- it carries exactly what this page
  // already shows, minus pay. So the "subscribe" affordance is just the URL,
  // offered the two ways calendars actually take one.
  function wireCalendarSubscribe() {
    var a = $("v2CalSubscribe");
    if (!a || a._wired) return;
    a._wired = true;
    var url = location.origin + "/api/artists/" + artistId + "/calendar/public.ics";
    a.addEventListener("click", function (e) {
      e.preventDefault();
      var webcal = url.replace(/^https?:/, "webcal:");
      // Apple and Outlook register webcal://, so that is genuinely one click.
      // Google does not, and its ?cid= shortcut answers "check URL" for
      // arbitrary .ics feeds, so Google users get the link to paste.
      if (window.confirm(
            "Subscribe to " + (window.__v2ArtistName || "this artist") + "'s dates?\n\n" +
            "OK — open in Apple Calendar or Outlook.\n" +
            "Cancel — copy the link for Google Calendar " +
            "(paste into Other calendars \u2192 From URL).")) {
        window.location.href = webcal;
      } else {
        try {
          navigator.clipboard.writeText(url);
          a.textContent = "\u2713 Link copied";
          setTimeout(function () {
            a.innerHTML = "\uD83D\uDCC5 Subscribe to Calendar Feed";
          }, 2200);
        } catch (_) {
          window.prompt("Copy this calendar link:", url);
        }
      }
    });
  }

  function renderCal() {
    var y = calCursor.getFullYear(), m = calCursor.getMonth();
    $("v2CalMonth").textContent = CAL_MONTHS[m] + " " + y;

    var first = new Date(y, m, 1).getDay();
    var days = new Date(y, m + 1, 0).getDate();
    var prevLast = new Date(y, m, 0).getDate();
    var todayStr = iso(new Date());
    var html = "";

    /* One builder for every cell in the grid, including the days either
       side of this month that the grid spills into. Those used to be a
       number and nothing else -- so two showcases on Dec 2 and Dec 3 were
       invisible in the November grid although the cells for them were
       sitting right there at the bottom (2026-11-11, owner). They stay
       dimmed, because they are not this month; they just carry what is on
       them. */
    function cell(ds, num, other) {
      var onDay = calGigs.filter(function (g) { return String(g.date) === ds; });
      var extDay = calExternal.filter(function (g) { return String(g.date) === ds; });
      var busy = onDay.length || extDay.length;
      var cls = "v2-cal-cell" + (other ? " other" : "") +
                (busy ? " booked" : "") + (ds === todayStr ? " today" : "");
      // Every date with something on it opens the detail view, including
      // self-reported ones. They have no gig record behind them, so the
      // detail is built from what the artist typed in (see extAsGig).
      var click = busy ? ' onclick="v2OpenDay(\'' + ds + '\')"' : "";
      var out = '<div class="' + cls + '"' + click +
                '><div class="v2-cal-num">' + num + "</div>";
      // Time and venue, the way the artist's own calendar reads. A bare time
      // in a cell says a night is taken but not where, which is the one thing
      // a visitor reading someone's diary actually wants off the grid. The
      // full text stays in the tooltip for when the cell truncates.
      onDay.forEach(function (g) {
        out += '<div class="v2-cal-gig" title="' + esc(calLabel(g, g.venue_name)) + '">' +
               esc(calLabel(g, g.venue_name)) + "</div>";
      });
      // 2026-10-05: these render identically to GigsFill bookings. They were
      // greyed with a dashed border to avoid implying a booking we brokered,
      // but to a visitor reading the calendar the distinction is noise -- a
      // date the band is playing is a date the band is playing, and two
      // visual languages in one grid just read as a rendering bug.
      extDay.forEach(function (g) {
        var label = calLabelExt(g);
        // The TITLE says more than the label: the cell truncates, and the
        // count is what the owner asked to see on hover.
        out += '<div class="v2-cal-gig' + (isGathering(g) ? " showcase" : "") +
               '" title="' + esc(calTitleExt(g)) + '">' + esc(label) + "</div>";
      });
      return out + "</div>";
    }

    // Leading days carry real numbers rather than blanks, so the grid reads
    // as a continuous month rather than starting with holes.
    for (var i = first - 1; i >= 0; i--) {
      var pd = new Date(y, m, -i);            // last month, counting back
      html += cell(iso(pd), prevLast - i, true);
    }
    for (var d = 1; d <= days; d++) {
      html += cell(
        y + "-" + String(m + 1).padStart(2, "0") + "-" + String(d).padStart(2, "0"),
        d, false);
    }
    // Trailing days so the final week isn't a ragged row.
    var cells = first + days;
    var trail = (7 - (cells % 7)) % 7;
    for (var k = 1; k <= trail; k++) {
      html += cell(iso(new Date(y, m + 1, k)), k, true);
    }
    $("v2CalGrid").innerHTML = html;
    wireCalendarSubscribe();
  }


  // Clicking a booked day swaps the modal body for that day's detail rather
  // than stacking a second modal on top of the first — one layer, with a way
  // back. Slots are fetched per gig so multi-slot nights list every artist.
  // A self-reported date, in the shape the day renderer already reads, so
  // there is one rendering path rather than two that drift apart. Everything
  // here is what the artist typed when they added the date: one address
  // string rather than the venue table's split fields, and a lineup array
  // rather than a comma string.
  function extAsGig(x) {
    return {
      _external: true,
      id: "ext-" + x.id,
      date: x.date,
      start_time: x.start_time,
      end_time: x.end_time,
      venue_name: x.venue_name,
      // No GigsFill venue behind it, so the name renders as plain text —
      // linking to a venue profile that does not exist would 404.
      venue_id: null,
      address_line_1: x.venue_address || "",
      address_line_2: "",
      city: x.venue_city,
      state: x.venue_state,
      postal_code: "",
      band_formats: (x.lineup || []).join(","),
      // Carried through so the day view can say what this night is. A
      // confirmed showcase is just a gig by then, so only the gathering
      // ones are marked.
      _gathering: isGathering(x),
      // The tally and the reply form both live in the day view now, so
      // the counts have to survive this mapping -- the day renderer reads
      // this shape and not the raw external-gig row.
      _extId: x.id,
      _scYesReplies: Number(x.showcase_yes_replies || 0),
      _scYesHeads: Number(x.showcase_yes_heads || 0),
      _scMaybe: Number(x.showcase_maybe_replies || 0),
      _scTotal: Number(x.showcase_total_replies || 0),
      _scDeadline: x.showcase_deadline || "",
      // Nothing to fetch: the artist whose page this is, is the act.
      _slots: []
    };
  }

  /* The tally and the reply form, for a showcase still counting heads.
   *
   * 2026-11-21, the owner: *"when hovered or clicked on, show whocount
   * tally, on gig modal allow random people to enter name email and choose
   * yes/maybe/no"*.
   *
   * Only on a GATHERING showcase. A confirmed one has a room and a date
   * and is an ordinary gig by then -- a reply form on it would be asking
   * people to RSVP to something that is simply happening. And nothing at
   * all on a real booking, which is not the band's to take replies for.
   *
   * Replies from here are counted APART from the artist's own list (the
   * server files them `source='public'`), so the figure the band carries
   * to a venue stays one they can defend. The page does not belabor that
   * to the visitor -- it is the artist's distinction, not theirs.
   */
  function showcaseBlock(g) {
    if (!g._gathering) return "";
    var id = "scR" + g._extId;
    return '<div class="v2-sc-rsvp" id="' + id + '">' +
      '<div class="v2-sc-tally">' + esc(showcaseCount({
        showcase_yes_heads: g._scYesHeads,
        showcase_yes_replies: g._scYesReplies,
        showcase_maybe_replies: g._scMaybe
      })) + '</div>' +
      '<div class="v2-sc-ask">The band is looking for a room for this ' +
        'night. Saying you would come is what gets it booked.</div>' +
      '<div class="v2-sc-form">' +
        '<input id="' + id + 'n" type="text" placeholder="Your name" ' +
          'maxlength="80" autocomplete="name">' +
        '<input id="' + id + 'e" type="email" placeholder="Your email" ' +
          'maxlength="120" autocomplete="email" inputmode="email">' +
        /* The same control the showcase page uses (2026-11-22, the
           owner: *"do it like we did on the other page"*). It was a
           hand-made five-option list here, which was wrong twice over:
           it stopped at "5+ of us" when the server accepts 20, and its
           "5+" carried the VALUE 6, so a visitor bringing eight was
           recorded as six. The list is `gf-party-size.js` now, whose last
           option is the server's own `MAX_PARTY`. */
        '<label class="v2-sc-party"><span>How many of you?</span>' +
          '<select id="' + id + 'p" aria-label="How many of you">' +
            (window.gfPartyOptions ? window.gfPartyOptions(1)
                                   : '<option value="1">1</option>') +
          '</select></label>' +
      '</div>' +
      '<div class="v2-sc-btns">' +
        '<button type="button" class="v2-sc-btn yes" ' +
          'onclick="v2ShowcaseReply(' + Number(g._extId) + ",'yes')\">" +
          "I'm in</button>" +
        '<button type="button" class="v2-sc-btn maybe" ' +
          'onclick="v2ShowcaseReply(' + Number(g._extId) + ",'maybe')\">" +
          "Maybe</button>" +
        '<button type="button" class="v2-sc-btn no" ' +
          'onclick="v2ShowcaseReply(' + Number(g._extId) + ",'no')\">" +
          "Can't make it</button>" +
      '</div>' +
      '<div class="v2-sc-msg" id="' + id + 'm" role="status"></div>' +
    '</div>';
  }

  /* Send one reply. The email is the only required field -- the artist has
   * to be able to tell them where and when, and everything else is a
   * nicety. A `no` is sent like any other answer: the difference between
   * "nobody answered" and "they answered and cannot come" is exactly the
   * information the band needs.
   *
   * The buttons are disabled for the round trip, because two clicks would
   * be two requests against a 20/hour limit, and the second would come
   * back refused and read as the first having failed.
   */
  window.v2ShowcaseReply = async function (extId, answer) {
    var id = "scR" + extId;
    var box = $(id);
    var msg = $(id + "m");
    var say = function (t, bad) {
      if (!msg) return;
      msg.textContent = t;
      msg.className = "v2-sc-msg" + (bad ? " bad" : "");
    };
    var emailEl = $(id + "e");
    var email = (emailEl && emailEl.value || "").trim();
    if (!email || email.indexOf("@") < 1) {
      say("We need an email so the band can tell you where and when.", true);
      if (emailEl) emailEl.focus();
      return;
    }
    var btns = box ? box.querySelectorAll("button") : [];
    for (var i = 0; i < btns.length; i++) btns[i].disabled = true;
    say("Sending\u2026");
    try {
      var r = await fetch("/api/public/artists/" + Number(artistId) +
                          "/gigs/" + Number(extId) + "/rsvp", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: email,
          name: ($(id + "n") && $(id + "n").value || "").trim(),
          answer: answer,
          party_size: Number(($(id + "p") && $(id + "p").value) || 1)
        })
      });
      var out = await r.json().catch(function () { return {}; });
      if (!r.ok) throw new Error(out.detail || "Could not send that.");
      /* Repaint the tally from the SERVER's answer rather than adding one
         locally: a visitor changing a previous reply moves a count without
         adding to it, and guessing would show them a number that is wrong
         until they reload. */
      var sc = out.showcase || {};
      var t = sc.tally || {};
      var tallyEl = box && box.querySelector(".v2-sc-tally");
      if (tallyEl) {
        tallyEl.textContent = showcaseCount({
          showcase_yes_heads: (t.yes || {}).heads,
          showcase_yes_replies: (t.yes || {}).replies,
          showcase_maybe_replies: (t.maybe || {}).replies
        });
      }
      var form = box && box.querySelector(".v2-sc-form");
      if (form) form.style.display = "none";
      var btnRow = box && box.querySelector(".v2-sc-btns");
      if (btnRow) btnRow.style.display = "none";
      say(answer === "no"
            ? "Thanks for letting them know."
            : answer === "maybe"
              ? "Noted as a maybe \u2014 they will email you when there is a room."
              : "You are on the list. They will email you when there is a room.");
    } catch (e) {
      for (var j = 0; j < btns.length; j++) btns[j].disabled = false;
      say((e && e.message) || "Could not send that.", true);
    }
  };

  window.v2OpenDay = async function (ds) {
    var dayGigs = calGigs.filter(function (g) { return String(g.date) === ds; })
      .concat(calExternal.filter(function (g) { return String(g.date) === ds; })
                         .map(extAsGig));
    if (!dayGigs.length) return;
    // A night with both kinds reads in clock order, not source order.
    dayGigs.sort(function (a, b) {
      return String(a.start_time || "").localeCompare(String(b.start_time || ""));
    });

    await Promise.all(dayGigs.map(async function (g) {
      if (g._slots) return;
      var r = await getJSON("/api/gigs/" + g.id + "/slots/public");
      g._slots = r || [];
    }));

    var parts = ds.split("-").map(Number);
    var pretty = new Date(parts[0], parts[1] - 1, parts[2]).toLocaleDateString("en-US", {
      weekday: "long", month: "long", day: "numeric", year: "numeric"
    });

    var rows = dayGigs.map(function (g) {
      var t = g.start_time && window.formatTime12Hour ? window.formatTime12Hour(g.start_time) : "";
      if (g.end_time && window.formatTime12Hour) t += " – " + window.formatTime12Hour(g.end_time);
      var where = [g.city, g.state].filter(Boolean).join(", ");
      // Full street address on its own line. City and state alone answer
      // "roughly where", which is enough to decide whether to care but not
      // enough to go — and this detail view is what someone opens once they
      // have decided to. Linked to Maps with the canonical universal search
      // URL the rest of the app uses, so it opens web Maps on desktop and
      // hands off to the native app on a phone.
      var addr = [g.address_line_1, g.address_line_2, where,
                  (g.postal_code && g.postal_code !== "null") ? g.postal_code : ""]
                 .filter(Boolean).join(", ");
      var addrLine = addr
        ? '<div class="v2-day-addr"><a href="https://www.google.com/maps/search/?api=1&query=' +
          encodeURIComponent(addr) + '" target="_blank" rel="noopener noreferrer" ' +
          'title="Open in Google Maps">' + esc(addr) + "</a></div>"
        : "";
      var venue = g._gathering
        ? '<span class="v2-day-sc">\u25C9 Showcase</span>' +
          '<span class="v2-day-tbc">Venue to be confirmed</span>'
        : g.venue_id
          ? '<a href="/app/venue-profile.html?venue_id=' + Number(g.venue_id) +
            '" target="_blank" rel="noopener">' + esc(g.venue_name || "") + "</a>"
          : esc(g.venue_name || "");
      var who = (g._slots || []).filter(function (sl) {
        return sl.status === "booked" && sl.artist_name;
      }).map(function (sl) { return esc(sl.artist_name); });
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
          '<div class="v2-day-venue">' + venue + "</div>" +
          addrLine +
          '<div class="v2-day-meta">' +
            (fmt ? esc(fmt) : "") +
            (who.length ? (fmt ? '<span class="v2-day-sep">·</span>' : "") + who.join(", ") : "") +
          "</div>" +
          showcaseBlock(g) +
        "</div></div>";
    }).join("");

    // Header carries the date now. Month navigation is meaningless once
    // you've picked a specific night, and "Availability" is the wrong
    // title for a single booking.
    // Day view keeps the same "Show All Booked Dates" control as the grid,
    // so the full list is reachable from here too. Month stepping goes —
    // it means nothing once a specific night is on screen. Closing and
    // reopening Calendar returns to the grid.
    $("v2ModalTitle").textContent = pretty;
    $("v2ModalTitle").style.display = "block";
    $("v2ModalHead").classList.add("day");
    $("v2CalNavGroup").style.display = "none";

    $("v2CalDayBody").innerHTML = rows;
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


  // "Show All Booked Dates" — hands off to the shared public gigs list
  // modal (the same one the live profile uses), so the sortable/exportable
  // list isn't reimplemented here. Multi-slot gigs expand to one row per
  // slot this artist actually holds, otherwise a four-slot night would
  // look like four of their bookings.
  window.v2ShowAllBooked = function () {
    if (typeof window.openPublicGigsListModal !== "function") return;

    // Hand off rather than stack. Leaving the calendar open underneath
    // means the list's X reveals a modal the user has finished with and
    // has to dismiss again — two closes for one exit. Closing here makes
    // the list's own X the single way out, whether it was opened from the
    // month grid or from a day's detail.
    window.v2CloseCal();

    var rows = [];
    (calGigs || []).forEach(function (g) {
      var slots = Array.isArray(g.slots) ? g.slots : [];
      var multi = slots.length > 1;
      if (slots.length) {
        slots.forEach(function (sl) {
          if (sl.status !== "booked") return;
          if (String(sl.artist_id) !== String(artistId)) return;
          rows.push({
            date: g.date, venue_id: g.venue_id, venue_name: g.venue_name || "",
            address_line_1: g.address_line_1 || "", address_line_2: g.address_line_2 || "",
            city: g.city || "", state: g.state || "",
            start_time: sl.start_time || g.start_time,
            end_time: sl.end_time || g.end_time,
            title: g.title || "", is_multi_slot: multi, slot_number: sl.slot_number
          });
        });
      } else if (g.status === "booked") {
        rows.push({
          date: g.date, venue_id: g.venue_id, venue_name: g.venue_name || "",
          address_line_1: g.address_line_1 || "", address_line_2: g.address_line_2 || "",
          city: g.city || "", state: g.state || "",
          start_time: g.start_time, end_time: g.end_time,
          title: g.title || "", is_multi_slot: false, slot_number: null
        });
      }
    });
    // Self-reported dates belong in this list too -- it is the artist's
    // full diary, and leaving them out meant the list and the calendar
    // disagreed about which nights are taken. Same normaliser the day view
    // uses, so the two cannot drift. The modal sorts by date itself, so
    // these interleave rather than piling up at the end.
    (calExternal || []).forEach(function (x) {
      var g = extAsGig(x);
      rows.push({
        date: g.date, venue_id: null, venue_name: g.venue_name || "",
        address_line_1: g.address_line_1, address_line_2: "",
        city: g.city || "", state: g.state || "",
        start_time: g.start_time, end_time: g.end_time,
        title: "", is_multi_slot: false, slot_number: null
      });
    });

    var name = (window.__v2ArtistName || "artist");
    var slug = name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
    window.openPublicGigsListModal({
      title: "\uD83D\uDCC5 All Booked Gigs — " + name,
      rows: rows,
      exportBasename: slug + "_booked_gigs",
      columns: ["date", "time", "venue", "address"]
    });
  };

  // Kept for any caller that still asks for the calendar by name. There is
  // nothing to open now, so it puts the section back on the month grid and
  // scrolls there.
  // Collapsed by default on this page. The nav link is an ordinary anchor, so
  // it would otherwise scroll to a heading with nothing under it — opening on
  // the way there is what makes the link mean what it says.
  window.v2ToggleCal = function (force) {
    var sec = $("sec-calendar");
    if (!sec) return;
    var open = (force === true) ? true
             : (force === false) ? false
             : sec.classList.contains("shut");
    sec.classList.toggle("shut", !open);
    var btn = $("v2CalToggle");
    if (btn) {
      btn.innerHTML = (open ? "&#128197; Hide calendar" : "&#128197; Show calendar");
      btn.setAttribute("aria-expanded", open ? "true" : "false");
    }
    if (open) {
      // Always the month grid, never the day detail. Hide returns the
      // section to its default state (below), so Show has nothing to
      // restore and should not try to -- landing back on one night's
      // detail would be reopening something the visitor closed.
      window.v2BackToCal();
      renderCal();
    } else {
      // Inline styles outrank the stylesheet, so EVERY inline `display`
      // inside this section has to be cleared for
      // `#sec-calendar.shut .v2-cal-body { display: none }` to win.
      //
      // That was fixed for #v2CalMain on 2026-10-24 and the fix stopped
      // one element short. #v2CalDay is its sibling, carries the same
      // `.v2-cal-body` class, and `v2OpenDay` sets `display:block` on it
      // -- so after clicking a gig bubble, Hide collapsed the grid and
      // left the day detail sitting there (2026-11-21, the owner: *"it
      // opens up the information at the top there. But clicking the Hide
      // calendar button does not work properly. It should simply hide
      // everything as if we're in a default state"*).
      //
      // `v2BackToCal()` FIRST, so the section goes back to the state it
      // was in before anybody clicked a night -- day view off, nav group
      // back, date heading hidden, `.day` off the header. Then the two
      // inline displays it and `v2OpenDay` left behind are cleared, which
      // hands control to `.shut` rather than fighting it with !important.
      //
      // Order matters: `v2BackToCal` sets `display:block` on #v2CalMain,
      // so clearing before calling it would put the inline style straight
      // back and this would be the same bug again.
      window.v2BackToCal();
      ["v2CalMain", "v2CalDay"].forEach(function (id) {
        var el = $(id);
        if (el) el.style.removeProperty("display");
      });
    }
  };

  window.v2OpenCal = function () {
    window.v2ToggleCal(true);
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

  // ── setlist ─────────────────────────────────────────────────────────
  var SETLIST_PREVIEW = 60;   // enough to judge range without a wall of text

  function renderSetlist(data) {
    var songs = (data && data.songs) || [];
    $("v2SongCount").textContent = songs.length ? songs.length + " songs" : "";
    if (!songs.length) { show("v2SongsEmpty", true); return; }
    present["sec-setlist"] = true;

    function line(s) {
      return '<div class="v2-song">' +
        '<span class="v2-song-t">' + esc(s.song_title || "") + "</span>" +
        (s.original_artist ? ' <span class="v2-song-a">(' + esc(s.original_artist) + ")</span>" : "") +
        "</div>";
    }

    // Long lists collapse. Bands with 200 songs shouldn't push every other
    // section off the page, but the count is visible so nothing looks hidden.
    if (songs.length > SETLIST_PREVIEW) {
      $("v2Songs").innerHTML = songs.slice(0, SETLIST_PREVIEW).map(line).join("");
      var more = document.createElement("div");
      more.className = "v2-song-more";
      more.innerHTML = '<button type="button" class="v2-btn ghost" id="v2SongMore">' +
                       "Show all " + songs.length + " songs</button>";
      $("v2Songs").parentNode.insertBefore(more, $("v2Songs").nextSibling);
      document.getElementById("v2SongMore").addEventListener("click", function () {
        $("v2Songs").innerHTML = songs.map(line).join("");
        more.remove();
      });
    } else {
      $("v2Songs").innerHTML = songs.map(line).join("");
    }
  }

  // ── social + contact ────────────────────────────────────────────────
  var SOCIAL = [
    ["website",   "website_url",   "Website"],
    ["instagram", "instagram_url", "Instagram"],
    ["spotify",   "spotify_url",   "Spotify"],
    ["youtube",   "youtube_url",   "YouTube"],
    ["facebook",  "facebook_url",  "Facebook"],
    ["twitter",   "twitter_url",   "X"],
    ["tiktok",    "tiktok_url",    "TikTok"]
  ];

  // 2026-10-05: tip jar. The money never touches GigsFill -- these link
  // straight to the artist's own Venmo/PayPal. The server only sends the
  // handles when the artist opted in, so an absent handle here means either
  // "never set one" or "set but kept private"; both render nothing.
  function renderTips(a) {
    var PROVIDERS = [
      { key: "venmo",  label: "Venmo",  color: "#008CFF", at: "@" },
      { key: "paypal", label: "PayPal", color: "#0070E0", at: "" }
    ];
    var live = PROVIDERS.filter(function (p) { return (a[p.key + "_handle"] || "").trim(); });
    if (!live.length) { present["sec-tips"] = false; return; }
    present["sec-tips"] = true;

    // Both can be set, and plenty of artists will set both -- one card each,
    // same size, side by side. They wrap to a column on a phone, which is
    // where this gets used: someone standing in the room, pointing a camera.
    // No max-width here. A 62ch measure is right for a paragraph, but this
    // is a single sentence of instruction and capping it broke the line
    // roughly in half on a desktop. It still wraps on narrower screens --
    // the section container is the limit.
    var html = '<p style="color:var(--v2-dimmer);font-size:0.92rem;margin:0 0 22px;line-height:1.6;">' +
      'Scan with your phone camera, or tap a card, to send ' + esc(a.name || "them") +
      ' a tip. It goes straight to them — GigsFill takes nothing.</p>' +
      '<div style="display:flex;gap:18px;flex-wrap:wrap;">';

    live.forEach(function (p) {
      var handle = a[p.key + "_handle"].trim();
      var qr = "/api/tip-qr.svg?provider=" + encodeURIComponent(p.key) +
               "&handle=" + encodeURIComponent(handle);
      var href = p.key === "venmo"
        ? "https://venmo.com/u/" + encodeURIComponent(handle)
        : "https://paypal.me/" + encodeURIComponent(handle);
      html +=
        '<a href="' + esc(href) + '" target="_blank" rel="noopener noreferrer" ' +
          'class="v2-tip-card" style="--tip-brand:' + p.color + ';">' +
          '<span class="v2-tip-brand">' + esc(p.label) + '</span>' +
          // A QR has to stay dark-on-light to scan, so it keeps its own white
          // plate rather than inheriting the page's dark theme.
          '<span class="v2-tip-plate">' +
            '<img src="' + esc(qr) + '" loading="lazy" ' +
              'alt="' + esc(p.label) + ' tip QR code for ' + esc(a.name || "") + '" />' +
          '</span>' +
          '<span class="v2-tip-handle">' + esc(p.at + handle) + '</span>' +
        '</a>';
    });
    html += "</div>";
    $("v2Tips").innerHTML = html;
  }

  function renderContact(a) {
    present["sec-contact"] = true;

    // Honour the artist's own ordering when they've set one.
    var order = (a.social_order || "").split(",").map(function (s) { return s.trim(); }).filter(Boolean);
    var list = SOCIAL.slice().sort(function (x, y) {
      var ix = order.indexOf(x[0]); var iy = order.indexOf(y[0]);
      return (ix < 0 ? 99 : ix) - (iy < 0 ? 99 : iy);
    });

    var icon = window.gfSocialIcon || function () { return ""; };
    var color = window.gfBrandColor || function () { return "#9ca3af"; };
    var safe = window.gfSafeHref || function (u) { return u; };

    var html = "";
    list.forEach(function (s) {
      var url = safe(a[s[1]]);
      if (!url) return;
      if (s[0] === "website" && !a.website_public) return;
      // Website tile carries the artist's name — "this is who you'll
      // reach" reads better than the generic word.
      var label = (s[0] === "website") ? (a.name || "Website") : s[2];
      html += '<a class="v2-social-tile" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer" ' +
              'style="--brand:' + color(s[0]) + '" title="' + esc(label) + '">' +
              '<span class="v2-social-ico">' + icon(s[0]) + "</span>" +
              "<span>" + esc(label) + "</span></a>";
    });
    $("v2Social").innerHTML = html || '<span class="v2-empty">No links yet.</span>';

    // "Book <artist>" restated what the page is for. The useful content is
    // the contact itself, so lead with it.
    //
    // 2026-12-26: the email and phone are behind a session now. The SERVER
    // decides that (`services/booking_contact.for_viewer`) and sends the
    // name plus `booking_contact_private`; this only renders what it was
    // given. Do not re-derive it here -- a value the renderer withholds is
    // still sitting in the JSON a scraper reads, which is the whole reason
    // the gate is server-side.
    var booking = (a.booking_contact || "").trim();
    var gated = !!a.booking_contact_private;
    var value;
    if (booking && gated) {
      value = linkifyContact(booking) + _signInToContact("email and phone");
    } else if (booking) {
      value = linkifyContact(booking);
    } else if (gated) {
      value = _signInToContact("contact details", true);
    } else {
      value = "Not listed";
    }
    $("v2Contact").innerHTML =
      '<div class="v2-contact-line">' +
        '<span class="v2-contact-label">Contact:</span>' +
        '<span class="v2-contact-value">' + value + "</span>" +
      "</div>" +
      '<span id="v2ContactAction"></span>';
  }

  // The way back in, carrying this page so the visitor lands where they
  // were. Same `?redirect=` shape `auth.guard.js` bounces through.
  function _signInToContact(what, soleContent) {
    var back = encodeURIComponent(
      location.pathname + location.search + location.hash);
    return (soleContent ? "" : "<br>") +
      '<a class="v2-contact-signin" href="/app/index.html?redirect=' + back +
      '">Sign in to see ' + esc(what) + "</a>";
  }

  // Make the email and phone inside a freeform contact string tappable.
  // It's one field the artist types however they like, so this matches
  // rather than parses — anything unrecognized is left as escaped text.
  function linkifyContact(raw) {
    var out = esc(raw);
    out = out.replace(/([A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,})/gi, function (m) {
      return '<a href="mailto:' + m + '">' + m + "</a>";
    });
    // US-ish numbers: (805) 231-0046, 805-231-0046, 805.231.0046
    out = out.replace(/(\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4})/g, function (m) {
      var digits = m.replace(/\D/g, "");
      if (digits.length !== 10) return m;
      return '<a href="tel:+1' + digits + '">' + m + "</a>";
    });
    return out;
  }

  // ── nav ─────────────────────────────────────────────────────────────
  function renderNav() {
    var html = "";
    SECTIONS.forEach(function (s) {
      // Calendar is an action, not an anchor — it opens the modal.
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

    // Highlight whichever section is in view. Cheap scroll handler rather
    // than IntersectionObserver so behavior is obvious when debugging.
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

  // ── lightbox ────────────────────────────────────────────────────────
  window.v2OpenLb = function (src) {
    $("v2LbImg").src = src;
    $("v2Lb").classList.add("open");
  };
  window.v2CloseLb = function () { $("v2Lb").classList.remove("open"); };
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") window.v2CloseLb();
  });
  document.addEventListener("click", function (e) {
    if (e.target && e.target.id === "v2Lb") window.v2CloseLb();
  });

  // ── boot ────────────────────────────────────────────────────────────
  (async function init() {
    if (!artistId) {
      document.querySelector("main").innerHTML =
        '<div class="v2-wrap" style="padding:60px 0;"><p class="v2-empty">No artist specified.</p></div>';
      return;
    }

    var results = await Promise.all([
      getJSON("/api/artists/" + artistId),
      getJSON("/api/artists/" + artistId + "/media"),
      getJSON("/api/artists/" + artistId + "/gigs/public"),
      getJSON("/api/artists/" + artistId + "/setlist"),
      getJSON("/api/public/artists/" + artistId + "/external-gigs")
    ]);
    var artist = results[0], media = results[1] || [], gigs = results[2] || [],
        setlist = results[3];
    calExternal = results[4] || [];

    if (!artist) {
      document.querySelector("main").innerHTML =
        '<div class="v2-wrap" style="padding:60px 0;"><p class="v2-empty">Artist not found.</p></div>';
      return;
    }

    renderHero(artist, media);
    renderAudio(media);
    renderVideos(media);
    renderPhotos(media);
    renderAbout(artist);
    renderDates(gigs);
    renderSetlist(setlist);
    renderTips(artist);
    renderContact(artist);
    renderNav();

    calGigs = gigs;
    // The calendar is on the page now, so it has to be drawn on load rather
    // than when a modal opens. It is always present — an empty month is the
    // honest answer to "when are they free", which is the point of showing
    // the grid at all, and the nav link would otherwise disappear for exactly
    // the artists a venue is most likely to be able to book.
    present["sec-calendar"] = true;
    renderCal();
    renderNav();
    // Both ways in: the nav link, and a shared or bookmarked #sec-calendar.
    document.addEventListener("click", function (e) {
      var a = e.target.closest ? e.target.closest('a[href="#sec-calendar"]') : null;
      if (a) window.v2ToggleCal(true);
    });
    if (location.hash === "#sec-calendar") window.v2ToggleCal(true);
    await renderReviewsSection();
    await renderVenuesSection();
    renderNav();          // re-run: reviews/venues resolve after the first pass
    await renderAction(artist);
    // Mirror whatever the hero resolved to, so the page doesn't offer two
    // different answers to "what can I do about this artist".
    var mirror = $("v2ContactAction");
    var heroAction = $("v2Cta").lastElementChild;
    if (mirror && heroAction && !heroAction.hasAttribute("data-noMirror")) {
      mirror.innerHTML = heroAction.outerHTML;
    }
  })();
})();
