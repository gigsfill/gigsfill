"""Venue-fired gig reminders, and the artist's way out.

The thing most worth protecting here is that a decline is honoured
*everywhere*. The manual reminder, the scheduler's 4w/2w/1w windows and
the daily digest each build their recipient list separately, so a decline
that only one of them respects would leave the artist still getting mail
from the other two — and a "stop emailing me about this" button that
doesn't is worse than no button.
"""
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.services import gig_reminders as GR


@pytest.fixture
def rdb(db):
    """The two tables this feature owns, plus the handful it reads."""
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS gig_artist_declines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL, artist_id INTEGER NOT NULL,
            user_id INTEGER, source TEXT DEFAULT 'email',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(gig_id, artist_id))"""))
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS gig_reminder_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL, venue_id INTEGER NOT NULL,
            user_id INTEGER, audience TEXT, source TEXT DEFAULT 'manual',
            recipient_count INTEGER DEFAULT 0,
            sent_at DATETIME DEFAULT CURRENT_TIMESTAMP)"""))
    db.commit()
    return db


# ── declines ───────────────────────────────────────────────────────────

def test_decline_is_recorded_and_idempotent(rdb):
    GR.record_decline(rdb, 1, 7, user_id=3)
    GR.record_decline(rdb, 1, 7, user_id=3)
    assert GR.has_declined(rdb, 1, 7)
    assert GR.decline_count(rdb, 1) == 1


def test_decline_is_per_gig_not_per_artist(rdb):
    """The whole point: saying no to one Tuesday must not cost the artist
    every other gig at that venue."""
    GR.record_decline(rdb, 1, 7)
    assert GR.has_declined(rdb, 1, 7)
    assert not GR.has_declined(rdb, 2, 7)


def test_decline_can_be_undone(rdb):
    GR.record_decline(rdb, 1, 7)
    GR.clear_decline(rdb, 1, 7)
    assert not GR.has_declined(rdb, 1, 7)
    assert GR.decline_count(rdb, 1) == 0


def test_decline_count_is_per_gig(rdb):
    for aid in (5, 6, 7):
        GR.record_decline(rdb, 1, aid)
    GR.record_decline(rdb, 2, 5)
    assert GR.decline_count(rdb, 1) == 3
    assert GR.decline_count(rdb, 2) == 1


# ── the exclusion fragment the blasts splice in ────────────────────────

def test_exclusion_sql_filters_declined_artists(rdb):
    """`DECLINE_EXCLUSION_SQL` is pasted into the recipient queries in
    routes/gigs.py. If its shape ever drifts from the table, every blast
    silently stops excluding anyone."""
    rdb.execute(text("CREATE TABLE IF NOT EXISTS _a (id INTEGER PRIMARY KEY)"))
    for i in (1, 2, 3):
        rdb.execute(text("INSERT INTO _a (id) VALUES (:i)"), {"i": i})
    GR.record_decline(rdb, 99, 2)
    rows = rdb.execute(
        text("SELECT a.id FROM _a a WHERE 1=1" + GR.DECLINE_EXCLUSION_SQL),
        {"gid": 99}).fetchall()
    assert [r[0] for r in rows] == [1, 3]


# ── cooldown ───────────────────────────────────────────────────────────

def test_cooldown_open_before_any_send(rdb):
    state = GR.cooldown_state(rdb, 1)
    assert state["preferred"]["allowed"] and state["radius"]["allowed"]


def test_cooldown_closes_after_a_send(rdb):
    GR.log_send(rdb, 1, 2, 3, "both", 5)
    state = GR.cooldown_state(rdb, 1)
    assert not state["preferred"]["allowed"]
    assert not state["radius"]["allowed"]


def test_preferred_reopens_before_radius(rdb):
    """Preferred artists have a relationship with the venue; everyone in
    range does not. A venue that has already asked the whole town needs to
    change the offer, not repeat it."""
    assert GR.RADIUS_COOLDOWN_HOURS > GR.PREFERRED_COOLDOWN_HOURS
    old = datetime.utcnow() - timedelta(hours=GR.PREFERRED_COOLDOWN_HOURS + 1)
    rdb.execute(text("""INSERT INTO gig_reminder_log
        (gig_id, venue_id, audience, sent_at) VALUES (1, 2, 'both', :t)"""),
        {"t": old.strftime("%Y-%m-%d %H:%M:%S")})
    rdb.commit()
    state = GR.cooldown_state(rdb, 1)
    assert state["preferred"]["allowed"]
    assert not state["radius"]["allowed"]


def test_cooldown_is_per_gig(rdb):
    GR.log_send(rdb, 1, 2, 3, "both", 5)
    assert GR.cooldown_state(rdb, 2)["preferred"]["allowed"]


def test_audience_both_cools_down_each_audience(rdb):
    """A send logged as 'both' must stop a follow-up aimed at either one,
    or the cap is trivially dodged by alternating the checkboxes."""
    GR.log_send(rdb, 1, 2, 3, "both", 5)
    for aud in ("preferred", "radius"):
        assert not GR.cooldown_state(rdb, 1)[aud]["allowed"]


# ── response tokens ────────────────────────────────────────────────────

def test_response_token_round_trip():
    tok = GR.sign_response_token(12, 34, 56)
    assert GR.read_response_token(tok) == {"g": 12, "a": 34, "u": 56}


def test_response_token_rejects_tampering():
    tok = GR.sign_response_token(12, 34, 56)
    with pytest.raises(Exception):
        GR.read_response_token(tok[:-4] + "aaaa")


