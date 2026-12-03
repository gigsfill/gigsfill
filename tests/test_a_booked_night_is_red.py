"""The Gig Line-Up board knows who is BOOKED on a night.

2026-12-02, the owner, looking at Aztec's Dec 5:

  *"aztec, dec 5 gig is booked. gig lineup tab, this gig should be colored
  red, so user sees its booked, and we should show the artist in a bubble
  like the other pending dates shown, use the red color so we are
  consistent"*

A TRIPLE SILENCE, not one missing field. Every feed this card had goes
quiet the instant an offer is accepted:

  * `available` filters `source='availability'` and a booked act's
    waitlist row is `source='hold'` -- the 2026-11-24 blindness, one
    state further on;
  * `offers_for_gig` reports an accepted offer as `accepted`, never
    `out`, and the board's chips filter on `out`;
  * `open_slots` is 0.

So the card drew the plain undecided border and its counts line read
*"Nobody available yet - nobody on your list to ask - 0 open slots"*
about a date with an act on stage. Every clause true, the sentence the
opposite of the truth.

`gig.booked` is the fourth feed. It comes from `gig_artists.slots_on` --
the one right answer to "who is on this gig" (CLAUDE.md) -- so the name
in the bubble is the name on the calendar and in the booking email.

THE COLOUR HALF IS A JS SUITE. `tests/js/a_booked_night_is_red.js` drives
the real `_gigCard` and pins the red, the bubble, the counts line and the
`_STATUS_NOTE` map against this module's. This file pins the FEED: the
list, who is on it, the single-slot fallback, and that none of the four
lookups can blank a board the venue plans on.
"""
import datetime as _dtm
import types

import pytest
from sqlalchemy import text

# A real near-future date. `get_venue_availability` looks `days` ahead
# (400 by default), so a fixture dated 2099 is outside the board it is
# meant to be tested on -- the trap `test_an_offer_out_is_visible.py`
# records having fallen into.
GIG_DATE = (_dtm.date.today() + _dtm.timedelta(days=45)).isoformat()


def _board(db, venue_id, user_id):
    from backend.routes.waitlist import get_venue_availability
    return get_venue_availability(venue_id,
                                  user=types.SimpleNamespace(id=user_id),
                                  db=db)


def _gig(board, gig_id):
    rows = [g for g in board["gigs"] if g["gig_id"] == gig_id]
    assert rows, "gig %s is not on the board at all: %s" % (
        gig_id, [g["gig_id"] for g in board["gigs"]])
    return rows[0]


@pytest.fixture
def aztec(db):
    """A hand-booking venue with four nights, one of each shape.

    Ids in the 600s so this file can never share state with
    `test_an_offer_out_is_visible.py` (400s) or `test_venue_lineup.py`.

      600  two slots, both open, one act available   -> nothing settled
      601  two slots, slot 1 booked, slot 2 open     -> PART booked
      602  one slot, booked                          -> FULL
      603  one slot, taken pending venue approval    -> FULL, in flight
      604  SINGLE-SLOT legacy: no `gig_slots` rows,
           the act on `gigs.artist_id`                -> FULL via fallback
    """
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (600, 'Az', 'Owner', 'az600@t.test', 'h'),
               (601, 'Head', 'Liner', 'head600@t.test', 'h'),
               (602, 'Op', 'Ener', 'open600@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state,
                            booking_mode, timezone)
        VALUES (600, 600, 'The Aztec Shawnee Theater', 'Shawnee', 'KS',
                'venue_books', 'America/Chicago')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles)
        VALUES (610, 601, 'Headline Act', 'Shawnee', 'KS', 'Live Band',
                'Full Band', 'Rock'),
               (611, 602, 'Opening Act', 'Shawnee', 'KS', 'Live Band',
                'Duo,Trio', 'Rock')"""))
    for gid, status, multi in ((600, 'open', 1), (601, 'open', 1),
                               (602, 'booked', 1), (603, 'open', 1)):
        db.execute(text("""
            INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                              status, artist_type, is_multi_slot, is_draft,
                              title)
            VALUES (:g, 600, :d, '19:00', '23:00', 400, :s,
                    'Live Band', :m, 0, 'Night ' || :g)"""),
            {"g": gid, "d": GIG_DATE, "s": status, "m": multi})
    # The legacy single-slot shape: booked, and NO `gig_slots` rows at
    # all. Creation writes slot rows only when the payload carries slots,
    # so this is a real shape in this tree and the one where
    # `slots_on` -- correctly -- answers nobody.
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft,
                          title, artist_id)
        VALUES (604, 600, :d, '19:00', '22:00', 300, 'booked',
                'Live Band', 0, 0, 'Legacy Night', 610)"""),
        {"d": GIG_DATE})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, band_formats, styles,
                               artist_id)
        VALUES
            (650, 600, 1, '19:00', '21:00', 150, 'open', 'Live Band',
             'Duo,Trio', 'Rock', NULL),
            (651, 600, 2, '21:00', '23:00', 400, 'open', 'Live Band',
             'Full Band', 'Rock', NULL),
            (652, 601, 1, '19:00', '21:00', 150, 'booked', 'Live Band',
             'Duo,Trio', 'Rock', 611),
            (653, 601, 2, '21:00', '23:00', 400, 'open', 'Live Band',
             'Full Band', 'Rock', NULL),
            (654, 602, 1, '19:00', '22:00', 400, 'booked', 'Live Band',
             'Full Band', 'Rock', 610),
            (655, 603, 1, '19:00', '22:00', 400, 'pending_venue_approval',
             'Live Band', 'Full Band', 'Rock', 611)"""))
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position)
        VALUES (660, 600, 610, 'availability', 0)"""))
    db.commit()
    return {"venue": 600, "user": 600, "head": 610, "open": 611}


