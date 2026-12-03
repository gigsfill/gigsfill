"""`open_all` is one UPDATE, and what it MEANS depends on the booking mode.

2026-12-03, the owner, on gig 780 -- an Aztec night (`venue_books`) with
slot 2 booked and slot 1 still open, showing the hold panel:

    "technically, venue that curates own calendar, the button 'Open Empty
     Slots To All' makes no sense, since they don't allow auto-booking.
     but regular venues will find this useful. ... is the easiest fix to
     add another button 'Leave Slot Un-Filled'?"

It is the same button. `resolve-exhausted`'s `open_all` arm does exactly
one thing -- `UPDATE gigs SET hold_status = NULL` -- and so does
`/hold/release`. At an `artist_books` venue that genuinely opens the empty
slots, because `book_gig` and `book_slot` 403 a held gig. At a
`venue_books` venue it opens nothing an artist can use, because
`block_direct_booking` 409s all three booking doors on the MODE whatever
`hold_status` says. So a second button would be a second control with one
effect, and what was wrong was the sentence.

The sentence lives on the SERVER, not in `hold-mgmt.js`: that handler
only ever sees this response, which carried no mode, so a branch written
there would have taken the artist_books arm every time and said "open for
any artist to book" at a hand-booking venue -- the exact wording the
change exists to remove. Two senders say it (`resolve-exhausted` and
`release_hold`), which is why both are driven here; the second was the
sibling copy carrying the same falsehood.

`venue_books` is also added to `GET /hold-status`, because the panel
needs the mode to pick a LABEL before anything is pressed.

One live-data note behind the fixture. Gig 780 had `hold_status =
'exhausted'` and **no hold rows at all**, so `from_lineup` --
`bool(_n and _n == _fin)` -- was False and the panel appeared on a
hand-booking venue speaking the rotation's vocabulary about a list that
was never there. The empty-waitlist case is therefore staged explicitly
below, since it is the shape the owner actually hit.
"""
import pytest
from sqlalchemy import text


