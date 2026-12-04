/**
 * Public "All Gigs" list modal — shared across the artist public
 * profile, city public calendar, and venue public profile.
 *
 * Same visual language as artist-booked-gigs-modal.js (the artist's
 * private "Show All Booked Gigs" list on book-gigs.html) minus the
 * Pay column, Cancel action, and any authenticated actions. This is
 * a read-only surface for visitors — see-at-a-glance list view + CSV
 * / PDF export of what would otherwise take scrolling through the
 * month grid to find.
 *
 * Usage:
 *   window.openPublicGigsListModal({
 *     title: '📅 All Booked Gigs — Fridays Past',
 *     rows: [{date, venue_name, venue_id, city, state, start_time,
 *             end_time, title?, is_multi_slot?, slot_number?,
 *             _link_target?: 'venue' | 'artist' | 'gig',
 *             _link_id?: number,
 *             _row_id?: number,          // required to be expandable
 *             _slot_count?: number,      // chip: "3 slots"
 *             _artist_summary?: string,  // chip: "2 of 3 booked"
 *             _children?: [{slot_number, start_time, end_time,
 *                           artist_name, artist_id, title}]}],
 *     exportBasename: 'fridays_past_gigs',
 *   });
 *
 * `_children` makes a row expandable: one row per GIG with a disclosure
 * arrow, slots indented underneath. A caller that passes flat rows gets
 * exactly the behaviour it got before -- three of the four callers do, and
 * nothing about them changed. Expandable rows need `date` as the first
 * column, because that is the cell the arrow goes in.
 *
 * `rows` shape: normalize before calling — this module doesn't fetch;
 * callers pull from whichever endpoint they already use (artist gigs,
 * venue gigs, /api/gigs/public) and shape it. Keeps the module data-
 * agnostic and safe on any page.
 */
