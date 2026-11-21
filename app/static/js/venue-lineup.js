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
    /* 2026-11-21, the owner: *"line up tab, lets dress this up more.
     * separate the gigs better, hide the list of artists, add the arrow,
     * show 20 artists when opened, same as modal...make this really easy
     * to read and usable for venue user"*
     *
     * Collapsed by default, because the job on this screen is to go night
     * by night and the venue's own words about it were *"not sure how this
     * is gonna work with 50 gigs"*. Fifty nights of twenty names each is a
     * thousand rows; fifty closed headers is a list.
     *
     * Both maps are keyed by gig id and survive `load()`, which re-runs
     * after every Pick. Resetting them there would close the night the
     * venue was working on at the moment it acted on it -- the same
     * mistake the modal's roster paging avoids for the same reason. */
    expanded: {},    // gig_id -> true
    shown: {},       // gig_id -> how many acts are rendered
  };

  /* Same two numbers as the gig modal's roster, deliberately: the owner
   * asked for "same as modal", and a venue that learns the gesture on one
   * screen should not have to relearn it on the other. */
  var FIRST = 20;
  var MORE = 10;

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
    /* 2026-11-21: all three of these are multi-selects stored with bare
       commas ("Solo,Duo,Trio"). `gfCsvText` is the one speller
       (`gig-lineup-text.js`), loaded on this page; the fallback keeps the
       raw value rather than dropping the row, because a tight list still
       reads where a missing one does not. */
    var csv = function (v) {
      return window.gfCsvText ? window.gfCsvText(v) : String(v || '').trim();
    };
    var bits = [];
    if (a.artist_type) bits.push(_esc(a.artist_type));
    if (a.band_formats) bits.push(_esc(csv(a.band_formats)));
    if (a.repertoire) bits.push(_esc(csv(a.repertoire)));
    if (a.styles) bits.push(_esc(csv(a.styles)));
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
    /* A bordered card per act rather than a shared top rule, matching the
       gig modal's roster (2026-11-21). A picked one is tinted so the
       venue's own choice is findable in a list of twenty. */
    var tint = picked
      ? 'border:1px solid rgba(34,197,94,0.38);background:rgba(34,197,94,0.07);'
      : 'border:1px solid var(--border,#1f2937);background:rgba(255,255,255,0.02);';
    return '<div class="lineup-act" data-gig="' + gig.gig_id + '" '
      + 'data-artist="' + a.artist_id + '" '
      + 'style="display:flex;gap:10px;align-items:center;'
      + 'justify-content:space-between;padding:8px 10px;margin-bottom:6px;'
      + 'border-radius:8px;' + tint + '">'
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
    var all = gig.available || [];
    var pickedActs = all.filter(function (a) {
      return ix[gig.gig_id + ':' + a.artist_id];
    });
    var open = state.expanded[gig.gig_id] === true;
    var shown = Math.min(state.shown[gig.gig_id] || FIRST, all.length);
    var rest = all.length - shown;

    /* The night's own accent. Green once something is picked, so a venue
       scanning a month sees which nights it has decided WITHOUT opening
       any of them -- the whole point of collapsing. Amber for a draft,
       because that is the one pick Finalize will refuse. */
    var edge = gig.is_draft ? 'var(--warning,#fbbf24)'
             : (pickedActs.length ? 'rgba(34,197,94,0.8)'
                                  : 'var(--border,#334155)');

    /* Picked names in the HEADER, not only inside the body. Hiding the
       list must not hide the decision: without this a venue would have to
       open all fifty nights to find the three it had already filled. */
    var chips = pickedActs.map(function (a) {
      return '<span style="display:inline-block;margin:2px 4px 0 0;'
        + 'padding:1px 8px;border-radius:10px;font-size:0.7rem;'
        + 'font-weight:700;background:rgba(34,197,94,0.14);'
        + 'border:1px solid rgba(34,197,94,0.4);color:#4ade80;">'
        + '\u2713 ' + _esc(a.artist_name) + '</span>';
    }).join('');

    var counts = all.length + ' available'
      + (pickedActs.length ? ' &middot; ' + pickedActs.length + ' picked' : '')
      + ' &middot; ' + (gig.open_slots || 0) + ' open '
      + ((gig.open_slots === 1) ? 'slot' : 'slots');

    /* The whole header is the control, not a 10px arrow. Nothing in it is
       a link, so there is no click to fight -- unlike the Show All Gigs
       rows, where the venue and artist cells are anchors. */
    var head = '<button type="button" class="lineup-gig-toggle" '
      + 'data-gig="' + gig.gig_id + '" '
      + 'aria-expanded="' + (open ? 'true' : 'false') + '" '
      + 'style="display:flex;width:100%;gap:10px;align-items:flex-start;'
      + 'justify-content:space-between;background:transparent;border:0;'
      + 'padding:0;cursor:pointer;text-align:left;color:inherit;'
      + 'font:inherit;">'
      + '<div style="min-width:0;display:flex;gap:9px;align-items:flex-start;">'
      + '<span aria-hidden="true" style="flex-shrink:0;font-size:0.8rem;'
      + 'line-height:1.5;color:var(--text-gray,#94a3b8);">'
      + (open ? '\u25be' : '\u25b8') + '</span>'
      + '<div style="min-width:0;">'
      + '<div style="font-size:0.9rem;font-weight:700;">'
      + _esc(_fmtDate(gig.date))
      + (gig.start_time ? ' <span style="font-weight:500;'
          + 'color:var(--text-gray);">' + _esc(_fmtTime(gig.start_time))
          + '</span>' : '')
      + (gig.title ? ' <span style="font-weight:500;'
          + 'color:var(--text-gray);">&middot; ' + _esc(gig.title)
          + '</span>' : '')
      + (gig.is_draft ? ' <span style="font-weight:700;font-size:0.68rem;'
          + 'letter-spacing:0.05em;color:var(--warning,#fbbf24);">DRAFT</span>'
          : '')
      + '</div>'
      + '<div style="font-size:0.75rem;color:var(--text-gray);">'
      + counts + '</div>'
      + (chips ? '<div style="margin-top:3px;">' + chips + '</div>' : '')
      + '</div></div>'
      + '<span style="flex-shrink:0;font-size:0.72rem;'
      + 'color:var(--text-gray,#94a3b8);white-space:nowrap;">'
      + (open ? 'Hide' : (all.length === 1 ? 'Show act' : 'Show acts'))
      + '</span>'
      + '</button>';

    var body = '';
    if (open) {
      body = '<div class="lineup-gig-body" style="margin-top:10px;'
        + 'padding-top:10px;border-top:1px solid var(--border,#1f2937);">'
        + all.slice(0, shown).map(function (a) {
            return _actRow(gig, a, !!ix[gig.gig_id + ':' + a.artist_id]);
          }).join('');
      if (rest > 0) {
        body += '<button type="button" class="lineup-more-btn" '
          + 'data-gig="' + gig.gig_id + '" '
          + 'style="width:100%;margin-top:2px;padding:6px 12px;'
          + 'font-size:0.76rem;font-weight:600;background:transparent;'
          + 'border:1px solid var(--border,#334155);border-radius:7px;'
          + 'color:var(--text-gray,#94a3b8);cursor:pointer;">'
          + 'Show ' + Math.min(MORE, rest) + ' more ('
          + rest + ' not shown)</button>';
      }
      body += '</div>';
    }

    return '<section class="content-card lineup-gig" '
      + 'data-gig="' + gig.gig_id + '" '
      + 'style="margin-bottom:10px;padding:12px 14px;'
      + 'border-left:3px solid ' + edge + ';">'
      + head + body + '</section>';
  }

  function toggleGig(gigId) {
    var k = parseInt(gigId, 10);
    if (!k) return;
    if (state.expanded[k]) delete state.expanded[k];
    else state.expanded[k] = true;
    render();
  }

  function showMore(gigId) {
    var k = parseInt(gigId, 10);
    if (!k) return;
    var gig = ((state.avail && state.avail.gigs) || []).filter(function (g) {
      return g.gig_id === k;
    })[0];
    var total = ((gig || {}).available || []).length;
    var now = state.shown[k] || FIRST;
    if (now >= total) return;
    state.shown[k] = Math.min(now + MORE, total);
    render();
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
    /* One line naming the gesture. A screen of closed rows is only
       readable if it is obvious they open, and the arrow alone is 10px. */
    var hint = '<p style="margin:0 0 8px;font-size:0.75rem;'
      + 'color:var(--text-gray,#94a3b8);">'
      + gigs.length + (gigs.length === 1 ? ' night has' : ' nights have')
      + ' acts available. Click a night to see who, and pick one.</p>';
    host.innerHTML = _finalizeBar() + hint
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
    /* Before the header check: the Pick buttons live INSIDE the body of an
       expanded card, and `closest` on a header toggle would also match a
       click on a button inside it if the order were reversed. */
    var more = t.closest('.lineup-more-btn');
    if (more) {
      ev.preventDefault();
      showMore(more.dataset.gig);
      return;
    }
    var toggle = t.closest('.lineup-gig-toggle');
    if (toggle) {
      ev.preventDefault();
      toggleGig(toggle.dataset.gig);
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
    _gigCard: _gigCard,
    toggleGig: toggleGig,
    showMore: showMore,
    FIRST: FIRST,
    MORE: MORE,
  };
})();
