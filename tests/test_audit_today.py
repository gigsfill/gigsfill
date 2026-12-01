"""The 2026-11-18 audit: every feature added over these two days, driven end
to end through its real endpoints, in the orders a user actually hits them.

The owner: *"do a deep dive into all of the features we've added today, make
sure they are 100% complete, no mistakes, check every possible iteration of
each."*

The existing files test each feature in isolation. This one goes after what
isolation cannot see: features used TOGETHER, in sequence, against the same
rows -- a payout account shared and then removed and then shared again, a
split laid out before tips and re-read after, a status set on a gig whose
billing mode then changes. Those are where an invariant held by two different
functions comes apart.
"""
import datetime as dt
import pathlib

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.routes import band_splits as bs
from backend.routes import entity_users as eu
from backend.routes import stripe_connect as sc
from backend.services import money_in_flight as mif
from tests.conftest import create_real_table

ROOT = pathlib.Path(__file__).resolve().parent.parent

OWNER = type("U", (), {"id": 960, "is_admin": "false", "email": "o@x.test"})()
MATE = type("U", (), {"id": 961, "is_admin": "false", "email": "m@x.test"})()
STRANGER = type("U", (), {"id": 962, "is_admin": "false", "email": "s@x.test"})()

A1, A2 = 601, 602          # two acts, one owner
VEN = 603
GIG_SP, GIG_FS = 604, 605  # a Venue Pays night, a full-service night


@pytest.fixture
def world(db):
    create_real_table(db, "artist_band_members", "gig_band_splits",
                      "artist_gig_payment_status", constraints=True)
    for uid, first in ((960, "Olive"), (961, "Mack"), (962, "Stran")):
        db.execute(text("INSERT OR IGNORE INTO users (id, first_name, "
                        "last_name, email, password_hash, is_admin) VALUES "
                        "(:u, :f, 'Q', :e, 'x', 'false')"),
                   {"u": uid, "f": first, "e": f"{first.lower()}@x.test"})
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                    "VALUES (:a, 960, 'First Act')"), {"a": A1})
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                    "VALUES (:a, 960, 'Second Act')"), {"a": A2})
    # A bandmate on BOTH acts: a co-manager for the payout-gate tests, and a
    # valid transfer target for the hand-over ones.
    for _a in (A1, A2):
        db.execute(text("""INSERT OR IGNORE INTO entity_users
                (entity_type, entity_id, user_id, role, added_by_user_id)
                VALUES ('artist', :a, 961, 'member', 960)"""), {"a": _a})
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name) "
                    "VALUES (:v, 962, 'The Hall')"), {"v": VEN})
    for gid, when in ((GIG_SP, "2026-11-10"), (GIG_FS, "2026-11-11")):
        db.execute(text("""INSERT OR IGNORE INTO gigs
                (id, venue_id, date, status, pay, artist_id)
                VALUES (:g, :v, :d, 'booked', 200, :a)"""),
                   {"g": gid, "v": VEN, "d": when, "a": A1})
    # The Venue Pays arrangement, as production records it.
    db.execute(text("""INSERT INTO venue_payment_overrides
            (venue_id, payments_suspended, billing_mode)
            VALUES (:v, 1, 'self_pay')"""), {"v": VEN})
    from backend.services.billing_mode import record_change, SELF_PAY
    record_change(db, VEN, SELF_PAY, source="test", when=dt.datetime(2026, 1, 1))
    db.execute(text("""INSERT INTO transactions
            (gig_id, artist_id, from_user_id, to_user_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             payment_method_type, transaction_type, status)
            VALUES (:g, :a, 962, 960, 20000, 1000, 20000, 1000,
                    'self_pay', 'self_pay_fee', 'fee_accrued')"""),
        {"g": GIG_SP, "a": A1})
    db.commit()
    return db


def _acct(db, aid):
    return db.execute(text(
        """SELECT stripe_connect_account_id FROM entity_payment_settings
            WHERE entity_type='artist' AND entity_id=:a"""), {"a": aid}).scalar()


def _give_account(db, aid, acct):
    db.execute(text("""INSERT INTO entity_payment_settings
            (entity_type, entity_id, stripe_connect_account_id,
             stripe_connect_onboarding_complete)
            VALUES ('artist', :a, :c, 1)"""), {"a": aid, "c": acct})
    db.commit()


