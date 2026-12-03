"""An artist can say "I can't play this one", and the venue stops asking.

2026-12-02, the owner: *"artists don't have a way to say 'I'm Not
Available', so nobody knows if the artist hasn't seen this date yet so
hasn't responded or they have but can't play. It would make sense that we
track this so we don't bug them later, hey you didn't respond to this and
that date, when in fact they did look at it, but didn't mark anything
because they can't play. We should know this. So, maybe we have 'I'm
Available' and 'Un-Available' buttons, both are unclicked by default. When
clicked, they glow bright so artist can easily see that's what they've
chosen."*

**The store already existed.** `gig_artist_declines` has been in the
schema since the venue-fired reminder shipped, written by that email's
*"Can't play this one"* link, and already respected by the three automatic
open-gig blasts, the 6am digest, the multi-date batch blast and the manual
reminder's cooldown. Two things were missing:

  * a door the ARTIST could reach from a screen -- the only one was a link
    in one email, so an act that simply looked and moved on left no trace;
  * anything on the VENUE's side reading it. `venue_lineup.awaiting_reply`
    did not, so a declined act sat in *"Show the N you have not heard
    from"* with a live Ask button beside it. The venue's own screen was
    the last place still treating a no as a silence, which is precisely
    the complaint.

THREE STATES, and the middle one is the feature. Available / nothing said
/ can't play. The tests below pin all three transitions INCLUDING the way
back to the middle, because a two-state control that cannot return to
silence traps an act that mis-clicked.
"""
import pytest
from sqlalchemy import text

from backend.routes import waitlist as wl
from backend.services import gig_reminders as gr
from backend.services import venue_lineup as vl


class _U:
    def __init__(self, uid):
        self.id = uid
        self.is_admin = "false"


@pytest.fixture
def stage(db):
    """A hand-booking venue, a future night, and two approved acts."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (600, 'Az', 'Owner', 'no1@t.test', 'h'),
               (601, 'Act', 'One', 'no2@t.test', 'h'),
               (602, 'Act', 'Two', 'no3@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state,
                            booking_mode, timezone)
        VALUES (600, 600, 'The Aztec', 'Shawnee', 'OK',
                'venue_books', 'America/Chicago')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles) VALUES
            (610, 601, 'Act One', 'Shawnee', 'OK', 'Live Band',
             'Full Band', 'Rock'),
            (611, 602, 'Act Two', 'Shawnee', 'OK', 'Live Band',
             'Full Band', 'Rock')"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft, title)
        VALUES (600, 600, '2099-07-04', '20:00', '23:00', 400, 'open',
                'Live Band', 1, 0, 'Fourth')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, band_formats, styles)
        VALUES (650, 600, 1, '20:00', '23:00', 400, 'open', 'Live Band',
                'Full Band', 'Rock')"""))
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status)
        VALUES (600, 610, 'approved'), (600, 611, 'approved')"""))
    db.commit()
    return {"venue": 600, "gig": 600, "one": 610, "two": 611,
            "slot": 650, "u1": 601, "u2": 602}


def _avail(db, stage, artist, user):
    return wl.get_artist_availability(artist_id=artist, user=_U(user), db=db)


def _chase(db, stage, artist_id):
    rows = vl.awaiting_reply(db, stage["venue"], stage["gig"])
    for r in rows:
        if int(r["artist_id"]) == int(artist_id):
            return r
    return None


# ── the three states, and the way back to the middle ────────────────────

def test_nothing_said_is_its_own_state(db, stage):
    a = _avail(db, stage, stage["one"], stage["u1"])
    assert stage["gig"] not in a["gig_ids"]
    assert stage["gig"] not in a["unavailable_gig_ids"]


def test_saying_no_is_recorded(db, stage):
    wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                        user=_U(stage["u1"]), db=db)
    a = _avail(db, stage, stage["one"], stage["u1"])
    assert stage["gig"] in a["unavailable_gig_ids"]
    assert stage["gig"] not in a["gig_ids"]


def test_it_goes_through_the_one_writer(db, stage):
    """`gig_reminders` owns the table and the email door already uses its
    helpers. A local INSERT here would be a second writer, and `source`
    and the ON CONFLICT are exactly what would drift."""
    wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                        user=_U(stage["u1"]), db=db)
    assert gr.has_declined(db, stage["gig"], stage["one"]) is True
    src = db.execute(text("""SELECT source FROM gig_artist_declines
                              WHERE gig_id = :g AND artist_id = :a"""),
                     {"g": stage["gig"], "a": stage["one"]}).scalar()
    assert src == "calendar", src


def test_pressing_it_again_returns_to_silence(db, stage):
    """NOT to "available". The three states are distinct, and a control
    that cannot get back to the middle one traps an act that mis-clicked
    -- which is the whole shape the owner described ("both are unclicked
    by default")."""
    wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                        user=_U(stage["u1"]), db=db)
    wl.clear_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                         user=_U(stage["u1"]), db=db)
    a = _avail(db, stage, stage["one"], stage["u1"])
    assert stage["gig"] not in a["unavailable_gig_ids"]
    assert stage["gig"] not in a["gig_ids"], (
        "clearing a no turned into a yes")