def _mk(db, *, venue_id, gig_id, mode, booked_slot=False, hold='exhausted',
        hold_rows=0):
    """One venue, one two-slot night, `mode` as its booking mode."""
    uid = venue_id
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash,
                           is_admin)
        VALUES (:u, 'V', 'Owner', :e, 'h', 'false')"""),
        {"u": uid, "e": f"v{uid}@t.test"})
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state,
                            booking_mode, timezone)
        VALUES (:v, :u, :n, 'Shawnee', 'OK', :m, 'America/Chicago')"""),
        {"v": venue_id, "u": uid, "n": f"Venue {venue_id}", "m": mode})
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft,
                          hold_status)
        VALUES (:g, :v, '2099-06-01', '19:00', '23:00', 300, 'open',
                'Live Band', 1, 0, :h)"""),
        {"g": gig_id, "v": venue_id, "h": hold})
    db.execute(text("""
        INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (:g, 1, '19:00', '21:00', 150, 'open', 'Live Band')"""),
        {"g": gig_id})
    if booked_slot:
        aid = 9000 + venue_id
        db.execute(text("""
            INSERT INTO users (id, first_name, last_name, email,
                               password_hash, is_admin)
            VALUES (:u, 'A', 'Act', :e, 'h', 'false')"""),
            {"u": aid, "e": f"a{aid}@t.test"})
        db.execute(text("""
            INSERT INTO artists (id, user_id, name, city, state, artist_type)
            VALUES (:a, :u, 'The Act', 'Shawnee', 'OK', 'Live Band')"""),
            {"a": aid, "u": aid})
        db.execute(text("""
            INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time,
                                   pay, status, artist_type, artist_id)
            VALUES (:g, 2, '21:00', '23:00', 300, 'booked', 'Live Band', :a)"""),
            {"g": gig_id, "a": aid})
    else:
        db.execute(text("""
            INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time,
                                   pay, status, artist_type)
            VALUES (:g, 2, '21:00', '23:00', 300, 'open', 'Live Band')"""),
            {"g": gig_id})
    for i in range(hold_rows):
        aid = 9500 + venue_id * 10 + i
        db.execute(text("""
            INSERT INTO users (id, first_name, last_name, email,
                               password_hash, is_admin)
            VALUES (:u, 'W', 'Act', :e, 'h', 'false')"""),
            {"u": aid, "e": f"w{aid}@t.test"})
        db.execute(text("""
            INSERT INTO artists (id, user_id, name, city, state, artist_type)
            VALUES (:a, :u, :n, 'Shawnee', 'OK', 'Live Band')"""),
            {"a": aid, "u": aid, "n": f"Queued {i}"})
        db.execute(text("""
            INSERT INTO gig_waitlist (gig_id, artist_id, source, position,
                                      offer_sent, offer_declined)
            VALUES (:g, :a, 'hold', :p, 1, 1)"""),
            {"g": gig_id, "a": aid, "p": i})
    db.commit()

    class _U:
        id = uid
        is_admin = 'false'
    return _U()


# ── the payload the panel reads to choose a label ───────────────────────

@pytest.mark.parametrize("mode,expected", [
    ("venue_books", True),
    ("artist_books", False),
])
def test_hold_status_tells_the_panel_the_booking_mode(db, mode, expected):
    """Without this the panel cannot pick a label, and the old one was
    simply false at a hand-booking venue."""
    from backend.routes.gigs import get_hold_status
    vid = 600 if expected else 601
    user = _mk(db, venue_id=vid, gig_id=vid, mode=mode, booked_slot=True)
    out = get_hold_status(vid, user=user, db=db)
    assert out["is_held"] is True
    assert out["venue_books"] is expected, out


def test_the_panel_still_appears_when_the_hold_rows_are_gone(db):
    """Gig 780's real shape: `hold_status='exhausted'` with no hold rows,
    so `from_lineup` is False and the panel renders. The payload has to
    carry enough for the copy to avoid claiming a list declined."""
    from backend.routes.gigs import get_hold_status
    user = _mk(db, venue_id=602, gig_id=602, mode='venue_books',
               booked_slot=True, hold_rows=0)
    out = get_hold_status(602, user=user, db=db)
    assert out["from_lineup"] is False
    assert out["waitlist"] == [], out["waitlist"]
    assert out["open_slot_count"] == 1
    assert out["booked_slot_count"] == 1
    assert out["venue_books"] is True


def test_booked_slot_count_is_there_for_the_delete_warning(db):
    """`cancel_empty` deletes the whole gig when nothing is booked, so the
    dialog has to know which case it is in before asking."""
    from backend.routes.gigs import get_hold_status
    user = _mk(db, venue_id=603, gig_id=603, mode='artist_books',
               booked_slot=False)
    out = get_hold_status(603, user=user, db=db)
    assert out["booked_slot_count"] == 0
    assert out["open_slot_count"] == 2


# ── the two senders of the sentence ─────────────────────────────────────

def test_open_all_does_not_promise_a_hand_booked_night_to_artists(db):
    from backend.routes.gigs import resolve_exhausted_hold
    user = _mk(db, venue_id=610, gig_id=610, mode='venue_books',
               booked_slot=True)
    out = resolve_exhausted_hold(610, {"action": "open_all"},
                                 user=user, db=db)
    assert out["ok"] is True
    assert out["venue_books"] is True
    msg = out["message"]
    assert "open to all" not in msg.lower(), msg
    assert "un-filled" in msg.lower(), msg
    assert "line-up" in msg.lower(), msg
    # and it really did clear the hold, which is the whole action
    assert db.execute(text("SELECT hold_status FROM gigs WHERE id = 610")
                      ).scalar() is None


def test_open_all_still_says_open_to_all_at_a_normal_venue(db):
    from backend.routes.gigs import resolve_exhausted_hold
    user = _mk(db, venue_id=611, gig_id=611, mode='artist_books',
               booked_slot=True)
    out = resolve_exhausted_hold(611, {"action": "open_all"},
                                 user=user, db=db)
    assert out["venue_books"] is False
    assert "open to all artists" in out["message"].lower(), out["message"]


def test_release_hold_carries_the_same_split(db):
    """The sibling copy of the sentence. Fixing one and not the other is
    how it survived in the first place."""
    from backend.routes.gigs import release_hold
    user = _mk(db, venue_id=612, gig_id=612, mode='venue_books',
               booked_slot=True, hold='active', hold_rows=1)
    out = release_hold(612, user=user, db=db)
    assert out["ok"] is True
    assert out["venue_books"] is True
    assert "open to all" not in out["message"].lower(), out["message"]
    assert "does not open" in out["message"].lower(), out["message"]


def test_release_hold_still_says_open_to_all_at_a_normal_venue(db):
    from backend.routes.gigs import release_hold
    user = _mk(db, venue_id=613, gig_id=613, mode='artist_books',
               booked_slot=True, hold='active', hold_rows=1)
    out = release_hold(613, user=user, db=db)
    assert out["venue_books"] is False
    assert "open to all artists" in out["message"].lower(), out["message"]


# ── the thing that makes the label necessary ────────────────────────────

def test_clearing_the_hold_does_not_make_a_hand_booked_slot_bookable(db):
    """The fact the whole change rests on. If this ever stops holding,
    "Leave Slot Un-Filled" becomes the false label and "Open Empty Slots
    To All" becomes the true one."""
    from fastapi import HTTPException
    from backend.services import booking_mode
    from backend.routes.gigs import resolve_exhausted_hold
    user = _mk(db, venue_id=614, gig_id=614, mode='venue_books',
               booked_slot=True)
    resolve_exhausted_hold(614, {"action": "open_all"}, user=user, db=db)
    assert db.execute(text("SELECT hold_status FROM gigs WHERE id = 614")
                      ).scalar() is None
    # hold cleared, and the booking door still refuses
    with pytest.raises(HTTPException) as e:
        booking_mode.block_direct_booking(db, 614)
    assert e.value.status_code == 409


