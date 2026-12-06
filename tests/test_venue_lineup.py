"""Phase 3 of venue-controlled booking: pick, then finalize.

2026-11-20. The owner's hardest requirement for this whole feature is a
negative one: *"they shouldn't receive any confirmation until Aztec says
this schedule is final."* So the tests that matter most here are the ones
asserting that **nothing went out** -- `test_picking_sends_nothing` and
`test_an_unpicked_act_is_never_offered_anything`. A Phase 3 that books
the right bands and also emails the wrong ones is worse than no Phase 3,
because the venue's own relationships are what it costs.

The second theme is that a pick is a decision made days before it is
sent, so everything true at pick time is re-checked at Finalize: the slot
can have been filled another way, the gig cancelled or un-published, the
act's profile removed.
"""
import types

import pytest
from sqlalchemy import text

from backend.services import booking_mode as bm
from backend.services import venue_lineup as vl


# ── fixture: a hand-booking venue with a two-band night ──────────────────

@pytest.fixture
def aztec(db):
    """A `venue_books` venue, two published gigs, and acts who said yes.

    Shaped like the real one: gig 900 is a two-slot night (the headliner
    + opener case the owner asked for), gig 901 a single slot. Three acts
    marked themselves available.
    """
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash) VALUES
            (300, 'Az', 'Owner', 'az@t.test', 'h'),
            (301, 'Head', 'Liner', 'head@t.test', 'h'),
            (302, 'Op', 'Ener',   'open@t.test', 'h'),
            (303, 'Dee', 'Jay',   'dj@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state,
                            booking_mode, timezone)
        VALUES (900, 300, 'The Aztec Shawnee Theater', 'Shawnee', 'OK',
                'venue_books', 'America/Chicago')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles) VALUES
            (310, 301, 'Headline Act', 'Shawnee', 'OK', 'Live Band',
             'Full Band', 'Rock'),
            (311, 302, 'Opening Act',  'Shawnee', 'OK', 'Live Band',
             'Duo,Trio', 'Rock'),
            (312, 303, 'DJ Nobody',    'Shawnee', 'OK', 'DJ', NULL, NULL)"""))
    # Two published, future gigs.
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft,
                          title) VALUES
            (900, 900, '2099-06-01', '20:00', '23:00', 400, 'open',
             'Live Band', 1, 0, 'Saturday Night'),
            (901, 900, '2099-06-08', '20:00', '23:00', 400, 'open',
             'Live Band', 1, 0, 'Next Saturday')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, band_formats, styles)
        VALUES
            (950, 900, 1, '20:00', '21:00', 150, 'open', 'Live Band',
             'Duo,Trio', 'Rock'),
            (951, 900, 2, '21:30', '23:00', 400, 'open', 'Live Band',
             'Full Band', 'Rock'),
            (952, 901, 1, '20:00', '23:00', 400, 'open', 'Live Band',
             'Full Band', 'Rock')"""))
    # Everyone raised a hand on gig 900; the headliner on 901 too.
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position)
        VALUES
            (960, 900, 310, 'availability', 0),
            (961, 900, 311, 'availability', 0),
            (962, 900, 312, 'availability', 0),
            (963, 901, 310, 'availability', 0)"""))
    db.commit()
    return {"venue": 900, "gig": 900, "gig2": 901,
            "head": 310, "open": 311, "dj": 312,
            "slot_open": 950, "slot_head": 951, "slot2": 952}


def _rows(db, **where):
    sql = "SELECT * FROM gig_waitlist"
    if where:
        sql += " WHERE " + " AND ".join(f"{k} = :{k}" for k in where)
    return db.execute(text(sql), where).mappings().all()


# ── picking is silent ────────────────────────────────────────────────────

def test_picking_sends_nothing(db, aztec, monkeypatch):
    """The requirement the whole phase exists for.

    Asserted at the transport, not at the caller: any sender this module
    reaches would have to go through one of these, so a future change
    that starts emailing from `pick` fails here rather than in
    production.
    """
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda *a, **k: sent.append(k or a))
    monkeypatch.setattr(gh, "send_next_hold_offer",
                        lambda *a, **k: sent.append(("rotation", a)))

    out = vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
                  slot_id=aztec["slot_head"])
    db.commit()
    assert out["sent"] is False
    assert sent == [], f"picking sent something: {sent}"

    row = _rows(db, id=960)[0]
    assert row["picked_at"] is not None
    assert row["picked_slot_id"] == aztec["slot_head"]
    # And it is STILL an availability row, which is what keeps it
    # invisible to all ~50 hold filters.
    assert row["source"] == "availability"
    assert row["offer_sent"] in (0, None)
    assert row["offer_token"] is None
    assert row["finalized_at"] is None


def test_a_pick_is_reversible(db, aztec):
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    vl.unpick(db, aztec["venue"], aztec["gig"], aztec["head"])
    db.commit()
    row = _rows(db, id=960)[0]
    assert row["picked_at"] is None and row["picked_slot_id"] is None
    # The act is still available -- un-picking is not a rejection.
    assert row["source"] == "availability"


def test_un_picking_twice_is_not_an_error(db, aztec):
    """The venue clicked twice, or two of its users did. Returning ok
    with `already` beats a 409 for a state that is already correct."""
    out = vl.unpick(db, aztec["venue"], aztec["gig"], aztec["head"])
    assert out["ok"] is True and out["already"] is True


def test_the_slot_is_resolved_only_when_there_is_no_choice(db, aztec):
    """Gig 901 has one slot, so omitting `slot_id` is a convenience.
    Gig 900 has two the headliner could in principle be offered, so
    choosing for the venue would be the auto-booking it declined."""
    out = vl.pick(db, aztec["venue"], aztec["gig2"], aztec["head"])
    db.commit()
    assert out["slot_id"] == aztec["slot2"]


def test_an_ambiguous_pick_is_refused_with_the_candidates(db, aztec):
    """`Opening Act` plays Duo and Trio, which matches only slot 950, so
    make a second slot it also matches and check the refusal names both
    rather than guessing."""
    db.execute(text("""UPDATE gig_slots SET band_formats = 'Duo,Trio'
                       WHERE id = 951"""))
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.pick(db, aztec["venue"], aztec["gig"], aztec["open"])
    assert e.value.status == 409
    got = {s["slot_id"] for s in e.value.extra["slots"]}
    assert got == {aztec["slot_open"], 951}, got


def test_two_acts_cannot_hold_the_same_slot(db, aztec):
    """Both picks would finalize, and the second artist would be emailed
    an offer for a slot the first had taken -- an offer the platform
    cannot honor."""
    # Both acts have to match slot 951 for the clash to be reachable --
    # the headliner plays Full Band and the opener Duo/Trio.
    db.execute(text("""UPDATE gig_slots SET band_formats = 'Duo,Trio,Full Band'
                       WHERE id = 951"""))
    db.commit()
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"], slot_id=951)
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.pick(db, aztec["venue"], aztec["gig"], aztec["open"], slot_id=951)
    assert e.value.status == 409
    assert "already picked" in e.value.message.lower()


def test_the_two_band_night_works(db, aztec):
    """The shape the owner asked for: a headliner and an opener on one
    night, each on their own slot."""
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["open"],
            slot_id=aztec["slot_open"])
    db.commit()
    picks = vl.picks_for_venue(db, aztec["venue"])
    assert {(p["artist_id"], p["picked_slot_id"]) for p in picks} == {
        (aztec["head"], aztec["slot_head"]),
        (aztec["open"], aztec["slot_open"])}


def test_an_act_that_matches_no_slot_cannot_be_picked(db, aztec):
    """DJ Nobody raised a hand on a Live-Band-only night. The refusal
    says why, because 'no' with no reason reads as a bug to the venue."""
    with pytest.raises(vl.LineupError) as e:
        vl.pick(db, aztec["venue"], aztec["gig"], aztec["dj"])
    assert e.value.status == 409
    assert "does not match" in e.value.message


def test_an_act_cannot_be_picked_for_another_venues_gig(db, aztec):
    db.execute(text("""INSERT INTO venues (id, user_id, venue_name, city, state)
                       VALUES (902, 300, 'Elsewhere', 'Tulsa', 'OK')"""))
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.pick(db, 902, aztec["gig"], aztec["head"],
                slot_id=aztec["slot_head"])
    assert e.value.status == 403


def test_an_act_who_never_raised_a_hand_cannot_be_picked(db, aztec):
    """Picking is choosing from the acts who said they are free. A venue
    booking someone who did not is the ordinary booking flow, not this
    one."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (304, 'Un', 'Asked', 'un@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles)
        VALUES (313, 304, 'Not Available', 'Shawnee', 'OK', 'Live Band',
                'Full Band', 'Rock')"""))
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.pick(db, aztec["venue"], aztec["gig"], 313,
                slot_id=aztec["slot_head"])
    assert e.value.status == 404


def test_a_cancelled_gig_cannot_be_picked_for(db, aztec):
    db.execute(text("UPDATE gigs SET status = 'cancelled' WHERE id = 900"))
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
                slot_id=aztec["slot_head"])
    assert "cancelled" in e.value.message.lower()


def test_a_past_date_cannot_be_picked_for(db, aztec):
    db.execute(text("UPDATE gigs SET date = '2020-01-01' WHERE id = 900"))
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
                slot_id=aztec["slot_head"])
    assert "passed" in e.value.message.lower()


def test_a_draft_gig_can_be_picked_for(db, aztec):
    """Deliberate, and the opposite of `finalize`'s rule.

    The natural order of work is: draft the year, collect availability,
    choose who plays, publish, finalize. Refusing a pick on a draft would
    make that impossible. What a draft must not do is SEND, which is
    enforced in `finalize` where the sending is.
    """
    db.execute(text("UPDATE gigs SET is_draft = 1 WHERE id = 900"))
    db.commit()
    out = vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
                  slot_id=aztec["slot_head"])
    assert out["ok"] is True


# ── finalize ─────────────────────────────────────────────────────────────

@pytest.fixture
def no_mail(monkeypatch):
    """Capture the offer email instead of sending it."""
    calls = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, gig_id, artist_id, token, is_reminder:
                        calls.append({"gig_id": gig_id,
                                      "artist_id": artist_id,
                                      "token": token}))
    return calls


def test_finalize_sends_exactly_the_picked_acts(db, aztec, no_mail):
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["open"],
            slot_id=aztec["slot_open"])
    db.commit()

    rep = vl.finalize(db, aztec["venue"])
    assert rep["sent_count"] == 2, rep
    assert rep["skipped_count"] == 0 and rep["error_count"] == 0, rep
    assert {c["artist_id"] for c in no_mail} == {aztec["head"], aztec["open"]}


def test_a_two_band_night_sends_both_offers_at_once(db, aztec, no_mail):
    """Why `finalize` does not call `send_next_hold_offer`.

    That function runs one rotation per `artist_type` bucket and refuses
    a second offer while one is in flight -- correct for a queue the
    platform is working through, wrong here. Both acts are Live Band, so
    the bucket's in-flight check would have sent the headliner's offer
    and sat silently on the opener's.
    """
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["open"],
            slot_id=aztec["slot_open"])
    db.commit()
    vl.finalize(db, aztec["venue"])
    assert len(no_mail) == 2, (
        f"only {len(no_mail)} of 2 acts on a one-artist_type night were "
        f"offered — the bucket rotation swallowed the rest")
    # Two distinct tokens, or one act's response resolves the other's offer.
    assert len({c["token"] for c in no_mail}) == 2


def test_an_unpicked_act_is_never_offered_anything(db, aztec, no_mail):
    """The other half of the owner's requirement. DJ Nobody and the
    opener raised their hands and were not chosen; Finalize must leave
    them exactly as they were."""
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    vl.finalize(db, aztec["venue"])

    assert {c["artist_id"] for c in no_mail} == {aztec["head"]}
    for wid in (961, 962):
        row = _rows(db, id=wid)[0]
        assert row["source"] == "availability", "an unpicked row was flipped"
        assert row["offer_sent"] in (0, None)
        assert row["offer_token"] is None
        assert row["notified"] in (0, None)


def test_the_flip_makes_it_an_ordinary_hold_row(db, aztec, no_mail):
    """What buys Phase 3 the whole hold machinery: expiry, the 12h
    nudge, accept, decline, and the venue's notifications all key off
    `source = 'hold'`."""
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    vl.finalize(db, aztec["venue"])
    row = _rows(db, id=960)[0]
    assert row["source"] == "hold"
    assert row["finalized_at"] is not None
    assert row["offer_sent"] == 1
    assert row["offer_token"] and row["offer_expires_at"]
    assert row["offer_declined"] in (0, None)
    # The pick is kept, not consumed: it records which slot the venue
    # meant, which is what Phase 4 will enforce at acceptance.
    assert row["picked_slot_id"] == aztec["slot_head"]


def test_finalize_stops_the_platform_broadcasting_the_night(db, aztec, no_mail):
    """`hold_status='active'` is excluded by six queries, among them the
    open-gig blast, its second pass and the daily digest. Without it,
    Finalize would offer the chosen act the date and keep inviting
    everyone else to book it."""
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    vl.finalize(db, aztec["venue"])
    assert db.execute(text("SELECT hold_status FROM gigs WHERE id = 900")
                      ).scalar() == "active"
    # The untouched gig keeps being advertised.
    assert db.execute(text("SELECT hold_status FROM gigs WHERE id = 901")
                      ).scalar() in (None, "")


def test_finalize_can_be_limited_to_some_gigs(db, aztec, no_mail):
    """A venue finalizing one night at a time, which is how a calendar
    actually gets built."""
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    vl.pick(db, aztec["venue"], aztec["gig2"], aztec["head"],
            slot_id=aztec["slot2"])
    db.commit()
    rep = vl.finalize(db, aztec["venue"], gig_ids=[aztec["gig2"]])
    assert rep["sent_count"] == 1
    assert _rows(db, id=963)[0]["source"] == "hold"
    assert _rows(db, id=960)[0]["source"] == "availability"


# ── how long an offer stays open ─────────────────────────────────────────
#
# 2026-11-23, the owner, on keeping the accept step: *"but can we make
# the timeframe user adjustable? 24 hours is too fast. the user might be
# ok with 2 weeks! if we have it on this offer popup, default to 7 days,
# but make it editable, so user can change if they want."*
#
# The clamp is not in the request and is the part most worth testing: a
# 14-day window on a night five days out would leave the venue holding a
# slot for an answer that can arrive after the show.


def _expiry_hours(db, gig_id, artist_id):
    """Hours from now until that offer expires, as the row stores it.

    `offer_expires_at` is written from `_dt.utcnow()`, so it is read back
    against the same clock -- the one comparison that is safe here
    (CLAUDE.md, three clocks).
    """
    from datetime import datetime as _dt
    raw = db.execute(text("""SELECT offer_expires_at FROM gig_waitlist
                              WHERE gig_id = :g AND artist_id = :a"""),
                     {"g": gig_id, "a": artist_id}).scalar()
    assert raw, "no expiry was written"
    exp = _dt.strptime(str(raw)[:19], "%Y-%m-%d %H:%M:%S")
    return (exp - _dt.utcnow()).total_seconds() / 3600.0


def _move_gig(db, gig_id, venue_id, days_out):
    """Put a gig `days_out` days from the VENUE's today."""
    from datetime import timedelta
    d = vl.venue_today(db, venue_id) + timedelta(days=days_out)
    db.execute(text("UPDATE gigs SET date = :d WHERE id = :g"),
               {"d": d.isoformat(), "g": gig_id})
    db.execute(text("""UPDATE gig_slots SET status = 'open'
                        WHERE gig_id = :g"""), {"g": gig_id})
    db.commit()
    return d


def test_without_a_window_the_gig_keeps_its_own(db, aztec, no_mail):
    """The back-compatible path, and the reason the 7-day default lives
    in the dialog rather than in `finalize`.

    `invite_to_slot` and the cancellation-waitlist rotation share
    `gigs.hold_offer_window_hours`; a new default here would have given
    every act in a rotation chain a week.
    """
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    rep = vl.finalize(db, aztec["venue"])
    assert rep["sent_count"] == 1, rep
    assert 23.0 < _expiry_hours(db, aztec["gig"], aztec["head"]) <= 24.0
    assert rep["sent"][0]["window_hours"] == 24, rep["sent"][0]


def test_an_offer_window_the_venue_chose_is_used(db, aztec, no_mail):
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    rep = vl.finalize(db, aztec["venue"], window_hours=168)
    assert rep["sent_count"] == 1, rep
    got = _expiry_hours(db, aztec["gig"], aztec["head"])
    assert 167.0 < got <= 168.0, got
    assert rep["sent"][0]["window_hours"] == 168, rep["sent"][0]
    assert rep["sent"][0]["window_capped_by_date"] is False, rep["sent"][0]
    # And it really is longer than the old fixed window, which is the
    # whole of the owner's complaint.
    assert got > 24.0


def test_an_offer_cannot_outlive_the_show(db, aztec, no_mail):
    """The clamp. A fortnight to answer about a gig three days away is an
    offer that can be accepted after the night has passed.
    """
    _move_gig(db, aztec["gig"], aztec["venue"], 3)
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    rep = vl.finalize(db, aztec["venue"], window_hours=336)   # 14 days
    assert rep["sent_count"] == 1, rep
    got = _expiry_hours(db, aztec["gig"], aztec["head"])
    assert 71.0 < got <= 72.0, got            # three days, not fourteen
    assert rep["sent"][0]["window_hours"] == 72, rep["sent"][0]
    # The venue is TOLD it was shortened, rather than quietly given
    # something other than what it picked.
    assert rep["sent"][0]["window_capped_by_date"] is True, rep["sent"][0]


def test_an_offer_on_the_day_still_has_a_floor(db, aztec, no_mail):
    """A gig today gives zero whole days, and a zero-length offer is one
    the act cannot answer at all.
    """
    _move_gig(db, aztec["gig"], aztec["venue"], 0)
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    rep = vl.finalize(db, aztec["venue"], window_hours=168)
    assert rep["sent_count"] == 1, rep
    got = _expiry_hours(db, aztec["gig"], aztec["head"])
    assert 1.0 < got <= 2.0, got
    assert rep["sent"][0]["window_hours"] == vl.MIN_OFFER_WINDOW_HOURS


def test_the_window_is_clamped_per_gig_not_per_batch(db, aztec, no_mail):
    """One Finalize across two nights: the near one is shortened and the
    far one is not. A batch-level clamp would punish every night for the
    soonest one.
    """
    _move_gig(db, aztec["gig"], aztec["venue"], 2)       # near
    _move_gig(db, aztec["gig2"], aztec["venue"], 60)     # far
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    vl.pick(db, aztec["venue"], aztec["gig2"], aztec["head"],
            slot_id=aztec["slot2"])
    db.commit()
    rep = vl.finalize(db, aztec["venue"], window_hours=336)
    assert rep["sent_count"] == 2, rep
    by_gig = {r["gig_id"]: r for r in rep["sent"]}
    assert by_gig[aztec["gig"]]["window_hours"] == 48
    assert by_gig[aztec["gig"]]["window_capped_by_date"] is True
    assert by_gig[aztec["gig2"]]["window_hours"] == 336
    assert by_gig[aztec["gig2"]]["window_capped_by_date"] is False


def test_the_clamp_has_its_own_upper_bound(db, aztec, no_mail):
    """`clamp_offer_window` caps on its own, not only via the route.

    A mutation run found this untested: the route refuses anything over
    `MAX_OFFER_WINDOW_HOURS` before the clamp ever sees it, so removing
    the clamp's `min(MAX, ...)` broke nothing visible -- while
    `finalize` is a service function with other callers, and one of
    them passing a silly number would have written a year-long offer.
    Asserted at BOTH layers for that reason.
    """
    # The unit, directly: a distant gig, so only the ceiling can bind.
    hours, capped = vl.clamp_offer_window(
        99999, '2099-06-01', vl.venue_today(db, aztec["venue"]), 24)
    assert hours == vl.MAX_OFFER_WINDOW_HOURS, hours

    # And through `finalize`, which is what any other caller reaches.
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    rep = vl.finalize(db, aztec["venue"], window_hours=99999)
    assert rep["sent_count"] == 1, rep
    assert rep["sent"][0]["window_hours"] == vl.MAX_OFFER_WINDOW_HOURS, \
        rep["sent"][0]
    got = _expiry_hours(db, aztec["gig"], aztec["head"])
    assert got <= vl.MAX_OFFER_WINDOW_HOURS, got


