"""The venue's Pending Offers banner asked UTC what day it was.

`/api/me/venue-hold-offers` filtered with `AND g.date >= date('now')`.
`gigs.date` is venue-local naive text and this droplet runs UTC, 5-8
hours AHEAD of every US venue, so that comparison is wrong for part of
every single day: from about 4pm Pacific the UTC date has already rolled
over, and a night dated TODAY venue-local dropped off the venue's own
banner -- while a live offer was still out on it.

Note the direction, which is the one CLAUDE.md singles out as the
expensive kind: the filter was UNDER-inclusive, so the banner did not
show something stale, it showed *nothing at all*. A venue with one held
gig saw an empty banner and no reason to think anything was missing.

The rows span every venue the user manages, each on its own clock, so
there is no single date to bind. The SQL floor is widened by a day --
over-inclusive on purpose, since no US zone is more than a day behind
UTC -- and every surviving row is measured against ITS OWN venue's
today, resolved once per venue.

How these tests avoid passing vacuously. A test written against the live
clock would only fail during the rollover window, which is exactly the
mistake CLAUDE.md warns about ("three tests once failed only between 5pm
and 1am Pacific"). So the clock is PINNED, with `venue_lineup._dt`
swapped for a fake -- the pattern `test_venue_lineup.py` already uses --
and the gig dates are built relative to the real UTC date so that
SQLite's own `date('now')`, which no Python patch can reach, would give
the WRONG answer. Each test therefore distinguishes the fix from the bug
at any hour of the day.
"""
import datetime as _dtm
from datetime import datetime as _real_dt, timezone as _tzm

import pytest
from sqlalchemy import text

import backend.services.venue_lineup as _vl_mod
from backend.routes.gigs import my_venue_hold_offers

TODAY_UTC = _real_dt.now(_tzm.utc).date()
YESTERDAY_UTC = TODAY_UTC - _dtm.timedelta(days=1)
TWO_AGO_UTC = TODAY_UTC - _dtm.timedelta(days=2)


class _User:
    """What the endpoint actually reads off `get_current_user`."""
    def __init__(self, uid):
        self.id = uid


def _pin(hour_utc):
    """Swap the clock `venue_today` reads for one pinned at `hour_utc`
    today. Returns a context manager restoring the real one."""
    class _FakeDT(_real_dt):
        @classmethod
        def now(cls, tz=None):
            base = _real_dt(TODAY_UTC.year, TODAY_UTC.month, TODAY_UTC.day,
                            hour_utc, 0, tzinfo=_tzm.utc)
            return base.astimezone(tz) if tz else base.replace(tzinfo=None)

        @classmethod
        def utcnow(cls):
            return _real_dt(TODAY_UTC.year, TODAY_UTC.month, TODAY_UTC.day,
                            hour_utc, 0)

    class _Ctx:
        def __enter__(self):
            self.orig = _vl_mod._dt
            _vl_mod._dt = _FakeDT
        def __exit__(self, *a):
            _vl_mod._dt = self.orig
    return _Ctx()


