"""A booked slot is not still on offer, so it does not quote a range.

2026-11-18, the owner: *"Gig Details modal, the Pay is still showing the gig
range, not the actual pay for whatever the artist is or chose when
booking."*

Measured on gig 759, a completed two-act night on a ladder of
$5 / $5 / $10 / $10 whose slots were booked at **$15.00 and $10.00** --
the $15 because a preferred-artist override raised it above every rung.
The gig details modal rendered **"$5.00 – $10.00" for both of them**: not
merely a range where a figure belonged, but a range that does not contain
what either act is being paid.

**Two causes, one symptom.**

1. The ladder branch of `_enrich_pay_summary` assigns `pay_summary` from
   `published_range_cents` for any row with a ladder, booked or not. Note
   where the guard was missing: `gig-modal.js` already refuses to compute a
   client-side range over a booked slot (its comment says a range there
   "reads as 'we still don't know what this pays' about a gig that is
   booked") -- but `window.formatPaySummary` returns a backend
   `pay_summary` **verbatim**, so the string built server-side beat that
   guard on every surface at once. A frontend guard cannot defend against
   a backend that hands it the wrong answer.

2. At the gig level the figure was computed and then thrown away.
   `list_venue_gigs` ran `settled_pay_text` -- the 2026-11-15 fix for
   exactly this on the public calendars -- and *then* called
   `_enrich_pay_summary(gig)`, whose ladder branch overwrote it. Settled
   "$10.00 – $15.00" in, published "$5.00 – $10.00" out. The other two
   callers of `settled_pay_text` already ran in the right order, which is
   why only this one was wrong.

**What a booked slot is worth** is `slot.pay`: booking writes the rung it
settled on into that column, override included. So the answer is the one
`format_pay_summary_with_sign` already gives, door terms and all.
"""
import pytest
from sqlalchemy import text

from backend.routes.gigs import _enrich_pay_summary
from backend.services import gig_pay as gp

# The shape of gig 759: a ladder whose top rung is BELOW what one slot was
# actually booked at, which is what makes a range here indefensible.
LADDER = {"artist_type": "Live Band", "band_formats": "Solo,Duo,Trio,Full Band",
          "pay": 5, "pay_solo": 500, "pay_duo": 500,
          "pay_trio": 1000, "pay_full_band": 1000}


def _slot(**kw):
    # `artist_type` + `band_formats` are on the base because a real slot row
    # carries them and the viewer-narrowing branch needs both to resolve a
    # rung -- `lineups_apply` refuses a row that does not STATE Live Band.
    base = {"slot_number": 1, "status": "open", "artist_id": None,
            "booked_lineup": None, "pay": 10.0, "deal_type": None,
            "artist_type": "Live Band",
            "band_formats": "Solo,Duo,Trio,Full Band"}
    base.update(kw)
    return base


# ── the slot ──────────────────────────────────────────────────────────────

def test_a_booked_slot_shows_what_it_was_booked_at():
    rows = [_slot(status="booked", artist_id=3, booked_lineup="Full Band", pay=15.0)]
    _enrich_pay_summary(rows, gig_row=LADDER)
    assert rows[0]["pay_summary"] == "$15.00"


def test_the_figure_can_sit_above_every_rung_and_is_still_the_figure():
    """The override case. $15.00 is outside $5.00-$10.00 entirely, so the
    range was not even a loose description of the truth."""
    rows = [_slot(status="booked", artist_id=3, booked_lineup="Full Band", pay=15.0)]
    _enrich_pay_summary(rows, gig_row=LADDER)
    lo, hi = rows[0]["pay_low_cents"], rows[0]["pay_high_cents"]
    assert (lo, hi) == (500, 1000)                 # the ladder is unchanged
    assert rows[0]["pay_summary"] == "$15.00"      # and is not what we quote


def test_an_open_slot_still_shows_the_range():
    """The range is TRUE of an open slot and must stay -- that is the whole
    point of pricing by lineup."""
    rows = [_slot()]
    _enrich_pay_summary(rows, gig_row=LADDER)
    assert rows[0]["pay_summary"] == "$5.00 – $10.00"


def test_a_slot_with_an_artist_but_no_lineup_named_is_still_booked():
    rows = [_slot(status="booked", artist_id=3, pay=10.0)]
    _enrich_pay_summary(rows, gig_row=LADDER)
    assert rows[0]["pay_summary"] == "$10.00"


def test_a_lineup_named_with_no_artist_yet_is_also_settled():
    """A slot mid-booking carries `booked_lineup` before the artist lands."""
    rows = [_slot(booked_lineup="Trio", pay=10.0)]
    _enrich_pay_summary(rows, gig_row=LADDER)
    assert rows[0]["pay_summary"] == "$10.00"


