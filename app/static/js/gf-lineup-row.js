/* One definition of what a line-up row may do.
 *
 * 2026-11-22, the owner: *"im fine with lineup tab and gig bubbles both
 * having functionality on them, i just thought making them identical
 * functional would be easier for you, certainly it would be for user. so
 * keep it but just make sure they function the same"*.
 *
 * Two surfaces show the same act on the same night and offer the same
 * gestures: the Line-up tab (`venue-lineup.js`, the whole calendar, one
 * card per night) and the gig bubble's modal (`gig-modal.js`, one night).
 * Before this file each had written the decisions out for itself, and they
 * had already drifted in both directions -- the tab knew "Already booked"
 * and "your artist" and the modal did not; the modal had the chase list,
 * the Ask and Offer Slot buttons, the response ordinal and the profile
 * link and the tab did not; the tab's axes line dropped Tribute's
 * companion name, so one act read differently on two screens.
 *
 * What lives here is the DECIDING, not the drawing. Each surface keeps its
 * own markup -- the tab is `.btn-primary` and delegated `data-` clicks, the
 * modal is `._gig-btn` and inline handlers, and converging those would be a
 * rewrite of two files to no user-visible end. What must not differ is
 * which control an act gets, what the control claims, and the order the
 * answers are read in. So: one `pickState`, one `askState`, one `axes`, one
 * `responseOrder`, and one copy of every sentence a tooltip says.
 *
 * Loaded on both pages that carry either surface (`venue-create-gigs.html`,
 * `artist-book-gigs.html`). No fallback copies anywhere -- a local copy of
 * a rule is correct exactly until the real one is tightened (CLAUDE.md).
 */
