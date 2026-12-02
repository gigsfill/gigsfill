"""Messaging an artist before deciding anything.

2026-11-17, the owner: *"Preferred Request, for the Venue side, it would be
great if the venue can have the message artist button on the Activity Center
and My Artists tab... All of these rows of artists should have the 'Message
Artist' button, so they can start a dialog before making a decision if they
want to. Maybe venue user wants to ask them how many people can they bring
in, etc. or they can tell them to use the Showcase feature."*

Every message in this codebase was filed under a gig: `gig_messages.gig_id`
is NOT NULL with a foreign key to `gigs`, and authorization ran through
`_get_user_role_for_gig`. A conversation about *whether to book* has no gig,
so it needed its own thread, keyed on the pair.
"""
import itertools
import os
import pathlib

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.routes import messages as msg

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

VENUE_USER = type("U", (), {"id": 840, "is_admin": "false",
                            "email": "pair-venue@example.com"})()
ARTIST_USER = type("U", (), {"id": 841, "is_admin": "false",
                             "email": "pair-artist@example.com"})()
STRANGER = type("U", (), {"id": 842, "is_admin": "false",
                          "email": "pair-nope@example.com"})()


class _Tasks:
    def __init__(self):
        self.tasks = []

    def add_task(self, fn, *a, **kw):
        self.tasks.append((fn, a, kw))


_calls = itertools.count(1)


def _req():
    """A real starlette Request: `@limiter.limit` type-checks it, so a stub
    makes the endpoint raise before reaching its own code.

    A fresh client IP per call, like tests/test_notes_to_artists.py: this
    endpoint is rate-limited per IP and the limiter's state is global, so a
    file that sends a dozen messages would otherwise go red on whichever
    test happened to run last in the minute.
    """
    n = next(_calls)
    host = f"10.{n // 65536 % 256}.{n // 256 % 256}.{n % 256}"
    from starlette.requests import Request
    path = "/api/venues/96/artists/96/messages"
    return Request({"type": "http", "http_version": "1.1", "method": "POST",
                    "path": path, "raw_path": path.encode(),
                    "query_string": b"", "root_path": "", "scheme": "http",
                    "headers": [(b"host", b"testserver")],
                    "client": (host, 1234),
                    "server": ("testserver", 80), "app": None})


@pytest.fixture
def seeded(db, monkeypatch):
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(840, 'V', 'O', 'pair-venue@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(841, 'A', 'O', 'pair-artist@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(842, 'S', 'Tranger', 'pair-nope@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name) "
                    "VALUES (96, 840, 'Venue Demo')"))
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                    "VALUES (96, 841, 'Test Artist New')"))
    # The table is created lazily against a raw connection, which under
    # pytest is a different database from this fixture's.
    db.execute(text("""CREATE TABLE IF NOT EXISTS venue_artist_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT, venue_id INTEGER NOT NULL,
        artist_id INTEGER NOT NULL, sender_user_id INTEGER NOT NULL,
        sender_type TEXT NOT NULL, sender_name TEXT NOT NULL DEFAULT '',
        body TEXT NOT NULL, is_read INTEGER DEFAULT 0,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP)"""))
    db.commit()
    monkeypatch.setattr(msg, "_ensure_pair_messages_table", lambda _db: None)
    return db


def _send(db, body, user=VENUE_USER, venue_id=96, artist_id=96):
    bg = _Tasks()
    out = msg.send_pair_message(
        request=_req(), venue_id=venue_id, artist_id=artist_id,
        data={"body": body}, background_tasks=bg, user=user, db=db)
    return out, bg


# ── who is in the conversation ────────────────────────────────────────────

def test_the_venue_and_the_artist_are_both_in_it(seeded):
    assert msg._pair_role(seeded, 96, 96, 840) == ("venue", "Venue Demo")
    assert msg._pair_role(seeded, 96, 96, 841) == ("artist", "Test Artist New")


def test_nobody_else_is(seeded):
    with pytest.raises(HTTPException) as e:
        msg._pair_role(seeded, 96, 96, 842)
    assert e.value.status_code == 403


