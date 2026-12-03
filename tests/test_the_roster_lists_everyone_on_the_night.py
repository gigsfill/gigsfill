"""`roster_for_gig` lists every act that is ON the night, not only the
ones with an availability row.

2026-12-03, the owner, of gig 780 -- slot 2 booked by Test Artist New,
slot 1 open, and only Fifty Proof on screen above:

    "The top of modal shows Fifty Proof only, it should always show ALL
     the artists that have responded as Available, in the order they
     responded. Then, we need the pulldowns available for them all for
     Slot 1 that is open. Test Artist New should show -Booked for Slot 2
     or something, instead of pulldown. Simple!"

The query could not see that act. It reads `gig_waitlist` with
`source='availability'`, and an act booked by any other door -- a
cancellation rotation, a direct hold, an invite whose rows were later
swept -- has no row there at all. Gig 780 is exactly that shape: its one
waitlist row belongs to somebody else.

So this is a UNION into the same list and not a second panel. The things
that matter, each with a test below:

  * an act with NO availability row is added, carrying its slot number
  * an act that declared AND was booked keeps its ONE row, and gains the
    slot number -- "Already booked" never said which slot
  * `declared_at` stays None for an act that never answered, so it takes
    no place in the response order rather than stealing first place
  * committed acts sort first; among the rest, picks then answer order
  * only COMMITTED statuses count -- an open slot carrying a stale
    `artist_id` is not somebody who is on the night
  * a legacy single-slot gig keeps its act on `gigs.artist_id` and may
    have no `gig_slots` rows at all
"""
import pytest
from sqlalchemy import text

from backend.services.venue_lineup import roster_for_gig


def _setup(db, *, slot2_status='booked', slot2_artist=True,
           legacy=False, declared_too=False):
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash,
                           is_admin)
        VALUES (70, 'V', 'Owner', 'v70@t.test', 'h', 'false')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state,
                            booking_mode, timezone)
        VALUES (21, 70, 'Aztec', 'Shawnee', 'OK', 'venue_books',
                'America/Chicago')"""))
    for aid, nm, fmts in ((3, 'Fifty Proof', 'Full Band'),
                          (38, 'Test Artist New', 'Solo,Duo,Full Band')):
        db.execute(text("""
            INSERT INTO users (id, first_name, last_name, email,
                               password_hash, is_admin)
            VALUES (:u, 'A', 'Act', :e, 'h', 'false')"""),
            {"u": aid, "e": f"a{aid}@t.test"})
        db.execute(text("""
            INSERT INTO artists (id, user_id, name, city, state,
                                 artist_type, band_formats, styles)
            VALUES (:a, :a, :n, 'Shawnee', 'OK', 'Live Band', :f, 'Rock')"""),
            {"a": aid, "n": nm, "f": fmts})

    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, styles, is_multi_slot,
                          is_draft, artist_id)
        VALUES (780, 21, '2099-06-01', '19:00', '23:00', 300,
                :st, 'Live Band', 'Rock', :multi, 0, :gaid)"""),
        {"st": 'booked' if legacy else 'open',
         "multi": 0 if legacy else 1,
         "gaid": 38 if legacy else None})

    if not legacy:
        db.execute(text("""
            INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time,
                                   pay, status, artist_type, band_formats,
                                   styles)
            VALUES (780, 1, '19:00', '21:00', 150, 'open', 'Live Band',
                    'Solo,Duo,Full Band', 'Rock')"""))
        db.execute(text("""
            INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time,
                                   pay, status, artist_type, band_formats,
                                   styles, artist_id)
            VALUES (780, 2, '21:00', '23:00', 300, :st, 'Live Band',
                    'Full Band', 'Rock', :a)"""),
            {"st": slot2_status, "a": 38 if slot2_artist else None})

    # Fifty Proof answered. Test Artist New did not -- it was just booked.
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, position,
                                  offer_sent, offer_declined, created_at)
        VALUES (780, 3, 'availability', 0, 0, 0, '2026-12-03 16:08:01')"""))
    if declared_too:
        db.execute(text("""
            INSERT INTO gig_waitlist (gig_id, artist_id, source, position,
                                      offer_sent, offer_declined, created_at)
            VALUES (780, 38, 'availability', 1, 0, 0,
                    '2026-12-03 15:00:00')"""))
    db.commit()


def _by_id(rows):
    return {int(r["artist_id"]): r for r in rows}


# ── the reported screen ─────────────────────────────────────────────────

def test_a_booked_act_with_no_availability_row_is_listed(db):
    _setup(db)
    rows = roster_for_gig(db, 780)
    got = _by_id(rows)
    assert set(got) == {3, 38}, (
        "THE reported screen: only Fifty Proof was on it")
    assert got[38]["already_on_this_gig"] is True
    assert got[38]["booked_slot_number"] == 2
    assert got[38]["booked_slot_status"] == 'booked'


def test_the_booked_act_is_offered_no_slot_to_be_picked_for(db):
    """`pick` refuses an act already on the gig, so a pulldown there
    would be a control that can only fail."""
    _setup(db)
    assert _by_id(roster_for_gig(db, 780))[38]["matching_slots"] == []


def test_the_act_that_answered_still_gets_the_open_slot(db):
    """The whole point of listing both: slot 1 is still fillable."""
    _setup(db)
    slots = _by_id(roster_for_gig(db, 780))[3]["matching_slots"]
    assert [s["slot_number"] for s in slots] == [1]


def test_a_booked_act_takes_no_place_in_the_response_order(db):
    """It never answered. `declared_at` is what the ordinal is computed
    from, and an empty one sorts FIRST -- stealing #1 from the act that
    really did answer first."""
    _setup(db)
    assert _by_id(roster_for_gig(db, 780))[38]["declared_at"] is None


def test_committed_acts_sort_first(db):
    """What is settled, then what is pencilled in, then who is merely
    available -- the order both boards already use."""
    _setup(db)
    assert [int(r["artist_id"]) for r in roster_for_gig(db, 780)] == [38, 3]


# ── one row per act, never two ──────────────────────────────────────────

def test_an_act_that_answered_and_was_booked_keeps_one_row(db):
    _setup(db, declared_too=True)
    rows = roster_for_gig(db, 780)
    assert len([r for r in rows if int(r["artist_id"]) == 38]) == 1
    got = _by_id(rows)[38]
    assert got["already_on_this_gig"] is True
    assert got["booked_slot_number"] == 2, (
        '"Already booked" never said which slot')
    assert got["declared_at"] is not None, "it DID answer -- keep the time"


# ── what does not count as being on the night ───────────────────────────

def test_an_open_slot_carrying_a_stale_artist_id_is_not_a_booking(db):
    """The gig-level restore flips `cancelled` back to `open` without
    nulling `artist_id`, so an open slot can still carry one. Reading
    that as booked would announce an act nobody holds -- and offer the
    same slot in the pulldown two inches below."""
    _setup(db, slot2_status='open')
    assert set(_by_id(roster_for_gig(db, 780))) == {3}


def test_an_in_flight_slot_counts_and_names_its_status(db):
    """`pending_venue_approval` is waiting on this very venue."""
    _setup(db, slot2_status='pending_venue_approval')
    got = _by_id(roster_for_gig(db, 780))[38]
    assert got["already_on_this_gig"] is True
    assert got["booked_slot_status"] == 'pending_venue_approval'


def test_a_deleted_artist_is_not_listed(db):
    _setup(db)
    db.execute(text("UPDATE artists SET deleted_at = CURRENT_TIMESTAMP "
                    "WHERE id = 38"))
    db.commit()
    assert set(_by_id(roster_for_gig(db, 780))) == {3}


# ── the legacy shape ────────────────────────────────────────────────────

def test_a_legacy_single_slot_booking_is_still_listed(db):
    """A single-slot gig keeps its act on `gigs.artist_id` and may have
    NO `gig_slots` rows at all, so without the fallback the night with
    the least else on screen is the one that names nobody."""
    _setup(db, legacy=True)
    got = _by_id(roster_for_gig(db, 780))
    assert 38 in got
    assert got[38]["already_on_this_gig"] is True
    assert got[38]["booked_slot_number"] is None, (
        "there is no slot row to name")
