"""A pick that was never finalized: what survives, and who tells the venue.

2026-11-30, the owner, about gig 776 on his own calendar: *"if the date
passes without it being finalized, what do we do about the gig? I'm
guessing we just leave it as is and it's not in the past so who cares,
but we still have a record of it"*.

Neither half of that guess was true. Traced through the schedulers, a
`venue_books` night with a pick and no Finalize went like this:

  * at the gig's start/end, both waitlist sweeps deleted the
    `gig_waitlist` row -- and `picked_slot_id` LIVES on that row, so the
    venue's record of who they had chosen went with it;
  * two days later `_prune_expired_unbooked_gigs` matched (status 'open',
    no booked slot, no transactions) and deleted the gig outright
    through `delete_gig_completely`, so there was no record at all;
  * and the act was told nothing at either step, because
    `notify_offers_date_removed` only fires for
    `source='hold' AND offer_sent = 1`.

**The pick outlives the gig's start** now, while the night went UNFILLED,
so the record and the gig disappear together instead of two days apart.
Only while unfilled: once a slot is booked the waitlist data really is
spent, and keeping it would pile rows onto every past booked gig forever.
That is what this file pins.

WHO TELLS THE VENUE MOVED (2026-12-06). It was
`payout_scheduler.remind_unfinalized_picks`, on the hourly beat, and
seventeen tests here described its two windows. It is deleted: the weekly
venue update's gap list already rendered "Picked, offer never sent" off
the IDENTICAL predicate, over the same 30 days, for every venue rather
than hand-booking ones only -- and it shipped one day after the nag did.
The owner, on receiving one: *"how are we sending these reminder emails
... the venue user is gonna get spammed if they have tons of dates
they've picked but haven't finalized ... I think these should be only
sent as update emails, like once a week, which I think we currently
have"*.

Those seventeen tests went WITH the sender rather than being repointed,
because every one of them was about a window or a claim key that no
longer exists -- a test kept alive against a deleted mechanism is the
`test_review_gate.py` mistake (it pinned `date('now')`, which was the
bug). The behavior they were protecting is covered where it now lives:
`tests/test_the_update_is_weekly.py::test_a_pick_nobody_sent_is_its_own_row`
asserts the data AND the rendered row. What is left here is the half that
is still this file's own -- the pick surviving the sweeps -- plus one
tripwire so the second sender cannot come back unnoticed.

The spam was real and the shape is worth remembering: the claim key was
the SOONEST unsent pick's gig id, so the anchor ADVANCED every time the
front night was finalized, cancelled or simply passed. A run of
consecutive picked dates therefore produced roughly one email a day, each
legitimately claiming a key nothing had claimed before. **A per-entity
claim keyed on something that moves is not a rate limit.** The weekly
digest claims `UNIQUE(venue_id, week)`, which cannot drift.
"""
import io
import os
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: A fixed instant to reason from, so neither window depends on the hour
#: the suite runs. Chicago is UTC-6, so 02:00 UTC is 20:00 the day before
#: -- the disagreement the clock rules are about, kept here on purpose.
NOW = datetime(2026, 6, 15, 2, 0, 0)          # naive UTC, as the DB stores
CHICAGO_TODAY = "2026-06-14"


def _d(days):
    """A date `days` from the venue's today, as 'YYYY-MM-DD'."""
    return (datetime.strptime(CHICAGO_TODAY, "%Y-%m-%d")
            + timedelta(days=days)).strftime("%Y-%m-%d")


def _stamp(hours_ago):
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%d %H:%M:%S")


@pytest.fixture
def board(db, monkeypatch):
    """A `venue_books` venue with nights at assorted distances, each with
    a pick nobody sent."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (71, 'V', 'Owner', 'v71@example.test', 'h'),
               (72, 'A', 'Owner', 'a72@example.test', 'h'),
               (73, 'V', 'Manager', 'mgr73@example.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, timezone,
                            booking_mode)
        VALUES (71, 71, 'The Board', 'Shawnee', 'KS', 'America/Chicago',
                'venue_books')"""))
    db.execute(text("""
        INSERT INTO entity_users (entity_type, entity_id, user_id, role)
        VALUES ('venue', 71, 73, 'member')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type)
        VALUES (71, 72, 'Picked Act', 'Shawnee', 'KS', 'Live Band')"""))
    db.commit()
    return {"venue": 71, "artist": 71}


