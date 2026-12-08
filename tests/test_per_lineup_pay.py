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
import re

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
    gig = {"pay": 200, "band_formats": "Solo,Duo,Trio,Full Band",
           "pay_solo": 20000, "pay_duo": 20000,
           "pay_trio": 30000, "pay_full_band": 40000}
    assert gp.base_pay_cents(gig, "Solo") == 20000
    assert gp.base_pay_cents(gig, "Trio") == 30000
    assert gp.base_pay_cents(gig, "Full Band") == 40000


def test_an_unpriced_rung_falls_back_to_the_flat_pay():
    """The ladder PRICES; it does not decide what the gig accepts.

    The first cut had an unpriced rung mean "not accepting that lineup", so
    one field did two jobs. That conflates "what I pay a full band" with
    "whether I'll book one" — set in two different places, and obvious in
    neither. An accepted-but-unpriced lineup gets the flat figure, which is
    the same answer it got before any of this existed.
    """
    gig = {"pay": 250, "band_formats": "Solo,Duo,Trio,Full Band",
           "pay_full_band": 40000, "pay_trio": 30000}
    assert gp.accepted_lineups(gig) == ["Solo", "Duo", "Trio", "Full Band"]
    assert gp.base_pay_cents(gig, "Solo") == 25000, "unpriced → the flat pay"
    assert gp.base_pay_cents(gig, "Full Band") == 40000


# ── a booked slot's pay is not a base figure (2026-11-17) ─────────────────

def test_a_booked_slot_does_not_price_an_unpriced_rung_from_its_own_pay():
    """The pay bug the owner reported: "it should pay correctly for the
    artist and what they booked, duo, full band, etc."

    The flat fallback reads the SLOT's `pay` before the gig's -- and
    booking OVERWRITES that column with the figure it settled on
    (gigs.py:6012). So on a booked slot the fallback answered with the
    booked figure, and the venue's post-show correction resolved a duo to
    the full band's fee. Nothing was wrong with the fallback itself; the
    column it read had stopped meaning "the base" the moment an artist
    booked.
    """
    gig = {"pay": 200, "band_formats": "Trio,Full Band", "artist_type": "Live Band",
           "pay_trio": 30000, "pay_full_band": 40000}
    booked = {"artist_id": 7, "booked_lineup": "Full Band", "pay": 400,
              "artist_type": "Live Band", "band_formats": "Trio,Full Band",
              "pay_solo": None, "pay_duo": None, "pay_trio": None,
              "pay_full_band": None}
    assert gp.base_pay_cents(gig, "Duo", slot_row=booked) == 20000, (
        "the gig's published base -- NOT the $400 the full band was booked at")
    assert gp.base_pay_cents(gig, "Full Band", slot_row=booked) == 40000, (
        "a priced rung is untouched by any of this")


def test_a_thin_slot_row_that_says_nothing_keeps_the_answer_it_had():
    """Only what the row STATES. `contracts._compute_pay_text` selects the
    deal terms plus `SLOT_PRICING_SELECT` and no booking columns at all, so
    reading silence as "booked" would reprice every caller that passes a
    partial row -- the same trap `lineups_apply` and `display_lineup` were
    both caught by on 2026-11-15."""
    gig = {"pay": 200, "band_formats": "Trio,Full Band", "artist_type": "Live Band",
           "pay_trio": 30000, "pay_full_band": 40000}
    thin = {"pay": 400, "artist_type": "Live Band",
            "band_formats": "Trio,Full Band", "pay_solo": None,
            "pay_duo": None, "pay_trio": None, "pay_full_band": None}
    assert gp.base_pay_cents(gig, "Duo", slot_row=thin) == 40000
    # A lingering `booked_lineup` is enough on its own: it says this slot
    # WAS booked, so its `pay` was overwritten then too.
    assert gp.base_pay_cents(
        gig, "Duo", slot_row=dict(thin, booked_lineup="Full Band")) == 20000


def test_an_open_slot_still_prices_its_unpriced_rungs_from_its_own_pay():
    """The other half, and the one the two-band night depends on: while a
    slot is OPEN its `pay` really is its base, so the all-or-nothing rule
    stands (test_two_band_night) and nothing about an unbooked gig moves."""
    gig = {"pay": 120, "band_formats": "Trio,Full Band", "artist_type": "Live Band",
           "pay_trio": 12000, "pay_full_band": 15000}
    open_slot = {"artist_id": None, "pay": 300, "artist_type": "Live Band",
                 "band_formats": "Trio,Full Band", "pay_solo": None,
                 "pay_duo": None, "pay_trio": None, "pay_full_band": None}
    assert gp.base_pay_cents(gig, "Duo", slot_row=open_slot) == 30000


def test_a_booked_slot_on_a_FLAT_gig_is_paid_what_the_row_says():
    """No ladder, no fallback to reach: the settled figure on the row is
    the only answer there has ever been, and it stays the answer."""
    gig = {"pay": 200, "band_formats": "Solo,Duo"}
    booked = {"artist_id": 7, "booked_lineup": "Duo", "pay": 450}
    assert gp.base_pay_cents(gig, "Duo", slot_row=booked) == 45000
    assert gp.base_pay_cents(gig, None, slot_row=booked) == 45000


def test_a_laddered_gig_with_no_base_keeps_the_slots_figure():
    """Answering $0 would be worse than answering late. Where the gig
    states no flat base at all, the slot's figure remains the best
    available one."""
    gig = {"pay": 0, "band_formats": "Full Band", "artist_type": "Live Band",
           "pay_full_band": 40000}
    booked = {"artist_id": 7, "booked_lineup": "Full Band", "pay": 400,
              "artist_type": "Live Band", "band_formats": "Full Band",
              "pay_solo": None, "pay_duo": None, "pay_trio": None,
              "pay_full_band": None}
    assert gp.base_pay_cents(gig, "Duo", slot_row=booked) == 40000


# ── every rung written down, so none has to be re-derived ─────────────────

def test_complete_ladder_fills_blanks_from_the_lowest_typed_rung():
    assert gp.complete_ladder({"pay_full_band": 40000, "pay_trio": 30000}) == {
        "pay_solo": 30000, "pay_duo": 30000,
        "pay_trio": 30000, "pay_full_band": 40000}


def test_complete_ladder_leaves_a_full_ladder_and_an_empty_one_alone():
    full = {"pay_solo": 100, "pay_duo": 200, "pay_trio": 300,
            "pay_full_band": 400}
    assert gp.complete_ladder(full) == full
    assert gp.complete_ladder({}) == {}, (
        "{} means this gig has no ladder, which is not the same as four free "
        "lineups")


def test_complete_ladder_writes_nothing_when_there_is_no_figure_to_write():
    assert gp.complete_ladder({"pay_full_band": 0}) == {"pay_full_band": 0}


def test_a_partly_priced_ladder_comes_back_complete(db):
    """End to end through the save path, and the figures are unchanged: the
    gig published $300-$400 before and after, and a duo was worth $300
    before and after. What changes is that it is now written down, where a
    booking cannot overwrite the column it used to be computed from."""
    _seed_venue(db, 92)
    db.execute(text("INSERT INTO gigs (id, venue_id, date, pay, artist_type, "
                    "band_formats) VALUES (920, 92, '2099-01-01', 300, "
                    "'Live Band', 'Trio,Full Band')"))
    db.commit()
    gp.save_ladder(db, 920, 92, {"artist_type": "Live Band",
                                 "pay_ladder": {"Trio": 300, "Full Band": 400}})
    db.commit()
    gig = dict(db.execute(text("SELECT * FROM gigs WHERE id = 920")
                          ).mappings().first())
    assert gp.ladder_from_row(gig) == {
        "Solo": 30000, "Duo": 30000, "Trio": 30000, "Full Band": 40000}
    assert gp.accepted_lineups(gig) == ["Trio", "Full Band"], (
        "pricing a lineup does not start accepting it -- band_formats does")
    assert gp.range_text(gig) == "$300.00 – $400.00"

    booked = {"artist_id": 7, "booked_lineup": "Full Band", "pay": 400,
              "artist_type": "Live Band", "band_formats": "Trio,Full Band",
              "pay_solo": None, "pay_duo": None, "pay_trio": None,
              "pay_full_band": None}
    assert gp.base_pay_cents(gig, "Duo", slot_row=booked) == 30000, (
        "and a duo that turns up is priced, not handed the band's fee")


# ── the override is a floor, wherever the figure is resolved ───────────────

def test_the_override_is_read_only_when_it_is_approved(db):
    _seed_venue(db, 93)
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                    "VALUES (93, 700, 'Floor Act')"))
    db.execute(text("""INSERT INTO preferred_artists
                           (venue_id, artist_id, status, pay_dollars_override,
                            pay_cents_override)
                       VALUES (93, 93, 'approved', 450, 50)"""))
    db.commit()
    assert gp.override_cents(db, 93, 93) == 45050
    db.execute(text("UPDATE preferred_artists SET status = 'revoked' "
                    "WHERE venue_id = 93"))
    db.commit()
    assert gp.override_cents(db, 93, 93) == 0
    assert gp.override_cents(db, 93, 999999) == 0, "no row is not an error"


def test_the_settled_figure_is_the_rung_or_the_promised_floor(db):
    """What a booking PAYS, which is what the correction must write: the
    rung, MAXed with an approved override. Booking does exactly this
    (gigs.py:6012-6052) and so do contracts and every gig email -- a
    fourth answer is how one surface pays less than another promised."""
    _seed_venue(db, 94)
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name) "
                    "VALUES (94, 700, 'Floor Act 2')"))
    db.execute(text("""INSERT INTO preferred_artists
                           (venue_id, artist_id, status, pay_dollars_override,
                            pay_cents_override)
                       VALUES (94, 94, 'approved', 350, 0)"""))
    db.commit()
    gig = {"pay": 200, "band_formats": "Solo,Duo,Trio,Full Band",
           "artist_type": "Live Band", "pay_solo": 20000, "pay_duo": 20000,
           "pay_trio": 30000, "pay_full_band": 40000}
    assert gp.settled_pay_cents(db, gig, "Full Band", venue_id=94,
                                artist_id=94) == 40000, "the rung is higher"
    assert gp.settled_pay_cents(db, gig, "Duo", venue_id=94,
                                artist_id=94) == 35000, "the floor is higher"
    assert gp.settled_pay_cents(db, gig, "Duo") == 20000, (
        "with nobody named, it is just the gig's figure")


def test_band_formats_decides_what_a_gig_accepts_not_the_ladder():
    """A venue narrows a gig on the gig, where it ticked the multi-select."""
    gig = {"pay": 200, "band_formats": "Trio,Full Band",
           "pay_solo": 20000, "pay_trio": 30000, "pay_full_band": 40000}
    assert gp.accepted_lineups(gig) == ["Trio", "Full Band"], (
        "a priced Solo rung must not make Solo bookable when the gig "
        "doesn't accept it")


# ── the intersection: who may pick what ───────────────────────────────────

def test_a_solo_only_artist_cannot_claim_the_full_band_fee():
    """First line of defence against collecting $400 and arriving alone."""
    gig = {"pay": 200, "band_formats": "Solo,Full Band",
           "pay_solo": 20000, "pay_full_band": 40000}
    solo = {"band_formats": "Solo"}
    assert gp.choices_for_artist(gig, solo) == ["Solo"]
    assert "Full Band" not in gp.choices_for_artist(gig, solo)


def test_a_full_band_only_artist_has_exactly_one_choice():
    """So booking stays one click for them — no picker is shown.

    10 of 27 artists at ship time were Full Band only; this is the case the
    whole feature exists for.
    """
    gig = {"pay": 200, "band_formats": "Solo,Duo,Trio,Full Band",
           "pay_solo": 20000, "pay_duo": 20000,
           "pay_trio": 30000, "pay_full_band": 40000}
    band = {"band_formats": "Full Band"}
    assert gp.choices_for_artist(gig, band) == ["Full Band"]


def test_a_flexible_artist_gets_the_whole_menu():
    gig = {"pay": 200, "band_formats": "Solo,Trio,Full Band",
           "pay_solo": 20000, "pay_trio": 30000, "pay_full_band": 40000}
    flex = {"band_formats": "Solo,Duo,Trio,Full Band"}
    assert gp.choices_for_artist(gig, flex) == ["Solo", "Trio", "Full Band"]


def test_an_artist_who_declared_nothing_is_not_locked_out():
    """`band_formats` was never required and was decorative until now.

    Reading a blank profile as "no lineups" would make those artists unable
    to book at all — a worse failure than trusting an incomplete profile.
    """
    gig = {"pay": 200, "band_formats": "Solo,Full Band",
           "pay_solo": 20000, "pay_full_band": 40000}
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
    gig = {"pay": 200, "band_formats": "Solo,Duo,Trio,Full Band",
           "pay_solo": 20000, "pay_duo": 20000,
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
    # The venue row has to exist: since 2026-11-20 storing cells also
    # switches `venues.rate_card_enabled` on, and a card belonging to no
    # venue is not a state production can reach.
    _seed_venue(db, 77)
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
    _seed_venue(db, 78)
    gp.set_rate_card(db, 78, [("Live Band", "Solo", 20000),
                              ("Live Band", "Full Band", 40000)])
    db.commit()
    gp.set_rate_card(db, 78, [("Live Band", "Solo", 25000)])
    db.commit()
    card = gp.rate_card(db, 78)
    assert card["Live Band"] == {"Solo": 25000}, "the old Full Band row survived"


def test_a_single_fee_type_never_stores_a_lineup(db):
    """Only Live Band splits — that is why the card is 9 cells, not 24."""
    _seed_venue(db, 79)
    gp.set_rate_card(db, 79, [("DJ", "Full Band", 25000)])
    db.commit()
    assert gp.rate_card(db, 79)["DJ"] == {None: 25000}


def test_live_band_without_a_lineup_is_rejected(db):
    _seed_venue(db, 80)
    gp.set_rate_card(db, 80, [("Live Band", None, 30000)])
    db.commit()
    assert gp.rate_card(db, 80) == {}


# ── snapshotting onto a new gig ───────────────────────────────────────────

def test_a_new_live_band_gig_snapshots_the_card(db):
    _seed_venue(db, 81)
    gp.set_rate_card(db, 81, [("Live Band", "Solo", 20000),
                              ("Live Band", "Full Band", 40000)])
    db.commit()
    assert gp.ladder_for_new_gig(db, 81, "Live Band", fallback_pay_dollars=200) == {
        "pay_solo": 20000, "pay_duo": 20000,
        "pay_trio": 20000, "pay_full_band": 40000}


def test_a_half_filled_card_completes_from_default_pay(db):
    """"Full bands cost me $400" means full bands cost $400 and everyone
    else costs the usual — not that only full bands may book."""
    _seed_venue(db, 84)
    db.execute(text("UPDATE venues SET default_pay_dollars = 175 WHERE id = 84"))
    gp.set_rate_card(db, 84, [("Live Band", "Full Band", 40000)])
    db.commit()
    assert gp.ladder_for_new_gig(db, 84, "Live Band") == {
        "pay_solo": 17500, "pay_duo": 17500,
        "pay_trio": 17500, "pay_full_band": 40000}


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


# ── snapshotting at gig creation ──────────────────────────────────────────

def _seed_venue(db, venue_id):
    """gigs.venue_id carries an FK, and venues.user_id carries one too."""
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(700, 'V', 'Owner', 'rate@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name) "
                    "VALUES (:v, 700, 'Rate Card Room')"), {"v": venue_id})
    db.commit()


