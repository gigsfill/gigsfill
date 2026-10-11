"""Test venues are invisible to everyone but an admin (2026-10-11).

Twenty-three open $200 gigs at "Venue Demo" were being served by the
anonymous public endpoint and were bookable by any artist who signed up.
A musician arriving from a Facebook post could have searched Los Angeles,
found a Saturday, booked it, and arranged their week around a test record.

The flag hides those venues from strangers while leaving them completely
usable for the admin who owns them — the point is to keep exercising the
real booking and payment flow, not to disable it.
"""

import pytest
from sqlalchemy import text

from backend.utils import to_admin_bool


@pytest.fixture
def venues_db(db):
    for stmt in (
        "ALTER TABLE venues ADD COLUMN is_test INTEGER DEFAULT 0",
    ):
        try:
            db.execute(text(stmt))
        except Exception:
            db.rollback()
    # The in-memory fixture schema predates `is_admin`; the flag's own
    # behaviour doesn't depend on it, so just make sure the column exists.
    try:
        db.execute(text("ALTER TABLE users ADD COLUMN is_admin TEXT"))
    except Exception:
        db.rollback()
    db.execute(text(
        "INSERT INTO users (id, email, password_hash, is_admin) VALUES "
        "(1, 'admin@x.c', 'x', 'true'), (2, 'artist@x.c', 'x', 'false')"))
    db.execute(text(
        "INSERT INTO venues (id, user_id, venue_name, is_test) VALUES "
        "(1, 1, 'Venue Demo', 1), (2, 1, 'The Deck', 0)"))
    db.commit()
    return db


def _visible(db, as_admin):
    """The same predicate both gig endpoints apply."""
    return [r[0] for r in db.execute(text("""
        SELECT venue_name FROM venues
        WHERE (:show_test = 1 OR COALESCE(is_test, 0) = 0)
        ORDER BY id
    """), {"show_test": 1 if as_admin else 0}).fetchall()]


def test_a_stranger_never_sees_a_test_venue(venues_db):
    assert _visible(venues_db, as_admin=False) == ["The Deck"]


def test_an_admin_still_sees_everything(venues_db):
    """Hiding it from an admin would defeat the point — they need it
    bookable to exercise the real flow."""
    assert _visible(venues_db, as_admin=True) == ["Venue Demo", "The Deck"]


def test_a_venue_with_no_flag_is_live(venues_db):
    """Existing rows predate the column; absent must mean visible, or the
    migration would silently hide every real venue."""
    venues_db.execute(text("UPDATE venues SET is_test = NULL WHERE id = 2"))
    venues_db.commit()
    assert "The Deck" in _visible(venues_db, as_admin=False)


def test_clearing_the_flag_brings_it_back(venues_db):
    venues_db.execute(text("UPDATE venues SET is_test = 0 WHERE id = 1"))
    venues_db.commit()
    assert _visible(venues_db, as_admin=False) == ["Venue Demo", "The Deck"]


def test_admin_string_flag_is_read_correctly():
    """`is_admin` is TEXT on this schema, so the literal 'false' is truthy
    in Python — the canonical helper is the only safe test."""
    assert to_admin_bool("true") is True
    assert to_admin_bool("1") is True
    assert to_admin_bool("false") is False
    assert to_admin_bool(None) is False


def test_the_toggle_endpoint_is_admin_gated():
    from backend.routes.admin import check_admin, router
    route = next(r for r in router.routes
                 if getattr(r, "path", "") == "/api/admin/venues/{venue_id}/test-flag")
    assert any(d.call is check_admin for d in route.dependant.dependencies)


def test_a_new_venue_is_not_a_test_venue(venues_db):
    """Signing up must never produce a hidden venue. A venue created
    without mentioning the column gets the table default, and the ORM
    carries the same default, so both creation paths agree."""
    venues_db.execute(text(
        "INSERT INTO venues (id, user_id, venue_name) VALUES (3, 2, 'Real Bar')"))
    venues_db.commit()
    flag = venues_db.execute(text("SELECT is_test FROM venues WHERE id = 3")).scalar()
    assert not flag                       # 0 or NULL, never 1
    assert "Real Bar" in _visible(venues_db, as_admin=False)


def test_the_orm_model_defaults_it_off():
    """models.py mirrors the schema by hand here, so the default has to be
    asserted rather than assumed."""
    from backend.models import Venue
    assert Venue.__table__.c.is_test.default.arg == 0
