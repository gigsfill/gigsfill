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


# ── there is no switch any more ───────────────────────────────────────
#
# It existed for about twelve hours. The owner asked for it on 2026-11-20:
#
#     *"if they do have values in here, but the uncheck the option, the
#     option should be off. the values can be stored but we don't use
#     them."*
#
# and then asked the better question the same evening:
#
#     *"why did we implement the option ... why not just always have this
#     available, Default pay is fine, but the user always has the
#     individual pay areas available if they want to use them"*
#
# Right: a blank cell ALREADY means "use Default Pay", so the switch was a
# second way to say the same thing — and two ways to say one thing is
# precisely what produced the "$0 under Full Band" bug, where the checkbox
# was derived from `bool(rate_card)` and "off" and "empty" were one state.
#
# One rule per field now: a cell with a figure prices that lineup, a blank
# cell falls back to Default Pay, and a blank Default Pay is TBD. The tests
# below hold that, and hold that the removal did not leave a trapdoor.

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
                            default_pay_dollars, default_pay_cents)
        VALUES (760, 7600, 'Rate Card Room', 'Nashville', 'TN', 150, 0)"""))
    db.commit()
    yield db
    db.close()


CELLS = [("Live Band", "Solo", 20000), ("Live Band", "Duo", 25000),
         ("Live Band", "Trio", 30000), ("Live Band", "Full Band", 40000)]


def test_the_card_is_always_available(rc_db):
    """`rate_card_enabled` answers True unconditionally, so no consumer can
    be handed an empty card by a flag. Including the venue that has never
    stored a cell: there is nothing to switch off."""
    assert gp.rate_card_enabled(rc_db, 760) is True
    assert gp.rate_card_enabled(rc_db, 999999) is True
    assert gp.rate_card_enabled(None, 760) is True


def test_stored_prices_are_used_with_no_flag_to_set(rc_db):
    """Write the cells and they price gigs. There is no second step."""
    gp.set_rate_card(rc_db, 760, CELLS)
    rc_db.commit()
    card = gp.rate_card(rc_db, 760)
    assert card["Live Band"] == {"Solo": 20000, "Duo": 25000,
                                 "Trio": 30000, "Full Band": 40000}
    # And the gated default is the same as the form's view now -- the
    # `include_disabled` parameter is vestigial.
    assert gp.rate_card(rc_db, 760, include_disabled=True) == card


def test_clearing_a_cell_is_how_a_venue_stops_using_it(rc_db):
    """The replacement for unticking. A blank cell is not stored at all, so
    that lineup falls back to Default Pay -- which is the rule the form has
    always printed under the heading."""
    gp.set_rate_card(rc_db, 760, CELLS)
    rc_db.commit()
    # Clear Solo only.
    gp.set_rate_card(rc_db, 760, [("Live Band", "Solo", None)]
                     + [c for c in CELLS if c[1] != "Solo"])
    rc_db.commit()
    card = gp.rate_card(rc_db, 760)
    assert "Solo" not in card["Live Band"], card
    assert card["Live Band"]["Trio"] == 30000

    # The fallback: Solo resolves to the venue's Default Pay.
    ladder = gp.ladder_for_new_gig(rc_db, 760, "Live Band")
    assert ladder["pay_solo"] == 15000, ladder
    assert ladder["pay_trio"] == 30000, ladder


def test_clearing_every_cell_leaves_nothing_behind(rc_db):
    """Emptying the whole card is the full equivalent of switching it off,
    and it must actually delete -- a card that "looks" cleared while rows
    survive is the state the switch used to hide."""
    gp.set_rate_card(rc_db, 760, CELLS)
    rc_db.commit()
    gp.set_rate_card(rc_db, 760, [(at, l, None) for at, l, _ in CELLS])
    rc_db.commit()
    assert gp.rate_card(rc_db, 760) == {}
    assert gp.rate_card(rc_db, 760, include_disabled=True) == {}
    n = rc_db.execute(
        text("SELECT COUNT(*) FROM venue_default_fees WHERE venue_id = 760")
    ).scalar()
    assert n == 0


def test_setting_the_flag_is_a_no_op_that_cannot_hide_a_card(rc_db):
    """`set_rate_card_enabled` is kept as a stub so its callers need no
    edit. If it ever wrote the column again, a stale 0 in the database
    would start hiding stored fees -- which is the regression to refuse."""
    gp.set_rate_card(rc_db, 760, CELLS)
    rc_db.commit()
    assert gp.set_rate_card_enabled(rc_db, 760, False) is None
    rc_db.commit()
    assert gp.rate_card(rc_db, 760)["Live Band"]["Trio"] == 30000
    assert gp.rate_card_enabled(rc_db, 760) is True


def test_a_stale_zero_in_the_column_hides_nothing(rc_db):
    """The data left over from the switch's twelve hours. Aztec sat at 0
    with no cells; any venue could have sat at 0 WITH cells. Neither may
    suppress anything now."""
    gp.set_rate_card(rc_db, 760, CELLS)
    rc_db.execute(text("UPDATE venues SET rate_card_enabled = 0 WHERE id = 760"))
    rc_db.commit()
    assert gp.rate_card_enabled(rc_db, 760) is True
    assert gp.rate_card(rc_db, 760)["Live Band"]["Full Band"] == 40000
    assert gp.ladder_for_new_gig(rc_db, 760, "Live Band")["pay_full_band"] == 40000


def test_the_api_reports_the_card_as_available(rc_db):
    """`configured` is what the form used to drive its checkbox from. The
    checkbox is gone; the key stays True so an older cached page does not
    collapse the block it can no longer reveal."""
    import types
    from backend.routes import lineup_fees as lf
    gp.set_rate_card(rc_db, 760, CELLS)
    rc_db.commit()
    out = lf.get_rate_card(760, user=types.SimpleNamespace(id=7600,
                                                           is_admin='false'),
                           db=rc_db)
    assert out["configured"] is True
    assert out["live_band"]["Trio"] == 30000
    assert out["default_pay_cents"] == 15000


# ── the UI no longer has a checkbox to send ───────────────────────────

def test_the_edit_page_has_no_rate_card_checkbox():
    """The nine fields are always on screen. A leftover checkbox is worse
    than none: it would read as a control and do nothing."""
    html = (ROOT / "app/venue-edit.html").read_text()
    assert 'id="rateCardToggle"' not in html, (
        "the rate-card checkbox is back in the markup")
    assert 'id="rateCardBlock"' in html
    assert 'class="hidden"' not in html.split('id="rateCardBlock"')[1][:80], (
        "the fee block still ships collapsed")

    js = (ROOT / "app/static/js/venue.edit.js").read_text()
    code = "\n".join(l for l in js.split("\n")
                      if not l.strip().startswith("//"))
    assert "rateCardToggle" not in code, (
        "venue.edit.js still wires a checkbox that does not exist")


def test_writing_prices_no_longer_touches_any_flag(rc_db):
    """`set_rate_card` used to switch the card ON when it wrote a cell,
    because `create_venue` could otherwise store a signup venue's rungs and
    price from none of them. With no flag there is nothing to get wrong."""
    src = (ROOT / "backend/services/gig_pay.py").read_text()
    code = "\n".join(l for l in src.split("\n")
                      if not l.strip().startswith("#"))
    body = code[code.index("def set_rate_card(db"):]
    # `set_rate_card` is the last function in the module, so there may be
    # no following `def` to slice to -- which is what made the first
    # version of this test raise ValueError instead of failing.
    _nxt = body.find("\ndef ")
    if _nxt != -1:
        body = body[:_nxt]
    assert "set_rate_card_enabled" not in body, (
        "set_rate_card flips a flag again")

    gp.set_rate_card(rc_db, 760, CELLS)
    rc_db.commit()
    assert gp.rate_card(rc_db, 760)["Live Band"]["Solo"] == 20000