# ── the feed carries the fourth state ───────────────────────────────────

def test_the_board_says_who_is_booked(db, aztec):
    g = _gig(_board(db, aztec["venue"], aztec["user"]), 602)
    assert [b["artist_name"] for b in g["booked"]] == ["Headline Act"]
    b = g["booked"][0]
    assert b["artist_id"] == aztec["head"]
    assert b["slot_number"] == 1 and b["slot_id"] == 654
    assert b["slot_status"] == "booked"
    # The slot's own hours, not the gig's -- a multi-slot night's acts do
    # not share a start time.
    assert b["start_time"] == "19:00" and b["end_time"] == "22:00"


def test_a_settled_night_is_otherwise_silent(db, aztec):
    """The feeds whose silence was the bug, pinned.

    `offers_for_gig` calling an accepted offer `accepted` and
    `open_slots` reaching 0 are both correct, and both go quiet on a
    settled night -- which is why `booked` was added.

    2026-12-03 moved ONE of the three: `available` now carries the acts
    committed on the night as well (the owner: *"show booked acts at the
    top, then list all other artists in order from earliest first"*),
    unioned in by `venue_lineup._add_committed_acts`. So the assertion
    is no longer that the list is empty but that nothing in it is an
    availability -- which is the fact the old `== []` was really
    standing for, and the one that would regress if the union ever
    started inventing rows.
    """
    g = _gig(_board(db, aztec["venue"], aztec["user"]), 602)
    assert [a["artist_name"] for a in g["available"]] == ["Headline Act"]
    assert all(a["already_on_this_gig"] for a in g["available"]), (
        "nobody declared availability for this night -- the only row here "
        "is the act that is booked on it")
    assert all(a["declared_at"] is None and a["marked_at"] is None
               for a in g["available"]), (
        "a booked act that never answered must carry no answer time, or "
        "it takes first place in the response order from whoever did")
    assert g["open_slots"] == 0
    assert g["booked"], (
        "with the other feeds empty, `booked` is what stands between this "
        "card and the undecided grey one")


def test_a_part_booked_night_reports_both_halves(db, aztec):
    """One booked act and one slot still to fill. The board must say both,
    because the colour decision depends on the second: reddening a night
    that still needs an act says "finished" about work that remains."""
    g = _gig(_board(db, aztec["venue"], aztec["user"]), 601)
    assert [b["artist_name"] for b in g["booked"]] == ["Opening Act"]
    assert g["open_slots"] == 1


def test_an_unbooked_night_carries_an_empty_list(db, aztec):
    """Not a missing key. The board reads `gig.booked || []` but a feed
    that omitted the key on the common case would make every test of the
    booked path pass against a card that never renders it."""
    g = _gig(_board(db, aztec["venue"], aztec["user"]), 600)
    assert g["booked"] == []
    assert [a["artist_name"] for a in g["available"]] == ["Headline Act"]


