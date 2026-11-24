"""A hidden venue puts nothing in an artist's inbox.

2026-11-24, the owner:

    *"makeing sure if a venue is Hidden, that all the blasts don't go
    out regarding gigs etc...no artists should get notifications about
    anything until venue is active."*

The toggle's own copy already promises it: *"When OFF: nobody but your
own team can see you -- your page, your gigs and your calendar are all
private while you set them up, no email, blast or digest goes out about
you."*

THE ONE CARVE-OUT, and it is in that same copy: *"Any night an artist
is already booked on stays visible to that artist, because they are
planning to play it."* An act that is already playing keeps its gig
reminders, its contract and its payout mail -- going hidden must not
strand someone who has a date in their calendar. Everything else is a
solicitation, and a solicitation about a venue nobody can open is a
dead link by construction.

The sweeps were gated on 2026-11-23. This file covers the half that was
not: the VENUE-INITIATED senders in the line-up feature, which had no
hidden-venue gate at all (`grep -c is_live backend/services/venue_lineup.py`
was 0) -- so a hidden venue could ask, nudge and offer, and the artist
would click through to a 404.
"""
import types

import pytest
from sqlalchemy import text

from backend.services import venue_lineup as vl


def _req():
    """A real `starlette.requests.Request`: slowapi type-checks it."""
    from starlette.requests import Request
    return Request({"type": "http", "method": "POST",
                    "path": "/api/venues/1/batch-blast", "headers": [],
                    "client": ("127.0.0.1", 0), "query_string": b""})


@pytest.fixture
def hidden_venue(db):
    """A hidden hand-booking venue, one approved preferred artist, one
    published non-draft gig with an open slot the artist fits.

    Published on purpose: `is_live` and `is_draft` are independent, and
    the interesting case is the one where every OTHER gate is open.
    """
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (500, 'Hid', 'Owner',  'hidowner@t.test', 'h'),
               (501, 'An',  'Artist', 'anartist@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, is_live,
                            booking_mode, timezone, latitude, longitude)
        VALUES (500, 500, 'Still Building', 'Shawnee', 'OK', 0,
                'venue_books', 'America/Chicago', 35.33, -96.93)"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles)
        VALUES (510, 501, 'An Act', 'Shawnee', 'OK', 'Live Band',
                'Full Band', 'Rock')"""))
    from tests.conftest import create_real_table
    create_real_table(db, "preferred_artists")
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status)
        VALUES (500, 510, 'approved')"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft, title)
        VALUES (500, 500, '2099-10-10', '20:00', '23:00', 400, 'open',
                'Live Band', 1, 0, 'A Night')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, band_formats, styles)
        VALUES (560, 500, 1, '20:00', '23:00', 400, 'open', 'Live Band',
                'Full Band', 'Rock')"""))
    db.commit()
    return {"venue": 500, "owner": 500, "gig": 500, "artist": 510,
            "slot": 560}


@pytest.fixture
def no_mail(monkeypatch):
    """Every transport the line-up feature can reach, captured.

    Stubbed at the SENDERS rather than at SMTP, because `venue_lineup`
    reaches mail three different ways and a single SMTP patch would miss
    whichever one changed.
    """
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(
        gh, "_send_hold_offer_email",
        lambda db, gig_id, artist_id, token, is_reminder:
        sent.append({"kind": "hold_offer", "artist_id": artist_id}),
        raising=False)
    try:
        import backend.services.email_dispatch as ed
        for _name in dir(ed):
            if _name.startswith("send_"):
                monkeypatch.setattr(
                    ed, _name,
                    (lambda n: (lambda *a, **k: sent.append({"kind": n})))(_name),
                    raising=False)
    except Exception:
        pass
    return sent


# ── the venue-initiated senders ─────────────────────────────────────────

def test_a_hidden_venue_cannot_ask_its_artists_about_a_date(db, hidden_venue,
                                                            no_mail):
    """The ask emails a link to the gig. At a hidden venue that link
    404s -- `block_if_draft`'s sibling `block_gig_if_venue_hidden` gates
    every artist-facing gig read -- so the email is a dead end by
    construction, which is the shape `ask_dates` already refuses a draft
    for.
    """
    with pytest.raises(vl.LineupError) as e:
        vl.ask_dates(db, hidden_venue["venue"], [hidden_venue["gig"]],
                     artist_ids=[hidden_venue["artist"]])
    assert e.value.status in (403, 409), e.value
    assert no_mail == [], no_mail


