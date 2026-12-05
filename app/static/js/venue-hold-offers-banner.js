/* venue-hold-offers-banner.js — the Pending Offers banner on
 * venue-create-gigs.
 *
 * Mirror of hold-offers-banner.js but from the venue perspective.
 * Polls /api/me/venue-hold-offers on load + every 60s. Renders one
 * bubble per held gig the venue user can manage. Each bubble shows:
 *   - 🔒 gig date + title
 *   - For active: "Offered to <artist-name> · X hours left"
 *                  + queued/declined counts
 *   - For exhausted: red flashing border + "Open to All" / "Cancel Gig" buttons
 *
 * Filtered to the current venue_id in the URL so a multi-venue user
 * only sees the venue they're currently viewing (mirrors the artist
 * banner's artist_id filter).
 */
(function () {
  const POLL_MS = 60_000;
  const BANNER_ID = 'venueHoldOffersBanner';

  function _esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
      '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
    }[c]));
  }

  function _fmtTimeLeft(h) {
    if (h == null) return '';
    const totalMins = Math.round(h * 60);
    if (totalMins <= 0) return 'expiring now';
    if (totalMins < 60) return `${totalMins} ${totalMins === 1 ? 'minute' : 'minutes'} left`;
    const hrs = Math.round(h);
    if (hrs < 24) return `${hrs} ${hrs === 1 ? 'hour' : 'hours'} left`;
    const days = Math.round(h / 24);
    return `${days} ${days === 1 ? 'day' : 'days'} left`;
  }

  /* "Fri, Dec 4", through `gfLineupRow.fmtDay` -- the ONE date speller
     for all four summary panels since 2026-12-05. This copy was already
     right about the two things that matter (no year, and `T00:00:00` so
     the bare date is not read as UTC midnight and printed a day early);
     what it could not fix on its own is that two of the other three
     disagreed with it, which made the shared date COLUMN a different
     width in two panels. */
  function _fmtDate(d) {
    if (!d) return '';
    try {
      if (window.gfLineupRow
          && typeof window.gfLineupRow.fmtDay === 'function') {
        return window.gfLineupRow.fmtDay(d);
      }
      const dt = new Date(d + 'T00:00:00');
      if (isNaN(dt.getTime())) return d;
      return dt.toLocaleDateString('en-US', {
        weekday: 'short', month: 'short', day: 'numeric'
      });
    } catch (_) { return d; }
  }

  /* THE PANEL'S CHROME ACCENT, shared by all four summary panels since
     2026-12-05 (the owner: *"I prefer the soothing blue color pallette we
     have for 'Open Gigs' section button...make them all have them save
     pleasant color pallette."*). `gfLineupRow.PANEL_ACCENT` is the one
     definition; `--vb-accent-panel` in `venue-banners.css` is the same
     value for the CSS side, pinned against it by
     `tests/test_the_two_banners_line_up.py`.

     WHAT KEEPS ITS COLOUR: everything inside a row that means a STATE --
     the red flash on a date that needs a decision, the countdown turning
     red near its deadline, "N declined" / "N timed out". Those are facts
     about a night; the card around them is furniture. */
  function _accent() {
    try {
      if (window.gfLineupRow && window.gfLineupRow.PANEL_ACCENT) {
        return window.gfLineupRow.PANEL_ACCENT;
      }
    } catch (e) { /* fall through */ }
    return '124, 107, 255';
  }

  /* What has happened, what has not, and what to do -- the three-part
     line every one of these panels carries under its headline.
     2026-12-05: this panel had none, so it was a count with a list under
     it and nothing saying that an offer binds nobody until it is
     accepted, which is the thing a venue reading this list most needs. */
  function _explainHtml(n, needsAction) {
    const these = n === 1 ? 'this date' : 'these dates';
    const it = n === 1 ? 'it' : 'them';
    let h = (n === 1 ? 'You have sent an offer for ' : 'You have sent offers for ')
      + these + ' and are <strong style="color:#c4b5fd;">waiting on the '
      + (n === 1 ? 'artist' : 'artists') + '</strong> \u2014 '
      + (n === 1 ? 'it is' : 'they are') + ' not booked until an act '
      + 'accepts. An offer nobody answers by its deadline comes back to '
      + 'you. ';
    if (needsAction) {
      h += '<span style="color:#fca5a5;font-weight:600;">'
        + (needsAction === 1 ? 'One date has' : needsAction + ' dates have')
        + ' run out of artists and '
        + (needsAction === 1 ? 'needs' : 'need')
        + ' your call.</span> ';
    }
    return h + 'Click a date to open the gig.';
  }

  function _currentVenueId() {
    try {
      const params = new URLSearchParams(window.location.search);
      const v = parseInt(params.get('venue_id'), 10);
      return Number.isFinite(v) && v > 0 ? v : null;
    } catch (_) { return null; }
  }

  // Install the keyframe once. Exhausted bubbles get a pulsing red border
  // so the venue can't miss that a gig needs them to pick Open-to-All or
  // Cancel.
  function _installStyles() {
    if (document.getElementById('vhob-styles')) return;
    const st = document.createElement('style');
    st.id = 'vhob-styles';
    // !important on every animated property to beat the inline style
    // we set on the bubble (inline styles otherwise win over rules,
    // but with !important the animation wins). Cycle alternates a deep
    // red panel with a softer pink-tinted panel so it reads as a flash
    // even on dark backgrounds. box-shadow also pulses outward.
    st.textContent = `
      @keyframes vhob-flash {
        0%, 100% {
          background-color: rgba(239,68,68,0.18) !important;
          border-color: #ef4444 !important;
          box-shadow: 0 0 0 0 rgba(239,68,68,0.65), 0 0 14px 0 rgba(239,68,68,0.35) !important;
        }
        50% {
          background-color: rgba(239,68,68,0.05) !important;
          border-color: #fca5a5 !important;
          box-shadow: 0 0 0 8px rgba(239,68,68,0.0), 0 0 22px 4px rgba(239,68,68,0.55) !important;
        }
      }
      .vhob-flash { animation: vhob-flash 1.2s ease-in-out infinite !important; }
    `;
    document.head.appendChild(st);
  }

  async function load() {
    const banner = document.getElementById(BANNER_ID);
    if (!banner) return;
    _installStyles();
    let data;
    try {
      const res = await fetch('/api/me/venue-hold-offers', { credentials: 'include' });
      if (!res.ok) return;
      data = await res.json();
    } catch (_) { return; }
    const vid = _currentVenueId();
    let offers = (data && data.offers) || [];
    if (vid != null) {
      offers = offers.filter(o => parseInt(o.venue_id, 10) === vid);
    }
    if (!offers.length) {
      banner.innerHTML = '';
      banner.style.marginBottom = '';
      /* The count `venue-alert-strip.js` reads for this panel's button
         (2026-12-04). Set on BOTH paths, or a count left over from a
         busy day keeps a button lit over an empty panel. */
      banner.setAttribute('data-gf-count', '0');
      return;
    }
    banner.style.marginBottom = '20px';
    /* OFFERS OUT, not `needs_action`. The button says how many things
       are under it, and every offer is one of them -- an exhausted one
       needs a decision and a live one is a clock the venue wants to
       see. `needs_action` is the stronger state and it is already in
       the panel's own heading (*"N need your call"*), where it belongs:
       the number on the button has to match what opening it shows, or
       the venue counts the rows and finds a different answer. */
    banner.setAttribute('data-gf-count', String(offers.length));
    const needsActionCount = offers.filter(o => o.needs_action).length;

    /* FLAT, ONE ROW PER NIGHT (2026-12-05, the owner: *"Pending Offers
       button, make this look exactly like the other buttons like 'Ready
       to Finalize' button. don't need the first line 'Recurring series ·
       Fri, Dec 4 → Fri, Dec 4 (1 of 1 date in rotation · 0/2 slots
       booked)', instead just have the same info as Ready to Finalize
       'Sat, Dec 5  7:00 PM - 9:00PM  Test Artist New (2 hours left)'."*)

       A recurring series used to collapse into a summary row with a
       toggle, a 🔁, a date range and a slot tally, expanding to the
       dates underneath. It was built for a 26-week residency and the
       calendar in front of him is a 1-date "series", where the header
       said *"1 of 1 date in rotation"* above the one row it was hiding
       -- a wrapper costing a line, a click and a sentence to say
       nothing. These panels are a SCAN of what needs attention, so one
       row per night is the shape, the same as the other three.

       WHAT WENT WITH IT: the two series-level bulk buttons (Open To All
       · Series, Delete Empty Slots · Series). Every exhausted date still
       carries its own pair in its own row, so no capability is lost --
       only the ability to press them once for a whole residency.
       `_seriesOpenAll` / `_seriesCancelAll` are REMOVED rather than left
       unused: a dead handler with a confident name is what the next
       reader wires up again (CLAUDE.md on `roster_only_sql`).

       EXHAUSTED FIRST, then by date -- what needs a decision before what
       is merely ticking. That was `standalone`'s own sort and it now
       governs the whole list. */
    const rows = offers.slice().sort((a, b) => {
      const aE = a.hold_status === 'exhausted' ? 0 : 1;
      const bE = b.hold_status === 'exhausted' ? 0 : 1;
      if (aE !== bE) return aE - bE;
      return (a.gig_date || '').localeCompare(b.gig_date || '');
    });

    /* PENDING OFFERS, not "pending holds" (2026-12-02, the owner:
       *"venue calendar, banner say PENDING HOLDS, change to PENDING
       OFFERS"*).

       "Hold" is this codebase's internal word -- `hold_status`,
       `gig_waitlist`, `/hold/respond/{token}`, the rotation -- and it had
       leaked onto the one line a venue reads above its calendar. A venue
       does not hold anything: it has made an OFFER and is waiting on an
       artist to answer. The IDs and the feed keep the old word -- the
       element is still `#venueHoldOffersBanner` and the endpoint still
       `/api/me/venue-hold-offers` -- because that is the address, not the
       label (the `lineup` / "Gig Line-Up" split of the same day).

       BOTH ARMS SAY IT. A change to one only reads correctly whenever
       nothing is exhausted, which is the hardest kind of copy bug to
       notice.

       THE WORDS ONLY: the COUNT is rendered beside them as the big number
       every other panel's headline opens with (2026-12-05, the owner:
       *"Pending Offers button, make this look exactly like the other
       buttons like 'Ready to Finalize' button."*). `.vb-head-label` still
       wraps both, so its rendered text is unchanged ("1 Pending Offer").

       TITLE CASE, and `.vb-head-label` no longer uppercases: it was the
       one heading in a row of four that SHOUTED, which is CLAUDE.md's
       "a lone label out of case reads as a fault" inverted. */
    const headerLabel = needsActionCount
      ? `Pending Offer${offers.length === 1 ? '' : 's'} \u00b7 ${needsActionCount} Need${needsActionCount === 1 ? 's' : ''} Your Call`
      : `Pending Offer${offers.length === 1 ? '' : 's'}`;

    /* THE READY TO FINALIZE CARD, value for value (2026-12-05): the
       dashed tinted card, a headline of a big number plus words, one
       explanatory line, then a dashed rule over a scrolling list of rows
       that each open their gig. This was a solid-bordered `.vb-card` with
       a padlock and an uppercase label -- the shape the other three
       panels were moved off over 12-04 and 12-05, so it was the last one
       still looking like the old pair of banners.

       The accent is `gfLineupRow.PANEL_ACCENT`, shared by all four.

       The padlock went with the chrome: it was the one icon in the row of
       four headings, and a pending offer is not a locked thing -- the
       lock was the old internal word showing through in a glyph after the
       LABEL itself had been corrected on 12-02. */
    const A = _accent();
    banner.innerHTML = `
      <div class="vb-card" style="margin:0 0 12px;border-radius:10px;
        background:rgba(${A},0.07);
        border:1px dashed rgba(${A},0.55);padding:10px 12px;">
        <div style="display:flex;gap:12px;align-items:center;
          flex-wrap:wrap;">
          <div style="flex:1;min-width:220px;font-size:0.85rem;
            font-weight:700;line-height:1.5;color:var(--text,#e2e8f0);">
            <span class="vb-head-label"><span style="color:#a78bfa;
              font-size:1.02rem;font-weight:800;margin-right:4px;"
              >${offers.length}</span> ${_esc(headerLabel)}</span>
          </div>
        </div>
        <div style="font-size:0.76rem;color:var(--text-gray,#94a3b8);
          margin-top:3px;line-height:1.5;">${_explainHtml(
            offers.length, needsActionCount)}</div>
        <div class="vb-rows" style="margin-top:8px;max-height:220px;
          overflow-y:auto;border-top:1px dashed rgba(${A},0.3);
          padding-top:4px;">
          ${rows.map(_rowHtml).join('')}
        </div>
      </div>
    `;
    banner.querySelectorAll('.vhob-open').forEach(btn => {
      btn.addEventListener('click', () => _openToAll(parseInt(btn.dataset.gig, 10), btn));
    });
    /* The hand-booking venue's replacement for Open to All. Pure
       navigation -- it sends nothing and changes nothing, so there is no
       confirmation and no POST. Guarded by `typeof` because this banner
       also loads on pages that do not carry the calendar's search panel;
       there the button simply does nothing rather than throwing, and the
       row's own click still opens the gig. */
    banner.querySelectorAll('.vhob-find').forEach(btn => {
      btn.addEventListener('click', () => {
        if (typeof window.gfFindArtistsForGig === 'function') {
          window.gfFindArtistsForGig({ id: parseInt(btn.dataset.gig, 10) });
        }
      });
    });
    banner.querySelectorAll('.vhob-cancel').forEach(btn => {
      btn.addEventListener('click', () => _cancelGig(parseInt(btn.dataset.gig, 10),
        btn.dataset.date, btn.dataset.title, btn));
    });

    /* The row itself opens the gig. Bound AFTER the buttons above, and
       filtered on what was actually pressed: an exhausted row carries
       Open to All (or, at a hand-booking venue, Find New Artists) and
       Cancel Gig/Slots, and a click on any of those must do that and
       nothing else. `closest` rather than a target
       check because the press usually lands on the text INSIDE the
       button. */
    banner.querySelectorAll('.vb-row[data-gig]').forEach(row => {
      const gid = parseInt(row.dataset.gig, 10);
      if (!gid) return;
      const go = (ev) => {
        if (ev && ev.target && ev.target.closest(
              'button, a, select, input, textarea')) {
          return;
        }
        if (typeof window.openGigById !== 'function') {
          // The calendar script owns the modal. Without it there is
          // nothing to open, and a dead click is worse than a plain row.
          console.warn('openGigById missing; hold-offer row cannot open');
          return;
        }
        try { window.openGigById(gid); }
        catch (e) { console.error('openGigById failed from hold row:', e); }
      };
      row.addEventListener('click', go);
      row.addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); go(ev); }
      });
    });
  }


  /* WHEN THE NIGHT RUNS (2026-12-05). This banner printed no time at
   * all, so the one list a venue reads about dates already in flight was
   * the only one of the four that did not say when they run.
   *
   * `span_start` / `span_end` come off the feed, resolved by
   * `services/gig_span.py` -- this payload is one row per held gig across
   * every venue a user manages and hydrates no slots, so the span cannot
   * be worked out here. `gfLineupRow.timeSpan` reads those two fields
   * with the same precedence it applies to a real slot array, which is
   * why there is one formatter and not a second spelling for this feed.
   *
   * Guarded, and silent on failure: a stale `gf-lineup-row.js` must cost
   * this banner its time column and not its rows. */
  function _span(o) {
    try {
      if (window.gfLineupRow
          && typeof window.gfLineupRow.timeSpan === 'function') {
        return window.gfLineupRow.timeSpan(o);
      }
    } catch (e) { /* fall through */ }
    return '';
  }

  function _rowHtml(o) {
    /* Plain text now: `.vb-title` owns the colour, the weight and the
       ellipsis, so the row cannot style its own column differently from
       the banner above it. The quotes go too -- a column of quoted
       titles reads as noise once they are all aligned. */
    const titleText = o.gig_title ? _esc(o.gig_title) : '';
    const date = _fmtDate(o.gig_date);
    const isExhausted = o.hold_status === 'exhausted';

    // Build the per-gig status line
    let statusLine = '';
    if (isExhausted) {
      // Truthful breakdown by actual artist state (Jul 2026 — replaces
      // the generic "All N declined or expired" which lumped freq
      // conflicts and series-accept-elsewhere into the wrong bucket).
      // Each segment is a hover-tooltip with the artist names.
      const parts = [];
      const _names = (arr) => arr.map(a => a.artist_name || `Artist ${a.artist_id}`).join('\n');
      if ((o.declined_artists || []).length) {
        parts.push(
          `<span title="${_esc(_names(o.declined_artists))}" style="color:#fca5a5;font-weight:600;cursor:help;border-bottom:1px dotted #fca5a5;">${o.declined_artists.length} declined</span>`
        );
      }
      if ((o.expired_artists || []).length) {
        parts.push(
          `<span title="${_esc(_names(o.expired_artists))}" style="color:#fbbf24;font-weight:600;cursor:help;border-bottom:1px dotted #fbbf24;">${o.expired_artists.length} timed out</span>`
        );
      }
      if ((o.freq_blocked_artists || []).length) {
        const detail = o.freq_blocked_artists.map(a =>
          `${a.artist_name || 'Artist '+a.artist_id} (played ${a.days_apart}d ${a.direction})`
        ).join('\n');
        parts.push(
          `<span title="${_esc(detail)}" style="color:#fcd34d;font-weight:600;cursor:help;border-bottom:1px dotted #fcd34d;">${o.freq_blocked_artists.length} freq-blocked</span>`
        );
      }
      if ((o.booked_elsewhere_artists || []).length) {
        const detail = o.booked_elsewhere_artists.map(a =>
          `${a.artist_name || 'Artist '+a.artist_id} → booked ${a.other_date}`
        ).join('\n');
        parts.push(
          `<span title="${_esc(detail)}" style="color:#86efac;font-weight:600;cursor:help;border-bottom:1px dotted #86efac;">${o.booked_elsewhere_artists.length} booked other date${o.booked_elsewhere_artists.length === 1 ? '' : 's'}</span>`
        );
      }
      const summary = parts.length
        ? parts.join(' <span style="color:var(--text-muted);">·</span> ')
        : '<span style="color:#fca5a5;font-weight:600;">No artists left</span>';
      statusLine = `<span style="color:#fca5a5;font-weight:600;font-size:0.82rem;">Exhausted — </span><span style="font-size:0.82rem;">${summary}</span><span style="color:var(--text-muted);font-size:0.82rem;"> · pick a next step</span>`;
    } else if (o.current_offer) {
      const co = o.current_offer;
      const hrs = co.hours_remaining;
      const urgent = hrs != null && hrs < 6;
      const color = urgent ? '#ef4444' : '#fcd34d';
      // "declined" was misleading — it lumped together explicit declines,
      // expired offers, AND artists who couldn't accept due to frequency
      // conflicts or who booked another date in the series. Removed from
      // the banner. The hold-management panel shows per-artist detail.
      const queuedExtra = o.queued_count
        ? ` <span style="color:var(--text-muted);font-weight:500;">· ${o.queued_count} queued</span>`
        : '';
      statusLine = `
        <span style="color:var(--text);font-size:0.82rem;">
          Offered to: <span style="color:#a78bfa;font-weight:700;">${_esc(co.artist_name)}</span>
          <span style="color:${color};font-weight:600;">(${_fmtTimeLeft(hrs)})</span>
          ${queuedExtra}
        </span>`;
    } else {
      // Active hold but no current offer — typically a transitory state
      // (between offers). Just show queued count.
      const queuedTxt = o.queued_count
        ? `${o.queued_count} queued`
        : 'Advancing to next artist…';
      statusLine = `<span style="color:var(--text-muted);font-size:0.82rem;">${queuedTxt}</span>`;
    }

    /* "Open to All" is a promise the server refuses at a venue that
       books its own line-up: `block_direct_booking` 409s all three
       booking doors on the MODE, whatever `hold_status` says, so the
       night opens to nobody and the button does nothing an artist can
       use (2026-12-03, the owner: *"'Open to All' button is meaningless,
       gigs are always open to preferred artists to show they are
       available, artists never book own gigs ... Instead maybe we have
       'Find New Artists' button and it takes them to the search artist
       page at the top of calendar?"*).

       So the hand-booking venue gets the gesture that DOES help -- the
       same `gfFindArtistsForGig` door the gig modal's own "Search For
       New Artists" button uses, which opens the panel at the top of the
       calendar with this night's requirements already set as filters.
       It is navigation, not a send, so it needs no confirmation.

       The mode comes off the payload (`venue_books`), never from a
       lookup here: this handler sees only this row, and a branch guessed
       locally would take the artist_books arm every time -- which is the
       exact wording being removed. */
    const vBooks = !!o.venue_books;
    /* BLACK ON THIS GREEN (2026-12-03, the owner, having asked for it on
       the publish buttons: *"make sure black text over green buttons are
       on gig lineup too, check everywhere."*)
    
       These two are the only other solid-`#10b981` buttons on this page,
       and they sit a few hundred pixels from the publish ones -- one
       green pill with white text beside another with black reads as a
       rendering fault. It is the rule `.calendar .gig.open` on this very
       page already follows and `gf-lineup-row.js` names: light text on
       this green is washed out.
    
       Read from the shared pair when that module is loaded, with the
       literals as the fallback arm: this banner renders on a page where
       it is, but a stale cached copy of one file beside a fresh copy of
       another is exactly what the `?v=` convention exists for, and an
       unreadable button is worse than a duplicated hex. */
    const _GT = (window.gfLineupRow && window.gfLineupRow.TEXT) || {};
    const GFILL = _GT.publishFill || '#10b981';
    const GTEXT = _GT.publishOnFill || '#000000';
    const primary = vBooks
      ? `<button type="button" class="vhob-find" data-gig="${parseInt(o.gig_id, 10)}"
          data-tooltip="Open the artist search at the top of your calendar, filtered to what this night needs. Nothing is sent."
          style="padding:6px 14px;background:${GFILL};border:none;border-radius:5px;color:${GTEXT};cursor:pointer;font-size:0.78rem;font-weight:700;">Find New Artists</button>`
      : `<button type="button" class="vhob-open" data-gig="${parseInt(o.gig_id, 10)}"
          data-tooltip="Open the remaining slots to all artists."
          style="padding:6px 14px;background:${GFILL};border:none;border-radius:5px;color:${GTEXT};cursor:pointer;font-size:0.78rem;font-weight:700;">Open to All</button>`;

    // Action buttons row — only shown when exhausted.
    const actions = isExhausted ? `
      <div style="display:flex;gap:8px;margin-top:8px;flex-wrap:wrap;">
        ${primary}
        <button type="button" class="vhob-cancel" data-gig="${parseInt(o.gig_id, 10)}"
          data-date="${_esc(o.gig_date)}" data-title="${_esc(o.gig_title || '')}"
          data-tooltip="Either cancel this entire gig, or just the remaining unbooked slots."
          style="padding:6px 14px;background:transparent;border:1px solid #dc2626;border-radius:5px;color:#f87171;cursor:pointer;font-size:0.78rem;font-weight:600;">Cancel Gig/Slots</button>
      </div>` : '';

    /* A PLAIN BOTTOM-RULED ROW, like the other three panels (2026-12-05,
       the owner: *"make this look exactly like the other buttons like
       'Ready to Finalize' button"*). It was a boxed panel inside a boxed
       card -- the shape from the 12-02 saga, when the PICKED banner was
       being made to match THIS one; the owner reversed that on 12-04
       (picked matched the drafts panel instead) and this is the other
       half of the same instruction, a day late.

       AN EXHAUSTED ROW KEEPS ITS RED BOX AND ITS FLASH. That is not
       chrome: it is the one state in this panel that needs the venue to
       do something, it carries two buttons of its own, and the panel's
       headline counts it separately. The box is what separates it from
       the quiet rows above and below it. */
    const bubbleCls = isExhausted ? 'vhob-flash' : '';
    const bubbleStyle = isExhausted
      ? 'background:rgba(239,68,68,0.10);border:1.5px solid #ef4444;border-radius:6px;padding:10px 14px;margin:4px 0;'
      : '';

    /* NO SLOT-COUNT CHIP. 2026-12-02, the owner: *"lower banner, lets
       lose the bubble '0/1 booked · 1 open'...no need for this as this
       entire banner will go away when they are all finalized."*

       The chip answered "how much of this night is still open", and the
       banner's existence already answers it: a night only appears here
       while an offer is out and unanswered, and the whole section
       disappears once there is nothing pending. The count was a second,
       noisier way of saying the same thing, in the column that has to
       stay narrow for the two banners to line up.

       `booked_slot_count` / `total_slot_count` / `open_slot_count` are
       still returned by the endpoint and still used elsewhere; only
       this one chip is gone. */

    /* THREE COLUMNS, shared with the banner above (venue-banners.css).
       2026-12-02, the owner: *"Let's vertically line up the info in both
       banners... the gig title is probably the longest potential column,
       so let's move it after the bubbles so they can all line up."*

       Two changes of substance. The title moves to LAST, after the
       status, because it is the longest and least predictable column and
       nothing has to line up after it. And `justify-content:
       space-between` is gone -- that is what *"I don't want these space
       across the page"* rules out: it pushed the status to the far right
       edge, so no two rows agreed on where anything started.

       `exhausted` keeps its own red bubble styling, which outranks the
       shared row background on purpose: that state is the one the venue
       has to act on. */
    /* EVERY ROW OPENS ITS OWN NIGHT. 2026-12-02, the owner: *"the
       banner '1 Pending Hold', let's make each line that is displayed
       clickable, it should open up the gig bubble for that gig so the
       user can change it easily."*

       `window.openGigById` is the door, not a second copy of the
       modal-opening logic: it is what this banner's own Cancel
       Gig/Slots button has used since Jun 2026, so it already resolves
       the gig from the calendar's cache, re-fetches on a miss and hands
       `openGigModal` the full object it expects. A row that built its
       own path would be a second answer to "which gig is this" on a
       screen where the first one already works.

       The id goes on the ROW rather than on a link inside it because
       the whole line is the target, and the exhausted rows already
       carry two buttons of their own -- so the handler ignores any
       click that landed on a control (see `_bind`). Every row in this
       panel is a `.vb-row` and every one opens its own night: the
       recurring-series wrapper that used to stand for several of them
       went on 2026-12-05, which is also what the owner's *"don't need
       the first line 'Recurring series ...'"* removed. */
    const _rowStyle = isExhausted
      ? ' style="' + bubbleStyle + 'cursor:pointer;"'
      : ' style="cursor:pointer;"';
    const _rowCls = 'vb-row ' + (bubbleCls || '');
    const _gid = parseInt(o.gig_id, 10) || 0;
    const _openable = _gid
      ? ` data-gig="${_gid}" role="button" tabindex="0"`
        + ` title="Open this gig to edit it"`
        + ` aria-label="Open the gig on ${_esc(_fmtDate(o.gig_date))}"`
      : '';
    return `<div class="${_rowCls.trim()}"${_openable}${_rowStyle}>
      <div class="vb-grid">
        <span class="vb-date">${date}</span>
        <span class="vb-time">${_esc(_span(o))}</span>
        <span class="vb-info" style="color:var(--text);">
          ${statusLine}
        </span>
        <span class="vb-title">${titleText}</span>
      </div>
      ${actions ? `<div class="vb-row-extra">${actions}</div>` : ''}
    </div>`;
  }

  async function _openToAll(gigId, btn) {
    if (!gigId) return;
    const ok = window.showConfirm
      ? await new Promise(res => window.showConfirm(
          'Open remaining slots to all artists?',
          'The hold list ends here and the empty slots become visible to every artist in your area (subject to your blast settings).',
          () => res(true),
          () => res(false),
          { confirmLabel: 'Open to All', cancelLabel: 'Cancel', confirmStyle: 'success' }
        ))
      : confirm('Open remaining slots to all artists?');
    if (!ok) return;
    btn.disabled = true; const orig = btn.textContent; btn.textContent = '…';
    try {
      const res = await fetch(`/api/gigs/${gigId}/hold/resolve-exhausted`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'open_all' }),
      });
      if (res.ok) {
        // Close the venue's Edit-Gig modal if it's open showing the
        // cancelled (or now-open-to-all) gig. The modal id is #gigModal
        // and it uses the .hidden class to toggle visibility (see
        // venue.create-gigs.js).
        try {
          const modal = document.getElementById('gigModal');
          if (modal) modal.classList.add('hidden');
        } catch (_) {}
        // Invalidate the gig cache so the calendar re-fetches from the
        // server rather than serving the stale list (which still has
        // the cancelled gig in it).
        try { if (typeof window.invalidateGigs === 'function') window.invalidateGigs(); } catch (_) {}
        await load();
        if (typeof window.refreshGigs === 'function') {
          try { await window.refreshGigs(); } catch (_) {}
        }
        // Success feedback (Jun 2026 audit fix): the prior behavior
        // was silent — banner repainted without telling the venue
        // what happened. Without a toast the venue might not realize
        // the action took effect or might re-click thinking it didn't
        // work. Mirrors the hold-mgmt panel's success copy so the two
        // surfaces feel consistent.
        if (typeof window.showSuccessModal === 'function') {
          try {
            window.showSuccessModal(
              'Opened to all artists',
              'Empty slots are now open for any artist to book. The slot rows are still there — they just left the hold cycle.'
            );
          } catch (_) {}
        }
      } else {
        btn.textContent = '✗ Failed';
        setTimeout(() => { btn.disabled = false; btn.textContent = orig; }, 2500);
      }
    } catch (_) {
      btn.textContent = '✗ Error';
      setTimeout(() => { btn.disabled = false; btn.textContent = orig; }, 2500);
    }
  }

  async function _cancelGig(gigId, date, title, btn) {
    // Jun 2026: button no longer auto-cancels the gig. Per venue
    // direction, open the standard Edit Gig modal so the venue can
    // choose: cancel individual unbooked slots OR cancel the whole
    // gig — same controls they already use for editing. The button
    // label is now "Cancel Gig/Slots".
    if (!gigId) return;
    if (typeof window.openGigById === 'function') {
      try {
        await window.openGigById(gigId);
      } catch (e) {
        console.error('openGigById failed from banner:', e);
      }
      return;
    }
    // Legacy fallback (shouldn't fire — venue.create-gigs.js exposes
    // openGigById; this is here only if the page didn't load it).
    const label = title ? `"${title}" on ${_fmtDate(date)}` : `the gig on ${_fmtDate(date)}`;
    const ok = window.showConfirm
      ? await new Promise(res => window.showConfirm(
          'Cancel this gig?',
          `Couldn't open the Edit Gig modal — fall back to cancelling ${label} entirely? Empty slots and all. This cannot be undone.`,
          () => res(true),
          () => res(false),
          { tone: 'warning', confirmStyle: 'danger',
            confirmLabel: 'Cancel Gig', cancelLabel: 'Keep Gig' }
        ))
      : confirm(`Cancel ${label}? This cannot be undone.`);
    if (!ok) return;
    btn.disabled = true; const orig = btn.textContent; btn.textContent = '…';
    try {
      const res = await fetch(`/api/gigs/${gigId}/with-slots`, {
        method: 'DELETE',
        credentials: 'include',
      });
      if (res.ok) {
        try {
          const modal = document.getElementById('gigModal');
          if (modal) modal.classList.add('hidden');
        } catch (_) {}
        try { if (typeof window.invalidateGigs === 'function') window.invalidateGigs(); } catch (_) {}
        await load();
        if (typeof window.refreshGigs === 'function') {
          try { await window.refreshGigs(); } catch (_) {}
        }
      } else {
        btn.textContent = '✗ Failed';
        setTimeout(() => { btn.disabled = false; btn.textContent = orig; }, 2500);
      }
    } catch (_) {
      btn.textContent = '✗ Error';
      setTimeout(() => { btn.disabled = false; btn.textContent = orig; }, 2500);
    }
  }



  document.addEventListener('DOMContentLoaded', () => {
    load();
    setInterval(load, POLL_MS);
    // Refresh on tab focus so a venue who toggled away to act elsewhere
    // sees the latest state when they come back.
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') load();
    });
    window.addEventListener('focus', load);
  });

  // Expose for other scripts to nudge an immediate refresh after a
  // hold-related action.
  window.refreshVenueHoldOffersBanner = load;
})();
