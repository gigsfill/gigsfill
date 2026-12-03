"""Taking a published gig back off the calendar.

2026-12-03, the owner, of the Edit Gig modal: *"the button 'Save as
Draft' has hover text saying this gig is already published, which means
all preferred artists can see it. So, the user should be able to
un-publish it if they want to, so clicking this button and saving
changes should make it un-published, right? ... we shouldn't lose any
artist availability that we've collected, but the user just might want
to take this off calendar for now."*

He was right twice. `POST /api/gigs/{id}/unpublish` has existed since
drafts shipped and **nothing in the frontend ever called it** -- the
checkbox was disabled on an existing gig with a tooltip that only
described the state -- and it deletes nothing, so availability survives.

Asked which way to take the third guard (any `gig_waitlist` row refuses)
he chose to KEEP it: an act that raised its hand must not watch the date
vanish with no word. So the work was wiring, and the reason for a
refusal now has to reach the screen -- hence
`unpublish_block_reason`, called by the POST and by
`GET /unpublish-impact`, with no second copy in JavaScript.

What this pins:
  * the happy path, and that availability/waitlist rows SURVIVE it
  * each of the three refusals, by its own cause
  * that the impact read and the write agree, which is the whole point
    of sharing the helper
  * that a draft is not offered the control at all
"""
import datetime as _dtm
import types

import pytest
from sqlalchemy import text

from backend.routes.gigs import unpublish_gig, unpublish_impact

GIG_DATE = (_dtm.date.today() + _dtm.timedelta(days=30)).isoformat()


@pytest.fixture
def venue(db):
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (700, 'V', 'Owner', 'v700@t.test', 'h'),
               (701, 'A', 'Act', 'a701@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state,
                            booking_mode, timezone)
        VALUES (700, 700, 'Aztec', 'Shawnee', 'OK', 'venue_books',
                'America/Chicago')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles)
        VALUES (710, 701, 'The Act', 'Shawnee', 'OK', 'Live Band',
                'Full Band', 'Rock')"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft,
                          title)
        VALUES (700, 700, :d, '19:00', '23:00', 400, 'open', 'Live Band',
                1, 0, 'The Night')"""), {"d": GIG_DATE})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (750, 700, 1, '19:00', '21:00', 200, 'open', 'Live Band')"""))
    db.commit()
    return types.SimpleNamespace(id=700)


def _is_draft(db):
    return int(db.execute(
        text("SELECT COALESCE(is_draft, 0) FROM gigs WHERE id = 700")
    ).scalar() or 0)


# ── the path the owner asked for ────────────────────────────────────────

def test_an_untouched_published_gig_comes_off_the_calendar(db, venue):
    assert unpublish_impact(700, user=venue, db=db)["can_unpublish"] is True
    assert unpublish_gig(700, user=venue, db=db)["ok"] is True
    assert _is_draft(db) == 1


def test_nothing_about_the_gig_is_deleted(db, venue):
    """*"we shouldn't lose any artist availability that we've
    collected"*. Un-publishing is a visibility change and nothing else:
    the slot rows and the gig itself are untouched."""
    unpublish_gig(700, user=venue, db=db)
    assert db.execute(
        text("SELECT COUNT(*) FROM gig_slots WHERE gig_id = 700")
    ).scalar() == 1
    assert db.execute(
        text("SELECT COUNT(*) FROM gigs WHERE id = 700")
    ).scalar() == 1


# ── the three refusals, each by its own cause ───────────────────────────

def test_a_night_somebody_answered_is_refused(db, venue):
    """The guard the owner chose to keep. The act would watch the date
    disappear with no explanation, which is a cancellation wearing the
    wrong name."""
    from fastapi import HTTPException
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, position)
        VALUES (700, 710, 'availability', 0)"""))
    db.commit()

    impact = unpublish_impact(700, user=venue, db=db)
    assert impact["can_unpublish"] is False
    assert "cancel it instead" in impact["reason"].lower()

    with pytest.raises(HTTPException) as e:
        unpublish_gig(700, user=venue, db=db)
    assert e.value.status_code == 409
    assert _is_draft(db) == 0, "the refusal must not half-apply"
    # And the row it was protecting is still there.
    assert db.execute(
        text("SELECT COUNT(*) FROM gig_waitlist WHERE gig_id = 700")
    ).scalar() == 1


def test_a_committed_slot_is_refused(db, venue):
    from fastapi import HTTPException
    db.execute(text("UPDATE gig_slots SET status = 'booked', artist_id = 710 "
                    "WHERE id = 750"))
    db.commit()
    assert unpublish_impact(700, user=venue, db=db)["can_unpublish"] is False
    with pytest.raises(HTTPException) as e:
        unpublish_gig(700, user=venue, db=db)
    assert e.value.status_code == 409
    assert _is_draft(db) == 0


def test_a_legacy_single_slot_booking_is_refused(db, venue):
    """The act on `gigs.artist_id`, which has no slot row to find."""
    from fastapi import HTTPException
    db.execute(text("UPDATE gigs SET artist_id = 710 WHERE id = 700"))
    db.commit()
    assert unpublish_impact(700, user=venue, db=db)["can_unpublish"] is False
    with pytest.raises(HTTPException) as e:
        unpublish_gig(700, user=venue, db=db)
    assert e.value.status_code == 409
    assert _is_draft(db) == 0


# ── the read and the write cannot disagree ──────────────────────────────

@pytest.mark.parametrize("stage", ["waitlist", "slot", "legacy"])
def test_the_impact_read_matches_what_the_door_does(db, venue, stage):
    """Both call `unpublish_block_reason`, and this is what that is for:
    a screen that says "you can" over a door that answers 409 is the
    dead button this change was reported as."""
    from fastapi import HTTPException
    if stage == "waitlist":
        db.execute(text("""
            INSERT INTO gig_waitlist (gig_id, artist_id, source, position)
            VALUES (700, 710, 'availability', 0)"""))
    elif stage == "slot":
        db.execute(text("UPDATE gig_slots SET status = 'booked', "
                        "artist_id = 710 WHERE id = 750"))
    else:
        db.execute(text("UPDATE gigs SET artist_id = 710 WHERE id = 700"))
    db.commit()

    said = unpublish_impact(700, user=venue, db=db)
    if said["can_unpublish"]:
        assert unpublish_gig(700, user=venue, db=db)["ok"] is True
    else:
        with pytest.raises(HTTPException) as e:
            unpublish_gig(700, user=venue, db=db)
        assert e.value.detail == said["reason"], (
            "the screen and the door must say the same sentence")


def test_a_draft_is_not_offered_the_control(db, venue):
    """It is already off the calendar; Publish This Gig is the way back,
    and offering un-publish there would be a control with no effect."""
    db.execute(text("UPDATE gigs SET is_draft = 1 WHERE id = 700"))
    db.commit()
    impact = unpublish_impact(700, user=venue, db=db)
    assert impact["already_draft"] is True
    assert impact["can_unpublish"] is False
    assert impact["reason"] is None, (
        "not a refusal -- there is simply nothing to do")


def test_another_venue_cannot_unpublish_it(db, venue):
    from fastapi import HTTPException
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (702, 'X', 'Other', 'x702@t.test', 'h')"""))
    db.commit()
    stranger = types.SimpleNamespace(id=702)
    with pytest.raises(HTTPException):
        unpublish_impact(700, user=stranger, db=db)
    with pytest.raises(HTTPException):
        unpublish_gig(700, user=stranger, db=db)
    assert _is_draft(db) == 0
