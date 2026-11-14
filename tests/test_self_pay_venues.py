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

def _mode(db, venue_id):
    """Run the feed's own column expression for one venue."""
    from backend.services import billing_mode as bm
    sql = bm.mode_sql("g.venue_id").replace(" AS pays_mode", "")
    return db.execute(
        text(f"SELECT {sql} FROM (SELECT :vid AS venue_id) g"),
        {"vid": venue_id}).scalar()


def test_the_feed_names_the_arrangement_rather_than_flagging_one(venue_rows):
    """How an artist learns who will pay them — before they book, not after.

    This was `venue_pays_direct`, a boolean that was true for self-pay only.
    It reported a FREE TRIAL as full service, which is the one case where
    the artist is most likely to be surprised: on a trial GigsFill is not
    processing the money either. Naming the arrangement keeps all three
    distinguishable, and leaves the caller to decide whether it cares which
    kind of direct payment it is.
    """
    db = venue_rows
    db.execute(text("INSERT INTO venue_payment_overrides (venue_id, payments_suspended, billing_mode) "
                    "VALUES (10, 1, 'self_pay')"))
    db.execute(text("INSERT INTO venue_payment_overrides (venue_id, payments_suspended) "
                    "VALUES (11, 1)"))          # free trial
    db.execute(text("INSERT INTO venue_payment_overrides (venue_id, payments_suspended, billing_mode) "
                    "VALUES (13, 0, 'full_service')"))
    db.commit()

    assert _mode(db, 10) == "self_pay", "a self-pay venue must be disclosed"
    assert _mode(db, 11) == "free_trial", "a free trial pays directly too"
    assert _mode(db, 12) == "full_service", "no override row means fully processed"
    assert _mode(db, 13) == "full_service", "payments not suspended = full service"


def test_the_arrangement_is_never_null(venue_rows):
    """A NULL would be falsy in JS and render as full service — the one
    wrong answer that shows no warning at all."""
    assert _mode(venue_rows, 99999) is not None


def test_the_feed_is_case_insensitive_about_the_stored_value(venue_rows):
    """Guards a hand-edited row reading 'Self_Pay' from silently dropping
    the disclosure. Asserted by running the expression, not by grepping for
    a LOWER() that could be anywhere in the file."""
    db = venue_rows
    db.execute(text("INSERT INTO venue_payment_overrides (venue_id, payments_suspended, billing_mode) "
                    "VALUES (20, 1, 'Self_Pay')"))
    db.execute(text("INSERT INTO venue_payment_overrides (venue_id, payments_suspended, billing_mode) "
                    "VALUES (21, 1, '  SELF_PAY  ')"))
    db.commit()
    assert _mode(db, 20) == "self_pay"
    assert _mode(db, 21) == "self_pay", "a padded value must still match"


def test_the_rule_is_not_hand_copied_into_a_feed(venue_rows):
    """The rule lived in raw SQL inside an endpoint. It comes from
    `billing_mode.mode_sql` now — a second copy is how two surfaces come to
    disagree about the same venue, which is exactly what the missing TRIM
    did between the card and the modal.

    Exactly one feed selects it: `/gigs`, which requires a session and is
    the only gig list that shows a pay figure.
    """
    import pathlib
    src = pathlib.Path("backend/routes/gigs.py").read_text()
    assert src.count("_billing_mode.mode_sql(") == 1, (
        "/gigs takes the arrangement from billing_mode.mode_sql, and no "
        "other endpoint should select it")
    assert "LOWER(COALESCE(vpo.billing_mode" not in src, (
        "the rule is hand-written in SQL again")
    # The alias, not the word: the comment above the column explains what
    # this replaced, and may name it.
    assert "as venue_pays_direct" not in src.lower(), (
        "the old self-pay-only boolean is gone; it reported a free trial as "
        "full service and nothing rendered it")
