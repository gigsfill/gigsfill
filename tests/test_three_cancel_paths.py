"""The three cancellation endpoints, side by side.

CLAUDE.md names these as a hot spot: *"Three cancellation endpoints in
routes/gigs.py, easy to fix one and miss others ... All three need
consistent transaction cleanup, flyer cleanup, and `last_cancelled_artist_id`
handling."*

No test drove any of them, for a mechanical reason: `tests/conftest.py`'s
hand-written `gigs` table had no `last_cancelled_artist_id` column, so the
invariant was unreachable. The fixture mirrors production's columns as of
2026-11-16, so it is reachable now, and this is the first thing worth
pointing at the gap.

**Why `last_cancelled_artist_id` matters.** A gig that reopens after a
cancellation gets blasted to nearby artists. The artist who just cancelled
must not be in that blast -- being invited back to the date you dropped is
the kind of thing a venue hears about. So every path that reopens a gig has
to record who left.

The email transport is replaced for the whole module: `_smtp_send` is the
one function all 32 senders funnel through (see test_admin_email_log.py), so
patching it there means no cancellation mail can leave, by any route.
"""
import asyncio
import json
import types

import pytest
from sqlalchemy import text

import backend.email_service as _es


@pytest.fixture(autouse=True)
def no_mail(monkeypatch):
    """Nothing leaves. Returns the list of what would have."""
    sent = []
    monkeypatch.setattr(_es, "_smtp_send",
                        lambda *a, **k: sent.append((a, k)), raising=True)
    return sent


def _run(coro):
    """Two of the three endpoints are `async def`, and pytest-asyncio is not
    installed here. Driving the coroutine directly is enough: neither awaits
    anything but its own request body."""
    return asyncio.run(coro)


def _user(uid):
    return types.SimpleNamespace(id=uid)


class _Req:
    """A Request whose body is JSON. `cancel_gig` and `delete_gig_with_slots`
    read `await request.json()`; `cancel_slot` takes a plain dict."""

    def __init__(self, payload=None, content_type="application/json"):
        self._payload = payload or {}
        self.query_params = {}
        # `delete_gig_with_slots` only reads the body when the content type
        # says JSON, and every default it falls back to is the destructive
        # one. A harness without this header silently tested "delete the
        # gig" while asking for "keep it open".
        self.headers = {"content-type": content_type} if content_type else {}
        self.client = types.SimpleNamespace(host="127.0.0.1")

    async def json(self):
        return self._payload

    async def body(self):
        return json.dumps(self._payload).encode()


@pytest.fixture
def booked_night(db, seed_entities):
    """A two-slot night, both slots booked, each with a payout row.

    Artist 10 (Alice Band) on slot 1, artist 11 (Charlie Solo) on slot 2.
    """
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, band_formats)
        VALUES (900, 20, '2027-04-10', '19:00', '23:00', 200, 'booked', 1,
                'Live Band', 'Trio,Full Band')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_id, artist_type)
        VALUES (9001, 900, 1, '19:00', '21:00', 150, 'booked', 10, 'Live Band'),
               (9002, 900, 2, '21:00', '23:00', 200, 'booked', 11, 'Live Band')"""))
    db.execute(text("""
        INSERT INTO transactions (id, gig_id, from_user_id, to_user_id,
                                  artist_id, amount_cents, venue_charge_cents,
                                  artist_payout_cents, commission_cents,
                                  status, transaction_type)
        VALUES (9100, 900, 2, 1, 10, 15000, 15750, 13500, 1500,
                'scheduled', 'artist_payout'),
               (9101, 900, 2, 3, 11, 20000, 21000, 18000, 2000,
                'scheduled', 'artist_payout')"""))
    db.commit()
    return {"gig_id": 900, "slot1": 9001, "slot2": 9002}


def _state(db, gig_id=900):
    gig = dict(db.execute(text(
        "SELECT status, artist_id, last_cancelled_artist_id FROM gigs "
        "WHERE id = :g"), {"g": gig_id}).mappings().first() or {})
    slots = [dict(r) for r in db.execute(text(
        "SELECT id, status, artist_id FROM gig_slots WHERE gig_id = :g "
        "ORDER BY slot_number"), {"g": gig_id}).mappings().all()]
    txns = [dict(r) for r in db.execute(text(
        "SELECT id, artist_id, status FROM transactions WHERE gig_id = :g "
        "ORDER BY id"), {"g": gig_id}).mappings().all()]
    return gig, slots, txns


# ── the invariant CLAUDE.md names ─────────────────────────────────────────

def test_cancel_slot_records_who_left(db, booked_night):
    """`POST /api/gigs/slots/{id}/cancel` — the artist's own cancel."""
    from backend.routes.gigs import cancel_slot
    cancel_slot(900, booked_night["slot1"],
                {"cancelled_by": "artist", "cancellation_reason": "van died"},
                db=db, user=_user(1))
    gig, slots, txns = _state(db)
    assert gig["last_cancelled_artist_id"] == 10
    # Slot 1 is open again; slot 2's booking is untouched.
    assert (slots[0]["status"], slots[0]["artist_id"]) == ("open", None)
    assert (slots[1]["status"], slots[1]["artist_id"]) == ("booked", 11)
    # Only the leaver's money is cleaned up.
    assert [t["artist_id"] for t in txns] == [11]


