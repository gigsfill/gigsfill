"""A receipt is addressed to whoever pressed the button.

The five money routes in `stripe_connect.py` write TWO venue-side rows
for one change: a receipt in the second person -- *"You cancelled payment
to Two Up for Saturday"* -- and the same news in the third person to the
rest of the venue's team, who are excluded from each other's receipt.
That shape is right, and it was aimed at the wrong person: both the
receipt and the `exclude_user_id` read `venues.user_id`, the venue's
OWNER, whoever actually clicked.

So on a venue with a manager on `entity_users` -- Wolfe Canyon's shape,
and the configuration that produced the whole 2026-11-24 sweep -- a
manager cancelling a payment left:

  * the OWNER holding *"You cancelled payment to ..."* for something they
    had not done, and
  * the MANAGER who did it holding the third-person row written for
    bystanders.

Identical to the defect found in `preferred_artists.py` on 2026-11-30 and
fixed there the same day; CLAUDE.md recorded these five as a known
remaining item rather than the pattern to copy. Fixed 2026-11-30.

What is pinned here is the thing a reader cannot check by eye: that the
receipt lands on the actor, by behavior, for four of the five routes --
and one source rule covering all five, so a sixth money route cannot be
written the old way.
"""
import io
import os
import re

import pytest
from sqlalchemy import text

from backend.routes import stripe_connect as sc

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "backend/routes/stripe_connect.py")

#: The venue's owner (12) and a manager on `entity_users` (13). Every
#: test below runs the route as the MANAGER, because an owner acting is
#: the one case the bug was invisible in -- and that is exactly the case
#: `tests/test_the_act_is_a_team_too.py` happened to exercise.
OWNER = type("U", (), {"id": 12, "is_admin": "false",
                       "email": "vowner@example.com"})()
MANAGER = type("U", (), {"id": 13, "is_admin": "false",
                         "email": "vmgr@example.com"})()


class _FakeStripe:
    """Enough of the Stripe module for `reinstate_gig_payment`.

    It charges the venue's card before it notifies anybody, so unlike
    the other four this route cannot be reached with Stripe absent. The
    fake records nothing and asserts nothing -- the money is not what
    this file is about -- it exists so the notification lines run.
    """
    class _Obj:
        def __init__(self, _id):
            self.id = _id
            self.latest_charge = "ch_fake"

    class PaymentIntent:
        @staticmethod
        def create(**kw):
            return _FakeStripe._Obj("pi_fake")

        @staticmethod
        def retrieve(_id):
            return _FakeStripe._Obj(_id)

    class Transfer:
        @staticmethod
        def create(**kw):
            return _FakeStripe._Obj("tr_fake")

    class Refund:
        @staticmethod
        def create(**kw):
            return _FakeStripe._Obj("re_fake")


@pytest.fixture
def venue_with_a_manager(db, monkeypatch):
    """A two-person venue, a two-person act, and one gig per route.

    No real mail: the routes each send to both sides, and the standing
    instruction on this project is that a test never puts a message in
    front of a real user.
    """
    monkeypatch.setattr(sc, "init_stripe", lambda _db: (_FakeStripe(), {}))

    import backend.email_service as es

    class _Silent:
        def __init__(self, *a, **k):
            pass

        def send_notification_email(self, *a, **k):
            return True

        def send_email(self, *a, **k):
            return True

    monkeypatch.setattr(es, "EmailService", _Silent)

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

    # gig 11 — multi-slot, for the two per-slot routes.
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
        "commission_cents, status, transaction_type, notes) VALUES "
        "(900, 11, NULL, NULL, 20000, 20000, 0, 0, 'scheduled', "
        "'venue_charge', 'Parent'), "
        "(901, 11, 11, 111, 20000, 0, 20000, 0, 'scheduled', "
        "'artist_payout', 'Slot 111')"))

    # gig 12 — single-slot with a scheduled charge, for the main
    # `cancel_gig_payment` path. commission 0 so no fee is charged.
    db.execute(text(
        "INSERT INTO gigs (id, venue_id, artist_id, date, start_time, "
        "end_time, pay, status, is_multi_slot, title) VALUES "
        "(12, 11, 11, '2099-07-04', '20:00', '23:00', 300.0, 'booked', 0, "
        "'Friday')"))
    db.execute(text(
        "INSERT INTO transactions (id, gig_id, artist_id, amount_cents, "
        "venue_charge_cents, artist_payout_cents, commission_cents, status, "
        "transaction_type, notes) VALUES "
        "(902, 12, 11, 30000, 30000, 30000, 0, 'scheduled', 'single', 'x')"))

    # gig 13 — single-slot with NO transaction at all, which is the
    # legacy branch of `cancel_gig_payment`.
    db.execute(text(
        "INSERT INTO gigs (id, venue_id, artist_id, date, start_time, "
        "end_time, pay, status, is_multi_slot, title) VALUES "
        "(13, 11, 11, '2099-08-01', '20:00', '23:00', 150.0, 'booked', 0, "
        "'Legacy')"))

    # gig 14 — an already-cancelled single charge, for
    # `reinstate_gig_payment`.
    db.execute(text(
        "INSERT INTO gigs (id, venue_id, artist_id, date, start_time, "
        "end_time, pay, status, is_multi_slot, title) VALUES "
        "(14, 11, 11, '2099-09-05', '20:00', '23:00', 250.0, 'booked', 0, "
        "'Reinstate')"))
    db.execute(text(
        "INSERT INTO entity_payment_settings (entity_type, entity_id, "
        "stripe_customer_id, stripe_payment_method_id) VALUES "
        "('venue', 11, 'cus_fake', 'pm_fake')"))
    db.execute(text(
        "INSERT INTO transactions (id, gig_id, artist_id, amount_cents, "
        "venue_charge_cents, artist_payout_cents, commission_cents, status, "
        "transaction_type, notes) VALUES "
        "(903, 14, 11, 25000, 25000, 25000, 0, 'payment_cancelled', "
        "'single', 'y')"))
    db.commit()
    return db