# ── the payout account, used the way a person uses it ─────────────────────

def test_share_then_remove_then_share_again(world):
    """The full life of a shared account. Each step is tested on its own
    elsewhere; what this catches is the state the previous step leaves."""
    _give_account(world, A1, "acct_one")

    # Share it with the second act.
    bs_out = sc.reuse_payout_account(artist_id=A2,
                                     data={"source_artist_id": A1},
                                     user=OWNER, db=world)
    assert bs_out["ok"] and _acct(world, A2) == "acct_one"

    # Remove it from the second act -- allowed, because the account survives
    # on the first, and nothing is in flight.
    out = sc.unlink_payout_account(artist_id=A2, user=OWNER, db=world)
    assert out["was_shared"] is True
    assert _acct(world, A2) is None
    assert _acct(world, A1) == "acct_one", "the first act keeps it"
    assert world.execute(text(
        """SELECT previous_stripe_connect_account_id
             FROM entity_payment_settings
            WHERE entity_type='artist' AND entity_id=:a"""),
        {"a": A2}).scalar() == "acct_one"

    # And share it again: the offer is back, and linking works on the row
    # that already exists (the UPDATE branch, with a previous_ value in it).
    again = sc.reusable_payout_accounts(artist_id=A2, user=OWNER, db=world)
    assert again["can_reuse"] is True
    assert [o["artist_name"] for o in again["options"]] == ["First Act"]
    sc.reuse_payout_account(artist_id=A2, data={"source_artist_id": A1},
                            user=OWNER, db=world)
    assert _acct(world, A2) == "acct_one"
    assert world.execute(text(
        """SELECT COUNT(*) FROM entity_payment_settings
            WHERE entity_type='artist' AND entity_id=:a"""),
        {"a": A2}).scalar() == 1, "still one row"


def test_removing_the_last_copy_then_booking_is_blocked_by_the_flag(world):
    """The point of the whole feature: `stripe_connect_onboarding_complete`
    is what the booking gate reads, and removal has to take it down."""
    _give_account(world, A1, "acct_only")
    sc.unlink_payout_account(artist_id=A1, user=OWNER, db=world)
    assert world.execute(text(
        """SELECT COALESCE(stripe_connect_onboarding_complete, 0)
             FROM entity_payment_settings
            WHERE entity_type='artist' AND entity_id=:a"""),
        {"a": A1}).scalar() == 0


def test_a_switch_and_a_transfer_clear_cannot_both_lose_the_account(world):
    """Two different code paths null the same column. Both must record what
    they moved off, or an account is lost."""
    _give_account(world, A1, "acct_one")
    _give_account(world, A2, "acct_two")
    sc.reuse_payout_account(artist_id=A2,
                            data={"source_artist_id": A1, "switch": True},
                            user=OWNER, db=world)
    assert world.execute(text(
        """SELECT previous_stripe_connect_account_id
             FROM entity_payment_settings
            WHERE entity_type='artist' AND entity_id=:a"""),
        {"a": A2}).scalar() == "acct_two"

    # Now hand the act over and clear it: the previous_ value must move to
    # what was actually in use, not keep the older one.
    eu._transfer_owner_self('artist', A2, {"new_owner_user_id": 961,
                                           "clear_payment_settings": True},
                            OWNER, world)
    assert _acct(world, A2) is None
    assert world.execute(text(
        """SELECT previous_stripe_connect_account_id
             FROM entity_payment_settings
            WHERE entity_type='artist' AND entity_id=:a"""),
        {"a": A2}).scalar() == "acct_one", (
        "the account it was ON when it was cleared")


def test_a_comanager_is_stopped_at_every_money_door(world):
    """One rule, five doors. A gap in any one of them is the whole gate."""
    _give_account(world, A1, "acct_one")
    for call in (
        lambda: sc.reuse_payout_account(artist_id=A1,
                                        data={"source_artist_id": A2},
                                        user=MATE, db=world),
        lambda: sc.unlink_payout_account(artist_id=A1, user=MATE, db=world),
        lambda: sc.create_artist_connect_account(artist_id=A1, user=MATE,
                                                 db=world),
        lambda: sc.create_artist_dashboard_link(artist_id=A1, user=MATE,
                                                db=world),
    ):
        with pytest.raises(HTTPException) as e:
            call()
        assert e.value.status_code == 403, call
    # ...and the read that tells the page so.
    assert sc.reusable_payout_accounts(
        artist_id=A1, user=MATE, db=world)["can_manage"] is False


