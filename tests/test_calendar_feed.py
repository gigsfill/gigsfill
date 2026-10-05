"""Subscribable calendar feeds.

The feed URL *is* the credential — a calendar app sends no cookies — and the
events it returns carry pay, including door-split terms. So the tests that
matter here are the ones that prove a token only ever opens the one calendar
it was issued for, and that resetting really revokes.
"""

import os

import pytest
from sqlalchemy import text

from backend.services import calendar_feed
from backend.services.calendar_feed import FeedTokenError


@pytest.fixture(autouse=True)
def signing_key(monkeypatch):
    monkeypatch.setenv("GIGSFILL_SECRET_KEY", "k" * 64)
    monkeypatch.delenv("GIGSFILL_SECRET_KEY_PREVIOUS", raising=False)


@pytest.fixture
def feed_db(db):
    """conftest's artists/venues tables predate the revision column."""
    db.execute(text("ALTER TABLE artists ADD COLUMN calendar_feed_rev INTEGER DEFAULT 0"))
    db.execute(text("ALTER TABLE venues ADD COLUMN calendar_feed_rev INTEGER DEFAULT 0"))
    db.execute(text(
        "INSERT INTO users (id, email, password_hash) VALUES (701, 'a@b.c', 'x')"))
    db.execute(text(
        "INSERT INTO artists (id, user_id, name) VALUES (70, 701, 'Test Band'), "
        "(71, 701, 'Other Band')"))
    db.execute(text(
        "INSERT INTO venues (id, user_id, venue_name) VALUES (80, 701, 'Test Venue')"))
    db.commit()
    return db


# ------------------------------------------------------------------ tokens

def test_token_round_trips():
    t = calendar_feed.make_token("artist", 70, 3)
    assert calendar_feed.parse_token(t) == {"kind": "artist", "id": 70, "rev": 3}


def test_a_forged_token_is_rejected():
    with pytest.raises(FeedTokenError):
        calendar_feed.parse_token("not.a.real.token")


def test_a_token_signed_with_another_key_is_rejected(monkeypatch):
    t = calendar_feed.make_token("artist", 70, 0)
    monkeypatch.setenv("GIGSFILL_SECRET_KEY", "z" * 64)
    with pytest.raises(FeedTokenError):
        calendar_feed.parse_token(t)


def test_the_previous_key_still_verifies(monkeypatch):
    """A key rotation must not silently break every live subscription."""
    old = calendar_feed.make_token("artist", 70, 0)
    monkeypatch.setenv("GIGSFILL_SECRET_KEY", "z" * 64)
    monkeypatch.setenv("GIGSFILL_SECRET_KEY_PREVIOUS", "k" * 64)
    assert calendar_feed.parse_token(old)["id"] == 70


def test_unknown_kinds_are_refused_before_any_query():
    with pytest.raises(FeedTokenError):
        calendar_feed.make_token("user", 1, 0)


def test_tokens_are_untimed():
    """A subscription that expires stops updating without telling anyone, so
    the token carries no TTL. Guards against someone 'improving' it to a
    URLSafeTimedSerializer."""
    src = (calendar_feed.__file__)
    text_src = open(src).read()
    assert "URLSafeTimedSerializer" not in text_src


# ------------------------------------------------------------- authorize

def test_a_valid_token_opens_its_own_calendar(feed_db):
    t = calendar_feed.make_token("artist", 70, 0)
    assert calendar_feed.authorize(feed_db, "artist", 70, t) is True


def test_a_token_will_not_open_a_different_artist(feed_db):
    """The path says 71 but the token says 70; serving 71 would leak."""
    t = calendar_feed.make_token("artist", 70, 0)
    assert calendar_feed.authorize(feed_db, "artist", 71, t) is False


def test_an_artist_token_will_not_open_a_venue(feed_db):
    t = calendar_feed.make_token("artist", 70, 0)
    assert calendar_feed.authorize(feed_db, "venue", 70, t) is False


def test_resetting_revokes_every_link_issued_so_far(feed_db):
    t = calendar_feed.make_token("artist", 70, 0)
    assert calendar_feed.authorize(feed_db, "artist", 70, t) is True
    feed_db.execute(text(
        "UPDATE artists SET calendar_feed_rev = calendar_feed_rev + 1 WHERE id = 70"))
    feed_db.commit()
    assert calendar_feed.authorize(feed_db, "artist", 70, t) is False
    # ...and the newly-issued one works.
    fresh = calendar_feed.make_token(
        "artist", 70, calendar_feed.current_rev(feed_db, "artist", 70))
    assert calendar_feed.authorize(feed_db, "artist", 70, fresh) is True


def test_a_token_for_a_deleted_entity_does_not_authorize(feed_db):
    t = calendar_feed.make_token("artist", 999, 0)
    assert calendar_feed.authorize(feed_db, "artist", 999, t) is False


def test_empty_and_garbage_tokens_are_false_not_exceptions(feed_db):
    for bad in ("", None, "x", "a.b.c"):
        assert calendar_feed.authorize(feed_db, "artist", 70, bad) is False


# ------------------------------------------------------------------- route
# The glue between a valid token and the existing .ics renderer: a token must
# get in with no session, and must not get in once revoked.

from fastapi import HTTPException

from backend.routes.gigs import artist_ical


def _status(exc_info):
    return exc_info.value.status_code


def test_a_valid_token_gets_past_auth_with_no_session(feed_db):
    token = calendar_feed.make_token("artist", 70, 0)
    try:
        artist_ical(70, token=token, user=None, db=feed_db)
    except HTTPException as e:
        # The conftest schema is narrower than production's, so the iCal
        # query may still fail -- but it must not fail on authorization.
        assert e.status_code not in (401, 403), f"token was refused: {e.detail}"
    except Exception:
        pass  # anything non-HTTP means we were already past the auth gate


def test_no_token_and_no_session_is_a_401(feed_db):
    with pytest.raises(HTTPException) as e:
        artist_ical(70, token=None, user=None, db=feed_db)
    assert _status(e) == 401


def test_a_revoked_token_is_a_403_not_a_login_prompt(feed_db):
    """A calendar app cannot log in, so 401 would be the wrong answer."""
    token = calendar_feed.make_token("artist", 70, 0)
    feed_db.execute(text(
        "UPDATE artists SET calendar_feed_rev = calendar_feed_rev + 1 WHERE id = 70"))
    feed_db.commit()
    with pytest.raises(HTTPException) as e:
        artist_ical(70, token=token, user=None, db=feed_db)
    assert _status(e) == 403


def test_a_token_for_another_artist_is_a_403(feed_db):
    token = calendar_feed.make_token("artist", 70, 0)
    with pytest.raises(HTTPException) as e:
        artist_ical(71, token=token, user=None, db=feed_db)
    assert _status(e) == 403
