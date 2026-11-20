"""The venue can clear a settled preferred-artist record off its list.

2026-11-20, the owner:

    *"maybe on venue page, My Artists tab, under 'preferred status
    revoked/banned', on each row we should give the venue user a
    delete/trashcan button so they can remove artists they don't want to
    see there anymore?"*

`DELETE /api/preferred-artists/{id}`. What this file is really about is the
two states it REFUSES, because each refusal prevents a silent harm:

  * **pending** is a question waiting on this venue. Deleting it leaves the
    artist waiting forever on an answer that no longer exists anywhere.
    Deny is the way to say no, and Deny tells them.
  * **approved** is a live permission. Deleting the row strips booking
    access with no email, no notification and no trace on the artist's
    side. Revoke is the door, and Revoke tells them.

Both refusals name the button to use instead, because a 409 that only says
"cannot remove" sends the venue back to a screen where every option looks
the same.

And the blast radius: a venue tidying its own list does not get to edit the
artist's history. The gigs they played, the notifications they received and
their preferred rows at OTHER venues all have to survive, which is the last
test here.
"""
import itertools

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from starlette.requests import Request

from backend.routes import preferred_artists as pa


class _User:
    """The venue's own login."""
    id = 901


class _Other:
    """A different venue's login — same shape, no access here."""
    id = 902


_calls = itertools.count()


def _Req():
    """A REAL `starlette.requests.Request`, with a fresh client IP each
    call.

    slowapi evaluates `args[idx]` eagerly and rejects anything that is not
    a `starlette.requests.Request` -- a hand-rolled stub raises before the
    endpoint body runs. And the limiter's state is global at 20/minute, so
    a fixed IP would make whichever test ran last in the minute fail for a
    reason that has nothing to do with the code."""
    n = next(_calls)
    host = f"10.{n // 65536 % 256}.{n // 256 % 256}.{n % 256}"
    return Request({"type": "http", "http_version": "1.1",
                    "method": "DELETE", "path": "/api/preferred-artists/1",
                    "raw_path": b"/api/preferred-artists/1",
                    "query_string": b"", "root_path": "", "scheme": "http",
                    "headers": [(b"host", b"testserver")],
                    "client": (host, 1234),
                    "server": ("testserver", 80), "app": None})


@pytest.fixture
def pref_db(db):
    for col in ("request_note TEXT", "decision_note TEXT"):
        try:
            db.execute(text(f"ALTER TABLE preferred_artists ADD COLUMN {col}"))
        except Exception:
            db.rollback()
    db.execute(text(
        "INSERT INTO users (id, email, password_hash) VALUES "
        "(900, 'a@x.c', 'x'), (901, 'v@x.c', 'x'), (902, 'w@x.c', 'x')"))
    db.execute(text(
        "INSERT INTO artists (id, user_id, name) VALUES "
        "(90, 900, 'Fridays Past')"))
    db.execute(text(
        "INSERT INTO venues (id, user_id, venue_name) VALUES "
        "(91, 901, 'The Aztec Shawnee Theater'), (92, 902, 'Somewhere Else')"))
    db.commit()
    return db


def _row(db, status, pid=1, venue_id=91):
    db.execute(text(
        "INSERT INTO preferred_artists (id, venue_id, artist_id, status, "
        "request_note) VALUES (:id, :v, 90, :s, 'Hey, would love to play "
        "there!')"), {"id": pid, "v": venue_id, "s": status})
    db.commit()
    return pid


def _count(db, pid=1):
    return db.execute(text(
        "SELECT COUNT(*) FROM preferred_artists WHERE id = :id"),
        {"id": pid}).scalar()


# ── what it removes ────────────────────────────────────────────────────
@pytest.mark.parametrize("status", ["revoked", "denied"])
def test_a_settled_record_goes_when_the_venue_asks(pref_db, status):
    _row(pref_db, status)
    out = pa.forget_preferred_artist(1, _Req(), db=pref_db, user=_User())
    assert out["ok"] is True and out["deleted"] == 1
    assert _count(pref_db) == 0, (
        f"a {status} record must really go, not be tombstoned -- the artist "
        f"may ask again and the venue should see a fresh request")


def test_removing_a_record_twice_is_not_an_error(pref_db):
    """A double-click on a trashcan must not raise a red modal."""
    _row(pref_db, "revoked")
    pa.forget_preferred_artist(1, _Req(), db=pref_db, user=_User())
    out = pa.forget_preferred_artist(1, _Req(), db=pref_db, user=_User())
    assert out["ok"] is True and out["deleted"] == 0