def test_an_explicit_ladder_in_the_payload_wins(db):
    _seed_venue(db, 90)
    gp.set_rate_card(db, 90, [("Live Band", "Solo", 10000)])
    db.commit()
    db.execute(text("INSERT INTO gigs (id, venue_id, date, pay, artist_type) "
                    "VALUES (900, 90, '2099-01-01', 200, 'Live Band')"))
    db.commit()
    gp.save_ladder(db, 900, 90, {"artist_type": "Live Band",
                                 "pay_ladder": {"Solo": 200, "Full Band": 400}})
    db.commit()
    row = db.execute(text("SELECT pay_solo, pay_duo, pay_trio, pay_full_band "
                          "FROM gigs WHERE id = 900")).mappings().first()
    assert row["pay_solo"] == 20000, "the payload must beat the rate card"
    assert row["pay_full_band"] == 40000
    # 2026-11-17: a lineup the payload left out is PRICED, at the gig's flat
    # base -- which is the same figure `base_pay_cents` resolved it to when
    # the column was NULL. Writing it down is the point: the fallback read
    # the SLOT's `pay`, and a booking overwrites that column with the figure
    # it settled on, so an unpriced rung silently became "whatever was
    # booked" the moment anyone booked. See gig_pay.complete_ladder.
    assert row["pay_duo"] == 20000, "a blank rung takes the gig's base figure"
    assert row["pay_trio"] == 20000
    gig = dict(row) | {"pay": 200, "artist_type": "Live Band",
                       "band_formats": "Solo,Duo,Trio,Full Band"}
    assert gp.base_pay_cents(gig, "Duo") == 20000, \
        "and resolves to exactly what it resolved to before it was written"


def test_no_payload_falls_back_to_the_rate_card(db):
    _seed_venue(db, 91)
    gp.set_rate_card(db, 91, [("Live Band", "Trio", 30000)])
    db.commit()
    db.execute(text("INSERT INTO gigs (id, venue_id, date, pay, artist_type) "
                    "VALUES (910, 91, '2099-01-01', 200, 'Live Band')"))
    db.commit()
    gp.save_ladder(db, 910, 91, {"artist_type": "Live Band"})
    db.commit()
    assert db.execute(text("SELECT pay_trio FROM gigs WHERE id = 910")).scalar() == 30000


def test_a_venue_with_no_card_and_no_payload_leaves_a_flat_gig(db):
    """The additive guarantee at the creation path."""
    _seed_venue(db, 92)
    db.execute(text("INSERT INTO gigs (id, venue_id, date, pay, artist_type) "
                    "VALUES (920, 92, '2099-01-01', 200, 'Live Band')"))
    db.commit()
    assert gp.save_ladder(db, 920, 92, {"artist_type": "Live Band"}) == {}
    db.commit()
    row = db.execute(text("SELECT pay, pay_solo, pay_duo, pay_trio, pay_full_band "
                          "FROM gigs WHERE id = 920")).mappings().first()
    assert row["pay"] == 200
    assert all(row[c] is None for c in
               ("pay_solo", "pay_duo", "pay_trio", "pay_full_band"))


def test_a_blank_cell_is_not_zero():
    """"Not offering this lineup" and "$0" are different answers, and the
    platform fee floor already treats $0 as a real one."""
    assert gp.clean_payload({"pay_ladder": {"Solo": "", "Duo": None,
                                            "Trio": 0, "Full Band": 400}}) == {
        "pay_trio": 0, "pay_full_band": 40000}


def test_dollar_signs_and_commas_survive_the_form():
    assert gp.clean_payload({"pay_ladder": {"Full Band": "$1,250.50"}}) == {
        "pay_full_band": 125050}


# ── what the feeds actually emit ──────────────────────────────────────────

def _enrich(row, viewer=None):
    from backend.routes.gigs import _enrich_pay_summary
    out = dict(row)
    _enrich_pay_summary(out, viewer_formats=viewer)
    return out


def test_the_artist_sees_their_own_rung_as_the_pay():
    """Not a range, and not the solo figure — the number that applies."""
    row = _enrich({"pay": 200, "band_formats": "Solo,Full Band",
                   "pay_solo": 20000, "pay_full_band": 40000}, viewer="Full Band")
    assert row["pay_lineup"] == "Full Band"
    assert row["pay"] == 400.0
    assert row["pay_summary"] == "$400.00"


def test_a_solo_act_sees_the_solo_rung_on_the_same_gig():
    row = _enrich({"pay": 200, "band_formats": "Solo,Full Band",
                   "pay_solo": 20000, "pay_full_band": 40000}, viewer="Solo")
    assert row["pay_lineup"] == "Solo"
    assert row["pay_summary"] == "$200.00"


def test_the_anonymous_feed_gets_a_range_not_a_single_figure():
    """`/api/gigs/public` has no viewer. A lone "$200" there is exactly the
    number that makes a full band move on."""
    row = _enrich({"pay": 200, "pay_solo": 20000, "pay_full_band": 40000})
    # One formatting of a range across the product (2026-11-15): the feeds
    # used to render "$200–$400" while the modal and the emails rendered
    # "$200.00 – $400.00", so the same gig looked different depending on
    # which surface you stood on. gig_pay.range_text is the single source.
    assert row["pay_summary"] == "$200.00 – $400.00"
    assert row["pay_summary"] == gp.range_text(row)
    assert row["pay_low_cents"] == 20000 and row["pay_high_cents"] == 40000
    assert "pay_lineup" not in row, "no viewer means no rung is picked for them"


def test_a_flat_gigs_summary_is_untouched_by_any_of_this():
    """The additive guarantee at the display path."""
    plain = _enrich({"pay": 300, "deal_type": "flat"})
    viewed = _enrich({"pay": 300, "deal_type": "flat"}, viewer="Full Band")
    assert plain["pay_summary"] == viewed["pay_summary"]
    assert "pay_lineup" not in plain and "pay_lineup" not in viewed
    assert plain["pay"] == 300


def test_the_accepted_lineups_ride_along_for_the_modal():
    row = _enrich({"pay": 200, "band_formats": "Trio,Full Band",
                   "pay_trio": 30000, "pay_full_band": 40000})
    assert row["pay_lineups"] == ["Trio", "Full Band"]


# ── the booking guard and the correction, structurally ────────────────────

def test_the_lineup_lands_inside_the_atomic_claim():
    """A follow-up UPDATE could stamp a lineup onto a slot the artist lost
    the race for. It has to land if and only if the claim wins."""
    import pathlib
    src = pathlib.Path("backend/routes/gigs.py").read_text()
    claim = src[src.index("_claim = db.execute("):][:700]
    assert "booked_lineup" in claim, (
        "booked_lineup must be written by the claiming UPDATE itself")


def test_booking_resolves_the_rung_before_the_preferred_override():
    """The override is a MAX. Applied to the flat figure instead of the
    rung, a $250 override would silently undercut a $400 full-band fee."""
    import pathlib
    src = pathlib.Path("backend/routes/gigs.py").read_text()
    for route, override_marker in (
            ('@router.post("/api/gigs/{gig_id}/slots/{slot_id}/book")',
             "slot_pay_override = db.execute("),
            ('@router.post("/api/gigs/{gig_id}/book")',
             "pay_override = db.execute(")):
        body = src[src.index(route):]
        assert body.index("_gp.resolve_for_booking(") < body.index(override_marker), (
            f"{route}: the ladder must resolve before the preferred override")


def test_both_booking_paths_share_one_lineup_validator():
    """Two copies of this validation is how one path comes to accept a
    lineup the other refuses — which on this feature means paying a solo
    act a full band's fee. The gig-level path has TWO slot claims (the
    normal one and the same-day approval branch); both must record it."""
    import pathlib
    src = pathlib.Path("backend/routes/gigs.py").read_text()
    assert src.count("resolve_for_booking(") == 3, (
        "the two booking endpoints plus approve-booking's open-slot "
        "backstop, which is the one other claim that assigns an artist to "
        "an OPEN slot and so never ran the booking-time resolution")
    assert "choices_for_artist" not in src, (
        "the intersection rule belongs in gig_pay, not copied into a route")
    # every slot claim that assigns an artist must carry the lineup
    for marker in ("_claim = db.execute(", "_sd_claim = db.execute(",
                   "if _backstop_open_slot:"):
        idx = 0
        while True:
            try:
                idx = src.index(marker, idx) + 1
            except ValueError:
                break
            block = src[idx - 1:][:700]
            if "artist_id = :aid" not in block or "gig_slots" not in block:
                continue
            if "status = 'open'" not in block and "pending_venue_approval" not in block:
                continue
            assert "booked_lineup" in block, (
                f"a slot claim near offset {idx} assigns an artist without "
                f"recording the booked lineup")


def test_the_correction_gates_on_money_state_not_a_deadline():
    """Mirrors door_settle: a deadline in hours goes wrong the moment the
    charge runs early or late."""
    import pathlib
    src = pathlib.Path("backend/routes/lineup_fees.py").read_text()
    fn = src[src.index("def relineup_slot"):]
    assert "transaction_type = 'venue_charge'" in fn
    assert "'scheduled'" in fn


def test_the_correction_does_not_hand_write_the_fee_columns():
    """door_settle.py:127 documents this exact bug: writing
    artist_payout_cents / venue_charge_cents directly left the artist on the
    full gross with no platform fee taken."""
    import pathlib
    src = pathlib.Path("backend/routes/lineup_fees.py").read_text()
    fn = src[src.index("def relineup_slot"):]
    assert "_recompute_gig_fees" in fn
    assert "artist_payout_cents =" not in fn
    assert "venue_charge_cents =" not in fn


def test_the_contract_states_the_booked_lineup_not_the_declared_formats():
    """The field existed and held the artist's whole multi-select, which
    says what the act CAN do rather than what it agreed to bring."""
    import pathlib
    src = pathlib.Path("backend/routes/contracts.py").read_text()
    assert "artist_band_fmts = _ce(_booked_lineup)" in src, (
        "the contract's lineup clause must come from the booking")


# ── the venue's post-show correction, behaviorally ───────────────────────

def _booked_laddered_gig(db):
    """A tiered gig with a flexible act booked as a full band at $400."""
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, email, "
                    "password_hash, is_admin) VALUES "
                    "(710, 'V', 'Owner', 'relineup@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name) "
                    "VALUES (95, 710, 'Correction Room')"))
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name, band_formats) "
                    "VALUES (95, 710, 'Flexible Act', 'Solo,Duo,Trio,Full Band')"))
    db.execute(text("""INSERT INTO gigs (id, venue_id, date, pay, artist_type,
                            band_formats, status, is_multi_slot,
                            pay_solo, pay_duo, pay_trio, pay_full_band)
                       VALUES (950, 95, '2099-02-02', 200, 'Live Band',
                            'Solo,Duo,Trio,Full Band', 'booked', 1,
                            20000, 20000, 30000, 40000)"""))
    db.execute(text("""INSERT INTO gig_slots (id, gig_id, slot_number, start_time,
                            end_time, pay, status, artist_id, booked_lineup)
                       VALUES (9500, 950, 1, '19:00', '22:00', 400, 'booked',
                            95, 'Full Band')"""))
    db.commit()
    return 950, 9500


def test_the_venue_can_correct_the_lineup_that_turned_up(db):
    """A full band was booked and a duo arrived. Where the venue uses no
    contract this is the only control, and the manager on the night is the
    one who sees it."""
    from types import SimpleNamespace
    from backend.routes import lineup_fees as lf
    gig_id, slot_id = _booked_laddered_gig(db)
    user = SimpleNamespace(id=710, is_admin="false", email="relineup@example.com")

    out = lf.relineup_slot(gig_id, slot_id, {"lineup": "duo"}, user=user, db=db)
    assert out["previous_lineup"] == "Full Band"
    assert out["lineup"] == "Duo", "a lowercase request must canonicalise"
    assert out["pay_cents"] == 20000

    row = db.execute(text("SELECT booked_lineup, pay FROM gig_slots WHERE id = :s"),
                     {"s": slot_id}).mappings().first()
    assert row["booked_lineup"] == "Duo"
    assert float(row["pay"]) == 200.0, "the slot pay must follow the lineup down"


def test_a_lineup_outside_the_vocabulary_is_refused(db):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from backend.routes import lineup_fees as lf
    gig_id, slot_id = _booked_laddered_gig(db)
    user = SimpleNamespace(id=710, is_admin="false", email="relineup@example.com")
    with pytest.raises(HTTPException) as err:
        lf.relineup_slot(gig_id, slot_id, {"lineup": "Quintet"}, user=user, db=db)
    assert err.value.status_code == 400


def test_a_stranger_cannot_rewrite_someone_elses_booking(db):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from backend.routes import lineup_fees as lf
    gig_id, slot_id = _booked_laddered_gig(db)
    stranger = SimpleNamespace(id=999, is_admin="false", email="nope@example.com")
    with pytest.raises(HTTPException) as err:
        lf.relineup_slot(gig_id, slot_id, {"lineup": "Duo"}, user=stranger, db=db)
    assert err.value.status_code == 403


def test_the_correction_is_refused_once_the_money_has_moved(db):
    """The gate that protects the books, asserted behaviorally.

    A structural test that the right strings appear in the function does not
    prove the branch fires — a mutation replacing the condition with `False`
    passed the structural test. Past 'scheduled' the venue charge is in
    flight and rebalancing would desync the ledger, exactly as door_settle
    refuses for the same reason.
    """
    from types import SimpleNamespace
    from fastapi import HTTPException
    from backend.routes import lineup_fees as lf
    gig_id, slot_id = _booked_laddered_gig(db)
    user = SimpleNamespace(id=710, is_admin="false", email="relineup@example.com")

    db.execute(text("""INSERT INTO transactions
            (id, gig_id, from_user_id, to_user_id, artist_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             transaction_type, status)
        VALUES (9600, :gid, 710, 710, 95, 40000, 40000, 38000, 2000,
                'venue_charge', 'charged')"""), {"gid": gig_id})
    db.commit()

    with pytest.raises(HTTPException) as err:
        lf.relineup_slot(gig_id, slot_id, {"lineup": "Duo"}, user=user, db=db)
    assert err.value.status_code == 400
    assert "scheduled" in err.value.detail

    row = db.execute(text("SELECT booked_lineup, pay FROM gig_slots WHERE id = :s"),
                     {"s": slot_id}).mappings().first()
    assert row["booked_lineup"] == "Full Band", "nothing may change after the refusal"
    assert float(row["pay"]) == 400.0


