"""An unpriced slot reads TBD on every artist-facing surface.

2026-12-02, the owner, pressing Book on the artist banner's offer bubble:

  *"artist page clicks book on banner, popup shows Book this slot? Slot 2
  - 9:00 PM - 11:00 PM at The Aztec Shawnee Theater on 2026-12-03 for
  $0.00 ... pay should be TBD"*

THE FOURTH REPORT OF THIS, AND THE FIRST WHOSE CAUSE WAS FOUND. The three
earlier fixes were all made downstream and all of them are written
correctly:

  * `gig-modal.js:_payStr`      answers TBD for a null  (2026-12-02)
  * `hold-offers-banner.js`     answers TBD for a null  (2026-11-20)
  * the `/hold/respond/{token}` picker reads
    `effective_pay if ... is not None else s["pay"]` and formats with
    `gig_pay.pay_text`                                  (2026-12-01)

Every one was INERT, because `gig_hold._effective_pay_for_artist` ends in
`float(slot.pay or 0)` and the server had already turned the null into
0.0 before any of them saw it. The picker's is the clearest: its
`is not None` guard could never fire. **A fix that cannot observe the
state it was written for looks perfectly correct in the file and changes
nothing on screen** -- the same shape as a stale `?v=` or a rule a later
declaration outranks, and the reason this file tests the FEEDS rather
than the formatters.

`effective_pay_or_none` is the three-state display twin, and it may not
be let anywhere near money: `_effective_pay_for_artist` is what the
booking write and the charge call, its `or 0` cannot change, and a None
there would reach a Stripe amount. That is the same division of labour
`gig_pay.flat_cents_or_none` already documents.

A SECOND, OLDER BUG surfaced the moment the states could be told apart:
`_effective_pay_for_artist` reads `slot["pay"]` ALONE, so a slot with no
figure of its own on a gig that HAS one quoted $0.00 instead of the gig's
price. The base is now resolved slot-then-gig through
`flat_cents_or_none`, which is the order every other display surface
uses.
"""
import datetime as _dtm

import pytest
from sqlalchemy import text

from backend.services.gig_hold import (effective_pay_or_none,
                                       _effective_pay_for_artist)
from backend.services import gig_pay as gp

GIG_DATE = (_dtm.date.today() + _dtm.timedelta(days=20)).isoformat()


@pytest.fixture
def act(db):
    """A venue, an act, and a two-slot night. Ids in the 800s."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (800, 'V', 'Owner', 'v800@t.test', 'h'),
               (801, 'A', 'Owner', 'a800@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, timezone)
        VALUES (800, 800, 'The Aztec', 'Shawnee', 'KS', 'America/Chicago')"""))
    db.execute(text("UPDATE venues SET is_live = 1 WHERE id = 800"))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles)
        VALUES (810, 801, 'Test Act', 'Shawnee', 'KS', 'Live Band',
                'Full Band', 'Rock')"""))
    db.commit()
    return {"venue": 800, "artist": 810}


def _slot(**over):
    s = {"id": 8500, "slot_number": 2, "start_time": "21:00",
         "end_time": "23:00", "pay": None, "deal_type": "flat",
         "door_pct": 0, "guarantee_cents": 0, "apply_override": 0,
         "artist_type": "Live Band"}
    s.update(over)
    return s


def _eff(db, act, slot_pay, gig_pay, **slot_over):
    return effective_pay_or_none(db, _slot(pay=slot_pay, **slot_over),
                                 act["venue"], act["artist"],
                                 gig={"pay": gig_pay})


# ── the three states, kept apart ────────────────────────────────────────

def test_nobody_priced_it_is_none_not_zero(db, act):
    """The reported bug. None is what every downstream formatter is
    already waiting for."""
    assert _eff(db, act, None, None) is None
    assert gp.pay_text(_eff(db, act, None, None)) == gp.PAY_TBD


def test_a_charity_night_is_still_zero(db, act):
    """0 is a figure somebody chose. Collapsing it into TBD is this bug
    inverted, and would tell an act a free night's pay was undecided."""
    assert _eff(db, act, 0, None) == 0.0
    assert gp.pay_text(_eff(db, act, 0, None)) == "$0.00"


