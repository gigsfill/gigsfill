"""The Invite Artists starting note describes the venue's actual process.

2026-11-24, the owner, as The Aztec Shawnee Theater goes out to the acts
it already books:

    *"venue books artist option is selected, the Invite Artist popup we
    have text filled in as a starting point, but it's wrong, uses
    auto-book"*

The prefilled note promised the artists they could *"auto-book the dates
that work for you"*. At a `venue_books` venue that is the one thing that
does not happen: the acts fill in availability and the venue curates the
calendar. So the first thing a whole room would have read about GigsFill
described a product it was not being given.

Two notes now, picked from what is ticked -- and a third for a tick-list
spanning both processes, because the dialog invites from several venues
at once and no sentence about who books is true of all of them. The
runtime behaviour is pinned in tests/js/the_invite_note_matches_the_process.js;
this file runs that and covers the server field it reads.
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_the_invite_note_matches_the_booking_process():
    """Drives the real user-dropdown.js in jsdom.

    A grep sees three string constants and cannot tell which one reaches
    the box -- which is the whole question, since the founder's own
    account spans both processes and so the DEFAULT selection is mixed.
    """
    if not shutil.which("node"):
        pytest.skip("node not available")
    script = os.path.join(ROOT, "tests", "js",
                          "the_invite_note_matches_the_process.js")
    res = subprocess.run(["node", script], capture_output=True, text=True,
                         timeout=120, cwd=ROOT)
    assert res.returncode == 0, res.stdout + res.stderr
    for needed in ("it does not say auto-book",
                   "it says the venue curates the calendar",
                   "an artist-books venue keeps the 11-16 wording",
                   "both processes in one send: claim neither",
                   "a ticked change does not eat an edit",
                   "the hand-booking room says you curate",
                   "a failed venue load still leaves something to send"):
        assert needed in res.stdout, (
            "the suite no longer covers %r:\n%s" % (needed, res.stdout))
    assert "ALL PASS" in res.stdout, res.stdout


def _my_venues(rows, uid=1):
    """Call the real endpoint over a throwaway sqlite, and return its JSON.

    The endpoint runs a raw `get_db_connection()` cursor rather than the
    session fixture, so the connection is what gets substituted. Rows come
    back as `sqlite3.Row`, which is what the handler indexes.
    """
    import backend.db as _bdb
    from backend.routes.me import get_my_venues

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE venues (id INTEGER PRIMARY KEY, user_id INTEGER, "
                 "venue_name TEXT, city TEXT, state TEXT, display_order INTEGER, "
                 "booking_mode TEXT, deleted_at TEXT)")
    conn.execute("CREATE TABLE entity_users (entity_type TEXT, entity_id INTEGER, "
                 "user_id INTEGER)")
    for r in rows:
        conn.execute(
            "INSERT INTO venues (id, user_id, venue_name, city, state, "
            "display_order, booking_mode, deleted_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
            (r["id"], uid, r["venue_name"], "Shawnee", "KS", r["id"],
             r.get("booking_mode")))
    conn.commit()

    real = _bdb.get_db_connection
    _bdb.get_db_connection = lambda *a, **k: conn
    try:
        resp = get_my_venues(user=SimpleNamespace(id=uid), db=None)
    finally:
        _bdb.get_db_connection = real
    return {v["id"]: v for v in json.loads(resp.body)}


def test_my_venues_says_which_venues_hand_book():
    """The dialog cannot pick a note without knowing each venue's process.

    One payload, several venues, one note -- so the field is per venue and
    not a property of "the" venue the page happens to be on.
    """
    out = _my_venues([
        {"id": 21, "venue_name": "The Aztec Shawnee Theater",
         "booking_mode": "venue_books"},
        {"id": 19, "venue_name": "Wolfe Canyon Taphouse",
         "booking_mode": "artist_books"},
    ])
    assert set(out) == {19, 21}
    assert out[21]["venue_books"] is True, out[21]
    assert out[19]["venue_books"] is False, out[19]


def test_my_venues_reads_the_mode_the_way_python_does():
    """Through `booking_mode.venue_books_sql`, not a typed-out comparison.

    That helper exists because a row saved as `'Venue_Books'` is
    VENUE_BOOKS to `normalize()` and `artist_books` to a bare `=` -- and
    this is the direction that hurts: the dialog would promise a
    hand-booking venue's acts that they can book themselves.
    """
    from backend.services import booking_mode as bm
    out = _my_venues([
        {"id": 1, "venue_name": "Ragged Case", "booking_mode": "  Venue_Books "},
        {"id": 2, "venue_name": "Never Answered", "booking_mode": None},
        {"id": 3, "venue_name": "Blank", "booking_mode": ""},
    ])
    assert out[1]["venue_books"] is True, (
        "a hand-booking venue saved with odd case or spacing reads as "
        "artist_books -- the dialog would promise its acts auto-booking")
    # And the two surfaces agree, which is the point of the shared helper.
    assert bm.normalize("  Venue_Books ") == bm.VENUE_BOOKS
    # Never answered is artist_books, the documented default.
    assert out[2]["venue_books"] is False
    assert out[3]["venue_books"] is False


def test_every_touched_script_moved_its_cache_buster():
    """A JS fix is not live until every page's `?v=` moves."""
    expect = {"user-dropdown.js": 41}
    app = os.path.join(ROOT, "app")
    seen = {k: set() for k in expect}
    for name in os.listdir(app):
        if not name.endswith(".html"):
            continue
        with open(os.path.join(app, name), encoding="utf-8") as fh:
            page = fh.read()
        for js in expect:
            for m in re.finditer(re.escape(js) + r"\?v=(\d+)", page):
                seen[js].add(int(m.group(1)))
    for js, floor in expect.items():
        assert seen[js], "%s is not loaded by any page" % js
        assert min(seen[js]) >= floor, (
            "%s is served at v=%s on some page, below the v=%s this change "
            "needs" % (js, sorted(seen[js]), floor))
        assert len(seen[js]) == 1, (
            "%s is served at %s -- one page kept an older copy"
            % (js, sorted(seen[js])))