def test_a_second_venue_manager_is_in_it(seeded):
    """A thread only the owner can answer is worse than none — the rule the
    rest of the codebase settled on (Changelog 2026-10-09c)."""
    seeded.execute(text("""INSERT INTO entity_users
            (entity_type, entity_id, user_id, role, added_by_user_id)
            VALUES ('venue', 96, 842, 'manager', 840)"""))
    seeded.commit()
    assert msg._pair_role(seeded, 96, 96, 842)[0] == "venue"


def test_a_stranger_cannot_read_the_thread(seeded):
    _send(seeded, "hello")
    with pytest.raises(HTTPException) as e:
        msg.get_pair_messages(venue_id=96, artist_id=96, user=STRANGER,
                              db=seeded)
    assert e.value.status_code == 403


# ── the conversation ──────────────────────────────────────────────────────

def test_a_venue_can_open_a_dialog_with_no_gig_anywhere(seeded):
    """The whole point: there is no gig between these two, and there is no
    gig id in this thread."""
    out, bg = _send(seeded, "How many people can you bring in?")
    assert out["ok"] is True
    thread = msg.get_pair_messages(venue_id=96, artist_id=96,
                                   user=VENUE_USER, db=seeded)
    assert thread["gig_id"] is None
    assert len(thread["messages"]) == 1
    assert thread["messages"][0]["body"] == "How many people can you bring in?"
    assert thread["messages"][0]["sender_type"] == "venue"
    assert thread["messages"][0]["sender_name"] == "Venue Demo"
    assert thread["my_role"] == "venue"
    assert thread["counterparty"] == "Test Artist New"


def test_the_artist_sees_the_same_thread_from_their_side(seeded):
    _send(seeded, "How many people can you bring in?")
    _send(seeded, "About 40 on a Friday.", user=ARTIST_USER)
    thread = msg.get_pair_messages(venue_id=96, artist_id=96,
                                   user=ARTIST_USER, db=seeded)
    assert [m["sender_type"] for m in thread["messages"]] == ["venue", "artist"]
    assert thread["my_role"] == "artist"
    assert thread["counterparty"] == "Venue Demo"


def test_an_empty_message_is_refused(seeded):
    with pytest.raises(HTTPException) as e:
        _send(seeded, "   ")
    assert e.value.status_code == 400


def test_a_banned_artist_cannot_be_messaged_either_way(seeded):
    """The ban exists so that conversation is over."""
    seeded.execute(text("INSERT INTO venue_artist_bans (venue_id, artist_id) "
                        "VALUES (96, 96)"))
    seeded.commit()
    for who in (VENUE_USER, ARTIST_USER):
        with pytest.raises(HTTPException) as e:
            _send(seeded, "hello", user=who)
        assert e.value.status_code == 409


# ── the email does not hold the request ───────────────────────────────────

def test_the_email_goes_behind_the_response(seeded):
    """A chat box cannot wait on SMTP — the lesson from the preferred
    request, which cost fifteen seconds of spinner earlier the same day."""
    out, bg = _send(seeded, "hello")
    assert len(bg.tasks) == 1


def test_a_quick_back_and_forth_is_one_email_not_ten(seeded):
    """Per-thread coalescing, the same five minutes as the gig thread."""
    _out1, bg1 = _send(seeded, "one")
    _out2, bg2 = _send(seeded, "two")
    _out3, bg3 = _send(seeded, "three")
    assert len(bg1.tasks) == 1, "the first one mails"
    assert bg2.tasks == [] and bg3.tasks == [], (
        "the rest are coalesced while the first is still unread")


def test_the_other_side_replying_does_mail(seeded):
    """Coalescing is per sender: a reply is news even if the venue just
    wrote."""
    _send(seeded, "one")
    _out, bg = _send(seeded, "a reply", user=ARTIST_USER)
    assert len(bg.tasks) == 1


# ── read state and the badge ──────────────────────────────────────────────