def test_a_hidden_venue_cannot_nudge(db, hidden_venue, no_mail):
    """`nudge_for_availability`, and the name matters: the first draft of
    this test called `vl.nudge`, which does not exist, and an
    AttributeError inside `pytest.raises(LineupError)` is a FAILURE, not
    a pass -- but had the test been written the other way round
    (asserting no mail only) it would have passed against a function
    that was never called.
    """
    with pytest.raises(vl.LineupError) as e:
        vl.nudge_for_availability(db, hidden_venue["venue"],
                                  hidden_venue["gig"],
                                  hidden_venue["artist"])
    assert "not live" in e.value.message.lower(), e.value.message
    assert no_mail == [], no_mail


def test_a_hidden_venue_cannot_offer_a_slot(db, hidden_venue, no_mail):
    """The other door through `_reachable`. One guard, two senders --
    which is why the check went there rather than into each."""
    with pytest.raises(vl.LineupError) as e:
        vl.invite_to_slot(db, hidden_venue["venue"], hidden_venue["gig"],
                          hidden_venue["artist"], hidden_venue["slot"])
    assert "not live" in e.value.message.lower(), e.value.message
    assert no_mail == [], no_mail


def test_a_hidden_venue_cannot_send_an_offer(db, hidden_venue, no_mail):
    """Finalize is *"the one moment anything goes out"*, so it is the one
    that matters most. The pick itself stays allowed -- picking is
    silent, and a venue building its calendar should be able to choose
    who it wants before it goes live.
    """
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position,
                                  picked_at, picked_slot_id)
        VALUES (570, 500, 510, 'availability', 0, CURRENT_TIMESTAMP, 560)"""))
    db.commit()
    rep = vl.finalize(db, hidden_venue["venue"])
    assert rep["sent_count"] == 0, rep
    assert no_mail == [], no_mail
    # And it SAYS why, rather than reporting a silent nothing -- the
    # skipped list is the half this feature cannot do without.
    assert rep["skipped_count"] == 1, rep
    assert "live" in (rep["skipped"][0]["reason"] or "").lower(), rep["skipped"]


def test_the_pick_itself_is_still_allowed(db, hidden_venue):
    """The control. Picking sends nothing, and a venue setting itself up
    is exactly who needs to plan a line-up -- refusing it here would
    make the natural order of work impossible, the same reasoning that
    lets a DRAFT be picked for.
    """
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position)
        VALUES (571, 500, 510, 'availability', 0)"""))
    db.commit()
    out = vl.pick(db, hidden_venue["venue"], hidden_venue["gig"],
                  hidden_venue["artist"], slot_id=hidden_venue["slot"])
    assert out["ok"] is True and out["sent"] is False, out


def test_going_live_lets_the_ask_through(db, hidden_venue, no_mail):
    """The positive control for every refusal above: the gate must be the
    live flag and nothing else, or these tests would pass against a
    venue that could never ask anybody.
    """
    db.execute(text("UPDATE venues SET is_live = 1 WHERE id = :v"),
               {"v": hidden_venue["venue"]})
    db.commit()
    rep = vl.ask_dates(db, hidden_venue["venue"], [hidden_venue["gig"]],
                       artist_ids=[hidden_venue["artist"]])
    assert rep["asked_count"] == 1, rep


# ── the sweeps, which were gated on 11-23 ───────────────────────────────

def test_the_open_gig_sweep_skips_a_hidden_venue(db, hidden_venue):
    """Asserted on the QUERY, because the sweep runs on a raw cursor and
    its own job is to pick venues -- a venue it never selects is a venue
    it cannot mail.
    """
    import inspect
    import backend.scheduler as sch
    src = inspect.getsource(sch.process_open_gig_notifications)
    assert "is_live" in src, (
        "the open-gig sweep no longer filters on the live flag")
    src2 = inspect.getsource(sch.process_radius_blast)
    assert "is_live" in src2, (
        "the radius blast no longer filters on the live flag")


def test_the_daily_digest_skips_a_hidden_venue():
    import backend.services.open_gig_digest as d
    src = (open(d.__file__, encoding="utf-8").read())
    assert src.count("COALESCE(v.is_live, 1) = 1") >= 2, (
        "the digest no longer filters on the live flag")


# ── the blasts in routes/gigs.py ────────────────────────────────────────

def test_arming_a_blast_is_refused_at_a_hidden_venue(db, hidden_venue):
    """`new_gig_blast` sends no mail -- it sets the token `/batch-blast`
    reads -- but it is the FIRST gesture, and refusing there tells the
    venue before it thinks a blast is armed.

    Behavioral, for the reason the waitlist test above gives: the source
    assertion in `test_the_three_blasts_all_carry_the_live_gate` passed
    with this refusal's body deleted, because the import above it
    remained.
    """
    import types
    from fastapi import HTTPException
    from backend.routes.gigs import new_gig_blast
    with pytest.raises(HTTPException) as e:
        new_gig_blast(request=_req(), gig_id=hidden_venue["gig"], data={},
                      user=types.SimpleNamespace(id=hidden_venue["owner"]),
                      db=db)
    assert e.value.status_code == 409, e.value.detail
    assert "not live" in str(e.value.detail).lower(), e.value.detail


def test_arming_a_blast_works_once_the_venue_is_live(db, hidden_venue):
    import types
    db.execute(text("UPDATE venues SET is_live = 1 WHERE id = :v"),
               {"v": hidden_venue["venue"]})
    db.commit()
    from backend.routes.gigs import new_gig_blast
    out = new_gig_blast(request=_req(), gig_id=hidden_venue["gig"], data={},
                        user=types.SimpleNamespace(id=hidden_venue["owner"]),
                        db=db)
    assert out, out


def test_the_three_blasts_all_carry_the_live_gate():
    """A registry, because the defect here is an OMISSION.

    All three mail artists and all three had zero mentions of the live
    flag on 2026-11-24. Asserted by source, because two of them fan out
    through SMTP in a background task and the third is 300 lines long --
    what matters is that each consults the rule at all.
    """
    import inspect
    import backend.routes.gigs as G
    for name in ("fire_cancelled_gig_blast", "new_gig_blast", "batch_blast"):
        fn = getattr(G, name)
        src = inspect.getsource(getattr(fn, "__wrapped__", fn))
        assert "venue_is_live" in src, (
            "%s emails artists and does not consult the live flag" % name)


def test_the_cancellation_blast_checks_live_before_booking_mode():
    """Order matters for the same reason the booking-mode gate gives for
    its own position: the checks below it read tables whose emptiness is
    meaningful, so the cheapest categorical refusal goes first.
    """
    import inspect
    import backend.routes.gigs as G
    src = inspect.getsource(G.fire_cancelled_gig_blast)
    assert src.index("venue_is_live") < src.index("venue_books("), (
        "the live gate must come before the booking-mode gate")


def test_the_batch_blast_refuses_out_loud(db, hidden_venue):
    """A button the venue just pressed must not answer "sent 0".

    The sweeps drop silently because nobody is watching them; this one
    is a gesture, and silence teaches the venue the blast is broken.
    """
    import types
    from fastapi import HTTPException
    from backend.routes.gigs import batch_blast
    with pytest.raises(HTTPException) as e:
        batch_blast(request=_req(), venue_id=hidden_venue["venue"],
                    data={"gigs": [{"id": hidden_venue["gig"],
                                    "blast_preferred": True}]},
                    background_tasks=None,
                    user=types.SimpleNamespace(id=hidden_venue["owner"]),
                    db=db)
    assert e.value.status_code == 409, e.value.detail
    assert "not live" in str(e.value.detail).lower(), e.value.detail


# ── the hold rotation and the waitlist ──────────────────────────────────

