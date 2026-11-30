"""A notification about an act reaches everyone ON the act, not its owner.

2026-11-24, the owner, about the venue side: *"make sure all users of a
Venue see everything, they are all one in the same. just double check!
all emails, all site notifications, everything."* That sweep produced
`notify_venue_team` and `tests/test_a_venue_team_is_one_venue.py`.

The ACT has the same shape and did not get the same sweep. In
`stripe_connect.py` the asymmetry was visible in a single screenful: the
venue row was written once as a receipt and then fanned out to the venue
team in the third person, while the artist row beside it went to
`artists.user_id` alone -- even though the EMAIL a dozen lines further
down already resolved its recipients through `get_all_entity_users`. So a
bandmate on a two-person act was mailed "your payment has been cancelled"
and had nothing in their Activity Center to match it.

Five sites, all five venue-initiated money changes: cancel and reinstate a
gig's payment, cancel and reinstate one slot's, and the legacy
no-transaction cancel. Fixed 2026-11-30.

Deliberately NOT a tree-wide artist sweep. The venue one earns its keep
because `notify_venue_team` is now the only way to address a venue; an
equivalent for acts would flag every artist-directed sender in the
backend, which is a larger piece of work than the one asked for. What is
pinned here is the five sites that were fixed, by behavior, plus the one
rule that keeps them fixed.
"""
import io
import os
import re

import pytest
from sqlalchemy import text

from backend.routes import stripe_connect as sc

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "backend/routes/stripe_connect.py")

VENUE_OWNER = type("U", (), {"id": 12, "is_admin": "false",
                             "email": "vowner@example.com"})()


@pytest.fixture
def money(db, monkeypatch):
    """A booked slot with a cancellable payout, on a two-person act at a
    two-person venue. No card on file, so the fee charge is skipped and
    Stripe is never reached -- `init_stripe` is stubbed because the route
    calls it before it decides that."""
    monkeypatch.setattr(sc, "init_stripe", lambda _db: (None, {}))
    db.execute(text(
        "INSERT INTO users (id, first_name, last_name, email, password_hash) "
        "VALUES (11,'A','Owner','aowner@example.com','h'),"
        "       (12,'V','Owner','vowner@example.com','h'),"
        "       (13,'V','Manager','vmgr@example.com','h'),"
        "       (14,'A','Bandmate','mate@example.com','h')"))
    db.execute(text("INSERT INTO venues (id, venue_name, user_id) "
                    "VALUES (11, 'The Room', 12)"))
    db.execute(text("INSERT INTO artists (id, name, user_id) "
                    "VALUES (11, 'Two Up', 11)"))
    for etype, uid in (("venue", 13), ("artist", 14)):
        db.execute(text("INSERT INTO entity_users "
                        "(entity_type, entity_id, user_id, role) "
                        "VALUES (:t, 11, :u, 'member')"),
                   {"t": etype, "u": uid})
    db.execute(text(
        "INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay, "
        "status, is_multi_slot, title) VALUES "
        "(11, 11, '2099-06-17', '19:00', '23:00', 200.0, 'booked', 1, "
        "'Saturday')"))
    db.execute(text(
        "INSERT INTO gig_slots (id, gig_id, slot_number, artist_id, status, "
        "pay, start_time, end_time) VALUES "
        "(111, 11, 1, 11, 'booked', 200.0, '19:00', '21:00')"))
    db.execute(text(
        "INSERT INTO transactions (id, gig_id, artist_id, slot_id, "
        "amount_cents, venue_charge_cents, artist_payout_cents, "
        "commission_cents, status, transaction_type, notes) "
        "VALUES (901, 11, 11, 111, 20000, 0, 20000, 0, 'scheduled', "
        "'artist_payout', 'Slot 111')"))
    db.commit()
    return db


def _notes(db, side):
    return db.execute(
        text("SELECT user_id, message FROM notifications "
             "WHERE entity_type = :s ORDER BY user_id"),
        {"s": side}).mappings().all()


def test_cancelling_a_slots_payment_tells_the_whole_act(money):
    sc.cancel_slot_payment({"slot_id": 111, "reason": "double booked"},
                           user=VENUE_OWNER, db=money)

    act = {r["user_id"]: r["message"] for r in _notes(money, "artist")}
    assert set(act) == {11, 14}, (
        "the act's notification reached %s; 14 is the bandmate on "
        "`entity_users`, who gets the EMAIL either way" % sorted(act))
    for uid, msg in act.items():
        assert "cancelled your payment" in msg, (uid, msg)


def test_the_venue_keeps_its_receipt_and_the_team_keeps_the_third_person(money):
    sc.cancel_slot_payment({"slot_id": 111, "reason": "double booked"},
                           user=VENUE_OWNER, db=money)

    ven = {r["user_id"]: r["message"] for r in _notes(money, "venue")}
    assert set(ven) == {12, 13}, sorted(ven)
    assert ven[12].startswith("You cancelled"), ven[12]
    assert not ven[13].startswith("You cancelled"), (
        "the manager who did not press it is told they did")


def test_nobody_is_told_twice(money):
    sc.cancel_slot_payment({"slot_id": 111, "reason": "double booked"},
                           user=VENUE_OWNER, db=money)
    rows = money.execute(text(
        "SELECT user_id, COUNT(*) c FROM notifications "
        "GROUP BY user_id HAVING c > 1")).mappings().all()
    assert not rows, [dict(r) for r in rows]


def test_every_artist_row_in_the_money_routes_goes_through_the_team_helper():
    """The rule, so a sixth money route cannot be written the old way.

    An artist-directed raw INSERT is the shape that was wrong at all five
    sites: it names ONE `user_id`. The venue rows legitimately still use
    one -- they are a receipt for whoever acted -- so the sweep is for
    the artist side only.
    """
    src = io.open(SRC, encoding="utf-8").read()
    inserts = list(re.finditer(r"INSERT INTO notifications", src))
    assert inserts, "stripe_connect.py writes no notifications at all"
    for m in inserts:
        # The `VALUES` list carries the side as a literal.
        tail = src[m.end():m.end() + 600]
        assert "'artist', :aid" not in tail, (
            "an artist-directed notification is a raw INSERT again, so it "
            "reaches the act's owner and nobody else: "
            + tail[:160])
    assert src.count("notify_artist_team(") == 5, (
        "expected the five money routes to fan out to the act; found %d"
        % src.count("notify_artist_team("))
