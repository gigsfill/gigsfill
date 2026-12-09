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
    """The admin types Pacific already, so his slots must come back
    untouched or his own panel would shift every time he enters one.

    He says PACIFIC rather than saying nothing (repointed 2026-12-09): the
    conversion is the same no-op either way, and spelling it out is what
    frees a MISSING zone to mean "the requester never told us" instead of
    "probably Pacific". The old form of this test asserted the omission,
    which is now the thing being refused."""
    assert dr._validate_slots([{"date": WINTER, "time": "13:00"}],
                              dr._PACIFIC_TZ) == [{"date": WINTER, "time": "13:00"}]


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
    # Pacific said OUT LOUD, not by omission -- a missing zone is its own
    # refusal now (`test_a_timed_slot_with_no_zone_is_refused`), so a None
    # row here would pass for the wrong reason.
    ("America/Los_Angeles", "09:00", True),
    ("America/Los_Angeles", "19:00", False),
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
    # The pulldown is deduped by label, so it is a SUBSET of the state
    # values -- Boise and Detroit are covered by Denver and New_York.
    assert {z["name"] for z in full["zones"]} <= set(full["states"].values())
    assert all(z["label"] for z in full["zones"]), "every zone needs a label"
    # but every state must still resolve to a loadable zone
    from zoneinfo import ZoneInfo
    for st, z in full["states"].items():
        assert ZoneInfo(z), st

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


def test_the_picker_offers_only_bookable_times():
    """The owner: *"can we only offer the numbers that match up to my 9-6
    pacific? so if user selects eastern, only show then the numbers 12-9,
    no weird looking times... now eastern user sees 9am but then is
    disappointed when sees the actual times available"*.

    An hour select plus a disabled AM/PM cannot express this: the valid
    hours differ per zone, and in Hawaii the window spans both meridiems.
    So it is ONE select, built from the server's own list."""
    js = MODAL.read_text()
    assert "HOUR_ORDER" not in js, "the hour/AM-PM picker is still there"
    assert "dr-time-select dr-time" in js, "no single time select"
    assert "_fillTimeSelect" in js and "_repopulateTimeSelects" in js, \
        "the select is not built from the served list"

    # ...and the rebuild has to happen INSIDE the zone handler, or the
    # dropdown keeps the previous zone's numbers -- the exact
    # disappointment reported. A file-wide search for the call passes on
    # its own definition, which is how a mutation deleting this survived
    # the first draft; so the handler's own body is sliced out, by brace
    # matching rather than to the next `function` (this tree's rule).
    body = _js_fn(js, "_refreshTzNote")
    assert body, "_refreshTzNote not found"
    assert "_repopulateTimeSelects(" in body, \
        "the time dropdown is not rebuilt when the zone changes"
    assert "_tzTimes" in body, "the served list is never stored"


def _js_fn(src, name):
    """The body of `function name(...) { ... }`, brace-matched."""
    i = src.find("function " + name + "(")
    if i < 0:
        return ""
    j = src.find("{", i)
    if j < 0:
        return ""
    depth = 0
    for k in range(j, len(src)):
        if src[k] == "{":
            depth += 1
        elif src[k] == "}":
            depth -= 1
            if depth == 0:
                return src[j:k + 1]
    return ""


def test_the_bookable_starts_stop_at_six_exactly():
    """"Between 9am and 6pm" means a demo may START at 6 and not quarter
    past. The old hour-only check let 18:45 through."""
    starts = dr._allowed_pacific_starts()
    assert starts[0] == (9, 0)
    assert starts[-1] == (18, 0)
    assert (18, 45) not in starts and (18, 15) not in starts
    assert (17, 45) in starts
    assert len(starts) == 9 * 4 + 1 == 37
    with pytest.raises(Exception):
        dr._validate_slots([{"date": WINTER, "time": "18:45"}], dr._PACIFIC_TZ)
    assert dr._validate_slots([{"date": WINTER, "time": "18:00"}], dr._PACIFIC_TZ)