def test_the_hold_rotation_sends_nothing_at_a_hidden_venue(db, hidden_venue,
                                                           no_mail):
    """Rows CAN exist here -- an artist joins a waitlist while the venue
    is live, the venue then switches itself off. The rows stay (they are
    the act's own standing interest) and nothing goes out.
    """
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position)
        VALUES (580, 500, 510, 'hold', 0)"""))
    db.commit()
    import backend.services.gig_hold as gh
    out = gh.send_next_hold_offer(db, hidden_venue["gig"])
    assert out == [], out
    assert no_mail == [], no_mail
    # The row is untouched, so the rotation resumes when they go live.
    row = db.execute(text("""SELECT offer_sent FROM gig_waitlist
                              WHERE id = 580""")).first()
    assert not row[0], "the row was consumed while the venue was hidden"


def _wl_row(db, wid):
    return db.execute(text("""SELECT offer_sent, offer_token
                               FROM gig_waitlist WHERE id = :i"""),
                      {"i": wid}).mappings().first()


def test_the_waitlist_notifier_sends_nothing_at_a_hidden_venue(db,
                                                               hidden_venue,
                                                               no_mail):
    """BEHAVIORAL, and the first version was not.

    It asserted `"venue_is_live" in inspect.getsource(...)`, which still
    passed when the gate's body was deleted and only its import was
    left -- a mutation run proved it. A test that greps the source for a
    name proves the name is there, not that the rule runs (CLAUDE.md: a
    green suite can mean untested).

    The discriminator is the RESET. `notify_waitlist`'s first act past
    the gate is to clear `offer_sent` / `offer_token` so a new
    cancellation can re-offer, so a pre-set token that survives the call
    is proof the function returned before doing anything at all. Chosen
    over "was an email sent", because a live venue may legitimately send
    nothing here for half a dozen unrelated reasons -- which is exactly
    what made the first positive control fail.
    """
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position,
                                  offer_sent, offer_token)
        VALUES (590, 500, 510, 'hold', 0, 1, 'pre-existing')"""))
    db.commit()
    import backend.routes.waitlist as W
    W.notify_waitlist(db, hidden_venue["gig"])
    assert no_mail == [], no_mail
    row = _wl_row(db, 590)
    assert row["offer_token"] == 'pre-existing', (
        "the notifier ran past its gate at a hidden venue")
    assert row["offer_sent"] == 1, row["offer_sent"]


def test_the_waitlist_notifier_runs_once_the_venue_is_live(db, hidden_venue,
                                                           no_mail):
    """The positive control, without which the test above would pass
    against a notifier broken for every venue.

    Asserted on the same reset, inverted: at a live venue the
    pre-existing token must be gone.
    """
    db.execute(text("UPDATE venues SET is_live = 1 WHERE id = :v"),
               {"v": hidden_venue["venue"]})
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position,
                                  offer_sent, offer_token)
        VALUES (591, 500, 510, 'hold', 0, 1, 'pre-existing')"""))
    db.commit()
    import backend.routes.waitlist as W
    W.notify_waitlist(db, hidden_venue["gig"])
    row = _wl_row(db, 591)
    assert row["offer_token"] != 'pre-existing', (
        "a live venue's notifier never reached its own reset -- the gate "
        "is refusing everybody")


def test_going_live_lets_the_hold_rotation_run(db, hidden_venue, no_mail):
    """The positive control: the gate is the live flag and nothing else.

    Without this, every assertion above would pass against a rotation
    that was broken for all venues.
    """
    db.execute(text("UPDATE venues SET is_live = 1 WHERE id = :v"),
               {"v": hidden_venue["venue"]})
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position)
        VALUES (581, 500, 510, 'hold', 0)"""))
    db.commit()
    import backend.services.gig_hold as gh
    out = gh.send_next_hold_offer(db, hidden_venue["gig"])
    assert out, "a live venue's rotation fired nothing -- the gate is wrong"


# ── the carve-out: an act already booked keeps its mail ─────────────────

def test_a_booked_act_still_gets_its_gig_reminder(db, hidden_venue):
    """*"Any night an artist is already booked on stays visible to that
    artist, because they are planning to play it."*

    The reminder sweep reads `gig_slots.artist_id`, so it reaches acts
    who are already playing and nobody else. Going hidden must not
    strand someone with a date in their calendar -- that would be the
    venue's visibility setting silently cancelling a commitment.
    """
    import inspect
    import backend.scheduler as sch
    src = inspect.getsource(sch.process_gig_confirmation)
    # It is scoped to booked slots, which IS the carve-out.
    assert "gs.artist_id" in src, src[:200]
    # And it must not have been gated on the live flag, or a hidden
    # venue's booked act would stop being reminded about a night it is
    # still expected to play.
    assert "is_live" not in src, (
        "the booked-act reminder is now gated on the live flag, which "
        "strands an act that is still playing the date")
