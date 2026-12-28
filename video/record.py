#!/usr/bin/env python3
"""Film one GigsFill feature video.

    systemd-run --scope -q -p MemoryMax=1800M -p MemorySwapMax=0 \
      /opt/tools/pw-venv/bin/python video/record.py venue-post-a-gig

Stands up the scratch instance (video/demo_env.py), drives it in
Chromium with a visible cursor, and writes

    out/<slug>-body.mp4     the screen recording on its own
    out/<slug>.mp4          open card + body + close card

The cards come from make_cards.py; this only assembles them, so a change
to the open card does not mean re-filming the body.

Nothing here touches production. The instance is a temporary SQLite file
seeded by demo_env, with invented people in it.
"""
import argparse
import json
import pathlib
import re
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from playwright.sync_api import sync_playwright          # noqa: E402

from video import demo_env                                # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "out"
W, H = 1920, 1080
FPS = 30
# make_cards.py's default open-card length, which is what the finished
# cut puts in front of the body.
OPEN_CARD = 3.2
# Set from --music-db; a one-element list so build_audio can read it
# without being handed the whole argparse namespace.
MUSIC_DB = [-10.0]
MUSIC_SOLO_DB = [-1.0]


# ── the hand ──────────────────────────────────────────────────────────────

class Stage:
    """The page, plus the handful of moves a video needs.

    It also keeps the clock. Playwright starts recording when the context
    is created, so the file opens with a login, a page load and a spinner
    -- fifteen seconds of nothing, before the first thing worth filming.
    `mark()` writes down when the take really begins and ends, and the
    transcode cuts to those. `log` is what the beats actually cost, which
    is the only honest way to find the slack in a two-minute take that
    was meant to run for fifty seconds.
    """

    def __init__(self, page, t0):
        self.page = page
        self.t0 = t0
        self.marks = {}
        self.log = []

    def now(self):
        return time.monotonic() - self.t0

    def mark(self, name):
        self.marks[name] = self.now()
        return self.marks[name]

    def _step(self, label, since):
        self.log.append((label, self.now() - since, self.now()))

    def beat(self, seconds=0.6):
        """A pause. Shots need air: a form that fills instantly reads as a
        screenshot, not a thing a person did."""
        self.page.wait_for_timeout(int(seconds * 1000))

    def glide(self, x, y, seconds=0.5):
        """Move the real mouse there, slowly enough to be followed."""
        steps = max(2, int(seconds * FPS))
        self.page.mouse.move(x, y, steps=steps)
        self.beat(0.08)

    def _center(self, selector):
        el = self.page.wait_for_selector(selector, state="visible", timeout=15000)
        el.scroll_into_view_if_needed()
        box = el.bounding_box()
        if not box:
            raise RuntimeError(f"no box for {selector}")
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    def point_at(self, selector, seconds=0.5):
        x, y = self._center(selector)
        self.glide(x, y, seconds)
        return x, y

    def click(self, selector, settle=0.45, approach=0.4):
        """Move, then click where the cursor is -- never a synthetic click
        somewhere the pointer never went."""
        since = self.now()
        x, y = self.point_at(selector, approach)
        self.page.mouse.down()
        self.beat(0.07)
        self.page.mouse.up()
        self.beat(settle)
        self._step(f"click {selector[:38]}", since)

    def type_into(self, selector, text, delay=36, settle=0.35):
        since = self.now()
        self.click(selector, settle=0.12)
        self.page.keyboard.type(text, delay=delay)
        self.beat(settle)
        self._step(f"type {text[:24]!r}", since)

    def retype(self, selector, text, delay=90, settle=0.3):
        """Replace what is in a field, visibly."""
        since = self.now()
        self.click(selector, settle=0.08)
        self.page.keyboard.press("Control+a")
        self.page.keyboard.type(text, delay=delay)
        self.beat(settle)
        self._step(f"retype {text[:16]!r}", since)


# ── flows ─────────────────────────────────────────────────────────────────

def venue_post_a_gig(demo, st: Stage):
    """VENUES / Post a Gig. See scripts/venue-post-a-gig.md.

    Selectors are the modal's own: `.slot-row` holds `.slot-time-hh`,
    `.slot-time-mm`, `.slot-pay-amount` and `.slot-artist-type`, and
    there is one row per act. The type dropdown has no id, and a bare
    "select" matches fifteen hidden ones elsewhere on the page.
    """
    page = st.page
    page.goto(f"{demo.base_url}/app/venue-create-gigs.html?venue_id={demo.venue_id}",
              wait_until="networkidle")
    page.wait_for_selector(".calendar .day", timeout=20000)
    page.wait_for_timeout(900)                      # bubbles finish drawing
    st.mark("start")                                # everything before this is cut
    st.beat(1.1)                                    # the month, before anything moves

    day = demo.empty_friday.split("-")[-1].lstrip("0")
    cell = (f'xpath=//div[contains(@class,"day")]'
            f'[.//*[normalize-space(text())="{day}"]]')
    st.click(cell, settle=1.0)                      # the empty Friday

    st.type_into("#gigTitle", "Friday Night Live", settle=0.6)

    # The times and the pay are already filled in from the venue's own
    # defaults -- worth seeing before they are changed. One act until
    # 10, at the room's usual rate plus fifty.
    row1 = ".slot-row >> nth=0"
    st.retype(f"{row1} >> .slot-time-hh >> nth=1", "10", delay=110, settle=0.35)
    st.retype(f"{row1} >> .slot-pay-amount", "350.00", delay=80, settle=0.5)

    st.click(f"{row1} >> .slot-artist-type", settle=0.2)
    page.select_option(f"{row1} >> .slot-artist-type", label="🎸 Live Band")
    st.beat(0.7)

    # Picking Live Band opens the lineup and style chips, and the form
    # will not let a slot be added until a lineup is chosen -- which is
    # the shot anyway: who you are after, and what kind of night it is.
    st.click(f'{row1} >> text="Full Band"', settle=0.35)
    st.click(f'{row1} >> text="Rock"', settle=0.3)
    st.click(f'{row1} >> text="Indie"', settle=0.6)

    # A second act, with its own hours and its own money.
    st.click("#addSlotBtn", settle=1.0)
    row2 = ".slot-row >> nth=1"
    st.retype(f"{row2} >> .slot-time-hh >> nth=0", "10", delay=110, settle=0.25)
    st.retype(f"{row2} >> .slot-time-hh >> nth=1", "12", delay=110, settle=0.3)
    st.retype(f"{row2} >> .slot-pay-amount", "200.00", delay=80, settle=0.4)
    st.click(f"{row2} >> .slot-artist-type", settle=0.2)
    page.select_option(f"{row2} >> .slot-artist-type", label="🎧 DJ")
    st.beat(0.7)

    # Door Split, shown rather than described: the pill swaps the flat
    # fee for a guarantee plus a cut of the door. Filled in, held, then
    # switched back -- this gig posts at the flat 200.
    st.click(f"{row2} >> .slot-door-toggle-btn", settle=0.9)
    st.type_into(f"{row2} >> .slot-door-guarantee", "100", delay=130, settle=0.4)
    st.type_into(f"{row2} >> .slot-door-pct", "20", delay=130, settle=1.5)
    st.click(f"{row2} >> .slot-door-toggle-btn", settle=1.0)
    # A DJ slot keeps its style chips hidden, so this is "if the form
    # asks", not "if the element exists" -- the chips are in the DOM
    # either way.
    pop = page.locator(f'{row2} >> text="Pop"')
    if pop.count() and pop.first.is_visible():
        st.click(f'{row2} >> text="Pop"', settle=0.6)
    else:
        st.beat(0.4)

    st.type_into("#gigNotes",
                 "Two sets. Load in from the alley door after 6.",
                 delay=30, settle=0.7)

    # Hold Gig: offer it to the acts this room already knows before it
    # goes out to everyone. The pill is a <label> over a hidden checkbox,
    # so the label is what gets clicked -- clicking the text inside it
    # hits the row, which swallows the event.
    st.click("label.hold-master-pill", settle=1.4)
    st.beat(1.6)                                    # the panel, and the order
    st.click("label.hold-master-pill", settle=1.0)  # back off; not this gig

    # Recurring: every Friday, not just this one.
    st.click(".recurring-toggle-row >> nth=1 >> label.recurring-master-pill",
             settle=1.3)
    # The gig's own weekday is ticked for you when the panel opens (see
    # venue.create-gigs.js: "Auto-check the gig's day of week if no days
    # are selected yet"). The first take CLICKED Friday, which turned it
    # OFF, left no day selected, and walked into the validation alert on
    # save -- on camera. Point at it instead; it is already on.
    st.point_at('label.day-pill:has-text("Fri")', 0.7)
    st.beat(0.9)
    st.retype("#endAfter", "6", delay=140, settle=1.2)
    st.beat(0.8)

    st.click("#saveGig", settle=1.8)                # live
    page.wait_for_timeout(1200)

    # End on the calendar, with the nights that were empty now carrying
    # the series.
    st.glide(960, 620, 0.7)
    st.beat(2.6)
    st.mark("end")