def test_reading_the_thread_clears_only_the_other_sides_messages(seeded):
    _send(seeded, "from the venue")
    _send(seeded, "from the artist", user=ARTIST_USER)
    msg.mark_pair_read(venue_id=96, artist_id=96, user=VENUE_USER, db=seeded)
    rows = {r[0]: r[1] for r in seeded.execute(text(
        "SELECT sender_type, is_read FROM venue_artist_messages")).fetchall()}
    assert rows["artist"] == 1, "the venue read what the artist sent"
    assert rows["venue"] == 0, "and not its own, which the artist has not read"


def test_the_badge_counts_a_pre_booking_thread(seeded):
    """Without this a reply shows up nowhere until the venue reopens the row
    it sent from."""
    _send(seeded, "from the artist", user=ARTIST_USER)
    out = msg.unread_count(venue_id=96, artist_id=None, user=VENUE_USER,
                           db=seeded)
    assert out["unread"] == 1
    # ...and not for the sender.
    assert msg.unread_count(venue_id=None, artist_id=96, user=ARTIST_USER,
                            db=seeded)["unread"] == 0


def test_the_badge_does_not_count_someone_elses_thread(seeded):
    _send(seeded, "from the artist", user=ARTIST_USER)
    assert msg.unread_count(venue_id=None, artist_id=None, user=STRANGER,
                            db=seeded)["unread"] == 0


# ── the buttons ───────────────────────────────────────────────────────────

def test_the_rows_and_the_activity_center_both_offer_it():
    ma = pathlib.Path(ROOT, "app/static/js/my-artists.js").read_text()
    # EVERY status branch except `banned` offers it. Asserted as that,
    # not as a count: the number was 4 and became 5 when `invited` got
    # its own branch on 2026-12-02, so a literal count fails against
    # correct code the moment a status is added -- the same shape as the
    # checks that pinned `date('now')` and the old sub-tab offsets. The
    # rule is what matters, and a new status that forgets Message Artist
    # should fail; a new status that remembers it should not.
    import re as _re
    _arms = _re.findall(r"status === '(\w+)' \? `([\s\S]*?)(?=` : (?:status|'')|\Z)",
                        ma)
    assert _arms, "the status branches are gone"
    for _name, _body in _arms:
        if _name == "banned":
            assert "${_msgBtn}" not in _body, (
                "a banned artist must not be offered a conversation")
        else:
            assert "${_msgBtn}" in _body, (
                "the %s branch does not offer Message Artist" % _name)
    assert "openArtistChatModal" in ma
    assert "artist.preferred_status !== 'banned'" in ma

    ac = pathlib.Path(ROOT, "app/static/js/activity-center.js").read_text()
    row = ac[ac.index("n.notification_type === 'preferred_request' && n.artist_id"):]
    row = row[:row.index("`;")]
    assert "openArtistChatModal" in row
    assert row.index("openArtistChatModal") < row.index("approvePreferred"), (
        "the conversation comes before the decision, on the row as in life")


def test_the_modal_is_not_the_per_gig_one():
    js = pathlib.Path(ROOT, "app/static/js/messages.js").read_text()
    assert "window.openArtistChatModal = function" in js
    chat = js[js.index("window.openArtistChatModal"):]
    assert "/artists/${artistId}/messages" in chat.replace("' + artistId + '",
                                                           "${artistId}")
    assert "gigId" not in chat.split("window.closeArtistChatModal")[0]


def test_the_draft_survives_a_backdrop_click_and_a_failed_send():
    """Both lessons from earlier today, in the one box on this page that
    holds unsaved words."""
    js = pathlib.Path(ROOT, "app/static/js/messages.js").read_text()
    chat = js[js.index("window.openArtistChatModal"):]
    assert "if (e.target === modal) e.stopPropagation();" in chat
    send = js[js.index("async function _pairSend"):]
    assert send.index("input.value = ''") > send.index("if (!r.ok)"), (
        "the box is cleared only after the send really succeeded")
    assert "btn.textContent = label;" in send, (
        "and the button always comes back — the stuck-Creating lesson")