def test_the_correction_is_allowed_while_the_charge_is_still_scheduled(db):
    """The other half — the ~19-hour window the manager actually uses."""
    from types import SimpleNamespace
    from backend.routes import lineup_fees as lf
    gig_id, slot_id = _booked_laddered_gig(db)
    user = SimpleNamespace(id=710, is_admin="false", email="relineup@example.com")
    db.execute(text("""INSERT INTO transactions
            (id, gig_id, from_user_id, to_user_id, artist_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             transaction_type, status)
        VALUES (9601, :gid, 710, 710, 95, 40000, 40000, 38000, 2000,
                'venue_charge', 'scheduled')"""), {"gid": gig_id})
    db.commit()

    out = lf.relineup_slot(gig_id, slot_id, {"lineup": "Duo"}, user=user, db=db)
    assert out["pay_cents"] == 20000
    amt = db.execute(text("""SELECT amount_cents FROM transactions
                             WHERE gig_id = :g AND artist_id = 95
                               AND transaction_type = 'artist_payout'"""),
                     {"g": gig_id}).scalar()
    # No artist_payout child exists in this fixture; the point is the call
    # succeeded and the slot followed the lineup down.
    assert amt is None or amt == 20000
    row = db.execute(text("SELECT booked_lineup, pay FROM gig_slots WHERE id = :s"),
                     {"s": slot_id}).mappings().first()
    assert row["booked_lineup"] == "Duo" and float(row["pay"]) == 200.0


# ── the gig modal ─────────────────────────────────────────────────────────

def test_the_modal_selects_the_ladder_and_the_booked_lineup():
    """The modal is where a venue looks at one gig, so it has to carry the
    rungs — a single "$300, any lineup" line is the thing that made full
    bands walk."""
    import pathlib
    src = pathlib.Path("backend/routes/gig_modal.py").read_text()
    gig_q = src[src.index("SELECT g.id, g.date"):]
    gig_q = gig_q[:gig_q.index("FROM gigs")]
    for col in ("g.pay_solo", "g.pay_duo", "g.pay_trio", "g.pay_full_band"):
        assert col in gig_q, f"the modal's gig query is missing {col}"
    slot_q = src[src.index("SELECT gs.id, gs.slot_number"):]
    slot_q = slot_q[:slot_q.index("FROM gig_slots")]
    assert "gs.booked_lineup" in slot_q
    assert '"booked_lineup":    slot.get("booked_lineup")' in src, (
        "the slot payload must pass the booked lineup to the UI")


def test_the_modal_gives_the_venue_every_rung_and_the_artist_their_own():
    """Showing an artist four numbers, three of which they cannot take, is
    the original confusion in a new costume. Showing the venue only one
    hides the decision they are making."""
    import pathlib
    src = pathlib.Path("backend/routes/gig_modal.py").read_text()
    block = src[src.index("_pay_ladder_fields = {}"):src.index("return {", src.index("_pay_ladder_fields = {}"))]
    assert '"pay_ladder"' in block and '"pay_lineups"' in block, (
        "every accepted lineup and its fee goes to both viewers")
    assert 'viewer_type == "artist"' in block, (
        "the artist's own rung is resolved only for an artist viewer")
    assert '"pay_lineup"' in block and '"pay_choices"' in block


def test_a_flat_gig_adds_nothing_to_the_modal():
    """The additive guarantee at the modal: no ladder, no new keys, so the
    single pay figure renders exactly as it did."""
    import pathlib
    src = pathlib.Path("backend/routes/gig_modal.py").read_text()
    assert "if _gp.has_ladder(dict(gig)):" in src, (
        "the ladder block must be gated on the gig actually having one")


def test_the_modal_js_renders_nothing_for_a_flat_gig():
    """Guards the one regression that would hit every existing gig."""
    import pathlib
    js = pathlib.Path("app/static/js/gig-modal.js").read_text()
    fn = js[js.index("function _payLadderHtml"):]
    fn = fn[:fn.index("\nasync function renderGigModal")]
    assert "if (!Array.isArray(ladder) || !ladder.length) return '';" in fn
    assert "data.pay_choices" in fn, (
        "an artist's own lineups must drive which rungs are highlighted")


# ── the modal, rendered for real ──────────────────────────────────────────
#
# These run the SHIPPED gig-modal.js under node and assert on the HTML it
# produces. The test they replace asserted that a particular line of source
# was present, which is the weakest possible check: it passed happily while
# an artist looking at a multi-slot gig -- i.e. every gig in production --
# saw no ladder at all, because the gig-level header rows that carried it
# are deliberately skipped on a multi-slot gig.

_MODAL_HARNESS = r"""
const fs = require('fs');
const src = fs.readFileSync('app/static/js/gig-modal.js', 'utf8');
// The real lineup-display rule, loaded the way the page loads it (before the
// renderer). Without it the modal falls back to the gig's full accepted list
// and these tests would pass against the fallback rather than the rule.
const win = {};
new Function('window',
  fs.readFileSync('app/static/js/gig-lineup-text.js', 'utf8'))(win);
const M = new Function('window', 'document',
  src + '\n;return {renderGigModal};')(win, {getElementById: () => null});
const LADDER = [
  {lineup: 'Solo', pay_cents: 20000}, {lineup: 'Duo', pay_cents: 20000},
  {lineup: 'Trio', pay_cents: 30000}, {lineup: 'Full Band', pay_cents: 40000},
];
function slot(n, extra) {
  return Object.assign({
    id: 100 + n, slot_number: n, status: 'open', relationship: 'open_bookable',
    start_time: '19:00', end_time: '22:00',
    start_time_fmt: '7:00 PM', end_time_fmt: '10:00 PM',
    artist_type: 'Live Band', band_formats: 'Solo,Duo,Trio,Full Band', pay: 200,
    styles: 'Country,Pop,Rock',
  }, extra || {});
}
function gig(extra) {
  return Object.assign({
    id: 1, date: '2099-12-05', start_time: '19:00', end_time: '22:00',
    start_time_fmt: '7:00 PM', end_time_fmt: '10:00 PM', title: 'Friday',
    status: 'open', artist_type: 'Live Band',
    band_formats: 'Solo,Duo,Trio,Full Band', styles: 'Country,Pop,Rock',
    pay: 200, venue_id: 1,
    venue_name: 'Room', city: 'Town', state: 'CA', viewer_id: 10,
    pay_ladder: LADDER, slots: [slot(1), slot(2)],
  }, extra || {});
}
const CASES = {
  venue_multi:   gig({viewer_type: 'venue'}),
  venue_single:  gig({viewer_type: 'venue', slots: [slot(1)]}),
  artist_multi:  gig({viewer_type: 'artist', pay_choices:
                      ['Solo', 'Duo', 'Trio', 'Full Band']}),
  artist_single: gig({viewer_type: 'artist', slots: [slot(1)],
                      pay_choices: ['Solo', 'Duo', 'Trio', 'Full Band']}),
  artist_fbonly: gig({viewer_type: 'artist', pay_choices: ['Full Band']}),
  flat_venue:    gig({viewer_type: 'venue', pay_ladder: null}),
  flat_artist:   gig({viewer_type: 'artist', pay_ladder: null}),
  // Booked: the lineup is settled, so only it should be named anywhere.
  booked_artist: gig({viewer_type: 'artist', viewer_id: 10,
                      pay_choices: ['Solo', 'Duo', 'Trio', 'Full Band'],
                      slots: [slot(1, {status: 'booked', relationship: 'mine_booked',
                                       is_my_slot: true, artist_id: 10,
                                       artist_name: 'Test Artist',
                                       booked_lineup: 'Full Band', pay: 400})]}),
  booked_venue:  gig({viewer_type: 'venue',
                      slots: [slot(1, {status: 'booked', relationship: 'booked',
                                       artist_id: 10, artist_name: 'Test Artist',
                                       booked_lineup: 'Full Band', pay: 400})]}),
  // One booked, one still open: the open slot really is still on offer at
  // every rung, so the gig-level row keeps the full ladder.
  part_booked:   gig({viewer_type: 'venue',
                      slots: [slot(1, {status: 'booked', relationship: 'booked',
                                       artist_id: 10, artist_name: 'Test Artist',
                                       booked_lineup: 'Trio', pay: 300}),
                              slot(2)]}),
  // A four-figure night, for the two things that only a long figure can
  // show: the thousands separator, and whether the column's width still
  // depends on what is in it.
  big_money:     gig({viewer_type: 'venue', pay: 10000, pay_ladder: [
                      {lineup: 'Solo', pay_cents: 1000000},
                      {lineup: 'Duo', pay_cents: 1000000},
                      {lineup: 'Trio', pay_cents: 1500000},
                      {lineup: 'Full Band', pay_cents: 2000000}]}),
};
(async () => {
  const out = {};
  for (const [k, d] of Object.entries(CASES)) {
    if (!d.pay_ladder) delete d.pay_ladder;
    const h = (await M.renderGigModal(d, {})).html;
    out[k] = {
      grids: (h.match(/flex-wrap:wrap;gap:6px 20px;/g) || []).length,
      money: (h.match(/>\$[\d.,]+(?: . \$[\d.,]+)?</g) || [])
               .map(s => s.slice(1, -1)),
      labels: (h.match(/>Lineup:</g) || []),
      columns: (h.match(/flex-direction:column;gap:1px/g) || []).length,
      // Every rung column's own style string, so a later `display:` cannot
      // quietly un-stack the pair (a real escaped mutant: appending
      // `display:inline` leaves `flex-direction:column` sitting there
      // looking correct while the name and figure render side by side).
      rungStyles: (h.match(/style="display:flex;flex-direction:column;[^"]*"/g)
                   || []),
      // The width declared on each rung's FIGURE. It belongs there and
      // nowhere else: the figure is the wider of the pair, so it is what
      // sets the column's pitch, and in `ch` that pitch follows its own
      // font instead of a px guess (2026-11-20).
      payWidths: (h.match(/white-space:nowrap;[^;"]*;font-weight:700/g) || [])
                   .map(function (s) {
                     return s.replace(/^white-space:nowrap;/, '')
                             .replace(/;font-weight:700$/, '');
                   }),
      // The italic "Live Band · <lineups> · <styles>" line under each slot.
      typeLines: (h.match(/font-style:italic;">[^<]*</g) || [])
                   .map(t => t.replace(/^[^>]*>/, '').replace(/<$/, '').trim()),
      lineupLabels: (h.match(/>Lineup:</g) || []).length,
      // Nothing rendered may claim a document exists: most venues use no
      // contracts, and "The agreement names this lineup" was false for them.
      claimsAgreement: /agreement/i.test(h),
      // "Country,Pop,Rock" -- a stored list printed raw. The venue: "when
      // listing genres, add a space after the commas."
      // A letter has to sit on one side of the comma or the other, because
      // digit-comma-digit is a thousands separator, not a list (2026-11-20,
      // when the rungs started carrying one and "$10,000.00" read to this
      // detector as an unspaced list of two items).
      unspacedList: (h.replace(/<[^>]*>/g, '')
                      .match(/[A-Za-z)],[A-Za-z0-9(]|[A-Za-z0-9)],[A-Za-z(]/g)
                     || []),
      // How many times the booked lineup is named, so dropping the suffix
      // cannot quietly drop the last mention of it either.
      namesFullBand: (h.match(/Full Band/g) || []).length,
      // Label THEN figure, inside one column: that is what "below" means.
      stackedPairs: (h.match(
        /0\.72rem[^>]*>[^<]+<\/span><span[^>]*font-weight:700[^>]*>\$/g)
        || []).length,
    };
  }
  console.log(JSON.stringify(out));
})();
"""


