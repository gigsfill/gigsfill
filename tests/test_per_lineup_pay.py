"""Per-lineup gig pay: a full band stops bouncing off a solo price.

2026-11-15. A venue posts 7-10pm at $200 open to Solo/Duo/Trio/Full Band. A
full band won't play for $200, sees the number, leaves -- and the venue never
learns it would have paid $400. One figure was serving as both the offer and
the filter.

The shape of the fix (see backend/services/gig_pay.py):

  * the venue keeps a rate card, read ONLY to prefill a new gig;
  * the gig carries its OWN ladder in `pay_solo/duo/trio/full_band`, so
    editing the rate card can't re-price gigs already published;
  * the artist picks a lineup at booking, which locks the rung and becomes
    the contract's term.

The first test is the one that matters most: every gig that existed before
this resolves to exactly the number it always did.
"""
import pytest
from sqlalchemy import text

from backend.services import gig_pay as gp


# ── the additive guarantee ────────────────────────────────────────────────

def test_a_flat_gig_resolves_to_exactly_what_it_did_before():
    """All four ladder columns NULL means "flat", not "free".

    Every one of the 67 gigs in production at ship time had a NULL ladder.
    If this test fails, the feature silently re-priced the entire board.
    """
    gig = {"pay": 200, "band_formats": "Solo,Duo,Trio,Full Band"}
    assert gp.has_ladder(gig) is False
    assert gp.base_pay_cents(gig, None) == 20000
    assert gp.base_pay_cents(gig, "Full Band") == 20000, (
        "a flat gig pays its flat figure whatever lineup is named")


def test_a_flat_gig_still_takes_its_lineups_from_band_formats():
    gig = {"pay": 200, "band_formats": "Duo,Full Band"}
    assert gp.accepted_lineups(gig) == ["Duo", "Full Band"]


def test_slot_pay_beats_gig_pay_on_a_flat_gig():
    """Multi-slot gigs carry pay per slot, and the slot is what was booked."""
    gig = {"pay": 200}
    assert gp.base_pay_cents(gig, None, slot_row={"pay": 350}) == 35000


# ── the ladder ────────────────────────────────────────────────────────────

def test_each_lineup_gets_its_own_price():
    gig = {"pay": 200, "pay_solo": 20000, "pay_duo": 20000,
           "pay_trio": 30000, "pay_full_band": 40000}
    assert gp.base_pay_cents(gig, "Solo") == 20000
    assert gp.base_pay_cents(gig, "Trio") == 30000
    assert gp.base_pay_cents(gig, "Full Band") == 40000


def test_an_unpriced_lineup_is_not_accepted():
    """The field does double duty: no price means not offering that lineup.

    This is only true of a gig that HAS a ladder — otherwise every legacy
    gig would accept nothing.
    """
    gig = {"pay": 400, "pay_full_band": 40000, "pay_trio": 30000,
           "band_formats": "Solo,Duo,Trio,Full Band"}
    assert gp.accepted_lineups(gig) == ["Trio", "Full Band"], (
        "band_formats must not widen a gig that priced only two lineups")


def test_the_ladder_overrides_a_stale_band_formats():
    """A venue that tiers a gig has said something more specific than the
    multi-select it left on the default."""
    gig = {"pay": 200, "pay_solo": 20000, "band_formats": "Solo,Duo,Trio,Full Band"}
    assert gp.accepted_lineups(gig) == ["Solo"]


# ── the intersection: who may pick what ───────────────────────────────────

def test_a_solo_only_artist_cannot_claim_the_full_band_fee():
    """First line of defence against collecting $400 and arriving alone."""
    gig = {"pay": 200, "pay_solo": 20000, "pay_full_band": 40000}
    solo = {"band_formats": "Solo"}
    assert gp.choices_for_artist(gig, solo) == ["Solo"]
    assert "Full Band" not in gp.choices_for_artist(gig, solo)


