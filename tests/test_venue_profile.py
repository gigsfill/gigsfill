"""Venue profile redesign + venue cover photo.

The spec block is the point of this page: GigsFill already collects stage
dimensions, PA, sound engineer, lighting, load-in, arrival window, typical
pay and bar/food tabs, and the old profile showed none of it. That data is
what an artist decides on.

Critically it stays behind the existing artist-only gate in
/api/venues/{id}/public. That gate is a deliberate 2026-08-08 audit fix —
without it an anonymous scraper could enumerate every venue's operations
catalog — so the redesign renders what the server chose to send rather
than asking for more.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENUES = ROOT / "backend" / "routes" / "venues.py"
PAGE_JS = ROOT / "app" / "static" / "js" / "venue-profile-v2.js"


def test_artist_only_gate_still_strips_the_spec_fields():
    """The single most important assertion here. If this ever passes
    vacuously the venue ops catalog is public."""
    src = VENUES.read_text()
    idx = src.index("if not viewer_is_artist:")
    block = src[idx:idx + 900]
    for field in ("stage_width_ft", "stage_depth_ft", "sound_equipment_description",
                  "sound_engineer_details", "lighting_description",
                  "load_in_out_details", "default_pay_dollars",
                  "bar_tab_details", "food_tab_details"):
        assert field in block, f"{field} is no longer stripped for non-artists"


def test_newly_exposed_fields_are_not_sensitive():
    """Only rating and the hero pointer were added to the public payload.
    Rating already appears on venue cards; the hero fields point at one of
    the venue's own public images."""
    src = VENUES.read_text()
    # Anchor on the SELECT block rather than whichever column happens to be
    # last — adding a field shouldn't break this test, only removing a gate
    # should.
    i = src.index("FROM venues\n            WHERE id = :id")
    select_block = src[src.rindex("SELECT", 0, i):i]
    assert "avg_rating" in select_block and "hero_media_id" in select_block
    # The gated list must not have shrunk to let something through.
    #
    # Bounded by the end of the tuple rather than by a fixed 900 characters
    # (2026-11-16): a comment added inside the list pushed the last entry
    # past the window and failed a correct file — the very mistake
    # `_function_body` below was written to stop, in this same file.
    gate_start = src.index("if not viewer_is_artist:")
    gate = src[gate_start:src.index("):", gate_start)]
    assert "artist_frequency_days" in gate
    # Everything the artist-only block has ever covered is still in it.
    for field in ("has_stage", "load_in_out_details", "bar_tab_details",
                  "food_tab_details", "default_pay_dollars",
                  "arrival_time_type", "notes_to_artists"):
        assert field in gate, f"{field} is no longer gated"


def _function_body(js, name):
    """The whole function, brace-matched.

    A fixed-width slice was used here and it broke on 2026-10-14 for the
    worst reason: a COMMENT grew and pushed the real check past the window,
    so a correct file failed. A test that depends on how much prose sits
    above the code is testing the prose.
    """
    i = js.index("function " + name)
    j = js.index("{", i)
    depth = 0
    for k in range(j, len(js)):
        if js[k] == "{":
            depth += 1
        elif js[k] == "}":
            depth -= 1
            if depth == 0:
                return js[i:k + 1]
    raise AssertionError(f"unbalanced braces in {name}")


def _code_only(js):
    """Drop `//` line comments, so assertions test code and not prose.

    Written immediately after the first version of this test matched the
    phrase it was forbidding inside a comment that explained the rule.
    """
    out = []
    for line in js.split("\n"):
        i = line.find("//")
        out.append(line if i < 0 else line[:i])
    return "\n".join(out)


def test_page_renders_only_what_the_server_sent():
    """No client-side re-request of gated data, and no pretending."""
    js = PAGE_JS.read_text()
    block = _code_only(_function_body(js, "renderSpecs"))
    # The gate itself.
    assert "viewer_is_artist" in block
    # Non-artists get nothing at all: no teaser element, and crucially the
    # section is not marked present before the early return, which would
    # leave a nav link pointing at an empty section. 2026-10-14.
    gate = block[:block.index("viewer_is_artist")]
    assert "present[" not in gate, "a section is marked present before the artist gate"
    assert "v2SpecsLocked" not in block, (
        "the 'Sign in as an artist' teaser is back; non-artists should see "
        "no Room section at all")