def _drawn(page, timeout=30000):
    """Block until the calendar is really on screen, not merely present.

    Three separate things make "present" the wrong property here. The
    cells exist while the page is still a skeleton, with no dates in
    them and the month header reading the literal "Month YYYY". The
    FIRST `.calendar .day` is an `other-month past-date` cell, which is
    not visible -- so a `wait_for_selector` on the default visible state
    waits on a hidden element for the full timeout however well the page
    has drawn. And `h2, h3` as a fallback selector matches whichever
    heading comes first in the document, which is not this one: the real
    header is `#monthLabel`.

    So the wait is a single predicate on the two things that only
    become true once the data has landed -- the header losing its
    placeholder, and at least one gig bubble actually rendered.
    """
    page.wait_for_selector(".calendar .day", state="attached", timeout=timeout)
    try:
        page.wait_for_function(
            "() => {"
            "  const h = document.getElementById('monthLabel');"
            "  if (!h || /Month\\s+YYYY/i.test(h.textContent)) return false;"
            "  return document.querySelectorAll('.calendar .gig').length > 0;"
            "}", timeout=timeout)
    except Exception:
        # A month with genuinely no gigs in it still has to be filmable,
        # so fall back to the header alone rather than to a bare sleep.
        try:
            page.wait_for_function(
                "() => { const h = document.getElementById('monthLabel');"
                "  return h && !/Month\\s+YYYY/i.test(h.textContent); }",
                timeout=8000)
        except Exception:
            page.wait_for_timeout(2500)
    page.wait_for_timeout(900)


_SPY_JS = """
(() => {
  // Record every call to the disclosure's opener, INCLUDING the one the
  // button's own listener makes, and keep the record in sessionStorage
  // so it survives the reloads that erased three earlier `window`-based
  // spies and left every diagnostic reading `spy: None`.
  if (window.__gfSpyOn) return;
  window.__gfSpyOn = 1;
  const log = (what) => {
    try {
      const k = '__gfSpy';
      const a = JSON.parse(sessionStorage.getItem(k) || '[]');
      a.push(what);
      sessionStorage.setItem(k, JSON.stringify(a.slice(-40)));
    } catch (e) {}
  };
  log({ ev: 'doc', t: Date.now() });
  const wrap = () => {
    const orig = window.gfOpenLineupSection;
    if (typeof orig !== 'function' || orig.__wrapped) return false;
    const w = function (open) {
      let st = '';
      try { st = (new Error()).stack.split('\\n').slice(2, 5).join(' <- '); }
      catch (e) {}
      log({ ev: 'call', open: String(open), t: Date.now(), st: st });
      return orig.apply(this, arguments);
    };
    w.__wrapped = 1;
    window.gfOpenLineupSection = w;
    return true;
  };
  if (!wrap()) {
    const iv = setInterval(() => { if (wrap()) clearInterval(iv); }, 50);
  }
})();
"""


_FREEZE_JS = """
(() => {
  // Restore the UNWRAPPED fetch, captured by an init script before
  // gf-reload-after-save.js ever ran. With the wrapper gone no write
  // schedules a refresh at all, so there is no timer left to race.
  if (window.__gfRealFetch) { window.fetch = window.__gfRealFetch; }
  // ...and cancel anything already pending from a write before this.
  try { window.gfSuppressReload && window.gfSuppressReload(); } catch (e) {}
  if (window.__gfFrozen) return;
  window.__gfFrozen = setInterval(() => {
    try { window.gfSuppressReload && window.gfSuppressReload(); } catch (e) {}
  }, 60);
})();
"""


def _freeze_reloads(page):
    """Stop `gf-reload-after-save.js` refreshing the page for the rest of
    the take.

    ONE booking-mode save schedules TWO reloads here, about twelve
    seconds apart -- measured with a load listener, after four takes of
    reasoning about it wrongly. The second was landing on the
    freshly-opened Gig Line-Up panel and closing it, and NO "wait for the
    reload to land" can be right, because a later write simply schedules
    another one.

    Nor is `gfSuppressReload()` on an interval enough, which cost a fifth
    take: `_schedule`'s timer calls `_reloadWhenNothingIsOpen()` and that
    reloads IMMEDIATELY when no dialog is up, so there is no window for a
    poll to cancel it -- one reload duly slipped through at t=46.71.

    What is deterministic is removing the cause. The module schedules
    from inside its own `window.fetch` wrapper, so restoring the
    unwrapped function -- captured by an init script before any page
    script ran -- means no write schedules anything. The interval stays
    as a belt-and-braces for a refresh queued before this point.

    This is honest footage: the refresh redraws the SAME screen, so what
    it contributes to a recording is only the half-drawn skeleton the
    owner asked us to get rid of.
    """
    try:
        page.add_init_script(_FREEZE_JS)
    except Exception as e:
        print(f"  [freeze] add_init_script: {e}", file=sys.stderr)
    try:
        page.evaluate(_FREEZE_JS)
        ok = page.evaluate("() => window.fetch === window.__gfRealFetch")
        print(f"  [freeze] fetch unwrapped: {ok}", file=sys.stderr)
    except Exception as e:
        print(f"  [freeze] could not install: {e}", file=sys.stderr)


class _Loads:
    """Count page loads, so a reload can be WAITED OUT rather than guessed.

    Measuring this was the only thing that explained the Gig Line-Up
    section refusing to stay open: ONE booking-mode save produces TWO
    reloads about 11 seconds apart, and the second was landing on top of
    the freshly-opened panel and closing it. Every story I told about
    that before counting the loads was wrong, including the two fixes
    built on a single fixed sleep.
    """

    def __init__(self, page, st):
        self.n = 0
        self.last = 0.0
        self.st = st
        page.on("load", self._hit)

    def _hit(self):
        self.n += 1
        self.last = self.st.now()
        print(f"  [load] #{self.n} t={self.last:6.2f}", file=sys.stderr)


def _await_next_load(page, st, loads, cap=5.0, quiet=1.5):
    """Wait for the reload that follows a booking-mode save, then settle.

    Unwrapping `fetch` removed ONE of the two reloads a save produces;
    the other still arrives about eleven seconds later and comes from
    somewhere else, so it is waited FOR rather than prevented. Waiting on
    a quiet period alone cannot do this -- the gap between the click and
    that reload is longer than any quiet window short enough to be
    useful, so the quiet test passes while the reload is still coming.

    Returns True if it arrived. Not arriving is fine: `cap` then bounds
    the wait and the take carries on, which is the right failure for a
    thing that is a nuisance rather than a step.
    """
    baseline = loads.n
    started = st.now()
    while st.now() - started < cap:
        if loads.n > baseline:
            break
        page.wait_for_timeout(250)
    came = loads.n > baseline
    # ...and let any follow-up land before anything touches the page.
    last_seen = loads.n
    calm = st.now()
    while st.now() - calm < quiet:
        if loads.n != last_seen:
            last_seen = loads.n
            calm = st.now()
        page.wait_for_timeout(200)
    _drawn(page)
    print(f"  [reload] after save: arrived={came} total={loads.n}",
          file=sys.stderr)
    return came


def _settle_reloads(page, st, loads, quiet=7.0, cap=40.0):
    """Block until no page load has happened for `quiet` seconds.

    A single successful write on this page can schedule more than one
    refresh, and `gf-reload-after-save.js` also DEFERS while a dialog is
    up -- so "wait for the reload" is the wrong shape. What the next step
    needs is a page that has stopped reloading.
    """
    started = st.now()
    while st.now() - started < cap:
        idle = st.now() - max(loads.last, started - quiet)
        if idle >= quiet:
            break
        page.wait_for_timeout(500)
    _drawn(page)


def _open_lineup(page, st, cap=45.0, hold=2.0):
    """Open the Gig Line-Up disclosure and make sure it STAYS open.

    Two facts, both measured rather than reasoned about, decide the shape
    of this.

    `gfOpenLineupSection(open)` TOGGLES when called with no argument,
    which is how the button is wired -- so a click on an already-open
    panel CLOSES it, and the obvious "it did not open, click again"
    retry re-opens it. That is a two-click, nine-second pattern two
    takes filmed. So the click happens ONCE, for the gesture, and the
    state is asserted afterwards through the page's own opener with an
    explicit `true`, which is idempotent by construction.

    And this page reloads itself at times that move from take to take --
    t=14, t=45, t=76 across three runs, under three different theories,
    none of which survived the next run. A reload closes the panel and
    empties `window`, so no amount of opening it ONCE is enough. Rather
    than keep predicting the reload, this re-opens whenever it finds the
    panel shut and only returns once it has STAYED open for `hold`
    seconds with its nights drawn. That is the property the next step
    actually needs, and it does not care what caused the reload.
    """
    clicked = False
    started = st.now()
    while st.now() - started < cap:
        try:
            if not clicked:
                st.click("#toggleLineupSection", settle=1.2)
                clicked = True
            page.evaluate("() => window.gfOpenLineupSection"
                          " && window.gfOpenLineupSection(true)")
        except Exception:
            # Almost certainly a navigation mid-call; let it land.
            page.wait_for_timeout(500)
            try:
                _drawn(page, timeout=20000)
            except Exception:
                pass
            continue

        # OPEN and DREW ROWS are two different conditions, and reporting
        # them as one is how the first version of this loop printed "it
        # shut again" eight times at a panel that was open the whole
        # time and simply had not finished fetching.
        try:
            page.wait_for_function(
                "() => { const b = document.getElementById("
                "'lineupSectionBody');"
                "  return b && getComputedStyle(b).display !== 'none'"
                "    && b.querySelectorAll('.lineup-gig-toggle').length > 0; }",
                timeout=20000)
        except Exception:
            st_now = page.evaluate("""() => {
                const b = document.getElementById('lineupSectionBody');
                return {
                  open: !!(b && getComputedStyle(b).display !== 'none'),
                  rows: b ? b.querySelectorAll('.lineup-gig-toggle').length : -1,
                };
            }""")
            print(f"  [lineup] not ready yet: {st_now} -- re-asserting",
                  file=sys.stderr)
            continue

        # ...and it has to STAY open, which is the half a reload breaks.
        steady = st.now()
        ok = True
        while st.now() - steady < hold:
            page.wait_for_timeout(300)
            try:
                shut = page.evaluate(
                    "() => { const b = document.getElementById("
                    "'lineupSectionBody');"
                    "  return !b || getComputedStyle(b).display === 'none'; }")
            except Exception:
                ok = False
                break
            if shut:
                ok = False
                break
        if ok:
            return True
        print("  [lineup] it was open and then shut -- re-opening",
              file=sys.stderr)

    diag = page.evaluate("""() => {
        const b = document.getElementById('lineupSectionBody');
        const t = document.getElementById('toggleLineupSection');
        return {
          hasFn: typeof window.gfOpenLineupSection,
          bodyDisplay: b ? getComputedStyle(b).display : null,
          aria: t ? t.getAttribute('aria-expanded') : null,
          mode: document.body.dataset.gfBookingMode || null,
          rows: document.querySelectorAll(
              '#lineupSectionBody .lineup-gig-toggle').length,
          spy: (() => { try {
              return JSON.parse(sessionStorage.getItem('__gfSpy') || '[]');
          } catch (e) { return 'unreadable'; } })(),
        };
    }""")
    raise RuntimeError(f"Gig Line-Up would not stay open: {diag}")