def test_both_doors_are_idempotent(db, stage):
    """The button is drawn from a payload that may be seconds stale, so a
    double press must not be an error the act has to read."""
    for _ in range(2):
        wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                            user=_U(stage["u1"]), db=db)
    for _ in range(2):
        wl.clear_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                             user=_U(stage["u1"]), db=db)
    assert gr.has_declined(db, stage["gig"], stage["one"]) is False


# ── the two answers are mutually exclusive ──────────────────────────────

def test_saying_no_withdraws_an_existing_yes(db, stage):
    """Holding both would put the act on the venue's roster and on its
    declined list at once, and the board reads both."""
    db.execute(text("""INSERT INTO gig_waitlist
                           (gig_id, artist_id, source, position)
                       VALUES (:g, :a, 'availability', 0)"""),
               {"g": stage["gig"], "a": stage["one"]})
    db.commit()
    assert stage["gig"] in _avail(db, stage, stage["one"],
                                  stage["u1"])["gig_ids"]
    out = wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                              user=_U(stage["u1"]), db=db)
    assert out["withdrew"] is True
    a = _avail(db, stage, stage["one"], stage["u1"])
    assert stage["gig"] not in a["gig_ids"], "still on the venue's roster"
    assert stage["gig"] in a["unavailable_gig_ids"]
    assert not db.execute(
        text("""SELECT 1 FROM gig_waitlist
                 WHERE gig_id = :g AND artist_id = :a"""),
        {"g": stage["gig"], "a": stage["one"]}).first()


def test_the_withdrawal_tells_a_venue_that_had_picked_them(db, stage):
    """It goes through `withdraw_availability` rather than a local DELETE
    precisely for this: the venue's working line-up just lost a name, and
    `finalize` would otherwise be the moment it found out."""
    db.execute(text("""INSERT INTO gig_waitlist
                           (gig_id, artist_id, source, position, picked_at,
                            picked_slot_id)
                       VALUES (:g, :a, 'availability', 0,
                               CURRENT_TIMESTAMP, :s)"""),
               {"g": stage["gig"], "a": stage["one"], "s": stage["slot"]})
    db.commit()
    wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                        user=_U(stage["u1"]), db=db)
    n = db.execute(text("""SELECT COUNT(*) FROM notifications
                            WHERE gig_id = :g
                              AND notification_type = 'availability_withdrawn'"""),
                   {"g": stage["gig"]}).scalar()
    assert n and int(n) >= 1, "the venue was not told its pick walked away"


# ── the states where a DIFFERENT control is the honest one ──────────────

def test_a_booked_act_is_refused_and_pointed_at_cancel(db, stage):
    """"I can't play" about a gig you are booked for is a cancellation,
    which has a contract and possibly a charge behind it."""
    db.execute(text("""UPDATE gig_slots SET status = 'booked', artist_id = :a
                        WHERE id = :s"""),
               {"a": stage["one"], "s": stage["slot"]})
    db.commit()
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                            user=_U(stage["u1"]), db=db)
    assert e.value.status_code == 409
    assert "cancel" in str(e.value.detail).lower(), e.value.detail
    assert gr.has_declined(db, stage["gig"], stage["one"]) is False


