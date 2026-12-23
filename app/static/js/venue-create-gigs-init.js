// Auto-extracted from venue-create-gigs.html inline scripts
// Generated for CSP compliance (Phase 5)

// === Block 1 of 4 ===
(function () {
  const params = new URLSearchParams(window.location.search);
  let venueId = params.get("venue_id");

  if (!venueId) {
    console.error("❌ venue_id missing on venue-create-gigs.html");
    return;
  }

  // 🔒 Expose globally for other scripts
  window.venueId = venueId;

  // 🔧 Heal URL if needed
  const url = new URL(window.location.href);
  if (!url.searchParams.get("venue_id")) {
    url.searchParams.set("venue_id", venueId);
    window.history.replaceState({}, "", url);
  }

  // Header links
  document.getElementById("venueEditBtn").href =
    `/app/venue-edit.html?venue_id=${venueId}`;

  if (typeof window.applyVanityToLinks === "function") {
    window.applyVanityToLinks("venue", venueId, ["#venueProfileBtn"]);
  }

  // The ".ics export" button is gone -- see artist-book-gigs-init.js.

  // Subscribe: see artist-book-gigs-init.js.
  const venueSubBtn = document.getElementById("venueSubscribeBtn");
  if (venueSubBtn) {
    venueSubBtn.addEventListener("click", () =>
      window.openCalendarSubscribe && window.openCalendarSubscribe("venue", venueId));
  }
  
  // Fetch venue name + free trial status for header
  Promise.all([
    fetch(`/api/venues/${venueId}`, { credentials: 'include' }).then(r => r.ok ? r.json() : null).catch(() => null),
    fetch(`/api/payment-info?venue_id=${venueId}`, { credentials: 'include' }).then(r => r.ok ? r.json() : null).catch(() => null),
  ]).then(([venue, payInfo]) => {
    if (venue && (venue.venue_name || venue.name)) {
      const logo = document.querySelector('.logo');
      if (logo) {
        const venueName = venue.venue_name || venue.name;
        const freeTrial = payInfo && payInfo.free_trial;
        const trialBadge = freeTrial
          ? ` <span style="font-size:0.72rem;font-weight:600;color:#f59e0b;background:rgba(245,158,11,0.12);border:1px solid rgba(245,158,11,0.35);border-radius:4px;padding:2px 7px;vertical-align:middle;white-space:nowrap;">🎟 Free Trial</span>`
          : '';
        logo.innerHTML = `<img src="/app/static/img/gigsfill-logo.png" alt="GigsFill" style="height:44px;width:auto;flex-shrink:0;"><span style="font: 600 0.875rem 'Inter', sans-serif; color: var(--cyan); margin-left: 24px; background: none; -webkit-background-clip: unset; -webkit-text-fill-color: var(--cyan); letter-spacing: normal;">[${esc(venueName)}]</span>${trialBadge}`;
      }
    }
  });
})();

// === Block 2 of 4 ===
function goToPaymentSettings() {
  // Close all modals first
  document.getElementById('paymentRequiredModal').classList.add('hidden');
  const gigModal = document.getElementById('gigModal');
  if (gigModal) {
    gigModal.classList.add('hidden');
  }
  
  // Switch to payments tab directly by manipulating classes
  document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
  document.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active'));
  
  const paymentsTab = document.querySelector('.tab[onclick*="payments"]');
  if (paymentsTab) {
    paymentsTab.classList.add('active');
  }
  const paymentsContent = document.getElementById('payments-tab');
  if (paymentsContent) {
    paymentsContent.classList.add('active');
  }
  
  // Scroll to top of page
  window.scrollTo(0, 0);
}

// checkVenuePaymentMethod lived here too, an older copy that used alert()
// and knew about neither demo venues nor who pays the artist. This file is
// not deferred, so it ran FIRST and the deferred copy in
// venue-stripe-payment.js overwrote it — the live gate was always that one,
// and this one was a trap waiting for a change in script order. Removed
// 2026-11-15; venue-stripe-payment.js is the single definition.

// === Block 3 of 4 ===
// ================================
// RECURRING GIG "ENDS" RADIO LOGIC
// ================================
document.addEventListener('DOMContentLoaded', () => {
  const endAfter = document.getElementById('endAfter');
  const endBy = document.getElementById('endBy');

  if (!endAfter || !endBy) return;

  document.querySelectorAll('input[name="endType"]').forEach(radio => {
    radio.addEventListener('change', () => {
      const type = radio.value;

      endAfter.disabled = type !== 'after';
      endBy.disabled = type !== 'by';
    });
  });
});

// === Block 4 of 4 ===
(function () {
  const params = new URLSearchParams(window.location.search);
  const venueId = params.get("venue_id");

  if (!venueId) {
    console.error("❌ venue-create-gigs: missing venue_id");
    return;
  }

  // ?tab=<name> opens that tab, same convention as the artist page. The
  // emailed "Venue Suspended" landing page sends the venue to
  // `?tab=payments`, which is the only place they can resolve it; without
  // this they would land on the Calendar and the link would look broken.
  // Unknown names are inert -- switchTab resolves the panel first and bails.
  const _tabParam = (params.get('tab') || '').trim();
  if (_tabParam) {
    setTimeout(function () { switchTab(_tabParam); }, 0);
  }

  /* `&sub=<name>` opens a SUB-tab inside it (2026-12-23), added so the
     pointer left behind on the venue profile can land on Settings ->
     Licensing rather than on whichever sub-tab is leftmost. The button is
     found by its own onclick so it lights up too -- calling the switcher
     with no button moves the panel and leaves the bar showing the wrong
     one as active, which reads as a rendering fault.

     Unknown names are inert, because `switchEmailSubTab` resolves the
     panel first and bails; this runs after the tab switch above for the
     same reason the activity auto-switch defers to it. */
  const _subParam = (params.get('sub') || '').trim();
  if (_subParam) {
    setTimeout(function () {
      const btn = document.querySelector(
        '.ec-subtab[onclick*="\'' + _subParam + '\'"]');
      if (typeof switchEmailSubTab === 'function') {
        switchEmailSubTab(_subParam, btn);
      }
    }, 0);
  }

  // Auto-switch to Activity tab on first load only if unread notifications exist
  // (NOT on every poll cycle — that would yank the user away from whatever tab they're on)
  // An explicit ?tab= beats it: the deep link has already opened its tab by
  // the time the activity data lands, so without this a suspended venue
  // would reach Payments and then be yanked to Activity.
  window._activityAutoSwitchDone = Boolean(_tabParam);
  window.onActivityCenterLoaded = function(unreadCount, entityType) {
    if (window._activityAutoSwitchDone) return;  // only switch once on initial load
    if (unreadCount > 0) {
      window._activityAutoSwitchDone = true;
      const activityTabBtn = document.querySelector('.tab[onclick*="activity"]');
      if (activityTabBtn) {
        switchTab('activity', activityTabBtn);
      }
    }
  };

  console.log("✅ Initializing Venue Activity Center for venue_id:", venueId);

  const _venueAC = new ActivityCenter(
    "venueActivityCenter",
    venueId,
    "venue"
  );
  // Start real-time polling — 30s interval, pauses when tab is hidden
  _venueAC.startPolling(30000);
})();

// === Additional Block (Phase 5 pass 2) ===
/* `button` is optional, and the order of the four lines below matters.
   2026-11-18: this is the same blank-page bug the ARTIST page was fixed for
   on 11-17, in the venue page's own copy of the function, which never got
   it. Called with no button -- by anything reacting to a URL rather than to
   a click -- it cleared `active` from every tab and every panel and THEN
   dereferenced `button`. The TypeError landed after the clearing and before
   the new panel was activated, so the page kept its header and its tab
   strip and showed no content at all, with nothing in the server logs
   because every request on that pageload returned 200.
   So: resolve the panel FIRST and bail if there isn't one (an unknown tab
   name must leave the page alone, not empty it), find the button from the
   tab name when the caller has none, and only then move `active`. */
