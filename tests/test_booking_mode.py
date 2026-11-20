"""Venue-controlled booking, Phase 1: the mode flag, the gate, availability.

2026-11-20, after a venue meeting: *"he is very hands on with filling
dates, so auto-booking is a no go for him ... all the artists simply
click all of the days they are available to play ... he can then go
through manually and choose which bands he wants to book for each
night."*

Two halves. Artists cannot book at such a venue (all three doors), and
`join_waitlist` INVERTS -- it normally refuses an open gig with *"you can
book it directly"*, which is the one thing you cannot do there.

The test worth reading first is
`test_an_availability_row_is_invisible_to_every_auto_sender`. The feature
rests on `source='availability'` being unknown to the ~50
`source = 'hold'` filters and the matching
`(source IS NULL OR source = 'cancellation')` ones -- that is what makes
*"they shouldn't receive any confirmation until Aztec says this schedule
is final"* true by construction rather than by each sender remembering a
flag. If that stops holding, this phase is silently broken.
"""
import pathlib
import re
import types

import pytest
from sqlalchemy import text

from backend.services import booking_mode as bm

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _user(uid):
    return types.SimpleNamespace(id=uid)


# ── the mode itself ───────────────────────────────────────────────────

@pytest.mark.parametrize("stored,expected", [
    (None, bm.ARTIST_BOOKS),
    ("", bm.ARTIST_BOOKS),
    ("artist_books", bm.ARTIST_BOOKS),
    ("venue_books", bm.VENUE_BOOKS),
    ("  VENUE_BOOKS  ", bm.VENUE_BOOKS),
    ("nonsense", bm.ARTIST_BOOKS),
    (0, bm.ARTIST_BOOKS),
])
def test_anything_unrecognized_reads_as_the_ordinary_mode(stored, expected):
    """The conservative direction, and it is not symmetric.

    Reading an unknown value as `venue_books` would switch a venue into a
    mode where its artists can no longer book -- which looks to everyone
    involved like the platform is broken, and the venue has no way to
    tell why. Reading it as `artist_books` keeps today's behavior.
    """
    assert bm.normalize(stored) == expected


def test_a_venue_with_no_mode_set_books_the_normal_way(db, seed_entities):
    """The migration-safety argument. The column defaults to
    `artist_books`, so every venue already in production keeps behaving
    exactly as it does now the moment this ships."""
    assert bm.mode_of(db, 20) == bm.ARTIST_BOOKS
    assert bm.venue_books(db, 20) is False


def test_the_gate_falls_open_on_a_lookup_failure():
    """Same choice `block_if_suspended` and `block_if_draft` make. One
    direct booking slipping through at a hand-booking venue is
    recoverable -- the venue can cancel it. Refusing every booking on the
    platform because a query failed is an outage."""
    class _Broken:
        def execute(self, *a, **k):
            raise RuntimeError("db down")

    assert bm.mode_of(_Broken(), 1) == bm.ARTIST_BOOKS
    assert bm.venue_books_for_gig(_Broken(), 1) is False
    bm.block_direct_booking(_Broken(), 1)       # must not raise


# ── the rule is defined once ──────────────────────────────────────────

def test_nothing_compares_the_mode_string_by_hand():
    """`'venue_books'` as a literal outside this module is a copy of the
    rule, and a copy cannot honour `normalize` -- it would read
    `'VENUE_BOOKS'` or a stray space as the other mode.

    The venue's own settings JS is exempt: it has no server to ask and
    must send one of the two literals.
    """
    # A COMPARISON against the literal, not a mention of it. Comments
    # explaining the modes, the column default, and the response key
    # `"venue_books": <bool>` are all legitimate -- the first draft of
    # this test flagged all three, which is how a guard gets muted.
    cmp_re = re.compile(
        r"""(==|!=|\bis\b|\bin\b)\s*\(?\s*["']venue_books["']"""
        r"""|["']venue_books["']\s*(==|!=)""")
    offenders = []
    for path in sorted(ROOT.joinpath("backend").rglob("*.py")):
        if path.name == "booking_mode.py":
            continue
        for i, line in enumerate(path.read_text().split("\n")):
            if line.lstrip().startswith("#"):
                continue
            if cmp_re.search(line):
                offenders.append(f"{path.relative_to(ROOT)}:{i + 1}: {line.strip()}")
    assert not offenders, (
        "the mode is compared by hand instead of through "
        "booking_mode.venue_books()/normalize():\n  " + "\n  ".join(offenders))


