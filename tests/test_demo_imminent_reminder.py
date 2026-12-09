"""Admin "demo starts soon" reminder (2026-10-07).

Lives on the scheduler's 10-minute loop rather than the hourly email run,
because an hourly cadence cannot place an email 30 minutes before anything.
These tests pin the window edges and the fire-once behavior; everything
here turns on arithmetic against `scheduled_at`, which is naive Pacific.
"""

import sqlite3
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from backend.routes import demo_requests as dr

PACIFIC = ZoneInfo("America/Los_Angeles")


@pytest.fixture
def cur(monkeypatch):
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE demo_requests (
        id INTEGER PRIMARY KEY, name TEXT, email TEXT, phone TEXT,
        entity_name TEXT, city TEXT, state TEXT, status TEXT,
        scheduled_at TEXT, meeting_url TEXT, admin_30m_reminder_sent_at TEXT)""")
    c.execute("""CREATE TABLE platform_settings (
        setting_key TEXT PRIMARY KEY, setting_value TEXT)""")
    c.executemany("INSERT INTO platform_settings VALUES (?,?)", [
        ("admin_alert_email", "admin@gigsfill.com"),
        ("demo_meeting_url", "https://teams.live.com/meet/123?p=abc"),
        ("site_url", "https://gigsfill.com"),
    ])
    c.commit()

    sent = []
    monkeypatch.setattr(dr, "_send_email_via_smtp",
                        lambda smtp, to, subj, html, **kw: sent.append((to, subj, html)))
    import backend.scheduler as sched
    monkeypatch.setattr(sched, "get_smtp_settings", lambda cursor: {"host": "x"})
    # sqlite3.Connection rejects attribute assignment, so hand back a small
    # holder that proxies the bits the tests use.
    class _Harness:
        def __init__(self, conn, sent):
            self.conn, self.sent = conn, sent
        def execute(self, *a): return self.conn.execute(*a)
        def executemany(self, *a): return self.conn.executemany(*a)
        def commit(self): return self.conn.commit()
        def cursor(self): return self.conn.cursor()
    return _Harness(c, sent)


def _schedule(c, minutes_from_now, req_id=1, **over):
    when = datetime.now(PACIFIC) + timedelta(minutes=minutes_from_now)
    c.execute("INSERT INTO demo_requests (id, name, email, status, scheduled_at) "
              "VALUES (?,?,?,?,?)",
              (req_id, over.get("name", "Johnny"), "j@example.com", "scheduled",
               when.strftime("%Y-%m-%dT%H:%M:%S")))
    c.commit()


@pytest.mark.parametrize("minutes,should_fire", [
    (5,   True),    # imminent
    (25,  True),    # the usual case
    (34,  True),    # just inside the window
    (45,  False),   # too early — a later tick gets it
    (90,  False),
    (-5,  False),   # already started; "starting soon" would be worse than silence
    (-60, False),
])
def test_only_demos_inside_the_window_fire(cur, minutes, should_fire):
    _schedule(cur, minutes)
    n = dr.send_admin_imminent_demo_reminders(cur.cursor())
    assert n == (1 if should_fire else 0), f"{minutes} min out"
    assert len(cur.sent) == (1 if should_fire else 0)


def test_it_fires_once_and_then_stays_quiet(cur):
    _schedule(cur, 20)
    assert dr.send_admin_imminent_demo_reminders(cur.cursor()) == 1
    assert dr.send_admin_imminent_demo_reminders(cur.cursor()) == 0
    assert len(cur.sent) == 1


def test_a_failed_send_is_retried_on_the_next_tick(cur, monkeypatch):
    """Better a late reminder than none. It can only repeat while still
    ahead of the start, so this cannot spam after the fact."""
    _schedule(cur, 25)
    def boom(*a, **k):
        raise RuntimeError("smtp down")
    monkeypatch.setattr(dr, "_send_email_via_smtp", boom)
    assert dr.send_admin_imminent_demo_reminders(cur.cursor()) == 0
    stamp = cur.execute("SELECT admin_30m_reminder_sent_at FROM demo_requests "
                        "WHERE id=1").fetchone()[0]
    assert stamp is None, "a failed send must not be stamped as delivered"
    monkeypatch.setattr(dr, "_send_email_via_smtp",
                        lambda smtp, to, subj, html, **kw: cur.sent.append((to, subj, html)))
    assert dr.send_admin_imminent_demo_reminders(cur.cursor()) == 1


def test_unscheduled_demos_are_ignored(cur):
    _schedule(cur, 20)
    cur.execute("UPDATE demo_requests SET status='pending'")
    cur.commit()
    assert dr.send_admin_imminent_demo_reminders(cur.cursor()) == 0


def test_the_email_carries_the_join_link_and_the_countdown(cur):
    _schedule(cur, 25)
    dr.send_admin_imminent_demo_reminders(cur.cursor())
    to, subj, html = cur.sent[0]
    assert to == "admin@gigsfill.com"
    assert "Demo in" in subj and "Johnny" in subj
    assert "teams.live.com/meet/123" in html
    # Label changed 2026-10-07 when the organiser got an app-vs-browser pair.
    assert "Join in browser" in html


def test_a_per_demo_url_beats_the_platform_default(cur):
    _schedule(cur, 20)
    cur.execute("UPDATE demo_requests SET meeting_url='https://zoom.us/j/999'")
    cur.commit()
    dr.send_admin_imminent_demo_reminders(cur.cursor())
    assert "zoom.us/j/999" in cur.sent[0][2]


def test_a_missing_link_says_so_rather_than_sending_a_dead_button(cur):
    _schedule(cur, 20)
    cur.execute("DELETE FROM platform_settings WHERE setting_key='demo_meeting_url'")
    cur.commit()
    dr.send_admin_imminent_demo_reminders(cur.cursor())
    assert "No meeting link is set" in cur.sent[0][2]


def test_the_morning_of_stamp_is_untouched(cur):
    """Two different reminders; one must not suppress the other."""
    _schedule(cur, 20)
    dr.send_admin_imminent_demo_reminders(cur.cursor())
    cols = [r[1] for r in cur.execute("PRAGMA table_info(demo_requests)")]
    assert "admin_30m_reminder_sent_at" in cols
    row = cur.execute("SELECT admin_30m_reminder_sent_at FROM demo_requests WHERE id=1").fetchone()
    assert row[0] is not None


# ----------------------------------------------- organiser's Teams handoff

def test_the_admin_email_offers_both_the_app_and_the_browser(cur):
    _schedule(cur, 25)
    dr.send_admin_imminent_demo_reminders(cur.cursor())
    html = cur.sent[0][2]
    assert "msteams://teams.live.com/meet/123?p=abc" in html, "no app handoff"
    assert "https://teams.live.com/meet/123?p=abc" in html, "browser link must survive"
    assert "Open in Teams app" in html and "Join in browser" in html


def test_a_non_teams_link_gets_no_scheme_button(cur):
    """A dead msteams: button on a Zoom meeting would be pure confusion."""
    _schedule(cur, 25)
    cur.execute("UPDATE demo_requests SET meeting_url='https://zoom.us/j/999'")
    cur.commit()
    dr.send_admin_imminent_demo_reminders(cur.cursor())
    html = cur.sent[0][2]
    assert "msteams://" not in html
    assert "zoom.us/j/999" in html


@pytest.mark.parametrize("url,expected", [
    ("https://teams.live.com/meet/1?p=a", "msteams://teams.live.com/meet/1?p=a"),
    ("https://teams.microsoft.com/l/meetup-join/x", "msteams://teams.microsoft.com/l/meetup-join/x"),
    ("https://zoom.us/j/1", ""),
    ("https://meet.google.com/abc", ""),
    ("", ""),
    (None, ""),
])
def test_app_link_only_built_for_teams(url, expected):
    assert dr._teams_app_link(url) == expected


# ------------------------------------- the join panel on a non-Teams link

def test_the_support_line_is_not_a_teams_feature():
    """2026-12-09: the platform moved to Google Meet, because Microsoft
    does not support joining a Teams meeting from ANY mobile browser --
    the link sends a phone to "Get Teams" with no way to continue, so a
    prospect tapping their invite met an app install instead of a demo.

    Everything Teams-specific in the panel is correctly gated and stays
    gated. `trouble_line` was gated with it and should not have been: a
    Meet confirmation carried a Join button and no way to say it had not
    worked."""
    meet = dr._fmt_meeting_line("https://meet.google.com/abc-defg-hij")
    assert "Join the demo" in meet
    assert "support@gigsfill.com" in meet, "no way to report a bad link"
    # ...and none of the Teams apparatus leaks onto it
    assert "iPhone / iPad" not in meet, "the Teams app nudge is Teams-only"
    assert "Passcode" not in meet
    assert "msteams://" not in meet
    assert "apps.apple.com" not in meet


def test_a_teams_link_keeps_everything_it_had():
    """The gate is on the URL, not on the era: paste a Teams link and the
    app nudge, the manual Meeting ID and the support line all come back."""
    teams = dr._fmt_meeting_line("https://teams.live.com/meet/9378123?p=AbC123")
    for want in ("Join the demo", "Passcode", "9378123", "AbC123",
                 "iPhone / iPad", "apps.apple.com", "support@gigsfill.com"):
        assert want in teams, want


def test_no_url_is_still_no_panel():
    """Empty is the production state of `demo_meeting_url` now, so this
    is the common path rather than an edge case -- the callers promise the
    link separately and the panel must not render as an empty box."""
    assert dr._fmt_meeting_line("") == ""
    assert dr._fmt_meeting_line(None) == ""
