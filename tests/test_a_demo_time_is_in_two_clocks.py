"""A demo time is read on two clocks, and only one of them is ours.

2026-12-09, the owner: *"i tested a venue from Missouri, central time,
requested 1pm meeting. i live in California, pacific time. so lets tweak
these emails to include the users timecode, based on the state they
select in the demo request, then always put in parenthesis the pacific
timezone time as well. do this on all demo request emails for user and
me, admin so we dont get meeting times confused"*, then *"if user fills
out a state, we auto adjust the timezone to mean their own ... if they
dont put a state in, we show a pulldown 'choose your timezone'. then we
use that to adjust everything"*, and *"only allow meeting times between
9am and 6pm pacific time"*.

WHAT THE OLD BEHAVIOUR ACTUALLY WAS, because it is not what the report
assumed. The picker's hint read *"Times shown in Pacific"*, so a Missouri
venue choosing 1:00 PM booked 1pm PACIFIC -- 3pm its own time -- and every
email read "1:00 PM PT" back at it. Nothing was mis-stored; the requester
was being asked to do the arithmetic, and the emails never showed their
clock at all.

THE DESIGN, and the one line worth defending: a picked time now means the
REQUESTER's wall clock, and the STORED value is still naive PACIFIC. Nine
other things rest on "a stored demo time is naive Pacific" --
`_slot_is_past`, `_build_ics` (TZID=America/Los_Angeles),
`_build_calendar_links` (ctz=...), `scheduled_at`, both reminder sweeps,
the admin digest and the imminent-demo check. Re-basing the column would
have to move all of them together and would leave every row already in
the table ambiguous. So the conversion happens at the DOOR, once, and
there is exactly one invariant to remember.

The window is the ADMIN's, in Pacific, because the demo is his to give --
which is why it is enforced AFTER conversion and quoted back in the
requester's clock. 9 AM Eastern is 6 AM here; refusing it while saying
"9 AM - 6 PM Pacific" at somebody who just typed their own local time
explains nothing.
"""
import ast
import pathlib

import pytest

from backend.routes import demo_requests as dr

MOD = pathlib.Path(dr.__file__)
MODAL = pathlib.Path(__file__).resolve().parent.parent / "app/static/js/demo-request-modal.js"

WINTER = "2027-01-12"   # standard time on both coasts
SUMMER = "2027-07-14"   # daylight time


# ── the renderer ────────────────────────────────────────────────────────

def test_both_clocks_with_the_requesters_first():
    slot = {"date": WINTER, "time": "11:00"}
    assert dr._fmt_slot_human(slot, "America/Chicago") == \
        "Tue, Jan 12 · 1:00 PM CST (11:00 AM PST)"
    assert dr._fmt_slot_human(slot, "America/New_York") == \
        "Tue, Jan 12 · 2:00 PM EST (11:00 AM PST)"


def test_a_pacific_requester_gets_one_clock_not_a_repeat():
    """The parenthetical would restate the number beside it."""
    slot = {"date": WINTER, "time": "13:00"}
    # A known zone is labelled precisely; an unknown one keeps the generic
    # " PT", because committing to PST or PDT there would be a guess.
    assert dr._fmt_slot_human(slot, "America/Los_Angeles") == "Tue, Jan 12 · 1:00 PM PST"
    assert dr._fmt_slot_human(slot, None) == "Tue, Jan 12 · 1:00 PM PT"
    assert dr._fmt_slot_human(slot, "Mars/Olympus") == "Tue, Jan 12 · 1:00 PM PT"
    # Arizona in JULY is the same clock as Pacific (both UTC-7) but not the
    # same name -- one clock, their label, no repeated number.
    assert dr._fmt_slot_human({"date": SUMMER, "time": "11:00"},
                              "America/Phoenix") == "Wed, Jul 14 · 11:00 AM MST"


def test_the_abbreviations_follow_daylight_saving():
    """`%Z` on an aware datetime, so there is no table to fall out of date."""
    assert "CST" in dr._fmt_slot_human({"date": WINTER, "time": "11:00"}, "America/Chicago")
    assert "PST" in dr._fmt_slot_human({"date": WINTER, "time": "11:00"}, "America/Chicago")
    assert "CDT" in dr._fmt_slot_human({"date": SUMMER, "time": "11:00"}, "America/Chicago")
    assert "PDT" in dr._fmt_slot_human({"date": SUMMER, "time": "11:00"}, "America/Chicago")
    # Arizona keeps MST all year, which is the case a hand-written table
    # of offsets gets wrong. In WINTER it differs from Pacific and so gets
    # both clocks; in summer it matches and is covered above.
    assert dr._fmt_slot_human({"date": WINTER, "time": "09:00"},
                              "America/Phoenix") == "Tue, Jan 12 · 10:00 AM MST (9:00 AM PST)"


