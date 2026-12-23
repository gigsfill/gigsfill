/* Refresh the page after a save, so the screen agrees with the database.
 *
 * 2026-12-07, the owner: *"do another check on artist and venue pages,
 * that whenever a modal closes, we refresh the page. many times, after
 * doing an action, the modal closes but the calendar doesn't refresh or
 * the activity center doesn't auto update so it looks like nothing
 * happened"* -- then, narrowing it: *"maybe only after user saves or
 * clicks submit on any of the modals."*
 *
 * WHY THIS IS A FETCH WRAPPER AND NOT A MODAL HOOK. Two signals were
 * tried first and neither works:
 *
 *   * "when a modal closes" -- `gf-modals` keeps its stack private, and
 *     the file's own comment counts ~15 one-off inline modals that are
 *     not in it at all, `#gigModal` on the venue calendar among them.
 *     That is the modal most of these actions run in.
 *   * "wrap the api*Safe helpers" -- `gig-modal.js` and `hold-mgmt.js`
 *     use raw `fetch` for every one of their 24 writes, and
 *     `venue.create-gigs.js` for 57 of its 64, so the helpers see a
 *     minority of the traffic.
 *
 *   * and per-handler wiring is ~90 call sites, where the ones that got
 *     missed would be exactly the ones nobody tested.
 *
 * A successful non-GET IS the save. That is one interception point, it
 * cannot miss a handler, and it cannot fire on a failure.
 *
 * WHAT IT WILL NOT DO:
 *   * reload on a FAILED write -- `res.ok` is required, so the error
 *     message the handler just wrote stays on screen. That is the whole
 *     Offer Slot lesson: wiping the only explanation of a refusal is
 *     worse than not refreshing.
 *   * reload on Cancel, Never Mind, or any dialog that writes nothing.
 *   * reload on a background write (see SKIP).
 *   * consume the response -- it reads `res.ok` and nothing else, and
 *     hands the caller the ORIGINAL promise.
 */
(function () {
  'use strict';

  /* Writes that are NOT a person saving something. Each one is here
     because it appeared in a real hour of production traffic doing
     something else entirely. */
  var SKIP = [
    // Fires on nearly every page view.
    /\/api\/analytics\//,
    // Fires when the Payments tab initialises, before anyone touches it.
    /\/setup-intent(\b|$)/,
    // Opening the Activity Center marks rows read, and dismissing one is
    // a user action whose whole point is to stay where you are. A reload
    // there throws away the list position the person is reading from.
    // `mark-all-read` is the same gesture for the whole list and was
    // NOT matched by the `\d+` above -- found by the 2026-12-23 sweep.
    /\/api\/notifications\/(\d+(\/read)?|mark-all-read)$/,
    /\/messages\/read$/,
    // Sending a message re-loads the thread in place. A reload closes
    // the conversation the person is in the middle of having.
    /\/messages$/,

    /* ── responses the UI RENDERS A REPORT FROM ───────────────────────
       These return 200 and the screen then shows what happened -- how
       many offers went, who was skipped and why. Reloading would destroy
       the one summary the venue needs, which is the opposite of the
       complaint this file exists for. They confirm in place and refresh
       when the person closes that confirmation, through
       `window.gfReloadNow()`. */
    /\/lineup\/finalize$/,
    /\/lineup\/ask-dates$/,

    /* ── a panel that saves as you type ───────────────────────────────
       2026-12-23, the owner, of Settings -> PRO Licensing: *"Changing an
       option, we show 'Saved', and the page refreshes and we leave this
       tab. don't refresh the page after save."*

       Every box in that panel auto-saves 600ms after the last keystroke,
       so the reload lands 1.1s after the venue stops typing -- taking the
       focus, and the sub-tab, out from under them mid-form. Nothing on
       the page renders from this write either: the panel wrote its own
       "Saved" and already holds the values. Both the settings PUT and the
       per-PRO upload POST are under this path.

       The warranty checkbox beside them saves through `PUT /api/venues/{id}`,
       which is the shared venue endpoint and cannot be skipped here, so it
       calls `window.gfSuppressReload()` for itself. */
    /\/pro-licenses(\/|$)/,

    /* ── the 2026-12-23 sweep ──────────────────────────────────────────
       The owner, from the artist Payments tab: *"i'm on payments tab,
       click 'band splits' and the page loads but then refreshes
       immediately and goes away ... check everywhere on the site where
       auto-reload happens."*

       `gf-reload-after-save.js` is loaded by TWO pages -- the artist and
       venue calendars -- so the sweep was every non-GET those two pages'
       scripts can make, read one at a time. FOUR shapes turned up, and
       they are the rule to apply to anything added later:

         (a) it fires with nobody pressing SAVE -- on open, or while
             somebody is typing;
         (b) its whole point is to stay where you are;
         (c) the screen renders the RESPONSE, so a reload destroys the
             one thing the write produced;
         (d) it auto-saves inside a panel the person is still working in.

       Everything below is one of those four, verified by reading the
       call site rather than by its URL looking harmless. Writes that
       really are a save are deliberately NOT here: over-skipping brings
       back the complaint this file exists for, where the modal closes
       and nothing on the page changes. */

    // (a) Band Splits OPENS with a POST -- `/splits/start` creates the
    //     member rows the first time. This is the reported bug: the
    //     panel drew, the wrapper counted the open as a save, and 1.1s
    //     later the reload took it away.
    /\/splits\/start$/,
    // (d) and then it auto-saves on every edit inside that panel, the
    //     same shape as PRO Licensing above.
    /\/gigs\/\d+\/splits$/,
    // (b) "forget this member" is pressed from inside the panel, which
    //     redraws itself; (c) the status dropdown re-renders the table
    //     from its own state, so the screen already agrees.
    /\/band-members\/\d+$/,
    /\/payment-status$/,

    // (a)+(c) A checklist task marks itself visited and then NAVIGATES.
    //     A reload races that navigation -- and this is the same
    //     checklist whose popup re-opening was already a complaint.
    /* The slashes inside the character classes are escaped so the
       sweep that reads this list out of the source -- which splits a
       regex literal on `/` -- does not truncate the pattern. Legal
       either way in JS. */
    /\/onboarding\/[^\/]+\/\d+\/[^\/]+\/visit$/,

    // (a) Fires on every keystroke while somebody types a vanity slug.
    /\/api\/vanity\/check$/,

    // (c) Both return something the screen then shows and the person
    //     cannot get back: the NEW calendar-feed URL, and a Stripe link
    //     opened in another tab.
    /\/calendar-feed\/reset$/,
    /\/dashboard-link$/,
    /\/create-connect-account$/,

    // (b)+(d) The My Artists panels: a hidden log line is a toggle whose
    //     point is to stay put, and every note and override there saves
    //     on BLUR -- so the reload lands while the venue is still in the
    //     form, which is exactly the PRO Licensing complaint.
    /\/log\/(hide|unhide)$/,
    /\/artist-notes?\/\d+$/,
    /\/artist-note\/\d+$/,
    /\/venue-note\/\d+$/,
    /\/preferred-artists\/\d+\/override$/
  ];

  /* Long enough that a success toast is readable and a handler's own
     repaint lands first; short enough that it still feels like the page
     answering the click. Batched writes (a loop of offers) collapse into
     one reload because each call resets the timer. */
  var DELAY_MS = 1100;

  var _timer = null;
  var _origFetch = window.fetch;
  if (typeof _origFetch !== 'function') return;

  function _skip(url) {
    for (var i = 0; i < SKIP.length; i++) {
      if (SKIP[i].test(url)) return true;
    }
    return false;
  }

  function _urlOf(input) {
    try {
      if (typeof input === 'string') return input;
      if (input && typeof input.url === 'string') return input.url;   // Request
      return String(input || '');
    } catch (e) { return ''; }
  }

  /* ── a refresh must come back to the tab you were on ───────────────
     2026-12-15, the owner: *"venue page, im on My Artists tab... we have
     site autofresh on and this happens and takes me back to calendar
     page... annoying"*.

     `location.reload()` reloads the CURRENT URL, and `switchTab` never
     writes the tab into it -- the active tab lives only as
     `.tab-content.active` in the DOM. So every refresh landed on
     whichever tab the page opens by default, and on both calendar pages
     that is the calendar. The save worked; it just looked like being
     thrown out of the room.

     Fixed by naming the tab in the URL before reloading rather than by
     refreshing less. The owner's own suggestion was to run the refresh
     only on the calendar page, but the refresh exists because *"the
     modal closes but the calendar doesn't refresh ... so it looks like
     nothing happened"*, and that is just as true of My Artists -- so
     narrowing it would trade this complaint back for the original one.

     The tab NAME is derived from the active panel's id by stripping
     `-tab`, which is the exact inverse of what `switchTab` does
     (`getElementById(tabName + '-tab')`). Deriving it rather than
     keeping a second list is what keeps the two in step -- note
     `#taxes-tab` is reached by `?tab=taxes` and not `?tab=tax`, a
     mismatch that has already produced one dead link, and an inverse of
     the real lookup cannot drift into that. `#lineup-tab` does not
     exist, so the alias can never be read back out of the DOM here.

     `location.replace`, not `assign`: a refresh is not a place you
     navigated to, so it must not add a history entry and leave Back
     pointing at the same screen. Everything else in the query --
     `venue_id` / `artist_id` above all, which these pages abort without
     -- is carried because the URL is built from the current href. Any
     failure falls through to the plain reload it used to do. */
  function _reloadKeepingTab() {
    try {
      var active = document.querySelector('.tab-content.active');
      var id = active && active.id;
      if (id && /-tab$/.test(id)) {
        var name = id.replace(/-tab$/, '');
        var u = new URL(window.location.href);
        if (u.searchParams.get('tab') !== name) {
          u.searchParams.set('tab', name);
          window.location.replace(u.toString());
          return;
        }
      }
    } catch (e) { /* fall through to the plain reload */ }
    window.location.reload();
  }

  function _schedule() {
    if (_timer) clearTimeout(_timer);
    _timer = setTimeout(function () {
      _timer = null;
      try { _reloadKeepingTab(); } catch (e) { /* nothing else to try */ }
    }, DELAY_MS);
  }

  /* For a handler that wants the refresh at a moment of its own -- the
     Finalize confirmation calls this from its Close button, so the venue
     reads the report and the page refreshes when they are done with it. */
  window.gfReloadNow = function () {
    if (_timer) { clearTimeout(_timer); _timer = null; }
    try { _reloadKeepingTab(); } catch (e) {}
  };

  /* Opt out for one call, for a handler that navigates itself or that
     needs the page to stay exactly as it is. */
  window.gfSuppressReload = function () {
    if (_timer) { clearTimeout(_timer); _timer = null; }
  };

  window.fetch = function (input, init) {
    var p = _origFetch.apply(this, arguments);
    try {
      var method = String(
        (init && init.method) ||
        (input && typeof input !== 'string' && input.method) || 'GET'
      ).toUpperCase();
      if (method !== 'GET' && method !== 'HEAD' && !_skip(_urlOf(input))) {
        /* A DERIVED promise, never the returned one: the caller gets `p`
           untouched, so a rejection they handle stays theirs. The
           `.catch` is on this branch alone and exists so a failed write
           -- which must not reload anyway -- cannot surface here as an
           unhandled rejection. */
        p.then(function (res) {
          if (res && res.ok) _schedule();
        }).catch(function () { /* a failure never refreshes */ });
      }
    } catch (e) {
      /* An error in the wrapper must never cost the request itself. */
    }
    return p;
  };
})();