# ── an availability row is inert everywhere ───────────────────────────

def test_an_availability_row_is_invisible_to_every_auto_sender():
    """The load-bearing property of the whole phase.

    Every existing consumer of `gig_waitlist` filters on `source`: the
    hold rotation on `source = 'hold'`, the post-cancellation auto-offer
    on `(source IS NULL OR source = 'cancellation')`. A third value is
    therefore inert in all of them without one being touched -- which is
    what delivers *"they shouldn't receive any confirmation until Aztec
    says this schedule is final"*.

    This fails if any of those filters is ever widened to include
    `'availability'`, which would start auto-offering dates the venue has
    not finished choosing.
    """
    bad = []
    for path in sorted(ROOT.joinpath("backend").rglob("*.py")):
        if path.name == "booking_mode.py":
            continue
        src = path.read_text()
        for i, line in enumerate(src.split("\n")):
            low = line.lower()
            if "availability" not in low:
                continue
            # A `source IN (...)` or `source =` that admits availability
            # alongside the auto-offer sources is the dangerous shape.
            if re.search(r"source\s*(=|in)\s*\(?[^)]*availability", low) \
                    and ("hold" in low or "cancellation" in low):
                bad.append(f"{path.relative_to(ROOT)}:{i + 1}: {line.strip()}")
    assert not bad, (
        "an auto-offer/rotation filter now includes availability rows, so "
        "artists would be emailed about dates the venue has not finished "
        "choosing:\n  " + "\n  ".join(bad))


def test_the_source_value_is_not_one_of_the_existing_two():
    """Stated explicitly, because reusing `'cancellation'` would have been
    the easy mistake -- and would have put every availability row straight
    into the auto-offer queue."""
    assert bm.SOURCE_AVAILABILITY not in ("hold", "cancellation", "", None)


# ── the gate, on all three doors ──────────────────────────────────────

@pytest.fixture
def hand_booked(db, seed_entities):
    """Venue 20 books its own line-up; one open multi-slot gig on it."""
    db.execute(text("UPDATE venues SET booking_mode = 'venue_books' "
                    "WHERE id = 20"))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type)
        VALUES (940, 20, '2027-09-10', '19:00', '22:00', 200, 'open', 1,
                'Live Band')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (9401, 940, 1, '19:00', '22:00', 200, 'open', 'Live Band')"""))
    db.commit()
    return 940


def test_all_three_booking_doors_refuse_at_a_hand_booking_venue(db, hand_booked):
    """CLAUDE.md names three doors and records `book_with_contract` as the
    one this kind of gate has missed before, because it carries neither
    `block_gig_if_suspended` nor anything else that would lead a gate
    there by following a call."""
    import asyncio

    from fastapi import HTTPException

    from backend.routes.contracts import book_with_contract
    from backend.routes.gigs import book_gig, book_slot

    class _Req:
        query_params = {"artist_id": "10"}
        client = types.SimpleNamespace(host="127.0.0.1")
        headers: dict = {}

        async def json(self):
            return {"artist_id": 10}

        async def body(self):
            return b'{"artist_id": 10}'

    failures = []
    for name, call in (
        ("book_gig", lambda: book_gig(hand_booked, _Req(),
                                      user=_user(1), db=db)),
        ("book_slot", lambda: book_slot(hand_booked, 9401, _Req(),
                                        user=_user(1), db=db)),
        ("book_with_contract", lambda: book_with_contract(
            hand_booked, {"artist_id": 10}, _Req(), user=_user(1), db=db)),
    ):
        try:
            res = call()
            if asyncio.iscoroutine(res):
                asyncio.run(res)
            failures.append(f"{name}: did not refuse")
        except HTTPException as ex:
            if ex.status_code != 409:
                failures.append(f"{name}: {ex.status_code} not 409")
            elif "available" not in str(ex.detail).lower():
                failures.append(f"{name}: refusal does not say what to do "
                                f"instead — {ex.detail}")
        except Exception as ex:          # noqa: BLE001
            failures.append(f"{name}: raised {type(ex).__name__}: {ex}")
    assert not failures, ("doors that let a booking through, or refused "
                          "unhelpfully:\n  " + "\n  ".join(failures))


def test_booking_still_works_at_an_ordinary_venue(db, seed_entities):
    """The other direction, which matters more: the gate must not touch
    the 99% of venues that take bookings normally. A test only for the
    refusal would pass just as well if the gate refused everybody."""
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type)
        VALUES (941, 20, '2027-09-11', '19:00', '22:00', 200, 'open', 1,
                'Live Band')"""))
    db.commit()
    assert bm.venue_books_for_gig(db, 941) is False
    bm.block_direct_booking(db, 941)      # must not raise