def test_a_full_band_only_artist_has_exactly_one_choice():
    """So booking stays one click for them — no picker is shown.

    10 of 27 artists at ship time were Full Band only; this is the case the
    whole feature exists for.
    """
    gig = {"pay": 200, "pay_solo": 20000, "pay_duo": 20000,
           "pay_trio": 30000, "pay_full_band": 40000}
    band = {"band_formats": "Full Band"}
    assert gp.choices_for_artist(gig, band) == ["Full Band"]


def test_a_flexible_artist_gets_the_whole_menu():
    gig = {"pay": 200, "pay_solo": 20000, "pay_trio": 30000, "pay_full_band": 40000}
    flex = {"band_formats": "Solo,Duo,Trio,Full Band"}
    assert gp.choices_for_artist(gig, flex) == ["Solo", "Trio", "Full Band"]


def test_an_artist_who_declared_nothing_is_not_locked_out():
    """`band_formats` was never required and was decorative until now.

    Reading a blank profile as "no lineups" would make those artists unable
    to book at all — a worse failure than trusting an incomplete profile.
    """
    gig = {"pay": 200, "pay_solo": 20000, "pay_full_band": 40000}
    assert gp.choices_for_artist(gig, {"band_formats": None}) == ["Solo", "Full Band"]
    assert gp.choices_for_artist(gig, {}) == ["Solo", "Full Band"]


def test_a_slots_own_formats_narrow_the_choice_on_a_flat_gig():
    """A multi-slot night can want a duo at 7 and a full band at 9."""
    gig = {"pay": 200, "band_formats": "Solo,Duo,Trio,Full Band"}
    slot = {"band_formats": "Full Band", "pay": 400}
    flex = {"band_formats": "Solo,Duo,Trio,Full Band"}
    assert gp.choices_for_artist(gig, flex, slot_row=slot) == ["Full Band"]


# ── what the artist is shown before booking ───────────────────────────────

def test_the_card_shows_the_best_rung_the_artist_qualifies_for():
    """The artist chooses what to bring, so showing the lowest would
    recreate exactly the bounce this feature exists to stop."""
    gig = {"pay": 200, "pay_solo": 20000, "pay_duo": 20000,
           "pay_trio": 30000, "pay_full_band": 40000}
    lineup, cents = gp.best_for(gig, {"band_formats": "Solo,Full Band"})
    assert (lineup, cents) == ("Full Band", 40000)


def test_the_card_shows_no_lineup_label_on_a_flat_gig():
    """So existing gigs render exactly as they do today."""
    lineup, cents = gp.best_for({"pay": 200}, {"band_formats": "Full Band"})
    assert lineup is None and cents == 20000


def test_the_anonymous_feed_publishes_a_range():
    """`/api/gigs/public` answers callers with no artist to resolve against,
    and a lone "$200" there recreates the bounce."""
    gig = {"pay": 200, "pay_solo": 20000, "pay_full_band": 40000}
    assert gp.published_range_cents(gig) == (20000, 40000)


def test_a_flat_gigs_range_is_a_single_figure():
    assert gp.published_range_cents({"pay": 300}) == (30000, 30000)


# ── string handling, the self-pay lesson ──────────────────────────────────

@pytest.mark.parametrize("stored", ["Full Band", "full band", "  FULL BAND  ",
                                    "full  band" .replace("  ", " ")])
def test_lineup_matching_trims_and_lowers(stored):
    """`TRIM` as well as `LOWER`. The self-pay check shipped with
    `.strip().lower()` in Python and a bare `LOWER()` in SQL, so a padded
    value read one way on the card and another in the modal."""
    assert gp.canonical_lineup(stored) == "Full Band"


def test_an_unknown_lineup_is_dropped_not_raised():
    """`band_formats` is free text in the schema; a typo should narrow what
    an artist is offered, never 500 a booking."""
    assert gp.parse_formats("Solo, Quintet, Full Band") == ["Solo", "Full Band"]
    assert gp.canonical_lineup("Quintet") is None