def test_a_partial_row_that_says_neither_keeps_the_range():
    """`row_says_booked` reads only what the row STATES. Contracts selects
    deal terms plus the pricing columns and no booking columns at all;
    reading that silence as booked would reprice every one of them."""
    assert gp.row_says_booked({"pay": 10.0}) is False
    rows = [{"pay": 10.0, **{k: v for k, v in LADDER.items() if k.startswith("pay_")}}]
    _enrich_pay_summary(rows, gig_row=LADDER)
    assert rows[0]["pay_summary"] == "$5.00 – $10.00"


def test_an_artists_own_rung_does_not_replace_what_they_were_booked_at():
    """The viewer branch resolves the asking artist's best rung and assigns
    it to BOTH `pay_summary` and `pay` -- correct for a slot they are
    deciding on, wrong for one they already hold."""
    rows = [_slot(status="booked", artist_id=3, booked_lineup="Full Band", pay=15.0)]
    _enrich_pay_summary(rows, gig_row=LADDER, viewer_formats="Solo")
    assert rows[0]["pay_summary"] == "$15.00"
    assert float(rows[0]["pay"]) == 15.0
    # Still narrowed for a slot that IS on offer.
    open_rows = [_slot()]
    _enrich_pay_summary(open_rows, gig_row=LADDER, viewer_formats="Solo")
    assert open_rows[0]["pay_summary"] == "$5.00"


def test_door_terms_survive_on_a_booked_slot():
    rows = [_slot(status="booked", artist_id=3, booked_lineup="Full Band",
                  pay=50.0, deal_type="door", door_pct=20, guarantee_cents=5000)]
    _enrich_pay_summary(rows, gig_row=LADDER)
    assert "guarantee" in rows[0]["pay_summary"]
    assert "20% of door" in rows[0]["pay_summary"]
    assert rows[0]["is_door_deal"] is True


def test_a_flat_gig_is_untouched():
    """No ladder, so the branch is never entered. Pinned because every
    laddered-pay fix so far has had to prove it changes nothing here."""
    flat = {"artist_type": "Live Band", "pay": 200}
    for row in (_slot(pay=200.0),
                _slot(status="booked", artist_id=3, pay=200.0)):
        rows = [row]
        _enrich_pay_summary(rows, gig_row=flat)
        assert rows[0]["pay_summary"] == "$200.00"


# ── the gig ───────────────────────────────────────────────────────────────

@pytest.fixture
def laddered_booked_gig(db, seed_multi_slot_gig):
    """Gig 759's shape: a ladder topping out BELOW one slot's booked pay."""
    gid = seed_multi_slot_gig["gig_id"]
    db.execute(text("""UPDATE gigs SET pay = 5, pay_solo = 500, pay_duo = 500,
                       pay_trio = 1000, pay_full_band = 1000,
                       artist_type = 'Live Band',
                       band_formats = 'Solo,Duo,Trio,Full Band'
                       WHERE id = :g"""), {"g": gid})
    db.execute(text("UPDATE gig_slots SET pay = 15.0, booked_lineup = 'Full Band' "
                    "WHERE id = :s"), {"s": seed_multi_slot_gig["slot1_id"]})
    db.execute(text("UPDATE gig_slots SET pay = 10.0, booked_lineup = 'Full Band' "
                    "WHERE id = :s"), {"s": seed_multi_slot_gig["slot2_id"]})
    db.commit()
    return seed_multi_slot_gig


def _venue_gig(db, venue_id, gig_id):
    import types

    from backend.routes import gigs as grt
    rows = grt.list_venue_gigs(venue_id=venue_id,
                               user=types.SimpleNamespace(id=2), db=db)
    return next(r for r in rows if r["id"] == gig_id)


def test_the_venue_calendar_publishes_the_settled_figure(db, laddered_booked_gig):
    """`settled_pay_text` computed it and `_enrich_pay_summary` threw it
    away, because the one call that needed to run first ran second."""
    g = _venue_gig(db, laddered_booked_gig["venue_id"], laddered_booked_gig["gig_id"])
    assert g["pay_summary"] == "$10.00 – $15.00"
    assert "$5.00" not in g["pay_summary"]


def test_each_slot_on_that_calendar_row_carries_its_own_figure(
        db, laddered_booked_gig):
    g = _venue_gig(db, laddered_booked_gig["venue_id"], laddered_booked_gig["gig_id"])
    byslot = {s["slot_number"]: s["pay_summary"] for s in g["slots"]}
    assert byslot == {1: "$15.00", 2: "$10.00"}


