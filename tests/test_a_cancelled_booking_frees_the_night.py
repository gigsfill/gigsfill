"""Cancelling a booked, signed night really does reset it.

2026-12-06, the owner, after a re-booking misbehaved: *"confirm that if a
gig is booked, contract is signed, but the gig gets cancelled by either
party, the contract is erased and everything reset for that gig? sounds
like we missed something in db so we got this error."*

Most of it WAS right. All four cancel paths go through
`cleanup_gig_records`, which deletes `gig_contracts` and the signed PDFs,
and the slot goes back to open. One thing was not, and it is what he saw
in the journal:

    [FREE_TRIAL] could not record audit row:
    UNIQUE constraint failed: transactions.gig_id, transactions.artist_id

`idx_transactions_gig_artist` is UNIQUE on `(gig_id, artist_id)` WHERE
`status NOT IN ('cancelled','payment_cancelled')`. The 2026-08-21 policy
deliberately PRESERVES `status='free_trial'` rows on a cancel, so support
can prove the booking existed -- but 'free_trial' is not in that
exclusion list, so the retired row went on holding the unique slot. Book,
sign, cancel, re-book the same act on the same night, and the second
booking's audit row hit the constraint. The INSERT is wrapped, so it was
swallowed as a warning and the LIVE booking ended up with no financial
record at all. On gig 790 the one surviving row was stamped "| Booking
cancelled" and dated the FIRST countersign.

`_retire_free_trial_row` closes the row out as `payment_cancelled`
instead -- out of the index, still in the database, `transaction_type`
untouched so `recorded_payer` still reads it correctly, and stamped with
the time so the note is an audit trail rather than a note that something
once happened.

THE ORDERING TRAP, which this file pins because it is invisible on
inspection: the DELETE beside it removes every row whose status is not
'free_trial', so flipping the status BEFORE that delete destroys the very
row the policy exists to keep.
"""
import sqlite3

import pytest
from sqlalchemy import text

from backend.services.gig_cleanup import cleanup_gig_records

GIG = 9301
VENUE = 931
ARTIST = 933
OTHER = 934


@pytest.fixture
def night(db):
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (931,'V','O','v931@test.invalid','h'),
               (933,'A','O','a933@test.invalid','h'),
               (934,'B','O','a934@test.invalid','h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, timezone)
        VALUES (:v,931,'Trial Room','Shawnee','KS','America/Chicago')"""),
        {"v": VENUE})
    for aid, uid, nm in ((ARTIST, 933, 'Trial Act'), (OTHER, 934, 'Other Act')):
        db.execute(text("""
            INSERT INTO artists (id,user_id,name,city,state,artist_type)
            VALUES (:a,:u,:n,'Shawnee','KS','Live Band')"""),
            {"a": aid, "u": uid, "n": nm})
    db.execute(text("""
        INSERT INTO gigs (id,venue_id,date,start_time,end_time,pay,status,
                          is_multi_slot,artist_type)
        VALUES (:g,:v,'2027-04-02','21:00','23:00',300,'open',1,'Live Band')"""),
        {"g": GIG, "v": VENUE})
    db.execute(text("""
        INSERT INTO gig_slots (id,gig_id,slot_number,start_time,end_time,pay,
                               status,artist_id)
        VALUES (93011,:g,1,'21:00','23:00',300,'booked',:a)"""),
        {"g": GIG, "a": ARTIST})
    db.execute(text("""
        INSERT INTO venue_contracts (id,venue_id,contract_type,name,contract_body)
        VALUES (9309,:v,'auto_generated','Auto','Terms.')"""), {"v": VENUE})
    db.commit()
    return {"gig": GIG, "venue": VENUE, "artist": ARTIST}


def _trial_row(db, artist_id=ARTIST, note="Free-trial booking"):
    """What a free-trial booking writes when the venue countersigns."""
    db.execute(text("""
        INSERT INTO transactions
            (gig_id, from_user_id, to_user_id, artist_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             credit_card_fee_cents, payment_method_type, status, notes,
             transaction_type)
        VALUES (:g,931,:u,:a,0,0,0,0,0,'free_trial','free_trial',:n,
                'free_trial')"""),
        {"g": GIG, "a": artist_id, "u": 933 if artist_id == ARTIST else 934,
         "n": note})
    db.commit()


def _signed_contract(db, cid, artist_id=ARTIST):
    db.execute(text("""
        INSERT INTO gig_contracts (id,gig_id,venue_contract_id,venue_id,
                                   artist_id,contract_type,status,
                                   artist_signature_name,venue_signature_name)
        VALUES (:c,:g,9309,:v,:a,'auto_generated','fully_signed',
                'A Signer','V Signer')"""),
        {"c": cid, "g": GIG, "v": VENUE, "a": artist_id})
    db.commit()


def _rows(db, table, **w):
    sql = f"SELECT * FROM {table} WHERE gig_id = :g"
    p = {"g": GIG}
    for k, v in w.items():
        sql += f" AND {k} = :{k}"
        p[k] = v
    return [dict(r) for r in db.execute(text(sql), p).mappings().all()]


def _require_unique_index(db):
    """Build the constraint this test exists for, because no test DB has it.

    PRODUCTION carries `idx_transactions_gig_artist`, UNIQUE on
    `(gig_id, artist_id) WHERE status NOT IN ('cancelled',
    'payment_cancelled')`. Until 2026-12-07 NOTHING IN THIS REPO CREATED
    IT: `setup_database()` created `idx_transactions_gig_artist_unique`
    and then DROPped it again as a "redundant duplicate index (was doing
    double writes)". A UNIQUE index is a constraint, not a duplicate of
    the non-unique `idx_transactions_gig_artist_status` beside it, so a
    fresh database had no such rule while the live one did -- and the
    gig-790 collision was reproducible only in production.

    `setup_database()` now declares it under production's own name, where
    `IF NOT EXISTS` makes it a no-op; `test_a_failed_audit_row_lets_go_of_
    the_lock.py` pins that declaration.

    This helper STAYS, because that fixes the schema and not the fixture:
    conftest copies only COLUMNS out of the real schema (`_real_schema`
    reads `PRAGMA table_info`), so no index `setup_database()` creates
    ever reaches a test database. The test must exercise the LIVE
    constraint -- without it the re-booking test passes against the broken
    code, which is the "constraint IS the bug" trap CLAUDE.md records
    about `PRAGMA foreign_keys`.
    """
    db.execute(text("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_transactions_gig_artist
        ON transactions(gig_id, artist_id)
        WHERE status NOT IN ('cancelled', 'payment_cancelled')"""))
    db.commit()
    got = db.execute(text(
        "SELECT sql FROM sqlite_master WHERE name='idx_transactions_gig_artist'"
    )).scalar()
    assert got and "payment_cancelled" in got, (
        "could not build the production unique index for this test")


# ── what the owner asked to confirm ──────────────────────────────────────

def test_the_signed_contract_is_erased(db, night):
    _signed_contract(db, 9401)
    assert _rows(db, "gig_contracts"), "fixture did not create a contract"
    cleanup_gig_records(db, GIG, ARTIST)
    assert _rows(db, "gig_contracts") == [], (
        "a signed contract survived the cancel")


def test_a_gig_wide_cancel_erases_every_contract(db, night):
    """The other branch -- `cleanup_gig_records` without an artist."""
    _signed_contract(db, 9401, ARTIST)
    _signed_contract(db, 9402, OTHER)
    cleanup_gig_records(db, GIG)
    assert _rows(db, "gig_contracts") == []


def test_only_that_artists_contract_goes_on_a_slot_cancel(db, night):
    """A multi-slot night: cancelling one act must not erase the other's
    signed contract."""
    _signed_contract(db, 9401, ARTIST)
    _signed_contract(db, 9402, OTHER)
    cleanup_gig_records(db, GIG, ARTIST)
    left = [r["artist_id"] for r in _rows(db, "gig_contracts")]
    assert left == [OTHER], left


# ── the bug ──────────────────────────────────────────────────────────────

def test_the_trial_row_survives_the_cancel(db, night):
    """The 2026-08-21 policy, which must not be lost to the fix: the row
    is the only remaining proof the booking happened."""
    _trial_row(db)
    cleanup_gig_records(db, GIG, ARTIST)
    left = _rows(db, "transactions")
    assert len(left) == 1, f"the audit row was deleted: {left}"
    assert left[0]["transaction_type"] == "free_trial", (
        "the TYPE changed, so `recorded_payer` can no longer tell who paid")


def test_the_trial_row_is_retired_out_of_the_unique_index(db, night):
    """The fix. 'free_trial' is not in the index's exclusion list, so a
    preserved row went on holding the (gig, artist) slot."""
    _trial_row(db)
    cleanup_gig_records(db, GIG, ARTIST)
    row = _rows(db, "transactions")[0]
    assert row["status"] == "payment_cancelled", (
        f"the retired row still occupies the unique index: {row['status']!r}")


def test_the_note_says_when(db, night):
    """"Gig cancelled" with no date records that something happened; it is
    not an audit trail."""
    import re
    _trial_row(db)
    cleanup_gig_records(db, GIG, ARTIST)
    notes = _rows(db, "transactions")[0]["notes"]
    assert "Booking cancelled" in notes, notes
    assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", notes), (
        f"the cancellation is not dated: {notes!r}")
    assert "Free-trial booking" in notes, (
        f"the original note was overwritten rather than appended: {notes!r}")


