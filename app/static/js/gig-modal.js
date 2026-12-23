/**
 * gig-modal.js — Unified gig modal renderer
 * 
 * Used by both artist-book-gigs.html and venue-create-gigs.html.
 * 
 * Usage:
 *   const data = await fetchModalData(gigId, 'artist', artistId);
 *   await renderGigModal(data, { onBook, onCancelSlot, onCancelGig, onCountersign,
 *                                 onMessage, onJoinWaitlist, onLeaveWaitlist });
 */

/* ── Helpers ──────────────────────────────────────────────────────────────── */
function _esc(s) {
  if (s == null) return '';
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}

function _slotIcon(artistType) {
  return {'Live Band':'🎸','DJ':'🎧','Comedian':'🎤','Trivia Host':'🧠'}[artistType] || '🎵';
}

function _fmtDate(dateStr) {
  if (!dateStr) return '';
  const [y, m, d] = dateStr.split('-').map(Number);
  return new Date(y, m-1, d).toLocaleDateString('en-US',
    {weekday:'long', year:'numeric', month:'long', day:'numeric'});
}

function _hoursUntilExpiry(expiresAt) {
  if (!expiresAt) return null;
  const d = new Date(expiresAt.endsWith('Z') ? expiresAt : expiresAt + 'Z');
  return Math.max(0, Math.round((d - Date.now()) / 3600000));
}

function _expiryText(expiresAt) {
  const h = _hoursUntilExpiry(expiresAt);
  if (h === null) return '';
  if (h === 0) return ' (expires soon!)';
  if (h < 1) return ' (expires in under an hour!)';
  return ` (expires in ~${h} hour${h !== 1 ? 's' : ''})`;
}

/* ── Fetch modal data from backend ───────────────────────────────────────── */
async function fetchModalData(gigId, viewerType, viewerId) {
  const res = await fetch(
    `/api/gigs/${gigId}/modal-data?viewer_type=${viewerType}&viewer_id=${viewerId}`,
    { credentials: 'include' }
  );
  if (!res.ok) throw new Error(`Modal data fetch failed: ${res.status}`);
  return res.json();
}

/* ── Main renderer ────────────────────────────────────────────────────────── */
/* "No price set yet". `window.GF_PAY_TBD` (api-globals.js) is the shared
   definition; the literal is the fallback for the one page that renders this
   modal without that file loaded. */
function _tbd() {
  return (typeof window !== 'undefined' && window.GF_PAY_TBD) || 'TBD';
}

function _money2(cents) {
  /* Two decimals, always. `formatPaySummary` renders every other pay figure
     in this modal as "$200.00", and a ladder reading "$200" beside a pill
     reading "$200.00" looks like two different kinds of number.

     Thousands separated, 2026-11-20, for the same reason and from the same
     ask ("so it look nice always"): `formatPaySummary` has always used
     `toLocaleString`, so this was the one pay figure in the modal that
     printed "$10000.00" where every other one printed "$10,000.00". */
  // NULL is "no price set yet", 0 is a night agreed free (2026-11-20).
  // `Number(cents || 0)` collapsed the two, so an unpriced rung printed
  // "$0.00" in the Lineup row beside rungs that had real figures.
  if (cents === null || cents === undefined || cents === '') return _tbd();
  var n = Number(cents);
  if (isNaN(n)) return _tbd();
  return '$' + (n / 100).toLocaleString('en-US', {
    minimumFractionDigits: 2, maximumFractionDigits: 2
  });
}

/* The rungs that apply to ONE slot, for ONE viewer.
   A slot's own `band_formats` narrows the gig's ladder (a 3-slot night can
   run a solo opener and a full-band headliner off one ladder), and an
   artist's `pay_choices` narrows it again to what they can actually play.
   Case-insensitive on both sides: `band_formats` is free-ish text and the
   ladder's keys are canonical. */
function _ladderRungsFor(slot, data, isVenue) {
  /* The SLOT's own rungs where it has them (2026-11-16): a two-band night
     is one gig with two different fees, and until the slot could carry its
     own ladder both bands read the opener's. A slot that does not price
     itself has no `pay_ladder` and the gig's list still applies. */
  var ladder = (slot && Array.isArray(slot.pay_ladder))
    ? slot.pay_ladder
    : ((data && data.pay_ladder) || []);
  if (!Array.isArray(ladder) || !ladder.length) return [];
  var norm = function (v) { return String(v || '').trim().toLowerCase(); };
  var fmts = String((slot && slot.band_formats) || data.band_formats || '')
    .split(',').map(norm).filter(Boolean);
  var mine = (!isVenue && Array.isArray(data.pay_choices))
    ? data.pay_choices.map(norm) : null;
  return ladder.filter(function (r) {
    if (fmts.length && fmts.indexOf(norm(r.lineup)) === -1) return false;
    if (mine && mine.indexOf(norm(r.lineup)) === -1) return false;
    return true;
  });
}

/* What an UNBOOKED slot pays, which on a laddered gig is a range.
   The venue's single published figure stops being a fact the moment a gig
   prices by lineup: a gig open to all four lineups does not have a pay
   until an artist picks one at booking. Printing one number anyway is
   exactly the "$200 reads as a solo rate" problem this feature exists to
   fix. Returns '' when there is no ladder, so a flat gig is untouched. */
function _ladderPayStr(slot, data, isVenue) {
  // The WHOLE range this slot can settle at, not just the rungs this viewer
  // can play. 2026-11-17, the owner: *"the pay shows $10.00, it should show
  // the range $5.00-$10.00, so the artist isn't confused on next screen on i
  // thought this was a $10 gig, why am I only getting $5."* It reverses the
  // 2026-11-16 narrowing, which showed a single-lineup act its own figure:
  // that figure matched what they would be paid, but it disagreed with the
  // Lineup row right above it, which now prints every rung in green -- and
  // one pill saying $10.00 over a list reading $5 to $10 is the confusion,
  // whichever number is "right". `isVenue: true` is passed deliberately: it
  // is the flag that skips the per-viewer filter, while the slot's own
  // accepted lineups still apply, because a slot that only takes a full band
  // really can only pay that rung.
  var rungs = _ladderRungsFor(slot, data, true);
  if (!rungs.length) return '';
  // One unpriced rung makes the whole range untrue, the same rule
  // `gig_pay.range_text` applies server-side: a range is a claim about what
  // this slot could settle at, and "$0.00 - $500.00" claims a solo act
  // plays for nothing when nobody has said what a solo act gets.
  if (rungs.some(function (r) {
    return r.pay_cents === null || r.pay_cents === undefined ||
           isNaN(Number(r.pay_cents));
  })) return _tbd();
  var cents = rungs.map(function (r) { return Number(r.pay_cents); });
  var lo = Math.min.apply(null, cents);
  var hi = Math.max.apply(null, cents);
  return lo === hi ? _money2(lo) : _money2(lo) + ' – ' + _money2(hi);
}

function _payLadderHtml(data, isVenue) {
  /* Per-lineup pay (2026-11-15). A gig open to Solo/Duo/Trio/Full Band at a
     single figure was the thing that made full bands walk: $200 reads as a
     solo rate whoever is looking at it.

     Each price sits DIRECTLY UNDER its own lineup, in the same green and
     the same two-decimal format as every other pay figure in this modal.
     Two earlier cuts failed the same way: a name and a figure side by side
     ("Solo $200 · Duo $200 · ...") is one long line, it has to wrap in a
     1fr column, and once it wraps you can no longer tell which figure
     belongs to which lineup. Stacked, every column is self-labelling and
     the row wraps BY column instead of mid-pair.

     An artist's own lineups keep the money green and the rest drop to
     --text-muted, the same emphasis the modal uses everywhere else.
     `pay_ladder` is absent on a flat gig, so this renders nothing and the
     single pay figure shows exactly as before. */
  var ladder = data && data.pay_ladder;
  if (!Array.isArray(ladder) || !ladder.length) return '';

  /* 2026-11-15: once the lineup is settled, show only that. The venue:
     "after booked, everywhere this gig is mentioned should not show all 4
     lineups, it should only show what the artist booked."

     `gfGigLineups` holds the rule: an artist sees their OWN slot's booked
     lineup; anyone looking at a gig with no open slots left sees what was
     booked; and while a slot is still open the full ladder is still a true
     description of what is on offer, so it stays. Falling back to the whole
     ladder when the helper is missing keeps this additive. */
  if (window.gfGigLineups) {
    var _settled = window.gfGigLineups(data, {
      mine: (data.viewer_type === 'artist') ? (data.viewer_id || true) : null
    });
    var _keep = (_settled || []).map(function (l) {
      return String(l).trim().toLowerCase();
    });
    if (_keep.length) {
      var _filtered = ladder.filter(function (r) {
        return _keep.indexOf(String(r.lineup).trim().toLowerCase()) !== -1;
      });
      if (_filtered.length) ladder = _filtered;
    }
  }
  var mine = Array.isArray(data.pay_choices) ? data.pay_choices : null;
  var cols = ladder.map(function (r) {
    var canTake = isVenue || !mine || mine.indexOf(r.lineup) !== -1;
    var title = canTake ? '' : ' title="Not on your profile"';
    // The money is green on every rung the artist CAN take -- it is the
    // venue's fee either way (2026-11-17: *"Make all the dollar amounts
    // green, that's fine"*). A lineup they cannot take is greyed outright,
    // name AND figure: *"'Greyed'...is showing as white now... Actually grey
    // them out! Solo/Duo/Trio and the pay... so the user clearly sees they
    // are not an option."* Explicit greys, because the `--text-muted` token
    // this modal asked for eleven times is defined in none of its
    // stylesheets -- which is why the "greyed" lineups were white.
    var nameColor = canTake ? 'var(--text-muted, #8794a8)' : '#4b5563';
    var payColor = canTake ? '#22c55e' : '#4b5563';
    /* One width for every column, and it does not depend on the figure
       (2026-11-20). The owner: "fix the spacing so they never change even
       if the pay below expands. force the spacing to absorb five digits
       with comma."

       `min-width:62px` was the old answer and it only half worked: a column
       holding "$10,000.00" grew past it, so one expensive rung re-spaced the
       whole row and the lineups above no longer lined up with anything.
       The width now comes off the PAY span in `ch` of its own font --
       10ch holds "$10,000.00" (ten glyphs, two of them a narrow comma and
       period) with slack. Putting it there rather than on the column means
       the figure defines the pitch and the names fall in line, which is the
       right way round: "Full Band" at 0.72rem is the shorter of the two. */
    return '<div' + title + ' style="display:flex;flex-direction:column;' +
      'gap:1px;flex:0 0 auto;">' +
      '<span style="color:' + nameColor + ';font-size:0.72rem;' +
      'letter-spacing:0.03em;white-space:nowrap;">' + _esc(r.lineup) +
      '</span><span style="white-space:nowrap;min-width:10ch;' +
      'font-weight:700;color:' +
      payColor + ';">' + _money2(r.pay_cents) + '</span></div>';
  });
  var note = '';
  if (!isVenue && mine && mine.length && mine.length < ladder.length) {
    // *"make this text italics and darker grey color and in parenthesis"*,
    // and the same grey as the lineups it describes, so the sentence and its
    // subject read as one thing.
    note = '<div style="color:#4b5563;font-size:0.74rem;font-style:italic;' +
      'margin-top:4px;">' +
      '(Greyed lineups are not on your profile. You pick yours when you book.)' +
      '</div>';
  }
  // Labelled "Lineup:", not "Pay by lineup:" -- the venue's objection was
  // that this read as "an entire new section". It is not one: it is the row
  // the modal already had, now carrying each lineup's fee under its name.
  return '<div style="font-weight:600;color:var(--text-primary);">Lineup:</div>' +
         '<div><div style="display:flex;flex-wrap:wrap;gap:6px 20px;">' +
         cols.join('') + '</div>' + note + '</div>';
}