# ── availability replaces booking ─────────────────────────────────────

def test_an_artist_can_mark_availability_on_an_OPEN_gig(db, hand_booked):
    """The inversion. `join_waitlist` normally refuses an open gig with
    *"This gig is not fully booked — you can book it directly"*, which is
    precisely the thing an artist cannot do at this venue."""
    from backend.routes.waitlist import join_waitlist
    out = join_waitlist(hand_booked, artist_id=10, user=_user(1), db=db)
    assert out["status"] == "joined", out

    row = db.execute(text(
        "SELECT source FROM gig_waitlist WHERE gig_id = :g AND artist_id = 10"),
        {"g": hand_booked}).mappings().first()
    assert row and row["source"] == bm.SOURCE_AVAILABILITY, (
        f"the row was written as {row and row['source']!r} — anything other "
        f"than 'availability' puts it into an auto-offer queue")


def test_an_open_gig_at_an_ORDINARY_venue_still_refuses(db, seed_entities):
    """The gate it inverts must stay in place for everyone else: there,
    joining a waitlist for a gig you could simply book is a confusing
    no-op."""
    from fastapi import HTTPException

    from backend.routes.waitlist import join_waitlist
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type)
        VALUES (942, 20, '2027-09-12', '19:00', '22:00', 200, 'open', 1,
                'Live Band')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (9421, 942, 1, '19:00', '22:00', 200, 'open', 'Live Band')"""))
    db.commit()
    with pytest.raises(HTTPException) as e:
        join_waitlist(942, artist_id=10, user=_user(1), db=db)
    assert e.value.status_code == 400
    assert "book it directly" in str(e.value.detail)


def test_a_cancellation_waitlist_row_is_still_a_cancellation_row(db, seed_entities):
    """At an ordinary venue the existing source is unchanged -- otherwise
    this phase would have quietly disabled the post-cancellation
    auto-offer for everybody."""
    from backend.routes.waitlist import join_waitlist
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, artist_id, date, start_time, end_time,
                          pay, status, is_multi_slot)
        VALUES (943, 20, 11, '2027-09-13', '19:00', '22:00', 200, 'booked', 0)"""))
    db.commit()
    join_waitlist(943, artist_id=10, user=_user(1), db=db)
    row = db.execute(text(
        "SELECT source FROM gig_waitlist WHERE gig_id = 943 AND artist_id = 10"
    )).mappings().first()
    assert row["source"] == "cancellation", row["source"]


# ── the surfaces that have to know ────────────────────────────────────

