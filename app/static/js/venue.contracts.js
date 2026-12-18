/**
 * venue.contracts.js
 * Manages contract templates on the venue-create-gigs page (Legal/Taxes tab).
 * Supports 3 types: pdf_upload, custom_builder, auto_generated
 */

(function () {
  let venueId = null;
  let venueName = '';
  let currentContract = null;
  let allContracts = [];
  let _autoLoading = false;
  let _skipAutoOnRender = false;
  let _bound = false;

  // ============================================
  // CONTRACT NAMING CONVENTION
  // Prepends venue name: "VenueName_(ContractName)"
  // ============================================
  function formatContractName(rawName) {
    if (!rawName) rawName = 'Standard Contract';
    if (!venueName) return rawName;
    const prefix = venueName + '_';
    // Don't double-prepend if already starts with venue name
    if (rawName.startsWith(prefix) || rawName.startsWith(venueName + ' ') || rawName.startsWith(venueName + '_')) {
      return rawName;
    }
    return `${venueName}_${rawName}`;
  }

  // ============================================
  // INIT
  // ============================================
  async function init() {
    venueId = window.venueId || new URLSearchParams(window.location.search).get('venue_id');
    if (!venueId) return;
    // Fetch venue name for contract naming convention
    try {
      const res = await fetch(`/api/venues/${venueId}`, { credentials: 'include' });
      if (res.ok) {
        const v = await res.json();
        venueName = v.venue_name || v.name || '';
      }
    } catch (e) {}
    loadContracts();
    loadVenueExecutedContracts();
    if (!_bound) bindEvents();
    installTabGuard();
  }

  function bindEvents() {
    _bound = true;

    const typeSelect = document.getElementById('contractType');
    if (typeSelect) typeSelect.addEventListener('change', onTypeChange);

    const ccBtn = document.getElementById('ccSave');
    if (ccBtn) ccBtn.addEventListener('click', saveContractContact);

    /* Answering the complaint clears it, per field. Waiting for the next
       blocked navigation to re-evaluate reads as "still wrong". */
    ['ccFirst', 'ccLast', 'ccEmail', 'ccPhone'].forEach((id) => {
      const el = document.getElementById(id);
      if (!el) return;
      el.addEventListener('input', () => {
        if (String(el.value || '').trim()) el.style.border = '';
        reconcileContractState();
      });
    });

    const reqToggle = document.getElementById('contractRequireForBooking');
    if (reqToggle) reqToggle.addEventListener('change', async () => {
      if (reqToggle.checked) {
        toggleContractOptions(true);
        const typeSelect = document.getElementById('contractType');
        /* No start/stop here: the state is derived at the end of this
           handler, from what is on screen once it has finished. A branch
           that decides enforcement AND then changes the thing
           enforcement depends on is how the cancel path came to lock the
           page. */
        if (typeSelect && typeSelect.value && currentContract) {
          await saveContract();
        }
      } else {
        // Unchecked — delete existing contract and hide options
        if (currentContract) {
          try {
            await fetch(`/api/venues/${venueId}/contracts/${currentContract.id}`, {
              method: 'DELETE', credentials: 'include'
            });
          } catch (e) { console.error('Delete on uncheck:', e); }
          currentContract = null;
        }
        const typeSelect = document.getElementById('contractType');
        if (typeSelect) typeSelect.value = '';
        toggleContractOptions(false);
        showTypeSection('');
        showContractMsg('', '');
        const statusEl = document.getElementById('contractStatus');
        if (statusEl) {
          statusEl.textContent = 'No contract set up';
          statusEl.style.color = 'var(--text-gray)';
        }
      }
      /* Both arms of this handler end here, and the page's state is read
         off the DOM rather than asserted by whichever arm ran. */
      reconcileContractState();
    });

    const saveBtn = document.getElementById('contractSaveBtn');
    if (saveBtn) saveBtn.addEventListener('click', () => saveContract());

    const pdfInput = document.getElementById('contractPdfInput');
    if (pdfInput) pdfInput.addEventListener('change', uploadPdf);

    const perGigCb = document.getElementById('contractPerGigPdfCheck');
    if (perGigCb) perGigCb.addEventListener('change', () => {
      const desc = document.getElementById('perGigPdfDesc');
      if (desc) desc.style.display = perGigCb.checked ? '' : 'none';
      if (currentContract) saveContract();
    });

    document.querySelectorAll('.contract-placeholder-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        const targetId = btn.dataset.target || 'contractBuilderEditor';
        insertPlaceholder(btn.dataset.placeholder, targetId);
      });
    });
  }

  // ============================================
  // LOAD
  // ============================================
  // ============================================
  // CHECKBOX ENFORCEMENT — require contract selection
  // ============================================
  let _enforcing = false;

  function showContractWarning() {
    clearContractWarning();
    const reqRow = document.getElementById('contractRequireRow');
    if (!reqRow) return;
    const warn = document.createElement('div');
    warn.id = 'contractRequireWarning';
    warn.style.cssText = 'color:#ef4444; font-size:0.85rem; font-weight:600; margin-bottom:8px; padding:8px 12px; background:rgba(239,68,68,0.1); border:1px solid rgba(239,68,68,0.3); border-radius:8px;';
    /* Two reasons to be held here now, and the banner has to say WHICH:
       "choose a contract option" in front of four red-bordered name
       fields is a message that does not match the page. */
    const _missing = (typeof missingContactFields === 'function')
      ? missingContactFields() : [];
    const _typeSel = document.getElementById('contractType');
    warn.textContent = (!_typeSel || !_typeSel.value)
      ? '\u26a0 You must choose a contract option below to continue.'
      : '\u26a0 Contracts need a contact: fill in ' + _missing.join(', ')
        + ' below to continue.';
    reqRow.parentNode.insertBefore(warn, reqRow);
  }

  function clearContractWarning() {
    const warn = document.getElementById('contractRequireWarning');
    if (warn) warn.remove();
    const typeSelect = document.getElementById('contractType');
    if (typeSelect) typeSelect.style.border = '';
    /* The red borders go with the banner. Leaving them behind marks
       fields as wrong after the complaint they belong to is gone. */
    ['ccFirst', 'ccLast', 'ccEmail', 'ccPhone'].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.style.border = '';
    });
  }

  /* The four contact fields a contract prints, blank-checked.
   *
   * 2026-11-24, the owner: *"make these 4 fields required if contracts
   * are chosen. this way, we can't have a mistake and we revert to user
   * name and they didn't want that used, etc...don't let the page go
   * anywhere unless these 4 fields are filled out."*
   *
   * The server still falls a blank back to the account holder -- a
   * contract has to name a reachable human, and a signed agreement with
   * "Contact:" empty is worse than one naming the account. This makes
   * that fallback UNREACHABLE for a venue using contracts, rather than
   * removing it: the safety net stays, nobody lands on it by accident.
   */
  /* Declared ABOVE `missingContactFields`, which reads it: a `let` in the
     temporal dead zone throws rather than reading as false. */
  let _ccLoaded = false;

  const CC_FIELDS = [
    ['ccFirst', 'First Name'],
    ['ccLast', 'Last Name'],
    ['ccEmail', 'Email'],
    ['ccPhone', 'Phone'],
  ];

  function missingContactFields() {
    /* Only while the block is on screen. Contracts off means no contact
       to demand, and demanding one from a hidden block is a page that
       cannot be left for a reason nobody can see. */
    const block = document.getElementById('contractContactBlock');
    if (!block || block.style.display === 'none') return [];
    /* ...and NOT until the values have arrived.
     *
     * 2026-11-24, minutes after this shipped: *"i refreshed, now i can't
     * navigate anywhere."* `loadContractContact` is async. On a refresh
     * the block is revealed and the fields are still empty while the
     * fetch is in flight, so every field read as missing and the tab
     * guard locked the page before the prefill could land -- a venue
     * held hostage by four boxes that were about to fill themselves in.
     *
     * The guard is a safeguard against a venue LEAVING blanks, never
     * against the page still loading. */
    if (!_ccLoaded) return [];
    return CC_FIELDS.filter(([id]) => {
      const el = document.getElementById(id);
      return !el || !String(el.value || '').trim();
    }).map(([, label]) => label);
  }

  function isContractEnforcementNeeded() {
    const reqToggle = document.getElementById('contractRequireForBooking');
    const typeSelect = document.getElementById('contractType');
    if (!reqToggle || !reqToggle.checked) return false;
    // No contract type chosen -- the original rule.
    if (!typeSelect || !typeSelect.value) return true;
    // ...or a contract is chosen and its contact is incomplete.
    return missingContactFields().length > 0;
  }

  /* Mark the empty ones and say which, so "you cannot leave" is
     actionable rather than mysterious. */
  function flagMissingContactFields() {
    const missing = missingContactFields();
    CC_FIELDS.forEach(([id, label]) => {
      const el = document.getElementById(id);
      if (!el) return;
      el.style.border = missing.indexOf(label) >= 0
        ? '2px solid #ef4444' : '';
    });
    const msg = document.getElementById('ccMsg');
    if (msg && missing.length) {
      msg.style.color = '#fca5a5';
      msg.textContent = 'Contracts need ' + missing.join(', ')
        + ' before you can leave this tab.';
    }
    const first = missing.length
      ? document.getElementById(
          (CC_FIELDS.find(([, l]) => l === missing[0]) || [])[0])
      : null;
    if (first) first.focus();
    return missing;
  }

  /* Re-decide the page's state from what is actually on screen.
   *
   * 2026-11-24, the owner: *"if i clicked pdf contract, then closed the
   * file dialog without selecting anything, things went weird...just
   * make sure all the flow is correct with whatever user clicks."*
   *
   * The cancel path reverted the type to "" and deleted the contract but
   * left the Require box CHECKED, so enforcement was true and the page
   * locked -- with a banner asking for a contract option the venue had
   * just backed out of. Every other half-step had the same shape: each
   * branch set some of the state and decided enforcement for itself.
   *
   * So enforcement is DERIVED, once, from the DOM -- never set by the
   * branch that happened to run. Call this after anything that changes
   * the checkbox, the type or the contact fields.
   */
  function reconcileContractState() {
    if (isContractEnforcementNeeded()) {
      startEnforcement();
    } else {
      stopEnforcement();
    }
  }

  function startEnforcement() {
    if (_enforcing) return;
    _enforcing = true;
    showContractWarning();
    const typeSelect = document.getElementById('contractType');
    if (typeSelect) {
      typeSelect.style.border = '2px solid #ef4444';
      typeSelect.focus();
    }
  }

  function stopEnforcement() {
    _enforcing = false;
    clearContractWarning();
  }

  function toggleContractOptions(show) {
    const container = document.getElementById('contractOptionsContainer');
    if (container) container.style.display = show ? '' : 'none';
    /* And everything a chosen TYPE reveals, or those linger after the
       checkbox goes off: the type row hides and its PDF upload row, its
       builder and its auto-text panel stay on screen underneath, which
       reads as a contract still being configured. `showTypeSection('')`
       is the one function that already knows that whole list. */
    if (!show && typeof showTypeSection === 'function') showTypeSection('');
    /* The contact block rides the same switch (2026-11-24). Hooked HERE
       rather than at the six places that call this, because a reveal
       wired per call site is a reveal one of them forgets -- the owner
       asked for these fields "right below" the Require toggle, so they
       appear exactly when contract options do. */
    const cc = document.getElementById('contractContactBlock');
    if (cc) {
      cc.style.display = show ? '' : 'none';
      if (show) loadContractContact();
    }
  }

  // ============================================
  // THE CONTACT A CONTRACT PRINTS
  // ============================================
  //
  // 2026-11-24, the owner: *"Pre fill them with the master users' name,
  // email, phone. These are editable and should save if changed so they
  // always use this. Now, the User, like Brittney can feel sure their
  // name is never used. and the one place it could be used, they would
  // see it and be able to change it."*
  //
  // A contract is the only artist-facing surface that prints anything
  // from a venue user's account. The endpoint returns the EFFECTIVE
  // values -- what the signed document would actually say -- plus which
  // of them are still the account's, so the warning below is about the
  // real state rather than about emptiness.
  async function loadContractContact(force) {
    if (_ccLoaded && !force) return;
    const vid = venueId || window.venueId
      || new URLSearchParams(window.location.search).get('venue_id');
    if (!vid) return;
    try {
      const r = await window.apiGetSafe(
        '/api/venues/' + encodeURIComponent(vid) + '/contract-contact');
      const set = (id, v) => {
        const el = document.getElementById(id);
        if (el) el.value = v || '';
      };
      set('ccFirst', r.first);
      set('ccLast', r.last);
      set('ccEmail', r.email);
      set('ccPhone', r.phone);
      const warn = document.getElementById('ccFromAccount');
      if (warn) {
        /* Two different things this line may need to say.
         *
         * The owner's wording when the prefill came from the account.
         * CONDITIONAL, because once a venue has saved all four, "your
         * account ... are what contracts show right now" is no longer
         * true and a notice that contradicts the screen is worse than
         * none.
         *
         * And when a box is EMPTY after the prefill, the account has no
         * such value to fall back on -- which is the only way the
         * required-fields lock can hold a venue who has not cleared
         * anything themselves. Saying which field, and why it is blank,
         * is the difference between a form to fill in and a page that
         * will not let you leave for no visible reason. */
        const fa = r.from_account || {};
        const empties = [
          ['first', 'first name'], ['last', 'last name'],
          ['email', 'email'], ['phone', 'phone'],
        ].filter(([k]) => !String(r[k] || '').trim()).map(([, l]) => l);

        if (empties.length) {
          warn.textContent = 'Your account has no ' + empties.join(' or ')
            + ' on file, so there is nothing to prefill. Add '
            + (empties.length === 1 ? 'it' : 'them')
            + ' here \u2014 contracts need a contact.';
        } else if (fa.first || fa.last || fa.email || fa.phone) {
          warn.textContent = 'Your account name, email, phone are what '
            + 'contracts show right now. Change them here if you want to '
            + 'use different contact information.';
        } else {
          warn.textContent = '';
        }
      }
      _ccLoaded = true;
    } catch (e) {
      /* Quiet: the fields still carry whatever the page had, and the
         contract falls back to the account either way. */
    }
  }

  async function saveContractContact() {
    const vid = venueId || window.venueId
      || new URLSearchParams(window.location.search).get('venue_id');
    const btn = document.getElementById('ccSave');
    const msg = document.getElementById('ccMsg');
    const val = (id) => (document.getElementById(id) || {}).value || '';
    const say = (t, bad) => {
      if (msg) {
        msg.textContent = t;
        msg.style.color = bad ? '#fca5a5' : '#6ee7b7';
      }
    };
    if (!vid) return say('No venue.', true);
    if (btn) btn.disabled = true;
    say('Saving\u2026');
    try {
      await window.apiPutSafe('/api/venues/' + encodeURIComponent(vid), {
        contract_contact_first: val('ccFirst'),
        contract_contact_last: val('ccLast'),
        contract_contact_email: val('ccEmail'),
        contract_contact_phone: val('ccPhone'),
      });
      /* Re-read rather than trust the echo: the server falls each blank
         value back to the account, and the venue needs to see that --
         clearing a field does not make a contract print nothing. */
      await loadContractContact(true);
      say('Saved. Contracts will use this.');
    } catch (e) {
      say((e && e.message) || 'Could not save.', true);
    }
    if (btn) btn.disabled = false;
  }

  // ============================================
  // TAB SWITCH INTERCEPTION
  // ============================================
  function installTabGuard() {
    if (window._contractTabGuardInstalled) return;
    window._contractTabGuardInstalled = true;

    // Block main tab switching
    const realSwitchTab = window.switchTab;
    window.switchTab = function(tabName, button) {
      if (isContractEnforcementNeeded()) {
        flagMissingContactFields();
        scrollToContractWarning();
        return; // block the switch
      }
      if (realSwitchTab) realSwitchTab(tabName, button);
    };

    // Block legal sub-tab switching (Executed Contracts, Tax Settings)
    const realSwitchLegalSubtab = window.switchLegalSubtab;
    window.switchLegalSubtab = function(name, btn) {
      if (isContractEnforcementNeeded()) {
        flagMissingContactFields();
        scrollToContractWarning();
        return; // block the switch
      }
      if (realSwitchLegalSubtab) realSwitchLegalSubtab(name, btn);
    };

    // Also intercept link clicks that navigate away
    document.addEventListener('click', function(e) {
      if (!isContractEnforcementNeeded()) return;
      const link = e.target.closest('a[href]');
      if (link && link.href && !link.href.startsWith('#') && !link.href.startsWith('javascript')) {
        e.preventDefault();
        e.stopPropagation();
        scrollToContractWarning();
      }
    }, true);
  }

  function scrollToContractWarning() {
    showContractWarning();
    const typeSelect = document.getElementById('contractType');
    if (typeSelect) {
      typeSelect.style.border = '2px solid #ef4444';
      typeSelect.focus();
      typeSelect.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  }

  // ============================================
  // LOAD / RENDER
  // ============================================
  async function loadContracts() {
    try {
      const res = await fetch(`/api/venues/${venueId}/contracts`, { credentials: 'include' });
      if (!res.ok) return;
      allContracts = await res.json();
      currentContract = allContracts.find(c => c.is_active) || null;
      renderContractState();
    } catch (e) {
      console.error('Load contracts:', e);
    }
  }

  // ============================================
  // RENDER
  // ============================================
  function renderContractState() {
    const typeSelect = document.getElementById('contractType');
    const reqToggle = document.getElementById('contractRequireForBooking');
    const builderSection = document.getElementById('contractBuilderSection');
    const autoSection = document.getElementById('contractAutoSection');
    const statusEl = document.getElementById('contractStatus');
    const pdfUploadRow = document.getElementById('contractPdfUploadRow');
    const pdfFileRow = document.getElementById('contractPdfFileRow');

    // Hide all type sections
    if (builderSection) builderSection.style.display = 'none';
    if (autoSection) autoSection.style.display = 'none';
    if (pdfUploadRow) pdfUploadRow.style.display = 'none';
    if (pdfFileRow) pdfFileRow.style.display = 'none';

    if (currentContract) {
      if (typeSelect) typeSelect.value = currentContract.contract_type;
      if (reqToggle) reqToggle.checked = !!currentContract.require_for_booking;
      /* Follow the CHECKBOX, not merely "a contract exists" (2026-11-24).
       *
       * The comment this replaces assumed the two were the same thing.
       * They are not: a venue can hold a contract with
       * `require_for_booking = 0`, and that venue got an UNCHECKED box
       * above a VISIBLE type dropdown -- which is exactly what the owner
       * saw. *"contract type pulldown shouldn't be visible unless the
       * checkbox is clicked for Require artist to sign...it is
       * showing."*
       *
       * Ticking the box brings it back, so nothing is unreachable. */
      /* Shown whenever there IS a contract to look at, which is the
         original behavior -- the owner, on the stricter version: *"that's
         fine if it's visible."* Hiding the type of a contract a venue
         already holds would make its configuration unreachable without
         ticking a box, which is a worse surprise than a visible
         dropdown. The checkbox-off path still hides it, via the
         container id that function had always looked for and never
         found. */
      toggleContractOptions(true);
      
      // Per-gig PDF checkbox
      const perGigCb = document.getElementById('contractPerGigPdfCheck');
      const perGigDesc = document.getElementById('perGigPdfDesc');
      if (perGigCb) {
        perGigCb.checked = !!currentContract.per_gig_pdf;
        if (perGigDesc) perGigDesc.style.display = perGigCb.checked ? '' : 'none';
      }

      showTypeSection(currentContract.contract_type);

      if (currentContract.contract_type === 'pdf_upload') {
        renderPdfState();
      } else if (currentContract.contract_type === 'custom_builder') {
        const editor = document.getElementById('contractBuilderEditor');
        if (editor) editor.value = currentContract.contract_body || '';
        renderBuilderFieldsList();
      } else if (currentContract.contract_type === 'auto_generated') {
        const editor = document.getElementById('contractAutoEditor');
        if (editor) {
          if (currentContract.contract_body && currentContract.contract_body.trim().length > 100) {
            editor.value = currentContract.contract_body;
          } else if (!_skipAutoOnRender) {
            loadAutoText();
          }
        }
      }

      if (statusEl) {
        statusEl.textContent = '\u2713 Contract active';
        statusEl.style.color = '#22c55e';
      }
    } else {
      if (typeSelect) typeSelect.value = '';
      if (reqToggle) reqToggle.checked = false;
      // Hide options container when no contract
      toggleContractOptions(false);
      if (statusEl) {
        statusEl.textContent = 'No contract set up';
        statusEl.style.color = 'var(--text-gray)';
      }
    }
  }

  function showTypeSection(type) {
    const builderSection = document.getElementById('contractBuilderSection');
    const autoSection = document.getElementById('contractAutoSection');
    const saveBtn = document.getElementById('contractSaveBtn');
    const viewBtn = document.getElementById('contractViewBtn');
    const pdfUploadRow = document.getElementById('contractPdfUploadRow');
    const pdfFileRow = document.getElementById('contractPdfFileRow');
    const perGigRow = document.getElementById('contractPerGigPdf');

    if (builderSection) builderSection.style.display = 'none';
    if (autoSection) autoSection.style.display = 'none';
    if (pdfUploadRow) pdfUploadRow.style.display = 'none';
    if (pdfFileRow) pdfFileRow.style.display = 'none';
    if (perGigRow) perGigRow.style.display = 'none';

    // Save + View buttons: show for builder and auto, hide for pdf and none
    const showBtns = (type === 'custom_builder' || type === 'auto_generated');
    if (saveBtn) saveBtn.style.display = showBtns ? '' : 'none';
    if (viewBtn) viewBtn.style.display = showBtns ? '' : 'none';

    if (type === 'pdf_upload') {
      // Show per-gig PDF option
      if (perGigRow) perGigRow.style.display = '';
      // If PDF already uploaded, show file row (with Replace button); hide upload button
      // If no PDF yet, show upload button
      const hasPdf = currentContract && currentContract.pdf_file_path;
      if (hasPdf) {
        if (pdfFileRow) pdfFileRow.style.display = '';
        if (pdfUploadRow) pdfUploadRow.style.display = 'none';
      } else {
        if (pdfUploadRow) pdfUploadRow.style.display = '';
      }
    }
    if (type === 'custom_builder' && builderSection) builderSection.style.display = '';
    if (type === 'auto_generated' && autoSection) autoSection.style.display = '';
  }

  function renderPdfState() {
    const pdfStatus = document.getElementById('contractPdfStatus');
    const pdfFileRow = document.getElementById('contractPdfFileRow');
    const pdfUploadRow = document.getElementById('contractPdfUploadRow');
    if (!pdfStatus) return;

    if (currentContract && currentContract.pdf_file_path) {
      if (pdfFileRow) pdfFileRow.style.display = '';
      if (pdfUploadRow) pdfUploadRow.style.display = 'none';
      const fullPath = currentContract.pdf_file_path;
      const displayName = currentContract.name || fullPath.split('/').pop() || 'contract.pdf';
      const uploadDate = currentContract.updated_at
        ? parseUTC(currentContract.updated_at).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
        : '';

      // Audit fix (May 2026 part 8): escape every interpolation. fullPath comes
      // from server but goes into href; displayName is venue-supplied (the
      // contract template name).
      const _ec = (typeof esc === 'function' ? esc : s => String(s||'').replace(/[<>&"']/g, c => ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'}[c])));
      const _ea = (typeof escAttr === 'function' ? escAttr : _ec);
      pdfStatus.innerHTML = `
        <div style="display:flex; align-items:center; gap:16px; padding:10px 14px; background:rgba(255,255,255,0.03); border:1px solid var(--border); border-radius:8px; flex-wrap:wrap;">
          <a href="${_ea(fullPath)}" target="_blank" style="color:var(--cyan); font-size:0.85rem; text-decoration:none; border-bottom:1px solid rgba(6,182,212,0.3); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; max-width:280px;" title="${_ea(displayName)}">\u{1F4C4} ${_ec(displayName)}</a>
          <span style="font-size:0.75rem; color:var(--text-gray); white-space:nowrap;">${_ec(uploadDate)}</span>
          <div style="display:flex; gap:8px; margin-left:auto;">
            <button class="btn ghost" onclick="window.venueContracts.openRename()" style="padding:4px 12px; font-size:0.75rem;">Rename</button>
            <button class="btn ghost" onclick="document.getElementById('contractPdfInput').click()" style="padding:4px 12px; font-size:0.75rem;">Replace</button>
            <button class="btn ghost" onclick="window.venueContracts.removePdf()" style="padding:4px 12px; font-size:0.75rem; color:#ef4444; border-color:rgba(239,68,68,0.3);">Remove</button>
          </div>
        </div>`;
    } else {
      if (pdfFileRow) pdfFileRow.style.display = 'none';
      if (pdfUploadRow) pdfUploadRow.style.display = '';
      pdfStatus.innerHTML = '';
    }
  }

  function renderBuilderFieldsList() {
    const el = document.getElementById('contractBuilderFieldsList');
    if (!el) return;
    let fields = [];
    try {
      fields = currentContract && currentContract.custom_fields ? JSON.parse(currentContract.custom_fields) : [];
    } catch (e) { fields = []; }
    if (fields.length === 0) {
      el.innerHTML = '<p style="font-size:0.8rem; color:var(--text-gray);">Use the placeholder buttons above to insert fillable fields into your contract text.</p>';
    } else {
      el.innerHTML = `<p style="font-size:0.8rem; color:var(--text-gray);">Custom fields: ${fields.map(f => `<code style="background:#1e293b; padding:2px 6px; border-radius:4px; font-size:0.75rem;">{{${esc(f)}}}</code>`).join(', ')}</p>`;
    }
  }

  // ============================================
  // EVENTS
  // ============================================
  async function onTypeChange() {
    const typeSelect = document.getElementById('contractType');
    const type = typeSelect ? typeSelect.value : '';

    if (!type) {
      if (currentContract) await deleteContract(true);
      showTypeSection('');
      /* Derived, not assumed: with the box still ticked this correctly
         asks for a type again, and with it unticked it clears. */
      reconcileContractState();
      return;
    }

    // Create or update the contract record
    if (currentContract && currentContract.contract_type !== type) {
      currentContract.contract_type = type;
      if (type === 'auto_generated') {
        currentContract.contract_body = '';
      }
      await saveContract(true);
    } else if (!currentContract) {
      await saveContract(true);
    }

    // Refresh from server — skip auto-fetch since we handle it explicitly below
    _skipAutoOnRender = true;
    await loadContracts();
    _skipAutoOnRender = false;

    showTypeSection(type);

    // For auto-generated, ALWAYS fetch fresh text from server
    if (type === 'auto_generated') {
      _autoLoading = false; // reset flag in case renderContractState set it
      await loadAutoText();
    }

    /* Whatever branch ran above, the page's state is decided here and
       only here. */
    reconcileContractState();

    /* pdf_upload: open the file browser as a convenience, and do NOT
       undo anything if the venue cancels it.
     *
     * 2026-11-24, the owner: *"if i choose upload pdf contract option,
     * file browser dialog opens, if i just cancel that, and not select a
     * pdf contract on my hard drive, when i close the dialog, the page
     * goes back to the start with Require artist to sign...unchecked. it
     * should stay on the page and user should click the 'upload Contract
     * PDF' text to open the file browser dialog again."*
     *
     * What used to be here tried to DETECT the cancel -- a `fileSelected`
     * flag, a 200ms timer to open the dialog, a window `focus` listener,
     * and a 500ms timer inside that -- and on cancel it blanked the type,
     * deleted the contract and reset the section. Three timers deciding
     * that somebody had changed their mind, when they had only closed a
     * dialog.
     *
     * None of it is needed. `showTypeSection('pdf_upload')` has already
     * put the "UPLOAD CONTRACT PDF" text on screen, so cancelling leaves
     * the venue exactly where they were with an obvious way to try
     * again. A pdf_upload contract with no file yet is a real state the
     * venue can come back to, not a mistake to roll back. */
    if (type === 'pdf_upload' && !(currentContract && currentContract.pdf_file_path)) {
      const pdfInput = document.getElementById('contractPdfInput');
      if (pdfInput) {
        pdfInput.value = '';
        setTimeout(() => pdfInput.click(), 200);
      }
    }
  }

  function insertPlaceholder(placeholder, targetId) {
    const editor = document.getElementById(targetId);
    if (!editor) return;
    const tag = `{{${placeholder}}}`;
    const start = editor.selectionStart;
    const end = editor.selectionEnd;
    const text = editor.value;
    editor.value = text.substring(0, start) + tag + text.substring(end);
    editor.selectionStart = editor.selectionEnd = start + tag.length;
    editor.focus();
  }

  // ============================================
  // SAVE
  // ============================================
  async function saveContract(skipReload) {
    const typeSelect = document.getElementById('contractType');
    const type = typeSelect ? typeSelect.value : '';
    if (!type) return;

    const reqToggle = document.getElementById('contractRequireForBooking');
    const perGigCb = document.getElementById('contractPerGigPdfCheck');

    const payload = {
      contract_type: type,
      name: (currentContract && currentContract.name) ? currentContract.name : formatContractName('Standard Contract'),
      require_for_booking: reqToggle ? reqToggle.checked : false,
      per_gig_pdf: (perGigCb && type === 'pdf_upload') ? perGigCb.checked : false,
    };

    if (type === 'custom_builder') {
      const editor = document.getElementById('contractBuilderEditor');
      payload.contract_body = editor ? editor.value : '';
      const matches = payload.contract_body.match(/\{\{(\w+)\}\}/g) || [];
      const standardFields = ['artist_name', 'artist_email', 'artist_phone', 'artist_city', 'artist_state',
                              'artist_contact_name', 'venue_name', 'venue_address', 'venue_city', 'venue_state',
                              'gig_date', 'gig_start_time', 'gig_end_time', 'gig_pay', 'gig_title'];
      payload.custom_fields = [...new Set(matches.map(m => m.replace(/[{}]/g, '')).filter(f => !standardFields.includes(f)))];
    } else if (type === 'auto_generated') {
      const editor = document.getElementById('contractAutoEditor');
      payload.contract_body = editor ? editor.value : '';
    }

    showContractMsg('Saving...', 'var(--text-gray)');

    try {
      let res;
      if (currentContract && currentContract.id) {
        res = await fetch(`/api/venues/${venueId}/contracts/${currentContract.id}`, {
          method: 'PUT', credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
      } else {
        res = await fetch(`/api/venues/${venueId}/contracts`, {
          method: 'POST', credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
      }

      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Save failed');
      }

      const data = await res.json();
      showContractMsg('\u2713 Saved', '#22c55e');

      if (!currentContract || !currentContract.id) {
        currentContract = { id: data.contract_id || data.id, contract_type: type, ...payload };
      } else {
        // Update local state
        Object.assign(currentContract, payload);
      }

      // Refresh from server unless caller says skip
      if (!skipReload) {
        try {
          const res2 = await fetch(`/api/venues/${venueId}/contracts`, { credentials: 'include' });
          if (res2.ok) {
            allContracts = await res2.json();
            currentContract = allContracts.find(c => c.is_active) || currentContract;
          }
        } catch (e) {}
      }
    } catch (e) {
      console.error('Save contract:', e);
      showContractMsg('\u2717 ' + e.message, '#ef4444');
    }
  }

  // ============================================
  // DELETE
  // ============================================
  async function deleteContract(silent) {
    if (!currentContract) return;
    if (!silent && !confirm('Remove this contract template? Artists will no longer see a contract when booking.')) return;

    try {
      const res = await fetch(`/api/venues/${venueId}/contracts/${currentContract.id}`, {
        method: 'DELETE', credentials: 'include'
      });
      if (!res.ok) throw new Error(await window.gfErrText?.(res, 'Delete failed') || 'Delete failed');
      currentContract = null;
      _autoLoading = false;
      if (!silent) showContractMsg('Contract removed', '#22c55e');
      await loadContracts();
    } catch (e) {
      console.error('Delete contract:', e);
      if (!silent) showContractMsg('\u2717 ' + ((e && e.message) || 'Delete failed'), '#ef4444');
    }
  }

  // ============================================
  // REMOVE CONTRACT — styled modal
  // ============================================
  function removePdf() {
    if (!currentContract) return;
    const overlay = document.getElementById('contractRemoveOverlay');
    if (overlay) overlay.style.display = 'flex';
  }

  function closeRemove() {
    const overlay = document.getElementById('contractRemoveOverlay');
    if (overlay) overlay.style.display = 'none';
  }

  async function confirmRemove() {
    closeRemove();
    if (!currentContract) return;

    showContractMsg('Removing...', 'var(--text-gray)');
    try {
      const res = await fetch(`/api/venues/${venueId}/contracts/${currentContract.id}`, {
        method: 'DELETE', credentials: 'include'
      });
      if (!res.ok) throw new Error(await window.gfErrText?.(res, 'Remove failed') || 'Remove failed');
      currentContract = null;
      // Reset UI to "None" state
      const typeSelect = document.getElementById('contractType');
      if (typeSelect) typeSelect.value = '';
      const reqToggle = document.getElementById('contractRequireForBooking');
      if (reqToggle) reqToggle.checked = false;
      toggleContractOptions(false);
      showTypeSection('');
      showContractMsg('✓ Contract removed', '#22c55e');
      await loadContracts();
    } catch (e) {
      console.error('Remove PDF:', e);
      showContractMsg('✗ ' + ((e && e.message) || 'Remove failed'), '#ef4444');
    }
  }

  // ============================================
  // PDF UPLOAD
  // ============================================
  async function uploadPdf() {
    const input = document.getElementById('contractPdfInput');
    if (!input || !input.files.length) return;

    const file = input.files[0];
    const rawFileName = file.name.replace(/\.pdf$/i, '');
    const contractName = formatContractName(rawFileName);

    if (!currentContract || !currentContract.id) {
      const reqToggle = document.getElementById('contractRequireForBooking');
      const payload = {
        contract_type: 'pdf_upload',
        name: contractName,
        require_for_booking: reqToggle ? reqToggle.checked : false,
      };
      showContractMsg('Creating contract...', 'var(--text-gray)');
      try {
        const createRes = await fetch(`/api/venues/${venueId}/contracts`, {
          method: 'POST', credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
        if (!createRes.ok) throw new Error(await window.gfErrText?.(createRes, 'Create failed') || 'Create failed');
        const data = await createRes.json();
        currentContract = { id: data.contract_id || data.id, contract_type: 'pdf_upload', name: contractName };
      } catch (e) {
        showContractMsg('\u2717 ' + e.message, '#ef4444');
        input.value = '';
        return;
      }
    } else {
      try {
        await fetch(`/api/venues/${venueId}/contracts/${currentContract.id}`, {
          method: 'PUT', credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: contractName })
        });
      } catch (e) {}
    }

    const formData = new FormData();
    formData.append('file', file);

    showContractMsg('Uploading PDF...', 'var(--text-gray)');

    try {
      const res = await fetch(`/api/venues/${venueId}/contracts/${currentContract.id}/upload-pdf`, {
        method: 'POST', credentials: 'include', body: formData
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Upload failed');
      }
      showContractMsg('\u2713 PDF uploaded', '#22c55e');
      input.value = '';
      await loadContracts();
    } catch (e) {
      console.error('Upload PDF:', e);
      showContractMsg('\u2717 ' + e.message, '#ef4444');
      input.value = '';
    }
  }

  // ============================================
  // AUTO-GENERATED — Fetch full contract text from server
  // ============================================
  async function loadAutoText() {
    if (_autoLoading) return;
    _autoLoading = true;

    const editor = document.getElementById('contractAutoEditor');
    if (!editor) { _autoLoading = false; return; }

    editor.value = 'Generating contract from your venue profile...';
    editor.disabled = true;

    try {
      const res = await fetch(`/api/venues/${venueId}/contracts/auto-preview`, { credentials: 'include' });
      if (!res.ok) throw new Error('Failed to generate contract');
      const data = await res.json();
      const text = data.contract_text || '';
      editor.value = text;
      editor.disabled = false;

      // Auto-save the generated text so it persists
      if (currentContract && currentContract.id && text) {
        try {
          await fetch(`/api/venues/${venueId}/contracts/${currentContract.id}`, {
            method: 'PUT', credentials: 'include',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ contract_body: text })
          });
          currentContract.contract_body = text;
          showContractMsg('\u2713 Contract generated & saved', '#22c55e');
        } catch (e) {}
      }
    } catch (e) {
      editor.value = 'Error generating contract: ' + e.message + '\n\nPlease ensure your venue profile is set up, then try selecting Auto-Generated again.';
      editor.disabled = false;
    }
    _autoLoading = false;
  }

  // ============================================
  // RESET TO DEFAULT — use styled modal
  // ============================================
  function resetToDefault() {
    const overlay = document.getElementById('contractRestoreOverlay');
    if (overlay) overlay.style.display = 'flex';
  }

  function closeRestore() {
    const overlay = document.getElementById('contractRestoreOverlay');
    if (overlay) overlay.style.display = 'none';
  }

  async function confirmRestore() {
    closeRestore();
    _autoLoading = false;
    await loadAutoText();
  }

  // ============================================
  // VIEW CONTRACT MODAL
  // ============================================
  function viewContract() {
    const overlay = document.getElementById('contractViewOverlay');
    const body = document.getElementById('contractViewBody');
    if (!overlay || !body) { console.error('View modal elements not found'); return; }

    let text = '';
    // Use dropdown type as fallback if currentContract not set
    const typeSelect = document.getElementById('contractType');
    const type = (currentContract && currentContract.contract_type) || (typeSelect ? typeSelect.value : '');

    if (type === 'auto_generated') {
      const editor = document.getElementById('contractAutoEditor');
      text = editor ? editor.value : '';
    } else if (type === 'custom_builder') {
      const editor = document.getElementById('contractBuilderEditor');
      text = editor ? editor.value : '';
    }

    if (!text.trim()) {
      text = '(No contract text to preview. Write or generate your contract first.)';
    }

    // Render with placeholders highlighted
    const escaped = text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    const highlighted = escaped.replace(/\{\{(\w+)\}\}/g, '<span style="background:rgba(139,92,246,0.25); color:#a78bfa; padding:1px 4px; border-radius:3px;">{{$1}}</span>');
    body.innerHTML = highlighted;
    overlay.style.display = 'flex';
  }

  function closeView() {
    const overlay = document.getElementById('contractViewOverlay');
    if (overlay) overlay.style.display = 'none';
  }

  // ============================================
  // EXECUTED CONTRACTS LIST (venue side)
  // ============================================
  let _venueExecContracts = [];
  let _venueExecPage = 1;
  const _execPerPage = 20;
  let _venueExecFilter = 'all'; // 'all' = show everything, 'pending' = upcoming, 'completed' = past
  let _venueExecSort = { col: 'gig_date', dir: -1 }; // -1 = desc (most recent first), 1 = asc
  function setExecFilter(value) {
    _venueExecFilter = value || 'all';
    _venueExecPage = 1;
    renderVenueExecutedContracts();
  }
  async function loadVenueExecutedContracts() {
    const listEl = document.getElementById('venueExecutedContractsList');
    if (!listEl) return;

    const vid = venueId || window.venueId || new URLSearchParams(window.location.search).get('venue_id');
    if (!vid) { listEl.innerHTML = '<p style="color:var(--text-muted); font-size:0.85rem;">No venue ID.</p>'; return; }

    try {
      const res = await fetch(`/api/venues/${vid}/gig-contracts`, { credentials: 'include' });
      if (!res.ok) throw new Error('Failed');
      _venueExecContracts = await res.json();
      _venueExecPage = 1;
      renderVenueExecutedContracts();
    } catch (e) {
      listEl.innerHTML = '<p style="color:var(--text-muted); font-size:0.85rem;">Unable to load executed contracts.</p>';
    }
  }

  function execSortBy(col) {
    if (_venueExecSort.col === col) _venueExecSort.dir *= -1;
    else {
      _venueExecSort.col = col;
      // For Date, default new clicks to most-recent-first (desc) since
      // that's what venues care about by default. All other text
      // columns default to A→Z (asc).
      _venueExecSort.dir = col === 'gig_date' ? -1 : 1;
    }
    _venueExecPage = 1;
    renderVenueExecutedContracts();
  }

  function renderVenueExecutedContracts() {
    const listEl = document.getElementById('venueExecutedContractsList');
    const pagEl = document.getElementById('venueExecutedContractsPagination');
    if (!listEl) return;
    const filterEl = document.getElementById('venueExecContractsFilter');
    if (filterEl) filterEl.value = _venueExecFilter;

    // The VIEWER's today, not UTC's (2026-11-30). This splits Pending
    // from Completed, so a UTC rollover moved tonight's contract into
    // Completed hours before the act played.
    const today = (typeof gfToday === 'function')
      ? gfToday() : new Date().toISOString().slice(0, 10);
    let filtered = _venueExecContracts.filter(c => {
      const d = (c.gig_date || '').slice(0, 10);
      if (_venueExecFilter === 'pending') return d >= today;
      if (_venueExecFilter === 'completed') return d < today;
      return true;
    });
    const sortCol = _venueExecSort.col;
    const sortDir = _venueExecSort.dir;
    filtered.sort((a, b) => {
      let va = a[sortCol]; let vb = b[sortCol];
      if (sortCol === 'gig_date') { va = va || ''; vb = vb || ''; return sortDir * (va.localeCompare(vb)); }
      if (sortCol === 'display_name') {
        const an = (a.venue_name || '') + (a.artist_name || '') + (a.gig_date || '');
        const bn = (b.venue_name || '') + (b.artist_name || '') + (b.gig_date || '');
        return sortDir * (an.localeCompare(bn));
      }
      if (sortCol === 'artist_name') { va = (a.artist_name || ''); vb = (b.artist_name || ''); return sortDir * (va.localeCompare(vb)); }
      if (sortCol === 'status') { va = (a.status || ''); vb = (b.status || ''); return sortDir * (va.localeCompare(vb)); }
      return 0;
    });

    if (filtered.length === 0) {
      listEl.innerHTML = '<p style="color:var(--text-muted); font-size:0.85rem;">No contracts found.</p>';
      if (pagEl) pagEl.style.display = 'none';
      return;
    }

    const totalPages = Math.ceil(filtered.length / _execPerPage);
    const start = (_venueExecPage - 1) * _execPerPage;
    const pageItems = filtered.slice(start, start + _execPerPage);

    const arrow = (col) => _venueExecSort.col === col ? (_venueExecSort.dir === 1 ? ' ↑' : ' ↓') : '';
    const hdrStyle = 'padding:10px 12px; font-weight:600; font-size:0.8rem; color:var(--text-gray); cursor:pointer; user-select:none; border-bottom:1px solid var(--border);';
    let tableHtml = `
      <table style="width:100%; border-collapse:collapse;">
        <thead>
          <tr>
            <th style="${hdrStyle} text-align:left;" onclick="window.venueContracts.execSortBy('display_name')">Contract Name${arrow('display_name')}</th>
            <th style="${hdrStyle} text-align:left;" onclick="window.venueContracts.execSortBy('artist_name')">Artist Name${arrow('artist_name')}</th>
            <th style="${hdrStyle} text-align:left;" onclick="window.venueContracts.execSortBy('gig_date')">Date${arrow('gig_date')}</th>
            <th style="${hdrStyle} text-align:left;" onclick="window.venueContracts.execSortBy('status')">Status${arrow('status')}</th>
            <th style="${hdrStyle} text-align:right;">Download</th>
          </tr>
        </thead>
        <tbody>`;

    pageItems.forEach(c => {
      const date = c.gig_date || '';
      let fmtDate = '';
      if (date) {
        const parts = date.split('-');
        if (parts.length === 3) {
          const d = new Date(parseInt(parts[0]), parseInt(parts[1]) - 1, parseInt(parts[2]));
          fmtDate = d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
        } else {
          fmtDate = new Date(date).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
        }
      }
      const artistName = c.artist_name || 'Unknown Artist';
      const gigTitle = c.gig_title || 'Gig';
      const venueName = c.venue_name || 'Venue';
      let displayName = '';
      if (date && venueName && artistName) {
        const parts = date.split('-');
        const dateStr = parts.length === 3 ? parts[0] + '_' + parts[1] + '_' + parts[2] : '';
        const venueSafe = venueName.replace(/\s+/g, '').replace(/[^a-zA-Z0-9]/g, '').substring(0, 60);
        const artistSafe = artistName.replace(/\s+/g, '').replace(/[^a-zA-Z0-9]/g, '').substring(0, 60);
        if (dateStr && venueSafe && artistSafe) displayName = dateStr + '_' + venueSafe + '_' + artistSafe;
      }
      if (!displayName) displayName = c.template_name || (artistName + ' — ' + gigTitle);
      if (c.status === 'cancelled' && !displayName.includes('_CANCELLED')) displayName += '_CANCELLED';

      let statusBadge = '';
      if (c.status === 'fully_signed') {
        statusBadge = '<span style="font-size:0.7rem; padding:2px 8px; border-radius:4px; background:rgba(34,197,94,0.15); color:#22c55e; white-space:nowrap;">Fully Signed</span>';
      } else if (c.status === 'artist_signed') {
        statusBadge = '<span style="font-size:0.7rem; padding:2px 8px; border-radius:4px; background:rgba(234,179,8,0.15); color:#eab308; white-space:nowrap;">Awaiting Countersign</span>';
      } else if (c.status === 'venue_signed') {
        statusBadge = '<span style="font-size:0.7rem; padding:2px 8px; border-radius:4px; background:rgba(234,179,8,0.15); color:#eab308; white-space:nowrap;">Awaiting Artist</span>';
      } else if (c.status === 'cancelled') {
        statusBadge = '<span style="font-size:0.7rem; padding:2px 8px; border-radius:4px; background:rgba(239,68,68,0.15); color:#ef4444; white-space:nowrap;">Cancelled</span>';
      } else if (c.status === 'expired') {
        statusBadge = '<span style="font-size:0.7rem; padding:2px 8px; border-radius:4px; background:rgba(107,114,128,0.15); color:#9ca3af; white-space:nowrap;">Expired</span>';
      } else {
        statusBadge = '<span style="font-size:0.7rem; padding:2px 8px; border-radius:4px; background:rgba(239,68,68,0.15); color:#ef4444; white-space:nowrap;">Pending</span>';
      }

      // Audit fix (May 2026 part 8): escape user-controlled fields + clamp ids.
      const _ec = (typeof esc === 'function' ? esc : s => String(s||'').replace(/[<>&"']/g, ch => ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'}[ch])));
      const _ea = (typeof escAttr === 'function' ? escAttr : _ec);
      const _cid = parseInt(c.id, 10) || 0;
      const _aid = parseInt(c.artist_id, 10) || 0;
      // Only accept relative app paths or https URLs for the PDF link.
      const _isSafePdf = u => { const t = String(u||'').trim(); return t.startsWith('/') || /^https?:\/\//i.test(t); };
      let downloadBtn = '';
      if (c.signed_pdf_path && _isSafePdf(c.signed_pdf_path)) {
        downloadBtn = `<a href="${_ea(c.signed_pdf_path)}" download style="color:var(--cyan); font-size:0.75rem;">Download</a>`;
      } else if (c.pdf_file_path && _isSafePdf(c.pdf_file_path)) {
        downloadBtn = `<a href="${_ea(c.pdf_file_path)}" download style="color:var(--cyan); font-size:0.75rem;">Download</a>`;
      } else {
        downloadBtn = `<a href="#" onclick="window.venueContracts.downloadDigitalContract(${_cid});return false;" style="color:var(--cyan); font-size:0.75rem; cursor:pointer;">Download</a>`;
      }

      tableHtml += `
        <tr style="border-bottom:1px solid var(--border);">
          <td style="padding:10px 12px; font-size:0.85rem; color:var(--text-primary); overflow:hidden; text-overflow:ellipsis; max-width:280px;" title="${_ea(displayName)}">${_ec(displayName)}</td>
          <td style="padding:10px 12px; font-size:0.85rem; color:var(--text-gray);">${_aid ? `<a href="/app/artist-profile.html?artist_id=${_aid}" target="_blank" style="color:var(--accent-cyan,#06b6d4); text-decoration:none;" onmouseover="this.style.textDecoration='underline'" onmouseout="this.style.textDecoration='none'">${_ec(artistName)}</a>` : _ec(artistName)}</td>
          <td style="padding:10px 12px; font-size:0.85rem; color:var(--text-gray); white-space:nowrap;">${_ec(fmtDate)}</td>
          <td style="padding:10px 12px;">${statusBadge}</td>
          <td style="padding:10px 12px; text-align:right;">${downloadBtn}</td>
        </tr>`;
    });

    tableHtml += '</tbody></table>';
    listEl.innerHTML = tableHtml;

    if (pagEl) {
      if (totalPages <= 1) {
        pagEl.style.display = 'none';
      } else {
        pagEl.style.display = 'flex';
        let pagHtml = '';
        pagHtml += `<button class="btn ghost" onclick="window.venueContracts.execGoPage(${_venueExecPage - 1})" style="padding:4px 10px; font-size:0.75rem;" ${_venueExecPage <= 1 ? 'disabled' : ''}>← Prev</button>`;
        pagHtml += `<span style="font-size:0.8rem; color:var(--text-gray);">Page ${_venueExecPage} of ${totalPages}</span>`;
        pagHtml += `<button class="btn ghost" onclick="window.venueContracts.execGoPage(${_venueExecPage + 1})" style="padding:4px 10px; font-size:0.75rem;" ${_venueExecPage >= totalPages ? 'disabled' : ''}>Next →</button>`;
        pagEl.innerHTML = pagHtml;
      }
    }
  }

  function execGoPage(page) {
    const totalPages = Math.ceil(_venueExecContracts.length / _execPerPage);
    if (page < 1 || page > totalPages) return;
    _venueExecPage = page;
    renderVenueExecutedContracts();
  }

  // ============================================
  // RENAME MODAL
  // ============================================
  function openRename() {
    const overlay = document.getElementById('contractRenameOverlay');
    const input = document.getElementById('contractRenameInput');
    if (!overlay || !input) return;
    input.value = (currentContract && currentContract.name) || '';
    overlay.style.display = 'flex';
    setTimeout(() => input.focus(), 50);
  }

  function closeRename() {
    const overlay = document.getElementById('contractRenameOverlay');
    if (overlay) overlay.style.display = 'none';
  }

  async function saveRename() {
    if (!currentContract) return;
    const input = document.getElementById('contractRenameInput');
    const rawName = input ? input.value.trim() : '';
    if (!rawName) return;
    const newName = formatContractName(rawName);

    showContractMsg('Renaming...', 'var(--text-gray)');
    try {
      const res = await fetch(`/api/venues/${venueId}/contracts/${currentContract.id}`, {
        method: 'PUT', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: newName })
      });
      if (!res.ok) throw new Error(await window.gfErrText?.(res, 'Rename failed') || 'Rename failed');
      showContractMsg('\u2713 Renamed', '#22c55e');
      closeRename();
      await loadContracts();
    } catch (e) {
      showContractMsg('\u2717 ' + e.message, '#ef4444');
    }
  }

  // ============================================
  // HELPERS
  // ============================================
  function showContractMsg(msg, color) {
    const el = document.getElementById('contractSaveStatus');
    if (!el) return;
    el.textContent = msg;
    el.style.color = color || '#22c55e';
    el.style.opacity = '1';
    if (msg.startsWith('\u2713')) {
      setTimeout(() => { el.style.opacity = '0'; }, 2500);
    }
  }

  // ============================================
  // INIT ON DOM READY
  // ============================================
  const wait = setInterval(() => {
    if (window.venueId || new URLSearchParams(window.location.search).get('venue_id')) {
      clearInterval(wait);
      init();
    }
  }, 200);
  setTimeout(() => clearInterval(wait), 8000);

  async function downloadDigitalContract(contractId) {
    try {
      const res = await fetch(`/api/gig-contracts/${contractId}/download-pdf`, { credentials: 'include' });
      if (!res.ok) {
        let msg = 'Download failed';
        try { const j = await res.json(); msg = j.detail || msg; } catch(e) { msg = `Server error (${res.status})`; }
        alert(msg);
        return;
      }
      const blob = await res.blob();
      const cd = res.headers.get('content-disposition') || '';
      const fnMatch = cd.match(/filename="?([^"]+)"?/);
      const filename = fnMatch ? fnMatch[1] : `Contract_${contractId}.pdf`;
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (e) {
      alert('Failed to download contract: ' + e.message);
    }
  }

  window.venueContracts = {
    save: saveContract,
    delete: deleteContract,
    removePdf: removePdf,
    confirmRemove: confirmRemove,
    closeRemove: closeRemove,
    confirmRemove: confirmRemove,
    openRename: openRename,
    closeRename: closeRename,
    saveRename: saveRename,
    insertPlaceholder: insertPlaceholder,
    resetToDefault: resetToDefault,
    closeRestore: closeRestore,
    confirmRestore: confirmRestore,
    viewContract: viewContract,
    closeView: closeView,
    execGoPage: execGoPage,
    setExecFilter: setExecFilter,
    execSortBy: execSortBy,
    loadExecuted: loadVenueExecutedContracts,
    downloadDigitalContract: downloadDigitalContract,
    _reinit: async function () {
      venueId = window.venueId || new URLSearchParams(window.location.search).get('venue_id');
      if (venueId) {
        if (!venueName) {
          try {
            const res = await fetch(`/api/venues/${venueId}`, { credentials: 'include' });
            if (res.ok) { const v = await res.json(); venueName = v.venue_name || v.name || ''; }
          } catch (e) {}
        }
        loadContracts();
        loadVenueExecutedContracts();
        if (!_bound) bindEvents();
      }
    }
  };
})();