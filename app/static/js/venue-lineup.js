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
    /* gig_id -> true for the "not heard from" disclosure, which the gig
       modal keeps too (`_awaitingOpen`). Collapsed by default and per
       gig, because on this screen fifty nights are on the board at once
       and one global flag would open every chase list in the month. */
    chaseOpen: {},
    /* The batch-ask picker, collapsed by default -- the board's job is
       still night-by-night picking. */
    askOpen: false,
  };

  /* Same two numbers as the gig modal's roster, deliberately: the owner
   * asked for "same as modal", and a venue that learns the gesture on one
   * screen should not have to relearn it on the other. */
  var FIRST = 20;
  var MORE = 10;

  /* 2026-11-21, the owner: *"Finalize Calendar button, make it have same
   * spacing as Pick button."* Finalize carried no padding of its own and
   * took whatever `.btn-primary` gave it, while every row button set
   * `5px 12px`. Declared once here rather than typed at each button --
   * which is how six different paddings happened in the gig modal. */
  var BTN = 'font-size:0.78rem;padding:5px 12px;';

  /* 2026-11-21, the owner, on the Finalize bar: *"this is lame...highlight
   * the numbers."* The bar is the one place that answers "how much of this
   * have I done", and it was a grey sentence with the figures buried in it.
   * One spelling, so the three numbers cannot end up three sizes. */
  function _num(v) {
    return '<span style="font-size:1.05rem;font-weight:800;'
      + 'color:var(--text,#f1f5f9);">' + v + '</span>';
  }

  function _el(id) { return document.getElementById(id); }
  /* THE SHARED PANEL ACCENT, resolved once for this file.
     `gfLineupRow.PANEL_ACCENT` is the one definition (2026-12-05, the
     owner: *"make them all have them save pleasant color pallette"*);
     this is read by the Draft/Unpublished panel's chrome and by the
     chase disclosure inside each gig card, which take the same blue on
     purpose -- both answer "work nobody has done yet". ONE fallback arm
     in the file, for a stale `gf-lineup-row.js`: a triplet typed twice
     is where a palette drifts. */
  function _accent() {
    try {
      if (window.gfLineupRow && window.gfLineupRow.PANEL_ACCENT) {
        return window.gfLineupRow.PANEL_ACCENT;
      }
    } catch (e) { /* fall through */ }
    return '124, 107, 255';
  }


  function _esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  /* A naive 'YYYY-MM-DD' is venue-local text and must NOT go through
   * `new Date(str)`, which reads it as UTC midnight and renders the
   * previous day for every viewer west of Greenwich. Split it. */
  /* "Fri, Dec 4", through `gfLineupRow.fmtDay` -- the ONE date speller
     for all four summary panels since 2026-12-05 (the owner: *"make the
     dates on all buttons look like 'Fri, Dec 4'"*). There were four
     copies and they disagreed on the year and on the locale, which also
     made the shared date COLUMN a different width in two of the panels.
     The local fallback keeps the same shape and the same local-parts
     rule, because a stale `gf-lineup-row.js` must cost the format, not
     the date. */
  function _fmtDate(ymd) {
    try {
      if (window.gfLineupRow
          && typeof window.gfLineupRow.fmtDay === 'function') {
        return window.gfLineupRow.fmtDay(ymd);
      }
    } catch (e) { /* fall through */ }
    var p = String(ymd == null ? '' : ymd).slice(0, 10).split('-');
    if (p.length !== 3) return String(ymd == null ? '' : ymd);
    var d = new Date(+p[0], +p[1] - 1, +p[2]);
    if (isNaN(d.getTime())) return String(ymd);
    return d.toLocaleDateString('en-US', {
      weekday: 'short', month: 'short', day: 'numeric',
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

  /* The shared row rules (`gf-lineup-row.js`), which the gig bubble's
   * modal calls too.
   *
   * 2026-11-22, the owner: *"im fine with lineup tab and gig bubbles both
   * having functionality on them... just make sure they function the
   * same"*. They had drifted both ways -- this screen knew "Already
   * booked" and "your artist" and the modal did not; the modal had the
   * chase list, the response ordinal and the profile link and this one
   * did not. Both now ask the same module which control a row gets and
   * what it says.
   *
   * Resolved through a function rather than captured at load, because the
   * two files are separate <script> tags with no promised order; and with
   * NO local fallback, because a second copy of these rules is the drift
   * this module was extracted to end.
   */
  function R() {
    if (!window.gfLineupRow) {
      throw new Error('gf-lineup-row.js is not loaded on this page.');
    }
    return window.gfLineupRow;
  }

  /* An act's four axes, escaped for this screen. The ORDER and the
   * Tribute companion name come from the shared speller -- this file's
   * own version dropped `tribute_to`, so an act read "Tribute" here and
   * "Tribute (Petty)" in the modal. */
  function _axes(a) {
    return _esc(R().axes(a));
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
    /* 2026-11-21: this used to fire whenever nobody had marked themselves
       available, which was the common case on a fresh calendar. The board
       now lists every upcoming date, so reaching here means there are no
       upcoming dates AT ALL -- a different sentence entirely. The publish
       note stays, because an unpublished date appears on this board (the
       venue's own screen) but no artist can answer it. */
    return '<p style="color:var(--text-gray);font-size:0.85rem;">'
      + 'No upcoming dates on your calendar. Add gigs and every one of '
      + 'them will appear here, whether or not anybody has answered yet '
      + '&mdash; though artists can only mark themselves available for '
      + '<strong>published</strong> dates.</p>';
  }

  /* Ask the roster about several nights at once.
   *
   * 2026-11-22, the owner, on a night nobody had been asked about: *"this
   * is where we need ability to send this out, or choose multiple new
   * gigs to send out?"*
   *
   * Collapsed, because the board's job is still night-by-night picking
   * and this is a once-in-a-while gesture when a batch of dates goes up.
   * Pre-ticks exactly the gap -- PUBLISHED nights nobody has been asked
   * about -- which was his choice over "everything" (which re-asks acts
   * who already answered and silently loses some to the cooldown) and
   * over nothing pre-ticked (which on a published year is a lot of
   * ticking).
   *
   * Drafts are listed and NOT tickable: an artist cannot see an
   * unpublished date, so `ask_dates` refuses one, and showing them greyed
   * is what tells the venue to publish rather than leaving them wondering
   * where Tuesday went. */
  function _askablePicks() {
    /* Every upcoming night this venue could ask about, with the two
       facts the picker needs. `anyone_asked` is the server's, read off
       the chase list rather than re-derived here. */
    return ((state.avail && state.avail.gigs) || []).map(function (g) {
      var awaiting = g.awaiting || [];
      return {
        gig: g,
        draft: !!g.is_draft,
        /* The chase half, not the raw array: an act that answered
           "can't play" cannot answer again, and `ask_dates` skips it --
           so counting it here promised the venue a reply from somebody
           the email will not even reach. */
        waiting: _chaseCount(g),
        asked: awaiting.some(function (a) { return !!a.anyone_asked; }),
        /* The LONGEST wait among the acts on this night, because the
           date becomes askable again only when it has lapsed for
           somebody. Server-computed hours; null means no wait. */
        waitHours: awaiting.reduce(function (acc, a) {
          var h = (a && a.nudge_again_in_hours);
          if (h == null) return acc;
          h = Number(h);
          if (!isFinite(h) || h <= 0) return acc;
          return (acc == null || h > acc) ? h : acc;
        }, null),
      };
    }).filter(function (r) { return r.draft || r.waiting > 0; });
  }

  function _askPanel() {
    var T = R().TEXT;
    var rows = _askablePicks();
    if (!rows.length) return '';
    var open = state.askOpen === true;
    /* A REAL SITE BUTTON (2026-12-04, the owner: *"make this a bitton and
       capitlaize all words."*). It was a full-width transparent strip
       with a hand-written border, which reads as a header rather than a
       control -- the same complaint he made on 11-23 about Find Artists
       To Add: *"make it a real button, is it blacked out for a reason?
       it still works though, so it is misleading."*

       `btn ghost-outline` is the site's standalone bordered secondary,
       which is what the 12-02 pass mapped every `btn-secondary` on this
       board to. `BTN` stays for the tighter padding the row buttons use
       (11-21: *"make it have same spacing as Pick button"*), and the
       width is no longer 100%: a pill spanning the panel is the strip
       again in button clothing.

       The TOOLTIP is the disclosure's, not the send's: this button opens
       the picker and mails nobody. It carried `askDatesTitle` -- which
       says each act gets an email -- until 2026-12-04.

       BOTH NOTES SIT ABOVE THE STATEMENT, not between the attributes.
       A comment inside the concatenation pushed `class=` past the
       700-character window `test_each_night_is_its_own_card.py` reads an
       open tag with, and the button was reported as carrying no class at
       all. Third time in one day that a comment inside a construct broke
       a matcher -- twice in CSS selector lists, once here. */
    var head = '<button type="button" id="lineupAskToggle" '
      + 'aria-expanded="' + (open ? 'true' : 'false') + '" '
      + 'class="btn ghost-outline" '
      + 'title="' + _esc(T.askDatesOpenTitle || T.askDatesTitle) + '" '
      + 'style="' + BTN + 'font-weight:600;cursor:pointer;">'
      + (open ? '\u25be ' : '\u25b8 ') + _esc(T.askDatesOpenLabel)
      + '</button>';
    if (!open) {
      return '<div style="margin:0 0 10px;">' + head + '</div>';
    }

    var body = rows.map(function (r) {
      var g = r.gig;
      var when = _esc(_fmtDate(g.date))
        + (g.start_time ? ' <span style="color:var(--text-gray);">'
            + _esc(_fmtTime(g.start_time)) + '</span>' : '')
        + (g.title ? ' <span style="color:var(--text-gray);">&middot; '
            + _esc(g.title) + '</span>' : '');
      if (r.draft) {
        return '<label style="display:flex;gap:9px;align-items:center;'
          + 'padding:5px 2px;opacity:0.55;cursor:not-allowed;">'
          + '<input type="checkbox" disabled '
          + 'title="' + _esc(T.draftTitle) + '">'
          + '<span style="font-size:0.8rem;">' + when
          + ' <span style="font-weight:700;font-size:0.66rem;'
          + 'letter-spacing:0.05em;color:var(--warning,#fbbf24);">'
          + 'DRAFT &middot; PUBLISH FIRST</span></span></label>';
      }
      /* Pre-ticked when nobody has been asked about this night, which is
         the gap the venue came here to close. An already-asked night is
         listed and unticked rather than hidden: re-asking after a few
         days is legitimate, and a date missing from the list reads as a
         bug. */
      var pre = r.asked ? '' : ' checked';
      return '<label style="display:flex;gap:9px;align-items:center;'
        + 'padding:5px 2px;cursor:pointer;">'
        + '<input type="checkbox" class="lineup-ask-date" '
        + 'value="' + g.gig_id + '"' + pre + '>'
        + '<span style="font-size:0.8rem;">' + when
        + ' <span style="color:var(--text-gray);font-size:0.72rem;">&middot; '
        /* Title Case, "Artist(s)", and the wait spelled out (2026-12-04,
           the owner: *"already asked, maybe we make this red letters,
           capitalize all words in these phrases, and add how much time
           user has to wait before sending again, 48 hours is default
           time, not sure if we count this down, if so, put correct time
           to wait in here"*). We do count it down -- `_claim_nudge`
           stamps `CURRENT_TIMESTAMP` and the gate compares against
           `NUDGE_COOLDOWN_HOURS` -- and until now no screen said so, so
           "already asked" read as permanent. */
        + r.waiting + ' Artist(s) Could Answer'
        + (r.asked
            ? '</span> <span style="color:var(--danger,#ef4444);'
              + 'font-size:0.72rem;font-weight:700;">&middot; '
              + _esc(T.askedAgainLabel)
              + (R().nudgeAgainText(r.waitHours)
                  ? ' \u00b7 ' + _esc(R().nudgeAgainText(r.waitHours))
                  : '')
              + '</span>'
            : '</span>')
        + '</span></label>';
    }).join('');

    return '<div class="content-card" style="margin:0 0 10px;padding:12px 14px;">'
      + head
      + '<p style="margin:10px 0 6px;font-size:0.76rem;line-height:1.5;'
      /* The owner's own wording, 2026-12-04. The version before it
         explained the mechanism twice -- "not one per date" and
         "nothing is held and nothing is booked" are both true and both
         already said by the button's tooltip, which is where somebody
         who wants the detail looks. "below" matters: the tick-boxes are
         directly under this line. */
      + 'color:var(--text-gray,#94a3b8);">Each of your '
      + '<strong>preferred artists</strong> gets one email listing the '
      + 'dates you tick below so they can mark their availability.</p>'
      + '<div style="margin-bottom:8px;">' + body + '</div>'
      + '<div id="lineupAskStatus" style="font-size:0.75rem;margin:0 0 6px;'
      + 'min-height:1em;"></div>'
      + '<button type="button" id="lineupAskSend" class="btn primary" '
      + 'style="' + BTN + '">' + _esc(T.askDatesLabel) + '</button>'
      + '</div>';
  }

  function _finalizeBar() {
    var n = (state.picks && state.picks.pick_count) || 0;
    var drafts = (state.picks && state.picks.draft_gig_count) || 0;
    /* Total nights with anybody available, which the bar never showed.
       The owner: *"show the number here of total nights available"* -- the
       picked-night count alone says how far along he is without saying how
       far there is to go. */
    var allGigs = (state.avail && state.avail.gigs) || [];
    var openNights = allGigs.length;
    /* NOTHING AT ALL when there is nothing to finalize (2026-12-03, the
       owner: *"this is wrong, nothing to finalize! And 'nothing picked
       yet' is wrong, there are picks! So, maybe we don't need this line
       at all, no real reason to clutter the page, so I say lose it!"*).

       Both halves of his reading were fair. There really was nothing to
       finalize -- Aztec's one pick was finalized and booked days
       earlier, so `pick_count` was 0 and the Finalize button was
       correctly absent -- and the sentence then said *"Nothing picked
       yet"* over a board showing an act on stage. `pick_count` means
       picks still WAITING to be sent, and no wording of that survives
       contact with a screen full of bookings: the same count is "none
       outstanding" to the code and "none at all" to the reader.

       So the bar now says nothing rather than saying it carefully. The
       counts it carried (`openNights`, `withActs`) are on each night's
       own card, where they describe something the venue can act on, and
       the Finalize-is-what-sends warning belongs with the button.

       THE BUTTON CAME BACK ON 2026-12-04, and that is a correction to
       this change rather than a reversal of it. The owner: *"Gig Lineup
       tab, we lost the Finalize Calendar button we had before at the very
       top upper right corner of the page."* Re-reading what he asked for
       on 12-03 -- *"maybe we don't need this LINE at all, no real reason
       to clutter the page"* -- the objection was to the SENTENCE, and
       returning `''` took the button with it. A whole control vanishing
       is not what "lose this line" asked for, and it reads as the screen
       having broken: there is no way to tell a board with nothing to send
       from a board whose send button failed to render.

       So with no picks the button is DRAWN AND DISABLED, with the reason
       in its tooltip -- the same choice as `noMatchWhy` and
       `availability_block`, where the rule is that a refusal which
       explains itself beats a control that disappears. The counts line
       stays gone in both states. */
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
    if (!n) {
      /* Nothing picked: the button alone, right-justified, no panel
         chrome and no sentence. Right-justified because that is where he
         asked for it -- *"at the very top upper right corner"* -- and
         `justify-content:flex-end` is what puts it there with nothing
         beside it to take the slack.

         `disabled` rather than hidden, and rather than live-and-409ing:
         `finalize` iterates `picks_for_venue`, so pressing it with no
         picks would send nothing and report nothing, which is the dead
         button this whole file keeps correcting. A disabled button also
         dispatches no click, so the delegated handler needs no guard of
         its own. */
      return '<div id="lineupFinalizeBar" style="margin:0 0 14px;'
        + 'display:flex;justify-content:flex-end;">'
        + '<button type="button" id="lineupFinalizeBtn" class="btn primary" '
        + 'disabled title="' + _esc(R().TEXT.finalizeNothingTitle) + '" '
        + 'style="flex-shrink:0;' + BTN + 'opacity:0.45;'
        + 'cursor:not-allowed;">Finalize Calendar</button>'
        + '</div>';
    }
    return '<div id="lineupFinalizeBar" style="margin:0 0 16px;'
      + 'padding:12px 14px;border:1px solid var(--accent,#8b5cf6);'
      + 'border-radius:8px;background:rgba(139,92,246,0.08);">'
      + '<div style="display:flex;flex-wrap:wrap;gap:10px;'
      + 'align-items:center;justify-content:space-between;">'
      /* "N of M nights" rather than the owner's literal *"1 act picked
         across 10 nights"*: one act is not picked across ten nights, and
         the bar is the one thing on this screen a venue checks before
         sending real offers to real artists. This gives him the total he
         asked for AND keeps the sentence true. */
      + '<div style="font-size:0.85rem;min-width:0;line-height:1.5;">'
      + _num(n) + (n === 1 ? ' act picked' : ' acts picked')
      + ' across ' + _num((state.picks.gig_count || 0))
      + ' of ' + _num(openNights)
      + ((openNights === 1) ? ' night' : ' nights')
      + '. <span style="color:var(--text-gray);">Nothing has gone out '
      + 'yet.</span></div>'
      /* `btn primary`, TWO classes. 2026-12-02, the owner: *"gig
         line-up tab, the button 'Finalize Calendar', let's make this
         button look like the rest of the site buttons."*

         It said `class="btn-primary"`, hyphenated -- and `.btn-primary`
         is defined in NONE of the seven stylesheets this page loads.
         The site's button is `.btn` plus a modifier (`.btn.primary`,
         `.btn.ghost`), so the hyphenated name matched nothing and the
         button rendered as a bare browser control: no gradient, no
         radius, no hover. It had never looked like a GigsFill button.

         `BTN` stays on it. That padding exists because of the owner's
         2026-11-21 note -- *"Finalize Calendar button, make it have
         same spacing as Pick button"* -- and `.btn`'s own `8px 16px`
         would make it taller than the row buttons beside it again. So
         it takes the site's colour, radius and hover from the class and
         keeps the tighter spacing it was asked for.

         Every other button in this file carried the same undefined
         class and had the same problem. They were left for a separate
         pass and the owner asked for it the same day -- *"gig lineup
         page, make other buttons same as we just changed, unpick, send
         offer etc"* -- so all eight are now on `.btn` plus a modifier.

         The MAPPING preserves the hierarchy the original author chose
         rather than inventing a new one: `btn-primary` -> `btn primary`
         (the gradient), `btn-secondary` -> `btn ghost-outline` (the
         site's standalone bordered secondary, the same one the saved-card
         row and the notes-to-artists dialog use). Each row already has
         exactly one primary -- Pick, or Ask, or Send -- and the
         secondaries beside it are Unpick and the per-act Send Offer. */
      + '<button type="button" id="lineupFinalizeBtn" class="btn primary" '
      + 'title="' + _esc(R().TEXT.finalizeTitle) + '" '
      + 'style="flex-shrink:0;' + BTN + '">Finalize Calendar</button>'
      + '</div>' + warn + _unpicked(openNights) + '</div>';
  }

  /* `gf-lineup-row.js` owns the sentence, and a browser can hold a stale
     copy of it beside a fresh copy of this file -- the reason the
     cache-buster convention exists, and the case `_confirmText` already
     guards for `sendOffersNote`. A missing CONSTANT degrades to a
     fallback string; a missing FUNCTION is a TypeError that would take
     the whole Finalize bar with it, which is worse than the silence this
     sentence exists to end. */
  function _unpickedText(n) {
    try {
      var fn = R().unpickedNote;
      return (typeof fn === 'function') ? (fn(n) || '') : '';
    } catch (e) {
      return '';
    }
  }

  /* What becomes of the nights nobody is picked for -- the question the
     owner asked on 2026-11-30 looking at this bar and the per-night
     button. The sentence is `gfLineupRow.unpickedNote`, so this line,
     the Finalize hover and the confirmation all read one constant.

     Counted against every night with a pick, draft nights included:
     a draft that HAS a pick is already reported on its own line above
     ("still a draft and will be skipped"), and counting it here too
     would describe one night twice in two different ways. */
  function _unpicked(openNights) {
    /* `gigs.length`, the same quantity `_confirmText` subtracts, rather
       than the sibling `gig_count` the sentence beside it prints: if the
       two ever disagreed, the bar and the confirmation would name
       different numbers of nights for one press. */
    var picked = ((state.picks && state.picks.gigs) || []).length;
    var txt = _unpickedText(openNights - picked);
    if (!txt) return '';
    return '<p style="margin:6px 0 0;font-size:0.78rem;'
      + 'color:var(--text-gray,#94a3b8);line-height:1.5;">'
      + _esc(txt) + '</p>';
  }

  function _actRow(gig, a, picked, ord) {
    var T = R().TEXT;
    /* The one fact about the NIGHT the gig modal's roster also feeds in
       (2026-12-03), so an act on a full night gets the sentence about
       the night rather than the one about itself. Derived from what
       this card already has: `open_slots` counts only `status='open'`
       and `booked` is the committed list, so a sum of zero is a legacy
       gig with no slot rows -- not a full one. */
    var _open = parseInt(gig.open_slots, 10) || 0;
    var _bk = ((gig.booked || []).length);
    var st = R().pickState(a, picked, {
      nightFull: (_open + _bk) > 0 && _open === 0
    });
    var slots = st.slots;

    /* 2026-11-21, the owner: *"clicking pick button, user needs which slot
       option...just add the same slot pulldown we use on the gig modal now,
       keep it consistent"*.
       The same three cases the gig modal's roster renders, in the same
       order, because `vl.pick` refuses a multi-slot gig without a `slot_id`
       on purpose -- choosing the slot FOR the venue is the auto-booking it
       asked not to have. Before this the tab POSTed with no slot, caught the
       409 and tried to ask from the error, which could never work:
       `apiPostSafe` throws `new Error(message)` and drops the structured
       detail, so the slot list never arrived. */
    var action;
    if (st.kind === 'booked') {
      /* Named for its slot, through the shared speller -- "Already
         booked" never said WHICH slot on a multi-slot night, the same
         thing that was wrong with the bare Pick button beside it. */
      action = '<span style="flex-shrink:0;font-size:0.72rem;'
        + 'font-weight:700;color:#fca5a5;" '
        + 'title="' + _esc(T.bookedTitle + T.bookedFixRow) + '">'
        + _esc(R().bookedLabelFor(st)) + '</span>';
    } else if (st.kind === 'picked') {
      action = '<button type="button" class="btn ghost-outline lineup-pick-btn" '
        + 'data-gig="' + gig.gig_id + '" data-artist="' + a.artist_id + '" '
        + 'data-action="unpick" '
        + 'style="flex-shrink:0;' + BTN + '">'
        + _esc(T.unpickLabel) + '</button>';
    } else if (st.kind === 'saidno') {
      /* Hollow, like every other status in this column and unlike every
         button in it (CLAUDE.md: filled means pressable). Same label and
         same sentence as the gig modal's roster row and this tab's own
         chase list, from the one constant.

         THIS FEED CANNOT PRODUCE THE STATE TODAY: declines are folded in
         by `roster_for_gig`, and this tab reads
         `get_venue_availability`, which does not call
         `_add_declined_acts`. The arm is here because the terminal
         `else` below draws the PICK DROPDOWN -- so the day declines do
         reach this feed, a refusal would render as a slot selector with
         no options and a live Pick button beside it. A branch that costs
         three lines and removes a silent wrong control is worth more
         than the symmetry of leaving it out. */
      action = '<span style="flex-shrink:0;font-size:0.72rem;'
        + 'font-weight:700;color:#f87171;'
        + 'border:1px solid rgba(248,113,113,0.5);background:transparent;'
        + 'border-radius:999px;padding:2px 9px;white-space:nowrap;" '
        + 'title="' + _esc(T.saidNoTitle) + '">'
        + _esc(T.saidNoLabel) + '</span>';
    } else if (st.kind === 'noslot') {
      /* Say so instead of a Pick button the server would refuse -- the act
         may have answered before the slots were re-typed. Same sentence as
         the modal's, from the same constant.

         Two reasons the list can be empty and they are opposite
         (2026-12-02): nothing here fits this act, or everything that
         fits is already offered to somebody else and `pick` refuses it.
         Reading the second as the first tells a venue its act does not
         suit a night it suits perfectly. */
      var _nsT = st.nightFull ? T.nightFullTitle
        : st.blockedByOffer ? T.promisedTitle : T.noSlotTitle;
      var _nsL = st.nightFull ? T.nightFullLabel
        : st.blockedByOffer ? T.promisedLabel : T.noSlotLabel;
      action = '<span style="flex-shrink:0;font-size:0.72rem;'
        + 'color:var(--text-gray,#94a3b8);" '
        + 'title="' + _esc(_nsT) + '">' + _esc(_nsL) + '</span>';
    } else {
      /* The dropdown -- drawn for a single matching slot too on a
         multi-slot night, so the control names the slot it is about. */
      var opts = slots.map(function (sl) {
        return '<option value="' + (parseInt(sl.slot_id, 10) || 0) + '">'
          + _esc(R().slotLabel(sl)) + '</option>';
      }).join('');
      action = '<div style="display:flex;gap:6px;align-items:center;'
        + 'flex-shrink:0;">'
        + '<select class="lineup-slot-select" '
        + 'id="lineupSlot_' + gig.gig_id + '_' + a.artist_id + '" '
        + 'style="background:rgba(255,255,255,0.06);'
        + 'border:1px solid var(--border,#334155);border-radius:6px;'
        + 'color:var(--text,#e2e8f0);font-size:0.74rem;padding:4px 6px;'
        + 'color-scheme:dark;">' + opts + '</select>'
        + '<button type="button" class="btn primary lineup-pick-btn" '
        + 'data-gig="' + gig.gig_id + '" data-artist="' + a.artist_id + '" '
        + 'data-action="pick" '
        + 'data-slot-from="lineupSlot_' + gig.gig_id + '_' + a.artist_id + '" '
        + 'title="' + _esc(T.pickChooseTitle) + '" '
        + 'style="flex-shrink:0;' + BTN + '">'
        + _esc(T.pickLabel) + '</button>'
        + '</div>';
    }

    var badge = '';
    if (st.kind === 'picked') {
      badge = '<span style="margin-left:8px;font-size:0.7rem;'
        + 'font-weight:700;letter-spacing:0.04em;'
        + 'color:var(--accent,#8b5cf6);">' + _esc(T.pickedBadge) + '</span>';
    } else if (a.is_preferred) {
      badge = '<span style="margin-left:8px;font-size:0.7rem;'
        + 'color:var(--text-gray);">' + _esc(T.preferredLabel) + '</span>';
    }

    /* "#3 · responded Nov 20" -- which the modal's roster has shown since
       2026-11-21 and this screen did not, so the one question the owner
       asked it ("who responded first") was answerable on one surface
       only. Computed across the whole night's answers by the shared
       `responseOrder`, NOT from this row's position: a picked act is
       hoisted to the top whatever time it answered, and must still say it
       was seventh. `formatUTC` because `gig_waitlist.created_at` is
       SQLite's CURRENT_TIMESTAMP -- UTC, hours ahead of every US venue --
       and guarded by typeof so a page without timezone-utils.js loses the
       clock rather than the ordinal. */
    var resp = '';
    if (ord) {
      var when = (typeof formatUTC === 'function' && R().declaredAt(a))
        ? formatUTC(R().declaredAt(a), 'short') : '';
      resp = '<div style="font-size:0.68rem;color:var(--text-gray,#94a3b8);'
        + 'margin-top:2px;" title="' + _esc(R().ordinalTitle(ord)) + '">#'
        + ord + (when ? ' &middot; responded ' + _esc(when)
                      : ' to respond') + '</div>';
    }

    var where = R().where(a);
    /* 2026-12-03, the owner: *"maybe outline the artist that is booked
       in Red so it stands out more too"*. `.calendar .gig.booked`'s own
       pair, the same red the card's left bar and the slot chips use, so
       one night reads the same way wherever it is drawn -- and the same
       declaration the gig modal's roster row carries, since these two
       rows are the one list seen on two screens. Booked outranks picked
       here as it does everywhere: a booking is a fact, a pick a plan. */
    var tint = (st.kind === 'booked')
      ? 'border:1px solid rgba(239,68,68,0.40);background:rgba(239,68,68,0.06);'
      : (st.kind === 'picked')
      ? 'border:1px solid rgba(34,197,94,0.38);background:rgba(34,197,94,0.07);'
      : 'border:1px solid var(--border,#1f2937);background:rgba(255,255,255,0.02);';
    return '<div class="lineup-act" data-gig="' + gig.gig_id + '" '
      + 'data-artist="' + a.artist_id + '" '
      /* The whole row opens the night, so it has to say so: a surface
         that acts on click and does not look like it will is the same
         complaint as a badge shaped like a button, inverted. */
      + 'title="' + _esc(T.openNightTitle) + '" '
      + 'style="display:flex;gap:10px;align-items:center;cursor:pointer;'
      + 'justify-content:space-between;padding:8px 10px;margin-bottom:6px;'
      + 'border-radius:8px;' + tint + '">'
      + '<div style="min-width:0;">'
      + '<div style="font-size:0.86rem;font-weight:600;">'
      /* A link, as on the modal's rows: deciding between two acts means
         looking at them, and this screen made the venue leave to do it. */
      + '<a href="/app/artist-profile.html?artist_id='
      + (parseInt(a.artist_id, 10) || 0) + '" target="_blank" '
      + 'style="color:var(--accent-cyan,#06b6d4);text-decoration:none;">'
      + _esc(a.artist_name) + '</a>' + badge + '</div>'
      + '<div style="font-size:0.75rem;color:var(--text-gray);">'
      + _axes(a)
      + (where ? ' &middot; ' + _esc(where) : '')
      + '</div>' + resp + '</div>'
      + action
      + '</div>';
  }

  /* One act the venue has asked nothing of yet.
   *
   * 2026-11-22. The gig modal has had this since the Ask shipped and this
   * screen had nothing: it could say who answered and never who had not,
   * which is the list a venue chases. Same decisions (`askState`), same
   * sentences (`TEXT`), same two gestures -- only the markup is this
   * screen's, because its buttons are `.btn-*` and its clicks are
   * delegated.
   */
  function _chaseRow(gig, a) {
    var T = R().TEXT;
    var aid = parseInt(a.artist_id, 10) || 0;
    var st = R().askState(a, {
      draft: !!gig.is_draft,
      locallyAsked: R().wasAsked(gig.gig_id, aid),
    });
    var ctrl;
    if (st.kind === 'saidno') {
      /* Answered, and the answer was no. Listed rather than dropped: a
         chase list that silently shrinks makes a venue wonder where
         somebody went, and "they said no" is what it needs while
         deciding who to ask next. */
      ctrl = '<span style="flex-shrink:0;font-size:0.7rem;'
        + 'color:#fca5a5;" title="'
        + _esc(T.saidNoTitle) + '">' + _esc(T.saidNoLabel) + '</span>';
    } else if (st.kind === 'nofit') {
      ctrl = '<span style="flex-shrink:0;font-size:0.7rem;'
        + 'color:var(--text-gray,#94a3b8);" title="'
        + _esc(T.nofitTitle) + '">' + _esc(T.nofitLabel) + '</span>';
    } else if (st.kind === 'draft') {
      ctrl = '<span style="flex-shrink:0;font-size:0.7rem;'
        + 'color:var(--text-gray,#94a3b8);" title="'
        + _esc(T.draftTitle) + '">' + _esc(T.draftLabel) + '</span>';
    } else {
      /* Offer Slot is offered whether or not Ask is: the cooldown
         silences the question and says nothing about handing over a slot.
         Same split as the modal's row, for the same reason. */
      var offer = '';
      if (st.canOffer) {
        var selId = 'lineupChaseSlot_' + gig.gig_id + '_' + aid;
        var sel = '';
        var one = '';
        if (st.slots.length === 1) {
          one = R().slotSentence(st.slots[0]);
        } else {
          sel = '<select class="lineup-chase-slot" id="' + selId + '" '
            + 'style="background:rgba(255,255,255,0.06);'
            + 'border:1px solid var(--border,#334155);border-radius:6px;'
            + 'color:var(--text,#e2e8f0);font-size:0.72rem;padding:3px 5px;'
            + 'color-scheme:dark;">'
            + st.slots.map(function (sl) {
                return '<option value="' + (parseInt(sl.slot_id, 10) || 0)
                  + '">' + _esc(R().slotLabel(sl)) + '</option>';
              }).join('')
            + '</select>';
        }
        offer = sel
          + '<button type="button" class="btn ghost-outline lineup-offer-btn" '
          + 'data-gig="' + gig.gig_id + '" data-artist="' + aid + '" '
          + 'data-name="' + _esc(a.artist_name || '') + '" '
          + 'data-one="' + _esc(one) + '" '
          + (st.slots.length === 1
              ? 'data-slot="' + (parseInt(st.slots[0].slot_id, 10) || 0) + '" '
              : 'data-slot-from="' + selId + '" ')
          + 'title="' + _esc(R().offerTitle(one)) + '" '
          + 'style="flex-shrink:0;' + BTN + '">'
          + _esc(T.offerLabel) + '</button>';
      } else if (st.blockedByOffer) {
        /* Not nothing. The button vanishing on its own is the shape a
           dead button has, and the venue has just pressed Send -- so the
           row says what happened and that Ask is still worth pressing. */
        offer = '<span style="flex-shrink:0;font-size:0.68rem;'
          + 'color:var(--text-gray,#94a3b8);max-width:220px;" '
          + 'title="' + _esc(T.promisedTitle) + '">'
          + _esc(T.promisedNote) + '</span>';
      }
      var ask;
      if (st.kind === 'ask') {
        ask = '<button type="button" class="btn primary lineup-ask-btn" '
          + 'data-gig="' + gig.gig_id + '" data-artist="' + aid + '" '
          + 'title="' + _esc(T.askTitle) + '" '
          + 'style="flex-shrink:0;' + BTN + '">'
          + _esc(T.askLabel) + '</button>';
      } else {
        ask = '<span style="flex-shrink:0;font-size:0.7rem;'
          + 'color:var(--text-gray,#94a3b8);"'
          + (st.kind === 'asked'
              ? ' title="' + _esc(T.askedTitle) + '">' + _esc(T.askedLabel)
              : '>' + _esc(T.waitingLabel))
          + '</span>';
      }
      ctrl = '<div style="flex-shrink:0;display:flex;gap:6px;'
        + 'align-items:center;">' + offer + ask + '</div>';
    }

    var where = R().where(a);
    /* "New -- never asked", for an act approved after the venue had
       already worked through this night. It looks identical to an act
       that was asked and stayed silent, and those are opposite
       situations: one is a non-answer, the other is a question never
       put. The owner asked for exactly this rather than an automatic
       send. */
    var fresh = R().isNewToList(a)
      ? '<span style="margin-left:8px;padding:1px 7px;border-radius:999px;'
        + 'font-size:0.62rem;font-weight:700;letter-spacing:0.04em;'
        + 'text-transform:uppercase;background:rgba(6,182,212,0.16);'
        + 'border:1px solid rgba(6,182,212,0.45);color:#67e8f9;" '
        + 'title="' + _esc(T.newToListTitle) + '">'
        + _esc(T.newToListLabel) + '</span>'
      : '';
    return '<div style="display:flex;gap:10px;align-items:center;'
      + 'justify-content:space-between;padding:7px 10px;margin-bottom:5px;'
      + 'border-radius:7px;border:1px solid var(--border,#1f2937);'
      + 'background:rgba(255,255,255,0.015);">'
      + '<div style="min-width:0;">'
      + '<a href="/app/artist-profile.html?artist_id=' + aid + '" '
      + 'target="_blank" style="font-size:0.82rem;font-weight:600;'
      + 'color:var(--accent-cyan,#06b6d4);text-decoration:none;">'
      + _esc(a.artist_name) + '</a>' + fresh
      + '<div style="font-size:0.7rem;color:var(--text-gray);">'
      + _axes(a) + (where ? ' &middot; ' + _esc(where) : '')
      + '</div></div>'
      + ctrl + '</div>';
  }

  /* The disclosure, and both of its empty states.
   *
   * Two different empties, because the venue does different things about
   * them: everyone on the preferred list answered (nothing to chase), or
   * there is nobody on that list to chase at all, which is a prompt to go
   * and approve some acts. Drawing nothing for either is what made the
   * owner read a night as having lost its buttons. */
  /* The way OUT of a short chase list: where to add artists.
   *
   * 2026-11-22, the owner: *"we show 'ask an artist', but theres no place
   * to add artists to send invites ...we need all these places a place for
   * user to invite more artists"*. Correct, and the screens that do it
   * were already on this page -- Search Artists is collapsed on the
   * Calendar tab and My Artists is its own tab -- with nothing pointing
   * at either from here.
   *
   * Shown on every chase list, not only the empty one: a venue with two
   * acts on its roster is in the same position as one with none, and
   * finding out only once the list is empty is finding out too late. */
  /* THE THREE BUTTONS, ON ONE LINE AT THE BOTTOM OF THE NIGHT.
   *
   * 2026-12-05, the owner: *"the buttons Search For New Artists and My
   * Artists, should be made into buttons similar to the buttons at the
   * top of the calendar page, not as big though, keep the smaller
   * font, this way user knows these are buttons ... A gig with no
   * picked artists, Dec 9 for Aztec as example, doesn't have the Search
   * For New Artists and My Artists buttons like the others, they
   * probably should for consistency. They won't have Send Offer For this
   * Night, since nobody is chosen though ... And, put these three
   * buttons on the same line at the bottom of each date section."*
   *
   * WHY DEC 9 HAD NEITHER. These two lived INSIDE `_chaseBlock`, and on
   * a night with somebody to chase they were inside the `open ?` arm of
   * its disclosure -- so the only way to reach them was to expand a
   * pulldown about something else. The empty arm rendered them, which is
   * why a night with nobody to chase showed them and a night with
   * somebody did not: the harder state had the worse screen. They are
   * not about the chase list at all (one opens the calendar's artist
   * search, the other the My Artists tab), so they are out of it
   * entirely now and the card has ONE action row.
   *
   * THEY LOOK LIKE BUTTONS because they were two bare words in cyan and
   * grey -- `background:transparent;border:0;padding:0` -- which is a
   * link, not a control. `.vas-btn` at the top of this page is the shape
   * he pointed at: a tinted fill, a 1px edge in the same hue, the label
   * in that hue. Smaller here, as asked (5px/11px against 7px/13px,
   * 0.74rem against 0.78rem), because three of them sit inside a card
   * rather than across the top of a page.
   *
   * SEND OFFER IS LAST AND RIGHT-JUSTIFIED, and only when there is
   * something to send: `finalize` refuses a draft and iterates picks
   * only, so on an unpicked or unpublished night it would be a button
   * that can only fail. `margin-left:auto` is the same mechanism the
   * strip header and the Finalize button use, so the primary action
   * lands where this page has already taught the eye to look.
   */
  function _tintBtn(accent, color) {
    return 'display:inline-flex;align-items:center;gap:6px;'
      + 'padding:5px 11px;border-radius:8px;cursor:pointer;'
      + 'font:inherit;font-size:0.74rem;font-weight:700;'
      + 'letter-spacing:0.01em;white-space:nowrap;'
      + 'background:rgba(' + accent + ',0.10);'
      + 'border:1px solid rgba(' + accent + ',0.42);'
      + 'color:' + color + ';';
  }

  function _actionRow(gig, pickedActs) {
    var T = R().TEXT;
    var send = '';
    if ((pickedActs || []).length && !gig.is_draft) {
      /* The TOOLTIP is where the privacy sentence went (2026-12-05) --
         see `TEXT.sendNightTitle`. It used to be printed beside this
         button on every expanded night, which is a paragraph the venue
         re-reads fifty times a calendar. */
      send = '<button type="button" class="btn primary lineup-send-night" '
        + 'data-gig="' + gig.gig_id + '" '
        + 'title="' + _esc(T.sendNightTitle) + '" '
        + 'style="margin-left:auto;flex-shrink:0;' + BTN + '">'
        + _esc(T.sendNightLabel) + '</button>';
    }
    return '<div style="margin-top:10px;padding-top:9px;'
      + 'border-top:1px solid var(--border,#1f2937);'
      + 'display:flex;gap:8px;flex-wrap:wrap;align-items:center;">'
      + '<button type="button" class="lineup-find-artists" '
      + 'data-gig="' + gig.gig_id + '" '
      + 'title="' + _esc(T.findArtistsTitle) + '" '
      + 'style="' + _tintBtn('6, 182, 212', '#67e8f9') + '">'
      + _esc(T.findArtistsLabel) + '</button>'
      + '<button type="button" class="lineup-manage-roster" '
      + 'title="' + _esc(T.manageRosterTitle) + '" '
      + 'style="' + _tintBtn('148, 163, 184', '#cbd5e1') + '">'
      + _esc(T.manageRosterLabel) + '</button>'
      + send
      + '</div>';
  }


  /* The offers this night already has out, and the way back out of one.
   *
   * 2026-11-24, the owner, on the gig modal: *"the user should now be
   * told they have an offer out to Test Artist New, they have 1 week or
   * whatever was selected to respond, maybe a countdown, how many days
   * left, etc... There should be a revoke offer"*. This tab had the same
   * hole for the same reason -- `source='availability'` -- so it gets the
   * same block rather than a second idea of what an outstanding offer
   * looks like.
   *
   * Answered offers are shown too: a decline is the fact that decides
   * what the venue does next, and the hold panel that used to be the only
   * place showing one does not render for a line-up offer any more.
   */
  function _offersBlock(gig) {
    /* ACCEPTED offers are dropped (2026-12-03). The act list below
       already names every act that is ON this night, by whatever door
       it arrived, and with the slot -- so an "Accepted" line here is
       the same booking said twice, in two colours, which reads as two
       bookings. The gig modal's copy of this block made the same cut on
       the same day; a filter applied to one surface and not its twin is
       how these two came to disagree before. A decline and a no-answer
       stay, because the act list cannot carry them: the act is NOT on
       the night and the venue needs to know it asked. */
    var offers = (gig.offers || []).filter(function (o) {
      return o.state !== 'accepted';
    });
    if (!offers.length) return '';
    var T = R().TEXT;
    var h = '<div style="margin-top:9px;padding:8px 10px;'
      + 'border:1px solid rgba(6,182,212,0.4);'
      + 'background:rgba(6,182,212,0.06);border-radius:7px;">'
      + '<div style="font-size:0.74rem;font-weight:700;color:#22d3ee;" '
      + 'title="' + _esc(T.offerOutTitle) + '">'
      + _esc(T.offerOutHeading) + '</div>';
    offers.forEach(function (o) {
      var slot = o.slot_number
        ? R().slotSentence({ slot_number: o.slot_number,
                             start_time: o.slot_start })
        : '';
      if (o.state === 'out') {
        var urgent = R().offerUrgent(o.hours_left);
        h += '<div style="display:flex;gap:10px;align-items:center;'
          + 'flex-wrap:wrap;padding:5px 0;border-top:1px solid '
          + 'rgba(255,255,255,0.06);">'
          + '<div style="flex:1;min-width:140px;">'
          + '<div style="font-size:0.78rem;font-weight:700;">'
          + _esc(o.artist_name) + '</div>'
          + '<div style="font-size:0.7rem;color:var(--text-gray,#94a3b8);">'
          + (slot ? _esc(slot) + ' \u00b7 ' : '')
          + '<span style="' + (urgent ? 'color:#f87171;font-weight:700;' : '')
          + '">' + _esc(R().fmtRemaining(o.hours_left)) + '</span>'
          + (o.reminder_sent ? ' \u00b7 ' + _esc(T.offerReminderNote) : '')
          + '</div>'
          /* An offer that is out and CANNOT be accepted: the slot it was
             for was booked elsewhere, re-typed, or went with an edit. The
             clock above says 18 hours left and means nothing, which is
             the worst shape this panel can take -- an accurate number
             stating the opposite of the truth. The hourly sweep ends
             these and tells the act, so this is the window before it
             runs, which is exactly when the venue is looking. */
          + (o.picked_unavailable
              ? '<div style="font-size:0.7rem;color:#fca5a5;'
                + 'margin-top:2px;">'
                + _esc(T.offerDeadNote(o.picked_unavailable)) + '</div>'
              : '')
          + '</div>'
          + '<button type="button" class="btn ghost-outline lineup-revoke" '
          + 'data-gig="' + gig.gig_id + '" '
          + 'data-artist="' + (parseInt(o.artist_id, 10) || 0) + '" '
          + 'data-name="' + _esc(o.artist_name) + '" '
          + 'title="' + _esc(T.revokeTitle) + '" '
          + 'style="flex-shrink:0;' + BTN + '">'
          + _esc(T.revokeLabel) + '</button></div>';
        return;
      }
      var label = o.state === 'accepted' ? T.offerAcceptedLabel
        : o.state === 'declined' ? T.offerDeclinedLabel
        : T.offerExpiredLabel;
      var color = o.state === 'accepted' ? '#4ade80' : '#f87171';
      /* The way out of a dead end: after a decline or an expiry neither
         `pick` nor `invite_to_slot` can reach that act for that night.

         `btn ghost-outline`, like Revoke above it. Both of these spelled
         out `background: transparent`, a 1px `var(--border)` edge, a 7px
         radius and `--text-gray` inline -- which is `.btn.ghost-outline`
         re-typed, minus its hover. They sit in the same rows as Unpick
         and Send Offer, so they are the same kind of control and now
         take the same class and the same cyan hover. */
      var again = (o.state === 'declined' || o.state === 'expired')
        ? '<button type="button" class="btn ghost-outline lineup-reopen" '
          + 'data-gig="' + gig.gig_id + '" '
          + 'data-artist="' + (parseInt(o.artist_id, 10) || 0) + '" '
          + 'data-name="' + _esc(o.artist_name) + '" '
          + 'title="' + _esc(T.reopenTitle) + '" '
          + 'style="flex-shrink:0;' + BTN + '">'
          + _esc(T.reopenLabel) + '</button>'
        : '';
      h += '<div style="display:flex;gap:10px;align-items:center;'
        + 'flex-wrap:wrap;padding:4px 0;border-top:1px solid '
        + 'rgba(255,255,255,0.06);opacity:0.85;">'
        + '<div style="flex:1;min-width:140px;font-size:0.76rem;">'
        + _esc(o.artist_name)
        + (slot ? '<span style="color:var(--text-gray,#94a3b8);"> \u00b7 '
                  + _esc(slot) + '</span>' : '')
        + '</div><div style="font-size:0.72rem;font-weight:700;color:'
        + color + ';">' + _esc(label) + '</div>' + again
        /* WHY they said no (2026-12-07), through the one speller the gig
           modal uses -- `gfOfferDeclineNote`. Behind a `typeof` guard
           with a `||` fallback because this is CONCATENATION: a stale
           `gig-modal.js` beside a fresh copy of this file would otherwise
           put the literal word "undefined" on the row. */
        + ((typeof window.gfOfferDeclineNote === 'function')
             ? (window.gfOfferDeclineNote(o) || '') : '')
        + '</div>';
    });
    return h + '</div>';
  }

  /* How many acts this venue could still ask about this night.
   *
   * `gig.awaiting` is NOT that number: it includes the acts that
   * answered "can't play", which `awaiting_reply` returns on purpose
   * (2026-12-02) and which no screen may count as unanswered. Three
   * places asked and all three asked the raw array -- the card's counts
   * line, the chase disclosure's gate, and the multi-date picker, which
   * is where the owner saw it: *"Again, 1 could answer, i believe the
   * artists have already answered."*
   *
   * Reads the same `splitAwaiting` the rows do, so the heading and the
   * number cannot disagree. */
  function _chaseCount(gig) {
    gig = gig || {};
    return R().splitAwaiting(gig.awaiting || [],
                             (gig.available || []).map(function (a) {
                               return a && a.artist_id;
                             })).chase.length;
  }

  function _chaseBlock(gig) {
    /* AN ACT THAT ANSWERED IS NOT SOMEONE YOU HAVE NOT HEARD FROM
       (2026-12-04). `gfLineupRow.splitAwaiting` is the shared rule and
       its comment carries the owner's report; the gig modal reached the
       same answer by filtering on its roster, which this board cannot do
       because `get_venue_availability`'s `available` only ever holds
       `source = 'availability'` rows and so never contains a refusal.

       Split FIRST, so the count, the toggle label and both empty states
       all read the chase half. Deriving them from the unsplit list is
       how "Show The 2 You Have Not Heard From" came to name an act that
       had answered. */
    var _parts = R().splitAwaiting(gig.awaiting || [],
                                   (gig.available || []).map(function (a) {
                                     return a && a.artist_id;
                                   }));
    var list = _parts.chase;
    var saidNo = _parts.saidNo;
    var answered = (gig.available || []).length + saidNo.length;
    if (!list.length) {
      /* TWO EMPTIES, AND THEY ARE NOT THE SAME NEWS. "Everybody has
         answered" is a limit -- there is nothing left to do here and the
         only way forward is a new relationship. "Nobody is on the list
         yet" is a prompt, and the buttons below it are the answer.

         2026-12-05, the owner, of the first: *"this line should be
         italics and a different lighter red color"*. So it is rose and
         italic -- a statement of a boundary, in the family the refusal
         group uses, at a lighter weight than the refusals themselves
         (#fda4af against #f87171) because it is not itself a refusal.
         The second arm stays grey on purpose: it is an invitation, and
         painting it like a limit would read as "you cannot do this". */
      var why, tone;
      if (answered) {
        why = 'You have heard back from everyone on your preferred list '
          + 'for this date. To reach someone new, approve them as a '
          + 'preferred artist first.';
        tone = 'font-style:italic;color:#fda4af;';
      } else {
        why = 'Nobody is on your preferred list for this date yet \u2014 '
          + 'approve some artists and you can ask them here.';
        tone = 'color:var(--text-gray,#94a3b8);';
      }
      return '<div style="margin-top:9px;padding-top:8px;'
        + 'border-top:1px solid var(--border,#1f2937);font-size:0.72rem;'
        + 'line-height:1.5;">'
        + '<div style="' + tone + '">' + _esc(why) + '</div>'
        + _saidNoGroup(gig, saidNo)
        + '</div>';
    }
    var open = state.chaseOpen[gig.gig_id] === true;
    /* THE PULLDOWN AND ITS CONTENTS, IN ONE COLOUR OF THEIR OWN.
     *
     * 2026-12-05, the owner: *"Same with these pulldowns '\u25be Hide The
     * 1 Artist(s) You Have Not Heard From' and others similar, make this
     * a better color and wrap the contents under these pulldowns in it's
     * own outline color so user can see what the info we are displaying
     * is and why."*
     *
     * Violet, because every other state on this card is already spoken
     * for and a fifth meaning needs a fifth hue: green is picked, cyan is
     * an offer out, red is booked or refused, amber is a draft. It is the
     * Open Gigs panel's accent, and that is a fit rather than a clash --
     * both answer "work nobody has done yet". The toggle was
     * `--text-gray` on `--border`, which is the colour of a disabled
     * control, so the one pulldown on the card looked like the one thing
     * that could not be pressed.
     *
     * The box is what makes it a section rather than loose rows under a
     * button, and `chaseWhy` inside it is the "why" he asked for -- how
     * these acts came to be on this list, which is what decides whether
     * the venue asks or offers.
     */
    /* The SAME blue the four summary panels take, through this file's
       one resolver. A fit and not a coincidence: both answer *"work
       nobody has done yet"* -- up there a night nobody is on, here the
       acts nobody has asked. */
    var VA = _accent();
    return '<div style="margin-top:9px;padding-top:8px;'
      + 'border-top:1px solid var(--border,#1f2937);">'
      + '<button type="button" class="lineup-chase-toggle" '
      + 'data-gig="' + gig.gig_id + '" '
      + 'aria-expanded="' + (open ? 'true' : 'false') + '" '
      + 'style="width:100%;' + BTN + 'font-weight:700;'
      + 'background:rgba(' + VA + ',0.10);'
      + 'border:1px solid rgba(' + VA + ',0.45);'
      + 'border-radius:7px;color:#c4b5fd;cursor:pointer;">'
      + _esc(R().chaseToggleLabel(list, open)) + '</button>'
      + (open
          ? '<div style="margin-top:7px;padding:8px 9px;'
            + 'border:1px solid rgba(' + VA + ',0.32);'
            + 'background:rgba(' + VA + ',0.05);border-radius:7px;">'
            + '<div style="font-size:0.7rem;line-height:1.5;'
            + 'color:#c4b5fd;margin-bottom:7px;">'
            + _esc(R().chaseWhy(list)) + '</div>'
            + list.map(function (a) { return _chaseRow(gig, a); }).join('')
            + '</div>'
          : '')
      /* OUTSIDE the disclosure, deliberately. A refusal hidden behind a
         toggle labelled "you have not heard from" is the report this
         came out of, and the venue has nothing to press on it -- so
         there is nothing to collapse. */
      + _saidNoGroup(gig, saidNo)
      + '</div>';
  }

  /* The acts that ANSWERED, and the answer was no.
   *
   * Its own group rather than a drop, for `awaiting_reply`'s own
   * 2026-12-02 reason: a chase list that silently shrinks makes a venue
   * wonder where somebody went, and a refusal is what the venue wants
   * when it decides who to ask next. On this board there is nowhere else
   * it could appear -- `available` holds only the acts that said yes.
   *
   * Rendered OUTSIDE the chase disclosure, so it is visible whether or
   * not the venue opens the list, and whether or not there is anybody
   * left to chase. A refusal hidden behind a toggle labelled "you have
   * not heard from" is the bug this came out of.
   *
   * The rows are the same `_chaseRow` the chase half uses, so the badge,
   * the axes and the town are spelled once. `askState` already answers
   * `saidno` for these, which is what suppresses Ask -- the Offer Slot
   * control is deliberately LEFT, because a venue that has spoken to the
   * act since is entitled to offer anyway and the row now says plainly
   * what the act answered. */
  function _saidNoGroup(gig, saidNo) {
    if (!saidNo || !saidNo.length) return '';
    /* A BRIGHTER HEADING, AND ITS OWN BOX (2026-12-05, the owner: *"then
       '1 Artist(s) Answered \u2014 Can't Play This Date', these are
       little section headers, let's make them a brighter color so they
       stand out"*).

       `#f87171` is the red this page already prints a declined offer's
       label in (`_offersBlock`), so the two ways a venue learns "no" --
       an act declining an offer it sent, and an act answering the ask --
       read as the same answer. It was `--text-gray`, which is the colour
       of every incidental line on the card, so the one heading that
       changes what the venue does next was the least visible thing in
       the section.

       Boxed for the same reason the chase list is: the rows under a
       heading are a section, and the caption says the part a venue
       cannot see -- that the automatic reminders skip these acts too, so
       nothing further will be sent about this night. */
    var RA = '248, 113, 113';
    return '<div style="margin-top:9px;padding:8px 9px;'
      + 'border:1px solid rgba(' + RA + ',0.30);'
      + 'background:rgba(' + RA + ',0.05);border-radius:7px;">'
      + '<div style="font-size:0.72rem;font-weight:700;'
      + 'letter-spacing:0.02em;color:#f87171;margin-bottom:4px;">'
      + _esc(R().saidNoGroupLabel(saidNo.length)) + '</div>'
      + '<div style="font-size:0.7rem;line-height:1.5;color:#fda4af;'
      + 'margin-bottom:7px;">' + _esc(R().TEXT.saidNoWhy) + '</div>'
      + saidNo.map(function (a) { return _chaseRow(gig, a); }).join('')
      + '</div>';
  }

  /* Send THIS night's picks, without finalizing the month.
   *
   * 2026-11-22. The calendar-wide **Finalize Calendar** above is still
   * the main gesture and is unchanged; this is the same call scoped to
   * one `gig_ids`, so a venue that has settled Friday can send Friday.
   * The gig modal offers the identical button for the identical night --
   * which is the parity the owner asked for, since before this the modal
   * could pick but never send and pointed at this tab instead.
   *
   * Shown only when there is something to send AND the night is
   * publishable: `finalize` refuses a draft, so offering it there would
   * be a button that can only fail. */
  /* A DRAFT'S REASON IT CANNOT SEND. The button itself now lives in
   * `_actionRow` with the other two (2026-12-05), so what is left here
   * is the one case where there is something to send and no way to send
   * it: `finalize` refuses a draft, so offering the control would be a
   * button that can only fail.
   *
   * The privacy sentence that used to sit beside the live button is gone
   * from the screen and is now that button's tooltip -- see
   * `TEXT.sendNightTitle`. It stays in THIS arm, because on a draft there
   * is no button to hover.
   */
  function _sendNightBar(gig, pickedActs) {
    if (!(pickedActs || []).length) return '';
    if (!gig.is_draft) return '';
    return '<div style="margin-top:9px;font-size:0.72rem;'
      + 'color:var(--warning,#fbbf24);line-height:1.5;">'
      + 'Publish this date and you can send its offers. '
      + _esc(R().TEXT.privacyNote) + '</div>';
  }

  /* 0 booked, 1 picked, 2 everybody else. See the sort in `_gigCard`. */
  function _actTier(a, gig, ix) {
    if (R().pickState(a).kind === 'booked') return 0;
    return ix[gig.gig_id + ':' + a.artist_id] ? 1 : 2;
  }

  function _gigCard(gig, ix) {
    var all = gig.available || [];
    /* `available` now carries the acts that are BOOKED on the night as
       well (2026-12-03, the owner: *"show booked acts at the top, then
       list all other artists in order from earliest first"*), unioned in
       server side by `venue_lineup._add_committed_acts` and already
       ordered -- committed first, then picked, then by answer time.
       So the LIST is `all`, and anything counting how many acts said
       they were free has to exclude them, or a night with one
       availability and one booking reads "2 available". */
    /* Through `pickState`, never a local `already_on_this_gig` test:
       that is the restated-rule drift
       `tests/js/the_two_surfaces_function_the_same.js` exists to catch,
       and it was right to catch the first draft of this line. */
    var availableActs = all.filter(function (a) {
      return R().pickState(a).kind !== 'booked';
    });
    var pickedActs = all.filter(function (a) {
      return ix[gig.gig_id + ':' + a.artist_id];
    });
    /* PICKED ACTS AT THE TOP (2026-12-05, the owner: *"When Show Act(s)
       is expanded, make sure Picked acts show at the top."*).
    
       `_add_committed_acts` sorts server side and its second tier IS the
       pick -- but on THIS feed that tier never fires:
       `get_venue_availability` builds its rows without a `picked` key at
       all, so `r.get("picked")` is None for every one of them and the
       whole board collapses to one tier. The gig modal's feed
       (`roster_for_gig`) does set it, which is why only this surface
       showed it.
    
       Sorted here rather than patched there because the pick this board
       draws from is `state.picks` -- a SEPARATE feed
       (`/lineup/picks`, the one `finalize` re-reads) -- and `ix` is
       already what the header chips, `pickState` and the send bar all
       ask. A second answer resolved server side could disagree with the
       tick on the row.
    
       BOOKED STILL OUTRANKS PICKED, through `pickState` rather than a
       restated `already_on_this_gig` test (the drift
       `the_two_surfaces_function_the_same.js` exists to catch). Stable,
       so within each tier the server's answer-time order survives --
       which is what `responseOrder` has printed beside each row since
       11-21, and re-sorting those would make the ordinals read as
       wrong. */
    all = all.slice().sort(function (x, y) {
      return _actTier(x, gig, ix) - _actTier(y, gig, ix);
    });
    /* 2026-11-21, the owner: *"all gigs should show here even if no
       artists have marked available"*. A silent night is now on the board,
       and it must not offer a disclosure that opens onto nothing -- a
       control that does nothing when pressed is worse than no control.
       2026-11-22: it opens onto something now. A night nobody has
       answered still has a CHASE list -- who the venue could ask -- and
       that is the night the venue wants it on most, which is exactly the
       reasoning that put the list behind the modal's empty state a day
       earlier. Gating the disclosure on `available` alone made the Ask
       and Offer Slot buttons unreachable on every silent date, which is
       most of a fresh calendar. */
    /* The chase half only. An act that answered "can't play" is not
       somebody the venue could ask, so counting it here printed
       "Nobody available yet - 2 you could ask" about a night one of the
       two had already refused. */
    var hasChase = _chaseCount(gig) > 0;
    var hasActs = all.length > 0;
    /* ALWAYS openable (2026-11-22). The rule this replaces was "do not
       offer a disclosure that opens onto nothing", which was right when
       the body held only the available acts. It no longer can open onto
       nothing: `_chaseBlock` renders the acts to chase, or the sentence
       saying which kind of empty this is, and `_actionRow` below the
       whole body offers the way to add some (it was `_findArtistsRow`
       inside this block until 2026-12-05).
       The state this was hiding is the one the owner was looking at --
       the owner: *"we need all these places a place for user to invite
       more artists"*. A venue with no approved preferred artists has an
       empty chase list on EVERY night, so gating the disclosure meant
       every date on a new venue's board was a dead row reading "Waiting
       on artists" with no way to act on it. That is precisely the venue
       that needs the door most. */
    var hasRows = true;
    var open = state.expanded[gig.gig_id] === true;
    var shown = Math.min(state.shown[gig.gig_id] || FIRST, all.length);
    var rest = all.length - shown;

    /* Offers already out on this night (2026-11-24). The feed above
       filters `source='availability'`, so `finalize` moving a picked row
       to `source='hold'` took the act off this board -- a night with an
       offer out read as a night nobody had answered, on the one screen
       the venue plans a season from. The owner saw it in the gig modal
       first; this is the same hole in the across-the-calendar view. */
    var offersOut = (gig.offers || []).filter(function (o) {
      return o.state === 'out';
    });
    var offerChips = offersOut.map(function (o) {
      return '<span style="display:inline-block;margin:2px 4px 0 0;'
        + 'padding:1px 8px;border-radius:10px;font-size:0.7rem;'
        + 'font-weight:700;background:rgba(6,182,212,0.14);'
        + 'border:1px solid rgba(6,182,212,0.45);color:#22d3ee;" title="'
        + _esc(R().TEXT.offerOutTitle) + '">\u2709 ' + _esc(o.artist_name)
        + ' \u00b7 ' + _esc(R().fmtRemaining(o.hours_left)) + '</span>';
    }).join('');

    /* WHO IS BOOKED ON THE NIGHT (2026-12-02, the owner: *"dec 5 gig is
       booked. gig lineup tab, this gig should be colored red, so user
       sees its booked, and we should show the artist in a bubble like
       the other pending dates shown, use the red color so we are
       consistent"*).

       A settled night used to arrive here looking exactly like a night
       nobody had answered, because all three of this card's existing
       feeds go quiet once an offer is accepted: `available` filters
       `source='availability'` and a booked act's row is `source='hold'`,
       `offers` reports an accepted offer as `accepted` rather than
       `out`, and `open_slots` is 0. So the card drew the plain grey
       undecided border and the counts line said *"Nobody available yet
       -- nobody on your list to ask -- 0 open slots"* about a date that
       was finished. `gig.booked` is the fourth feed. */
    var bookedActs = gig.booked || [];

    /* RED ONLY WHEN THERE IS NOTHING LEFT TO DECIDE. A night with one
       slot booked and one still open is not done: the edge on this board
       says what wants the venue's attention, so it stays green or cyan
       for the open half while the booked act still gets its red bubble.
       Reddening a part-booked night would say "finished" about a date
       that still needs filling, which is the expensive direction of this
       error -- a venue that believes a night is done stops working on
       it.

       Asked as "somebody is on it AND nothing is open", not as
       `gigs.status === 'booked'`: that column answers yes for a
       single-slot gig with no slot rows and stays `open` while every
       slot sits in `pending_venue_approval`, and a count of open slots
       alone is 0 on a legacy single-slot gig that is wide open. Taken
       together neither mistake is possible -- this cannot redden a night
       nobody is on, and cannot redden a night with a slot still free. */
    /* WHAT STILL NEEDS TO HAPPEN, slot by slot (2026-12-03, the owner:
       *"maybe on this page, we can show all the slots as well, so it's
       easy for user to see gig to gig what still needs to happen"*).

       The card could say how MANY slots were free (`open_slots` is a
       count) and never which ones, and `booked` covers only the taken
       half -- so neither answered the question this tab exists for. The
       feed now sends every non-cancelled slot.

       One line per slot, each naming the act or saying Open, so the
       state is in WORDS and not only in the card's colour; the owner is
       colour-blind and colour is the second cue here (CLAUDE.md). An
       in-flight slot names what it is waiting on, through the same
       `bookedNote` map the bubbles and the gig modal use.

       Drawn on EVERY night that has slot rows, single included
       (2026-12-03, the owner: *"on Dec 5, only 1 slot gig, display the
       bubble on the line in Gig Line-Up tab same as multi slot"*). It
       was gated on `length > 1` for a day on the grounds that a
       single-slot night says the same thing three times; the owner's
       point is the better one -- two nights side by side should read
       the same way, and a venue scanning the month should not have to
       work out which shape it is looking at before it can read the
       line. A night with NO slot rows (the legacy single-slot gig,
       whose slot lives on `gigs`) still draws nothing, there being
       nothing to list. */
    var slotRows = gig.slots || [];
    /* The span across every slot, or the gig's own start when there is
       nothing to span. `_fmtTime` is the one formatter both use, so the
       headline and the strip cannot print a time two ways. */
    var headTime = gig.start_time ? _fmtTime(gig.start_time) : '';
    if (slotRows.length > 1) {
      var _first = slotRows[0].start_time;
      var _last = slotRows[slotRows.length - 1].end_time;
      if (_first && _last) {
        headTime = _fmtTime(_first) + ' \u2013 ' + _fmtTime(_last);
      }
    }
    var slotStrip = '';
    if (slotRows.length) {
      slotStrip = '<div style="margin-top:4px;display:flex;gap:6px;'
        + 'flex-wrap:wrap;">'
        + slotRows.map(function (sl) {
            var taken = !!sl.artist_id && sl.status !== 'open';
            var note = taken ? R().bookedNote(sl.status) : '';
            var who = taken
              ? (sl.artist_name || 'Booked')
              : 'Open';
            /* Red for a slot that is spoken for, amber for one that is
               not: the same two meanings the card's own edge carries,
               so a glance down the strip reads the same way as a glance
               down the left bar. */
            var tint = taken
              ? 'border:1px solid rgba(239,68,68,0.40);'
                + 'background:rgba(239,68,68,0.07);color:#fca5a5;'
              : 'border:1px solid rgba(251,191,36,0.40);'
                + 'background:rgba(251,191,36,0.07);color:#fcd34d;';
            return '<span style="font-size:0.68rem;border-radius:5px;'
              + 'padding:1px 7px;white-space:nowrap;' + tint + '">'
              /* "Slot 1: 7:00 PM &middot; Test Artist New" -- the colon
                 is the owner's (*"Add : after Slot 1 or Slot 2"*), and
                 the interpunct is the one this page already separates
                 date, time and title with. */
              + _esc('Slot ' + sl.slot_number + ':'
                     + (sl.start_time ? ' ' + _fmtTime(sl.start_time) : '')
                     + ' \u00b7 ' + who + (note ? ' (' + note + ')' : ''))
              + '</span>';
          }).join('')
        + '</div>';
    }

    var bookedFull = bookedActs.length > 0 && !(gig.open_slots > 0);

    /* PARTIALLY FILLED is its own state (2026-12-03, the owner: *"Dec 3
       gig is booked but isn't showing as red like Dec 5 gig. probably
       because Slot 1 is still unbooked? ... maybe dec 3, a partially
       booked night can show color yellow, meaning it's partial filled.
       Red means fully booked."*).

       That keeps the reasoning above intact rather than overturning it:
       reddening a part-booked night would still say "finished" about a
       date that needs filling, and the expensive direction of this error
       is the venue that believes a night is done and stops working on
       it. Yellow says somebody is on it AND something remains, which is
       exactly the state, and it outranks picked and offered for the same
       reason `bookedFull` does -- a booking is a fact, a pick is a plan.

       It shares the DRAFT amber, which is a real collision and an
       acceptable one: `is_draft` is tested FIRST in every chain below,
       so a draft keeps the amber it already had, and a draft night can
       barely be part-booked anyway (artists cannot see an unpublished
       date and `finalize` refuses one). Where both are true the word
       DRAFT is printed beside the title and the slot list below says
       which slots are filled -- which is the cue that matters, the
       owner being colour-blind (CLAUDE.md: colour is the SECOND cue). */
    var bookedPartial = bookedActs.length > 0 && gig.open_slots > 0;

    /* The night's own accent. Green once something is picked, so a venue
       scanning a month sees which nights it has decided WITHOUT opening
       any of them -- the whole point of collapsing. Amber for a draft,
       because that is the one pick Finalize will refuse. Red when it is
       booked, which is the calendar's own colour for a booked night
       (`.calendar .gig.booked`, #ef4444 with a #fca5a5 edge) -- the
       owner's *"use the red color so we are consistent"*.

       BOOKED OUTRANKS PICKED AND OFFERED, in the same order the calendar
       resolves its own classes (draft, then booked, then waitlist, then
       offer-out): a booked night may still carry a stale pick row until
       `_sweep_stale_picked_slots` clears it, and a pick is a plan while
       a booking is a fact. */
    var edge = gig.is_draft ? 'var(--warning,#fbbf24)'
             : (bookedFull ? 'rgba(239,68,68,0.8)'
                : (bookedPartial ? 'rgba(251,191,36,0.85)'
                   : (pickedActs.length ? 'rgba(34,197,94,0.8)'
                      : (offersOut.length ? 'rgba(6,182,212,0.8)'
                                          : 'var(--border,#334155)'))));
    /* The same decision at a quarter of the weight, for the border that
       now runs all the way round the card.

       2026-12-02, the owner, on this tab: *"add a separator line in
       between each date so user can easily distinguish between days,
       it's a little crowded now...i like the color bars on the left of
       each date section, maybe use that color to surround each date"*.

       Two values rather than one, because `edge` is tuned to be read as
       a 3px bar against the page. The same alpha stretched round four
       sides reads as a box shouting at you, and fifty of them is worse
       than the crowding it was meant to fix -- so the surround is the
       same hue, much quieter, and the left bar keeps the full strength
       it had. A night with nothing decided stays on `--border`, which is
       simply the ordinary card edge: the colour still means something
       only when there is something to mean. */
    var edgeSoft = gig.is_draft ? 'rgba(251,191,36,0.35)'
                 : (bookedFull ? 'rgba(239,68,68,0.3)'
                    : (bookedPartial ? 'rgba(251,191,36,0.32)'
                       : (pickedActs.length ? 'rgba(34,197,94,0.3)'
                          : (offersOut.length ? 'rgba(6,182,212,0.3)'
                                              : 'var(--border,#334155)'))));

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

    /* THE BOOKED ACTS GET A BUBBLE TOO, in the calendar's red -- *"we
       should show the artist in a bubble like the other pending dates
       shown, use the red color so we are consistent"*. Same shape and
       same weight as the picked and offered chips, because the venue is
       scanning one column of them; only the hue says which state it is.

       The 🎤 is the glyph the calendar's own booked tooltip uses
       (*"🎤 Booked: {name}"*). A taken slot that is NOT a plain booking
       names itself: three of `gig_artists.TAKEN_STATUSES` are still in
       flight and one of those, `pending_venue_approval`, is waiting on
       this very venue -- a red bubble reading only "booked" would hide
       the one thing it has to do. */
    var bookedChips = bookedActs.map(function (b) {
      var note = R().bookedNote(b.slot_status);
      return '<span style="display:inline-block;margin:2px 4px 0 0;'
        + 'padding:1px 8px;border-radius:10px;font-size:0.7rem;'
        + 'font-weight:700;background:rgba(239,68,68,0.14);'
        + 'border:1px solid rgba(239,68,68,0.45);color:#fca5a5;" title="'
        + _esc(R().TEXT.boardBookedTitle) + '">\uD83C\uDFA4 '
        + _esc(b.artist_name)
        + (note ? ' \u00b7 ' + _esc(note) : '') + '</span>';
    }).join('');

    /* "Nobody available yet" rather than "0 available": a zero in a row of
       counts reads as a number the venue should act on, and what it means
       here is that the question has not been answered. */
    /* A SETTLED NIGHT SAYS SO AND NOTHING ELSE. The line below is a list
       of things the venue could still do, and on a booked date every one
       of them is zero -- which is how this card came to read *"Nobody
       available yet \u00b7 nobody on your list to ask \u00b7 0 open
       slots"* about a night with an act on stage. Each clause was true
       and the sentence was the opposite of the truth. The bubbles name
       the acts, so the count only has to say how many. */
    /* A DRAFT SAYS WHAT IT IS, NOT WHAT IT HAS NOT GOT (2026-12-03).
       The owner: *"on the Draft dates we have Amber now, we still show
       'Nobody available yet...' line of data, nobody has seen this so
       this info is worthless."*

       Right, and the reason is worth keeping: every count on that line
       is zero BECAUSE the night is unpublished, so the line reported
       the CONSEQUENCE of the state instead of the state. Branched FIRST,
       ahead of `bookedFull`, because a draft can barely be booked
       (artists cannot see it) and a draft that somehow is, is still
       unpublished -- the thing the venue has to act on.

       It is also now the only place this card says DRAFT in words: the
       chip beside the title went in the same change, at his request.
       The amber edge is the second cue and the owner is colour-blind, so
       this sentence is load-bearing, not decoration. */
    var counts = gig.is_draft
      ? R().TEXT.draftCardLine
      : bookedFull
      ? (R().TEXT.boardBookedLabel
         + (bookedActs.length > 1
             ? ' &middot; ' + bookedActs.length + ' acts' : ''))
      : ((availableActs.length ? availableActs.length + ' available'
                  : (hasChase
                      ? 'Nobody available yet \u00b7 '
                        + _chaseCount(gig)
                        + ' you could ask'
                      : 'Nobody available yet \u00b7 '
                        + 'nobody on your list to ask'))
         /* Booked first, like the bubbles: what is settled, then what is
            in flight, then what is only pencilled in. A part-booked
            night reaches this arm -- it still has an open slot, so the
            rest of the line is about work that remains. */
         + (bookedActs.length
             ? ' &middot; ' + bookedActs.length + ' booked' : '')
         + (pickedActs.length
             ? ' &middot; ' + pickedActs.length + ' picked' : '')
         + (offersOut.length
             ? ' &middot; ' + offersOut.length + ' offer'
               + (offersOut.length === 1 ? '' : 's') + ' out'
             : '')
         + ' &middot; ' + (gig.open_slots || 0) + ' open '
         + ((gig.open_slots === 1) ? 'slot' : 'slots'));

    /* The draft sentence and its action, as one flex row OUTSIDE the
       header button: sentence left taking the slack, button
       right-justified (2026-12-03, the owner: *"the DRAFT lines, the
       button 'Publish This Gig' let's right justify it, now it is under
       the DRAFT GIG text line"*).
    
       Indented to clear the header's own disclosure arrow, so the
       sentence lines up with the date above it rather than with the
       arrow. */
    var draftRow = gig.is_draft
      ? '<div style="display:flex;gap:10px;align-items:center;'
        + 'margin:4px 0 0 25px;">'
        + '<div style="flex:1;min-width:0;font-size:0.75rem;'
        + 'color:#fbbf24;font-weight:600;">' + counts + '</div>'
        + '<button type="button" class="vl-draft-pub" data-gig="'
        + gig.gig_id + '" title="'
        + _esc(R().TEXT.publishOneTitle || '') + '" style="' + BTN
        + 'flex-shrink:0;font-weight:700;color:'
        + R().TEXT.publishOnFill + ';background:'
        + R().TEXT.publishFill + ';border:none;'
        + 'border-radius:7px;cursor:pointer;white-space:nowrap;">'
        + _esc(R().TEXT.publishOne) + '</button></div>'
      : '';

    /* The whole header is the control, not a 10px arrow. Nothing in it is
       a link, so there is no click to fight -- unlike the Show All Gigs
       rows, where the venue and artist cells are anchors. */
    /* A silent night renders the same row as a plain div: same layout, no
       arrow, no hover, nothing to press. */
    var head = (hasRows
        ? '<button type="button" class="lineup-gig-toggle" '
          + 'data-gig="' + gig.gig_id + '" '
          + 'aria-expanded="' + (open ? 'true' : 'false') + '" '
          + 'style="display:flex;width:100%;gap:10px;align-items:flex-start;'
          + 'justify-content:space-between;background:transparent;border:0;'
          + 'padding:0;cursor:pointer;text-align:left;color:inherit;'
          + 'font:inherit;">'
        : '<div class="lineup-gig-quiet" '
          + 'style="display:flex;width:100%;gap:10px;align-items:flex-start;'
          + 'justify-content:space-between;">')
      + '<div style="min-width:0;display:flex;gap:9px;align-items:flex-start;">'
      + '<span aria-hidden="true" style="flex-shrink:0;font-size:0.8rem;'
      + 'line-height:1.5;color:var(--text-gray,#94a3b8);">'
      + (hasRows ? (open ? '\u25be' : '\u25b8') + '</span>'
                 : '\u00b7</span>')
      + '<div style="min-width:0;">'
      + '<div style="font-size:0.9rem;font-weight:700;">'
      + _esc(_fmtDate(gig.date))
      /* 2026-12-03, the owner, of a two-slot night headed "7:00 PM":
         *"7:00 PM is weird, since there are two slots"*. It is the
         night's start and reads as the only set time. With several
         slots the SPAN is the honest headline -- the strip below gives
         each slot its own time -- and a single-slot night keeps the
         plain start it always had. */
      /* Date &middot; time &middot; title. The interpunct before the
         time was a bare space until 2026-12-03 (the owner: *"just add
         a . like we have after the time and before the gig name, keep
         it consistent"*), so the date ran into the time while the
         title was properly separated. */
      + (headTime ? ' <span style="font-weight:500;'
          + 'color:var(--text-gray);">&middot; ' + _esc(headTime)
          + '</span>' : '')
      + (gig.title ? ' <span style="font-weight:500;'
          + 'color:var(--text-gray);">&middot; ' + _esc(gig.title)
          + '</span>' : '')
      /* No DRAFT chip here any more (2026-12-03, the owner: *"remove the
         DRAFT you have to the right of the gig title"*). It was one of
         two places the card said it, and the counts line below now says
         it in a full sentence that also says what to do about it -- so
         the chip was the redundant half, not the load-bearing one. */
      + '</div>'
      /* THE DRAFT LINE AND ITS BUTTON SHARE A ROW, button right
         (2026-12-03, the owner: *"the DRAFT lines, the button 'Publish
         This Gig' let's right justify it, now it is under the DRAFT GIG
         text line"*).
      
         One flex row rather than `justify-content:flex-end` on a second
         line: the sentence left, the action right is the shape of the
         strip header above and the calendar banner he asked these to
         match, and it stops a draft card being a line taller than every
         other card on the board.
      
         The button lives in the header's LEFT column, not the right-hand
         chevron cell -- that cell is `flex-shrink:0` and sized for an
         arrow. */
      /* A DRAFT'S LINE IS NOT IN HERE. It and its Publish button form
         their own row BELOW the header (`draftRow`), because the header
         is a `<button>` on any card with rows and **a button cannot
         nest inside a button** -- the parser closes the outer one, so
         the publish button was hoisted out to the card and everything
         after it (the slot strip, the chips) came with it. Caught by
         asserting the button's parent rather than its mere presence;
         "is it in the markup" passed the whole time.
      
         The same constraint already put Publish All outside the calendar
         banner's headline toggle and made the strip's date lines two
         siblings in a wrapper. Third time, so it is now stated at each
         site. */
      + (gig.is_draft ? ''
          : '<div style="font-size:0.75rem;color:var(--text-gray);">'
            + counts + '</div>')
      + slotStrip
      /* Booked first, then offers out, then picks: settled, then in
         flight, then pencilled in. */
      + (chips || offerChips || bookedChips
          ? '<div style="margin-top:3px;">'
            + bookedChips + offerChips + chips + '</div>'
          : '')
      + '</div></div>'
      + '<span style="flex-shrink:0;font-size:0.72rem;'
      + 'color:var(--text-gray,#94a3b8);white-space:nowrap;">'
      /* Three labels, because the three states are different things to
         do: close it, read who answered, or go and ask somebody. A
         silent night with nobody to ask stays a plain row. */
      /* Four labels, because the four states are different things to do:
         close it, read who answered, ask somebody on the roster, or go
         and put somebody on the roster. The last one used to read
         "Waiting on artists", which described the venue's situation and
         named no action it could take. */
      /* A BOOKED ACT IS AN ACT TO SHOW. Without `bookedActs` in this
         condition a full night read *"Add artists"* -- advice on a date
         nothing can be added to, and the same misstatement the counts
         line above was making two lines away from it. What makes the
         label true is that `available` now carries the booked acts, so
         the disclosure really does open onto them. */
      + (open ? 'Hide'
              : ((hasActs || bookedActs.length) ? 'Show Act(s)'
                 : (hasChase ? 'Ask an artist'
                             : 'Add artists')))
      + '</span>'
      + (hasRows ? '</button>' : '</div>');

    /* Who answered first, across the WHOLE night rather than the page
       shown -- so an act hoisted to the top for being picked still says
       it was seventh. One index per card, not one lookup per row. */
    var ords = R().responseOrder(all);

    var body = '';
    if (open) {
      body = '<div class="lineup-gig-body" style="margin-top:10px;'
        + 'padding-top:10px;border-top:1px solid var(--border,#1f2937);">'
        + all.slice(0, shown).map(function (a) {
            return _actRow(gig, a, ix[gig.gig_id + ':' + a.artist_id],
                           ords.get(R().orderKey(a)));
          }).join('');
      if (rest > 0) {
        body += '<button type="button" class="lineup-more-btn" '
          + 'data-gig="' + gig.gig_id + '" '
          + 'style="width:100%;margin-top:2px;' + BTN
          + 'font-weight:600;background:transparent;'
          + 'border:1px solid var(--border,#334155);border-radius:7px;'
          + 'color:var(--text-gray,#94a3b8);cursor:pointer;">'
          + 'Show ' + Math.min(MORE, rest) + ' more ('
          + rest + ' not shown)</button>';
      }
      /* The chase list and this night's own send, inside the disclosure:
         both are about ONE night, and the modal has had both since
         2026-11-22. A status line of its own per card, because a message
         about Friday must not appear under Saturday. */
      /* `_bookedBlock` is GONE from the body (2026-12-03, the owner:
         *"when we expand date and show acts, don't show the 'Booked'
         line, it's redundant. since you now show the artist row and it
         shows Booked for slot 1 at the top of the list"*).
 
         It was added on 12-02 because a night booked outside the
         line-up left the body with nothing in it but a chase list --
         `available` could not see such an act. That hole is closed at
         the source now: `_add_committed_acts` unions those acts into
         the list itself, sorted first and labelled with their slot. Two
         renderings of one fact, the second of which cannot send or
         change anything, is one too many -- and the one that is only a
         statement is the one to drop.
 
         The HEADER bubbles stay: they are what a venue reads with the
         night collapsed, which is the state it scans a month in. */
      body += _offersBlock(gig);
      /* NO CHASE LIST ON A DRAFT (2026-12-04, the owner: *"what's
         confusing is the DRAFT gigs have the 'Show the 2 you could ask'
         ... But, they can't ask anyone since it's a draft gig, so this
         option should go away, that will help."*)
      
         He is right, and the list was offering the one thing it cannot
         do: `ask_dates` and `nudge_for_availability` both refuse a draft
         -- *"an artist cannot SEE an unpublished date, so the email would
         link them to a gig that does not exist for anybody"* -- so every
         row in it rendered a dead `Publish To Ask` chip where the Ask
         button goes. A disclosure whose entire contents are refusals is
         a control that teaches the venue nothing except that the screen
         is broken.
      
         What replaces it is on the draft row above: the DRAFT GIG
         sentence, its Publish This Gig button, and the Hold Gig
         alternative for inviting one act in particular. */
      /* A DRAFT'S BODY IS EMPTY, and that is the point (2026-12-04).
      
         It briefly carried the two-ways-forward paragraph. The owner
         liked the content and not the placement: *"i like this but it's
         also confusing. can you write this text in the appropriate hover
         text area over Draft and Hold Gig buttons"* -- so the
         explanation moved to the tooltips on the controls it is about,
         where it is read at the moment the choice is made rather than as
         a wall of text on a card.
      
         What is left on a draft card is the DRAFT GIG line and its
         Publish This Gig button, which is his *"the Draft gig is
         basically worthless ... the user can see their gig bubbles on
         the calendar and get an idea of what's coming up."* No chase
         list (nobody can be asked) and no Search For New Artists (the
         search leads to inviting somebody, which a draft cannot do). */
      if (!gig.is_draft) body += _chaseBlock(gig);
      body += _sendNightBar(gig, pickedActs);
      /* THE THREE BUTTONS, LAST AND ON ONE LINE (2026-12-05). Outside
         `_chaseBlock`, which is where two of them used to live -- and on
         a night with somebody to chase they were inside its collapsed
         disclosure, so the only route to the artist search was a
         pulldown about something else. A draft keeps an empty body on
         purpose: its two ways forward are Publish This Gig on the row
         above and Hold Gig, and inviting an act to a date no artist can
         see is the one thing this row offers that a draft cannot do. */
      if (!gig.is_draft) body += _actionRow(gig, pickedActs);
      body += '<div class="lineup-gig-status" data-gig="' + gig.gig_id + '" '
        + 'style="font-size:0.74rem;margin-top:6px;min-height:1em;"></div>';
      body += '</div>';
    }

    /* SURROUNDED, not just edged, and further apart. The separator the
       owner asked for IS this border: once every date is enclosed, a
       rule between two cards is a third line doing the second one's job.
       `margin-bottom` goes 10 -> 16 because a border with nothing around
       it reads as one tall box divided up, rather than a stack of
       nights. `border-radius` is set explicitly so the full border
       follows the card's corners even if `.content-card` ever stops
       rounding them. */
    return '<section class="content-card lineup-gig" '
      + 'data-gig="' + gig.gig_id + '" '
      + 'style="margin-bottom:16px;padding:12px 14px;'
      + 'border:1px solid ' + edgeSoft + ';'
      + 'border-left:3px solid ' + edge + ';'
      + 'border-radius:8px;">'
      + head + draftRow + body + '</section>';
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

  /* The unpublished dates on this board, said once at the top.
   *
   * 2026-12-03, the owner, after creating four recurring nights and one
   * draft: *"i think we need to make the un-published gigs stand out
   * more on Gig Line-Up tab so user can see which gigs are not published
   * yet, so nothing falls in the cracks. now, on calendar page we have a
   * banner at the top which i like."*
   *
   * WHY THE CARD MARKER WAS NOT ENOUGH. A draft card already carries the
   * word DRAFT and an amber edge, but it sits in date order among the
   * published ones -- so on a board with a year of nights on it, finding
   * the unpublished ones means reading every card. The calendar's banner
   * works because it is a COUNT at the top with the dates behind it, and
   * that is what this copies.
   *
   * WHY IT IS NOT THE SAME COMPONENT. `_renderDraftBanner` in
   * `venue.create-gigs.js` owns `#venueDraftBanner`, `#venueDraftList`,
   * `#venueDraftPublishBtn` and the rest -- element ids belong to ONE
   * place on a page (CLAUDE.md, the `#modalOverlay` report), and
   * rendering that markup twice would give this page two nodes for each
   * of those ids, with the wired Publish All handler attached to whichever
   * `getElementById` happened to return. So this is a strip of its own,
   * reading the board's OWN rows, and it deliberately carries no Publish
   * button: publishing is the calendar tab's job and the link below goes
   * there rather than duplicating the action.
   *
   * It reads `state.avail.gigs`, which is the same array the cards are
   * drawn from, so the count and the cards cannot disagree.
   */
  function _draftStrip(gigs) {
    var drafts = (gigs || []).filter(function (g) { return !!g.is_draft; });
    if (!drafts.length) return '';
    var n = drafts.length;
    /* Soonest first, the order the venue will act in. */
    var rows = drafts.slice().sort(function (a, b) {
      return String(a.date || '').localeCompare(String(b.date || ''));
    });
    /* THE PANEL'S CHROME IS THE SHARED BLUE (2026-12-05, the owner:
       *"I prefer the soothing blue color pallette we have for 'Open
       Gigs' section button...make them all have them save pleasant color
       pallette."*). `gfLineupRow.PANEL_ACCENT` is the one definition;
       see its comment for why four chrome colours were buying nothing.

       The DASH stays, and is now the channel that tells this card from
       the other three -- it was the amber doing that, and the owner is
       colour-blind, so the dash and the heading's own word
       ("Unpublished") were already carrying it.

       WHAT KEEPS AMBER: the word DRAFT in the sentence below, because
       that is the colour of a draft BUBBLE on the calendar and of the
       draft edge on this very board. It is a state, not furniture. */
    var A = _accent();
    var list = rows.map(function (g) {
      /* The SPAN, through `gfLineupRow.timeSpan` -- the one speller for
         it since 2026-12-05, shared with the other three panels. The two
         lines it replaces read the GIG's own `start_time` / `end_time`,
         which on a multi-slot night are the first set's start and the
         first set's end, so a two-set evening was announced as finishing
         when its opener did. The board's own card headline already knew
         better and nothing else could reach that answer. */
      var when = R().timeSpan ? R().timeSpan(g) : _fmtTime(g.start_time);
      var gid = parseInt(g.gig_id || g.id, 10) || 0;
      /* TWO SIBLING BUTTONS IN A ROW, not a button inside a button: the
         browser does not nest them and drops one, which is the same
         reason the calendar banner's Publish All sits OUTSIDE its
         headline toggle. The left one opens the gig and takes the
         space; Publish This Gig is right-justified after it. */
      /* THE SHARED GRID (2026-12-05, the owner: *"use Ready To Finalize
         as your guide ... do these fixes on all the buttons"*). Date and
         time are fixed tracks defined once in `venue-banners.css` and
         read by all four panels; nothing here declares a width. The
         inline `min-width:132px` this replaces was one of four pasted
         copies of the same number, which is the drift that stylesheet
         exists to stop. */
      return '<div style="display:flex;gap:10px;align-items:baseline;'
        + 'border-bottom:1px solid rgba(' + A + ',0.18);">'
        + '<button type="button" class="vl-draft-row vb-grid vb-grid-3"'
        + ' data-gig="' + gid + '"'
        + ' title="Open this gig"'
        + ' style="flex:1;min-width:0;padding:5px 0;background:none;'
        + 'border:0;text-align:left;font:inherit;cursor:pointer;'
        + 'color:inherit;">'
        + '<span class="vb-date">' + _esc(_fmtDate(g.date)) + '</span>'
        + '<span class="vb-time">' + _esc(when) + '</span>'
        + '<span class="vb-rest">'
        + (g.title ? '<span class="vb-title">' + _esc(g.title) + '</span>'
                   : '')
        + '</span>'
        + '</button>'
        + '<button type="button" class="vl-draft-pub" data-gig="' + gid + '"'
        + ' title="' + _esc(R().TEXT.publishOneTitle || '') + '"'
        + ' style="' + BTN + 'flex-shrink:0;font-weight:700;color:' + R().TEXT.publishOnFill
        + ';background:' + R().TEXT.publishFill
        + ';border:none;border-radius:7px;'
        + 'cursor:pointer;white-space:nowrap;">'
        + _esc(R().TEXT.publishOne) + '</button>'
        + '</div>';
    }).join('');
    return '<div style="margin:0 0 12px;border-radius:10px;'
      + 'background:rgba(' + A + ',0.07);'
      + 'border:1px dashed rgba(' + A + ',0.55);padding:10px 12px;">'
      /* The heading and Publish All Gigs on one row, the button
         right-justified -- the owner: *"let's add the 'Publish All'
         button right justified, just like we have it on the Calendar
         banner."* Same flex shape that banner uses. */
      + '<div style="display:flex;gap:12px;align-items:center;'
      + 'flex-wrap:wrap;">'
      + '<div style="flex:1;min-width:220px;font-size:0.85rem;'
      + 'font-weight:700;line-height:1.5;color:var(--text,#e2e8f0);">'
      /* `margin-right` rather than another space character (2026-12-04,
         the owner: *"add more space after the number, it's too
         crowded"*). The number is a size and a weight above the words
         beside it, so a single word-space reads as none at all -- and a
         second literal space collapses in HTML.

         THE SPACE CHARACTER STAYS TOO. Dropping it and letting the
         margin do the whole job made `textContent` read
         "1Unpublished Date", which is what a screen reader speaks and
         what every test here matches on. The margin is extra width, not
         a replacement for the word break. */
      + '<span style="color:#a78bfa;font-size:1.02rem;font-weight:800;'
      + 'margin-right:4px;">'
      + n + '</span> Unpublished '
      + (n === 1 ? 'Date' : 'Dates') + ' On This Board &mdash; '
      /* "CANNOT SEE", not "cannot answer" (2026-12-04, the owner:
         *"change text '1 Unpublished Date On This Board — Artists Cannot
         Answer It' to '...Artists Cannot See These Yet'"*).
      
         His wording is the stronger fact and the earlier one in the
         chain. `block_if_draft` gates all four artist doors, so a draft
         is not merely unanswerable -- it is absent from every artist
         calendar, which is why nothing happens on it at all. "Cannot
         answer" invites the reading that the date is up and the button
         is missing. */
      + 'Artists Cannot See '
      + (n === 1 ? 'It' : 'These') + ' Yet'
      + '</div>'
      + '<button type="button" id="lineupPublishAllBtn"'
      + ' title="' + _esc(R().TEXT.publishAllTitle || '') + '"'
      + ' style="' + BTN + 'flex-shrink:0;font-weight:700;color:' + R().TEXT.publishOnFill
      + ';background:' + R().TEXT.publishFill
      + ';border:none;border-radius:7px;'
      + 'cursor:pointer;white-space:nowrap;">'
      + _esc(R().TEXT.publishAll) + '</button>'
      + '</div>'
      /* What a pick on an unpublished night actually does, because that
         is the thing that falls through the cracks: the board lets the
         venue pick one, and `finalize` then skips it. Saying so here is
         cheaper than the venue discovering it at send time. */
      /* The trap, then the way out -- and the way out is now ON this
         screen, so the sentence no longer sends the venue to the
         Calendar tab (2026-12-03, the owner: *"the user can do
         everything in all places so they don't have to click around
         everywhere."*). */
      /* IT SAYS DRAFT (2026-12-04, the owner: *"this text is wrong ...
         Unpublished Gigs the artists can't see it, they are still
         Drafts, right? make this say DRAFT so the user knows these are
         draft gigs and they need to publish them so artists will add
         availability."*)
      
         He is right that the old sentence was wrong, and wrong in the
         expensive direction. It led with *"You can pick for it, but
         Finalize Calendar skips a draft"* -- a true but third-order
         detail about the send step -- while never saying the word DRAFT
         or the first-order fact that no artist can see the date at all.
         A venue reading it would reasonably conclude the night was live
         and only the sending was blocked.
      
         So: what these ARE (drafts), what that costs (invisible, so no
         availability), and what to do (publish, right here). In that
         order, because the order is the venue's own reasoning. The
         Finalize-skips-drafts detail is kept as the last clause rather
         than dropped -- it is the thing that bites at send time -- but
         it no longer leads. */
      + '<div style="font-size:0.76rem;color:var(--text-gray,#94a3b8);'
      + 'margin-top:3px;line-height:1.5;">'
      + (n === 1 ? 'This date is a ' : 'These dates are still ')
      + '<strong style="color:#fbbf24;">DRAFT'
      + (n === 1 ? '' : 'S') + '</strong>'
      + (n === 1 ? ' and is' : ' and are')
      + ' hidden from every artist, so nobody can mark themselves '
      + 'available for '
      + (n === 1 ? 'it' : 'them') + '. Publish '
      + (n === 1 ? 'it' : 'them')
      + ' <span style="color:#86efac;">right here</span> and artists can '
      + 'start adding availability. Until then '
      + (n === 1 ? 'Finalize Calendar skips it' : 'Finalize Calendar skips them')
      + '. Click a date to open the gig.</div>'
      + '<div style="margin-top:8px;max-height:220px;overflow-y:auto;'
      + 'border-top:1px dashed rgba(' + A + ',0.3);padding-top:4px;">'
      + list + '</div>'
      + '</div>';
  }

  function render() {
    var gigs = (state.avail && state.avail.gigs) || [];
    /* THE TOP PANELS FIRST, and outside every early return below.
    
       They live at the top of the CALENDAR, not inside this section, so
       their content does not depend on the board having anything to
       draw. The first version called this at the end of `render` and the
       `!gigs.length` arm returns before it -- so a venue with four
       drafts and nobody available got "Unpublished 1" over a panel that
       opened to nothing, which is the owner's report: *"Unpublished
       button when clicked doesn't open up below ... Ready to Finalize
       does."* The picked panel has its own renderer and was unaffected,
       which is exactly why only one of the two misbehaved.
    
       Also before the `#lineupBody` guard: that element belongs to the
       collapsible section, and the panels must still fill when the
       section is absent or not yet in the DOM. */
    _renderTop(gigs);
    var host = _el('lineupBody');
    if (!host) return;
    if (!gigs.length) {
      host.innerHTML = _emptyState();
      return;
    }
    /* Above the Finalize bar, deliberately: what cannot be sent comes
       before the button that sends. Same ordering argument as
       `venue-picked-banner.js` sitting above the Pending Offers banner --
       what is waiting on the VENUE, then what is in flight. */
    var draftStrip = _draftStrip(gigs);
    var ix = _pickedIndex();
    /* Only the EMPTY state says anything now (2026-12-03, the owner:
       *"lose this text line 'Click a night to see who is available, and
       pick one.', no need"*). A board with nights on it demonstrates
       the gesture: the rows are obviously rows, and every one of them
       now opens its gig on click. An instruction for something the
       screen already shows is the clutter he asked to be rid of.

       The other arm stays, because it is not an instruction -- it is
       the answer to "why is this board empty", and it says the thing a
       venue cannot see from here (that published dates DO reach
       artists). */
    var _withActs = gigs.filter(function (g) {
      return (g.available || []).length > 0;
    }).length;
    var hint = _withActs ? '' : '<p style="margin:0 0 8px;'
      + 'font-size:0.75rem;color:var(--text-gray,#94a3b8);">'
      + 'Nobody has marked themselves available yet. Published dates '
      + 'appear to artists on their calendar.</p>';
    /* Finalize FIRST, which is where the owner asked for it on
       2026-12-04 -- *"at the very top upper right corner of the page"*.
       The drafts strip was put above it the day before on the reasoning
       that what cannot be sent should precede the button that sends;
       his instruction outranks that, and the strip still sits directly
       underneath where it is read before any date is pressed. */
    /* NEITHER BANNER IS IN THE SECTION ANY MORE (2026-12-04, the owner:
       *"then, we can lose the banners under Gig Line-Up all together"*).
    
       Both moved to the three-button strip at the top of the calendar,
       which is where he had just asked for every summary to live. The
       unpublished strip goes there whole -- *"i like this, it has each
       date listed on a row, etc ... plus it has the Publish This Gig and
       Publish All Gigs buttons"* -- and the Finalize Calendar button is
       on the Ready-To-Finalize panel beside the nights it would send.
    
       The FUNCTIONS stay and are still the only renderers of either
       thing; only where their output is written changed. `_renderTop`
       below does that, and the delegated click handler now covers both
       places, which is the part that would otherwise have killed every
       Publish button silently. */
    host.innerHTML = _askPanel() + hint
      + gigs.map(function (g) { return _gigCard(g, ix); }).join('');
  }

  /* The two summaries, written to their panels at the top of the page.
   *
   * `data-gf-count` is what `venue-alert-strip.js` reads for the button
   * above each one. Published here rather than recomputed there because
   * both numbers are predicates this module owns: the drafts count is
   * `_draftStrip`'s own, and the picked count is `picks_for_venue`'s,
   * which `finalize` re-reads -- CLAUDE.md's rule for that feature is
   * that no surface may disagree with the button it points at.
   *
   * Written on EVERY render, including when the count is zero, or a
   * count left over from a busy board keeps a button lit over an empty
   * panel. The panel elements may be absent on an older cached page;
   * that is not an error, there is simply nowhere to put this.
   */
  function _renderTop(gigs) {
    var up = _el('venueUnpublishedPanel');
    if (!up) return;
    gigs = gigs || (state.avail && state.avail.gigs) || [];
    /* `_draftStrip` TAKES THE GIGS. Calling it bare returned '' -- it
       filters its argument, and `undefined || []` is empty -- so the
       panel was blank while the count beside it said 1, and the button
       opened onto nothing. One missing argument, and the only visible
       symptom was a button that looked dead.
    
       The count is read off the SAME list the rows are built from, and
       `_draftStrip`'s own filter is reused rather than restated, so the
       number on the button and the number of rows under it cannot
       disagree. Not `state.picks.draft_gig_count`, which counts drafts
       among PICKED nights only -- a draft nobody is picked for is still
       unpublished and still has to be published before anyone can
       answer it. */
    var drafts = (gigs || []).filter(function (g) { return !!g.is_draft; });
    var html = _draftStrip(gigs);
    up.innerHTML = html;
    /* The count follows what was actually RENDERED. If `_draftStrip`
       ever declines to draw something this filter counted, the button
       must follow the panel -- a lit button over an empty box is the
       failure being fixed here, and it is better to under-report than
       to point at nothing. */
    up.setAttribute('data-gf-count', html ? String(drafts.length) : '0');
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

    /* The slot comes from the row, not from a 409. `data-slot` when only
       one matches, `data-slot-from` when the venue chose from the dropdown.
       Read at CLICK time rather than at render, so changing the select and
       pressing Pick sends what is on screen. */
    var slotId = null;
    if (action === 'pick') {
      if (btn.dataset.slot) {
        slotId = parseInt(btn.dataset.slot, 10) || null;
      } else if (btn.dataset.slotFrom) {
        var sel = _el(btn.dataset.slotFrom);
        slotId = (sel && parseInt(sel.value, 10)) || null;
      }
    }

    btn.disabled = true;
    var was = btn.textContent;
    btn.textContent = (action === 'pick') ? 'Picking…' : 'Removing…';
    try {
      if (action === 'unpick') {
        await window.apiPostSafe(
          '/api/venues/' + state.venueId + '/lineup/unpick',
          {gig_id: gigId, artist_id: artistId});
      } else {
        await _pick(gigId, artistId, slotId);
      }
      await load();
      return;
    } catch (e) {
      /* No slot-asking here any more. The question is asked on the row
         before the POST, so reaching this means something really changed
         underneath -- the slot filled, the gig was cancelled, the act was
         finalized elsewhere. `load()` re-reads so the board stops offering
         whatever just became impossible. */
      _say(_msg(e), 'Could not do that');
      try { await load(); } catch (_e) {}
      return;
    }
  }

  /* gf-modals keeps a dialog OPEN when a button's handler returns a
     Promise, and leaves the closing to the handler -- deliberately, so
     that async validation can fail and let the user retry in place. Every
     async handler on this screen therefore closes its own dialog, first
     thing, before the await: the work it is about to do takes a round trip
     and reports into the card's own status line, so a dialog left sitting
     over the board reads as a dead button. (`tests/test_modal_backdrop.py`
     fails on a file whose only async modal handler closes nothing -- which
     is how this landed in the first place.) */
  function _shutDialog() {
    if (typeof window.closeAllModals === 'function') window.closeAllModals();
  }

  function _cardSay(gigId, msg, color) {
    var el = document.querySelector(
      '.lineup-gig-status[data-gig="' + (parseInt(gigId, 10) || 0) + '"]');
    if (!el) return;
    el.textContent = msg || '';
    el.style.color = color || 'var(--text-gray,#94a3b8)';
  }

  /* Ask one act about one night.
   *
   * Deliberately NOT followed by `load()`, which is the same choice the
   * modal makes and for the same reason: a nudge changes nothing the
   * board shows -- the act is still awaiting a reply -- and a reload
   * would collapse the chase list the venue is reading and lose its
   * place in it. The button answers for itself.
   *
   * Disabled for the round trip, because two clicks would be two emails
   * and the second is the one the cooldown exists to stop -- it would be
   * refused, and the venue would read that refusal as a failure of the
   * ask that DID go. */
  async function onAsk(btn) {
    var gigId = parseInt(btn.dataset.gig, 10) || 0;
    var artistId = parseInt(btn.dataset.artist, 10) || 0;
    var T = R().TEXT;
    btn.disabled = true;
    btn.textContent = 'Asking\u2026';
    _cardSay(gigId, 'Asking\u2026');
    try {
      var out = await window.apiPostSafe(
        '/api/venues/' + state.venueId + '/lineup/nudge',
        {gig_id: gigId, artist_id: artistId});
      R().markAsked(gigId, artistId);
      btn.textContent = T.askedLabel;
      /* The LIVE window, which this response carries -- the static key
         is the gate's default and the sibling surface in `gig-modal.js`
         had been reading the real one all along. */
      btn.title = (typeof R().askedTitleText === 'function'
                     ? R().askedTitleText(out && out.cooldown_hours)
                     : T.askedTitle) || '';
      _cardSay(gigId, 'Asked ' + ((out && out.artist_name) || 'them')
               + '. They will see it by email and in their Activity Center.',
               'var(--success,#34d399)');
    } catch (e) {
      /* Re-enabled, because the common refusals are temporary from the
         venue's side -- a draft it can publish, a card it can fix -- and
         a dead button under a message telling them what to do would
         strand them. The cooldown is the one that is not, and it says so
         in its own sentence. */
      btn.disabled = false;
      btn.textContent = T.askLabel;
      _cardSay(gigId, _msg(e), 'var(--danger,#f87171)');
    }
  }

  /* Offer one act one slot, now.
   *
   * Followed BY `load()`, which is the opposite choice from the ask and
   * for the same reason: an invite moves the act off the chase list and
   * onto the night as a sent offer, so every other row's options change
   * with it and the board has to be re-read.
   *
   * Confirmed first, through the site's own modal. Ask is reversible and
   * says so; this sends an offer that, accepted, is a booking the venue
   * is charged for, and there is no un-send. */
  function onOffer(btn) {
    var gigId = parseInt(btn.dataset.gig, 10) || 0;
    var artistId = parseInt(btn.dataset.artist, 10) || 0;
    var slotId = parseInt(btn.dataset.slot, 10) || 0;
    if (!slotId && btn.dataset.slotFrom) {
      var sel = _el(btn.dataset.slotFrom);
      slotId = (sel && parseInt(sel.value, 10)) || 0;
    }
    if (!slotId) {
      _cardSay(gigId, 'Pick which slot you are offering them first.',
               'var(--danger,#f87171)');
      return;
    }
    var who = (btn.dataset.name || '').trim() || 'this act';
    /* The slot label is read at CLICK time from the live select, not from
       the dataset, because on a multi-slot night the only true answer is
       what is selected right now -- and naming the wrong slot in a
       confirmation is worse than naming none. */
    var where = (btn.dataset.one || '').trim();
    if (!where && btn.dataset.slotFrom) {
      var s2 = _el(btn.dataset.slotFrom);
      var opt = s2 && s2.options[s2.selectedIndex];
      if (opt && String(opt.value) === String(slotId)) {
        where = opt.textContent.trim();
      }
    }
    var send = async function () {
      _shutDialog();
      btn.disabled = true;
      btn.textContent = 'Offering\u2026';
      _cardSay(gigId, 'Offering the slot\u2026');
      try {
        await window.apiPostSafe(
          '/api/venues/' + state.venueId + '/lineup/invite',
          {gig_id: gigId, artist_id: artistId, slot_id: slotId});
        await load();
      } catch (e) {
        btn.disabled = false;
        btn.textContent = R().TEXT.offerLabel;
        _cardSay(gigId, _msg(e), 'var(--danger,#f87171)');
      }
    };
    var body = where
      ? who + ' can accept ' + where + ' straight away, which books them. '
        + 'There is no un-send.'
      : who + ' can accept straight away, which books them. There is no '
        + 'un-send.';
    if (typeof window.showConfirm === 'function') {
      window.showConfirm('Offer this slot to ' + who + '?', body, send, null,
                         {tone: 'warning', confirmLabel: 'Send Offer',
                          cancelLabel: 'Not Yet'});
      return;
    }
    if (window.confirm('Offer this slot to ' + who + '?')) send();
  }

  /* Take an offer back, and tell the act. Same gesture as the gig
   * modal's `_gmRevokeOffer`, same service call, same confirmation -- two
   * surfaces, one decision.
   *
   * Followed by `load()`, like `onOffer`: the act goes back onto the
   * night as an available pick, the slot reopens and the gig may stop
   * being held, so every other row's options change with it.
   */
  function onRevoke(btn) {
    var gigId = parseInt(btn.dataset.gig, 10) || 0;
    var artistId = parseInt(btn.dataset.artist, 10) || 0;
    var who = (btn.dataset.name || '').trim() || 'that act';
    var T = R().TEXT;
    var go = async function () {
      _shutDialog();
      btn.disabled = true;
      btn.textContent = 'Withdrawing\u2026';
      _cardSay(gigId, 'Withdrawing the offer to ' + who + '\u2026');
      try {
        var out = await window.apiPostSafe(
          '/api/venues/' + state.venueId + '/lineup/revoke-offer',
          {gig_id: gigId, artist_id: artistId});
        await load();
        _cardSay(gigId, (out && out.message)
                 || ('Offer to ' + who + ' withdrawn.'),
                 'var(--success,#34d399)');
      } catch (e) {
        btn.disabled = false;
        btn.textContent = T.revokeLabel;
        _cardSay(gigId, _msg(e), 'var(--danger,#f87171)');
      }
    };
    if (typeof window.showConfirm === 'function') {
      window.showConfirm(T.revokeConfirmTitle,
                         'Take back the offer to ' + who + '? '
                         + T.revokeConfirmNote,
                         go, null,
                         {tone: 'warning', confirmLabel: T.revokeLabel,
                          cancelLabel: 'Leave It Out'});
      return;
    }
    if (window.confirm('Take back the offer to ' + who + '?')) go();
  }

  /* Put an answered offer back on the board. No confirmation: nothing is
     sent, the act is told nothing, and not sending again undoes it. */
  async function onReopen(btn) {
    var gigId = parseInt(btn.dataset.gig, 10) || 0;
    var artistId = parseInt(btn.dataset.artist, 10) || 0;
    var who = (btn.dataset.name || '').trim() || 'that act';
    btn.disabled = true;
    _cardSay(gigId, 'Putting ' + who + ' back on this date\u2026');
    try {
      var out = await window.apiPostSafe(
        '/api/venues/' + state.venueId + '/lineup/reopen-offer',
        {gig_id: gigId, artist_id: artistId});
      await load();
      _cardSay(gigId, (out && out.message)
               || (who + ' is back on this date as available.'),
               'var(--success,#34d399)');
    } catch (e) {
      btn.disabled = false;
      _cardSay(gigId, _msg(e), 'var(--danger,#f87171)');
    }
  }

  /* Send one night's picks. `Finalize Calendar` with `gig_ids` narrowed to
     this gig, so there is one sender and one report format. */
  async function onSendNight(btn) {
    var gigId = parseInt(btn.dataset.gig, 10) || 0;
    var gig = ((state.avail && state.avail.gigs) || []).filter(
      function (g) { return g.gig_id === gigId; })[0] || {};
    var ix = _pickedIndex();
    var names = ((state.avail && state.avail.gigs) || [])
      .filter(function (g) { return g.gig_id === gigId; })
      .reduce(function (acc, g) {
        (g.available || []).forEach(function (a) {
          if (ix[gigId + ':' + a.artist_id]) acc.push(a.artist_name);
        });
        return acc;
      }, []);
    if (!names.length) {
      if (window.showAlert) {
        window.showAlert('Nothing is picked for this date yet.', 'Nothing to send');
      }
      return;
    }
    var send = async function (answer) {
      _shutDialog();
      btn.disabled = true;
      btn.textContent = 'Sending\u2026';
      try {
        var body = {gig_ids: [gigId]};
        if (answer && answer.artist_ids) body.artist_ids = answer.artist_ids;
        if (answer && answer.window_hours) {
          body.window_hours = answer.window_hours;
        }
        var rep = await window.apiPostSafe(
          '/api/venues/' + state.venueId + '/lineup/finalize', body);
        await load();
        _report(rep);
      } catch (e) {
        btn.disabled = false;
        btn.textContent = R().TEXT.sendNightLabel;
        _cardSay(gigId, _msg(e), 'var(--danger,#f87171)');
      }
    };

    /* The SHARED dialog, the same one the gig modal's bubble opens
     * (2026-11-23). The owner asked for it there -- *"It should have
     * the same functionality as other modal that shows all preferred
     * artists, and show any results next to their name (No Reply) or
     * (Marked as Available), etc."* -- and this surface had its own
     * sentence saying even less. Two confirmations for one irreversible
     * gesture is how they come to describe it differently, which is
     * the thing the two-surfaces rule exists to stop.
     *
     * This tab's feeds are shaped differently from the gig modal's, so
     * they are mapped rather than the dialog being taught a second
     * shape: `available` + the pick index become the roster, `awaiting`
     * passes straight through.
     */
    if (typeof window.gfSendOffersDialog === 'function') {
      var roster = (gig.available || []).map(function (a) {
        var p = ix[gigId + ':' + a.artist_id];
        var row = {};
        Object.keys(a).forEach(function (k) { row[k] = a[k]; });
        row.picked = !!p;
        row.picked_slot_number = p ? p.slot_number : null;
        row.picked_slot_start = p ? p.slot_start : null;
        row.needs_reaffirm = !!(p && p.needs_reaffirm);
        return row;
      });
      window.gfSendOffersDialog({
        id: gigId, venue_id: state.venueId, date: gig.date,
        is_draft: !!gig.is_draft,
        availability_roster: roster,
        availability_awaiting: gig.awaiting || [],
      }).then(function (answer) {
        if (!answer) return;                       /* cancelled */
        if (!answer.artist_ids.length) return;     /* all un-ticked */
        send(answer);
      }).catch(function () {
        /* Without this a throw in the dialog rejects a promise nobody
           holds: no send, no message, a button that looks fine and does
           nothing -- the failure shape this whole round of work exists
           to end. Refusing is the right half to fail on, because
           sending is irreversible and the venue confirmed nothing. */
        _cardSay(gigId, 'Could not open the confirmation, so nothing was '
                 + 'sent. Try again.', 'var(--danger,#f87171)');
      });
      return;
    }
    /* A page served before that module: the old sentence, which at
       least names who is affected. Never a dead button. */
    var msg = 'Send offers to ' + names.join(', ') + ' for '
      + _fmtDate(gig.date) + '? Each one gets an email they can accept or '
      + 'decline. This cannot be un-sent.';
    if (typeof window.showConfirm === 'function') {
      window.showConfirm('Send this night\u2019s offers?', msg,
                         function () { send(null); }, null,
                         {tone: 'warning', confirmLabel: 'Send Offers',
                          cancelLabel: 'Not Yet'});
      return;
    }
    if (window.confirm(msg)) send(null);
  }

  /* Hand the gig to the Calendar tab's artist search, prefilled.
   *
   * The jump lives in `venue.create-gigs.js` because the search panel's
   * filters and its `applyFilters` are in that file's closure; this side
   * only supplies which night the venue was looking at. Absent (a page
   * that carries this tab without that module), fall back to the My
   * Artists tab rather than doing nothing -- a dead link here is the
   * complaint this whole change answers. */
  function onFindArtists(gigId) {
    var k = parseInt(gigId, 10) || 0;
    var gig = ((state.avail && state.avail.gigs) || []).filter(
      function (g) { return g.gig_id === k; })[0] || {};
    if (typeof window.gfFindArtistsForGig === 'function') {
      window.gfFindArtistsForGig(gig);
      return;
    }
    if (typeof window.switchTab === 'function') window.switchTab('artists');
  }

  /* Send the batch. Confirmed first, because it mails real artists and
     there is no un-send -- and the dialog names the counts rather than
     the dates, since the venue has the dates on screen and just ticked
     them. */
  async function onAskDates(btn) {
    var boxes = Array.prototype.slice.call(
      document.querySelectorAll('.lineup-ask-date'));
    var ids = boxes.filter(function (b) { return b.checked; })
      .map(function (b) { return parseInt(b.value, 10) || 0; })
      .filter(Boolean);
    var say = function (msg, color) {
      var el = _el('lineupAskStatus');
      if (el) {
        el.textContent = msg || '';
        el.style.color = color || 'var(--text-gray,#94a3b8)';
      }
    };
    if (!ids.length) {
      say('Tick at least one date first.', 'var(--danger,#f87171)');
      return;
    }
    /* Who it would reach, counted from the same `awaiting` the picker
       read -- the server decides again, and this only has to be honest
       enough for the venue to weigh it. */
    var acts = {};
    ((state.avail && state.avail.gigs) || []).forEach(function (g) {
      if (ids.indexOf(g.gig_id) === -1) return;
      (g.awaiting || []).forEach(function (a) {
        if (a.matches_a_slot !== false) acts[a.artist_id] = true;
      });
    });
    var n = Object.keys(acts).length;
    if (!n) {
      say('Nobody on your preferred list is waiting to be asked about '
          + 'those dates.', 'var(--danger,#f87171)');
      return;
    }

    var go = async function () {
      _shutDialog();
      btn.disabled = true;
      btn.textContent = 'Sending\u2026';
      say('Sending\u2026');
      try {
        var rep = await window.apiPostSafe(
          '/api/venues/' + state.venueId + '/lineup/ask-dates',
          {gig_ids: ids});
        state.askOpen = false;
        await load();
        _askReport(rep);
      } catch (e) {
        btn.disabled = false;
        btn.textContent = R().TEXT.askDatesLabel;
        say(_msg(e), 'var(--danger,#f87171)');
      }
    };

    var msg = 'Email ' + n + (n === 1 ? ' act' : ' acts') + ' about '
      + ids.length + (ids.length === 1 ? ' date' : ' dates')
      + '? Each preferred artist gets a single email listing the dates '
      + 'you ticked, and marks which they are available for. '
      + 'Nothing is held and nothing is booked, but this cannot be '
      + 'un-sent.';
    if (typeof window.showConfirm === 'function') {
      window.showConfirm('Ask about ' + ids.length
                         + (ids.length === 1 ? ' date?' : ' dates?'),
                         msg, go, null,
                         {tone: 'warning', confirmLabel: 'Send',
                          cancelLabel: 'Not Yet'});
      return;
    }
    if (window.confirm(msg)) go();
  }

  /* The report, in the same shape Finalize's uses: the skipped half is
     the important one. A batch that quietly covers eight of ten nights is
     this feature's worst failure. */
  function _askReport(rep) {
    if (!rep) return;
    var out = [];
    var n = rep.asked_count || 0;
    out.push(n + (n === 1 ? ' act emailed' : ' acts emailed')
             + ' about ' + (rep.night_count || 0)
             + ((rep.night_count === 1) ? ' date.' : ' dates.'));
    (rep.asked || []).forEach(function (a) {
      out.push(a.artist_name + ' \u2014 ' + a.date_count
               + (a.date_count === 1 ? ' date.' : ' dates.'));
    });
    (rep.cooling || []).forEach(function (c) {
      out.push('Skipped ' + c.artist_name + ' \u2014 ' + c.reason + '.');
    });
    (rep.skipped || []).forEach(function (sk) {
      out.push('Skipped ' + (sk.date ? _fmtDate(sk.date) : 'a date')
               + ' \u2014 ' + sk.reason + '.');
    });
    (rep.failed || []).forEach(function (f) {
      out.push('Failed for ' + f.artist_name + '. Try again.');
    });
    var host = _el('lineupBody');
    if (!host) { _say(out.join(' '), 'Ask report'); return; }
    var box = document.createElement('div');
    box.id = 'lineupAskReport';
    var bad = (rep.cooling_count || 0) + (rep.failed_count || 0)
            + (rep.skipped_count || 0);
    box.style.cssText = 'margin:0 0 16px;padding:12px 14px;'
      + 'border-radius:8px;font-size:0.82rem;line-height:1.6;border:1px '
      + 'solid ' + (bad ? 'var(--warning,#fbbf24)'
                        : 'var(--success,#34d399)') + ';';
    box.innerHTML = out.map(_esc).join('<br>');
    host.insertBefore(box, host.firstChild);
  }

  function toggleAskPanel() {
    state.askOpen = !state.askOpen;
    render();
  }

  function toggleChase(gigId) {
    var k = parseInt(gigId, 10);
    if (!k) return;
    if (state.chaseOpen[k]) delete state.chaseOpen[k];
    else state.chaseOpen[k] = true;
    render();
  }

  function _msg(e) {
    if (!e) return 'Something went wrong.';
    if (typeof e.detail === 'string') return e.detail;
    if (e.detail && e.detail.message) return e.detail.message;
    return e.message || String(e);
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
      /* The constant when the loaded `gf-lineup-row.js` has it, and the
         older sentence when it does not.
         
         Not paranoia about a missing module -- the board cannot draw a
         Finalize button without `R()` at all, so by the time this runs
         it resolves. The reachable case is a MIXED version: the
         cache-buster convention exists precisely because a browser can
         hold a stale copy of one file beside a fresh copy of another,
         and an old row module has no `sendOffersNote`. Without this the
         confirmation ended in the literal word "undefined". */
      + (R().TEXT.sendOffersNote
         || 'Each act gets an email they can accept or decline. '
            + 'This cannot be un-sent.')
      /* And what is NOT about to happen, which is the half a venue
         cannot check by reading the list above: every night it has not
         picked anybody for is untouched by this. Appended rather than
         woven in so the list of acts and dates stays the first thing
         read. */
      + (function () {
          var open = ((state.avail && state.avail.gigs) || []).length;
          var txt = _unpickedText(open - gigs.length);
          return txt ? '\n\n' + txt : '';
        })();
  }

  async function onFinalize(btn) {
    var text = _confirmText();
    if (!text) {
      _say('Every picked night is still a draft. Publish them first and '
           + 'they can be finalized.', 'Nothing to send');
      return;
    }
    var go = async function () {
      /* Read BEFORE `_shutDialog`, which removes the node the selector
         lives in. Reading it after gives `null` and silently sends the
         gig's own 24 hours -- the owner's complaint, restored by a
         line's ordering. */
      var sel = document.getElementById('lineupFinalizeWindow');
      var hrs = sel ? (parseInt(sel.value, 10) || null) : null;
      _shutDialog();
      btn.disabled = true;
      btn.textContent = 'Sending\u2026';
      try {
        var body = {};
        if (hrs) body.window_hours = hrs;
        var rep = await window.apiPostSafe(
          '/api/venues/' + state.venueId + '/lineup/finalize', body);
        await load();
        _report(rep);
      } catch (e) {
        _say(_msg(e), 'Could not send');
        btn.disabled = false;
        btn.textContent = 'Finalize Calendar';
      }
    };

    /* How long they have to answer, on the all-nights send as well.
     *
     * Every choice is offered here rather than the per-gig filtering the
     * single-night dialog does: this send spans many dates, and capping
     * the list by the soonest of them would shorten the offers on nights
     * months away. The server clamps PER GIG (`clamp_offer_window`), and
     * the report below names every night that was shortened.
     */
    var _winHtml = (function () {
      /* `R()` THROWS when `gf-lineup-row.js` is absent, so the guard
         below could never run -- the throw escaped this IIFE, escaped
         `onFinalize`, and left the Finalize button doing nothing at
         all. A dead button is worse than a missing selector, and the
         send works fine without one (no `window_hours` means each gig
         keeps its own). */
      var R0;
      try { R0 = R(); } catch (e) { return ''; }
      if (!R0 || !R0.OFFER_WINDOW_CHOICES_HOURS) return '';
      var opts = R0.OFFER_WINDOW_CHOICES_HOURS.map(function (h) {
        return '<option value="' + h + '"'
          + (h === R0.OFFER_WINDOW_DEFAULT_HOURS ? ' selected' : '')
          + '>' + _esc(R0.offerWindowText(h)) + '</option>';
      }).join('');
      return '<p style="margin:10px 0 4px;font-size:0.8rem;'
        + 'font-weight:600;">' + _esc(R0.TEXT.sendWindowLabel)
        + ' <select id="lineupFinalizeWindow" style="font:inherit;'
        + 'font-size:0.8rem;padding:3px 7px;border-radius:5px;'
        + 'border:1px solid var(--border,rgba(255,255,255,0.18));'
        + 'background:var(--bg-input,rgba(255,255,255,0.04));'
        + 'color:inherit;">' + opts + '</select></p>';
      /* NO CAP NOTE HERE (2026-12-01, the owner: *"the popup that comes
         up has text 'Shortened to fit...', not sure why this is here but
         the wording is strange"*). It was shown unconditionally, and on
         this bar it could only ever be wrong in one of two ways.

         This dialog finalizes MANY NIGHTS at once, so unlike the gig
         modal's own selector it narrows nothing in advance -- there is no
         single night to narrow against. It offers every choice, the
         server clamps each night through `clamp_offer_window`, and the
         report after the send names the result per act and per night:
         *"X on Fri Dec 12 has 2 days to answer - the night is too close
         for longer."* That line is specific, it is true, and it arrives
         at the moment it is true.

         The note said "Shortened to fit" BEFORE anything had been
         shortened, on a selector that had not been shortened either --
         so for the usual case, a night far enough out for any window, it
         announced an adjustment that never happened. The text key stays:
         `gig-modal.js` shows it behind `if (opts.capped)`, where the
         choices really were narrowed for one known night, and
         `tests/js/the_send_offers_dialog_says_what_it_does.js` pins it
         present there and absent on a distant night. */
    })();
    /* The site's own dialog, not the browser's (2026-11-22, the owner on
       the Offer Slot confirmation: *"make it look like all other modals
       on site, font size color etc"*). This one is a LIST of acts and
       dates, so it goes through `showStyledModal` rather than
       `showConfirm`, which collapses its message into one escaped <p>.
       `_confirmText` still returns plain text -- it is what the jsdom
       suite reads -- and the newlines become breaks here. */
    if (typeof window.showStyledModal === 'function') {
      window.showStyledModal(
        'Send these offers?',
        '<p style="white-space:pre-line;">' + _esc(text) + '</p>' + _winHtml,
        [{text: 'Not Yet', style: 'ghost'},
         {text: 'Send Offers', style: 'primary', onClick: go}],
        {tone: 'warning'});
      return;
    }
    if (window.confirm(text)) go();
  }

  /* One spelling of "tell the venue something went wrong", so this module
     has no bare `alert` left to look out of place next to the rest of the
     platform's dialogs. */
  function _say(msg, title) {
    if (typeof window.showAlert === 'function') {
      window.showAlert(msg, title || 'Notice');
      return;
    }
    alert(msg);
  }

  function _report(rep) {
    /* The skipped list is the important half. A Finalize that sends
     * nine of twelve and says "done" is this feature's worst failure,
     * so the count is always stated and every skip names its reason. */
    if (!rep) return;
    var out = [];
    out.push(rep.sent_count + (rep.sent_count === 1 ? ' offer sent.'
                                                    : ' offers sent.'));
    /* A window the gig's own date shortened is reported per night, not
       swallowed. The venue picked a fortnight; being quietly given two
       days on the nights that could not take one is the kind of silence
       this report exists to break. */
    /* Wrapped, because `R()` THROWS when `gf-lineup-row.js` is absent
       rather than returning null -- and this runs AFTER the offers have
       been emailed. A stale page carrying one file and not the other
       would have sent real offers and then raised instead of reporting
       them, which is the one moment the venue cannot afford silence.
       The window line is a nicety; the report is not. */
    try {
      (rep.sent || []).forEach(function (r) {
        if (r.window_capped_by_date && r.window_hours) {
          out.push(r.artist_name + ' on ' + _fmtDate(r.date)
                   + ' has ' + R().offerWindowText(r.window_hours)
                   + ' to answer — the night is too close for longer.');
        }
      });
    } catch (e) {
      /* Nothing: the counts and every skip reason above are the part
         that matters, and they are already in `out`. */
    }
    (rep.skipped || []).forEach(function (s) {
      out.push('Skipped ' + s.artist_name + ' on ' + _fmtDate(s.date)
               + ' — ' + s.reason + '.');
    });
    (rep.errors || []).forEach(function (s) {
      out.push('Failed for ' + s.artist_name + ' on ' + _fmtDate(s.date)
               + '. Try Finalize again.');
    });
    var bad = (rep.skipped_count || 0) + (rep.error_count || 0);

    /* A DIALOG, since 2026-12-07, and the page refreshes when it is
     * closed.
     *
     * This was a bordered box inserted at the top of `#lineupBody`. It
     * was correct and it was missed: the owner, having pressed Finalize
     * Calendar, *"clicked the final button, nothing happened, the modal
     * closed and the gig bubbles changed color"*. The report was on the
     * page, above where he was looking.
     *
     * Not an auto-close either, which he also offered: three seconds
     * races the reader, and a venue that looks away misses the one
     * summary naming the nights that were SKIPPED -- the half that
     * matters, since a Finalize that sends nine of twelve and says
     * "done" is this feature's worst failure.
     *
     * `/lineup/finalize` is on `gf-reload-after-save`'s skip list for
     * exactly this reason: a blanket refresh on a successful write would
     * destroy the report. Close refreshes instead, so the calendar and
     * the Activity Center catch up the moment the venue is done reading.
     */
    var title = bad
      ? (rep.sent_count ? 'Offers sent \u2014 some nights skipped'
                        : 'Nothing was sent')
      : (rep.sent_count ? 'Gigs finalized \u2014 emails sent'
                        : 'Nothing to send');
    var body = out.map(_esc).join('<br>');

    var _after = function () {
      if (typeof window.gfReloadNow === 'function') { window.gfReloadNow(); }
      else { try { window.location.reload(); } catch (e) {} }
    };

    if (typeof window.showStyledModal === 'function') {
      window.showStyledModal(
        title,
        '<p style="margin:0;line-height:1.65;font-size:0.9rem;">'
          + body + '</p>',
        [{ text: 'Close', style: 'primary',
           onClick: _after, action: _after }],
        { tone: bad ? 'warning' : 'success' });
      return;
    }

    /* No dialog layer on this page: say it inline as before and refresh
       on a timer, rather than losing the report entirely. The box is
       still worth inserting -- it is what the venue reads in the second
       before the page comes back. */
    var host = _el('lineupBody');
    if (!host) { _say(out.join(' '), title); _after(); return; }
    var box = document.createElement('div');
    box.id = 'lineupReport';
    box.style.cssText = 'margin:0 0 16px;padding:12px 14px;'
      + 'border-radius:8px;font-size:0.82rem;line-height:1.6;border:1px '
      + 'solid ' + (bad ? 'var(--warning,#fbbf24)'
                        : 'var(--success,#34d399)') + ';';
    box.innerHTML = body;
    host.insertBefore(box, host.firstChild);
  }

  // ── wiring ────────────────────────────────────────────────────────

  /* One disabled-state wrapper for both publish buttons.
   *
   * The shared sequence handles its own error modals and returns rather
   * than throwing, so this only owns the button: disable it, say what is
   * happening, and put the label back whatever the answer was. Without
   * the label restore a cancelled dialog leaves the button reading
   * "Publishing..." for ever, which reads as a hung request.
   *
   * `fn` is called, not awaited inline, so a missing global is reported
   * once here instead of at three call sites.
   */
  function _runPublish(btn, fn) {
    if (typeof window.gfPublishOneGig !== 'function'
        || typeof window.gfPublishAllDrafts !== 'function') {
      if (typeof window.showErrorModal === 'function') {
        window.showErrorModal('Publishing is not available on this page '
          + 'yet \u2014 reload and try again.');
      }
      return;
    }
    var was = btn.textContent;
    btn.disabled = true;
    btn.textContent = 'Publishing\u2026';
    Promise.resolve()
      .then(fn)
      .catch(function (e) { console.error('publish failed', e); })
      .then(function () {
        /* The node may be gone: a successful publish reloads the board
           and re-renders the strip out from under it. */
        try { btn.disabled = false; btn.textContent = was; } catch (e) {}
      });
  }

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
    /* All four of these live INSIDE an expanded card's body, so each is
       matched before the header toggle below -- a click on any of them
       also `closest`-matches the header if the header is tested first,
       which would collapse the night instead of acting. */
    var ask = t.closest('.lineup-ask-btn');
    if (ask && !ask.disabled) {
      ev.preventDefault();
      onAsk(ask);
      return;
    }
    var offer = t.closest('.lineup-offer-btn');
    if (offer && !offer.disabled) {
      ev.preventDefault();
      onOffer(offer);
      return;
    }
    var reopen = t.closest('.lineup-reopen');
    if (reopen && !reopen.disabled) {
      ev.preventDefault();
      onReopen(reopen);
      return;
    }
    var revoke = t.closest('.lineup-revoke');
    if (revoke && !revoke.disabled) {
      ev.preventDefault();
      onRevoke(revoke);
      return;
    }
    var sendNight = t.closest('.lineup-send-night');
    if (sendNight && !sendNight.disabled) {
      ev.preventDefault();
      onSendNight(sendNight);
      return;
    }
    if (t.closest('#lineupAskToggle')) {
      ev.preventDefault();
      toggleAskPanel();
      return;
    }
    var askSend = t.closest('#lineupAskSend');
    if (askSend && !askSend.disabled) {
      ev.preventDefault();
      onAskDates(askSend);
      return;
    }
    var find = t.closest('.lineup-find-artists');
    if (find) {
      ev.preventDefault();
      onFindArtists(find.dataset.gig);
      return;
    }
    var manage = t.closest('.lineup-manage-roster');
    if (manage) {
      ev.preventDefault();
      /* `switchTab` is defined per page and is button-optional since the
         2026-11-17 fix, so the tab name alone is enough (CLAUDE.md). */
      if (typeof window.switchTab === 'function') window.switchTab('artists');
      return;
    }
    var chase = t.closest('.lineup-chase-toggle');
    if (chase) {
      ev.preventDefault();
      toggleChase(chase.dataset.gig);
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
      return;
    }

    /* THE PUBLISH BUTTONS, on the strip rows, the strip header and the
       draft cards (2026-12-03).
    
       All three call into `venue.create-gigs.js`, which owns the publish
       sequence -- confirm through `gfAskArtistsDialog`, POST, ask the
       roster, refresh the calendar AND this board. Four surfaces, one
       sequence: a copy here would be a second place for the roster ask
       to drift, and the confirmation dialog is the one the owner
       specifically asked to be shared (2026-11-23, *"Make sure the
       'Publish This Gig' button ... brings up the same confirmation
       modal"*).
    
       `typeof` guarded, and it SAYS so rather than failing silently: a
       stale cached copy of one file beside a fresh copy of another is
       what the cache-buster convention exists for, and a Publish button
       that does nothing is the dead button this repo keeps reporting.
    
       ABOVE the `closest('button, ...')` bail for the same reason the
       strip rows are -- these are buttons. */
    var pubOne = t.closest('.vl-draft-pub');
    if (pubOne && pubOne.dataset.gig) {
      ev.preventDefault();
      _runPublish(pubOne, function () {
        return window.gfPublishOneGig(parseInt(pubOne.dataset.gig, 10));
      });
      return;
    }
    if (t.closest('#lineupPublishAllBtn')) {
      ev.preventDefault();
      var allBtn = t.closest('#lineupPublishAllBtn');
      _runPublish(allBtn, function () {
        return window.gfPublishAllDrafts(allBtn);
      });
      return;
    }

    /* A DRAFT STRIP ROW OPENS ITS NIGHT TOO.
    
       ABOVE the `closest('button, ...')` guard below, and that placement
       is the whole of it: these rows ARE buttons -- keyboard-reachable
       and announced, the same choice `_renderDraftBanner` made for its
       own list -- so the guard would swallow every click and the row
       would silently do nothing. The act rows below are divs, which is
       why they can sit after it.
    
       Same `window.openGigById` door as the act rows and the Pending
       Offers banner, so a night opens one way from every surface on this
       page. */
    var draftRow = t.closest('.vl-draft-row');
    if (draftRow && draftRow.dataset.gig) {
      ev.preventDefault();
      if (typeof window.openGigById !== 'function') {
        console.warn('openGigById missing; draft strip row cannot open');
        return;
      }
      try { window.openGigById(parseInt(draftRow.dataset.gig, 10)); }
      catch (e) { console.error('openGigById failed from draft row:', e); }
      return;
    }

    /* AN ACT ROW OPENS ITS NIGHT (2026-12-03, the owner, of the hover
       text on a booked row saying *"cancel the slot below"*: *"this
       isn't correct, can't do anything on this page. but, probably
       should have an easy link for user to open this gig bubble to
       cancel the slot ... when that row is clicked, open up the modal
       as a popup, stay on the gig lineup page ... and, make all the
       lines that show bands clickable and they open that gig modal
       popup right there, don't open calendar page"*).

       `window.openGigById` is the door, not a second copy of the modal:
       it is what the Pending Offers banner on this same page already
       uses, so the night opens the same way from both and neither can
       drift into a half-built payload. It does not navigate -- the
       Line-Up tab stays where it is.

       LAST in this handler, deliberately. Every control above returns
       before reaching it, and the `closest` guard catches the rest: a
       press usually lands on the text INSIDE a button, and a row that
       swallowed the Pick click would be the worst possible version of
       this. Buttons, links (the act's profile link), selects and inputs
       are all excluded.

       Guarded by `typeof` because this module is loaded on a page that
       owns the modal; without it the row simply does nothing rather
       than throwing, which is what the banner's copy of this does. */
    if (t.closest('button, a, select, input, textarea, label')) return;
    var actRow = t.closest('.lineup-act');
    if (actRow && actRow.dataset.gig) {
      ev.preventDefault();
      if (typeof window.openGigById !== 'function') {
        console.warn('openGigById missing; lineup act row cannot open');
        return;
      }
      try { window.openGigById(parseInt(actRow.dataset.gig, 10)); }
      catch (e) { console.error('openGigById failed from act row:', e); }
    }
  }

  /* WHERE THE BOARD'S ONE CLICK HANDLER HANGS.
   *
   * 2026-12-04, the owner: *"gig lineup section, showing button '▸ Ask my
   * artists about several dates'...but clicking doesn't do anything, so
   * not sure what this button does or if necessary?"*
   *
   * It was necessary and it was not the button. Every control on this
   * board -- Pick, Un-pick, Ask, Offer Slot, Send Night, Finalize, Show
   * More, the act rows, the draft strip's rows and both Publish buttons
   * -- runs through ONE delegated listener, and that listener was
   * attached to `#lineup-tab`. The Gig Line-Up tab became a section at
   * the top of the Calendar page earlier the same day, so that element
   * stopped existing, `host` was null, and the `if (host)` guard quietly
   * attached nothing. The whole board went inert and the only symptom
   * was a button that "doesn't do anything".
   *
   * Which is the lesson worth keeping: `getElementById(...).x` throws
   * and gets found in minutes, while a guarded lookup of a renamed
   * container fails SILENTLY and reads as a dead button (CLAUDE.md's
   * `#modalOverlay` note is the same shape, the loud half). So this
   * resolves the container by trying each one it has ever lived in, and
   * SAYS SO when it finds none rather than returning quietly.
   */
  function _clickHost() {
    return _el('lineupSection')      // the section, 2026-12-04 onwards
        || _el('lineup-tab')         // the tab, 2026-11-20 .. 2026-12-04
        || null;
  }

  /* EVERY container this module's controls can be rendered into.
   *
   * The unpublished strip moved OUT of the section and up to the alert
   * row on 2026-12-04, and its Publish This Gig / Publish All Gigs
   * buttons are handled by the one delegated listener below. A listener
   * on the section alone would have left every one of those buttons
   * dead -- the exact failure this file already carries a loud
   * `console.error` for, from the morning the section replaced the tab
   * and `#lineup-tab` stopped existing. The user reported THAT as one
   * button not working; a guarded container lookup fails quietly, which
   * is what makes it worth listing the hosts explicitly.
   */
  function _clickHosts() {
    return [_clickHost(), _el('venueUnpublishedPanel')]
      .filter(function (h) { return !!h; });
  }

  function init(venueId) {
    state.venueId = venueId
      || window.venueId
      || new URLSearchParams(window.location.search).get('venue_id');
    if (!state.venueId) return;
    var hosts = _clickHosts();
    if (!hosts.length) {
      console.error('[lineup] no container to delegate clicks from '
                    + '(looked for #lineupSection, #lineup-tab, '
                    + '#venueUnpublishedPanel) — every control on the '
                    + 'board will do nothing');
      return;
    }
    /* One flag PER HOST, so a second call wires a host that appeared
       later without double-wiring the one already done -- `init` is
       called from three places (page load, the disclosure's first open,
       and a `?tab=lineup` deep link). */
    hosts.forEach(function (host) {
      if (!host._gfLineupWired) {
        host.addEventListener('click', _onClick);
        host._gfLineupWired = true;
      }
    });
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
    _draftStrip: _draftStrip,
    _actRow: _actRow,
    _gigCard: _gigCard,
    _chaseRow: _chaseRow,
    _chaseBlock: _chaseBlock,
    _offersBlock: _offersBlock,
    _sendNightBar: _sendNightBar,
    toggleGig: toggleGig,
    toggleChase: toggleChase,
    showMore: showMore,
    onAsk: onAsk,
    onOffer: onOffer,
    onSendNight: onSendNight,
    /* EXPORTED 2026-12-04, for the "Ready To Finalize" panel's own
       Finalize Calendar button at the top of the calendar. The owner
       asked for that button on the summary: *"i like how the one outside
       the gig line-up has the dates listed and artist name, etc ... just
       need to add the Finalize Calendar button."*

       Exported rather than reimplemented, and that is the whole point.
       `onFinalize` owns the confirmation that names every night, reads
       the offer-window selector BEFORE the dialog is torn down (a bug
       fixed by one line's ordering), and skips drafts with its own
       sentence. A second sender on a banner would be a second
       description of one irreversible gesture -- the thing CLAUDE.md
       records three separate entries about. */
    onFinalize: onFinalize,
    onFindArtists: onFindArtists,
    onAskDates: onAskDates,
    toggleAskPanel: toggleAskPanel,
    _askPanel: _askPanel,
    _askablePicks: _askablePicks,
    _askReport: _askReport,
    _actionRow: _actionRow,
    FIRST: FIRST,
    MORE: MORE,
  };
})();
