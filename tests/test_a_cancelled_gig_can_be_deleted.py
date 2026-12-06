"""A gig the venue cancelled can still be deleted outright.

2026-12-02, the owner, pressing Delete Gig on The Aztec Shawnee
Theater's cancelled Dec 1 night (gig 776):

    "Failed to cancel gig: Delete failed: (sqlite3.IntegrityError)
    FOREIGN KEY constraint failed [SQL: DELETE FROM gigs WHERE id = ?]
    [parameters: (776,)]"

`delete_gig_completely` had no `transactions` cleanup of any kind, and
`transactions.gig_id` carries a FOREIGN KEY to gigs AND is NOT NULL, with
`PRAGMA foreign_keys` ON for every connection. So any surviving row made
`DELETE FROM gigs` fail outright.

The row was there on purpose. `cleanup_gig_records` KEEPS
`status='free_trial'` transactions (the 2026-08-21 audit policy) and
stamps "Gig cancelled" into their notes instead of removing them -- right
for a CANCEL, where the gig survives and the note still points at
something, and fatal for a hard delete afterwards. So the venue could
cancel a night and then never be rid of it, and it only ever showed on a
free-trial booked gig: every demo, and no charged one.

Detaching was tried first and is impossible: `gig_id` is NOT NULL, so the
`UPDATE ... SET gig_id = NULL` that `venue_reviews` gets in the same
function throws. Keeping the row means keeping the gig, so the choice is
delete the row or refuse the delete. A free-trial row is the safe one to
lose -- `amount_cents` 0, no payment intent, no transfer -- and a real
charge never reaches the new code at all: `cleanup_gig_records` runs
first and has always deleted every non-free-trial row, while
`assert_no_charged_transactions` 409s on the way in to both callers.
`test_money_is_refused_a_step_earlier` pins that, and records the
overclaim this file's own first draft made about it.

WHAT MAKES THIS TEST ABLE TO FAIL: `PRAGMA foreign_keys=ON`. The
constraint IS the bug, so a suite with foreign keys off would pass
against the broken code and prove nothing. `tests/conftest.py` sets it
(line 56); `test_the_constraint_is_actually_enforced` asserts it rather
than trusting it, because a vacuous pass here looks exactly like a fix.
"""

import pytest
from sqlalchemy import text

from backend.services.gig_cleanup import delete_gig_completely


@pytest.fixture
def cancelled_gig(db):
    """A cancelled multi-slot gig carrying the row that blocked the delete.

    Deliberately built the way the real one arrived: the gig is already
    `status='cancelled'` and the free-trial transaction's notes already
    say "Gig cancelled", because that is what `cleanup_gig_records` left
    behind when the venue chose "show as Cancelled instead of removing".
    """
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (700, 'Del', 'Owner', 'delowner@t.test', 'h'),
               (701, 'Del', 'Artist', 'delartist@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state)
        VALUES (700, 700, 'The Delete Room', 'Shawnee', 'OK')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, artist_type)
        VALUES (710, 701, 'A Deletable Act', 'Live Band')"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, is_draft)
        VALUES (700, 700, '2026-12-01', '19:00', '22:00', NULL,
                'cancelled', 1, 0)"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               status, artist_type)
        VALUES (760, 700, 1, '19:00', '22:00', 'cancelled', 'Live Band'),
               (761, 700, 2, '19:00', '22:00', 'cancelled', 'Live Band')"""))
    # THE BLOCKER, exactly as the cancel path leaves it.
    db.execute(text("""
        INSERT INTO transactions (id, gig_id, from_user_id, to_user_id,
                                  artist_id, amount_cents,
                                  venue_charge_cents, artist_payout_cents,
                                  commission_cents, status,
                                  transaction_type, notes)
        VALUES (700, 700, 700, 701, 710, 0,
                0, 0,
                0, 'free_trial',
                'free_trial',
                'Free-trial booking | Booking cancelled | Gig cancelled')"""))
    # A second blocker, and one the first FK probe missed because gig 776
    # happened not to have one: `payment_cancellations` carries NO ACTION
    # foreign keys to `transactions` AND to `gigs`, so a row here stops
    # `DELETE FROM gigs` on its own account.
    #
    # NOT wrapped in a bare `except: pass`. The first draft was, and the
    # INSERT was failing on a NOT NULL column (`cancellation_reason`) --
    # so the row was never there, the fixture reported success, and two
    # mutants that delete the payment_cancellations cleanup SURVIVED
    # against a setup that had nothing to clean. A fixture that swallows
    # its own failure is indistinguishable from a passing test.
    from tests.conftest import create_real_table
    create_real_table(db, "payment_cancellations")
    db.execute(text("""
        INSERT INTO payment_cancellations
               (gig_id, transaction_id, cancelled_by_user_id,
                cancellation_reason)
        VALUES (700, 700, 700, 'venue cancelled the night')"""))
    db.commit()
    assert db.execute(text("SELECT COUNT(*) FROM payment_cancellations "
                           "WHERE gig_id = 700")).scalar() == 1, (
        "the payment_cancellations blocker was not set up, so any "
        "assertion about clearing it is vacuous")
    return {"gig": 700, "venue": 700, "artist": 710, "txn": 700}


def test_the_constraint_is_actually_enforced(db, cancelled_gig):
    """Without this the whole file is vacuous.

    The bug IS the foreign key. With `PRAGMA foreign_keys=OFF` the
    original code deletes the gig happily and leaves a dangling row, so
    every assertion below would pass against it.
    """
    assert db.execute(text("PRAGMA foreign_keys")).scalar() == 1, (
        "foreign keys are not enforced in this session, so this file "
        "cannot reproduce the reported failure")
    with pytest.raises(Exception) as e:
        db.execute(text("DELETE FROM gigs WHERE id = :g"),
                   {"g": cancelled_gig["gig"]})
        db.commit()
    db.rollback()
    assert "FOREIGN KEY" in str(e.value).upper(), str(e.value)


def test_a_cancelled_gig_deletes(db, cancelled_gig):
    """The owner's report, as an assertion."""
    delete_gig_completely(db, cancelled_gig["gig"])
    db.commit()
    assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE id = :g"),
                      {"g": cancelled_gig["gig"]}).scalar() == 0, (
        "the gig survived its own delete")