def test_clearing_the_hold_does_open_a_normal_venues_slot(db):
    """The other half, so the test above is not passing for every venue."""
    from backend.services import booking_mode
    from backend.routes.gigs import resolve_exhausted_hold
    user = _mk(db, venue_id=615, gig_id=615, mode='artist_books',
               booked_slot=True)
    resolve_exhausted_hold(615, {"action": "open_all"}, user=user, db=db)
    # no refusal from the mode gate at an artist_books venue
    booking_mode.block_direct_booking(db, 615)


# ── what the destructive arm actually does ──────────────────────────────

def test_cancel_empty_deletes_the_rows_rather_than_cancelling_them(db):
    """The per-gig dialog promised "The slot rows themselves stay on the
    gig -- they just become non-bookable", which stopped being true at
    the Jul 2026 spec rewrite. Pinned so the copy cannot drift back."""
    from backend.routes.gigs import resolve_exhausted_hold
    user = _mk(db, venue_id=620, gig_id=620, mode='artist_books',
               booked_slot=True)
    out = resolve_exhausted_hold(620, {"action": "cancel_empty"},
                                 user=user, db=db)
    assert out["gig_deleted"] is False
    assert out["deleted_count"] == 1, out
    rows = db.execute(text(
        "SELECT status FROM gig_slots WHERE gig_id = 620")).fetchall()
    assert [r[0] for r in rows] == ['booked'], rows
    assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE id = 620")
                      ).scalar() == 1


def test_cancel_empty_deletes_the_whole_gig_when_nothing_is_booked(db):
    """The common exhausted shape, and the case the old dialog was most
    wrong about: it said nothing would be removed."""
    from backend.routes.gigs import resolve_exhausted_hold
    user = _mk(db, venue_id=621, gig_id=621, mode='artist_books',
               booked_slot=False)
    out = resolve_exhausted_hold(621, {"action": "cancel_empty"},
                                 user=user, db=db)
    assert out["gig_deleted"] is True, out
    assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE id = 621")
                      ).scalar() == 0


def test_the_response_never_uses_the_field_the_old_message_read(db):
    """`hold-mgmt.js` reported `data.cancelled_count`, which this endpoint
    has never returned -- so the count always fell through its `|| 'the'`
    arm and the singular/plural test always lost."""
    from backend.routes.gigs import resolve_exhausted_hold
    user = _mk(db, venue_id=622, gig_id=622, mode='artist_books',
               booked_slot=True)
    out = resolve_exhausted_hold(622, {"action": "cancel_empty"},
                                 user=user, db=db)
    assert "cancelled_count" not in out, out
    assert "deleted_count" in out, out