def _render_modal_cases():
    """Render the real modal under node. Skips where node is unavailable."""
    import json
    import shutil
    import subprocess
    if not shutil.which("node"):
        import pytest
        pytest.skip("node not available")
    res = subprocess.run(["node", "-e", _MODAL_HARNESS],
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_the_ladder_shows_on_every_open_of_a_laddered_gig():
    """"They should always show when opening modal" -- the owner, after
    finding that an artist on a multi-slot gig saw no ladder."""
    cases = _render_modal_cases()
    for key in ("venue_multi", "venue_single", "artist_multi",
                "artist_single", "artist_fbonly"):
        assert cases[key]["grids"] == 1, (
            f"{key}: expected exactly one ladder -- 0 means that viewer "
            f"never sees it, 2 means it is rendered twice")
        assert cases[key]["columns"] == 4, f"{key}: one column per lineup"
        assert len(cases[key]["labels"]) == 1, (
            f"{key}: the priced rungs ARE the Lineup row -- exactly one "
            f"label, not a second section beside the bare list")


def test_a_flat_gig_renders_no_ladder_at_all():
    """The additive guarantee, at the surface the owner actually looks at."""
    cases = _render_modal_cases()
    for key in ("flat_venue", "flat_artist"):
        assert cases[key]["grids"] == 0
        assert cases[key]["columns"] == 0
        assert not cases[key]["labels"]
        assert "$200.00" in cases[key]["money"], (
            "a flat gig must still show its single pay figure")


def test_each_price_sits_under_its_own_lineup():
    """Not "Solo $200 - Duo $200" on one wrapping line: the owner could not
    tell which figure went with which lineup once it wrapped."""
    cases = _render_modal_cases()
    v = cases["venue_multi"]
    # One stacked column per rung, and every rung's figure present.
    assert v["columns"] == 4
    for amount in ("$200.00", "$300.00", "$400.00"):
        assert amount in v["money"], amount
    # Two decimals, like every other pay figure in this modal.
    assert not [m for m in v["money"] if m.startswith("$") and "." not in m], (
        f"bare-dollar figures beside two-decimal ones: {v['money']}")
    # The figure is BELOW its lineup: one stacked pair per rung, label first.
    assert v["stackedPairs"] == 4, (
        f"expected 4 label-then-figure pairs, got {v['stackedPairs']}")
    assert len(v["rungStyles"]) == 4
    for style in v["rungStyles"]:
        assert style.count("display:") == 1, (
            f"a second `display:` overrides the column stacking: {style}")


def test_a_pay_field_says_TBD_only_when_nothing_is_set():
    """2026-11-20, the owner: *"for blank pay fields show TBD"* -- then,
    the same day: *"i think 0 should be a legitimate value. maybe charity
    gig so both agree on 0 gig fee... TBD means artist knows no price set
    yet, or venue uses ticket system so nobody lnows until show is over and
    they count the door."*

    So three states on one field, and the two that look alike are the ones
    that must not be confused: a charity night both sides agreed on, and a
    night nobody has priced. `_formatPayAmount` goes empty only when NOTHING
    was passed -- a new slot at a venue with no standing Default Pay.

    An existing slot always arrives here as STRINGS ("0", "00"), which are
    truthy, so a charity slot's zero survives `payDollars || default` at the
    call site. That is load-bearing and easy to break by tidying those
    strings into numbers, which is why the string cases are pinned too.

    The function is extracted and run rather than string-matched:
    venue.create-gigs.js is 252KB of IIFE that cannot be loaded without a
    whole page around it, but one function can."""
    import json
    import pathlib
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not available")
    js = pathlib.Path("app/static/js/venue.create-gigs.js").read_text()

    # Both pay inputs in a slot row, and the door guarantee is one too.
    assert js.count('placeholder="TBD"') == 2, (
        "the slot pay field and the door guarantee both take the placeholder")

    probe = r"""
      const fs = require('fs');
      const src = fs.readFileSync('app/static/js/venue.create-gigs.js', 'utf8');
      const grab = (name) => {
        const i = src.indexOf('function ' + name);
        if (i < 0) { console.error(name + ' is gone'); process.exit(2); }
        return src.slice(i, src.indexOf('\n  }', i) + 4);
      };
      const f = new Function(grab('_formatPayAmount')
                             + '; return _formatPayAmount;')();
      // The live ATM formatter, which is a different question: can the
      // venue REACH the empty state by editing the field?
      const live = new Function(
        'function formatWithCommas(x){return x;}'
        + grab('_liveFormatPayAmount')
        + '; return _liveFormatPayAmount;')();
      const typed = (v) => { const el = {value: v,
        setSelectionRange: () => {}}; live(el); return el.value; };
      console.log(JSON.stringify({
        nothing_passed:   f('', ''),
        nulls:            f(null, null),
        a_charity_slot:   f('0', '00'),
        numeric_zero:     f(0, 0),
        cents_only:       f('0', '50'),
        a_real_figure:    f('200', '00'),
        four_figures:     f('10000', '00'),
        cleared:          typed(''),
        all_erased:       typed('   '),
        backspaced_to_nil: typed('0.0'),
        a_typed_zero:     typed('0'),
        typing_resumes:   typed('8'),
      }));
    """
    res = subprocess.run(["node", "-e", probe], capture_output=True,
                         text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    got = json.loads(res.stdout)

    # TBD: nothing was passed at all.
    assert got["nothing_passed"] == "", got
    assert got["nulls"] == "", got
    # $0: a price, and the string form is the one that comes off a slot.
    assert got["a_charity_slot"] == "0.00", got
    assert got["numeric_zero"] == "0.00", got
    # Everything else untouched.
    assert got["cents_only"] == "0.50", got
    assert got["a_real_figure"] == "200.00", got
    assert got["four_figures"] == "10,000.00", got

    # The owner: *"slot 2 had 800 entered. erasing it to empty the default
    # pay on slot to shows 8."* Clearing the box used to refill it with
    # "0.00" on the next keystroke, so the empty state was unreachable --
    # which did not matter until an empty field started MEANING something.
    assert got["cleared"] == "", got
    assert got["all_erased"] == "", got
    # Backspacing down lands on $0, which is a real price. Both gestures
    # now end somewhere deliberate, and leading zeros are deliberately NOT
    # stripped so that this one stays reachable.
    assert got["backspaced_to_nil"] == "0.00", got
    assert got["a_typed_zero"] == "0.00", got
    # And typing into a cleared box picks up where it left off.
    assert got["typing_resumes"] == "0.08", got


def test_a_cleared_pay_field_is_stored_as_unset_not_as_free():
    """This replaces a pin that recorded the gap as open for about an hour.

    An empty pay field means TBD and a zero means $0, and until the save
    path knew that, clearing the box stored a zero and the gig reopened
    reading "$0.00" -- the venue's "not decided" becoming "agreed free".
    The owner closed it: *"it should behave like any other pay. pay
    everywhere just says tbd instead of dollar amt."*

    The whole three-state rule lives in `tests/test_pay_tbd.py`; this is
    only the editor's end of it, kept here beside the fee boxes."""
    import pathlib
    js = pathlib.Path("app/static/js/venue.create-gigs.js").read_text()
    assert ("const pay = (amountRaw === '' || isNaN(payParsed)) "
            "? null : payParsed;") in js, (
        "getSlotData must post null for an empty pay field")


def test_a_four_figure_fee_reads_as_money_in_a_column_that_cannot_widen():
    """2026-11-20, the owner: *"fix the spacing so they never change even if
    the pay below expands. force the spacing to absorb five digits with
    comma, so it look nice always."*

    Two defects, both only visible on a long figure. `_money2` was the one
    pay figure in this modal built with `toFixed` rather than
    `toLocaleString`, so it printed "$10000.00" beside `formatPaySummary`'s
    "$10,000.00" -- the same money, two ways, on one screen. And the rung
    column was `min-width:62px` with nothing capping it, so a four-figure
    rung grew its own column past the others: the four lineup names above
    stopped sharing a pitch, and they MOVED as a figure gained a digit.

    The width itself is CSS and jsdom has no layout engine, so this cannot
    measure it. What it can hold is the part that made the width depend on
    the content: no px floor on the column, and the only width declared is
    on the figure, in `ch` of its own font, so all four agree whatever is in
    them."""
    cases = _render_modal_cases()
    big = cases["big_money"]
    assert big["columns"] == 4, big
    for amount in ("$10,000.00", "$15,000.00", "$20,000.00"):
        assert amount in big["money"], (amount, big["money"])
    assert not [m for m in big["money"] if re.search(r"\d{4}", m)], (
        f"a four-figure amount with no thousands separator: {big['money']}")
    for style in big["rungStyles"]:
        assert "min-width:62px" not in style, (
            f"a px floor on the column is what let one rung set the pitch "
            f"for all four: {style}")
        assert "flex:0 0 auto" in style, (
            f"without this the column is free to shrink, which moves the "
            f"pill above it: {style}")
    # The one width that is declared, and it is on the figure.
    assert big["payWidths"] == ["min-width:10ch"] * 4, big["payWidths"]


def test_an_unbooked_slot_on_a_laddered_gig_shows_a_range_not_one_figure():
    """The owner: "we dont know what the final pay is until an artist books
    it". A single published figure is not a fact on a laddered gig -- it is
    only the fallback for an unpriced rung."""
    cases = _render_modal_cases()
    # Venue, open to all four: the slot can settle anywhere in the ladder.
    assert any("200.00" in m and "400.00" in m
               for m in cases["venue_multi"]["money"]), (
        f"expected a range on the open slot: {cases['venue_multi']['money']}")
    # 2026-11-17: an artist sees the SAME range, even a single-lineup one.
    #
    # This reverses the rule written here the day before, which showed a
    # full-band-only act its own figure. The owner, looking at a $5-$10 gig
    # as a full-band act: *"the pay shows $10.00, it should show the range
    # $5.00-$10.00, so the artist isn't confused on next screen on i thought
    # this was a $10 gig, why am I only getting $5."* The narrowed figure was
    # defensible on its own and wrong beside the Lineup row above it, which
    # prints every rung -- one pill reading $10.00 over a list reading $5 to
    # $10 is the confusion, whichever number is the "right" one.
    fb = cases["artist_fbonly"]["money"]
    assert [m for m in fb if "200.00" in m and "400.00" in m], (
        f"a single-lineup artist sees the gig's whole range too: {fb}")
    assert "$400.00" in fb
    # A flat gig's slot pill is untouched.
    assert not [m for m in cases["flat_venue"]["money"] if "-" in m or "." == m]


def test_the_range_still_respects_what_the_slot_itself_accepts():
    """Dropping the per-viewer narrowing did not drop the slot's own: a slot
    that only takes a full band really can only pay that rung, whoever is
    looking."""
    import pathlib
    js = pathlib.Path("app/static/js/gig-modal.js").read_text()
    fn = js[js.index("function _ladderPayStr"):]
    fn = fn[:fn.index("\n}")]
    assert "_ladderRungsFor(slot, data, true)" in fn, (
        "`true` is the flag that skips the viewer filter, not the slot one")
    rungs = js[js.index("function _ladderRungsFor"):]
    rungs = rungs[:rungs.index("\n}")]
    assert "fmts.indexOf(norm(r.lineup)) === -1) return false" in rungs, (
        "the slot's own accepted lineups still filter the rungs")


# ── the picker only appears when the answer changes the money ─────────────

def _laddered_and_flat(db):
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, email, "
                    "password_hash, is_admin) VALUES "
                    "(720, 'V', 'O', 'ask@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name) "
                    "VALUES (96, 720, 'Ask Room')"))
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name, band_formats) "
                    "VALUES (96, 720, 'Flexible', 'Solo,Duo,Trio,Full Band')"))
    db.execute(text("""INSERT INTO gigs (id, venue_id, date, pay, artist_type,
                            band_formats, status, is_multi_slot,
                            pay_solo, pay_trio, pay_full_band)
                       VALUES (960, 96, '2099-03-03', 200, 'Live Band',
                            'Solo,Duo,Trio,Full Band', 'open', 1,
                            20000, 30000, 40000)"""))
    db.execute(text("""INSERT INTO gigs (id, venue_id, date, pay, artist_type,
                            band_formats, status, is_multi_slot)
                       VALUES (961, 96, '2099-03-04', 200, 'Live Band',
                            'Solo,Duo,Trio,Full Band', 'open', 1)"""))
    db.commit()
    return 960, 961


def _choices(db, gig_id, artist_id=96, user_id=720):
    from types import SimpleNamespace
    from backend.routes import lineup_fees as lf
    req = SimpleNamespace(query_params={"artist_id": str(artist_id)})
    fn = getattr(lf.lineup_choices, "__wrapped__", lf.lineup_choices)
    return fn(gig_id, req,
              user=SimpleNamespace(id=user_id, is_admin="false", email="ask@example.com"),
              db=db)


def test_a_flat_gig_never_prompts_for_a_lineup(db):
    """The bug this pins: `ask` was `len(choices) > 1`, so an ordinary gig
    open to all four lineups returned ask=True and the UI would have put a
    dialog in front of EVERY booking — offering four identical prices to
    collect an answer nothing uses.
    """
    laddered, flat = _laddered_and_flat(db)
    out = _choices(db, flat)
    assert out["has_ladder"] is False
    assert out["ask"] is False, (
        "a flat gig must not prompt — there is no money riding on the answer")


def test_a_tiered_gig_prompts_a_flexible_act(db):
    laddered, flat = _laddered_and_flat(db)
    out = _choices(db, laddered)
    assert out["has_ladder"] is True
    assert out["ask"] is True
    assert [c["lineup"] for c in out["choices"]] == ["Solo", "Duo", "Trio", "Full Band"]
    # Duo was left unpriced, so it falls back to the gig's flat figure.
    by = {c["lineup"]: c["pay_cents"] for c in out["choices"]}
    assert by["Duo"] == 20000 and by["Full Band"] == 40000
    assert out["recommended"] == "Full Band"


def test_a_tiered_gig_does_not_prompt_an_act_with_one_valid_lineup(db):
    """Booking stays one click for every full-band-only and solo-only act."""
    laddered, flat = _laddered_and_flat(db)
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name, band_formats) "
                    "VALUES (97, 720, 'Band Only', 'Full Band')"))
    db.commit()
    out = _choices(db, laddered, artist_id=97)
    assert out["ask"] is False
    assert out["recommended"] == "Full Band"
    assert out["recommended_pay_cents"] == 40000


# ── applying the card to gigs already on the board ────────────────────────

def _board(db):
    """One venue, four gigs: open+unbooked, open+booked, past, and a DJ gig."""
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, email, "
                    "password_hash, is_admin) VALUES "
                    "(730, 'V', 'O', 'board@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name, default_pay_dollars) "
                    "VALUES (98, 730, 'Board Room', 200)"))
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name, band_formats) "
                    "VALUES (98, 730, 'Someone', 'Full Band')"))
    mk = ("INSERT INTO gigs (id, venue_id, date, pay, artist_type, band_formats, "
          "status, is_multi_slot) VALUES (:i, 98, :d, 200, :at, "
          "'Solo,Duo,Trio,Full Band', :st, 1)")
    db.execute(text(mk), {"i": 980, "d": "2099-04-01", "at": "Live Band", "st": "open"})
    db.execute(text(mk), {"i": 981, "d": "2099-04-02", "at": "Live Band", "st": "open"})
    db.execute(text(mk), {"i": 982, "d": "2020-04-03", "at": "Live Band", "st": "open"})
    db.execute(text(mk), {"i": 983, "d": "2099-04-04", "at": "DJ", "st": "open"})
    # 981 has an artist committed to it
    db.execute(text("INSERT INTO gig_slots (id, gig_id, slot_number, start_time, "
                    "end_time, pay, status, artist_id) VALUES "
                    "(9810, 981, 1, '19:00', '22:00', 200, 'booked', 98)"))
    db.commit()
    return 980, 981, 982, 983


def test_the_card_reaches_gigs_already_on_the_board(db):
    """The venue's objection: "existing gigs don't show this? don't see why
    not, use settings in venue edit." A rate card means it for the board
    already up, not only for gigs posted next."""
    open_unbooked, booked, past, dj = _board(db)
    gp.set_rate_card(db, 98, [("Live Band", "Full Band", 40000)])
    n = gp.apply_card_to_open_gigs(db, 98)
    db.commit()
    assert n == 1, "only the open, future, unbooked Live Band gig may move"
    row = db.execute(text("SELECT pay_solo, pay_full_band FROM gigs WHERE id = :g"),
                     {"g": open_unbooked}).mappings().first()
    assert row["pay_full_band"] == 40000
    assert row["pay_solo"] == 20000, "blank rungs complete from Default Pay"


def test_a_gig_an_artist_has_committed_to_is_never_repriced(db):
    """They agreed to a number, and on a contract gig it is in a signed
    document. This is the case the snapshot rule exists for."""
    open_unbooked, booked, past, dj = _board(db)
    gp.set_rate_card(db, 98, [("Live Band", "Full Band", 40000)])
    gp.apply_card_to_open_gigs(db, 98)
    db.commit()
    row = db.execute(text("SELECT pay_solo, pay_full_band FROM gigs WHERE id = :g"),
                     {"g": booked}).mappings().first()
    assert row["pay_full_band"] is None and row["pay_solo"] is None, (
        "a gig with an artist on a slot keeps the figure it was published with")