def test_an_in_flight_slot_is_on_the_bill_and_says_which(db, aztec):
    """`gig_artists.TAKEN_STATUSES` puts four statuses on the bill and
    only one is finished. `pending_venue_approval` is waiting on this very
    venue, so a bubble reading only "booked" would hide the one thing it
    has to do."""
    from backend.services import gig_artists as ga
    g = _gig(_board(db, aztec["venue"], aztec["user"]), 603)
    assert [b["artist_name"] for b in g["booked"]] == ["Opening Act"]
    assert g["booked"][0]["slot_status"] == "pending_venue_approval"
    assert g["open_slots"] == 0, (
        "a slot awaiting approval is not open, so this night is full and "
        "the board will redden it")
    assert "pending_venue_approval" in ga._STATUS_NOTE, (
        "the note that names this status on screen is gone; the JS copy "
        "in gf-lineup-row.js is pinned against this map")


# ── the single-slot shape ───────────────────────────────────────────────

def test_a_single_slot_gig_with_no_slot_rows_still_names_its_act(db, aztec):
    """THE HALF-FIX THIS AVOIDS. A single-slot gig keeps its act on
    `gigs.artist_id` and may have no `gig_slots` rows at all, so
    `slots_on` answers nobody for a night that is booked -- correctly,
    which is the point. Without the fallback the card would redden off an
    empty-looking night and name no act in it, which reads as a rendering
    failure rather than a data one."""
    g = _gig(_board(db, aztec["venue"], aztec["user"]), 604)
    assert [b["artist_name"] for b in g["booked"]] == ["Headline Act"]
    assert g["booked"][0]["artist_id"] == aztec["head"]
    assert g["booked"][0]["slot_status"] == "booked"
    # No slot row to point at, and the board must not invent one.
    assert g["booked"][0]["slot_id"] is None
    assert g["booked"][0]["slot_number"] is None


def test_the_fallback_does_not_fire_when_slots_answer(db, aztec):
    """It is a fallback, not a second opinion. A multi-slot night whose
    slots name the act must not also pick up `gigs.artist_id` -- gig 602
    carries both (`status='booked'` is set with `artist_id` on the
    single-slot path, and a slot-booked gig can hold a stale value)."""
    db.execute(text("UPDATE gigs SET artist_id = :a WHERE id = 602"),
               {"a": aztec["open"]})
    db.commit()
    g = _gig(_board(db, aztec["venue"], aztec["user"]), 602)
    assert len(g["booked"]) == 1, g["booked"]
    assert g["booked"][0]["artist_name"] == "Headline Act", (
        "`gigs.artist_id` won over the slot rows; that column is NULL on "
        "every slot-booked night and wrong whenever it is not")


def test_a_tombstoned_act_is_not_named(db, aztec):
    """The fallback reads `artists` directly, so it needs the
    `deleted_at IS NULL` the access helpers kept forgetting."""
    db.execute(text("UPDATE artists SET deleted_at = '2020-01-01' "
                    "WHERE id = :a"), {"a": aztec["head"]})
    db.commit()
    g = _gig(_board(db, aztec["venue"], aztec["user"]), 604)
    assert g["booked"] == [], g["booked"]


# ── no lookup may blank the board ───────────────────────────────────────

def test_a_broken_booked_lookup_does_not_empty_the_board(db, aztec,
                                                         monkeypatch):
    """Four feeds now hang off each gig and each has its own `try` for the
    same reason: a venue reads an empty board as nobody being available,
    and this one is the newest and least exercised."""
    import backend.routes.waitlist as wl

    def _boom(*a, **k):
        raise RuntimeError("slots_on exploded")

    monkeypatch.setattr(wl._ga, "slots_on", _boom)
    board = _board(db, aztec["venue"], aztec["user"])
    assert len(board["gigs"]) == 5, (
        "a failure in the booked lookup took the whole board with it")
    g = _gig(board, 602)
    assert g["booked"] == []
    # The other three feeds still answer.
    assert _gig(board, 600)["available"], "the availability feed went too"


