"""The rate card has an off switch, and a zero rung is not a price.

Two reports, 2026-11-20, and they are the same root cause seen from
different ends.

**The switch.** *"clicking this option off now, doesn't save. erasing all
of my 0 for these fields, I can then uncheck the checkbox and it saves.
you talked about this, so i guess makes sense, if there are values in
there, user wants those so you can't turn it off. ideally, if they do
have values in here, but they uncheck the option, the option should be
off. the values can be stored but we don't use them."*

The checkbox was derived from `bool(rate_card)`, so "off" and "no values"
were one state: the only way to express off was to delete the venue's
prices. `venues.rate_card_enabled` is the switch now and the rows are
just data.

**The zero rung.** *"i turned the other pay fields off, unchecked option,
but the draft gig i set up before this, still shows the $0 under Full
Band, no matter what i do."*

They had set cells to 0 while testing, and a gig SNAPSHOTS the card at
creation -- deliberately, so that editing the card cannot re-price a
published gig -- so switching the venue's card off could never reach a
gig already carrying `pay_full_band = 0`. Fixed in `ladder_from_row`, the
one reader every pricing surface goes through, so every existing gig with
a stored zero went inert at once rather than needing a migration.
"""
import pathlib
import types

import pytest
from sqlalchemy import text

from backend.services import gig_pay as gp

ROOT = pathlib.Path(__file__).resolve().parent.parent


# ── NULL is the absence of a price; ZERO is a price ───────────────────
#
# 2026-11-20, the owner, reversing a rule written earlier the same day:
#
#   *"i think 0 should be a legitimate value. maybe charity gig so both
#   agree on 0 gig fee... TBD means artist knows no price set yet, or venue
#   uses ticket system so nobody lnows until show is over and they count
#   the door"*
#
# The rule these tests replace treated a zero rung as absent. It was aimed
# at a real complaint -- a gig reading "$0 under Full Band" after the venue
# switched its rate card off -- but the figure on that screen never came
# from the gig's stored rungs: `gig-pay-ladder.js` was reading
# `default_pay_cents` off a card the GET returns even while disabled. Fixed
# where it happened. No gig in the database carries a zero rung, so the rule
# only ever had the power to mislabel a future charity night as unpriced.

@pytest.mark.parametrize("row,expected", [
    # A free night, priced by lineup. Unusual, and the venue's to make.
    ({"pay_solo": 0, "pay_duo": 0, "pay_trio": 0, "pay_full_band": 0},
     {"Solo": 0, "Duo": 0, "Trio": 0, "Full Band": 0}),
    # Zero beside real figures: one lineup plays for nothing, two are
    # priced, one has no answer yet. All three states on one gig.
    ({"pay_solo": 20000, "pay_duo": 0, "pay_trio": None,
      "pay_full_band": 40000},
     {"Solo": 20000, "Duo": 0, "Full Band": 40000}),
    ({"pay_full_band": 0}, {"Full Band": 0}),
    # NULL is the absence, and it is what every gig in the database
    # actually carries.
    ({"pay_solo": None, "pay_duo": None}, {}),
    ({}, {}),
    # Negative is neither a price nor an absence. Nothing writes one; a
    # ladder carrying one would quote a negative fee.
    ({"pay_solo": -100}, {}),
])
def test_zero_is_a_price_and_null_is_not(row, expected):
    assert gp.ladder_from_row(row) == expected


def test_a_free_gig_still_advertises_itself_as_free():
    """A charity night has a ladder and a range, and both say zero. The
    alternative -- treating it as unpriced -- tells an artist "no price set
    yet" about a gig whose price both sides agreed on."""
    zero = {"pay_solo": 0, "pay_duo": 0, "pay_trio": 0,
            "pay_full_band": 0, "pay": 0}
    assert gp.has_ladder(zero) is True
    assert gp.ladder_for(zero) == {
        "Solo": 0, "Duo": 0, "Trio": 0, "Full Band": 0}
    assert gp.range_text(zero) is not None, (
        "a free gig that publishes no range reads as one with no price set")


def test_a_gig_that_prices_nothing_has_no_ladder():
    """The other side of the same rule: NULL rungs mean the flat `pay`
    governs, which is every gig that existed before any of this."""
    nulls = {"pay_solo": None, "pay_duo": None, "pay_trio": None,
             "pay_full_band": None, "pay": 200}
    assert gp.has_ladder(nulls) is False
    assert gp.range_text(nulls) is None
    assert gp.ladder_for(nulls) == {}