(function () {
  'use strict';

  /* The multi-selects are stored with bare commas ("Solo,Duo,Trio").
     `gfCsvText` (gig-lineup-text.js) is the one speller and is loaded on
     both pages; the fallback spaces as well, because returning the raw
     value would reproduce the "Rock,Pop" that helper exists to prevent
     while looking like it had run. */
  function csv(v) {
    if (window.gfCsvText) return window.gfCsvText(v);
    return String(v == null ? '' : v).split(',').map(function (x) {
      return x.trim();
    }).filter(Boolean).join(', ');
  }

  /* An act's axes as PLAIN text -- the caller escapes, because one surface
     escapes the whole line and the other escapes per bit, and a helper that
     escaped would double-escape one of them.
     Order is Type, then Lineup -> Repertoire -> Styles, the display order
     this codebase settled on everywhere (CLAUDE.md, the four axes).
     Tribute carries its companion name or it says nothing useful. */
  function axes(a) {
    a = a || {};
    var rep = String(a.repertoire == null ? '' : a.repertoire)
      .split(',').map(function (x) { return x.trim(); }).filter(Boolean)
      .map(function (x) {
        return (x === 'Tribute' && a.tribute_to)
          ? 'Tribute (' + a.tribute_to + ')' : x;
      }).join(', ');
    return [a.artist_type, csv(a.band_formats), rep, csv(a.styles)]
      .map(function (x) { return String(x == null ? '' : x).trim(); })
      .filter(Boolean).join(' · ');
  }

  /* WHY nothing matched, in the venue's own terms.
   *
   * Descriptive only -- it prints what each open slot asks for and what
   * the act is, and makes no judgement about which axis failed. That is
   * deliberate: `gig_hold._artist_matches_slot` is the authority and the
   * frontend already mirrors it once; a THIRD copy here, written to
   * explain rather than to decide, would drift from both and explain the
   * wrong thing (CLAUDE.md, on local copies of a gate).
   *
   * `axes` is reused for the slot as well as the act because a slot
   * carries the same four fields, so the two lines read in the same
   * order and a venue can compare them straight down.
   */
  function noMatchWhy(act, openSlots) {
    var slots = (openSlots || []).filter(Boolean);
    if (!slots.length) return '';
    var lines = slots.map(function (sl) {
      var want = axes(sl);
      return 'Slot ' + (sl.slot_number == null ? '?' : sl.slot_number)
        + ' ' + TEXT.noSlotWhySlot + ': ' + (want || 'anything');
    });
    var mine = axes(act);
    return TEXT.noSlotWhyLead + '\n' + lines.join('\n')
      + '\n' + TEXT.noSlotWhyAct + ': ' + (mine || 'not described')
      + '\n' + TEXT.noSlotWhyFix;
  }

  /* "Nashville, TN", or "" -- plain, same contract as `axes`. */
  function where(a) {
    a = a || {};
    return [a.city, a.state].map(function (x) {
      return String(x == null ? '' : x).trim();
    }).filter(Boolean).join(', ');
  }

  function fmtTime(t) {
    if (!t) return '';
    var m = String(t).match(/^(\d{1,2}):(\d{2})/);
    if (!m) return String(t);
    var h = parseInt(m[1], 10) % 12 || 12;
    return h + ':' + m[2] + ' ' + (parseInt(m[1], 10) >= 12 ? 'PM' : 'AM');
  }

  /* "Fri, Dec 4" -- the date, on all four summary panels.
   *
   * 2026-12-05, the owner: *"Calendar page, buttons at the top, make the
   * dates on all buttons look like 'Fri, Dec 4'."*
   *
   * FOUR COPIES BEFORE THIS, and they disagreed in two ways. Two carried
   * `year: 'numeric'` and two did not, so the drafts and Open Gigs rows
   * read "Sun, Dec 20, 2026" while Ready To Finalize and Pending Offers
   * read "Sat, Dec 5" -- which also made the date column a different
   * WIDTH in two of the four panels, undoing the alignment the shared
   * grid is for. And two passed `undefined` as the locale while two
   * pinned `en-US`, so the same night could render in two formats for a
   * viewer whose browser is not American.
   *
   * No year, as asked. These panels only ever list upcoming nights, so
   * the year is the one part of the date that carries no information
   * and it is the part that cost the most width.
   *
   * LOCAL PARTS, never `new Date('YYYY-MM-DD')`. `gigs.date` is
   * venue-local naive text and that constructor parses a bare date as UTC
   * midnight, which prints the day BEFORE for every viewer west of
   * Greenwich -- the browser half of CLAUDE.md's three-clocks rule. One
   * of the four did exactly that (`new Date(d + 'T00:00:00')` is the
   * safe spelling of it, and the one that had it was right).
   */
  function fmtDay(ymd) {
    var raw = String(ymd == null ? '' : ymd).slice(0, 10);
    var p = raw.split('-');
    if (p.length !== 3) return String(ymd == null ? '' : ymd);
    var d = new Date(+p[0], +p[1] - 1, +p[2]);
    if (isNaN(d.getTime())) return raw;
    return d.toLocaleDateString('en-US', {
      weekday: 'short', month: 'short', day: 'numeric',
    });
  }

  /* THE SUMMARY PANELS' ONE ACCENT.
   *
   * 2026-12-05, the owner: *"OVREALL, I prefer the soothing blue color
   * pallette we have for 'Open Gigs' section button...make them all have
   * them save pleasant color pallette, and make the buttons themselves,
   * the blue color instead of Green. but maybe the numbers inside the
   * buttons showing how many are in can be green."*
   *
   * So the four panels stop colour-coding themselves. They were amber
   * (drafts), green (Ready To Finalize), cyan (Pending Offers) and this
   * blue (Open Gigs), on the reasoning that a venue with two open needed
   * to know which list it had scrolled to -- but `venue-alert-strip.js`
   * opens exactly ONE panel at a time, and each panel's heading says
   * what it is in a full sentence. Four chrome colours were buying
   * nothing and costing a page that reads as four unrelated widgets.
   *
   * WHAT KEEPS ITS COLOUR: everything INSIDE a row that means a STATE --
   * the picked chips' green, Available green, Can't Play red, an offer's
   * cyan, the DRAFT flag's amber. Those are facts about a night and they
   * still have to be told apart; the card around them is furniture. The
   * owner is colour-blind, so every one of them is also a word.
   *
   * A channel triplet, not a hex, because each part picks its own alpha
   * off it. `--vb-accent-panel` in `venue-banners.css` is the same value
   * for the CSS side and `tests/test_the_two_banners_line_up.py` fails
   * if the two drift.
   */
  var PANEL_ACCENT = '124, 107, 255';

  /* WHEN THIS NIGHT RUNS: "7:00 PM \u2013 11:00 PM", across every slot.
   *
   * 2026-12-05, the owner, of the four summary panels above the
   * calendar: *"have Start and End time of all Slots like '7:00 PM -
   * 11:00PM'"*.
   *
   * ONE SPELLER, because FOUR panels print this and three of them were
   * printing something else. The drafts strip and the Ready To Finalize
   * panel each had their own two lines reading `gig.start_time` and
   * `gig.end_time` -- the GIG's own columns, which on a multi-slot night
   * are the first set's start and the first set's end, so a two-set
   * evening read as finishing when its opener did. The Pending Offers
   * banner printed no time at all. `venue-lineup.js:_gigCard` already
   * had the right answer for its card headline and nothing else could
   * reach it.
   *
   * THE LAST SLOT'S END, NOT `MAX(end_time)`. These are 'HH:MM' strings
   * compared as text, so a closing set running 10:00 PM -> 1:00 AM has
   * the SMALLEST end time on the night; a max would print the night as
   * ending at 10:00 PM. Ordering by start and taking the last row's end
   * is the only reading that survives a set crossing midnight.
   *
   * A cancelled slot is neither the start nor the end of anything, so it
   * is dropped before the sort -- the same rule the card's slot strip
   * and `_whatIsMissing` apply to it.
   *
   * `span_start` / `span_end` are the two feeds that cannot send slots
   * (`/lineup/picks` and `/api/me/venue-hold-offers`), resolved server
   * side by `services/gig_span.py` with the same last-slot rule. They are
   * preferred over the gig's own columns and ignored when real slots are
   * present. An absent end prints the start alone rather than a dangling
   * dash, and an end equal to the start is dropped as noise rather than
   * printed as a zero-length night.
   */
  function timeSpan(gig) {
    gig = gig || {};
    var live = (gig.slots || []).filter(function (sl) {
      return sl && String(sl.status || '') !== 'cancelled';
    }).slice().sort(function (x, y) {
      return String(x.start_time || '')
        .localeCompare(String(y.start_time || ''));
    });
    var from = live.length ? live[0].start_time : null;
    var to = live.length ? live[live.length - 1].end_time : null;
    if (!from) from = gig.span_start || gig.start_time;
    if (!to) to = gig.span_end || gig.end_time;
    if (!from) return '';
    var a = fmtTime(from);
    if (!to) return a;
    var b = fmtTime(to);
    return (b && b !== a) ? (a + ' \u2013 ' + b) : a;
  }

  /* How long an offer may stay open, and how to say it.
   *
   * Mirrors `venue_lineup.OFFER_WINDOW_CHOICES_HOURS` /
   * `OFFER_WINDOW_DEFAULT_HOURS` / `MIN_OFFER_WINDOW_HOURS`, and
   * `tests/js/the_offer_window_is_one_list.js` fails if the two drift --
   * the same guard the taxonomy lists have, for the same reason: a
   * choice the dialog offers that the route refuses is a 400 the venue
   * cannot act on.
   */
  var OFFER_WINDOW_CHOICES_HOURS = [24, 48, 72, 168, 336, 720];
  var OFFER_WINDOW_DEFAULT_HOURS = 168;      // a week
  var MIN_OFFER_WINDOW_HOURS = 2;

  /* "24 hours", "3 days", "2 weeks" -- one speller, so the selector, the
     confirmation sentence and the report cannot name the same window
     differently. */
  function offerWindowText(hours) {
    var h = parseInt(hours, 10) || 0;
    /* 24 reads as "24 hours", not "1 day" -- 2026-11-25. The comment
       above has named "24 hours" as the example since this was written,
       while `h < 24` sent 24 itself down to `d === 1` and printed
       "1 day". Every email on the platform and the owner's own words
       ("24 hours is too fast") say 24 hours, and the artist's offer
       email now spells it with `gig_hold._window_label` -- the dialog
       and the email cannot name the same window two ways. */
    if (h <= 24) return h + (h === 1 ? ' hour' : ' hours');
    var d = Math.round(h / 24);
    if (d === 7) return '1 week';
    if (d === 14) return '2 weeks';
    if (d === 21) return '3 weeks';
    if (d === 30) return '30 days';
    return d + (d === 1 ? ' day' : ' days');
  }

  /* ── how long before the venue may ask the same act again ──────────
   *
   * `venue_lineup.NUDGE_COOLDOWN_HOURS` is the authority and
   * `tests/js/the_ask_cooldown_is_one_number.js` fails if this copy
   * drifts from it -- the guard the taxonomy lists and the offer window
   * already have, and the reason it is needed here is that the number
   * reached the screen as a LITERAL in five sentences. The server has
   * interpolated its own three since they were written, so moving the
   * constant changed what the gate did and not one word of what the
   * venue was told it did; the sentences would have gone on saying 48
   * while the gate refused for 72, and nothing fails when a sentence
   * lies (CLAUDE.md, of the offer window's own "24 hours").
   *
   * Why a constant here rather than a field on every feed: the cooldown
   * is one platform number, not a venue's or a gig's, and the four
   * surfaces that name it draw from four different feeds. Threading it
   * through all four would be four payload additions, four `typeof`
   * guards and four chances for a surface to be forgotten and silently
   * fall back -- the inert-fix shape. Where the live number IS already
   * free, the response of the ask itself (`cooldown_hours`), it is
   * preferred over this default and passed to the speller below.
   */
  var COOLDOWN_HOURS = 48;

  /* "48 hours", "3 days", "30 minutes" -- the one speller for this
   * window, in the venue's words.
   *
   * Its Python twin is `venue_lineup.cooldown_label`, and the test
   * compares the two value by value, because the refusal arrives from
   * the server and the sentence explaining it is drawn by the browser:
   * a 429 reading "72 hours" under a note reading "3 days" is one
   * window described two ways.
   *
   * NOT `offerWindowText`, which answers 48 with "2 days". Both are
   * right for their own question and the difference is deliberate: the
   * offer window is picked by the venue from a list whose own options
   * are named in days and weeks, while this is a short fixed gap the
   * owner named in hours (2026-12-04: *"48 hours is default time"*) and
   * every sentence here reads "in the last N hours". Unifying the two
   * would silently re-word three sentences, so the test pins
   * `cooldownText(48) === '48 hours'` to make that attempt fail rather
   * than land.
   *
   * A missing or unusable value reads as the default rather than as
   * nothing: these sentences are the explanation beside a greyed-out
   * name, and an empty one leaves the venue wondering where the act
   * went -- the complaint the chase list exists to answer. */
  function cooldownText(hours) {
    var h = Number(hours);
    if (!isFinite(h) || h <= 0) h = COOLDOWN_HOURS;
    if (h < 1) {
      var m = Math.max(1, Math.round(h * 60));
      return m + (m === 1 ? ' minute' : ' minutes');
    }
    /* Hours up to two days, days beyond. 48 stays "48 hours" because
       that is what it has always said and what the owner calls it; 72
       reads "3 days" rather than "72 hours", which is where counting
       hours stops being how anybody says it. */
    var hh = Math.round(h);
    if (hh <= 48) return hh + (hh === 1 ? ' hour' : ' hours');
    var d = Math.round(hh / 24);
    return d + (d === 1 ? ' day' : ' days');
  }

  /* The four sentences that name it. Built here rather than written out
     in `TEXT`, so there is one place the number enters the copy -- and
     exported as functions as well, because two of the four are drawn
     after the ask POST, whose response carries the live number.

     `askSkipTail` is the shared tail: the Line-Up panel's per-night note
     and `venue.create-gigs.js`'s multi-date one differ in their first
     half and said this identical sentence twice, which is how the fourth
     copy of the number got there. */
  function askSkipTail(hours) {
    return 'An act asked in the last ' + cooldownText(hours)
      + ' is skipped automatically.';
  }
  function askedTitleText(hours) {
    return 'Already asked about this date. You can ask again after '
      + cooldownText(hours) + '.';
  }
  function askRowAskedText(hours) {
    return 'asked in the last ' + cooldownText(hours);
  }
  function askCoolingNote(n, hours) {
    var c = parseInt(n, 10) || 0;
    return c + ' asked in the last ' + cooldownText(hours);
  }

  /* "4 nights with nobody picked are left exactly as they are. ..." --
     the count is the venue's, the sentence is one constant, so the
     button's hover and the confirmation cannot come to describe the
     same nights two ways.

     Returns '' for 0 or less, which is what lets both callers
     concatenate it unconditionally. The tail is read through a `||`
     for the reason `venue-lineup.js` reads `sendOffersNote` that way:
     a browser can hold a stale copy of one file beside a fresh copy of
     another, and this sentence is built by CONCATENATION, where a
     missing constant stringifies to the literal word "undefined" next
     to a real number of real nights. */
  function unpickedNote(n) {
    var k = parseInt(n, 10) || 0;
    if (k <= 0) return '';
    return k + (k === 1 ? ' night with nobody picked is '
                        : ' nights with nobody picked are ')
      + (TEXT.unpickedNoteTail
         || 'left exactly as they are \u2014 nothing is sent and the '
            + 'date is not opened up to other artists.');
  }

  /* Whole days from today until a venue-local `YYYY-MM-DD`, in the
     BROWSER's clock.

     Deliberately not the server's: `gigs.date` is venue-local naive text
     and this droplet runs in UTC, so asking the server would be the
     three-clocks bug (CLAUDE.md). The venue user's browser is in the
     venue's timezone far more reliably than the server is -- the same
     reasoning the unpublished-drafts banner already uses.

     Built field by field rather than `new Date('2026-11-26')`, and the
     reason is CROSS-BROWSER, not arithmetic: ES5 parsed a date-only
     string as local time and ES2015 as UTC, and Safari carried the old
     behavior for years. The explicit form gives one answer everywhere.
     
     It is NOT what makes the count right -- `Math.round` is. A UTC
     misparse shifts the difference by the venue's offset, under half a
     day, which rounds away; a mutation run swapped the two forms and
     every assertion still passed, in Pacific, across 400 consecutive
     days. That rounding is load-bearing for a different reason: a DST
     boundary inside the span makes the true difference n*24 +/- 1 hour,
     and without rounding every count across one would be off by one. */
  function daysUntil(dateStr) {
    var m = String(dateStr || '').match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (!m) return null;
    var gig = new Date(parseInt(m[1], 10), parseInt(m[2], 10) - 1,
                       parseInt(m[3], 10));
    var n = new Date();
    var today = new Date(n.getFullYear(), n.getMonth(), n.getDate());
    return Math.round((gig - today) / 86400000);
  }

  /* The windows that fit before this gig, longest-first cap included.
     Mirrors `venue_lineup.clamp_offer_window`: the server clamps
     whatever arrives, and this keeps the dialog from offering a setting
     that would silently be shortened. */
  function offerWindowOptions(dateStr) {
    var days = daysUntil(dateStr);
    if (days === null) {
      return { choices: OFFER_WINDOW_CHOICES_HOURS.slice(),
               capped: false, capHours: null };
    }
    var cap = Math.max(MIN_OFFER_WINDOW_HOURS, days * 24);
    var fits = OFFER_WINDOW_CHOICES_HOURS.filter(function (h) {
      return h <= cap;
    });
    if (!fits.length) {
      /* A gig today or tomorrow: the cap itself is the only answer. */
      return { choices: [cap], capped: true, capHours: cap };
    }
    return { choices: fits,
             capped: fits.length < OFFER_WINDOW_CHOICES_HOURS.length,
             capHours: cap };
  }

  /* "Slot 2 · 9:00 PM" for a dropdown option, and `slotSentence` for the
     same slot inside a confirmation sentence, which must not carry the
     interpunct. Built in one place so the dialog and the option it came
     from cannot name different slots. */
  function slotLabel(sl) {
    sl = sl || {};
    return 'Slot ' + (sl.slot_number == null ? '?' : sl.slot_number)
      + (sl.start_time ? ' · ' + fmtTime(sl.start_time) : '');
  }

  function slotSentence(sl) {
    sl = sl || {};
    return 'Slot ' + (sl.slot_number == null ? '?' : sl.slot_number)
      + (sl.start_time ? ', ' + fmtTime(sl.start_time) : '');
  }

  /* When this act answered. The two feeds spell it differently
     (`roster_for_gig` returns `declared_at`, the venue-wide availability
     feed returns `marked_at`) and both surfaces need the same ordering, so
     the normalizing happens once rather than at each reader. */
  function declaredAt(a) {
    a = a || {};
    return String(a.declared_at || a.marked_at || '');
  }

  /* Which control the venue gets for one available act.
   *
   * `picked` is falsy, `true`, or the pick row itself (the Line-up tab has
   * one from `/lineup/picks` and reads `slot_number` off it; the modal's
   * roster row carries `picked` and `picked_slot_number` on the act).
   *
   * 'booked'  already holds a committed slot on this gig -- not pickable,
   *           and not an error either.
   * 'picked'  pencilled in; the control is Un-pick.
   * 'noslot'  nothing open tonight that this act can play. SAY so rather
   *           than offer a Pick the server refuses: the act may have
   *           answered before the slots were re-typed. `blockedByOffer`
   *           distinguishes the OTHER reason the list can be empty
   *           (2026-12-02): every slot this act matches is already out to
   *           somebody else, so `pick` refuses it. Same empty list, two
   *           opposite sentences -- one says the act does not fit the
   *           night, the other says the night is spoken for and this act
   *           is the fallback.
   * 'choose'  the venue picks the slot. Render the dropdown -- ALWAYS,
   *           down to a single matching slot on a single-slot night.
   *
   * There is no bare-Pick case any more (2026-12-03). It went in the
   * morning as "one matching slot, nothing to choose", was narrowed the
   * same afternoon to "...on a night that has only one slot", and the
   * owner then asked for it twice in the other direction: *"let's be
   * consistent, even though there is only one slot open, show the
   * pulldown and default to that slot, as it's the only one
   * available"*, and *"on Dec 5, only 1 slot gig, display the bubble on
   * the line in Gig Line-Up tab same as multi slot"*. The reasoning
   * behind the old split was that a one-option dropdown controls
   * nothing; the reasoning against it is better -- a bare Pick never
   * NAMES the slot, so a venue reading two nights side by side got two
   * different controls for one gesture, and the one with less
   * information was on the night with less context.
   *
   * `opts.nightFull` picks the sentence for an empty list when the
   * reason is the NIGHT and not the act. Default false: a caller that
   * cannot tell gets the old wording, which is the wording for the
   * reason it can still see.
   */
  function pickState(a, picked, opts) {
    a = a || {};
    opts = opts || {};
    var slots = a.matching_slots || [];
    var isPicked = !!picked || !!a.picked;
    var num = (picked && picked.slot_number)
      || a.picked_slot_number || null;
    if (a.already_on_this_gig && !isPicked) {
      /* The slot NUMBER rides along (2026-12-03): *"Test Artist New
         should show -Booked for Slot 2 or something"*. On a multi-slot
         night a bare "Already booked" never said which slot, the same
         thing that was wrong with the bare Pick button beside it. It is
         null on a legacy single-slot gig, where there is nothing to
         name, and `bookedLabelFor` falls back accordingly. */
      return { kind: 'booked', slots: [],
               slotNumber: a.booked_slot_number != null
                 ? a.booked_slot_number : null,
               slotStatus: a.booked_slot_status || '',
               slotId: 0 };
    }
    if (isPicked) {
      return { kind: 'picked', slots: slots, slotNumber: num, slotId: 0 };
    }
    /* THEY ANSWERED, AND THE ANSWER WAS NO (2026-12-04).
     *
     * Below `booked` and `picked` and above everything else. A booking is
     * a fact and outranks a stale decline -- the two answers are kept
     * exclusive by `mark_unavailable`, so a row carrying both is history,
     * and what the venue needs to read is that this act is ON the night.
     * A PICK outranks it for the same reason: the venue chose this act,
     * and if that pick is now wrong the fix is to un-pick it, which the
     * picked arm offers and this one does not.
     *
     * Above `noslot` and `choose`, which is the whole point: those two
     * answer *"could this act play tonight"*, and that is the wrong
     * question about an act that has already said it will not. `askState`
     * made exactly this call on 12-02 for the chase list -- *"a cooldown
     * and a bad fit are both about whether a question would work, and
     * this one is about a question already answered"* -- and the same
     * reasoning puts it here.
     *
     * No slots ride along, so no caller can draw a pulldown from this
     * state. The server already sends `matching_slots: []` for these
     * rows; emptying it here too means a stale payload cannot produce a
     * Pick button on a refusal. */
    if (a.said_no) {
      return { kind: 'saidno', slots: [], slotNumber: null, slotId: 0 };
    }
    if (!slots.length) {
      /* Order matters: a full night is full whatever this act plays, and
         `blocked_by_offer` cannot be true when nothing is open anyway. */
      return { kind: 'noslot', slots: slots, slotNumber: null, slotId: 0,
               nightFull: !!opts.nightFull,
               blockedByOffer: !opts.nightFull && !!a.blocked_by_offer };
    }
    /* One slot or five, the control is the same. `slotId` rides along so
       a caller that wants the resolved id without reading the select
       (the one-option case) has it. */
    return { kind: 'choose', slots: slots, slotNumber: null,
             slotId: slots.length === 1
               ? (parseInt(slots[0].slot_id, 10) || 0) : 0 };
  }

  /* Which controls the venue gets for one act it has NOT heard from.
   *
   * `canOffer` is separate from `kind` on purpose: Offer Slot is offered
   * whether or not Ask is, because the two are refused for different
   * reasons. The 48-hour cooldown silences Ask and says nothing about
   * offering a slot.
   *
   * 'saidno' the act has answered, and the answer was no. Checked
   *          FIRST, because it outranks every other reason: a cooldown
   *          and a bad fit are both about whether a question would work,
   *          and this one is about a question already answered
   *          (2026-12-02). Before `gig_artist_declines` reached this
   *          file the venue's chase list showed such an act as "no reply
   *          yet" with a live Ask beside it, which is the complaint the
   *          whole feature exists for.
   * 'nofit'  nothing open tonight fits this act. Both gestures would be
   *          refused, so neither is offered.
   * 'draft'  an artist cannot SEE an unpublished date: Ask would mail a
   *          link that 404s and Offer Slot would offer a gig that does not
   *          exist for anybody. Both doors answer 409 and the screen says
   *          so instead of handing over two clicks that fail.
   * 'ask'    both gestures are live.
   * 'asked'  asked already; inside the cooldown.
   * 'waiting'not asked, but the server says no (an older payload, or a
   *          reason it has not spelled out) -- the honest label.
   */
  function askState(a, opts) {
    a = a || {};
    opts = opts || {};
    var slots = a.matching_slots || [];
    var fits = a.matches_a_slot !== false;
    /* Before the fit test, deliberately. An act that said no may also be
       a bad fit, and "does not fit this night" would be a true sentence
       answering the wrong question -- the venue's next move is to ask
       somebody else either way, and only one of the two sentences tells
       it that this act has already replied. */
    if (a.said_no) {
      return { kind: 'saidno', slots: [], canOffer: false };
    }
    if (!fits) {
      return { kind: 'nofit', slots: [], canOffer: false };
    }
    if (opts.draft) {
      return { kind: 'draft', slots: slots, canOffer: false };
    }
    var locallyAsked = !!opts.locallyAsked;
    /* `can_nudge` is the server's answer to both reasons a nudge is
       refused -- nothing open that this act fits, and the cooldown it is
       already inside. Absent (an older API behind a cached page), fall
       back to the fit test so the cooldown surfaces as the server's own
       sentence, which is the honest degradation. */
    var askable = (a.can_nudge === undefined ? fits : !!a.can_nudge)
      && !locallyAsked;
    var canOffer = slots.length > 0;
    /* WHY Offer Slot is gone (2026-12-02). `matching_slots` arrives
       already narrowed past any slot with a live offer out, so `canOffer`
       falls false on its own -- but a button that merely disappears is
       indistinguishable from a broken one, which is the lesson
       `_awaitingBlock`'s empty state is already written around. The venue
       reads this beside an "Offer Out" block naming who holds it. */
    var blockedByOffer = !canOffer && !!a.blocked_by_offer;
    if (askable) return { kind: 'ask', slots: slots, canOffer: canOffer,
                          blockedByOffer: blockedByOffer };
    return {
      kind: (locallyAsked || a.nudged_at) ? 'asked' : 'waiting',
      slots: slots, canOffer: canOffer, blockedByOffer: blockedByOffer,
    };
  }

  /* "This act was the Nth to answer", computed across the WHOLE list
   * rather than from the display order -- which is the point: a picked act
   * is hoisted to the top whatever time it answered (so a pick never hides
   * behind Show More), and it must still show that it was seventh.
   *
   * Keyed by `waitlist_id` where there is one, falling back to
   * `artist_id`, because the venue-wide feed and the per-gig roster both
   * carry the first and only the second is guaranteed.
   */
  function responseOrder(list) {
    var ix = new Map();
    /* An act that is simply BOOKED on the night has no answer to be Nth
       of (2026-12-03): it was folded into this list so the venue sees
       everyone on the date in one place, and it carries no
       `declared_at`. Left in, it sorts to the front on an empty string
       and takes #1 from the act that really did answer first. */
    (list || []).slice()
      .filter(function (a) { return !!declaredAt(a); })
      .sort(function (a, b) {
        return declaredAt(a).localeCompare(declaredAt(b));
      })
      .forEach(function (r, i) {
        ix.set(r.waitlist_id != null ? r.waitlist_id : r.artist_id, i + 1);
      });
    return ix;
  }

  function orderKey(a) {
    a = a || {};
    return a.waitlist_id != null ? a.waitlist_id : a.artist_id;
  }

  /* Which (gig, act) pairs this PAGE has already asked.
   *
   * Shared, not per-surface, because both surfaces are on the same page
   * (`venue-create-gigs.html` carries the Line-up tab and the gig modal).
   * A venue that presses Ask in the bubble and then opens the Line-up tab
   * must not be offered the same Ask again -- it would be refused by the
   * 48-hour cooldown and read as a broken button rather than as "you
   * already did that".
   *
   * The SERVER is the authority: `can_nudge` comes back false for the
   * whole cooldown and survives a reload, which this Set does not. This
   * only covers the gap between a click and the next fetch.
   */
  var _asked = new Set();

  function askedKey(gigId, artistId) {
    return (parseInt(gigId, 10) || 0) + ':' + (parseInt(artistId, 10) || 0);
  }

  function markAsked(gigId, artistId) {
    _asked.add(askedKey(gigId, artistId));
  }

  function wasAsked(gigId, artistId) {
    return _asked.has(askedKey(gigId, artistId));
  }

  /* Every sentence either surface says about a row, in one place, because
     a tooltip that reads differently on two screens is the same bug as a
     button that behaves differently. */
  var TEXT = {
    /* NOT shortened to a bare "Booked" (tried 2026-12-03): the slot rows
       further down the same modal already render that word as their own
       status chip, so one word would mean two things on one screen --
       and `the_two_surfaces_function_the_same.js` catches it, which is
       what that check is for. The slot-naming form is composed by
       `bookedLabelFor` instead, from `bookedSlotLabel`. */
    bookedLabel: 'Already Booked',
    bookedSlotLabel: 'Booked for Slot',
    /* The statement is shared; the WAY OUT is not, and that is not a
       drift (2026-12-03). The gig modal has the slot rows directly
       below this one, so "the slot below" points at something real
       there; the Line-Up tab has no slot controls at all, and the owner
       read the same sentence on it as an instruction he could not
       follow -- *"this isn't correct, can't do anything on this page"*.
       Both tails live here, so the choice is a property of the surface
       rather than a sentence either file writes for itself. */
    bookedTitle: 'This act already holds a slot on this date. Nothing on '
      + 'this panel changes a booking \u2014 ',
    bookedFixBelow: 'cancel the slot below to free it up.',
    bookedFixRow: 'cancel the slot to free it up by clicking anywhere on '
      + 'this row.',
    openNightTitle: 'Open this night to see its slots, its line-up and '
      + 'the ways to change them. Nothing is sent by opening it.',
    pickedLabel: 'Picked',
    unpickLabel: 'Unpick',
    pickLabel: 'Pick',
    noSlotLabel: 'No Matching Slot',
    /* 2026-12-03, the owner, of Fifty Proof on gig 780 while slot 1 sat
       open: *"slot 1 is unbooked and Fifty Proof says same thing ... it
       should have dropdown so user can choose slot 1 for them"*. The
       label was TRUE -- slot 1 asks for Solo/Duo and that act is a Full
       Band -- and said nothing about which requirement it failed, so a
       correct refusal read as a broken screen. `noSlotWhy` spells out
       what the open slots ask and what this act is, purely
       descriptively: no second copy of the matcher, which is the drift
       `_artistMatchesSlot` already exists to avoid. */
    noSlotTitle: "No open slot on this date matches this act's type.",
    noSlotWhyLead: 'This act does not match what the open '
      + 'slot asks for.',
    noSlotWhySlot: 'asks for',
    noSlotWhyAct: 'This act is',
    noSlotWhyFix: 'Edit the gig to change what the slot asks for, or '
      + 'pick an act that matches it.',
    /* The THIRD reason the matched list comes back empty, and the one
       that is not about this act at all (2026-12-03): every slot on the
       night is taken, so there is nothing to pick anybody for. Read as
       `noSlotLabel` it says the act does not suit a night it may suit
       perfectly -- the same inversion `promisedLabel` was added for --
       and it is the state the owner's own flow ends in: *"after slot 1
       is booked, the top artist section remains, but the pulldowns are
       gone since the slots are all booked"*. The second sentence is
       there because the way back is on this very modal, in the slot
       rows below. */
    nightFullLabel: 'Night Is Full',
    nightFullTitle: 'Every slot on this date is taken, so there is '
      + 'nothing left to pick an act for. Cancel a slot below and it '
      + 'opens again here.',
    /* The night is spoken for, not a bad fit (2026-12-02). A slot with an
       offer out is still `status='open'` -- accepting is what books it --
       so every "which slots are free" query read it as offerable, and
       both this label and `pick` itself had to learn to narrow. The
       sentence points at the act holding it rather than naming them,
       because the Offer Out block sits directly above and does. */
    promisedLabel: 'Slot Offered Out',
    promisedTitle: 'Every slot this act could play is already offered to '
      + 'somebody else, and they can still accept. Revoke that offer and '
      + 'this act becomes pickable again.',
    promisedNote: 'Nothing to offer them while this night\u2019s offer is '
      + 'open \u2014 Ask still works, and tells them it is availability '
      + 'you are collecting.',
    pickChooseTitle: 'Pencil this act into the slot you choose. Nothing is '
      + 'sent until you finalize.',
    preferredLabel: 'your artist',
    pickedBadge: 'PICKED — NOT SENT',
    askLabel: 'Ask',
    askTitle: 'Email this act and ask whether they can play this date. '
      + 'Nothing is held and nothing is booked.',
    /* TITLE CASE ACROSS THIS COLUMN (2026-12-03, the owner, of the draft
       one: *"we have 'Publish to ask', capitalize by the way."*).
    
       Capitalized as a SET, not just the label he named. These five are
       the one status/action cell on a chase row -- exactly one of them
       shows at a time -- and CLAUDE.md records the same decision for the
       gig modal's four (`No Matching Slot`, `Night Is Full`, `Slot
       Offered Out`, `Already Booked`) with the reason stated in reverse:
       *"one lower-case label among them reads as a fault."* Capitalizing
       his one and leaving "No reply yet" and "Not available" beside it
       would be that fault, arrived at deliberately. */
    askedLabel: 'Asked',
    /* The number comes from `COOLDOWN_HOURS` through `cooldownText`, so
       this key and `gfLineupRow.askedTitleText(hours)` cannot say it
       differently. The key is what the four render sites read when they
       have no live number -- a stale module beside a fresh one has no
       function to call, and `_esc(undefined)` would put the word
       "undefined" in a title attribute. */
    askedTitle: askedTitleText(COOLDOWN_HOURS),
    /* The multi-date picker's version of the same fact, Title Case
       because it sits beside "N Artist(s) Could Answer" (2026-12-04, the
       owner: *"maybe we make this red letters, capitalize all words in
       these phrases, and add how much time user has to wait before
       sending again"*). RED, because it is the reason a date arrives
       unticked -- the one thing on that row the venue has to notice. */
    askedAgainLabel: 'Already Asked',
    /* "Can ask again in 44h" / "in 2d 4h", from the SERVER's hours.
       `nudge_again_in_hours` is computed in UTC in `awaiting_reply`,
       because `nudged_at` is a naive UTC string and `new Date(str)`
       reads it as local -- which would under-report the wait by the
       venue's whole UTC offset. Null means no wait, and prints
       nothing. */
    askAgainPrefix: 'Can Ask Again In ',
    waitingLabel: 'No Reply Yet',
    /* THE DRAFT CHIP IS NO LONGER REACHED, and is kept anyway.
    
       `draftLabel` reads where the Ask button goes on a chase row. As of
       2026-12-04 neither surface renders a chase list for a draft at all,
       so nothing draws it -- the owner called the list out: *"what's confusing is the DRAFT
       gigs have the 'Show the 2 you could ask' ... But, they can't ask
       anyone since it's a draft gig, so this option should go away."*
       KEPT rather than deleted with the arms that print it, which is the
       opposite of the call made for `roster_only_sql` the day before --
       and the difference is what happens if the gate changes. A deleted
       SQL visibility rule gets re-called and re-hides a calendar; a
       deleted chase-row arm makes the row fall through to `else`, which
       draws a live Ask button that the server answers 403. So the
       defensive arm stays, the gate is where the behavior is tested
       (`_chaseBlock`'s caller and `_awaitingBlock`'s first branch), and
       the label is Title Cased with its siblings because if it ever
       shows again it must not be the odd one out.
    
       `draftWhy` is what the venue gets instead -- one sentence naming
       BOTH ways forward, because the owner's question was *"how do we get
       the Venue User to understand these options?"* and the answer is to
       put them side by side at the moment the choice matters:
    
         - PUBLISH, and the whole roster can answer; or
         - HOLD, which publishes the date but lets nobody book it while
           it is offered privately, act by act. That is his own reading:
           *"instead of Draft Gig, they should use the Hold Gig feature,
           which means the gig is live, everyone can see it, but nobody
           can book it since it's being held."*
    
       Deliberately not a third mechanism. Hold Gig already does exactly
       what he described -- *"Offer this gig privately to your preferred
       artists first. Top of list goes first; each gets 24h to accept
       before the next is offered"* -- accept books them, decline moves
       on. Building a per-artist invitation on an unpublished date would
       mean re-opening the draft gate at five doors, one of which was a
       real bug: until 2026-11-20 `/hold/respond/{token}` let an artist
       book an unpublished gig. */
    draftLabel: 'Publish To Ask',
    /* STILL REACHED, by the multi-date ask panel: it lists several
       nights, disables a draft one, and uses this as the disabled
       checkbox's tooltip beside the words DRAFT - PUBLISH FIRST. That
       panel is a different control from the chase list and is correct as
       it stands, so removing this broke it -- caught the same minute. */
    draftTitle: 'Publish this date first. An act cannot see an unpublished '
      + 'gig, so there is nowhere to send them yet. Hold Gig publishes it '
      + 'with nobody able to book it, if you would rather offer it '
      + 'privately first.',
    /* `draftWhy` IS RETIRED. It was one sentence naming both ways
       forward from a draft, printed on the draft card and in the gig
       modal's roster panel. The owner liked the content and not the
       placement: *"i like this but it's also confusing. can you write
       this text in the appropriate hover text area over Draft and Hold
       Gig buttons, etc..."*

       He is right that it read as a wall of text on a card nobody had
       asked a question of. An explanation belongs on the control it is
       about, read at the moment the choice is made -- so it was split in
       two and moved to the `data-tooltip` on each pill: the Save as
       Draft one says what a draft costs and how to leave it, the Hold
       Gig one says what holding does and that it can be set up before
       publishing. Neither repeats the other.

       Split rather than duplicated, because a tooltip that explains two
       controls is the same wall of text in a smaller box. */

    /* They answered, and the answer was no (2026-12-02). Its own
       sentence because the venue does something different about it: a
       silence is worth chasing and a no is not, and the Ask button is
       gone for the same reason the three automatic senders have skipped
       such an act for months. */
    /* 2026-12-04, the owner's own words for this: *"we could replace that
       with 'responded can't play' or something"*. ONE spelling, read by
       all three surfaces that print it -- the chase list, the Line-up
       tab's rows and now the gig modal's roster -- because two wordings
       for one fact on one screen is worse than either. It also matches
       the artist side, where the button, the badge and the bubble all say
       "Can't Play" (`gfCantPlayTitle`): the venue now reads back the same
       phrase the act pressed. */
    saidNoLabel: 'Responded \u2014 Can\u2019t Play',
    /* The send dialog's own line for the same state. Lower case and
       phrased as a reason, like its siblings (`sendRowAvailable`,
       `sendRowNoReply`), because it is printed after the act's name as
       an explanation of why there is no tick beside it. */
    sendRowSaidNo: 'told you it cannot play this date',
    saidNoTitle: 'This act has told you it cannot play this date. Nothing '
      + 'more will be emailed to it about this night \u2014 the automatic '
      + 'reminders skip it too.',
    nofitLabel: 'Does not fit this night',
    nofitTitle: "Nothing open on this date matches this act's type or "
      + 'line-up, so it could not be picked even if it answered.',
    offerLabel: 'Offer Slot',
    sendNightLabel: 'Send Offer For This Night',
    /* 2026-11-23, the owner, looking at the old confirmation -- *"Send
       offers to Test Artist New for this date? Each one gets an email
       they can accept or decline. This cannot be un-sent."*:

         *"what's this for? Is this the nudge button we talked about?...
         this text doesn't say what this is for. i guess this let's the
         artist have the date if they respond? don't like that."*

       Two separate failures. It never said that ACCEPTING IS WHAT
       BOOKS THEM, which is the only thing the venue needs to know at
       that moment; and it said nothing about what happens when they do
       not, which is where the fear came from. An act can only accept
       the slot this venue picked it for -- `pick` refuses a second act
       on one slot -- and a decline offers the slot to nobody, because
       the hold rotation only sees `source='hold'` rows and the acts
       that were not picked are still `source='availability'`. Both
       facts are now in the sentence. */
    /* PUBLISHING, SPELLED ONCE (2026-12-03). The owner asked for these
       buttons on four surfaces -- the calendar banner, its expanded date
       rows, the Line-Up tab's unpublished strip and its date rows, and
       the draft cards on that board -- *"the user can do everything in
       all places so they don't have to click around everywhere."* Four
       surfaces is four chances for the same button to be called three
       things, which is exactly what `bookedLabelFor` and
       `gfAvailabilityTitle` exist to prevent.

       "Publish All Gigs" is his rename of "Publish All", and it is
       applied wherever the bulk button appears. */
    /* THE FILL DECIDES THE TEXT (2026-12-03, the owner: *"Publish This
       Gig buttons, text needs to be black with this green button. do
       this for all."*).

       He is restating a rule this tree already has.
       `.calendar .gig.open` fills with this same `#10b981` and sets
       `color:#000000`, and `artist-availability-bulk.js` names the pair
       `ON_GREEN`/`ON_RED` for exactly this reason -- light text on this
       green is washed out, which is why black is right here and white is
       right on the red.

       Applied to "Publish All Gigs" too, though he named the per-gig
       button: the two sit side by side in the same strip, and one green
       pill with white text beside another with black reads as a
       rendering fault. Named beside the fill so the two cannot be
       changed apart -- the same reason that bulk module names them. */
    publishFill: '#10b981',
    publishOnFill: '#000000',
    publishAll: 'Publish All Gigs',
    publishAllTitle: 'Publish every unpublished date on your calendar. '
      + 'Artists can see them straight away; nothing is emailed unless '
      + 'you ask for it in the next step.',
    publishOne: 'Publish This Gig',
    publishOneTitle: 'Publish just this date. Artists can see it straight '
      + 'away, and the next step asks whether to email anybody about it.',
    /* The draft card's own line, replacing the counts line. The owner:
       *"on the Draft dates we have Amber now, we still show 'Nobody
       available yet...' line of data, nobody has seen this so this info
       is worthless. How about replacing this line with 'DRAFT GIG -
       Publish it so your artists can add their availability'."*

       He is right about why: every count on that line is zero BECAUSE
       the night is unpublished, so the line reported the consequence of
       the state instead of the state. It also carries the word DRAFT,
       which matters more than it looks -- the DRAFT chip beside the
       title was removed in the same change at his request, and this is
       now the only place the card SAYS it in words. The amber edge is
       the second cue, not the first: the owner is colour-blind. */
    draftCardLine: 'DRAFT GIG \u2014 Publish it so your artists can add '
      + 'their availability',
    sendOffersNote: 'Each act you tick gets an email naming the slot, '
      + 'the time and the pay. Accepting is what BOOKS them \u2014 the '
      + 'slot is held for them until the offer runs out. Nobody else can '
      + 'take it meanwhile, and if they decline or run out of time you '
      + 'are told and the slot is offered to nobody automatically. This '
      + 'cannot be un-sent.',
    sendOffersHeading: 'Send this night\u2019s offers to:',
    /* 2026-11-30, the owner, on the per-night Send Offer button and
       Finalize Calendar: *"what happens to gigs that dont have an
       artist selected? do they go live and any artist can book? dont
       think so as this user curates own calendar. i would like these
       two paths to tell user exactly what happens when pushing"*.

       He is right, and "nothing" was the one fact neither path said.
       Worth saying because the instinct it corrects is the expensive
       one -- that pressing send publishes the rest of the calendar to
       whoever books first. Three separate things hold an unpicked
       night shut at a `venue_books` venue, and all three are server
       side: `booking_mode.block_direct_booking` 409s an artist on all
       three booking doors; the three automatic blasts and the 6am
       digest are gated off by `not_venue_books_sql`; and
       `venue_lineup.finalize` only ever iterates `picks_for_venue`, so
       a night with no pick is not in its loop at all. It keeps
       collecting availability until the venue picks somebody.

       Said on BOTH paths from these constants rather than typed into
       each: the two surfaces reach the same `finalize`, and a venue
       reads whichever button it happened to press. */
    /* 2026-12-05, the owner, of the line printed beside this button:
       *"This text should be removed and put as the hover text for 'Send
       Offer For this NIght', like: 'Emails your selected artist(s) above
       an offer to book this gig. Artist(s) you did not pick are not told
       and we will continue collecting availability information.'"*

       His wording, with one clause kept from the sentence it replaces:
       *the date is not opened up for other artists to book*. CLAUDE.md
       singles that fact out as load-bearing -- the expensive
       misunderstanding here is a venue that believes sending publishes
       the rest of its calendar to whoever books first, and a venue that
       believes that does not press the button. His own *"we will
       continue collecting availability information"* says the same thing
       from the other side, so the two together leave no reading in which
       the night changes hands.

       Read by THREE surfaces (CLAUDE.md): this tab's per-night bar, the
       gig modal's own Send button, and the send dialog both of them
       open. A venue reads whichever it happened to press. */
    sendNightTitle: 'Emails your selected artist(s) above an offer to '
      + 'book this gig. Artist(s) you did not pick are not told and we '
      + 'will continue collecting availability information \u2014 the '
      + 'date is not opened up for other artists to book.',
    /* The DISABLED button's reason (2026-12-04). It says what to do, not
       just that the button is off -- a greyed control with "nothing to
       finalize" on it tells the venue the state it can already see. */
    finalizeNothingTitle: 'Nothing is picked yet, so there is nothing to '
      + 'send. Open a night below and pick an act for it \u2014 picking is '
      + 'private, and this button is what sends the offers.',
    finalizeTitle: 'Emails the offers for every act you have picked, '
      + 'across every published night at once. Nights with nobody '
      + 'picked are left alone: nothing is sent and nothing is opened '
      + 'up to other artists.',
    unpickedNoteTail: 'left exactly as they are. No offers go out, '
      + 'nobody is told, and the date is not opened up for other '
      + 'artists to book \u2014 it stays on your board collecting '
      + 'availability until you pick someone.',
    untickedNote: 'Acts you leave un-ticked are not told anything. They '
      + 'stay on your list as available for this date, so you can send '
      + 'to them later.',
    /* 2026-11-24. The venue pressed Send Offers and the panel went back
       to "No act has marked itself available for this date yet", because
       a finalized pick leaves the roster by design. These are the words
       for the state that was missing. */
    offerOutHeading: 'Offer Out',
    /* THE NIGHT IS BOOKED (2026-12-02, the owner: *"dec 5 gig is booked.
       gig lineup tab, this gig should be colored red, so user sees its
       booked, and we should show the artist in a bubble like the other
       pending dates shown, use the red color so we are consistent"*).

       Distinct from `bookedLabel` / `bookedTitle` above, which label the
       disabled Pick button on ONE act's row -- *"Already booked"* is
       about that act, and these are about the date. The red is the
       calendar's own booked red (`.calendar .gig.booked` is #ef4444 ->
       #b91c1c with a #fca5a5 edge), which is what "consistent" meant:
       the one night the venue sees as red on its calendar must not be
       the grey undecided card on this tab. */
    boardBookedLabel: 'Booked',
    boardBookedTitle: 'This act is booked on this date. Nothing on this '
      + 'tab can change that \u2014 cancel the booking from the gig '
      + 'itself.',
    offerOutTitle: 'This act has been emailed an offer for the slot named '
      + 'here. Accepting books them. Nobody else can take the slot while '
      + 'the offer is open.',
    revokeLabel: 'Revoke Offer',
    revokeTitle: 'Take the offer back before they answer. They are '
      + 'emailed to say so, the slot is freed, and they stay on your '
      + 'list as available for this date \u2014 so you can send again '
      + 'with a different slot or a longer window.',
    revokeConfirmTitle: 'Take this offer back?',
    revokeConfirmNote: 'They are emailed to say the offer has been '
      + 'withdrawn, and the date stops being held for them. They stay on '
      + 'your list as available for it, and still picked, so you can send '
      + 'again. An offer they have already accepted cannot be revoked '
      + '\u2014 cancel the booking instead.',
    /* 2026-11-24: after a decline or an expiry the row is a dead end --
       `pick` refuses it and `invite_to_slot` cannot see it -- so the one
       thing a venue naturally does after an offer nobody answered (send
       it again, probably with a longer window) was impossible. This puts
       the act back on the board; the send is still Send Offers. */
    reopenLabel: 'Offer Again',
    reopenTitle: 'Put this act back on the date as available, so you can '
      + 'pick a slot and send a new offer with its own window. Nothing is '
      + 'sent to them by this \u2014 there is nothing to tell them, since '
      + 'the old offer is already over.',
    offerDeclinedLabel: 'Declined',
    offerExpiredLabel: 'No answer in time',
    offerAcceptedLabel: 'Accepted \u2014 Booked',
    offerReminderNote: 'reminder sent',
    /* 2026-11-27. An offer the server will refuse, while the panel's own
       clock says there is time left. The three reasons are the ones
       `offered_slots` returns; the artist-facing sentences for the same
       three are `gfOfferedSlot`'s, and they are not the same sentences --
       this half is addressed to the venue, which can act on it. */
    offerDeadNote: function (reason) {
      if (reason === 'filled') {
        return 'This slot has since been booked by somebody else, so they '
          + 'cannot accept. We will tell them and take the offer back.';
      }
      if (reason === 'retyped') {
        return 'This slot no longer matches their act, so they cannot '
          + 'accept. We will tell them and take the offer back.';
      }
      return 'The slot this offer was for is no longer on this night, so '
        + 'they cannot accept. We will tell them and take the offer back.';
    },
    /* 2026-11-23, the owner: *"can we make the timeframe user
       adjustable? 24 hours is too fast. the user might be ok with 2
       weeks! if we have it on this offer popup, default to 7 days, but
       make it editable."* */
    sendWindowLabel: 'How long do they have to answer?',
    sendWindowCapNote: 'Shortened to fit \u2014 an offer cannot still be '
      + 'open after the night it is about.',
    /* Two causes reach this, which the first wording only covered one
       of: nothing picked at all, OR picks that cannot be sent yet (one
       whose night changed after the act answered, one already playing).
       `_pickedNames` is non-empty in the second case, so the button is
       shown and the dialog opens on it. The sentence is now true of
       both and leans on the per-row reasons, which name the real
       cause. */
    sendOffersNobody: 'Nothing on this date can be sent an offer yet. '
      + 'Each name below says why \u2014 an act you have not picked a '
      + 'slot for cannot be offered one.',
    sendBlockedNote: 'Everyone who could play this night is here. The '
      + 'greyed names cannot be sent an offer yet \u2014 the reason is '
      + 'beside each one.',
    /* The reason beside a name that is shown but cannot be ticked. Same
       shape as `askRowNofit` / `askRowAsked`, and in this one place for
       the same reason. */
    sendRowAvailable: 'marked available \u2014 pick a slot for them first',
    sendRowNoReply: 'has not answered yet',
    sendRowReaffirm: 'must confirm again \u2014 this night changed after '
      + 'they answered',
    sendRowPlaying: 'already playing this night',
    /* 2026-11-22, the owner: *"or automtick new preferred artists that
       missed initial ask"*. Flagged, not auto-sent, by his choice -- an
       approval silently triggering email is a different promise. */
    newToListLabel: 'New \u2014 never asked',
    newToListTitle: 'You approved this act after you had already asked the '
      + 'others about this date, so it has never been asked. Nothing was '
      + 'sent to them.',
    /* The door out of an empty chase list. The list is scoped to APPROVED
       preferred artists on purpose (`awaiting_reply`) -- a chase list of
       strangers is the blast wearing a different hat, and the blast is
       switched off at a hand-booking venue. So the answer to "there is
       nobody to ask" is to go and approve somebody, and this is the way
       there rather than a sentence telling the venue to find it. */
    /* The batch ask (2026-11-22, the owner: *"this is where we need
       ability to send this out, or choose multiple new gigs to send
       out?"*). One email per artist covering the ticked dates. */
    /* "PREFERRED artists", and not "the nights it could play"
       (2026-12-04). The owner, on every sentence describing this:
       *"make sure it says my preferred artists so the user knows that
       only it's preferred artist would get these emails and all of
       their preferred artist would get this email with the summary of
       the gigs. the hover text also has the text that says something
       about list the nights that the artist can play. this is wrong
       when this list is simply all of the gigs that the venue user
       wants the artist to see, and then they can then click their
       availability."*

       Both corrections matter and the second is the substantive one.
       "the nights it could play" described a per-act filtered list, and
       there is no such filtering: `ask_dates` reads `awaiting_reply`,
       whose `can_nudge` is deliberately NOT narrowed by slot type
       (CLAUDE.md: *"asking an act whether it is free is honest however
       the night is promised"*), and the Ask email does not narrow its
       date table either. So the act receives the dates the VENUE
       ticked, and answers with its own availability -- which is the
       whole point of the gesture. Saying "could play" invited the venue
       to expect the platform had already matched them.

       WHO: only the approved preferred roster, because that is the only
       set `awaiting_reply` draws from -- and every one of them who has
       not answered. Naming that in the label as well as the tooltips,
       since a venue reading just the button should know the audience. */
    askDatesLabel: 'Ask About These Dates',
    /* Title Case (2026-12-04, the owner: *"capitalize all words"*),
       matching every other label in this file -- the four status labels,
       the publish pair, Ask / Asked / No Reply Yet. It was the one
       sentence-case control left on the board. */
    askDatesOpenLabel: 'Ask My Preferred Artists About Several Dates',
    /* THE DISCLOSURE'S OWN TOOLTIP (2026-12-04, the owner: *"make sure
       we have hover text over that button Ask my artists...so user knows
       exactly what it does"*).

       It had one, and it was `askDatesTitle` -- the SEND's tooltip,
       which says each act gets an email. Pressing this button sends
       nothing: it opens a list of nights with tick-boxes, and the button
       inside that list is what mails anybody. A tooltip promising an
       email on a control that only opens a panel is the same class of
       thing as a label that offers what the server refuses, and the
       owner had just reported this button as doing nothing at all, so
       being precise about what a press does matters more here than
       usual. */
    askDatesOpenTitle: 'Opens a list of your upcoming nights with '
      + 'tick-boxes. Nothing is sent by opening it \u2014 you choose the '
      + 'dates and the acts, then press "Ask About These Dates". Each of '
      + 'your preferred artists then gets ONE email listing the dates '
      + 'you ticked, instead of one email per date, and marks which of '
      + 'them they are available for. Only your preferred artists are '
      + 'emailed.',
    askDatesTitle: 'Emails your preferred artists who have not answered '
      + 'yet \u2014 one email each, listing the dates you ticked, and they '
      + 'mark which they are available for. Nothing is held and nothing '
      + 'is booked.',
    /* 2026-11-23, the owner: *"the Find Artists to Add button, make it a
       real button, is it blacked out for a reason? it still works
       though, so it is misleading. maybe call this button 'Search For
       New Artists', maybe more clear this way."* Both: the label is
       theirs, and the control is a real button on both surfaces now
       rather than muted text that still worked. */
    findArtistsLabel: 'Search For New Artists',
    findArtistsTitle: 'Search artists near you and ask them to join your '
      + 'preferred list. Once you approve them they appear here and you '
      + 'can ask them about this date.',
    manageRosterLabel: 'My Artists \u2192',
    manageRosterTitle: 'Open My Artists to invite an act by email, or '
      + 'approve someone who has already asked you.',
    /* The gig modal's own ask (2026-11-23). It used to carry the two
       labels above, as buttons that CLOSED the modal and moved the venue
       to another tab. The owner: *"these buttons arent doing what i
       want. they remove user from this page and dont think they can
       choose artists to notify...lets rethink these buttons"*. Right on
       both counts -- on a draft those two were the only live controls in
       the panel, so the one screen that could not ask anybody was also
       the one offering nothing but a way out of itself. */
    askTheseLabel: 'Ask Artists About This Date',
    askTheseTitle: 'Pick who to email about this night. Each act gets one '
      + 'email asking whether it can play; nothing is held and nothing is '
      + 'booked.',
    /* 2026-11-23, in two reports. First: *"At the bottom of this modal
       is 'Publish This Gig' button, but clicking it just publishes it,
       when at the top we have the 'Ask Artists About This Date' button,
       so it's confusing. is this button just asking an artist about
       this particular date, before it's published? we need to get these
       buttons and functions in line with each other."*

       Then, after a first attempt had moved publishing to the bottom
       button and taken the ask off a draft altogether: *"i like the
       idea of user being able to ask an artist about a specific date,
       if this was the purpose of this button, let's make this
       clear...since the gig wasn't published yet."*

       So the capability was never the problem -- the LABELS were. Two
       buttons both published and neither said so. Each is now named
       exactly what it does, which leaves a plain superset pair: the
       bottom one publishes, this one publishes AND asks. The question
       the owner asked of the old button is answered in its text. */
    publishAndAskLabel: 'Publish & Ask About This Date',
    publishAndAskTitle: 'This date is not published yet. This publishes '
      + 'it and emails the artists you pick, asking whether they can '
      + 'play it \u2014 an act cannot answer about a date it cannot '
      + 'see, so the two happen together.',
    askTheseHeading: 'Email these artists to ask about this date:',
    publishThenAskHeading: 'Publish this date, and email these artists to '
      + 'ask about it:',
    /* The tail is `askSkipTail`, shared with the multi-date dialog in
       `venue.create-gigs.js`, which said the identical sentence in its
       own words and so carried its own copy of the number. */
    askTheseNote: 'One email each. Un-tick anyone you would rather not '
      + 'email \u2014 leave just one ticked to ask a single act. '
      + askSkipTail(COOLDOWN_HOURS),
    /* The reason beside a name the dialog shows but cannot tick
       (2026-11-23). Separate constants from `nofitLabel` / `askedLabel`
       on purpose: those are chips standing alone in a row, these are
       sentence fragments read after a name, and the owner wrote the
       shape himself -- *"Mike's DJ Set - doesn't fit any open slot on
       this night"*. Both still live in this one TEXT object, which is
       the rule that matters: one speller, no copies. */
    askRowNofit: 'does not fit any open slot on this night',
    askRowAsked: askRowAskedText(COOLDOWN_HOURS),
    /* Above the list. The count is live, so it doubles as the thing
       that makes a scrolling list obvious -- "8 of 12 selected" over a
       box showing nine rows says there is more to see. */
    selectAllLabel: 'Select All',
    selectNoneLabel: 'Select None',
    askBlockedNote: 'Everyone on your preferred list is here. The greyed '
      + 'names cannot be asked about this night \u2014 the reason is '
      + 'beside each one.',
    /* The dialog's first line on a draft, and it separates the two
       consequences on purpose.

       2026-11-23, the owner: *"after publishing gig, the user needs to
       now that publishing sends an email to all of their preferred
       artists...so i think we have this backwards."* It does not.
       `process_open_gig_notifications` and `process_radius_blast` both
       carry `not_venue_books_sql`, so publishing at a hand-booking
       venue mails NOBODY -- which is exactly why the ask exists. The
       screen had simply never said so, and a silent Publish button
       beside one that emails is enough to infer the opposite. */
    publishFirstNote: 'Publishing makes this date VISIBLE to every '
      + 'artist on your preferred list. It does not email anyone: '
      + 'because you pick your own line-up, GigsFill sends no open-gig '
      + 'blast about your dates. The only emails are the ones you tick '
      + 'below.',
    /* The same moment at an ARTIST-BOOKS venue, where the note above
       is false (2026-11-24). `not_venue_books_sql` excludes
       hand-booking venues from the open-gig sweep, so an artist-books
       venue IS in it: publishing fires the catch-up blast and emails
       every artist nearby whose act fits the night. The bottom Publish
       button opens this dialog at both kinds of venue, so it had been
       telling half of them the opposite of the truth. */
    publishOpenNote: 'Publishing makes this date visible to artists, '
      + 'and GigsFill emails the artists nearby whose act fits it \u2014 '
      + 'the open-gig blast. You do not choose who: any of them can book '
      + 'this date once it is live.',
    /* Neither answer available -- the availability lookup failed, or the
       page is older than the field. Says only what is true of both
       kinds of venue, because wrongly promising "no email" is the
       dangerous direction and wrongly warning about one is only noisy. */
    publishPlainNote: 'Publishing makes this date visible to artists. '
      + 'It cannot be un-published once an artist has engaged with it.',
    /* Same dialog, nobody to tick -- an empty roster, or everyone
       already asked inside the 48-hour window. The publish still
       confirms, because it is still the thing that makes the date
       visible. */
    publishNoAskNote: 'Nobody on your preferred list is waiting to be '
      + 'asked about this date right now, so no email goes out. You can '
      + 'ask them from this panel afterwards.',
    privacyNote: 'Picking is private and reversible — no act is told '
      + 'anything until you send the offers.',
    /* WHAT IS IN THE BOX, AND WHY (2026-12-05, the owner: *"wrap the
       contents under these pulldowns in it's own outline color so user
       can see what the info we are displaying is and why."*).

       The toggle names the list; this says how these acts got into it,
       which is the "why" and the thing that decides what the venue does
       next. Two arms because they are opposite situations and the
       toggle's own label already splits on the same fact: an act that
       was asked and stayed silent is a non-answer, an act never asked is
       a question never put (`awaiting_reply`'s `first_ask_at`, the
       2026-11-22 note). */
    chaseWhyAsked: 'These acts were emailed about this date and have not '
      + 'answered either way yet. Ask again, or offer one of them a slot '
      + 'outright.',
    chaseWhyUnasked: 'These acts are on your preferred list and have not '
      + 'been emailed about this date yet. Ask, or offer one a slot '
      + 'outright.',
    /* The refusal group's own caption. It says the one thing a venue
       needs to know about these rows beyond the answer itself: nothing
       more is sent to them about this night, automatically or otherwise
       (`gig_artist_declines` is respected by the three blasts, the
       digest, the batch blast and the reminder cooldown). */
    saidNoWhy: 'These acts told you they cannot play this date. Nothing '
      + 'more is emailed to them about this night.',
  };

  /* Were these acts asked about this night, or merely on the list?
   *
   * `chaseToggleLabel` has split on exactly this since it was written;
   * the caption inside the box has to split the same way or the heading
   * and the sentence under it describe two different lists. One reader,
   * so they cannot disagree. */
  function chaseWhy(list) {
    var asked = (list || []).some(function (a) {
      return !!(a && a.anyone_asked);
    });
    return asked ? TEXT.chaseWhyAsked : TEXT.chaseWhyUnasked;
  }

  /* "Offer them this slot now (Slot 2, 9:00 PM). ..." -- one spelling, so
     the tab's tooltip and the modal's cannot describe the gesture
     differently. `one` is `slotSentence` of the single match, or "". */
  function offerTitle(one) {
    return 'Offer them this slot now' + (one ? ' (' + one + ')' : '')
      + '. They get a real offer they can accept, and accepting books them '
      + '— so this is the same commitment as finalizing a pick.';
  }

  /* "New -- never asked", or "". One definition, because both surfaces
     show it and the condition is subtle: an act is only NEW relative to a
     night the venue has already worked, which is what `first_ask_at`
     establishes server-side. */
  function isNewToList(a) {
    a = a || {};
    return !!a.never_asked;
  }

  /* The chase disclosure's own label.
   *
   * 2026-11-22, the owner, on a gig he had just created: *"it is showing
   * 'Show the 1 you have not heard from'...when no artists have been
   * notified yet"*. "Not heard from" claims a question was put, and on a
   * brand-new night none was -- the list is who the venue COULD ask.
   * Different sentence, different thing to do about it, so the label
   * follows the state rather than describing the commoner case.
   *
   * `anyone_asked` is the server's answer (`first_ask_at`), not inferred
   * from the rows here: inferring it would mean two surfaces each deciding
   * what "nobody has been asked" means.
   */
  /* AN ACT THAT ANSWERED IS NOT ON THE CHASE LIST (2026-12-04).
   *
   * The owner, reading Aztec's Gig Line-Up: *"Both are showing Fifty
   * Proof, but on the Fifty Proof line it shows 'Responded-Can't Play'
   * and Slot pulldown, Offer Slot button and 'Asked' ... Test Artist New
   * with 'Responded - Can't Play' shows up under 'Show the 2 You Have Not
   * Heard From', which both of these shouldn't be true, if we have a
   * response from them!"*
   *
   * `awaiting_reply` is right to keep returning a declined act, and that
   * is why this splits rather than asking the server to drop it. Its
   * 2026-12-02 decision stands: a chase list that silently shrinks makes
   * a venue wonder where somebody went, and "they said no" is what the
   * venue wants when it decides who to ask next.
   *
   * The GIG MODAL already solved this for itself, by dropping anyone
   * shown in the roster above -- its `roster_for_gig` folds declines in.
   * The LINE-UP TAB cannot borrow that: its roster is
   * `get_venue_availability`'s `available`, which filters
   * `source = 'availability'` and so has never contained a refusal. So
   * the two surfaces agreed on the rule and disagreed on the list, which
   * is exactly the split a shared helper exists to close.
   *
   * Returns both halves. The caller decides where the refusals go; what
   * it may NOT do is leave them in a list labelled "you have not heard
   * from" or "you could ask", because both sentences are false of an act
   * that answered.
   */
  function splitAwaiting(list, rosterIds) {
    var shown = {};
    (rosterIds || []).forEach(function (id) {
      var n = parseInt(id, 10);
      if (n) shown[n] = true;
    });
    var chase = [], saidNo = [];
    (list || []).forEach(function (a) {
      var aid = parseInt(a && a.artist_id, 10) || 0;
      /* Shown above wins over `said_no`: an act already on the roster is
         served better there whatever its answer was, and a row in two
         places is the duplicate reported the same day. */
      if (shown[aid]) return;
      if (a && a.said_no) saidNo.push(a);
      else chase.push(a);
    });
    return { chase: chase, saidNo: saidNo };
  }

  /* The refusals' own group heading. Counted and Title Case like its
     sibling, and it says ANSWERED rather than "declined" -- the venue's
     question was "are you free", and this is the answer to it. */
  function saidNoGroupLabel(n) {
    /* "Artist(s)" rather than a singular/plural pair, which is the form
       the owner asked for on the sibling toggle the same day -- and the
       two headings sit one above the other, so they have to match. */
    return n + ' Artist(s) Answered \u2014 Can\u2019t Play This Date';
  }

  /* "Can Ask Again In 44h" from the server's hours, or "" when there is
     no wait. Null and 0 are different facts here: null is askable now and
     must print nothing, which is why this cannot use `Number(h) || 0`. */
  function nudgeAgainText(hours) {
    if (hours == null || hours === '') return '';
    var h = Number(hours);
    if (!isFinite(h) || h <= 0) return '';
    return TEXT.askAgainPrefix + fmtWait(h);
  }

  /* Compact and rounded UP, because a venue told "1h" that then refuses
     for another fifty minutes reads as a broken gate. Shares nothing with
     `fmtRemaining`, which rounds an offer deadline to the nearest and
     ends in "left"; two sentences, two jobs. */
  function fmtWait(h) {
    if (h < 1) return Math.max(1, Math.ceil(h * 60)) + 'm';
    if (h < 24) return Math.ceil(h) + 'h';
    var days = Math.floor(h / 24);
    var rem = Math.ceil(h - days * 24);
    if (rem >= 24) { days += 1; rem = 0; }
    return days + 'd' + (rem ? ' ' + rem + 'h' : '');
  }

  function chaseToggleLabel(list, open) {
    list = list || [];
    var asked = list.some(function (a) { return !!(a && a.anyone_asked); });
    /* Title Case (2026-12-04, the owner, of this label: *"capitalize by
       the way"*) -- the same pass the chase row's own five labels got the
       day before, and for the reason CLAUDE.md states about the gig
       modal's four: a lone sentence-case label among Title Case siblings
       reads as a fault. This button sits directly above those rows. */
    /* "Artist(s)" after the number (2026-12-04, the owner: *"with these
       pulldowns add Artist(s) after the number"*). The count alone read
       as a number of dates on a board whose every other count is one. */
    return (open ? '\u25be Hide' : '\u25b8 Show') + ' The ' + list.length
      + ' Artist(s)'
      + (asked ? ' You Have Not Heard From' : ' You Could Ask');
  }

  /* How long an outstanding offer has left, in the venue's words.
   *
   * 2026-11-24, the owner: *"they have 1 week or whatever was selected to
   * respond, maybe a countdown, how many days left, etc"*.
   *
   * One formatter, here, because two surfaces print it -- the night's own
   * availability panel and (later) the Line-up tab -- and a second copy
   * is how two screens come to describe one deadline differently. Hours
   * come from the server, computed against UTC there, so the browser's
   * clock never enters into it: a venue in a different timezone from the
   * droplet reads the same number of days left.
   *
   * `null` hours means an offer with no expiry at all, which the schema
   * permits; it reads as open-ended rather than as "expiring now",
   * because 0 and unknown are different facts and only one of them is
   * urgent.
   */
  function fmtRemaining(hours) {
    if (hours == null) return 'no deadline set';
    const mins = Math.round(Number(hours) * 60);
    if (!isFinite(mins) || mins <= 0) return 'expiring now';
    if (mins < 60) return mins + ' min left';
    if (hours < 48) return Math.round(hours) + 'h left';
    let days = Math.floor(hours / 24);
    let rem = Math.round(hours - days * 24);
    /* 167.66 hours floors to 6 days with a remainder that ROUNDS to 24,
       and "6d 24h left" is not a thing anybody says. Carry it. */
    if (rem >= 24) { days += 1; rem = 0; }
    return days + 'd' + (rem ? ' ' + rem + 'h' : '') + ' left';
  }

  /* The same speller for part of a window: "45 minutes", "23 hours",
     "7 days". `fmtRemaining` is the compact chip ("7d left"); this is the
     one that goes inside a sentence, and `gig_hold._window_label` is its
     Python twin -- `tests/js/the_offer_window_is_one_list.js` fails if
     they name a window differently, because the artist's email and the
     venue's screen are describing the same deadline. */
  function remainingText(hours) {
    var h = Number(hours);
    if (!isFinite(h) || h <= 0) return 'no time left';
    var mins = Math.round(h * 60);
    if (mins < 60) return mins + (mins === 1 ? ' minute' : ' minutes');
    /* Rounded BEFORE the branch, to match `_window_label`: 47.9999
       hours is what a 48-hour window looks like a moment after it is
       sent, and "48 hours" is not what the dialog called it. */
    var hh = Math.round(h);
    if (hh < 48) return hh + (hh === 1 ? ' hour' : ' hours');
    return offerWindowText(Math.round(h / 24) * 24);
  }

  /* An offer inside its last 24 hours is the one the venue may want to
     act on, so the panel can mark it without restating the threshold. */
  function offerUrgent(hours) {
    return hours != null && isFinite(Number(hours)) && Number(hours) <= 24;
  }

  function ordinalTitle(n) {
    return 'Answers are listed oldest first. This act was number ' + n
      + ' to say it can play this date.';
  }

  /* ── why an offered slot cannot be taken ───────────────────────────
     Three reasons, one wording, mirroring `gig_hold._PICKED_SLOT_MESSAGES`
     value for value -- `tests/js/the_offered_slot_reason_is_one_list.js`
     compares them and fails if either side grows a reason or re-words one.

     Two artist surfaces say this: the Pending Offers banner's empty state
     and the gig modal's Pending Offer panel. Both had their own copy and
     neither had a third reason, so a night the venue RE-TIMED -- which
     leaves the pick aimed at a slot row that no longer exists -- was
     announced to the act as a slot somebody else had taken, and sent them
     away from a date still open to them (2026-11-27). */
  var OFFERED_SLOT_REASONS = {
    filled: 'The slot the venue picked for you has already been taken. '
      + 'Nothing has been booked \u2014 the venue will be in touch if they '
      + 'can still fit you in.',
    retyped: 'This slot has changed since you were invited and no longer '
      + 'matches your act. Nothing has been booked \u2014 the venue will '
      + 'be in touch.',
    gone: 'The venue has changed this night, and the slot you were offered '
      + 'is no longer part of it. Nothing has been booked \u2014 the venue '
      + 'will be in touch if they can still fit you in.'
  };

  /* The one-line version, for a list row that has no space for the whole
     sentence. Same three reasons; the long form is the authority. */
  var OFFERED_SLOT_SHORT = {
    filled: 'The slot the venue picked for you has been taken',
    retyped: 'The slot the venue picked for you has changed and no longer '
      + 'matches your act',
    gone: 'The venue changed this night and the slot you were offered is '
      + 'no longer on it'
  };

  function offeredSlotMessage(reason) {
    return OFFERED_SLOT_REASONS[reason] || '';
  }

  function offeredSlotShort(reason) {
    return OFFERED_SLOT_SHORT[reason] || '';
  }

  /* What a taken slot is called when it is not a plain booking.
     `gig_artists.TAKEN_STATUSES` puts four statuses on the bill and only
     one of them is finished -- `pending_venue_approval` is waiting on the
     VENUE, which is the one the venue most needs to see named. The
     Python side of this map is `gig_artists._STATUS_NOTE`; this is its
     only JS copy, and `tests/js/a_booked_night_is_red.js` fails if the
     two drift. */
  var BOOKED_SLOT_NOTES = {
    pending_contract:        'contract pending',
    awaiting_venue_contract: 'awaiting your signature',
    pending_venue_approval:  'awaiting your approval'
  };

  /* "Booked \u2014 Slot 2", with the in-flight status named when the
     night is not settled yet. ONE speller for both surfaces: the gig
     modal's roster row and the Line-up tab's draw this from here rather
     than each concatenating a label and a number, which is how these two
     came to disagree about an act before. */
  function bookedLabelFor(st) {
    st = st || {};
    var base = st.slotNumber != null
      ? TEXT.bookedSlotLabel + ' ' + st.slotNumber
      : TEXT.bookedLabel;
    var note = bookedNote(st.slotStatus);
    return note ? base + ' \u00b7 ' + note : base;
  }

  function bookedNote(slotStatus) {
    return BOOKED_SLOT_NOTES[String(slotStatus || '')] || '';
  }

  /* Assigned by name, not as an object literal, so a check that greps for
     a surface's dependency on this module cannot be satisfied by a stub
     (the lesson from `gf-party-size.js`). */
  window.gfLineupAxes = axes;
  /* "This slot is Open" -- and what that means depends on the MODE.
   *
   * 2026-12-04, the owner, on the Aztec gig modal: *"i see hover popup
   * saying 'this slot is open - artist can book it'. this is wrong,
   * artists can't auto book this venue."*
   *
   * He is right, and it is the same falsehood CLAUDE.md records under the
   * Open-Empty-Slots button: at a `venue_books` venue
   * `block_direct_booking` 409s all three booking doors on the MODE, so
   * no artist can take an open slot however it is painted. "Artists can
   * book it" was a promise the server refuses, on the one line a venue
   * reads to find out what a green bubble means -- and a venue that
   * believes artists will fill its calendar does not go and fill it.
   *
   * THE BRANCH LIVES HERE, not at the two call sites. Both the slot
   * bubble and the gig bubble print this, the Line-up panel's own
   * mode-dependent sentence is already server-side for the same reason,
   * and a branch written at a call site takes the `artist_books` arm
   * every time somebody copies the line to a third place.
   *
   * It says what WILL fill the night rather than only what cannot: an
   * act can still mark itself available, and picking from that list is
   * the venue's actual next move.
   */
  function openTitle(venueBooks, isSlot) {
    var what = isSlot ? 'slot' : 'gig';
    if (Number(venueBooks) === 1) {
      return '\uD83D\uDFE2 This ' + what + ' is Open \u2014 artists cannot book '
        + 'it directly at your venue. Acts can tell you they are available, '
        + 'and you pick from them in Gig Line-Up.';
    }
    return '\uD83D\uDFE2 This ' + what + ' is Open \u2014 artists can book it';
  }

  window.gfLineupPickState = pickState;
  window.gfLineupAskState = askState;
  window.gfOfferedSlot = {
    message: offeredSlotMessage,
    short: offeredSlotShort,
    reasons: OFFERED_SLOT_REASONS
  };
  window.gfLineupRow = {
    markAsked: markAsked,
    wasAsked: wasAsked,
    csv: csv,
    axes: axes,
    where: where,
    fmtTime: fmtTime,
    timeSpan: timeSpan,
    fmtDay: fmtDay,
    PANEL_ACCENT: PANEL_ACCENT,
    slotLabel: slotLabel,
    bookedLabelFor: bookedLabelFor,
    noMatchWhy: noMatchWhy,
    slotSentence: slotSentence,
    declaredAt: declaredAt,
    pickState: pickState,
    openTitle: openTitle,
    askState: askState,
    responseOrder: responseOrder,
    orderKey: orderKey,
    offerTitle: offerTitle,
    isNewToList: isNewToList,
    chaseToggleLabel: chaseToggleLabel,
    chaseWhy: chaseWhy,
    splitAwaiting: splitAwaiting,
    saidNoGroupLabel: saidNoGroupLabel,
    nudgeAgainText: nudgeAgainText,
    ordinalTitle: ordinalTitle,
    fmtRemaining: fmtRemaining,
    offerUrgent: offerUrgent,
    offerWindowText: offerWindowText,
    cooldownText: cooldownText,
    askSkipTail: askSkipTail,
    askedTitleText: askedTitleText,
    askRowAskedText: askRowAskedText,
    askCoolingNote: askCoolingNote,
    COOLDOWN_HOURS: COOLDOWN_HOURS,
    unpickedNote: unpickedNote,
    bookedNote: bookedNote,
    BOOKED_SLOT_NOTES: BOOKED_SLOT_NOTES,
    remainingText: remainingText,
    offerWindowOptions: offerWindowOptions,
    daysUntil: daysUntil,
    OFFER_WINDOW_CHOICES_HOURS: OFFER_WINDOW_CHOICES_HOURS,
    OFFER_WINDOW_DEFAULT_HOURS: OFFER_WINDOW_DEFAULT_HOURS,
    MIN_OFFER_WINDOW_HOURS: MIN_OFFER_WINDOW_HOURS,
    TEXT: TEXT,
  };
})();