def venue_two_ways_to_book(demo, st: Stage):
    """VENUES / Two Ways to Book. See scripts/venue-two-ways-to-book.md.

    The two shapes of the product, in the venue's own screens: artists
    booking the open slots themselves, and the room deciding instead.

    The switch is the subject, so it is shown being thrown rather than
    described -- `#venue_books_own_lineup` in Settings -> Booking
    Policies, whose own `onchange` saves it. Its label and help text are
    the honest description of the mode and are held on screen long enough
    to read, which is also why the narration is a plain reading of them.

    `demo.available_gigs` is seeded by `demo_env.seed_availability`: the
    Gig Line-Up board's whole content is "who can play this date", and at
    a venue that switched the setting on five minutes ago there is
    nothing there. Those rows are what an artist pressing "I'm Available"
    leaves behind, not an invented state.
    """
    page = st.page

    # COUNT THE RELOADS, rather than inferring them from what is missing.
    # Two takes were diagnosed backwards from a vanished `window` property;
    # a load listener says how many there were and exactly when.
    loads = _Loads(page, st)

    # KEEP A HANDLE ON THE REAL `fetch`, before any page script runs.
    # `gf-reload-after-save.js` wraps `window.fetch` at load and schedules
    # its refresh from inside that wrapper, so restoring the original is
    # the only way to stop the refresh DETERMINISTICALLY -- see
    # `_freeze_reloads`. An init script runs before every document's own
    # scripts, which is the one moment the unwrapped function exists.
    page.add_init_script("window.__gfRealFetch = window.fetch;")
    page.add_init_script(_SPY_JS)

    cal = f"{demo.base_url}/app/venue-create-gigs.html?venue_id={demo.venue_id}"
    # `domcontentloaded`, not `networkidle`: this page polls
    # (`/api/maintenance-status`, the unread badge, the hold-offer banner),
    # so the network never goes idle and a 30s `networkidle` goto times out
    # on a page that is in fact already drawn. The explicit wait below is
    # the real readiness signal and always was.
    page.goto(cal, wait_until="domcontentloaded")
    _drawn(page)                                     # a DRAWN month, not a skeleton
    st.mark("start")                                 # everything before this is cut
    st.beat(1.4)                                     # the month, open and booked

    # ── 1. the default: artists book it themselves ───────────────────────
    # A BOOKED night, opened. The owner's note on the first cut was that
    # :19-:38 was "the empty calendar or a blank screen for a lot of
    # time" -- so this half now opens a real gig and shows a real act on
    # it rather than pointing at an empty cell and waiting.
    booked = ('xpath=//div[contains(@class,"day")]'
              '[.//*[contains(@class,"gig")]][1]')
    try:
        page.wait_for_selector(booked, timeout=8000)
        st.click(booked, settle=1.6)                 # the night, as an artist took it
        st.beat(2.6)
        page.keyboard.press("Escape")
        st.beat(0.9)
    except Exception:
        st.beat(1.6)

    # ── 2. the switch ────────────────────────────────────────────────────
    st.click('text="Settings"', settle=1.0)
    page.wait_for_timeout(600)
    # The INPUT is hidden -- a styled switch, `<label class="toggle-switch">
    # <input id=...><span class="toggle-slider">` -- so the input carries
    # the state and the SLIDER is what a person clicks. Waiting on the
    # input resolves to a hidden element and times out.
    toggle = "#venue_books_own_lineup"
    slider = f"{toggle} + .toggle-slider"
    page.wait_for_selector(toggle, state="attached", timeout=20000)
    page.eval_on_selector(
        toggle, "el => el.closest('label').scrollIntoView("
                "{block:'center', behavior:'instant'})")
    page.wait_for_selector(slider, timeout=15000)
    # THE TOGGLE IS A NO-OP UNTIL THE SETTINGS HAVE LOADED.
    # `saveVenueBookingMode` opens with `if (!window._emailNotifLoaded)
    # return;` -- so clicking the slider before the Email Center's own
    # fetch has landed moves the switch on screen, saves NOTHING, and
    # reports nothing anywhere. Present is not working, again.
    try:
        page.wait_for_function("() => window._emailNotifLoaded === true",
                               timeout=20000)
    except Exception:
        page.wait_for_timeout(2000)

    # READ IT FIRST, THEN THROW IT. Saving the booking mode is a
    # successful PUT, so `gf-reload-after-save.js` reloads the page about
    # a second later -- the same mechanism as picking an act. Holding on
    # the help text AFTER the click therefore films the reload wiping it,
    # which is where two of the blank "Month YYYY" stretches came from.
    # The sentence is what the narration is reading, so it gets its hold
    # while the page is still standing still.
    st.beat(3.4)                                     # its own sentence, held to read
    _freeze_reloads(page)                            # no half-drawn skeletons
    st.click(slider, settle=1.0)                     # artists can no longer book

    # CONFIRM THE SAVE TOOK, rather than assuming it. `_revealLineupTab`
    # publishes the mode onto `body.dataset.gfBookingMode` from the one
    # place that has the server's answer, so that attribute going to
    # `venue_books` is the honest signal that the PUT came back ok.
    try:
        page.wait_for_function(
            "() => document.body.dataset.gfBookingMode === 'venue_books'",
            timeout=20000)
    except Exception:
        pass
    st.beat(0.9)                                     # the switch moves

    # ── 3. who is free, and the choosing ─────────────────────────────────
    _await_next_load(page, st, loads)

    # BACK TO THE CALENDAR, through the page's own switcher rather than a
    # tab CLICK. `#lineupSection` lives inside the calendar panel, so it
    # is legitimately hidden while Settings is showing -- and clicking
    # the tab button raced a navigation already in flight for 3.6s in an
    # earlier take. `switchTab` is button-optional on both calendars and
    # changes no URL, so it cannot reload anything.
    try:
        page.evaluate("() => window.switchTab && window.switchTab('calendar')")
    except Exception:
        pass
    page.wait_for_timeout(700)

    # The Gig Line-Up TAB was removed on 2026-12-04 -- the board is a
    # collapsible section at the top of the Calendar page now
    # (`#lineupSection`), and `?tab=lineup` renders nothing at all.
    page.wait_for_selector("#lineupSection", timeout=30000)
    try:
        page.eval_on_selector(
            "#lineupSection",
            "el => el.scrollIntoView({block:'start', behavior:'instant'})")
    except Exception:
        pass
    st.beat(1.0)

    _open_lineup(page, st)
    page.wait_for_timeout(1000)
    st.beat(2.2)                                     # the board's own sentence

    # The night somebody has answered for.
    #
    # NOT by XPath `[...][1]`: that predicate is per-CONTEXT, not global,
    # so it still resolves to every matching button and Playwright takes
    # the first -- which here is a collapsed row that is not visible, so
    # the wait burns its whole timeout however well the board drew. The
    # same shape as `.calendar .day`'s hidden `other-month` first cell.
    # So the page is asked which row is really on screen, and the answer
    # comes back as that row's own `data-gig`, which is unique.
    gig_id = page.evaluate("""() => {
        const rows = Array.from(
            document.querySelectorAll('#lineupSectionBody .lineup-gig-toggle'));
        const vis = rows.filter(r => {
            const b = r.getBoundingClientRect();
            return b.width > 0 && b.height > 0;
        });
        const want = vis.find(r => /available/i.test(r.textContent || ''));
        const pick = want || vis[0];
        return pick ? pick.getAttribute('data-gig') : null;
    }""")
    if not gig_id:
        raise RuntimeError("no visible line-up night to open")
    night = '.lineup-gig-toggle[data-gig="%s"]' % gig_id
    page.wait_for_selector(night, state="visible", timeout=15000)
    try:
        page.eval_on_selector(
            night, "el => el.scrollIntoView({block:'center', behavior:'instant'})")
    except Exception:
        pass
    page.wait_for_timeout(400)
    st.click(night, settle=1.6)                      # Show Act(s)
    page.wait_for_timeout(900)

    # Bring the whole list into frame. The owner: *"the screen needs to be
    # moved up so we can see all the options"* -- the acts rendered below
    # the fold, so the shot was three names with their slot pickers cut
    # off. Scrolled by the LAST act rather than the night, so the bottom
    # of the list is what has to be visible.
    try:
        page.eval_on_selector_all(
            "#lineupSectionBody .lineup-artist-row, #lineupSectionBody [class*=artist-row]",
            "els => { if (els.length) els[els.length-1]"
            ".scrollIntoView({block:'center', behavior:'instant'}); }")
    except Exception:
        pass
    page.wait_for_timeout(700)
    st.beat(2.6)                                     # three acts, each pickable

    # ── 4. picking one, and what it leaves behind ────────────────────────
    # Picking is a successful write, so `gf-reload-after-save.js` reloads
    # the page about a second later -- which is correct product behaviour
    # and, filmed naively, means the next few seconds are a half-drawn
    # skeleton calendar reading "Month YYYY". The first take of this shot
    # did exactly that. So the reload is WAITED OUT, and what it redraws
    # is the shot: the chip row at the top, where "Ready To Finalize" has
    # gone from 0 to 1 because this night now has somebody picked for it.
    # Same per-context `[1]` trap as the night row above, so this asks
    # for a button that is actually VISIBLE and takes the first of those.
    pick = '#lineupSectionBody button:visible:text-is("Pick")'
    try:
        page.wait_for_selector(pick, timeout=8000)
        st.click(pick, settle=1.0)
        st.beat(1.0)                                 # the pick registers
        _settle_reloads(page, st, loads, quiet=2.0, cap=10.0)
        page.eval_on_selector(
            "body", "() => window.scrollTo({top: 0, behavior: 'instant'})")
        st.beat(3.0)                                 # Ready To Finalize, now 1
    except Exception:
        st.beat(2.0)

    st.beat(1.2)
    st.mark("lineup")

    return st


