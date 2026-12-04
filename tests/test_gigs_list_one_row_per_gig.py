"""The venue's "Show All Gigs" list: one row per gig, slots behind an arrow.

2026-11-21, the owner: *"show all gigs button in the venue calendar. Let's
change this so it only shows one row per gig, even if there's multi slots. If
multi slots have an arrow button that the user can show or hide all of the
slots below it indented."*

The behavior lives in `tests/js/gigs_list_one_row_per_gig.js`, which drives
the real modal in jsdom. What is checked HERE is the half a DOM test cannot
reach: the launcher that builds the rows is inline in venue-create-gigs.html,
and the two things that would quietly undo this are a) it going back to one
push per slot, and b) the modal being changed for the three OTHER callers
that still pass flat rows.
"""
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
MODAL = APP / "static" / "js" / "public-gigs-list-modal.js"
VENUE_PAGE = APP / "venue-create-gigs.html"


def _launcher() -> str:
    src = VENUE_PAGE.read_text()
    a = src.index("window.openVenueCreateGigsList = function () {")
    b = src.index("  };\n</script>", a)
    return src[a:b]


def test_the_launcher_pushes_once_per_gig():
    """It used to `rows.push` inside a `slots.forEach`, so a three-act night
    was three rows that differed only in the time column."""
    fn = _launcher()
    # Strip comments so the check cannot match its own prose.
    code = re.sub(r"/\*.*?\*/", "", fn, flags=re.S)
    code = re.sub(r"//[^\n]*", "", code)
    assert "_children" in code, (
        "the launcher no longer groups slots under their gig")
    assert "slots.forEach" not in code, (
        "the launcher is back to one row per slot -- a `slots.forEach` that "
        "pushes is exactly the shape this change removed")
    # Two pushes: the multi-slot branch and the single-slot branch.
    assert code.count("rows.push(") == 2, (
        "expected one push per branch, found %d" % code.count("rows.push("))


def test_the_launcher_gives_every_row_an_id():
    """`_row_id` is what the arrow toggles. Without it the modal refuses to
    draw an arrow at all -- deliberately, since an index would shift under
    every sort and expand a different gig than the one clicked."""
    code = _launcher()
    assert "_row_id: g.id" in code, code[-400:]


def test_date_stays_the_first_column():
    """The arrow is rendered into the first cell, so a caller that reorders
    the columns would put it somewhere it does not line up with."""
    code = _launcher()
    m = re.search(r"columns:\s*\[([^\]]*)\]", code)
    assert m, "the launcher no longer passes a column order"
    first = [c.strip().strip("'\"") for c in m.group(1).split(",") if c.strip()][0]
    assert first == "date", "first column is %r, not 'date'" % first


def test_the_parent_row_names_nobody_at_all():
    """The date line's Artist cell is EMPTY on a multi-slot night.

    It used to read "2 of 3 booked" / "All 2 open", and that count came from
    `artist_name`, which is NULL until an act ACCEPTS -- so a night with an
    offer out, or a pick, said "All 2 open" beside a Status column saying
    Offer Out. 2026-12-04, the owner: *"under artist column we have 'All 2
    open', which isn't true. so let's not have anything on this line, just
    have the artist names if booked when expanded."*

    Repointed rather than loosened: the assertion it replaces pinned the
    summary, which an owner decision removed. What still has to hold is the
    other half of the original rule -- the parent must not borrow ONE slot's
    artist as the gig's, which would read as "this act is playing" on a
    night three acts are playing.
    """
    code = _launcher()
    assert "_artist_summary" not in code, (
        "the count is gone; it read artist_name, which is NULL until an "
        "act accepts")
    assert "_slot_count" in code
    assert re.search(r"artist_name:\s*''", code), (
        "the multi-slot parent should carry no single artist name")


def test_the_parent_time_span_comes_from_the_slots():
    """`gigs.start_time` is recorded in this repo as unreliable on multi-slot
    gigs -- gig-modal.js computes its own baseline from the slots for the
    same reason."""
    code = _launcher()
    assert "slots.map(s => s.start_time)" in code, code[-600:]
    assert "slots.map(s => s.end_time)" in code


# ── the shared modal keeps its three flat callers working ─────────────────

FLAT_CALLERS = [
    "artist-profile-v2.js",
    "venue-profile-v2.js",
]


def test_children_are_optional_in_the_modal():
    """Three of the four callers pass flat rows and were not touched. The
    modal must treat `_children` as absent-by-default, not required."""
    src = MODAL.read_text()
    assert "Array.isArray(r._children) ? r._children : []" in src, (
        "`_kids` no longer tolerates a row without children")


@pytest.mark.parametrize("name", FLAT_CALLERS)
def test_a_flat_caller_was_not_asked_to_change(name):
    src = (APP / "static" / "js" / name).read_text()
    assert "_children" not in src, (
        "%s now builds child rows -- if that is intended, give it the same "
        "jsdom coverage the venue list has" % name)


def test_the_children_never_enter_the_sorted_array():
    """The whole reason they hang off the parent. Every comparator in this
    module sorts `STATE.rows` directly, so a child in that array would be
    sorted away from its gig -- and the list would look perfectly correct
    until someone clicked a column header.
    """
    src = MODAL.read_text()
    body = src[src.index("function sortRows()"):src.index("function _cityState")]
    assert "_children" not in body and "_kids" not in body, (
        "sortRows now knows about children, which means they are in the "
        "array it sorts")


def test_the_export_is_flattened_not_collapsed():
    src = MODAL.read_text()
    for fn in ("function exportCsv()", "function exportPdf()"):
        body = src[src.index(fn):src.index(fn) + 1800]
        assert "_flatRows()" in body, (
            "%s exports the collapsed view, so a multi-slot night would "
            "lose every slot but one from the download" % fn)


def test_the_list_modal_moved_its_cache_buster():
    """Four pages load this one. A fix is not live until every `?v=` moves,
    and this file is the one that is shared the most widely."""
    seen = set()
    pages = []
    for p in sorted(APP.glob("*.html")):
        txt = p.read_text()
        for m in re.finditer(r"public-gigs-list-modal\.js\?v=(\d+)", txt):
            seen.add(int(m.group(1)))
            pages.append(p.name)
    assert seen, "public-gigs-list-modal.js is not loaded by any page"
    assert min(seen) >= 13, (
        "served at v=%s on %s, below the v=13 this change needs"
        % (sorted(seen), pages))
    assert len(seen) == 1, (
        "served at %s -- one page kept an older copy (%s)"
        % (sorted(seen), pages))


def test_the_list_under_jsdom():
    """Drives tests/js/gigs_list_one_row_per_gig.js against the real module.

    The source checks above would all pass against a modal that rendered the
    arrow and never opened anything. This is the half that presses it.
    """
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "gigs_list_one_row_per_gig.js")],
        cwd=ROOT, capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout
