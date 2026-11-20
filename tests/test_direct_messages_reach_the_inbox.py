"""A pre-booking message has to arrive somewhere the recipient can read it.

2026-11-20, the owner:

    *"Messages in header, I sent Test Artist New a Message from the
    Activity Center alert when they asked for preferred status. it sent,
    but Test Artist New did not receive it in the Messages."*

It really had sent. `venue_artist_messages` held the row, correctly
addressed (venue 21 → artist 38, `sender_type='venue'`, unread). The defect
was on the reading side, and it was total:

  * `GET /api/me/messages` -- everything behind the header Messages
    button -- read **only** `gig_messages`. A thread with no gig between
    the two sides was in nobody's list, on either side.
  * The only reader for these threads was `openArtistChatModal`, wired to
    buttons on the venue's Activity Center and My Artists tab. The artist
    was never given a door to it at all.
  * And `/api/me/messages/unread-count` *did* count them (it always has),
    so the artist could see a badge saying something had arrived with
    nothing to open. Worse than silence.

So the inbox merges pair threads now, and these tests pin the thing that
was missing rather than the thing that worked: the ARTIST side of a thread
the venue started.
"""
import pytest
from sqlalchemy import text

from backend.routes import messages as msg


class _U:
    def __init__(self, uid):
        self.id = uid


@pytest.fixture
def pair_db(db):
    # Created here, in the test SESSION. `_ensure_pair_messages_table`
    # goes through `backend.db.get_db_connection()` -- the real database
    # file -- so calling it from a test would create the table in
    # production and still leave the in-memory fixture without one.
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS venue_artist_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            sender_user_id INTEGER NOT NULL,
            sender_type TEXT NOT NULL,
            sender_name TEXT NOT NULL DEFAULT '',
            body TEXT NOT NULL,
            is_read INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )"""))
    msg._PAIR_TABLE_READY = True   # don't let the endpoint reach for the
                                   # real database mid-test
    db.execute(text(
        "INSERT INTO users (id, email, password_hash) VALUES "
        "(960, 'venue@x.c', 'x'), (961, 'artist@x.c', 'x'), "
        "(962, 'stranger@x.c', 'x'), (963, 'bandmate@x.c', 'x')"))
    db.execute(text(
        "INSERT INTO venues (id, user_id, venue_name) VALUES "
        "(98, 960, 'The Aztec Shawnee Theater')"))
    db.execute(text(
        "INSERT INTO artists (id, user_id, name) VALUES "
        "(99, 961, 'Test Artist New')"))
    db.execute(text(
        "INSERT INTO entity_users (user_id, entity_type, entity_id, role) "
        "VALUES (963, 'artist', 99, 'member')"))
    db.commit()
    return db


def _send(db, body="Sending a message from Aztec", sender="venue",
          uid=960, name="The Aztec Shawnee Theater"):
    db.execute(text(
        "INSERT INTO venue_artist_messages (venue_id, artist_id, "
        "sender_user_id, sender_type, sender_name, body, is_read) "
        "VALUES (98, 99, :uid, :st, :nm, :body, 0)"),
        {"uid": uid, "st": sender, "nm": name, "body": body})
    db.commit()


def _inbox(db, uid, **kw):
    return msg.get_inbox(user=_U(uid), db=db, **kw)


# ── the report ─────────────────────────────────────────────────────────
def test_the_artist_receives_a_message_the_venue_sent(pair_db):
    """The whole bug in one test. Before this, the artist's inbox was
    empty while the badge counted the message."""
    _send(pair_db)
    rows = _inbox(pair_db, 961)
    assert len(rows) == 1, (
        "the artist's inbox is still empty -- a pre-booking thread reaches "
        "no list: %r" % rows)
    r = rows[0]
    assert r["body"] == "Sending a message from Aztec"
    assert r["gig_id"] is None, "a direct thread has no gig"
    assert r["is_direct"] == 1, (
        "the UI needs this to open the pair thread instead of a gig thread")
    assert r["venue_id"] == 98 and r["artist_id"] == 99, (
        "the pair ids ARE the address of this thread; without them the row "
        "cannot be opened")
    assert r["venue_name"] == "The Aztec Shawnee Theater"
    assert r["sender_name"] == "The Aztec Shawnee Theater"
    assert r["unread_count"] == 1


def test_the_venue_sees_its_own_thread_too(pair_db):
    """Both sides read one thread; the venue's own copy must not vanish
    now that the artist's appears."""
    _send(pair_db)
    rows = _inbox(pair_db, 960)
    assert len(rows) == 1 and rows[0]["artist_id"] == 99
    assert rows[0]["unread_count"] == 0, (
        "your own message is not unread mail for you")