def _venue_rows(db):
    """Every venue-side row, by user."""
    return {r["user_id"]: r["message"] for r in db.execute(text(
        "SELECT user_id, message FROM notifications "
        "WHERE entity_type = 'venue' ORDER BY user_id")).mappings().all()}


# ── the four routes, run as the manager ──────────────────────────────────

def _run(name, db):
    if name == "cancel_slot_payment":
        sc.cancel_slot_payment({"slot_id": 111, "reason": "double booked"},
                               user=MANAGER, db=db)
    elif name == "reinstate_slot_payment":
        sc.cancel_slot_payment({"slot_id": 111, "reason": "double booked"},
                               user=OWNER, db=db)
        db.execute(text("DELETE FROM notifications"))
        db.commit()
        sc.reinstate_slot_payment({"slot_id": 111}, user=MANAGER, db=db)
    elif name == "cancel_gig_payment":
        sc.cancel_gig_payment({"gig_id": 12, "reason": "venue closed"},
                              user=MANAGER, db=db)
    elif name == "cancel_gig_payment_legacy":
        sc.cancel_gig_payment({"gig_id": 13, "reason": "venue closed"},
                              user=MANAGER, db=db)
    elif name == "reinstate_gig_payment":
        sc.reinstate_gig_payment({"transaction_id": 903}, user=MANAGER, db=db)
    else:                                       # pragma: no cover
        raise AssertionError(name)


ROUTES = ["cancel_slot_payment", "reinstate_slot_payment",
          "cancel_gig_payment", "cancel_gig_payment_legacy",
          "reinstate_gig_payment"]


@pytest.mark.parametrize("route", ROUTES)
def test_the_receipt_goes_to_whoever_pressed_the_button(route,
                                                        venue_with_a_manager):
    db = venue_with_a_manager
    _run(route, db)
    rows = _venue_rows(db)
    assert set(rows) == {12, 13}, (
        "%s told %s; the venue is two people" % (route, sorted(rows)))
    assert rows[13].startswith("You "), (
        "%s: the manager pressed the button and was handed the bystanders' "
        "row: %r" % (route, rows[13]))


@pytest.mark.parametrize("route", ROUTES)
def test_the_owner_is_not_told_they_did_it(route, venue_with_a_manager):
    """The louder half of the bug. A third-person row read by the actor is
    merely flat; a second-person row read by someone who did nothing is a
    false statement about them -- and on a money change, the kind that
    gets answered with a phone call."""
    db = venue_with_a_manager
    _run(route, db)
    rows = _venue_rows(db)
    assert not rows[12].startswith("You "), (
        "%s tells the owner they did something the manager did: %r"
        % (route, rows[12]))


@pytest.mark.parametrize("route", ROUTES)
def test_nobody_on_the_venue_is_told_twice(route, venue_with_a_manager):
    """`exclude_user_id` and the receipt have to name the SAME person, or
    the actor gets both rows and somebody gets none."""
    db = venue_with_a_manager
    _run(route, db)
    dupes = db.execute(text(
        "SELECT user_id, COUNT(*) c FROM notifications "
        "WHERE entity_type = 'venue' GROUP BY user_id HAVING c > 1"
    )).mappings().all()
    assert not dupes, [dict(r) for r in dupes]


