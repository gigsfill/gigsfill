"""Clearing a day off shows on the booking calendar straight away.

2026-11-11, the owner: "Availability tab, i unclicked a day that i had set
as unavailable. going back to calendar is still shows it until i refresh
the page... want it to be instant."

Two modules draw days off: `band-calendar.js` (the grid on the Availability
tab, which updates itself in place) and `artist-availability-marks.js` (the
initials on the booking calendar). The second caches the month it has
fetched — `if (key === _loadedKey) return true` — and nothing told it a day
had changed, so switching tabs redrew the same stale marks. Switching tabs
is not a page load, which is why only F5 fixed it.

The fix is an event, not a reload: a reload would throw away the tab, the
month and anything half-typed, to redraw two squares.

Verified in Chromium: mark present, day cleared, mark gone, day marked
again, mark back — no reload.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BAND = ROOT / "app/static/js/band-calendar.js"
MARKS = ROOT / "app/static/js/artist-availability-marks.js"
PAGE = ROOT / "app/artist-book-gigs.html"

EVENT = "gf:days-off-changed"


def test_the_change_is_announced():
    assert EVENT in BAND.read_text()


def test_every_way_of_changing_a_day_announces_it():
    """Three of them: one day clicked, a day's scope changed, and a whole
    weekday's worth saved from the sheet. A caller that forgets leaves the
    stale mark back again for that one path."""
    src = BAND.read_text()
    assert src.count("announceChange(") == 4      # one definition, three calls
    for fn in ("Cal.prototype.onDay", "Cal.prototype.saveScope"):
        body = src[src.index(fn):]
        body = body[:body.index("\n  };")]
        assert "announceChange(" in body, fn


def test_it_is_announced_only_after_the_server_agreed():
    """A mark that clears on click and comes back on the next load is
    worse than one that takes a moment."""
    src = BAND.read_text()
    body = src[src.index("Cal.prototype.onDay"):]
    body = body[:body.index("\n  };")]
    assert body.index("await fetch") < body.index("announceChange(")
    # ...and after the early return that handles a refused save.
    assert body.index("this.busy = false;\n        return;") < body.index("announceChange(")


def test_the_marks_listen():
    src = MARKS.read_text()
    assert f'document.addEventListener("{EVENT}"' in src


def test_the_listener_drops_the_cached_month():
    """`load()` returns early when the window it holds matches the grid, so
    a plain refresh() would redraw exactly the same stale marks."""
    src = MARKS.read_text()
    fn = src[src.index("async function forceRefresh"):]
    fn = fn[:fn.index("\n  }")]
    assert '_loadedKey = ""' in fn
    assert "await refresh()" in fn


def test_nothing_reloads_the_page():
    """Asked for as "auto refresh page"; done as a repaint. A reload here
    would drop the tab, the month and anything half-typed in order to
    redraw two squares."""
    for f in (BAND, MARKS):
        code = "\n".join(ln for ln in f.read_text().splitlines()
                         if not ln.strip().startswith(("//", "*", "/*")))
        assert "location.reload" not in code, f.name


def test_both_modules_are_on_the_calendar_page():
    """The event is pointless if only one of them is loaded."""
    src = PAGE.read_text()
    assert "band-calendar.js" in src
    assert "artist-availability-marks.js" in src