def test_a_stranger_reaches_none_of_it(world):
    for call in (
        lambda: sc.reusable_payout_accounts(artist_id=A1, user=STRANGER, db=world),
        lambda: sc.get_artist_connect_status(artist_id=A1, user=STRANGER, db=world),
        lambda: bs.get_payment_statuses(artist_id=A1, user=STRANGER, db=world),
        lambda: bs.list_band_members(artist_id=A1, user=STRANGER, db=world),
        lambda: bs.get_splits(artist_id=A1, gig_id=GIG_SP, user=STRANGER, db=world),
        lambda: bs.start_splits(artist_id=A1, gig_id=GIG_SP, user=STRANGER, db=world),
    ):
        with pytest.raises(HTTPException) as e:
            call()
        assert e.value.status_code == 403, call


# ── the band ledger, in sequence ──────────────────────────────────────────

def test_tips_arrive_after_the_split_was_already_laid_out(world):
    """The order a real night happens in: split the fee at soundcheck, count
    the jar at the end. The shares must revalue, not be left behind."""
    out = bs.start_splits(artist_id=A1, gig_id=GIG_SP, user=OWNER, db=world)
    n = len(out["rows"])
    assert n >= 1
    assert out["total_cents"] == 20000

    rows = bs.get_splits(artist_id=A1, gig_id=GIG_SP, user=OWNER,
                         db=world)["rows"]
    for r in rows:
        r["amount_cents"] = None          # derive from the percentages
    after = bs.save_splits(artist_id=A1, gig_id=GIG_SP,
                           data={"rows": rows, "tips_cents": 3000},
                           user=OWNER, db=world)
    assert after["divide_cents"] == 23000
    assert after["total_cents"] == 23000, (
        "the lines cover the fee AND the jar, to the cent")


def test_a_paid_out_gig_stays_paid_out_when_tips_change(world):
    """`splits_states` reads `paid` per line, and tips do not touch it -- a
    manager adding a late tip total must not un-pay anybody."""
    bs.start_splits(artist_id=A1, gig_id=GIG_SP, user=OWNER, db=world)
    rows = bs.get_splits(artist_id=A1, gig_id=GIG_SP, user=OWNER,
                         db=world)["rows"]
    for r in rows:
        r["paid"] = 1
    bs.save_splits(artist_id=A1, gig_id=GIG_SP, data={"rows": rows},
                   user=OWNER, db=world)
    assert bs.splits_states(world, A1) == {GIG_SP: "paid"}
    bs.save_splits(artist_id=A1, gig_id=GIG_SP,
                   data={"rows": bs.get_splits(artist_id=A1, gig_id=GIG_SP,
                                               user=OWNER, db=world)["rows"],
                         "tips_cents": 500},
                   user=OWNER, db=world)
    assert bs.splits_states(world, A1) == {GIG_SP: "paid"}