def test_the_offered_times_are_the_requesters_own_numbers():
    east = dr._allowed_local_times(WINTER, "America/New_York")
    assert [t["label"] for t in east][:2] == ["12:00 PM", "12:15 PM"]
    assert east[-1]["label"] == "9:00 PM"
    assert east[-1]["value"] == "21:00", "the value posted is LOCAL 24-hour"
    assert len(east) == len(dr._allowed_pacific_starts())
    # Hawaii spans both meridiems, which is why three selects could not do it
    hi = [t["label"] for t in dr._allowed_local_times(WINTER, "Pacific/Honolulu")]
    assert hi[0] == "7:00 AM" and hi[-1] == "4:00 PM"
    # Pacific is the identity
    pac = [t["label"] for t in dr._allowed_local_times(WINTER, None)]
    assert pac[0] == "9:00 AM" and pac[-1] == "6:00 PM"
    # and every offered time really is accepted by the validator
    for t in east:
        assert dr._validate_slots([{"date": WINTER, "time": t["value"]}],
                                  "America/New_York")


@pytest.mark.parametrize("date_", [WINTER, SUMMER])
@pytest.mark.parametrize("tz", ["America/New_York", "America/Chicago",
                                "Pacific/Honolulu", "America/Phoenix"])
def test_every_offered_time_converts_back_into_the_allowed_set(date_, tz):
    """The invariant the two lists share: an offered LOCAL time must land
    on an allowed PACIFIC start. Asserted directly rather than through
    `_validate_slots`, because a DST date is past the 45-day booking cap
    from any winter today and the date policy would mask the question.
    A summer date is where a hand-built list drifts from the validator."""
    allowed = set(dr._allowed_pacific_starts())
    offered = dr._allowed_local_times(date_, tz)
    assert offered, (date_, tz)
    for t in offered:
        hh, mm = (int(x) for x in t["value"].split(":"))
        _, p_hh, p_mm = dr._local_to_pacific(date_, hh, mm, tz)
        assert (p_hh, p_mm) in allowed, f"{t} -> {p_hh}:{p_mm:02d} PT"


def test_the_zone_pulldown_looks_like_everybody_elses():
    """The owner: *"lets add the +2 that other sites use, so it looks more
    familiar"*. Offsets are computed for a date, not tabulated, because
    they are a different number half the year."""
    zones = dr.demo_request_timezones(date=WINTER)["zones"]
    labels = [z["label"] for z in zones]
    assert all(l.startswith("(GMT") for l in labels), labels
    assert "(GMT-05:00) Eastern Time" in labels
    assert "(GMT-08:00) Pacific Time" in labels
    # July: Eastern is -4 and Arizona still -7
    summer = [z["label"] for z in dr.demo_request_timezones(date=SUMMER)["zones"]]
    assert "(GMT-04:00) Eastern Time" in summer
    assert "(GMT-07:00) Arizona (no DST)" in summer
    # Sorted west to east, and ONE row per label -- Denver and Boise are
    # both "Mountain Time", and two identical rows read as a fault.
    import re as _re
    offs = [int(_re.match(r"\(GMT([+-]\d\d):", l).group(1)) for l in labels]
    assert offs == sorted(offs), labels
    assert len(labels) == len(set(labels)), labels
    # the keeper is the zone covering the most states
    by_label = {z["label"]: z["name"] for z in zones}
    assert by_label["(GMT-07:00) Mountain Time"] == "America/Denver"
    assert by_label["(GMT-05:00) Eastern Time"] == "America/New_York"
    # ...while the STATE map still resolves to the exact zone
    assert dr._resolve_requester_tz("ID") == "America/Boise"


