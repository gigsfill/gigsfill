"""Deleting a pre-booking thread: yours alone, until both sides delete it.

2026-11-21. The owner asked twice -- *"should we give both parties the
ability to delete the full message thread? Might as well, with a warning,
are you sure you want to delete this message thread?"* -- and then settled
the design question that had held it up:

    *"just for the person deleting. then if the other side deletes by
    chance too, it'll be gone for good."*

Two rules, and the second is the dangerous one, so most of this file is
about what must NOT be purged:

  1. A delete hides the thread from the person who pressed it. The other
     party's copy is untouched, and a new message re-surfaces a thread
     somebody deleted -- the same `hidden_at >= latest message` rule
     `gig_message_hides` has used for gig threads since Jul 2026.
  2. Once every user on BOTH sides has deleted it, the rows are gone.

"Both sides" is a question about SIDES, not users. An entity can have
several logins (`entity_users`), and this platform's own owner holds a venue
AND an artist on one account -- the same fact that made `_pair_role` take
the side from the page instead of looking it up. So the purge waits for
every holder of both sides: with the single-user accounts that exist today
that is exactly "both parties deleted it", and with a four-piece band it
waits for all four rather than destroying three people's copy.
"""
import pathlib
import types

import pytest
from sqlalchemy import text

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _user(uid):
    return types.SimpleNamespace(id=uid)