def test_the_clamp_has_its_own_floor(db, aztec, no_mail):
    """The other end of the same unit: nothing shorter than the floor,
    whatever a caller asks for.
    """
    today = vl.venue_today(db, aztec["venue"])
    for asked in (0, 1, -10):
        hours, _ = vl.clamp_offer_window(asked, '2099-06-01', today, 24)
        # 0 and a negative are falsy/invalid, so the gig's own window
        # stands; 1 is a real number below the floor and is raised to it.
        assert hours >= vl.MIN_OFFER_WINDOW_HOURS, (asked, hours)


def test_the_choices_the_dialog_offers_are_all_sendable(db, aztec, no_mail):
    """Every value in `OFFER_WINDOW_CHOICES_HOURS` must be one the route
    accepts, or the dialog offers a setting that 400s.
    """
    for h in vl.OFFER_WINDOW_CHOICES_HOURS:
        assert vl.MIN_OFFER_WINDOW_HOURS <= h <= vl.MAX_OFFER_WINDOW_HOURS, h
    assert vl.OFFER_WINDOW_DEFAULT_HOURS in vl.OFFER_WINDOW_CHOICES_HOURS
    # The owner's two numbers, both reachable.
    assert 168 in vl.OFFER_WINDOW_CHOICES_HOURS      # "default to 7 days"
    assert 336 in vl.OFFER_WINDOW_CHOICES_HOURS      # "might be ok with 2 weeks"


# ── the route: the tick list, and a window it will not accept ───────────

def _route_finalize(db, aztec, **body):
    """Call `post_finalize` directly. `Depends` only applies under
    FastAPI, so the route body is reachable with a stub user -- and this
    is the layer where `artist_ids` and `window_hours` are parsed, which
    is the thing under test.
    """
    from backend.routes import venue_lineup as vlr
    return vlr.post_finalize(aztec["venue"], body,
                             user=types.SimpleNamespace(id=300), db=db)


def test_an_emptied_tick_list_sends_nothing(db, aztec, no_mail):
    """The `or None` trap, which would have been the worst bug in this
    change: an empty list is falsy, so `(data or {}).get(...) or None`
    turns "nobody" into None, and None means EVERYBODY to `finalize`.
    The venue un-ticks all four acts, presses send, and all four are
    emailed.
    """
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["open"],
            slot_id=aztec["slot_open"])
    db.commit()
    rep = _route_finalize(db, aztec, artist_ids=[])
    assert rep["sent_count"] == 0, rep
    assert no_mail == [], no_mail
    # And the picks are untouched, so the venue can send them later.
    still = _rows(db, gig_id=aztec["gig"], source='availability')
    assert sum(1 for r in still if r["picked_at"]) == 2


def test_a_ticked_subset_is_the_only_one_offered(db, aztec, no_mail):
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["open"],
            slot_id=aztec["slot_open"])
    db.commit()
    rep = _route_finalize(db, aztec, artist_ids=[aztec["head"]])
    assert rep["sent_count"] == 1, rep
    assert [c["artist_id"] for c in no_mail] == [aztec["head"]]
    # The un-ticked act keeps its pick and is still sendable.
    other = db.execute(text("""SELECT source, finalized_at FROM gig_waitlist
                                WHERE gig_id = :g AND artist_id = :a"""),
                       {"g": aztec["gig"], "a": aztec["open"]}).mappings().first()
    assert other["source"] == 'availability' and not other["finalized_at"]


def test_the_route_passes_the_window_through(db, aztec, no_mail):
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    rep = _route_finalize(db, aztec, window_hours=336)
    assert rep["sent_count"] == 1, rep
    got = _expiry_hours(db, aztec["gig"], aztec["head"])
    assert 335.0 < got <= 336.0, got


@pytest.mark.parametrize("bad", [0, 1, 99999, -5])
def test_a_window_outside_the_bounds_is_refused(db, aztec, no_mail, bad):
    from fastapi import HTTPException
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    with pytest.raises(HTTPException) as e:
        _route_finalize(db, aztec, window_hours=bad)
    assert e.value.status_code == 400, e.value.detail
    assert no_mail == [], "a refused window must send nothing"


@pytest.mark.parametrize("bad", ["410", "900", 410, {"410": 1}, 1.5])
def test_an_id_list_that_is_not_a_list_is_refused(db, aztec, no_mail, bad):
    """The string-iteration trap, and it is the SILENT kind.

    `[int(x) for x in "410"]` is `[4, 1, 0]` -- three artist ids nobody
    has. `picks_for_venue` then filters them all out and the venue is
    told "0 offers sent" with no reason, which is indistinguishable from
    a send that found nothing to do. A bare int is not iterable and
    raised already; a bare STRING was accepted and quietly meant
    something else.
    """
    from fastapi import HTTPException
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    for field in ("artist_ids", "gig_ids"):
        with pytest.raises(HTTPException) as e:
            _route_finalize(db, aztec, **{field: bad})
        assert e.value.status_code == 400, (field, e.value.detail)
    assert no_mail == [], "a refused list must send nothing"


def test_a_real_list_of_one_still_works(db, aztec, no_mail):
    """The positive control for the guard above: rejecting a string must
    not have cost the ordinary single-element list, which is exactly what
    both surfaces send.
    """
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    rep = _route_finalize(db, aztec, gig_ids=[aztec["gig"]],
                          artist_ids=[aztec["head"]])
    assert rep["sent_count"] == 1, rep
    assert [c["artist_id"] for c in no_mail] == [aztec["head"]]


def test_a_tick_list_cannot_reach_another_venues_pick(db, aztec, no_mail):
    """Scoping, asserted rather than assumed.

    `picks_for_venue` filters `g.venue_id = :vid`, so naming another
    venue's gig or artist matches nothing instead of finalizing it. This
    is the check that would catch that clause being dropped during a
    refactor -- the shape CLAUDE.md warns about with the access gates.
    """
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (320, 'Other', 'Owner', 'other@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state,
                            booking_mode, timezone)
        VALUES (920, 320, 'Someone Else', 'Tulsa', 'OK',
                'venue_books', 'America/Chicago')"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft, title)
        VALUES (920, 920, '2099-07-01', '20:00', '23:00', 400, 'open',
                'Live Band', 1, 0, 'Their Night')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, band_formats, styles)
        VALUES (970, 920, 1, '20:00', '23:00', 400, 'open', 'Live Band',
                'Full Band', 'Rock')"""))
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position,
                                  picked_at, picked_slot_id)
        VALUES (980, 920, 310, 'availability', 0, CURRENT_TIMESTAMP, 970)"""))
    db.commit()

    # Our venue asks for THEIR gig by id, and for the act picked on it.
    rep = _route_finalize(db, aztec, gig_ids=[920], artist_ids=[310])
    assert rep["sent_count"] == 0, rep
    assert no_mail == [], "another venue's pick was finalized"
    # And their row is untouched.
    row = db.execute(text("""SELECT source, finalized_at FROM gig_waitlist
                              WHERE id = 980""")).mappings().first()
    assert row["source"] == 'availability' and not row["finalized_at"]


def test_a_window_that_is_not_a_number_is_refused(db, aztec, no_mail):
    from fastapi import HTTPException
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    with pytest.raises(HTTPException) as e:
        _route_finalize(db, aztec, window_hours="a fortnight")
    assert e.value.status_code == 400, e.value.detail
    assert no_mail == []


def test_no_window_through_the_route_is_still_the_gigs_own(db, aztec, no_mail):
    """A page that has not been reloaded sends no `window_hours`, and
    must keep behaving exactly as it did.
    """
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    rep = _route_finalize(db, aztec)
    assert rep["sent_count"] == 1, rep
    assert 23.0 < _expiry_hours(db, aztec["gig"], aztec["head"]) <= 24.0


def test_a_second_finalize_revives_an_exhausted_hold(db, aztec, monkeypatch):
    """The ordinary second move at a hand-booking venue, and it used to end
    in an offer nobody could accept.

    Venue finalizes -> the act declines -> `send_next_hold_offer` finds no
    other `source='hold'` candidate and marks the gig `'exhausted'` -> the
    venue picks its second choice and finalizes again. The `hold_status`
    UPDATE guarded on `COALESCE(hold_status,'') = ''`, so it matched
    nothing, the gig stayed `'exhausted'`, and the offer email went out
    anyway. Every acceptance path requires `'active'`: the email's Accept
    link renders "Offer no longer active", the in-app banner returns no
    card, and the modal's Book button refuses. The venue's report said "1
    offer sent".

    A live `'active'` hold is still never clobbered -- that is what the
    guard is for, and resetting it would restart a countdown the artist is
    watching. The test after this one covers that side."""
    import backend.services.gig_hold as gh
    sent = []
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda *a, **k: sent.append(k.get("artist_id")))

    vid, gid, sid = aztec["venue"], 901, 952
    a1, a2 = aztec["head"], aztec["open"]
    # Both acts must match slot 952 for the second pick to be legal.
    db.execute(text("""UPDATE gig_slots SET band_formats = 'Duo,Trio,Full Band'
                       WHERE id = 952"""))
    db.execute(text("""INSERT INTO gig_waitlist
                          (id, gig_id, artist_id, source, position)
                       VALUES (964, 901, :a, 'availability', 0)"""),
               {"a": a2})
    db.commit()

    vl.pick(db, vid, gid, a1, slot_id=sid)
    r1 = vl.finalize(db, vid, gig_ids=[gid])
    assert len(r1["sent"]) == 1, r1
    assert db.execute(text("SELECT hold_status FROM gigs WHERE id = :g"),
                      {"g": gid}).scalar() == "active"

    # The act declines and nobody else is holding, so the gig is exhausted.
    db.execute(text("""UPDATE gigs SET hold_status = 'exhausted'
                       WHERE id = :g"""), {"g": gid})
    db.execute(text("""UPDATE gig_waitlist SET offer_declined = 1
                       WHERE gig_id = :g AND artist_id = :a"""),
               {"g": gid, "a": a1})
    db.commit()

    # Second choice, same slot.
    vl.pick(db, vid, gid, a2, slot_id=sid)
    r2 = vl.finalize(db, vid, gig_ids=[gid])
    assert len(r2["sent"]) == 1, r2
    assert sent[-1] == a2

    status = db.execute(text("SELECT hold_status FROM gigs WHERE id = :g"),
                        {"g": gid}).scalar()
    assert status == "active", (
        f"hold_status is {status!r}, so the offer that was just sent cannot "
        f"be accepted by any path -- email link, banner or modal")


def test_a_second_finalize_does_not_restart_a_live_offer(db, aztec, monkeypatch):
    """The other side of the same guard. A gig with an offer in flight keeps
    `hold_status = 'active'` and its countdown; nothing about the revive
    above may reach into a hold that is still running."""
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email", lambda *a, **k: None)

    vid, gid, sid = aztec["venue"], 901, 952
    a1 = aztec["head"]
    vl.pick(db, vid, gid, a1, slot_id=sid)
    vl.finalize(db, vid, gig_ids=[gid])

    before = db.execute(
        text("SELECT hold_status, offer_expires_at FROM gigs g "
             "JOIN gig_waitlist w ON w.gig_id = g.id "
             "WHERE g.id = :g AND w.artist_id = :a"),
        {"g": gid, "a": a1}).mappings().first()
    vl.finalize(db, vid, gig_ids=[gid])
    after = db.execute(
        text("SELECT hold_status, offer_expires_at FROM gigs g "
             "JOIN gig_waitlist w ON w.gig_id = g.id "
             "WHERE g.id = :g AND w.artist_id = :a"),
        {"g": gid, "a": a1}).mappings().first()
    assert dict(before) == dict(after), (before, after)


def test_finalizing_twice_sends_nothing_the_second_time(db, aztec, no_mail):
    """Idempotent by construction: the flip removes the row from
    `picks_for_venue`'s own predicate, so a double-click or two venue
    users pressing it cannot double-offer."""
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    assert vl.finalize(db, aztec["venue"])["sent_count"] == 1
    assert vl.finalize(db, aztec["venue"])["sent_count"] == 0
    assert len(no_mail) == 1


# ── what changed between picking and finalizing ──────────────────────────

def test_a_draft_gig_is_skipped_and_said_so(db, aztec, no_mail):
    """The one that matters most. An offer email for a draft gig links
    to routes `block_if_draft` refuses, so the artist would get a
    confirmation for a gig that 404s -- and nothing about a draft is
    supposed to have gone out at all."""
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.execute(text("UPDATE gigs SET is_draft = 1 WHERE id = 900"))
    db.commit()
    rep = vl.finalize(db, aztec["venue"])
    assert rep["sent_count"] == 0 and no_mail == []
    assert len(rep["skipped"]) == 1
    assert "draft" in rep["skipped"][0]["reason"]
    assert "publish" in rep["skipped"][0]["reason"].lower()
    assert _rows(db, id=960)[0]["source"] == "availability"


def test_a_slot_filled_behind_the_venues_back_is_skipped(db, aztec, no_mail):
    """A pick is a decision from days ago. By Finalize the slot may have
    been booked another way -- an admin, a contract, the venue itself."""
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.execute(text("""UPDATE gig_slots SET status = 'booked', artist_id = 311
                       WHERE id = 951"""))
    db.commit()
    rep = vl.finalize(db, aztec["venue"])
    assert rep["sent_count"] == 0 and no_mail == []
    assert "no longer open" in rep["skipped"][0]["reason"]


def test_a_cancelled_gig_is_skipped(db, aztec, no_mail):
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.execute(text("UPDATE gigs SET status = 'cancelled' WHERE id = 900"))
    db.commit()
    rep = vl.finalize(db, aztec["venue"])
    assert rep["sent_count"] == 0 and no_mail == []
    assert "cancelled" in rep["skipped"][0]["reason"]


def test_a_date_that_passed_while_the_venue_deliberated_is_skipped(
        db, aztec, no_mail):
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.execute(text("UPDATE gigs SET date = '2020-01-01' WHERE id = 900"))
    db.commit()
    rep = vl.finalize(db, aztec["venue"])
    assert rep["sent_count"] == 0 and no_mail == []
    assert "passed" in rep["skipped"][0]["reason"]


def test_an_act_that_stopped_matching_its_slot_is_skipped(db, aztec, no_mail):
    """The venue changed the slot's line-up requirement after picking."""
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.execute(text("UPDATE gig_slots SET band_formats = 'Solo' WHERE id = 951"))
    db.commit()
    rep = vl.finalize(db, aztec["venue"])
    assert rep["sent_count"] == 0 and no_mail == []
    assert "no longer matches" in rep["skipped"][0]["reason"]


def test_one_bad_row_does_not_cost_the_rest_of_the_calendar(db, aztec,
                                                            monkeypatch):
    """The lesson CLAUDE.md records about `process_payouts_now`: before
    2026-11-18 a defect on one venue's row skipped every venue after it
    for that hour. This loop emails N artists across M gigs."""
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    vl.pick(db, aztec["venue"], aztec["gig2"], aztec["head"],
            slot_id=aztec["slot2"])
    db.commit()

    seen = []
    import backend.services.gig_hold as gh

    def _flaky(db, gig_id, artist_id, token, is_reminder):
        if gig_id == 900:
            raise RuntimeError("SMTP exploded")
        seen.append(gig_id)
    monkeypatch.setattr(gh, "_send_hold_offer_email", _flaky)

    rep = vl.finalize(db, aztec["venue"])
    assert seen == [901], "the second gig never got its offer"
    assert rep["error_count"] == 1 and rep["sent_count"] == 1
    assert rep["errors"][0]["gig_id"] == 900


def test_the_report_distinguishes_sent_from_skipped(db, aztec, no_mail):
    """A Finalize that silently sends nine of twelve is the failure this
    feature cannot have, so the skipped list is the important half of the
    report, not a footnote."""
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    vl.pick(db, aztec["venue"], aztec["gig2"], aztec["head"],
            slot_id=aztec["slot2"])
    db.execute(text("UPDATE gigs SET is_draft = 1 WHERE id = 901"))
    db.commit()
    rep = vl.finalize(db, aztec["venue"])
    assert rep["sent_count"] == 1 and rep["skipped_count"] == 1
    assert {s["gig_id"] for s in rep["skipped"]} == {901}
    assert {s["gig_id"] for s in rep["sent"]} == {900}
    assert rep["gig_count"] == 1


# ── the rotation must not take over ──────────────────────────────────────

def test_a_decline_does_not_auto_offer_the_next_act(db, aztec, no_mail):
    """The one behavior the owner ruled out: *"giving bands the ability
    to auto plug bands in is probably a bad idea too."*

    This is a property of the `source` flip rather than of any code in
    this module, which is exactly why it is asserted here. Both of
    `send_next_hold_offer`'s queries filter `wl.source = 'hold'`, and the
    acts the venue did not pick are still `'availability'` -- so the
    rotation cannot see them. If someone later widens either query to
    include availability rows, this test is the thing that notices.
    """
    from backend.services import gig_hold
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    vl.finalize(db, aztec["venue"])
    no_mail.clear()

    # The headliner declines.
    db.execute(text("""UPDATE gig_waitlist SET offer_declined = 1
                       WHERE id = 960"""))
    db.commit()
    gig_hold.send_next_hold_offer(db, aztec["gig"], send_email=True)

    assert no_mail == [], (
        "the rotation offered the night to an act the venue did not pick")
    for wid in (961, 962):
        assert _rows(db, id=wid)[0]["offer_sent"] in (0, None)


def test_the_rotation_cannot_see_an_availability_row(db, aztec, no_mail):
    """The discriminator, asserted behaviorally.

    The first version of this test ran
    `SELECT COUNT(*) ... WHERE source = 'hold'` and asserted 0 -- a
    statement about its own fixture that no change to any hold sender's
    filter could falsify. It was inert, which is worse than absent,
    because it reads as coverage of the property the whole phase rests
    on.

    So: with only availability rows present the rotation offers nobody,
    and flipping ONE row's source to 'hold' makes it offer that act --
    which is what proves the filter is the thing that excluded them,
    rather than the fixture being unreachable.
    """
    from backend.services import gig_hold
    gig_hold.send_next_hold_offer(db, aztec["gig"], send_email=True)
    assert no_mail == [], (
        "the rotation offered a night to an act that only marked itself "
        "available — every existing hold sender can now reach these rows")

    db.execute(text("""UPDATE gig_waitlist SET source = 'hold'
                       WHERE gig_id = :g AND artist_id = :a"""),
               {"g": aztec["gig"], "a": aztec["head"]})
    db.commit()
    gig_hold.send_next_hold_offer(db, aztec["gig"], send_email=True)
    assert [c["artist_id"] for c in no_mail] == [aztec["head"]], (
        f"the fixture never reaches the rotation at all, so the "
        f"assertion above proves nothing: {no_mail}")


# ── the equipment gate this phase reuses ─────────────────────────────────

def test_the_hold_matcher_reads_the_equipment_requirement(db, aztec):
    """Found while building Phase 3, which reuses this matcher.

    `_artist_matches_slot` reads `slot.requires_equipment` and
    `artist.has_own_equipment`, but `_list_open_hold_slots` did not
    SELECT the first and `_list_matching_open_slots` did not SELECT the
    second -- so `.get()` returned None on both and the gate never
    applied. A venue requiring the act to bring a PA had that
    requirement silently ignored on every hold offer. Every sibling
    matcher selects it (`scheduler.py` x3, `open_gig_digest`,
    `gig_reminders`); the hold path was the one that did not, and no slot
    has ever set the flag, which is why it never showed.
    """
    from backend.services import gig_hold
    db.execute(text("""UPDATE gig_slots SET requires_equipment = 1
                       WHERE id = 951"""))
    db.commit()

    slots = {s["id"]: s for s in gig_hold._list_open_hold_slots(db, 900)}
    assert "requires_equipment" in slots[951].keys(), (
        "the projection still omits it, so the gate is dead")
    assert slots[951]["requires_equipment"] in (1, True)

    # The act has no equipment, so the slot is no longer theirs.
    assert 951 not in {s["id"] for s in
                       gig_hold._list_matching_open_slots(db, 900, 310)}
    # ...and opting in puts it back.
    db.execute(text("UPDATE artists SET has_own_equipment = 1 WHERE id = 310"))
    db.commit()
    assert 951 in {s["id"] for s in
                   gig_hold._list_matching_open_slots(db, 900, 310)}


# ── the clock ────────────────────────────────────────────────────────────

