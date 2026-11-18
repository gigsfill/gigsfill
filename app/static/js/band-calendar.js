/**
 * Band calendar — member days off
 * ===============================
 * 2026-10-04. Replaces the date-range + reason forms that fed
 * `user_availability` and `artist_availability`.
 *
 * Members click days they're gone. No reason is collected: in practice it was
 * blank or "Out of Town", and nobody making a booking decision ever saw it.
 *
 * Two mounts, same grid:
 *   mode "band" — on the artist's Availability tab. Clicking toggles YOUR day
 *                 for that band, and the grid shows every member's days so the
 *                 band can see at a glance when everyone is free.
 *   mode "me"   — on your own profile. Clicking marks you off across EVERY
 *                 band you play in, because "I'm away that weekend" is a fact
 *                 about you, not about one band.
 *
 * Member days are SOFT and always have been. They never make the artist
 * unavailable — a band that plays as a four-piece and sometimes as a duo must
 * still be bookable when the drummer is out, so booking only warns and names
 * who is away. Only an explicit band-wide mark (admin, deliberate, for a
 * hiatus or a tour) hard-blocks, because that one also pulls the artist out of
 * preferred-artist blasts and the open-gig digest.
 *
 * Usage:
 *   window.gfBandCalendar.mount({ el: 'bandCalendar', mode: 'band', artistId: 7 })
 *   window.gfBandCalendar.mount({ el: 'myCalendar',   mode: 'me' })
 */
