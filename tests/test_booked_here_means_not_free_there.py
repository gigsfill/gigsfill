"""An act books one room; the other rooms it can still play keep it.

2026-12-04, the owner: *"if there are multiple venues getting
availability, if the artist clicks that they are available for multiple
venues, asking as soon as a venue offers them a spot and they book it and
accept it. We should automatically mark their availability as unavailable
for the other venues."*

And then, on the first version, which released everything on the same
DATE: *"technically, an artist could play two rooms in a day if the set
times are far enough apart. some bands I know play a 1:48 PM gig and then
they play again from 7 to 9 PM around town. So that shouldn't be an
issue."*

That correction is what this file mostly pins, because the error ran in
the expensive direction: a date-wide release DESTROYS an answer the act
really gave, silently, and the act has no way to know. So the rule is
TIMES, and the exact case he described -- a 1:48 PM matinee and a 7 PM
set -- is the first test here.

And: *"I don't think we should notify venues that the artist has another
gig or is booked at another venue. That's for the artist to figure
out."* So nothing is sent to any venue, including one that had PICKED
the act. That is a real cost and it is pinned as a decision rather than
left as an absence -- `withdraw_availability` DOES notify in that case,
so the difference has to be deliberate on purpose.
"""
import datetime as _dtm

import pytest
from sqlalchemy import text

from backend.services.availability_release import (release_other_venues,
                                                   warn_artist_of_clashes)

DAY = (_dtm.date.today() + _dtm.timedelta(days=21)).isoformat()
OTHER_DAY = (_dtm.date.today() + _dtm.timedelta(days=22)).isoformat()

ART, BOOKER, PLANNER, OFFERER = 620, 610, 611, 612


@pytest.fixture
def world(db):
    """One act; three hand-booking venues all wanting the same night.

    The BOOKED gig is a matinee, 13:48-16:00 -- the owner's own example,
    so the default configuration here is the one that must NOT release.
    """
    from tests.conftest import create_real_table
    create_real_table(db, "preferred_artists")
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (600, 'A', 'Act', 'a600@t.test', 'h'),
               (601, 'V', 'One', 'v601@t.test', 'h'),
               (602, 'V', 'Two', 'v602@t.test', 'h'),
               (603, 'V', 'Three', 'v603@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state,
                            booking_mode, timezone)
        VALUES (610, 601, 'The Matinee', 'Shawnee', 'KS', 'venue_books',
                'America/Chicago'),
               (611, 602, 'The Planner', 'Shawnee', 'KS', 'venue_books',
                'America/Chicago'),
               (612, 603, 'The Offerer', 'Shawnee', 'KS', 'venue_books',
                'America/Chicago')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats)
        VALUES (620, 600, 'The Act', 'Shawnee', 'KS', 'Live Band',
                'Full Band')"""))
    gigs = [
        # id,  venue,   date,      start,   end
        (630, 610, DAY, '13:48', '16:00'),   # the booking: a matinee
        (631, 611, DAY, '19:00', '21:00'),   # that evening, elsewhere
        (632, 612, DAY, '19:00', '21:00'),   # ditto, the offer venue
        (633, 610, OTHER_DAY, '20:00', '23:00'),
        (634, 611, OTHER_DAY, '20:00', '23:00'),
    ]
    for gid, vid, d, st, en in gigs:
        db.execute(text("""
            INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                              status, artist_type, is_multi_slot, is_draft)
            VALUES (:g, :v, :d, :s, :e, 300, 'open', 'Live Band', 0, 0)"""),
            {"g": gid, "v": vid, "d": d, "s": st, "e": en})
    db.commit()
    return {"booked_gig": 630, "planner_gig": 631, "offerer_gig": 632,
            "same_venue_other_night": 633, "other_venue_other_night": 634}


def _avail(db, gig_id, artist_id=ART, picked=False):
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, position,
                                  offer_sent, offer_declined, picked_at)
        VALUES (:g, :a, 'availability', 0, 0, 0,
                CASE WHEN :p = 1 THEN CURRENT_TIMESTAMP ELSE NULL END)"""),
        {"g": gig_id, "a": artist_id, "p": 1 if picked else 0})
    db.commit()


def _offer(db, gig_id, artist_id=ART):
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, position,
                                  offer_sent, offer_declined, finalized_at,
                                  offer_expires_at)
        VALUES (:g, :a, 'hold', 0, 1, 0, CURRENT_TIMESTAMP,
                '2099-01-01 00:00:00')"""), {"g": gig_id, "a": artist_id})
    db.commit()


def _rows(db, gig_id, artist_id=ART):
    return db.execute(
        text("SELECT COUNT(*) FROM gig_waitlist "
             "WHERE gig_id = :g AND artist_id = :a"),
        {"g": gig_id, "a": artist_id}).scalar()


def _retime(db, gig_id, start, end):
    db.execute(text("UPDATE gigs SET start_time = :s, end_time = :e "
                    "WHERE id = :g"), {"s": start, "e": end, "g": gig_id})
    db.commit()


def _go(db, w):
    return release_other_venues(db, ART, w["booked_gig"], BOOKER, DAY)


# ── the owner's correction, first ───────────────────────────────────────

def test_a_matinee_booking_leaves_the_evening_alone(db, world):
    """*"some bands I know play a 1:48 PM gig and then they play again
    from 7 to 9 PM around town."* 13:48-16:00 booked; 19:00-21:00 kept.

    Delete the time test and this is the check that goes red.
    """
    _avail(db, world["planner_gig"])
    out = _go(db, world)
    assert out["released"] == 0, out
    assert out["kept"] == 1, out
    assert _rows(db, world["planner_gig"]) == 1, (
        "an answer the act really gave was deleted over a date match")


def test_an_overlapping_set_IS_released(db, world):
    """The other half. Without it "released nothing, ever" passes the
    test above."""
    _retime(db, world["planner_gig"], '15:00', '18:00')   # clashes
    _avail(db, world["planner_gig"])
    out = _go(db, world)
    assert out["released"] == 1, out
    assert _rows(db, world["planner_gig"]) == 0


def test_back_to_back_is_not_a_clash(db, world):
    """16:00 finish, 16:00 start. Tight, not impossible -- and calling it
    a conflict deletes an answer the act chose to give."""
    _retime(db, world["planner_gig"], '16:00', '19:00')
    _avail(db, world["planner_gig"])
    assert _go(db, world)["released"] == 0
    assert _rows(db, world["planner_gig"]) == 1


def test_an_overnight_set_is_measured_past_midnight(db, world):
    """21:00-01:00 ends BEFORE it starts on a 24-hour clock. Compared
    raw, every overnight set looks zero-length and clashes with
    nothing."""
    _retime(db, world["booked_gig"], '21:00', '01:00')
    _retime(db, world["planner_gig"], '22:00', '23:30')
    _avail(db, world["planner_gig"])
    assert _go(db, world)["released"] == 1


def test_a_gig_with_no_usable_times_is_left_alone(db, world):
    """An unknown is not a conflict. Releasing on a date match alone is
    exactly the behaviour the owner rejected."""
    _retime(db, world["planner_gig"], '', '')
    _avail(db, world["planner_gig"])
    out = _go(db, world)
    assert out["released"] == 0, out


def test_a_booking_with_no_usable_time_releases_nothing(db, world):
    """Same rule from the other side: with nothing to measure against,
    do nothing rather than fall back to the date."""
    _retime(db, world["booked_gig"], '', '')
    _retime(db, world["planner_gig"], '13:00', '23:00')
    _avail(db, world["planner_gig"])
    assert _go(db, world)["released"] == 0


# ── a multi-slot night is only blocked if EVERY slot is ─────────────────

def test_a_night_with_one_free_slot_is_kept(db, world):
    """One slot clashes, one does not: the act could still play the
    second, so the venue's night is still live for them."""
    db.execute(text("UPDATE gigs SET is_multi_slot = 1 WHERE id = :g"),
               {"g": world["planner_gig"]})
    for n, (s, e) in enumerate([('15:00', '17:00'), ('20:00', '22:00')], 1):
        db.execute(text("""
            INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time,
                                   pay, status, artist_type)
            VALUES (:g, :n, :s, :e, 200, 'open', 'Live Band')"""),
            {"g": world["planner_gig"], "n": n, "s": s, "e": e})
    db.commit()
    _avail(db, world["planner_gig"])
    out = _go(db, world)
    assert out["released"] == 0, out
    assert _rows(db, world["planner_gig"]) == 1


def test_a_night_whose_every_slot_clashes_is_released(db, world):
    db.execute(text("UPDATE gigs SET is_multi_slot = 1 WHERE id = :g"),
               {"g": world["planner_gig"]})
    for n, (s, e) in enumerate([('14:00', '15:00'), ('15:00', '16:00')], 1):
        db.execute(text("""
            INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time,
                                   pay, status, artist_type)
            VALUES (:g, :n, :s, :e, 200, 'open', 'Live Band')"""),
            {"g": world["planner_gig"], "n": n, "s": s, "e": e})
    db.commit()
    _avail(db, world["planner_gig"])
    assert _go(db, world)["released"] == 1


def test_the_booked_slots_own_time_is_what_counts(db, world):
    """On a multi-slot booking the act committed to ONE slot, not the
    whole night -- the gig's window would span every set and release
    far too much."""
    db.execute(text("UPDATE gigs SET is_multi_slot = 1, start_time = '12:00',"
                    " end_time = '23:00' WHERE id = :g"),
               {"g": world["booked_gig"]})
    db.execute(text("""
        INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, artist_id)
        VALUES (:g, 1, '13:48', '16:00', 200, 'booked', 'Live Band', :a)"""),
        {"g": world["booked_gig"], "a": ART})
    db.commit()
    _avail(db, world["planner_gig"])            # 19:00-21:00
    out = _go(db, world)
    assert out["released"] == 0, (
        "the whole gig's 12:00-23:00 window was used instead of the "
        "booked slot's")


# ── scope: the right venue, the right night, the right act ─────────────

def test_the_booked_venues_own_other_night_is_left_alone(db, world):
    _avail(db, world["booked_gig"])
    assert _go(db, world)["released"] == 0
    assert _rows(db, world["booked_gig"]) == 1


def test_another_date_is_left_alone(db, world):
    _retime(db, world["other_venue_other_night"], '13:48', '16:00')
    _avail(db, world["other_venue_other_night"])
    assert _go(db, world)["released"] == 0
    assert _rows(db, world["other_venue_other_night"]) == 1


def test_another_act_is_not_touched(db, world):
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type)
        VALUES (621, 600, 'Someone Else', 'Shawnee', 'KS', 'Live Band')"""))
    db.commit()
    _retime(db, world["planner_gig"], '15:00', '18:00')
    _avail(db, world["planner_gig"], artist_id=621)
    assert _go(db, world)["released"] == 0
    assert _rows(db, world["planner_gig"], 621) == 1


def test_a_cancelled_gig_elsewhere_is_skipped(db, world):
    _retime(db, world["planner_gig"], '15:00', '18:00')
    _avail(db, world["planner_gig"])
    db.execute(text("UPDATE gigs SET status = 'cancelled' WHERE id = :g"),
               {"g": world["planner_gig"]})
    db.commit()
    assert _go(db, world)["released"] == 0


# ── NO VENUE IS TOLD, which is a decision ──────────────────────────────

def test_no_venue_is_notified_even_when_it_had_picked_them(db, world):
    """*"I don't think we should notify venues that the artist has
    another gig or is booked at another venue. That's for the artist to
    figure out."*

    Pinned as a DECISION, not left as an absence. `withdraw_availability`
    notifies in exactly this case, on the reasoning that the venue's
    working line-up silently lost a name -- so a future reader finding
    this gap would reasonably "fix" it. The cost is real and accepted:
    the pick disappears from that venue's board and `finalize` is where
    it finds out.
    """
    _retime(db, world["planner_gig"], '15:00', '18:00')
    _avail(db, world["planner_gig"], picked=True)
    out = _go(db, world)
    assert out["released"] == 1, out
    assert db.execute(text("SELECT COUNT(*) FROM notifications")).scalar() == 0, (
        "a venue was told the act is booked elsewhere")


# ── a live offer stands, and the ACT is told ────────────────────────────

def test_a_clashing_offer_is_left_standing(db, world):
    """*"Leave it, tell the artist."* Declining for them is GigsFill
    saying no to a waiting venue on the act's behalf -- and the act may
    intend to cancel the new booking instead."""
    _retime(db, world["offerer_gig"], '15:00', '18:00')
    _offer(db, world["offerer_gig"])
    out = _go(db, world)
    assert _rows(db, world["offerer_gig"]) == 1, "a live offer was deleted"
    assert len(out["clashing_offers"]) == 1, out
    assert out["clashing_offers"][0]["gig_id"] == world["offerer_gig"]


def test_an_offer_that_does_not_clash_is_not_even_mentioned(db, world):
    """The matinee rule applies to the warning too -- telling the act
    about a 7 PM offer it can perfectly well play is noise."""
    _offer(db, world["offerer_gig"])            # 19:00-21:00
    assert _go(db, world)["clashing_offers"] == []


def test_the_act_is_warned_and_pointed_at_the_offer(db, world):
    _retime(db, world["offerer_gig"], '15:00', '18:00')
    _offer(db, world["offerer_gig"])
    out = _go(db, world)
    assert warn_artist_of_clashes(db, ART, out["clashing_offers"],
                                  DAY, 'The Matinee') == 1
    row = db.execute(text("""
        SELECT message, gig_id, entity_type FROM notifications
         WHERE notification_type = 'offer_clashes_with_booking'"""
    )).mappings().first()
    assert row, "the act was not warned"
    assert "Nothing has been declined for you" in row["message"]
    assert int(row["gig_id"]) == world["offerer_gig"], (
        "the row must point at the OFFER, which is the thing to act on")
    assert row["entity_type"] == "artist", (
        "an act-facing row stamped for the venue page is the wrong-side bug")


def test_a_declined_or_expired_offer_is_not_a_clash(db, world):
    _retime(db, world["offerer_gig"], '15:00', '18:00')
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, position,
                                  offer_sent, offer_declined, finalized_at,
                                  offer_expires_at)
        VALUES (:g, :a, 'hold', 0, 1, 1, CURRENT_TIMESTAMP,
                '2099-01-01 00:00:00')"""),
        {"g": world["offerer_gig"], "a": ART})
    db.commit()
    assert _go(db, world)["clashing_offers"] == []


# ── it never costs the booking ──────────────────────────────────────────

def test_a_broken_read_returns_quietly(db, world):
    class _Boom:
        def execute(self, *a, **k):
            raise RuntimeError("database is locked")

    out = release_other_venues(_Boom(), ART, 630, BOOKER, DAY)
    assert out["released"] == 0 and out["clashing_offers"] == []


def test_nonsense_arguments_do_nothing(db, world):
    for args in ((None, 630, BOOKER, DAY), (ART, 630, None, DAY),
                 (ART, 630, BOOKER, None), (ART, 630, BOOKER, "")):
        assert release_other_venues(db, *args)["released"] == 0, args


# ── the answer is REVERSED, not erased (2026-12-04) ─────────────────────
#
# The owner, having watched a withdrawal leave the night blank: *"oh, I
# see, it deletes my prior response so it's blank when we really wanted to
# say that I'm not available now. So instead of having to go blank, just
# have it reverse my selection. I'm not available now because I booked a
# gig at another venue."*
#
# The difference is what the VENUE can act on. Three states --- available,
# said nothing, can't play --- and the middle one means *"this act has not
# looked at the date"*. So deleting the row did not return the night to
# neutral; it told the venue something false, with no explanation and the
# act simply gone off the picking list. `awaiting_reply` LISTS a declined
# act with `said_no` for exactly this reason: a chase list that silently
# shrinks makes a venue wonder where somebody went.


def _declined(db, gig_id, artist_id=ART):
    return db.execute(
        text("SELECT source FROM gig_artist_declines "
             "WHERE gig_id = :g AND artist_id = :a"),
        {"g": gig_id, "a": artist_id}).scalar()


def test_a_released_night_reads_as_cant_play_not_as_silence(db, world):
    """The report itself. The row goes AND the no is recorded."""
    _retime(db, world["planner_gig"], '15:00', '18:00')   # clashes
    _avail(db, world["planner_gig"])
    out = _go(db, world)
    assert out["released"] == 1, out
    assert out["declined"] == 1, out
    assert _rows(db, world["planner_gig"]) == 0, "the availability row stayed"
    assert _declined(db, world["planner_gig"]) is not None, (
        "the night went blank instead of reading 'can't play' -- the venue "
        "is told this act never looked at the date, and the act vanishes "
        "off the picking list with no explanation")


def test_the_decline_records_why(db, world):
    """Nothing reads `source` yet. It is recorded because the answer is
    unrecoverable later, and because 'the act booked elsewhere' is the
    first question anyone will ask of a decline nobody pressed."""
    _retime(db, world["planner_gig"], '15:00', '18:00')
    _avail(db, world["planner_gig"])
    _go(db, world)
    assert _declined(db, world["planner_gig"]) == "booked_elsewhere", (
        "the decline is indistinguishable from one the artist typed")


def test_a_kept_night_is_not_declined_either(db, world):
    """The matinee case, the other half. A night the act CAN still play
    must not be answered on its behalf --- that is the error the owner
    stopped on 12-04, and recording a no would be the same mistake with a
    worse ending: a date-wide release lost an answer, this would invert
    one."""
    _avail(db, world["planner_gig"])            # 19:00-21:00, no clash
    out = _go(db, world)
    assert out["kept"] == 1 and out["released"] == 0, out
    assert out["declined"] == 0, out
    assert _declined(db, world["planner_gig"]) is None, (
        "an act that can play both nights was told it cannot play one"
    )
    assert _rows(db, world["planner_gig"]) == 1


def test_declaring_availability_again_is_the_way_back(db, world):
    """The reversal has to be reversible, or this is a one-way door that
    an act cannot undo from any screen. `join_waitlist` calls
    `clear_decline` unconditionally for precisely this, and that is the
    ONLY route back to yes --- so a test of the flip that does not check
    it is pinning half a feature."""
    from backend.services import gig_reminders as _gr
    _retime(db, world["planner_gig"], '15:00', '18:00')
    _avail(db, world["planner_gig"])
    _go(db, world)
    assert _gr.has_declined(db, world["planner_gig"], ART)
    _gr.clear_decline(db, world["planner_gig"], ART)
    assert not _gr.has_declined(db, world["planner_gig"], ART), (
        "nothing clears this, so the act is stuck at 'can't play'"
    )


def test_recording_the_answer_twice_is_harmless(db, world):
    """`record_decline` is ON CONFLICT DO NOTHING, and this runs from
    `notify_gig_booked`, which five booking doors reach --- a retry, a
    double-press or a re-delivered booking must not raise where the money
    has already moved."""
    from backend.services import gig_reminders as _gr
    _retime(db, world["planner_gig"], '15:00', '18:00')
    _avail(db, world["planner_gig"])
    assert _go(db, world)["declined"] == 1
    # Second pass: the availability row is gone, so nothing is released and
    # nothing is recorded again, and crucially nothing raises.
    out = _go(db, world)
    assert out["released"] == 0 and out["declined"] == 0, out
    assert _gr.has_declined(db, world["planner_gig"], ART)


def test_the_release_survives_a_decline_that_cannot_be_written(db, world,
                                                               monkeypatch):
    """The row is already gone by then, so a failure here leaves the night
    reading 'said nothing' --- the OLD behaviour, which is a loss and not a
    corruption. It must not roll the release back: re-adding the
    availability would tell the venue the act is free for a set it cannot
    play, which is the one outcome worse than silence."""
    from backend.services import gig_reminders as _gr2
    from backend.services import availability_release as ar
    _retime(db, world["planner_gig"], '15:00', '18:00')
    _avail(db, world["planner_gig"])

    def _boom(*a, **k):
        raise RuntimeError("declines table is on fire")

    # `release_other_venues` imports `gig_reminders` INSIDE itself, so the
    # module attribute is the only patch point that reaches it -- patching
    # a name on `availability_release` would bind nothing and this test
    # would pass by not testing the failure path at all.
    monkeypatch.setattr(_gr2, "record_decline", _boom)
    out = ar.release_other_venues(db, ART, world["booked_gig"], BOOKER, DAY)
    assert out["released"] == 1, out
    assert out["declined"] == 0, out
    assert _rows(db, world["planner_gig"]) == 0, (
        "the release was rolled back, so the act is still advertised as "
        "available for a set that clashes with the gig it just booked"
    )
