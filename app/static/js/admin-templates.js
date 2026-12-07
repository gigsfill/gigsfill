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
    showcase_pitch_reply_yes:          '{{artist_name}}, {{venue_name}}, {{venue_email}}, {{date}}, {{slot_times}}, {{pay}}, {{yes_count}}, {{note}}, {{showcases_url}}, {{artist_type}}, {{band_formats}}, {{repertoire}}, {{#venue_on_gigsfill}}/{{#venue_needs_signup}} sections',
    showcase_pitch_reply_no:           '{{artist_name}}, {{venue_name}}, {{venue_email}}, {{date}}, {{slot_times}}, {{yes_count}}, {{note}}, {{showcases_url}}, {{artist_type}}, {{band_formats}}, {{repertoire}}',
    artist_gig_booked:                 '{{artist_name}}, {{venue_name}}, {{gig_date}}, {{gig_time}}, {{gig_pay}}, {{city}}, {{state}}',
    artist_gig_cancelled:              '{{artist_name}}, {{venue_name}}, {{gig_date}}, {{gig_time}}, {{city}}, {{state}}',
    artist_preferred_request:          '{{artist_name}}, {{venue_name}}, {{#venue_books}}/{{#artist_books}} sections',
    artist_preferred_invited:          '{{artist_name}}, {{venue_name}}, {{message}}, {{has_message}}, {{requires_w9}}, {{#venue_books}}/{{#artist_books}} sections',
    artist_preferred_invite_withdrawn: '{{artist_name}}, {{venue_name}}, {{venue_id}}',
    // 2026-11-25: the hold-offer pair had NO hint at all, which is the
    // quieter half of the owner's rule -- admin can edit the body of the
    // most consequential artist email on the platform with no list of
    // what it may say. `rotation_next` / `rotation_none` are the two
    // positive flags for one condition (is another act queued behind
    // this offer); this renderer has no inverted section.
    hold_decline_venue:                  '{{artist_name}}, {{decline_reason_phrase}}, {{date}}, {{artist_type}}, {{band_formats}}, {{repertoire}}, {{artist_note_any}}, {{artist_note}}, {{next_step_note}}, {{venue_id}}',
    hold_offer_artist:                   '{{artist_name}}, {{venue_name}}, {{title}}, {{date}}, {{artist_type}}, {{band_formats}}, {{repertoire}}, {{slots_pitch}}, {{slots_table_rows}}, {{multi_slot_pick_note}}, {{offer_window_label}}, {{offer_expires_human}}, {{accept_label}}, {{respond_url}}, {{decline_url}}, {{venue_address_link}}, {{venue_capacity}}, {{arrival_info}}, {{bar_tab}}, {{food_tab}}, {{stage_info}}, {{sound_info}}, {{engineer_info}}, {{lighting_info}}, {{notes_to_artist}}, {{rotation_next}}, {{rotation_none}}, {{members_off_any}}, {{members_off_head}}, {{members_off_body}}',
    hold_offer_reminder_artist:          '{{artist_name}}, {{venue_name}}, {{title}}, {{date}}, {{artist_type}}, {{band_formats}}, {{repertoire}}, {{slots_table_rows}}, {{time_left_label}}, {{offer_expires_human}}, {{accept_label}}, {{respond_url}}, {{decline_url}}, {{venue_address_link}}, {{venue_capacity}}, {{arrival_info}}, {{bar_tab}}, {{food_tab}}, {{stage_info}}, {{sound_info}}, {{engineer_info}}, {{lighting_info}}, {{notes_to_artist}}, {{rotation_next}}, {{rotation_none}}, {{members_off_any}}, {{members_off_head}}, {{members_off_body}}',
    venue_availability_nudge:            '{{artist_name}}, {{venue_name}}, {{date}}, {{slots_table_rows}}, {{artist_type}}, {{artist_id}}, {{gig_id}}, {{answer_buttons_html}}',
    venue_offer_revoked:                 '{{artist_name}}, {{venue_name}}, {{date}}, {{artist_type}}, {{band_formats}}, {{repertoire}}, {{artist_id}}, {{gig_id}}',
    venue_availability_multi_ask:        '{{artist_name}}, {{venue_name}}, {{date_count}}, {{date_word}}, {{dates_table_rows}}, {{artist_id}}, {{venue_id}}',
    venue_now_takes_direct_bookings:     '{{artist_name}}, {{venue_name}}, {{date_count}}, {{date_word}}, {{dates_table_rows}}, {{artist_id}}, {{venue_id}}',
    venue_availability_changed:          '{{artist_name}}, {{venue_name}}, {{date}}, {{what_changed}}, {{slots_table_rows}}, {{artist_type}}, {{artist_id}}, {{gig_id}}, {{still_ok_url}}, {{cannot_play_url}}',
    /* 2026-11-27, the three sides of an offer that was out when the night
       moved. A hint naming a variable the sender does not supply tells
       admin to use something that mails as a literal {{tag}} (CLAUDE.md),
       so each of these lists exactly what its sender in `venue_lineup`
       puts in `vars` -- `tests/test_email_template_editor.py` compares
       the hint against what the body declares. */
    venue_offer_night_changed:           '{{artist_name}}, {{venue_name}}, {{date}}, {{what_changed}}, {{venue_address_link}}, {{title}}, {{artist_type}}, {{band_formats}}, {{repertoire}}, {{slots_table_rows}}, {{notes_to_artist}}, {{venue_capacity}}, {{arrival_info}}, {{bar_tab}}, {{food_tab}}, {{stage_info}}, {{sound_info}}, {{engineer_info}}, {{lighting_info}}, {{time_left_label}}, {{offer_expires_human}}, {{accept_url}}, {{decline_url}}, {{artist_id}}, {{gig_id}}',
    venue_offer_slot_gone:               '{{artist_name}}, {{venue_name}}, {{date}}, {{why_ended}}, {{artist_type}}, {{band_formats}}, {{repertoire}}, {{artist_id}}, {{gig_id}}',
    venue_offer_date_removed:            '{{artist_name}}, {{venue_name}}, {{date}}, {{why_ended}}, {{artist_type}}, {{band_formats}}, {{repertoire}}, {{artist_id}}',
    hold_offer_slot_gone_venue:          '{{artist_name}}, {{venue_name}}, {{date}}, {{why_ended}}, {{artist_type}}, {{band_formats}}, {{repertoire}}, {{venue_id}}, {{gig_id}}',
    artist_preferred_approved:         '{{artist_name}}, {{venue_name}}, {{artist_id}}, {{requires_w9}}, {{#venue_books}}/{{#artist_books}} sections',
    artist_preferred_denied:           '{{artist_name}}, {{venue_name}}',
    artist_preferred_revoked:          '{{artist_name}}, {{venue_name}}',
    artist_payment_sent:               '{{artist_name}}, {{venue_name}}, {{date}}, {{slot_times}}, {{pay}}, {{artist_fee}}, {{fee_row}}, {{payout_amount}}',
    artist_venue_payment_issue:        '{{artist_name}}, {{venue_name}}, {{gig_date}}, {{amount}}',
    transfer_failed_artist:            '{{artist_name}}, {{venue_name}}, {{gig_date}}, {{amount}}',
    venue_gig_booked:                  '{{venue_name}}, {{artist_name}}, {{gig_date}}, {{gig_time}}, {{gig_pay}}, {{city}}, {{state}}',
    venue_gig_cancelled:               '{{venue_name}}, {{artist_name}}, {{gig_date}}, {{gig_time}}',
    venue_contract_sign_needed:        '{{venue_name}}, {{artist_name}}, {{gig_date}}, {{contract_link}}',
    venue_preferred_request:           '{{venue_name}}, {{artist_name}}, {{#venue_books}}/{{#artist_books}} sections',
    venue_preferred_approved:          '{{venue_name}}, {{artist_name}}, {{#venue_books}}/{{#artist_books}} sections',
    venue_preferred_denied:            '{{venue_name}}, {{artist_name}}',
    venue_preferred_revoked:           '{{venue_name}}, {{artist_name}}, {{#venue_books}}/{{#artist_books}} sections',
    // Corrected 2026-11-21: this hint named `{{gig_date}}` and
    // `{{amount}}`, neither of which the sender supplies -- so an
    // admin following it would have mailed literal `{{gig_date}}`.
    // The real set is `payout_scheduler`'s `variables` dict.
    venue_payment_charged:             '{{venue_name}}, {{artist_name}}, {{date}}, {{pay}}, {{venue_fee}}, {{total_charged}}, {{slot_times}}, {{artist_type}}, {{band_formats}}, {{repertoire}}, {{artists_block}}, {{artists_notified}}, {{payment_sentence}}, {{venue_id}}, {{gig_id}}',
    artist_payout_pending_settlement:  '{{artist_name}}, {{venue_name}}, {{date}}, {{payout}}, {{artist_id}}, {{artist_type}}, {{band_formats}}, {{repertoire}}, {{review_buttons}}',
    transfer_failed_venue:             '{{venue_name}}, {{artist_name}}, {{gig_date}}, {{amount}}',
    venue_gig_confirmation_reminder:   '{{venue_name}}, {{artist_name}}, {{gig_date}}, {{gig_time}}',
    venue_open_gig_4w:                 '{{venue_name}}, {{gig_date}}, {{gig_time}}, {{gig_pay}}',
    venue_open_gig_2w:                 '{{venue_name}}, {{gig_date}}, {{gig_time}}, {{gig_pay}}',
    venue_open_gig_1w:                 '{{venue_name}}, {{gig_date}}, {{gig_time}}, {{gig_pay}}',
    new_gigs_batch_blast:              '{{artist_name}}, {{venue_name}}, {{gigs_list_html}}, {{booking_url}}, venue detail vars, {{#venue_books}}/{{#artist_books}} sections',
    cancelled_gig_preferred_blast:     '{{artist_name}}, {{venue_name}}, {{gig_date}}, {{gig_time}}, {{gig_pay}}, {{waive_frequency}}, {{#venue_books}}/{{#artist_books}} sections',
    cancelled_gig_radius_blast:        '{{artist_name}}, {{venue_name}}, {{gig_date}}, {{gig_time}}, {{gig_pay}}',
    support_ticket_received:           '{{user_name}}, {{ticket_id}}, {{subject}}',
    support_ticket_admin_notification: '{{user_name}}, {{ticket_id}}, {{subject}}, {{message}}',
    support_ticket_reply:              '{{user_name}}, {{ticket_id}}, {{reply_message}}',
    support_ticket:                    '{{user_name}}, {{email}}, {{subject}}, {{message}}',
    venue_message_to_artists:          '{{venue_name}}, {{artist_name}}, {{message}}',
    welcome:                           '{{user_name}}, {{login_url}}',
    entity_invitation:                 '{{inviter_name}}, {{entity_name}}, {{invite_link}}',
    recommend_gigsfill:                '{{sender_name}}, {{signup_url}}',
    // Payment trouble (2026-11-19). These were hardcoded f-strings in
    // payout_scheduler.py until the owner asked for every user-facing
    // email to be readable here.
    // 2026-11-20. These five are exactly what the sender supplies -- a
    // hint naming a variable it does not supply tells admin to use
    // something that mails as literal {{text}}.
    venue_unpublished_drafts:          '{{venue_name}}, {{draft_count}}, {{soon_count}}, {{soonest_date}}, {{calendar_url}}, {{#venue_books}}, {{#artist_books}}',
    showcase_member_ask:               '{{artist_name}}, {{venue_name}}, {{when}}, {{headcount}}, {{message}}, {{reply_url}}',
    showcase_cancelled_venue:          '{{artist_name}}, {{venue_name}}, {{when}}, {{said_yes}}, {{not_answered}}',
    artist_weekly_nothing_new:         '{{artist_name}}, {{subject_name}}, {{recommend_url}}, {{profile_url}}, {{prefs_url}}',
    venue_weekly_nothing_new:          '{{venue_name}}, {{window_days}}, {{mode_note}}, {{calendar_url}}, {{payments_url}}, {{suspended}}, {{not_suspended}}, {{prefs_url}}',
    venue_weekly_update:               '{{venue_name}}, {{booked_count}}, {{attention_count}}, {{window_days}}, {{upcoming_html}}, {{gaps_html}}, {{mode_note}}, {{has_booked}}, {{has_gaps}}, {{calendar_url}}',
    venue_charge_failed_retry:         '{{venue_name}}, {{date}}, {{amount}}, {{attempt}}, {{max_attempts}}, {{artist_type}}, {{band_formats}}, {{repertoire}}',
    venue_suspended_payment:           '{{venue_name}}, {{reason}}, {{max_attempts}}',
    artist_venue_charge_failed:        '{{artist_name}}, {{venue_name}}, {{date}}, {{reason}}, {{owed_amount}}, {{artist_type}}, {{band_formats}}, {{repertoire}}',
    artist_venue_suspended_upcoming:   '{{venue_name}}, {{date}}, {{artist_type}}, {{band_formats}}, {{repertoire}}',
    artist_payout_onboarding_required: '{{artist_name}}',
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