@pytest.fixture
def held(db):
    """One user, two venues five zones apart, a held night at each.

    Chicago and Honolulu because the gap between them (4-5 hours) brackets
    a UTC date boundary: at 06:00 UTC it is already today in Chicago and
    still yesterday in Honolulu, so one instant gives two different local
    dates and the per-venue resolution has something to get wrong.
    """
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (700, 'Two', 'Venues', 'tv700@t.test', 'h'),
               (701, 'An', 'Act',     'act700@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state,
                            booking_mode, timezone) VALUES
            (700, 700, 'Chicago Room', 'Shawnee', 'OK', 'venue_books',
             'America/Chicago'),
            (701, 700, 'Island Room',  'Honolulu', 'HI', 'venue_books',
             'Pacific/Honolulu')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type)
        VALUES (710, 701, 'The Act', 'Shawnee', 'OK', 'Live Band')"""))
    for gid, vid, date in ((700, 700, YESTERDAY_UTC.isoformat()),
                           (701, 701, YESTERDAY_UTC.isoformat()),
                           (702, 700, TWO_AGO_UTC.isoformat())):
        db.execute(text("""
            INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                              status, artist_type, is_multi_slot, is_draft,
                              hold_status, hold_offer_window_hours)
            VALUES (:g, :v, :d, '20:00', '23:00', 400, 'open', 'Live Band',
                    1, 0, 'active', 24)"""), {"g": gid, "v": vid, "d": date})
        db.execute(text("""
            INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time,
                                   pay, status, artist_type)
            VALUES (:g, 1, '20:00', '23:00', 400, 'open', 'Live Band')"""),
            {"g": gid})
        db.execute(text("""
            INSERT INTO gig_waitlist (gig_id, artist_id, source, position,
                                      offer_sent)
            VALUES (:g, 710, 'hold', 0, 0)"""), {"g": gid})
    db.commit()
    return {"user": 700, "chicago": 700, "island": 701,
            "gig_chi": 700, "gig_isl": 701, "gig_old": 702}


def _ids(out):
    return sorted(o["gig_id"] for o in out["offers"])


# ── the bug ──────────────────────────────────────────────────────────────

def test_tonight_survives_the_utc_rollover(db, held):
    """02:00 UTC: it is still yesterday-UTC evening in Chicago, so the
    gig dated yesterday-UTC is TONIGHT for that venue.

    SQLite's `date('now')` answers today-UTC regardless of any Python
    patch, so the old filter dropped this row -- which is what makes this
    test tell the fix from the bug at any hour.
    """
    with _pin(2):
        out = my_venue_hold_offers(user=_User(held["user"]), db=db)
    assert held["gig_chi"] in _ids(out), (
        "tonight's held gig fell off the venue's own banner", _ids(out))


def test_a_night_genuinely_past_for_its_venue_is_dropped(db, held):
    """18:00 UTC: midday in Chicago, so today-UTC is today there too and
    the gig dated yesterday-UTC really is yesterday.

    It clears the widened SQL floor, so only the per-venue narrowing can
    remove it -- which is what this pins. Without the narrowing the
    banner would carry a stale night for a day longer.
    """
    with _pin(18):
        out = my_venue_hold_offers(user=_User(held["user"]), db=db)
    assert held["gig_chi"] not in _ids(out), (
        "a night past for its own venue stayed on the banner", _ids(out))


def test_each_venue_is_measured_by_its_own_clock(db, held):
    """06:00 UTC is one instant and two dates: already today in Chicago,
    still yesterday in Honolulu. The same gig date must therefore be past
    for one venue and tonight for the other.

    This is why the fix cannot bind a single date for the whole query, and
    why `platform_today` alone would be wrong here -- the rows belong to
    different venues.
    """
    with _pin(6):
        out = my_venue_hold_offers(user=_User(held["user"]), db=db)
    got = _ids(out)
    assert held["gig_isl"] in got, ("Honolulu's tonight was dropped", got)
    assert held["gig_chi"] not in got, ("Chicago's yesterday was kept", got)


def test_an_old_night_never_shows(db, held):
    """Two days back is past on every clock in the US -- the widened floor
    must not become a way for stale nights to accumulate on the banner."""
    for hour in (2, 6, 18):
        with _pin(hour):
            out = my_venue_hold_offers(user=_User(held["user"]), db=db)
        assert held["gig_old"] not in _ids(out), (hour, _ids(out))


# ── and the query no longer asks SQL what day it is ─────────────────────

def test_the_query_does_not_ask_sql_for_the_date(db):
    """The rule from CLAUDE.md: compute the date in Python against a real
    timezone and BIND it. A `date('now')` left in the SQL is the bug
    itself, and it reads as correct."""
    import io
    import re
    src = io.open("backend/routes/gigs.py", encoding="utf-8").read()
    i = src.index('@router.get("/api/me/venue-hold-offers")')
    body = src[i:src.index("return {\"offers\": offers}", i)]
    # Comment lines are stripped first: the fix's own comment QUOTES the
    # old `date('now')` to say what it used to ask, and that sentence is
    # worth keeping. Only live code is checked. (This test failed on that
    # comment the first time it ran, which is the cheap version of the
    # lesson -- a source-text assertion matches prose just as happily.)
    code = "\n".join(ln for ln in body.split("\n")
                     if not ln.lstrip().startswith("#"))
    assert "date('now')" not in code, "the UTC clock is back in the query"
    assert "datetime('now')" not in code, "the UTC clock is back in the query"
    assert "venue_today" in code, "nothing resolves the venue's own date"
