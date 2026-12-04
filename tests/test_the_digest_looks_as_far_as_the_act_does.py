"""The digest's nearby block and the act's own Mile Radius box.

2026-12-03. The "Mile Radius (1-100)" control shipped on the artist
calendar that morning, saved per act on `artists.calendar_radius_miles`.
The weekly digest computes its OWN nearby list and did not read it: a
fixed `_NEARBY_RADIUS_MI = 20`.

So an act that set the box to 100 saw a hundred miles of calendar in the
browser and was then emailed about twenty -- two numbers answering one
question, which is the drift `gig_visibility` exists to prevent, and the
email is the half that looks broken. The owner's call when it was raised:
*"this makes sense that it would follow this setting now"*.

Three properties, and the second is the one a source grep cannot see:

  1. widening the box widens the digest, and narrowing it narrows it;
  2. the SENTENCE agrees with the rows. "These gigs are within N miles of
     you" sits over a list merged across every act on the account, so N
     is the WIDEST contributing radius -- the minimum would describe a
     40-mile gig, shown because the act that wants it asked for 50, as
     being within 20;
  3. the radius is per ACT, not per account, because one user owns
     several and `_artist_for_user`-shaped bugs all start by picking one.

Driven against the production schema: this is a property of a query plus
a renderer, and a grep over either passes on the comment describing it.
"""
import datetime as _dt
import os
import pathlib
import re
import sqlite3
import subprocess
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Shawnee KS, and two rooms out from it. The distances are great-circle
# from the act's own coordinates, so they are chosen well clear of the
# thresholds the tests use rather than near them.
HOME = (39.0175, -94.8058)          # the act's town
NEAR = (39.0600, -94.8600)          # ~4 mi
FAR = (39.5400, -94.9800)           # ~37 mi -- outside 20, inside 50


@pytest.fixture(scope="module")
def db_path():
    root = pathlib.Path(__file__).resolve().parent.parent
    tmp = tempfile.mkdtemp(prefix="gigsfill-digestradius-")
    path = os.path.join(tmp, "digest.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); "
         "os.environ['GIGSFILL_DB_PATH'] = %r; "
         "from backend.db import setup_database; setup_database()"
         % (str(root), path)],
        cwd=str(root), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    return path


