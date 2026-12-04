"""A hand-booking venue's calendar is visible, and says what it is.

2026-12-03. `roster_only_sql` came off `GET /gigs`: a nearby act now sees
a `venue_books` venue's published dates whether or not it is on that
venue's preferred list. The owner's reasoning, from the two messages that
bracket it:

    *"Aztec shouldn't show up on Fridays Past calendar because it's 1300
    miles away. it should only appear when they search for gigs in that
    area, like we have it for everyone on the site now."*

    *"do all published gigs show up, but when clicked they get the 'need
    to be preferred artist to add availability banner on each gig modal'?
    This makes the most sense, this way Aztec doesn't ever show a blank
    calendar."*

Distance is the real filter (`within_radius_sql`, shipped the same day).
What this file is about is the SECOND half, without which the first is a
regression: the act can see dates it cannot act on, and every control on
them would 403.

Two doors refuse, and neither is new:
  * `block_direct_booking` 409s all three booking doors on the MODE;
  * `block_if_not_roster` 403s `declare_availability` -- the owner's
    2026-11-23 rule, *"artists have to be preferred to add their
    availability for venue calendar too."*

What IS new is that both refusals are now reachable by a control a
stranger can see, so the sentence had to move to the screen. The whole
point of `roster_block_reason` is that it is ONE sentence: the gate
raises it and the modal prints it, so a screen cannot promise what the
door refuses. It was promising exactly that -- the modal's three
`venue_books` banners each said *"You can still tell them you're
available"*, written on 11-21 and made false on 11-23, and nothing
noticed because the rule this change removes was hiding those dates from
precisely the acts the door would refuse.

Pinned here:
  * the reason is produced for a non-roster act and NOT for a roster one;
  * it falls OPEN, which is the safe direction;
  * `/gigs` carries the per-row answer the bulk list needs, resolved per
    venue;
  * the gig modal payload carries the sentence;
  * and the gate and the screen read the SAME string.
"""
import datetime as _dtm
import os
import pathlib
import subprocess
import sys
import tempfile
import types

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

SOON = (_dtm.date.today() + _dtm.timedelta(days=21)).isoformat()


@pytest.fixture(scope="module")
def Session():
    root = pathlib.Path(__file__).resolve().parent.parent
    tmp = tempfile.mkdtemp(prefix="gigsfill-explain-")
    path = os.path.join(tmp, "explain.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); "
         "os.environ['GIGSFILL_DB_PATH'] = %r; "
         "from backend.db import setup_database; setup_database()"
         % (str(root), path)],
        cwd=str(root), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    engine = create_engine("sqlite:///" + path)
    yield sessionmaker(bind=engine)
    engine.dispose()


@pytest.fixture(scope="module", autouse=True)
def no_rate_limit():
    from backend.rate_limiter import limiter
    was, limiter.enabled = limiter.enabled, False
    yield
    limiter.enabled = was


def _req():
    from starlette.requests import Request as _SReq
    return _SReq({
        "type": "http", "method": "GET", "path": "/api/gigs",
        "headers": [], "query_string": b"", "client": ("127.0.0.1", 0),
        "app": types.SimpleNamespace(state=types.SimpleNamespace()),
    })


