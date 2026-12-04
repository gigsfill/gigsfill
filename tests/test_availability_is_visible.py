"""An answer the artist can see they gave, and the venue can see they got.

2026-11-21, the owner, on a published date at a `venue_books` venue:

    *"artist clicks 'I'm Available This Date', and nothing happens.
    Clicked it twice, something happened, then the modal just sits
    there. after artist clicks this, the gig bubble should change colors
    for the artist so they know they responded, and the Gig Details
    modal should show a banner 'You responded you can play' or
    whatever...and, the I'm Available button is greyed out. right?"*

The POST had worked perfectly, every time. **Three separate READS filtered
the row back out**, and the fourth read it that should not have:

  1. `modal-data`'s `wl_row` -- `source IS NULL OR source = 'cancellation'`
     -- so `waitlist_status.on_waitlist` was False forever and the footer
     button never flipped. The modal re-opened identical; the flicker is
     the "something happened" on the second click.
  2. `GET /api/artists/{id}/availability` did not exist, so
     `window._myAvailabilityGigIds` had no source and the bubble could not
     change colour.
  3. `GET /api/artists/{id}/waitlist` is the CANCELLATION queue and
     excludes availability on purpose -- correct, and the reason (2) needs
     its own endpoint rather than a loosened filter.
  4. `advance_waitlist_offer`'s two candidate queries had NO source filter
     at all, so an act that said "I can play" was the top candidate for a
     24-hour book-it-yourself offer at a venue whose entire mode is that
     artists cannot book.

This is the bug class `tests/test_no_silent_no_ops.py` sweeps for, in its
purest form: the write lands, the read drops it, and every layer looks
correct on its own. `test_booking_mode.py`'s grep-based invariant could not
catch (4) -- it hunts filters that wrongly INCLUDE availability, and a
missing filter has nothing to match. So the tests here are behavioral.
"""
import datetime as _dt
import pathlib
import re
import types

import pytest
from sqlalchemy import text

from backend.services import booking_mode as bm

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _user(uid):
    return types.SimpleNamespace(id=uid)


