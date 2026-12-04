"""Deleting a showcase, from the venue's side of it.

2026-12-01. The owner deleted a Dec 3 showcase and asked whether the
delete had worked. The artist's half had: the showcase, its RSVPs and the
calendar row were all gone. The VENUE's half had not.

`update_showcase`'s cancel branch has told every asked venue since
11-24 -- `notify_asked_venues_of_cancellation`, written for exactly this
-- and `delete_showcase` called none of it. The same event, reached by the
other button, told nobody. Two `showcase_venue_pitches` rows were live on
production when this was found, both pointing at a showcase deleted days
earlier, and one of them carried `reply = 'yes'`, an agreed pay figure,
a `claimed_venue_id` and a WORKING `reply_token`.

What that token could still do is the reason this file exists rather than
a tidy-up commit. Neither reader of a token joined the showcase:

    sc = db.execute(text("SELECT * FROM artist_showcases WHERE id = :i"),
                    {"i": row["showcase_id"]}).mappings().first()
    sc = dict(sc) if sc else {}

So `_pitch_reply_view` rendered the venue a decision screen with a blank
date, a blank time and a blank town -- and every guard in
`showcase_booking.confirm` reads off that same empty dict, so `gig_id` was
None, `status` was not `cancelled`, and a venue typing a date into the YES
form would have created a REAL gig: a charge on their card, a contract,
and the act booked for a night the act had deleted.

Four things are pinned here, and the third is the one that would quietly
come back:

  1. the pitches go with the showcase, from BOTH delete ends;
  2. a claimed venue is told, by the notice the cancel path already uses,
     and its Approve buttons go;
  3. an ORPHAN is still refused by both token readers -- the cascade above
     means no new orphans, which is precisely why nothing would notice if
     this check were deleted;
  4. a showcase already `cancelled` is not cancelled a second time, and
     `artist_blasts` is NOT swept (it is the artist's own send log and the
     rate limit reads it).
"""
import os
import tempfile
import uuid
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def Session():
    import importlib
    import backend.db as bdb

    path = Path(tempfile.gettempdir()) / f"gf-scdel-{uuid.uuid4().hex[:8]}.db"
    previous = os.environ.get("GIGSFILL_DB_PATH")
    try:
        os.environ["GIGSFILL_DB_PATH"] = str(path)
        importlib.reload(bdb)
        bdb.setup_database()
    finally:
        if previous is None:
            os.environ.pop("GIGSFILL_DB_PATH", None)
        else:
            os.environ["GIGSFILL_DB_PATH"] = previous
        importlib.reload(bdb)
    engine = create_engine(f"sqlite:///{path}")
    yield sessionmaker(bind=engine)
    engine.dispose()
    try:
        os.unlink(path)
    except OSError:
        pass


@pytest.fixture(scope="module", autouse=True)
def no_rate_limit():
    from backend.rate_limiter import limiter
    was, limiter.enabled = limiter.enabled, False
    yield
    limiter.enabled = was


@pytest.fixture(autouse=True)
def no_mail(monkeypatch):
    """Nothing leaves the process. The owner's standing rule for this repo
    is that a test must never put a real address on a transport."""
    sent = []
    import backend.email_service as es
    monkeypatch.setattr(es.EmailService, "send_email",
                        lambda self, *a, **k: sent.append((a, k)) or True,
                        raising=False)
    from backend.services import venue_pitch as vp
    monkeypatch.setattr(vp, "_email_venue_cancellation",
                        lambda *a, **k: sent.append(("cancel", a)), raising=False)
    return sent


@pytest.fixture
def db(Session):
    s = Session()
    yield s
    s.close()


class FakeUser:
    def __init__(self, uid, admin=False):
        self.id = uid
        self.is_admin = "true" if admin else "false"
        self.email = f"u{uid}@example.com"


def _user(db, label):
    suffix = uuid.uuid4().hex[:8]
    db.execute(text("INSERT INTO users (first_name, email, password) "
                    "VALUES (:n, :e, 'x')"),
               {"n": label, "e": f"{label}-{suffix}@example.com"})
    db.commit()
    return db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()