def _night(db, gig_id, date, picked_hours_ago=72, status="open",
           booked_slot=False, venue_id=71, artist_id=71):
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type)
        VALUES (:g, :v, :d, '19:00', '23:00', 300, :s, 1, 'Live Band')"""),
        {"g": gig_id, "v": venue_id, "d": date, "s": status})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_id)
        VALUES (:sid, :g, 1, '19:00', '23:00', 300, :st, :aid)"""),
        {"sid": gig_id * 10 + 1, "g": gig_id,
         "st": "booked" if booked_slot else "open",
         "aid": artist_id if booked_slot else None})
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, offer_sent,
                                  picked_at, picked_slot_id, finalized_at)
        VALUES (:g, :aid, 'availability', 0, :pa, :sid, NULL)"""),
        {"g": gig_id, "aid": artist_id, "pa": _stamp(picked_hours_ago),
         "sid": gig_id * 10 + 1})
    db.commit()


def _raw(db):
    """The session's DBAPI connection, with `row_factory` set.

    `backend.db.get_db_connection` sets `sqlite3.Row`, and this module's
    helpers index by NAME (`_get_entity_emails` reads `r["email"]`), so a
    harness that hands over a bare connection tests a shape production
    never sees -- it raised `tuple indices must be integers` on the first
    run, which looked like a bug in the sender and was a bug in here.
    """
    # `.connection` is a pool `_ConnectionFairy`, a PROXY -- setting
    # `row_factory` on it assigns an attribute nothing reads. The real
    # sqlite3 connection is `dbapi_connection`.
    fairy = db.connection().connection
    raw = getattr(fairy, "dbapi_connection", fairy)
    raw.row_factory = sqlite3.Row
    return raw


# ── and the pick now outlives the gig's start ───────────────────────────

def _wl_count(db, gig_id):
    return db.execute(text("SELECT COUNT(*) FROM gig_waitlist "
                           "WHERE gig_id = :g"), {"g": gig_id}).scalar()


def test_the_pick_survives_the_started_gig_sweep(db, board, monkeypatch):
    """It used to die at the gig's start, two days before
    `_prune_expired_unbooked_gigs` removes the gig itself -- leaving a
    passed night on the calendar with no trace of what was arranged."""
    import backend.scheduler as sched
    _night(db, 7117, _d(-1))

    class _NoClose:
        def __init__(self, inner): self._inner = inner
        def close(self): pass
        def __getattr__(self, n): return getattr(self._inner, n)

    monkeypatch.setattr(sched, "_raw_db_conn",
                        lambda: _NoClose(db.connection().connection))
    sched._run_started_gig_waitlist_cleanup()
    assert _wl_count(db, 7117) == 1, (
        "the pick was deleted when the gig started; the venue's record of "
        "who they had chosen is gone two days before the gig row is")


def test_the_pick_survives_the_hourly_expiry_sweep(db, board, monkeypatch):
    import backend.scheduler as sched
    _night(db, 7118, _d(-1))
    monkeypatch.setattr(sched, "SessionLocal", lambda: db, raising=False)
    import backend.db as bdb
    monkeypatch.setattr(bdb, "SessionLocal", lambda: db)
    sched.process_waitlist_expirations()
    assert _wl_count(db, 7118) == 1, (
        "the hourly waitlist expiry deleted the pick")


def test_a_filled_night_still_has_its_waitlist_swept(db, board, monkeypatch):
    """The other direction, and the reason this is scoped to UNFILLED
    nights: once a slot is booked the waitlist data really is spent, and
    keeping it would pile rows onto every past booked gig forever."""
    import backend.scheduler as sched
    _night(db, 7119, _d(-1), booked_slot=True)

    class _NoClose:
        def __init__(self, inner): self._inner = inner
        def close(self): pass
        def __getattr__(self, n): return getattr(self._inner, n)

    monkeypatch.setattr(sched, "_raw_db_conn",
                        lambda: _NoClose(db.connection().connection))
    sched._run_started_gig_waitlist_cleanup()
    assert _wl_count(db, 7119) == 0, (
        "a booked night kept its waitlist rows, which accumulate on every "
        "past gig -- these sweeps exist for exactly that")

# ── and only ONE thing tells the venue ──────────────────────────────────

def test_the_hourly_nag_is_gone_and_the_weekly_update_is_the_sender():
    """Two senders for one fact is how the owner got spammed.

    A source sweep rather than a behavioral test, deliberately: the thing
    being asserted is an ABSENCE, and the only way a second sender comes
    back is somebody writing one. Paired with a presence half, because an
    absence assertion whose search is broken passes for the wrong reason
    (CLAUDE.md, and this suite's own `date('now')` precedent).

    Comments and docstrings are stripped first: `payout_scheduler` carries
    a tombstone that NAMES the deleted function, and `venue_digest` and
    `scheduler` both explain in prose why it is gone -- a sweep that could
    not tell prose from code would have to choose between failing on those
    and being deleted.
    """
    import ast as _ast

    def _code_only(path):
        src = open(os.path.join(ROOT, path)).read()
        tree = _ast.parse(src)
        drop = set()
        for node in _ast.walk(tree):
            if isinstance(node, (_ast.Module, _ast.ClassDef, _ast.FunctionDef,
                                 _ast.AsyncFunctionDef)):
                if _ast.get_docstring(node, clean=False) is not None and node.body:
                    e = node.body[0]
                    drop.update(range(e.lineno, (e.end_lineno or e.lineno) + 1))
        keep = [ln.split("#")[0] for i, ln in enumerate(src.splitlines(), 1)
                if i not in drop]
        return "\n".join(keep)

    for path in ("backend/payout_scheduler.py", "backend/scheduler.py"):
        code = _code_only(path)
        assert "remind_unfinalized_picks" not in code, (
            f"{path} has a second unsent-pick sender again -- the weekly "
            f"venue update already carries this, and two senders is the "
            f"spam the owner reported")
        assert "PICK_REMINDER" not in code, f"{path} still has its windows"

    # THE PRESENCE HALF. Those absences are vacuous if the stripper ate
    # the file or the paths moved, so prove both files are still real and
    # still hold their OTHER nag -- the draft one, which stays.
    sched = _code_only("backend/scheduler.py")
    assert "remind_unpublished_drafts" in sched, (
        "the draft reminder vanished too, or the sweep is reading nothing")

    # And the weekly update really does carry the fact, off the predicate
    # the deleted sender used. Not a copy of that predicate here: this
    # asserts the ONE place it now lives is still the place.
    from backend.services import venue_digest as _vd
    assert hasattr(_vd, "_picked_but_unsent"), (
        "the weekly update lost the resolver that replaced the nag")
    assert "unsent_picks" in _code_only("backend/services/venue_digest.py"), (
        "the weekly update no longer builds the unsent-pick row")