def test_venue_hero_media_is_ownership_checked():
    """Same risk as the artist side: a crafted id could otherwise publish
    another venue's upload."""
    src = VENUES.read_text()
    idx = src.index('if "hero_media_id" in data:')
    block = src[idx:idx + 1200]
    assert "FROM venue_media" in block
    assert "venue_id = :vid" in block
    assert "does not belong to this venue" in block


def test_venue_hero_can_be_cleared():
    src = VENUES.read_text()
    idx = src.index('if "hero_media_id" in data:')
    assert "SET hero_media_id = NULL" in src[idx:idx + 1200]


def test_venue_focal_is_clamped():
    src = VENUES.read_text()
    idx = src.index('    def _focal(key):')
    assert "max(0.0, min(100.0" in src[idx:idx + 600]


def test_venue_hero_columns_in_schema_and_orm():
    db_py = (ROOT / "backend" / "db.py").read_text()
    models = (ROOT / "backend" / "models.py").read_text()
    # Both artists and venues now carry these, so expect two of each.
    for col in ("hero_media_id", "hero_focal_x", "hero_focal_y"):
        assert db_py.count(col) >= 2, col
        assert models.count(col) >= 2, col


def test_site_wide_gigs_are_narrowed_to_this_venue():
    """/api/gigs/public returns every public gig on the platform. Rendering
    it unfiltered would show other venues' bookings on this page."""
    js = PAGE_JS.read_text()
    assert "Number(g.venue_id) === Number(venueId)" in js


def test_spec_rows_have_no_icons():
    """Nine emoji down the left of a facts table was decoration competing
    with the labels, not information."""
    js = PAGE_JS.read_text()
    idx = js.index("function renderSpecs")
    block = js[idx:js.index("function formatArrival")]
    assert "v2-spec-ico" not in block
    # No emoji survived in the row definitions.
    assert not any(ord(ch) > 0x2500 for ch in block), "emoji left in spec rows"


def test_spec_body_text_is_one_treatment():
    """Value and detail used to differ — white headline, muted detail — so a
    row with both looked like a different kind of row from one with only a
    detail. Stage and Arrival read unlike Load in / out for no reason the
    content justified."""
    html = (ROOT / "app" / "venue-profile.html").read_text()
    assert ".v2-spec-sub" not in html, "second body style still defined"
    idx = html.index(".v2-spec-value {")
    block = html[idx:idx + 420]
    # One color for the whole block. The specific value is a design choice
    # and may be tuned; what matters is that exactly one is declared and
    # nothing overrides it per-row.
    assert "color:" in block
    assert ".v2-spec-value .no {" not in html, (
        "a negative like 'Bring your own PA' must not be dimmed — for a band "
        "that is more important information, not less"
    )

    js = PAGE_JS.read_text()
    idx = js.index('$("v2Specs").innerHTML')
    render = js[idx:idx + 600]
    assert render.count("v2-spec-value") == 2, "value and detail should share a class"


# ── "See Open Gigs" went to the artist's own account ──────────────────
#
# 2026-11-19, the owner: *"venue public profile page, the 'See Open Gigs'
# button, takes user to the user account."*
#
# It pointed at `artist-book-gigs.html?artist_id=<me>`, which is the
# artist's own calendar. That page reads only `artist_id` and `tab` — it
# has no venue filter at all — so no query string would have scoped it to
# the venue being read. The open nights are already on the profile page in
# `#sec-dates`, already marked open vs booked, so the button goes there.

import shutil
import subprocess

import pytest

_NODE = shutil.which("node")


def test_the_open_gigs_button_does_not_leave_the_venues_page():
    """Source-level, so it holds even where node is unavailable."""
    src = PAGE_JS.read_text()
    i = src.index("async function renderAction(")
    body = src[i:src.index("\n  }", i)]
    code = "\n".join(l for l in body.split("\n")
                     if not l.lstrip().startswith("//"))
    assert "artist-book-gigs.html" not in code, (
        "the CTA links to the artist's own calendar, which has no venue "
        "filter and so cannot show this venue's gigs")
    assert 'href="#sec-dates"' in code