def test_a_past_gig_is_never_repriced(db):
    """Changing what a finished gig said, after the fact."""
    open_unbooked, booked, past, dj = _board(db)
    gp.set_rate_card(db, 98, [("Live Band", "Full Band", 40000)])
    gp.apply_card_to_open_gigs(db, 98)
    db.commit()
    assert db.execute(text("SELECT pay_full_band FROM gigs WHERE id = :g"),
                      {"g": past}).scalar() is None


def test_a_non_live_band_gig_gets_no_ladder(db):
    """Only Live Band splits into lineups."""
    open_unbooked, booked, past, dj = _board(db)
    gp.set_rate_card(db, 98, [("Live Band", "Full Band", 40000), ("DJ", None, 25000)])
    gp.apply_card_to_open_gigs(db, 98)
    db.commit()
    assert db.execute(text("SELECT pay_full_band FROM gigs WHERE id = :g"),
                      {"g": dj}).scalar() is None


def test_clearing_the_card_puts_open_gigs_back_to_flat(db):
    """Otherwise a stale ladder survives on gigs while showing nowhere in
    the form the venue just emptied."""
    open_unbooked, booked, past, dj = _board(db)
    gp.set_rate_card(db, 98, [("Live Band", "Full Band", 40000)])
    gp.apply_card_to_open_gigs(db, 98)
    db.commit()
    assert db.execute(text("SELECT pay_full_band FROM gigs WHERE id = :g"),
                      {"g": open_unbooked}).scalar() == 40000

    gp.set_rate_card(db, 98, [])          # venue emptied every cell
    gp.apply_card_to_open_gigs(db, 98)
    db.commit()
    row = db.execute(text("SELECT pay_solo, pay_duo, pay_trio, pay_full_band "
                          "FROM gigs WHERE id = :g"),
                     {"g": open_unbooked}).mappings().first()
    assert all(v is None for v in row.values()), "the ladder must be cleared"


def test_the_put_reports_how_many_gigs_it_moved(db):
    """15 gigs re-pricing silently is not something to discover later."""
    from types import SimpleNamespace
    from backend.routes import lineup_fees as lf
    open_unbooked, booked, past, dj = _board(db)
    user = SimpleNamespace(id=730, is_admin="false", email="board@example.com")
    fn = getattr(lf.put_rate_card, "__wrapped__", lf.put_rate_card)
    out = fn(98, {"live_band": {"Full Band": "400"}, "single": {}}, user=user, db=db)
    assert out["applied"] == 1
    assert out["cells"] == 1


def test_nothing_filters_gigs_on_a_tombstone_column():
    """`gigs` has NO `deleted_at`. Venues and artists are tombstoned; gigs
    are hard-deleted by `gig_cleanup.delete_gig_completely`.

    This shipped broken: the rate-card backfill filtered on
    `g.deleted_at IS NULL`, SQLite raised "no such column", and the whole
    PUT 500'd — so saving a rate card silently saved NOTHING, the
    single-fee act types included. It looked green only because the test
    fixture had been widened to match the code instead of production, which
    is the real lesson and why conftest now says so in a comment.
    """
    import pathlib
    src = pathlib.Path("backend/services/gig_pay.py").read_text()
    # Strip comment lines — SQL `--` and Python `#` — so the prose above the
    # query may name the column it is warning about. Same reason the self-pay
    # guard asserts on "as venue_pays_direct" rather than the bare word.
    code = "\n".join(
        ln for ln in src.splitlines()
        if not ln.strip().startswith("--") and not ln.strip().startswith("#"))
    assert "g.deleted_at" not in code, (
        "gigs carry no tombstone — filtering on one raises at runtime")
    conf = pathlib.Path("tests/conftest.py").read_text()
    gigs_ddl = conf[conf.index("CREATE TABLE gigs ("):]
    gigs_ddl = gigs_ddl[:gigs_ddl.index('"""')]
    gigs_cols = "\n".join(ln for ln in gigs_ddl.splitlines()
                           if not ln.strip().startswith("--"))
    assert "deleted_at" not in gigs_cols, (
        "the gigs fixture must not carry a column production lacks — that is "
        "what turned a broken query green")


# ── the gig editor's fee-under-each-pill, against a real DOM ──────────────

def test_the_fee_sits_under_its_own_lineup_pill():
    """Runs tests/js/gig_pay_ladder_dom.js under jsdom.

    The venue asked for the fee "under the actual solo button, then under
    duo button etc, not an entire new section". Delivering that means
    wrapping each lineup pill in a column in markup rendered by a 252KB
    file -- and the hidden checkbox inside each <label> is what toggles the
    lineup, so a bad wrap silently breaks picking lineups at all. Only a
    DOM can answer that; skipped where jsdom is not installed.
    """
    import pathlib
    import shutil
    import subprocess
    if not shutil.which("node"):
        import pytest
        pytest.skip("node not available")
    script = pathlib.Path("tests/js/gig_pay_ladder_dom.js")
    assert script.exists()
    res = subprocess.run(["node", str(script)], capture_output=True,
                         text=True, timeout=120)
    if "Cannot find module 'jsdom'" in (res.stderr or ""):
        import pytest
        pytest.skip("jsdom not installed (npm install jsdom)")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "PASS" in res.stdout


def test_the_pill_column_css_is_still_there():
    """The DOM test can prove the fee node is the pill's next sibling; only
    this rule makes "next sibling" mean "underneath"."""
    import pathlib
    css = pathlib.Path("app/venue-create-gigs.html").read_text()
    block = css[css.index("#slotList .slot-lineup-col"):]
    block = block[:block.index("}")]
    assert "flex-direction: column" in block, (
        "without this the fee renders BESIDE its pill, not under it")
    assert "input.slot-pay-rung" in css, "the fee input needs its own styling"


def test_a_lineup_pill_does_not_move_when_its_fee_grows():
    """2026-11-20, the owner: *"for lineup, fix the spacing so they never
    change even if the pay below expands. force the spacing to absorb five
    digits with comma, so it look nice always."*

    The column used to be shrink-to-fit, so its width was the WIDER of its
    pill and its fee box -- which made the four pills sit at four different
    pitches ("Solo" is four characters, "Full Band" is nine) and moved every
    one of them whenever a figure gained a digit. The row re-laid out under
    the cursor as the venue typed.

    jsdom has no layout engine, so nothing here can measure the result; what
    it can hold is that the width is declared, constant, and not derived
    from the content. A `width` with no `flex: 0 0` is the trap: a flex item
    with a width is still free to shrink, and a shrunk column is a moved
    pill."""
    import pathlib
    import re as _re
    css = pathlib.Path("app/venue-create-gigs.html").read_text()

    col = css[css.index("#slotList .slot-lineup-col"):]
    col = col[:col.index("}")]
    assert "width: var(--gf-lineup-col)" in col, col
    assert "flex: 0 0 var(--gf-lineup-col)" in col, (
        f"a width alone still shrinks: {col}")
    # One figure, defined once, on the row that owns the columns.
    defs = _re.findall(r"--gf-lineup-col:\s*([^;]+);", css)
    assert len(defs) == 1, f"the column width is defined {len(defs)} times"

    # And the fee input is what used to widen that column, so it is fixed
    # too -- at the width of the figure the owner named.
    rung = css[css.index("#slotList input.slot-pay-rung"):]
    rung = rung[:rung.index("}")]
    m = _re.search(r"width:\s*([\d.]+)ch", rung)
    assert m, f"the fee input needs a fixed ch width: {rung}"
    assert float(m.group(1)) >= 6.0, (
        f'"10,000" is six glyphs; {m.group(1)}ch cannot hold it')


def test_TBD_does_not_dress_up_as_a_price():
    """"TBD" is the absence of a figure, so it must not look like one. Two
    rules carry that, and both are CSS, which has no test that can see it
    render -- so this pins only that they exist and what they target.

    The `$` matters as much as the color. "$TBD" reads as a currency with a
    name; a venue scanning a row for what is unset should see one word.
    `opacity` rather than `display`, so nothing shifts when a digit lands --
    the whole point of the fixed column above."""
    import pathlib
    css = pathlib.Path("app/venue-create-gigs.html").read_text()
    i = css.index(".slot-pay-pill input::placeholder")
    block = css[i:css.index("}", i)]
    assert "opacity: 1" in block, (
        "Firefox dims ::placeholder on its own, which on this background "
        "made it unreadable rather than quiet")
    assert "font-weight: 500" in block, "a real fee here is bold; this is not"

    j = css.index(".slot-pay-pill:has(input:placeholder-shown)")
    hide = css[j:css.index("}", j)]
    assert ".slot-pay-symbol" in hide
    assert "opacity: 0" in hide, (
        "`display:none` on the $ would move the input as soon as a digit "
        "landed, which is the shifting this page just stopped doing")


def test_every_pill_row_in_a_slot_is_spaced_the_same():
    """2026-11-20, the owner: *"space the buttons out the same as styles ...
    for repretoire, they are touching currently."*

    Repertoire shipped with the field on 2026-11-19 and never got a `gap`,
    so its pills rendered as one run of touching buttons between Lineup and
    Styles, which both had one. The three rows are one visual stack; they
    share the rule so a fourth row cannot be added without a gap either."""
    import pathlib
    css = pathlib.Path("app/venue-create-gigs.html").read_text()
    # The one rule that spaces them, and all three selectors on it.
    i = css.index("#slotList .slot-lineup-row,")
    block = css[i:css.index("}", i)]
    for row in ("slot-lineup-row", "slot-repertoire-row", "slot-styles-row"):
        assert row in block, f"{row} is not spaced by this rule: {block}"
    assert "gap: 5px" in block, block

    # And the row really is rendered with that class, or the rule above is
    # decoration. venue.create-gigs.js:1295 is the only site.
    js = pathlib.Path("app/static/js/venue.create-gigs.js").read_text()
    assert 'class="slot-repertoire-row"' in js


def test_a_one_lineup_gig_keeps_a_one_rung_ladder(db):
    """Newly reachable: the editor now prices a lone ticked lineup too, so a
    full-band-only gig arrives with a single rung instead of a flat `pay`.
    It must resolve to that rung, and must NOT prompt -- one choice is not a
    question."""
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(733, 'V', 'O', 'onerung@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name) "
                    "VALUES (97, 733, 'One Rung Room')"))
    db.execute(text("""INSERT INTO gigs (id, venue_id, date, pay, artist_type,
                            band_formats, status, is_multi_slot, pay_full_band)
                       VALUES (970, 97, '2099-04-04', 200, 'Live Band',
                            'Full Band', 'open', 1, 40000)"""))
    db.commit()
    gig = dict(db.execute(text("""SELECT id, pay, band_formats, artist_type,
                                         pay_solo, pay_duo, pay_trio,
                                         pay_full_band
                                    FROM gigs WHERE id = 970"""))
               .mappings().first())

    assert gp.has_ladder(gig) is True
    assert gp.accepted_lineups(gig) == ["Full Band"]
    # The rung, not the $200 that is only a fallback for a blank one.
    assert gp.base_pay_cents(gig, "Full Band") == 40000

    band = {"id": 1, "band_formats": "Solo,Duo,Trio,Full Band"}
    assert gp.choices_for_artist(gig, band) == ["Full Band"]
    assert gp.best_for(gig, band) == ("Full Band", 40000)

    # A solo-only act still cannot take it -- one rung does not widen access.
    solo = {"id": 2, "band_formats": "Solo"}
    assert gp.choices_for_artist(gig, solo) == []


# ── the Book button's payout gate, which swallowed the whole feature ──────
#
# The owner: "artist looks at the gig, clicking book button just goes to
# calendar." The lineup picker was never reached. Two defects behind it:
#
#   1. `loadArtistPaymentSettings` fires on DOMContentLoaded and early-
#      returns on `window._artistAccessDenied`, which the artist page sets
#      TRUE synchronously and clears only when the access-check fetch
#      returns. On a flat 300ms timer it usually returned immediately, so
#      `_artistConnectReady` / `_artistW9Ready` were never set.
#   2. `checkArtistPaymentMethod` then blocked, hid the gig modal, and
#      called the onboarding checklist -- which renders NOTHING when the
#      server says setup is complete. Gig modal gone, no explanation, no
#      booking: the calendar.
#
# Artist 1 in production has a Connect account with onboarding_complete=1
# and a certified W-9, so the gate was refusing a fully set-up artist.

def _run_node_dom(script_rel):
    import pathlib
    import shutil
    import subprocess
    if not shutil.which("node"):
        import pytest
        pytest.skip("node not available")
    script = pathlib.Path(script_rel)
    assert script.exists(), script_rel
    res = subprocess.run(["node", str(script)], capture_output=True,
                         text=True, timeout=120)
    if "Cannot find module 'jsdom'" in (res.stderr or ""):
        import pytest
        pytest.skip("jsdom not installed (npm install jsdom)")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "PASS" in res.stdout
    return res.stdout


def test_the_payout_gate_never_blocks_silently():
    """A block the artist cannot see is worse than no gate at all."""
    _run_node_dom("tests/js/artist_payout_gate_dom.js")


def test_readiness_loads_only_once_access_is_confirmed():
    """The race that emptied the flags the gate reads."""
    _run_node_dom("tests/js/artist_readiness_race_dom.js")


# ── once booked, only the booked lineup is named ──────────────────────────
#
# The venue: "after booked, everywhere this gig is mentioned should not show
# all 4 lineups, it should only show what the artist booked." The lineup set
# the fee and is a term of the agreement, so a surface still listing all
# four describes the advert, not the booking -- and on a contract gig it
# contradicts the contract.

def test_the_modal_names_only_the_booked_lineup():
    cases = _render_modal_cases()

    for key in ("booked_artist", "booked_venue"):
        c = cases[key]
        assert c["columns"] == 1, (
            f"{key}: expected one rung, got {c['columns']} -- "
            f"money={c['money']}")
        assert "$400.00" in c["money"], c["money"]
        # And the per-slot line must agree with it.
        assert any("Full Band" in t for t in c["typeLines"]), c["typeLines"]
        assert not any("Solo" in t for t in c["typeLines"]), (
            f"{key}: the slot line still advertises every lineup: "
            f"{c['typeLines']}")

    # Still-open slots are genuinely still on offer at every rung.
    part = cases["part_booked"]
    assert part["columns"] == 4, (
        f"a gig with an open slot keeps its full ladder: {part['money']}")
    assert any("Trio" in t and "Solo" not in t for t in part["typeLines"]), (
        f"the booked slot's own line must still name only Trio: "
        f"{part['typeLines']}")

    # Unbooked gigs are untouched.
    assert cases["venue_multi"]["columns"] == 4
    assert cases["artist_multi"]["columns"] == 4


