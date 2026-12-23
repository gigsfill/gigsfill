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
 * THE ROWS ARE A LIST, not four hand-written blocks (2026-12-23, second
 * pass). The owner: *"an + ADD License button, clicking this allows the
 * user to create other PROs or things they want to keep track of"*. So the
 * panel draws `_rows` -- the four fixed PROs plus whatever the venue has
 * added -- and can be re-rendered. Three consequences worth knowing:
 *
 *   * A row's element ids are built from a KEY, not from its name. A
 *     name the venue typed can hold anything; `_keyFor` reduces it to
 *     `[a-z0-9_]` and disambiguates a collision, and the four fixed PROs
 *     keep their old plain keys (`pro_ascap_number`) so nothing that
 *     reaches for one has to change.
 *   * Every row control is reached by DELEGATION off `#proLicenseRows`,
 *     never by an inline `onclick`. An apostrophe in a venue's own name
 *     ("Joe's jukebox permit") would otherwise close the handler's string
 *     mid-attribute -- `_esc` turns it into `&#39;`, which the HTML
 *     parser hands back to the JS parser as a bare quote. One listener,
 *     bound once, also survives every innerHTML rewrite.
 *   * The fixed four cannot be deleted. They are the panel's structure,
 *     their boxes already save empty, and a DELETE would take the annual
 *     fee -- the figure the whole calculator rests on -- with nothing on
 *     screen to explain where the total went.
 */
