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

  // ── What variables this template may use ──────────────────────────────────
  //
  // DERIVED FROM THE BODY, not hand-written. `const TEMPLATE_VARS` was here:
  // 85 lines mapping a template key to a comma-separated list of the
  // `{{vars}}` admin could insert. On 2026-12-16 it was measured against the
  // bodies it describes and **25 of its 61 entries advertised at least one
  // variable the template does not have** -- while 29 of the 90 templates
  // had no entry at all, so their editor showed no variables whatsoever.
  //
  // That is the owner's own rule failing in its quieter direction. A hint
  // naming a variable the sender does not supply tells admin to use
  // something that mails as literal `{{text}}` to a real person:
  // `welcome` offered `{{login_url}}` (supplied NOWHERE in the tree; the
  // body uses `verify_url`), `entity_invitation` offered `{{invite_link}}`
  // (the body uses `accept_url` / `decline_url`), `support_ticket` offered
  // `{{email}}` and `{{message}}` for a body built on `user_email` and
  // `description`, and `artist_gig_booked` -- the most-sent email on the
  // platform -- offered `gig_date`, `gig_time`, `gig_pay`, `city` and
  // `state` for a body written on `date`, `start_time`, `end_time` and
  // `pay`. Stale hints left behind when the bodies were rewritten.
  //
  // The body is the authority and it is already in hand: every `{{var}}` in
  // a SHIPPED body is one its sender fills, because otherwise that template
  // would already be mailing braces -- which
  // tests/test_every_template_has_a_sender.py sweeps for separately. So the
  // list is read off the template being edited and is correct for all 90
  // without anyone maintaining it, exactly as `_syncSelectorWithApi` made
  // the dropdown itself self-maintaining.
  //
  // What is LOST, stated rather than papered over: a hand-written list
  // could name a variable that is available but not currently used, which a
  // body cannot. None of the 25 wrong entries was that -- every phantom
  // checked was a renamed or deleted variable, not an unused one -- and an
  // unverified "you may also use" is what produced the literal braces. If a
  // genuinely-available extra is ever worth advertising, it belongs beside
  // a test proving the sender supplies it.
  //
  // Sections are shown apart from plain variables because they behave
  // OPPOSITELY: an unsupplied `{{var}}` is left in the body as literal
  // braces, while an unsupplied `{{#var}}` section DELETES its whole block.
  // One renderer, one pass, no `{{^var}}` inverted form (see CLAUDE.md).
  function _varsFromTemplate(tpl) {
    const text = String((tpl && tpl.subject) || '') + '\n'
               + String((tpl && tpl.body) || '');
    const plain = [], sections = [];
    const re = /\{\{([#/]?)([a-zA-Z_][\w]*)\}\}/g;
    let m;
    while ((m = re.exec(text)) !== null) {
      if (m[1] === '/') continue;                       // closing tag
      const name = '{{' + m[1] + m[2] + '}}';
      const bucket = m[1] === '#' ? sections : plain;
      if (bucket.indexOf(name) === -1) bucket.push(name);
    }
    let out = plain.join(', ');
    if (sections.length) {
      out += (out ? '  —  sections: ' : 'sections: ') + sections.join(', ');
    }
    return out;
  }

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
      _syncSelectorWithApi();
    } catch (e) {
      console.error('fetchAllTemplates error:', e);
    }
  }

  // ── Nothing GigsFill sends may be missing from this dropdown ──────────
  //
  // 2026-11-19, the owner: "all communications to users should be in email
  // templates so I can always see what is going out to all the users of
  // gigsfill."  The <option> list in admin.html is hand-written, and it had
  // drifted: 74 templates existed and 45 were listed, so 29 of them --
  // self-pay invoices, the ACH settlement pair, hold offers, door
  // settlements, password resets -- were being sent to real users with no
  // way to read them here. A template that is not in this list is as
  // invisible as one that was never a template at all.
  //
  // So the hand-written options stay (they carry the good labels and the
  // grouping), and anything the API returns that is NOT among them is
  // appended. Adding a template to email_templates.py is now enough to
  // make it editable; this list can no longer fall behind.
  function _humanize(key) {
    return key.replace(/_/g, ' ')
              .replace(/\b([a-z])/g, (m, c) => c.toUpperCase())
              .replace(/\bAch\b/, 'ACH')
              .replace(/\bSms\b/, 'SMS');
  }

  function _groupFor(key) {
    if (key.startsWith('artist_')) return 'Artist Emails';
    if (key.startsWith('venue_') || key.startsWith('self_pay_')) return 'Venue Emails';
    if (key.startsWith('waitlist_')) return 'Waitlist Emails';
    if (key.startsWith('hold_')) return 'Automated Gig Emails';
    if (key.startsWith('support_')) return 'Support Emails';
    if (key.indexOf('review') !== -1) return 'Review Emails';
    return 'Other Emails';
  }

  function _syncSelectorWithApi() {
    const sel = document.getElementById('templateSelector');
    if (!sel) return;
    const known = new Set(
      Array.from(sel.querySelectorAll('option')).map(o => o.value).filter(Boolean));
    const missing = Object.keys(_templates).filter(k => k && !known.has(k)).sort();
    if (!missing.length) return;

    // Reuse an existing optgroup when the label matches, so an added
    // template lands with its siblings instead of in a second group of
    // the same name.
    const groups = {};
    sel.querySelectorAll('optgroup').forEach(g => { groups[g.label] = g; });

    missing.forEach(key => {
      const label = _groupFor(key);
      let g = groups[label];
      if (!g) {
        g = document.createElement('optgroup');
        g.label = label;
        sel.appendChild(g);
        groups[label] = g;
      }
      const opt = document.createElement('option');
      opt.value = key;
      opt.textContent = _humanize(key);
      opt.dataset.gfAuto = '1';   // added from the API, not hand-written
      g.appendChild(opt);
    });
    console.info('[templates] added %d template(s) the dropdown was missing: %s',
                 missing.length, missing.join(', '));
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

    // Fetch if not cached
    if (!_templates[key]) await fetchAllTemplates();

    const tpl = _templates[key] || { subject: '', body: '' };

    // Variables guide. AFTER the fetch, which is the whole point: the list is
    // read off the body being edited, and this block used to run before
    // `tpl` existed because it was reading a hand-written map instead. An
    // empty list hides the row rather than showing an empty "Variables:",
    // which reads as a template with none when it is really one that failed
    // to load.
    if (variablesGuide && variablesList) {
      const vars = _varsFromTemplate(tpl);
      if (vars) {
        variablesList.textContent = vars;
        variablesGuide.style.display = '';
      } else {
        variablesGuide.style.display = 'none';
      }
    }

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