async function renderGigModal(data, callbacks = {}) {
  const {
    onBook, onCancelSlot, onCancelGig, onCountersign, onUploadContract,
    onMessage, onJoinWaitlist, onLeaveWaitlist, onRequestPreferred,
    onClose, onRate, onUploadVenueContractPdf,
  } = callbacks;

  // Register callbacks globally so slot-row inline onclick handlers can reach them
  // without fragile .toString() serialization
  window._gmCbs = {
    message:      onMessage      || null,
    joinWaitlist:  onJoinWaitlist  || null,
    leaveWaitlist: onLeaveWaitlist || null,
    requestPref:   onRequestPreferred || null,
    rate:          onRate          || null,
    countersign:   onCountersign   || null,
  };

  // Register close function globally so inline onclick handlers can call it without toString()
  window._gmClose = () => onClose ? onClose() : document.getElementById('modalOverlay')?.classList.add('hidden');
  const close = window._gmClose;

  let html = '';
  let actionsHtml = '';

  const isPast       = data.is_past;
  const isInProgress = data.is_in_progress;
  const vType        = data.viewer_type;  // 'artist' | 'venue'
  const gigState     = data.gig_state;

  /* ── Header: date, time, venue, location ──────────────────────────────── */
  // For multi-slot: if artist has a slot, show that slot's time. Otherwise omit time row.
  let displayStart = data.start_time_fmt;
  let displayEnd   = data.end_time_fmt;
  let titleExtra   = '';

  if (vType === 'artist') {
    const mySlot = (data.slots || []).find(s => s.is_my_slot);
    if (mySlot) {
      displayStart = mySlot.start_time_fmt;
      displayEnd   = mySlot.end_time_fmt;
    } else if ((data.slots || []).length > 1) {
      // Truly multi-slot with no artist slot found — omit the umbrella
      // time; each slot row below shows its own time. (Was gated on the
      // deprecated is_multi_slot flag pre-Jul-2026 unification.)
      displayStart = '';
      displayEnd   = '';
    }
  } else {
    // Venue viewer: omit combined time — each slot row shows its own time
    displayStart = '';
    displayEnd   = '';
  }

  html += `<div style="display:grid;grid-template-columns:auto 1fr;gap:8px 16px;font-size:0.95rem;line-height:1.6;margin-bottom:16px;">`;
  html += `<div style="font-weight:600;color:var(--text-primary);">Date:</div>
           <div style="color:var(--text-primary);">${_fmtDate(data.date)}</div>`;

  // FIX (May 21 2026): for VENUE viewers, the modal now matches the
  // Past Event Details shape — just Date + Event at the top. The venue
  // owns the venue, so Venue / Location / Artist Type / Lineup / Styles /
  // Notes are either redundant (venue knows) or per-slot data shown in
  // the slot rows below. Artists still see the full header since they
  // need the where/what context.
  const _isMultiSlotHdr = Array.isArray(data.slots) && data.slots.length > 1;
  const _isVenueView    = vType === 'venue';
  const _hasLadder      = Array.isArray(data.pay_ladder) && data.pay_ladder.length > 0;

  if (_isVenueView) {
    if (displayStart) {
      html += `<div style="font-weight:600;color:var(--text-primary);">Time:</div>
               <div style="color:var(--text-primary);">${displayStart} – ${displayEnd}</div>`;
    }
    if (data.title) {
      html += `<div style="font-weight:600;color:var(--text-primary);">Event:</div>
               <div style="color:var(--text-primary);">${_esc(data.title)}</div>`;
    }
    // The gig's rate ladder. Deliberately in the venue header even though
    // pay is otherwise per-slot: the ladder is a property of the gig, and it
    // is the number the venue is actually deciding about.
    html += _payLadderHtml(data, true);
  } else {
    // Artist view — keep the full header (they need where/what).
    if (displayStart) {
      html += `<div style="font-weight:600;color:var(--text-primary);">Time:</div>
               <div style="color:var(--text-primary);">${displayStart} – ${displayEnd}</div>`;
    }
    html += `<div style="font-weight:600;color:var(--text-primary);">Venue:</div>
             <div style="color:var(--text-primary);">
               <a href="/app/venue-profile.html?venue_id=${data.venue_id}" target="_blank"
                  style="color:var(--accent-cyan,#06b6d4);text-decoration:none;"
                  onmouseover="this.style.textDecoration='underline'"
                  onmouseout="this.style.textDecoration='none'">${_esc(data.venue_name)}</a><span class="vgd-link-slot" data-vgd-vid="${parseInt(data.venue_id,10)||0}" data-vgd-name="${_esc(data.venue_name||'')}" data-vgd-gid="${parseInt(data.id,10)||0}"></span>
             </div>`;
    if (data.address_line_1 || data.city) {
      html += `<div style="font-weight:600;color:var(--text-primary);">Location:</div>
               <div style="color:var(--text-primary);">
                 ${data.address_line_1 ? _esc(data.address_line_1) + '<br>' : ''}
                 ${data.address_line_2 ? _esc(data.address_line_2) + '<br>' : ''}
                 ${_esc(data.city || '')}${data.state ? ', ' + _esc(data.state) : ''}
               </div>`;
    }
    // For MULTI-SLOT gigs, skip the gig-level Artist Type / Lineup / Styles
    // rows — each slot can have its own values, and they're rendered per
    // slot below.
    if (data.artist_type && !_isMultiSlotHdr) {
      html += `<div style="font-weight:600;color:var(--text-primary);">Artist Type:</div>
               <div style="color:var(--text-primary);">${_esc(data.artist_type)}</div>`;
      if (_hasLadder) {
        // Where the gig prices per lineup, the priced ladder REPLACES the
        // bare list: naming the lineups without their fees is what sent a
        // full band away from a $200 headline in the first place.
        html += _payLadderHtml(data, false);
      } else if (data.artist_type === 'Live Band' && data.band_formats) {
        html += `<div style="font-weight:600;color:var(--text-primary);">Lineup:</div>
                 <div style="color:var(--text-primary);">${_esc(window.gfCsvText ? window.gfCsvText(data.band_formats) : data.band_formats)}</div>`;
      }
      if (data.artist_type === 'Live Band' && data.styles) {
        html += `<div style="font-weight:600;color:var(--text-primary);">Styles:</div>
                 <div style="color:var(--text-primary);">${_esc(window.gfCsvText ? window.gfCsvText(data.styles) : data.styles)}</div>`;
      }
    }
    // The ladder shows on EVERY open of a laddered gig, both gig shapes.
    // A multi-slot gig skips the gig-level Artist Type / Lineup / Styles
    // rows above because its slots can differ -- but the ladder is a
    // property of the gig, and it is the figure the artist is deciding on.
    // Leaving it out there meant the side of the market this feature exists
    // for never saw it on a real gig: every gig in production is multi-slot.
    if (_isMultiSlotHdr && _hasLadder) html += _payLadderHtml(data, false);
    if (data.notes) {
      html += `<div style="font-weight:600;color:var(--text-primary);">Notes:</div>
               <div style="color:var(--text-primary);">${_esc(data.notes)}</div>`;
    }
  }

  /* Who pays the artist — the last row of the header, on BOTH sides.
   *
   * 2026-11-13, the owner: "on artist and venue pages, do the gig details
   * specify who is paying the artist?... add a line 'Who Pays Gig Fee?',
   * then a line of text saying either of the two options". The label says
   * "the artist" rather than "gig fee", at their choice: in this codebase
   * "gig fee" has meant both the platform fee and the artist's pay, and
   * that ambiguity is what printed "a GigsFill service fee of 100%" on
   * every venue's Payments tab for months.
   *
   * The sentence comes from the server (services/billing_mode.disclosure)
   * so this surface, the emails and the contract cannot word it three
   * ways — and so the tense is right: the arrangement in force when the
   * gig ENDS governs it, meaning an upcoming gig says what will happen
   * and a finished one says what did. */
  if (data.pays && (data.pays.artist || data.pays.venue)) {
    const _p = data.pays;
    const _say = _isVenueView ? _p.venue : _p.artist;
    const _warn = _p.mode !== 'full_service';
    html += `<div style="font-weight:600;color:var(--text-primary);">${_esc(_p.label)}:</div>
             <div style="color:${_warn ? '#fbbf24' : 'var(--text-primary)'};">${_esc(_say)}</div>`;
  }

  /* ── Public performance licensing ──────────────────────────────────────
   * 2026-12-23. This venue takes part of its ASCAP/BMI license fees out of
   * artist pay, so the act has to be told BEFORE it books -- a deduction
   * discovered on the payout is the one shape of this feature that would be
   * indefensible. Beside "who pays the artist" rather than down in the slot
   * rows, because it is the same kind of fact: a standing arrangement of
   * this venue's that changes what the figures above mean.
   *
   * `gfProFeeNote` owns both sentences. The venue sees what it is
   * recovering, the act what is coming off; a present `pro_fee` with no
   * per-slot figure (a TBD night, a door deal) still says so, naming the
   * share instead of a net -- which is the honest version of the same
   * disclosure and the one a silent branch would have dropped. */
  if (data.pro_fee) {
    const _pn = window.gfProFeeNote
      ? window.gfProFeeNote(data.pro_fee, data.slots || [], _isVenueView)
      : null;
    if (_pn) {
      html += `<div style="font-weight:600;color:var(--text-primary);">${_esc(_pn.label)}:</div>
               <div style="color:#fbbf24;cursor:help;border-bottom:1px dotted rgba(251,191,36,0.45);display:inline-block;" title="${_esc(_pn.hover)}">${_esc(_pn.line)} &#9432;</div>`;
    }
  }
  html += `</div>`;

  /* ── Gig-level banners ────────────────────────────────────────────────── */

  // BANNED
  let _hasActiveOffer = false;
  if (vType === 'artist' && data.is_banned) {
    html += _banner('red', '🚫 Booking Not Permitted',
      `You are not permitted to book gigs at ${_esc(data.venue_name)}.`);
    actionsHtml = _closeBtn(close);
    return _commit(html, actionsHtml);
  }

  // 2026-08-21: Free Trial venue banner. Rendered for BOTH artist +
  // venue viewers on any non-past gig so both parties know before an
  // action fires that GigsFill won't process payment. Placed above the
  // preferred-status gates so an artist requesting preferred at a
  // free-trial venue still sees the trial context. Skipped on past /
  // in-progress gigs since it's history at that point (post-facto is
  // covered by the "🎟 Free Trial" pill in the Payments dashboards).
  // `is_free_trial` means a FREE TRIAL now. It used to be set for self-pay
  // venues as well — both set `payments_suspended` — so a self-pay gig
  // carried a banner reading "🎟 Free Trial Venue". Self-pay is covered by
  // the "Who pays the artist" row above instead.
  //
  // 2026-11-17: the VENUE's copy only. The owner: *"we need to remove the
  // banner that says 'Free Trial Venue', this info is not for anyone to know
  // but me and the venue. we already tell the artist that Venue Demo pays
  // you directly."* Which is true and is the whole of what an artist needs:
  // the "Who pays the artist" row above says "<venue> pays you directly —
  // GigsFill is not processing this payment" (services/billing_mode.
  // disclosure), amber because the mode is not full service, and the artist
  // calendar card carries a "Venue pays you direct" pill for the same
  // reason. What is removed is only the commercial arrangement between
  // GigsFill and that venue, which is nobody else's business. The venue
  // keeps its own banner -- it is their card that will not be charged.
  if (data.is_free_trial && _isVenueView && !isPast && !isInProgress) {
    html += _banner('yellow', '🎟 Free Trial Venue',
      `You're on GigsFill Free Trial. If an artist books this gig, your card will not be charged &mdash; please arrange payment directly with them.`);
  }

  // PAST GIG
  if (isPast) {
    html += _slotsSection(data, vType, {isPast: true, isInProgress: false, close, callbacks});
    const myBookedSlot = (data.slots || []).find(s => s.is_my_slot && s.status === 'booked');
    if (myBookedSlot && vType === 'artist') {
      const msgBtn = (onMessage && data.can_message !== false) ? `<button class="_gig-btn _gig-btn-cyan" onclick="window._gmCbs&&window._gmCbs.message&&window._gmCbs.message(${parseInt(data.id,10)||0},${(window.jsAttr||JSON.stringify)(data.venue_name)},${parseInt(data.viewer_id,10)||0})">Message Venue</button>` : '';
      const rateBtn = `<button class="_gig-btn _gig-btn-cyan _rate-venue-btn"
        data-gig-id="${data.id}" data-venue-id="${data.venue_id}"
        data-venue-name="${_esc(data.venue_name)}" data-artist-id="${data.viewer_id}">⭐ Rate Venue</button>`;
      actionsHtml = `<div class="_gig-btn-row">${msgBtn}${rateBtn}${_closeBtn(close)}</div>`;
    } else {
      actionsHtml = `<div class="_gig-btn-row" style="justify-content:flex-end;">${_closeBtn(close)}</div>`;
    }
    return _commit(html, actionsHtml);
  }

  // IN PROGRESS
  if (isInProgress) {
    html += _slotsSection(data, vType, {isPast: false, isInProgress: true, close, callbacks});
    const mySlot = (data.slots||[]).find(s=>s.is_my_slot);
    if (mySlot && vType === 'artist') {
      const msgBtn = (onMessage && data.can_message !== false) ? `<button class="_gig-btn _gig-btn-cyan" onclick="window._gmCbs&&window._gmCbs.message&&window._gmCbs.message(${parseInt(data.id,10)||0},${(window.jsAttr||JSON.stringify)(data.venue_name)},${parseInt(data.viewer_id,10)||0})">Message Venue</button>` : '';
      actionsHtml = `<div class="_gig-btn-row">${msgBtn}${_closeBtn(close)}</div>`;
    } else {
      actionsHtml = `<div class="_gig-btn-row" style="justify-content:flex-end;">${_closeBtn(close)}</div>`;
    }
    return _commit(html, actionsHtml);
  }

  /* ── Artist: preferred/access banner ─────────────────────────────────── */
  if (vType === 'artist') {
    const pref = data.preferred_status;
    const isBlastOpen = data.is_blast_open || data.frequency_exempt;

    /* ── A venue that books its own line-up gates NONE of this ──────────
     *
     * 2026-11-21, the owner: *"get rid of the book this gig now language
     * when it doesn't make sense."*
     *
     * The three branches below are the booking gates, and each of them
     * `return`s -- so at a hand-booking venue a non-preferred act opened a
     * date it CAN answer and was told "You need Preferred Artist status at
     * X to book gigs here", with no button, above a modal that stopped
     * rendering. Both halves were wrong. The copy describes a mechanism
     * that does not exist there, and the early return took away the one
     * action that does. NOTE, 2026-12-03: when this was written
     * `declare_availability` checked the gig's state and the venue's
     * suspension and nothing else, and that is no longer true --
     * 2026-11-23 added `block_if_not_roster`, so an act outside the
     * venue's approved list is refused. The three banners below kept
     * promising availability for ten days because the dates were hidden
     * from exactly those acts. `availability_block` is the server's
     * answer and the banners read it; the frequency limit is still not a
     * gate here (`finalize` has none).
     *
     * So: state the relationship, then fall through to the slots and the
     * date-wide "I'm Available" footer. Informational, not a gate.
     * `isBlastOpen` is not consulted -- it governs whether an act may book
     * without preferred status, and nobody books here. */
    if (data.venue_books) {
      /* `availability_block` is the DOOR's answer, not a second rule read
       * off `pref` (2026-12-03). Every sentence below used to promise
       * *"you can tell them you're available"*, which was true when the
       * three arms were written on 11-21 and stopped being true on
       * 11-23, when `block_if_not_roster` went on
       * `declare_availability`. Nothing noticed, because
       * `roster_only_sql` then hid these dates from exactly the acts the
       * door would refuse -- so the only reader of the false sentence
       * was an act whose approval had been revoked while it held a live
       * availability row.
       *
       * Dropping that hiding makes the refused act the COMMON reader, so
       * the promise has to come off, and it comes off by asking the
       * server rather than by re-deriving it here: `roster_block_reason`
       * is one sentence shared with the gate. Absent (an older payload)
       * it reads undefined and the copy degrades to what it has always
       * said -- which is right, because an older server is an older
       * `roster_only_sql`, and that act could not have opened this
       * modal. */
      const _blocked = !!data.availability_block;
      if (pref === null) {
        html += _banner('purple', '🎵 Not On Their Short List Yet',
          `${_esc(data.venue_name)} books its own line-up — nobody claims a date
           here, the venue picks who plays it. ` + (_blocked
            ? `They pick from their own list of artists, so ask them to add you
               as a preferred artist and you can start telling them which nights
               you can play.`
            : `You tell them the nights you can play and they choose. Preferred
               status doesn't change that; it puts you on their short list and
               lifts the limit on how often they can pick you.`));
      } else if (pref === 'pending') {
        html += _banner('yellow', '⏳ Preferred Status Pending',
          `Your request is awaiting a response. ` + (_blocked
            ? `Once ${_esc(data.venue_name)} adds you, you can tell them which
               of their nights you can play — they pick the line-up from their
               own list.`
            : `You can tell them you're available for this date either way —
               ${_esc(data.venue_name)} picks the line-up.`));
      } else if (pref === 'revoked' || pref === 'denied') {
        html += _banner('red',
          `⛔ Preferred Status ${pref === 'revoked' ? 'Revoked' : 'Denied'}`,
          `${pref === 'revoked'
              ? `${_esc(data.venue_name)} has revoked your preferred status.`
              : 'This venue denied your preferred artist request.'}
           ` + (_blocked
            ? `Their calendar stays visible to you, but they pick their line-up
               from their own list, so there is nothing to add here for now.`
            : `You can still tell them you're available for their dates — they
               book their own line-up.`));
      }

    } else if (pref === null && !isBlastOpen) {
      // Not preferred and not a blast — only show request button, no slots
      html += _banner('purple', '🎵 Preferred Status Required',
        `You need Preferred Artist status at ${_esc(data.venue_name)} to book gigs here.`);
      const reqId = `reqPref_${data.id}`;
      const reqClick = onRequestPreferred ? `onclick="window._gmCbs&&window._gmCbs.requestPref&&window._gmCbs.requestPref(${data.venue_id}, '${reqId}')"` : '';
      actionsHtml = `<div class="_gig-btn-row">
        <button id="${reqId}" class="_gig-btn _gig-btn-cyan" ${reqClick}>Ask Venue for Preferred Status</button>
        ${_closeBtn(close)}
      </div>`;
      return _commit(html, actionsHtml);

    } else if (pref === 'pending' && !isBlastOpen) {
      html += _banner('yellow', '⏳ Preferred Status Pending',
        'Your request is awaiting venue response. You can book once approved.');
      actionsHtml = `<div class="_gig-btn-row" style="justify-content:flex-end;">${_closeBtn(close)}</div>`;
      return _commit(html, actionsHtml);

    } else if ((pref === 'revoked' || pref === 'denied') && !isBlastOpen) {
      const label = pref === 'revoked' ? 'Revoked' : 'Denied';
      const msg   = pref === 'revoked'
        ? `${_esc(data.venue_name)} has revoked your preferred status.`
        : 'This venue denied your preferred artist request.';
      html += _banner('red', `⛔ Preferred Status ${label}`, msg);
      actionsHtml = `<div class="_gig-btn-row" style="justify-content:flex-end;">${_closeBtn(close)}</div>`;
      return _commit(html, actionsHtml);
    }

    // 2026-08-15: mirror the "Preferred Status Required" banner for the
    // opposite case — the artist ISN'T preferred at this venue, but the
    // gig is open-blasted (or the venue marked this specific gig freq-
    // exempt), so the "Required" branch above was skipped and the Book
    // button appears with no explanation of why. Without this banner
    // artists were confused: "Am I preferred here? Why can I book?"
    // Skipped when the Frequency Rule Lifted banner below already covers
    // the same reason (freq_waiver.reason === 'blast' says essentially
    // the same thing to an artist with prior history at this venue).
    if (pref === null && isBlastOpen
        && (!data.freq_waiver || data.freq_waiver.reason !== 'blast')) {
      const _openTitle = '🎉 Open to All Artists';
      /* A hand-booking venue can still press its own blast when it bulk-
       * creates dates, so this banner is reachable there -- but "you don't
       * need Preferred Artist status to book it" names the wrong act.
       * Nobody books; the venue picks. (2026-11-21) */
      /* A hand-booking venue's blast does NOT lift the roster gate:
       * `block_if_not_roster` asks only the mode and the approved list,
       * so "you don't need Preferred Artist status" would be the same
       * false promise as the three banners above. */
      const _openMsg = (data.venue_books && data.availability_block)
        ? `${_esc(data.venue_name)} has opened this date up — but they pick their line-up from their own list of artists, so ask them to add you as a preferred artist first.`
        : data.venue_books
        ? `${_esc(data.venue_name)} has opened this date to all nearby artists — you don't need Preferred Artist status to tell them you can play it.`
        : data.frequency_exempt
        ? `${_esc(data.venue_name)} marked this gig frequency-exempt — you don't need Preferred Artist status to book it.`
        : `${_esc(data.venue_name)} has opened this gig to all nearby artists — you don't need Preferred Artist status to book it.`;
      html += _banner('green', _openTitle, _openMsg);
    }

    // W-9 banner (2026-11-16). Shown only when this venue requires a
    // current W-9 AND this artist hasn't got one — i.e. only when there is
    // something to do. An artist whose W-9 already satisfies the venue
    // needs no notice, and a venue with no requirement must not be made to
    // look like it has one. Rendered before the approval banners because
    // the W-9 is the harder stop: the booking 403s without it, whereas
    // "requires approval" still lets the booking through as pending.
    // data.w9_info comes from routes/tax.py:w9_gate_state via gig_modal.py,
    // the same helper /booking-precheck reads.
    if (vType === 'artist' && !isPast && !isInProgress
        && data.w9_info && data.w9_info.blocked) {
      const _w9Stale = data.w9_info.tax_year
        ? `Your most recent W-9 is from <strong>${_esc(String(data.w9_info.tax_year))}</strong> and needs recertifying.`
        : `You don't have a W-9 on file yet.`;
      html += _banner('yellow', '📋 W-9 Required Before Booking',
        `<strong>${_esc(data.venue_name)}</strong> requires an up-to-date W-9 on file so they can issue your 1099 at year end. ` +
        `${_w9Stale} File it on your <strong>Legal/Taxes</strong> tab — once a year, and not every venue asks for one.`);
    }

    // Approval / same-day banners.
    // 2026-09-16: split into two distinct banners now that the venue's
    // approval gate applies to any non-preferred booking (not just
    // same-day). Preferred artists still auto-book, so they never see the
    // approval banner. `data.is_same_day` is purely informational — the
    // approval requirement now uses `data.will_require_venue_approval`.
    // Skipped for the artist's own booked slot (they've already booked,
    // no new context needed).
    /* `data.venue_books` skips the two booking banners below (2026-11-21).
     * "Booking Requires Venue Approval" and "Same-Day Booking -- Book now
     * if you can perform on this short notice" both describe a booking
     * this artist cannot make: `block_direct_booking` refuses all three
     * doors at a hand-booking venue. Venue approval is not a step there
     * because picking IS the venue's approval, and a same-day nudge to
     * book is an instruction that 409s. Suppressed rather than reworded:
     * neither sentence has a true counterpart in this mode. */
    if (!isPast && !isInProgress && !data.venue_books) {
      const _mySlot = (data.slots || []).find(s => s && s.is_my_slot);
      const _isPreferred = pref === 'approved';
      if (!_mySlot) {
        if (data.will_require_venue_approval && !_isPreferred) {
          if (data.is_same_day) {
            html += _banner('yellow', '🕐 Same-Day Booking Requires Approval',
              `This gig is <strong>today</strong>. <strong>${_esc(data.venue_name)}</strong> requires venue approval for bookings by non-preferred artists — if you book, your slot will be marked <em>pending venue approval</em> and you'll be notified once the venue accepts or declines.`);
          } else {
            html += _banner('yellow', '⏳ Booking Requires Venue Approval',
              `<strong>${_esc(data.venue_name)}</strong> requires venue approval for bookings by non-preferred artists — if you book, your slot will be marked <em>pending venue approval</em> and you'll be notified once the venue accepts or declines.`);
          }
        } else if (data.is_same_day) {
          html += _banner('yellow', '🕐 Same-Day Booking',
            `Heads up — this gig is <strong>today</strong>. Book now if you can perform on this short notice.`);
        }
      }
    }

    // Freq-waiver banner (Jun 2026): render BEFORE the Hold-feature
    // panel so artists with an active hold offer (or queued / declined
    // state) still see the "Frequency Rule Lifted" notice. The same
    // banner block lower in this file is unreachable when a hold panel
    // takes the early-return path.
    /* Frequency limits govern artist self-booking, and `venue_lineup.
     * finalize` has no frequency gate -- the venue may pick whoever it
     * likes, as often as it likes. So at a hand-booking venue there is no
     * rule to lift and "You can book this one" is doubly untrue.
     * (2026-11-21) */
    if (vType === 'artist' && data.freq_waiver && !data.venue_books) {
      const fw = data.freq_waiver;
      // daysBetween = current_gig_date - last_gig_date. Positive means
      // current gig is AFTER last gig → last gig was BEFORE this one.
      const dir = (fw.daysBetween > 0) ? 'before' : 'after';
      // Jul 2026: rewrote the "window" branch to be unambiguous. The prior
      // copy said "inside the venue's open-window for last-minute bookings"
      // which conflated (a) how far apart the two gigs are with (b) how
      // close today is to the gig date. Venues + artists were misreading it
      // as "1 week gap between gigs" when the actual math is "today is
      // inside the 1-week-before-gig-date reminder window".
      let _waiverNote;
      if (fw.reason === 'exempt') {
        _waiverNote = 'the venue marked this specific gig frequency-exempt';
      } else if (fw.reason === 'blast') {
        _waiverNote = 'this gig is currently open-blasted to all artists in the area';
      } else {
        // reason === 'window' — cite the specific window + days-until so
        // the artist sees exactly which policy the venue set is now active.
        const dU = fw.daysUntilGig;
        let _windowLabel;
        if (fw.activeWindow === 'open_gig_36h') {
          _windowLabel = "the venue's 36-hour last-minute reminder is active";
        } else if (fw.activeWindow === 'open_gig_1w') {
          _windowLabel = "the venue's 1-week reminder is active";
        } else {
          _windowLabel = "the venue's reminder window is active";
        }
        const _dUphrase = (dU != null)
          ? `the gig is ${dU} day${dU !== 1 ? 's' : ''} away, so `
          : '';
        _waiverNote = `${_dUphrase}${_windowLabel} — the venue has chosen to lift frequency limits during this window so any Preferred Artist can fill the slot`;
      }
      html += _banner('yellow', 'Frequency Rule Lifted',
        `Your last gig here was ${fw.absDaysBetween} day${fw.absDaysBetween!==1?'s':''} ${dir} this one (venue normally requires ${fw.daysRequired} days between bookings), but ${_waiverNote}. You can book this one.`);
    }

    // ── Hold-feature panel (Jun 2026) ────────────────────────────────
    // For held gigs, render the appropriate state inline in the modal
    // so the calendar bubble click experience mirrors the Pending
    // Offers banner at the top of the page. Short-circuits the legacy
    // waitlist UI for held gigs.
    if (data.hold_info && data.hold_info.is_held) {
      const hi = data.hold_info;
      // Series-hold safety net: if for some reason a series-hold gig
      // modal was rendered here (e.g. opened from a path that didn't
      // intercept), surface a clear CTA to open the bundled picker
      // instead of the per-gig book/decline UI. The PRIMARY redirect
      // happens in artist.book-gigs.js openGigModal before this code
      // runs — this is a fallback for the inline modal-data path.
      if (hi.my_state === 'current_offer' && hi.is_series && hi.series_offer_token) {
        html += `<div style="margin-bottom:14px;background:rgba(124,107,255,0.10);border:1px solid rgba(124,107,255,0.40);border-radius:10px;padding:14px 18px;">
          <div style="font-size:0.85rem;font-weight:700;color:#a78bfa;text-transform:uppercase;letter-spacing:0.05em;margin-bottom:8px;">📅 Series Offer</div>
          <p style="margin:0 0 12px 0;font-size:0.86rem;color:var(--text);">This date is part of a recurring series offered to you. Pick this and other dates together — frequency rules apply automatically as you select.</p>
          <button type="button" onclick="window.openSeriesHoldModal && window.openSeriesHoldModal('${hi.series_offer_token}')"
            class="_gig-btn _gig-btn-violet">Pick Your Dates →</button>
        </div>`;
        actionsHtml = `<div class="_gig-btn-row" style="justify-content:flex-end;">${_closeBtn(close)}</div>`;
        return _commit(html, actionsHtml);
      }
      if (hi.my_state === 'current_offer') {
        // Same vocabulary as the Pending Offers banner: time-left,
        // per-slot Book/Decline. Click flows through to the same
        // /hold/respond endpoints via window.loadHoldOffersBanner
        // (re-fetches + scrolls to top after action).
        const hrs = hi.hours_remaining;
        let timeLeft = '';
        if (hrs != null) {
          const totalMins = Math.round(hrs * 60);
          if (totalMins <= 0) timeLeft = 'expiring now';
          else if (totalMins < 60) timeLeft = `${totalMins} ${totalMins===1?'minute':'minutes'} left to book`;
          else if (hrs < 24) { const h = Math.round(hrs); timeLeft = `${h} ${h===1?'hour':'hours'} left to book`; }
          else { const d = Math.round(hrs/24); timeLeft = `${d} ${d===1?'day':'days'} left to book`; }
        }
        const _typeIcon = t => ({'Live Band':'🎸','DJ':'🎧','Comedian':'🎤','Trivia Host':'❓'}[t] || '🎵');
        // Pay string respects door-deal terms so the artist sees the
        // CURRENT slot config when the venue swaps a slot to door
        // mid-cycle. '$10 + 50% door' instead of just '$10'.
        /* PAY HAS THREE STATES and `Number(null) || 0` collapses two of
           them. 2026-12-01, the owner, on gig 783's Pending Offer panel:
           *"The pay says $0, but it should be TBD."* `gigs.pay` and
           `gig_slots.pay` were both NULL on that night -- NULL is "not
           stated yet", 0 is a night both sides agreed is free, and
           anything else is a figure.

           This is the SAME bug the Pending Offers banner had, reported
           in nearly the same words on 2026-11-20 (*"pay everywhere just
           says tbd instead of dollar amt. this is an understanding
           between venue and artists"*) -- and this copy was missed by
           that fix. The two surfaces describe ONE offer, so they give one
           answer: `window.gfPayText` for the flat case, and a door branch
           copied from `hold-offers-banner.js` verbatim.

           The fallback arm is load-bearing: `api-globals.js` is not on
           every page that can open this modal, and a `typeof` guard whose
           fallback was the old `|| 0` would leave the fix silently inert
           against a stale cached copy -- the `gfToday()` trap. */
        const _pay1 = (v) => (
          typeof window.gfPayText === 'function'
            ? window.gfPayText(v)
            : (v === null || v === undefined || v === '' || isNaN(Number(v))
               ? (window.GF_PAY_TBD || 'TBD')
               : '$' + Number(v).toLocaleString(
                   'en-US', { minimumFractionDigits: 2,
                              maximumFractionDigits: 2 })));
        const _payStr = (s) => {
          if (s && typeof s === 'object') {
            // Backend's /api/gigs/{id}/modal-data.hold_info.my_matching_slots
            // already applies the per-artist pay override per the
            // unified rule (flat → always; door → only when slot.apply_override=1).
            // For door slots opted-in, s.pay = effective guarantee; for
            // door slots NOT opted-in, s.pay still reflects the published
            // guarantee value. Either way, s.pay is the right dollar amount.
            if (s.deal_type === 'door') {
              // A door deal with no guarantee really is $0 plus a share,
              // so this branch keeps `|| 0` ON PURPOSE: the absent value
              // here is a stated term, not an unanswered question.
              const gua = Number(s.pay) || 0;
              const guaFmt = gua % 1 === 0 ? `$${Math.round(gua)}`
                                           : `$${gua.toFixed(2)}`;
              return `${guaFmt} + ${parseInt(s.door_pct, 10) || 0}% door`;
            }
            return _pay1(s.pay);
          }
          // Backward compat: scalar pay
          return _pay1(s);
        };
        const slots = hi.my_matching_slots || [];
        let slotsHtml = '';
        /* The venue picked a slot for this act and it cannot be taken --
           filled by somebody else, re-typed, or gone with a night the
           venue rewrote. Every row below is then un-bookable, and without
           this the panel is a list of slots with no explanation of why
           none of them has a button. The three sentences are
           `gfOfferedSlot`'s, shared with the Pending Offers banner and
           mirroring the server's own set: this div used to say "no longer
           open" for all three, which is false for the one that matters
           most -- a re-timed night, where the date is still the act's and
           the slot was never taken (2026-11-27). */
        const _goneWhy = hi.picked_slot_unavailable;
        const _goneSentence = (window.gfOfferedSlot && _goneWhy)
          ? window.gfOfferedSlot.message(_goneWhy) : '';
        const _pickedGoneNote = _goneSentence
          ? '<div style="font-size:0.8rem;color:#fca5a5;margin-bottom:8px;">'
            + _esc(_goneSentence) + '</div>'
          : '';
        if (slots.length === 0) {
          slotsHtml = _pickedGoneNote
            || '<div style="font-size:0.82rem;color:var(--text-gray);font-style:italic;">No slots match your artist type.</div>';
        } else {
          // Vertical layout: each slot on its own row with fixed-width
          // columns so icon / slot-label / time / pay / buttons line
          // up across rows. tabular-nums + min-width on the time column
          // (sized to '12:00 PM – 12:00 PM') keeps the pay column
          // aligned even when one slot is '1:00 PM' and another is
          // '12:00 PM'.
          // Vertical layout with generous column widths. Time column
          // uses 18ch so 'XX:XX PM – XX:XX PM' (max 18 chars) fits
          // without bleeding into the pay column. Pay is centered
          // between time and buttons via flex distribution + auto
          // margin on both sides.
          // Render EVERY open slot. Slots the viewing artist can fill
          // (bookable_by_me=true) get the existing purple Book + red
          // Decline buttons. Slots the artist can't fill (e.g. a DJ
          // slot offered to a Live Band artist) are dimmed to 50%,
          // get a dark slate background instead of purple, and show
          // a "<Type> only" hint in place of the buttons. This way
          // the artist sees the full shape of the gig instead of
          // wondering why "the 3rd slot disappeared."
          slotsHtml = '<div style="display:flex;flex-direction:column;gap:6px;">'
            + slots.map(s => {
              const slotLabel = slots.length > 1 ? `Slot ${s.slot_number}` : '';
              const bookable = s.bookable_by_me !== false;  // default true for backwards-compat
              const containerBg = bookable
                ? 'background:rgba(124,107,255,0.10);border:1px solid rgba(124,107,255,0.35);'
                : 'background:rgba(0,0,0,0.30);border:1px solid rgba(148,163,184,0.18);';
              const opacity = bookable ? '1' : '0.45';
              const textColor = bookable ? 'var(--text)' : '#94a3b8';
              const payColor = bookable ? '#22c55e' : '#94a3b8';
              const actionsHtml = bookable
                ? `<button type="button" data-token="${hi.offer_token}" data-slot="${s.id}"
                      data-gig="${data.id || ''}" data-vid="${data.venue_id || ''}" data-aid="${data.viewer_id || ''}"
                      data-venue="${(data.venue_name||'').replace(/"/g,'&quot;')}" data-date="${data.date||''}"
                      data-slot-num="${s.slot_number}" data-time="${s.time}" data-pay="${_payStr(s)}"
                      onclick="window.gmHoldBook && window.gmHoldBook(this)"
                      title="Book this slot now."
                      class="_gig-btn _gig-btn-sm _gig-btn-violet"
                      style="min-width:72px;">Book</button>
                    <button type="button" data-token="${hi.offer_token}"
                      onclick="window.gmHoldDecline && window.gmHoldDecline(this)"
                      title="Decline if you are unable to perform on this day."
                      class="_gig-btn _gig-btn-sm _gig-btn-danger"
                      style="min-width:78px;">Decline</button>`
                : (function () {
                    const _chipStyle = 'padding:4px 12px;font-size:0.72rem;color:#94a3b8;background:rgba(148,163,184,0.10);border:1px solid rgba(148,163,184,0.25);border-radius:4px;font-weight:600;white-space:nowrap;min-width:152px;text-align:center;';
                    /* 2026-11-25d. A row can now be un-bookable for a
                       second reason: the venue picked ANOTHER slot for
                       this act. Before, every un-bookable row fell through
                       to the type chip -- which on a two-Live-Band night
                       would have read "Live Band only" to a Live Band,
                       the one sentence that cannot be true. The reason
                       comes from the server, which is the only thing that
                       knows which slot was picked. */
                    if (s.not_bookable_reason === 'not_offered') {
                      const _p = (slots.find(x => x.id === hi.picked_slot_id) || {}).slot_number;
                      return `<span title="The venue picked ${_p ? 'Slot ' + _p : 'another slot'} for you${
                        slots.length > 1 ? ', so that is the only one you can take here' : ''}." style="${_chipStyle}">Not your slot</span>`;
                    }
                    // 2026-09-17: same "Type not set" fallback as the
                    // wrong_type chip below, in case the venue never
                    // filled in slot.artist_type at gig create/edit.
                    const _t = (s.artist_type || '').trim();
                    return _t
                      ? `<span title="This slot is for ${_esc(_t)}, so it isn't bookable by you." style="${_chipStyle}">${_esc(_t)} only</span>`
                      : `<span title="This slot has no artist type set. Contact the venue to update it before booking." style="${_chipStyle}">Type not set</span>`;
                  })();
              return `<div style="display:flex;align-items:center;gap:14px;${containerBg}border-radius:8px;padding:8px 14px;opacity:${opacity};">
                <span style="display:inline-block;width:18px;text-align:center;flex:0 0 18px;font-size:0.95rem;">${_typeIcon(s.artist_type)}</span>
                ${slotLabel ? `<span style="display:inline-block;width:60px;flex:0 0 60px;font-size:0.84rem;color:${textColor};font-weight:600;white-space:nowrap;">${slotLabel}</span>` : ''}
                <span style="display:inline-block;width:18ch;flex:0 0 18ch;font-size:0.84rem;color:${textColor};white-space:nowrap;font-variant-numeric:tabular-nums;">${s.time}</span>
                <span style="display:inline-block;flex:1;text-align:center;font-size:0.86rem;color:${payColor};font-weight:700;font-variant-numeric:tabular-nums;white-space:nowrap;">${_payStr(s)}</span>
                <span style="display:inline-flex;gap:6px;flex:0 0 auto;">${actionsHtml}</span>
              </div>`;
            }).join('') + '</div>';
          slotsHtml = _pickedGoneNote + slotsHtml;
        }
        html += `<div style="margin-bottom:14px;background:rgba(245,158,11,0.08);border:1.5px solid rgba(245,158,11,0.5);border-radius:10px;padding:12px 16px;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:10px;flex-wrap:wrap;">
            <span style="font-size:0.85rem;font-weight:700;color:#fcd34d;text-transform:uppercase;letter-spacing:0.05em;">🔒 Pending Offer</span>
            ${timeLeft ? `<span style="color:${hrs < 6 ? '#ef4444' : '#fcd34d'};font-weight:600;font-size:0.8rem;">${timeLeft}</span>` : ''}
          </div>
          <div>${slotsHtml}</div>
        </div>`;
        actionsHtml = `<div class="_gig-btn-row" style="justify-content:flex-end;">${_closeBtn(close)}</div>`;
        return _commit(html, actionsHtml);
      }
      if (hi.my_state === 'queued') {
        // Generic message — don't reveal queue position (might feel
        // discouraging if they're #5 on a list). Per user request.
        html += `<div style="margin-bottom:14px;background:rgba(139,92,246,0.10);border:1px solid rgba(139,92,246,0.4);border-radius:10px;padding:14px 18px;">
          <div style="font-size:0.85rem;font-weight:700;color:#a78bfa;text-transform:uppercase;letter-spacing:0.05em;margin-bottom:6px;">🔒 Hold in Progress</div>
          <p style="margin:0;font-size:0.86rem;line-height:1.5;color:var(--text);">
            This gig is currently in the process of being booked.
          </p>
        </div>`;
        actionsHtml = `<div class="_gig-btn-row" style="justify-content:flex-end;">${_closeBtn(close)}</div>`;
        return _commit(html, actionsHtml);
      }
      if (hi.my_state === 'declined') {
        html += `<div style="margin-bottom:14px;background:rgba(148,163,184,0.10);border:1px solid rgba(148,163,184,0.3);border-radius:10px;padding:14px 18px;">
          <p style="margin:0;font-size:0.86rem;color:var(--text);">You previously declined this offer. The venue has been notified.</p>
        </div>`;
        actionsHtml = `<div class="_gig-btn-row" style="justify-content:flex-end;">${_closeBtn(close)}</div>`;
        return _commit(html, actionsHtml);
      }
      // my_state === 'accepted' or null → fall through to normal flow
    }

    /* "You responded you can play" — 2026-11-21, the owner: *"the Gig
     * Details modal should show a banner 'You responded you can play' or
     * whatever... and, the I'm Available button is greyed out. right?"*
     * Yes. Said here as well as on the greyed button because the button
     * sits in the footer and the state of the night is what the body of
     * this modal is for.
     *
     * Careful about what it promises. At a `venue_books` venue the act has
     * answered a question; it has not been given a slot, and the venue may
     * never pick them. `picked` (the venue has chosen them but not yet
     * confirmed the line-up) deliberately reads the SAME as not-picked:
     * Phase 1's rule is *"they shouldn't receive any confirmation until
     * Aztec says this schedule is final"*, and a banner saying "you're in
     * the line-up" before `finalize` would be exactly that confirmation,
     * delivered by the UI instead of an email. */
    if (data.venue_books && (data.availability_status || {}).declared) {
      html += _banner('green', '\u2713 You responded you can play',
        `This venue can see that you're available for this date. They choose
         the line-up — nothing is booked, and no contract exists, until they
         confirm it. You'll hear from us then.`);
    }

    /* THE OTHER ANSWER, which had no banner at all until 2026-12-04.
     *
     * The owner, having just watched the striped bubble work: *"clicking
     * the December 5 gig bubble, which shows the dashed striped gig
     * bubble, which is good. It doesn't show that I marked it as
     * unavailable so we're not quite there yet."*
     *
     * `_availabilityBtn`'s own comment asserted this banner existed --
     * *"the state you are in is said in words by the banner in the body
     * and by the row note in the bulk list"* -- and that was true of the
     * YES and false of the NO for two days. The footer's rule is **only
     * the answer NOT given** (2026-12-02, so the five buttons fit), which
     * means a declined night shows a lone *"I'm Available"*: the act sees
     * the same single green button as somebody who has answered nothing,
     * and the one thing that tells the two apart is a sentence that was
     * never written. A comment claiming a fix exists is worse than no
     * fix, because it stops the next reader looking.
     *
     * NOT gated on `venue_books`, unlike the yes above. The decline has
     * been writable from the venue-fired reminder's *"Can't play this
     * one"* link at EVERY venue since long before the modal had a button,
     * so an `artist_books` night can carry one too -- and that is exactly
     * where no footer control explains it, since `_availabilityBtn` is
     * only called when `venue_books` is set. The closing sentence
     * therefore follows the MODE, because it names the way out and the
     * two modes have different ways out: at a hand-booking venue it is
     * the footer's button, and at an artist-booking one the act can still
     * take the date itself while a slot is open.
     *
     * Red because that is the act's own no everywhere on this site
     * (`#ef4444`, paired with `#10b981`) and the bulk list already tints
     * this row with it. The risk is that red here also means *"Booking
     * Not Permitted"* and *"Booking Locked"* -- a refusal BY the system,
     * not by the act -- so the title leads with **You**, and the owner is
     * colour-blind in any case, which makes the words the first cue and
     * the hue the second. */
    if (_declinedHere(data)) {
      html += _banner('red', "\u2715 You said you can't play this date",
        `This venue can see that you are not available, so they will not put
         you in the line-up for it.`
        + (data.venue_books
            ? ` Changed your plans? Press <strong>I'm Available</strong>
                below — that replaces this answer.`
            : ` If that changes, you can still book this date yourself while
                a slot is open.`));
    }

    // Waitlist LOCKED banner — only show if there are still open bookable slots
    const _hasBookableSlots = (data.slots || []).some(s => s.relationship === 'open_bookable');
    // "all taken" = no open slot this artist could book — wrong-type
    // slots count as effectively taken from THIS artist's POV, same
    // as freq_blocked. Without this the "Waitlist? Not Available?"
    // CTA would show on a 3-slot mixed gig where the only open slot
    // left was a DJ slot the Live Band artist can't book.
    const _allSlotsTaken = (data.slots || []).every(s =>
      s.status !== 'open' || s.relationship === 'freq_blocked' || s.relationship === 'wrong_type'
    );
    if (data.has_active_waitlist && !data.waitlist_status?.has_offer && _hasBookableSlots && !_allSlotsTaken) {
      const wls = data.waitlist_status || {};
      const amOnWl = wls.on_waitlist;
      html += _banner('red', '🔒 Booking Locked',
        `Another waitlisted artist has first right of refusal. They'll lose the offer if they don't respond.
         ${amOnWl ? "You're on the waitlist and will be notified if they decline." : ''}`);
      if (amOnWl && onLeaveWaitlist) {
        actionsHtml = `<div class="_gig-btn-row">
          <button class="_gig-btn _gig-btn-primary" onclick="window._gmCbs&&window._gmCbs.leaveWaitlist&&window._gmCbs.leaveWaitlist(${data.id},${data.viewer_id})">
            Leave Waitlist (${wls.position||'?'} of ${wls.total||1})
          </button>
          ${_closeBtn(close)}
        </div>`;
      } else {
        actionsHtml = `<div class="_gig-btn-row" style="justify-content:flex-end;">${_closeBtn(close)}</div>`;
      }
      return _commit(html, actionsHtml);
    }

    // Waitlist OFFER banner (this artist has the offer) — hide if already booked a slot
    const _alreadyBooked = (data.slots || []).some(s => s.is_my_slot);
    if (data.waitlist_status?.has_offer && !_alreadyBooked) {
      const exp = data.waitlist_status.offer_expires_at;
      // Normalize timezone: replace +00:00 with Z, or append Z if no tz info
      const expNorm = exp ? exp.replace(/\.\d+/, '').replace(/([+-]\d{2}:\d{2}|Z)$/, 'Z') : null;
      const expFmt = expNorm ? (() => { try { return new Date(expNorm).toLocaleTimeString([],{hour:'numeric',minute:'2-digit'}); } catch(e) { return null; } })() : null;
      html += _banner('green', '🎯 YOU\'RE NEXT ON THE WAITLIST!',
        `This gig just opened and ${expFmt ? `<strong>you have until ${expFmt} to book it!</strong>` : '<strong>you have been offered this slot!</strong>'}
         Check your email for the booking link, or book directly below.`);
      _hasActiveOffer = true;
    }
  }
  // If artist has active offer, always show Not Available — set AFTER slots to prevent overwrite
  if (_hasActiveOffer) {
    actionsHtml = `<div class="_gig-btn-row">
      <button class="_gig-btn _gig-btn-ghost"
        onclick="window._gmCbs&&window._gmCbs.leaveWaitlist?window._gmCbs.leaveWaitlist(${data.id},${data.viewer_id}):leaveWaitlist(${data.id},${data.viewer_id})">
        Not Available
      </button>
      ${_closeBtn(close)}
    </div>`;
  }

  /* ── Venue: contract required notice ─────────────────────────────────── */
  const _artistAlreadyHasSlot = (data.slots || []).some(s => s.is_my_slot);
  if (vType === 'artist' && data.venue_contract_required && !_artistAlreadyHasSlot) {
    html += `<div style="margin-bottom:12px;padding:10px 14px;background:rgba(139,92,246,0.1);border:1px solid rgba(139,92,246,0.3);border-radius:8px;">
      <p style="color:#a78bfa;margin:0;font-size:0.85rem;line-height:1.5;">
        📋 <strong>Contract Required</strong> — This venue requires a signed contract. You'll review and sign during the booking process.
      </p>
    </div>`;
  }

  /* ── Frequency warning banner ─────────────────────────────────────────── */
  // Suppressed when the artist ALREADY has a slot on this gig — the
  // limit is a pre-booking gate, not a post-booking restriction. If they
  // got in, they got in (via blast / open-window / frequency_exempt
  // flag at booking time). Showing "⚠️ Frequency Limitation" on a gig
  // they've already booked reads as if the venue is going to retract
  // the booking, which is wrong. Also kept the existing skip when the
  // gig is currently blast-open or marked frequency_exempt now.
  if (vType === 'artist' && data.freq_check && !data.is_blast_open && !data.frequency_exempt) {
    const _alreadyOnGig = (data.slots || []).some(s => s.is_my_slot);
    if (!_alreadyOnGig) {
      const fc = data.freq_check;
      const dir = fc.isBeforeBookedGig ? 'before' : 'after';
      html += _banner('red', '⚠️ Frequency Limitation',
        `This gig is ${fc.absDaysBetween} day${fc.absDaysBetween!==1?'s':''} ${dir} your booked gig on ${fc.lastGigDate}. This venue requires at least ${fc.daysRequired} days between bookings.`);
    } else {
      // Friendly confirmation that the booking is legit despite being
      // within the venue's normal frequency window. Reassures the
      // artist that the spot they grabbed under a blast / waiver is
      // theirs and won't be retracted.
      const fc = data.freq_check;
      html += _banner('green', 'Frequency Waived',
        `This gig is within the venue's usual ${fc.daysRequired}-day window between your bookings, but you booked it during an open-blast / waiver — your spot is locked in.`);
    }
  }
  // (Freq-waiver banner moved up — now rendered before the Hold-feature
  // panel so the Pending-Offer / queued / declined early-return paths
  // still surface it. Was unreachable here for those states.)

  /* ── Slots section ────────────────────────────────────────────────────── */
  html += _slotsSection(data, vType, {isPast: false, isInProgress: false, close, callbacks});

  /* ── Who said they can play, for the venue (2026-11-21) ───────────────── */
  html += _availabilityRoster(data, vType);

  /* ── Actions row ──────────────────────────────────────────────────────── */
  const mySlot = (data.slots||[]).find(s => s.is_my_slot);

  if (vType === 'artist') {
    const myBooked = mySlot && (mySlot.status === 'booked');
    const myPending = mySlot && (mySlot.status === 'pending_contract' || mySlot.status === 'awaiting_venue_contract');
    const myApproval = mySlot && mySlot.status === 'pending_venue_approval';

    if (myBooked) {
      const slotIdField = mySlot.id;
      const msgBtn = (onMessage && data.can_message !== false)
        ? `<button class="_gig-btn _gig-btn-cyan" onclick="window._gmCbs&&window._gmCbs.message&&window._gmCbs.message(${parseInt(data.id,10)||0},${(window.jsAttr||JSON.stringify)(data.venue_name)},${parseInt(data.viewer_id,10)||0})">Message Venue</button>`
        : '';
      if (onCancelSlot) {
        actionsHtml = `<div class="_gig-btn-row">
          ${msgBtn}
          <button id="cancelSlotBtn" class="_gig-btn _gig-btn-primary"
            data-slot-id="${slotIdField}" data-slot-num="${mySlot.slot_number}">Cancel My Slot</button>
          ${_closeBtn(close)}
        </div>`;
      } else {
        actionsHtml = `<div class="_gig-btn-row">${msgBtn}${_closeBtn(close)}</div>`;
      }
    } else if (myPending) {
      // Show the Cancel button in BOTH pending states (Jun 2026):
      //   - pending_contract            (artist hasn't signed yet)
      //   - awaiting_venue_contract     (artist signed, venue hasn't countersigned)
      // Previously the button was hidden once contract_status='artist_signed',
      // which left the artist with no way to back out before the venue
      // countersigns. cancel_gig handles both states server-side and clears
      // the slot + contract record so the gig becomes available again.
      if (onCancelGig) {
        actionsHtml = `<div class="_gig-btn-row">
          <button id="cancelGig" class="_gig-btn _gig-btn-primary">Cancel</button>
          ${_closeBtn(close)}
        </div>`;
      } else {
        actionsHtml = `<div class="_gig-btn-row" style="justify-content:flex-end;">${_closeBtn(close)}</div>`;
      }
    } else if (myApproval) {
      actionsHtml = `<div class="_gig-btn-row" style="justify-content:flex-end;">${_closeBtn(close)}</div>`;
    } else {
      // Open gig with no slot yet. At an `artist_books` venue the Book
      // buttons are inline per slot, because booking IS per slot. At a
      // `venue_books` venue there is nothing to claim per slot and one
      // date-wide "I'm Available" sits here instead (2026-11-21).
      const _availBtn = data.venue_books ? _availabilityBtn(data) : '';
      /* The bulk list, from the night the artist already has open. The
       * owner's *"simple list showing the dates from a particular venue"*
       * -- and this is the moment they are most likely to want it, having
       * just answered one date at a venue that posted fifty. Only where
       * the module is loaded (the artist calendar); the modal is shared. */
      /* Suppressed when the roster gate is shut: that list's whole
       * purpose is marking dates, and `venuesWithDates()` now drops a
       * venue this act cannot answer -- so the button would open a
       * picker that does not contain the venue it was pressed from. */
      const _bulkBtn = (data.venue_books && !data.availability_block
                        && typeof window._abgAvailBulkOpen === 'function')
        ? `<button class="_gig-btn _gig-btn-ghost"
             title="Go through this venue's other posted dates and mark the ones you can play."
             onclick="window._gmClose && window._gmClose(); window._abgAvailBulkOpen(${parseInt(data.venue_id, 10) || 0}, ${jsAttr(data.venue_name || '')})">
             \u{1F4C5} Show All Dates
           </button>`
        : '';
      /* Ask for preferred status from here too (2026-11-21). At a
       * hand-booking venue the "Preferred Status Required" gate no longer
       * early-returns -- it is not a gate on availability -- so this is
       * now the only place that button can live, and it still has a job:
       * preferred lifts the venue's frequency limit on picking this act.
       * Same callback and the same `reqPref_<gig id>` element id the gate
       * branch uses, because `requestPref` writes its result into that
       * node by id. */
      const _vbPrefId = `reqPref_${data.id}`;
      const _vbPrefBtn = (data.venue_books && data.preferred_status === null
                          && onRequestPreferred)
        ? `<button id="${_vbPrefId}" class="_gig-btn _gig-btn-cyan"
             onclick="window._gmCbs&&window._gmCbs.requestPref&&window._gmCbs.requestPref(${data.venue_id}, '${_vbPrefId}')">
             Ask Venue for Preferred Status
           </button>`
        : '';
      actionsHtml = (_availBtn || _bulkBtn || _vbPrefBtn)
        ? `<div class="_gig-btn-row" style="justify-content:flex-end;">${_vbPrefBtn}${_bulkBtn}${_availBtn}${_closeBtn(close)}</div>`
        : `<div class="_gig-btn-row" style="justify-content:flex-end;">${_closeBtn(close)}</div>`;
    }
  } else {
    // Venue viewer — the venue modal already has its own Close button in the modal footer
    // Only add actions row if there's something meaningful to show (not just a redundant Close)
    actionsHtml = '';
  }

  return _commit(html, actionsHtml);
}