@pytest.mark.parametrize("route", ROUTES)
def test_every_venue_row_is_stamped_as_the_venues(route,
                                                  venue_with_a_manager):
    """The receipt moved from a hand-rolled INSERT that named the side as
    a SQL literal to `create_notification`, which takes it as an
    argument -- the door where omitting it is silent."""
    db = venue_with_a_manager
    _run(route, db)
    rows = db.execute(text(
        "SELECT notification_type, entity_type, entity_id FROM notifications "
        "WHERE user_id IN (12, 13)")).mappings().all()
    assert rows, route
    for r in rows:
        assert r["entity_type"] == "venue" and r["entity_id"] == 11, dict(r)


def test_the_act_still_hears_about_it(venue_with_a_manager):
    """Guard on the other half, fixed hours earlier: the manager's action
    is still described to the whole act, and that row is NOT a receipt --
    nobody on the act pressed anything."""
    db = venue_with_a_manager
    _run("cancel_slot_payment", db)
    act = {r["user_id"]: r["message"] for r in db.execute(text(
        "SELECT user_id, message FROM notifications "
        "WHERE entity_type = 'artist'")).mappings().all()}
    assert set(act) == {11, 14}, sorted(act)
    for uid, msg in act.items():
        assert not msg.startswith("You "), (uid, msg)


# ── the rule, for the sixth money route ──────────────────────────────────

def _code_only(path):
    """Source with docstrings and `#` comments blanked.

    This file's subject is quoted in the prose of the file it scans --
    the comment at every one of the five sites names
    `venues.user_id` as the thing NOT to use -- so a scan that counts
    prose as code reports the fix as the bug. CLAUDE.md records that trap
    biting twice; `ast` for the docstrings is the only version that
    holds.
    """
    import ast
    src = io.open(path, encoding="utf-8").read()
    lines = src.splitlines()
    for node in ast.walk(ast.parse(src)):
        if (isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)):
            for ln in range(node.lineno - 1, node.end_lineno):
                lines[ln] = ""
    return "\n".join(l.split("#")[0] if l.count('"') % 2 == 0 else l
                     for l in lines)


def test_no_notification_in_the_money_routes_is_addressed_to_the_owner():
    """The rule in one line: `venues.user_id` is not an audience.

    One reader of that alias survives on purpose and is not a
    notification -- `transactions.from_user_id`, the account that owes
    the money, which is a fact about the charge and not about who is
    reading a page.
    """
    code = _code_only(SRC)
    # Every READ of the alias, as opposed to the `... as venue_user_id`
    # that declares it in a SELECT list. A declaration is harmless; what
    # was wrong was what the reads were used FOR.
    reads = [m for m in re.finditer(r"""\[["']venue_user_id["']\]"""
                                    r"""|\.get\(["']venue_user_id["']\)""",
                                    code)]
    assert reads, (
        "nothing reads the alias at all -- re-check this test, it is now "
        "passing against nothing")
    for m in reads:
        line = code[code.rfind("\n", 0, m.start()) + 1:
                    code.find("\n", m.start())]
        assert "from_uid" in line, (
            "a money route reads the venue OWNER somewhere other than "
            "`transactions.from_user_id`; if that is a notification "
            "recipient, it is the 2026-11-30 bug restored: " + line.strip())


def test_each_receipt_and_its_fan_out_name_the_same_person():
    """Paired, because naming the actor in only one of the two places is
    worse than naming the owner in both: the actor would then get the
    receipt AND the bystanders' row, and the owner nothing."""
    code = _code_only(SRC)
    receipts = re.findall(r"_nsvc_sc\.create_notification\(\s*\n\s*db, ([^,]+),",
                          code)
    assert len(receipts) == 5, (
        "expected the five money receipts; found %d" % len(receipts))
    assert set(receipts) == {"user.id"}, receipts
    excludes = re.findall(r"exclude_user_id=([^)\n]+)\)", code)
    assert len(excludes) == 5, (
        "expected five venue fan-outs; found %d" % len(excludes))
    assert set(excludes) == {"user.id"}, excludes


def test_the_artist_side_never_excludes_anybody():
    """`notify_artist_team` takes the same keyword, and passing `user.id`
    to it would drop the act's row for a human who owns both sides -- the
    suppression bug, arriving by the back door."""
    code = _code_only(SRC)
    for m in re.finditer(r"notify_artist_team\(", code):
        d, i = 0, code.index("(", m.start())
        for j in range(i, len(code)):
            if code[j] == "(":
                d += 1
            elif code[j] == ")":
                d -= 1
                if d == 0:
                    break
        call = code[m.start():j + 1]
        assert "exclude_user_id" not in call, (
            "an artist fan-out excludes somebody: " + call[:160])