function switchTab(tabName, button) {
  /* `lineup` IS STILL AN ADDRESS, and no longer a tab (2026-12-04).
  
     The board moved to a collapsible section at the top of the Calendar
     page, so `#lineup-tab` does not exist and the guard below would bail
     silently -- leaving an old `?tab=lineup` link on whatever tab
     happened to be active, which is the blank-ish dead end the guard was
     added to prevent in the first place.
  
     Those links are real: they are in mail already sent, and the
     Picked-nights banner has been pointing at this name since 12-01. So
     the name resolves to "open the Calendar and expand the section",
     which is where the board now is. Translated here rather than at each
     caller, because there is no list of who holds such a link. */
  if (tabName === 'lineup') {
    switchTab('calendar');
    try {
      if (typeof gfOpenLineupSection === 'function') {
        gfOpenLineupSection(true);
        /* To the TOP, not `scrollIntoView` on the section: the section
           IS the top of the Calendar tab, and the Picked-nights banner's
           own handler already scrolls to 0 right after calling this --
           two scrolls, one smooth and one instant, fight visibly. */
        window.scrollTo(0, 0);
      }
    } catch (e) {
      /* The Calendar tab is open either way, which is the half that
         matters -- the board is a scroll away rather than missing. */
      console.error('lineup section open failed', e);
    }
    return;
  }
  const _content = document.getElementById(tabName + '-tab');
  if (!_content) return;
  const _btn = button ||
    document.querySelector('.tab[onclick*="\'' + tabName + '\'"]');
  document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
  document.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active'));
  if (_btn) _btn.classList.add('active');
  _content.classList.add('active');
  
  /* Invited Artists moved onto this tab (2026-11-24), so its loader
     moved with it. The DOM ids are unchanged -- this is the same
     `loadInvitedArtists` that Settings -> Invite Artists used to call --
     because moving markup and rewriting its loader in one change is how
     a list comes to render into nothing. */
  if (tabName === 'artists' && typeof loadInvitedArtists === 'function') {
    const _vid = window.venueId
      || new URLSearchParams(window.location.search).get('venue_id');
    if (_vid) loadInvitedArtists(_vid);
  }

  /* The Calendar tab used to collapse Search Artists on entry. That
     section is on the My Artists tab now and its sub-tab owns whether it
     shows, so there is nothing here to collapse (2026-12-04). */
  
  /* Phase 3: the Line-up board is loaded on demand rather than at page
     load -- it is two requests and most venues never open it.
  
     `tabName === 'lineup'` is now UNREACHABLE: the Gig Line-Up tab was
     removed on 2026-12-04 and the board is a collapsible section at the
     top of the Calendar page (the owner: *"the tab 'Gig Line-Up' can
     move to the top of the Calendar page, where 'Search Artists' section
     is currently"*). `gfOpenLineupSection` does the loading now.
  
     Kept because `?tab=lineup` links exist -- in emails already sent and
     in the Picked-nights banner's history -- and `switchTab` resolves
     those by redirecting to the calendar and expanding the section. If
     that redirect ever stops happening, this arm is what keeps an old
     link from landing on a blank page. */
  if (tabName === 'lineup' && window.gfLineup) {
    try {
      window.gfLineup.init();
      window.gfLineup.load();
    } catch (e) {
      console.error('lineup load failed', e);
    }
  }

  // v97: If switching to My Artists tab, refresh the list and badge
  if (tabName === 'artists') {
    // Refresh the My Artists list if available
    if (window.myArtists && window.myArtists.loadArtists) {
      window.myArtists.loadArtists();
    }
    // Update badge
    setTimeout(() => {
      const badge = document.getElementById('artistsBadge');
      if (badge && window.myArtists && window.myArtists.artists) {
        const approvedCount = window.myArtists.artists.filter(a => a.preferred_status === 'approved').length;
        badge.textContent = `(${approvedCount})`;
      }
    }, 300);
  }
  
  // If switching to Users tab, load users
  if (tabName === 'users' && entityUsersManager) {
    entityUsersManager.loadUsers().then(() => {
      entityUsersManager.renderUsersList('entityUsersList');
      entityUsersManager.updateBadge('usersBadge');
    });
  }
  
  // If switching to Analytics tab, load analytics
  if (tabName === 'analytics') {
    loadVenueAnalytics();
  }

  // If switching to Payments tab, load payment notice
  if (tabName === 'payments') {
    loadPaymentNotice();
  }

  // If switching to Taxes tab, load tax settings and 1099s
  if (tabName === 'taxes') {
    loadVenueTaxSettings();
    populateTaxYearDropdown();
    // Initialize contracts when Legal/Taxes tab opens
    if (window.venueContracts && window.venueContracts._reinit) {
      window.venueContracts._reinit();
    }
  }

  // If switching to Email Center tab, initialize it
  if (tabName === 'emailcenter') {
    const vid = window.venueId || new URLSearchParams(window.location.search).get('venue_id');
    if (vid) {
      loadVenueEmailNotifications(vid);
      // Only initialize send-email sub-tab if user clicks into it
      if (!window._emailCenterTabLoaded) {
        window._emailCenterTabLoaded = true;
      }
    }
  }
}

// Email Center Sub-tab switching
// Legal/Taxes Sub-tab switching
function switchLegalSubtab(name, btn) {
  document.querySelectorAll('.legal-subtab').forEach(t => t.classList.remove('active'));
  document.querySelectorAll('.legal-subtab-content').forEach(c => { c.classList.remove('active'); c.style.display = 'none'; });
  btn.classList.add('active');
  const el = document.getElementById(name + '-subtab');
  if (el) { el.classList.add('active'); el.style.display = ''; }
  if (name === 'executedContracts' && window.venueContracts) window.venueContracts.loadExecuted();
}

function switchEmailSubTab(subTab, button) {
  /* RESOLVE THE PANEL FIRST and bail on an unknown name, the same order
     the My Artists sub-tabs below use. `switchTab`'s own blank-page bug was
     exactly this shape: it moved `active` off everything and then threw on
     a null deref, leaving the page with no visible panel at all. */
  const panel = document.getElementById('ec-' + subTab);
  if (!panel) return;
  document.querySelectorAll('.ec-subtab').forEach(t => t.classList.remove('active'));
  document.querySelectorAll('.ec-subtab-content').forEach(c => c.classList.remove('active'));
  if (button) button.classList.add('active');
  panel.classList.add('active');

  // Initialize Send Email sub-tab when first opened
  if (subTab === 'sendemail') {
    const vid = window.venueId || new URLSearchParams(window.location.search).get('venue_id');
    if (vid && typeof initEmailCenterForVenue === 'function') {
      initEmailCenterForVenue(vid);
    }
  }
  /* Licensing fetches nothing until it is opened (2026-12-23). Behind a
     `typeof` guard like every other optional panel here -- but note that a
     guard is only as live as the cache-buster on the file it guards, so
     `venue-pro-licensing.js` carries a `?v=` on this page. */
  if (subTab === 'licensing' && typeof window.gfOpenLicensingPanel === 'function') {
    window.gfOpenLicensingPanel();
  }

}

/* MY ARTISTS SUB-TABS (2026-12-04) ------------------------------------
 *
 * The owner: *"My Artists Tab, i'm thinking i want to expand this into 3
 * sub tabs, exactly like we have Legal/Taxes tab. Tab 1 would be 'My
 * Preferred Artists', default to showing ... Tab 2 would be 'Search
 * Artists' ... Tab 3 is 'Invite Artists'."*
 *
 * Shaped on `switchEmailSubTab` above, with one difference that is not
 * cosmetic: it RESOLVES THE PANEL FIRST and bails on an unknown name.
 * `switchTab`'s own blank-page bug was exactly this -- it moved `active`
 * and then dereferenced a panel that did not exist, leaving every panel
 * hidden and the page blank (fixed on both calendar pages, 11-17 and
 * 11-18). A sub-tab switcher is reachable from a `?tab=` deep link the
 * same way, so it gets the same order.
 *
 * `button` is OPTIONAL for the same reason: a deep link has no button to
 * pass, and the bar's own button is found from the name instead.
 */
function switchMyArtistsSubTab(subTab, button) {
  const panel = document.getElementById('ma-' + subTab);
  if (!panel) {
    console.warn('unknown My Artists sub-tab:', subTab);
    return;
  }
  document.querySelectorAll('.ma-subtab').forEach(t => t.classList.remove('active'));
  document.querySelectorAll('.ma-subtab-content').forEach(c => c.classList.remove('active'));
  const btn = button || document.getElementById(
    'maSubtab' + subTab.charAt(0).toUpperCase() + subTab.slice(1));
  if (btn) btn.classList.add('active');
  panel.classList.add('active');
}
window.switchMyArtistsSubTab = switchMyArtistsSubTab;

/* THE GIG LINE-UP SECTION, where the tab used to be -------------------
 *
 * The owner: *"Have an arrow next to it just like Search Artists have
 * now, clicking the arrow or Gig Line-Up, opens the contents in this
 * section."*
 *
 * The board's two requests are still made ON OPEN rather than at page
 * load -- that was the tab's behaviour and the reason for it has not
 * changed (most venues never open it). `_lineupLoaded` is keyed to
 * nothing but "has it loaded once", because the board refreshes itself
 * after every action; re-opening the section should not re-fetch, and
 * `gfLineup.load()` is called again by the publish sequence when the
 * data really has changed.
 */
let _lineupLoaded = false;
function gfOpenLineupSection(open) {
  const body = document.getElementById('lineupSectionBody');
  const icon = document.getElementById('lineupToggleIcon');
  const btn = document.getElementById('toggleLineupSection');
  if (!body) return false;
  const want = (open === undefined)
    ? body.style.display === 'none'
    : !!open;
  body.style.display = want ? 'block' : 'none';
  if (icon) icon.innerHTML = want ? '&#9660;' : '&#9654;';
  if (btn) btn.setAttribute('aria-expanded', want ? 'true' : 'false');
  if (want && window.gfLineup && !_lineupLoaded) {
    _lineupLoaded = true;
    try {
      window.gfLineup.init();
      window.gfLineup.load();
    } catch (e) {
      /* Not fatal, and it must not leave the section stuck shut: the
         venue can still read the empty state and press Finalize. */
      console.error('lineup load failed', e);
    }
  }
  return want;
}
window.gfOpenLineupSection = gfOpenLineupSection;

/* Wired here rather than inline, so the markup carries no handler and
   the whole line is the control -- the arrow alone was 10px of target
   on the section this replaces. Guarded: a stale cached page may not
   have the button. */
(function _wireLineupSectionToggle() {
  const btn = document.getElementById('toggleLineupSection');
  if (!btn || btn.dataset.wired) return;
  btn.dataset.wired = '1';
  btn.addEventListener('click', (e) => {
    e.preventDefault();
    gfOpenLineupSection();
  });
})();

// Email Notification Settings
let _emailNotifSaveTimeout;