def test_response_token_is_not_guessable_from_ids():
    """Two different artists on the same gig must not share a link, or one
    artist could decline on another's behalf."""
    assert GR.sign_response_token(1, 2, 3) != GR.sign_response_token(1, 4, 3)


# ── unsubscribe on the hand-built blast mail ───────────────────────────

def test_blast_mail_carries_one_click_unsubscribe():
    """The blasts assemble their own MIME and hand it to `_smtp_send`,
    bypassing EmailService — which was the only place adding the header.
    Gmail and Yahoo have required one-click unsubscribe from bulk senders
    since Feb 2024, and the penalty lands on the sending domain, which
    also carries contracts and payout notices.
    """
    from email.mime.multipart import MIMEMultipart
    from backend.email_service import decorate_unsubscribe
    msg = MIMEMultipart("alternative")
    body = decorate_unsubscribe(msg, "<html><body>hi</body></html>", 42,
                                "venue_gig_reminder", "noreply@gigsfill.com",
                                "https://gigsfill.com")
    assert msg["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert "https://gigsfill.com/api/unsubscribe/" in msg["List-Unsubscribe"]
    assert "/api/unsubscribe/" in body          # visible footer link too


def test_unsubscribe_decoration_never_raises_without_a_user():
    """Operational mail passes no user; it must send regardless."""
    from email.mime.multipart import MIMEMultipart
    from backend.email_service import decorate_unsubscribe
    msg = MIMEMultipart("alternative")
    body = decorate_unsubscribe(msg, "<p>x</p>", None, None, "a@b.com")
    assert body == "<p>x</p>"


# ── cancellation blasts share the budget ───────────────────────────────

def test_cancellation_blast_allowed_when_never_sent(rdb):
    assert GR.cancellation_blast_allowed(rdb, 1)


def test_second_cancellation_blast_is_held_off(rdb):
    """`fire_cancelled_gig_blast` had no pre-send check at all, so two
    artists dropping off the same Saturday meant two identical blasts to
    the same list within the hour."""
    GR.log_send(rdb, 1, 2, None, "both", 9, source="cancellation")
    assert not GR.cancellation_blast_allowed(rdb, 1)


def test_cancellation_blast_reopens_after_the_cooldown(rdb):
    """A gig that re-opens weeks later is genuine news — this is a
    cooldown, not the once-ever key the other gig_email_log rows use."""
    old = datetime.utcnow() - timedelta(hours=GR.CANCELLATION_COOLDOWN_HOURS + 1)
    rdb.execute(text("""INSERT INTO gig_reminder_log
        (gig_id, venue_id, audience, source, sent_at)
        VALUES (1, 2, 'both', 'cancellation', :t)"""),
        {"t": old.strftime("%Y-%m-%d %H:%M:%S")})
    rdb.commit()
    assert GR.cancellation_blast_allowed(rdb, 1)


def test_manual_reminder_never_blocks_a_cancellation_blast(rdb):
    """News must not be suppressed by a nudge. A venue nudging on Monday
    cannot stop artists being told on Tuesday that a slot opened up."""
    GR.log_send(rdb, 1, 2, 3, "both", 4, source="manual")
    assert GR.cancellation_blast_allowed(rdb, 1)


def test_cancellation_blast_does_block_a_manual_reminder(rdb):
    """...but the reverse holds: those artists were just emailed about
    this gig, so a nudge on top of it is noise."""
    GR.log_send(rdb, 1, 2, None, "both", 9, source="cancellation")
    state = GR.cooldown_state(rdb, 1)
    assert not state["preferred"]["allowed"]
    assert state["preferred"]["last_source"] == "cancellation"


# ── a gig nobody ever booked ───────────────────────────────────────────

def _past_gig_db(db):
    db.execute(text("""CREATE TABLE IF NOT EXISTS _tz_venues (
        id INTEGER PRIMARY KEY, state TEXT)"""))
    db.commit()
    return db


def test_is_past_blocks_a_date_already_gone(rdb):
    """A gig nobody booked keeps `status='open'` until the scheduler
    prunes it two days after the date. Status alone therefore cannot
    decide whether anything may still be sent about it — without a date
    check a venue could email every artist in town asking them to play a
    night that has already happened."""
    from backend.routes.gig_reminders import _is_past
    from datetime import date, timedelta
    yesterday = (date.today() - timedelta(days=2)).isoformat()
    assert _is_past(rdb, {"date": yesterday, "venue_id": 1})


def test_is_past_allows_tonight(rdb):
    """A gig that starts in three hours is still very much worth
    filling, so the check is date-level, not time-level."""
    from backend.routes.gig_reminders import _is_past
    from datetime import date
    assert not _is_past(rdb, {"date": date.today().isoformat(), "venue_id": 1})


def test_is_past_allows_the_future(rdb):
    from backend.routes.gig_reminders import _is_past
    from datetime import date, timedelta
    assert not _is_past(rdb, {"date": (date.today() + timedelta(days=9)).isoformat(),
                              "venue_id": 1})


def test_is_past_tolerates_a_missing_or_broken_date(rdb):
    """Never block a send because a date failed to parse — that turns a
    formatting problem into a silent outage."""
    from backend.routes.gig_reminders import _is_past
    assert not _is_past(rdb, {"date": None, "venue_id": 1})
    assert not _is_past(rdb, {"date": "not-a-date", "venue_id": 1})
