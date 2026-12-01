/* The Showcases panel: the act's showcases, their replies, and the list
 * of people they email about them.
 *
 * 2026-12-01, the owner: *"embed s pnel"* -- the Showcases tab added
 * earlier the same day was an anchor out to `artist-showcases.html`, and
 * it is a real tab panel now.
 *
 * THIS IS THE ONLY COPY. `app/artist-showcases.html` is a redirect to
 * `artist-book-gigs.html?artist_id=N&tab=showcases`, so every link that
 * already exists -- the two sibling artist pages' headers, the
 * `showcases_url` in a sent pitch email, a bookmark -- lands on this
 * panel. The alternative was a page and a tab running the same 500 lines,
 * which is exactly the Email Center trap CLAUDE.md records: the UI lives
 * in `venue-create-gigs.html` and `venue-email-center.html` is dead and
 * drifting.
 *
 * Extracted verbatim from that page's inline block apart from four
 * things, each marked below: the page-chrome wiring is dropped (the
 * calendar page owns it, and three of the eleven globals collided), the
 * act switcher points at the tab, nothing fetches until the tab is
 * opened, and the markup and CSS live in `artist-book-gigs.html` beside
 * every other tab's.
 */
(function () {
  "use strict";

  var state = { showcases: [], contacts: [], mailable: 0 };

  /* The act this page is for.
   *
   * `?artist_id=` is authoritative, the same convention gf-logo-link.js
   * and the three sibling artist pages already use. It is validated as a
   * positive integer before it goes anywhere near a URL -- and the server
   * still runs `check_artist_access` on it, so a hand-typed id belonging
   * to somebody else is a 403, not a leak.
   *
   * Null until /api/me answers, for a visitor who arrived without one.
   * Every request below carries it, because the endpoints that take no
   * artist GUESS one, and the guess is the account's lowest artist id. */
  var ART = (function () {
    var raw = (new URLSearchParams(window.location.search)
                 .get("artist_id") || "").trim();
    return /^[0-9]{1,9}$/.test(raw) && +raw > 0 ? +raw : null;
  })();

  /* `?artist_id=N`, or "" while we still do not know which act. Never a
     bare "?artist_id=" -- that reads as the explicit answer "no artist"
     and FastAPI would hand the route a None it treats as "guess". */
  function aq(first) {
    if (!ART) return "";
    return (first ? "?" : "&") + "artist_id=" + encodeURIComponent(ART);
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function $(id) { return document.getElementById(id); }
  function say(el, text, ok) {
    el.className = ok ? "sh-ok" : "sh-bad";
    el.textContent = text;
    if (ok) setTimeout(function () { el.textContent = ""; }, 6000);
  }
  function prettyDate(iso) {
    if (!iso) return "";
    var p = String(iso).split("-");
    if (p.length !== 3) return iso;
    var d = new Date(+p[0], +p[1] - 1, +p[2]);
    return isNaN(d) ? iso : d.toLocaleDateString(undefined,
      { weekday: "short", month: "short", day: "numeric", year: "numeric" });
  }

  // ── showcases ───────────────────────────────────────────────────
  async function load() {
    try {
      var d = await window.apiGetSafe("/api/showcases" + aq(true));
      state.showcases = d.showcases || [];
      state.mailable = d.mailable_count || 0;
      render();
    } catch (e) {
      $("list").innerHTML = '<div class="panel sh-panel sh-bad">Could not load: ' +
                            esc(e.message) + "</div>";
    }
  }

  function render() {
    var el = $("list");
    if (!state.showcases.length) {
      el.innerHTML = '<div class="panel sh-panel sh-empty">' +
        "No showcases yet. Add a gig on your calendar and tick " +
        "<strong>Make This a Showcase Gig?</strong> \u2014 then the link to " +
        "send out shows up here." +
        "</div>";
      return;
    }
    el.innerHTML = state.showcases.map(card).join("");
  }

  function card(s) {
    var when = s.target_date ? prettyDate(s.target_date)
                             : (s.window_text || "no date yet");
    var where = [s.city, s.state].filter(Boolean).join(", ");
    var url = s.share_url || (location.origin + "/s/" + s.slug);
    var c = window.GfShowcase.counts(s.tally);
    // Compared as date strings: 'YYYY-MM-DD' sorts correctly and the
    // deadline day itself still counts as open, matching the server.
    var closed = !!s.rsvp_deadline &&
      String(s.rsvp_deadline).slice(0, 10) < new Date().toISOString().slice(0, 10);

    // THE DATE IS THE HEADLINE. An artist scanning this page is looking
    // for a night, not for a title they wrote themselves -- "Thu, Dec 3,
    // 2026 \u00b7 Thousand Oaks, CA" is what they are trying to find. The
    // title drops to the line under it, and the reply-by under that.
    return '<div class="panel sh-card ' + esc(s.status) + '">' +
      '<div style="margin-bottom:12px;">' +
        window.GfShowcase.badgeHtml(s) + "</div>" +
      "<h3>" + esc(when) + (where ? " &middot; " + esc(where) : "") + "</h3>" +
      '<div class="sh-sub">' +
        esc(s.title || ("A show in " + (s.city || "town"))) +
        (s.venue_name ? " &middot; " + esc(s.venue_name) : "") + "</div>" +
      '<div class="sh-meta">' +
        (s.rsvp_deadline
          ? '<span style="color:' + (closed ? "#fbbf24" : "#94a3b8") + ';">' +
            (closed ? "replies closed " : "reply by ") +
            esc(prettyDate(s.rsvp_deadline)) + "</span>"
          : "No reply deadline") +
        (s.status !== "gathering" ? " &middot; " + esc(s.status) : "") + "</div>" +

      window.GfShowcase.tallyHtml(s.tally, s.id) +

      // The honest framing, every time the number is shown. A venue told 40
      // that sees 15 never trusts us again.
      (c.yesReplies >= 5
        ? '<div class="sh-note">' + c.yesReplies + ' people <strong>said</strong> ' +
          "they'd come" +
          (c.yes > c.yesReplies
            ? " (" + c.yes + " counting the people they're bringing)" : "") +
          '. Tell a venue exactly that &mdash; a free yes turns into a body maybe ' +
          'half the time, and a number you oversold once is a venue you lose.</div>'
        : "") +

      '<div class="sh-link"><code>' + esc(url) + "</code>" +
        '<button class="sh-btn ghost small" title="Copy this link to share." ' +
          'onclick="shCopy(\'' + esc(url) + '\', this)">Copy Link</button>' +
        '<button class="sh-btn ghost small" title="Open the page your people see." ' +
          'onclick="window.open(\'' + esc(url) + '\', \'_blank\')">Open Page</button>' +
      "</div>" +

      '<div class="sh-actions">' +
        (closed ? "" :
          '<button class="sh-btn small" title="Step one: send your saved list the ' +
          'ask, prefilled with what you sent last time. The replies are the ' +
          'headcount you pitch with." onclick="shBlast(' + s.id + ')">' +
          "1. Email My List" + (state.mailable ? " (" + state.mailable + ")" : "") + "</button>") +
        (s.status === "confirmed" ? "" :
          '<button class="sh-btn small" style="background:#1a1a2e;border:1px solid ' +
          'rgba(139,92,246,0.5);color:#a78bfa;" title="Step two: email a venue&#39;s ' +
          'booker these numbers. You type one address; we write the pitch, and they ' +
          'can answer yes or no from the email." ' +
          'onclick="shPitchVenue(' + s.id + ')">2. Email A Venue</button>' +
          '<button class="sh-btn ghost small" style="color:#34d399;' +
          'border-color:rgba(52,211,153,0.4);" title="Step three: a room said yes. ' +
          'Puts the venue on the gig and tells everyone who said yes or maybe." ' +
          'onclick="shLockIn(' + s.id + ')">3. We Got A Venue</button>') +
        '<button class="sh-btn ghost small" title="Everyone who answered, and ' +
        'what they said." onclick="shWho(' + s.id + ')">Who Replied</button>' +
        '<button class="sh-btn ghost small" title="Delete the page and its ' +
        'replies. Cannot be undone." onclick="shDelete(' + s.id + ')">Delete</button>' +
      "</div></div>";
  }

  window.shCopy = function (url, btn) {
    return window.GfShowcase.copyLink(url, btn);
  };

  // The same modal the tally squares open, on the Yes tab. It used to be
  // its own list with all three answers mixed together, so "who are my
  // six maybes" meant reading past the fourteen yeses.
  window.shWho = function (id) {
    window.GfShowcase.showReplies(id, "yes");
  };

  // Shared with the rest of the showcase dialogs, so an artist who meets
  // this once meets the same thing everywhere.
  window.shBlast = function (id) {
    window.GfShowcase.emailList(id, load);
  };

  // Same two actions as the gig modal on the calendar, so an artist who
  // learns them in one place knows them in the other.
  // Both dialogs come from showcase-actions.js, shared with the gig modal
  // on the calendar. shConfirm() used to live here too -- a second, simpler
  // "got a venue?" that set the name and told nobody; nothing called it.
  window.shPitchVenue = function (id) {
    window.GfShowcase.pitchVenue(id, load);
  };

  window.shLockIn = function (id) {
    var sc = null;
    for (var i = 0; i < state.showcases.length; i++) {
      if (state.showcases[i].id === id) { sc = state.showcases[i]; break; }
    }
    window.GfShowcase.lockIn(id, sc || {}, load);
  };

  window.shDelete = async function (id) {
    // The date on the artist's calendar goes too (2026-11-11) -- left
    // behind it read as an ordinary gig at a venue called "TBD". Except
    // once the room is confirmed: that row is a real gig now, and
    // deleting the headcount record must not take it off their calendar.
    var row = null;
    for (var k = 0; k < state.showcases.length; k++) {
      if (state.showcases[k].id === id) { row = state.showcases[k]; break; }
    }
    var keepsGig = !!row && row.status === "confirmed";

    // Who is waiting on this night, asked BEFORE the dialog opens so the
    // warning is in the first screen the artist reads rather than
    // appearing underneath one they have already decided about. Fails
    // open -- `deleteWarningHtml("")` is the ordinary single-step
    // confirmation this has always been.
    var impact = await window.GfShowcase.deleteImpact(id);
    var warn = window.GfShowcase.deleteWarningHtml(impact);

    var body = warn +
      '<p style="margin:0;">The page stops working and the replies go with it. ' +
      "They were given for this show, so we don't keep them attached to nothing." +
      (keepsGig
        ? " The gig itself stays on your calendar."
        : " The date comes off your calendar too.") + "</p>";

    function reallyDelete() {
      // `closeAllModals` BEFORE the first await: gf-modals keeps a dialog
      // open when a handler returns a Promise, and the failure path opens
      // its own. (CLAUDE.md: an async gf-modal handler owns the close.)
      if (window.closeAllModals) window.closeAllModals();
      return (async function () {
        try { await window.apiDeleteSafe("/api/showcases/" + id); }
        catch (e) { window.showErrorModal("Could Not Delete", e.message); }
        load();
      })();
    }

    // A second press when a room is waiting on the night -- the owner:
    // *"are you sure you want to delete? if they click delete again,
    // remove it completely and alert the venue also."* The venue is
    // alerted by the DELETE itself (`showcase_cleanup._asked_venues`), so
    // this step exists to stop the artist being surprised by that email,
    // not to send it.
    var buttons = warn
      ? [{ text: "Keep it", style: "ghost" },
         { text: "Delete anyway", style: "danger", onClick: function () {
             if (window.closeAllModals) window.closeAllModals();
             window.showStyledModal(
               "Delete and Tell " + (impact && impact.asked &&
                 impact.asked.length === 1 ? "The Venue" : "The Venues") + "?",
               '<p style="margin:0 0 10px;">' +
               window.GfShowcase.joinNames((impact || {}).asked || []) +
               " will be emailed that this night is off, and the showcase, " +
               "its page and its replies are removed. This cannot be undone.</p>",
               [{ text: "Keep it", style: "ghost" },
                { text: "Delete", style: "danger",
                  onClick: reallyDelete }],
               { size: "sm", tone: "error" });
           } }]
      : [{ text: "Cancel", style: "ghost" },
         { text: "Delete", style: "danger", onClick: reallyDelete }];

    window.showStyledModal(
      warn ? "A Venue Is Waiting On This Night" : "Delete This Showcase?",
      body, buttons, { size: "sm", tone: warn ? "error" : "warning" });
  };

  // ── where "Back to my calendar" actually goes ───────────────────
  // artist-book-gigs.html needs ?artist_id=N. Without it the page bounces
  // the visitor out to the login screen, which is how this button
  // stranded people. Resolved from /api/me, exactly as gf-logo-link.js
  // does it on the other app pages.
  /* Which act, and say it.
   *
   * `?artist_id=` wins. Without one this takes the account's first act --
   * the same answer the server's own fallback gives, so the two cannot
   * disagree about which list is on screen -- but it NAMES the act and,
   * on an account with more than one, offers the switch. The silent
   * version of this guess is what put a different act's showcases,
   * contacts and calendar link in front of the owner (2026-11-24). */
  function renderWhose(artists, id) {
    var row = $("whoseRow");
    if (!row || !artists.length) return;
    var mine = artists.filter(function (a) { return +a.id === +id; })[0];
    var name = function (a) {
      return a && (a.name || a.artist_name) ? (a.name || a.artist_name)
                                            : ("Artist " + (a && a.id));
    };
    var others = artists.filter(function (a) { return +a.id !== +id; });
    row.style.display = "flex";
    /* LINKS, not a dropdown. Every other cross-act control in this header
       is a stamped <a>, the destination is then visible in the DOM rather
       than locked inside a change handler, and it is one click instead of
       two. Three acts is the realistic maximum on an account. */
    row.innerHTML = "<span>Showcases and email list for <strong " +
      'style="color:#e9d5ff;">' + esc(mine ? name(mine) : "this act") +
      "</strong></span>" +
      (others.length
        ? '<span style="color:#64748b;">switch to</span>' +
          others.map(function (a) {
            /* The TAB, not the retired standalone page -- which now only
               redirects here, so linking to it would cost every switch a
               round trip through /api/me. */
            return '<a href="/app/artist-book-gigs.html?artist_id=' +
              encodeURIComponent(a.id) + '&tab=showcases" class="whose-alt" ' +
              'style="color:#f0abfc;text-decoration:none;' +
              'border:1px dashed rgba(168,85,247,0.45);border-radius:6px;' +
              'padding:2px 8px;" title="Each act has its own showcases and ' +
              'its own email list.">' + esc(name(a)) + "</a>";
          }).join("")
        : "");
  }

  /* NOTHING FETCHES UNTIL THE TAB IS OPENED.
   *
   * On its own page these two loads were the page. Here they would be two
   * requests on every visit to the calendar, for a panel most visits
   * never look at -- and `artist-book-gigs.html` is already the heaviest
   * page in the app. `switchTab('showcases')` calls `open()` below, and
   * `?tab=showcases` reaches the same call through that page's existing
   * deep-link handler.
   *
   * `_armed` is the second half: `wireHeader` may correct a bad
   * `?artist_id=` and re-arm, and on the standalone page that meant "load
   * again". Here the tab may not be open yet, so a re-arm must not fetch
   * -- it must only make the NEXT open fetch. */
  var _wanted = false;      // the tab has been opened at least once
  var _settled = false;     // wireHeader has had its say about the act
  var _loadedFor;           // the act the data on screen belongs to

  function startLoads() {
    if (!_wanted) return;                      // the tab is not open
    /* DO NOT MAKE THE SERVER GUESS (2026-12-01).
     *
     * On the standalone page `startLoads` was only ever reached from
     * `wireHeader`, so `ART` was always resolved by the time it ran.
     * Here the tab can be opened on the very first paint, before
     * /api/me has answered -- and `/api/showcases` with no `artist_id`
     * does not fail, it GUESSES, and the guess is the account's lowest
     * artist id. So an act with three bands could open this tab and be
     * shown another band's showcases and another band's email list,
     * which is the `_artist_for_user` trap this panel's own `whoseRow`
     * exists to make answerable.
     *
     * The exception is an account with NO artist: there is nothing to
     * guess between, and the empty state still has to paint. `_settled`
     * is how those two cases are told apart -- caught by
     * `tests/js/the_page_knows_which_act.js`, which failed on the bare
     * fetch the moment the panel became openable early. */
    if (ART === null && !_settled) return;
    /* Keyed on the ACT, not a bare "have we loaded" flag: `wireHeader`
       may resolve or correct `ART` after a first load, and that is a
       different question with a different answer. Re-opening the tab for
       the SAME act must still not re-fetch, or a half-typed paste box is
       discarded by a trip to the calendar and back. */
    if (_loadedFor === ART) return;
    _loadedFor = ART;
    load();
    loadContacts();
  }

  /* Called by `switchTab('showcases')`. Idempotent: switching away and
     back must not re-fetch, because the panel's own actions keep it
     current and a silent reload would discard a half-typed paste box. */
  function open_() {
    _wanted = true;
    startLoads();
  }

  window.GfShowcasesPanel = {
    open: open_,
    /* For the act switcher and for tests: which act this panel is for. */
    artistId: function () { return ART; },
    /* Re-read from the server. The explicit version of the reload the
       standalone page got for free from a full navigation. */
    reload: function () { if (_wanted) { load(); loadContacts(); } },
  };

  (async function wireHeader() {
    try {
      var r = await fetch("/api/me", { credentials: "include" });
      /* `_settled` goes up on EVERY exit from here, including the two
         failures: it means "the act question has been asked", not "an act
         was found". Without it a signed-out visitor or an account with no
         artist would leave the panel permanently blank, waiting for an
         answer that is never coming. */
      if (!r.ok) { _settled = true; return startLoads(); }
      var me = await r.json();
      var artists = Array.isArray(me.artists) ? me.artists : [];
      if (!artists.length) { _settled = true; return startLoads(); }
      /* An id in the URL that is not on this account is not honored --
         the server would 403 it anyway, and silently swapping it for the
         first act is how this bug behaved in the first place.

         The loads may ALREADY have fired on that id, because a stamped
         link is the normal case and waiting on /api/me to paint it would
         cost a round trip on every visit. So the bad id is corrected
         here and `startLoads` re-fetches by itself, because it is keyed
         on the act rather than on a has-run flag: one wasted 403 on a
         hand-typed id, against no delay on every honest one. */
      var known = artists.some(function (a) { return +a.id === +ART; });
      if (ART && !known) ART = null;
      if (!ART) ART = +artists[0].id;
      _settled = true;
      var id = ART;
      renderWhose(artists, id);
      startLoads();
      /* The page chrome that used to be wired here -- backBtn,
         artistEditBtn, artistProfileBtn, the Messages button, the unread
         badge poll and `applyVanityToLinks` -- is NOT repeated. This runs
         inside artist-book-gigs.html, which already owns all six, and
         `window.showRecentMessages` / `openInboxModal` /
         `applyVanityToLinks` are each defined by that page's own init.
         Re-defining them here is the collision this extraction exists to
         avoid: three of the eleven globals the standalone page set were
         already taken on the calendar page. */
    } catch (e) { /* keep the fallbacks */ }
  })();

  // ── contacts ────────────────────────────────────────────────────
  // Paged and searchable: a working act's list runs to hundreds and the
  // page used to render every row into one short scroller.
  var cPage = { q: "", offset: 0, limit: 50, matched: 0, total: 0 };

  async function loadContacts() {
    try {
      var qs = "?limit=" + cPage.limit + "&offset=" + cPage.offset +
               (cPage.q ? "&q=" + encodeURIComponent(cPage.q) : "") + aq(false);
      var d = await window.apiGetSafe("/api/artist/contacts" + qs);
      state.contacts = d.contacts || [];
      state.mailable = d.mailable || 0;
      cPage.matched = d.matched || 0;
      cPage.total = d.total || 0;
      cPage.limit = d.limit || cPage.limit;

      // Just the number, in the heading: "My Email List (247)". It used
      // to read "- 247 total, 245 mailable", which invited the question
      // "why would any of them not be mailable?" -- the answer being an
      // unsubscribe or a hard bounce, which is the list working as it
      // should and not something to put in a heading.
      $("contactCount").textContent = cPage.total ? "(" + cPage.total + ")" : "";
      renderContacts();
      render();
    } catch (e) {
      $("contactsList").innerHTML = '<div class="sh-bad">' + esc(e.message) + "</div>";
    }
  }

  function renderContacts() {
    var showing = $("contactShowing");
    if (showing) {
      showing.textContent = !cPage.matched ? ""
        : (cPage.offset + 1) + "\u2013" +
          Math.min(cPage.offset + state.contacts.length, cPage.matched) +
          " of " + cPage.matched;
    }

    $("contactsList").innerHTML = state.contacts.length
      ? state.contacts.map(function (c) {
          var off = c.unsubscribed_at || c.bounced;
          // The address is shown ONCE. It used to appear in both columns
          // for anyone with no name against them, because the first
          // column fell back to the email and the second always printed
          // it.
          var named = !!(c.name && c.name.trim());
          return '<div class="sh-contact">' +
            '<span class="who"' + (off ? ' style="color:#64748b;"' : "") + ">" +
              esc(named ? c.name : c.email) + "</span>" +
            (named ? '<span class="mail">' + esc(c.email) + "</span>" : "") +
            (c.unsubscribed_at
              ? '<span class="flag" style="color:#f87171;">unsubscribed</span>'
              : c.bounced
                ? '<span class="flag" style="color:#fbbf24;">bounced</span>'
                : "") +
            '<button class="drop" title="Remove ' + esc(c.email) +
              ' from your list." onclick="shDropContact(' + c.id + ')">' +
              "\u00d7</button>" +
          "</div>";
        }).join("")
      : '<div class="sh-empty">' +
        (cPage.q ? "Nobody on your list matches \u201c" + esc(cPage.q) + "\u201d."
                 : "Nobody yet \u2014 paste some addresses above.") + "</div>";

    var pager = $("contactPager");
    if (!pager) return;
    var last = Math.max(0, Math.ceil(cPage.matched / cPage.limit) - 1);
    var page = Math.floor(cPage.offset / cPage.limit);
    pager.innerHTML = (cPage.matched > cPage.limit)
      ? '<button class="sh-btn ghost small" id="cPrev"' +
        (page <= 0 ? " disabled" : "") + ">\u2190 Back</button>" +
        "<span>Page " + (page + 1) + " of " + (last + 1) + "</span>" +
        '<button class="sh-btn ghost small" id="cNext"' +
        (page >= last ? " disabled" : "") + ">Next \u2192</button>"
      : "";
    if ($("cPrev")) $("cPrev").onclick = function () {
      cPage.offset = Math.max(0, cPage.offset - cPage.limit); loadContacts();
    };
    if ($("cNext")) $("cNext").onclick = function () {
      cPage.offset = cPage.offset + cPage.limit; loadContacts();
    };
  }

  // Debounced: one request per pause in typing, not one per keystroke.
  // A new search always returns to the first page -- staying on page 4 of
  // a result set that now has one page shows an empty list and looks
  // broken.
  var cSearchTimer = null;
  if ($("contactSearch")) {
    $("contactSearch").addEventListener("input", function () {
      var v = this.value;
      clearTimeout(cSearchTimer);
      cSearchTimer = setTimeout(function () {
        cPage.q = v.trim();
        cPage.offset = 0;
        loadContacts();
      }, 220);
    });
  }

  $("importBtn").addEventListener("click", async function () {
    var btn = this, msg = $("importMsg");
    btn.disabled = true;
    try {
      var body = { contacts: $("pasteBox").value };
      if (ART) body.artist_id = ART;
      var out = await window.apiPostSafe("/api/artist/contacts", body);
      var bits = [out.added + " added"];
      if (out.updated) bits.push(out.updated + " updated");
      if (out.skipped && out.skipped.length) bits.push(out.skipped.length + " skipped");
      if (out.over_cap) bits.push(out.over_cap + " over the limit");
      say(msg, bits.join(", ") + ".", true);
      $("pasteBox").value = "";
      await loadContacts();
    } catch (e) {
      say(msg, e.message, false);
    }
    btn.disabled = false;
  });

  window.shDropContact = async function (id) {
    try { await window.apiDeleteSafe("/api/artist/contacts/" + id + aq(true)); }
    catch (e) { window.showErrorModal("Could Not Remove", e.message); }
    loadContacts();
  };

  /* When the URL named the act there is nothing to wait for, so the list
     paints without blocking on /api/me. When it did not, wireHeader has
     to answer first -- loading on the guess and then again on the answer
     would show one act's list and replace it with another's. */
  if (ART) startLoads();
})();