/* ── Slots section renderer ───────────────────────────────────────────────── */
function _slotsSection(data, vType, { isPast, isInProgress, close, callbacks }) {
  const { onBook, onCancelSlot, onCountersign, onMessage,
          onJoinWaitlist, onLeaveWaitlist, onUploadContract,
          onUploadVenueContractPdf } = callbacks || {};

  const slots = (data.slots || []);
  if (!slots.length) return '';

  // PROD BUG FIX (May 10 2026): the gig's chronological baseline for
  // overnight-slot detection must come from the slots themselves, not
  // gigs.start_time which can be unreliable (some saved gigs have
  // parent start_time set to a later slot's start, breaking the
  // "slot < gig => next day" heuristic). Use the slot with the lowest
  // slot_number as the baseline.
  const _orderedSlots = [...slots].sort((a, b) =>
    (a.slot_number || 0) - (b.slot_number || 0));
  const _gigBaseline = (_orderedSlots[0] && _orderedSlots[0].start_time)
    || data.start_time;

  let html = `<div style="border-top:1px solid rgba(255,255,255,0.1);padding-top:12px;margin-top:4px;">`;

  for (const slot of slots) {
    html += _slotRow(slot, data, vType, isPast, isInProgress, callbacks, _gigBaseline);
  }

  html += `</div>`;
  return html;
}