_http_errors = []


def _tab(page, st, name, settle=1.4):
    """Switch tabs through the page's own switcher.

    Not a click on the tab BUTTON: both calendars define `switchTab` and
    it is button-optional, it changes no URL, and it therefore cannot
    race a navigation -- clicking the Calendar tab button raced one for
    3.96s in an early take of Two Ways to Book.
    """
    page.evaluate(f"() => window.switchTab && window.switchTab('{name}')")
    page.wait_for_timeout(int(settle * 1000))
    st.beat(0.4)


def _scroll_to(page, selector, block="center"):
    try:
        page.eval_on_selector(
            selector,
            "el => el.scrollIntoView({block: '%s', behavior: 'instant'})" % block)
        page.wait_for_timeout(450)
        return True
    except Exception:
        return False


def venue_payments(demo, st: Stage):
    """VENUES / Payments. See scripts/venue-payments.md.

    The money tabs are views over `transactions`, which
    `demo_env.seed_paid_history` fills with the rows a real settled
    booking leaves behind -- a `venue_charge` parent and an
    `artist_payout` child, the fee between them computed by the REAL
    `platform_fees.gross_fee_cents` against the REAL settings. Nothing
    here is stubbed, which is what lets the narration quote the fee.

    The saved CARD cannot be filmed: the demo instance has no Stripe
    keys, deliberately, and the saved-card read calls
    `stripe.PaymentMethod.retrieve`. So the shot is the Payment Method
    section and its real controls, which is exactly what the line
    describes.

    **A native `<select>` popup does not survive the capture, and that
    was MEASURED rather than assumed** (2026-12-28). Clicking the chooser
    and taking a `page.screenshot()` shows the option list perfectly --
    and the same click in a RECORDED video shows the select closed, with
    only its focus ring, because the popup is browser chrome and the
    video is a screencast of the page surface. A take built on the
    screenshot would have shipped a click that opens nothing. So the list
    is rendered IN the page by setting `size`, which is the same element
    showing its own real options, and `size` is put back before the next
    shot so the pane reads normally.

    The BANK option ships `hidden` and `venueCheckAchAvailable` unhides
    it from the setup-intent's `ach_enabled` -- which this instance
    cannot answer, having no Stripe keys. It is unhidden here because
    `ach_payments_enabled` is **'1'** in production, so a real venue
    genuinely sees both rails; the demo simply cannot reach the call that
    says so. Checked before filming it: showing a venue a bank option it
    does not get would be the kind of claim this series does not make.
    """
    page = st.page
    loads = _Loads(page, st)
    page.add_init_script("window.__gfRealFetch = window.fetch;")

    cal = f"{demo.base_url}/app/venue-create-gigs.html?venue_id={demo.venue_id}"
    page.goto(cal, wait_until="domcontentloaded")
    _drawn(page)
    _freeze_reloads(page)
    st.mark("start")
    st.beat(0.8)                                     # the month, before anything moves

    # ── line 1 (body ~0.2s): the calendar, then Payments opening ──
    _tab(page, st, "payments", settle=2.0)
    st.beat(1.0)

    # ── line 2 (body ~7.0s): the Payment Method chooser, opened ──
    since = st.now()
    for sel in ("#venuePmChoice", "#venueAddCardSection", "#venueAddCardBtn"):
        if _scroll_to(page, sel, "center"):
            break
    st.beat(0.6)
    st._step("payment method", since)

    opened = False
    if page.locator("#venuePmChoice").count():
        # Both rails visible: the bank option is real and on in production.
        page.evaluate("""() => {
            const o = document.getElementById('venuePmChoiceBank');
            if (o) o.hidden = false;
        }""")
        st.click("#venuePmChoice", settle=0.35, approach=0.7)
        # ...and now draw the list the screencast can actually see.
        opened = bool(page.evaluate("""() => {
            const s = document.getElementById('venuePmChoice');
            if (!s) return false;
            s.dataset.gfSize = s.size;
            s.size = s.options.length;
            s.style.width = 'auto';
            return true;
        }"""))
        st.beat(5.0)                                 # both options, held to read
        if opened:
            # The list CLOSES again and nothing is picked. Choosing a rail
            # fires `venuePickMethod`, which mounts the Stripe card element
            # -- and this instance has no keys, so the pane that expands is
            # an amber "Stripe is not configured yet. Contact platform
            # admin..." banner, which sat on screen for six seconds of the
            # first take under the line about collecting payment. The
            # chooser showing both rails IS the shot the line describes;
            # the form behind it is the part that cannot be filmed, and
            # reaching for it anyway is how a demo defect gets published.
            page.evaluate("""() => {
                const s = document.getElementById('venuePmChoice');
                s.size = Number(s.dataset.gfSize || 0);
                s.style.width = '';
                s.blur();
            }""")
            st.beat(2.6)                             # the section, settling
    else:
        st.beat(7.6)

    # ── lines 3-4 (body ~12.8 / ~18.7): Who Pays the Artist ──
    since = st.now()
    if _scroll_to(page, "#venueBillingModeCard", "center"):
        st.beat(6.6)
        st._step("who pays", since)

    # ── lines 5-7 (body ~24.9 on): Billing History, the shot the fee
    # sentences are read over -- the charge and the payout are different
    # numbers on the same night.
    since = st.now()
    for sel in ("#venueTxnTable", "#venueTransactions", "#billingHistory",
                "[id*=illingHistory]", "[id*=Transactions]"):
        if _scroll_to(page, sel, "start"):
            break
    st.beat(4.6)
    st._step("billing history", since)
    page.mouse.wheel(0, 240)
    st.beat(5.0)
    page.mouse.wheel(0, 240)
    st.beat(5.2)
    page.mouse.wheel(0, 220)
    st.beat(3.6)
    st.mark("payments")
    return st


def artist_find_gigs(demo, st: Stage):
    """ARTISTS / Find Gigs. See scripts/artist-find-gigs.md.

    Filmed as the ACT (`SIDES`), so the calendar is the artist's own and
    the radius control is theirs. The two doors -- book it yourself at a
    venue that lets artists book, tell them you are available at one that
    does not -- are different gigs, so the modal is opened twice.
    """
    page = st.page
    loads = _Loads(page, st)
    page.add_init_script("window.__gfRealFetch = window.fetch;")
    # A take can look perfect and contain a failed request: the gig modal
    # rendered "Modal data fetch failed: 500" on film while the take
    # itself reported success. Anything non-2xx from the API is named.
    def _note(r):
        if r.status >= 400 and "/api/" in r.url:
            _http_errors.append((r.status, r.url))
            print(f"  [http] {r.status} {r.url.split('?')[0][-70:]}",
                  file=sys.stderr)
    page.on("response", _note)

    cal = f"{demo.base_url}/app/artist-book-gigs.html?artist_id={demo.artist_id}"
    page.goto(cal, wait_until="domcontentloaded")
    _drawn(page)
    _freeze_reloads(page)
    st.mark("start")
    st.beat(1.4)                                     # the month

    # The radius control: the line says 1-100 and the label says so too.
    for sel in ("#calendarRadius", "#radiusMiles", "[id*=adius]"):
        if _scroll_to(page, sel, "center"):
            st.beat(3.0)
            break
    else:
        st.beat(1.5)

    # A FUTURE, OPEN night -- `.gig.open` is `getGigClass`'s own answer
    # for a bookable one. The first `.calendar .gig` is a PAST date (the
    # month is dealt from today with two nights behind it), and clicking
    # it opened "Past Gig Details": a modal with no pay, no Book button
    # and nothing the next three lines describe.
    # FORWARD A MONTH FIRST. `deal_month` deals from TODAY, so December
    # holds only the two nights that have already happened; every OPEN
    # night is in January. Filming the month the page opens on gave a
    # calendar with two past bubbles and no `.gig.open` to click at all.
    # `getGigClass` has twelve outcomes and only some are a night this
    # act can still act on. `open` is the plain bookable one, but
    # `demo_env.seed_availability` has already marked this act available
    # on the open nights, which makes them `available-mine` instead --
    # so a selector for `.open` alone found nothing and the modal never
    # opened. Preference order, first match wins.
    wanted = ('.calendar .gig.open', '.calendar .gig.available-mine',
              '.calendar .gig.booked-mine')
    # Advance on the ACTIONABLE classes only. `booked-mine` is present in
    # the opening month -- those are the two nights already played -- so
    # including it in this test meant the flow never stepped forward and
    # then opened a gig this act already has, which is a modal about the
    # past under narration about booking.
    try:
        if all(page.locator(w).count() == 0 for w in wanted[:2]):
            st.click("#nextMonth", settle=1.4)
            _drawn(page)
            st.beat(1.0)
    except Exception:
        pass
    gig = next((w for w in wanted if page.locator(w).count()), wanted[0])
    print(f"  [shot] night class: {gig}", file=sys.stderr)
    try:
        page.wait_for_selector(gig, state="visible", timeout=15000)
        _scroll_to(page, gig, "center")
        st.click(gig, settle=1.8)
        st.beat(4.5)                                 # pay, times, what the room wants
        st.beat(3.5)                                 # the Book / availability controls
    except Exception:
        st.beat(3.0)

    # CLOSE IT PROPERLY. This page's modal is `#modalOverlay` toggled by
    # a `hidden` CLASS -- it is not a `gf-modals` dialog, so
    # `closeAllModals()` does nothing to it, and the first take left it
    # open over every later shot.
    try:
        page.evaluate("""() => {
            if (window.closeAllModals) { try { window.closeAllModals(); } catch (e) {} }
            const m = document.getElementById('modalOverlay');
            if (m) m.classList.add('hidden');
        }""")
    except Exception:
        pass
    page.wait_for_timeout(900)

    # "Mark a whole run of dates at once" is the BULK availability list,
    # reached from `#artistMarkAvailBtn` on the calendar. The
    # `availability` TAB is the Band Calendar -- which members are away
    # -- a different feature that the line does not describe.
    # BOTH MODES, because the narration describes both and one venue
    # cannot be in two of them. Lines 4-5 need a venue artists can book
    # (the Book button above); lines 6-7 need one that books its own
    # line-up, where the only gesture is telling them you are free. The
    # bulk list is explicit about it -- with no `venue_books` venue on
    # the calendar it says "Nothing To Mark Yet", which is true and is
    # the wrong screen for the line. So the room switches modes, which
    # is a thing a real venue does, and the page is reloaded to see it.
    try:
        _c = sqlite3.connect(str(demo.db_path))
        _c.execute("UPDATE venues SET booking_mode = 'venue_books' WHERE id = ?",
                   (demo.venue_id,))
        _c.commit()
        _c.close()
        page.reload(wait_until="domcontentloaded")
        _drawn(page)
        _freeze_reloads(page)
        st.beat(1.2)
    except Exception as e:
        print(f"  [mode] could not switch: {e}", file=sys.stderr)

    # The button ships `display:none` and is revealed by
    # `_abgSyncAvailBulkBtn()`, which needs a venue behind it; when that
    # has not resolved the flow fell through to the `availability` TAB,
    # which is the Band Calendar -- a different feature from the one the
    # line describes. Reveal it rather than film the wrong screen.
    try:
        page.evaluate("""() => {
            const b = document.getElementById('artistMarkAvailBtn');
            if (b) b.style.display = '';
        }""")
        page.wait_for_selector("#artistMarkAvailBtn", state="visible",
                               timeout=8000)
        st.click("#artistMarkAvailBtn", settle=2.0)
        st.beat(5.0)                                 # a whole run of dates at once
        page.mouse.wheel(0, 260)
        st.beat(4.0)
    except Exception:
        _tab(page, st, "availability", settle=2.4)
        st.beat(4.5)
    st.mark("find-gigs")
    return st


