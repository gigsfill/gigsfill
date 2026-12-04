/* Showcase actions shared by the artist's calendar and the Showcases page.
 *
 * WHY THIS FILE EXISTS
 *     "Email A Venue" and "We Got A Venue" are reachable from two places:
 *     the gig modal on artist-book-gigs.html, which is where an artist
 *     naturally looks, and the cards on artist-showcases.html. They were
 *     written twice, and they drifted -- one dialog had the address
 *     optional while the other required it, and one wrote the
 *     announcement for the artist while the other left an empty box. The
 *     two pages do not share a module system, so this is a plain script
 *     hanging one object off window, loaded by both.
 *
 * WHAT A CALLER HAS TO PROVIDE
 *     showStyledModal / showSuccessModal / showErrorModal (gf-modals.js),
 *     apiGetSafe / apiPostSafe (api-globals.js), and -- for the state
 *     dropdown and the city autocomplete -- us-states.js and whatever
 *     defines window.initCityAutocomplete. Both are optional: without
 *     US_STATES the dropdown is just "State", and without the
 *     autocomplete the city is plain text.
 */
(function () {
  "use strict";

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function $(id) { return document.getElementById(id); }
  function val(id) { return (($(id) || {}).value || "").trim(); }

  function prettyDate(iso) {
    if (!iso) return "";
    var p = String(iso).slice(0, 10).split("-");
    if (p.length !== 3) return String(iso);
    var d = new Date(+p[0], +p[1] - 1, +p[2]);
    return isNaN(d) ? String(iso) : d.toLocaleDateString(undefined,
      { weekday: "long", month: "long", day: "numeric", year: "numeric" });
  }

  function time12(hhmm) {
    var m = /^(\d{1,2}):(\d{2})/.exec(String(hhmm || ""));
    if (!m) return "";
    var h = +m[1], ap = h >= 12 ? "PM" : "AM";
    return (h % 12 || 12) + ":" + m[2] + " " + ap;
  }

  /* Field chrome, declared once. Injected with each modal body rather than
     added to every page's stylesheet: it belongs to these two dialogs. */
  var CSS = [
    ".gfsc-f { margin-bottom: 11px; }",
    ".gfsc-f > label { display:block; font-size:0.72rem; font-weight:600;",
    "  letter-spacing:0.02em; color:#94a3b8; margin-bottom:5px; }",
    ".gfsc-f input, .gfsc-f select, .gfsc-f textarea {",
    "  width:100%; box-sizing:border-box; padding:9px 11px; border-radius:7px;",
    "  background:#0f1219; color:#f1f5f9; font-size:0.88rem; font-family:inherit;",
    "  border:1px solid rgba(255,255,255,0.14); }",
    ".gfsc-f input:focus, .gfsc-f select:focus, .gfsc-f textarea:focus {",
    "  outline:none; border-color:rgba(139,92,246,0.65); }",
    /* Tall enough that the whole written-for-you draft is on screen when
       the dialog opens. An artist who has to scroll a box to find out
       what GigsFill is about to send in their name will not read it, and
       the one thing they must do here is read it. `.tall` is the pitch,
       which runs four paragraphs. */
    ".gfsc-f textarea { min-height:140px; line-height:1.55; resize:vertical; }",
    ".gfsc-f textarea.tall { min-height:240px; }",
    ".gfsc-sig { margin-top:10px; padding:9px 11px; border-radius:8px;",
    "  background:rgba(255,255,255,0.04); border:1px solid rgba(255,255,255,0.09);",
    "  font-size:0.78rem; color:#cbd5e1; }",
    ".gfsc-sig strong { color:#f1f5f9; }",
    /* Subject as a line of text with a change link, not a form field. It
       is right nineteen times in twenty and asking for it every time is
       what made this dialog feel like work. */
    ".gfsc-subject { display:flex; gap:10px; align-items:baseline;",
    "  margin-bottom:11px; font-size:0.82rem; color:#cbd5e1; }",
    ".gfsc-subject > span { flex:1 1 auto; min-width:0; overflow:hidden;",
    "  text-overflow:ellipsis; white-space:nowrap; }",
    ".gfsc-subject strong { color:#94a3b8; font-weight:600; }",
    ".gfsc-subject button { flex:0 0 auto; background:none; border:0;",
    "  padding:0; cursor:pointer; font-size:0.76rem; font-family:inherit;",
    "  color:#a78bfa; text-decoration:underline; }",
    ".gfsc-row { display:flex; gap:9px; }",
    ".gfsc-row .gfsc-city { flex:1 1 auto; min-width:0; }",
    ".gfsc-row .gfsc-state { flex:0 0 86px; }",
    ".gfsc-req { color:#f87171; }",
    ".gfsc-hint { font-size:0.72rem; color:#94a3b8; margin-top:4px; }",
    ".gfsc-err { color:#fca5a5; font-size:0.78rem; min-height:16px; margin-top:4px; }",
    /* Who it goes to. Two choices and a list -- the list is only on
       screen while "choose who" is picked, because an open list of
       everybody is a wall of addresses in a dialog about writing an
       email. */
    ".gfsc-who { display:flex; gap:16px; margin-bottom:9px; font-size:0.82rem; }",
    ".gfsc-who label { display:flex; gap:6px; align-items:center;",
    "  cursor:pointer; color:#cbd5e1; white-space:nowrap; }",
    ".gfsc-who input { accent-color:#8b5cf6; }",
    ".gfsc-pick { border:1px solid rgba(255,255,255,0.12); border-radius:8px;",
    "  background:#0f1219; margin-bottom:11px; }",
    ".gfsc-pick .hd { display:flex; gap:12px; align-items:center;",
    "  padding:7px 10px; border-bottom:1px solid rgba(255,255,255,0.08);",
    "  font-size:0.74rem; color:#94a3b8; }",
    ".gfsc-pick .hd button { background:none; border:0; padding:0; cursor:pointer;",
    "  font-family:inherit; font-size:0.74rem; color:#a78bfa; text-decoration:underline; }",
    ".gfsc-pick .hd .n { margin-left:auto; }",
    /* The empty-list notice. Not .gfsc-err red: an empty list on the
       first send is the normal state of a new act, not a mistake they
       made. */
    ".gfsc-nolist { margin:0 0 12px; padding:10px 12px; border-radius:8px;",
    "  background:rgba(168,85,247,0.10); border:1px solid rgba(168,85,247,0.30);",
    "  font-size:0.84rem; line-height:1.55; color:#e9d5ff; }",
    ".gfsc-nolist strong { color:#f3e8ff; }",
    ".gfsc-nolist a { color:#f0abfc; }",
    ".gfsc-add { margin:-4px 0 12px; }",
    ".gfsc-add > button { background:none; border:0; padding:0; cursor:pointer;",
    "  color:#a78bfa; font:inherit; font-size:0.78rem; text-decoration:underline; }",
    ".gfsc-add .body { margin-top:8px; }",
    ".gfsc-add textarea { min-height:64px !important; }",
    ".gfsc-add .row { display:flex; gap:9px; align-items:center; margin-top:7px; }",
    ".gfsc-add .row button { padding:6px 13px; border-radius:6px; cursor:pointer;",
    "  background:rgba(139,92,246,0.18); border:1px solid rgba(139,92,246,0.5);",
    "  color:#ddd6fe; font:inherit; font-size:0.78rem; font-weight:600; }",
    ".gfsc-add .row button:disabled { opacity:0.6; cursor:default; }",
    ".gfsc-add .msg { font-size:0.75rem; color:#94a3b8; }",
    ".gfsc-add .msg.ok { color:#6ee7b7; }",
    ".gfsc-add .msg.bad { color:#fca5a5; }",
    ".gfsc-pick .rows { max-height:190px; overflow:auto; padding:4px; }",
    ".gfsc-pick .rows label { display:flex; gap:8px; align-items:center;",
    "  padding:5px 7px; border-radius:6px; cursor:pointer; font-size:0.82rem;",
    "  color:#e2e8f0; }",
    ".gfsc-pick .rows label:hover { background:rgba(255,255,255,0.05); }",
    ".gfsc-pick .rows .who { flex:1 1 auto; min-width:0; overflow:hidden;",
    "  text-overflow:ellipsis; white-space:nowrap; }",
    ".gfsc-pick .rows .mail { flex:0 0 auto; color:#94a3b8; font-size:0.74rem; }",
    ".gfsc-pick .rows input { accent-color:#8b5cf6; }",
    /* The answer beside each name in the announcement list, and the
       reason beside anyone who cannot be mailed. Shown rather than
       omitted, per the owner's rule on the ask dialog (2026-11-23):
       "That way 'everyone is here' is literally true, and you learn why
       someone can't be asked rather than wondering where they went." */
    ".gfsc-pick .rows .ans { flex:0 0 auto; font-size:0.66rem; font-weight:700;",
    "  letter-spacing:0.04em; text-transform:uppercase; padding:1px 6px;",
    "  border-radius:999px; }",
    ".gfsc-pick .rows .ans.yes { color:#34d399; background:rgba(52,211,153,0.14); }",
    ".gfsc-pick .rows .ans.maybe { color:#fbbf24; background:rgba(251,191,36,0.14); }",
    ".gfsc-pick .rows .ans.no { color:#f87171; background:rgba(248,113,113,0.14); }",
    ".gfsc-pick .rows .ans.none { color:#94a3b8; background:rgba(148,163,184,0.12); }",
    ".gfsc-pick .rows label.off { opacity:0.55; cursor:default; }",
    ".gfsc-pick .rows label.off:hover { background:none; }",
    ".gfsc-pick .rows .why { flex:0 0 auto; color:#fca5a5; font-size:0.7rem; }"
  ].join("\n");

  function style() { return "<style>" + CSS + "</style>"; }

  function field(id, label, placeholder, opts) {
    opts = opts || {};
    // `opts.autocomplete` adds the two slots the venue-name box needs: an
    // absolutely-positioned dropdown and a notice line under the input.
    // Both empty and hidden until something is typed, so a field without
    // the option renders exactly as before.
    return '<div class="gfsc-f"' +
      (opts.autocomplete ? ' style="position:relative;"' : "") +
      '><label>' + label +
      (opts.required ? ' <span class="gfsc-req">*</span>' : "") + "</label>" +
      '<input id="' + id + '" type="' + (opts.type || "text") + '"' +
      (opts.maxlength ? ' maxlength="' + opts.maxlength + '"' : "") +
      ' placeholder="' + esc(placeholder) + '"' +
      ' value="' + esc(opts.value || "") + '"' +
      (opts.autocomplete ? ' autocomplete="off"' : "") + ">" +
      (opts.autocomplete
        ? '<div id="' + id + '-dd" style="display:none;position:absolute;' +
          'left:0;right:0;z-index:30;background:#0f172a;border:1px solid ' +
          'var(--border,rgba(255,255,255,0.14));border-radius:6px;' +
          'margin-top:2px;max-height:190px;overflow-y:auto;"></div>' +
          '<div id="' + id + '-note" style="display:none;margin-top:6px;' +
          'font-size:0.76rem;line-height:1.5;"></div>'
        : "") +
      "</div>";
  }

  function stateOptions(selected) {
    var opts = '<option value="">State</option>';
    if (typeof US_STATES !== "undefined") {
      opts += US_STATES.map(function (x) {
        return '<option value="' + x.code + '"' +
          (x.code === (selected || "") ? " selected" : "") + ">" + x.code + "</option>";
      }).join("");
    }
    return opts;
  }

  /* The error line inside a dialog, with the dialog kept open. Returning
     false from a gf-modals handler is what keeps it open (gf-modals.js:177),
     so everything the artist typed is still there to correct. */
  function fail(errId, message) {
    var el = $(errId);
    if (el) el.textContent = message;
    return false;
  }

  // ── The headcount, and the badge ────────────────────────────────────

  /* YES / MAYBE / NO, and nothing else.
   *
   * "Heads" used to sit beside "said yes" as a fourth figure, and nobody
   * could say what it was without being told. It is the same people plus
   * the friends they said they would bring, so it is folded into YES:
   * somebody who answers "yes, three of us" counts three, which is the
   * number the artist is going to quote to a venue anyway.
   *
   * NO is counted in REPLIES, not heads. The guests someone would have
   * brought are not separately declining, and three people did not say no
   * because one person did.
   *
   * None of this changes headcount_line() in services/venue_pitch.py,
   * which still spells both figures out for the venue email -- that is
   * the one place the distinction earns its keep.
   */
  function counts(tally) {
    var t = tally || {};
    var y = t.yes || {}, m = t.maybe || {}, n = t.no || {};
    return {
      yes: y.heads || 0,
      maybe: m.heads || 0,
      no: n.replies || 0,
      // Kept for anywhere that needs "people, not bodies".
      yesReplies: y.replies || 0
    };
  }

  var TALLY_CSS = [
    ".gfsc-tally { display:flex; gap:10px; flex-wrap:wrap; }",
    /* div OR button: the squares become real buttons as soon as they have
       a showcase to open, and a selector that only matched divs left them
       unsized -- the labels spilled out of 40px boxes. */
    ".gfsc-tally > div, .gfsc-tally > button {",
    "  flex:0 0 auto; min-width:74px; text-align:center; padding:7px 10px;",
    "  border-radius:9px; background:rgba(255,255,255,0.04);",
    "  border:1px solid rgba(255,255,255,0.08); }",
    ".gfsc-tally .n { font-size:1.45rem; font-weight:700; line-height:1.05;",
    "  font-variant-numeric: tabular-nums; }",
    ".gfsc-tally .l { font-size:0.62rem; letter-spacing:0.08em;",
    "  text-transform:uppercase; color:#94a3b8; margin-top:3px; font-weight:600; }",
    ".gfsc-tally .yes .n { color:#34d399; }",
    ".gfsc-tally .maybe .n { color:#fbbf24; }",
    ".gfsc-tally .no .n { color:#94a3b8; }",
    /* The split, when anybody has walked up off the public page. Quiet by
       design: it is a qualification on the number above it, not a fourth
       figure competing with the three squares. */
    ".gfsc-split { margin-top:7px; font-size:0.72rem; color:#94a3b8;",
    "  line-height:1.45; }",
    ".gfsc-split strong { color:#e2e8f0; font-weight:700; }",
    ".gfsc-split-why { color:#64748b; }",
    /* A clickable square has to look clickable. Buttons reset their own
       chrome because a <button> inherits none of the <div> styling the
       hover card's static version gets. */
    ".gfsc-tally.live > button { font-family:inherit; cursor:pointer;",
    "  transition:background 0.14s, border-color 0.14s, transform 0.14s; }",
    ".gfsc-tally.live > button:hover { background:rgba(255,255,255,0.09);",
    "  border-color:rgba(255,255,255,0.3); transform:translateY(-1px); }",
    ".gfsc-tally.live > button:focus-visible { outline:2px solid #a78bfa;",
    "  outline-offset:2px; }",

    /* The replies modal: three tabs carrying the same numbers as the
       squares, so a tab cannot say 6 while the square says 4. */
    ".gfsc-tabs { display:flex; gap:8px; margin-bottom:14px; }",
    ".gfsc-tabs button { flex:1 1 0; min-width:0; padding:9px 6px;",
    "  border-radius:9px; cursor:pointer; font-family:inherit;",
    "  background:rgba(255,255,255,0.04); color:#cbd5e1;",
    "  border:1px solid rgba(255,255,255,0.09); text-align:center; }",
    ".gfsc-tabs button:hover { background:rgba(255,255,255,0.08); }",
    ".gfsc-tabs button.on { background:rgba(255,255,255,0.09);",
    "  border-color:var(--tab); }",
    ".gfsc-tabs .n { display:block; font-size:1.3rem; font-weight:700;",
    "  line-height:1.05; font-variant-numeric:tabular-nums; color:#94a3b8; }",
    ".gfsc-tabs button.on .n { color:var(--tab); }",
    ".gfsc-tabs .l { display:block; font-size:0.62rem; letter-spacing:0.08em;",
    "  text-transform:uppercase; margin-top:3px; font-weight:600; }",
    ".gfsc-replies { max-height:46vh; overflow-y:auto; }",
    ".gfsc-reply { display:flex; gap:10px; align-items:center;",
    "  flex-wrap:wrap; font-size:0.82rem; padding:7px 10px; border-radius:7px;",
    "  background:rgba(255,255,255,0.03); margin-bottom:4px; }",
    ".gfsc-reply .who { flex:1 1 auto; min-width:0; color:#f1f5f9;",
    "  overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }",
    ".gfsc-reply .mail { flex:0 1 auto; min-width:0; color:#94a3b8;",
    "  font-size:0.74rem; overflow:hidden; text-overflow:ellipsis;",
    "  white-space:nowrap; }",
    ".gfsc-reply .guests { flex:0 0 auto; color:#a78bfa; font-weight:700; }",
    ".gfsc-reply .note { flex:1 1 100%; color:#94a3b8; font-size:0.76rem;",
    "  font-style:italic; }",
    ".gfsc-empty { color:#64748b; font-size:0.85rem; padding:14px 2px; }",
    /* The badge. Deliberately loud: a showcase is not a booked gig and
       every surface that shows one has to say so before anything else. */
    ".gfsc-badge {",
    "  display:inline-flex; align-items:center; gap:7px;",
    "  padding:5px 12px; border-radius:999px;",
    "  font-size:0.68rem; font-weight:800; letter-spacing:0.12em;",
    "  text-transform:uppercase; color:#0b0b14;",
    "  background:linear-gradient(135deg,#f0abfc,#a855f7);",
    "  border:1px dashed rgba(255,255,255,0.55); }",
    ".gfsc-badge.confirmed {",
    "  background:linear-gradient(135deg,#6ee7b7,#10b981); border-style:solid; }"
  ].join("\n");

  /* Each number sits centered OVER its word -- the label is what the
     number means, so they belong in one column. */
  function tallyHtml(tally, showcaseId) {
    var c = counts(tally);
    // With an id the squares are real buttons into the replies modal,
    // opening on the answer that was clicked. Without one -- the hover
    // card, which is a tooltip and cannot be clicked -- they are plain
    // divs, so nothing offers a click that does nothing.
    var live = showcaseId != null;
    var cell = function (a, n, label) {
      var inner = '<div class="n">' + n + '</div><div class="l">' + label + "</div>";
      if (!live) return '<div class="' + a + '">' + inner + "</div>";
      // No title=. A square that opens the replies modal explains itself
      // by doing it; a tooltip saying so is one more thing to read.
      return '<button type="button" class="' + a + '" data-sc="' + showcaseId +
        '" data-a="' + a + '">' + inner + "</button>";
    };
    return '<div class="gfsc-tally' + (live ? " live" : "") + '">' +
      cell("yes", c.yes, "Yes") +
      cell("maybe", c.maybe, "Maybe") +
      cell("no", c.no, "No") +
      "</div>" + walkupLine(tally);
  }

  /* Where the heads came from, when any of them walked up.
   *
   * 2026-11-21: the public profile's gig modal takes replies from anyone
   * who finds the page, and those are filed `source='public'` so they can
   * be counted apart. Counting them apart only helps if the artist can SEE
   * the split -- the number is what they carry to a venue, and *"40 from my
   * list, 12 off my page"* is a claim they can defend while *"52"* is not
   * once a stranger can add to it.
   *
   * Absent entirely when nobody has walked up, which is every showcase
   * that predates this. A line reading "0 from the public page" on every
   * one of them would be noise about a thing that has not happened.
   */
  function walkupLine(tally) {
    var by = (tally || {}).by_source || {};
    var pub = by.public || {};
    var list = by.list || {};
    var pubHeads = ((pub.yes || {}).heads || 0);
    var pubReplies = ((pub.yes || {}).replies || 0);
    if (!pubReplies) return "";
    var listHeads = ((list.yes || {}).heads || 0);
    return '<div class="gfsc-split">' +
      '<strong>' + listHeads + '</strong> from your list &middot; ' +
      '<strong>' + pubHeads + '</strong> from your public page' +
      '<span class="gfsc-split-why"> &mdash; a venue will ask, so keep ' +
      'the two apart when you quote a number</span>' +
      "</div>";
  }

  /* One delegated listener for every tally square on the page, however
     and whenever it was rendered -- the gig modal builds its own after
     an async fetch, and the Showcases page rebuilds its cards on every
     reload. */
  document.addEventListener("click", function (e) {
    var btn = e.target.closest ? e.target.closest(".gfsc-tally.live button") : null;
    if (!btn) return;
    e.preventDefault();
    showReplies(+btn.getAttribute("data-sc"), btn.getAttribute("data-a"));
  });

  /* "SHOWCASE GIG" until a room is locked in, then "SHOWCASE \u2014
     CONFIRMED". Same words everywhere, so the calendar, the hover card
     and the modal cannot describe the same gig differently. */
  function badgeHtml(showcase) {
    var confirmed = showcase && showcase.status === "confirmed";
    return '<span class="gfsc-badge' + (confirmed ? " confirmed" : "") + '">' +
      (confirmed ? "\u2605 Showcase \u2014 Confirmed" : "\u25C9 Showcase Gig") +
      "</span>";
  }

  // ── Who replied ─────────────────────────────────────────────────────

  /* One modal, three tabs, reached two ways: by clicking a tally square
   * (which opens on that answer) or by "Who Replied" (which opens on
   * Yes). Previously the squares were decoration and the only way to see
   * a name was a separate list that showed all three answers mixed
   * together -- so "who are my six maybes" meant reading past the
   * fourteen yeses.
   *
   * The tab labels carry the same numbers as the squares, from the same
   * counts(), so a tab cannot say 6 while the square says 4.
   */
  var ANSWERS = ["yes", "maybe", "no"];
  var ANSWER_LABEL = { yes: "Yes", maybe: "Maybe", no: "No" };
  var ANSWER_COLOUR = { yes: "#34d399", maybe: "#fbbf24", no: "#94a3b8" };

  function _repliesRows(rsvps, answer) {
    var rows = (rsvps || []).filter(function (r) { return r.answer === answer; });
    if (!rows.length) {
      return '<div class="gfsc-empty">' +
        (answer === "no" ? "Nobody has said no." :
         answer === "maybe" ? "No maybes." : "Nobody has said yes yet.") +
        "</div>";
    }
    return rows.map(function (r) {
      var named = !!(r.name && r.name.trim());
      var guests = (r.party_size || 1) - 1;
      return '<div class="gfsc-reply">' +
        '<span class="who">' + esc(named ? r.name : r.email) + "</span>" +
        (named ? '<span class="mail">' + esc(r.email) + "</span>" : "") +
        (guests > 0
          ? '<span class="guests" title="' + esc(r.name || r.email) +
            " is bringing " + guests + (guests === 1 ? " other person" : " others") +
            '">+' + guests + "</span>"
          : "") +
        (r.note ? '<div class="note">' + esc(r.note) + "</div>" : "") +
        "</div>";
    }).join("");
  }

  /* `answer` is which tab opens. Anything unrecognized falls back to
     "yes" rather than showing an empty modal. */
  async function showReplies(showcaseId, answer) {
    var d;
    try {
      d = await window.apiGetSafe("/api/showcases/" + showcaseId + "/rsvps");
    } catch (e) {
      return window.showErrorModal("Could Not Load", e.message);
    }
    var open = ANSWERS.indexOf(answer) >= 0 ? answer : "yes";
    var c = counts(d.tally);
    var n = { yes: c.yes, maybe: c.maybe, no: c.no };

    window.showStyledModal(
      "Who Replied",
      style() +
      '<div class="gfsc-tabs" id="gfsc-tabs">' +
      ANSWERS.map(function (a) {
        return '<button type="button" data-a="' + a + '"' +
          (a === open ? ' class="on"' : "") + ' style="--tab:' +
          ANSWER_COLOUR[a] + '"><span class="n">' + n[a] + "</span>" +
          '<span class="l">' + ANSWER_LABEL[a] + "</span></button>";
      }).join("") + "</div>" +
      ANSWERS.map(function (a) {
        return '<div class="gfsc-replies" data-pane="' + a + '"' +
          (a === open ? "" : ' style="display:none;"') + ">" +
          _repliesRows(d.rsvps, a) + "</div>";
      }).join("") +
      '<p class="gfsc-hint" style="margin-top:12px;">These people are on ' +
      "your list. They are never shown to a venue unless you show them. " +
      "Yes counts the guests they said they'd bring; No counts people.</p>",
      [{ text: "Close", style: "ghost" }],
      { size: "md", tone: "" }
    );

    var tabs = $("gfsc-tabs");
    if (!tabs) return;
    tabs.addEventListener("click", function (e) {
      var btn = e.target.closest ? e.target.closest("button[data-a]") : null;
      if (!btn) return;
      var a = btn.getAttribute("data-a");
      Array.prototype.forEach.call(tabs.querySelectorAll("button"),
        function (x) { x.classList.toggle("on", x === btn); });
      Array.prototype.forEach.call(
        document.querySelectorAll(".gfsc-replies"),
        function (p) {
          p.style.display = (p.getAttribute("data-pane") === a) ? "" : "none";
        });
    });
  }

  // ── We Got A Venue ──────────────────────────────────────────────────

  /* Mirrors default_confirmation() in backend/services/venue_pitch.py,
     which is what the server writes when the artist clears the box. Built
     here as well because the venue and address it quotes are typed in this
     very dialog, so there is nothing for the server to prefill from yet. */
  function defaultAnnouncement(sc, venue, address) {
    sc = sc || {};
    var when = prettyDate(sc.target_date) ||
               (sc.window_text || "the date we asked you about");
    var a = time12(sc.start_time), b = time12(sc.end_time);
    var times = (a && b) ? (a + " – " + b) : (a || "");
    var where = [address, sc.city, sc.state].filter(Boolean).join(", ");
    return "Great news! We booked a venue, so the gig on " + when +
      (times ? ", " + times : "") +
      ", is happening at " + (venue || "the venue") +
      (where ? ", " + where : "") + ".\n\n" +
      "Let us know below if you can still make it — even if you already " +
      "told us, it helps to know for sure now there's a room and a time.";
  }

  /* ── who hears about it ────────────────────────────
   *
   * 2026-11-24, the owner: *"we got a venu button, who does this message
   * go out to? we need to be clear, i think we should list all the
   * people that responded and will receive this message...but, at the
   * same time, the artist is announcing a gig, so wouldnt they want
   * everyone to be told? so we should have the option for them to choose
   * everyone on the list not just yes and maybe reaponses"*
   *
   * Both halves. The pool is a choice -- the repliers, or the whole list
   * -- and underneath it every person is named, with their answer, all
   * ticked and untickable one by one. The shape is the one the owner
   * settled on the ask dialog and the blast picker, so this is the third
   * place the same control appears rather than a third design.
   */
  var ANN = { data: null, audience: "replied" };

  function annPool() {
    var d = ANN.data || {};
    return (d[ANN.audience] || {}).people || [];
  }

  function annRows() {
    var ANSWERS = { yes: "yes", maybe: "maybe", no: "said no" };
    return annPool().map(function (p) {
      var cls = p.answer === "yes" ? "yes" : p.answer === "maybe" ? "maybe"
              : p.answer === "no" ? "no" : "none";
      var named = !!(p.name && String(p.name).trim());
      return '<label' + (p.blocked ? ' class="off"' : "") + ">" +
        '<input type="checkbox" class="gfsc-ann-cb" value="' + esc(p.email) + '"' +
        (p.blocked ? " disabled" : " checked") + ">" +
        '<span class="who">' + esc(named ? p.name : p.email) + "</span>" +
        (named ? '<span class="mail">' + esc(p.email) + "</span>" : "") +
        (p.blocked
          ? '<span class="why">' + esc(p.blocked) + "</span>"
          : '<span class="ans ' + cls + '">' +
            esc(ANSWERS[p.answer] || "no reply") + "</span>") +
        "</label>";
    }).join("");
  }

  /* The two pools, each with the number it would actually mail. The
     counts arrive from the server alongside the rows, so the label and
     the list under it cannot disagree. */
  function annHtml() {
    var d = ANN.data || {};
    var r = d.replied || { count: 0 }, e = d.everyone || { count: 0 };
    return '<div class="gfsc-who">' +
        '<label><input type="radio" name="gfsc-ann" value="replied"' +
        (ANN.audience === "replied" ? " checked" : "") +
        "> Said yes or maybe (" + (r.count || 0) + ")</label>" +
        '<label><input type="radio" name="gfsc-ann" value="everyone"' +
        (ANN.audience === "everyone" ? " checked" : "") +
        "> Everyone on my list (" + (e.count || 0) + ")</label>" +
      "</div>" +
      '<div class="gfsc-pick">' +
        '<div class="hd"><button type="button" id="gfsc-ann-all">Select All</button>' +
        '<button type="button" id="gfsc-ann-none">Clear</button>' +
        '<span class="n" id="gfsc-ann-n"></span></div>' +
        '<div class="rows" id="gfsc-ann-rows">' + annRows() + "</div>" +
      "</div>" +
      '<div class="gfsc-hint" style="margin:-5px 0 13px;">' +
      (ANN.audience === "everyone"
        ? "Everybody you have an address for, whatever they answered " +
          "\u2014 it is an announcement, not another ask."
        : "The people who put their hand up. Switch to " +
          "<strong>Everyone on my list</strong> to tell the rest too.") +
      " Anyone who unsubscribed or bounced is listed here and cannot be " +
      "ticked.</div>";
  }

  function annTicked() {
    return Array.prototype.map.call(
      document.querySelectorAll(".gfsc-ann-cb:checked"),
      function (b) { return b.value; });
  }

  function annWire(redrawAll) {
    var count = function () {
      var n = annTicked().length;
      var all = document.querySelectorAll(".gfsc-ann-cb:not(:disabled)").length;
      var lbl = $("gfsc-ann-n");
      if (lbl) lbl.textContent = n + " of " + all + " selected";
      var btn = document.getElementById("gfsc-ann-send");
      if (btn) {
        btn.textContent = n ? "Confirm & Tell " + n : "Confirm & Tell Nobody";
        /* Never disabled: the venue is locked in whether or not anybody
           is told, so an artist who unticks everyone has made a choice
           the button should let them make. The label says what will
           happen instead of refusing. */
        btn.disabled = false;
      }
    };
    var rows = $("gfsc-ann-rows");
    if (rows) rows.addEventListener("change", count);
    var set = function (on) {
      Array.prototype.forEach.call(
        document.querySelectorAll(".gfsc-ann-cb:not(:disabled)"),
        function (b) { b.checked = on; });
      count();
    };
    var a = $("gfsc-ann-all"), n = $("gfsc-ann-none");
    if (a) a.addEventListener("click", function () { set(true); });
    if (n) n.addEventListener("click", function () { set(false); });
    Array.prototype.forEach.call(
      document.querySelectorAll('input[name="gfsc-ann"]'), function (r) {
        r.addEventListener("change", function () {
          if (!r.checked) return;
          ANN.audience = r.value;
          redrawAll();
        });
      });
    count();
  }

  async function lockIn(showcaseId, showcase, onDone) {
    var sc = showcase || {};

    ANN.audience = "replied";
    ANN.data = null;
    try {
      ANN.data = await window.apiGetSafe(
        "/api/showcases/" + showcaseId + "/announce-preview");
    } catch (e) {
      /* The venue still has to be lockable in. Without the roster the
         dialog sends no `emails` and the server mails its own default
         pool, which is exactly what this did before the roster existed. */
      ANN.data = null;
    }

    window.showStyledModal(
      "We Got A Venue",
      style() +
      /* The headcount stays at the top. Rebuilding this dialog around the
         roster dropped it, and `test_both_outgoing_dialogs_show_the_headcount`
         caught it: these are the numbers the artist is about to quote to a
         room or mail, and they should see them before either. */
      (sc.tally ? tallyHtml(sc.tally) + '<div style="height:12px;"></div>' : "") +
      '<p style="margin:0 0 12px;font-size:0.9rem;line-height:1.6;">' +
      "This turns the showcase into a real gig. The people you tick below " +
      "get an email with the venue, the address, the date and the time " +
      "\u2014 and the same yes / maybe / no buttons, so you find out who " +
      "is still in now that there is somewhere to go.</p>" +
      '<div id="gfsc-annwrap">' + (ANN.data ? annHtml() : "") + "</div>" +

      field("gfsc-venue", "Venue Name", "The Mint",
            { required: true, maxlength: 160 }) +
      field("gfsc-address", "Address", "6010 W Pico Blvd",
            { required: true, maxlength: 300 }) +

      '<div class="gfsc-f"><label>City / State</label><div class="gfsc-row">' +
      '<input id="gfsc-city" class="gfsc-city" type="text" maxlength="120" ' +
      'autocomplete="off" placeholder="e.g. Nashville" value="' +
      esc(sc.city || "") + '">' +
      '<select id="gfsc-state" class="gfsc-state">' +
      stateOptions(sc.state) + "</select></div></div>" +

      '<div class="gfsc-f"><label>Anything To Add?</label>' +
      '<textarea id="gfsc-message" class="tall"></textarea>' +
      '<div class="gfsc-hint">Written for you from the venue and address ' +
      "above. Change any of it — once you type here we stop rewriting " +
      "it.</div></div>" +

      '<div class="gfsc-err" id="gfsc-err"></div>',
      [
        { text: "Cancel", style: "ghost" },
        { text: "Confirm & Tell Everyone", style: "primary",
          id: "gfsc-ann-send", onClick: async function () {
            if (!val("gfsc-venue")) {
              return fail("gfsc-err", "Which venue? Your people need a name.");
            }
            if (!val("gfsc-address")) {
              return fail("gfsc-err", 'We need the address — "at The Mint" ' +
                          'is not an answer to "where do I go on Friday".');
            }
            fail("gfsc-err", "");
            try {
              var out = await window.apiPostSafe(
                "/api/showcases/" + showcaseId + "/announce-venue", {
                  venue_name: val("gfsc-venue"),
                  address: val("gfsc-address"),
                  city: val("gfsc-city"),
                  state: val("gfsc-state"),
                  message: ($("gfsc-message") || {}).value || "",
                  audience: ANN.audience,
                  /* Only when the roster loaded. Sending [] because the
                     fetch failed would tell nobody while looking like it
                     worked; omitting it lets the server mail its own
                     pool, which is what this did before the roster. */
                  emails: ANN.data ? annTicked() : undefined
                });
              if (window.closeAllModals) window.closeAllModals();
              window.showSuccessModal("Locked In",
                out.venue_name + " is on the gig, and " + out.notified + " of " +
                out.recipients + " were told." +
                (out.failed ? " " + out.failed + " didn't go through." : ""));
              if (typeof onDone === "function") onDone(out);
            } catch (e) {
              return fail("gfsc-err", e.message || "Not confirmed.");
            }
          } }
      ],
      // tone:"" forces the neutral purple. Left to infer, gf-modals scans
      // the title and then the BODY for negative keywords, and the body it
      // gets is this module's own <style> block -- "display:block" matches,
      // so a routine form came up in the red error livery.
      { size: "md", tone: "" }
    );

    /* The roster, redrawn in place when the pool changes. The venue,
       address and half-written message are untouched: they live in other
       nodes, and re-rendering the whole dialog would lose them. */
    var redrawAnn = function () {
      var wrap = $("gfsc-annwrap");
      if (!wrap || !ANN.data) return;
      wrap.innerHTML = annHtml();
      annWire(redrawAnn);
    };
    if (ANN.data) annWire(redrawAnn);

    /* Keep rewriting the announcement until the artist types in it.
       A flag, not a value comparison: someone who deletes a word has
       edited it even if what is left still looks generated. */
    var edited = false;
    var msg = $("gfsc-message");
    var redraw = function () {
      if (edited || !msg) return;
      msg.value = defaultAnnouncement(sc, val("gfsc-venue"), val("gfsc-address"));
    };
    if (msg) msg.addEventListener("input", function () { edited = true; });
    ["gfsc-venue", "gfsc-address", "gfsc-city"].forEach(function (id) {
      var el = $(id);
      if (!el) return;
      el.addEventListener("input", redraw);
      // Clear the complaint as soon as they start answering it. Leaving it
      // up until the next submit reads as "still wrong".
      el.addEventListener("input", function () { fail("gfsc-err", ""); });
    });
    if ($("gfsc-state")) $("gfsc-state").addEventListener("change", redraw);
    /* Non-blocking, for the same reason the gig modal's is: the city list
       has real gaps and a blocking validator traps the artist in the field. */
    if (window.initCityAutocomplete) {
      window.initCityAutocomplete({
        inputId: "gfsc-city", stateId: "gfsc-state", validate: false
      });
    }
    redraw();
    if ($("gfsc-venue")) $("gfsc-venue").focus();
  }

  // ── Email A Venue ───────────────────────────────────────────────────

  /* Mirrors default_message() in services/venue_pitch.py. Built here too
     because the venue and the booker's name it weaves in are typed in
     this very dialog, so there is nothing for the server to prefill from
     at the time it builds the draft.

     When neither is filled in this is an honest cold email. The point of
     interpolating at all is that "Hi , we'd like to play " is a mistake
     the artist has to notice and clean up, so the blanks are DROPPED
     rather than left empty. */
  function defaultPitch(artistName, sc, venueName, contactName) {
    sc = sc || {};
    var when = prettyDate(sc.target_date) ||
               (sc.window_text || "a date that suits you");
    var a = time12(sc.start_time), b = time12(sc.end_time);
    var times = (a && b) ? (a + " \u2013 " + b) : (a || "");
    var town = (sc.city || "").trim();
    var venue = (venueName || "").trim();
    var first = (contactName || "").trim().split(" ")[0];

    var opener = first ? ("Hi " + first + ", we're " + artistName)
                       : ("We're " + artistName);
    var where = venue ? (" at " + venue) : (town ? (" in " + town) : "");
    return opener + " and we'd like to play" + where + " " + when +
      (times ? ", " + times : "") + ".\n\n" +
      "We've already asked our own mailing list who would come, and the " +
      "replies are below. Everyone who said yes gave their name and email " +
      "\u2014 they're our people, not a guess.\n\n" +
      "If the night works for you, tell us what you need and we'll sort " +
      "out the details.";
  }

  /* What the booker will see at the bottom of the mail. Shown in the
     dialog because a stale phone number is worth catching BEFORE it goes
     out, and because "where did my number come from?" is otherwise a
     mystery. */
  function signatureHtml(artistName, contact) {
    contact = contact || {};
    var bits = [];
    if (contact.name) bits.push(esc(contact.name));
    if (contact.phone) bits.push(esc(contact.phone));
    if (contact.email) bits.push(esc(contact.email));
    if (!bits.length && contact.fallback) bits.push(esc(contact.fallback));
    return '<div class="gfsc-sig"><strong>Signed off as</strong> ' +
      esc(artistName) + (bits.length ? " \u2014 " + bits.join(" \u00b7 ") : "") +
      '<div class="gfsc-hint" style="margin-top:3px;">' +
      (bits.length
        ? "Goes in the email so the booker can ring you without an account. " +
          "Change it on your profile."
        : "Your profile has no phone or email on it \u2014 the booker will " +
          "only be able to reply to this message.") +
      "</div></div>";
  }

  async function pitchVenue(showcaseId, onDone) {
    var d;
    try {
      d = await window.apiGetSafe("/api/showcases/" + showcaseId + "/venue-pitch");
    } catch (e) {
      return window.showErrorModal("Could Not Load", e.message);
    }

    var already = (d.already || []).filter(function (x) { return x.sent; })
      .map(function (x) { return esc(x.venue_name || x.venue_email); }).join(", ");
    var artistName = d.artist_name || "Your band";

    window.showStyledModal(
      "Email A Venue",
      style() +
      // The numbers themselves, not only the sentence about them: the
      // artist is about to quote these to a room and should see them.
      tallyHtml(d.tally) +
      '<div style="background:rgba(139,92,246,0.10);border-left:3px solid #8b5cf6;' +
      'border-radius:0 7px 7px 0;padding:10px 13px;margin:12px 0;color:#c4b5fd;' +
      'font-size:0.8rem;line-height:1.6;">' + d.headcount_line +
      '<div style="color:#94a3b8;font-size:0.72rem;margin-top:5px;">Goes in the ' +
      "email exactly like that \u2014 replies, not ticket sales.</div></div>" +
      (already
        ? '<div style="font-size:0.75rem;color:#fbbf24;margin-bottom:10px;">' +
          "Already asked: " + already + "</div>"
        : "") +
      field("gfsc-vemail", "Venue Booking Email", "booking@thevenue.com",
            { required: true, type: "email" }) +
      field("gfsc-vname", "Venue Name", "The Mint", { autocomplete: true }) +
      field("gfsc-vcontact", "Who You Are Writing To", "Dana") +
      '<div class="gfsc-f"><label>Your Message</label>' +
      '<textarea id="gfsc-vmessage" class="tall">' + esc(d.message) +
      "</textarea>" +
      '<div class="gfsc-hint">Written for you. Fill in the venue or the ' +
      "booker's name above and it rewrites itself \u2014 leave them blank " +
      "and it stays a straight cold email. Type here and we stop.</div></div>" +
      signatureHtml(artistName, d.contact) +
      '<p class="gfsc-hint" style="margin:8px 0 0;">Sent from GigsFill with ' +
      "your name on it; replies come straight to you. " +
      esc(d.sent_today) + " of " + esc(d.daily_limit) + " sent today.</p>" +
      '<div class="gfsc-err" id="gfsc-err"></div>',
      [
        { text: "Cancel", style: "ghost" },
        { text: "Send", style: "primary", onClick: async function () {
            // Two paths, one button, decided by whether the name box
            // matched one of OUR venues. 2026-12-01, the owner: *"if venue
            // is member of gigsfill it asks them for a gig, but non member
            // venue does what we currently do"*. The note under the name
            // box says which is about to happen, because a button that
            // means two things with no visible difference is worse than
            // either of them.
            var member = _matchedMemberVenue;
            if (!member && val("gfsc-vemail").indexOf("@") < 1) {
              return fail("gfsc-err", "We need the booker's email address.");
            }
            fail("gfsc-err", "");
            try {
              var out;
              if (member) {
                out = await window.apiPostSafe(
                  "/api/showcases/" + showcaseId + "/venue-ask", {
                    venue_id: member.id,
                    message: ($("gfsc-vmessage") || {}).value || ""
                  });
              } else {
                out = await window.apiPostSafe(
                  "/api/showcases/" + showcaseId + "/venue-pitch", {
                    venue_email: val("gfsc-vemail"),
                    venue_name: val("gfsc-vname"),
                    contact_name: val("gfsc-vcontact"),
                    message: ($("gfsc-vmessage") || {}).value || ""
                  });
              }
              if (window.closeAllModals) window.closeAllModals();
              if (member) {
                window.showSuccessModal("Asked",
                  (out.venue_name || "They") + " have it in their GigsFill "
                  + "Activity Center with an Approve button. You'll hear "
                  + "the moment they answer.");
              } else {
                window.showSuccessModal("Sent",
                  "Your pitch went to " + out.venue_email + ". Replies come to you.");
              }
              if (typeof onDone === "function") onDone(out);
            } catch (e) {
              return fail("gfsc-err", e.message || "Not sent.");
            }
          } }
      ],
      { size: "md", tone: "" }          // see the note in lockIn()
    );

    // Same contract as the announcement box: rewrite until they type.
    var edited = false;
    var msg = $("gfsc-vmessage");
    var redraw = function () {
      if (edited || !msg) return;
      msg.value = defaultPitch(artistName, d.showcase,
                               val("gfsc-vname"), val("gfsc-vcontact"));
    };
    if (msg) msg.addEventListener("input", function () { edited = true; });
    ["gfsc-vname", "gfsc-vcontact"].forEach(function (id) {
      var el = $(id);
      if (!el) return;
      el.addEventListener("input", redraw);
    });
    var em = $("gfsc-vemail");
    if (em) {
      em.addEventListener("input", function () { fail("gfsc-err", ""); });
      em.focus();
    }
    // Cleared on every open: the dialog is rebuilt but this is module
    // level, and inheriting a stale match would send the previous
    // venue's ask to a freshly typed stranger.
    _matchedMemberVenue = null;
    wireVenueNameLookup("gfsc-vname", redraw);
  }

  /* ── The venue-name box, against our own venues ──────────────────────
   *
   * 2026-12-01, the owner: *"when the artist starts typing a venue name,
   * we need to auto fill venue names based on our database if it exists.
   * Hopefully the artist doesn't send this email out unless the venue has
   * signed up. Maybe we can have a check for this so the button is not
   * active until the venue actually signs up"*.
   *
   * The suggestions, yes. The gate, deliberately NOT: `venue_pitch.py`
   * opens by explaining that this email exists FOR venues that have never
   * heard of GigsFill -- *"a venue that has never heard of the platform
   * will not sign up to read a message"* -- so a send blocked until the
   * venue joins would switch the feature off for every venue it was
   * written for. What the instinct is really about is the awkward case it
   * points at: cold-pitching a room that is ALREADY a member. So a match
   * warns and offers the in-platform route, and Send stays live, because
   * a name can legitimately belong to a different room in another town.
   *
   * `/api/venues/public?q=` is the right source and not a new one: it is
   * already the artist-facing search (the external-gig venue box uses
   * it), it is rate-limited, it hides demo venues from everybody but
   * their own people, and it returns a name and a town and nothing else.
   * The booker's email and contact name are NOT filled in from it -- an
   * artist must not be handed a venue person's address, which is the one
   * leak `venues.booking_contact` exists to have closed. The artist still
   * types the address they already have.
   */
  var _venueLookupCache = {};

  /* The GigsFill venue the name box currently matches, or null. Read by the
     pitch dialog's Send handler to choose its path: a member venue is ASKED
     in-platform, a stranger is emailed. 2026-12-01, the owner: *"if venue is
     member of gigsfill it asks them for a gig, but non member venue does
     what we currently do, sends them an email asks them to signup etc"*.
     Module-level rather than per-dialog because the dialog is rebuilt on
     every open and this is cleared with it. */
  var _matchedMemberVenue = null;

  async function _lookupVenues(q) {
    var key = q.toLowerCase();
    if (_venueLookupCache[key]) return _venueLookupCache[key];
    var rows = [];
    try {
      var r = await fetch("/api/venues/public?q=" + encodeURIComponent(q),
                          { credentials: "include" });
      if (r.ok) rows = await r.json();
    } catch (e) { rows = []; }
    if (!Array.isArray(rows)) rows = [];
    _venueLookupCache[key] = rows;
    return rows;
  }

  function wireVenueNameLookup(inputId, onPick) {
    var input = $(inputId);
    var dd = $(inputId + "-dd");
    var note = $(inputId + "-note");
    if (!input || !dd || !note) return;

    var rows = [];
    var timer = null;

    function hideDd() { dd.style.display = "none"; dd.innerHTML = ""; }

    function showNoteFor(v) {
      // This room is already here, so the cold pitch is the wrong tool --
      // and since 2026-12-01 the dialog switches path rather than merely
      // warning. The note says WHICH path, because "Send" meaning two
      // different things with no visible difference is worse than either.
      _matchedMemberVenue = v;
      var loc = [v.city, v.state].filter(Boolean).join(", ");
      note.style.display = "";
      note.style.color = "#6ee7b7";
      note.innerHTML =
        "\u2713 <strong>" + esc(v.venue_name || "That venue") +
        "</strong>" + (loc ? " (" + esc(loc) + ")" : "") +
        " is on GigsFill. This will go to them <strong>inside " +
        "GigsFill</strong> \u2014 their whole team sees it with an " +
        "Approve button, so no email address is needed " +
        '(<a href="/venues/' + encodeURIComponent(v.id) +
        '" target="_blank" style="color:var(--cyan);">open their page</a>). ' +
        "Clear the name to send a cold email instead.";
      syncSendMode();
    }

    function clearNote() {
      _matchedMemberVenue = null;
      note.style.display = "none";
      note.innerHTML = "";
      syncSendMode();
    }

    /* The email box is required for a cold pitch and pointless for a
       member ask, so it says which it is. Not disabled: an artist who
       typed an address and then matched a member should not watch their
       typing go grey, and the handler ignores it either way. */
    function syncSendMode() {
      var em = $("gfsc-vemail");
      if (!em) return;
      var wrap = em.parentNode;
      var lbl = wrap && wrap.querySelector("label");
      var member = !!_matchedMemberVenue;
      em.placeholder = member
        ? "not needed \u2014 sending inside GigsFill"
        : "booking@thevenue.com";
      if (lbl) {
        lbl.innerHTML = member
          ? 'Venue Booking Email <span style="font-weight:400;color:var(--text-muted);">(not needed)</span>'
          : 'Venue Booking Email <span class="gfsc-req">*</span>';
      }
      em.style.opacity = member ? "0.55" : "";
    }

    function exactMatch(typed) {
      var t = (typed || "").trim().toLowerCase();
      if (!t) return null;
      for (var i = 0; i < rows.length; i++) {
        if (String(rows[i].venue_name || "").trim().toLowerCase() === t) {
          return rows[i];
        }
      }
      return null;
    }

    function render() {
      if (!rows.length) { hideDd(); return; }
      dd.innerHTML = rows.slice(0, 8).map(function (v, i) {
        var loc = [v.city, v.state].filter(Boolean).join(", ");
        return '<div data-i="' + i + '" style="padding:7px 10px;cursor:pointer;' +
          'font-size:0.82rem;">' +
          '<span style="color:var(--cyan);font-weight:700;">' +
          esc(v.venue_name || "") + "</span>" +
          (loc ? ' <span style="color:var(--text-muted);font-size:0.76rem;">(' +
                 esc(loc) + ")</span>" : "") +
          "<span style=\"color:#fbbf24;font-size:0.7rem;margin-left:6px;\">" +
          "on GigsFill</span></div>";
      }).join("");
      dd.style.display = "block";
    }

    dd.addEventListener("mousedown", function (ev) {
      var cell = ev.target.closest("[data-i]");
      if (!cell) return;
      ev.preventDefault();
      var v = rows[parseInt(cell.getAttribute("data-i"), 10)];
      if (!v) return;
      input.value = v.venue_name || "";
      hideDd();
      showNoteFor(v);
      // The message rewrites itself off the venue name, same as typing.
      if (typeof onPick === "function") onPick();
    });

    input.addEventListener("input", function () {
      clearNote();
      var q = input.value.trim();
      if (timer) clearTimeout(timer);
      if (q.length < 2) { rows = []; hideDd(); return; }
      timer = setTimeout(async function () {
        rows = await _lookupVenues(q);
        // Only offer the dropdown while the box still holds what we asked
        // about -- a slow answer must not reopen over newer typing.
        if (input.value.trim() !== q) return;
        var hit = exactMatch(q);
        if (hit) { hideDd(); showNoteFor(hit); } else { render(); }
      }, 220);
    });

    input.addEventListener("blur", function () {
      setTimeout(hideDd, 120);
    });
  }

  // Exported so `tests/js/the_pitch_box_knows_our_venues.js` can drive the
  // real lookup against a bare input, rather than opening the whole pitch
  // dialog (which needs a showcase, a tally and a signature to render).
  window.gfShowcaseWireVenueLookup = wireVenueNameLookup;

  // ── Email My List ───────────────────────────────────────────────────

  /* The same ask the artist already wrote, ready to send again.
   *
   * They wrote it once, on the calendar, when they made the showcase.
   * Opening this and finding an empty box -- or a form asking for a
   * subject line -- is being asked to write it a second time, which is
   * how a feature stops being used. So:
   *
   *   - the message is prefilled with what went out last time, falling
   *     back to the pitch they typed at creation;
   *   - the subject is one line of text with the real default in it, and
   *     a "change" link for the once in twenty times anyone wants to.
   *
   * Shared, because this is reachable from the Showcases page and the
   * creation flow quotes the same words.
   */
  /* Who it goes to.
   *
   * Everyone is the default and the common case. "Choose who" exists for
   * the second and third send -- ask the ones who have not answered, ask
   * the people in that town -- and when it is used, the choice is
   * remembered: the next time this dialog opens for the same showcase,
   * the same people are already ticked (see _last_recipient_ids on the
   * server, which drops anyone who has unsubscribed since).
   */
  function pickerHtml(people, chosen) {
    var all = !chosen;
    var rows = people.map(function (p) {
      var named = !!(p.name && String(p.name).trim());
      return '<label><input type="checkbox" class="gfsc-cb" value="' + p.id + '"' +
        (all || chosen.indexOf(p.id) >= 0 ? " checked" : "") + ">" +
        '<span class="who">' + esc(named ? p.name : p.email) + "</span>" +
        (named ? '<span class="mail">' + esc(p.email) + "</span>" : "") +
        "</label>";
    }).join("");
    return '<div class="gfsc-who">' +
        '<label><input type="radio" name="gfsc-who" value="all"' +
        (all ? " checked" : "") + '> Everyone (' + people.length + ")</label>" +
        '<label><input type="radio" name="gfsc-who" value="some"' +
        (all ? "" : " checked") + "> Choose Who</label>" +
      "</div>" +
      '<div class="gfsc-pick" id="gfsc-pick"' + (all ? ' style="display:none;"' : "") + ">" +
        '<div class="hd"><button type="button" id="gfsc-pick-all">Select All</button>' +
        '<button type="button" id="gfsc-pick-none">Clear</button>' +
        '<span class="n" id="gfsc-pick-n"></span></div>' +
        '<div class="rows">' + rows + "</div>" +
      "</div>";
  }

  /* The ids to send, or null for everyone. Null and "every box happens to
     be ticked" are different answers: null means the server mails whoever
     is mailable at send time. */
  function pickedIds() {
    var mode = document.querySelector('input[name="gfsc-who"]:checked');
    if (!mode || mode.value === "all") return null;
    return Array.prototype.map.call(
      document.querySelectorAll(".gfsc-cb:checked"),
      function (b) { return +b.value; });
  }

  function wirePicker() {
    var pick = $("gfsc-pick");
    if (!pick) return;
    var count = function () {
      var n = document.querySelectorAll(".gfsc-cb:checked").length;
      var lbl = $("gfsc-pick-n");
      if (lbl) lbl.textContent = n + " selected";
      var send = document.getElementById("gfsc-sendbtn");
      var ids = pickedIds();
      if (send) {
        send.textContent = "Send To " + (ids ? ids.length : _allCount);
        /* Disabled on an EMPTY LIST only -- never on "they unticked
           everyone", which the send handler already answers in words.
           A dead button means exactly one thing here: there is nobody
           to send to yet. It comes back to life the moment the paste
           box above puts somebody on the list. */
        send.disabled = _allCount === 0;
      }
    };
    Array.prototype.forEach.call(
      document.querySelectorAll('input[name="gfsc-who"]'), function (r) {
        r.addEventListener("change", function () {
          pick.style.display = r.value === "some" && r.checked ? "" : "none";
          count();
        });
      });
    pick.addEventListener("change", count);
    var set = function (on) {
      Array.prototype.forEach.call(document.querySelectorAll(".gfsc-cb"),
        function (b) { b.checked = on; });
      count();
    };
    var a = $("gfsc-pick-all"), n = $("gfsc-pick-none");
    if (a) a.addEventListener("click", function () { set(true); });
    if (n) n.addEventListener("click", function () { set(false); });
    count();
  }

  var _allCount = 0;

  /* "Add people to my list", collapsed until asked for.
   *
   * Collapsed because the common case is sending to the list that is
   * already there, and an open paste box above the message reads as
   * something that must be filled in. */
  /* `startOpen` is for the one case where the collapsed form is wrong:
     a list with nobody on it. Then this box is not an extra -- it is the
     whole dialog -- so it opens expanded, and the toggle's label has to
     start on "hide" or the first click re-opens what is already open. */
  function addHtml(startOpen) {
    return '<div class="gfsc-add">' +
      '<button type="button" id="gfsc-add-open">' +
      (startOpen ? "\u2013 Hide" : "+ Add people to my list") + "</button>" +
      '<div class="body" id="gfsc-add-body"' +
      (startOpen ? "" : ' style="display:none;"') + ">" +
        '<div class="gfsc-f" style="margin-bottom:0;">' +
          '<label>Paste addresses \u2014 commas, spaces, or one per line</label>' +
          '<textarea id="gfsc-add-emails" ' +
            'placeholder="sam@example.com, Jo Blake &lt;jo@example.com&gt;">' +
          '</textarea>' +
        '</div>' +
        '<div class="row">' +
          '<button type="button" id="gfsc-add-save">Add To My List</button>' +
          '<span class="msg" id="gfsc-add-msg"></span>' +
        '</div>' +
        '<div class="gfsc-hint">They are saved to your list straight away, ' +
          'so they are still there if you do not send now \u2014 and they ' +
          'are included in this send.</div>' +
      '</div>' +
    '</div>';
  }

  /* Redraw the picker around a list that just grew.
   *
   * The mode and the ticks are carried across, and the new ids are ticked
   * when the artist is choosing -- see the header of this change. The
   * message and subject are never touched: this runs while they are
   * half-written. */
  function redrawPicker(people, newIds) {
    var wrap = $("gfsc-whowrap");
    if (!wrap) return;
    var mode = document.querySelector('input[name="gfsc-who"]:checked');
    var some = !!(mode && mode.value === "some");
    var chosen = null;
    if (some) {
      var ticked = Array.prototype.map.call(
        document.querySelectorAll(".gfsc-cb:checked"), function (b) { return +b.value; });
      var seen = {};
      chosen = ticked.concat(newIds || []).filter(function (id) {
        if (seen[id]) return false;
        seen[id] = 1;
        return true;
      });
    }
    wrap.innerHTML = pickerHtml(people, chosen);
    wirePicker();
  }

  /* `artistId` comes from blast-preview, which resolved it from the
     showcase row. Passing it is what keeps a pasted address on the list
     the SEND reads: /api/artist/contacts would otherwise guess, and on a
     multi-artist account the guess is the account's first act. */
  function wireAdd(showcaseId, artistId) {
    var open = $("gfsc-add-open");
    if (open) open.addEventListener("click", function () {
      var body = $("gfsc-add-body");
      if (!body) return;
      var shut = body.style.display === "none";
      body.style.display = shut ? "" : "none";
      open.textContent = shut ? "\u2013 Hide" : "+ Add people to my list";
      if (shut && $("gfsc-add-emails")) $("gfsc-add-emails").focus();
    });

    var save = $("gfsc-add-save");
    if (!save) return;
    save.addEventListener("click", async function () {
      var box = $("gfsc-add-emails");
      var msg = $("gfsc-add-msg");
      var blob = box ? (box.value || "").trim() : "";
      var say = function (t, cls) {
        if (!msg) return;
        msg.textContent = t;
        msg.className = "msg" + (cls ? " " + cls : "");
      };
      if (!blob) return say("Paste an address or two first.", "bad");
      save.disabled = true;
      say("Saving\u2026", "");
      try {
        var body = { contacts: blob };
        if (artistId) body.artist_id = artistId;
        var out = await window.apiPostSafe("/api/artist/contacts", body);
        var bits = [];
        if (out.added) bits.push(out.added + " added");
        if (out.updated) bits.push(out.updated + " updated");
        if (out.restored) bits.push(out.restored + " back on");
        if (out.duplicates) bits.push(out.duplicates + " already there");
        if (out.skipped && out.skipped.length) {
          bits.push(out.skipped.length + " not an address");
        }
        if (out.over_cap) bits.push(out.over_cap + " over your limit");
        say(bits.length ? bits.join(", ") + "." : "Nothing new to add.", "ok");
        if (box) box.value = "";
        // Re-read the MAILABLE list, which is where "who can be emailed"
        // is decided -- an unsubscribed address must not reappear in the
        // picker just because it is in the table.
        try {
          var fresh = await window.apiGetSafe(
            "/api/showcases/" + showcaseId + "/blast-preview");
          _allCount = fresh.recipients;
          redrawPicker(fresh.contacts || [], out.ids || []);
          /* The "nobody on your list yet" notice is true only until it
             isn't. Leaving it above a picker that now names three people
             is the dialog contradicting itself, so it is replaced by the
             line the dialog would have opened with. */
          var note = $("gfsc-nolist");
          if (note && fresh.recipients > 0) {
            note.className = "";
            note.setAttribute("style",
              "margin:0 0 11px;font-size:0.9rem;line-height:1.6;");
            note.textContent = "This goes to the people you pick below, " +
              "with a link to your page.";
          }
        } catch (e) {
          say((bits.join(", ") || "Saved") +
              " \u2014 reopen this to see them in the list.", "ok");
        }
      } catch (e) {
        say(e.message || "Could not save those.", "bad");
      }
      save.disabled = false;
    });
  }

  /* Where the list itself is kept, said once.
   *
   * "Add contacts" was the whole of the old refusal, and it never said
   * where. The paste box in this dialog is the quick way; the Showcases
   * page is where the list is actually curated -- searched, paged,
   * people taken off it -- so that is named too, with a link straight to
   * the panel.
   *
   * Except when the artist is already standing on that page: pointing
   * somebody at the page they are on reads as a broken link. The dialog
   * is shared by the calendar's gig modal and the Showcases page itself
   * (see this file's header), so it has to ask.
   */
  function onShowcasesPage() {
    try {
      return String(window.location.pathname || "")
        .indexOf("artist-showcases") !== -1;
    } catch (e) { return false; }
  }

  function noListHtml(pre) {
    var had = +(pre && pre.total_contacts) || 0;
    return '<div class="gfsc-nolist" id="gfsc-nolist">' +
      (had
        /* The list is not empty -- everyone on it is unsubscribed or has
           bounced. Telling that artist "nobody on your list yet" would be
           telling them something they know to be untrue. */
        ? "<strong>Nobody on your list can be emailed.</strong> All " + had +
          " " + (had === 1 ? "address" : "addresses") + " on it " +
          (had === 1 ? "has" : "have") + " either unsubscribed or stopped " +
          "accepting mail. Add somebody below and this send goes to them."
        : "<strong>Nobody on your list yet.</strong> Paste some addresses " +
          "below \u2014 they are saved to your list straight away, and " +
          "this send goes to them.") +
      (onShowcasesPage()
        ? ""
        : ' <a href="/app/artist-showcases.html' +
          (pre && pre.artist_id ? "?artist_id=" + encodeURIComponent(pre.artist_id)
                                : "") +
          '#contactsPanel" ' +
          'target="_blank" rel="noopener">My Email List</a> on your ' +
          "Showcases page is where the whole list lives: search it, add " +
          "to it, take people off it.") +
      "</div>";
  }

  async function emailList(showcaseId, onDone) {
    var pre;
    try {
      pre = await window.apiGetSafe(
        "/api/showcases/" + showcaseId + "/blast-preview");
    } catch (e) {
      return window.showErrorModal("Could Not Check", e.message);
    }
    /* A block that the dialog itself can clear does NOT close the door.
       This is the bug this replaces: an act with nobody on its list --
       every act, before its first send -- pressed "Email My List" and
       got a dialog that said to add contacts and offered no way to, with
       the paste box that does it sitting behind the refusal. A rate
       limit still stops here, because nothing in the dialog fixes one. */
    if (pre.blocked && !pre.blocked_fixable) {
      return window.showErrorModal("Not Right Now", pre.blocked);
    }
    var empty = !!pre.blocked;

    var subject = pre.last_subject || pre.default_subject || "";
    var people = pre.contacts || [];
    _allCount = pre.recipients;
    // null unless a previous send picked particular people, in which case
    // those come back ticked and the dialog opens on "choose who".
    var chosen = pre.last_recipient_ids || null;

    window.showStyledModal(
      "Email My List",
      style() +
      (empty
        ? noListHtml(pre)
        : '<p style="margin:0 0 11px;font-size:0.9rem;line-height:1.6;">' +
          "This goes to the people you pick below, with a link to your " +
          "page.</p>") +
      (empty ? "" : '<div id="gfsc-whowrap">' + pickerHtml(people, chosen) +
                    "</div>") +
      addHtml(empty) +
      /* The picker goes BELOW the paste box while the list is empty, so
         the first thing in the dialog is the thing to do. It is still in
         the document, because adding people redraws it in place. */
      (empty ? '<div id="gfsc-whowrap">' + pickerHtml(people, chosen) +
               "</div>" : "") +

      '<div class="gfsc-subject" id="gfsc-subjrow">' +
      "<span><strong>Subject:</strong> " + esc(subject) + "</span>" +
      '<button type="button" id="gfsc-subjedit">change</button></div>' +
      '<div class="gfsc-f" id="gfsc-subjbox" style="display:none;">' +
      '<label>Subject</label><input id="gfsc-subject" type="text" value="' +
      esc(subject) + '"></div>' +

      '<div class="gfsc-f"><label>What Do You Want To Say?</label>' +
      '<textarea id="gfsc-blast" class="tall">' +
      esc(pre.last_message || "") + "</textarea>" +
      '<div class="gfsc-hint">' +
      (pre.last_message
        ? "That's what you sent last time \u2014 send it again, or change it."
        : "Write a line or two and we'll add the date and the buttons.") +
      "</div></div>" +

      '<p class="gfsc-hint" style="margin:10px 0 0;">Every email carries an ' +
      "unsubscribe link, and anyone who uses it is off your list for good.</p>" +
      '<div class="gfsc-err" id="gfsc-err"></div>',
      [
        { text: "Cancel", style: "ghost" },
        { text: "Send To " + pre.recipients, style: "primary",
          id: "gfsc-sendbtn",
          onClick: async function () {
            var message = ($("gfsc-blast") || {}).value || "";
            if (!message.trim()) {
              return fail("gfsc-err", "Write a line or two first.");
            }
            var ids = pickedIds();
            if (ids && !ids.length) {
              return fail("gfsc-err",
                "Tick at least one person, or switch to Everyone.");
            }
            fail("gfsc-err", "");
            try {
              var body = { subject: val("gfsc-subject"), message: message };
              if (ids) body.contact_ids = ids;
              var out = await window.apiPostSafe(
                "/api/showcases/" + showcaseId + "/blast", body);
              if (window.closeAllModals) window.closeAllModals();
              window.showSuccessModal("Sent",
                "Went to " + out.sent + " of " + out.recipients +
                (out.failed ? " \u2014 " + out.failed + " didn't go through." : "."));
              if (typeof onDone === "function") onDone(out);
            } catch (e) {
              return fail("gfsc-err", e.message || "Not sent.");
            }
          } }
      ],
      { size: "md", tone: "" }
    );

    wirePicker();
    wireAdd(showcaseId, pre.artist_id);

    var edit = $("gfsc-subjedit");
    if (edit) edit.addEventListener("click", function () {
      $("gfsc-subjrow").style.display = "none";
      $("gfsc-subjbox").style.display = "";
      $("gfsc-subject").focus();
    });
    var box = $("gfsc-blast");
    if (box) {
      box.addEventListener("input", function () { fail("gfsc-err", ""); });
      box.focus();
    }
  }

  // ── Copy Link ───────────────────────────────────────────────────────

  /* Returns false so the dialog it may have been clicked inside stays
     open: the artist still has to send the thing. */
  function copyLink(url, btn) {
    var label = btn ? btn.textContent : "";
    var done = function () {
      if (!btn) return;
      btn.textContent = "Copied ✓";
      setTimeout(function () { btn.textContent = label; }, 2200);
    };
    try {
      navigator.clipboard.writeText(url).then(done, function () {
        prompt("Copy this link:", url);
      });
    } catch (e) { prompt("Copy this link:", url); }
    return false;
  }

  /* ── the warning before a showcase with an offer out is deleted ─────
   *
   * 2026-12-01, the owner: *"deleting a showcase gig by artist, if offer
   * is out to venue or venue agreed to it, we need to alert artist with a
   * popup, youre deleting a gig that you asked abc venue about or that
   * abc venue agreed to, are you sure you want to delete? if they click
   * delete again, remove it completely and alert the venue also."*
   *
   * It lives here because there are TWO delete doors and `showcase-
   * actions.js` is the only script both pages load: the Showcases page's
   * own button and the calendar's Delete on the gig itself. Both reach
   * the same `showcase_cleanup` chokepoint, so a warning on one door and
   * not the other is the same half-fix this module was created for on
   * 11-11.
   *
   * The sentence names the ROOM. "A venue is waiting on this" is the
   * version that gets clicked through; "The Aztec agreed to this night"
   * is the one that stops someone.
   */

  /* The server's answer, or null when it cannot be had.
   *
   * Fails OPEN -- a network blip must not block an artist from deleting
   * their own showcase. The cost of the two directions is not symmetric:
   * a missed warning is one surprised venue getting an accurate
   * cancellation email, and a false block is a Delete button that does
   * nothing, which is the dead-button failure this repo keeps finding. */
  async function deleteImpact(showcaseId) {
    if (!showcaseId) return null;
    try {
      if (typeof window.apiGetSafe !== "function") return null;
      return await window.apiGetSafe(
        "/api/showcases/" + encodeURIComponent(showcaseId) + "/delete-impact");
    } catch (e) { return null; }
  }

  /* "The Aztec", "The Aztec and Bar None", "A, B and C" -- an Oxford-less
   * join, because this is one sentence and not a list. */
  function joinNames(names) {
    var a = (names || []).filter(function (x) { return !!x; });
    if (!a.length) return "";
    if (a.length === 1) return a[0];
    return a.slice(0, -1).join(", ") + " and " + a[a.length - 1];
  }

  /* The warning's HTML, or "" when nobody is waiting on this night.
   *
   * "" is the signal to skip the extra step entirely: a showcase nobody
   * has been asked about should delete in one confirmation, exactly as
   * it always has. */
  function deleteWarningHtml(impact) {
    if (!impact || !impact.needs_warning) return "";
    var agreed = impact.agreed || [];
    var waiting = impact.waiting || [];
    var lines = [];
    /* A venue is referred to as "they" either way, so only the ONE
     * genuinely plural word varies. The first draft of this had three
     * ternaries whose two arms were identical -- pluralization started
     * and not finished, which reads as deliberate and is not. */
    if (agreed.length) {
      lines.push("<strong style=\"color:#fca5a5;\">" + esc(joinNames(agreed))
        + " agreed to this night.</strong> Deleting it takes the date away "
        + "from " + (agreed.length === 1 ? "them" : "all of them") + ".");
    }
    if (waiting.length) {
      lines.push("<strong style=\"color:#fcd34d;\">You asked "
        + esc(joinNames(waiting)) + " about this night</strong> and "
        + "they have not answered yet. Deleting it withdraws the question.");
    }
    /* The promise is only made about the rooms it is true of. GigsFill
     * mails every venue that answered, and every venue with an account;
     * it does NOT send a second unsolicited email to a cold address that
     * ignored the first one, so saying "we will email them" over that
     * list was a promise nothing kept -- reported 2026-12-03 as a venue
     * that never got the mail. `silent` is the server's own answer to
     * which rooms those are, so this branch cannot drift from the
     * sender. An older server that does not send the field answers
     * undefined, and the sentence degrades to the way it has always
     * read. */
    var silent = impact.silent || [];
    if (agreed.length || waiting.length) {
      /* Named, not "them", because the paragraph below names a second
       * group and an unqualified "them" would then cover both. */
      lines.push("We will email "
        + esc(joinNames(agreed.concat(waiting)))
        + " to say the night is off, so nobody is left holding a date "
        + "that does not exist.");
    }
    if (silent.length) {
      lines.push("<strong style=\"color:#fcd34d;\">"
        + esc(joinNames(silent)) + " never answered</strong>, so we will "
        + "not email them again about it \u2014 a second message to a "
        + "room that ignored the first is not something we send. Let "
        + "them know yourself if you had been talking.");
    }
    return '<div style="margin:0 0 12px;padding:10px 12px;border-radius:8px;'
      + 'background:rgba(239,68,68,0.08);border:1px solid rgba(239,68,68,0.3);">'
      + lines.map(function (l) {
          return '<p style="margin:0 0 8px;color:var(--text,#e2e8f0);'
            + 'font-size:0.88rem;line-height:1.5;">' + l + "</p>";
        }).join("")
      + "</div>";
  }

  /* `esc` already exists above for the tally markup; a venue name is
   * artist-typed free text and reaches this as HTML. */

  window.GfShowcase = {
    deleteImpact: deleteImpact,
    deleteWarningHtml: deleteWarningHtml,
    joinNames: joinNames,
    TALLY_CSS: TALLY_CSS,
    counts: counts,
    tallyHtml: tallyHtml,
    showReplies: showReplies,
    badgeHtml: badgeHtml,
    lockIn: lockIn,
    pitchVenue: pitchVenue,
    emailList: emailList,
    copyLink: copyLink,
    defaultAnnouncement: defaultAnnouncement
  };
})();
