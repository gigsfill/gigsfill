/**
 * Artist external-gig CRUD + calendar injection
 * ==============================================
 * Artists log gigs they booked at venues that AREN'T on GigsFill so their
 * calendar + public profile reflect a full schedule. Never surfaces on
 * venue calendars or the city public calendar — purely artist-owned.
 *
 * State: window._extGigs = array of external-gig rows for the current
 * artist. Refreshed via loadExternalGigs() on init + after every save/
 * delete. The artist.book-gigs.js day-cell click handler defers to our
 * openAddExternalGigModal() (2026-08-01 swap: replaced openDayGigsModal).
 *
 * Modal (2026-08-01):
 *   • .modal-clean chrome matches the venue Create Gig modal so the
 *     visual language is consistent (purple/cyan gradient separator,
 *     .modal-row grid layout).
 *   • Date: GfDatePicker (shared dark popup — see gf-date-picker.js).
 *   • State: <select> populated from window.US_STATES once on first open.
 *   • City: initCityAutocomplete → auto-fills state on match.
 *   • Venue Name: local autocomplete against /api/venues/public — on pick
 *     auto-fills address/city/state.
 *   • Times default to 19:00/22:00; end-blur silently +12h if end < start
 *     AND end < 12 (PM typo).
 *   • Artist Type / Lineup / Styles: pill selectors mirroring venue create
 *     modal's artist-type filter row. Lineup + Styles reveal only when
 *     Live Band is active.
 *
 * Rendering: after the main calendar renders, injectExternalBubbles()
 * walks .calendar-day cells and appends a bubble per external gig with
 * a distinct grey/muted style + "EXT" tag so users can tell them apart
 * from real GigsFill gigs.
 */
(function () {
  'use strict';

  const STYLE_OPTIONS = (window.GF_STYLES || ['Rock','Pop','Country','Hip-Hop','Jazz','Latin','Rap','Reggae']);

  let _artistId = null;
  let _artistName = null;
  let _artistDefaults = null;     // { artist_type, lineup[], styles[] } from artist profile
  let _extGigs = [];              // cached: current artist's external gigs
  let _editingId = null;          // non-null when the modal is in edit mode
  let _initedChrome = false;      // one-shot: state dropdown + autocompletes
  // `_venuesCache` retired 2026-11-19: the whole venue list is no
  // longer fetched. See _searchVenues, which asks the server per query.
  let _datePicker = null;         // GfDatePicker instance on extGigDate
  let _deadlinePicker = null;     // ...and on the showcase reply-by date
  let _scContacts = [];           // the artist's list, for the picker
  let _scChosen = new Set();      // ids ticked in 'Choose who'
  // _scTruncated and _scMailable were READ by _setScCount and never
  // declared anywhere, so every render of the picker threw
  // "ReferenceError: _scTruncated is not defined" -- after the rows were
  // written but before the "N selected" line, which is why that line was
  // always blank. Declared here, set from the response.
  let _scTruncated = false;       // more on the list than the picker holds
  let _scMailable = 0;            // how many there really are
  let _scLoading = false;         // the list is on its way
  let _scLoaded = {};             // showcase rows by id, as last fetched
  let _scByGig = {};              // showcase rows by external_gig_id

  // Flyer modal state — populated in _initChrome() bindings + reset on modal
  // open. Three concerns:
  //   • _flyerPending: File object staged by the user but not yet uploaded
  //     (upload deferred until Save fires — new gigs don't have an id yet,
  //     and even for edits we want save-atomicity in the perceived flow).
  //   • _flyerRemovePending: user hit "Remove flyer" on an existing gig
  //     — we DELETE the flyer after the main save succeeds.
  //   • _flyerCurrentUrl: the currently-persisted flyer URL for this gig
  //     (populated when opening the edit modal), so the preview shows the
  //     existing image without a re-fetch.
  let _flyerPending = null;
  let _flyerRemovePending = false;
  let _flyerCurrentUrl = null;

  // ── PUBLIC INIT ─────────────────────────────────────────────────────
  window.initExternalGigs = async function (artistId, artistName, defaults) {
    _artistId = parseInt(artistId, 10);
    _artistName = artistName || '';
    _artistDefaults = defaults || null;
    if (!_artistId) return;
    await loadExternalGigs();
    _watchCalendar();
  };

  // ── LOAD ────────────────────────────────────────────────────────────
  async function loadExternalGigs() {
    if (!_artistId) return;
    // Both at once. The showcases are needed at BUBBLE time -- to color
    // the gig and to put the headcount in the hover card -- so fetching
    // them per gig when a modal opens is too late. One request covers the
    // whole calendar; most artists have a handful of showcases.
    const [gigs, shows] = await Promise.all([
      fetch(`/api/artists/${_artistId}/external-gigs`, { credentials: 'include' })
        .then(r => (r.ok ? r.json() : []))
        .catch(e => { console.warn('[extGigs] load failed:', e); return []; }),
      /* `?artist_id=` because the server used to guess, and on an
         account with two artist profiles it guessed wrong -- the second
         artist's Showcases list showed the FIRST artist's showcases, which
         reads as the artist's own work having been lost. */
      fetch(`/api/showcases?artist_id=${_artistId}`, { credentials: 'include' })
        .then(r => (r.ok ? r.json() : {}))
        .catch(() => ({})),
    ]);
    _extGigs = Array.isArray(gigs) ? gigs : [];
    _scByGig = {};
    ((shows && shows.showcases) || []).forEach(sc => {
      if (sc.external_gig_id) _scByGig[sc.external_gig_id] = sc;
    });
    injectExternalBubbles();
  }
  window.reloadExternalGigs = loadExternalGigs;

  // ── CALENDAR INJECTION ──────────────────────────────────────────────
  // Watch ONLY the direct children of the #calendar element (subtree:false).
  // artist.book-gigs.js re-renders by clearing calendarEl and appending
  // fresh cells — a direct-children mutation — so we still catch it.
  // Watching the whole subtree would fire on our own appendChild inside
  // .gigs-container, kicking off an inject → mutation → inject loop at
  // 60fps that constantly tore down + re-created the bubble, eating clicks.
  let _mo = null;
  let _injecting = false;
  function _watchCalendar() {
    const cal = document.getElementById('calendar');
    if (!cal || _mo) return;
    _mo = new MutationObserver(() => {
      if (_injecting) return;  // ignore our own mutations
      if (_mo._raf) cancelAnimationFrame(_mo._raf);
      _mo._raf = requestAnimationFrame(injectExternalBubbles);
    });
    _mo.observe(cal, { childList: true, subtree: false });
    injectExternalBubbles();
  }

  function injectExternalBubbles() {
    if (!_artistId) return;
    const byDate = {};
    _extGigs.forEach(g => {
      if (!g.date) return;
      (byDate[g.date] = byDate[g.date] || []).push(g);
    });
    _injecting = true;
    try {
      ['calendar', 'calendar2'].forEach(calId => {
        const cal = document.getElementById(calId);
        if (!cal) return;
        // Wipe ALL existing external bubbles calendar-wide first, then
        // re-inject only the current set. Previously this only removed
        // bubbles on cells whose dates were in the fresh list — so a
        // deleted gig's bubble stayed in the DOM until a full calendar
        // re-render fired. Also had an early-return when _extGigs was
        // empty which left the last remaining bubble stranded after
        // deleting the sole external gig.
        cal.querySelectorAll('.ext-gig-bubble').forEach(el => el.remove());
        if (!_extGigs.length) return;
        const cells = cal.querySelectorAll('.calendar-day[data-date]');
        cells.forEach(cell => {
          const date = cell.getAttribute('data-date');
          if (!date || !byDate[date]) return;
          const container = cell.querySelector('.gigs-container') || cell;
          byDate[date].forEach(g => container.appendChild(_bubble(g)));
        });
      });
    } finally {
      _injecting = false;
    }
  }

  // Local copy of formatTime12Hour — artist.book-gigs.js keeps its own
  // inside an IIFE (not global) so we can't reuse it. Same logic:
  // 19:00 → 7:00 PM; 00:00 → 12:00 AM.
  function _fmtTime12(timeStr) {
    if (!timeStr) return '';
    const [h, m] = timeStr.split(':').map(Number);
    const period = h >= 12 ? 'PM' : 'AM';
    const hour = ((h + 11) % 12) + 1;
    return `${hour}:${String(m).padStart(2, '0')} ${period}`;
  }

  // Icon lookup mirrors artist.book-gigs.js:1083 exactly so external-gig
  // bubbles pick the same emoji per Artist Type as booked-mine bubbles.
  const _ICONS = {
    'Live Band': '🎸', 'DJ': '🎧', 'Comedian': '🎤',
    'Trivia Host': '🧠', 'Open Mic MC': '🎙️', 'Karaoke MC': '🎶',
  };

  function _bubble(g) {
    const d = document.createElement('div');
    // `gig booked-mine` classes → picks up the electric-cyan gradient
    // from artist-book-gigs.html:656 (.calendar .gig.booked-mine). Also
    // tag the element as ext-gig-bubble so injectExternalBubbles() can
    // find and dedupe on re-render.
    const sc = _scByGig[g.id] || null;
    // A showcase that has not found a room yet is NOT a booked gig, and
    // the calendar must not imply it is. It gets its own class -- violet,
    // dashed, pulsing -- plus the word SHOWCASE in the bubble itself.
    // The word is the part that actually works: color alone is no use to
    // a colorblind artist, and this calendar already spends green, red,
    // cyan, blue and amber on other states.
    const gathering = !!sc && sc.status !== 'confirmed';
    d.className = 'gig ext-gig-bubble ' +
      (gathering ? 'showcase-gathering' : 'booked-mine');
    const time = _fmtTime12(g.start_time || '');
    const icon = gathering ? '◉' : (_ICONS[g.artist_type] || '🎵');
    const venueLine = gathering
      ? ('SHOWCASE · ' + (g.venue_city || 'TBD'))
      : (g.venue_name || '(venue)');
    d.textContent = `${icon} ${time ? time + ' · ' : ''}${venueLine}`;
    d.title = [
      gathering ? 'SHOWCASE GIG — no venue yet' : '',
      (g.venue_name || '') + (time ? '  ' + time : ''),
      [g.venue_city, g.venue_state].filter(Boolean).join(', '),
      g.notes ? '\n' + g.notes : '',
    ].filter(Boolean).join('\n');
    // Explicit window. reference — a bare identifier is looked up via
    // the global object in browsers but was unreliable in some contexts
    // during earlier iterations. `window.openEditExternalGigModal` is
    // always defined by the time this bubble is clicked.
    d.addEventListener('click', (e) => {
      e.stopPropagation();
      if (typeof window.openViewExternalGigModal === 'function') {
        window.openViewExternalGigModal(g);
      }
    });
    // Same hover card as regular booked bubbles — pass a pre-built
    // __card payload so gig-hover-card.js renders the identical shape
    // (header / date-time / venue / location / lineup + style chips).
    if (typeof window.attachGigHoverCard === 'function') {
      window.attachGigHoverCard(d, _hoverPayload(g, sc));
    }
    return d;
  }

  // Build a __card:true payload matching the shape gig-hover-card.js
  // emits from payloadFromGig(). Kept in sync with the same helper on
  // artist-profile.html. Header renders as "Booked — {ArtistName}" so
  // external gigs read identically to real booked gigs in the hover.
  function _hoverPayload(g, sc) {
    const start = g.start_time || '';
    const end   = g.end_time   || '';
    const city  = g.venue_city || '';
    const state = g.venue_state || '';
    const gathering = !!sc && sc.status !== 'confirmed';
    return {
      __card: true,
      // Rendered above everything else in the card, by gig-hover-card.js.
      // The tally comes with it so the artist gets the number without
      // opening anything -- which is the question they are hovering to ask.
      bannerHtml: sc && window.GfShowcase
        ? window.GfShowcase.badgeHtml(sc) +
          window.GfShowcase.tallyHtml(sc.tally) +
          (sc.rsvp_deadline
            ? '<div class="gfsc-hover-by">' +
              (_pastDeadline(sc.rsvp_deadline) ? 'replies closed ' : 'reply by ') +
              _esc(_fmtDateLong(sc.rsvp_deadline)) + '</div>'
            : '')
        : '',
      headerPrefix: gathering ? 'Showcase — ' : 'Booked — ',
      artistChips: _artistName ? [{ id: _artistId, name: _artistName }] : [],
      openSlotsSuffix: '',
      isOpen: false,
      venue: g.venue_name || '',
      streetAddress: g.venue_address || '',
      cityState: city && state ? `${city}, ${state}` : (city || state || ''),
      date: _fmtDateLong(g.date),
      time: _fmtTime12(start) + (end ? ` – ${_fmtTime12(end)}` : ''),
      slotLines: null,
      lineupChips: Array.isArray(g.lineup) ? g.lineup : [],
      styleChips:  Array.isArray(g.styles) ? g.styles : [],
      mapsUrl: '',
      artistType: g.artist_type || '',
    };
  }

  // 'YYYY-MM-DD' compares correctly as a string, and the deadline day
  // itself still counts as open -- matching _past_deadline() on the
  // server, which uses `<` and not `<=`.
  function _pastDeadline(iso) {
    // The VIEWER's today, not UTC's (2026-11-30). `toISOString` answers
    // tomorrow from about 4pm Pacific, so on the deadline day itself the
    // showcase closed about eight hours early -- and the comment above
    // promises the deadline day still counts as open.
    const today = (typeof gfToday === 'function')
      ? gfToday() : new Date().toISOString().slice(0, 10);
    return !!iso && String(iso).slice(0, 10) < today;
  }

  // The banner at the top of the view modal. Hidden again for an ordinary
  // gig, because the element is reused across every gig the artist clicks.
  function _setShowcaseBanner(sc) {
    const el = document.getElementById('extGigViewBanner');
    if (!el) return;
    if (!sc || !window.GfShowcase) {
      el.style.display = 'none';
      el.innerHTML = '';
      return;
    }
    el.innerHTML = window.GfShowcase.badgeHtml(sc);
    el.style.display = '';
  }

  // ── VIEW MODAL ──────────────────────────────────────────────────────
  // Read-only details view that mirrors the visual language of the
  // regular gig-modal (gig-modal.js renderGigModal). Populated at open
  // time from the passed row. Edit / Delete buttons defer to the
  // existing edit modal + delete handler.
  let _viewingGig = null;

  window.openViewExternalGigModal = function (g) {
    _viewingGig = g;
    const body = document.getElementById('extGigViewBody');
    const title = document.getElementById('extGigViewTitle');
    if (!body || !title) return;
    // Cleared first, then set again by _loadShowcaseResults if this gig
    // has one. The element is reused for every gig the artist clicks, so
    // without this the last showcase's badge sits above a booked gig.
    _setShowcaseBanner(_scByGig[g.id] || null);
    title.textContent = g.venue_name || 'Gig Details';
    body.innerHTML = _renderExtGigBody(g);

    // Configure the flyer footer button based on whether the gig has one.
    // With flyer → "🎨 View Event Flyer" opens lightbox.
    // Without → "📎 Add Event Flyer" opens the edit modal (artist can
    // upload from the flyer section there).
    const flyerBtn = document.getElementById('extGigViewFlyerBtn');
    if (flyerBtn) {
      if (g.flyer_url) {
        const bust = g.flyer_uploaded_at ? `?t=${encodeURIComponent(g.flyer_uploaded_at)}` : '';
        const src = g.flyer_url + bust;
        flyerBtn.textContent = 'View Event Flyer';
        flyerBtn.onclick = () => window.showExtFlyerModal(src);
      } else {
        flyerBtn.textContent = 'Add Event Flyer';
        flyerBtn.onclick = () => window.editExternalGigFromView();
      }
    }
    // Showcase results, if this gig has one. Fetched after the modal is
    // already open and painted: an artist clicking a gig bubble is asking
    // about the gig, and one extra request must not delay what they asked
    // for. The block appends when the answer arrives.
    const scBox = document.getElementById('extGigViewShowcase');
    if (scBox) {
      scBox.innerHTML = '';
      scBox.style.display = 'none';
      _loadShowcaseResults(g.id, scBox);
    }

    document.getElementById('extGigViewModal').classList.remove('hidden');
  };

  async function _loadShowcaseResults(gigId, box) {
    if (!gigId) return;
    let d;
    try {
      const r = await fetch(`/api/showcases/for-external-gig/${gigId}`,
                            { credentials: 'include' });
      d = await r.json();
    } catch (e) { return; }
    if (!d || !d.showcase) return;          // most gigs have none

    const esc = window.esc || (x => String(x == null ? '' : x));
    const sc = d.showcase;
    // Kept so "We Got A Venue" can write the announcement for the artist
    // without a second round trip for the date and times already shown.
    _scLoaded[sc.id] = sc;

    // "TBD" is a placeholder in the calendar row, not a heading. A
    // showcase gig has no venue yet, so title it by what it IS.
    const titleEl = document.getElementById('extGigViewTitle');
    if (titleEl && /^(tbd|)$/i.test((titleEl.textContent || '').trim())) {
      titleEl.textContent = sc.title ||
        ('Showcase' + (sc.city ? ' \u2014 ' + sc.city : ''));
    }
    const c = window.GfShowcase.counts(d.tally);
    const url = sc.share_url || (location.origin + '/s/' + sc.slug);
    // The banner at the very top of the modal, before anything else: a
    // showcase is not a booked gig, and the first thing the artist sees
    // has to say so.
    _setShowcaseBanner(sc);

    const rows = (d.rsvps || []).map(r => {
      const c = r.answer === 'yes' ? '#34d399'
              : r.answer === 'maybe' ? '#fbbf24' : 'var(--text-gray)';
      return '<div style="display:flex;gap:10px;align-items:center;font-size:0.76rem;' +
        'padding:4px 7px;border-radius:5px;background:rgba(255,255,255,0.03);">' +
        '<span style="flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;' +
        'white-space:nowrap;color:var(--text);">' + esc(r.name || r.email) + '</span>' +
        (r.party_size > 1
          ? '<span style="flex:0 0 auto;color:#a78bfa;">+' + (r.party_size - 1) + '</span>'
          : '') +
        '<span style="flex:0 0 auto;width:54px;text-align:right;color:' + c + ';">' +
        esc(r.answer) + '</span></div>';
    }).join('');

    box.innerHTML =
      '<div class="modal-separator"></div>' +
      '<div style="display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;margin:14px 0 10px;">' +
        '<strong style="font-size:0.9rem;color:var(--text);">Showcase Replies</strong>' +
        (sc.rsvp_deadline
          ? '<span style="font-size:0.72rem;color:' + (d.closed ? '#fbbf24' : 'var(--text-gray)') + ';">' +
            (d.closed ? 'closed ' : 'reply by ') + esc(sc.rsvp_deadline) + '</span>'
          : '') +
      '</div>' +
      window.GfShowcase.tallyHtml(d.tally, sc.id) +
      // Never "N are coming". A venue told 40 that sees 15 never trusts
      // the number again, and the artist is the one who repeats it.
      (c.yesReplies >= 5
        ? '<div style="background:rgba(251,191,36,0.08);border-left:3px solid #f59e0b;' +
          'border-radius:0 6px 6px 0;padding:8px 11px;margin:10px 0;color:#fcd34d;' +
          'font-size:0.74rem;line-height:1.55;">' + c.yesReplies +
          ' people <strong>said</strong> they would come' +
          (c.yes > c.yesReplies
            ? ' (' + c.yes + " counting the people they're bringing)" : '') +
          '. Tell a venue exactly that &mdash; a free yes becomes a body ' +
          'maybe half the time.</div>'
        : '<div style="height:10px;"></div>') +
      (rows
        ? '<div style="display:flex;flex-direction:column;gap:3px;max-height:180px;' +
          'overflow-y:auto;margin-bottom:10px;">' + rows + '</div>'
        : '<div style="color:var(--text-gray);font-size:0.78rem;margin-bottom:10px;">' +
          'Nobody has replied yet.</div>') +
      // Buttons, not links dressed as buttons, and each says what it does
      // on hover: "Manage" and "Open Page" are not self-explanatory.
      '<div style="display:flex;gap:7px;flex-wrap:wrap;">' +
        // 2026-11-24: the three steps, numbered, in the order they run --
        // and in the SAME order as artist-showcases.html, which listed
        // them differently. Asking the list is step one because the
        // headcount is what the pitch is made of; this page used to lead
        // with the pitch. The dialog remembers who was picked last time.
        '<button class="btn ghost sc-act" ' +
          'title="Step one: send the ask \u2014 to everyone, or to the people ' +
          'you pick. It opens with whoever you chose last time already ticked. ' +
          'The replies are the headcount you pitch with." ' +
          'onclick="window.emailShowcaseList(' + sc.id + ')">1. Email My List</button>' +
        (sc.status === 'confirmed' ? '' :
          '<button class="btn primary sc-act" ' +
            'title="Step two: email a venue&#39;s booker these numbers. You type ' +
            'one address; we write the pitch and send it with your name on it, ' +
            'and they can answer yes or no from the email." ' +
            'onclick="window.pitchVenue(' + sc.id + ')">2. Email A Venue</button>' +
          '<button class="btn ghost sc-act" style="color:#34d399 !important;' +
            'border-color:rgba(52,211,153,0.4) !important;" ' +
            'title="Step three: a room said yes. Puts the venue on this gig and ' +
            'emails everyone who said yes or maybe with the details." ' +
            'onclick="window.lockInVenue(' + sc.id + ')">3. We Got A Venue</button>') +
        '<button class="btn ghost sc-act" ' +
          'title="Copy the link to share: ' + esc(url) + '" ' +
          'onclick="window.copyShowcaseLink(&quot;' + esc(url) + '&quot;, this)">Copy Link</button>' +
        '<button class="btn ghost sc-act" ' +
          'title="Open the page your people see, in a new tab." ' +
          'onclick="window.open(&quot;' + esc(url) + '&quot;, &quot;_blank&quot;)">Open Page</button>' +
        '<button class="btn ghost sc-act" ' +
          'title="Every showcase you have going, and the list of people you ' +
          'email about them \u2014 paste in more, see who has unsubscribed." ' +
          'onclick="window.location.href=&quot;/app/artist-showcases.html' +
          '?artist_id=' + _artistId + '&quot;">' +
          'My List &amp; Showcases</button>' +
      '</div>';
    box.style.display = '';
  }

  // ── Pitching a venue, and locking one in ──────────────────────────
  //
  // Both dialogs live in showcase-actions.js, because the Showcases page
  // offers the same two and the two hand-written copies had already
  // drifted apart (one made the address optional, the other required).
  window.emailShowcaseList = function (showcaseId) {
    window.GfShowcase.emailList(showcaseId, () => {
      // The tally on the bubble and in the hover card does not change by
      // sending, but the "nobody has replied" line will as answers come
      // in, and the artist is about to go and look.
      if (typeof loadExternalGigs === 'function') loadExternalGigs();
    });
  };

  window.pitchVenue = function (showcaseId) {
    window.GfShowcase.pitchVenue(showcaseId, () => {
      // Re-open nothing: the artist is looking at a success dialog. The
      // calendar reloads so the pitch count on the gig is current next
      // time they click it.
      if (typeof loadExternalGigs === 'function') loadExternalGigs();
    });
  };

  window.lockInVenue = function (showcaseId) {
    window.GfShowcase.lockIn(showcaseId, _scLoaded[showcaseId] || {}, () => {
      if (typeof loadExternalGigs === 'function') loadExternalGigs();
    });
  };

  window.copyShowcaseLink = function (url, btn) {
    return window.GfShowcase.copyLink(url, btn);
  };

  // Body HTML for the ext-gig detail view. Matches gig-modal.js
  // renderGigModal exactly (rows + slot card visual chrome) minus the
  // pay pill and Cancel/Countersign actions. Same helper is duplicated
  // on artist-profile.html for the public visitor view — kept in sync
  // by hand since the two pages don't share a module.
  function _renderExtGigBody(g) {
    const dateStr = _fmtDateLong(g.date);
    const start12 = _fmtTime12(g.start_time || '');
    const end12   = _fmtTime12(g.end_time   || '');
    const timeStr = (start12 && end12) ? `${start12} – ${end12}` : (start12 || '');
    const loc = [g.venue_city, g.venue_state].filter(Boolean).join(', ');
    const lineup = Array.isArray(g.lineup) ? g.lineup : [];
    const styles = Array.isArray(g.styles) ? g.styles : [];
    const formats = lineup.join(', ');
    const stylesStr = styles.join(', ');

    // Row grid — matches gig-modal.js:108 exactly (grid template, gap,
    // font-size 0.95rem, line-height 1.6, mb 16px).
    let html = `<div style="display:grid;grid-template-columns:auto 1fr;gap:8px 16px;font-size:0.95rem;line-height:1.6;margin-bottom:16px;">`;
    html += _gmRow('Date',    _esc(dateStr));
    if (timeStr)        html += _gmRow('Time',        _esc(timeStr));
    html += _gmRow('Venue',   _esc(g.venue_name || ''));
    if (g.venue_address || loc) {
      const addrHtml = [
        g.venue_address ? _esc(g.venue_address) + '<br>' : '',
        _esc(loc || ''),
      ].join('');
      html += _gmRow('Location', addrHtml);
    }
    if (g.artist_type)  html += _gmRow('Artist Type', _esc(g.artist_type));
    if (g.artist_type === 'Live Band' && formats)   html += _gmRow('Lineup', _esc(formats));
    if (g.artist_type === 'Live Band' && stylesStr) html += _gmRow('Styles', _esc(stylesStr));
    if (g.notes)        html += _gmRow('Notes',      _esc(g.notes).replace(/\n/g, '<br>'));
    html += `</div>`;

    // Slot card — matches gig-modal.js:1054 (padding, cyan bg for
    // "my slot", purple left border stripe, purple "Slot 1" label,
    // gray time, no pay pill, "✓ Your Slot" indicator, second-line
    // italic type summary).
    const slotTime = (start12 && end12) ? `${start12} – ${end12}` : (start12 || end12 || '—');
    const icon = _ICONS[g.artist_type] || '🎵';
    const summaryParts = [];
    if (g.artist_type) summaryParts.push(`${icon} ${g.artist_type}`);
    if (formats)   summaryParts.push(formats);
    if (stylesStr) summaryParts.push(stylesStr);
    const summary = summaryParts.join(' · ');

    html += `<div style="border-top:1px solid rgba(255,255,255,0.1); padding-top:12px; margin-top:4px;">
      <div style="padding:10px 12px 10px 10px; background:rgba(6,182,212,0.1); border:1px solid rgba(6,182,212,0.4); border-left:3px solid #a855f7; border-radius:6px; margin-bottom:6px;">
        <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
          <span style="font-weight:700; color:#a855f7; font-size:0.85rem; letter-spacing:0.3px;">Slot 1</span>
          <span style="color:#cbd5e1; font-size:0.85rem;">${_esc(slotTime)}</span>
          <span style="flex:1;"></span>
          <span style="color:#06b6d4; font-weight:600; font-size:0.8rem;">✓ Your Slot</span>
        </div>
        ${summary ? `<div style="margin-top:5px; color:var(--text-muted); font-size:0.78rem; line-height:1.4; font-style:italic;">${_esc(summary)}</div>` : ''}
      </div>
    </div>`;
    // View/Add Event Flyer moved into the modal FOOTER (extGigViewFlyerBtn)
    // to match the regular gig-modal button-row convention.
    return html;
  }

  // Lightbox overlay for the flyer image. Dark backdrop with image
  // centered + a Delete Flyer / Close button row underneath. Backdrop
  // click still dismisses; the inner container swallows the click so
  // interacting with the image or buttons doesn't collapse the modal.
  window.showExtFlyerModal = function (src) {
    let ov = document.getElementById('extGigFlyerLightbox');
    if (!ov) {
      ov = document.createElement('div');
      ov.id = 'extGigFlyerLightbox';
      ov.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.9);z-index:100010;display:flex;flex-direction:column;align-items:center;justify-content:center;padding:24px;gap:16px;';
      ov.innerHTML = `
        <img id="extGigFlyerLightboxImg" style="max-width:100%;max-height:calc(100vh - 120px);border-radius:8px;box-shadow:0 20px 60px rgba(0,0,0,0.5);object-fit:contain;">
        <div id="extGigFlyerLightboxActions" style="display:flex;gap:10px;">
          <button id="extGigFlyerDeleteBtn" style="padding:10px 20px;background:transparent;border:1px solid rgba(239,68,68,0.4);border-radius:6px;color:#fca5a5;cursor:pointer;font-weight:500;font-size:0.9rem;">Delete Flyer</button>
          <button id="extGigFlyerCloseBtn" style="padding:10px 20px;background:transparent;border:1px solid var(--border);border-radius:6px;color:var(--text);cursor:pointer;font-weight:500;font-size:0.9rem;">Close</button>
        </div>
      `;
      // Backdrop click closes; clicks inside the image + buttons don't.
      ov.addEventListener('click', (e) => { if (e.target === ov) ov.style.display = 'none'; });
      ov.querySelector('#extGigFlyerCloseBtn').addEventListener('click', () => { ov.style.display = 'none'; });
      ov.querySelector('#extGigFlyerDeleteBtn').addEventListener('click', () => {
        if (!_viewingGig || !_artistId) return;
        const gid = _viewingGig.id;
        // Hide the lightbox BEFORE opening the confirm — gf-modals uses
        // z-index:10000 and our lightbox uses 100010, so leaving the
        // lightbox on-screen buries the confirm behind it (user reported
        // "took a minute" because the confirm was rendering unreachable
        // underneath). Confirm is a short-lived choice; either way the
        // lightbox was about to go away.
        ov.style.display = 'none';
        _confirmDeleteFlyer(async () => {
          try {
            const r = await fetch(`/api/artists/${_artistId}/external-gigs/${gid}/flyer`, {
              method: 'DELETE', credentials: 'include',
            });
            if (!r.ok) throw new Error(`HTTP ${r.status}`);
            await loadExternalGigs();
            // Refresh the view modal with the updated row so the flyer
            // footer button switches back to "Add Event Flyer".
            const fresh = (_extGigs || []).find(x => x.id === gid);
            if (fresh) window.openViewExternalGigModal(fresh);
          } catch (e) {
            alert('Delete failed: ' + (e.message || 'unknown error'));
          }
        });
      });
      document.body.appendChild(ov);
    }
    document.getElementById('extGigFlyerLightboxImg').src = src;
    ov.style.display = 'flex';
  };

  // Branded delete-flyer confirmation — same shape as _confirmDelete
  // for the gig itself, but tone/wording scoped to the flyer only.
  function _confirmDeleteFlyer(doDelete) {
    if (typeof window.showStyledModal !== 'function') {
      if (confirm('Delete this flyer? This cannot be undone.')) doDelete();
      return;
    }
    window.showStyledModal(
      'Delete This Flyer?',
      '<p style="margin:0 0 12px;color:var(--text-gray,#94a3b8);font-size:0.9rem;line-height:1.5;">' +
        'Remove the flyer from this gig? The gig itself stays — you can upload a new flyer later.' +
      '</p>' +
      '<p style="margin:0;color:var(--text-gray,#94a3b8);font-size:0.82rem;line-height:1.5;">' +
        '<strong style="color:#fca5a5;">This cannot be undone.</strong>' +
      '</p>',
      [
        { text: 'Keep it', style: 'ghost' },
        { text: '🗑 Delete Flyer', style: 'danger', onClick: function () { doDelete(); } },
      ],
      { size: 'sm', tone: 'error' }
    );
  }

  // gig-modal.js row style — bold label + value, both text-primary color.
  function _gmRow(label, valueHtml) {
    return `<div style="font-weight:600;color:var(--text-primary);">${label}:</div>
            <div style="color:var(--text-primary);">${valueHtml}</div>`;
  }

  window.closeExtGigViewModal = function () {
    const m = document.getElementById('extGigViewModal');
    if (m) m.classList.add('hidden');
    _viewingGig = null;
  };

  window.editExternalGigFromView = function () {
    if (!_viewingGig) return;
    const g = _viewingGig;
    closeExtGigViewModal();
    openEditExternalGigModal(g);
  };

  window.deleteExternalGigFromView = async function () {
    if (!_viewingGig) return;
    const gid = _viewingGig.id;
    _confirmDelete(gid, async () => {
      try {
        const r = await fetch(`/api/artists/${_artistId}/external-gigs/${gid}`, {
          method: 'DELETE', credentials: 'include',
        });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        await loadExternalGigs();
        closeExtGigViewModal();
      } catch (e) {
        alert('Delete failed: ' + (e.message || 'unknown error'));
      }
    });
  };

  function _row(label, valueHtml) {
    return `<div style="font-weight:600;color:var(--text);">${label}:</div>
            <div style="color:var(--text);">${valueHtml}</div>`;
  }
  function _fmtDateLong(iso) {
    if (!iso) return '';
    const m = String(iso).match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (!m) return iso;
    const d = new Date(+m[1], +m[2] - 1, +m[3]);
    return d.toLocaleDateString('en-US', { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' });
  }

  // ── MODAL CHROME (one-shot init on first open) ──────────────────────
  function _initChrome() {
    if (_initedChrome) return;
    _initedChrome = true;

    // Populate US state dropdown. `US_STATES` is declared with `const` at
    // the top level of us-states.js, so it's a lexical script global —
    // NOT a property of `window`. Access it via `typeof` guard, not
    // `window.US_STATES` (silent miss). This was the "state pulldown empty"
    // bug through v2–v5 of this file.
    const stateSel = document.getElementById('extGigVenueState');
    if (stateSel && typeof US_STATES !== 'undefined') {
      // 2026-08-07: display 2-letter code (e.g. "CA") not the full
      // state name. Matches venue-edit.html + artist-edit.html which
      // are the closest analog forms and use abbreviations.
      stateSel.innerHTML = '<option value="">State</option>' +
        US_STATES.map(s => `<option value="${s.code}">${s.code}</option>`).join('');
    }

    // City autocomplete → auto-fills state on match.
    //
    // validate:false (2026-10-06). The blocking validator installs a
    // capture-phase document click handler that swallows every click outside
    // the city field and refocuses it until the city matches us_cities.py.
    // That list has real gaps — Hermosa Beach, Manhattan Beach, El Segundo and
    // Culver City are all absent — so an artist logging a gig in one of them
    // could not reach the Notes field, or any other, and nothing on screen
    // explained why.
    //
    // It is the wrong gate for this form regardless of the list. An external
    // gig is the artist's private record of a show that did not happen through
    // GigsFill; the city is display-only and feeds no search, matching or
    // radius query. The autocomplete still helps and still auto-fills state —
    // it just no longer holds the form hostage.
    if (window.initCityAutocomplete) {
      window.initCityAutocomplete({
        inputId: 'extGigVenueCity', stateId: 'extGigVenueState', validate: false
      });
    }

    // Dark date picker on the date fields. The native <input type="date">
    // popup is white in Chrome and cannot be themed, which is why every
    // other date on this site goes through GfDatePicker.
    if (window.GfDatePicker) {
      const dateEl = document.getElementById('extGigDate');
      if (dateEl && !dateEl._gfDatePicker) {
        _datePicker = new window.GfDatePicker(dateEl);
        dateEl._gfDatePicker = _datePicker;
      }
      const dlEl = document.getElementById('extGigShowcaseDeadline');
      if (dlEl && !dlEl._gfDatePicker) {
        _deadlinePicker = new window.GfDatePicker(dlEl);
        dlEl._gfDatePicker = _deadlinePicker;
      }
    }

    // Populate Styles pills (shared list with venue create-gig modal)
    const stylesTags = document.getElementById('extGigStylesTags');
    if (stylesTags && !stylesTags.dataset.populated) {
      stylesTags.innerHTML = STYLE_OPTIONS.map(s =>
        `<button type="button" class="ext-tag" data-active="false" data-style="${s}">${s}</button>`
      ).join('');
      stylesTags.dataset.populated = '1';
    }

    // Wire tag-pill toggles
    _wireTagRow('extGigArtistTypeRow', 'type', /* singleSelect */ true);
    _wireTagRow('extGigLineupTags',    'lineup', false);
    _wireTagRow('extGigStylesTags',    'style',  false);

    // Venue name autocomplete against GigsFill venues
    _wireVenueAutocomplete();

    // Flyer drag/drop + file-picker + Replace + Remove wiring. Kept
    // one-shot in _initChrome so the listeners survive across modal
    // open/close cycles. State is reset per-open in _resetForm().
    _wireFlyerUI();

    // PM auto-flip on end-time blur (mirrors venue create-gig modal)
    const endEl = document.getElementById('extGigEnd');
    if (endEl) endEl.addEventListener('blur', _maybeFlipEndToPM);
  }

  // ── FLYER UPLOAD UI ─────────────────────────────────────────────────
  function _wireFlyerUI() {
    const drop    = document.getElementById('extGigFlyerDrop');
    const input   = document.getElementById('extGigFlyerInput');
    const preview = document.getElementById('extGigFlyerPreview');
    const img     = document.getElementById('extGigFlyerImg');
    const replace = document.getElementById('extGigFlyerReplaceBtn');
    const remove  = document.getElementById('extGigFlyerRemoveBtn');
    if (!drop || !input) return;

    drop.addEventListener('click', () => input.click());
    replace.addEventListener('click', () => input.click());
    remove.addEventListener('click', () => {
      // If the gig has a persisted flyer, mark for server-side deletion
      // when Save fires. If it's just a client-side staged File, drop
      // the staged file. Either way, hide the preview.
      if (_flyerCurrentUrl) _flyerRemovePending = true;
      _flyerPending = null;
      _flyerCurrentUrl = null;
      _showFlyerPreview(null);
    });

    input.addEventListener('change', (e) => {
      const f = e.target.files && e.target.files[0];
      _stageFlyer(f);
    });

    // Drag/drop styling + handling on the drop zone.
    ['dragenter', 'dragover'].forEach(evt => {
      drop.addEventListener(evt, (e) => {
        e.preventDefault();
        drop.style.background = 'rgba(168,85,247,0.15)';
        drop.style.borderColor = 'rgba(168,85,247,0.7)';
      });
    });
    ['dragleave', 'drop'].forEach(evt => {
      drop.addEventListener(evt, (e) => {
        e.preventDefault();
        drop.style.background = 'rgba(168,85,247,0.05)';
        drop.style.borderColor = 'rgba(168,85,247,0.35)';
      });
    });
    drop.addEventListener('drop', (e) => {
      const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      _stageFlyer(f);
    });
  }

  function _stageFlyer(file) {
    if (!file) return;
    if (!/^image\/(jpeg|png)$/i.test(file.type)) {
      _status('Flyer must be a JPG or PNG.', '#ef4444');
      return;
    }
    if (file.size > 3 * 1024 * 1024) {
      _status('Flyer must be 3 MB or smaller.', '#ef4444');
      return;
    }
    _flyerPending = file;
    _flyerRemovePending = false;
    _status('');
    // Client-side thumbnail preview via FileReader so the user sees the
    // image before it's uploaded (upload doesn't fire until Save).
    const rd = new FileReader();
    rd.onload = () => _showFlyerPreview(rd.result);
    rd.readAsDataURL(file);
  }

  function _showFlyerPreview(src) {
    const drop = document.getElementById('extGigFlyerDrop');
    const preview = document.getElementById('extGigFlyerPreview');
    const img = document.getElementById('extGigFlyerImg');
    if (!drop || !preview || !img) return;
    if (src) {
      img.src = src;
      preview.style.display = '';
      drop.style.display = 'none';
    } else {
      img.src = '';
      preview.style.display = 'none';
      drop.style.display = '';
    }
  }

  // Toggle .ext-tag pills. If singleSelect, clicking one deselects the
  // others in the row (radio-style — used for Artist Type).
  function _wireTagRow(rowId, dataKey, singleSelect) {
    const row = document.getElementById(rowId);
    if (!row) return;
    row.addEventListener('click', (e) => {
      const btn = e.target.closest('.ext-tag');
      if (!btn) return;
      const wasActive = btn.getAttribute('data-active') === 'true';
      if (singleSelect) {
        row.querySelectorAll('.ext-tag').forEach(b => b.setAttribute('data-active', 'false'));
        btn.setAttribute('data-active', wasActive ? 'false' : 'true');
        // Artist Type: show/hide Lineup + Styles rows depending on Live Band state
        if (rowId === 'extGigArtistTypeRow') _syncLiveBandRows();
      } else {
        btn.setAttribute('data-active', wasActive ? 'false' : 'true');
      }
    });
  }

  function _syncLiveBandRows() {
    const activeType = _selectedTag('extGigArtistTypeRow', 'type');
    const isLive = activeType === 'Live Band';
    const lineupRow = document.getElementById('extGigLineupRow');
    const stylesRow = document.getElementById('extGigStylesRow');
    if (lineupRow) lineupRow.style.display = isLive ? '' : 'none';
    if (stylesRow) stylesRow.style.display = isLive ? '' : 'none';
    // When Live Band is deactivated, clear any lineup/style selections so
    // they don't silently persist into the payload for a Solo / DJ / etc gig.
    if (!isLive) {
      _clearTagRow('extGigLineupTags');
      _clearTagRow('extGigStylesTags');
    }
  }

  function _selectedTag(rowId, dataAttr) {
    const row = document.getElementById(rowId);
    if (!row) return null;
    const active = row.querySelector('.ext-tag[data-active="true"]');
    return active ? active.getAttribute('data-' + dataAttr) : null;
  }
  function _selectedTags(rowId, dataAttr) {
    const row = document.getElementById(rowId);
    if (!row) return [];
    return Array.from(row.querySelectorAll('.ext-tag[data-active="true"]'))
      .map(b => b.getAttribute('data-' + dataAttr));
  }
  function _clearTagRow(rowId) {
    const row = document.getElementById(rowId);
    if (!row) return;
    row.querySelectorAll('.ext-tag').forEach(b => b.setAttribute('data-active', 'false'));
  }
  function _setTagRow(rowId, dataAttr, values, singleSelect) {
    const row = document.getElementById(rowId);
    if (!row) return;
    const set = new Set(Array.isArray(values) ? values : (values ? [values] : []));
    row.querySelectorAll('.ext-tag').forEach(b => {
      const v = b.getAttribute('data-' + dataAttr);
      b.setAttribute('data-active', set.has(v) ? 'true' : 'false');
    });
    if (singleSelect && rowId === 'extGigArtistTypeRow') _syncLiveBandRows();
  }

  // ── VENUE NAME AUTOCOMPLETE ─────────────────────────────────────────
  //
  // 2026-11-19, the owner: *"i don't want anyone to see all venues no
  // matter what."* This used to fetch the ENTIRE venue list once and
  // match names in the browser -- the same exposure the Find Venues page
  // had, through a different door, and the reason closing that one alone
  // would not have been true.
  //
  // Now the server does the matching: `?q=` returns a capped set of
  // name matches and nothing else, so no page ever holds the catalog.
  // Cached per query rather than globally, since each one is small.
  const _venueQueryCache = new Map();

  async function _searchVenues(q) {
    const key = q.toLowerCase();
    if (_venueQueryCache.has(key)) return _venueQueryCache.get(key);
    let rows = [];
    try {
      const r = await fetch('/api/venues/public?q=' + encodeURIComponent(q),
                            { credentials: 'include' });
      if (r.ok) rows = await r.json();
    } catch (e) {
      rows = [];
    }
    _venueQueryCache.set(key, rows);
    return rows;
  }

  function _wireVenueAutocomplete() {
    const input = document.getElementById('extGigVenueName');
    const dd = document.getElementById('extGigVenueDropdown');
    if (!input || !dd) return;

    input.setAttribute('autocomplete', 'gf-no-autofill-' + Math.random().toString(36).slice(2, 6));

    let matches = [];
    let activeIdx = -1;

    const render = () => {
      if (!matches.length) { dd.style.display = 'none'; dd.innerHTML = ''; return; }
      // 2026-08-07: one-line format — bold cyan venue name followed by
      // muted "(City, ST)". Puts each match on its own single row so
      // multiple hits stack cleanly and scan quickly.
      dd.innerHTML = matches.map((v, i) => {
        const loc = [v.city, v.state].filter(Boolean).join(', ');
        return `<div data-idx="${i}" style="padding:8px 10px;cursor:pointer;font-size:0.85rem;${i === activeIdx ? 'background:rgba(168,85,247,0.18);' : ''}">
          <span style="color:var(--cyan);font-weight:700;">${_escape(v.venue_name || '')}</span>${loc ? ` <span style="color:var(--text-muted);font-size:0.78rem;">(${_escape(loc)})</span>` : ''}
        </div>`;
      }).join('');
      dd.style.display = 'block';
    };

    const pick = (v) => {
      input.value = v.venue_name || '';
      const addrEl = document.getElementById('extGigVenueAddress');
      const cityEl = document.getElementById('extGigVenueCity');
      const stateEl = document.getElementById('extGigVenueState');
      if (addrEl && v.address_line_1) addrEl.value = v.address_line_1;
      if (cityEl && v.city) cityEl.value = v.city;
      if (stateEl && v.state) {
        stateEl.value = v.state;
        // If the option isn't in the dropdown (shouldn't happen — v.state is
        // stored as a 2-letter code), fall back gracefully by injecting it.
        if (stateEl.value !== v.state) {
          const opt = document.createElement('option');
          opt.value = v.state; opt.textContent = v.state;
          stateEl.appendChild(opt);
          stateEl.value = v.state;
        }
      }
      matches = []; activeIdx = -1; render();
    };

    input.addEventListener('input', async () => {
      const q = input.value.trim().toLowerCase();
      if (q.length < 2) { matches = []; render(); return; }
      // The server matched already; this only trims to the dropdown size.
      matches = (await _searchVenues(q)).slice(0, 8);
      activeIdx = -1;
      render();
    });

    input.addEventListener('keydown', (e) => {
      if (!matches.length) return;
      if (e.key === 'ArrowDown') { e.preventDefault(); activeIdx = Math.min(activeIdx + 1, matches.length - 1); render(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); activeIdx = Math.max(activeIdx - 1, 0); render(); }
      else if (e.key === 'Enter' && activeIdx >= 0) { e.preventDefault(); pick(matches[activeIdx]); }
      else if (e.key === 'Escape') { matches = []; render(); }
    });

    dd.addEventListener('mousedown', (e) => {
      const row = e.target.closest('[data-idx]');
      if (!row) return;
      e.preventDefault();
      pick(matches[+row.getAttribute('data-idx')]);
    });

    document.addEventListener('mousedown', (e) => {
      if (!dd.contains(e.target) && e.target !== input) {
        matches = []; render();
      }
    });
  }

  // HTML escaping. TWO names because the file grew two call sites that
  // spell it differently -- _escape() here and _esc() in the view-modal
  // renderer, which was never defined. That is not a style nit: a bare
  // undefined identifier is a ReferenceError, and it fired on the first
  // line of _renderExtGigBody(), so clicking an external gig threw before
  // the modal was ever unhidden. A function declaration, not a const, so
  // it is hoisted above every caller in this IIFE.
  function _esc(s) {
    return String(s == null ? '' : s).replace(
      /[&<>"']/g,
      c => ({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;' }[c]));
  }
  function _escape(s) { return _esc(s); }

  // ── END-TIME FLIP PROMPT ────────────────────────────────────────────
  // Ported verbatim from venue.create-gigs.js:1279 — same "Did you mean..."
  // modal, same tone/dismissibility. When end < start we offer to flip end
  // by ±12h. eh<12 → PM typo path (add 12h). eh>=12 → overnight path
  // (subtract 12h — e.g. 9 PM → 12 PM entered means user meant 12 AM).
  function _fmt12(hhmm) {
    const [h, m] = hhmm.split(':').map(Number);
    const hr = h > 12 ? h - 12 : (h === 0 ? 12 : h);
    return `${hr}:${String(m).padStart(2, '0')} ${h >= 12 ? 'PM' : 'AM'}`;
  }
  function _addHours(hhmm, delta) {
    const [h, m] = hhmm.split(':').map(Number);
    let nh = (h + delta + 24) % 24;
    return `${String(nh).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
  }
  function _maybeFlipEndToPM() {
    const startEl = document.getElementById('extGigStart');
    const endEl = document.getElementById('extGigEnd');
    if (!startEl || !endEl || !startEl.value || !endEl.value) return;
    const s = startEl.value, e = endEl.value;
    const [sh, sm] = s.split(':').map(Number);
    const [eh, em] = e.split(':').map(Number);
    const startMins = sh * 60 + sm;
    const endMins = eh * 60 + em;
    if (endMins >= startMins) return;  // ok — end is after start
    if (endMins === startMins) return; // exact equal — handled elsewhere

    let suggested, hint;
    if (eh < 12) {
      // e.g. end=11:00 (AM), start=19:00 → suggest 23:00 (11 PM)
      suggested = _addHours(e, 12);
      hint = 'Looks like you meant PM — end time is before start.';
    } else {
      // e.g. end=12:00 (noon) after start=21:00 → suggest 00:00 (12 AM overnight)
      suggested = _addHours(e, -12);
      hint = 'Looks like an overnight gig — end time is before start.';
    }

    if (typeof window.showStyledModal !== 'function') {
      // Fallback: silent flip if the modal helper isn't loaded for some reason
      endEl.value = suggested;
      return;
    }
    window.showStyledModal(
      '🕐 Did you mean...',
      `<p style="text-align:center;color:#a78bfa;font-size:1.05rem;font-weight:600;">${_fmt12(s)} to ${_fmt12(suggested)}?</p>` +
      `<p style="text-align:center;color:var(--text-gray);font-size:0.85rem;margin-top:8px;">${hint}</p>`,
      [
        { text: 'No, keep it', style: 'ghost' },
        { text: 'Yes, fix it', style: 'primary',
          onClick: () => { endEl.value = suggested; } },
      ],
      { size: 'sm', tone: 'info', dismissible: false }
    );
  }

  // ── SHOWCASE ("Make This a Showcase Gig?") ──────────────────────────
  //
  // The artist has already typed the date, the venue and the town, which
  // is everything a showcase needs, so this costs one tick. Offered only
  // when ADDING: a showcase is created once, and ticking it again while
  // editing would make a second page for the same night.
  // Tracks whether the artist has typed in the message box. Once they
  // have, the generated default stops overwriting it -- re-deriving it
  // from a changed date would silently throw away what they wrote.
  let _showcaseMsgEdited = false;

  function _setShowcaseRowVisible(on) {
    const row = document.getElementById('extGigShowcaseRow');
    const box = document.getElementById('extGigMakeShowcase');
    if (box) box.checked = false;
    if (row) row.style.display = on ? '' : 'none';
    _showcaseMsgEdited = false;
    _applyShowcaseMode(false);
  }

  function _prettyDate(iso) {
    const p = String(iso || '').split('-');
    if (p.length !== 3) return '';
    const d = new Date(+p[0], +p[1] - 1, +p[2]);
    return isNaN(d) ? '' : d.toLocaleDateString(undefined,
      { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' });
  }

  function _time12(hhmm) {
    const m = String(hhmm || '').match(/^(\d{1,2}):(\d{2})/);
    if (!m) return '';
    let h = +m[1];
    const ap = h >= 12 ? 'PM' : 'AM';
    h = h % 12 || 12;
    return h + ':' + m[2] + ' ' + ap;
  }

  function _timeRange() {
    const a = _time12((document.getElementById('extGigStart') || {}).value);
    const b = _time12((document.getElementById('extGigEnd') || {}).value);
    return (a && b) ? `${a} \u2013 ${b}` : (a || '');
  }

  // "February 27" tells someone whether they are free; the TIME tells
  // them whether they can come after dinner, which is the question they
  // actually have. And a date to answer by, because without one the
  // answer is "later", which means never.
  function _defaultShowcaseMessage() {
    const when = _prettyDate(_datePicker ? _datePicker.getISO() : '');
    const times = _timeRange();
    const town = ((document.getElementById('extGigVenueCity') || {}).value || '').trim();
    const dlISO = _deadlinePicker ? _deadlinePicker.getISO() : '';
    const by = dlISO ? _prettyDate(dlISO).replace(/,\s*\d{4}$/, '') : '';

    return "Hey everyone \u2014 we want to play " +
      (when || "a night soon") + (times ? ", " + times : "") + ", " +
      (town
        ? "we're not sure where yet, but it will be somewhere in " + town + ". "
        : "venue to be confirmed. ") +
      "Can you make it?" +
      (by ? " Please respond by " + by + " so we can make this happen." : "");
  }

  function _refreshShowcaseMessage() {
    const box = document.getElementById('extGigShowcaseMessage');
    if (!box || _showcaseMsgEdited) return;
    box.value = _defaultShowcaseMessage();
  }

  // Ticking the box changes what the rest of the form MEANS: there is no
  // venue and no address yet, and the town is the thing being proposed.
  function _applyShowcaseMode(on) {
    const fields  = document.getElementById('extGigShowcaseFields');
    const venue   = document.getElementById('extGigVenueName');
    const address = document.getElementById('extGigVenueAddress');
    const city    = document.getElementById('extGigVenueCity');
    if (fields) fields.style.display = on ? '' : 'none';

    if (venue) {
      if (on) {
        if (!venue.dataset.preShowcase) venue.dataset.preShowcase = venue.value || '';
        venue.value = 'TBD';
        venue.readOnly = true;
        venue.style.opacity = '0.6';
      } else {
        venue.readOnly = false;
        venue.style.opacity = '';
        if (venue.dataset.preShowcase !== undefined) {
          venue.value = venue.dataset.preShowcase;
          delete venue.dataset.preShowcase;
        }
      }
    }
    if (address) {
      address.disabled = on;
      // Blacked out, not merely greyed: there IS no address, and a field
      // that looks fillable invites someone to invent one.
      address.style.background = on ? '#0b0d12' : '';
      address.style.opacity = on ? '0.45' : '';
      address.placeholder = on ? 'No venue yet \u2014 nothing to put here'
                               : 'Street address (optional if you add a city)';
      if (on) address.value = '';
    }
    if (city && on) {
      city.placeholder = 'Which town do you want to play?';
      city.focus();
    } else if (city) {
      city.placeholder = 'e.g. Nashville';
    }

    if (on) {
      _refreshShowcaseMessage();
      _refreshShowcaseListCount();
      // Two weeks before the gig, or a week out if the gig is sooner --
      // a default nobody has to think about, and still changeable.
      const dl = document.getElementById('extGigShowcaseDeadline');
      if (dl && !dl.value && _deadlinePicker) {
        const iso = _datePicker ? _datePicker.getISO() : '';
        const p = String(iso || '').split('-');
        if (p.length === 3) {
          const gig = new Date(+p[0], +p[1] - 1, +p[2]);
          const soon = new Date(); soon.setDate(soon.getDate() + 7);
          const two = new Date(gig); two.setDate(two.getDate() - 14);
          const pick = (two > soon) ? two : (soon < gig ? soon : gig);
          const pad = n => String(n).padStart(2, '0');
          _deadlinePicker.setISO(
            `${pick.getFullYear()}-${pad(pick.getMonth() + 1)}-${pad(pick.getDate())}`);
        }
      }
    }
  }

  // The artist's saved list, so they can send to everyone, to a chosen
  // few, or to nobody. Fetched once per modal open.
  async function _refreshShowcaseListCount() {
    const lbl = document.getElementById('extGigScAllLabel');
    // Rendered now as well as after, so clicking "Choose Who" while this
    // is in flight shows "Loading your list" rather than the flat lie
    // "Your list is empty" -- which is exactly what the owner hit, with
    // two people saved.
    _scLoading = true;
    _renderScPicker();
    try {
      // Ask for the whole list, up to the server's own cap. Without a
      // limit this got one PAGE (50) and silently called it the list.
      const r = await fetch('/api/artist/contacts?limit=500',
                            { credentials: 'include' });
      const d = await r.json();
      _scContacts = (d.contacts || []).filter(
        c => !c.unsubscribed_at && !c.bounced);
      _scMailable = typeof d.mailable === 'number' ? d.mailable : _scContacts.length;
      _scTruncated = _scMailable > _scContacts.length;
      _scChosen = new Set(_scContacts.map(c => c.id));
      // Everyone arrives ticked, which is what makes unticking the gesture.
      if (lbl) {
        lbl.textContent = _scMailable
          ? 'Everyone below is ticked \u2014 untick anyone you do not want '
            + 'to ask.'
          : 'Nobody saved yet. Paste addresses into Add New People below.';
      }
    } catch (e) {
      _scContacts = []; _scMailable = 0; _scTruncated = false;
      if (lbl) lbl.textContent = 'Could not load your list \u2014 you can '
        + 'still paste addresses below.';
    }
    _scLoading = false;
    _renderScPicker();
  }

  function _renderScPicker() {
    const list = document.getElementById('extGigScList');
    if (!list) return;
    const q = ((document.getElementById('extGigScSearch') || {}).value || '')
      .trim().toLowerCase();
    const esc = window.esc || (x => String(x == null ? '' : x));
    const shown = _scContacts.filter(c => !q ||
      (c.email || '').toLowerCase().includes(q) ||
      (c.name || '').toLowerCase().includes(q));

    list.innerHTML = shown.length
      ? shown.map(c =>
          '<label><input type="checkbox" data-cid="' + c.id + '"' +
          (_scChosen.has(c.id) ? ' checked' : '') + '>' +
          '<span style="flex:1 1 auto;min-width:0;overflow:hidden;' +
          'text-overflow:ellipsis;white-space:nowrap;">' +
          esc(c.name || c.email) + '</span>' +
          (c.name ? '<span class="sc-mail">' + esc(c.email) + '</span>' : '') +
          '</label>').join('')
      : '<div style="color:var(--text-gray);font-size:0.76rem;padding:6px;">' +
        (_scLoading ? 'Loading your list\u2026'
         : _scContacts.length ? 'Nobody matches that.'
         : 'Nobody saved yet \u2014 paste addresses into Add New People ' +
           'below. They are saved to your list and emailed this time.') +
        '</div>';

    _setScCount();
  }

  // One place writes this label. The truncation note has to appear
  // wherever the count does, or ticking boxes in a capped list looks
  // complete when it is not.
  function _setScCount() {
    const count = document.getElementById('extGigScCount');
    if (!count) return;
    count.textContent = _scChosen.size + ' Selected' +
      (_scTruncated
        ? ' \u2014 showing the first ' + _scContacts.length + ' of '
          + _scMailable + '. Leave them all ticked to reach everyone; '
          + 'unticking anyone limits the send to these '
          + _scContacts.length + '.'
        : '');
  }

  /* Derived from the ticks now that the radios are gone (2026-11-21).
   *
   *   nothing ticked            -> 'none', nobody is emailed
   *   everything ticked, and
   *     the list was TRUNCATED  -> 'all', send no ids and let the server
   *                                reach everyone mailable
   *   anything else             -> 'some', send the ticked ids
   *
   * That middle case is the one the old "Everyone On My List" radio was
   * really for. The client fetches at most 500 contacts, so an artist with
   * 600 who has changed nothing must NOT be turned into 500 explicit ids --
   * it would drop a hundred people with no sign. When they HAVE unticked
   * somebody in a truncated list we have no choice but to send ids, and
   * `_setScCount` already says it covers the first N of M.
   */
  function _scMode() {
    if (!_scChosen.size) return 'none';
    if (_scTruncated && _scChosen.size === _scContacts.length) return 'all';
    return 'some';
  }

  function _applyScMode() {
    // The picker is always on screen; this stays as the one place that
    // re-renders it, so the callers that used to switch modes still work.
    _renderScPicker();
  }

  async function _createShowcaseFor(payload) {
    // _artistName, not the DOM: the label falls back to the literal
    // "This artist" when the name has not loaded, and "This artist in
    // Ventura" is not a title to send to anybody. The same string can
    // reach _artistName itself, hence the second guard.
    let who = (_artistName || '').trim();
    if (who === 'This artist' || who === '—') who = '';
    // A showcase has no venue, so the TOWN is the title: "Cannons in
    // Ventura" is what a fan recognizes in a text message.
    const town = (payload.venue_city || '').trim();
    const title = who ? (town ? `${who} in ${town}` : who) : town;
    const r = await fetch('/api/showcases', {
      method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        city: payload.venue_city || payload.venue_name,
        state: payload.venue_state || '',
        target_date: payload.date,
        rsvp_deadline: _deadlinePicker ? (_deadlinePicker.getISO() || null) : null,
        start_time: (document.getElementById('extGigStart') || {}).value || null,
        end_time: (document.getElementById('extGigEnd') || {}).value || null,
        external_gig_id: payload.__gig_id || null,
        /* Belt and braces beside `external_gig_id`: the server takes the
           artist from the GIG row, which is authoritative, and falls back
           to this when a showcase is announced before it has a date. What
           it must never do again is guess -- a showcase under one artist
           with its calendar row under another breaks the
           `s.artist_id = e.artist_id` join both public endpoints use, and
           the gig then renders on the wrong artist's public page as a
           booking at a venue called "TBD". */
        artist_id: _artistId || null,
        // No venue_name. "TBD" is a placeholder in the artist's own
        // calendar row, not a venue, and on the public page it reads as a
        // mistake rather than as "we are still finding a room".
        title: title.slice(0, 140),
        pitch: (document.getElementById('extGigShowcaseMessage') || {}).value
               || payload.notes || '',
      }),
    });
    if (!r.ok) {
      const e = await r.json().catch(() => ({}));
      throw new Error(e.detail || 'Could not create the showcase');
    }
    return r.json();
  }

  // Pasted addresses are stored BEFORE the send, so the list survives
  // even if the send is declined or fails.
  async function _importShowcaseEmails() {
    const box = document.getElementById('extGigShowcaseEmails');
    const blob = box ? (box.value || '').trim() : '';
    if (!blob) return { added: 0 };
    const r = await fetch('/api/artist/contacts', {
      method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ contacts: blob }),
    });
    if (!r.ok) {
      const e = await r.json().catch(() => ({}));
      throw new Error(e.detail || 'Could not save those contacts');
    }
    return r.json();
  }

  // The send is one deliberate click, not a side effect of Save. A
  // mis-tick must not put 200 emails in the world.
  function _showShowcaseLink(sc, imported) {
    const url = sc.share_url || (location.origin + '/s/' + sc.slug);
    const esc = window.esc || (x => String(x == null ? '' : x));
    const message = (document.getElementById('extGigShowcaseMessage') || {}).value || '';

    // Who the artist chose, decided before the modal closed.
    //
    // Addresses typed into "Add New People" count as chosen. They were
    // saved to the list a moment ago by _importShowcaseEmails, and they
    // are not in _scChosen because they did not exist when the picker
    // was drawn -- so "Choose Who" plus a pasted address used to save
    // that person and then leave them out of the send, which is the
    // opposite of what typing them in means.
    const mode = _scMode();
    const pasted = (imported && Array.isArray(imported.ids)) ? imported.ids : [];
    const chosen = (mode === 'some')
      ? [...new Set([..._scChosen, ...pasted])]
      : null;

    fetch(`/api/showcases/${sc.id}/blast-preview`, { credentials: 'include' })
      .then(r => r.json()).catch(() => ({ recipients: 0 }))
      .then(pre => {
        const n = (mode === 'none') ? 0
                : (mode === 'some') ? (chosen || []).length
                : (pre.recipients || 0);
        const buttons = [];
        if (n > 0 && !pre.blocked) {
          buttons.push({ text: `Send to ${n}`, style: 'primary', onClick: async () => {
            if (window.closeAllModals) window.closeAllModals();
            try {
              const out = await window.apiPostSafe(`/api/showcases/${sc.id}/blast`,
                                                   chosen ? { message, contact_ids: chosen }
                                                          : { message });
              window.showSuccessModal('Sent',
                `Went to ${out.sent} of ${out.recipients}` +
                (out.failed ? ` \u2014 ${out.failed} didn't go through.` : '.'));
            } catch (e) {
              window.showErrorModal('Not Sent', e.message);
            }
          } });
        }
        // Copying a link and having the dialog vanish is the opposite of
      // what you want -- you still have to send it. gf-modals treats a
      // `false` return as "stay open" (gf-modals.js:177).
      buttons.push({ text: 'Copy Link', style: n > 0 ? 'ghost' : 'primary',
        onClick: () => {
          const btn = [...document.querySelectorAll('button')]
            .find(b => b.textContent.trim() === 'Copy Link');
          const done = () => {
            if (!btn) return;
            btn.textContent = 'Copied \u2713';
            setTimeout(() => { btn.textContent = 'Copy Link'; }, 2200);
          };
          try {
            navigator.clipboard.writeText(url).then(done, () => prompt('Copy this link:', url));
          } catch (_) { prompt('Copy this link:', url); }
          return false;
        } });
        buttons.push({ text: 'Later', style: 'ghost' });

        window.showStyledModal(
          'Your Showcase Page Is Live',
          (imported && imported.added
            ? '<p style="margin:0 0 10px;color:#34d399;font-size:0.85rem;">' +
              imported.added + ' contact' + (imported.added === 1 ? '' : 's') +
              ' added to your list.</p>'
            : '') +
          '<p style="margin:0 0 12px;">They tap yes, no or maybe &mdash; no ' +
          'account, nothing to pay &mdash; and the headcount lands on your ' +
          'Showcases page.</p>' +
          '<div style="display:flex;gap:8px;align-items:center;background:rgba(0,0,0,0.25);' +
          'border:1px solid rgba(255,255,255,0.12);border-radius:8px;padding:9px 11px;' +
          'margin-bottom:12px;">' +
          '<code style="flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;' +
          'white-space:nowrap;color:#a78bfa;font-size:0.84rem;">' + esc(url) + '</code></div>' +
          (pre.blocked
            ? '<p style="margin:0;color:#fbbf24;font-size:0.82rem;">' + esc(pre.blocked) + '</p>'
            : n > 0
              ? '<p style="margin:0;color:var(--text-gray);font-size:0.82rem;">' +
                'Nothing has been emailed yet. <strong>Send to ' + n + '</strong> ' +
                'does it now; you can also do it later from Showcases.</p>'
              : mode === 'none'
                ? '<p style="margin:0;color:var(--text-gray);font-size:0.82rem;">' +
                  'You chose not to email anyone. Share the link yourself, or ' +
                  'send to your list later from Showcases.</p>'
                : '<p style="margin:0;color:var(--text-gray);font-size:0.82rem;">' +
                  'Nobody to email yet \u2014 send the link around, or add ' +
                  'contacts on the Showcases page.</p>'),
          buttons,
          { size: 'sm' }
        );
      });
  }

  function _bindShowcaseInputs() {
    const box = document.getElementById('extGigMakeShowcase');
    if (box && !box.dataset.bound) {
      box.dataset.bound = '1';
      box.addEventListener('change', () => _applyShowcaseMode(box.checked));
    }
    const msg = document.getElementById('extGigShowcaseMessage');
    if (msg && !msg.dataset.bound) {
      msg.dataset.bound = '1';
      msg.addEventListener('input', () => { _showcaseMsgEdited = true; });
    }
    // Every field the default message is built from re-derives it, until
    // the artist types their own words.
    ['extGigVenueCity', 'extGigStart', 'extGigEnd',
     'extGigShowcaseDeadline', 'extGigDate'].forEach(id => {
      const el = document.getElementById(id);
      if (!el || el.dataset.scBound) return;
      el.dataset.scBound = '1';
      ['input', 'change'].forEach(ev => el.addEventListener(ev, () => {
        if ((document.getElementById('extGigMakeShowcase') || {}).checked) {
          _refreshShowcaseMessage();
        }
      }));
    });

    // The radios are gone (2026-11-21); the ticks are the control. Left as
    // a no-op loop rather than deleted so a stale cached page that still has
    // them cannot throw -- it simply finds none.
    document.querySelectorAll('input[name="extGigScWho"]').forEach(r => {
      if (r.dataset.bound) return;
      r.dataset.bound = '1';
      r.addEventListener('change', _applyScMode);
    });

    const search = document.getElementById('extGigScSearch');
    if (search && !search.dataset.bound) {
      search.dataset.bound = '1';
      search.addEventListener('input', _renderScPicker);
    }

    const list = document.getElementById('extGigScList');
    if (list && !list.dataset.bound) {
      list.dataset.bound = '1';
      // Delegated: the rows are rebuilt on every search keystroke.
      list.addEventListener('change', e => {
        const cid = e.target && e.target.dataset ? e.target.dataset.cid : null;
        if (!cid) return;
        if (e.target.checked) _scChosen.add(+cid); else _scChosen.delete(+cid);
        _setScCount();
      });
    }

    const selAll = document.getElementById('extGigScAll');
    if (selAll && !selAll.dataset.bound) {
      selAll.dataset.bound = '1';
      selAll.addEventListener('click', e => {
        e.preventDefault();
        _scContacts.forEach(c => _scChosen.add(c.id));
        _renderScPicker();
      });
    }
    const selNone = document.getElementById('extGigScNone');
    if (selNone && !selNone.dataset.bound) {
      selNone.dataset.bound = '1';
      selNone.addEventListener('click', e => {
        e.preventDefault();
        _scChosen.clear();
        _renderScPicker();
      });
    }
  }

  // ── MODAL OPEN/CLOSE ────────────────────────────────────────────────
  window.openAddExternalGigModal = function (dateStr) {
    _initChrome();
    _editingId = null;
    _resetForm();
    if (dateStr && _datePicker) _datePicker.setISO(dateStr);
    // Pre-fill Artist Type / Lineup / Styles from the artist's saved
    // profile so a rock band doesn't have to re-tag every gig. User can
    // override for one-off gigs.
    if (_artistDefaults) {
      _setTagRow('extGigArtistTypeRow', 'type',   _artistDefaults.artist_type || null, true);
      _setTagRow('extGigLineupTags',    'lineup', _artistDefaults.lineup || []);
      _setTagRow('extGigStylesTags',    'style',  _artistDefaults.styles || []);
    }
    _setModalTitle('ADD GIG NOT BOOKED WITH GIGSFILL');
    _setSaveLabel('Add Gig');
    _showDeleteBtn(false);
    _bindShowcaseInputs();
    _setShowcaseRowVisible(true);
    ['extGigShowcaseDeadline', 'extGigShowcaseEmails'].forEach(id => {
      const el = document.getElementById(id);
      if (el) el.value = '';
    });
    _open();
  };

  window.openEditExternalGigModal = function (g) {
    _initChrome();
    _editingId = g.id;
    _resetForm();
    _setShowcaseRowVisible(false);
    document.getElementById('extGigVenueName').value    = g.venue_name    || '';
    document.getElementById('extGigVenueCity').value    = g.venue_city    || '';
    document.getElementById('extGigVenueState').value   = g.venue_state   || '';
    document.getElementById('extGigVenueAddress').value = g.venue_address || '';
    if (_datePicker) _datePicker.setISO(g.date || '');
    document.getElementById('extGigStart').value        = (g.start_time || '').slice(0, 5);
    document.getElementById('extGigEnd').value          = (g.end_time   || '').slice(0, 5);
    document.getElementById('extGigNotes').value        = g.notes         || '';
    _setTagRow('extGigArtistTypeRow', 'type',   g.artist_type || null, true);
    _setTagRow('extGigLineupTags',    'lineup', g.lineup || []);
    _setTagRow('extGigStylesTags',    'style',  g.styles || []);
    // Restore flyer state: if this gig has a saved flyer, show it in the
    // preview panel (cache-bust with uploaded_at so a replace-then-edit
    // cycle doesn't show a stale image).
    if (g.flyer_url) {
      const bust = g.flyer_uploaded_at ? `?t=${encodeURIComponent(g.flyer_uploaded_at)}` : '';
      _flyerCurrentUrl = g.flyer_url + bust;
      _showFlyerPreview(_flyerCurrentUrl);
    }
    _setModalTitle('EDIT GIG NOT BOOKED WITH GIGSFILL');
    // Match the venue Create Gig modal's edit-mode convention: primary
    // button reads "Save Changes" when editing an existing row.
    _setSaveLabel('Save Changes');
    _showDeleteBtn(true);
    _open();
  };

  function _setSaveLabel(text) {
    const b = document.getElementById('extGigSaveBtn');
    if (b) b.textContent = text;
  }

  window.closeExtGigModal = function () {
    const m = document.getElementById('extGigModal');
    if (m) m.classList.add('hidden');
    const dd = document.getElementById('extGigVenueDropdown');
    if (dd) { dd.style.display = 'none'; dd.innerHTML = ''; }
    if (_datePicker) _datePicker.close();
  };

  function _open() {
    document.getElementById('extGigArtistName').textContent = _artistName || 'This artist';
    document.getElementById('extGigStatus').textContent = '';
    document.getElementById('extGigModal').classList.remove('hidden');
    setTimeout(() => document.getElementById('extGigVenueName').focus(), 60);
  }

  function _resetForm() {
    ['extGigVenueName','extGigVenueCity','extGigVenueAddress','extGigNotes'].forEach(id => {
      const el = document.getElementById(id);
      if (el) el.value = '';
    });
    const st = document.getElementById('extGigVenueState');
    if (st) st.value = '';
    if (_datePicker) _datePicker.setISO('');
    const s = document.getElementById('extGigStart');
    const e = document.getElementById('extGigEnd');
    if (s) s.value = '19:00';
    if (e) e.value = '22:00';
    _clearTagRow('extGigArtistTypeRow');
    _clearTagRow('extGigLineupTags');
    _clearTagRow('extGigStylesTags');
    _syncLiveBandRows();
    // Flyer state — reset staging + preview. Public-visibility checkbox
    // defaults ON per the "yes, checked" ask.
    _flyerPending = null;
    _flyerRemovePending = false;
    _flyerCurrentUrl = null;
    _showFlyerPreview(null);
    const input = document.getElementById('extGigFlyerInput');
    if (input) input.value = '';
  }

  function _setModalTitle(t) {
    const el = document.getElementById('extGigModalTitle');
    if (el) el.textContent = t;
  }
  function _showDeleteBtn(show) {
    const b = document.getElementById('extGigDeleteBtn');
    if (b) b.style.display = show ? '' : 'none';
  }

  function _status(msg, color) {
    const el = document.getElementById('extGigStatus');
    if (el) { el.textContent = msg; el.style.color = color || 'var(--text-gray)'; }
  }

  // ── SAVE / DELETE ───────────────────────────────────────────────────
  window.saveExternalGig = async function () {
    if (!_artistId) return;
    const dateISO = _datePicker ? _datePicker.getISO() : (document.getElementById('extGigDate').value || '');
    const payload = {
      venue_name:    document.getElementById('extGigVenueName').value.trim(),
      venue_city:    document.getElementById('extGigVenueCity').value.trim(),
      venue_state:   document.getElementById('extGigVenueState').value.trim().toUpperCase(),
      venue_address: document.getElementById('extGigVenueAddress').value.trim(),
      date:          dateISO,
      start_time:    document.getElementById('extGigStart').value,
      end_time:      document.getElementById('extGigEnd').value,
      notes:         document.getElementById('extGigNotes').value.trim(),
      artist_type:   _selectedTag('extGigArtistTypeRow', 'type'),
      lineup:        _selectedTags('extGigLineupTags', 'lineup'),
      styles:        _selectedTags('extGigStylesTags', 'style'),
    };
    if (!payload.venue_name)    return _status('Venue name is required.', '#ef4444');
    // Matches the server: a location, not a street address specifically.
    // "Hermosa Beach, CA" is enough to know where a gig was, and the calendar
    // and list views only ever show city + state.
    if (!payload.venue_address && !payload.venue_city) {
      return _status('Add an address or a city so you know where this gig was.', '#ef4444');
    }
    if (!payload.date)          return _status('Date is required.', '#ef4444');
    const btn = document.getElementById('extGigSaveBtn');
    if (btn) { btn.disabled = true; btn.textContent = 'Saving…'; }
    try {
      const url = _editingId
        ? `/api/artists/${_artistId}/external-gigs/${_editingId}`
        : `/api/artists/${_artistId}/external-gigs`;
      const method = _editingId ? 'PUT' : 'POST';
      const r = await fetch(url, {
        method, credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!r.ok) {
        const err = await r.json().catch(() => ({}));
        throw new Error(err.detail || `HTTP ${r.status}`);
      }
      // Determine the row id so flyer upload/delete can target it.
      // POST returns {id}; PUT returns {id: _editingId}.
      const saveResp = await r.json().catch(() => ({}));
      const gigId = _editingId || saveResp.id;

      // Flyer side-effects — fire only after the main save committed
      // successfully. Order matters: delete first, then upload, so a
      // "replace" (remove then pick a new file, then save) does both.
      if (_flyerRemovePending && gigId) {
        if (btn) btn.textContent = 'Removing flyer…';
        await fetch(`/api/artists/${_artistId}/external-gigs/${gigId}/flyer`, {
          method: 'DELETE', credentials: 'include',
        }).catch(() => {});
      }
      if (_flyerPending && gigId) {
        if (btn) btn.textContent = 'Uploading flyer…';
        const fd = new FormData();
        fd.append('file', _flyerPending);
        const upr = await fetch(`/api/artists/${_artistId}/external-gigs/${gigId}/flyer`, {
          method: 'POST', credentials: 'include', body: fd,
        });
        if (!upr.ok) {
          const err = await upr.json().catch(() => ({}));
          throw new Error(err.detail || 'Flyer upload failed');
        }
      }
      // The showcase is created AFTER the gig is safely saved, and its
      // failure is reported without undoing the gig -- the gig is the
      // thing the artist came here to do.
      let newShowcase = null;
      const wantsShowcase = !_editingId &&
        ((document.getElementById('extGigMakeShowcase') || {}).checked);
      let imported = null;
      if (wantsShowcase) {
        if (btn) btn.textContent = 'Creating showcase…';
        try {
          imported = await _importShowcaseEmails();
          // The calendar row this belongs to, so clicking the gig can show
          // the replies.
          payload.__gig_id = gigId;
          newShowcase = await _createShowcaseFor(payload);
        } catch (e) {
          _status('Gig saved, but the showcase failed: ' + e.message, '#f59e0b');
          await loadExternalGigs();
          return;
        }
      }

      _status('✓ Saved', '#22c55e');
      await loadExternalGigs();
      setTimeout(() => {
        closeExtGigModal();
        if (newShowcase) _showShowcaseLink(newShowcase, imported);
      }, 400);
    } catch (e) {
      _status('✗ ' + (e.message || 'Save failed'), '#ef4444');
    } finally {
      if (btn) {
        btn.disabled = false;
        // Preserve the label the modal opened with (Add Gig vs Save Changes).
        btn.textContent = _editingId ? 'Save Changes' : 'Add Gig';
      }
    }
  };

  window.deleteExternalGig = async function () {
    if (!_artistId || !_editingId) return;
    _confirmDelete(_editingId, async () => {
      try {
        const r = await fetch(`/api/artists/${_artistId}/external-gigs/${_editingId}`, {
          method: 'DELETE', credentials: 'include',
        });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        await loadExternalGigs();
        closeExtGigModal();
      } catch (e) {
        _status('✗ Delete failed: ' + e.message, '#ef4444');
      }
    });
  };

  // Branded delete confirmation — matches admin-init.js:680 (Delete ticket)
  // pattern: title + red-highlighted "cannot be undone" body, Keep it (ghost)
  // + red danger button. Falls back to native confirm if gf-modals isn't
  // loaded for some reason.
  async function _confirmDelete(_id, doDelete) {
    // A showcase gig is two things -- this date, and the showcase page
    // with the replies on it -- and deleting the date now deletes both.
    // The confirmation has to say so: the replies came from the artist's
    // own list, and a button that quietly throws them away is worse than
    // the orphaned card this fixes (2026-11-11).
    const sc = _scByGig[_id];
    const n = sc && sc.tally ? (sc.tally.total_replies || 0) : 0;
    if (typeof window.showStyledModal !== 'function') {
      if (confirm(sc ? 'Delete this showcase, including its page and any replies?'
                     : 'Delete this external gig? This cannot be undone.')) doDelete();
      return;
    }
    /* Who is waiting on this night (2026-12-01). Deleting the CALENDAR
       row purges the showcase through the same `showcase_cleanup`
       chokepoint, so this door needs the same warning as the Showcases
       page's own button -- a warning on one of two doors is the half-fix
       this module was created for on 11-11. The sentence itself lives in
       `showcase-actions.js`, the only script both pages load.

       Asked only when there IS a showcase, and failing open: an ordinary
       external gig has no pitches and must not pay for a round trip. */
    let warn = '';
    let impact = null;
    if (sc && sc.id && window.GfShowcase &&
        typeof window.GfShowcase.deleteImpact === 'function') {
      impact = await window.GfShowcase.deleteImpact(sc.id);
      warn = window.GfShowcase.deleteWarningHtml(impact);
    }

    const tail =
      '<p style="margin:0;color:var(--text-gray,#94a3b8);font-size:0.82rem;line-height:1.5;">' +
        '<strong style="color:#fca5a5;">This cannot be undone.</strong>' +
      '</p>';
    const main =
      '<p style="margin:0 0 12px;color:var(--text-gray,#94a3b8);font-size:0.9rem;line-height:1.5;">' +
        (sc
          ? 'This removes the date and the showcase itself — the share page stops '
            + 'working and ' + (n === 1 ? 'the 1 reply goes' : 'the ' + n + ' replies go')
            + ' with it. They were given for this show, so we don\'t keep them '
            + 'attached to nothing.'
          : 'Remove this external gig from your calendar? It will no longer appear on your public profile.') +
      '</p>';

    /* The second press, when a room is waiting. The owner: *"if they
       click delete again, remove it completely and alert the venue
       also."* The alert is sent by the DELETE itself, so this step is
       there to stop the artist being surprised by that email. */
    const buttons = warn
      ? [
          { text: 'Keep it', style: 'ghost' },
          { text: 'Delete anyway', style: 'danger', onClick: function () {
              if (window.closeAllModals) window.closeAllModals();
              const who = window.GfShowcase.joinNames((impact || {}).asked || []);
              window.showStyledModal(
                'Delete and Tell ' +
                  (((impact || {}).asked || []).length === 1
                     ? 'The Venue' : 'The Venues') + '?',
                '<p style="margin:0 0 10px;color:var(--text,#e2e8f0);font-size:0.9rem;line-height:1.5;">'
                  + who + ' will be emailed that this night is off, and the '
                  + 'date, the showcase, its page and its replies are all '
                  + 'removed.</p>' + tail,
                [{ text: 'Keep it', style: 'ghost' },
                 { text: '🗑 Delete', style: 'danger',
                   onClick: function () { doDelete(); } }],
                { size: 'sm', tone: 'error' });
            } },
        ]
      : [
          { text: 'Keep it', style: 'ghost' },
          // Sync fire-and-forget wrapper — see admin-init.js:691 comment for why.
          { text: '🗑 Delete', style: 'danger', onClick: function () { doDelete(); } },
        ];

    window.showStyledModal(
      warn ? 'A Venue Is Waiting On This Night'
           : (sc ? 'Delete This Showcase?' : 'Delete This Gig?'),
      warn + main + tail,
      buttons,
      { size: 'sm', tone: 'error' }
    );
  }

  // Backdrop click closes; Escape closes. Both modals covered.
  document.addEventListener('click', (e) => {
    if (!e.target) return;
    if (e.target.id === 'extGigModal')     closeExtGigModal();
    if (e.target.id === 'extGigViewModal') closeExtGigViewModal();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    const edit = document.getElementById('extGigModal');
    if (edit && !edit.classList.contains('hidden')) { closeExtGigModal(); return; }
    const view = document.getElementById('extGigViewModal');
    if (view && !view.classList.contains('hidden')) closeExtGigViewModal();
  });
})();
