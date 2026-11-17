"""The availability calendar pins the day you clicked.

2026-11-17, reported: *"Availability tab on artist page...clicking a day,
doesn't lock that day in, so the mouse changes the day when i move it down
to the lower left of page to uncheck my other bands or make selections."*

Two causes at once. `selected` was tracked but never drawn, so a click left
nothing on screen saying which day was in. And the day panel sits BELOW the
grid, so the pointer crosses other cells on its way to the band
checkboxes — each one firing `peek`, which repoints the panel. On an
unmarked day that panel has no checkboxes at all, so the controls being
reached for vanished mid-reach.

The calendar's own design already said "click toggles, hover inspects …
neither of which changes anything" — but the scope checkboxes rendered on a
hover were live, which is the one control in that panel that writes.
"""
import os
import pathlib
import re
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = pathlib.Path(ROOT, "app/static/js/band-calendar.js")


def test_the_calendar_runs_against_a_real_dom():
    """Drives tests/js/band_calendar_pin_dom.js: the ring, the preview, and
    that unchecking a band saves the CLICKED day."""
    if not shutil.which("node"):
        pytest.skip("node not available")
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "band_calendar_pin_dom.js")],
        capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


def test_the_pinned_day_is_drawn():
    """One owner for the ring: `markSelected()`, called at the end of
    `render()`. The cells cannot carry it themselves — the "open on today"
    default assigns `selected` after they are built, so the first render
    drew a panel with no ring to match it."""
    src = SRC.read_text()
    assert ".gfbc-cell.gfbc-sel {" in src, "the ring needs a style"
    render = src[src.index("Cal.prototype.render"):]
    render = render[:render.index("\n  };")]
    assert "this.markSelected();" in render
    assert render.index("this.selected = todayIso_") < \
        render.index("this.markSelected();"), "the ring is drawn after the default"
    assert 'cls += " gfbc-sel"' not in src, "two owners is one too many"


def test_leaving_the_grid_restores_the_clicked_day():
    """The fix for the report itself. Without it the panel keeps whatever
    cell the pointer crossed last on its way out."""
    src = SRC.read_text()
    assert 'querySelector(".gfbc-grid")' in src
    body = src[src.index('querySelector(".gfbc-grid")'):]
    body = body[:body.index("// Open on today")]
    assert 'addEventListener("mouseleave"' in body
    assert "self.showDetail(self.selected)" in body


def test_hover_never_changes_the_chosen_day():
    """`peek` must stay read-only — the restore above is built on it."""
    src = SRC.read_text()
    peek = src[src.index("Cal.prototype.peek = function"):]
    peek = peek[:peek.index("\n  };")]
    assert "this.selected" not in peek, "peek must not pin the hovered day"


def test_a_preview_does_not_disable_the_scope_boxes():
    """Deliberately NOT belt-and-braces. `disabled` inside an editable day is
    the dead end the old "All bands" radio created — a mode with no way out —
    and `test_the_scope_control_cannot_trap_the_user` guards it. A preview
    needs no guard: leaving the grid restores the clicked day, so the pointer
    cannot reach a preview's controls at all."""
    src = SRC.read_text()
    block = src[src.index("Cal.prototype.scopeBlock"):]
    block = block[:block.index("\n  };")]
    assert '(past ? " disabled" : "")' in block
    assert "peeking" not in block and "locked" not in block


def test_the_preview_says_which_day_is_which():
    """The two panels differed only by the date in the heading, which is what
    made the panel look like it was wandering."""
    src = SRC.read_text()
    detail = src[src.index("Cal.prototype.showDetail"):]
    detail = detail[:detail.index("var mounted = {}")]
    assert "var previewing = Boolean(this.selected && day !== this.selected)" in detail
    assert 'class="gfbc-peek"' in detail
    assert "stays selected" in detail
    assert ".gfbc-peek {" in src and ".gfbc-peeknote {" in src


@pytest.mark.parametrize("page", ["app/user-profile.html",
                                  "app/artist-book-gigs.html"])
def test_both_calendars_get_the_fix(page):
    """`me` mode on the profile and `band` mode on the artist page share the
    panel and the scope control, so both pages must serve the new file."""
    html = pathlib.Path(ROOT, page).read_text()
    m = re.search(r"band-calendar\.js\?v=(\d+)", html)
    assert m, f"{page} does not load the calendar"
    assert int(m.group(1)) >= 38, f"{page} still serves a cached old copy"