def test_the_same_act_can_be_rebooked_on_the_same_night(db, night):
    """THE REPORT, end to end, against the REAL unique index.

    Without `PRAGMA foreign_keys` and the real index this passes against
    the broken code, so the index is asserted present first -- the
    constraint IS the bug.
    """
    _require_unique_index(db)

    _signed_contract(db, 9401)
    _trial_row(db)
    cleanup_gig_records(db, GIG, ARTIST)

    # The re-booking writes its own audit row. Before the fix this raised
    # IntegrityError, which production swallowed into a warning.
    _trial_row(db, note="Free-trial booking (second)")

    rows = sorted(_rows(db, "transactions"), key=lambda r: r["id"])
    assert len(rows) == 2, (
        f"the re-booking has no financial record of its own: {rows}")
    assert rows[0]["status"] == "payment_cancelled"
    assert rows[1]["status"] == "free_trial", (
        "the live booking's row is not the live one")


def test_a_third_booking_also_gets_its_own_row(db, night):
    """An off-by-one in the retire step would let the second through and
    stop the third."""
    _require_unique_index(db)
    for i in range(3):
        _trial_row(db, note=f"booking {i}")
        cleanup_gig_records(db, GIG, ARTIST)
    live = [r for r in _rows(db, "transactions")
            if r["status"] == "free_trial"]
    assert len(_rows(db, "transactions")) == 3, _rows(db, "transactions")
    assert live == [], "every cancelled row should be retired"


# ── the ordering trap ────────────────────────────────────────────────────

def test_the_delete_runs_before_the_status_flip(db, night):
    """`cleanup_gig_records` DELETEs every row whose status is not
    'free_trial'. Flipping the status before that delete destroys the row
    the policy exists to keep -- and nothing would fail loudly, the audit
    row would simply stop existing.

    Asserted behaviorally: a row that is retired AND still present can
    only happen if the delete ran first.
    """
    _trial_row(db)
    # A second, ordinary row that the delete is supposed to remove.
    db.execute(text("""
        INSERT INTO transactions (gig_id, from_user_id, to_user_id, artist_id,
                                  amount_cents, venue_charge_cents,
                                  artist_payout_cents, commission_cents,
                                  credit_card_fee_cents, status,
                                  transaction_type)
        VALUES (:g,931,933,:a,30000,33000,30000,3000,0,'scheduled',
                'artist_payout')"""),
        {"g": GIG, "a": ARTIST})
    db.commit()
    cleanup_gig_records(db, GIG, ARTIST)
    left = _rows(db, "transactions")
    assert len(left) == 1, f"the delete did not run, or ran too late: {left}"
    assert left[0]["status"] == "payment_cancelled"
    assert left[0]["transaction_type"] == "free_trial"


def test_a_self_pay_fee_row_is_still_removed(db, night):
    """Not swept into the policy: a self-pay row is `status='fee_accrued'`,
    which the delete removes, and that is deliberate -- a cancelled
    booking should not accrue a platform fee. The fix must not have
    widened the preservation to it.
    """
    db.execute(text("""
        INSERT INTO transactions (gig_id, from_user_id, to_user_id, artist_id,
                                  amount_cents, venue_charge_cents,
                                  artist_payout_cents, commission_cents,
                                  credit_card_fee_cents, status,
                                  transaction_type)
        VALUES (:g,931,933,:a,0,500,0,500,0,'fee_accrued','self_pay_fee')"""),
        {"g": GIG, "a": ARTIST})
    db.commit()
    cleanup_gig_records(db, GIG, ARTIST)
    assert _rows(db, "transactions") == [], (
        "a cancelled booking is still accruing a self-pay fee")


def test_another_artists_trial_row_is_untouched(db, night):
    """The artist-scoped branch must retire only the act being cancelled."""
    _trial_row(db, ARTIST)
    _trial_row(db, OTHER)
    cleanup_gig_records(db, GIG, ARTIST)
    by_artist = {r["artist_id"]: r["status"] for r in _rows(db, "transactions")}
    assert by_artist[ARTIST] == "payment_cancelled", by_artist
    assert by_artist[OTHER] == "free_trial", (
        f"cancelling one act retired another's booking: {by_artist}")


def test_the_retired_row_does_not_block_a_hard_delete(db, night):
    """`transactions.gig_id` is NOT NULL with an FK to `gigs`, so a
    surviving row makes `DELETE FROM gigs` fail outright -- the 2026-12-02
    finding. `payment_cancelled` must not be in
    `CHARGED_TRANSACTION_STATUSES` either, or the delete is refused a step
    earlier.
    """
    from backend.services.gig_cleanup import CHARGED_TRANSACTION_STATUSES
    assert "payment_cancelled" not in CHARGED_TRANSACTION_STATUSES
    assert "free_trial" not in CHARGED_TRANSACTION_STATUSES
    # The constraint IS the hazard, so prove it is switched on here.
    on = db.execute(text("PRAGMA foreign_keys")).scalar()
    assert on, "foreign keys are off, so this test cannot see the hazard"