// Explicit per-key ID map — no suffix guessing, maps exactly to HTML element IDs
const _NOTIF_ID_MAP = {
  gig_confirmation: {
    toggle: 'notif_gig_confirmation',
    val:    'notif_gig_confirmation_val',
    unit:   'notif_gig_confirmation_unit',
  },
  open_gig_4w: {
    toggle:                    'notif_open_gig_4w',
    val:                       'notif_open_gig_4w_val',
    unit:                      'notif_open_gig_4w_unit',
    blast_all:                 'notif_open_gig_4w_blast_all',
    blast_radius:              'notif_open_gig_4w_blast_radius',
    waive_frequency:           'notif_open_gig_4w_waive_freq',
    cancel_notify_preferred:   'notif_open_gig_4w_cancel_pref',
    cancel_notify_all_enabled: 'notif_open_gig_4w_cancel_all',
    cancel_notify_all_radius:  'notif_open_gig_4w_cancel_all_radius',
    blink:                     'notif_open_gig_4w_blink',
    blink_color:               'notif_open_gig_4w_blink_color',
  },
  open_gig_2w: {
    toggle:                    'notif_open_gig_2w',
    val:                       'notif_open_gig_2w_val',
    unit:                      'notif_open_gig_2w_unit',
    blast_all:                 'notif_open_gig_2w_blast_all',
    blast_radius:              'notif_open_gig_2w_blast_radius',
    waive_frequency:           'notif_open_gig_2w_waive_freq',
    cancel_notify_preferred:   'notif_open_gig_2w_cancel_pref',
    cancel_notify_all_enabled: 'notif_open_gig_2w_cancel_all',
    cancel_notify_all_radius:  'notif_open_gig_2w_cancel_all_radius',
    blink:                     'notif_open_gig_2w_blink',
    blink_color:               'notif_open_gig_2w_blink_color',
  },
  open_gig_1w: {
    toggle:                    'notif_open_gig_1w',
    val:                       'notif_open_gig_1w_val',
    unit:                      'notif_open_gig_1w_unit',
    blast_all:                 'notif_open_gig_1w_blast_all',
    blast_radius:              'notif_open_gig_1w_blast_radius',
    waive_frequency:           'notif_open_gig_1w_waive_freq',
    cancel_notify_preferred:   'notif_open_gig_1w_cancel_pref',
    cancel_notify_all_enabled: 'notif_open_gig_1w_cancel_all',
    cancel_notify_all_radius:  'notif_open_gig_1w_cancel_all_radius',
    blink:                     'notif_open_gig_1w_blink',
    blink_color:               'notif_open_gig_1w_blink_color',
  },
  open_gig_36h: {
    toggle:                    'notif_open_gig_36h',
    val:                       'notif_open_gig_36h_val',
    unit:                      'notif_open_gig_36h_unit',
    blast_all:                 'notif_open_gig_36h_blast_all',
    blast_radius:              'notif_open_gig_36h_blast_radius',
    waive_frequency:           'notif_open_gig_36h_waive_freq',
    cancel_notify_preferred:   'notif_open_gig_36h_cancel_pref',
    cancel_notify_all_enabled: 'notif_open_gig_36h_cancel_all',
    cancel_notify_all_radius:  'notif_open_gig_36h_cancel_all_radius',
    blink:                     'notif_open_gig_36h_blink',
    blink_color:               'notif_open_gig_36h_blink_color',
  },
  cancelled_blast: {
    toggle:        'notif_cancelled_blast',
    val:           'notif_cancelled_blast_val',
    unit:          'notif_cancelled_blast_unit',
    blast_all:     'notif_cancelled_blast_all',
    blast_radius:  'notif_cancelled_blast_radius',
    blink:         'notif_cancelled_blast_blink',
    blink_color:   'notif_cancelled_blast_blink_color',
  },
  radius_blast: {
    toggle:      'notif_radius_blast',
    val:         'notif_radius_blast_val',
    unit:        'notif_radius_blast_unit',
    miles:       'notif_radius_blast_miles',
    blast_all:   'notif_radius_blast_all',
    blast_radius:'notif_radius_blast_miles',
    blink:       'notif_radius_blast_blink',
    blink_color: 'notif_radius_blast_blink_color',
  },
};

function _el(id) { return id ? document.getElementById(id) : null; }

// 2026-11-20: flash EVERY save confirmation, not the one by id. Booking
// Policies moved into its own sub-tab, and the original indicator stayed
// in #ec-notifications -- so those saves confirmed themselves inside a
// hidden pane. Each pane carries one now; the one on screen is the one
// seen.
function _flashSaved() {
  document.querySelectorAll('.gf-save-indicator').forEach(el => {
    el.style.opacity = '1';
    setTimeout(() => { el.style.opacity = '0'; }, 2000);
  });
}

/* Show or hide the Line-up tab (Phase 3). The tab exists only for a venue
   that books its own line-up -- hidden rather than disabled, because for
   every other venue there is nothing to pick: artists book directly and no
   availability rows are ever written.

   2026-11-20: this used to live INSIDE `loadVenueEmailNotifications`, which
   is called from exactly one place -- the `tabName === 'emailcenter'` branch
   of `switchTab`. So on a fresh page load the button stayed `display:none`,
   and the only way to reach the screen Phase 3 was built for was to open
   Settings in that same pageload and come back. A reload hid it again. The
   hands-on venue the whole phase exists for could not find it.

   Called from three places now, which is the point: page load (so it is
   there without a detour), the Settings load (so it agrees with the toggle
   it is driven from), and the toggle's own save (so turning the preference
   on reveals the tab immediately instead of after a reload). */
function _revealLineupTab(show) {
  /* The TAB became a section on 2026-12-04 and this function kept its
     name, because all three call sites and the reason for them are
     unchanged -- page load, the Settings load, and the toggle's own
     save. Renaming it would have been three edits for no behaviour. */
  const el = _el('lineupSection');
  if (el) el.style.display = show ? '' : 'none';
  /* PUBLISH THE MODE, for `venue-alert-strip.js` (2026-12-04).
   *
   * That file owns the row of summary buttons and has no gig data of its
   * own, and one of those buttons -- Ready To Finalize -- opens a panel
   * that can never hold anything at an `artist_books` venue, because
   * picking and finalizing are the hand-booking flow end to end. The
   * owner, looking at Venue Demo: *"this venue type doesn't have a need
   * for Ready to Finalize."*
   *
   * Set HERE because this is the one place that already has the answer
   * from the server (`/api/venues/{id}`'s `booking_mode`), and all three
   * of this function's call sites are exactly the three moments the mode
   * can change: page load, the Settings load, and the toggle's own save.
   * A second fetch would be a second opinion.
   *
   * NOT read off `#lineupSection`'s visibility by the strip, which is
   * the obvious shortcut and a race: that style is set here on load
   * while the strip renders on `DOMContentLoaded` and every 4s, so the
   * losing side would flash the wrong row of buttons. An attribute is a
   * fact; a style is a render. */
  try {
    document.body.dataset.gfBookingMode = show ? 'venue_books'
                                               : 'artist_books';
  } catch (e) { /* the strip shows every button when it cannot tell */ }
  /* EAGER LOAD, from 2026-12-04. The board itself is still lazy -- the
     section is shut by default and expanding it is what used to trigger
     the first fetch -- but its unpublished strip now renders into the
     "Unpublished" panel at the TOP of the page, and the alert row's
     button reads a count off it. Waiting for an expand would have shown
     a venue "Unpublished 0" over a calendar full of drafts until it
     happened to open a section it had no reason to open.
    
     Guarded so it runs once and only where the Gig Line-Up exists:
     `show` IS the `venue_books` answer, from the same call that reveals
     the section, and `_lineupLoaded` is the same flag the disclosure's
     own handler sets -- so opening the section afterwards does not fetch
     a second time. */
  if (show && window.gfLineup && !_lineupLoaded) {
    _lineupLoaded = true;
    try {
      window.gfLineup.init();
      window.gfLineup.load();
    } catch (e) {
      /* Not fatal. The board still loads when the section is expanded,
         and the panel stays empty rather than lying about a count. */
      console.error('[lineup] eager load failed', e);
    }
  }
  // Driven off the SAME value, in the same function, for the same reason
  // the tab is: the Settings pane and the tab must never disagree about
  // which mode this venue is in. 2026-11-21.
  _applyBookingModeToSettings(show);
}

/* Everything in Settings that only means something when artists book.
 *
 * 2026-11-21, the owner: *"The preferences in Settings should also be
 * hidden if the venue user chooses this option, they are in control of
 * booking, not auto-booking."*
 *
 * The open-gig blast rows configure three sweeps that now skip these
 * venues outright, and the approval gate guards a booking nobody can
 * make. Both come back the moment the toggle goes off -- this runs on
 * the toggle's own save, not only on load. */
function _applyBookingModeToSettings(venueBooks) {
  const show = !venueBooks;
  const blasts = _el('venueOpenGigBlastSection');
  if (blasts) blasts.style.display = show ? '' : 'none';
  /* No replacement note since 2026-12-07 -- the owner: *"no need to tell
     a user about settings they dont need"*. The section simply is not
     there at a hand-booking venue, and the toggle that governs it is a
     few lines up in the same pane. */
  const approval = _el('venueSameDayApprovalRow');
  if (approval) approval.style.display = show ? '' : 'none';
}

/* Ask the server, once, on page load. Deliberately its own tiny fetch
   rather than piggy-backing on the Settings payload: the whole defect was
   that the reveal depended on a screen the venue had not opened. */
async function _syncLineupTabOnLoad() {
  const vid = window.venueId
    || new URLSearchParams(window.location.search).get('venue_id');
  if (!vid) return;
  try {
    const v = await fetch(`/api/venues/${vid}`, { credentials: 'include' });
    if (!v.ok) return;
    const data = await v.json();
    _revealLineupTab(String(data.booking_mode || '') === 'venue_books');
    /* The hidden banner, for exactly the reason the line above is here.
     *
     * 2026-11-23, the owner: *"refreshing page the calendar page, banner
     * goes away, then comes back when clicking other tabs, should always
     * show no matter what."* It was painted only inside
     * `loadVenueEmailNotifications`, which `switchTab` calls from one
     * branch -- `tabName === 'emailcenter'`. So on a fresh load the
     * banner stayed hidden and a venue only learned it was invisible by
     * wandering into Settings. The same mistake this function was
     * written for on 2026-11-20, one row down.
     *
     * Three call sites now, like the tab: page load, the Settings load,
     * and the toggle's own save.
     */
    _paintHiddenBanner(data.is_live === undefined || data.is_live === null
                       ? true : !!Number(data.is_live));
  } catch (e) {
    // Leave it hidden. A venue that books its own line-up sees the tab a
    // moment later from Settings; a venue that does not must never see it.
    console.error('lineup tab sync failed:', e);
  }
}
document.addEventListener('DOMContentLoaded', _syncLineupTabOnLoad);