def test_a_band_member_reads_it_as_well(pair_db):
    """`entity_users`, the rule the rest of the codebase settled on: a
    bandmate who can accept a gig can see the question that precedes it."""
    _send(pair_db)
    assert len(_inbox(pair_db, 963)) == 1


def test_a_stranger_sees_nothing(pair_db):
    """The access test is the same shape as `_pair_role`'s: owner or
    `entity_users` on either side, and nobody else."""
    _send(pair_db)
    assert _inbox(pair_db, 962) == []


# ── whose message is it? ───────────────────────────────────────────────
# 2026-11-20, the owner, reading their own reply back in the inbox:
#
#     *"i'm on Test Artist New messages popup, replied to it and it shows:
#     Nov 20, 26 03:00 PM | The Aztec Shawnee Theater | The Aztec Shawnee
#     Theater | Direct | Message back from Test Artist New"*
#
# The artist's reply was filed as the VENUE's. `_pair_role` resolved the
# sender's side by looking the user up, venue first -- and ONE USER CAN
# HOLD BOTH SIDES. That is not an edge case on this platform: multi-entity
# accounts are the product, and the owner's own account holds venues and
# artists. For such a user every message in the thread became the venue's,
# whichever page they sent it from.
#
# Three wrong answers from one guess, which is why these tests are
# separate: the name and bubble side the UI shows, `mark_pair_read`
# clearing the wrong side so neither unread count ever settles, and
# `_notify_pair_counterparty` emailing the side that just spoke.


def _both_sides(db):
    """One user owning the venue AND the artist -- the shape that broke."""
    db.execute(text("UPDATE artists SET user_id = 960 WHERE id = 99"))
    db.commit()


def test_a_reply_from_the_artist_side_is_filed_as_the_artist(pair_db):
    _both_sides(pair_db)
    role, name = msg._pair_role(pair_db, 98, 99, 960, prefer="artist")
    assert (role, name) == ("artist", "Test Artist New"), (
        "a user who holds both sides must be able to speak as the artist")


def test_the_same_user_can_still_speak_as_the_venue(pair_db):
    _both_sides(pair_db)
    role, name = msg._pair_role(pair_db, 98, 99, 960, prefer="venue")
    assert role == "venue" and name == "The Aztec Shawnee Theater"


def test_a_side_the_user_does_not_hold_is_not_granted(pair_db):
    """`prefer` is a hat, not an identity claim. The artist's own user asks
    to be the venue and is still the artist."""
    role, _ = msg._pair_role(pair_db, 98, 99, 961, prefer="venue")
    assert role == "artist"
    role, _ = msg._pair_role(pair_db, 98, 99, 960, prefer="artist")
    assert role == "venue", (
        "the venue's own user does not hold the artist side here")


def test_no_preference_keeps_the_old_behavior(pair_db):
    """Every existing caller passes nothing -- the venue-side buttons on
    Activity Center and My Artists -- so the fallback has to be unchanged."""
    assert msg._pair_role(pair_db, 98, 99, 960)[0] == "venue"
    assert msg._pair_role(pair_db, 98, 99, 961)[0] == "artist"
    _both_sides(pair_db)
    assert msg._pair_role(pair_db, 98, 99, 960)[0] == "venue", (
        "venue first, because that is the side that starts these threads")


def test_a_stranger_is_refused_whatever_they_ask_to_be(pair_db):
    from fastapi import HTTPException
    for want in (None, "venue", "artist", "admin", ""):
        with pytest.raises(HTTPException) as e:
            msg._pair_role(pair_db, 98, 99, 962, prefer=want)
        assert e.value.status_code == 403


def test_reading_as_the_artist_marks_the_venues_messages_read(pair_db):
    """The consequence that never settles on its own: resolved to the wrong
    side, this marks the reader's OWN messages read and leaves the ones
    they just looked at unread forever."""
    _both_sides(pair_db)
    _send(pair_db, "from the venue", sender="venue", uid=960)
    _send(pair_db, "from the artist", sender="artist", uid=960,
          name="Test Artist New")

    msg.mark_pair_read(98, 99, as_side="artist", user=_U(960), db=pair_db)
    rows = dict(pair_db.execute(text(
        "SELECT sender_type, SUM(is_read) FROM venue_artist_messages "
        "GROUP BY sender_type")).all())
    assert rows.get("venue") == 1, "the venue's message should now be read"
    assert rows.get("artist") == 0, (
        "the reader's own message must not be marked read")