(function () {
  'use strict';

  /* The four the panel always draws, in this order. Same list, same
     order, as `pro_license.PRO_NAMES` and the column headings in
     `venue-create-gigs.html`. The server sends its own copy as
     `fixed_pros`, which is what decides whether a row may be deleted --
     this is only the order they are drawn in before anything has loaded. */
  var PROS = ['ASCAP', 'BMI', 'SESAC', 'GMR'];
  var MAX_LICENSES = 20;
  var MAX_NAME_LEN = 40;

  /* `[{name, key, custom}]` -- what is on screen right now. */
  var _rows = [];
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
  /* A figure WRITTEN into a box has to read exactly as one the venue
     typed and tabbed out of, or the panel changes its own appearance on
     the next load. So this is the same string `gfMoneyBlur` produces for
     an opted-in field -- grouped, always two decimals -- rather than a
     bare `toFixed(2)`. `_centsFromBox` strips the commas on the way
     back, so nothing downstream sees them. */
  function _money2(cents) {
    return (Number(cents) / 100).toLocaleString('en-US', {
      minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function _boxFromCents(el, cents) {
    if (!el) return;
    el.value = (cents == null) ? '' : _money2(cents);
  }

  /* An element-id key for a license name.

     The four fixed PROs reduce to their own lowercase name, which is what
     keeps `pro_ascap_number` the id it has always been. A name the venue
     typed reduces to `[a-z0-9_]` and gains a numeric suffix if that
     collides with a key already in use -- two rows answering one
     `getElementById` is a row whose boxes write into its neighbour. */
  function _keyFor(name, taken) {
    var base = String(name == null ? '' : name)
      .toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
    if (!base) base = 'lic';
    base = base.slice(0, 24);
    var k = base, n = 2;
    while (taken && taken[k]) { k = base + '_' + n; n++; }
    if (taken) taken[k] = 1;
    return k;
  }

  /* Rebuild `_rows` from a list of names. The fixed four always come
     first and always exist, whether or not the venue has saved anything
     against them; the venue's own follow in the order the server sent
     them (`ORDER BY pro_name`). */
  function _setRows(names) {
    var taken = {};
    var fixedUpper = {};
    PROS.forEach(function (p) { fixedUpper[String(p).toUpperCase()] = 1; });
    _rows = PROS.map(function (p) {
      return { name: p, key: _keyFor(p, taken), custom: false };
    });
    (names || []).forEach(function (nm) {
      var clean = String(nm == null ? '' : nm).trim();
      if (!clean || fixedUpper[clean.toUpperCase()]) return;
      _rows.push({ name: clean, key: _keyFor(clean, taken), custom: true });
    });
  }

  function _rowFor(name) {
    var want = String(name == null ? '' : name).trim().toLowerCase();
    for (var i = 0; i < _rows.length; i++) {
      if (String(_rows[i].name).toLowerCase() === want) return _rows[i];
    }
    return null;
  }
  function _keyOf(name) {
    var r = _rowFor(name);
    return r ? r.key : _keyFor(name, null);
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
     front of the venue, with no confirmation needed.

     The button carries `data-pro-remove-file` and no handler of its own;
     `_delegate` below is what reaches it. */
  function _fileCell(pro, path) {
    return '<a href="' + _esc(path) + '" target="_blank" rel="noopener" '
      + 'title="Open the PDF you attached for this PRO. Only your own venue team can see it."'
      /* NOT `nowrap`: the row gained an eighth column on 2026-12-23 and
         this is the flexible one, so at the narrowest desktop width the
         label has to be allowed to take two lines rather than spill into
         the column beside it. */
      + ' style="color: var(--cyan); overflow-wrap: anywhere;">&#128196; View Uploaded License</a>'
      + '<button type="button" data-pro-remove-file="' + _esc(pro) + '" '
      + 'title="Delete this PDF. Your license number and expiry date are left as they are." '
      + 'style="padding: 2px 8px; background: rgba(239,68,68,0.12); '
      + 'border: 1px solid rgba(239,68,68,0.4); color: #fca5a5; border-radius: 5px; '
      + 'font-size: 0.68rem; font-weight: 600; white-space: nowrap; cursor: pointer;"'
      + '>Remove</button>';
  }

  function _rowHtml(row) {
    var pro = row.name, k = row.key;
    /* No inline grid: the placement of these SEVEN cells lives in the
       page's stylesheet so a media query can reach it. An inline
       `grid-template-columns` beats every rule that is not `!important`,
       and most of this row is fixed width -- on a phone it could neither
       fit nor break, which scrolls the whole page sideways. The cells are
       in document order, so the stylesheet's `nth-child` rules and this
       list have to move together. */
    return '<div class="pro-license-row">'
      + '<span style="font-size: 0.8rem; font-weight: 600; color: var(--cyan); '
      + 'display: flex; align-items: center; gap: 6px; min-width: 0;">'
      + '<span style="overflow-wrap: anywhere;">' + _esc(pro) + '</span>'
      /* Only a license the VENUE added can be deleted, and the control
         sits with the NAME rather than in the Upload column -- what it
         removes is the whole row, not the attachment. */
      + (row.custom
        ? '<button type="button" data-pro-remove-row="' + _esc(pro) + '" '
          + 'title="Remove this license from your list. Its number, date, annual fee and any uploaded file are deleted." '
          + 'aria-label="Remove ' + _esc(pro) + '" '
          + 'style="padding: 0 5px; background: none; border: none; color: #fca5a5; '
          + 'font-size: 0.9rem; line-height: 1; cursor: pointer;">&times;</button>'
        : '')
      + '</span>'
      /* Twenty characters wide and no wider (2026-12-23, the owner).
         A real PRO account number is well inside that, and the width it
         used to take was a `1fr` that pushed everything else right. */
      + '<span><span class="pro-fld-lbl">License number</span>'
      + '<input type="text" id="pro_' + k + '_number" placeholder="License Number" size="30" style="font-size: 0.85rem; width: 100%;"></span>'
      /* The uploaded-license link, IN the row rather than under it --
         its own cell, which stays empty until there is a file, so
         Expires / Annual Fee / Upload sit at the same place on every
         row whether or not a PDF has been attached. */
      + '<div id="pro_' + k + '_file" class="pro-file-cell"></div>'
      + '<span><span class="pro-fld-lbl">Expires</span>'
      + '<input type="date" id="pro_' + k + '_expiration" style="font-size: 0.85rem; width: 100%;" title="When this license expires. Nothing is enforced on it — it is your own record, and it is the date the reminder beside it reads."></span>'
      /* The reminder, ON by default here and on the server, so an
         unticked box always means the venue unticked it. */
      + '<span><span class="pro-fld-lbl">Remind me</span>'
      + '<label style="display: inline-flex; align-items: center; gap: 5px; cursor: pointer;" '
      + 'title="Email you and post an Activity Center notice 30 days before this license expires, again a week before, and on the day it lapses. It needs an expiry date to work from. Nothing on GigsFill is held up by that date — renewing is between you and the PRO.">'
      + '<input type="checkbox" id="pro_' + k + '_alerts" checked style="width: 15px; height: 15px; accent-color: #8b5cf6; cursor: pointer;">'
      + '<span style="font-size: 0.7rem; color: var(--text-muted);">Remind</span></label></span>'
      /* The captions are hidden while the column headings are on screen
         and shown once they are gone -- an unlabelled "$ 800.00" beside
         a date is a figure the venue would have to guess at. */
      + '<span><span class="pro-fld-lbl">Annual fee</span>'
      + '<span style="white-space:nowrap;"><span style="color: var(--text-muted);">$</span> '
      + '<input type="text" inputmode="decimal" id="pro_' + k + '_fee" placeholder="0.00" '
      + 'title="What ' + _esc(pro) + ' costs you per year. Used only to work out the per-show figure below; never shown to artists." '
      + 'style="font-size: 0.85rem; width: 96px; text-align: right;"></span></span>'
      /* Whether THIS license's fee feeds the recovery calculator below.
         It sits beside the fee it qualifies rather than beside Remind Me,
         because the two checkboxes answer different questions -- one is
         about the date, this one is about the money. Default OFF (2026-12-23,
         the owner: *"some may just be for themselves to track, cost of doing
         business, etc...add a column with a checkbox, default is off"*),
         which is the opposite of Remind Me and deliberately so: a reminder
         costs nobody anything and a deduction reaches a musician's pay. */
      + '<span><span class="pro-fld-lbl">Recover</span>'
      + '<label style="display: inline-flex; align-items: center; gap: 5px; cursor: pointer;" '
      + 'title="Count this license&#39;s annual fee in the recovery total below. Leave it off for a cost you are carrying yourself. This changes the figure the calculator SUGGESTS — what is actually deducted stays whatever you have typed into &quot;Deducted per show&quot; until you press Use calculated figure.">'
      + '<input type="checkbox" id="pro_' + k + '_recover" style="width: 15px; height: 15px; accent-color: #f59e0b; cursor: pointer;">'
      + '<span style="font-size: 0.7rem; color: var(--text-muted);">Recover</span></label></span>'
      + '<button type="button" data-pro-upload="' + _esc(pro) + '" '
      + 'title="Attach a PDF of this license for your own records. GigsFill does not share it with artists." '
      + 'style="padding: 4px 12px; background: rgba(139,92,246,0.12); border: 1px solid rgba(139,92,246,0.4); color: #c4b5fd; border-radius: 5px; font-size: 0.72rem; font-weight: 600; white-space: nowrap; cursor: pointer;">Upload</button>'
      + '</div>';
  }

  /* Draw `_rows`. Called on open with the fixed four, and again once the
     venue's own licenses are known. Rebuilding wipes whatever is typed,
     which is why `_load` renders BEFORE it fills the boxes and why an
     Add or Remove re-render is followed by a fresh read. */
  function _renderRows() {
    var host = document.getElementById('proLicenseRows');
    if (!host) return;
    host.innerHTML = _rows.map(_rowHtml).join('');
    _rows.forEach(function (row) {
      ['number', 'expiration', 'fee'].forEach(function (f) {
        var el = document.getElementById('pro_' + row.key + '_' + f);
        if (!el) return;
        /* `{fixed: 2}`: an annual fee is copied off an invoice, so "100"
           beside a "0.00" placeholder reads as half-entered. The shared
           helper's default keeps what was typed, which is right for a
           pay box and wrong here. */
        if (f === 'fee' && window.gfBindMoneyInput) {
          window.gfBindMoneyInput(el, { fixed: 2 });
        }
        el.addEventListener('input', function () { _recalc(); _queueSave(); });
        el.addEventListener('change', function () { _recalc(); _queueSave(); });
      });
      var cb = document.getElementById('pro_' + row.key + '_alerts');
      if (cb) cb.addEventListener('change', _queueSave);
      /* The recovery tick changes the TOTAL, so it recalculates as well
         as saving -- an unticked fee that stayed in the sum would have
         the panel suggest a figure the server would not. */
      var rc = document.getElementById('pro_' + row.key + '_recover');
      if (rc) rc.addEventListener('change', function () { _recalc(); _queueSave(); });
    });
    _syncAddButton();
  }

  /* One listener for every row control, bound once to the container. It
     survives `_renderRows`, and it means no license name is ever written
     into an HTML attribute that the JS parser then reads back. */
  function _delegate() {
    var host = document.getElementById('proLicenseRows');
    if (!host || host.dataset.gfDelegated === '1') return;
    host.dataset.gfDelegated = '1';
    host.addEventListener('click', function (ev) {
      var t = ev.target && ev.target.closest ? ev.target.closest('button') : null;
      if (!t) return;
      if (t.hasAttribute('data-pro-upload')) {
        window.gfUploadProLicense(t.getAttribute('data-pro-upload'));
      } else if (t.hasAttribute('data-pro-remove-file')) {
        window.gfRemoveProLicenseFile(t.getAttribute('data-pro-remove-file'));
      } else if (t.hasAttribute('data-pro-remove-row')) {
        window.gfRemoveProLicenseRow(t.getAttribute('data-pro-remove-row'));
      }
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
    /* Only the rows the venue has TICKED, and every one of those --
       `annual_total_cents` applies the same filter, so a row counted on
       one side and not the other would have the panel suggest a figure
       the server does not. Until 2026-12-23 it was every row; the owner
       asked for the choice because *"some may just be for themselves to
       track, cost of doing business"*. */
    var annual = 0;
    var picked = 0;
    _rows.forEach(function (row) {
      var rc = document.getElementById('pro_' + row.key + '_recover');
      if (!rc || !rc.checked) return;
      picked++;
      annual += _centsFromBox(document.getElementById('pro_' + row.key + '_fee')) || 0;
    });
    var pctEl = document.getElementById('pro_recover_pct');
    var showsEl = document.getElementById('pro_expected_shows');
    var sug = _suggested(annual, pctEl && pctEl.value, showsEl && showsEl.value);

    var tot = document.getElementById('proAnnualTotal');
    if (tot) tot.textContent = _money(annual);
    var note = document.getElementById('proRecoverCount');
    if (note) {
      /* A $0.00 total with the recovery switched on is the one state a
         venue would read as a fault, so it says WHY: nothing is ticked,
         or the ticked ones have no fee typed in. */
      note.textContent = picked
        ? (picked === 1 ? 'from 1 license' : 'from ' + picked + ' licenses')
        : 'no licenses ticked above';
    }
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
    var licenses = _rows.map(function (row) {
      var k = row.key;
      var cb = document.getElementById('pro_' + k + '_alerts');
      var one = {
        pro_name: row.name,
        license_number: (document.getElementById('pro_' + k + '_number') || {}).value || '',
        expiration_date: (document.getElementById('pro_' + k + '_expiration') || {}).value || '',
        annual_fee_cents: _centsFromBox(document.getElementById('pro_' + k + '_fee'))
      };
      /* Sent only when the box is really on screen. The server writes
         this column ONLY when the key is present, so a save from a panel
         that could not find the box must not read as "switch the
         reminder off" -- absent means "not told", here as everywhere
         else in this payload. */
      if (cb) one.expiry_alerts = cb.checked ? 1 : 0;
      var rc = document.getElementById('pro_' + k + '_recover');
      if (rc) one.include_in_recovery = rc.checked ? 1 : 0;
      return one;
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

  /* Fill every box from the server's rows. Separate from `_renderRows`
     because a render wipes what is in them, so the order is always
     render-then-fill. */
  function _fill(licenses) {
    (licenses || []).forEach(function (lic) {
      var row = _rowFor(lic.pro_name);
      if (!row) return;
      var k = row.key;
      var numEl = document.getElementById('pro_' + k + '_number');
      var expEl = document.getElementById('pro_' + k + '_expiration');
      var feeEl = document.getElementById('pro_' + k + '_fee');
      var fileEl = document.getElementById('pro_' + k + '_file');
      var cbEl = document.getElementById('pro_' + k + '_alerts');
      if (numEl && lic.license_number) numEl.value = lic.license_number;
      if (expEl && lic.expiration_date) expEl.value = lic.expiration_date;
      if (feeEl) _boxFromCents(feeEl, lic.annual_fee_cents);
      /* Absent reads as ON, matching `pro_license.alerts_on` on the
         server: the column arrived with DEFAULT 1 because the owner asked
         for the reminder on by default, so a payload from before it
         existed must not untick every box on screen. */
      if (cbEl) {
        cbEl.checked = (lic.expiry_alerts === undefined
                        || lic.expiry_alerts === null)
          ? true : !!lic.expiry_alerts;
      }
      /* Absent reads as OFF here, the opposite of the box above it and
         for the opposite reason: an older payload must not silently start
         counting a license toward money that comes out of artist pay. */
      var rcEl = document.getElementById('pro_' + k + '_recover');
      if (rcEl) rcEl.checked = !!lic.include_in_recovery;
      if (fileEl && lic.license_file_path) {
        fileEl.innerHTML = _fileCell(row.name, lic.license_file_path);
      }
    });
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
      if (Array.isArray(d.fixed_pros) && d.fixed_pros.length) PROS = d.fixed_pros;
      if (d.max_licenses) MAX_LICENSES = d.max_licenses;
      if (d.max_name_len) MAX_NAME_LEN = d.max_name_len;
      /* Re-render with the venue's own licenses in place, THEN fill.
         Nothing has been typed yet -- this runs once per venue, right
         after the sub-tab opens. */
      _setRows((d.licenses || []).map(function (l) { return l.pro_name; }));
      _renderRows();
      _fill(d.licenses);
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
      /* The figure that is actually applied gets the same treatment as
         the fees above it: two boxes in one panel formatting a round
         number differently is the panel looking broken. */
      if (id === 'pro_per_show_dollars' && window.gfBindMoneyInput) {
        window.gfBindMoneyInput(el, { fixed: 2 });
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
        if (box) box.value = _money2(sug);
        _recalc();
        _queueSave();
      });
    }
    var fileInput = document.getElementById('proLicenseFileInput');
    if (fileInput && fileInput.dataset.gfBound !== '1') {
      fileInput.dataset.gfBound = '1';
      fileInput.addEventListener('change', _onFileChosen);
    }
    _bindAdd();
  }

  /* ── adding a license of the venue's own ─────────────────────────────
     An inline box rather than a dialog. `gf-modals.js` has alert and
     confirm and no prompt, and the one thing being collected is a name --
     so a row that appears under the list and takes Enter is both less
     code and less to go wrong than a modal that has to own its own
     close. */
  function _bindAdd() {
    var btn = document.getElementById('proAddLicenseBtn');
    if (btn && btn.dataset.gfBound !== '1') {
      btn.dataset.gfBound = '1';
      btn.addEventListener('click', function () { _openAdd(true); });
    }
    var cancel = document.getElementById('proAddLicenseCancel');
    if (cancel && cancel.dataset.gfBound !== '1') {
      cancel.dataset.gfBound = '1';
      cancel.addEventListener('click', function () { _openAdd(false); });
    }
    var save = document.getElementById('proAddLicenseSave');
    if (save && save.dataset.gfBound !== '1') {
      save.dataset.gfBound = '1';
      save.addEventListener('click', _addRow);
    }
    var input = document.getElementById('proAddLicenseName');
    if (input && input.dataset.gfBound !== '1') {
      input.dataset.gfBound = '1';
      input.setAttribute('maxlength', String(MAX_NAME_LEN));
      input.addEventListener('keydown', function (ev) {
        if (ev.key === 'Enter') { ev.preventDefault(); _addRow(); }
        if (ev.key === 'Escape') { _openAdd(false); }
      });
    }
  }

  function _openAdd(show) {
    var form = document.getElementById('proAddLicenseForm');
    var btn = document.getElementById('proAddLicenseBtn');
    if (!form) return;
    /* An inline `display` outranks a class, so the opener and the closer
       both write this property -- clearing a class alone would leave
       whatever the other one set (CLAUDE.md). */
    form.style.display = show ? 'flex' : 'none';
    if (btn) btn.style.display = show ? 'none' : 'inline-block';
    var input = document.getElementById('proAddLicenseName');
    if (input) {
      input.value = '';
      if (show) input.focus();
    }
    _addError('');
  }

  function _addError(msg) {
    var el = document.getElementById('proAddLicenseError');
    if (!el) return;
    el.textContent = msg || '';
    el.style.display = msg ? 'block' : 'none';
  }

  /* Add is a LOCAL row plus a save. There is no create endpoint: the PUT
     upserts on (venue, name), so appending the row and letting the save
     write it is the same request either way -- and one write site rather
     than two cannot drift. */
  function _addRow() {
    var input = document.getElementById('proAddLicenseName');
    if (!input) return;
    var name = String(input.value || '').trim().replace(/\s+/g, ' ');
    if (!name) { _addError('Give the license a name.'); return; }
    if (name.length > MAX_NAME_LEN) {
      _addError('Keep the name to ' + MAX_NAME_LEN + ' characters or fewer.');
      return;
    }
    if (_rowFor(name)) {
      /* Including the fixed four, which are already on screen. The server
         folds "ascap" back to ASCAP rather than making a second row, so
         saying so here is the honest version of what would happen. */
      _addError('You already have a license called "' + name + '".');
      return;
    }
    if (_rows.length >= MAX_LICENSES) {
      _addError('You can keep track of ' + MAX_LICENSES + ' licenses here.');
      return;
    }
    var taken = {};
    _rows.forEach(function (r) { taken[r.key] = 1; });
    _rows.push({ name: name, key: _keyFor(name, taken), custom: true });
    _renderRows();
    _openAdd(false);
    /* The render emptied every box, so the panel re-reads itself rather
       than trying to carry them across: the server is the authority for
       what is in this list, and the save below has just told it. */
    _save().then(function () { _load(); });
  }

  function _syncAddButton() {
    var btn = document.getElementById('proAddLicenseBtn');
    if (!btn) return;
    var full = _rows.length >= MAX_LICENSES;
    btn.disabled = full;
    btn.style.opacity = full ? '0.45' : '1';
    btn.style.cursor = full ? 'not-allowed' : 'pointer';
    btn.title = full
      ? 'You can keep track of ' + MAX_LICENSES + ' licenses here.'
      : 'Add a license or permit of your own — another PRO, a jukebox or '
        + 'dance license, anything you want the expiry reminder for.';
  }

  async function _onFileChosen() {
    var input = document.getElementById('proLicenseFileInput');
    if (!input || !input.files.length || !_uploadTarget) return;
    var vid = _venueId();
    if (!vid) return;
    var key = _keyOf(_uploadTarget);
    var fileEl = document.getElementById('pro_' + key + '_file');
    if (fileEl) fileEl.innerHTML = '<span style="color: var(--cyan);">Uploading...</span>';
    var fd = new FormData();
    fd.append('file', input.files[0]);
    try {
      var res = await fetch('/api/venues/' + vid + '/pro-licenses/'
                            + encodeURIComponent(_uploadTarget) + '/upload', {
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
    var fileEl = document.getElementById('pro_' + _keyOf(proName) + '_file');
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
      _status('✓ License file removed', '#22c55e');
    } catch (e) {
      if (fileEl) fileEl.innerHTML = prev;
      _status('✗ ' + (e && e.message ? e.message : 'Could not remove the file'),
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

  /* Remove a whole license the venue added. Unlike the file Remove above,
     this one really does take the number, the date, the annual fee and
     any uploaded PDF -- so the confirmation names all four, and it names
     the annual fee in particular, because losing that moves the figure in
     the calculator below with nothing else on screen to explain it. */
  async function _removeRow(proName) {
    var vid = _venueId();
    if (!vid) return;
    _status('Removing...', 'var(--text-gray)');
    try {
      var res = await fetch('/api/venues/' + vid + '/pro-licenses/'
                            + encodeURIComponent(proName),
                            { method: 'DELETE', credentials: 'include' });
      if (!res.ok) {
        var msg = await (window.gfErrText
          ? window.gfErrText(res, 'Could not remove that license')
          : Promise.resolve('Could not remove that license'));
        throw new Error(msg || 'Could not remove that license');
      }
      var row = _rowFor(proName);
      if (row) _rows = _rows.filter(function (r) { return r !== row; });
      _renderRows();
      /* Re-read rather than trusting the screen: the render emptied every
         box, and the recovery total has to come back from the server now
         that an annual fee has gone with the row. */
      await _load();
      _status('✓ License removed', '#22c55e');
    } catch (e) {
      _status('✗ ' + (e && e.message ? e.message : 'Could not remove that license'),
              '#ef4444');
    }
  }

  window.gfRemoveProLicenseRow = function (proName) {
    if (typeof window.showConfirm !== 'function') { _removeRow(proName); return; }
    window.showConfirm(
      'Remove ' + proName + ' from your licenses?',
      'This takes the whole row: the license number, the expiry date, the '
        + 'annual fee and any PDF you attached. The annual fee is part of the '
        + 'total the per-show figure below is worked out from, so that figure '
        + 'may change. This cannot be undone — you would have to add it again.',
      async function () {
        window.closeAllModals();
        await _removeRow(proName);
      },
      null,
      { tone: 'warning', confirmLabel: 'Remove License', confirmStyle: 'danger' }
    );
  };

  /* Called by `switchEmailSubTab` when the Licensing sub-tab opens.
     Keyed on the VENUE, never a has-run flag: correcting the venue must
     re-fetch, re-opening the same tab must not. */
  window.gfOpenLicensingPanel = function () {
    if (!_rows.length) _setRows([]);
    _delegate();
    var host = document.getElementById('proLicenseRows');
    if (host && !host.children.length) _renderRows();
    _bind();
    var vid = _venueId();
    if (!vid || _loadedFor === String(vid)) { _recalc(); return; }
    _loadedFor = String(vid);
    _load();
  };
})();