async function loadVenueEmailNotifications(venueId) {
  // Block saves during load so onchange handlers don't overwrite DB values
  window._emailNotifLoaded = false;
  try {
    const response = await fetch(`/api/venues/${venueId}/email-notifications`, { credentials: 'include' });
    if (!response.ok) { console.error('Failed to load email notifications:', response.status); return; }
    const settings = await response.json();

    Object.keys(_NOTIF_ID_MAP).forEach(key => {
      const s = settings[key];
      if (!s) return;
      const ids = _NOTIF_ID_MAP[key];

      const toggle = _el(ids.toggle);
      if (toggle) toggle.checked = !!s.enabled;

      const val = _el(ids.val);
      if (val) val.value = s.time_value != null ? s.time_value : val.value;

      const unit = _el(ids.unit);
      if (unit) unit.value = s.time_unit || unit.value;

      const miles = _el(ids.miles);
      if (miles && s.radius_miles != null) miles.value = s.radius_miles;

      const blastAll = _el(ids.blast_all);
      if (blastAll) blastAll.checked = !!s.blast_all_enabled;

      const blastRadius = _el(ids.blast_radius);
      if (blastRadius && s.blast_all_radius != null) blastRadius.value = s.blast_all_radius;

      const blinkToggle = _el(ids.blink);
      if (blinkToggle) blinkToggle.checked = !!s.blink_enabled;

      const blinkColor = _el(ids.blink_color);
      if (blinkColor && s.blink_color) blinkColor.value = s.blink_color;

      const waiveFreq = _el(ids.waive_frequency);
      if (waiveFreq) waiveFreq.checked = s.waive_frequency !== false;  // default true

      const cnp = _el(ids.cancel_notify_preferred);
      if (cnp) cnp.checked = !!s.cancel_notify_preferred;
      const cnae = _el(ids.cancel_notify_all_enabled);
      if (cnae) cnae.checked = !!s.cancel_notify_all_enabled;
      const cnar = _el(ids.cancel_notify_all_radius);
      if (cnar && s.cancel_notify_all_radius != null) cnar.value = s.cancel_notify_all_radius;
    });
  } catch (e) {
    console.error('Error loading email notification settings:', e);
  }

  // 2026-08-10: load the venue-level booking policy toggle
  // (require_same_day_approval). Lives on the venue row itself, not
  // in email_notifications, so it needs a separate GET.
  try {
    const vRes = await fetch(`/api/venues/${venueId}`, { credentials: 'include' });
    if (vRes.ok) {
      const v = await vRes.json();
      const _sda = _el('venue_require_same_day_approval');
      if (_sda) {
        // Default 1 on new venues; explicit 0 = opted out.
        _sda.checked = (v.require_same_day_approval == null)
          ? true
          : !!parseInt(v.require_same_day_approval, 10);
      }
      // 2026-11-20 (Phase 1): booking mode. Absent or anything
      // unrecognized reads as OFF, matching `booking_mode.normalize` on
      // the server -- a venue must never find itself switched into a mode
      // where its artists cannot book because of a value nobody set.
      const _bmEl = _el('venue_books_own_lineup');
      const _vbooks = String(v.booking_mode || '').trim().toLowerCase()
                      === 'venue_books';
      if (_bmEl) _bmEl.checked = _vbooks;
      /* COALESCE-equivalent on the client: the column is added with
         DEFAULT 1 and a row written before it existed reads null, which
         must also mean live. A venue wrongly shown as hidden would see a
         banner telling it nobody can find it, which is alarming and
         false. */
      const _isLive = (v.is_live === undefined || v.is_live === null)
        ? true : !!Number(v.is_live);
      const _lvEl = _el('venue_is_live');
      if (_lvEl) _lvEl.checked = _isLive;
      _paintHiddenBanner(_isLive);
      // Phase 3 (2026-11-20): the Line-up tab exists only for a venue
      // that books its own. Driven off the SAME value as the toggle
      // above, so the tab and the preference cannot disagree -- and
      // hidden rather than disabled, because for every other venue
      // there is nothing to pick: artists book directly and no
      // availability rows are ever written.
      _revealLineupTab(_vbooks);
      // Fee absorption defaults OFF — opting in costs the venue money,
      // so it must be an explicit choice, never a default they inherit.
      const _abs = _el('venue_absorbs_artist_fee');
      if (_abs) _abs.checked = !!parseInt(v.absorbs_artist_fee || 0, 10);
      // 2026-11-16: ...and the row is only OFFERED while the admin split
      // actually charges the artist a share. At 0% there is nothing to
      // cover: every artist keeps 100% of the listed pay whatever the
      // venue elects, so the choice is meaningless and its own copy is
      // wrong. The row ships hidden; this reveals it.
      _revealFeeAbsorptionIfArtistsPayAShare();
    }
  } catch (_) {}

  window._emailNotifLoaded = true; // allow saves now
}

/* Show "Cover the artist's share of the GigsFill fee" only when there IS
 * an artist share.
 *
 * 2026-11-16. The admin split has charged the artist 0% since artists were
 * made free, so the toggle changed nothing, and its copy told a venue that
 * leaving it OFF means "the fee is split between you and the artist, the
 * platform default" — a split that no longer exists. The badge it buys
 * ("you keep 100%") was being shown to artists as though this venue were
 * different from the rest.
 *
 * The server answers it: `artist_rate_percent` on
 * /api/venues/{id}/billing-mode, from platform_fees.headline_rates — the
 * same arithmetic that charges the fee, so this cannot drift from what is
 * actually billed. Anything other than a number greater than zero leaves
 * the row hidden.
 */
async function _revealFeeAbsorptionIfArtistsPayAShare() {
  const row = _el('venueAbsorbsFeeRow');
  if (!row) return;
  const id = new URLSearchParams(window.location.search).get('venue_id');
  if (!id) return;
  try {
    const data = window.apiGetSafe
      ? await window.apiGetSafe('/api/venues/' + id + '/billing-mode')
      : await fetch('/api/venues/' + id + '/billing-mode',
                    { credentials: 'include' }).then(r => {
          if (!r.ok) throw new Error('billing-mode load failed');
          return r.json();
        });
    if (Number(data && data.artist_rate_percent) > 0) row.style.display = '';
  } catch (_) {
    // Stays hidden. Offering a choice that does nothing is worse than
    // omitting one that would.
  }
}

// 2026-08-10: standalone save for the venue-level booking policy toggle
// — not part of the per-window email-notifications payload, so it goes
// through the general venue PUT.
async function saveVenueRequireSameDayApproval() {
  if (!window._emailNotifLoaded) return;
  const vid = window.venueId || new URLSearchParams(window.location.search).get('venue_id');
  if (!vid) return;
  const el = _el('venue_require_same_day_approval');
  if (!el) return;
  try {
    const res = await fetch(`/api/venues/${vid}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ require_same_day_approval: el.checked ? 1 : 0 })
    });
    if (res.ok) {
      _flashSaved();
    } else {
      console.error('Save require_same_day_approval failed:', res.status, await res.text());
    }
  } catch (e) {
    console.error('Error saving require_same_day_approval:', e);
  }
}
window.saveVenueRequireSameDayApproval = saveVenueRequireSameDayApproval;

// 2026-11-20 (Phase 1): how this venue fills its dates. Sends the MODE
// STRING, not a boolean -- the column is TEXT because a third mode is
// foreseeable, and `venue_books=0` would then mean two different things.
/* Live / hidden (2026-11-23).
 *
 * The owner: *"i want venue to have complete control to fully setup their
 * account and calendar, then the switch this setting and they are live to
 * the world."*
 *
 * The banner is repainted from the SAME value that was just saved rather
 * than from a reload, because the whole point of the switch is that the
 * venue sees the result of flipping it.
 */
function _paintHiddenBanner(isLive) {
  const b = document.getElementById('venueHiddenBanner');
  if (!b) return;
  b.hidden = !!isLive;
  /* Stamp the go-live link's href whenever the banner is painted. The
     banner is revealed from three places and the element exists before
     any of them, but `window.venueId` may not have been set when the
     first stamp ran -- re-stamping here is free and cannot be the one
     path that forgot. */
  if (typeof window._stampVenueGoLiveLink === 'function') {
    window._stampVenueGoLiveLink();
  }
  /* The banner is `position: fixed`, so it takes no space in flow and
   * the three fixed bars below it would sit on top of it. The class
   * turns on the CSS that shifts them; the measured height is how far.
   *
   * MEASURED, not hardcoded: the copy wraps to two or three lines on a
   * narrow window, and a fixed number clips it there -- which is the
   * reported bug one breakpoint down. `offsetHeight` is read AFTER the
   * `hidden` flip so the box being measured is the one on screen.
   */
  document.body.classList.toggle('venue-hidden', !isLive);
  /* The measured box plus a gap. 2026-11-23: *"add just a little more
   * space under the banner."* Added to the ONE number every shift rule
   * reads, rather than to each of the three -- a gap applied in three
   * places is a gap that disagrees with itself at the first edit. */
  const h = isLive ? 0 : ((b.offsetHeight || 0) + 10);
  document.documentElement.style.setProperty('--hidden-banner-h', h + 'px');
}

/* Re-measure when the window changes width: the copy rewraps, and the
 * bars below have to follow it. Idempotent, so a resize storm is
 * harmless, and a no-op while the venue is live. */
window.addEventListener('resize', function () {
  if (!document.body.classList.contains('venue-hidden')) return;
  _paintHiddenBanner(false);
});

/* The nights a hidden venue still owes somebody.
 *
 * 2026-11-23, the owner: *"confirm what happens if venue has booked gigs
 * but then hides their site ... maybe booked gigs still show and a pop
 * comes up alerting venue user, your site is hidden but the following
 * gigs still show up since the booked artists are booked and planning on
 * playing these nights."*
 *
 * Read from the calendar's own cache rather than a new endpoint: the
 * venue page already holds every one of its gigs, and a second source
 * for "which of my nights are booked" would answer differently from the
 * calendar sooner or later. `gfVenueGigsCache` is what
 * `venue.create-gigs.js` exposes for exactly this kind of reader.
 */
function _bookedNightsFromCache() {
  const gigs = (typeof window.gfVenueGigsCache === 'function')
    ? (window.gfVenueGigsCache() || []) : [];
  const committed = ['booked', 'pending_contract',
                     'awaiting_venue_contract', 'pending_venue_approval'];
  // The VIEWER's today, not UTC's (2026-11-30): `toISOString` answers
  // tomorrow from about 4pm Pacific, so tonight's booked night dropped
  // off this list for the last hours of every day.
  const today = (typeof gfToday === 'function')
    ? gfToday() : new Date().toISOString().slice(0, 10);
  return gigs.filter(function (g) {
    if (String(g.date || '') < today) return false;     // over and done
    if (committed.indexOf(String(g.status || '')) >= 0) return true;
    return (g.slots || []).some(function (sl) {
      return committed.indexOf(String(sl.status || '')) >= 0;
    });
  }).sort(function (a, b) {
    return String(a.date || '').localeCompare(String(b.date || ''));
  });
}

function _tellThemBookedGigsStayVisible(nights) {
  if (!nights.length) return;
  const lines = nights.slice(0, 12).map(function (g) {
    const who = (g.artist_name
      || (g.slots || []).map(function (s) { return s.artist_name; })
           .filter(Boolean).join(', '));
    return '\u2022 ' + String(g.date || '') + (who ? ' \u2014 ' + who : '');
  }).join('\n');
  const more = nights.length > 12
    ? '\n\u2026 and ' + (nights.length - 12) + ' more' : '';
  const msg = 'Your venue is now hidden, so artists cannot find you or '
    + 'see your open dates.\n\nThese nights DO still show, because the '
    + 'artists are booked and planning to play them:\n\n'
    + lines + more
    + '\n\nThey keep seeing their own booking and nothing else of '
    + 'yours. Cancel a night if you no longer want it played.';
  if (window.showModalHTML || window.showSuccessModal) {
    /* `showSuccessModal` escapes its message and renders it in a <p>, so
       the line breaks need the pre-wrap the title-less variant does not
       give. Plain alert is the honest fallback -- this message must not
       be the thing that fails to appear. */
    try {
      window.showSuccessModal('Hidden \u2014 with exceptions', msg);
      return;
    } catch (e) { /* fall through */ }
  }
  try { window.alert(msg); } catch (e) {}
}

async function saveVenueIsLive() {
  if (!window._emailNotifLoaded) return;
  const vid = window.venueId || new URLSearchParams(window.location.search).get('venue_id');
  if (!vid) return;
  const el = _el('venue_is_live');
  if (!el) return;
  try {
    const res = await fetch(`/api/venues/${vid}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ is_live: !!el.checked })
    });
    if (res.ok) {
      _flashSaved();
      _paintHiddenBanner(el.checked);
      /* Only on the way OUT, and only when there is something to say. */
      if (!el.checked) {
        _tellThemBookedGigsStayVisible(_bookedNightsFromCache());
      }
    } else {
      /* Put the checkbox back: leaving it where the venue clicked would
         say "you are live" about a venue that is not. */
      el.checked = !el.checked;
      _paintHiddenBanner(el.checked);
      console.error('Save is_live failed:', res.status, await res.text());
    }
  } catch (e) {
    el.checked = !el.checked;
    _paintHiddenBanner(el.checked);
    console.error('Error saving is_live:', e);
  }
}
window.saveVenueIsLive = saveVenueIsLive;