def test_today_is_the_venues_day_not_the_servers(db, aztec):
    """CLAUDE.md's three-clocks rule. This droplet runs UTC, 5-8 hours
    ahead of every US venue, so from about 4pm Pacific `date('now')` has
    already rolled over and would treat tonight as past -- refusing a
    pick for a gig that has not happened.

    Injected rather than observed: three tests in this repo once failed
    only between 5pm and 1am Pacific, and a vacuously-passing one is the
    same mistake inverted.
    """
    import backend.services.venue_lineup as mod
    from datetime import datetime as real_dt

    class _FakeDT(real_dt):
        @classmethod
        def now(cls, tz=None):
            # 2099-06-01 01:30 UTC == 2099-05-31 20:30 in Chicago.
            base = real_dt(2099, 6, 1, 1, 30)
            return base.astimezone(tz) if tz else base

        @classmethod
        def utcnow(cls):
            return real_dt(2099, 6, 1, 1, 30)

    orig = mod._dt
    try:
        mod._dt = _FakeDT
        assert vl.venue_today(db, aztec["venue"]).isoformat() == "2099-05-31", (
            "the venue's own clock was not used")
        # Gig 900 is dated 2099-06-01 — tonight for the venue, already
        # yesterday by UTC. It must still be pickable.
        out = vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
                      slot_id=aztec["slot_head"])
        assert out["ok"] is True, "tonight's gig was refused as past"
    finally:
        mod._dt = orig


def test_an_unreadable_timezone_widens_rather_than_narrows(db, aztec):
    """Direction of the mistake: an over-inclusive window lets a venue
    pick for a gig that just finished, which it can undo. An
    under-inclusive one silently refuses tonight."""
    import backend.utils as u
    orig = u.get_venue_timezone_str
    try:
        u.get_venue_timezone_str = lambda *a, **k: (_ for _ in ()).throw(
            RuntimeError("no tz"))
        from datetime import datetime as _d
        got = vl.venue_today(db, aztec["venue"])
        assert got <= _d.utcnow().date()
    finally:
        u.get_venue_timezone_str = orig


# ── the order the venue reads ─────────────────────────────────────────────

def test_the_roster_is_oldest_answer_first(db, aztec):
    """2026-11-21, the owner: *"are we listing these artists in order as they
    responded to the request? this way venue user can see who is first
    responding etc"*

    `roster_for_gig` had no test at all, and it is the only thing that
    decides this -- the panel renders the rows in the order it is handed.
    Two rules, and the second one bends the first on purpose.
    """
    # Answered in the order dj, open, head -- NOT the id order.
    for wid, when in ((962, '2026-11-01 09:00:00'),
                      (961, '2026-11-02 09:00:00'),
                      (960, '2026-11-03 09:00:00')):
        db.execute(text("UPDATE gig_waitlist SET created_at = :c WHERE id = :i"),
                   {"c": when, "i": wid})
    db.commit()

    got = [r["artist_id"] for r in vl.roster_for_gig(db, aztec["gig"])]
    assert got == [aztec["dj"], aztec["open"], aztec["head"]], got


def test_a_picked_act_is_hoisted_however_late_it_answered(db, aztec):
    """The venue's own choices stay on page one. That matters more since the
    panel pages at 20 (2026-11-21): a pick that sorted by answer time could
    sit behind Show More, and the venue would re-pick an act it had already
    chosen. The act's true position is shown ON its card instead, so the
    hoist costs no information.
    """
    for wid, when in ((962, '2026-11-01 09:00:00'),
                      (961, '2026-11-02 09:00:00'),
                      (960, '2026-11-03 09:00:00')):
        db.execute(text("UPDATE gig_waitlist SET created_at = :c WHERE id = :i"),
                   {"c": when, "i": wid})
    db.commit()
    # The LAST to answer gets picked.
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()

    rows = vl.roster_for_gig(db, aztec["gig"])
    assert rows[0]["artist_id"] == aztec["head"], [r["artist_id"] for r in rows]
    assert rows[0]["picked"] is True
    # And the rest keep oldest-first behind it.
    assert [r["artist_id"] for r in rows[1:]] == [aztec["dj"], aztec["open"]], \
        [r["artist_id"] for r in rows[1:]]


def test_every_roster_row_carries_when_it_answered(db, aztec):
    """`declared_at` is what the panel numbers the acts by. A row without it
    sorts to the front of the client's ordinal map and mislabels everybody,
    and the column is nullable in SQLite."""
    rows = vl.roster_for_gig(db, aztec["gig"])
    missing = [r["artist_id"] for r in rows if not r.get("declared_at")]
    assert not missing, ("rows with no declared_at: %s" % missing)


# ── the pick is binding, not a suggestion ─────────────────────────────────
# 2026-11-21, the owner: *"move on to picking artists"*.
#
# `picked_slot_id` was stored by `pick`, carried through `finalize`, shown on
# every screen -- and never read at acceptance. `respond_to_hold_offer`
# offered the artist EVERY open slot their type matched, and the offer email
# said "This gig has 2 open slots -- pick the one you want" over a button
# labelled "Pick a slot ->".
#
# So on a two-band night the venue's plan was a suggestion: it picks the
# headline act for slot 2 at $400 and the opener for slot 1 at $150, the
# opener accepts first, is shown both, and takes the headline slot and its
# fee. The venue's decision was silently overridden and the pay with it.
#
# Which direction a mistake runs: an over-strict gate refuses an act the
# venue wanted (annoying, visible, recoverable); an under-strict one books
# the wrong act into the wrong set at the wrong price and nobody finds out
# until the night.

def _payable_tables(db):
    """The tables the pre-book gates read on the way to a booking.

    `respond_to_hold_offer` mirrors `book_slot`'s gates -- payout account,
    W-9, frequency, time conflict -- and the fixture DB only creates tables
    a test names. A missing one surfaces as a refusal with a SQL error in
    the `message`, which reads like a product rule and is not one.
    """
    from tests.conftest import create_real_table
    create_real_table(db, "entity_payment_settings", "venue_tax_settings",
                      "preferred_artists")


def _onboard(db, *artist_ids):
    """Mark these acts payable.

    `respond_to_hold_offer` mirrors `book_slot`'s pre-book gates, Stripe
    Connect included, so an act with no payout account is refused before the
    slot is ever considered. Right behavior -- a booking nobody can be paid
    for is worse than a refused one -- and it means these tests have to
    satisfy it to reach the thing they are about.
    """
    for aid in artist_ids:
        db.execute(text("""INSERT OR REPLACE INTO entity_payment_settings
                              (entity_type, entity_id,
                               stripe_connect_account_id,
                               stripe_connect_onboarding_complete)
                           VALUES ('artist', :a, 'acct_test', 1)"""),
                   {"a": aid})
    db.commit()


def _finalize_two(db, aztec, monkeypatch):
    """Pick both acts for their own slots and send the offers."""
    _payable_tables(db)
    _onboard(db, aztec["head"], aztec["open"], aztec["dj"])
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda *a, **k: sent.append(k))
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["open"],
            slot_id=aztec["slot_open"])
    db.commit()
    rep = vl.finalize(db, aztec["venue"], gig_ids=[aztec["gig"]])
    assert rep["sent_count"] == 2, rep
    tokens = {}
    for r in db.execute(text("""SELECT artist_id, offer_token, picked_slot_id
                                  FROM gig_waitlist WHERE gig_id = :g"""),
                        {"g": aztec["gig"]}).mappings().all():
        if r["offer_token"]:
            tokens[r["artist_id"]] = r
    return tokens


def test_an_act_cannot_accept_a_slot_it_was_not_offered(db, aztec, monkeypatch):
    """The money case. The opener takes the headliner's set and its fee."""
    from backend.services.gig_hold import respond_to_hold_offer
    toks = _finalize_two(db, aztec, monkeypatch)
    opener = toks[aztec["open"]]
    assert int(opener["picked_slot_id"]) == aztec["slot_open"], dict(opener)

    out = respond_to_hold_offer(db, opener["offer_token"], "accept",
                                slot_id=aztec["slot_head"])
    assert out["ok"] is False, out
    assert "not the slot you were offered" in out["message"].lower(), out

    # And the headline slot is untouched -- refusing while booking anyway
    # would be the same bug with a polite message.
    row = db.execute(text("SELECT status, artist_id FROM gig_slots "
                          "WHERE id = :s"), {"s": aztec["slot_head"]}).mappings().first()
    assert row["status"] == "open", dict(row)
    assert row["artist_id"] is None, dict(row)


def test_accepting_with_no_slot_books_the_one_the_venue_picked(db, aztec,
                                                               monkeypatch):
    """And it is no longer a dead end. Before this, a finalized pick on a
    two-slot night answered "This gig has more than one open slot -- pick
    which one you want", with the email's own button pointing at a slot
    picker. The act had been chosen and still could not say yes."""
    from backend.services.gig_hold import respond_to_hold_offer
    toks = _finalize_two(db, aztec, monkeypatch)
    out = respond_to_hold_offer(db, toks[aztec["open"]]["offer_token"], "accept")
    assert out["ok"] is True, out
    row = db.execute(text("SELECT status, artist_id FROM gig_slots "
                          "WHERE id = :s"), {"s": aztec["slot_open"]}).mappings().first()
    assert int(row["artist_id"]) == aztec["open"], dict(row)


def test_naming_its_own_slot_works(db, aztec, monkeypatch):
    """The control: the gate must not refuse the act the venue wanted."""
    from backend.services.gig_hold import respond_to_hold_offer
    toks = _finalize_two(db, aztec, monkeypatch)
    out = respond_to_hold_offer(db, toks[aztec["head"]]["offer_token"], "accept",
                                slot_id=aztec["slot_head"])
    assert out["ok"] is True, out


def test_a_filled_slot_is_not_quietly_swapped_for_another(db, aztec, monkeypatch):
    """If the picked slot goes, the act is told -- not re-homed onto a set
    nobody offered them."""
    from backend.services.gig_hold import respond_to_hold_offer
    toks = _finalize_two(db, aztec, monkeypatch)
    db.execute(text("""UPDATE gig_slots SET status = 'booked', artist_id = :a
                        WHERE id = :s"""),
               {"a": aztec["dj"], "s": aztec["slot_open"]})
    db.commit()

    out = respond_to_hold_offer(db, toks[aztec["open"]]["offer_token"], "accept")
    assert out["ok"] is False, out
    # Against the shared sentence, not a copy of it: the three reasons an
    # offered slot cannot be taken live in `gig_hold._PICKED_SLOT_MESSAGES`
    # (2026-11-27), and a test that pins its own paraphrase is the thing
    # that goes stale when the wording is corrected.
    from backend.services.gig_hold import picked_slot_message
    assert out["message"] == picked_slot_message("filled"), out
    assert "taken" in out["message"].lower(), out
    # The OTHER slot must still be open: re-homing them into the headline
    # set is the failure this message exists to prevent.
    row = db.execute(text("SELECT status FROM gig_slots WHERE id = :s"),
                     {"s": aztec["slot_head"]}).mappings().first()
    assert row["status"] == "open", dict(row)


def test_the_rotation_flow_still_lets_the_artist_choose(db, aztec, monkeypatch):
    """`source='hold'` covers two different things, and only ONE is a venue
    pick. A rotation hold (`picked_slot_id` NULL) is "you are next, choose a
    slot" -- gating that would break the older feature entirely."""
    from backend.services.gig_hold import respond_to_hold_offer
    _payable_tables(db)
    _onboard(db, aztec["head"])
    # Row 960 is the HEADLINER's. The DJ (962) matches neither slot on this
    # night -- `artist_type='DJ'` against two Live Band slots -- so using it
    # refused for a reason that has nothing to do with slot binding, which
    # is the sort of green-adjacent red that wastes an afternoon.
    db.execute(text("""UPDATE gig_waitlist
                          SET source = 'hold', offer_token = 'rotationtok1',
                              offer_sent = 1, picked_slot_id = NULL,
                              offer_expires_at = '2099-12-31 00:00:00'
                        WHERE id = 960"""))
    db.execute(text("UPDATE gigs SET hold_status = 'active' WHERE id = :g"),
               {"g": aztec["gig"]})
    db.commit()
    out = respond_to_hold_offer(db, "rotationtok1", "accept",
                                slot_id=aztec["slot_head"])
    assert out["ok"] is True, out


def test_the_offer_email_names_only_the_picked_slot(db, aztec, monkeypatch):
    """The other half. The handler refusing is no good if the email that
    reached the artist invited them to pick."""
    import backend.services.gig_hold as gh
    seen = {}
    real = gh._list_matching_open_slots

    def _spy(db_, gig_id, artist_id):
        out = real(db_, gig_id, artist_id)
        seen.setdefault("all", len(out))
        return out
    monkeypatch.setattr(gh, "_list_matching_open_slots", _spy)

    sent = []
    # `_dispatch_template` is the seam every recipient goes through. My
    # first attempt patched `_send_email_via_service`, which does not
    # exist -- monkeypatch says so loudly, but only once the test runs.
    monkeypatch.setattr(gh, "_dispatch_template",
                        lambda db_, **k: sent.append(k) or True)
    _payable_tables(db)
    _onboard(db, aztec["open"])
    # A band that can play EITHER set, which is the case this is about. In
    # the fixture as written no act matches both slots, so there was nothing
    # for the email to narrow and the first version of this test asserted
    # against a one-slot list.
    db.execute(text("""UPDATE artists SET band_formats = 'Duo,Trio,Full Band'
                        WHERE id = :a"""), {"a": aztec["open"]})
    db.commit()
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["open"],
            slot_id=aztec["slot_open"])
    db.commit()
    rep = vl.finalize(db, aztec["venue"], gig_ids=[aztec["gig"]])
    assert rep["sent_count"] == 1, rep
    # Two slots match this act; the offer must still speak about one.
    assert seen.get("all", 0) >= 2, seen
    blob = str(sent)
    assert "pick the one you want" not in blob.lower(), (
        "the offer still invites the act to choose a slot the venue chose")
    assert "Pick a slot" not in blob, (
        "the accept button still says Pick a slot")


def test_a_retyped_slot_is_refused_rather_than_booked(db, aztec, monkeypatch):
    """The venue re-types the slot after picking.

    Reachable: pick on Monday, edit the gig on Tuesday, the act accepts on
    Wednesday. Honouring the pick blindly would book an act into a slot it
    does not match -- a Duo into a Full Band set -- which is the thing
    `_list_matching_open_slots` exists to prevent, and the pick must not be
    a way around it. Its own sentence, because the fix is the venue's.
    """
    from backend.services.gig_hold import respond_to_hold_offer
    toks = _finalize_two(db, aztec, monkeypatch)
    # The opener is Duo,Trio; make its slot Full-Band-only.
    db.execute(text("""UPDATE gig_slots SET band_formats = 'Full Band'
                        WHERE id = :s"""), {"s": aztec["slot_open"]})
    db.commit()

    out = respond_to_hold_offer(db, toks[aztec["open"]]["offer_token"], "accept")
    assert out["ok"] is False, out
    assert "no longer matches your act" in out["message"].lower(), out
    row = db.execute(text("SELECT status, artist_id FROM gig_slots "
                          "WHERE id = :s"), {"s": aztec["slot_open"]}).mappings().first()
    assert row["status"] == "open" and row["artist_id"] is None, dict(row)


def test_no_offer_email_goes_out_for_a_slot_that_is_gone(db, aztec, monkeypatch):
    """The window between Finalize's own check and the email.

    `_why_not_sendable` verifies the slot is open, then the email is built.
    If the slot goes in between, sending it would invite the act to a set
    that is taken -- and falling through to the no-matching-slots branch
    above would auto-decline them and start a rotation on a gig whose venue
    is picking by hand. Neither: say nothing, log it, leave the row.
    """
    import backend.services.gig_hold as gh
    _payable_tables(db)
    _onboard(db, aztec["open"])
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["open"],
            slot_id=aztec["slot_open"])
    db.execute(text("""UPDATE gig_waitlist SET source = 'hold',
                              offer_token = 'goneslottok'
                        WHERE gig_id = :g AND artist_id = :a"""),
               {"g": aztec["gig"], "a": aztec["open"]})
    db.commit()
    # The slot is taken by somebody else before the email is composed.
    db.execute(text("""UPDATE gig_slots SET status = 'booked', artist_id = :d
                        WHERE id = :s"""),
               {"d": aztec["dj"], "s": aztec["slot_open"]})
    db.commit()

    sent, declined = [], []
    monkeypatch.setattr(gh, "_dispatch_template",
                        lambda db_, **k: sent.append(k) or True)
    monkeypatch.setattr(gh, "send_next_hold_offer",
                        lambda *a, **k: declined.append(a))
    gh._send_hold_offer_email(db, gig_id=aztec["gig"],
                              artist_id=aztec["open"],
                              token="goneslottok", is_reminder=False)
    assert sent == [], "an offer went out for a slot that was already taken"
    assert declined == [], (
        "it started a rotation on a venue_books gig, which has no queue")
    # And the row is left for the venue to decide again, not tombstoned.
    row = db.execute(text("""SELECT offer_declined FROM gig_waitlist
                              WHERE offer_token = 'goneslottok'"""),
                     {}).mappings().first()
    assert not row["offer_declined"], dict(row)


# ── and every screen says the same thing ──────────────────────────────────
# 2026-11-25, the owner: *"venue sent offer to artist and had already picked
# slot 2. but on artist site it shows both slots for them to choose from.
# email to artist is correct and only shows slot 2"*.
#
# The handler and the email were fixed on 11-21 (above). The three SCREENS
# were not, and they are where an act actually answers: the Pending Offers
# banner, the gig modal's Pending Offer panel, and the email-link picker
# page. All three ran the type filter alone, so on a night with two slots
# the act matched, it got a Book button on both.
#
# The shape of the failure is worth naming: the server was right the whole
# time. `respond_to_hold_offer` refuses the un-offered slot -- so the act
# pressing Book on slot 1 was told *"that is not the slot you were
# offered... open the link in your email again to accept the one the venue
# picked for you"*, and that link landed on the picker page, offering both.
# The advice closed a loop.
#
# `offered_slots` is now the one answer, and these tests drive the three
# surfaces rather than the helper, because a helper nobody calls is the
# failure that was already live.

def _offer_both_slots_match(db, aztec, monkeypatch):
    """One finalized pick on a night where the act matches BOTH slots.

    The fixture's slots are Duo,Trio and Full Band, so no act matches both
    and there would be nothing to narrow -- the same trap the email test
    above hit. Widening the act is the idiom this file already uses.
    """
    import backend.services.gig_hold as gh
    _payable_tables(db)
    _onboard(db, aztec["open"])
    db.execute(text("""UPDATE artists SET band_formats = 'Duo,Trio,Full Band'
                        WHERE id = :a"""), {"a": aztec["open"]})
    db.commit()
    monkeypatch.setattr(gh, "_dispatch_template", lambda db_, **k: True)
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["open"],
            slot_id=aztec["slot_open"])
    db.commit()
    rep = vl.finalize(db, aztec["venue"], gig_ids=[aztec["gig"]])
    assert rep["sent_count"] == 1, rep
    # THE PRECONDITION. Without it every assertion below passes on a night
    # that had one matching slot anyway, which is the vacuous green this
    # repo has shipped before.
    assert len(gh._list_matching_open_slots(db, aztec["gig"],
                                            aztec["open"])) == 2, (
        "the fixture no longer has two slots this act matches, so nothing "
        "here is testing the narrowing")
    return db.execute(text("""SELECT offer_token, picked_slot_id
                                FROM gig_waitlist
                               WHERE gig_id = :g AND artist_id = :a"""),
                      {"g": aztec["gig"], "a": aztec["open"]}).mappings().first()


class _U:
    """The act's own user. `my_hold_offers` resolves every artist this user
    can reach, so the fixture's user 302 is the whole authorization."""
    id = 302


def test_the_banner_offers_only_the_slot_the_venue_picked(db, aztec, monkeypatch):
    """Every bubble in this banner carries a Book button, so a slot listed
    here that the act was not offered is a button the server refuses."""
    from backend.routes.gigs import my_hold_offers
    row = _offer_both_slots_match(db, aztec, monkeypatch)
    offers = my_hold_offers(user=_U(), db=db)["offers"]
    mine = [o for o in offers if o["gig_id"] == aztec["gig"]]
    assert len(mine) == 1, offers
    assert [int(s["id"]) for s in mine[0]["slots"]] == [aztec["slot_open"]], (
        mine[0]["slots"])
    assert mine[0]["picked_slot_id"] == aztec["slot_open"], mine[0]
    assert not mine[0]["picked_slot_unavailable"], mine[0]