def artist_showcases(demo, st: Stage):
    """ARTISTS / Showcases. See scripts/artist-showcases.md.

    The panel fetches NOTHING until the tab is opened
    (`GfShowcasesPanel.open()`), and `startLoads` refuses to run until
    the act is known -- `/api/showcases` with no `artist_id` does not
    fail, it GUESSES the account's lowest artist id, which on a
    three-band account is another band's list. So the URL carries the
    act and the tab is opened through `switchTab`, which is what calls
    `open()`.
    """
    page = st.page
    loads = _Loads(page, st)
    page.add_init_script("window.__gfRealFetch = window.fetch;")

    cal = (f"{demo.base_url}/app/artist-book-gigs.html"
           f"?artist_id={demo.artist_id}&tab=showcases")
    page.goto(cal, wait_until="domcontentloaded")
    page.wait_for_timeout(2500)
    _freeze_reloads(page)
    st.mark("start")
    st.beat(2.0)

    _tab(page, st, "showcases", settle=2.6)
    st.beat(4.0)                                     # the panel

    for sel in ("#shList", "#showcasesList", "[id^=sh]", ".sh-list"):
        if _scroll_to(page, sel, "start"):
            break
    # Long holds on purpose: this is a READING panel -- the headcount
    # line, the reply tallies and the row of controls are the content,
    # and `narrate.py` measured the voice at 60.8s over a 45.3s cut, so
    # the body was simply too short for what it had to say.
    st.beat(6.0)
    page.mouse.wheel(0, 240)
    st.beat(6.5)
    page.mouse.wheel(0, 240)
    st.beat(6.5)
    page.mouse.wheel(0, 240)
    st.beat(6.5)
    page.mouse.wheel(0, -360)
    st.beat(6.5)
    page.mouse.wheel(0, -360)
    st.beat(6.0)
    st.beat(5.0)
    st.mark("showcases")
    return st


def artist_getting_paid(demo, st: Stage):
    """ARTISTS / Getting Paid. See scripts/artist-getting-paid.md.

    Same seeded `transactions` as the venue Payments video, read from the
    other side: the act's Earnings History is the `artist_payout` child
    rows, whose `amount_cents` is the full posted pay because
    `platform_fee_artist_percent` is 0.
    """
    page = st.page
    loads = _Loads(page, st)
    page.add_init_script("window.__gfRealFetch = window.fetch;")

    cal = f"{demo.base_url}/app/artist-book-gigs.html?artist_id={demo.artist_id}"
    page.goto(cal, wait_until="domcontentloaded")
    _drawn(page)
    _freeze_reloads(page)
    st.mark("start")
    st.beat(1.2)

    _tab(page, st, "payments", settle=2.8)
    st.beat(4.0)                                     # the tab, arriving

    for sel in ("#artistPayoutAccount", "#payoutAccount", "[id*=ayoutAccount]"):
        if _scroll_to(page, sel, "center"):
            break
    st.beat(3.4)                                     # Payout Account

    for sel in ("#payoutSummary", "[id*=ayoutSummary]", "[id*=ending]"):
        if _scroll_to(page, sel, "center"):
            break
    st.beat(3.6)                                     # Pending / Summary

    for sel in ("#earningsHistory", "[id*=arningsHistory]", "[id*=arnings]"):
        if _scroll_to(page, sel, "start"):
            break
    st.beat(3.6)
    page.mouse.wheel(0, 320)
    st.beat(3.4)
    page.mouse.wheel(0, 320)
    st.beat(3.0)
    st.mark("getting-paid")
    return st


# Which account each video is filmed as. The venue videos were the only
# ones when this file was written and the login was hard-coded; an artist
# video signed in as the venue lands on a venue calendar, which is a long
# way from an obvious failure.
SIDES = {
    "venue-post-a-gig": "venue",
    "venue-two-ways-to-book": "venue",
    "venue-payments": "venue",
    "artist-find-gigs": "artist",
    "artist-showcases": "artist",
    "artist-getting-paid": "artist",
}


FLOWS = {
    "venue-post-a-gig": ("VENUES", "Post a Gig", venue_post_a_gig),
    "venue-two-ways-to-book": ("VENUES", "Two Ways to Book",
                                venue_two_ways_to_book),
    "venue-payments": ("VENUES", "Payments", venue_payments),
    "artist-find-gigs": ("ARTISTS", "Find Gigs", artist_find_gigs),
    "artist-showcases": ("ARTISTS", "Showcases", artist_showcases),
    "artist-getting-paid": ("ARTISTS", "Getting Paid", artist_getting_paid),
}


# ── assembly ──────────────────────────────────────────────────────────────

# Per-video pacing. A single rate for a whole take is a compromise: the
# stretch that needs air and the stretch that is four fields being typed
# want different speeds, and averaging them makes one slow and the other
# a blur. A plan is a list of (start, end, speed) in the 1x body's own
# clock -- `end` of None meaning "to the end of the take" -- and the
# segments must tile it with no gaps.
#
# venue-post-a-gig: the owner timed the dull part themselves (":33-:43 is
# too slow... can free up a ton of space, we can add this space at the
# end", 2026-11-12). That is the second slot's hours, pay and type being
# entered -- four retypes in a row, nothing to read. It plays at 3.4x.
# The closing shot, the month filling with the series, goes the other
# way: 1.4x, because it is the only thing in the video anyone needs time
# to actually look at, and because the last narration line now runs over
# it.
PLANS = {
    "venue-post-a-gig": [(0.0, 52.0, 1.9), (52.0, 78.0, 3.4),
                         (78.0, 146.0, 1.9), (146.0, None, 1.4)],
    # Two Ways to Book is a reading video, not a typing one: the switch's
    # help text and the act list both have to be legible, so it never hits
    # the 3.4x stretch Post a Gig uses for its form-filling. 1.2x is the
    # compromise that keeps a 67.8s take under about 65s finished -- the
    # owner asked for "around a minute" and then for more on screen, and
    # those pull against each other. The holds are what make the copy
    # readable, so the speed came up rather than the holds coming down.
    # Two Ways to Book is a READING video, not a typing one: the
    # switch's help text and the act list both have to be legible, so it
    # never hits the 3.4x stretch Post a Gig uses for form-filling. With
    # the harness no longer waiting out reloads it does not need to be
    # sped up at all -- a 54.7s take plus the two cards is 63.9s, which
    # is the "around a minute" that was asked for.
    # Segments are in the BODY's own 1x clock (subtract the 3.2s open
    # card from a time read off the finished cut). The middle one is the
    # page reloading itself between Settings and the Gig Line-Up board:
    # measured frame by frame at 33-36s of the cut, which is 29.8-33.8
    # here -- one black frame and three of the "Month YYYY" skeleton.
    # That reload is real product behaviour and cannot be predicted, so
    # it is not waited out; it is simply passed through at 4x, which
    # leaves about a second of it instead of four. The rest stays at 1x
    # because the switch's help text and the act names have to be read.
    "venue-two-ways-to-book": [(0.0, 29.5, 1.0), (29.5, 34.0, 4.0),
                               (34.0, None, 1.0)],
    # Payments and Getting Paid are reading videos end to end -- the
    # money columns have to be legible -- and neither reloads, so they
    # need no segment at all.
    "venue-payments": [(0.0, None, 1.0)],
    "artist-getting-paid": [(0.0, None, 1.0)],
    # 64.4s of body against 49.0s of speech: sped to put the last
    # word just before the close card instead of 18s of silence.
    "artist-showcases": [(0.0, None, 1.24)],
    # Find Gigs switches the venue's booking mode partway through, which
    # reloads the page; measured frame by frame, the skeleton is 25-29s
    # of the body. Passed through at 4x like the others.
    "artist-find-gigs": [(0.0, 24.5, 1.0), (24.5, 30.0, 4.0),
                         (30.0, None, 1.0)],
}


