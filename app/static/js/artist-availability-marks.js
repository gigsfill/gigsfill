/**
 * Member-unavailable marks on the artist's booking calendar.
 * ==========================================================
 * 2026-10-08. The band calendar knows who cannot play on which days, but the
 * calendar an artist actually books from knew nothing about it — so you could
 * be looking straight at an open Saturday with half the band away and have no
 * idea until after you applied.
 *
 * Draws a small square per absent member in the bottom-left of each day cell,
 * carrying their initials in the same per-person colour the band calendar
 * uses, so the two read as one thing.
 *
 * Injected rather than built into renderCalendar(): artist.book-gigs.js is
 * ~127KB and already exposes `.calendar-day[data-date]` as a decoration hook
 * for the external-gig bubbles. This follows that, including the
 * MutationObserver + rAF and the self-mutation guard — without the guard the
 * observer sees its own marks and loops.
 */
(function () {
  "use strict";

  var MARK = "gf-unavail-mark";
  var _days = {};            // iso -> [{user_id, name}]
  var _loadedKey = "";       // month window already fetched
  var _artistId = null;
  var _injecting = false;
  var _mo = null;

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function initials(name) {
    var p = String(name || "").trim().split(/\s+/).filter(Boolean);
    if (!p.length) return "?";
    if (p.length === 1) return p[0].slice(0, 2).toUpperCase();
    return (p[0][0] + p[p.length - 1][0]).toUpperCase();
  }

  function styles() {
    if (document.getElementById("gfUnavailStyles")) return;
    var el = document.createElement("style");
    el.id = "gfUnavailStyles";
    el.textContent = [
      /* Bottom-left, clear of the gig bubbles which stack from the top. The
         cell is given position:relative only if it has none, so an existing
         layout is not disturbed. */
      /* `right` as well as `left` since 2026-11-18: the other-band chip is
         bounded by the cell rather than by a guessed pixel width, and
         without a right edge it had nothing to be a percentage of. */
      "." + MARK + " { position:absolute; left:4px; right:4px; bottom:3px;",
      "  display:flex; gap:2px; align-items:center; flex-wrap:wrap;",
      "  pointer-events:auto; z-index:2; }",
      /* 16px and 4px radius to match the squares on the band calendar — a
         member should be the same mark in both places. */
      "." + MARK + " b { width:16px; height:16px; border-radius:4px;",
      "  font-size:0.52rem; font-weight:700; line-height:16px; text-align:center;",
      /* !important because artist-book-gigs.html carries a blanket
         `.calendar > * * { background: transparent !important }` reset. Its
         own comment warns this "nukes the background -> invisible text"; the
         chips rendered transparent with white text until this matched it. */
      "  background:#ef4444 !important; color:#fff; letter-spacing:-0.02em;",
      "  display:block; }",
      "." + MARK + " i { font-style:normal; font-size:0.54rem; color:#fca5a5; }",
      /* The other-band chip: outline, grey, text-decoration cleared. A <u>
         because this row already uses <b> and <i> as its two shapes and a
         third tag keeps the CSS as flat as the rest of this file. */
      /* 2026-11-18, the owner: *"the little block 'Fridays Past-Booked' is
         cutting off, let's make it wider so all the text shows."* It was
         capped at 78px, which truncated every band name. Bounded by the
         cell now (max-width:100% of a row that spans it), so the whole
         label shows wherever there is room for it. */
      "." + MARK + " u { text-decoration:none; font-size:0.52rem; font-weight:700;",
      "  color:#94a3b8; border:1px solid rgba(148,163,184,0.5); border-radius:3px;",
      "  padding:0 4px; line-height:1.55; white-space:nowrap; max-width:100%;",
      "  overflow:hidden; text-overflow:ellipsis; display:block; }",
      /* On a phone a day cell is too narrow for any one-line label, so the
         text wraps instead of being cut -- three short lines beat a name
         ending in an ellipsis. */
      "@media (max-width:620px) { ." + MARK + " b { width:11px; height:11px;",
      "  line-height:11px; font-size:0.42rem; }",
      "  ." + MARK + " u { white-space:normal; font-size:0.42rem;",
      "    line-height:1.2; text-overflow:clip; } }"
    ].join("\n");
    document.head.appendChild(el);
  }

  function monthWindow() {
    // Whatever the grid is showing, plus a month either side — the visible
    // grid spills into neighbouring months.
    var cal = document.getElementById("calendar") ||
              document.querySelector(".calendar, #calendarEl");
    var dates = cal ? Array.prototype.slice
      .call(cal.querySelectorAll(".calendar-day[data-date]"))
      .map(function (c) { return c.getAttribute("data-date"); })
      .filter(Boolean).sort() : [];
    if (!dates.length) return null;
    return { start: dates[0], end: dates[dates.length - 1] };
  }

  async function load() {
    var w = monthWindow();
    if (!w || !_artistId) return false;
    var key = w.start + ".." + w.end;
    if (key === _loadedKey) return true;      // same grid, nothing to refetch
    try {
      var r = await fetch("/api/artists/" + _artistId + "/calendar?start=" +
                          w.start + "&end=" + w.end, { credentials: "include" });
      if (!r.ok) return false;                // not a member of this artist
      var d = await r.json();
      _days = (d && d.days) || {};
      _loadedKey = key;
      return true;
    } catch (e) { return false; }
  }

  function inject() {
    if (_injecting) return;
    var cal = document.getElementById("calendar") ||
              document.querySelector(".calendar, #calendarEl");
    if (!cal) return;
    _injecting = true;
    try {
      styles();
      // Clear calendar-wide first. Removing only the dates in the fresh set
      // would strand a mark on a day whose last absence was just undone.
      cal.querySelectorAll("." + MARK).forEach(function (el) { el.remove(); });

      cal.querySelectorAll(".calendar-day[data-date]").forEach(function (cell) {
        var iso = cell.getAttribute("data-date");
        var off = iso && _days[iso];
        if (!off || !off.length) return;

        if (getComputedStyle(cell).position === "static") {
          cell.style.position = "relative";
        }
        // 2026-11-18: the same rule as the band calendar. A square means
        // AVAILABILITY -- somebody cannot play -- and a row DERIVED from a
        // booking with one of the VIEWER's own bands is not that. The owner,
        // on Fifty Proof's booking calendar: *"i'm on fifty proof calendar
        // and today, i see the JC, shouldn't i see the fridays past marker
        // we just added instead?"* Yes: this calendar reads the same payload
        // and had the same confusion.
        //
        // `with_artist` arrives filled in only on the viewer's own row and
        // only for bands they play in, so nothing here can name another
        // member's other band.
        var mineBooked = off.filter(function (m) {
          return m.is_self && m.locked && !m.marked && m.with_artist;
        });
        var unavail = off.filter(function (m) {
          return mineBooked.indexOf(m) === -1;
        });
        var names = unavail.map(function (m) { return m.name; }).join(", ");
        var wrap = document.createElement("div");
        wrap.className = MARK;
        // The row title only ever describes the squares in it.
        wrap.title = names
          ? names + (unavail.length === 1 ? " is" : " are") + " unavailable"
          : "";

        // Two initials then a count: three 14px squares already crowd a cell
        // that may also be carrying gig bubbles.
        // Red for everyone, not a colour per member. On this calendar the
        // question is "can we take this gig", and red is the same "cannot
        // play" the availability calendar uses. Per-member hues made the
        // marks read as decoration and the darker ones looked black at 16px.
        unavail.slice(0, 2).forEach(function (m) {
          var b = document.createElement("b");
          b.textContent = initials(m.name);
          // Per chip, not only on the row: initials alone do not say what
          // they mean, and hovering the square is what someone will try.
          b.title = m.name + " \u2014 unavailable";
          wrap.appendChild(b);
        });
        if (unavail.length > 2) {
          var more = document.createElement("i");
          more.textContent = "+" + (unavail.length - 2);
          more.title = unavail.slice(2).map(function (m) { return m.name; })
                          .join(", ") + " \u2014 unavailable";
          wrap.appendChild(more);
        }
        // One chip per band of theirs that is playing. Outlined and grey,
        // never the red square's look: this band is free that night, another
        // of their bands is not.
        mineBooked.forEach(function (m) {
          var tag = document.createElement("u");
          tag.textContent = m.with_artist + " \u2013 Booked";
          tag.title = m.with_artist + " is booked this day \u2014 you play in " +
                      "that band. Nothing is marked off on your availability.";
          wrap.appendChild(tag);
        });
        if (!wrap.childNodes.length) return;
        cell.appendChild(wrap);
      });
    } finally {
      _injecting = false;
    }
  }

  async function refresh() {
    if (await load()) inject();
  }

  /* A day marked or cleared on the Availability tab must show on the
     calendar tab straight away -- switching tabs is not a page load, and
     `load()` short-circuits on the month it already has, so without
     dropping that key the mark sat there until the page was reloaded.
     band-calendar.js fires this on every change it makes. */
  async function forceRefresh() {
    _loadedKey = "";
    await refresh();
  }

  function start() {
    _artistId = new URLSearchParams(window.location.search).get("artist_id");
    if (!_artistId) return;
    var cal = document.getElementById("calendar") ||
              document.querySelector(".calendar, #calendarEl");
    if (!cal) { setTimeout(start, 400); return; }   // calendar not built yet

    refresh();
    // The grid is rebuilt wholesale on month change, so watch for it. rAF
    // coalesces the burst of mutations a re-render produces into one pass.
    _mo = new MutationObserver(function () {
      if (_injecting) return;                        // ignore our own marks
      cancelAnimationFrame(_mo._raf);
      _mo._raf = requestAnimationFrame(refresh);
    });
    _mo.observe(cal, { childList: true, subtree: true });
  }

  document.addEventListener("gf:days-off-changed", forceRefresh);

  window.gfAvailabilityMarks = { refresh: refresh, forceRefresh: forceRefresh };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