def test_the_calendar_panel_shows_the_night_but_books_only_the_pick(db, aztec,
                                                                   monkeypatch):
    """Not by hiding the other slot: seeing the whole shape of the night was
    a deliberate ask (Jun 2026), and an act wondering why "the other slot
    disappeared" is its own problem. The row stays and loses its button."""
    from backend.routes.gig_modal import get_gig_modal_data
    _offer_both_slots_match(db, aztec, monkeypatch)

    class _Req:
        query_params = {"viewer_type": "artist",
                        "viewer_id": str(aztec["open"])}
    hi = get_gig_modal_data(gig_id=aztec["gig"], request=_Req(),
                            user=_U(), db=db)["hold_info"]
    assert hi["my_state"] == "current_offer", hi
    assert hi["picked_slot_id"] == aztec["slot_open"], hi
    rows = {int(s["id"]): s for s in hi["my_matching_slots"]}
    assert set(rows) == {aztec["slot_open"], aztec["slot_head"]}, list(rows)
    assert rows[aztec["slot_open"]]["bookable_by_me"] is True, rows
    assert rows[aztec["slot_head"]]["bookable_by_me"] is False, rows
    # The REASON, not just the flag: the chip for a wrong-type slot reads
    # "<Type> only", and on this night that would have told a Live Band
    # that a Live Band slot is "Live Band only".
    assert rows[aztec["slot_head"]]["not_bookable_reason"] == "not_offered", rows


def test_the_email_link_page_confirms_rather_than_asks(db, aztec, monkeypatch):
    """The page the refusal message sends the act to. Three sentences on it
    are false for a hand-picked offer, and each is its own small lie: there
    is nothing to pick, the count is not the night's open slots, and there
    is no rotation behind the offer to move on to."""
    from backend.routes.gigs import hold_respond_landing
    row = _offer_both_slots_match(db, aztec, monkeypatch)
    out = hold_respond_landing(token=row["offer_token"], db=db)
    html = out.body.decode()
    assert "Confirm your slot" in html, html[:400]
    assert "pick the one you want" not in html.lower()
    assert "move on to the next artist" not in html.lower()
    assert "Slot 1" in html and "Slot 2" not in html, (
        "the page still lists a slot the venue did not pick")


def test_a_narrowed_offer_is_not_booked_by_opening_the_link(db, aztec,
                                                            monkeypatch):
    """The GET boundary.

    `/hold/respond/{token}` books in one shot when there is exactly ONE
    bookable slot, on a bare GET -- which is why its sibling decline route
    carries prefetch defense. Narrowing to the pick makes a two-slot night
    look like one, and letting that fall through would have turned a mail
    client's link preview into a booking the act never clicked. The picker
    it goes to instead books by POST.
    """
    from backend.routes.gigs import hold_respond_landing
    row = _offer_both_slots_match(db, aztec, monkeypatch)
    out = hold_respond_landing(token=row["offer_token"], db=db)
    assert "Booked!" not in out.body.decode()
    slot = db.execute(text("SELECT status, artist_id FROM gig_slots "
                           "WHERE id = :s"),
                      {"s": aztec["slot_open"]}).mappings().first()
    assert slot["status"] == "open" and slot["artist_id"] is None, dict(slot)


def test_a_genuinely_single_slot_offer_still_books_in_one_click(db, aztec,
                                                               monkeypatch):
    """The control for the gate above. The fast path is the common case --
    one slot, nothing to choose -- and gating the whole thing would add a
    click to every ordinary offer."""
    import backend.services.gig_hold as gh
    from backend.routes.gigs import hold_respond_landing
    _payable_tables(db)
    _onboard(db, aztec["head"])
    monkeypatch.setattr(gh, "_dispatch_template", lambda db_, **k: True)
    # Gig 901 has one slot.
    vl.pick(db, aztec["venue"], aztec["gig2"], aztec["head"],
            slot_id=aztec["slot2"])
    db.commit()
    vl.finalize(db, aztec["venue"], gig_ids=[aztec["gig2"]])
    tok = db.execute(text("""SELECT offer_token FROM gig_waitlist
                              WHERE gig_id = :g AND artist_id = :a"""),
                     {"g": aztec["gig2"], "a": aztec["head"]}).scalar()
    out = hold_respond_landing(token=tok, db=db)
    assert "Booked!" in out.body.decode(), out.body.decode()[:400]


def test_a_rotation_hold_still_sees_every_slot_it_matches(db, aztec, monkeypatch):
    """`source='hold'` is two different things and only one is a pick. A
    rotation hold is "you are next, choose a slot", and narrowing it would
    break the older feature on every screen at once."""
    from backend.routes.gigs import my_hold_offers
    import backend.services.gig_hold as gh
    _payable_tables(db)
    _onboard(db, aztec["open"])
    db.execute(text("""UPDATE artists SET band_formats = 'Duo,Trio,Full Band'
                        WHERE id = :a"""), {"a": aztec["open"]})
    db.execute(text("""UPDATE gig_waitlist
                          SET source = 'hold', offer_token = 'rotationtok2',
                              offer_sent = 1, picked_slot_id = NULL,
                              offer_expires_at = '2099-12-31 00:00:00'
                        WHERE gig_id = :g AND artist_id = :a"""),
               {"g": aztec["gig"], "a": aztec["open"]})
    db.execute(text("UPDATE gigs SET hold_status = 'active' WHERE id = :g"),
               {"g": aztec["gig"]})
    db.commit()
    assert len(gh._list_matching_open_slots(db, aztec["gig"],
                                            aztec["open"])) == 2
    mine = [o for o in my_hold_offers(user=_U(), db=db)["offers"]
            if o["gig_id"] == aztec["gig"]]
    assert len(mine) == 1, mine
    assert len(mine[0]["slots"]) == 2, mine[0]["slots"]
    assert mine[0]["picked_slot_id"] is None, mine[0]


def test_a_filled_pick_says_so_instead_of_blaming_the_act_type(db, aztec,
                                                               monkeypatch):
    """The empty state has to name the right reason. "No slots match your
    artist type" is both wrong and unactionable when the truth is that the
    one slot on offer was taken five minutes ago."""
    from backend.routes.gigs import my_hold_offers, hold_respond_landing
    row = _offer_both_slots_match(db, aztec, monkeypatch)
    db.execute(text("""UPDATE gig_slots SET status = 'booked', artist_id = :d
                        WHERE id = :s"""),
               {"d": aztec["dj"], "s": aztec["slot_open"]})
    db.commit()

    mine = [o for o in my_hold_offers(user=_U(), db=db)["offers"]
            if o["gig_id"] == aztec["gig"]][0]
    assert mine["slots"] == [], mine["slots"]
    assert mine["picked_slot_unavailable"] == "filled", mine

    html = hold_respond_landing(token=row["offer_token"], db=db).body.decode()
    from backend.services.gig_hold import picked_slot_message
    assert picked_slot_message("filled").replace(
        "\u2014", "&mdash;") in html or picked_slot_message(
            "filled") in html, html[:400]
    assert "next artist on their list" not in html.lower(), (
        "it offered the act a rotation that a hand-picked offer does not have")
    # And the slot the venue never offered is still untouched.
    assert db.execute(text("SELECT status FROM gig_slots WHERE id = :s"),
                      {"s": aztec["slot_head"]}).scalar() == "open"


# ── who has NOT answered ──────────────────────────────────────────────────
# 2026-11-21, the owner wanted all three remaining Phase 4 pieces; this is
# the first because the other two need it. The board said who answered yes
# and had no way to say who never replied -- which is the list a venue
# actually chases. "Nobody has answered" and "I asked four people and heard
# from one" are different situations and the screen showed them the same.

def _prefer(db, aztec, *artist_ids, status="approved"):
    from tests.conftest import create_real_table
    create_real_table(db, "preferred_artists", "venue_artist_bans")
    for aid in artist_ids:
        db.execute(text("""INSERT INTO preferred_artists
                              (venue_id, artist_id, status)
                           VALUES (:v, :a, :s)"""),
                   {"v": aztec["venue"], "a": aid, "s": status})
    db.commit()


def test_a_preferred_act_that_has_not_answered_is_listed(db, aztec):
    # The DJ has an availability row in the fixture; artist 313 does not.
    db.execute(text("""INSERT INTO artists (id, user_id, name, city, state,
                                            artist_type, band_formats, styles)
                       VALUES (313, 303, 'Silent Act', 'Shawnee', 'OK',
                               'Live Band', 'Full Band', 'Rock')"""))
    db.commit()
    _prefer(db, aztec, 313)
    out = vl.awaiting_reply(db, aztec["venue"], aztec["gig"])
    assert [a["artist_id"] for a in out] == [313], out
    assert out[0]["artist_name"] == "Silent Act"
    # It matches the Full Band slot, so a nudge is worth offering.
    assert out[0]["matches_a_slot"] is True, out[0]


def test_an_act_that_answered_is_not_chased(db, aztec):
    """They are already on the roster. Listing them in both places is how a
    venue double-asks somebody who said yes an hour ago."""
    _prefer(db, aztec, aztec["head"], aztec["open"], aztec["dj"])
    out = vl.awaiting_reply(db, aztec["venue"], aztec["gig"])
    assert out == [], [a["artist_name"] for a in out]


def test_a_finalized_act_is_not_chased(db, aztec):
    """A `source='hold'` row is past answering, not short of it."""
    _prefer(db, aztec, aztec["head"])
    db.execute(text("""UPDATE gig_waitlist SET source = 'hold',
                              finalized_at = CURRENT_TIMESTAMP
                        WHERE id = 960"""))
    db.commit()
    out = vl.awaiting_reply(db, aztec["venue"], aztec["gig"])
    assert [a["artist_id"] for a in out] == [], out


def test_an_act_already_on_a_slot_is_not_chased(db, aztec):
    """Booked is a stronger yes than available."""
    db.execute(text("""INSERT INTO artists (id, user_id, name, city, state,
                                            artist_type, band_formats, styles)
                       VALUES (314, 303, 'Booked Act', 'Shawnee', 'OK',
                               'Live Band', 'Full Band', 'Rock')"""))
    db.execute(text("""UPDATE gig_slots SET status = 'booked', artist_id = 314
                        WHERE id = :s"""), {"s": aztec["slot_head"]})
    db.commit()
    _prefer(db, aztec, 314)
    out = vl.awaiting_reply(db, aztec["venue"], aztec["gig"])
    assert [a["artist_id"] for a in out] == [], out


def test_a_banned_act_is_never_on_the_chase_list(db, aztec):
    """The venue said never. A chase list is exactly where that has to be
    honored -- it is the one screen whose whole purpose is reaching out."""
    db.execute(text("""INSERT INTO artists (id, user_id, name, city, state,
                                            artist_type, band_formats, styles)
                       VALUES (315, 303, 'Banned Act', 'Shawnee', 'OK',
                               'Live Band', 'Full Band', 'Rock')"""))
    db.commit()
    _prefer(db, aztec, 315)
    db.execute(text("""INSERT INTO venue_artist_bans (venue_id, artist_id, reason)
                       VALUES (:v, 315, 'no')"""), {"v": aztec["venue"]})
    db.commit()
    out = vl.awaiting_reply(db, aztec["venue"], aztec["gig"])
    assert [a["artist_id"] for a in out] == [], out


def test_only_APPROVED_preferred_acts_are_chased(db, aztec):
    """A pending request is not a relationship. Chasing one reads as the
    venue having accepted them."""
    db.execute(text("""INSERT INTO artists (id, user_id, name, city, state,
                                            artist_type, band_formats, styles)
                       VALUES (316, 303, 'Pending Act', 'Shawnee', 'OK',
                               'Live Band', 'Full Band', 'Rock')"""))
    db.commit()
    _prefer(db, aztec, 316, status="pending")
    out = vl.awaiting_reply(db, aztec["venue"], aztec["gig"])
    assert [a["artist_id"] for a in out] == [], out


def test_a_deleted_act_is_not_chased(db, aztec):
    db.execute(text("""INSERT INTO artists (id, user_id, name, city, state,
                                            artist_type, deleted_at)
                       VALUES (317, 303, 'Gone Act', 'Shawnee', 'OK',
                               'Live Band', '2026-01-01')"""))
    db.commit()
    _prefer(db, aztec, 317)
    out = vl.awaiting_reply(db, aztec["venue"], aztec["gig"])
    assert [a["artist_id"] for a in out] == [], out


def test_a_mismatched_act_is_listed_but_flagged(db, aztec):
    """Shown rather than hidden -- its lineup or styles may simply be stale,
    and that is worth the venue seeing. Flagged rather than offered, because
    `vl.pick` would refuse it and a button that can only fail is worse than
    a sentence."""
    db.execute(text("""INSERT INTO artists (id, user_id, name, city, state,
                                            artist_type, band_formats, styles)
                       VALUES (318, 303, 'Wrong Type', 'Shawnee', 'OK',
                               'DJ', NULL, NULL)"""))
    db.commit()
    _prefer(db, aztec, 318)
    out = vl.awaiting_reply(db, aztec["venue"], aztec["gig"])
    assert [a["artist_id"] for a in out] == [318], out
    assert out[0]["matches_a_slot"] is False, out[0]
    assert out[0]["matching_slots"] == [], out[0]


def test_the_roster_endpoint_carries_the_chase_list(db, aztec):
    from backend.routes.venue_lineup import get_gig_roster
    db.execute(text("""INSERT INTO artists (id, user_id, name, city, state,
                                            artist_type, band_formats, styles)
                       VALUES (319, 303, 'Silent Two', 'Shawnee', 'OK',
                               'Live Band', 'Full Band', 'Rock')"""))
    db.commit()
    _prefer(db, aztec, 319)
    out = get_gig_roster(aztec["venue"], aztec["gig"],
                         user=types.SimpleNamespace(id=300), db=db)
    assert out["awaiting_count"] == 1, out
    assert [a["artist_id"] for a in out["awaiting"]] == [319], out["awaiting"]
    # And the roster half is unharmed.
    assert out["responded"] == 3, out


