"""A demo venue must not solicit real artists.

2026-11-12. The owner pressed "Remind Artists Now" on gig 629 at
**Venue Demo** (`is_test=1`) and it resolved six recipients — drawn from
a platform where every venue was a demo and **18 of 26 artists were real
people**. Nothing arrived only because a separate bug had the mail
transport switched off; fixing that bug would have turned a silent no-op
into a live blast to real musicians about a gig that does not exist.

The owner, on realising it: *"if I'm emailing artists within the area
that a gig is open, that looks bad... just realized this is a serious
problem and doesn't look good."*

The rule already existed. The scheduler's automatic blasts have carried
it since they were written —

    JOIN venues v ON v.id = g.venue_id AND COALESCE(v.is_test, 0) = 0
    -- A test venue never solicits real artists.

— and so does `open_gig_digest`. The MANUAL button resolved its own
recipients and never learned it.

A demo venue still reaches demo artists, so the feature can be shown and
filmed. It simply cannot reach anyone real.
"""
import pytest
from sqlalchemy import text

from backend.services import gig_reminders as gr


@pytest.fixture
def stage(db, seed_entities):
    """One demo venue, one real artist and one demo artist, both preferred."""
    db.execute(text("UPDATE venues SET is_test = 1 WHERE id = 20"))
    db.execute(text("UPDATE artists SET is_test = 0 WHERE id = 10"))   # real
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (90, 'Demo', 'Act', 'demo-act@example.com', 'x')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, is_test)
        VALUES (90, 90, 'Demo Act', 'Nashville', 'TN', 1)"""))
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status)
        VALUES (20, 10, 'approved'), (20, 90, 'approved')"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay, status)
        VALUES (700, 20, '2099-01-01', '20:00', '23:00', 300, 'open')"""))
    db.execute(text("""
        INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, pay,
                               status, artist_type)
        VALUES (700, 1, '20:00', '23:00', 300, 'open', 'solo')"""))
    db.commit()
    # `_artist_matches_slot` needs a type on both sides or nobody is a
    # candidate — which is right, and makes an empty result ambiguous, so
    # the control test below proves the query finds people at all.
    return {"id": 700, "venue_id": 20, "date": "2099-01-01",
            "artist_type": "solo", "band_formats": None, "styles": None}


def names(out):
    return sorted(r["name"] for r in out["preferred"] + out["radius"])


def test_a_demo_venue_reaches_only_demo_artists(db, stage):
    out = gr.build_recipients(db, stage, want_preferred=True, want_radius=False)
    assert names(out) == ["Demo Act"], (
        "a demo venue resolved a real artist as a recipient")


def test_a_real_venue_still_reaches_its_real_artists(db, stage):
    """The guard must not be a blanket mute — the whole feature runs
    through this query."""
    db.execute(text("UPDATE venues SET is_test = 0 WHERE id = 20"))
    db.commit()
    out = gr.build_recipients(db, stage, want_preferred=True, want_radius=False)
    assert "Alice Band" in names(out)


def test_the_radius_search_carries_the_same_guard(db, stage):
    """Preferred and radius are two separate queries. The one that reaches
    strangers is the one that matters most here."""
    db.execute(text("DELETE FROM preferred_artists WHERE venue_id = 20"))
    db.execute(text("UPDATE artists SET latitude = 36.16, longitude = -86.78 "
                    "WHERE id IN (10, 90)"))
    db.commit()
    gig = dict(stage, v_lat=36.16, v_lon=-86.78, blast_radius=20)
    out = gr.build_recipients(db, gig, want_preferred=False, want_radius=True)
    assert names(out) == ["Demo Act"], (
        "the radius blast reached a real artist from a demo venue")


def test_the_guard_is_in_the_fragment_both_queries_share():
    """Preferred and radius must not be able to drift apart on this."""
    assert ":venue_is_test" in gr._SHARED_EXCLUSIONS


def test_the_scheduler_blasts_still_carry_their_own_guard():
    """The rule this restores. If the automatic blasts ever lose it, the
    manual one being fixed will not save anybody."""
    from pathlib import Path
    sched = (Path(__file__).resolve().parents[1] / "backend/scheduler.py").read_text()
    assert sched.count("COALESCE(v.is_test, 0) = 0") >= 2