@pytest.fixture
def thread(db, seed_entities):
    """A venue/artist pair with two messages, one each way.

    `venue_bob` (20) belongs to user 2 and `artist_alice` (10) to user 1, so
    the two sides really are two logins -- a fixture where one user held both
    would make every assertion below pass for the wrong reason.
    """
    import backend.routes.messages as M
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
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS pair_message_hides (
            user_id INTEGER NOT NULL,
            venue_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            side TEXT NOT NULL DEFAULT '',
            hidden_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (user_id, venue_id, artist_id)
        )"""))
    db.execute(text("""
        INSERT INTO venue_artist_messages
            (venue_id, artist_id, sender_user_id, sender_type, sender_name,
             body, is_read, created_at)
        VALUES (20, 10, 2, 'venue', 'Bobs Bar', 'Free on the 14th?', 0,
                '2026-11-01 10:00:00'),
               (20, 10, 1, 'artist', 'Alice Band', 'We are, yes.', 0,
                '2026-11-01 10:05:00')"""))
    db.commit()
    # `_ensure_*_table` writes through the REAL sqlite connection, not this
    # session, so the tables above are created by hand and the guards are
    # tripped. Without this the fixture DB is correct and production's is
    # the one being queried.
    M._PAIR_TABLE_READY = True
    M._PAIR_HIDES_READY = True
    return db


def _delete(db, uid, as_side):
    from backend.routes.messages import hide_pair_thread
    return hide_pair_thread(20, 10, as_side=as_side, user=_user(uid), db=db)


def _inbox(db, uid, **kw):
    from backend.routes.messages import get_inbox
    return get_inbox(user=_user(uid), db=db, **kw)


def _count(db):
    return db.execute(text(
        "SELECT COUNT(*) FROM venue_artist_messages "
        "WHERE venue_id=20 AND artist_id=10")).scalar()


# ── one party deleting ────────────────────────────────────────────────

def test_a_delete_removes_it_from_my_inbox_only(thread):
    """The whole design, in one test. The venue deletes; the artist's copy
    is untouched and the messages still exist."""
    out = _delete(thread, 2, "venue")
    assert out["purged"] is False, (
        "one party's delete destroyed a conversation the other party had "
        "not deleted")
    assert _count(thread) == 2, "the messages were purged on one delete"

    mine = [r for r in _inbox(thread, 2, venue_id=20) if r.get("is_direct")]
    assert mine == [], "the thread is still in the inbox of the user who deleted it"

    theirs = [r for r in _inbox(thread, 1, artist_id=10) if r.get("is_direct")]
    assert len(theirs) == 1, (
        "deleting my copy removed the other party's -- the one thing the "
        "owner ruled out")


def test_the_deleter_can_still_find_it_under_show_hidden(thread):
    """`include_hidden=1` is the trash view the inbox already has for gig
    threads; a direct row has to answer it too or the delete is
    irreversible before both sides have agreed it should be."""
    _delete(thread, 2, "venue")
    shown = [r for r in _inbox(thread, 2, venue_id=20, include_hidden=1)
             if r.get("is_direct")]
    assert len(shown) == 1
    assert shown[0]["is_hidden"] is True, (
        "the row is back but not flagged, so the UI shows a trash button "
        "where a restore belongs")


def test_restore_brings_it_back(thread):
    from backend.routes.messages import restore_pair_thread
    _delete(thread, 2, "venue")
    restore_pair_thread(20, 10, as_side="venue", user=_user(2), db=thread)
    assert [r for r in _inbox(thread, 2, venue_id=20) if r.get("is_direct")]


def test_a_new_message_resurfaces_a_deleted_thread(thread):
    """Deliberate, and inherited from the gig threads: a hide is "I am done
    with this for now", not "never speak to me again". A venue that deleted
    a thread in March and gets a reply in June must see the reply."""
    _delete(thread, 2, "venue")
    thread.execute(text("""
        INSERT INTO venue_artist_messages
            (venue_id, artist_id, sender_user_id, sender_type, sender_name,
             body, is_read, created_at)
        VALUES (20, 10, 1, 'artist', 'Alice Band', 'Still on?', 0,
                '2027-01-01 09:00:00')"""))
    thread.commit()
    back = [r for r in _inbox(thread, 2, venue_id=20) if r.get("is_direct")]
    assert len(back) == 1, (
        "a reply to a thread the venue had deleted reaches nobody -- the "
        "badge counts it and the inbox hides it")


def test_deleting_marks_the_other_sides_messages_read(thread):
    """Otherwise the header badge counts a thread the user can no longer
    open: a number with nothing behind it, which is the exact silent-no-op
    shape swept on 2026-11-21."""
    from backend.routes.messages import unread_count
    assert unread_count(venue_id=20, user=_user(2), db=thread)["unread"] > 0
    _delete(thread, 2, "venue")
    assert unread_count(venue_id=20, user=_user(2), db=thread)["unread"] == 0


# ── both parties deleting ─────────────────────────────────────────────

def test_once_both_sides_delete_it_is_gone_for_good(thread):
    """*"then if the other side deletes by chance too, it'll be gone for
    good."* The second delete purges, and reports that it did."""
    assert _delete(thread, 2, "venue")["purged"] is False
    out = _delete(thread, 1, "artist")
    assert out["purged"] is True, "both sides deleted it and it survived"
    assert _count(thread) == 0
    assert thread.execute(text(
        "SELECT COUNT(*) FROM pair_message_hides WHERE venue_id=20 "
        "AND artist_id=10")).scalar() == 0, (
        "the hide rows outlived the messages they were hiding")


def test_the_order_of_the_two_deletes_does_not_matter(thread):
    assert _delete(thread, 1, "artist")["purged"] is False
    assert _delete(thread, 2, "venue")["purged"] is True
    assert _count(thread) == 0


def test_the_same_side_deleting_twice_does_not_purge(thread):
    """The hide is an upsert, so a venue deleting, getting a reply, and
    deleting again must not look like "both sides agreed"."""
    _delete(thread, 2, "venue")
    out = _delete(thread, 2, "venue")
    assert out["purged"] is False, (
        "one party pressing delete twice destroyed the other party's copy")
    assert _count(thread) == 2


def test_a_second_user_on_one_side_holds_the_thread(thread):
    """The multi-user case, and the reason the purge counts SIDES.

    A band of two: one member deletes, the venue deletes. The other member
    never did, so the conversation stays -- they would otherwise lose a
    business thread because a bandmate tidied their own inbox.
    """
    thread.execute(text("""
        INSERT INTO entity_users (entity_type, entity_id, user_id, role)
        VALUES ('artist', 10, 3, 'member')"""))
    thread.commit()
    _delete(thread, 1, "artist")
    out = _delete(thread, 2, "venue")
    assert out["purged"] is False, (
        "purged while a second user on the artist side still had the "
        "thread in their inbox")
    assert _count(thread) == 2
    # And it completes once that member deletes it too.
    assert _delete(thread, 3, "artist")["purged"] is True
    assert _count(thread) == 0