@pytest.fixture(scope="module")
def real_schema_venue():
    """A venue in a database built by production's own `setup_database()`.

    Same shape as `test_booking_mode.py`'s: the hand-maintained fixture
    schema in `conftest.py` does not carry `booking_mode`,
    `gig_waitlist.picked_at` or `finalized_at`, and this phase is about
    exactly those columns. Module-scoped because the subprocess build is
    the slow part; `declared` truncates what it uses on every test.
    """
    import os
    import subprocess
    import sys
    import tempfile

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    tmp = tempfile.mkdtemp(prefix="gigsfill-avail-")
    path = os.path.join(tmp, "avail.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); "
         "os.environ['GIGSFILL_DB_PATH'] = %r; "
         "from backend.db import setup_database; setup_database()"
         % (str(ROOT), path)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    engine = create_engine("sqlite:///" + path)
    db = sessionmaker(bind=engine)()
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password)
        VALUES (8400, 'Mode', 'Owner', 'mode@av.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state)
        VALUES (8401, 8400, 'Mode Room', 'Nashville', 'TN')"""))
    db.commit()
    yield db
    db.close()
    engine.dispose()


@pytest.fixture
def declared(real_schema_venue):
    """One `venue_books` venue, one multi-slot published date, one act that
    has marked itself available -- plus a second act that has NOT, so every
    assertion below can fail in the direction of over-reporting too.

    The date is +12 days so no timezone offset can move it across today;
    CLAUDE.md records three tests that passed at noon and failed after 5pm
    Pacific for exactly that reason.
    """
    db = real_schema_venue
    for t in ("gig_waitlist", "gig_slots", "gigs"):
        db.execute(text(f"DELETE FROM {t} WHERE 1=1"))
    # Module scope: undo what any earlier test in this file did to the
    # shared rows, or the mode flips and the second venue leak between
    # them -- which is how a test file passes alone and fails in a suite.
    db.execute(text("DELETE FROM venues WHERE id = 8402"))
    db.execute(text("UPDATE venues SET booking_mode='venue_books' "
                    "WHERE id=8401"))
    db.execute(text("DELETE FROM artists WHERE id BETWEEN 8420 AND 8429"))
    db.execute(text("UPDATE venues SET booking_mode='venue_books' "
                    "WHERE id=8401"))

    when = (_dt.date.today() + _dt.timedelta(days=12)).isoformat()
    for aid, name in ((8420, "Answered Act"), (8421, "Silent Act")):
        db.execute(text("""
            INSERT INTO artists (id, user_id, name, city, state, artist_type,
                                 band_formats, styles, repertoire)
            VALUES (:i, 8400, :n, 'Nashville', 'TN', 'Live Band',
                    'Trio,Full Band', 'Rock,Pop', 'Covers')"""),
            {"i": aid, "n": name})
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (9020, 8401, :d, '19:00', '23:00', 200, 'open', 1,
                'Live Band', 0)"""), {"d": when})
    for sid, sn, st, et in ((90201, 1, '19:00', '21:00'),
                            (90202, 2, '21:00', '23:00')):
        db.execute(text("""
            INSERT INTO gig_slots (id, gig_id, slot_number, start_time,
                                   end_time, pay, status, artist_type)
            VALUES (:s, 9020, :n, :st, :et, 200, 'open', 'Live Band')"""),
            {"s": sid, "n": sn, "st": st, "et": et})
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source)
        VALUES (9020, 8420, 'availability')"""))
    db.commit()
    db.gig_date = when
    return db


# ── 1. the artist's own modal ─────────────────────────────────────────

def _modal(db, viewer_type, viewer_id):
    """`modal-data` needs a real Request for its query params."""
    from starlette.requests import Request

    from backend.routes.gig_modal import get_gig_modal_data
    q = f"viewer_type={viewer_type}&viewer_id={viewer_id}".encode()
    req = Request({"type": "http", "method": "GET", "path": "/x",
                   "headers": [], "query_string": q})
    return get_gig_modal_data(9020, req, user=_user(8400), db=db)


def test_the_artist_who_answered_is_told_they_answered(declared):
    """What the greyed button and the banner both read.

    Before today this came back `{"declared": False}` for the one act that
    HAD answered, because the only thing the modal asked was the
    cancellation-queue question.
    """
    data = _modal(declared, "artist", 8420)
    av = data["availability_status"]
    assert av["declared"] is True, (
        "the act that marked itself available is told it did not -- the "
        "footer button stays live and the banner never renders")
    assert av["picked"] is False, "nothing has been picked yet"
    assert av["declared_at"], "the answer has no timestamp"


def test_the_artist_who_did_not_answer_is_not_told_they_did(declared):
    """The other direction, which matters more: a false `declared` greys
    out the one button the act needs and tells them they have answered a
    venue they have not."""
    data = _modal(declared, "artist", 8421)
    assert data["availability_status"]["declared"] is False


def test_availability_is_not_folded_into_the_waitlist_status(declared):
    """Kept apart deliberately.

    `waitlist_status.on_waitlist` drives "You're on the waitlist and will
    be notified if they decline", a position out of a total, and a Leave
    Waitlist button -- none of which is true of an act that simply said it
    can play. Merging them would have been the one-line fix and would have
    put three false sentences on the screen.
    """
    data = _modal(declared, "artist", 8420)
    assert data["availability_status"]["declared"] is True
    assert data["waitlist_status"]["on_waitlist"] is False
    assert data["waitlist_status"]["has_offer"] is False


# ── 2. the bubble's colour ────────────────────────────────────────────

def test_the_artist_feed_carries_the_date_so_the_bubble_can_change(declared):
    from backend.routes.waitlist import get_artist_availability
    out = get_artist_availability(8420, user=_user(8400), db=declared)
    assert out["gig_ids"] == [9020], (
        "window._myAvailabilityGigIds has no source again, so the calendar "
        "cannot show the act that it answered")
    item = out["items"][0]
    assert item["venue_id"] == 8401
    assert item["picked"] is False
    assert item["date"] == declared.gig_date


def test_the_feed_is_empty_for_the_act_that_said_nothing(declared):
    from backend.routes.waitlist import get_artist_availability
    assert get_artist_availability(
        8421, user=_user(8400), db=declared)["gig_ids"] == []


def test_the_feed_excludes_a_cancellation_row(declared):
    """The two lists stay separate in both directions: an availability feed
    that showed cancellation rows would paint the availability colour on a
    gig the act is merely waiting on."""
    declared.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source)
        VALUES (9020, 8421, 'cancellation')"""))
    declared.commit()
    from backend.routes.waitlist import get_artist_availability
    assert get_artist_availability(
        8421, user=_user(8400), db=declared)["gig_ids"] == []