def test_a_figure_comes_back_as_itself(db, act):
    assert _eff(db, act, 300, None) == 300.0


def test_the_old_helper_still_floors_to_zero(db, act):
    """Pinned as-is, deliberately. `_effective_pay_for_artist` is what
    the booking write and the charge call; a None there would reach a
    Stripe amount, so its `or 0` must NOT be 'fixed' to match the twin.
    If this ever fails, check what it broke downstream before cheering."""
    assert _effective_pay_for_artist(db, _slot(pay=None),
                                     act["venue"], act["artist"]) == 0.0


# ── the older bug the split exposed ─────────────────────────────────────

def test_a_slot_with_no_figure_takes_the_gigs(db, act):
    """`_effective_pay_for_artist` reads `slot["pay"]` alone, so this
    quoted $0.00 on a priced gig. Slot-then-gig is the order
    `flat_cents_or_none` and every other display surface use."""
    assert _eff(db, act, None, 250) == 250.0


def test_the_slots_own_figure_wins_over_the_gigs(db, act):
    assert _eff(db, act, 300, 250) == 300.0


def test_a_charity_slot_on_a_priced_gig_stays_charity(db, act):
    """0 on the slot is a stated figure, so it must not fall through to
    the gig's 250 -- the `first_stated` bug, which quoted $200 for a
    charity slot on a $200 gig."""
    assert _eff(db, act, 0, 250) == 0.0


# ── the override, which is the half a regression costs money on ─────────

def _approve(db, act, dollars=None, cents=None, status="approved"):
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status,
                                       pay_dollars_override,
                                       pay_cents_override)
        VALUES (:v, :a, :s, :d, :c)"""),
        {"v": act["venue"], "a": act["artist"], "s": status,
         "d": dollars, "c": cents})
    db.commit()


def test_an_override_states_a_figure_where_nothing_else_does(db, act):
    """The one case where TBD is the WRONG answer for an unpriced slot:
    the venue has promised this act a number."""
    _approve(db, act, dollars=175)
    assert _eff(db, act, None, None) == 175.0


def test_the_override_is_applied_as_a_max_not_a_replacement(db, act):
    """Both directions, because the twin feeds a resolved base into the
    real helper and a MAX that became an assignment would quietly cut an
    act's pay on screen."""
    _approve(db, act, dollars=100)
    assert _eff(db, act, 300, None) == 300.0, "the override undercut the slot"
    assert _eff(db, act, 50, None) == 100.0, "the override was not applied"


def test_the_override_reaches_the_gigs_figure_too(db, act):
    """The base the override is maxed against must be the resolved one,
    not `slot["pay"]`, or an override below the gig's price would win."""
    _approve(db, act, dollars=100)
    assert _eff(db, act, None, 250) == 250.0


def test_an_unapproved_override_states_nothing(db, act):
    """`_effective_pay_for_artist` filters `status='approved'`. A pending
    request must not price the night."""
    _approve(db, act, dollars=175, status="pending")
    assert _eff(db, act, None, None) is None


def test_an_override_of_zero_dollars_is_not_a_figure_to_max(db, act):
    """`pay_dollars_override = 0` with cents set is a real 0.50 override;
    0/0 is not a promise and must not turn TBD into $0.00."""
    _approve(db, act, dollars=0, cents=0)
    assert _eff(db, act, None, None) is None


# ── a door deal is a stated term, not an open question ──────────────────

def test_a_door_deal_with_no_guarantee_is_zero_plus_a_share(db, act):
    """Deliberately NOT TBD. `gig-modal.js` keeps its `|| 0` on this
    branch for the same reason: the absent value is part of the deal."""
    v = _eff(db, act, None, None, deal_type="door", door_pct=20)
    assert v == 0.0
    assert v is not None, (
        "a door slot must come back as a number; the banner renders "
        "'$X + Y% door' and 'TBD + 20% door' is not a thing")


def test_a_door_guarantee_is_read_from_cents(db, act):
    v = _eff(db, act, None, None, deal_type="door", door_pct=20,
             guarantee_cents=15000)
    assert v == 150.0


# ── and the feeds, which is where the three dead fixes were ─────────────

def _offer(db, act, gig_id, slot_id, slot_pay, gig_pay):
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft,
                          title, hold_status)
        VALUES (:g, :v, :d, '19:00', '23:00', :p, 'open', 'Live Band',
                1, 0, 'Night', 'active')"""),
        {"g": gig_id, "v": act["venue"], "d": GIG_DATE, "p": gig_pay})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, band_formats, styles)
        VALUES (:s, :g, 2, '21:00', '23:00', :p, 'open', 'Live Band',
                'Full Band', 'Rock')"""),
        {"s": slot_id, "g": gig_id, "p": slot_pay})
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, position,
                                  offer_sent, offer_declined, offer_token,
                                  offer_expires_at, picked_slot_id)
        VALUES (:g, :a, 'hold', 0, 1, 0, :tok,
                :exp, :s)"""),
        {"g": gig_id, "a": act["artist"], "tok": "tok%d" % gig_id,
         "exp": (_dtm.datetime.utcnow()
                 + _dtm.timedelta(hours=20)).strftime("%Y-%m-%d %H:%M:%S"),
         "s": slot_id})
    db.commit()


def test_the_banner_feed_sends_none_not_zero(db, act):
    """`/api/me/hold-offers` is the feed behind the bubble the owner
    pressed Book on. Its `pay` goes straight into `data-pay` and from
    there into the confirmation sentence, so this is the value that read
    '$0.00'."""
    import types
    from backend.routes.gigs import my_hold_offers
    _offer(db, act, 8800, 8801, None, None)
    out = my_hold_offers(user=types.SimpleNamespace(id=801), db=db)
    slots = [s for o in out["offers"] if o["gig_id"] == 8800
             for s in o["slots"]]
    assert slots, out
    assert slots[0]["pay"] is None, (
        "the feed still flattens an unpriced slot to a figure: %r"
        % slots[0]["pay"])


def test_the_banner_feed_still_reports_a_real_figure(db, act):
    """The guard against the easy over-correction: returning None for
    everything would also 'fix' the report."""
    import types
    from backend.routes.gigs import my_hold_offers
    _offer(db, act, 8810, 8811, 275, None)
    out = my_hold_offers(user=types.SimpleNamespace(id=801), db=db)
    slots = [s for o in out["offers"] if o["gig_id"] == 8810
             for s in o["slots"]]
    assert slots and slots[0]["pay"] == 275.0, slots


def test_the_banner_feed_reads_the_gigs_figure_for_a_bare_slot(db, act):
    """Needs `g.pay` in the feed's SELECT. Missing a SELECT is the worse
    failure here (CLAUDE.md): `.get()` answers None, None reads as
    'nobody priced it', and the surface quotes TBD for a priced gig."""
    import types
    from backend.routes.gigs import my_hold_offers
    _offer(db, act, 8820, 8821, None, 310)
    out = my_hold_offers(user=types.SimpleNamespace(id=801), db=db)
    slots = [s for o in out["offers"] if o["gig_id"] == 8820
             for s in o["slots"]]
    assert slots and slots[0]["pay"] == 310.0, slots


def test_the_gig_modal_panel_sends_none_too(db, act):
    """The same panel the owner reported on 2026-12-02 about gig 783,
    where `_payStr` was fixed and could not take effect."""
    import types
    from backend.routes.gig_modal import get_gig_modal_data
    _offer(db, act, 8830, 8831, None, None)

    class Req:
        headers = {}
        client = types.SimpleNamespace(host="127.0.0.1")
        url = types.SimpleNamespace(path="/x")
        query_params = {"viewer_type": "artist",
                        "viewer_id": str(act["artist"])}

    out = get_gig_modal_data(8830, Req(), user=types.SimpleNamespace(id=801),
                             db=db)
    slots = (out.get("hold_info") or {}).get("my_matching_slots") or []
    assert slots, out.get("hold_info")
    assert all(s["pay"] is None for s in slots), (
        "modal-data still flattens: %r" % [s["pay"] for s in slots])


# ── the three sites a mutation run proved untested ──────────────────────

def test_the_email_link_picker_reads_tbd(db, act):
    """`/hold/respond/{token}` is the page an act reaches from the green
    Accept button, and the one whose `is not None` guard could never
    fire.

    Driven through the real handler with TWO bookable slots, because the
    fast-book path fires on `len(open_slots) == 1` and would BOOK the
    night instead of rendering the picker (CLAUDE.md: a mail client's
    link preview can book an act). Two slots is the picker branch.
    """
    from backend.routes.gigs import hold_respond_landing
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft,
                          title, hold_status)
        VALUES (8900, :v, :d, '19:00', '23:00', NULL, 'open', 'Live Band',
                1, 0, 'Night', 'active')"""),
        {"v": act["venue"], "d": GIG_DATE})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, band_formats, styles)
        VALUES (8901, 8900, 1, '19:00', '21:00', NULL, 'open', 'Live Band',
                'Full Band', 'Rock'),
               (8902, 8900, 2, '21:00', '23:00', NULL, 'open', 'Live Band',
                'Full Band', 'Rock')"""))
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, position,
                                  offer_sent, offer_declined, offer_token,
                                  offer_expires_at)
        VALUES (8900, :a, 'hold', 0, 1, 0, 'picktok', :exp)"""),
        {"a": act["artist"],
         "exp": (_dtm.datetime.utcnow()
                 + _dtm.timedelta(hours=20)).strftime("%Y-%m-%d %H:%M:%S")})
    db.commit()

    html = hold_respond_landing("picktok", db=db).body.decode()
    assert "Slot 1" in html and "Slot 2" in html, (
        "this is not the picker page; the fast-book path may have fired "
        "and BOOKED the night")
    assert gp.PAY_TBD in html, "the picker still prices an unpriced slot"
    assert "$0.00" not in html, html[:400]
    # Nothing was booked by rendering it.
    assert db.execute(text("SELECT COUNT(*) FROM gig_slots "
                           "WHERE gig_id = 8900 AND status != 'open'")
                      ).scalar() == 0