def test_the_artist_modal_is_told_which_mode_it_is_in():
    src = (ROOT / "backend/routes/gig_modal.py").read_text()
    assert '"venue_books":' in src, (
        "modal-data does not expose the mode, so the artist modal cannot "
        "offer availability instead of Book")
    js = (ROOT / "app/static/js/gig-modal.js").read_text()
    i = js.index("case 'open_bookable'") if "case 'open_bookable'" in js \
        else js.index("data.venue_books")
    window = js[i:i + 4000]
    assert "data.venue_books" in window, "the modal never reads it"
    assert "I'm Available" in window, (
        "the artist is still offered Book at a venue where booking is "
        "refused — the server would 409 and the button would look broken")


def test_the_venue_can_change_its_own_mode():
    """GET already returns it (`SELECT v.*`); the PUT has to accept it,
    normalized, and must not reset it when an older client omits it."""
    src = (ROOT / "backend/routes/venues.py").read_text()
    assert "_bm_normalize(data.get(\"booking_mode\"))" in src, (
        "the PUT stores whatever string arrives, so a typo would read as "
        "neither mode")
    assert "booking_mode = COALESCE(:booking_mode, booking_mode)" in src, (
        "an omitted field would null the column, resetting a venue's mode")
    html = (ROOT / "app/venue-create-gigs.html").read_text()
    assert 'id="venue_books_own_lineup"' in html, "no toggle for the venue"
    js = (ROOT / "app/static/js/venue-create-gigs-init.js").read_text()
    assert "saveVenueBookingMode" in js and "booking_mode:" in js
    assert "venue_books_own_lineup" in js, "the toggle never loads its value"


