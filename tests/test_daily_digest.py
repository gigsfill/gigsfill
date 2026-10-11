"""The morning digest (2026-10-11).

The numbers were only ever seen when someone remembered to open the
Analytics tab — a visitor who searched Wenonah, found nothing and left was
found days later by scrolling a panel, long after anything could be done.

Two properties matter more than the formatting: a quiet day must stay
silent, and the founder's own browsing must never appear in it.
"""

import sqlite3

import pytest

from backend.services import daily_digest as dd


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.execute("""
        CREATE TABLE public_activity (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT, event_data TEXT, city TEXT, state TEXT,
            session_id TEXT, is_internal INTEGER DEFAULT 0,
            geo_city TEXT, geo_region TEXT,
            created_at TEXT DEFAULT (datetime('now')))""")
    c.execute("CREATE TABLE demo_requests (id INTEGER PRIMARY KEY, created_at TEXT)")
    c.execute("""CREATE TABLE coverage_requests (
            id INTEGER PRIMARY KEY, email TEXT, city TEXT, state TEXT, role TEXT,
            created_at TEXT DEFAULT (datetime('now')))""")
    c.execute("""CREATE TABLE venue_prospects (
            id INTEGER PRIMARY KEY, name TEXT, city TEXT, phone TEXT, email TEXT,
            source TEXT, created_at TEXT DEFAULT (datetime('now')))""")
    return c


def _hit(c, event_type="page_view", city=None, session="s1", internal=0):
    c.execute("INSERT INTO public_activity (event_type, city, session_id, is_internal) "
              "VALUES (?,?,?,?)", (event_type, city, session, internal))
    c.commit()


def test_a_quiet_day_sends_nothing(conn):
    """A daily email that says zero trains you to stop opening it, and then
    the one that matters goes unread with the rest."""
    assert dd.has_anything(dd.gather(conn)) is False


def test_a_visit_is_enough_to_send(conn):
    _hit(conn)
    assert dd.has_anything(dd.gather(conn)) is True


def test_my_own_browsing_is_never_counted(conn):
    """The whole reason internal traffic is marked rather than discarded."""
    _hit(conn, internal=1, session="mine")
    _hit(conn, event_type="empty_results", city="Thousand Oaks", internal=1, session="mine")
    d = dd.gather(conn)
    assert d["visits"] == 0
    assert d["empty_searches"] == []
    assert dd.has_anything(d) is False


def test_empty_searches_are_grouped_and_ranked(conn):
    for _ in range(3):
        _hit(conn, "empty_results", city="Ojai", session="a")
    _hit(conn, "empty_results", city="Camarillo", session="b")
    d = dd.gather(conn)
    assert [(r["city"], r["n"]) for r in d["empty_searches"]] == [("Ojai", 3), ("Camarillo", 1)]


def test_an_inbound_venue_lead_leads_the_subject(conn):
    """A venue raising its hand is the one thing that should pull the email
    open from the subject line alone."""
    conn.execute("INSERT INTO venue_prospects (name, city, phone, source) "
                 "VALUES ('The Deck', 'Ojai', '805', 'inbound')")
    conn.commit()
    d = dd.gather(conn)
    assert len(d["leads"]) == 1
    assert dd.has_anything(d) is True
    html = dd.build_html(d)
    assert "The Deck" in html and "raised its hand" in html


def test_the_html_names_the_town_that_came_up_empty(conn):
    for _ in range(2):
        _hit(conn, "empty_results", city="Wenonah", session="w")
    html = dd.build_html(dd.gather(conn))
    assert "Wenonah" in html
    assert "found nothing" in html


def test_a_missing_table_doesnt_break_the_digest(conn):
    """These tables arrived at different times; an older database must
    still get an email rather than an exception."""
    conn.execute("DROP TABLE coverage_requests")
    conn.commit()
    _hit(conn)
    d = dd.gather(conn)
    assert d["notify"] == []
    assert dd.has_anything(d) is True
