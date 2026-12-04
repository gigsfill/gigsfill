"""The venue that agreed to a showcase, and never signed up.

2026-12-03, the owner: *"Fridays Past, i just deleted a Showcase gig
that and popup said venue would be notified, etc...I deleted it, Venue
did not receive an email."*

He had reported the same thing on 12-01 and it had been fixed -- or so
the commit said. `showcase_cleanup._asked_venues` was written that day
for exactly this case, calls
`venue_pitch.notify_asked_venues_of_cancellation` before it deletes
anything, and is reached by BOTH delete doors. It ran. It mailed nobody.

The notice filtered on `p.claimed_venue_id IS NOT NULL`, on the
reasoning that an unclaimed pitch went to a cold address with nobody on
GigsFill to notify. That reasoning holds for an ask nobody answered and
is **exactly inverted for the one that matters**: a cold pitch is
answered through `reply_token`, which needs no account at all, so the
room that read the email, pressed YES and settled a pay figure on the
reply page is the room MOST likely to have no `claimed_venue_id` -- and
was the only party the withdrawal never reached. A venue with a GigsFill
login got the mail; the venue that had actually agreed did not.

So the split is not "did they claim" and not "did they answer" -- it is
**will GigsFill tell them**, and this file pins both sides of it:

  * a venue that said YES is mailed, claimed or not, at the address the
    ask itself went to;
  * an UNANSWERED cold ask is still not mailed, because a second
    unsolicited message to a room that ignored the first is the pitch
    sending itself twice -- the one thing `venue_pitch` is built to
    avoid;
  * and `GET /delete-impact` therefore reports that group as `silent`,
    so the dialog's *"We will email them"* is made only about the rooms
    it is true of. A promise the code does not keep is what this was
    reported as, twice.

Nothing here reaches a transport: `backend.scheduler.send_email` is
replaced, and what the test reads is the ADDRESS LIST that the real
`_email_venue_cancellation` built. Stubbing that function instead -- as
the sibling file does, correctly, for its own purposes -- would pass
against the bug, since the bug is which rows reach it.
"""
import os
import tempfile
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker


@pytest.fixture(scope="module")
def Session():
    import importlib
    import backend.db as bdb

    path = Path(tempfile.gettempdir()) / f"gf-scyes-{uuid.uuid4().hex[:8]}.db"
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
def mail(monkeypatch):
    """Intercept the TRANSPORT, not the sender.

    `_email_venue_cancellation` resolves `send_email` from
    `backend.scheduler` inside the function, so patching the attribute
    there catches it. Every address the real code would have written to
    lands in this list and nowhere else.
    """
    sent = []

    def _fake_send(cfg, addr, subject, html, **kw):
        sent.append({"to": addr, "subject": subject, "html": html,
                     "template_key": kw.get("template_key")})
        return True

    import backend.scheduler as sched
    monkeypatch.setattr(sched, "send_email", _fake_send, raising=False)
    # The in-app half writes rows, which is fine, but it must not try to
    # mail anything of its own.
    import backend.email_service as es
    monkeypatch.setattr(es.EmailService, "send_email",
                        lambda self, *a, **k: True, raising=False)
    return sent


@pytest.fixture
def db(Session):
    s = Session()
    yield s
    s.close()


class FakeUser:
    def __init__(self, uid):
        self.id = uid
        self.is_admin = "false"
        self.email = f"u{uid}@example.com"