def plan_for(slug, speed):
    """The segments to cut a body into, or one segment at `speed`."""
    return PLANS.get(slug) or [(0.0, None, speed)]


def plan_map(plan, t, total):
    """Where `t` in the 1x take lands in the sped-up body.

    Narration is written against the picture, so every cue time in the
    script comes through here. Doing it by hand with one speed was
    already a source of slips; with four it would be hopeless.
    """
    out = 0.0
    for start, end, speed in plan:
        end = total if end is None else end
        if t <= start:
            break
        out += (min(t, end) - start) / speed
    return out


def respeed(src: pathlib.Path, dest: pathlib.Path, plan, total):
    """Play one file at several speeds and join the pieces.

    Each segment is trimmed, re-timed and concatenated in one graph, so
    there are no intermediate files to go stale. `setpts` wants
    PTS-STARTPTS or every segment after the first keeps the source's
    timestamps and the concat produces a file with a frozen hour in it.
    """
    n = len(plan)
    chains = [f"[0:v]split={n}" + "".join(f"[s{i}]" for i in range(n))]
    for i, (start, end, speed) in enumerate(plan):
        trim = f"trim=start={start:.3f}"
        if end is not None:
            trim += f":end={end:.3f}"
        chains.append(f"[s{i}]{trim},setpts=(PTS-STARTPTS)/{speed}[v{i}]")
    chains.append("".join(f"[v{i}]" for i in range(n))
                  + f"concat=n={n}:v=1:a=0[cat]")
    chains.append(f"[cat]fps={FPS},format=yuv420p[out]")
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(src),
        "-filter_complex", ";".join(chains), "-map", "[out]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", str(dest),
    ], check=True)
    return dest


def transcode(src: pathlib.Path, dest: pathlib.Path,
              start=0.0, duration=None, speed=1.0):
    """Playwright writes VP8 webm at whatever size it likes. One H.264 at
    exactly 1920x1080 so the three pieces concatenate without surprises.

    `start`/`duration` cut the recording down to the take: the file opens
    with a login and a page load that are in no video. `speed` is the one
    liberty taken with the footage -- the clicks and the typing are real,
    they are played a little faster -- so it stays a number someone chose
    rather than a default nobody noticed.
    """
    vf = (f"scale={W}:{H}:force_original_aspect_ratio=decrease,"
          f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black")
    if speed and abs(speed - 1.0) > 1e-6:
        vf += f",setpts=PTS/{speed}"
    vf += f",fps={FPS},format=yuv420p"

    args = ["ffmpeg", "-y", "-loglevel", "error"]
    if start:
        args += ["-ss", f"{start:.3f}"]
    if duration:
        args += ["-t", f"{duration:.3f}"]
    args += ["-i", str(src), "-vf", vf,
             # An intermediate: the join re-encodes it anyway, so spending
             # four minutes of this droplet's CPU on `-preset slow` here
             # buys a file that is thrown away. Quality is kept by the CRF.
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", str(dest)]
    subprocess.run(args, check=True)


def narration(slug):
    """The voice track, if narrate.py has made one."""
    wav = ROOT / "scripts" / f"{slug}.wav"
    return wav if wav.exists() else None


def music_for(slug):
    """The bed, if there is one.

    `video/music/<slug>.*` wins -- a track chosen for this video. Failing
    that `video/music/default.*`, a track for the whole series. Failing
    that the synthesised bed from music.py, which owes nobody anything
    but is not as good as a real one.
    """
    folder = ROOT / "music"
    kinds = (".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg")
    for stem in (slug, "default"):
        for f in sorted(folder.glob(f"{stem}.*")):
            if f.suffix.lower() in kinds:
                return f
    # ...and if there is exactly one track in there, that is the track.
    # Naming it `default.mp3` is a convention, not a hoop to jump through
    # when someone has dropped in the file they want used.
    loose = [f for f in sorted(folder.iterdir())
             if f.is_file() and f.suffix.lower() in kinds]
    if len(loose) == 1:
        return loose[0]
    bed = ROOT / "scripts" / f"{slug}-bed.wav"
    return bed if bed.exists() else None


#: Seconds to skip INTO the track, per video, on top of its first
#: audible sample. `venue-two-ways-to-book` wants the chorus at about
#: 0:34 and the track reaches full strength at 0:56, so it starts 22s in
#: (2026-12-28, the owner: *"make the music kick in faster louder part of
#: the track earlier, like :34 or so"*).
BED_OFFSETS = {
    "venue-two-ways-to-book": 22.0,
}


# Where the finished mix lands. -18 LUFS is about a dB quieter than these
# cuts used to run, and -2 dBTP is the half that matters.
MASTER_LUFS = -18.0
MASTER_TP = -2.0


def master(src: pathlib.Path, dest: pathlib.Path,
           lufs=None, tp=None):
    """One loudness and one REAL ceiling for the finished track.

    The mix used to end on `alimiter=limit=0.95` and that is the whole of
    the distortion the owner heard (2026-12-28). Three things were wrong
    with it and only the third is audible on its own.

    `alimiter` limits SAMPLE peaks. The peak that matters on playback is
    the TRUE peak -- the value the waveform reaches BETWEEN samples, which
    a reconstruction filter restores and which can sit well above the
    highest stored sample. All six cuts measured a clean sample peak and
    **0.0 to +0.2 dBTP**, so `astats` reported "no clipped samples" about
    files that were already over. A check that cannot see the failure mode
    reads as a pass.

    0.95 is -0.45 dBFS, which leaves nothing for the AAC encoder, and a
    lossy codec overshoots by design: it reconstructs a waveform, not a
    sample list. Encoding a mix that is already at the ceiling is asking
    the decoder to clip it.

    And bare `alimiter` applies its own auto level adjustment, so it was
    pushing the mix UP toward that ceiling as well as holding it there.

    So the track is normalized instead, two-pass, which is the only way
    `loudnorm` hits a stated target rather than drifting toward one: pass
    one measures, pass two applies. `linear=true` asks for a single gain
    across the whole file -- no compression, so the per-clip balancing
    `narrate.mix` did survives intact -- and `loudnorm` falls back to
    dynamic normalization only if that gain cannot meet the ceiling,
    which is worth knowing about and so is printed.
    """
    lufs = MASTER_LUFS if lufs is None else lufs
    tp = MASTER_TP if tp is None else tp
    spec = f"I={lufs}:TP={tp}:LRA=11"

    probe = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(src),
         "-af", f"loudnorm={spec}:print_format=json", "-f", "null", "-"],
        capture_output=True, text=True).stderr
    try:
        m = json.loads(probe[probe.rfind("{"):probe.rfind("}") + 1])
        measured = (f":measured_I={m['input_i']}:measured_TP={m['input_tp']}"
                    f":measured_LRA={m['input_lra']}"
                    f":measured_thresh={m['input_thresh']}"
                    f":offset={m['target_offset']}:linear=true")
        was = f"{float(m['input_i']):.1f} LUFS / {float(m['input_tp']):+.1f} dBTP"
    except Exception as e:
        # Unmeasurable means ONE PASS, which drifts toward the target
        # rather than hitting it -- but it still enforces the ceiling,
        # and a ceiling applied imprecisely beats no ceiling at all.
        print(f"  ! could not measure {src.name} ({e}); one-pass master",
              file=sys.stderr)
        measured, was = "", "unmeasured"

    out = subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-nostats", "-i", str(src),
         "-af", f"loudnorm={spec}{measured}",
         "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "1", str(dest)],
        capture_output=True, text=True)
    if out.returncode:
        raise RuntimeError(f"master failed: {out.stderr[-600:]}")
    kind = "dynamic" if "dynamic" in out.stderr else "linear"
    print(f"  master: {was}  ->  {lufs} LUFS / {tp} dBTP ({kind})")
    return dest


