"""Deleting a demo request that has messages.

2026-11-16, the owner: *"admin/messages/demo requests. clikcing Delte a demo
request section brings up modal, i delete, message section doesn't go away,
still there...i deleted johnny bon jovi message section"*

The row would not go away because the delete never happened. The journal:

    DELETE /api/admin/demo-requests/38 HTTP/1.0" 500 Internal Server Error
    sqlite3.IntegrityError: FOREIGN KEY constraint failed

`demo_messages.demo_request_id` carries a real `REFERENCES demo_requests(id)`
with no ON DELETE clause (db.py:3331), and every app connection sets
`PRAGMA foreign_keys=ON` (db.py:84/130/401). So a request that had ever been
written to could not be hard-deleted, while one with an empty thread deleted
fine -- which is why it looked arbitrary rather than like a rule.

What makes this test worth anything is the FK. A fixture table built from
`PRAGMA table_info` has no FOREIGN KEY clause, so the old code passes against
it. These tests create both tables from production's own CREATE statement
(`create_real_table(..., constraints=True)`) and assert the constraint is
live before relying on it.
"""

import pytest
from sqlalchemy import text

from tests.conftest import create_real_table


def _tables(db):
    create_real_table(db, "demo_requests", "demo_messages", constraints=True)


def _request(db, req_id, name="Johnny Bon Jovi", status="completed"):
    db.execute(text(
        "INSERT INTO demo_requests (id, name, email, status, preferred_slots_json) "
        "VALUES (:i, :n, 'jbccarta@gmail.com', :s, '[]')"),
        {"i": req_id, "n": name, "s": status})
    db.commit()


def _message(db, req_id, sender="prospect", body="hi"):
    db.execute(text(
        "INSERT INTO demo_messages (demo_request_id, sender, body) "
        "VALUES (:r, :s, :b)"), {"r": req_id, "s": sender, "b": body})
    db.commit()


class _Admin:
    id = 1
    is_admin = "true"


# ── the fixture has to be able to fail ────────────────────────────────

def test_the_foreign_key_is_actually_enforced_here(db):
    """Without this, every test below passes against the unfixed code."""
    _tables(db)
    fks = db.execute(text("PRAGMA foreign_key_list(demo_messages)")).fetchall()
    assert any(r[2] == "demo_requests" for r in fks), \
        "demo_messages was created without its FOREIGN KEY clause"
    assert db.execute(text("PRAGMA foreign_keys")).scalar() == 1, \
        "the fixture is not enforcing foreign keys"

    _request(db, 38)
    _message(db, 38)
    with pytest.raises(Exception):
        db.execute(text("DELETE FROM demo_requests WHERE id = 38"))
        db.commit()
    db.rollback()


# ── the endpoint ──────────────────────────────────────────────────────

def test_a_request_with_messages_can_be_deleted(db):
    """The reported bug, driven through the real endpoint."""
    from backend.routes.demo_requests import admin_delete_demo_request
    _tables(db)
    _request(db, 38)
    _message(db, 38, "prospect", "can we move it an hour?")
    _message(db, 38, "admin", "sure")

    out = admin_delete_demo_request(38, admin=_Admin(), db=db)

    assert out["ok"] is True
    assert db.execute(text(
        "SELECT COUNT(*) FROM demo_requests WHERE id = 38")).scalar() == 0


def test_it_takes_the_thread_with_it(db):
    """An orphaned demo_messages row is unreadable -- nothing joins to a
    request that is gone -- and would block nothing but confuse everything."""
    from backend.routes.demo_requests import admin_delete_demo_request
    _tables(db)
    _request(db, 38)
    _message(db, 38)
    _message(db, 38)

    admin_delete_demo_request(38, admin=_Admin(), db=db)

    assert db.execute(text(
        "SELECT COUNT(*) FROM demo_messages WHERE demo_request_id = 38")).scalar() == 0


def test_it_reports_how_many_messages_went(db):
    from backend.routes.demo_requests import admin_delete_demo_request
    _tables(db)
    _request(db, 38)
    for _ in range(3):
        _message(db, 38)

    assert admin_delete_demo_request(38, admin=_Admin(), db=db)["messages_deleted"] == 3


def test_another_requests_thread_is_left_alone(db):
    """The delete is keyed on demo_request_id, not 'all messages'."""
    from backend.routes.demo_requests import admin_delete_demo_request
    _tables(db)
    _request(db, 38)
    _request(db, 99009, name="John Cartasdsew")
    _message(db, 38)
    _message(db, 99009)
    _message(db, 99009)

    admin_delete_demo_request(38, admin=_Admin(), db=db)

    assert db.execute(text(
        "SELECT COUNT(*) FROM demo_messages WHERE demo_request_id = 99009")).scalar() == 2
    assert db.execute(text(
        "SELECT COUNT(*) FROM demo_requests WHERE id = 99009")).scalar() == 1


def test_a_request_with_no_messages_still_deletes(db):
    """This path always worked; it is the one that made the bug look random."""
    from backend.routes.demo_requests import admin_delete_demo_request
    _tables(db)
    _request(db, 99009, name="John Cartasdsew")

    out = admin_delete_demo_request(99009, admin=_Admin(), db=db)

    assert out["messages_deleted"] == 0
    assert db.execute(text(
        "SELECT COUNT(*) FROM demo_requests WHERE id = 99009")).scalar() == 0


def test_a_missing_request_is_a_404_not_a_500(db):
    from fastapi import HTTPException
    from backend.routes.demo_requests import admin_delete_demo_request
    _tables(db)
    with pytest.raises(HTTPException) as e:
        admin_delete_demo_request(4242, admin=_Admin(), db=db)
    assert e.value.status_code == 404


# ── the sibling endpoint that got this right ──────────────────────────

def test_support_ticket_delete_still_clears_its_replies_first():
    """`admin_delete_support_ticket` is the same shape and already deletes
    children first. It is the reference this fix was written against, so a
    regression there is worth hearing about from here."""
    import inspect
    from backend.routes.admin import admin_delete_support_ticket
    src = inspect.getsource(admin_delete_support_ticket)
    replies = src.index("DELETE FROM support_ticket_replies")
    parent = src.index("DELETE FROM support_tickets WHERE")
    assert replies < parent


def test_the_confirm_modal_warns_that_the_thread_goes_too():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1]
          / "app" / "static" / "js" / "admin-demos.js").read_text(encoding="utf-8")
    body = js[js.index("window._demosDelete = function"):]
    body = body[:body.index("function _msgTime")]
    assert "message_count" in body, \
        "the confirm modal does not mention the thread it is about to delete"
    assert "will be deleted too" in body