def test_an_empty_side_is_not_treated_as_unanimous(thread):
    """A vacuous truth that would have destroyed the surviving side's copy.

    If one side has no users at all -- an entity mid-deletion -- then
    "every holder has deleted it" is true of nobody. `entity_delete` owns
    that case; this must not purge on it.
    """
    thread.execute(text("UPDATE artists SET user_id = NULL WHERE id = 10"))
    thread.commit()
    out = _delete(thread, 2, "venue")
    assert out["purged"] is False
    assert _count(thread) == 2


# ── authorization ─────────────────────────────────────────────────────

def test_a_stranger_cannot_delete_someone_elses_thread(thread):
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        _delete(thread, 99, "venue")
    assert e.value.status_code == 403


def test_the_side_comes_from_the_page_not_a_guess(thread):
    """`as_side` matters here for the same reason it matters everywhere else
    on this thread: one login can hold both sides, and resolving the wrong
    one records the venue's delete against the artist -- so the artist's
    copy vanishes and the venue's does not.

    User 3 holds `venue_charlie` and `artist_charlie` in the fixtures; here
    they are added to BOTH sides of this pair, which is the shape that broke
    the message bubbles on 2026-11-20.
    """
    for et, eid in (("venue", 20), ("artist", 10)):
        thread.execute(text("""
            INSERT INTO entity_users (entity_type, entity_id, user_id, role)
            VALUES (:t, :i, 3, 'member')"""), {"t": et, "i": eid})
    thread.commit()
    _delete(thread, 3, "artist")
    row = thread.execute(text(
        "SELECT side FROM pair_message_hides WHERE user_id=3 "
        "AND venue_id=20 AND artist_id=10")).mappings().first()
    assert row["side"] == "artist", (
        "the delete was recorded against the side the server guessed "
        "rather than the side the page was open on")


# ── the UI must actually offer it, and ask first ──────────────────────

def test_the_inbox_offers_a_trash_on_a_direct_row():
    """It did not. The cell was deliberately empty, with a comment saying
    there was nothing to key a hide on -- which was true until
    `pair_message_hides` existed."""
    from tests.test_pay_tbd import _js_code_lines
    js = _js_code_lines(
        (ROOT / "app" / "static" / "js" / "messages.js").read_text())
    assert "_msgInboxDeletePair" in js
    assert "_msgInboxRestorePair" in js
    i = js.index("if (_isDirect) {")
    cell = js[i:i + 1800]
    assert "_msgInboxDeletePair" in cell, (
        "the direct row's action cell is empty again")


def test_both_kinds_of_delete_ask_first():
    """*"with a warning, are you sure you want to delete this message
    thread?"*. The gig trash had been one unconfirmed click since Jul 2026;
    the warning covers both now."""
    from tests.test_pay_tbd import _js_code_lines
    js = _js_code_lines(
        (ROOT / "app" / "static" / "js" / "messages.js").read_text())
    assert "_askThenDelete" in js
    for fn in ("_msgInboxHideThread", "_msgInboxDeletePair"):
        i = js.index("window." + fn + " = ")
        body = js[i:i + 700]
        assert "_askThenDelete" in body, f"{fn} deletes without asking"


def test_the_two_promises_are_worded_differently():
    """A gig thread is hidden and that is all; a direct thread may be the
    second delete, which is final. Telling a user "it stays in their inbox"
    about a thread that is about to be destroyed for both of them would be
    the UI making a promise the server does not keep."""
    from tests.test_pay_tbd import _js_code_lines
    js = _js_code_lines(
        (ROOT / "app" / "static" / "js" / "messages.js").read_text())
    i = js.index("window._msgInboxDeletePair = ")
    assert "gone for both of you" in js[i:i + 700]