(function () {
  'use strict';

  // Column keys the caller can arrange in any order. Default keeps
  // backwards compat with earlier callers who didn't pass `columns`.
  // 2026-08-05: added `address` (full "123 Main St, City, ST") and
  // `time` (combined Start – End) column keys. Old `city` / `start` /
  // `end` keys still work for any lingering caller.
  const _DEFAULT_COLUMNS = ['date', 'venue', 'city', 'start', 'end'];
  const _COLUMN_LABELS = {
    date: 'Date', venue: 'Venue', city: 'City / State',
    address: 'Address',
    artist: 'Artist', start: 'Start', end: 'End',
    time: 'Time',
    // 2026-12-04: the state of the night, or of one slot on it. The
    // WORDS come from the caller (`_status`), never from this module --
    // it does not fetch and must not learn one feed's columns. The token
    // (`_status_state`) picks the tone.
    status: 'Status',
    // 2026-12-04. The caller hands over `_pay`, already formatted -- the
    // three-state rule (NULL is TBD, 0 is a charity night, a figure is a
    // figure), door terms and the lineup ladder all live in
    // `gfSlotPayText`, and this module neither fetches nor prices.
    pay: 'Pay',
    /* The three axes (2026-12-04). Same contract as `status` and `pay`:
       the caller hands over `_artist_type` / `_lineup` / `_styles`
       already resolved, because the slot-over-gig rule and the
       booked-lineup rule live in `gfSlotAxes` and this module neither
       fetches nor decides. */
    artist_type: 'Artist Type',
    lineup: 'Lineup',
    styles: 'Styles',
  };

  /* Hollow badges, every one of them. FILLED means pressable in this
     codebase and HOLLOW means "this is what is true" -- these are facts
     about a night, not controls, and the owner is colour-blind, so the
     WORD is the signal and the tint is the second cue. `pending` and
     `partial` deliberately share one amber: both mean "under way", the
     label says which, and two near-identical ambers side by side read as
     a rendering fault. */
  const _STATUS_TONES = {
    booked:    '#22c55e',
    partial:   '#fbbf24',
    pending:   '#fbbf24',
    offer:     '#22d3ee',
    /* GREEN, the same green, on the owner's instruction (2026-12-04:
       *"make the Picked bubble green also, same as artist name and Slot
       label"*). It was violet, matching the calendar bubble, and violet
       is not a cue the owner can use -- he is colour-blind, which is why
       every badge here spells its state in WORDS and the tint is only
       ever the second cue. So Picked and Booked share one green meaning
       "an act is attached to this slot", and "Picked" / "Booked" is what
       tells them apart. Sharing it exactly is deliberate: two
       nearly-matching greens side by side read as a rendering fault,
       which is the thing to avoid, not two identical ones under
       different words. */
    picked:    '#22c55e',
    open:      '#64748b',
    cancelled: '#f87171',
  };
  const _statusTone = (k) => _STATUS_TONES[String(k || '')] || '#94a3b8';

  // One page of DATES. 2026-12-04, the owner: *"assuming popup has paging
  // navigation if lots of dates...display 20, etc"*. It pages the gig
  // rows; a gig's own slot rows always travel with their parent, because
  // a page break between a date and its slots would read as a date with
  // no slots on it.
  const PAGE_SIZE = 20;

  const STATE = {
    rows: [],
    title: '📅 All Gigs',
    exportBasename: 'gigs',
    columns: _DEFAULT_COLUMNS.slice(),
    sortCol: 'date',
    sortDir: 1,
    // Gig ids whose slot rows are showing. 2026-11-21, the owner: *"only
    // shows one row per gig, even if there's multi slots. If multi slots
    // have an arrow button that the user can show or hide all of the slots
    // below it indented."*
    //
    // Children hang off their PARENT row (`_children`), never as siblings in
    // `STATE.rows`. Sorting is the reason: every sort comparator here orders
    // `STATE.rows` directly, so a child in that array would be sorted away
    // from the gig it belongs to the moment anyone clicked a column header.
    // This way `sortRows` needs no changes at all, and "N gigs total" in the
    // footer starts being the truth -- it counted slots before.
    expanded: new Set(),
    // Which page of dates is on screen (0-based). Reset by anything that
    // changes WHICH rows are listed -- a new sort, or showing the past --
    // but never by opening a row, because page 3 collapsing to page 1
    // under your own click is the surprise.
    page: 0,
    // Past gigs collapse behind an expandable divider by default —
    // most viewers care about upcoming shows, past gigs are context.
    showPast: false,
  };

  function todayStr() {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  }
  function isPast(r) { return (r.date || '') < todayStr(); }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function fmtDate(ymd) {
    if (!ymd) return '';
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(ymd));
    if (!m) return String(ymd);
    const dt = new Date(parseInt(m[1]), parseInt(m[2]) - 1, parseInt(m[3]));
    if (isNaN(dt.getTime())) return String(ymd);
    const days = ['Sun','Mon','Tue','Wed','Thu','Fri','Sat'];
    const mos  = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
    return `${days[dt.getDay()]}, ${mos[dt.getMonth()]} ${dt.getDate()} ${dt.getFullYear()}`;
  }
  function fmtTime(t) {
    if (!t) return '';
    const m = /^(\d{1,2}):(\d{2})/.exec(String(t));
    if (!m) return String(t);
    let h = parseInt(m[1], 10);
    const min = m[2];
    const ap = h >= 12 ? 'PM' : 'AM';
    h = h % 12 || 12;
    return `${h}:${min} ${ap}`;
  }

  function sortRows() {
    const { sortCol, sortDir } = STATE;
    if (sortCol === 'date') {
      STATE.rows.sort((a, b) => {
        const ap = isPast(a), bp = isPast(b);
        if (ap !== bp) return sortDir === 1 ? (ap ? 1 : -1) : (ap ? -1 : 1);
        const ka = (a.date || '') + (a.start_time || '');
        const kb = (b.date || '') + (b.start_time || '');
        if (ap) {
          if (ka < kb) return  1 * sortDir;
          if (ka > kb) return -1 * sortDir;
          return 0;
        }
        if (ka < kb) return -1 * sortDir;
        if (ka > kb) return  1 * sortDir;
        return 0;
      });
      return;
    }
    const val = (r) => {
      if (sortCol === 'venue')   return (r.venue_name  || '').toLowerCase();
      if (sortCol === 'city')    return _cityState(r).toLowerCase();
      if (sortCol === 'address') return _fullAddress(r).toLowerCase();
      if (sortCol === 'artist')  return (r.artist_name || '').toLowerCase();
      if (sortCol === 'start')   return r.start_time || '';
      if (sortCol === 'end')     return r.end_time   || '';
      if (sortCol === 'time')    return r.start_time || '';
      if (sortCol === 'status')  return String(r._status || '').toLowerCase();
      /* Pay sorts on the FIRST NUMBER in the string, so "$200.00 –
         $400.00" sorts at 200 and "TBD" at -1 rather than alphabetically,
         where $1,000 lands between $100 and $200. */
      if (sortCol === 'artist_type') return String(r._artist_type || '').toLowerCase();
      if (sortCol === 'lineup')      return String(r._lineup || '').toLowerCase();
      if (sortCol === 'styles')      return String(r._styles || '').toLowerCase();
      if (sortCol === 'pay') {
        const m = String(r._pay || '').replace(/,/g, '').match(/\d+(?:\.\d+)?/);
        return m ? Number(m[0]) : -1;
      }
      return '';
    };
    STATE.rows.sort((a, b) => {
      const va = val(a), vb = val(b);
      if (va < vb) return -1 * sortDir;
      if (va > vb) return  1 * sortDir;
      return 0;
    });
  }

  function _cityState(r) {
    return [r.city, r.state].filter(Boolean).join(', ');
  }

  // Full "123 Main St, Thousand Oaks, CA". Falls back to just city/state
  // when the street address isn't on the row (e.g. anonymous /api/gigs/
  // public payloads may not carry address_line_2, and external gigs use
  // `venue_address` / `venue_city` / `venue_state` instead of the
  // canonical `city` / `state`).
  function _fullAddress(r) {
    const line1 = r.address_line_1 || r.venue_address || '';
    const line2 = r.address_line_2 || '';
    const cs = _cityState(r);
    return [line1, line2, cs].filter(Boolean).join(', ');
  }

  // Combined "7:00 PM – 10:00 PM" for the merged Time column.
  function _timeRange(r) {
    const s = fmtTime(r.start_time);
    const e = fmtTime(r.end_time);
    if (s && e) return `${s} – ${e}`;
    return s || e || '';
  }

  function _kids(r) {
    return Array.isArray(r._children) ? r._children : [];
  }
  function _rowKey(r) {
    // No id means not expandable: an index would shift under every sort and
    // silently expand a different gig than the one that was clicked.
    return (r && r._row_id != null) ? String(r._row_id) : '';
  }
  function _isOpen(r) {
    const k = _rowKey(r);
    return !!k && STATE.expanded.has(k);
  }

  function _slotTotal() {
    return STATE.rows.reduce((n, r) => n + _kids(r).length, 0);
  }

  // Export keeps every slot. Collapsing the SCREEN to one row per gig must
  // not quietly drop rows from the CSV and the PDF -- the venue list used to
  // be one row per slot and that is what someone exporting a schedule is
  // after. A gig with no children exports as itself.
  function _flatRows() {
    const out = [];
    STATE.rows.forEach(r => {
      const kids = _kids(r);
      if (!kids.length) { out.push(r); return; }
      kids.forEach(c => out.push(Object.assign({}, r, {
        start_time: c.start_time, end_time: c.end_time,
        artist_name: c.artist_name || '', artist_id: c.artist_id || null,
        title: c.title || r.title || '',
        is_multi_slot: true, slot_number: c.slot_number,
        _artist_summary: '', _slot_count: 0, _children: null,
        // The SLOT's own state, not the night's roll-up. A download of a
        // schedule that said "Partly Booked" on every line of a gig would
        // be useless for the one question it is for.
        _status: c._status || '', _status_state: c._status_state || '',
        _pay: c._pay || '',
        _artist_type: c._artist_type || '', _lineup: c._lineup || '',
        _styles: c._styles || '',
      })));
    });
    return out;
  }

  function toggleRow(key) {
    const k = String(key || '');
    if (!k) return;
    if (STATE.expanded.has(k)) STATE.expanded.delete(k);
    else STATE.expanded.add(k);
    render();
  }

  // Every expandable row, or none of them. 2026-12-04, the owner: *"add a
  // button, Expand All/Collapse All, so user can easily see all dates with
  // slots listed as a snapshot"*. It spans ALL pages, not the page on
  // screen: "a snapshot" is the whole board, and a button that expanded
  // twenty of a hundred would read as half-broken when you turned the
  // page. The label follows the same whole-list reading.
  function _expandableKeys() {
    return STATE.rows.filter(r => _kids(r).length && _rowKey(r)).map(_rowKey);
  }
  function _allExpanded() {
    const keys = _expandableKeys();
    return !!keys.length && keys.every(k => STATE.expanded.has(k));
  }
  function expandAll() {
    const keys = _expandableKeys();
    if (!keys.length) return;
    if (_allExpanded()) STATE.expanded = new Set();
    else STATE.expanded = new Set(keys);
    render();
  }

  function setSort(col) {
    if (STATE.sortCol === col) STATE.sortDir *= -1;
    else { STATE.sortCol = col; STATE.sortDir = 1; }
    STATE.page = 0;
    render();
  }

  function goPage(n) {
    const want = parseInt(n, 10);
    if (!isFinite(want)) return;
    STATE.page = Math.max(0, want);
    render();
  }

  function render() {
    const body = document.getElementById('publicGigsListBody');
    if (!body) return;
    if (!STATE.rows.length) {
      body.innerHTML = `<div style="text-align:center;color:#94a3b8;padding:40px 20px;font-size:0.9rem;">
        No gigs to show.
      </div>`;
      return;
    }
    sortRows();

    const arrow = (col) => STATE.sortCol === col ? (STATE.sortDir === 1 ? ' ▲' : ' ▼') : '';
    const _thBase = 'text-align:left;font-size:0.7rem;font-weight:700;color:#94a3b8;text-transform:uppercase;letter-spacing:0.03em;cursor:pointer;user-select:none;white-space:nowrap;border-bottom:1px solid #2a3040;background:#151b28;position:sticky;top:0;z-index:1;';
    // Column-width classes:
    //   • date: `min-width:150px` gives the header + arrow room to
    //     breathe ("Sun, Aug 4 2026 ▲" needs ~150px at 0.7rem).
    //   • time (combined): `min-width:150px` fits "7:00 PM – 10:00 PM".
    //   • city / start / end (legacy single-time columns): compact
    //     (width:1% shrinks to content).
    //   • address / venue / artist: flex — no width constraint, so
    //     they grow to fill the remaining table width.
    const _thDate    = _thBase + 'padding:9px 10px;width:1%;min-width:150px;';
    const _thTime    = _thBase + 'padding:9px 10px;width:1%;min-width:150px;';
    const _thAddress = _thBase + 'padding:9px 10px;max-width:220px;';
    /* The three axes each sit on ONE LINE (2026-12-04, the owner:
       *"widen the ARtist Type so it fits on one line. Same with LIneup
       and Styles"*). They used to wrap, which kept the table narrow and
       turned "Solo, Full Band" into two lines of six characters.
       `nowrap` instead, and the modal body already scrolls sideways if
       the row genuinely needs more room than the screen has.

       Note HOW that reads: `_thBase` already ends in
       `white-space: nowrap`, so wrapping was only ever happening because
       these two appended `white-space: normal` after it. Taking that
       declaration away is the whole change -- adding another `nowrap`
       here would be a second copy of what the base already says, and a
       test grepping for `nowrap` in the result would pass whichever way
       round it was. */
    const _thAxis    = _thBase + 'padding:9px 8px;width:1%;';
    /* STYLES absorbs the slack, so everything to its LEFT stays snug
       (*"move the pay over closer to artist column"*). The Artist column
       was the flex one, so it swallowed every spare pixel and pushed Pay
       and the axes to the far right of a wide modal. Styles is the right
       absorber because it is the longest cell on the row anyway -- a
       comma list of genres -- and it is the last thing before Status.
       Only when there IS a Styles column: the three public callers have
       none, and un-flexing Artist there would leave them with no
       absorber at all and the browser spreading the slack over every
       column, which is the layout this is fixing. */
    const _thStyles  = _thBase + 'padding:9px 8px;';
    const _thArtistTight = _thBase + 'padding:9px 10px;width:1%;min-width:120px;';
    const _thCompact = _thBase + 'padding:9px 6px;width:1%;';
    const _thFlex    = _thBase + 'padding:9px 10px;';
    const _thFor = (col) => {
      if (col === 'date')    return _thDate;
      if (col === 'time')    return _thTime;
      if (col === 'address') return _thAddress;
      if (col === 'styles') return _thStyles;
      if (col === 'artist' && hasStylesCol) return _thArtistTight;
      if (col === 'venue' || col === 'artist') return _thFlex;
      if (col === 'artist_type' || col === 'lineup') return _thAxis;
      return _thCompact;
    };
    /* The Expand All / Collapse All control rides in the DATE header,
       because the date cell is where each row's own disclosure arrow is
       and this is the same gesture for every row at once. It is a real
       <button> inside a sortable <th>, so it stops the click from
       reaching the header's sort handler -- without that, every press
       would also re-sort the list it just expanded. */
    const _expandable = _expandableKeys().length;
    const _allOpen = _allExpanded();
    const expandBtn = _expandable
      ? `<button type="button"
           onclick="event.stopPropagation();window._publicGigsListExpandAll()"
           aria-expanded="${_allOpen ? 'true' : 'false'}"
           title="${_allOpen ? 'Collapse the slots under every date' : 'Show the slots under every date, on every page'}"
           style="margin-left:8px;padding:2px 7px;font-size:0.63rem;font-weight:700;
                  text-transform:uppercase;letter-spacing:0.03em;cursor:pointer;
                  color:#cbd5e1;background:rgba(255,255,255,0.06);
                  border:1px solid rgba(255,255,255,0.18);border-radius:5px;
                  white-space:nowrap;">${_allOpen ? 'Collapse All' : 'Expand All'}</button>`
      : '';
    const th = (col, label) => `<th onclick="window._publicGigsListSort('${col}')" style="${_thFor(col)}">${label}${arrow(col)}${col === 'date' ? expandBtn : ''}</th>`;

    const cols = STATE.columns.slice();
    const hasArtistCol = cols.includes('artist');
    const hasVenueCol = cols.includes('venue');
    const hasStylesCol = cols.includes('styles');
    /* A BOUNDARY ROUND EACH DATE and its slots (2026-12-04, the owner:
       *"draw a boundry around each date and slot lines, so each date is
       easy to see, like we have in the banners"*). A rule above the date
       row, a rule under the last row of its group, and a rail down the
       left of the whole group -- which in a table is what "a box round
       these rows" can actually be, since there is no element wrapping a
       parent and its children.

       Only for a caller whose rows HAVE slots. The three public lists
       are flat, and banding every row of a flat list would be a heavier
       grid than they ever asked for. */
    const hasGroups = _expandableKeys().length > 0;
    const GEDGE = 'rgba(148,163,184,0.38)';
    const _rail = hasGroups ? `border-left:3px solid ${GEDGE};` : '';
    const showSplitHeader = STATE.sortCol === 'date';
    const pastCount = STATE.rows.filter(isPast).length;
    // Divider row spans all columns dynamically now that columns are configurable.
    const chev = STATE.showPast ? '▲' : '▼';
    const dividerLabel = STATE.showPast ? 'Hide past gigs' : 'Show past gigs';
    const pastDividerHtml = (showSplitHeader && pastCount > 0)
      ? `<tr><td colspan="${cols.length}" onclick="window._publicGigsListTogglePast()" style="padding:10px 10px 6px;font-size:0.7rem;font-weight:700;color:#94a3b8;text-transform:uppercase;letter-spacing:0.05em;background:rgba(255,255,255,0.03);border-top:1px solid rgba(255,255,255,0.06);cursor:pointer;user-select:none;" onmouseover="this.style.color='#e2e8f0'" onmouseout="this.style.color='#94a3b8'">${chev} ${dividerLabel} (${pastCount})</td></tr>`
      : '';

    // ─── Cell renderers per column key ────────────────────────────────
    // Venue and Artist cells hyperlink to their public profiles when
    // the corresponding id is present on the row. Callers can suppress
    // the venue link with `_no_venue_link` (used when the list is
    // already scoped to a single venue — nowhere new to click to).
    // The disclosure arrow lives here, in the first column, so the slot
    // rows below line up under the date they belong to. `lead` is empty for
    // every non-expandable row, which is all of them for three of the four
    // callers.
    const _cellDate = (r, past, dateColor, lead) => {
      /* THE GIG'S TITLE normally rides in the Venue cell. A caller that
         drops the Venue column (the venue's own list, 2026-12-04 -- it
         knows what venue it is) would otherwise lose the title with no
         cell left to hold it, which is silent loss of something the
         venue typed. So it moves under the date, which is the row's
         identity column. Only when there is no Venue column: with one,
         printing it here would show the same line twice. */
      const title = (!hasVenueCol && r.title && String(r.title).trim())
        ? `<div style="font-size:0.7rem;color:#94a3b8;font-style:italic;margin-top:2px;font-weight:400;white-space:normal;">${esc(r.title)}</div>`
        : '';
      return `<td style="${_rail}padding:9px 10px;width:1%;min-width:150px;font-size:0.82rem;color:${dateColor};white-space:nowrap;vertical-align:top;font-weight:600;">${lead || ''}${esc(fmtDate(r.date))}${title}</td>`;
    };
    const _cellVenue = (r, past) => {
      // Uses the ID-scoped .gf-mv-link class defined in the modal's
      // <style> block — beats any global stylesheet on specificity.
      const venueLink = (r.venue_id && !r._no_venue_link)
        ? `<a href="/app/venue-profile.html?venue_id=${r.venue_id}" target="_blank" rel="noopener" class="gf-mv-link${past ? ' past' : ''}">${esc(r.venue_name || '')}</a>`
        : `<span style="color:${past ? '#94a3b8' : '#e2e8f0'};font-weight:600;">${esc(r.venue_name || '')}</span>`;
      // A gig row says how many slots it has; a slot row says which one it
      // is. Before this the parent did not exist and every row was a slot.
      const slotChip = r._slot_count
        ? `<span style="display:inline-block;margin-left:6px;padding:1px 6px;background:rgba(139,92,246,0.18);border:1px solid rgba(139,92,246,0.35);border-radius:4px;font-size:0.65rem;color:#c4b5fd;vertical-align:middle;">${parseInt(r._slot_count, 10)} slots</span>`
        : (r.is_multi_slot
          ? `<span style="display:inline-block;margin-left:6px;padding:1px 6px;background:rgba(139,92,246,0.18);border:1px solid rgba(139,92,246,0.35);border-radius:4px;font-size:0.65rem;color:#c4b5fd;vertical-align:middle;">Slot ${esc(r.slot_number)}</span>`
          : '');
      // If the caller opted for a dedicated Artist column we don't
      // repeat the artist chip inline under the venue — that'd
      // duplicate the same name in two cells on the same row.
      let artistInline = '';
      if (!hasArtistCol && r.artist_name) {
        artistInline = r.artist_id
          ? `<div style="font-size:0.72rem;color:${past ? '#94a3b8' : '#22c55e'};margin-top:2px;">🎤 <a href="/app/artist-profile.html?artist_id=${r.artist_id}" target="_blank" rel="noopener" style="color:inherit;text-decoration:none;font-weight:600;">${esc(r.artist_name)}</a></div>`
          : `<div style="font-size:0.72rem;color:${past ? '#94a3b8' : '#22c55e'};margin-top:2px;font-weight:600;">🎤 ${esc(r.artist_name)}</div>`;
      }
      const title = r.title && r.title.trim()
        ? `<div style="font-size:0.7rem;color:#94a3b8;font-style:italic;margin-top:2px;">${esc(r.title)}</div>`
        : '';
      return `<td style="padding:9px 10px;font-size:0.82rem;vertical-align:top;">${venueLink}${slotChip}${artistInline}${title}</td>`;
    };
    const _cellCity = (r) =>
      `<td style="padding:9px 8px;width:1%;font-size:0.8rem;color:#cbd5e1;white-space:nowrap;vertical-align:top;">${esc(_cityState(r))}</td>`;
    // Address cell — max-width caps how much table width it consumes so
    // Venue + Artist have room to grow. word-break lets long addresses
    // wrap to a second line inside the cell rather than pushing the
    // table wider.
    //
    // 2026-09-09: address hyperlinked to Google Maps in a new tab.
    // Uses the canonical Google-recommended universal search URL
    // (https://www.google.com/maps/search/?api=1&query=...) so it
    // works cross-platform: desktop opens web Maps, iOS/Android
    // dispatch to the native Maps app when installed. Query is the
    // full address including city + state for accurate placement
    // even when the venue is on a common street name.
    const _cellAddress = (r) => {
      const s = _fullAddress(r) || '';
      if (!s) {
        return `<td style="padding:9px 10px;max-width:220px;font-size:0.8rem;color:#cbd5e1;vertical-align:top;line-height:1.35;word-break:break-word;"></td>`;
      }
      const query = encodeURIComponent(s);
      const href = `https://www.google.com/maps/search/?api=1&query=${query}`;
      // Uses the ID-scoped .gf-mmap-link class from the modal <style>.
      return `<td style="padding:9px 10px;max-width:220px;font-size:0.8rem;vertical-align:top;line-height:1.35;word-break:break-word;">`
           + `<a href="${href}" target="_blank" rel="noopener noreferrer" title="Open in Google Maps" class="gf-mmap-link">${esc(s)}</a>`
           + `</td>`;
    };
    // Combined start–end time cell.
    const _cellTimeRange = (r) =>
      `<td style="padding:9px 10px;width:1%;min-width:150px;font-size:0.8rem;color:#cbd5e1;white-space:nowrap;vertical-align:top;">${esc(_timeRange(r))}</td>`;
    // Uses the ID-scoped .gf-ma-link class defined in the modal's
    // <style> block. Green contrasts with the purple venue link so
    // both clickable cells are visually distinguishable.
    const _cellArtist = (r, past) => {
      let inner;
      if (r._artist_summary) {
        // A multi-slot gig has no single artist, and listing three names
        // here would be the flat list again in one cell. The names are one
        // click away.
        inner = `<span style="color:#94a3b8;font-weight:600;">${esc(r._artist_summary)}</span>`;
      } else if (r.artist_name) {
        inner = r.artist_id
          ? `<a href="/app/artist-profile.html?artist_id=${r.artist_id}" target="_blank" rel="noopener" class="gf-ma-link${past ? ' past' : ''}">${esc(r.artist_name)}</a>`
          : `<span style="color:${past ? '#94a3b8' : '#22c55e'};font-weight:600;">${esc(r.artist_name)}</span>`;
      } else if (_kids(r).length) {
        /* BLANK, not an em dash, on a row whose slots are listed right
           below it (2026-12-04, the owner: *"let's not have anything on
           this line, just have the artist names if booked when
           expanded."*). A dash is a statement -- "nobody" -- and it is
           the wrong one over two named slot rows. A row with no children
           keeps the dash, because there the cell really is the answer. */
        inner = '';
      } else {
        inner = `<span style="color:#64748b;">—</span>`;
      }
      return `<td style="padding:9px 10px;font-size:0.82rem;vertical-align:top;white-space:nowrap;">${inner}</td>`;
    };
    /* The night's own state. The caller hands over the words AND the
       token: this module has never fetched anything and must not start
       knowing one feed's column names (`offered_artist_name` is the
       venue's business and is absent from all three public feeds). A row
       with no `_status` gets an em dash, not a guess -- an invented
       "Open" over a night with an offer out is the mistake the hover
       card made for eight days. */
    const _cellStatus = (r, past) => {
      const txt = String(r._status || '').trim();
      const inner = txt
        ? `<span style="display:inline-block;padding:2px 8px;border-radius:999px;
             font-size:0.68rem;font-weight:700;white-space:nowrap;
             color:${_statusTone(r._status_state)};
             border:1px solid ${_statusTone(r._status_state)};
             background:transparent;${past ? 'opacity:0.72;' : ''}">${esc(txt)}</span>`
        : `<span style="color:#64748b;">—</span>`;
      return `<td style="padding:9px 10px;width:1%;font-size:0.82rem;vertical-align:top;white-space:nowrap;">${inner}</td>`;
    };
    const _cellPay = (r, past) => {
      const txt = String(r._pay || '').trim();
      const inner = txt
        ? `<span style="color:${past ? '#94a3b8' : '#22c55e'};font-weight:600;">${esc(txt)}</span>`
        : `<span style="color:#64748b;">\u2014</span>`;
      return `<td style="padding:9px 10px;width:1%;font-size:0.82rem;vertical-align:top;white-space:nowrap;">${inner}</td>`;
    };
    /* One renderer for all three, because they differ only in which key
       they read -- three near-identical copies is three places for the
       padding to drift apart on the same row. Blank rather than an em
       dash on a row whose slots are listed below it, for the reason the
       Artist cell is: a dash is a statement, and over two named slot
       rows it is the wrong one. */
    const _cellAxis = (r, past, key) => {
      const txt = String(r[key] || '').trim();
      const inner = txt
        ? `<span style="color:${past ? '#94a3b8' : '#cbd5e1'};">${esc(txt)}</span>`
        : (_kids(r).length ? '' : `<span style="color:#64748b;">\u2014</span>`);
      // Styles carries no `width`, because it is the column that absorbs
      // the slack; the other two shrink to their own content.
      const w = key === '_styles' ? '' : 'width:1%;';
      return `<td style="padding:9px 8px;${w}font-size:0.76rem;vertical-align:top;white-space:nowrap;">${inner}</td>`;
    };
    const _cellTime = (r, key) =>
      `<td style="padding:9px 6px;width:1%;font-size:0.8rem;color:#cbd5e1;white-space:nowrap;vertical-align:top;">${esc(fmtTime(r[key === 'start' ? 'start_time' : 'end_time']))}</td>`;

    const _cellFor = (key, r, past, dateColor, lead) => {
      /* AN EXPANDED DATE ROW IS A HEADER, nothing more (2026-12-04, the
         owner: *"when EXPAND ALL is clicked, don't show the full gig
         times in the date row, hide it ... then when COLLAPSE is on,
         show the range again since we don't see the slots anymore"*,
         then *"same note with the date line, when expanded, don't show
         the contents of the columns since we see them on the slot
         rows"*).

         Every VALUE cell goes empty while this date's own slots are on
         screen. The date line's values are ROLL-UPS of the rows directly
         beneath it -- a time span over a 7-9 and a 9-11, a "$150 – $400"
         over two real figures -- so once those rows are visible the
         roll-up is the least precise thing on the screen and reads as a
         third set. Collapsed, it is the only row and carries all of it.

         DATE AND VENUE ARE IDENTITY, not values, so they stay: a header
         that stopped saying which row it is would be worse than a stale
         roll-up, and the Venue cell is also where the "3 slots" chip and
         the gig title live for a caller that has that column. The venue
         list has no Venue column at all, so nothing there is affected
         either way.

         Keyed on THIS ROW's own state, never on the Expand All button,
         so one arrow behaves exactly like the button that opens them
         all. A row with no slots is unaffected -- there is nothing
         beneath it to defer to. */
      if (key !== 'date' && key !== 'venue'
          && _kids(r).length && _isOpen(r)) {
        return '<td style="padding:9px 10px;"></td>';
      }
      switch (key) {
        case 'date':    return _cellDate(r, past, dateColor, lead);
        case 'venue':   return _cellVenue(r, past);
        case 'city':    return _cellCity(r);
        case 'address': return _cellAddress(r);
        case 'artist':  return _cellArtist(r, past);
        case 'status':  return _cellStatus(r, past);
        case 'pay':     return _cellPay(r, past);
        case 'artist_type': return _cellAxis(r, past, '_artist_type');
        case 'lineup':      return _cellAxis(r, past, '_lineup');
        case 'styles':      return _cellAxis(r, past, '_styles');
        case 'start':   return _cellTime(r, 'start');
        case 'end':     return _cellTime(r, 'end');
        case 'time':    return _cellTimeRange(r);
        default:        return '<td></td>';
      }
    };

    // ─── One indented slot row ────────────────────────────────────────
    // Rendered per COLUMN rather than reusing `_cellFor`, because a slot
    // repeats none of its gig's identity: the date cell carries the slot
    // label, the venue cell would print the same venue name again, and only
    // artist and time differ from the row above. Anything else the caller
    // configured gets an empty cell rather than a guess.
    const _childRow = (c, parent, past, isLast) => {
      const dim = past ? '#94a3b8' : '#cbd5e1';
      const cellFor = (k) => {
        if (k === 'date') {
          /* A BOOKED slot's label is GREEN, the same green the artist's
             name is in the next cell but one (2026-12-04, the owner:
             *"if the slot is booked, make the label 'Slot 1' or 'Slot 2'
             etc under Date column Green like the artist name is in
             artist column"*). So the Date column alone says which sets
             are filled, without reading across.

             Booked ONLY, not every slot that has somebody's name on it:
             pending paperwork, an offer out and a pick all put a name in
             the Artist cell, and greening those would make the column
             mean "somebody is involved" instead of "this set is
             settled". The Status cell spells each of them out in words,
             which is what a colour-blind reader goes by -- so the green
             is the second cue here, never the only one. */
          /* Every slot with an ACT ATTACHED is green, not just a booked
             one (2026-12-04, the owner: *"yes make those green too"*).
             Booked, pending paperwork, an offer out and a pick all put a
             name in the Artist cell, so the Date column now means "there
             is somebody on this set" and the Status cell says which of
             the four it is -- in words, which is what a colour-blind
             reader goes by, with the green as the second cue. Only a
             genuinely empty slot and a cancelled one stay grey. */
          const ATTACHED = ['booked', 'pending', 'offer', 'picked'];
          const tone = ATTACHED.indexOf(String(c._status_state || '')) >= 0
            ? 'color:#22c55e;font-weight:700;'
            : 'color:#94a3b8;';
          return `<td style="${_rail}padding:5px 10px 5px 30px;width:1%;min-width:150px;font-size:0.75rem;${tone}white-space:nowrap;vertical-align:top;">`
               + `\u21b3 Slot ${esc(c.slot_number != null ? c.slot_number : '')}</td>`;
        }
        if (k === 'venue') {
          const t = (c.title && String(c.title).trim()) ? c.title : '';
          return `<td style="padding:5px 10px;font-size:0.75rem;color:#94a3b8;font-style:italic;vertical-align:top;">${esc(t)}</td>`;
        }
        if (k === 'artist') {
          const inner = c.artist_name
            ? (c.artist_id
                ? `<a href="/app/artist-profile.html?artist_id=${parseInt(c.artist_id, 10) || 0}" target="_blank" rel="noopener" class="gf-ma-link${past ? ' past' : ''}">${esc(c.artist_name)}</a>`
                : `<span style="color:${past ? '#94a3b8' : '#22c55e'};font-weight:600;">${esc(c.artist_name)}</span>`)
            : `<span style="color:#64748b;">Open</span>`;
          return `<td style="padding:5px 10px;font-size:0.78rem;vertical-align:top;white-space:nowrap;">${inner}</td>`;
        }
        if (k === 'time' || k === 'start' || k === 'end') {
          const txt = k === 'time' ? _timeRange(c)
                    : fmtTime(k === 'start' ? c.start_time : c.end_time);
          return `<td style="padding:5px 10px;width:1%;font-size:0.75rem;color:${dim};white-space:nowrap;vertical-align:top;">${esc(txt)}</td>`;
        }
        if (k === 'artist_type' || k === 'lineup' || k === 'styles') {
          const key = '_' + k;
          const txt = String(c[key] || '').trim();
          const inner = txt
            ? `<span style="color:#94a3b8;">${esc(txt)}</span>`
            : '';
          const w = k === 'styles' ? '' : 'width:1%;';
          return `<td style="padding:5px 8px;${w}font-size:0.72rem;vertical-align:top;white-space:nowrap;">${inner}</td>`;
        }
        if (k === 'pay') {
          const txt = String(c._pay || '').trim();
          const inner = txt
            ? `<span style="color:${past ? '#94a3b8' : '#22c55e'};font-weight:600;">${esc(txt)}</span>`
            : `<span style="color:#64748b;">\u2014</span>`;
          return `<td style="padding:5px 10px;width:1%;font-size:0.78rem;vertical-align:top;white-space:nowrap;">${inner}</td>`;
        }
        if (k === 'status') {
          /* THE SLOT'S OWN STATE, which is the whole reason this row
             exists. 2026-12-04, the owner: *"expanding a date, shows
             Slots on separate rows. it should also show the Artist and
             status of gig, Booked, Offer Out, etc."* -- the slot rows
             carried a name and two times and nothing that said whether
             anybody was actually on that set. */
          const txt = String(c._status || '').trim();
          const inner = txt
            ? `<span style="display:inline-block;padding:1px 7px;border-radius:999px;
                 font-size:0.64rem;font-weight:700;white-space:nowrap;
                 color:${_statusTone(c._status_state)};
                 border:1px solid ${_statusTone(c._status_state)};
                 background:transparent;${past ? 'opacity:0.72;' : ''}">${esc(txt)}</span>`
            : `<span style="color:#64748b;">—</span>`;
          return `<td style="padding:5px 10px;width:1%;vertical-align:top;white-space:nowrap;">${inner}</td>`;
        }
        return '<td></td>';
      };
      // The LAST slot of a date closes the group; the ones above it keep
      // the faint hairline that separates one set from the next.
      const edge = isLast
        ? `border-bottom:2px solid ${GEDGE};`
        : 'border-bottom:1px solid rgba(255,255,255,0.04);';
      return `<tr style="${edge}background:rgba(255,255,255,0.02);${past ? 'opacity:0.78;' : ''}">`
           + cols.map(cellFor).join('') + '</tr>';
    };

    /* ─── Paging ────────────────────────────────────────────────────
       `visible` is what would actually render as a DATE row, so the page
       maths never counts a past row that is hidden -- a "Page 1 of 6"
       over three visible dates is the kind of arithmetic that makes a
       screen look broken. Slot rows are not paged: they travel with
       their parent, always.

       The past divider has to find its place inside the slice. With the
       past SHOWN it sits where the first past row really is. With it
       HIDDEN there is no such row, so it goes where those rows would
       have been: `sortRows` puts past LAST on an ascending date sort and
       FIRST on a descending one, and the divider follows. It only
       renders at all when the list is sorted by date (`showSplitHeader`),
       which is what makes that the only case to reason about. */
    const visible = STATE.rows.filter(r => STATE.showPast || !isPast(r));
    const pageCount = Math.max(1, Math.ceil(visible.length / PAGE_SIZE));
    if (STATE.page > pageCount - 1) STATE.page = pageCount - 1;
    const from = STATE.page * PAGE_SIZE;
    const to = Math.min(visible.length, from + PAGE_SIZE);
    const pageRows = visible.slice(from, to);

    let dividerAt = -1;
    if (showSplitHeader && pastCount > 0) {
      if (STATE.showPast) dividerAt = visible.findIndex(isPast);
      else dividerAt = STATE.sortDir === 1 ? visible.length : 0;
    }

    const rowsHtml = pageRows.map((r, i) => {
      const past = isPast(r);
      const splitHeader = (dividerAt === from + i) ? pastDividerHtml : '';
      const dateColor = past ? '#94a3b8' : '#e2e8f0';
      const cellOpacity = past ? 'opacity:0.78;' : '';
      const kids = _kids(r);
      const key = _rowKey(r);
      const openNow = _isOpen(r);
      /* The arrow is its own button, not a click handler on the whole row:
         the venue and artist cells hold links, and a row-wide handler would
         fight them. `aria-expanded` because this is a disclosure, and the
         label names the gig's date so it is not twenty identical buttons. */
      const lead = (kids.length && key)
        ? `<button type="button" onclick="window._publicGigsListToggleRow('${esc(key)}')"
             aria-expanded="${openNow ? 'true' : 'false'}"
             title="${openNow ? 'Hide' : 'Show'} the ${kids.length} slots on ${esc(fmtDate(r.date))}"
             style="background:transparent;border:0;color:#94a3b8;cursor:pointer;font-size:0.72rem;padding:0 6px 0 0;line-height:1;">${openNow ? '\u25be' : '\u25b8'}</button>`
        : (kids.length ? '' : '');
      const childrenHtml = (kids.length && openNow)
        ? kids.map((c, ci) => _childRow(c, r, past, ci === kids.length - 1))
              .join('')
        : '';
      /* The date row opens the group, so its rule goes ABOVE it. Its
         bottom rule closes the group only when nothing follows it inside
         the group -- with slots showing, the last slot row closes it
         instead, and a rule here as well would draw a line between a
         date and the sets that belong to it. */
      const gTop = hasGroups ? `border-top:2px solid ${GEDGE};` : '';
      const gBottom = (hasGroups && !childrenHtml)
        ? `border-bottom:2px solid ${GEDGE};`
        : 'border-bottom:1px solid rgba(255,255,255,0.05);';
      return `${splitHeader}
        <tr style="${gTop}${gBottom}${cellOpacity}">
          ${cols.map(k => _cellFor(k, r, past, dateColor, lead)).join('')}
        </tr>${childrenHtml}`;
    }).join('')
      // `dividerAt === visible.length` is the past-hidden ascending case:
      // the divider belongs after the last row, an index the map never
      // visits. Only on the final page, or it would print on every one.
      + ((dividerAt >= 0 && dividerAt === to && to === visible.length)
          ? pastDividerHtml : '');

    const theadHtml = cols.map(k => th(k, _COLUMN_LABELS[k] || k)).join('');
    const pagerHtml = (pageCount > 1) ? _pagerHtml(pageCount, from, to, visible.length) : '';

    body.innerHTML = `
      <div style="overflow:auto;max-height:calc(88vh - 140px);border:1px solid #2a3040;border-radius:8px;">
        <table style="width:100%;border-collapse:collapse;">
          <thead><tr>${theadHtml}</tr></thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
      ${pagerHtml}
      <div style="margin-top:12px;font-size:0.75rem;color:#64748b;text-align:right;">
        ${STATE.rows.length} ${STATE.rows.length === 1 ? 'gig' : 'gigs'} total${_slotTotal() ? ` · ${_slotTotal()} slots` : ''}${pastCount > 0 && !STATE.showPast ? ` · ${pastCount} past hidden` : ''}
      </div>`;
  }

  /* Prev / Next with the range spelled out, drawn only when there IS a
     second page -- a pager over eleven rows is furniture. The range is
     words and numbers rather than page dots: "Dates 21-40 of 137" says
     where you are without counting, and the owner reads these lists to
     find a night, not to admire the navigation. */
  function _pagerHtml(pageCount, from, to, total) {
    const btn = (target, label, on) => on
      ? `<button type="button" onclick="window._publicGigsListPage(${target})"
           style="padding:4px 11px;font-size:0.74rem;font-weight:700;cursor:pointer;
                  color:#cbd5e1;background:rgba(255,255,255,0.06);
                  border:1px solid rgba(255,255,255,0.18);border-radius:6px;">${label}</button>`
      : `<span style="padding:4px 11px;font-size:0.74rem;font-weight:700;
             color:#475569;border:1px solid rgba(255,255,255,0.07);
             border-radius:6px;">${label}</span>`;
    return `<div style="margin-top:12px;display:flex;align-items:center;
              justify-content:center;gap:10px;flex-wrap:wrap;">
        ${btn(STATE.page - 1, '\u2039 Prev', STATE.page > 0)}
        <span style="font-size:0.74rem;color:#94a3b8;font-weight:600;">
          Dates ${from + 1}\u2013${to} of ${total}
          <span style="color:#64748b;font-weight:500;">
            \u00b7 page ${STATE.page + 1} of ${pageCount}</span>
        </span>
        ${btn(STATE.page + 1, 'Next \u203a', STATE.page < pageCount - 1)}
      </div>`;
  }

  /* ONE ORDERED SPEC FOR BOTH EXPORTS (2026-12-04, the owner: *"Export
     to Excel and Export to PDF, make these columns in this order: Venue,
     Date, Title, Slot, Start, End, Status, Pay, Artist, Artist Type,
     Lineup, Styles"*).

     One spec rather than two hand-written lists, which is what the CSV
     and the PDF were: they already disagreed -- the CSV carried Artist,
     Title and Slot and the PDF carried none of them -- and a column
     added to one would have gone on disagreeing silently. The screen's
     own column order is a SEPARATE question and deliberately different:
     a venue scanning dates wants Date first, while a downloaded file has
     to say which venue it is about before anything else.

     `when` keeps a column out when no row has anything for it, so the
     three public callers still export what they always did rather than
     six empty columns of a feature they do not have. City and State are
     the mirror of that: they are a public list's useful pair and are
     meaningless on a venue's own calendar, so they ride along only for a
     caller that shows a location column.
     The order is the owner's, with City/State inserted where they used
     to sit. */
  function _exportSpec(flat) {
    const any = (fn) => flat.some(fn);
    const hasLoc = STATE.columns.includes('city')
                   || STATE.columns.includes('address');
    const spec = [
      { label: 'Venue', when: true, get: (r) => r.venue_name || '' },
      { label: 'City', when: hasLoc, get: (r) => r.city || '' },
      { label: 'State', when: hasLoc, get: (r) => r.state || '' },
      { label: 'Date', when: true, get: (r) => fmtDate(r.date) },
      { label: 'Title', when: true, get: (r) => r.title || '' },
      { label: 'Slot', when: true,
        get: (r) => (r.is_multi_slot ? `Slot ${r.slot_number || ''}` : '') },
      { label: 'Start', when: true, get: (r) => fmtTime(r.start_time) },
      { label: 'End', when: true, get: (r) => fmtTime(r.end_time) },
      { label: 'Status', when: any(r => r._status), get: (r) => r._status || '' },
      { label: 'Pay', when: any(r => r._pay), get: (r) => r._pay || '' },
      { label: 'Artist', when: any(r => r.artist_name),
        get: (r) => r.artist_name || '' },
      { label: 'Artist Type', when: any(r => r._artist_type),
        get: (r) => r._artist_type || '' },
      { label: 'Lineup', when: any(r => r._lineup), get: (r) => r._lineup || '' },
      { label: 'Styles', when: any(r => r._styles), get: (r) => r._styles || '' },
    ];
    return spec.filter(c => c.when);
  }

  // ---------- Export: CSV ----------
  function exportCsv() {
    if (!STATE.rows.length) return;
    sortRows();
    const flat = _flatRows();
    const spec = _exportSpec(flat);
    const escCsv = (s) => {
      const v = String(s == null ? '' : s);
      return /[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v;
    };
    const lines = [spec.map(c => c.label).join(',')];
    flat.forEach(r => {
      lines.push(spec.map(c => escCsv(c.get(r))).join(','));
    });
    const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8;' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `${STATE.exportBasename || 'gigs'}.csv`;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
  }

  // ---------- Export: PDF ----------
  function exportPdf() {
    if (!STATE.rows.length) return;
    sortRows();
    const today = (new Date()).toLocaleDateString();
    const flat = _flatRows();
    /* THE SAME SPEC THE CSV USES, so the two files cannot disagree about
       what is in them -- they already did: the CSV carried Artist, Title
       and Slot and this one carried none of the three, each in its own
       hand-written list. One cell per column now, rather than the old
       composite Venue cell that stacked the artist and title inside it,
       because a column the owner named has to BE a column. */
    const spec = _exportSpec(flat);
    const rowsHtml = flat.map(r => '<tr>'
      + spec.map(c => `<td>${esc(c.get(r))}</td>`).join('')
      + '</tr>').join('');
    const html = `<!DOCTYPE html><html><head><meta charset="utf-8">
<title>${esc(STATE.title)} — GigsFill</title>
<style>
  @page { size: landscape; margin: 0.5in; }
  * { box-sizing: border-box; }
  body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif; color: #111; margin: 0; padding: 16px; }
  .hdr { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 14px; border-bottom: 2px solid #111; padding-bottom: 8px; }
  .hdr h1 { font-size: 18px; margin: 0; }
  .hdr .meta { font-size: 11px; color: #555; }
  table { width: 100%; border-collapse: collapse; font-size: 11px; page-break-inside: auto; }
  thead { display: table-header-group; }
  tr { page-break-inside: avoid; page-break-after: auto; }
  th, td { padding: 6px 8px; text-align: left; border-bottom: 1px solid #ddd; vertical-align: top; }
  th { background: #f3f4f6; font-size: 10px; text-transform: uppercase; letter-spacing: 0.03em; }
  .slot { display: inline-block; padding: 1px 5px; font-size: 9px; background: #ede9fe; color: #6d28d9; border-radius: 3px; margin-left: 4px; }
  .title { font-size: 10px; color: #6b7280; font-style: italic; margin-top: 1px; }
  .artist { font-size: 10px; color: #059669; font-weight: 600; margin-top: 1px; }
  .print-btn { position: fixed; top: 10px; right: 10px; padding: 8px 16px; background: #2563eb; color: white; border: none; border-radius: 6px; font-size: 13px; font-weight: 600; cursor: pointer; }
  @media print { .print-btn { display: none; } }
</style></head><body>
  <button class="print-btn" onclick="window.print()">Print / Save as PDF</button>
  <div class="hdr">
    <h1>${esc((STATE.title || '').replace(/^[^\w]+/, ''))}</h1>
    <div class="meta">Generated ${esc(today)} · ${STATE.rows.length} ${STATE.rows.length === 1 ? 'gig' : 'gigs'}${_slotTotal() ? ' · ' + flat.length + ' slots' : ''}</div>
  </div>
  <table>
    <thead><tr>${spec.map(c => '<th>' + esc(c.label) + '</th>').join('')}</tr></thead>
    <tbody>${rowsHtml}</tbody>
  </table>
  <script>window.addEventListener('load', function(){ setTimeout(function(){ window.print(); }, 300); });</` + `script>
</body></html>`;
    const w = window.open('', '_blank');
    if (!w) {
      alert('Could not open print preview — please allow pop-ups for GigsFill.');
      return;
    }
    w.document.open(); w.document.write(html); w.document.close();
  }

  function close() {
    const o = document.getElementById('publicGigsListOverlay');
    if (o) o.remove();
  }

  function open(config) {
    STATE.rows = Array.isArray(config.rows) ? config.rows.slice() : [];
    /* OPEN, every time. 2026-12-04, the owner: *"default this popup as
       Expand All defaulted on."* -- this list is read as a snapshot of
       the whole board, and a board that starts folded makes the reader
       press something once per date to see it.
       Rebuilt from THIS call's rows rather than kept: a Set left over
       from the previous open would expand whichever gig happened to
       share an id, which is why it used to be cleared here. */
    STATE.expanded = new Set(
      STATE.rows.filter(r => _kids(r).length && _rowKey(r)).map(_rowKey));
    STATE.title = config.title || '📅 All Gigs';
    STATE.exportBasename = config.exportBasename || 'gigs';
    // Filter caller-supplied columns down to the known set so a typo
    // can't break render. Empty / missing → fall back to default.
    if (Array.isArray(config.columns) && config.columns.length) {
      STATE.columns = config.columns.filter(k => k in _COLUMN_LABELS);
      if (!STATE.columns.length) STATE.columns = _DEFAULT_COLUMNS.slice();
    } else {
      STATE.columns = _DEFAULT_COLUMNS.slice();
    }
    STATE.sortCol = 'date';
    STATE.sortDir = 1;
    STATE.showPast = false;  // collapsed by default on each open
    STATE.page = 0;

    let overlay = document.getElementById('publicGigsListOverlay');
    if (overlay) overlay.remove();
    overlay = document.createElement('div');
    overlay.id = 'publicGigsListOverlay';
    overlay.style.cssText = 'position:fixed;inset:0;z-index:9000;background:rgba(0,0,0,0.72);display:flex;align-items:center;justify-content:center;padding:20px;';
    overlay.addEventListener('click', (e) => { if (e.target === overlay) e.stopPropagation(); });
    // 2026-09-10: ID-scoped style block. Inline styles kept losing to
    // a global `a { text-decoration: none }` in gigsfill-modern.css
    // even with !important — the modal renders in a portaled overlay
    // where cascade behavior surprised us. ID+class selectors here
    // beat any element selector on specificity, and !important on the
    // essentials makes it invincible. Every downstream !important on
    // inline styles is now redundant but harmless.
    overlay.innerHTML = `
      <style>
        #publicGigsListOverlay a.gf-mv-link {
          color: #7c6bff !important;
          text-decoration: underline !important;
          text-decoration-color: #7c6bff !important;
          text-decoration-thickness: 2px !important;
          text-underline-offset: 3px !important;
          font-weight: 600 !important;
          cursor: pointer !important;
        }
        #publicGigsListOverlay a.gf-mv-link.past {
          color: #a99bff !important;
          text-decoration-color: #a99bff !important;
        }
        #publicGigsListOverlay a.gf-mv-link:hover {
          background: rgba(124,107,255,0.12);
        }
        #publicGigsListOverlay a.gf-ma-link {
          color: #22c55e !important;
          text-decoration: underline !important;
          text-decoration-color: #22c55e !important;
          text-decoration-thickness: 2px !important;
          text-underline-offset: 3px !important;
          font-weight: 600 !important;
          cursor: pointer !important;
        }
        #publicGigsListOverlay a.gf-ma-link.past {
          color: #86efac !important;
          text-decoration-color: #86efac !important;
        }
        #publicGigsListOverlay a.gf-ma-link:hover {
          background: rgba(34,197,94,0.12);
        }
        #publicGigsListOverlay a.gf-mmap-link {
          color: #7dd3fc !important;
          text-decoration: underline !important;
          text-decoration-color: #7dd3fc !important;
          text-decoration-thickness: 1.5px !important;
          text-underline-offset: 3px !important;
          cursor: pointer !important;
        }
        #publicGigsListOverlay a.gf-mmap-link:hover {
          background: rgba(125,211,252,0.1);
        }
      </style>
      <div style="background:#1a1f2e;border:1px solid #2a3040;border-radius:14px;width:100%;max-width:1100px;max-height:92vh;display:flex;flex-direction:column;box-shadow:0 20px 60px rgba(0,0,0,0.55);">
        <div style="display:flex;align-items:center;justify-content:space-between;padding:16px 22px;border-bottom:1px solid #2a3040;flex-wrap:wrap;gap:10px;">
          <div style="display:flex;align-items:baseline;gap:12px;">
            <div style="font-size:1.05rem;font-weight:700;color:#e2e8f0;">${esc(STATE.title)}</div>
            <div style="font-size:0.75rem;color:#94a3b8;">Chronological · closest first</div>
          </div>
          <div style="display:flex;gap:8px;align-items:center;">
            <button onclick="window._publicGigsListExportCsv()" style="font-size:0.75rem;color:#94a3b8;background:transparent;padding:4px 10px;border:1px solid rgba(255,255,255,0.12);border-radius:6px;cursor:pointer;" onmouseover="this.style.borderColor='rgba(34,197,94,0.4)';this.style.color='#22c55e'" onmouseout="this.style.borderColor='rgba(255,255,255,0.12)';this.style.color='#94a3b8'">📊 Export to Excel (.csv)</button>
            <button onclick="window._publicGigsListExportPdf()" style="font-size:0.75rem;color:#94a3b8;background:transparent;padding:4px 10px;border:1px solid rgba(255,255,255,0.12);border-radius:6px;cursor:pointer;" onmouseover="this.style.borderColor='rgba(6,182,212,0.4)';this.style.color='#06b6d4'" onmouseout="this.style.borderColor='rgba(255,255,255,0.12)';this.style.color='#94a3b8'">📄 Export to PDF</button>
            <button onclick="window._publicGigsListClose()" style="background:transparent;border:none;color:#94a3b8;font-size:1.3rem;cursor:pointer;line-height:1;padding:0 6px;" title="Close">✕</button>
          </div>
        </div>
        <div id="publicGigsListBody" style="overflow:auto;padding:14px 18px 18px;flex:1;">
        </div>
      </div>`;
    document.body.appendChild(overlay);
    render();
  }

  function togglePast() {
    STATE.showPast = !STATE.showPast;
    STATE.page = 0;
    render();
  }

  window.openPublicGigsListModal = open;
  window._publicGigsListClose     = close;
  window._publicGigsListSort      = setSort;
  window._publicGigsListExportCsv = exportCsv;
  window._publicGigsListExportPdf = exportPdf;
  window._publicGigsListTogglePast = togglePast;
  window._publicGigsListToggleRow  = toggleRow;
  window._publicGigsListExpandAll  = expandAll;
  window._publicGigsListPage       = goPage;
})();
