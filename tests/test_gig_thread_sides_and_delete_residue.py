"""Two faults in the gig message thread, and one in what a delete leaves.

2026-11-21, the owner: *"While we're on messages, check the gig messages
too, make sure it is behaving properly."* It was not, in the same way the
pre-booking thread had not been the day before.

**`is_mine` was `sender_user_id = :uid`.** One user holds many entities
here, so a user who owns the venue AND the act booked on the gig saw the
whole thread as their own: every bubble the accent fill, on the right, no
sender name, reading as a monologue. That is exactly how gigs 463 and 507
rendered in production -- Venue Demo and the acts booked there are all on
user 1. `_get_user_role_for_gig` compounded it by checking the venue first
and stopping, so such a user could never read or write as the artist.

**`mark_read` had the same test**, and there it is worse than cosmetic:
`sender_user_id != :uid` marked the reader's OWN messages read and left the
ones they had just looked at unread forever, so neither badge ever settled.

And separately:

    *"I deleted Test Artist, make sure it is completely removed. because in
    venue demo activity center, i still see the preferred artist request
    from them. everything should be removed I would think."*

`entity_delete` swept twenty-odd tables and never touched `notifications`.
So a venue kept every card naming a deleted act -- including "X has
requested to become a preferred artist", whose Approve/Deny buttons pointed
at a `preferred_artists` row that same function had just deleted. That is
the inert-button defect of 2026-11-20 arriving by another route.
"""
import itertools

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from starlette.requests import Request

from backend.routes import messages as msg

_ids = itertools.count()


class _U:
    def __init__(self, uid):
        self.id = uid


def _req():
    n = next(_ids)
    return Request({"type": "http", "http_version": "1.1", "method": "POST",
                    "path": "/x", "raw_path": b"/x", "query_string": b"",
                    "root_path": "", "scheme": "http",
                    "headers": [(b"host", b"testserver")],
                    "client": (f"10.9.{n // 256 % 256}.{n % 256}", 1234),
                    "server": ("testserver", 80), "app": None})


@pytest.fixture
def gig_db(db):
    """One venue and one artist, BOTH on user 970 -- the shape that broke.
    User 971 owns the artist alone, for the ordinary case."""
    db.execute(text(
        "INSERT INTO users (id, email, password_hash) VALUES "
        "(970, 'both@x.c', 'x'), (971, 'artist@x.c', 'x')"))
    db.execute(text(
        "INSERT INTO venues (id, user_id, venue_name) VALUES "
        "(80, 970, 'Venue Demo')"))
    db.execute(text(
        "INSERT INTO artists (id, user_id, name) VALUES "
        "(81, 970, 'Fridays Past'), (82, 971, 'Someone Else')"))
    db.execute(text(
        "INSERT INTO gigs (id, venue_id, date, status, artist_id) VALUES "
        "(800, 80, '2026-12-05', 'booked', 81)"))
    db.execute(text(
        "INSERT INTO gig_slots (id, gig_id, slot_number, artist_id, status) "
        "VALUES (900, 800, 1, 81, 'booked'), (901, 800, 2, 82, 'booked')"))
    db.commit()
    return db


def _msg(db, sender_type, uid, body, entity_id, read=0, target=81):
    """`target_artist_id` matters: an artist's view of a gig thread is
    scoped to their own thread, and a venue message with no target belongs
    to none of them. `send_message` always sets it, so the fixture does
    too -- without it the artist-side read came back one message short and
    looked like the side filter was broken."""
    db.execute(text(
        "INSERT INTO gig_messages (gig_id, sender_user_id, sender_type, "
        "sender_name, body, is_read, sender_entity_id, target_artist_id) "
        "VALUES (800, :uid, :st, 'X', :body, :rd, :eid, :tgt)"),
        {"uid": uid, "st": sender_type, "body": body, "rd": read,
         "eid": entity_id,
         "tgt": target if sender_type == "venue" else None})
    db.commit()


# ── which hat is the reader wearing? ───────────────────────────────────
def test_a_both_sides_user_can_read_as_the_artist(gig_db):
    role, eid, name = msg._get_user_role_for_gig(gig_db, 800, 970,
                                                 prefer="artist")
    assert role == "artist" and eid == 81, (role, eid, name)


def test_the_same_user_can_read_as_the_venue(gig_db):
    role, eid, _ = msg._get_user_role_for_gig(gig_db, 800, 970,
                                              prefer="venue")
    assert role == "venue" and eid == 80