/* The banner's link is a real <a> now, so there is no click handler --
   only its href to stamp with this venue (2026-11-24).

   It used to call the global `switchTab`, which the contract guard
   overrides and REFUSES while the Contract Settings contact is
   incomplete; that left a hidden venue with contracts on unable to reach
   the switch that makes it live. A navigation is not a tab switch, so the
   link cannot be held by that guard.

   Without `venue_id` the destination bounces to the profile, so the stamp
   is not cosmetic. */
(function _stampGoLiveLink() {
  function stamp() {
    const a = document.getElementById('venueGoLiveLink');
    if (!a) return;
    const vid = window.venueId
      || new URLSearchParams(window.location.search).get('venue_id');
    if (!vid) return;
    a.href = '/app/venue-create-gigs.html?venue_id='
      + encodeURIComponent(vid) + '&tab=emailcenter';
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', stamp);
  } else {
    stamp();
  }
  /* The banner is revealed from three places (page load, the Settings
     load, the toggle's own save), and a stamp that ran before the reveal
     is a stamp on an element that was not there yet. */
  window._stampVenueGoLiveLink = stamp;
})();

/* What is still outstanding if this venue stops hand-booking.
 *
 * Read from the same function the sender reads
 * (`venue_lineup.mode_flip_impact`), so what the venue is told here and
 * what goes out afterwards cannot disagree -- the pairing Finalize's
 * confirmation already uses. Returns null when it cannot be read: this
 * is a courtesy before a reversible change, so a failed lookup must not
 * be able to block the toggle.
 */
async function _modeFlipImpact(vid) {
  try {
    const res = await fetch(
      `/api/venues/${vid}/lineup/mode-flip-impact`, { credentials: 'include' });
    if (!res.ok) return null;
    return await res.json();
  } catch (e) { return null; }
}

/* Ask before leaving hand-booking, and only when there is something to
 * ask about.
 *
 * 2026-11-23, the owner: *"3, yes that sounds good"* -- to keeping the
 * availability rows and telling the artists. This is the "ask" half.
 * Nothing is deleted either way, so the question is not "are you sure"
 * in the destructive sense; it is "these N acts are waiting on you, and
 * they are about to be told to book it themselves instead."
 *
 * Resolves true to go ahead, false to leave the mode alone. Returns the
 * promise so the handler can await it: gf-modals keeps the dialog open
 * for a handler that returns one, and this one owns its own close by
 * resolving (see the "async modal handler owns the close" rule -- a
 * forgotten resolve reads as a dead button).
 */
function _confirmLeavingHandBooking(impact) {
  const acts = (impact && impact.act_count) || 0;
  if (!acts) return Promise.resolve(true);   // nobody waiting: just do it
  const dates = impact.date_count || 0;
  const picked = impact.picked_count || 0;
  const names = (impact.acts || []).slice(0, 4)
    .map(a => a.artist_name).filter(Boolean).join(', ');
  const more = Math.max(0, acts - 4);

  let msg = `${acts} ${acts === 1 ? 'act has' : 'acts have'} told you they `
    + `can play ${dates} of your ${dates === 1 ? 'date' : 'dates'}`
    + (names ? ` (${names}${more ? ` and ${more} more` : ''})` : '')
    + '. ';
  if (picked) {
    msg += `You have already picked ${picked} of `
      + `${picked === 1 ? 'them' : 'those'}, and no offer has gone out yet. `;
  }
  msg += 'Switching to direct bookings means nobody picks a line-up any '
    + 'more, so we will email them that the dates are now theirs to book. '
    + 'Nothing is deleted \u2014 switch back and your list is exactly '
    + 'where you left it.';

  return new Promise(function (resolve) {
    if (typeof window.showConfirm !== 'function') {
      /* No modal layer: ask with what the browser has rather than
         changing the mode silently. */
      let ok = true;
      try { ok = window.confirm(msg); } catch (e) { ok = true; }
      resolve(ok);
      return;
    }
    window.showConfirm(
      'Tell them you now take bookings?', msg,
      function () { resolve(true); },
      function () { resolve(false); },
      { tone: 'warning', size: 'md',
        confirmLabel: 'Switch and tell them',
        cancelLabel: 'Keep booking my own line-up' }
    );
  });
}

// The server normalizes whatever arrives, so a typo here cannot store a
// value that reads as neither mode.
async function saveVenueBookingMode() {
  if (!window._emailNotifLoaded) return;
  const vid = window.venueId || new URLSearchParams(window.location.search).get('venue_id');
  if (!vid) return;
  const el = _el('venue_books_own_lineup');
  if (!el) return;
  /* Only on the way OUT of hand-booking. Turning it ON creates no
     obligation to anybody and has nothing to warn about. */
  if (!el.checked) {
    const _impact = await _modeFlipImpact(vid);
    const _go = await _confirmLeavingHandBooking(_impact);
    if (!_go) {
      /* Put the tick back. Leaving the box where they clicked would say
         "artists book themselves" about a venue that still hand-books --
         the same reason `saveVenueIsLive` reverts on failure. */
      el.checked = true;
      return;
    }
  }
  try {
    const res = await fetch(`/api/venues/${vid}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({
        booking_mode: el.checked ? 'venue_books' : 'artist_books'
      })
    });
    if (res.ok) {
      _flashSaved();
      // Reveal (or hide) the tab now, not on the next reload. Before this
      // the venue ticked "Book my own line-up", saw "Saved", and had no new
      // screen to go to.
      _revealLineupTab(el.checked);
    } else {
      console.error('Save booking_mode failed:', res.status, await res.text());
    }
  } catch (e) {
    console.error('Error saving booking_mode:', e);
  }
}
window.saveVenueBookingMode = saveVenueBookingMode;

// Venue elects to cover the artist's half of the platform fee. Applies to
// bookings made from here on — the value is snapshotted onto each booking's
// transaction, so toggling this off never changes what an already-booked
// artist was promised.
async function saveVenueAbsorbsArtistFee() {
  if (!window._emailNotifLoaded) return;
  const vid = window.venueId || new URLSearchParams(window.location.search).get('venue_id');
  if (!vid) return;
  const el = _el('venue_absorbs_artist_fee');
  if (!el) return;
  try {
    const res = await fetch(`/api/venues/${vid}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ absorbs_artist_fee: el.checked ? 1 : 0 })
    });
    if (res.ok) {
      _flashSaved();
    } else {
      console.error('Save absorbs_artist_fee failed:', res.status, await res.text());
    }
  } catch (e) {
    console.error('Error saving absorbs_artist_fee:', e);
  }
}
window.saveVenueAbsorbsArtistFee = saveVenueAbsorbsArtistFee;

