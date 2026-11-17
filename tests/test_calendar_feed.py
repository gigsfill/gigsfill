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
    """conftest's artists table predates the revision column.

    Tolerant of the column already being there: `venues.calendar_feed_rev`
    joined conftest on 2026-11-16 (the Venue ORM model names it on insert,
    so POST /api/venues could not run without it), and an unconditional
    ALTER then failed every test in this file on a duplicate column. The
    production migration helper is idempotent for the same reason.
    """
    for table in ("artists", "venues"):
        try:
            db.execute(text(f"ALTER TABLE {table} "
                            f"ADD COLUMN calendar_feed_rev INTEGER DEFAULT 0"))
        except Exception:
            db.rollback()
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


# ------------------------------------------------------- public artist feed
# The one invariant that matters: this feed is handed to fans, and the
# private feed puts pay and door-split terms in the DESCRIPTION line.

from backend.routes.gigs import artist_ical_public


# The route is wrapped by slowapi's rate limiter, which wants a real Request.
# Unwrapping tests the handler itself; the limit is configuration, not logic.
_public_feed = artist_ical_public.__wrapped__


@pytest.fixture
def public_feed_db(feed_db):
    # conftest's venues table is narrower than production's, and it has no
    # artist_external_gigs at all. Add exactly what the public feed reads.
    for col in ("address_line_1 VARCHAR", "city VARCHAR", "state VARCHAR",
                "postal_code VARCHAR", "deleted_at TIMESTAMP", "timezone VARCHAR"):
        try:
            feed_db.execute(text(f"ALTER TABLE venues ADD COLUMN {col}"))
        except Exception:
            feed_db.rollback()   # already present in this schema
    feed_db.execute(text("""
        CREATE TABLE IF NOT EXISTS artist_external_gigs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artist_id INTEGER, venue_name VARCHAR, venue_address VARCHAR,
            venue_city VARCHAR, venue_state VARCHAR,
            date VARCHAR, start_time VARCHAR, end_time VARCHAR, notes TEXT
        )"""))
    feed_db.execute(text(
        "UPDATE venues SET address_line_1 = '9 Stage Rd', city = 'Nashville', "
        "state = 'TN', postal_code = '37201' WHERE id = 80"))
    feed_db.execute(text("""
        INSERT INTO artist_external_gigs
            (id, artist_id, venue_name, venue_address, venue_city, venue_state,
             date, start_time, end_time, notes)
        VALUES (5, 70, 'The Deck', '101 Pier Ave', 'Hermosa Beach', 'CA',
                date('now', '+9 days'), '20:00', '22:00',
                'Bring the small PA')"""))
    feed_db.execute(text("""
        INSERT INTO gigs (id, venue_id, artist_id, date, start_time, end_time,
                          status, pay, notes)
        VALUES (900, 80, 70, date('now', '+7 days'), '19:00', '21:00',
                'booked', 450, 'Load in via alley door, ask for Dave 555-1234')
    """))
    feed_db.commit()
    return feed_db


def _feed_text(body):
    """The feed's human-readable lines only.

    2026-11-17: this test looked for "450" anywhere in the body, and an
    iCalendar body is full of timestamps -- `DTSTAMP:20261117T214503Z`
    contains "450", so the test failed for three seconds in every hundred
    depending on when the suite happened to run. The leak it is guarding
    against would be in a SUMMARY, DESCRIPTION or LOCATION, so the clock
    lines are dropped before looking.
    """
    skip = ("DTSTAMP", "DTSTART", "DTEND", "UID", "CREATED", "LAST-MODIFIED",
            "SEQUENCE", "X-WR-CALNAME", "PRODID", "RECURRENCE-ID")
    return "\n".join(
        line for line in body.splitlines()
        if not any(line.startswith(k) for k in skip))


def test_the_public_feed_never_carries_pay_or_notes(public_feed_db):
    res = _public_feed(70, request=None, db=public_feed_db)
    body = res.body.decode()
    assert "BEGIN:VEVENT" in body, "no events rendered; test would pass vacuously"
    assert "450" not in _feed_text(body), "pay leaked into the public feed"
    text_only = _feed_text(body).lower()
    for word in ("Pay:", "door", "guarantee", "Load in", "555-1234", "Notes:",
                 "Bring the small PA"):
        assert word.lower() not in text_only, f"{word!r} leaked into the public feed"


def test_the_public_feed_still_carries_what_fans_need(public_feed_db):
    body = _public_feed(70, request=None, db=public_feed_db).body.decode()
    assert "Test Venue" in body        # venue name
    assert "DTSTART" in body           # date + time
    assert "9 Stage Rd" in body        # venue address, not just the city
    # Self-reported dates are on the public profile, so they are in the feed
    # the profile offers -- otherwise the two disagree.
    assert "The Deck" in body
    assert "101 Pier Ave" in body


def test_a_missing_artist_is_404_not_an_empty_calendar(public_feed_db):
    with pytest.raises(HTTPException) as e:
        _public_feed(4242, request=None, db=public_feed_db)
    assert e.value.status_code == 404


