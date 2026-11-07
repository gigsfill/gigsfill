"""The platform fee can never cost more than it earns.

2026-11-06. The fee was a flat percent with a fixed-dollar cap
(`platform_max_fee`, $50). That is structurally unsound: the fee stops
growing, the cost of collecting it does not. Stripe takes a percentage of the
whole charge (gig pay PLUS our fee) and another percentage of the payout, so
past a crossover the cap is smaller than the cost. At 5% / $50 the crossover
was $1,523.81 — a $2,000 gig lost $15.00, a $5,000 gig lost $109.50.

Replaced by a declining marginal schedule plus a hard cost backstop.
"""
import pytest

from backend.services import platform_fees as pf

# Stripe's published US pricing, which the settings below mirror.
CARD_PCT, CARD_FIX = 0.029, 0.30
CONN_PCT, CONN_FIX = 0.0025, 0.25


def net(pay, fee):
    """What lands after the processor takes its cut, in dollars."""
    return fee - ((pay + fee) * CARD_PCT + CARD_FIX + pay * CONN_PCT + CONN_FIX)


BASE = {
    "platform_fee_venue_percent": "5", "platform_fee_artist_percent": "0",
    "platform_min_fee": "5", "platform_max_fee": "0",
    "stripe_processing_fee_percent": "2.9", "stripe_per_transaction_fee": "0.30",
    "stripe_connect_fee_percent": "0.25", "stripe_connect_per_payout_fee": "0.25",
    "platform_fee_min_margin": "0.50",
}
TIERED = dict(BASE, platform_fee_tiers="500:10,1500:7,0:5")


def fee(pay, settings, **kw):
    return pf.gross_fee_cents(int(pay * 100), settings, **kw) / 100


# ── parsing ───────────────────────────────────────────────────────────────

def test_tiers_parse_to_cents_with_an_unbounded_top():
    assert pf.parse_tiers("500:10,1500:7,0:5") == [
        (50000, 10.0), (150000, 7.0), (None, 5.0)]


def test_tiers_written_out_of_order_are_sorted():
    """A misordered schedule should price as intended, not differently."""
    assert pf.parse_tiers("0:5,1500:7,500:10") == pf.parse_tiers("500:10,1500:7,0:5")


def test_the_top_tier_is_forced_unbounded():
    """Otherwise pay above the last threshold is charged nothing."""
    assert pf.parse_tiers("500:10,1500:7")[-1][0] is None


def test_an_unparseable_schedule_falls_back_rather_than_inventing_a_price():
    for junk in ("", None, "nonsense", "500", "500:abc", "   "):
        assert pf.parse_tiers(junk) == [], junk


def test_a_single_tier_is_a_flat_rate():
    """So 'flat 10%' is configuration, not a code change."""
    assert fee(300, dict(BASE, platform_fee_tiers="0:10")) == 30.0
    assert fee(5000, dict(BASE, platform_fee_tiers="0:10")) == 500.0


# ── the schedule ──────────────────────────────────────────────────────────

def test_the_marginal_bands_charge_only_their_own_slice():
    # 10% of 500 + 7% of 500 = 50 + 35
    assert fee(1000, TIERED) == 85.0
    # 10% of 500 + 7% of 1000 + 5% of 500 = 50 + 70 + 25
    assert fee(2000, TIERED) == 145.0


def test_the_effective_rate_really_does_decline():
    """The honest version of what the cap was trying to express."""
    rates = [fee(p, TIERED) / p for p in (500, 1000, 2000, 5000, 10000)]
    assert rates == sorted(rates, reverse=True)
    assert rates[0] == pytest.approx(0.10)
    assert rates[-1] < 0.056


def test_a_typical_local_gig_is_meaningfully_profitable():
    """$300 netted $4.56 under 5%/$50. That was the real problem."""
    assert net(300, fee(300, TIERED)) > 15


# ── the backstop, which is the point ──────────────────────────────────────

@pytest.mark.parametrize("pay", [100, 300, 1000, 1524, 2000, 5000, 20000])
def test_no_gig_size_can_lose_money_under_the_tiers(pay):
    assert net(pay, fee(pay, TIERED)) > 0, pay


@pytest.mark.parametrize("pay", [1500, 2000, 3000, 5000, 20000])
def test_even_the_old_losing_config_is_now_safe(pay):
    """5% with a $50 cap — the exact settings that lost money. The backstop
    overrides the cap, which is why it runs last."""
    old = dict(BASE, platform_max_fee="50", platform_fee_tiers="")
    assert net(pay, fee(pay, old)) > 0, pay


def test_the_backstop_clears_the_configured_buffer():
    old = dict(BASE, platform_max_fee="50", platform_fee_tiers="")
    assert net(5000, fee(5000, old)) == pytest.approx(0.50, abs=0.05)