def test_the_feed_binds_the_date_instead_of_asking_sql_for_it(declared):
    """CLAUDE.md's three clocks. `date('now')` is UTC and is hours ahead of
    every US venue, so a gig dated *tonight local* drops out of an
    under-inclusive filter from about 4pm Pacific -- and an act would watch
    its own answer vanish from tonight's bubble every evening."""
    from tests.test_booking_mode import _code_only
    src = (ROOT / "backend" / "routes" / "waitlist.py").read_text()
    i = src.index("def get_artist_availability")
    raw = src[i:src.index("\n@router", i)]
    # Through the shared Python comment/string stripper, because the first
    # run of this test failed on the COMMENT inside that function
    # explaining why `date('now')` is wrong. Ninth time a check in this
    # repo has matched its own prose; `tests/test_pay_tbd.py:_js_code_lines`
    # and `tests/test_booking_mode.py:_code_only` exist for exactly this.
    body = _code_only(raw)
    assert "date('now'" not in body and 'date("now"' not in body, (
        "the availability feed asks SQL for today again")
    assert ":today" in raw


# ── 3. the auto-offer sender must not touch the row ───────────────────

def test_an_act_that_is_merely_available_is_never_sent_an_offer(declared,
                                                                monkeypatch):
    """The one with teeth, and it was live until today.

    Two acts mark themselves available; one changes its mind. `leave_waitlist`
    calls `advance_waitlist_offer` on every mode, whose candidate query had
    no `source` filter -- so the OTHER act would have been emailed "You're
    next on the waitlist" with a 24-hour book-it-yourself link, at a venue
    whose whole mode is that artists cannot book. `offer_sent = 1` would
    also have been written onto the availability row, so the venue's own
    board would then show an offer in flight that nobody could accept.
    """
    import backend.routes.waitlist as W
    sent, exhausted = [], []
    monkeypatch.setattr(W, "_send_sequential_offer",
                        lambda *a, **k: sent.append(1))
    monkeypatch.setattr(W, "_send_waitlist_exhausted_email",
                        lambda *a, **k: exhausted.append(1))

    declared.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source)
        VALUES (9020, 8421, 'availability')"""))
    declared.commit()

    W.advance_waitlist_offer(declared, 9020)

    assert not sent, (
        "an availability row was handed to the auto-offer sender; the act "
        "would be told to book a gig it cannot book")
    # And not the other failure either. Filtering only the candidate
    # queries would have turned a wrong offer into a wrong "Gig Unfilled"
    # email plus a cancellation blast -- the shape of the ~196-email loop
    # in `services/booking_mode`'s docstring.
    assert not exhausted, (
        "the rotation declared itself exhausted at a venue that has no "
        "rotation, which mails the venue and fires the blast")

    row = declared.execute(text(
        "SELECT offer_sent, offer_declined, source FROM gig_waitlist "
        "WHERE gig_id=9020 AND artist_id=8421")).mappings().first()
    assert not row["offer_sent"], "the availability row was marked offered"
    assert row["source"] == "availability"


def test_the_rotation_still_runs_at_an_ordinary_venue(declared, monkeypatch):
    """The gate must be about the MODE, not about availability existing.
    Without this the test above passes just as well with the rotation
    disabled platform-wide."""
    import backend.routes.waitlist as W
    sent = []
    monkeypatch.setattr(W, "_send_sequential_offer",
                        lambda *a, **k: sent.append(1))
    declared.execute(text(
        "UPDATE venues SET booking_mode='artist_books' WHERE id=8401"))
    declared.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source)
        VALUES (9020, 8421, 'cancellation')"""))
    declared.commit()
    W.advance_waitlist_offer(declared, 9020)
    assert sent, "the cancellation queue stopped advancing at normal venues"