def test_an_open_laddered_gig_still_publishes_its_range(db, laddered_booked_gig):
    """Freeing both slots puts the gig back on offer, and the range with it."""
    db.execute(text("UPDATE gig_slots SET artist_id = NULL, status = 'open', "
                    "booked_lineup = NULL WHERE gig_id = :g"),
               {"g": laddered_booked_gig["gig_id"]})
    db.commit()
    g = _venue_gig(db, laddered_booked_gig["venue_id"], laddered_booked_gig["gig_id"])
    assert g["pay_summary"] == "$5.00 – $10.00"


def test_the_deep_link_detail_endpoint_agrees_with_the_calendar(
        db, laddered_booked_gig):
    """`GET /api/gigs/{id}/detail` had no settled figure at all, so the one
    endpoint that exists to answer for a gig the calendar does not hold was
    the last place still quoting a range over a booked night."""
    import types

    from backend.routes import gigs as grt
    d = grt.get_gig_detail(gig_id=laddered_booked_gig["gig_id"],
                           user=types.SimpleNamespace(id=2), db=db)
    assert d["pay_summary"] == "$10.00 – $15.00"
    assert {s["slot_number"]: s["pay_summary"] for s in d["slots"]} \
        == {1: "$15.00", 2: "$10.00"}


# ── and at the source, so no caller has to remember ──────────────────────
#
# `_enrich_pay_summary` guards explicitly (above). `range_text` is the other
# door into a range, and the waitlist-exhausted notice goes through it with
# EVERY slot on the gig, open or not -- so a slot booked at $15.00 was
# printed as the gig's "$5.00 - $10.00" in the one email that tells a venue
# nobody took its openings.

def test_range_text_refuses_a_slot_that_says_it_is_booked():
    assert gp.range_text(LADDER, slot_row=_slot()) == "$5.00 – $10.00"
    assert gp.range_text(LADDER, slot_row=_slot(
        status="booked", artist_id=3, booked_lineup="Full Band", pay=15.0)) is None
    assert gp.range_text(LADDER, slot_row=_slot(booked_lineup="Trio")) is None


def test_every_caller_of_range_text_falls_back_to_the_settled_figure():
    """Refusing is only safe because each caller has a figure to fall back
    on. If one ever stops having one, this is where it shows up."""
    import pathlib
    import re
    root = pathlib.Path("/opt/gigsfill")
    for rel in ("backend/routes/waitlist.py", "backend/routes/gigs.py"):
        src = (root / rel).read_text()
        for m in re.finditer(r"^.*range_text\(.*$", src, re.M):
            line = m.group(0)
            window = src[m.start():m.start() + 400]
            # `gig_pay.pay_text` joined the list on 2026-11-20: the
            # fallbacks stopped being hand-rolled f-strings and became the
            # one shared three-state formatter, which is the whole point of
            # that sweep. The window, not just the line, because the call
            # and its `or` now wrap across lines.
            assert ("or f\"$" in line or "or f'$" in line
                    or "or _gp.pay_text(" in window
                    or "or _gp.PAY_TBD" in window
                    or "if _rng" in window
                    or "row_says_booked" in src[:m.start()]), (
                f"{rel}: range_text with no fallback in sight:\n{line.strip()}")


def test_the_gig_level_range_is_untouched_by_the_slot_rule():
    """A gig row has no `artist_id` on a slot-booked gig, so the gig-level
    range still resolves -- `settled_pay_text` is what narrows that, and it
    needs the slots to do it."""
    assert gp.range_text(LADDER) == "$5.00 – $10.00"
    assert gp.range_text(dict(LADDER, artist_id=None)) == "$5.00 – $10.00"


def test_a_mixed_night_prices_each_slot_for_what_it_is():
    """The realistic case an artist browses: one slot taken, one open. The
    taken slot shows what it settled at; the open one is still narrowed to
    the rungs this artist can actually play."""
    rows = [_slot(slot_number=1, status="booked", artist_id=3,
                  booked_lineup="Full Band", pay=15.0),
            _slot(slot_number=2)]
    _enrich_pay_summary(rows, gig_row=LADDER, viewer_formats="Solo")
    assert rows[0]["pay_summary"] == "$15.00"
    assert rows[1]["pay_summary"] == "$5.00"
    # And the open slot's `pay` is still rewritten to the asking artist's
    # rung, which is what the booking flow reads back.
    assert float(rows[1]["pay"]) == 5.0
    assert float(rows[0]["pay"]) == 15.0


def test_the_same_night_with_no_viewer_shows_a_range_only_where_it_is_true():
    rows = [_slot(slot_number=1, status="booked", artist_id=3,
                  booked_lineup="Full Band", pay=15.0),
            _slot(slot_number=2)]
    _enrich_pay_summary(rows, gig_row=LADDER)
    assert rows[0]["pay_summary"] == "$15.00"
    assert rows[1]["pay_summary"] == "$5.00 – $10.00"