def test_cancel_gig_records_who_left(db, booked_night):
    """`DELETE /api/gigs/{id}/cancel` with an explicit artist_id — the path
    a venue takes to cancel one artist off a multi-slot night."""
    from backend.routes.gigs import cancel_gig
    _run(cancel_gig(900, _Req({"cancelled_by": "venue", "artist_id": 10,
                                "keep_open": True}),
                        db=db, user=_user(2)))
    gig, slots, txns = _state(db)
    assert gig["last_cancelled_artist_id"] == 10, (
        "a reopened gig must remember who dropped it, or the blast invites "
        "them straight back")
    assert (slots[0]["status"], slots[0]["artist_id"]) == ("open", None)
    assert [t["artist_id"] for t in txns] == [11]


def test_the_venue_ui_button_records_who_left(db, booked_night):
    """`DELETE /api/gigs/{id}/with-slots` — the one the venue's "Cancel Gig"
    button actually calls, per CLAUDE.md, and so the one most worth
    pinning."""
    from backend.routes.gigs import delete_gig_with_slots
    _run(delete_gig_with_slots(
        900, _Req({"keep_open": True, "cancellation_reason": "flooding"}),
        db=db, user=_user(2)))
    gig, slots, txns = _state(db)
    assert gig["status"] == "open"
    # Both artists are off it, and one of them is recorded as the last to
    # leave -- the column holds a single id, so either is correct.
    assert [s["artist_id"] for s in slots] == [None, None]
    assert gig["last_cancelled_artist_id"] in (10, 11), (
        "cancelling a whole night left last_cancelled_artist_id NULL, so the "
        "reopen blast would mail both artists the date they just lost")
    assert txns == [], "every payout row for a cancelled night must go"


# ── and they agree with each other ────────────────────────────────────────

def test_all_three_leave_the_slot_bookable(db, seed_entities):
    """One artist, one slot, cancelled three ways. Whatever route the venue
    or the artist took, the end state has to be the same: the slot is open,
    nobody is on it, the money is gone, and the gig remembers who left."""
    from backend.routes.gigs import (cancel_gig, cancel_slot,
                                     delete_gig_with_slots)

    def run(which, gid):
        db.execute(text("""
            INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                              status, is_multi_slot, artist_type)
            VALUES (:g, 20, '2027-05-02', '20:00', '23:00', 200, 'booked', 0,
                    'Live Band')"""), {"g": gid})
        db.execute(text("""
            INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time,
                                   pay, status, artist_id)
            VALUES (:g, 1, '20:00', '23:00', 200, 'booked', 10)"""), {"g": gid})
        db.execute(text("""
            INSERT INTO transactions (gig_id, from_user_id, to_user_id,
                                      artist_id, amount_cents,
                                      venue_charge_cents, artist_payout_cents,
                                      commission_cents, status,
                                      transaction_type)
            VALUES (:g, 2, 1, 10, 20000, 21000, 18000, 2000,
                    'scheduled', 'artist_payout')"""),
            {"g": gid})
        db.execute(text("UPDATE gigs SET artist_id = 10 WHERE id = :g"),
                   {"g": gid})
        db.commit()
        sid = db.execute(text(
            "SELECT id FROM gig_slots WHERE gig_id = :g"), {"g": gid}).scalar()
        if which == "slot":
            cancel_slot(gid, sid, {"cancelled_by": "artist"},
                        db=db, user=_user(1))
        elif which == "gig":
            _run(cancel_gig(gid, _Req({"cancelled_by": "venue",
                                        "artist_id": 10, "keep_open": True}),
                                db=db, user=_user(2)))
        else:
            _run(delete_gig_with_slots(gid, _Req({"keep_open": True}),
                                       db=db, user=_user(2)))
        return _state(db, gid)

    results = {}
    for n, which in enumerate(("slot", "gig", "with-slots"), start=1):
        results[which] = run(which, 910 + n)

    for which, (gig, slots, txns) in results.items():
        assert gig["status"] == "open", f"{which}: gig not reopened"
        assert gig["artist_id"] is None, f"{which}: gigs.artist_id still set"
        assert slots and slots[0]["status"] == "open", f"{which}: slot not open"
        assert slots[0]["artist_id"] is None, f"{which}: artist still on slot"
        assert txns == [], f"{which}: payout row survived"
        assert gig["last_cancelled_artist_id"] == 10, (
            f"{which}: did not record who cancelled")


