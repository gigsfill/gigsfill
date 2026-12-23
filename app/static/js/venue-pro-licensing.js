/* Public Performance Licensing — the Settings tab panel.
 *
 * 2026-12-23. Moved out of `venue-edit.html` on the owner's ask and
 * extended with the annual fee per PRO and the artist-pay recovery:
 * *"some venues take these fees out of their artist pay! We need to
 * implement this."*
 *
 * WHAT THE CALCULATOR IS, and is not. The annual total, the percentage and
 * the expected show count work out a suggestion; the only figure that is
 * stored and applied is "Deducted per show". Running proration -- what is
 * left to recover divided by shows left in the year -- is the obvious
 * reading and is the thing this deliberately avoids: it would make the
 * deduction on show #3 differ from show #40, charge two bands differently
 * for the same room three weeks apart, and leave a contract signed in
 * January unable to state a number. See `backend/services/pro_license.py`,
 * which is where the rule actually lives.
 *
 * LAZY, like the Showcases panel: nothing is fetched until the sub-tab is
 * opened, and the venue id must be known first -- an endpoint asked without
 * one does not fail, it answers for whatever venue the session resolves to.
 *
 * The four rows are GENERATED rather than written out four times. The
 * previous copy in `venue-edit.html` had them hand-written, which is how the
 * Annual Fee column would otherwise have been added to three of them.
 */