(function () {
  "use strict";

  var MONTHS = ["January", "February", "March", "April", "May", "June",
                "July", "August", "September", "October", "November", "December"];
  // Long enough not to fire while scrolling, short enough not to feel stuck.
  var LONG_PRESS_MS = 450;
  var DOW = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  // Local-time ISO. new Date().toISOString() is UTC, which puts anyone west of
  // Greenwich on the wrong day for most of the evening — the exact hours a
  // musician is likely to be filling this in.
  function iso(d) {
    return d.getFullYear() + "-" +
           String(d.getMonth() + 1).padStart(2, "0") + "-" +
           String(d.getDate()).padStart(2, "0");
  }

  function initials(name) {
    var parts = String(name || "").trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return "?";
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
  }

  // Stable per-person colour so the same member reads the same across months.
  function hueFor(id) { return (Number(id) * 47) % 360; }

  // The BOOKED badge, built once for both calendars. The member page labels it
  // with the band ("BOOKED – Fridays Past"), because the question there is
  // which of their bands; the band page labels it with the venue, because the
  // band is a given and the venue is the useful half. Whichever the payload
  // carries is what gets drawn — the band calendar is never sent another
  // band's name, so there is nothing here to leak.
  function gigTag(booked) {
    if (!booked || !booked.length) return "";
    var label = booked[0].artist_name || booked[0].venue_name || "";
    var title = booked.map(function (g) {
      return (g.artist_name ? "Booked with " + g.artist_name : "Booked") +
             (g.venue_name ? " at " + g.venue_name : "");
    }).join(", ");
    return '<span class="gfbc-gig-tag" title="' + esc(title) + '"><b>BOOKED</b>' +
           (label ? " \u2013 " + esc(label) : "") +
           (booked.length > 1 ? " +" + (booked.length - 1) : "") + "</span>";
  }

  function injectStyles() {
    if (document.getElementById("gfBandCalStyles")) return;
    var css = document.createElement("style");
    css.id = "gfBandCalStyles";
    css.textContent = [
      ".gfbc { --gfbc-off: #f59e0b; --gfbc-block: #ef4444; }",
      ".gfbc-head { display:flex; align-items:center; justify-content:space-between; gap:10px; margin-bottom:10px; }",
      ".gfbc-title { font-size:0.95rem; font-weight:700; color:var(--text); }",
      ".gfbc-nav { display:flex; gap:6px; }",
      ".gfbc-nav button, .gfbc-today { background:rgba(255,255,255,0.06); border:1px solid var(--border);",
      "  color:var(--text); border-radius:6px; cursor:pointer; font-size:0.78rem; padding:4px 10px; }",
      ".gfbc-nav button:hover, .gfbc-today:hover { border-color:var(--cyan); color:var(--cyan); }",
      /* The one instruction that matters, against the grid rather than in
         the prose above the card — people start clicking before they read. */
      ".gfbc-banner { margin:0 0 8px; padding:7px 12px; border-radius:7px;",
      "  background:rgba(239,68,68,0.14); border:1px solid rgba(239,68,68,0.5);",
      "  color:#fca5a5; font-size:0.82rem; font-weight:600; text-align:center; }",
      ".gfbc-banner b { color:#fff; text-decoration:underline; }",
      ".gfbc-subnote { margin:-4px 0 8px; font-size:0.74rem; color:var(--text-gray);",
      "  text-align:center; }",
      ".gfbc-subnote b { color:var(--text); }",
      /* The repeat row sits under the band choice and is quieter than it:
         marking one day is the common act, repeating it is the occasional
         one, and the buttons reach a year of the calendar at a time. */
      ".gfbc-repeat { display:flex; align-items:center; gap:8px; flex-wrap:wrap;",
      "  margin-top:10px; padding-top:9px;",
      "  border-top:1px solid rgba(148,163,184,0.16); }",
      ".gfbc-repeat-lbl { font-size:0.74rem; color:var(--text-gray); }",
      ".gfbc-rep { background:rgba(255,255,255,0.05); border:1px solid var(--border);",
      "  color:var(--text-gray); border-radius:11px; padding:2px 10px;",
      "  font-size:0.72rem; cursor:pointer; }",
      ".gfbc-rep:hover { border-color:var(--cyan); color:var(--cyan); }",
      /* The weekday picker. Scrollable rather than paged: a year of one
         weekday is ~53 rows, which is long but not so long that paging it
         would be kinder than a scroll. */
      /* nowrap so "Repeat for the Next" cannot break across two lines, and
         the select sizes to its content rather than filling the row. */
      ".gfbc-pick-range { display:flex; align-items:center; gap:8px; margin:0 0 10px;",
      "  font-size:0.8rem; color:var(--text); white-space:nowrap; }",
      ".gfbc-pick-range > span { white-space:nowrap; }",
      ".gfbc-pick-months { background:#0f1116; border:1px solid var(--border);",
      "  color:var(--text); border-radius:6px; padding:4px 8px; font-size:0.8rem;",
      "  width:auto; min-width:0; flex:0 0 auto; }",
      ".gfbc-pick-note { margin:0 0 10px; font-size:0.76rem; color:var(--text-gray);",
      "  line-height:1.5; }",
      ".gfbc-pick-tools { display:flex; gap:8px; margin-bottom:8px; }",
      ".gfbc-pick-tools button { background:rgba(255,255,255,0.05);",
      "  border:1px solid var(--border); color:var(--text-gray); border-radius:11px;",
      "  padding:2px 10px; font-size:0.72rem; cursor:pointer; }",
      ".gfbc-pick-tools button:hover { border-color:var(--cyan); color:var(--cyan); }",
      ".gfbc-pick-list { max-height:44vh; overflow-y:auto; border:1px solid var(--border);",
      "  border-radius:8px; padding:4px 6px; }",
      ".gfbc-pick { display:flex; align-items:center; gap:9px; padding:5px 6px;",
      "  font-size:0.82rem; color:var(--text); border-radius:5px; cursor:pointer; }",
      ".gfbc-pick:hover { background:rgba(255,255,255,0.04); }",
      /* The dark checkbox the rest of the site uses (modals-legacy.css). The
         browser default renders a light box, which on this panel reads as a
         hole punched in it. Drawn here rather than borrowed, because the
         sheet mounts on <body>, outside any .modal-clean ancestor. */
      ".gfbc-pick input[type=\"checkbox\"] { appearance:none; -webkit-appearance:none;",
      "  width:16px; height:16px; box-sizing:border-box; border:1px solid #555;",
      "  border-radius:4px; background:#0f1116; cursor:pointer; flex-shrink:0;",
      /* Grid rather than absolute offsets. The tick is a rotated L, so its
         visual centre is not its box centre — hand-tuned top/left values
         looked fine at one size and sat high-left here. place-content does
         the centring and the small nudge corrects for the rotation. */
      "  display:inline-grid; place-content:center; margin:0; }",
      ".gfbc-pick input[type=\"checkbox\"]:checked { background:#2563eb;",
      "  border-color:#2563eb; }",
      ".gfbc-pick input[type=\"checkbox\"]:checked::after { content:\"\";",
      "  width:4px; height:8px; margin-top:-2px;",
      "  border:solid #ffffff; border-width:0 2px 2px 0; transform:rotate(45deg); }",
      ".gfbc-pick-foot { display:flex; justify-content:flex-end; gap:8px; margin-top:12px; }",
      ".gfbc-pick-foot button { border-radius:6px; padding:7px 15px; font-size:0.8rem;",
      "  cursor:pointer; }",
      ".gfbc-pick-cancel { background:rgba(255,255,255,0.06); border:1px solid var(--border);",
      "  color:var(--text); }",
      ".gfbc-pick-save { background:var(--cyan); border:none; color:#06121a; font-weight:700; }",
      ".gfbc-pick-save[disabled] { opacity:0.6; cursor:default; }",
      ".gfbc-scope-band { margin-top:8px; padding-top:8px;",
      "  border-top:1px solid rgba(148,163,184,0.16); }",
      ".gfbc-dow { display:grid; grid-template-columns:repeat(7,1fr); gap:4px; margin-bottom:4px; }",
      ".gfbc-dow span { text-align:center; font-size:0.68rem; color:var(--text-gray); font-weight:600;",
      "  text-transform:uppercase; letter-spacing:0.04em; }",
      /* minmax(0,1fr), not 1fr: a grid item's default min-width is auto, so a
         long band name on the BOOKED tag widened its column and stretched the
         whole calendar instead of truncating. */
      ".gfbc-grid { display:grid; grid-template-columns:repeat(7,minmax(0,1fr));",
      "  gap:4px; }",
      // Square cells ballooned to ~140px tall in a full-width panel. A fixed
      // height keeps a month scannable in one screen, which is the whole point
      // of showing the band a grid.
      ".gfbc-cell { position:relative; height:62px; border:1px solid var(--border);",
      "  border-radius:7px; background:rgba(255,255,255,0.02); cursor:pointer; padding:3px 4px;",
      "  display:flex; flex-direction:column; align-items:flex-start; gap:2px; }",
      ".gfbc-cell:hover { border-color:var(--cyan); }",
      /* touch-action stops the 300ms double-tap-zoom delay; the callout and
         user-select rules stop iOS offering to copy text mid-press. */
      ".gfbc-cell { touch-action:manipulation; -webkit-touch-callout:none;",
      "  -webkit-user-select:none; user-select:none; }",
      ".gfbc-cell.gfbc-pressing { border-color:var(--cyan); transform:scale(0.96); }",
      "@media (prefers-reduced-motion: reduce) { .gfbc-cell.gfbc-pressing { transform:none; } }",
      ".gfbc-cell[disabled] { cursor:default; opacity:0.35; }",
      ".gfbc-cell.gfbc-pad { visibility:hidden; }",
      ".gfbc-cell.gfbc-past { opacity:0.4; cursor:default; }",
      ".gfbc-cell.gfbc-past:hover { border-color:var(--border); background:rgba(255,255,255,0.02); }",
      ".gfbc-num { font-size:0.74rem; color:var(--text-gray); font-variant-numeric:tabular-nums; line-height:1; }",
      ".gfbc-cell.gfbc-today-cell .gfbc-num { color:var(--cyan); font-weight:800; }",
      /* Your own day reads as a filled state, not a dot among others: it is the
         one you can change by clicking. */
      /* Red: the day means "cannot play". Amber read as a caution, which is
         not what it is, and on the personal calendar there is nothing else on
         the cell to carry the meaning. */
      ".gfbc-cell.gfbc-mine { background:rgba(239,68,68,0.18); border-color:rgba(239,68,68,0.6); }",
      /* The day the panel below belongs to. 2026-11-17: `selected` was
         tracked but never drawn, so a click left nothing on screen saying
         which day was "in" -- reported as "clicking a day, doesn't lock that
         day in". An inset ring rather than a border colour, because
         `:hover` already takes the border and the pinned day has to stay
         distinguishable from the one under the pointer. */
      ".gfbc-cell.gfbc-sel { box-shadow:inset 0 0 0 2px var(--cyan); }",
      ".gfbc-cell.gfbc-sel .gfbc-num { color:var(--cyan); font-weight:800; }",
      ".gfbc-dots { display:flex; flex-wrap:wrap; gap:2px; margin-top:auto;",
      "  min-width:0; max-width:100%; }",
      /* Centred in the whole square on the personal calendar, where the row
         carries the BOOKED bubble and reads as a label for the day rather than
         a list of members. The band calendar keeps its member squares
         left-aligned so they line up down a column.
         Taken out of flow to do it: as a flex item in a column cell with
         align-items:flex-start it was only as wide and tall as its content, so
         justify-content had nothing to centre within and `margin:auto` only
         centred it in the space left under the day number. inset:0 makes the
         row the square, so both axes centre against the square itself. The day
         number stays in flow above it. */
      /* Bottom-left, matching artist-availability-marks.js on the booking
         calendar exactly — same corner, same 4px/3px offsets, same 16px
         square — so one member is one mark across the whole app. Above the
         centred layer so the per-member hover titles stay reachable. */
      /* The other-band chip. Outline, not a badge: this band is NOT booked
         that day, one of the viewer\'s other bands is, and the two must not
         look alike at a glance. */
      /* Bounded by the cell, not by a guessed pixel width: the whole label
         has to show (2026-11-18). `.gfbc-marks` spans the cell for the same
         reason, so 100% means "as much of this day as there is". */
      ".gfbc-otherband { font-size:0.54rem; font-weight:700; letter-spacing:0.02em;",
      "  color:#94a3b8; border:1px solid rgba(148,163,184,0.45); border-radius:3px;",
      "  padding:0 4px; line-height:1.5; white-space:nowrap; max-width:100%;",
      "  overflow:hidden; text-overflow:ellipsis; }",
      "@media (max-width:620px) { .gfbc-otherband { white-space:normal;",
      "  line-height:1.2; text-overflow:clip; } }",
      /* `right` too, and wrapping, so the other-band chip can take the
         width of the day rather than being cut to a guessed 86px. The old
         max-width:calc(100% - 8px) was relative to a box with no right
         edge, which is to say relative to nothing. */
      ".gfbc-marks { position:absolute; left:4px; right:4px; bottom:3px; display:flex;",
      "  gap:2px; align-items:center; flex-wrap:wrap; z-index:3; }",
      ".gfbc-dots-mid { position:absolute; inset:0; box-sizing:border-box; z-index:1;",
      "  padding:3px 4px; margin:0; justify-content:center; align-items:center;",
      "  align-content:center; }",
      /* One small square per member, carrying their initials in their own
         colour, so a day's line-up reads at a glance. */
      ".gfbc-dot { width:16px; height:16px; border-radius:4px; font-size:0.52rem; font-weight:700;",
      "  display:flex; align-items:center; justify-content:center; color:#0b0f17; letter-spacing:-0.02em; }",
      ".gfbc-more { font-size:0.56rem; color:var(--text-gray); align-self:center; }",
      /* A booking is a different kind of fact from an absence, so it does
         not borrow the red. */
      ".gfbc-gig-tag { font-size:0.54rem; font-weight:700; color:#6ee7b7;",
      "  background:rgba(52,211,153,0.14); border:1px solid rgba(52,211,153,0.33);",
      "  border-radius:3px; padding:0 3px; max-width:100%; overflow:hidden;",
      "  text-overflow:ellipsis; white-space:nowrap; }",
      /* The label never truncates — the band name does. Losing "BOOKED" to an
         ellipsis would leave exactly the ambiguous bare name this replaced. */
      ".gfbc-gig-tag b { color:#a7f3d0; letter-spacing:0.04em; }",
      ".gfbc-who span.gfbc-gigchip { background:rgba(52,211,153,0.13); color:#6ee7b7;",
      "  border-color:rgba(52,211,153,0.33); }",
      ".gfbc-detail { margin-top:12px; padding:11px 13px; border:1px solid var(--border); border-radius:8px;",
      "  background:rgba(255,255,255,0.02); font-size:0.82rem; }",
      ".gfbc-detail h4 { margin:0 0 7px; font-size:0.82rem; color:var(--text); font-weight:700; }",
      ".gfbc-peeknote { margin:9px 0 0; font-size:0.72rem; color:var(--text-muted);",
      "  font-style:italic; }",
      ".gfbc-peek { font-size:0.62rem; font-weight:700; letter-spacing:0.08em;",
      "  text-transform:uppercase; color:var(--text-muted); border:1px solid var(--border);",
      "  border-radius:999px; padding:1px 7px; margin-left:6px; vertical-align:middle; }",
      ".gfbc-scope { display:flex; flex-wrap:wrap; gap:4px 14px; margin-top:6px; }",
      ".gfbc-scope label { display:inline-flex; align-items:center; gap:6px;",
      "  font-size:0.78rem; color:var(--text-gray); cursor:pointer; }",
      ".gfbc-scope input { accent-color:var(--cyan); }",
      ".gfbc-scope input:disabled + span, .gfbc-scope label:has(input:disabled)",
      "  { opacity:0.45; cursor:default; }",
      ".gfbc-unavail { font-size:0.68rem; font-weight:700; letter-spacing:0.08em;",
      "  text-transform:uppercase; color:var(--text-muted); margin:2px 0 6px; }",
      ".gfbc-who { display:flex; flex-wrap:wrap; gap:6px; }",
      ".gfbc-who span { padding:2px 9px; border-radius:999px; font-size:0.72rem;",
      "  background:rgba(245,158,11,0.14); color:#fbbf24; border:1px solid rgba(245,158,11,0.3); }",
      ".gfbc-free { color:#34d399; font-size:0.78rem; }",
      ".gfbc-act { margin-top:10px; display:flex; flex-wrap:wrap; gap:8px; }",
      ".gfbc-act button { border-radius:6px; cursor:pointer; font-size:0.76rem; padding:6px 13px;",
      "  border:1px solid var(--border); background:rgba(255,255,255,0.06); color:var(--text); }",
      ".gfbc-act button:hover { border-color:var(--cyan); color:var(--cyan); }",
      ".gfbc-act button.gfbc-danger:hover { border-color:var(--gfbc-block); color:var(--gfbc-block); }",
      ".gfbc-status { font-size:0.74rem; color:var(--text-gray); min-height:16px; margin-top:8px; }",
      ".gfbc-status.ok { color:#34d399; } .gfbc-status.err { color:#ef4444; }",
      ".gfbc-listbtn { background:rgba(255,255,255,0.06); border:1px solid var(--border);",
      "  color:var(--text); border-radius:6px; cursor:pointer; font-size:0.78rem; padding:4px 10px; }",
      ".gfbc-listbtn:hover { border-color:var(--cyan); color:var(--cyan); }",
      ".gfbc-modal { position:fixed; inset:0; z-index:9100; display:none; padding:20px;",
      "  background:rgba(3,5,10,0.88); align-items:center; justify-content:center; }",
      ".gfbc-modal.open { display:flex; }",
      ".gfbc-sheet { background:#151b28; border:1px solid var(--border); border-radius:12px;",
      "  width:min(560px,100%); max-height:85vh; display:flex; flex-direction:column;",
      "  box-shadow:0 30px 80px rgba(0,0,0,0.6); }",
      ".gfbc-sheet-head { display:flex; align-items:center; justify-content:space-between;",
      "  padding:13px 17px; border-bottom:1px solid rgba(148,163,184,0.32); }",
      ".gfbc-sheet-head h4 { margin:0; font-size:0.92rem; color:var(--text); font-weight:700; }",
      ".gfbc-sheet-head button { background:none; border:none; color:var(--text-gray);",
      "  font-size:1.4rem; line-height:1; cursor:pointer; padding:0 4px; }",
      ".gfbc-sheet-head button:hover { color:var(--text); }",
      ".gfbc-sheet-body { padding:6px 17px 16px; overflow-y:auto; }",
      /* One row per run of consecutive days. Dates left, who is out right, so
         the eye runs down a single column of dates. */
      /* A grid, not a flex row: with min-width the longest range ("Sat, Jan 30,
         2027 - Mon, Feb 1, 2027") pushed its own names column right and every
         line started somewhere different. Fixed tracks keep the three columns
         in line down the sheet. */
      ".gfbc-li { display:grid; grid-template-columns:252px 1fr auto; gap:14px;",
      "  align-items:baseline; padding:8px 0; font-size:0.84rem;",
      "  border-bottom:1px solid rgba(148,163,184,0.14); }",
      ".gfbc-li:last-child { border-bottom:none; }",
      ".gfbc-li-d { color:var(--text); font-weight:600; white-space:nowrap;",
      "  font-variant-numeric:tabular-nums; }",
      ".gfbc-li-n { color:var(--text-gray); font-size:0.79rem; }",
      ".gfbc-li-c { color:var(--text-muted); font-size:0.72rem; white-space:nowrap;",
      "  text-align:right; font-variant-numeric:tabular-nums; }",
      ".gfbc-empty { color:var(--text-gray); font-size:0.84rem; padding:14px 0; }",
      "@media (max-width:520px) { .gfbc-li { grid-template-columns:1fr auto; }",
      "  .gfbc-li-d { grid-column:1 / -1; } }",
      "@media (max-width:520px) { .gfbc-cell { height:50px; } .gfbc-dot { width:13px; height:13px; } }"
    ].join("\n");
    document.head.appendChild(css);
  }

  function Cal(opts) {
    this.o = opts;
    this.root = typeof opts.el === "string" ? document.getElementById(opts.el) : opts.el;
    var now = new Date();
    this.y = now.getFullYear();
    this.m = now.getMonth();
    this.data = { days: {}, members: [] };
    this.selected = null;
    this.busy = false;
  }

  Cal.prototype.url = function (path) {
    return this.o.mode === "band"
      ? "/api/artists/" + this.o.artistId + path
      : "/api/me" + path;
  };

  Cal.prototype.range = function () {
    // One month either side, so moving back and forth does not refetch.
    var s = new Date(this.y, this.m - 1, 1);
    var e = new Date(this.y, this.m + 2, 0);
    return { start: iso(s), end: iso(e) };
  };

  Cal.prototype.load = async function () {
    var r = this.range();
    var url = this.o.mode === "band"
      ? "/api/artists/" + this.o.artistId + "/calendar?start=" + r.start + "&end=" + r.end
      : "/api/me/days-off?start=" + r.start + "&end=" + r.end;
    try {
      var res = await fetch(url, { credentials: "include" });
      if (!res.ok) throw new Error("load failed");
      var j = await res.json();
      this.data = {
        days: j.days || {},
        members: j.members || [],
        // Personal calendar: which bands a day could apply to.
        bands: j.bands || [],
        // Personal calendar: gigs this member is committed to, by band.
        gigs: j.gigs || {},
        // Band calendar: the viewer's own bands, for the scope choice.
        myBands: j.my_bands || [],
        // Band calendar: the viewer's own scope per day, across every band.
        myScope: j.my_scope || {},
        artistId: j.artist_id || (this.o && this.o.artistId)
      };
    } catch (e) {
      this.data = { days: {}, members: [] };
      this.err = "Could not load the calendar.";
    }
    this.render();
  };

  Cal.prototype.status = function (msg, kind) {
    var el = this.root.querySelector(".gfbc-status");
    if (!el) return;
    el.className = "gfbc-status" + (kind ? " " + kind : "");
    el.textContent = msg || "";
    if (kind === "ok") {
      clearTimeout(el._t);
      el._t = setTimeout(function () { el.textContent = ""; el.className = "gfbc-status"; }, 1800);
    }
  };

  // Who is off on a day, in the shape the band view uses. The personal view
  // stores scope rows instead, so it answers from its own data.
  Cal.prototype.offOn = function (day) {
    return (this.data.days && this.data.days[day]) || [];
  };

  // The bands a day can be narrowed to -- the same list `scopeBlock`
  // renders, so "is there a scope control on screen" has one answer. Below
  // two there is nothing to narrow: the panel says "Applies to every band
  // you play in" and the click is the only control there is.
  Cal.prototype.scopeBands = function () {
    return (this.o.mode === "band"
      ? (this.data.myBands || [])
      : (this.data.bands || []));
  };

  Cal.prototype.iAmOff = function (day) {
    var list = this.offOn(day);
    if (this.o.mode === "band") return list.some(function (m) { return m.is_self; });
    return list.length > 0;   // personal view only ever holds your own rows
  };

  Cal.prototype.render = function () {
    var self = this;
    injectStyles();
    var first = new Date(this.y, this.m, 1);
    var lead = first.getDay();
    var dim = new Date(this.y, this.m + 1, 0).getDate();
    var todayIso = iso(new Date());

    var cells = "";
    for (var i = 0; i < lead; i++) cells += '<div class="gfbc-cell gfbc-pad"></div>';

    for (var d = 1; d <= dim; d++) {
      var day = iso(new Date(this.y, this.m, d));
      var off = this.offOn(day);
      var cls = "gfbc-cell";
      if (day === todayIso) cls += " gfbc-today-cell";
      if (day < todayIso) cls += " gfbc-past";
      if (this.iAmOff(day)) cls += " gfbc-mine";
      // The ring (.gfbc-sel) is NOT set here: `markSelected()` at the end of
      // this function owns it, because the "open on today" default below
      // assigns `selected` after the cells are built. Setting it in both
      // places left a copy that could never be observed to be wrong.

      var dots = "";

      var marks = "";   // band view only: the corner squares
      if (this.o.mode === "band") {
        var shown = off.slice(0, 3);
        // Two separate layers, not one row. The member squares belong in the
        // bottom-left corner, the same place and size the booking calendar
        // puts them, so a member reads as the same mark wherever they appear;
        // the BOOKED badge is centred like the member's own calendar. Sharing
        // one flex row meant centring the badge dragged the squares off the
        // corner with it.
        // 2026-11-18, the owner, looking at Fifty Proof's calendar: *"i see
        // red JC in lower left corner, which is there because Fridays Past
        // has a gig booked, not that JC is unavailable, so this is
        // confusing... it should show 'Fridays Past - Booked', since I know
        // I'm in that band!"*
        //
        // So a square whose ONLY cause is a booking with a band the VIEWER
        // controls is replaced, for that viewer, by the band's name. It is
        // not a person being away; it is a band of theirs being busy, and
        // they are entitled to the difference. `with_artist` arrives filled
        // in only on their own row and only for their own bands -- every
        // other member still gets the bare square with no cause, which is
        // the rule this calendar is built on.
        var mineBooked = off.filter(function (m) {
          return m.is_self && m.locked && !m.marked && m.with_artist;
        });
        var squares = shown.filter(function (m) {
          return mineBooked.indexOf(m) === -1;
        });
        marks = squares.map(function (m) {
          // One look for "cannot play". A day off and a gig with another band
          // are the same fact to this band, and the second is not ours to
          // broadcast.
          return '<span class="gfbc-dot" style="background:hsl(' + hueFor(m.user_id) +
                 ',70%,62%)" title="' + esc(m.name) +
                 (m.marked ? " \u2014 marked this day off"
                           : " \u2014 unavailable this day") + '">' +
                 esc(initials(m.name)) + "</span>";
        }).join("");
        mineBooked.forEach(function (m) {
          // Quieter than this band's own BOOKED badge on purpose: a solid
          // badge here would read, at a glance, as THIS band being booked.
          marks += '<span class="gfbc-otherband" title="' +
            esc(m.with_artist + " is booked this day \u2014 you play in that band") +
            '">' + esc(m.with_artist) + " \u2013 Booked</span>";
        });
        var hiddenCount = off.length - shown.length;
        if (hiddenCount > 0) {
          marks += '<span class="gfbc-more">+' + hiddenCount + "</span>";
        }
        // Only ever this band's — see the comment on the query that fills it.
        dots = gigTag((this.data.gigs || {})[day] || []);
      } else {
        // Personal view. Two independent facts can sit on one day — "out for
        // every band" and "booked with Fridays Past" — so they append rather
        // than overwrite: an earlier version assigned `dots` twice and the
        // second silently won.
        if (off.length) {
          var anyGlobal = off.some(function (x) { return x.scope === "all"; });
          var label = anyGlobal ? "all bands"
                    : off.length === 1 ? (off[0].artist_name || "1 band")
                    : off.length + " bands";
          dots += '<span class="gfbc-more">' + esc(label) + "</span>";
        }
        // Band A's calendar shows only its gig, band B's only the absence.
        // This is the one screen where both halves meet.
        dots += gigTag((this.data.gigs || {})[day] || []);
      }

      cells += '<button type="button" class="' + cls + '" data-day="' + day + '">' +
                 '<span class="gfbc-num">' + d + "</span>" +
                 // Centred on both calendars. The band grid used to keep its
                 // member squares hard left so they lined up down a column,
                 // but that left the BOOKED badge pinned to a corner and the
                 // two screens laid out differently for the same content.
                 '<span class="gfbc-dots gfbc-dots-mid">' + dots + "</span>" +
                 (marks ? '<span class="gfbc-marks">' + marks + "</span>" : "") +
               "</button>";
    }

    // Legend removed 2026-10-08. Its "a member is off" swatch was a fixed
    // blue, but member squares are coloured per person via hueFor(), so no
    // square was ever reliably that colour — it taught a code that did not
    // exist. Its only real content, "booking still allowed", is already said
    // in the paragraph above the calendar and again in the day panel.

    this.root.innerHTML =
      '<div class="gfbc">' +
        '<div class="gfbc-head">' +
          '<span class="gfbc-title">' + MONTHS[this.m] + " " + this.y + "</span>" +
          '<span class="gfbc-nav">' +
            '<button type="button" class="gfbc-listbtn" data-list="1">All dates</button>' +
            '<button type="button" data-nav="-1" aria-label="Previous month">‹</button>' +
            '<button type="button" class="gfbc-today" data-nav="0">Today</button>' +
            '<button type="button" data-nav="1" aria-label="Next month">›</button>' +
          "</span>" +
        "</div>" +
        '<div class="gfbc-banner">Click the days you <b>can\u2019t</b> play</div>' +
        // Both modes now, not just the band calendar: the rule it explains
        // is the one that changed, and the profile calendar is where someone
        // with several bands does most of this.
        (this.scopeBands().length > 1
          ? '<div class="gfbc-subnote">Marks you out for <b>all your bands</b>. ' +
            "Click a marked day to open it \u2014 untick bands to narrow it, " +
            "or untick them all to clear it.</div>"
          : "") +
        '<div class="gfbc-dow">' + DOW.map(function (x) { return "<span>" + x + "</span>"; }).join("") + "</div>" +
        '<div class="gfbc-grid">' + cells + "</div>" +
        '<div class="gfbc-status">' + (this.err ? esc(this.err) : "") + "</div>" +
        '<div class="gfbc-detail" style="display:none;"></div>' +
      "</div>";

    var listBtn = this.root.querySelector("[data-list]");
    if (listBtn) listBtn.addEventListener("click", function () { self.openList(); });

    this.root.querySelectorAll("[data-nav]").forEach(function (b) {
      b.addEventListener("click", function () {
        var n = Number(b.dataset.nav);
        if (n === 0) { var t = new Date(); self.y = t.getFullYear(); self.m = t.getMonth(); }
        else { self.m += n; if (self.m < 0) { self.m = 11; self.y--; } else if (self.m > 11) { self.m = 0; self.y++; } }
        self.selected = null;
        self.load();
      });
    });

    // Click toggles, hover inspects. One gesture cannot do both: the panel
    // used to appear only after a click, so the only way to read who was away
    // was to mark yourself away and then click again to undo it — and the help
    // text cheerfully told people to do exactly that.
    //
    // Marking days is the frequent, bulk action, so it keeps the click.
    // Reading a day is occasional, so it moves to hover and keyboard focus,
    // neither of which changes anything.
    this.root.querySelectorAll(".gfbc-cell[data-day]").forEach(function (c) {
      c.addEventListener("click", function () {
        // A long press fires a synthetic click on release. Swallow it, or
        // inspecting a day on a phone would also toggle it — the exact problem
        // the long press exists to solve.
        //
        // Guarded by elapsed time rather than a boolean: if that click never
        // arrives (the finger lifts off the grid, or the page scrolls away),
        // a sticky flag would silently eat the next genuine tap.
        if (Date.now() - (self._lpAt || 0) < 700) return;
        // A past day cannot be marked: saying you were unavailable last
        // Tuesday changes nothing for anyone, and a click that silently
        // wrote a row nobody would ever read was the previous behaviour.
        // Still selectable, so the panel can be read for a night that has
        // already happened. (2026-10-05)
        if (c.dataset.day < iso(new Date())) {
          self.selected = c.dataset.day;
          self.markSelected();
          self.showDetail(c.dataset.day);
          self.status("That day has passed.", "err");
          return;
        }
        self.onDay(c.dataset.day);
      });
      c.addEventListener("mouseenter", function () { self.peek(c.dataset.day); });
      c.addEventListener("focus", function () { self.peek(c.dataset.day); });

      // ── Long press = inspect, on touch ──────────────────────────────────
      // Phones and tablets have no hover, so without this the only way to
      // read a day is to tap it, which marks you off, then tap again to undo.
      function cancelPress() {
        clearTimeout(c._lpTimer);
        c.classList.remove("gfbc-pressing");
      }
      c.addEventListener("touchstart", function () {
        cancelPress();
        c.classList.add("gfbc-pressing");
        c._lpTimer = setTimeout(function () {
          c.classList.remove("gfbc-pressing");
          self._lpAt = Date.now();
          self.peek(c.dataset.day);
          // A press with no feedback feels broken; the panel can be below the
          // fold on a phone. Vibration is unsupported on iOS and throws in
          // some embedded browsers, hence the guard.
          if (navigator.vibrate) { try { navigator.vibrate(12); } catch (e) {} }
        }, LONG_PRESS_MS);
      }, { passive: true });
      // A finger that moves is a scroll, not a press.
      c.addEventListener("touchmove", cancelPress, { passive: true });
      c.addEventListener("touchend", cancelPress);
      c.addEventListener("touchcancel", cancelPress);
      // iOS pops a selection callout on a long press otherwise, which lands
      // on top of the panel being revealed.
      c.addEventListener("contextmenu", function (e) {
        if (self._lpAt && Date.now() - self._lpAt < 1200) e.preventDefault();
      });
    });

    // Leaving the grid puts the panel back on the day that was CLICKED.
    //
    // 2026-11-17, reported: "clicking a day, doesn't lock that day in, so the
    // mouse changes the day when i move it down to the lower left of page to
    // uncheck my other bands or make selections." Exactly right. The panel
    // sits below the grid, so the pointer crosses other cells on its way to
    // the band checkboxes, each one firing `peek` -- and on an unmarked day
    // the panel has no checkboxes at all, so the controls being reached for
    // vanished mid-reach.
    //
    // `peek` deliberately never touches `selected` (see its comment), so the
    // clicked day is still known: re-render the panel from it the moment the
    // pointer is off the grid, which is before it can arrive anywhere in the
    // panel. Hover-to-read is untouched -- reading is done with the eyes,
    // with the pointer still resting on the cell.
    var grid = this.root.querySelector(".gfbc-grid");
    if (grid) {
      grid.addEventListener("mouseleave", function () {
        if (self.selected && !self.busy) self.showDetail(self.selected);
      });
    }

    // Open on today rather than on nothing. The panel is the only place the
    // calendar explains itself, and an empty one on arrival reads as broken —
    // worse, a stale `selected` from a previous render made it look like the
    // calendar had chosen a day at random. Only ever a default: once someone
    // clicks or hovers, that wins. (2026-10-05)
    if (!this.selected) {
      var todayIso_ = iso(new Date());
      if (this.root.querySelector('.gfbc-cell[data-day="' + todayIso_ + '"]')) {
        this.selected = todayIso_;
      }
    }
    // After the default above, not before: the cells were built from
    // `selected` while it was still null, so the ring only appeared on the
    // NEXT render and today opened with a panel and no ring to match it.
    this.markSelected();
    if (this.selected) this.showDetail(this.selected);
  };

  /* Days off are drawn in two places: this grid, and the little initials
     on the booking calendar (artist-availability-marks.js), which caches
     its month and had no way to know a day had changed. Clearing a day
     here left the mark sitting on the calendar tab until the page was
     reloaded. Anything that changes a day off says so, once. */
  function announceChange(day) {
    try {
      document.dispatchEvent(new CustomEvent("gf:days-off-changed",
                                             { detail: { day: day || null } }));
    } catch (_) { /* old browser, no CustomEvent constructor */ }
  }

  // One click does both jobs the band asked for: it toggles you, and it shows
  // who else cannot play that day.
  Cal.prototype.onDay = async function (day) {
    if (this.busy) return;
    // 2026-11-17, the owner: "clicking on a day should not auto clear the
    // day if there are more than one artist... the user should uncheck the
    // bands for each day if they want to toggle between options."
    //
    // Right, and it is the destructive direction that matters. With two or
    // more bands a marked day carries a SCOPE -- out for all of them, or for
    // one named one -- and a stray click threw that away wholesale, with no
    // undo and nothing on screen first. So with a scope control on offer a
    // click only ever ADDS a day; clearing and narrowing both move to the
    // checkboxes, where "untick them all to clear the day" is already the
    // rule and every option is visible before it is chosen.
    //
    // One band keeps the toggle. There is nothing to narrow, the panel says
    // so, and click-to-undo is the whole of the interaction.
    if (this.iAmOff(day) && this.scopeBands().length >= 2) {
      this.selected = day;
      this.markSelected();
      this.showDetail(day);
      this.status("Already marked \u2014 untick bands below to change it.");
      return;
    }
    this.busy = true;
    this.status("Saving…");
    try {
      var res = await fetch(this.url("/days-off/toggle"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ day: day })
      });
      if (!res.ok) {
        var msg = "Could not save that day.";
        try { var b = await res.json(); if (b && b.detail) msg = b.detail; } catch (_) {}
        this.status(msg, "err");
        this.busy = false;
        return;
      }
      var j = await res.json();
      // j.scope, not an assumption: the server marks a fresh day for EVERY
      // band, and guessing "band" here made the day panel say "Just <band>"
      // on a day that was in fact stored for all of them.
      this.applyLocal(day, j.off, j.scope);
      this.selected = day;
      this.status(j.off ? "Marked off" : "Marked available", "ok");
      announceChange(day);
    } catch (e) {
      this.status("Could not save that day.", "err");
    }
    this.busy = false;
    this.render();
  };

  // Update in place rather than refetching: the grid should flip the instant
  // it is clicked, and someone marking a whole month off clicks ~12 times.
  Cal.prototype.applyLocal = function (day, isOff, scope) {
    var list = this.data.days[day] || [];
    if (this.o.mode === "band") {
      // A gig with another band is derived from a booking, not from a click,
      // so un-clicking must not wipe it off the grid — only the server
      // cancelling that gig can. Without this guard, clearing your own day
      // would appear to clear a booking you are still committed to.
      var gig = list.filter(function (m) { return m.is_self && m.locked; })[0];
      if (isOff) {
        if (!list.some(function (m) { return m.is_self; })) {
          // Default "all", matching what the server stores when it is not told
          // otherwise. Hardcoding "band" here is what made the scope radio come
          // up on "Just <band>" straight after a click that marked every band.
          list.push({ user_id: this.meId(), name: this.meName(),
                      scope: scope || "all", is_self: true });
        }
      } else {
        list = list.filter(function (m) { return !m.is_self; });
        if (gig) list.push(gig);
      }
    } else {
      list = isOff ? [{ artist_id: 0, artist_name: null, scope: scope || "all" }] : [];
    }
    if (list.length) this.data.days[day] = list; else delete this.data.days[day];
  };

  Cal.prototype.meId = function () {
    var me = (this.data.members || []).filter(function (m) { return m.is_self; })[0];
    return me ? me.user_id : -1;
  };
  Cal.prototype.meName = function () {
    var me = (this.data.members || []).filter(function (m) { return m.is_self; })[0];
    return me ? me.name : "You";
  };

  // Read-only. Deliberately does NOT set this.selected: a hovered day must not
  // survive a re-render as though the user had chosen it.
  Cal.prototype.saveScope = async function (day, bands) {
    this.status("Saving\u2026");
    try {
      var r = await fetch("/api/me/days-off/scope", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ day: day, bands: bands })
      });
      if (!r.ok) { this.status("Could not save that.", "err"); return; }
      this.status("Saved", "ok");
      this.selected = day;
      this._loadedKey = "";          // scope changed; the grid must refetch
      await this.load();
      announceChange(day);
    } catch (e) {
      this.status("Could not save that.", "err");
    }
  };

  // Move the ring to `selected` without rebuilding the grid. `render()`
  // already draws it, but the past-day branch of the click handler only
  // repoints the PANEL -- and a panel showing one day while the ring sits on
  // another is the confusion this ring exists to remove.
  Cal.prototype.markSelected = function () {
    var self = this;
    this.root.querySelectorAll(".gfbc-cell[data-day]").forEach(function (c) {
      c.classList.toggle("gfbc-sel", c.dataset.day === self.selected);
    });
  };

  Cal.prototype.peek = function (day) {
    if (this.busy) return;          // mid-save, the panel is about to redraw
    this.showDetail(day);
  };

  // The "which bands?" control, rendered once for both panels. It used to be
  // written out separately on each — checkboxes on the profile, a pair of
  // radios on the band calendar — and they drifted into reading as two
  // different features. One function means "the same choice on both screens"
  // cannot quietly stop being true.
  //
  // `isAll` ticks everything: a fresh mark covers every band, so that is the
  // state someone sees first, and every box ticked IS "all bands" — the server
  // stores it that way, so it stays right if they join another band later. An
  // "All bands" radio was tried and was a dead end: with it selected the
  // per-band boxes were disabled, and a lone radio cannot be unticked, so
  // there was no way to narrow the day.
  // "Every Monday" for a day already marked. Two explicit actions rather than
  // a checkbox whose state has to be inferred: the grid only ever holds a
  // month or two, so the page cannot actually tell whether a weekday is
  // marked a year out, and a checkbox that guesses wrong is worse than a
  // button that says what it does. (2026-10-05)
  function weekdayName(day) {
    return ["Sunday", "Monday", "Tuesday", "Wednesday",
            "Thursday", "Friday", "Saturday"][new Date(day + "T12:00:00").getDay()];
  }

  Cal.prototype.repeatBlock = function (day) {
    var wd = weekdayName(day);
    return '<div class="gfbc-repeat">' +
      '<span class="gfbc-repeat-lbl">Repeat Weekly?</span>' +
      '<button type="button" class="gfbc-rep" data-day="' + day +
        '" title="Choose which ' + esc(wd) + 's you are unavailable">' +
        "Pick Which " + esc(wd) + "s..." + "</button>" +
      "</div>";
  };

  // The weekday picker. "Mark all / Clear all" was the first attempt and it
  // was destructive: clearing every Wednesday also took a Wednesday the
  // member had marked months ago for something unrelated, which the page
  // could not even see — the grid holds a month or two, the repeat reaches a
  // year. So the dates are fetched with their current state and shown as a
  // list to tick, and saving applies exactly that set. Nothing implicit.
  // (2026-10-05)
  Cal.prototype.openWeekdayPicker = async function (day, months) {
    var self = this;
    var wd = weekdayName(day);
    // Remembered per calendar for the session, so someone setting up several
    // weekdays at six months does not reset the box each time.
    months = months || this._repeatMonths || 3;
    this._repeatMonths = months;
    if (!this._pickId) {
      this._pickId = "gfbcPick_" + (this.root.id || Math.random().toString(36).slice(2));
    }
    var host = document.getElementById(this._pickId);
    if (!host) {
      host = document.createElement("div");
      host.className = "gfbc-modal";
      host.id = this._pickId;
      document.body.appendChild(host);
      // Same dismissal as the all-dates sheet, and on <body> for the same
      // reason: render() rewrites root.innerHTML and would tear this out.
      host.addEventListener("click", function (e) {
        if (e.target === host || (e.target.closest && e.target.closest("[data-close]"))) {
          host.classList.remove("open");
        }
      });
      document.addEventListener("keydown", function (e) {
        if (e.key === "Escape") host.classList.remove("open");
      });
    }
    host.innerHTML = '<div class="gfbc-sheet"><div class="gfbc-sheet-head">' +
      "<h4>" + esc(wd) + "s</h4>" +
      '<button type="button" data-close="1" aria-label="Close">\u00D7</button>' +
      '</div><div class="gfbc-sheet-body"><p class="gfbc-empty">Loading\u2026</p></div></div>';
    host.classList.add("open");

    var data;
    try {
      var r = await fetch("/api/me/days-off/weekday?day=" + encodeURIComponent(day) +
                          "&months=" + encodeURIComponent(months),
                          { credentials: "include" });
      if (!r.ok) throw new Error("load");
      data = await r.json();
    } catch (e) {
      host.querySelector(".gfbc-sheet-body").innerHTML =
        '<p class="gfbc-empty">Could not load those dates.</p>';
      return;
    }

    var rows = data.dates.map(function (x) {
      var d = new Date(x.date + "T12:00:00");
      var label = d.toLocaleDateString(undefined,
        { month: "short", day: "numeric", year: "numeric" });
      return '<label class="gfbc-pick"><input type="checkbox" value="' + x.date + '"' +
             (x.marked ? " checked" : "") + "> <span>" + esc(label) + "</span></label>";
    }).join("");

    var opts = "";
    for (var mo = 1; mo <= (data.max_months || 12); mo++) {
      opts += '<option value="' + mo + '"' + (mo === data.months ? " selected" : "") +
              ">" + mo + (mo === 1 ? " month" : " months") + "</option>";
    }

    host.querySelector(".gfbc-sheet-body").innerHTML =
      '<div class="gfbc-pick-range">' +
        '<span>Repeat for the Next</span>' +
        '<select class="gfbc-pick-months">' + opts + "</select>" +
      "</div>" +
      '<p class="gfbc-pick-note">Ticked days are ones you cannot play. ' +
      "Unticking one clears it; the rest of your calendar is untouched.</p>" +
      '<div class="gfbc-pick-tools">' +
        '<button type="button" data-all="1">Tick all</button>' +
        '<button type="button" data-none="1">Untick all</button>' +
      "</div>" +
      '<div class="gfbc-pick-list">' + rows + "</div>" +
      '<div class="gfbc-pick-foot">' +
        '<button type="button" data-close="1" class="gfbc-pick-cancel">Cancel</button>' +
        '<button type="button" data-save="1" class="gfbc-pick-save">Save</button>' +
      "</div>";

    var body = host.querySelector(".gfbc-sheet-body");
    var boxes = function () { return body.querySelectorAll('input[type="checkbox"]'); };

    // Changing the range redraws from the server rather than trimming the
    // list here: a longer window has dates whose current state this page has
    // never seen, and guessing them is what the picker exists to avoid.
    body.querySelector(".gfbc-pick-months").addEventListener("change", function () {
      self.openWeekdayPicker(day, parseInt(this.value, 10));
    });
    body.querySelector("[data-all]").addEventListener("click", function () {
      boxes().forEach(function (b) { b.checked = true; });
    });
    body.querySelector("[data-none]").addEventListener("click", function () {
      boxes().forEach(function (b) { b.checked = false; });
    });
    body.querySelector("[data-save]").addEventListener("click", async function () {
      var btn = this;
      btn.disabled = true; btn.textContent = "Saving\u2026";
      var picked = Array.prototype.slice.call(boxes())
        .filter(function (b) { return b.checked; })
        .map(function (b) { return b.value; });
      try {
        var r = await fetch("/api/me/days-off/weekday", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          credentials: "include",
          body: JSON.stringify({ day: day, dates: picked, months: months })
        });
        if (!r.ok) throw new Error("save");
        var j = await r.json();
        host.classList.remove("open");
        self.status(j.weekday + "s updated \u2014 " + j.added + " added, " +
                    j.removed + " cleared", "ok");
        self._loadedKey = "";
        await self.load();
        announceChange(null);
      } catch (e) {
        btn.disabled = false; btn.textContent = "Save";
        self.status("Could not save those dates.", "err");
      }
    });
  };

  Cal.prototype.scopeBlock = function (bands, isAll, pickedIds, headClass, day) {
    var head = '<div class="gfbc-unavail' + (headClass ? " " + headClass : "") +
               '">Can&rsquo;t play &mdash; which bands?</div>';
    // The repeat control lives here so both calendars get it from one place,
    // the same way the band checkboxes do.
    // Nothing in this block can act on a day that has gone.
    var past = day && day < iso(new Date());
    var rep = (day && !past) ? this.repeatBlock(day) : "";
    if (!bands || bands.length < 2) {
      return head + '<div class="gfbc-free" style="color:var(--text-gray)">' +
             "Applies to every band you play in.</div>" + rep;
    }
    return head +
      '<div class="gfbc-scope">' +
        bands.map(function (b) {
          return '<label><input type="checkbox" class="gfbc-band" value="' + b.id + '"' +
                 ((isAll || (pickedIds && pickedIds[Number(b.id)])) ? " checked" : "") +
                 (past ? " disabled" : "") +
                 "> " + esc(b.name) + "</label>";
        }).join("") +
      "</div>" +
      '<p style="margin:8px 0 0;color:var(--text-gray);font-size:0.74rem;">' +
        "All ticked means every band. Untick them all to clear the day." +
      "</p>" + rep;
  };

  Cal.prototype.showDetail = function (day) {
    var box = this.root.querySelector(".gfbc-detail");
    if (!box) return;
    var off = this.offOn(day);
    // Say which day this is about, and whether it is the chosen one. Without
    // it a preview and the real thing are the same panel with a different
    // date in the heading, which is precisely what was confusing.
    var previewing = Boolean(this.selected && day !== this.selected);
    var pretty = new Date(day + "T12:00:00").toLocaleDateString(undefined, {
      weekday: "long", month: "long", day: "numeric", year: "numeric"
    });

    var who;
        if (this.o.mode !== "band") {
      var bookedToday = (this.data.gigs || {})[day] || [];
      var gigLine = bookedToday.length
        ? '<div class="gfbc-unavail" style="margin-top:10px;">Booked</div>' +
          '<div class="gfbc-who">' + bookedToday.map(function (g) {
            return '<span class="gfbc-gigchip">' + esc(g.artist_name) +
                   (g.venue_name ? " at " + esc(g.venue_name) : "") + "</span>";
          }).join("") + "</div>"
        : "";
      if (!off.length) {
        // 2026-11-17: a night you are PLAYING must not be headed "Available".
        // The owner, after a booking was refused for a member conflict:
        // *"go to availability, and it doesn't show John Carta as marked off,
        // so not sure what's up. 'Available — nothing marked off.'"* The
        // booking chip was there underneath, but the headline said the
        // opposite of what the booking gate had just said, so the page read
        // as a contradiction. Lead with the commitment; the fact that no day
        // was MARKED off is the secondary half, and saying both is what
        // explains the refusal.
        who = (bookedToday.length
                ? '<div class="gfbc-unavail">You are playing this day.</div>' +
                  '<div style="color:var(--text-gray);font-size:0.76rem;' +
                  'margin-top:2px;">Booked through GigsFill \u2014 you have not ' +
                  'marked the day off, and you do not need to.</div>'
                : '<div class="gfbc-free">You are available.</div>') + gigLine;
      } else {
        // A member in several bands used to see only "all bands" or an opaque
        // "1 band", with no way to change it here — the only route to a
        // per-band day was to open that band's own calendar and click there.
        var bands = this.data.bands || [];
        var isAll = off.some(function (x) { return x.scope === "all"; });
        var picked = {};
        off.forEach(function (x) { if (x.artist_id) picked[Number(x.artist_id)] = true; });
        who = this.scopeBlock(bands, isAll, picked, null, day) + gigLine;
      }
    } else {
      // Identical to the member profile panel, by instruction: the two screens
      // showed different things for the same click and that read as two
      // different features. Same renderer, same wording, same state.
      //
      // What used to be here as well — the band's "Unavailable:" name chips
      // and the "bookings still go through" note — is gone from this panel.
      // Who else is out is still on the grid itself, one coloured square per
      // member with their name on hover, which is where it is readable while
      // scanning a month rather than one day at a time.
      var self3 = this;
      var meEntry = off.filter(function (m) { return m.is_self; })[0];
      var myBands = this.data.myBands || [];
      var mineScope = (this.data.myScope || {})[day];

      if (!meEntry) {
        who = '<div class="gfbc-free">You are available.</div>';
      } else if (meEntry.locked && mineScope === undefined) {
        // Derived from a booking, so there is no row to re-scope and nothing
        // here can clear it. Naming the band is what this calendar does not
        // tell OTHER bands -- but this is the viewer's own row, and
        // `with_artist` is filled in only for bands they play in, so for
        // them the honest sentence is which band (2026-11-18).
        who = meEntry.with_artist
          ? '<div class="gfbc-unavail">' + esc(meEntry.with_artist) +
            ' is booked this day.</div>' +
            '<div style="color:var(--text-gray);font-size:0.76rem;margin-top:2px;">' +
            'You play in that band, so this day is taken \u2014 you have not ' +
            'marked it off, and you do not need to.</div>'
          : '<div class="gfbc-free">You are committed elsewhere this day.</div>';
      } else {
        // State comes from my_scope, which carries the viewer's rows across
        // ALL their bands — this grid only ever loads this band's, so ticking
        // from it would have dropped the others.
        var isAll = mineScope === "all" ||
                    (mineScope === undefined && meEntry.scope === "all");
        var pickedIds = {};
        if (Array.isArray(mineScope)) {
          mineScope.forEach(function (id) { pickedIds[Number(id)] = true; });
        } else if (!isAll) {
          pickedIds[Number(self3.data.artistId)] = true;
        }
        who = this.scopeBlock(myBands, isAll, pickedIds, null, day);
      }
    }

    var act = "";

    box.style.display = "block";
    // A previewed day is the one under the pointer, not the one that was
    // clicked -- and the only difference between the two panels used to be
    // the date in this heading, which is exactly what made the panel seem to
    // wander. Both halves are said here, in one place: the chip on the
    // heading, and the line that names the day still selected.
    var tag = previewing ? ' <span class="gfbc-peek">preview</span>' : "";
    var note = previewing
      ? '<p class="gfbc-peeknote">Previewing \u2014 the day you clicked (' +
        esc(new Date(this.selected + "T12:00:00").toLocaleDateString(
          undefined, { month: "short", day: "numeric" })) +
        ") stays selected.</p>"
      : "";
    box.innerHTML = "<h4>" + esc(pretty) + tag + "</h4>" + who + act + note;

    var self2 = this;
    // One handler for both calendars: the band panel and the profile panel
    // render the same `.gfbc-band` checkboxes and post to the same endpoint,
    // so the two screens cannot disagree about what a scope is.
    // One handler for both calendars, like the scope checkboxes above it.
  box.querySelectorAll(".gfbc-rep").forEach(function (el) {
    el.addEventListener("click", function () { self2.openWeekdayPicker(el.dataset.day); });
  });

  box.querySelectorAll(".gfbc-band").forEach(function (el) {
      el.addEventListener("change", function () {
        var picks = Array.prototype.slice
          .call(box.querySelectorAll(".gfbc-band:checked"))
          .map(function (c) { return Number(c.value); });
        self2.saveScope(day, picks);
      });
    });

  };

  var mounted = {};   // element id -> Cal, so two callers cannot double-mount

  // ── "All dates" snapshot ──────────────────────────────────────────────
  // A month grid answers "is the 14th free". It is poor at "when are we out
  // over the next year", which is the question when someone is planning. This
  // lists every marked day in order, collapsing consecutive days into one row.

  function addDays(isoStr, n) {
    var p = isoStr.split("-");
    var d = new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2]));
    d.setDate(d.getDate() + n);
    return iso(d);
  }

  function prettyDay(isoStr) {
    return new Date(isoStr + "T12:00:00").toLocaleDateString(undefined, {
      weekday: "short", month: "short", day: "numeric", year: "numeric"
    });
  }

  // Two consecutive days only belong on one line when the SAME people are out
  // on both. Merging on date alone would print "Oct 10 - Oct 12" over three
  // days that each had a different member away, which is just wrong.
  function mergeRuns(days, keyOf) {
    var dates = Object.keys(days).filter(function (d) { return (days[d] || []).length; }).sort();
    var runs = [];
    dates.forEach(function (d) {
      var k = keyOf(days[d]);
      var last = runs[runs.length - 1];
      if (last && last.key === k && addDays(last.end, 1) === d) {
        last.end = d;
        last.count += 1;
        return;
      }
      runs.push({ start: d, end: d, key: k, count: 1, entries: days[d] });
    });
    return runs;
  }

  Cal.prototype.openList = async function () {
    var self = this;
    // On <body>, not inside root: render() rewrites root.innerHTML on every
    // toggle, which would tear the sheet out from under whoever is reading it.
    if (!this._sheetId) {
      this._sheetId = "gfbcSheet_" + (this.root.id || Math.random().toString(36).slice(2));
    }
    var host = document.getElementById(this._sheetId);
    if (!host) {
      host = document.createElement("div");
      host.className = "gfbc-modal";
      host.id = this._sheetId;
      document.body.appendChild(host);
      host.addEventListener("click", function (e) {
        if (e.target === host || (e.target.closest && e.target.closest("[data-close]"))) {
          host.classList.remove("open");
        }
      });
      document.addEventListener("keydown", function (e) {
        if (e.key === "Escape") host.classList.remove("open");
      });
    }
    host.innerHTML = '<div class="gfbc-sheet"><div class="gfbc-sheet-head">' +
      "<h4>All dates</h4><button type=\"button\" data-close=\"1\" aria-label=\"Close\">\u00D7</button>" +
      '</div><div class="gfbc-sheet-body"><p class="gfbc-empty">Loading\u2026</p></div></div>';
    host.classList.add("open");

    // The grid holds three months; the snapshot asks for its own range rather
    // than listing whatever happens to be loaded.
    //
    // Starts at the 1st of the current month, not today: a day marked earlier
    // this month is still on the grid, and a list that silently omitted it
    // would not be "all dates". Runs 13 months, so the same month next year is
    // included rather than falling just outside the window.
    //
    // Month arithmetic via Date, not a day count — `new Date(y, m + 13, 0)` is
    // the last day of the 13th month and handles month lengths, year rollover
    // and leap years without any of it being spelled out here.
    var _now = new Date();
    var from = iso(new Date(_now.getFullYear(), _now.getMonth(), 1));
    var to = iso(new Date(_now.getFullYear(), _now.getMonth() + 13, 0));
    var days = {};
    try {
      var url = this.o.mode === "band"
        ? "/api/artists/" + this.o.artistId + "/calendar?start=" + from + "&end=" + to
        : "/api/me/days-off?start=" + from + "&end=" + to;
      var res = await fetch(url, { credentials: "include" });
      if (res.ok) days = (await res.json()).days || {};
    } catch (e) { /* falls through to the empty state */ }

    var isBand = this.o.mode === "band";
    var runs = mergeRuns(days, function (list) {
      return isBand
        ? list.map(function (m) { return m.user_id; }).sort().join(",")
        : "me";
    });

    var body = host.querySelector(".gfbc-sheet-body");
    if (!runs.length) {
      body.innerHTML = '<p class="gfbc-empty">Nothing marked in the next 13 months.</p>';
      return;
    }
    body.innerHTML = runs.map(function (r) {
      var when = r.start === r.end
        ? prettyDay(r.start)
        : prettyDay(r.start) + " \u2013 " + prettyDay(r.end);
      var who = isBand
        ? r.entries.map(function (m) {
            return esc(m.name);
          }).join(", ")
        : "";
      // All three cells always, even when empty: a skipped cell would slide the
      // next row's content into the wrong column.
      return '<div class="gfbc-li">' +
               '<span class="gfbc-li-d">' + esc(when) + "</span>" +
               '<span class="gfbc-li-n">' + who + "</span>" +
               '<span class="gfbc-li-c">' + (r.count > 1 ? r.count + " days" : "") + "</span>" +
             "</div>";
    }).join("");
  };

  window.gfBandCalendar = {
    mount: function (opts) {
      if (!opts || !opts.el) return null;
      var key = typeof opts.el === "string" ? opts.el : (opts.el.id || "");
      if (key && mounted[key]) return mounted[key];
      var c = new Cal(opts);
      if (!c.root) return null;
      if (key) mounted[key] = c;
      c.load();
      return c;
    }
  };

  // Self-mount from markup. The calendar used to appear only if a separate
  // page-init file called mount(), and when that file was rewritten without a
  // new cache-buster, browsers kept the old copy: it still revealed the panel
  // but never mounted anything, so the tab rendered empty with no error. This
  // removes the dependency — the element that needs a calendar says so itself.
  function autoMount() {
    document.querySelectorAll("[data-gfbc-mode]").forEach(function (el) {
      var mode = el.getAttribute("data-gfbc-mode");
      var opts = { el: el.id || el, mode: mode };
      if (mode === "band") {
        var aid = el.getAttribute("data-artist-id") ||
                  new URLSearchParams(window.location.search).get("artist_id");
        if (!aid) return;                       // nothing to show a calendar for
        opts.artistId = parseInt(aid, 10);
        var section = document.getElementById("availabilitySection");
        if (section && section.style.display === "none") section.style.display = "";
      }
      window.gfBandCalendar.mount(opts);
    });
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", autoMount);
  } else {
    autoMount();
  }
})();