def test_a_slot_that_prices_itself_at_zero_keeps_that_price():
    """`_slot_ladder` delegates to `ladder_from_row`, so it inherits this --
    asserted rather than assumed, because a slot that prices itself is the
    shape that keeps being missed in this module.

    This is the one that costs money if it goes the other way: an opener
    booked for nothing on a night whose headliner gets $200, re-priced at
    $200 because the slot's zero read as "says nothing"."""
    slot = {"pay_solo": 0, "pay_duo": 0, "pay_trio": 0, "pay_full_band": 0}
    gig = {"pay_solo": 20000, "pay_duo": 20000,
           "pay_trio": 20000, "pay_full_band": 20000}
    assert gp.ladder_for(gig, slot) == {
        "Solo": 0, "Duo": 0, "Trio": 0, "Full Band": 0}

    # And a slot that genuinely prices nothing still defers to the gig.
    silent = {"pay_solo": None, "pay_duo": None,
              "pay_trio": None, "pay_full_band": None}
    assert gp.ladder_for(gig, silent) == {
        "Solo": 20000, "Duo": 20000, "Trio": 20000, "Full Band": 20000}


# ── the switch ────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def rc_db():
    import os
    import subprocess
    import sys
    import tempfile

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    tmp = tempfile.mkdtemp(prefix="gigsfill-rc-")
    path = os.path.join(tmp, "rc.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); "
         "os.environ['GIGSFILL_DB_PATH'] = %r; "
         "from backend.db import setup_database; setup_database()"
         % (str(ROOT), path)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    engine = create_engine("sqlite:///" + path)
    db = sessionmaker(bind=engine)()
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password)
        VALUES (7600, 'RC', 'Owner', 'rc@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state,
                            default_pay_dollars)
        VALUES (7601, 7600, 'Switch Room', 'Nashville', 'TN', 200)"""))
    db.commit()
    yield db
    db.close()
    engine.dispose()


def _put(db, payload):
    from backend.routes.lineup_fees import put_rate_card
    return put_rate_card(7601, payload,
                         user=types.SimpleNamespace(id=7600), db=db)


def _get(db):
    from backend.routes.lineup_fees import get_rate_card
    return get_rate_card(7601, user=types.SimpleNamespace(id=7600), db=db)


def test_turning_it_off_saves_and_keeps_the_values(rc_db):
    """The whole of the request: *"the values can be stored but we don't
    use them."*"""
    _put(rc_db, {"enabled": True,
                 "live_band": {"Solo": "200", "Duo": "250",
                               "Trio": "300", "Full Band": "400"},
                 "single": {}})
    assert _get(rc_db)["configured"] is True
    assert gp.rate_card(rc_db, 7601).get("Live Band", {}).get("Solo") == 20000

    # Off, with the inputs hidden so the client sends no cells -- which
    # is exactly the case that used to delete them.
    _put(rc_db, {"enabled": False, "live_band": {}, "single": {}})

    got = _get(rc_db)
    assert got["configured"] is False, "the switch did not save as off"
    assert got["has_values"] is True, (
        "the venue's prices were deleted by switching the card off — this "
        "is the destructive version of the bug")
    assert got["live_band"]["Solo"] == 20000, (
        "the form can no longer show the stored figure")

    # ...and nothing prices from it.
    assert gp.rate_card(rc_db, 7601) == {}, (
        "a switched-off card is still pricing gigs")
    assert gp.ladder_for_new_gig(rc_db, 7601, "Live Band") == {}, (
        "a new gig would still snapshot the disabled ladder")


def test_turning_it_back_on_restores_the_same_prices(rc_db):
    _put(rc_db, {"enabled": True,
                 "live_band": {"Solo": "200", "Duo": "250",
                               "Trio": "300", "Full Band": "400"},
                 "single": {}})
    assert gp.ladder_for_new_gig(rc_db, 7601, "Live Band") == {
        "pay_solo": 20000, "pay_duo": 25000,
        "pay_trio": 30000, "pay_full_band": 40000}


def test_an_older_client_that_omits_the_flag_keeps_the_card_on(rc_db):
    """Saving cells has always meant "use these", so a payload with no
    `enabled` must not switch a venue's card off behind its back."""
    _put(rc_db, {"enabled": False, "live_band": {}, "single": {}})
    assert _get(rc_db)["configured"] is False
    _put(rc_db, {"live_band": {"Solo": "150"}, "single": {}})   # no flag
    assert _get(rc_db)["configured"] is True
    assert gp.rate_card(rc_db, 7601)["Live Band"]["Solo"] == 15000


