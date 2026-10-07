"""Demo message thread (2026-10-07).

A prospect has no account, so the only way they can reach the organiser is a
signed link in the email they already have — and the moment they most need it
is when they cannot get into the call. These tests cover that the link only
opens its own demo, that a message survives a failed notification, and that
both directions land on the thread.
"""

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.routes import demo_requests as dr


@pytest.fixture
def msg_db(db):
    # No key monkeypatching here: these tokens are signed with the key
    # captured at import and verified against the environment, so swapping
    # one out from under the other just desyncs them.
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS demo_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT, first_name TEXT, email TEXT, status TEXT,
            preferred_slots_json TEXT, scheduled_slot_index INTEGER,
            history_json TEXT, meeting_url TEXT
        )"""))
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS demo_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            demo_request_id INTEGER NOT NULL,
            sender TEXT NOT NULL, body TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            read_by_admin INTEGER DEFAULT 0
        )"""))
    db.execute(text(
        "INSERT INTO demo_requests (id, name, email, status, preferred_slots_json, "
        "scheduled_slot_index) VALUES "
        "(50, 'Johnny Bon Jovi', 'j@example.com', 'scheduled', "
        "'[{\"date\":\"2026-11-01\",\"time\":\"13:00\"}]', 0), "
        "(51, 'Someone Else', 's@example.com', 'scheduled', '[]', NULL)"))
    db.commit()
    return db


# ------------------------------------------------------------------ tokens

def test_a_message_token_only_opens_its_own_demo():
    t = dr._sign_message_token(50)
    assert dr._verify_message_token(t) == 50
    assert dr._verify_message_token(dr._sign_message_token(51)) == 51


def test_a_forged_token_is_rejected():
    with pytest.raises(HTTPException) as e:
        dr._verify_message_token("not-a-real-token")
    assert e.value.status_code == 400


def test_a_cancel_token_will_not_open_the_message_page():
    """Salts are per-purpose; one prospect link must not become another."""
    with pytest.raises(HTTPException):
        dr._verify_message_token(dr._sign_cancel_token(50))


# ------------------------------------------------------------------ thread

def test_a_message_from_each_side_lands_on_the_thread(msg_db):
    dr._add_demo_message(msg_db, 50, "prospect", "I can't get into the call")
    dr._add_demo_message(msg_db, 50, "admin", "Call me on 555-1234")
    thread = dr._load_demo_messages(msg_db, 50)
    assert [m["sender"] for m in thread] == ["prospect", "admin"]
    assert thread[0]["body"] == "I can't get into the call"


def test_only_a_prospect_message_counts_as_unread(msg_db):
    """The admin wrote their own message; badging it for them is noise."""
    dr._add_demo_message(msg_db, 50, "admin", "hello")
    dr._add_demo_message(msg_db, 50, "prospect", "hi")
    thread = dr._load_demo_messages(msg_db, 50)
    unread = [m for m in thread if not m["read_by_admin"]]
    assert len(unread) == 1 and unread[0]["sender"] == "prospect"


def test_threads_do_not_bleed_between_demos(msg_db):
    dr._add_demo_message(msg_db, 50, "prospect", "for fifty")
    assert dr._load_demo_messages(msg_db, 51) == []


@pytest.mark.parametrize("bad", ["", "   ", None])
def test_an_empty_message_is_refused(msg_db, bad):
    with pytest.raises(HTTPException) as e:
        dr._add_demo_message(msg_db, 50, "prospect", bad)
    assert e.value.status_code == 400


def test_an_overlong_message_is_refused(msg_db):
    with pytest.raises(HTTPException) as e:
        dr._add_demo_message(msg_db, 50, "prospect", "x" * (dr.MAX_DEMO_MESSAGE_LEN + 1))
    assert e.value.status_code == 400


def test_an_unknown_sender_is_refused(msg_db):
    with pytest.raises(HTTPException):
        dr._add_demo_message(msg_db, 50, "venue", "hi")


# -------------------------------------------------------------------- page

def test_the_prospect_page_renders_its_own_thread(msg_db):
    dr._add_demo_message(msg_db, 50, "prospect", "cannot join")
    dr._add_demo_message(msg_db, 50, "admin", "ring 555-1234")
    html = dr.prospect_message_landing(dr._sign_message_token(50), db=msg_db).body.decode()
    assert "cannot join" in html
    assert "ring 555-1234" in html
    assert 'action="/demo/message/' in html      # the reply form


def test_the_message_survives_a_failed_admin_notification(msg_db, monkeypatch):
    """The email is a notification. Losing it must not lose the message."""
    monkeypatch.setattr(dr, "_get_smtp", lambda db: (_ for _ in ()).throw(RuntimeError("no smtp")))
    res = dr.prospect_message_submit(dr._sign_message_token(50),
                                     body="help", db=msg_db)
    assert res.status_code == 200
    assert [m["body"] for m in dr._load_demo_messages(msg_db, 50)] == ["help"]