# ── 4. the venue's own roster for the night ───────────────────────────

def test_the_venue_sees_who_responded_for_that_one_date(declared):
    """2026-11-21, the owner: *"i suppose clicking the gig bubble should
    also show the current results of the gig, like our waitlist view, so
    user can get an idea of who has responded and is available."*"""
    from backend.routes.venue_lineup import get_gig_roster
    out = get_gig_roster(8401, 9020, user=_user(8400), db=declared)
    assert out["venue_books"] is True
    assert out["responded"] == 1 and out["picked"] == 0
    r = out["roster"][0]
    assert r["artist_id"] == 8420
    assert r["picked"] is False
    # Both open slots match a Live Band, so the venue must choose which --
    # `pick` refuses to choose for them, so a Pick button with no slot
    # list is one that can only fail.
    assert len(r["matching_slots"]) == 2, r["matching_slots"]


def test_the_roster_is_the_venues_alone(declared):
    """An act that could read the roster would know it had been passed
    over before the venue had finished choosing -- and Phase 1's rule is
    that nothing reaches an act until Finalize."""
    assert _modal(declared, "artist", 8420)["availability_roster"] == []
    assert _modal(declared, "venue", 8401)["availability_roster"]


def test_a_pick_shows_on_the_roster_and_still_sends_nothing(declared):
    from backend.services import venue_lineup as vl

    from backend.routes.venue_lineup import get_gig_roster
    vl.pick(declared, 8401, 9020, 8420, slot_id=90201)
    declared.commit()
    out = get_gig_roster(8401, 9020, user=_user(8400), db=declared)
    assert out["picked"] == 1
    r = out["roster"][0]
    assert r["picked"] is True and r["picked_slot_number"] == 1
    # Still an availability row, still not an offer: the middle state is
    # the whole point of Phase 3.
    row = declared.execute(text(
        "SELECT source, offer_sent, finalized_at FROM gig_waitlist "
        "WHERE gig_id=9020 AND artist_id=8420")).mappings().first()
    assert row["source"] == "availability"
    assert not row["offer_sent"] and not row["finalized_at"]


def test_an_ordinary_venue_gets_no_roster_panel(declared):
    """`artist_books` has no availability rows, so an empty roster there is
    "this venue does not collect availability", not "nobody answered".
    The mode travels with the answer so the client can tell them apart --
    otherwise a venue where artists book themselves reads a sentence about
    a feature it does not have."""
    declared.execute(text(
        "UPDATE venues SET booking_mode='artist_books' WHERE id=8401"))
    declared.commit()
    from backend.routes.venue_lineup import get_gig_roster
    out = get_gig_roster(8401, 9020, user=_user(8400), db=declared)
    assert out["venue_books"] is False