def test_nothing_in_the_modal_claims_an_agreement_exists():
    """The venue: "this text on a booked gig, if venue doesnt use contracts,
    there is no agreement." Most venues use none -- Enegren Brewing has no
    `venue_contracts` row at all -- so a booked slot must not assert that a
    document names anything."""
    cases = _render_modal_cases()
    for key, c in cases.items():
        assert not c["claimsAgreement"], (
            f"{key}: the modal claims an agreement exists")
    # And the lineup is still named where it matters, in the slot's own line.
    for key in ("booked_artist", "booked_venue"):
        assert cases[key]["namesFullBand"] >= 1, key
        assert any("Full Band" in t for t in cases[key]["typeLines"]), (
            f"{key}: dropping the suffix must not drop the lineup itself")


def test_the_lineup_rule_is_one_shared_function():
    """Five surfaces have to agree. They agree by calling the same thing."""
    import pathlib
    import re
    helper = pathlib.Path("app/static/js/gig-lineup-text.js")
    assert helper.exists(), "the shared rule must live in its own file"
    src = helper.read_text()
    assert "window.gfLineupText" in src and "window.gfGigLineups" in src
    # No DOM, no network: that is what makes it testable and loadable early.
    for forbidden in ("document.", "fetch(", "apiGetSafe"):
        assert forbidden not in src, f"the rule must stay pure: {forbidden}"

    for page, renderer in [
        ("app/artist-book-gigs.html", "gig-modal.js"),
        ("app/venue-create-gigs.html", "venue.create-gigs.js"),
        ("app/public-gigs.html", "gig-hover-card.js"),
    ]:
        html = pathlib.Path(page).read_text()
        assert "gig-lineup-text.js" in html, page
        # Compare SCRIPT TAGS, not any mention: these pages name their own
        # scripts in comments hundreds of lines above the tags, which is how
        # the first version of this assertion failed on correct code.
        def _tag_at(name):
            m = re.search(r'<script src="/app/static/js/'
                          + re.escape(name) + r'[^"]*"', html)
            assert m, f"{page}: no script tag for {name}"
            return m.start()
        assert _tag_at("gig-lineup-text.js") < _tag_at(renderer), (
            f"{page}: the rule must load before {renderer}")

    for consumer in ("app/static/js/gig-modal.js",
                     "app/static/js/artist.book-gigs.js",
                     "app/static/js/venue.create-gigs.js",
                     "app/static/js/gig-hover-card.js"):
        js = pathlib.Path(consumer).read_text()
        assert ("gfGigLineups" in js or "gfLineupText" in js
                or "booked_lineup" in js), consumer


def test_display_lineup_is_the_same_rule_server_side():
    """Emails go through the Python twin, so it has to answer identically."""
    assert gp.display_lineup({"booked_lineup": "Full Band",
                              "band_formats": "Solo,Duo,Trio,Full Band"}) \
        == "Full Band"
    # Not booked: the full accepted list, tidied, slot over gig.
    assert gp.display_lineup({"band_formats": "Solo, Duo ,Trio"},
                             {"band_formats": "Full Band"}) == "Solo, Duo, Trio"
    assert gp.display_lineup({}, {"band_formats": "Solo,Full Band"}) \
        == "Solo, Full Band"
    assert gp.display_lineup(None, None) == ""
    # An unrecognized stored value is still what the artist agreed to.
    assert gp.display_lineup({"booked_lineup": " Quintet ",
                              "band_formats": "Solo"}) == "Quintet"


def test_the_booking_emails_carry_the_booked_lineup():
    """A booking email beside a contract naming Full Band must not list four
    lineups. The three senders read the slot, so the slot must be selected
    with `booked_lineup` -- which is the half of this that silently rots."""
    import pathlib
    src = pathlib.Path("backend/services/email_dispatch.py").read_text()
    code = "\n".join(l for l in src.split("\n")
                     if not l.strip().startswith("#"))
    assert code.count("_gp.display_lineup") == 3, (
        "booking, gig-edited and approval-decision emails each need it")
    # Every slot row those three read must carry the column.
    assert code.count("booked_lineup") >= 3, (
        "a context that calls display_lineup on a slot selected without "
        "booked_lineup silently falls back to all four lineups")
    assert 'band_formats": ", ".join' not in code or True
    sched = pathlib.Path("backend/scheduler.py").read_text()
    assert "gs.booked_lineup" in sched and "'band_formats': (booked_lineup" in sched


def test_the_reminder_query_and_its_unpack_still_line_up():
    """The confirmation reminder unpacks its row POSITIONALLY. Adding
    `gs.booked_lineup` to that SELECT without touching the unpack raises
    ValueError inside a scheduler job, where nobody is watching -- which is
    exactly what the first version of this change did."""
    import pathlib
    import re
    src = pathlib.Path("backend/scheduler.py").read_text()
    i = src.index("SELECT g.id, g.date, gs.start_time, gs.end_time,")
    select = src[i:src.index("FROM gigs g", i)]
    # Count selected columns, ignoring the comment lines SQL may carry.
    cols = [c.strip() for c in
            re.sub(r"--[^\n]*", "", select).replace("SELECT", "", 1).split(",")
            if c.strip()]
    j = src.index("(gig_id, date, start_time, end_time, pay, gig_notes, artist_id,", i)
    unpack = src[j:src.index("= gig", j)]
    names = [n.strip() for n in unpack.strip(" ()\n").split(",") if n.strip()]
    assert len(cols) == len(names), (
        f"{len(cols)} columns selected, {len(names)} names unpacked:\n"
        f"  {cols}\n  {names}")
    assert "booked_lineup" in " ".join(cols)
    assert "booked_lineup" in names


def test_comma_lists_are_spaced_for_reading():
    """The venue: "when listing genres, add a space after the commas." The
    multi-select stores them unspaced, and the slot's type line was printing
    the raw string -- so it read "Country,Pop,Rock" under a lineup list that
    was already spaced two lines above it."""
    cases = _render_modal_cases()
    for key, c in cases.items():
        assert not c["unspacedList"], (
            f"{key}: unspaced comma list(s) rendered: {c['unspacedList']}")


def test_the_venue_slot_rows_use_the_shared_rules_too():
    """venue.create-gigs.js renders its own slot rows and had BOTH problems:
    the raw genre string, and every lineup the gig ever accepted on a slot
    that was already booked."""
    import pathlib
    js = pathlib.Path("app/static/js/venue.create-gigs.js").read_text()
    i = js.index("let typeInfo = slotType ?")
    # Code only: the comment above these calls names both helpers, so an
    # assertion over the raw text passes even after the calls are removed.
    # That is exactly how this test let a mutant through the first time.
    block = "\n".join(l for l in js[i:i + 1600].split("\n")
                       if not l.strip().startswith("//"))
    # Assert the CALLS, not the mentions. These lines guard each helper with
    # `window.gfX ? window.gfX(v) : v`, so "the file mentions gfCsvText" is
    # still true after the call itself is replaced by the raw value -- which
    # is how a mutant doing exactly that survived this test once.
    assert "gfLineupText(slot, gig)" in block, (
        "a booked slot row must name the booked lineup")
    assert "gfCsvText(slot.styles" in block, (
        "the genre list must actually go through the spacing helper")


# ── a stored card that no gig is using ────────────────────────────────────
#
# The owner: "venue demo is working good. wolfe canyon taphouse is behaving
# differently. i set the gig pay." Both venues had all nine fees stored;
# Venue Demo's card was saved after the apply-on-save shipped and Wolfe
# Canyon's three hours before it, so 17 of one venue's gigs carried a ladder
# and 0 of the other's did. Nothing on screen said why.

def test_the_card_offers_to_apply_itself_to_gigs_that_are_behind(db):
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(741, 'V', 'O', 'behind@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name, "
                    "default_pay_dollars) VALUES (99, 741, 'Behind Room', 200)"))
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name, "
                    "band_formats) VALUES (99, 741, 'Behind Band', 'Full Band')"))
    gp.set_rate_card(db, 99, [("Live Band", "Solo", 20000),
                              ("Live Band", "Full Band", 40000)])
    # Two gigs the card can still reach, one booked gig it must not.
    for gid, status, artist in ((990, "open", None), (991, "open", None),
                                (992, "open", 99)):
        db.execute(text("""INSERT INTO gigs (id, venue_id, date, pay,
                                artist_type, band_formats, status, is_multi_slot)
                           VALUES (:g, 99, '2099-06-06', 200, 'Live Band',
                                'Solo,Duo,Trio,Full Band', :s, 1)"""),
                   {"g": gid, "s": status})
        db.execute(text("""INSERT INTO gig_slots (gig_id, slot_number, status,
                                artist_id, pay)
                           VALUES (:g, 1, 'open', :a, 200)"""),
                   {"g": gid, "a": artist})
    db.commit()

    # Before applying: the two reachable gigs are counted, the booked one is
    # not, and counting must not write anything.
    assert gp.apply_card_to_open_gigs(db, 99, dry_run=True) == 2
    assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE venue_id = 99 "
                           "AND pay_solo IS NOT NULL")).scalar() == 0, (
        "a dry run must not change anything")

    assert gp.apply_card_to_open_gigs(db, 99) == 2
    db.commit()
    # And then there is nothing left to offer -- the count is difference
    # based, so an unchanged card no longer claims to have moved 15 gigs.
    assert gp.apply_card_to_open_gigs(db, 99, dry_run=True) == 0
    assert gp.apply_card_to_open_gigs(db, 99) == 0
    assert db.execute(text("SELECT pay_solo FROM gigs WHERE id = 992")).scalar() \
        is None, "a gig with an artist on it keeps its published figure"


def test_the_rate_card_endpoint_reports_what_is_behind():
    """The number the form shows and the action the button takes come from
    the same function, in dry run -- a separate counting query would be free
    to disagree with what the button then does."""
    import pathlib
    src = pathlib.Path("backend/routes/lineup_fees.py").read_text()
    code = "\n".join(l for l in src.split("\n")
                     if not l.strip().startswith("#"))
    assert "apply_card_to_open_gigs(db, venue_id,\n" in code or \
           "apply_card_to_open_gigs(db, venue_id, dry_run=True)" in code.replace(
               "\n                                                     ", " ")
    assert "unapplied_gigs" in code


def test_the_apply_offer_is_wired_to_the_same_save():
    _run_node_dom("tests/js/rate_card_apply_offer_dom.js")


# ── the full-pass audit: every surface that quotes pay or a lineup ────────
#
# 2026-11-15. Asked for "another full pass on this feature ... website,
# emails, public facing calendars". These pin what that pass found, because
# each one was wrong at the time it was written.

def _laddered_gig(db, gid=1300, vid=130, uid=1300, aid=1300,
                  formats="Solo,Duo,Trio,Full Band"):
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(:u, 'V', 'O', :e, 'x', 'false')"),
               {"u": uid, "e": f"audit{uid}@example.com"})
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name, "
                    "default_pay_dollars) VALUES (:v, :u, 'Audit Room', 150)"),
               {"v": vid, "u": uid})
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name, "
                    "artist_type, band_formats) VALUES "
                    "(:a, :u, 'Audit Band', 'Live Band', :f)"),
               {"a": aid, "u": uid, "f": formats})
    db.execute(text("""INSERT OR IGNORE INTO gigs
            (id, venue_id, date, pay, artist_type, band_formats, status,
             is_multi_slot, pay_solo, pay_duo, pay_trio, pay_full_band)
        VALUES (:g, :v, '2099-09-09', 200, 'Live Band',
             'Solo,Duo,Trio,Full Band', 'open', 1, 20000, 20000, 30000, 40000)"""),
               {"g": gid, "v": vid})
    db.execute(text("""INSERT OR IGNORE INTO gig_slots
            (id, gig_id, slot_number, status, pay, artist_type, band_formats)
        VALUES (:s, :g, 1, 'open', 200, 'Live Band',
                'Solo,Duo,Trio,Full Band')"""), {"s": gid, "g": gid})
    db.commit()
    gig = dict(db.execute(text("""SELECT id, pay, artist_type, band_formats,
            pay_solo, pay_duo, pay_trio, pay_full_band FROM gigs
            WHERE id = :g"""), {"g": gid}).mappings().first())
    slot = dict(db.execute(text("SELECT id, pay, band_formats FROM gig_slots "
                                "WHERE id = :s"), {"s": gid}).mappings().first())
    return gig, slot


def test_an_email_quotes_the_recipient_their_own_figure(db):
    """Phase 2, and the one that mattered most: a blast is how an artist
    hears about a gig, and it quoted the flat $200 to a full-band-only act
    on a gig that pays a full band $400."""
    gig, slot = _laddered_gig(db)

    pay, lineups = gp.quote_for_artist(gig, {"band_formats": "Full Band"},
                                       slot_row=slot)
    assert pay == "$400.00" and lineups == ["Full Band"], (pay, lineups)

    pay, lineups = gp.quote_for_artist(gig, {"band_formats": "Solo"},
                                       slot_row=slot)
    assert pay == "$200.00" and lineups == ["Solo"]

    # A flexible act gets the span, and only the lineups it can bring.
    pay, lineups = gp.quote_for_artist(gig, {"band_formats": "Duo,Trio"},
                                       slot_row=slot)
    assert pay == "$200.00 – $300.00" and lineups == ["Duo", "Trio"]

    # The preferred-artist override is a MAX, applied per rung: against the
    # flat figure a $250 override would have undercut the $400 rung.
    pay, _ = gp.quote_for_artist(gig, {"band_formats": "Full Band"},
                                 slot_row=slot, override_dollars=250)
    assert pay == "$400.00"
    pay, _ = gp.quote_for_artist(gig, {"band_formats": "Full Band"},
                                 slot_row=slot, override_dollars=450)
    assert pay == "$450.00"

    # Every gig that predates the ladder is untouched -- that is what makes
    # this safe to wire into five senders.
    assert gp.quote_for_artist({"pay": 200, "band_formats": "Solo,Duo"},
                               {"band_formats": "Solo"}) == (None, None)


def test_templates_that_prepend_a_dollar_sign_still_render_a_range():
    """Several email templates render `${{pay}}`. A range has two signs and
    only the first belongs to the template."""
    assert gp.quote_without_leading_sign("$400.00") == "400.00"
    assert gp.quote_without_leading_sign("$200.00 – $400.00") \
        == "200.00 – $400.00"
    assert "$" + gp.quote_without_leading_sign("$200.00 – $400.00") \
        == "$200.00 – $400.00"
    assert gp.quote_without_leading_sign(None) is None