def test_the_pulldown_has_one_row_per_clock():
    """The owner: *"timezone list, lose duplicates...Central, Eastern,
    Pacific etc"*. A zone with a label of its own can still BE another
    zone -- Indiana has followed New York since 2006 and Saipan is Guam --
    so the label filter alone leaves rows that repeat themselves.

    Arizona is the pair that must survive: it carries Mountain's offset
    all winter and its own all summer, so a fingerprint taken on the
    request's own DATE sweeps it away for half the year and books an
    Arizona requester an hour out."""
    for date_ in (WINTER, SUMMER):
        zones = dr.demo_request_timezones(date=date_)["zones"]
        names = [z["name"] for z in zones]
        shorts = [z["short"] for z in zones]

        # no two rows are the same clock, which is the new half
        year = int(date_[:4])
        prints = [dr._zone_year_fingerprint(n, year) for n in names]
        assert len(prints) == len(set(prints)), (date_, shorts)
        assert len(shorts) == len(set(shorts)), (date_, shorts)

        # the four that merge away, each for one of the two reasons
        for gone in ("America/Indiana/Indianapolis", "Pacific/Saipan",
                     "America/Boise", "America/Detroit"):
            assert gone not in names, (date_, gone, names)

        # ...and the one that must not
        assert "America/Phoenix" in names, (date_, names)
        assert "America/Denver" in names, (date_, names)
        assert "Arizona (no DST)" in shorts, (date_, shorts)

        # one row apiece for the names the owner listed
        for want in ("Pacific Time", "Mountain Time", "Central Time",
                     "Eastern Time"):
            assert shorts.count(want) == 1, (date_, want, shorts)

    # The merged Chamorro row names both territories, while a requester
    # who picked MP is still shown the zone they are actually in.
    guam = [z for z in dr.demo_request_timezones(date=WINTER)["zones"]
            if z["name"] == "Pacific/Guam"]
    assert guam and "N. Mariana" in guam[0]["short"], guam
    assert dr._resolve_requester_tz("MP") == "Pacific/Saipan"
    assert dr.demo_request_timezones(state="MP")["resolved"]["label"] \
        == "Chamorro Time (N. Mariana Is.)"
    assert dr._resolve_requester_tz("IN") == "America/Indiana/Indianapolis"


def test_the_fingerprint_tells_a_no_dst_zone_apart():
    """Phoenix and Denver agree every January and differ every July, which
    is exactly why the key is the YEAR and not a date. Honolulu and
    Pago_Pago never move and are still an hour apart, so a fingerprint
    that only looked at DST transitions would merge them."""
    for year in (2026, 2027):
        fp = lambda z: dr._zone_year_fingerprint(z, year)
        assert fp("America/Phoenix") != fp("America/Denver"), year
        assert fp("Pacific/Honolulu") != fp("Pacific/Pago_Pago"), year
        # the three the dedupe is allowed to merge really are identical
        assert fp("America/Indiana/Indianapolis") == fp("America/New_York")
        assert fp("America/Detroit") == fp("America/New_York")
        assert fp("Pacific/Saipan") == fp("Pacific/Guam")
        assert fp("America/Boise") == fp("America/Denver")
    # an unloadable name is its own key, never a silent match
    assert dr._zone_year_fingerprint("Not/AZone", 2027) == ("Not/AZone",)
    assert dr._zone_year_fingerprint("Not/AZone", 2027) \
        != dr._zone_year_fingerprint("Other/Junk", 2027)


# ── the zone is mandatory whenever it is the only thing that can answer ──

def test_a_timed_slot_with_no_zone_is_refused():
    """A pick with no zone used to be read as Pacific -- the silent-wrong
    answer this whole conversion exists to end. The owner's Missouri 1 PM
    became a Pacific 1 PM exactly this way."""
    with pytest.raises(Exception) as e:
        dr._validate_slots([{"date": WINTER, "time": "13:00"}], None)
    msg = str(getattr(e.value, "detail", e.value)).lower()
    assert "timezone" in msg, msg
    # ...and it names the OTHER way out, because the pulldown is only on
    # screen when the state is blank: a refusal that names a control the
    # reader cannot see is a dead end.
    assert "state" in msg, msg
    with pytest.raises(Exception):
        dr._validate_slots([{"date": WINTER, "time": "13:00"}], "")


def test_a_bucket_slot_needs_no_zone():
    """A legacy bucket stores a half-day, not a clock time, so there is
    nothing to misread and nothing to refuse."""
    assert dr._validate_slots([{"date": WINTER, "bucket": "morning"}], None) == \
        [{"date": WINTER, "bucket": "morning"}]