def test_the_status_follows_the_arrangement_not_the_other_way(world):
    """A gig's billing mode can change until it ends. A status recorded while
    the venue was self-pay must not become editable-or-not retroactively in a
    way that contradicts the money: the refusal is computed per call.

    What a switch to full service does to a night already booked self-pay is
    `billing_mode.reconcile_ended_self_pay_gigs`: it DELETEs the
    `self_pay_fee` row and rebuilds the booking as a real venue charge, so
    GigsFill does not "quietly not pay their artist" (its own words). That
    rebuilt row is what makes the status non-editable, and it is staged here
    directly, in the sweep's own two statements -- the sweep itself needs
    slot times these fixture gigs do not carry.

    Deleting the arrangement rows ALONE, which is how this test staged it
    until 2026-12-01, leaves the `self_pay_fee` row behind. That is not a
    full-service night: it is a night the venue really did pay for in cash
    with its arrangement since forgotten, and refusing the status there was
    the bug -- a 409 on the one control the Payments tab had just drawn.
    """
    bs.set_payment_status(artist_id=A1, gig_id=GIG_SP,
                          data={"status": "paid"}, user=OWNER, db=world)
    assert bs.get_payment_statuses(
        artist_id=A1, user=OWNER, db=world)["statuses"] == {str(GIG_SP): "paid"}

    # The venue moves to full service. The stored note stays -- it is a
    # record of what the act was told at the time -- but no NEW status may be
    # written, because GigsFill is the payer now.
    world.execute(text("DELETE FROM venue_payment_overrides WHERE venue_id=:v"),
                  {"v": VEN})
    world.execute(text("DELETE FROM venue_billing_mode_history WHERE venue_id=:v"),
                  {"v": VEN})
    world.execute(text("DELETE FROM transactions WHERE gig_id = :g "
                       "AND transaction_type = 'self_pay_fee'"), {"g": GIG_SP})
    world.execute(text("""INSERT INTO transactions
            (gig_id, artist_id, from_user_id, to_user_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             transaction_type, status)
            VALUES (:g, :a, 962, 960, 20000, 21000, 19000, 2000,
                    'artist_payout', 'scheduled')"""),
                  {"g": GIG_SP, "a": A1})
    world.commit()
    with pytest.raises(HTTPException) as e:
        bs.set_payment_status(artist_id=A1, gig_id=GIG_SP,
                              data={"status": "pending"}, user=OWNER, db=world)
    assert e.value.status_code == 409
    assert bs.get_payment_statuses(
        artist_id=A1, user=OWNER, db=world)["statuses"] == {str(GIG_SP): "paid"}


def test_splits_on_two_gigs_do_not_bleed_into_each_other(world):
    world.execute(text("""INSERT INTO transactions
            (gig_id, artist_id, from_user_id, to_user_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             transaction_type, status)
            VALUES (:g, :a, 962, 960, 40000, 40000, 40000, 0,
                    'artist_payout', 'paid')"""), {"g": GIG_FS, "a": A1})
    world.commit()
    bs.start_splits(artist_id=A1, gig_id=GIG_SP, user=OWNER, db=world)
    bs.start_splits(artist_id=A1, gig_id=GIG_FS, user=OWNER, db=world)
    a = bs.get_splits(artist_id=A1, gig_id=GIG_SP, user=OWNER, db=world)
    b = bs.get_splits(artist_id=A1, gig_id=GIG_FS, user=OWNER, db=world)
    assert a["gig_pay_cents"] == 20000 and b["gig_pay_cents"] == 40000
    assert a["total_cents"] == 20000 and b["total_cents"] == 40000
    # Tips on one night are not tips on the other.
    bs.save_splits(artist_id=A1, gig_id=GIG_SP,
                   data={"rows": a["rows"], "tips_cents": 1000},
                   user=OWNER, db=world)
    assert bs.get_splits(artist_id=A1, gig_id=GIG_FS, user=OWNER,
                         db=world)["tips_cents"] == 0


def test_the_roster_is_per_act(world):
    """Two acts with the same owner must not share one list: a sideman added
    to the duo is not in the band."""
    bs.save_splits(artist_id=A1, gig_id=GIG_SP,
                   data={"rows": [{"member_id": None, "name": "Horn Player",
                                   "percent": 100}]},
                   user=OWNER, db=world)
    a1 = [m["name"] for m in bs.list_band_members(artist_id=A1, user=OWNER,
                                                  db=world)["members"]]
    a2 = [m["name"] for m in bs.list_band_members(artist_id=A2, user=OWNER,
                                                  db=world)["members"]]
    assert "Horn Player" in a1
    assert "Horn Player" not in a2


def test_a_members_handle_is_shared_across_that_acts_gigs(world):
    """Typed once. The whole point of the roster, across two different
    nights."""
    world.execute(text("""INSERT INTO transactions
            (gig_id, artist_id, from_user_id, to_user_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             transaction_type, status)
            VALUES (:g, :a, 962, 960, 40000, 40000, 40000, 0,
                    'artist_payout', 'paid')"""), {"g": GIG_FS, "a": A1})
    world.commit()
    bs.start_splits(artist_id=A1, gig_id=GIG_SP, user=OWNER, db=world)
    rows = bs.get_splits(artist_id=A1, gig_id=GIG_SP, user=OWNER,
                         db=world)["rows"]
    rows[0]["payment_handle"] = "@typed-once"
    bs.save_splits(artist_id=A1, gig_id=GIG_SP, data={"rows": rows},
                   user=OWNER, db=world)
    later = bs.start_splits(artist_id=A1, gig_id=GIG_FS, user=OWNER, db=world)
    mine = [r for r in later["rows"] if r["member_id"] == rows[0]["member_id"]]
    assert mine and mine[0]["payment_handle"] == "@typed-once"