def test_no_preference_still_resolves_venue_first(gig_db):
    """Every existing caller passes nothing, so the fallback must not
    move."""
    assert msg._get_user_role_for_gig(gig_db, 800, 970)[0] == "venue"
    assert msg._get_user_role_for_gig(gig_db, 800, 971)[0] == "artist"


def test_asking_for_a_side_you_do_not_hold_gets_the_one_you_do(gig_db):
    """A preference is a hat, not an identity claim."""
    assert msg._get_user_role_for_gig(gig_db, 800, 971, prefer="venue")[0] \
        == "artist"


def test_a_stranger_is_still_refused(gig_db):
    gig_db.execute(text(
        "INSERT INTO users (id, email, password_hash) VALUES "
        "(979, 'nobody@x.c', 'x')"))
    gig_db.commit()
    for want in (None, "venue", "artist"):
        with pytest.raises(HTTPException):
            msg._get_user_role_for_gig(gig_db, 800, 979, prefer=want)


# ── whose bubble is it? ────────────────────────────────────────────────
def test_the_thread_does_not_read_as_a_monologue(gig_db):
    """The production symptom on gigs 463 and 507: both messages came back
    `is_mine=1` for the same user, so the venue saw the artist's message as
    its own."""
    _msg(gig_db, "venue", 970, "see you friday", 80)
    _msg(gig_db, "artist", 970, "on our way", 81)

    out = msg.get_messages(800, user=_U(970), db=gig_db)
    mine = {m["body"]: m["is_mine"] for m in out["messages"]}
    assert mine == {"see you friday": 1, "on our way": 0}, (
        "reading as the venue, only the venue's message is mine: %r" % mine)

    out = msg.get_messages(800, as_side="artist", user=_U(970), db=gig_db)
    mine = {m["body"]: m["is_mine"] for m in out["messages"]}
    assert mine == {"see you friday": 0, "on our way": 1}, (
        "reading as the artist, the other way round: %r" % mine)


def test_an_ordinary_single_entity_user_is_unaffected(gig_db):
    """The guarantee that makes the change safe: someone who holds one side
    sees exactly what they saw before."""
    _msg(gig_db, "venue", 970, "hello", 80, target=82)
    out = msg.get_messages(800, user=_U(971), db=gig_db)
    assert [m["is_mine"] for m in out["messages"]] == [0]


# ── mark-read marks the OTHER side ─────────────────────────────────────
def test_reading_as_the_venue_clears_the_artists_messages(gig_db):
    _msg(gig_db, "venue", 970, "mine", 80)
    _msg(gig_db, "artist", 970, "theirs", 81)
    msg.mark_read(800, user=_U(970), db=gig_db)
    rows = dict(gig_db.execute(text(
        "SELECT sender_type, SUM(is_read) FROM gig_messages GROUP BY "
        "sender_type")).all())
    assert rows["artist"] == 1, "the artist's message should now be read"
    assert rows["venue"] == 0, (
        "the reader's own message must not be marked read -- that is how "
        "the badge stopped settling")


def test_reading_as_the_artist_clears_the_venues_messages(gig_db):
    _msg(gig_db, "venue", 970, "mine", 80)
    _msg(gig_db, "artist", 970, "theirs", 81)
    msg.mark_read(800, as_side="artist", user=_U(970), db=gig_db)
    rows = dict(gig_db.execute(text(
        "SELECT sender_type, SUM(is_read) FROM gig_messages GROUP BY "
        "sender_type")).all())
    assert rows["venue"] == 1 and rows["artist"] == 0


# ── the badge counts the other side ────────────────────────────────────
def test_the_badge_counts_a_message_from_the_users_own_other_entity(gig_db):
    """A venue messaging an act it also owns lit up nothing, because the
    count excluded the user's own rows."""
    _msg(gig_db, "venue", 970, "from the venue", 80)
    got = msg.unread_count(artist_id=81, user=_U(970), db=gig_db)
    assert got["unread"] == 1, got
    assert msg.unread_count(venue_id=80, user=_U(970), db=gig_db)["unread"] == 0


def test_the_sender_writes_in_the_hat_the_page_gives_it(gig_db):
    """`send_message` resolved the side by lookup too, so a both-sides user
    could only ever speak as the venue."""
    msg.send_message(_req(), 800, {"body": "hello from the act",
                                   "as": "artist"},
                     user=_U(970), db=gig_db)
    row = gig_db.execute(text(
        "SELECT sender_type FROM gig_messages WHERE gig_id = 800")
    ).mappings().first()
    assert row["sender_type"] == "artist", row