def test_a_broken_chase_list_does_not_blank_the_roster(db, aztec, monkeypatch):
    """An empty list is the behavior this screen had before. An exception
    would take the roster with it and the venue would read that as nobody
    having answered at all."""
    from backend.routes.venue_lineup import get_gig_roster
    monkeypatch.setattr(vl, "awaiting_reply",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    out = get_gig_roster(aztec["venue"], aztec["gig"],
                         user=types.SimpleNamespace(id=300), db=db)
    assert out["awaiting"] == [] and out["awaiting_count"] == 0, out
    assert out["responded"] == 3, out


def test_another_venues_preferred_acts_never_appear(db, aztec):
    """Surviving mutant: dropping `pa.venue_id = :vid` changed nothing.

    Worse than a wrong list -- who a venue has approved is its own
    relationship, and this screen would have published one venue's roster
    to another. The gig belongs to one venue and `check_venue_access` gates
    the endpoint, but neither of those constrains which PREFERRED rows the
    query reads, so the filter is load-bearing on its own.
    """
    from tests.conftest import create_real_table
    create_real_table(db, "preferred_artists", "venue_artist_bans")
    db.execute(text("""INSERT INTO venues (id, user_id, venue_name, city, state)
                       VALUES (901, 300, 'Someone Elses Room', 'Tulsa', 'OK')"""))
    db.execute(text("""INSERT INTO artists (id, user_id, name, city, state,
                                            artist_type, band_formats, styles)
                       VALUES (320, 303, 'Their Act', 'Tulsa', 'OK',
                               'Live Band', 'Full Band', 'Rock')"""))
    # Approved at the OTHER venue only.
    db.execute(text("""INSERT INTO preferred_artists (venue_id, artist_id, status)
                       VALUES (901, 320, 'approved')"""))
    db.commit()
    out = vl.awaiting_reply(db, aztec["venue"], aztec["gig"])
    assert 320 not in [a["artist_id"] for a in out], (
        "another venue's preferred act is on this venue's chase list: %s"
        % [a["artist_name"] for a in out])


def test_a_deleted_preferred_act_is_not_chased(db, aztec):
    """Named separately from the mismatch test so the `deleted_at` clause
    has a mutant of its own -- the file has two of those clauses and a
    sweep anchored on the text hits both."""
    from tests.conftest import create_real_table
    create_real_table(db, "preferred_artists", "venue_artist_bans")
    db.execute(text("""INSERT INTO artists (id, user_id, name, city, state,
                                            artist_type, band_formats, styles,
                                            deleted_at)
                       VALUES (321, 303, 'Tombstoned', 'Shawnee', 'OK',
                               'Live Band', 'Full Band', 'Rock',
                               '2026-02-02')"""))
    db.execute(text("""INSERT INTO preferred_artists (venue_id, artist_id, status)
                       VALUES (:v, 321, 'approved')"""), {"v": aztec["venue"]})
    db.commit()
    out = vl.awaiting_reply(db, aztec["venue"], aztec["gig"])
    assert 321 not in [a["artist_id"] for a in out], out


def test_a_ban_elsewhere_does_not_remove_an_act_from_this_list(db, aztec):
    """Surviving mutant: dropping `vab.venue_id = :vid` from
    `venue_bans.sql_not_banned` changed nothing.

    The inverse direction from the usual ban test, and the one a ban test
    normally misses: here OVER-filtering is the bug. One venue banning an
    act would have quietly removed them from every other venue's chase
    list, and the symptom is an absence -- the venue never learns there was
    somebody it could have asked.
    """
    from tests.conftest import create_real_table
    create_real_table(db, "preferred_artists", "venue_artist_bans")
    db.execute(text("""INSERT INTO venues (id, user_id, venue_name, city, state)
                       VALUES (902, 300, 'Other Room', 'Tulsa', 'OK')"""))
    db.execute(text("""INSERT INTO artists (id, user_id, name, city, state,
                                            artist_type, band_formats, styles)
                       VALUES (322, 303, 'Banned Elsewhere', 'Shawnee', 'OK',
                               'Live Band', 'Full Band', 'Rock')"""))
    db.execute(text("""INSERT INTO preferred_artists (venue_id, artist_id, status)
                       VALUES (:v, 322, 'approved')"""), {"v": aztec["venue"]})
    # Banned by somebody ELSE.
    db.execute(text("""INSERT INTO venue_artist_bans (venue_id, artist_id, reason)
                       VALUES (902, 322, 'their call')"""))
    db.commit()
    out = vl.awaiting_reply(db, aztec["venue"], aztec["gig"])
    assert 322 in [a["artist_id"] for a in out], (
        "another venue's ban removed this act from a list it belongs on: %s"
        % [a["artist_name"] for a in out])


# ══ asking: the venue nudges one act about one night ════════════════════
#
# 2026-11-21, the second Phase 4 piece. `awaiting_reply` says who has not
# answered; this is the asking, and it is deliberately ONE act at a time.
# "Nudge everybody" is the blast wearing a different hat, and the blast is
# gated off at a hand-booking venue because every booking door there
# answers 409.
#
# Two things the tests below are really for. The cooldown has to be
# ATOMIC -- two venue users on the same screen clicking together are the
# ordinary case, and a read-then-write would let both through. And the
# claim is committed BEFORE the email goes, so a send that fails must give
# the slot back: otherwise the venue is locked out for 48 hours over an
# email nobody received.

def _nudgeable(db, aztec, artist_id=330, name="Silent Act", **cols):
    """A preferred, approved act with no availability row on gig 900."""
    from tests.conftest import create_real_table
    create_real_table(db, "preferred_artists", "venue_artist_bans")
    fields = {"artist_type": "Live Band", "band_formats": "Full Band",
              "styles": "Rock", **cols}
    db.execute(
        text("""INSERT INTO artists (id, user_id, name, city, state,
                                     artist_type, band_formats, styles)
                VALUES (:id, 303, :nm, 'Shawnee', 'OK', :at, :bf, :st)"""),
        {"id": artist_id, "nm": name, "at": fields["artist_type"],
         "bf": fields["band_formats"], "st": fields["styles"]})
    db.execute(text("""INSERT INTO preferred_artists
                          (venue_id, artist_id, status)
                       VALUES (:v, :a, 'approved')"""),
               {"v": aztec["venue"], "a": artist_id})
    db.commit()
    return artist_id


@pytest.fixture
def no_transport(monkeypatch):
    """Capture the dispatch instead of mailing. Returns the list of calls.

    Patched at `gig_hold._dispatch_template`, which is where
    `send_availability_nudge` imports it from, so the assertion is about
    the real call and not about a seam built for the test.
    """
    calls = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(
        gh, "_dispatch_template",
        # `**k`, never a fixed signature: `_dispatch_template` grew a
        # `venue_id=` keyword on 2026-12-04 (the demo-venue delivery
        # guard), and a positional stub raises TypeError that the sender
        # swallows as a send failure -- so the test reports "nothing was
        # sent" about working code. CLAUDE.md names this exact trap.
        lambda db_, **k: calls.append(
            {"to": k["to_email"], "key": k["template_key"],
             "vars": k["vars"], "venue_id": k.get("venue_id")}))
    return calls


def test_a_nudge_emails_the_act_through_the_template(db, aztec, no_transport):
    """The owner's rule: every email to a user is a template.

    Asserted on the KEY, not on the body, because the body is admin-
    editable -- what this pins is that the sender consults a template at
    all rather than composing an f-string.
    """
    aid = _nudgeable(db, aztec)
    out = vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    assert out["ok"] is True
    assert [c["key"] for c in no_transport] == ["venue_availability_nudge"], \
        no_transport
    assert no_transport[0]["to"] == "dj@t.test"      # artist 330's user
    assert out["emailed"] == 1


def test_the_nudge_supplies_every_variable_its_body_declares(db, aztec,
                                                             no_transport):
    """A hint or a body naming a variable the sender does not supply mails
    as a literal `{{tag}}` (CLAUDE.md). So compare the two directly.

    The template comes from `email_templates.py`, the file being canonical,
    so this fails the moment somebody adds a row to the body without
    adding the variable to `_nudge_vars`.
    """
    import re
    from backend.email_templates import TEMPLATES
    tpl = TEMPLATES["venue_availability_nudge"]
    declared = set(re.findall(r"\{\{#?/?([a-z_0-9]+)\}\}",
                              tpl["subject"] + tpl["body"]))

    aid = _nudgeable(db, aztec)
    vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    supplied = set(no_transport[0]["vars"])

    missing = declared - supplied
    assert not missing, f"body declares but sender never supplies: {missing}"

    # And the other direction, rendered: nothing may survive as a literal
    # tag in the mail that actually goes out.
    from backend.services.gig_hold import _render
    body = _render(tpl["body"], no_transport[0]["vars"])
    assert "{{" not in body, body[body.find("{{"):body.find("{{") + 80]


def test_the_nudge_quotes_the_slot_this_act_would_play(db, aztec,
                                                       no_transport):
    """Not the gig's flat figure.

    The headline slot is re-priced to 425 so the two answers are
    DISTINGUISHABLE -- the fixture's gig-level 400 and headline 400 are the
    same number, and a test written against them passed just as happily
    when the sender quoted the gig. A Full Band act fits only the headline
    slot, so 425 is the honest figure, the 150 opener is not, and the
    gig's own 400 is not either.
    """
    aid = _nudgeable(db, aztec)
    db.execute(text("UPDATE gig_slots SET pay = 425 WHERE id = :s"),
               {"s": aztec["slot_head"]})
    db.commit()
    vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    v = no_transport[0]["vars"]
    rows = v["slots_table_rows"]
    assert "$425.00" in rows, rows
    assert "9:30 PM" in rows, rows
    # ONE SLOT, which is now TWO rows: its time and its pay. The point of
    # the assertion is unchanged -- this act is Full Band, so the Duo/Trio
    # opener is not a slot it could play and has no business in an email
    # asking whether it can. 2026-12-02 split the pay onto its own row
    # (the owner: *"it should be its own line Pay TBD"*), so counting
    # `<tr>` now counts rows and not slots; count the slot LABELS.
    assert rows.count("<tr>") == 2, rows
    assert rows.count(">Time<") + rows.count(">Slot ") == 1, (
        "more than one slot is being described: %s" % rows)
    assert rows.count(">Pay<") == 1, (
        "the pay is not on exactly one row of its own: %s" % rows)
    assert "150" not in rows and "$400" not in rows, rows
    # And the row carries the line-up of the slot it describes, which is
    # the whole change -- the old shape named one line-up for the night.
    assert "Full Band" in rows, rows


def test_an_unpriced_night_says_TBD_and_not_dollar_TBD(db, aztec,
                                                        no_transport):
    """The three states on every pay column, and the one that reads as a
    currency with a name.

    The template writes `${{pay}}`, which is the platform convention, so a
    gig nobody has priced has to let the value eat the sign.
    `email_service.strip_dollar_before_tbd` does that for three renderers;
    `gig_hold._dispatch_template` was a fourth that did not, and this
    template is the first to go through it writing `${{pay}}`.
    """
    from backend.services.gig_hold import _render
    from backend.email_service import strip_dollar_before_tbd
    from backend.email_templates import TEMPLATES
    aid = _nudgeable(db, aztec)
    db.execute(text("""UPDATE gigs SET pay = NULL, pay_solo = NULL,
                              pay_duo = NULL, pay_trio = NULL,
                              pay_full_band = NULL
                        WHERE id = :g"""), {"g": aztec["gig"]})
    db.execute(text("UPDATE gig_slots SET pay = NULL WHERE gig_id = :g"),
               {"g": aztec["gig"]})
    db.commit()
    vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    v = no_transport[0]["vars"]
    assert "TBD" in v["slots_table_rows"], v["slots_table_rows"]
    assert "$TBD" not in v["slots_table_rows"], v["slots_table_rows"]
    # Stripped BEFORE the render, the way `_dispatch_template` does it:
    # the strip matches the literal "${{pay}}", which does not survive
    # substitution, so doing it afterwards is a no-op that still looks
    # like the fix.
    body = _render(
        strip_dollar_before_tbd(
            TEMPLATES["venue_availability_nudge"]["body"], v), v)
    assert "$TBD" not in body, body[body.find("$TBD") - 60:
                                    body.find("$TBD") + 20]
    # Present, but no longer its own cell -- it sits in the slot's line
    # beside the time and line-up, so the check is on the word not the
    # markup around it.
    assert "TBD" in body, "the unpriced slot says nothing about pay at all"


def test_a_priced_night_keeps_its_dollar_sign(db, aztec, no_transport):
    """The other half, and the one a sign-eating fix breaks. The sender
    hands over "425.00" WITHOUT the leading sign because the template
    writes it -- so the rendered mail must still read "$425.00", and a
    sender that kept its own sign would read "$$425.00"."""
    from backend.services.gig_hold import _render
    from backend.email_service import strip_dollar_before_tbd
    from backend.email_templates import TEMPLATES
    aid = _nudgeable(db, aztec)
    db.execute(text("UPDATE gig_slots SET pay = 425 WHERE id = :s"),
               {"s": aztec["slot_head"]})
    db.commit()
    vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    v = no_transport[0]["vars"]
    body = _render(
        strip_dollar_before_tbd(
            TEMPLATES["venue_availability_nudge"]["body"], v), v)
    assert "$425.00" in body, body[body.find("Pay"):body.find("Pay") + 200]
    assert "$$" not in body, "the sender kept a sign the template also wrote"


def test_asking_twice_in_a_row_is_refused(db, aztec, no_transport):
    """The cooldown. One unanswered ask is not a decision, so asking again
    later is allowed -- asking again now is how a preferred list becomes a
    spam complaint."""
    aid = _nudgeable(db, aztec)
    vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    with pytest.raises(vl.LineupError) as e:
        vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    assert e.value.status == 429, e.value.status
    assert "48" in e.value.message, e.value.message
    assert len(no_transport) == 1, "the second ask still sent an email"


def test_the_cooldown_expires(db, aztec, no_transport):
    """A vacuously-passing cooldown test is the same mistake inverted: if
    the claim never released, this feature would be one-ask-forever."""
    aid = _nudgeable(db, aztec)
    vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    # Back-date the ledger row past the window.
    db.execute(text("""UPDATE gig_email_log
                          SET sent_at = '2020-01-01 00:00:00'
                        WHERE gig_id = :g AND notification_key = :k"""),
               {"g": aztec["gig"], "k": f"availability_nudge:{aid}"})
    db.commit()
    vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    assert len(no_transport) == 2, no_transport


def test_a_send_that_fails_gives_the_cooldown_back(db, aztec, monkeypatch):
    """Claim-then-send means a transport failure would otherwise lock the
    venue out for two days over an email nobody received."""
    aid = _nudgeable(db, aztec)
    import backend.services.gig_hold as gh

    def _boom(*a, **k):
        raise RuntimeError("smtp is on fire")
    monkeypatch.setattr(gh, "_dispatch_template", _boom)
    with pytest.raises(RuntimeError):
        vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)

    left = db.execute(
        text("""SELECT COUNT(*) FROM gig_email_log
                 WHERE gig_id = :g AND notification_key = :k"""),
        {"g": aztec["gig"], "k": f"availability_nudge:{aid}"}).scalar()
    assert left == 0, "the claim outlived the email it was taken for"

    # And the venue can try again immediately.
    calls = []
    # `**k`, not a fixed signature: `_dispatch_template` grew a
    # `venue_id=` keyword on 2026-12-04 (the demo-venue guard) and a
    # positional stub raises TypeError the caller swallows as a send
    # failure. CLAUDE.md names this exact trap.
    monkeypatch.setattr(gh, "_dispatch_template",
                        lambda db_, **k: calls.append(k["to_email"]))
    vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    assert calls, "the retry was refused by a cooldown nobody used"


def test_the_chase_list_says_who_has_already_been_asked(db, aztec,
                                                        no_transport):
    """`can_nudge` is the screen agreeing with the gate. Without it the
    venue is offered a button that answers 429, which reads as broken
    rather than as "you already asked"."""
    aid = _nudgeable(db, aztec)
    before = {a["artist_id"]: a
              for a in vl.awaiting_reply(db, aztec["venue"], aztec["gig"])}
    assert before[aid]["can_nudge"] is True
    assert before[aid]["nudged_at"] is None

    vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)

    after = {a["artist_id"]: a
             for a in vl.awaiting_reply(db, aztec["venue"], aztec["gig"])}
    assert after[aid]["can_nudge"] is False, after[aid]
    assert after[aid]["nudged_at"], after[aid]


def test_one_venues_ask_does_not_mute_another_gigs_button(db, aztec,
                                                          no_transport):
    """The ledger key is per (gig, act). Asking about June 1 must not mark
    June 8 as asked -- the venue would read that as having chased a date it
    never mentioned, and the act would never hear about it."""
    aid = _nudgeable(db, aztec)
    vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    other = {a["artist_id"]: a
             for a in vl.awaiting_reply(db, aztec["venue"], aztec["gig2"])}
    assert other[aid]["can_nudge"] is True, other[aid]
    assert other[aid]["nudged_at"] is None, other[aid]


def test_an_act_that_already_answered_cannot_be_nudged(db, aztec,
                                                       no_transport):
    """Every gate is `awaiting_reply`'s, so this also covers banned,
    booked, deleted and not-preferred -- asked once, in one place."""
    with pytest.raises(vl.LineupError) as e:
        vl.send_availability_nudge(db, aztec["venue"], aztec["gig"],
                                   aztec["head"])
    assert e.value.status == 409
    assert "not waiting on this date" in e.value.message, e.value.message
    assert no_transport == []


def test_a_banned_act_cannot_be_nudged(db, aztec, no_transport):
    """Stated separately from the list test because this is the endpoint a
    ban has to hold at: a chase list is the one screen whose whole purpose
    is reaching out."""
    aid = _nudgeable(db, aztec, artist_id=331, name="Banned Act")
    db.execute(text("""INSERT INTO venue_artist_bans (venue_id, artist_id, reason)
                       VALUES (:v, :a, 'no')"""),
               {"v": aztec["venue"], "a": aid})
    db.commit()
    with pytest.raises(vl.LineupError):
        vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    assert no_transport == []


def test_an_act_that_fits_nothing_cannot_be_nudged(db, aztec, no_transport):
    """Asking an act to mark itself available for a night `vl.pick` would
    then refuse is a promise the platform cannot keep."""
    aid = _nudgeable(db, aztec, artist_id=332, name="Wrong Type",
                     artist_type="Comedian", band_formats=None, styles=None)
    with pytest.raises(vl.LineupError) as e:
        vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    assert "matches" in e.value.message, e.value.message
    assert no_transport == []


def test_a_draft_cannot_be_nudged_about(db, aztec, no_transport):
    """The worst version of this feature: an email whose button 404s.

    An artist cannot SEE a draft -- `block_if_draft` refuses every
    artist-facing door for one -- so "go and mark yourself available"
    would send them to a page that does not exist.
    """
    aid = _nudgeable(db, aztec)
    db.execute(text("UPDATE gigs SET is_draft = 1 WHERE id = :g"),
               {"g": aztec["gig"]})
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    assert e.value.status == 409
    assert "draft" in e.value.message.lower(), e.value.message
    assert "Publish" in e.value.message, e.value.message
    assert no_transport == []


def test_a_cancelled_or_past_date_cannot_be_nudged_about(db, aztec,
                                                         no_transport):
    aid = _nudgeable(db, aztec)
    db.execute(text("UPDATE gigs SET status = 'cancelled' WHERE id = :g"),
               {"g": aztec["gig"]})
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    assert "cancelled" in e.value.message.lower(), e.value.message

    db.execute(text("""UPDATE gigs SET status = 'open', date = '2020-01-01'
                        WHERE id = :g"""), {"g": aztec["gig"]})
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    assert "passed" in e.value.message.lower(), e.value.message
    assert no_transport == []


def test_another_venues_date_cannot_be_nudged_about(db, aztec, no_transport):
    aid = _nudgeable(db, aztec)
    db.execute(text("""INSERT INTO venues (id, user_id, venue_name, city, state)
                       VALUES (903, 300, 'Someone Else', 'Tulsa', 'OK')"""))
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.send_availability_nudge(db, 903, aztec["gig"], aid)
    assert e.value.status == 403, e.value.status
    assert no_transport == []


def test_a_suspended_venue_cannot_ask(db, aztec, no_transport):
    """Asking an act to hold a night the venue cannot finalize is worse
    than saying nothing -- `post_finalize` carries the same gate.

    Driven through the ROUTE, because that is where the gate is: the
    registry in `test_a_suspension_that_actually_suspends.py` reads this
    module's route list to decide whether every obligation door carries
    one, and a gate hidden in the service answers correctly while being
    invisible to it.
    """
    from fastapi import HTTPException
    from backend.routes.venue_lineup import post_nudge
    aid = _nudgeable(db, aztec)
    db.execute(text("""UPDATE venues
                          SET payment_status = 'suspended',
                              payment_suspension_reason = 'Payment failed: x'
                        WHERE id = :v"""), {"v": aztec["venue"]})
    db.commit()
    with pytest.raises(HTTPException) as e:
        post_nudge(aztec["venue"], {"gig_id": aztec["gig"], "artist_id": aid},
                   user=types.SimpleNamespace(id=300), db=db)
    assert e.value.status_code in (402, 403, 409), e.value.status_code
    assert no_transport == []


def test_the_endpoint_sends_and_reports(db, aztec, no_transport):
    """The happy path through the route, so the 429 the cooldown raises is
    known to survive `_unwrap` as a status and not as a 500."""
    from fastapi import HTTPException
    from backend.routes.venue_lineup import post_nudge
    aid = _nudgeable(db, aztec)
    me = types.SimpleNamespace(id=300)
    out = post_nudge(aztec["venue"], {"gig_id": aztec["gig"], "artist_id": aid},
                     user=me, db=db)
    assert out["ok"] is True and out["emailed"] == 1, out
    with pytest.raises(HTTPException) as e:
        post_nudge(aztec["venue"], {"gig_id": aztec["gig"], "artist_id": aid},
                   user=me, db=db)
    assert e.value.status_code == 429, e.value.status_code
    assert "48" in str(e.value.detail), e.value.detail


def test_the_nudge_also_lands_in_the_activity_center(db, aztec, no_transport):
    """Email is the channel; the in-app line is what survives a spam
    folder. The act's own calendar is where they answer, so the row
    carries the gig id."""
    aid = _nudgeable(db, aztec)
    vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    rows = db.execute(
        text("""SELECT * FROM notifications
                 WHERE notification_type = 'availability_nudge'""")
    ).mappings().all()
    assert len(rows) == 1, rows
    assert rows[0]["gig_id"] == aztec["gig"]
    assert rows[0]["artist_id"] == aid
    assert "Aztec" in rows[0]["title"], rows[0]["title"]
    # The display date, not the raw ISO -- the same string the email used.
    assert "2099" in rows[0]["title"] and "-06-" not in rows[0]["title"], \
        rows[0]["title"]


def test_a_failed_notification_does_not_cost_the_email(db, aztec,
                                                       no_transport,
                                                       monkeypatch):
    """Inverted priority is the bug here. The email went; raising now
    would roll the claim back and let the venue send a second one."""
    aid = _nudgeable(db, aztec)
    import backend.services.notification_service as ns
    monkeypatch.setattr(ns, "create_notification",
                        lambda *a, **k: (_ for _ in ()).throw(
                            RuntimeError("notifications are down")))
    out = vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    assert out["ok"] is True
    assert len(no_transport) == 1
    left = db.execute(
        text("""SELECT COUNT(*) FROM gig_email_log
                 WHERE gig_id = :g AND notification_key = :k"""),
        {"g": aztec["gig"], "k": f"availability_nudge:{aid}"}).scalar()
    assert left == 1, "a notification failure released the email's claim"


def test_asking_one_act_does_not_mute_the_button_on_another(db, aztec,
                                                            no_transport):
    """The ledger key carries the ARTIST id, not just the gig.

    `gig_email_log` is keyed `UNIQUE(gig_id, notification_key)`, so a key
    of bare `"availability_nudge"` would make the first ask of a night
    claim the slot for everybody -- the venue would chase one act and find
    the rest of the list silently un-askable for two days, with nothing on
    screen to say why.
    """
    a1 = _nudgeable(db, aztec, artist_id=333, name="First Act")
    a2 = _nudgeable(db, aztec, artist_id=334, name="Second Act")
    vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], a1)
    vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], a2)
    assert len(no_transport) == 2, no_transport
    chase = {a["artist_id"]: a
             for a in vl.awaiting_reply(db, aztec["venue"], aztec["gig"])}
    assert chase[a1]["can_nudge"] is False
    assert chase[a2]["can_nudge"] is False


def test_the_whole_band_hears_the_question(db, aztec, no_transport):
    """A band whose secondary booker handles dates would otherwise never
    see it -- the same fan-out the hold offer does, for the same reason."""
    aid = _nudgeable(db, aztec)
    db.execute(text("""INSERT INTO users (id, first_name, last_name, email,
                                          password_hash)
                       VALUES (304, 'Second', 'Booker', 'booker@t.test', 'h')"""))
    db.execute(text("""INSERT INTO entity_users (user_id, entity_type,
                                                 entity_id, role)
                       VALUES (304, 'artist', :a, 'member')"""), {"a": aid})
    db.commit()
    out = vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    assert sorted(c["to"] for c in no_transport) == \
        ["booker@t.test", "dj@t.test"], no_transport
    assert out["emailed"] == 2
    # And both of them get the in-app line too.
    users = db.execute(
        text("""SELECT user_id FROM notifications
                 WHERE notification_type = 'availability_nudge'
                 ORDER BY user_id""")).scalars().all()
    assert users == [303, 304], users


def test_the_ask_button_under_node():
    """Drives tests/js/the_venue_can_ask.js, which mounts the REAL chase
    list through `_gmMountVenueRoster` and presses the REAL handler.

    Covers the half the Python tests cannot see: that the block renders at
    all on a night with an empty roster (the early return used to skip it),
    that Ask is offered only where the server said a nudge would work, and
    that a refusal shows the server's own sentence and leaves the button
    usable.
    """
    import os
    import subprocess
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "the_venue_can_ask.js")],
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


# ══ an act approved after the asks went out ════════════════════════════
#
# 2026-11-22, the owner: *"or automtick new preferred artists that missed
# initial ask"*. He chose flagging over an automatic send, so what is
# pinned here is the FLAG and the fact that nothing is mailed by it.
#
# The distinction the flag exists to draw: an act approved after the venue
# worked through a night has never been asked, and on this screen it looked
# exactly like an act that was asked and stayed silent. Those are opposite
# situations -- a question never put versus a non-answer -- and the venue
# does different things about them.