@pytest.fixture(scope="module")
def real_schema_venue():
    """A venue in a database built by production's own `setup_database()`.

    `update_venue` writes ~60 columns in one UPDATE, so the
    hand-maintained fixture schema is not enough -- the same reason the
    draft tests build a real schema in a subprocess.
    """
    import os
    import subprocess
    import sys
    import tempfile

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    root = pathlib.Path(__file__).resolve().parent.parent
    tmp = tempfile.mkdtemp(prefix="gigsfill-bmode-")
    path = os.path.join(tmp, "bmode.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); "
         "os.environ['GIGSFILL_DB_PATH'] = %r; "
         "from backend.db import setup_database; setup_database()"
         % (str(root), path)],
        cwd=str(root), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    engine = create_engine("sqlite:///" + path)
    db = sessionmaker(bind=engine)()
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password)
        VALUES (8400, 'Mode', 'Owner', 'mode@bm.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state)
        VALUES (8401, 8400, 'Mode Room', 'Nashville', 'TN')"""))
    db.commit()
    yield db
    db.close()
    engine.dispose()


def test_the_put_actually_persists_the_mode(real_schema_venue):
    """Driven for real, because "the PUT accepts the field" was asserted
    from source and the toggle still did not save.

    The actual cause was client-side -- the page requested
    `venue-create-gigs-init.js?v=19`, which predates
    `saveVenueBookingMode`, so the inline `onchange` hit a
    ReferenceError and died silently. But the source-level test could
    not have told the difference, so this one closes the server half for
    good.
    """
    import types as _types

    from starlette.requests import Request as _SReq

    from backend.routes.venues import update_venue

    db = real_schema_venue
    req = _SReq({
        "type": "http", "method": "PUT", "path": "/api/venues/8401",
        "headers": [], "query_string": b"",
        "client": ("127.0.0.1", 0),
        "app": _types.SimpleNamespace(state=_types.SimpleNamespace()),
    })
    user = _types.SimpleNamespace(id=8400, is_admin="false")

    def mode():
        return db.execute(text(
            "SELECT booking_mode FROM venues WHERE id = 8401")).scalar()

    assert mode() == "artist_books", "fixture did not start in the default"

    update_venue(8401, {"booking_mode": "venue_books"}, req, user=user, db=db)
    assert mode() == "venue_books", "the PUT did not persist venue_books"
    assert bm.venue_books(db, 8401) is True

    update_venue(8401, {"booking_mode": "artist_books"}, req, user=user, db=db)
    assert mode() == "artist_books", "the PUT cannot switch it back"

    # An unrecognised value must not be stored raw -- `normalize` would
    # then read it as artist_books and the toggle would look broken.
    update_venue(8401, {"booking_mode": "VENUE_BOOKS "}, req, user=user, db=db)
    assert mode() == "venue_books", (
        f"a differently-cased value was not normalised on the way in: "
        f"{mode()!r}")
    update_venue(8401, {"booking_mode": "nonsense"}, req, user=user, db=db)
    assert mode() == "artist_books", (
        f"garbage was stored raw instead of normalised: {mode()!r}")

    # And a client that omits the field must not reset it.
    update_venue(8401, {"booking_mode": "venue_books"}, req, user=user, db=db)
    update_venue(8401, {"venue_name": "Renamed Room"}, req, user=user, db=db)
    assert mode() == "venue_books", (
        "an unrelated save wiped the mode — the COALESCE is missing, so "
        "every older client would silently reset it")


# ══════════════════════════════════════════════════════════════════════
# Phase 2: the venue sees who is available (2026-11-20)
#
# The owner: *"he then needs to go through each date and select which
# band for each night."* This is the read half.
# ══════════════════════════════════════════════════════════════════════

@pytest.fixture
def availability_board(real_schema_venue):
    """One venue, four gigs, every kind of waitlist row.

    Dates are seeded +/-10 days or more from real today on purpose. The
    endpoint resolves today in the VENUE's timezone and this test cannot
    inject that clock, so the margin has to be far wider than any
    timezone offset -- otherwise it would pass at noon and fail for eight
    hours a night, which is the exact trap CLAUDE.md records three tests
    falling into.
    """
    import datetime as _dt

    db = real_schema_venue
    for t in ("gig_waitlist", "gig_slots", "gigs", "preferred_artists"):
        db.execute(text(f"DELETE FROM {t} WHERE 1=1"))
    db.execute(text("DELETE FROM artists WHERE id BETWEEN 8410 AND 8419"))
    db.execute(text("UPDATE venues SET booking_mode='venue_books' WHERE id=8401"))

    today = _dt.date.today()
    d = {"soon": (today + _dt.timedelta(days=10)).isoformat(),
         "later": (today + _dt.timedelta(days=40)).isoformat(),
         "past": (today - _dt.timedelta(days=10)).isoformat(),
         "draft": (today + _dt.timedelta(days=20)).isoformat()}

    for i, name in ((8410, "Available Act"), (8411, "Second Act"),
                    (8412, "Declined Act"), (8413, "Cancellation Act")):
        db.execute(text("""
            INSERT INTO artists (id, user_id, name, city, state, artist_type,
                                 band_formats, styles, repertoire)
            VALUES (:i, 8400, :n, 'Nashville', 'TN', 'Live Band',
                    'Trio,Full Band', 'Rock,Pop', 'Covers')"""),
            {"i": i, "n": name})

    gigs = [(9010, d["soon"], 0), (9011, d["later"], 0),
            (9012, d["past"], 0), (9013, d["draft"], 1)]
    for gid, date, draft in gigs:
        db.execute(text("""
            INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                              status, is_multi_slot, artist_type, is_draft)
            VALUES (:g, 8401, :d, '19:00', '22:00', 200, 'open', 1,
                    'Live Band', :dr)"""),
            {"g": gid, "d": date, "dr": draft})
        db.execute(text("""
            INSERT INTO gig_slots (id, gig_id, slot_number, start_time,
                                   end_time, pay, status, artist_type)
            VALUES (:s, :g, 1, '19:00', '22:00', 200, 'open', 'Live Band')"""),
            {"s": gid * 10 + 1, "g": gid})

    def wl(gig, artist, source, declined=0):
        db.execute(text("""
            INSERT INTO gig_waitlist (gig_id, artist_id, source, offer_declined)
            VALUES (:g, :a, :s, :d)"""),
            {"g": gig, "a": artist, "s": source, "d": declined})

    wl(9010, 8410, "availability")
    wl(9010, 8411, "availability")
    wl(9010, 8412, "availability", declined=1)   # said no later
    wl(9010, 8413, "cancellation")               # a different kind of waiting
    wl(9011, 8410, "availability")
    wl(9012, 8410, "availability")               # past date
    wl(9013, 8410, "availability")               # unpublished gig
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status)
        VALUES (8401, 8411, 'approved')"""))
    db.commit()
    return db