@pytest.fixture
def cur(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    yield conn.cursor()
    conn.commit()
    conn.close()


def _soon(days=7):
    return (_dt.date.today() + _dt.timedelta(days=days)).isoformat()


def _plain(html):
    import html as _h
    t = re.sub(r"<br\s*/?>", "\n", html or "")
    t = re.sub(r"</(tr|p|div|h2|h3|td)>", "\n", t)
    return _h.unescape(re.sub(r"<[^>]+>", "", t))


def _world(cur, *, radius=None, second_act_radius=None):
    """One user, one act (optionally two), and two NON-preferred rooms:
    one a few miles away and one thirty-seven.

    Non-preferred is the point: `mode="nearby_non_preferred"` is the only
    block the act's own radius governs, and a preferred roster exempts a
    venue from distance entirely (`within_radius_sql`).
    """
    cur.execute("""INSERT OR REPLACE INTO users
                     (id, first_name, last_name, email, password, is_admin)
                   VALUES (9301, 'R', 'Ad', 'radius@t.test', 'h',
                           'false')""")
    cur.execute("DELETE FROM artists WHERE id IN (9310, 9311)")
    cur.execute("""INSERT INTO artists
                     (id, user_id, name, city, state, artist_type,
                      band_formats, styles, latitude, longitude,
                      calendar_radius_miles)
                   VALUES (9310, 9301, 'The Lookers', 'Shawnee', 'KS',
                           'Live Band', 'Solo,Duo,Trio,Full Band', 'Rock',
                           ?, ?, ?)""", (HOME[0], HOME[1], radius))
    if second_act_radius is not None:
        cur.execute("""INSERT INTO artists
                         (id, user_id, name, city, state, artist_type,
                          band_formats, styles, latitude, longitude,
                          calendar_radius_miles)
                       VALUES (9311, 9301, 'The Other Act', 'Shawnee',
                               'KS', 'Live Band',
                               'Solo,Duo,Trio,Full Band', 'Rock', ?, ?,
                               ?)""",
                    (HOME[0], HOME[1], second_act_radius))

    for vid, name, (lat, lon) in ((9320, 'Near Room', NEAR),
                                  (9321, 'Far Room', FAR)):
        cur.execute("""INSERT OR REPLACE INTO venues
                         (id, user_id, venue_name, city, state,
                          booking_mode, latitude, longitude,
                          payment_status, is_live, is_test)
                       VALUES (?, 9301, ?, 'Shawnee', 'KS',
                               'artist_books', ?, ?, 'active', 1, 0)""",
                    (vid, name, lat, lon))
    # No `preferred_artists` rows at all: both rooms are strangers, which
    # is what puts their gigs in the nearby block rather than the main
    # one.
    cur.execute("DELETE FROM preferred_artists WHERE venue_id IN (9320, 9321)")
    for gid, vid in ((9330, 9320), (9331, 9321)):
        cur.execute("DELETE FROM gig_slots WHERE gig_id = ?", (gid,))
        cur.execute("DELETE FROM gigs WHERE id = ?", (gid,))
        cur.execute("""INSERT INTO gigs
                         (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, band_formats,
                          styles, is_draft)
                       VALUES (?, ?, ?, '20:00', '23:00', 300, 'open', 1,
                               'Live Band', 'Solo,Duo,Trio,Full Band',
                               'Rock', 0)""", (gid, vid, _soon()))
        cur.execute("""INSERT INTO gig_slots
                         (gig_id, slot_number, start_time, end_time, pay,
                          status, artist_type, band_formats, styles,
                          deal_type)
                       VALUES (?, 1, '20:00', '23:00', 30000, 'open',
                               'Live Band', 'Solo,Duo,Trio,Full Band',
                               'Rock', 'flat')""", (gid,))
    cur.connection.commit()


def _digest(cur, user_id=9301):
    from backend.services import open_gig_digest as d
    return d.build_digest_for_user(cur, user_id, allow_empty=True)


def _rooms_named(result):
    body = _plain(result.get("body") or "")
    return {n for n in ("Near Room", "Far Room") if n in body}


# ── the distances the fixture rests on ──────────────────────────────────

def test_the_two_rooms_really_do_straddle_twenty_miles():
    """Stated first, because every assertion below is about which side of
    a threshold a room falls on. A fixture whose "far" room is 19 miles
    away tests nothing and reports PASS."""
    import math

    def miles(a, b):
        lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
        return 3959 * math.acos(min(1.0, max(-1.0,
            math.sin(lat1) * math.sin(lat2)
            + math.cos(lat1) * math.cos(lat2) * math.cos(lon2 - lon1))))

    near, far = miles(HOME, NEAR), miles(HOME, FAR)
    assert near < 20, f"the near room is {near:.1f} mi away"
    assert 20 < far < 50, f"the far room is {far:.1f} mi away"


# ── the setting drives the rows ─────────────────────────────────────────

def test_the_default_still_stops_at_twenty(cur):
    """NULL means the act never touched the box, which is 20 -- the value
    the digest has always used, so nothing changes for anyone who has not
    set it."""
    _world(cur, radius=None)
    assert _rooms_named(_digest(cur)) == {"Near Room"}


def test_widening_the_box_widens_the_digest(cur):
    """The reported behavior: the act set 100 and the email stayed at 20.

    Delete the wiring in `build_digest_for_user` and this is the test
    that goes red.
    """
    _world(cur, radius=100)
    assert _rooms_named(_digest(cur)) == {"Near Room", "Far Room"}


def test_narrowing_it_narrows_the_digest(cur):
    """Both directions, because a change that only ever widens is
    indistinguishable from removing the filter.

    The near room is about four miles out, so the narrow value here has
    to be smaller than that to drop anything -- 5 keeps it, and a test
    written at 5 expecting an empty list is asserting the wrong side of
    the threshold.
    """
    _world(cur, radius=50)
    assert _rooms_named(_digest(cur)) == {"Near Room", "Far Room"}
    _world(cur, radius=5)
    assert _rooms_named(_digest(cur)) == {"Near Room"}
    _world(cur, radius=2)
    assert _rooms_named(_digest(cur)) == set()


def test_zero_clamps_up_and_not_out(cur):
    """A 0 left over from before the 1-100 rule must NOT mean unlimited
    -- the owner: *"make sure 0 doesn't make the limit unlimited so every
    venue across country shows up."* It clamps UP to 1, which reaches
    neither room, and the two halves of that are asserted separately
    because "0 shows nothing" alone would also pass if 0 meant 0.
    """
    from backend.services.gig_visibility import clamp_calendar_radius
    assert clamp_calendar_radius(0) == 1
    _world(cur, radius=0)
    assert _rooms_named(_digest(cur)) == set()


def test_an_unreadable_value_falls_to_the_default(cur):
    """SQLite is loosely typed, so a non-integer can sit in that column.
    `clamp_calendar_radius` answers 20 for it rather than raising, and
    the digest then behaves exactly as it did before the box existed.
    """
    _world(cur, radius=None)
    cur.execute("UPDATE artists SET calendar_radius_miles = 'wide' "
                "WHERE id = 9310")
    cur.connection.commit()
    assert _rooms_named(_digest(cur)) == {"Near Room"}


# ── the sentence agrees with the rows ───────────────────────────────────

def test_the_email_says_the_number_the_act_chose(cur):
    """The copy is "These gigs are within N miles of you", and an N that
    does not match the query is the accurate-sounding sentence that is
    false."""
    _world(cur, radius=50)
    body = _plain(_digest(cur).get("body") or "")
    assert "within 50 miles" in body, (
        [l for l in body.splitlines() if "miles of you" in l])
    assert "within 20 miles" not in body


def test_two_acts_with_different_radii_quote_the_WIDER(cur):
    """The nearby list is merged across every act on the account, so the
    sentence has to cover every row in it. Quoting the narrower radius
    would describe the 37-mile room -- present because the other act
    asked for 50 -- as being within 5."""
    _world(cur, radius=5, second_act_radius=50)
    result = _digest(cur)
    body = _plain(result.get("body") or "")
    assert "Far Room" in body, "the wider act should have pulled it in"
    assert "within 50 miles" in body, (
        [l for l in body.splitlines() if "miles of you" in l])
    assert "within 5 miles" not in body


def test_the_radius_is_read_per_act_not_per_account(cur):
    """One user, two acts, one box each. The narrow act must not inherit
    the wide one's reach for its OWN rows -- the `_artist_for_user` trap,
    which always begins with one answer standing in for several."""
    from backend.services.gig_visibility import stored_calendar_radius_raw
    _world(cur, radius=5, second_act_radius=50)
    assert stored_calendar_radius_raw(cur, 9310) == 5
    assert stored_calendar_radius_raw(cur, 9311) == 50


# ── the helper itself ───────────────────────────────────────────────────

def test_the_raw_reader_matches_the_session_reader(cur):
    """Two handles, one answer. The schedulers hold a DB-API cursor and
    the routes hold a SQLAlchemy session, and the two resolvers drifting
    would put the calendar and the email back out of step by a different
    route than the one just fixed."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
    from backend.services.gig_visibility import (stored_calendar_radius,
                                                 stored_calendar_radius_raw)
    _world(cur, radius=77)
    path = cur.connection.execute(
        "SELECT file FROM pragma_database_list WHERE name = 'main'"
    ).fetchone()[0]
    eng = create_engine(f"sqlite:///{path}")
    try:
        s = sessionmaker(bind=eng)()
        assert (stored_calendar_radius(s, 9310)
                == stored_calendar_radius_raw(cur, 9310) == 77)
        s.close()
    finally:
        eng.dispose()


def test_a_missing_artist_falls_to_the_default_rather_than_raising(cur):
    """It is a view preference: losing it must never cost an act the
    whole digest."""
    from backend.services.gig_visibility import (stored_calendar_radius_raw,
                                                 CALENDAR_RADIUS_DEFAULT)
    assert (stored_calendar_radius_raw(cur, 99999)
            == CALENDAR_RADIUS_DEFAULT)