def test_the_email_link_picker_reads_the_gigs_figure(db, act):
    """Needs `g.pay` in `hold_respond_landing`'s own SELECT. Without it
    the page quotes TBD for a gig the venue HAS priced -- this bug
    inverted, and the half a test of TBD alone cannot see."""
    from backend.routes.gigs import hold_respond_landing
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft,
                          title, hold_status)
        VALUES (8910, :v, :d, '19:00', '23:00', 410, 'open', 'Live Band',
                1, 0, 'Night', 'active')"""),
        {"v": act["venue"], "d": GIG_DATE})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, band_formats, styles)
        VALUES (8911, 8910, 1, '19:00', '21:00', NULL, 'open', 'Live Band',
                'Full Band', 'Rock'),
               (8912, 8910, 2, '21:00', '23:00', NULL, 'open', 'Live Band',
                'Full Band', 'Rock')"""))
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, position,
                                  offer_sent, offer_declined, offer_token,
                                  offer_expires_at)
        VALUES (8910, :a, 'hold', 0, 1, 0, 'picktok2', :exp)"""),
        {"a": act["artist"],
         "exp": (_dtm.datetime.utcnow()
                 + _dtm.timedelta(hours=20)).strftime("%Y-%m-%d %H:%M:%S")})
    db.commit()
    html = hold_respond_landing("picktok2", db=db).body.decode()
    assert "$410.00" in html, (
        "the picker lost the gig-level figure; check `g.pay` is still in "
        "its SELECT")
    assert gp.PAY_TBD not in html


def test_the_gig_modal_panel_reads_the_gigs_figure(db, act):
    """The modal must pass the GIG row, not just the slot. With both NULL
    this passes either way, which is why the first draft of this file
    missed it."""
    import types
    from backend.routes.gig_modal import get_gig_modal_data
    _offer(db, act, 8920, 8921, None, 355)

    class Req:
        headers = {}
        client = types.SimpleNamespace(host="127.0.0.1")
        url = types.SimpleNamespace(path="/x")
        query_params = {"viewer_type": "artist",
                        "viewer_id": str(act["artist"])}

    out = get_gig_modal_data(8920, Req(), user=types.SimpleNamespace(id=801),
                             db=db)
    slots = (out.get("hold_info") or {}).get("my_matching_slots") or []
    assert slots, out.get("hold_info")
    assert all(s["pay"] == 355.0 for s in slots), (
        "the panel is not seeing the gig's figure: %r"
        % [s["pay"] for s in slots])


def test_the_series_offer_list_sends_none_not_zero(db, act):
    """`_list_series_eligible_gigs` feeds the series-hold modal, and its
    `"pay": float(eff_pay or 0)` put the collapse back one line after the
    helper stopped making it."""
    from backend.services.gig_hold import _list_series_eligible_gigs
    for gid, slot_id, spay, gpay in ((8930, 8931, None, None),
                                     (8940, 8941, None, 275)):
        db.execute(text("""
            INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                              status, artist_type, is_multi_slot, is_draft,
                              title, hold_status, recurring_group_id)
            VALUES (:g, :v, :d, '19:00', '23:00', :p, 'open', 'Live Band',
                    1, 0, 'Night', 'active', 'rg-tbd')"""),
            {"g": gid, "v": act["venue"], "d": GIG_DATE, "p": gpay})
        db.execute(text("""
            INSERT INTO gig_slots (id, gig_id, slot_number, start_time,
                                   end_time, pay, status, artist_type,
                                   band_formats, styles)
            VALUES (:s, :g, 1, '19:00', '21:00', :p, 'open', 'Live Band',
                    'Full Band', 'Rock')"""),
            {"s": slot_id, "g": gid, "p": spay})
    db.commit()
    rows = _list_series_eligible_gigs(db, "rg-tbd", act["artist"])
    by_gig = {r["gig_id"]: r["pay"] for r in rows}
    assert by_gig.get(8930) is None, (
        "the series list still flattens an unpriced slot: %r" % by_gig)
    assert by_gig.get(8940) == 275.0, (
        "and it lost the gig-level figure: %r" % by_gig)


def test_the_dialog_reads_as_a_sentence_in_all_three_states():
    """Drives `tests/js/an_unpriced_offer_says_tbd.js`.

    Fixing the feed changed the dialog: *"on 2026-12-03 for TBD."* is not
    English, because the preposition only works in front of a figure. The
    clause is labelled now, and that suite drives the REAL banner and the
    real Book click rather than re-deriving the template -- two attempts
    at string surgery failed on the nested template literals inside it,
    and a regex that mis-slices reports correct code as broken.
    """
    import pathlib
    import subprocess
    root = pathlib.Path(__file__).resolve().parents[1]
    res = subprocess.run(
        ["node", "tests/js/an_unpriced_offer_says_tbd.js"],
        cwd=root, capture_output=True, text=True, timeout=120)
    assert "ALL PASS" in res.stdout, res.stdout + res.stderr
    assert res.returncode == 0, res.stdout + res.stderr