# ── an unreadable body must not mean "delete it" ──────────────────────────

def test_a_body_we_cannot_parse_is_refused_not_obeyed(db, booked_night):
    """Every default in `delete_gig_with_slots` is the destructive one --
    `keep_open = False` means delete the gig and its slots outright. The
    parse used to be wrapped in `except Exception: pass`, so a body the
    venue sent and the server could not read was silently read as "delete
    it permanently", on the endpoint CLAUDE.md names as the venue UI's own
    Cancel Gig button."""
    from fastapi import HTTPException
    from backend.routes.gigs import delete_gig_with_slots

    class _Broken(_Req):
        async def body(self):
            return b"{not json"

    with pytest.raises(HTTPException) as err:
        _run(delete_gig_with_slots(900, _Broken({}), db=db, user=_user(2)))
    assert err.value.status_code == 400
    assert "Nothing was changed" in err.value.detail
    # And nothing was.
    gig, slots, txns = _state(db)
    assert gig["status"] == "booked"
    assert [s["artist_id"] for s in slots] == [10, 11]
    assert len(txns) == 2


def test_a_request_with_no_body_at_all_still_deletes(db, booked_night):
    """The hold-offer banner sends no body and no content type, behind a
    confirm that says "This cannot be undone" -- so the defaults are what
    it means. The refusal above must not break it."""
    from backend.routes.gigs import delete_gig_with_slots
    _run(delete_gig_with_slots(900, _Req({}, content_type=None),
                               db=db, user=_user(2)))
    assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE id = 900")).scalar() == 0
    assert db.execute(text(
        "SELECT COUNT(*) FROM gig_slots WHERE gig_id = 900")).scalar() == 0


def test_an_empty_body_with_a_json_header_still_takes_the_defaults(db, booked_night):
    """A client that sets the content type and sends nothing is not a client
    that failed to be read -- `apiDeleteSafe` only sets the header when it
    has a body, but a proxy may add one. Treat it as no body, which is what
    it is, rather than refusing a request nobody malformed."""
    from backend.routes.gigs import delete_gig_with_slots

    class _Empty(_Req):
        async def body(self):
            return b""

    _run(delete_gig_with_slots(900, _Empty({}), db=db, user=_user(2)))
    assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE id = 900")).scalar() == 0