async function saveVenueEmailNotifications() {
  // Don't save while initial load is populating fields
  if (!window._emailNotifLoaded) return;

  clearTimeout(_emailNotifSaveTimeout);
  _emailNotifSaveTimeout = setTimeout(async () => {
    const vid = window.venueId || new URLSearchParams(window.location.search).get('venue_id');
    if (!vid) return;

    const data = {};
    Object.keys(_NOTIF_ID_MAP).forEach(key => {
      const ids = _NOTIF_ID_MAP[key];

      const toggle      = _el(ids.toggle);
      const valEl       = _el(ids.val);
      const unitEl      = _el(ids.unit);
      const milesEl     = _el(ids.miles);
      const blastAllEl  = _el(ids.blast_all);
      const blastRadEl  = _el(ids.blast_radius);
      const blinkEl     = _el(ids.blink);
      const blinkColEl  = _el(ids.blink_color);
      const waiveFreqEl = _el(ids.waive_frequency);
      const cnpEl       = _el(ids.cancel_notify_preferred);
      const cnaeEl      = _el(ids.cancel_notify_all_enabled);
      const cnarEl      = _el(ids.cancel_notify_all_radius);

      data[key] = {
        enabled:          toggle     ? toggle.checked                     : true,
        time_value:       valEl      ? (parseInt(valEl.value)    || 1)    : 1,
        time_unit:        unitEl     ? unitEl.value                       : 'weeks',
        radius_miles:     milesEl    ? (parseInt(milesEl.value)  || 20)   : null,
        blast_all_enabled: blastAllEl ? blastAllEl.checked                : false,
        blast_all_radius: blastRadEl  ? (parseInt(blastRadEl.value) || 20): 20,
        blink_enabled:    blinkEl    ? blinkEl.checked                    : false,
        blink_color:      blinkColEl ? blinkColEl.value                   : null,
        waive_frequency:  waiveFreqEl ? waiveFreqEl.checked               : true,
        cancel_notify_preferred:   cnpEl  ? cnpEl.checked                 : false,
        cancel_notify_all_enabled: cnaeEl ? cnaeEl.checked                : false,
        cancel_notify_all_radius:  cnarEl ? (parseInt(cnarEl.value) || 20): 20,
      };
    });

    try {
      const response = await fetch(`/api/venues/${vid}/email-notifications`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify(data)
      });

      if (response.ok) {
        // Show save indicator
        _flashSaved();
        // Refresh blink settings then immediately re-render calendar
        try {
          const blinkRes = await fetch(`/api/venues/${vid}/email-notifications`, { credentials: 'include' });
          if (blinkRes.ok) window.venueBlinkSettings = await blinkRes.json();
        } catch (_e) {}
        if (typeof window.renderCalendar === 'function') {
          window.invalidateGigs && window.invalidateGigs();
          await window.renderCalendar();
        }
      } else {
        console.error('Save email notifications failed:', response.status, await response.text());
      }
    } catch (e) {
      console.error('Error saving email notification settings:', e);
    }
  }, 400);
}

async function loadPaymentNotice() {
  const notice = document.getElementById('paymentNotice');
  if (!notice) return;
  
  try {
    const vid = window.venueId || new URLSearchParams(window.location.search).get('venue_id') || 0;
    const response = await fetch(`/api/payment-info?venue_id=${vid}`, { credentials: 'include' });
    if (!response.ok) return;
    const info = await response.json();
    
    if (info.free_trial) {
      notice.style.background = 'rgba(245, 158, 11, 0.1)';
      notice.style.border = '1px solid rgba(245, 158, 11, 0.3)';
      notice.style.color = '#f59e0b';
      notice.innerHTML = '🎟️ <strong>Free Trial Active</strong> — After gig is completed, Venue will pay Artist directly until further notice.';
    } else {
      const dayWord = info.delay_days === 1 ? 'day' : 'days';
      notice.style.background = 'rgba(6, 182, 212, 0.08)';
      notice.style.border = '1px solid rgba(6, 182, 212, 0.2)';
      notice.style.color = 'var(--cyan)';
      notice.innerHTML = `💳 Payments are automatically processed <strong>${info.delay_days} ${dayWord}</strong> after the gig at <strong>${info.processing_time_display}</strong>.`;
    }
    notice.style.display = 'block';
  } catch (e) {
    console.error('Error loading payment notice:', e);
  }
}

// Analytics bubble switching (used by both artist and venue)
/* `switchAnalyticsBubble` lived here and in artist-book-gigs-init.js, two
 * copies of the same function driving ids that no longer exist: the
 * Analytics tab is rendered by `profile-analytics.js` now, which switches
 * its own sections with one delegated handler. Removed rather than left
 * for later -- a global whose every caller is gone is a trap for whoever
 * greps for it next (2026-11-21). */

async function loadVenueAnalytics() {
  /* 2026-11-21: the whole tab is rendered by `profile-analytics.js`, which
   * the artist page shares. What used to be here poked four hard-coded
   * stat ids and built three tables inline -- all from `gig_click` rows
   * only, which is why a venue with 33 profile views saw four zeros.
   *
   * The endpoint still returns the old keys as well, so an older cached
   * copy of this file keeps working through a deploy. */
  const params = new URLSearchParams(window.location.search);
  const venueId = params.get("venue_id");
  const panel = document.getElementById('venueAnalyticsPanel');
  if (!venueId || !panel) return;
  try {
    const res = await fetch(`/api/analytics/stats/venue/${venueId}`,
                            { credentials: 'include' });
    if (!res.ok) {
      panel.innerHTML = '<p style="color:var(--text-muted);'
        + ' font-size:0.85rem;">Analytics are not available right now.</p>';
      return;
    }
    const data = await res.json();
    if (typeof window.gfRenderProfileAnalytics === 'function') {
      window.gfRenderProfileAnalytics(panel, data, 'venue');
    }
  } catch (e) {
    console.error('venue analytics failed:', e);
    panel.innerHTML = '<p style="color:var(--text-muted);'
      + ' font-size:0.85rem;">Analytics could not be loaded.</p>';
  }
}

// Initialize entity users manager (non-blocking)
// Wait longer to ensure venue data is loaded
setTimeout(() => {
  const params = new URLSearchParams(window.location.search);
  const venueId = params.get("venue_id");
  
  if (venueId) {
    // Try to get venue name
    fetch(`/api/venues/${venueId}`, { credentials: 'include' })
      .then(res => {
        if (!res.ok) throw new Error('Not found');
        return res.json();
      })
      .then(venue => {
        // Venue API might return 'name' or 'venue_name'
        const venueName = venue.name || venue.venue_name || 'this venue';
        console.log('✅ Entity Users: Loaded venue data:', venue);
        console.log('✅ Entity Users: Using venue name:', venueName);
        window.entityUsersManager = initEntityUsers('venue', venueId, venueName);
      })
      .catch(err => {
        console.warn('⚠️ Entity Users: Could not load venue name:', err);
        window.entityUsersManager = initEntityUsers('venue', venueId, 'this venue');
      });
  }
}, 500);

/* THE SEARCH ARTISTS TOGGLE IS GONE (2026-12-04). The section moved to
   the My Artists tab as its "Search Artists" sub-tab, and the sub-tab is
   the disclosure now -- the owner: *"It would move here and open below
   the tab. we would remove this section from the top of the Calendar
   page altogether."*

   This handler was an UNGUARDED
   `document.getElementById(...).addEventListener(...)` at module top
   level, so with `#toggleSearchArtists` removed it threw a TypeError on
   every page load and took the rest of this file with it -- the venue
   payment settings below, among much else. Exactly the immediate-deref
   failure CLAUDE.md names: `getElementById(...).x` throws, where a
   `querySelector` result assigned and then guarded merely goes quiet.
   Deleted rather than guarded, because there is nothing left for it to
   toggle. */

// ==========================================
// VENUE PAYMENT SETTINGS (Stripe Connect)
// ==========================================

// Load payment settings when page loads
document.addEventListener('DOMContentLoaded', function() {
  setTimeout(loadVenuePaymentSettings, 300);
});

// === Additional Block (Phase 5 pass 2) ===
// ==========================================
// VENUE TAXES TAB
// ==========================================

function getVenueId() {
  return window.venueId || new URLSearchParams(window.location.search).get('venue_id');
}

async function loadVenueTaxSettings() {
  const vid = getVenueId();
  if (!vid) return;
  try {
    const res = await fetch(`/api/venues/${vid}/tax-settings`, { credentials: 'include' });
    if (!res.ok) return;
    const data = await res.json();
    document.getElementById('requireW9Toggle').checked = !!data.require_w9;
  } catch (e) {}
}

async function saveVenueTaxSettings() {
  const vid = getVenueId();
  if (!vid) return;
  const checked = document.getElementById('requireW9Toggle').checked;
  try {
    const res = await fetch(`/api/venues/${vid}/tax-settings`, {
      method: 'PUT', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ require_w9: checked })
    });
    if (res.ok) {
      const status = document.getElementById('taxSettingsSaveStatus');
      status.style.color = '#22c55e';
      status.textContent = '✓ Saved';
      status.style.opacity = '1';
      setTimeout(() => { status.style.opacity = '0'; }, 2000);
    }
  } catch (e) {}
}

function populateTaxYearDropdown() {
  const sel = document.getElementById('taxYear1099');
  if (!sel || sel.options.length > 1) return;
  const currentYear = new Date().getFullYear();
  const latestYear = currentYear - 1; // 1099s are for the prior year
  sel.innerHTML = '';
  // Start from most recent year down to 2025 (first year of platform)
  for (let y = latestYear; y >= 2025; y--) {
    sel.innerHTML += `<option value="${y}" ${y === latestYear ? 'selected' : ''}>${y}</option>`;
  }
}

// 1099-NEC handlers removed 2026-07-21 along with the Legal/Taxes UI
// section that called them. Stripe (TPSO) issues 1099-Ks directly to
// artists, so venues don't file 1099-NECs for GigsFill-processed
// payments. Backend endpoints in backend/routes/tax.py are still
// registered (auth-gated, no UI entry) for legacy record recovery.

// ── MESSAGE BADGE + RECENT MESSAGES ────────────────────────────────────────
(function() {
  // Show the messages button once page is ready
  const btn = document.getElementById('headerMsgBtn');
  if (btn) btn.style.display = '';

  // Start polling for unread badge — scoped to this venue
  if (typeof startUnreadBadgePolling === 'function') {
    const _p = new URLSearchParams(window.location.search);
    const _vid = _p.get('venue_id');
    startUnreadBadgePolling(30000, _vid ? { venue_id: parseInt(_vid) } : {});
  }
})();

window.showRecentMessages = function() {
  const params = new URLSearchParams(window.location.search);
  const venueId = params.get('venue_id');
  openInboxModal({ side: 'venue', venueId: venueId ? parseInt(venueId) : null });
};