def test_the_board_does_not_hand_out_the_legacy_artist_column(db, aztec):
    """`gigs.artist_id` is NULL on every slot-booked night, so a surface
    that read it off this payload to name the act would be wrong on most
    of them. It is used INSIDE the route and deliberately not published."""
    g = _gig(_board(db, aztec["venue"], aztec["user"]), 602)
    assert "artist_id" not in g, sorted(g)
    assert "gig_artist_id" not in g, sorted(g)
    # And nor is `gigs.status`: "is this night done" is answered by
    # `booked` and `open_slots` together, which cannot redden a night
    # nobody is on. `gigs.status` is a second definition of the same
    # thing and the two drift -- it stays `open` while every slot sits in
    # `pending_venue_approval`, which gig 603 is.
    assert "status" not in g, sorted(g)
    row = db.execute(text("SELECT status FROM gigs WHERE id = 603")).scalar()
    assert row == "open", (
        "if this is ever 'booked' the drift above has been closed and the "
        "comment in the route needs revisiting")


# ── and the colours, in a browser-shaped harness ────────────────────────

def test_the_board_draws_it_red_and_names_the_act():
    """Drives `tests/js/a_booked_night_is_red.js`.

    The Python half above settles what the FEED says; that suite settles
    what the card does with it -- the red on a full night, the bubble, the
    counts line that stopped giving advice about a date nothing can be
    added to, and the `_STATUS_NOTE` map on both sides of the language
    boundary. It runs the real `_gigCard` and `_actRow`, not a copy.
    """
    import pathlib
    import subprocess
    root = pathlib.Path(__file__).resolve().parents[1]
    res = subprocess.run(
        ["node", "tests/js/a_booked_night_is_red.js"],
        cwd=root, capture_output=True, text=True, timeout=120)
    assert "ALL PASS" in res.stdout, res.stdout + res.stderr
    assert res.returncode == 0, res.stdout + res.stderr


# ── every slot, so the board says what still needs to happen ────────────
#
# 2026-12-03, the owner: *"maybe on this page, we can show all the slots
# as well, so it's easy for user to see gig to gig what still needs to
# happen"*. `open_slots` is a COUNT -- it could say how many were free
# and never which ones -- and `booked` covers only the taken half, so
# neither answered the question this tab exists for.

def test_the_board_lists_every_slot(db, aztec):
    g = _gig(_board(db, aztec["venue"], aztec["user"]), 601)
    assert [s["slot_number"] for s in g["slots"]] == [1, 2], g["slots"]


def test_each_slot_says_whether_it_is_taken(db, aztec):
    slots = {s["slot_number"]: s
             for s in _gig(_board(db, aztec["venue"], aztec["user"]),
                           601)["slots"]}
    assert slots[1]["status"] == "booked"
    assert slots[1]["artist_name"] == "Opening Act"
    assert slots[2]["status"] == "open"
    assert slots[2]["artist_id"] is None, (
        "an OPEN slot naming an act is how a stale artist_id becomes a "
        "booking on screen")


def test_each_slot_carries_its_own_hours(db, aztec):
    """The gig's `start_time` is the first set's, which is the whole
    reason the header on a multi-slot night read wrong."""
    slots = {s["slot_number"]: s
             for s in _gig(_board(db, aztec["venue"], aztec["user"]),
                           601)["slots"]}
    assert (slots[1]["start_time"], slots[1]["end_time"]) == ("19:00", "21:00")
    assert (slots[2]["start_time"], slots[2]["end_time"]) == ("21:00", "23:00")


def test_an_in_flight_slot_keeps_its_own_status(db, aztec):
    """`pending_venue_approval` is waiting on this very venue, so the
    strip names it rather than calling all four statuses 'booked'."""
    g = _gig(_board(db, aztec["venue"], aztec["user"]), 603)
    assert [s["status"] for s in g["slots"]] == ["pending_venue_approval"]


def test_a_cancelled_slot_is_not_listed(db, aztec):
    """Neither done nor outstanding, so a line for it is one the venue
    cannot act on."""
    db.execute(text("UPDATE gig_slots SET status = 'cancelled', "
                    "artist_id = NULL WHERE id = 653"))
    db.commit()
    g = _gig(_board(db, aztec["venue"], aztec["user"]), 601)
    assert [s["slot_number"] for s in g["slots"]] == [1]


def test_a_legacy_gig_with_no_slot_rows_sends_an_empty_list(db, aztec):
    """Its single slot lives on `gigs`. The card must still render --
    the colour and the counts come from `booked` and `open_slots`."""
    g = _gig(_board(db, aztec["venue"], aztec["user"]), 604)
    assert g["slots"] == []
    assert [b["artist_name"] for b in g["booked"]] == ["Headline Act"]