@pytest.fixture
def act(db):
    uid = _user(db, "act")
    db.execute(text("INSERT INTO artists (user_id, name, city, state) "
                    "VALUES (:u, 'The Cannons', 'Ventura', 'CA')"), {"u": uid})
    db.commit()
    aid = db.execute(text("SELECT id FROM artists ORDER BY id DESC LIMIT 1")).scalar()
    return {"user": FakeUser(uid), "artist_id": aid}


@pytest.fixture
def room(db):
    uid = _user(db, "room")
    db.execute(text("""INSERT INTO venues (user_id, venue_name, city, state,
                                           is_live)
                       VALUES (:u, 'The Aztec', 'Ventura', 'CA', 1)"""),
               {"u": uid})
    db.commit()
    vid = db.execute(text("SELECT id FROM venues ORDER BY id DESC LIMIT 1")).scalar()
    return {"user_id": uid, "venue_id": vid}


def _showcase(db, act, date="2027-03-03"):
    """A showcase and the calendar row behind it, through the real route."""
    from backend.routes import showcases as sc
    db.execute(text("""INSERT INTO artist_external_gigs
                         (artist_id, venue_name, venue_city, date)
                       VALUES (:a, 'TBD', 'Ventura', :d)"""),
               {"a": act["artist_id"], "d": date})
    db.commit()
    ext = db.execute(text("SELECT id FROM artist_external_gigs "
                          "ORDER BY id DESC LIMIT 1")).scalar()
    made = sc.create_showcase(
        payload={"title": "Spring run", "city": "Ventura", "state": "CA",
                 "target_date": date, "pitch": "Two sets.",
                 "target_headcount": 40, "external_gig_id": ext},
        user=act["user"], db=db)
    return int(made["id"]), int(ext)


def _pitch(db, act, showcase_id, room=None, reply=None, token=None,
           email="bookings@aztec.example"):
    """One `showcase_venue_pitches` row, as `send_member_ask` leaves it."""
    tok = token or ("tok" + uuid.uuid4().hex[:16])
    db.execute(text("""INSERT INTO showcase_venue_pitches
                         (artist_id, showcase_id, venue_name, venue_email,
                          subject, body, sent, reply_token, reply,
                          replied_at, agreed_pay, agreed_at,
                          claimed_venue_id)
                       VALUES (:a, :s, 'The Aztec', :e, 'Spring run',
                               'Would you have us?', 1, :t, :r,
                               CASE WHEN :r IS NULL THEN NULL
                                    ELSE CURRENT_TIMESTAMP END,
                               CASE WHEN :r = 'yes' THEN 350 ELSE NULL END,
                               CASE WHEN :r = 'yes' THEN CURRENT_TIMESTAMP
                                    ELSE NULL END,
                               :v)"""),
               {"a": act["artist_id"], "s": showcase_id, "e": email,
                "t": tok, "r": reply,
                "v": (room["venue_id"] if room else None)})
    db.commit()
    pid = db.execute(text("SELECT id FROM showcase_venue_pitches "
                          "ORDER BY id DESC LIMIT 1")).scalar()
    return int(pid), tok


def _ask_row(db, room, token):
    """The Activity Center row a member ask leaves, with its Approve pair."""
    db.execute(text("""INSERT INTO notifications
                         (user_id, notification_type, title, message,
                          venue_id, action_token, entity_type, entity_id)
                       VALUES (:u, 'showcase_ask', 'The Cannons asked',
                               'They want Mar 3.', :v, :t, 'venue', :v)"""),
               {"u": room["user_id"], "v": room["venue_id"], "t": token})
    db.commit()


def _pitches(db, showcase_id):
    return int(db.execute(
        text("SELECT COUNT(*) FROM showcase_venue_pitches "
             "WHERE showcase_id = :s"), {"s": showcase_id}).scalar() or 0)


# ── 1. the pitches go with the showcase, from both ends ───────────────────

