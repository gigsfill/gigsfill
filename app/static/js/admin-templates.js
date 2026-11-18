/**
 * admin-templates.js
 * Email Templates tab — load, edit, save via TinyMCE + /api/email-templates
 */

(function () {
  // ── State ──────────────────────────────────────────────────────────────────
  let _templates = {};   // keyed by template_type
  let _currentKey = '';
  let _dirty = false;    // set by the editor; cleared on load and on save

  function _markClean() {
    _dirty = false;
    if (typeof tinymce !== 'undefined') {
      const ed = tinymce.get('templateBodyEditor');
      if (ed && ed.setDirty) ed.setDirty(false);
    }
    const subj = document.getElementById('templateSubject');
    if (subj) subj.dataset.gfSaved = subj.value;
  }

  function _isDirty() {
    const subj = document.getElementById('templateSubject');
    if (subj && subj.dataset.gfSaved !== undefined &&
        subj.dataset.gfSaved !== subj.value) return true;
    if (typeof tinymce !== 'undefined') {
      const ed = tinymce.get('templateBodyEditor');
      if (ed && ed.isDirty && ed.isDirty()) return true;
    }
    return _dirty;
  }

  // Variables available per template key
  const TEMPLATE_VARS = {
    artist_gig_booked:                 '{{artist_name}}, {{venue_name}}, {{gig_date}}, {{gig_time}}, {{gig_pay}}, {{city}}, {{state}}',
    artist_gig_cancelled:              '{{artist_name}}, {{venue_name}}, {{gig_date}}, {{gig_time}}, {{city}}, {{state}}',
    artist_preferred_request:          '{{artist_name}}, {{venue_name}}',
    artist_preferred_approved:         '{{artist_name}}, {{venue_name}}',
    artist_preferred_denied:           '{{artist_name}}, {{venue_name}}',
    artist_preferred_revoked:          '{{artist_name}}, {{venue_name}}',
    artist_payment_sent:               '{{artist_name}}, {{venue_name}}, {{date}}, {{slot_times}}, {{pay}}, {{artist_fee}}, {{fee_row}}, {{payout_amount}}',
    artist_venue_payment_issue:        '{{artist_name}}, {{venue_name}}, {{gig_date}}, {{amount}}',
    transfer_failed_artist:            '{{artist_name}}, {{venue_name}}, {{gig_date}}, {{amount}}',
    venue_gig_booked:                  '{{venue_name}}, {{artist_name}}, {{gig_date}}, {{gig_time}}, {{gig_pay}}, {{city}}, {{state}}',
    venue_gig_cancelled:               '{{venue_name}}, {{artist_name}}, {{gig_date}}, {{gig_time}}',
    venue_contract_sign_needed:        '{{venue_name}}, {{artist_name}}, {{gig_date}}, {{contract_link}}',
    venue_preferred_request:           '{{venue_name}}, {{artist_name}}',
    venue_preferred_approved:          '{{venue_name}}, {{artist_name}}',
    venue_preferred_denied:            '{{venue_name}}, {{artist_name}}',
    venue_preferred_revoked:           '{{venue_name}}, {{artist_name}}',
    venue_payment_charged:             '{{venue_name}}, {{artist_name}}, {{gig_date}}, {{amount}}',
    transfer_failed_venue:             '{{venue_name}}, {{artist_name}}, {{gig_date}}, {{amount}}',
    venue_gig_confirmation_reminder:   '{{venue_name}}, {{artist_name}}, {{gig_date}}, {{gig_time}}',
    venue_open_gig_4w:                 '{{venue_name}}, {{gig_date}}, {{gig_time}}, {{gig_pay}}',
    venue_open_gig_2w:                 '{{venue_name}}, {{gig_date}}, {{gig_time}}, {{gig_pay}}',
    venue_open_gig_1w:                 '{{venue_name}}, {{gig_date}}, {{gig_time}}, {{gig_pay}}',
    cancelled_gig_preferred_blast:     '{{artist_name}}, {{venue_name}}, {{gig_date}}, {{gig_time}}, {{gig_pay}}',
    cancelled_gig_radius_blast:        '{{artist_name}}, {{venue_name}}, {{gig_date}}, {{gig_time}}, {{gig_pay}}',
    support_ticket_received:           '{{user_name}}, {{ticket_id}}, {{subject}}',
    support_ticket_admin_notification: '{{user_name}}, {{ticket_id}}, {{subject}}, {{message}}',
    support_ticket_reply:              '{{user_name}}, {{ticket_id}}, {{reply_message}}',
    support_ticket:                    '{{user_name}}, {{email}}, {{subject}}, {{message}}',
    venue_message_to_artists:          '{{venue_name}}, {{artist_name}}, {{message}}',
    welcome:                           '{{user_name}}, {{login_url}}',
    entity_invitation:                 '{{inviter_name}}, {{entity_name}}, {{invite_link}}',
    recommend_gigsfill:                '{{sender_name}}, {{signup_url}}',
  };

  // ── Init TinyMCE ──────────────────────────────────────────────────────────
  // 2026-11-16: the `table` plugin was missing, and every one of these
  // templates IS a table -- so there was no way to add a row, delete a row,
  // or set a row height without hand-editing HTML in the code view. The
  // Table menu plus a row/column toolbar is the whole fix for that.
  //
  // The content goes in through EmailTemplateShield. Without it, opening a
  // template whose conditional blocks wrap table rows and pressing Save
  // rewrote `{{#band_formats}}<tr>...</tr>{{/band_formats}}` as
  // `{{#band_formats}}{{/band_formats}}` above the table, with the row left
  // unconditional -- 23 of the 69 templates, silently. See that file.
  function initEditor(content) {
    if (typeof tinymce === 'undefined') {
      console.warn('TinyMCE not loaded');
      return;
    }
    tinymce.remove('#templateBodyEditor');
    tinymce.init({
      selector: '#templateBodyEditor',
      height: 560,
      menubar: 'edit insert format table',
      plugins: ['lists', 'link', 'code', 'emoticons', 'table'],
      toolbar:
        'undo redo | bold italic underline | forecolor backcolor | ' +
        'bullist numlist | link | code | emoticons || ' +
        'tableinsertrowafter tableinsertrowbefore tabledeleterow | ' +
        'tablerowprops tablecellprops | tableprops',
      // Row height lives on the row-properties dialog, column width on the
      // cell one; both advanced tabs stay on so border/background are there
      // too -- these templates are styled entirely with inline attributes.
      table_row_advtab: true,
      table_cell_advtab: true,
      table_advtab: true,
      table_resize_bars: true,
      // Keep the inline styles the templates are built from. TinyMCE's
      // default would rewrite them into classes it then has nowhere to put.
      valid_styles: false,
      skin: 'oxide-dark',
      content_css: 'dark',
      content_style:
        'body { font-family: Arial, sans-serif; font-size: 14px; color: #e2e8f0; background: #0f1623; }' +
        // Conditional rows are otherwise indistinguishable from fixed ones,
        // and deleting one deletes a rule the admin cannot see.
        'tr[data-gf-if] { outline: 1px dashed rgba(245,158,11,0.55); }' +
        // A placeholder is one atomic thing, and looking like one is how the
        // admin knows not to try to edit half of it.
        '.gf-var { background: rgba(6,182,212,0.18); border: 1px solid ' +
          'rgba(6,182,212,0.45); border-radius: 4px; padding: 0 3px; ' +
          'white-space: nowrap; font-family: ui-monospace, monospace; ' +
          'font-size: 0.92em; cursor: default; }' +
        'tr[data-gf-if] > td:first-child::before {' +
          'content: "if " attr(data-gf-if-label); display: none; }',
      setup: function (editor) {
        editor.on('init', function () {
          editor.setContent(_toEditor(content || ''));
          _markClean();
        });
        editor.on('Dirty Change KeyUp SetContent', function () {
          if (editor.isDirty && editor.isDirty()) _dirty = true;
        });
      }
    });
  }

  // ── Shield helpers ────────────────────────────────────────────────────────
  // Deliberately fail OPEN on load (show the raw template) and fail CLOSED on
  // save (refuse), because a template shown wrong is a nuisance and a
  // template saved wrong is silent data loss.
  function _shield() {
    return (typeof window !== 'undefined' && window.EmailTemplateShield) || null;
  }
  function _toEditor(html) {
    var S = _shield();
    if (!S) return html;
    try { return S.toEditor(html, document); } catch (e) {
      console.error('[templates] toEditor failed:', e);
      return html;
    }
  }
  /**
   * The reason this body must not be saved, or null. A plain function of its
   * input so a test can drive it -- the first version was inline in the save
   * handler, and a mutant that replaced its condition with `false` went
   * undetected because the only test available was "do these words appear
   * above the payload".
   */
  function _guardConditionals(body) {
    var S = _shield();
    if (!S) return null;
    var empty = S.emptyConditionals(body);
    var unbal = S.unbalancedConditionals(body);
    var split = S.splitPlaceholders(body);
    // Known issue 25: a placeholder with markup through the middle of it
    // renders as literal text in the email, because render_template matches
    // `{{name}}` exactly. The chips in toEditor stop the editor creating
    // these; this catches one that arrived by paste, or from a template the
    // old editor already mangled.
    if (split.length) {
      return 'Not saved \u2014 ' + split.length + ' placeholder' +
             (split.length === 1 ? ' has' : 's have') +
             ' formatting through the middle of ' +
             (split.length === 1 ? 'it' : 'them') + ': ' +
             split.map(function (x) { return '{{' + x + '}}'; }).join(', ') +
             '. It would print as literal text in the email. Select the ' +
             'placeholder, clear its formatting, and save again.';
    }
    if (!empty.length && !unbal.length) return null;
    var what = empty.length
      ? 'now wrap nothing: ' + empty.map(function (x) { return '{{#' + x + '}}'; }).join(', ')
      : 'are not closed properly: ' + unbal.join(', ');
    return 'Not saved \u2014 conditional blocks ' + what +
           '. Undo the last edit, or fix it in the code view (< >).';
  }

  function _fromEditor(html) {
    var S = _shield();
    if (!S) return html;
    return S.fromEditor(html, document);   // throws -> save is abandoned
  }

  // ── Load all templates from API ───────────────────────────────────────────
  async function fetchAllTemplates() {
    try {
      const r = await fetch('/api/email-templates', { credentials: 'include' });
      if (!r.ok) return;
      const list = await r.json();
      _templates = {};
      list.forEach(t => { _templates[t.template_type] = t; });
    } catch (e) {
      console.error('fetchAllTemplates error:', e);
    }
  }

  // ── Called when dropdown changes ──────────────────────────────────────────
  window.loadSelectedTemplate = async function () {
    const sel = document.getElementById('templateSelector');
    if (!sel) return;
    const key = sel.value;
    _currentKey = key;

    const editorContainer = document.getElementById('editorContainer');
    const subjectRow      = document.getElementById('subjectRow');
    const variablesGuide  = document.getElementById('variablesGuide');
    const variablesList   = document.getElementById('variablesList');
    const emptyState      = document.getElementById('templateEmptyState');
    const subjectInput    = document.getElementById('templateSubject');
    const saveIndicator   = document.getElementById('saveIndicator');

    if (!key) {
      if (editorContainer) editorContainer.style.display = 'none';
      if (subjectRow)      subjectRow.style.display      = 'none';
      if (variablesGuide)  variablesGuide.style.display  = 'none';
      if (emptyState)      emptyState.style.display      = '';
      return;
    }

    // Show loading state
    if (emptyState)     emptyState.style.display      = 'none';
    if (subjectRow)     subjectRow.style.display      = 'flex';
    if (editorContainer) editorContainer.style.display = '';
    if (saveIndicator)  saveIndicator.style.opacity   = '0';

    // Variables guide
    if (variablesGuide && variablesList) {
      const vars = TEMPLATE_VARS[key];
      if (vars) {
        variablesList.textContent = vars;
        variablesGuide.style.display = '';
      } else {
        variablesGuide.style.display = 'none';
      }
    }

    // Fetch if not cached
    if (!_templates[key]) await fetchAllTemplates();

    const tpl = _templates[key] || { subject: '', body: '' };
    if (subjectInput) subjectInput.value = tpl.subject || '';
    initEditor(tpl.body || '');
    const cancelBtn = document.getElementById('templateCancelBtn');
    if (cancelBtn) cancelBtn.style.display = '';
  };

  // ── Close the editor without saving ───────────────────────────────────────
  // 2026-11-16, the owner: "i need a Cancel button when opening a template.
  // If I don't want to save it, need to exit out. now i have to refresh the
  // page to get out." Nothing dropped the editor short of a reload.
  window.cancelTemplateEdit = function () {
    const finish = function () {
      if (typeof tinymce !== 'undefined') tinymce.remove('#templateBodyEditor');
      _currentKey = '';
      _dirty = false;
      const sel = document.getElementById('templateSelector');
      if (sel) sel.value = '';
      ['editorContainer', 'subjectRow', 'variablesGuide'].forEach(function (id) {
        const el = document.getElementById(id);
        if (el) el.style.display = 'none';
      });
      const empty = document.getElementById('templateEmptyState');
      if (empty) empty.style.display = '';
      const cancelBtn = document.getElementById('templateCancelBtn');
      if (cancelBtn) cancelBtn.style.display = 'none';
    };

    if (!_isDirty()) return finish();
    if (window.showConfirm) {
      window.showConfirm(
        'Discard your changes?',
        'This template has edits that have not been saved. Closing now throws them away.',
        finish, null,
        { tone: 'warning', confirmLabel: 'Discard', cancelLabel: 'Keep editing',
          confirmStyle: 'danger' });
    } else if (confirm('Discard unsaved changes to this template?')) {
      finish();
    }
  };

  // ── Save current template ─────────────────────────────────────────────────
  window.saveCurrentTemplate = async function () {
    if (!_currentKey) return;

    const subjectInput  = document.getElementById('templateSubject');
    const saveIndicator = document.getElementById('saveIndicator');

    let body = '';
    if (typeof tinymce !== 'undefined' && tinymce.get('templateBodyEditor')) {
      try {
        body = _fromEditor(tinymce.get('templateBodyEditor').getContent());
      } catch (e) {
        window._adminToast('Could not prepare the template for saving: ' +
                           e.message, 'rgba(239,68,68,0.8)');
        return;
      }
    }

    // Refuse a save that would land a broken conditional. This is the exact
    // damage the shield exists to prevent, so if it ever shows up here the
    // right answer is to stop rather than write it to the database AND to
    // backend/email_templates.py, which the PUT does in one go.
    const refusal = _guardConditionals(body);
    if (refusal) {
      window._adminToast(refusal, 'rgba(239,68,68,0.85)');
      return;
    }

    const payload = {
      template_type: _currentKey,
      subject: subjectInput ? subjectInput.value.trim() : '',
      body: body
    };

    try {
      const r = await fetch('/api/email-templates', {
        method: 'PUT',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (!r.ok) throw new Error(await r.text());
      // Update cache
      _templates[_currentKey] = payload;
      _markClean();
      // Show saved indicator
      if (saveIndicator) {
        saveIndicator.style.opacity = '1';
        setTimeout(() => { saveIndicator.style.opacity = '0'; }, 2000);
      }
      // FIX (May 2026): the PUT now auto-exports to disk so edits survive restart.
      // If the disk write failed (rare — usually a permission issue), surface it
      // as a warning so admin knows to click "Export All" manually.
      try {
        const data = await r.json();
        // Audit fix (May 2026 part 5): the backend returns `{ok:true, exported:<int>}`
        // on success and `{ok:true, export_error:<str>}` on failure (no `exported`
        // key at all). The previous `data.exported === false` literally never
        // matched, so admins silently lost the post-deploy template sync warning.
        // Check for the actual signal: presence of `export_error`.
        if (data && data.export_error) {
          window._adminToast(
            data.export_error || 'Saved to DB, but auto-export failed. Click "Export All" to retry.',
            'rgba(245,158,11,0.85)'
          );
        }
      } catch (_) { /* response wasn't JSON, ignore */ }
    } catch (e) {
      window._adminToast('Save failed: ' + e.message, 'rgba(239,68,68,0.8)');
    }
  };

  // ── Export all templates ──────────────────────────────────────────────────
  window.exportAllTemplates = async function () {
    try {
      // POST: this rewrites backend/email_templates.py from the DB, so it
      // must not be reachable by anything that merely fetches a URL
      // (prefetch, link preview, restored tab). See admin.py.
      const r = await fetch('/api/email-templates/export', { method: 'POST', credentials: 'include' });
      if (!r.ok) throw new Error(await r.text());
      const data = await r.json();
      window._adminToast(data.message || '✓ Templates exported successfully', 'rgba(16,185,129,0.8)');
    } catch (e) {
      window._adminToast('Export failed: ' + e.message, 'rgba(239,68,68,0.8)');
    }
  };

  // ── Pre-fetch when templates tab is opened ────────────────────────────────
  // Hook into switchTab so templates are ready before user picks one
  const _origSwitchTab = window.switchTab;
  if (typeof _origSwitchTab === 'function') {
    window.switchTab = function (tab) {
      _origSwitchTab(tab);
      if (tab === 'templates') fetchAllTemplates();
    };
  }

})();