# ── money in flight, from both sides ──────────────────────────────────────

def test_one_owed_payout_blocks_every_pointer_move(world):
    """Three doors, one guard. If any of them forgets to ask, an owed payout
    goes to the wrong bank."""
    _give_account(world, A1, "acct_one")
    _give_account(world, A2, "acct_two")
    world.execute(text("""INSERT INTO transactions
            (gig_id, artist_id, from_user_id, to_user_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             transaction_type, status)
            VALUES (:g, :a, 962, 960, 20000, 20000, 19000, 1000,
                    'artist_payout', 'scheduled')"""), {"g": GIG_FS, "a": A2})
    world.commit()
    assert mif.unsent_artist_payouts(world, A2) >= 1

    with pytest.raises(HTTPException) as e:
        sc.reuse_payout_account(artist_id=A2,
                                data={"source_artist_id": A1, "switch": True},
                                user=OWNER, db=world)
    assert e.value.status_code == 409
    with pytest.raises(HTTPException) as e:
        sc.unlink_payout_account(artist_id=A2, user=OWNER, db=world)
    assert e.value.status_code == 409
    with pytest.raises(HTTPException) as e:
        eu._transfer_owner_self('artist', A2,
                                {"new_owner_user_id": 961,
                                 "clear_payment_settings": True},
                                OWNER, world)
    assert e.value.status_code == 409
    assert _acct(world, A2) == "acct_two", "nothing moved anywhere"


def test_the_guards_all_fail_closed_together(world):
    class _Broken:
        def execute(self, *a, **k):
            raise RuntimeError("database gone")
    assert mif.unsent_artist_payouts(_Broken(), A1) >= 1
    assert mif.uncharged_venue_charges(_Broken(), VEN) >= 1
    assert mif.full_service_bookings_ahead(_Broken(), A1) >= 1
    assert bs.gigsfill_is_paying(_Broken(), GIG_SP) is True


# ── deleting a gig that has a ledger on it ────────────────────────────────

def test_a_gig_with_splits_can_still_be_deleted(world):
    """2026-11-18 audit. `delete_gig_completely` says in its own comment:
    "Core deletes -- ALL tables with FK to gigs must be cleared first". Both
    tables added for the band ledger carry `FOREIGN KEY (gig_id) REFERENCES
    gigs(id)`, and `PRAGMA foreign_keys=ON` is set on every connection, so a
    gig with a split on it could not be deleted at all -- the venue's Cancel
    Gig would fail on a constraint."""
    world.execute(text("PRAGMA foreign_keys=ON"))
    bs.start_splits(artist_id=A1, gig_id=GIG_SP, user=OWNER, db=world)
    bs.set_payment_status(artist_id=A1, gig_id=GIG_SP,
                          data={"status": "paid"}, user=OWNER, db=world)
    assert bs.splits_states(world, A1), "there is a ledger to orphan"

    from backend.services.gig_cleanup import delete_gig_completely
    delete_gig_completely(world, GIG_SP)

    assert world.execute(text("SELECT COUNT(*) FROM gigs WHERE id = :g"),
                         {"g": GIG_SP}).scalar() == 0, "the gig is gone"
    # And its ledger went with it rather than being left pointing at nothing.
    assert world.execute(text(
        "SELECT COUNT(*) FROM gig_band_splits WHERE gig_id = :g"),
        {"g": GIG_SP}).scalar() == 0
    assert world.execute(text(
        "SELECT COUNT(*) FROM artist_gig_payment_status WHERE gig_id = :g"),
        {"g": GIG_SP}).scalar() == 0
    # The roster is NOT a per-gig thing and must survive -- asserted on the
    # TABLE, not through `list_band_members`, which re-seeds an empty roster
    # from `entity_users` and would therefore report success after the rows
    # were deleted. (Found by mutation: deleting the roster escaped.)
    assert world.execute(text(
        "SELECT COUNT(*) FROM artist_band_members WHERE artist_id = :a"),
        {"a": A1}).scalar() > 0, "the act's roster outlives its gigs"
