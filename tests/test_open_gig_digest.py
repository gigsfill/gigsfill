"""
Tests for the open-gig daily digest pipeline.

Detection (process_open_gig_notifications) lives in scheduler.py and
talks to the raw sqlite3 connection — we don't exercise that directly
here. Instead we test the helpers in services/open_gig_digest.py
against an in-memory sqlite raw connection that mirrors the production
schema we just shipped.
"""
import sqlite3
import pytest


@pytest.fixture
def raw_conn():
    """Raw sqlite3 connection mirroring just the tables the digest
    helpers touch. The dict-style cursor used by the helpers needs the
    columns we reference here.
    """
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.executescript("""
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            email TEXT
        );
        CREATE TABLE artists (
            id INTEGER PRIMARY KEY,
            user_id INTEGER,
            name TEXT,
            state TEXT
        );
        CREATE TABLE venues (
            id INTEGER PRIMARY KEY,
            venue_name TEXT,
            city TEXT,
            state TEXT,
            latitude REAL,
            longitude REAL
        );
        CREATE TABLE gigs (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER,
            date TEXT,
            start_time TEXT,
            end_time TEXT,
            pay REAL,
            status TEXT,
            title TEXT,
            artist_type TEXT,
            band_formats TEXT,
            styles TEXT,
            is_multi_slot INTEGER DEFAULT 0
        );
        CREATE TABLE gig_slots (
            id INTEGER PRIMARY KEY,
            gig_id INTEGER,
            status TEXT
        );
        CREATE TABLE platform_settings (
            setting_key TEXT PRIMARY KEY,
            setting_value TEXT
        );
        CREATE TABLE artist_email_digest_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            gig_id INTEGER NOT NULL,
            venue_id INTEGER NOT NULL,
            notification_key TEXT NOT NULL,
            via_radius INTEGER DEFAULT 0,
            queued_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            sent_at DATETIME,
            UNIQUE(user_id, gig_id, notification_key)
        );

        INSERT INTO platform_settings VALUES
            ('platform_timezone', 'America/Los_Angeles'),
            ('open_gig_daily_digest_enabled', 'true'),
            ('open_gig_daily_digest_hour', '9');
        INSERT INTO users VALUES (101, 'artist@test.com');
        INSERT INTO artists VALUES (10, 101, 'Test Band', 'CA');
        INSERT INTO venues VALUES (1, '14 Cannons', 'Marina del Rey', 'CA', 33.9806, -118.4517);
        INSERT INTO venues VALUES (2, 'The Echo', 'Los Angeles', 'CA', 34.0786, -118.2603);
        INSERT INTO gigs VALUES (501, 1, '2026-07-15', '20:00', '23:00', 200, 'open', '', 'Live Band', '', '', 0);
        INSERT INTO gigs VALUES (502, 1, '2026-07-16', '20:00', '23:00', 200, 'open', '', 'Live Band', '', '', 0);
        INSERT INTO gigs VALUES (503, 2, '2026-06-20', '20:00', '23:00', 300, 'open', '', 'Live Band', '', '', 0);
    """)
    conn.commit()
    yield conn
    conn.close()


# ─── enqueue idempotency ───


def test_enqueue_inserts_first_time(raw_conn):
    from backend.services.open_gig_digest import enqueue_open_gig_for_artist
    c = raw_conn.cursor()
    assert enqueue_open_gig_for_artist(
        c, user_id=101, artist_id=10, gig_id=501, venue_id=1,
        notification_key='open_gig_1w'
    ) is True
    n = c.execute("SELECT COUNT(*) FROM artist_email_digest_queue").fetchone()[0]
    assert n == 1


def test_enqueue_is_idempotent_on_same_key(raw_conn):
    from backend.services.open_gig_digest import enqueue_open_gig_for_artist
    c = raw_conn.cursor()
    enqueue_open_gig_for_artist(c, user_id=101, artist_id=10, gig_id=501, venue_id=1, notification_key='open_gig_1w')
    # Same triple again → False (no insert) but no exception.
    assert enqueue_open_gig_for_artist(
        c, user_id=101, artist_id=10, gig_id=501, venue_id=1,
        notification_key='open_gig_1w'
    ) is False
    n = c.execute("SELECT COUNT(*) FROM artist_email_digest_queue").fetchone()[0]
    assert n == 1


def test_enqueue_separate_keys_allowed(raw_conn):
    """Same artist + gig but a DIFFERENT notification_key is a separate
    queue row (so a gig can be queued under 4w AND later 1w if both
    windows trigger before the digest fires)."""
    from backend.services.open_gig_digest import enqueue_open_gig_for_artist
    c = raw_conn.cursor()
    enqueue_open_gig_for_artist(c, user_id=101, artist_id=10, gig_id=501, venue_id=1, notification_key='open_gig_4w')
    enqueue_open_gig_for_artist(c, user_id=101, artist_id=10, gig_id=501, venue_id=1, notification_key='open_gig_1w')
    n = c.execute("SELECT COUNT(*) FROM artist_email_digest_queue").fetchone()[0]
    assert n == 2