def test_a_live_offer_is_refused_and_pointed_at_decline(db, stage):
    """Declining the offer advances the rotation and tells the venue.
    Saying "can't play" instead would leave the offer open and the venue
    waiting on an answer that had already been given elsewhere."""
    db.execute(text("""INSERT INTO gig_waitlist
                           (gig_id, artist_id, source, position, offer_sent,
                            offer_sent_at, offer_expires_at, picked_slot_id)
                       VALUES (:g, :a, 'hold', 0, 1, datetime('now'),
                               datetime('now', '+48 hours'), :s)"""),
               {"g": stage["gig"], "a": stage["one"], "s": stage["slot"]})
    db.commit()
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                            user=_U(stage["u1"]), db=db)
    assert e.value.status_code == 409
    assert "decline" in str(e.value.detail).lower(), e.value.detail


def test_a_cancelled_gig_is_refused(db, stage):
    db.execute(text("UPDATE gigs SET status = 'cancelled' WHERE id = :g"),
               {"g": stage["gig"]})
    db.commit()
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                            user=_U(stage["u1"]), db=db)
    assert e.value.status_code == 409


def test_a_past_date_is_refused_on_the_venues_clock(db, stage):
    """Bound from `venue_today`, not asked of SQL: `date('now')` is UTC and
    would call tonight's date yesterday for part of every evening
    (CLAUDE.md, the three clocks)."""
    db.execute(text("UPDATE gigs SET date = '2000-01-01' WHERE id = :g"),
               {"g": stage["gig"]})
    db.commit()
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                            user=_U(stage["u1"]), db=db)
    assert e.value.status_code == 409
    assert "passed" in str(e.value.detail).lower(), e.value.detail


def test_clearing_is_allowed_even_on_a_dead_gig(db, stage):
    """Un-saying "I can't play" is always safe, and on a past or cancelled
    gig it changes nothing -- so a refusal there would be a dead button
    for no gain."""
    wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                        user=_U(stage["u1"]), db=db)
    db.execute(text("UPDATE gigs SET status = 'cancelled' WHERE id = :g"),
               {"g": stage["gig"]})
    db.commit()
    wl.clear_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                         user=_U(stage["u1"]), db=db)
    assert gr.has_declined(db, stage["gig"], stage["one"]) is False


def test_another_users_artist_is_refused(db, stage):
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["two"],
                            user=_U(stage["u1"]), db=db)


# ── THE HALF THE COMPLAINT IS ABOUT: the venue stops asking ─────────────

def test_the_chase_list_says_they_answered_no(db, stage):
    """Before this, `awaiting_reply` showed a declined act as "no reply
    yet" with a live Ask beside it -- the venue's own screen was the last
    place treating a no as a silence."""
    before = _chase(db, stage, stage["one"])
    assert before is not None and before["said_no"] is False
    assert before["can_nudge"] is True
    wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                        user=_U(stage["u1"]), db=db)
    after = _chase(db, stage, stage["one"])
    assert after is not None, "the act vanished from the chase list"
    assert after["said_no"] is True


def test_and_the_ask_button_is_refused(db, stage):
    """The three automatic senders have skipped such an act for months.
    This is the manual one catching up -- and the Ask is the button the
    owner's sentence is literally about."""
    wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                        user=_U(stage["u1"]), db=db)
    assert _chase(db, stage, stage["one"])["can_nudge"] is False


def test_it_is_listed_rather_than_dropped(db, stage):
    """A chase list that silently shrinks makes a venue wonder where
    somebody went, and "they said no" is what it needs while deciding who
    to ask next."""
    wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                        user=_U(stage["u1"]), db=db)
    ids = [int(r["artist_id"]) for r in
           vl.awaiting_reply(db, stage["venue"], stage["gig"])]
    assert stage["one"] in ids