def test_the_form_sees_the_values_but_nothing_else_does(rc_db):
    """`include_disabled` is opt-in, and only the form opts in. The
    default being the safe one is what stops a future consumer pricing
    from a disabled card by forgetting a flag."""
    _put(rc_db, {"enabled": False, "live_band": {}, "single": {}})
    assert gp.rate_card(rc_db, 7601) == {}
    assert gp.rate_card(rc_db, 7601, include_disabled=True) != {}


def test_switching_off_does_not_repricing_open_gigs(rc_db):
    """`apply_card_to_open_gigs` must not run while the card is off --
    and `ladder_for_new_gig` would return {} anyway, so a run would
    either do nothing or, worse, write zeros."""
    out = _put(rc_db, {"enabled": False, "live_band": {}, "single": {}})
    assert (out or {}).get("applied", 0) == 0


def test_the_flag_defaults_off_but_the_backfill_turns_it_on(rc_db):
    """Migration safety: before today the checkbox MEANT "has rows", so
    the backfill sets the flag for every venue that already has fees.
    Nobody's pricing moves on deploy."""
    db = rc_db
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state)
        VALUES (7602, 7600, 'Fresh Room', 'Nashville', 'TN')"""))
    db.commit()
    assert gp.rate_card_enabled(db, 7602) is False, (
        "a brand-new venue starts with the card off, so it uses its flat "
        "Default Pay")
    src = (ROOT / "backend" / "db.py").read_text()
    assert "backfill_rate_card_enabled_done" in src, "no guarded backfill"
    i = src.index("backfill_rate_card_enabled_done")
    window = src[max(0, i - 900):i + 600]
    assert "rate_card_enabled = 1" in window
    assert "venue_default_fees" in window, (
        "the backfill does not key off existing fees, so it cannot "
        "reproduce the old derived meaning")


def test_the_flag_is_unreadable_as_off():
    """Conservative direction: a venue falls back to its single Default
    Pay, which is what every venue had before rate cards existed."""
    class _Broken:
        def execute(self, *a, **k):
            raise RuntimeError("db down")

    assert gp.rate_card_enabled(_Broken(), 1) is False
    assert gp.rate_card(_Broken(), 1) == {}


# ── the UI sends the switch ───────────────────────────────────────────

def test_the_checkbox_saves_itself():
    js = (ROOT / "app/static/js/venue.edit.js").read_text()
    i = js.index('toggle.addEventListener("change"')
    handler = js[i:js.index("});", i)]
    assert "saveCard" in handler, (
        "unticking the box only collapses the section, so it still cannot "
        "be saved — the reported bug")
    assert "enabled: !!toggle.checked" in js, (
        "the save does not send the switch, so the server cannot tell off "
        "from an older client")


def test_writing_prices_switches_the_card_on(rc_db):
    """The rule that keeps the creation path honest.

    `create_venue` calls `gig_pay.set_rate_card` directly, not the edit
    page's PUT. Without this, a venue that fills in Solo/Duo/Trio/Full
    Band at signup stores all four and the site prices from none of them
    -- the reported bug (*"i created a new venue, aztec...and the new pay
    fields did not come through"*) in its silent form, where the figures
    are there and simply never read.
    """
    db = rc_db
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state)
        VALUES (7603, 7600, 'Signup Room', 'Nashville', 'TN')"""))
    db.commit()
    assert gp.rate_card_enabled(db, 7603) is False, "starts off"

    gp.set_rate_card(db, 7603, [("Live Band", "Full Band", 40000)])
    db.commit()
    assert gp.rate_card_enabled(db, 7603) is True, (
        "the venue's prices are stored but switched off, so nothing "
        "prices from them")
    assert gp.rate_card(db, 7603)["Live Band"]["Full Band"] == 40000


def test_clearing_the_card_does_not_answer_the_switch(rc_db):
    """An empty write means "no prices", which `rate_card()` already
    reports as {}. Leaving the flag alone keeps one question in one
    place: `set_rate_card_enabled` is the only thing that turns the card
    off, so a clear cannot silently undo an explicit on."""
    db = rc_db
    _put(db, {"enabled": True, "live_band": {"Solo": "200"}, "single": {}})
    assert gp.rate_card_enabled(db, 7601) is True
    gp.set_rate_card(db, 7601, [])
    db.commit()
    assert gp.rate_card_enabled(db, 7601) is True, (
        "clearing the cells also flipped the switch")
    assert gp.rate_card(db, 7601) == {}, "and there is nothing to price from"
