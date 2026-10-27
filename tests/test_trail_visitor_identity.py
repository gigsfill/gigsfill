"""The trail panel names the account behind a visit.

Before this, a visit read as "~Frederick, OK · Charter · Safari / iPhone" —
unreadable when the visitor is a signed-up artist looking at his own page,
which is the case worth knowing about. Two signals name them, and these
tests pin the difference between the two, because conflating them would put
a confident name on a guess.
"""
import sqlite3
import pytest

from backend.routes.analytics import _visitor_identifier
from backend.services import traffic_trails


@pytest.fixture
def db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT,
                            first_name TEXT, last_name TEXT, is_admin TEXT);
        CREATE TABLE login_events (id INTEGER PRIMARY KEY, user_id INTEGER,
                                   email TEXT, ip_hash TEXT, created_at TEXT);
        INSERT INTO users VALUES
            (54, 'rozy@example.com',  'Rozy',  'Sutherland', 'false'),
            (1,  'john@example.com',  'John',  'Carta',      'true'),
            (47, 'wolfe@demo.test',   'Wolfe', 'Canyon',     'false');
    """)
    return conn


def _row(**kw):
    base = dict(event_type="page_view", event_data=None, city=None, state=None,
                created_at="2026-10-25 23:48:00", ip_hash="ipA",
                session_id="sessA", user_agent="Mozilla/5.0 (iPhone) Safari",
                referrer=None, user_id=None, geo_city=None, geo_region=None,
                geo_country=None, geo_country_code=None, net_org=None)
    base.update(kw)
    return base


def _trails(db, rows, group_key="ip_hash"):
    cur = db.cursor()
    return traffic_trails.build_trails(
        rows, group_key, _visitor_identifier(cur, rows))


def test_user_id_on_the_row_names_the_account_outright(db):
    """A signed-in visit carries its own account: a fact, not an inference."""
    t = _trails(db, [_row(user_id=54)])[0]
    assert t["visitor"]["name"] == "Rozy Sutherland"
    assert t["visitor"]["email"] == "rozy@example.com"
    assert t["visitor"]["how"] == "signed_in"


def test_login_from_the_same_address_is_marked_as_a_guess(db):
    """No account on the events, but someone logged in from this address.

    This is how every row written before the `user_id` column gets a name —
    including the Frederick, OK visitor. It must never claim to be certain:
    a household or an office shares one address.
    """
    db.execute("INSERT INTO login_events (user_id, ip_hash, created_at) "
               "VALUES (54, 'ipA', '2026-10-25 23:47:52')")
    t = _trails(db, [_row(user_id=None)])[0]
    assert t["visitor"]["name"] == "Rozy Sutherland"
    assert t["visitor"]["how"] == "same_device"
    assert t["visitor"]["login_at"] == "2026-10-25 23:47:52"


def test_an_account_on_the_row_beats_a_login_on_the_address(db):
    """When both signals exist and disagree, the request's own session wins."""
    db.execute("INSERT INTO login_events (user_id, ip_hash, created_at) "
               "VALUES (47, 'ipA', '2026-10-25 23:47:00')")
    t = _trails(db, [_row(user_id=54)])[0]
    assert t["visitor"]["name"] == "Rozy Sutherland"
    assert t["visitor"]["how"] == "signed_in"


def test_two_accounts_on_one_address_picks_the_nearest_login_in_time(db):
    """The founder signs in as himself and as a demo venue from one address.

    Picking arbitrarily put a demo venue's name on his own browsing. The
    latest login at or before the visit's last event is the right answer.
    """
    db.executemany(
        "INSERT INTO login_events (user_id, ip_hash, created_at) VALUES (?,?,?)",
        [(47, "ipA", "2026-10-20 15:56:43"),
         (1,  "ipA", "2026-10-20 16:04:08")])
    t = _trails(db, [_row(created_at="2026-10-20 18:00:00")])[0]
    assert t["visitor"]["name"] == "John Carta"
    assert t["visitor"]["is_admin"] is True


def test_a_login_after_the_visit_does_not_name_it(db):
    """Someone else signing in later says nothing about who browsed earlier."""
    db.execute("INSERT INTO login_events (user_id, ip_hash, created_at) "
               "VALUES (1, 'ipA', '2026-10-26 09:00:00')")
    t = _trails(db, [_row(created_at="2026-10-20 10:00:00")])[0]
    assert t["visitor"] is None


def test_anonymous_traffic_stays_anonymous(db):
    """No account, no login from the address: the field is present and None.

    Present-and-None rather than absent, so the UI never tests for the key.
    """
    t = _trails(db, [_row()])[0]
    assert "visitor" in t
    assert t["visitor"] is None


def test_a_shared_browser_reports_the_second_account_too(db):
    """Two accounts signed in on one trail is worth seeing, not hiding."""
    rows = [_row(user_id=54, created_at="2026-10-25 23:48:00"),
            _row(user_id=1,  created_at="2026-10-25 23:49:00")]
    t = _trails(db, rows)[0]
    assert t["visitor"]["how"] == "signed_in"
    assert t["visitor"]["also"]


def test_build_trails_without_an_identifier_still_works(db):
    """`identify` is optional — every other caller passes nothing."""
    t = traffic_trails.build_trails([_row(user_id=54)], "ip_hash")[0]
    assert t["visitor"] is None


def test_identity_lookup_does_not_scale_with_event_count(db):
    """One lookup per result set, not per event: 500 rows, two queries."""
    db.execute("INSERT INTO login_events (user_id, ip_hash, created_at) "
               "VALUES (54, 'ipA', '2026-10-25 00:00:00')")
    rows = [_row(created_at=f"2026-10-25 23:{m // 60:02d}:{m % 60:02d}")
            for m in range(500)]
    n = [0]
    real = db.cursor

    class Counting:
        def __init__(self, c): self._c = c
        def execute(self, *a, **k):
            n[0] += 1
            return self._c.execute(*a, **k)
        def fetchall(self): return self._c.fetchall()

    ident = _visitor_identifier(Counting(real()), rows)
    trails = traffic_trails.build_trails(rows, "ip_hash", ident)
    assert n[0] == 2
    assert trails[0]["visitor"]["name"] == "Rozy Sutherland"