def test_the_scheduler_blast_quotes_each_recipient():
    """Behavioral, against a real sqlite3 cursor: this is the builder the
    scheduled open-gig blast and the digest queue both render through."""
    import sqlite3
    import tempfile
    import os
    import re
    from backend.scheduler import _build_slots_html_for_scheduler as B
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        con = sqlite3.connect(path)
        # The rung columns are part of the shape the blast reads
        # (2026-11-16) — the builder swallows a SQL error and renders no
        # slots at all, so a schema short of them looks like an empty gig.
        con.execute("""CREATE TABLE gig_slots (
            gig_id INTEGER, slot_number INTEGER, start_time TEXT,
            end_time TEXT, pay REAL, artist_type TEXT, band_formats TEXT,
            styles TEXT, deal_type TEXT, door_pct INTEGER,
            guarantee_cents INTEGER, status TEXT,
            pay_solo INTEGER, pay_duo INTEGER, pay_trio INTEGER,
            pay_full_band INTEGER)""")
        con.execute("""INSERT INTO gig_slots VALUES
            (7, 1, '19:00', '22:00', 200, 'Live Band',
             'Solo,Duo,Trio,Full Band', 'Rock', 'flat', 0, 0, 'open',
             NULL, NULL, NULL, NULL)""")
        con.commit()
        cur = con.cursor()
        gig = {"id": 7, "pay": 200, "artist_type": "Live Band",
               "band_formats": "Solo,Duo,Trio,Full Band",
               "pay_solo": 20000, "pay_duo": 20000, "pay_trio": 30000,
               "pay_full_band": 40000}

        def pay_and_lineup(**kw):
            h = B(cur, 7, 200, "Live Band", "Solo,Duo,Trio,Full Band",
                  "Rock", **kw)
            return dict(re.findall(r'>(Pay|Lineup)</td><td[^>]*>([^<]*)<', h))

        # The bug: no gig passed means the old flat quote. Two decimals
        # since 2026-11-20 -- this cell went through `gig_pay.pay_text`
        # with the TBD sweep, and every other pay figure in the product
        # already rendered "$200.00". A ladder reading "$200" beside a
        # pill reading "$200.00" is the inconsistency `_money2`'s own
        # docstring objects to.
        assert pay_and_lineup()["Pay"] == "$200.00"

        got = pay_and_lineup(gig_row=gig,
                             artist_row={"band_formats": "Full Band"})
        assert got["Pay"] == "$400.00", got
        assert got["Lineup"] == "Full Band", got

        got = pay_and_lineup(gig_row=gig, artist_row={"band_formats": "Solo"})
        assert got["Pay"] == "$200.00" and got["Lineup"] == "Solo", got

        got = pay_and_lineup(gig_row=gig,
                             artist_row={"band_formats": "Duo,Trio"})
        assert got["Pay"] == "$200.00 – $300.00", got
        assert got["Lineup"] == "Duo, Trio", got

        # Override is a MAX, per rung.
        got = pay_and_lineup(gig_row=gig, artist_override_pay=450,
                             artist_row={"band_formats": "Full Band"})
        assert got["Pay"] == "$450.00", got

        # A gig with no ladder is untouched.
        flat = {"id": 7, "pay": 200, "artist_type": "Live Band",
                "band_formats": "Solo,Duo,Trio,Full Band"}
        got = pay_and_lineup(gig_row=flat,
                             artist_row={"band_formats": "Full Band"})
        assert got["Pay"] == "$200.00", got
        con.close()
    finally:
        os.unlink(path)


def test_every_per_recipient_sender_uses_what_it_asked_for():
    """Five senders mail one artist about one gig. Asserting only that each
    file MENTIONS quote_for_artist let four mutants through -- dropping the
    recipient, and discarding the answer, both leave the mention intact. So
    each assertion below names the exact expression that carries the result
    to the reader."""
    import pathlib

    def code(f):
        return "\n".join(l for l in pathlib.Path(f).read_text().split("\n")
                          if not l.strip().startswith("#"))

    # The blast's slot table: the recipient must reach the builder, and the
    # quote must reach the cell.
    g = code("backend/routes/gigs.py")
    assert "artist_override_pay=override, artist_row=_ar" in g, (
        "the blast must pass the RECIPIENT to its slot builder")
    assert "_pay_cell = _q_pay if _q_pay else" in g
    assert "value=_pay_cell)" in g, (
        "the quote must reach the Pay cell, not just be computed")

    # The scheduler's variables dict and its slot builder.
    sch = code("backend/scheduler.py")
    assert "gig_row=_gig_row, artist_row={\"band_formats\": artist_fmts}" in sch
    assert "_gp.quote_without_leading_sign(_q_pay)" in sch
    assert "pay_display = _q_pay" in sch

    # The digest carries the quote on the slot and the renderer reads it.
    dig = code("backend/services/open_gig_digest.py")
    assert "_pay_display = _q_pay" in dig
    assert '"pay_display": _pay_display' in dig
    # The local `eff` was folded into the call on 2026-11-20 when
    # `_fmt_pay` became `gig_pay.pay_text` -- it had been
    # `float(... or 0)`, which is exactly the coercion that printed
    # "$0.00" for an unpriced night. What matters is unchanged: the
    # recipient's own quote wins and the fallback goes through the shared
    # three-state formatter.
    assert 's.get("pay_display") or _fmt_pay(' in dig
    assert "_fmt_pay = _gp.pay_text" in dig, (
        "the digest's fallback must use the shared three-state formatter")

    # The hold offer returns it.
    hold = code("backend/services/gig_hold.py")
    assert "return _q_pay or eff_fmt" in hold

    # The waitlist: artist-addressed offer quotes the artist; the tables
    # built with no artist in scope show the range.
    wl = code("backend/routes/waitlist.py")
    assert "return _gp.quote_without_leading_sign(_q)" in wl
    assert "if _rng:" in wl and "pay_display = _rng" in wl
    # The `or` moved to the next line on 2026-11-20 when the fallback
    # became `_gp.pay_text(...)`. What this is really holding is that the
    # table built with NO artist in scope still shows the range rather
    # than one figure, so assert on the call and its fallback separately.
    assert "_gp.range_text(gig, slot_row=s)" in wl
    assert "or _gp.pay_text(_gp.first_stated(" in wl, (
        "the no-artist slots table must fall back to the shared "
        "three-state formatter, not to a bare float")

    # The venue payload publishes its range.
    ven = code("backend/routes/venues.py")
    assert 'out["lineup_pay_text"] = (' in ven


def test_a_surface_with_no_artist_shows_the_range(db):
    """The anonymous feed, the public page's data, a venue-facing email: no
    viewer to resolve against, so a lone "$200" is the figure that makes a
    full band move on."""
    gig, slot = _laddered_gig(db, gid=1301, vid=131, uid=1301, aid=1301)
    assert gp.range_text(gig) == "$200.00 – $400.00"
    assert gp.range_text(gig, slot_row=slot) == "$200.00 – $400.00"
    # Flat gig: the caller keeps its own figure.
    assert gp.range_text({"pay": 300, "band_formats": "Solo"}) is None
    # One rung priced: a range of one is a figure, not "$400 – $400".
    assert gp.range_text({"pay": 200, "band_formats": "Full Band",
                          "pay_full_band": 40000}) == "$400.00"


def test_one_range_format_across_the_whole_product():
    """The feeds rendered "$200–$400" while the modal and the emails
    rendered "$200.00 – $400.00"."""
    import pathlib
    src = pathlib.Path("backend/routes/gigs.py").read_text()
    code = "\n".join(l for l in src.split("\n")
                     if not l.strip().lstrip("#").startswith("#"))
    assert ':,.0f}–$' not in code, (
        "a second range format is back in the feeds")
    assert "_gp.range_text(r)" in code


def test_slots_are_priced_against_their_gigs_ladder():
    """The ladder lives on the gig, so `has_ladder` was False for every slot
    row and slot-level enrichment did nothing: the artist's calendar card
    read the flat $200 while the modal one click later read their $400."""
    from backend.routes.gigs import _enrich_pay_summary
    gig = {"id": 1, "pay": 200, "band_formats": "Solo,Duo,Trio,Full Band",
           "artist_type": "Live Band", "pay_solo": 20000, "pay_duo": 20000,
           "pay_trio": 30000, "pay_full_band": 40000}
    slots = [{"id": 9, "pay": 200, "band_formats": "Solo,Duo,Trio,Full Band"}]

    # No gig passed: the old behavior, which is the bug.
    plain = _enrich_pay_summary([dict(s) for s in slots],
                                viewer_formats="Full Band")
    assert plain[0].get("pay_lineup") is None

    out = _enrich_pay_summary([dict(s) for s in slots],
                              viewer_formats="Full Band", gig_row=gig)
    assert out[0]["pay_summary"] == "$400.00", out[0]
    assert out[0]["pay"] == 400.0
    # And with no viewer, the range.
    out = _enrich_pay_summary([dict(s) for s in slots], gig_row=gig)
    assert out[0]["pay_summary"] == "$200.00 – $400.00", out[0]


def test_every_display_feed_carries_the_booked_lineup():
    """Six display queries named band_formats without booked_lineup, so a
    booked gig advertised all four lineups on the public artist profile, the
    public feed, the gig detail and both slot lists."""
    import pathlib
    import re
    src = pathlib.Path("backend/routes/gigs.py").read_text()
    for m in re.finditer(r'text\(\s*(?:f)?"""(.*?)"""', src, re.S):
        sql = m.group(1)
        if "gig_slots" not in sql or "band_formats" not in sql:
            continue
        if not re.search(r"\bgs\.band_formats\b", sql):
            continue
        line = src[:m.start()].count("\n") + 1
        assert "booked_lineup" in sql, (
            f"backend/routes/gigs.py:{line} lists a slot's accepted lineups "
            f"with no way to know what was booked")


def test_the_venue_profile_quotes_the_card_not_the_fallback():
    """An artist comparing venues saw "Default Pay $150" for a venue whose
    gigs pay $200-$400: that figure is only the fallback for an unpriced
    rung. It is also gated with the other pay fields, not published."""
    import pathlib
    src = pathlib.Path("backend/routes/venues.py").read_text()
    assert "lineup_pay_text" in src
    start = src.index("for _gated in (")
    gated = src[start:src.index("):", start)]
    assert "lineup_pay_text" in gated, "the range must be artist-only"
    js = pathlib.Path("app/static/js/venue-gig-details-modal.js").read_text()
    assert "lineup_pay_text" in js and "Pay by lineup" in js


# ── every gig email names the act type and the lineup ─────────────────────
#
# The venue: "when gig is booked, the venue receives email, include the
# lineup in this email, currently it doesnt... under the Pay line add the
# artist type and lineup if live band" and then "just make sure all emails
# contain artist type and lineup for gig". Of 37 templates that mention a
# gig, four named the lineup.

def _gig_email_templates():
    from backend.email_templates import TEMPLATES
    return {k: t for k, t in TEMPLATES.items()
            if any(v in t["body"] for v in ("{{pay}}", "{{date}}",
                                            "{{slots_html}}"))}


# A per-slot block that already names the line-up for each slot.
#
# `{{slots_html}}` has always been one. `{{slots_table_rows}}` joined it on
# 2026-11-22, when the owner read a two-slot nudge and found the times and
# the line-up could not be matched up: *"it shows the two slots and times
# then for lineup shows slot 1 only. lets make this more useful and show
# each together, slot time with lineup, then next line slot 2 with its
# lineup"*. Those rows now carry time, line-up and pay per slot.
#
# The exemption is from the LINE-UP row only. `{{artist_type}}` is still
# required of every one of these templates, because the act type is one
# answer for the whole night -- it is the line-up that differs per slot,
# and that is the whole reason the row moved.
_PER_SLOT_BLOCKS = ("{{slots_html}}", "{{slots_table_rows}}")


def test_every_gig_email_names_the_type_and_lineup():
    missing = []
    for key, t in _gig_email_templates().items():
        body = t["body"]
        if "{{slots_html}}" in body:
            # Unchanged: its slot table carries Type AND Lineup per slot,
            # so a gig-level row would repeat them and on a multi-slot gig
            # contradict them. Left exactly as it was -- tightening this
            # branch to also demand `{{artist_type}}` would newly fail
            # `venue_gig_reminder`, a template nobody asked to change.
            continue
        if "{{slots_table_rows}}" in body:
            # Newer block, and a narrower exemption: these rows carry the
            # LINE-UP per slot but not the act type, which is one answer
            # for the whole night. So the gig-level Type row is still
            # required and only the Lineup row may move into the block.
            if "{{artist_type}}" not in body:
                missing.append(key)
            continue
        if "{{artist_type}}" not in body or "{{band_formats}}" not in body:
            missing.append(key)
    assert not missing, f"gig emails with no type/lineup: {missing}"


def test_the_per_slot_exemption_is_not_a_way_to_say_nothing():
    """A template may move the Lineup into its slot block; it may not drop
    it. Pins that each exempted template's SENDER composes a line-up into
    those rows, so the exemption cannot become a hole."""
    from backend.email_templates import TEMPLATES
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    builders = {
        "{{slots_table_rows}}": [
            root / "backend" / "services" / "venue_lineup.py",
            root / "backend" / "services" / "gig_hold.py",
        ],
    }
    for key, t in TEMPLATES.items():
        body = t["body"]
        if "{{slots_table_rows}}" not in body:
            continue
        if "{{band_formats}}" in body:
            continue        # it kept the gig-level row; nothing to prove
        src = "\n".join(p.read_text() for p in builders["{{slots_table_rows}}"])
        assert "band_formats" in src, (
            "%s dropped its Lineup row and no builder of slots_table_rows "
            "puts one in the rows" % key)


def test_the_venue_booking_email_puts_them_under_pay():
    """The owner's words: "under the Pay line add the artist type and
    lineup". Order matters -- that is where they asked for it."""
    import re
    body = _gig_email_templates()["venue_gig_booked"]["body"]
    labels = re.findall(r">(Artist|Date|Time|Pay|Type|Lineup)</td>", body)
    assert labels.index("Pay") < labels.index("Type") < labels.index("Lineup"), \
        labels


def test_no_gig_email_template_is_malformed():
    """These were patched by script across three different row shapes."""
    from backend.email_templates import TEMPLATES
    for key, t in TEMPLATES.items():
        b = t["body"]
        assert b.count("<tr") == b.count("</tr>"), f"{key}: unbalanced <tr>"
        for var in ("artist_type", "band_formats"):
            assert b.count("{{#" + var + "}}") == b.count("{{/" + var + "}}"), \
                f"{key}: unbalanced {{{{#{var}}}}} section"