# Every query param the artist calendar reads, and what each is FOR.
#
# The tripwire below is about one thing: can a link scope that calendar to
# a single venue's bookable gigs? If it ever can, the venue-profile CTA
# should link there instead of to `#sec-dates`. So a new param does not get
# waved through by adding its name -- it has to be classified, and only
# `False` (does not scope) keeps the CTA's premise intact.
#
# 2026-11-22: `avail_venue` was added for the digest's "venues waiting on
# your availability" link. It names a venue, so it looks like the thing
# this guards -- and it is not. It opens `artist-availability-bulk.js`'s
# one-venue list, which exists only at a `venue_books` venue and shows
# dates to mark availability FOR, not gigs to book. The calendar itself is
# untouched; the overlay renders over the top. So the CTA still has
# nowhere to send an artist.
_CALENDAR_PARAMS = {
    "artist_id": False,    # which of the user's acts the page is for
    "tab": False,          # which tab to open; CLAUDE.md on ?tab=
    "avail_venue": False,  # opens the availability overlay, not a filter
}


def test_the_artist_calendar_still_has_no_venue_filter():
    """The premise of the fix above. If this changes, scoping a deep link
    becomes possible again and the CTA is worth revisiting."""
    import re

    init = (ROOT / "app" / "static" / "js"
            / "artist-book-gigs-init.js").read_text()
    params = sorted(set(re.findall(r"params\.get\(['\"]([a-z_]+)['\"]\)", init)))
    unclassified = [p for p in params if p not in _CALENDAR_PARAMS]
    assert not unclassified, (
        "the artist calendar reads %s, which this guard has never seen. "
        "Classify it in _CALENDAR_PARAMS: does a link using it scope the "
        "calendar to ONE venue's bookable gigs? If so, the venue-profile "
        "Open Gigs CTA should link there instead of #sec-dates."
        % unclassified)
    scoping = [p for p in params if _CALENDAR_PARAMS.get(p)]
    assert not scoping, (
        "%s scopes the calendar to one venue, so the CTA's premise no "
        "longer holds and it should be revisited" % scoping)


@pytest.mark.skipif(not _NODE, reason="node not installed")
def test_the_open_gigs_cta_suite():
    r = subprocess.run(
        [_NODE, str(ROOT / "tests" / "js" / "venue_profile_open_gigs_cta.js")],
        cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.skipif(not _NODE, reason="node not installed")
def test_the_spec_block_never_prints_a_raw_enum():
    """2026-11-19: `arrival_time_type` stores `no_earlier_than`, and the
    formatter matched on `"no earlier"` -- with a space. It never matched,
    so the raw column value was printed onto the public page. Every venue
    stores that value or `flexible`, so the row had never rendered right.

    The node suite EXECUTES the formatter; a source grep would have passed
    on the broken version, which contained every expected word in a string
    it never reached.
    """
    r = subprocess.run(
        [_NODE, str(ROOT / "tests" / "js" / "venue_profile_spec_block.js")],
        cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_time_correction_offers_overnight_under_node():
    """Drives tests/js/the_time_correction_offers_overnight.js.

    2026-11-23, the owner: *"Edit Gig modal, the times didnt auto correct.
    i chose 9pm to 12pm, clicking save did not auto correct to 12am, like
    we have in create gig."*

    It did not in either flow. `addSlotRow` builds the rows for the create
    form and the edit modal from the same code, so the two were equally
    silent -- the sanity gate measured the suggested set length by
    same-day subtraction, and an overnight suggestion is before the start
    by construction (9 PM to 12 AM reads as -1260 minutes). The overnight
    branch had never once fired; the AM-typo branch always had, which is
    why one flow felt like it corrected.
    """
    import os
    import shutil
    import subprocess
    if not shutil.which("node"):
        import pytest as _pt
        _pt.skip("node not available")
    res = subprocess.run(
        ["node", os.path.join("tests", "js",
                              "the_time_correction_offers_overnight.js")],
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout
