"""Optional note on a preferred-status request (2026-10-08).

A venue deciding on a cold request used to see only a name. The note is
optional on purpose — most artists just want to book, and forcing a pitch
would tax the common path — so the tests pin both halves: a note arrives
intact, and no note still works exactly as before.
"""

import pytest
from sqlalchemy import text

from backend.routes import preferred_artists as pa


@pytest.fixture
def pref_db(db):
    for col in ("request_note TEXT",):
        try:
            db.execute(text(f"ALTER TABLE preferred_artists ADD COLUMN {col}"))
        except Exception:
            db.rollback()
    db.execute(text(
        "INSERT INTO users (id, email, password_hash) VALUES "
        "(900, 'a@x.c', 'x'), (901, 'v@x.c', 'x')"))
    db.execute(text(
        "INSERT INTO artists (id, user_id, name) VALUES (90, 900, 'Fridays Past')"))
    db.execute(text(
        "INSERT INTO venues (id, user_id, venue_name) VALUES (91, 901, 'The Deck')"))
    db.commit()
    return db


class _Req:
    def __init__(self, artist_id):
        self.query_params = {"artist_id": str(artist_id)}


class _User:
    id = 900


class _Tasks:
    """FastAPI's BackgroundTasks, recorded instead of run.

    2026-11-17: the endpoint takes one now, because the two notification
    emails moved off the request -- they were costing the artist about 15
    seconds of spinner. Nothing in this file is about the emails, so the
    tasks are collected and dropped.
    """

    def __init__(self):
        self.tasks = []

    def add_task(self, fn, *a, **kw):
        self.tasks.append((fn, a, kw))


def _note(db, venue_id=91, artist_id=90):
    return db.execute(text(
        "SELECT request_note FROM preferred_artists "
        "WHERE venue_id = :v AND artist_id = :a"), {"v": venue_id, "a": artist_id}).scalar()


def _message(db):
    return db.execute(text(
        "SELECT message FROM notifications WHERE notification_type = 'preferred_request'"
    )).scalar()


def test_a_note_is_stored_and_shown_to_the_venue(pref_db):
    pa.request_preferred_artist(
        91, _Req(90), _Tasks(), data={"request_note": "We played your Thursday last summer."},
        user=_User(), db=pref_db)
    assert _note(pref_db) == "We played your Thursday last summer."
    # The venue's notification is where they actually read it.
    assert "We played your Thursday last summer." in _message(pref_db)


def test_no_note_still_works(pref_db):
    """The common path. Nobody is made to write a pitch just to ask."""
    pa.request_preferred_artist(91, _Req(90), _Tasks(), data=None, user=_User(), db=pref_db)
    assert _note(pref_db) is None
    msg = _message(pref_db)
    assert "Fridays Past" in msg and "“" not in msg, "empty quotes in the message"


@pytest.mark.parametrize("payload", [{}, {"request_note": ""}, {"request_note": "   "}])
def test_blank_notes_are_stored_as_nothing_not_empty_quotes(pref_db, payload):
    pa.request_preferred_artist(91, _Req(90), _Tasks(), data=payload, user=_User(), db=pref_db)
    assert _note(pref_db) is None
    assert "“" not in _message(pref_db)


def test_an_overlong_note_is_truncated_rather_than_rejected(pref_db):
    """Losing a request over a long note would be a poor trade."""
    pa.request_preferred_artist(
        91, _Req(90), _Tasks(), data={"request_note": "x" * 5000}, user=_User(), db=pref_db)
    stored = _note(pref_db)
    assert len(stored) == pa.MAX_REQUEST_NOTE


def test_the_note_survives_whitespace_around_it(pref_db):
    pa.request_preferred_artist(
        91, _Req(90), _Tasks(), data={"request_note": "  hello  "}, user=_User(), db=pref_db)
    assert _note(pref_db) == "hello"


# ------------------------------- the venue's reply on approve / deny

def _decision(db, venue_id=91, artist_id=90):
    return db.execute(text(
        "SELECT decision_note FROM preferred_artists "
        "WHERE venue_id = :v AND artist_id = :a"), {"v": venue_id, "a": artist_id}).scalar()


def _artist_msg(db, kind):
    return db.execute(text(
        "SELECT message FROM notifications WHERE notification_type = :t AND user_id = 900"
    ), {"t": kind}).scalar()


@pytest.fixture
def pending(pref_db):
    for col in ("decision_note TEXT",):
        try:
            pref_db.execute(text(f"ALTER TABLE preferred_artists ADD COLUMN {col}"))
        except Exception:
            pref_db.rollback()
    pa.request_preferred_artist(91, _Req(90), _Tasks(), data=None, user=_User(), db=pref_db)
    return pref_db.execute(text(
        "SELECT id FROM preferred_artists WHERE venue_id=91 AND artist_id=90")).scalar()


class _VenueUser:
    id = 901


# approve/deny carry slowapi's @limiter.limit, which demands a real Request.
# Unwrapping tests the handler; the rate limit is configuration, not logic.
_approve = pa.approve_preferred_artist.__wrapped__
_deny = pa.deny_preferred_artist.__wrapped__


def test_an_approval_can_carry_a_note(pref_db, pending, monkeypatch):
    monkeypatch.setattr("backend.utils.check_venue_access", lambda *a, **k: True)
    _approve(
        pending, _Req(90), data={"decision_note": "Welcome aboard."},
        db=pref_db, user=_VenueUser())
    assert _decision(pref_db) == "Welcome aboard."
    assert "Welcome aboard." in _artist_msg(pref_db, "preferred_approved")


def test_a_denial_can_carry_a_reason(pref_db, pending, monkeypatch):
    """The one that matters most — a reason is actionable, a flat no is not."""
    monkeypatch.setattr("backend.utils.check_venue_access", lambda *a, **k: True)
    _deny(
        pending, _Req(90), data={"decision_note": "Full on regulars — try us in spring."},
        db=pref_db, user=_VenueUser())
    assert _decision(pref_db) == "Full on regulars — try us in spring."
    assert "try us in spring" in _artist_msg(pref_db, "preferred_denied")


def test_deciding_without_a_note_is_unchanged(pref_db, pending, monkeypatch):
    monkeypatch.setattr("backend.utils.check_venue_access", lambda *a, **k: True)
    _deny(pending, _Req(90), data=None, db=pref_db, user=_VenueUser())
    assert _decision(pref_db) is None
    assert "“" not in _artist_msg(pref_db, "preferred_denied"), "empty quotes"