(function () {
  'use strict';

  var PROS = ['ASCAP', 'BMI', 'SESAC', 'GMR'];
  var _loadedFor = null;
  var _uploadTarget = null;
  var _saveTimer = null;

  function _esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function _money(cents) {
    return '$' + ((Number(cents) || 0) / 100).toLocaleString(
      'en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function _venueId() {
    return window.venueId
      || new URLSearchParams(window.location.search).get('venue_id')
      || null;
  }
  function _status(msg, color) {
    var el = document.getElementById('proSaveStatus');
    if (!el) return;
    el.textContent = msg;
    el.style.color = color || '#22c55e';
    el.style.opacity = '1';
    if (msg.indexOf('Saved') > -1) setTimeout(function () { el.style.opacity = '0'; }, 2000);
  }

  /* Cents from a money box. Empty stays EMPTY rather than becoming zero:
     "not told" and "this license is free" are different answers, and the
     server keeps them apart too. */
  function _centsFromBox(el) {
    if (!el) return null;
    var raw = String(el.value == null ? '' : el.value).replace(/[,$\s]/g, '').trim();
    if (raw === '' || raw === '.') return null;
    var n = Number(raw);
    if (isNaN(n) || n < 0) return null;
    return Math.round(n * 100);
  }
  function _boxFromCents(el, cents) {
    if (!el) return;
    el.value = (cents == null) ? '' : (Number(cents) / 100).toFixed(2);
  }

  /* The uploaded-license cell, in one place: the load, the upload and a
     failed remove all draw it, and a Title Case label in one of them only
     reads as a rendering fault.

     Remove sits BESIDE the link rather than beside Upload (2026-12-23, the
     owner's own second reading of it: *"just have a 'Remove' button next to
     the uploaded file so user can delete it. then, user can just erase the
     text boxes if they don't want anything entered"*). The two are the same
     gesture read two ways, and the difference is what the control can
     promise: next to the link it means *this file*, it only exists while
     there is a file, and it cannot be pressed by somebody who has not seen
     what it will take away. A Delete next to Upload would have had to clear
     the number and the expiry too -- boxes that already save empty, in
     front of the venue, with no confirmation needed. */
  function _fileCell(pro, path) {
    return '<a href="' + _esc(path) + '" target="_blank" rel="noopener" '
      + 'title="Open the PDF you attached for this PRO. Only your own venue team can see it."'
      + ' style="color: var(--cyan); white-space: nowrap;">&#128196; View Uploaded License</a>'
      + '<button type="button" onclick="window.gfRemoveProLicenseFile(\'' + _esc(pro) + '\')" '
      + 'title="Delete this PDF. Your license number and expiry date are left as they are." '
      + 'style="padding: 2px 8px; background: rgba(239,68,68,0.12); '
      + 'border: 1px solid rgba(239,68,68,0.4); color: #fca5a5; border-radius: 5px; '
      + 'font-size: 0.68rem; font-weight: 600; white-space: nowrap; cursor: pointer;"'
      + '>Remove</button>';
  }

  function _buildRows() {
    var host = document.getElementById('proLicenseFields');
    if (!host || host.dataset.gfBuilt === '1') return;
    var html = '';
    PROS.forEach(function (pro) {
      var k = pro.toLowerCase();
      /* No inline grid: the placement of these SIX cells lives in the
         page's stylesheet so a media query can reach it. An inline
         `grid-template-columns` beats every rule that is not `!important`,
         and most of this row is fixed width -- on a phone it could neither
         fit nor break, which scrolls the whole page sideways. The cells are
         in document order, so the stylesheet's `nth-child` rules and this
         list have to move together. */
      html += '<div class="pro-license-row">'
        + '<span style="font-size: 0.8rem; font-weight: 600; color: var(--cyan);">' + _esc(pro) + '</span>'
        /* Twenty characters wide and no wider (2026-12-23, the owner).
           A real PRO account number is well inside that, and the width it
           used to take was a `1fr` that pushed everything else right. */
        + '<span><span class="pro-fld-lbl">License number</span>'
        + '<input type="text" id="pro_' + k + '_number" placeholder="License Number" size="20" style="font-size: 0.85rem; width: 100%;"></span>'
        /* The uploaded-license link, IN the row rather than under it --
           its own cell, which stays empty until there is a file, so
           Expires / Annual Fee / Upload sit at the same place on every
           row whether or not a PDF has been attached. */
        + '<div id="pro_' + k + '_file" class="pro-file-cell"></div>'
        + '<span><span class="pro-fld-lbl">Expires</span>'
        + '<input type="date" id="pro_' + k + '_expiration" style="font-size: 0.85rem; width: 100%;" title="When this license expires. Nothing is enforced on it — it is your own record."></span>'
        /* The captions are hidden while the column headings are on screen
           and shown once they are gone -- an unlabelled "$ 800.00" beside
           a date is a figure the venue would have to guess at. */
        + '<span><span class="pro-fld-lbl">Annual fee</span>'
        + '<span style="white-space:nowrap;"><span style="color: var(--text-muted);">$</span> '
        + '<input type="text" inputmode="decimal" id="pro_' + k + '_fee" placeholder="0.00" '
        + 'title="What ' + _esc(pro) + ' costs you per year. Used only to work out the per-show figure below; never shown to artists." '
        + 'style="font-size: 0.85rem; width: 96px; text-align: right;"></span></span>'
        + '<button type="button" onclick="window.gfUploadProLicense(\'' + _esc(pro) + '\')" '
        + 'title="Attach a PDF of this license for your own records. GigsFill does not share it with artists." '
        + 'style="padding: 4px 12px; background: rgba(139,92,246,0.12); border: 1px solid rgba(139,92,246,0.4); color: #c4b5fd; border-radius: 5px; font-size: 0.72rem; font-weight: 600; white-space: nowrap; cursor: pointer;">Upload</button>'
        + '</div>';
    });
    host.insertAdjacentHTML('beforeend', html);
    host.dataset.gfBuilt = '1';

    PROS.forEach(function (pro) {
      var k = pro.toLowerCase();
      ['number', 'expiration', 'fee'].forEach(function (f) {
        var el = document.getElementById('pro_' + k + '_' + f);
        if (!el) return;
        if (f === 'fee' && window.gfBindMoneyInput) window.gfBindMoneyInput(el);
        el.addEventListener('input', function () { _recalc(); _queueSave(); });
        el.addEventListener('change', function () { _recalc(); _queueSave(); });
      });
    });
  }

  /* The working-out, live. Mirrors `pro_license.suggested_per_show_cents`
     -- annual x pct / shows, rounded DOWN -- and the server recomputes it
     on every save, so a drift between the two shows up as the panel
     suggesting one figure and the saved settings reporting another. */
  function _suggested(annualCents, pct, shows) {
    var a = Math.max(0, Number(annualCents) || 0);
    var p = Math.max(0, Math.min(100, parseInt(pct, 10) || 0));
    var n = parseInt(shows, 10) || 0;
    if (a <= 0 || p <= 0 || n <= 0) return 0;
    return Math.floor((a * p) / (100 * n));
  }

  function _recalc() {
    var annual = 0;
    PROS.forEach(function (pro) {
      annual += _centsFromBox(document.getElementById('pro_' + pro.toLowerCase() + '_fee')) || 0;
    });
    var pctEl = document.getElementById('pro_recover_pct');
    var showsEl = document.getElementById('pro_expected_shows');
    var sug = _suggested(annual, pctEl && pctEl.value, showsEl && showsEl.value);

    var tot = document.getElementById('proAnnualTotal');
    if (tot) tot.textContent = _money(annual);
    var sugEl = document.getElementById('proSuggested');
    if (sugEl) sugEl.textContent = _money(sug);

    var on = !!(document.getElementById('pro_recover_from_artist') || {}).checked;
    var calc = document.getElementById('proRecoveryCalc');
    if (calc) {
      calc.style.opacity = on ? '1' : '0.45';
      calc.style.pointerEvents = on ? 'auto' : 'none';
    }
    _explain(on);
    return sug;
  }

  /* The sentence under the calculator. It states what WILL happen in the
     venue's own words, and it is the only place the per-act split and the
     cap are spelled out on this screen -- a figure with no explanation of
     how it reaches a three-act night is a figure the venue will set wrong. */
  function _explain(on) {
    var el = document.getElementById('proRecoveryExplain');
    if (!el) return;
    var per = _centsFromBox(document.getElementById('pro_per_show_dollars')) || 0;
    if (!on || per <= 0) {
      el.textContent = on
        ? 'Nothing is being deducted yet — set a per-show figure above.'
        : 'Nothing is deducted. Artists are paid the full amount you set on each gig.';
      return;
    }
    el.innerHTML =
      '<strong style="color:var(--text);">' + _money(per) + ' comes off each night you book.</strong> '
      + 'On a night with one act, that act is paid ' + _money(per) + ' less. On a night with '
      + 'three acts the license still covers one night, so they carry '
      + _money(Math.floor(per / 3)) + ' each. It never takes more than 25% of an '
      + 'act&rsquo;s pay for a slot, so a small opener&rsquo;s fee is protected. '
      + 'A night you have not priced, and the guarantee on a door deal, have nothing '
      + 'to deduct from &mdash; a door deal is deducted from the figure you settle '
      + 'after the show instead. '
      + 'Every act sees this on the gig before it books, in its booking email, in the '
      + 'signed agreement and on its Payments tab.';
  }

  function _queueSave() {
    clearTimeout(_saveTimer);
    _saveTimer = setTimeout(_save, 600);
  }

  async function _save() {
    var vid = _venueId();
    if (!vid) return;
    _status('Saving...', 'var(--text-gray)');
    var licenses = PROS.map(function (pro) {
      var k = pro.toLowerCase();
      return {
        pro_name: pro,
        license_number: (document.getElementById('pro_' + k + '_number') || {}).value || '',
        expiration_date: (document.getElementById('pro_' + k + '_expiration') || {}).value || '',
        annual_fee_cents: _centsFromBox(document.getElementById('pro_' + k + '_fee'))
      };
    });
    var pctEl = document.getElementById('pro_recover_pct');
    var showsEl = document.getElementById('pro_expected_shows');
    var body = {
      licenses: licenses,
      recovery: {
        enabled: !!(document.getElementById('pro_recover_from_artist') || {}).checked,
        pct: (pctEl && pctEl.value !== '') ? pctEl.value : null,
        expected_shows: (showsEl && showsEl.value !== '') ? showsEl.value : null,
        per_show_cents: _centsFromBox(document.getElementById('pro_per_show_dollars'))
      }
    };
    try {
      var res = await fetch('/api/venues/' + vid + '/pro-licenses', {
        method: 'PUT', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
      });
      if (!res.ok) {
        /* The server's own sentence, never a hardcoded "failed": this save
           can be refused for a reason the venue can act on. */
        var msg = await (window.gfErrText
          ? window.gfErrText(res, 'Save failed')
          : Promise.resolve('Save failed'));
        throw new Error(msg || 'Save failed');
      }
      _status('✓ Saved', '#22c55e');
    } catch (e) {
      _status('✗ ' + (e && e.message ? e.message : 'Save failed'), '#ef4444');
    }
  }

  /* The certification warranty is on `venues`, not `pro_licenses`, so it
     saves through its own endpoint -- as it always has. */
  async function _saveCert() {
    var vid = _venueId();
    if (!vid) return;
    _status('Saving...', 'var(--text-gray)');
    try {
      var on = !!(document.getElementById('pro_certified') || {}).checked;
      var res = await fetch('/api/venues/' + vid, {
        method: 'PUT', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          pro_certified: on ? 1 : 0,
          pro_certified_at: on ? new Date().toISOString() : null
        })
      });
      if (!res.ok) {
        var msg = await (window.gfErrText
          ? window.gfErrText(res, 'Save failed')
          : Promise.resolve('Save failed'));
        throw new Error(msg || 'Save failed');
      }
      _status('✓ Saved', '#22c55e');
      /* The warranty box saves through the SHARED venue endpoint, which
         `gf-reload-after-save.js` cannot put on its skip list -- every
         other caller of `PUT /api/venues/{id}` does want the refresh. So
         this one opts out for itself. Without it, ticking the box throws
         the venue back to the calendar tab a second later, which is the
         whole of the owner's report. The wrapper schedules its timer from
         a `.then` attached BEFORE this `await` resumes, so there is always
         something here to cancel. */
      if (typeof window.gfSuppressReload === 'function') window.gfSuppressReload();
    } catch (e) {
      _status('✗ ' + (e && e.message ? e.message : 'Save failed'), '#ef4444');
    }
  }

  async function _load() {
    var vid = _venueId();
    if (!vid) return;
    try {
      var res = await fetch('/api/venues/' + vid, { credentials: 'include' });
      if (res.ok) {
        var v = await res.json();
        var cb = document.getElementById('pro_certified');
        if (cb) cb.checked = !!v.pro_certified;
      }
    } catch (e) { /* the warranty box simply stays unticked */ }

    try {
      var r2 = await fetch('/api/venues/' + vid + '/pro-licenses', { credentials: 'include' });
      if (!r2.ok) return;
      var d = await r2.json();
      (d.licenses || []).forEach(function (lic) {
        var k = String(lic.pro_name || '').toLowerCase();
        var numEl = document.getElementById('pro_' + k + '_number');
        var expEl = document.getElementById('pro_' + k + '_expiration');
        var feeEl = document.getElementById('pro_' + k + '_fee');
        var fileEl = document.getElementById('pro_' + k + '_file');
        if (numEl && lic.license_number) numEl.value = lic.license_number;
        if (expEl && lic.expiration_date) expEl.value = lic.expiration_date;
        if (feeEl) _boxFromCents(feeEl, lic.annual_fee_cents);
        if (fileEl && lic.license_file_path) {
          fileEl.innerHTML = _fileCell(lic.pro_name, lic.license_file_path);
        }
      });
      var rec = d.recovery || {};
      var on = document.getElementById('pro_recover_from_artist');
      if (on) on.checked = !!rec.enabled;
      var pctEl = document.getElementById('pro_recover_pct');
      if (pctEl) pctEl.value = (rec.pct == null) ? '' : rec.pct;
      var showsEl = document.getElementById('pro_expected_shows');
      if (showsEl) showsEl.value = (rec.expected_shows == null) ? '' : rec.expected_shows;
      _boxFromCents(document.getElementById('pro_per_show_dollars'),
                    rec.per_show_cents || null);
      _recalc();
    } catch (e) { /* leave the panel as built; the venue can still type */ }
  }

  function _bind() {
    var cert = document.getElementById('pro_certified');
    if (cert && cert.dataset.gfBound !== '1') {
      cert.dataset.gfBound = '1';
      cert.addEventListener('change', _saveCert);
    }
    var on = document.getElementById('pro_recover_from_artist');
    if (on && on.dataset.gfBound !== '1') {
      on.dataset.gfBound = '1';
      on.addEventListener('change', function () { _recalc(); _queueSave(); });
    }
    ['pro_recover_pct', 'pro_expected_shows', 'pro_per_show_dollars'].forEach(function (id) {
      var el = document.getElementById(id);
      if (!el || el.dataset.gfBound === '1') return;
      el.dataset.gfBound = '1';
      if (id === 'pro_per_show_dollars' && window.gfBindMoneyInput) {
        window.gfBindMoneyInput(el);
      }
      el.addEventListener('input', function () { _recalc(); _queueSave(); });
      el.addEventListener('change', function () { _recalc(); _queueSave(); });
    });
    var btn = document.getElementById('proUseSuggested');
    if (btn && btn.dataset.gfBound !== '1') {
      btn.dataset.gfBound = '1';
      btn.addEventListener('click', function () {
        var sug = _recalc();
        var box = document.getElementById('pro_per_show_dollars');
        if (box) box.value = (sug / 100).toFixed(2);
        _recalc();
        _queueSave();
      });
    }
    var fileInput = document.getElementById('proLicenseFileInput');
    if (fileInput && fileInput.dataset.gfBound !== '1') {
      fileInput.dataset.gfBound = '1';
      fileInput.addEventListener('change', _onFileChosen);
    }
  }

  async function _onFileChosen() {
    var input = document.getElementById('proLicenseFileInput');
    if (!input || !input.files.length || !_uploadTarget) return;
    var vid = _venueId();
    if (!vid) return;
    var key = _uploadTarget.toLowerCase();
    var fileEl = document.getElementById('pro_' + key + '_file');
    if (fileEl) fileEl.innerHTML = '<span style="color: var(--cyan);">Uploading...</span>';
    var fd = new FormData();
    fd.append('file', input.files[0]);
    try {
      var res = await fetch('/api/venues/' + vid + '/pro-licenses/' + _uploadTarget + '/upload', {
        method: 'POST', credentials: 'include', body: fd
      });
      if (!res.ok) {
        /* The server explains the refusal in detail here -- not a PDF, over
           10 MB, bad magic bytes -- and all three are things the venue can
           fix, so the message has to reach the screen. */
        var msg = await (window.gfErrText
          ? window.gfErrText(res, 'Upload failed')
          : Promise.resolve('Upload failed'));
        throw new Error(msg || 'Upload failed');
      }
      var d = await res.json();
      if (fileEl) {
        fileEl.innerHTML = _fileCell(_uploadTarget, d.file_path);
      }
    } catch (e) {
      if (fileEl) {
        fileEl.innerHTML = '<span style="color: #ef4444;">'
          + _esc(e && e.message ? e.message : 'Upload failed') + '</span>';
      }
    }
    input.value = '';
  }

  window.gfUploadProLicense = function (proName) {
    _uploadTarget = proName;
    var el = document.getElementById('proLicenseFileInput');
    if (el) el.click();
  };

  /* Remove the attached PDF for one PRO.
   *
   * The cell is put back exactly as it was if the server refuses. An empty
   * cell says the file has gone, so leaving it empty after a failure is the
   * screen stating the opposite of the truth -- and the venue's next move
   * would be to stop looking for a file that is still there. The reason
   * goes to the panel's own status line, which is the only surface left
   * once the confirmation has closed.
   */
  async function _removeFile(proName) {
    var vid = _venueId();
    if (!vid) return;
    var fileEl = document.getElementById('pro_' + String(proName).toLowerCase() + '_file');
    var prev = fileEl ? fileEl.innerHTML : '';
    if (fileEl) fileEl.innerHTML = '<span style="color: var(--text-muted);">Removing...</span>';
    _status('Removing...', 'var(--text-gray)');
    try {
      var res = await fetch('/api/venues/' + vid + '/pro-licenses/'
                            + encodeURIComponent(proName) + '/upload',
                            { method: 'DELETE', credentials: 'include' });
      if (!res.ok) {
        var msg = await (window.gfErrText
          ? window.gfErrText(res, 'Could not remove the file')
          : Promise.resolve('Could not remove the file'));
        throw new Error(msg || 'Could not remove the file');
      }
      if (fileEl) fileEl.innerHTML = '';
      _status('\u2713 License file removed', '#22c55e');
    } catch (e) {
      if (fileEl) fileEl.innerHTML = prev;
      _status('\u2717 ' + (e && e.message ? e.message : 'Could not remove the file'),
              '#ef4444');
    }
  }

  window.gfRemoveProLicenseFile = function (proName) {
    /* Deleting somebody's own uploaded document is not undoable, so it is
       confirmed -- and the confirmation is where the venue is told what is
       NOT being touched, because "Remove" beside a license row could
       reasonably be read as removing the license. */
    if (typeof window.showConfirm !== 'function') { _removeFile(proName); return; }
    window.showConfirm(
      'Remove the uploaded ' + proName + ' license?',
      'The PDF you attached is deleted and cannot be recovered. Your '
        + proName + ' license number, expiry date and annual fee are left '
        + 'exactly as they are — clear those boxes yourself if you want them '
        + 'empty too.',
      async function () {
        /* `gf-modals` keeps a dialog open when a handler returns a Promise,
           so an async handler closes its own dialog before its first await
           -- otherwise the failure path writes its status line behind a
           confirmation still on screen. */
        window.closeAllModals();
        await _removeFile(proName);
      },
      null,
      { tone: 'warning', confirmLabel: 'Remove File', confirmStyle: 'danger' }
    );
  };

  /* Called by `switchEmailSubTab` when the Licensing sub-tab opens.
     Keyed on the VENUE, never a has-run flag: correcting the venue must
     re-fetch, re-opening the same tab must not. */
  window.gfOpenLicensingPanel = function () {
    _buildRows();
    _bind();
    var vid = _venueId();
    if (!vid || _loadedFor === String(vid)) { _recalc(); return; }
    _loadedFor = String(vid);
    _load();
  };
})();
