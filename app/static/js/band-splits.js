/**
 * band-splits.js — paying the band, on the artist's Payments tab.
 *
 * 2026-11-17, the owner: *"Status should be user assignable so they can keep
 * track if the venue paid them or not... [and] Calculate Band Splits, i think
 * this could be a useful function for managers... The reason for this is to
 * give the band manager an easy way to calculate and track payments to band
 * members after payment has been made. None of this is required, just a tool
 * for them."*
 *
 * GIGSFILL MOVES NO MONEY HERE, and the panel says so in as many words. Every
 * figure is the band's own record of payments the manager made themselves.
 *
 * The server owns the arithmetic that matters: the gig pay comes from the
 * transaction row (never from this page), and percentages are turned into
 * dollars on save. This file keeps the live preview honest between saves --
 * edit a percentage and the dollars follow, edit the dollars and the
 * percentage follows, and the running total goes red the moment the lines
 * stop adding up to the gig pay.
 */
(function () {
  'use strict';

  var _esc = function (v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;',
               "'": '&#39;' }[c];
    });
  };

  // Attributes that make a field "lock in" -- 2026-11-17, the owner: *"make
  // everything lock in with Enter key or clicking to another place."* Enter
  // blurs the field, and the blur is what saves, so there is one path to the
  // server rather than two that can disagree. Written once here instead of
  // being pasted onto eight inputs.
  function _lock(gigId) {
    return ' onkeydown="if(event.key===&#39;Enter&#39;){event.preventDefault();this.blur();}"'
      + ' onblur="bandSplits.commit(' + gigId + ')"';
  }

  // Per-gig working copy. Edits are kept here and written back when a field
  // is left or Enter is pressed.
  var _state = {};        // gigId -> { pay_cents, rows[], methods[], dirty }

  function _artistId() {
    return (typeof getArtistId === 'function') ? getArtistId() : 0;
  }

  function _today() {
    var d = new Date();
    var m = String(d.getMonth() + 1);
    var day = String(d.getDate());
    return d.getFullYear() + '-' + (m.length < 2 ? '0' + m : m) + '-'
      + (day.length < 2 ? '0' + day : day);
  }

  function _money(cents) {
    return '$' + ((Number(cents) || 0) / 100).toFixed(2);
  }

  // ── fetch ───────────────────────────────────────────────────────────────

  async function _load(gigId, start) {
    var aid = _artistId();
    if (!aid) return null;
    var url = '/api/artists/' + aid + '/gigs/' + gigId + '/splits'
      + (start ? '/start' : '');
    var res = await fetch(url, {
      method: start ? 'POST' : 'GET', credentials: 'include'
    });
    if (!res.ok) {
      var detail = 'Could not open the band splits.';
      try { var d = await res.json(); if (d && d.detail) detail = d.detail; } catch (e) {}
      throw new Error(detail);
    }
    var data = await res.json();
    _state[gigId] = {
      pay_cents: Number(data.gig_pay_cents) || 0,
      tips_cents: Number(data.tips_cents) || 0,
      rows: (data.rows || []).map(function (r) {
        return {
          id: r.id, member_id: r.member_id, name: r.name || '',
          payment_method: r.payment_method || 'venmo',
          payment_method_other: r.payment_method_other || '',
          payment_handle: r.payment_handle || '',
          percent: Number(r.percent) || 0,
          amount_cents: Number(r.amount_cents) || 0,
          paid: !!r.paid,
          paid_date: r.paid_date || ''
        };
      }),
      methods: data.methods || [{ value: 'venmo', label: 'Venmo' }],
      dirty: false
    };
    return _state[gigId];
  }

  // ── arithmetic ──────────────────────────────────────────────────────────

  // Everything is divided from the fee PLUS the tip jar: a band splits the
  // tips the same way it splits the pay.
  function _divide(st) {
    return (Number(st.pay_cents) || 0) + (Number(st.tips_cents) || 0);
  }

  // Dollars from percentages, with the remainder spread a cent at a time so
  // the lines total the payout EXACTLY. A tool that is a cent out is a tool
  // nobody trusts with the next gig.
  function _recalcFromPercent(st) {
    var total = _divide(st);
    var raw = st.rows.map(function (r) { return total * (Number(r.percent) || 0) / 100; });
    var floored = raw.map(function (v) { return Math.floor(v); });
    var sum = floored.reduce(function (a, b) { return a + b; }, 0);
    var want = Math.round(raw.reduce(function (a, b) { return a + b; }, 0));
    var remainder = want - sum;
    // Biggest fractional parts first — the standard largest-remainder rule,
    // so the extra cents land where they are most nearly owed.
    var order = raw.map(function (v, i) { return { i: i, frac: v - Math.floor(v) }; })
      .sort(function (a, b) { return b.frac - a.frac; });
    for (var k = 0; k < remainder && k < order.length; k++) {
      floored[order[k].i] += 1;
    }
    st.rows.forEach(function (r, i) { r.amount_cents = floored[i]; });
  }

  function _percentFromAmount(st, idx) {
    var r = st.rows[idx];
    var total = _divide(st);
    r.percent = total > 0
      ? Math.round((r.amount_cents / total) * 1000000) / 10000
      : 0;
  }

  function _totals(st) {
    return {
      percent: st.rows.reduce(function (a, r) { return a + (Number(r.percent) || 0); }, 0),
      cents: st.rows.reduce(function (a, r) { return a + (Number(r.amount_cents) || 0); }, 0)
    };
  }

  // Does the split add up? ONE answer, used by the first draw and by every
  // keystroke after it. It was written twice until a mutant showed that
  // breaking one copy left the other still telling the truth.
  function _addsUp(st) {
    var t = _totals(st);
    return Math.abs(t.percent - 100) <= 0.011 && t.cents === _divide(st);
  }

  // And one line that says so, so the two paths cannot word it differently.
  // 2026-11-17, the owner: *"the text 'doesn't add up yet', change to
  // 'Must add up to $5' or whatever the Total Paid should be."* Naming
  // the figure beats naming the problem -- it says what to type next.
  function _totalsLine(st) {
    var t = _totals(st);
    return t.percent.toFixed(2).replace(/\.00$/, '') + '% \u00b7 ' + _money(t.cents)
      + (_addsUp(st) ? ' \u2713'
                     : ' \u2014 must add up to ' + _money(_divide(st)));
  }

  // ── render ──────────────────────────────────────────────────────────────

  function _methodOptions(st, row) {
    return st.methods.map(function (m) {
      return '<option value="' + _esc(m.value) + '"'
        + (row.payment_method === m.value ? ' selected' : '') + '>'
        + _esc(m.label) + '</option>';
    }).join('');
  }

  function _render(gigId) {
    var body = document.getElementById('splitsBody-' + gigId);
    var st = _state[gigId];
    if (!body || !st) return;
    var t = _totals(st);
    var off = !_addsUp(st);

    var h = '<div style="background:var(--bg);border:1px solid var(--border);'
      + 'border-radius:8px;padding:14px;">';
    // The heading carries the whole sum, on the owner's instruction:
    // *"in upper left we have 'Band Splits - $5.00 to divide' make this line
    // have it all: $5.00 + Text Field (example text say 'Tips', force
    // numerals only, auto fill cents as they type) = $5.00 Total Payout"*.
    // The tips box is a cents-first mask -- typing 500 reads $5.00 -- so
    // there is no decimal point to get wrong mid-gig.
    h += '<div style="display:flex;justify-content:space-between;align-items:center;'
      + 'flex-wrap:wrap;gap:8px;margin-bottom:4px;">'
      + '<div style="font-size:0.8rem;font-weight:700;color:var(--text-white);'
      + 'display:flex;align-items:center;gap:6px;flex-wrap:wrap;">'
      + '<span>Band Splits</span>'
      + '<span style="font-weight:400;color:var(--text-gray);">—</span>'
      + '<span>' + _money(st.pay_cents) + '</span>'
      + '<span style="font-weight:400;color:var(--text-gray);">+</span>'
      + '<input id="splitsTips-' + gigId + '" value="'
      + (st.tips_cents ? _money(st.tips_cents) : '') + '" placeholder="Tips"'
      + ' inputmode="numeric" data-tooltip="Tips the band took that night.&#10;'
      + 'Type the digits \u2014 500 reads $5.00 \u2014 and they are divided with the pay."'
      // Centered, 2026-11-19 on the owner's instruction: *"center the example
      // text 'tips' and also center the digits the user enters"*. One
      // `text-align` covers both -- the placeholder and the value share it --
      // and it was `right`, which left the word "Tips" hugging the edge
      // between the + and = signs it sits between.
      + ' style="background:var(--card);border:1px solid var(--border);border-radius:5px;'
      + 'color:var(--text);font-size:0.75rem;padding:4px 7px;width:84px;text-align:center;"'
      + ' oninput="bandSplits.tips(' + gigId + ',this)"'
      + _lock(gigId) + '>'
      + '<span style="font-weight:400;color:var(--text-gray);">=</span>'
      + '<span id="splitsDivide-' + gigId + '">' + _money(_divide(st)) + '</span>'
      + '<span style="font-weight:400;color:var(--text-gray);">Total Payout</span>'
      + '</div>'
      + '<div id="splitsTotals-' + gigId + '" style="font-size:0.72rem;color:'
      + (off ? '#f59e0b' : '#10b981')
      + ';font-weight:600;text-align:right;min-width:230px;">'
      + _totalsLine(st) + '</div></div>';
    // The sentence that keeps this honest.
    h += '<p style="margin:0 0 12px;font-size:0.7rem;color:var(--text-muted);line-height:1.5;">'
      + 'Your own record. GigsFill doesn’t send these payments or check them — '
      + 'you pay your band the way you always have, and tick them off here.</p>';

    if (!st.rows.length) {
      h += '<p style="font-size:0.78rem;color:var(--text-gray);margin:0 0 12px;">'
        + 'No one on the list yet.</p>';
    } else {
      // table-layout: fixed + a colgroup, so NOTHING moves as the panel is
      // used. 2026-11-17, the owner: *"lock all of these columns, I don't
      // like that they move depending on what user clicks. For instance,
      // choosing Other in pulldown, shifts everything. Or clicking Paid
      // button to activate it, shifts columns."* With automatic layout each
      // column is sized from its widest content, so the free-text box that
      // appears under "Other" and the Paid button growing a tick re-flowed
      // the row. Fixed layout reads these widths and ignores the content.
      h += '<div style="overflow-x:auto;"><table style="width:100%;'
        + 'border-collapse:collapse;min-width:760px;table-layout:fixed;">';
      // 2026-11-17, the owner: *"let's make the % and Pay fields both less
      // wide, they don't need to waste so much room. % field can be just 3
      // digits wide. Pay can be 6 digits... Doing this gives us more room
      // for Pays With field."* So the two number columns are sized in px for
      // the digits they hold, and the slack goes to Pays With, which has to
      // fit a dropdown AND a free-text box side by side.
      h += '<colgroup>'
        + '<col style="width:21%">'     // Band Member
        + '<col style="width:26%">'     // Pays With  (select + "Which?")
        + '<col style="width:23%">'     // Send To
        + '<col style="width:54px">'    // %     — 3 digits
        + '<col style="width:80px">'    // Pay   — 6 digits, 0000.00
        + '<col style="width:120px">'   // Paid Date
        + '<col style="width:76px">'    // Paid
        + '<col style="width:30px">'    // the x that drops a line
        + '</colgroup>';
      h += '<thead><tr>';
      ['Band Member', 'Pays With', 'Send To', '%', 'Pay', 'Paid Date', '', '']
        .forEach(function (head, i) {
          h += '<th style="text-align:left;padding:4px 6px;font-size:0.65rem;'
            + 'text-transform:uppercase;letter-spacing:0.05em;color:var(--text-muted);'
            + 'font-weight:700;white-space:nowrap;overflow:hidden;">'
            + head + '</th>';
        });
      h += '</tr></thead><tbody>';
      var inp = 'background:var(--card);border:1px solid var(--border);border-radius:5px;'
        + 'color:var(--text);font-size:0.75rem;padding:5px 7px;width:100%;box-sizing:border-box;';
      st.rows.forEach(function (r, i) {
        // Classed, because `tbody tr` also matches the header row -- the
        // selector engine does not care which section it sits in, and a
        // live recalc that updates row 0 writes into the <th> row.
        h += '<tr class="gf-split-row">';
        h += '<td style="padding:3px 6px;"><input value="' + _esc(r.name) + '" style="' + inp
          + '" oninput="bandSplits.edit(' + gigId + ',' + i + ',\'name\',this.value)"'
          + _lock(gigId) + '></td>';
        // The select and the "Which?" box share one row inside the cell,
        // so picking Other changes neither the column width nor the row
        // height -- it only splits the space already reserved here.
        h += '<td style="padding:3px 6px;"><div style="display:flex;gap:4px;align-items:center;">'
          + '<select class="gf-dark-select" style="font-size:0.75rem;'
          // Just enough for "Cash App" once the "Which?" box is sharing the
          // cell -- the owner: *"make the dropdown a bit smaller, just
          // enough to show Cash App, then this gives the Which? text box a
          // little more room to enter data."*
          + 'padding:5px 18px 5px 6px;min-width:0;flex:'
          + (r.payment_method === 'other' ? '0 0 84px' : '1 1 auto') + ';"'
          + ' onchange="bandSplits.edit(' + gigId + ',' + i
          + ',\'payment_method\',this.value)">' + _methodOptions(st, r) + '</select>'
          + (r.payment_method === 'other'
              ? '<input value="' + _esc(r.payment_method_other) + '" placeholder="Which?" style="'
                + inp + 'flex:1 1 auto;min-width:0;" oninput="bandSplits.edit(' + gigId + ',' + i
                + ',\'payment_method_other\',this.value)"'
                + _lock(gigId) + '>'
              : '')
          + '</div></td>';
        h += '<td style="padding:3px 6px;"><input value="' + _esc(r.payment_handle)
          + '" placeholder="@handle" style="' + inp + '" oninput="bandSplits.edit('
          + gigId + ',' + i + ',\'payment_handle\',this.value)"'
          + _lock(gigId) + '></td>';
        h += '<td style="padding:3px 4px;"><input type="number" min="0" max="100" step="0.01"'
          + ' maxlength="6" value="' + (Math.round(r.percent * 100) / 100)
          + '" style="' + inp + 'text-align:right;padding:5px 4px;"'
          + ' oninput="bandSplits.edit(' + gigId + ',' + i + ',\'percent\',this.value)"'
          + _lock(gigId) + '></td>';
        // *"Pay can be 6 digits, auto put decimals in and force only 2
        // digits after decimal"* -- the same cents-first mask as the tips
        // box: the digits fill from the right and the decimal point is never
        // typed, so it cannot be typed wrong.
        h += '<td style="padding:3px 4px;"><input inputmode="numeric" value="'
          + ((r.amount_cents || 0) / 100).toFixed(2) + '" style="' + inp
          + 'text-align:right;padding:5px 5px;"'
          + ' oninput="bandSplits.pay(' + gigId + ',' + i + ',this)"'
          + _lock(gigId) + '></td>';
        h += '<td style="padding:3px 6px;"><input type="date" value="'
          + _esc(String(r.paid_date || '').slice(0, 10)) + '" style="' + inp
          + '" oninput="bandSplits.edit(' + gigId + ',' + i + ',\'paid_date\',this.value)"'
          + _lock(gigId) + '></td>';
        // Dark until it is pressed, then unmistakable — the owner asked for
        // exactly that: *"a Paid button that is darkened, but when clicked is
        // highlighted and obvious this band member was paid."*
        h += '<td style="padding:3px 6px;"><button onclick="bandSplits.togglePaid(' + gigId + ',' + i + ')"'
          + ' data-tooltip="' + (r.paid ? 'Paid. Click to undo.' : 'Mark this member paid.&#10;Fills in today’s date if it is empty.') + '"'
          // One width, tick or no tick: padding alone makes the button
          // grow as it is pressed, which is the shift the owner saw.
          + ' style="width:100%;box-sizing:border-box;text-align:center;'
          + 'white-space:nowrap;font-size:0.7rem;font-weight:700;padding:5px 4px;border-radius:5px;cursor:pointer;'
          + (r.paid
              ? 'background:#10b981;border:1px solid #10b981;color:#06281d;'
              : 'background:rgba(255,255,255,0.03);border:1px solid var(--border);color:var(--text-muted);')
          + '">' + (r.paid ? '✓ Paid' : 'Paid') + '</button></td>';
        h += '<td style="padding:3px 6px;"><button onclick="bandSplits.removeRow(' + gigId + ',' + i + ')"'
          + ' data-tooltip="Take this line off tonight’s split." style="background:none;border:none;'
          + 'color:var(--text-muted);font-size:0.9rem;cursor:pointer;padding:2px 6px;">×</button></td>';
        h += '</tr>';
      });
      h += '</tbody></table></div>';
    }

    var btn = 'font-size:0.72rem;padding:6px 12px;border-radius:5px;cursor:pointer;'
      + 'background:transparent;border:1px solid var(--border);color:var(--text);';
    h += '<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:12px;">';
    h += '<button onclick="bandSplits.addRow(' + gigId + ')" style="' + btn
      + '" data-tooltip="Someone who played this one night — a sub, a horn player.&#10;'
      + 'They are added to your band list too, so next time they are already there.">+ Add Member</button>';
    h += '<button onclick="bandSplits.evenSplit(' + gigId + ')" style="' + btn
      + '" data-tooltip="Share the gig pay equally across every line.">Even Split</button>';
    h += '<button onclick="bandSplits.save(' + gigId + ')" class="btn primary"'
      + ' style="font-size:0.72rem;padding:6px 14px;"'
      + ' data-tooltip="Saves this split. Nothing is sent to anyone.">Save</button>';
    h += '<span id="splitsMsg-' + gigId + '" style="font-size:0.7rem;color:var(--text-muted);"></span>';
    h += '<span style="flex:1"></span>';
    h += '<button onclick="artistToggleSplits(' + gigId + ')" style="' + btn + '">Close</button>';
    h += '</div></div>';
    body.innerHTML = h;
    _syncRowState(gigId);
  }

  /**
   * The Band Splits cell up in the earnings row, kept in step as lines are
   * ticked. 2026-11-17, the owner: *"if user clicks the Paid button on all
   * the band members lines, then this gig has been paid out, so the Band
   * Split column would change to Paid."*
   *
   * Patched in place rather than by redrawing the table, because the table
   * redraw closes this panel -- and the person is still working in it.
   * Paid means EVERY line is ticked: one member still owed is still pending.
   */
  function _syncRowState(gigId) {
    var st = _state[gigId];
    if (!st) return;
    var paid = st.rows.length > 0 && st.rows.every(function (r) { return !!r.paid; });
    var state = paid ? 'paid' : 'pending';
    (window._artistEarnData || []).forEach(function (t) {
      if (Number(t.gig_id) === Number(gigId)) t.splits_state = state;
    });
    var cell = document.getElementById('splitsState-' + gigId);
    if (cell) {
      cell.textContent = paid ? '\u2713 Paid' : 'Pending';
      cell.style.color = paid ? '#10b981' : 'var(--text-muted)';
      cell.style.borderColor = paid ? 'rgba(16,185,129,0.45)' : 'var(--border)';
    }
  }

  function _msg(gigId, text, color) {
    var el = document.getElementById('splitsMsg-' + gigId);
    if (el) { el.textContent = text; el.style.color = color || 'var(--text-muted)'; }
  }

  // ── actions ─────────────────────────────────────────────────────────────

  var api = {
    edit: function (gigId, idx, field, value) {
      var st = _state[gigId];
      if (!st || !st.rows[idx]) return;
      var r = st.rows[idx];
      st.dirty = true;
      if (field === 'percent') {
        r.percent = Math.max(0, Math.min(100, Number(value) || 0));
        _recalcFromPercent(st);
        _renderTotalsOnly(gigId);
      } else {
        // The Pay box has its own masked handler, `pay()`. There is no
        // dollars-as-typed branch here any more: two ways of entering the
        // same figure is two ways to round it differently.

        r[field] = value;
        if (field === 'payment_method') _render(gigId);   // "Other" box appears
      }
    },
    /**
     * The tips box: digits only, filling cents from the right, so typing
     * 500 reads $5.00. No decimal point to put in the wrong place while
     * counting a jar at 1am.
     */
    tips: function (gigId, el) {
      var st = _state[gigId];
      if (!st || !el) return;
      var digits = String(el.value || '').replace(/[^0-9]/g, '').slice(0, 9);
      st.tips_cents = digits ? parseInt(digits, 10) : 0;
      st.dirty = true;
      // Shown back formatted, with the caret left at the end -- which is
      // where a cents-first mask always types.
      el.value = st.tips_cents ? _money(st.tips_cents) : '';
      try { el.setSelectionRange(el.value.length, el.value.length); } catch (e) {}
      // The shares stay as they are; what each share is WORTH moves.
      _recalcFromPercent(st);
      _renderTotalsOnly(gigId);
    },
    /**
     * The Pay box, masked the same way as Tips: six digits at most, cents
     * filling from the right, always two decimal places. Percent follows
     * from the figure.
     */
    pay: function (gigId, idx, el) {
      var st = _state[gigId];
      if (!st || !st.rows[idx] || !el) return;
      var digits = String(el.value || '').replace(/[^0-9]/g, '').slice(0, 6);
      var cents = digits ? parseInt(digits, 10) : 0;
      st.rows[idx].amount_cents = cents;
      _percentFromAmount(st, idx);
      st.dirty = true;
      el.value = (cents / 100).toFixed(2);
      try { el.setSelectionRange(el.value.length, el.value.length); } catch (e) {}
      _renderTotalsOnly(gigId);
    },
    /**
     * Enter, or clicking away. Writes whatever is in hand to the server and
     * says so -- without redrawing the panel, which would take the focus
     * away from wherever the person has just tabbed to.
     */
    commit: function (gigId) {
      var st = _state[gigId];
      if (!st || !st.dirty) return;
      return api.save(gigId, true);
    },
    togglePaid: function (gigId, idx) {
      var st = _state[gigId];
      if (!st || !st.rows[idx]) return;
      var r = st.rows[idx];
      r.paid = !r.paid;
      // *"Paid Date field, auto populate to the current days date, but
      // editable"* — filled on the way in, never overwritten.
      // Fills a BLANK date only: a date the manager typed survives every
      // later press, including a mis-click and its undo.
      if (r.paid && !r.paid_date) r.paid_date = _today();
      st.dirty = true;
      _render(gigId);
      api.commit(gigId);
    },
    /**
     * Who else played tonight. Offers the band list first -- a sub who
     * played in March is one click, with their handle already on file -- and
     * a blank line for somebody new, who joins the band list when the split
     * is saved.
     */
    addRow: async function (gigId) {
      var st = _state[gigId];
      if (!st) return;
      var onGig = {};
      st.rows.forEach(function (r) { if (r.member_id) onGig[r.member_id] = 1; });
      var spare = [];
      try {
        var res = await fetch('/api/artists/' + _artistId() + '/band-members',
                              { credentials: 'include' });
        if (res.ok) {
          var data = await res.json();
          spare = (data.members || []).filter(function (m) { return !onGig[m.id]; });
        }
      } catch (e) { /* the blank line below still works */ }

      if (!spare.length || typeof window.showStyledModal !== 'function') {
        api._blankRow(gigId);
        return;
      }
      var body = '<p style="margin:0 0 10px;font-size:0.85rem;">Someone from '
        + 'your band list:</p><div style="display:flex;flex-direction:column;gap:6px;">'
        + spare.map(function (m) {
            var where = m.payment_handle
              ? ' <span style="color:var(--text-muted);">' + _esc(m.payment_handle) + '</span>'
              : '';
            return '<div style="display:flex;align-items:center;gap:8px;">'
              + '<button onclick="bandSplits.pickMember(' + gigId + ',' + m.id + ')"'
              + ' class="btn ghost-outline" style="font-size:0.75rem;flex:1;text-align:left;">'
              + _esc(m.name) + where + '</button>'
              + '<button onclick="bandSplits.forgetMember(' + gigId + ',' + m.id + ')"'
              + ' data-tooltip="Take them off your band list for good."'
              + ' style="background:none;border:none;color:var(--text-muted);'
              + 'font-size:0.9rem;cursor:pointer;">×</button></div>';
          }).join('')
        + '</div>';
      window._bandSplitsPick = spare;
      window.showStyledModal('Add to this split', body,
        [{ text: 'Cancel', style: 'ghost' },
         { text: 'Someone new', style: 'primary',
           onClick: function () { api._blankRow(gigId); } }]);
    },
    _blankRow: function (gigId) {
      var st = _state[gigId];
      if (!st) return;
      st.rows.push({ member_id: null, name: '', payment_method: 'venmo',
                     payment_method_other: '', payment_handle: '',
                     percent: 0, amount_cents: 0, paid: false, paid_date: '' });
      st.dirty = true;
      _render(gigId);
    },
    pickMember: function (gigId, memberId) {
      var st = _state[gigId];
      var m = (window._bandSplitsPick || []).filter(function (x) {
        return Number(x.id) === Number(memberId);
      })[0];
      if (!st || !m) return;
      st.rows.push({ member_id: m.id, name: m.name,
                     payment_method: m.payment_method || 'venmo',
                     payment_method_other: m.payment_method_other || '',
                     payment_handle: m.payment_handle || '',
                     percent: 0, amount_cents: 0, paid: false, paid_date: '' });
      st.dirty = true;
      if (typeof window.closeAllModals === 'function') window.closeAllModals();
      _render(gigId);
      api.commit(gigId);
    },
    forgetMember: async function (gigId, memberId) {
      try {
        await fetch('/api/artists/' + _artistId() + '/band-members/' + memberId,
                    { method: 'DELETE', credentials: 'include' });
      } catch (e) { /* nothing to undo -- the list is re-read next time */ }
      if (typeof window.closeAllModals === 'function') window.closeAllModals();
      api.addRow(gigId);
    },
    removeRow: function (gigId, idx) {
      var st = _state[gigId];
      if (!st) return;
      st.rows.splice(idx, 1);
      st.dirty = true;
      _render(gigId);
      api.commit(gigId);
    },
    evenSplit: function (gigId) {
      var st = _state[gigId];
      if (!st || !st.rows.length) return;
      var pct = Math.round((100 / st.rows.length) * 10000) / 10000;
      st.rows.forEach(function (r) { r.percent = pct; });
      _recalcFromPercent(st);
      st.dirty = true;
      _render(gigId);
      api.commit(gigId);
    },
    save: async function (gigId, quiet) {
      var st = _state[gigId];
      var aid = _artistId();
      if (!st || !aid) return;
      _msg(gigId, 'Saving…');
      try {
        var res = await fetch('/api/artists/' + aid + '/gigs/' + gigId + '/splits', {
          method: 'PUT', credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ tips_cents: st.tips_cents || 0,
                                 rows: st.rows.map(function (r) {
            return {
              member_id: r.member_id, name: r.name,
              payment_method: r.payment_method,
              payment_method_other: r.payment_method_other,
              payment_handle: r.payment_handle,
              percent: r.percent, amount_cents: r.amount_cents,
              paid: r.paid ? 1 : 0, paid_date: r.paid_date || null
            };
          }) })
        });
        if (!res.ok) {
          var detail = 'Could not save.';
          try { var d = await res.json(); if (d && d.detail) detail = d.detail; } catch (e) {}
          throw new Error(detail);
        }
        await _load(gigId, false);
        // A quiet save keeps the focus where the person put it: they are
        // mid-edit, tabbing from field to field, and a redraw under their
        // hands is worse than a stale pixel.
        if (quiet) { _renderTotalsOnly(gigId); } else { _render(gigId); }
        _state[gigId].dirty = false;
        _syncRowState(gigId);
        var t = _totals(_state[gigId]);
        var ok = _addsUp(_state[gigId]);
        _msg(gigId, ok
          ? 'Saved' : 'Saved — still ' + _money(Math.abs(t.cents - _state[gigId].pay_cents))
            + (t.cents < _state[gigId].pay_cents ? ' left to allocate' : ' over'),
          ok ? '#10b981' : '#f59e0b');
      } catch (e) {
        _msg(gigId, e.message, '#ef4444');
      }
    }
  };

  function _renderTotalsOnly(gigId) {
    // Re-render everything except the inputs the person is typing into would
    // steal focus mid-keystroke, so only the figures that changed are
    // rewritten: the running total, and each line's derived field.
    var st = _state[gigId];
    var body = document.getElementById('splitsBody-' + gigId);
    if (!st || !body) return;
    var off = !_addsUp(st);
    var head = document.getElementById('splitsTotals-' + gigId);
    if (head) {
      head.textContent = _totalsLine(st);
      head.style.color = off ? '#f59e0b' : '#10b981';
    }
    var divide = document.getElementById('splitsDivide-' + gigId);
    if (divide) divide.textContent = _money(_divide(st));
    var rows = body.querySelectorAll('tr.gf-split-row');
    st.rows.forEach(function (r, i) {
      var tr = rows[i];
      if (!tr) return;
      var pctIn = tr.querySelector('td:nth-child(4) input');
      var amtIn = tr.querySelector('td:nth-child(5) input');
      if (pctIn && document.activeElement !== pctIn) {
        pctIn.value = Math.round(r.percent * 100) / 100;
      }
      if (amtIn && document.activeElement !== amtIn) {
        amtIn.value = ((r.amount_cents || 0) / 100).toFixed(2);
      }
    });
    _msg(gigId, 'Not saved yet', '#f59e0b');
  }

  // ── the two things the earnings table calls ──────────────────────────────

  /** Open or close the panel under one gig's row. */
  window.artistToggleSplits = async function (gigId) {
    var row = document.getElementById('splitsRow-' + gigId);
    if (!row) return;
    if (row.style.display !== 'none') { row.style.display = 'none'; return; }
    row.style.display = '';
    var body = document.getElementById('splitsBody-' + gigId);
    if (body) {
      body.innerHTML = '<p style="font-size:0.75rem;color:var(--text-muted);'
        + 'padding:8px 0;">Working out the splits…</p>';
    }
    try {
      // POST .../start lays out an even split the first time and returns
      // whatever is already saved every time after, so opening a gig twice
      // never rewrites a paid date somebody typed.
      await _load(gigId, true);
      _render(gigId);
    } catch (e) {
      if (body) {
        body.innerHTML = '<p style="font-size:0.75rem;color:#ef4444;padding:8px 0;">'
          + _esc(e.message) + '</p>';
      }
    }
  };

  /**
   * The status dropdown on a self-paid gig. Pending and Mark as Paid are
   * states; "Calculate Band Splits" is an action, so it opens the panel and
   * puts the dropdown back where it was.
   */
  window.artistEarnStatusPick = async function (sel, gigId) {
    var value = sel.value;
    var current = 'pending';
    (window._artistEarnData || []).forEach(function (t) {
      if (Number(t.gig_id) === Number(gigId)) current = t.tracked_status || 'pending';
    });
    if (value === 'splits') {
      sel.value = current;
      window.artistToggleSplits(gigId);
      return;
    }
    var aid = _artistId();
    if (!aid) return;
    sel.disabled = true;
    try {
      var res = await fetch('/api/artists/' + aid + '/gigs/' + gigId + '/payment-status', {
        method: 'PUT', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status: value })
      });
      if (!res.ok) {
        var detail = 'Could not save that status.';
        try { var d = await res.json(); if (d && d.detail) detail = d.detail; } catch (e) {}
        throw new Error(detail);
      }
      (window._artistEarnData || []).forEach(function (t) {
        if (Number(t.gig_id) === Number(gigId)) t.tracked_status = value;
      });
      // Re-render so the line under the dropdown agrees with it. The splits
      // panel is closed by that redraw, which is why it is only done here
      // and not on every keystroke inside the panel.
      if (typeof renderArtistEarningsTable === 'function') renderArtistEarningsTable();
    } catch (e) {
      sel.value = current;
      if (typeof window.showStyledModal === 'function') {
        window.showStyledModal('Not saved',
          '<p style="margin:0;line-height:1.6;">' + _esc(e.message) + '</p>',
          [{ text: 'OK', style: 'primary' }], { tone: 'warning' });
      }
    } finally {
      sel.disabled = false;
    }
  };

  window.bandSplits = api;
})();
