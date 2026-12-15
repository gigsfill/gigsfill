// Audit fix (May 2026 part 7): HTML/attr escape helpers. Artist + venue names,
// cities, gig titles etc were interpolated raw into innerHTML and inline
// onclick string args. _vcg_esc neutralizes HTML; _vcg_attr also escapes
// apostrophes, double-quotes, and backslashes for inline event-handler args.
function _vcg_esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}
function _vcg_attr(s) {
  return String(s == null ? '' : s)
    .replace(/\\/g, '\\\\')
    .replace(/'/g, '\\&#39;')
    .replace(/"/g, '\\&quot;')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

document.addEventListener("DOMContentLoaded", async () => {
  const params = new URLSearchParams(window.location.search);
  const venueId = params.get("venue_id");
  if (!venueId) {
    document.body.innerHTML = '<div style="padding: 40px; text-align: center;">Missing venue_id parameter</div>';
    return;
  }

  const calendarEl = document.getElementById("calendar");
  const monthLabel = document.getElementById("monthLabel");
  const prevBtn = document.getElementById("prevMonth");
  const nextBtn = document.getElementById("nextMonth");
  
  // Second calendar for search tab
  const calendarEl2 = document.getElementById("calendar2");
  const monthLabel2 = document.getElementById("monthLabel2");
  const prevBtn2 = document.getElementById("prevMonth2");
  const nextBtn2 = document.getElementById("nextMonth2");

  const modal = document.getElementById("gigModal");
  const saveBtn = document.getElementById("saveGig");
  const cancelBtn = document.getElementById("cancelGig");
  let _recurringSnapshot = null; // snapshot of recurring UI state on modal open
  const deleteBtn = document.getElementById("deleteGig");

  const gigDateInput = document.getElementById("gigDate");
  const titleInput = document.getElementById("gigTitle");
  const startInput = document.getElementById("gigStart") || { value: "" };
  const endInput = document.getElementById("gigEnd") || { value: "" };
  const payDollarsInput = document.getElementById("default_pay_dollars") || { value: "" };
  const payCentsInput = document.getElementById("default_pay_cents") || { value: "" };

  const notesInput = document.getElementById("gigNotes");
  
  // v93: New inputs for artist type and recurring
  const artistTypeInput = document.getElementById("gigArtistType");
  const bandFormatOptions = document.getElementById("bandFormatOptions");
  const styleOptions = document.getElementById("styleOptions");
  const recurringCheckbox = document.getElementById("recurringGig");
  const recurringOptions = document.getElementById("recurringOptions");
  
  // Format number with commas
  function formatWithCommas(value) {
    // Remove all non-digits
    const digits = value.replace(/\D/g, '');
    // Add commas
    return digits.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }
  
  // Format date for display (YYYY-MM-DD to readable format)
  function formatDateForDisplay(dateStr) {
    if (!dateStr) return '';
    const [year, month, day] = dateStr.split('-');
    const date = new Date(parseInt(year), parseInt(month) - 1, parseInt(day));
    const options = { weekday: 'long', year: 'numeric', month: 'short', day: 'numeric' };
    return date.toLocaleDateString('en-US', options);
  }

  // === RECURRING END TYPE CONTROL ===
  const endTypeCheckboxes = document.querySelectorAll('input[name="endType"]');
  const endAfterInput = document.getElementById('endAfter');
  const endByInput = document.getElementById('endBy');

  // Clamp "End After X week(s)" to the 1–104 range. The HTML max="104"
  // alone only kicks in at form-submit time on type=number, so users can
  // still type 999. This live clamp keeps the visible value in range as
  // they type and on blur.
  if (endAfterInput) {
    const _clampEndAfter = () => {
      if (endAfterInput.value === '') return;
      const n = parseInt(endAfterInput.value, 10);
      if (isNaN(n)) { endAfterInput.value = ''; return; }
      if (n > 104) endAfterInput.value = '104';
      else if (n < 1) endAfterInput.value = '1';
    };
    endAfterInput.addEventListener('input', _clampEndAfter);
    endAfterInput.addEventListener('blur', _clampEndAfter);
  }

  function _captureRecurringSnapshot() {
    _recurringSnapshot = {
      recurWeeks: document.getElementById('recurWeeks')?.value || '1',
      checked: recurringCheckbox ? recurringCheckbox.checked : false,
      optionsDisplay: recurringOptions ? recurringOptions.style.display : 'none',
      daySun: document.getElementById('daySun')?.checked || false,
      dayMon: document.getElementById('dayMon')?.checked || false,
      dayTue: document.getElementById('dayTue')?.checked || false,
      dayWed: document.getElementById('dayWed')?.checked || false,
      dayThu: document.getElementById('dayThu')?.checked || false,
      dayFri: document.getElementById('dayFri')?.checked || false,
      daySat: document.getElementById('daySat')?.checked || false,
      endType: document.querySelector('input[name="endType"]:checked')?.value || 'after',
      endAfter: endAfterInput ? endAfterInput.value : '',
      endBy: endByInput ? endByInput.value : '',
      pendingDetach: selectedGig ? !!selectedGig._pendingDetach : false,
    };
  }

  function _restoreRecurringSnapshot() {
    if (!_recurringSnapshot) return;
    const s = _recurringSnapshot;
    const rw = document.getElementById('recurWeeks');
    if (rw) rw.value = s.recurWeeks;
    if (recurringCheckbox) { recurringCheckbox.checked = s.checked; }
    if (recurringOptions) recurringOptions.style.display = s.optionsDisplay;
    ['daySun','dayMon','dayTue','dayWed','dayThu','dayFri','daySat'].forEach(id => {
      const el = document.getElementById(id);
      if (el) el.checked = s[id];
    });
    document.querySelectorAll('input[name="endType"]').forEach(r => {
      r.checked = r.value === s.endType;
    });
    if (endAfterInput) {
      endAfterInput.value = s.endAfter;
      endAfterInput.disabled = s.endType !== 'after';
    }
    if (endByInput) {
      endByInput.value = s.endBy;
      endByInput.disabled = s.endType !== 'by';
    }
    if (selectedGig) selectedGig._pendingDetach = s.pendingDetach;
    _recurringSnapshot = null;
  }

  function setEndType(selected) {
    endTypeCheckboxes.forEach(cb => {
      cb.checked = cb === selected;
    });

    endAfterInput.disabled = selected.value !== 'after';
    endByInput.disabled = selected.value !== 'by';
  }

  endTypeCheckboxes.forEach(cb => {
    cb.addEventListener('change', () => {
      if (!cb.checked) {
        cb.checked = true; // prevent unchecking all
        return;
      }
      setEndType(cb);
    });
  });

  // Force default on modal open
  function resetEndType() {
    const defaultCb =
      document.querySelector('input[name="endType"][value="after"]') ||
      endTypeCheckboxes[0];
    setEndType(defaultCb);
  }

  // v93 FIX: Guard artist type handler - NOW DISABLED (per-slot artist type)
  // Global artistTypeInput kept for backward compat but hidden
  // Slot builder is always visible

  // Initialize slot builder with Slot 1 on page load if empty
  if (document.getElementById('slotList') && document.getElementById('slotList').children.length === 0) {
    // Will be populated when modal opens
  }

  // ── HOLD GIG (Jun 2026) ─────────────────────────────────────────────
  // Single-gig only in Phase 1: hide the entire Hold panel + toggle row
  // when Recurring is active, restore when it's off. Phase 5 will
  // extend this to series with per-gig hold assignment.
  //
  // UI redesigned to match other site interactions:
  //   - Email-artists toggle: header-pill button (off = black, on = green)
  //   - Two-column picker:
  //       right column: master list of preferred artists with checkboxes
  //                     (in venue's My Artists drag-rank order)
  //       left column:  selected artists, drag-and-drop to reorder
  //   - Master-list rows highlight when their checkbox is on (visual
  //     parity with the left column)
  //   - window._holdArtistOrder remains the canonical ordered list
  //     of artist_id ints; both columns re-render off it.
  const holdCheckbox = document.getElementById('holdGigCheckbox');
  const holdPanel = document.getElementById('holdGigPanel');
  const holdToggleRow = document.getElementById('holdGigToggleRow');
  const holdMasterList = document.getElementById('holdArtistPickerList');
  const holdSelectedList = document.getElementById('holdSelectedList');
  // 2026-09-16: `holdEmailArtistsBtn` removed. Hold flow always emails
  // artists in sequence — see gig_hold.py. `hold_email_artists` is
  // hardcoded to true wherever the payload is built below.
  // Master data fetched from /preferred-artists, keyed by artist_id
  window._holdArtistMap = {};
  window._holdArtistOrder = [];

  // ── Disabled-state check (Jun 2026) — THE GATE IS REAL. ──
  // It is `_updateHoldPillState()`, a little way below, and it reaches
  // the pill through `holdCheckbox.closest('.recurring-master-pill')`
  // — the SHARED class. That spelling is why a 2026-12-15 sweep for
  // `hold-master-pill` reported this file clean and a comment was
  // written here asserting no such gate existed. It did, it was
  // disabling the pill on every modal open, and the wrong note stood
  // for several hours. A sweep reports coverage of exactly the
  // spellings it can see.
  // What the gate does now is pick a SENTENCE, never take the control
  // away — see the long note on `_updateHoldPillState`. The paragraph
  // below still records what hold mode genuinely requires.
  // Hold mode requires EVERY slot to be fully filled out — venue is
  // pre-offering the gig as-is. A half-configured slot would mean the
  // accepting artist sees garbage fields in their offer email. Required
  // per slot:
  //   - start_time + end_time
  //   - pay > 0 (flat) OR door guarantee > 0 (door deal)
  //   - artist_type set
  //   - if artist_type === 'Live Band': at least one band_format AND
  //     at least one style picked (these are the .slot-lineup-cb and
  //     .slot-style-cb checkbox pills)
  // ─── Slot time helpers (2026-09-17) ────────────────────────────────
  // Slot start/end fields are `<input type="text">` (was `type="time"`,
  // switched so Firefox's non-hideable clock glyph goes away). Canonical
  // 24h value lives on `dataset.time24`; visible `.value` shows 12h
  // ("7:00 PM"). Every reader in this file goes through `_slot24Get`
  // so they always get the wire-format string the backend expects.
  function _slotParseLoose(raw) {
    if (raw == null) return null;
    const s = String(raw).trim().toUpperCase().replace(/\s+/g, '');
    if (!s) return null;
    // Match: H, HH, H:MM, HH:MM, optionally followed by AM/PM (or A/P).
    const m = s.match(/^(\d{1,2})(?::(\d{2}))?(AM|PM|A|P)?$/);
    if (!m) return null;
    let h = parseInt(m[1], 10);
    const min = parseInt(m[2] || '0', 10);
    let ampm = m[3] || '';
    if (ampm === 'A') ampm = 'AM';
    else if (ampm === 'P') ampm = 'PM';
    if (isNaN(h) || isNaN(min) || min > 59) return null;
    if (ampm === 'AM') {
      if (h < 1 || h > 12) return null;
      if (h === 12) h = 0;
    } else if (ampm === 'PM') {
      if (h < 1 || h > 12) return null;
      if (h !== 12) h += 12;
    } else {
      // No AM/PM → treat as 24h. 0-23 only.
      if (h > 23) return null;
    }
    return `${String(h).padStart(2, '0')}:${String(min).padStart(2, '0')}`;
  }
  function _slot12Format(hhmm24) {
    if (!hhmm24) return '';
    const [h, m] = String(hhmm24).split(':').map(Number);
    if (isNaN(h) || isNaN(m)) return '';
    const ampm = h >= 12 ? 'PM' : 'AM';
    const hr = h % 12 || 12;
    return `${hr}:${String(m).padStart(2, '0')} ${ampm}`;
  }
  function _slot24Get(el) {
    if (!el) return '';
    if (el.dataset && el.dataset.time24) return el.dataset.time24;
    // Fallback for a freshly-typed value that hasn't been normalized yet.
    return _slotParseLoose(el.value) || '';
  }
  function _slotNormalizeInput(el) {
    if (!el) return;
    // Segmented widget path (2026-09-17 revision): wrapper span with
    // .slot-time-hh + .slot-time-mm + .slot-time-ampm children.
    if (el.classList && el.classList.contains('slot-time-wrap')) {
      _slotTimeSync(el);
      return;
    }
    // Legacy single-input path (kept in case an older widget slipped in).
    const parsed = _slotParseLoose(el.value);
    if (parsed) {
      el.dataset.time24 = parsed;
      el.value = _slot12Format(parsed);
      el.classList.remove('slot-time-error');
    } else if (!el.value || el.value.trim() === '') {
      // Cleared field is not an error. The old `el.value && ...` guard
      // could never be true — `''` is falsy, so an empty field fell
      // through to the error branch below and lit up red.
      el.dataset.time24 = '';
      el.classList.remove('slot-time-error');
    } else {
      el.dataset.time24 = '';
      el.classList.add('slot-time-error');
    }
  }

  // ─── Segmented HH:MM AM/PM widget ─────────────────────────────────
  // Wrap span carries the .slot-start / .slot-end class + data-time24.
  // Inside: `<input class="slot-time-hh">`, `<input class="slot-time-mm">`,
  // `<span class="slot-time-ampm">`. `_slot24Get(wrap)` returns
  // wrap.dataset.time24 so every existing consumer keeps working unchanged.
  function _slotBuildTimeHTML(extraClass, value24) {
    const parts = String(value24 || '').split(':');
    const h24 = parseInt(parts[0], 10);
    const m   = parseInt(parts[1], 10);
    const hasVal = !isNaN(h24) && !isNaN(m);
    const isPM = hasVal ? (h24 >= 12) : false;
    const h12  = hasVal ? (h24 % 12 || 12) : NaN;
    const hStr = hasVal ? String(h12).padStart(2, '0') : '';
    const mStr = hasVal ? String(m).padStart(2, '0')   : '';
    const ampm = isPM ? 'PM' : 'AM';
    return `<span class="${extraClass} slot-time-wrap" data-time24="${value24 || ''}"
      style="display:inline-flex;align-items:center;gap:1px;
             flex:0 0 auto;box-sizing:border-box;
             background:rgba(255,255,255,0.02);
             border:1px solid var(--border);border-radius:6px;
             padding:2px 6px;font-size:0.85rem;font-weight:700;
             color:var(--text);white-space:nowrap;line-height:1.2;">
      <input class="slot-time-hh" inputmode="numeric" maxlength="2"
             value="${hStr}" placeholder="HH" aria-label="Hour"
             style="width:2ch;background:transparent;border:0;color:inherit;
                    text-align:center;padding:0;margin:0;font:inherit;outline:none;">
      <span style="opacity:0.55;">:</span>
      <input class="slot-time-mm" inputmode="numeric" maxlength="2"
             value="${mStr}" placeholder="MM" aria-label="Minute"
             style="width:2ch;background:transparent;border:0;color:inherit;
                    text-align:center;padding:0;margin:0;font:inherit;outline:none;">
      <span class="slot-time-ampm" role="button" tabindex="0"
            aria-label="AM or PM — click to toggle"
            title="Click to toggle AM/PM"
            style="cursor:pointer;padding:0 4px;margin-left:3px;
                   user-select:none;color:inherit;font:inherit;
                   text-decoration:underline;text-decoration-color:rgba(148,163,184,0.4);
                   text-underline-offset:2px;">${ampm}</span>
    </span>`;
  }

  function _slotTimeSync(wrap) {
    if (!wrap) return;
    const hh   = wrap.querySelector('.slot-time-hh');
    const mm   = wrap.querySelector('.slot-time-mm');
    const ampm = wrap.querySelector('.slot-time-ampm');
    if (!hh || !mm || !ampm) return;
    let h = parseInt((hh.value || '').replace(/\D/g, ''), 10);
    let m = parseInt((mm.value || '').replace(/\D/g, ''), 10);
    const isPM = (ampm.textContent || 'AM').trim().toUpperCase() === 'PM';
    if (hh.value.trim() === '' && mm.value.trim() === '') {
      wrap.dataset.time24 = '';
      return;
    }
    if (isNaN(h) || h < 1 || h > 12) {
      // Clamp obvious errors (0 -> 12, 13+ -> 12). Leave truly empty
      // fields blank so validation catches "incomplete slot".
      if (h === 0) h = 12;
      else if (isNaN(h)) { wrap.dataset.time24 = ''; return; }
      else if (h > 12)   h = 12;
    }
    if (isNaN(m) || m < 0 || m > 59) m = isNaN(m) ? 0 : Math.min(59, Math.max(0, m));
    hh.value = String(h).padStart(2, '0');
    mm.value = String(m).padStart(2, '0');
    let h24 = (h === 12) ? 0 : h;
    if (isPM) h24 += 12;
    wrap.dataset.time24 = `${String(h24).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
  }

  function _slotSetValue24(wrap, hhmm24) {
    if (!wrap) return;
    const parts = String(hhmm24 || '').split(':');
    const h24 = parseInt(parts[0], 10);
    const m   = parseInt(parts[1], 10);
    const hh   = wrap.querySelector('.slot-time-hh');
    const mm   = wrap.querySelector('.slot-time-mm');
    const ampm = wrap.querySelector('.slot-time-ampm');
    if (!hh || !mm || !ampm) return;
    if (isNaN(h24) || isNaN(m)) {
      wrap.dataset.time24 = '';
      hh.value = ''; mm.value = ''; ampm.textContent = 'AM';
      return;
    }
    const isPM = h24 >= 12;
    const h12  = h24 % 12 || 12;
    hh.value = String(h12).padStart(2, '0');
    mm.value = String(m).padStart(2, '0');
    ampm.textContent = isPM ? 'PM' : 'AM';
    wrap.dataset.time24 = `${String(h24).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
  }

  function _slotWireTimeWidget(wrap, onFullyBlurred) {
    const hh   = wrap.querySelector('.slot-time-hh');
    const mm   = wrap.querySelector('.slot-time-mm');
    const ampm = wrap.querySelector('.slot-time-ampm');
    if (!hh || !mm || !ampm) return;
    const selectAll = e => setTimeout(() => { try { e.target.select(); } catch (_) {} }, 0);
    [hh, mm].forEach(inp => {
      inp.addEventListener('focus', selectAll);
      inp.addEventListener('click', selectAll);
      inp.addEventListener('input', () => {
        // digits only, cap at 2 chars
        const cleaned = inp.value.replace(/\D/g, '').slice(0, 2);
        if (cleaned !== inp.value) inp.value = cleaned;
        // Auto-advance from hour → minute once 2 digits entered
        if (inp === hh && cleaned.length === 2) mm.focus();
      });
    });
    // Clicking AM/PM just flips the label + resyncs data-time24. The
    // auto-correct popup is intentionally NOT fired here — it only runs
    // when the user actually leaves the widget (focusout below). That
    // way flipping the toggle mid-edit doesn't nag them.
    ampm.addEventListener('click', () => {
      ampm.textContent = (ampm.textContent || 'AM').trim().toUpperCase() === 'AM' ? 'PM' : 'AM';
      _slotTimeSync(wrap);
      wrap.dispatchEvent(new Event('change', { bubbles: true }));
    });
    ampm.addEventListener('keydown', (e) => {
      if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); ampm.click(); }
    });
    // Fire the pipeline (sync + change + auto-correct hook) only when
    // focus actually leaves the whole widget — not on the intra-widget
    // hh → mm → ampm hops.
    wrap.addEventListener('focusout', (e) => {
      if (wrap.contains(e.relatedTarget)) return;
      _slotTimeSync(wrap);
      wrap.dispatchEvent(new Event('change', { bubbles: true }));
      if (typeof onFullyBlurred === 'function') onFullyBlurred();
    });
  }

  /* WHAT IS STILL MISSING BEFORE THIS GIG CAN BE OFFERED, in words.
     One definition: `_gigReadyForHold()` is "no gaps", so the pill
     state and the sentence shown to the venue cannot disagree about
     what is wrong. Returns [] when the gig is ready. */
  function _holdReadinessGaps() {
    const rows = Array.from(document.querySelectorAll('#slotList .slot-row'));
    if (rows.length === 0) return ['Add at least one time slot.'];
    const gaps = [];
    rows.forEach((row, i) => {
      const n = rows.length > 1 ? ('Slot ' + (i + 1) + ': ') : '';
      const start = _slot24Get(row.querySelector('.slot-start'));
      const end = _slot24Get(row.querySelector('.slot-end'));
      const type = row.querySelector('.slot-artist-type')?.value;
      const doorOn = !!row.querySelector('.slot-door-checkbox')?.checked;
      const pay = parseFloat((row.querySelector('.slot-pay-amount')?.value || '0').replace(/,/g, '')) || 0;
      const guarRaw = parseFloat((row.querySelector('.slot-door-guarantee')?.value || '0').replace(/,/g, '')) || 0;
      const doorPctRaw = parseInt(row.querySelector('.slot-door-pct')?.value || '0', 10) || 0;
      if (!start || !end) gaps.push(n + 'set the start and end time.');
      if (!type) gaps.push(n + 'choose an artist type.');
      if (doorOn ? !(guarRaw > 0 && doorPctRaw > 0) : !(pay > 0)) {
        gaps.push(n + (doorOn
          ? 'enter both a guarantee and a % of the door.'
          : 'enter the pay.'));
      }
      if (type === 'Live Band') {
        if (!row.querySelectorAll('.slot-lineup-cb:checked').length) {
          gaps.push(n + 'pick a lineup.');
        }
        if (!row.querySelectorAll('.slot-style-cb:checked').length) {
          gaps.push(n + 'pick at least one style.');
        }
        // Same guard as the save path: no pills on screen, no requirement.
        if (row.querySelector('.slot-rep-cb')
            && !row.querySelectorAll('.slot-rep-cb:checked').length) {
          gaps.push(n + 'pick a repertoire.');
        }
      }
    });
    return gaps;
  }

  // Returns false on the first incomplete slot encountered.
  function _gigReadyForHold() {
    const rows = document.querySelectorAll('#slotList .slot-row');
    if (rows.length === 0) return false;
    for (const row of rows) {
      const start = _slot24Get(row.querySelector('.slot-start'));
      const end = _slot24Get(row.querySelector('.slot-end'));
      const type = row.querySelector('.slot-artist-type')?.value;
      const doorOn = !!row.querySelector('.slot-door-checkbox')?.checked;
      const pay = parseFloat((row.querySelector('.slot-pay-amount')?.value || '0').replace(/,/g, '')) || 0;
      const guarRaw = parseFloat((row.querySelector('.slot-door-guarantee')?.value || '0').replace(/,/g, '')) || 0;
      const doorPctRaw = parseInt(row.querySelector('.slot-door-pct')?.value || '0', 10) || 0;
      // Door slots require BOTH a guarantee AND a door %, per venue
      // direction (a slot can't be all-guarantee or all-door — both
      // pieces must be entered explicitly).
      const hasMoney = doorOn ? (guarRaw > 0 && doorPctRaw > 0) : pay > 0;
      if (!start || !end || !type || !hasMoney) return false;
      if (type === 'Live Band') {
        const hasFormat = row.querySelectorAll('.slot-lineup-cb:checked').length > 0;
        const hasStyle = row.querySelectorAll('.slot-style-cb:checked').length > 0;
        // Same guard as the save path: no pills on screen, no requirement.
        const hasRep = !row.querySelector('.slot-rep-cb')
                    || row.querySelectorAll('.slot-rep-cb:checked').length > 0;
        if (!hasFormat || !hasStyle || !hasRep) return false;
      }
    }
    return true;
  }

  /* THE PILL IS NEVER DISABLED (2026-12-15).
     ────────────────────────────────────────────────────────────────
     This function used to set `opacity: 0.4`, `cursor: not-allowed`
     and `pointer-events: none` on the pill whenever the gig was not
     yet complete. A freshly-opened Create Gig modal has ONE EMPTY
     SLOT, so `_gigReadyForHold()` is false the moment the modal opens
     and the pill was dead on arrival, every time, for every venue.
     That is the whole of the owner's report, made three times:
     *"Hold Gig option is blackened out, not sure why"*, then
     *"Hold gig is still blackend out"*, then *"it doesn't do
     anything"*.

     Its only explanation was `pill.title` -- a hover tooltip, which a
     TOUCH DEVICE NEVER SHOWS, and every one of those reports came
     from an iPad. A refusal that explains nothing reads as a broken
     screen; a refusal that explains itself only on a device the
     person is not using is the same thing.

     `pointer-events: none` also means the element never receives the
     event at all, so no handler -- including the capture-phase slot
     lock's exemption -- can reach it.

     The pill only OPENS A PANEL. Nothing is committed by ticking it:
     `validateSlots()` / `validateSlotArtistTypes()` still gate
     `createSingleGig`, and the offer only goes out when the gig is
     saved. So the readiness check now PICKS THE SENTENCE rather than
     taking the control away, and the venue can set a hold up while
     still pricing the night -- `_wireHoldReadinessWatchers` already
     re-renders the picker as the slot is filled in.

     Nor is the checkbox force-unticked any more: editing the pay of a
     gig you had already set a hold on used to silently drop the hold. */
  function _updateHoldPillState() {
    if (!holdCheckbox) return;
    const pill = holdCheckbox.closest('.recurring-master-pill');
    if (!pill) return;
    const gaps = _holdReadinessGaps();
    // Never muted, never inert -- see the note above.
    pill.style.opacity = '';
    pill.style.cursor = 'pointer';
    pill.style.pointerEvents = '';
    pill.title = gaps.length
      ? ('You can set this up now. Still to fill in: ' + gaps.join(' '))
      : '';
    _renderHoldReadinessNote(gaps);
  }

  /* The sentence the venue actually reads, inside the panel, where a
     tooltip cannot go. Drawn only while the panel is open. */
  function _renderHoldReadinessNote(gaps) {
    if (!holdPanel) return;
    let note = document.getElementById('holdReadinessNote');
    if (!gaps || !gaps.length) {
      if (note) note.remove();
      return;
    }
    if (!note) {
      note = document.createElement('p');
      note.id = 'holdReadinessNote';
      note.style.cssText = 'font-size:0.74rem;color:#fcd34d;'
        + 'background:rgba(245,158,11,0.10);border:1px solid rgba(245,158,11,0.35);'
        + 'border-radius:6px;padding:8px 10px;margin:6px 0 12px;line-height:1.45;';
      holdPanel.insertBefore(note, holdPanel.firstChild);
    }
    note.innerHTML = '<b>You can line this up now.</b> The offer goes out '
      + 'when you save the gig &mdash; still to fill in: '
      + _escHtml(gaps.join(' '));
  }

  // Re-check whenever slot fields change. Delegated listener handles
  // dynamically-added slot rows too.
  function _wireHoldReadinessWatchers() {
    const slotList = document.getElementById('slotList');
    if (!slotList) return;
    const handler = () => {
      _updateHoldPillState();
      // Also re-filter + re-render the preferred-artist picker if it's
      // already loaded (slot type changes the set of matching artists)
      if (holdMasterList && holdMasterList._loaded && holdPanel?.style.display === 'block') {
        _renderHoldMasterFromCache();
      }
    };
    ['change', 'input', 'blur'].forEach(evt => {
      slotList.addEventListener(evt, handler, true);
    });
    // Also observe DOM mutations so the pill state refreshes when slot
    // rows are populated programmatically (e.g. when opening the Edit
    // modal for an existing gig — addSlotRow injects rows synchronously
    // and no input events fire, so the previous handlers wouldn't catch
    // that case). MutationObserver fires once per row added/removed.
    try {
      const mo = new MutationObserver(() => _updateHoldPillState());
      mo.observe(slotList, { childList: true, subtree: false });
    } catch (_) {}
    // First call
    _updateHoldPillState();
  }
  // Run once on load + once per slot mutation. We hook via a setTimeout
  // since the slot DOM is built later in DOMContentLoaded.
  setTimeout(_wireHoldReadinessWatchers, 0);
  // Expose for openGigModal to nudge the pill on existing-gig edit.
  window._updateHoldPillState = _updateHoldPillState;

  // 2026-09-16: "Email artist(s) immediately" toggle removed. Hold flow
  // always emails the current offer holder; silent-only mode was risky
  // (artist had to notice the offer in-app or lose the 24h window).

  function _escHtml(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
      '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
    }[c]));
  }

  // Render the LEFT column (selected, ordered). Each row is draggable;
  // dragging onto another row inserts before/after based on cursor Y.
  function _renderHoldSelected() {
    if (!holdSelectedList) return;
    if (!window._holdArtistOrder.length) {
      holdSelectedList.innerHTML = '<div class="holdSelectedEmpty" style="padding:18px;text-align:center;color:var(--text-gray);font-size:0.76rem;font-style:italic;">Click artists on the right to add them here.</div>';
      return;
    }
    holdSelectedList.innerHTML = window._holdArtistOrder.map((aid, i) => {
      const nm = _escHtml(window._holdArtistMap[aid] || ('Artist ' + aid));
      const paySuffix = (window._holdPayForArtist ? window._holdPayForArtist(aid) : '');
      return `<div class="hold-sel-row" draggable="true" data-aid="${parseInt(aid, 10)}">
        <span class="hold-handle" aria-hidden="true">⋮⋮</span>
        <span class="hold-pos">${i + 1}.</span>
        <span class="hold-name" style="flex:1;">${nm} <span style="opacity:0.65;font-weight:400;">(${paySuffix})</span></span>
        <button type="button" class="hold-remove" data-aid="${parseInt(aid, 10)}" title="Remove from offer list" aria-label="Remove">×</button>
      </div>`;
    }).join('');
    _wireHoldDnd();
    _wireHoldRemove();
  }

  function _wireHoldRemove() {
    holdSelectedList.querySelectorAll('.hold-remove').forEach(btn => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const aid = parseInt(btn.dataset.aid, 10);
        window._holdArtistOrder = window._holdArtistOrder.filter(x => x !== aid);
        // Flip the master-list button back to its off state so the
        // two columns stay in lockstep.
        const masterBtn = holdMasterList?.querySelector(`.hold-master-row[data-aid="${aid}"]`);
        if (masterBtn) masterBtn.classList.remove('is-selected');
        _renderHoldSelected();
      });
    });
  }

  function _wireHoldDnd() {
    let draggingEl = null;
    holdSelectedList.querySelectorAll('.hold-sel-row').forEach(row => {
      row.addEventListener('dragstart', (e) => {
        draggingEl = row;
        row.classList.add('dragging');
        // Firefox requires dataTransfer.setData to start the drag
        try { e.dataTransfer.setData('text/plain', row.dataset.aid); } catch(_) {}
        e.dataTransfer.effectAllowed = 'move';
      });
      row.addEventListener('dragend', () => {
        row.classList.remove('dragging');
        holdSelectedList.querySelectorAll('.drag-over').forEach(r => r.classList.remove('drag-over'));
        draggingEl = null;
      });
      row.addEventListener('dragover', (e) => {
        e.preventDefault();
        e.dataTransfer.dropEffect = 'move';
        // Visual marker: row that the dragging item will land before
        holdSelectedList.querySelectorAll('.drag-over').forEach(r => r.classList.remove('drag-over'));
        if (row !== draggingEl) row.classList.add('drag-over');
      });
      row.addEventListener('drop', (e) => {
        e.preventDefault();
        if (!draggingEl || draggingEl === row) return;
        const from = parseInt(draggingEl.dataset.aid, 10);
        const to = parseInt(row.dataset.aid, 10);
        const fromIdx = window._holdArtistOrder.indexOf(from);
        let toIdx = window._holdArtistOrder.indexOf(to);
        if (fromIdx < 0 || toIdx < 0) return;
        // Move `from` to position `toIdx`. If dragging downward, the
        // removed item shifts indices — adjust.
        window._holdArtistOrder.splice(fromIdx, 1);
        if (fromIdx < toIdx) toIdx -= 1;
        window._holdArtistOrder.splice(toIdx, 0, from);
        _renderHoldSelected();
      });
    });
    // Also accept drops on the list container itself → append to end
    holdSelectedList.addEventListener('dragover', (e) => { e.preventDefault(); });
    holdSelectedList.addEventListener('drop', (e) => {
      if (!draggingEl) return;
      // If dropped on the container's padding (not on a row), append
      if (e.target === holdSelectedList) {
        const from = parseInt(draggingEl.dataset.aid, 10);
        const fromIdx = window._holdArtistOrder.indexOf(from);
        if (fromIdx >= 0) {
          window._holdArtistOrder.splice(fromIdx, 1);
          window._holdArtistOrder.push(from);
          _renderHoldSelected();
        }
      }
    });
  }

  // Type-match: an artist is eligible for a slot when their artist_type
  // matches the slot's artist_type. If the slot specifies band_formats
  // and/or styles, we ALSO require overlap (any of slot's formats/styles
  // appears in the artist's). This mirrors backend _check_artist_matches_gig.
  function _csvSet(s) {
    if (!s) return null;
    return new Set(String(s).split(/[,;]/).map(x => x.trim()).filter(Boolean));
  }
  function _artistMatchesSlot(artist, slot) {
    if (!slot.artist_type) return false;
    if (!artist.artist_type) return false;
    if (artist.artist_type !== slot.artist_type) return false;
    // Slot formats: optional refinement
    const slotFmt = _csvSet(slot.band_formats);
    if (slotFmt && slotFmt.size > 0) {
      const aFmt = _csvSet(artist.band_formats) || new Set();
      const hit = [...aFmt].some(x => slotFmt.has(x));
      if (!hit) return false;
    }
    const slotStyles = _csvSet(slot.styles);
    if (slotStyles && slotStyles.size > 0) {
      const aStyles = _csvSet(artist.styles) || new Set();
      const hit = [...aStyles].some(x => slotStyles.has(x));
      if (!hit) return false;
    }
    return true;
  }
  function _artistMatchesAnySlot(artist) {
    const slots = (typeof getSlotData === 'function' ? getSlotData() : []);
    if (!slots.length) return true;  // no slots yet → show all
    /* NOT NARROWED YET is not the same as NOTHING MATCHES (2026-12-15).
       `_artistMatchesSlot` opens with `if (!slot.artist_type) return
       false`, so a slot whose type has not been chosen filters out
       EVERY artist -- and the empty state then reads "None of your
       preferred artists match the artist type set on the slot(s)
       above" about a slot that has no type set at all: an
       accurate-sounding sentence saying the opposite of the truth,
       which is the worst shape of this failure.

       It was unreachable while the Hold pill was disabled until the
       gig was complete. The pill is live from the start now, so the
       unfiltered case has to mean "not narrowed", exactly as the
       no-slots line above already does. Once ANY slot names a type the
       filter applies as before, and the empty message becomes true. */
    if (!slots.some(s => s.artist_type)) return true;
    return slots.some(s => _artistMatchesSlot(artist, s));
  }

  // Cache the loaded approved list so we can re-filter without
  // re-fetching when slot types change.
  let _holdApprovedCache = null;

  // Artist-type → icon for the picker. Matches the slot type select
  // options (line 943-946 in this file): 🎸 Live Band, 🎧 DJ, 🎤
  // Comedian, ❓ Trivia Host. Future types: add here.
  const HOLD_TYPE_ICON = {
    'Live Band': '🎸',
    'DJ': '🎧',
    'Comedian': '🎤',
    'Trivia Host': '❓',
  };
  function _holdTypeIcon(t) { return HOLD_TYPE_ICON[t] || '🎵'; }

  function _renderHoldMasterFromCache() {
    if (!_holdApprovedCache || !holdMasterList) return;
    const eligible = _holdApprovedCache.filter(_artistMatchesAnySlot);
    if (!eligible.length) {
      holdMasterList.innerHTML = '<div style="padding:14px;text-align:center;color:var(--text-gray);font-size:0.78rem;">None of your preferred artists match the artist type set on the slot(s) above.</div>';
      return;
    }
    // Summary one-liner when at least one eligible artist is under
    // the venue's frequency policy (Jun 2026). Tells the venue what
    // adding them does — `gigs.frequency_exempt=1` is set by the
    // /hold/start endpoint when this list goes out.
    const _underFreq = eligible.filter(a => {
      const aid = parseInt(a.artist_id || a.id, 10);
      return window._holdArtistFreq && window._holdArtistFreq[aid];
    }).length;
    // In Series mode (Recurring + Hold) the freq rule is NOT waived —
    // each artist's bundled-offer modal greys out dates that conflict
    // per their picks. Use a different message so the venue isn't told
    // the rule will be lifted (which would be wrong here).
    const _isSeriesMode = !!(recurringCheckbox && recurringCheckbox.checked);
    let _summary = '';
    if (_underFreq > 0) {
      if (_isSeriesMode) {
        _summary = `<div style="font-size:0.66rem;color:#fbbf24;margin:0 6px 8px;background:rgba(251,191,36,0.10);border:1px solid rgba(251,191,36,0.25);border-radius:4px;padding:6px 8px;line-height:1.35;"><strong>${_underFreq} artist${_underFreq!==1?'s':''}</strong> ${_underFreq===1?'is':'are'} currently under this venue's frequency policy. They can still be invited — their bundled-offer modal will grey out dates that conflict with the rule.</div>`;
      } else {
        _summary = `<div style="font-size:0.66rem;color:#fbbf24;margin:0 6px 8px;background:rgba(251,191,36,0.10);border:1px solid rgba(251,191,36,0.25);border-radius:4px;padding:6px 8px;line-height:1.35;"><strong>${_underFreq} artist${_underFreq!==1?'s':''}</strong> ${_underFreq===1?'is':'are'} under this venue's frequency policy. Adding them will waive the rule for this gig only.</div>`;
      }
    }
    holdMasterList.innerHTML = _summary + eligible.map(a => {
      const aid = parseInt(a.artist_id || a.id, 10);
      const nm = _escHtml(window._holdArtistMap[aid]);
      const paySuffix = window._holdPayForArtist(aid);
      const icon = _holdTypeIcon(a.artist_type);
      const fs = window._holdArtistFreq ? window._holdArtistFreq[aid] : null;
      const freqChip = fs
        ? `<span title="Last gig here ${fs.abs_days_between} day${fs.abs_days_between!==1?'s':''} ${fs.days_between>0?'before':'after'} this gig (venue requires ${fs.freq_days})" style="flex:0 0 auto;font-size:0.62rem;font-weight:600;color:#fbbf24;background:rgba(251,191,36,0.12);border:1px solid rgba(251,191,36,0.30);border-radius:3px;padding:1px 5px;margin-left:6px;">freq ${fs.abs_days_between}d</span>`
        : '';
      return `<button type="button" class="hold-master-row${(window._holdArtistOrder || []).includes(aid) ? ' is-selected' : ''}" data-aid="${aid}" title="${_escHtml(a.artist_type || 'Artist')}">
        <span style="display:inline-flex;align-items:center;gap:12px;width:100%;">
          <span style="flex:0 0 auto;font-size:0.85em;line-height:1;">${icon}</span>
          <span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;text-align:left;">${nm} <span style="opacity:0.65;font-weight:400;">(${paySuffix})</span></span>${freqChip}
        </span>
      </button>`;
    }).join('');
    holdMasterList.querySelectorAll('.hold-master-row').forEach(btn => {
      btn.addEventListener('click', () => {
        const aid = parseInt(btn.dataset.aid, 10);
        const isOn = btn.classList.contains('is-selected');
        if (isOn) {
          window._holdArtistOrder = window._holdArtistOrder.filter(x => x !== aid);
          btn.classList.remove('is-selected');
        } else {
          if (!window._holdArtistOrder.includes(aid)) window._holdArtistOrder.push(aid);
          btn.classList.add('is-selected');
        }
        _renderHoldSelected();
      });
    });
  }

  async function _loadHoldPicker() {
    if (!holdMasterList) return;
    try {
      // Pass the chosen gig date so the endpoint returns per-artist
      // freq_status. Picker chip + summary note depend on it
      // (Jun 2026 — Hold-Gig add-artist UX). NOTE: `gigDate` is a
      // <span> in the modal (not an <input>), so .value is undefined —
      // read from selectedGig.date which is set when the modal opens.
      const _gd = (typeof selectedGig === 'object' && selectedGig && selectedGig.date)
        ? String(selectedGig.date).slice(0, 10) : '';
      const _qs = _gd ? `?for_gig_date=${encodeURIComponent(_gd)}` : '';
      const res = await fetch(`/api/venues/${venueId}/preferred-artists${_qs}`, { credentials: 'include' });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const data = await res.json();
      const approved = (Array.isArray(data) ? data : (data.preferred_artists || []))
        .filter(a => (a.status || 'approved') === 'approved');
      if (!approved.length) {
        holdMasterList.innerHTML = '<div style="padding:14px;text-align:center;color:var(--text-gray);font-size:0.78rem;">No preferred artists yet. Add them under <b>My Artists</b> tab first.</div>';
        return;
      }
      // Cache the name + pay-override for the left-column rows.
      // Type/format fields stay on the approved cache so the filter
      // can use them after the initial fetch.
      _holdApprovedCache = approved;
      window._holdArtistMap = {};
      window._holdArtistPay = {};
      // Freq-status cache lets the picker render the "freq Nd" chip +
      // the summary note (Jun 2026). Indexed by artist id.
      window._holdArtistFreq = {};
      approved.forEach(a => {
        const aid = parseInt(a.artist_id || a.id, 10);
        window._holdArtistMap[aid] = a.name || a.artist_name || ('Artist ' + aid);
        // "Has override" = real positive value. The DB stores
        // (pay_dollars_override=0, pay_cents_override=NULL) for rows
        // that were inserted without an explicit override; treating
        // that as "$0 override" was misleading. Now: 0 dollars AND
        // 0 cents → no override → "$--" in the picker.
        const dollars = Number(a.pay_dollars_override) || 0;
        const cents = Number(a.pay_cents_override) || 0;
        if (dollars > 0 || cents > 0) {
          window._holdArtistPay[aid] = dollars + cents / 100;
        }
        if (a.freq_status && a.freq_status.under_limit) {
          window._holdArtistFreq[aid] = a.freq_status;
        }
      });
      // Pay-suffix helper. The column header reads "(Override Pay)" so
      // the suffix shows ONLY the venue's per-artist override — falls
      // back to "$--" (not the gig default) when no override exists.
      // The default pay is shown at the top of the gig modal already,
      // so duplicating it here would be misleading.
      window._holdPayForArtist = function (aid) {
        const ov = window._holdArtistPay[aid];
        if (ov == null) return '$--';
        return ov % 1 === 0 ? '$' + Math.round(ov) : '$' + ov.toFixed(2);
      };
      _renderHoldMasterFromCache();
    } catch (e) {
      holdMasterList.innerHTML = `<div style="padding:14px;text-align:center;color:#ef4444;font-size:0.78rem;">Could not load preferred artists: ${_escHtml(e.message)}</div>`;
    }
  }

  if (holdCheckbox && holdPanel) {
    holdCheckbox.addEventListener('change', async () => {
      if (holdCheckbox.checked) {
        holdPanel.style.display = 'block';
        /* The panel is the one surface a touch device can read, so the
           "still to fill in" line is drawn on open as well as on every
           later slot edit. */
        _renderHoldReadinessNote(_holdReadinessGaps());
        // Sync the series-mode hint based on whether Recurring is also
        // currently on (the hint sits inside the Hold panel, so it
        // only matters when the panel is open).
        const _hint = document.getElementById('holdSeriesHint');
        if (_hint) {
          _hint.style.display = (recurringCheckbox && recurringCheckbox.checked) ? 'block' : 'none';
        }
        if (!holdMasterList._loaded) {
          await _loadHoldPicker();
          holdMasterList._loaded = true;
        }
        _renderHoldSelected();
      } else {
        holdPanel.style.display = 'none';
      }
    });
  }
  // (Removed stale gigDateInput change-listener: gigDate is a <span>
  // in the modal, not an <input>, and the gig's date is fixed once
  // the modal opens — picked from the calendar before openGigModal
  // runs. selectedGig.date is the canonical source on _loadHoldPicker.)

  // Recurring checkbox: toggle options, and confirm before detaching an existing gig from series
  if (recurringCheckbox && recurringOptions) {
    recurringCheckbox.addEventListener('change', () => {
      // Hold + Recurring is now SUPPORTED (Jul 2026 — Phase 5).
      // Picking both stages the same waitlist on every series instance;
      // each artist gets ONE bundled email listing every date.
      // Show the series-mode hint inside the hold panel when both are on.
      const _seriesHint = document.getElementById('holdSeriesHint');
      if (_seriesHint) _seriesHint.style.display = recurringCheckbox.checked ? 'block' : 'none';
      if (recurringCheckbox.checked) {
        recurringOptions.style.display = 'block';
        // Reset end type inputs to clean state when showing for the first time
        resetEndType();
        endAfterInput.value = '';
        endByInput.value = '';
        // Auto-check the gig's day of week if no days are selected yet
        const anyDayChecked = ['daySun','dayMon','dayTue','dayWed','dayThu','dayFri','daySat']
          .some(id => document.getElementById(id)?.checked);
        if (!anyDayChecked && selectedGig && selectedGig.date) {
          const _d = new Date(selectedGig.date + 'T00:00:00');
          const _dayMap = ['daySun','dayMon','dayTue','dayWed','dayThu','dayFri','daySat'];
          const _el = document.getElementById(_dayMap[_d.getDay()]);
          if (_el) _el.checked = true;
        }
      } else {
        // If this is an existing recurring gig, confirm before detaching
        if (selectedGig && selectedGig.id && selectedGig.recurring_group_id) {
          // Re-check immediately while we ask
          recurringCheckbox.checked = true;

          // Phase 2 migration: was an inline DOM-builder confirm modal.
          // Now uses the unified showStyledModal — auto-toned 'error' (red)
          // since the title contains "Remove".
          window.showStyledModal(
            '🔁 Remove from Recurring Series?',
            '<p>This gig will be removed from the recurring series and become a standalone gig. The other gigs in the series won\'t be affected.</p>',
            [
              { text: 'Keep in Series', style: 'primary' },
              {
                text: 'Remove', style: 'danger',
                onClick: () => {
                  // Uncheck and hide options, flag for detach on save
                  recurringCheckbox.checked = false;
                  recurringOptions.style.display = 'none';
                  if (selectedGig) selectedGig._pendingDetach = true;
                  // Remove the series banner from the modal immediately
                  const info = document.getElementById('gigArtistInfo');
                  if (info) { info.innerHTML = ''; info.style.display = 'none'; }
                },
              },
            ],
            { size: 'sm' }
          );
        } else {
          // New gig or non-recurring — just hide options
          recurringOptions.style.display = 'none';
        }
      }
    });
  }

  // ===================================
  // SLOT BUILDER (All Artist Types)
  // ===================================
  let slotCounter = 0;
  
  function getDefaultSlotTimes() {
    // Comedian: 20-minute slots, Others: 2-hour slots (7pm-9pm)
    const type = artistTypeInput ? artistTypeInput.value : '';
    if (type === 'Comedian') {
      return { startTime: '19:00', endTime: '19:20', durationMinutes: 20 };
    } else {
      return { startTime: '19:00', endTime: '21:00', durationMinutes: 120 };
    }
  }
  
  function getDefaultSlotPay() {
    /* The venue's standing Default Pay, as the strings the pay input shows
       -- or EMPTY strings when the venue has not set one, which is what
       puts TBD in a new slot's pay field.

       NULL is unset; ZERO is a figure. 2026-11-20: this used to read a
       stored zero as unset, because `default_pay_dollars` is `DEFAULT 0`
       and the field was two boxes that could not express blank. It is one
       box now and blank stores NULL, so the inference is gone and the
       three states finally mean the same thing here as everywhere else:
       a venue that types 0 has a free standing rate, and a venue that
       leaves it blank has none.

       Consequence worth knowing: a venue whose Default Pay was stored as
       0 BEFORE blank was expressible will now prefill new slots at $0.00
       rather than TBD. Clearing the box on Venue Edit fixes it, which is
       newly possible -- that is the whole point of the single field. */
    const _d = venueData ? venueData.default_pay_dollars : null;
    const _c = venueData ? venueData.default_pay_cents : null;
    if (_d === null || _d === undefined || _d === '') {
      return { dollars: '', cents: '' };
    }
    return {
      dollars: formatWithCommas(Number(_d).toString()),
      cents: String(_c == null ? 0 : _c).padStart(2, '0').slice(0, 2)
    };
  }

  // Convert between the input's display format (mm/dd/yyyy) and the
  // backend's ISO format (yyyy-mm-dd). Used at the backend save/restore
  // boundary only — internal snapshots store the display string verbatim.
  function _isoToDisp(iso) {
    if (!iso) return '';
    const m = String(iso).match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (!m) return '';
    return `${m[2]}/${m[3]}/${m[1]}`;
  }
  function _dispToIso(disp) {
    if (!disp) return '';
    const m = String(disp).match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})/);
    if (!m) return '';
    return `${m[3]}-${m[1].padStart(2, '0')}-${m[2].padStart(2, '0')}`;
  }

  // ─────────────────────────────────────────────────────────────────────
  // GfDatePicker — minimal dark-themed calendar popup.
  // Wraps a readonly text input. Stores value as ISO yyyy-mm-dd (what the
  // backend expects), shows the same ISO string in the input. Built rather
  // than restyled because native input[type=date] popups can't be reliably
  // themed dark across browsers (color-scheme: dark didn't take in Safari /
  // some Chrome configs).
  // ─────────────────────────────────────────────────────────────────────
  class GfDatePicker {
    constructor(input) {
      this.input = input;
      this.popup = null;
      this.viewDate = new Date();
      this.outsideHandler = null;
      this.repositionHandler = null;

      input.addEventListener('click', () => { if (!input.disabled) this.open(); });
      input.addEventListener('keydown', (e) => {
        if (input.disabled) return;
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); this.open(); }
        if (e.key === 'Escape') this.close();
      });
    }
    _parseValue() {
      // Accept the display format we write (mm/dd/yyyy) or the legacy ISO
      // format (yyyy-mm-dd) so old saved values restore correctly.
      const v = (this.input.value || '').trim();
      let m = v.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/);
      if (m) {
        const d = new Date(parseInt(m[3], 10), parseInt(m[1], 10) - 1, parseInt(m[2], 10));
        d.setHours(0, 0, 0, 0);
        return d;
      }
      m = v.match(/^(\d{4})-(\d{2})-(\d{2})$/);
      if (m) {
        const d = new Date(parseInt(m[1], 10), parseInt(m[2], 10) - 1, parseInt(m[3], 10));
        d.setHours(0, 0, 0, 0);
        return d;
      }
      return null;
    }
    _toDisp(d) {
      const mo = String(d.getMonth() + 1).padStart(2, '0');
      const da = String(d.getDate()).padStart(2, '0');
      const y = d.getFullYear();
      return `${mo}/${da}/${y}`;
    }
    open() {
      if (this.popup) return;
      const sel = this._parseValue();
      if (sel) this.viewDate = new Date(sel);
      else this.viewDate = new Date();
      this.viewDate.setDate(1);

      this.popup = document.createElement('div');
      this.popup.className = 'gf-date-popup';
      document.body.appendChild(this.popup);
      this._render();
      this._position();

      // Outside-click closes (delayed so the opening click doesn't immediately close it).
      setTimeout(() => {
        this.outsideHandler = (e) => {
          if (!this.popup) return;
          if (!this.popup.contains(e.target) && e.target !== this.input) this.close();
        };
        document.addEventListener('mousedown', this.outsideHandler);
      }, 0);

      this.repositionHandler = () => this._position();
      window.addEventListener('resize', this.repositionHandler);
      window.addEventListener('scroll', this.repositionHandler, true);
    }
    close() {
      if (!this.popup) return;
      this.popup.remove();
      this.popup = null;
      if (this.outsideHandler) {
        document.removeEventListener('mousedown', this.outsideHandler);
        this.outsideHandler = null;
      }
      if (this.repositionHandler) {
        window.removeEventListener('resize', this.repositionHandler);
        window.removeEventListener('scroll', this.repositionHandler, true);
        this.repositionHandler = null;
      }
    }
    _position() {
      if (!this.popup) return;
      const rect = this.input.getBoundingClientRect();
      this.popup.style.left = (rect.left + window.scrollX) + 'px';
      this.popup.style.top = (rect.bottom + window.scrollY + 4) + 'px';
    }
    _render() {
      const selDate = this._parseValue();
      const year = this.viewDate.getFullYear();
      const month = this.viewDate.getMonth();
      const monthNames = ['January','February','March','April','May','June',
                          'July','August','September','October','November','December'];
      const firstDay = new Date(year, month, 1);
      const startDow = firstDay.getDay();
      const daysInMonth = new Date(year, month + 1, 0).getDate();
      const today = new Date();
      today.setHours(0, 0, 0, 0);

      const cells = [];
      for (let i = 0; i < startDow; i++) cells.push(`<span class="gf-date-cell empty"></span>`);
      for (let d = 1; d <= daysInMonth; d++) {
        const cellDate = new Date(year, month, d);
        cellDate.setHours(0, 0, 0, 0);
        const isToday = cellDate.getTime() === today.getTime();
        const isSel = selDate && cellDate.getTime() === selDate.getTime();
        const cls = ['gf-date-cell'];
        if (isToday) cls.push('today');
        if (isSel) cls.push('selected');
        cells.push(`<button type="button" class="${cls.join(' ')}" data-day="${d}">${d}</button>`);
      }

      this.popup.innerHTML = `
        <div class="gf-date-header">
          <button type="button" class="gf-date-nav" data-dir="-1" aria-label="Previous month">&#9664;</button>
          <span class="gf-date-title">${monthNames[month]} ${year}</span>
          <button type="button" class="gf-date-nav" data-dir="1" aria-label="Next month">&#9654;</button>
        </div>
        <div class="gf-date-grid">
          <span class="gf-date-dow">S</span>
          <span class="gf-date-dow">M</span>
          <span class="gf-date-dow">T</span>
          <span class="gf-date-dow">W</span>
          <span class="gf-date-dow">T</span>
          <span class="gf-date-dow">F</span>
          <span class="gf-date-dow">S</span>
          ${cells.join('')}
        </div>
        <div class="gf-date-footer">
          <button type="button" data-action="today">Today</button>
          <button type="button" data-action="clear">Clear</button>
        </div>
      `;

      this.popup.querySelectorAll('.gf-date-nav').forEach((btn) => {
        btn.addEventListener('click', (e) => {
          e.stopPropagation();
          const dir = parseInt(btn.dataset.dir, 10);
          this.viewDate = new Date(this.viewDate.getFullYear(), this.viewDate.getMonth() + dir, 1);
          this._render();
        });
      });
      this.popup.querySelectorAll('.gf-date-cell[data-day]').forEach((cell) => {
        cell.addEventListener('click', (e) => {
          e.stopPropagation();
          const d = parseInt(cell.dataset.day, 10);
          const picked = new Date(year, month, d);
          this.input.value = this._toDisp(picked);
          this.input.dispatchEvent(new Event('change', { bubbles: true }));
          this.close();
        });
      });
      this.popup.querySelectorAll('[data-action]').forEach((btn) => {
        btn.addEventListener('click', (e) => {
          e.stopPropagation();
          const act = btn.dataset.action;
          if (act === 'today') {
            const t = new Date(); t.setHours(0, 0, 0, 0);
            this.input.value = this._toDisp(t);
            this.input.dispatchEvent(new Event('change', { bubbles: true }));
            this.close();
          } else if (act === 'clear') {
            this.input.value = '';
            this.input.dispatchEvent(new Event('change', { bubbles: true }));
            this.close();
          }
        });
      });
    }
  }

  // Wire up the recurring "End By" date input with our dark picker.
  (function _initEndByPicker() {
    const endByInput = document.getElementById('endBy');
    if (endByInput && !endByInput._gfDatePicker) {
      endByInput._gfDatePicker = new GfDatePicker(endByInput);
    }
  })();

  // Format a (dollars, cents) pair into the "X,XXX.YY" string shown in
  // the slot-pay-amount input.
  /* A stored pay figure, split into the (dollars, cents) STRINGS that
     `addSlotRow` passes to `_formatPayAmount` -- or a pair of EMPTY strings
     when nothing is stored, which is what puts TBD in the field.

     2026-11-20, the owner: *"Draft gig on Dec 1, can't change pay to TBD,
     doesn't save values when reopening..."* -- and they were right twice
     over. Four call sites each opened with `parseFloat(slot.pay) || 0`, and
     `parseFloat(null)` is NaN, so a slot with NO price stored arrived here
     as a hard zero. `_formatPayAmount` never saw the absence, rendered
     "0.00", and the venue read that as their clearing having been thrown
     away. It had not been: the NULL was in the database the whole time.
     Only the way back in was lying.

     Zero stays zero -- a charity night is a real price. Only the ABSENCE
     becomes empty. */
  function _payParts(value) {
    // `null`, not '': `addSlotRow`'s own defaults are '' and mean "the
    // caller said nothing, so prefill from the venue's Default Pay". An
    // existing slot stored as TBD is saying something -- it is saying
    // there is no price -- and must NOT be re-prefilled from a standing
    // rate it was deliberately cleared of. '' and null look alike and are
    // opposite instructions; see the `_given` check in `addSlotRow`.
    if (value === null || value === undefined || value === '') {
      return { dollars: null, cents: null };
    }
    const n = parseFloat(value);
    if (isNaN(n)) return { dollars: null, cents: null };
    const whole = Math.floor(n);
    return {
      dollars: formatWithCommas(whole.toString()),
      cents: Math.round((n - whole) * 100).toString().padStart(2, '0')
    };
  }

  function _formatPayAmount(dollars, cents) {
    // NOTHING GIVEN is the only empty answer, and it is not the same as a
    // zero. 2026-11-20, the owner: "for blank pay fields show TBD" --
    // corrected the same day to "i think 0 should be a legitimate value.
    // maybe charity gig so both agree on 0 gig fee... TBD means artist
    // knows no price set yet".
    //
    // So "0.00" is a price again, and the field goes empty (letting the TBD
    // placeholder through) only when no figure was passed at all: a new
    // slot at a venue that has set no Default Pay. `getDefaultSlotPay` is
    // what reports that, and the reason venue-level zero reads as unset
    // while gig-level zero reads as free is written there.
    //
    // An existing slot always arrives as a STRING ("0", "00"), which is
    // truthy, so a charity slot's zero survives `payDollars || default` at
    // the call site. That is load-bearing and easy to break by "tidying"
    // those strings into numbers.
    const _blank = v => v === '' || v === null || v === undefined;
    if (_blank(dollars) && _blank(cents)) return '';
    const dollarsClean = (dollars || '0').toString().replace(/,/g, '');
    const dollarsNum = parseInt(dollarsClean, 10) || 0;
    const dollarsFmt = dollarsNum.toLocaleString('en-US');
    const centsStr = (cents == null || cents === ''
                      ? '00' : cents.toString()).padStart(2, '0').slice(0, 2);
    return dollarsFmt + '.' + centsStr;
  }

  // ATM-style right-shift on input: extract digits from the typed value,
  // pad to 3, last two are cents, the rest is dollars (with commas).
  // Cursor parks at the right edge so successive digits keep shifting in.
  // Reused by both the slot-pay-amount pill and the slot-door-guarantee pill.
  function _liveFormatPayAmount(input) {
    const digits = input.value.replace(/\D/g, '').slice(0, 9); // cap so we don't explode on paste
    if (!digits) {
      // EMPTY STAYS EMPTY, so the TBD placeholder shows (2026-11-20). The
      // owner: "slot 2 had 800 entered. erasing it to empty the default pay
      // on slot to shows 8."
      //
      // That is this branch plus the ATM walk. Select-all-delete emptied the
      // box and this line immediately refilled it with "0.00"; backspacing
      // instead walked 800.00 -> 80.00 -> 8.00 -> 0.80 -> 0.08 -> 0.00 and
      // stuck there, because the cursor parks at the right edge and each
      // keystroke re-reads the whole field. Either way the field could not
      // be emptied, which did not matter while "0.00" was the resting state
      // and matters now that an empty field MEANS something.
      //
      // Both gestures now land somewhere deliberate: select-all-delete
      // clears to TBD (no price set), and backspacing all the way down
      // lands on 0.00, which is a real price -- a charity night where both
      // sides agreed on nothing. Leading zeros are NOT stripped, precisely
      // so that second one stays reachable.
      input.value = '';
    } else {
      const padded = digits.padStart(3, '0');
      const dollarsPart = padded.slice(0, -2);
      const centsPart = padded.slice(-2);
      const dollarsFormatted = parseInt(dollarsPart, 10).toLocaleString('en-US');
      input.value = dollarsFormatted + '.' + centsPart;
    }
    // setTimeout 0 → after the input event finishes its current frame
    setTimeout(() => input.setSelectionRange(input.value.length, input.value.length), 0);
  }

  // Percent input: digits only, clamp 0–100, no decimal. Used by .slot-door-pct.
  function _liveFormatPercent(input) {
    const digits = input.value.replace(/\D/g, '').slice(0, 3); // up to "100"
    let n = parseInt(digits || '0', 10);
    if (n > 100) n = 100;
    input.value = String(n);
    setTimeout(() => input.setSelectionRange(input.value.length, input.value.length), 0);
  }

  function addSlotRow(startTime = '', endTime = '', payDollars = '', payCents = '', slotArtistType = '', slotBandFormats = '', slotStyles = '',
                      dealType = 'flat', doorPct = 0, guaranteeCents = 0, applyOverride = 0,
                      slotRequiresEquipment = null, slotRepertoire = '') {
    // Jul 1 2026: MC-type equipment gate. `null` = unspecified (new slot);
    // for MC types the checkbox defaults to checked (venue picks equipment
    // burden), for non-MC types the field is unused. Existing gigs pass
    // the persisted value (true/false).
    slotCounter++;
    const slotList = document.getElementById('slotList');
    const slotNum = slotList.children.length + 1;
    const defaults = getDefaultSlotTimes();
    const defaultPay = getDefaultSlotPay();
    
    // Auto-chain from previous slot
    let useStart = startTime || defaults.startTime;
    let useEnd = endTime || defaults.endTime;
    const prevRow = slotList.lastElementChild;
    if (prevRow && !startTime) {
      const prevEnd = _slot24Get(prevRow.querySelector('.slot-end'));
      if (prevEnd) {
        useStart = prevEnd;
        const [h, m] = prevEnd.split(':').map(Number);
        const newEnd = new Date(2000, 0, 1, h, m + defaults.durationMinutes);
        useEnd = newEnd.getHours().toString().padStart(2, '0') + ':' + newEnd.getMinutes().toString().padStart(2, '0');
      }
    }
    
    // '' means the caller said NOTHING (a brand-new slot) -> prefill from
    // the venue's standing Default Pay. `null` means the caller said there
    // is NO price (an existing slot stored as TBD) -> leave it empty. And
    // '0' is a figure, which is why this is not a truthiness test: `'0' ||
    // default` keeps the zero only because the string is truthy, and that
    // has been load-bearing by accident since the pill took one input.
    const _given = v => v !== '' && v !== undefined;
    const useDollars = _given(payDollars) ? payDollars : defaultPay.dollars;
    const useCents = _given(payCents) ? payCents : defaultPay.cents;
    // Pay pill now uses ONE input ("X,XXX.YY"). Build initial value from
    // the dollars/cents pair the caller passed in.
    const useAmount = _formatPayAmount(useDollars, useCents);

    const allStyles = (window.GF_STYLES || ['Rock','Pop','Country','Hip-Hop','Jazz','Latin','Rap','Reggae']);
    const allLineup = ['Solo','Duo','Trio','Full Band'];
    const selStyles = slotStyles ? slotStyles.split(',').map(s => s.trim()) : [];
    const selFormats = slotBandFormats ? slotBandFormats.split(',').map(f => f.trim()) : [];
    const isLiveBand = slotArtistType === 'Live Band';
    // 2026-11-19: Repertoire — what the venue wants on THIS slot. The
    // option list is not copied here; it comes from gf-repertoire.js, the
    // single definition shared with the server. Optional on purpose: an
    // empty row means "no preference" and matches every act, which is
    // what every gig predating this field is.
    const _REP = window.GF_REPERTOIRE;
    const allRepertoire = _REP ? _REP.OPTIONS : [];
    const selRepertoire = _REP ? _REP.list(slotRepertoire) : [];
    
    const row = document.createElement('div');
    row.className = 'slot-row';
    row.dataset.slotIndex = slotCounter;
    // Inline padding/bg are overridden by #slotList .slot-row CSS in
    // venue-create-gigs.html (3px purple left stripe + faint purple wash).
    // Keeping the inline attribute empty makes the override unambiguous.
    row.style.cssText = '';

    row.innerHTML = `
      <!-- HEADER ROW: slot N, times, pay, OR, door split toggle, X.
           Uses flex-wrap:nowrap so the red X never drops to a second line.
           When door is active the GUARANTEE + % inputs render on a new
           row below (.slot-door-row), positioned visually under the
           door bubble for clarity. -->
      <div style="display:flex; align-items:center; gap:6px; flex-wrap:nowrap;">
        <span style="font-weight:700; min-width:44px; color:#a855f7; letter-spacing:0.3px; font-size:0.78rem; flex-shrink:0;">Slot ${slotNum}</span>
        ${_slotBuildTimeHTML('slot-start', useStart)}
        <span style="color:var(--text-muted); font-size:0.68rem; flex-shrink:0;">to</span>
        ${_slotBuildTimeHTML('slot-end', useEnd)}
        <span class="slot-pay-pill" title="Slot pay (click and type)">
          <span class="slot-pay-symbol">$</span>
          <input type="text" class="slot-pay-amount" value="${useAmount}" inputmode="decimal" maxlength="12" placeholder="TBD">
        </span>
        <span class="slot-deal-sep" style="font-size:0.7rem;color:var(--text-muted);letter-spacing:0.08em;opacity:0.7;user-select:none;white-space:nowrap;flex-shrink:0;">— OR —</span>
        <span class="slot-door-pill${dealType === 'door' ? ' is-on' : ''}" title="Pay artist a guarantee + share of door receipts">
          <span class="slot-door-toggle-btn" role="button" tabindex="0"
                aria-pressed="${dealType === 'door' ? 'true' : 'false'}"
                aria-label="Toggle Door Split pay">
            <input type="checkbox" class="slot-door-checkbox" ${dealType === 'door' ? 'checked' : ''}>
            <span class="slot-door-toggle-text">Door Split</span>
          </span>
        </span>
        <button type="button" class="remove-slot-btn" style="
          background:rgba(239,68,68,0.15); border:1px solid rgba(239,68,68,0.3); color:#ef4444;
          border-radius:4px; padding:1px 7px; font-size:0.78rem; cursor:pointer; line-height:1.3; flex-shrink:0; margin-left:auto;
        " title="Remove slot">×</button>
      </div>
      <!-- DOOR INPUTS ROW: square pill that lines up vertically with the
           pay pill above. We achieve that with invisible placeholders that
           mirror the header row's pre-pay-pill spacing (Slot N + start +
           "to" + end + gaps). Hidden via aria-hidden so screen readers
           skip them. Labels render in green, user-entered values in white. -->
      <div class="slot-door-row" style="display:${dealType === 'door' ? 'flex' : 'none'}; align-items:center; gap:6px; margin-top:4px;">
        <span aria-hidden="true" style="min-width:44px; flex-shrink:0; visibility:hidden; font-size:0.78rem; font-weight:700;">Slot ${slotNum}</span>
        <span aria-hidden="true" style="width:96px; flex-shrink:0; visibility:hidden;">&nbsp;</span>
        <span aria-hidden="true" style="visibility:hidden; font-size:0.68rem; flex-shrink:0;">to</span>
        <span aria-hidden="true" style="width:96px; flex-shrink:0; visibility:hidden;">&nbsp;</span>
        <span class="slot-door-inputs">
          <span class="slot-door-label-text" data-tooltip="The guarantee is the floor pay for this slot. By default the per-artist override does NOT apply to door slots — toggle the checkbox below to honor it.">Guarantee Pay:</span>
          <span class="slot-door-symbol">$</span>
          <input type="text" class="slot-door-guarantee" value="${_formatPayAmount(Math.floor(guaranteeCents / 100), guaranteeCents % 100)}" inputmode="decimal" maxlength="12" placeholder="TBD">
          <span class="slot-door-plus">+</span>
          <span class="slot-door-label-text" data-tooltip="What % of the cover charge at the door will you split with the artist?">% of door:</span>
          <input type="text" class="slot-door-pct" value="${doorPct}" inputmode="numeric" maxlength="3" placeholder="0">
        </span>
      </div>
      <!-- "Apply artist override" toggle row. Mirrors the same hidden-
           spacer alignment as slot-door-row so the checkbox sits under
           the slot-door-inputs column rather than over to the right of
           the modal. Lives in its own row so it can wrap cleanly. -->
      <!-- Apply-override row sits directly below the door-inputs row.
           Hidden spacers reproduce the same left-offset so the
           checkbox lands UNDER "Guarantee" in the row above, not
           centered in the modal. Inline styles force flex-direction
           row + margin:0 to defeat the legacy .modal label rule in
           modals-legacy.css that sets column + 16px margin — without
           those overrides the checkbox stacks above the text. -->
      <div class="slot-door-override-row" style="display:${dealType === 'door' ? 'flex' : 'none'}; align-items:center; gap:6px; margin-top:4px;">
        <span aria-hidden="true" style="min-width:44px; flex-shrink:0; visibility:hidden; font-size:0.78rem; font-weight:700;">Slot ${slotNum}</span>
        <span aria-hidden="true" style="width:96px; flex-shrink:0; visibility:hidden;">&nbsp;</span>
        <span aria-hidden="true" style="visibility:hidden; font-size:0.68rem; flex-shrink:0;">to</span>
        <span aria-hidden="true" style="width:96px; flex-shrink:0; visibility:hidden;">&nbsp;</span>
        <label class="slot-door-apply-override-label" style="display:flex; flex-direction:row; align-items:center; gap:6px; margin:0; padding:0; font-size:0.72rem; font-weight:500; color:var(--text-muted); cursor:pointer; white-space:nowrap;"
          title="When checked, an artist with an override pay, set by you under &quot;My Artists&quot;, will be paid that amount as a guaranteed payment instead of the amount entered above.">
          <input type="checkbox" class="slot-door-apply-override" ${applyOverride ? 'checked' : ''} style="margin:0; flex-shrink:0; vertical-align:middle;">
          <span style="white-space:nowrap;">Use Artist Override Pay For Guarantee Pay</span>
        </label>
      </div>
      <!-- Two-row meta layout:
             Line 1: [Type ▾]  [Solo][Duo][Trio][Full Band]   (lineup, green)
             Line 2:           [Country][Hip-Hop]...           (styles, purple, indented)
           The pills wrap container is a column flex with two rows; both
           rows align to the wrap's left edge, so the styles row hangs
           directly under the lineup pills (not the Type select). -->
      <div class="slot-meta-row" style="display:flex; align-items:flex-start; gap:6px; margin-top:7px;">
        <select class="slot-artist-type">
          <option value="">Type…</option>
          <option value="Live Band" ${slotArtistType === 'Live Band' ? 'selected' : ''}>🎸 Live Band</option>
          <option value="DJ" ${slotArtistType === 'DJ' ? 'selected' : ''}>🎧 DJ</option>
          <option value="Comedian" ${slotArtistType === 'Comedian' ? 'selected' : ''}>🎤 Comedian</option>
          <option value="Trivia Host" ${slotArtistType === 'Trivia Host' ? 'selected' : ''}>❓ Trivia Host</option>
          <option value="Open Mic MC" ${slotArtistType === 'Open Mic MC' ? 'selected' : ''}>🎙️ Open Mic MC</option>
          <option value="Karaoke MC" ${slotArtistType === 'Karaoke MC' ? 'selected' : ''}>🎶 Karaoke MC</option>
        </select>
        <!-- Jul 1 2026: MC-type equipment gate lives at the SAME LEVEL
             as the type select (direct sibling in .slot-meta-row's flex
             row) so it sits horizontally next to the dropdown. Visibility
             toggled via the .mc-visible class (see venue-create-gigs.html
             stylesheet for the layout guarantees — !important beats any
             stray override). Content ordering is guaranteed inline; the
             checkbox and span both have flex-shrink:0 + white-space:nowrap. -->
        <label class="slot-equipment-row ${(slotArtistType === 'Open Mic MC' || slotArtistType === 'Karaoke MC') ? 'mc-visible' : ''}">
          <input type="checkbox" class="slot-requires-equipment-cb"
                 ${(slotRequiresEquipment === false) ? '' : 'checked'}>
          <span>Artist must bring own equipment (Mics, Speakers, Cables, etc.)</span>
        </label>
        <div class="slot-pills-wrap">
          <div class="slot-lineup-row" style="display:${isLiveBand ? 'flex' : 'none'};">
            ${allLineup.map(f => `<label class="slot-pill"><input type="checkbox" class="slot-lineup-cb" value="${f}" ${selFormats.includes(f) ? 'checked' : ''} hidden><span>${f}</span></label>`).join('')}
          </div>
          <div class="slot-repertoire-row" style="display:${isLiveBand && allRepertoire.length ? 'flex' : 'none'};">
            ${allRepertoire.map(r => `<label class="slot-pill"><input type="checkbox" class="slot-rep-cb" value="${r}" ${selRepertoire.includes(r) ? 'checked' : ''} hidden><span>${r}</span></label>`).join('')}
          </div>
          <div class="slot-styles-row" style="display:${isLiveBand ? 'flex' : 'none'};">
            ${allStyles.map(s => `<label class="slot-pill"><input type="checkbox" class="slot-style-cb" value="${s}" ${selStyles.includes(s) ? 'checked' : ''} hidden><span>${s}</span></label>`).join('')}
          </div>
          <div class="slot-pill-error" style="display:none;"></div>
        </div>
      </div>
      <!-- (Jun 2026) Per-slot deal terms moved into the header row above
           — see the .slot-deal-sep "— OR —" divider + the .slot-door-toggle
           bubble between the pay pill and the X remove button. -->
    `;
    
    // Artist type change handler per slot
    const typeSelect = row.querySelector('.slot-artist-type');
    const stylesRow = row.querySelector('.slot-styles-row');
    const lineupRow = row.querySelector('.slot-lineup-row');
    const repertoireRow = row.querySelector('.slot-repertoire-row');

    // Door Split bubble → grey out the pay pill + reveal the inputs row
    // (which sits BELOW the header). Clicking the toggle button flips the
    // hidden checkbox; clicking the (greyed) pay pill flips door off.
    const doorRow = row.querySelector('.slot-door-row');
    const doorOverrideRow = row.querySelector('.slot-door-override-row');
    const doorToggle = row.querySelector('.slot-door-checkbox');
    const doorPill = row.querySelector('.slot-door-pill');
    const doorToggleBtn = row.querySelector('.slot-door-toggle-btn');
    const payPill = row.querySelector('.slot-pay-pill');
    function _applyDoorState() {
      const on = doorToggle && doorToggle.checked;
      if (doorRow) doorRow.style.display = on ? 'flex' : 'none';
      // Show/hide the apply_override row in lockstep with the door row.
      if (doorOverrideRow) doorOverrideRow.style.display = on ? 'flex' : 'none';
      // Grey out the pay pill when door is on — visually communicates that
      // the deal terms (not the pay pill) drive what the artist actually gets.
      // We keep pointer-events live so the click-to-reactivate-flat handler
      // below can fire and flip door off in one click.
      if (payPill) {
        payPill.style.opacity = on ? '0.4' : '';
        payPill.style.cursor = on ? 'pointer' : '';
        payPill.title = on ? 'Click to switch back to flat pay (turns Door Split off).' : 'Slot pay (click and type)';
      }
      // Brighten the bubble when active (driven by the `.is-on` class so the
      // CSS rule owns all the colors — keeps the inputs/borders consistent).
      if (doorPill) doorPill.classList.toggle('is-on', !!on);
      // Keep aria-pressed in sync so screen readers announce the state.
      if (doorToggleBtn) doorToggleBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
    }
    if (doorToggleBtn && doorToggle) {
      doorToggleBtn.addEventListener('click', (e) => {
        // Only flip when the click is on the toggle area itself — not when
        // the user clicks one of the inline inputs inside the pill.
        if (e.target.closest('.slot-door-inputs')) return;
        doorToggle.checked = !doorToggle.checked;
        _applyDoorState();
      });
      doorToggleBtn.addEventListener('keydown', (e) => {
        if (e.key === ' ' || e.key === 'Enter') {
          e.preventDefault();
          doorToggle.checked = !doorToggle.checked;
          _applyDoorState();
        }
      });
      _applyDoorState();
    }
    // Click the (greyed) pay pill while door is active → flip back to flat
    // pay and focus the amount so the user can immediately type. Capture
    // phase + preventDefault on the pay-amount input click so it doesn't
    // simultaneously select/edit the still-greyed value mid-toggle.
    if (payPill && doorToggle) {
      const _flipDoorOff = (e) => {
        if (!doorToggle.checked) return; // already flat → normal behavior
        e.preventDefault();
        e.stopPropagation();
        doorToggle.checked = false;
        _applyDoorState();
        const amt = row.querySelector('.slot-pay-amount');
        if (amt) { amt.focus(); amt.select(); }
      };
      payPill.addEventListener('click', _flipDoorOff, true);
      // A11y: keyboard users couldn't reach this flip-back without the
      // mouse. When door is on we make the pill keyboard-focusable + add
      // Space/Enter handling. When door is off we revert tabindex/role
      // so the pay pill isn't a tab stop in its normal state.
      const _syncPayPillA11y = () => {
        if (!payPill) return;
        if (doorToggle.checked) {
          payPill.setAttribute('role', 'button');
          payPill.setAttribute('tabindex', '0');
          payPill.setAttribute('aria-label', 'Switch back to flat pay (turns Door Split off)');
        } else {
          payPill.removeAttribute('role');
          payPill.removeAttribute('tabindex');
          payPill.removeAttribute('aria-label');
        }
      };
      const _origApply = _applyDoorState;
      // Wrap so the a11y attrs stay in sync with the visual state.
      _syncPayPillA11y();
      doorToggle.addEventListener('change', _syncPayPillA11y);
      payPill.addEventListener('keydown', (e) => {
        if (!doorToggle.checked) return;
        if (e.key === ' ' || e.key === 'Enter') {
          _flipDoorOff(e);
        }
      });
    }

    // ATM-style auto-format for the guarantee input + select-all on click,
    // mirroring the slot-pay-amount pill. The pct input is digits-only,
    // clamped 0–100, with the same select-all-to-overtype affordance.
    const doorGuarInput = row.querySelector('.slot-door-guarantee');
    if (doorGuarInput) {
      doorGuarInput.addEventListener('input', () => _liveFormatPayAmount(doorGuarInput));
      const selectAllGuar = () => doorGuarInput.select();
      doorGuarInput.addEventListener('focus', selectAllGuar);
      doorGuarInput.addEventListener('click', selectAllGuar);
    }
    const doorPctInput = row.querySelector('.slot-door-pct');
    if (doorPctInput) {
      doorPctInput.addEventListener('input', () => _liveFormatPercent(doorPctInput));
      const selectAllPct = () => doorPctInput.select();
      doorPctInput.addEventListener('focus', selectAllPct);
      doorPctInput.addEventListener('click', selectAllPct);
    }
    typeSelect.addEventListener('change', () => {
      const isLB = typeSelect.value === 'Live Band';
      stylesRow.style.display = isLB ? 'flex' : 'none';
      lineupRow.style.display = isLB ? 'flex' : 'none';
      if (repertoireRow) {
        repertoireRow.style.display = (isLB && allRepertoire.length) ? 'flex' : 'none';
        // Leaving Live Band drops the request with the row; a DJ slot
        // asking for "Originals" would filter acts on a question that
        // does not apply to them.
        if (!isLB) row.querySelectorAll('.slot-rep-cb').forEach(cb => { cb.checked = false; });
      }
      // Jul 1 2026: MC-type equipment gate toggle. Show/hide the
      // "requires equipment" checkbox based on whether the type is
      // Open Mic MC or Karaoke MC. First time it becomes visible in a
      // session, default to checked (venue picks equipment burden).
      const equipRow = row.querySelector('.slot-equipment-row');
      const equipCb = row.querySelector('.slot-requires-equipment-cb');
      const isMC = typeSelect.value === 'Open Mic MC' || typeSelect.value === 'Karaoke MC';
      // .mc-visible class toggles the row on/off — CSS in venue-create-gigs.html
      // handles the actual layout (inline-flex vs display:none) with !important.
      if (equipRow) equipRow.classList.toggle('mc-visible', isMC);
      if (equipCb && isMC && !equipCb.dataset._touched) {
        equipCb.checked = true;
      }
      if (equipCb) equipCb.dataset._touched = '1';
      // Clear any stale Live-Band error on this slot (don't show a new
      // one here — that's reserved for click-away / save).
      _updateLiveBandSlotError(row, false);
      _refreshSlotLockHighlight();
      // Sync hidden global artistTypeInput from first slot (backward compat)
      const firstSlot = slotList.querySelector('.slot-row .slot-artist-type');
      if (firstSlot && artistTypeInput) artistTypeInput.value = firstSlot.value;
    });

    // ── Smart time check ─────────────────────────────────────────────────
    // Fires when end time changes. If end < start and both are in a range
    // where it looks like the user meant AM (overnight), either auto-correct
    // or ask via a small popup.
    function _fmt12(hhmm) {
      if (!hhmm) return '';
      const [h, m] = hhmm.split(':').map(Number);
      const ampm = h >= 12 ? 'PM' : 'AM';
      const hr = h % 12 || 12;
      return `${hr}:${String(m).padStart(2,'0')} ${ampm}`;
    }

    function _addHours(hhmm, hrs) {
      const [h, m] = hhmm.split(':').map(Number);
      const total = ((h + hrs) % 24 + 24) % 24;
      return `${String(total).padStart(2,'0')}:${String(m).padStart(2,'0')}`;
    }

    function _checkSlotTimes() {
      const startInput = row.querySelector('.slot-start');
      const endInput   = row.querySelector('.slot-end');
      // 2026-09-17: inputs are type="text" (12h display, 24h canonical on
      // dataset.time24). Read the canonical value so the math gets HH:MM.
      const s = _slot24Get(startInput);
      const e = _slot24Get(endInput);
      // The decision is `timeCorrection`, top-level and tested; this
      // function is the DOM half only.
      const _fix = timeCorrection(s, e);
      if (!_fix) return;
      const suggested = _fix.suggested;
      const hint = _fix.hint;

      // Phase 2 migration: was an inline DOM-builder time-correction
      // prompt. Now uses showStyledModal — neutral default tone (purple
      // since this isn't an error, just a clarifying ask).
      // 2026-09-17: close any competing native <select> dropdown before
      // the modal renders — most commonly the artist-type picker the
      // user opens right after the time widget blurs.
      // Prior attempt dispatched a synthetic Escape KeyboardEvent to
      // force the native dropdown closed; that bubbled to the global
      // gf-modals.js Escape handler and blew away the entire gig modal.
      // Now: plain blur() only. That closes the dropdown on Chromium
      // and (usually) on Firefox; if Firefox stubbornly keeps its own
      // dropdown visible we accept it — better than nuking the modal.
      function _closeCompetingUI() {
        try {
          if (document.activeElement && typeof document.activeElement.blur === 'function') {
            document.activeElement.blur();
          }
          document.querySelectorAll('#gigModal select, .slot-row select').forEach(s => {
            try { s.blur(); } catch (_) {}
          });
        } catch (_) {}
      }
      _closeCompetingUI();
      // One retry after the current event loop so we catch a dropdown
      // the browser opened AFTER our first pass (the user's click on
      // the select is still being processed synchronously here).
      setTimeout(_closeCompetingUI, 0);
      window.showStyledModal(
        '🕐 Did you mean...',
        `<p style="text-align:center;color:#a78bfa;font-size:1.05rem;font-weight:600;">${_fmt12(s)} to ${_fmt12(suggested)}?</p>` +
        `<p style="text-align:center;color:var(--text-gray);font-size:0.85rem;margin-top:8px;">${hint}</p>`,
        [
          { text: 'No, keep it', style: 'ghost' },
          { text: 'Yes, fix it', style: 'primary',
            onClick: () => {
              // `suggested` is 24h HH:MM — push it through the widget so
              // the hh / mm / ampm children all update visually, then
              // fire change for validateSlots.
              _slotSetValue24(endInput, suggested);
              endInput.classList.remove('slot-time-error');
              endInput.dispatchEvent(new Event('change', { bubbles: true }));
            }
          },
        ],
        // dismissible:false — user MUST pick one of the two buttons. Without
        // this, clicking the backdrop / pressing Esc closed the prompt and
        // silently left the wrong (next-day) end time in place.
        { size: 'sm', tone: 'info', dismissible: false }
      );
    }

    // 2026-09-17: wire the segmented HH : MM AM/PM widgets. Sync fires
    // on focusout of the whole wrapper (not on hh→mm intra-hops), which
    // also dispatches `change` for validateSlots and — for the end
    // widget — the AM/PM auto-correct.
    const _slotStartEl = row.querySelector('.slot-start');
    const _slotEndEl   = row.querySelector('.slot-end');
    if (_slotStartEl) _slotWireTimeWidget(_slotStartEl);
    if (_slotEndEl)   _slotWireTimeWidget(_slotEndEl, _checkSlotTimes);
    // ─────────────────────────────────────────────────────────────────────
    
    // Remove slot handler
    row.querySelector('.remove-slot-btn').addEventListener('click', () => {
      const slotRows = slotList.querySelectorAll('.slot-row');
      if (slotRows.length <= 1) {
        // Last slot — if editing an existing gig, trigger delete instead
        if (selectedGig && selectedGig.id) {
          // Simulate clicking Delete Gig button to enter confirm-delete flow
          deleteBtn.dataset.confirmDelete = 'false';
          deleteBtn.textContent = 'Confirm Delete?';
          deleteBtn.dataset.confirmDelete = 'true';
          // Auto-reset after 5s if not clicked
          setTimeout(() => {
            if (deleteBtn.dataset.confirmDelete === 'true') {
              deleteBtn.dataset.confirmDelete = 'false';
              deleteBtn.textContent = 'Delete Gig';
            }
          }, 5000);
          showAlert('This is the only slot. To remove it, use "Confirm Delete?" to delete the whole gig.');
        } else {
          // Creating new gig — just prevent removal, keep at least 1 slot
          showAlert('A gig must have at least one slot.');
        }
        return;
      }
      // FIX (May 21 2026): when editing an EXISTING gig, removing a slot
      // from the builder will delete it on Save. Confirm first — matches
      // the Gig Details modal's slot ✕ behavior (which uses _showCancelOverlay
      // for booked slots and a styled confirm for open slots). For NEW gig
      // creation (no selectedGig.id), the ✕ is just form shaping — no
      // confirmation needed.
      if (selectedGig && selectedGig.id && typeof showConfirm === 'function') {
        const isBookedRow = row.dataset.isBooked === 'true';
        const slotNumLabel = row.querySelector('.slot-number')?.textContent || '';
        const title = isBookedRow ? '⚠ Remove Booked Slot?' : 'Remove Slot?';
        const msg = isBookedRow
          ? `This slot has a booked artist. The booking will be preserved (you can only cancel a slot booking from the Gig Details modal). The slot will be hidden from this edit form only — Save Changes will not delete it.`
          : `Remove this open slot from the gig? Your change will apply when you click Save Changes.`;
        showConfirm(title, msg, () => {
          row.remove();
          renumberSlots();
          clearSlotError();
          _refreshSlotLockHighlight();
        }, null, { tone: isBookedRow ? 'warning' : undefined, confirmLabel: 'Remove Slot', confirmStyle: 'danger' });
        return;
      }
      row.remove();
      renumberSlots();
      clearSlotError();
      _refreshSlotLockHighlight();
    });
    
    // Pay-amount auto-format (ATM-style right-shift) + select-all on
    // focus/click so the user can just start typing.
    const payAmountInput = row.querySelector('.slot-pay-amount');
    if (payAmountInput) {
      payAmountInput.addEventListener('input', () => _liveFormatPayAmount(payAmountInput));
      const selectAll = () => payAmountInput.select();
      payAmountInput.addEventListener('focus', selectAll);
      payAmountInput.addEventListener('click', selectAll);
    }
    
    // Validate on time change
    row.querySelector('.slot-start').addEventListener('change', validateSlots);
    row.querySelector('.slot-end').addEventListener('change', validateSlots);
    // On every pill toggle: silently CLEAR the Live-Band error if the
    // slot is now valid, and update the lock highlight. We do NOT raise
    // a new error here — that's reserved for click-away and save.
    row.querySelectorAll('.slot-lineup-cb, .slot-style-cb, .slot-rep-cb').forEach(cb => {
      cb.addEventListener('change', () => {
        _updateLiveBandSlotError(row, false);
        _refreshSlotLockHighlight();
      });
    });
    
    slotList.appendChild(row);
    clearSlotError();
  }
  
  function renumberSlots() {
    const rows = document.querySelectorAll('#slotList .slot-row');
    rows.forEach((row, i) => {
      row.querySelector('span').textContent = `Slot ${i + 1}`;
    });
  }
  
  // ── Overlap check helper ──────────────────────────────────────────────────
  // Returns a human-readable conflict message, or null if no overlap.
  // s1<e2 AND e1>s2 → overlap; touching endpoints (4pm-7pm / 7pm-9pm) = OK.
  function _timesOverlap(s1, e1, s2, e2) {
    return s1 < e2 && e1 > s2;
  }

  async function checkNewGigOverlap(date, slots, excludeGigId) {
    // Make sure cache is fresh
    if (gigsCacheDirty) await refreshGigs();
    const sameDayGigs = venueGigsCache.filter(g =>
      g.date === date &&
      g.id !== excludeGigId &&
      g.status !== 'cancelled'
    );
    if (sameDayGigs.length === 0) return null;

    for (const slot of slots) {
      const ns = slot.start_time, ne = slot.end_time;
      if (!ns || !ne) continue;
      for (const existing of sameDayGigs) {
        // Check against each slot of the existing gig if multi-slot, else gig-level times
        const existingWindows = [];
        if (existing.slots && existing.slots.length) {
          existing.slots.forEach(es => {
            if (es.start_time && es.end_time) existingWindows.push([es.start_time, es.end_time]);
          });
        }
        if (!existingWindows.length && existing.start_time && existing.end_time) {
          existingWindows.push([existing.start_time, existing.end_time]);
        }
        for (const [es, ee] of existingWindows) {
          if (_timesOverlap(ns, ne, es, ee)) {
            const fmt = t => { const [h, m] = t.split(':'); const hr = +h; return `${hr > 12 ? hr-12 : hr||12}:${m} ${hr >= 12 ? 'PM' : 'AM'}`; };
            return `Slot time ${fmt(ns)}–${fmt(ne)} overlaps with an existing gig at this venue (${fmt(es)}–${fmt(ee)}). Please choose a different time.`;
          }
        }
      }
    }
    return null;
  }
  // ─────────────────────────────────────────────────────────────────────────

  function getSlotData() {
    const rows = document.querySelectorAll('#slotList .slot-row');
    const slots = [];
    rows.forEach((row, i) => {
      // 2026-09-17: read canonical 24h from dataset (input is now
      // text with 12h display).
      const _startEl = row.querySelector('.slot-start');
      const _endEl   = row.querySelector('.slot-end');
      if (_startEl) _slotNormalizeInput(_startEl);
      if (_endEl)   _slotNormalizeInput(_endEl);
      const start = _slot24Get(_startEl);
      const end   = _slot24Get(_endEl);
      // AN EMPTY FIELD IS null, NOT 0 (2026-11-20). The owner: "i think 0
      // should be a legitimate value. maybe charity gig so both agree on 0
      // gig fee... TBD means artist knows no price set yet."
      //
      // `|| '0'` here was the line that threw the distinction away: the
      // venue cleared the box to say "not decided", the save stored a zero,
      // and the gig reopened reading "$0.00" -- their open question turned
      // into an agreement they never made. A real zero still arrives as
      // "0.00" from the live formatter and still parses to 0.
      const amountRaw = (row.querySelector('.slot-pay-amount')?.value || '').replace(/,/g, '').trim();
      const payParsed = parseFloat(amountRaw);
      const pay = (amountRaw === '' || isNaN(payParsed)) ? null : payParsed;
      const artistType = row.querySelector('.slot-artist-type')?.value || null;
      let bandFormats = null;
      let styles = null;
      // null, never '' — the server reads NULL as "no preference", which
      // matches every act. An empty string would be a request for nothing.
      let repertoire = null;
      if (artistType === 'Live Band') {
        const checkedStyles = row.querySelectorAll('.slot-style-cb:checked');
        styles = Array.from(checkedStyles).map(cb => cb.value).join(',') || null;
        const checkedLineup = row.querySelectorAll('.slot-lineup-cb:checked');
        bandFormats = Array.from(checkedLineup).map(cb => cb.value).join(',') || null;
        const checkedRep = row.querySelectorAll('.slot-rep-cb:checked');
        repertoire = Array.from(checkedRep).map(cb => cb.value).join(',') || null;
      }
      // Per-slot deal terms (Jun 2026). dealType='flat' → the pay pill is
      // the final amount. dealType='door' → the guarantee is the floor pay,
      // door_pct is settled later. When door is selected, we OVERRIDE pay
      // with the guarantee so the booking transaction has a sensible amount
      // until POST /settle bumps it up with door receipts.
      const doorOn = !!row.querySelector('.slot-door-checkbox')?.checked;
      const dealType = doorOn ? 'door' : 'flat';
      // Guarantee uses the same ATM-style formatter as slot-pay-amount,
      // so the input value is "X,XXX.YY" — strip commas before parsing.
      const guaranteeRaw = (row.querySelector('.slot-door-guarantee')?.value || '0').replace(/,/g, '');
      const guaranteeDollars = parseFloat(guaranteeRaw) || 0;
      const doorPct = parseInt(row.querySelector('.slot-door-pct')?.value || '0', 10) || 0;
      const guaranteeCents = doorOn ? Math.round(guaranteeDollars * 100) : 0;
      const applyOverrideOn = doorOn && !!row.querySelector('.slot-door-apply-override')?.checked;
      const effectivePay = doorOn ? guaranteeDollars : pay;
      // Jul 1 2026: MC-type equipment gate. Only send `requires_equipment`
      // when the slot's artist_type is Open Mic MC or Karaoke MC; other
      // types leave the field null (unspecified → no filter downstream).
      const isMC = artistType === 'Open Mic MC' || artistType === 'Karaoke MC';
      const equipCb = row.querySelector('.slot-requires-equipment-cb');
      const requiresEquipment = isMC ? (equipCb ? equipCb.checked : true) : null;
      // This slot's own pay ladder, where it shows rungs at all. The
      // backend stores it only where it DIFFERS from the gig's, so a night
      // whose slots all sit on the same rates behaves exactly as before
      // and the rate card can still be pushed onto it.
      const rowLadder = (window.gfGigPay && window.gfGigPay.rowLadder)
        ? window.gfGigPay.rowLadder(row) : null;
      slots.push({ slot_number: i + 1, start_time: start, end_time: end, pay: effectivePay,
                    deal_type: dealType, door_pct: doorOn ? doorPct : 0,
                    guarantee_cents: guaranteeCents,
                    apply_override: applyOverrideOn ? 1 : 0,
                    artist_type: artistType, band_formats: bandFormats, styles: styles,
                    repertoire: repertoire,
                    requires_equipment: requiresEquipment,
                    ...(rowLadder ? { pay_ladder: rowLadder } : {}) });
    });
    return slots;
  }
  
  /* One collected slot, stripped to what a TEMPLATE should remember.
     Per-gig junk goes (slot_number is recomputed on apply, and the gig's
     own pay travels in the payload); the door terms stay, so a template
     saved with a door split rehydrates with the same terms instead of
     falling back to flat.

     Named and hoisted out of the save listener on 2026-11-16 so it can be
     driven directly: `pay_ladder` is the field most easily lost here, and
     losing it is silent -- a saved two-band template comes back with both
     bands on the rate card's figure, which is the gig bug all over again
     one layer out. */
  function _templateSlot(s) {
    return {
      start_time: s.start_time, end_time: s.end_time, pay: s.pay,
      artist_type: s.artist_type, band_formats: s.band_formats,
      styles: s.styles,
      repertoire: s.repertoire,
      deal_type: s.deal_type || 'flat',
      door_pct: s.door_pct || 0,
      guarantee_cents: s.guarantee_cents || 0,
      ...(s.pay_ladder ? { pay_ladder: s.pay_ladder } : {}),
    };
  }

  // Reads just the Live-Band fields from one slot row's DOM. Cheap helper
  // for the inline error logic so we don't have to call getSlotData()
  // (which walks the whole list) on every pill toggle.
  function _readSlotLiveBand(row) {
    const at = row.querySelector('.slot-artist-type')?.value || null;
    if (at !== 'Live Band') {
      return { artist_type: at, band_formats: '', styles: '', repertoire: '',
               has_rep_pills: false };
    }
    const lineup = Array.from(row.querySelectorAll('.slot-lineup-cb:checked')).map(c => c.value).join(',');
    const styles = Array.from(row.querySelectorAll('.slot-style-cb:checked')).map(c => c.value).join(',');
    const repertoire = Array.from(row.querySelectorAll('.slot-rep-cb:checked')).map(c => c.value).join(',');
    // `has_rep_pills` so a row rendered before the repertoire pills
    // existed -- a stale cached page -- is not held hostage by a
    // requirement whose controls are not on screen to satisfy.
    return { artist_type: at, band_formats: lineup, styles, repertoire,
             has_rep_pills: !!row.querySelector('.slot-rep-cb') };
  }
  // Show / hide the inline Live-Band error on a single slot row.
  //   allowShow = true  → if the slot is invalid, render the error message
  //   allowShow = false → only HIDE the error if the slot is now valid;
  //                       leave a visible error in place; never raise a new one
  // Returns true if the slot is valid (or non-Live-Band), false if invalid.
  function _updateLiveBandSlotError(row, allowShow) {
    const errEl = row.querySelector('.slot-pill-error');
    if (!errEl) return true;
    const s = _readSlotLiveBand(row);
    let msg = '';
    if (s.artist_type === 'Live Band') {
      // In the order the three pill groups are displayed -- Lineup,
      // Repertoire, Styles -- so the hint names the first gap the venue
      // would see reading down the row, not the last.
      if (!s.band_formats) msg = 'Pick at least one lineup option (Solo / Duo / Trio / Full Band).';
      else if (s.has_rep_pills && !s.repertoire)
        msg = 'Pick at least one repertoire option (Covers / Originals / Tribute).';
      else if (!s.styles)  msg = 'Pick at least one style (Country, Pop, Rock, etc).';
    }
    if (!msg) {
      // Valid (or not Live Band) — always clear stale error.
      errEl.textContent = '';
      errEl.style.display = 'none';
      return true;
    }
    if (allowShow) {
      errEl.textContent = msg;
      errEl.style.display = 'block';
    }
    return false;
  }

  function validateSlots() {
    const slots = getSlotData();
    const rows = document.querySelectorAll('#slotList .slot-row');

    // Live-Band check: surface ALL invalid slots inline (so the user sees
    // every offender, not just the first). Don't early-return on the
    // first failure — keep walking.
    let allLiveBandOk = true;
    rows.forEach(row => {
      const ok = _updateLiveBandSlotError(row, true);
      if (!ok) allLiveBandOk = false;
    });
    if (!allLiveBandOk) {
      // Live-Band errors are displayed inline per slot; suppress the
      // global #slotError so we don't double-up.
      clearSlotError();
      return false;
    }

    // Door-deal sanity: a slot with Door Split selected must have BOTH
    // a Guarantee Pay AND a % of door entered. Per venue direction —
    // neither value can be left at 0, both pieces of the deal must be
    // explicit. (Pre-Jun 2026 the rule was "at least one of the two";
    // tightened to "both required" so the venue can't accidentally
    // create a $0-floor + door-only or pure-flat-disguised-as-door slot.)
    for (let i = 0; i < slots.length; i++) {
      const s = slots[i];
      if (s.deal_type === 'door') {
        const guaCents = s.guarantee_cents || 0;
        const pct = s.door_pct || 0;
        if (guaCents === 0 || pct === 0) {
          showSlotError(`Slot ${i + 1}: Door Split needs BOTH a Guarantee Pay and a % of door. Enter both values, or switch back to flat pay.`);
          return false;
        }
      }
    }

    // Time / overlap checks — first failure wins, shown in #slotError.
    for (let i = 0; i < slots.length; i++) {
      const s = slots[i];
      /* An end BEFORE the start is a real overnight (11pm-1am) or an
       * AM/PM slip, and the two look identical in the data. `focusout`
       * offers the correction, but clicking Save moves focus and the
       * save then races the prompt -- 2026-11-23, the owner: *"clicking
       * save did not auto correct to 12am"*. So the save asks the same
       * question itself, deterministically, and refuses rather than
       * storing a 15-hour "overnight" the venue did not mean.
       *
       * Same `timeCorrection` the widget uses: one decision, so Save and
       * the prompt can never disagree about what 9 PM to 12 PM means.
       */
      const _tcFix = (typeof timeCorrection === 'function')
        ? timeCorrection(s.start_time, s.end_time) : null;
      if (_tcFix) {
        showSlotError(
          `Slot ${i + 1}: ${_tcFix.hint} Did you mean `
          + `${_fmt12Global(s.start_time)} to ${_fmt12Global(_tcFix.suggested)}?`
          + ' Fix the end time and save again.');
        return false;
      }
      // Allow end_time <= start_time for overnight slots (e.g. 11pm–1am; end is next day)
      if (s.end_time === s.start_time) {
        showSlotError(`Slot ${i + 1}: End time cannot equal start time.`);
        return false;
      }
      for (let j = 0; j < slots.length; j++) {
        if (i === j) continue;
        const o = slots[j];
        // Overlap: same-day only (overnight slots not compared as overlapping)
        const sOvernight = s.end_time <= s.start_time;
        const oOvernight = o.end_time <= o.start_time;
        if (!sOvernight && !oOvernight && s.start_time < o.end_time && s.end_time > o.start_time) {
          showSlotError(`Slot ${i + 1} overlaps with Slot ${j + 1}. Times cannot overlap.`);
          return false;
        }
      }
    }
    clearSlotError();
    return true;
  }

  // Pure check — does this row have a complete Live Band selection?
  // (Non-Live-Band slots always pass.)
  function _isLiveBandSlotValid(row) {
    const s = _readSlotLiveBand(row);
    if (s.artist_type !== 'Live Band') return true;
    return !!s.band_formats && !!s.styles;
  }
  // Toggle the .slot-locked highlight on every slot row based on its
  // current validity. Call after any change that could affect validity
  // (pill toggle, type change, slot removal).
  function _refreshSlotLockHighlight() {
    document.querySelectorAll('#slotList .slot-row').forEach(row => {
      row.classList.toggle('slot-locked', !_isLiveBandSlotValid(row));
    });
  }
  // Expose so other code paths (slot removal) can refresh after mutating.
  window._refreshSlotLockHighlight = _refreshSlotLockHighlight;

  // Capture-phase mousedown — hard lock. If ANY slot is an invalid Live
  // Band (no lineup OR no styles), clicks outside that slot are blocked:
  //   • preventDefault + stopPropagation kill the click before any other
  //     handler runs (Save button, Cancel, other modals — all dead).
  //   • The offending slot shakes + scrolls into view + shows its inline
  //     red error so the user knows EXACTLY what to fix.
  // Clicks INSIDE the offending slot are allowed (so they can change
  // pills, the Type select, remove the slot, or edit its times).
  document.addEventListener('mousedown', (e) => {
    const rows = Array.from(document.querySelectorAll('#slotList .slot-row'));
    if (rows.length === 0) return;
    // Find FIRST invalid Live-Band slot (the one we'll lock to).
    const invalidRow = rows.find(row => !_isLiveBandSlotValid(row));

    /* THE THREE MASTER PILLS ARE EXEMPT (2026-12-15). Save as Draft,
       Hold Gig and Recurring configure the gig being built; none of
       them saves, submits or discards anything, so there is nothing
       for this lock to protect. Blocking them was the whole of the
       "Hold Gig is blackened out" report -- and Save as Draft is the
       sharper case, because a draft is EXPLICITLY an incomplete gig
       and the lock made it impossible to park a half-filled Live Band
       slot and come back to it.

       All three, not just the one asked about: they are the same
       control in three colours, and the <label>-wrapped-checkbox shape
       is exactly what `preventDefault()` on mousedown kills, so
       exempting one would leave the other two arbitrarily dead.

       Save / Create and everything else stay locked -- `validateSlots`
       is still the gate on the way out, and the inline slot errors are
       still refreshed by the fall-through below. */
    const _cfgPill = (e.target && e.target.closest)
      ? e.target.closest('.recurring-master-pill') : null;

    /* AND THERE IS ALWAYS A WAY OUT (2026-12-15).
       `#cancelGig` is the modal's Close button and lives in the FOOTER,
       outside `#slotList` -- so until now, picking "Live Band" and then
       changing your mind left the venue unable to shut the modal at
       all: Close was preventDefault()ed like everything else, the
       backdrop too, and there is no global Escape handler for
       `#gigModal`. A validation lock you cannot walk away from is not a
       validation lock.

       `_ipStaysLive` (the Gig In Progress lock, further down this file)
       had this right from the start and is where the shape is copied
       from -- by id AND by word, since the modals this file builds by
       hand carry an unnamed close glyph and `#cancelGig` is itself
       relabelled on the booked paths. */
    let _wayOut = null;
    try {
      const _btn = e.target && e.target.closest
        ? e.target.closest('button, a') : null;
      if (_btn) {
        const _t = (_btn.textContent || '').trim().toLowerCase();
        if (_btn.id === 'cancelGig' || _btn.id === 'closeGigModal'
            || _t === 'close' || _t === '\u00d7' || _t === 'x') {
          _wayOut = _btn;
        }
      }
    } catch (_) { /* no way out found; the lock still holds */ }

    if (invalidRow && !invalidRow.contains(e.target) && !_cfgPill && !_wayOut) {
      // Block the click outright.
      e.preventDefault();
      e.stopPropagation();
      // Make sure the inline error is visible + draw the eye.
      _updateLiveBandSlotError(invalidRow, true);
      invalidRow.classList.add('slot-locked');
      /* SAY WHY THE TAP DID NOTHING (2026-12-15). The owner: *"venue
         page, create gig, Hold Gig option is blackened out, not sure
         why"*.

         TWO causes, and the first pass found only one of them.

         (a) THIS LOCK, which lands on the three master pills
         especially hard: they are <label>s wrapping a hidden checkbox,
         so `preventDefault()` on mousedown cancels the label's own
         activation and the pill simply does not toggle, while a real
         <button> elsewhere still gets its `click`. So the form looks
         alive and one control looks dead. The three pills are EXEMPT
         now (see above) -- that is the half that makes Hold Gig work.

         (b) It really did LOOK dead -- and the cause was NEITHER of
         the two things first blamed. `_updateHoldPillState()` was
         setting `opacity: 0.4` and `pointer-events: none` on it
         directly, on every modal open; see that function. Two
         measurements cleared it wrongly, and both mistakes are worth
         knowing: a computed-style comparison was taken on a STATIC
         page where the gate never ran, and "all three compute
         identically" is in any case the wrong test. They are identical in
         STRUCTURE -- same alphas, opacity 1, no filter -- and they
         COMPOSITE differently: amber at 0.06 over the blue-dark card
         rgb(21,27,40) lands on rgb(34,35,38), a 4-point chroma spread,
         i.e. flat grey, while the purple pills' rgb(26,31,51) keeps 25
         and still reads blue. Amber was the BRIGHTER of the two by
         luminance and still read as a hole, which is why a
         computed-style comparison cleared it. Fixed in the page's
         stylesheet by raising the resting fill on all three.

         Measure the COMPOSITE, not the declaration.

         The shake and the inline red line were the whole explanation,
         and both live ON THE SLOT -- which on a phone or an iPad is
         usually scrolled out of view behind the modal, so the only
         thing the venue sees is a pill that ignores them. `#slotError`
         is the modal-level `role="alert"` surface that already exists
         for slot problems, and it is announced rather than merely
         drawn.

         The sentence is READ BACK OUT of the inline element rather
         than composed again here: `_updateLiveBandSlotError` just
         wrote it, in the display order of the three pill groups, and a
         second spelling of "what is missing" is how the two come to
         disagree about which gap to name first. */
      try {
        var _n = rows.indexOf(invalidRow) + 1;
        var _inline = invalidRow.querySelector('.slot-pill-error');
        var _why = _inline ? (_inline.textContent || '').trim() : '';
        if (_why) showSlotError('Slot ' + _n + ' needs finishing first \u2014 ' + _why);
      } catch (_) { /* the shake is still the fallback */ }
      // Replay shake (restart the animation by toggling the class).
      invalidRow.classList.remove('slot-shake');
      void invalidRow.offsetWidth;  // force reflow so the animation re-runs
      invalidRow.classList.add('slot-shake');
      setTimeout(() => invalidRow.classList.remove('slot-shake'), 360);
      // Scroll the invalid slot into view inside the modal.
      try { invalidRow.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); } catch (_) { /* old browsers */ }
      return;
    }
    // No lock OR click inside the locked row → fall through. Also surface
    // errors on any other slot the click was outside of (so multi-slot
    // forms show all offenders, not just the first).
    rows.forEach(row => {
      if (!row.contains(e.target)) _updateLiveBandSlotError(row, true);
    });
    /* Nothing is locked any more, so the modal-level line must go --
       otherwise "Slot 1 needs finishing first" sits above a form that
       is now fine, which is the same read-as-broken failure inverted. */
    if (!invalidRow) clearSlotError();
    _refreshSlotLockHighlight();
  }, true);  // capture phase — runs before bubble-phase listeners on other elements
  
  function showSlotError(msg) {
    const el = document.getElementById('slotError');
    if (el) { el.textContent = msg; el.style.display = 'block'; }
  }
  
  function clearSlotError() {
    const el = document.getElementById('slotError');
    if (el) { el.textContent = ''; el.style.display = 'none'; }
  }
  
  function resetSlotBuilder() {
    const slotList = document.getElementById('slotList');
    if (slotList) slotList.innerHTML = '';
    slotCounter = 0;
    clearSlotError();
  }
  
  // Add Slot button handler
  const addSlotBtn = document.getElementById('addSlotBtn');
  if (addSlotBtn) {
    addSlotBtn.addEventListener('click', () => addSlotRow());
  }

  // ── GIG TEMPLATES (Jun 2026) ──────────────────────────────────────────
  // Save / load reusable slot configurations. Backend at
  //   GET / POST / PUT / DELETE /api/venues/{vid}/gig-templates
  // Templates store the JSON shape that getSlotData() produces, so
  // applying one is just `rebuildSlotsFromTemplate(slots)`.
  const saveTemplateBtn = document.getElementById('saveTemplateBtn');
  const loadTemplateBtn  = document.getElementById('loadTemplateBtn');
  let _gigTemplates = []; // populated on first openGigModal

  async function refreshGigTemplates() {
    if (!window.venueId) return;
    try {
      const data = (window.apiGetSafe
        ? await window.apiGetSafe(`/api/venues/${window.venueId}/gig-templates`)
        : await (await fetch(`/api/venues/${window.venueId}/gig-templates`, { credentials: 'include' })).json());
      _gigTemplates = (data && data.templates) || [];
    } catch (e) { _gigTemplates = []; }
  }

  function applyTemplate(tpl) {
    if (!tpl || !Array.isArray(tpl.slots) || !tpl.slots.length) {
      showSlotError('Template has no slots to apply.');
      return;
    }
    if (typeof resetSlotBuilder === 'function') resetSlotBuilder();
    tpl.slots.forEach(s => {
      const d = String(s.pay != null ? Math.floor(parseFloat(s.pay)) : 0);
      const c = String(s.pay != null ? Math.round((parseFloat(s.pay) * 100) % 100) : 0).padStart(2, '0');
      // Door-deal preservation (commit fix): templates saved with a door
      // split now rehydrate with the correct deal terms instead of falling
      // back to flat. Defaults match addSlotRow's signature.
      addSlotRow(s.start_time || '', s.end_time || '', d, c,
                 s.artist_type || '', s.band_formats || '', s.styles || '',
                 s.deal_type || 'flat',
                 parseInt(s.door_pct, 10) || 0,
                 parseInt(s.guarantee_cents, 10) || 0,
                 // These two are the function's own defaults; a saved
                 // template does not carry them. Passed explicitly only
                 // so repertoire can follow in the 13th position.
                 0, null,
                 s.repertoire || '');
    });
    // addSlotRow cannot carry the rungs — the fee boxes do not exist until
    // the ladder editor builds them under the lineup pills — so the stored
    // figures are written in once the rows are up. Slots the template
    // saved without rungs keep the rate card's prefill.
    if (window.gfGigPay && window.gfGigPay.fillRows) {
      window.gfGigPay.fillRows(tpl.slots);
    }
    clearSlotError();
  }

  // Site-styled prompt — wraps window.showStyledModal with a text input.
  // Returns Promise<string|null>. Used in place of the native prompt() so
  // template-name capture matches the rest of the modal system (dark bg,
  // purple/cyan accents, etc).
  function _gfPromptString(title, message, placeholder) {
    return new Promise(resolve => {
      const inputId = 'gfPromptInput_' + Math.floor(performance.now());
      const html = `
        <p style="margin:0 0 10px 0; color:#cbd5e1; font-size:0.85rem;">${(message || '').replace(/</g,'&lt;')}</p>
        <input id="${inputId}" type="text" autocomplete="off" spellcheck="false"
          placeholder="${(placeholder || '').replace(/"/g,'&quot;')}"
          style="width:100%; background:#0f1116; color:#fff; border:1px solid #333; border-radius:6px; padding:8px 12px; font-size:0.85rem;">
      `;
      let _val = null;
      window.showStyledModal(
        title,
        html,
        [
          { text: 'Cancel', style: 'ghost', onClick: () => { _val = null; } },
          { text: 'Save',   style: 'primary', onClick: () => {
              const el = document.getElementById(inputId);
              _val = (el && el.value || '').trim() || null;
            }
          },
        ],
        { size: 'sm', onClose: () => resolve(_val) }
      );
      // Focus the input on the next tick so the modal is mounted.
      setTimeout(() => {
        const el = document.getElementById(inputId);
        if (el) {
          el.focus();
          el.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              _val = el.value.trim() || null;
              if (window.closeAllModals) window.closeAllModals();
            }
          });
        }
      }, 50);
    });
  }

  if (saveTemplateBtn) {
    saveTemplateBtn.addEventListener('click', async () => {
      const slots = getSlotData();
      if (!slots.length) { showSlotError('Add at least one slot before saving.'); return; }
      if (!validateSlots()) return;
      // Strip per-gig junk (slot_number is recomputed on apply, pay → in payload).
      // Persist door-deal terms so a template saved with door split rehydrates
      // with the same terms instead of falling back to flat.
      const slotPayload = slots.map(_templateSlot);
      _gfShowSaveTemplateModal(slotPayload);
    });
  }

  // Save-as-Template modal (Jun 2026): the prior one-line name prompt
  // only ever created a new template. Per user request, also surface
  // the list of existing templates so the venue can click one to
  // OVERWRITE it — useful when iterating on a template's slot config
  // without piling up duplicates like "Friday Night Live", "Friday
  // Night Live (v2)", etc.
  async function _gfShowSaveTemplateModal(slotPayload) {
    if (!window.showStyledModal) return;
    const _esc = (s) => String(s == null ? '' : s)
      .replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')
      .replace(/"/g,'&quot;').replace(/'/g,'&#39;');
    const existing = Array.isArray(_gigTemplates) ? _gigTemplates : [];
    const newNameInputId = '_gfTplNewName_' + Date.now();

    const existingRowsHtml = existing.length === 0
      ? `<p style="margin:0;font-size:0.78rem;color:var(--text-muted);font-style:italic;">No saved templates yet — give one a name below to save your first.</p>`
      : existing.map(t => {
          const count = (t.slots || []).length;
          return `<button type="button" class="_gfTplOverwriteRow" data-tpl-id="${parseInt(t.id, 10)}" data-tpl-name="${_esc(t.name)}"
                    style="display:flex;justify-content:space-between;align-items:center;gap:12px;width:100%;text-align:left;background:rgba(255,255,255,0.04);border:1px solid rgba(255,255,255,0.10);border-radius:6px;padding:9px 12px;margin-bottom:6px;color:var(--text);cursor:pointer;font-size:0.82rem;transition:background 0.15s,border-color 0.15s;"
                    onmouseover="this.style.background='rgba(245,158,11,0.10)';this.style.borderColor='rgba(245,158,11,0.4)';"
                    onmouseout="this.style.background='rgba(255,255,255,0.04)';this.style.borderColor='rgba(255,255,255,0.10)';">
                    <span><span style="font-weight:600;">${_esc(t.name)}</span> <span style="color:var(--text-muted);font-size:0.74rem;">(${count} slot${count === 1 ? '' : 's'})</span></span>
                    <span style="color:#fbbf24;font-size:0.72rem;font-weight:600;">↻ Overwrite</span>
                  </button>`;
        }).join('');

    const html =
      `<div style="display:flex;flex-direction:column;gap:18px;">
        <!-- New template -->
        <div>
          <label style="display:block;font-size:0.78rem;font-weight:600;color:var(--cyan);margin:0 0 6px;">Save as new template</label>
          <input type="text" id="${newNameInputId}" placeholder="e.g. Friday Night Live, Brunch Acoustic"
            style="width:100%;background:var(--bg);border:1px solid rgba(255,255,255,0.15);border-radius:6px;padding:8px 10px;color:var(--text);font-size:0.86rem;">
          <p style="margin:6px 0 0;font-size:0.72rem;color:var(--text-muted);">Press Enter or click Save New to create.</p>
        </div>
        <!-- Existing list (overwrite) -->
        <div>
          <label style="display:block;font-size:0.78rem;font-weight:600;color:#fbbf24;margin:0 0 8px;">Or overwrite an existing template</label>
          <div style="max-height:240px;overflow-y:auto;">
            ${existingRowsHtml}
          </div>
        </div>
      </div>`;

    let _resolved = false;
    const _doCreate = async () => {
      if (_resolved) return;
      const el = document.getElementById(newNameInputId);
      const name = (el && el.value || '').trim();
      if (!name) { if (el) el.focus(); return false; }  // keep modal open
      _resolved = true;
      try {
        const payload = { name, slots: slotPayload };
        if (window.apiPostSafe) {
          await window.apiPostSafe(`/api/venues/${window.venueId}/gig-templates`, payload);
        } else {
          await fetch(`/api/venues/${window.venueId}/gig-templates`, {
            method: 'POST', credentials: 'include',
            headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
          });
        }
        await refreshGigTemplates();
        /* Close BEFORE the alert, and only on success.
           Before: async handler, so `gf-modals` kept this dialog open and
           left the close to it -- and only the Enter-key path closed it. So
           the BUTTON saved the template, stacked "Template saved." on top,
           and left the Save-as-Template dialog underneath.
           Before the alert, because `closeAllModals` drains the whole gfm
           stack: called after, it would close the confirmation it had just
           opened. Not on failure, because the dialog holds the name the
           venue typed and closing it would throw that away. */
        if (window.closeAllModals) window.closeAllModals();
        (typeof showAlert === 'function' ? showAlert : alert)(`Template "${name}" saved.`);
      } catch (e) {
        _resolved = false;  // allow retry -- otherwise Save New is inert
        (typeof showAlert === 'function' ? showAlert : alert)((e && e.message) || 'Failed to save template');
      }
    };

    const _doOverwrite = async (tplId, tplName) => {
      if (_resolved) return;
      _resolved = true;
      try {
        const url = `/api/venues/${window.venueId}/gig-templates/${parseInt(tplId, 10)}`;
        if (window.apiPutSafe) {
          await window.apiPutSafe(url, { slots: slotPayload });
        } else {
          await fetch(url, {
            method: 'PUT', credentials: 'include',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({ slots: slotPayload })
          });
        }
        await refreshGigTemplates();
        /* Close first, THEN say so: `closeAllModals` drains the whole gfm
           stack, so in the old order it shut the "updated" alert it had
           opened one line earlier and the venue saw it flash. */
        if (window.closeAllModals) window.closeAllModals();
        (typeof showAlert === 'function' ? showAlert : alert)(`Template "${tplName}" updated.`);
      } catch (e) {
        _resolved = false;  // allow retry
        (typeof showAlert === 'function' ? showAlert : alert)((e && e.message) || 'Failed to overwrite template');
      }
    };

    window.showStyledModal(
      '💾 Save as Template',
      html,
      [
        { text: 'Cancel',    style: 'ghost' },
        { text: 'Save New',  style: 'primary', onClick: _doCreate },
      ],
      { size: 'md' }
    );

    // Wire the overwrite rows + Enter-to-save shortcut once the modal is mounted.
    setTimeout(() => {
      const overlay = document.querySelector('.gfm-modal-overlay');
      if (!overlay) return;
      overlay.querySelectorAll('._gfTplOverwriteRow').forEach(btn => {
        btn.addEventListener('click', () => {
          _doOverwrite(btn.dataset.tplId, btn.dataset.tplName);
        });
      });
      const input = overlay.querySelector('#' + newNameInputId);
      if (input) {
        input.focus();
        input.addEventListener('keydown', (e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            _doCreate().then(() => {
              if (_resolved && window.closeAllModals) window.closeAllModals();
            });
          }
        });
      }
    }, 50);
  }

  // Styled template picker — replaces the native <select> dropdown so the
  // open state matches the site (OS-native option lists couldn't be
  // reliably styled across browsers). Each row is clickable to apply that
  // template, with a per-row 🗑 to delete.
  function _gfShowTemplatePicker() {
    if (!_gigTemplates.length) {
      window.showAlert('You haven\'t saved any templates yet. Configure your slots and click "💾 Save as Template" first.', '📋 No Templates Yet');
      return;
    }
    const _esc = (s) => String(s == null ? '' : s)
      .replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')
      .replace(/"/g,'&quot;').replace(/'/g,'&#39;');
    const rowsHtml = _gigTemplates.map(t => {
      const count = (t.slots || []).length;
      return `
        <div class="gf-tpl-row" data-tpl-id="${_esc(t.id)}"
          style="display:flex; align-items:center; justify-content:space-between; gap:10px;
                 padding:10px 12px; background:#0f1116; border:1px solid #2a2f3a; border-radius:6px;
                 margin-bottom:6px; cursor:pointer; transition:border-color 0.12s, background 0.12s;"
          onmouseenter="this.style.borderColor='#06b6d4'; this.style.background='#161a22';"
          onmouseleave="this.style.borderColor='#2a2f3a'; this.style.background='#0f1116';">
          <div style="flex:1; min-width:0; color:#fff; font-weight:600; font-size:0.9rem; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">
            ${_esc(t.name)} <span style="color:#94a3b8; font-weight:500; font-size:0.8rem;">(${count} slot${count === 1 ? '' : 's'})</span>
          </div>
          <button type="button" class="gf-tpl-del" data-tpl-id="${_esc(t.id)}" data-tpl-name="${_esc(t.name)}"
            style="background:transparent; border:0; color:#fca5a5; font-size:1.05rem; cursor:pointer; padding:4px 8px; line-height:1; border-radius:4px;"
            title="Delete this template">🗑</button>
        </div>
      `;
    }).join('');
    const html = `
      <p style="margin:0 0 12px 0; color:#cbd5e1; font-size:0.85rem;">Pick a template to apply to this gig. Click 🗑 to delete one.</p>
      <div id="gfTplList" style="max-height:340px; overflow-y:auto;">${rowsHtml}</div>
    `;
    window.showStyledModal(
      '📋 Load a Template',
      html,
      [ { text: 'Close', style: 'ghost' } ],
      { size: 'sm' }
    );
    // Delegate row clicks (apply) + delete clicks. Wait a tick so the
    // modal is in the DOM.
    setTimeout(() => {
      const list = document.getElementById('gfTplList');
      if (!list) return;
      list.addEventListener('click', async (e) => {
        const delBtn = e.target.closest('.gf-tpl-del');
        if (delBtn) {
          e.stopPropagation();
          const id   = delBtn.getAttribute('data-tpl-id');
          const name = delBtn.getAttribute('data-tpl-name');
          window.showConfirm(
            '🗑 Delete template?',
            `Delete template "${name}"? This can't be undone.`,
            async () => {
              try {
                const url = `/api/venues/${window.venueId}/gig-templates/${id}`;
                if (window.apiDeleteSafe) await window.apiDeleteSafe(url);
                else await fetch(url, { method: 'DELETE', credentials: 'include' });
                await refreshGigTemplates();
                if (window.closeAllModals) window.closeAllModals();
              } catch (e) {
                window.showAlert((e && e.message) || 'Failed to delete template', 'Error');
              }
            },
            null,
            { confirmLabel: 'Delete', confirmStyle: 'danger', tone: 'warning' }
          );
          return;
        }
        const row = e.target.closest('.gf-tpl-row');
        if (!row) return;
        const id = row.getAttribute('data-tpl-id');
        const tpl = _gigTemplates.find(t => String(t.id) === String(id));
        if (!tpl) return;
        window.showConfirm(
          '📋 Apply template?',
          `Replace the current slot configuration with template "${tpl.name}"?`,
          () => {
            applyTemplate(tpl);
            if (window.closeAllModals) window.closeAllModals();
          },
          null,
          { confirmLabel: 'Apply', confirmStyle: 'primary', tone: 'warning' }
        );
      });
    }, 30);
  }

  if (loadTemplateBtn) {
    loadTemplateBtn.addEventListener('click', () => {
      _gfShowTemplatePicker();
    });
  }

  // Expose for index-init to call when the gig modal opens
  window._refreshGigTemplates = refreshGigTemplates;

  // ── DOOR DEAL (Jun 2026) ────────────────────────────────────────────────
  // Deal CONFIG is now inline per slot (see .slot-deal-row inside each
  // slot card in addSlotRow). Values flow through getSlotData() and
  // persist with the gig save — no separate "Configure Door Deals"
  // popover, no "save gig first" gate.
  //
  // Settlement (post-show) keeps its dedicated button — `settleDealsBtn`
  // appears on past gigs only, walks each door-deal slot, prompts for
  // door receipts, POSTs to /api/gigs/{gid}/slots/{sid}/settle.
  const settleDealsBtn = document.getElementById('settleDealsBtn');


  // (Jun 2026) _openDealConfig() removed — deal config moved inline into
  // each slot row's .slot-deal-row so it persists with the gig save and
  // no longer requires a saved gig as a precondition.

  // Door settle UI now uses a real modal (no more prompt()). Walks
  // through pending slots one at a time: opens the modal for slot 1,
  // waits for Finalize, then opens slot 2, etc. Modal handles its own
  // input formatting, live total calculation, and error display.
  let _doorSettleQueue = [];   // remaining pending slots to walk
  let _doorSettleActive = null; // current slot being settled in the modal

  // ATM-style live formatter for the receipts input. Mirrors the
  // _liveFormatPayAmount helper used by slot-pay-amount + slot-door-
  // guarantee — same rightmost-two-digits-are-cents behavior so the
  // typing experience is identical to other pay inputs on the site.
  function _liveFormatReceiptsInput(input) {
    const digits = input.value.replace(/\D/g, '').slice(0, 9);
    if (!digits) {
      input.value = '0.00';
    } else {
      const padded = digits.padStart(3, '0');
      const dollarsPart = padded.slice(0, -2);
      const centsPart   = padded.slice(-2);
      input.value = parseInt(dollarsPart, 10).toLocaleString('en-US') + '.' + centsPart;
    }
    setTimeout(() => input.setSelectionRange(input.value.length, input.value.length), 0);
  }

  function _parseReceiptsCents() {
    const raw = (document.getElementById('doorSettleReceiptsInput')?.value || '0').replace(/,/g, '');
    const dollars = parseFloat(raw) || 0;
    return Math.max(0, Math.round(dollars * 100));
  }

  function _updateDoorSettleTotal() {
    if (!_doorSettleActive) return;
    const gua = _doorSettleActive.guarantee_cents || 0;
    const pct = _doorSettleActive.door_pct || 0;
    const receipts = _parseReceiptsCents();
    const doorShare = Math.floor((receipts * pct) / 100);
    // Mirror backend _compute_settled_pay: max(g, g + door_share)
    const total = Math.max(gua, gua + doorShare);
    const fmt = (c) => '$' + (c / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const totalEl = document.getElementById('doorSettleTotal');
    const breakdownEl = document.getElementById('doorSettleBreakdown');
    const shareEl = document.getElementById('doorSettleDoorShare');
    if (totalEl) totalEl.textContent = fmt(total);
    if (shareEl) shareEl.textContent = fmt(doorShare);
    if (breakdownEl) breakdownEl.textContent = `= ${fmt(gua)} guarantee + ${fmt(doorShare)} door share`;
  }

  window._openDoorSettleModal = _openDoorSettleModal;
  function _openDoorSettleModal(slot) {
    _doorSettleActive = slot;
    const modal = document.getElementById('doorSettleModal');
    if (!modal) return;
    const sub = document.getElementById('doorSettleSubtitle');
    if (sub) {
      sub.textContent = `Slot ${slot.slot_number}${slot.artist_name ? ' — ' + slot.artist_name : ''}`;
    }
    // ITEM 10: surface the settle deadline. Fetch the gig's parent
    // transaction's scheduled_process_at and show a "X left to
    // revise" ticker. Cached on the slot data object so re-opens
    // skip the network call. Server-side enforcement is still the
    // source of truth — the hint is purely informational.
    const deadlineHint = document.getElementById('doorSettleDeadlineHint');
    function _renderDeadline(cutoffMs) {
      if (!deadlineHint) return;
      if (!cutoffMs || cutoffMs <= Date.now()) { deadlineHint.style.display = 'none'; return; }
      const remainMs = cutoffMs - Date.now();
      const hrs = Math.floor(remainMs / 3_600_000);
      const mins = Math.floor((remainMs % 3_600_000) / 60_000);
      const tl = hrs > 0 ? `${hrs}h ${mins}m` : `${mins}m`;
      const fmt = new Date(cutoffMs).toLocaleString('en-US', {
        hour: 'numeric', minute: '2-digit', timeZoneName: 'short',
        month: 'short', day: 'numeric'
      });
      deadlineHint.innerHTML = `⏰ <strong>${tl} left</strong> to revise — payout fires ${fmt}`;
      deadlineHint.style.display = 'block';
    }
    if (deadlineHint) deadlineHint.style.display = 'none';
    if (slot._cutoffMs != null) {
      _renderDeadline(slot._cutoffMs);
    } else if (selectedGig && selectedGig.id) {
      // Lazy fetch — runs once per modal open. Stashes back on the
      // slot data so subsequent re-opens of THIS slot skip the call.
      fetch(`/api/stripe/gig/${selectedGig.id}/transaction-status`, { credentials: 'include' })
        .then(r => r.ok ? r.json() : null)
        .then(d => {
          if (d && d.scheduled_process_at) {
            const _d = new Date(String(d.scheduled_process_at).replace(' ', 'T') + 'Z');
            const ms = isNaN(_d.getTime()) ? null : _d.getTime();
            slot._cutoffMs = ms;
            _renderDeadline(ms);
          }
        })
        .catch(() => {});
    }
    document.getElementById('doorSettleGuarantee').textContent =
      '$' + ((slot.guarantee_cents || 0) / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    document.getElementById('doorSettleDoorPct').textContent = (slot.door_pct || 0) + '%';
    const inp = document.getElementById('doorSettleReceiptsInput');
    // Pre-populate prior receipts when re-opening a settled slot (the
    // venue is editing — extra cash counted, refunds reconciled, etc.).
    // Backend door_receipts_cents is the canonical prior value;
    // settled_at being set means we're in re-edit mode.
    if (slot.settled_at && slot.door_receipts_cents != null) {
      const cents = Number(slot.door_receipts_cents) || 0;
      const dollars = Math.floor(cents / 100);
      const remainder = (cents % 100).toString().padStart(2, '0');
      inp.value = dollars.toLocaleString('en-US') + '.' + remainder;
    } else {
      inp.value = '0.00';
    }
    _updateDoorSettleTotal();
    const errEl = document.getElementById('doorSettleErrorMsg');
    if (errEl) { errEl.style.display = 'none'; errEl.textContent = ''; }
    modal.classList.remove('hidden');
    // Defer focus so the click that opened it doesn't immediately re-blur.
    setTimeout(() => { inp.focus(); inp.setSelectionRange(inp.value.length, inp.value.length); }, 30);
  }

  function _closeDoorSettleModal() {
    const modal = document.getElementById('doorSettleModal');
    if (modal) modal.classList.add('hidden');
    _doorSettleActive = null;
  }

  async function _doorSettleFinalize() {
    if (!_doorSettleActive || !selectedGig || !selectedGig.id) return;
    const slot = _doorSettleActive;
    const cents = _parseReceiptsCents();
    const finalizeBtn = document.getElementById('doorSettleFinalizeBtn');
    const errEl = document.getElementById('doorSettleErrorMsg');
    if (errEl) { errEl.style.display = 'none'; errEl.textContent = ''; }
    if (finalizeBtn) { finalizeBtn.disabled = true; finalizeBtn.textContent = 'Finalizing…'; }
    try {
      const payload = { door_receipts_cents: cents };
      const res = window.apiPostSafe
        ? await window.apiPostSafe(`/api/gigs/${selectedGig.id}/slots/${slot.slot_id}/settle`, payload)
        : await (await fetch(`/api/gigs/${selectedGig.id}/slots/${slot.slot_id}/settle`, {
            method: 'POST', credentials: 'include',
            headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
          })).json();
      // Persist what we just settled into the in-memory __doorSlotData
      // entry too — when the venue re-opens the door receipts dialog
      // for the same slot without refreshing the page, the input pre-
      // populates with the prior receipts instead of resetting to 0.00.
      // (slot here === window.__doorSlotData[slot.slot_id] — same
      // object reference, mutating it updates both.)
      try {
        slot.door_receipts_cents = cents;
        slot.settled_at = new Date().toISOString();
        if (res && res.settled_pay_cents != null) {
          slot.settled_pay_cents = res.settled_pay_cents;
        }
      } catch (_) {}
      _closeDoorSettleModal();
      if (res && res.settled_pay_dollars != null) {
        const msg = res.warning
          ? `Slot ${slot.slot_number}: ${res.warning}`
          : `Slot ${slot.slot_number} settled: artist will be paid $${res.settled_pay_dollars} via platform.`;
        (typeof showAlert === 'function' ? showAlert : alert)(msg,
          res.warning ? 'Door Settled — Action Required' : undefined);
      }
      // Broadcast a stale-data event so any open Payments tab in THIS
      // browser reloads its transaction list. Settle changes both the
      // venue_charge total AND every artist_payout amount on this gig
      // (via _recompute_gig_fees) — without this, the Payments tab
      // shows last-load's numbers until the user manually refreshes.
      try {
        window.dispatchEvent(new CustomEvent('gigsfill:payments-stale', {
          detail: { reason: 'door-settle', gig_id: selectedGig && selectedGig.id }
        }));
      } catch (_) {}
      // Walk to the next pending slot, if any.
      if (_doorSettleQueue.length) {
        _openDoorSettleModal(_doorSettleQueue.shift());
      }
    } catch (e) {
      if (errEl) {
        errEl.textContent = 'Failed to finalize: ' + ((e && e.message) || 'unknown error');
        errEl.style.display = 'block';
      }
    } finally {
      if (finalizeBtn) { finalizeBtn.disabled = false; finalizeBtn.textContent = 'Finalize Artist Payment'; }
    }
  }

  async function _openDealSettle() {
    if (!selectedGig || !selectedGig.id) return;
    let pending = [];
    try {
      const data = window.apiGetSafe
        ? await window.apiGetSafe(`/api/gigs/${selectedGig.id}/slots/pending-settlement`)
        : await (await fetch(`/api/gigs/${selectedGig.id}/slots/pending-settlement`, { credentials: 'include' })).json();
      pending = (data && data.pending) || [];
    } catch (_) {}
    if (!pending.length) {
      (typeof showAlert === 'function' ? showAlert : alert)('No door-deal slots to settle.');
      return;
    }
    // Queue the rest; open the modal on the first one. After each
    // Finalize the next slot pops up automatically.
    _doorSettleQueue = pending.slice(1);
    _openDoorSettleModal(pending[0]);
  }

  // Wire modal event listeners once DOM is ready (script runs at end of
  // body so elements exist by now).
  (function _wireDoorSettleModal() {
    const inp = document.getElementById('doorSettleReceiptsInput');
    if (inp) {
      inp.addEventListener('input', () => { _liveFormatReceiptsInput(inp); _updateDoorSettleTotal(); });
      // Select-all on focus so click-to-edit behaves like the other pay pills.
      inp.addEventListener('focus', () => inp.setSelectionRange(0, inp.value.length));
    }
    const cancelBtn = document.getElementById('doorSettleCancelBtn');
    if (cancelBtn) cancelBtn.addEventListener('click', _closeDoorSettleModal);
    const finalizeBtn = document.getElementById('doorSettleFinalizeBtn');
    if (finalizeBtn) finalizeBtn.addEventListener('click', _doorSettleFinalize);
  })();

  if (settleDealsBtn) settleDealsBtn.addEventListener('click', _openDealSettle);

  // Reveal Settle button when viewing a past gig with door-deal slots.
  // Show the button as soon as the gig STARTS (was: after midnight of
  // the gig day). Venues count the cash drawer at end of night and want
  // to settle on the spot — making them wait until 12 AM is annoying
  // and risky (cash sits unentered overnight). The actual settlement
  // still requires the slot to be `booked` and not yet settled
  // (door_settle.py enforces both, plus deal_type='door'), so showing
  // the button early is safe — if nothing's settle-eligible the modal
  // says "No door-deal slots to settle." For multi-slot gigs the gate
  // uses the gig's start_time, which is the earliest slot's start
  // (slot ordering is by start_time ASC).
  window._maybeShowSettleBtn = function(gig) {
    // The inline "Add Door Receipts" button now lives on each door
    // slot's row in the gig modal (gig-modal.js _slotRow). Keep this
    // legacy button hidden — leaving the function exported so other
    // call sites don't break, but it's a no-op now.
    if (settleDealsBtn) settleDealsBtn.style.display = 'none';
  };


  let currentDate = new Date();
  let selectedGig = null;
  let selectedDate = null;
  
  // Gig cache - avoids fetching from API on every calendar render
  let venueGigsCache = [];
  /* Exposed as a READER, not the array itself (2026-11-23).
   *
   * `venue-create-gigs-init.js` needs "which of my nights are booked" to
   * warn a venue that is hiding itself, and a second query for that
   * would answer differently from the calendar sooner or later. A
   * function rather than `window.venueGigsCache = venueGigsCache`
   * because this binding is REASSIGNED on every refresh, and the
   * exported reference would go stale at the first one -- silently
   * reporting the gigs as they were on page load. */
  window.gfVenueGigsCache = function () { return venueGigsCache; };
  let gigsCacheDirty = true;

  // Expose the cache + venue id/name to page-level scripts (the "Show
  // All Gigs" launcher in venue-create-gigs.html needs to build the
  // shared list-modal payload without duplicating the fetch).
  window._vcgGigsCache = () => venueGigsCache;
  window._vcgVenueId = venueId;

  async function refreshGigs() {
    venueGigsCache = await api(`/venues/${venueId}/gigs`);
    gigsCacheDirty = false;
    window._vcgVenueName = (venueGigsCache && venueGigsCache[0] && venueGigsCache[0].venue_name) || '';
  }
  
  // ── Edit Gig modal: draft state (2026-11-20) ──────────────────────
  //
  // The owner: *"the edit gig modal of a gig that is in draft mode when I
  // click it it doesn't show the same as draft button as highlighted as
  // clicked. It probably should show that as selected and then there
  // should be a banner saying this is an unpublished gig."*
  //
  // Called on EVERY modal open, which is the point: one modal serves
  // create and edit, so this both reflects an existing gig's state and
  // RESETS it for a new one. Without the reset, opening a draft and then
  // creating a gig would carry a ticked, disabled checkbox into the
  // create form -- the same leak the Hold and recurring resets beside the
  // call site exist to prevent.
  //
  // On an existing gig the checkbox is disabled, because there it reports
  // state rather than offering a choice, and the thing that CHANGES the
  // state is the Publish button. Two lookalike controls behaving
  // differently -- one on Save, one immediately -- is the bug this avoids;
  // and un-ticking it would have to mean un-publishing, which the server
  // refuses once anyone has engaged.
  /* Ask the server whether this night may be pulled back to draft, and
     say so on the control.
   *
   * The three reasons it can be refused -- a booked artist, a committed
   * slot, any availability row -- live in `routes/gigs.unpublish_block_
   * reason` and are NOT restated here. A copy of a gate in JavaScript is
   * correct exactly until the real one is tightened (CLAUDE.md), and
   * this one guards a date disappearing from an artist's calendar.
   *
   * Failure disables the control with the honest wording. Un-publishing
   * is reversible, so a refusal that turns out to be unnecessary costs a
   * click; offering it wrongly produces the 409 dead button that started
   * this. The POST checks again anyway -- a modal opened two minutes ago
   * is not an authority on what is true now.
   */
  async function _refreshUnpublishState(gigId, chk) {
    const pill = chk.closest('.recurring-master-pill');
    const _refuse = (why) => {
      chk.checked = false;
      chk.disabled = true;
      if (pill) {
        pill.style.opacity = '0.75';
        pill.style.cursor = 'default';
        pill.setAttribute('data-tooltip', why);
      }
    };
    try {
      const r = await fetch('/api/gigs/' + (parseInt(gigId, 10) || 0)
                            + '/unpublish-impact', { credentials: 'include' });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const d = await r.json();
      /* The modal may already have moved on to another night. */
      if (!selectedGig || parseInt(selectedGig.id, 10) !== parseInt(gigId, 10)) {
        return;
      }
      if (d && d.can_unpublish) return;        // stays live
      _refuse((d && d.reason)
        || 'This gig cannot be taken off the calendar.');
    } catch (e) {
      _refuse('Could not check whether this gig can be taken off the '
              + 'calendar. Reopen the gig to try again.');
    }
  }

  /* WHAT DRAFTS ARE FOR, in the venue's own words (2026-12-04, the
   * owner): *"Explain that DRAFT gigs are meant for the user to get a
   * feel for their calendar going forward without artists seeing them
   * yet. once they like the look of the calendar, they can publish all
   * Draft gigs at once and begin collecting availability or allowing
   * preferred artists to auto-book."*
   *
   * It is the PURPOSE, not the mechanics -- "artists cannot see it" was
   * already on every surface and still left the venue asking what the
   * feature was for. So it names the shape of the workflow: build it,
   * look at it, publish the lot.
   *
   * THE TAIL IS MODE-DEPENDENT, because the two endings are different
   * products. At a hand-booking venue publishing starts availability
   * coming in and the venue picks; at an artist-booking venue it lets
   * preferred artists book themselves. Both of those are his words, and
   * saying both to a venue that only has one is the noise this is meant
   * to cut. Read off the calendar's own cached rows -- the same
   * `venue_books` flag the blast banner and the publish dialog branch on
   * -- so there is no second fetch and no second rule. With an empty
   * cache it names both, which is honest rather than guessing.
   */
  function _draftPurpose() {
    let vb = null;
    try {
      const rows = (venueGigsCache || []);
      if (rows.length) vb = rows.some(g => Number(g.venue_books) === 1);
    } catch (e) { vb = null; }
    const tail = vb === true
      ? 'start collecting availability from your artists so you can pick '
        + 'who plays each night.'
      : vb === false
        ? 'let your preferred artists book the nights themselves.'
        : 'start collecting availability, or let your preferred artists '
          + 'book the nights themselves \u2014 whichever your venue is set '
          + 'to.';
    return 'Drafts are for getting a feel for your calendar before anyone '
      + 'else sees it: block the dates out, look at the month, change your '
      + 'mind. When it looks right, publish them all at once with '
      + '"Publish All Gigs" and ' + tail;
  }

  function _applyDraftModalState(gig) {
    gig = gig || {};
    const chk = document.getElementById('gigSaveAsDraft');
    const note = document.getElementById('gigDraftNotice');
    const btn = document.getElementById('publishGigBtn');
    const isExisting = !!gig.id;
    const isDraftGig = isExisting && Number(gig.is_draft) === 1;

    if (chk) {
      chk.checked = isExisting ? isDraftGig : false;
      /* On a PUBLISHED gig this is now a live control (2026-12-03, the
         owner: *"the button 'Save as Draft' has hover text saying this
         gig is already published ... the user should be able to
         un-publish it if they want to, so clicking this button and
         saving changes should make it un-published, right?"*).

         He was right that it was a dead end, and the backend was
         already there: `POST /api/gigs/{id}/unpublish` has existed
         since drafts shipped and nothing had ever called it. It
         deletes nothing -- availability rows survive -- which is the
         other half of what he asked for.

         Enabled OPTIMISTICALLY here and corrected a moment later by
         `_refreshUnpublishState`, which asks the server. Starting
         enabled rather than disabled is deliberate: the common night
         can be un-published, and a control that begins dead and comes
         alive reads as a glitch, where one that begins live and
         explains its refusal reads as an answer.

         AND IT IS LIVE ON A DRAFT TOO, as of 2026-12-04 -- the other
         direction, which was still a dead end. The owner: *"once a Gig
         is created in Draft, editing that gig again ... the user cannot
         turn off the 'Save as Draft' button, to turn it into a normal
         gig. We might have done this by design, not sure ... let's make
         the user be able to unclick 'Save as Draft' and it just goes to
         a normal gig if they click Save Changes."*

         It WAS by design, on the reasoning that Publish This Gig below
         is the way back -- and that reasoning was incomplete in exactly
         the way he spotted: a tick-box that can be ticked but never
         un-ticked is a one-way switch wearing a two-way control's
         shape, and the first thing anyone tries is to un-tick it. His
         own reason for wanting it is the Hold Gig route, where he wants
         the date live and then held rather than published-and-open.

         So the pill is never disabled now. Both directions go through
         Save Changes, and `publishGigBtn` stays as the one-press route
         for somebody who only wants to publish. */
      chk.disabled = false;
      const pill = chk.closest('.recurring-master-pill');
      if (pill) {
        pill.style.opacity = '';
        pill.style.cursor = 'pointer';
        /* THE DRAFT HALF OF THE EXPLANATION (2026-12-04). The owner,
           of the paragraph this replaced on the Line-Up card: *"i like
           this but it's also confusing. can you write this text in the
           appropriate hover text area over Draft and Hold Gig buttons,
           etc..."*

           Three states, three sentences, each saying what pressing THIS
           does from where the venue currently is. The thing all three
           have to carry is what a draft costs -- that no artist can see
           it, so nobody can answer, be asked, or be offered it -- which
           is the fact the card's paragraph existed to deliver. Hold Gig
           is named as the alternative but NOT explained here; its own
           pill's tooltip does that, so neither box repeats the other. */
        pill.setAttribute('data-tooltip', isExisting
          ? (isDraftGig
             ? 'This gig is a draft, so no artist can see it \u2014 nobody '
               + 'can mark themselves available for it, be asked about it, '
               + 'or be offered it. Un-tick this and save to publish it '
               + '("Publish This Gig" below does the same in one press). '
               + 'To put the date up without letting anyone book it, use '
               + 'Hold Gig instead.'
             : 'Tick this and save to take the gig off the calendar. '
               + 'Artists stop seeing it, so nobody can answer or be asked '
               + 'about it; nothing is deleted and any availability '
               + 'already collected is kept.')
          : 'Nothing is published, nobody is emailed, and no artist can '
            + 'see, answer or be asked about these until you press '
            + 'Publish. ' + _draftPurpose()
            + ' Or use Hold Gig to put a date up that only the artists '
            + 'you name are offered.');
      }
      if (isExisting && !isDraftGig) _refreshUnpublishState(gig.id, chk);
    }
    if (note) note.hidden = !isDraftGig;
    if (btn) btn.style.display = isDraftGig ? '' : 'none';
    return { isExisting: isExisting, isDraftGig: isDraftGig };
  }

  // ── unpublished-drafts banner (2026-11-20) ────────────────────────
  //
  // Reads the cache the calendar already has. Called from renderCalendar,
  // so it refreshes on every month change and after every mutation that
  // invalidates the cache -- there is no separate "now update the banner"
  // call to forget.
  function _renderDraftBanner(gigs) {
    const box = document.getElementById('venueDraftBanner');
    if (!box) return;                       // stale cached page: no banner
    const drafts = (gigs || []).filter(g => Number(g.is_draft) === 1);
    /* The count `venue-alert-strip.js` reads for this panel's button
       (2026-12-04). Set BEFORE the early returns, and on every one of
       them, or a count left over from a calendar that had drafts keeps a
       button lit over a panel with nothing in it. */
    box.setAttribute('data-gf-count', String(drafts.length));
    if (drafts.length === 0) { box.hidden = true; return; }

    /* NOT AT A HAND-BOOKING VENUE (2026-12-04). The owner, of this
       banner once the Gig Line-Up section moved to the top of the
       calendar: *"we don't need this banner now since we moved the Gig
       Line-Up section."*

       Right: that section draws its own unpublished-dates strip -- same
       count, same dates, same Publish All Gigs and a Publish This Gig
       per row -- so the two said the same thing twice, a few hundred
       pixels apart.

       IT STAYS FOR EVERY OTHER VENUE, which is the part worth being
       careful about: the Gig Line-Up section renders only where
       `booking_mode` is `venue_books` (`_revealLineupTab`), so dropping
       this banner outright would leave an `artist_books` venue with
       drafts, no strip, and NO Publish All Gigs anywhere on the page.
       The owner's own call once that was pointed out: *"you'r eright
       about banner for other venues so they see banner when the gig
       linup section isn't present."*

       The mode comes off the gig ROWS this function was handed -- the
       same `venue_books` flag `publishAllDrafts` and the blast banner
       read. Not from `#lineupSection`'s visibility: that is set by
       `_revealLineupTab` on page load while this runs from
       `renderCalendar` after the gigs land, and reading it would be a
       race whose losing side flashes a duplicate banner. */
    /* IT STANDS DOWN AT A HAND-BOOKING VENUE, and this is the third
       state of that decision in one day -- worth spelling out, because
       each turn was right about a different arrangement.
    
       Suppressed in the morning: the Gig Line-Up SECTION drew its own
       unpublished strip, so two cards said the same thing a few hundred
       pixels apart (*"we don't need this banner now since we moved the
       Gig Line-Up section"*).
    
       Un-suppressed when the three summaries became collapsed buttons:
       the strip was still inside the section, so suppressing here would
       have made "Unpublished" read 0 at every venue that hand-books.
    
       Suppressed again now, because the owner moved that strip OUT of
       the section and into the Unpublished panel itself: *"unpublished
       button, when clicked show the banner we have already under Gig
       Line-Up ... then, we can lose the banners under Gig Line-Up all
       together."* So at a `venue_books` venue `#venueUnpublishedPanel`
       carries the summary and this element would be a second one.
    
       IT STAYS FOR EVERY OTHER VENUE: `venue-lineup.js` only loads
       where `booking_mode` is `venue_books`, so at an `artist_books`
       venue this is still the only thing that knows about drafts, and
       `venue-alert-strip.js` falls back to it for that reason. Dropping
       it outright would leave those venues with no unpublished summary
       and no Publish All Gigs anywhere -- the owner's own correction
       when that was pointed out: *"you'r eright about banner for other
       venues so they see banner when the gig linup section isn't
       present."*
    
       The mode comes off the gig ROWS this function was handed, never
       from `#lineupSection`'s visibility: that is set by
       `_revealLineupTab` on page load while this runs from
       `renderCalendar` after the gigs land, and reading it would be a
       race whose losing side flashes a duplicate. */
    if ((gigs || []).some(g => Number(g.venue_books) === 1)) {
      box.hidden = true;
      box.setAttribute('data-gf-count', '0');
      return;
    }
    // Local calendar dates, compared as date-only strings. `gigs.date` is
    // venue-local naive text (CLAUDE.md: three clocks, and a gig date is
    // on none of the obvious ones), and the venue user's browser is in the
    // venue's timezone far more reliably than this server is -- so the
    // comparison is done here, on strings, rather than asking the server
    // what "today" is.
    const _d = new Date();
    const _iso = (dt) => dt.getFullYear() + '-'
      + String(dt.getMonth() + 1).padStart(2, '0') + '-'
      + String(dt.getDate()).padStart(2, '0');
    const today = _iso(_d);
    const in4w = _iso(new Date(_d.getTime() + 28 * 864e5));

    const past    = drafts.filter(g => (g.date || '') < today).length;
    const soon    = drafts.filter(g => (g.date || '') >= today
                                    && (g.date || '') <= in4w).length;
    const n = drafts.length;

    const head = document.getElementById('venueDraftHeadline');
    const detail = document.getElementById('venueDraftDetail');
    if (head) {
      // No icon (2026-11-20, the owner: *"Get rid of the pencil icon"*).
      // The dashed banner and the word "unpublished" already say it.
      /* 2026-11-21, the owner: *"let's capitalize this and make the
       * number a different color, green, or purple or something to make it
       * stand out....and make the arrow to the right of this a little
       * bigger so user can easily see it."*
       *
       * `innerHTML` rather than `textContent` now, so the count can carry
       * its own color. Safe here because every value interpolated is a
       * NUMBER this function computed from `drafts.length` -- nothing from
       * a gig row, a title or a venue name reaches this string. Purple is
       * the platform accent (`--purple`, the same #7c6bff as the stat
       * bubbles); green already means Publish on the button beside it, so
       * using it here would read as "done". */
      /* Same spacing fix as the Line-Up strip's count, for the same
         reason -- a big bold number against ordinary text needs more
         than a word-space. Done together because they are the same
         sentence in two places and one of them left crowded reads as
         the odd one out. */
      head.innerHTML = `<span style="color:#7c6bff; font-size:1.05rem;`
        + ` font-weight:800; margin-right:4px;">${n}</span>`
        + ` Unpublished Gig${n === 1 ? '' : 's'}`
        + ` \u2014 Artists Cannot See ${n === 1 ? 'It' : 'Them'}`;
    }
    if (detail) {
      // The expensive case is said first and plainly: the blast windows
      // are 4w / 2w / 1w / 36h, so a date published inside 4 weeks has
      // already lost at least one of them.
      /* Say the rows open: a list of dates does not look clickable, and
         the whole feature is useless if nobody tries.

         `innerHTML` since 2026-12-03, for the colour the owner asked for
         -- *"make this banner section more colorful ... some different
         colors for some of the text so it pops a bit more."* Safe here
         for the same reason the headline above is: every value that
         reaches this string is a NUMBER this function computed from
         `drafts.length`. Nothing from a gig row, a title or a venue name
         goes through it, and the per-gig rows below stay `textContent`.
         Amber for the within-4-weeks count and red for the passed one,
         matching the DRAFT word and the "date passed" marker in the list
         -- so a colour means the same thing in both halves of the
         banner. */
      const _n = (v, color) => `<strong style="color:${color};">${v}</strong>`;
      const html = [];
      if (soon) {
        html.push(`${_n(soon, '#fbbf24')} ${soon === 1 ? 'is' : 'are'} `
                  + `within 4 weeks &mdash; publishing late means fewer `
                  + `artists get the blast`);
      }
      if (past) {
        html.push(`${_n(past, '#fca5a5')} `
                  + `${past === 1 ? 'date has' : 'dates have'} already `
                  + `passed and can no longer be booked`);
      }
      if (!html.length) {
        html.push('Nothing is sent and nobody can book these until you '
                  + 'press Publish');
      }
      /* And what drafts are FOR, on the banner too (2026-12-04). The
         pill's tooltip is read by somebody DECIDING to make one; this
         line is read by somebody who already has several and is looking
         at the count, which is exactly the moment "publish them all at
         once" means something. Same `_draftPurpose()`, so the two cannot
         describe the workflow differently. */
      detail.innerHTML = html.join('. ') + '. '
        + '<span style="color:#86efac;">Open the list and click any date '
        + 'to see that gig.</span>';
      /* A separate node with `textContent`, not more `innerHTML`. The
         line above is safe because every value in it is a NUMBER this
         function computed; `_draftPurpose()` is prose, and appending it
         through `textContent` keeps that distinction visible instead of
         widening the innerHTML string and relying on an escaper. It also
         keeps `_renderDraftBanner`'s dependencies to one function the
         jsdom suite can slice. */
      const _purp = document.createElement('div');
      _purp.style.cssText = 'margin-top:4px;color:var(--text-gray,#94a3b8);'
        + 'font-weight:400;';
      _purp.textContent = _draftPurpose();
      detail.appendChild(_purp);
    }
    box.hidden = false;

    // The list the headline opens -- the SAME `drafts` array Publish All
    // sends, so the two cannot disagree about what is included.
    const list = document.getElementById('venueDraftList');
    if (list) {
      const _fmt = (iso) => {
        // Parsed as local parts, never `new Date('YYYY-MM-DD')` -- that is
        // read as UTC midnight and renders as the previous day for every
        // timezone west of London, which is all of them here.
        const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ''));
        if (!m) return String(iso || '(no date)');
        const d = new Date(+m[1], +m[2] - 1, +m[3]);
        return d.toLocaleDateString(undefined, {
          weekday: 'short', month: 'short', day: 'numeric', year: 'numeric'
        });
      };
      const rows = drafts.slice().sort((a, b) =>
        String(a.date || '').localeCompare(String(b.date || '')));
      list.innerHTML = '';
      rows.forEach(g => {
        /* TWO SIBLING BUTTONS IN A WRAPPER since 2026-12-03, because the
           owner asked for a Publish on each date here too: *"on Calendar
           page banner, if user expands the banner to show date lines,
           add the 'Publish This Gig' button right justified here also."*
        
           A wrapper rather than a button inside the row button: they do
           not nest and the browser drops one -- the same constraint that
           already put Publish All outside the headline toggle. */
        const wrap = document.createElement('div');
        wrap.style.cssText = 'display:flex; gap:10px; align-items:center;'
          + 'border-bottom:1px solid rgba(16,185,129,0.12);';
        // A real <button>: keyboard-reachable and announced, same reason
        // the headline toggle is one. All the resets are needed because a
        // button inherits none of them.
        const row = document.createElement('button');
        row.type = 'button';
        row.title = 'Open this gig';
        row.style.cssText = 'display:flex; gap:10px; align-items:baseline;'
          + 'padding:5px 0; font-size:0.68rem; flex:1; min-width:0;'
          + 'background:none; border:0; text-align:left; font:inherit;'
          + 'cursor:pointer; color:inherit;';
        // Hover affordance, inline because this element is built in JS and
        // the page's stylesheet has no hook for it.
        row.addEventListener('mouseenter', () => {
          row.style.background = 'rgba(124,139,161,0.18)';
        });
        row.addEventListener('mouseleave', () => {
          row.style.background = 'none';
        });
        // The same call a calendar bubble makes, on the same cache object,
        // so the row cannot open a different modal than the bubble does.
        row.addEventListener('click', () => {
          try { openGigModal(g); }
          catch (e) { console.error('open draft gig', e); }
        });
        const when = document.createElement('span');
        // 2026-11-20, the owner: *"make the date same size as unpublished
        // word above it too"*. Read off the headline rather than hardcoded
        // to 0.84rem, so the two cannot drift: there is one declared size
        // and the date inherits it. Falls back to the row's own size if
        // the headline is missing or the browser reports nothing, which
        // keeps a stale cached page readable rather than unstyled.
        const _headSize = (() => {
          const h = document.getElementById('venueDraftHeadline');
          if (!h) return '';
          try {
            return (h.style && h.style.fontSize)
                || window.getComputedStyle(h).fontSize || '';
          } catch (_) { return ''; }
        })();
        when.style.cssText = 'min-width:116px; color:var(--text);'
          + (_headSize ? `font-size:${_headSize};` : '');
        when.textContent = _fmt(g.date);
        /* The SPAN, not the start alone (2026-12-03, the owner: *"in the
           banner, the date lines, let's add the start and end time of the
           gig too, now we just show the start time."*). An en dash and
           `formatTime12Hour` on both ends, which is the spelling
           `venue-lineup.js`'s `headTime` already uses for the same job --
           a second format for one pair of times is how two screens come
           to disagree about a night. A gig with no end_time keeps the
           bare start rather than printing a dangling dash. */
        const _when = g.start_time
          ? formatTime12Hour(g.start_time)
            + (g.end_time ? ' \u2013 ' + formatTime12Hour(g.end_time) : '')
          : '';
        /* The time is built up from nodes rather than one `textContent`
           join, because it now carries its own colour and the title does
           not -- and a gig title is venue-entered text, so it must stay
           `textContent`. Colour is DECORATION here on purpose: the owner
           is colour-blind, so the date, the time and the words carry the
           meaning and the hue only makes the row easier to scan. */
        const what = document.createElement('span');
        what.style.cssText = 'color:var(--text-gray); flex:1;'
          + 'font-size:0.63rem;';
        if (_when) {
          const t = document.createElement('span');
          // Cyan: the platform's "a time/detail" accent, and not the
          // amber the DRAFT word uses nor the green the box outline uses,
          // so three things in one banner stay three things.
          t.style.cssText = 'color:#22d3ee; font-weight:600;';
          t.textContent = _when;
          what.appendChild(t);
        }
        const _rest = [];
        if (g.title) _rest.push(g.title);
        if (g.artist_type) _rest.push(g.artist_type);
        if (_rest.length) {
          const r = document.createElement('span');
          r.textContent = (_when ? ' \u00b7 ' : '') + _rest.join(' \u00b7 ');
          what.appendChild(r);
        }
        if (!_when && !_rest.length) what.textContent = 'Open gig';
        const past = document.createElement('span');
        if (String(g.date || '') < today) {
          /* Bold AND coloured, in that order of importance. The owner is
             colour-blind, so the WORDS "date passed" and the weight are
             what carry this; the red is a third channel added 2026-12-03
             with the rest of the colour, and removing it must leave the
             state fully legible. */
          past.style.cssText = 'color:#fca5a5; font-size:0.6rem;'
            + 'font-weight:700; white-space:nowrap;';
          past.textContent = 'date passed';
        }
        row.appendChild(when); row.appendChild(what); row.appendChild(past);
        wrap.appendChild(row);
        /* Right-justified, after the flexible row. The label comes from
           `gf-lineup-row.js` when it is loaded -- one speller for the
           four surfaces that now carry this button -- with the literal
           as the fallback arm, because this banner renders on a page
           where that module is loaded but a stale cached copy is exactly
           what the `?v=` convention exists to catch, and a button
           reading "undefined" is worse than a duplicated string. */
        const pub = document.createElement('button');
        pub.type = 'button';
        const _R = (window.gfLineupRow && window.gfLineupRow.TEXT) || {};
        pub.textContent = _R.publishOne || 'Publish This Gig';
        pub.title = _R.publishOneTitle
          || 'Publish just this date. Artists can see it straight away.';
        /* BLACK on this green, not white (2026-12-03, the owner's
           *"text needs to be black with this green button"*). The pair
           comes from `gf-lineup-row.js` when it is loaded, so the four
           publish buttons cannot be recoloured apart, with the literals
           as the fallback arm for a stale cached copy -- an unreadable
           button is worse than a duplicated hex. It is the same pair
           `.calendar .gig.open` already uses on this fill. */
        pub.style.cssText = 'flex-shrink:0; font-size:0.7rem;'
          + 'font-weight:700; color:' + (_R.publishOnFill || '#000000')
          + '; background:' + (_R.publishFill || '#10b981')
          + '; border:none;'
          + 'border-radius:6px; padding:4px 10px; cursor:pointer;'
          + 'white-space:nowrap;';
        pub.addEventListener('click', async (ev) => {
          /* The row behind it opens the gig, so the publish must not
             also open it -- the wrapper is a flex row, not a button, so
             there is no nesting to bubble through, but the row's own
             handler sits on a SIBLING and a stray bubble would be a
             modal opening over the confirmation. */
          ev.stopPropagation();
          ev.preventDefault();
          /* `window.gfPublishOneGig`, not the local `publishOneGig`, and
             the reason is the same one that keeps the Line-Up tab's
             buttons on the global: ONE door for four surfaces. It also
             makes this row testable -- `venue_draft_banner_dom.js`
             slices `_renderDraftBanner` out of a 252KB IIFE, so a
             closure reference here is a ReferenceError at eval time
             rather than a failed check, and the whole suite dies
             reporting nothing. */
          if (typeof window.gfPublishOneGig !== 'function') {
            if (window.showErrorModal) {
              window.showErrorModal('Publishing is not available yet '
                + '\u2014 reload and try again.');
            }
            return;
          }
          const was = pub.textContent;
          pub.disabled = true;
          pub.textContent = 'Publishing\u2026';
          try {
            await window.gfPublishOneGig(g.id);
          } finally {
            /* The node may be gone: a successful publish re-renders this
               list out from under it. */
            try { pub.disabled = false; pub.textContent = was; }
            catch (e) {}
          }
        });
        wrap.appendChild(pub);
        list.appendChild(wrap);
      });
    }

    const toggle = document.getElementById('venueDraftToggle');
    if (toggle && !toggle.dataset.wired) {
      toggle.dataset.wired = '1';
      toggle.addEventListener('click', () => {
        const box2 = document.getElementById('venueDraftList');
        const caret = document.getElementById('venueDraftCaret');
        if (!box2) return;
        const open = box2.hidden;          // about to become open
        box2.hidden = !open;
        toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
        // \u25be down when open, \u25b8 right when closed.
        if (caret) caret.innerHTML = open ? '&#9662;' : '&#9656;';
      });
    }

    const btn = document.getElementById('venueDraftPublishBtn');
    if (btn && !btn.dataset.wired) {
      btn.dataset.wired = '1';
      btn.addEventListener('click', async () => {
        await window.gfPublishAllDrafts(btn);
      });
    }
  }

  /* THE THREE `_pub*` HELPERS BELOW SAT INSIDE `_renderDraftBanner` UNTIL
     2026-12-04, and a function declared inside another function is
     invisible to that function's SIBLINGS. `publishAllDrafts` and
     `publishOneGig` are siblings, and both call these -- so every press
     of Publish All Gigs threw `_pubLoadRoster is not defined` before it
     published anything, and publishing one gig threw
     `_pubAskRoster is not defined` the moment the venue picked anybody
     to email (the owner, publishing gig 790 off the Edit Gig screen:
     *"error '_pubAskRoster is not defined' ... Saved Gig, sent email to
     my list of preferred artists"* -- the publish landed, the emails
     never went).

     It came from the 2026-12-03 lift-out, when `publishAllDrafts` was
     moved out of `#venueDraftPublishBtn`'s click handler so the Line-Up
     strip could share it: the body went out and these three did not,
     and `_renderDraftBanner`'s closing brace landed after them. The
     8-space indentation still visible inside `publishAllDrafts` is the
     fingerprint of that move. Nothing failed at load -- the file parses,
     and `_renderDraftBanner` re-declared all three on every calendar
     render, harmlessly, for eleven days.

     `tests/js/the_publish_helpers_are_in_scope.js` fails if any of them
     is nested again: it reads brace DEPTH, because both arrangements
     contain exactly the same lines and every "is it defined?" check
     passes against the bug. */
  /* Publishing at a hand-booking venue tells nobody, so the dialog asks.
   *
   * 2026-11-23, the owner, on the old `window.confirm`: *"how do artists
   * know this gig is now wanting their availability? i think this modal
   * needs to have the same artist list we already built, so user can
   * choose to send an email to all or whomever they choose from the
   * list"*.
   *
   * The old copy also promised something that does not happen: *"the
   * open-gig blast goes out for any date close enough to send"* is false
   * at a `venue_books` venue, where `process_open_gig_notifications`,
   * `process_radius_blast` and `fire_cancelled_gig_blast` are all gated
   * off (2026-11-21). The blast banner three hundred lines up already
   * branches on the same flag for the same reason.
   */
  async function _pubLoadRoster() {
    try {
      const res = await fetch(`/api/venues/${venueId}/preferred-artists`,
                              { credentials: 'include' });
      if (!res.ok) return [];
      const data = await res.json();
      return (Array.isArray(data) ? data : (data.preferred_artists || []))
        .filter(a => (a.status || 'approved') === 'approved')
        .map(a => ({ id: Number(a.artist_id || a.id),
                     name: String(a.name || a.artist_name || 'Artist'),
                     city: String(a.city || ''), state: String(a.state || '') }))
        .filter(a => a.id);
    } catch (e) {
      /* The publish must not be blocked by the ask's list. */
      return [];
    }
  }

  /* Resolves `{artist_ids}` on confirm, or null on cancel. */
  function _pubConfirm(count, venueBooks, roster) {
    return new Promise((resolve) => {
      const wrap = document.createElement('div');
      const p = document.createElement('p');
      p.style.cssText = 'margin:0 0 12px 0;line-height:1.55;';
      p.textContent = venueBooks
        ? 'They become visible to your artists straight away. Nothing is '
          + 'sent automatically \u2014 your venue picks its own line-up, so '
          + 'no open-gig blast goes out.'
        : 'They become visible to artists immediately and the open-gig '
          + 'blast goes out for any date close enough to send.';
      wrap.appendChild(p);

      const boxes = [];
      if (venueBooks) {
        const ask = document.createElement('p');
        ask.style.cssText = 'margin:0 0 8px 0;font-weight:600;';
        ask.textContent = roster.length
          ? 'Email these artists to ask for their availability:'
          : 'Nobody is on your artist list yet, so there is nobody to ask. '
            + 'Approve artists under My Artists and you can ask them from '
            + 'the Gig Line-Up tab.';
        wrap.appendChild(ask);
        if (roster.length) {
          const list = document.createElement('div');
          list.style.cssText = 'max-height:210px;overflow-y:auto;border:1px '
            + 'solid var(--border,rgba(255,255,255,0.12));border-radius:6px;'
            + 'padding:6px 8px;';
          roster.forEach((a) => {
            const row = document.createElement('label');
            row.style.cssText = 'display:flex;gap:8px;align-items:center;'
              + 'padding:4px 2px;font-size:0.8rem;cursor:pointer;';
            const cb = document.createElement('input');
            cb.type = 'checkbox';
            cb.checked = true;      /* all, which is the common answer */
            cb.value = String(a.id);
            boxes.push(cb);
            const nm = document.createElement('span');
            /* textContent: an artist name is user-entered text. */
            nm.textContent = a.name
              + (a.city ? ' \u00b7 ' + a.city + (a.state ? ', ' + a.state : '')
                        : '');
            row.appendChild(cb); row.appendChild(nm);
            list.appendChild(row);
          });
          wrap.appendChild(list);
          const note = document.createElement('p');
          note.style.cssText = 'margin:8px 0 0 0;font-size:0.72rem;'
            + 'color:var(--text-gray);line-height:1.5;';
          /* Same correction as the Line-Up panel's note (2026-12-04):
             the email lists the dates the VENUE chose, and the act
             answers with its availability -- it is not a per-act
             filtered list of nights it could play. */
          /* The last sentence is `gf-lineup-row.js`'s `askSkipTail`,
             shared with the Line-Up panel's own note. It was written out
             here, identical word for word, which is how the cooldown's
             number came to be a literal in a fourth file. Read through a
             `||` because this is CONCATENATION and the file above is
             deliberate about a stale module here: `' ' + undefined` puts
             the word in front of the venue, and this dialog is the one
             the Publish button opens. */
          const _tail = (window.gfLineupRow
                         && typeof window.gfLineupRow.askSkipTail === 'function')
            ? window.gfLineupRow.askSkipTail()
            : '';
          note.textContent = 'One email each to your preferred artists, '
            + 'listing these dates for them to mark their availability. '
            + 'Un-tick anyone you would rather not email.'
            + (_tail ? ' ' + _tail : '');
          wrap.appendChild(note);
        }
      }

      let settled = false;
      const done = (v) => { if (!settled) { settled = true; resolve(v); } };
      /* gf-modals is loaded on this page, but a Publish button that does
       * NOTHING is the worst failure available here -- the venue clicks,
       * no dialog appears, and the calendar stays unpublished with no
       * error. So fall back to the native confirm, which cannot be
       * missing, and ask everybody on the roster. */
      if (typeof window.showConfirm !== 'function') {
        const plain = p.textContent
          + (venueBooks && roster.length
             ? '\n\n' + roster.length + ' artist(s) will be emailed to ask '
               + 'for their availability.' : '');
        if (!window.confirm(`Publish ${count} gig${count === 1 ? '' : 's'}?`
                            + '\n\n' + plain)) return done(null);
        return done({ artist_ids: boxes.map(b => Number(b.value)) });
      }
      window.showConfirm(
        `Publish ${count} gig${count === 1 ? '' : 's'}?`, '',
        () => done({ artist_ids: boxes.filter(b => b.checked)
                                      .map(b => Number(b.value)) }),
        () => done(null),
        { content: wrap,
          confirmLabel: venueBooks && roster.length
            ? 'Publish & Ask' : 'Publish',
          size: 'md' });
    });
  }

  /* The ask itself, reusing the batch the Line-up tab already sends --
   * one email per artist listing its dates, the claim per (gig, artist)
   * so the 48-hour cooldown is the same one. Returns a sentence for the
   * success modal; never throws, because the publish has already succeeded and
   * telling the venue otherwise would be wrong. */
  async function _pubAskRoster(gigIds, artistIds) {
    try {
      const res = await fetch(`/api/venues/${venueId}/lineup/ask-dates`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ gig_ids: gigIds, artist_ids: artistIds })
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        return ' The dates are published, but the emails did not go out: '
               + String(body.detail || ('HTTP ' + res.status));
      }
      const n = Number(body.asked_count || 0);
      const cooling = (body.cooling || []).length;
      return ` ${n} artist${n === 1 ? '' : 's'} emailed for availability.`
             + (cooling ? ` ${cooling} asked too recently to ask again.` : '');
    } catch (e) {
      return ' The dates are published, but the emails did not go out: '
             + String(e.message || e);
    }
  }


  /* PUBLISH ALL GIGS, from either banner.
   *
   * Lifted out of `#venueDraftPublishBtn`'s handler on 2026-12-03, when
   * the owner asked for the same button on the Line-Up tab's new
   * unpublished-dates strip: *"in the banner we just added, let's add
   * the 'Publish All' button right justified, just like we have it on
   * the Calendar banner."* Two buttons, one sequence -- a second copy of
   * confirm/publish/ask/refresh is four places for the roster ask to
   * drift.
   *
   * `btn` is optional and only used for the disabled state, so a caller
   * that renders its own button passes its own node.
   *
   * Reads `venueGigsCache`, which is the calendar's own array: the
   * Line-Up board has a separate feed, and taking the ids from there
   * would let the two screens disagree about what "all" means. The
   * strip's COUNT comes from the board (so it matches its own cards) and
   * the publish takes the calendar's list, which is the complete one.
   */
  async function publishAllDrafts(btn) {
    const box = document.getElementById('venueDraftBanner');
    // Confirm, because this is what makes a year of dates solicit
    // artists -- and because `confirm()` does not exist inside an
    // artifact but this is an ordinary page, where it does.
    const drafts = (venueGigsCache || [])
      .filter(g => Number(g.is_draft) === 1);
    const ids = drafts.map(g => g.id);
    if (!ids.length) { if (box) box.hidden = true; return; }
    // The mode comes off the gig rows themselves (`venue_books_sql`
    // in `list_venue_gigs`), the same flag the blast banner above
    // already branches on -- no second fetch and no second rule.
    const _vbooks = (venueGigsCache || [])
      .some(g => Number(g.venue_books) === 1);
    const roster = _vbooks ? await _pubLoadRoster() : [];
    const picked = await _pubConfirm(ids.length, _vbooks, roster);
    if (!picked) return;                 // cancelled
    const _was = btn ? btn.textContent : '';
    if (btn) { btn.disabled = true; btn.textContent = 'Publishing...'; }
    try {
      // Explicit ids, not the "publish everything" form: the venue is
      // confirming the number it was just shown, and a draft created
      // in another tab meanwhile should not be swept in silently.
      const res = await fetch(`/api/venues/${venueId}/gigs/publish`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ gig_ids: ids })
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.detail || 'Could not publish.');
      invalidateGigs();
      await renderCalendar();
      /* The Line-Up board too -- its unpublished-dates strip reads a
         separate feed and would keep counting what was just
         published. Guarded for a stale cached copy of one file
         beside a fresh copy of another. */
      try {
        if (window.gfLineup
            && typeof window.gfLineup.load === 'function') {
          await window.gfLineup.load();
        }
      } catch (e) { /* the publish stands */ }
      // 2026-11-23, the owner: *"how do artists know this gig is now
      // wanting their availability?"* -- at a hand-booking venue
      // publishing is silent by design (every blast is gated off),
      // so the dates became visible and nobody was told. The ask
      // runs AFTER the publish, because `ask_dates` refuses a draft:
      // an artist cannot open an unpublished date, so the email
      // would link them to a gig that does not exist for anybody.
      let askNote = '';
      if (_vbooks && picked.artist_ids && picked.artist_ids.length) {
        askNote = await _pubAskRoster(ids, picked.artist_ids);
      }
      if (window.showSuccessModal) {
        window.showSuccessModal('Calendar Published',
          `${body.published || 0} gig(s) are now visible to artists.`
          + askNote);
      }
    } catch (e) {
      if (window.showErrorModal) window.showErrorModal(String(e.message || e));
      else showAlert(String(e.message || e));
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = _was; }
    }
  }
  window.gfPublishAllDrafts = publishAllDrafts;

  /* Everyone on this venue's preferred list still awaiting an answer
   * about this one night, from the server's own answer -- the WHOLE
   * list, not the askable subset.
   *
   * 2026-11-23, the owner: *"Show the non-matching acts, greyed and
   * unticked, with the reason... That way 'everyone is here' is
   * literally true."* So the filtering moved INTO the dialog, which is
   * also where it belongs: `_askableNow` is the rule, and this button
   * handing over a pre-filtered list was a second place that had to
   * agree with it.
   *
   * Returns [] on anything it cannot read, so a failed lookup leaves
   * this button publishing exactly as it did before the ask existed.
   */
  async function _awaitingForGig(gigId) {
    try {
      const res = await fetch(
        `/api/venues/${venueId}/gigs/${gigId}/availability`,
        { credentials: 'include' });
      if (!res.ok) return { venue_books: null, awaiting: [] };
      const d = await res.json();
      /* The MODE is returned, not swallowed. It used to answer `[]` for
         an artist-books venue, which the dialog then read as "nobody to
         ask" and captioned with the hand-booking note -- telling a
         venue that publishing emails nobody, immediately before the
         open-gig blast emailed everyone nearby. */
      if (d.venue_books === false) {
        return { venue_books: false, awaiting: [] };
      }
      return { venue_books: d.venue_books === true ? true : null,
               awaiting: d.awaiting || [] };
    } catch (e) {
      return { venue_books: null, awaiting: [] };
    }
  }

  /* PUBLISHING ONE NIGHT, FROM ANYWHERE (2026-11-20, extended 2026-12-03)
   *
   * Originally the gig modal's `#publishGigBtn` and nothing else -- the
   * owner's *"publish one gig at a time if they don't wanna publish the
   * entire gig string"*. On 2026-12-03 he asked for the same button on
   * three more surfaces: *"how about adding a 'Publish This Gig' button
   * on the DRAFT gigs listed here too. So, user can do it all here if
   * they want. Then, add the same button 'Publish This Gig' on the
   * banner at the top, right justified for each of the dates listed ...
   * Again, the user can do everything in all places so they don't have
   * to click around everywhere."*
   *
   * Four callers is why this is a function on `window` and not four
   * handlers. The sequence is confirm -> publish -> ask the roster ->
   * refresh, and each step has a decision in it that took a report to
   * get right:
   *
   *   - the CONFIRM comes first and a failure to show it ABORTS, because
   *     publishing is not undoable from here and the venue has confirmed
   *     nothing. `gfAskArtistsDialog` is the one dialog (2026-11-23,
   *     *"Make sure the 'Publish This Gig' button at the bottom of modal
   *     brings up the same confirmation modal"*), so four buttons cannot
   *     word the same consequences four ways.
   *   - the roster LOOKUP is a courtesy and must never kill the button,
   *     which published long before the ask existed. Two belts: its own
   *     try/catch and this one. A mutation run showed the whole handler
   *     rejecting -- no publish, no error, nothing -- when the inner one
   *     was removed.
   *   - the ASK runs AFTER the publish, because `ask_dates` refuses a
   *     draft and is right to: an artist cannot open an unpublished
   *     date, so the email would link them to a gig that does not exist
   *     for anybody.
   *   - `askIds` is declared OUTSIDE the `if`, because the success line
   *     reads it. A `let` inside threw a ReferenceError the outer catch
   *     swallowed into an error modal -- the publish succeeded and the
   *     venue was told it had failed.
   *
   * Returns `{published, cancelled, already, error}`. Never throws: a
   * caller's own button handling must not depend on catching.
   */
  async function publishOneGig(gigId) {
    const gid = parseInt(gigId, 10) || 0;
    if (!gid) return { published: false, cancelled: true };

    let askIds = [];
    let info = { venue_books: null, awaiting: [] };
    if (typeof window.gfAskArtistsDialog === 'function') {
      try {
        info = await _awaitingForGig(gid);
      } catch (e) {
        info = { venue_books: null, awaiting: [] };
      }
      let answer;
      try {
        /* No second argument: the dialog applies `_askableNow` itself,
           which hardcodes `draft: false` for the reason it documents --
           on a draft `askState` answers 'draft' for everybody, which is
           true of today and useless to a dialog whose first step is to
           publish. `is_draft: true` here is what the dialog's COPY
           reads, so it still says it is about to publish. */
        answer = await window.gfAskArtistsDialog(
          { id: gid, venue_id: venueId, is_draft: true,
            venue_books: info.venue_books,
            availability_awaiting: info.awaiting });
      } catch (e) {
        if (window.showErrorModal) {
          window.showErrorModal('Could not open the publish '
            + 'confirmation, so nothing was published. Try again.');
        }
        return { published: false, cancelled: true };
      }
      if (answer === null) return { published: false, cancelled: true };
      askIds = answer;
    }

    try {
      const res = await fetch(`/api/gigs/${gid}/publish`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include'
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.detail || 'Could not publish.');

      let askNote = '';
      if (askIds && askIds.length) {
        askNote = await _pubAskRoster([gid], askIds);
      }

      const modalEl = document.getElementById('gigModal');
      if (modalEl) modalEl.classList.add('hidden');
      invalidateGigs();
      await renderCalendar();
      /* And the Line-Up board, which is on this same page and draws the
         unpublished-dates strip off its own feed -- publishing from
         there and leaving the strip counting the night it just published
         is the stale-screen half of this. Guarded: the module is loaded
         here, but a stale cached copy of one file beside a fresh copy of
         another is exactly what the cache-buster convention exists for. */
      try {
        if (window.gfLineup && typeof window.gfLineup.load === 'function') {
          await window.gfLineup.load();
        }
      } catch (e) { /* the publish stands; the board repaints on its own */ }

      if (window.showSuccessModal) {
        /* "and book" is false at a hand-booking venue, where no artist
           books anything -- the venue picks. Taken from the SERVER's
           answer for this gig, not inferred from the calendar cache:
           an older test asked whether ANY cached gig was hand-booked,
           which is a venue-level fact read through an unrelated row, and
           it answered wrongly whenever the cache was empty or loading. */
        const _handBooked = info.venue_books === true;
        window.showSuccessModal('Gig Published',
          (body.already_published
            ? 'That gig was already published.'
            : (_handBooked
                ? 'Artists on your preferred list can see this date now.'
                : 'Artists can see and book this gig now.')) + askNote);
      }
      return { published: true, cancelled: false,
               already: !!body.already_published };
    } catch (e) {
      if (window.showErrorModal) window.showErrorModal(String(e.message || e));
      else showAlert(String(e.message || e));
      return { published: false, cancelled: false,
               error: String(e.message || e) };
    }
  }
  window.gfPublishOneGig = publishOneGig;

  (function _wirePublishOneGig() {
    const btn = document.getElementById('publishGigBtn');
    if (!btn || btn.dataset.wired) return;
    btn.dataset.wired = '1';
    btn.addEventListener('click', async () => {
      if (!selectedGig || !selectedGig.id) return;
      const _was = btn.textContent;
      btn.disabled = true;
      btn.textContent = 'Publishing...';
      try {
        await publishOneGig(selectedGig.id);
      } finally {
        btn.disabled = false;
        btn.textContent = _was;
      }
    });
  })();

  function invalidateGigs() {
    gigsCacheDirty = true;
  }
  // Exposed so external scripts (e.g. venue-hold-offers-banner.js)
  // can force a cache miss before calling window.refreshGigs.
  window.invalidateGigs = invalidateGigs;
  let venueData = null; // Store venue default values
  window.venueBlinkSettings = {}; // Blink settings per notification_key

  // Fetch venue data for defaults (enforces access control on backend)
  try {
    const res = await fetch(`/api/venues/${venueId}`, {
      credentials: "include"
    });
    if (!res.ok) {
      throw new Error(`Failed to fetch venue: ${res.status} ${res.statusText}`);
    }
    venueData = await res.json();
  } catch (e) {
    console.error("❌ v104: Failed to load venue data:", e);
  }

  // Fetch blink settings for calendar rendering
  try {
    const blinkRes = await fetch(`/api/venues/${venueId}/email-notifications`, { credentials: 'include' });
    if (blinkRes.ok) {
      const blinkData = await blinkRes.json();
      window.venueBlinkSettings = blinkData;
    } 
  } catch (e) {}

  // If the authenticated user doesn't have access to this venue,
  // short‑circuit the page and show a friendly message.
  if (!venueData) {
    document.body.innerHTML = `
      <div style="min-height:100vh;display:flex;align-items:center;justify-content:center;background:#020617;color:#e5e7eb;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
        <div style="max-width:460px;padding:32px 28px;border-radius:16px;background:rgba(15,23,42,0.95);box-shadow:0 20px 40px rgba(15,23,42,0.8);border:1px solid rgba(148,163,184,0.35);text-align:center;">
          <div style="font-size:0.85rem;font-weight:600;letter-spacing:0.18em;color:#38bdf8;margin-bottom:8px;">GIGSFILL</div>
          <h1 style="margin:0 0 12px;font-size:1.2rem;font-weight:600;color:#e5e7eb;">No Access to This Venue</h1>
          <p style="margin:0 0 20px;font-size:0.9rem;line-height:1.6;color:#9ca3af;">
            You’re logged in, but your account doesn’t have permission to manage this venue.
            If you think this is a mistake, ask the venue owner to invite you from the <strong>Users</strong> tab.
          </p>
          <button onclick="window.location.href='/app/user-profile.html';" style="display:inline-flex;align-items:center;justify-content:center;padding:8px 18px;border-radius:999px;border:1px solid rgba(56,189,248,0.6);background:linear-gradient(135deg,#0ea5e9,#22c55e);color:white;font-size:0.85rem;font-weight:600;cursor:pointer;">
            Go to My Dashboard
          </button>
        </div>
      </div>
    `;
    return;
  }

  // Phase 2 migration (May 2026): the original showAlert toggled visibility
  // on a static #alertModal element in the HTML and was the catch-all alert
  // for ~30 callers in this file (validation errors, booking-action results,
  // delete confirmations, etc.). Replaced with a thin delegation to
  // window.showAlert (gf-modals) so every alert across the page picks up the
  // unified look + auto-toned title coloring (Error/Failed/Denied → red,
  // Booked/Approved → green, plain "Alert" → neutral purple).
  // The static #alertModal markup in venue-create-gigs.html is now unused
  // and can be deleted in Phase 4 cleanup.
  function showAlert(message, title = "Alert") {
    window.showAlert(message, title);
  }

  async function api(url, options = {}) {
    const res = await fetch(url, {
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      ...options
    });
    if (!res.ok) {
      // Read FastAPI's {"detail": "..."} rather than throwing the raw body.
      // Every refusal from this file used to surface as the whole JSON
      // envelope, braces and all; the suspension gate (2026-11-18) made
      // that visible, since its message is a full sentence telling the
      // venue what to do next. See the api-globals.js helpers CLAUDE.md
      // points at — same contract, local copy.
      const body = await res.text();
      let msg = body;
      try {
        const j = JSON.parse(body);
        if (j && j.detail) msg = typeof j.detail === "string"
          ? j.detail : JSON.stringify(j.detail);
      } catch (_) {}
      throw new Error(msg || `Request failed (${res.status})`);
    }
    return res.json();
  }

  function formatTime12Hour(t) {
    if (!t || typeof t !== "string" || !t.includes(":")) {
      return "";
    }
  
    const parts = t.split(":");
    const h = parseInt(parts[0], 10);
    const m = parseInt(parts[1], 10);
  
    if (isNaN(h) || isNaN(m)) {
      return "";
    }
  
    const ampm = h >= 12 ? "PM" : "AM";
    const hour = ((h + 11) % 12) + 1;
  
    return `${hour}:${m.toString().padStart(2, "0")} ${ampm}`;
  }

  /* "Has this gig's start moment passed, and is the night still its
     own?" -- true on the gig's own date once the set time is reached,
     and ALSO on the morning after a gig that runs past midnight, for as
     long as it has not ended (2026-12-05).

     The old version required the date to be exactly today, which is the
     right question for 23 hours of every gig and the wrong one for the
     last few: a night booked 11pm-1am answered NO from midnight onwards,
     while `isGigEndPassed` also answered no, so for that hour the gig
     was neither under way nor over. Everything keyed on this -- the Gig
     In Progress title, the hidden Delete, the read-only lock, the
     calendar's black bubble -- stood down while the band was on stage.

     The widening is exactly one day wide and only for a gig that really
     wraps: a future date, a past date, and an overnight night that has
     finished all answer NO as before. `gfGigRunsOvernight` is the shared
     spelling of "wraps past midnight" (`timezone-utils.js`); behind a
     `typeof` guard it falls back to the old answer rather than throwing
     mid-render, which is why that file's `?v=` has to move with it. */
  function isGigStartedToday(gig) {
    if (!gig.date || !gig.start_time) return false;
    const now = new Date();
    const [y, mo, d] = gig.date.split('-').map(Number);
    const gigDay = new Date(y, mo - 1, d);
    gigDay.setHours(0, 0, 0, 0);
    const todayMid = new Date();
    todayMid.setHours(0, 0, 0, 0);
    /* Rounded, not divided: a DST boundary between the two midnights
       makes the gap 23 or 25 hours, and a bare division would read the
       day before as 1.04 days back. */
    const dayDiff = Math.round((todayMid - gigDay) / 86400000);
    if (dayDiff !== 0) {
      if (dayDiff !== 1) return false;
      if (typeof gfGigRunsOvernight !== 'function') return false;
      if (!gfGigRunsOvernight(gig)) return false;
      return !isGigEndPassed(gig);
    }
    const [h, min] = gig.start_time.split(':').map(Number);
    const startTime = new Date(y, mo - 1, d, h, min, 0);
    return now >= startTime;
  }

  function isSlotStartedToday(gig, slot) {
    // PROD BUG (May 10 2026): for overnight gigs (e.g. 11pm-1am +
    // 1am-3am), slot 2's start_time "01:00" was treated as same-day,
    // so at 10pm on the gig date the function returned "started=true"
    // for slot 2 — even though slot 2 is actually on the FOLLOWING
    // calendar day at 1am. Fix: if the slot's start_time is earlier
    // than the gig's overall start_time, the slot is one day later
    // (overnight wrap).
    if (!gig.date || !slot.start_time) return false;
    const now = new Date();
    const [y, mo, d] = gig.date.split('-').map(Number);
    const [h, min] = slot.start_time.split(':').map(Number);

    // Determine whether this slot crosses midnight relative to gig start
    let dayOffset = 0;
    if (gig.start_time) {
      const [gh, gm] = gig.start_time.split(':').map(Number);
      const slotMin = h * 60 + min;
      const gigMin  = gh * 60 + gm;
      if (slotMin < gigMin) dayOffset = 1;
    }

    const startTime = new Date(y, mo - 1, d + dayOffset, h, min, 0);
    // "today" means today OR tomorrow if the slot rolled past midnight.
    // We test "has now reached or passed the slot's start" — date-of-week
    // doesn't matter beyond that.
    return now >= startTime;
  }

  function isGigEndPassed(gig) {
    // Returns true if the gig's end time has already passed (gig is over).
    if (!gig.date) return false;
    const [y, mo, d] = gig.date.split('-').map(Number);
    const endTimeStr = gig.end_time || gig.start_time || '23:59';
    const [h, min] = endTimeStr.split(':').map(Number);
    // An end at or before the start lands on the NEXT day. One spelling,
    // shared with `isGigStartedToday` and the artist calendar's pair.
    const dayOffset = (typeof gfGigRunsOvernight === 'function'
                       && gfGigRunsOvernight(gig)) ? 1 : 0;
    const endDate = new Date(y, mo - 1, d + dayOffset, h, min, 0);
    return new Date() > endDate;
  }

  /* ──────────────────────────────────────────────────────────────────
     A GIG THAT HAS STARTED IS READ-ONLY, AND THE SCREEN HAS TO SAY SO.

     2026-12-05, the owner: *"Venue Page, 'Gig In Progress' modal, the
     buttons still work, we should either blacken them once the gig
     starts, or have a popup saying 'this gig has started, all
     functionality is turned off', or something..."*

     Three buttons were already dealt with one at a time -- Save Changes,
     Edit Gig and Cancel/Delete are each hidden by their own branch, and
     the server refuses an edit with 409 GIG_IN_PROGRESS behind them. What
     nothing covered was EVERYTHING ELSE the modal draws: the per-slot
     cancel, Rate Artist, the hold panel, the pulldowns. A button that
     looks live and does nothing is this codebase's most-reported shape of
     bug, and the half-fixed version is worse than either end -- the
     venue reads three missing buttons as "this is locked" and then finds
     one that still fires.

     SO IT IS A SWEEP AND NOT A FOURTH BRANCH. A per-button list is a list
     that the next button added to this modal is not on; the guard asks
     the opposite question, and the only names in it are the ones that
     deliberately STAY live.

     WHAT STAYS LIVE, and each for a reason:
       * Close, because it is the way out. A modal whose own dismiss is
         greyed is a trap.
       * Message Artist -- mid-set is exactly when a venue needs the act
         ("come to the office after this one"). Turning this off would
         take away the only channel at the only moment it matters.
       * Add Door Receipts -- it APPEARS because the slot started
         (`_slotHasStarted`), and it is how the night settles. Locking it
         would break door settlement on every door gig.
       * View Waitlist, a read-only list.
       * Update Notes, which posts to `/api/gigs/{id}/notes` and not to
         the gated PUT: the venue's own private note about a night in
         progress is the note most worth writing.

     NOT A `disabled` ATTRIBUTE. A disabled button fires no click, so it
     can explain nothing, and the owner asked for the sentence as well as
     the grey. `aria-disabled` + the `.gig-ip-off` class paint it off, and
     the capture-phase guard below says why when it is pressed -- which is
     both halves of *"blacken them ... or have a popup"*.

     AND IT CANNOT LATCH. CLAUDE.md's standing warning about this file is
     a capture-phase handler in it that `preventDefault`ed more than it
     meant to. So this one keeps NO state of its own: it re-reads
     `selectedGig`, which `openGigModal` assigns on every path before any
     branch, so opening another night clears the lock by construction and
     there is no flag to leave set. A missing or unreadable gig falls
     OPEN -- the server still refuses the edit, and a dead modal is worse
     than a button that 409s. */
  const _IP_LIVE_FNS = ['openMessageModal', '_openDoorSettleModal',
                        'openWaitlistModal', 'updateBookedGigNotes'];
  const _IP_LOCK_MSG = 'This gig has started, so changes to it are '
    + 'turned off while it is running. You can still message the '
    + 'artist, add door receipts, open the flyer and update your notes.';

  function _gigIsUnderway(gig) {
    try {
      return !!gig && isGigStartedToday(gig) && !isGigEndPassed(gig);
    } catch (_) { return false; }
  }

  /* Does this control stay live? Asked of the element, so a button
     rendered by some path this file has not met yet is locked by
     default and only an explicit keeper escapes. */
  function _ipStaysLive(el) {
    if (!el) return true;
    try {
      if (el.closest('[data-ip-keep="1"]')) return true;
      const oc = el.getAttribute('onclick') || '';
      for (let i = 0; i < _IP_LIVE_FNS.length; i++) {
        if (oc.indexOf(_IP_LIVE_FNS[i]) !== -1) return true;
      }
      /* The way out, by id and by word: `#cancelGig` is relabelled
         "Close" on every booked path, and the modals this file builds by
         hand carry an unnamed ×. */
      if (el.id === 'cancelGig' || el.id === 'closeGigModal') return true;
      const t = (el.textContent || '').trim().toLowerCase();
      if (t === 'close' || t === '×' || t === 'x') return true;
    } catch (_) { return true; }
    return false;
  }

  function _paintGigModalLocks() {
    const modal = document.getElementById('gigModal');
    if (!modal) return;
    const off = _gigIsUnderway(selectedGig);
    let nodes;
    try {
      nodes = modal.querySelectorAll('button, a[onclick]');
    } catch (_) { return; }
    nodes.forEach(function (el) {
      /* Cleared as well as set: the same `#gigModal` element is reused
         for every night, and a leftover grey button on the next gig
         would be the inverse of the bug being fixed. */
      if (!off || _ipStaysLive(el)) {
        el.classList.remove('gig-ip-off');
        el.removeAttribute('aria-disabled');
        if (el.getAttribute('title') === _IP_LOCK_MSG) {
          el.removeAttribute('title');
        }
        return;
      }
      el.classList.add('gig-ip-off');
      el.setAttribute('aria-disabled', 'true');
      if (!el.getAttribute('title')) el.setAttribute('title', _IP_LOCK_MSG);
    });
  }

  let _ipGuardArmed = false;
  function _armGigModalInProgressGuard() {
    const modal = document.getElementById('gigModal');
    if (!modal || _ipGuardArmed) return;
    _ipGuardArmed = true;
    modal.addEventListener('click', function (e) {
      /* The state is read HERE, at click time, from the gig the modal is
         currently showing -- never captured when the guard was armed. */
      if (!_gigIsUnderway(selectedGig)) return;
      let hit = null;
      try { hit = e.target.closest('button, a[onclick]'); } catch (_) { return; }
      if (!hit || !modal.contains(hit) || _ipStaysLive(hit)) return;
      e.preventDefault();
      e.stopPropagation();
      if (typeof showAlert === 'function') {
        showAlert(_IP_LOCK_MSG, 'Gig In Progress');
      }
    }, true);
  }

  /* Called by every path that renders this modal for a booked or open
     night. Safe to call for a gig that has NOT started -- it clears. The
     deferred second paint is for the panels that finish rendering after
     their own fetches (the hold panel, the Rate Artist eligibility
     pass); the click guard needs no such help, since it asks at the
     moment of the press. */
  function _lockGigModalIfUnderway() {
    _armGigModalInProgressGuard();
    _paintGigModalLocks();
    setTimeout(_paintGigModalLocks, 0);
    setTimeout(_paintGigModalLocks, 400);
  }
  window._gfLockGigModalIfUnderway = _lockGigModalIfUnderway;
  window._gfGigIsUnderway = _gigIsUnderway;

  // Jul 2026: door-receipt settlement cutoff. Payout scheduler fires txns at
  // gig_date + 1 day at 5 PM in the venue's local timezone (see routes/gigs.py
  // payout_date computation). Once the txn moves past 'scheduled', backend at
  // door_settle.py:88 rejects any further settle attempts. Hide the "Add Door
  // Receipts" button once we cross that wall time so the UX matches the guard —
  // no clickable button that would 400 on save.
  function isPastDoorSettleCutoff(gig) {
    if (!gig || !gig.date) return false;
    const [y, mo, d] = gig.date.split('-').map(Number);
    // Cutoff: day after gig at 5:00 PM browser-local. Venue users are typically
    // in the venue's timezone, so this aligns with the venue-local 5 PM the
    // payout scheduler uses.
    const cutoff = new Date(y, mo - 1, d + 1, 17, 0, 0);
    return new Date() > cutoff;
  }


  function getMonthDays(year, month) {
    const days = [];
    
    // Get first day of month
    const firstDay = new Date(year, month, 1);
    const firstDayOfWeek = firstDay.getDay(); // 0 = Sunday
    
    // Add days from previous month to fill the week
    for (let i = firstDayOfWeek - 1; i >= 0; i--) {
      const d = new Date(year, month, 0 - i); // 0 = last day of previous month
      days.push(d);
    }
    
    // Add all days of current month
    const d = new Date(year, month, 1);
    while (d.getMonth() === month) {
      days.push(new Date(d));
      d.setDate(d.getDate() + 1);
    }
    
    // Add days from next month to complete the last week
    const lastDay = days[days.length - 1];
    const lastDayOfWeek = lastDay.getDay();
    if (lastDayOfWeek < 6) { // If not Saturday
      for (let i = 1; i <= 6 - lastDayOfWeek; i++) {
        const d = new Date(year, month + 1, i);
        days.push(d);
      }
    }
    
    return days;
  }

  // ── Blink style helper ─────────────────────────────────────────────────────
  /* Is this slot pencilled in, and what should its bubble say?
   *
   * 2026-11-21, the owner: *"venue calendar, when user picks artist, the gig
   * bubble should change color and show the artist name instead of Open"*.
   *
   * `st` is the states the caller has already computed, passed in rather
   * than recomputed so this cannot disagree with the class ternary beside
   * it. Pure, named and top-level so `tests/js/venue_picked_bubble_dom.js`
   * can slice it -- the render loop it came out of is 300 lines inside the
   * page's IIFE and cannot be reached any other way.
   *
   * DRAFT wins over a pick: an unpublished night is the louder fact, and a
   * draft can legitimately carry picks (`vl.pick` allows one on purpose).
   * `booked` wins too -- a booked slot cannot also be pencilled in, and if
   * both are somehow true the booking is the one with a contract behind it.
   */
  function slotPickState(g, slot, st) {
    st = st || {};
    const isDraft = !!Number((g || {}).is_draft);
    const _live = !isDraft
      && (g || {}).status !== 'cancelled'
      && !st.booked && !st.started && !st.parentPending && !st.pendingApproval;
    /* An offer that is OUT on this slot (2026-11-24). It outranks the
       pick, and is the same row one step further on: `finalize` moves the
       picked row to `source='hold'`, so `picked_artist_name` goes NULL at
       the moment the offer is sent and the slot fell back to OPEN, green
       -- the owner: *"the gig bubble also shows Green and OPEN and should
       show artist offered and something to differentiate from the rest"*.
       Below booked for the same reason the pick is: a booking has a
       contract behind it. */
    const offered = _live && !!(slot || {}).offered_artist_name;
    const picked = _live && !offered && !!(slot || {}).picked_artist_name;
    const label = isDraft
      ? 'DRAFT'
      : ((slot || {}).artist_name
         || (offered ? slot.offered_artist_name : '')
         || (picked ? slot.picked_artist_name : '')
         || 'OPEN');
    return { picked: picked, offered: offered, label: label };
  }

  /* Should the AM/PM / overnight correction be offered, and what for?
   *
   * Pure, named and top-level for the same reason `slotPickState` above
   * is: the caller lives inside `addSlotRow`, 300 lines into the page's
   * IIFE, and cannot be reached from a test any other way. `addSlotRow`
   * builds the rows for the CREATE form and for the edit modal alike
   * (one call site each), so one decision covers both -- which is what
   * the owner asked for on 2026-11-23: *"make it same functionality as
   * we already have."*
   *
   * Returns `{suggested, hint}` or null. Null means leave it alone: the
   * end time is already after the start, or the only correction on offer
   * would be worse than what was typed.
   */
  /* 12-hour display for a canonical HH:MM. Module scope beside
   * `timeCorrection` because `validateSlots` needs it too, and the
   * existing `_fmt12` lives inside `addSlotRow`'s closure. */
  function _fmt12Global(hhmm) {
    if (!hhmm) return '';
    const [h, m] = String(hhmm).split(':').map(Number);
    if (!Number.isFinite(h) || !Number.isFinite(m)) return String(hhmm);
    const ampm = h >= 12 ? 'PM' : 'AM';
    return `${h % 12 || 12}:${String(m).padStart(2, '0')} ${ampm}`;
  }

  function timeCorrection(s, e) {
    const _add = (hhmm, hrs) => {
      const [h, m] = String(hhmm).split(':').map(Number);
      const total = ((h + hrs) % 24 + 24) % 24;
      return `${String(total).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
    };
    if (!s || !e || e === s) return null;
    const [sh, sm] = String(s).split(':').map(Number);
    const [eh, em] = String(e).split(':').map(Number);
    if ([sh, sm, eh, em].some(n => !Number.isFinite(n))) return null;
    const startMins = sh * 60 + sm;
    const endMins = eh * 60 + em;
    /* After the start, or exactly on it -- `validateSlots` owns that one. */
    if (endMins >= startMins) return null;

    let suggested, hint;
    if (eh < 12) {
      /* end=11:00 (AM), start=19:00 -> suggest 23:00 (11pm). */
      suggested = _add(e, 12);
      hint = 'Looks like you meant PM \u2014 end time is before start.';
    } else {
      /* end=12:00 (12pm), start=21:00 -> suggest 00:00 (12am overnight). */
      suggested = _add(e, -12);
      hint = 'Looks like an overnight gig \u2014 end time is before start.';
    }

    /* Only offer it when the suggestion yields a plausible set length.
     *
     * 2026-11-23, the owner: *"i chose 9pm to 12pm, clicking save did not
     * auto correct to 12am, like we have in create gig."* It did not in
     * either flow. The gate subtracted same-day, and an overnight
     * suggestion is ALWAYS before the start by construction -- 9 PM to
     * 12 AM reads as 00:00 - 21:00 = -1260 minutes, which fails `< 30`
     * every time. So the overnight branch above had never once fired,
     * while the AM-typo branch worked; hence "create does it, edit does
     * not" when the two are the same code. Wrap across midnight and both
     * branches can offer.
     */
    const [_sh, _sm] = suggested.split(':').map(Number);
    let delta = (_sh * 60 + _sm) - startMins;
    if (delta <= 0) delta += 24 * 60;
    if (delta < 30 || delta > 8 * 60) return null;
    return { suggested: suggested, hint: hint };
  }
  window.gfTimeCorrection = timeCorrection;

  // Returns inline CSS string for a blinking gig bubble, or null if no blink.
  // Uses per-venue blink settings keyed by last_notification_key.
  // Only notification keys with blink_enabled=true produce a blink effect.
  function getBlinkStyle(g) {
    // Returns a hex color if this gig should blink, null if not.
    // Rules:
    //   - cancelled_blast / radius_blast: ONLY blink when the blast has already fired
    //     (g.is_blast_open is set). Never blink these by date proximity alone —
    //     they are post-cancellation events, not advance notices.
    //   - open_gig_* keys: blink based on how close the gig date is to today,
    //     within the window the venue configured, if blink_enabled is on.
    const bs = window.venueBlinkSettings || {};
    const _defaultColors = {
      'open_gig_4w': '#10b981', 'open_gig_2w': '#10b981',
      'open_gig_1w': '#f59e0b', 'open_gig_36h': '#f59e0b',
      'cancelled_blast': '#f59e0b', 'radius_blast': '#f59e0b',
    };

    // Blast fired — check the specific blast notification key first,
    // then fall through to proximity-based open_gig_* check below
    if (g.is_blast_open) {
      const blastKey = g.last_notification_key;
      if (blastKey) {
        const s = bs[blastKey];
        if (s && s.blink_enabled) {
          return s.blink_color || _defaultColors[blastKey] || '#f59e0b';
        }
        // Blast key found but blink not enabled — no blink for blast reason,
        // but fall through to check proximity-based open_gig_* blink below
      }
      // No blast key or blink not enabled for blast — fall through to proximity check
    }

    // Open gig notifications — blink by date-window proximity only
    if (!g.date) return null;
    const gigDate = new Date(g.date + 'T00:00:00');
    const now = new Date();
    now.setHours(0, 0, 0, 0);
    const daysUntil = Math.round((gigDate - now) / 86400000);
    if (daysUntil < 0) return null; // past gig

    function toDays(val, unit) {
      if (unit === 'hours') return val / 24;
      if (unit === 'days')  return val;
      return val * 7; // weeks
    }

    // Only open_gig keys — cancelled/radius blast never appear here
    const urgencyOrder = ['open_gig_36h', 'open_gig_1w', 'open_gig_2w', 'open_gig_4w'];
    for (const key of urgencyOrder) {
      const s = bs[key];
      // blink_enabled is independent of email enabled — venue can blink without sending emails
      if (!s || !s.blink_enabled) continue;
      const windowDays = toDays(s.time_value || 1, s.time_unit || 'weeks');
      if (daysUntil <= windowDays) {
        return s.blink_color || _defaultColors[key] || '#f59e0b';
      }
    }

    return null; // not within any blink-enabled window
  }

  // Returns a descriptive hover title explaining WHY this gig bubble is blinking
  function getBlinkTitle(g, blinkColor) {
    const bs = window.venueBlinkSettings || {};
    const _dc = {'open_gig_4w':'#10b981','open_gig_2w':'#10b981','open_gig_1w':'#f59e0b','open_gig_36h':'#f59e0b'};
    const isAmber = blinkColor && blinkColor !== '#10b981';

    // Actual radius blast fired
    if (g.is_blast_open) {
      const key = g.last_notification_key || 'radius_blast';
      if (key === 'radius_blast') {
        const miles = (bs.radius_blast && bs.radius_blast.time_value)
          ? `${bs.radius_blast.time_value} ${bs.radius_blast.time_unit} before`
          : 'near start time';
        const radius = (bs.radius_blast && bs.radius_blast.blast_all_radius) || 20;
        return `⚡ Radius blast sent — all artists within ${radius} miles were notified (${miles})`;
      }
      if (key === 'cancelled_blast') {
        const radius = (bs.cancelled_blast && bs.cancelled_blast.blast_all_radius) || 20;
        const blastAll = bs.cancelled_blast && bs.cancelled_blast.blast_all_enabled;
        return blastAll
          ? `⚡ Cancellation blast sent — all Preferred Artists + artists within ${radius} miles notified`
          : '⚡ Cancellation blast sent — all Preferred Artists notified';
      }
    }

    // Open gig notification window — determine which window we're in
    if (!g.date) return '⏰ Notification window active';
    const gigDate = new Date(g.date + 'T00:00:00');
    const now = new Date(); now.setHours(0,0,0,0);
    const daysUntil = Math.round((gigDate - now) / 86400000);

    function toDays(val, unit) {
      if (unit === 'hours') return val / 24;
      if (unit === 'days') return val;
      return val * 7;
    }

    // Check which window this gig falls in (most urgent first)
    for (const key of ['open_gig_36h', 'open_gig_1w', 'open_gig_2w', 'open_gig_4w']) {
      const s = bs[key];
      if (!s || !s.enabled) continue;
      const windowDays = toDays(s.time_value || 1, s.time_unit || 'weeks');
      if (daysUntil <= windowDays) {
        const when = s.time_unit === 'hours'
          ? `${s.time_value}hr`
          : s.time_unit === 'days'
            ? `${s.time_value} day${s.time_value > 1 ? 's' : ''}`
            : `${s.time_value} week${s.time_value > 1 ? 's' : ''}`;
        if (isAmber) {
          const blastAll = s.blast_all_enabled;
          const radius = s.blast_all_radius || 20;
          return blastAll
            ? `⚡ ${when}-out email sent — Preferred Artists + all artists within ${radius} miles notified`
            : `📢 ${when}-out email sent — all Preferred Artists notified`;
        } else {
          // Green blink — within window but no email sent yet (or blink_enabled=true on a green key)
          return `🟢 Gig is open and coming up. Check Email Center to blast this gig to artists.`;
        }
      }
    }

    return '⏰ Notification window active';
  }

async function renderCalendar() {
    // Exposed so external scripts (e.g. venue-hold-offers-banner.js)
    // can request a calendar refresh after a hold-related action like
    // Open-to-All or Cancel Gig.
    window.refreshGigs = renderCalendar;
    calendarEl.innerHTML = "";

    const year = currentDate.getFullYear();
    const month = currentDate.getMonth();

    monthLabel.textContent =
      currentDate.toLocaleString("default", { month: "long", year: "numeric" });

    // Re-fetch blink settings so Email Center changes take effect immediately
    try {
      const _br = await fetch(`/api/venues/${venueId}/email-notifications`, { credentials: 'include' });
      if (_br.ok) window.venueBlinkSettings = await _br.json();
    } catch(e) {}

    if (gigsCacheDirty) await refreshGigs();
    const gigs = venueGigsCache || [];
    // Banner before the grid: it is the one thing on this page that can
    // mean "none of what you are about to look at is live".
    try { _renderDraftBanner(gigs); } catch (e) { console.error('draft banner', e); }
    /* OPEN GIGS, the fourth summary button's panel (2026-12-04). Handed
       the calendar's own array rather than fetching its own: a
       self-fetching panel would be a second opinion about what is on
       this calendar, and the two would disagree the moment either
       filter moved. Guarded and wrapped like the line above -- a stale
       cached page has no such script, and the calendar must still
       render. */
    try {
      if (window.GfVenueOpenGigs
          && typeof window.GfVenueOpenGigs.render === 'function') {
        window.GfVenueOpenGigs.render(gigs);
      }
    } catch (e) { console.error('open gigs panel', e); }
    const days = getMonthDays(year, month);
    
    // v93: Get today's date for comparison
    const today = new Date();
    today.setHours(0, 0, 0, 0);

    for (let _dayIdx = 0; _dayIdx < days.length; _dayIdx++) {
      const day = days[_dayIdx];
      const iso = `${day.getFullYear()}-${String(day.getMonth()+1).padStart(2,'0')}-${String(day.getDate()).padStart(2,'0')}`;
      const cell = document.createElement("div");
      cell.className = "day";
      
      // Check if day is in current month
      const isCurrentMonth = day.getMonth() === month;
      if (!isCurrentMonth) {
        cell.classList.add("other-month");
      }
      
      // v93: Check if this date is in the past
      const dayDate = new Date(day);
      dayDate.setHours(0, 0, 0, 0);
      const isPast = dayDate < today;
      
      if (isPast) {
        cell.classList.add("past-date");
      }
      
      if (dayDate.getTime() === today.getTime()) {
        cell.classList.add("today");
      }
      
      // Outlook-style month boundary label — prefix "Aug" (etc.) on:
      //   • the 1st of every visible month (target + spillover), AND
      //   • the very first cell in the grid so admin knows what month
      //     the top-left spillover belongs to (e.g. "Jul 26" when
      //     viewing August — otherwise it'd read "26" ambiguously).
      const dayNumber = document.createElement("div");
      dayNumber.className = "day-number";
      const _isFirstCell = _dayIdx === 0;
      if (day.getDate() === 1 || _isFirstCell) {
        const monAbbr = day.toLocaleString("default", { month: "short" });
        dayNumber.textContent = monAbbr + " " + day.getDate();
        dayNumber.classList.add("month-boundary");
      } else {
        dayNumber.textContent = day.getDate();
      }
      cell.appendChild(dayNumber);

      // Get and SORT gigs for this day by start_time (earliest to latest)
      const dayGigs = gigs.filter(g => g.date === iso).sort((a, b) => {
        return a.start_time.localeCompare(b.start_time);
      });

      if (dayGigs.length > 0) {
        // Create scrollable container for gigs
        const gigsContainer = document.createElement("div");
        gigsContainer.className = "gigs-container";
        
        dayGigs.forEach(g => {
          const icons = { 'Live Band': '🎸', 'DJ': '🎧', 'Comedian': '🎤', 'Trivia Host': '🧠', 'Open Mic MC':'🎙️', 'Karaoke MC':'🎶' };
          const icon = icons[g.artist_type] || '🎵';
          
          if (g.slots && g.slots.length > 0) {
            // Multi-slot: show each slot sorted by start_time, earliest first
            const sortedDaySlots = [...g.slots].sort((a, b) => (a.start_time || '').localeCompare(b.start_time || ''));
            sortedDaySlots.forEach(slot => {
              const slotIcon = icons[slot.artist_type || g.artist_type] || '🎵';
              const slotDiv = document.createElement("div");
              const slotBooked = slot.status === 'booked';
              const slotPendingApproval = slot.status === 'pending_venue_approval';
              // Both pending_contract (artist hasn't signed yet) AND
              // awaiting_venue_contract (artist signed, venue needs to
              // countersign) should paint the slot as pending-contract-venue
              // — that's the urgent red-blink state telling the venue
              // they have action to take. Jun 2026 user report: a
              // Hold-accept that flows through the digital contract
              // signing modal lands the slot in awaiting_venue_contract;
              // the prior check (only `pending_contract`) let that slot
              // render green/open which masked the action item.
              const parentPending = slot.status === 'pending_contract' || slot.status === 'awaiting_venue_contract';
              const slotStarted = !parentPending && !slotPendingApproval && isSlotStartedToday(g, slot);
              const _slotHasWaitlist = g.status !== 'cancelled' && !slotBooked && !slotStarted && !parentPending && !slotPendingApproval && !!g.has_active_waitlist && !isPast && !isGigEndPassed(g);
              // 2026-11-20: a draft is `status='open'`, so without this it
              // painted green and said "artists can book it" -- false, and
              // the sentence a venue would believe. After `cancelled` and
              // before everything else: nothing can engage an unpublished
              // gig (`block_if_draft` gates all four artist doors), so a
              // draft in a booked/pending state would be a bug, and
              // painting it draft would hide that bug.
              const _slotIsDraft = !!Number(g.is_draft);
              /* 2026-11-21, the owner: *"venue calendar, when user picks
                 artist, the gig bubble should change color and show the
                 artist name instead of Open"*.
                 A pick is silent to the ARTIST -- that is Phase 1's rule and
                 it stands -- but it was invisible to the VENUE that made it
                 too: the only place it showed was inside the gig's own
                 modal, so a venue scanning the month could not see which
                 nights it had already decided.
                 After `booked` and before the blast/open states: a booked
                 slot cannot also be pencilled in, and a pick is a firmer
                 answer than "nobody has answered yet". DRAFT still wins,
                 because an unpublished night is the louder fact and a draft
                 can legitimately carry picks (`vl.pick` allows one). */
              const _pickState = slotPickState(g, slot, {
                booked: slotBooked, started: slotStarted,
                parentPending: parentPending,
                pendingApproval: slotPendingApproval,
              });
              const _slotPicked = _pickState.picked;
              const _slotOffered = _pickState.offered;
              const slotCls = g.status === 'cancelled' ? 'cancelled' : _slotIsDraft ? 'draft' : slotPendingApproval ? 'pending-venue-approval' : parentPending ? 'pending-contract-venue' : (slotStarted ? 'started' : slotBooked ? 'booked' : (_slotOffered ? 'offer-out' : (_slotPicked ? 'picked' : (_slotHasWaitlist ? 'waitlist-pending' : (!isPast && window.getBlinkStyle && window.getBlinkStyle(g) ? 'blast-open' : 'open')))));
              slotDiv.className = `gig ${slotCls}`;
              if (slotCls === 'draft') slotDiv.title = '\u270F\uFE0F DRAFT — not published. Artists cannot see this gig and cannot book it. Use Publish when the calendar is ready.';
              // Set base hover titles for non-blast states
              if (slotCls === 'booked') {
                slotDiv.title = slot.artist_name ? `🎤 Booked: ${slot.artist_name}` : '🎤 This slot is booked';
              } else if (slotCls === 'picked') {
                /* Says what it is AND what it is not. A venue seeing a name
                   on the calendar would otherwise reasonably read it as
                   booked, and nobody has been told anything yet. */
                slotDiv.title = `\u270F\uFE0F Pencilled in: ${slot.picked_artist_name}`
                  + ' \u2014 not confirmed. Nothing has been sent to them yet;'
                  + ' use Finalize on the Gig Line-Up tab to send the offer.';
                /* THE PULSE IS SET INLINE, like every pulse on this page
                   that has never been reported as broken.

                   2026-12-02, the owner, twice: *"gig bubble that user
                   has picked an artist is not blinking"*. The first fix
                   was real -- the stylesheet rule carried
                   `box-shadow: !important`, which outranks an animation,
                   so the keyframes were being discarded. It was still
                   not enough, and every link was then verified by hand:
                   `list_venue_gigs` really returns
                   `picked_artist_name` (run against a snapshot of the
                   live database), `slotPickState` really answers
                   `picked`, the bubble really is `.calendar .gig.picked`
                   with no inline override, and nginx really serves the
                   new rule and keyframes to the public host with
                   `no-cache`. All of it checked out, which means the
                   fault is in something a shell cannot see.

                   So this stops depending on it. The two pulses that
                   work here -- the waitlist bubble and the pending
                   contract -- both assign their animation through
                   `style.cssText`, and an inline `!important` outranks
                   every stylesheet rule including the page's global
                   `prefers-reduced-motion` reset. The stylesheet rule
                   stays as the resting colour and for anything else that
                   draws this class.

                   `animationPlayState` on hover, not `animation: none`:
                   clearing the animation outright would drop the inline
                   background with it on some engines, and pausing is
                   what the neighbouring bubbles already do. */
                slotDiv.style.cssText =
                  'background: linear-gradient(135deg, #8b5cf6, #6d28d9)'
                  + ' !important; color: #fff !important;'
                  + ' animation: gig-picked-pulse-venue 1.1s ease-in-out'
                  + ' infinite !important; cursor: pointer;'
                  + ' padding: 2px 6px; border-radius: 6px;'
                  + ' margin-bottom: 2px; font-size: 0.82rem;'
                  + ' white-space: nowrap; overflow: hidden;'
                  + ' text-overflow: ellipsis;';
                slotDiv.onmouseenter = function () {
                  this.style.animationPlayState = 'paused';
                };
                slotDiv.onmouseleave = function () {
                  this.style.animationPlayState = 'running';
                };
              } else if (slotCls === 'open') {
                /* Mode-dependent, from `gf-lineup-row.openTitle` -- at a
                   hand-booking venue "artists can book it" is a promise
                   `block_direct_booking` refuses (2026-12-04). Guarded,
                   with the old sentence as the fallback arm, because a
                   stale copy of that file would otherwise leave the
                   bubble with no hover text at all; the `?v=` is bumped
                   on both pages that load it. */
                slotDiv.title = (window.gfLineupRow
                                 && window.gfLineupRow.openTitle)
                  ? window.gfLineupRow.openTitle(g.venue_books, true)
                  : '🟢 This slot is Open — artists can book it';
              } else if (slotCls === 'started') {
                slotDiv.title = '⏱️ This slot has already started';
              } else if (slotCls === 'pending-venue-approval') {
                slotDiv.title = `🔴 ${slot.artist_name || 'An artist'} wants to book — click to Approve or Deny!`;
              }
              if (parentPending) {
                const cs = g.contract_status || '';
                slotDiv.title = (cs === 'artist_signed') ? 'Countersign Contract!' : 'Waiting on Artist to Upload Contract...';
                slotDiv.style.cssText = 'background: linear-gradient(135deg, #ef4444, #dc2626); animation: gig-force-pulse 1.8s ease-in-out infinite; color: white; cursor: pointer; padding: 2px 6px; border-radius: 6px; margin-bottom: 2px; font-size: 0.82rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;';
                slotDiv.onmouseenter = function() { this.style.animation='none'; this.style.opacity='1'; };
                slotDiv.onmouseleave = function() { this.style.animation='gig-force-pulse 1.8s ease-in-out infinite'; };
              } else if (slotCls === 'cancelled') {
                slotDiv.title = '🚫 This gig was cancelled — click to view details';
              } else if (_slotOffered) {
                /* CYAN, and the reason is the owner's word
                   "differentiate": violet is already `picked`, and an
                   offer that is OUT is a different fact from a pick --
                   the act has been told, the clock is running, and the
                   venue can no longer change its mind silently. Not red
                   either: nothing is wrong and nothing is owed by the
                   venue. No pulse, because it is not an action item. */
                slotDiv.title = '\u2709\uFE0F Offer out to ' + slot.offered_artist_name
                  + ' \u2014 waiting on their answer. Accepting books them '
                  + 'into this slot, and nobody else can take it meanwhile. '
                  + 'Click to see the time left, or to take it back.';
                slotDiv.style.cssText = 'background: linear-gradient(135deg, #06b6d4, #0e7490) !important; color: #fff !important; cursor: pointer; padding: 2px 6px; border-radius: 6px; margin-bottom: 2px; font-size: 0.82rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;';
              } else if (_slotHasWaitlist) {
                slotDiv.title = '🔴 Waitlist active — contacting artists sequentially. Click to view.';
                slotDiv.style.cssText = 'background: linear-gradient(135deg, #ef4444, #dc2626) !important; animation: gig-blast-pulse-venue 1.2s ease-in-out infinite !important; color: #fff !important; cursor: pointer; padding: 2px 6px; border-radius: 6px; margin-bottom: 2px; font-size: 0.82rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;';
                slotDiv.onmouseenter = function() { this.style.animationPlayState='paused'; };
                slotDiv.onmouseleave = function() { this.style.animationPlayState='running'; };
              } else if (!slotBooked && !slotStarted && !isGigEndPassed(g) && !isPast) {
                const _blinkColor = (window.getBlinkStyle || function(){return null;})(g);
                if (_blinkColor) {
                  slotDiv.title = getBlinkTitle(g, _blinkColor);
                  slotDiv.style.setProperty('--blink-bg', _blinkColor);
                  slotDiv.style.setProperty('--blink-bg-end', _blinkColor === '#10b981' ? '#059669' : _blinkColor === '#f59e0b' ? '#d97706' : _blinkColor);
                  slotDiv.onmouseenter = function() { this.style.animationPlayState='paused'; };
                  slotDiv.onmouseleave = function() { this.style.animationPlayState='running'; };
                }
              }
              const slotTime = formatTime12Hour(slot.start_time);
              // 2026-11-20, the owner: *"venue calendar, gig bubbles for
              // draft, you were gonna replace Open with DRAFT"*.
              //
              // I only did it on the single-gig branch, and EVERY gig in
              // this database is `is_multi_slot=1` -- so in practice the
              // label the owner sees is this one, and it still said OPEN.
              // The same two-copies-of-one-expression trap that the
              // `slotCls`/`gigCls` ternaries carry, and the reason the
              // awaiting_venue_contract state stayed green for a month.
              const slotArtist = _pickState.label;
              // No icon on a draft: the dashed pale bubble and the word
              // are the cue, and an icon here reads as a status the gig
              // does not have yet.
              /* A pencil for a pick: the act's own type icon would read
                 as "this act is playing here", which is the one thing not
                 yet true. */
              /* An envelope for an offer that is out, as the pencil
                 marks a pick: the act's own type icon would read as
                 "this act is playing here", which is the one thing not
                 yet true of either. */
              slotDiv.textContent = _slotIsDraft
                ? `${slotTime} · ${slotArtist}`
                : `${_slotOffered ? '\u2709\uFE0F' : _slotPicked ? '\u270F\uFE0F' : slotIcon} ${slotTime} · ${slotArtist}`;
              slotDiv.onclick = (e) => {
                e.stopPropagation();
                if (slotPendingApproval) {
                  // Pass a synthetic gig object so openGigModal shows the approval UI
                  openGigModal({ ...g, status: 'pending_venue_approval', artist_id: slot.artist_id, artist_name: slot.artist_name, _pendingSlot: slot });
                  return;
                }
                openGigModal(g);
              };
              if (typeof window.attachGigHoverCard === 'function') {
                // Per-slot bubble hover: each bubble should reflect ONLY
                // its own slot's artist + time, not the gig umbrella
                // (e.g. slot 1 bubble was showing "7-11pm · Fifty Proof,
                // Fridays Past" because g.slots = both slots and
                // g.end_time = gig umbrella). Trim the slot list to just
                // this slot and override start/end times so the hover
                // card renders this slot in isolation.
                //
                // Trimming slots to [slot] (length=1) automatically routes
                // the hover card through its single-slot branch post-Jul-2026
                // (branch gate is now slots.length > 1, not is_multi_slot).
                // That branch puts the artist name back in the header as a
                // chip — the multi-slot branch drops chips since names live
                // in the per-slot breakdown which only shows for 2+ slots.
                window.attachGigHoverCard(slotDiv, {
                  ...g,
                  slots: [slot],
                  artist_name: slot.artist_name,
                  artist_id: slot.artist_id,
                  start_time: slot.start_time,
                  end_time: slot.end_time,
                  status: slot.status,
                });
              }
              gigsContainer.appendChild(slotDiv);
            });
          } else {
            // Single gig: icon + start time + artist or OPEN
            const div = document.createElement("div");
            const isStarted = (g.status === "open" || g.status === "booked") && isGigStartedToday(g);
            const isPendingContract = g.status === "pending_contract" || g.status === "awaiting_venue_contract"
              || (g.status === "open" && (g.slots || []).some(s => s.status === 'pending_contract' || s.status === 'awaiting_venue_contract'));
            const isPendingApproval = g.status === "pending_venue_approval";
            const _hasWaitlist = !isStarted && !isPendingContract && !isPendingApproval && g.status === 'open' && !!g.has_active_waitlist && !isPast && !isGigEndPassed(g);
            /* An offer that is OUT (2026-11-24, the owner: *"the gig
               bubble also shows Green and OPEN and should show artist
               offered and something to differentiate from the rest"*).
               `has_active_waitlist` deliberately excludes `source='hold'`
               rows, so a night the venue had just offered to an act read
               as plain Open -- the one state where the venue is waiting on
               somebody and the calendar said nobody. Ranked BELOW booked
               and contract states, which are further along, and ABOVE
               open/blast, which it replaces. */
            const _offersOut = !isStarted && !isPendingContract && !isPendingApproval
              && g.status === 'open' && (parseInt(g.offers_out_count, 10) || 0) > 0
              && !isPast && !isGigEndPassed(g);
            // See the slot branch above for why draft sits here.
            const _isDraft = !!Number(g.is_draft);
            const gigCls = g.status === 'cancelled' ? 'cancelled' : _isDraft ? 'draft' : isStarted ? 'started' : isPendingApproval ? 'pending-venue-approval' : isPendingContract ? 'pending-contract-venue' : (g.status === "booked") ? "booked" : (_hasWaitlist ? 'waitlist-pending' : (_offersOut ? 'offer-out' : (!isPast && window.getBlinkStyle && window.getBlinkStyle(g) ? "blast-open" : "open")));
            div.className = `gig ${gigCls}`;
            div.setAttribute("data-gig-status", g.status || "");
            div.setAttribute("data-contract-status", g.contract_status || "");
            const start = formatTime12Hour(g.start_time);
            /* The label says it, not just the color -- the same reason
               the draft branch below gives: a venue scanning a month
               reads text faster than it decodes a palette, and the whole
               failure here was not noticing. */
            const artist = _offersOut
              ? ('OFFERED' + (g.offer_artist_name ? ' \u00b7 ' + g.offer_artist_name : ''))
              : (g.artist_name || 'OPEN');
            // The label says it too, not just the color: a venue scanning
            // a month of dates reads text faster than it decodes a palette,
            // and the whole failure mode here is not noticing.
            div.textContent = _isDraft
              ? `${start} · DRAFT`
              : `${icon} ${start} · ${artist}`;
            // Set base hover titles for non-blast states
            if (gigCls === 'draft') {
              div.title = '\u270F\uFE0F DRAFT — not published. Artists cannot see this gig and cannot book it. Use Publish when the calendar is ready.';
            } else if (gigCls === 'booked') {
              div.title = g.artist_name ? `🎤 Booked: ${g.artist_name}` : '🎤 This gig is booked';
            } else if (gigCls === 'open') {
              div.title = (window.gfLineupRow && window.gfLineupRow.openTitle)
                ? window.gfLineupRow.openTitle(g.venue_books, false)
                : '🟢 This gig is Open — artists can book it';
            } else if (gigCls === 'started') {
              div.title = '⏱️ This gig has already started';
            } else if (gigCls === 'pending-venue-approval') {
              div.title = `🔴 ${g.artist_name || 'An artist'} wants to book — click to Approve or Deny!`;
            }
            if (isPendingContract) {
              const cs = g.contract_status;
              div.title = (cs === 'artist_signed') ? 'Countersign Contract!' : 'Waiting on Artist to Upload Contract...';
              // INLINE style - bypass any CSS caching
              div.style.cssText = 'background: linear-gradient(135deg, #ef4444, #dc2626) !important; animation: gig-pulse-venue 1.8s ease-in-out infinite; cursor: pointer; color: white; padding: 2px 6px; border-radius: 6px; margin-bottom: 2px; font-size: 0.82rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;';
              div.onmouseenter = function() { this.style.animation = 'none'; this.style.opacity = '1'; };
              div.onmouseleave = function() { this.style.animation = 'gig-pulse-venue 1.8s ease-in-out infinite'; };
            } else if (_offersOut) {
              /* Cyan -- see the slot branch above: violet is `picked`
                 and an offer out has to read differently from it. */
              const _who = g.offer_artist_name || 'An artist';
              div.title = '\u2709\uFE0F Offer out to ' + _who
                + ' \u2014 waiting on their answer. Accepting books them. '
                + 'Click to see the time left, or to take it back.';
              div.style.cssText = 'background: linear-gradient(135deg, #06b6d4, #0e7490) !important; color: #fff !important; cursor: pointer; padding: 2px 6px; border-radius: 6px; margin-bottom: 2px; font-size: 0.82rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;';
            } else if (_hasWaitlist) {
              div.title = '🔴 Waitlist active — contacting artists sequentially. Click to view.';
              div.style.cssText = 'background: linear-gradient(135deg, #ef4444, #dc2626) !important; animation: gig-blast-pulse-venue 1.2s ease-in-out infinite !important; color: #fff !important; cursor: pointer; padding: 2px 6px; border-radius: 6px; margin-bottom: 2px; font-size: 0.82rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;';
              div.onmouseenter = function() { this.style.animationPlayState = 'paused'; };
              div.onmouseleave = function() { this.style.animationPlayState = 'running'; };
            } else if (!isGigEndPassed(g) && !isPast && g.status === 'open') {
              const _blinkColor2 = (window.getBlinkStyle || function(){return null;})(g);
              if (_blinkColor2) {
                div.title = getBlinkTitle(g, _blinkColor2);
                div.style.setProperty('--blink-bg', _blinkColor2);
                div.style.setProperty('--blink-bg-end', _blinkColor2 === '#10b981' ? '#059669' : _blinkColor2 === '#f59e0b' ? '#d97706' : _blinkColor2);
                div.onmouseenter = function() { this.style.animationPlayState='paused'; };
                div.onmouseleave = function() { this.style.animationPlayState='running'; };
              }
            }
            div.onclick = (e) => {
              e.stopPropagation();
              openGigModal(g);
            };
            if (typeof window.attachGigHoverCard === 'function') {
              window.attachGigHoverCard(div, g);
            }
            gigsContainer.appendChild(div);
          }
        });
        
        cell.appendChild(gigsContainer);
        
        // Add click handler to day cell - open Create Gig modal when clicking on empty space
        // Jul 2026: spillover (other-month) cells are still bookable —
        // only past dates block creation. Fixed after users complained
        // they couldn't create a Sep 1 gig while viewing August.
        cell.onclick = (e) => {
          if (e.target === cell || e.target === dayNumber) {
            if (isPast) return;
            openGigModal({ date: iso, status: "open" });
          }
        };
      } else {
        // No gigs - allow creating new gig on any future date (including
        // spillover cells from the prev/next month).
        cell.onclick = () => {
          if (isPast) return;
          openGigModal({ date: iso, status: "open" });
        };
      }

      calendarEl.appendChild(cell);
    }
    
    // Clone calendar to calendar2 if it exists (for search tab)
    if (calendarEl2) {
      calendarEl2.innerHTML = calendarEl.innerHTML;
      monthLabel2.textContent = monthLabel.textContent;
    }
  }

  // Expose for activity center links
  window.showVenueGigModal = async function(gigId) {
    invalidateGigs();
    await renderCalendar();
    const allG = getCachedGigs ? getCachedGigs() : [];
    const gig = allG.find(g => g.id === parseInt(gigId, 10));
    if (gig) openGigModal(gig);
  };

  // ── Day-square modal: list all gigs for a date ────────────────────────────
  async function openVenueDayGigsModal(iso, dayGigs) {
    if (!dayGigs || dayGigs.length === 0) {
      openGigModal({ date: iso, status: 'open' });
      return;
    }

    const overlay = document.getElementById('modalOverlay');
    const modal = overlay.querySelector('.modal');
    const title = document.getElementById('modalTitle');
    const body = document.getElementById('modalBody');
    const modalActions = document.getElementById('modalActions');

    modal.classList.add('day-modal');

    const [y, mo, d] = iso.split('-').map(Number);
    title.textContent = new Date(y, mo-1, d).toLocaleDateString('en-US', {
      weekday: 'long', year: 'numeric', month: 'long', day: 'numeric'
    });

    const icons = {'Live Band':'🎸','DJ':'🎧','Comedian':'🎤','Trivia Host':'🧠', 'Open Mic MC':'🎙️', 'Karaoke MC':'🎶'};

    const rows = dayGigs.map(g => {
      const isPendingContract = g.status === 'pending_contract' || g.status === 'awaiting_venue_contract'
        || (g.status === 'open' && (g.slots || []).some(s => s.status === 'pending_contract' || s.status === 'awaiting_venue_contract'));
      const isPendingApproval = g.status === 'pending_venue_approval';
      const isBooked = g.status === 'booked';
      const isBlast = !isBooked && !isPendingContract && !isPendingApproval && window.getBlinkStyle && window.getBlinkStyle(g);
      const hasWaitlist = !!g.has_active_waitlist && !isBooked && !isPendingContract && !isPendingApproval;
      /* The day list is the same calendar read in a different shape, so
         it gets the same state (2026-11-24). It had the same hole: a
         night with an offer out rendered green, labelled OPEN. */
      const offersOut = (parseInt(g.offers_out_count, 10) || 0) > 0
        && !isBooked && !isPendingContract && !isPendingApproval;

      let gigBg, gigBorder, gigTextColor;
      if (isBooked) {
        gigBg = 'linear-gradient(135deg,#ef4444,#b91c1c)'; gigBorder = '#b91c1c'; gigTextColor = '#ffffff';
      } else if (isPendingContract || isPendingApproval) {
        gigBg = 'linear-gradient(135deg,#3b82f6,#2563eb)'; gigBorder = '#2563eb'; gigTextColor = '#000000';
      } else if (offersOut) {
        gigBg = 'linear-gradient(135deg,#06b6d4,#0e7490)'; gigBorder = '#0e7490'; gigTextColor = '#ffffff';
      } else if (hasWaitlist || isBlast) {
        gigBg = 'linear-gradient(135deg,#f59e0b,#d97706)'; gigBorder = '#d97706'; gigTextColor = '#000000';
      } else {
        gigBg = 'linear-gradient(135deg,#10b981,#059669)'; gigBorder = '#059669'; gigTextColor = '#000000';
      }

      const icon = icons[g.artist_type] || '🎵';
      const fmt = t => { if (!t) return ''; const [h,m] = t.split(':').map(Number); return ((h%12)||12)+':'+String(m).padStart(2,'0')+(h>=12?'PM':'AM'); };
      const time = fmt(g.start_time) + (g.end_time ? ' \u2013 ' + fmt(g.end_time) : '');

      // Artist column. Multi-slot needs more nuance than the single-row
      // shows-first-artist-only behavior we had before:
      //   - all open slots                → "OPEN · N slots"
      //   - all booked                    → "Sarah, John"  (each linked)
      //   - mixed (some booked, N open)   → "Sarah, John · 1 open"
      // Single-slot rolls into the booked / open / waitlist branches as
      // before. The link wrap is per-artist so each name jumps to that
      // profile.
      const _slots = g.slots || [];
      const _isMulti = _slots.length > 1;
      const _bookedSlots = _slots.filter(s => s.artist_id && (
        s.status === 'booked' || s.status === 'pending_contract' || s.status === 'pending_venue_approval'
      ));
      const _openCount = _slots.filter(s => s.status === 'open').length;
      // Escape aName: registered-user data going into innerHTML. Without
      // escaping, a malicious artist name like `<img src=x onerror=...>`
      // executes in the venue's browser when the day-list renders.
      const _renderArtistLink = (aId, aName) => aId
        ? `<a href="/app/artist-profile.html?artist_id=${aId}" target="_blank" onclick="event.stopPropagation()" style="color:${gigTextColor};text-decoration:underline;font-weight:600;" onmouseover="this.style.opacity='0.8'" onmouseout="this.style.opacity='1'">${esc(aName)}</a>`
        : `<span style="font-weight:600;">${esc(aName)}</span>`;

      let artistDisplay = '';
      if (_isMulti && _bookedSlots.length > 0) {
        const _names = _bookedSlots.map(s => _renderArtistLink(s.artist_id, s.artist_name || 'Booked')).join(', ');
        const _openBadge = _openCount > 0
          ? `<span style="opacity:0.7;font-weight:500;margin-left:6px;">· ${_openCount} open</span>`
          : '';
        artistDisplay = _names + _openBadge;
      } else if (_isMulti && _bookedSlots.length === 0 && _openCount > 0) {
        /* 2026-11-24: this branch caught a multi-slot night before the
           offer branch below could, and said "OPEN · 2 slots" about a
           night whose slot 2 had an offer out. Every gig in this database
           is multi-slot, so this was the sentence the venue actually
           read. The offered slots are named; the rest are still open and
           the count says so. */
        const _offeredSlots = _slots.filter(sl => sl.offered_artist_name);
        if (_offeredSlots.length) {
          const _names = _offeredSlots
            .map(sl => esc(sl.offered_artist_name)).join(', ');
          const _stillOpen = _openCount - _offeredSlots.length;
          artistDisplay = `<span style="opacity:0.95;">Offered · ${_names}</span>`
            + (_stillOpen > 0
               ? `<span style="opacity:0.7;font-weight:500;margin-left:6px;">· ${_stillOpen} open</span>`
               : '');
        } else {
          artistDisplay = `<span style="opacity:0.75;">OPEN · ${_openCount} slots</span>`;
        }
      } else if (isBooked || isPendingContract || isPendingApproval) {
        // Single-slot booked path
        const bookedSlot = _bookedSlots[0];
        const aId = (bookedSlot && bookedSlot.artist_id) || g.artist_id;
        const aName = (bookedSlot && bookedSlot.artist_name) || g.artist_name;
        if (aName && aId) {
          artistDisplay = _renderArtistLink(aId, aName);
        } else if (aName) {
          artistDisplay = `<span style="font-weight:600;">${esc(aName)}</span>`;
        } else {
          artistDisplay = `<span style="opacity:0.75;">Booked</span>`;
        }
      } else if (offersOut) {
        artistDisplay = `<span style="opacity:0.95;">Offered${g.offer_artist_name ? ' \u00b7 ' + esc(g.offer_artist_name) : ''}</span>`;
      } else if (hasWaitlist) {
        artistDisplay = `<span style="opacity:0.85;">Waitlist Active</span>`;
      } else {
        artistDisplay = `<span style="opacity:0.75;">OPEN</span>`;
      }

      let artistTypeDisplay = g.artist_type || 'Any';
      if (g.artist_type === 'Live Band' && g.band_formats) {
        // 2026-11-15: a fully booked gig names what was booked, not the list
        // it advertised. gfGigLineups (api-globals.js) holds the rule, shared
        // with the modal, the artist's cards, the hover card and the emails.
        const _lineups = window.gfGigLineups
          ? window.gfGigLineups(g)
          : g.band_formats.split(',').map(f => f.trim());
        artistTypeDisplay += ' \u2022 ' + _lineups.filter(Boolean).join(', ');
      }

      return `<div onclick="window._venueOpenGigFromDay(${g.id})" style="display:grid;grid-template-columns:130px minmax(130px,1fr) minmax(120px,1fr) minmax(120px,1fr) minmax(150px,1.5fr);column-gap:12px;align-items:center;padding:6px 10px;margin:0;border:1px solid ${gigBorder};border-radius:6px;background:${gigBg};color:${gigTextColor};font-weight:700;white-space:nowrap;cursor:pointer;line-height:1.3;">
        <div>${icon} ${esc(time)}</div>
        <div style="overflow:hidden;text-overflow:ellipsis;">${esc(g.venue_name || '')}</div>
        <div style="overflow:hidden;text-overflow:ellipsis;">${esc(g.city || '')}${g.state ? ', ' + esc(g.state) : ''}</div>
        <div style="overflow:hidden;text-overflow:ellipsis;">${artistDisplay}</div>
        <div style="overflow:hidden;text-overflow:ellipsis;">${esc(artistTypeDisplay)}</div>
      </div>`;
    }).join('');

    body.innerHTML = `<div style="overflow-x:auto;-webkit-overflow-scrolling:touch;"><div style="display:grid;grid-auto-rows:auto;row-gap:10px;width:100%;min-width:820px;font-size:0.7rem;">${rows}</div></div>`;

    if (modalActions) {
      modalActions.innerHTML = `
        <button onclick="openGigModal({date:'${iso}',status:'open'}); document.getElementById('modalOverlay').classList.add('hidden'); document.querySelector('#modalOverlay .modal').classList.remove('day-modal');" class="btn primary">+ Create New Gig</button>
        <button onclick="document.getElementById('modalOverlay').classList.add('hidden'); document.querySelector('#modalOverlay .modal').classList.remove('day-modal');" class="btn ghost">Close</button>
      `;
      modalActions.style.display = '';
    }

    window._venueOpenGigFromDay = function(gigId) {
      const allG = getCachedGigs ? getCachedGigs() : [];
      const gig = allG.find(g => g.id === gigId);
      if (gig) {
        document.getElementById('modalOverlay').classList.add('hidden');
        modal.classList.remove('day-modal');
        setTimeout(() => openGigModal(gig), 50);
      }
    };

    overlay.classList.remove('hidden');
  }
  function _injectVenueActionButtons(gig) {
    // Remove previously injected buttons
    ['_msgArtistBtn','_rateArtistBtn'].forEach(id => { const el = document.getElementById(id); if (el) el.remove(); });
    if (!gig || !gig.id) return;

    const modalActions = document.querySelector('#gigModal .modal-actions');
    if (!modalActions) return;

    const _aname = (gig.artist_name || 'Artist').replace(/['"]/g, '');
    const _aid   = gig.artist_id || null;

    const msgBtn = document.createElement('button');
    msgBtn.id = '_msgArtistBtn';
    msgBtn.className = 'btn ghost';
    msgBtn.style.cssText = 'color:#06b6d4;border-color:rgba(6,182,212,0.4);';
    msgBtn.textContent = 'Message Artist';
    msgBtn.onclick = () => { if (typeof openMessageModal === 'function') openMessageModal(gig.id, _aname, _aid); };

    // Rate Artist needs a night that happened. This function has no callers
    // today (2026-11-17), which is the only reason it was not part of the
    // report -- gated anyway, so wiring it up cannot reintroduce the hole.
    const _gigPast = (function () {
      try {
        // The VIEWER's today, not UTC's (2026-11-30). `toISOString`
        // answers tomorrow from about 4pm Pacific, which called a night
        // still to come "past" -- and this one gates Rate Artist, where
        // that opens a review before the set has finished.
        return String(gig.date || '') < (typeof gfToday === 'function'
          ? gfToday() : new Date().toISOString().slice(0, 10));
      } catch (e) { return false; }
    })();
    const rateBtn = document.createElement('button');
    rateBtn.id = '_rateArtistBtn';
    rateBtn.className = 'btn ghost _rateArtistBtn';
    rateBtn.style.cssText = 'color:#f59e0b;border-color:rgba(245,158,11,0.4);';
    rateBtn.textContent = 'Rate Artist';
    rateBtn.dataset.artistId = _aid;
    rateBtn.onclick = () => { if (typeof openReviewModal === 'function') openReviewModal({ artistId: _aid, artistName: gig.artist_name, gigId: gig.id, gigDate: gig.date, gigTitle: gig.title }); };
    _checkAndMarkArtistReviewed(rateBtn, _aid);
    if (!_gigPast) rateBtn.style.display = 'none';

    // Insert at front of modal-actions (before Flyer button)
    modalActions.insertBefore(rateBtn, modalActions.firstChild);
    modalActions.insertBefore(msgBtn, modalActions.firstChild);
  }

  async function showSameDayApprovalModal(gig, directSlot) {
    let approvalArtistId = gig.artist_id || (directSlot && directSlot.artist_id);
    let artistName = gig.artist_name || (directSlot && directSlot.artist_name) || 'An artist';
    let slotDesc = '';
    if (directSlot) {
      const t = directSlot.start_time ? ' · ' + formatTime12Hour(directSlot.start_time) : '';
      slotDesc = ' — Slot ' + directSlot.slot_number + t;
    } else if (!approvalArtistId) {
      try {
        const slotsRes = await fetch('/api/gigs/' + gig.id + '/slots', { credentials: 'include' });
        if (slotsRes.ok) {
          const slots = await slotsRes.json();
          const ps = slots.find(s => s.status === 'pending_venue_approval');
          if (ps) { approvalArtistId = ps.artist_id; artistName = ps.artist_name || artistName; slotDesc = ' — Slot ' + ps.slot_number; }
        }
      } catch(e) {}
    }

    const gigDate = gig.date ? new Date(gig.date + 'T00:00:00').toLocaleDateString('en-US', { weekday:'short', month:'short', day:'numeric' }) : '';
    const gigTime = gig.start_time ? formatTime12Hour(gig.start_time) : '';
    const gigTitle = gig.title || gig.artist_type || 'Gig';

    const overlay = document.createElement('div');
    overlay.id = 'approvalOverlay';
    overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.7);z-index:10000;display:flex;align-items:center;justify-content:center;padding:16px;';
    overlay.innerHTML = '<div style="background:#1a1a2e;border:1px solid rgba(217,119,6,0.4);border-radius:12px;padding:28px;max-width:440px;width:100%;box-shadow:0 20px 60px rgba(0,0,0,0.5);">'
      + '<div style="display:flex;align-items:center;gap:10px;margin-bottom:20px;">'
      + '<span style="font-size:1.4rem;">⏳</span>'
      + '<h3 style="margin:0;color:#fbbf24;font-size:1.1rem;font-weight:700;">Same-Day Booking Request</h3>'
      + '</div>'
      + '<div style="background:rgba(255,255,255,0.04);border:1px solid rgba(255,255,255,0.08);border-radius:8px;padding:14px;margin-bottom:16px;">'
      + '<div style="color:#e2e8f0;font-weight:600;margin-bottom:4px;">' + gigTitle + '</div>'
      + '<div style="color:#94a3b8;font-size:0.85rem;">' + gigDate + (gigTime ? ' · ' + gigTime : '') + slotDesc + '</div>'
      + '</div>'
      + '<p style="color:#d1d5db;margin:0 0 20px 0;line-height:1.6;">'
      + '<strong style="color:#fbbf24;">' + artistName + '</strong> is requesting same-day approval to perform at this gig.'
      + '<br/><span style="font-size:0.85rem;color:#9ca3af;">Approve to confirm their booking, or deny to keep the slot open.</span>'
      + '</p>'
      + '<div style="display:flex;gap:10px;">'
      + '<button id="_approveBtn" style="flex:1;padding:12px;background:linear-gradient(135deg,#059669,#047857);color:white;border:none;border-radius:8px;font-weight:700;cursor:pointer;font-size:0.95rem;">✓ Approve</button>'
      + '<button id="_denyBtn" style="flex:1;padding:12px;background:linear-gradient(135deg,#dc2626,#b91c1c);color:white;border:none;border-radius:8px;font-weight:700;cursor:pointer;font-size:0.95rem;">✗ Deny</button>'
      + '</div>'
      + '<button id="_approvalCloseBtn" style="width:100%;margin-top:10px;padding:8px;background:transparent;color:#6b7280;border:1px solid rgba(255,255,255,0.1);border-radius:8px;cursor:pointer;font-size:0.85rem;">Cancel</button>'
      + '</div>';
    document.body.appendChild(overlay);

    const removeOverlay = () => { const el = document.getElementById('approvalOverlay'); if (el) el.remove(); };
    overlay.querySelector('#_approvalCloseBtn').onclick = removeOverlay;
    overlay.addEventListener('click', e => { if (e.target === overlay) e.stopPropagation(); });

    overlay.querySelector('#_approveBtn').onclick = async () => {
      try {
        const res = await fetch('/api/gigs/' + gig.id + '/approve-booking?artist_id=' + approvalArtistId, { method: 'POST', credentials: 'include' });
        removeOverlay();
        if (res.ok) { showAlert('Booking approved! The artist has been notified.', '✓ Booking Approved'); invalidateGigs(); await renderCalendar(); }
        else { showAlert('Error approving booking. Please try again.', 'Error'); }
      } catch(e) { removeOverlay(); showAlert('Error approving booking.', 'Error'); }
    };

    overlay.querySelector('#_denyBtn').onclick = async () => {
      try {
        const res = await fetch('/api/gigs/' + gig.id + '/deny-booking?artist_id=' + approvalArtistId, { method: 'POST', credentials: 'include' });
        removeOverlay();
        if (res.ok) { showAlert('Booking request denied. The slot is now open again.', 'Booking Denied'); invalidateGigs(); await renderCalendar(); }
        else { showAlert('Error denying booking. Please try again.', 'Error'); }
      } catch(e) { removeOverlay(); showAlert('Error denying booking.', 'Error'); }
    };
  }

    async function openGigModal(gig) {
    // 2026-09-16: hard onboarding gate. A venue whose setup checklist
    // is incomplete must not be able to open the create-gig modal —
    // previously the checklist popup layered ON TOP of an already-
    // opened gig modal, and dismissing the popup left the create form
    // fully usable. If the checklist has confirmed incomplete state,
    // route straight to the checklist and refuse to open here. The
    // checklist's showModal drains #gigModal too, so the fallback path
    // (fetch not yet resolved when the user clicks) closes cleanly.
    if (window._obNeedsSetup && typeof window.showOnboardingChecklist === 'function') {
      const _gm = document.getElementById('gigModal');
      if (_gm) _gm.classList.add('hidden');
      try { window.showOnboardingChecklist(); } catch (_) {}
      return;
    }
    selectedGig = gig;
    selectedDate = gig.date;
    // Remind Artists — shows only for an open gig, and loads its own
    // counts. See app/static/js/gig-reminder.js.
    try { window.GigReminder && window.GigReminder.sync(gig); } catch (_) {}

    // Per-gig room spec. Called for EVERY path through this modal, not just
    // the booked-gig editor: the save always posts ovr_enabled, so a gig with
    // its own setup opened on a path that never loaded it would show the box
    // unticked and wipe its overrides on save.
    if (window.gfGigSpec) window.gfGigSpec.load(gig || {});
    // Show what the gig actually pays per lineup, not the rate card's
    // current idea of it — the gig carries its own snapshot for exactly
    // that reason.
    if (window.gfGigPay) window.gfGigPay.load(gig || {}, (gig || {}).slots);
    // Purge any leftover CANCELLED watermark from a previous modal
    // open — the cancelled-gig branch re-adds it below.
    document.querySelectorAll('#gigModal .gf-modal-cancelled-watermark')
            .forEach(el => el.remove());
    // 2026-09-10: reset the recurring-options "end" row so the
    // "After N weeks" option is visible again by default. The
    // edit-a-recurring-series branch below hides that option to
    // force absolute-date semantics — this reset undoes the hide
    // when the user opens a different (non-recurring or new) gig.
    (function _resetRecurringEndOptions() {
      const _endAfterInp = document.getElementById('endAfter');
      const _endByInp    = document.getElementById('endBy');
      const _afterOpt = _endAfterInp && _endAfterInp.closest('.recur-end-option');
      if (_afterOpt) _afterOpt.style.display = '';
      const _orSep = document.querySelector('#recurringOptions .recur-or-sep');
      if (_orSep) _orSep.style.display = '';
      const _byPill = _endByInp && _endByInp.closest('.recur-end-option')?.querySelector('.end-pill');
      if (_byPill) _byPill.style.display = '';
    })();
    // Invalidate the Hold-picker freq cache: freq_status is per gig
    // date, and the modal can be opened for different dates in a
    // session. Re-fetch on next Hold-panel open (Jun 2026).
    if (typeof holdMasterList !== 'undefined' && holdMasterList) {
      holdMasterList._loaded = false;
    }
    // Refresh gig templates dropdown (Jun 2026 feature) — quietly best-effort.
    if (typeof window._refreshGigTemplates === 'function') {
      try { window._refreshGigTemplates(); } catch (_) {}
    }
    // Maybe surface the settle-deals button for past gigs.
    if (typeof window._maybeShowSettleBtn === 'function') {
      try { window._maybeShowSettleBtn(gig); } catch (_) {}
    }
    // Clean up any previously injected action buttons
    ['_msgArtistBtn','_rateArtistBtn','_venueGigBtnRow','_approveBtn','_denyBtn','editGigBtn'].forEach(id => { const el = document.getElementById(id); if (el) el.remove(); });
    // Restore any hidden permanent modal action buttons
    ['saveGig','cancelGig','deleteGig','flyerGigBtn'].forEach(id => { const el = document.getElementById(id); if (el) el.style.removeProperty('display'); });
    // Clean up any previously-injected status banners (waitlist /
    // blast). They get re-inserted later only when the new gig's
    // state warrants them. Without this top-level cleanup, a banner
    // from a previously-opened gig (e.g. a held gig with active
    // waitlist that the venue just cancelled) sticks in the DOM and
    // appears on the next modal open — even on a brand-new empty-day
    // Create Gig modal where no gig context exists yet.
    // 2026-11-22: `venue-gig-roster` was missing from this list. The
    // owner, creating a gig: *"the modal is showing the top section, that
    // say show artists you havent heard from yet...something wrong"*. The
    // availability panel shipped on 2026-11-21 and injects itself before
    // `.modal-section` exactly as these banners do, but nothing removed
    // it -- so opening an existing gig and then clicking an empty day left
    // the previous gig's roster and chase list sitting on top of the
    // Create Gig form, about a gig that does not exist yet. The comment
    // above had already described this failure for the banners; the panel
    // just never joined the list. `tests/test_injected_panels_are_torn_down.py`
    // now fails if the next one does the same.
    ['venue-waitlist-banner','venue-blast-banner',
     'venue-gig-roster'].forEach(id => {
      const el = document.getElementById(id); if (el) el.remove();
    });

    // Default: hide the templates row (lives in the modal header). The
    // CREATE-mode branch below re-enables it. All other branches (edit,
    // past, cancelled, pending, in-progress, booked) keep it hidden — the
    // user only has access to templates when creating a NEW gig.
    const _tplRowDefault = document.getElementById('gigTemplatesRow');
    if (_tplRowDefault) _tplRowDefault.style.display = 'none';

    // Check if gig is in the past: use gig END moment (UTC) so timezone doesn't hide past-gig UI.
    // DB stores date/time as UTC; comparing calendar date to "today" local can be wrong across TZ.
    const now = new Date();
    const today = new Date(now);
    today.setHours(0, 0, 0, 0);
    let gigDate = null;
    let isPastGig = false;
    
    if (gig.date) {
      const [year, month, day] = gig.date.split('-');
      gigDate = new Date(parseInt(year), parseInt(month) - 1, parseInt(day));
      gigDate.setHours(0, 0, 0, 0);
      // Past only when the gig's calendar date is strictly before today (so "later today" is not past)
      isPastGig = gigDate.getTime() < today.getTime();
    }
  
    // Reset day modal state if it was previously open
    const modal = document.getElementById("gigModal");
    // Don't need to remove day-modal class since we're not using it
    
    const modalBody = document.getElementById('modalBody');
    if (modalBody) {
      modalBody.style.display = 'none';
    }
    
    const modalSection = modal.querySelector('.modal-section');
    if (modalSection) {
      modalSection.style.display = 'block';
    }
    
    const modalTitle = document.getElementById("modalTitle");
    const gigInputFields = document.querySelectorAll(".gig-input-field");
    const gigArtistInfo = document.getElementById("gigArtistInfo");
    const cancelGigBtn = document.getElementById("cancelGig");

    // ── HOLD GIG management panel (Phase 4) ─────────────────────────
    // If this gig has a hold (active or exhausted), render the venue
    // management panel at the top of the modal body. Hidden for all
    // other gigs. Lazy-loads via /api/gigs/{id}/hold-status.
    if (gig && gig.id && window._renderHoldMgmtPanel) {
      window._renderHoldMgmtPanel(gig.id);
    } else {
      const existing = document.getElementById('holdMgmtPanel');
      if (existing) existing.remove();
    }

    // ── HOLD-pill visibility for the edit modal ──────────────────────
    // For a gig that is already held the hold-mgmt panel above is the
    // surface; the toggle pill makes no sense (would double-set). Hide
    // it. For everything else (create + non-held edit) we leave the
    // pill visible so the venue can ADD a hold to an existing open gig
    // — the user's stated request was that the pill should be active
    // on existing gigs too.
    if (holdToggleRow) {
      if (gig && gig.id && gig.hold_status) {
        holdToggleRow.style.display = 'none';
      } else {
        holdToggleRow.style.display = '';
      }
      // Reset state so a previous edit session's toggle doesn't carry
      // over (e.g. user opens a held gig, then opens an unheld one).
      if (holdCheckbox) holdCheckbox.checked = false;
      if (holdPanel) holdPanel.style.display = 'none';
    }

    const recurringBlock = document.getElementById("recurringBlock");
    if (recurringBlock) {
      recurringBlock.style.display = "block";
    }
    // Also restore the recurring checkbox row (may have been hidden by openBookedGigEdit)
    const recurringRow = document.querySelector('.modal-row:has(#recurringGig)');
    if (recurringRow) recurringRow.style.display = '';
    // Reset recurring state for new gig creation
    if (!gig.id) {
      if (recurringCheckbox) { recurringCheckbox.checked = false; recurringCheckbox.disabled = false; }
      const recurringOptions = document.getElementById('recurringOptions');
      if (recurringOptions) recurringOptions.style.display = 'none';
    }
    // Draft state: the checkbox reports it, the banner names it, the
    // Publish button acts on it. Named rather than inline so it can be
    // driven in jsdom -- `openGigModal` itself is far too entangled to
    // load in a test, and this is the part with the branches.
    try { _applyDraftModalState(gig); }
    catch (e) { console.error('draft modal state', e); }

    // Always clear pending detach flag
    if (selectedGig) selectedGig._pendingDetach = false;
  
    if (gigArtistInfo) {
      gigArtistInfo.innerHTML = "";
      gigArtistInfo.style.display = "none";
    }

    // Reset cancel state (with safety check)
    if (cancelGigBtn) {
      cancelGigBtn.dataset.cancelMode = "false";
      cancelGigBtn.textContent = "Close";
    }
    
    // DEFENSIVE: Reset ALL button states at the start
    // This ensures clean state regardless of previous modal usage
    const cancelPayBtn = document.getElementById('cancelGigPaymentBtn');
    if (cancelPayBtn) cancelPayBtn.style.display = 'none';
    // Flyer button: show for any saved gig, hide for new gig creation
    const flyerGigBtn = document.getElementById('flyerGigBtn');
    if (flyerGigBtn) {
      flyerGigBtn.style.display = gig.id ? 'inline-block' : 'none';
      window._currentGigIdForFlyer = gig.id || null;
    }
    const msgArtistGigBtn = document.getElementById('msgArtistGigBtn');
    if (msgArtistGigBtn) {
      msgArtistGigBtn.style.display = 'none';
      msgArtistGigBtn.onclick = null;
    }
    if (deleteBtn) {
      deleteBtn.classList.add("hidden");
      deleteBtn.textContent = "Delete Gig";
      deleteBtn.disabled = false;
      deleteBtn.dataset.confirmDelete = 'false';
      // Reset booked-slot count on the delete button (read by the
      // cancel dialog to shape its copy + radio set).
      deleteBtn.dataset.bookedCount = '0';
    }
    if (saveBtn) {
      saveBtn.style.display = "block";
      saveBtn.disabled = false;
    }
    
    // Clear the artist info section
    if (gigArtistInfo) {
      gigArtistInfo.innerHTML = "";
      gigArtistInfo.style.display = "none";
    }
    
    if (gig.id && gig.status === "cancelled") {
      // Cancelled gig — show read-only view with a diagonal CANCELLED
      // watermark overlaid on the modal so the state is unmissable,
      // plus a Restore button that flips status back to 'open' via
      // POST /api/gigs/{id}/restore.
      modalTitle.textContent = "🚫 Cancelled Gig";
      gigInputFields.forEach(field => field.style.display = "flex");
      if (gigDateInput) gigDateInput.textContent = formatDateForDisplay(gig.date);
      if (saveBtn) saveBtn.style.display = "none";
      if (cancelGigBtn) { cancelGigBtn.textContent = "Close"; cancelGigBtn.dataset.cancelMode = "false"; }
      if (deleteBtn) deleteBtn.classList.remove("hidden");
      const recurBlock = document.getElementById("recurringBlock");
      if (recurBlock) recurBlock.style.display = "none";
      // Show cancelled notice banner + Restore button.
      const existingBanner = document.getElementById('venue-blast-banner');
      if (existingBanner) existingBanner.remove();
      const cancelledBanner = document.createElement('div');
      cancelledBanner.id = 'venue-blast-banner';
      cancelledBanner.style.cssText = 'margin:0 0 16px 0;padding:12px 16px;background:rgba(239,68,68,0.1);border:1px solid rgba(239,68,68,0.4);border-radius:8px;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;';
      cancelledBanner.innerHTML = `
        <p style="margin:0;font-size:0.88rem;font-weight:700;color:#f87171;">🚫 This gig has been cancelled</p>
        <button id="restoreCancelledGigBtn" type="button"
          style="background:rgba(34,197,94,0.15);border:1px solid rgba(34,197,94,0.5);color:#22c55e;border-radius:6px;padding:6px 14px;font-size:0.82rem;font-weight:600;cursor:pointer;">
          ↺ Restore to Open
        </button>`;
      modalSection.insertAdjacentElement('beforebegin', cancelledBanner);
      // Wire the Restore button.
      const _restoreBtn = document.getElementById('restoreCancelledGigBtn');
      if (_restoreBtn) {
        _restoreBtn.addEventListener('click', async () => {
          const ok = await (window.showConfirm
            ? new Promise(res => window.showConfirm('Restore gig', 'Restore this gig to "open" so artists can book it? Any refunds already issued stay refunded.', {
                confirmText: 'Restore',
                onConfirm: () => res(true),
                onCancel:  () => res(false),
              }))
            : Promise.resolve(window.confirm('Restore this gig to "open"?')));
          if (!ok) return;
          _restoreBtn.disabled = true;
          _restoreBtn.textContent = 'Restoring…';
          try {
            const r = await fetch(`/api/gigs/${gig.id}/restore`, {
              method: 'POST', credentials: 'include',
            });
            if (!r.ok) {
              const j = await r.json().catch(() => ({}));
              throw new Error(j.detail || `Server returned ${r.status}`);
            }
            invalidateGigs(); await renderCalendar();
            modal.classList.add('hidden');
          } catch (e) {
            alert('Restore failed: ' + e.message);
            _restoreBtn.disabled = false;
            _restoreBtn.textContent = '↺ Restore to Open';
          }
        });
      }
      // Diagonal CANCELLED watermark overlaid on the modal. Pointer
      // events off so clicks on Close / Restore still work.
      const _modalRoot = modal.querySelector('.modal');
      if (_modalRoot) {
        const existingWm = _modalRoot.querySelector('.gf-modal-cancelled-watermark');
        if (existingWm) existingWm.remove();
        _modalRoot.style.position = _modalRoot.style.position || 'relative';
        const wm = document.createElement('div');
        wm.className = 'gf-modal-cancelled-watermark';
        wm.setAttribute('aria-hidden', 'true');
        wm.style.cssText = [
          'position:absolute','inset:0','z-index:5',
          'pointer-events:none','display:flex',
          'align-items:center','justify-content:center',
          'overflow:hidden',
        ].join(';');
        wm.innerHTML = `
          <div style="transform:rotate(-18deg);border:6px solid rgba(239,68,68,0.7);border-radius:14px;padding:10px 34px;background:rgba(0,0,0,0.15);backdrop-filter:blur(1px);">
            <div style="font-size:3.2rem;font-weight:900;letter-spacing:0.18em;color:rgba(239,68,68,0.85);text-shadow:0 2px 8px rgba(0,0,0,0.6);white-space:nowrap;">CANCELLED</div>
          </div>`;
        _modalRoot.appendChild(wm);
      }
      /* `modal` (#gigModal), not `#modalOverlay`.
         2026-12-01, the owner, about Aztec's cancelled Dec 1 night:
         *"now the user can't do anything with this gig bubble. they
         should still be able to open it and permanently delete it if
         they want."*

         THERE IS NO `#modalOverlay` ON THIS PAGE. That id belongs to
         `artist-book-gigs.html`; this file's whole cancelled branch was
         written against it, so `document.getElementById('modalOverlay')`
         was null and `.classList` threw a TypeError RIGHT HERE -- after
         the banner had been inserted and the title set, and before
         anything was ever shown. `#gigModal` stayed hidden, so the
         bubble looked inert.

         The journal is the clearest record of how that reads to a
         person: `GET /api/gigs/776/hold-status` four times inside four
         seconds, because the click DID fire, fetched, threw, and
         changed nothing on screen. Same signature as the revoke-offer
         report of 11-25 -- the work lands, nothing moves, the user
         presses again.

         Three sibling derefs in this branch had the same id: the
         watermark cleanup and the watermark's host (both
         `querySelector`, so they failed SILENTLY and the CANCELLED
         watermark simply never drew) and the Restore button's own close,
         which would have thrown after a successful restore. All four now
         use `modal`, which is what every other branch in this function
         already does.

         The bad id came from `openVenueDayGigsModal` above, which is
         dead code -- nothing calls it -- copied from the artist page
         along with `#modalBody` and `#modalActions`, neither of which
         exists here either. It is left alone rather than half-fixed,
         but it is why this mistake was available to make. */
      modal.classList.remove('hidden');
      return;
    }

    if (gig.id && gig.status === "booked") {
      
      // Hide recurring block if it exists
      const recurringBlock = document.getElementById("recurringBlock");
      if (recurringBlock) {
        recurringBlock.style.display = "none";
      }

      // Show booked gig modal (always uses slot-based view)
      await _showBookedGigModal(gig, isPastGig, modalTitle, gigArtistInfo, deleteBtn, saveBtn, cancelGigBtn);
      modal.classList.remove("hidden");
      return;

    } else if (gig.id && gig.status === "pending_venue_approval") {
      // Render exactly like a booked gig — same info display — but swap action buttons for Approve/Deny

      // Resolve artist info from slot if needed
      const directSlot = gig._pendingSlot || null;
      let approvalArtistId = gig.artist_id || (directSlot && directSlot.artist_id);
      if (!approvalArtistId ) {
        try {
          const slotsRes = await fetch(`/api/gigs/${gig.id}/slots`, { credentials: 'include' });
          if (slotsRes.ok) {
            const slots = await slotsRes.json();
            const ps = slots.find(s => s.status === 'pending_venue_approval');
            if (ps) { approvalArtistId = ps.artist_id; gig = { ...gig, artist_id: ps.artist_id, artist_name: ps.artist_name }; }
          }
        } catch(e) {}
      }
      const slotDesc = directSlot ? ` — Slot ${directSlot.slot_number}` : '';

      // --- Reuse booked gig display ---
      const recurringBlock = document.getElementById("recurringBlock");
      if (recurringBlock) recurringBlock.style.display = "none";
      modalTitle.textContent = "⏳ Pending Approval" + slotDesc;
      let separator = document.querySelector('.modal-separator');
      if (!separator) { separator = document.createElement('div'); separator.className = 'modal-separator'; modalTitle.after(separator); }
      const modalSection = document.querySelector('.modal-section');
      if (modalSection) modalSection.style.display = "none";
      gigInputFields.forEach(field => field.style.display = "none");
      gigArtistInfo.style.display = "block";

      // Three states (2026-11-20). `gig.pay ? ... : 'Not specified'` read a
      // charity night as unpriced, and the fetch below then replaced both
      // with "$0.00".
      let payDisplay = window.gfPayText
        ? window.gfPayText(gig.pay)
        : (gig.pay ? '$' + Number(gig.pay).toFixed(2) : 'Not specified');
      try {
        const payRes = await fetch('/api/gigs/' + gig.id + '/effective-pay' + (approvalArtistId ? '?artist_id=' + approvalArtistId : ''), { credentials: 'include' });
        // `pd.pay` is null when the gig states no figure, and the
        // `!= null` guard is what keeps TBD from being overwritten.
        if (payRes.ok) {
          const pd = await payRes.json();
          if (pd.pay != null) {
            payDisplay = window.gfPayText
              ? window.gfPayText(pd.pay) : '$' + Number(pd.pay).toFixed(2);
          }
        }
      } catch(e) {}

      let infoHTML = `
        <div style="margin-bottom: 20px; padding: 12px; background: rgba(217,119,6,0.15); border-radius: 8px; border: 1px solid rgba(217,119,6,0.4);">
          <div style="font-size: 0.875rem; color: var(--text-muted); margin-bottom: 4px;">Requesting to book:</div>
          <a href="/app/artist-profile.html?artist_id=${approvalArtistId}" target="_blank"
             style="color: #fbbf24; font-weight: 600; font-size: 1.1rem; text-decoration: none;">
            ${esc(gig.artist_name || 'Unknown Artist')}
          </a>
        </div>
        <div style="display: grid; grid-template-columns: auto 1fr; gap: 8px 16px; font-size: 0.95rem; line-height: 1.6; margin-bottom: 16px;">
          <div style="font-weight: 600; color: var(--text-primary);">Date:</div>
          <div style="color: var(--text-primary);">${formatDateForDisplay(gig.date)}</div>
          <div style="font-weight: 600; color: var(--text-primary);">Time:</div>
          <div style="color: var(--text-primary);">${formatTime12Hour(gig.start_time)} – ${formatTime12Hour(gig.end_time)}</div>
          <div style="font-weight: 600; color: var(--text-primary);">Pay:</div>
          <div style="color: var(--text-primary);">${payDisplay}</div>`;
      if (gig.title) infoHTML += `<div style="font-weight:600;color:var(--text-primary);">Gig Title:</div><div style="color:var(--text-primary);">${esc(gig.title)}</div>`;
      if (gig.artist_type) infoHTML += `<div style="font-weight:600;color:var(--text-primary);">Artist Type:</div><div style="color:var(--text-primary);">${gig.artist_type}</div>`;
      infoHTML += `</div>`;
      infoHTML += `
        <div style="padding: 14px; background: rgba(217,119,6,0.08); border: 1px solid rgba(217,119,6,0.3); border-radius: 8px;">
          <p style="color:#d1d5db; margin:0 0 4px 0; font-size:0.9rem; line-height:1.5;">
            <strong style="color:#fbbf24;">${esc(gig.artist_name || 'This artist')}</strong> is requesting same-day approval${slotDesc}.
          </p>
          <p style="color:#9ca3af; margin:0; font-size:0.82rem;">Approve to confirm their booking, or deny to keep the slot open.</p>
        </div>`;

      // Waitlist section — show any artists waiting even during pending approval
      try {
        const vparams = new URLSearchParams(window.location.search);
        const vid = vparams.get('venue_id');
        if (vid) {
          const wRes = await fetch(`/api/venues/${vid}/gigs/${gig.id}/waitlist`, { credentials: 'include' });
          if (wRes.ok) {
            const wList = await wRes.json();
            if (wList && wList.length > 0) {
              infoHTML += `<div style="margin-top:16px;padding:12px 16px;background:rgba(139,92,246,0.1);border:1px solid rgba(139,92,246,0.25);border-radius:8px;">
                <div style="font-size:0.8rem;font-weight:700;color:#a78bfa;text-transform:uppercase;letter-spacing:0.05em;margin-bottom:10px;">⏳ Waitlisted Artists (${wList.length})</div>` +
                wList.map((w, i) => {
                  const stars = w.avg_rating ? '★'.repeat(Math.round(w.avg_rating)) + ' ' + parseFloat(w.avg_rating).toFixed(1) : '';
                  return `<div style="display:flex;justify-content:space-between;align-items:center;padding:6px 0;border-bottom:1px solid rgba(255,255,255,0.06);font-size:0.82rem;">
                    <div><span style="color:var(--text-gray);margin-right:8px;">#${i+1}</span><a href="/app/artist-profile.html?artist_id=${w.artist_id}" target="_blank" style="color:var(--cyan);text-decoration:none;">${esc(w.artist_name || 'Artist')}</a>${w.artist_type ? `<span style="color:var(--text-gray);margin-left:6px;font-size:0.75rem;">${esc(w.artist_type)}</span>` : ''}</div>
                    <span style="color:#f59e0b;font-size:0.72rem;">${stars}</span>
                  </div>`;
                }).join('') +
                '</div>';
            }
          }
        }
      } catch(e) {}

      gigArtistInfo.innerHTML = infoHTML;

      // --- Swap action buttons: hide standard ones, inject Approve/Deny as extras ---
      const modalActions = document.querySelector('#gigModal .modal-actions');
      if (modalActions) {
        // Hide permanent buttons (keep in DOM so next modal open can restore them)
        ['saveGig', 'deleteGig', 'flyerGigBtn'].forEach(id => {
          const el = document.getElementById(id); if (el) el.style.display = 'none';
        });
        const cancelGigBtn2 = document.getElementById('cancelGig');
        if (cancelGigBtn2) cancelGigBtn2.textContent = 'Close';

        const denyBtn = document.createElement('button');
        denyBtn.id = '_denyBtn';
        denyBtn.className = 'btn';
        denyBtn.style.cssText = 'background:rgba(239,68,68,0.15);color:#ef4444;border:1px solid rgba(239,68,68,0.4);';
        denyBtn.textContent = '✗ Deny';
        denyBtn.onclick = async () => {
          denyBtn.disabled = true; denyBtn.textContent = 'Denying...';
          try {
            const res = await fetch(`/api/gigs/${gig.id}/deny-booking?artist_id=${approvalArtistId}`, { method: 'POST', credentials: 'include' });
            modal.classList.add('hidden');
            if (res.ok) { showAlert('Booking request denied. The slot is now open again.', 'Booking Denied'); invalidateGigs(); await renderCalendar(); }
            else { showAlert('Error denying booking. Please try again.', 'Error'); }
          } catch(e) { modal.classList.add('hidden'); showAlert('Error denying booking.', 'Error'); }
        };

        const approveBtn = document.createElement('button');
        approveBtn.id = '_approveBtn';
        approveBtn.className = 'btn primary';
        approveBtn.textContent = '✓ Approve Booking';
        approveBtn.onclick = async () => {
          approveBtn.disabled = true; approveBtn.textContent = 'Approving...';
          try {
            const res = await fetch(`/api/gigs/${gig.id}/approve-booking?artist_id=${approvalArtistId}`, { method: 'POST', credentials: 'include' });
            modal.classList.add('hidden');
            if (res.ok) { showAlert('Booking approved! The artist has been notified.', '✓ Booking Approved'); invalidateGigs(); await renderCalendar(); }
            else { const body = await res.json().catch(() => ({})); showAlert('Error: ' + (body.detail || res.status), 'Approve Failed'); }
          } catch(e) { modal.classList.add('hidden'); showAlert('Error approving booking.', 'Error'); }
        };

        modalActions.appendChild(denyBtn);
        modalActions.appendChild(approveBtn);
      }
      modal.classList.remove("hidden");
      return;

    } else if (gig.id && (
        gig.status === "pending_contract" || gig.status === "awaiting_venue_contract" ||
        (gig.status === "open" && (gig.slots || []).some(s =>
          s.status === 'pending_contract' || s.status === 'awaiting_venue_contract'))
      )) {
      // PENDING CONTRACT — unified modal renderer
      // FIX (May 15 2026): previously this branch hid the Delete/Cancel
      // button entirely, leaving the venue unable to cancel a gig stuck
      // in contract-pending state without going elsewhere. Now we set
      // the button up just like _showBookedGigModal does for booked-slot
      // gigs — same Cancel/Delete affordances regardless of whether the
      // slot is fully booked or still in contract flow. The countersign
      // UI inside gigArtistInfo is unchanged; this only adds the
      // gig-level action buttons.
      const recurringBlock = document.getElementById("recurringBlock");
      if (recurringBlock) recurringBlock.style.display = "none";
      const modalSection = document.querySelector('.modal-section');
      if (modalSection) modalSection.style.display = "none";
      gigInputFields.forEach(f => f.style.display = "none");
      if (saveBtn) saveBtn.style.display = "none";

      // Configure the gig-level Cancel/Delete button. Treat pending_contract
      // slots as booked for the purpose of counting how many artists need to
      // be notified on cancel.
      let _pcBookedCount = 0;
      try {
        _pcBookedCount = (gig.slots || []).filter(s =>
          s.status === 'booked' || s.status === 'pending_contract' || s.status === 'awaiting_venue_contract'
        ).length;
      } catch (_) {}
      if (deleteBtn) {
        deleteBtn.classList.remove("hidden");
        deleteBtn.style.display = "inline-block";
        deleteBtn.style.visibility = "visible";
        deleteBtn.style.background = ""; // clear any leftover red from a prior cancel-confirm state
        deleteBtn.disabled = false;
        deleteBtn.textContent = _pcBookedCount > 0 ? "Cancel Gig" : "Delete Event";
        deleteBtn.dataset.cancelMode = "false";
        deleteBtn.dataset.bookedCount = String(_pcBookedCount);
        deleteBtn.dataset.confirmDelete = 'false';
      }
      const _pcModalActions = document.querySelector('#gigModal .modal-actions');
      if (_pcModalActions) { _pcModalActions.style.display = 'flex'; _pcModalActions.style.visibility = 'visible'; }
      if (cancelGigBtn) cancelGigBtn.textContent = "Close";

      // ── Edit Gig button (green, left of Cancel Gig) ──────────────────────
      // FIX (May 21 2026): the pending-contract / partially-booked modal
      // didn't surface the Edit Gig button. Venue should still be able to
      // edit notes, title, etc. while a contract is in flight on one slot
      // (and definitely while OTHER slots are still open). Same setup as
      // _showBookedGigModal — green button inserted before deleteBtn, wired
      // to openBookedGigEdit. Hidden when the gig has already started.
      const _pcStarted = (typeof isGigStartedToday === 'function' && isGigStartedToday(gig))
                     && !(typeof isGigEndPassed === 'function' && isGigEndPassed(gig));
      let _pcEditBtn = document.getElementById('editGigBtn');
      if (_pcStarted) {
        if (_pcEditBtn) _pcEditBtn.style.display = 'none';
      } else {
        if (!_pcEditBtn) {
          _pcEditBtn = document.createElement('button');
          _pcEditBtn.id = 'editGigBtn';
          _pcEditBtn.className = 'btn';
          _pcEditBtn.style.cssText = 'background:rgba(34,197,94,0.15);color:#22c55e;border:1px solid rgba(34,197,94,0.4);';
          _pcEditBtn.textContent = 'Edit Gig';
          if (_pcModalActions && deleteBtn) _pcModalActions.insertBefore(_pcEditBtn, deleteBtn);
        }
        _pcEditBtn.style.display = '';
        _pcEditBtn.onclick = () => openBookedGigEdit(gig);
      }

      let separator = document.querySelector('.modal-separator');
      if (!separator) {
        separator = document.createElement('div');
        separator.className = 'modal-separator';
        modalTitle.after(separator);
      }

      gigArtistInfo.style.display = "block";
      gigArtistInfo.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text-muted);font-size:0.9rem;">Loading...</div>';

      try {
        const modalData = await fetchModalData(gig.id, 'venue', venueId);
        const result = await renderGigModal(modalData, {
          onClose: () => modal.classList.add('hidden'),
          onCountersign: (cid) => window._doCountersign && window._doCountersign(cid),
          onUploadVenueContractPdf: (gigId, vid) => { /* handled via _uploadVenueGigPdf */ },
        });
        modalTitle.textContent = "Gig Pending — Contract";
        gigArtistInfo.innerHTML = result.html;
        // Append actions row
        const actionsRow = document.createElement('div');
        actionsRow.id = 'gigModalActionsRow';
        actionsRow.innerHTML = result.actionsHtml;
        gigArtistInfo.appendChild(actionsRow);
      } catch(e) {
        console.error('Venue pending contract modal error:', e);
        gigArtistInfo.innerHTML = `<p style="color:#ef4444;padding:12px;">Failed to load contract details: ${e.message}</p>`;
      }

    } else if (gig.id && gig.status === "open") {
      // OPEN GIG - EDIT MODE (or read-only if past)
      // For multi-slot: if any slot has activity (booked or any contract
      // state), show booked view rather than the editable form. The
      // 'awaiting_venue_contract' state was previously missing and would
      // wrongly land in the editable path → templates picker would
      // appear → applying a template would clobber the slot the artist
      // just signed for.
      const _hasBookedSlot = (gig.slots || []).some(s =>
        s.status === 'booked' || s.status === 'pending_contract' ||
        s.status === 'awaiting_venue_contract'
      );
      if (_hasBookedSlot) {
        await _showBookedGigModal(gig, isPastGig, modalTitle, gigArtistInfo, deleteBtn, saveBtn, cancelGigBtn);
        modal.classList.remove("hidden");
        return;
      }

      _captureRecurringSnapshot(); // snapshot before any form fields are set

      if (isPastGig) {
        // Past gig - always use slot-based view
        await _showBookedGigModal(gig, isPastGig, modalTitle, gigArtistInfo, deleteBtn, saveBtn, cancelGigBtn);
        modal.classList.remove("hidden");
        return;

      } else {
        // Current or future gig - normal edit mode
        
        // Show warning if gig has already started today
        if (isGigStartedToday(gig)) {
          gigArtistInfo.style.display = "block";
          gigArtistInfo.innerHTML = `
            <div style="margin-bottom: 16px; padding: 14px; background: rgba(75, 85, 99, 0.2); border: 1px solid rgba(75, 85, 99, 0.4); border-radius: 8px;">
              <p style="color: #9ca3af; margin: 0; line-height: 1.5; font-size: 0.9rem;">
                <strong>⏰ This gig has already started.</strong> It can no longer be booked by artists.
              </p>
            </div>
          ` + (gigArtistInfo.innerHTML || '');
        }
        
        modalTitle.textContent = "Edit Gig";

        // Show Templates picker here — this branch fires when the gig
        // is `open` AND NO slot is in flight (no 'booked', no
        // 'pending_contract', no 'awaiting_venue_contract'). Applying
        // a template only overwrites unbooked slot config, so it's
        // safe. Once any slot moves into a contract flow we fall into
        // openBookedGigEdit instead, which keeps the row hidden.
        const _tplRowEdit = document.getElementById('gigTemplatesRow');
        if (_tplRowEdit) _tplRowEdit.style.display = 'flex';

        // Show the modal-section
        const modalSection = document.querySelector('.modal-section');
        if (modalSection) {
          modalSection.style.display = "block";
        }

        const _bs = window.venueBlinkSettings || {};

        // Waitlist banner — show when waitlist is active (takes priority over blast banner)
        const existingWlBanner = document.getElementById('venue-waitlist-banner');
        if (existingWlBanner) existingWlBanner.remove();
        if (gig.has_active_waitlist) {
          // Fetch waitlist to show artist name
          let wlBannerHtml = '';
          try {
            const wlRes = await fetch(`/api/venues/${gig.venue_id}/gigs/${gig.id}/waitlist`, { credentials: 'include' });
            if (wlRes.ok) {
              const wlList = await wlRes.json();
              if (wlList && wlList.length > 0) {
                const topArtist = wlList[0];
                const offerActive = topArtist.offer_sent && topArtist.offer_expires_at && _utcMs(topArtist.offer_expires_at) > Date.now();
                const remaining = wlList.length;
                wlBannerHtml = `
                  <p style="margin:0;font-size:0.9rem;font-weight:700;color:#a78bfa;">⏳ WAITLIST IN PROGRESS (${remaining} artist${remaining !== 1 ? 's' : ''})</p>
                  <p style="margin:6px 0 0;font-size:0.82rem;color:#c4b5fd;line-height:1.5;">
                    ${offerActive
                      ? `<strong><a href="/app/artist-profile.html?artist_id=${topArtist.artist_id}" target="_blank" style="color:#c4b5fd;">${esc(topArtist.artist_name)}</a></strong> was offered this gig and has ${(() => { try { /* TZ FIX (Jun 2026): offer_expires_at is stored by SQLite's datetime() in UTC with no offset suffix. Parsing the raw string makes the browser treat it as LOCAL time → off by N hours = venue's UTC offset (e.g. PST shows '31 hours' instead of '24'). Append 'Z' to force UTC parse. */ const _raw = topArtist.offer_expires_at; const _exp = _raw ? new Date(String(_raw).replace(' ', 'T').replace(/Z?$/, 'Z')) : null; if (_exp && !isNaN(_exp)) { const _mins = Math.round((_exp - new Date()) / 60000); if (_mins <= 0) return 'time running out'; if (_mins < 60) return `${_mins} minutes`; /* 2026-11-25: was `${_hrs} hours`, which on a week-long window told the venue the act had "167 hours to respond". One speller, in gf-lineup-row.js, shared with the offer email. */ const _hrs = Math.round(_mins / 60); return (window.gfLineupRow && window.gfLineupRow.remainingText) ? window.gfLineupRow.remainingText(_mins / 60) : `${_hrs} hour${_hrs !== 1 ? 's' : ''}`; } return (_gs => (_gs - new Date()) / 3600000 <= 36 ? '2 hours' : '24 hours')(new Date(gig.date + 'T' + (gig.start_time || '00:00'))); } catch(_) { return '24 hours'; } })()} to respond.`
                      : `<strong><a href="/app/artist-profile.html?artist_id=${topArtist.artist_id}" target="_blank" style="color:#c4b5fd;">${esc(topArtist.artist_name)}</a></strong> is 1st on the waitlist and will be contacted.`}
                    ${remaining > 1 ? ` ${remaining - 1} more artist${remaining - 1 !== 1 ? 's' : ''} waiting after them.` : ''}
                    ${(() => {
                      const _cb = (_bs || {}).cancelled_blast;
                      const _blastAll = _cb && _cb.blast_all_enabled;
                      const _radius = (_cb && _cb.blast_all_radius) || 20;
                      return _blastAll
                        ? `If no waitlisted artist books, a blast will go to your preferred artists and all artists within a <strong>${_radius} mile</strong> radius.`
                        : `If no waitlisted artist books, a blast will go to your preferred artists.`;
                    })()}
                  </p>
                `;
              }
            }
          } catch(_we) {}
          if (!wlBannerHtml) {
            const _cb2 = (_bs || {}).cancelled_blast;
            const _blastAll2 = _cb2 && _cb2.blast_all_enabled;
            const _radius2 = (_cb2 && _cb2.blast_all_radius) || 20;
            const _blastTxt = _blastAll2
              ? `a blast will go to your preferred artists and all artists within a <strong>${_radius2} mile</strong> radius`
              : `a blast will go to your preferred artists`;
            wlBannerHtml = `<p style="margin:0;font-size:0.9rem;font-weight:700;color:#a78bfa;">⏳ WAITLIST IN PROGRESS</p>
              <p style="margin:6px 0 0;font-size:0.82rem;color:#c4b5fd;line-height:1.5;">Waitlisted artists are being contacted. If no one books, ${_blastTxt} per your Email Center settings.</p>`;
          }
          const wlBanner = document.createElement('div');
          wlBanner.id = 'venue-waitlist-banner';
          wlBanner.style.cssText = 'margin:0 0 16px 0;padding:14px 16px;background:rgba(139,92,246,0.15);border:1px solid rgba(139,92,246,0.5);border-radius:8px;';
          wlBanner.innerHTML = wlBannerHtml;
          modalSection.insertAdjacentElement('beforebegin', wlBanner);
        }

        /* Who said they can play this date (2026-11-21).
         *
         * The owner: *"i suppose clicking the gig bubble should also show
         * the current results of the gig, like our waitlist view, so user
         * can get an idea of who has responded and is available."*
         *
         * Mounted here, in the OPEN-gig edit path, because that is the
         * state availability exists in -- the shared `renderGigModal`
         * carries the same panel for the booked and pending-contract
         * views, but the venue calendar never routes an open gig through
         * it. One renderer either way: `_gmMountVenueRoster` in
         * gig-modal.js draws it and owns the Pick / Unpick buttons.
         *
         * Pick / Unpick sit on this panel rather than only on the Line-up
         * tab on purpose. The owner, same message: *"not sure how this is
         * gonna work with 50 gigs etc...need to think about how the user
         * can easily bounce around days and select/deselect artist from
         * show to show"*. The venue already navigates by day -- it clicked
         * a bubble to get here -- so the calendar IS that navigation, and
         * the tab stays the across-the-calendar view where Finalize lives.
         */
        const _existingRoster = document.getElementById('venue-gig-roster');
        if (_existingRoster) _existingRoster.remove();
        if (typeof window._gmMountVenueRoster === 'function') {
          const _rosterBox = document.createElement('div');
          _rosterBox.id = 'venue-gig-roster';
          _rosterBox.style.cssText = 'margin:0 0 16px 0;';
          modalSection.insertAdjacentElement('beforebegin', _rosterBox);
          // Not awaited: the panel fills itself in and the rest of the
          // edit form must not wait on a second request to render.
          window._gmMountVenueRoster(_rosterBox, gig.id, gig.venue_id);
        }

        // Blast/notification banner — content driven by last_notification_key + Email Center settings
        const existingBlastBanner = document.getElementById('venue-blast-banner');
        if (existingBlastBanner) existingBlastBanner.remove();

        // Skip the blast banner entirely for held gigs (Jun 2026).
        // The Hold-management panel is the primary surface; showing
        // 'Next Blast: 1 week' alongside it implies blasts will fire,
        // but the hold-skip logic in scheduler.py specifically
        // excludes hold_status active/exhausted from blast queries.
        // The banner naturally returns once the venue releases the
        // hold (hold_status → NULL).
        // 2026-11-20: drafts too, for the reason written just above about
        // held gigs. Both scheduler sweeps now carry
        // `gig_visibility.published_sql`, so no blast fires for an
        // unpublished gig -- and "Next scheduled blast: 36 hours notice"
        // on one is false in exactly the way that comment describes. The
        // banner returns the moment it is published.
        // 2026-11-21: and a venue that books its own line-up. "Next
        // scheduled blast: 1 week notice" promises an email that no
        // longer fires -- `process_open_gig_notifications` and
        // `process_radius_blast` both skip these venues now, and
        // `fire_cancelled_gig_blast` returns early -- so the banner would
        // be describing a sweep that has been gated off. Same shape as
        // the draft case directly below: the statement was false in
        // exactly the way these comments keep describing.
        if (gig.hold_status === 'active' || gig.hold_status === 'exhausted'
            || Number(gig.is_draft) === 1
            || Number(gig.venue_books) === 1) {
          // Fall through past the blast-banner section entirely.
        } else {

        const _nk = gig.last_notification_key;
        // Calculate HOURS until gig start — match how the scheduler fires (by start time, not midnight)
        const _gigStartTime = gig.start_time || '19:00';
        const [_sh, _sm] = _gigStartTime.split(':').map(Number);
        const _gigStart = new Date(gig.date + 'T00:00:00');
        _gigStart.setHours(_sh, _sm, 0, 0);
        const _hoursUntil = (_gigStart - new Date()) / 3600000; // hours from now until gig start

        // Determine what banner to show
        let _bannerTitle = null, _bannerBody = null, _bannerColor = '#a78bfa', _bannerBg = 'rgba(99,91,255,0.1)', _bannerBorder = 'rgba(99,91,255,0.3)';

        // Helper: find the next scheduled blast for this gig based on hoursUntil
        // firedKey: the notification_key that already fired — exclude it and anything more urgent
        function _findNextBlast(hoursUntil, firedKey) {
          function _toH(val, unit) { return unit==='hours' ? val : unit==='days' ? val*24 : val*7*24; }
          function _lbl(val, unit) { return unit==='hours' ? `${val} hour${val!==1?'s':''}` : unit==='days' ? `${val} day${val!==1?'s':''}` : `${val} week${val!==1?'s':''}`; }
          const _ord = ['open_gig_36h','open_gig_1w','open_gig_2w','open_gig_4w'];
          // Threshold (hours-before-gig) of the blast that already fired.
          // Blasts fire in order: 4w (672h) → 2w (336h) → 1w (168h) → 36h
          // as hoursUntil decreases. So the NEXT scheduled blast must have
          // a SMALLER threshold than the one that already fired (it will
          // fire later, closer to the gig). Bug fix (Jun 2026): the old
          // filter used `> _firedH`, which excluded every remaining blast
          // and made the banner say "no further blasts scheduled" even
          // when 1-week / 36-hour were enabled and pending.
          const _firedSettings = firedKey && _bs[firedKey];
          const _firedH = _firedSettings ? _toH(_firedSettings.time_value||1, _firedSettings.time_unit||'weeks') : Infinity;
          const _th = _ord.filter(k => _bs[k] && _bs[k].enabled)
            .map(k => ({key:k, wh:_toH(_bs[k].time_value||1,_bs[k].time_unit||'weeks'), label:_lbl(_bs[k].time_value||1,_bs[k].time_unit||'weeks')}))
            .filter(t => t.wh < _firedH) // only blasts that fire AFTER the one that already fired
            .sort((a,b) => a.wh-b.wh);
          // From the remaining enabled blasts, pick the one with the LARGEST
          // threshold still less than the current hoursUntil — that's the
          // one that fires next (soonest in time from now).
          let next = null;
          for (let i=_th.length-1;i>=0;i--) { if (_th[i].wh < hoursUntil) { next=_th[i]; break; } }
          return next; // null = no more blasts scheduled
        }

        // Returns radius blurb if blast_all is enabled for this key
        function _radiusBlurb(key) {
          const _s = _bs[key];
          if (!_s || !_s.blast_all_enabled) return '';
          const _r = _s.blast_all_radius || 20;
          return ` and all artists within <strong>${_r} miles</strong>`;
        }

        const _sentLabels = {
          'open_gig_4w':     { icon: '📅', title: '4-Week Notice Sent', amber: false },
          'open_gig_2w':     { icon: '📅', title: '2-Week Notice Sent', amber: false },
          'open_gig_1w':     { icon: '⏰', title: '1-Week Notice Sent', amber: true  },
          'open_gig_36h':    { icon: '⚡', title: '36-Hour Blast Sent', amber: true  },
          'radius_blast':    { icon: '⚡', title: 'Radius Blast Sent',  amber: true  },
          'cancelled_blast': { icon: '🔄', title: 'Cancellation Blast Sent', amber: true },
          'new_gig_blast':   { icon: '⚡', title: 'New Gig Blast Sent', amber: true  },
        };

        if (_nk && _sentLabels[_nk]) {
          const _sl = _sentLabels[_nk];
          _bannerColor = _sl.amber ? '#f59e0b' : '#10b981';
          _bannerBg    = _sl.amber ? 'rgba(245,158,11,0.1)' : 'rgba(16,185,129,0.1)';
          _bannerBorder= _sl.amber ? 'rgba(245,158,11,0.4)' : 'rgba(16,185,129,0.4)';
          _bannerTitle = `${_sl.icon} ${_sl.title}`;
          // Find next upcoming blast
          const _nextB = _findNextBlast(_hoursUntil, _nk);
          // Resolve the "and all artists within N miles" blurb based on
          // which blast key actually fired:
          //   - open_gig_36h / open_gig_1w → consult their own row in
          //     venue_email_notifications (blast_all_enabled + radius)
          //   - new_gig_blast / radius_blast → these are venue-triggered
          //     wide blasts; the venue's saved 'radius_blast' settings
          //     describe their typical reach. Use those as the proxy
          //     for blurb wording.
          //   - cancelled_blast → consult its own row (independent toggle)
          // Without this mapping, new_gig_blast fell through to an empty
          // blurb and the message read "Preferred artists were notified"
          // even when blast_all_enabled=1 → the radius cohort was missed
          // from the recap.
          let _radiusKey = null;
          if (_nk === 'open_gig_36h' || _nk === 'open_gig_1w') _radiusKey = _nk;
          else if (_nk === 'new_gig_blast' || _nk === 'radius_blast') _radiusKey = 'radius_blast';
          else if (_nk === 'cancelled_blast') _radiusKey = 'cancelled_blast';
          const _sentRadius = _radiusKey ? _radiusBlurb(_radiusKey) : '';
          const _freqNote = _sentRadius ? ' Frequency limitations and Preferred Status are not in effect.' : '';
          // Per-send recipient count from gig_email_log.recipient_count.
          // Surfaced by the backend as last_notification_recipient_count
          // alongside last_notification_key — bolded so the venue can
          // see at a glance how many artists actually got the blast.
          const _rcpt = Number(gig.last_notification_recipient_count || 0);
          const _rcptStr = _rcpt > 0 ? ` <strong>${_rcpt} artist${_rcpt === 1 ? '' : 's'}</strong> received the email.` : '';
          const _whoNotified = `Preferred artists${_sentRadius} were notified.${_freqNote}${_rcptStr}`;
          if (_nextB) {
            _bannerBody = `${_whoNotified} Next scheduled blast: <strong>${_nextB.label} notice</strong> — will fire automatically if this gig is still open.`;
          } else {
            _bannerBody = `${_whoNotified} No further automated blast emails are scheduled for this gig.`;
          }
        } else if (gig.is_blast_open) {
          // Blast token set but notification_key not recognized
          const _nextB2 = _findNextBlast(_hoursUntil, _nk);
          _bannerTitle = '⚡ Blast Sent';
          _bannerBody = _nextB2
            ? `Artists were notified. Next scheduled blast: <strong>${_nextB2.label} notice</strong>.`
            : 'Artists were notified. No further automated blasts scheduled.';
          _bannerColor = '#f59e0b'; _bannerBg = 'rgba(245,158,11,0.1)'; _bannerBorder = 'rgba(245,158,11,0.4)';
        } else {
          // No notification fired yet — find the NEXT blast that will fire.
          // Compare in HOURS against actual gig start time (how the scheduler works).
          function _toHours(val, unit) {
            if (unit === 'hours') return val;
            if (unit === 'days')  return val * 24;
            return val * 7 * 24;
          }
          function _fmtLabel(val, unit) {
            if (unit === 'hours') return `${val} hour${val !== 1 ? 's' : ''}`;
            if (unit === 'days')  return `${val} day${val !== 1 ? 's' : ''}`;
            return `${val} week${val !== 1 ? 's' : ''}`;
          }
          const _keys = ['open_gig_36h', 'open_gig_1w', 'open_gig_2w', 'open_gig_4w'];
          const _keyMeta = {
            'open_gig_36h': { emoji: '⚡', col: '#f59e0b', bg: 'rgba(245,158,11,0.1)', border: 'rgba(245,158,11,0.4)' },
            'open_gig_1w':  { emoji: '⏰', col: '#f59e0b', bg: 'rgba(245,158,11,0.1)', border: 'rgba(245,158,11,0.4)' },
            'open_gig_2w':  { emoji: '📅', col: '#10b981', bg: 'rgba(16,185,129,0.1)', border: 'rgba(16,185,129,0.4)' },
            'open_gig_4w':  { emoji: '📅', col: '#10b981', bg: 'rgba(16,185,129,0.1)', border: 'rgba(16,185,129,0.4)' },
          };
          // Build sorted threshold list (ascending hours)
          const _thresholds = _keys
            .filter(k => _bs[k] && _bs[k].enabled)
            .map(k => ({ key: k, wh: _toHours(_bs[k].time_value || 1, _bs[k].time_unit || 'weeks') }))
            .sort((a, b) => a.wh - b.wh);

          // Find largest threshold LESS THAN hoursUntil = next blast to fire as time counts down.
          // A blast can only fire if hoursUntil is STILL ABOVE that threshold.
          // If hoursUntil is already below ALL thresholds, every blast window has passed
          // without firing — show a warning instead of a "coming soon" notice.
          let _nextKey = null;
          for (let _ti = _thresholds.length - 1; _ti >= 0; _ti--) {
            if (_thresholds[_ti].wh < _hoursUntil) { _nextKey = _thresholds[_ti].key; break; }
          }

          // Determine the smallest threshold (most urgent blast)
          const _smallestThreshold = _thresholds.length > 0 ? _thresholds[0] : null;
          const _insideAllWindows = _smallestThreshold && _hoursUntil <= _smallestThreshold.wh;

          if (_insideAllWindows && !_nextKey && _hoursUntil >= 0) {
            // We are past the point where any scheduled blast would fire.
            // The scheduler already missed this window — warn the venue.
            const _missedLabel = _fmtLabel(_smallestThreshold ? (_bs[_smallestThreshold.key].time_value || 1) : 36, _smallestThreshold ? (_bs[_smallestThreshold.key].time_unit || 'hours') : 'hours');
            _bannerTitle = '⚠️ Blast Window Passed';
            _bannerBody = `The automated <strong>${_missedLabel}</strong> blast window has already passed without firing. Use <strong>Email Center</strong> to manually blast this gig to artists now.`;
            _bannerColor = '#ef4444'; _bannerBg = 'rgba(239,68,68,0.08)'; _bannerBorder = 'rgba(239,68,68,0.3)';
          } else if (_nextKey && _hoursUntil >= 0) {
            const _s = _bs[_nextKey];
            const _m = _keyMeta[_nextKey];
            const _label = _fmtLabel(_s.time_value || 1, _s.time_unit || 'weeks');
            _bannerTitle = `${_m.emoji} Next Blast: ${_label} notice`;
            const _upcomingRadius = (_nextKey === 'open_gig_36h' || _nextKey === 'open_gig_1w') ? _radiusBlurb(_nextKey) : '';
            const _upcomingWho = `preferred artists${_upcomingRadius}`;
            const _upcomingFreq = _upcomingRadius ? ' Frequency limitations and Preferred Status will not be in effect.' : '';
            _bannerBody = `This gig will trigger your <strong>${_label}</strong> Email Center blast — ${_upcomingWho} will be emailed automatically when the time comes.${_upcomingFreq}`;
            _bannerColor = _m.col; _bannerBg = _m.bg; _bannerBorder = _m.border;
          }
        }

        if (_bannerTitle && !gig.has_active_waitlist) {
          const blastBanner = document.createElement('div');
          blastBanner.id = 'venue-blast-banner';
          blastBanner.style.cssText = `margin: 0 0 16px 0; padding: 12px 16px; background: ${_bannerBg}; border: 1px solid ${_bannerBorder}; border-radius: 8px;`;
          blastBanner.innerHTML = `
            <p style="margin: 0; font-size: 0.88rem; font-weight: 700; color: ${_bannerColor};">${_bannerTitle}</p>
            <p style="margin: 5px 0 0; font-size: 0.8rem; color: ${_bannerColor}; opacity: 0.85; line-height: 1.5;">${_bannerBody}</p>
          `;
          modalSection.insertAdjacentElement('beforebegin', blastBanner);
        }
        } // closes the `else` branch for non-hold gigs (Jun 2026 hold-skip)

        // Show all input fields
        gigInputFields.forEach(field => field.style.display = "flex");
        
        // Set date field
        if (gigDateInput) {
          gigDateInput.textContent = formatDateForDisplay(gig.date);
        }
        
        // v97: Show recurring options when editing a recurring gig.
        // Jul 1 2026 (revised v=231): a gig is treated as part of a
        // LIVE series only if it has at least one sibling within a
        // reasonable interval window — otherwise "editing this gig's
        // recurring settings affects the series" is misleading because
        // the series pattern is broken (gaps, orphans, singleton tails).
        //
        // Window rule: sibling must be within `interval_weeks * 2`
        // weeks in either direction. For weekly series (interval=1)
        // that's a 14-day window on each side, which covers the normal
        // one-skip case (venue cancelled just one occurrence). Two full
        // intervals missing → the series is effectively broken and each
        // survivor should render as standalone.
        //
        // Example the user hit: gig 545 (Aug 8) had gig 540 (Jul 4) as
        // its only sibling — 35 days apart in a weekly series. Both
        // are now treated as standalone until the venue rebuilds a
        // proper series around them.
        const recurringBlock = document.getElementById("recurringBlock");
        const _venueGigsForSeriesCheck = (typeof venueGigsCache !== 'undefined' && Array.isArray(venueGigsCache)) ? venueGigsCache : [];
        let _isPartOfLiveSeries = false;
        if (gig.recurring_group_id) {
          const _thisDate = gig.date ? new Date(gig.date + 'T00:00:00') : null;
          const _intervalWeeks = Math.max(1, parseInt(gig.recurring_interval_weeks || 1, 10) || 1);
          const _windowMs = _intervalWeeks * 2 * 7 * 24 * 60 * 60 * 1000;
          const _nearbySiblings = _thisDate
            ? _venueGigsForSeriesCheck.filter(g => {
                if (!g || g.recurring_group_id !== gig.recurring_group_id) return false;
                if (g.id === gig.id) return false;
                if (!g.date) return false;
                const _d = new Date(g.date + 'T00:00:00');
                return Math.abs(_d - _thisDate) <= _windowMs;
              }).length
            : 0;
          _isPartOfLiveSeries = _nearbySiblings > 0;
        }
        if (_isPartOfLiveSeries) {
          // Show recurring checkbox row but keep it checked and disabled
          const recurringRow = document.querySelector('.modal-row:has(#recurringGig)');
          if (recurringRow) {
            recurringRow.style.display = "flex";
          }
          recurringCheckbox.checked = true;
          recurringCheckbox.disabled = false; // Allow unchecking to detach from series
          recurringOptions.style.display = "block";
          
          // Pre-fill recurring options from gig data
          document.getElementById('recurWeeks').value = gig.recurring_interval_weeks || 1;
          
          // Set selected days — fall back to gig's actual day of week if none stored
          const selectedDaysRaw = gig.recurring_days_of_week || '';
          const selectedDays = selectedDaysRaw ? selectedDaysRaw.split(',') : [];
          document.getElementById('daySun').checked = selectedDays.includes('0');
          document.getElementById('dayMon').checked = selectedDays.includes('1');
          document.getElementById('dayTue').checked = selectedDays.includes('2');
          document.getElementById('dayWed').checked = selectedDays.includes('3');
          document.getElementById('dayThu').checked = selectedDays.includes('4');
          document.getElementById('dayFri').checked = selectedDays.includes('5');
          document.getElementById('daySat').checked = selectedDays.includes('6');
          // If no days stored, auto-check the day this gig falls on
          if (!selectedDaysRaw.trim()) {
            const _gigDate = new Date(gig.date + 'T00:00:00');
            const _dayMap = ['daySun','dayMon','dayTue','dayWed','dayThu','dayFri','daySat'];
            const _dayEl = document.getElementById(_dayMap[_gigDate.getDay()]);
            if (_dayEl) _dayEl.checked = true;
          }
          
          // 2026-09-10: on Edit, always show the series end as an
          // ABSOLUTE date rather than the historical "N weeks" count
          // the user picked at create time. That number silently
          // becomes meaningless as time passes — "12 weeks" on
          // creation, but 8 weeks later the user reads "12" and
          // thinks the series is 12 more weeks (backend actually
          // extends N from today when they save, doubling the
          // confusion). Absolute date doesn't drift.
          //
          // Compute the effective end date from the cache: the
          // latest date across every gig in this recurring_group_id
          // that hasn't already passed. Count of upcoming = "gigs
          // remaining". Both drive a summary line the venue can
          // read at a glance.
          const _grpId = gig.recurring_group_id;
          const _today = new Date(); _today.setHours(0, 0, 0, 0);
          const _seriesGigs = (venueGigsCache || []).filter(g => g.recurring_group_id === _grpId);
          const _upcomingGigs = _seriesGigs.filter(g => {
            const d = new Date(g.date + 'T00:00:00');
            return d >= _today;
          });
          const _lastDateIso = _seriesGigs
            .map(g => g.date)
            .filter(Boolean)
            .sort()
            .slice(-1)[0]  // last item after ascending sort
            || gig.recurring_end_by_date
            || gig.date;
          const _gigsRemaining = _upcomingGigs.length;

          // Force endType='by' so the date picker is the one visible
          // control. Hide the "After N weeks" row entirely on Edit —
          // absolute date is unambiguous.
          document.querySelectorAll('input[name="endType"]').forEach(radio => {
            radio.checked = (radio.value === 'by');
          });
          endAfterInput.disabled = true;
          endByInput.disabled = false;
          endByInput.value = _isoToDisp(_lastDateIso);
          // Hide the "After N weeks" option row on Edit — only the
          // "By [date]" row makes sense once a series exists.
          const _endAfterOption = endAfterInput.closest('.recur-end-option');
          if (_endAfterOption) _endAfterOption.style.display = 'none';
          const _endOrSep = document.querySelector('#recurringOptions .recur-or-sep');
          if (_endOrSep) _endOrSep.style.display = 'none';
          // Also hide the "By" pill label — with the alternative gone
          // the picker + a "Series ends" label are enough. Keep the
          // radio in the DOM so the endType read still works.
          const _endByPill = endByInput.closest('.recur-end-option')?.querySelector('.end-pill');
          if (_endByPill) _endByPill.style.display = 'none';

          // Format the end date for the summary blurb.
          const _endDateLabel = (function () {
            const m = String(_lastDateIso || '').match(/^(\d{4})-(\d{2})-(\d{2})/);
            if (!m) return '';
            const d = new Date(+m[1], +m[2] - 1, +m[3]);
            return d.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' });
          })();

          // Series indicator: state + summary + edit-intent hint.
          gigArtistInfo.style.display = "block";
          gigArtistInfo.innerHTML = `
            <div style="padding: 12px; background: rgba(124, 107, 255, 0.15); border: 1px solid rgba(124, 107, 255, 0.3); border-radius: 8px; margin-bottom: 16px;">
              <div style="font-size: 0.875rem; color: #a78bfa; font-weight: 500; text-align: center;">
                🔁 This gig is part of a recurring series
              </div>
              <div style="font-size: 0.78rem; color: #c4b5fd; margin-top: 6px; text-align: center;">
                Currently ends <strong>${_endDateLabel || '—'}</strong> · <strong>${_gigsRemaining}</strong> gig${_gigsRemaining === 1 ? '' : 's'} remaining
              </div>
              <div style="font-size: 0.72rem; opacity: 0.75; margin-top: 8px; text-align: center; color: #ddd6fe;">
                Change the end date above to extend or trim the series. Booked gigs are preserved either way.
              </div>
            </div>
          `;
        } else {
          // Non-recurring gig — hide the recurring options panel but SHOW the checkbox
          // so the user can opt to make it recurring
          const recurringBlock2 = document.getElementById("recurringBlock");
          if (recurringBlock2) recurringBlock2.style.display = "none";
          const recurringRow2 = document.querySelector('.modal-row:has(#recurringGig)');
          if (recurringRow2) recurringRow2.style.display = "flex";
          if (recurringCheckbox) { recurringCheckbox.checked = false; recurringCheckbox.disabled = false; }
          if (recurringOptions) recurringOptions.style.display = "none";
          // Clear stale end type values from a previous modal open
          resetEndType();
          endAfterInput.value = '';
          endByInput.value = '';
          // Clear any leftover series banner from previous modal open
          gigArtistInfo.innerHTML = "";
          gigArtistInfo.style.display = "none";
        }
        
        titleInput.value = gig.title || "";
        notesInput.value = gig.notes || "";
        
        artistTypeInput.value = gig.artist_type || "";

        // Per-slot artist type: styles/lineup hidden at modal level
        
        // Populate slot builder for multi-slot gigs (all new gigs)
        resetSlotBuilder();
        const slotBuilder = document.getElementById('slotBuilder');
        if (slotBuilder) {
          slotBuilder.style.display = 'block';
          // Load slots with per-slot artist type data
          try {
            const slots = gig.slots || await api(`/api/gigs/${gig.id}/slots`);
            slots.forEach(s => { if (s.id == null && s.slot_id != null) s.id = s.slot_id; });
            if (slots && slots.length > 0) {
              for (const slot of slots) {
                const _pp = _payParts(slot.pay);
                const payD = _pp.dollars, payC = _pp.cents;
                addSlotRow(slot.start_time, slot.end_time, payD, payC,
                           slot.artist_type || '',
                           slot.band_formats || '',
                           slot.styles || '',
                           slot.deal_type || 'flat',
                           slot.door_pct || 0,
                           slot.guarantee_cents || 0,
                           slot.apply_override ? 1 : 0,
                           (slot.requires_equipment === 1 || slot.requires_equipment === true) ? true : (slot.requires_equipment === 0 || slot.requires_equipment === false ? false : null),
                           slot.repertoire || gig.repertoire || '');
              }
            }
          } catch(e) {
            console.error('Failed to load slots for edit:', e);
            addSlotRow();
          }
        } else if (slotBuilder) {
          // Even non-multi-slot gigs get the slot builder now
          slotBuilder.style.display = 'block';
          addSlotRow('', '', '', '', gig.artist_type || '', gig.band_formats || '', gig.styles || '',
                     'flat', 0, 0, 0, null, gig.repertoire || '');
        }

        // Styles/lineup now handled per-slot (populated in addSlotRow above)
        
        // In-progress check: if the gig has started but not ended, hide Save Changes
        // and Delete Gig — editing or deleting a gig that's currently happening is
        // wrong (artist mid-set, mid-set-list emails would be confusing). Same logic
        // applies to both booked and open gigs.
        const _editInProgress = isGigStartedToday(gig) && !isGigEndPassed(gig);
        if (_editInProgress) {
          deleteBtn.classList.add("hidden");
          deleteBtn.style.display = "none";
          saveBtn.style.display = "none";
          modalTitle.textContent = "Gig In Progress";
          if (gigArtistInfo) {
            gigArtistInfo.style.display = "block";
            gigArtistInfo.innerHTML = '<div style="margin-top:12px;padding:12px 14px;background:rgba(75,85,99,0.2);border:1px solid rgba(75,85,99,0.4);border-radius:8px;"><p style="color:#9ca3af;margin:0;font-size:0.9rem;"><strong>⏰ This gig is in progress.</strong> Edit and delete actions are unavailable while the gig is running.</p></div>';
          }
        } else {
          deleteBtn.classList.remove("hidden");
          deleteBtn.style.display = ""; // Clear inline style
          deleteBtn.textContent = "Delete Gig";
          saveBtn.style.display = "block";
          saveBtn.textContent = "Save Changes";
          saveBtn.disabled = false;
        }
        if (cancelGigBtn) {
          cancelGigBtn.textContent = "Close";
        }
        // Everything else in the modal, swept (see
        // `_lockGigModalIfUnderway`). The three branches above hide the
        // buttons they own; this covers the ones nobody owns.
        _lockGigModalIfUnderway();
      }

    } else {
      // NEW GIG - CREATE MODE
      modalTitle.textContent = "Create Gig";
      // Templates UI is create-mode-only (sits in the modal header — see
      // the project reference doc / venue-create-gigs.html header block).
      const _tplRow = document.getElementById('gigTemplatesRow');
      if (_tplRow) _tplRow.style.display = 'flex';

      // Always remove blast banner when opening in create mode
      const existingBlastBanner = document.getElementById('venue-blast-banner');
      if (existingBlastBanner) existingBlastBanner.remove();
      
      // Show the modal-section
      const modalSection = document.querySelector('.modal-section');
      if (modalSection) {
        modalSection.style.display = "block";
      }
      
      // Show all input fields
      gigInputFields.forEach(field => field.style.display = "flex");
      
      // Set date field
      if (gigDateInput) {
        gigDateInput.textContent = formatDateForDisplay(gig.date);
      }
      
      // Ensure recurring checkbox row is visible for new gigs
      const recurringRow = document.querySelector('.modal-row:has(#recurringGig)');
      if (recurringRow) {
        recurringRow.style.display = "flex";
      }
      
      titleInput.value = "";
      notesInput.value = "";
      
      // Artist type now per-slot; keep hidden global for compat
      artistTypeInput.value = "";
      
      // Reset slot builder and show with default Slot 1
      resetSlotBuilder();
      const slotBuilder = document.getElementById('slotBuilder');
      if (slotBuilder) {
        slotBuilder.style.display = 'block';
        addSlotRow(); // Add default Slot 1
      }

      
      // v93: Reset recurring options
      recurringCheckbox.checked = false;
      recurringOptions.style.display = "none";
      document.getElementById('recurWeeks').value = '1';
      
      // Uncheck all days
      document.getElementById('dayMon').checked = false;
      document.getElementById('dayTue').checked = false;
      document.getElementById('dayWed').checked = false;
      document.getElementById('dayThu').checked = false;
      document.getElementById('dayFri').checked = false;
      document.getElementById('daySat').checked = false;
      document.getElementById('daySun').checked = false;

      // Auto-check the day of week this gig falls on
      if (gigDate) {
        const dayMap = ['daySun','dayMon','dayTue','dayWed','dayThu','dayFri','daySat'];
        const dayEl = document.getElementById(dayMap[gigDate.getDay()]);
        if (dayEl) dayEl.checked = true;
      }

      resetEndType();
      endAfterInput.value = '';
      endByInput.value = '';


      // HIDE delete button for CREATE mode
      deleteBtn.classList.add("hidden");
      deleteBtn.style.display = "none"; // Force hide with inline style too
      
      saveBtn.style.display = "block";
      saveBtn.textContent = "Create Gig";
      saveBtn.disabled = false;
      if (cancelGigBtn) {
        cancelGigBtn.textContent = "Close";
      }
    }
  
    modal.classList.remove("hidden");

    // Unsaved-changes guard. Snapshot the initial form state then flip
    // a dirty flag on any input/change inside the modal. The Close-button
    // handler reads this flag and prompts via showConfirm before closing.
    // Modes that should NOT prompt (the read-only past-event view, the
    // cancelled / in-progress / pending-approval views) are handled by
    // skipping the listener setup — `window._gigModalEditable` is set
    // by those branches before the modal opens.
    try {
      window._gigModalDirty = false;
      // Take a delayed snapshot so any post-display population finishes.
      // We don't compare values explicitly — any user-driven input/change
      // event flips dirty=true. Programmatic mutations during open are
      // squelched by a brief grace window.
      window._gigModalOpenedAt = Date.now();
      // Idempotent: only bind once. The same modal element survives across
      // open/close cycles.
      if (modal && !modal._gfDirtyBound) {
        const _markDirty = (e) => {
          // Ignore events fired during the open animation / population.
          if (Date.now() - (window._gigModalOpenedAt || 0) < 250) return;
          // Skip noisy events from elements we don't track as user edits.
          if (e.target && e.target.closest && e.target.closest('[data-skip-dirty]')) return;
          window._gigModalDirty = true;
        };
        modal.addEventListener('input',  _markDirty, true);
        modal.addEventListener('change', _markDirty, true);
        modal.addEventListener('click', (e) => {
          // Add Slot / Remove Slot / pill toggles are user edits too.
          const t = e.target.closest && e.target.closest('#addSlotBtn, .remove-slot-btn, .slot-pill, .slot-door-toggle-btn');
          if (t && Date.now() - (window._gigModalOpenedAt || 0) > 250) {
            window._gigModalDirty = true;
          }
        }, true);
        modal._gfDirtyBound = true;
      }
    } catch (_) { /* non-fatal — fall through to existing Close behavior */ }
  }

  // ===================================
  // MULTI-SLOT GIG VIEW (VENUE SIDE)
  // ===================================
  // Edit Gig from Booked Gig Details modal
  // Reuses existing slot builder UI + title input + updateSingleGig
  async function openBookedGigEdit(gig) {
    const gigArtistInfo = document.getElementById('gigArtistInfo');
    const saveBtn = document.getElementById('saveGig');
    const editGigBtn = document.getElementById('editGigBtn');
    const deleteBtn = document.getElementById('deleteGig');
    const modalSection = document.querySelector('.modal-section');
    const modalTitle = document.getElementById('modalTitle');

    // Templates picker INTENTIONALLY hidden here. This path runs when
    // the gig has at least one slot booked / pending_contract /
    // awaiting_venue_contract — things are already in motion and
    // applying a template would overwrite the very slot config the
    // booked artists agreed to. Templates row reveal lives only in
    // the "fully-open" edit branch (around line 2790) and in the
    // brand-new CREATE branch (around line 3170). Keeping the hide
    // explicit here so a future re-flow doesn't accidentally re-show.
    const _tplRow = document.getElementById('gigTemplatesRow');
    if (_tplRow) _tplRow.style.display = 'none';

    // Show the modal section (slot builder + title live in there)
    if (modalSection) modalSection.style.display = 'block';

    // Show title, slot builder, notes; hide recurring block
    const recurringBlock = document.getElementById('recurringBlock');
    if (recurringBlock) recurringBlock.style.display = 'none';
    const recurringOptions = document.getElementById('recurringOptions');
    if (recurringOptions) recurringOptions.style.display = 'none';
    const recurringRow = document.querySelector('.modal-row:has(#recurringGig)');
    if (recurringRow) recurringRow.style.display = 'none';

    // Show title row
    const titleRow = document.getElementById('gigTitle')?.closest('.modal-row');
    if (titleRow) titleRow.style.display = '';
    if (document.getElementById('gigTitle')) document.getElementById('gigTitle').value = gig.title || '';

    // Show slot builder
    const slotBuilder = document.getElementById('slotBuilder');
    if (slotBuilder) slotBuilder.style.display = 'block';

    // Show notes
    const notesRow = document.getElementById('gigNotes')?.closest('.modal-row');
    if (notesRow) notesRow.style.display = '';
    if (document.getElementById('gigNotes')) document.getElementById('gigNotes').value = gig.notes || '';
    // Fill the per-gig spec panel from this gig's overrides; it opens
    // itself when any are set, or the venue would have to guess there
    // is anything behind the collapsed button.
    if (window.gfGigSpec) window.gfGigSpec.load(gig);

    // Clear and pre-populate slot builder from booked slots
    const slotList = document.getElementById('slotList');
    if (slotList) slotList.innerHTML = '';
    slotCounter = 0;

    let slots = [];
    try {
      slots = gig.slots || await api(`/api/gigs/${gig.id}/slots`);
      // Cached gig.slots from /venues/{vid}/gigs aliases gs.id as slot_id, while
      // /api/gigs/{id}/slots returns gs.id directly. Normalize so downstream code
      // can read slot.id consistently regardless of source.
      slots.forEach(s => { if (s.id == null && s.slot_id != null) s.id = s.slot_id; });
    } catch(e) { console.error('Failed to load slots for edit:', e); }

    // Helper: for booked slots, lock artist type/styles/lineup — only time+pay editable
    function addBookedSlotRow(slot) {
      const _pp = _payParts(slot.pay);
      const payD = _pp.dollars, payC = _pp.cents;
      addSlotRow(slot.start_time, slot.end_time, payD, payC,
        slot.artist_type || gig.artist_type || '',
        slot.band_formats || gig.band_formats || '',
        slot.styles || gig.styles || '',
        slot.deal_type || 'flat',
        slot.door_pct || 0,
        slot.guarantee_cents || 0,
        slot.apply_override ? 1 : 0,
                           (slot.requires_equipment === 1 || slot.requires_equipment === true) ? true : (slot.requires_equipment === 0 || slot.requires_equipment === false ? false : null),
                           slot.repertoire || gig.repertoire || '');
      // Lock: hide artist type / styles / lineup rows on the last-added slot row
      const slotList = document.getElementById('slotList');
      const lastRow = slotList ? slotList.lastElementChild : null;
      if (lastRow) {
        // Hide artist type select row
        const typeRow = lastRow.querySelector('.slot-artist-type')?.closest('div');
        if (typeRow) typeRow.style.display = 'none';
        // Hide styles row
        const stylesRow = lastRow.querySelector('.slot-styles-row');
        if (stylesRow) stylesRow.style.display = 'none';
        // DECLARED, like its three siblings (2026-12-01). It was not, and
        // reading an undeclared identifier is a ReferenceError -- so this
        // function threw on EVERY booked gig, aborting
        // `openBookedGigEdit` before the two lines that show Save Changes
        // and hide Edit Gig. The slot rows had already rendered by then,
        // which is why the venue could edit the time and then had no
        // button to save it with: *"changes the time, but the modal
        // doesn't have a Save Gig button, still only has Edit Gig and
        // Cancel Gig and Close"*.
        //
        // Live since the repertoire field shipped on 2026-11-19: the
        // pattern was copied from `stylesRow` above and the `const` was
        // left behind. The only other `repertoireRow` in this file is
        // scoped to a different function's `row`, so nothing here could
        // ever have resolved it.
        const repertoireRow = lastRow.querySelector('.slot-repertoire-row');
        if (repertoireRow) repertoireRow.style.display = 'none';
        // Hide lineup row
        const lineupRow = lastRow.querySelector('.slot-lineup-row');
        if (lineupRow) lineupRow.style.display = 'none';
        // Mark as booked so validateSlotArtistTypes skips it
        lastRow.dataset.isBooked = 'true';
        // Show artist row below slot header line (matches Gig Details layout)
        if (slot.artist_name) {
          const _aname = slot.artist_name.replace(/['"]/g, '');
          const artistRow = document.createElement('div');
          artistRow.style.cssText = 'display:flex;align-items:center;gap:8px;margin-top:6px;flex-wrap:wrap;width:100%;';

          const artistLabel = document.createElement('span');
          artistLabel.style.cssText = 'font-size:0.78rem;color:var(--text-muted);white-space:nowrap;';
          artistLabel.textContent = 'Artist:';
          artistRow.appendChild(artistLabel);

          const artistLink = document.createElement('a');
          artistLink.href = `/app/artist-profile.html?artist_id=${slot.artist_id}`;
          artistLink.target = '_blank';
          artistLink.style.cssText = 'color:#ef4444;font-weight:600;font-size:0.82rem;text-decoration:none;flex:1;';
          artistLink.textContent = slot.artist_name;
          artistRow.appendChild(artistLink);

          if (gig && gig.id) {
            const msgBtn = document.createElement('button');
            msgBtn.style.cssText = 'background:transparent;border:1px solid rgba(6,182,212,0.4);color:#06b6d4;border-radius:4px;padding:3px 10px;font-size:0.75rem;cursor:pointer;white-space:nowrap;';
            msgBtn.textContent = 'Message Artist';
            msgBtn.onclick = () => { if (typeof openMessageModal === 'function') openMessageModal(gig.id, _aname, slot.artist_id); };
            artistRow.appendChild(msgBtn);

            const rateBtn = document.createElement('button');
            const _gigTitle = (gig.title||'').replace(/'/g, "\'");
            rateBtn.className = '_rateArtistBtn';
            rateBtn.style.cssText = 'background:transparent;border:1px solid rgba(245,158,11,0.4);color:#f59e0b;border-radius:4px;padding:3px 10px;font-size:0.75rem;cursor:pointer;white-space:nowrap;';
            rateBtn.textContent = 'Rate Artist';
            rateBtn.dataset.artistId = slot.artist_id;
            rateBtn.onclick = () => { if (typeof openReviewModal === 'function') openReviewModal({ artistId: slot.artist_id, artistName: slot.artist_name, gigId: gig.id, gigDate: gig.date, gigTitle: gig.title }); };
            _checkAndMarkArtistReviewed(rateBtn, slot.artist_id);
            artistRow.appendChild(rateBtn);
          }

          lastRow.appendChild(artistRow);
        }
      }
    }

    if (slots.length > 0) {
      slots.forEach(slot => {
        if (slot.status === 'booked') {
          addBookedSlotRow(slot);
        } else {
          // Open slot: full editable
          const _pp = _payParts(slot.pay);
          const payD = _pp.dollars, payC = _pp.cents;
          addSlotRow(slot.start_time, slot.end_time, payD, payC,
            slot.artist_type || gig.artist_type || '',
            slot.band_formats || gig.band_formats || '',
            slot.styles || gig.styles || '',
            slot.deal_type || 'flat',
            slot.door_pct || 0,
            slot.guarantee_cents || 0,
            slot.apply_override ? 1 : 0,
            (slot.requires_equipment === 1 || slot.requires_equipment === true) ? true : (slot.requires_equipment === 0 || slot.requires_equipment === false ? false : null),
                           slot.repertoire || gig.repertoire || '');
        }
      });
    } else {
      const _pp = _payParts(gig.pay);
      const payD = _pp.dollars, payC = _pp.cents;
      addSlotRow(gig.start_time, gig.end_time, payD, payC, gig.artist_type || '', gig.band_formats || '', gig.styles || '',
                 'flat', 0, 0, 0, null, gig.repertoire || '');
    }

    // Refill the rungs now that the rows exist. The modal-open path calls
    // load() too, but on a setTimeout(0) -- these rows are built after it,
    // and on the branch that fetches /slots, after an await. Each slot
    // takes ITS own rungs where it has any, so a headliner priced above
    // its gig reopens showing $400 and not the opener's figure.
    if (window.gfGigPay) window.gfGigPay.load(gig || {}, slots);

    // Mark selectedGig as booked-edit mode ONLY if there are actually booked slots.
    // For open recurring gigs, keep _isBookedEdit false so the series modal fires
    // and PUT /gigs/{id} runs — saving all fields (artist_type, styles, lineup, pay, etc.)
    const hasBookedSlots = slots.some(s => s.status === 'booked');
    selectedGig = Object.assign({}, gig, { _isBookedEdit: hasBookedSlots });

    // Defense-in-depth: even though the Edit Gig button is hidden for in-progress
    // booked gigs, hide Save Changes here too in case of a race or alternate entry path.
    const _bookedInProgress = isGigStartedToday(gig) && !isGigEndPassed(gig);
    if (gigArtistInfo) gigArtistInfo.style.display = 'none';
    if (saveBtn) {
      if (_bookedInProgress) {
        saveBtn.style.display = 'none';
      } else {
        saveBtn.style.display = 'block';
        saveBtn.textContent = 'Save Changes';
      }
    }
    if (editGigBtn) editGigBtn.style.display = 'none';
    if (deleteBtn) deleteBtn.style.display = 'none';
    modalTitle.textContent = _bookedInProgress ? 'Gig In Progress' : 'Edit Gig';
    if (_bookedInProgress && gigArtistInfo) {
      gigArtistInfo.style.display = 'block';
      gigArtistInfo.innerHTML = '<div style="margin-top:12px;padding:12px 14px;background:rgba(75,85,99,0.2);border:1px solid rgba(75,85,99,0.4);border-radius:8px;"><p style="color:#9ca3af;margin:0;font-size:0.9rem;"><strong>⏰ This gig is in progress.</strong> Edit actions are unavailable while the gig is running.</p></div>';
    }
    _lockGigModalIfUnderway();
  }

  // ─── WAITLIST VIEWER FOR VENUE ────────────────────────────────────────────────
async function _renderWaitlistBtn(gigId, slotId, venueId, slotNum, gig) {
  try {
    // Hide per-slot waitlist button while the gig is in a HOLD cycle
    // (active or exhausted). Per venue direction: holds are gig-level,
    // not per-slot — all slots are subject to the same hold list. The
    // hold-mgmt panel rendered at the top of the modal already shows
    // every hold artist's state (Booked / Declined / On Clock / In
    // Queue), so a per-slot "View Waitlist" button on top of it would
    // duplicate the same info under a misleading "waitlist" label.
    // Once the venue clears the hold (Open to All / Cancel), this
    // returns to the standard per-slot cancellation-waitlist UX.
    if (gig && (gig.hold_status === 'active' || gig.hold_status === 'exhausted')) {
      return '';
    }
    const res = await fetch(`/api/venues/${venueId}/gigs/${gigId}/waitlist`, { credentials: 'include' });
    if (!res.ok) return '';
    const list = await res.json();
    if (!list || list.length === 0) return '';
    return `<div style="padding-left:62px;margin-top:5px;">
      <button onclick="openWaitlistModal(${gigId},${venueId},'Slot ${slotNum}')"
        style="background:transparent;border:1px solid rgba(168,85,247,0.4);color:#a855f7;border-radius:4px;padding:3px 10px;font-size:0.75rem;cursor:pointer;white-space:nowrap;">
        👥 View Waitlist (${list.length})
      </button>
    </div>`;
  } catch(e) { return ''; }
}

window.openWaitlistModal = async function(gigId, venueId, slotLabel) {
  // Remove any existing waitlist modal
  document.getElementById('_wl-modal-overlay')?.remove();

  const overlay = document.createElement('div');
  overlay.id = '_wl-modal-overlay';
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.65);z-index:10000;display:flex;align-items:center;justify-content:center;';

  const modal = document.createElement('div');
  modal.style.cssText = 'background:var(--bg-card,#1e1e2e);border:1px solid rgba(255,255,255,0.12);border-radius:12px;padding:28px 32px;width:680px;max-width:95vw;max-height:80vh;overflow-y:auto;position:relative;color:var(--text-primary,#e2e8f0);';

  modal.innerHTML = `
    <button onclick="document.getElementById('_wl-modal-overlay').remove()"
      style="position:absolute;top:14px;right:16px;background:none;border:none;color:var(--text-muted,#94a3b8);font-size:1.3rem;cursor:pointer;line-height:1;">×</button>
    <h3 style="margin:0 0 4px;font-size:1.1rem;font-weight:700;">👥 Waitlist — ${slotLabel || 'This Gig'}</h3>
    <p style="margin:0 0 18px;font-size:0.82rem;color:var(--text-muted,#94a3b8);">Artists will be offered the slot in order if a booking cancels.</p>
    <div id="_wl-list-body" style="font-size:0.88rem;">Loading...</div>
  `;

  overlay.appendChild(modal);
  document.body.appendChild(overlay);
  overlay.addEventListener('click', e => { if (e.target === overlay) e.stopPropagation(); });

  try {
    const res = await fetch(`/api/venues/${venueId}/gigs/${gigId}/waitlist`, { credentials: 'include' });
    const list = res.ok ? await res.json() : [];
    const body = document.getElementById('_wl-list-body');
    if (!list || list.length === 0) {
      body.innerHTML = '<em style="color:var(--text-muted,#94a3b8);">No artists on the waitlist.</em>';
      return;
    }
    const now = Date.now();
    let rows = list.map((entry, idx) => {
      const pos = entry.position || (idx + 1);
      const offerActive = entry.offer_sent && entry.offer_expires_at && _utcMs(entry.offer_expires_at) > now;
      const offerExpired = entry.offer_sent && entry.offer_expires_at && _utcMs(entry.offer_expires_at) <= now;
      const declined = entry.offer_declined;
      let badge = '';
      if (offerActive) badge = `<span style="background:rgba(34,197,94,0.15);color:#22c55e;border:1px solid #22c55e55;border-radius:4px;padding:1px 7px;font-size:0.72rem;margin-left:8px;">⏰ Offer Sent</span>`;
      else if (declined) badge = `<span style="background:rgba(239,68,68,0.1);color:#ef4444;border:1px solid #ef444455;border-radius:4px;padding:1px 7px;font-size:0.72rem;margin-left:8px;">Declined</span>`;
      else if (offerExpired) badge = `<span style="background:rgba(245,158,11,0.1);color:#f59e0b;border:1px solid #f59e0b55;border-radius:4px;padding:1px 7px;font-size:0.72rem;margin-left:8px;">Expired</span>`;
      return `<div style="display:flex;align-items:center;gap:12px;padding:9px 0;border-bottom:1px solid rgba(255,255,255,0.06);">
        <span style="font-weight:700;color:var(--accent-cyan,#06b6d4);min-width:22px;text-align:right;">${pos}</span>
        <a href="/app/artist-profile.html?artist_id=${entry.artist_id}" target="_blank"
           style="color:var(--text-primary,#e2e8f0);text-decoration:none;flex:1;font-weight:600;" onmouseover="this.style.textDecoration='underline'" onmouseout="this.style.textDecoration='none'">${esc(entry.artist_name || '')}</a>
        ${badge}
      </div>`;
    }).join('');
    body.innerHTML = `
      <div style="display:flex;gap:12px;padding-bottom:8px;margin-bottom:4px;font-size:0.75rem;font-weight:700;color:var(--text-muted,#94a3b8);border-bottom:1px solid rgba(255,255,255,0.1);">
        <span style="min-width:22px;text-align:right;">#</span>
        <span style="flex:1;">Artist</span>
        <span style="min-width:80px;"></span>
      </div>
      ${rows}
    `;
  } catch(e) {
    document.getElementById('_wl-list-body').innerHTML = '<em style="color:#ef4444;">Error loading waitlist.</em>';
  }
};

async function _showBookedGigModal(gig, isPastGig, modalTitle, gigArtistInfo, deleteBtn, saveBtn, cancelGigBtn) {
    const icons = { 'Live Band': '🎸', 'DJ': '🎧', 'Comedian': '🎤', 'Trivia Host': '🧠', 'Open Mic MC':'🎙️', 'Karaoke MC':'🎶' };
    const icon = icons[gig.artist_type] || '🎵';
    const eventLabel = gig.title || `${gig.artist_type || 'Multi-Slot'} Night`;
    modalTitle.textContent = isPastGig ? `Past Event Details` : `Gig Details`;
    
    // Hide the form section
    const modalSection = document.querySelector('.modal-section');
    if (modalSection) modalSection.style.display = "none";
    const gigInputFields = document.querySelectorAll(".gig-input-field");
    gigInputFields.forEach(field => field.style.display = "none");
    
    // Use cached slots from gig object (or fetch if missing)
    let slots = [];
    try {
      slots = gig.slots || await api(`/api/gigs/${gig.id}/slots`);
      // Cached gig.slots from /venues/{vid}/gigs aliases gs.id as slot_id, while
      // /api/gigs/{id}/slots returns gs.id directly. Normalize so downstream code
      // can read slot.id consistently regardless of source.
      slots.forEach(s => { if (s.id == null && s.slot_id != null) s.id = s.slot_id; });
    } catch(e) {
      console.error('Failed to load slots:', e);
    }
    
    const bookedCount = slots.filter(s => s.status === 'booked').length;
    // Post-cleanup 2026-09-10: removed unused `totalSlots` + `isMultiSlot`
    // locals — dead reads, they were never referenced downstream.
    //
    // Pay is no longer rendered at the top of the modal — it's shown inline
    // on the slot row(s) below regardless of slot count. slot.pay already
    // reflects any per-artist override applied at booking time.

    gigArtistInfo.style.display = "block";

    /* The availability panel belongs here too (2026-11-22).
     *
     * The owner: *"on the calendar, if user clicks on the slot that is
     * selected with an artist, the modal doesn't show this info at the
     * top...they both should show it, they are the same gig, with 2
     * separate slots."*
     *
     * A multi-slot gig lands in THIS view the moment ONE slot is booked --
     * `openGigModal`'s open-gig branch checks `_hasBookedSlot` and hands
     * off here. The open-gig branch mounts the roster; this one never did.
     * So booking the first act removed Pick, Unpick, Ask and Offer Slot
     * for the whole night, including the slots still waiting to be filled,
     * which is precisely when a hand-booking venue needs them.
     *
     * Same mount, same renderer -- `_gmMountVenueRoster` decides for
     * itself whether the venue hand-books and renders nothing when it does
     * not, so there is no second rule here about when to show it. One
     * renderer either way, as the note on the other call site says.
     */
    (function _mountRosterInBookedView() {
      const _old = document.getElementById('venue-gig-roster');
      if (_old) _old.remove();
      if (typeof window._gmMountVenueRoster !== 'function') return;
      if (!gig || !gig.id || !gig.venue_id) return;
      const _box = document.createElement('div');
      _box.id = 'venue-gig-roster';
      _box.style.cssText = 'margin:0 0 16px 0;';
      gigArtistInfo.insertAdjacentElement('beforebegin', _box);
      // Not awaited: the panel fills itself in and the rest of this view
      // must not wait on a second request.
      window._gmMountVenueRoster(_box, gig.id, gig.venue_id);
    })();

    let html = `
      <div style="display: grid; grid-template-columns: auto 1fr; gap: 8px 16px; font-size: 0.95rem; line-height: 1.6; margin-bottom: 16px;">
        <div style="font-weight: 600;">Date:</div>
        <div>${formatDateForDisplay(gig.date)}</div>
        <div style="font-weight: 600;">Event:</div>
        <div>${eventLabel}</div>
      </div>
    `;
    
    const typeIcons = { 'Live Band': '🎸', 'DJ': '🎧', 'Comedian': '🎤', 'Trivia Host': '🧠', 'Open Mic MC':'🎙️', 'Karaoke MC':'🎶' };
    // Always sort by start_time ascending before rendering
    slots.sort((a, b) => (a.start_time || '').localeCompare(b.start_time || ''));

    // Pre-fetch waitlist HTML for each booked slot (async, before building HTML string)
    const _slotWaitlistHtml = {};
    // Pass the gig (with its full slot list) so _renderWaitlistBtn
    // can hide the button when the gig still has open slots — the
    // cancellation waitlist UX only matters when the gig is fully
    // closed.
    const _gigForWl = Object.assign({}, gig, { slots });
    for (const slot of slots) {
      if (slot.status === 'booked') {
        _slotWaitlistHtml[slot.id] = await _renderWaitlistBtn(gig.id, slot.id, gig.venue_id, slot.slot_number, _gigForWl);
      }
    }

    for (const slot of slots) {
      const isBooked = slot.status === 'booked';
      const color = isBooked ? '#ef4444' : '#22c55e';
      const bg = isBooked ? 'rgba(239,68,68,0.15)' : 'rgba(34,197,94,0.15)';
      const slotType = slot.artist_type || gig.artist_type || '';
      const slotIcon = typeIcons[slotType] || '🎵';
      let typeInfo = slotType ? `${slotIcon} ${slotType}` : '';
      if (slotType === 'Live Band') {
        // 2026-11-15: both of these printed the raw stored string, so a
        // booked slot read "Solo,Duo,Trio,Full Band · Country,Pop,Rock" --
        // every lineup the gig once accepted, and no space after a comma.
        // gfLineupText names what was booked; gfCsvText spaces the genres.
        const fmts = (window.gfLineupText
          ? window.gfLineupText(slot, gig)
          : (slot.band_formats || gig.band_formats || ''));
        const stls = (window.gfCsvText
          ? window.gfCsvText(slot.styles || gig.styles)
          : (slot.styles || gig.styles || ''));
        if (fmts) typeInfo += ` · ${fmts}`;
        if (stls) typeInfo += ` · ${stls}`;
      }
      // Per-slot pay shown on every slot row (single + multi). slot.pay
      // already reflects any per-artist override applied at booking — see
      // _apply_slot_booking. Falls back to gig.pay for legacy rows that
      // pre-date the slot.pay column being populated.
      //
      // Door-deal aware: window.formatPaySummary returns "$60.00" for flat
      // or "$50.00 guarantee + 20% of door" if the slot has deal_type='door'
      // with non-zero terms. Falls back gracefully when the helper is absent.
      // 2026-11-20: with neither the slot nor the gig stating a figure
      // this left `_slotPayStr` empty and the pill RENDERED NOTHING -- so
      // on an unpriced night the venue's own slot rows showed no pay at
      // all, which reads as a rendering fault rather than as "not set".
      // It says TBD now. A slot's own ZERO still wins over the gig's
      // figure, which is what `!= null` was already protecting.
      const _slotPayVal = (slot.pay != null && slot.pay !== '') ? slot.pay : gig.pay;
      let _slotPayStr = (window.GF_PAY_TBD || 'TBD');
      if (_slotPayVal != null && _slotPayVal !== '') {
        if (window.formatPaySummary) {
          // Build a probe object so the helper can see deal columns + pay.
          _slotPayStr = window.formatPaySummary({
            pay: _slotPayVal,
            pay_summary: slot.pay_summary,
            deal_type: slot.deal_type,
            door_pct: slot.door_pct,
            guarantee_cents: slot.guarantee_cents,
          });
        } else {
          _slotPayStr = window.gfPayText
            ? window.gfPayText(_slotPayVal)
            : '$' + parseFloat(_slotPayVal).toFixed(2);
        }
      }
      const slotPayHtml = _slotPayStr
        ? `<span style="color:#22c55e;font-weight:700;font-size:0.85rem;background:rgba(34,197,94,0.12);padding:1px 8px;border-radius:4px;border:1px solid rgba(34,197,94,0.25);white-space:nowrap;">${_slotPayStr}</span>`
        : '';

      // FIX (May 21 2026): hide ✕ when the SLOT itself has started/ended.
      // Per-slot check (isSlotStartedToday) — multi-slot gigs can have slot
      // 1 already underway while slot 2 hasn't started yet; only the
      // in-progress slot loses its cancel affordance.
      //
      // Jul 1 2026 tightening: also hide the ✕ on ANY slot whose parent
      // gig is currently in progress. Matches the "Cancel and edit
      // actions are unavailable while the gig is running" banner and
      // the disabled Cancel Gig button — same rule for consistency.
      // Once the show has started, per-slot cancels create the same
      // chaos as a full gig cancel (walk-in booking, blast, contract
      // reversal — none of it can complete during a live performance).
      const _slotHasStarted = isSlotStartedToday(gig, slot);
      const _gigInProgress = (typeof isGigStartedToday === 'function' && isGigStartedToday(gig))
                             && (typeof isGigEndPassed !== 'function' || !isGigEndPassed(gig));
      const _slotCancelHidden = isPastGig || _slotHasStarted || _gigInProgress;
      if (isBooked) {
        // Audit fix (May 2026 part 8): inline-onclick string args now use
        // jsAttr (JSON.stringify-based) which emits its own outer quotes
        // and is HTML-attribute-safe — the prior `(name).replace(/['"]/g,'')`
        // strip + `'${name}'` pattern broke on backslash-in-name AND on the
        // broken `(gig.title||'').replace(/'/g,"\'")` which is a no-op since
        // "\'" is just "'".
        const _jsa = window.jsAttr || JSON.stringify;
        const _aname_safe = _jsa(slot.artist_name || 'Artist');
        const _aname_html = (typeof esc === 'function' ? esc(slot.artist_name) : String(slot.artist_name || '').replace(/[<>&"']/g, c => ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'}[c])));
        const _gid_safe = parseInt(gig.id, 10) || 0;
        const _aid_safe = parseInt(slot.artist_id, 10) || 0;
        const _sid_safe = parseInt(slot.id, 10) || 0;
        const _snum_safe = parseInt(slot.slot_number, 10) || 0;
        const cancelBtn = !_slotCancelHidden
          ? `<button onclick="cancelSlotBooking(${_gid_safe}, ${_sid_safe}, ${_snum_safe}, ${_aid_safe || 'null'})"
               style="background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.3);color:#ef4444;border-radius:4px;padding:3px 9px;font-size:0.75rem;cursor:pointer;white-space:nowrap;"
               title="Cancel this slot booking">✕</button>`
          : '';
        const msgBtn = `<button onclick="if(typeof openMessageModal==='function') openMessageModal(${_gid_safe},${_aname_safe},${_aid_safe})"
          style="background:transparent;border:1px solid rgba(6,182,212,0.4);color:#06b6d4;border-radius:4px;padding:3px 10px;font-size:0.75rem;cursor:pointer;white-space:nowrap;">Message Artist</button>`;
        const rateBtn = `<button class="_rateArtistBtn" data-artist-id="${_aid_safe}" onclick="if(typeof openReviewModal==='function') openReviewModal({artistId:${_aid_safe},artistName:${_aname_safe},gigId:${_gid_safe},gigDate:${_jsa(gig.date || '')},gigTitle:${_jsa(gig.title || '')}})"
          style="background:transparent;border:1px solid rgba(245,158,11,0.4);color:#f59e0b;border-radius:4px;padding:3px 10px;font-size:0.75rem;cursor:pointer;white-space:nowrap;">Rate Artist</button>`;

        // Inline "Add Door Receipts" button — shows next to the pay
        // pill on door-deal slots whose start time has passed. Right-
        // aligned (sits AFTER the flex:1 spacer) so it lines up with
        // the action buttons that appear under the slot row. Slot data
        // stored on a global lookup keyed by slot id so the onclick is
        // simple and doesn't need to JSON-escape attribute values
        // (which broke embedded quotes last commit).
        let doorReceiptsBtn = '';
        if (slot.deal_type === 'door' && _slotHasStarted && !isPastDoorSettleCutoff(gig)) {
          window.__doorSlotData = window.__doorSlotData || {};
          window.__doorSlotData[slot.id] = {
            slot_id: slot.id, slot_number: slot.slot_number,
            artist_name: slot.artist_name || '',
            guarantee_cents: slot.guarantee_cents || 0,
            door_pct: slot.door_pct || 0,
            door_receipts_cents: slot.door_receipts_cents || 0,
            settled_at: slot.settled_at || null,
          };
          // Match pay-pill height exactly — same padding, font-size,
          // border-radius. Sit right next to the pay pill as if they
          // were one continuous control row.
          doorReceiptsBtn = `<button onclick="event.stopPropagation(); if (window._openDoorSettleModal) window._openDoorSettleModal(window.__doorSlotData[${slot.id}])"
            style="padding:1px 8px;background:rgba(245,158,11,0.10);border:1px solid rgba(245,158,11,0.35);border-radius:4px;color:#fbbf24;font-size:0.85rem;cursor:pointer;font-weight:600;white-space:nowrap;line-height:inherit;"
            title="Open the door settlement window for this slot. Enter the receipts collected at the door; we'll compute the artist's total (guarantee + door share) and queue the Stripe charge for tomorrow's 5 PM payout sweep.">Add Door Receipts</button>`;
        }

        html += `
          <div style="padding:9px 14px 9px 12px;margin-bottom:6px;background:${bg};border:1px solid ${color}33;border-left:3px solid #a855f7;border-radius:6px;font-size:0.85rem;">
            <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
              <span style="font-weight:700;min-width:56px;color:#a855f7;letter-spacing:0.3px;">Slot ${slot.slot_number}</span>
              <span style="color:#cbd5e1;">${formatTime12Hour(slot.start_time)} – ${formatTime12Hour(slot.end_time)}</span>
              ${slotPayHtml}
              <span style="flex:1;"></span>
              ${doorReceiptsBtn}
              ${cancelBtn}
            </div>
            ${typeInfo ? `<div style="margin-top:5px;color:var(--text-muted);font-size:0.78rem;line-height:1.4;font-style:italic;">${typeInfo}</div>` : ''}
            <div style="display:flex;align-items:center;gap:8px;margin-top:6px;flex-wrap:wrap;">
              <span style="color:var(--text-muted);font-size:0.78rem;margin-right:4px;">Artist:</span>
              <a href="/app/artist-profile.html?artist_id=${_aid_safe}" target="_blank"
                 style="color:${color};font-weight:600;font-size:0.82rem;text-decoration:none;flex:1;min-width:120px;">${_aname_html}</a>
              ${msgBtn}
              ${rateBtn}
            </div>
            ${_slotWaitlistHtml[slot.id] || ''}
          </div>
        `;
      } else {
        // Open/empty slot ✕ — hidden if this specific slot has started
        // OR the whole gig is in progress (Jul 1 2026 consistency with
        // the disabled Cancel Gig button — see _slotCancelHidden above).
        const _openCancelBtn = !_slotCancelHidden
          ? `<button onclick="cancelSlotBooking(${gig.id}, ${slot.id}, ${slot.slot_number}, null)"
               style="background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.3);color:#ef4444;border-radius:4px;padding:3px 9px;font-size:0.75rem;cursor:pointer;white-space:nowrap;"
               title="Remove this slot from the gig">✕</button>`
          : '';
        html += `
          <div style="padding:9px 14px 9px 12px;margin-bottom:6px;background:${bg};border:1px solid ${color}33;border-left:3px solid #a855f7;border-radius:6px;font-size:0.85rem;">
            <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
              <span style="font-weight:700;min-width:56px;color:#a855f7;letter-spacing:0.3px;">Slot ${slot.slot_number}</span>
              <span style="color:#cbd5e1;">${formatTime12Hour(slot.start_time)} – ${formatTime12Hour(slot.end_time)}</span>
              ${slotPayHtml}
              <span style="flex:1;"></span>
              <span style="color:#22c55e;font-weight:700;font-size:0.78rem;background:rgba(34,197,94,0.12);padding:2px 10px;border-radius:10px;border:1px solid rgba(34,197,94,0.3);">Open</span>
              ${_openCancelBtn}
            </div>
            ${typeInfo ? `<div style="margin-top:5px;color:var(--text-muted);font-size:0.78rem;line-height:1.4;font-style:italic;">${typeInfo}</div>` : ''}
          </div>
        `;
      }
    }
    
    // Notes for Artist - always shown
    html += `
      <div style="margin-top: 12px; border-top: 1px solid rgba(255,255,255,0.1); padding-top: 12px;">
        <label style="display:block; font-weight:600; font-size:0.85rem; color:var(--text-primary); margin-bottom:6px;">Notes for Artist</label>
        <textarea id="bookedGigNotes" rows="3"
          style="width:100%; padding:10px 12px; background:rgba(255,255,255,0.05); border:1px solid rgba(255,255,255,0.15); border-radius:6px; color:var(--text-primary); font-family:inherit; font-size:0.9rem; resize:vertical; box-sizing:border-box;"
          placeholder="Add notes for the artist (e.g. contact info, load-in details, set times...)"
        >${gig.notes || ''}</textarea>
        <div style="display:flex; align-items:center; gap:12px; margin-top:8px; margin-bottom:20px;">
          <button onclick="updateBookedGigNotes(${gig.id})" class="btn primary" style="padding:6px 16px; font-size:0.8rem;">Update Notes</button>
          <span id="bookedNotesStatus" style="font-size:0.75rem; color:var(--accent-cyan,#06b6d4); opacity:0; transition:opacity 0.3s;">✓ Notes saved</span>
        </div>
      </div>
    `;
    
    gigArtistInfo.innerHTML = html;

    // Check each Rate Artist button and update label if already reviewed
    if (typeof _checkAndMarkArtistReviewed === 'function') {
      gigArtistInfo.querySelectorAll('._rateArtistBtn').forEach(btn => {
        const aid = btn.dataset.artistId || btn.getAttribute('data-artist-id');
        if (aid) _checkAndMarkArtistReviewed(btn, parseInt(aid));
      });
    }

    // Button state: use isGigEndPassed() which handles overnight gigs correctly
    saveBtn.style.display = "none";
    let multiGigHasEnded = isPastGig || isGigEndPassed(gig);
    if (multiGigHasEnded) {
      deleteBtn.classList.add("hidden");
      deleteBtn.style.display = "none";
      // Gig ended: show Cancel Payment only until 5pm next calendar day
      if (bookedCount > 0) {
        try {
          const now = new Date();
          const gigDayStart = gig.date ? new Date(gig.date + 'T00:00:00') : null;
          const cutoff = gigDayStart ? new Date(gigDayStart) : null;
          if (cutoff) { cutoff.setDate(cutoff.getDate() + 1); cutoff.setHours(17, 0, 0, 0); }
          const inCancelWindow = multiGigHasEnded && cutoff && (now.getTime() < cutoff.getTime());
          const txnRes = await fetch('/api/stripe/gig/' + gig.id + '/transaction-status', { credentials: 'include' });
          const txnData = txnRes.ok ? await txnRes.json() : {};
          const alreadyCancelled = txnData.has_transaction && txnData.status === 'payment_cancelled';
          // ITEM 5: hide button when every artist_payout on the gig
          // has already been cancelled (cancellable_count from the
          // multi-slot-aware endpoint = remaining scheduled/test
          // children). Older snapshot ignores the field gracefully —
          // defaults to "show".
          const cancellableCount = txnData.cancellable_count != null
            ? Number(txnData.cancellable_count) : null;
          const nothingLeft = cancellableCount === 0;
          if (inCancelWindow && !alreadyCancelled && !nothingLeft) {
            const container = (cancelGigBtn && cancelGigBtn.parentElement) ? cancelGigBtn.parentElement : document.querySelector('#gigModal .modal-actions');
            if (container) {
              let cancelPayBtn = document.getElementById('cancelGigPaymentBtn');
              if (!cancelPayBtn) {
                cancelPayBtn = document.createElement('button');
                cancelPayBtn.id = 'cancelGigPaymentBtn';
                cancelPayBtn.className = 'btn';
                cancelPayBtn.style.cssText = 'background:rgba(239,68,68,0.15);color:#ef4444;border:1px solid rgba(239,68,68,0.3);padding:8px 16px;font-size:0.85rem;border-radius:6px;cursor:pointer;';
                container.insertBefore(cancelPayBtn, container.querySelector('#cancelGig') || container.lastElementChild);
              }
              cancelPayBtn.textContent = 'Cancel Gig Payment?';
              cancelPayBtn.style.display = '';
              cancelPayBtn.onclick = () => window._showCancelPaymentModal(gig.id);
            }
          } else {
            const cancelPayBtn = document.getElementById('cancelGigPaymentBtn');
            if (cancelPayBtn) cancelPayBtn.style.display = 'none';
          }
        } catch (e) { console.error('Txn status check (multi-slot):', e); }
      }
    } else {
      const _multiHasStarted = isGigStartedToday(gig);
      if (_multiHasStarted) {
        deleteBtn.classList.add("hidden");
        deleteBtn.style.display = "none";
        modalTitle.textContent = "Gig In Progress";
        const _inProg2 = document.getElementById('_gigInProgressNotice');
        if (!_inProg2) {
          const _n2 = document.createElement('div');
          _n2.id = '_gigInProgressNotice';
          _n2.style.cssText = 'margin-top:12px;padding:12px 14px;background:rgba(75,85,99,0.2);border:1px solid rgba(75,85,99,0.4);border-radius:8px;';
          _n2.innerHTML = '<p style="color:#9ca3af;margin:0;font-size:0.9rem;"><strong>⏰ This gig is in progress.</strong> Cancel and edit actions are unavailable while the gig is running.</p>';
          gigArtistInfo.appendChild(_n2);
        }
      } else {
        deleteBtn.classList.remove("hidden");
        deleteBtn.style.display = "inline-block";
        deleteBtn.style.visibility = "visible";
        deleteBtn.textContent = bookedCount > 0 ? "Cancel Gig" : "Delete Event";
      }
      deleteBtn.disabled = false;
      deleteBtn.dataset.cancelMode = "false";
      deleteBtn.dataset.bookedCount = bookedCount;
      var modalActions = document.querySelector('#gigModal .modal-actions');
      if (modalActions) { modalActions.style.display = 'flex'; modalActions.style.visibility = 'visible'; }
      const cancelPayBtn = document.getElementById('cancelGigPaymentBtn');
      if (cancelPayBtn) cancelPayBtn.style.display = 'none';
      // Add Edit Gig button (green, left of Cancel/Delete) — but NOT when gig is in progress
      // FIX (May 2026): edits to in-progress gigs make no sense (gig is currently happening,
      // emails would say "we changed your gig" mid-performance). Hide the button entirely.
      let editGigBtn = document.getElementById('editGigBtn');
      if (_multiHasStarted) {
        if (editGigBtn) editGigBtn.style.display = 'none';
      } else {
        if (!editGigBtn) {
          editGigBtn = document.createElement('button');
          editGigBtn.id = 'editGigBtn';
          editGigBtn.className = 'btn';
          editGigBtn.style.cssText = 'background:rgba(34,197,94,0.15);color:#22c55e;border:1px solid rgba(34,197,94,0.4);';
          editGigBtn.textContent = 'Edit Gig';
          if (modalActions) modalActions.insertBefore(editGigBtn, deleteBtn);
        }
        editGigBtn.style.display = '';
        editGigBtn.onclick = () => openBookedGigEdit(gig);
      }
    }
    if (cancelGigBtn) cancelGigBtn.textContent = "Close";
    // Note: Message/Rate buttons are per-slot for multi-slot gigs (rendered inline above)
    // Last, and after BOTH shapes: the single-slot and multi-slot
    // branches draw different controls and only one of them had an
    // in-progress branch at all. The closing brace below is the end of
    // this function, so this is the last thing it does -- anything
    // outside it would run once at page load instead of once per render.
    _lockGigModalIfUnderway();
  }
  
  // Global: Cancel/delete a single slot from venue view
  window.cancelSlotBooking = async function(gigId, slotId, slotNum, hintArtistId = null) {
    // Get slot info and total slot count for this gig
    let slots = [];
    try {
      const slotsRes = await fetch(`/api/gigs/${gigId}/slots`, { credentials: 'include' });
      if (slotsRes.ok) slots = await slotsRes.json();
    } catch(e) {}

    // A slot has an artist on it whenever artist_id is set — regardless of whether
    // the slot's status is 'booked', 'pending_contract', 'awaiting_venue_contract',
    // etc. The previous `status === 'booked'` check sent any in-transit slot down
    // the open-slot path and showed the wrong modal.
    const slot = slots.find(s => s.id === slotId);
    const isBooked = slot
      ? (slot.artist_id != null)
      : (hintArtistId != null); // fallback when slots fetch failed
    const totalSlots = slots.length || 1;
    const artistName = (slot && slot.artist_name) || 'the artist';

    // ── Shared helper: styled confirmation overlay ────────────────────────
    // Returns a Promise that resolves to { reason, keepOpen } on confirm, or null on cancel.
    // keepOpenOption: whether to show the Keep Open / Delete radio choice.
    // keepOpenOption: gig-level cancel — choose between keep-open vs delete-whole-gig.
    // slotMode:       slot-level cancel — choose between keep-slot-open vs remove-slot
    //                 from the gig (canRemove gates the remove option when only 1 slot
    //                 remains, since removing the last slot would leave an empty gig).
    function _showCancelOverlay({ title, body, reasonPlaceholder, keepOpenOption = false, slotMode = false, canRemove = true }) {
      return new Promise(resolve => {
        const ov = document.createElement('div');
        ov.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.75);z-index:10000;display:flex;align-items:center;justify-content:center;';
        const showRadios = keepOpenOption || slotMode;
        const slotOptionsHtml = `
            <div style="margin-bottom:16px;">
              <div style="font-weight:600;color:#fff;font-size:0.82rem;margin-bottom:8px;">After cancelling:</div>
              <label style="display:flex;align-items:center;gap:8px;margin-bottom:7px;cursor:pointer;font-size:0.88rem;color:#d1d5db;">
                <input type="radio" name="_slotCancelMode" value="keep_open" checked style="accent-color:#22c55e;width:15px;height:15px;">
                Keep slot open <span style="color:#22c55e;font-weight:600;">(re-list as available to book)</span>
              </label>
              ${canRemove ? `
              <label style="display:flex;align-items:center;gap:8px;cursor:pointer;font-size:0.88rem;color:#d1d5db;">
                <input type="radio" name="_slotCancelMode" value="remove_slot" style="accent-color:#ef4444;width:15px;height:15px;">
                Remove this slot <span style="color:#ef4444;font-weight:600;">(slot deleted from gig)</span>
              </label>` : ''}
            </div>`;
        const gigOptionsHtml = `
            <div style="margin-bottom:16px;">
              <div style="font-weight:600;color:#fff;font-size:0.82rem;margin-bottom:8px;">After cancelling:</div>
              <label style="display:flex;align-items:center;gap:8px;margin-bottom:7px;cursor:pointer;font-size:0.88rem;color:#d1d5db;">
                <input type="radio" name="_slotCancelMode" value="keep_open" checked style="accent-color:#22c55e;width:15px;height:15px;">
                Keep gig open <span style="color:#22c55e;font-weight:600;">(re-list slot as available)</span>
              </label>
              <label style="display:flex;align-items:center;gap:8px;cursor:pointer;font-size:0.88rem;color:#d1d5db;">
                <input type="radio" name="_slotCancelMode" value="delete_gig" style="accent-color:#ef4444;width:15px;height:15px;">
                Delete entire gig <span style="color:#ef4444;font-weight:600;">(remove from calendar)</span>
              </label>
            </div>`;
        ov.innerHTML = `
          <div style="background:#1a1a2e;border:1px solid rgba(255,255,255,0.12);border-radius:12px;padding:24px;max-width:440px;width:92%;box-shadow:0 16px 48px rgba(0,0,0,0.5);">
            <h3 style="margin:0 0 12px;color:#ef4444;font-size:1.05rem;font-weight:700;">${title}</h3>
            <p style="color:#e2e8f0;margin:0 0 14px;line-height:1.6;font-size:0.9rem;">${body}</p>
            <label style="display:flex;flex-direction:column;gap:6px;margin-bottom:${showRadios ? '14px' : '18px'};">
              <span style="font-weight:600;color:#fff;font-size:0.82rem;">Reason for cancelling:</span>
              <textarea id="_slotCancelReason" rows="3" placeholder="${reasonPlaceholder}"
                style="width:100%;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.15);border-radius:6px;color:#fff;padding:8px 10px;font-size:0.85rem;font-family:inherit;resize:vertical;box-sizing:border-box;"></textarea>
            </label>
            ${slotMode ? slotOptionsHtml : (keepOpenOption ? gigOptionsHtml : '')}
            <div style="display:flex;gap:8px;justify-content:flex-end;">
              <button id="_slotCancelNo" class="btn ghost" style="padding:8px 16px;font-size:0.85rem;">Never Mind</button>
              <button id="_slotCancelYes" style="padding:8px 16px;font-size:0.85rem;background:#dc3545;color:#fff;border:none;border-radius:6px;cursor:pointer;font-weight:600;">Confirm Cancel</button>
            </div>
          </div>
        `;
        document.body.appendChild(ov);
        ov.querySelector('#_slotCancelNo').onclick = () => { ov.remove(); resolve(null); };
        ov.querySelector('#_slotCancelYes').onclick = () => {
          const reason = (ov.querySelector('#_slotCancelReason').value || '').trim();
          const choice = ov.querySelector('input[name="_slotCancelMode"]:checked')?.value;
          let keepOpen = true;       // gig-level: keep gig open (re-list slot)
          let removeSlot = false;    // slot-level: delete the slot row from the gig
          if (slotMode) {
            removeSlot = choice === 'remove_slot';
            keepOpen = !removeSlot;  // removing the slot is implicitly "not keep open"
          } else if (keepOpenOption) {
            keepOpen = choice !== 'delete_gig';
          }
          ov.remove();
          resolve({ reason, keepOpen, removeSlot });
        };
        ov.addEventListener('click', e => { if (e.target === ov) { ov.remove(); resolve(null); } });
      });
    }

    // ── Shared helper: styled delete confirmation (no reason, no keep_open) ──
    // Used for removing unbooked open slots.
    function _showDeleteOpenSlotOverlay(slotN) {
      return new Promise(resolve => {
        const ov = document.createElement('div');
        ov.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.75);z-index:10000;display:flex;align-items:center;justify-content:center;';
        ov.innerHTML = `
          <div style="background:#1a1a2e;border:1px solid rgba(255,255,255,0.12);border-radius:12px;padding:24px;max-width:420px;width:92%;box-shadow:0 16px 48px rgba(0,0,0,0.5);text-align:center;">
            <div style="font-size:2rem;margin-bottom:12px;">🗑️</div>
            <h3 style="margin:0 0 10px;color:#f0f0f0;font-size:1rem;font-weight:700;">Permanently delete Slot ${slotN}?</h3>
            <p style="color:#94a3b8;margin:0 0 20px;font-size:0.88rem;line-height:1.5;">
              This will <strong>delete the slot row from the gig</strong> — it won't show up at all anywhere afterwards.
              No artist is currently booked, so nothing else changes.
              <br><br>
              <span style="color:#fbbf24;">Want to leave the row in place but mark it cancelled?</span>
              Use <em>Cancel empty slots</em> on the hold-management panel instead.
            </p>
            <div style="display:flex;gap:10px;justify-content:center;">
              <button id="_openSlotNo" class="btn ghost" style="padding:8px 20px;font-size:0.85rem;">Never Mind</button>
              <button id="_openSlotYes" style="padding:8px 20px;font-size:0.85rem;background:#dc3545;color:#fff;border:none;border-radius:6px;cursor:pointer;font-weight:600;">Delete Slot</button>
            </div>
          </div>
        `;
        document.body.appendChild(ov);
        ov.querySelector('#_openSlotNo').onclick  = () => { ov.remove(); resolve(false); };
        ov.querySelector('#_openSlotYes').onclick = () => { ov.remove(); resolve(true); };
        ov.addEventListener('click', e => { if (e.target === ov) { ov.remove(); resolve(false); } });
      });
    }

    // ── CASE 1: Single-slot gig ───────────────────────────────────────────
    // The ✕ on a single-slot gig is equivalent to "Cancel Gig".
    // Show a proper cancel modal (with keep_open / delete choice if booked,
    // or a simple delete confirmation if open).
    if (totalSlots <= 1) {
      if (isBooked) {
        const result = await _showCancelOverlay({
          title: '⚠️ Cancel This Gig?',
          body: `<strong>${artistName}</strong> has booked this gig. They will be notified. We recommend reaching out so they understand why.`,
          reasonPlaceholder: "Explain why you're cancelling...",
          keepOpenOption: true,
        });
        if (!result) return;
        try {
          const resp = await fetch(`/api/gigs/${gigId}/cancel`, {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'include',
            body: JSON.stringify({ cancelled_by: 'venue', cancellation_reason: result.reason, keep_open: result.keepOpen })
          });
          if (!resp.ok) {
            // Audit fix (May 2026 part 3): surface FastAPI's {"detail": "..."}
            // body instead of just "Server returned 409". Frequency-policy /
            // in-progress / charged-transaction errors are unactionable without it.
            let _detail = '';
            try { const _j = await resp.json(); _detail = _j && _j.detail ? _j.detail : ''; } catch (_) {}
            throw new Error(_detail || `Server returned ${resp.status}`);
          }
          document.getElementById('gigModal').classList.add('hidden');
          invalidateGigs(); await renderCalendar();
          if (typeof window.refreshVenueHoldOffersBanner === 'function') {
            try { window.refreshVenueHoldOffersBanner(); } catch (_) {}
          }
          if (window.activityCenterVenue) await window.activityCenterVenue.loadNotifications();
          // Refresh Payments tab — pre-gig cancellations delete the transaction
          // from the DB so without this the cancelled gig keeps showing as
          // "Upcoming" until the user manually reloads the page.
          if (typeof loadVenueBillingHistory === 'function') await loadVenueBillingHistory();
          showAlert(result.keepOpen ? 'Booking cancelled — gig is open again.' : 'Gig cancelled and removed from calendar.', 'Gig Cancelled');
        } catch(e) {
          showAlert('Failed to cancel gig: ' + e.message, 'Error');
        }
      } else {
        // Open single-slot gig — confirm deletion
        const confirmed = await _showDeleteOpenSlotOverlay(slotNum);
        if (!confirmed) return;
        try {
          const _r2 = await fetch(`/api/gigs/${gigId}/cancel`, {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'include',
            body: JSON.stringify({ cancelled_by: 'venue', keep_open: false })
          });
          if (!_r2.ok) {
            // Surface FastAPI's detail body.
            let _detail = '';
            try { const _j = await _r2.json(); _detail = _j && _j.detail ? _j.detail : ''; } catch (_) {}
            throw new Error(_detail || `Server returned ${_r2.status}`);
          }
          document.getElementById('gigModal').classList.add('hidden');
          invalidateGigs(); await renderCalendar();
          if (typeof window.refreshVenueHoldOffersBanner === 'function') {
            try { window.refreshVenueHoldOffersBanner(); } catch (_) {}
          }
          showAlert('Gig removed from calendar.', 'Gig Deleted');
        } catch(e) {
          showAlert('Failed to delete gig: ' + e.message, 'Error');
        }
      }
      return;
    }

    // ── CASE 2: Multi-slot gig — booked slot ─────────────────────────────
    if (isBooked) {
      const result = await _showCancelOverlay({
        title: `⚠️ Cancel Slot ${slotNum} Booking?`,
        body: `<strong>${artistName}</strong> has booked this slot. They will be notified of the cancellation. We recommend communicating so they understand why.`,
        reasonPlaceholder: "Explain why you're cancelling this slot...",
        slotMode: true,
        canRemove: totalSlots > 1, // never let the LAST slot be removed (would leave an empty gig)
      });
      if (!result) return;
      try {
        const resp = await fetch(`/api/gigs/${gigId}/slots/${slotId}/cancel`, {
          method: 'DELETE',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'include',
          body: JSON.stringify({
            cancelled_by: 'venue',
            cancellation_reason: result.reason,
            remove_slot: result.removeSlot,
          })
        });
        if (!resp.ok) {
          let detail = `HTTP ${resp.status}`;
          try { const j = await resp.json(); if (j && j.detail) detail = j.detail; } catch(_) {}
          throw new Error(detail);
        }
        document.getElementById('gigModal').classList.add('hidden');
        invalidateGigs(); await renderCalendar();
        if (window.activityCenterVenue) await window.activityCenterVenue.loadNotifications();
        // Refresh Payments tab — slot cancel deletes the slot's transaction row.
        if (typeof loadVenueBillingHistory === 'function') await loadVenueBillingHistory();
        showAlert(
          result.removeSlot
            ? `Slot ${slotNum} removed — ${artistName} has been notified.`
            : `Slot ${slotNum} cancelled — it is now open and available to book again.`,
          result.removeSlot ? 'Slot Removed' : 'Slot Cancelled'
        );
      } catch(e) {
        console.error('Slot cancel error:', e);
        showAlert('Failed to cancel slot: ' + e.message, 'Error');
      }
      return;
    }

    // ── CASE 3: Multi-slot gig — open (unbooked) slot ────────────────────
    const confirmed = await _showDeleteOpenSlotOverlay(slotNum);
    if (!confirmed) return;
    try {
      const resp = await fetch(`/api/gigs/${gigId}/slots/${slotId}/cancel`, {
        method: 'DELETE',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ cancelled_by: 'venue', remove_slot: true })
      });
      if (!resp.ok) {
        let detail = `HTTP ${resp.status}`;
        try { const j = await resp.json(); if (j && j.detail) detail = j.detail; } catch(_) {}
        throw new Error(detail);
      }
      document.getElementById('gigModal').classList.add('hidden');
      invalidateGigs(); await renderCalendar();
      showAlert(`Slot ${slotNum} removed from the event.`, 'Slot Removed');
    } catch(e) {
      console.error('Slot delete error:', e);
      showAlert('Failed to remove slot: ' + e.message, 'Error');
    }
  };

  saveBtn.onclick = async () => {
    // Saving counts as committing — clear the unsaved-changes flag so
    // the close handler doesn't re-prompt after a successful save. (If
    // the save then fails / aborts, the user will edit again and the
    // flag flips back on the first input event.)
    window._gigModalDirty = false;
    // Check if payment method is selected
    // Block if venue is suspended
    if (typeof window.isVenueSuspended === 'function' && window.isVenueSuspended()) {
      if (typeof window.checkVenuePaymentStatus === 'function') window.checkVenuePaymentStatus();
      return;
    }
    if (typeof window.checkVenuePaymentMethod === 'function' && !window.checkVenuePaymentMethod()) {
      return; // Payment method required modal will be shown
    }

    // Front-line in-progress guard: the modal may have been opened before
    // the gig's start time but Save is clicked after — backend correctly
    // refuses with 409 GIG_IN_PROGRESS but the user just sees "nothing
    // happened". Catch it here before making any backend calls (especially
    // the detach-series call, which runs first and would otherwise leave
    // the DB half-mutated).
    if (selectedGig && selectedGig.id && isGigStartedToday(selectedGig) && !isGigEndPassed(selectedGig)) {
      showAlert(
        "This gig has already started and can no longer be edited. Close this window and refresh to see current state.",
        "Gig In Progress"
      );
      return;
    }

    const origText = saveBtn.textContent;
    saveBtn.disabled = true;
    saveBtn.textContent = 'Saving...';

    try {
      if (selectedGig.id) {
        // If venue confirmed detach from recurring series, do that first then save standalone
        if (selectedGig._pendingDetach) {
          await api(`/api/gigs/${selectedGig.id}/detach-series`, { method: 'POST' });
          selectedGig = Object.assign({}, selectedGig, { recurring_group_id: null, is_recurring: 0, _pendingDetach: false });
          // Patch the cache so re-opening the modal sees correct data immediately
          if (venueGigsCache) {
            const idx = venueGigsCache.findIndex(g => g.id === selectedGig.id);
            if (idx !== -1) venueGigsCache[idx] = Object.assign({}, venueGigsCache[idx], { recurring_group_id: null, is_recurring: 0 });
          }
          await updateSingleGig(selectedGig.id);
          return;
        }

        // If editing a booked gig directly, always save just this gig (skip recurring modal)
        if (!selectedGig._isBookedEdit && selectedGig.recurring_group_id) {
          // Show series edit modal
          saveBtn.disabled = false;
          saveBtn.textContent = origText;
          showSeriesModal('edit');
          return;
        }

        // If user checked "Recurring Gig?" on a previously standalone gig, convert to series
        if (!selectedGig.recurring_group_id && recurringCheckbox.checked) {
          // First update the existing gig to be part of the new series,
          // then createRecurringGigs will skip its date and only add the others
          selectedGig._convertingToRecurring = true;
          await createRecurringGigs();
          selectedGig._convertingToRecurring = false;
          return;
        }
        
        // Update existing gig (non-recurring, or booked-gig direct edit)
        await updateSingleGig(selectedGig.id);
        return;
      }

      // Create new gig(s)
      if (recurringCheckbox.checked) {
        await createRecurringGigs();
      } else {
        await createSingleGig();
      }
    } catch (e) {
      console.error('Save gig error:', e);
      // Surface the backend error to the user. api() throws Error(responseBody),
      // which for FastAPI is typically `{"detail":"..."}` — extract the detail
      // for a clean message. Falls back to the raw text if parsing fails.
      let msg = (e && e.message) || 'Could not save changes.';
      try {
        const parsed = JSON.parse(msg);
        if (parsed && parsed.detail) msg = parsed.detail;
      } catch (_) { /* not JSON — keep raw text */ }
      // Strip the leading machine code (e.g. "GIG_IN_PROGRESS: ") so the user
      // sees only the human-readable part.
      msg = msg.replace(/^[A-Z_]+:\s*/, '');
      showAlert(msg, 'Could Not Save');
    } finally {
      saveBtn.disabled = false;
      saveBtn.textContent = origText;
    }
  };

  function showGigSuccess(message) {
    // Phase 2 migration: was a 13-line inline DOM builder. Now delegates to
    // the unified showSuccessModal — same green-stripe + checkmark mood,
    // consistent with other success popups across the app.
    modal.classList.add("hidden");
    window.showSuccessModal('Gig Saved', message);
  }

  // Validate per-slot artist types, styles, lineup
  function validateSlotArtistTypes() {
    const rows = document.querySelectorAll('#slotList .slot-row');
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      // Skip booked slots — their artist type is locked and cannot be changed
      if (row.dataset.isBooked === 'true') continue;
      const type = row.querySelector('.slot-artist-type')?.value;
      if (!type) {
        const sel = row.querySelector('.slot-artist-type');
        if (sel) { sel.style.border = '2px solid #ef4444'; sel.style.boxShadow = '0 0 8px rgba(239,68,68,0.5)'; sel.addEventListener('change', function rb() { sel.style.border = ''; sel.style.boxShadow = ''; sel.removeEventListener('change', rb); }); }
        showAlert(`Slot ${i+1}: Please select an Artist Type.`);
        return false;
      }
      if (type === 'Live Band') {
        // Lineup, then Repertoire, then Styles -- the order the groups
        // are displayed in. This asked for Styles first, so with the top
        // group also empty it sent the venue to the bottom one.
        const checkedLineup = row.querySelectorAll('.slot-lineup-cb:checked');
        if (checkedLineup.length === 0) {
          showAlert(`Slot ${i+1}: Please select at least one Lineup option.`);
          return false;
        }
        // 2026-11-19, the owner: *"the user should be forced to choose at
        // least one like the other options."* Guarded on the pills being
        // present, so a stale cached page without them can still save.
        const checkedRep = row.querySelectorAll('.slot-rep-cb:checked');
        if (row.querySelector('.slot-rep-cb') && checkedRep.length === 0) {
          showAlert(`Slot ${i+1}: Please select at least one Repertoire option (Covers, Originals or Tribute).`);
          return false;
        }
        const checkedStyles = row.querySelectorAll('.slot-style-cb:checked');
        if (checkedStyles.length === 0) {
          showAlert(`Slot ${i+1}: Please select at least one Style.`);
          return false;
        }
      }
    }
    return true;
  }

  async function createSingleGig() {
    // MULTI-SLOT: All artist types use slot system
    const slots = getSlotData();
    if (slots.length === 0) {
      showAlert("Please add at least one time slot.");
      return;
    }
    if (!validateSlots()) {
      return;
    }
    if (!validateSlotArtistTypes()) {
      return;
    }
    
    // Derive gig-level artist_type from first slot (backward compat)
    const artistType = slots[0].artist_type || null;
    const bandFormats = slots[0].band_formats || null;
    const gigStyles = slots[0].styles || null;
    const gigRepertoire = slots[0].repertoire || null;

    // ── Frontend overlap check ─────────────────────────────────────────────
    const overlapMsg = await checkNewGigOverlap(selectedDate, slots, null);
    if (overlapMsg) {
      showSlotError(overlapMsg);
      return;
    }
    // ──────────────────────────────────────────────────────────────────────

    // Hold params (Phase 1): single-gig only. Send the ordered artist
    // list if the venue enabled Hold mode. Empty array → backend treats
    // this as a regular open gig. 2026-09-16: `hold_email_artists` is
    // hardcoded true — the venue-side toggle was removed.
    const holdEnabled = document.getElementById('holdGigCheckbox')?.checked;
    const holdArtistIds = holdEnabled ? (window._holdArtistOrder || []) : [];

    // 2026-11-20: save unpublished? Read from the one checkbox, with the
    // absent case meaning published -- a stale cached page that predates
    // this control must keep creating visible gigs, not silently withhold
    // a venue's calendar.
    const _saveAsDraft = !!(document.getElementById('gigSaveAsDraft')
                            && document.getElementById('gigSaveAsDraft').checked);

    await api(`/venues/${venueId}/gigs`, {
      method: "POST",
      body: JSON.stringify({
        is_draft: _saveAsDraft ? 1 : 0,
        date: selectedDate,
        title: titleInput.value,
        pay: slots[0].pay,
        notes: notesInput.value,
        // Per-gig room spec. Always sends every key, null for the ones
        // left on the venue default — sending only the filled ones would
        // make clearing an override impossible.
        ...(window.gfGigSpec ? window.gfGigSpec.payload() : {}),
        // The per-lineup rungs, when this gig has any. {} when it does
        // not, which leaves a flat gig flat rather than writing a ladder
        // nobody asked for.
        ...(window.gfGigPay ? window.gfGigPay.payload() : {}),
        artist_type: artistType,
        band_formats: bandFormats,
        styles: gigStyles,
        repertoire: gigRepertoire,
        is_recurring: 0,
        slots: slots,
        hold_artist_ids: holdArtistIds,
        hold_email_artists: true,
        hold_offer_window_hours: 24
      })
    });

    // After creation, check if gig is within 7 calendar days — offer blast
    const gigRes = await api(`/venues/${venueId}/gigs`);
    const newGig = (gigRes || []).find(g => g.date === selectedDate && g.status === 'open' && !g.artist_id);

    // Compare calendar dates (not timestamps) to avoid time-of-day edge cases
    const _todayLocal = new Date();
    const _todayStr = _todayLocal.getFullYear() + '-'
      + String(_todayLocal.getMonth() + 1).padStart(2, '0') + '-'
      + String(_todayLocal.getDate()).padStart(2, '0');
    const _msPerDay = 86400000;
    const daysUntil = newGig
      ? Math.round((new Date(newGig.date + 'T00:00:00') - new Date(_todayStr + 'T00:00:00')) / _msPerDay)
      : 99;

    invalidateGigs(); renderCalendar();

    modal.classList.add('hidden');
    // Skip the blast prompt when the gig was created with Hold mode
    // — the venue is privately offering the gig to a specific list of
    // artists; blasting the public would defeat the purpose. The
    // blast prompt naturally re-appears later if the hold exhausts
    // and the venue chooses "Open to all" from the exhausted-hold UI.
    if (holdArtistIds.length > 0) {
      // Nudge the venue-side Pending Offers banner to repaint
      // immediately so the new held gig shows up at the top of the
      // calendar without waiting for the 60s poll. Without this the
      // banner was empty for up to a minute after a hold-create.
      if (typeof window.refreshVenueHoldOffersBanner === 'function') {
        try { window.refreshVenueHoldOffersBanner(); } catch (_) {}
      }
      showGigSuccess(_saveAsDraft
        ? `Draft saved. The hold list is staged but nothing goes out until `
          + `you publish.`
        : `Gig created on hold for ${holdArtistIds.length} artist${holdArtistIds.length !== 1 ? 's' : ''}.`);
      return;
    }
    // Held gigs are PRIVATE while the rotation runs — skip the blast
    // prompt (Jul 2026 fix: same gap as the recurring-create path).
    if (_saveAsDraft) {
      // 2026-11-20, the owner: *"I created a gig and chose to set it as
      // draft. I clicked create gig and it brought up the blast option.
      // This shouldn't happen because we don't want to blast anybody
      // cause it's just a draft gig."*
      //
      // Same reasoning as the held-gig branch below, only stronger: a
      // blast emails nearby artists about a gig they cannot see and
      // cannot book. The server already refuses to send it
      // (`skip_catchup || _is_draft_req` in create_gig), so the prompt
      // was offering an action that could not happen.
      showGigSuccess(`Draft saved with ${slots.length} slot${slots.length > 1 ? 's' : ''}. `
        + `Nobody has been notified — publish it when the calendar is ready.`);
    } else if (holdEnabled && holdArtistIds.length > 0) {
      showGigSuccess(`Gig created with ${slots.length} slot${slots.length > 1 ? 's' : ''}! Hold offer is going out to your artist list now.`);
    } else if (newGig && daysUntil >= 0) {
      // Show blast prompt immediately — it IS the success confirmation
      // Don't show showGigSuccess first (it would cover the blast modal)
      _showNewGigBlastPrompt(
        [{id: newGig.id, date: newGig.date, daysUntil, slotCount: slots.length}],
        window.venueBlinkSettings || {},
        venueId
      );
    } else {
      showGigSuccess(`Gig created with ${slots.length} slot${slots.length > 1 ? 's' : ''}!`);
    }
  }

  async function createRecurringGigs() {
    // Validate slots first
    const slots = getSlotData();
    if (slots.length === 0) {
      showAlert("Please add at least one time slot.");
      return;
    }
    if (!validateSlots()) {
      return;
    }
    if (!validateSlotArtistTypes()) {
      return;
    }
    
    // Derive gig-level artist_type from first slot
    const artistType = slots[0].artist_type || null;
    const bandFormats = slots[0].band_formats || null;
    const gigStyles = slots[0].styles || null;
    const gigRepertoire = slots[0].repertoire || null;

    // Generate recurring dates
    let dates = generateRecurringDates();
    if (dates.length === 0) {
      showAlert("Please select at least one day of the week for recurring gigs.");
      return;
    }

    // Show confirm-dates modal so the venue can uncheck any specific
    // dates they don't want before the POST loop runs. Same shell as
    // the select-gigs-to-save modal used on recurring edits; wired
    // in `_askDatesToCreate` below. Returns filtered array of date
    // strings the venue kept, or null if they cancelled outright.
    const _confirmed = await _askDatesToCreate(dates);
    if (_confirmed === null) return;
    if (_confirmed.length === 0) {
      showAlert("Please keep at least one date checked, or click Cancel to abort.");
      return;
    }
    dates = _confirmed;

    // Generate unique recurring group ID
    const recurringGroupId = `recur_${Date.now()}_${Math.random().toString(36).substr(2, 9)}`;

    // Get recurring pattern info
    const everyWeeks = parseInt(document.getElementById('recurWeeks').value) || 1;
    const selectedDays = [];
    if (document.getElementById('daySun').checked) selectedDays.push('0');
    if (document.getElementById('dayMon').checked) selectedDays.push('1');
    if (document.getElementById('dayTue').checked) selectedDays.push('2');
    if (document.getElementById('dayWed').checked) selectedDays.push('3');
    if (document.getElementById('dayThu').checked) selectedDays.push('4');
    if (document.getElementById('dayFri').checked) selectedDays.push('5');
    if (document.getElementById('daySat').checked) selectedDays.push('6');
    
    const endType = document.querySelector('input[name="endType"]:checked')?.value || 'after';
    const endAfter = endType === 'after' ? (parseInt(endAfterInput.value) || null) : null;
    // Convert display mm/dd/yyyy back to ISO yyyy-mm-dd for the backend.
    const endBy = endType === 'by' ? (_dispToIso(endByInput.value) || null) : null;

    // Get slot data for start/end/pay (already validated above)
    const startTime = slots[0].start_time;
    const endTime = slots[slots.length - 1].end_time;
    const pay = slots[0].pay;

    // Series-hold inputs (Jul 2026 — Phase 5). When the venue ticked
    // both Hold + Recurring, the same artist list is sent on every
    // instance POST. Backend stages waitlist rows on each gig with
    // defer_kickoff=True (no per-gig email); a single kickoff call
    // after the loop fires ONE bundled email per artist for the whole
    // series via /api/series/{rgid}/hold/start.
    const _holdEnabledR = !!(holdCheckbox && holdCheckbox.checked);
    const _holdArtistIdsR = _holdEnabledR ? (window._holdArtistOrder || []) : [];
    // 2026-09-16: email toggle removed — hold always emails artists in
    // sequence.
    const _holdEmailR = true;

    // Create all gigs in the series with proper database fields
    const gigData = {
      start_time: startTime,
      end_time: endTime,
      title: titleInput.value,
      pay: pay,
      notes: notesInput.value,
        // Per-gig room spec. Always sends every key, null for the ones
        // left on the venue default — sending only the filled ones would
        // make clearing an override impossible.
        ...(window.gfGigSpec ? window.gfGigSpec.payload() : {}),
        // The per-lineup rungs, when this gig has any. {} when it does
        // not, which leaves a flat gig flat rather than writing a ladder
        // nobody asked for.
        ...(window.gfGigPay ? window.gfGigPay.payload() : {}),
      artist_type: artistType,
      band_formats: bandFormats,
        styles: gigStyles,
        repertoire: gigRepertoire,
      slots: slots,
      // Every date in the series inherits it. This is the path the
      // "build a whole year, then curate" workflow uses, so a draft
      // series must land draft on all 52 rows, not just the first.
      is_draft: (document.getElementById('gigSaveAsDraft')
                 && document.getElementById('gigSaveAsDraft').checked) ? 1 : 0,
      is_recurring: 1,
      recurring_group_id: recurringGroupId,
      recurring_interval_weeks: everyWeeks,
      recurring_days_of_week: selectedDays.join(','),
      recurring_end_type: endType,
      recurring_end_after: endAfter,
      recurring_end_by_date: endBy,
      hold_artist_ids: _holdArtistIdsR,
      hold_email_artists: _holdEmailR,
      hold_offer_window_hours: 24,
    };

    const _createdGigEntries = [];
    const _failedDates = [];
    const _todayStrR = (() => { const n = new Date(); return n.getFullYear()+'-'+String(n.getMonth()+1).padStart(2,'0')+'-'+String(n.getDate()).padStart(2,'0'); })();
    const _msDay = 86400000;

    // Audit fix (May 2026): the backend has no batched recurring endpoint,
    // so each occurrence is its own commit. If one fails midway, prior
    // commits are already live — surface partial-failure to the user
    // instead of silently exiting.
    for (const date of dates) {
      // ── Overlap check per date ──────────────────────────────────────────
      // Skip overlap check for the existing gig's own date when converting
      const skipId = (selectedGig && selectedGig._convertingToRecurring && date === selectedGig.date) ? selectedGig.id : null;
      const overlapMsg = await checkNewGigOverlap(date, slots, skipId);
      if (overlapMsg) {
        _failedDates.push({ date, reason: overlapMsg });
        continue;
      }
      // ──────────────────────────────────────────────────────────────────

      try {
        let createdId = null;
        // When converting an existing gig to recurring, update it instead of creating duplicate
        if (selectedGig && selectedGig._convertingToRecurring && date === selectedGig.date) {
          await api(`/gigs/${selectedGig.id}`, {
            method: "PUT",
            body: JSON.stringify({ ...gigData, date })
          });
          createdId = selectedGig.id;
        } else {
          const res = await api(`/venues/${venueId}/gigs`, {
            method: "POST",
            body: JSON.stringify({ ...gigData, date })
          });
          createdId = res && (res.gig_id || res.id);
        }
        if (createdId) {
          const daysUntil = Math.round((new Date(date + 'T00:00:00') - new Date(_todayStrR + 'T00:00:00')) / _msDay);
          if (daysUntil >= 0) {
            _createdGigEntries.push({ id: createdId, date, daysUntil, slotCount: slots.length });
          }
        }
      } catch (err) {
        _failedDates.push({ date, reason: (err && err.message) || 'Unknown error' });
      }
    }

    // Series-hold kickoff (Jul 2026). After every instance is staged,
    // tell the backend to fire ONE bundled offer email per artist
    // across the whole series. Per-gig rotation was deferred at
    // creation time so this single call drives the initial round.
    if (_holdEnabledR && _holdArtistIdsR.length > 0 && _createdGigEntries.length > 0) {
      try {
        await api(`/api/series/${recurringGroupId}/hold/start`, { method: 'POST', body: '{}' });
      } catch (_e) {
        // Hold-kickoff failure shouldn't block the create — the gigs
        // are already on the calendar; the venue can resolve via the
        // hold-management panel on any series instance.
        console.warn('series hold start failed', _e);
      }
    }

    // If any dates failed, tell the user — earlier ones were already created.
    if (_failedDates.length > 0) {
      const list = _failedDates.slice(0, 6).map(f => `<li><strong>${f.date}</strong>: ${f.reason}</li>`).join('');
      const more = _failedDates.length > 6 ? `<p style="margin:8px 0 0;">…and ${_failedDates.length - 6} more.</p>` : '';
      showStyledModal(
        `${_createdGigEntries.length} created, ${_failedDates.length} skipped`,
        `<p>Some occurrences in the series couldn't be created. The successful ones are already on your calendar.</p>
         <ul style="text-align:left;font-size:0.85rem;color:#fbbf24;line-height:1.6;">${list}</ul>${more}`,
        [{text:'OK',style:'ghost'}]
      );
    }

    modal.classList.add('hidden');
    invalidateGigs(); await renderCalendar(); // Make sure calendar refreshes
    // Held gigs are PRIVATE — they're hidden from the public list while
    // the hold rotation runs, so a blast email asking "Open these to
    // all artists?" is contradictory. Skip the blast prompt entirely
    // when the series ships with a hold (Jul 2026 fix).
    // A draft series blasts nobody either -- and this is the path that
    // matters most, since the workflow is "build the whole year, then
    // curate", i.e. 52 drafts at once.
    const _draftSeries = !!(document.getElementById('gigSaveAsDraft')
                            && document.getElementById('gigSaveAsDraft').checked);
    if (_draftSeries) {
      showGigSuccess(`${_createdGigEntries.length || dates.length} draft gig(s) saved. `
        + `Nobody has been notified — publish them when the calendar is ready.`);
    } else if (_holdEnabledR && _holdArtistIdsR.length > 0) {
      showGigSuccess("Recurring gigs created! Hold offers are going out to your artist list now.");
    } else if (_createdGigEntries.length > 0) {
      // Show blast prompt immediately — skip success modal so it isn't hidden behind blast
      _showNewGigBlastPrompt(_createdGigEntries, window.venueBlinkSettings || {}, venueId);
    } else {
      showGigSuccess("Recurring gigs created!");
    }
  }

  async function updateSingleGig(gigId, { silent = false } = {}) {
    // Get slots from the slot builder (per-slot artist types)
    const slots = getSlotData();
    if (slots.length > 0 && !validateSlots()) {
      return;
    }
    // Only hard-block on NEW gig creation, not edits
    // For edits: show a soft warning if artist_type is empty (blast matching may not work)
    if (slots.length > 0 && !selectedGig.id && !validateSlotArtistTypes()) {
      return;
    }
    if (slots.length > 0 && selectedGig.id) {
      const missingType = slots.some(s => !s.artist_type);
      if (missingType) {
        showAlert("⚠️ Warning: One or more slots have no Artist Type set. Automated blast emails use artist type for matching — without it, this gig won't appear in blasts. Saving anyway.");
      }
    }
    
    // Derive gig-level from first slot
    const artistType = slots.length > 0 ? (slots[0].artist_type || null) : null;
    const bandFormats = slots.length > 0 ? (slots[0].band_formats || null) : null;
    const gigStyles = slots.length > 0 ? (slots[0].styles || null) : null;
    const gigRepertoire = slots.length > 0 ? (slots[0].repertoire || null) : null;
    
    // Derive parent start/end from slots
    const startTime = slots.length > 0 ? slots[0].start_time : '';
    const endTime = slots.length > 0 ? slots[slots.length - 1].end_time : '';
    const pay = slots.length > 0 ? slots[0].pay : 0;

    // ── Frontend overlap check (only for the primary gig being edited, not batch) ─
    if (!silent && slots.length > 0 && selectedGig && selectedGig.date) {
      const overlapMsg = await checkNewGigOverlap(selectedGig.date, slots, gigId);
      if (overlapMsg) {
        showSlotError(overlapMsg);
        return;
      }
    }
    
    // Use dedicated booked-edit endpoint for booked gigs (preserves status, updates times/pay/title/notes)
    if (selectedGig && selectedGig._isBookedEdit) {
      await api(`/api/gigs/${gigId}/booked-edit`, {
        method: "PUT",
        body: JSON.stringify({
          title: titleInput.value,
          notes: notesInput.value,
        // Per-gig room spec. Always sends every key, null for the ones
        // left on the venue default — sending only the filled ones would
        // make clearing an override impossible.
        ...(window.gfGigSpec ? window.gfGigSpec.payload() : {}),
        // The per-lineup rungs, when this gig has any. {} when it does
        // not, which leaves a flat gig flat rather than writing a ladder
        // nobody asked for.
        ...(window.gfGigPay ? window.gfGigPay.payload() : {}),
          slots: slots
        })
      });
    } else {
      await api(`/gigs/${gigId}`, {
        method: "PUT",
        body: JSON.stringify({
          title: titleInput.value,
          start_time: startTime,
          end_time: endTime,
          pay: pay,
          notes: notesInput.value,
        // Per-gig room spec. Always sends every key, null for the ones
        // left on the venue default — sending only the filled ones would
        // make clearing an override impossible.
        ...(window.gfGigSpec ? window.gfGigSpec.payload() : {}),
        // The per-lineup rungs, when this gig has any. {} when it does
        // not, which leaves a flat gig flat rather than writing a ladder
        // nobody asked for.
        ...(window.gfGigPay ? window.gfGigPay.payload() : {}),
          artist_type: artistType,
          band_formats: bandFormats,
          styles: gigStyles,
          repertoire: gigRepertoire,
        repertoire: gigRepertoire,
          slots: slots
        })
      });
    }
    // ── Post-creation Hold start (Jun 2026) ─────────────────────────
    // If the venue toggled Hold ON in the edit modal AND this gig
    // wasn't already held, fire the new POST /hold/start endpoint
    // after the normal save. Lets a venue add a hold to any existing
    // open gig — feature parity with create-time hold setup. Skipped
    // for booked-edit (booked gigs aren't holdable) and for silent
    // saves (auto-saves shouldn't trigger an offer email).
    if (!silent && !(selectedGig && selectedGig._isBookedEdit)) {
      try {
        const _holdOn = document.getElementById('holdGigCheckbox')?.checked;
        const _alreadyHeld = !!(selectedGig && selectedGig.hold_status);
        if (_holdOn && !_alreadyHeld) {
          const artistIds = window._holdArtistOrder || [];
          if (artistIds.length > 0) {
            // 2026-09-16: hardcoded to true — the "Email artist(s)
            // immediately" toggle was removed.
            await api(`/api/gigs/${gigId}/hold/start`, {
              method: 'POST',
              body: JSON.stringify({
                artist_ids: artistIds,
                hold_email_artists: true,
                hold_offer_window_hours: 24,
              })
            });
            // Repaint the venue Pending Offers banner so the newly-
            // held gig shows up immediately (mirrors the create flow).
            if (typeof window.refreshVenueHoldOffersBanner === 'function') {
              try { window.refreshVenueHoldOffersBanner(); } catch (_) {}
            }
          }
        }
      } catch (e) {
        // Hold failure shouldn't kill the save — log and surface a
        // soft warning. The gig itself saved successfully.
        console.error('Hold setup failed:', e);
        if (typeof showAlert === 'function') {
          showAlert('Gig saved, but the Hold setup failed. Try opening the gig and toggling Hold again.', 'Hold not set');
        }
      }
    }

    /* TAKE IT OFF THE CALENDAR, if that is what was ticked (2026-12-03).
       After the edits land, never before: the venue asked for both, and
       a gig that was un-published but kept its old times would be the
       half-done version of this.

       `_wasPublished` is read from the gig as the modal opened, so this
       cannot fire on a night that was already a draft -- there the
       control is read-only and Publish This Gig is the way back.

       A failure here does NOT fail the save. The edits are committed by
       this point, and the server's own sentence is the useful thing to
       show: the three refusals it can give (a booked artist, a
       committed slot, somebody who answered) are all states where
       un-publishing is the wrong gesture and cancelling is the right
       one, and the venue needs to read that rather than "save
       failed". */
    const _draftChk = document.getElementById('gigSaveAsDraft');
    const _wantsUnpublish = !!(_draftChk && !_draftChk.disabled
                               && _draftChk.checked);
    /* THE OTHER DIRECTION (2026-12-04): un-ticking the box on a draft
       and saving publishes it. `update_gig` writes `is_draft` from the
       payload, so the row is already correct by the time this runs --
       what it does NOT do is fire what publishing fires: the catch-up
       blast and a hold rotation that being a draft deferred
       (`_kickoff_held_publishes`). The dedicated endpoint does both, and
       is idempotent on an already-published gig, so calling it is right
       whether or not the save already flipped the column.

       Through `gfPublishOneGig`, not a bare POST, so it opens the SAME
       confirmation every other publish opens -- the owner's 11-23 rule
       -- and the venue gets the chance to say who to email. That dialog
       can be cancelled, and cancelling it leaves the gig a draft, which
       is why the success line below reads the ANSWER rather than
       assuming. */
    const _wantsPublish = !!(_draftChk && !_draftChk.checked);
    const _wasPublished = !!(selectedGig && Number(selectedGig.is_draft) !== 1);
    let _published = false;
    if (_wantsPublish && !_wasPublished
        && typeof window.gfPublishOneGig === 'function') {
      try {
        const out = await window.gfPublishOneGig(parseInt(gigId, 10) || 0);
        _published = !!(out && out.published);
      } catch (e) {
        /* The edits are committed; the shared sequence shows its own
           error modal. Nothing more to say here. */
      }
    }
    let _unpublished = false;
    let _unpublishErr = '';
    if (_wantsUnpublish && _wasPublished) {
      try {
        const r = await fetch('/api/gigs/' + (parseInt(gigId, 10) || 0)
                              + '/unpublish',
                              { method: 'POST', credentials: 'include' });
        const b = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(b.detail || ('HTTP ' + r.status));
        _unpublished = true;
      } catch (e) {
        _unpublishErr = (e && e.message)
          || 'Could not take this gig off the calendar.';
      }
    }

    // Clear stale slots cache so next modal open re-fetches from DB
    if (selectedGig) delete selectedGig.slots;
    _recurringSnapshot = null; // discard snapshot — changes were saved
    if (!silent) {
      /* `_published` says nothing when the shared sequence already
         showed its own "Gig Published" modal -- two success dialogs for
         one press is the stacked-dialog shape this repo has a rule
         about. */
      if (!_published) {
        showGigSuccess(_unpublished
          ? "Gig updated and taken off the calendar. Artists can no longer "
            + "see it; nothing was deleted and any availability already "
            + "collected is kept."
          : "Gig updated!");
      }
      invalidateGigs(); await renderCalendar();
      if (_unpublishErr && typeof showAlert === 'function') {
        showAlert(_unpublishErr, 'Still published');
      }
    }
  }

  async function updateSeriesGigs(recurringGroupId, fromDate) {
    // Get slots from the slot builder (per-slot artist types)
    const slots = getSlotData();
    
    // Derive gig-level from first slot
    const artistType = slots.length > 0 ? (slots[0].artist_type || null) : null;
    const bandFormats = slots.length > 0 ? (slots[0].band_formats || null) : null;
    const gigStyles = slots.length > 0 ? (slots[0].styles || null) : null;
    const gigRepertoire = slots.length > 0 ? (slots[0].repertoire || null) : null;

    // Read recurring settings from the UI form fields (user may have changed them)
    // Fall back to selectedGig cache only if the form field is empty
    const _recurWeeksEl = document.getElementById('recurWeeks');
    const _endAfterEl   = document.getElementById('endAfter');
    const _endByEl      = document.getElementById('endBy');
    const _endTypeRadio = document.querySelector('input[name="endType"]:checked');

    const everyWeeks = parseInt(_recurWeeksEl?.value) || selectedGig.recurring_interval_weeks || 1;

    // For days: if the recurring options panel is visible, read from checkboxes
    // Otherwise fall back to selectedGig cache
    const _recurOpts = document.getElementById('recurringOptions');
    let existingDays;
    if (_recurOpts && _recurOpts.style.display !== 'none') {
      const _days = [];
      if (document.getElementById('daySun')?.checked) _days.push('0');
      if (document.getElementById('dayMon')?.checked) _days.push('1');
      if (document.getElementById('dayTue')?.checked) _days.push('2');
      if (document.getElementById('dayWed')?.checked) _days.push('3');
      if (document.getElementById('dayThu')?.checked) _days.push('4');
      if (document.getElementById('dayFri')?.checked) _days.push('5');
      if (document.getElementById('daySat')?.checked) _days.push('6');
      existingDays = _days.join(',') || selectedGig.recurring_days_of_week || '';
    } else {
      existingDays = selectedGig.recurring_days_of_week || '';
    }

    const endType = _endTypeRadio?.value || 
                    ((selectedGig.recurring_end_type && selectedGig.recurring_end_type !== 'never') 
                      ? selectedGig.recurring_end_type : 'after');
    const endAfter = endType === 'after'
      ? (parseInt(_endAfterEl?.value) || selectedGig.recurring_end_after || null)
      : null;
    // 2026-09-10: convert the picker's display value (mm/dd/yyyy) to
    // ISO (yyyy-mm-dd) before sending — the backend's
    // generate_recurring_dates_backend uses strptime('%Y-%m-%d'), so a
    // display-formatted value silently threw ValueError and the update
    // endpoint returned 500 with the series unchanged. Fallback keeps
    // the stored ISO on the gig row if the input's empty.
    const endBy = endType === 'by'
      ? ((typeof _dispToIso === 'function' && _endByEl?.value ? _dispToIso(_endByEl.value) : _endByEl?.value)
         || selectedGig.recurring_end_by_date
         || null)
      : null;

    // Get slot data for start/end/pay
    const startTime = slots.length > 0 ? slots[0].start_time : '';
    const endTime = slots.length > 0 ? slots[slots.length - 1].end_time : '';
    const pay = slots.length > 0 ? slots[0].pay : 0;

    // ── Overlap check: verify no OTHER gig on any affected series date conflicts ──
    if (slots.length > 0) {
      if (gigsCacheDirty) await refreshGigs();
      // Get all dates in this series from fromDate forward
      const seriesDates = venueGigsCache
        .filter(g => g.recurring_group_id === recurringGroupId && g.date >= fromDate)
        .map(g => g.date);
      for (const date of seriesDates) {
        const overlapMsg = await checkNewGigOverlap(date, slots,
          // exclude ALL gigs in this series on that date
          venueGigsCache.filter(g => g.recurring_group_id === recurringGroupId && g.date === date).map(g => g.id)[0]
        );
        if (overlapMsg) {
          // checkNewGigOverlap excludes only one ID — for series we need to exclude all in series
          // Re-check manually excluding all series gig IDs
          const seriesIds = new Set(venueGigsCache
            .filter(g => g.recurring_group_id === recurringGroupId)
            .map(g => g.id));
          const sameDayOtherGigs = venueGigsCache.filter(g =>
            g.date === date && !seriesIds.has(g.id) && g.status !== 'cancelled'
          );
          let conflict = false;
          for (const slot of slots) {
            const ns = slot.start_time, ne = slot.end_time;
            if (!ns || !ne) continue;
            for (const eg of sameDayOtherGigs) {
              const ws = eg.start_time, we = eg.end_time;
              if (ws && we && _timesOverlap(ns, ne, ws, we)) {
                const fmt = t => { const [h, m] = t.split(':'); const hr = +h; return `${hr > 12 ? hr-12 : hr||12}:${m} ${hr >= 12 ? 'PM' : 'AM'}`; };
                showSlotError(`${date}: slot ${fmt(ns)}–${fmt(ne)} overlaps an existing gig (${fmt(ws)}–${fmt(we)}). Please choose a different time.`);
                conflict = true;
                break;
              }
            }
            if (conflict) break;
          }
          if (conflict) return;
        }
      }
    }
    // ─────────────────────────────────────────────────────────────────────

    // Call update-series endpoint — passes slots so backend updates per-slot data too
    const _seriesResult = await api(`/venues/${venueId}/gigs/recurring/${recurringGroupId}/update-series`, {
      method: "PUT",
      body: JSON.stringify({
        from_date: fromDate,
        title: titleInput.value,
        start_time: startTime,
        end_time: endTime,
        pay: pay,
        notes: notesInput.value,
        // Per-gig room spec. Always sends every key, null for the ones
        // left on the venue default — sending only the filled ones would
        // make clearing an override impossible.
        ...(window.gfGigSpec ? window.gfGigSpec.payload() : {}),
        // The per-lineup rungs, when this gig has any. {} when it does
        // not, which leaves a flat gig flat rather than writing a ladder
        // nobody asked for.
        ...(window.gfGigPay ? window.gfGigPay.payload() : {}),
        artist_type: artistType,
        band_formats: bandFormats,
        styles: gigStyles,
        repertoire: gigRepertoire,
        slots: slots,
        // Preserve existing recurring settings
        recurring_interval_weeks: everyWeeks,
        recurring_days_of_week: existingDays,
        recurring_end_type: endType,
        recurring_end_after: endAfter,
        recurring_end_by_date: endBy,
        ...(updateSeriesGigs._extraParams || {})
      })
    });
    delete updateSeriesGigs._extraParams;

    // Handle overlap conflicts — show modal so venue can decide
    if (_seriesResult && _seriesResult.conflicts && _seriesResult.conflicts.length > 0) {
      const fmtDate = d => { const [y,m,day] = d.split('-'); return new Date(parseInt(y),parseInt(m)-1,parseInt(day)).toLocaleDateString('en-US',{month:'numeric',day:'numeric',year:'2-digit'}); };
      // Audit fix (May 2026 part 7): escape `existing_title` and `existing_times`
      // — they come from another gig's DB row and could include user-controlled
      // text. Without escape, a venue-supplied title with `<img onerror>` would
      // run JS in this confirmation modal.
      const conflictList = _seriesResult.conflicts.map(c =>
        `<tr>
          <td style="padding:7px 10px;font-size:0.85rem;color:#f0f0f0;white-space:nowrap;">${_vcg_esc(fmtDate(c.date))}</td>
          <td style="padding:7px 10px;font-size:0.82rem;color:#fcd34d;">${_vcg_esc(c.existing_title)} (${_vcg_esc(c.existing_times)})</td>
        </tr>`
      ).join('');

      await new Promise(resolve => {
        // Phase 2 migration: was an inline DOM-builder. Now uses
        // showStyledModal — warning tone (amber stripe + amber title)
        // since this is a "destructive action confirmation". The conflict
        // table renders inside the modal body via raw HTML.
        const conflictTableHtml =
          '<p>The following dates already have a gig at overlapping times:</p>' +
          '<div class="gf-panel" style="padding:0;margin-top:10px;max-height:200px;overflow-y:auto;">' +
            '<table style="width:100%;border-collapse:collapse;font-size:0.83rem;">' +
              '<thead><tr style="border-bottom:1px solid var(--border);">' +
                '<th style="padding:8px 12px;text-align:left;font-size:0.72rem;color:var(--text-gray);text-transform:uppercase;">Date</th>' +
                '<th style="padding:8px 12px;text-align:left;font-size:0.72rem;color:var(--text-gray);text-transform:uppercase;">Existing Gig</th>' +
              '</tr></thead>' +
              '<tbody>' + conflictList + '</tbody>' +
            '</table>' +
          '</div>' +
          '<p style="margin-top:14px;">What would you like to do?</p>';

        window.showStyledModal(
          '⚠️ Time Conflicts Found',
          conflictTableHtml,
          [
            { text: 'Cancel',           style: 'ghost',   onClick: () => resolve('cancel') },
            { text: 'Allow Overlap',    style: 'primary', onClick: () => {
                updateSeriesGigs._extraParams = { force_overlap: true };
                resolve('allow');
              } },
            { text: 'Skip those dates', style: 'danger',  onClick: () => {
                updateSeriesGigs._extraParams = { skip_dates: _seriesResult.conflicts.map(c => c.date) };
                resolve('skip');
              } },
          ],
          { size: 'lg', tone: 'warning', onClose: () => resolve('cancel') }
        );
      }).then(async choice => {
        if (choice === 'cancel') return;
        // Re-call with the extra params set above
        await updateSeriesGigs(recurringGroupId, fromDate);
        return; // Early return — the recursive call will show success
      });
      return; // Don't show success here — handled in recursive call or cancelled
    }

    // Audit fix (May 2026 part 7): surface `skipped_inflight` so the venue
    // knows N gigs were preserved because they had bookings or contracts in
    // progress. Without this, the "updated cleanly" success message hides
    // the fact that some gigs in the series weren't rebuilt.
    const _sk = (_seriesResult && _seriesResult.skipped_inflight) || 0;
    if (_sk > 0) {
      showGigSuccess(`Recurring gigs updated — ${_sk} gig${_sk === 1 ? '' : 's'} kept because ${_sk === 1 ? 'it has' : 'they have'} bookings or contracts in progress.`);
    } else {
      showGigSuccess("Recurring gigs updated!");
    }
    invalidateGigs(); await renderCalendar();
  }

  function generateRecurringDates() {
    // Get inputs
    const everyWeeks = parseInt(document.getElementById('recurWeeks').value) || 1;
    
    // Get selected days (0=Sunday, 1=Monday, ..., 6=Saturday)
    const selectedDays = [];
    if (document.getElementById('daySun').checked) selectedDays.push(0);
    if (document.getElementById('dayMon').checked) selectedDays.push(1);
    if (document.getElementById('dayTue').checked) selectedDays.push(2);
    if (document.getElementById('dayWed').checked) selectedDays.push(3);
    if (document.getElementById('dayThu').checked) selectedDays.push(4);
    if (document.getElementById('dayFri').checked) selectedDays.push(5);
    if (document.getElementById('daySat').checked) selectedDays.push(6);

    if (selectedDays.length === 0) return [];
    selectedDays.sort((a, b) => a - b);

    // Get end condition
    const endType = document.querySelector('input[name="endType"]:checked')?.value;
    let maxWeeks = null;  // v97: Changed from maxOccurrences - now counts WEEKS not total gigs
    let endByDate = null;

    if (endType === 'by') {
      endByDate = endByInput.value; // Keep as string "YYYY-MM-DD"
    } else if (endType === 'after') {
      // v97: "occurrences" now means WEEKS - so 10 occurrences with Fri+Sat = 10 Fridays + 10 Saturdays
      maxWeeks = parseInt(endAfterInput.value) || 52;
    } else {
      maxWeeks = 52; // Default to 52 weeks (1 year)
    }
    // Audit fix (May 2026): hard cap recurring series at 104 weeks (2 years)
    // — without this, a fat-fingered "1000 occurrences" or paste-typo would
    // create hundreds of gigs in one click. Backend has no batched recurring
    // endpoint, so each occurrence is an independent commit.
    if (maxWeeks != null && maxWeeks > 104) maxWeeks = 104;

    const dates = [];
    
    // Parse clicked date
    const [year, month, day] = selectedDate.split('-').map(Number);
    let currentDate = new Date(year, month - 1, day); // month is 0-indexed in Date constructor
    const clickedDayOfWeek = currentDate.getDay();
    

    // If the clicked day is one of the selected days, start from it
    // Otherwise start from the first selected day in the next week
    let weekOffset = 0;
    let weeksGenerated = 0; // v97: Track weeks, not total gigs
    
    // Generate dates
    let safetyCounter = 0;
    while (safetyCounter < 500) {
      safetyCounter++;
      
      // v97: Check if we've generated enough weeks BEFORE processing this week
      if (maxWeeks && weeksGenerated >= maxWeeks) {
        return dates;
      }
      
      let addedGigThisWeek = false;
      
      for (const targetDayOfWeek of selectedDays) {
        // Calculate the date for this target day in the current week iteration
        const daysFromClickedDay = targetDayOfWeek - clickedDayOfWeek;
        const weeksToAdd = weekOffset * everyWeeks;
        const totalDaysToAdd = (weeksToAdd * 7) + daysFromClickedDay;
        
        const gigDate = new Date(year, month - 1, day + totalDaysToAdd);
        
        // Only include if on or after clicked date
        if (gigDate < currentDate) continue;
        
        // Format as YYYY-MM-DD
        const gigYear = gigDate.getFullYear();
        const gigMonth = String(gigDate.getMonth() + 1).padStart(2, '0');
        const gigDay = String(gigDate.getDate()).padStart(2, '0');
        const dateStr = `${gigYear}-${gigMonth}-${gigDay}`;
        
        // Check end by date condition
        if (endByDate && dateStr > endByDate) {
          return dates;
        }
        
        dates.push(dateStr);
        addedGigThisWeek = true;
      }
      
      // v97: Only count a week if we added at least one gig
      if (addedGigThisWeek) {
        weeksGenerated++;
      }
      
      weekOffset++;
    }
    
    return dates;
  }
  

  deleteBtn.onclick = async () => {
    if (!selectedGig.id) return;

    const cancelGigBtn = document.getElementById("cancelGig");
    const gigArtistInfo = document.getElementById("gigArtistInfo");
    
    // Check if this gig is part of a recurring series (only for open gigs).
    // 2026-09-10: series modal is skipped when we've already asked the
    // venue "This Gig Only" vs "All Gigs in Series" — the flag is set by
    // seriesEditThis so the cancel-mode radios (Keep Open / Show
    // Cancelled / Delete Entirely) still get shown for a single-gig
    // delete from a recurring series.
    if (selectedGig.recurring_group_id
        && selectedGig.status !== "booked"
        && !selectedGig._skipSeriesModal) {
      showSeriesModal('delete');
      return;
    }
    // One-shot flag — reset after we routed past the series modal so a
    // subsequent unrelated click doesn't inherit it.
    if (selectedGig) selectedGig._skipSeriesModal = false;
    
    // 2026-09-10: consolidated cancel/delete flow. Every gig is
    // slot-shaped (post-backfill is_multi_slot=1 across the board), so
    // the old "if multi-slot else single-artist" branch is gone. This
    // is now the single canonical Delete Gig flow:
    //
    //   • gigs with 1+ booked slot → dialog with 3 radios
    //     (Keep Open / Show Cancelled / Delete Entirely), reason box,
    //     and a warning listing which artists get notified
    //   • gigs with 0 booked slots → dialog with 2 radios
    //     (Show Cancelled / Delete Entirely) since "Keep Open" would
    //     be a no-op on an already-open unbooked gig, and no reason
    //     box since nobody's getting a notification
    //
    // Both paths POST to /api/gigs/{id}/with-slots with keep_open /
    // keep_cancelled flags. The old /api/gigs/{id}/cancel endpoint
    // stays live as an artist-side cancel path but isn't used from
    // this button anymore.
    const bookedCount = parseInt(deleteBtn.dataset.bookedCount || '0');

    if (cancelGigBtn && cancelGigBtn.dataset.cancelMode !== "true") {
      cancelGigBtn.dataset.cancelMode = "true";

      // One builder for all three outcome rows (2026-11-20). They used to
      // be three hand-written <table> strings carrying their own sizes and
      // paddings, so *"make these fonts a little smaller"* meant editing
      // the same numbers in three places and hoping.
      //
      // 12.5px rather than 14px because of one line: "Show as Cancelled on
      // Calendar? (keep visible with CANCELLED badge - not bookable)" is
      // ~81 characters against about 584px of usable width, which needs
      // ~567px at 14px -- and the bold parenthetical pushes it over and
      // wraps it. ~505px at 12.5px. It still wraps under 600px where the
      // modal clamps to the viewport, which is correct.
      const _optRow = (value, checked, label, hint, hintColor, last) => `
        <table style="border-collapse:collapse;${last ? '' : 'margin-bottom:7px;'}"><tr>
          <td style="padding:0; vertical-align:middle; padding-right:7px;"><input type="radio" name="cancelMode" value="${value}" ${checked} style="width:15px;height:15px;cursor:pointer;margin:0;display:block;"></td>
          <td style="padding:0; vertical-align:middle; color:#d1d5db; font-size:12.5px; line-height:1.45;">${label} <span style="color:${hintColor};font-weight:600;">${hint}</span></td>
        </tr></table>`;

      let bookedArtistsHtml = '';
      let reasonHtml = '';
      let keepOpenRadio = '';
      if (bookedCount > 0) {
        // Look up which artists will be notified. Audit fix Jul 2026:
        // escape each name BEFORE joining so a hostile artist name
        // like `</strong><script>…</script>` can't XSS the venue.
        let bookedArtists = [];
        try {
          const slotsRes = await fetch(`/api/gigs/${selectedGig.id}/slots`, { credentials: 'include' });
          if (slotsRes.ok) {
            const slots = await slotsRes.json();
            bookedArtists = slots.filter(s => s.status === 'booked').map(s => s.artist_name || 'Unknown Artist');
          }
        } catch (_) {}
        const artistList = bookedArtists.length > 0 ? bookedArtists.map(esc).join(', ') : 'Booked artists';
        bookedArtistsHtml = `
          <p style="color: #ef4444; margin: 0 0 12px 0; line-height: 1.6;">
            <strong>⚠️ This gig has ${bookedCount} booked slot${bookedCount > 1 ? 's' : ''}.</strong><br/>
            <strong>${artistList}</strong> will be notified. We recommend communicating with the artist${bookedCount > 1 ? 's' : ''} so they understand why the gig is being cancelled.
          </p>`;
        reasonHtml = `
          <label style="display: flex; flex-direction: column; gap: 8px; margin-bottom: 16px;">
            <span style="font-weight: 500; color: #ffffff;">Reason For Cancelling:</span>
            <textarea id="cancelReason" rows="3" placeholder="Explain why you're cancelling this gig..." style="width: 100%;"></textarea>
          </label>`;
        keepOpenRadio = _optRow(
          'keep_open', 'checked', 'Keep Gig Open?',
          '(re-list as available to book)', '#22c55e');
      }
      // 2026-11-19, the owner: *"i just deleted the gig and it shows up as
      // gig bubble 'Cancelled'...i deleted it, it should be removed
      // completely!!!"*
      //
      // This used to pre-select "Show as Cancelled" for an unbooked gig,
      // so pressing Delete and confirming left the gig on the calendar
      // with a CANCELLED stamp. It is also where the earlier "weird gig
      // bubble I can't click" came from: a deleted gig that had not been
      // deleted.
      //
      // The default now follows what is at stake. UNBOOKED: nobody is
      // relying on the date, so Delete means delete. BOOKED: an artist is
      // holding it and will be notified, so the default stays
      // non-destructive (keep_open, set above) and deletion has to be
      // chosen deliberately. Every option is still offered either way.
      const keepCancelledChecked = '';
      const deleteGigChecked = bookedCount > 0 ? '' : 'checked';

      // 2026-11-20, the owner: *"i hit Delete button, and this section
      // says 'After cancelling:'...kinda weird, change to 'After
      // Removing:'"*. Conditional rather than renamed outright: on a
      // BOOKED gig the button says "Cancel Gig" and artists are being
      // told the night is off, so "cancelling" is the accurate word
      // there. It reads oddly only where nothing is booked and nothing
      // is being cancelled -- so it follows the button.
      const outcomeHeading = bookedCount > 0 ? "After Cancelling:"
                                             : "After Removing:";

      // Delete above Show as Cancelled, per the owner. It also puts the
      // destructive option next to the button about to perform it.
      const cancellationHTML = `
        <div id="cancellationSection" style="margin-top: 24px; padding: 16px; background: rgba(239, 68, 68, 0.15); border: 1px solid rgba(239, 68, 68, 0.3); border-radius: 8px;">
          ${bookedArtistsHtml}
          ${reasonHtml}
          <div style="margin-bottom: 8px; font-weight: 500; color: #ffffff; font-size: 13px;">${outcomeHeading}</div>
          ${keepOpenRadio}
          ${_optRow('delete_gig', deleteGigChecked, 'Delete Gig Entirely?',
                    '(remove from calendar)', '#ef4444')}
          ${_optRow('keep_cancelled', keepCancelledChecked,
                    'Show as Cancelled on Calendar?',
                    '(keep visible with CANCELLED badge — not bookable)',
                    '#f59e0b', true)}
        </div>
      `;

      gigArtistInfo.insertAdjacentHTML('beforeend', cancellationHTML);

      // 2026-11-19, the owner: *"clicking Delete button first time,
      // nothing happens, i have to click it a second time for it to
      // delete."*
      //
      // `#gigArtistInfo` is `display:none` in the page and is set back to
      // `none` by the open-gig modal path, which has no booked artists to
      // describe. The booked-gig paths flip it to `block`; this handler
      // appended into it without checking. So the confirmation panel was
      // invisible on exactly the gigs that have nothing booked -- which is
      // why every cancellation of a BOOKED gig has always shown it, and
      // why this went unnoticed.
      //
      // The radios themselves worked fine in there (`:checked` does not
      // care about visibility), so the second click really did delete the
      // right thing. Nobody could see what they were confirming.
      gigArtistInfo.style.display = "block";
      const _cancelPanel = document.getElementById("cancellationSection");
      if (_cancelPanel && _cancelPanel.scrollIntoView) {
        // A panel below the fold and a panel that never rendered look
        // identical from the chair. The modal is taller than the screen as
        // soon as a gig has a few slots.
        try {
          _cancelPanel.scrollIntoView({ behavior: "smooth", block: "nearest" });
        } catch (_) {
          _cancelPanel.scrollIntoView();
        }
      }

      // Name the outcome, and name it as a CONFIRMATION. This said
      // "Delete Gig" where the button had read "Delete Event" -- two words
      // apart, which with an invisible panel was the whole of the feedback
      // for the first click.
      deleteBtn.textContent = bookedCount > 0 ? "Confirm Cancel Gig" : "Confirm Delete";
      deleteBtn.style.background = "#dc3545";
      if (cancelGigBtn) cancelGigBtn.textContent = "Close";
      return;
    }

    // Second click — apply the chosen mode.
    const cancelReason = document.getElementById("cancelReason")?.value || "";
    // The fallback has to agree with the radio that is pre-checked, or the
    // dialog and the request disagree the moment the radio is missing. For
    // an unbooked gig that is `delete_gig` now (2026-11-19) -- it used to
    // say `keep_cancelled` here, which is the exact outcome the owner
    // objected to: *"i deleted it, it should be removed completely!!!"*.
    // Unreachable while the radio renders, which is why it was free to
    // drift; a stale cached page is how it would stop being unreachable.
    const _cancelMode = document.querySelector('input[name="cancelMode"]:checked')?.value
                     ?? (bookedCount > 0 ? 'keep_open' : 'delete_gig');
    const keepOpen = _cancelMode === 'keep_open';
    const keepCancelled = _cancelMode === 'keep_cancelled';
    deleteBtn.disabled = true;
    // Say which of the three outcomes is in flight. The owner, watching a
    // delete: *"When clicking Delete Gig, it shows 'Cancelling...'"* -- on
    // the button they had just pressed labelled Delete Gig, for a gig
    // nobody had booked. Nothing was being cancelled.
    deleteBtn.textContent = _cancelMode === 'delete_gig' ? 'Deleting...'
                          : _cancelMode === 'keep_cancelled' ? 'Cancelling...'
                          : 'Reopening...';
    try {
      const resp = await fetch(`/api/gigs/${selectedGig.id}/with-slots`, {
        method: 'DELETE',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ cancellation_reason: cancelReason, keep_open: keepOpen, keep_cancelled: keepCancelled })
      });
      if (!resp.ok) {
        // Audit fix (May 2026 part 3): surface FastAPI detail body so
        // charged-transaction / locked-gig errors are actionable.
        let _detail = '';
        try { const _j = await resp.json(); _detail = _j && _j.detail ? _j.detail : ''; } catch (_) {}
        throw new Error(_detail || `Server returned ${resp.status}`);
      }

      if (window.activityCenterVenue) await window.activityCenterVenue.loadNotifications();
      if (window.myArtists) { await myArtists.loadArtists(); myArtists.render(); }
      // Refresh Payments tab — cancellation deletes the gig's transactions.
      if (typeof loadVenueBillingHistory === 'function') await loadVenueBillingHistory();

      invalidateGigs(); await renderCalendar();
      // Repaint the venue Pending Offers banner immediately so a
      // held gig that was just cancelled disappears from the top
      // strip without waiting for the 60s poll (Jun 2026 user
      // report — banner showed "1 Pending Hold" for ~a minute
      // after the gig was already gone from the calendar).
      if (typeof window.refreshVenueHoldOffersBanner === 'function') {
        try { window.refreshVenueHoldOffersBanner(); } catch (_) {}
      }
      const _successMsg = _cancelMode === 'delete_gig'
        ? 'Gig deleted'
        : _cancelMode === 'keep_cancelled' ? 'Gig marked as cancelled' : 'Gig cancelled';
      showGigSuccess(_successMsg);
    } catch (e) {
      deleteBtn.disabled = false;
      deleteBtn.textContent = bookedCount > 0 ? 'Confirm Cancel Gig' : 'Confirm';
      showAlert("Failed to cancel gig: " + e.message);
    }
  };

  cancelBtn.onclick = () => {
    // Unsaved-changes guard. If the user made edits since open, ask
    // before closing — site-styled showConfirm rather than the native
    // browser dialog. Three paths:
    //   Save Changes   → click the Save button (existing handler)
    //   Discard        → close without saving
    //   Keep Editing   → return to modal (do nothing)
    const _hasDirty = !!window._gigModalDirty;
    const _doClose = () => {
      const cancellationSection = document.getElementById("cancellationSection");
      if (cancellationSection) cancellationSection.remove();
      cancelBtn.dataset.cancelMode = "false";
      recurringCheckbox.disabled = false;
      _restoreRecurringSnapshot();
      window._gigModalDirty = false;
      modal.classList.add("hidden");
    };
    if (_hasDirty && window.showConfirm) {
      window.showConfirm(
        'Unsaved changes',
        'You have unsaved changes to this gig. Save them, or discard and close?',
        () => {
          // SAVE branch — trigger the existing Save button click. Its
          // handler will close the modal on success, so we don't call
          // _doClose here.
          const _save = document.getElementById('saveGig');
          if (_save) _save.click();
        },
        () => {
          // CANCEL/DISCARD branch — close without saving.
          _doClose();
        },
        {
          confirmLabel: 'Save Changes',
          cancelLabel:  'Discard & Close',
          confirmStyle: 'primary',
          tone:         'warning',
        }
      );
      return;
    }
    _doClose();
  };

  // ===================================
  // SERIES MODAL FUNCTIONS
  // ===================================
  const seriesModal = document.getElementById("seriesModal");
  const seriesModalTitle = document.getElementById("seriesModalTitle");
  const seriesEditThis = document.getElementById("seriesEditThis");
  const seriesEditAll = document.getElementById("seriesEditAll");
  const seriesCancelBtn = document.getElementById("seriesCancelBtn");

  let seriesAction = null; // 'edit' or 'delete'

  function showSeriesModal(action) {
    seriesAction = action;
    
    if (action === 'edit') {
      seriesModalTitle.textContent = "Edit Recurring Gig";
      seriesEditThis.textContent = "This Gig Only";
      seriesEditAll.textContent = "All Gigs in Series";
    } else {
      seriesModalTitle.textContent = "Delete Recurring Gig";
      seriesEditThis.textContent = "This Gig Only";
      seriesEditAll.textContent = "All Gigs in Series";
    }
    
    seriesModal.classList.remove("hidden");
  }

  seriesEditThis.onclick = async () => {
    seriesModal.classList.add("hidden");
    
    if (seriesAction === 'edit') {
      // Phase 2 migration: was an inline DOM-builder confirm. Now uses
      // showStyledModal — warning tone since it's a "you sure?" prompt
      // for a permanent action.
      window.showStyledModal(
        '📋 Save as Standalone Gig?',
        '<p>This gig will be <strong style="color:#f59e0b;">removed from the recurring series</strong> and saved as a standalone gig with your changes. The other gigs in the series won\'t be affected.</p>',
        [
          { text: 'Cancel', style: 'ghost', onClick: () => { seriesModal.classList.remove("hidden"); } },
          { text: 'OK, Save Changes', style: 'primary',
            onClick: async () => {
              /* Async handler -- `gf-modals` keeps the dialog open and
                 leaves the close to it. Closed before the await, so the
                 "Save Failed" modal below cannot stack on a confirmation
                 that is still on screen. */
              if (typeof window.closeAllModals === 'function') {
                try { window.closeAllModals(); } catch (_e) { /* none open */ }
              }
              try {
                await api(`/api/gigs/${selectedGig.id}/detach-series`, { method: 'POST' });
                selectedGig = Object.assign({}, selectedGig, { recurring_group_id: null, is_recurring: 0 });
                if (venueGigsCache) {
                  const idx = venueGigsCache.findIndex(g => g.id === selectedGig.id);
                  if (idx !== -1) venueGigsCache[idx] = Object.assign({}, venueGigsCache[idx], { recurring_group_id: null, is_recurring: 0 });
                }
                await updateSingleGig(selectedGig.id);
              } catch (e) {
                window.showErrorModal('Save Failed', e.message || 'Could not save the gig.');
              }
            }
          },
        ],
        { size: 'sm', tone: 'warning' }
      );

    } else if (seriesAction === 'delete') {
      // 2026-09-10: instead of an immediate hard-delete, route the
      // user through the same cancel-mode radios (Keep Open / Show
      // Cancelled on Calendar / Delete Entirely) that a non-recurring
      // gig gets. The _skipSeriesModal flag stops the delete handler
      // from bouncing back into the series modal we just closed.
      if (selectedGig) selectedGig._skipSeriesModal = true;
      deleteBtn.click();
    }
  };

  seriesEditAll.onclick = async () => {
    seriesModal.classList.add("hidden");
    
    if (seriesAction === 'edit') {
      // Update all FUTURE gigs in series (including this one)
      await updateSeriesGigs(selectedGig.recurring_group_id,
        // Use EARLIEST gig in the series as from_date so all gigs get updated
        // (not just from the clicked gig forward)
        (() => {
          const seriesGigs = (venueGigsCache || [])
            .filter(g => g.recurring_group_id === selectedGig.recurring_group_id)
            .map(g => g.date)
            .sort();
          return seriesGigs.length ? seriesGigs[0] : selectedGig.date;
        })()
      );
    } else if (seriesAction === 'delete') {
      // Delete ALL gigs in series (past and future)
      try {
        const delResult = await api(`/venues/${venueId}/gigs/recurring/${selectedGig.recurring_group_id}?from_date=1900-01-01`, { 
          method: "DELETE" 
        });
        const skipped = delResult && delResult.skipped_dates && delResult.skipped_dates.length;
        if (skipped) {
          const fmt = d => { const [y,m,day] = d.split('-'); return new Date(y,m-1,day).toLocaleDateString('en-US',{month:'short',day:'numeric',year:'numeric'}); };
          showGigSuccess(`Series deleted — ${delResult.deleted} gig(s) removed.<br><br><strong style="color:#f59e0b;">⚠️ ${skipped} gig(s) kept (active bookings):</strong><br>${delResult.skipped_dates.map(fmt).join(', ')}`);
        } else {
          showGigSuccess(`Series deleted — ${delResult ? delResult.deleted : ''} gig(s) removed.`);
        }
        invalidateGigs(); await renderCalendar();
      } catch (e) {
        showAlert("Failed to delete series: " + e.message);
      }
    }
  };

  seriesCancelBtn.onclick = () => {
    seriesModal.classList.add("hidden");
  };

  // SELECT GIGS MODAL
  const selectGigsModal = document.getElementById("selectGigsModal");
  const selectGigsModalTitle = document.getElementById("selectGigsModalTitle");
  const gigSelectionList = document.getElementById("gigSelectionList");
  const selectAllGigs = document.getElementById("selectAllGigs");
  const confirmSelectedGigs = document.getElementById("confirmSelectedGigs");
  const closeSelectGigs = document.getElementById("closeSelectGigs");
  const seriesSelectGigs = document.getElementById("seriesSelectGigs");
  
  let selectedGigsToUpdate = [];

  seriesSelectGigs.onclick = async () => {
    seriesModal.classList.add("hidden");
    
    // Update modal title and button text based on action
    if (seriesAction === 'edit') {
      selectGigsModalTitle.textContent = "Select Gigs to Save";
      confirmSelectedGigs.textContent = "Save Gig(s)";
    } else {
      selectGigsModalTitle.textContent = "Select Gigs to Delete";
      confirmSelectedGigs.textContent = "Delete Gig(s)";
      confirmSelectedGigs.className = "btn danger";
    }
    
    // Fetch all gigs in the series
    try {
      // Fetch all venue gigs and filter by recurring_group_id
      if (gigsCacheDirty) await refreshGigs();
      const allGigs = venueGigsCache;
      const seriesGigs = allGigs.filter(g => g.recurring_group_id === selectedGig.recurring_group_id);
      
      // Filter to only show future gigs (including today)
      const today = new Date();
      today.setHours(0, 0, 0, 0);
      const futureGigs = seriesGigs.filter(g => {
        const gigDate = (() => { const _m = g.date.match(/(\d{4})-(\d{2})-(\d{2})/); return _m ? new Date(parseInt(_m[1]), parseInt(_m[2])-1, parseInt(_m[3])) : new Date(g.date); })();
        gigDate.setHours(0, 0, 0, 0);
        return gigDate >= today;
      });
      
      // Sort by date
      futureGigs.sort((a, b) => new Date(a.date) - new Date(b.date));
      
      // Populate the list
      gigSelectionList.innerHTML = '';
      futureGigs.forEach(gig => {
        const gigDiv = document.createElement('div');
        gigDiv.style.cssText = 'display: flex; align-items: center; gap: 8px; padding: 8px; margin: 4px 0; background: rgba(255,255,255,0.05); border-radius: 4px; cursor: pointer;';
        
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.value = gig.id;
        checkbox.id = `gig-${gig.id}`;
        checkbox.className = 'gig-checkbox';
        checkbox.style.cssText = 'width: 16px; height: 16px;';
        
        const label = document.createElement('label');
        label.htmlFor = `gig-${gig.id}`;
        label.style.cssText = 'flex: 1; cursor: pointer; color: var(--text);';
        label.textContent = formatDateForDisplay(gig.date);
        
        gigDiv.appendChild(checkbox);
        gigDiv.appendChild(label);
        gigSelectionList.appendChild(gigDiv);
        
        // Make the whole div clickable
        gigDiv.onclick = (e) => {
          if (e.target !== checkbox) {
            checkbox.checked = !checkbox.checked;
            updateSelectAllState();
          }
        };
        
        checkbox.onchange = updateSelectAllState;
      });
      
      // Reset select all
      selectAllGigs.checked = false;
      
      selectGigsModal.classList.remove("hidden");
    } catch (e) {
      showAlert("Failed to load series gigs: " + e.message);
    }
  };
  
  function updateSelectAllState() {
    const checkboxes = document.querySelectorAll('.gig-checkbox');
    const allChecked = Array.from(checkboxes).every(cb => cb.checked);
    selectAllGigs.checked = allChecked;
  }
  
  selectAllGigs.onchange = () => {
    const checkboxes = document.querySelectorAll('.gig-checkbox');
    checkboxes.forEach(cb => {
      cb.checked = selectAllGigs.checked;
    });
  };
  
  confirmSelectedGigs.onclick = async () => {
    const checkboxes = document.querySelectorAll('.gig-checkbox:checked');
    const selectedGigIds = Array.from(checkboxes).map(cb => parseInt(cb.value));
    
    if (selectedGigIds.length === 0) {
      showAlert("Please select at least one gig.");
      return;
    }
    
    selectGigsModal.classList.add("hidden");
    
    if (seriesAction === 'edit') {
      // Save changes to selected gigs — silent mode so we only show success once
      const _savedRecurId = selectedGig.recurring_group_id;
      selectedGig.recurring_group_id = null;
      try {
        for (const gigId of selectedGigIds) {
          await updateSingleGig(gigId, { silent: true });
        }
        showGigSuccess(`${selectedGigIds.length} gig(s) updated!`);
        invalidateGigs(); await renderCalendar();
      } finally {
        selectedGig.recurring_group_id = _savedRecurId;
      }
    } else if (seriesAction === 'delete') {
      // Delete selected gigs
      try {
        for (const gigId of selectedGigIds) {
          await api(`/gigs/${gigId}`, { method: "DELETE" });
        }
        selectGigsModal.classList.add("hidden");
        showGigSuccess("Selected gigs deleted");
        invalidateGigs(); renderCalendar();
      } catch (e) {
        showAlert("Failed to delete selected gigs: " + e.message);
      }
    }
  };
  
  closeSelectGigs.onclick = () => {
    selectGigsModal.classList.add("hidden");
    seriesModal.classList.remove("hidden");
  };

  // ─── Confirm-create-dates modal ─────────────────────────────────
  // Promise-based helper. Shows a checkbox list of the dates about to
  // be created (all checked by default), lets venue uncheck any, and
  // resolves with the kept subset — or `null` if they hit Cancel.
  //
  // Called from the recurring submit path just after `generateRecurringDates()`
  // and before the POST loop. Same visual shell as selectGigsModal so
  // the two modes (create-time picker vs edit-time picker) feel like
  // one system.
  const confirmCreateDatesModal = document.getElementById("confirmCreateDatesModal");
  const createDatesList          = document.getElementById("createDatesList");
  const selectAllCreateDates     = document.getElementById("selectAllCreateDates");
  const confirmCreateDates       = document.getElementById("confirmCreateDates");
  const cancelCreateDates        = document.getElementById("cancelCreateDates");
  const createDatesCount         = document.getElementById("createDatesCount");

  function _updateCreateDatesCount() {
    const boxes = createDatesList.querySelectorAll('input[type="checkbox"]');
    const checked = createDatesList.querySelectorAll('input[type="checkbox"]:checked').length;
    if (createDatesCount) {
      createDatesCount.textContent = `${checked} / ${boxes.length} selected`;
    }
    // Reflect the check-state onto the select-all box
    selectAllCreateDates.checked = boxes.length > 0 && checked === boxes.length;
  }

  function _askDatesToCreate(dates) {
    return new Promise((resolve) => {
      // Populate the checkbox list
      createDatesList.innerHTML = '';
      dates.forEach((date, i) => {
        const row = document.createElement('div');
        row.style.cssText = 'display:flex;align-items:center;gap:8px;padding:5px 8px;margin:2px 0;background:rgba(255,255,255,0.03);border-radius:4px;cursor:pointer;font-size:0.83rem;';
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.checked = true;
        cb.value = date;
        cb.id = `create-date-${i}`;
        cb.className = 'create-date-checkbox';
        cb.style.cssText = 'width:14px;height:14px;';
        const label = document.createElement('label');
        label.htmlFor = cb.id;
        label.style.cssText = 'flex:1;cursor:pointer;color:var(--text);';
        label.textContent = formatDateForDisplay(date);
        row.appendChild(cb);
        row.appendChild(label);
        createDatesList.appendChild(row);
        row.onclick = (e) => {
          if (e.target !== cb) { cb.checked = !cb.checked; _updateCreateDatesCount(); }
        };
        cb.onchange = _updateCreateDatesCount;
      });
      selectAllCreateDates.checked = true;
      _updateCreateDatesCount();

      // Wire (replace) the select-all + confirm/cancel handlers so the
      // Promise resolves exactly once and stale handlers from prior
      // opens don't leak state.
      selectAllCreateDates.onchange = () => {
        createDatesList.querySelectorAll('input[type="checkbox"]').forEach(cb => {
          cb.checked = selectAllCreateDates.checked;
        });
        _updateCreateDatesCount();
      };

      const _cleanup = () => {
        confirmCreateDates.onclick = null;
        cancelCreateDates.onclick = null;
        selectAllCreateDates.onchange = null;
        confirmCreateDatesModal.classList.add('hidden');
      };
      confirmCreateDates.onclick = () => {
        const kept = Array.from(createDatesList.querySelectorAll('input[type="checkbox"]:checked'))
          .map(cb => cb.value);
        _cleanup();
        resolve(kept);
      };
      cancelCreateDates.onclick = () => {
        _cleanup();
        resolve(null);
      };

      confirmCreateDatesModal.classList.remove('hidden');
    });
  }

  prevBtn.onclick = () => {
    currentDate.setMonth(currentDate.getMonth() - 1);
    renderCalendar();
  };

  nextBtn.onclick = () => {
    currentDate.setMonth(currentDate.getMonth() + 1);
    renderCalendar();
  };
  
  // Second calendar buttons (for search tab)
  if (prevBtn2) {
    prevBtn2.onclick = () => {
      currentDate.setMonth(currentDate.getMonth() - 1);
      renderCalendar();
    };
  }
  
  if (nextBtn2) {
    nextBtn2.onclick = () => {
      currentDate.setMonth(currentDate.getMonth() + 1);
      renderCalendar();
    };
  }

  // === PREFERRED ARTIST APPROVAL SYSTEM ===
  
  async function loadPreferredRequests() {
    // DISABLED - Preferred requests now shown in Activity Center
    return;
  }
  function showApprovalModal(artistId, artistData) {
    // Create approval modal
    const modalHTML = `
      <div id="approvalModal" class="modal-overlay">
        <div class="modal">
          <h3>Approve ${esc(artistData.artist_name || '')}</h3>
          <p style="color: var(--text-gray); margin-bottom: 1.5rem;">
            Would you like to customize the default values for this artist?
          </p>
          
          <label style="display: block; margin-bottom: 1rem;">
            <span style="display: block; margin-bottom: 0.5rem; font-weight: 500;">Pay Override</span>
            <div style="display: flex; align-items: center; gap: 0.5rem;">
              <span style="font-size: 1.2rem;">$</span>
              <input 
                type="number" 
                id="approvalPayDollars" 
                value="${venueData?.default_pay_dollars || 0}"
                style="width: 100px;"
              />
              <span>.</span>
              <input 
                type="number" 
                id="approvalPayCents" 
                value="${(venueData?.default_pay_cents || 0).toString().padStart(2, '0')}"
                maxlength="2"
                style="width: 60px;"
              />
            </div>
            <small style="color: var(--text-muted); display: block; margin-top: 0.25rem;">
              Leave as-is to use venue default (${venueData?.default_pay_dollars || 0}.${(venueData?.default_pay_cents || 0).toString().padStart(2, '0')})
            </small>
          </label>
          
          <label style="display: block; margin-bottom: 1.5rem;">
            <span style="display: block; margin-bottom: 0.5rem; font-weight: 500;">Frequency Override</span>
            <div style="display: flex; align-items: center; gap: 0.5rem;">
              <span>1 time every</span>
              <input 
                type="number" 
                id="approvalFrequencyDays" 
                value="${venueData?.artist_frequency_days || 28}"
                min="1"
                style="width: 80px;"
              />
              <span>days</span>
            </div>
            <small style="color: var(--text-muted); display: block; margin-top: 0.25rem;">
              Leave as-is to use venue default (${venueData?.artist_frequency_days || 28} days)
            </small>
          </label>
          
          <div class="modal-actions">
            <button id="approvalCancel" class="btn ghost">Cancel</button>
            <button id="approvalConfirm" class="btn primary">Approve Artist</button>
          </div>
        </div>
      </div>
    `;
    
    document.body.insertAdjacentHTML('beforeend', modalHTML);
    
    const approvalModal = document.getElementById('approvalModal');
    const confirmBtn = document.getElementById('approvalConfirm');
    const cancelBtn = document.getElementById('approvalCancel');
    
    cancelBtn.onclick = () => approvalModal.remove();
    
    confirmBtn.onclick = async () => {
      const payDollars = parseInt(document.getElementById('approvalPayDollars').value) || 0;
      const payCents = parseInt(document.getElementById('approvalPayCents').value) || 0;
      const frequencyDays = parseInt(document.getElementById('approvalFrequencyDays').value) || 28;
      
      await api(
        `/venues/${venueId}/preferred-requests/${artistId}`,
        {
          method: "POST",
          body: JSON.stringify({
            action: "approved",
            pay_dollars_override: payDollars,
            pay_cents_override: payCents,
            frequency_days_override: frequencyDays
          })
        }
      );
      
      approvalModal.remove();
      loadPreferredRequests();
    };
  }

  renderCalendar();
  loadPreferredRequests();
  
  // v73: Expose openGigModal on window for My Artists
  window.openGigModal = openGigModal;
  window.invalidateGigs = invalidateGigs;
  window.renderCalendar = renderCalendar;
  window.getBlinkStyle = getBlinkStyle;

  // Jun 2026: Open the Edit Gig modal by gig id — used by the venue
  // Pending Offers banner's Cancel Gig/Slots button so the venue can
  // selectively cancel unbooked slots OR cancel the entire gig from
  // the same UI they already use for editing. Pulls the gig from cache
  // (or re-fetches if the cache is dirty / id missing) so openGigModal
  // gets the full gig object it expects.
  window.openGigById = async function (gigId) {
    if (!gigId) return;
    try {
      let g = (venueGigsCache || []).find(x => parseInt(x.id, 10) === parseInt(gigId, 10));
      if (!g) {
        // Cache miss — refetch and try again.
        venueGigsCache = await api(`/venues/${venueId}/gigs`);
        gigsCacheDirty = false;
        g = (venueGigsCache || []).find(x => parseInt(x.id, 10) === parseInt(gigId, 10));
      }
      if (g) openGigModal(g);
    } catch (e) {
      console.error('openGigById failed:', e);
    }
  };
  
  // v90: Initialize artist search functionality
  initializeArtistSearch(venueId, venueData);
});

// v90: Artist Search Functionality
function initializeArtistSearch(venueId, venueData) {
  
  let allArtists = [];
  let bannedArtistIds = new Set();
  let filteredArtists = [];
  let cities = [];
  let preferredArtistIds = new Set(); // v93: Track which artists are already preferred
  let invitedArtistIds = new Set();   // 2026-12-02: ...and which have an invitation out, which is a third state this row had no branch for
  let invitedPreferredIds = new Map(); // artist_id -> preferred_artists.id,
                                       // so the row can act on the invitation
  
  const searchArtistInput = document.getElementById('searchArtist');
  const searchCityInput = document.getElementById('searchArtistCity');
  const mileRadiusInput = document.getElementById('artistMileRadius');
  const artistResultsList = document.getElementById('artistResultsList');
  const artistSearchResults = document.getElementById('artistSearchResults');
  
  const artistAutocomplete = document.getElementById('artistAutocomplete');
  const cityAutocomplete = document.getElementById('artistCityAutocomplete');
  
  const bandFormatBubbles = document.getElementById('bandFormatBubbles');
  const styleBubbles = document.getElementById('styleBubbles');

  // v96: Populate Styles pills row (parallel to Lineup)
  const _VCG_STYLE_OPTIONS = (window.GF_STYLES || ['Rock','Pop','Country','Hip-Hop','Jazz','Latin','Rap','Reggae']);
  const _vcgStyleListEl = document.getElementById('styleBubblesList');
  if (_vcgStyleListEl) {
    _vcgStyleListEl.innerHTML = _VCG_STYLE_OPTIONS.map(s =>
      `<button class="style-toggle" data-active="false" data-style="${s}" style="`
      + `padding: 4px 6px;`
      + `background: rgba(255,255,255,0.05);`
      + `border: 1px solid rgba(255,255,255,0.2);`
      + `color: var(--text-muted);`
      + `border-radius: 6px;`
      + `cursor: pointer;`
      + `transition: all 0.2s;`
      + `font-size: 0.75rem;`
      + `font-weight: 500;`
      + `">${s}</button>`
    ).join('');
    _vcgStyleListEl.querySelectorAll('.style-toggle').forEach(btn => {
      btn.addEventListener('click', () => {
        const isActive = btn.dataset.active === 'true';
        btn.dataset.active = (!isActive).toString();
        if (btn.dataset.active === 'true') {
          btn.style.background = 'rgba(34, 197, 94, 0.2)';
          btn.style.borderColor = 'rgba(34, 197, 94, 0.5)';
          btn.style.color = '#22c55e';
        } else {
          btn.style.background = 'rgba(255,255,255,0.05)';
          btn.style.borderColor = 'rgba(255,255,255,0.2)';
          btn.style.color = 'var(--text-muted)';
        }
        applyFilters();
      });
    });
  }

  // v96: tracks last artist-name+city+radius key so auto-populate only fires
  // when the narrowing inputs change — subsequent pill deselections stay intact.
  let _vcgLastAutoPopKey = '';

  // Why the last result set came back empty, so displayArtists() can say
  // "none within 20 miles of los angeles" instead of a generic "no match".
  let _vcgEmptyReason = '';

  function _vcgSetPillActive(btn, active) {
    if (!btn) return;
    if (active) {
      btn.dataset.active = 'true';
      btn.style.background = 'rgba(34, 197, 94, 0.2)';
      btn.style.borderColor = 'rgba(34, 197, 94, 0.5)';
      btn.style.color = '#22c55e';
    } else {
      btn.dataset.active = 'false';
      btn.style.background = 'rgba(255,255,255,0.05)';
      btn.style.borderColor = 'rgba(255,255,255,0.2)';
      btn.style.color = 'var(--text-muted)';
    }
  }

  // v96: Given the narrowed artist set, activate Type/Lineup/Style pills whose
  // values appear in ANY of those artists; deactivate the rest. Show/hide the
  // Lineup + Styles containers based on whether Live Band ends up active.
  function _vcgAutoPopulateFromArtists(list) {
    const foundTypes = new Set();
    const foundLineups = new Set();
    const foundStyles = new Set();
    list.forEach(a => {
      const t = (a.artist_type || '').trim();
      if (t) foundTypes.add(t);
      if (a.band_formats) a.band_formats.split(',').map(x => x.trim()).forEach(f => f && foundLineups.add(f));
      if (a.styles) a.styles.split(',').map(x => x.trim()).forEach(s => s && foundStyles.add(s));
    });
    document.querySelectorAll('.artist-type-toggle').forEach(btn => {
      _vcgSetPillActive(btn, foundTypes.has(btn.dataset.type));
    });
    document.querySelectorAll('.band-format-toggle').forEach(btn => {
      _vcgSetPillActive(btn, foundLineups.has(btn.dataset.format));
    });
    document.querySelectorAll('.style-toggle').forEach(btn => {
      _vcgSetPillActive(btn, foundStyles.has(btn.dataset.style));
    });
    const lbActive = foundTypes.has('Live Band');
    if (bandFormatBubbles) bandFormatBubbles.style.display = lbActive ? 'block' : 'none';
    if (styleBubbles) styleBubbles.style.display = lbActive ? 'block' : 'none';
  }

  // v93: Load preferred artists
  async function loadPreferredArtists() {
    try {
      const response = await fetch(`/api/venues/${venueId}/preferred-artists`, { credentials: 'include' });
      if (response.ok) {
        const preferred = await response.json();
        preferredArtistIds = new Set(preferred.filter(p => p.status === 'approved').map(p => p.artist_id));
        bannedArtistIds = new Set(preferred.filter(p => p.is_banned || p.status === 'banned').map(p => p.artist_id));
        /* AN INVITATION ALREADY SENT (2026-12-02, the owner: *"after I
           send, this button should change to 'Invitation Sent' or
           something"*). The `invited` status has existed since
           2026-09-29 and this page only ever kept the `approved` rows,
           so a venue that had just invited somebody was shown the same
           green "Invite as Preferred…" button again -- and pressing it
           re-sends the email, because `make-preferred` is happy to
           re-invite an already-invited act. The row now says so
           instead. */
        invitedArtistIds = new Set(preferred.filter(p => p.status === 'invited').map(p => p.artist_id));
        /* ...and WHICH ROW, because every action on this relationship is
           keyed by the `preferred_artists` id, not the artist's. Without
           it the row could say "Invitation Sent" and offer nothing to do
           about it -- the owner: *"let's add the Withdraw Invitation
           button also, no need to have users clicking around to find
           functions"*. */
        invitedPreferredIds = new Map(preferred
          .filter(p => p.status === 'invited' && p.preferred_id)
          .map(p => [p.artist_id, p.preferred_id]));
      } else if (response.status === 404) {
        // Endpoint not implemented yet - silently skip
      } else {
        console.error('❌ v93: Failed to load preferred artists:', response.status);
      }
    } catch (error) {
      console.error('❌ v93: Error loading preferred artists:', error);
    }
  }
  
  // v90: Load US cities for autocomplete
  async function loadCities() {
    try {
      const response = await fetch('/api/cities/all', { credentials: 'include' });
      cities = await response.json();
    } catch (error) {
      console.error('❌ v90: Error loading cities:', error);
      cities = []; // Set to empty array on error
    }
  }
  
  // v90: Load all artists
  async function loadArtists() {
    try {
      const response = await fetch('/api/artists/search', { credentials: 'include' });
      
      if (!response.ok) {
        const errorText = await response.text();
        console.error('❌ v90: Artists API error:', response.status, errorText);
        allArtists = [];
        displayArtists();
        return;
      }
      
      allArtists = await response.json();
      
      // v90: Don't apply filters initially, just wait for user to click Apply
      // applyFilters();
    } catch (error) {
      console.error('❌ v90: Error loading artists:', error);
      allArtists = [];
      displayArtists();
    }
  }
  
  // v90: Set default city to venue's city
  if (venueData && venueData.city) {
    searchCityInput.value = venueData.city.toLowerCase();
  }
  
  // v93: Helper to check if any filters are active
  function hasActiveFilters() {
    const activeTypes = Array.from(artistTypeButtons).filter(btn => btn.dataset.active === 'true');
    return activeTypes.length > 0;
  }
  
  // v96: Auto-apply filters on input change (no active-filters gate — auto-populate
  // now activates matching pills the moment a venue name / city is typed).
  searchArtistInput.addEventListener('input', () => {
    clearTimeout(searchArtistInput.filterTimeout);
    searchArtistInput.filterTimeout = setTimeout(() => {
      applyFilters();
    }, 300);
  });

  searchCityInput.addEventListener('input', () => {
    clearTimeout(searchCityInput.filterTimeout);
    searchCityInput.filterTimeout = setTimeout(() => {
      applyFilters();
    }, 300);
  });
  
  mileRadiusInput.addEventListener('input', () => {
    // Auto-apply filters as user types (matching artist page behavior)
    applyFilters();
  });
  
  // Add Enter key handler for Mile Radius - always apply filters on Enter
  mileRadiusInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      applyFilters();
    }
  });
  
  // v93: Artist type toggle buttons with AUTO-APPLY
  const artistTypeButtons = document.querySelectorAll('.artist-type-toggle');
  artistTypeButtons.forEach(btn => {
    btn.addEventListener('click', () => {
      const isActive = btn.dataset.active === 'true';
      btn.dataset.active = (!isActive).toString();
      
      if (btn.dataset.active === 'true') {
        btn.style.background = 'rgba(34, 197, 94, 0.2)';
        btn.style.borderColor = 'rgba(34, 197, 94, 0.5)';
        btn.style.color = '#22c55e';
      } else {
        btn.style.background = 'rgba(255,255,255,0.05)';
        btn.style.borderColor = 'rgba(255,255,255,0.2)';
        btn.style.color = 'var(--text-muted)';
      }
      
      // Show/hide band format + style bubbles
      const liveBandButton = Array.from(artistTypeButtons).find(b => b.dataset.type === 'Live Band');
      const liveOn = liveBandButton && liveBandButton.dataset.active === 'true';
      if (bandFormatBubbles) bandFormatBubbles.style.display = liveOn ? 'block' : 'none';
      if (styleBubbles) styleBubbles.style.display = liveOn ? 'block' : 'none';

      // v96: AUTO-APPLY filters
      applyFilters();

      // Jul 2026 (revised): when Live Band is turned ON, default every
      // Lineup + Style pill to active so the search starts unfiltered.
      // Runs AFTER applyFilters() (which may internally call
      // _vcgAutoPopulateFromArtists to override pills based on the
      // narrowed artist list) so our defaults win — otherwise auto-
      // populate would clobber us right back to only "Pop / Rock" if
      // that's all that appears in the narrowed set. Then we call
      // applyFilters ONCE more with the new pill state so the results
      // reflect the widened filter.
      if (btn.dataset.type === 'Live Band') {
        document.querySelectorAll('.band-format-toggle').forEach(b => _vcgSetPillActive(b, liveOn));
        document.querySelectorAll('.style-toggle')       .forEach(b => _vcgSetPillActive(b, liveOn));
        applyFilters();
      }
    });
  });
  
  // v93: Band format toggle buttons with AUTO-APPLY
  const bandFormatButtons = document.querySelectorAll('.band-format-toggle');
  bandFormatButtons.forEach(btn => {
    btn.addEventListener('click', () => {
      const isActive = btn.dataset.active === 'true';
      btn.dataset.active = (!isActive).toString();
      
      if (btn.dataset.active === 'true') {
        btn.style.background = 'rgba(34, 197, 94, 0.2)';
        btn.style.borderColor = 'rgba(34, 197, 94, 0.5)';
        btn.style.color = '#22c55e';
      } else {
        btn.style.background = 'rgba(255,255,255,0.05)';
        btn.style.borderColor = 'rgba(255,255,255,0.2)';
        btn.style.color = 'var(--text-muted)';
      }
      
      // v96: AUTO-APPLY filters
      applyFilters();
    });
  });
  
  // v90: Artist name autocomplete
  searchArtistInput.addEventListener('input', () => {
    const query = searchArtistInput.value.toLowerCase().trim();
    
    if (query.length === 0) {
      artistAutocomplete.style.display = 'none';
      return;
    }
    
    const matches = allArtists
      .filter(a => a.name.toLowerCase().includes(query))
      .slice(0, 10);
    
    if (matches.length === 0) {
      artistAutocomplete.style.display = 'none';
      return;
    }
    
    // Audit fix (May 2026 part 8): build options as DOM nodes with
    // addEventListener instead of inline onclick. The previous
    // `replace(/'/g, "\\'")` pattern was bypassed by backslash-in-name.
    artistAutocomplete.innerHTML = '';
    matches.forEach(artist => {
      const opt = document.createElement('div');
      opt.style.cssText = 'padding: 8px 12px; cursor: pointer; transition: background 0.2s;';
      opt.textContent = artist.name;
      opt.addEventListener('mouseover', () => { opt.style.background = 'rgba(255,255,255,0.1)'; });
      opt.addEventListener('mouseout',  () => { opt.style.background = 'transparent'; });
      opt.addEventListener('click', () => {
        document.getElementById('searchArtist').value = artist.name;
        artistAutocomplete.style.display = 'none';
        applyFilters();
      });
      artistAutocomplete.appendChild(opt);
    });

    artistAutocomplete.style.display = 'block';
  });
  
  // v94: Add Enter key support for artist search
  searchArtistInput.addEventListener('keypress', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      artistAutocomplete.style.display = 'none';
      applyFilters();
    }
  });
  
  // v90: City autocomplete with arrow key navigation
  let cityAutocompleteIndex = -1;
  let cityAutocompleteMatches = [];
  
  searchCityInput.addEventListener('input', () => {
    const query = searchCityInput.value.toLowerCase().trim();
    
    if (query.length === 0) {
      cityAutocomplete.style.display = 'none';
      cityAutocompleteIndex = -1;
      cityAutocompleteMatches = [];
      return;
    }
    
    const matches = cities
      .filter(c => c.city.toLowerCase().includes(query))
      .slice(0, 10);
    
    if (matches.length === 0) {
      cityAutocomplete.style.display = 'none';
      cityAutocompleteIndex = -1;
      cityAutocompleteMatches = [];
      return;
    }
    
    cityAutocompleteMatches = matches;
    cityAutocompleteIndex = -1; // Reset selection when new matches appear
    
    renderCityAutocomplete();
    cityAutocomplete.style.display = 'block';
  });
  
  // Helper function to render city autocomplete with highlight
  function renderCityAutocomplete() {
    cityAutocomplete.innerHTML = cityAutocompleteMatches.map((city, index) => {
      const isHighlighted = index === cityAutocompleteIndex;
      return `
        <div 
          data-city-index="${index}"
          style="
            padding: 8px 12px; 
            cursor: pointer; 
            transition: background 0.2s;
            background: ${isHighlighted ? 'rgba(255,255,255,0.1)' : 'transparent'};
          " 
          onmouseover="this.style.background='rgba(255,255,255,0.1)'" 
          onmouseout="this.style.background='${isHighlighted ? 'rgba(255,255,255,0.1)' : 'transparent'}'"
          onclick="selectCityFromAutocomplete('${city.city.toLowerCase()}')">
          ${city.city}, ${city.state || city.state_id || city.state_code || ''}
        </div>
      `;
    }).join('');
  }
  
  // Helper function to select a city
  window.selectCityFromAutocomplete = function(cityName) {
    searchCityInput.value = cityName;
    cityAutocomplete.style.display = 'none';
    cityAutocompleteIndex = -1;
    cityAutocompleteMatches = [];
    applyFilters();
  };
  
  // Add keyboard navigation for city autocomplete
  searchCityInput.addEventListener('keydown', (e) => {
    if (cityAutocomplete.style.display === 'none' || cityAutocompleteMatches.length === 0) {
      return;
    }
    
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      cityAutocompleteIndex = (cityAutocompleteIndex + 1) % cityAutocompleteMatches.length;
      renderCityAutocomplete();
      
      // Scroll into view if needed
      const highlighted = cityAutocomplete.querySelector(`[data-city-index="${cityAutocompleteIndex}"]`);
      if (highlighted) {
        highlighted.scrollIntoView({ block: 'nearest' });
      }
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      cityAutocompleteIndex = cityAutocompleteIndex <= 0 
        ? cityAutocompleteMatches.length - 1 
        : cityAutocompleteIndex - 1;
      renderCityAutocomplete();
      
      // Scroll into view if needed
      const highlighted = cityAutocomplete.querySelector(`[data-city-index="${cityAutocompleteIndex}"]`);
      if (highlighted) {
        highlighted.scrollIntoView({ block: 'nearest' });
      }
    } else if (e.key === 'Enter') {
      e.preventDefault();
      
      if (cityAutocompleteIndex >= 0 && cityAutocompleteIndex < cityAutocompleteMatches.length) {
        // Select the highlighted city
        const selectedCity = cityAutocompleteMatches[cityAutocompleteIndex];
        selectCityFromAutocomplete(selectedCity.city.toLowerCase());
      } else {
        // No selection, just close and apply filters
        cityAutocomplete.style.display = 'none';
        applyFilters();
      }
    } else if (e.key === 'Escape') {
      e.preventDefault();
      cityAutocomplete.style.display = 'none';
      cityAutocompleteIndex = -1;
    }
  });
  
  // v90: Close autocomplete on click outside
  document.addEventListener('click', (e) => {
    if (!e.target.closest('#searchArtist') && !e.target.closest('#artistAutocomplete')) {
      artistAutocomplete.style.display = 'none';
    }
    if (!e.target.closest('#searchArtistCity') && !e.target.closest('#artistCityAutocomplete')) {
      cityAutocomplete.style.display = 'none';
    }
  });
  
  // v90: Calculate distance between two lat/lon points (Haversine formula)
  function calculateDistance(lat1, lon1, lat2, lon2) {
    const R = 3959; // Earth's radius in miles
    const dLat = (lat2 - lat1) * Math.PI / 180;
    const dLon = (lon2 - lon1) * Math.PI / 180;
    const a = Math.sin(dLat/2) * Math.sin(dLat/2) +
              Math.cos(lat1 * Math.PI / 180) * Math.cos(lat2 * Math.PI / 180) *
              Math.sin(dLon/2) * Math.sin(dLon/2);
    const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1-a));
    return R * c;
  }
  
  // v96: Apply filters — mirrors artist-side Search Gigs pattern.
  // Artist name + city NARROW the set first; pill selections (Type/Lineup/Style)
  // further filter afterward. Zero active Types → empty result even with an
  // artist name typed. Live Band + zero Lineups OR zero Styles → no Live Band
  // artists returned. When artist name or city changes, auto-populate the Type/
  // Lineup/Style pills to whatever appears in the narrowed set.
  /* Take the venue to the artist search, set up for ONE gig.
   *
   * 2026-11-22, the owner, on a Line-up night with nobody available:
   * *"we show 'ask an artist', but theres no place to add artists to send
   * invites ...we need all these places a place for user to invite more
   * artists"*.
   *
   * The chase list is scoped to APPROVED preferred artists on purpose
   * (`awaiting_reply` — a chase list of strangers is the blast wearing a
   * different hat, and the blast is switched off at a hand-booking
   * venue). So the answer to "there is nobody to ask" is to go and
   * approve somebody, and the search panel that does it was already on
   * this page, collapsed behind a toggle on this very tab. The venue just
   * had no way to know that from the Line-up tab or the gig bubble.
   *
   * Declared here rather than as a free function because it drives
   * `applyFilters` and the pill elements, which live in this IIFE's
   * closure. Prefilled from the gig, so the venue lands on acts that
   * could actually play the night it was looking at — a search that
   * ignores the gig would make them retype what they were already
   * looking at.
   */
  window.gfFindArtistsForGig = function (gig) {
    gig = gig || {};
    /* THE SEARCH MOVED TABS (2026-12-04). It was a collapsible section at
       the top of the Calendar page; it is now the "Search Artists"
       sub-tab of My Artists -- the owner: *"we would remove this section
       from the top of the Calendar page altogether ... all Artist
       functions are under one tab."*
    
       So this goes there instead, and it is the one place that knows: all
       THREE callers reach the search through this function -- the gig
       modal's "Search For New Artists", the Pending Offers banner's "Find
       New Artists", and the Line-Up board's find-artists row -- which is
       why the move cost one edit rather than three.
    
       Asked for explicitly, with the consequence named: pressing it now
       leaves the calendar. The gig's filters are still carried, which is
       what makes that survivable -- the venue lands on acts that could
       play the night it was looking at rather than on an empty form. */
    try {
      if (typeof switchTab === 'function') switchTab('artists');
      if (typeof switchMyArtistsSubTab === 'function') {
        switchMyArtistsSubTab('search');
      }
    } catch (e) {
      /* A stale bundle without the sub-tab switcher: the My Artists tab
         is open either way, and its first sub-tab is the roster rather
         than nothing. */
      console.error('could not open the artist search', e);
    }
    /* No section/arrow to set any more: `.ma-subtab-content` owns
       whether the panel shows, and `switchMyArtistsSubTab` has just put
       `active` on it. The old code set `display` and the arrow glyph by
       hand -- both of those elements are gone. */

    /* The gig's own requirements as filters. Cleared first: a filter left
       over from the venue's last search would silently narrow this one,
       and "no artists match" is the answer this screen must never give
       falsely — it is the reason the venue came here. */
    const _setPills = (sel, attr, wanted) => {
      const want = new Set(String(wanted || '').split(',')
        .map(x => x.trim()).filter(Boolean));
      document.querySelectorAll(sel).forEach((btn) => {
        _vcgSetPillActive(btn, want.has(btn.dataset[attr]));
      });
    };
    _setPills('.artist-type-toggle', 'type', gig.artist_type || '');
    _setPills('.band-format-toggle', 'format', gig.band_formats || '');
    _setPills('.style-toggle', 'style', gig.styles || '');
    /* Lineup and Styles are Live-Band-only (CLAUDE.md, the four axes), so
       their rows follow the type rather than standing open empty. */
    const _lb = String(gig.artist_type || '').trim() === 'Live Band';
    if (bandFormatBubbles) {
      bandFormatBubbles.style.display = _lb ? 'block' : 'none';
    }
    if (styleBubbles) styleBubbles.style.display = _lb ? 'block' : 'none';

    if (searchArtistInput) searchArtistInput.value = '';
    try { applyFilters(); } catch (e) { /* the panel reports its own */ }

    if (_sec && _sec.scrollIntoView) {
      _sec.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  };

  function applyFilters() {
    const artistNameFilter = searchArtistInput.value.toLowerCase().trim();
    const cityFilter = searchCityInput.value.toLowerCase().trim();
    /* 100 MILES WHEN NOTHING IS ASKED FOR (2026-12-04). The owner, after
       pressing Clear Filters: *"make sure if user 'Clear Filters' and
       don't have a City or Mile Radius entered, that we only show 100
       miles radius. right now, we show every aritst on the site, don't
       want that!"*

       He is right, and the cause is below rather than here: the radius
       only ever applied INSIDE `if (cityCoords)`, so with no city there
       was no origin to measure from and the whole distance stage was
       skipped. Clear Filters blanks the city (it is pre-filled from the
       venue on load), so one press took the search nationwide.

       Two defaults, not one, because the question differs. With a city
       typed the venue is asking "who is near THAT town" and 20 is the
       tight, useful answer it has always given. With no city it is
       asking "who is near ME", and 100 -- the top of the field's own
       1-100 range -- is the widest reasonable answer rather than no
       answer at all. */
    const mileRadius = parseInt(mileRadiusInput.value)
      || (cityFilter ? 20 : 100);
    _vcgEmptyReason = '';

    // Narrow by artist name first
    let narrowed = allArtists.slice();
    if (artistNameFilter) {
      narrowed = narrowed.filter(a => a.name && a.name.toLowerCase().includes(artistNameFilter));
    }
    // Narrow by city + radius
    let cityCoords = null;
    let originLabel = cityFilter;
    if (cityFilter && cities && Array.isArray(cities)) {
      const cityData = cities.find(c => c.city.toLowerCase() === cityFilter);
      if (cityData) cityCoords = { lat: cityData.lat, lon: cityData.lon };
    }
    /* NO CITY TYPED -> MEASURE FROM THE VENUE'S OWN TOWN. Resolved
       through the same `cities` list the typed city uses, because the
       venue payload carries no coordinates (`GET /api/venues/{id}` does
       not select them) and adding a second source for one lookup is how
       two distances come to disagree. */
    if (!cityCoords && !cityFilter && venueData && venueData.city
        && cities && Array.isArray(cities)) {
      const _vc = cities.find(
        c => c.city.toLowerCase() === String(venueData.city).toLowerCase());
      if (_vc) {
        cityCoords = { lat: _vc.lat, lon: _vc.lon };
        originLabel = String(venueData.city);
      } else {
        /* The venue's own town is not in the list, so there is nothing
           to measure from and the list stays national. Logged rather
           than silently national: this is the one path that still does
           what the owner was complaining about, and it should be
           findable if it ever happens. */
        console.warn('artist search: cannot place venue city '
                     + venueData.city + ' — showing every artist');
      }
    }
    if (cityCoords) {
      narrowed = narrowed.filter(a => {
        if (!a.latitude || !a.longitude) return true;
        return calculateDistance(cityCoords.lat, cityCoords.lon, a.latitude, a.longitude) <= mileRadius;
      });
      if (narrowed.length === 0) {
        _vcgEmptyReason = `No artists within ${mileRadius} miles of ${originLabel}. Try a larger Mile Radius.`;
      }
    } else if (cityFilter) {
      // City isn't in the us_cities list, so there are no coordinates to
      // measure from and Mile Radius can't apply — fall back to a name match.
      narrowed = narrowed.filter(a => a.city && a.city.toLowerCase().includes(cityFilter));
      if (narrowed.length === 0) {
        _vcgEmptyReason = `No artists listed in "${cityFilter}". Mile Radius doesn't apply — that city isn't in our list, so we can't measure distance from it.`;
      }
    }

    // v97: Auto-populate pills when the narrowing inputs change.
    //
    // 2026-09-29: the key used to be name+city only, which broke Mile Radius.
    // The pills hard-filter the result (zero active Types → empty), and they
    // are only ever switched on by this auto-populate. So widening the radius
    // pulled new artists into `narrowed` but left the pills derived from the
    // OLD, narrower set — and those artists were then dropped by the pill
    // stage below. Worst case: a venue whose city has no artists inside the
    // default 20 miles got an empty set, every pill switched off, and no
    // radius change could ever recover it because the key never moved.
    // Radius is a narrowing input like the other two, so it belongs in the key.
    const _autoPopKey = `${artistNameFilter}|${cityFilter}|${mileRadius}`;
    if (_autoPopKey !== _vcgLastAutoPopKey) {
      if (artistNameFilter || cityFilter) {
        // Never auto-populate from an empty set: that switches every pill off,
        // which reads as "nothing matches your pills" when the truth is
        // "nothing is in range", and leaves the panel in a state the user
        // can't clear. Leave the pills as they are and let the empty
        // `narrowed` produce the empty result on its own.
        if (narrowed.length > 0) {
          _vcgLastAutoPopKey = _autoPopKey;
          _vcgAutoPopulateFromArtists(narrowed);
        }
      } else {
        _vcgLastAutoPopKey = _autoPopKey;
      }
    }

    // Read pill state (after possible auto-populate above)
    const activeTypes = Array.from(artistTypeButtons)
      .filter(btn => btn.dataset.active === 'true')
      .map(btn => btn.dataset.type);
    const liveBandActive = activeTypes.includes('Live Band');
    const activeBandFormats = Array.from(bandFormatButtons)
      .filter(btn => btn.dataset.active === 'true')
      .map(btn => btn.dataset.format);
    const activeStyles = Array.from(document.querySelectorAll('.style-toggle'))
      .filter(btn => btn.dataset.active === 'true')
      .map(btn => btn.dataset.style);
    const _liveBandBlocked = liveBandActive && (activeBandFormats.length === 0 || activeStyles.length === 0);

    /* Zero active types -> empty result (matches Search Gigs).
       2026-12-15, the owner, having worked out his own blank panel:
       *"all categories are defaulted unchecked so nothing to see ...
       maybe add a note saying choose what you are searching for"*. The
       rule stays; what was missing is that it was the ONE empty result
       with nothing to say for itself, so it read as a fault rather than
       as a question waiting to be answered.

       Only when nothing better is already set: an empty `narrowed`
       leaves the pills untouched and so lands here too, and
       *"No artists within 20 miles of Orange"* is the more useful of
       the two sentences. */
    if (activeTypes.length === 0) {
      if (!_vcgEmptyReason) {
        _vcgEmptyReason = 'Choose an Artist Type above to see who is available.';
      }
      filteredArtists = [];
      displayArtists();
      return;
    }

    filteredArtists = narrowed.filter(artist => {
      const at = (artist.artist_type || '').trim();
      if (!activeTypes.includes(at)) return false;
      if (at === 'Live Band') {
        if (_liveBandBlocked) return false;
        if (activeBandFormats.length > 0 && artist.band_formats) {
          const af = artist.band_formats.split(',').map(f => f.trim()).filter(Boolean);
          if (af.length > 0 && !af.some(f => activeBandFormats.includes(f))) return false;
        }
        if (activeStyles.length > 0 && artist.styles) {
          const as = artist.styles.split(',').map(s => s.trim()).filter(Boolean);
          if (as.length > 0 && !as.some(s => activeStyles.includes(s))) return false;
        }
      }
      return true;
    });

    displayArtists();
  }
  
  // v94: Expose applyFilters globally for autocomplete onclick handlers
  window.applyFilters = applyFilters;
  
  // v90: Display artist results
  function displayArtists() {
    // artistSearchResults.textContent = `Found ${filteredArtists.length} artist${filteredArtists.length !== 1 ? 's' : ''}`;
    artistSearchResults.textContent = ''; // Don't show "Found X artists"
    
    if (filteredArtists.length === 0) {
      const msg = _vcgEmptyReason || 'No artists found matching your criteria.';
      artistResultsList.innerHTML = '<p style="color: var(--text-muted); padding: 12px;">' + _vcg_esc(msg) + '</p>';
      return;
    }
    
    artistResultsList.innerHTML = filteredArtists.map(artist => {
      const formats = artist.artist_type === 'Live Band' && artist.band_formats
        ? ' (' + artist.band_formats.split(',').join(', ') + ')'
        : '';
      const artStyles = artist.artist_type === 'Live Band' && artist.styles
        ? ' · ' + artist.styles.split(',').join(', ')
        : '';
      
      // v93: Check if already preferred
      const isPreferred = preferredArtistIds.has(artist.id);
      
      // Audit fix (May 2026 part 7): escape every interpolation. IDs are
      // coerced to int so they can't break out of attributes.
      const _aid_safe = parseInt(artist.id, 10) || 0;
      const _vid_safe = parseInt(venueId, 10) || 0;
      const _aname_h  = _vcg_esc(artist.name);
      const _aname_a  = _vcg_attr(artist.name);
      const _city_h   = _vcg_esc(artist.city || 'N/A');
      const _state_h  = _vcg_esc(artist.state || 'N/A');
      const _atype_h  = _vcg_esc(artist.artist_type || '');
      const _formats_h = _vcg_esc(formats);
      const _styles_h = _vcg_esc(artStyles);
      return `
        <div style="
          display: flex;
          justify-content: space-between;
          align-items: center;
          padding: 10px 12px;
          background: rgba(255,255,255,0.03);
          border: 1px solid rgba(255,255,255,0.08);
          border-radius: 6px;
          margin-bottom: 8px;
          transition: background 0.2s;
        " onmouseover="this.style.background='rgba(255,255,255,0.05)'" onmouseout="this.style.background='rgba(255,255,255,0.03)'">
          <div style="flex: 1;">
            <a href="/app/artist-profile.html?artist_id=${_aid_safe}" target="_blank" style="font-weight: 600; color: #7c6bff; text-decoration: none; font-size: 0.95rem;">${_aname_h}</a>
            <span style="color: var(--text-muted); margin-left: 12px; font-size: 0.85rem;">${_city_h}, ${_state_h}</span>
            <span style="color: var(--text-muted); margin-left: 12px; font-size: 0.85rem;">${_atype_h}${_formats_h}${_styles_h}</span>
          </div>
          <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
          ${bannedArtistIds.has(artist.id) ? `
            <span style="padding:5px 10px;font-size:0.8rem;background:rgba(127,29,29,0.3);border:1px solid rgba(239,68,68,0.4);color:#fca5a5;border-radius:6px;white-space:nowrap;">🚫 Banned</span>
            <button onclick="unbanArtistFromSearch(${_aid_safe}, '${_aname_a}', ${_vid_safe})" class="btn ghost" style="padding:5px 10px;font-size:0.8rem;white-space:nowrap;" title="Remove ban — artist can request preferred status again">Remove Ban</button>
          ` : invitedArtistIds.has(artist.id) ? `
            <span style="padding:5px 10px;font-size:0.8rem;background:rgba(6,182,212,0.18);border:1px solid rgba(6,182,212,0.5);color:#22d3ee;border-radius:6px;white-space:nowrap;" title="You invited this artist and they have not answered yet.">\u2709 Invitation Sent</span>
            <button onclick="withdrawInviteFromSearch(${parseInt(invitedPreferredIds.get(artist.id), 10) || 0}, '${_aname_a}')" class="btn ghost" style="padding:5px 10px;font-size:0.8rem;white-space:nowrap;" title="Take back this invitation. They are emailed to say so.">Withdraw Invitation</button>
            <button onclick="banArtistFromSearch(${_aid_safe}, '${_aname_a}', ${_vid_safe})" class="btn" style="padding:5px 10px;font-size:0.8rem;background:#7f1d1d;border:1px solid #ef4444;color:#fca5a5;white-space:nowrap;" title="Ban artist from ever booking a gig at this venue">\ud83d\udeab Ban</button>
          ` : isPreferred ? `
            <span style="padding:5px 10px;font-size:0.8rem;background:rgba(34,197,94,0.2);border:1px solid #22c55e;color:#22c55e;border-radius:6px;white-space:nowrap;">✓ Preferred</span>
            <button onclick="banArtistFromSearch(${_aid_safe}, '${_aname_a}', ${_vid_safe})" class="btn" style="padding:5px 10px;font-size:0.8rem;background:#7f1d1d;border:1px solid #ef4444;color:#fca5a5;white-space:nowrap;" title="Ban artist from ever booking a gig at this venue">🚫 Ban</button>
          ` : `
            <button onclick="invitePreferredFromSearch(${_aid_safe}, '${_aname_a}', ${_vid_safe})" class="btn" style="padding:5px 10px;font-size:0.8rem;background:#22c55e;border:1px solid #22c55e;white-space:nowrap;" title="Email an invitation they can accept or decline. They become preferred only if they accept.">Invite as Preferred\u2026</button>
            <button onclick="banArtistFromSearch(${_aid_safe}, '${_aname_a}', ${_vid_safe})" class="btn" style="padding:5px 10px;font-size:0.8rem;background:#7f1d1d;border:1px solid #ef4444;color:#fca5a5;white-space:nowrap;" title="Ban artist from ever booking a gig at this venue">🚫 Ban</button>
          `}
          </div>
        </div>
      `;
    }).join('');
  }
  
  // v96: Event listeners — Apply Filters button removed (auto-apply on every change)
  document.getElementById('clearArtistFilters').addEventListener('click', () => {
    searchArtistInput.value = '';
    searchCityInput.value = '';
    mileRadiusInput.value = '';
    
    // Reset all artist types to INACTIVE (OFF)
    artistTypeButtons.forEach(btn => {
      btn.dataset.active = 'false';
      btn.style.background = 'rgba(255,255,255,0.05)';
      btn.style.borderColor = 'rgba(255,255,255,0.2)';
      btn.style.color = 'var(--text-muted)';
    });
    
    // v96: Reset all lineup + style options to INACTIVE (matches Search Gigs)
    bandFormatButtons.forEach(btn => {
      btn.dataset.active = 'false';
      btn.style.background = 'rgba(255,255,255,0.05)';
      btn.style.borderColor = 'rgba(255,255,255,0.2)';
      btn.style.color = 'var(--text-muted)';
    });
    document.querySelectorAll('.style-toggle').forEach(btn => {
      btn.dataset.active = 'false';
      btn.style.background = 'rgba(255,255,255,0.05)';
      btn.style.borderColor = 'rgba(255,255,255,0.2)';
      btn.style.color = 'var(--text-muted)';
    });

    if (bandFormatBubbles) bandFormatBubbles.style.display = 'none';
    if (styleBubbles) styleBubbles.style.display = 'none';

    // v96: reset auto-populate key so next narrowing input triggers a fresh populate
    _vcgLastAutoPopKey = '';

    // v96: Cleared everything → nothing to show (matches Search Gigs).
    filteredArtists = [];
    displayArtists();
  });
  
  // v93: Expose functions on window for approvePreferredArtist to call
  window.artistSearch = {
    loadPreferredArtists,
    displayArtists
  };

  // Phase 2 migration: ban/unban modals duplicated the my-artists.js
  // versions for the search context. Same structure, same behavior, now
  // delegated to showStyledModal with auto-toned error/success.
  window.banArtistFromSearch = async function(artistId, artistName, venueId) {
    const safeName = (artistName || '').replace(/[<>&"']/g, c => ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'})[c]);
    window.showStyledModal(
      '🚫 Ban Artist',
      `<div class="gf-notice gf-notice--error" style="margin-bottom:14px;">Ban <strong>${safeName}</strong> from your venue?</div>` +
      `<p>They will be permanently blocked from booking any gig at your venue — even during blast windows. This cannot be undone without manually removing the ban.</p>` +
      `<label style="font-size:0.85rem;color:var(--text-gray);display:block;margin:14px 0 6px;">Reason <span style="color:#6b7280;">(optional)</span></label>` +
      `<input id="_banSearchReasonInput" type="text" placeholder="e.g. No-show, misconduct...">`,
      [
        { text: 'Cancel', style: 'ghost' },
        {
          text: 'Confirm Ban', style: 'danger',
          onClick: async () => {
            const reason = (document.getElementById('_banSearchReasonInput')?.value || '').trim();
            try {
              const r = await fetch(`/api/venues/${venueId}/ban-artist/${artistId}`, {
                method: 'POST', credentials: 'include',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({reason})
              });
              if (r.ok) {
                window.closeAllModals();
                bannedArtistIds.add(artistId);
                preferredArtistIds.delete(artistId);
                displayArtists();
              } else {
                // Audit fix (May 2026 part 5): surface backend {detail} so the
                // venue sees the real reason (e.g. "Artist has 2 booked future
                // gigs — cancel them first") instead of a generic message.
                let _detail = `HTTP ${r.status}`;
                try { const _j = await r.json(); if (_j && _j.detail) _detail = _j.detail; } catch(_) {}
                window.showErrorModal('Ban Failed', _detail);
              }
            } catch (e) {
              window.showErrorModal('Ban Failed', (e && e.message) || 'Network error — please try again.');
            }
            return false;
          }
        },
      ],
      { tone: 'error' }
    );
  };

  window.unbanArtistFromSearch = async function(artistId, artistName, venueId) {
    const safeName = (artistName || '').replace(/[<>&"']/g, c => ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'})[c]);
    window.showStyledModal(
      'Remove Ban',
      `<div class="gf-notice gf-notice--success" style="margin-bottom:14px;">Remove ban for <strong>${safeName}</strong>?</div>` +
      `<p>They will be able to request preferred artist status again and may appear in future blast emails.</p>`,
      [
        { text: 'Cancel', style: 'ghost' },
        {
          text: 'Remove Ban', style: 'primary',
          onClick: async () => {
            try {
              const r = await fetch(`/api/venues/${venueId}/ban-artist/${artistId}`, { method: 'DELETE', credentials: 'include' });
              if (r.ok) {
                window.closeAllModals();
                bannedArtistIds.delete(artistId);
                displayArtists();
              } else {
                // Audit fix (May 2026 part 5): surface backend {detail}.
                let _detail = `HTTP ${r.status}`;
                try { const _j = await r.json(); if (_j && _j.detail) _detail = _j.detail; } catch(_) {}
                window.showErrorModal('Unban Failed', _detail);
              }
            } catch (e) {
              window.showErrorModal('Unban Failed', (e && e.message) || 'Network error — please try again.');
            }
            return false;
          }
        },
      ],
      { tone: 'success' }
    );
  };
  
  /* FILTER ON LOAD (2026-12-15). The owner: *"we default fill out venue
     city and have 20 mile radius filled in, but we dont auto filter when
     page loads ... we should"*.

     It was switched off on purpose -- `loadArtists` still carries
     *"Don't apply filters initially, just wait for user to click Apply"*
     with the call commented out -- but there is no Apply button any more
     (v96 moved every narrowing input to filter as you type), so the
     opening state was a pre-filled city, a pre-filled radius, and an
     empty panel that looked broken.

     BOTH feeds first, which is the whole reason this is a `Promise.all`
     and not a line after each call. `applyFilters` places the city
     through the `cities` list, so running it before that resolves finds
     no coordinates and silently takes the one path the 2026-12-04 fix
     was about -- a national list, or a bare name match on the city
     string. The two were already fire-and-forget, so the ordering was
     whatever the network did.

     This also populates the TYPE pills, which is what actually puts
     artists on screen: they hard-filter to empty when none is active,
     and `_vcgAutoPopulateFromArtists` is the only thing that ever
     switches them on. It runs here because the city is pre-filled, so
     the branch requiring `artistNameFilter || cityFilter` is satisfied
     -- the same path a venue gets today by typing a city by hand. */
  Promise.all([loadCities(), loadArtists()])
    .then(() => {
      /* Both loaders SWALLOW their own errors -- they log, set the list
         to [] and return normally -- so `Promise.all` resolves on a dead
         API just as it does on a live one, and the `catch` below cannot
         be relied on to notice. Filtering an empty list would replace
         `loadArtists`'s own rendering with "Choose an Artist Type
         above", which blames the venue for the server being down. An
         empty list is the loader's story to tell. */
      if (allArtists.length > 0) applyFilters();
    })
    .catch((e) => {
      console.error('artist search: initial filter skipped', e);
    });
  // Expose refresh so My Artists can sync banned state after ban/unban
  window.refreshSearchArtistsBanned = async function() {
    await loadPreferredArtists();
    if (typeof displayArtists === 'function') displayArtists();
  };

  loadPreferredArtists(); // v93: Load preferred artists on init
  
  // Update My Artists badge after my-artists.js loads
  // v96: Only count approved artists
  const updateArtistsBadge = () => {
    const badge = document.getElementById('artistsBadge');
    if (badge && window.myArtists && window.myArtists.artists) {
      const approvedCount = window.myArtists.artists.filter(a => a.preferred_status === 'approved').length;
      badge.textContent = `(${approvedCount})`;
    }
  };
  
  // Check periodically for my-artists.js to finish loading
  const badgeInterval = setInterval(() => {
    if (window.myArtists && window.myArtists.artists) {
      updateArtistsBadge();
      clearInterval(badgeInterval);
    }
  }, 100);
  
  // Also update badge when tab is switched
  const originalSwitchTab = window.switchTab;
  window.switchTab = function(tabName, button) {
    if (originalSwitchTab) originalSwitchTab(tabName, button);
    if (tabName === 'artists') {
      setTimeout(updateArtistsBadge, 100);
    }
  };

  // Auto-refresh calendar every 60 seconds so bookings by artists appear without manual refresh
  setInterval(async () => {
    const modal = document.getElementById('gigModal');
    if (modal && !modal.classList.contains('hidden')) return; // Don't refresh while modal is open
    invalidateGigs();
    await renderCalendar();
  }, 60000);
}

// Invite as Preferred — the only way to add a preferred artist from here.
// (2026-10-05)
//
// This came off the Search Artists page when that page was deleted, and it
// then replaced the panel's "Make Preferred Now" button entirely.
//
// That button called POST /api/venues/{vid}/preferred-artists/{aid}/approve,
// which sets status='approved' outright and sends nothing — the artist was
// never asked and never told. The same thing was removed from the sibling
// endpoint in Sep 2026 and the reasoning is in its docstring: preferred
// status is not a label, it bypasses the venue's booking-approval gate and
// can carry pay and frequency overrides the artist never agreed to. An
// artist could be preferred at a venue they had never heard of.
//
// This panel was the last caller of that endpoint. Everywhere else — the
// Artists tab, the artist profile page — already invites.
async function invitePreferredFromSearch(artistId, artistName, venueId) {
  const safeName = (window._vcg_esc ? _vcg_esc(artistName) : artistName) || 'this artist';
  if (!window.showStyledModal) return;
  window.showStyledModal(
    'Invite as Preferred Artist',
    `<p style="margin:0 0 10px 0;">Send <strong>${safeName}</strong> an invitation to become a
       Preferred Artist at your venue.</p>
     <p style="margin:0 0 14px 0;color:var(--text-gray);font-size:0.85rem;line-height:1.55;">
       They get an email and can look at your venue before deciding.
       <strong>They become preferred only if they accept.</strong></p>
     <label style="display:block;font-size:0.75rem;text-transform:uppercase;letter-spacing:0.04em;color:var(--text-gray);margin-bottom:6px;">Add a note (optional)</label>
     <textarea id="vcgInviteMsg" rows="3" maxlength="500"
       placeholder="Caught your set last month &mdash; we'd love to have you on our regular list."
       style="width:100%;box-sizing:border-box;padding:9px 11px;border-radius:6px;border:1px solid var(--border);background:var(--bg-dark,#0f1419);color:var(--text);font-size:0.85rem;resize:vertical;"></textarea>`,
    [
      { text: 'Cancel', style: 'ghost' },
      { text: 'Send Invitation', style: 'primary', onClick: async () => {
          const el = document.getElementById('vcgInviteMsg');
          const message = el ? el.value.trim() : '';
          /* The note first (the close removes the textarea), then close,
             then send. Async handler, so `gf-modals` leaves the close here;
             without it "Invitation Sent" opened over a dialog still
             offering to send the same invitation again. */
          if (typeof window.closeAllModals === 'function') {
            try { window.closeAllModals(); } catch (_e) { /* none open */ }
          }
          try {
            const r = await fetch(`/api/venues/${venueId}/artists/${artistId}/make-preferred`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              credentials: 'include',
              body: JSON.stringify({ message })
            });
            if (!r.ok) throw new Error(await r.text());
            // Same refresh the approve path uses, so the row restates itself.
            if (window.artistSearch) {
              await window.artistSearch.loadPreferredArtists();
              window.artistSearch.displayArtists();
            }
            window.showSuccessModal && window.showSuccessModal(
              'Invitation Sent',
              `${safeName} has been emailed. They will show as preferred once they accept.`
            );
          } catch (e) {
            console.error('invitePreferredFromSearch failed', e);
            window.showErrorModal
              ? window.showErrorModal('Could not send', `Could not invite ${safeName}. Please try again.`)
              : alert(`Could not invite ${safeName}.`);
          }
        } }
    ]
  );
}

// Withdraw an invitation this venue sent and the act has not answered.
// 2026-12-02, the owner: *"let's add the Withdraw Invitation button
// also, no need to have users clicking around to find functions"*.
//
// Deliberately the same words, the same server door and the same
// consequence as `myArtists.withdrawInvitation` -- two buttons for one
// gesture must not be two different gestures. The copy is shorter here
// because this page's dialogs are, but it carries the one thing the
// venue cannot see: that an email goes.
async function withdrawInviteFromSearch(preferredId, artistName) {
  const safeName = (window._vcg_esc ? _vcg_esc(artistName) : artistName) || 'this artist';
  if (!preferredId) {
    window.showErrorModal
      ? window.showErrorModal('Could not withdraw',
          'This page does not know which invitation that is. Reload and try again.')
      : alert('Reload and try again.');
    return;
  }
  if (!window.showStyledModal) return;
  window.showStyledModal(
    'Withdraw This Invitation',
    `<p style="margin:0 0 10px 0;">Take back your Preferred Artist invitation to
       <strong>${safeName}</strong>?</p>
     <p style="margin:0;color:var(--text-gray);font-size:0.85rem;line-height:1.55;">
       They are emailed to say the invitation has been withdrawn, so a dead
       &ldquo;Review Invitation&rdquo; link does not leave them guessing.
       <strong>They were never made preferred, so there is nothing to take
       away.</strong> You can invite them again later.</p>`,
    [
      { text: 'Cancel', style: 'ghost' },
      { text: 'Withdraw & Notify', style: 'danger', onClick: async () => {
          /* Close before the request: async handler, so `gf-modals`
             leaves the close to us, and the result modal would
             otherwise stack on a dialog still offering to withdraw the
             same invitation again. */
          if (typeof window.closeAllModals === 'function') {
            try { window.closeAllModals(); } catch (_e) { /* none open */ }
          }
          try {
            const r = await fetch(
              `/api/preferred-artists/${preferredId}/withdraw-invitation`,
              { method: 'POST', credentials: 'include' });
            if (!r.ok) throw new Error(await r.text());
            if (window.artistSearch) {
              await window.artistSearch.loadPreferredArtists();
              window.artistSearch.displayArtists();
            }
            window.showSuccessModal && window.showSuccessModal(
              'Invitation Withdrawn',
              `${safeName} has been emailed. You can invite them again any time.`);
          } catch (e) {
            console.error('withdrawInviteFromSearch failed', e);
            window.showErrorModal
              ? window.showErrorModal('Could not withdraw',
                  `Could not withdraw the invitation to ${safeName}. Please try again.`)
              : alert(`Could not withdraw the invitation to ${safeName}.`);
          }
        } }
    ]
  );
}

// DEAD AS OF 2026-10-05 — deliberately unreferenced, kept only so the change
// is visible to whoever looks here next.
//
// "silent execution" below is exactly the problem. This POSTs to
// /api/venues/{vid}/preferred-artists/{aid}/approve, which sets
// status='approved' outright and notifies nobody: the artist is preferred at
// a venue without being asked or told, carrying whatever pay and frequency
// overrides that venue has set. The sibling endpoint had this removed in Sep
// 2026 for those reasons (see its docstring in preferred_artists.py); this
// panel was the last caller of the one that was missed.
//
// Use invitePreferredFromSearch instead. Do not re-wire this to a button.
// v93: Approve Preferred Artist (no popups, silent execution)
async function approvePreferredArtist(artistId, artistName, venueId) {
  
  try {
    const response = await fetch(`/api/venues/${venueId}/preferred-artists/${artistId}/approve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include'
    });
    
    if (response.ok) {
      
      // v93: Reload preferred artists list and update search display
      if (window.artistSearch) {
        await window.artistSearch.loadPreferredArtists();
        window.artistSearch.displayArtists();
      } else {
        console.error('❌ v93: window.artistSearch not available!');
      }
      
      // Reload activity center if available
      if (window.activityCenterVenue && typeof window.activityCenterVenue.loadNotifications === 'function') {
        await window.activityCenterVenue.loadNotifications();
      }
      
      // v93: Reload my artists if available
      if (window.myArtists && typeof window.myArtists.loadArtists === 'function') {
        await window.myArtists.loadArtists();
        // Note: render() is called automatically by loadArtists()
        
        // Update badge count - v96: Only count approved
        const badge = document.getElementById('artistsBadge');
        if (badge && window.myArtists.artists) {
          const approvedCount = window.myArtists.artists.filter(a => a.preferred_status === 'approved').length;
          badge.textContent = `(${approvedCount})`;
        }
      } else {
        console.error('❌ v93: window.myArtists.loadArtists not available!');
      }
    } else {
      const error = await response.text();
      console.error(`❌ v93: Failed to approve: ${error}`);
    }
  } catch (error) {
    console.error('❌ v93: Error approving artist:', error);
  }
}

// Prevent search inputs from staying highlighted after Enter key
document.addEventListener('DOMContentLoaded', () => {
  const searchArtistInput = document.getElementById('searchArtist');
  const searchCityInput = document.getElementById('searchArtistCity');
  const mileRadiusInput = document.getElementById('artistMileRadius');
  
  if (searchArtistInput) {
    searchArtistInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        searchArtistInput.blur();
      }
    });
  }
  
  if (searchCityInput) {
    searchCityInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        searchCityInput.blur();
      }
    });
  }
  
  if (mileRadiusInput) {
    mileRadiusInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        mileRadiusInput.blur();
      }
    });
  }
});

// Update notes on a booked gig
async function updateBookedGigNotes(gigId) {
  const textarea = document.getElementById('bookedGigNotes');
  const status = document.getElementById('bookedNotesStatus');
  if (!textarea) return;
  
  const notes = textarea.value.trim();
  
  try {
    const response = await fetch(`/api/gigs/${gigId}/notes`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ notes })
    });
    
    if (!response.ok) {
      const errBody = await response.text();
      console.error('Notes update failed:', response.status, errBody);
      throw new Error(`Failed: ${response.status} ${errBody}`);
    }
    
    // FIX (May 21 2026): updateBookedGigNotes is defined at file top level
    // OUTSIDE the closure that holds venueGigsCache, so the cache update
    // here silently no-op'd (typeof check passed because of hoisting but
    // the inner reference resolved to the outer-scope's undeclared name).
    // Result: save hit the DB correctly but reopening the modal pulled
    // from the stale cache and showed the OLD notes — looked like the
    // save didn't work. Invalidate + reload the gigs feed so the next
    // modal open sees the saved notes.
    if (typeof window.invalidateGigs === 'function') window.invalidateGigs();
    if (typeof window.renderCalendar === 'function') window.renderCalendar();

    // Show saved indicator
    if (status) {
      status.style.opacity = '1';
      setTimeout(() => { status.style.opacity = '0'; }, 2500);
    }
  } catch (error) {
    console.error('Error updating gig notes:', error);
    if (status) {
      status.textContent = '✗ Failed to save';
      status.style.color = '#ef4444';
      status.style.opacity = '1';
      setTimeout(() => {
        status.style.opacity = '0';
      }, 3000);
      // Reset for next attempt after fade
      setTimeout(() => {
        status.textContent = '✓ Notes saved';
        status.style.color = 'var(--accent-cyan, #06b6d4)';
      }, 3500);
    }
  }
}

// ============================================
// CANCEL GIG PAYMENT
// ============================================

window._showCancelPaymentModal = async function(gigId) {
  // Fetch fee config + the gig's slots in parallel. Slots drive the
  // per-row checkbox + reason UI. Also fetch transaction-status so
  // we can show the venue exactly how long they have to act.
  let feePct = '5';
  let slots = [];
  let gigMeta = null;
  let cutoffMs = null;
  try {
    const [cfgRes, slotsRes, txStatusRes] = await Promise.all([
      fetch('/api/stripe/config', { credentials: 'include' }),
      fetch(`/api/gigs/${gigId}/slots`, { credentials: 'include' }),
      fetch(`/api/stripe/gig/${gigId}/transaction-status`, { credentials: 'include' }),
    ]);
    if (cfgRes.ok) {
      const cfg = await cfgRes.json();
      const raw = cfg.platform_fee_percent;
      if (raw != null) feePct = (Number(raw) % 1 === 0) ? String(raw) : Number(raw).toFixed(1);
    }
    if (slotsRes.ok) slots = await slotsRes.json();
    if (txStatusRes.ok) {
      gigMeta = await txStatusRes.json();
      // gigMeta.scheduled_process_at is the deadline. Convert to ms for the timer.
      if (gigMeta && gigMeta.scheduled_process_at) {
        const _d = new Date(gigMeta.scheduled_process_at.replace(' ', 'T') + 'Z');
        if (!isNaN(_d.getTime())) cutoffMs = _d.getTime();
      }
    }
  } catch (e) {
    alert('Unable to load slot list.');
    return;
  }

  // Filter to slots whose payment is actually cancellable: booked
  // with an artist. Door-deal pre-settle slots are still cancellable —
  // they have a guarantee transaction already on the schedule.
  const cancellable = (slots || []).filter(s => s.artist_id && s.status === 'booked');
  if (cancellable.length === 0) {
    alert('No cancellable slots — every booked artist on this gig has already been paid out or cancelled.');
    return;
  }

  const _esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const _money = c => '$' + ((Number(c) || 0) / 100).toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:2});
  const _dollars = d => '$' + (Number(d) || 0).toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:2});

  // Per-slot row HTML. Each row has its own checkbox + reason textarea.
  // Textarea starts disabled; checkbox toggle enables/disables it.
  // Pay column shows the slot's listed pay (with door breakdown
  // inline for door deals so the venue sees what they're saving).
  // For settled door deals we ALSO surface the guarantee floor +
  // door-share amount so the venue understands "you settled at $X,
  // that's the amount being cancelled" — clearer audit context.
  const slotRowsHtml = cancellable.map(s => {
    const slotN = s.slot_number || '?';
    const who = s.artist_name || 'Artist';
    const isDoor = String(s.deal_type || '').toLowerCase() === 'door';
    let payHtml;
    if (isDoor) {
      const gua = _money(s.guarantee_cents || 0);
      const pct = parseInt(s.door_pct, 10) || 0;
      if (s.settled_at && s.settled_pay_cents != null) {
        const shareCents = Math.floor((Number(s.door_receipts_cents) || 0) * pct / 100);
        payHtml = `<strong>${_money(s.settled_pay_cents)}</strong>
          <span style="color:var(--text-muted, #94a3b8);font-size:0.72rem;display:block;margin-top:1px;">
            ${gua} guarantee + ${pct}% door (${_money(shareCents)} share)
          </span>`;
      } else {
        payHtml = `<strong>${gua}</strong>
          <span style="color:#fbbf24;font-size:0.72rem;display:block;margin-top:1px;">
            ${gua} guarantee + ${pct}% door · not yet settled
          </span>`;
      }
    } else {
      payHtml = `<strong>${(window.gfPayText ? window.gfPayText(s.pay) : _dollars(s.pay || 0))}</strong>`;
    }
    return `
      <div class="cancel-slot-row" data-slot-id="${s.id}" data-slot-num="${slotN}" data-artist-name="${_esc(who)}"
        style="padding:12px 14px;margin-bottom:10px;background:rgba(255,255,255,0.025);border:1px solid rgba(255,255,255,0.08);border-radius:8px;">
        <label style="display:grid;grid-template-columns:auto 1fr max-content;column-gap:12px;align-items:center;cursor:pointer;">
          <input type="checkbox" class="cancel-slot-check" style="width:18px;height:18px;cursor:pointer;accent-color:#ef4444;">
          <div>
            <div style="color:#a78bfa;font-weight:600;font-size:0.82rem;">Slot ${slotN} · ${_esc(who)}</div>
          </div>
          <div style="color:var(--text, #e4e7eb);font-size:0.85rem;text-align:right;">${payHtml}</div>
        </label>
        <textarea class="cancel-slot-reason" rows="2"
          placeholder="Reason for not paying ${_esc(who)} (required when checked)"
          disabled
          style="margin-top:10px;width:100%;padding:8px 12px;background:rgba(255,255,255,0.04);border:1px solid rgba(255,255,255,0.12);border-radius:6px;color:#fff;font-size:0.82rem;resize:vertical;box-sizing:border-box;font-family:inherit;opacity:0.5;"></textarea>
      </div>
    `;
  }).join('');

  const overlay = document.createElement('div');
  overlay.id = 'cancelPaymentOverlay';
  overlay.style.cssText = 'position:fixed;inset:0;z-index:10001;background:rgba(0,0,0,0.75);display:flex;align-items:center;justify-content:center;padding:20px;overflow-y:auto;';
  overlay.innerHTML = `
    <div style="background:var(--card-bg,#1a1a2e);border:1px solid rgba(239,68,68,0.3);border-radius:12px;max-width:580px;width:100%;padding:24px 26px;box-shadow:0 20px 60px rgba(0,0,0,0.5);max-height:90vh;overflow-y:auto;">
      <h3 style="margin:0 0 4px 0;color:#ef4444;font-size:1.1rem;">⚠️ Cancel Slot Payments</h3>
      <p style="color:var(--text-muted,#999);font-size:0.82rem;margin:0 0 6px 0;line-height:1.5;">
        Check each slot whose payment you want to cancel and provide a reason. Unchecked
        slots will continue to be paid as scheduled.
      </p>
      <div id="cancelPayDeadline" style="display:none;font-size:0.78rem;color:#fbbf24;margin:0 0 14px 0;padding:8px 12px;background:rgba(245,158,11,0.08);border:1px solid rgba(245,158,11,0.3);border-radius:6px;line-height:1.4;">
        <!-- populated by _refreshDeadline below -->
      </div>
      <div id="cancelSlotList">${slotRowsHtml}</div>
      <p style="color:rgba(239,68,68,0.75);font-size:0.74rem;margin:14px 0 6px 0;line-height:1.5;">
        ⚠️ Cancelling a slot's payment still requires the venue to pay the
        GigsFill platform fee (${feePct}%) for that slot.
      </p>
      <p style="color:var(--text-muted,#777);font-size:0.7rem;margin:0 0 16px 0;line-height:1.45;">
        <em>Disclaimer: Payment disputes are between the venue and artist. GigsFill is
        not involved in resolving payment disputes and is not responsible for the
        outcome. The artist may contact you directly regarding this matter.</em>
      </p>
      <div style="display:flex;gap:10px;justify-content:flex-end;">
        <button id="cancelPayOverlayClose" class="btn ghost"
          style="background:transparent;border:1px solid rgba(255,255,255,0.15);color:var(--text-gray);padding:8px 18px;font-size:0.85rem;border-radius:6px;cursor:pointer;">Cancel</button>
        <button id="cancelPayConfirmBtn" class="btn"
          style="background:rgba(239,68,68,0.35);color:rgba(255,255,255,0.5);padding:8px 18px;font-size:0.85rem;border:none;border-radius:6px;cursor:not-allowed;opacity:0.6;" disabled>Confirm — 0 slots</button>
      </div>
      <div id="cancelPayStatus" style="margin-top:12px;text-align:center;font-size:0.85rem;"></div>
    </div>
  `;
  document.body.appendChild(overlay);

  const confirmBtn = overlay.querySelector('#cancelPayConfirmBtn');
  function closeCancelPaymentAndGigModal() {
    if (_deadlineTimer) { clearInterval(_deadlineTimer); _deadlineTimer = null; }
    overlay.remove();
    const gigModal = document.getElementById('gigModal');
    if (gigModal) gigModal.classList.add('hidden');
  }
  overlay.querySelector('#cancelPayOverlayClose').onclick = closeCancelPaymentAndGigModal;
  overlay.addEventListener('click', (e) => { if (e.target === overlay) e.stopPropagation(); });

  // Deadline timer — show "5h 23m left" countdown to the venue so they
  // understand the cancel window is finite. Refresh every minute. When
  // the window closes the message flips and the Confirm button is
  // hard-disabled (server-side check is still the source of truth).
  let _deadlineTimer = null;
  const deadlineEl = overlay.querySelector('#cancelPayDeadline');
  function _refreshDeadline() {
    if (cutoffMs == null) return;
    const remainMs = cutoffMs - Date.now();
    const fmt = new Date(cutoffMs).toLocaleString('en-US', {
      hour: 'numeric', minute: '2-digit', timeZoneName: 'short',
      month: 'short', day: 'numeric'
    });
    deadlineEl.style.display = 'block';
    if (remainMs <= 0) {
      deadlineEl.innerHTML = `<strong>⏰ The cancel window closed at ${fmt}.</strong> The payout has already fired — refunds require admin action via the Payments console.`;
      deadlineEl.style.color = '#ef4444';
      deadlineEl.style.background = 'rgba(239,68,68,0.08)';
      deadlineEl.style.borderColor = 'rgba(239,68,68,0.3)';
      // Disable Confirm + show why
      confirmBtn.disabled = true;
      confirmBtn.style.background = 'rgba(239,68,68,0.2)';
      confirmBtn.style.color = 'rgba(255,255,255,0.4)';
      confirmBtn.style.cursor = 'not-allowed';
      confirmBtn.textContent = 'Cancel window closed';
      return;
    }
    const hrs = Math.floor(remainMs / 3_600_000);
    const mins = Math.floor((remainMs % 3_600_000) / 60_000);
    const timeLeft = hrs > 0 ? `${hrs}h ${mins}m` : `${mins}m`;
    deadlineEl.innerHTML = `⏰ <strong>You have ${timeLeft} to act.</strong> The payout fires at ${fmt}; after that the artists are paid and refunds require admin help.`;
  }
  _refreshDeadline();
  if (cutoffMs != null) {
    _deadlineTimer = setInterval(_refreshDeadline, 60_000);
  }

  // Enable each row's reason textarea when its checkbox is on;
  // update the Confirm button label to show the count of selected
  // slots; disable Confirm when nothing is checked.
  function _refreshConfirm() {
    const n = overlay.querySelectorAll('.cancel-slot-check:checked').length;
    confirmBtn.disabled = n === 0;
    confirmBtn.textContent = n === 0 ? 'Confirm — 0 slots'
      : `Confirm Cancel — ${n} slot${n === 1 ? '' : 's'}`;
    // Visual disabled state — greyed out when nothing's selected so
    // the user doesn't think clicking will do something. Snaps back
    // to the active red when at least one slot is checked.
    if (n === 0) {
      confirmBtn.style.background = 'rgba(239,68,68,0.35)';
      confirmBtn.style.color = 'rgba(255,255,255,0.5)';
      confirmBtn.style.cursor = 'not-allowed';
      confirmBtn.style.opacity = '0.6';
    } else {
      confirmBtn.style.background = '#ef4444';
      confirmBtn.style.color = '#fff';
      confirmBtn.style.cursor = 'pointer';
      confirmBtn.style.opacity = '1';
    }
  }
  overlay.querySelectorAll('.cancel-slot-row').forEach(row => {
    const cb = row.querySelector('.cancel-slot-check');
    const ta = row.querySelector('.cancel-slot-reason');
    cb.addEventListener('change', () => {
      ta.disabled = !cb.checked;
      ta.style.opacity = cb.checked ? '1' : '0.5';
      if (cb.checked) ta.focus();
      _refreshConfirm();
    });
  });

  confirmBtn.onclick = async () => {
    // Validate: every checked slot must have a non-empty reason.
    const selected = [];
    let validationFailed = false;
    overlay.querySelectorAll('.cancel-slot-row').forEach(row => {
      const cb = row.querySelector('.cancel-slot-check');
      const ta = row.querySelector('.cancel-slot-reason');
      if (!cb.checked) return;
      const reason = ta.value.trim();
      if (!reason) {
        ta.style.borderColor = '#ef4444';
        validationFailed = true;
        return;
      }
      ta.style.borderColor = 'rgba(255,255,255,0.12)';
      selected.push({
        slot_id: parseInt(row.dataset.slotId, 10),
        slot_num: row.dataset.slotNum,
        artist_name: row.dataset.artistName,
        reason
      });
    });
    if (validationFailed) {
      const status = overlay.querySelector('#cancelPayStatus');
      status.style.color = '#ef4444';
      status.textContent = 'Please provide a reason for every selected slot.';
      return;
    }
    if (!selected.length) return;

    confirmBtn.disabled = true;
    confirmBtn.textContent = 'Processing…';
    const status = overlay.querySelector('#cancelPayStatus');
    status.style.color = 'var(--text-muted)';
    status.textContent = `Cancelling ${selected.length} slot(s)…`;

    // Fire serially so each Stripe charge gets its own clean
    // success/failure outcome; parallel would still work
    // (idempotency keys are per-slot) but serial keeps the status
    // text usefully progressive.
    let totalFee = 0;
    const failures = [];
    const feeWarnings = [];
    for (let i = 0; i < selected.length; i++) {
      const s = selected[i];
      status.textContent = `Cancelling slot ${s.slot_num} (${s.artist_name})… ${i+1}/${selected.length}`;
      try {
        const res = await fetch('/api/stripe/cancel-slot-payment', {
          method: 'POST', credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ slot_id: s.slot_id, reason: s.reason })
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          const msg = Array.isArray(err.detail) ? err.detail.join(' ') : (err.detail || `HTTP ${res.status}`);
          throw new Error(msg);
        }
        const result = await res.json();
        totalFee += result.platform_fee_charged || 0;
        // Partial-success: cancellation recorded, but Stripe charge for
        // the platform fee failed. Venue needs to know their card wasn't
        // actually debited and admin will follow up.
        if (result.fee_charge_error) {
          feeWarnings.push(`Slot ${s.slot_num} (${s.artist_name}): card not charged — ${result.fee_charge_error}`);
        }
      } catch (e) {
        failures.push(`Slot ${s.slot_num} (${s.artist_name}): ${e.message}`);
      }
    }

    if (failures.length === selected.length) {
      status.style.color = '#ef4444';
      status.textContent = '✗ All cancellations failed. ' + failures[0];
      confirmBtn.disabled = false;
      confirmBtn.textContent = `Retry — ${selected.length} slot${selected.length === 1 ? '' : 's'}`;
      return;
    }

    const okCount = selected.length - failures.length;
    const baseMsg = failures.length
      ? `Cancelled ${okCount}/${selected.length} slots.`
      : `✓ Cancelled ${okCount} slot${okCount === 1 ? '' : 's'}.`;
    const feeMsg = totalFee > 0 ? ` Platform fee charged: $${(totalFee/100).toFixed(2)}.` : '';
    if (failures.length || feeWarnings.length) {
      status.style.color = '#f59e0b';
      let html = baseMsg + feeMsg;
      if (failures.length) {
        html += `<br><strong>Failed:</strong><br><em style="font-size:0.75rem;">${failures.join('<br>')}</em>`;
      }
      if (feeWarnings.length) {
        html += `<br><strong>⚠️ Fee charge issues (admin will follow up):</strong><br><em style="font-size:0.75rem;">${feeWarnings.join('<br>')}</em>`;
      }
      status.innerHTML = html;
    } else {
      status.style.color = '#22c55e';
      status.textContent = baseMsg + feeMsg;
    }
    confirmBtn.style.display = 'none';
    overlay.querySelector('#cancelPayOverlayClose').textContent = 'Close';
    overlay.querySelector('#cancelPayOverlayClose').onclick = () => {
      overlay.remove();
      const gigModal = document.getElementById('gigModal');
      if (gigModal) gigModal.classList.add('hidden');
    };

    // Hide the cancel button on the gig modal + refresh activity / billing.
    const cpb = document.getElementById('cancelGigPaymentBtn');
    if (cpb) cpb.style.display = 'none';
    if (window.activityCenterVenue) window.activityCenterVenue.loadNotifications();
    if (typeof loadVenueBillingHistory === 'function') loadVenueBillingHistory();
    try {
      window.dispatchEvent(new CustomEvent('gigsfill:payments-stale', {
        detail: { reason: 'slot-cancel', gig_id: gigId }
      }));
    } catch (_) {}

    // ITEM 6: refresh the venue calendar so the gig bubble reflects
    // the new state. invalidateGigs() drops the gigs cache; the
    // next renderCalendar() refetches. Both functions are top-level
    // in this module — same hook used after booking / cancellation
    // flows.
    try {
      if (typeof invalidateGigs === 'function') invalidateGigs();
      if (typeof renderCalendar === 'function') await renderCalendar();
    } catch (_) {}
  };
};

// ============================================
// COUNTERSIGN FUNCTIONS
// ============================================

window._doCountersign = async function(contractId) {
  // Per-contract ids (multi-slot can have >1 pending block in one modal).
  // Fall back to legacy non-suffixed ids for the standalone overlay
  // version still used by Activity Center deep-links.
  const nameEl = document.getElementById('modalCountersignName_' + contractId)
               || document.getElementById('modalCountersignName');
  const btn    = document.getElementById('modalCountersignBtn_' + contractId)
               || document.getElementById('modalCountersignBtn');
  const status = document.getElementById('modalCountersignStatus_' + contractId)
               || document.getElementById('modalCountersignStatus');

  const name = (nameEl && nameEl.value || '').trim();
  if (!name) { alert('Please type your full legal name.'); return; }

  btn.disabled = true;
  btn.textContent = 'Countersigning...';
  if (status) status.textContent = '';

  try {
    const res = await fetch('/api/gig-contracts/' + contractId + '/countersign', {
      method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ signature_name: name })
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Countersign failed');
    }

    // Hide this slot's button so it can't be re-clicked.
    btn.style.display = 'none';

    // Refresh data in background immediately so it's ready when modal closes.
    if (typeof window.invalidateGigs === 'function' && typeof window.renderCalendar === 'function') {
      window.invalidateGigs();
      window.renderCalendar();
    }
    if (window.activityCenterVenue) window.activityCenterVenue.loadNotifications();
    if (window.venueContracts && window.venueContracts.loadExecuted) window.venueContracts.loadExecuted();
    if (typeof loadVenueBillingHistory === 'function') loadVenueBillingHistory();

    // Multi-slot UX: if there are OTHER pending countersign blocks in the
    // same modal, leave the modal open so the venue can keep signing.
    // Mark THIS block as done and only auto-close once every pending
    // countersign for this gig is signed.
    const thisBlock = document.querySelector(
      '[data-countersign-block="' + contractId + '"]'
    );
    if (thisBlock) {
      // Replace this block's contents with a compact "signed" confirmation.
      thisBlock.innerHTML =
        '<div style="background:rgba(34,197,94,0.10);border:1px solid rgba(34,197,94,0.3);' +
        'border-radius:6px;padding:10px 12px;">' +
        '<p style="margin:0;font-size:0.85rem;color:#22c55e;font-weight:600;">' +
        '✓ Contract countersigned. Booking confirmed.</p></div>';
    }

    // Are there any unsigned countersign blocks left?
    const remaining = document.querySelectorAll(
      '[data-countersign-block] input[id^="modalCountersignName_"]'
    ).length;

    if (remaining > 0) {
      // Multi-slot, more pending — keep modal open. Show a transient hint
      // up top so the user knows.
      try {
        const titleEl = document.getElementById('modalTitle');
        if (titleEl && !titleEl.dataset.csHintShown) {
          const hint = document.createElement('div');
          hint.id = 'csMultiHint';
          hint.style.cssText = 'margin:8px 0 0;padding:6px 10px;background:rgba(34,197,94,0.08);border:1px solid rgba(34,197,94,0.25);border-radius:6px;font-size:0.78rem;color:#22c55e;';
          hint.textContent = '✓ Signed. ' + remaining + ' more contract' + (remaining > 1 ? 's' : '') + ' to countersign below.';
          titleEl.insertAdjacentElement('afterend', hint);
          titleEl.dataset.csHintShown = '1';
          // Auto-update the hint count whenever another contract is signed.
          // (We just set the text; subsequent calls will re-find #csMultiHint.)
        } else {
          const existing = document.getElementById('csMultiHint');
          if (existing) existing.textContent = '✓ Signed. ' + remaining + ' more contract' + (remaining > 1 ? 's' : '') + ' to countersign below.';
        }
      } catch (_) {}
      return;
    }

    // No more pending — show the final confirmation and auto-close.
    const finalHint = document.getElementById('csMultiHint');
    if (finalHint) finalHint.remove();
    if (status) {
      status.style.color = '#22c55e';
      status.innerHTML = '✓ Contract countersigned! Booking confirmed. <span style="color:var(--text-muted);font-size:0.78rem;">(Closing in 5 seconds, or click Close.)</span>';
    }
    setTimeout(() => {
      const modal = document.getElementById('gigModal');
      if (modal) modal.classList.add('hidden');
      // Reset the multi-slot hint flag so the next time the modal opens
      // we don't suppress the hint.
      const titleEl2 = document.getElementById('modalTitle');
      if (titleEl2 && titleEl2.dataset.csHintShown) delete titleEl2.dataset.csHintShown;
    }, 5000);
  } catch (e) {
    btn.disabled = false;
    btn.textContent = 'Countersign & Confirm Booking';
    if (status) { status.style.color = '#ef4444'; status.textContent = '✗ ' + e.message; }
  }
};

// Called from Activity Center countersign link
window.showCountersignModal = async function(gigId) {
  try {
    // Fetch gig data from cached gigs or API
    const gigsRes = await fetch('/gigs', { credentials: 'include' });
    if (!gigsRes.ok) throw new Error('Failed to load gigs');
    const allGigs = await gigsRes.json();
    const gig = allGigs.find(g => g.id === gigId);
    if (!gig) throw new Error('Gig not found');
    
    // Use the existing modal system (openGigModal handles pending_contract)
    if (typeof window.openGigModal === 'function') {
      window.openGigModal(gig);
      // Show the modal if hidden
      const modal = document.getElementById('gigModal');
      if (modal) modal.classList.remove('hidden');
    } else {
      // Fallback: build a standalone overlay
      const cRes = await fetch('/api/gigs/' + gigId + '/contract', { credentials: 'include' });
      if (!cRes.ok) throw new Error('No contract found');
      const cData = await cRes.json();
      if (!cData.has_contract || !cData.id) throw new Error('No contract found');
      
      const fullRes = await fetch('/api/gig-contracts/' + cData.id, { credentials: 'include' });
      if (!fullRes.ok) throw new Error('Failed to load contract');
      const fc = await fullRes.json();
      
      const body = fc.rendered_body || fc.contract_body || '';
      const artistSig = fc.artist_signature_name || fc.artist_name || 'Artist';
      const artistSigDate = fc.artist_signature_date ? formatUTC(fc.artist_signature_date, 'date', false) : '';
      const contractLinkHtml = (fc.signed_pdf_path) ? ` <a href="${fc.signed_pdf_path}" target="_blank" rel="noopener" style="color:var(--cyan);font-size:0.85rem;margin-left:6px;">View contract</a>` : '';
      
      const overlay = document.createElement('div');
      overlay.style.cssText = 'position:fixed;inset:0;z-index:10000;background:rgba(0,0,0,0.7);display:flex;align-items:center;justify-content:center;';
      overlay.innerHTML = `
        <div style="background:var(--card-bg,#1a1a2e);border:1px solid rgba(255,255,255,0.1);border-radius:12px;max-width:600px;width:90%;max-height:85vh;overflow-y:auto;padding:24px;">
          <h3 style="margin:0 0 16px 0;color:var(--text,#fff);font-size:1.1rem;">📋 Countersign Contract</h3>
          ${body ? '<div style="background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.1);border-radius:8px;padding:16px;max-height:250px;overflow-y:auto;margin-bottom:12px;font-size:0.82rem;line-height:1.7;color:var(--text,#fff);">' + body + '</div>' : ''}
          <div style="background:rgba(34,197,94,0.08);border:1px solid rgba(34,197,94,0.2);border-radius:8px;padding:10px;margin-bottom:14px;">
            <p style="margin:0;font-size:0.8rem;color:#22c55e;">✓ Contract signed by: <strong>${artistSig}</strong>${artistSigDate ? ' on ' + artistSigDate : ''}${contractLinkHtml}</p>
          </div>
          <div style="border-top:1px solid rgba(255,255,255,0.1);padding-top:14px;">
            <label style="display:block;font-size:0.85rem;color:var(--text-muted,#999);margin-bottom:6px;font-weight:600;">Your Full Legal Name (Venue Countersignature)</label>
            <input type="text" id="modalCountersignName" placeholder="Type your full legal name" style="width:100%;padding:10px 14px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.15);border-radius:6px;color:#fff;font-size:0.9rem;box-sizing:border-box;">
            <div style="margin-top:12px;display:flex;align-items:center;gap:12px;">
              <button onclick="window._doCountersign(${cData.id})" id="modalCountersignBtn" class="btn primary" style="padding:10px 24px;">Countersign & Confirm Booking</button>
              <button onclick="this.closest('div[style*=fixed]').remove()" class="btn ghost" style="padding:10px 16px;">Cancel</button>
              <span id="modalCountersignStatus" style="font-size:0.85rem;"></span>
            </div>
          </div>
        </div>
      `;
      document.body.appendChild(overlay);
      overlay.addEventListener('click', (e) => { if (e.target === overlay) e.stopPropagation(); });
    }
  } catch(e) {
    alert('Could not load contract: ' + e.message);
  }
};

// ─── New Gig Blast Prompt ─────────────────────────────────────────────────────
// Shows a per-gig table modal respecting Email Center preferences.
// gigEntries: [{id, date, daysUntil, slotCount}]
// blastSettings: from window.venueBlinkSettings
window._showNewGigBlastPrompt = async function(gigEntries, blastSettings, _venueId) {
  if (!gigEntries || gigEntries.length === 0) return;

  // Determine which windows apply from Email Center settings
  const s36h   = blastSettings && blastSettings['open_gig_36h'];
  const s1w    = blastSettings && blastSettings['open_gig_1w'];
  const s2w    = blastSettings && blastSettings['open_gig_2w'];
  const s4w    = blastSettings && blastSettings['open_gig_4w'];

  // blast_all_enabled on the 36h setting controls the radius blast option
  const radiusEnabled = s36h && s36h.blast_all_enabled;
  const radiusMiles   = (s36h && s36h.blast_all_radius) || 20;

  // Window thresholds in days
  // Manual blast — show ALL created gigs regardless of Email Center window settings
  // (Email Center windows are for automated scheduled blasts only)
  const windowForGig = (d) => {
    if (d <= 1)  return '36h';
    if (d <= 7)  return '1w';
    if (d <= 14) return '2w';
    if (d <= 28) return '4w';
    return 'future'; // beyond 4 weeks — still show so venue can blast upcoming gigs
  };

  // Show all created gigs
  const rows = gigEntries.slice();

  const fmt = d => {
    const [y,mo,day] = d.split('-');
    return new Date(parseInt(y), parseInt(mo)-1, parseInt(day))
      .toLocaleDateString('en-US', {month:'numeric', day:'numeric', year:'2-digit'});
  };

  // Phase 2 migration: was a 90-line inline DOM-builder modal (table with
  // per-gig blast checkboxes + status message + dynamic button states).
  // Now uses showStyledModal — same table markup inside, but the modal
  // chrome (overlay + card + footer buttons) comes from the unified system.
  // Default purple→cyan tone since this is a neutral "choose what to do"
  // dialog, not an error or confirmation.

  let tableRows = rows.map(g => {
    const win = windowForGig(g.daysUntil);
    const showRadius = radiusEnabled && (win === '36h' || win === '1w');
    const prefDefaultChecked = true; // always default preferred on
    const radDefaultChecked  = radiusEnabled && win === '36h'; // radius default checked only at 36h

    return `<tr data-gig-id="${g.id}" data-show-radius="${showRadius}">
      <td style="padding:10px 12px;font-size:0.88rem;color:var(--text);white-space:nowrap;font-weight:600;">${fmt(g.date)}</td>
      <td style="padding:10px 12px;">
        <label style="display:flex;align-items:center;gap:6px;font-size:0.82rem;color:var(--text-gray);cursor:pointer;">
          <input type="checkbox" class="pref-cb" data-gig="${g.id}" ${prefDefaultChecked ? 'checked' : ''} style="width:15px;height:15px;accent-color:#635bff;">
          All Preferred Artists
        </label>
      </td>
      <td style="padding:10px 12px;">
        ${showRadius ? `<label style="display:flex;align-items:center;gap:6px;font-size:0.82rem;color:var(--text-gray);cursor:pointer;">
          <input type="checkbox" class="radius-cb" data-gig="${g.id}" ${radDefaultChecked ? 'checked' : ''} style="width:15px;height:15px;accent-color:#f59e0b;">
          All Artists within ${radiusMiles} mi
        </label>` : `<span style="font-size:0.78rem;color:var(--text-gray);">—</span>`}
      </td>
    </tr>`;
  }).join('');

  const bodyHtml =
    /* THE OLD SENTENCE WAS FALSE, and this file already said so.
       It read *"These gigs fall within your Email Center blast
       windows"* while the comment on `windowForGig` twenty lines up
       reads *"Manual blast - show ALL created gigs regardless of
       Email Center window settings"*. 2026-12-01, the owner, having
       just made a gig for April: *"the text above says 'These gigs
       fall within your Email Center blast windows'. Not sure why
       this is here, i am creating another gig in April that is out
       of the 4 week blast window."*

       It also explains the dash. A Radius Blast is offered only
       inside 36h/1w, so every other row showed a bare '-' with no
       reason -- the same report: *"radius blast is blank"*. That
       limit is deliberate: a mail to every act within the radius
       about a night four months out is not something anyone can act
       on, and the automatic windows cover the near dates.

       A sentence is not a code path and nothing fails when it lies,
       which is why this one outlived the filter it described. */
    '<p>Choose who to email about these dates. Your Email Center '
    + 'blast windows govern the AUTOMATIC reminders; this is a '
    + 'manual send, so every date you just created is listed, '
    + 'however far out it is.</p>'
    + '<p style="font-size:0.82rem;color:var(--text-gray);'
    + 'margin:6px 0 0;">A Radius Blast is offered only for dates '
    + 'within a week &mdash; further out it shows &mdash; because a '
    + 'mail to every artist in range about a night months away is '
    + 'not something they can act on. Preferred artists can be '
    + 'emailed about any date.</p>' +
    '<div class="gf-panel" style="padding:0;margin-top:12px;overflow-x:auto;">' +
      '<table style="width:100%;border-collapse:collapse;min-width:400px;">' +
        '<thead><tr style="border-bottom:1px solid var(--border);">' +
          '<th style="padding:10px 12px;text-align:left;font-size:0.72rem;color:var(--text-gray);font-weight:700;text-transform:uppercase;letter-spacing:0.05em;">Date</th>' +
          '<th style="padding:10px 12px;text-align:left;font-size:0.72rem;color:var(--text-gray);font-weight:700;text-transform:uppercase;letter-spacing:0.05em;">Preferred Artists</th>' +
          '<th style="padding:10px 12px;text-align:left;font-size:0.72rem;color:var(--text-gray);font-weight:700;text-transform:uppercase;letter-spacing:0.05em;">Radius Blast</th>' +
        '</tr></thead>' +
        '<tbody id="_blastTbody">' + tableRows + '</tbody>' +
      '</table>' +
    '</div>';

  // Capture the overlay returned by showStyledModal so the button handler
  // can read its own checkboxes reliably. Was using document.querySelector
  // ('.gfm-modal-overlay') which returns the FIRST match in DOM order — if
  // an earlier modal was still stacked (e.g. the "some dates skipped" failure
  // modal shown by the recurring path before this blast prompt), the reader
  // grabbed that earlier overlay's checkboxes (empty), gigSelections came out
  // empty, and the batch-blast fetch never fired. Fixed Jul 2026 after 14
  // Cannons' Saturday-recurring blast silently no-oped because 2026-08-08
  // conflicted with an existing gig, triggering the failure modal first.
  const _blastOverlay = window.showStyledModal(
    '⚡ Send Blast Emails?',
    bodyHtml,
    [
      {
        text: 'Skip', style: 'ghost',
        onClick: () => { showGigSuccess('Gig created successfully!'); }
      },
      {
        text: 'Send Selected Blasts', style: 'primary',
        onClick: async () => {
          // Read checkbox state from THIS modal's overlay reference.
          const overlay = _blastOverlay || document.querySelector('.gfm-modal-overlay');
          if (!overlay) return; // safety
          const gigSelections = [];
          for (const g of rows) {
            const prefCb   = overlay.querySelector(`.pref-cb[data-gig="${g.id}"]`);
            const radiusCb = overlay.querySelector(`.radius-cb[data-gig="${g.id}"]`);
            const doPreferred = prefCb && prefCb.checked;
            const doRadius    = radiusCb && radiusCb.checked;
            if (!doPreferred && !doRadius) continue;
            gigSelections.push({ id: g.id, blast_preferred: doPreferred, blast_all: doRadius, blast_radius: radiusMiles });
          }

          // Audit fix (May 2026 part 5): surface batch-blast failures so the
          // venue isn't told emails sent when they didn't. We still close the
          // modal and refresh the calendar (the gig itself was created), but
          // distinguish "emails sent" from "emails failed".
          let _blastError = null;
          if (gigSelections.length > 0) {
            try {
              const _br = await fetch(`/api/venues/${_venueId}/batch-blast`, {
                method: 'POST',
                credentials: 'include',
                headers: {'Content-Type':'application/json'},
                body: JSON.stringify({ gigs: gigSelections })
              });
              if (!_br.ok) {
                let _detail = `HTTP ${_br.status}`;
                try { const _j = await _br.json(); if (_j && _j.detail) _detail = _j.detail; } catch(_) {}
                _blastError = _detail;
              }
            } catch (e) {
              _blastError = (e && e.message) || 'Network error';
            }
          }

          window.closeAllModals();
          if (typeof window.invalidateGigs === 'function') window.invalidateGigs();
          if (typeof window.renderCalendar === 'function') window.renderCalendar();

          if (_blastError) {
            window.showSuccessModal(
              'Gig Created (blast failed)',
              `The gig was created, but the blast email could not be sent: ${_blastError}. You can manually blast from the gig's calendar bubble.`
            );
          } else {
            window.showSuccessModal(
              'Gig Created',
              gigSelections.length > 0
                ? 'Emails sent — artists will be alerted to your new gig!'
                : 'Gig created successfully!'
            );
          }
          return false; // we already closed manually
        }
      },
    ],
    { size: 'lg' }
  );
};

