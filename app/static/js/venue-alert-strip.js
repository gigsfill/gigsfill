/* venue-alert-strip.js — the three summaries at the top of the venue
 * calendar, collapsed behind three buttons.
 *
 * 2026-12-04, the owner, having just watched a third card appear above
 * his calendar: *"part of me is thinking we are making this too
 * confusing, too much information. these banners are summaries of
 * Unpublished gigs and Gigs not Finalized so Artists can accept booking.
 * maybe we hide these under two sortable buttons at the top where these
 * banners are. "Finalize Calendar" and "Unpublished", clicking one opens
 * up the list of all that pertain. so they are always showing but are
 * hidden until the user opens them ... we can make them halo blink too
 * drawing attention to them if something is under there that's new."*
 *
 * THREE, not two. Asked what became of Pending Offers -- the summary
 * waiting on an ARTIST rather than on the venue -- he gave it the same
 * treatment. The information is unchanged; only its default state is.
 *
 * ── A COORDINATOR, NOT A FOURTH RENDERER ────────────────────────────
 * The three panels are rendered by the scripts that already own them:
 * `venue-picked-banner.js`, `venue-hold-offers-banner.js` and
 * `venue.create-gigs.js`'s drafts panel. This file never writes their
 * markup. It owns the buttons, the counts and which panel is open --
 * nothing else -- so none of those three had to learn about the other
 * two, and a change to any one of them cannot break this.
 *
 * Each renderer publishes its own count on its own element as
 * `data-gf-count`. Read from the element and not recomputed here,
 * because every one of those counts is a predicate this file must not
 * own a second copy of: the picked count in particular is the one
 * `finalize` re-reads, and CLAUDE.md's rule for that feature is that no
 * surface may disagree with the button it points at.
 *
 * ── THE HALO IS NOT THE ONLY CUE ────────────────────────────────────
 * The owner is colour-blind, so a glow cannot carry the message on its
 * own. Every button states its COUNT in digits beside its label, and
 * that is what a greyscale screenshot and a screen reader get. The glow
 * catches an eye scanning past; the number says what it means.
 * `prefers-reduced-motion` drops the animation and keeps a static glow:
 * a reader who asked for less movement has not asked for less
 * information.
 *
 * ── WHY THE OPEN STATE IS localStorage ──────────────────────────────
 * It is a per-viewer convenience -- a remembered disclosure -- which is
 * exactly what CLAUDE.md permits browser storage for, and nothing here
 * breaks if it comes back empty (a private window, blocked site data).
 * Every read and write is wrapped, and the default is SHUT, which is
 * what the owner asked for.
 */
