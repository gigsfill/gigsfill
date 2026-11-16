"""A band at 7 and a DJ at 10: the DJ slot is not priced like the band.

2026-11-16. The owner, after the hand-over: *"double check all the gig fee
options venue user sets in venue edit and can change individually when
created gigs. multi-slot gigs handle these fine too?"*

Driving a two-slot gig through the real booking endpoint found that they did
not, for ONE shape: a multi-slot night whose slots are different act types.

**How it arises.** Only `Live Band` splits into Solo/Duo/Trio/Full Band, and
the create-gig modal knows that -- for any other act type it sends
`band_formats: ''` (venue.create-gigs.js:1747). The gig around it still
carries the band's `band_formats` and the band's ladder, and every lineup
and pricing helper fell back to the gig when the slot said nothing. So on a
mixed night the DJ slot:

  * advertised the band's range, "$200.00 - $400.00", on the calendars,
  * offered a lineup picker it has no business offering,
  * told the DJ "Type: DJ" above "Lineup: Solo, Duo, Trio, Full Band" in
    their own booking email, and
  * through `resolve_for_booking`, would have paid them a **Live Band rung**
    instead of the slot's own flat fee.

Nothing in production had that shape yet -- every laddered gig and slot was
Live Band -- so this closed it before the first mixed gig rather than after.

**Silence means yes.** The first cut refused lineups whenever the act type
was not Live Band, including when it was simply absent. Nineteen existing
tests failed at once, because partial rows (the ladder columns alone, a slot
row carrying only pay and formats) are a common shape here, and reading
silence as "not a band" flattens every one of them to the single `pay`.
`display_lineup` fell into the same trap the day before. So the rule is:
refuse only what the row actually STATES.
"""
import json
import os
import shutil
import subprocess

import pytest

from backend.services import gig_pay as gp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# A mixed night at a venue with a rate card: the gig is a Live Band gig and
# carries the ladder; slot 2 is a DJ on the venue's single DJ fee.
GIG = {"artist_type": "Live Band", "band_formats": "Solo,Duo,Trio,Full Band",
       "pay": 200, "pay_solo": 20000, "pay_duo": 20000,
       "pay_trio": 30000, "pay_full_band": 40000}
BAND_SLOT = {"artist_type": "Live Band", "band_formats": "Solo,Duo,Trio,Full Band",
             "pay": 200, "status": "open"}
DJ_SLOT = {"artist_type": "DJ", "band_formats": "", "pay": 200, "status": "open"}


# ── the rule itself ───────────────────────────────────────────────────────

def test_only_a_live_band_has_lineups():
    assert gp.lineups_apply(GIG, BAND_SLOT) is True
    assert gp.lineups_apply(GIG, DJ_SLOT) is False


def test_the_slots_act_type_beats_the_gigs():
    """On a multi-slot night the slot is the thing being booked — the same
    rule pay already follows."""
    assert gp.governing_artist_type(GIG, DJ_SLOT) == "DJ"
    assert gp.governing_artist_type(GIG, None) == "Live Band"
    assert gp.governing_artist_type({"artist_type": "DJ"},
                                    {"artist_type": "Live Band"}) == "Live Band"


def test_silence_is_not_a_refusal():
    """The regression that 19 tests caught: a partial row must keep behaving
    exactly as it did before this rule existed."""
    assert gp.lineups_apply({}, {}) is True
    assert gp.lineups_apply(GIG, {"pay": 200}) is True
    assert gp.lineups_apply({"pay_full_band": 40000}, None) is True
    # ...and a laddered partial row still prices off the ladder.
    assert gp.base_pay_cents({"pay_full_band": 40000, "pay_solo": 20000},
                             "Full Band") == 40000


def test_a_single_fee_gig_with_stray_ladder_columns_ignores_them():
    """A DJ-only gig whose ladder columns were copied in by a bulk update
    must not suddenly offer lineups."""
    dj_gig = dict(GIG, artist_type="DJ", band_formats="")
    assert gp.has_ladder(dj_gig) is False
    assert gp.accepted_lineups(dj_gig) == []


# ── what each slot is offered, and what it costs ──────────────────────────

def test_the_dj_slot_offers_no_lineups_and_the_band_slot_still_does():
    assert gp.accepted_lineups(GIG, BAND_SLOT) == ["Solo", "Duo", "Trio", "Full Band"]
    assert gp.accepted_lineups(GIG, DJ_SLOT) == []


def test_the_dj_slot_is_one_figure_not_the_bands_range():
    assert gp.range_text(GIG, BAND_SLOT) == "$200.00 – $400.00"
    assert gp.range_text(GIG, DJ_SLOT) is None
    assert gp.published_range_cents(GIG, DJ_SLOT) == (20000, 20000)


def test_the_dj_is_paid_the_slot_fee_not_a_rung():
    """The money half. Asking for the full-band rung on a DJ slot must not
    produce $400."""
    assert gp.base_pay_cents(GIG, "Full Band", slot_row=BAND_SLOT) == 40000
    assert gp.base_pay_cents(GIG, "Full Band", slot_row=DJ_SLOT) == 20000
    assert gp.base_pay_cents(GIG, None, slot_row=DJ_SLOT) == 20000