// Every Rate Artist button on this page passes through here: gate it on a
// night that actually happened, then label it for a review that already
// exists.
//
// 2026-11-17, the owner: *"Only artists that have completed a gig should be
// shown the Rate Venue button, and vice versa... Put a gate on it,
// everywhere this button is shown."* Three of this page's four Rate Artist
// surfaces had no gate of their own -- the gig-details slot row, the
// edit-gig artist row, and `_injectVenueActionButtons` -- and each builds its
// button from slot data that says nothing about whether the date has passed.
// Rather than repeat a date comparison in three places and have them drift,
// the gate lives on the one call all of them already make, and it asks the
// server: `/api/reviews/eligibility` answers from `reviews.has_completed_gig`,
// the same function the POST enforces, so the button and the endpoint cannot
// disagree about one pair.
//
// A definite "no" hides the button. An unreadable answer (offline, 5xx)
// leaves it as the caller built it: the POST refuses on its own, and making
// a dropped request erase the Edit Review button for a night a venue really
// did host would be the worse failure.
window._checkAndMarkArtistReviewed = async function(btn, artistId) {
  try {
    const venueId = window.venueId || new URLSearchParams(window.location.search).get('venue_id');
    if (!venueId || !artistId) return;
    try {
      const elig = await fetch('/api/reviews/eligibility?venue_id=' + encodeURIComponent(venueId) +
                               '&artist_id=' + encodeURIComponent(artistId), { credentials: 'include' });
      if (elig.ok) {
        const e = await elig.json();
        if (e && e.eligible === false) { btn.style.display = 'none'; return; }
      }
    } catch(e) { /* unreadable: leave the button as built, the POST still refuses */ }
    const res = await fetch('/api/venues/' + venueId + '/artists/' + artistId + '/review', { credentials: 'include' });
    if (!res.ok) return;
    const data = await res.json();
    if (data.reviewed) {
      btn.textContent = '\u270f\ufe0f Edit Review';
      btn.style.color = '#f59e0b';
      btn.style.borderColor = 'rgba(245,158,11,0.5)';
    }
  } catch(e) { /* silent */ }
};

/* ── ?pitch=<token>: a showcase pitch this venue said yes to ───────────
 *
 * 2026-11-24. The YES button in an artist's pitch email lands here with
 * the token, so the venue arrives knowing which night it agreed to --
 * without it they land on their calendar with no idea, which is the
 * half-loop the owner objected to.
 *
 * It is one screen: the night as the act asked for it, a pay field, and
 * Confirm. It is deliberately NOT a booking: the pitch email carried no
 * pay figure, so the act is sent an offer and agrees the money by
 * accepting it. Same shape the owner chose for Send Offers.
 *
 * Three prerequisites can stand in the way -- payments, tax settings and
 * being live -- and all three are shown as a list with a link each,
 * rather than letting Confirm fail against a gate three files away.
 */
(function () {
  "use strict";
  const params = new URLSearchParams(window.location.search);
  const token = (params.get("pitch") || "").trim();
  let venueId = params.get("venue_id");
  if (!token) return;

  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  /* The token is single-use in spirit: once this has opened, drop it from
     the address bar so a refresh or a bookmark does not re-open a screen
     for a night that is already on the calendar. */
  function dropParam() {
    try {
      const u = new URL(window.location.href);
      u.searchParams.delete("pitch");
      window.history.replaceState({}, "", u.toString());
    } catch (e) { /* older browser: harmless */ }
  }

  function readyList(ready) {
    const bad = (ready || []).filter((r) => !r.done);
    if (!bad.length) return "";
    return '<div style="background:rgba(245,158,11,0.10);border-left:3px solid '
      + '#f59e0b;border-radius:0 8px 8px 0;padding:13px 15px;margin:0 0 15px;">'
      + '<div style="font-weight:700;font-size:0.84rem;color:#fbbf24;'
      + 'margin-bottom:7px;">Finish these first</div>'
      + bad.map((r) =>
        '<div style="font-size:0.84rem;line-height:1.55;margin-bottom:7px;">'
        + '<a href="' + esc(r.url) + '" style="color:#a78bfa;font-weight:600;">'
        + esc(r.title) + '</a> &mdash; <span style="color:#cbd5e1;">'
        + esc(r.why) + "</span></div>").join("")
      + '<div style="font-size:0.78rem;color:#94a3b8;margin-top:4px;">'
      + "Come back to this email when they are done &mdash; the link keeps "
      + "working.</div></div>";
  }

  function facts(p) {
    const bits = [];
    if (p.date) bits.push(["Date", p.date]);
    if (p.start_time || p.end_time)
      bits.push(["Time", (p.start_time || "") + " – " + (p.end_time || "")]);
    if (p.town) bits.push(["Where", p.town]);
    if (p.lineup && p.lineup.artist_type) bits.push(["Type", p.lineup.artist_type]);
    if (p.lineup && p.lineup.band_formats) bits.push(["Lineup", p.lineup.band_formats]);
    if (p.lineup && p.lineup.repertoire) bits.push(["Repertoire", p.lineup.repertoire]);
    return '<table style="width:100%;margin:0 0 15px;font-size:0.88rem;">'
      + bits.map(([k, v]) =>
        '<tr><td style="padding:4px 10px 4px 0;color:#94a3b8;width:92px;">'
        + esc(k) + '</td><td style="padding:4px 0;color:#f3f4f6;font-weight:500;">'
        + esc(v) + "</td></tr>").join("")
      + "</table>";
  }

  function show(p) {
    const ready = p.all_ready;
    const yes = parseInt(p.yes_count, 10) || 0;
    const body =
      '<p style="margin:0 0 14px;font-size:0.92rem;line-height:1.6;color:#cbd5e1;">'
      + "<strong style=\"color:#f3f4f6;\">" + esc(p.artist_name) + "</strong> "
      + "asked about this night and you said yes. Put it on your calendar and "
      + "they will be sent an offer to accept."
      + "</p>"
      + facts(p)
      + (yes ? '<div style="background:rgba(139,92,246,0.12);border-left:3px solid '
          + '#8b5cf6;border-radius:0 8px 8px 0;padding:11px 14px;margin:0 0 15px;'
          + 'font-size:0.84rem;color:#ddd6fe;line-height:1.55;">'
          + yes + (yes === 1 ? " person" : " people")
          + " told them they would come."
          + '<span style="display:block;color:#a78bfa;font-size:0.78rem;'
          + 'margin-top:3px;">Replies, not ticket sales.</span></div>' : "")
      + (p.reply_note
          ? '<div style="font-size:0.84rem;color:#cbd5e1;line-height:1.6;'
            + 'margin:0 0 15px;"><span style="color:#94a3b8;">Your note to '
            + 'them:</span> &ldquo;' + esc(p.reply_note) + '&rdquo;</div>'
          : "")
      + readyList(p.ready)
      + '<div style="margin:0 0 6px;"><label for="pitchPay" style="display:block;'
      + 'font-size:0.74rem;font-weight:700;letter-spacing:0.05em;'
      + 'text-transform:uppercase;color:#94a3b8;margin-bottom:5px;">'
      + "What the night pays</label>"
      + '<input id="pitchPay" type="number" min="0" step="1" inputmode="numeric"'
      + ' placeholder="350"'
      /* Prefilled from the reply page, where the venue already typed it
         (2026-11-24). `agreed_pay` may legitimately be 0 -- a charity
         night is an answer -- so this tests for null, never truthiness. */
      + ' value="' + esc(p.agreed_pay == null ? "" : p.agreed_pay) + '"'
      + ' style="width:100%;box-sizing:border-box;padding:10px 12px;'
      + 'border-radius:8px;background:rgba(255,255,255,0.05);color:#f3f4f6;'
      + 'border:1px solid rgba(255,255,255,0.15);font:inherit;font-size:0.95rem;"'
      + (ready ? "" : " disabled") + "></div>"
      + '<div style="font-size:0.78rem;color:#94a3b8;line-height:1.5;'
      + 'margin:0 0 4px;">'
      + (p.agreed_at
          ? "This is the figure you entered when you said yes, and what "
            + "the act accepts or declines. Change it here if you need to."
          : "The act has not seen a figure yet &mdash; the pitch email did "
            + "not carry one. This is what they accept or decline. "
            + "Enter 0 if it is unpaid.")
      + "</div>"
      + '<div id="pitchErr" style="color:#fca5a5;font-size:0.82rem;'
      + 'min-height:18px;margin-top:5px;"></div>';

    window.showStyledModal(
      "Put this night on your calendar",
      body,
      [
        { text: "Not now", style: "ghost" },
        {
          text: ready ? "Confirm & Offer It" : "Finish setup first",
          style: "primary",
          onClick: ready ? async function () {
            const err = document.getElementById("pitchErr");
            const pay = (document.getElementById("pitchPay") || {}).value;
            if (pay === "" || pay === null || pay === undefined) {
              err.textContent = "Say what the night pays. Enter 0 if unpaid.";
              return false;
            }
            err.textContent = "";
            try {
              const out = await window.apiPostSafe(
                "/api/venues/" + encodeURIComponent(venueId)
                + "/showcase-pitch/" + encodeURIComponent(token) + "/confirm",
                { pay: pay });
              if (window.closeAllModals) window.closeAllModals();
              window.showSuccessModal(
                "On your calendar",
                "<p style=\"margin:0;font-size:0.9rem;line-height:1.6;\">"
                + esc(p.artist_name) + " has been sent an offer for "
                + esc(p.date) + ". It is on your calendar now; they confirm "
                + "by accepting it.</p>");
              setTimeout(function () { window.location.reload(); }, 1400);
              return true;
            } catch (e) {
              err.textContent = (e && e.message)
                || "That did not go through. Try again.";
              return false;
            }
          } : undefined,
        },
      ],
      { size: "md", tone: "" }
    );
  }

  /* After the page's own setup, so this dialog is not fighting the
     calendar's first paint or the onboarding checklist. */
  /* Which venue, when the address bar did not say.
   *
   * 2026-11-24, the owner: *"what happens if user is already signed up on
   * gigsfill? does it take them to login page, then automatically to the
   * gig in question modal?"*
   *
   * A venue whose GigsFill account uses a different address from the one
   * the artist pitched is not matched by `_venue_for_email`, so the reply
   * page offers them a sign-in that lands here with `?pitch=` and no
   * `venue_id`. One venue on the account is unambiguous; several is not,
   * so that asks instead of guessing -- guessing which venue a night
   * belongs to is how the Showcases page served the wrong act's data all
   * day (see `_artist_for_user`).
   */
  async function resolveVenue() {
    if (venueId) return true;
    let mine = [];
    try {
      const r = await window.apiGetSafe("/api/my/venues");
      mine = (r && r.venues) || (Array.isArray(r) ? r : []) || [];
    } catch (e) { mine = []; }
    if (mine.length === 1) {
      /* REDIRECT, rather than carry on here.
       *
       * `venue.create-gigs.js` replaces the whole body with "Missing
       * venue_id parameter" on DOMContentLoaded, and it is loaded before
       * this file, so anything rendered here lands on a wiped page --
       * which is the *"quick flash of 'No venue-id'"* the owner saw.
       * Going to the real URL also means the calendar actually loads, and
       * the dialog opens on a page that works. `replace`, not `assign`,
       * so Back does not return to the broken URL. */
      window.location.replace(
        "/app/venue-create-gigs.html?venue_id=" + encodeURIComponent(mine[0].id)
        + "&pitch=" + encodeURIComponent(token));
      return false;
    }
    dropParam();
    /* The body is already wiped by the time we get here, so put something
       legible back before drawing on it. */
    try {
      if (/Missing venue_id/.test(document.body.textContent || "")) {
        document.body.innerHTML = "";
      }
    } catch (e) { /* nothing to clean */ }
    if (!mine.length) {
      if (window.showErrorModal) {
        window.showErrorModal("No venue on this account",
          "You are signed in, but there is no venue here yet. Set one up and "
          + "the night you said yes to will be waiting.");
      }
      return false;
    }
    window.showStyledModal(
      "Which venue is this night for?",
      '<p style="margin:0 0 12px;font-size:0.9rem;line-height:1.6;">'
      + "You said yes to an act's pitch. Open the venue it belongs to and "
      + "the night is there to confirm.</p>"
      + mine.map(function (v) {
          return '<a href="/app/venue-create-gigs.html?venue_id='
            + encodeURIComponent(v.id) + "&pitch=" + encodeURIComponent(token)
            + '" style="display:block;padding:11px 13px;margin-bottom:8px;'
            + 'border-radius:9px;background:rgba(139,92,246,0.12);'
            + 'border:1px solid rgba(139,92,246,0.4);color:#ddd6fe;'
            + 'text-decoration:none;font-weight:600;">'
            + esc(v.venue_name || v.name || ("Venue " + v.id)) + "</a>";
        }).join(""),
      [{ text: "Cancel", style: "ghost" }], { size: "sm", tone: "" });
    return false;
  }

  async function go() {
    if (!(await resolveVenue())) return;
    window.apiGetSafe(
      "/api/venues/" + encodeURIComponent(venueId)
      + "/showcase-pitch/" + encodeURIComponent(token))
      .then(function (p) {
        dropParam();
        if (p.gig_id) {
          return window.showStyledModal(
            "Already on your calendar",
            '<p style="margin:0;font-size:0.9rem;line-height:1.6;">'
            + "This night is already there, so nothing was created twice. "
            + "Open the date to see where it stands.</p>",
            [{ text: "OK", style: "primary" }], { size: "sm" });
        }
        show(p);
      })
      .catch(function (e) {
        dropParam();
        if (window.showErrorModal) {
          window.showErrorModal("Could not open that",
            (e && e.message) || "That link has expired.");
        }
      });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () {
      setTimeout(go, 400);
    });
  } else {
    setTimeout(go, 400);
  }
})();