# ── what a delete leaves behind ────────────────────────────────────────
@pytest.fixture
def del_db(db):
    # `delete_venue` sweeps ~20 tables, several with an UNGUARDED DELETE,
    # and the fixture schema carries only the core ones. Created empty here
    # so the cascade reaches the part this file is about rather than
    # stopping on a missing table that production has.
    for _t, _cols in (
        ("venue_media", "id INTEGER PRIMARY KEY, venue_id INTEGER"),
        ("entity_invitations",
         "id INTEGER PRIMARY KEY, entity_type TEXT, entity_id INTEGER"),
        ("venue_email_notifications", "id INTEGER PRIMARY KEY, venue_id INTEGER"),
        ("entity_payment_settings",
         "id INTEGER PRIMARY KEY, entity_type TEXT, entity_id INTEGER"),
        ("venue_payment_overrides", "id INTEGER PRIMARY KEY, venue_id INTEGER"),
        ("artist_media", "id INTEGER PRIMARY KEY, artist_id INTEGER"),
        ("gig_waitlist",
         "id INTEGER PRIMARY KEY, artist_id INTEGER, gig_id INTEGER, notified INTEGER"),
    ):
        try:
            db.execute(text(f"CREATE TABLE IF NOT EXISTS {_t} ({_cols})"))
        except Exception:
            db.rollback()
    db.commit()
    db.execute(text(
        "INSERT INTO users (id, email, password_hash) VALUES "
        "(990, 'v@x.c', 'x'), (991, 'a@x.c', 'x')"))
    db.execute(text(
        "INSERT INTO venues (id, user_id, venue_name) VALUES "
        "(85, 990, 'Venue Demo')"))
    db.execute(text(
        "INSERT INTO artists (id, user_id, name) VALUES "
        "(86, 991, 'Test Artist'), (87, 991, 'Another Act')"))
    # The card the owner was still seeing, plus one about a DIFFERENT act
    # that has to survive.
    db.execute(text(
        "INSERT INTO notifications (user_id, notification_type, title, "
        "message, venue_id, artist_id, entity_type, entity_id) VALUES "
        "(990, 'preferred_request', 'New Preferred Artist Request', "
        " 'Test Artist has requested to become a preferred artist', "
        " 85, 86, 'venue', 85),"
        "(990, 'preferred_request', 'New Preferred Artist Request', "
        " 'Another Act has requested to become a preferred artist', "
        " 85, 87, 'venue', 85),"
        "(991, 'preferred_approved', 'Preferred Status Approved!', "
        " 'Venue Demo has approved you', 85, 86, 'artist', 86)"))
    db.execute(text(
        "INSERT INTO preferred_artists (id, venue_id, artist_id, status) "
        "VALUES (50, 85, 86, 'pending')"))
    db.commit()
    return db


def _count(db, where):
    return db.execute(text(
        "SELECT COUNT(*) FROM notifications WHERE " + where)).scalar()


def test_deleting_an_artist_takes_its_notifications_with_it(del_db):
    from backend.services import entity_delete
    entity_delete.delete_artist(del_db, 86, 991)
    del_db.commit()

    assert _count(del_db, "artist_id = 86") == 0, (
        "the venue still has a card naming the deleted act -- and its "
        "Approve button points at a preferred_artists row this delete "
        "removed")
    assert _count(del_db, "entity_type='artist' AND entity_id=86") == 0
    assert _count(del_db, "artist_id = 87") == 1, (
        "another act's card must survive: the sweep is keyed on the artist, "
        "never on the user, because one user holds many entities")


def test_deleting_a_venue_takes_its_notifications_with_it(del_db):
    """The mirror. An artist kept every card naming a venue that is gone."""
    from backend.services import entity_delete
    entity_delete.delete_venue(del_db, 85, 990)
    del_db.commit()
    assert _count(del_db, "venue_id = 85") == 0
    assert _count(del_db, "entity_type='venue' AND entity_id=85") == 0


def test_the_activity_center_skips_a_tombstoned_party(del_db):
    """Second line of defense, and it earns its place: the artist delete is
    a SOFT delete, and rows written before the sweep existed are still out
    there. A card about a "[Deleted]" party cannot be acted on."""
    from backend.routes import notifications as nt
    del_db.execute(text(
        "UPDATE artists SET deleted_at = '2026-11-21 00:00:00', "
        "name = '[Deleted] Test Artist' WHERE id = 86"))
    del_db.commit()

    rows = nt.get_notifications(user=_U(990), db=del_db)
    names = [r.get("artist_name") for r in rows]
    assert "[Deleted] Test Artist" not in names, names
    assert "Another Act" in names, (
        "the live act's card must still be there: %r" % names)
