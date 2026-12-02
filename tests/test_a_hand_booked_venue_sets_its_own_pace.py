"""A venue that curates its own calendar is not told how often to book.

2026-12-02, the owner. Test Artist New pressed Book on an Aztec night,
the contract modal opened, the act signed it, and then:

  *"red error message at bottom shows: 'This venue requires more than 90
  days between performances. You have a gig before this one on Dec 05,
  2026. Gigs must be at least 89 more days apart.' ... Not sure why this
  error happens at all, since we don't let the artist book a gig at all
  if they are within their frequency limit. But, in this particular
  case, the venue curates own calendar so frequency limits don't
  apply"*

`POST /api/gigs/780/book-with-contract` -> 403. The Aztec is
`booking_mode = 'venue_books'` with `artist_frequency_days = 90`, the
act was booked on Dec 5, and the venue had hand-picked and SENT them an
offer for Dec 3.

WHAT THE LIMIT IS FOR. It stops an artist self-booking the same room
every week -- which is why every gate that enforces it already waives it
for a BLAST token: a booking the venue invited is a booking the venue
chose. At a `venue_books` venue the venue chooses every single one. The
act cannot self-book at all (`block_direct_booking` 409s all three
doors), the automatic blasts and the 6am digest are gated off by
`not_venue_books_sql`, and the only route onto the calendar is an offer
the venue picked and pressed Send on. So the rule had nothing left to
protect against, and the night it refused was the venue's own choice.

FIVE PLACES ASKED, so five places had to stop asking: three gates in
`routes/gigs.py` (`_run_prebooking_checks`, which both `book_gig` and
`book_with_contract` run; `book_gig`'s OWN second copy; `book_slot`),
the hold-accept gate in `gig_hold.respond_to_hold_offer`, and the gig
modal's pre-check -- which is the one the owner's second question is
about. A server that refuses what the UI offers is a dead button; a UI
that hides what the server allows is worse. Both now call
`booking_mode.frequency_waived`, so they cannot disagree.

NOT WAIVED: a rotation hold at an `artist_books` venue. Those offers are
automatic -- the venue set 90 days and nobody overrode it for that
night -- so the limit is still doing its job there.
"""
import datetime as _dtm

import pytest
from sqlalchemy import text

from backend.services import booking_mode as bm

SOON = (_dtm.date.today() + _dtm.timedelta(days=30)).isoformat()
NEXT = (_dtm.date.today() + _dtm.timedelta(days=32)).isoformat()


@pytest.fixture
def rooms(db):
    """Two venues with a 90-day limit: one hand-booked, one not.

    The act already holds a booked slot two days from the night it is
    about to be offered at each, so the limit bites in both unless
    something waives it.
    """
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (1100,'V','A','v1100@t.test','h'),
               (1101,'V','B','v1101@t.test','h'),
               (1102,'A','O','a1100@t.test','h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, timezone,
                            artist_frequency_days, booking_mode, is_live)
        VALUES (1100,1100,'The Aztec','Shawnee','KS','America/Chicago',
                90,'venue_books',1),
               (1101,1101,'Open Room','Shawnee','KS','America/Chicago',
                90,'artist_books',1)"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles)
        VALUES (1110,1102,'Test Act','Shawnee','KS','Live Band',
                'Full Band','Rock')"""))
    for vid, held, offered in ((1100, 1200, 1201), (1101, 1300, 1301)):
        # The night already held...
        db.execute(text("""
            INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                              status, artist_type, is_multi_slot, is_draft,
                              title)
            VALUES (:g,:v,:d,'19:00','22:00',300,'booked','Live Band',
                    1,0,'Held')"""), {"g": held, "v": vid, "d": SOON})
        db.execute(text("""
            INSERT INTO gig_slots (id, gig_id, slot_number, start_time,
                                   end_time, pay, status, artist_type,
                                   artist_id)
            VALUES (:s,:g,1,'19:00','22:00',300,'booked','Live Band',
                    1110)"""), {"s": held * 10, "g": held})
        # ...and the one being offered, two days later.
        db.execute(text("""
            INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                              status, artist_type, is_multi_slot, is_draft,
                              title)
            VALUES (:g,:v,:d,'19:00','22:00',300,'open','Live Band',
                    1,0,'Offered')"""), {"g": offered, "v": vid, "d": NEXT})
        db.execute(text("""
            INSERT INTO gig_slots (id, gig_id, slot_number, start_time,
                                   end_time, pay, status, artist_type)
            VALUES (:s,:g,1,'19:00','22:00',300,'open','Live Band')"""),
            {"s": offered * 10, "g": offered})
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status)
        VALUES (1100,1110,'approved'), (1101,1110,'approved')"""))
    db.commit()
    return {"hand": 1100, "open": 1101, "artist": 1110,
            "hand_gig": 1201, "open_gig": 1301}


# ── the decision, named once ────────────────────────────────────────────

def test_a_hand_booked_venue_waives_its_limit(db, rooms):
    assert bm.frequency_waived(db, rooms["hand"]) is True