def soundtrack(voice, music, seconds, dest: pathlib.Path, music_db=-12.0,
               solo_db=-4.0, first=3.3, last_end=None, slug_for_bed=None):
    """Voice over music, at one level all the way through.

    It used to duck: `sidechaincompress` keyed on the voice pulled the
    bed down under every line. Textbook, and wrong here -- the owner
    heard the music drop out whenever anyone spoke and asked for it to
    stay constant (2026-11-12). A bed that moves draws attention to
    itself; one that sits still is just the room. So the level is picked
    once, low enough to live under the voice for the whole video.

    The music is looped if it is short, trimmed if it is long, and fades
    at both ends so it never just stops.

    Levels, measured rather than guessed. With ducking, -13 dB gave a
    music-only passage of -25.9 dB mean. Without it the same level would
    sit on top of the voice, so it comes down to -17: still audible on
    its own, and about 14 dB under a speaking line, which is where a bed
    stops competing. A product video is watched at whatever volume the
    laptop was already at, so the voice has to win by a wide margin --
    but a bed nobody can hear is not a bed, it is a file that made the
    render slower.
    """
    if not music:
        return voice
    if last_end is None:
        last_end = seconds - 6.0

    # The bed is looped to fill the video (`-stream_loop -1` below), and
    # a loop that lands inside the picture is audible as the track
    # starting over -- which is what happened at 114.2s against a 106.8s
    # cue, four seconds from the end (the owner, 2026-11-12). Nothing
    # said so: the filter graph loops without complaint. So say so. The
    # fix is never a longer loop, it is a shorter cut.
    # The bed's audible window, which is not its file. The cut is sized
    # to where the music PLAYS; see bed_window.
    seek, bed_end = bed_window(music)
    # Where in the TRACK this video starts. `bed_window` finds the first
    # audible sample so the music starts on frame one; that is about
    # loudness at t=0, not about which section plays when. This track is
    # a slow build -- soft to ~16s, climbing to ~48s, full from ~56s --
    # so a video that starts at the top spends its whole length in the
    # build and lands the big section under the close card, where there
    # is no voice and it reads as a drone. Starting further in puts the
    # chorus where the video needs it. Measured per video, in the track's
    # own clock.
    offset = BED_OFFSETS.get(slug_for_bed or "", 0.0)
    if offset:
        seek = seek + offset
    plays = bed_end - seek
    if plays and seconds > plays + 1.0:
        print(f"  ! the cut is {seconds:.1f}s and {music.name} plays for "
              f"{plays:.1f}s -- the ending will be silent, or the bed will "
              f"restart. Speed the body up or shorten the take.",
              file=sys.stderr)

    low = 10 ** (music_db / 20.0)             # under the voice
    high = 10 ** (solo_db / 20.0)             # when nobody is speaking
    fade = 1.4
    ramp = 1.2

    # The envelope, in three moves: the cue comes in at full strength,
    # steps down as the first line starts, and comes back up once the
    # last one has finished -- so the open and the hold at the end have
    # music in them rather than a whisper. Ducking under every single
    # line was the previous try and the owner heard it pumping; this
    # moves twice in ninety seconds and both moves are under something.
    a, b = first - 0.6, first + 0.6            # down, around the first line
    c, d = last_end + 0.2, last_end + 0.2 + ramp
    env = (f"if(lt(t,{a:.2f}),{high:.4f},"
           f"if(lt(t,{b:.2f}),{high:.4f}+({low:.4f}-{high:.4f})*(t-{a:.2f})/{b - a:.2f},"
           f"if(lt(t,{c:.2f}),{low:.4f},"
           f"if(lt(t,{d:.2f}),{low:.4f}+({high:.4f}-{low:.4f})*(t-{c:.2f})/{ramp:.2f},"
           f"{high:.4f}))))")

    # Level the track before anything else. This one swings 20 dB on its
    # own -- a soft intro at -22.6 dB mean, a full chorus at -12.5, an
    # outro at -31.4 -- so a fixed gain cannot hold a bed steady under a
    # voice: the same number that sits nicely under the chorus leaves the
    # intro inaudible and the outro gone. `dynaudnorm` evens it out over
    # a moving window. Settings measured, not chosen: f=250:g=15:m=12
    # left the outro 7 dB down, f=100:g=5:m=30 flattened everything
    # (which pumps), these hold intro/chorus/outro within 2 dB.
    # It is what makes "the bed is at -12 dB" a true
    # statement about every second of it rather than about its average.
    chain = (
        f"[1:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=mono,"
        f"atrim={seek:.3f}:{seek + seconds:.3f},asetpts=N/SR/TB,"
        # The drone, gone. A spectrogram of the close card showed a solid
        # band from DC to ~500 Hz running continuously under the music --
        # the owner heard it as "humming under the track", and it is only
        # audible there because no voice is over it. `highpass` at 80 Hz
        # with two poles takes the sustained sub-bass and leaves the
        # musical content: nothing a phone or a laptop speaker can
        # reproduce lives below it anyway, and on something that can, it
        # was mud rather than bass. Before `dynaudnorm`, so the normaliser
        # is not busy lifting energy that is about to be thrown away.
        f"highpass=f=80:poles=2,"
        f"dynaudnorm=f=150:g=9:p=0.95:m=20,"
        f"volume=eval=frame:volume='{env}',"
        f"afade=t=out:st={max(0.0, seconds - fade):.3f}:d={fade}[bed];"
        f"[0:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=mono[voc];"
        f"[voc][bed]amix=inputs=2:normalize=0:duration=longest[out]"
    )
    # FLOAT, not s16, and no limiter here. The mix is handed to `master`
    # below, which needs the real peaks to measure; writing s16 at this
    # point clips them off and then reports a clean file.
    raw = dest.with_name(dest.stem + "-premaster.wav")
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", str(voice),
        "-stream_loop", "-1", "-i", str(music),
        "-filter_complex", chain, "-map", "[out]",
        "-c:a", "pcm_f32le", "-ar", "48000", "-ac", "1", str(raw),
    ], check=True)
    master(raw, dest)
    raw.unlink(missing_ok=True)
    return dest


def write_timing(slug, stage, head, plan, total, card_seconds):
    """When each step happens in the FINISHED cut.

    Narration is written against the picture, and the picture's clock is
    not the take's: the head is trimmed, the body may be sped up, and the
    open card sits in front of all of it. Rather than have me guess cue
    times into the script by hand, every step is written down where it
    really lands, so the script can be set to the video instead of the
    video edited to the script.
    """
    steps = []
    for what, took, at in stage.log:
        landed = plan_map(plan, at - head, total)
        began = plan_map(plan, max(0.0, at - head - took), total)
        steps.append({"at": round(card_seconds + landed, 2),
                      "took": round(landed - began, 2), "what": what})
    dest = OUT / f"{slug}-timing.json"
    dest.write_text(json.dumps({
        "open_card": card_seconds,
        "plan": [[a, b, sp] for a, b, sp in plan],
        "body_seconds": round(plan_map(plan, total, total), 2),
        "head_trimmed": round(head, 2),
        "steps": steps,
    }, indent=2))
    return dest


def join(parts, dest: pathlib.Path, audio=None):
    """Concatenate by filter, not by the concat demuxer: the pieces are
    encoded separately and a stream copy of mismatched GOPs is how a cut
    ends up with a frozen second at the join.

    `audio` is the narration track from narrate.py, laid over the whole
    cut. It is muxed, never mixed into the picture encode, so a rewritten
    line is a thirty-second job rather than another full encode.
    """
    args = ["ffmpeg", "-y", "-loglevel", "error"]
    for p in parts:
        args += ["-i", str(p)]
    n = len(parts)
    if audio:
        args += ["-i", str(audio)]
    args += ["-filter_complex",
             "".join(f"[{i}:v]" for i in range(n)) + f"concat=n={n}:v=1:a=0[v]",
             "-map", "[v]", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
             "-pix_fmt", "yuv420p"]
    if audio:
        # -shortest, so a narration track that outruns the picture cannot
        # extend the video with a black tail.
        args += ["-map", f"{n}:a", "-c:a", "aac", "-b:a", "160k", "-shortest"]
    # +faststart moves the moov atom to the front of the file. Without it
    # ffmpeg writes it last, and a browser streaming the file over HTTP
    # cannot find the header until it has the whole thing -- Firefox
    # reports that as "No video with supported format and MIME type
    # found", which sounds like a codec problem and is not one. Every
    # upload target (YouTube included) prefers it too.
    args += ["-movflags", "+faststart", str(dest)]
    subprocess.run(args, check=True)


def build_audio(slug, body, final):
    """Whatever sound this cut has: voice, bed, both, or neither."""
    voice, music = narration(slug), music_for(slug)
    if not voice and not music:
        return None, ""
    seconds = (OPEN_CARD + probe_seconds(body)
               + probe_seconds(OUT / f"{slug}-close.mp4"))
    if voice and music:
        track = OUT / f"{slug}-audio.wav"
        cues = ROOT / "scripts" / f"{slug}-cues.json"
        edges = json.loads(cues.read_text()) if cues.exists() else {}
        return (soundtrack(voice, music, seconds, track,
                           music_db=MUSIC_DB[0], solo_db=MUSIC_SOLO_DB[0],
                           first=edges.get("first", 3.3),
                           last_end=edges.get("last_end"),
                           slug_for_bed=slug),
                " + voice + music")
    if voice:
        return voice, " + voice"
    track = OUT / f"{slug}-audio.wav"
    return (soundtrack(None, music, seconds, track, slug_for_bed=slug)
            or music), " + music"


def bed_window(path, floor_db=-40.0):
    """(first audible second, last audible second) of a music file.

    Both ends matter and for different reasons.

    The END, because a file is longer than its music: this track runs
    106.8s and stops playing at about 99, so a cut made to the file
    length finishes on silence under the held logo -- measured -30.6 dB,
    which reads as the audio dropping out, the same fault as a bed that
    restarts.

    The START, because a file begins before its music: this one has
    0.37s of digital silence and then fades in, and on top of that the
    mixer used to apply its own 0.8s fade. Together that is more than a
    second of nothing over the opening card, which the owner heard at
    once -- "Start the music on frame one of the video, now it starts a
    second after" (2026-11-12). So the bed is trimmed to its first
    audible sample and there is no fade-in at all.
    """
    out = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", str(path),
         "-af", f"silencedetect=noise={floor_db}dB:d=0.25", "-f", "null", "-"],
        capture_output=True, text=True).stderr
    total = probe_seconds(path)
    starts = [float(x) for x in re.findall(r"silence_start: ([0-9.]+)", out)]
    ends = [float(x) for x in re.findall(r"silence_end: ([0-9.]+)", out)]
    head = ends[0] if starts and starts[0] < 0.05 and ends else 0.0
    # Only a silence running to the end of the file counts: a quiet bar
    # mid-track is still the track. ffmpeg closes the last run at EOF
    # with a silence_end equal to the duration, so "no end" and "ends
    # where the file ends" are the same case -- checking only for a
    # missing end found nothing on a track whose tail is plainly silent.
    tail = total
    if starts and starts[-1] > head:
        if not ends or abs(ends[-1] - total) < 0.25:
            tail = starts[-1]
    return head, tail