def test_it_takes_its_children_with_it(db, cancelled_gig):
    """A delete that leaves orphans is the other failure in this area --
    `entity_delete` shipped one on 2026-11-30."""
    delete_gig_completely(db, cancelled_gig["gig"])
    db.commit()
    gid = cancelled_gig["gig"]
    left = {}
    for tbl in ("gig_slots", "transactions", "notifications",
                "gig_band_splits", "gig_waitlist"):
        try:
            n = db.execute(text("SELECT COUNT(*) FROM %s WHERE gig_id = :g"
                                % tbl), {"g": gid}).scalar()
        except Exception:
            continue
        if n:
            left[tbl] = n
    assert not left, "rows left pointing at a deleted gig: %s" % left


def test_money_is_refused_a_step_earlier(db, cancelled_gig):
    """What actually protects a payment record, which is NOT this fix.

    The first draft of this test asserted that `delete_gig_completely`
    logs loudly when it is about to remove a CHARGED transaction. It
    never does, and could not: `delete_gig_completely` calls
    `cleanup_gig_records` at the top, and that already runs `DELETE FROM
    transactions WHERE gig_id = :gid AND status != 'free_trial'`, so a
    charged row is gone before the new block ever selects. The test
    failed against correct code and the CODE COMMENT was corrected with
    it -- it had claimed to be a last line of defense it is not.

    The real guard is `assert_no_charged_transactions`, which both
    callers run on the way in and which 409s instead of letting the
    delete start. That is the assertion worth having here, because the
    fix above made a delete that used to be impossible possible, and the
    thing that must NOT have become possible with it is deleting a night
    somebody paid for.
    """
    from fastapi import HTTPException
    from backend.services.gig_cleanup import assert_no_charged_transactions

    db.execute(text("UPDATE transactions SET status = 'charged', "
                    "amount_cents = 25000, venue_charge_cents = 25000 "
                    "WHERE id = :t"), {"t": cancelled_gig["txn"]})
    db.commit()
    with pytest.raises(HTTPException) as e:
        assert_no_charged_transactions(db, cancelled_gig["gig"])
    assert e.value.status_code == 409, e.value.status_code
    assert "CHARGED_TRANSACTION_EXISTS" in str(e.value.detail), e.value.detail
    # And the gig is still there, because the guard ran before anything.
    assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE id = :g"),
                      {"g": cancelled_gig["gig"]}).scalar() == 1


def test_the_cancel_path_still_keeps_the_audit_row(db, cancelled_gig):
    """The 2026-08-21 policy is not what changed.

    `cleanup_gig_records` must still PRESERVE a free-trial row -- the fix
    is scoped to the hard delete. A sweep that "tidied" this into a
    delete as well would quietly drop the comped-night audit trail for
    every cancellation, which nothing on screen would show.

    REPOINTED 2026-12-06. This asserted `status == 'free_trial'`, which
    was how it checked the row had survived -- and that exact status was
    a bug: `idx_transactions_gig_artist` excludes only `cancelled` and
    `payment_cancelled`, so a preserved row went on holding the
    `(gig, artist)` slot and the next booking of the same act on the same
    night could not write its own audit row at all. Kept pinning it and
    this test would be pinning the bug, the mistake `test_review_gate.py`
    made with `date('now')`.

    So it asserts the DECISION (the row is not deleted) and the FIX (it
    is retired out of the index), which is strictly more than before.
    `transaction_type` is checked too, because that is what
    `recorded_payer` reads to answer who paid for the night.
    """
    from backend.services.gig_cleanup import cleanup_gig_records
    # BOTH BRANCHES. `cleanup_gig_records` preserves the free-trial row
    # in an artist-scoped branch and again in a gig-scoped one, twenty
    # lines apart, and this test only drove the first -- so a mutant that
    # dropped the preservation from the GIG-scoped branch survived it.
    # Same correction `test_modal_backdrop.py` made on 11-25: per call
    # site, not per function.
    for scope in ("artist", "gig"):
        db.execute(text("UPDATE transactions SET status = 'free_trial' "
                        "WHERE id = :t"), {"t": cancelled_gig["txn"]})
        db.commit()
        if scope == "artist":
            cleanup_gig_records(db, cancelled_gig["gig"],
                                cancelled_gig["artist"])
        else:
            cleanup_gig_records(db, cancelled_gig["gig"])
        db.commit()
        kept = db.execute(
            text("SELECT status, transaction_type, notes FROM transactions "
                 "WHERE id = :t"),
            {"t": cancelled_gig["txn"]}).mappings().first()
        assert kept is not None, (
            "the %s-scoped cancel branch no longer preserves the "
            "free-trial audit row; that policy is deliberate and separate "
            "from the delete fix" % scope)
        assert kept["transaction_type"] == 'free_trial', (
            "the %s-scoped branch changed the TYPE, so `recorded_payer` "
            "can no longer tell who paid for this night" % scope)
        assert kept["status"] == 'payment_cancelled', (
            "the %s-scoped branch left the retired row in the unique "
            "index, so re-booking the same act on this night cannot "
            "record its own audit row" % scope)
        assert 'cancelled' in (kept["notes"] or '').lower(), (
            "the %s-scoped branch did not note the cancellation" % scope)