def _user(db, label):
    suffix = uuid.uuid4().hex[:8]
    db.execute(text("INSERT INTO users (first_name, email, password) "
                    "VALUES (:n, :e, 'x')"),
               {"n": label, "e": f"{label}-{suffix}@example.com"})
    db.commit()
    return db.execute(
        text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()


@pytest.fixture
def act(db):
    uid = _user(db, "act")
    db.execute(text("INSERT INTO artists (user_id, name, city, state) "
                    "VALUES (:u, 'Fridays Past', 'Ventura', 'CA')"),
               {"u": uid})
    db.commit()
    aid = db.execute(
        text("SELECT id FROM artists ORDER BY id DESC LIMIT 1")).scalar()
    return {"user": FakeUser(uid), "artist_id": aid}


@pytest.fixture
def member_room(db):
    """A venue WITH a GigsFill account -- the only kind the old notice
    could reach."""
    uid = _user(db, "room")
    db.execute(text("""INSERT INTO venues (user_id, venue_name, city, state,
                                           is_live)
                       VALUES (:u, 'The Aztec', 'Ventura', 'CA', 1)"""),
               {"u": uid})
    db.commit()
    vid = db.execute(
        text("SELECT id FROM venues ORDER BY id DESC LIMIT 1")).scalar()
    return {"user_id": uid, "venue_id": vid,
            "email": db.execute(text("SELECT email FROM users WHERE id = :u"),
                                {"u": uid}).scalar()}


def _showcase(db, act, date="2027-03-03"):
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


def _pitch(db, act, showcase_id, *, email, reply=None, venue_id=None,
           sent=1, name="The Aztec"):
    tok = "tok" + uuid.uuid4().hex[:16]
    db.execute(text("""INSERT INTO showcase_venue_pitches
                         (artist_id, showcase_id, venue_name, venue_email,
                          subject, body, sent, reply_token, reply,
                          replied_at, agreed_pay, agreed_at,
                          claimed_venue_id)
                       VALUES (:a, :s, :n, :e, 'Spring run',
                               'Would you have us?', :sent, :t, :r,
                               CASE WHEN :r IS NULL THEN NULL
                                    ELSE CURRENT_TIMESTAMP END,
                               CASE WHEN :r = 'yes' THEN 350 ELSE NULL END,
                               CASE WHEN :r = 'yes' THEN CURRENT_TIMESTAMP
                                    ELSE NULL END,
                               :v)"""),
               {"a": act["artist_id"], "s": showcase_id, "e": email,
                "t": tok, "r": reply, "v": venue_id, "sent": sent,
                "n": name})
    db.commit()
    return tok


def _addrs(sent):
    return sorted(m["to"] for m in sent)


# ── the reported bug ────────────────────────────────────────────────────

def test_a_cold_room_that_said_yes_is_mailed(db, act, mail):
    """The owner's case, exactly: YES through the reply link, no account.

    Delete the fix and this is the test that goes red -- it is the only
    one here whose row has no `claimed_venue_id` and a `reply` of yes.
    """
    sid, _ext = _showcase(db, act)
    _pitch(db, act, sid, email="bookings@aztec.example", reply="yes")

    from backend.services import venue_pitch as vp
    told = vp.notify_asked_venues_of_cancellation(db, sid)

    assert told == 1, "the room that agreed must be counted as told"
    assert _addrs(mail) == ["bookings@aztec.example"], (
        "the notice goes to the address the ask itself went to")
    assert mail[0]["template_key"] == "showcase_cancelled_venue"


def test_the_yes_wording_reaches_that_room(db, act, mail):
    """`said_yes` is the flag the template branches on, and it has to be
    the YES arm for a room that agreed -- the other arm says *"there is
    nothing to answer"*, which is false of a night they committed to."""
    sid, _ext = _showcase(db, act)
    _pitch(db, act, sid, email="bookings@aztec.example", reply="yes")
    from backend.services import venue_pitch as vp
    vp.notify_asked_venues_of_cancellation(db, sid)
    assert mail, "nothing was sent"
    body = mail[0]["html"].lower()
    assert "said yes" in body or "you said yes" in body, body[:400]


# ── the rule that must NOT widen with it ────────────────────────────────

def test_an_unanswered_cold_ask_is_still_not_mailed(db, act, mail):
    """The anti-spam rule, and the reason this is not simply "mail
    everyone we asked". Nobody at this room agreed to anything or is
    holding a date; a second unsolicited email about a night they ignored
    is the pitch sending itself twice."""
    sid, _ext = _showcase(db, act)
    _pitch(db, act, sid, email="quiet@room.example", reply=None)
    from backend.services import venue_pitch as vp
    assert vp.notify_asked_venues_of_cancellation(db, sid) == 0
    assert mail == []


def test_a_mixed_case_yes_is_still_a_yes(db, act, mail):
    """The WHERE clause LOWER()s and the wording test did not, so a row
    stored 'Yes' was selected and then told *"there is nothing to
    answer"* about a night it had committed to. The same case trap
    `booking_mode.normalize` exists for."""
    sid, _ext = _showcase(db, act)
    _pitch(db, act, sid, email="bookings@aztec.example", reply="Yes")
    from backend.services import venue_pitch as vp
    assert vp.notify_asked_venues_of_cancellation(db, sid) == 1
    assert "said yes" in mail[0]["html"].lower()


def test_a_cold_no_is_not_mailed_either(db, act, mail):
    """A room that passed is not holding the date and never was."""
    sid, _ext = _showcase(db, act)
    _pitch(db, act, sid, email="nope@room.example", reply="no")
    from backend.services import venue_pitch as vp
    assert vp.notify_asked_venues_of_cancellation(db, sid) == 0
    assert mail == []


def test_a_member_venue_is_still_mailed_and_still_gets_a_row(db, act,
                                                             member_room,
                                                             mail):
    """The half that already worked. Widening the query must not cost the
    in-app notice, which only a venue with an account can have."""
    sid, _ext = _showcase(db, act)
    _pitch(db, act, sid, email="", reply=None,
           venue_id=member_room["venue_id"])
    from backend.services import venue_pitch as vp
    assert vp.notify_asked_venues_of_cancellation(db, sid) == 1
    assert _addrs(mail) == [member_room["email"]]
    assert db.execute(
        text("""SELECT COUNT(*) FROM notifications
                 WHERE notification_type = 'showcase_cancelled'
                   AND venue_id = :v"""),
        {"v": member_room["venue_id"]}).scalar() == 1


def test_a_member_ask_with_no_address_is_not_a_cold_room(db, act, mail):
    """`send_member_ask` stores an EMPTY `venue_email` on purpose, so an
    artist is never handed a venue person's address. An unclaimed row
    with no address is therefore one of those before the venue opened it
    -- there is nowhere to send and no account to notify, and the old
    code's `int(None)` would have raised here."""
    sid, _ext = _showcase(db, act)
    _pitch(db, act, sid, email="", reply="yes")
    from backend.services import venue_pitch as vp
    assert vp.notify_asked_venues_of_cancellation(db, sid) == 0
    assert mail == []


def test_two_asks_to_one_inbox_are_one_notice(db, act, mail):
    """The de-duplication used to be by venue id, which is NULL for every
    cold row -- so without an address key two asks to the same booker
    would each send."""
    sid, _ext = _showcase(db, act)
    _pitch(db, act, sid, email="bookings@aztec.example", reply="yes")
    _pitch(db, act, sid, email="BOOKINGS@Aztec.Example", reply="yes")
    from backend.services import venue_pitch as vp
    assert vp.notify_asked_venues_of_cancellation(db, sid) == 1
    assert len(mail) == 1


def test_a_night_that_became_a_real_gig_is_left_alone(db, act, member_room,
                                                      mail):
    """Unchanged, and load-bearing: the gig is the source of truth from
    that point and its own cancel path sends the notices."""
    sid, _ext = _showcase(db, act)
    db.execute(text("""INSERT INTO gigs (venue_id, date, start_time,
                                         end_time, pay, status)
                       VALUES (:v, '2027-03-03', '20:00', '23:00', 350,
                               'booked')"""),
               {"v": member_room["venue_id"]})
    db.commit()
    gid = db.execute(
        text("SELECT id FROM gigs ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(text("UPDATE artist_showcases SET gig_id = :g WHERE id = :i"),
               {"g": gid, "i": sid})
    db.commit()
    _pitch(db, act, sid, email="bookings@aztec.example", reply="yes")
    from backend.services import venue_pitch as vp
    assert vp.notify_asked_venues_of_cancellation(db, sid) == 0
    assert mail == []


# ── the delete path, end to end ─────────────────────────────────────────

def test_deleting_the_showcase_tells_the_room_that_agreed(db, act, mail):
    """Through the real door the owner pressed. `_asked_venues` runs
    before the rows go, so a notice that reads its variables off them has
    to fire here or not at all."""
    sid, ext = _showcase(db, act)
    _pitch(db, act, sid, email="bookings@aztec.example", reply="yes")
    from backend.routes import showcases as sc
    sc.delete_showcase(showcase_id=sid, user=act["user"], db=db)
    assert _addrs(mail) == ["bookings@aztec.example"]
    assert db.execute(
        text("SELECT COUNT(*) FROM showcase_venue_pitches "
             "WHERE showcase_id = :i"), {"i": sid}).scalar() == 0


def test_the_calendar_door_tells_it_too(db, act, mail):
    """The other Delete -- `artist-external-gigs.js`'s, on the gig itself
    -- reaches the same `showcase_cleanup`. Two doors, one notice."""
    sid, ext = _showcase(db, act)
    _pitch(db, act, sid, email="bookings@aztec.example", reply="yes")
    from backend.routes import artist_external_gigs as aeg
    aeg.delete_external_gig(artist_id=act["artist_id"], ext_id=ext,
                            user=act["user"], db=db)
    assert _addrs(mail) == ["bookings@aztec.example"]


# ── the promise the dialog makes ────────────────────────────────────────

def test_delete_impact_separates_who_will_be_told(db, act, member_room):
    """`silent` is the group the notice deliberately skips, and the
    dialog's *"We will email them"* is made only about the others. The
    three buckets here are the three outcomes of the sender above, which
    is the whole reason they share this one classification."""
    from backend.routes import showcases as sc
    sid, _ext = _showcase(db, act)
    _pitch(db, act, sid, email="agreed@room.example", reply="yes",
           name="Agreed Room")
    _pitch(db, act, sid, email="quiet@room.example", reply=None,
           name="Quiet Room")
    _pitch(db, act, sid, email="", reply=None, name="Member Room",
           venue_id=member_room["venue_id"])
    _pitch(db, act, sid, email="no@room.example", reply="no",
           name="Passed Room")

    impact = sc.showcase_delete_impact(showcase_id=sid, user=act["user"],
                                       db=db)
    assert impact["agreed"] == ["Agreed Room"]
    assert impact["waiting"] == ["Member Room"], (
        "an unanswered ask IS mailed when the venue has an account")
    assert impact["silent"] == ["Quiet Room"]
    assert impact["passed"] == ["Passed Room"]
    assert impact["needs_warning"] is True


def test_a_failed_send_is_in_no_bucket(db, act):
    """`sent = 0` never reached anybody, so there is nothing to withdraw
    and nothing to warn about -- it must not land in `silent` either,
    which would tell the artist to go and explain a message that was
    never delivered."""
    from backend.routes import showcases as sc
    sid, _ext = _showcase(db, act)
    _pitch(db, act, sid, email="bounced@room.example", reply=None, sent=0,
           name="Bounced Room")
    impact = sc.showcase_delete_impact(showcase_id=sid, user=act["user"],
                                       db=db)
    assert impact["silent"] == []
    assert impact["asked"] == []
    assert impact["needs_warning"] is False


def test_impact_and_sender_agree_on_every_shape(db, act, member_room, mail):
    """The generalisable check, and the one that would have caught the
    original bug: for each pitch shape, does the bucket the artist is
    shown match whether a mail actually goes out? The dialog was the
    only place the promise existed, so nothing compared the two.
    """
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp

    shapes = [
        # (kwargs, expected bucket, is a mail sent)
        ({"email": "yes-cold@room.example", "reply": "yes"},
         "agreed", True),
        ({"email": "", "reply": "yes",
          "venue_id": member_room["venue_id"]}, "agreed", True),
        ({"email": "", "reply": None,
          "venue_id": member_room["venue_id"]}, "waiting", True),
        ({"email": "quiet@room.example", "reply": None}, "silent", False),
    ]
    for kwargs, bucket, mails in shapes:
        sid, _ext = _showcase(db, act)
        _pitch(db, act, sid, name="A Room", **kwargs)
        impact = sc.showcase_delete_impact(showcase_id=sid,
                                           user=act["user"], db=db)
        assert impact[bucket] == ["A Room"], (
            f"{kwargs} should be {bucket}, got {impact}")
        before = len(mail)
        vp.notify_asked_venues_of_cancellation(db, sid)
        got = len(mail) > before
        assert got is mails, (
            f"{kwargs}: impact says {bucket} but mail sent = {got}")