def probe_seconds(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True).stdout.strip()
    return float(out or 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("slug", choices=sorted(FLOWS))
    ap.add_argument("--body-only", action="store_true")
    ap.add_argument("--music-db", type=float, default=-10.0,
                    help="bed level under the voice (default -10)")
    ap.add_argument("--music-solo-db", type=float, default=-1.0,
                    help="bed level where nobody is speaking (default -1)")
    ap.add_argument("--from-body", action="store_true",
                    help="re-cut the body already in out/, no filming")
    ap.add_argument("--speed", type=float, default=1.0,
                    help="play the body faster (1.25 is about as far as "
                         "screen footage goes before it reads as a trick)")
    args = ap.parse_args()

    audience, feature, flow = FLOWS[args.slug]
    MUSIC_DB[0] = args.music_db
    MUSIC_SOLO_DB[0] = args.music_solo_db
    OUT.mkdir(parents=True, exist_ok=True)

    if args.from_body:
        # Re-cut what is already on disk. A take costs five minutes here
        # and most iterations are about pacing, not about the take.
        body = OUT / f"{args.slug}-body.mp4"
        if not body.exists():
            sys.exit(f"no body to re-cut: {body}")
        # Cards older than cards.html are cards from before the last edit.
        # A color change sat unrendered through three re-cuts because
        # --from-body only re-joins, and nothing said so (2026-11-12).
        design = (ROOT / "cards.html").stat().st_mtime
        stale = [k for k in ("open", "close")
                 if (OUT / f"{args.slug}-{k}.mp4").exists()
                 and (OUT / f"{args.slug}-{k}.mp4").stat().st_mtime < design]
        if stale:
            sys.exit(f"{', '.join(stale)} card(s) predate cards.html -- "
                     f"re-run make_cards.py before re-cutting")
        plan = plan_for(args.slug, args.speed)
        if plan != [(0.0, None, 1.0)]:
            tag = "-".join(f"{sp:g}" for _, _, sp in plan)
            fast = OUT / f"{args.slug}-body-{tag}x.mp4"
            # Only if it is missing or older than the body it came from:
            # most re-cuts are about the cards or the voice track, and
            # re-encoding a minute of 1080p to change neither is four
            # minutes of this droplet for nothing.
            if not fast.exists() or fast.stat().st_mtime < body.stat().st_mtime:
                respeed(body, fast, plan, probe_seconds(body))
            body = fast
        final = OUT / f"{args.slug}.mp4"
        audio, what = build_audio(args.slug, body, final)
        join([OUT / f"{args.slug}-open.mp4", body,
              OUT / f"{args.slug}-close.mp4"], final, audio=audio)
        print(f"cut:  {final}{what}")
        return
    raw_dir = OUT / f"_raw-{args.slug}"
    raw_dir.mkdir(exist_ok=True)

    started = time.time()
    with demo_env.running() as demo:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(args=[
                "--no-sandbox", "--force-device-scale-factor=1",
                "--hide-scrollbars", "--disable-gpu",
            ])
            context = browser.new_context(
                viewport={"width": W, "height": H},
                device_scale_factor=1,
                record_video_dir=str(raw_dir),
                record_video_size={"width": W, "height": H},
                # NO SERVICE WORKER, because the app reloads itself when
                # one takes control. `sw-register.js` listens for
                # `controllerchange` and calls `location.reload()` -- which
                # is right in the product (a fresh worker has to control
                # the tab it was fetched by) and ruinous on film: every
                # take runs in a BRAND NEW browser profile, so the worker
                # installs, activates and reloads the page out from under
                # whatever was on screen. That is the reload that kept
                # closing the Gig Line-Up panel, and it is nothing to do
                # with `gf-reload-after-save.js`, which I blamed for it
                # across four takes.
                service_workers="block",
            )
            context.add_init_script(path=str(ROOT / "cursor.js"))
            # Sign in through the context's own request client, which
            # shares its cookie jar. Doing it as a fetch() inside the page
            # raced index.html's own redirect and died with "execution
            # context was destroyed" -- and signing in is not in any of
            # these videos anyway.
            # AN ARTIST CANNOT SEE A TEST VENUE. `demo_env` sets
            # `is_test = 1` so the venue is never auto-suspended for
            # having no card -- right for the venue videos, and the exact
            # thing that filters it out of `list_gigs` for everybody
            # else, so the first artist take filmed an EMPTY calendar.
            # Flipped only for the artist side; nothing suspends a venue
            # inside a 60-second take, because that sweep is the
            # scheduler's and this instance does not run it.
            if SIDES.get(args.slug) == "artist":
                _c = sqlite3.connect(str(demo.db_path))
                _c.execute("UPDATE venues SET is_test = 0, "
                           "payment_status = 'active' WHERE id = ?",
                           (demo.venue_id,))
                _c.commit()
                _c.close()

            who = demo.artist if SIDES.get(args.slug) == "artist" else demo.venue
            r = context.request.post(
                demo.base_url + "/api/login",
                data={"email": who["email"], "password": demo.password})
            if r.status != 200:
                raise RuntimeError(f"demo login failed: {r.status} {r.text()[:200]}")

            # The video file starts here, so everything after this is on
            # the clock the trim is measured against.
            t0 = time.monotonic()
            page = context.new_page()
            stage = Stage(page, t0)

            try:
                flow(demo, stage)
            except Exception:
                # A failed take is a debugging problem, and the reason is
                # always on screen.
                shot = OUT / f"{args.slug}-FAILED.png"
                try:
                    page.screenshot(path=str(shot))
                    print(f"failure shot: {shot}", file=sys.stderr)
                    print("slot rows:", page.eval_on_selector_all(
                        ".slot-row", "e => e.length"), file=sys.stderr)
                    _log = getattr(demo, "server_log", None)
                    if _log:
                        _t = pathlib.Path(_log).read_text(errors="replace")
                        _i = _t.rfind("Traceback")
                        print("---- server traceback ----\n"
                              + (_t[_i:_i + 2500] if _i >= 0
                                 else "(none in server log)"),
                              file=sys.stderr)
                except Exception:
                    pass
                raise

            # A 500 during a take is a defect even when the take
            # succeeds -- the artist gig modal rendered "Modal data fetch
            # failed: 500" ON FILM while the run reported success. The
            # server's traceback is deleted with the instance, so it is
            # read here, while it still exists.
            if _http_errors:
                _log = getattr(demo, "server_log", None)
                if _log and pathlib.Path(_log).exists():
                    _t = pathlib.Path(_log).read_text(errors="replace")
                    # The TAIL, not the head: a FastAPI traceback opens
                    # with a dozen starlette middleware frames and the
                    # exception -- the only line that says what broke --
                    # is the last one. A head-anchored slice printed
                    # 2600 characters of middleware and nothing else.
                    _lines = [l for l in _t.splitlines()
                              if "/opt/gigsfill/backend" in l
                              or "Error" in l or "Exception" in l]
                    print("---- server error (app frames) ----\n"
                          + "\n".join(_lines[-18:] or ["(none)"]),
                          file=sys.stderr)

            video = page.video
            context.close()                 # flushes the file
            browser.close()
            raw = pathlib.Path(video.path())

    # Where the beats actually went. A take that was written for fifty
    # seconds and came out at two minutes does not announce which step
    # ate the difference.
    for label, took, at in stage.log:
        if took >= 1.0:
            print(f"  {at:6.1f}s  {took:5.2f}s  {label}")

    head = max(0.0, stage.marks.get("start", 0.0) - 0.3)
    tail = stage.marks.get("end")
    length = (tail + 0.4 - head) if tail else None
    body = OUT / f"{args.slug}-body.mp4"
    # 1x on disk, always. The speed-up is part of the CUT -- applied
    # below and by --from-body -- so that re-cutting a take at the speed
    # it was filmed at cannot square it, and so the pace can change
    # without re-filming.
    transcode(raw, body, start=head, duration=length)
    body_1x = probe_seconds(body)
    write_timing(args.slug, stage, head, plan_for(args.slug, args.speed),
                 body_1x, card_seconds=OPEN_CARD)
    for f in raw_dir.glob("*.webm"):
        f.unlink()
    raw_dir.rmdir()
    cut = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(body)],
        capture_output=True, text=True).stdout.strip() or 0)
    print(f"body: {body}  ({cut:.1f}s, trimmed {head:.1f}s of head"
          f"{'' if args.speed == 1 else f', {args.speed}x'})")

    plan = plan_for(args.slug, args.speed)
    if plan != [(0.0, None, 1.0)]:
        tag = "-".join(f"{sp:g}" for _, _, sp in plan)
        fast = OUT / f"{args.slug}-body-{tag}x.mp4"
        respeed(body, fast, plan, body_1x)
        body = fast

    if not args.body_only:
        for kind in ("open", "close"):
            card = OUT / f"{args.slug}-{kind}.mp4"
            if not card.exists():
                subprocess.run([
                    sys.executable, str(ROOT / "make_cards.py"),
                    "--audience", audience, "--feature", feature,
                    "--slug", args.slug], check=True)
                break
        final = OUT / f"{args.slug}.mp4"
        audio, what = build_audio(args.slug, body, final)
        join([OUT / f"{args.slug}-open.mp4", body,
              OUT / f"{args.slug}-close.mp4"], final, audio=audio)
        print(f"cut:  {final}{what}")

    print(f"({time.time() - started:.0f}s)")


if __name__ == "__main__":
    sys.exit(main())