def test_the_approval_columns_are_declared_in_the_real_schema(tmp_path, monkeypatch):
    """`gigs.approval_requested_at`, `gigs.approval_token` and
    `gig_slots.approval_requested_at` were declared NOWHERE but
    `gigs._ensure_approval_columns`, whose own docstring says *"the
    canonical schema declarations live in db.py:setup_database() so this
    function is a defensive backstop"*. A grep for the name in db.py
    returned nothing: it was the only declaration site. So a fresh
    deployment had no such column until some request happened to run that
    backstop, and the function was described in a way that invited someone
    to delete it.

    Built from a FRESH database on purpose. The suite's schema template is
    a long-lived temp file and `setup_database()` is additive, so a column
    deleted from db.py would linger there and this would pass on a schema
    that no longer declares it.
    """
    import importlib
    import sqlite3
    monkeypatch.setenv("GIGSFILL_DB_PATH", str(tmp_path / "fresh.db"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    import backend.db as _db
    _db = importlib.reload(_db)
    assert str(_db.DB_PATH).startswith(str(tmp_path)), _db.DB_PATH
    try:
        _db.setup_database()
        con = sqlite3.connect(str(_db.DB_PATH))
        cols = lambda t: {r[1] for r in con.execute(f"PRAGMA table_info({t})")}
        try:
            assert "approval_requested_at" in cols("gigs")
            assert "approval_token" in cols("gigs")
            assert "approval_requested_at" in cols("gig_slots")
            # The table the same backstop creates was already declared here;
            # this is what the columns now match.
            assert con.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
                "AND name='pending_approval_tokens'").fetchone()[0] == 1
        finally:
            con.close()
    finally:
        # Leave the module pointing back at the suite's own temp file.
        importlib.reload(_db)


# ── deleting an EMPTY gig is not a cancellation (2026-11-19) ──────────────
#
# The owner: *"then, i deleted a gig i was creating before i actually saved
# it, it deleted it but the Activity Center showed i cancelled a gig,
# shouldn't do that."*
#
# The artist-side loop in `delete_gig_with_slots` is scoped -- `for s in
# booked_slots` -- so an empty gig mailed nobody. The venue-side one was not
# scoped at all, so deleting a gig nobody had booked wrote "<venue> has
# cancelled the Gig on <date>. Reason: No reason provided" into the Activity
# Center of every user on the venue. Wrong twice: nothing was cancelled, and
# there was nobody to cancel on.


@pytest.fixture
def empty_night(db, seed_entities):
    """An open gig with open slots -- the gig the owner was mid-creation on."""
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, band_formats)
        VALUES (910, 20, '2027-05-12', '19:00', '23:00', 200, 'open', 1,
                'Live Band', 'Trio')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_id, artist_type)
        VALUES (9101, 910, 1, '19:00', '21:00', 150, 'open', NULL, 'Live Band'),
               (9102, 910, 2, '21:00', '23:00', 200, 'open', NULL, 'Live Band')"""))
    db.commit()
    return 910


def _cancel_notices(db, since_id=0):
    """Every `gig_cancelled` row written after `since_id`.

    Scoped by id rather than by gig or venue: a delete passes `gig_id=None`
    (the gig row is gone and there is no ON DELETE CASCADE), so a filter on
    `gig_id` would match nothing and pass no matter what the endpoint did.
    """
    return [dict(r) for r in db.execute(text(
        "SELECT id, user_id, notification_type, message FROM notifications "
        "WHERE id > :since AND notification_type = 'gig_cancelled' "
        "ORDER BY id"), {"since": since_id}).mappings().all()]


def _max_notification_id(db):
    return db.execute(text(
        "SELECT COALESCE(MAX(id), 0) FROM notifications")).scalar() or 0


def test_deleting_an_unbooked_gig_reports_no_cancellation(db, empty_night):
    """The owner's report, exactly: delete a gig nobody booked, and the
    Activity Center must stay quiet."""
    from backend.routes.gigs import delete_gig_with_slots
    before = _max_notification_id(db)
    _run(delete_gig_with_slots(
        empty_night, _Req({"keep_open": False, "keep_cancelled": False}),
        db=db, user=_user(2)))

    # It really was deleted -- otherwise this test passes for the wrong
    # reason, having never reached the notification code at all.
    assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE id = :g"),
                      {"g": empty_night}).scalar() == 0
    assert db.execute(text("SELECT COUNT(*) FROM gig_slots WHERE gig_id = :g"),
                      {"g": empty_night}).scalar() == 0

    assert _cancel_notices(db, before) == [], (
        "deleting a gig nobody had booked told the venue it 'has cancelled "
        "the Gig' -- nothing was cancelled and there was nobody to cancel on")


def test_marking_an_unbooked_gig_cancelled_is_also_quiet(db, empty_night):
    """Same gig, the other outcome. "Show as Cancelled" leaves the gig on the
    calendar, where the venue can see it says CANCELLED -- so the row in
    their own Activity Center still tells them nothing they did not just do.
    """
    from backend.routes.gigs import delete_gig_with_slots
    before = _max_notification_id(db)
    _run(delete_gig_with_slots(
        empty_night, _Req({"keep_open": False, "keep_cancelled": True}),
        db=db, user=_user(2)))
    assert db.execute(text("SELECT status FROM gigs WHERE id = :g"),
                      {"g": empty_night}).scalar() == "cancelled", (
        "the gig has to survive, or this is the delete case again")
    assert _cancel_notices(db, before) == []


def test_cancelling_a_BOOKED_night_still_tells_the_venue(db, booked_night):
    """The other side of the gate, and the reason it is a gate rather than a
    deletion: when artists really were on the night, a venue's other users
    have to learn the date is gone. Suppressing this would be the worse bug
    of the two, and a test for the quiet case alone would not notice.
    """
    from backend.routes.gigs import delete_gig_with_slots
    before = _max_notification_id(db)
    _run(delete_gig_with_slots(
        900, _Req({"keep_open": False, "keep_cancelled": False,
                   "cancellation_reason": "flooding"}),
        db=db, user=_user(2)))
    rows = _cancel_notices(db, before)
    # Venue user 2 owns venue 20; artists 10 and 11 are users 1 and 3.
    assert 2 in [r["user_id"] for r in rows], (
        "the venue's own users heard nothing about a night that really was "
        "cancelled")
    assert any("flooding" in r["message"] for r in rows
               if r["user_id"] == 2), "and the reason they gave travels with it"
    # The artists are told too -- that loop was always scoped correctly, but
    # it shares the gate's snapshot, so it is worth pinning here.
    assert {1, 3} <= {r["user_id"] for r in rows}, (
        "both booked artists must be notified")


def test_the_gate_is_decided_before_anything_is_deleted(db, empty_night):
    """A gate that reads the gig row AFTER the delete answers "nobody" for
    every gig, booked or not -- it would pass the two quiet tests above and
    silently stop notifying real cancellations. So the snapshot has to be
    taken up front, next to `booked_slots`.
    """
    import inspect

    from backend.routes import gigs as g
    src = inspect.getsource(g.delete_gig_with_slots)
    decided = src.index("anybody_was_booked = bool(booked_slots)")
    used = src.index("if anybody_was_booked:")
    # The destructive steps, by the names they actually go under: the
    # per-artist cleanup, the tidy-up DELETEs, and the row deletion itself
    # (which is `delete_gig_completely`, not an inline DELETE).
    MARKERS = ("cleanup_gig_records(db, gig_id",
               "delete_gig_completely(db, gig_id)",
               "DELETE FROM public_activity WHERE gig_id = :gid")
    found = [m for m in MARKERS if m in src]
    assert len(found) == len(MARKERS), (
        f"the delete path has been renamed -- this test is stale: {found}")
    for m in found:
        assert decided < src.index(m), (
            f"anybody_was_booked is computed after `{m}`, so it can only "
            f"ever answer 'nobody' and every real cancellation goes unsaid")
    assert decided < used


# ── the dialog in front of it (2026-11-19) ───────────────────────────────

import pathlib as _pl
import re as _re

_ROOT = _pl.Path(__file__).resolve().parent.parent
_VCG = _ROOT / "app/static/js/venue.create-gigs.js"
_PAGE = _ROOT / "app/venue-create-gigs.html"


def _cancel_mode_block():
    src = _VCG.read_text()
    i = src.index("const _cancelMode =")
    return src[i:src.index(";", i)]


def test_the_unbooked_default_and_its_fallback_agree():
    """Two places decide what an unbooked gig's Delete does: the radio that
    renders pre-checked, and the `??` fallback for when no radio is checked.
    They disagreed -- the radio said `delete_gig`, the fallback said
    `keep_cancelled` -- which is the outcome the owner objected to twice
    (*"i deleted it, it should be removed completely!!!"*). Unreachable while
    the radio renders, and a stale cached page is how that stops being true.
    """
    src = _VCG.read_text()
    checked = src[src.index("const deleteGigChecked ="):]
    checked = checked[:checked.index(";")]
    assert "bookedCount > 0 ? '' : 'checked'" in checked, (
        "the delete radio is no longer pre-checked for an unbooked gig")
    block = _cancel_mode_block()
    assert "'delete_gig'" in block, (
        "the no-radio fallback must agree with the pre-checked radio; it "
        f"currently reads: {block}")
    assert "keep_cancelled" not in block.split("??")[-1], (
        "the fallback still marks an unbooked gig cancelled instead of "
        "deleting it")


def test_the_button_says_which_outcome_is_running():
    """*"When clicking Delete Gig, it shows 'Cancelling...'"* -- on the
    button the owner had just pressed labelled Delete Gig, for a gig nobody
    had booked."""
    src = _VCG.read_text()
    i = src.index("deleteBtn.textContent = _cancelMode")
    block = src[i:src.index(";", i)]
    assert "'Deleting...'" in block, "a delete has to say it is deleting"
    assert "delete_gig" in block, "and it has to branch on the mode to know"


def test_the_page_serves_the_new_copy():
    """CLAUDE.md and hard experience: the cache-buster IS the deploy. Every
    fix in this file is in a static file the browser caches, so a bump that
    does not move leaves the old dialog live with no sign of it."""
    m = _re.search(r"venue\.create-gigs\.js\?v=(\d+)", _PAGE.read_text())
    assert m, "the page no longer cache-busts the module"
    assert int(m.group(1)) >= 284, (
        f"stale cache-buster ({m.group(0)}): the delete-dialog fixes landed "
        f"at v=284 and the browser will keep serving what it has")