def test_the_inbox_names_whoever_actually_sent_it(pair_db):
    """What the owner saw: the From column said the venue for a message the
    artist had sent. `sender_name` is resolved live from `sender_type`, so
    it is only ever as right as that column."""
    _send(pair_db, "from the artist", sender="artist", uid=961,
          name="Test Artist New")
    r = _inbox(pair_db, 961)[0]
    assert r["sender_type"] == "artist"
    assert r["sender_name"] == "Test Artist New", (
        "the inbox credited the wrong party: %r" % r["sender_name"])


# ── the badge, for a user who owns both sides ──────────────────────────
# 2026-11-20, the owner: *"Messages in the header doesn't show the (1) and
# light up like we had it before, so the user can easily see something is
# there...do this on artist and venue side"*
#
# The count said `sender_user_id != :uid`. One user holds many entities
# here -- the owner's own account owns The Aztec Shawnee Theater AND Test
# Artist New -- so a message the venue sent to the artist was excluded from
# the artist's badge because the same human typed it. The badge could only
# ever light up for a counterparty on a different login, which is why the
# feature looked dead to the only person testing it.
#
# Unread means "from the other SIDE", which is `sender_type`. The account
# is not the party -- the same lesson as `_pair_role` above.


def test_the_artists_badge_lights_up_for_a_message_from_its_own_owner(pair_db):
    _both_sides(pair_db)                       # user 960 owns venue AND artist
    _send(pair_db, sender="venue", uid=960)
    got = msg.unread_count(artist_id=99, user=_U(960), db=pair_db)
    assert got["unread"] == 1, (
        "the artist has unread mail from the venue; who typed it is not the "
        "question: %r" % got)


def test_the_venues_badge_lights_up_for_a_reply_from_its_own_owner(pair_db):
    """The other direction, because the owner asked for both: *"do this on
    artist and venue side"*."""
    _both_sides(pair_db)
    _send(pair_db, sender="artist", uid=960, name="Test Artist New")
    got = msg.unread_count(venue_id=98, user=_U(960), db=pair_db)
    assert got["unread"] == 1, got


def test_a_badge_never_counts_the_side_it_belongs_to(pair_db):
    """The thing the old rule got right and this must keep: your own side's
    messages are not unread mail for you."""
    _both_sides(pair_db)
    _send(pair_db, sender="venue", uid=960)
    assert msg.unread_count(venue_id=98, user=_U(960), db=pair_db)["unread"] == 0
    _send(pair_db, sender="artist", uid=960, name="Test Artist New")
    assert msg.unread_count(artist_id=99, user=_U(960), db=pair_db)["unread"] == 1, (
        "one venue message in, the artist's own reply not counted")


def test_the_unscoped_badge_sees_both_directions(pair_db):
    """The header on a page that passes no entity id. A both-sides owner is
    on the receiving end in one of their two hats either way, so every
    unread message in the thread counts exactly once."""
    _both_sides(pair_db)
    _send(pair_db, sender="venue", uid=960)
    _send(pair_db, sender="artist", uid=960, name="Test Artist New")
    assert msg.unread_count(user=_U(960), db=pair_db)["unread"] == 2


def test_a_single_entity_user_is_unaffected(pair_db):
    """The guarantee that makes this safe: someone who cannot be both sides
    sees exactly what they saw before, because "not my user" and "not my
    side" are the same set for them."""
    _send(pair_db, sender="venue", uid=960)            # the venue's owner
    assert msg.unread_count(venue_id=98, user=_U(960), db=pair_db)["unread"] == 0
    assert msg.unread_count(artist_id=99, user=_U(961), db=pair_db)["unread"] == 1
    assert msg.unread_count(user=_U(962), db=pair_db)["unread"] == 0


def test_the_badge_and_the_inbox_agree_for_a_both_sides_owner(pair_db):
    """Two queries, one number. This is the pairing that produced the
    original report when it disagreed."""
    _both_sides(pair_db)
    _send(pair_db, sender="venue", uid=960)
    badge = msg.unread_count(artist_id=99, user=_U(960), db=pair_db)["unread"]
    listed = sum(r["unread_count"]
                 for r in _inbox(pair_db, 960, artist_id=99))
    assert badge == listed == 1, f"badge {badge}, inbox {listed}"


# ── the shape the inbox depends on ─────────────────────────────────────
def test_only_the_latest_message_in_a_thread_is_listed(pair_db):
    """The inbox is a list of threads, not of messages."""
    _send(pair_db, "first")
    _send(pair_db, "second")
    _send(pair_db, "third")
    rows = _inbox(pair_db, 961)
    assert len(rows) == 1, "one row per thread"
    assert rows[0]["body"] == "third"
    assert rows[0]["unread_count"] == 3


