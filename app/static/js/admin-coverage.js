/**
 * The demand map: towns people asked for and GigsFill isn't in yet.
 *
 * Every row began as somebody searching a named city, finding nothing, and
 * choosing to leave an email anyway. That is a stronger signal than a page
 * view — it is a person saying "come here" — and it was write-only until
 * now, readable only from a SQL prompt.
 *
 * Grouped by town rather than listed by date, because the actionable unit
 * is a place: three people asking for Ojai is a reason to go to Ojai, and a
 * chronological list buries that.
 */
(function () {
  "use strict";

  function esc(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function when(ts) {
    if (!ts) return "";
    var d = new Date(String(ts).replace(" ", "T") + "Z");
    if (isNaN(d.getTime())) return String(ts);
    return d.toLocaleDateString([], { month: "short", day: "numeric" });
  }

  function place(t) {
    var city = (t.city || "").trim(), state = (t.state || "").trim();
    if (city && state) return city + ", " + state.toUpperCase();
    return city || state.toUpperCase() || "(no town given)";
  }

  function render(data) {
    var box = document.getElementById("coverageBody");
    if (!box) return;
    var towns = data.towns || [], reqs = data.requests || [];

    if (!towns.length) {
      box.innerHTML = '<p style="margin:0;color:var(--text-gray);">' +
        "Nobody has asked yet. This fills in when someone searches a town with no gigs " +
        "and leaves their email.</p>";
      return;
    }

    var rows = towns.map(function (t) {
      var people = Number(t.people) || 0;
      var venues = Number(t.venues) || 0;
      var pending = Number(t.pending) || 0;
      var notified = Number(t.notified) || 0;

      // The panel on public-gigs.html promises these people an email when
      // GigsFill reaches their town. This is where that promise gets kept,
      // by hand: nothing sends it automatically, on purpose (the reasoning
      // is in routes/coverage.py:notify_town). So the state of that promise
      // has to be visible per town, not buried.
      var action;
      if (pending > 0) {
        action = '<button type="button" class="cov-notify" ' +
          'data-city="' + esc(t.city || "") + '" data-state="' + esc(t.state || "") + '" ' +
          'data-pending="' + pending + '" data-place="' + esc(place(t)) + '" ' +
          'style="padding:3px 10px;background:rgba(139,92,246,0.15);' +
          'border:1px solid rgba(139,92,246,0.45);border-radius:5px;color:#a78bfa;' +
          'cursor:pointer;font-size:0.68rem;font-weight:700;white-space:nowrap;">' +
          "Notify " + pending + "</button>";
      } else {
        action = '<span style="color:#34d399;font-size:0.68rem;font-weight:600;' +
          'white-space:nowrap;">&#10003; told</span>';
      }

      return '<div style="display:flex;gap:10px;align-items:center;padding:6px 0;' +
        'border-bottom:1px solid rgba(255,255,255,0.05);">' +
        '<span style="flex:0 0 auto;min-width:2.2rem;font-weight:800;color:var(--cyan);' +
        'font-variant-numeric:tabular-nums;">' + people + "</span>" +
        '<span style="flex:1 1 auto;min-width:0;color:var(--text-white);">' + esc(place(t)) +
        // A venue asking is worth far more than an artist asking, so it is
        // called out rather than folded into the count.
        (venues ? ' <span style="color:#34d399;font-weight:700;font-size:0.7rem;">' +
                  venues + " venue" + (venues === 1 ? "" : "s") + "</span>" : "") +
        (notified && pending
          ? ' <span style="color:var(--text-muted);font-size:0.68rem;">' +
            notified + " already told</span>"
          : "") +
        "</span>" +
        '<span style="flex:0 0 auto;color:var(--text-muted);font-size:0.7rem;">last ' +
        esc(when(t.latest)) + "</span>" +
        '<span style="flex:0 0 auto;">' + action + "</span></div>";
    }).join("");

    // Each row gets a way out. These are real addresses people left, so the
    // list needs to be editable: a test entry, a typo, or somebody asking to
    // be forgotten. Asked for 2026-10-15.
    var emails = reqs.slice(0, 12).map(function (r) {
      return '<div style="padding:3px 0;color:var(--text-gray);display:flex;' +
        'align-items:baseline;gap:8px;">' +
        '<span style="flex:1 1 auto;min-width:0;">' +
        '<span style="color:var(--text-white);">' + esc(r.email) + "</span> · " +
        esc(place(r)) + (r.role ? " · " + esc(r.role) : "") +
        ' <span style="color:var(--text-muted);">' + esc(when(r.created_at)) + "</span>" +
        "</span>" +
        // Visible, not a bare glyph. The first version was a grey × the
        // colour of the surrounding muted text and it could not be found on
        // the page. 2026-10-15.
        '<button type="button" class="cov-del" data-id="' + Number(r.id) + '"' +
        ' data-email="' + esc(r.email) + '" title="Remove this entry"' +
        ' style="flex:0 0 auto;background:rgba(239,68,68,0.12);' +
        'border:1px solid rgba(239,68,68,0.45);border-radius:5px;color:#fca5a5;' +
        'cursor:pointer;font-size:0.66rem;font-weight:700;line-height:1;' +
        'padding:3px 8px;white-space:nowrap;">Remove</button>' +
        "</div>";
    }).join("");

    box.innerHTML = rows +
      '<div style="margin-top:12px;font-size:0.7rem;text-transform:uppercase;' +
      'letter-spacing:.06em;color:var(--text-gray);font-weight:700;">Who asked</div>' +
      '<div style="margin-top:5px;font-size:0.73rem;">' + emails + "</div>" +
      (reqs.length > 12
        ? '<div style="margin-top:6px;color:var(--text-muted);font-size:0.7rem;">' +
          "+ " + (reqs.length - 12) + " more</div>"
        : "");
  }

  async function load() {
    var box = document.getElementById("coverageBody");
    if (!box) return;
    try {
      render(await window.apiGetSafe("/api/coverage/requests"));
    } catch (e) {
      box.innerHTML = '<p style="margin:0;color:#f87171;">' +
        esc((e && e.message) || "Couldn't load that.") + "</p>";
    }
  }

  // Keeping the promise. Confirmed first because it cannot be taken back:
  // every address here was given once, for one email, and a misfire spends
  // it on nothing.
  function notifyTown(btn) {
    var place = btn.getAttribute("data-place") || "that town";
    var pending = btn.getAttribute("data-pending") || "0";
    var payload = { city: btn.getAttribute("data-city"),
                    state: btn.getAttribute("data-state") || null };

    var go = async function () {
      try {
        var r = await window.apiPostSafe("/api/coverage/notify-town", payload);
        if (window.closeAllModals) window.closeAllModals();
        // Reload BEFORE reporting: load() rewrites the whole card, so a note
        // appended first is wiped by the refresh and the send looks like it
        // did nothing. Caught in rehearsal, 2026-10-14.
        await load();
        var box = document.getElementById("coverageBody");
        if (box) {
          var note = document.createElement("p");
          note.style.cssText = "margin:8px 0 0;font-size:0.73rem;color:" +
            (r.failed ? "#fbbf24" : "#34d399") + ";";
          note.textContent = r.failed
            ? "Sent " + r.sent + ", " + r.failed + " did not go through: " +
              (r.failed_emails || []).join(", ")
            : (r.sent ? "Sent to " + r.sent + " " + (r.sent === 1 ? "person" : "people") +
                        " in " + (r.place || place) + "."
                      : (r.message || "Nobody was waiting."));
          box.appendChild(note);
        }
      } catch (err) {
        // Leave the dialog up so the failure is readable and retryable —
        // gf-modals keeps a confirm open while the handler is a Promise.
        var ovs = document.querySelectorAll(".gfm-modal-overlay");
        var body = ovs.length ? ovs[ovs.length - 1].querySelector(".gfm-modal-body") : null;
        if (!body) { alert((err && err.message) || "Could not send."); return; }
        var line = body.querySelector(".gfm-inline-error");
        if (!line) {
          line = document.createElement("p");
          line.className = "gfm-inline-error";
          line.style.cssText = "color:#fca5a5;font-size:0.82rem;margin:10px 0 0;";
          body.appendChild(line);
        }
        line.textContent = (err && err.message) || "Could not send.";
      }
    };

    var msg = "Email " + pending + " " + (pending === "1" ? "person" : "people") +
      " that GigsFill has reached " + place + ". They each get this once, so " +
      "send it when there is actually something for them to see.";
    if (window.showConfirm) {
      window.showConfirm("Tell " + place + "?", msg, go, null,
        { tone: "warning", confirmLabel: "Send " + pending, confirmStyle: "primary" });
      return;
    }
    if (confirm(msg)) go();
  }

  function deleteRequest(btn) {
    var id = Number(btn.getAttribute("data-id"));
    var email = btn.getAttribute("data-email") || "this entry";
    if (!id) return;
    var go = async function () {
      try {
        await window.apiDeleteSafe("/api/coverage/requests/" + id);
        if (window.closeAllModals) window.closeAllModals();
        await load();
      } catch (err) {
        var ovs = document.querySelectorAll(".gfm-modal-overlay");
        var body = ovs.length ? ovs[ovs.length - 1].querySelector(".gfm-modal-body") : null;
        if (!body) { alert((err && err.message) || "Could not delete."); return; }
        var line = body.querySelector(".gfm-inline-error");
        if (!line) {
          line = document.createElement("p");
          line.className = "gfm-inline-error";
          line.style.cssText = "color:#fca5a5;font-size:0.82rem;margin:10px 0 0;";
          body.appendChild(line);
        }
        line.textContent = (err && err.message) || "Could not delete.";
      }
    };
    var msg = "Remove " + email + " from the list? They will not be emailed when " +
              "GigsFill reaches their town.";
    if (window.showConfirm) {
      window.showConfirm("Remove this entry?", msg, go, null,
        { tone: "warning", confirmLabel: "Remove", confirmStyle: "danger" });
      return;
    }
    if (confirm(msg)) go();
  }

  document.addEventListener("click", function (e) {
    if (!e.target) return;
    if (e.target.id === "covRefresh") load();
    if (!e.target.classList) return;
    if (e.target.classList.contains("cov-notify")) notifyTown(e.target);
    if (e.target.classList.contains("cov-del")) deleteRequest(e.target);
  });

  // The Analytics tab is rendered once on load; this lives inside it.
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", load);
  } else {
    load();
  }
})();