def test_deleting_from_the_showcases_page_takes_the_pitches(db, act, room):
    from backend.routes import showcases as scr

    sid, _ext = _showcase(db, act)
    _pitch(db, act, sid, room=room, reply="yes")
    _pitch(db, act, sid, email="cold@elsewhere.example")
    assert _pitches(db, sid) == 2

    scr.delete_showcase(showcase_id=sid, user=act["user"], db=db)

    assert _pitches(db, sid) == 0, (
        "the showcase is gone and its pitches are not. `showcase_id` is NOT "
        "NULL on that table and every artist-facing surface reads the "
        "pitches BY showcase, so the act cannot see them -- but the "
        "`reply_token` still resolves for the venue."
    )


def test_deleting_the_calendar_row_takes_the_pitches_too(db, act, room):
    """The other end. Two buttons, one chokepoint (`showcase_cleanup`),
    which is the whole reason that module exists -- see its docstring on
    the 11-11 fix, when each button knew only its own half."""
    from backend.services import showcase_cleanup

    sid, ext = _showcase(db, act, date="2027-03-04")
    _pitch(db, act, sid, room=room, reply="yes")

    showcase_cleanup.purge_for_external_gig(db, act["artist_id"], ext)
    db.commit()

    assert _pitches(db, sid) == 0
    assert db.execute(text("SELECT COUNT(*) FROM artist_showcases "
                           "WHERE id = :s"), {"s": sid}).scalar() == 0


# ── 2. the venue is told, and its buttons go ──────────────────────────────

def test_the_venue_that_said_yes_is_told(db, act, room, no_mail):
    from backend.routes import showcases as scr

    sid, _ext = _showcase(db, act, date="2027-03-05")
    _pid, tok = _pitch(db, act, sid, room=room, reply="yes")
    _ask_row(db, room, tok)

    scr.delete_showcase(showcase_id=sid, user=act["user"], db=db)

    rows = db.execute(text("""SELECT title, message, entity_type, artist_id
                                FROM notifications
                               WHERE venue_id = :v
                                 AND notification_type = 'showcase_cancelled'"""),
                      {"v": room["venue_id"]}).mappings().all()
    assert rows, (
        "the venue said YES to this night, with a pay figure agreed, and "
        "deleting the showcase told it nothing. It keeps the night on its "
        "calendar banner and finds out by pressing Confirm."
    )
    # Named, because one user can own several acts and the title is
    # rendered with no substitution (CLAUDE.md: name the resolved act).
    assert "Cannons" in (rows[0]["title"] or ""), rows[0]["title"]
    assert rows[0]["entity_type"] == "venue", (
        "an in-app line is second person, so it reads correctly to exactly "
        "one side; unstamped it shows on the artist's page too")
    assert rows[0]["artist_id"] == act["artist_id"]

    assert db.execute(text("SELECT COUNT(*) FROM notifications "
                           "WHERE notification_type = 'showcase_ask' "
                           "AND action_token = :t"), {"t": tok}).scalar() == 0, (
        "the ask's Approve pair outlived the night it was about -- a dead "
        "button, which is the shape this repo keeps finding"
    )


def test_a_cold_pitch_nobody_claimed_tells_nobody(db, act, no_mail):
    """An unclaimed pitch went to an address with no GigsFill account.
    There is nobody to notify, and mailing a stranger again about a night
    they never answered is the pitch sending itself twice."""
    from backend.routes import showcases as scr

    sid, _ext = _showcase(db, act, date="2027-03-06")
    _pitch(db, act, sid, email="stranger@elsewhere.example")

    before = int(db.execute(text("SELECT COUNT(*) FROM notifications")).scalar())
    scr.delete_showcase(showcase_id=sid, user=act["user"], db=db)
    after = int(db.execute(text("SELECT COUNT(*) FROM notifications")).scalar())
    assert after == before
    assert _pitches(db, sid) == 0


def test_an_already_cancelled_showcase_is_not_cancelled_twice(db, act, room,
                                                              no_mail):
    """The act may cancel and THEN delete. The cancel branch has already
    mailed every claimed venue; a second notice is a second email about
    one withdrawal."""
    from backend.routes import showcases as scr

    sid, _ext = _showcase(db, act, date="2027-03-07")
    _pitch(db, act, sid, room=room, reply="yes")
    db.execute(text("UPDATE artist_showcases SET status = 'cancelled' "
                    "WHERE id = :s"), {"s": sid})
    db.commit()

    before = int(db.execute(
        text("SELECT COUNT(*) FROM notifications WHERE venue_id = :v "
             "AND notification_type = 'showcase_cancelled'"),
        {"v": room["venue_id"]}).scalar())
    scr.delete_showcase(showcase_id=sid, user=act["user"], db=db)
    after = int(db.execute(
        text("SELECT COUNT(*) FROM notifications WHERE venue_id = :v "
             "AND notification_type = 'showcase_cancelled'"),
        {"v": room["venue_id"]}).scalar())
    assert after == before, "told twice about one withdrawal"
    assert _pitches(db, sid) == 0, "the rows still go, notice or no notice"


