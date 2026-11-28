"""Every date comparison on the site asks the venue's clock, not UTC.

2026-11-28, the owner, after the Pending Offers banner turned out to be
dropping tonight's gig: *"yes fix all utc issues. entire site should be
working off same utc timezones dependong on venue location"*.

`gigs.date`, `gig_slots`' times and `artist_external_gigs.date` are
venue-local naive text; this droplet runs UTC, 5-8 hours AHEAD of every
US venue. So SQLite's `date('now')` is the wrong question for part of
every single day, and the two directions fail differently:

  * `g.date >= date('now')` drops the nights dated TONIGHT local. Nothing
    shows and nothing says anything is missing.
  * `g.date < date('now')` counts a night still in progress as played.
    That is how review eligibility arrived before the set finished.

Ten sites were on the UTC clock. `backend/services/venue_clock.py` is now
the one place that answers "has this night happened yet", and the shape
depends on whose rows they are: one venue -> bind that venue's today;
many venues -> widen the SQL bound by a day and narrow per venue; a
platform-wide roll-up -> the platform date, not narrowed at all.

Why these tests are not vacuous. SQLite's own `date('now')` cannot be
reached from Python, so a test that merely fakes time would pass against
the bug. Every date here is built relative to the REAL UTC date, and the
clock `venue_clock` reads is pinned to an instant where the venue's date
and UTC's differ -- so the old code gives the wrong answer at any hour,
and the suite tells the fix from the bug at noon as well as at midnight.
"""
import datetime as _dtm
import io
import pathlib
import sqlite3
from datetime import datetime as _real_dt, timezone as _tzm

import pytest
from sqlalchemy import text

import backend.services.venue_clock as vc

ROOT = pathlib.Path(__file__).resolve().parents[1]
TODAY_UTC = _real_dt.now(_tzm.utc).date()
YESTERDAY_UTC = TODAY_UTC - _dtm.timedelta(days=1)
TWO_AGO_UTC = TODAY_UTC - _dtm.timedelta(days=2)


def _pin(hour_utc):
    """Pin the clock `venue_clock` reads at `hour_utc` today.

    At 02:00 UTC it is still yesterday-UTC evening in Chicago; at 18:00
    UTC it is midday there. One module alias covers both the zone math
    and `utc_floor`, so the whole helper moves together.
    """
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
            self.orig = vc._dt
            vc._dt = _FakeDT
        def __exit__(self, *a):
            vc._dt = self.orig
    return _Ctx()


# ── the shared helper ────────────────────────────────────────────────────

@pytest.fixture
def venues(db):
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (800, 'Clock', 'Owner', 'clock800@t.test', 'h'),
               (801, 'Clock', 'Act',   'act800@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state,
                            booking_mode, timezone) VALUES
            (800, 800, 'Chicago Room', 'Shawnee', 'OK', 'venue_books',
             'America/Chicago'),
            (801, 800, 'Island Room', 'Honolulu', 'HI', 'venue_books',
             'Pacific/Honolulu'),
            (802, 800, 'No Zone Room', 'Nowhere', '', 'venue_books', NULL)"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type)
        VALUES (810, 801, 'Clock Act', 'Shawnee', 'OK', 'Live Band')"""))
    db.commit()
    return {"chi": 800, "isl": 801, "nozone": 802, "artist": 810,
            "user": 800}


def test_one_instant_is_two_dates(db, venues):
    """06:00 UTC: already today in Chicago, still yesterday in Honolulu.
    This is the whole reason a single bound date cannot be right for a
    query whose rows span venues."""
    with _pin(6):
        c = vc.VenueClock(db=db)
        assert c.today(venues["chi"]) == TODAY_UTC
        assert c.today(venues["isl"]) == YESTERDAY_UTC


def test_the_venues_date_is_not_utcs(db, venues):
    """02:00 UTC: UTC has rolled over, Chicago has not."""
    with _pin(2):
        assert vc.VenueClock(db=db).today(venues["chi"]) == YESTERDAY_UTC


def test_a_venue_with_no_zone_widens_backwards(db, venues):
    """Direction of the fallback. A venue we cannot place must not have a
    night that has not happened treated as past, so an unreadable zone
    resolves BEHIND UTC, never ahead."""
    with _pin(2):
        got = vc.VenueClock(db=db).today(venues["nozone"])
    assert got <= TODAY_UTC, got


def test_the_zone_is_derived_from_the_state_when_the_column_is_empty(db):
    """`utils.venue_zone_name` owns the order -- column, then state -- and
    this helper reads it rather than restating it, so the two cannot
    drift. A venue row with no timezone but a state still resolves."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (805, 'S', 'T', 'st805@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, timezone)
        VALUES (805, 805, 'State Only', 'Honolulu', 'HI', NULL)"""))
    db.commit()
    with _pin(6):
        assert vc.VenueClock(db=db).today(805) == YESTERDAY_UTC


def test_the_zone_is_resolved_once_per_venue(db, venues):
    """A digest can carry sixty gigs across a dozen venues. Resolving the
    zone per ROW would be the same dozen lookups sixty times over."""
    c = vc.VenueClock(db=db)
    rows = [{"d": TODAY_UTC.isoformat(), "v": venues["chi"]} for _ in range(50)]
    with _pin(6):
        c.keep_upcoming(rows, "d", venue_key="v")
    assert list(c._by_venue) == [venues["chi"]], c._by_venue


def test_the_bounds_are_widened_not_narrowed():
    """A widened bound hands a stale row to a filter that drops it; a
    narrowed one loses the row before anything can look at it."""
    with _pin(12):
        assert vc.utc_floor() == YESTERDAY_UTC.isoformat()
        assert vc.utc_ceiling(28) == (
            TODAY_UTC + _dtm.timedelta(days=29)).isoformat()


def test_the_conservative_bound_is_hawaiis_today():
    """For the aggregate shape that cannot be narrowed row by row. A gig
    dated before Hawaii's today is past for every US venue."""
    with _pin(6):
        assert vc.earliest_us_today() == YESTERDAY_UTC.isoformat()
    with _pin(18):
        assert vc.earliest_us_today() == TODAY_UTC.isoformat()


