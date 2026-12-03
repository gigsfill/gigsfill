"""A finished hold on a hand-booked night that is already filled is not
a pending offer, and the banner must drop it for the same reason the
modal panel does.

2026-12-03, the owner, looking at gig 780 -- an Aztec night
(`venue_books`) with slot 2 booked and slot 1 still open:

    "why do we need the top section that says: Open Slot - Nothing
     Required ... why can't we make this behave the same way single slot
     gigs do"

He read it as a single-vs-multi difference and it is not: the Dec 5
night is quiet because its `hold_status` is NULL, while gig 780's is
`exhausted` from a rotation whose rows have since been swept.

`hold_status` gates nothing at a `venue_books` venue --
`block_direct_booking` 409s all three booking doors on the MODE whatever
the hold says -- so on a night that already has somebody on it there is
nothing to decide and nothing at stake. `hold-mgmt.js` stops rendering
its panel, and this feed stops counting the night, because a banner
saying "1 needs your call" that opens a modal with no panel in it is the
dead end the panel removal would otherwise create. Gig 780 reached that
banner as `needs_action` with an EMPTY artist list, rendering as "No
artists left".

All three conditions are load-bearing and each test below takes one
away. The fourth test is the one that matters most: `block_direct_booking`
still refuses, so suppressing the row cannot be read as opening the date.
"""
import pytest
from sqlalchemy import text

from tests.test_one_action_two_truths import _mk


def _banner(user, db):
    from backend.routes.gigs import my_venue_hold_offers
    return my_venue_hold_offers(user=user, db=db)["offers"]


def _ids(offers):
    return [o["gig_id"] for o in offers]


# ── the night the owner was looking at ──────────────────────────────────

def test_a_settled_hand_booked_night_is_not_a_pending_offer(db):
    user = _mk(db, venue_id=820, gig_id=820, mode='venue_books',
               booked_slot=True, hold='exhausted')
    assert _ids(_banner(user, db)) == [], (
        "gig 820 is hand-booked, finished and already has an act on it -- "
        "the banner has nothing to ask about")


# ── take one condition away at a time ───────────────────────────────────

def test_a_normal_venue_keeps_the_same_night(db):
    """At an `artist_books` venue the hold is exactly what keeps
    `book_gig` / `book_slot` 403ing slot 1, so the venue has to be told."""
    user = _mk(db, venue_id=821, gig_id=821, mode='artist_books',
               booked_slot=True, hold='exhausted')
    offers = _banner(user, db)
    assert _ids(offers) == [821]
    assert offers[0]["needs_action"] is True


def test_an_empty_hand_booked_night_keeps_its_row(db):
    """With nothing booked the panel is still the venue's only door to
    leaving the slots alone or clearing them, so the banner keeps
    pointing at it."""
    user = _mk(db, venue_id=822, gig_id=822, mode='venue_books',
               booked_slot=False, hold='exhausted')
    assert _ids(_banner(user, db)) == [822]


def test_an_active_hold_is_always_a_pending_offer(db):
    """An ACTIVE hold has offers out on the night. That is the whole
    point of this banner and the mode does not enter into it."""
    user = _mk(db, venue_id=823, gig_id=823, mode='venue_books',
               booked_slot=True, hold='active', hold_rows=1)
    assert _ids(_banner(user, db)) == [823]


# ── the fact the suppression rests on ───────────────────────────────────

def test_dropping_the_row_does_not_open_the_date(db):
    """The row is dropped because nothing is at stake, NOT because the
    night became bookable. If this ever stops refusing, the suppression
    above is hiding a decision the venue really does have to make."""
    from backend.services import booking_mode
    from fastapi import HTTPException

    _mk(db, venue_id=824, gig_id=824, mode='venue_books',
        booked_slot=True, hold='exhausted')
    with pytest.raises(HTTPException) as e:
        booking_mode.block_direct_booking(db, 824)
    assert e.value.status_code == 409

    # And it refuses for the MODE, not the hold -- clearing the hold
    # changes nothing, which is the whole argument.
    db.execute(text("UPDATE gigs SET hold_status = NULL WHERE id = 824"))
    db.commit()
    with pytest.raises(HTTPException) as e2:
        booking_mode.block_direct_booking(db, 824)
    assert e2.value.status_code == 409


def test_a_lookup_failure_leaves_the_banner_alone(db):
    """The gate falls OPEN, like every other read-side gate in this feed:
    a booking-mode lookup that raises must not silently empty a venue's
    pending offers."""
    import backend.services.booking_mode as bm

    user = _mk(db, venue_id=825, gig_id=825, mode='venue_books',
               booked_slot=True, hold='exhausted')
    # Sanity: suppressed while the lookup works.
    assert _ids(_banner(user, db)) == []

    real = bm.venue_books
    bm.venue_books = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    try:
        assert _ids(_banner(user, db)) == [825]
    finally:
        bm.venue_books = real