def _silent_act(db, aid, uid, name, when=None):
    """A roster act with NO availability row, so it lands in the chase list.

    The `aztec` fixture's three acts have all already answered, so
    `awaiting_reply` is empty for it -- the first draft of these tests
    indexed [0] into that empty list. The chase list is by definition the
    acts who have NOT answered, so every test here has to make one.
    """
    from tests.conftest import create_real_table
    create_real_table(db, "preferred_artists", "venue_artist_bans")
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (:u, 'S', 'Act', :e, 'h')"""),
        {"u": uid, "e": "silent%d@t.test" % uid})
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles)
        VALUES (:a, :u, :n, 'Shawnee', 'OK', 'Live Band', 'Full Band',
                'Rock')"""),
        {"a": aid, "u": uid, "n": name})
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status, created_at)
        VALUES (:v, :a, 'approved', COALESCE(:w, CURRENT_TIMESTAMP))"""),
        {"v": aztec_venue(db), "a": aid, "w": when})
    db.commit()
    return aid


def aztec_venue(db):
    return 900


def test_an_act_never_asked_is_flagged_once_the_others_have_been(
        db, aztec, no_transport):
    """The reported case, end to end: ask one act, then approve another."""
    v, g = aztec["venue"], aztec["gig"]
    _silent_act(db, 320, 320, 'Asked Act')
    _silent_act(db, 321, 321, 'Late Act')

    rows = {r["artist_id"]: r for r in vl.awaiting_reply(db, v, g)}
    assert set(rows) == {320, 321}, rows
    # Nothing has been asked, so nobody is "new" -- there is nothing to be
    # late TO, and a flag on every row would say nothing.
    assert not any(r["never_asked"] for r in rows.values()), rows

    vl.send_availability_nudge(db, v, g, 320)
    db.commit()

    after = {r["artist_id"]: r for r in vl.awaiting_reply(db, v, g)}
    assert after[320]["never_asked"] is False, (
        "the act that WAS asked is flagged as never asked")
    assert after[321]["never_asked"] is True, (
        "an act the venue never asked is not flagged, so it reads the same "
        "as one that was asked and stayed silent: %s" % after[321])


def test_the_list_knows_whether_anybody_was_asked(db, aztec, no_transport):
    """What the disclosure's own label turns on.

    2026-11-22, the owner, on a gig he had just created: *"it is showing
    'Show the 1 you have not heard from'...when no artists have been
    notified yet"*. "Not heard from" claims a question was put. Before any
    ask, the list is who the venue COULD ask.

    Derived server-side rather than inferred by each surface from the rows,
    because two screens inferring "nobody has been asked" is two chances to
    define it differently.
    """
    v, g = aztec["venue"], aztec["gig"]
    _silent_act(db, 330, 330, 'One')
    _silent_act(db, 331, 331, 'Two')

    before = vl.awaiting_reply(db, v, g)
    assert len(before) == 2, before
    assert not any(r["anyone_asked"] for r in before), (
        "the board claims somebody was asked before anything was sent")

    vl.send_availability_nudge(db, v, g, 330)
    db.commit()

    after = vl.awaiting_reply(db, v, g)
    assert all(r["anyone_asked"] for r in after), (
        "one ask went out and the board still reads as nobody asked")
    # It is a fact about the NIGHT, not about the row: the act that was
    # never asked carries it too, which is what lets one label describe
    # the whole list.
    rows = {r["artist_id"]: r for r in after}
    assert rows[331]["anyone_asked"] is True
    assert rows[331]["never_asked"] is True


def test_asking_about_one_night_does_not_relabel_another(
        db, aztec, no_transport):
    """`first_ask_at` is scoped to the gig. A venue that has worked through
    Saturday must not see Sunday's untouched list described as acts it has
    not heard from."""
    v = aztec["venue"]
    g1, g2 = aztec["gig"], 901
    _silent_act(db, 332, 332, 'One')
    vl.send_availability_nudge(db, v, g1, 332)
    db.commit()

    assert all(r["anyone_asked"] for r in vl.awaiting_reply(db, v, g1))
    other = vl.awaiting_reply(db, v, g2)
    assert other, "the second night has no roster to chase"
    assert not any(r["anyone_asked"] for r in other), (
        "asking about one night relabelled another: %s" % other)


def test_nobody_is_flagged_before_the_first_ask(db, aztec):
    """The other direction, and the reason the flag reads `first_ask_at`
    rather than just `nudged_at IS NULL`. On a night the venue has not
    started, every roster act is un-asked -- flagging all of them would
    mark the whole list and mean nothing."""
    _silent_act(db, 322, 322, 'One')
    _silent_act(db, 323, 323, 'Two')
    rows = vl.awaiting_reply(db, aztec["venue"], aztec["gig"])
    assert len(rows) == 2, rows
    assert not any(r["never_asked"] for r in rows), rows


def test_the_flag_says_whether_they_joined_after_the_ask(
        db, aztec, no_transport):
    """`joined_after_ask` is what makes the label honest: an act approved
    BEFORE the asks went out and skipped on purpose is not a missed one."""
    v, g = aztec["venue"], aztec["gig"]
    _silent_act(db, 324, 324, 'Asked Act')
    _silent_act(db, 325, 325, 'Old Timer', when='2020-01-01 00:00:00')

    vl.send_availability_nudge(db, v, g, 324)
    db.commit()

    after = {r["artist_id"]: r for r in vl.awaiting_reply(db, v, g)}
    assert after[325]["never_asked"] is True
    assert after[325]["joined_after_ask"] is False, (
        "an act on the roster since 2020 is not a late addition")

    # And the inverse, so this is not a test of one constant: an act
    # approved AFTER the ask went out is a late addition.
    #
    # The timestamp is explicit rather than `CURRENT_TIMESTAMP`, and that
    # is a real property of the comparison, not test convenience: SQLite's
    # CURRENT_TIMESTAMP has SECOND resolution, so an approval in the same
    # second as the ask compares as "not after". The tie falls to False --
    # the safe direction, since it under-claims "late addition" rather
    # than labelling an act the venue skipped on purpose as one it missed.
    # In production the gap is minutes to days.
    _silent_act(db, 326, 326, 'Joined Today', when='2099-01-01 00:00:00')
    after2 = {r["artist_id"]: r for r in vl.awaiting_reply(db, v, g)}
    assert after2[326]["never_asked"] is True
    assert after2[326]["joined_after_ask"] is True, after2[326]


def test_flagging_mails_nobody(db, aztec, no_transport):
    """The owner chose flagging over an automatic ask. Reading the board
    must send nothing -- this is the assertion that would fail if someone
    later turned the flag into a trigger."""
    v, g = aztec["venue"], aztec["gig"]
    _silent_act(db, 327, 327, 'Asked Act')
    _silent_act(db, 328, 328, 'Late Act')
    vl.send_availability_nudge(db, v, g, 327)
    db.commit()
    sent_before = len(no_transport)
    for _ in range(3):
        rows = vl.awaiting_reply(db, v, g)
        assert any(r["never_asked"] for r in rows)
    assert len(no_transport) == sent_before, (
        "reading the chase list sent mail: %s" % no_transport[sent_before:])


# ══ asking the roster about several nights at once ═════════════════════
#
# 2026-11-22, the owner: *"this is where we need ability to send this out,
# or choose multiple new gigs to send out?"*
#
# `send_availability_nudge`'s docstring says a batch is "the blast wearing
# a different hat". That reasoning was about reaching STRANGERS; this
# reaches the venue's own approved roster, which every gesture in this
# module is already scoped to. What the volume forces is the SHAPE, and
# that is the property these tests exist for: ONE email per artist, not
# one per (artist, night).


def test_one_email_per_artist_not_one_per_night(db, aztec, no_transport):
    """The whole reason this is not a loop over the single ask.

    Two acts across three nights is 2 emails, never 6. The owner had just
    had the digest cut down for exactly this, and a venue that publishes a
    year would otherwise send its roster hundreds.
    """
    v = aztec["venue"]
    _silent_act(db, 340, 340, 'Act One')
    _silent_act(db, 341, 341, 'Act Two')
    # A third published night, so there are three to ask about.
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft, title)
        VALUES (902, 900, '2099-06-15', '20:00', '23:00', 400, 'open',
                'Live Band', 1, 0, 'Third Saturday')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, band_formats, styles)
        VALUES (960, 902, 1, '20:00', '23:00', 400, 'open', 'Live Band',
                'Full Band', 'Rock')"""))
    db.commit()

    rep = vl.ask_dates(db, v, [aztec["gig"], 901, 902])
    assert rep["asked_count"] == 2, rep
    assert len(no_transport) == 2, [c["to"] for c in no_transport]
    # And each email covers all three nights for that act.
    assert sorted(a["date_count"] for a in rep["asked"]) == [3, 3], rep["asked"]


def test_every_night_appears_in_the_one_email(db, aztec, no_transport):
    """The flip side of sending one email: it has to actually name every
    date, or the acts are asked about nights they never see."""
    v = aztec["venue"]
    _silent_act(db, 342, 342, 'Act One')
    rep = vl.ask_dates(db, v, [aztec["gig"], 901])
    assert rep["asked_count"] == 1, rep
    # `no_transport` records the template key and its VARIABLES, not a
    # rendered body -- the rows are what the sender supplies and the
    # template only drops them in, so this is where they can be checked.
    rows = no_transport[0]["vars"]["dates_table_rows"]
    assert "Jun 01" in rows or "June 1" in rows, rows[:400]
    assert "Jun 08" in rows or "June 8" in rows, rows[:400]
    # And a per-date link for each, through the door the single ask uses.
    # Count the ROWS, not the links. Each date carried one `open_gig=`
    # link until 2026-12-04, when it gained the two signed answer buttons
    # instead -- so counting links counted the wrong thing twice over.
    # `<tr>` is the question being asked: how many nights are in this one
    # email.
    assert rows.count("<tr>") == 2, rows
    assert no_transport[0]["vars"]["date_count"] == "2", no_transport[0]["vars"]


def test_a_draft_is_refused_and_named(db, aztec, no_transport):
    """An artist cannot SEE an unpublished date, so the email would link
    them to a gig that does not exist for anybody. Refused rather than
    skipped silently -- a send that quietly covers eight of ten nights is
    this feature's worst failure."""
    v = aztec["venue"]
    _silent_act(db, 343, 343, 'Act One')
    db.execute(text("UPDATE gigs SET is_draft = 1 WHERE id = 901"))
    db.commit()
    rep = vl.ask_dates(db, v, [aztec["gig"], 901])
    assert rep["asked_count"] == 1, rep
    reasons = [s["reason"] for s in rep["skipped"]]
    assert any("draft" in r for r in reasons), rep["skipped"]
    # The draft's dates must not be in the email. Counted as ROWS -- the
    # per-date link became two signed answer buttons on 2026-12-04.
    assert no_transport[0]["vars"]["dates_table_rows"].count("<tr>") == 1
    assert no_transport[0]["vars"]["date_count"] == "1"


def test_every_night_a_draft_is_a_refusal_not_a_silent_no_op(db, aztec):
    """All drafts means nothing can be asked, and the venue has to be told
    why rather than seeing a success with zero sends."""
    v = aztec["venue"]
    _silent_act(db, 344, 344, 'Act One')
    db.execute(text("UPDATE gigs SET is_draft = 1 WHERE id IN (900, 901)"))
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.ask_dates(db, v, [aztec["gig"], 901])
    assert e.value.status == 409
    assert "draft" in e.value.message.lower(), e.value.message


def test_another_venues_date_is_refused(db, aztec):
    """Named rather than reported as missing: the caller asked about a gig
    it does not own, and saying so is the honest answer to a refusal."""
    v = aztec["venue"]
    _silent_act(db, 345, 345, 'Act One')
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state,
                            booking_mode)
        VALUES (905, 300, 'Someone Else', 'Shawnee', 'OK', 'venue_books')"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft)
        VALUES (906, 905, '2099-07-01', '20:00', '23:00', 400, 'open',
                'Live Band', 1, 0)"""))
    db.commit()
    rep = vl.ask_dates(db, v, [aztec["gig"], 906])
    assert rep["asked_count"] >= 1
    assert any("another venue" in s["reason"] for s in rep["skipped"]), \
        rep["skipped"]


def test_the_cooldown_is_still_per_night(db, aztec, no_transport):
    """The claim stays per (gig, artist) so the ledger, the cooldown and
    `release_nudge` keep working exactly as they do for the single ask.
    Asking again immediately re-asks nobody; a NEW night still goes."""
    v = aztec["venue"]
    _silent_act(db, 346, 346, 'Act One')

    first = vl.ask_dates(db, v, [aztec["gig"]])
    assert first["asked_count"] == 1
    assert len(no_transport) == 1

    # Everyone cooling on every night picked is a refusal, not a success
    # with zero sends -- which would read as the button not working.
    with pytest.raises(vl.LineupError) as e:
        vl.ask_dates(db, v, [aztec["gig"]])
    assert e.value.status == 429, (e.value.status, e.value.message)
    assert len(no_transport) == 1, "a second email went out inside the cooldown"

    # A night that has NOT been asked about still goes, in the same breath
    # as the one that is cooling.
    second = vl.ask_dates(db, v, [aztec["gig"], 901])
    assert second["asked_count"] == 1, second
    assert len(no_transport) == 2
    assert second["asked"][0]["date_count"] == 1, (
        "the cooling night was included in the email anyway")


def test_an_act_is_only_asked_about_nights_it_fits(db, aztec, no_transport):
    """`awaiting_reply` is the only gate, so an act that fits Friday and
    not Saturday is asked about Friday only -- a batch must not reach
    somebody the single ask would refuse."""
    v = aztec["venue"]
    # A DJ: the fixture's slots are all Live Band, so it fits nothing.
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (347, 'D', 'J', 'dj347@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type)
        VALUES (347, 347, 'Wrong Type', 'Shawnee', 'OK', 'DJ')"""))
    from tests.conftest import create_real_table
    create_real_table(db, "preferred_artists", "venue_artist_bans")
    db.execute(text("""INSERT INTO preferred_artists
                          (venue_id, artist_id, status)
                       VALUES (:v, 347, 'approved')"""), {"v": v})
    _silent_act(db, 348, 348, 'Right Type')
    db.commit()

    rep = vl.ask_dates(db, v, [aztec["gig"], 901])
    asked = {a["artist_id"] for a in rep["asked"]}
    assert 348 in asked, rep
    assert 347 not in asked, "a DJ was asked about Live Band slots"


def test_a_failed_send_gives_every_claim_back(db, aztec, monkeypatch):
    """Claim-then-send means a transport failure would otherwise lock the
    venue out of all those nights for two days over emails nobody got.
    The single ask releases its one claim; this has to release all of
    them."""
    v = aztec["venue"]
    _silent_act(db, 349, 349, 'Act One')

    import backend.services.gig_hold as gh
    def _boom(*a, **k):
        raise RuntimeError("smtp down")
    monkeypatch.setattr(gh, "_dispatch_template", _boom)

    rep = vl.ask_dates(db, v, [aztec["gig"], 901])
    assert rep["asked_count"] == 0, rep
    assert rep["failed_count"] == 1, rep

    # Both claims gone, so a retry once the transport is back really sends.
    monkeypatch.undo()
    left = db.execute(text("""
        SELECT COUNT(*) FROM gig_email_log
         WHERE notification_key = :k AND gig_id IN (:g1, :g2)"""),
        {"k": vl.NUDGE_KEY + ":349", "g1": aztec["gig"], "g2": 901}).scalar()
    assert left == 0, "a failed send kept %s cooldown slot(s)" % left


def test_an_empty_pick_is_refused(db, aztec):
    """Nothing selected is a mistake, not an instruction to mail the whole
    roster about everything."""
    with pytest.raises(vl.LineupError) as e:
        vl.ask_dates(db, aztec["venue"], [])
    assert e.value.status == 400


def test_nobody_to_ask_says_so(db, aztec):
    """Every roster act has answered, so there is nobody waiting. A
    success with zero sends would read as the button not working."""
    with pytest.raises(vl.LineupError) as e:
        vl.ask_dates(db, aztec["venue"], [aztec["gig"]])
    assert e.value.status == 409
    assert "preferred" in e.value.message.lower(), e.value.message


def test_the_batch_leaves_one_notification_per_artist(db, aztec,
                                                      no_transport):
    """One email, one in-app line. A notification per date would make the
    Activity Center read as ten separate requests."""
    v = aztec["venue"]
    _silent_act(db, 350, 350, 'Act One')
    vl.ask_dates(db, v, [aztec["gig"], 901])
    db.commit()
    n = db.execute(text("""
        SELECT COUNT(*) FROM notifications
         WHERE notification_type = 'availability_nudge' AND user_id = 350"""
    )).scalar()
    assert n == 1, "%s notifications for one batch" % n


# ══ Finalize re-checks the ACT, not just the night ═════════════════════
#
# 2026-11-22, found auditing the hand-booking feature end to end rather
# than reported. `_why_not_sendable` re-checked the gig, the slot and the
# band's days off, and its docstring claimed it re-checked "the act's
# profile removed" -- which it did not. A promise of a check that does not
# exist is worse than silence.
#
# Both holes are reached the same way: a pick is a decision the venue may
# have made days ago, and the ACT can change in between.


def test_a_banned_act_is_not_sent_the_offer_it_was_picked_for(
        db, aztec, no_transport):
    """A ban is the strongest "no" a venue has.

    `awaiting_reply` honors `venue_artist_bans` everywhere else -- the
    chase list, the Ask, the Invite -- so Finalize, the one gesture that
    creates a booking, was the only door that ignored it. Pick an act, fall
    out with them, ban them, finalize the month: they were emailed an offer
    they could accept.
    """
    v, g = aztec["venue"], aztec["gig"]
    head = aztec["head"]
    vl.pick(db, v, g, head, slot_id=951)
    db.commit()

    from tests.conftest import create_real_table
    create_real_table(db, "venue_artist_bans")
    db.execute(text("""INSERT INTO venue_artist_bans
                          (venue_id, artist_id, banned_by)
                       VALUES (:v, :a, 300)"""), {"v": v, "a": head})
    db.commit()

    rep = vl.finalize(db, v)
    assert rep["sent_count"] == 0, rep
    assert len(no_transport) == 0, (
        "a banned act was emailed a bookable offer: %s" % no_transport)
    assert rep["skipped_count"] == 1, rep
    assert "banned" in rep["skipped"][0]["reason"], rep["skipped"]
    # And the row is still a pick, not consumed -- lifting the ban and
    # finalizing again must work.
    still = vl.picks_for_venue(db, v)
    assert still, "the skipped pick was consumed"


def test_lifting_the_ban_lets_the_offer_go(db, aztec, no_transport):
    """The other direction, so the gate is a gate and not a wall."""
    v, g, head = aztec["venue"], aztec["gig"], aztec["head"]
    vl.pick(db, v, g, head, slot_id=951)
    from tests.conftest import create_real_table
    create_real_table(db, "venue_artist_bans")
    db.execute(text("""INSERT INTO venue_artist_bans
                          (venue_id, artist_id, banned_by)
                       VALUES (:v, :a, 300)"""), {"v": v, "a": head})
    db.commit()
    assert vl.finalize(db, v)["sent_count"] == 0

    db.execute(text("""DELETE FROM venue_artist_bans
                        WHERE venue_id = :v AND artist_id = :a"""),
               {"v": v, "a": head})
    db.commit()
    rep = vl.finalize(db, v)
    assert rep["sent_count"] == 1, rep
    assert len(no_transport) == 1, no_transport


def test_a_tombstoned_act_is_not_sent_the_offer(db, aztec, no_transport):
    """An act that deleted its account between the pick and Finalize.

    `roster_for_gig` and `awaiting_reply` both filter `deleted_at IS NULL`;
    `picks_for_venue` did not, so Finalize mailed a deleted artist -- and
    an accepted offer would have booked one.
    """
    v, g, head = aztec["venue"], aztec["gig"], aztec["head"]
    vl.pick(db, v, g, head, slot_id=951)
    db.commit()
    db.execute(text("UPDATE artists SET deleted_at = CURRENT_TIMESTAMP "
                    "WHERE id = :a"), {"a": head})
    db.commit()

    rep = vl.finalize(db, v)
    assert rep["sent_count"] == 0, rep
    assert len(no_transport) == 0, no_transport
    assert "removed" in rep["skipped"][0]["reason"], rep["skipped"]


def test_the_skip_is_reported_rather_than_vanishing(db, aztec, no_transport):
    """Both checks live in `_why_not_sendable`, not in `picks_for_venue`'s
    WHERE, and that placement is the point: a row that silently disappears
    from Finalize leaves the venue believing it sent something it did not.
    The report names every skip -- the half this feature cannot do
    without."""
    v, g, head, opener = (aztec["venue"], aztec["gig"], aztec["head"],
                          aztec["open"])
    vl.pick(db, v, g, head, slot_id=951)
    vl.pick(db, v, g, opener, slot_id=950)
    db.commit()
    db.execute(text("UPDATE artists SET deleted_at = CURRENT_TIMESTAMP "
                    "WHERE id = :a"), {"a": head})
    db.commit()

    rep = vl.finalize(db, v)
    # One went, one was named. Not "one went and the other was never
    # mentioned".
    assert rep["sent_count"] == 1, rep
    assert rep["skipped_count"] == 1, rep
    named = rep["skipped"][0]
    assert int(named["artist_id"]) == head, named
    assert named["artist_name"], "the skip does not name the act"
    assert named["date"], "the skip does not name the night"