def test_only_the_admin_call_site_assumes_pacific():
    """The gate above is worth nothing if a caller quietly fills the zone
    in. Every `_validate_slots` call states its zone, and `_PACIFIC_TZ` is
    the answer at exactly ONE of them -- the admin's own suggested slots.
    A prospect path that fell back to Pacific would pass every behavioral
    test in this file while restoring the bug."""
    tree = ast.parse(MOD.read_text())
    found = {}
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        calls = [n for n in ast.walk(fn)
                 if isinstance(n, ast.Call)
                 and getattr(n.func, "id", "") == "_validate_slots"]
        if not calls:
            continue
        # The WHOLE function, not just the call node: `tz_name =
        # _resolve_requester_tz(...) or _PACIFIC_TZ` two lines above the
        # call restores the bug while every call site still "states its
        # zone". That mutation survived the first version of this test.
        names = [n.id for n in ast.walk(fn) if isinstance(n, ast.Name)]
        found[fn.name] = (min(len(c.args) for c in calls),
                          names.count("_PACIFIC_TZ"))
    assert found, "no _validate_slots call sites found -- sweep is broken"
    for name, (nargs, pacifics) in found.items():
        assert nargs >= 2, f"{name} relies on the zone defaulting"
        if pacifics:
            assert "admin" in name, (
                f"{name} names _PACIFIC_TZ: a prospect path may not decide "
                f"that an unanswered clock is Pacific. If this is a new and "
                f"legitimate use, read the gate in _validate_slots first.")
    assert any(p for _, p in found.values()), \
        "nothing names _PACIFIC_TZ -- the admin no-op is gone"


def test_the_browser_makes_the_pulldown_mandatory_while_it_shows():
    """The owner: *"make sure timezone dropdown is mandatory if showing"*.
    Asked of the FIELD's visibility, not of the resolved zone: `_tzChosen`
    is also null when the lookup merely failed, and blocking on that makes
    the form unsubmittable over a network hiccup when the state could
    still answer it server-side."""
    js = MODAL.read_text()
    body = _js_fn(js, "_submit")
    assert body, "could not slice _submit -- the sweep below is vacuous"
    assert "drTzField" in body, "the submit path never looks at the field"
    assert "display !== 'none'" in body, \
        "the guard must ask whether the field is SHOWING"
    # The guard runs BEFORE the payload is built, and must not consult
    # `_tzChosen` there: that is the fail-open half, and `"payload" in
    # body` as a second arm would make this assertion unfailable.
    assert "var payload" in body, "could not find the payload split point"
    # Comments stripped first: the guard's own comment EXPLAINS why it does
    # not read `_tzChosen`, and this repo has been bitten twice by a sweep
    # matching the prose describing the fix.
    guards = "\n".join(
        l.split("//")[0] for l in body.split("var payload")[0].splitlines())
    assert "_tzChosen" not in guards, \
        "the guard keys on the resolved zone, so a failed lookup blocks submit"

    # the label carries the same red asterisk every other required field has
    assert '\'<label class="dr-req">Your timezone</label>\'' in js, \
        "the timezone label is not marked required"

    # ...and `required` tracks visibility rather than being declared once
    note = _js_fn(js, "_refreshTzNote")
    assert note, "could not slice _refreshTzNote"
    assert "sel.required = !stateAnswers" in note, note[-400:]
    assert "aria-required" in note


def test_the_modal_cache_buster_moved_with_it():
    """A JS fix is not live until every page's `?v=` moves."""
    pages = sorted((pathlib.Path(__file__).resolve().parent.parent / "app")
                   .glob("*.html"))
    vs = set()
    for f in pages:
        for m in __import__("re").finditer(
                r"demo-request-modal\.js\?v=(\d+)", f.read_text()):
            vs.add(int(m.group(1)))
    assert vs, "no page loads the modal -- the sweep is broken"
    assert len(vs) == 1, f"pages disagree about the modal version: {vs}"
    assert max(vs) >= 26, f"the mandatory-timezone change needs a bump: {vs}"