def test_via_radius_flag_persists(raw_conn):
    from backend.services.open_gig_digest import enqueue_open_gig_for_artist
    c = raw_conn.cursor()
    enqueue_open_gig_for_artist(
        c, user_id=101, artist_id=10, gig_id=501, venue_id=1,
        notification_key='open_gig_1w', via_radius=True
    )
    row = c.execute("SELECT via_radius FROM artist_email_digest_queue").fetchone()
    assert row["via_radius"] == 1


# ─── the live renderer's two copy decisions ───

# The four tests that stood here until 2026-12-05 drove
# `_render_digest_email`, the LEGACY grouped renderer, which was deleted
# that day: it had not been on the send path since 2026-08-24. Three of
# them pinned shapes only that renderer ever had -- the "N Open Gigs at
# M Venues" subject (the live one says "N Open + M Bookings"), and the
# "For <act>" per-artist section headers -- and one of those shapes was
# itself a bug, since the multi-artist arm set `by_venue = {}` and then
# counted it, so every multi-act user was told "0 Venues". A test that
# pins a deleted renderer's buggy subject line is pinning the bug, so
# they went with the function rather than being repointed.
#
# The fourth asserted an ABSENCE that is a real decision, so it is kept
# here against the live renderer, with the emoji half added: the module
# docstring claimed BOTH a "in your area" badge and a 🚨 urgency prefix
# until the same day, and neither has ever been in the live email.


def _live_row(**over):
    """One open-gig row in the shape `_render_digest_email_live` reads."""
    row = {
        "date": "2026-07-15", "venue_name": "14 Cannons",
        "city": "Thousand Oaks", "state": "CA",
        "gig_id": 501, "venue_id": 1, "artist_id": 10,
        "urgent_36h": True, "via_radius": True, "slots": [],
    }
    row.update(over)
    return row


def test_the_live_digest_badges_neither_radius_nor_an_emoji():
    """Two documented copy decisions, on the renderer that really sends.

    `via_radius` is the flag that used to draw "in your area" (dropped
    2026-06-19 as confusing -- a radius gig reads like a preferred one),
    and `urgent_36h` is the one that used to draw 🚨. Both flags are set
    TRUE on the row here, so the assertions are about what the renderer
    does with them rather than about a row that never reached the code:
    the urgency text must be present, proving the flag was read.
    """
    from backend.services.open_gig_digest import _render_digest_email_live
    _subj, body = _render_digest_email_live(
        salutation="Test Band", rows=[_live_row()])
    # The flag was read -- without this the two absences below are
    # vacuous, since an unrendered row cannot badge anything.
    assert "Less Than 36 Hours!" in body
    assert "\U0001F6A8" not in body          # no 🚨 prefix
    assert "in your area" not in body.lower()
    assert "14 Cannons" in body


# ─── send loop staleness check ───


def test_stale_gigs_get_marked_sent_without_email(raw_conn, monkeypatch):
    """If a gig was booked between enqueue and digest send, we mark the
    queue row sent_at so it drops out — but don't include it in the
    rendered email (and if there are no live rows, no email goes)."""
    from backend.services import open_gig_digest as ogd
    c = raw_conn.cursor()
    ogd.enqueue_open_gig_for_artist(c, user_id=101, artist_id=10, gig_id=501, venue_id=1, notification_key='open_gig_1w')
    # Book gig 501 after enqueue
    c.execute("UPDATE gigs SET status='booked' WHERE id=501")
    rows = ogd._fetch_user_queue(c, 101)
    assert rows[0]["status"] == "booked"
    # Marking stale and pruning leaves the queue empty in unsent.
    ogd._mark_queue_rows_sent(c, [rows[0]["queue_id"]])
    unsent = c.execute("SELECT COUNT(*) FROM artist_email_digest_queue WHERE sent_at IS NULL").fetchone()[0]
    assert unsent == 0


# ─── prune ───


def test_prune_drops_only_old_sent_rows(raw_conn):
    from backend.services.open_gig_digest import prune_old_queue_rows
    c = raw_conn.cursor()
    # Three rows: sent yesterday, sent 60 days ago, never sent
    c.executescript("""
        INSERT INTO artist_email_digest_queue (user_id, artist_id, gig_id, venue_id, notification_key, sent_at)
        VALUES (101, 10, 501, 1, 'open_gig_1w', datetime('now', '-1 day'));
        INSERT INTO artist_email_digest_queue (user_id, artist_id, gig_id, venue_id, notification_key, sent_at)
        VALUES (101, 10, 502, 1, 'open_gig_1w', datetime('now', '-60 days'));
        INSERT INTO artist_email_digest_queue (user_id, artist_id, gig_id, venue_id, notification_key, sent_at)
        VALUES (101, 10, 503, 2, 'open_gig_36h', NULL);
    """)
    pruned = prune_old_queue_rows(c, days=30)
    assert pruned == 1
    remaining_ids = [r[0] for r in c.execute("SELECT gig_id FROM artist_email_digest_queue ORDER BY gig_id").fetchall()]
    assert remaining_ids == [501, 503]