/* ── Single slot row ──────────────────────────────────────────────────────── */
function _slotRow(slot, data, vType, isPast, isInProgress, callbacks, gigBaseline) {
  const { onBook, onJoinWaitlist, onLeaveWaitlist, onCountersign,
          onMessage, onUploadContract, onUploadVenueContractPdf } = callbacks || {};

  const rel        = slot.relationship;
  const isMySlot   = slot.is_my_slot;
  const isBooked   = slot.status === 'booked';
  const isPending  = slot.status === 'pending_contract' || slot.status === 'awaiting_venue_contract';
  const isOpen     = slot.status === 'open';
  const icon       = _slotIcon(slot.artist_type || data.artist_type);
  const slotTime   = slot.start_time_fmt && slot.end_time_fmt
    ? `${slot.start_time_fmt} – ${slot.end_time_fmt}` : '';

  // Slot started/ended? Resolve overnight slots correctly.
  //
  // PROD BUG (May 10 2026): a gig with slots 11pm-1am + 1am-3am was
  // shown as "Ended" because the 01:00 end time, treated as same-day,
  // is already past at 10pm of the gig date. Fix: compare the slot's
  // start time to the GIG's overall start_time. If the slot starts
  // chronologically before the gig (e.g. 01:00 < 23:00), it's the
  // morning AFTER the gig date. Similarly, if a slot's end is before
  // its own start, end is one day later than start.
  function _slotDateOffsets(gigStartTime, slotStartTime, slotEndTime) {
    const toMin = (t) => {
      if (!t) return null;
      const [h, m] = String(t).split(':').map(Number);
      return h * 60 + m;
    };
    const gs = toMin(gigStartTime);
    const ss = toMin(slotStartTime);
    const se = toMin(slotEndTime);
    let startOffset = 0;
    if (gs != null && ss != null && ss < gs) startOffset = 1;
    let endOffset = startOffset;
    if (ss != null && se != null && se < ss) endOffset = startOffset + 1;
    return { startOffset, endOffset };
  }
  function _slotDate(dateStr, time, dayOffset) {
    if (!dateStr || !time) return null;
    const [y, m, d] = dateStr.split('-').map(Number);
    const [h, min] = String(time).split(':').map(Number);
    return new Date(y, m - 1, d + (dayOffset || 0), h, min, 0);
  }
  // Use the gig baseline computed by _slotsSection (first slot's start)
  // — not data.start_time, which can be set to a later slot's value
  // on some saved gigs.
  const _offsets = _slotDateOffsets(gigBaseline || data.start_time, slot.start_time, slot.end_time);
  const _slotStartDt = _slotDate(data.date, slot.start_time, _offsets.startOffset);
  const _slotEndDt   = _slotDate(data.date, slot.end_time,   _offsets.endOffset);
  const _now = new Date();
  const slotStarted = _slotStartDt ? _now >= _slotStartDt : false;
  const slotEnded   = _slotEndDt   ? _now >= _slotEndDt   : false;

  // Color coding
  let borderColor = 'rgba(255,255,255,0.1)';
  let bgColor     = 'rgba(255,255,255,0.02)';
  let opacity     = '1';

  if (isMySlot) {
    borderColor = 'rgba(6,182,212,0.4)';
    bgColor     = 'rgba(6,182,212,0.1)';
  } else if (isBooked || isPending) {
    borderColor = 'rgba(34,197,94,0.3)';
    bgColor     = 'rgba(34,197,94,0.07)';
  } else if (rel === 'freq_blocked' || rel === 'no_access' || rel === 'banned' || rel === 'wrong_type') {
    // wrong_type (Jun 2026): same blacked-out treatment as the other
    // hard-no relationships so a Live Band artist looking at a 3-slot
    // mixed gig sees the DJ slot greyed instead of styled like an
    // open bookable slot.
    opacity = '0.4';
    borderColor = 'rgba(148,163,184,0.18)';
    bgColor     = 'rgba(0,0,0,0.30)';
  }

  // Pay display — rendered as a green pill matching the venue-side modal so
  // multi-slot gigs read consistently across both views.
  //   - Artists: only on their own slot or open & bookable slots (other
  //     artists' negotiated pay isn't artist-facing).
  //   - Venues: on every slot (it's their gig — they always know the pay).
  let payHtml = '';
  if (slot.pay || slot.pay_summary || slot.deal_type === 'door') {
    const isVenue = vType === 'venue';
    const showPay = isVenue || isMySlot || (isOpen && rel === 'open_bookable');
    if (showPay) {
      // Door-deal aware. window.formatPaySummary returns "$60.00" for flat
      // or "$50.00 guarantee + 20% of door" for door split, using either
      // the backend-supplied pay_summary or the deal_type/door_pct/
      // guarantee_cents fields. Falls back to "$X.XX" gracefully.
      let payStr = (window.formatPaySummary ? window.formatPaySummary(slot) : `$${parseFloat(slot.pay || 0).toFixed(2)}`);
      // 2026-11-15: on a gig that prices by lineup, the single published
      // figure is not a fact yet -- nobody knows what this slot pays until
      // an artist picks a lineup at booking, and the stored `pay` is only
      // the fallback for any rung the venue left blank. So an UNBOOKED slot
      // shows the range it can settle at. For an artist it is narrowed to
      // the rungs they can actually play, which for a full-band-only or
      // solo-only act is a single figure -- their figure.
      // `!slot.artist_id` as well as the status tests (2026-11-18): a slot
      // with somebody on it has a settled figure, and a range there reads as
      // "we still don't know what this pays" about a gig that is booked. The
      // status columns are the primary test; this is the belt, because a
      // payload a few seconds stale -- the modal open while the booking
      // lands -- would otherwise advertise a range over an artist's name.
      const _ladderStr = (!isBooked && !isPending && !slot.booked_lineup
                          && !slot.artist_id && slot.deal_type !== 'door')
        ? _ladderPayStr(slot, data, isVenue) : '';
      if (_ladderStr) payStr = _ladderStr;
      payHtml = `<span style="color:#22c55e;font-weight:700;font-size:0.8rem;background:rgba(34,197,94,0.12);padding:1px 8px;border-radius:4px;border:1px solid rgba(34,197,94,0.25);white-space:nowrap;">${payStr}</span>`;
      // 2026-11-15: no booked-lineup suffix here. It carried the tooltip
      // "The agreement names this lineup", which is simply false where the
      // venue uses no contracts -- most of them -- and the venue said so.
      // Dropping it loses nothing: the slot's own type line one row below
      // reads "Live Band · Full Band" since the same date, so the suffix
      // only repeated it in order to make a claim that was not true.
      // 2026-09-29: this venue covers the artist's share of the platform
      // fee, so the pay shown is what the artist actually receives. Only
      // shown to artists — it's meaningless to the venue, who already
      // knows, and it's the reason the setting is worth electing.
      if (data && data.venue_absorbs_artist_fee && !isVenue) {
        payHtml += ` <span title="This venue pays the full GigsFill fee, so you keep the full amount shown."
          style="color:#22c55e;font-weight:600;font-size:0.68rem;background:rgba(34,197,94,0.08);padding:1px 7px;border-radius:4px;border:1px dashed rgba(34,197,94,0.45);white-space:nowrap;">you keep 100%</span>`;
      }
    }
  }

  // Add Door Receipts button — sits right of the pay pill on the slot
  // top line for venue users, on a door-deal slot that's booked and
  // whose start time has passed (gig in progress or done). Opens the
  // door settle modal for this specific slot via the existing
  // venue.create-gigs.js handler. Was previously in modal-actions which
  // the user found awkward — inline next to pay matches the slot row
  // it's actually settling.
  if (vType === 'venue' && slot.deal_type === 'door' && slot.status === 'booked') {
    const _slotStarted = _slotStartDt && _slotStartDt <= new Date();
    if (_slotStarted) {
      payHtml += ` <button type="button" onclick="event.stopPropagation(); if (window._openDealSettle) window._openDealSettle();"
        class="_gig-btn _gig-btn-xs _gig-btn-amber" style="margin-left:6px;"
        title="Open the door settlement window for this slot. Enter the receipts collected at the door, we'll compute the artist's total (guarantee + door share) and queue the Stripe charge for tomorrow's 5 PM payout sweep.">
        Add Door Receipts
      </button>`;
    }
  }

  // Correct the Lineup (2026-11-17) — the other post-show money control,
  // so it sits where the venue already found that one: inline on the slot
  // row it re-prices, not in modal-actions.
  //
  // Only on a LADDERED slot: where the gig pays one figure whatever walks
  // in, there is nothing to re-price and the button would change a label.
  // Never on a door slot, which is priced by its guarantee and its share
  // and settles through Add Door Receipts instead (gig_pay.ladder_for
  // returns {} for one, so the two buttons can never both apply).
  //
  // The window is money-state, so the button cannot know from here whether
  // it is still open — `relineup-options` answers that, and says why not.
  if (vType === 'venue' && slot.status === 'booked'
      && slot.deal_type !== 'door' && slot.artist_id) {
    // `_ladderRungsFor`, not a fresh read of `slot.pay_ladder || data.pay_ladder`:
    // every slot carries the key, and an EMPTY array is an answer meaning
    // "this slot has no rungs" (gig_modal.py:780). Falling back to the gig's
    // list on an empty one is precisely how the band's range came to sit on
    // the DJ's slot, and it would have put this button there too.
    const _rungs = _ladderRungsFor(slot, data, true);
    const _started = _slotStartDt && _slotStartDt <= new Date();
    if (_started && _rungs.length) {
      payHtml += ` <button type="button" onclick="event.stopPropagation(); if (window.gfOpenRelineup) window.gfOpenRelineup(${Number(data.id) || 0}, ${Number(slot.id) || 0});"
        class="_gig-btn _gig-btn-xs _gig-btn-amber" style="margin-left:6px;"
        title="Booked a full band and a duo turned up? Re-price this slot for the lineup that actually played. Works until the payout sweep charges your card the day after the gig.">
        Correct Lineup
      </button>`;
    }
  }

  // Type / formats / styles for slot.artist_type — shown on its own line so
  // the header row stays uncluttered. Mirrors the venue-side three-line
  // layout (Slot N · time · pay  /  type info  /  artist row).
  const _slotType = slot.artist_type || data.artist_type || '';
  let typeInfoText = '';
  if (_slotType) {
    typeInfoText = `${icon} ${_esc(_slotType)}`;
    if (_slotType === 'Live Band') {
      // 2026-11-15: a BOOKED slot names the lineup it booked, not the list
      // the gig advertised. window.gfLineupText (api-globals.js) is the one
      // rule, shared with the cards, the hover card and the emails.
      const fmts = (window.gfLineupText
        ? window.gfLineupText(slot, data)
        : (slot.band_formats || data.band_formats || ''));
      // Spaced after the commas: these are stored as the multi-select
      // joined them ("Country,Pop,Rock") and this line was the one place
      // printing the raw string.
      const stls = (window.gfCsvText
        ? window.gfCsvText(slot.styles || data.styles)
        : (slot.styles || data.styles || ''));
      if (fmts) typeInfoText += ` · ${_esc(fmts)}`;
      if (stls) typeInfoText += ` · ${_esc(stls)}`;
    }
  }
  const typeInfoHtml = typeInfoText
    ? `<div style="margin-top:5px;color:var(--text-muted, #8794a8);font-size:0.78rem;line-height:1.4;font-style:italic;">${typeInfoText}</div>`
    : '';

  // Right-side content per relationship
  let rightHtml = '';
  let extraHtml = '';  // Below the main row (countersign form, waitlist, etc.)

  if (isPast || slotEnded) {
    if (isMySlot) {
      rightHtml = `<span style="color:#06b6d4;font-weight:600;font-size:0.8rem;">✓ Your Slot</span>`;
    } else if (isBooked) {
      rightHtml = `<a href="/app/artist-profile.html?artist_id=${slot.artist_id}" target="_blank"
        style="color:#22c55e;font-size:0.8rem;text-decoration:none;font-weight:500;">${_esc(slot.artist_name||'Booked')}</a>`;
    } else {
      rightHtml = `<span style="color:var(--text-muted, #8794a8);font-size:0.75rem;">Ended</span>`;
    }
  } else if (isInProgress) {
    if (isMySlot) {
      rightHtml = `<span style="color:#06b6d4;font-weight:600;font-size:0.8rem;">✓ Your Slot (In Progress)</span>`;
    } else if (isBooked) {
      rightHtml = `<a href="/app/artist-profile.html?artist_id=${slot.artist_id}" target="_blank"
        style="color:#22c55e;font-size:0.8rem;text-decoration:none;">${_esc(slot.artist_name||'Booked')}</a>`;
    } else if (!slotStarted) {
      rightHtml = `<span style="color:var(--text-muted, #8794a8);font-size:0.8rem;">Open</span>`;
    } else {
      rightHtml = `<span style="color:#6b7280;font-size:0.75rem;">Started</span>`;
    }
  } else {
    // Active gig
    switch (rel) {
      case 'mine_booked':
        rightHtml = `<span style="color:#06b6d4;font-weight:600;font-size:0.8rem;">✓ Your Slot</span>`;
        break;

      case 'mine_pending_contract': {
        const cs = slot.contract_status;
        if (cs === 'artist_signed') {
          rightHtml = `<span style="color:#22c55e;font-size:0.8rem;font-weight:600;">✓ Signed — awaiting venue</span>`;
          extraHtml += `<div style="margin-top:8px;padding:8px 12px;background:rgba(34,197,94,0.08);border:1px solid rgba(34,197,94,0.2);border-radius:6px;">
            <p style="margin:0;font-size:0.82rem;color:#22c55e;line-height:1.5;">
              ✓ <strong>Contract Signed</strong> — Waiting for the venue to countersign and confirm your booking.
            </p>
          </div>`;
        } else if (cs === 'pending' && slot.contract_pdf_url) {
          rightHtml = `<span style="color:#eab308;font-size:0.8rem;font-weight:600;">📋 Sign Required</span>`;
          const hrs = _hoursUntilExpiry(slot.hold_expires_at);
          extraHtml += `<div style="margin-top:8px;padding:10px 12px;background:rgba(234,179,8,0.08);border:1px solid rgba(234,179,8,0.25);border-radius:6px;">
            <p style="margin:0 0 8px;font-size:0.85rem;color:#eab308;font-weight:600;">📋 Contract Signature Required</p>
            <p style="margin:0 0 8px;font-size:0.8rem;color:var(--text-muted, #8794a8);">
              Download, sign, and upload to confirm your booking.
              ${hrs ? `Hold expires in ~${hrs} hours.` : ''}
            </p>
            <a href="${slot.contract_pdf_url}" download class="_gig-btn _gig-btn-sm _gig-btn-ghost" style="display:inline-block;margin-right:8px;">⬇ Download</a>
            <label class="_gig-btn _gig-btn-sm _gig-btn-primary" style="cursor:pointer;display:inline-block;">
              ⬆ Upload Signed PDF
              <input type="file" accept=".pdf" style="display:none;"
                onchange="window._uploadSignedPdf && window._uploadSignedPdf(this, ${slot.contract_id})">
            </label>
            <div id="uploadSignedStatus" style="font-size:0.75rem;margin-top:6px;"></div>
          </div>`;
        } else if (cs === 'pending') {
          rightHtml = `<span style="color:#eab308;font-size:0.8rem;font-weight:600;">📋 Sign Required</span>`;
          extraHtml += `<div style="margin-top:8px;padding:8px 12px;background:rgba(234,179,8,0.08);border:1px solid rgba(234,179,8,0.25);border-radius:6px;">
            <p style="margin:0 0 6px;font-size:0.85rem;color:#eab308;font-weight:600;">📋 Contract Signature Required</p>
            <a href="/app/contract-sign.html?contract_id=${slot.contract_id}" class="_gig-btn _gig-btn-sm _gig-btn-primary">Review & Sign Contract</a>
          </div>`;
        }
        break;
      }

      case 'mine_awaiting_venue':
        rightHtml = `<span style="color:#eab308;font-size:0.8rem;font-weight:600;">⏳ Awaiting Venue Contract</span>`;
        extraHtml += _banner('yellow', '⏳ Awaiting Contract From Venue',
          'The venue is preparing a contract. You\'ll be notified when it\'s ready. If you need to back out, hit Cancel below before the venue countersigns.');
        break;

      case 'mine_pending_approval':
        rightHtml = `<span style="color:#fbbf24;font-size:0.8rem;font-weight:600;">⏳ Awaiting Approval</span>`;
        extraHtml += _banner('yellow', '⏳ Awaiting Venue Approval',
          'Your same-day booking request has been sent. You\'ll be notified when approved.');
        break;

      case 'venue_booked':
        if (slot.artist_id) {
          // FIX (May 15 2026): match the _showBookedGigModal booked-slot
          // layout. Add the ✕ Cancel button and Rate Artist button so
          // every booked-slot view (whether the gig is in pending-contract
          // state with siblings or fully booked) looks identical.
          // Audit fix (May 2026 part 8): JSON-stringify-based JS-string literals
          // replace the broken `_esc()`-inside-onclick pattern. `_esc()` produced
          // `&#39;` for apostrophes, but the HTML parser decoded that back to
          // `'` before JS saw the string — letting malicious names break out.
          const _vbName = _esc(slot.artist_name || 'Booked');
          const _jsa = window.jsAttr || JSON.stringify;
          const _msgCb  = `typeof openMessageModal==='function'&&openMessageModal(${parseInt(data.id,10)||0},${_jsa(data.venue_name)},${parseInt(slot.artist_id,10)||0})`;
          const _rateCb = `typeof openReviewModal==='function'&&openReviewModal({artistId:${parseInt(slot.artist_id,10)||0},artistName:${_jsa(slot.artist_name||'Booked')},gigId:${parseInt(data.id,10)||0},gigDate:${_jsa(data.date||'')},gigTitle:${_jsa(data.title||'')}})`;
          const _cancelCb = `window.cancelSlotBooking&&cancelSlotBooking(${data.id}, ${slot.id}, ${slot.slot_number}, ${slot.artist_id || 'null'})`;
          // Rate Artist only once the night has happened (2026-11-17). This
          // rendered on any booked slot, so a venue could rate an artist for
          // a gig next month -- the opposite case from the Rate Venue button
          // above, which has always sat inside `if (isPast)`. The endpoint
          // refuses it either way now (reviews.has_completed_gig), and
          // `isPast` is the same answer one step earlier.
          const _cancelBtnHtml = (!isPast && !slotStarted)
            ? `<button onclick="${_cancelCb}"
                class="_gig-btn _gig-btn-xs _gig-btn-danger"
                title="Cancel this slot booking">✕</button>`
            : '';
          rightHtml = `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <a href="/app/artist-profile.html?artist_id=${slot.artist_id}" target="_blank"
              style="color:#22c55e;font-size:0.8rem;text-decoration:none;font-weight:500;">${_vbName}</a>
            <button onclick="${_msgCb}"
              class="_gig-btn _gig-btn-xs _gig-btn-cyan">
              Message
            </button>
            ${isPast ? `<button onclick="${_rateCb}"
              class="_gig-btn _gig-btn-xs _gig-btn-amber">
              Rate Artist
            </button>` : ''}
            ${_cancelBtnHtml}
          </div>`;
        } else {
          rightHtml = `<span style="color:#22c55e;font-size:0.8rem;font-weight:500;">Booked</span>`;
        }
        break;

      case 'venue_pending_contract': {
        const cs2 = slot.contract_status;
        // FIX (May 15 2026): include a per-slot Cancel button so the venue
        // can drop the slot even while a contract is in flight — same
        // affordance the booked-slot view (_showBookedGigModal) gives.
        // Wires to the same window.cancelSlotBooking() the booked view uses.
        const _vpcAname = (slot.artist_name || 'Artist').replace(/['"]/g, '');
        const _vpcCancelBtn = (!isPast && !slotStarted && slot.artist_id)
          ? `<button onclick="window.cancelSlotBooking&&cancelSlotBooking(${data.id}, ${slot.id}, ${slot.slot_number}, ${slot.artist_id || 'null'})"
              class="_gig-btn _gig-btn-xs _gig-btn-danger"
              title="Cancel this slot booking">✕</button>`
          : '';
        rightHtml = slot.artist_id
          ? `<div style="display:flex;align-items:center;gap:8px;">
              <a href="/app/artist-profile.html?artist_id=${slot.artist_id}" target="_blank"
                style="color:#a78bfa;font-size:0.8rem;text-decoration:none;font-weight:500;">
                ${_esc(slot.artist_name||'Booked')}</a>
              ${_vpcCancelBtn}
            </div>`
          : `<span style="color:#a78bfa;font-size:0.8rem;">Pending Contract</span>`;

        if (cs2 === 'artist_signed') {
          extraHtml += _countersignBlock(slot, onCountersign, data.id);
        } else if (cs2 === 'pending' && slot.contract_pdf_url) {
          extraHtml += `<div style="margin-top:8px;padding:8px 12px;background:rgba(234,179,8,0.08);border:1px solid rgba(234,179,8,0.25);border-radius:6px;">
            <p style="margin:0;font-size:0.82rem;color:#eab308;">⏳ Waiting for artist to sign and upload the contract PDF.</p>
          </div>`;
        } else if (cs2 === 'pending') {
          extraHtml += `<div style="margin-top:8px;padding:8px 12px;background:rgba(234,179,8,0.08);border:1px solid rgba(234,179,8,0.25);border-radius:6px;">
            <p style="margin:0;font-size:0.82rem;color:#eab308;">⏳ Waiting for artist to sign the digital contract.</p>
          </div>`;
        }
        break;
      }

      case 'venue_awaiting_upload':
        rightHtml = slot.artist_id
          ? `<a href="/app/artist-profile.html?artist_id=${slot.artist_id}" target="_blank"
              style="color:#67e8f9;font-size:0.8rem;text-decoration:none;">
              ${_esc(slot.artist_name||'Booked')} ⏳</a>`
          : `<span style="color:#67e8f9;font-size:0.8rem;">⏳ Upload Needed</span>`;
        extraHtml += `<div style="margin-top:8px;padding:10px 12px;background:rgba(6,182,212,0.07);border:1px solid rgba(6,182,212,0.2);border-radius:6px;">
          <p style="margin:0 0 8px;font-size:0.82rem;color:#67e8f9;line-height:1.5;">
            Upload a PDF contract for this specific gig. The artist will have 24 hours to download, sign, and upload it back.
          </p>
          <label class="_gig-btn _gig-btn-sm _gig-btn-primary" style="cursor:pointer;display:inline-block;">
            Upload Contract PDF
            <input type="file" accept=".pdf" style="display:none;"
              onchange="window._uploadVenueGigPdf && window._uploadVenueGigPdf(this, ${data.id}, ${data.venue_id})">
          </label>
          <div id="venueGigPdfStatus" style="font-size:0.75rem;margin-top:6px;"></div>
        </div>`;
        break;

      case 'venue_pending_approval':
        rightHtml = `<span style="color:#fbbf24;font-size:0.8rem;font-weight:600;">⏳ Pending Approval</span>`;
        extraHtml += `<div style="margin-top:8px;padding:8px 12px;background:rgba(234,179,8,0.08);border:1px solid rgba(234,179,8,0.25);border-radius:6px;">
          <p style="margin:0;font-size:0.82rem;color:#fbbf24;">
            ${_esc(slot.artist_name||'An artist')} has a same-day booking request pending your approval.
          </p>
        </div>`;
        break;

      case 'other_booked':
      case 'other_pending_approval': {
        // Another artist's slot — show name + waitlist option for artist viewers
        rightHtml = slot.artist_id
          ? `<a href="/app/artist-profile.html?artist_id=${slot.artist_id}" target="_blank"
              style="color:${rel==='other_booked'?'#22c55e':'#fbbf24'};font-size:0.8rem;text-decoration:none;font-weight:500;">
              ${_esc(slot.artist_name||'Booked')}</a>`
          : `<span style="color:#22c55e;font-size:0.8rem;">Booked</span>`;

        // Waitlist join/leave for artist viewer on booked slot
        const _hasOpenSlot = (data.slots || []).some(s =>
          s.status === 'open' && s.relationship === 'open_bookable'
        );
        const _artistHasSlot = (data.slots || []).some(s => s.is_my_slot);
        /* NOT at a venue that books its own line-up (2026-12-02). The
           owner, on a booked night at Aztec: *"Fifty Proof sees it as red
           bubble, clicks it, opens popup. Has Join Waitlist button and
           'Get notified if this slot opens up.'...this is inaccurate,
           instead should just have the I'm available button, etc since
           this venue curates own calendar. on a normal venue setup, this
           is perfect."*

           Both halves of that control are false here. The BUTTON writes a
           `source='cancellation'` row, which only the hold rotation ever
           reads -- and the rotation is what a hand-booking venue has
           opted out of: it picks from availability and sends through
           `finalize`. And the SENTENCE promises a notification that
           nothing would send. The honest answer on this night is the same
           one every other slot state here gives in this mode: the
           date-wide "I'm Available" in the footer, which `_availabilityBtn`
           now renders on a full night too.

           The five other `relationship` arms grew their `venue_books`
           branch on 2026-11-21 and this pair was missed, because it is
           the only one whose control is not a Book button -- which is
           also why it survived: nothing about it looked like booking. */
        if (vType === 'artist' && !isPast && !slotStarted && !_artistHasSlot
            && !data.venue_books) {
          const wls = data.waitlist_status || {};
          if (data.preferred_status === 'approved') {
            if (wls.on_waitlist) {
              extraHtml += `<div style="display:flex;align-items:center;gap:8px;margin-top:8px;padding-top:8px;border-top:1px solid rgba(255,255,255,0.07);">
                <button onclick="window._gmCbs&&window._gmCbs.leaveWaitlist?window._gmCbs.leaveWaitlist(${data.id},${data.viewer_id}):leaveWaitlist(${data.id},${data.viewer_id})"
                  class="_gig-btn _gig-btn-sm _gig-btn-primary">
                  Leave Waitlist (${wls.position||'?'} of ${wls.total||1})
                </button>
                <span style="color:var(--text-muted, #8794a8);font-size:0.75rem;">You'll be notified if this slot opens.</span>
              </div>`;
            } else if (!data.freq_check?.blocked) {
              // Store gig/artist ids for the waitlist modal
              window._gmWlGigId = data.id;
              window._gmWlArtistId = data.viewer_id;
              const _wlOnclick = _hasOpenSlot
                ? "window._gmShowWlConfirm()"
                : "window._gmCbs&&window._gmCbs.joinWaitlist?window._gmCbs.joinWaitlist(window._gmWlGigId,window._gmWlArtistId):joinWaitlist(window._gmWlGigId,window._gmWlArtistId)";
              extraHtml += `<div style="display:flex;align-items:center;gap:8px;margin-top:8px;padding-top:8px;border-top:1px solid rgba(255,255,255,0.07);">
                <button onclick="${_wlOnclick}"
                  class="_gig-btn _gig-btn-sm _gig-btn-cyan">
                  Join Waitlist
                </button>
                <span style="color:var(--text-muted, #8794a8);font-size:0.75rem;">${_hasOpenSlot ? 'Other slots still open — or join the waitlist for this one.' : 'Get notified if this slot opens up.'}</span>
              </div>`;
            }
          }
        }
        break;
      }

      case 'open_bookable': {
        if (slotStarted) {
          rightHtml = `<span style="color:#6b7280;font-size:0.75rem;">Started</span>`;
        } else if (onBook) {
          const _hasOffer = data.waitlist_status?.has_offer;
          // Only show Not Available on the first open slot to avoid repeating it
          const _openBookable = (data.slots || []).filter(s => s.relationship === 'open_bookable');
          const _isFirstOpen = _openBookable.length > 0 && _openBookable[0].id === slot.id;
          const _notAvailBtn = (_hasOffer && _isFirstOpen)
            ? `<button class="_gig-btn _gig-btn-sm _gig-btn-ghost"
                onclick="window._gmCbs&&window._gmCbs.leaveWaitlist?window._gmCbs.leaveWaitlist(${data.id},${data.viewer_id}):leaveWaitlist(${data.id},${data.viewer_id})">
                Not Available
              </button>` : '';
          // 2026-11-20 (Phase 1): at a venue that books its own line-up
          // there is nothing to claim -- the artist says they are
          // available and the venue picks. One button for the whole gig
          // rather than per slot: availability is per (gig, artist),
          // because `gig_waitlist` is UNIQUE(gig_id, artist_id), and a
          // per-slot button would imply a granularity the row cannot
          // hold. Server-enforced either way -- `block_direct_booking`
          // refuses all three booking doors -- so this is the honest
          // label, not the gate.
          if (data.venue_books) {
            /* Nothing per slot at a venue that books its own line-up.
             *
             * This row used to carry the "I'm Available" button on the
             * FIRST open slot only (to avoid repeating it), which made a
             * per-date answer look like a per-slot claim -- the owner,
             * 2026-11-21: *"it shows Slot 1 'I'm Available' button, but
             * Slot 2 doesn't have this button"*. Availability is per
             * (gig, artist) -- `gig_waitlist` is UNIQUE(gig_id,
             * artist_id) -- so the button now lives in the footer beside
             * Close, where it reads as the date-wide answer it is. See
             * `_availabilityBtn`.
             *
             * The slot still shows its times and what the venue is asking
             * for; there is simply nothing here for the artist to press. */
            rightHtml = `<span style="color:#6b7280;font-size:0.72rem;">Open</span>`;
            break;
          }
          rightHtml = `<div style="display:flex;gap:6px;align-items:center;">
            ${_notAvailBtn}
            <button class="_gig-btn _gig-btn-sm _gig-btn-primary book-slot-btn"
              data-slot-id="${slot.id}" data-slot-num="${slot.slot_number}"
              >Book</button>
          </div>`;
        }
        break;
      }

      /* The three booking-gate rows (2026-11-21). Each rendered a greyed
       * `Book` button whose tooltip named the gate -- which at a venue
       * that books its own line-up is a button for an action nobody
       * performs, captioned with a rule that does not apply. Only
       * `open_bookable` had a `venue_books` branch, so these three leaked
       * the word straight through.
       *
       * `freq_blocked` and `not_preferred` are the clearer case: neither
       * is a gate on availability -- `declare_availability` checks the
       * gig's state and the venue's suspension and nothing else, and
       * `venue_lineup.finalize` has no frequency gate at all, so the
       * venue may pick this act for this night however recently it
       * played. Saying "Preferred status required" there would send the
       * act off to ask for something it does not need.
       *
       * `already_have_slot` is simply the wrong tense: the act is already
       * on this night, so the row says so.
       *
       * `Open` matches what the `open_bookable` branch renders in this
       * mode, because from the act's side these rows are the same thing:
       * a slot the venue has not filled, and the answer is the date-wide
       * "I'm Available" button in the footer. */
      case 'already_have_slot':
        rightHtml = data.venue_books
          ? `<span style="color:#6b7280;font-size:0.72rem;">You're on this date</span>`
          : `<button class="_gig-btn _gig-btn-sm" disabled>Book</button>`;
        break;

      case 'freq_blocked':
        rightHtml = data.venue_books
          ? `<span style="color:#6b7280;font-size:0.72rem;">Open</span>`
          : `<button class="_gig-btn _gig-btn-sm" disabled
          title="Frequency limit at this venue">Book</button>`;
        break;

      case 'not_preferred':
        rightHtml = data.venue_books
          ? `<span style="color:#6b7280;font-size:0.72rem;">Open</span>`
          : `<button class="_gig-btn _gig-btn-sm" disabled
          title="Preferred status required">Book</button>`;
        break;

      case 'wrong_type': {
        // The artist viewing this gig has a different artist_type (or
        // missing lineup/styles overlap) than what THIS slot requires.
        // They can see the gig because another slot DOES match — but
        // this row is not bookable by them. Render a clear "<Type>
        // only" chip in place of the Book button.
        // 2026-09-17: when the slot's artist_type is empty (venue never
        // set it during create), the old fallback rendered "Other only"
        // which read as a made-up type. Show "Type not set" instead so
        // the artist knows the gig needs the venue's attention.
        const _slotType = (slot.artist_type || data.artist_type || '').trim();
        if (_slotType) {
          rightHtml = `<span title="${data.venue_books
              ? `This slot is for ${_esc(_slotType)}, so it isn't one you'd be picked for.`
              : `This slot is for ${_esc(_slotType)}, so it isn't bookable by you.`}"
            style="padding:4px 12px;font-size:0.72rem;color:#94a3b8;background:rgba(148,163,184,0.10);border:1px solid rgba(148,163,184,0.25);border-radius:4px;font-weight:600;white-space:nowrap;">
            ${_esc(_slotType)} only
          </span>`;
        } else {
          rightHtml = `<span title="This slot has no artist type set. Contact the venue to update it before booking."
            style="padding:4px 12px;font-size:0.72rem;color:#94a3b8;background:rgba(148,163,184,0.10);border:1px solid rgba(148,163,184,0.25);border-radius:4px;font-weight:600;white-space:nowrap;">
            Type not set
          </span>`;
        }
        break;
      }

      case 'open': {
        // Venue viewer on an unbooked slot — show Open pill + ✕ Cancel
        // (remove slot) so the venue can drop an empty slot from a
        // multi-slot gig. Same handler the booked-slot delete uses;
        // for null artist_id, cancelSlotBooking routes through the
        // open-slot delete flow.
        const _opCancelHtml = (!isPast && !slotStarted && vType === 'venue')
          ? `<button onclick="window.cancelSlotBooking&&cancelSlotBooking(${data.id}, ${slot.id}, ${slot.slot_number}, null)"
              class="_gig-btn _gig-btn-xs _gig-btn-danger"
              title="Remove this slot from the gig">✕</button>`
          : '';
        rightHtml = `<div style="display:flex;align-items:center;gap:8px;">
          <span style="color:#22c55e;font-size:0.78rem;font-weight:700;background:rgba(34,197,94,0.12);padding:2px 10px;border-radius:10px;border:1px solid rgba(34,197,94,0.3);">Open</span>
          ${_opCancelHtml}
        </div>`;
        break;
      }

      default:
        rightHtml = isBooked
          ? `<span style="color:#22c55e;font-size:0.8rem;">${_esc(slot.artist_name||'Booked')}</span>`
          : `<span style="color:var(--text-muted, #8794a8);font-size:0.8rem;">Open</span>`;
    }
  }

  return `
    <div style="padding:10px 12px 10px 10px;background:${bgColor};border:1px solid ${borderColor};border-left:3px solid #a855f7;border-radius:6px;margin-bottom:6px;opacity:${opacity};">
      <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
        <span style="font-weight:700;color:#a855f7;font-size:0.85rem;letter-spacing:0.3px;">Slot ${slot.slot_number}</span>
        <span style="color:#cbd5e1;font-size:0.85rem;">${slotTime}</span>
        ${payHtml}
        <span style="flex:1;"></span>
        <div>${rightHtml}</div>
      </div>
      ${typeInfoHtml}
      ${extraHtml}
    </div>`;
}

/* ── Countersign block for venue ─────────────────────────────────────────── */
function _countersignBlock(slot, onCountersign, gigId) {
  const sigDate = slot.artist_sig_date
    ? parseUTC(slot.artist_sig_date).toLocaleDateString() : '';
  const contractBodyHtml = slot.contract_body
    ? `<div style="background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.08);border-radius:6px;padding:12px;max-height:200px;overflow-y:auto;margin-bottom:10px;font-size:0.8rem;line-height:1.7;color:var(--text);">${slot.contract_body}</div>`
    : '';
  // Per-contract DOM ids so multiple pending countersign blocks in the same
  // modal don't collide. data-countersign-block lets _doCountersign find
  // and replace just THIS slot's block on success while leaving siblings
  // intact (multi-slot gigs where the venue signs slots one at a time).
  return `
    <div data-countersign-block="${slot.contract_id}" style="margin-top:10px;padding:10px 12px;background:rgba(139,92,246,0.07);border:1px solid rgba(139,92,246,0.2);border-radius:6px;">
      ${contractBodyHtml}
      <div style="background:rgba(34,197,94,0.07);border:1px solid rgba(34,197,94,0.2);border-radius:6px;padding:8px;margin-bottom:10px;">
        <p style="margin:0;font-size:0.8rem;color:#22c55e;">
          ✓ Signed by <strong>${_esc(slot.artist_sig_name||'Artist')}</strong>${sigDate?' on '+sigDate:''}
        </p>
      </div>
      <label style="display:block;font-size:0.85rem;color:var(--text-muted, #8794a8);margin-bottom:6px;font-weight:600;">
        Your Full Legal Name (Countersignature)
      </label>
      <input type="text" id="modalCountersignName_${slot.contract_id}"
        placeholder="Type your full legal name"
        style="width:100%;padding:9px 12px;background:rgba(255,255,255,0.05);border:1px solid rgba(255,255,255,0.15);border-radius:6px;color:#fff;font-size:0.9rem;box-sizing:border-box;">
      <div style="margin-top:10px;display:flex;align-items:center;gap:10px;">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
          <button onclick="window._doCountersign && window._doCountersign(${slot.contract_id})"
            id="modalCountersignBtn_${slot.contract_id}"
            class="_gig-btn _gig-btn-sm _gig-btn-blue">
            Countersign & Confirm Booking
          </button>
          ${slot.artist_id ? `<button onclick="typeof openMessageModal==='function'&&openMessageModal(${parseInt(gigId,10)||0},${(window.jsAttr||JSON.stringify)(slot.artist_name||'Booked')},${parseInt(slot.artist_id,10)||0})"
            class="_gig-btn _gig-btn-sm _gig-btn-cyan">
            💬 Message Artist
          </button>` : ''}
        </div>
        <span id="modalCountersignStatus_${slot.contract_id}" style="font-size:0.82rem;"></span>
      </div>
    </div>`;
}

/* The per-gig contract upload, which had no handler at all.
 *
 * Found on 2026-11-21 by sweeping for `window.X(...)` calls that nothing
 * defines. The file input in the `venue_awaiting_contract` slot row calls
 * `window._uploadVenueGigPdf`, the venue calendar's own callback carries a
 * comment saying the work is "handled via _uploadVenueGigPdf", and the
 * endpoint POST /api/venues/{vid}/gigs/{gid}/upload-gig-pdf exists and
 * works -- with nothing in between. A venue in that state picked a PDF and
 * nothing happened, silently, because the call site guards with
 * `window._uploadVenueGigPdf &&`.
 *
 * Latent rather than reported: no slot is in `awaiting_venue_contract`
 * today. The blank-page deref on the artist calendar was latent for a day
 * before somebody hit it.
 *
 * Reports into `#venueGigPdfStatus`, the status div the markup already
 * renders under the button and which nothing has ever written to.
 */
window._uploadVenueGigPdf = async function (input, gigId, venueId) {
  const status = document.getElementById('venueGigPdfStatus');
  const say = (msg, color) => {
    if (status) {
      status.textContent = msg;
      status.style.color = color || 'var(--text-muted, #8794a8)';
    }
  };
  const file = input && input.files && input.files[0];
  if (!file) return;
  if (!/\.pdf$/i.test(file.name)) {
    say('That is not a PDF. Pick a .pdf file.', '#ef4444');
    input.value = '';
    return;
  }
  if (file.size > 10 * 1024 * 1024) {
    say('That PDF is over 10MB. Try a smaller export.', '#ef4444');
    input.value = '';
    return;
  }
  say('Uploading ' + file.name + '\u2026');
  input.disabled = true;
  try {
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetch(
      '/api/venues/' + (parseInt(venueId, 10) || 0) + '/gigs/'
        + (parseInt(gigId, 10) || 0) + '/upload-gig-pdf',
      { method: 'POST', credentials: 'include', body: fd });
    if (!res.ok) {
      /* FastAPI's own `detail`, not "upload failed": the endpoint refuses a
         gig in the wrong state and names the state it is in. */
      let detail = 'Upload failed (HTTP ' + res.status + ').';
      try {
        const j = await res.json();
        if (j && j.detail) detail = j.detail;
      } catch (e) { /* not JSON; keep the generic line */ }
      throw new Error(detail);
    }
    say('Uploaded. The artist has 24 hours to sign and send it back.',
        '#22c55e');
    /* The slot has moved to `pending_contract`, so this modal is now
       describing a state that no longer exists. */
    setTimeout(function () {
      if (typeof window._gmClose === 'function') window._gmClose();
      window.location.reload();
    }, 1400);
  } catch (e) {
    say((e && e.message) || 'Upload failed.', '#ef4444');
  } finally {
    input.disabled = false;
    input.value = '';
  }
};


/* ── Small helpers ────────────────────────────────────────────────────────── */
function _banner(color, title, body) {
  const colors = {
    red:    { bg: 'rgba(239,68,68,0.12)',   border: 'rgba(239,68,68,0.4)',   text: '#ef4444',  sub: '#fca5a5' },
    yellow: { bg: 'rgba(234,179,8,0.1)',    border: 'rgba(234,179,8,0.3)',   text: '#eab308',  sub: 'var(--text-muted, #8794a8)' },
    green:  { bg: 'rgba(34,197,94,0.12)',   border: 'rgba(34,197,94,0.5)',   text: '#22c55e',  sub: '#86efac' },
    purple: { bg: 'rgba(139,92,246,0.1)',   border: 'rgba(139,92,246,0.3)',  text: '#a78bfa',  sub: 'var(--text-muted, #8794a8)' },
  };
  const c = colors[color] || colors.yellow;
  return `<div style="margin-bottom:14px;padding:14px;background:${c.bg};border:1px solid ${c.border};border-radius:8px;">
    <p style="margin:0 0 4px;font-size:0.9rem;font-weight:700;color:${c.text};">${title}</p>
    <p style="margin:0;font-size:0.83rem;color:${c.sub};line-height:1.5;">${body}</p>
  </div>`;
}

/* "I'm Available" for the WHOLE DATE, in the footer beside Close.
 *
 * 2026-11-21, the owner: *"Artist Calendar, i am looking at Aztec Draft
 * Gig bubble and it shows Slot 1 'I'm Available' button, but Slot 2
 * doesn't have this button... OR, make the I'm Available button mean they
 * can play that day, either slot is fine... so instead of I'm Available
 * for specific spot, have the button next to Close button at the bottom.
 * yes?"*
 *
 * Yes, and it already MEANT the whole date -- it was only drawn in the
 * wrong place. `gig_waitlist` is UNIQUE(gig_id, artist_id), so an artist
 * is available for a DATE and cannot be available for one slot and not
 * another; the button was rendered on the first open slot's row
 * (`_isFirstOpen`) purely to avoid repeating it, which made it read as a
 * per-slot claim and left slot 2 looking closed. Moving it to the footer
 * says what the data has always said.
 *
 * The confusion the owner describes -- "i said i could play 7-9, but I
 * can't play 10-12, and the venue user put them in for that" -- is the
 * real risk of a per-date answer, and it is worth saying out loud: an act
 * that is only free early has no way to narrow this. The venue sees the
 * line-up it picked before anything is booked, and the artist still signs
 * a contract, so there is a door out; a per-slot availability would need
 * `slot_id` in that UNIQUE key, which is Phase 4's work. */
/* Inline-handler arguments go through the SHARED `jsAttr` from
 * security.js, never the HTML escaper.
 *
 * `esc()` turns `'` into `&#39;`, the browser decodes the attribute
 * BEFORE parsing the JS inside it, and the apostrophe comes back as a
 * bare quote that closes the string -- so a venue called "Joe's Bar"
 * gave a SyntaxError and a button that silently did nothing. security.js
 * calls this *"the recurring XSS sink across the codebase"* and has
 * carried the fix since May 2026; three local copies of it were the
 * wrong answer (CLAUDE.md: a local copy of a rule is correct exactly
 * until the real one is tightened). `jsAttr` INCLUDES its own quotes, so
 * it is used as the whole token: `fn(${jsAttr(name)})`, never
 * `fn('${jsAttr(name)}')`.
 */

/* What "I'm Available" promises, in the two states it has.
 *
 * 2026-12-02, the owner, about the bulk list: *"add hover text for 'I'm
 * Available' and different text for 'I'm Available' after the 'Filled'
 * icon that says 'This Gig is currently filled, but if you can play too,
 * mark it so the Venue knows if there is a cancellation or change.'"*
 *
 * TWO surfaces offer this gesture -- the gig modal's footer button and
 * `artist-availability-bulk.js`'s per-row button -- and the footer's
 * full-night wording was written the same afternoon. Exported rather than
 * duplicated for the reason most of CLAUDE.md is about: one button
 * described two ways is a drift nothing fails on, because a sentence is
 * not a code path.
 *
 * Here rather than in the bulk module because this file owns the gesture
 * (`_availabilityBtn`, `_gmMarkAvailable`) and is loaded on both pages
 * the modal appears on, while the bulk list is loaded on one of them.
 *
 * `full` is the fact, not the venue mode: at an `artist_books` venue
 * nothing calls this at all.
 */
/* "I can't play this one", for the two artist-facing surfaces that offer
 * it: this modal's footer and `artist-availability-bulk.js`'s rows.
 *
 * 2026-12-02, the owner: *"artists don't have a way to say 'I'm Not
 * Available', so nobody knows if the artist hasn't seen this date yet so
 * hasn't responded or they have but can't play. It would make sense that
 * we track this so we don't bug them later."*
 *
 * "CAN'T PLAY" IS THE ONLY NAME for this now. It was briefly called that
 * to avoid colliding with the footer's "Mark as Un-Available" (the
 * owner's 2026-11-21 label for taking back a yes), and the next day he
 * collapsed the two: *"Un-Available and 'Can't Play' are the same
 * thing."* So the withdraw button is retired, this is the one control for
 * "no", and the wording is the one the reminder email's own decline link
 * already used.
 */
/* "I can't play this one" / take that back, over the wire.
 *
 * HERE, not in `artist.book-gigs.js`. It lived there for an afternoon and
 * the footer's button was gated on `typeof window._abgSetUnavailable ===
 * 'function'` -- which meant that on an ANSWERED night, where the decline
 * is the only control the footer has, a stale or missing calendar script
 * left the act with no availability control at all. A dead end, which is
 * the exact failure `test_an_answered_night_is_never_a_dead_end` exists
 * to catch, reintroduced through a cross-file dependency rather than
 * through a disabled button. Caught by the jsdom harness, which loads
 * this module WITHOUT the calendar -- the configuration the bug needs.
 *
 * The calendar refresh stays optional and guarded: it is a nicety on the
 * artist page and absent everywhere else.
 */
function _viewerForCantPlay() {
  /* The act this modal is about. `_gmCantPlayViewer` is stamped by
     `_availabilityBtn` as it renders the button, which is the only place
     that knows it -- falling back to the URL for the artist calendar.
     NOT resolved server-side from the session: `/api/showcases` has
     already taught this repo what happens when an endpoint guesses which
     of a user's acts is meant (CLAUDE.md). */
  const v = parseInt(window._gmCantPlayViewer, 10) || 0;
  if (v) return v;
  try {
    return parseInt(new URLSearchParams(window.location.search)
      .get('artist_id'), 10) || 0;
  } catch (_) { return 0; }
}

window.gfSetUnavailable = async function (gigId, artistId, on) {
  const gid = parseInt(gigId, 10) || 0;
  const aid = parseInt(artistId, 10) || 0;
  if (!gid || !aid) return { ok: false, message: 'No artist selected.' };
  try {
    const r = await fetch('/api/gigs/' + gid + '/unavailable?artist_id=' + aid,
                          { method: on ? 'POST' : 'DELETE',
                            credentials: 'include' });
    let body = null;
    try { body = await r.json(); } catch (_) { body = null; }
    if (!r.ok) {
      /* The SERVER's own sentence. Each refusal names the control that
         would work instead ("cancel your slot from the gig itself",
         "decline that offer"), and a generic "could not save" would send
         the act looking for a button already on screen. */
      return { ok: false,
               message: (body && body.detail) || 'Could not save that.' };
    }
    if (typeof window.loadArtistAvailability === 'function') {
      try { await window.loadArtistAvailability(); } catch (_) {}
    }
    if (typeof window.renderCalendar === 'function') {
      try { window.renderCalendar(); } catch (_) {}
    }
    return { ok: true, body: body };
  } catch (e) {
    return { ok: false, message: (e && e.message) || 'Could not save that.' };
  }
};

/* Declared at module scope: an inline `onclick` fires against `window`,
 * and a `window.x =` nested in a render function exists only after that
 * function has run (2026-11-23, the two dead invite buttons). */
window._gmCantPlay = async function (gigId, on) {
  const say = (msg, color) => {
    const s = document.getElementById('gigRosterStatus')
              || document.getElementById('gmCantPlayDateBtn');
    if (s && s.id === 'gigRosterStatus') {
      s.textContent = msg; s.style.color = color || '';
    } else if (typeof window.showAlert === 'function') {
      window.showAlert(msg);
    }
  };
  /* `gmCantPlayDateBtn`, NOT `gmCantPlayBtn` -- that id belongs to the
     REAFFIRM arm's "No, Can't play now" button (2026-11-23). The two
     arms are mutually exclusive so the document never holds both, and
     this would still have found the wrong one the moment that changed.
     An element id belongs to one control (CLAUDE.md). */
  const btn = document.getElementById('gmCantPlayDateBtn');
  if (btn) btn.disabled = true;
  let res = null;
  try {
    res = await window.gfSetUnavailable(gigId, _viewerForCantPlay(),
                                        !!Number(on));
  } finally {
    if (btn) btn.disabled = false;
  }
  if (res && !res.ok) {
    /* The SERVER's own sentence: each refusal names the control that
       would work instead ("cancel your slot from the gig itself",
       "decline that offer"), and a generic failure would send the act
       hunting for a button already on screen. */
    say(res.message || 'Could not save that.', '#ef4444');
    return;
  }
  /* Re-open so every arm of the footer reflects the new state -- the
     availability button's own label changes with it. */
  if (typeof window._gmReopen === 'function') window._gmReopen();
};

window.gfCantPlayTitle = function () {
  /* ONE SENTENCE. It took a `lit` argument for a day, for a "press again
     to clear" state that no surface draws any more -- both of them show
     only the answer you have NOT given (2026-12-02). An unexercised
     branch reads as the thing holding the feature up, which is why it is
     gone rather than kept against a future caller. */
  return 'Tell this venue you cannot play this date. It stops asking you '
    + 'about this night, and your silence stops being mistaken for not '
    + 'having looked at it.';
};

/* window.gfProFeeNote(proFee, slots, isVenueView)
 *
 * The venue's public performance license recovery, as the one sentence
 * every surface says about it. ONE speller for the same reason
 * `billing_mode.disclosure` is one: this fact also reaches the booking
 * email, the signed contract and both Payments tabs, and a venue deducting
 * one figure while four surfaces describe it four ways is exactly the drift
 * those shared spellers exist to end.
 *
 * Returns null when there is nothing to say, which the caller must render
 * as NOTHING -- a "$0.00 licensing" line invents a charge.
 *
 * THREE SHAPES, and the third is the one a careless version drops.
 *   * a figure, when the slots carry one: the act sees exactly what comes
 *     off, and on a multi-slot night the range, because an opener at $60
 *     and a headliner at $400 cap differently.
 *   * the venue's own wording, which is about recovering rather than losing.
 *   * NO per-slot figure at all -- a night nobody has priced, or a door
 *     deal, where the pay is not known until the receipts are in. The
 *     deduction is still real, so it names the share and says where it
 *     lands. Rendering nothing here would be a silent omission on exactly
 *     the nights whose pay is least predictable.
 */
window.gfProFeeNote = function (proFee, slots, isVenueView) {
  if (!proFee) return null;
  var money = function (c) {
    return '$' + ((Number(c) || 0) / 100).toLocaleString(
      'en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  };
  var label = proFee.label || 'Public performance licensing';
  var cap = parseInt(proFee.cap_pct, 10) || 25;
  var acts = parseInt(proFee.acts, 10) || 1;
  var who = proFee.venue_name || 'The venue';
  /* Collected off the slots rather than recomputed: the server already
     applied the cap per slot, and a second implementation of that
     arithmetic here would be a second thing to keep in step. */
  var amounts = (slots || [])
    .map(function (s) { return parseInt(s && s.pro_deduction_cents, 10) || 0; })
    .filter(function (c) { return c > 0; });
  var lo = amounts.length ? Math.min.apply(null, amounts) : 0;
  var hi = amounts.length ? Math.max.apply(null, amounts) : 0;
  var amountText = !amounts.length ? ''
    : (lo === hi ? money(lo) : money(lo) + '\u2013' + money(hi));

  var splitPart = acts > 1
    ? ' The license covers the night, so ' + money(proFee.per_act_cents * acts)
      + ' is split between the ' + acts + ' acts on it.'
    : '';
  var capPart = ' It never takes more than ' + cap + '% of an act\'s pay for '
    + 'a slot.';

  if (isVenueView) {
    return {
      label: label,
      line: amountText
        ? 'You recover ' + amountText + ' per act from this night\'s pay'
        : 'You recover up to ' + money(proFee.per_act_cents)
          + ' per act once this night is priced',
      hover: 'Your public performance license fees are being recovered from '
        + 'artist pay, which you set in Settings \u2192 Licensing.' + splitPart
        /* It does NOT say the contract states it. A venue may not use
           one -- `preview_auto_contract` is opt-in and plenty of nights
           are booked without a document -- so the claim was false for
           exactly the venues that read it (2026-12-23, the owner:
           *"if venue doesn't use contracts this doesn't work. just take
           this out"*). Where there IS a contract, `pro_license.
           contract_clause` still puts the figure in it; what is removed
           is the promise, not the clause. */
        + capPart + ' The act is told before it books.'
    };
  }
  return {
    label: label,
    line: amountText
      ? who + ' takes ' + amountText + ' out of your pay for this booking'
      : who + ' takes up to ' + money(proFee.per_act_cents)
        + ' out of your pay for this booking',
    hover: who + ' recovers part of its public performance license fees '
      + '(ASCAP, BMI and the like) from what it pays acts.' + splitPart
      + capPart + (amountText ? '' : ' The exact figure is set once your pay '
        + 'for the night is.')
      /* The Payments tab is always there; a contract may not be. See the
         venue arm above. */
      + ' It is shown on your Payments tab, and keeping those licenses is '
      + 'still the venue\'s own responsibility.'
  };
};

window.gfAvailabilityTitle = function (full, multi) {
  if (full) {
    return 'This date is currently filled \u2014 but if you could play it '
      + 'too, mark it so the venue knows, in case of a cancellation or '
      + 'change. Nothing is booked and nobody is emailed.';
  }
  return 'Tell this venue you can play this date'
    + (multi ? ' \u2014 any of its sets' : '')
    + '. They choose who plays; nothing is booked and nobody is emailed '
    + 'yet.';
};

/* Has THIS viewer told the venue it cannot play this night?
 *
 * Read from the calendar's own set rather than from `modal-data`, which
 * does not carry it, and declared ONCE because two readers of the same
 * global drift: the footer decides which button to draw from it and the
 * body decides whether to say so, and a modal showing a lone "I'm
 * Available" with no sentence above it is indistinguishable from a blank
 * slate -- which is the bug this helper was extracted to close.
 *
 * Absent (the venue page, or a modal opened before the feed landed) it
 * reads FALSE, which is the honest degradation in both directions: the
 * footer offers both buttons and the body says nothing, rather than
 * announcing an answer the act may not have given. Pressing either is
 * idempotent. */
function _declinedHere(data) {
  return !!(window._myUnavailableGigIds
            && window._myUnavailableGigIds.has(parseInt(data.id, 10)));
}

function _availabilityBtn(data) {
  const openBookable = (data.slots || []).filter(
    s => s.relationship === 'open_bookable');
  /* 2026-11-21, the owner: *"artist clicks 'I'm Available This Date', and
   * nothing happens. Clicked it twice, something happened, then the modal
   * just sits there."*
   *
   * It read `waitlist_status.on_waitlist`, which is the CANCELLATION queue
   * and never contains an availability row: `modal-data` selects it with
   * `source IS NULL OR source = 'cancellation'` and this row is written
   * `source='availability'`. So the POST landed, the modal re-opened, and
   * the button came back identical -- the flicker is the "something
   * happened" on the second click. `availability_status` is the right
   * answer to the right question; `on_waitlist` is kept as a fallback for
   * a cached older modal-data payload. */
  const _av = data.availability_status || {};
  const already = !!(_av.declared || (data.waitlist_status || {}).on_waitlist);
  /* The THIRD state. `_declinedHere` is the one reader -- the banner in
     the body asks it too, and the footer drawing a lone "I'm Available"
     while the body says nothing was the whole of the 12-04 report. */
  const _declined = _declinedHere(data);
  /* The venue changed this night after the act answered, so the answer
   * on file is about a different night (2026-11-23). Until they answer
   * again `finalize` refuses the pick, so the modal has to ASK -- a
   * greyed-out "you responded" here would leave the act unable to
   * resolve a state that is blocking the venue. */
  const _needsReaffirm = already && !!_av.needs_reaffirm;
  const multi = openBookable.length > 1;
  /* The no-open-slots guard applies to the OFFER, never to the withdrawal.
     It used to sit at the top of this function, which meant a venue that
     filled every slot with other acts left this artist still on its
     availability list, still told "you responded you can play" by the
     banner, and with no button to take it back -- the one state where
     getting out matters most, since the night is gone. */
  /* A FULL night still takes availability at a hand-booking venue
     (2026-12-02). `join_waitlist`'s `venue_books` branch says it in its
     own comment -- *"availability is the point here, so the booked/open
     distinction does not apply"* -- and it checks only cancelled, past
     and suspended. So the guard that mattered is the one below it, and
     this one was turning the only control the night has into nothing:
     the slot rows say "Booked", the waitlist control is gone in this
     mode, and the footer went empty.

     Still guarded for an `artist_books` venue, where an act with no open
     slot to claim genuinely has nothing to press -- this function is
     only called when `venue_books` is set, so the test is belt rather
     than branch, and it keeps the function honest if that ever changes. */
  if (!already && !openBookable.length && !data.venue_books) return '';
  /* The roster gate, asked of the SERVER (2026-12-03). A hand-booking
     venue refuses availability from an act that is not on its approved
     list, and since `roster_only_sql` stopped hiding those dates the act
     can now open this modal -- so offering the button would be a dead
     button, which is how the identical shape was reported on 11-25.
     `_banner` above says why, and the Ask button is the live control.

     Gated on `!already` and not unconditionally: the WITHDRAWAL has no
     roster gate (`withdraw_availability` checks access and nothing
     else), and an act whose approval was revoked while it held a live
     availability row is exactly who needs the way out -- taking the
     control away there would leave it on the venue's picking list with
     no means of getting off. */
  if (data.availability_block && !already) return '';
  const gigId = parseInt(data.id, 10) || 0;
  const viewerId = parseInt(data.viewer_id, 10) || 0;
  if (_needsReaffirm) {
    /* Two buttons, both plain words: the owner is color-blind, so green
       and red carry nothing on their own here. */
    return `<button class="_gig-btn _gig-btn-primary" id="gmStillAvailBtn"
      title="Confirm you can still play this date now the venue has changed it."
      onclick="window._gmReaffirm(${gigId},${viewerId},1)">
      I'm Still Available
    </button>
    <button class="_gig-btn _gig-btn-danger" id="gmCantPlayBtn"
      title="Tell the venue the change does not work for you. You come off this date and they are told, so they can pick somebody else."
      onclick="window._gmReaffirm(${gigId},${viewerId},0)">
      No, Can't play now
    </button>`;
  }
  /* The decline, beside whichever availability control this state shows.
     Unconditional: `gfSetUnavailable` lives in THIS file, so there is no
     other script to be missing. It was gated on the calendar's global for
     an afternoon, and on an answered night -- where this is the only
     control the footer has -- that gate was a dead end. */
  window._gmCantPlayViewer = viewerId;
  const _cantPlay = `<button class="_gig-btn _gig-btn-red"
      id="gmCantPlayDateBtn"
      title="${_esc(window.gfCantPlayTitle())}"
      onclick="window._gmCantPlay(${gigId},1)">
      Can’t Play
    </button>`;
  /* BUILT ONCE and returned by two arms -- the blank slate and the
     declined state both offer it, and writing the tag twice gave two
     `_gmMarkAvailable(` call sites for one gesture.
     `test_the_artist_modal_is_told_which_mode_it_is_in` counts them, on
     the rule that there is one answer per (gig, artist) and one button
     should give it, and caught the duplicate the same afternoon it
     appeared.

     The night may already be full, and the tooltip must not imply a set
     is going spare: a hand-booking venue picks from this list, so an
     answer on a booked night is the fallback it reads when somebody
     cancels. From `gfAvailabilityTitle`, which the bulk list reads too. */
  const _offer = `<button class="_gig-btn _gig-btn-green"
    title="${_esc(window.gfAvailabilityTitle(!openBookable.length, multi))}"
    onclick="window._gmMarkAvailable(${gigId},${viewerId},${jsAttr(data.date || '')})">
    I'm Available${multi ? ' This Date' : ''}
  </button>`;

  /* ONLY THE OTHER ANSWER (2026-12-02). The owner, counting the footer
     on a booked night: *"the Gig Details modal has 5 butons across bottom
     and the 'Mark as Un-Available' button doesn't fit. Let's simplify
     this and if new gig, artist hasn't responded have 'I'm Available' and
     'Can't Play' buttons. If artist clicks 'I'm Available', just show the
     'Can't Play' button, no need for 'Un-Available'. If they click
     'Can't Play', only show the 'I'm Available' button... since we start
     with a blank slate, no response from artist says they haven't seen
     this gig yet. Un-Available and 'Can't Play' are the same thing."*

     That last sentence RETIRES `Mark as Un-Available`, which was his own
     label from 2026-11-21 (*"turn it into a RED 'Mark as Un-Available
     Now'"*) and had `tests/test_gig_modal_buttons.py` written to pin it.
     An owner decision reversing an owner decision, so those checks are
     repointed rather than worked around.

     Two states after the first answer, never three on screen: the button
     shown is the answer you have NOT given, and the state you are in is
     said in words by the banner in the body and by the row note in the
     bulk list. One consequence worth knowing -- there is no longer a way
     back to "said nothing" from the UI. `DELETE /api/gigs/{id}/unavailable`
     and `DELETE /api/gigs/{id}/availability` both still do it, so the
     middle state is reachable by the API and by the email links; it is
     only the third button that is gone. */
  if (already) {
    return _cantPlay;
  }
  if (_declined) {
    /* Pressing this clears the decline as well as declaring the
       availability -- `join_waitlist` calls `clear_decline`
       unconditionally, which is what keeps the two answers exclusive in
       this direction. Without it the act would hold both. */
    return _offer;
  }
  /* NEITHER ANSWER GIVEN: both buttons, which is the blank slate the
     owner's model starts from -- *"no response from artist says they
     haven't seen this gig yet"*. */
  return _offer + _cantPlay;
}

/* The act's answer to a changed night, from inside the modal.
 *
 * Same decision as the email's two links -- `venue_lineup.reaffirm` owns
 * the rules and both doors are thin. Declared at module scope, not inside
 * a renderer: an inline `onclick` fires against `window`, and a
 * column-0 assignment nested in a render function is defined only after
 * that function has run (2026-11-23, the two dead invite buttons).
 */
window._gmReaffirm = async function (gigId, artistId, stillOk) {
  const still = !!Number(stillOk);
  try {
    const res = await fetch(
      `/api/gigs/${gigId}/availability/reaffirm?artist_id=${artistId}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ still_available: still })
      });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.detail || ('HTTP ' + res.status));
    try { window._gmClose && window._gmClose(); } catch (e) {}
    const vm = document.getElementById('gigModal');
    if (vm) vm.classList.add('hidden');
    if (window.showSuccessModal) {
      window.showSuccessModal(still ? 'Still Available' : 'Thanks for telling them',
                              body.message || 'Saved.');
    }
    /* Repaint: the bubble's own state changed either way -- the pick is
       live again, or the night is back to Open. */
    if (typeof window._abgRefreshCalendar === 'function') {
      try { await window._abgRefreshCalendar(); } catch (e) {}
    } else if (typeof window.location !== 'undefined') {
      window.location.reload();
    }
  } catch (e) {
    if (window.showErrorModal) {
      window.showErrorModal('Could not save that', String(e.message || e));
    }
  }
};

/* The venue's own roster for one night: who answered, and who it has
 * picked so far.
 *
 * 2026-11-21, the owner: *"i suppose clicking the gig bubble should also
 * show the current results of the gig, like our waitlist view, so user can
 * get an idea of who has responded and is available. The Line-up tab, not
 * sure how this is gonna work with 50 gigs etc... need to think about how
 * the user can easily bounce around days and select/deselect artist from
 * show to show..."*
 *
 * That second sentence is why Pick / Unpick live HERE and not only on the
 * Line-up tab. The venue already navigates by day -- it clicked a bubble to
 * get here -- so the calendar is the day-to-day navigation the tab would
 * otherwise have to invent for fifty gigs. The tab stays the across-the-
 * calendar view and the one place Finalize is pressed; this is the per-night
 * decision, taken where the venue is already looking.
 *
 * Picking sends NOTHING. That is the whole point of Phase 3's middle state
 * and it is said on the panel, because a button that looks like Book is the
 * one thing this venue asked not to have.
 */
/* 2026-11-21, the owner: *"how many do we show on this modal at a time
 * before page scrolling? im thinking 20 should be enough, but have a show
 * more button below it that shows an additional 10 artists, keep it all on
 * one modal."*
 *
 * Kept per GIG, not per render. Pick and Unpick both re-open the modal from
 * a fresh read -- deliberately, so the panel, the slot rows and the footer
 * cannot disagree -- and a count reset on every render would send a venue
 * that had expanded to forty acts back to twenty every time it picked one.
 * Changing gig DOES reset it: a different night is a different question.
 */
const _ROSTER_FIRST = 20;
const _ROSTER_MORE  = 10;
let _rosterShown = _ROSTER_FIRST;
let _rosterShownGig = null;
let _rosterData = null;

/* The shared row rules (`gf-lineup-row.js`), which the Line-up tab calls
 * too. Resolved through a function rather than captured at load, because
 * this module and that one are separate <script> tags and nothing promises
 * an order; and NOT given a local fallback, because a second copy of these
 * rules is the exact drift this file was split to end (CLAUDE.md: a local
 * copy of a rule is correct until the real one is tightened).
 *
 * Absent, the panel throws rather than quietly rendering a row with no
 * controls -- which is the failure the owner already read once as the
 * buttons having been taken away.
 */
function _R() {
  if (!window.gfLineupRow) {
    throw new Error('gf-lineup-row.js is not loaded on this page.');
  }
  return window.gfLineupRow;
}

/* What this night already has OUT, above the list of who answered.
 *
 * 2026-11-24, the owner, straight after pressing Send Offers for This
 * Night: *"the upper part of the Edit Gig modal only shows 'Available for
 * this date / No act has marked itself available for this date yet'... the
 * user should now be told they have an offer out to Test Artist New, they
 * have 1 week or whatever was selected to respond, maybe a countdown, how
 * many days left, etc... There should be a revoke offer, etc... AND, the
 * availability list should still be shown so user can always see who is in
 * line for this gig"*.
 *
 * He was reading a screen that was true of its own query and false about
 * the night. `finalize` moves the picked row to `source='hold'` and
 * `roster_for_gig` selects `source='availability'` -- rightly, a finalized
 * act is past answering -- so the one act on that night left the only
 * panel the night has, and the empty state then said nobody had answered.
 *
 * It renders ABOVE the roster and the roster still renders under it: an
 * offer is the thing the venue is waiting on, and who else is in line is
 * what it needs if the answer is no. And it renders in the EMPTY-roster
 * branch too, which is the case that produced the report.
 */

/* An artist's decline note, as a row of its own.
 *
 * ONE speller for both venue surfaces -- the gig modal's offers block and
 * `venue-lineup.js`'s board row -- because two copies of a quoted
 * sentence is how the two screens come to attribute it differently.
 * Returns '' when there is no note, so a caller can concatenate it
 * unconditionally.
 *
 * `flex-basis:100%` puts it on its own line inside the row's flex
 * wrapper rather than squeezing it beside the status chip, and
 * `overflow-wrap:anywhere` because this is free text a person typed and
 * a long unbroken token would otherwise widen the panel.
 */
function _offerDeclineNote(o) {
  const why = String((o && o.decline_reason) || '').trim();
  if (!why) return '';
  return `<div style="flex-basis:100%;margin:2px 0 0;font-size:0.74rem;
      line-height:1.5;color:var(--text-muted,#8794a8);
      overflow-wrap:anywhere;white-space:pre-wrap;">\u201c${_esc(why)}\u201d</div>`;
}
window.gfOfferDeclineNote = _offerDeclineNote;


function _offersBlock(data) {
  const offers = data.availability_offers || [];
  if (!offers.length) return '';
  const T = _R().TEXT;
  const R = _R();
  const gigId = parseInt(data.id, 10) || 0;
  const venueId = parseInt(data.venue_id, 10) || 0;

  const out = offers.filter(o => o.state === 'out');
  /* ACCEPTED is deliberately not here any more (2026-12-03). The roster
     below now lists every act that is ON this night, booked by whatever
     door, and names the slot -- so an "Accepted" line up here is the
     same booking said twice, in two colours, which reads as two
     bookings. A decline and a no-answer stay, because those are facts
     the roster cannot carry: the act is not on the night and the venue
     needs to know it already asked. */
  const done = offers.filter(o => o.state !== 'out' && o.state !== 'accepted');
  /* A night whose every offer was accepted leaves both lists empty, and
     an empty amber card with a heading and nothing under it reads as a
     rendering fault. */
  if (!out.length && !done.length) return '';

  const _slotBit = (o) => o.slot_number
    ? R.slotSentence({ slot_number: o.slot_number, start_time: o.slot_start })
    : '';

  let h = `<div id="gmOffersBlock" style="border:1px solid rgba(245,158,11,0.4);background:rgba(245,158,11,0.07);border-radius:8px;padding:10px 12px;margin:0 0 12px 0;">
    <div style="display:flex;align-items:baseline;gap:8px;flex-wrap:wrap;margin-bottom:6px;">
      <div style="font-size:0.78rem;font-weight:700;color:#fcd34d;" title="${_esc(T.offerOutTitle)}">
        ${_esc(T.offerOutHeading)}${out.length > 1 ? ` · ${out.length}` : ''}
      </div>
      <div style="font-size:0.72rem;color:var(--text-muted,#64748b);">
        accepting is what books them
      </div>
    </div>`;

  for (const o of out) {
    const aid = parseInt(o.artist_id, 10) || 0;
    /* The clock comes from the server (`hours_left`, computed in UTC
       there), never from the browser: a venue reading this in another
       timezone must see the same number of days left. */
    const left = R.fmtRemaining(o.hours_left);
    const urgent = R.offerUrgent(o.hours_left);
    const slot = _slotBit(o);
    h += `<div class="_gm-offer-row" data-artist-id="${aid}"
        style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:6px 0;border-top:1px solid rgba(255,255,255,0.06);">
      <div style="flex:1;min-width:150px;">
        <div style="font-size:0.8rem;font-weight:700;color:var(--text-primary);">${_esc(o.artist_name)}</div>
        <div style="font-size:0.7rem;color:var(--text-muted,#64748b);">
          ${slot ? _esc(slot) + ' · ' : ''}<span style="color:${urgent ? '#f87171' : 'inherit'};font-weight:${urgent ? '700' : '400'};">${_esc(left)}</span>${o.reminder_sent ? ' · ' + _esc(T.offerReminderNote) : ''}
        </div>
        ${o.picked_unavailable ? `<div style="font-size:0.7rem;color:#fca5a5;margin-top:2px;">${_esc(T.offerDeadNote(o.picked_unavailable))}</div>` : ''}
      </div>
      <button class="_gig-btn _gig-btn-sm _gig-btn-ghost"
        title="${_esc(T.revokeTitle)}"
        onclick="window._gmRevokeOffer(${venueId},${gigId},${aid},${jsAttr(o.artist_name || '')})">${_esc(T.revokeLabel)}</button>
    </div>`;
  }

  /* Answers, kept on the panel rather than disappearing. A decline is the
     fact that decides what the venue does next, and the hold panel that
     used to be the only place showing it does not render for a line-up
     offer any more. */
  for (const o of done) {
    const label = o.state === 'accepted' ? T.offerAcceptedLabel
      : o.state === 'declined' ? T.offerDeclinedLabel
      : T.offerExpiredLabel;
    const color = o.state === 'accepted' ? '#22c55e' : '#f87171';
    const slot = _slotBit(o);
    const aid = parseInt(o.artist_id, 10) || 0;
    /* An answered offer is otherwise a dead end: `pick` refuses a row
       that is no longer an availability and `invite_to_slot` cannot see
       one at all, so the night could never be offered to that act again.
       Not offered on an ACCEPTED one -- they are on the line-up. */
    const again = (o.state === 'declined' || o.state === 'expired')
      ? `<button class="_gig-btn _gig-btn-sm _gig-btn-ghost"
            title="${_esc(T.reopenTitle)}"
            onclick="window._gmReopenOffer(${venueId},${gigId},${aid},${jsAttr(o.artist_name || '')})">${_esc(T.reopenLabel)}</button>`
      : '';
    /* WHY they said no, in their own words (2026-12-07). Quoted and
       attributed, so it reads as the act's sentence rather than ours --
       and on its own line, because it is the thing on this row that
       decides what the venue does next. Only ever present on a decline;
       `offers_for_gig` blanks it for every other state. */
    const why = _offerDeclineNote(o);
    h += `<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:5px 0;border-top:1px solid rgba(255,255,255,0.06);opacity:0.85;">
      <div style="flex:1;min-width:150px;font-size:0.78rem;color:var(--text-primary);">
        ${_esc(o.artist_name)}${slot ? `<span style="color:var(--text-muted,#64748b);font-weight:400;"> · ${_esc(slot)}</span>` : ''}
      </div>
      <div style="font-size:0.72rem;font-weight:700;color:${color};">${_esc(label)}</div>
      ${again}
      ${why}
    </div>`;
  }
  h += '</div>';
  return h;
}

/* Taking an offer back, with the one confirmation it needs.
 *
 * Declared at module scope for the reason the two dead invite buttons
 * taught (2026-11-23): an inline `onclick` fires against `window`, and a
 * `window.x = ...` nested inside a render function exists only after that
 * function has run.
 */
window._gmRevokeOffer = function (venueId, gigId, artistId, name) {
  const T = _R().TEXT;
  const act = name || 'that act';
  /* `showConfirm` is the site's own modal and takes CALLBACKS -- there is
     no `gfModal.confirm` on this platform, and an `await` on one would
     have withdrawn a real offer on the first click with no confirmation
     at all. Same shape as `_gmInvite`, the `window.confirm` fallback
     included, because the alternative to a missing helper is no
     confirmation on something the act is emailed about. */
  if (typeof window.showConfirm === 'function') {
    window.showConfirm(
      T.revokeConfirmTitle,
      'Take back the offer to ' + act + '? ' + T.revokeConfirmNote,
      () => _gmRevokeNow(venueId, gigId, artistId, act), null,
      { tone: 'warning', confirmLabel: T.revokeLabel,
        cancelLabel: 'Leave It Out' });
    return;
  }
  if (window.confirm('Take back the offer to ' + act + '?')) {
    _gmRevokeNow(venueId, gigId, artistId, act);
  }
};

/* Put an answered offer back on the board. No confirmation: it sends
   nothing, tells the act nothing, and the venue can simply not send
   again -- a dialog in front of a reversible, silent step is noise. */
window._gmReopenOffer = async function (venueId, gigId, artistId, name) {
  const act = name || 'that act';
  const say = (msg, color) => {
    const s = document.getElementById('gigRosterStatus');
    if (s) { s.textContent = msg; s.style.color = color || ''; }
  };
  say('Putting ' + act + ' back on this date\u2026');
  try {
    const res = await fetch('/api/venues/' + (parseInt(venueId, 10) || 0)
                            + '/lineup/reopen-offer', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ gig_id: parseInt(gigId, 10) || 0,
                             artist_id: parseInt(artistId, 10) || 0 })
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.detail || ('HTTP ' + res.status));
    /* Mount first, message after -- the re-render replaces
       `#gigRosterStatus`, so a message written before it is wiped by it
       (the same order `_gmRosterPost` had to learn). */
    if (_rosterMount && _rosterMount.el
        && document.body.contains(_rosterMount.el)) {
      await window._gmMountVenueRoster(_rosterMount.el, _rosterMount.gigId,
                                       _rosterMount.venueId, true);
      try {
        if (typeof window.invalidateGigs === 'function') window.invalidateGigs();
        if (typeof window.renderCalendar === 'function') window.renderCalendar();
      } catch (_e) { /* saved already; a repaint is not worth an error */ }
      say(body.message || (act + ' is back on this date.'), '#22c55e');
      return;
    }
    if (typeof window._gmReopen === 'function') { window._gmReopen(); return; }
    say(body.message || (act + ' is back on this date.'), '#22c55e');
  } catch (e) {
    say((e && e.message) || 'Could not do that.', '#ef4444');
  }
};

async function _gmRevokeNow(venueId, gigId, artistId, act) {
  /* FIRST, before the await, and for two reasons.
   *
   * `gf-modals` keeps a dialog OPEN when the button handler returns a
   * Promise and makes the HANDLER responsible for closing it. This one is
   * async and closed nothing, so "Take This Offer Back?" sat there after
   * the click while the withdrawal went through behind it -- reported
   * 2026-11-25 as *"popup was clicked but didnt go away so dont know if it
   * worked"*, and the journal shows what that costs: a 200, then a second
   * POST seven seconds later answered 404. The venue pressed again.
   *
   * And `say` writes into `#gigRosterStatus`, which is in the panel BEHIND
   * the confirmation -- so every word this function says, success and
   * failure alike, was being written somewhere the venue could not see.
   * Same fix, same order, same reasoning as `_gmUnmarkAvailable`. */
  if (typeof window.closeAllModals === 'function') {
    try { window.closeAllModals(); } catch (_e) { /* nothing on the stack */ }
  }
  const say = (msg, color) => {
    const s = document.getElementById('gigRosterStatus');
    if (s) { s.textContent = msg; s.style.color = color || ''; }
  };
  say('Withdrawing the offer to ' + act + '…');
  try {
    const res = await fetch('/api/venues/' + (parseInt(venueId, 10) || 0)
                            + '/lineup/revoke-offer', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ gig_id: parseInt(gigId, 10) || 0,
                             artist_id: parseInt(artistId, 10) || 0 })
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.detail || ('HTTP ' + res.status));
    /* A fresh read, not a local edit: the act goes back into the roster
       as a pick, the slot reopens and the night may stop being held --
       three things this panel shows and would otherwise have to guess
       at. And the mount FIRST, exactly as `_gmRosterPost` does: the
       venue calendar's edit form has no `_gmReopen`, so a handler that
       only tried that one would leave the panel showing a withdrawn
       offer with the countdown still running -- the work lands, nothing
       changes, and the venue presses again.
 
       Repaint order: mount, then `say`, because the re-render replaces
       `#gigRosterStatus` and a message written before it is wiped by
       it. `say` resolves the element at call time. */
    if (_rosterMount && _rosterMount.el
        && document.body.contains(_rosterMount.el)) {
      await window._gmMountVenueRoster(_rosterMount.el, _rosterMount.gigId,
                                       _rosterMount.venueId, true);
      try {
        if (typeof window.invalidateGigs === 'function') window.invalidateGigs();
        if (typeof window.renderCalendar === 'function') window.renderCalendar();
      } catch (_e) { /* the revoke is saved; a repaint is not worth an error */ }
      say(body.message || ('Offer to ' + act + ' withdrawn.'), '#22c55e');
      return;
    }
    if (typeof window._gmReopen === 'function') { window._gmReopen(); return; }
    if (typeof window._abgRefreshCalendar === 'function') {
      try { await window._abgRefreshCalendar(); } catch (e) {}
    }
    say(body.message || ('Offer to ' + act + ' withdrawn.'), '#22c55e');
  } catch (e) {
    say((e && e.message) || 'Could not withdraw that offer.', '#ef4444');
  }
}

/* What the row rules need to know about the NIGHT rather than the act.
 *
 * `nightFull` is the difference between "nothing here fits this act"
 * and "there is nothing here" (2026-12-03). Read off `data.slots`,
 * which the modal already has -- no feed change, and so no second
 * definition of the fact on the server.
 *
 * `nightFull` deliberately asks whether any slot is OPEN, not whether
 * every slot is booked: a cancelled slot is not somewhere an act can be
 * picked either, and the sentence is about what the venue can do next.
 * A legacy gig with no slot rows at all is NOT full -- its single slot
 * lives on `gigs` -- so the empty case answers false.
 */
function _pickOpts(data) {
  const slots = (data && data.slots) || [];
  return {
    nightFull: slots.length > 0
      && !slots.some(sl => String(sl.status || '') === 'open')
  };
}

function _availabilityRoster(data, vType) {
  if (vType !== 'venue' || !data.venue_books) return '';
  const roster = data.availability_roster || [];
  const gigId = parseInt(data.id, 10) || 0;
  const venueId = parseInt(data.venue_id, 10) || 0;

  /* Before the empty-state return below, so moving to a night nobody has
     answered still clears a count left over from a busy one. */
  if (_rosterShownGig !== gigId) {
    _rosterShownGig = gigId;
    _rosterShown = _ROSTER_FIRST;
  }
  _rosterData = data;
  /* AFTER `_rosterData`, deliberately. The draft return below used to
     sit at the top of this function, which skipped the three lines
     above -- so opening a published night and then a draft left
     `_rosterData` and the paging counters pointing at the PREVIOUS gig,
     and every handler that reads them (`_gmAskArtists`, `_gmNudge`,
     Show More, the offer buttons) would have acted on the wrong night.
     None of them is reachable from a draft's modal today, since the
     panel they live in is gone -- which is exactly why this was worth
     moving rather than leaving: the hazard is invisible until somebody
     adds a control, and it was caught by a suite calling one of those
     handlers directly as a belt. */
  /* A DRAFT SHOWS NOTHING HERE (2026-12-04, the owner: *"On Draft Gig
     modal also remove the button 'Search For New Artists', and remove the
     'Available For This Date' section at the top, again, nobody sees this
     gig so there won't be any artists listed anyway."*)
  
     He is right about the mechanism and about the consequence. Nobody can
     be available on an unpublished date -- `declare_availability` calls
     `block_if_draft` -- so `availability_roster` is necessarily empty,
     and the panel rendered a heading, an explanation of why it was
     empty, and a search button, all about a list that cannot exist. His
     framing is the one to keep: *"i like that the Draft gig is basically
     worthless"*. A draft's modal is for editing the night and publishing
     it, and the controls that do those two things are elsewhere in it.
  
     This is the whole panel, so `_awaitingBlock` and
     `_askArtistsRow` go with it rather than each needing their own
     draft arm. */
  if (data.is_draft) return '';


  /* An honest empty state. "Nobody yet" and "this gig cannot collect
   * availability" are different facts and the venue acts differently on
   * them -- a draft collects nothing because artists cannot see it. */
  if (!roster.length) {
    /* 2026-11-24: an offer that is OUT makes both of these sentences
       false. "Nobody has marked itself available" is what the venue read
       one minute after offering the night to the act that had -- the act
       leaves the roster when the offer goes, which is why it has to be
       said here rather than only in the offers block above. */
    const _outCount = (data.availability_offers || [])
      .filter(o => o.state === 'out').length;
    const why = _outCount
      ? `${_outCount === 1 ? 'The act' : 'The acts'} you offered this night to
         ${_outCount === 1 ? 'is' : 'are'} above, with the time left to answer.
         Nobody else has marked themselves available for this date — anyone who
         does will appear here.`
      /* No draft arm: `_availabilityRoster` returns '' for a draft
         before reaching this, so a sentence about one could not be
         read. Removed with the panel rather than left as a second
         answer that looks like it is doing something (2026-12-04). */
      : `No act has marked itself available for this date yet. They appear
         here as they answer — nothing is sent either way until you finalize.`;
    /* The chase list belongs here MOST of all, and this return used to
       skip it (2026-11-21). "Nobody has answered" is exactly the night on
       which the venue wants to know who it can ask -- sending them away
       with a sentence and no list is the opposite of the point. */
    return `<div id="gmRosterPanel" style="border-top:1px solid rgba(255,255,255,0.1);margin-top:12px;padding-top:12px;">
      ${_offersBlock(data)}
      <div style="font-size:0.78rem;font-weight:700;color:var(--text-primary);margin-bottom:6px;">
        Available For This Date
      </div>
      <div style="font-size:0.78rem;color:var(--text-muted,#64748b);line-height:1.5;">${why}</div>
      <div id="gigRosterStatus" style="font-size:0.75rem;margin:6px 0 0 0;min-height:1em;"></div>
      ${_awaitingBlock(data)}
    </div>`;
  }

  /* Hoisted above the row loop: the footer's send bar reads it too, and
     a `const` inside the loop is out of scope there. */
  const T = _R().TEXT;
  const pickedCount = roster.filter(r => r.picked).length;
  /* Picked acts first is NOT done here: `roster_for_gig` already orders
     them `picked_at IS NULL, created_at`, so the venue's own choices are at
     the top of page one and never fall behind a Show More. */
  const shown = Math.min(_rosterShown, roster.length);
  const rest = roster.length - shown;
  /* 2026-12-03, the owner: *"This text line 'Picking is private and
     reversible...', let's move this above the artist list, below
     'Available For This Date', and change the color, make it a little
     brighter color so it stands out, maybe green even"*.

     It sat under the Send button, which is the one place it is read too
     late: the venue hesitating over its FIRST pick is the reader it was
     written for, and that hesitation happens at the top of the list.
     Green is `pickedBadge`'s own #4ade80, so the reassurance and the
     PICKED - NOT SENT chip it is about are the same colour. It is drawn
     ONCE now; it used to be repeated in all three arms of the send bar
     below, which is why removing it from one of them would have looked
     like a fix and left it on screen.

     The "oldest answer first" line went at the same time -- *"remove
     the text line 'oldest answer first', no reason, de-clutter"*. Every
     row already states its own position ("#1 - responded Dec 3"), so
     the ordering was described twice, once abstractly. */
  let h = `<div id="gmRosterPanel" style="border-top:1px solid rgba(255,255,255,0.1);margin-top:12px;padding-top:12px;">
    ${_offersBlock(data)}
    <div style="display:flex;align-items:baseline;gap:8px;flex-wrap:wrap;margin-bottom:8px;">
      <div style="font-size:0.78rem;font-weight:700;color:var(--text-primary);">
        Available For This Date
      </div>
      <div style="font-size:0.72rem;color:var(--text-muted,#64748b);">
        ${roster.length} responded${pickedCount ? ` \u00b7 ${pickedCount} picked` : ''}${rest > 0 ? ` \u00b7 showing ${shown}` : ''}
      </div>
    </div>
    <div style="font-size:0.72rem;color:#4ade80;line-height:1.5;margin:0 0 8px;">
      ${_esc(T.privacyNote)}
    </div>
    <div id="gigRosterStatus" style="font-size:0.75rem;margin-bottom:6px;min-height:1em;"></div>`;

  /* 2026-11-21, the owner: *"are we listing these artists in order as they
   * responded to the request? this way venue user can see who is first
   * responding etc"*
   *
   * Yes -- `roster_for_gig` orders `picked_at IS NULL, created_at ASC`, so
   * earliest answer first. But the order was IMPLICIT: a venue could only
   * read it off the positions, and two things break that reading. Picked
   * acts are hoisted to the top whatever time they answered (deliberately:
   * with paging, a pick must never hide behind Show More), and any sort the
   * venue applies later would move them too.
   *
   * So the position is stated on the card instead of implied by it. Computed
   * from `declared_at` across the WHOLE roster, not from the display order,
   * which is the whole point: an act hoisted to the top for being picked
   * still shows that it was seventh to answer.
   *
   * The timestamp goes through `formatUTC` because `gig_waitlist.created_at`
   * is SQLite's CURRENT_TIMESTAMP -- UTC, 5-8 hours ahead of every US venue,
   * so printing it raw would read hours off and show the wrong DAY for part
   * of every evening. Guarded by typeof: this module is shared, and a page
   * without timezone-utils.js should lose the clock, not the ordinal. */
  const _respOrder = _R().responseOrder(roster);

  for (const r of roster.slice(0, shown)) {
    const aid = parseInt(r.artist_id, 10) || 0;
    const _ord = _respOrder.get(_R().orderKey(r));
    const _when = (typeof formatUTC === 'function' && r.declared_at)
      ? formatUTC(r.declared_at, 'short') : '';
    const _respLine = _ord
      ? `<div style="font-size:0.68rem;color:var(--text-muted,#64748b);margin-top:2px;"
            title="${_esc(_R().ordinalTitle(_ord))}">#${_ord}${_when ? ' \u00b7 responded ' + _esc(_when) : ' to respond'}</div>`
      : '';
    /* Type, then Lineup -> Repertoire -> Styles with Tribute's companion
       name, spaced after every comma. All of that is `gfLineupRow.axes`
       (gf-lineup-row.js) -- the same call the Line-up tab's rows make, so
       one act cannot read two ways on the two screens (2026-11-22). This
       row had the Tribute name and the tab's did not; the tab had the
       city and this one did not. */
    const bits = _R().axes(r);
    const where = _R().where(r);

    /* Which control this act gets is `gfLineupRow.pickState` -- the same
       five cases, in the same order, with the same sentences, as the
       Line-up tab's rows (2026-11-22). Writing the branches out here is
       how the two screens came to disagree: this one had no 'booked'
       case at all, so an act already holding a slot on the night was
       offered a Pick the server refuses. */
    const st = _R().pickState(r, null, _pickOpts(data));
    const slots = st.slots;
    let action;
    if (st.kind === 'booked') {
      /* Red, and named for its slot (2026-12-03): this act is ON the
         night, and the roster is now the one list that says so -- the
         offers block above no longer repeats an accepted offer. The
         colour is `.calendar .gig.booked`'s own, the same red the
         Line-up board reddens a filled night with. */
      action = `<span style="font-size:0.72rem;font-weight:700;color:#fca5a5;"
        title="${_esc(T.bookedTitle + T.bookedFixBelow)}">${_esc(_R().bookedLabelFor(st))}</span>`;
    } else if (st.kind === 'saidno') {
      /* HOLLOW, and that is load-bearing. CLAUDE.md's rule from the
         2026-12-03 report: *"the notification on the left 'You Said You
         Can't Play' looks exactly like the 'Can't Play', so user will
         think they are all buttons to push"* -- filled means pressable,
         hollow means "this is what is true". Every control in this column
         is a real button, so a solid chip here would read as one.
         Outlined with a transparent ground and the tint carried by the
         border and the text.

         NOT the artist side's `#ef4444`: that solid red is the ACT's own
         answer on the act's own screen. Here it is a fact about somebody
         else, so it takes the tinted treatment a "Booked --" badge takes,
         a step down from the `#fca5a5` the booked arm above uses.

         No Ask and no Offer Slot beside it. The three automatic senders
         have skipped a declined act for months and `can_nudge` is false
         from the server; a button here would be the one door that did
         not respect the answer. The words say so -- `saidNoTitle`
         explains that nothing more is emailed about this night. */
      action = `<span style="font-size:0.72rem;font-weight:700;
        color:#f87171;border:1px solid rgba(248,113,113,0.5);
        background:transparent;border-radius:999px;padding:2px 9px;
        white-space:nowrap;"
        title="${_esc(T.saidNoTitle)}">${_esc(T.saidNoLabel)}</span>`;
    } else if (st.kind === 'picked') {
      const slotTxt = st.slotNumber ? ` (slot ${st.slotNumber})` : '';
      action = `<div style="display:flex;align-items:center;gap:8px;">
        <span style="font-size:0.72rem;color:#22c55e;font-weight:700;">\u2713 ${_esc(T.pickedLabel)}${slotTxt}</span>
        <button class="_gig-btn _gig-btn-sm _gig-btn-ghost"
          onclick="window._gmUnpick(${venueId},${gigId},${aid})">${_esc(T.unpickLabel)}</button>
      </div>`;
    } else if (st.kind === 'noslot') {
      /* Two reasons the matched list can be empty, and they are opposite
         (2026-12-02): nothing open tonight fits this act, or everything
         that fits is already offered to somebody else -- which `pick`
         now refuses, so the button must not be here either. Reading the
         second as the first tells the venue its act does not suit a
         night it suits perfectly. */
      /* A true sentence that explains nothing reads as a broken screen
         (2026-12-03): slot 1 asking for Solo/Duo while the act is a Full
         Band is exactly why "No Matching Slot" appeared on a night with
         an open slot, and the old tooltip said only that the type did
         not match. It names what each open slot asks for and what this
         act is, straight down, so the venue can see the line that
         differs. */
      const _openSlots = ((data && data.slots) || [])
        .filter(sl => String(sl.status || '') === 'open');
      const _nsT = st.nightFull ? T.nightFullTitle
        : st.blockedByOffer ? T.promisedTitle
        : (_R().noMatchWhy(r, _openSlots) || T.noSlotTitle);
      const _nsL = st.nightFull ? T.nightFullLabel
        : st.blockedByOffer ? T.promisedLabel : T.noSlotLabel;
      action = `<span style="font-size:0.72rem;color:var(--text-muted,#64748b);"
        title="${_esc(_nsT)}">${_esc(_nsL)}</span>`;
    } else {
      /* The dropdown. On a multi-slot night it is drawn even for ONE
       * matching slot, because the control has to say which slot it is
       * about -- see `pickState`. `pick` still refuses to choose for the
       * venue when several match, deliberately. */
      const opts = slots.map(sl =>
        `<option value="${parseInt(sl.slot_id,10)||0}">${_esc(_R().slotLabel(sl))}</option>`).join('');
      action = `<div style="display:flex;align-items:center;gap:6px;">
        <select id="rosterSlot_${aid}" style="background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.15);color:var(--text-primary);border-radius:5px;font-size:0.72rem;padding:3px 6px;">${opts}</select>
        <button class="_gig-btn _gig-btn-sm _gig-btn-primary"
          title="${_esc(T.pickChooseTitle)}"
          onclick="window._gmPick(${venueId},${gigId},${aid},parseInt((document.getElementById('rosterSlot_${aid}')||{}).value,10)||0)">${_esc(T.pickLabel)}</button>
      </div>`;
    }

    /* 2026-11-21, the owner: *"put each artist with a border around it so
       they sepraye from each other"*. A shared top border made one long
       column in which an act's name, its four axes and its Pick button all
       ran into the next act's -- and on a multi-slot night the slot select
       sits in that row too. A picked act gets a green card, matching the
       green it is already labelled with. */
    const _cardTint = st.kind === 'booked'
      ? 'border:1px solid rgba(239,68,68,0.40);background:rgba(239,68,68,0.06);'
      : r.picked
      ? 'border:1px solid rgba(34,197,94,0.38);background:rgba(34,197,94,0.07);'
      : 'border:1px solid rgba(255,255,255,0.10);background:rgba(255,255,255,0.025);';
    /* The two badges the Line-up tab's rows have always carried and this
       one did not (2026-11-22): PICKED -- NOT SENT, which says the thing
       the whole feature turns on, and "your artist", which says why this
       act is on a hand-booking venue's list at all. */
    const _badge = st.kind === 'picked'
      ? `<span style="margin-left:8px;font-size:0.68rem;font-weight:700;letter-spacing:0.04em;color:#4ade80;">${_esc(T.pickedBadge)}</span>`
      : (r.is_preferred
          ? `<span style="margin-left:8px;font-size:0.68rem;color:var(--text-muted,#64748b);">${_esc(T.preferredLabel)}</span>`
          : '');
    const _sub = [bits, where].filter(Boolean).join(' \u00b7 ');
    h += `<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;padding:8px 10px;margin-bottom:6px;border-radius:8px;${_cardTint}">
      <div style="min-width:0;">
        <a href="/app/artist-profile.html?artist_id=${aid}" target="_blank"
           style="font-size:0.82rem;font-weight:600;color:var(--accent-cyan,#06b6d4);text-decoration:none;"
           onmouseover="this.style.textDecoration='underline'"
           onmouseout="this.style.textDecoration='none'">${_esc(r.artist_name)}</a>${_badge}
        ${_sub ? `<div style="font-size:0.7rem;color:var(--text-muted,#64748b);margin-top:1px;">${_esc(_sub)}</div>` : ''}
        ${_respLine}
      </div>
      ${action}
    </div>`;
  }

  /* All on one modal, as asked -- no second view, no inner scroller. The
     modal body already scrolls, and a nested one would trap the wheel. */
  if (rest > 0) {
    const next = Math.min(_ROSTER_MORE, rest);
    h += `<button type="button" class="_gig-btn _gig-btn-sm _gig-btn-ghost"
      style="width:100%;margin-top:2px;"
      onclick="window._gmRosterMore()">Show ${next} more (${rest} not shown)</button>`;
  }

  h += _awaitingBlock(data);

  /* This night's own send, the last piece of parity with the Line-up tab
     (2026-11-22). Until now the modal could pick and never send, and the
     note below pointed at the other tab -- so a venue working night by
     night in the calendar had to leave to finish. Same endpoint as
     Finalize Calendar with `gig_ids` narrowed to this gig, so there is
     one sender and one report.

     Offered only when something is picked AND the date is published:
     `finalize` refuses a draft, so the button would otherwise be one
     that can only fail. */
  const _pickedNames = roster.filter(r => r.picked)
    .map(r => r.artist_name || 'an act');
  let _send = '';
  if (_pickedNames.length && data.is_draft) {
    _send = `<div style="font-size:0.7rem;color:#fbbf24;margin-top:8px;line-height:1.5;">
      Publish this date and you can send its offers.
    </div>`;
  } else if (_pickedNames.length) {
    _send = `<div style="display:flex;gap:10px;align-items:center;justify-content:flex-end;flex-wrap:wrap;margin-top:9px;">
      <button class="_gig-btn _gig-btn-sm _gig-btn-primary" style="flex-shrink:0;"
        title="${_esc(T.sendNightTitle)}"
        onclick="window._gmSendNight(${venueId},${gigId},'${_jsStr(_pickedNames.join(', '))}','${_jsStr(_fmtDate(data.date))}',this)">${_esc(T.sendNightLabel)}</button>
    </div>`;
  } else {
    /* Nothing picked and nothing to send. The privacy note now sits at
       the top of the list, where the decision is made, so there is
       nothing left to say down here. */
    _send = '';
  }
  h += _send + `</div>`;
  return h;
}

/* Send one night's picks, from the bubble. The Line-up tab's
 * `onSendNight` is the same call with the same confirmation, because the
 * owner asked for the two surfaces to function the same and this was the
 * one gesture only one of them had. */
window._gmSendNight = async function (venueId, gigId, names, dateText, btn) {
  /* Resolved per call, never captured: a repaint replaces the panel, so
     a held node is detached and writing to it says nothing to anybody
     (the bug the ask handler shipped with on 11-23k). */
  const say = (msg, bad) => {
    const st = document.getElementById('gigRosterStatus');
    if (st) {
      st.textContent = msg;
      st.style.color = bad ? '#ef4444' : 'var(--text-muted,#64748b)';
    } else if (bad && window.showErrorModal) {
      window.showErrorModal(msg);
    }
  };
  const who = String(names || '').trim();
  if (!who) {
    say('Nothing is picked for this date yet.', true);
    return;
  }
  /* The shared dialog, not a sentence built here.

     2026-11-23, the owner: *"It should have the same functionality as
     other modal that shows all preferred artists, and show any results
     next to their name (No Reply) or (Marked as Available), etc...
     this text doesn't say what this is for."* Both right. The old
     confirmation named only the picked acts and never said that
     accepting is what BOOKS them -- so the venue could not tell this
     button from the nudge. */
  const data = (_rosterData
                && parseInt(_rosterData.id, 10) === parseInt(gigId, 10))
    ? _rosterData : null;
  /* A silent `return` here was this thread's own failure shape: the
     button looks fine and nothing happens. It can only be reached if
     the panel's data is for a different night than the button, which
     means the panel is stale -- so say so and name the fix. */
  if (!data) {
    say('This panel is out of date \u2014 close the gig and open it '
        + 'again before sending.', true);
    return;
  }
  /* The dialog is awaited, and this handler runs from an inline
     `onclick`, so a throw in here rejects a promise nobody is holding:
     no send, no error, nothing. `_wirePublishOneGig` grew the same belt
     after a mutation run found exactly that. Refusing is the right half
     to fail on -- sending is irreversible and the venue confirmed
     nothing. */
  let answer;
  try {
    answer = await _sendOffersDialog(data);
  } catch (e) {
    say('Could not open the confirmation, so nothing was sent. '
        + 'Try again.', true);
    return;
  }
  if (!answer) return;                        /* cancelled */
  if (!answer.artist_ids.length) return;      /* every box un-ticked */

  if (btn) { btn.disabled = true; btn.textContent = 'Sending\u2026'; }
  /* Through `_gmRosterPost`, like Pick and Offer Slot: sending changes
     what every other row may do, so the panel and the calendar both
     have to be re-read. */
  const body = { gig_ids: [parseInt(gigId, 10) || 0],
                 artist_ids: answer.artist_ids };
  if (answer.window_hours) body.window_hours = answer.window_hours;
  _gmRosterPost('/api/venues/' + (parseInt(venueId, 10) || 0)
                + '/lineup/finalize', body,
                'Sending this night\u2019s offers');
};

/* Close whichever gig dialog is actually open.
 *
 * 2026-11-23: `window._gmClose` is assigned by `renderGigModal`, and the
 * venue calendar never routes an OPEN gig through it -- it opens its own
 * `#gigModal` edit form and mounts this panel into it. So on the one page
 * these two buttons exist, `_gmClose` was undefined, the `try` swallowed
 * it, and the modal stayed up while the search panel scrolled into view
 * behind it. The comment below already predicted that exact failure; it
 * just named the wrong closer. `#gigModal` lives only on
 * `venue-create-gigs.html`, and `.modal-overlay.hidden` is `display:none
 * !important`, so adding the class is the whole close there.
 */
function _gmShutAnyGigDialog() {
  try { window._gmClose && window._gmClose(); } catch (e) {}
  try {
    const vm = document.getElementById('gigModal');
    if (vm) vm.classList.add('hidden');
  } catch (e) {}
}


/* MODULE SCOPE, and the reason is a bug worth keeping written down
 * (2026-11-23). The row renderer and its `window.` handlers were once
 * declared INSIDE `_awaitingBlock`, after its empty-list `return`. The
 * renderer is a function declaration, so it hoisted within that body and
 * the buttons appeared -- but the `window.X = ...` assignments are
 * STATEMENTS, so on the empty-chase-list path they never ran and every
 * button was wired to `undefined`. The empty list is the state this door
 * exists FOR, so it was dead in exactly the case it was built for.
 * Anything the modal's HTML names by `window.` belongs out here.
 */

/* Pick who to email about THIS night, without leaving the panel.
 *
 * 2026-11-22, the owner: *"we need all these places a place for user to
 * invite more artists"*. The first answer was two buttons that closed the
 * modal and moved the venue to the artist-search panel / the My Artists
 * tab. 2026-11-23, on those: *"these buttons arent doing what i want.
 * they remove user from this page and dont think they can choose artists
 * to notify."*
 *
 * So the row now carries the gesture itself: a multi-select ask, the same
 * shape as the Publish All dialog the owner asked for on 11-23 (*"this
 * modal needs to have the same artist list we already built, so user can
 * choose to send an email to all or whomever they choose"*), scoped to
 * one night.
 *
 * **On a draft it publishes first, in the same step.** `ask_dates`
 * refuses a draft and is right to -- the email would link the act to a
 * date that does not exist for anybody. A dialog that asked and then
 * failed would be the fourth version of this button that does nothing, so
 * publishing is part of the gesture and the dialog says so.
 *
 * Rendered only where the jump target exists, i.e. on
 * `venue-create-gigs.html`: this module is also loaded on the artist
 * page, where there is no venue to ask on behalf of. Same guard the
 * previous row used, kept for the same reason.
 */
function _askArtistsRow(data) {
  if (typeof window.gfFindArtistsForGig !== 'function') return '';
  const T = _R().TEXT;
  const gid = parseInt(data.id, 10) || 0;
  const vid = parseInt(data.venue_id, 10) || 0;
  const draft = !!data.is_draft;
  const askable = _askableNow(data);

  /* PUBLISHED dates only, and that is the whole of this button's job
     now: it is the nudge.

     2026-11-23, the owner: *"why do we need the button towards the top
     'Publish & Ask About This Date', it's redundant. I can see after
     the gig is published, to have a button to 'nudge' artists... if
     nothing is happening."* Redundant was the exact word -- once the
     bottom `#publishGigBtn` started opening `gfAskArtistsDialog`
     (11-23l) the two buttons ran the same dialog, published the same
     way and sent the same asks, and this one additionally vanished
     whenever nobody was askable. A strict subset of the button
     directly below it.

     So the states divide cleanly, one door each, because
     `_applyDraftModalState` shows `#publishGigBtn` only on a draft and
     hides it the moment the date is live:

       draft      -> Publish This Gig (bottom) + Search For New Artists
       published  -> this nudge               + Search For New Artists

     `askable.length` still gates it, and on a published date that
     reads the way the owner describes it: the nudge appears while
     somebody has not answered and is outside the 48-hour cooldown, and
     goes away when there is nobody left to chase. */
  const ask = (!draft && askable.length)
    ? `<button type="button" class="_gig-btn _gig-btn-xs _gig-btn-cyan"
         title="${_esc(T.askTheseTitle)}"
         onclick="window._gmAskArtists(${vid},${gid})"
        >${_esc(T.askTheseLabel)}</button>`
    : '';

  /* A REAL button, on both surfaces. It was muted text that still
     worked, which the owner read exactly as it looked: *"is it blacked
     out for a reason? it still works though, so it is misleading."* */
  const find = `<button type="button" class="_gig-btn _gig-btn-xs _gig-btn-ghost"
      title="${_esc(T.findArtistsTitle)}"
      onclick="window._gmFindArtists(${gid})"
     >${_esc(T.findArtistsLabel)}</button>`;

  return `<div style="margin-top:8px;">
    <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;"
      >${ask}${find}</div>
  </div>`;
}

/* Who this night could actually be asked about, right now.
 *
 * `askState` with **`draft: false`**, deliberately, and that is the whole
 * trick: on a draft it answers `'draft'` for every act, which is true of
 * today and useless for a dialog whose first step is to publish. The
 * question here is "would this act be askable once the date is live",
 * which is the same test the server will apply after the publish.
 *
 * Everything else comes from the shared module -- the fit test, the
 * server's `can_nudge` (the 48-hour cooldown) and this page's own
 * just-asked memory -- so the dialog cannot offer an act that the single
 * Ask on the same row would refuse.
 */
function _askableNow(data) {
  const gid = parseInt(data.id, 10) || 0;
  return (data.availability_awaiting || []).filter((a) => {
    const aid = parseInt(a.artist_id, 10) || 0;
    const st = _R().askState(a, { draft: false,
                                  locallyAsked: _R().wasAsked(gid, aid) });
    return st.kind === 'ask';
  });
}

/* The dialog. Resolves an array of artist ids, or null on cancel.
 *
 * Built with DOM nodes and `textContent`, not a template string: an
 * artist name is text somebody else typed (the escaping rule this file
 * already follows for the roster rows).
 */
function _askArtistsDialog(data, askable) {
  const T = _R().TEXT;
  /* On a draft the dialog names both halves before anything happens:
     publishing is not undoable from here, so "it will also go live" has
     to be read BEFORE the click. */
  const publishing = !!data.is_draft;
  return new Promise((resolve) => {
    const wrap = document.createElement('div');

    /* WHICH note, and it is not cosmetic: at an artist-books venue
       publishing really does blast, so `publishFirstNote` -- written to
       stop a hand-booking venue mis-guessing about email -- is the
       opposite of the truth there. `venue_books` comes from the server
       (the availability feed reports it); `undefined` means nobody
       asked, and then neither claim is made. */
    const handBooked = (data.venue_books === undefined
                        || data.venue_books === null)
      ? null : !!data.venue_books;
    if (publishing) {
      const d = document.createElement('p');
      d.style.cssText = 'margin:0 0 12px 0;line-height:1.55;';
      d.textContent = handBooked === true ? T.publishFirstNote
                    : handBooked === false ? T.publishOpenNote
                    : T.publishPlainNote;
      wrap.appendChild(d);
    }

    /* EVERYONE awaiting an answer is shown; `tickableIds` is who may
       actually be emailed.

       2026-11-23, the owner: *"Show the non-matching acts, greyed and
       unticked, with the reason... That way 'everyone is here' is
       literally true."* Before this the dialog was handed the filtered
       list, so an act that did not fit the night was simply absent and
       the venue could not tell that from "not on my list".

       `askable` is advisory: the rule is `_askableNow`, applied HERE,
       so the panel's button and the bottom Publish button cannot
       disagree about who can be asked. */
    const everyone = data.availability_awaiting || [];
    const tickable = askable || _askableNow(data);
    const tickableIds = new Set(
      tickable.map((a) => parseInt(a.artist_id, 10) || 0));
    /* Nobody to tick is a real state: an empty roster, everyone already
       asked inside the cooldown, or nobody who fits the night. The
       publish still confirms, because publishing is still what makes
       the date visible. */
    const nobody = !tickable.length;
    /* `publishNoAskNote` names the ask panel, which only a hand-booking
       venue has -- so it is not shown where that panel does not exist. */
    const sayNoAsk = nobody && handBooked !== false;
    /* The list is still worth showing with nobody tickable -- that is
       the case where it says WHY. Only a genuinely empty roster has
       nothing to render. */
    const showList = everyone.length > 0;
    if (sayNoAsk) {
      const n = document.createElement('p');
      n.style.cssText = 'margin:0 0 4px 0;line-height:1.55;'
        + 'color:var(--text-gray,#94a3b8);';
      n.textContent = T.publishNoAskNote;
      wrap.appendChild(n);
    }

    const head = document.createElement('p');
    head.style.cssText = 'margin:0 0 8px 0;font-weight:600;';
    head.textContent = publishing ? T.publishThenAskHeading
                                  : T.askTheseHeading;
    if (showList) wrap.appendChild(head);

    /* Select All / Select None, with a live count.
     *
     * 2026-11-23, the owner: *"ideally user can see everyone here, and
     * pick and choose who to send to, or click Select All, that should
     * be the default."* All-ticked already WAS the default; what was
     * missing was the way back after un-ticking three of twelve. The
     * count is denominated in the TICKABLE acts, not in everyone shown,
     * because a denominator the venue can never reach reads as a bug.
     */
    let countEl = null;
    let toggleEl = null;
    const bar = document.createElement('div');
    bar.style.cssText = 'display:flex;gap:10px;align-items:center;'
      + 'justify-content:space-between;margin:0 0 6px 0;flex-wrap:wrap;';
    if (!nobody) {
      countEl = document.createElement('span');
      countEl.style.cssText = 'font-size:0.74rem;'
        + 'color:var(--text-gray,#94a3b8);';
      toggleEl = document.createElement('button');
      toggleEl.type = 'button';
      toggleEl.style.cssText = 'font:inherit;font-size:0.74rem;'
        + 'padding:3px 9px;border-radius:5px;cursor:pointer;'
        + 'border:1px solid var(--border,rgba(255,255,255,0.18));'
        + 'background:transparent;color:var(--accent-cyan,#06b6d4);';
      bar.appendChild(countEl);
      bar.appendChild(toggleEl);
      wrap.appendChild(bar);
    }

    /* ~10 rows before it scrolls (was ~8), per the owner's *"raise the
       scroll window to ~10 rows"*. The live count above is what makes
       the scrolling evident. */
    const list = document.createElement('div');
    list.style.cssText = 'max-height:260px;overflow-y:auto;border:1px solid '
      + 'var(--border,rgba(255,255,255,0.12));border-radius:6px;'
      + 'padding:6px 8px;';
    const boxes = [];
    /* Tickable first, then the rest, alphabetical within each group --
       `Array.prototype.sort` is stable, and the server already ordered
       by name. Without this an act the venue CAN ask sits below three it
       cannot, which is the scrolling the count is there to warn about. */
    const ordered = everyone.slice().sort(
      (x, y) => (tickableIds.has(Number(x.artist_id) || 0) ? 0 : 1)
              - (tickableIds.has(Number(y.artist_id) || 0) ? 0 : 1));
    ordered.forEach((a) => {
      const aid = parseInt(a.artist_id, 10) || 0;
      const can = tickableIds.has(aid);
      const row = document.createElement('label');
      row.style.cssText = 'display:flex;gap:8px;align-items:center;'
        + 'padding:4px 2px;font-size:0.8rem;'
        + (can ? 'cursor:pointer;'
               : 'cursor:default;opacity:0.55;');
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      /* All of them, which is the common answer -- and the owner's
         *"that should be the default"*. A row that cannot be asked is
         never ticked and never tickable, and is kept out of `boxes`
         entirely, so `ticked()` cannot return an id the server would
         refuse. */
      cb.checked = can;
      cb.disabled = !can;
      cb.value = String(aid);
      if (can) boxes.push(cb);
      const nm = document.createElement('span');
      const where = _R().where(a);
      nm.textContent = (a.artist_name || 'Artist')
        + (where ? ' \u00b7 ' + where : '');
      row.appendChild(cb);
      row.appendChild(nm);
      /* WHY, beside the name. The owner: *"you learn why someone can't
         be asked rather than wondering where they went."* The state
         comes from the shared `askState`, so this cannot disagree with
         the chip the panel's own row shows for the same act. */
      if (!can) {
        const st = _R().askState(a, { draft: false,
                                      locallyAsked: _R().wasAsked(
                                        parseInt(data.id, 10) || 0, aid) });
        const why = st.kind === 'nofit' ? T.askRowNofit : T.askRowAsked;
        const r = document.createElement('span');
        r.style.cssText = 'font-size:0.72rem;'
          + 'color:var(--text-gray,#94a3b8);';
        /* The separator goes with the sentence. This is
           CONCATENATION, so a missing key would stringify to a
           literal "undefined" beside the artist's name -- unlike
           `textContent = undefined`, which the DOM renders as
           blank (checked, not assumed). Reachable through a mixed
           cache, the thing the `?v=` convention admits can happen:
           an older row module has no `askRowNofit`. A per-key
           fallback string would be a tenth copy of copy that lives
           in one place on purpose. */
        r.textContent = why ? ('\u00b7 ' + why) : '';
        row.title = (st.kind === 'nofit' ? T.nofitTitle
                                         : T.askedTitle) || '';
        row.appendChild(r);
      }
      list.appendChild(row);
    });
    if (showList) {
      wrap.appendChild(list);
      const note = document.createElement('p');
      note.style.cssText = 'margin:8px 0 0 0;font-size:0.72rem;'
        + 'color:var(--text-gray,#94a3b8);line-height:1.5;';
      /* With nobody tickable the per-email sentence is false, so the
         note explains the greyed list instead of describing a send
         that is not going to happen. */
      /* `||` on each piece, because this is concatenation: an older
         cached row module has no `askBlockedNote`, and `' ' + undefined`
         puts the word in front of the venue. `textContent = undefined`
         would have rendered blank on its own; `+` does not. */
      const _blocked = (everyone.length > boxes.length)
        ? (T.askBlockedNote || '') : '';
      note.textContent = nobody
        ? (T.askBlockedNote || '')
        : ((T.askTheseNote || '') + (_blocked ? ' ' + _blocked : ''));
      wrap.appendChild(note);
    }

    let settled = false;
    const done = (v) => { if (!settled) { settled = true; resolve(v); } };

    const ticked = () =>
      boxes.filter((b) => b.checked).map((b) => Number(b.value));

    /* The count and the toggle's own label are both derived from the
       boxes, never tracked in a counter of their own -- a second copy
       of "how many are ticked" is how a count comes to disagree with
       the list it sits above. */
    const sync = () => {
      const n = boxes.filter((b) => b.checked).length;
      if (countEl) {
        countEl.textContent = n + ' of ' + boxes.length + ' selected';
      }
      if (toggleEl) {
        toggleEl.textContent = (n === boxes.length && n > 0)
          ? T.selectNoneLabel : T.selectAllLabel;
      }
    };
    boxes.forEach((b) => b.addEventListener('change', sync));
    if (toggleEl) {
      toggleEl.addEventListener('click', (ev) => {
        /* The button sits inside no label, but the rows are labels and
           a stray submit would close the dialog -- cheaper to stop it
           here than to rely on the markup staying this way. */
        if (ev && ev.preventDefault) ev.preventDefault();
        const all = boxes.length > 0
          && boxes.every((b) => b.checked);
        boxes.forEach((b) => { b.checked = !all; });
        sync();
      });
    }
    sync();

    /* gf-modals is on the venue page, but a button that does NOTHING is
       the failure this whole change exists to end -- so fall back to the
       native confirm, which cannot be missing. */
    if (typeof window.showConfirm !== 'function') {
      const plain = (publishing ? T.publishFirstNote + '\n\n' : '')
        + askable.length + ' artist(s) will be emailed about this date.';
      if (!window.confirm(plain)) return done(null);
      return done(boxes.map((b) => Number(b.value)));
    }
    /* `buttons` overrides the pair `showConfirm` builds, so the confirm
       can carry the whole gesture in its own text rather than a generic
       "Confirm". A handler returning undefined lets gf-modals close the
       dialog (a Promise would keep it open -- the standing rule in that
       module). */
    window.showConfirm(
      publishing
        ? (nobody ? 'Publish this date?' : 'Publish this date and ask?')
        : 'Ask about this date?',
      '', null, null,
      { content: wrap, size: 'md',
        /* The X and Escape run NO button handler -- `_buildModal` wires
           both straight to `_closeOne`, which calls only this. Without
           it the promise stays pending and the `await` on the other
           side never continues. Safe on every close because `done` is
           guarded by `settled`: a real answer has already resolved. */
        onClose: () => done(null),
        buttons: [
          { text: 'Cancel', style: 'ghost', onClick: () => done(null) },
          { text: publishing
              ? (nobody ? 'Publish This Gig' : T.publishAndAskLabel)
              : 'Send Asks',
            style: 'primary', onClick: () => done(ticked()) }] });
  });
}

/* ── the send-offers dialog ──────────────────────────────────────────
 *
 * 2026-11-23, the owner, on the "Send Offers for This Night" button:
 *
 *   *"what's this for? Is this the nudge button we talked about? It
 *   should have the same functionality as other modal that shows all
 *   preferred artists, and show any results next to their name (No
 *   Reply) or (Marked as Available), etc... this text doesn't say what
 *   this is for. i guess this let's the artist have the date if they
 *   respond? don't like that."*
 *
 * and, on keeping the accept step:
 *
 *   *"can we make the timeframe user adjustable? 24 hours is too fast.
 *   the user might be ok with 2 weeks! if we have it on this offer
 *   popup, default to 7 days, but make it editable."*
 *
 * So: the whole line-up for the night, each name carrying its own
 * state; the picked acts ticked and sendable; a window selector
 * defaulting to a week; and copy that finally says accepting is what
 * BOOKS them and that a decline offers the slot to nobody.
 *
 * Returns `{artist_ids, window_hours}`, or null on cancel. Both
 * surfaces call this one function -- the gig modal's `_gmSendNight`
 * and the Line-up tab's `onSendNight` -- because two confirmations for
 * one irreversible gesture is how they come to describe it
 * differently.
 */
function _sendRowState(r, kind) {
  const T = _R().TEXT;
  if (kind === 'roster') {
    /* Through `pickState`, never a local `already_on_this_gig` test.
       `tests/js/the_two_surfaces_function_the_same.js` fails on a
       restated one and was right to fail on the first draft of this
       function: a copy of a decision is correct exactly until the real
       one is tightened (CLAUDE.md, the `flyers.py` gates). */
    const ps = _R().pickState(r);
    if (ps.kind === 'booked') return { can: false, why: T.sendRowPlaying };
    if (ps.kind === 'picked') {
      /* `finalize` skips a pick whose night changed after the act
         answered, so offering a tick here would be a silent skip in
         the report. The test is `needs_reaffirm` ALONE, because that
         is exactly what `_why_not_sendable` reads
         (`if p["reaffirm_needed_at"]`) and re-confirming NULLs the
         column; an extra `&& !reaffirmed_at` would be a second, laxer
         copy of that rule. */
      if (r.needs_reaffirm) return { can: false, why: T.sendRowReaffirm };
      return { can: true,
               why: 'picked for ' + _R().slotSentence({
                 slot_number: ps.slotNumber,
                 start_time: r.picked_slot_start }) };
    }
    /* BEFORE the available fallthrough (2026-12-04). With declines folded
       into `availability_roster`, a refusal reaching this dialog fell
       through to `sendRowAvailable` -- "available, not picked" -- which
       is the one sentence in this file that is the opposite of the truth
       about that act. The send dialog is where the venue decides who gets
       an email, so a row mislabelled here is a wrong recipient one tick
       away. */
    if (ps.kind === 'saidno') {
      return { can: false, why: T.sendRowSaidNo };
    }
    return { can: false, why: T.sendRowAvailable };
  }
  /* Awaiting an answer. `askState` owns the no-fit test, so this reads
     the same verdict the ask dialog shows for the same act -- and the
     cooldown is not consulted at all here, because a cooldown silences
     the ASK and says nothing about sending an offer. */
  if (_R().askState(r, { draft: false }).kind === 'nofit') {
    return { can: false, why: T.askRowNofit };
  }
  return { can: false, why: T.sendRowNoReply };
}

function _sendOffersDialog(data) {
  const T = _R().TEXT;
  const R = _R();
  return new Promise((resolve) => {
    /* The whole night: who answered, then who has not. Each row keeps
       which feed it came from, because the same artist shape means two
       different things in the two lists. */
    /* The awaiting half de-duplicated against the roster, same as the
       panel. Without it a declined act appeared twice in this dialog --
       once from the roster with "told you it cannot play this date" and
       again from the chase list -- and this is the screen that decides
       who gets an email, so a row listed twice reads as two acts. */
    const everyone = []
      .concat((data.availability_roster || []).map(
        (r) => ({ a: r, kind: 'roster' })))
      .concat(_awaitingNotShownAbove(data).map(
        (r) => ({ a: r, kind: 'awaiting' })));
    const scored = everyone.map((e) => {
      const st = _sendRowState(e.a, e.kind);
      return { a: e.a, can: st.can, why: st.why };
    });
    /* Sendable first, then the rest in the order the server sent them
       -- `Array.prototype.sort` is stable. */
    scored.sort((x, y) => (x.can ? 0 : 1) - (y.can ? 0 : 1));
    const sendable = scored.filter((e) => e.can);
    const nobody = !sendable.length;

    const wrap = document.createElement('div');

    const note = document.createElement('p');
    note.style.cssText = 'margin:0 0 12px 0;line-height:1.55;';
    note.textContent = nobody ? T.sendOffersNobody : T.sendOffersNote;
    wrap.appendChild(note);

    /* The other half of "exactly what happens when pushing"
       (2026-11-30): `sendOffersNote` says what the ticked acts get and
       what a decline does, and said nothing at all about the names
       below it that are left alone. Every row in this dialog is an act
       the venue is looking at while it decides, so the un-ticked ones
       are the live question. `textContent`, and skipped when nothing
       is sendable -- the `sendOffersNobody` branch is about a night
       with no ticks available at all, where a sentence about not
       ticking is noise. */
    if (!nobody && T.untickedNote) {
      const un = document.createElement('p');
      un.style.cssText = 'margin:-4px 0 12px 0;line-height:1.55;'
        + 'font-size:0.8rem;color:var(--text-muted,#94a3b8);';
      un.textContent = T.untickedNote;
      wrap.appendChild(un);
    }

    /* ── how long they have to answer ── */
    let winSel = null;
    const opts = R.offerWindowOptions(data.date);
    if (!nobody) {
      const wrapWin = document.createElement('div');
      wrapWin.style.cssText = 'display:flex;gap:8px;align-items:center;'
        + 'flex-wrap:wrap;margin:0 0 10px 0;';
      const lab = document.createElement('label');
      lab.style.cssText = 'font-size:0.78rem;font-weight:600;';
      lab.textContent = T.sendWindowLabel;
      winSel = document.createElement('select');
      winSel.style.cssText = 'font:inherit;font-size:0.78rem;padding:4px 8px;'
        + 'border-radius:5px;border:1px solid '
        + 'var(--border,rgba(255,255,255,0.18));'
        + 'background:var(--bg-input,rgba(255,255,255,0.04));color:inherit;';
      opts.choices.forEach((h) => {
        const op = document.createElement('option');
        op.value = String(h);
        op.textContent = R.offerWindowText(h);
        winSel.appendChild(op);
      });
      /* A week when a week fits, otherwise the longest that does --
         never a value the server would shorten behind the venue's
         back. */
      const want = opts.choices.indexOf(R.OFFER_WINDOW_DEFAULT_HOURS) >= 0
        ? R.OFFER_WINDOW_DEFAULT_HOURS
        : opts.choices[opts.choices.length - 1];
      winSel.value = String(want);
      lab.appendChild(winSel);
      wrapWin.appendChild(lab);
      wrap.appendChild(wrapWin);
      if (opts.capped) {
        const cap = document.createElement('p');
        cap.style.cssText = 'margin:-4px 0 10px 0;font-size:0.72rem;'
          + 'color:var(--text-gray,#94a3b8);line-height:1.5;';
        cap.textContent = T.sendWindowCapNote;
        wrap.appendChild(cap);
      }
    }

    const head = document.createElement('p');
    head.style.cssText = 'margin:0 0 8px 0;font-weight:600;';
    head.textContent = T.sendOffersHeading;
    if (scored.length) wrap.appendChild(head);

    /* ── Select All / Select None, with a live count ── */
    let countEl = null;
    let toggleEl = null;
    if (!nobody) {
      const bar = document.createElement('div');
      bar.style.cssText = 'display:flex;gap:10px;align-items:center;'
        + 'justify-content:space-between;margin:0 0 6px 0;flex-wrap:wrap;';
      countEl = document.createElement('span');
      countEl.style.cssText = 'font-size:0.74rem;'
        + 'color:var(--text-gray,#94a3b8);';
      toggleEl = document.createElement('button');
      toggleEl.type = 'button';
      toggleEl.style.cssText = 'font:inherit;font-size:0.74rem;'
        + 'padding:3px 9px;border-radius:5px;cursor:pointer;'
        + 'border:1px solid var(--border,rgba(255,255,255,0.18));'
        + 'background:transparent;color:var(--accent-cyan,#06b6d4);';
      bar.appendChild(countEl);
      bar.appendChild(toggleEl);
      wrap.appendChild(bar);
    }

    const list = document.createElement('div');
    list.style.cssText = 'max-height:260px;overflow-y:auto;border:1px solid '
      + 'var(--border,rgba(255,255,255,0.12));border-radius:6px;'
      + 'padding:6px 8px;';
    const boxes = [];
    scored.forEach((e) => {
      const aid = parseInt(e.a.artist_id, 10) || 0;
      const row = document.createElement('label');
      row.style.cssText = 'display:flex;gap:8px;align-items:center;'
        + 'padding:4px 2px;font-size:0.8rem;'
        + (e.can ? 'cursor:pointer;' : 'cursor:default;opacity:0.55;');
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = e.can;
      cb.disabled = !e.can;
      cb.value = String(aid);
      if (e.can) boxes.push(cb);
      const nm = document.createElement('span');
      const where = R.where(e.a);
      nm.textContent = (e.a.artist_name || 'Artist')
        + (where ? ' · ' + where : '');
      row.appendChild(cb);
      row.appendChild(nm);
      /* The state beside the name, which is what the owner asked for:
         *"show any results next to their name (No Reply) or (Marked as
         Available), etc."* */
      const why = document.createElement('span');
      why.style.cssText = 'font-size:0.72rem;'
        + 'color:var(--text-gray,#94a3b8);';
      /* Same reason as the ask dialog's reasons: concatenation,
         so the separator goes with the sentence. */
      why.textContent = e.why ? ('· ' + e.why) : '';
      row.appendChild(why);
      list.appendChild(row);
    });
    if (scored.length) {
      wrap.appendChild(list);
      const foot = document.createElement('p');
      foot.style.cssText = 'margin:8px 0 0 0;font-size:0.72rem;'
        + 'color:var(--text-gray,#94a3b8);line-height:1.5;';
      foot.textContent = (scored.length > boxes.length)
        ? T.sendBlockedNote : '';
      if (foot.textContent) wrap.appendChild(foot);
    }

    let settled = false;
    const done = (v) => { if (!settled) { settled = true; resolve(v); } };
    const ticked = () =>
      boxes.filter((b) => b.checked).map((b) => Number(b.value));

    const sync = () => {
      const n = boxes.filter((b) => b.checked).length;
      if (countEl) {
        countEl.textContent = n + ' of ' + boxes.length + ' selected';
      }
      if (toggleEl) {
        toggleEl.textContent = (n === boxes.length && n > 0)
          ? T.selectNoneLabel : T.selectAllLabel;
      }
    };
    boxes.forEach((b) => b.addEventListener('change', sync));
    if (toggleEl) {
      toggleEl.addEventListener('click', (ev) => {
        if (ev && ev.preventDefault) ev.preventDefault();
        const all = boxes.length > 0 && boxes.every((b) => b.checked);
        boxes.forEach((b) => { b.checked = !all; });
        sync();
      });
    }
    sync();

    const answer = () => ({
      artist_ids: ticked(),
      window_hours: winSel ? (parseInt(winSel.value, 10) || null) : null,
    });

    if (typeof window.showConfirm !== 'function') {
      if (nobody) { window.alert(T.sendOffersNobody); return done(null); }
      if (!window.confirm(T.sendOffersNote)) return done(null);
      return done(answer());
    }
    window.showConfirm(
      nobody ? 'Nothing to send yet' : 'Send this night’s offers?',
      '', null, null,
      { content: wrap, size: 'md', tone: nobody ? '' : 'warning',
        /* Same reason as the ask dialog: the X and Escape answer
           nothing, so without this the `await` in `_gmSendNight` and in
           the Line-up tab's `onSendNight` never continues. */
        onClose: () => done(null),
        buttons: nobody
          ? [{ text: 'Close', style: 'ghost', onClick: () => done(null) }]
          : [{ text: 'Not Yet', style: 'ghost', onClick: () => done(null) },
             { text: 'Send Offers', style: 'primary',
               onClick: () => done(answer()) }] });
  });
}

/* One dialog for both surfaces -- the gig modal's bubble and the
 * Line-up tab. */
window.gfSendOffersDialog = _sendOffersDialog;

/* Exported for anything else on the page that needs to know who can be
 * asked about a night -- never a second copy of the rule, which is
 * correct exactly until the real one is tightened (CLAUDE.md, the
 * `flyers.py` gates).
 */
window.gfAskableNow = _askableNow;
/* Exported so the bottom "Publish This Gig" button opens the SAME
 * confirmation -- 2026-11-23, the owner: *"Make sure the 'Publish This
 * Gig' button at the bottom of modal brings up the same confirmation
 * modal."* One dialog, not a second one that could word the same
 * consequences differently.
 */
window.gfAskArtistsDialog = _askArtistsDialog;

/* Publish (if a draft), ask, then repaint in place.
 *
 * The modal stays open throughout, which is the point of the change. The
 * status line under the roster is the same one `_gmNudge` writes to, so
 * one ask and a batch report in the same place.
 */
window._gmAskArtists = async function (venueId, gigId) {
  const data = (_rosterData && parseInt(_rosterData.id, 10) === parseInt(gigId, 10))
    ? _rosterData : null;
  if (!data) return;
  const askable = _askableNow(data);
  if (!askable.length) return;
  const picked = await _askArtistsDialog(data, askable);
  if (!picked) return;                       /* cancelled */
  /* Every box un-ticked, from the PANEL's ask: there is nothing to
     publish here (this branch only runs on an already-published date
     when nobody is ticked) and nothing to send, so it is a no-op.
     The bottom button's handler treats the same answer differently --
     there it means "publish, email nobody". */
  if (!picked.length && !data.is_draft) return;

  /* The element is looked up on every call, NOT captured once. The
     repaint below replaces the whole panel, so a `say` holding the old
     node writes into a detached element and the venue sees an empty
     status line after a successful send -- found by the test that reads
     the line after the repaint, having been written as a captured
     `const` first. */
  const say = (msg, color) => {
    const st = document.getElementById('gigRosterStatus');
    if (st) {
      st.textContent = msg;
      st.style.color = color || 'var(--text-muted,#64748b)';
    }
  };
  const vid = parseInt(venueId, 10) || 0;
  const gid = parseInt(gigId, 10) || 0;

  try {
    /* A draft is published first, because `ask_dates` refuses one and
       is right to: an artist cannot open an unpublished date, so the
       email would link them to a gig that does not exist for anybody.
       The button's own label says it publishes, so this is the gesture
       the venue pressed rather than a side effect. */
    if (data.is_draft) {
      say('Publishing\u2026');
      /* Explicit id, the same form Publish All uses: this publishes the
         night the venue is looking at and nothing else. */
      const pr = await fetch('/api/venues/' + vid + '/gigs/publish', {
        method: 'POST', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ gig_ids: [gid] }),
      });
      if (!pr.ok) {
        let detail = 'Could not publish this date (HTTP ' + pr.status + ').';
        try { const j = await pr.json(); if (j && j.detail) detail = j.detail; }
        catch (e) {}
        throw new Error(detail);
      }
    }

    say('Asking\u2026');
    /* The batch the Line-up tab and Publish All both send: one email per
       artist, claimed per (gig, artist) so the 48-hour cooldown is the
       same one the single Ask respects. */
    const res = await fetch('/api/venues/' + vid + '/lineup/ask-dates', {
      method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ gig_ids: [gid], artist_ids: picked }),
    });
    const out = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error((out && out.detail)
                      || 'Could not send those (HTTP ' + res.status + ').');
    }

    /* Same page-level memory the single Ask writes, so the per-row Ask
       buttons for these acts do not immediately offer a click the
       cooldown would refuse. */
    (out.asked || []).forEach((a) => {
      window.gfLineupRow.markAsked(gid, a.artist_id);
    });

    const n = out.asked_count || 0;
    let msg = n
      ? 'Asked ' + n + ' act' + (n === 1 ? '' : 's')
        + '. They will see it by email and in their Activity Center.'
      : 'Nobody new was asked.';
    /* The report names every skip, for the reason `ask_dates` builds one:
       a send that quietly covered three of the five acts the venue ticked
       is this feature's worst failure. */
    if (out.cooling_count) {
      /* The window is named by `gf-lineup-row.js`'s one speller, off the
         LIVE number this very response carries -- the number used to be
         the literal 48, which is the gate's default and not necessarily
         the gate. A stale row module has no speller, so the sentence
         falls back to the count alone rather than to a second spelling
         of a window it cannot name. */
      const _ct = window.gfLineupRow && window.gfLineupRow.askCoolingNote;
      msg += ' ' + (typeof _ct === 'function'
                      ? _ct(out.cooling_count, out.cooldown_hours)
                      : out.cooling_count + ' already asked recently')
        + (n ? ' and skipped.' : ' \u2014 give them a little longer.');
    }
    if (out.failed_count) {
      msg += ' ' + out.failed_count + ' could not be emailed.';
    }
    /* Repaint FIRST, report after -- and the order is the whole reason
       this is written down. The date may have just stopped being a
       draft, which changes this panel and every per-row control in it,
       so it has to be redrawn. But the redraw replaces
       `#gigRosterStatus` with a fresh empty one, so a report written
       before it is wiped by it: the asks go out and the venue sees
       nothing happen, which is the exact failure this change exists to
       end. `say` resolves the element at call time, so after the
       repaint it writes into the new one. */
    if (_rosterMount && _rosterMount.el
        && document.body.contains(_rosterMount.el)) {
      await window._gmMountVenueRoster(_rosterMount.el, _rosterMount.gigId,
                                       _rosterMount.venueId, true);
    } else if (_rosterData) {
      _rosterData.is_draft = false;
      const el = document.getElementById('gmRosterPanel');
      if (el) el.outerHTML = _availabilityRoster(_rosterData, 'venue');
    }
    try {
      if (typeof window.invalidateGigs === 'function') window.invalidateGigs();
      if (typeof window.renderCalendar === 'function') window.renderCalendar();
    } catch (e) { /* the asks are sent; a repaint is not worth an error */ }
    say(msg, n ? '#22c55e' : '#fbbf24');
  } catch (e) {
    say((e && e.message) || 'Could not send those.', '#ef4444');
  }
};

/* Still the way to a roster that has nobody on it. Closes the modal
 * first: the search panel it reveals is on the page UNDER this dialog, so
 * leaving the modal open would scroll a hidden element into view and read
 * as the link doing nothing. Demoted from a button to a link on
 * 2026-11-23 -- it is the last resort, not the gesture.
 */
window._gmFindArtists = function (gigId) {
  const gig = (_rosterData && parseInt(_rosterData.id, 10) === parseInt(gigId, 10))
    ? _rosterData : { id: gigId };
  _gmShutAnyGigDialog();
  if (typeof window.gfFindArtistsForGig === 'function') {
    window.gfFindArtistsForGig(gig);
  }
};

/* `window._gmManageRoster` is GONE (2026-11-23). It closed the modal and
 * switched to the My Artists tab, which is navigation dressed as an
 * action: it did nothing about the night the venue was looking at, and
 * the one thing it was for -- approving somebody when there is nobody to
 * ask -- is what the link above does, from the panel that knows there is
 * nobody to ask.
 */

/* Who the venue asked and has not heard from.
 *
 * 2026-11-21. The panel said who answered yes and had no way to say who
 * never replied -- which is the list the venue chases. "Nobody has answered"
 * and "I asked four people and heard from one" are different situations and
 * this screen showed them identically.
 *
 * Collapsed, and below the roster, because it is the secondary list: the
 * acts who DID answer are what the venue came to act on. An act that matches
 * no open slot tonight is listed but marked, not hidden -- its lineup or
 * styles may simply be stale, which is worth seeing, while offering a nudge
 * would promise something `vl.pick` would refuse.
 */
/* The chase rows that are NOT already shown in the roster above.
 *
 * TWO surfaces put these lists side by side -- the panel and the Send
 * Offers dialog -- and both were showing a declined act twice the moment
 * declines were folded into the roster (2026-12-04). One helper, because
 * the de-dup rule is the same in both and two copies of it is how one
 * gets fixed and the other does not.
 *
 * See `_awaitingBlock` for why this is filtered on the client and not in
 * `awaiting_reply`, which is right to keep returning these rows.
 */
function _awaitingNotShownAbove(data) {
  const shown = new Set(
    (data.availability_roster || [])
      .map(r => parseInt(r && r.artist_id, 10))
      .filter(id => !!id));
  return (data.availability_awaiting || []).filter(
    a => !shown.has(parseInt(a && a.artist_id, 10)));
}

function _awaitingBlock(data) {
  /* NOBODY APPEARS TWICE IN ONE MODAL (2026-12-04).
   *
   * The owner, of the chase list directly after declines were folded into
   * the roster above it: *"in the pulldown below we have a duplicate"* --
   * Fifty Proof listed as "Responded — Can't Play" in both places, and
   * counted in *"Show The 1 You Could Ask"*, which is the opposite of
   * true about an act that has already said no.
   *
   * `awaiting_reply` is RIGHT to keep returning it, and that is why this
   * is filtered here rather than there. Its 2026-12-02 decision was
   * deliberate -- it lists a declined act with `said_no` and
   * `can_nudge: false` instead of dropping it, because *"a chase list
   * that silently shrinks makes a venue wonder where somebody went"* --
   * and that reasoning held while the roster showed only the acts that
   * said YES: dropping a refusal there would have left it on no list at
   * all. The Line-up tab still depends on exactly that, since its own
   * roster comes from `get_venue_availability`, which does not fold in
   * declines. Changing the service would reintroduce the 12-02 bug on
   * that surface while fixing this one.
   *
   * So the rule is about THIS PAIR OF LISTS, and it is the general one:
   * an act shown above is served better there -- sorted into the four
   * tiers, with its badge and its own sentence -- so the chase list
   * carries whoever is NOT shown above. Filtered on the whole roster and
   * not only on `said_no`, because every roster row is booked, picked,
   * available or refused, and *"you could ask"* is false of all four.
   *
   * Done FIRST, so the count, the disclosure label and the two empty
   * states all read the filtered list. Filtering further down would have
   * left "Show The 1 You Could Ask" naming a list with nothing in it --
   * one duplicate traded for one lie. */
  const list = _awaitingNotShownAbove(data);
  /* No draft arm here. `_availabilityRoster` returns '' for a draft
     before it ever calls this, so a branch for one would be a second
     answer to a question already settled one level up -- and an
     unreachable one, which reads as the thing keeping the behavior
     working. */
  if (!list.length) {
    /* SAY SO (2026-11-22). Returning '' here is why the owner read a
       picked night as having lost its controls: *"clicking gig bubble that
       venue user already picked the artist, it appears differently...they
       should have the Offer Slot and Ask buttons"*.
       Nothing had been taken away. The chase list is "who I have not heard
       from", and at that venue the one approved preferred act had already
       answered -- so the list was legitimately empty and rendered as
       absence. An empty section that draws nothing is indistinguishable
       from a broken one, and the venue reasonably concluded the buttons
       were gone.
       Two different empties, because the venue does different things about
       them: everyone answered (nothing to chase) versus there is nobody on
       the preferred list to chase at all, which is a prompt to go and
       approve some acts. */
    const answered = (data.availability_roster || []).length;
    const why = answered
      ? 'You have heard back from everyone on your preferred list for this '
        + 'date. To reach someone new, approve them as a preferred artist '
        + 'first.'
      : 'Nobody is on your preferred list for this date yet \u2014 approve '
        + 'some artists and you can ask them here.';
    return '<div style="margin-top:10px;padding-top:9px;'
      + 'border-top:1px solid rgba(255,255,255,0.08);'
      + 'font-size:0.72rem;color:var(--text-muted,#64748b);line-height:1.5;">'
      + _esc(why) + _askArtistsRow(data) + '</div>';
  }

  const gigId = parseInt(data.id, 10) || 0;
  const venueId = parseInt(data.venue_id, 10) || 0;
  const open = !!_awaitingOpen;
  /* Both doors refuse a draft, with the same sentence: an artist cannot
     SEE an unpublished date, so Ask would mail them a link that 404s and
     Offer Slot would hand them an offer for a gig that does not exist for
     anybody. The server has said so since the Ask shipped -- this stops
     the screen offering two clicks that both come back 409 (2026-11-22,
     the owner, looking at exactly that: *"venue page, clicking on draft
     gig, see the Invite and Ask buttons"*).

     The LIST still renders. Who the venue has not heard from is useful
     while drafting -- it is the reason to publish. */
  const draft = !!data.is_draft;
  const T2 = _R().TEXT;
  const rows = open ? list.map(a => {
    /* Axes and town from the shared speller, so the chase half of this
       panel, the roster half above it and the Line-up tab's rows all
       describe one act identically. The chase row used to build its own
       and had dropped Repertoire. */
    const bits = _R().axes(a);
    const where = _R().where(a);
    const aid = parseInt(a.artist_id, 10) || 0;
    /* Every reason either gesture is refused, from `gfLineupRow.askState`
       -- which the Line-up tab's chase rows call too, including the
       page-level "already asked" memory. That memory is shared because
       both surfaces live on the same page: a venue that presses Ask in
       the bubble must not be offered the same Ask on the tab, where it
       would answer 429 and read as a broken button. */
    const _as = _R().askState(a, { draft: draft,
                                   locallyAsked: _R().wasAsked(gigId, aid) });
    const can = _as.kind !== 'nofit';
    /* Answered, and the answer was no -- outranks every other arm here,
       including `draft`: an act that cannot play the night does not need
       telling that the night is unpublished. Same sentence as the Line-up
       tab's, from the same constant (2026-12-02). */
    const saidNo = _as.kind === 'saidno';
    const askable = _as.kind === 'ask';
    const asked = _as.kind === 'asked';
    return '<div style="display:flex;justify-content:space-between;'
      + 'align-items:center;gap:10px;flex-wrap:wrap;padding:7px 10px;'
      + 'margin-bottom:5px;border-radius:7px;border:1px solid '
      + 'rgba(255,255,255,0.08);background:rgba(255,255,255,0.02);">'
      + '<div style="min-width:0;">'
      + `<a href="/app/artist-profile.html?artist_id=${parseInt(a.artist_id,10)||0}" `
      + 'target="_blank" style="font-size:0.8rem;font-weight:600;'
      + 'color:var(--accent-cyan,#06b6d4);text-decoration:none;">'
      + _esc(a.artist_name) + '</a>'
      /* Approved after the venue had already asked the others about this
         night, so never asked at all -- which looks identical to an act
         that was asked and stayed silent. Same chip the Line-up tab
         shows, same condition, from the shared module. */
      + (_R().isNewToList(a)
          ? '<span style="margin-left:7px;padding:1px 7px;'
            + 'border-radius:999px;font-size:0.6rem;font-weight:700;'
            + 'letter-spacing:0.04em;text-transform:uppercase;'
            + 'background:rgba(6,182,212,0.16);'
            + 'border:1px solid rgba(6,182,212,0.45);color:#67e8f9;" '
            + 'title="' + _esc(T2.newToListTitle) + '">'
            + _esc(T2.newToListLabel) + '</span>'
          : '')
      + (bits || where
          ? '<div style="font-size:0.68rem;color:var(--text-muted,#64748b);'
            + 'margin-top:1px;">' + _esc(bits)
            + (where ? (bits ? ' \u00b7 ' : '') + _esc(where) : '') + '</div>'
          : '')
      + '</div>'
      + (saidNo
          ? '<span style="flex-shrink:0;font-size:0.68rem;color:#fca5a5;" '
            + 'title="' + _esc(T2.saidNoTitle) + '">'
            + _esc(T2.saidNoLabel) + '</span>'
          : can
          ? (draft
              ? '<span style="flex-shrink:0;font-size:0.68rem;color:#94a3b8;" '
                + 'title="' + _esc(T2.draftTitle) + '">'
                + _esc(T2.draftLabel) + '</span>'
              : '<div style="flex-shrink:0;display:flex;align-items:center;'
            + 'gap:6px;">'
            + (_inviteControl(a, aid, venueId, gigId)
               /* The button is drawn from `matching_slots`, which the
                  server now narrows past any slot with a live offer out,
                  so it drops out on its own. A control that merely
                  vanishes is the shape a dead button has -- and this row
                  is being read seconds after the venue pressed Send --
                  so say what happened, and that Ask still works. */
               || (_as.blockedByOffer
                   ? '<span style="font-size:0.68rem;max-width:230px;'
                     + 'color:var(--text-muted,#64748b);" title="'
                     + _esc(T2.promisedTitle) + '">'
                     + _esc(T2.promisedNote) + '</span>'
                   : ''))
            + (askable
                ? '<button type="button" class="_gig-btn _gig-btn-xs '
                  + '_gig-btn-cyan" '
                  + `onclick="window._gmNudge(${venueId},${gigId},${aid},this)" `
                  + 'title="' + _esc(T2.askTitle) + '">'
                  + _esc(T2.askLabel) + '</button>'
                : '<span style="font-size:0.68rem;'
                  + 'color:var(--text-muted,#64748b);"'
                  + (asked
                      ? ' title="' + _esc(T2.askedTitle) + '">'
                        + _esc(T2.askedLabel)
                      : '>' + _esc(T2.waitingLabel))
                  + '</span>')
            + '</div>')
          : '<span style="flex-shrink:0;font-size:0.68rem;color:#94a3b8;" '
            + 'title="' + _esc(T2.nofitTitle) + '">'
            + _esc(T2.nofitLabel) + '</span>')
      + '</div>';
  }).join('') : '';

  return '<div style="margin-top:10px;padding-top:9px;'
    + 'border-top:1px solid rgba(255,255,255,0.08);">'
    + '<button type="button" class="_gig-btn _gig-btn-sm _gig-btn-ghost" '
    + 'style="width:100%;" aria-expanded="' + (open ? 'true' : 'false') + '" '
    + 'onclick="window._gmAwaitingToggle()">'
    + _esc(_R().chaseToggleLabel(list, open)) + '</button>'
    + (open
        ? '<div style="margin-top:7px;">' + rows
          + _askArtistsRow(data) + '</div>'
        : '')
    + '</div>';
}

/* `_csvA` lived here and is gone (2026-11-22): every caller now goes
   through `gfLineupRow.axes`, which spells its own commas. A dead second
   speller is how a list comes to be formatted two ways. */

/* Offer Slot: offer this act a slot now, instead of asking whether they are
 * free and waiting for an answer. The stronger of the two gestures on this
 * row -- it sends a real offer the act can accept -- so it is the one that
 * names a slot, and the slot is never inferred.
 *
 * The dropdown is the SAME shape the roster rows use for Pick on a
 * multi-slot night, read at click time rather than bound at render, so a
 * re-render cannot leave a stale slot id in a handler. One matching slot
 * needs no dropdown: there is no choice to make.
 *
 * Styled quieter than Ask on purpose. Ask is the safe gesture and should
 * be the easy one; Offer Slot commits the venue to a booking if the act says
 * yes, which is why the server gates it like posting a gig. */
/* For a value dropped into a single-quoted JS string inside a
   double-quoted HTML attribute. Three layers, so three things to neutralize:
   the backslash first (or it re-escapes what follows), then the quote that
   would end the JS string, then the one that would end the attribute. A
   newline would break the attribute outright. */
function _jsStr(v) {
  return String(v == null ? '' : v)
    .replace(/\\/g, '\\\\')
    .replace(/'/g, "\\'")
    .replace(/"/g, '&quot;')
    .replace(/[\r\n]+/g, ' ');
}

function _inviteControl(a, aid, venueId, gigId) {
  const slots = a.matching_slots || [];
  if (!slots.length) return '';
  const T3 = _R().TEXT;
  const read = slots.length === 1
    ? String(parseInt(slots[0].slot_id, 10) || 0)
    : `parseInt((document.getElementById('chaseSlot_${aid}')||{}).value,10)||0`;
  const sel = slots.length === 1 ? '' :
    '<select id="chaseSlot_' + aid + '" style="background:rgba(255,255,255,0.06);'
    + 'border:1px solid rgba(255,255,255,0.15);color:var(--text-primary);'
    + 'border-radius:5px;font-size:0.7rem;padding:2px 5px;">'
    + slots.map(sl => '<option value="' + (parseInt(sl.slot_id, 10) || 0) + '">'
        + _esc(_R().slotLabel(sl)) + '</option>').join('')
    + '</select>';
  /* Two spellings of the same thing: the tooltip reads as an aside and
     wants the parentheses, the confirmation dialog is a sentence and must
     not. Built together so they cannot describe different slots. */
  const oneBare = slots.length === 1 ? _R().slotSentence(slots[0]) : '';

  /* 2026-11-22, the owner: *"Change Invite to 'Offer Slot'"*.
   * "Invite" and "Ask" read as the same gesture at a glance, which was
   * the whole confusion (*"Aren't these the same thing?"*). The two are
   * told apart by what they DO, not by their tone: one asks whether the
   * act is free, the other hands them a slot they can accept. The label
   * now says the thing.
   *
   * ABOVE the return, not inside the concatenation that builds the tag.
   * `test_this_check_does_not_read_its_own_comments` caught the first
   * placement: the button's markup is assembled across several string
   * pieces, so a comment between them lands INSIDE what a
   * `<button\b[^>]*?>` scan reads as the tag. Ninth time in this repo a
   * check has matched its own prose. */
  return sel
    + '<button type="button" class="_gig-btn _gig-btn-xs _gig-btn-violet" '
    + `onclick="window._gmInvite(${venueId},${gigId},${aid},${read},this,`
    + `'${_jsStr(a.artist_name || '')}','${_jsStr(oneBare)}')" `
    + 'title="' + _esc(_R().offerTitle(oneBare)) + '">'
    + _esc(T3.offerLabel) + '</button>';
}

let _awaitingOpen = false;

/* Ask one act about one night.
 *
 * Deliberately NOT routed through `_gmRosterPost`: that re-reads the whole
 * panel and repaints the calendar, which is right for a pick (it changes
 * what every other row may do) and wrong here. A nudge changes nothing the
 * panel shows -- the act is still awaiting a reply -- and a re-read would
 * collapse the chase list the venue is reading and lose its place in it.
 * So the one button answers for itself.
 *
 * The button is disabled for the round trip. Two clicks would be two
 * emails, and the second is the one the 48-hour cooldown exists to stop --
 * it would be refused, but the venue would read the refusal as a failure
 * of the ask that DID go. */
/* Offer one act one slot, now.
 *
 * Routed through `_gmRosterPost` and NOT through `_gmNudge`'s own fetch,
 * which is the opposite choice from the nudge and for the same reason: a
 * nudge changes nothing the panel shows, while an invite moves the act off
 * the chase list and onto the night's line-up as a sent offer. Every other
 * row's options change with it (the slot is now promised), so the panel
 * and the calendar both have to be re-read -- which is exactly what
 * `_gmRosterPost` does for Pick.
 *
 * Confirmed first. Ask is reversible and says so; this one sends an offer
 * that, accepted, is a booking the venue is charged for, and there is no
 * un-send. `gf-modals` is not loaded on both pages that carry this module,
 * so the confirm is the browser's own -- and the viewer in an artifact
 * frame is not in play here, this is the app.
 */
window._gmInvite = function (venueId, gigId, artistId, slotId, btn, name,
                             slotLabel) {
  const sid = parseInt(slotId, 10) || 0;
  const st = document.getElementById('gigRosterStatus');
  if (!sid) {
    if (st) {
      st.textContent = 'Pick which slot you are offering them first.';
      st.style.color = '#ef4444';
    }
    return;
  }

  /* The act's name is PASSED IN, not scraped off the page (2026-11-22).
     Reading `btn.closest('div').parentNode.textContent` swept up the
     row's axes line too, so the dialog opened with "Offer Test Artist
     NewLive Band · Solo, Duo, Tr this slot?" -- a name run into a
     truncated attribute list. The renderer already has the name; the DOM
     was never the place to ask. */
  const who = (name || 'this act').trim() || 'this act';

  /* Which slot, for the dialog. On a one-slot match the renderer passed
     it; on a multi-slot night the venue has just chosen from the dropdown
     and the only true answer is what is selected RIGHT NOW -- the same
     reason the slot id itself is read at click time rather than bound at
     render. Naming the wrong slot in a confirmation is worse than naming
     none. */
  let where = (slotLabel || '').trim();
  if (!where) {
    const selEl = document.getElementById('chaseSlot_' + (parseInt(artistId, 10) || 0));
    const opt = selEl && selEl.options[selEl.selectedIndex];
    if (opt && String(opt.value) === String(sid)) where = opt.textContent.trim();
  }

  const send = function () {
    /* Captured BEFORE the press changes it. `TEXT.offerLabel` is what
       this button is drawn with today and reading it back would be
       equivalent, but the capture cannot go stale against a label
       change -- which is how the sibling in `venue-lineup.js` restores
       to a hardcoded `offerLabel` and would be wrong the day that row
       grows a second wording. */
    const wasLabel = btn ? btn.textContent : '';
    if (btn) { btn.disabled = true; btn.textContent = 'Offering\u2026'; }
    _gmRosterPost('/api/venues/' + (parseInt(venueId, 10) || 0)
                  + '/lineup/invite',
                  { gig_id: parseInt(gigId, 10) || 0,
                    artist_id: parseInt(artistId, 10) || 0,
                    slot_id: sid }, 'Offering the slot',
                  /* Refused: give the button back. Every refusal here is
                     either temporary (a draft to publish, a card to fix)
                     or explains itself in the message beside it, and a
                     dead "Offering\u2026" under either reads as the press
                     having half-worked. */
                  function () {
                    if (!btn) return;
                    btn.disabled = false;
                    btn.textContent = wasLabel;
                  });
  };

  /* The site's own modal, not `window.confirm` (2026-11-22, the owner:
     *"this modal sucks. make it look like all other modals on site, font
     size color etc"*). `gf-modals` is loaded on both pages that carry
     this module, and every other confirmation on the platform goes
     through it.

     `showConfirm` escapes its message and wraps it in one <p>, so the
     text is one short sentence saying the only thing the venue needs to
     weigh: they can accept, and accepting books it. The act's type and
     line-up were in the old text and are not a decision input -- the
     venue just read that row.

     Falls back to `confirm` only when the helper is absent, because the
     alternative is sending a real offer with no confirmation at all. */
  if (typeof window.showConfirm === 'function') {
    window.showConfirm(
      'Offer this slot to ' + who + '?',
      where
        ? who + ' can accept ' + where + ' straight away, which books them. '
          + 'There is no un-send.'
        : who + ' can accept straight away, which books them. There is no '
          + 'un-send.',
      send, null,
      { tone: 'warning', confirmLabel: 'Send Offer', cancelLabel: 'Not Yet' });
    return;
  }
  if (window.confirm('Offer this slot to ' + who + '?')) send();
};

window._gmNudge = async function (venueId, gigId, artistId, btn) {
  const st = document.getElementById('gigRosterStatus');
  const say = (msg, color) => {
    if (st) { st.textContent = msg; st.style.color = color || 'var(--text-muted,#64748b)'; }
  };
  if (btn) { btn.disabled = true; btn.textContent = 'Asking\u2026'; }
  say('Asking\u2026');
  try {
    const res = await fetch('/api/venues/' + (parseInt(venueId, 10) || 0)
                            + '/lineup/nudge', {
      method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ gig_id: parseInt(gigId, 10) || 0,
                             artist_id: parseInt(artistId, 10) || 0 }),
    });
    if (!res.ok) {
      let detail = 'Could not send that (HTTP ' + res.status + ').';
      try { const j = await res.json(); if (j && j.detail) detail = j.detail; } catch (e) {}
      throw new Error(detail);
    }
    const out = await res.json().catch(() => ({}));
    window.gfLineupRow.markAsked(gigId, artistId);
    if (btn) {
      btn.textContent = window.gfLineupRow.TEXT.askedLabel;
      /* This sentence was written out here by hand, which made it the
         fifth copy of `TEXT.askedTitle` and the only one that bothered
         to read the live number. One speller now, still off the live
         number, with the static key as the stale-module fallback. */
      const _at = window.gfLineupRow.askedTitleText;
      btn.title = (typeof _at === 'function'
                     ? _at(out && out.cooldown_hours)
                     : window.gfLineupRow.TEXT.askedTitle) || '';
    }
    say('Asked ' + ((out && out.artist_name) || 'them')
        + '. They will see it by email and in their Activity Center.',
        '#22c55e');
  } catch (e) {
    /* Re-enabled on failure, because the common refusals are temporary
       from the venue's side -- a draft they can publish, a card they can
       fix -- and a dead button after a message telling them what to do
       would strand them. The cooldown is the one that is not, and it says
       so in its own sentence. */
    if (btn) {
      btn.disabled = false;
      btn.textContent = window.gfLineupRow.TEXT.askLabel;
    }
    say((e && e.message) || 'Could not send that.', '#ef4444');
  }
};

window._gmAwaitingToggle = function () {
  _awaitingOpen = !_awaitingOpen;
  const el = document.getElementById('gmRosterPanel');
  if (!el || !_rosterData) return;
  el.outerHTML = _availabilityRoster(_rosterData, 'venue');
};

/* Show More. Re-renders the panel in place rather than re-opening the modal:
 * revealing ten more names is not a change to anything, and a re-open would
 * re-fetch, scroll the body back to the top and lose the venue's place in a
 * list it is reading. Finds the panel by id so the ONE handler serves both
 * render paths -- the shared modal's body and the venue edit form's own
 * mount, which is the only one that exists for an `open` gig. */
window._gmRosterMore = function () {
  if (!_rosterData) return;
  const el = document.getElementById('gmRosterPanel');
  if (!el) return;
  const total = (_rosterData.availability_roster || []).length;
  if (_rosterShown >= total) return;
  _rosterShown = Math.min(_rosterShown + _ROSTER_MORE, total);
  el.outerHTML = _availabilityRoster(_rosterData, 'venue');
};

function _fmtT(t) {
  if (!t) return '';
  const m = String(t).match(/^(\d{1,2}):(\d{2})/);
  if (!m) return String(t);
  let hh = parseInt(m[1], 10);
  const ap = hh >= 12 ? 'PM' : 'AM';
  hh = hh % 12 || 12;
  return `${hh}:${m[2]} ${ap}`;
}

/* Pick / Unpick from the gig modal. Both re-open the modal so the panel,
 * the slot rows and the footer all come from one fresh read rather than
 * three local guesses. FastAPI's own `detail` is surfaced: `pick` refuses
 * a cancelled gig, a past date and an act whose row has already been
 * finalized, and each refusal names itself. */
/* `onFail` restores whatever the CALLER disabled before handing over
 * (2026-12-06).
 *
 * Only Offer Slot disables anything -- it sets `disabled` and "Offering\u2026"
 * so a second press cannot send a second offer -- and nothing put it back
 * on a refusal, so a 409 left a dead button under a red message. Its two
 * siblings, `onAsk` in `venue-lineup.js` and `_gmNudge` here, both
 * re-enable and both carry the same comment about why: the common
 * refusals are temporary from the venue's side (a draft it can publish, a
 * card it can fix) and a dead button beside advice is where the venue
 * gets stranded. The cooldown is the one that is not, and it says so in
 * its own sentence.
 *
 * The caller cannot do this itself: `_gmRosterPost` is async and the
 * press handler does not await it, so there is no catch on that side.
 *
 * Only on FAILURE. On success the panel is re-read and the button is
 * replaced wholesale, so restoring it would briefly re-offer a send that
 * has already gone. */
async function _gmRosterPost(path, payload, verb, onFail) {
  const st = document.getElementById('gigRosterStatus');
  const say = (msg, color) => {
    if (st) { st.textContent = msg; st.style.color = color || 'var(--text-muted,#64748b)'; }
  };
  say(verb + '\u2026');
  try {
    const res = await fetch(path, {
      method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      let detail = verb + ' failed (HTTP ' + res.status + ').';
      try { const j = await res.json(); if (j && j.detail) detail = j.detail; } catch (e) {}
      throw new Error(detail);
    }
    /* Re-read rather than patch the DOM: a pick can change what every
       other row may do (a one-slot night has no second Pick), so one
       fresh answer beats three local guesses. */
    /* 2026-11-21: and repaint the CALENDAR, not just the panel. The gig
       bubble now carries the picked act's name and its own colour, and this
       branch `return`ed without touching the calendar -- so the bubble kept
       saying OPEN until a reload. That is the same shape as the report this
       feature already produced once ("clicked it twice, something
       happened"): the work lands, nothing visibly changes, and the venue
       presses again.
       `invalidateGigs` drops the cache the bubbles are drawn from;
       `renderCalendar` redraws from the refetch. Both optional -- this
       module is shared, and the artist page has neither. */
    if (_rosterMount && _rosterMount.el && document.body.contains(_rosterMount.el)) {
      await window._gmMountVenueRoster(_rosterMount.el, _rosterMount.gigId,
                                       _rosterMount.venueId, true);
      try {
        if (typeof window.invalidateGigs === 'function') window.invalidateGigs();
        if (typeof window.renderCalendar === 'function') window.renderCalendar();
      } catch (_e) { /* the pick is already saved; a repaint is not worth an error */ }
      return;
    }
    if (typeof window._gmReopen === 'function') { window._gmReopen(); return; }
    window.location.reload();
  } catch (e) {
    say((e && e.message) || (verb + ' failed.'), '#ef4444');
    /* Its own try: a broken restore must not swallow the message, which
       is the only thing telling the venue what went wrong. */
    try { if (typeof onFail === 'function') onFail(); } catch (_r) {}
  }
}

window._gmPick = function (venueId, gigId, artistId, slotId) {
  _gmRosterPost('/api/venues/' + (parseInt(venueId,10)||0) + '/lineup/pick',
    { gig_id: parseInt(gigId,10)||0, artist_id: parseInt(artistId,10)||0,
      slot_id: (parseInt(slotId,10)||0) || null }, 'Picking');
};

window._gmUnpick = function (venueId, gigId, artistId) {
  _gmRosterPost('/api/venues/' + (parseInt(venueId,10)||0) + '/lineup/unpick',
    { gig_id: parseInt(gigId,10)||0, artist_id: parseInt(artistId,10)||0 },
    'Unpicking');
};


/* Marking availability, with the same-night check in front of it.
 *
 * 2026-11-21, the owner: *"If they marked themselves available for Venue
 * A's gig, should they be able to book a gig at another venue that night.
 * Yes they should, but should be alerted... Or vice versa, if they booked a
 * gig, but mark themselves as available on same day, they are alerted and
 * the popup gives them the choice to unbook the gig or better to leave it
 * booked, and not mark them as available."*
 *
 * This is the "vice versa" half. Note which option is NOT offered: there is
 * no "unbook the gig" button. The owner's own instinct in that sentence --
 * *"or better to leave it booked"* -- is the right one, and cancelling a
 * confirmed booking is not a side effect of a different button: it has a
 * contract behind it, it may have a charge behind it, and it belongs on the
 * booking itself where the cancellation rules are spelled out. So the
 * choice here is "mark me available anyway" or "never mind".
 *
 * Never blocks on a failed lookup. Not knowing about a conflict is a reason
 * to say nothing, not a reason to refuse the answer the act came to give.
 */
window._gmMarkAvailable = async function (gigId, artistId, date) {
  const go = () => {
    if (window._gmCbs && window._gmCbs.joinWaitlist) {
      window._gmCbs.joinWaitlist(gigId, artistId);
    } else if (typeof joinWaitlist === 'function') {
      joinWaitlist(gigId, artistId);
    }
  };
  if (!date) { go(); return; }
  let c = null;
  try {
    const res = await fetch('/api/artists/' + (parseInt(artistId, 10) || 0)
      + '/date-conflicts?date=' + encodeURIComponent(date)
      + '&exclude_gig_id=' + (parseInt(gigId, 10) || 0),
      { credentials: 'include' });
    if (res.ok) c = await res.json();
  } catch (e) { /* say nothing rather than refuse */ }
  if (!c) { go(); return; }

  const booked = c.booked || [];
  const avail = c.available || [];
  const off = c.members_off || [];
  const nobodyFree = !!c.everyone_off;

  /* 2026-11-21, the owner: *"we need to check availability with bands. Bands
   * override everything."*
   *
   * The hard case first, and it does NOT fall through to `go()`:
   * `join_waitlist` refuses this with a 409, so offering "I'm Available
   * Anyway" would be a button that can only fail. The server is still the
   * gate -- a failed lookup above leaves `c` null and this whole block is
   * skipped, which is why the refusal lives there and not only here.
   *
   * Everything else is a warning the act confirms through, because a
   * four-piece whose drummer is away is still a trio (2026-10-05). */
  if (nobodyFree) {
    /* NO LONGER A DEAD END (2026-12-06).
     *
     * This dialog used to carry OK and "Open My Availability" and nothing
     * else, because `join_waitlist` answered the same state with a 409 --
     * so offering "I'm Available Anyway" would have been a button that
     * could only fail. That refusal is gone, and the owner's reason is why
     * this screen changes with it: *"the entire thing be a soft block,
     * where the band is notified and loudly reminded ... then, regardless,
     * the band is notified and can make a decision ... it would be uniform
     * across the entire site"*. The band may field a different line-up and
     * is the only party who knows.
     *
     * So it keeps the loud warning and the shortcut to fix the calendar --
     * which stays the RECOMMENDED path, and is why that button keeps the
     * primary styling while the way through is a ghost -- and adds the way
     * through. `showStyledModal` missing still falls to `go()`: the server
     * no longer refuses, so a missing dialog must not be the thing
     * stopping the act.
     *
     * Same wording as the offer email and the in-app row, through
     * `gfMembersOffNotice` -> `member_availability.members_off_notice`. */
    if (typeof showStyledModal !== 'function') { go(); return; }
    const notice = _membersOffNotice(off, true);
    const toAvail = () => {
      /* Both overlays that can be on top of this: the bulk list draws its
       * own, and the gig modal is the shared one. Named explicitly rather
       * than guessed, so the tab the artist lands on is actually visible. */
      const bulk = document.getElementById('artistAvailBulkOverlay');
      if (bulk) bulk.remove();
      const ov = document.getElementById('modalOverlay');
      if (ov) ov.classList.add('hidden');
      if (typeof switchTab === 'function') switchTab('availability', null);
    };
    const btns = [{ text: 'Cancel', style: 'ghost' }];
    if (typeof switchTab === 'function') {
      btns.push({ text: 'Open My Availability', style: 'primary',
                  onClick: toAvail, action: toAvail });
    }
    /* Last, and a ghost: the act can do this, and it is not what we are
       recommending. The label says what it overrides rather than just
       "Continue", because a bare confirm beside a warning reads as
       dismissing the warning. */
    btns.push({ text: 'I’m Available Anyway', style: 'ghost',
                onClick: go, action: go });
    showStyledModal(
      notice.head,
      '<p style="margin:0;line-height:1.6;">' + _esc(notice.body) + '</p>'
      + (off.length ? _offList(off) : ''),
      btns, { tone: 'warning' });
    return;
  }

  if (!booked.length && !avail.length && !off.length) { go(); return; }

  const when = (r) => r.start_time
    ? ' (' + _fmtT(r.start_time) + (r.end_time ? '\u2013' + _fmtT(r.end_time) : '') + ')'
    : '';
  const list = (rows) => '<ul style="margin:6px 0 0;padding-left:20px;line-height:1.6;">'
    + rows.map(r => '<li>' + _esc(r.venue_name) + _esc(when(r)) + '</li>').join('')
    + '</ul>';

  let msg = '';
  if (booked.length) {
    msg += '<p style="margin:0 0 4px;line-height:1.6;"><strong>You are already booked that night:</strong></p>'
      + list(booked)
      + '<p style="margin:10px 0 0;line-height:1.6;color:var(--text-muted,#94a3b8);font-size:0.88rem;">'
      + 'Only say you are available if you can genuinely play both. To drop the '
      + 'booking instead, cancel it from that gig — it may have a signed contract behind it.</p>';
  }
  if (avail.length) {
    if (msg) msg += '<div style="height:10px;"></div>';
    msg += '<p style="margin:0 0 4px;line-height:1.6;"><strong>You have already told '
      + (avail.length > 1 ? 'these venues' : 'this venue') + ' you are available that night:</strong></p>'
      + list(avail)
      + '<p style="margin:10px 0 0;line-height:1.6;color:var(--text-muted,#94a3b8);font-size:0.88rem;">'
      + 'That is fine — each venue picks its own line-up. Just remember either '
      + 'of them may book you, so only hold the night open if you can play it.</p>';
  }

  if (off.length) {
    if (msg) msg += '<div style="height:10px;"></div>';
    /* One speller with the all-off arm above and with the offer email
       (2026-12-06). This block had its own wording, which was fine while
       the two cases were a warning and a refusal and said different kinds
       of thing; now that neither refuses, two hand-written sentences about
       one fact is just drift waiting to happen. */
    const partial = _membersOffNotice(off, false);
    msg += '<p style="margin:0 0 4px;line-height:1.6;"><strong>'
      + _esc(partial.head) + ':</strong></p>'
      + _offList(off)
      + '<p style="margin:10px 0 0;line-height:1.6;color:var(--text-muted,#94a3b8);font-size:0.88rem;">'
      + _esc(partial.body) + '</p>';
  }

  if (typeof showStyledModal !== 'function') { go(); return; }
  /* The title has to match what is actually in the message: a band member
   * being away is not "something that night", and the old fixed title read
   * as a non sequitur the moment this dialog grew a third reason. */
  const title = (booked.length || avail.length)
    ? 'You Already Have Something That Night'
    : (off.length > 1 ? 'Some Of Your Line-Up Is Away'
                      : 'Someone In Your Line-Up Is Away');
  showStyledModal(title, msg, [
    { text: 'Never Mind', style: 'ghost' },
    { text: "I'm Available Anyway", style: 'primary', onClick: go, action: go },
  ], { tone: 'warning' });
};


/* THE ONE SENTENCE ABOUT MEMBERS BEING AWAY (2026-12-06).
 *
 * The twin of `member_availability.members_off_notice`, and
 * `tests/js/a_member_off_is_a_warning.js` compares the two value by value.
 * They have to agree because one night is described on three surfaces by
 * two languages: this dialog, the offer email and the in-app offer row.
 *
 * `all_off` picks the SEVERITY and never whether to warn -- no surface
 * refuses on this any more. `forOffer` switches booking to accepting,
 * because an offer already names a date and a slot.
 *
 * A self row is passed through as "you": `members_off` marks `is_self` for
 * exactly that reason, and reading your own name in the third person in a
 * warning about your own calendar is confusing. The substitution is HERE
 * rather than in the shared speller because the offer EMAIL goes to every
 * member of the band, where "you" would be wrong about all but one of
 * them -- so the speller stays name-based and this is the one caller that
 * knows who is reading.
 */
function _membersOffNotice(off, allOff, forOffer) {
  const who = (off || [])
    .map(m => (m && m.is_self) ? 'you' : String((m && m.name) || '').trim())
    .filter(n => n);
  if (!who.length) return { head: '', body: '' };
  const joined = who.length === 1 ? who[0]
    : who.slice(0, -1).join(', ') + ' and ' + who[who.length - 1];
  const verb = forOffer ? 'accept' : 'book';
  if (allOff) {
    return {
      head: 'Nobody in your line-up is free that night',
      body: 'Every member of your line-up has marked that date off ('
        + joined + '). You can still ' + verb + ' this — you know your '
        + 'line-up and we do not — but do not ' + verb + ' it unless '
        + 'you are sure somebody can actually play. We recommend clearing '
        + 'the date on your Availability calendar first, so the rest of '
        + 'GigsFill stops telling people you are away.',
    };
  }
  return {
    head: 'Someone in your line-up is away that night',
    body: joined + ' marked that date off. A four-piece without its drummer '
      + 'is still a trio, so this is yours to judge — just do not '
      + verb + ' it unless you know the line-up works without them. If it '
      + 'does not, clear the date on your Availability calendar instead.',
  };
}
window.gfMembersOffNotice = _membersOffNotice;


/* Who is away, as a list. `is_self` is "You" rather than their own name --
 * `members_off` marks it for exactly this, and reading your own name in the
 * third person in a warning about your own calendar is confusing. `locked`
 * rows are members DERIVED as busy with another band; the reason is not shown
 * here, because a band is told that its singer is unavailable and never who
 * with (see `_member_blackouts_for_gig`). */
function _offList(off) {
  return '<ul style="margin:6px 0 0;padding-left:20px;line-height:1.6;">'
    + (off || []).map(m => '<li>'
        + (m.is_self ? 'You' : _esc(m.name || 'A member'))
        + '</li>').join('')
    + '</ul>';
}


/* The other direction. Confirmed first, because the venue may already have
 * picked this act for the night (silently -- Phase 1's rule) and the artist
 * cannot see that, so a mis-click costs them a booking they never knew was
 * coming. The copy says what withdrawing does, not what it might cost,
 * because saying "you may already be in their line-up" would be the
 * confirmation Phase 1 exists to withhold.
 *
 * `not_declared` is a success: the payload this button was drawn from can
 * be seconds old, and "you were not available anyway" is not something the
 * artist can act on. Only a FINALIZED date refuses -- by then it is a
 * booking, and the server says so. */
window._gmUnmarkAvailable = async function (gigId, artistId, date, venueName) {
  const run = async () => {
    /* FIRST, before the await. `gf-modals` keeps a dialog OPEN when the
     * button handler returns a Promise -- deliberately, so a handler doing
     * inline validation can surface the error in the body the user is
     * looking at -- and makes the HANDLER responsible for closing it. This
     * one is async and closed nothing, so "Take Back This Date?" sat there
     * after the click while the withdrawal and the calendar refresh both
     * happened behind it. The reported symptom was *"button not working"*,
     * and the button worked perfectly: it was the dialog that never left.
     *
     * Closed up front rather than after the response, which is also what
     * the MARK path does (`go` is sync, so gf-modals closes it on click).
     * It keeps the two halves of this feature behaving the same way, and
     * the failure path below opens its own dialog -- surfacing that under
     * a confirmation still on screen is the second half of the same bug. */
    if (typeof closeAllModals === 'function') closeAllModals();
    try {
      const r = await fetch('/api/gigs/' + (parseInt(gigId, 10) || 0)
        + '/availability?artist_id=' + (parseInt(artistId, 10) || 0),
        { method: 'DELETE', credentials: 'include' });
      let body = null;
      try { body = await r.json(); } catch (_) { body = null; }
      if (!r.ok) {
        const msg = (body && body.detail)
          || 'Could not withdraw your availability. Please try again.';
        if (typeof showStyledModal === 'function') {
          showStyledModal('Could Not Withdraw',
            '<p style="line-height:1.6;">' + _esc(msg) + '</p>',
            [{ text: 'OK', style: 'ghost' }], { tone: 'warning' });
        }
        return;
      }
      /* Same order as the mark path: the id set and the calendar first and
       * awaited, so the modal that re-opens is drawn over a calendar that
       * already agrees with it. */
      if (typeof window.loadArtistAvailability === 'function') {
        await window.loadArtistAvailability();
      }
      if (typeof window.renderCalendar === 'function') window.renderCalendar();
      /* Both availability screens, if either is open. Named explicitly
       * rather than through one dispatcher because each module owns its
       * own hook and neither may overwrite the other's. */
      if (typeof window._abgRefreshAvailabilityLists === 'function') {
        window._abgRefreshAvailabilityLists();
      }
      if (typeof window._abgAvailBulkRefresh === 'function') {
        window._abgAvailBulkRefresh();
      }
      /* Re-open the gig modal only if that is where this started. The
       * same handler is wired to the Un-Available button in the artist's
       * "All Booked Gigs" table, and re-opening the gig modal from there
       * would stack a second overlay on top of the list the artist was
       * reading. Asked of the DOM rather than taken as a parameter so a
       * third call site cannot forget to pass it. */
      const _ov = document.getElementById('modalOverlay');
      const _cameFromGigModal = !!_ov && !_ov.classList.contains('hidden');
      if (_cameFromGigModal && typeof window.openGigFromDayModal === 'function') {
        window.openGigFromDayModal(gigId);
      } else if (_cameFromGigModal && window._gmClose) {
        window._gmClose();
      }
    } catch (e) {
      if (typeof showStyledModal === 'function') {
        showStyledModal('Could Not Withdraw',
          '<p style="line-height:1.6;">Something went wrong. Please try again.</p>',
          [{ text: 'OK', style: 'ghost' }], { tone: 'warning' });
      }
    }
  };
  if (typeof showStyledModal !== 'function') { await run(); return; }
  const where = venueName ? ' at ' + _esc(venueName) : '';
  showStyledModal('Take Back This Date?',
    '<p style="margin:0;line-height:1.6;">You told this venue you could play'
    + where + '. Withdrawing takes you off their list for this night, and '
    + 'they will not be able to pick you for it.</p>'
    + '<p style="margin:10px 0 0;line-height:1.6;color:var(--text-muted,#94a3b8);'
    + 'font-size:0.88rem;">You can mark yourself available again at any time '
    + 'while the date is still open.</p>',
    [
      { text: 'Never Mind', style: 'ghost' },
      { text: 'Mark Un-Available', style: 'danger', onClick: run, action: run },
    ], { tone: 'warning' });
};


function _closeBtn(close) {
  return `<button class="_gig-btn _gig-btn-ghost" onclick="window._gmClose && window._gmClose()">Close</button>`;
}

function _commit(html, actionsHtml) {
  return { html, actionsHtml };
}

/* ── Mount into DOM ───────────────────────────────────────────────────────── */
function mountGigModal(result, bodyEl, titleText) {
  if (!result || !bodyEl) return;
  const { html, actionsHtml } = result;
  bodyEl.innerHTML = html + `<div id="gigModalActionsRow">${actionsHtml}</div>`;
  const ma = document.getElementById('modalActions');
  if (ma) { ma.innerHTML = ''; ma.style.display = 'none'; }
  const titleEl = document.getElementById('modalTitle');
  if (titleEl && titleText) titleEl.textContent = titleText;
  // 2026-08-07: fill the (Venue Gig Details) link slot when the viewer
  // is an artist. venueGigDetails.mountLinks is idempotent + async;
  // safe to no-op when the module isn't loaded on this page.
  if (window.venueGigDetails && window.venueGigDetails.mountLinks) {
    window.venueGigDetails.mountLinks(bodyEl);
  }
}

/* ── Waitlist open-slot confirmation modal ────────────────────────────────── */
window._gmShowWlConfirm = function() {
  const gigId    = window._gmWlGigId;
  const artistId = window._gmWlArtistId;
  const doJoin   = () => {
    window._gmCbs && window._gmCbs.joinWaitlist
      ? window._gmCbs.joinWaitlist(gigId, artistId)
      : (typeof joinWaitlist === 'function' && joinWaitlist(gigId, artistId));
  };
  if (typeof showStyledModal === 'function') {
    showStyledModal(
      'Other Slots Available',
      `<p style="color:#e5e5e5;text-align:center;line-height:1.7;">
        There are still open slots on this gig you can book directly.<br><br>
        Do you want to join the waitlist for this specific slot instead?
      </p>`,
      [
        { text: 'Book an Open Slot', style: 'ghost', action: () => {} },
        { text: 'Join Waitlist Anyway', style: 'primary', action: doJoin }
      ]
    );
  } else {
    doJoin();
  }
};

/* The venue edit form's door into the roster above.
 *
 * On the venue calendar an `open` gig does NOT open this shared modal --
 * `venue.create-gigs.js` opens its own edit form -- and that is exactly the
 * state in which availability exists. So the panel is rendered from here
 * (one renderer, one look) into whatever element that form hands over.
 *
 * Draws nothing at an `artist_books` venue and nothing on an error: an
 * empty panel is a missing feature, a wrong one is a venue planning a
 * night around a roster that is not real. */
let _rosterMount = null;

window._gmMountVenueRoster = async function (el, gigId, venueId, venueBooks) {
  if (!el) return;
  _rosterMount = { el: el, gigId: gigId, venueId: venueId };
  if (venueBooks === false) { el.innerHTML = ''; return; }
  try {
    const res = await fetch('/api/venues/' + (parseInt(venueId, 10) || 0)
                            + '/gigs/' + (parseInt(gigId, 10) || 0)
                            + '/availability', { credentials: 'include' });
    if (!res.ok) { el.innerHTML = ''; return; }
    const data = await res.json();
    /* The endpoint reports the venue's mode. An `artist_books` venue has no
       availability rows, and the empty state would otherwise tell it that
       nobody had answered a question it never asked. */
    if (data.venue_books === false) { el.innerHTML = ''; return; }
    el.innerHTML = _availabilityRoster({
      id: data.gig_id, venue_id: data.venue_id, venue_books: true,
      is_draft: data.is_draft, availability_roster: data.roster || [],
      availability_awaiting: data.awaiting || [],
      /* The third feed (2026-11-24). Without it this mount -- the ONLY
         one an `open` gig reaches, since the venue calendar opens its own
         edit form rather than the shared modal -- would render the panel
         with no offers block at all, which is precisely the screen the
         owner reported. */
      availability_offers: data.offers || [],
    }, 'venue');
  } catch (e) {
    el.innerHTML = '';
  }
};

window.fetchModalData   = fetchModalData;
window.renderGigModal   = renderGigModal;
window.mountGigModal    = mountGigModal;
