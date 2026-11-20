/* Phase 3 of venue-controlled booking: the venue's picking surface.
 *
 * 2026-11-20. The owner: *"he then needs to go through each date and
 * select which band for each night"*, and the requirement that governs
 * every line of this file: *"they shouldn't receive any confirmation
 * until Aztec says this schedule is final."*
 *
 * So the screen has exactly two kinds of control. Pick/Un-pick change
 * only a stored decision and say so on every row. **Finalize Calendar**
 * is the one button that sends, and it is the only one that asks for
 * confirmation -- naming the acts, the dates and the count, because a
 * venue pressing it is emailing real artists real offers.
 *
 * Its own module rather than more of `venue.create-gigs.js` (252 KB):
 * the same reason `gig-spec-overrides.js` and `gig-pay-ladder.js` are
 * their own files, and it means this surface can be driven in jsdom.
 *
 * Uses the `window.apiGetSafe` / `apiPostSafe` helpers, which read
 * FastAPI's `{"detail": ...}` body -- a raw `fetch` with
 * `throw new Error('Failed')` would discard exactly the messages this
 * feature spends its care writing (CLAUDE.md).
 */
(function () {
  'use strict';

  var state = {
    venueId: null,
    loaded: false,
    loading: false,
    avail: null,     // the availability feed, grouped by gig
    picks: null,     // what Finalize would send
    mode: null,
  };

  function _el(id) { return document.getElementById(id); }

  function _esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  /* A naive 'YYYY-MM-DD' is venue-local text and must NOT go through
   * `new Date(str)`, which reads it as UTC midnight and renders the
   * previous day for every viewer west of Greenwich. Split it. */
  function _fmtDate(ymd) {
    var p = String(ymd || '').split('-');
    if (p.length !== 3) return String(ymd || '');
    var d = new Date(+p[0], +p[1] - 1, +p[2]);
    return d.toLocaleDateString('en-US', {
      weekday: 'short', month: 'short', day: 'numeric', year: 'numeric'
    });
  }

  function _fmtTime(t) {
    if (!t) return '';
    var p = String(t).split(':');
    if (p.length < 2) return String(t);
    var h = parseInt(p[0], 10), m = p[1];
    var ap = h >= 12 ? 'PM' : 'AM';
    h = h % 12 || 12;
    return h + ':' + m + ' ' + ap;
  }

  /* An act's four axes, in the platform's display order:
   * Lineup -> Repertoire -> Styles (CLAUDE.md). `artist_type` leads
   * because it is the single-select one. */
  function _axes(a) {
    var bits = [];
    if (a.artist_type) bits.push(_esc(a.artist_type));
    if (a.band_formats) bits.push(_esc(a.band_formats));
    if (a.repertoire) bits.push(_esc(a.repertoire));
    if (a.styles) bits.push(_esc(a.styles));
    return bits.join(' &middot; ');
  }

  // ── loading ───────────────────────────────────────────────────────

  function _pickedIndex() {
    /* (gig_id, artist_id) -> the pick, so a row knows its own state
     * without a second request per row. */
    var ix = {};
    ((state.picks && state.picks.gigs) || []).forEach(function (g) {
      (g.picks || []).forEach(function (p) {
        ix[g.gig_id + ':' + p.artist_id] = p;
      });
    });
    return ix;
  }

  async function load() {
    if (!state.venueId || state.loading) return;
    state.loading = true;
    var host = _el('lineupBody');
    if (host && !state.loaded) {
      host.innerHTML = '<p style="color:var(--text-gray);font-size:0.85rem;">'
        + 'Loading&hellip;</p>';
    }
    try {
      var a = await window.apiGetSafe(
        '/api/venues/' + state.venueId + '/availability');
      var p = await window.apiGetSafe(
        '/api/venues/' + state.venueId + '/lineup/picks');
      state.avail = a || {gigs: []};
      state.picks = p || {gigs: []};
      state.mode = (a && a.mode) || null;
      state.loaded = true;
      render();
    } catch (e) {
      if (host) {
        host.innerHTML = '<p style="color:var(--danger,#f87171);'
          + 'font-size:0.85rem;">Could not load availability: '
          + _esc(e && e.message ? e.message : e) + '</p>';
      }
    } finally {
      state.loading = false;
    }
  }

  // ── rendering ─────────────────────────────────────────────────────

  function _emptyState() {
    /* Three different nothings, and telling them apart is the whole
     * value of this panel when it is empty. A venue seeing a blank
     * screen cannot tell whether nobody is free, whether it forgot to
     * publish, or whether the feature is off. */
    if (state.mode && state.mode !== 'venue_books') {
      return '<p style="color:var(--text-gray);font-size:0.85rem;">'
        + 'This venue currently takes bookings directly from artists. '
        + 'Turn on <strong>Book my own line-up</strong> under '
        + '<a href="?tab=emailcenter&venue_id=' + encodeURIComponent(state.venueId)
        + '">Settings &rarr; Preferences</a> and artists will mark '
        + 'themselves available here instead of booking.</p>';
    }
    return '<p style="color:var(--text-gray);font-size:0.85rem;">'
      + 'No one has marked themselves available yet. Artists can only '
      + 'do that for <strong>published</strong> dates &mdash; if your '
      + 'calendar is still in draft, publish the nights you want to '
      + 'fill and they will appear here.</p>';
  }

  function _finalizeBar() {
    var n = (state.picks && state.picks.pick_count) || 0;
    var drafts = (state.picks && state.picks.draft_gig_count) || 0;
    if (!n) {
      return '<div id="lineupFinalizeBar" style="margin:0 0 16px;'
        + 'padding:10px 12px;border:1px dashed var(--border,#334155);'
        + 'border-radius:8px;font-size:0.82rem;color:var(--text-gray);">'
        + 'Nothing picked yet. Choose an act for a night below &mdash; '
        + '<strong>nothing is sent until you press Finalize.</strong>'
        + '</div>';
    }
    var warn = '';
    if (drafts) {
      /* Said BEFORE the button rather than reported after it: a draft
       * is the one pick Finalize will refuse, and finding that out
       * afterwards is the failure this panel exists to avoid. */
      warn = '<p style="margin:6px 0 0;font-size:0.78rem;'
        + 'color:var(--warning,#fbbf24);">'
        + drafts + ' of these ' + (drafts === 1 ? 'nights is' : 'nights are')
        + ' still a draft and will be skipped &mdash; publish '
        + (drafts === 1 ? 'it' : 'them') + ' first.</p>';
    }
    return '<div id="lineupFinalizeBar" style="margin:0 0 16px;'
      + 'padding:12px 14px;border:1px solid var(--accent,#8b5cf6);'
      + 'border-radius:8px;background:rgba(139,92,246,0.08);">'
      + '<div style="display:flex;flex-wrap:wrap;gap:10px;'
      + 'align-items:center;justify-content:space-between;">'
      + '<div style="font-size:0.85rem;min-width:0;">'
      + '<strong>' + n + (n === 1 ? ' act picked' : ' acts picked')
      + '</strong> across ' + ((state.picks.gig_count || 0))
      + ((state.picks.gig_count === 1) ? ' night' : ' nights')
      + '. <span style="color:var(--text-gray);">Nothing has gone out '
      + 'yet.</span></div>'
      + '<button type="button" id="lineupFinalizeBtn" class="btn-primary" '
      + 'style="flex-shrink:0;">Finalize Calendar</button>'
      + '</div>' + warn + '</div>';
  }

  function _actRow(gig, a, picked) {
    var taken = a.already_on_this_gig;
    var label, cls, disabled = '';
    if (taken) {
      label = 'Already booked';
      cls = 'btn-secondary';
      disabled = ' disabled';
    } else if (picked) {
      label = 'Un-pick';
      cls = 'btn-secondary';
    } else {
      label = 'Pick';
      cls = 'btn-primary';
    }
    var badge = '';
    if (picked) {
      badge = '<span style="margin-left:8px;font-size:0.7rem;'
        + 'font-weight:700;letter-spacing:0.04em;'
        + 'color:var(--accent,#8b5cf6);">PICKED &mdash; NOT SENT</span>';
    } else if (a.is_preferred) {
      badge = '<span style="margin-left:8px;font-size:0.7rem;'
        + 'color:var(--text-gray);">your artist</span>';
    }
    return '<div class="lineup-act" data-gig="' + gig.gig_id + '" '
      + 'data-artist="' + a.artist_id + '" '
      + 'style="display:flex;gap:10px;align-items:center;'
      + 'justify-content:space-between;padding:8px 0;'
      + 'border-top:1px solid var(--border,#1f2937);">'
      + '<div style="min-width:0;">'
      + '<div style="font-size:0.86rem;font-weight:600;">'
      + _esc(a.artist_name) + badge + '</div>'
      + '<div style="font-size:0.75rem;color:var(--text-gray);">'
      + _axes(a)
      + (a.city ? ' &middot; ' + _esc(a.city)
                  + (a.state ? ', ' + _esc(a.state) : '') : '')
      + '</div></div>'
      + '<button type="button" class="' + cls + ' lineup-pick-btn" '
      + 'data-gig="' + gig.gig_id + '" data-artist="' + a.artist_id + '" '
      + 'data-action="' + (picked ? 'unpick' : 'pick') + '" '
      + 'style="flex-shrink:0;font-size:0.78rem;padding:5px 12px;"'
      + disabled + '>' + label + '</button>'
      + '</div>';
  }

  function _gigCard(gig, ix) {
    var picked = (gig.available || []).filter(function (a) {
      return ix[gig.gig_id + ':' + a.artist_id];
    }).length;
    var head = '<div style="display:flex;flex-wrap:wrap;gap:8px;'
      + 'align-items:baseline;justify-content:space-between;">'
      + '<div style="font-size:0.9rem;font-weight:700;">'
      + _esc(_fmtDate(gig.date))
      + (gig.start_time ? ' <span style="font-weight:500;'
          + 'color:var(--text-gray);">' + _esc(_fmtTime(gig.start_time))
          + '</span>' : '')
      + (gig.title ? ' <span style="font-weight:500;'
          + 'color:var(--text-gray);">&middot; ' + _esc(gig.title)
          + '</span>' : '')
      + '</div>'
      + '<div style="font-size:0.75rem;color:var(--text-gray);">'
      + (gig.available || []).length + ' available'
      + (picked ? ' &middot; ' + picked + ' picked' : '')
      + ' &middot; ' + (gig.open_slots || 0) + ' open '
      + ((gig.open_slots === 1) ? 'slot' : 'slots')
      + '</div></div>';
    var rows = (gig.available || []).map(function (a) {
      return _actRow(gig, a, !!ix[gig.gig_id + ':' + a.artist_id]);
    }).join('');
    return '<section class="content-card lineup-gig" '
      + 'data-gig="' + gig.gig_id + '" '
      + 'style="margin-bottom:12px;padding:12px 14px;">'
      + head + rows + '</section>';
  }

  function render() {
    var host = _el('lineupBody');
    if (!host) return;
    var gigs = (state.avail && state.avail.gigs) || [];
    if (!gigs.length) {
      host.innerHTML = _emptyState();
      return;
    }
    var ix = _pickedIndex();
    host.innerHTML = _finalizeBar()
      + gigs.map(function (g) { return _gigCard(g, ix); }).join('');
  }

  // ── acting ────────────────────────────────────────────────────────

  async function _pick(gigId, artistId, slotId) {
    var body = {gig_id: gigId, artist_id: artistId};
    if (slotId) body.slot_id = slotId;
    return window.apiPostSafe(
      '/api/venues/' + state.venueId + '/lineup/pick', body);
  }

  async function onPickClick(btn) {
    var gigId = parseInt(btn.dataset.gig, 10);
    var artistId = parseInt(btn.dataset.artist, 10);
    var action = btn.dataset.action;
    btn.disabled = true;
    var was = btn.textContent;
    btn.textContent = (action === 'pick') ? 'Picking…' : 'Removing…';
    try {
      if (action === 'unpick') {
        await window.apiPostSafe(
          '/api/venues/' + state.venueId + '/lineup/unpick',
          {gig_id: gigId, artist_id: artistId});
      } else {
        await _pick(gigId, artistId, null);
      }
      await load();
      return;
    } catch (e) {
      /* An ambiguous pick is not an error -- the server is asking which
       * slot, and it sent the candidates so the question can be asked
       * here rather than guessed. Guessing is the auto-booking the
       * owner declined. */
      var d = e && e.detail;
      if (d && d.slots && d.slots.length) {
        var chosen = await _askSlot(d);
        if (chosen) {
          try {
            await _pick(gigId, artistId, chosen);
            await load();
            return;
          } catch (e2) {
            alert(_msg(e2));
          }
        }
      } else {
        alert(_msg(e));
      }
    }
    btn.disabled = false;
    btn.textContent = was;
  }

  function _msg(e) {
    if (!e) return 'Something went wrong.';
    if (typeof e.detail === 'string') return e.detail;
    if (e.detail && e.detail.message) return e.detail.message;
    return e.message || String(e);
  }

  function _askSlot(d) {
    /* Deliberately a prompt rather than a modal, for now: this is the
     * multi-slot case and Phase 4 replaces the whole slot story
     * (slot-specific invites, and `slot_id` in the waitlist UNIQUE key
     * so one act can be invited to two slots). A modal built here
     * would be thrown away. */
    var lines = d.slots.map(function (s, i) {
      return (i + 1) + ') slot ' + s.slot_number + ' '
        + _fmtTime(s.start_time) + '–' + _fmtTime(s.end_time);
    }).join('\n');
    var ans = window.prompt(
      (d.message || 'Which slot?') + '\n\n' + lines + '\n\nEnter 1-'
      + d.slots.length + ':');
    var n = parseInt(ans, 10);
    if (!n || n < 1 || n > d.slots.length) return null;
    return d.slots[n - 1].slot_id;
  }

  function _confirmText() {
    /* Names the acts and the dates. A count alone ("send 12 offers?")
     * is not something a venue can check, and this is the single
     * irreversible action on the screen. */
    var gigs = (state.picks && state.picks.gigs) || [];
    var sendable = gigs.filter(function (g) { return !g.is_draft; });
    var drafts = gigs.length - sendable.length;
    var lines = sendable.map(function (g) {
      return '  ' + _fmtDate(g.date) + ' — '
        + (g.picks || []).map(function (p) { return p.artist_name; })
            .join(', ');
    });
    var n = sendable.reduce(function (t, g) {
      return t + ((g.picks || []).length);
    }, 0);
    if (!n) {
      return null;   // nothing sendable; the caller says why
    }
    return 'Send offers to ' + n + (n === 1 ? ' act' : ' acts')
      + ' across ' + sendable.length
      + (sendable.length === 1 ? ' night' : ' nights') + '?\n\n'
      + lines.join('\n') + '\n\n'
      + (drafts ? drafts + ' draft '
          + (drafts === 1 ? 'night is' : 'nights are')
          + ' skipped (publish first).\n\n' : '')
      + 'Each act gets an email they can accept or decline. '
      + 'This cannot be un-sent.';
  }

  async function onFinalize(btn) {
    var text = _confirmText();
    if (!text) {
      alert('Every picked night is still a draft. Publish them first and '
            + 'they can be finalized.');
      return;
    }
    if (!window.confirm(text)) return;
    btn.disabled = true;
    btn.textContent = 'Sending…';
    try {
      var rep = await window.apiPostSafe(
        '/api/venues/' + state.venueId + '/lineup/finalize', {});
      await load();
      _report(rep);
    } catch (e) {
      alert(_msg(e));
      btn.disabled = false;
      btn.textContent = 'Finalize Calendar';
    }
  }

  function _report(rep) {
    /* The skipped list is the important half. A Finalize that sends
     * nine of twelve and says "done" is this feature's worst failure,
     * so the count is always stated and every skip names its reason. */
    if (!rep) return;
    var out = [];
    out.push(rep.sent_count + (rep.sent_count === 1 ? ' offer sent.'
                                                    : ' offers sent.'));
    (rep.skipped || []).forEach(function (s) {
      out.push('Skipped ' + s.artist_name + ' on ' + _fmtDate(s.date)
               + ' — ' + s.reason + '.');
    });
    (rep.errors || []).forEach(function (s) {
      out.push('Failed for ' + s.artist_name + ' on ' + _fmtDate(s.date)
               + '. Try Finalize again.');
    });
    var host = _el('lineupBody');
    if (!host) { alert(out.join('\n')); return; }
    var box = document.createElement('div');
    box.id = 'lineupReport';
    var bad = (rep.skipped_count || 0) + (rep.error_count || 0);
    box.style.cssText = 'margin:0 0 16px;padding:12px 14px;'
      + 'border-radius:8px;font-size:0.82rem;line-height:1.6;border:1px '
      + 'solid ' + (bad ? 'var(--warning,#fbbf24)'
                        : 'var(--success,#34d399)') + ';';
    box.innerHTML = out.map(_esc).join('<br>');
    host.insertBefore(box, host.firstChild);
  }

  // ── wiring ────────────────────────────────────────────────────────

  function _onClick(ev) {
    var t = ev.target;
    if (!t || !t.closest) return;
    var pickBtn = t.closest('.lineup-pick-btn');
    if (pickBtn && !pickBtn.disabled) {
      ev.preventDefault();
      onPickClick(pickBtn);
      return;
    }
    if (t.closest('#lineupFinalizeBtn')) {
      ev.preventDefault();
      onFinalize(t.closest('#lineupFinalizeBtn'));
    }
  }

  function init(venueId) {
    state.venueId = venueId
      || window.venueId
      || new URLSearchParams(window.location.search).get('venue_id');
    if (!state.venueId) return;
    var host = _el('lineup-tab');
    if (host && !host._gfLineupWired) {
      host.addEventListener('click', _onClick);
      host._gfLineupWired = true;
    }
  }

  window.gfLineup = {
    init: init,
    load: load,
    render: render,
    _state: state,
    // Exposed for the jsdom suite, which drives the real functions
    // rather than a copy of them.
    _fmtDate: _fmtDate,
    _confirmText: _confirmText,
    _emptyState: _emptyState,
    _finalizeBar: _finalizeBar,
    _actRow: _actRow,
  };
})();
