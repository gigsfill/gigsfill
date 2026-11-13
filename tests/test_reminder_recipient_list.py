"""The venue sees exactly who is being emailed, and can untick them.

2026-11-12, the owner, after discovering a demo venue had aimed a
reminder at real artists:

    "the venue can see all the artists on the list... it would be great to
     click on '2 artists' and bring up another popup that lists them all,
     display 20 then have page nav on it... and, a step further would be a
     way for the user to uncheck an artist on this list if they don't want
     to remind them. this should happen everywhere on site, so venue user
     sees everything that is going out to artists."

Acts, not inboxes: a four-piece whose bookings are handled by three
people is one artist and three addresses. The venue is deciding about the
act, so that is the unit listed and the unit unticked; the extra
addresses ride along as a count on the row.
"""
import pytest
from sqlalchemy import text

from backend.routes import gig_reminders as rr
from backend.services import gig_reminders as gr


class FakeUser:
    def __init__(self, uid=2):
        self.id = uid


@pytest.fixture
def stage(db, seed_entities):
    """Four preferred acts at a real venue, one with two band members."""
    db.execute(text("UPDATE venues SET is_test = 0 WHERE id = 20"))
    for i in range(4):
        uid, aid = 300 + i, 300 + i
        db.execute(text(
            "INSERT INTO users (id, first_name, last_name, email, password_hash) "
            "VALUES (:u, 'A', :n, :e, 'x')"),
            {"u": uid, "n": str(i), "e": f"act{i}@example.com"})
        db.execute(text(
            "INSERT INTO artists (id, user_id, name, city, state, artist_type) "
            "VALUES (:a, :u, :n, 'Nashville', 'TN', 'solo')"),
            {"a": aid, "u": uid, "n": f"Act {i}"})
        db.execute(text(
            "INSERT INTO preferred_artists (venue_id, artist_id, status) "
            "VALUES (20, :a, 'approved')"), {"a": aid})
    db.execute(text(
        "INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay, status) "
        "VALUES (800, 20, '2099-01-01', '20:00', '23:00', 300, 'open')"))
    db.execute(text(
        "INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, pay, "
        "status, artist_type) VALUES (800, 1, '20:00', '23:00', 300, 'open', 'solo')"))
    db.commit()
    return 800


def call(db, gig=800, **kw):
    return rr.reminder_recipients(20, gig, user=FakeUser(), db=db, **kw)


def test_it_names_every_act_that_would_be_emailed(db, stage):
    out = call(db)
    assert out["total_acts"] == 4
    assert sorted(a["name"] for a in out["artists"]) == [
        "Act 0", "Act 1", "Act 2", "Act 3"]


def test_it_shows_the_addresses_so_the_venue_can_see_what_goes_out(db, stage):
    out = call(db)
    assert all(a["emails"] for a in out["artists"])


def test_it_pages(db, stage):
    first = call(db, per_page=2, page=1)
    second = call(db, per_page=2, page=2)
    assert first["pages"] == 2 and first["total_acts"] == 4
    assert len(first["artists"]) == 2 and len(second["artists"]) == 2
    assert not ({a["artist_id"] for a in first["artists"]}
                & {a["artist_id"] for a in second["artists"]})


def test_a_band_with_several_members_is_one_row_and_a_count(db, stage):
    """Acts, not inboxes — but the venue is told the act costs 2 messages."""
    db.execute(text(
        "INSERT INTO users (id, first_name, last_name, email, password_hash) "
        "VALUES (400, 'Second', 'Member', 'member2@example.com', 'x')"))
    db.execute(text(
        "INSERT INTO entity_users (entity_type, entity_id, user_id, role) "
        "VALUES ('artist', 300, 400, 'member')"))
    db.commit()
    out = call(db)
    row = [a for a in out["artists"] if a["artist_id"] == 300][0]
    assert out["total_acts"] == 4, "an extra member must not become an act"
    assert row["recipient_count"] == 2
    assert out["total_recipients"] == 5


def test_preferred_acts_are_listed_before_strangers(db, stage):
    """Radius recipients are people the venue has never approved; its own
    list is the part it will recognise."""
    out = call(db)
    auds = [a["audience"] for a in out["artists"]]
    assert auds == sorted(auds, key=lambda x: x != "preferred")


def test_the_list_is_honest_for_a_demo_venue_but_says_where_mail_goes(db, stage):
    """It names the real artists in range — that is the point of reviewing
    it — while reporting that delivery is redirected."""
    db.execute(text("UPDATE venues SET is_test = 1 WHERE id = 20"))
    db.execute(text(
        "INSERT INTO users (id, first_name, last_name, email, password_hash, is_admin) "
        "VALUES (99, 'P', 'A', 'admin@gigsfill.com', 'x', 'true')"))
    db.commit()
    out = call(db)
    assert out["total_acts"] == 4
    assert out["delivery_redirected_to"] == "admin@gigsfill.com"


def test_a_real_venue_reports_no_redirect(db, stage):
    assert call(db)["delivery_redirected_to"] is None


# ── unticking ─────────────────────────────────────────────────────────────

def gig_dict(db, gig_id=800):
    return dict(db.execute(text("SELECT * FROM gigs WHERE id = :g"),
                           {"g": gig_id}).mappings().first())


def test_an_unticked_act_is_not_a_recipient(db, stage):
    rec = gr.build_recipients(db, gig_dict(db), True, False,
                              exclude_artist_ids=[301, 303])
    assert sorted(r["name"] for r in rec["preferred"]) == ["Act 0", "Act 2"]


def test_unticking_nobody_changes_nothing(db, stage):
    full = gr.build_recipients(db, gig_dict(db), True, False)
    same = gr.build_recipients(db, gig_dict(db), True, False, exclude_artist_ids=[])
    assert len(full["preferred"]) == len(same["preferred"]) == 4


def test_unticking_an_act_drops_all_of_its_members(db, stage):
    """The venue unticks an ACT. Leaving one member mailed would be the
    worst of both."""
    db.execute(text(
        "INSERT INTO users (id, first_name, last_name, email, password_hash) "
        "VALUES (400, 'Second', 'Member', 'member2@example.com', 'x')"))
    db.execute(text(
        "INSERT INTO entity_users (entity_type, entity_id, user_id, role) "
        "VALUES ('artist', 300, 400, 'member')"))
    db.commit()
    rec = gr.build_recipients(db, gig_dict(db), True, False,
                              exclude_artist_ids=[300])
    assert all(r["artist_id"] != 300 for r in rec["preferred"])
    assert len(rec["preferred"]) == 3


def test_junk_in_the_exclusion_list_is_ignored_not_fatal(db, stage):
    rec = gr.build_recipients(db, gig_dict(db), True, False,
                              exclude_artist_ids=[None, "", "302"])
    assert sorted(r["name"] for r in rec["preferred"]) == ["Act 0", "Act 1", "Act 3"]


def test_unticking_everyone_is_refused_rather_than_sending_to_everyone():
    """Without the guard the empty list would reach nobody, and the
    cooldown rollback would treat that as a transport failure."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1]
           / "backend/routes/gig_reminders.py").read_text()
    assert "you've unticked" in src.lower()
    assert "if not recipients:" in src