def test_an_artist_booked_venue_keeps_it(db, rooms):
    assert bm.frequency_waived(db, rooms["open"]) is False


def test_the_waiver_follows_the_mode_not_the_venue(db, rooms):
    """Scoped to the MODE, which is the owner's own reason -- *"curates
    own calendar"* is what `venue_books` means. A venue switching back
    gets its limit back with no further change."""
    db.execute(text("UPDATE venues SET booking_mode='artist_books' "
                    "WHERE id=:v"), {"v": rooms["hand"]})
    db.commit()
    assert bm.frequency_waived(db, rooms["hand"]) is False


def test_an_unreadable_mode_keeps_the_limit(db, rooms, monkeypatch):
    """It falls CLOSED, unlike its blocking siblings. `block_if_suspended`
    falls open on a lookup error because it REFUSES things; this one
    waives, so the safe direction is the opposite one -- a database hiccup
    must not quietly switch off a venue's booking rule."""
    def _boom(*a, **k):
        raise RuntimeError("no mode")
    monkeypatch.setattr(bm, "venue_books", _boom)
    assert bm.frequency_waived(db, rooms["hand"]) is False


# ── the gate that actually 403'd ────────────────────────────────────────

def _prebook(db, rooms, venue_key, gig_key):
    from backend.routes.gigs import _run_prebooking_checks
    gig_id = rooms[gig_key]
    date = db.execute(text("SELECT date FROM gigs WHERE id=:g"),
                      {"g": gig_id}).scalar()
    return _run_prebooking_checks(db, gig_id, rooms["artist"],
                                  rooms[venue_key], str(date)[:10])


def test_the_hand_booked_night_clears_the_frequency_gate(db, rooms):
    """The exact shape of the report: a second night two days from one
    the act already holds, at a venue with a 90-day rule.

    Asserted as "not THIS error", not as "no error at all".
    `_run_prebooking_checks` runs several more gates after the frequency
    one -- W-9, Stripe onboarding, the waitlist lock -- and this act has
    no payout account, so a bare `must not raise` would be testing
    Stripe onboarding and reporting it as frequency. Precision here is
    the difference between a test of the fix and a test of the fixture.
    """
    from fastapi import HTTPException
    try:
        _prebook(db, rooms, "hand", "hand_gig")
    except HTTPException as e:
        assert "days between performances" not in str(e.detail), (
            "the hand-booked venue is still enforcing its frequency "
            "limit: %s" % e.detail)


def test_the_open_room_still_refuses(db, rooms):
    """The guard against waiving it everywhere. Without this the test
    above passes against a helper that returns True unconditionally."""
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        _prebook(db, rooms, "open", "open_gig")
    assert e.value.status_code == 403
    assert "days between performances" in str(e.value.detail)


# ── and the other three doors ───────────────────────────────────────────

def test_every_gate_asks_the_same_helper(db):
    """Five places enforced this rule and all five had to stop. A gate
    left behind is the whole bug again on whichever door it guards --
    and the reason the owner hit it at CONTRACT SIGNING is that it is
    the last of them.
    """
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[1]
    src = {
        "routes/gigs.py": (root / "backend/routes/gigs.py").read_text(),
        "services/gig_hold.py": (root / "backend/services/gig_hold.py").read_text(),
        "routes/gig_modal.py": (root / "backend/routes/gig_modal.py").read_text(),
    }
    # Comments quote the rule and the error, so strip them before
    # counting -- the comments-are-not-code trap (CLAUDE.md).
    def _bare(t):
        return re.sub(r"#[^\n]*", "", t)
    calls = {k: _bare(v).count("frequency_waived(") for k, v in src.items()}
    assert calls["routes/gigs.py"] >= 3, (
        "gigs.py has three gates -- _run_prebooking_checks, book_gig's "
        "own copy and book_slot -- and %d consult the waiver" % calls["routes/gigs.py"])
    assert calls["services/gig_hold.py"] >= 1, (
        "the hold-accept gate is the one a line-up offer goes through")
    assert calls["routes/gig_modal.py"] >= 1, (
        "the modal pre-check must ask the same question, or the UI and "
        "the server disagree in whichever direction is left over")


def test_the_modal_stops_warning_about_it(db, rooms):
    """The owner's second question. A server that refuses what the UI
    offers is a dead button; a UI that warns about a rule the server no
    longer applies is the same fault inverted."""
    import types
    from backend.routes.gig_modal import get_gig_modal_data

    class Req:
        headers = {}
        client = types.SimpleNamespace(host="127.0.0.1")
        url = types.SimpleNamespace(path="/x")
        query_params = {"viewer_type": "artist", "viewer_id": "1110"}

    out = get_gig_modal_data(rooms["hand_gig"], Req(),
                             user=types.SimpleNamespace(id=1102), db=db)
    assert out.get("freq_check") is None, out.get("freq_check")

    out2 = get_gig_modal_data(rooms["open_gig"], Req(),
                              user=types.SimpleNamespace(id=1102), db=db)
    assert out2.get("freq_check") is not None, (
        "the artist-books venue's modal stopped warning too; the waiver "
        "is not scoped to the mode")