def test_a_dj_is_never_asked_which_lineup_they_are_bringing(db):
    """`resolve_for_booking` is what both booking endpoints call. On the DJ
    slot it must answer "flat", not raise and not pick a rung."""
    from sqlalchemy import text
    db.execute(text("INSERT INTO users (id, first_name, last_name, email, "
                    "   password_hash, is_admin) "
                    "VALUES (901, 'D', 'J', 'dj@x.com', 'x', 'false')"))
    db.execute(text("INSERT INTO artists (id, user_id, name, artist_type, "
                    "   band_formats) VALUES (901, 901, 'A DJ', 'DJ', '')"))
    db.commit()
    assert gp.resolve_for_booking(db, GIG, 901, slot_row=DJ_SLOT) == (None, None)


def test_a_band_on_the_same_gig_still_locks_a_rung(db):
    from sqlalchemy import text
    db.execute(text("INSERT INTO users (id, first_name, last_name, email, "
                    "   password_hash, is_admin) "
                    "VALUES (902, 'A', 'B', 'band@x.com', 'x', 'false')"))
    db.execute(text("INSERT INTO artists (id, user_id, name, artist_type, "
                    "   band_formats) VALUES (902, 902, 'A Band', 'Live Band', "
                    "   'Trio,Full Band')"))
    db.commit()
    lineup, cents = gp.resolve_for_booking(db, GIG, 902, slot_row=BAND_SLOT,
                                           requested="Trio")
    assert (lineup, cents) == ("Trio", 30000)


def test_has_ladder_judges_per_slot():
    assert gp.has_ladder(GIG) is True
    assert gp.has_ladder(GIG, BAND_SLOT) is True
    assert gp.has_ladder(GIG, DJ_SLOT) is False


# ── what the DJ is TOLD ───────────────────────────────────────────────────

def test_the_dj_is_not_told_they_are_bringing_a_full_band():
    """The bug as it reached the inbox: "Type: DJ" above "Lineup: Solo, Duo,
    Trio, Full Band". The guard was in `email_lineup_vars`, but
    `send_booking_emails` calls `display_lineup` directly — so it belongs in
    `display_lineup`, where every caller gets it."""
    assert gp.display_lineup(DJ_SLOT, GIG) == ""
    assert gp.display_lineup(BAND_SLOT, GIG) == "Solo, Duo, Trio, Full Band"


def test_a_booked_lineup_still_wins_for_a_band():
    booked = dict(BAND_SLOT, booked_lineup="Trio", artist_id=7, status="booked")
    assert gp.display_lineup(booked, GIG) == "Trio"


def test_a_partial_row_still_names_the_gigs_lineups():
    """Same regression guard, on the display side."""
    assert gp.display_lineup({"pay": 200}, GIG) == "Solo, Duo, Trio, Full Band"


# ── the browser must say the same thing ───────────────────────────────────

def test_the_page_and_the_server_agree():
    """`gfLineupText` renders the artist's cards, the venue calendar and the
    hover card; `display_lineup` renders the emails. A DJ slot that loses its
    lineups in one and keeps them in the other is the drift this pins."""
    if not shutil.which("node"):
        pytest.skip("node not available")
    src = os.path.join(ROOT, "app", "static", "js", "gig-lineup-text.js")
    script = f"""
      global.window = {{}};
      eval(require('fs').readFileSync({json.dumps(src)}, 'utf8'));
      const w = global.window;
      const GIG = {json.dumps(GIG)};
      const BAND = {json.dumps(BAND_SLOT)};
      const DJ = {json.dumps(DJ_SLOT)};
      console.log(JSON.stringify({{
        band: w.gfLineupText(BAND, GIG),
        dj: w.gfLineupText(DJ, GIG),
        partial: w.gfLineupText({{pay: 200}}, GIG),
        booked: w.gfLineupText({{artist_type:'Live Band', artist_id: 7,
                                 booked_lineup:'Trio'}}, GIG),
        dj_gig: w.gfGigLineups({{artist_type:'DJ', band_formats:'',
                                 slots:[{{artist_id:null}}]}}),
        band_gig: w.gfGigLineups({{artist_type:'Live Band',
                                   band_formats:'Solo,Duo',
                                   slots:[{{artist_id:null}}]}})
      }}));
    """
    res = subprocess.run(["node", "-e", script], capture_output=True,
                         text=True, timeout=60, cwd=ROOT)
    assert res.returncode == 0, res.stderr
    got = json.loads(res.stdout)

    assert got["dj"] == gp.display_lineup(DJ_SLOT, GIG) == ""
    assert got["band"] == gp.display_lineup(BAND_SLOT, GIG)
    assert got["partial"] == gp.display_lineup({"pay": 200}, GIG)
    assert got["booked"] == "Trio"
    assert got["dj_gig"] == []
    assert got["band_gig"] == ["Solo", "Duo"]