@pytest.fixture
def world(Session):
    """One hand-booking venue with one published night, and two acts in
    the same town: one on its approved list, one a stranger."""
    db = Session()
    db.execute(text("""
        INSERT OR REPLACE INTO users (id, first_name, last_name, email,
                                      password, is_admin)
        VALUES (8701, 'V', 'Owner', 'v8701@t.test', 'h', 'false'),
               (8702, 'R', 'Oster', 'a8702@t.test', 'h', 'false'),
               (8703, 'S', 'Tray',  'a8703@t.test', 'h', 'false')"""))
    db.execute(text("""
        INSERT OR REPLACE INTO venues (id, user_id, venue_name, city, state,
                                       booking_mode, latitude, longitude,
                                       is_live, is_test, payment_status)
        VALUES (8710, 8701, 'The Hand Booked', 'Shawnee', 'KS',
                'venue_books', 39.0175, -94.8058, 1, 0, 'active')"""))
    db.execute(text("""
        INSERT OR REPLACE INTO artists (id, user_id, name, city, state,
                                        artist_type, band_formats, styles,
                                        latitude, longitude)
        VALUES (8720, 8702, 'On The List', 'Shawnee', 'KS', 'Live Band',
                'Full Band', 'Rock', 39.0175, -94.8058),
               (8721, 8703, 'A Stranger',  'Shawnee', 'KS', 'Live Band',
                'Full Band', 'Rock', 39.0175, -94.8058)"""))
    db.execute(text("DELETE FROM preferred_artists WHERE venue_id = 8710"))
    db.execute(text("""INSERT INTO preferred_artists
                          (venue_id, artist_id, status)
                       VALUES (8710, 8720, 'approved')"""))
    db.execute(text("DELETE FROM gig_slots WHERE gig_id = 8730"))
    db.execute(text("DELETE FROM gigs WHERE id = 8730"))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, band_formats,
                          styles, is_draft)
        VALUES (8730, 8710, :d, '20:00', '23:00', 300, 'open', 1,
                'Live Band', 'Solo,Duo,Trio,Full Band', 'Rock', 0)"""),
        {"d": SOON})
    db.execute(text("""
        INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, band_formats,
                               styles, deal_type)
        VALUES (8730, 1, '20:00', '23:00', 30000, 'open', 'Live Band',
                'Solo,Duo,Trio,Full Band', 'Rock', 'flat')"""))
    db.commit()
    yield db
    db.close()


ROSTER, STRANGER = 8720, 8721
ROSTER_USER, STRANGER_USER = 8702, 8703
VENUE, GIG = 8710, 8730


# ── the sentence, once ──────────────────────────────────────────────────

def test_a_stranger_gets_a_reason(world):
    from backend.services.booking_mode import roster_block_reason
    why = roster_block_reason(world, VENUE, STRANGER)
    assert why, "no reason produced for an act the door refuses"
    assert "preferred artist" in why.lower(), why
    assert "mark yourself available" in why, (
        "the default action phrase should name what was refused")


def test_an_act_on_the_list_gets_none(world):
    from backend.services.booking_mode import roster_block_reason
    assert roster_block_reason(world, VENUE, ROSTER) is None


def test_an_ordinary_venue_refuses_nobody(world):
    """It is a question about the MODE. At an `artist_books` venue
    availability is open to anyone who can see the date."""
    from backend.services.booking_mode import roster_block_reason
    world.execute(text("UPDATE venues SET booking_mode = 'artist_books' "
                       "WHERE id = :v"), {"v": VENUE})
    world.commit()
    try:
        assert roster_block_reason(world, VENUE, STRANGER) is None
    finally:
        world.execute(text("UPDATE venues SET booking_mode = 'venue_books' "
                           "WHERE id = :v"), {"v": VENUE})
        world.commit()


def test_a_pending_or_revoked_row_grants_nothing(world):
    """`roster_member` is `status = 'approved'` and nothing else. The
    other three values are the two waits and the two noes, and a modal
    that read `preferred_status !== null` instead would promise a pending
    act a control the door refuses -- which is precisely what the
    `pending` banner did until today."""
    from backend.services.booking_mode import roster_block_reason
    for status in ("pending", "invited", "revoked", "denied"):
        world.execute(text("""UPDATE preferred_artists SET status = :s
                               WHERE venue_id = :v AND artist_id = :a"""),
                      {"s": status, "v": VENUE, "a": ROSTER})
        world.commit()
        assert roster_block_reason(world, VENUE, ROSTER), (
            f"{status!r} must not grant availability")
    world.execute(text("""UPDATE preferred_artists SET status = 'approved'
                           WHERE venue_id = :v AND artist_id = :a"""),
                  {"v": VENUE, "a": ROSTER})
    world.commit()


def test_it_falls_open_on_a_lookup_failure(world):
    """The direction matters more than the behavior. Refusing wrongly
    loses an answer the venue is waiting for and leaves it staring at a
    calendar nobody could fill; one unexpected name on a picking list is
    recoverable."""
    from backend.services import booking_mode as bm

    class _Boom:
        def execute(self, *a, **k):
            raise RuntimeError("database is locked")

    assert bm.roster_block_reason(_Boom(), VENUE, STRANGER) is None


def test_the_gate_raises_exactly_what_the_reader_returns(world):
    """The whole reason for the split. A screen that prints one sentence
    over a door that answers a different one is two sources of truth
    again, one step along."""
    from backend.services.booking_mode import (block_if_not_roster,
                                               roster_block_reason)
    said = roster_block_reason(world, VENUE, STRANGER)
    with pytest.raises(HTTPException) as e:
        block_if_not_roster(world, VENUE, STRANGER)
    assert e.value.status_code == 403
    assert e.value.detail == said


def test_the_action_phrase_reaches_both(world):
    """A caller naming its own action must have it in both halves, or the
    screen explains a refusal of something else."""
    from backend.services.booking_mode import (block_if_not_roster,
                                               roster_block_reason)
    said = roster_block_reason(world, VENUE, STRANGER, action="play here")
    assert "play here" in said
    with pytest.raises(HTTPException) as e:
        block_if_not_roster(world, VENUE, STRANGER, action="play here")
    assert e.value.detail == said


# ── the feed ────────────────────────────────────────────────────────────

def test_the_stranger_sees_the_date(world):
    """The reversal itself, through the endpoint the calendar calls. Both
    acts are in the venue's own town, so distance is not doing the work
    here -- which is the configuration the old rule was wrong about."""
    from backend.routes.gigs import list_gigs
    rows = list_gigs(_req(), artist_id=STRANGER,
                     user=types.SimpleNamespace(id=STRANGER_USER,
                                                is_admin="false"),
                     db=world)
    assert GIG in {r["id"] for r in rows}


def test_the_row_says_the_stranger_cannot_answer_it(world):
    """Shown without this is the dead button: `artist-availability-bulk`
    draws "I'm Available" per row off this feed and never fetches again,
    so one blocked venue is fifty 403s."""
    from backend.routes.gigs import list_gigs
    rows = list_gigs(_req(), artist_id=STRANGER,
                     user=types.SimpleNamespace(id=STRANGER_USER,
                                                is_admin="false"),
                     db=world)
    row = {r["id"]: r for r in rows}[GIG]
    assert row["venue_books"] == 1
    assert row["can_declare_availability"] == 0


def test_the_row_says_the_roster_act_can(world):
    from backend.routes.gigs import list_gigs
    rows = list_gigs(_req(), artist_id=ROSTER,
                     user=types.SimpleNamespace(id=ROSTER_USER,
                                                is_admin="false"),
                     db=world)
    row = {r["id"]: r for r in rows}[GIG]
    assert row["can_declare_availability"] == 1


def test_the_feed_resolves_the_venue_once_not_once_per_gig(world):
    """A calendar is dozens of dates at a handful of rooms. Counted
    rather than trusted: the cache is the only thing between this feed
    and one extra query per gig, and a cache keyed per GIG would look
    identical in every other test here."""
    from backend.routes.gigs import list_gigs
    for n in range(2, 7):
        world.execute(text("""
            INSERT OR REPLACE INTO gigs
                (id, venue_id, date, start_time, end_time, pay, status,
                 is_multi_slot, artist_type, band_formats, styles, is_draft)
            VALUES (:i, 8710, :d, '20:00', '23:00', 300, 'open', 1,
                    'Live Band', 'Solo,Duo,Trio,Full Band', 'Rock', 0)"""),
            {"i": 8730 + n,
             "d": (_dtm.date.today()
                   + _dtm.timedelta(days=21 + n)).isoformat()})
    world.commit()

    from backend.services import booking_mode as bm
    calls = []
    real = bm.roster_block_reason

    def _counting(db, venue_id, artist_id, action="mark yourself available"):
        calls.append((venue_id, artist_id))
        return real(db, venue_id, artist_id, action=action)

    bm.roster_block_reason = _counting
    try:
        rows = list_gigs(_req(), artist_id=STRANGER,
                         user=types.SimpleNamespace(id=STRANGER_USER,
                                                    is_admin="false"),
                         db=world)
    finally:
        bm.roster_block_reason = real

    mine = [r for r in rows if r["venue_id"] == VENUE]
    assert len(mine) >= 6, f"only {len(mine)} rows came back"
    assert all(r["can_declare_availability"] == 0 for r in mine)
    assert len(calls) == 1, (
        f"resolved {len(calls)} times for one venue across "
        f"{len(mine)} dates")


# ── the modal ───────────────────────────────────────────────────────────

def _modal_req(viewer_type, viewer_id):
    """`get_gig_modal_data` reads the viewer off the QUERY STRING, so the
    request object is part of the fixture rather than a formality."""
    from starlette.requests import Request as _SReq
    qs = f"viewer_type={viewer_type}&viewer_id={viewer_id}".encode()
    return _SReq({
        "type": "http", "method": "GET",
        "path": f"/api/gigs/{GIG}/modal-data",
        "headers": [], "query_string": qs, "client": ("127.0.0.1", 0),
        "app": types.SimpleNamespace(state=types.SimpleNamespace()),
    })


def _modal(db, artist_id, user_id):
    from backend.routes.gig_modal import get_gig_modal_data
    return get_gig_modal_data(
        gig_id=GIG, request=_modal_req("artist", artist_id),
        user=types.SimpleNamespace(id=user_id, is_admin="false"), db=db)


def test_the_modal_carries_the_sentence_for_a_stranger(world):
    from backend.services.booking_mode import roster_block_reason
    data = _modal(world, STRANGER, STRANGER_USER)
    assert data["venue_books"] is True
    assert data["availability_block"] == roster_block_reason(
        world, VENUE, STRANGER), (
        "the modal must print the door's own sentence, not a second one")


def test_the_modal_carries_none_for_the_roster(world):
    data = _modal(world, ROSTER, ROSTER_USER)
    assert data["availability_block"] is None, (
        "a false block here takes the only control on the night away "
        "from the act the venue is waiting on")


def test_the_venue_viewer_is_asked_nothing(world):
    """The field is an artist-side answer. A venue opening its own night
    is not being refused anything, and `None` there keeps the client's
    `!!data.availability_block` honest."""
    from backend.routes.gig_modal import get_gig_modal_data
    data = get_gig_modal_data(
        gig_id=GIG, request=_modal_req("venue", VENUE),
        user=types.SimpleNamespace(id=8701, is_admin="false"), db=world)
    assert data["viewer_type"] == "venue"
    assert data["availability_block"] is None