def test_the_artist_id_filter_still_narrows(pair_db):
    """The artist pages open the inbox with their own `artist_id`; a
    thread belonging to another of the user's acts must not leak in."""
    pair_db.execute(text(
        "INSERT INTO artists (id, user_id, name) VALUES "
        "(100, 961, 'Another Band')"))
    pair_db.execute(text(
        "INSERT INTO venue_artist_messages (venue_id, artist_id, "
        "sender_user_id, sender_type, sender_name, body, is_read) VALUES "
        "(98, 100, 960, 'venue', 'The Aztec Shawnee Theater', 'other', 0)"))
    pair_db.commit()
    _send(pair_db)

    assert len(_inbox(pair_db, 961)) == 2
    only = _inbox(pair_db, 961, artist_id=99)
    assert len(only) == 1 and only[0]["artist_id"] == 99


def test_a_direct_row_is_never_marked_hidden(pair_db):
    """`gig_message_hides` is keyed (user, gig, artist) and these rows
    have no gig, so there is nothing to key a hide on. The flag is set
    explicitly because the inbox reads it to choose trash vs restore --
    absent would be `undefined` in JS and render the restore arrow."""
    _send(pair_db)
    for kw in ({}, {"include_hidden": 1}):
        rows = _inbox(pair_db, 961, **kw)
        assert rows[0]["is_hidden"] is False


def test_a_direct_row_carries_every_key_a_gig_row_does(pair_db):
    """One renderer handles both, so a missing key is a blank cell or a
    crash in the inbox table rather than an error anybody would see."""
    _send(pair_db)
    r = _inbox(pair_db, 961)[0]
    for k in ("id", "gig_id", "body", "sender_type", "sender_name",
              "is_read", "created_at", "gig_date", "start_time", "end_time",
              "gig_title", "venue_id", "venue_name", "artist_id",
              "artist_name", "unread_count", "is_hidden"):
        assert k in r, f"a direct row is missing {k!r}"


def test_the_badge_and_the_list_now_agree(pair_db):
    """The specific inconsistency the owner hit: the badge counted this
    message, the list did not show it. Both numbers come from different
    queries, so this compares them."""
    _send(pair_db)
    badge = msg.unread_count(user=_U(961), db=pair_db)
    listed = sum(r["unread_count"] for r in _inbox(pair_db, 961))
    assert listed == badge["unread"] == 1, (
        f"badge says {badge}, the inbox lists {listed}")


def test_a_broken_pair_query_cannot_empty_the_gig_inbox(pair_db, monkeypatch):
    """The merge is wrapped because the gig inbox is the older, busier
    feature: a fault in the new half must degrade to the old behavior,
    not take the inbox down with it."""
    _send(pair_db)

    def _boom(*a, **kw):
        raise RuntimeError("no such table")
    monkeypatch.setattr(msg, "_ensure_pair_messages_table", _boom)
    rows = _inbox(pair_db, 961)
    assert rows == [], "it returns what the gig half found, without raising"


# ── the table the reader actually sees ─────────────────────────────────
def test_the_inbox_table_runs_against_the_real_file():
    """2026-11-20, the same table over four messages:

        *"opening message from aztec to test artist new, i still see this:
        ... The Aztec Shawnee Theater | The Aztec Shawnee Theater |
        Direct | Test Message to Test Artist"*

        *"not sure what the With column is even??"*

        *"maybe remove With column, move other columns to the left, and
        extend the Latest Message column width so user can see more of the
        message"*

    Two name columns, From and With, which say the same thing whenever the
    OTHER side spoke last -- most of the time, because that is when you go
    looking at your messages. One name column now, headed by what that
    party is ("Artist" in a venue's inbox, "Venue" in an artist's), with
    the direction in the preview as "You: ...".

    `tests/js/inbox_table_dom.js` drives the rendered markup, because every
    one of those four reports was about rendered markup and a string test
    on the renderer would have passed through all of them."""
    import os
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not available")
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "inbox_table_dom.js")],
        capture_output=True, text=True, timeout=120,
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if "Cannot find module 'jsdom'" in (res.stderr or ""):
        pytest.skip("jsdom not installed (npm install jsdom)")
    assert res.returncode == 0, res.stdout[-4000:] + res.stderr[-2000:]
    assert "FAIL" not in res.stdout, res.stdout
    # The ones that were reported, named, so a thinned suite shows here.
    assert "appears ONCE in a row, not twice" in res.stdout
    assert "the button itself lights up" in res.stdout