# ── 3. an orphan is refused, not rendered ─────────────────────────────────
#
# Nothing creates one any more, which is exactly why this check would be
# deleted by a cleanup pass and nothing would fail. It is the guard for
# every row that predates the cascade above -- two were live when this
# was written.

def _orphan(db, act):
    sid, _ext = _showcase(db, act, date="2027-03-08")
    _pid, tok = _pitch(db, act, sid, reply="yes")
    db.execute(text("DELETE FROM artist_showcases WHERE id = :s"), {"s": sid})
    db.commit()
    return tok


def test_the_reply_page_refuses_a_pitch_whose_showcase_is_gone(db, act):
    from backend.routes import showcases as scr

    tok = _orphan(db, act)
    with pytest.raises(HTTPException) as err:
        scr._pitch_by_token(db, tok)
    assert err.value.status_code == 410, (
        "the page rendered with a blank date, a blank time and a blank "
        "town, because `_pitch_reply_view` reads the missing showcase as "
        "`{}` and carries on"
    )
    said = str(err.value.detail)
    assert "removed this showcase" in said, said
    assert "expired" not in said, (
        "the link has not expired -- it works, and the night is gone. "
        "Telling the venue its link is broken sends it looking for a new "
        "one: " + said
    )


def test_confirm_refuses_a_pitch_whose_showcase_is_gone(db, act, room):
    """The money half. Every guard in `confirm` reads off the showcase, so
    an empty one passes all of them: a venue typing a date into the YES
    form would have got a real gig -- charge, contract, act booked."""
    from backend.services import showcase_booking

    tok = _orphan(db, act)
    with pytest.raises(showcase_booking.ConfirmRefused) as err:
        showcase_booking._pitch(db, tok)
    assert err.value.status == 410, err.value.message

    # And through the public door, with a date filled in -- the shape that
    # would otherwise have reached `gigs`.
    before = int(db.execute(text("SELECT COUNT(*) FROM gigs")).scalar())
    with pytest.raises(showcase_booking.ConfirmRefused):
        showcase_booking.confirm(db, room["venue_id"], tok,
                                 FakeUser(room["user_id"]), pay=350,
                                 date="2027-03-08", start_time="19:00",
                                 end_time="22:00")
    assert int(db.execute(text("SELECT COUNT(*) FROM gigs")).scalar()) == before, (
        "a gig was created for a showcase that does not exist")


def test_a_live_pitch_still_resolves(db, act, room):
    """The inverted mutant: refusing everything would pass every test
    above. A pitch whose showcase is there must come back unchanged."""
    from backend.routes import showcases as scr
    from backend.services import showcase_booking

    sid, _ext = _showcase(db, act, date="2027-03-09")
    _pid, tok = _pitch(db, act, sid, room=room)

    row = scr._pitch_by_token(db, tok)
    assert int(row["showcase_id"]) == sid
    assert int(showcase_booking._pitch(db, tok)["showcase_id"]) == sid

    # And the view it feeds really carries the date, so "blank page" above
    # is a statement about the orphan and not about this function.
    view = scr._pitch_reply_view(db, row)
    assert view["date"] == "2027-03-09", view["date"]


# ── 4. what is deliberately NOT swept ─────────────────────────────────────