def test_the_roster_refuses_another_venues_gig(declared):
    from fastapi import HTTPException

    from backend.routes.venue_lineup import get_gig_roster
    declared.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state)
        VALUES (8402, 8400, 'Other Room', 'Nashville', 'TN')"""))
    declared.commit()
    with pytest.raises(HTTPException) as e:
        get_gig_roster(8402, 9020, user=_user(8400), db=declared)
    assert e.value.status_code == 403


# ── 5. the shapes, so the next edit cannot undo it quietly ────────────

def test_the_button_does_not_read_the_cancellation_queue_alone():
    """The exact defect, pinned where it lived.

    `_availabilityBtn` asked `waitlist_status.on_waitlist`, which cannot
    ever be true for an availability row. `on_waitlist` is still consulted
    as a fallback for a stale cached payload, so the assertion is that
    `availability_status` is consulted AS WELL -- not that the old name is
    gone.
    """
    from tests.test_pay_tbd import _js_code_lines
    src = _js_code_lines(
        (ROOT / "app" / "static" / "js" / "gig-modal.js").read_text())
    i = src.index("function _availabilityBtn")
    body = src[i:src.index("\nfunction ", i + 10)]
    assert "availability_status" in body, (
        "the I'm Available button is back to reading only the "
        "cancellation queue, which never contains an availability row")


def test_the_artist_calendar_loads_the_availability_set():
    """The bubble colour needs three things present together: the loader,
    a call to it on page load, and a class the renderer can paint. Any one
    missing is a silent no-op of the kind swept on 2026-11-21."""
    from tests.test_pay_tbd import _js_code_lines
    js = _js_code_lines(
        (ROOT / "app" / "static" / "js" / "artist.book-gigs.js").read_text())
    assert "window.loadArtistAvailability" in js
    assert re.search(r"await\s+loadArtistAvailability\(\)", js), (
        "the loader is defined and never called, so the set stays empty")
    assert '"available-mine"' in js or "'available-mine'" in js

    page = (ROOT / "app" / "artist-book-gigs.html").read_text()
    assert "available-mine" in page, (
        "the class is set by the JS and styled by nothing -- the same shape "
        "as `.page-locked`, which locked a page with no CSS for two days")


def test_the_availability_colour_does_not_blink():
    """A blink on this calendar means "something is waiting on YOU" -- a
    contract to upload, an offer to answer. Availability is the opposite:
    the act has done its part and the venue has the next move."""
    from tests.test_pay_tbd import _js_code_lines
    js = _js_code_lines(
        (ROOT / "app" / "static" / "js" / "artist.book-gigs.js").read_text())
    i = js.index("gigClass === 'available-mine'")
    block = js[i:i + 420]
    assert "animation" not in block, block[:200]


# ── 6. the same night, from both directions ───────────────────────────
#
# 2026-11-21, the owner: *"then we get into an artist that is preferred for
# both types of venues. If they marked themselves available for Venue A's
# gig, should they be able to book a gig at another venue that night. Yes
# they should, but should be alerted when booking that they already marked
# available for another gig, then the popup can allow them to unmark them as
# available. Or vice versa..."*
#
# Both directions are ALERTS, never blocks: an act can genuinely play 7-9 in
# one room and 10-12 in another, and a hard rule would be wrong for every DJ
# on the platform. The real time collision is still refused by
# `_check_artist_time_conflict` inside the booking endpoints.

@pytest.fixture
def two_rooms(declared):
    """A second venue with its own gig on the SAME night, which this act has
    booked. `declared` already has it marked available at the first."""
    db = declared
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state)
        VALUES (8402, 8400, 'Other Room', 'Nashville', 'TN')"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (9021, 8402, :d, '21:30', '23:30', 300, 'open', 1,
                'Live Band', 0)"""), {"d": db.gig_date})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, artist_id)
        VALUES (90211, 9021, 1, '21:30', '23:30', 300, 'booked',
                'Live Band', 8420)"""))
    db.commit()
    return db


def _conflicts(db, aid, day, exclude=None):
    from backend.routes.waitlist import get_artist_date_conflicts
    return get_artist_date_conflicts(aid, date=day, exclude_gig_id=exclude,
                                     user=_user(8400), db=db)


def test_the_act_is_told_what_it_already_has_that_night(two_rooms):
    out = _conflicts(two_rooms, 8420, two_rooms.gig_date, exclude=9021)
    assert [r["gig_id"] for r in out["available"]] == [9020]
    assert out["available"][0]["venue_name"] == "Mode Room"
    out2 = _conflicts(two_rooms, 8420, two_rooms.gig_date, exclude=9020)
    assert [r["gig_id"] for r in out2["booked"]] == [9021]
    assert out2["booked"][0]["venue_name"] == "Other Room"


def test_a_multi_slot_booking_is_found_as_well_as_a_single_slot_one(two_rooms):
    """CLAUDE.md: single-slot gigs carry the artist on `gigs.artist_id`,
    multi-slot ones on a `gig_slots` row. A conflict query that reads one
    shape silently misses half the platform -- and 9021 above is the slot
    shape, so without the UNION-ish LEFT JOIN this test is the only thing
    standing between the act and a silent double booking."""
    two_rooms.execute(text("""
        INSERT INTO gigs (id, venue_id, artist_id, date, start_time, end_time,
                          pay, status, is_multi_slot, is_draft)
        VALUES (9022, 8402, 8420, :d, '17:00', '18:30', 100, 'booked', 0, 0)"""),
        {"d": two_rooms.gig_date})
    two_rooms.commit()
    out = _conflicts(two_rooms, 8420, two_rooms.gig_date, exclude=9020)
    assert sorted(r["gig_id"] for r in out["booked"]) == [9021, 9022]


def test_a_cancelled_night_is_not_a_conflict(two_rooms):
    two_rooms.execute(text("UPDATE gigs SET status='cancelled' WHERE id=9021"))
    two_rooms.commit()
    assert _conflicts(two_rooms, 8420, two_rooms.gig_date,
                      exclude=9020)["booked"] == []


def test_the_excluded_gig_is_never_its_own_conflict(two_rooms):
    """The gig being acted on must not warn about itself -- the act would be
    told it is already available for the date it is marking."""
    out = _conflicts(two_rooms, 8420, two_rooms.gig_date, exclude=9020)
    assert all(r["gig_id"] != 9020 for r in out["available"])


def test_the_other_act_has_no_conflicts(two_rooms):
    out = _conflicts(two_rooms, 8421, two_rooms.gig_date)
    assert out["booked"] == [] and out["available"] == []


def test_the_booking_precheck_carries_the_availability(two_rooms):
    """The alert the owner asked for when BOOKING. Read off the precheck,
    which is the single gateway in front of the direct book and all three
    contract flows -- adding it anywhere else would cover one of the four."""
    from starlette.requests import Request

    from backend.routes.gigs import booking_precheck
    # 9021 is at an `artist_books` venue by default, which is the shape that
    # has a Book button at all.
    out = booking_precheck(9021, artist_id=8420, slot_id=90211,
                           user=_user(8400), db=two_rooms)
    assert "availability_elsewhere" in out, (
        "the precheck no longer reports availability elsewhere, so the "
        "booking flow has nothing to alert on")
    assert [r["gig_id"] for r in out["availability_elsewhere"]] == [9020]


def test_neither_direction_blocks():
    """Pinned as a rule, because the tempting fix is a hard refusal.

    An act can play 7-9 at one room and 10-12 at another; the owner's own
    words were *"Yes they should"* be able to. So the conflict appears in
    the precheck payload and in a modal, and nowhere in a gate: no 409, no
    `raise`, in either path.
    """
    from tests.test_booking_mode import _code_only
    src = (ROOT / "backend" / "routes" / "waitlist.py").read_text()
    i = src.index("def get_artist_date_conflicts")
    body = _code_only(src[i:src.index("\n@router", i)])
    assert "409" not in body, "the date-conflict report started refusing things"


def test_the_available_popup_offers_no_unbook_button():
    """The owner thought aloud about offering to unbook and landed on
    *"or better to leave it booked"*. Cancelling a confirmed booking has a
    contract and possibly a charge behind it and belongs on the booking,
    where the cancellation rules are stated -- not as a side effect of a
    different button."""
    from tests.test_pay_tbd import _js_code_lines
    js = _js_code_lines(
        (ROOT / "app" / "static" / "js" / "gig-modal.js").read_text())
    i = js.index("window._gmMarkAvailable")
    body = js[i:js.index("\nfunction _closeBtn", i)]
    assert "cancel-gig" not in body and "/cancel" not in body, (
        "the availability popup can now cancel a booking")
    assert "I'm Available Anyway" in body


def test_the_booking_popup_reverses_the_answer():
    """The other direction DOES offer a way out, and since 2026-12-04 it
    REVERSES the answer rather than deleting it.

    The owner, having watched a withdrawal leave the night blank: *"it
    deletes my prior response so it's blank when we really wanted to say
    that I'm not available now ... instead of having to go blank, just
    have it reverse my selection. I'm not available now because I booked a
    gig at another venue."*

    The three states are available / said nothing / can't play, and the
    middle one means *"this act has not looked at the date"* -- so
    deleting the availability row did not return the night to neutral, it
    told the venue something false, with the act simply gone off its
    picking list and no explanation. This is what `awaiting_reply` lists
    `said_no` for.

    So the door is `POST /unavailable`, not `DELETE /waitlist`:
    `mark_unavailable` withdraws the availability FIRST through
    `withdraw_availability` -- which notifies the venue when the act had
    been PICKED, the case where this costs it its line-up -- and only then
    records the decline. A local DELETE plus a second call would leave the
    act declined AND available for the moment between.

    BRACE-MATCHED, not a fixed window. The old version read 3600
    characters from the anchor, which CLAUDE.md names as the recurring
    test-matcher bug: the block grew past it the moment the dialog learned
    to split clashing dates from free ones, and the assertions then looked
    at the wrong half of the function.
    """
    from tests.test_pay_tbd import _js_code_lines
    js = _js_code_lines(
        (ROOT / "app" / "static" / "js" / "artist.book-gigs.js").read_text())
    i = js.index("data.availability_elsewhere")
    depth, end = 0, None
    for j in range(js.index("{", i), len(js)):
        if js[j] == "{":
            depth += 1
        elif js[j] == "}":
            depth -= 1
            if depth == 0:
                end = j + 1
                break
    assert end, "unbalanced availability_elsewhere block"
    body = js[i:end]

    assert "Book & Can\u2019t Play" in body or "Can\u2019t Play" in body, (
        "the third button no longer offers the answer -- it is named for "
        "the gesture the gig modal and the bulk list already call "
        "'Can't Play', so one gesture has one name on all three surfaces")
    assert "Book & Keep It" in body, (
        "there is no way to book and keep an answer that does not clash")
    assert "/unavailable?artist_id=" in body, (
        "the button still DELETES the availability row, which returns the "
        "night to 'said nothing' -- the venue is told this act never "
        "looked at the date")
    assert "/waitlist?artist_id=" not in body, (
        "the old delete-only door is back; it cannot record the answer")
    assert "return false" in body, (
        "a failed write must cancel the booking, not proceed as though "
        "the act is on one hook when it is on two")


def test_keep_it_is_not_offered_for_a_date_that_clashes():
    """*"yes first option"* -- 2026-12-04, asked whether to drop the
    button or let the choice win.

    The dialog lists other venues by DATE, with no overlap test, because
    an act can genuinely play two rooms in a day. For a date whose times
    really do overlap, "Book & Keep It" was a button
    `release_other_venues` undid a second later -- a control that lies
    about its own effect. So the server flags each row with `clashes`,
    asked through `availability_release`'s OWN predicate rather than a
    second copy of the overlap arithmetic, and the button is drawn only
    when something is actually keepable.
    """
    from tests.test_pay_tbd import _js_code_lines
    js = _js_code_lines(
        (ROOT / "app" / "static" / "js" / "artist.book-gigs.js").read_text())
    assert "r.clashes === true" in js, (
        "the dialog does not read the clash flag, so it cannot tell a "
        "date the act could still play from one it cannot")
    assert "_free.length" in js, (
        "Keep It is not gated on there being anything keepable")

    gigs = (ROOT / "backend" / "routes" / "gigs.py").read_text()
    assert "availability_release" in gigs and "night_is_blocked" in gigs, (
        "the precheck works the overlap out itself instead of asking the "
        "module that acts on it -- two copies of this rule is how the "
        "screen and the sweep came to disagree in the first place")
