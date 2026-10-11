/**
 * The venue outreach list.
 *
 * A working tool, not a report: it gets used standing in a car park between
 * venues, so every edit saves itself and nothing needs a Save button. Status
 * writes the moment it changes; text fields write a beat after typing stops,
 * so holding a key down doesn't queue a request per keystroke.
 *
 * The Maps link on every row matters more than it looks. A phone number
 * scraped from a listings site goes stale; a maps search for the venue's own
 * name never does, and on a phone it turns into a Call button.
 */
(function () {
  "use strict";

  var TIERS = [
    // Inbound first and always: a venue that asked to be called outranks
    // every cold name on the list, and goes cold fastest.
    { id: "inbound", label: "Raised their hand", hint: "they contacted us" },
    { id: "cv", label: "Conejo Valley", hint: "0–20 min" },
    { id: "sm", label: "Simi & Moorpark", hint: "20–35 min" },
    { id: "vc", label: "Ventura County", hint: "35–60 min" }
  ];

  var STATUSES = [
    { v: "",        label: "To contact",   pill: "pill-todo", short: "To contact" },
    { v: "emailed", label: "Emailed",      pill: "pill-warm", short: "Emailed" },
    { v: "called",  label: "Called",       pill: "pill-warm", short: "Called" },
    { v: "visited", label: "Walked in",    pill: "pill-warm", short: "Walked in" },
    { v: "replied", label: "They replied", pill: "pill-cool", short: "Replied" },
    { v: "signed",  label: "Signed up",    pill: "pill-ok",   short: "Signed up" },
    { v: "no",      label: "Not a fit",    pill: "pill-todo", short: "Not a fit" }
  ];
  var TOUCHED = ["emailed", "called", "visited", "replied", "signed"];

  var rows = [];
  var filterTier = "all";
  var openOnly = false;
  var query = "";

  var listEl = document.getElementById("vp-list");
  var saveEl = document.getElementById("vp-save");

  function esc(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }
  function meta(v) {
    for (var i = 0; i < STATUSES.length; i++) if (STATUSES[i].v === (v || "")) return STATUSES[i];
    return STATUSES[0];
  }
  function say(msg) { saveEl.textContent = msg; }

  function mapsHref(r) {
    return "https://www.google.com/maps/search/?api=1&query=" +
      encodeURIComponent([r.name, r.address, r.city, "CA"].filter(Boolean).join(" "));
  }

  function matches(r) {
    if (filterTier !== "all" && r.tier !== filterTier) return false;
    if (openOnly && (r.status || "")) return false;
    if (query) {
      var hay = [r.name, r.city, r.address, r.nights, r.phone, r.contact_name, r.note]
        .join(" ").toLowerCase();
      if (hay.indexOf(query) === -1) return false;
    }
    return true;
  }

  function fmtDate(d) {
    if (!d) return "";
    var parts = String(d).slice(0, 10).split("-");
    if (parts.length !== 3) return String(d);
    var dt = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
    if (isNaN(dt.getTime())) return String(d);
    return dt.toLocaleDateString([], { month: "short", day: "numeric", year: "numeric" });
  }

  function today() {
    var t = new Date();
    return t.getFullYear() + "-" + String(t.getMonth() + 1).padStart(2, "0") +
           "-" + String(t.getDate()).padStart(2, "0");
  }

  // One line per conversation. Newest first, because the question this
  // answers is "where did I leave it", not "how did it start".
  function logHtml(r) {
    var entries = (r.notes || []).map(function (n) {
      return '<div class="vp-log-row" data-note="' + n.id + '">' +
        '<input type="date" class="vp-log-date vp-inline" data-note-field="note_date" ' +
          'value="' + esc((n.note_date || "").slice(0, 10)) + '" aria-label="Date of this entry">' +
        '<input type="text" class="vp-log-body vp-inline" data-note-field="body" ' +
          'value="' + esc(n.body) + '" aria-label="Entry text">' +
        '<button type="button" class="vp-log-del" title="Delete this entry" ' +
        'aria-label="Delete entry">\u00d7</button>' +
        "</div>";
    }).join("");

    // The box you type into sits above the history, not below it: you add
    // an entry far more often than you read an old one, and the newest
    // entry then appears directly beneath where you just typed it.
    return '<div class="vp-log">' +
      '<div class="vp-log-add">' +
        '<input type="date" class="vp-log-date-in" value="' + today() +
          '" aria-label="Date for new entry on ' + esc(r.name) + '">' +
        '<input type="text" class="vp-log-body-in" ' +
          'placeholder="Who you spoke to, what they said\u2026" ' +
          'aria-label="New entry for ' + esc(r.name) + '">' +
        '<button type="button" class="vp-log-save">Add</button>' +
      "</div>" + entries + "</div>";
  }

  function rowHtml(r) {
    var m = meta(r.status);
    var opts = STATUSES.map(function (s) {
      return '<option value="' + s.v + '"' + (s.v === (r.status || "") ? " selected" : "") +
             ">" + esc(s.label) + "</option>";
    }).join("");
    var done = (r.status === "signed" || r.status === "no") ? " vp-done" : "";

    return '<div class="vp-row' + done + '" data-id="' + r.id + '">' +
      '<div class="vp-head">' +
        '<span class="vp-grip" title="Drag to reorder" aria-hidden="true">\u2630</span>' +
        '<span class="vp-name">' + esc(r.name) + "</span>" +
        '<span class="vp-city">' + esc(r.city || "") + "</span>" +
        '<span class="vp-pill ' + m.pill + '">' + esc(m.short) + "</span>" +
        (r.fit === "low" ? '<span class="vp-pill pill-low">Books touring acts</span>' : "") +
        (r.source === "inbound" ? '<span class="vp-pill pill-ok">Asked us to call</span>' : "") +
      "</div>" +
      '<div class="vp-nights"><b>Music:</b>' +
        '<input class="vp-inline" data-f="nights" value="' + esc(r.nights || "") +
        '" placeholder="Which nights they book \u2014 Fri/Sat, open mic Weds\u2026"' +
        ' aria-label="Music nights for ' + esc(r.name) + '"></div>' +
      // Some seed rows have no street address and carry the city as a
      // placeholder; printing it again under the city reads as a mistake.
      (r.address && String(r.address).trim().toLowerCase() !== String(r.city || "").trim().toLowerCase()
        ? '<div class="vp-addr">' + esc(r.address) + "</div>" : "") +
      '<div class="vp-contact">' +
        '<input data-f="phone"        value="' + esc(r.phone || "") + '" placeholder="Phone" aria-label="Phone for ' + esc(r.name) + '">' +
        '<input data-f="contact_name" value="' + esc(r.contact_name || "") + '" placeholder="Who books it" aria-label="Booking contact for ' + esc(r.name) + '">' +
        '<input data-f="email"        value="' + esc(r.email || "") + '" placeholder="Email" aria-label="Email for ' + esc(r.name) + '">' +
        '<input data-f="website"      value="' + esc(r.website || "") + '" placeholder="Website" aria-label="Website for ' + esc(r.name) + '">' +
      "</div>" +
      logHtml(r) +
      '<div class="vp-actions">' +
        '<select data-f="status" aria-label="Status for ' + esc(r.name) + '">' + opts + "</select>" +
        '<a class="vp-link" target="_blank" rel="noopener" href="' + esc(mapsHref(r)) + '">Maps &amp; phone</a>' +
        (r.website ? '<a class="vp-link" target="_blank" rel="noopener" href="' +
           esc(/^https?:/i.test(r.website) ? r.website : "https://" + r.website) + '">Site</a>' : "") +
        '<button class="vp-del" type="button">Remove</button>' +
      "</div>" +
      "</div>";
  }

  function render() {
    var shown = rows.filter(matches);
    var html = "";
    TIERS.forEach(function (t) {
      var group = shown.filter(function (r) { return r.tier === t.id; });
      if (!group.length) return;
      html += '<div class="vp-group">' + esc(t.label) +
              ' <em>&middot; ' + group.length + " venues &middot; " + esc(t.hint) + "</em></div>";
      html += group.map(rowHtml).join("");
    });
    var other = shown.filter(function (r) {
      return !TIERS.some(function (t) { return t.id === r.tier; });
    });
    if (other.length) {
      html += '<div class="vp-group">Added by hand <em>&middot; ' + other.length + " venues</em></div>";
      html += other.map(rowHtml).join("");
    }
    listEl.innerHTML = html || '<p class="vp-empty">Nothing matches those filters.</p>';

    var touched = rows.filter(function (r) { return TOUCHED.indexOf(r.status || "") > -1; }).length;
    document.getElementById("vp-total").textContent = rows.length;
    document.getElementById("vp-near").textContent =
      rows.filter(function (r) { return r.tier === "cv"; }).length;
    document.getElementById("vp-touched").textContent = touched;
    document.getElementById("vp-replied").textContent =
      rows.filter(function (r) { return r.status === "replied" || r.status === "signed"; }).length;
    document.getElementById("vp-signed").textContent =
      rows.filter(function (r) { return r.status === "signed"; }).length;
  }

  function byId(id) {
    for (var i = 0; i < rows.length; i++) if (String(rows[i].id) === String(id)) return rows[i];
    return null;
  }

  function save(id, field, value) {
    var body = {};
    body[field] = value;
    say("Saving…");
    return window.apiPutSafe("/api/venue-prospects/" + id, body)
      .then(function () { say("Saved."); })
      .catch(function (e) { say((e && e.message) || "Couldn't save that — try again."); });
  }

  function saveNote(pid, nid, field, value) {
    var body = {};
    body[field] = value;
    say("Saving\u2026");
    return window.apiPutSafe("/api/venue-prospects/" + pid + "/notes/" + nid, body)
      .then(function () { say("Saved."); })
      .catch(function (e) { say((e && e.message) || "Couldn't save that entry."); });
  }

  var noteTimers = {};
  function saveNoteSoon(pid, nid, field, value) {
    var key = nid + ":" + field;
    clearTimeout(noteTimers[key]);
    noteTimers[key] = setTimeout(function () { saveNote(pid, nid, field, value); }, 700);
  }

  var timers = {};
  function saveSoon(id, field, value) {
    var key = id + ":" + field;
    clearTimeout(timers[key]);
    timers[key] = setTimeout(function () { save(id, field, value); }, 600);
  }

  listEl.addEventListener("change", function (e) {
    var row = e.target.closest && e.target.closest(".vp-row");
    if (!row || e.target.tagName !== "SELECT") return;
    var id = row.getAttribute("data-id"), rec = byId(id);
    if (!rec) return;
    rec.status = e.target.value;
    render();
    save(id, "status", rec.status);
  });

  listEl.addEventListener("input", function (e) {
    var row = e.target.closest && e.target.closest(".vp-row");
    if (!row || e.target.tagName !== "INPUT") return;

    var noteField = e.target.getAttribute("data-note-field");
    if (noteField) {
      var logRow = e.target.closest(".vp-log-row");
      var pid = row.getAttribute("data-id");
      var nid = logRow && logRow.getAttribute("data-note");
      if (!nid) return;
      var rec0 = byId(pid);
      var note = rec0 && (rec0.notes || []).filter(function (n) {
        return String(n.id) === String(nid); })[0];
      if (note) note[noteField] = e.target.value;
      saveNoteSoon(pid, nid, noteField, e.target.value);
      return;
    }

    var field = e.target.getAttribute("data-f");
    if (!field) return;
    var id = row.getAttribute("data-id"), rec = byId(id);
    if (!rec) return;
    rec[field] = e.target.value;
    saveSoon(id, field, e.target.value);
  });

  listEl.addEventListener("click", function (e) {
    var row = e.target.closest && e.target.closest(".vp-row");
    if (row && e.target.classList) {
      if (e.target.classList.contains("vp-log-save")) { addNote(row); return; }
      if (e.target.classList.contains("vp-log-del")) {
        deleteNote(row, e.target.closest(".vp-log-row"));
        return;
      }
    }
    if (!e.target.classList || !e.target.classList.contains("vp-del")) return;
    var row = e.target.closest(".vp-row");
    var rec = byId(row.getAttribute("data-id"));
    if (!rec) return;
    if (e.target.dataset.armed !== "1") {
      // Two taps instead of a dialog: confirm() does nothing in some views,
      // and an accidental delete here loses a conversation history.
      e.target.dataset.armed = "1";
      e.target.textContent = "Tap again to remove";
      setTimeout(function () {
        if (e.target) { e.target.dataset.armed = ""; e.target.textContent = "Remove"; }
      }, 4000);
      return;
    }
    window.apiDeleteSafe("/api/venue-prospects/" + rec.id).then(function () {
      rows = rows.filter(function (r) { return r.id !== rec.id; });
      render();
      say("Removed " + rec.name + ".");
    }).catch(function (err) { say((err && err.message) || "Couldn't remove that."); });
  });

  // ── contact log ──────────────────────────────────────────────────────
  async function addNote(row) {
    var id = row.getAttribute("data-id"), rec = byId(id);
    var dateEl = row.querySelector(".vp-log-date-in");
    var bodyEl = row.querySelector(".vp-log-body-in");
    if (!rec || !bodyEl) return;
    var body = (bodyEl.value || "").trim();
    if (!body) { bodyEl.focus(); say("Write something first."); return; }

    say("Saving\u2026");
    try {
      var data = await window.apiPostSafe("/api/venue-prospects/" + id + "/notes", {
        body: body, note_date: (dateEl && dateEl.value) || ""
      });
      rec.notes = rec.notes || [];
      rec.notes.unshift(data.note);
      // Re-sort the way the server would, so a back-dated entry lands in
      // the right place without waiting for a reload.
      rec.notes.sort(function (a, b) {
        return String(b.note_date || "").localeCompare(String(a.note_date || "")) ||
               (b.id - a.id);
      });
      render();
      say("Added.");
      var again = listEl.querySelector('.vp-row[data-id="' + id + '"] .vp-log-body-in');
      if (again) again.focus();
    } catch (e) {
      say((e && e.message) || "Couldn't save that entry.");
    }
  }

  async function deleteNote(row, noteEl) {
    var id = row.getAttribute("data-id"), rec = byId(id);
    var noteId = noteEl.getAttribute("data-note");
    if (!rec || !noteId) return;
    try {
      await window.apiDeleteSafe("/api/venue-prospects/" + id + "/notes/" + noteId);
      rec.notes = (rec.notes || []).filter(function (n) { return String(n.id) !== String(noteId); });
      render();
      say("Entry removed.");
    } catch (e) {
      say((e && e.message) || "Couldn't remove that entry.");
    }
  }

  listEl.addEventListener("keydown", function (e) {
    if (e.key !== "Enter") return;
    var t = e.target;
    if (!t.classList) return;
    var row = t.closest(".vp-row");
    if (!row) return;

    // New entry: Enter adds it.
    if (t.classList.contains("vp-log-body-in")) {
      e.preventDefault();
      addNote(row);
      return;
    }

    // Any field that autosaves on a pause: Enter commits it now and steps
    // out, so there's a definite "that's in" rather than waiting out a
    // timer and wondering. Blurring is the visible half — the field drops
    // its focus ring and reads as text again.
    var noteField = t.getAttribute("data-note-field");
    var field = t.getAttribute("data-f");
    if (!noteField && !field) return;
    e.preventDefault();

    var pid = row.getAttribute("data-id");
    if (noteField) {
      var logRow = t.closest(".vp-log-row");
      var nid = logRow && logRow.getAttribute("data-note");
      if (!nid) return;
      clearTimeout(noteTimers[nid + ":" + noteField]);   // beat the debounce
      saveNote(pid, nid, noteField, t.value).then(function () { t.blur(); });
    } else {
      clearTimeout(timers[pid + ":" + field]);
      save(pid, field, t.value).then(function () { t.blur(); });
    }
  });

  // ── drag to reorder ──────────────────────────────────────────────────
  //
  // Pointer Events, not HTML5 drag-and-drop. `draggable="true"` and the
  // drag* events never fire on iOS or iPadOS Safari, so the grip was dead
  // on exactly the device this list gets used on — standing in a car park
  // between venues. pointerdown/move/up covers mouse, pen and touch in one
  // path.
  //
  // Reordering stays WITHIN a drive-time group. The grouping is the point
  // of the list — nearest first — so a row dragged into another group
  // would be claiming a drive time that isn't true.
  var drag = null;   // {row, group, pointerId, startY, moved}

  function rowUnder(clientX, clientY) {
    // The dragged row is translated under the finger and would otherwise
    // always be the hit, so hide it for the test.
    var prev = drag.row.style.pointerEvents;
    drag.row.style.pointerEvents = "none";
    var el = document.elementFromPoint(clientX, clientY);
    drag.row.style.pointerEvents = prev;
    return el && el.closest ? el.closest(".vp-row") : null;
  }

  function endDrag(commit) {
    if (!drag) return;
    var d = drag;
    drag = null;
    d.row.classList.remove("vp-dragging");
    d.row.style.transform = "";
    try { d.row.releasePointerCapture(d.pointerId); } catch (_) {}
    document.body.style.userSelect = "";
    if (commit && d.moved) persistOrder(d.group);
  }

  listEl.addEventListener("pointerdown", function (e) {
    var grip = e.target.closest && e.target.closest(".vp-grip");
    if (!grip) return;
    var row = grip.closest(".vp-row");
    if (!row) return;
    // Stops iOS turning the gesture into a page scroll or a text selection.
    e.preventDefault();
    drag = { row: row, group: groupOf(row), pointerId: e.pointerId,
             startY: e.clientY, moved: false };
    row.classList.add("vp-dragging");
    document.body.style.userSelect = "none";
    try { row.setPointerCapture(e.pointerId); } catch (_) {}
  });

  listEl.addEventListener("pointermove", function (e) {
    if (!drag || e.pointerId !== drag.pointerId) return;
    e.preventDefault();
    // Follow the finger so there is something to aim with.
    drag.row.style.transform = "translateY(" + (e.clientY - drag.startY) + "px)";

    var over = rowUnder(e.clientX, e.clientY);
    if (!over || over === drag.row || groupOf(over) !== drag.group) return;

    var box = over.getBoundingClientRect();
    var above = (e.clientY - box.top) < box.height / 2;
    over.parentNode.insertBefore(drag.row, above ? over : over.nextSibling);
    // The row just moved in the DOM, so re-anchor or it jumps away from
    // the finger by exactly the distance it travelled.
    drag.startY = e.clientY;
    drag.row.style.transform = "";
    drag.moved = true;

    // Near the edges, keep the list moving — a 66-row list cannot be
    // reordered end to end without it.
    var margin = 70;
    if (e.clientY < margin) window.scrollBy(0, -14);
    else if (e.clientY > window.innerHeight - margin) window.scrollBy(0, 14);
  });

  listEl.addEventListener("pointerup", function (e) {
    if (drag && e.pointerId === drag.pointerId) endDrag(true);
  });
  listEl.addEventListener("pointercancel", function (e) {
    if (drag && e.pointerId === drag.pointerId) endDrag(false);
  });

  // Which group heading a row sits under.
  function groupOf(row) {
    var el = row.previousElementSibling;
    while (el) {
      if (el.classList && el.classList.contains("vp-group")) return el;
      el = el.previousElementSibling;
    }
    return null;
  }

  async function persistOrder(groupEl) {
    var ids = [], el = groupEl ? groupEl.nextElementSibling : listEl.firstElementChild;
    while (el && !(el.classList && el.classList.contains("vp-group"))) {
      if (el.classList && el.classList.contains("vp-row")) ids.push(el.getAttribute("data-id"));
      el = el.nextElementSibling;
    }
    if (!ids.length) return;
    say("Saving order\u2026");
    try {
      await window.apiPostSafe("/api/venue-prospects/reorder", { ids: ids });
      // Mirror it locally so the next render doesn't snap rows back.
      ids.forEach(function (id, i) { var rec = byId(id); if (rec) rec.sort_order = i + 1; });
      rows.sort(function (a, b) {
        return (a.sort_order == null ? 999999 : a.sort_order) -
               (b.sort_order == null ? 999999 : b.sort_order);
      });
      say("Order saved.");
    } catch (e) {
      say((e && e.message) || "Couldn't save that order \u2014 reload to see the real one.");
    }
  }

  document.getElementById("vp-tiers").addEventListener("click", function (e) {
    var b = e.target.closest("button[data-tier]");
    if (!b) return;
    filterTier = b.getAttribute("data-tier");
    Array.prototype.forEach.call(this.querySelectorAll(".vp-chip"), function (c) {
      c.setAttribute("aria-pressed", String(c === b));
    });
    render();
  });
  document.getElementById("vp-open").addEventListener("click", function () {
    openOnly = !openOnly;
    this.setAttribute("aria-pressed", String(openOnly));
    render();
  });
  document.getElementById("vp-q").addEventListener("input", function () {
    query = this.value.trim().toLowerCase();
    render();
  });
  // ── add a venue ──────────────────────────────────────────────────────
  function addPanel() { return document.getElementById("vp-add-panel"); }

  function setAddOpen(open) {
    var panel = addPanel();
    if (!panel) return;
    panel.style.display = open ? "" : "none";
    document.getElementById("vp-add").setAttribute("aria-pressed", String(open));
    if (open) {
      // Default the area to whatever group is being looked at, since that's
      // almost always where the new one belongs.
      var tier = document.getElementById("va-tier");
      if (tier && filterTier !== "all") tier.value = filterTier;
      var n = document.getElementById("va-name");
      if (n) n.focus();
    }
  }

  function addField(id) {
    var el = document.getElementById(id);
    return el ? (el.value || "").trim() : "";
  }

  async function createVenue() {
    var name = addField("va-name");
    if (!name) { say("A venue needs a name."); document.getElementById("va-name").focus(); return; }
    say("Adding\u2026");
    try {
      await window.apiPostSafe("/api/venue-prospects", {
        name: name,
        city: addField("va-city"),
        address: addField("va-address"),
        phone: addField("va-phone"),
        website: addField("va-website"),
        nights: addField("va-nights"),
        tier: addField("va-tier") || "cv"
      });
      ["va-name", "va-city", "va-address", "va-phone", "va-website", "va-nights"]
        .forEach(function (id) { var el = document.getElementById(id); if (el) el.value = ""; });
      setAddOpen(false);
      await load();
      say("Added " + name + ".");
    } catch (e) {
      say((e && e.message) || "Couldn't add that venue.");
    }
  }

  document.getElementById("vp-add").addEventListener("click", function () {
    setAddOpen(addPanel() && addPanel().style.display === "none");
  });
  document.addEventListener("click", function (e) {
    if (!e.target || !e.target.id) return;
    if (e.target.id === "va-save") createVenue();
    else if (e.target.id === "va-cancel") setAddOpen(false);
  });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Enter" || !e.target || !e.target.id) return;
    if (e.target.id.indexOf("va-") === 0 && e.target.tagName === "INPUT") {
      e.preventDefault();
      createVenue();
    }
  });

  function renderTierChips() {
    var box = document.getElementById("vp-tiers");
    var html = '<button class="vp-chip" type="button" data-tier="all" aria-pressed="true">All</button>';
    TIERS.forEach(function (t) {
      html += '<button class="vp-chip" type="button" data-tier="' + t.id + '" aria-pressed="false">' +
              esc(t.label) + "</button>";
    });
    box.innerHTML = html;
  }

  function load() {
    return window.apiGetSafe("/api/venue-prospects").then(function (data) {
      rows = (data && data.prospects) || [];
      render();
    }).catch(function (e) {
      listEl.innerHTML = '<p class="vp-empty">' +
        esc((e && e.message) || "Couldn't load the list.") + "</p>";
    });
  }

  renderTierChips();
  load();
})();