def _board(db):
    import types as _types

    from backend.routes.waitlist import get_venue_availability
    return get_venue_availability(
        8401, days=400, user=_types.SimpleNamespace(id=8400), db=db)


def test_the_venue_sees_who_is_available_grouped_by_date(availability_board):
    out = _board(availability_board)
    assert out["mode"] == bm.VENUE_BOOKS
    ids = [g["gig_id"] for g in out["gigs"]]
    assert ids == [9010, 9011], (
        f"expected the two published upcoming gigs, soonest first; got {ids}")
    assert out["gig_count"] == 2
    first = out["gigs"][0]
    names = sorted(a["artist_name"] for a in first["available"])
    assert names == ["Available Act", "Second Act"], names
    # The act's own details, so the venue can choose without opening
    # every profile.
    a = first["available"][0]
    for k in ("artist_type", "band_formats", "repertoire", "styles",
              "is_preferred", "already_on_this_gig", "marked_at"):
        assert k in a, f"{k} missing from the act's row"


def test_it_shows_only_availability_rows(availability_board):
    """The discriminator doing its job. A `cancellation` row on the same
    gig is a different kind of waiting and belongs to the auto-offer
    queue, not to the venue's picking list."""
    out = _board(availability_board)
    names = {a["artist_name"] for g in out["gigs"] for a in g["available"]}
    assert "Cancellation Act" not in names, (
        "a cancellation-waitlist row leaked into the availability board")
    assert "Declined Act" not in names, (
        "an act that later declined is still being offered to the venue")


def test_it_hides_past_dates_and_unpublished_gigs(availability_board):
    """Two separate reasons a gig must not appear: the date is gone, or
    the venue has not published it (so nobody could have marked
    availability for it legitimately -- `block_if_draft` gates the join,
    and a row only exists here because this test wrote it directly)."""
    out = _board(availability_board)
    ids = {g["gig_id"] for g in out["gigs"]}
    assert 9012 not in ids, "a past date is still on the board"
    assert 9013 not in ids, "an unpublished gig is on the board"


def test_preferred_status_is_marked(availability_board):
    out = _board(availability_board)
    by_name = {a["artist_name"]: a
               for g in out["gigs"] for a in g["available"]}
    assert by_name["Second Act"]["is_preferred"] is True
    assert by_name["Available Act"]["is_preferred"] is False


def test_an_act_already_booked_on_the_gig_is_flagged(availability_board):
    """So the venue is not offered someone it has already picked."""
    db = availability_board
    db.execute(text("""UPDATE gig_slots SET artist_id = 8410, status = 'booked'
                       WHERE gig_id = 9010"""))
    db.commit()
    out = _board(db)
    first = next(g for g in out["gigs"] if g["gig_id"] == 9010)
    flagged = {a["artist_name"]: a["already_on_this_gig"]
               for a in first["available"]}
    assert flagged["Available Act"] is True
    assert flagged["Second Act"] is False
    assert first["open_slots"] == 0, (
        "open_slots should reflect the booking, or the venue cannot see "
        "the night is full")


def test_another_venue_cannot_read_the_board(availability_board):
    from fastapi import HTTPException
    import types as _types

    from backend.routes.waitlist import get_venue_availability
    with pytest.raises(HTTPException):
        get_venue_availability(8401, days=400,
                               user=_types.SimpleNamespace(id=999999),
                               db=availability_board)
