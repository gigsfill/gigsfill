"""The pay-increase path: raising a gig's pay must re-split like booking does.

`_correct_transaction_amount_if_needed()` recalculates a scheduled venue_charge
when the effective pay turns out higher than what was stored. Until 2026-10-13
it floored the total with its own `max(...)` and then split it with a
hand-rolled copy of the pre-2026-10-06 modes:

    venue_fee = total // 2
    artist_fee = total - venue_fee

On a platform configured venue 5% / artist 0% — with the vestigial
`platform_fee_split` row still reading 'split' — that halved the fee and
deducted half of it from an artist who pays nothing. Coverage put this path at
0%, which is how it survived a careful read.
"""
import pytest
from sqlalchemy import text

from backend.routes.stripe_connect import _correct_transaction_amount_if_needed


FEES = {
    "platform_fee_venue_percent": "5",
    "platform_fee_artist_percent": "0",
    "platform_fee_percent": "5",
    "platform_fee_split": "split",      # legacy row, deliberately left wrong
    "platform_min_fee": "5",
    "platform_max_fee": "30",
}


def _setup(db, settings=None, start_cents=10000):
    """Reuses the suite's seeded booked gig (txn 1000, $200) so the foreign
    keys hold; only the fee settings and the stored amount matter here."""
    for k, v in (settings or FEES).items():
        db.execute(text("INSERT INTO platform_settings (setting_key, setting_value) VALUES (:k, :v) "
                        "ON CONFLICT(setting_key) DO UPDATE SET setting_value = :v"),
                   {"k": k, "v": v})
    db.execute(text("UPDATE transactions SET status='scheduled', transaction_type='venue_charge', "
                    "amount_cents=:amt, venue_charge_cents=10500, artist_payout_cents=9500, "
                    "commission_cents=1000 WHERE id = 1000"), {"amt": start_cents})
    db.commit()
    return dict(db.execute(text("SELECT * FROM transactions WHERE id = 1000")).mappings().first())


def _result(db):
    return db.execute(text("SELECT amount_cents, venue_charge_cents, artist_payout_cents, "
                           "commission_cents FROM transactions WHERE id = 1000")).mappings().first()


def test_the_artist_is_not_charged_when_pay_is_raised(db, seed_booked_gig):
    """The bug: a 50/50 split would have taken $10 of a $20 fee from the artist."""
    txn = _setup(db)
    _correct_transaction_amount_if_needed(db, txn, venue_id=1, artist_id=1, gig_pay=400.0)
    r = _result(db)
    assert r["amount_cents"] == 40000
    assert r["commission_cents"] == 2000                  # 5% of $400
    assert r["venue_charge_cents"] == 40000 + 2000        # venue carries all of it
    assert r["artist_payout_cents"] == 40000              # artist keeps the full pay


def test_an_unsafe_cap_is_overridden_when_pay_is_raised(db, seed_booked_gig):
    """2026-11-06: this used to assert the $30 cap simply bound at $30.

    It does not any more, and must not. Collecting a $1,000 gig costs $32.05
    in Stripe fees (2.9% + 30c on the whole charge, plus 0.25% + 25c on the
    payout), so a $30 cap means paying $2 for the privilege of handling the
    booking. `platform_fees.assert_profitable` now runs last, after the cap,
    and lifts the fee to cost plus the configured buffer.

    The cap is still honoured wherever it is safe — see
    test_fee_schedule.py::test_the_cap_still_binds_where_it_is_safe.
    """
    txn = _setup(db)
    _correct_transaction_amount_if_needed(db, txn, venue_id=1, artist_id=1, gig_pay=1000.0)
    r = _result(db)
    cap_cents = int(float(FEES["platform_max_fee"]) * 100)
    assert r["commission_cents"] > cap_cents, "the cap must not cause a loss"

    # And the result actually clears cost: 2.9% + 30c on (pay + fee),
    # 0.25% + 25c on the payout.
    fee = r["commission_cents"] / 100
    charged = r["venue_charge_cents"] / 100
    cost = charged * 0.029 + 0.30 + 1000.0 * 0.0025 + 0.25
    assert fee - cost > 0, f"fee ${fee} does not cover ${cost:.2f} of processing"

    assert r["venue_charge_cents"] == 100000 + r["commission_cents"]
    assert r["artist_payout_cents"] == 100000


def test_the_floor_applies_when_pay_is_raised(db, seed_booked_gig):
    # The corrector only ever raises, so start below the target: $50 -> $60,
    # where 5% is $3 and the $5 floor must take over.
    txn = _setup(db, start_cents=5000)
    _correct_transaction_amount_if_needed(db, txn, venue_id=1, artist_id=1, gig_pay=60.0)
    r = _result(db)
    assert r["commission_cents"] == 500                   # floored at $5, not $3
    assert r["artist_payout_cents"] == 6000


def test_a_two_sided_platform_still_splits_both_ways(db, seed_booked_gig):
    """The fix must not hard-code artists to free — it reads the settings."""
    txn = _setup(db, dict(FEES, platform_fee_artist_percent="5", platform_fee_percent="10"))
    _correct_transaction_amount_if_needed(db, txn, venue_id=1, artist_id=1, gig_pay=400.0)
    r = _result(db)
    assert r["commission_cents"] == 3000                  # 10% of $400, under the cap
    assert r["venue_charge_cents"] == 40000 + 1500
    assert r["artist_payout_cents"] == 40000 - 1500


def test_a_lower_pay_is_left_alone(db, seed_booked_gig):
    """The corrector only ever raises — it must not quietly reduce a charge."""
    txn = _setup(db)   # stored $100
    _correct_transaction_amount_if_needed(db, txn, venue_id=1, artist_id=1, gig_pay=50.0)
    r = _result(db)
    assert r["amount_cents"] == 10000                     # untouched
    assert r["commission_cents"] == 1000