def test_keep_past_is_not_the_complement_of_a_bug(db, venues):
    """A night dated today local has not been played yet, whichever side
    is asking -- so it is in neither list."""
    row = {"d": YESTERDAY_UTC.isoformat(), "v": venues["chi"]}
    with _pin(2):          # Chicago's today IS yesterday-UTC
        c = vc.VenueClock(db=db)
        assert c.keep_upcoming([row], "d", venue_key="v") == [row]
        assert c.keep_past([row], "d", venue_key="v") == []


def test_a_positional_row_works_too(db, venues):
    """The digest fetchers select positionally and read by index; a
    `sqlite3.Row` and a plain tuple both have to answer."""
    with _pin(2):
        c = vc.VenueClock(db=db)
        tup = (1, YESTERDAY_UTC.isoformat(), "x", venues["chi"])
        assert c.keep_upcoming([tup], 1, venue_key=3) == [tup]


def test_an_unreadable_row_is_kept_not_dropped(db, venues):
    """A row this helper cannot read must not vanish from a list. The
    under-inclusive direction is the expensive one."""
    with _pin(2):
        c = vc.VenueClock(db=db)
        assert c.keep_upcoming([{"nope": 1}], "d", venue_key="v") == [{"nope": 1}]


# ── review eligibility: the gate that could open early ──────────────────

@pytest.fixture
def played(db, venues):
    """One booked slot on a night dated yesterday-UTC at the Chicago room.

    At 02:00 UTC that night is TONIGHT for the venue -- the act is on
    stage, or has not started. At 18:00 UTC it is genuinely yesterday.
    """
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft)
        VALUES (800, 800, :d, '20:00', '23:00', 400, 'booked', 'Live Band',
                1, 0)"""), {"d": YESTERDAY_UTC.isoformat()})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, artist_id)
        VALUES (850, 800, 1, '20:00', '23:00', 400, 'booked', 'Live Band',
                810)"""))
    db.commit()
    return venues


def test_a_night_still_in_progress_is_not_reviewable(db, played):
    """2026-11-28. `has_completed_gig` compared the venue-local date
    against UTC's, so from about 4pm Pacific a gig that had not finished
    -- or had not started -- counted as played and the review opened.
    The gate exists to prevent exactly that."""
    from backend.routes.reviews import has_completed_gig
    with _pin(2):
        assert has_completed_gig(db, played["chi"], played["artist"]) is False


def test_a_night_that_really_has_been_played_is_reviewable(db, played):
    """The other half, so the fix is not just "always refuse"."""
    from backend.routes.reviews import has_completed_gig
    with _pin(18):
        assert has_completed_gig(db, played["chi"], played["artist"]) is True


def test_the_roster_flag_agrees_with_the_gate(db, played):
    """`preferred_artists` stamps `has_completed_gig` for the whole roster
    in one query and `reviews.has_completed_gig` is what the POST
    enforces. If the two clocks disagree the button appears and then
    refuses -- which is worse than either answer."""
    from backend.routes.reviews import has_completed_gig
    for hour in (2, 18):
        with _pin(hour):
            gate = has_completed_gig(db, played["chi"], played["artist"])
            roster = {r[0] for r in db.execute(
                text("""SELECT DISTINCT gs.artist_id
                          FROM gig_slots gs
                          JOIN gigs g ON g.id = gs.gig_id
                         WHERE g.venue_id = :vid
                           AND gs.status = 'booked'
                           AND g.date < :today"""),
                {"vid": played["chi"],
                 "today": vc.VenueClock(db=db).today(played["chi"]).isoformat()}
            ).fetchall()}
        assert gate is (played["artist"] in roster), (hour, gate, roster)


# ── the digest: the silent one ──────────────────────────────────────────

