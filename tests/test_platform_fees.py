"""Two-sided platform fee (2026-10-06).

Replaced a single `platform_fee_percent` plus a three-way split mode, which
could not express an asymmetric split like 7% venue / 3% artist. The split
had been hand-rolled in five places; these tests exist mostly to pin the
arithmetic now that there is one.
"""

import pytest

from backend.services import platform_fees as pf


def _legacy_split(total, mode, absorbs):
    """The exact pre-2026-10-06 arithmetic, kept here as the oracle."""
    if absorbs or mode == "venue_only":
        return total, 0
    if mode == "artist_only":
        return 0, total
    v = total // 2
    return v, total - v


@pytest.mark.parametrize("mode", ["split", "venue_only", "artist_only"])
@pytest.mark.parametrize("absorbs", [False, True])
def test_identical_to_the_old_arithmetic(mode, absorbs):
    """An upgrade must charge exactly what it charged the day before."""
    settings = {"platform_fee_percent": "10", "platform_fee_split": mode}
    vp, ap = pf.resolve_percents(settings)
    for total in range(0, 1501, 1):
        assert pf.split_total(total, vp, ap, absorbs) == _legacy_split(total, mode, absorbs)


def test_an_asymmetric_split_is_now_expressible():
    s = {"platform_fee_venue_percent": "7", "platform_fee_artist_percent": "3",
         "platform_min_fee": "0"}
    venue, artist = pf.compute(20000, s)      # a $200 gig
    assert (venue, artist) == (1400, 600)     # $14 and $6


def test_venue_pays_all_of_a_fractional_percent():
    s = {"platform_fee_venue_percent": "7.5", "platform_fee_artist_percent": "0",
         "platform_min_fee": "0"}
    assert pf.compute(20000, s) == (1500, 0)


def test_the_two_sides_always_sum_to_the_total():
    """Rounding must never create or destroy a cent."""
    for total in range(0, 3001, 1):
        for vp, ap in ((7, 3), (1, 2), (33.3, 66.7), (5, 5), (0.5, 9.5)):
            v, a = pf.split_total(total, vp, ap)
            assert v + a == total, (total, vp, ap, v, a)
            assert v >= 0 and a >= 0


def test_a_zero_fee_platform_stays_free_despite_a_minimum():
    """Free-trial and promo venues run at 0%. The minimum must not
    resurrect a fee on a platform deliberately set to charge nothing."""
    s = {"platform_fee_venue_percent": "0", "platform_fee_artist_percent": "0",
         "platform_min_fee": "20"}
    assert pf.compute(20000, s) == (0, 0)
    assert pf.total_fee_cents(20000, 0, 0, 2000) == 0


def test_the_minimum_floors_the_total_then_splits_proportionally():
    s = {"platform_fee_venue_percent": "7", "platform_fee_artist_percent": "3",
         "platform_min_fee": "20"}
    # A $50 gig: 10% is $5, so the $20 floor binds and is split 70/30.
    venue, artist = pf.compute(5000, s)
    assert venue + artist == 2000
    assert (venue, artist) == (1400, 600)


def test_a_venue_absorbing_the_fee_takes_the_whole_thing():
    s = {"platform_fee_venue_percent": "7", "platform_fee_artist_percent": "3",
         "platform_min_fee": "0"}
    assert pf.compute(20000, s, venue_absorbs=True) == (2000, 0)


def test_absorbing_beats_an_artist_only_configuration():
    """A venue that promised to cover the artist's share covers it even if
    the platform default later moves everything onto the artist."""
    s = {"platform_fee_venue_percent": "0", "platform_fee_artist_percent": "10",
         "platform_min_fee": "0"}
    assert pf.compute(20000, s, venue_absorbs=True) == (2000, 0)


def test_new_keys_win_over_the_legacy_ones():
    s = {"platform_fee_venue_percent": "7", "platform_fee_artist_percent": "3",
         "platform_fee_percent": "10", "platform_fee_split": "venue_only"}
    assert pf.resolve_percents(s) == (7.0, 3.0)


def test_legacy_keys_are_used_when_the_new_ones_are_absent():
    """An un-backfilled database must keep charging what it charged."""
    assert pf.resolve_percents({"platform_fee_percent": "10",
                                "platform_fee_split": "venue_only"}) == (10.0, 0.0)
    assert pf.resolve_percents({"platform_fee_percent": "12",
                                "platform_fee_split": "split"}) == (6.0, 6.0)


def test_garbage_values_fall_back_rather_than_crashing_a_charge():
    assert pf.resolve_percents({"platform_fee_venue_percent": "abc",
                                "platform_fee_artist_percent": "3"}) == (0.0, 3.0)
    assert pf.compute(20000, {}) == (1000, 1000)   # defaults: 5 / 5