def test_one_acts_no_does_not_silence_another(db, stage):
    wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                        user=_U(stage["u1"]), db=db)
    other = _chase(db, stage, stage["two"])
    assert other["said_no"] is False
    assert other["can_nudge"] is True


def test_clearing_puts_them_back_in_the_chase_list(db, stage):
    wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                        user=_U(stage["u1"]), db=db)
    wl.clear_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                         user=_U(stage["u1"]), db=db)
    row = _chase(db, stage, stage["one"])
    assert row["said_no"] is False
    assert row["can_nudge"] is True


# ── THE OTHER DIRECTION, which the collapsed control made load-bearing ──
#
# 2026-12-02, after the first pass: *"the Gig Details modal has 5 butons
# across bottom and the 'Mark as Un-Available' button doesn't fit. Let's
# simplify this... If artist clicks 'I'm Available', just show the 'Can't
# Play' button... If they click 'Can't Play', only show the 'I'm
# Available' button... Un-Available and 'Can't Play' are the same thing."*
#
# That retires the withdraw button, so declaring availability is now the
# ONLY way to turn a no into a yes -- which makes it the one path that has
# to clear the other answer. Without this an act that changed its mind
# would sit on the venue's roster AND on its declined list, with
# `awaiting_reply` reporting `said_no` true about a row listed above it.


def _declare(db, stage, artist, user):
    return wl.join_waitlist(gig_id=stage["gig"], artist_id=artist,
                            user=_U(user), db=db)


def test_saying_yes_clears_a_prior_no(db, stage):
    wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                        user=_U(stage["u1"]), db=db)
    _declare(db, stage, stage["one"], stage["u1"])
    a = _avail(db, stage, stage["one"], stage["u1"])
    assert stage["gig"] in a["gig_ids"], "the yes did not land"
    assert stage["gig"] not in a["unavailable_gig_ids"], (
        "the act now holds BOTH answers")
    assert gr.has_declined(db, stage["gig"], stage["one"]) is False


def test_and_the_venue_sees_the_change_of_mind(db, stage):
    """The half that matters to the venue: a stale decline would keep the
    Ask button refused and `said_no` true for an act sitting in the roster
    above it, which reads as the board contradicting itself."""
    wl.mark_unavailable(gig_id=stage["gig"], artist_id=stage["one"],
                        user=_U(stage["u1"]), db=db)
    assert _chase(db, stage, stage["one"])["said_no"] is True
    _declare(db, stage, stage["one"], stage["u1"])
    # It leaves the chase list entirely now -- it has a row, so it is an
    # availability on the roster rather than somebody to chase.
    assert _chase(db, stage, stage["one"]) is None
    roster = [int(r["artist_id"]) for r in vl.roster_for_gig(db, stage["gig"])]
    assert stage["one"] in roster, "the act is on neither list"
    assert gr.has_declined(db, stage["gig"], stage["one"]) is False, (
        "the roster shows a yes while the declines table still says no")


def test_declaring_without_a_prior_no_is_unaffected(db, stage):
    """`clear_decline` runs unconditionally, so the no-op path has to stay
    a no-op -- this is the common case and it must not raise."""
    _declare(db, stage, stage["one"], stage["u1"])
    a = _avail(db, stage, stage["one"], stage["u1"])
    assert stage["gig"] in a["gig_ids"]
    assert stage["gig"] not in a["unavailable_gig_ids"]


def test_a_failed_clear_does_not_cost_the_artist_their_yes(db, stage,
                                                           monkeypatch):
    """The availability row is committed before the clear runs, so a raise
    there would lose the answer the act just gave. A stale decline is the
    lesser failure: the next press fixes it, and the venue sees an act on
    its roster rather than nothing at all."""
    import backend.services.gig_reminders as _grm
    monkeypatch.setattr(
        _grm, "clear_decline",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    out = _declare(db, stage, stage["one"], stage["u1"])
    assert out.get("status") == "joined", out
    assert stage["gig"] in _avail(db, stage, stage["one"],
                                  stage["u1"])["gig_ids"]