def test_an_invite_inherits_both_checks(db, aztec, no_transport):
    """`invite_to_slot` goes through `finalize` precisely so it cannot
    drift from it, so it has to inherit these two gates for free. A ban is
    the clearer case: the venue said never, and Offer Slot is a one-click
    booking."""
    v, g = aztec["venue"], aztec["gig"]
    from tests.conftest import create_real_table
    create_real_table(db, "venue_artist_bans")
    db.execute(text("""INSERT INTO venue_artist_bans
                          (venue_id, artist_id, banned_by)
                       VALUES (:v, :a, 300)"""),
               {"v": v, "a": aztec["head"]})
    db.commit()
    with pytest.raises(vl.LineupError):
        vl.invite_to_slot(db, v, g, aztec["head"], 951)
    assert len(no_transport) == 0, no_transport


def test_the_date_picker_under_node():
    """Drives tests/js/the_venue_asks_about_several_dates.js.

    The picker's DEFAULTS are the design the owner chose -- published
    nights nobody has been asked about, pre-ticked; already-asked nights
    listed but unticked; drafts listed and un-tickable -- and none of that
    is visible to a Python test. It also pins what the POST carries, since
    posting every night rather than the ticked ones would mail the roster
    about dates the venue deliberately left out.
    """
    import os
    import subprocess
    res = subprocess.run(
        ["node", os.path.join("tests", "js",
                              "the_venue_asks_about_several_dates.js")],
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


def test_the_two_surfaces_function_the_same_under_node():
    """Drives tests/js/the_two_surfaces_function_the_same.js.

    2026-11-22, the owner: *"im fine with lineup tab and gig bubbles both
    having functionality on them... just make sure they function the
    same"*.

    The Line-up tab and the gig bubble's modal show the same act on the
    same night and had drifted in BOTH directions -- the tab knew "Already
    booked" and "your artist", the modal had the chase list, the Ask, the
    Offer Slot, the response ordinal and the profile link, and the same
    gesture was labelled "Un-pick" on one and "Unpick" on the other. The
    decisions now live in `app/static/js/gf-lineup-row.js`.

    That suite feeds one act, in each of its states, to BOTH renderers in
    one jsdom window and compares the output -- which no Python test and
    no source grep can do, because both files would still contain the
    shared module's name either way.
    """
    import os
    import subprocess
    res = subprocess.run(
        ["node", os.path.join("tests", "js",
                              "the_two_surfaces_function_the_same.js")],
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


# ══ inviting: one act, one slot, no round trip ══════════════════════════
#
# 2026-11-21, the last Phase 4 piece. The board could ASK an act whether it
# was free, and could send an offer to an act that had already said yes.
# What it could not do is the thing a hand-booking venue does most: *"I
# want this band on December 1, second slot"*.
#
# The design decision these tests are really pinning: an invite is
# `pick` then `finalize` for ONE act, not a second send path. So the
# expiry, the `hold_status` guard, the Accept/Decline links, the rotation
# on a decline and every notification come from code that already exists.
# A parallel sender would be a second set of all of those, drifting.
#
# And: the availability row is written on the act's behalf, so if the send
# does not happen it has to be deleted again -- left in place it sits on
# the venue's own board as an act that raised a hand and never did.

def test_an_invite_sends_the_offer_and_books_nothing_yet(db, aztec,
                                                         monkeypatch):
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, **k: sent.append(k))
    aid = _nudgeable(db, aztec)

    out = vl.invite_to_slot(db, aztec["venue"], aztec["gig"], aid,
                            aztec["slot_head"])
    assert out["ok"] is True
    assert out["artist_id"] == aid and out["slot_id"] == aztec["slot_head"]
    assert out["expires_at"], out

    # One offer, to that act, about that gig.
    assert len(sent) == 1, sent
    assert sent[0]["gig_id"] == aztec["gig"] and sent[0]["artist_id"] == aid
    assert sent[0]["is_reminder"] is False

    row = db.execute(
        text("SELECT * FROM gig_waitlist WHERE gig_id = :g AND artist_id = :a"),
        {"g": aztec["gig"], "a": aid}).mappings().first()
    # It went through `finalize`, so it is an ordinary hold row now and the
    # existing machinery owns it.
    assert row["source"] == "hold"
    assert row["finalized_at"] and row["offer_token"]
    assert row["picked_slot_id"] == aztec["slot_head"]
    # And NOTHING is booked -- the act has not accepted.
    slot = db.execute(text("SELECT status, artist_id FROM gig_slots WHERE id = :s"),
                      {"s": aztec["slot_head"]}).mappings().first()
    assert slot["status"] == "open" and slot["artist_id"] is None, dict(slot)


def test_an_invite_does_not_finalize_the_same_acts_other_nights(db, aztec,
                                                                monkeypatch):
    """The other half of the filter, and the one the artist filter alone
    does not cover.

    An act can be picked for several nights at once -- that is the normal
    shape of a venue planning a month. Inviting them to ONE of those must
    not also send the offers for the others: the venue has not finished
    deciding, which is the whole reason `pick` sends nothing.
    """
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, **k: sent.append(k))
    aid = _nudgeable(db, aztec)
    # The same act, picked on the OTHER night and not finalized.
    db.execute(text("""INSERT INTO gig_waitlist (gig_id, artist_id, source,
                                                 position)
                       VALUES (:g2, :a, 'availability', 0)"""),
               {"g2": aztec["gig2"], "a": aid})
    db.commit()
    vl.pick(db, aztec["venue"], aztec["gig2"], aid, slot_id=aztec["slot2"])
    db.commit()

    vl.invite_to_slot(db, aztec["venue"], aztec["gig"], aid,
                      aztec["slot_head"])
    assert [s["gig_id"] for s in sent] == [aztec["gig"]], sent
    other = db.execute(
        text("""SELECT source, finalized_at, offer_token FROM gig_waitlist
                 WHERE gig_id = :g AND artist_id = :a"""),
        {"g": aztec["gig2"], "a": aid}).mappings().first()
    assert other["source"] == "availability", dict(other)
    assert other["finalized_at"] is None and other["offer_token"] is None


def test_an_invite_does_not_finalize_the_rest_of_the_calendar(db, aztec,
                                                              monkeypatch):
    """The reason `finalize` grew an `artist_ids` filter.

    Without it an invite would send every pick the venue happens to be
    sitting on -- one button turning into a calendar-wide Finalize nobody
    pressed, which is this feature's single worst failure.
    """
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, **k: sent.append(k))
    # A pick the venue has made and NOT finalized, on the same night.
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["open"],
            slot_id=aztec["slot_open"])
    db.commit()
    aid = _nudgeable(db, aztec)

    vl.invite_to_slot(db, aztec["venue"], aztec["gig"], aid,
                      aztec["slot_head"])
    assert [s["artist_id"] for s in sent] == [aid], sent
    # The other pick is untouched: still a private note.
    other = _rows(db, id=961)[0]
    assert other["source"] == "availability" and other["finalized_at"] is None
    assert other["offer_token"] is None


def test_a_rolled_back_invite_says_so_in_the_journal(db, aztec, monkeypatch,
                                                      caplog):
    """The journal must not end on a pick that does not exist.

    `pick` logs `[LINEUP] ... picked artist=N for gig=N (not sent)` at
    INFO, BEFORE any commit -- honest on the direct Pick endpoint, where
    the caller commits a line later, and a lie on this path, which may
    roll the whole thing back. Reading that line beside the 409 is what
    sent a real investigation of gig 790 hunting a `gig_waitlist` row
    that had never existed (2026-12-06).

    The INFO line cannot move into `pick` without either losing it where
    it IS true or making `pick` commit, so the correction is a WARNING
    here: the journal denies the claim on the next line rather than
    leaving it standing. Asserted on the LOG rather than on a return
    value, because the journal is the artifact that misled.
    """
    import logging
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, **k: None)
    monkeypatch.setattr(vl, "_why_not_sendable",
                        lambda *a, **k: "the slot was re-typed")
    aid = _nudgeable(db, aztec)

    with caplog.at_level(logging.INFO, logger=vl.logger.name):
        with pytest.raises(vl.LineupError):
            vl.invite_to_slot(db, aztec["venue"], aztec["gig"], aid,
                              aztec["slot_head"])

    msgs = [r.getMessage() for r in caplog.records]
    # PRESENCE FIRST: the misleading line is still emitted, so an
    # assertion that the correction follows it is about ordering rather
    # than about one of them having vanished.
    picked = [m for m in msgs if "picked artist=" in m]
    assert picked, f"pick stopped logging at all: {msgs}"
    undone = [m for m in msgs if "ROLLED BACK" in m]
    assert undone, (
        f"the journal still asserts a pick that was rolled back: {msgs}")
    # And it is findable from the line that misled, naming the same ids.
    assert f"artist={aid}" in undone[0], undone[0]
    assert f"gig={aztec['gig']}" in undone[0], undone[0]
    assert "did not persist" in undone[0], undone[0]
    # The correction comes AFTER, or it does not correct anything a
    # reader scrolling forward would see.
    assert msgs.index(undone[0]) > msgs.index(picked[0]), msgs


def test_a_live_offer_that_failed_to_send_is_NOT_called_rolled_back(
        db, aztec, monkeypatch, caplog):
    """The opposite half, and the one that would be dangerous to get
    wrong.

    When `finalize` has already flipped the row to `source='hold'` and
    committed it, `_drop_invite_row`'s guard refuses and the offer is
    LIVE -- the act can accept it. The venue is told not to invite again,
    so the journal has to agree: logging "rolled back" there would send
    the next reader looking for a row that is sitting right there, live,
    which is this bug in the mirror.
    """
    import logging
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, **k: None)
    aid = _nudgeable(db, aztec)

    # Flip the row to a live offer the way `finalize` does, then report
    # the send as failed.
    def _fake_finalize(db_, venue_id, gig_ids=None, artist_ids=None, **k):
        db_.execute(text("""UPDATE gig_waitlist
                               SET source = 'hold', offer_sent = 1,
                                   offer_token = 'tok-live'
                             WHERE gig_id = :g AND artist_id = :a"""),
                    {"g": aztec["gig"], "a": aid})
        db_.commit()
        return {"sent": [], "errors": [{"error": "smtp fell over"}]}
    monkeypatch.setattr(vl, "finalize", _fake_finalize)

    with caplog.at_level(logging.INFO, logger=vl.logger.name):
        with pytest.raises(vl.LineupError) as e:
            vl.invite_to_slot(db, aztec["venue"], aztec["gig"], aid,
                              aztec["slot_head"])
    assert e.value.status == 502, e.value.status

    msgs = [r.getMessage() for r in caplog.records]
    assert not [m for m in msgs if "ROLLED BACK" in m], (
        f"a live offer was logged as rolled back: {msgs}")
    assert [m for m in msgs if "NOT DELIVERED" in m], (
        f"nothing recorded that a live offer failed to send: {msgs}")
    # And the row really did survive, or this test passes for the wrong
    # reason -- it would also pass if the guard had deleted it and no log
    # was written at all.
    left = db.execute(
        text("""SELECT source FROM gig_waitlist
                 WHERE gig_id = :g AND artist_id = :a"""),
        {"g": aztec["gig"], "a": aid}).scalar()
    assert left == "hold", f"the live offer row is gone: {left!r}"


def test_a_refused_invite_leaves_nothing_behind(db, aztec, monkeypatch):
    """The row is written on the act's behalf, so a refusal must undo it.
    Left in place it reads on the venue's own board as an act that marked
    itself available -- the screen asserting something the act never said.

    `_why_not_sendable` is stubbed rather than driven through one of its
    rules, and that is deliberate: this test is about `invite_to_slot`'s
    CLEANUP, and the window it needs is "finalize skipped the row after
    the row existed". Every rule that is easy to stage from outside --
    not live, banned, tombstoned, past -- is ALSO checked by `_reachable`
    before the row is written, so it never reaches this window; and the
    rules that do only fire there (a slot re-typed under the pick, a
    reaffirm pending) cannot be set up without reaching into the middle
    of the call. Stubbing the gate isolates the window and nothing else.

    It used to be driven through the member-availability rule, which did
    fire here and stopped refusing on 2026-12-06 -- the owner made the
    whole of that a soft warning (*"the band is notified and can make a
    decision"*), and losing it as a driver is how this test surfaced.
    """
    import backend.services.gig_hold as gh
    sent = []
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, **k: sent.append(k))
    monkeypatch.setattr(vl, "_why_not_sendable",
                        lambda *a, **k: "the slot was re-typed")
    aid = _nudgeable(db, aztec)

    with pytest.raises(vl.LineupError) as e:
        vl.invite_to_slot(db, aztec["venue"], aztec["gig"], aid,
                          aztec["slot_head"])
    assert e.value.status == 409, e.value.status
    assert "did not go out" in e.value.message, e.value.message
    assert "re-typed" in e.value.message, e.value.message
    assert sent == []
    left = db.execute(
        text("""SELECT COUNT(*) FROM gig_waitlist
                 WHERE gig_id = :g AND artist_id = :a"""),
        {"g": aztec["gig"], "a": aid}).scalar()
    assert left == 0, "a refused invite left the act on the venue's board"


def test_an_offer_that_was_made_is_not_deleted_when_the_email_fails(
        db, aztec, monkeypatch):
    """The opposite case, and the one where cleaning up would be the bug.

    `finalize` commits each offer BEFORE emailing it, precisely so a later
    failure cannot roll back an email already sent. By the time the
    transport throws, the row is a LIVE hold offer with a token: the act's
    own offers banner shows it and `respond_to_hold_offer` will honor it.
    Deleting it would destroy an offer the venue made and the act may
    already be looking at.
    """
    import backend.services.gig_hold as gh

    def _boom(*a, **k):
        raise RuntimeError("smtp is on fire")
    monkeypatch.setattr(gh, "_send_hold_offer_email", _boom)
    aid = _nudgeable(db, aztec)

    with pytest.raises(vl.LineupError) as e:
        vl.invite_to_slot(db, aztec["venue"], aztec["gig"], aid,
                          aztec["slot_head"])
    # And the venue is told THAT, not "it did not go out".
    assert "created but sending it failed" in e.value.message, e.value.message
    assert "do not invite them again" in e.value.message, e.value.message

    row = db.execute(
        text("""SELECT source, offer_token, finalized_at FROM gig_waitlist
                 WHERE gig_id = :g AND artist_id = :a"""),
        {"g": aztec["gig"], "a": aid}).mappings().first()
    assert row, "a live offer was deleted because its email failed"
    assert row["source"] == "hold" and row["offer_token"], dict(row)


def test_a_slot_taken_in_the_meantime_is_refused_by_name(db, aztec,
                                                          monkeypatch):
    """The invite names a slot, so a slot that filled behind the venue's
    back has to be refused by name rather than quietly redirected to
    whichever other slot the act happens to fit -- that would book them
    into a set the venue did not choose.

    A third Full Band slot exists here on purpose: without it the act
    matches nothing and `_reachable` refuses first, which is a different
    (earlier, coarser) answer.
    """
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, **k: sent.append(k))
    db.execute(text("""INSERT INTO gig_slots (id, gig_id, slot_number,
                              start_time, end_time, pay, status, artist_type,
                              band_formats, styles)
                       VALUES (953, 900, 3, '23:00', '23:59', 200, 'open',
                               'Live Band', 'Full Band', 'Rock')"""))
    db.execute(text("""UPDATE gig_slots SET status = 'booked', artist_id = 310
                        WHERE id = :s"""), {"s": aztec["slot_head"]})
    db.commit()
    aid = _nudgeable(db, aztec)
    with pytest.raises(vl.LineupError) as e:
        vl.invite_to_slot(db, aztec["venue"], aztec["gig"], aid,
                          aztec["slot_head"])
    assert "that slot is not open" in e.value.message.lower(), e.value.message
    assert sent == [], "it sent an offer for a slot it was not asked about"
    left = db.execute(
        text("""SELECT COUNT(*) FROM gig_waitlist
                 WHERE gig_id = :g AND artist_id = :a"""),
        {"g": aztec["gig"], "a": aid}).scalar()
    assert left == 0, left


def test_an_invite_needs_a_named_slot(db, aztec, monkeypatch):
    """`pick` resolves an omitted slot when exactly one matches, which is a
    convenience on a decision already made. Here the whole gesture IS the
    slot, and guessing it would book an act into a set nobody chose."""
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, **k: sent.append(k))
    aid = _nudgeable(db, aztec)
    for bad in (None, 0, ""):
        with pytest.raises(vl.LineupError) as e:
            vl.invite_to_slot(db, aztec["venue"], aztec["gig"], aid, bad)
        assert "which slot" in e.value.message.lower(), e.value.message
    assert sent == []
    left = db.execute(
        text("""SELECT COUNT(*) FROM gig_waitlist
                 WHERE gig_id = :g AND artist_id = :a"""),
        {"g": aztec["gig"], "a": aid}).scalar()
    assert left == 0, "a refused invite still wrote a row"


def test_an_invite_cannot_offer_a_slot_the_act_does_not_fit(db, aztec,
                                                            monkeypatch):
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, **k: sent.append(k))
    # A Full Band act, offered the Duo/Trio opener slot.
    aid = _nudgeable(db, aztec)
    with pytest.raises(vl.LineupError):
        vl.invite_to_slot(db, aztec["venue"], aztec["gig"], aid,
                          aztec["slot_open"])
    assert sent == []


def test_an_invite_cannot_take_a_slot_another_act_is_picked_for(db, aztec,
                                                                monkeypatch):
    """Two acts on one slot would both finalize, and the second would be
    offered a set the first had taken -- an offer the platform cannot
    honor."""
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, **k: sent.append(k))
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    aid = _nudgeable(db, aztec)
    with pytest.raises(vl.LineupError) as e:
        vl.invite_to_slot(db, aztec["venue"], aztec["gig"], aid,
                          aztec["slot_head"])
    assert "already picked" in e.value.message.lower(), e.value.message
    assert sent == []


def test_an_act_already_on_the_board_is_not_invited_twice(db, aztec,
                                                          monkeypatch):
    """`gig_waitlist` is `UNIQUE(gig_id, artist_id)` -- the owner's own
    decision, one slot per act per night. An act that already answered is
    a Pick, not an invite, and the venue is told which screen to use."""
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, **k: sent.append(k))
    with pytest.raises(vl.LineupError) as e:
        vl.invite_to_slot(db, aztec["venue"], aztec["gig"], aztec["head"],
                          aztec["slot_head"])
    assert e.value.status == 409
    assert sent == []
    # And their own row is untouched.
    assert _rows(db, id=960)[0]["source"] == "availability"


def test_an_invite_is_scoped_exactly_like_the_nudge(db, aztec, monkeypatch):
    """Both reach out to one act about one night, so both answer the same
    questions through `_reachable`. An invite is the STRONGER gesture --
    an offer the act can accept -- so widening its reach beyond the
    nudge's would be the wrong way round.
    """
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, **k: sent.append(k))

    # Not on the preferred roster at all.
    db.execute(text("""INSERT INTO artists (id, user_id, name, city, state,
                                            artist_type, band_formats, styles)
                       VALUES (340, 303, 'A Stranger', 'Shawnee', 'OK',
                               'Live Band', 'Full Band', 'Rock')"""))
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.invite_to_slot(db, aztec["venue"], aztec["gig"], 340,
                          aztec["slot_head"])
    assert "preferred list" in e.value.message, e.value.message

    # Banned.
    banned = _nudgeable(db, aztec, artist_id=341, name="Banned Act")
    db.execute(text("""INSERT INTO venue_artist_bans (venue_id, artist_id, reason)
                       VALUES (:v, :a, 'no')"""),
               {"v": aztec["venue"], "a": banned})
    db.commit()
    with pytest.raises(vl.LineupError):
        vl.invite_to_slot(db, aztec["venue"], aztec["gig"], banned,
                          aztec["slot_head"])

    assert sent == []
    left = db.execute(
        text("SELECT COUNT(*) FROM gig_waitlist WHERE artist_id IN (340, :b)"),
        {"b": banned}).scalar()
    assert left == 0, left


def test_a_draft_cannot_be_invited_to(db, aztec, monkeypatch):
    """The same refusal as the nudge, and the sentence names what the
    venue was trying to do rather than one generic phrasing for both."""
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, **k: sent.append(k))
    aid = _nudgeable(db, aztec)
    db.execute(text("UPDATE gigs SET is_draft = 1 WHERE id = :g"),
               {"g": aztec["gig"]})
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.invite_to_slot(db, aztec["venue"], aztec["gig"], aid,
                          aztec["slot_head"])
    assert "draft" in e.value.message.lower(), e.value.message
    assert "invite them" in e.value.message, e.value.message
    assert sent == []