# ── what it refuses, and whether it says why ───────────────────────────
def test_a_pending_request_is_refused_and_points_at_deny(pref_db):
    """The artist is waiting. Sweeping the row away answers them with
    silence, which is the one outcome the request flow exists to avoid."""
    _row(pref_db, "pending")
    with pytest.raises(HTTPException) as e:
        pa.forget_preferred_artist(1, _Req(), db=pref_db, user=_User())
    assert e.value.status_code == 409
    assert "Deny" in e.value.detail, e.value.detail
    assert "Fridays Past" in e.value.detail, (
        "the message should name the artist -- the venue is looking at a "
        "list of them")
    assert _count(pref_db) == 1, "a refused delete must not delete"


def test_an_approved_artist_is_refused_and_points_at_revoke(pref_db):
    """Deleting a live permission takes booking access away with no email,
    no notification and nothing on the artist's side to explain it."""
    _row(pref_db, "approved")
    with pytest.raises(HTTPException) as e:
        pa.forget_preferred_artist(1, _Req(), db=pref_db, user=_User())
    assert e.value.status_code == 409
    assert "Revoke" in e.value.detail, e.value.detail
    assert _count(pref_db) == 1


def test_an_unknown_status_is_refused_rather_than_assumed_settled(pref_db):
    """The allow-list is explicit, so a status added later is refused until
    somebody decides what removing it should mean."""
    _row(pref_db, "invited")
    with pytest.raises(HTTPException) as e:
        pa.forget_preferred_artist(1, _Req(), db=pref_db, user=_User())
    assert e.value.status_code == 409
    assert _count(pref_db) == 1


# ── authorization ──────────────────────────────────────────────────────
def test_another_venue_cannot_clear_this_venues_record(pref_db):
    """`check_venue_access` from `backend.utils`, imported rather than
    restated -- CLAUDE.md: a local copy of a gate is correct exactly until
    the real one is tightened."""
    _row(pref_db, "revoked")
    with pytest.raises(HTTPException) as e:
        pa.forget_preferred_artist(1, _Req(), db=pref_db, user=_Other())
    assert e.value.status_code in (401, 403, 404), e.value.status_code
    assert _count(pref_db) == 1


def test_the_gate_is_the_shared_one(pref_db):
    """Structural, because the test above passes just as well against a
    hand-rolled check that is missing `deleted_at IS NULL` -- the exact
    defect `flyers.py` carried across all 13 of its gates."""
    import inspect
    src = inspect.getsource(pa.forget_preferred_artist)
    assert "from backend.utils import check_venue_access" in src
    assert "check_venue_access(db, row[\"venue_id\"], user.id)" in src


# ── blast radius ───────────────────────────────────────────────────────
def test_it_touches_nothing_but_that_one_record(pref_db):
    """The artist's history is theirs. A venue clearing its own list must
    not reach into the gigs they played, the notifications they were sent,
    or their standing at another venue."""
    _row(pref_db, "revoked", pid=1, venue_id=91)
    _row(pref_db, "approved", pid=2, venue_id=92)       # another venue
    pref_db.execute(text(
        "INSERT INTO gigs (id, venue_id, date, status) VALUES "
        "(500, 91, '2026-01-05', 'booked')"))
    pref_db.execute(text(
        "INSERT INTO gig_slots (id, gig_id, slot_number, artist_id, status) "
        "VALUES (600, 500, 1, 90, 'booked')"))
    pref_db.execute(text(
        "INSERT INTO notifications (user_id, notification_type, title, "
        "message) VALUES (900, 'preferred_revoked', 'Preferred Status "
        "Revoked', 'The Aztec Shawnee Theater has revoked...')"))
    pref_db.commit()

    pa.forget_preferred_artist(1, _Req(), db=pref_db, user=_User())

    assert _count(pref_db, 1) == 0
    assert _count(pref_db, 2) == 1, "another venue's record was deleted"
    assert pref_db.execute(text(
        "SELECT COUNT(*) FROM gig_slots WHERE artist_id = 90")).scalar() == 1, (
        "the gig they played is history, not list clutter")
    assert pref_db.execute(text(
        "SELECT COUNT(*) FROM notifications WHERE user_id = 900")).scalar() == 1, (
        "the artist was told they were revoked; the venue does not get to "
        "un-tell them")


def test_the_hard_delete_is_logged(pref_db):
    """This is the second code path in the app that hard-deletes a
    `preferred_artists` row (`ban_artist` is the other), and that one logs
    with a `before` payload for exactly this reason: a missing row has to
    be traceable afterwards."""
    import inspect
    src = inspect.getsource(pa.forget_preferred_artist)
    assert "log_admin_action" in src
    assert "preferred_delete_by_venue" in src
    assert "before=dict(row)" in src, (
        "log the row before it goes, or the audit entry cannot say what was "
        "removed")