def test_lineups_are_ordered_small_to_large():
    """`best_for` and the rate card UI both rely on this order."""
    assert gp.LINEUPS == ("Solo", "Duo", "Trio", "Full Band")


# ── the venue rate card ───────────────────────────────────────────────────

def test_the_rate_card_round_trips(db):
    gp.set_rate_card(db, 77, [
        ("Live Band", "Solo", 20000),
        ("Live Band", "Duo", 20000),
        ("Live Band", "Trio", 30000),
        ("Live Band", "Full Band", 40000),
        ("DJ", None, 25000),
        ("Trivia Host", None, 15000),
    ])
    db.commit()
    card = gp.rate_card(db, 77)
    assert card["Live Band"]["Full Band"] == 40000
    assert card["Live Band"]["Solo"] == 20000
    assert card["DJ"][None] == 25000
    assert card["Trivia Host"][None] == 15000


def test_saving_the_card_again_replaces_rather_than_accumulates(db):
    """Clearing a lineup's price must actually stop it being offered, not
    leave a stale figure behind that no longer shows in the form."""
    gp.set_rate_card(db, 78, [("Live Band", "Solo", 20000),
                              ("Live Band", "Full Band", 40000)])
    db.commit()
    gp.set_rate_card(db, 78, [("Live Band", "Solo", 25000)])
    db.commit()
    card = gp.rate_card(db, 78)
    assert card["Live Band"] == {"Solo": 25000}, "the old Full Band row survived"


def test_a_single_fee_type_never_stores_a_lineup(db):
    """Only Live Band splits — that is why the card is 9 cells, not 24."""
    gp.set_rate_card(db, 79, [("DJ", "Full Band", 25000)])
    db.commit()
    assert gp.rate_card(db, 79)["DJ"] == {None: 25000}


def test_live_band_without_a_lineup_is_rejected(db):
    gp.set_rate_card(db, 80, [("Live Band", None, 30000)])
    db.commit()
    assert gp.rate_card(db, 80) == {}


# ── snapshotting onto a new gig ───────────────────────────────────────────

def test_a_new_live_band_gig_snapshots_the_card(db):
    gp.set_rate_card(db, 81, [("Live Band", "Solo", 20000),
                              ("Live Band", "Full Band", 40000)])
    db.commit()
    assert gp.ladder_for_new_gig(db, 81, "Live Band") == {
        "pay_solo": 20000, "pay_full_band": 40000}


def test_the_other_artist_types_get_no_ladder(db):
    gp.set_rate_card(db, 82, [("Live Band", "Solo", 20000), ("DJ", None, 25000)])
    db.commit()
    for at in ("DJ", "Comedian", "Trivia Host", "Open Mic MC", "Karaoke MC"):
        assert gp.ladder_for_new_gig(db, 82, at) == {}, at


def test_a_venue_with_no_card_keeps_posting_flat_gigs(db):
    """An untiered venue must be completely unaffected."""
    assert gp.ladder_for_new_gig(db, 83, "Live Band") == {}


def test_the_gig_does_not_read_the_card_after_creation(db):
    """The point of snapshotting: a venue raising its rate card must not
    re-price a gig artists are already looking at.

    Asserted structurally — `rate_card` is the only reader of
    venue_default_fees, and nothing in the resolve path calls it.
    """
    import inspect
    for fn in (gp.base_pay_cents, gp.best_for, gp.accepted_lineups,
               gp.choices_for_artist, gp.published_range_cents,
               gp.ladder_from_row):
        src = inspect.getsource(fn)
        assert "rate_card" not in src, (
            f"{fn.__name__} reads the venue rate card — a posted gig must "
            f"resolve from its own snapshot")
        assert "venue_default_fees" not in src, fn.__name__