def test_a_bigger_configured_margin_is_honoured():
    cfg = dict(BASE, platform_max_fee="50", platform_fee_tiers="",
               platform_fee_min_margin="25")
    assert net(5000, fee(5000, cfg)) == pytest.approx(25.0, abs=0.05)


def test_a_per_venue_override_is_still_protected():
    """An override is an explicit deal, but not a licence to lose money."""
    assert net(5000, fee(5000, TIERED, fee_pct=0.01)) > 0


# ── what must NOT change ──────────────────────────────────────────────────

def test_a_free_configuration_still_charges_nothing():
    """Free trials and promo venues. A free booking is a choice; a negative
    one is an accident — the backstop must not resurrect a fee."""
    free = dict(BASE, platform_fee_venue_percent="0",
                platform_fee_artist_percent="0", platform_fee_tiers="")
    assert pf.gross_fee_cents(200000, free) == 0


def test_a_zero_pay_booking_charges_exactly_the_minimum():
    """Pure-door gigs ($0 guarantee) pass amount 0 and floor at the minimum.

    The advertised minimum must be the number actually charged. A $5
    min_margin broke that — it lifted this to $5.72 to manufacture $5 of
    profit. The buffer is 50c precisely so a safety net cannot move the
    price list; see the note in db.py.
    """
    assert fee(0, TIERED) == float(BASE["platform_min_fee"])
    assert net(0, fee(0, TIERED)) > 0


def test_the_buffer_does_not_reprice_a_small_gig():
    """A $60 gig pays the $5 minimum, not an inflated fee. This is the
    regression that made the buffer 50c instead of $5."""
    assert fee(60, dict(TIERED, platform_fee_tiers="")) == 5.0


def test_the_minimum_fee_still_floors_small_gigs():
    tiny = dict(BASE, platform_fee_tiers="0:1", platform_min_fee="5")
    assert fee(50, tiny) >= 5.0


def test_the_cap_still_binds_where_it_is_safe():
    """`platform_max_fee` is kept for deliberate promotions, and must still
    work in the range where it cannot cause a loss."""
    capped = dict(TIERED, platform_max_fee="60")
    assert fee(1000, capped) == 60.0        # 85 capped to 60, still profitable
    assert net(1000, 60.0) > 0


def test_processing_cost_counts_the_card_fee_on_our_own_fee():
    """The venue is charged pay + fee, so Stripe takes a cut of our cut too.
    Missing this is what made the original cap look survivable."""
    with_fee = pf.processing_cost_cents(100000, 5000, BASE)
    without = pf.processing_cost_cents(100000, 0, BASE)
    assert with_fee - without == pytest.approx(5000 * CARD_PCT, abs=2)


# ── the shares model, and the trap it creates ─────────────────────────────

def test_shares_only_use_the_ratio_so_100_0_equals_5_0():
    """The Venue/Artist boxes are shares of the fee, not rates. Setting them
    to 100/0 must charge exactly what 5/0 charged — if it did not, moving to
    the clearer numbers would have silently repriced every booking."""
    a = dict(TIERED, platform_fee_venue_percent="5", platform_fee_artist_percent="0")
    b = dict(TIERED, platform_fee_venue_percent="100", platform_fee_artist_percent="0")
    assert pf.compute(100_000, a) == pf.compute(100_000, b)
    assert pf.gross_fee_cents(100_000, a) == pf.gross_fee_cents(100_000, b)


def test_shares_split_the_fee_the_schedule_produced():
    cfg = dict(TIERED, platform_fee_venue_percent="70", platform_fee_artist_percent="30")
    total = pf.gross_fee_cents(100_000, cfg)
    venue, artist = pf.compute(100_000, cfg)
    assert venue + artist == total
    assert venue == pytest.approx(total * 0.7, abs=1)


def test_a_blank_schedule_would_turn_shares_back_into_rates():
    """Why the admin endpoint refuses an empty schedule.

    With no tiers, `resolve_percents` treats the SUM of the two boxes as the
    rate — so 100/0 means the fee IS the gig pay. This test documents the
    hazard the validation exists to prevent; it is not desired behaviour.
    """
    unsafe = dict(TIERED, platform_fee_tiers="",
                  platform_fee_venue_percent="100", platform_fee_artist_percent="0")
    assert pf.gross_fee_cents(100_000, unsafe) == 100_000   # a $1,000 fee!


def test_a_flat_rate_needs_no_blank_schedule():
    """The replacement for clearing the box: one band covering everything."""
    flat = dict(TIERED, platform_fee_tiers="0:10",
                platform_fee_venue_percent="100", platform_fee_artist_percent="0")
    assert pf.gross_fee_cents(100_000, flat) == 10_000      # 10% of $1,000