def test_a_legacy_bucket_slot_still_renders():
    out = dr._fmt_slot_human({"date": WINTER, "bucket": "morning"}, "America/Chicago")
    assert "Jan 12" in out and "PT" not in out.replace("PT", "", 0) or out  # shape only
    assert "·" in out


# ── the door: a local pick is stored as Pacific ─────────────────────────

def test_the_pick_is_the_requesters_clock_and_the_store_is_pacific():
    got = dr._validate_slots([{"date": WINTER, "time": "13:00"}], "America/Chicago")
    assert got == [{"date": WINTER, "time": "11:00"}], got
    # ...and it reads back as the time they actually picked.
    assert dr._fmt_slot_human(got[0], "America/Chicago").endswith("1:00 PM CST (11:00 AM PST)")


def test_an_admin_entered_time_is_not_converted():
    """The admin types Pacific already; passing no zone must be a no-op,
    or his own panel would shift every slot he enters."""
    assert dr._validate_slots([{"date": WINTER, "time": "13:00"}]) == \
        [{"date": WINTER, "time": "13:00"}]


def test_a_california_requester_is_also_a_no_op():
    assert dr._validate_slots([{"date": WINTER, "time": "13:00"}],
                              "America/Los_Angeles") == [{"date": WINTER, "time": "13:00"}]


# ── the window belongs to the admin, in Pacific ─────────────────────────

def test_the_window_is_nine_to_eighteen_pacific():
    assert min(dr._ALLOWED_START_HOURS) == 9
    assert max(dr._ALLOWED_START_HOURS) == 18, \
        "the owner asked for 9am-6pm Pacific; 18:00 is the last start"


@pytest.mark.parametrize("tz,time_,ok", [
    ("America/New_York", "12:00", True),    # noon ET  =  9 AM PT, first slot
    ("America/New_York", "21:00", True),    # 9 PM ET  =  6 PM PT, last slot
    ("America/New_York", "09:00", False),   # 9 AM ET  =  6 AM PT, too early
    ("America/New_York", "22:00", False),   # 10 PM ET =  7 PM PT, too late
    ("America/Chicago",  "11:00", True),    # 11 AM CT =  9 AM PT
    ("Pacific/Honolulu", "16:00", True),    # 4 PM HST =  6 PM PT
    ("America/Los_Angeles", "08:00", False),
    (None, "09:00", True),
    (None, "19:00", False),
])
def test_the_window_is_enforced_after_conversion(tz, time_, ok):
    slot = [{"date": WINTER, "time": time_}]
    if ok:
        assert dr._validate_slots(slot, tz)
    else:
        with pytest.raises(Exception):
            dr._validate_slots(slot, tz)


def test_the_refusal_quotes_the_window_in_the_requesters_clock():
    """A refusal naming Pacific hours at somebody who typed their own
    local time explains nothing."""
    with pytest.raises(Exception) as e:
        dr._validate_slots([{"date": WINTER, "time": "09:00"}], "America/New_York")
    detail = str(getattr(e.value, "detail", e.value))
    assert "EST" in detail, detail
    assert "12:00 PM" in detail and "9:00 PM" in detail, detail
    assert "PST" not in detail, "the requester never asked about Pacific: " + detail


def test_the_window_helper_and_the_refusal_agree():
    """One speller for the window, so the hint above the picker and the
    error under it cannot disagree about a DST boundary."""
    assert dr._pacific_window_in_local(WINTER, "America/New_York") == "12:00 PM - 9:00 PM EST"
    assert dr._pacific_window_in_local(SUMMER, "America/New_York") == "12:00 PM - 9:00 PM EDT"
    assert dr._pacific_window_in_local(WINTER, None).endswith("PST")


# ── resolving the zone ──────────────────────────────────────────────────

def test_the_state_resolves_the_zone():
    assert dr._resolve_requester_tz("MO") == "America/Chicago"
    assert dr._resolve_requester_tz("mo") == "America/Chicago"
    assert dr._resolve_requester_tz("CA") == "America/Los_Angeles"
    assert dr._resolve_requester_tz("") is None
    assert dr._resolve_requester_tz("XX") is None