/* ── nights this venue said yes to, not yet on the calendar ────────────
 *
 * 2026-11-24, the owner, having signed in from a pitch email and chosen
 * his venue: *"it took me to the calendar and that's it. so, i don't see
 * the gig, or anything."*
 *
 * The `?pitch=` dialog was the ONLY route to an agreed night: a pitch is
 * addressed to an email, so until Confirm nothing tied it to a venue.
 * One dismissed dialog -- or one browser that ate it -- and the night was
 * unreachable, with the artist waiting on an offer that could no longer
 * be sent.
 *
 * So the dialog is no longer the only door. `proposal()` records
 * `claimed_venue_id` the first time a venue opens a pitch, and this reads
 * the standing list on every calendar load. It is deliberately NOT a
 * poller: nothing changes it except this venue's own Confirm, which
 * reloads the page anyway.
 */
(function () {
  "use strict";
  const venueId = new URLSearchParams(window.location.search).get("venue_id");
  const host = document.getElementById("pitchPendingBanner");
  if (!venueId || !host) return;

  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function fmtDate(d) {
    if (!d) return "";
    try {
      return new Date(d + "T00:00:00").toLocaleDateString(undefined, {
        weekday: "short", month: "short", day: "numeric", year: "numeric" });
    } catch (e) { return d; }
  }
  function fmt12(t) {
    const m = /^(\d{1,2}):(\d{2})/.exec(String(t || ""));
    if (!m) return "";
    const h = +m[1], ap = h < 12 ? "AM" : "PM", h12 = (h % 12) || 12;
    return m[2] === "00" ? h12 + " " + ap : h12 + ":" + m[2] + " " + ap;
  }
  function money(v) {
    if (v === null || v === undefined || v === "") return "";
    const n = Number(v);
    if (!isFinite(n)) return "";
    return "$" + (n % 1 === 0 ? String(Math.round(n)) : n.toFixed(2));
  }

  function render(list) {
    if (!list.length) { host.innerHTML = ""; return; }
    host.innerHTML =
      '<div style="background:rgba(16,185,129,0.10);border-left:3px solid '
      + '#10b981;border-radius:0 10px 10px 0;padding:14px 16px;margin:0 0 16px;">'
      + '<div style="font-weight:700;font-size:0.9rem;color:#6ee7b7;'
      + 'margin-bottom:9px;">You said yes to '
      + (list.length === 1 ? "this night" : "these " + list.length + " nights")
      + " — put "
      + (list.length === 1 ? "it" : "them")
      + " on your calendar and the act gets the offer</div>"
      + list.map(function (p) {
          const when = [fmtDate(p.date),
                        [fmt12(p.start_time), fmt12(p.end_time)]
                          .filter(Boolean).join(" – ")]
                       .filter(Boolean).join(" · ");
          const pay = money(p.agreed_pay);
          return '<div style="display:flex;gap:10px;align-items:center;'
            + 'flex-wrap:wrap;padding:7px 0;">'
            + '<div style="flex:1 1 auto;min-width:0;">'
            +   '<div style="font-size:0.9rem;color:#f3f4f6;font-weight:600;">'
            +     esc(p.artist_name) + "</div>"
            +   '<div style="font-size:0.8rem;color:#cbd5e1;">' + esc(when)
            +     (p.town ? " · " + esc(p.town) : "")
            +     (pay ? ' · <span style="color:#6ee7b7;">' + esc(pay)
                         + " agreed</span>" : "")
            +   "</div>"
            + "</div>"
            + '<button type="button" class="pitch-go" data-token="'
            + esc(p.token) + '" style="flex:0 0 auto;'
            + 'background:rgba(16,185,129,0.2);border:1px solid '
            + 'rgba(16,185,129,0.5);color:#6ee7b7;border-radius:8px;'
            + 'padding:8px 14px;font-size:0.84rem;font-weight:600;'
            + 'font:inherit;font-size:0.84rem;font-weight:600;cursor:pointer;">'
            + "Put This Gig on the Calendar</button>"
            + "</div>";
        }).join("")
      + "</div>";
  }

  /* ONE CLICK, no dialog.
   *
   * 2026-11-24, the owner: *"i see the 'put it on the calendar' button...
   * clicking made the page refresh, but no gig on the calendar. So,
   * question is, this button I would think should add the gig with all
   * the details correctly into the venue calendar."*
   *
   * It used to be a link to `?pitch=<token>`, which opened the Confirm
   * dialog -- and that dialog is now redundant: the venue typed the pay,
   * the times and the line-up on the reply page before saying yes, so
   * Confirm re-asked nothing. Worse, it was also the failure: the journal
   * shows the proposal fetched 200 OK and the modal never appeared, twice,
   * on a browser this cannot reproduce. So the button does the work
   * itself. Fewer moving parts, and the thing that was broken is gone
   * rather than debugged.
   *
   * The pay is omitted deliberately: `confirm()` falls back to
   * `agreed_pay`, which is the figure the venue already agreed and the
   * one shown on this row. */
  function wire() {
    Array.prototype.forEach.call(
      host.querySelectorAll(".pitch-go"), function (btn) {
        btn.addEventListener("click", async function () {
          const tok = btn.getAttribute("data-token") || "";
          if (!tok) return;
          btn.disabled = true;
          btn.textContent = "Putting it on\u2026";
          try {
            await window.apiPostSafe(
              "/api/venues/" + encodeURIComponent(venueId)
              + "/showcase-pitch/" + encodeURIComponent(tok) + "/confirm", {});
            /* A full reload, not a redraw: the night has to appear on the
               calendar, the banner has to lose the row, and the gig
               bubbles have to recolour. One reload does all three and
               cannot leave them disagreeing. */
            window.location.reload();
          } catch (e) {
            btn.disabled = false;
            btn.textContent = "Put This Gig on the Calendar";
            if (window.showErrorModal) {
              window.showErrorModal("Could not put it on the calendar",
                (e && e.message) || "Try again in a moment.");
            }
          }
        });
      });
  }

  async function load() {
    try {
      const r = await window.apiGetSafe(
        "/api/venues/" + encodeURIComponent(venueId) + "/showcase-pitches/pending");
      render((r && r.pending) || []);
      wire();
    } catch (e) {
      /* Silent: this is an extra route to something the venue can also
         reach from the email. A failed banner must not shout. */
      host.innerHTML = "";
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", load);
  } else {
    load();
  }
})();