def test_the_blast_log_survives(db, act, room):
    """`artist_blasts` carries a nullable `showcase_id` and is read only
    ever BY ARTIST -- the daily send limit, the last-send time and the
    recipients offered back next time. A dangling id there is the act's
    own history of who they emailed, and deleting it would reset their
    rate limit and forget their list. Pinned so a "cascade everything"
    pass has to argue with this sentence."""
    from backend.routes import showcases as scr

    sid, _ext = _showcase(db, act, date="2027-03-10")
    db.execute(text("""INSERT INTO artist_blasts
                         (artist_id, showcase_id, subject, recipient_count,
                          sent_count, sent_at)
                       VALUES (:a, :s, 'Spring run', 12, 12,
                               CURRENT_TIMESTAMP)"""),
               {"a": act["artist_id"], "s": sid})
    db.commit()

    scr.delete_showcase(showcase_id=sid, user=act["user"], db=db)

    assert db.execute(text("SELECT COUNT(*) FROM artist_blasts "
                           "WHERE artist_id = :a"),
                      {"a": act["artist_id"]}).scalar() == 1


def test_the_rsvps_still_go(db, act):
    """Unchanged behavior, pinned beside the new one: the replies were
    given for this show and a list of addresses attached to nothing is a
    list nobody consented to."""
    from backend.routes import showcases as scr

    sid, _ext = _showcase(db, act, date="2027-03-11")
    db.execute(text("""INSERT INTO showcase_rsvps
                         (showcase_id, name, email, answer, party_size)
                       VALUES (:s, 'Ana', 'ana@example.com', 'yes', 2)"""),
               {"s": sid})
    db.commit()

    scr.delete_showcase(showcase_id=sid, user=act["user"], db=db)
    assert db.execute(text("SELECT COUNT(*) FROM showcase_rsvps "
                           "WHERE showcase_id = :s"), {"s": sid}).scalar() == 0


# ── the one reader, not two ───────────────────────────────────────────────

def test_only_one_place_reads_a_pitch_by_its_token():
    """Both readers had their own copy of the query, which is how the
    orphan case reached both of them. `venue_pitch.pitch_by_token` is the
    one answer now; a third copy is a third place to be wrong.

    Asked of the source because the failure is a DUPLICATE, and a
    duplicate that behaves correctly today is invisible to a behavioral
    test.
    """
    import ast
    import io

    offenders = []
    for rel in ("backend/routes/showcases.py",
                "backend/services/showcase_booking.py"):
        path = os.path.join(ROOT_DIR, rel)
        tree = ast.parse(io.open(path, encoding="utf-8").read())
        # Strip docstrings: this file's own prose quotes the SQL it
        # replaced, and so do both modules' (CLAUDE.md, twice bitten).
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                node.value = ""
        src = ast.unparse(tree)
        if "FROM showcase_venue_pitches WHERE reply_token" in src:
            offenders.append(rel)
    assert not offenders, (
        "a second reader of a pitch by its token: " + ", ".join(offenders))


# ── the warning before Delete (2026-12-01) ────────────────────────────────
#
# The owner: *"deleting a showcase gig by artist, if offer is out to venue
# or venue agreed to it, we need to alert artist with a popup, youre
# deleting a gig that you asked abc venue about or that abc venue agreed
# to, are you sure you want to delete?"*
#
# The server's half is one read: who is waiting on this night. The two
# dialogs are driven in tests/js/deleting_a_showcase_names_the_venue.js.

def test_the_impact_names_the_venue_that_agreed(db, act, room):
    from backend.routes import showcases as scr

    sid, _ext = _showcase(db, act, date="2027-04-01")
    _pitch(db, act, sid, room=room, reply="yes")

    out = scr.showcase_delete_impact(showcase_id=sid, user=act["user"], db=db)
    assert out["needs_warning"] is True
    assert out["agreed"] == ["The Aztec"], out
    assert out["waiting"] == [], out
    assert out["asked"] == ["The Aztec"], out


def test_an_unanswered_ask_is_a_warning_too(db, act, room):
    """The owner's first case: *"if offer is out to venue"*. Nothing has
    been agreed, and the question is still in somebody's inbox."""
    from backend.routes import showcases as scr

    sid, _ext = _showcase(db, act, date="2027-04-02")
    _pitch(db, act, sid, room=room, reply=None)

    out = scr.showcase_delete_impact(showcase_id=sid, user=act["user"], db=db)
    assert out["needs_warning"] is True
    assert out["waiting"] == ["The Aztec"], out
    assert out["agreed"] == [], out