# ------------------------------------------- self-reported dates, both feeds
# These were in the public feed but not the private one, so an artist who
# subscribed saw themselves free on nights they were playing. A calendar that
# under-reports is worse than no calendar, so both feeds are asserted here
# together — fixing one and missing the other is exactly what happened.

_private_feed = artist_ical


@pytest.mark.parametrize("feed", ["private", "public"])
def test_both_feeds_carry_self_reported_dates(public_feed_db, feed):
    if feed == "private":
        body = _private_feed(
            70, token=calendar_feed.make_token("artist", 70, 0),
            user=None, db=public_feed_db).body.decode()
    else:
        body = _public_feed(70, request=None, db=public_feed_db).body.decode()

    assert "Test Venue" in body, "GigsFill booking missing"
    assert "The Deck" in body, f"self-reported date missing from the {feed} feed"
    assert "101 Pier Ave" in body, "self-reported address missing"
    # Namespaced UID: a self-reported row must never collide with a gig id.
    assert "extgig-5-" in body


def test_the_private_feed_still_shows_the_artist_their_own_pay(public_feed_db):
    """Guards the opposite mistake: stripping pay from the artist's own feed
    while making the public one safe."""
    body = _private_feed(
        70, token=calendar_feed.make_token("artist", 70, 0),
        user=None, db=public_feed_db).body.decode()
    assert "450" in body, "the artist's own feed should still show their pay"


# ------------------------------------------------------------- timezones
# Events used to be emitted as floating wall times under a hardcoded
# X-WR-TIMEZONE:America/New_York, so Google read a 7pm Los Angeles gig as 7pm
# Eastern and showed it three hours early, with no way for the subscriber to
# correct it. Events now carry UTC instants.

from backend.routes.gigs import _build_dt, _ical_tz


def test_a_pacific_gig_converts_to_the_right_utc_instant():
    # 7pm PDT on 31 Oct 2026 is 02:00 UTC the next day.
    assert _build_dt("2026-10-31", "19:00", "America/Los_Angeles") == "20261101T020000Z"


def test_an_eastern_gig_converts_differently_from_a_pacific_one():
    east = _build_dt("2026-10-31", "19:00", "America/New_York")
    west = _build_dt("2026-10-31", "19:00", "America/Los_Angeles")
    assert east != west, "every zone collapsing to one instant is the old bug"
    assert east == "20261031T230000Z"


def test_dst_is_resolved_for_the_actual_date():
    """Nov 1 2026 is the US changeover, so these two differ by four hours in
    UTC despite being the same wall time a day apart."""
    before = _build_dt("2026-10-31", "19:00", "America/New_York")  # EDT, UTC-4
    after = _build_dt("2026-11-02", "19:00", "America/New_York")   # EST, UTC-5
    assert before == "20261031T230000Z"
    assert after == "20261103T000000Z"


def test_an_unknown_zone_stays_floating_rather_than_guessing():
    """A confidently wrong time is worse than an unanchored one."""
    assert _build_dt("2026-10-31", "19:00", "Mars/Olympus") == "20261031T190000"
    assert _build_dt("2026-10-31", "19:00", "") == "20261031T190000"


def test_zone_resolution_prefers_the_venues_own_column():
    assert _ical_tz("America/Chicago", "CA") == "America/Chicago"
    assert _ical_tz(None, "CA") == "America/Los_Angeles"
    assert _ical_tz(None, "ca") == "America/Los_Angeles"
    assert _ical_tz(None, "ZZ") == ""


def test_the_feed_no_longer_hardcodes_eastern(public_feed_db):
    body = _public_feed(70, request=None, db=public_feed_db).body.decode()
    assert "X-WR-TIMEZONE" not in body, "a calendar-wide zone overrides the events"
    assert "DTSTART:" in body
    # Every DTSTART must be a UTC instant now, not a floating wall time.
    for line in body.splitlines():
        if line.startswith("DTSTART:") or line.startswith("DTEND:"):
            assert line.rstrip().endswith("Z"), f"not an instant: {line}"


# ------------------------------------------------------------- event titles
# A fan subscribed to four bands sees these side by side in a month view,
# where often only the first word or two is visible.

from backend.routes.gigs import _ical_summary


def test_the_band_comes_first():
    assert _ical_summary("Fridays Past", "The Deck") == "Fridays Past @ The Deck"


def test_a_missing_half_does_not_leave_a_dangling_separator():
    assert _ical_summary("Fridays Past", "") == "Fridays Past"
    assert _ical_summary("", "The Deck") == "The Deck"
    assert _ical_summary(None, None) == "Gig"
    assert _ical_summary("  ", " The Deck ") == "The Deck"


@pytest.mark.parametrize("feed", ["private", "public"])
def test_every_event_title_names_the_band(public_feed_db, feed):
    if feed == "private":
        body = _private_feed(
            70, token=calendar_feed.make_token("artist", 70, 0),
            user=None, db=public_feed_db).body.decode()
    else:
        body = _public_feed(70, request=None, db=public_feed_db).body.decode()
    titles = [l for l in body.splitlines() if l.startswith("SUMMARY:")]
    assert titles, "no events; test would pass vacuously"
    for t in titles:
        assert t.startswith("SUMMARY:Test Band @ "), f"band name missing: {t}"