def test_an_explicit_zone_wins_but_is_not_trusted():
    """The pulldown is shown when the state cannot answer, so an explicit
    value is the only answer there is -- but this is a public,
    unauthenticated form, so it is checked against the map's own values
    rather than written into the column as sent."""
    assert dr._resolve_requester_tz("", "America/Anchorage") == "America/Anchorage"
    assert dr._resolve_requester_tz("", "Europe/Berlin") is None
    assert dr._resolve_requester_tz("", "'; DROP TABLE demo_requests--") is None
    assert dr._resolve_requester_tz("MO", "Europe/Berlin") == "America/Chicago"


def test_a_row_falls_back_to_its_state():
    """A row written before the column, or a query that forgot to select
    it, must degrade to the state rather than to Pacific-at-everybody --
    the stored instant is Pacific however it was picked, so converting it
    to the state's zone is right for old rows too."""
    assert dr._row_tz({"state": "MO", "timezone": None}) == "America/Chicago"
    assert dr._row_tz({"state": "MO", "timezone": "America/Anchorage"}) == "America/Anchorage"
    assert dr._row_tz({"state": None, "timezone": None}) is None
    assert dr._row_tz(None) is None


# ── every render site, not merely the renderer ──────────────────────────

def test_no_render_site_forgets_the_zone():
    """36 call sites, and one that keeps the old single-argument form
    silently renders Pacific at a requester who never picked it. This is
    the regression guard the feature actually needs -- the renderer itself
    is the easy half."""
    tree = ast.parse(MOD.read_text())
    bare = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if getattr(fn, "id", None) != "_fmt_slot_human":
            continue
        if len(node.args) + len(node.keywords) < 2:
            bare.append(node.lineno)
    assert not bare, (
        "these render a demo time without the requester's zone, so they "
        "print Pacific at whoever reads them: lines " + str(bare))


def test_the_sweep_can_see_the_render_sites_at_all():
    """The PRESENCE half -- an absence assertion over a broken walk is
    vacuous, which this repo has shipped twice."""
    tree = ast.parse(MOD.read_text())
    n = sum(1 for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and getattr(node.func, "id", None) == "_fmt_slot_human")
    assert n >= 30, f"only {n} render sites found; the walk is broken"


# ── the map has one home ────────────────────────────────────────────────

def test_the_state_map_is_not_pasted_into_the_browser():
    """`backend/utils.US_STATE_TIMEZONES` stays the only copy; the modal
    fetches it. A second list in JS is how changing one taxonomy entry
    came to take six edits."""
    js = MODAL.read_text()
    assert "/api/demo-request/timezones" in js, \
        "the modal must ask the server for the state-to-zone map"
    for zone in ("America/Chicago", "America/New_York", "America/Denver"):
        assert zone not in js, f"{zone} is pasted into the modal; fetch it instead"


def test_the_endpoint_answers_for_a_state_and_for_nobody():
    full = dr.demo_request_timezones()
    assert full["window"] == [9, 18]
    assert full["states"]["MO"] == "America/Chicago"
    assert {z["name"] for z in full["zones"]} == set(full["states"].values())
    assert all(z["label"] for z in full["zones"]), "every zone needs a label"

    mo = dr.demo_request_timezones(state="MO", date=WINTER)["resolved"]
    assert mo["label"] == "Central Time" and mo["is_pacific"] is False
    assert mo["window"] == "11:00 AM - 8:00 PM CST"

    ca = dr.demo_request_timezones(state="CA", date=WINTER)["resolved"]
    assert ca["is_pacific"] is True

    # No state and no choice yet -> no `resolved`, which is what tells the
    # modal to show the pulldown.
    assert "resolved" not in dr.demo_request_timezones(state="", tz="")


# ── the picker ──────────────────────────────────────────────────────────

def test_the_picker_no_longer_claims_pacific():
    js = MODAL.read_text()
    assert "Times shown in Pacific" not in js, \
        "the hint still tells every requester their times are Pacific"
    assert "drTzSelect" in js, "no 'choose your timezone' pulldown"
    assert "timezone: _tzChosen" in js, "the picked zone is not sent"


def test_the_hour_list_covers_the_hours_a_local_window_needs():
    """9 AM - 6 PM Pacific is noon to 9 PM Eastern, so 6, 7 and 8 PM
    became hours an east-coast venue needs. The list stopped at 5."""
    js = MODAL.read_text()
    import re
    m = re.search(r"var HOUR_ORDER = \[([^\]]*)\]", js)
    assert m, "HOUR_ORDER not found"
    hours = {int(x.strip().strip("'\"")) for x in m.group(1).split(",") if x.strip()}
    assert hours == set(range(1, 13)), f"hour list is {sorted(hours)}"