def test_a_past_or_cancelled_date_cannot_be_invited_to(db, aztec,
                                                       monkeypatch):
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, **k: sent.append(k))
    aid = _nudgeable(db, aztec)
    db.execute(text("UPDATE gigs SET status = 'cancelled' WHERE id = :g"),
               {"g": aztec["gig"]})
    db.commit()
    with pytest.raises(vl.LineupError):
        vl.invite_to_slot(db, aztec["venue"], aztec["gig"], aid,
                          aztec["slot_head"])
    db.execute(text("""UPDATE gigs SET status = 'open', date = '2020-01-01'
                        WHERE id = :g"""), {"g": aztec["gig"]})
    db.commit()
    with pytest.raises(vl.LineupError):
        vl.invite_to_slot(db, aztec["venue"], aztec["gig"], aid,
                          aztec["slot_head"])
    assert sent == []


def test_another_venues_date_cannot_be_invited_to(db, aztec, monkeypatch):
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, **k: sent.append(k))
    aid = _nudgeable(db, aztec)
    db.execute(text("""INSERT INTO venues (id, user_id, venue_name, city, state)
                       VALUES (904, 300, 'Not Theirs', 'Tulsa', 'OK')"""))
    db.commit()
    with pytest.raises(vl.LineupError) as e:
        vl.invite_to_slot(db, 904, aztec["gig"], aid, aztec["slot_head"])
    assert e.value.status == 403
    assert sent == []


def test_a_suspended_venue_cannot_invite(db, aztec, monkeypatch):
    """Stronger than the nudge's version of this: an accepted invite is a
    booking the venue is charged for, which is `post_finalize`'s own
    obligation."""
    from fastapi import HTTPException
    from backend.routes.venue_lineup import post_invite
    sent = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, **k: sent.append(k))
    aid = _nudgeable(db, aztec)
    db.execute(text("""UPDATE venues
                          SET payment_status = 'suspended',
                              payment_suspension_reason = 'Payment failed: x'
                        WHERE id = :v"""), {"v": aztec["venue"]})
    db.commit()
    with pytest.raises(HTTPException):
        post_invite(aztec["venue"],
                    {"gig_id": aztec["gig"], "artist_id": aid,
                     "slot_id": aztec["slot_head"]},
                    user=types.SimpleNamespace(id=300), db=db)
    assert sent == []


def test_the_invite_endpoint_requires_all_three_ids(db, aztec):
    from fastapi import HTTPException
    from backend.routes.venue_lineup import post_invite
    me = types.SimpleNamespace(id=300)
    for payload in ({"artist_id": 1, "slot_id": 1},
                    {"gig_id": 1, "slot_id": 1},
                    {"gig_id": 1, "artist_id": 1}):
        with pytest.raises(HTTPException) as e:
            post_invite(aztec["venue"], payload, user=me, db=db)
        assert e.value.status_code == 400, e.value.status_code


def test_an_invited_act_drops_off_the_chase_list(db, aztec, monkeypatch):
    """They are no longer waiting on anything -- they are holding an offer.
    Leaving them on the list is how a venue invites the same act twice."""
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email", lambda db, **k: None)
    aid = _nudgeable(db, aztec)
    assert aid in [a["artist_id"]
                   for a in vl.awaiting_reply(db, aztec["venue"], aztec["gig"])]
    vl.invite_to_slot(db, aztec["venue"], aztec["gig"], aid,
                      aztec["slot_head"])
    assert aid not in [a["artist_id"]
                       for a in vl.awaiting_reply(db, aztec["venue"],
                                                  aztec["gig"])]


def test_an_invited_act_can_accept_through_the_ordinary_door(db, aztec,
                                                             monkeypatch):
    """The whole reason an invite is pick-then-finalize: the offer it sends
    is an ORDINARY hold offer, so `respond_to_hold_offer` books it with no
    knowledge that a venue invited rather than picked."""
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_send_hold_offer_email", lambda db, **k: None)
    aid = _nudgeable(db, aztec)
    # The accept door's own gate, unrelated to the invite: without an
    # onboarded payout account the booking would land and the transfer
    # would never happen, so it refuses. Satisfied here so the test is
    # about the invite.
    from tests.conftest import create_real_table
    create_real_table(db, "entity_payment_settings", "venue_tax_settings")
    db.execute(text("""INSERT INTO entity_payment_settings
                          (entity_type, entity_id,
                           stripe_connect_onboarding_complete)
                       VALUES ('artist', :a, 1)"""), {"a": aid})
    db.commit()
    vl.invite_to_slot(db, aztec["venue"], aztec["gig"], aid,
                      aztec["slot_head"])
    tok = db.execute(
        text("""SELECT offer_token FROM gig_waitlist
                 WHERE gig_id = :g AND artist_id = :a"""),
        {"g": aztec["gig"], "a": aid}).scalar()
    assert tok, "the invite sent no token"
    res = gh.respond_to_hold_offer(db, tok, "accept",
                                   slot_id=aztec["slot_head"])
    assert res.get("ok") is True, res
    db.commit()
    slot = db.execute(
        text("SELECT status, artist_id FROM gig_slots WHERE id = :s"),
        {"s": aztec["slot_head"]}).mappings().first()
    assert slot["artist_id"] == aid, dict(slot)
    assert slot["status"] != "open", dict(slot)


def test_each_slot_carries_its_own_line_and_its_own_lineup(db, aztec,
                                                           no_transport):
    """2026-11-22, the owner: *"it shows the two slots and times then for
    lineup shows slot 1 only. lets make this more useful and show each
    together, slot time with lineup, then next line slot 2 with its
    lineup"*.

    The old shape listed every matching slot in ONE Time row and put a
    single line-up underneath it, from `email_lineup_vars` -- which
    answers for the gig, not for a slot. On a night whose 7pm set wants a
    duo and whose 9:30 wants a full band, that is the one thing the act
    needs to know and the one thing it did not say.

    Driven with an act that matches BOTH slots, because an act matching
    one cannot tell a merged row from a per-slot row.
    """
    import re
    aid = _nudgeable(db, aztec, artist_id=350, name="Plays Anything",
                     band_formats="Solo,Duo,Trio,Full Band")
    db.execute(text("UPDATE gig_slots SET pay = 150 WHERE id = :s"),
               {"s": aztec["slot_open"]})
    db.execute(text("UPDATE gig_slots SET pay = 425 WHERE id = :s"),
               {"s": aztec["slot_head"]})
    db.commit()
    vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    rows = no_transport[0]["vars"]["slots_table_rows"]

    # TWO ROWS PER SLOT since 2026-12-02 -- the slot's time and line-up,
    # then its pay on its own line (the owner: *"the TBD is stuck at the
    # end of the lineup, it should be its own line Pay TBD"*). The pay
    # row sits directly under the slot it belongs to, which is what keeps
    # a two-slot night readable, so each slot is tested as its PAIR.
    cells = re.findall(r"<tr>.*?</tr>", rows, re.S)
    assert len(cells) == 4, rows
    assert [c for c in cells if ">Pay<" in c].__len__() == 2, (
        "each slot should carry exactly one Pay row: %s" % rows)

    def _text(c):
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c)).strip()

    # Slot row + the pay row immediately after it, read as one unit.
    first = _text(cells[0]) + " " + _text(cells[1])
    second = _text(cells[2]) + " " + _text(cells[3])
    assert ">Pay<" in cells[1] and ">Pay<" in cells[3], (
        "the pay row is not directly under its own slot, so a two-slot "
        "night reads as a block of times then a block of figures: %s" % rows)
    # Each row names its slot, its time, its line-up and its figure, and
    # the two do not borrow from each other.
    assert "Slot 1" in first and "Slot 2" in second, (first, second)
    assert "8:00 PM" in first and "Duo" in first and "$150.00" in first, first
    assert "9:30 PM" in second and "Full Band" in second \
        and "$425.00" in second, second
    assert "Full Band" not in first, (
        "slot 1 is showing slot 2's line-up, which is the bug")
    assert "$425" not in first and "$150" not in second, (first, second)


def test_the_slot_table_is_not_escaped_into_the_email(db, aztec,
                                                      no_transport):
    """A PRE-EXISTING bug this change surfaced.

    `gig_hold._render` HTML-escapes every variable whose key does not end
    in `_html` / `_url` / `_href`. `slots_table_rows` is a block of `<tr>`s
    composed in Python, so it was escaped -- and `hold_offer_artist` has
    used that same variable since it shipped, which means every multi-slot
    hold offer mailed a literal `&lt;tr&gt;&lt;td ...` block where the
    slot table belonged.

    Fixed with an explicit key allowlist rather than a `_rows` suffix,
    because this list is the opt-out from the escaping that exists to stop
    an artist named `<img src=x onerror=...>` rendering live in a venue's
    inbox -- so the other half of this test matters as much as the first.
    """
    from backend.services.gig_hold import _render
    aid = _nudgeable(db, aztec, artist_id=351, name="Rows Act")
    vl.send_availability_nudge(db, aztec["venue"], aztec["gig"], aid)
    v = no_transport[0]["vars"]
    out = _render("<table>{{slots_table_rows}}</table>", v)
    assert "&lt;tr" not in out, out[:200]
    assert "<tr>" in out, out[:200]

    # And a NAME is still escaped. Same renderer, same call.
    nasty = _render("<p>{{artist_name}}</p>",
                    {"artist_name": '<img src=x onerror=alert(1)>'})
    assert "&lt;img" in nasty, nasty
    assert "<img" not in nasty, nasty


def test_the_publish_button_confirms_the_same_way_under_node():
    """Drives tests/js/the_publish_button_confirms_the_same_way.js.

    2026-11-23, the owner: *"clicking the button 'Publish & Ask About
    This Date', brings up a confirmation modal...Make sure the 'Publish
    This Gig' button at the bottom of modal brings up the same
    confirmation modal."*

    And, in the same message: *"after publishing gig, the user needs to
    now that publishing sends an email to all of their preferred
    artists...so i think we have this backwards."* It does not send one
    -- `process_open_gig_notifications` and `process_radius_blast` both
    carry `booking_mode.not_venue_books_sql`, so publishing at a
    hand-booking venue mails nobody, which is exactly why the ask
    exists. Nothing was backwards in the code; the screen had simply
    never said which button sends mail.

    Both buttons now open the one dialog (identity, not a lookalike),
    and it separates the two consequences: publishing makes the date
    VISIBLE, and the ticks are the only email.
    """
    import os
    import subprocess
    res = subprocess.run(
        ["node", os.path.join("tests", "js",
                              "the_publish_button_confirms_the_same_way.js")],
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout
    assert "ALL PASS" in res.stdout, res.stdout


def test_the_modal_asks_in_place_under_node():
    """Drives tests/js/the_modal_asks_in_place.js.

    2026-11-23, the owner, on the two buttons that panel used to carry:
    *"draft gig gig modal, Find artists to add / My Artists, these
    buttons arent doing what i want. they remove user from this page and
    dont think they can choose artists to notify...lets rethink these
    buttons"*

    Both complaints were right, and on a DRAFT they compounded: every
    per-act Ask and Offer there is refused on a draft, so those two were
    the only live controls on the one screen that could not ask anybody
    -- its entire offer was a way out of itself.

    The panel now carries the gesture: pick who to email, and on a draft
    publish as part of the same step (`ask_dates` refuses a draft, and is
    right to). The jsdom suite drives the real handler against a stubbed
    transport and asserts the two calls, their ORDER, that only ticked
    acts are sent, and that the modal stays open.

    It found two bugs that no source reading would have: the status
    report was written before the repaint that replaces the element it
    was written into, and `say` captured that element once instead of
    resolving it per call -- so a successful ask reported nothing at all.
    """
    import os
    import subprocess
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "the_modal_asks_in_place.js")],
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout
    assert "ALL PASS" in res.stdout, res.stdout


def test_the_send_offers_dialog_says_what_it_does_under_node():
    """Drives tests/js/the_send_offers_dialog_says_what_it_does.js.

    2026-11-23, the owner, on "Send Offers for This Night": *"what's
    this for? Is this the nudge button we talked about? It should have
    the same functionality as other modal that shows all preferred
    artists, and show any results next to their name (No Reply) or
    (Marked as Available), etc... this text doesn't say what this is
    for. i guess this let's the artist have the date if they respond?
    don't like that."*

    The fear came from a confirmation that never said what happens when
    an act does NOT accept. An act can only accept the slot this venue
    picked it for (`pick` refuses a second act on one slot), and a
    decline offers the slot to nobody: `send_next_hold_offer` filters
    `source = 'hold'`, and the acts that were not picked are still
    `source = 'availability'`. Both are copy now, and the suite fails if
    either sentence goes missing.

    Also the window selector (*"24 hours is too fast. the user might be
    ok with 2 weeks!"*), defaulting to a week and capped per night so an
    offer cannot still be open after the show.
    """
    import os
    import subprocess
    res = subprocess.run(
        ["node", os.path.join("tests", "js",
                              "the_send_offers_dialog_says_what_it_does.js")],
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout
    assert "ALL PASS" in res.stdout, res.stdout


def test_the_dialogs_work_against_the_real_modal_layer_under_node():
    """Drives tests/js/the_dialogs_work_against_the_real_modal_layer.js.

    2026-11-24, the owner: *"well you keep finding issues, so go again,
    do another deep dive, think about it differently, click every
    possible path, go through it."*

    The blind spot every other dialog suite shares: they all install a
    `showConfirm` STUB, so the options these dialogs pass -- an
    HTMLElement `content`, an overriding `buttons` array, `tone: ''` --
    had never been handed to the module that has to honor them, and
    neither had that module's own dismiss paths.

    Reading `_buildModal` found the bug this suite pins: the X and
    Escape run NO button handler. Both go straight to `_closeOne`, which
    calls `opts.onClose` and nothing else -- so a dialog resolving its
    Promise from a button's `onClick` closed with that promise PENDING,
    and the `await` in `_gmAskArtists`, `_gmSendNight` and
    `_wirePublishOneGig` never continued. Invisible, because not sending
    is also what cancelling does.

    Also pins that Select All does not close the modal, that a disabled
    row cannot be ticked by clicking its label, that the window selector
    is read at confirm time, and that an older cached `gf-lineup-row.js`
    degrades to blank rather than printing "undefined" at a venue.
    """
    import os
    import subprocess
    res = subprocess.run(
        ["node", os.path.join("tests", "js",
                              "the_dialogs_work_against_the_real_modal_layer.js")],
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout
    assert "ALL PASS" in res.stdout, res.stdout


def test_the_offer_window_is_one_list_under_node():
    """Drives tests/js/the_offer_window_is_one_list.js.

    The offer-window choices live in `venue_lineup` and in
    `gf-lineup-row.js`, and drift between them is not cosmetic: the
    route validates against the Python bounds, so a choice only the
    dialog knows about is a 400 the venue cannot act on, and a Python
    bound the dialog does not know about is a setting it can never
    reach. The same guard the taxonomy lists have.
    """
    import os
    import subprocess
    res = subprocess.run(
        ["node", os.path.join("tests", "js",
                              "the_offer_window_is_one_list.js")],
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout
    assert "ALL PASS" in res.stdout, res.stdout


def test_the_ask_dialog_shows_everyone_under_node():
    """Drives tests/js/the_ask_dialog_shows_everyone.js.

    2026-11-23, the owner, after asking what the "Publish this date and
    ask?" dialog lists: *"ideally user can see everyone here, and pick
    and choose who to send to, or click Select All, that should be the
    default"*, then approving all three answers -- the Select All /
    Select None toggle with a live count, a scroll window of about ten
    rows, and *"Show the non-matching acts, greyed and unticked, with
    the reason... instead of omitting them."*

    The third was the behavior change. The dialog was handed an
    ALREADY-FILTERED list, so an act that did not fit the night or had
    been asked yesterday was simply absent -- indistinguishable, from
    the venue's side, from not being on its preferred list at all. The
    filtering moved into the dialog, which also made it the single
    place that knows the rule: the bottom Publish button used to build
    its own argument and had to agree with `_askableNow` by hand.

    Driven through `window.gfAskArtistsDialog`, the exported contract
    BOTH buttons use, so what is asserted is the thing they share.
    """
    import os
    import subprocess
    res = subprocess.run(
        ["node", os.path.join("tests", "js",
                              "the_ask_dialog_shows_everyone.js")],
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout
    assert "ALL PASS" in res.stdout, res.stdout


def test_the_invite_door_is_wired_under_node():
    """Drives tests/js/the_invite_door_is_wired.js.

    2026-11-23, the owner: *"these buttons not working in venue edit gig
    modal"* -- the two "go and add some artists" buttons on the gig
    modal's roster panel.

    Both handlers were written at column 0 but sat INSIDE
    `_awaitingBlock`, after its empty-chase-list `return`. The function
    declaration beside them hoisted, so the buttons rendered perfectly;
    the two `window.` assignments are statements, so on that path they
    never ran and both `onclick` attributes pointed at `undefined`. The
    empty chase list is the state the door exists FOR.

    Invisible to every check this repo had: the file contains every name
    it is supposed to contain, so grep, source-text tests and reading all
    agree it is correct. Only the runtime disagrees -- hence a jsdom
    suite that loads the real module and asks what is actually on
    `window` before anything renders, over EVERY column-0 assignment in
    the file rather than only the two that broke.
    """
    import os
    import subprocess
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "the_invite_door_is_wired.js")],
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


# ── where the venue is told the window was shortened ─────────────────────
#
# 2026-12-01, the owner, on the Line-up tab's Finalize dialog: *"the popup
# that comes up has text 'Shortened to fit — an offer cannot still be open
# after the night it is about.', not sure why this is here but the wording
# is strange, probably just remove it"*.
#
# It was unconditional, and on THAT bar it could only ever be wrong. The
# dialog finalizes MANY nights at once, so unlike the gig modal's own
# selector it narrows nothing in advance -- there is no single night to
# narrow against. It offers every choice, the server clamps per night, and
# the report AFTER the send names the result per act and per night. So the
# note announced an adjustment that had not happened, on a selector that
# had not been narrowed.
#
# These three assertions are one rule in three parts: the pre-send note
# belongs only where something really was narrowed, and the per-row report
# is what replaces it -- so removing that report later would leave the
# venue with no indication at all.

def _js(name):
    import pathlib
    return pathlib.Path(__file__).resolve().parents[1].joinpath(
        "app/static/js", name).read_text()


def test_the_finalize_bar_carries_no_cap_note():
    """It narrows nothing, so a note saying it did is noise at best and
    wrong at worst."""
    js = _js("venue-lineup.js")
    assert "sendWindowCapNote" not in js, (
        "the Line-up Finalize dialog claims the window was shortened, on "
        "a selector that offers every choice for many nights at once")


def test_the_per_night_dialog_still_carries_it_behind_the_flag():
    """The one surface where it is true: `gig-modal.js` knows the single
    night, narrows the choices to what fits, and says so only then."""
    js = _js("gig-modal.js")
    assert "sendWindowCapNote" in js, (
        "the per-night dialog no longer tells the venue its choices were "
        "narrowed")
    i = js.index("sendWindowCapNote")
    before = js[max(0, i - 400):i]
    assert "opts.capped" in before, (
        "the note is no longer guarded by the capped flag, so it shows on "
        "a distant night where nothing was narrowed")


def test_the_post_send_report_still_names_the_shortened_nights():
    """What the removed note is replaced BY, and the reason removing it is
    safe. Per act and per night, at the moment it is true."""
    js = _js("venue-lineup.js")
    assert "window_capped_by_date" in js, (
        "nothing tells the venue a window was shortened any more -- the "
        "pre-send note was removed on the understanding that this line "
        "survives")
    i = js.index("window_capped_by_date")
    region = js[i:i + 400]
    assert "offerWindowText" in region, (
        "the report no longer says how long they actually got")
    assert "too close for longer" in region, (
        "the report no longer says WHY it was shortened")


def test_the_server_still_reports_the_cap_per_row(db, aztec, no_mail):
    """And the flag the report reads is really set, so the three source
    assertions above cannot pass over a field nothing populates."""
    _move_gig(db, aztec["gig"], aztec["venue"], 3)
    vl.pick(db, aztec["venue"], aztec["gig"], aztec["head"],
            slot_id=aztec["slot_head"])
    db.commit()
    rep = vl.finalize(db, aztec["venue"], window_hours=336)
    row = rep["sent"][0]
    assert row["window_capped_by_date"] is True
    assert row["window_hours"] == 72
    assert row.get("artist_name") and row.get("date"), (
        "the report line names the act and the night, so both have to be "
        "in the row")