def test_the_digest_still_lists_tonights_booking(db, venues):
    """End to end through the real fetcher, on the real schema.

    This is the under-inclusive failure in its natural habitat: the act
    is playing tonight, the digest asked UTC whether tonight had already
    happened, and the night the act most needed to see was the one left
    out. Nothing in the email said anything was missing.

    Driven against the session's own sqlite connection rather than a
    hand-built one, because the fetcher joins venues, slots and the
    taxonomy columns -- a trimmed fixture here would be a second schema
    to keep in step.
    """
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft,
                          artist_id)
        VALUES (820, 800, :d, '20:00', '23:00', 400, 'booked', 'Live Band',
                0, 0, 810)"""), {"d": YESTERDAY_UTC.isoformat()})
    db.commit()
    raw = db.connection().connection
    from backend.services.open_gig_digest import _fetch_artist_booked_gigs_live
    with _pin(2):          # tonight in Chicago, already tomorrow in UTC
        got = _fetch_artist_booked_gigs_live(raw, venues["artist"])
    assert [g["gig_id"] for g in got] == [820], got


def test_the_digest_drops_a_booking_its_venue_has_finished(db, venues):
    """The other direction, so the fix is not "show everything". At 18:00
    UTC that night is genuinely yesterday in Chicago, and it clears the
    widened SQL floor -- so only the per-venue narrowing can remove it."""
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft,
                          artist_id)
        VALUES (821, 800, :d, '20:00', '23:00', 400, 'booked', 'Live Band',
                0, 0, 810)"""), {"d": YESTERDAY_UTC.isoformat()})
    db.commit()
    raw = db.connection().connection
    from backend.services.open_gig_digest import _fetch_artist_booked_gigs_live
    with _pin(18):
        got = _fetch_artist_booked_gigs_live(raw, venues["artist"])
    assert got == [], got


@pytest.mark.parametrize("fetcher,date_ix,key", [
    ("_fetch_artist_booked_gigs_live", 1, "venue_key=8"),
    ("_fetch_artist_external_gigs_for_digest", 4, "state_key=3"),
    ("_fetch_artist_open_gigs_live", 1, "venue_key=11"),
    ("_fetch_availability_calls_live", 1, "venue_key=5"),
])
def test_every_digest_fetcher_narrows_per_venue(fetcher, date_ix, key):
    """Each of the four fetchers widens its SQL bound by a day, and each
    must then narrow. A widened bound WITHOUT the narrowing is strictly
    worse than the bug it replaced -- it adds a stale day instead of
    losing tonight -- and the two halves live far enough apart in the
    file that one can be removed without the other looking wrong.

    Checked by source because three of the four need a radius, a ban
    table and a visibility predicate to return anything at all; the pair
    above drives the real thing end to end, and this pins the shape on
    its three siblings.
    """
    src = io.open(pathlib.Path(ROOT, "backend/services/open_gig_digest.py"),
                  encoding="utf-8").read()
    i = src.index(f"def {fetcher}(")
    nxt = src.find("\ndef ", i + 1)
    body = src[i:nxt if nxt > 0 else len(src)]
    assert "keep_upcoming(" in body, f"{fetcher} widened its bound and never narrowed"
    assert key in body, f"{fetcher} narrows by the wrong column"
    assert "_vc_floor()" in body and "_vc_ceiling(" in body, fetcher


# ── no live code asks SQL what day it is ────────────────────────────────

@pytest.mark.parametrize("path", [
    "backend/routes/reviews.py",
    "backend/routes/preferred_artists.py",
    "backend/routes/artists.py",
    "backend/services/gig_pay.py",
    "backend/services/open_gig_digest.py",
    "backend/services/connect_health.py",
    "backend/routes/gigs.py",
])
def test_no_venue_local_date_is_compared_against_the_utc_clock(path):
    """The sweep, pinned. Comment lines are stripped: several of these
    files now carry a note QUOTING the old `date('now')` to say what they
    used to ask, and those sentences are the point.

    `datetime('now')` is deliberately NOT flagged. `offer_expires_at`,
    `created_at` and `updated_at` are naive UTC columns, so comparing
    them against the UTC clock is correct -- that is most of the 69
    occurrences in this codebase, and treating them as bugs is how a
    sweep like this breaks working code.
    """
    src = io.open(pathlib.Path(ROOT, path), encoding="utf-8").read()
    lines = src.split("\n")

    # Blank out every DOCSTRING by line range, via the AST, and then the
    # `#` comments. Text matching alone cannot do this job: these notes
    # quote the old comparison verbatim -- "`g.date >= date('now')` is
    # UNDER-inclusive" -- because quoting it is what makes them useful.
    # A regex tight enough to match the code matches the sentence about
    # the code just as well, which is the same lesson as pinning a
    # literal instead of a rule.
    import ast
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.FunctionDef,
                                 ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        body = getattr(node, "body", None)
        if not body:
            continue
        first = body[0]
        if (isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)):
            for i in range(first.lineno - 1, first.end_lineno):
                lines[i] = ""
    code = "\n".join(ln for ln in lines
                      if not ln.lstrip().startswith(("#", "--")))
    offenders = [ln.strip() for ln in code.split("\n")
                 if "date('now')" in ln and "datetime('now')" not in ln]
    assert not offenders, (path, offenders)
