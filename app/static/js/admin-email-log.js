/* Admin → Stats/DB/Logs → Email Log.
 *
 * 2026-11-13. The owner: "do we have a place where admin can see all
 * emails sent through system? ... it would be good for me to easily see
 * what emails went out, when and to whom."
 *
 * There was no such place and no record to build one from. The rows come
 * from `email_log`, written by `email_service._log_email` at the one
 * transport function every send site passes through, so a feature cannot
 * mail somebody without showing up here.
 */
(function () {
  "use strict";

  var state = { page: 1, q: "", template: "", status: "", days: 30 };

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;",
               '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  /* Stored naive UTC; shown in the reader's own zone, because "when did
     that go out" is asked by a person looking at a clock. */
  function when(v) {
    if (!v) return "";
    var d = new Date(String(v).replace(" ", "T") + "Z");
    if (isNaN(d)) return esc(v);
    return d.toLocaleString(undefined, { month: "short", day: "numeric",
      hour: "numeric", minute: "2-digit" });
  }

  function row(r) {
    var failed = r.status === "failed";
    return '<tr style="border-bottom:1px solid rgba(255,255,255,0.06);">' +
      '<td style="padding:7px 10px;white-space:nowrap;color:var(--text-gray);">' +
        when(r.sent_at) + '</td>' +
      '<td style="padding:7px 10px;">' + esc(r.to_email) + '</td>' +
      '<td style="padding:7px 10px;">' + esc(r.subject) + '</td>' +
      '<td style="padding:7px 10px;white-space:nowrap;color:var(--text-gray);">' +
        esc(r.template_key || '—') + '</td>' +
      '<td style="padding:7px 10px;white-space:nowrap;">' +
        (failed
          ? '<span title="' + esc(r.error || '') + '" style="color:#f87171;">failed</span>'
          : '<span style="color:#34d399;">sent</span>') +
      '</td></tr>';
  }

  async function load() {
    var box = document.getElementById('emailLogBody');
    if (!box) return;
    box.innerHTML = '<div style="padding:16px;color:var(--text-gray);">Loading…</div>';
    var qs = '?page=' + state.page + '&q=' + encodeURIComponent(state.q) +
             '&template=' + encodeURIComponent(state.template) +
             '&status=' + encodeURIComponent(state.status) +
             '&days=' + encodeURIComponent(state.days);
    var data;
    try {
      data = window.apiGetSafe
        ? await window.apiGetSafe('/api/admin/email-log' + qs)
        : await fetch('/api/admin/email-log' + qs, { credentials: 'include' })
            .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); });
    } catch (e) {
      box.innerHTML = '<div style="padding:16px;color:#f87171;">Could not load the email log.</div>';
      return;
    }

    var sel = document.getElementById('emailLogTemplate');
    if (sel && sel.options.length <= 1) {
      sel.innerHTML = '<option value="">All templates</option>' +
        (data.templates || []).map(function (t) {
          return '<option value="' + esc(t) + '">' + esc(t) + '</option>';
        }).join('');
      sel.value = state.template;
    }
    var warn = document.getElementById('emailLogFailed');
    if (warn) {
      warn.textContent = data.failed_recent
        ? data.failed_recent + ' failed in the last 7 days'
        : '';
      warn.style.color = data.failed_recent ? '#f87171' : 'var(--text-gray)';
    }

    box.innerHTML =
      '<div style="font-size:0.75rem;color:var(--text-gray);margin-bottom:8px;">' +
        data.total + ' message' + (data.total === 1 ? '' : 's') +
        ' · page ' + data.page + ' of ' + data.pages + '</div>' +
      '<div style="overflow-x:auto;"><table style="width:100%;border-collapse:collapse;font-size:0.8rem;">' +
        '<thead><tr style="text-align:left;color:var(--text-gray);font-size:0.7rem;' +
        'text-transform:uppercase;letter-spacing:0.05em;">' +
          '<th style="padding:6px 10px;">Sent</th><th style="padding:6px 10px;">To</th>' +
          '<th style="padding:6px 10px;">Subject</th><th style="padding:6px 10px;">Template</th>' +
          '<th style="padding:6px 10px;">Status</th></tr></thead><tbody>' +
        ((data.rows || []).map(row).join('') ||
          '<tr><td colspan="5" style="padding:16px;color:var(--text-gray);">' +
          'Nothing matches.</td></tr>') +
      '</tbody></table></div>' +
      (data.pages > 1
        ? '<div style="display:flex;gap:8px;align-items:center;justify-content:flex-end;' +
          'margin-top:10px;font-size:0.78rem;">' +
            '<button id="emailLogPrev" class="btn ghost-outline"' +
              (data.page <= 1 ? ' disabled' : '') + '>Back</button>' +
            '<button id="emailLogNext" class="btn ghost-outline"' +
              (data.page >= data.pages ? ' disabled' : '') + '>Next</button>' +
          '</div>'
        : '');

    var prev = document.getElementById('emailLogPrev');
    var next = document.getElementById('emailLogNext');
    if (prev && data.page > 1) prev.onclick = function () { state.page--; load(); };
    if (next && data.page < data.pages) next.onclick = function () { state.page++; load(); };
  }

  // Typing in the search box must not fire a request per keystroke.
  var timer = null;
  function debounced() {
    clearTimeout(timer);
    timer = setTimeout(function () { state.page = 1; load(); }, 300);
  }

  window.initEmailLog = function () {
    var q = document.getElementById('emailLogSearch');
    var t = document.getElementById('emailLogTemplate');
    var s = document.getElementById('emailLogStatus');
    var d = document.getElementById('emailLogDays');
    if (q && !q._wired) { q._wired = true;
      q.addEventListener('input', function () { state.q = q.value; debounced(); }); }
    if (t && !t._wired) { t._wired = true;
      t.addEventListener('change', function () { state.template = t.value; state.page = 1; load(); }); }
    if (s && !s._wired) { s._wired = true;
      s.addEventListener('change', function () { state.status = s.value; state.page = 1; load(); }); }
    if (d && !d._wired) { d._wired = true;
      d.addEventListener('change', function () { state.days = d.value; state.page = 1; load(); }); }
    load();
  };
})();
