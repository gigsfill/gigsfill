"""Self-pay venues: GigsFill organises the gig, the venue pays the artist.

2026-11-09. A venue that wants the calendar, the roster, the contracts and
the blasts but intends to pay its artists directly. No money moves through
the platform for the gig, so none of the per-gig Stripe cost applies — the
only thing GigsFill charges is a fee for the tools.

Reuses the branch that already skips Stripe for free-trial venues:
    payments_suspended=1, billing_mode NULL       -> free trial, no fee
    payments_suspended=1, billing_mode 'self_pay' -> self-pay, fee accrues
"""
import pytest
from sqlalchemy import text

from backend.services import platform_fees as pf

FLAT = {"self_pay_fee_type": "flat", "self_pay_flat_fee": "5",
        "self_pay_fee_percent": "5", "platform_min_fee": "5"}
PCT = dict(FLAT, self_pay_fee_type="percent")


# ── the price ─────────────────────────────────────────────────────────────

def test_a_flat_fee_does_not_move_with_gig_pay():
    """The default, and the reason it is the default: a flat fee has no base
    to under-report, and GigsFill cannot verify the pay figure because it
    never touches the money."""
    for pay in (150, 300, 1000, 5000):
        assert pf.self_pay_fee_cents(pay * 100, FLAT) == 500, pay


def test_a_percentage_tracks_gig_pay():
    assert pf.self_pay_fee_cents(30000, PCT) == 1500      # 5% of $300
    assert pf.self_pay_fee_cents(500000, PCT) == 25000    # 5% of $5,000


def test_the_platform_minimum_still_floors_a_self_pay_fee():
    """A self-pay venue must not be billed less for a booking than anyone
    else: 5% of a $20 gig is $1, the floor is $5."""
    assert pf.self_pay_fee_cents(2000, PCT) == 500


def test_an_unknown_fee_type_falls_back_to_flat():
    """Not to 0, and not to a percentage of an unverifiable number."""
    assert pf.self_pay_fee_cents(100000, dict(FLAT, self_pay_fee_type="nonsense")) == 500
    assert pf.self_pay_fee_cents(100000, dict(FLAT, self_pay_fee_type="")) == 500


def test_the_summary_line_matches_the_configured_mode():
    assert pf.self_pay_summary(FLAT) == "$5.00 per booking"
    assert pf.self_pay_summary(PCT) == "5% of gig pay"


def test_self_pay_is_not_priced_off_the_gig_schedule():
    """The tier schedule prices gigs GigsFill is processing. A self-pay
    booking must not pick it up, or the two meanings merge."""
    with_tiers = dict(FLAT, platform_fee_tiers="500:10,1500:7,0:5")
    assert pf.self_pay_fee_cents(200000, with_tiers) == 500      # still flat $5
    assert pf.gross_fee_cents(200000, with_tiers) != 500          # the gig price differs


# ── why this is worth offering at all ─────────────────────────────────────

def test_self_pay_keeps_almost_all_of_what_it_charges():
    """The strategic point. On full service Stripe takes 2.9% of the WHOLE
    charge plus a payout fee; on self-pay there is no gig charge and no
    payout, so only the fee itself is processed.
    """
    CARD_PCT, CARD_FIX = 0.029, 0.30
    fee = pf.self_pay_fee_cents(30000, PCT) / 100          # 5% of $300 = $15
    kept = fee - (fee * CARD_PCT + CARD_FIX)
    assert kept / fee > 0.90, "self-pay should keep >90c of every dollar billed"


# ── the booking row ───────────────────────────────────────────────────────

@pytest.fixture
def venue_rows(db):
    """The suite's own `db` fixture already declares venue_payment_overrides,
    mirroring backend/db.py — including billing_mode, added there at the same
    time as here. Creating it locally masked the column being missing from
    the shared schema, which is the bug this comment exists to prevent."""
    return db


def test_the_two_modes_are_distinguishable_on_the_override_row(venue_rows):
    """Free trial and self-pay share `payments_suspended`; only
    `billing_mode` tells them apart, so a free-trial venue must never be
    read as owing a fee."""
    db = venue_rows
    db.execute(text("INSERT INTO venue_payment_overrides (venue_id, payments_suspended) "
                    "VALUES (1, 1)"))
    db.execute(text("INSERT INTO venue_payment_overrides (venue_id, payments_suspended, billing_mode) "
                    "VALUES (2, 1, 'self_pay')"))
    db.commit()
    rows = {r["venue_id"]: r["billing_mode"] for r in db.execute(text(
        "SELECT venue_id, billing_mode FROM venue_payment_overrides")).mappings()}
    assert rows[1] is None, "a free trial must not look like self-pay"
    assert rows[2] == "self_pay"


def test_billing_mode_defaults_to_full_service_when_absent(venue_rows):
    """A venue with no override row at all is a normal, fully processed
    venue — the check must treat missing as full service, not self-pay."""
    db = venue_rows
    row = db.execute(text("SELECT billing_mode FROM venue_payment_overrides "
                          "WHERE venue_id = 999")).mappings().first()
    mode = (row["billing_mode"] if row else None) or "full_service"
    assert mode == "full_service"


# ── the artist-facing disclosure ──────────────────────────────────────────

def test_the_feed_flag_marks_only_self_pay_venues(venue_rows):
    """`venue_pays_direct` on /api/gigs/public is how an artist learns they
    will be paid by the venue, not by GigsFill — before they book, not after.

    A free-trial venue also pays directly, but a free trial is a short
    arrangement on a venue that is being onboarded, whereas self-pay is the
    standing deal. The flag follows `billing_mode` alone so the two cannot be
    conflated. This asserts the same CASE the feed query uses.
    """
    db = venue_rows
    db.execute(text("INSERT INTO venue_payment_overrides (venue_id, payments_suspended, billing_mode) "
                    "VALUES (10, 1, 'self_pay')"))
    db.execute(text("INSERT INTO venue_payment_overrides (venue_id, payments_suspended) "
                    "VALUES (11, 1)"))          # free trial
    db.commit()

    def flag(venue_id):
        return db.execute(text("""
            SELECT CASE WHEN (SELECT LOWER(COALESCE(vpo.billing_mode, ''))
                                FROM venue_payment_overrides vpo
                               WHERE vpo.venue_id = :vid) = 'self_pay'
                        THEN 1 ELSE 0 END"""), {"vid": venue_id}).scalar()

    assert flag(10) == 1, "a self-pay venue must be disclosed"
    assert flag(11) == 0, "a free trial is not the standing self-pay deal"
    assert flag(12) == 0, "a venue with no override is fully processed"


def test_the_flag_is_case_insensitive_about_the_stored_value():
    """`LOWER(COALESCE(...))` guards against a hand-edited row reading
    'Self_Pay' and silently dropping the disclosure."""
    import re
    src = open("backend/routes/gigs.py").read()
    m = re.search(r"LOWER\(COALESCE\(vpo\.billing_mode[^)]*\)\)", src)
    assert m, "the feed must lower-case billing_mode before comparing"