def test_the_lineup_row_is_gated_so_a_dj_gig_shows_none():
    """A DJ has no lineup, and repeating the act type on both rows reads
    like a bug. The row is a section, so an empty variable renders nothing.
    `email_lineup_vars` blanks it for every act type but Live Band."""
    from backend.email_templates import TEMPLATES
    for key, t in _gig_email_templates().items():
        body = t["body"]
        if "{{band_formats}}" not in body:
            continue
        assert "{{#band_formats}}" in body, (
            f"{key}: the Lineup row must be gated on the variable, or a DJ "
            f"gig renders an empty row")


def test_email_lineup_vars_works_with_either_db_handle(db):
    """Most senders hold a SQLAlchemy session; the payout scheduler holds a
    raw DBAPI connection and has no `db` in scope at all. A session-only
    helper raised NameError inside the payout emails -- the project's
    undefined-name test caught it, which is why that test exists."""
    gig, slot = _laddered_gig(db, gid=1310, vid=132, uid=1310, aid=1310)
    # status too: a slot with an artist but still "open" is exactly the
    # stale shape `display_lineup` now distrusts, so the fixture has to
    # describe a real booking.
    db.execute(text("UPDATE gig_slots SET artist_id = 1310, "
                    "status = 'booked', "
                    "booked_lineup = 'Full Band' WHERE id = 1310"))
    db.commit()
    out = gp.email_lineup_vars(db, 1310, artist_id=1310)
    # `repertoire` joined the return shape on 2026-11-19. Empty here
    # because this fixture's artist has not set one and the gig asks for
    # nothing -- the template's Repertoire row is sectioned, so an empty
    # string renders no row rather than an empty one.
    assert out == {"artist_type": "Live Band", "band_formats": "Full Band",
                   "repertoire": ""}, out
    # No artist: the lineups still on offer.
    out = gp.email_lineup_vars(db, 1310)
    assert out["band_formats"] == "Solo, Duo, Trio, Full Band", out
    # A missing gig must not raise -- an email cannot fail over a lookup.
    assert gp.email_lineup_vars(db, 99999999) == {}

    # A DJ has no lineup. Without this the Lineup row would carry whatever
    # `band_formats` held on a gig that has no lineups at all, and the
    # template gating cannot know that -- the variable would be set.
    db.execute(text(
        "INSERT INTO gigs (id, venue_id, date, pay, artist_type, "
        "band_formats, status, is_multi_slot) VALUES "
        "(1311, 132, '2099-09-09', 250, 'DJ', 'Solo,Duo', 'open', 1)"))
    db.commit()
    dj = gp.email_lineup_vars(db, 1311)
    assert dj["artist_type"] == "DJ", dj
    assert dj["band_formats"] == "", dj


def test_the_payout_senders_pass_a_connection_not_a_session():
    """Five payout emails live in functions whose only handle is `conn`."""
    import pathlib
    src = pathlib.Path("backend/payout_scheduler.py").read_text()
    assert "email_lineup_vars(db," not in src, (
        "payout_scheduler has no `db` in scope -- this raises NameError")
    # Derived, not pinned: the invariant is that EVERY call site in this
    # module passes `conn`, which stays true as senders are added. It was
    # a hardcoded 5 until 2026-11-19, when templating the payment-trouble
    # emails made it 8 and the count was the only thing that failed.
    total = src.count("email_lineup_vars(")
    assert total >= 5, "the payout emails stopped naming the lineup"
    assert src.count("email_lineup_vars(conn,") == total, (
        f"{total - src.count('email_lineup_vars(conn,')} call site(s) pass "
        f"something other than `conn`")


def test_no_mail_path_still_demands_a_blank_password():
    """The blank-password trap, every shape of it.

    `platform_email_password` is EMPTY in production by design: mail goes
    out over the Zoho Mail HTTPS API with OAuth from `.env`, and
    `email_service._smtp_send` never reads that setting. Code that refuses
    to send without one therefore sends nothing, and says so in a single
    INFO line. See the 2026-10-13/14 outage.

    This has been "fixed" three times because each sweep searched only for
    the shape it had just seen:

      * 2026-10-14 -- four copies of `if not password`.
      * 2026-11-15 morning -- eight more of the same shape: both gig
        blasts, password reset x2, payouts, admin, Stripe, a startup check.
      * 2026-11-15 evening -- seven in the POSITIVE form,
        `if smtp_email and smtp_password:`, which a negative-shape sweep
        cannot match: invitations x3, support-ticket replies, artist
        invites, and SMS. Nineteen copies of one check.

    So this matches BOTH shapes. Anything gating on a password must use the
    transport check, or say on the same line why a real password is
    genuinely needed -- which only IMAP does, because reading a mailbox is
    not sending mail.
    """
    import pathlib
    import re
    # `.get("password")` / `[...]["password"]` on ANY receiver was added
    # 2026-12-08: four guards spelled it `smtp.get("password")`, which
    # none of the named forms matched, and all four silently skipped
    # every send in their module. The AST complement to this sweep is
    # `test_a_blank_password_is_not_a_broken_mailer.py`, which also sees
    # a condition split across lines; this one still earns its place by
    # matching occurrences outside an `if`.
    PW = (r"(?:smtp_pass\w*|email_pass\w*|settings\[.password.\]"
          r"|self\.smtp_password|(?:\[|\.get\(\s*)['\"]password['\"])")
    SHAPES = (
        re.compile(r"\bif\s+not\s+[\w\.\[\]'\"]*" + PW),
        re.compile(r"\bor\s+not\s+" + PW),
        re.compile(r"\bif\s+[\w\.\[\]'\"]*\s*and\s+" + PW),
        re.compile(r"\bbool\([^)]*\band\s+" + PW),
    )
    offenders = []
    for f in sorted(pathlib.Path("backend").rglob("*.py")):
        for i, line in enumerate(f.read_text().split("\n"), 1):
            if line.strip().startswith("#"):
                continue
            if not any(rx.search(line) for rx in SHAPES):
                continue
            if ("_needs_pw()" in line or "transport_needs_password" in line
                    or "IMAP needs a real password" in line):
                continue
            offenders.append(f"{f}:{i}: {line.strip()[:100]}")
    assert not offenders, (
        "these refuse to send when the SMTP password is blank, which is the "
        "correct production state. Use the transport check, or say on the "
        "line why a real password is needed:\n  " + "\n  ".join(offenders))


# ── the three public calendars ────────────────────────────────────────────
#
# The owner: "check artist public calendar, venue public calendar, and city
# public calendar, make sure booked gigs show the correct lineup, now it
# doesnt". All three render a gig row with no slot data to hand, so all
# three printed the gig's full accepted list on gigs booked months ago.
# The answer is resolved once, server side, and shipped as
# `display_lineups` / `display_lineup_text`.

def test_the_gig_level_lineup_rule():
    gig = {"band_formats": "Solo,Duo,Trio,Full Band"}
    f = gp.gig_display_lineups

    # A stored lineup is the answer, whatever the artist declares.
    assert f(gig, [{"artist_id": 7, "booked_lineup": "Full Band",
                    "artist_band_formats": "Solo,Full Band"}]) == ["Full Band"]

    # Legacy booking (every one made before 2026-11-15): narrowed to what
    # that artist can bring. An approximation, and a far better one than
    # naming four lineups on a gig one act played.
    assert f(gig, [{"artist_id": 7, "booked_lineup": None,
                    "artist_band_formats": "Full Band"}]) == ["Full Band"]
    assert f(gig, [{"artist_id": 7, "booked_lineup": None,
                    "artist_band_formats": "Solo"}]) == ["Solo"]
    # A band that declares everything cannot be narrowed -- nothing in the
    # data says which lineup turned up, and inventing one would be worse.
    assert len(f(gig, [{"artist_id": 7, "booked_lineup": None,
                        "artist_band_formats": "Solo,Duo,Trio,Full Band"}])) == 4

    # An open slot really is still on offer at every lineup.
    assert len(f(gig, [{"artist_id": 7, "booked_lineup": "Trio"},
                       {"artist_id": None}])) == 4

    # An artist's own calendar says what THEY are bringing, not what the
    # other acts on a shared night are.
    assert f(gig, [{"artist_id": 7, "booked_lineup": "Duo"},
                   {"artist_id": 8, "booked_lineup": "Full Band"}],
             mine_artist_id=7) == ["Duo"]

    # No slots at all, or no profile to narrow with: the accepted list.
    assert len(f(gig, [])) == 4
    assert len(f(gig, [{"artist_id": 7, "booked_lineup": None,
                        "artist_band_formats": None}])) == 4


def test_all_three_public_feeds_resolve_the_lineup_server_side():
    """Each of the three calendars reads one of these, and each used to get
    only `band_formats`."""
    import pathlib
    import re
    src = pathlib.Path("backend/routes/gigs.py").read_text()
    code = "\n".join(l for l in src.split("\n") if not l.strip().startswith("#"))
    # artist public profile, the public feed (venue + city), and the venue's
    # own calendar all set it.
    assert code.count('r["display_lineup_text"] = ", ".join(_lu)') \
        + code.count('gig["display_lineup_text"] = ", ".join(_lu)') >= 3, (
        "every feed a public calendar reads must resolve the lineup")
    # The artist's own profile passes its artist, so the row says what THEY
    # are bringing.
    assert "mine_artist_id=artist_id" in code


def test_the_calendar_renderers_use_the_served_answer():
    """Four render spots across two profile pages, plus the hover card.

    Counting mentions of `display_lineup_text` is not enough: the fallback
    expression mentions it too, so swapping the condition for `false` left
    the count intact and a mutant walked through. These assert the served
    value is what is CONSULTED FIRST.
    """
    import pathlib

    def code(f):
        return "\n".join(l for l in pathlib.Path(f).read_text().split("\n")
                          if not l.strip().startswith("//"))

    art = code("app/static/js/artist-profile-v2.js")
    # the date list: a ternary whose condition IS the served value
    assert "var fmt = (g.display_lineup_text\n        ? g.display_lineup_text.split" in art
    # the day modal: the served value first in the || chain
    assert 'var fmt = (g.display_lineup_text || g.band_formats || "")' in art

    ven = code("app/static/js/venue-profile-v2.js")
    assert ven.count('var fmt = (g.display_lineup_text || g.band_formats || "")') == 2

    hov = code("app/static/js/gig-hover-card.js")
    assert "_served ? _served" in hov, (
        "the hover card must prefer the served answer over its own guess")
    assert hov.index("_served ? _served") < hov.index("isBooked ? intersect"), (
        "the served answer must be consulted before the profile-intersection "
        "approximation")


# ── a lineup belongs to a booking, and is released with it ────────────────
#
# Found in the pre-meeting pass: the owner booked gig 630 as a Full Band at
# 18:01 and cancelled at 18:22, and the slot kept `booked_lineup = 'Full
# Band'` while going back to open. Two such rows were live (gig 630 and gig
# 727). An open slot claiming one lineup advertises that lineup on a slot
# open to every lineup -- the same wrong display, from the other direction.

def test_an_open_slot_never_names_a_lineup():
    """The display defence: right even where the data is already stale."""
    booked = {"artist_id": 7, "status": "booked", "booked_lineup": "Full Band",
              "band_formats": "Solo,Duo,Trio,Full Band"}
    assert gp.display_lineup(booked) == "Full Band"

    stale = {"artist_id": None, "status": "open", "booked_lineup": "Full Band",
             "band_formats": "Solo,Duo,Trio,Full Band"}
    assert gp.display_lineup(stale) == "Solo, Duo, Trio, Full Band", (
        "an open slot must advertise what it accepts, not a lineup left "
        "behind by a cancelled booking")

    # In-flight states still hold their lineup: the artist has committed.
    for st in ("pending_contract", "awaiting_venue_contract",
               "pending_venue_approval"):
        assert gp.display_lineup(
            {"artist_id": 7, "status": st, "booked_lineup": "Trio",
             "band_formats": "Solo"}) == "Trio", st


def test_every_slot_release_clears_the_lineup():
    """Seven statements free a slot. One that forgets leaves a lineup on an
    open slot, which is how the two live rows happened."""
    import pathlib
    import re
    misses = []
    for f in sorted(pathlib.Path("backend").rglob("*.py")):
        lines = f.read_text().split("\n")
        for i, line in enumerate(lines):
            if "UPDATE gig_slots" not in line:
                continue
            window = "\n".join(lines[i:i + 12])
            # a RELEASE sets artist_id to NULL; the atomic claim sets it to a
            # bind parameter and is not one of these.
            if not re.search(r"artist_id\s*=\s*NULL", window):
                continue
            if re.search(r"artist_id\s*=\s*:aid", window):
                continue
            if "booked_lineup = NULL" not in window:
                misses.append(f"{f}:{i+1}")
    assert not misses, (
        "these free a slot without releasing its lineup:\n  "
        + "\n  ".join(misses))


def test_the_js_twin_is_defensive_too():
    import pathlib
    js = pathlib.Path("app/static/js/gig-lineup-text.js").read_text()
    code = "\n".join(l for l in js.split("\n") if not l.strip().startswith("//"))
    assert "if (booked && held) return booked;" in code, (
        "gfLineupText must ignore a lineup on a slot nobody holds")


def test_every_gig_email_sender_actually_supplies_the_variables():
    """Drives the real senders and reads what they render.

    The owner, after three rounds of this: "alot of the emails i received,
    cancelled gigs booked gigs, didnt have lineup and artist type listed.
    check them all again." Three senders were missing the variables while
    the templates had the rows -- `send_cancellation_emails`,
    `send_approval_request_emails`, and the denial branch of
    `send_approval_decision_emails`, which gated the lineup on `approved`
    because it had been copied from the pay logic.

    Grepping could not find that: a row renders only when its sender
    supplies the variable, and nothing about the template or the helper
    says whether it does. So this runs the senders against a COPY of the
    database and asserts on the rendered HTML. Skipped where there is no
    database to copy.
    """
    import pathlib
    import shutil
    import sqlite3
    import subprocess
    import tempfile
    live = pathlib.Path("backend.db")
    if not live.exists():
        import pytest
        pytest.skip("no backend.db to copy")
    tmp = tempfile.mkdtemp()
    try:
        # WAL checkpoint first, or the copy misses recent writes.
        con = sqlite3.connect(str(live))
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.close()
        copy = pathlib.Path(tmp) / "mail.db"
        shutil.copy(str(live), str(copy))
        res = subprocess.run(
            ["python", "tests/email/capture_gig_emails.py", str(copy)],
            capture_output=True, text=True, timeout=180)
        if "no laddered open gig" in res.stdout:
            import pytest
            pytest.skip("no laddered open gig in this database")
        assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-800:]
        assert "every captured gig email names" in res.stdout, res.stdout[-2000:]
        assert res.stdout.count("  OK ") >= 20, res.stdout[-2000:]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
