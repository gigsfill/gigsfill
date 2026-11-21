"""A pick the venue made is visible to the venue that made it.

2026-11-21, the owner: *"venue calendar, when user picks artist, the gig
bubble should change color and show the artist name instead of Open"*.

Phase 1's rule is that nothing reaches the ARTIST until Finalize, and that
stands. What it was never meant to mean is that the pick is invisible to the
venue: the only surface showing one was the gig's own modal, so a venue
scanning the month saw a calendar of OPEN nights it had already decided.

`list_venue_gigs` now carries the picked act on each slot. The bubble's own
state machine is in `tests/js/venue_picked_bubble_dom.js`; what is checked
here is the payload it reads, and above all the rows that must NOT appear in
it -- a finalized pick is a booking and the slot's own status paints that,
and a pick belonging to another venue's gig must never leak in.
"""
import types

import pytest
from sqlalchemy import text

from backend.services import booking_mode as bm
from backend.services import venue_lineup as vl


def _user(uid):
    return types.SimpleNamespace(id=uid)


@pytest.fixture
def picked(db, seed_entities):
    """Venue 20 books its own line-up; a two-slot night; three acts available."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (7, 'Pat', 'Picked', 'pat@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles, repertoire)
        VALUES (12, 7, 'Test Artist New', 'Nashville', 'TN', 'Live Band',
                'Solo,Duo,Trio,Full Band', 'Country,Pop,Rock', 'Covers')"""))
    db.execute(text("UPDATE venues SET booking_mode = 'venue_books', "
                    "timezone = 'America/Chicago' WHERE id = 20"))
    db.execute(text("""
        UPDATE artists SET artist_type = 'Live Band',
                           band_formats = 'Full Band', styles = 'Rock'
         WHERE id = 10"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (980, 20, '2099-08-01', '19:00', '23:00', 300, 'open', 1,
                'Live Band', 0)"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (9801, 980, 1, '19:00', '21:00', 150, 'open', 'Live Band'),
               (9802, 980, 2, '21:00', '23:00', 150, 'open', 'Live Band')"""))
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position)
        VALUES (990, 980, 12, :src, 0),
               (991, 980, 10, :src, 0)"""), {"src": bm.SOURCE_AVAILABILITY})
    db.commit()
    return {"venue": 20, "gig": 980, "slot1": 9801, "slot2": 9802,
            "act": 12, "other": 10}


def _slots(db, venue_id, gig_id, as_user=2):
    from backend.routes.gigs import list_venue_gigs
    rows = list_venue_gigs(venue_id, user=_user(as_user), db=db)
    gig = next((g for g in rows if g["id"] == gig_id), None)
    assert gig is not None, "gig %s missing from the venue's calendar" % gig_id
    return {s["slot_id"]: s for s in (gig["slots"] or [])}


def test_nothing_picked_means_no_name_on_any_slot(db, picked):
    """The control. A payload that always carried a name would satisfy every
    assertion below while painting the whole calendar purple."""
    slots = _slots(db, picked["venue"], picked["gig"])
    assert len(slots) == 2, sorted(slots)
    for sid, s in slots.items():
        assert not s["picked_artist_name"], (sid, s["picked_artist_name"])
        assert not s["picked_artist_id"], (sid, s["picked_artist_id"])


def test_a_pick_puts_the_act_on_its_own_slot(db, picked):
    vl.pick(db, picked["venue"], picked["gig"], picked["act"],
            slot_id=picked["slot2"])
    db.commit()

    slots = _slots(db, picked["venue"], picked["gig"])
    assert slots[picked["slot2"]]["picked_artist_name"] == "Test Artist New"
    assert slots[picked["slot2"]]["picked_artist_id"] == picked["act"]
    # And ONLY that slot: the bubbles are per slot, and a name bleeding onto
    # the sibling would tell the venue it had filled a night it had not.
    assert not slots[picked["slot1"]]["picked_artist_name"], (
        "the pick leaked onto the other slot")


def test_unpicking_takes_the_name_back_off(db, picked):
    vl.pick(db, picked["venue"], picked["gig"], picked["act"],
            slot_id=picked["slot2"])
    db.commit()
    vl.unpick(db, picked["venue"], picked["gig"], picked["act"])
    db.commit()
    slots = _slots(db, picked["venue"], picked["gig"])
    assert not slots[picked["slot2"]]["picked_artist_name"], (
        "the bubble would still name an act the venue has un-picked")


def test_a_finalized_pick_is_not_reported_as_picked(db, picked):
    """By then it is a booking -- there is an offer out and the slot's own
    status is what should paint the bubble. Reporting it as a pick would
    paint the night violet ("pencilled in, nothing sent") when an offer is
    sitting in the act's inbox.
    """
    vl.pick(db, picked["venue"], picked["gig"], picked["act"],
            slot_id=picked["slot2"])
    db.commit()
    # `finalize` sets BOTH -- `finalized_at` and `source='hold'`. Asserted
    # one at a time, because together either filter alone would carry the
    # test and the other could be deleted unnoticed: removing
    # `finalized_at IS NULL` from the query left this green when it was
    # written as one step.
    db.execute(text("""UPDATE gig_waitlist SET finalized_at = '2099-01-01 00:00:00'
                        WHERE id = 990"""))
    db.commit()
    slots = _slots(db, picked["venue"], picked["gig"])
    assert not slots[picked["slot2"]]["picked_artist_name"], (
        "finalized_at alone no longer excludes the row")

    db.execute(text("""UPDATE gig_waitlist SET finalized_at = NULL,
                                               source = 'hold'
                        WHERE id = 990"""))
    db.commit()
    slots = _slots(db, picked["venue"], picked["gig"])
    assert not slots[picked["slot2"]]["picked_artist_name"], (
        "a 'hold' row is still being reported as a pencilled-in pick")


def test_a_withdrawn_act_is_not_reported_as_picked(db, picked):
    """`withdraw_availability` deletes the row. Nothing should survive it --
    the venue is told in-app, and the bubble must agree with that message."""
    vl.pick(db, picked["venue"], picked["gig"], picked["act"],
            slot_id=picked["slot2"])
    db.commit()
    db.execute(text("DELETE FROM gig_waitlist WHERE id = 990"))
    db.commit()
    slots = _slots(db, picked["venue"], picked["gig"])
    assert not slots[picked["slot2"]]["picked_artist_name"]


def test_a_deleted_artist_is_not_named(db, picked):
    """`deleted_at` is the tombstone this repo has been bitten by before --
    `flyers.py` kept its own access gate missing exactly this clause."""
    vl.pick(db, picked["venue"], picked["gig"], picked["act"],
            slot_id=picked["slot2"])
    db.commit()
    db.execute(text("UPDATE artists SET deleted_at = '2099-01-01' WHERE id = 12"))
    db.commit()
    slots = _slots(db, picked["venue"], picked["gig"])
    assert not slots[picked["slot2"]]["picked_artist_name"]


def test_two_picks_on_one_night_each_name_their_own_slot(db, picked):
    vl.pick(db, picked["venue"], picked["gig"], picked["act"],
            slot_id=picked["slot2"])
    vl.pick(db, picked["venue"], picked["gig"], picked["other"],
            slot_id=picked["slot1"])
    db.commit()
    slots = _slots(db, picked["venue"], picked["gig"])
    assert slots[picked["slot2"]]["picked_artist_name"] == "Test Artist New"
    assert slots[picked["slot1"]]["picked_artist_name"] == "Alice Band"


def test_another_venues_pick_never_appears(db, picked, seed_entities):
    """`picked_slot_id` is global, so the subquery is joined on the SLOT and
    the slot belongs to one gig. Pinned because the correlated subquery has
    no venue clause of its own and reads as if it might need one."""
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (981, 21, '2099-08-01', '19:00', '23:00', 300, 'open', 1,
                'Live Band', 0)"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (9811, 981, 1, '19:00', '23:00', 300, 'open', 'Live Band')"""))
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position,
                                  picked_at, picked_slot_id)
        VALUES (992, 981, 12, :src, 0, '2099-01-01 00:00:00', 9811)"""),
        {"src": bm.SOURCE_AVAILABILITY})
    db.commit()
    slots = _slots(db, picked["venue"], picked["gig"])
    for sid, s in slots.items():
        assert not s["picked_artist_name"], (
            "another venue's pick showed on slot %s" % sid)


# ── comma spacing, which the owner has now asked for twice ────────────────
# 2026-11-21: *"we did this before, remember to add a space after commas when
# listing lineup etc"*. `window.gfCsvText` (gig-lineup-text.js) was built the
# first time he asked, about genres -- and applied at ONE call site. These
# are the surfaces that print the stored string, which the multi-selects join
# with bare commas ("Solo,Duo,Trio,Full Band").

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS = os.path.join(ROOT, "app", "static", "js")

# (file, the function or region that renders the axes)
CSV_SURFACES = [
    ("gig-modal.js", "_availabilityRoster"),
    ("venue-lineup.js", "_axes"),
    ("admin-directory.js", "band_formats', 'Lineup'"),
]


# A field reaching an escaper with NOTHING between it and the closing paren
# is the defect: the stored string goes straight to the reader. The lookahead
# for a following `.` is what tells that apart from the several places that
# legitimately `.split(',')...join(', ')` or `.replace(/,/g, ', ')` on the way
# -- the first draft of this check flagged all six of those and no real ones.
_RAW_RENDER = re.compile(
    r"_?esc\(\s*[A-Za-z_$][\w$]*\.(band_formats|styles|repertoire)\b(?!\s*\.)")


@pytest.mark.parametrize("fname,anchor", CSV_SURFACES)
def test_the_axes_are_spaced_wherever_they_are_listed(fname, anchor):
    src = open(os.path.join(JS, fname), encoding="utf-8").read()
    at = src.find(anchor)
    assert at != -1, "%s no longer contains %r" % (fname, anchor)
    region = src[at:at + 3200]
    bad = ["%s: %s" % (fname, m.group(0)) for m in _RAW_RENDER.finditer(region)]
    assert not bad, (
        "these print the stored comma string straight into HTML: %s" % bad)
    # File-wide: two of the three reach the speller through a short local
    # wrapper declared well above the render (`_csv`, `_csvText`), which a
    # window around the anchor does not see.
    assert "gfCsvText" in src, (
        "%s renders the axes without going through window.gfCsvText" % fname)


def test_no_surface_anywhere_prints_the_axes_unspaced():
    """Repo-wide, because the owner has now asked for this twice and the
    first fix went in at a single call site.

    Note what this does NOT require: one speller. Four other files
    (`venue.create-gigs.js`, `artist.book-gigs.js`, `artist-profile-init.js`,
    `public-gigs.js`) hand-roll the spacing with their own split/join or
    replace. They are all CORRECT, so converting them would be churn with
    nothing visible behind it -- and two of their pages do not load
    `gig-lineup-text.js`. The rule enforced here is the one the reader cares
    about: nothing reaches them unspaced.
    """
    offenders = []
    for name in sorted(os.listdir(JS)):
        if not name.endswith(".js"):
            continue
        src = open(os.path.join(JS, name), encoding="utf-8").read()
        for m in _RAW_RENDER.finditer(src):
            offenders.append("%s:%d  %s"
                             % (name, src[:m.start()].count("\n") + 1, m.group(0)))
    assert not offenders, (
        "the multi-selects store these joined with bare commas, so this "
        "reads as \"Solo,Duo,Trio\":\n  " + "\n  ".join(offenders))


def test_this_check_can_still_see_the_defect_it_was_written_for():
    """Guarding the guard: the lookahead that removed six false positives
    must not have removed the true positive with them."""
    assert _RAW_RENDER.search("${_esc(r.band_formats)}"), "blind to the real shape"
    assert _RAW_RENDER.search("esc(r.styles || '-')"), "blind to a defaulted one"
    assert not _RAW_RENDER.search("esc(a.styles.split(',').join(', '))"), (
        "still flagging a correctly-spaced render")
    assert not _RAW_RENDER.search("esc(artist.band_formats.replace(/,/g, ', '))"), (
        "still flagging the replace() spelling")


def test_the_roster_routes_both_list_fields_through_the_speller():
    """The repo-wide regex cannot see this one: the roster's axes go into an
    ARRAY and are escaped later as one joined string, so there is no
    `esc(r.styles)` to match. Reverting it to the raw fields left the sweep
    green, which is exactly the shape of bug the sweep exists to catch.
    """
    src = open(os.path.join(JS, "gig-modal.js"), encoding="utf-8").read()
    at = src.index("function _availabilityRoster(")
    region = src[at:at + 6000]
    m = re.search(r"const bits = \[([^\]]*)\]", region)
    assert m, "the roster no longer builds its axes line"
    expr = m.group(1)
    for field in ("band_formats", "styles"):
        assert re.search(r"_csv\(\s*r\.%s\s*\)" % field, expr), (
            "%s is not spelled through _csv(): %s" % (field, expr.strip()))


def test_every_page_that_needs_the_speller_loads_it():
    app = os.path.join(ROOT, "app")
    needs = {"gig-modal.js", "venue-lineup.js", "admin-directory.js"}
    missing = []
    for page in sorted(os.listdir(app)):
        if not page.endswith(".html"):
            continue
        txt = open(os.path.join(app, page), encoding="utf-8").read()
        if not any(n in txt for n in needs):
            continue
        if "gig-lineup-text.js" not in txt:
            missing.append(page)
    assert not missing, (
        "these render the axes with no gfCsvText on the page, so the guard "
        "falls back and the commas go unspaced: %s" % missing)


def test_the_bubble_state_machine_under_node():
    """Drives tests/js/venue_picked_bubble_dom.js, which slices the real
    `slotPickState` out of venue.create-gigs.js.

    It covers the states that must BEAT a pick -- booked, draft, cancelled,
    started, pending contract, pending approval -- which is where this would
    go wrong in a way nobody notices until a venue reads a violet bubble on
    a night that is actually sold.
    """
    import subprocess
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "venue_picked_bubble_dom.js")],
        cwd=ROOT, capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout
