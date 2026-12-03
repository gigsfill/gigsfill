"""What "You have heard back from everyone" really means.

2026-12-03, the owner, of the gig modal: *"Verify the text line 'You
have heard back from everyone on your preferred list for this date.' is
accurate, that this only shows when all preferred artists have made a
choice on this gig."*

The sentence is drawn when `availability_awaiting` is empty and the
roster is not, so what it claims is exactly what `awaiting_reply`
excludes. This file states each exclusion as a case, so the claim is
checked against the function rather than against its docstring.

VERDICT, recorded here so the next reader does not have to re-derive it:
the sentence is accurate for every artist who has made a choice, and it
is accurate about the two parties the venue has deliberately taken out
of the running (a banned act, a deleted one). It is NOT a claim about
an act holding a live offer -- that act has not answered, and it leaves
the chase list the moment the offer goes out. That case is covered on
screen by the Offer Out block directly above the sentence, which names
the act and counts down its deadline, so the venue is not told the
night is settled; but the sentence on its own would read that way, and
`test_an_act_holding_a_live_offer_is_not_an_answer` is here so that
anyone moving either block knows the two are load-bearing together.
"""
import datetime as _dtm

import pytest
from sqlalchemy import text

from backend.services.venue_lineup import awaiting_reply, roster_for_gig

GIG_DATE = (_dtm.date.today() + _dtm.timedelta(days=30)).isoformat()


@pytest.fixture
def aztec(db):
    """One hand-booking venue, one open night, two approved preferred
    acts, neither of whom has done anything yet."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (900, 'V', 'Owner', 'v900@t.test', 'h'),
               (901, 'A', 'One', 'a901@t.test', 'h'),
               (902, 'B', 'Two', 'a902@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state,
                            booking_mode, timezone)
        VALUES (900, 900, 'Aztec', 'Shawnee', 'OK', 'venue_books',
                'America/Chicago')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles)
        VALUES (910, 901, 'First Act', 'Shawnee', 'OK', 'Live Band',
                'Full Band', 'Rock'),
               (911, 902, 'Second Act', 'Shawnee', 'OK', 'Live Band',
                'Full Band', 'Rock')"""))
    for aid in (910, 911):
        db.execute(text("""
            INSERT INTO preferred_artists (venue_id, artist_id, status)
            VALUES (900, :a, 'approved')"""), {"a": aid})
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, styles, is_multi_slot,
                          is_draft, title)
        VALUES (900, 900, :d, '19:00', '23:00', 400, 'open', 'Live Band',
                'Rock', 1, 0, 'The Night')"""), {"d": GIG_DATE})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, band_formats, styles)
        VALUES (950, 900, 1, '19:00', '21:00', 200, 'open', 'Live Band',
                'Full Band', 'Rock'),
               (951, 900, 2, '21:00', '23:00', 200, 'open', 'Live Band',
                'Full Band', 'Rock')"""))
    db.commit()
    return {"venue": 900, "gig": 900, "first": 910, "second": 911}


def _waiting(db, az):
    return {int(a["artist_id"]) for a in awaiting_reply(db, az["venue"],
                                                        az["gig"])}


def _declare(db, aid, source="availability", **cols):
    base = {"gig_id": 900, "artist_id": aid, "source": source,
            "position": 0, "offer_sent": 0, "offer_declined": 0}
    base.update(cols)
    keys = ", ".join(base)
    vals = ", ".join(":" + k for k in base)
    db.execute(text(f"INSERT INTO gig_waitlist ({keys}) VALUES ({vals})"),
               base)
    db.commit()


# ── the baseline: the sentence must NOT show ────────────────────────────

def test_an_act_that_has_done_nothing_is_still_waited_on(db, aztec):
    assert _waiting(db, aztec) == {910, 911}, (
        "with nobody having answered, the chase list is the whole roster "
        "and the 'heard back from everyone' sentence cannot appear")


# ── each way an act leaves the chase list ───────────────────────────────

def test_declaring_availability_counts_as_an_answer(db, aztec):
    _declare(db, 910)
    assert _waiting(db, aztec) == {911}


def test_being_booked_on_the_night_counts_as_an_answer(db, aztec):
    """Booked is a stronger yes than available."""
    db.execute(text("UPDATE gig_slots SET status = 'booked', artist_id = 910 "
                    "WHERE id = 950"))
    db.commit()
    assert _waiting(db, aztec) == {911}


def test_a_banned_act_leaves_the_list(db, aztec):
    """Not an answer, but the venue removed them from the running
    itself -- 'everyone on your preferred list' no longer includes an
    act the venue said never to."""
    db.execute(text("""
        INSERT INTO venue_artist_bans (venue_id, artist_id)
        VALUES (900, 910)"""))
    db.commit()
    assert _waiting(db, aztec) == {911}


def test_a_deleted_act_leaves_the_list(db, aztec):
    db.execute(text("UPDATE artists SET deleted_at = CURRENT_TIMESTAMP "
                    "WHERE id = 910"))
    db.commit()
    assert _waiting(db, aztec) == {911}


def test_losing_approval_leaves_the_list(db, aztec):
    """The scope is the APPROVED preferred roster, so withdrawing
    approval is another way the sentence becomes true."""
    db.execute(text("UPDATE preferred_artists SET status = 'revoked' "
                    "WHERE venue_id = 900 AND artist_id = 910"))
    db.commit()
    assert _waiting(db, aztec) == {911}


# ── the case the sentence does NOT cover ────────────────────────────────

def test_an_act_holding_a_live_offer_is_not_an_answer(db, aztec):
    """A `source='hold'` row with the offer SENT and nothing answered.

    The act has not made a choice -- it is counting down a deadline --
    yet it leaves the chase list, so an empty chase list does not mean
    every act has chosen. The Offer Out block directly above the
    sentence is what keeps the screen honest here: it names the act and
    the time it has left. Moving either block away from the other
    re-opens this.
    """
    _declare(db, 910, source="hold", offer_sent=1,
             offer_expires_at="2099-01-01 00:00:00")
    assert _waiting(db, aztec) == {911}, (
        "an act with an offer out is excluded from the chase list")

    # And it is not in the roster either, so it cannot be mistaken for
    # somebody who answered.
    assert 910 not in {int(r["artist_id"])
                       for r in roster_for_gig(db, aztec["gig"])}


# ── the whole claim, end to end ─────────────────────────────────────────

def test_the_sentence_is_true_when_every_act_has_chosen(db, aztec):
    """Both acts answer; the chase list empties and the roster fills.
    This is the configuration the sentence is written for."""
    _declare(db, 910)
    _declare(db, 911)
    assert _waiting(db, aztec) == set()
    assert {int(r["artist_id"]) for r in roster_for_gig(db, aztec["gig"])} \
        == {910, 911}


def test_a_decline_keeps_the_act_on_the_chase_list(db, aztec):
    """"Has not answered" and "answered no" are two states, and a no is
    still something the venue needs to see -- so a declined act stays
    LISTED and the sentence does not appear over a date somebody has
    turned down (CLAUDE.md, `gig_artist_declines`)."""
    from backend.services import gig_reminders
    gig_reminders.record_decline(db, aztec["gig"], 910)
    db.commit()
    waiting = awaiting_reply(db, aztec["venue"], aztec["gig"])
    by_id = {int(a["artist_id"]): a for a in waiting}
    assert 910 in by_id, "a no must not read as silence"
    assert by_id[910].get("said_no") is True