def test_a_venue_that_passed_is_not_a_warning(db, act, room):
    """Nothing is being taken from a room that already said no, and a
    warning about it trains the artist to click through the one that
    matters."""
    from backend.routes import showcases as scr

    sid, _ext = _showcase(db, act, date="2027-04-03")
    _pitch(db, act, sid, room=room, reply="no")

    out = scr.showcase_delete_impact(showcase_id=sid, user=act["user"], db=db)
    assert out["needs_warning"] is False, out
    assert out["passed"] == ["The Aztec"], out
    assert out["asked"] == [], out


def test_a_send_that_failed_is_not_a_warning(db, act):
    """`sent = 0` is a send that never left. There is nothing to withdraw
    and nobody to surprise."""
    from backend.routes import showcases as scr

    sid, _ext = _showcase(db, act, date="2027-04-04")
    db.execute(text("""INSERT INTO showcase_venue_pitches
                         (artist_id, showcase_id, venue_name, venue_email,
                          sent, failure_reason, reply_token)
                       VALUES (:a, :s, 'Bar None', 'b@x.example', 0,
                               'mailbox full', 'tk' || :s)"""),
               {"a": act["artist_id"], "s": sid})
    db.commit()

    out = scr.showcase_delete_impact(showcase_id=sid, user=act["user"], db=db)
    assert out["needs_warning"] is False, out


def test_a_showcase_nobody_was_asked_about_warns_about_nothing(db, act):
    from backend.routes import showcases as scr

    sid, _ext = _showcase(db, act, date="2027-04-05")
    out = scr.showcase_delete_impact(showcase_id=sid, user=act["user"], db=db)
    # `silent` joined the shape on 2026-12-03: the rooms GigsFill will
    # NOT mail (asked, never answered, no account), so the dialog's "we
    # will email them" is said only about the ones it is true of.
    assert out == {"asked": [], "agreed": [], "waiting": [], "passed": [],
                   "silent": [], "needs_warning": False}, out


def test_a_member_ask_falls_back_to_the_venues_own_name(db, act, room):
    """`send_member_ask` stores NO `venue_name` and no address -- an artist
    must not be handed a venue person's email, and the artist picked the
    room out of our own search rather than typing it. So the name comes
    off the `venues` row, or the dialog says "a venue" about a room it
    could have named."""
    from backend.routes import showcases as scr

    sid, _ext = _showcase(db, act, date="2027-04-06")
    db.execute(text("""INSERT INTO showcase_venue_pitches
                         (artist_id, showcase_id, venue_name, venue_email,
                          sent, reply_token, claimed_venue_id)
                       VALUES (:a, :s, NULL, '', 1, 'mk' || :s, :v)"""),
               {"a": act["artist_id"], "s": sid, "v": room["venue_id"]})
    db.commit()

    out = scr.showcase_delete_impact(showcase_id=sid, user=act["user"], db=db)
    assert out["waiting"] == ["The Aztec"], out


def test_one_room_asked_twice_is_named_once(db, act, room):
    from backend.routes import showcases as scr

    sid, _ext = _showcase(db, act, date="2027-04-07")
    _pitch(db, act, sid, room=room, reply=None)
    _pitch(db, act, sid, room=room, reply="yes")

    out = scr.showcase_delete_impact(showcase_id=sid, user=act["user"], db=db)
    assert out["asked"] == ["The Aztec"], out


def test_another_artist_cannot_read_the_impact(db, act, room):
    """Showcase ids are sequential and guessable, and this answers with
    the names of rooms an act is talking to."""
    from backend.routes import showcases as scr

    sid, _ext = _showcase(db, act, date="2027-04-08")
    _pitch(db, act, sid, room=room, reply="yes")

    other_uid = _user(db, "other")
    db.execute(text("INSERT INTO artists (user_id, name, city, state) "
                    "VALUES (:u, 'Driftwood', 'Ojai', 'CA')"), {"u": other_uid})
    db.commit()

    with pytest.raises(HTTPException) as err:
        scr.showcase_delete_impact(showcase_id=sid, user=FakeUser(other_uid),
                                   db=db)
    assert err.value.status_code == 404, err.value.status_code