(function () {
  'use strict';

  /* Label, the element it opens, and the accent channel triplet --
     reusing `venue-banners.css`'s own values so a button and the panel
     under it are one colour. The drafts amber is the DRAFT amber used
     everywhere else on this page.

     ORDER IS THE SUBSTANCE, and it is the order the stacked cards had:
     what is waiting on the VENUE first, then what is waiting on an
     ARTIST. "Unpublished" sits first of all because an unpublished date
     is waiting on the venue AND blocks everything else -- no artist can
     see it, so it cannot collect availability, be picked or be
     finalized. */
  /* ONE GREEN FOR ALL THREE (2026-12-04, the owner: *"let's make all the
     buttons green, same as Ready to Finalize when they have info under
     them. greyed out when nothing like you have it"*).

     The three cards each had their own accent -- amber for drafts, green
     for picked, cyan for offers -- and that was carrying a distinction
     the buttons no longer need to make: as a row of three, the question
     each one answers is *"is there anything under me"*, and three
     different colours answering one yes/no made the row read as three
     unrelated widgets. The colour now says HAS SOMETHING, the label says
     what, and the number says how many.

     The panels keep their own accents, which is where the distinction
     still earns its place: `venue-banners.css` gives each one its
     `--vb-accent` and opening a green button onto a cyan panel is the
     panel telling you which of the three you are looking at.

     `#venueUnpublishedPanel` is a NEW element, fed by
     `venue-lineup.js`'s `_draftStrip` -- the strip the owner picked over
     the old banner: *"i like this, it has each date listed on a row, etc
     ... plus it has the Publish This Gig and Publish All Gigs buttons."*
     `#venueDraftBanner` is retired rather than reused, because two
     writers for one element is how a panel comes to flicker between two
     renderers' ideas of it. */
  /* THE ROW IS BLUE NOW, AND THE COUNTS ARE GREEN (2026-12-05, the
     owner: *"OVREALL, I prefer the soothing blue color pallette we have
     for 'Open Gigs' section button...make them all have them save
     pleasant color pallette, and make the buttons themselves, the blue
     color instead of Green. but maybe the numbers inside the buttons
     showing how many are in can be green if you think it looks good."*).

     It does look good, and it is also the one part of the button that
     has to survive any colour vision: the count is the thing the venue
     scans for, and a green pill on a blue button is the only element in
     the row carrying its own hue. The four PANELS below take the same
     blue (`gfLineupRow.PANEL_ACCENT`), which is where that value lives.

     `GREEN` keeps its name for one reason: it is read in one place, as
     the `--vas-accent` every button is painted from, and renaming it
     would touch the rendering line without changing it. The literal
     below is the accent, not a colour word. */
  var GREEN = '124, 107, 255';
  /* The count pill's own hue. `#4ade80` is the available/picked green
     this app already uses for "here is something", in the one place the
     owner asked to keep it. */
  var COUNT_GREEN = '74, 222, 128';
  var PANELS = [
    /* TWO CANDIDATE PANELS, because the unpublished summary has two
       renderers and they are mutually exclusive by MODE.
    
       At a `venue_books` venue `venue-lineup.js` writes its
       `_draftStrip` into `#venueUnpublishedPanel` -- the one the owner
       chose, with a row per date and a Publish This Gig on each. At an
       `artist_books` venue that module never loads (there is no Gig
       Line-Up), so `#venueDraftBanner` is still the only thing that
       knows about drafts there, and dropping it would leave those
       venues with no unpublished summary and no Publish All Gigs
       anywhere on the page -- the owner's own correction when that was
       pointed out on 12-04: *"you'r eright about banner for other
       venues so they see banner when the gig linup section isn't
       present."*
    
       First one that reports something wins, else the first that
       exists. One button either way, and neither renderer had to learn
       about the other. */
    { key: 'drafts', label: 'Draft/Unpublished Gigs',
      el: ['venueUnpublishedPanel', 'venueDraftBanner'],
      title: 'Dates you have created but not published. They are still '
        + 'drafts, so artists cannot see them and cannot answer them '
        + 'either.' },
    /* OPEN GIGS, second (2026-12-04, the owner: *"add another button at
       the top of calendar, to the right of Unpublished Gigs, name it
       'Open Gigs' ... all gigs on the calendar that are open but no
       artist picked yet. Easy way for the User to see if any of the gigs
       have fallen through the cracks and they need to assign artists
       to."*).

       SECOND rather than last, because the row is ordered by how early
       in a night's life the state is: unpublished, then live but
       untouched, then picked, then sent. "To the right of Unpublished
       Gigs" is where he asked for it and it is also where that ordering
       puts it.

       USEFUL IN BOTH MODES, which is why it carries no `modes` key. At a
       `venue_books` venue it is the night nobody has been picked for; at
       an `artist_books` venue it is the night no artist has booked. Same
       rows, same question -- *"which of my dates has nothing happening
       on it"* -- and `venue-open-gigs-panel.js` needs no branch for it
       because the predicate is about the GIG, not about who fills
       it. */
    { key: 'open', label: 'Open Gigs', el: 'venueOpenGigsPanel',
      title: 'Published dates with nobody on them and nothing sent — '
        + 'no artist booked, nobody picked, no offer out.' },
    { key: 'picked', label: 'Ready To Finalize', el: 'venuePickedBanner',
      /* HAND-BOOKING ONLY (2026-12-04, the owner, looking at Venue Demo:
         *"this venue type doesn't have a need for Ready to Finalize,
         etc ... We should make these buttons useful for this Venue type.
         so they should have 'Draft/Unpublished Gigs' and 'Open
         Gigs'."*)

         Picking and finalizing are the `venue_books` flow end to end --
         `pick` and `finalize` exist nowhere else, and `venue-lineup.js`
         does not even load at an `artist_books` venue -- so this panel
         can never hold anything there. A permanently grey "Ready To
         Finalize 0" is not a neutral zero: it advertises a workflow the
         venue does not have, which is what he was reading. */
      modes: ['venue_books'],
      /* "Dates", not "Nights" (2026-12-04, the owner, of this hover
         text). It also matches the Unpublished button's own wording
         directly above it, so the row reads in one vocabulary -- and
         `gigs.date` is what the thing actually is. */
      title: 'Dates with an act picked and no offer sent yet. Nothing '
        + 'has gone out.' },
    /* NO `modes` HERE, deliberately, and it is the one the owner's
       *"etc"* might have meant. At an `artist_books` venue the
       CANCELLATION rotation does send real hold offers -- that is what
       `hold_status` and `/hold/respond/{token}` are -- so this panel can
       and does hold something there, and hiding it would hide a date
       genuinely waiting on an artist. It greys to 0 on its own when
       there is nothing, which is the honest answer rather than a missing
       control. */
    { key: 'offers', label: 'Pending Offers', el: 'venueHoldOffersBanner',
      title: 'Offers already sent, waiting on an artist to answer.' },
  ];

  var STRIP_ID = 'venueAlertStrip';
  var LS_KEY = 'gfVenueAlertOpen';
  var _open = null;        // the key of the one open panel, or null

  function _esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;',
               "'": '&#39;' }[c];
    });
  }

  function _loadOpen() {
    try {
      var v = window.localStorage.getItem(LS_KEY);
      return v && _shown(v) ? v : null;
    } catch (e) { return null; }
  }

  function _saveOpen(k) {
    try {
      if (k) window.localStorage.setItem(LS_KEY, k);
      else window.localStorage.removeItem(LS_KEY);
    } catch (e) { /* a per-viewer convenience; losing it costs nothing */ }
  }

  /* The venue's booking mode, as published by `_revealLineupTab` in
     `venue-create-gigs-init.js` -- the one place that already has it
     from the server.

     ABSENT MEANS UNKNOWN, AND UNKNOWN SHOWS EVERYTHING. Hiding a
     control the venue really does have is the worse failure, and the
     attribute lands within a tick of page load; the cost of guessing
     wrong this way is one button appearing and then going away, which
     is what `render`'s 4s poll fixes by itself. */
  function _mode() {
    try {
      return String((document.body && document.body.dataset
                     && document.body.dataset.gfBookingMode) || '');
    } catch (e) { return ''; }
  }

  /* The buttons this venue type has any use for. */
  function _panels() {
    var m = _mode();
    if (!m) return PANELS;
    return PANELS.filter(function (p) {
      return !p.modes || p.modes.indexOf(m) >= 0;
    });
  }

  function _shown(key) {
    return _panels().some(function (p) { return p.key === key; });
  }

  /* How many things are under this button, per its own renderer.

     `data-gf-count` ABSENT is not zero: it means that renderer has not
     run yet (or is from a stale cached bundle). Falling back to whether
     the panel has any rendered children keeps the button honest in that
     window rather than reading "0" over a panel with content in it. */
  /* The element this panel is actually using on this page. */
  function _elOf(p) {
    var ids = Array.isArray(p.el) ? p.el : [p.el];
    var present = [];
    for (var i = 0; i < ids.length; i++) {
      var e = document.getElementById(ids[i]);
      if (!e) continue;
      present.push(e);
      var raw = e.getAttribute('data-gf-count');
      if (raw != null && raw !== '' && parseInt(raw, 10) > 0) return e;
    }
    return present.length ? present[0] : null;
  }

  function _count(p) {
    var el = _elOf(p);
    if (!el) return 0;
    var raw = el.getAttribute('data-gf-count');
    if (raw != null && raw !== '') {
      var n = parseInt(raw, 10);
      if (Number.isFinite(n) && n >= 0) return n;
    }
    return el.children.length ? 1 : 0;
  }

  function _installStyles() {
    if (document.getElementById('vas-styles')) return;
    var st = document.createElement('style');
    st.id = 'vas-styles';
    /* A GLOW, NEVER AN EDGE -- carried over from the card this replaces,
       where a pulse on `border-color` spent most of every cycle brighter
       than the rows inside it, in the same hue, so the rows stopped
       reading as separate sections. Four separate reports came out of
       that, each one answered by measuring the two banners as identical
       rather than by watching one move. `box-shadow` touches no edge
       anything else has to be told apart from. */
    st.textContent = [
      '.vas-strip {',
      '  display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px;',
      '}',
      '.vas-btn {',
      '  display: inline-flex; align-items: center; gap: 7px;',
      '  padding: 7px 13px; border-radius: 10px; cursor: pointer;',
      '  font: 700 0.78rem "Inter", sans-serif; letter-spacing: 0.01em;',
      '  background: rgba(var(--vas-accent), 0.10);',
      '  border: 1px solid rgba(var(--vas-accent), 0.42);',
      '  color: rgb(var(--vas-accent));',
      '}',
      '.vas-btn:hover { background: rgba(var(--vas-accent), 0.18); }',
      '.vas-btn:focus-visible {',
      '  outline: 2px solid rgba(var(--vas-accent), 0.9);',
      '  outline-offset: 2px;',
      '}',
      /* The caret turns rather than being swapped for a different glyph:
         one character, one meaning, and no second string to keep. */
      '.vas-caret {',
      '  display: inline-block; font-size: 0.7rem; line-height: 1;',
      '  transition: transform 120ms ease;',
      '}',
      '.vas-btn[aria-expanded="true"] .vas-caret {',
      '  transform: rotate(90deg);',
      '}',
      /* The number, which is the half that survives any colour vision. */
      '.vas-n {',
      '  display: inline-block; min-width: 1.15em; text-align: center;',
      '  padding: 0 5px; border-radius: 999px; font-size: 0.72rem;',
      '  background: rgba(var(--vas-count), 0.20);',
      '  border: 1px solid rgba(var(--vas-count), 0.55);',
      '  color: rgb(var(--vas-count));',
      '}',
      /* NOTHING UNDER IT: the button stays, greyed and un-haloed, so the
         venue can still look. An affordance that vanishes when the
         answer is "none" is how the owner came to read an empty chase
         list as a broken screen (2026-11-22). */
      '.vas-btn.vas-empty {',
      '  background: rgba(148,163,184,0.07);',
      '  border-color: rgba(148,163,184,0.26);',
      '  color: var(--text-muted, #94a3b8);',
      '  animation: none; box-shadow: none;',
      /* Not `disabled`: the venue may still want to look, and a
         disabled button dispatches no click so there would be no way
         to. `_toggle` is what refuses -- see there. */
      '  cursor: default;',
      '}',
      /* A ZERO IS NOT NEWS, so it is not green either -- the pill goes
         grey with the rest of the button. The green says "there is
         something in here"; a green 0 would be the one cue in the row
         that lies. */
      '.vas-btn.vas-empty .vas-n {',
      '  background: rgba(148,163,184,0.16);',
      '  border-color: rgba(148,163,184,0.32);',
      '  color: rgb(148,163,184);',
      '}',
      '@keyframes vas-halo {',
      '  0%, 100% { box-shadow: 0 0 5px 1px rgba(var(--vas-accent), 0.22); }',
      '  50%      { box-shadow: 0 0 15px 4px rgba(var(--vas-accent), 0.5); }',
      '}',
      /* THE OPEN ONE, and only the open one. A gentle pulse rather than
         a static ring, because its job is to pull the eye back up to the
         row after the panel below has pushed the calendar down. */
      '.vas-btn.vas-open {',
      '  animation: vas-halo 2.4s ease-in-out infinite;',
      '  background: rgba(var(--vas-accent), 0.24);',
      '  border-color: rgba(var(--vas-accent), 0.85);',
      '}',
      /* Hovering the open one is the venue already looking at it, so the
         motion stops and the glow holds -- the same courtesy the picked
         bubble's blink pauses on hover for. */
      '.vas-btn.vas-open:hover {',
      '  animation: none;',
      '  box-shadow: 0 0 14px 4px rgba(var(--vas-accent), 0.48);',
      '}',
      '@media (prefers-reduced-motion: reduce) {',
      '  .vas-btn.vas-open { animation: none;',
      '    box-shadow: 0 0 12px 4px rgba(var(--vas-accent), 0.42); }',
      '  .vas-caret { transition: none; }',
      '}',
    ].join('\n');
    document.head.appendChild(st);
  }

  /* Show exactly the open panel and hide the rest.

     `display` is set INLINE, because that is what the renderers
     themselves set and CLAUDE.md's rule is that an inline display
     outranks any class: a panel collapsed by a class would stay open the
     moment its own renderer set a style. One property, one owner. */
  function _apply() {
    /* ALL of them, not `_panels()`: a panel this venue type has no
       button for must be actively hidden, or its own renderer leaves it
       on screen with nothing above it to close it -- a card the venue
       cannot collapse, which is the stacked-cards complaint this whole
       file exists to answer. */
    PANELS.forEach(function (p) {
      var el = _elOf(p);
      var show = (_open === p.key) && _shown(p.key);
      if (el) {
        el.style.display = show ? '' : 'none';
        /* `#venueDraftBanner` is collapsed by the `hidden` ATTRIBUTE by
           its own renderer, and `hidden` is `display:none !important` in
           this tree -- so setting `style.display` alone would leave that
           panel shut whatever this file did. Both switches, every time,
           and the renderer still owns whether there is anything to show:
           it re-sets `hidden` on its next pass when the count is zero,
           and `render()` then closes the button. */
        if (show) el.removeAttribute('hidden');
        else if (el.hasAttribute('data-gf-count')) el.setAttribute('hidden', '');
      }
      var btn = document.getElementById('vasBtn_' + p.key);
      if (btn) btn.setAttribute('aria-expanded',
                                _open === p.key ? 'true' : 'false');
    });
  }

  function _toggle(key) {
    if (!_shown(key)) return;          // no button, nothing to open
    var p = PANELS.filter(function (x) { return x.key === key; })[0];
    /* AN EMPTY BUTTON DOES NOT OPEN. There is nothing under it, so
       expanding it would show an empty box -- and since the halo now
       means "this is the one that is open", a haloed button over
       nothing would make the row's two cues contradict each other.
       Shutting whatever IS open still works, so the press is not
       simply swallowed. */
    if (p && !_count(p)) {
      /* A TRUE NO-OP. An earlier draft closed whatever was open, which
         made pressing "Pending Offers 0" shut the Unpublished list the
         venue was reading -- an unrelated control taking something away.
         Nothing under it means nothing happens. */
      return;
    }
    /* ONE AT A TIME. The three stacked cards were the complaint, so
       opening a second while the first is up would rebuild it. */
    _open = (_open === key) ? null : key;
    _saveOpen(_open);
    /* `render`, not `_apply`: the halo is a CLASS on the button now, so
       the row itself has to be repainted. `_apply` alone moved the
       panels and left every button looking shut -- which is precisely
       the signal this change exists to add. */
    render();
  }

  function render() {
    var strip = document.getElementById(STRIP_ID);
    if (!strip) return;                       // stale cached page
    _installStyles();
    var html = _panels().map(function (p) {
      var n = _count(p);
      var exists = !!_elOf(p);
      /* A panel element that is not on the page at all gets no button:
         there is nothing for it to open. Distinct from a count of zero,
         where the button stays. */
      if (!exists) return '';
      /* THE HALO IS THE ACTIVATION CUE NOW (2026-12-04, the owner:
         *"can we make these buttons obvious which one is activated, the
         arrow down isn't enough. maybe the halo is only on when it's
         activated. user can see the number of items in the buttons now,
         so this might be better."*)
      
         He is right that it was doing the weaker job. "Has something
         under it" is already said twice -- by the green and by the
         number -- so a glow saying it a third time left the one state
         with no strong signal at all: which panel you are looking at.
         A rotated caret is a 7px difference, and the panel that opens
         below is far enough down a tall page to be off screen.
      
         So: GREEN + a number = there is something here. HALO = this is
         the one that is open. An empty button cannot be haloed because
         it cannot be opened -- `_toggle` ignores it -- which keeps the
         two cues from ever contradicting each other. */
      var openNow = (_open === p.key);
      return '<button type="button" class="vas-btn '
        + (n ? 'vas-has' : 'vas-empty')
        + (openNow ? ' vas-open' : '') + '"'
        + ' id="vasBtn_' + p.key + '"'
        + ' data-vas="' + p.key + '"'
        + ' style="--vas-accent: ' + GREEN
        + '; --vas-count: ' + COUNT_GREEN + ';"'
        + ' aria-expanded="' + (_open === p.key ? 'true' : 'false') + '"'
        + ' aria-controls="' + ((_elOf(p) || {}).id || '') + '"'
        + ' title="' + _esc(p.title) + '">'
        + '<span class="vas-caret" aria-hidden="true">▶</span>'
        + _esc(p.label)
        + '<span class="vas-n">' + n + '</span>'
        + '</button>';
    }).join('');
    /* THE ROW ALWAYS SHOWS (2026-12-04, the owner: *"so they are always
       showing but are hidden until the user opens them"*).

       An earlier draft hid the whole strip when all three counts were
       zero, on the "0 and 0" rule the digests follow -- do not send an
       email that says nothing happened. That rule is about mail somebody
       has to open, and it is the wrong one here: three grey zeroes ARE
       the answer to "is there anything outstanding", available at a
       glance and in the place the venue has learned to look. A row that
       disappears on a clean calendar would make the venue check three
       screens to find out nothing was wrong. */
    strip.hidden = false;
    strip.innerHTML = html;
    /* A panel whose count has gone to zero must not stay open holding an
       empty box -- the venue finalized it, which is the success case. */
    if (_open && !_count(PANELS.filter(function (p) {
      return p.key === _open;
    })[0] || { el: '' })) {
      _open = null;
      _saveOpen(null);
    }
    _apply();
  }

  /* Delegated, on the strip, because `render` replaces every button --
     a listener per button would be re-attached on every poll and lost
     on the first one that rebuilt the row. */
  document.addEventListener('click', function (e) {
    var btn = e.target && e.target.closest
      ? e.target.closest('.vas-btn') : null;
    if (!btn) return;
    var key = btn.getAttribute('data-vas');
    if (key) _toggle(key);
  });

  window.GfVenueAlertStrip = { render: render };

  document.addEventListener('DOMContentLoaded', function () {
    _open = _loadOpen();
    render();
    /* The three renderers poll on their own clocks and none of them
       knows about this file, so the counts are re-read rather than
       pushed. 4s is well inside their 60s polls and costs nothing: it
       reads three attributes off the DOM. */
    setInterval(render, 4000);
  });
})();
