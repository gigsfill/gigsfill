"""An artist's calendar only shows nights they could get to.

2026-12-03, the owner: *"Aztec shouldn't show up on Fridays Past
calendar because it's 1300 miles away. it should only appear when they
search for gigs in that area, like we have it for everyone on the site
now."* Told that no such rule existed: *"yes start with distance filter,
i thought this was already built in! 20 miles is fine."*

It was not built in. `GET /api/gigs` filtered on four things -- test
venues, published-or-owned, the hand-booking roster rule, and
venue-is-live -- and none of them was distance. An artist's calendar
carried every live venue in the country. Radius existed only for the
blasts and the digest, deciding who gets EMAILED, and had never been
applied to what the calendar SHOWS.

What made it look built in: `roster_only_sql` hides a `venue_books`
venue from a stranger, and the reported pair (Aztec / Fridays Past)
differs on BOTH axes -- 1300 miles apart AND hand-booking. So the mode
rule was doing the work and reading as a distance rule.

THE DIRECTION THIS FAILS IN IS THE WHOLE DESIGN. Every missing piece --
no artist coordinates, no venue coordinates, no radius asked for -- means
"show it". A distant gig on a calendar costs a glance; an empty calendar
tells an artist there is no work, which is the failure
`gig_visibility`'s own docstring is about.
"""
import datetime as _dtm
import types

import pytest
from sqlalchemy import text

from backend.routes.gigs import list_gigs

GIG_DATE = (_dtm.date.today() + _dtm.timedelta(days=20)).isoformat()

# Thousand Oaks, CA -- Fridays Past's own city.
HOME = (34.1706, -118.8376)
# Westlake Village: ~3 miles. Inside the default 20.
CLOSE = (34.1459, -118.8059)
# Los Angeles: ~35 miles. OUTSIDE the default 20, inside 50 -- which is
# the point of having both: a single "nearby" venue cannot tell a
# working filter from one that passes everything.
NEARBY = (34.0522, -118.2437)
# Shawnee, KS: ~1300 miles. Outside anything the field offers.
FAR = (39.0228, -94.7152)


def _Req():
    """A real starlette Request: `list_gigs` is rate-limited, and the
    limiter rejects a stand-in with "parameter `request` must be an
    instance of starlette.requests.Request" -- which fails every test in
    the file identically and says nothing about the code under test."""
    from starlette.requests import Request as _SReq
    return _SReq({
        "type": "http", "method": "GET", "path": "/api/gigs",
        "headers": [], "query_string": b"", "client": ("127.0.0.1", 0),
        "app": types.SimpleNamespace(state=types.SimpleNamespace()),
    })


@pytest.fixture
def world(db):
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (800, 'A', 'Act', 'a800@t.test', 'h'),
               (801, 'V', 'Near', 'v801@t.test', 'h'),
               (802, 'V', 'Far', 'v802@t.test', 'h'),
               (803, 'V', 'Nowhere', 'v803@t.test', 'h'),
               (804, 'V', 'Close', 'v804@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             latitude, longitude)
        VALUES (810, 800, 'Fridays Past', 'Thousand Oaks', 'CA',
                'Live Band', :lat, :lon)"""),
        {"lat": HOME[0], "lon": HOME[1]})
    rows = [(801, 'Near Venue', NEARBY), (802, 'Far Venue', FAR),
            (803, 'Unplaced Venue', (None, None)),
            (804, 'Close Venue', CLOSE)]
    for vid, name, (lat, lon) in rows:
        db.execute(text("""
            INSERT INTO venues (id, user_id, venue_name, city, state,
                                booking_mode, is_live, latitude, longitude)
            VALUES (:v, :u, :n, 'Town', 'CA', 'artist_books', 1,
                    :lat, :lon)"""),
            {"v": vid, "u": vid, "n": name, "lat": lat, "lon": lon})
        db.execute(text("""
            INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                              status, artist_type, is_multi_slot, is_draft)
            VALUES (:g, :v, :d, '19:00', '23:00', 300, 'open', 'Live Band',
                    0, 0)"""),
            {"g": vid, "v": vid, "d": GIG_DATE})
    db.commit()
    return types.SimpleNamespace(id=800, is_admin='false')


def _ids(user, db, **kw):
    return {g["id"] for g in list_gigs(_Req(), user=user, db=db, **kw)}


# ── the reported case ───────────────────────────────────────────────────

def test_a_gig_1300_miles_away_is_not_on_the_calendar(db, world):
    """THE report. 20 is the default and the owner's chosen number."""
    got = _ids(world, db, artist_id=810)
    assert 802 not in got, (
        "the far venue is 1300 miles away and was on the calendar")
    assert 801 not in got, "35 miles is outside the default 20"
    assert got == {803, 804}, (
        "what survives 20 miles: the venue 3 miles away, and the one "
        "with no coordinates, which cannot be measured and so is shown")


def test_a_gig_down_the_road_still_is(db, world):
    """The direction that matters more: a filter that hides real work is
    worse than one that shows too much."""
    assert 801 in _ids(world, db, artist_id=810, radius_miles=50)


def test_widening_the_radius_brings_nothing_impossible_back(db, world):
    """Even at the maximum the field offers, 1300 miles is 1300 miles."""
    assert 802 not in _ids(world, db, artist_id=810, radius_miles=100)


# ── every way this must fail OPEN ───────────────────────────────────────

def test_a_venue_with_no_coordinates_is_shown(db, world):
    """It cannot be measured, so it is not hidden. A venue that never
    geocoded would otherwise vanish from every calendar at once."""
    assert 803 in _ids(world, db, artist_id=810)


def test_an_artist_with_no_coordinates_sees_everything(db, world):
    """Nothing to measure FROM. The act must not be shown an empty
    calendar and conclude there is no work."""
    db.execute(text("UPDATE artists SET latitude = NULL, longitude = NULL "
                    "WHERE id = 810"))
    db.commit()
    assert _ids(world, db, artist_id=810) == {801, 802, 803, 804}


def test_zero_does_not_mean_no_limit(db, world):
    """2026-12-03, the owner, of an earlier draft that read 0 as
    unfiltered: *"make sure 0 doesn't make the limit unlimited so every
    venue across country shows up. let's change this range 1-100, so 0
    can't be entered at all."* It clamps UP to 1 -- a national calendar
    must not be one keystroke away from the filter built to prevent it."""
    got = _ids(world, db, artist_id=810, radius_miles=0)
    assert 802 not in got, "0 must not reopen the country"
    assert 801 not in got, "nor anything beyond 1 mile"


def test_a_venue_at_the_artists_exact_spot_survives_the_clamp(db, world):
    """Floating point can push the ACOS argument a hair past 1.0 at zero
    distance; SQLite then returns NULL rather than raising, which would
    drop the CLOSEST gigs -- the ones that matter most."""
    db.execute(text("UPDATE venues SET latitude = :lat, longitude = :lon "
                    "WHERE id = 801"), {"lat": HOME[0], "lon": HOME[1]})
    db.commit()
    assert 801 in _ids(world, db, artist_id=810, radius_miles=1)


# ── the bounds, and who the rule applies to ─────────────────────────────

@pytest.mark.parametrize("asked", [-5, 101, 9999])
def test_an_out_of_range_radius_is_clamped_not_refused(db, world, asked):
    """A calendar is not the place to 400 somebody over a query string.
    Below 0 clamps to 0 (no limit); above 100 clamps to 100."""
    got = _ids(world, db, artist_id=810, radius_miles=asked)
    # Whichever end it is clamped to, 1300 miles is never inside it.
    assert 802 not in got
    if asked < 0:
        assert 801 not in got, "clamped UP to 1, not out to unfiltered"
    else:
        assert 801 in got, "clamped to 100, which 35 miles is inside"


# ── a relationship beats the distance ───────────────────────────────────

def test_a_preferred_artist_sees_the_venue_however_far_away(db, world):
    """Found while checking the live data, and it would have broken the
    hand-booking flow built the same day: Aztec's two approved acts are
    in Thousand Oaks, 1300 miles from Shawnee. Filtered on distance
    alone they would never see the night, so they could not mark
    themselves available and the venue would wait for an answer nobody
    was offered the chance to give. The venue chose them; how far they
    travel is not this filter's call."""
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status)
        VALUES (802, 810, 'approved')"""))
    db.commit()
    assert 802 in _ids(world, db, artist_id=810)


def test_a_pending_invitation_is_not_a_relationship_yet(db, world):
    """`invited` and `pending` grant nothing -- only `approved` does
    (CLAUDE.md on `preferred_artists.status`)."""
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status)
        VALUES (802, 810, 'pending')"""))
    db.commit()
    assert 802 not in _ids(world, db, artist_id=810)


def test_an_act_already_engaged_keeps_seeing_the_night(db, world):
    """Somebody who answered, or is booked, must not watch the date
    vanish because a radius was typed -- the same carve-out
    `roster_only_sql` makes."""
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, position)
        VALUES (802, 810, 'availability', 0)"""))
    db.commit()
    assert 802 in _ids(world, db, artist_id=810)


def test_a_venue_looking_up_its_own_gig_is_not_distance_filtered(db, world):
    """The countersign modal reads its own gig through this endpoint and
    passes no `artist_id`. A distance test it never asked for would lose
    the venue its own night."""
    far_owner = types.SimpleNamespace(id=802, is_admin='false')
    assert 802 in _ids(far_owner, db)


# ── the radius sticks to the ACT ────────────────────────────────────────
#
# 2026-12-03, the owner: *"make it stick to that artist, if i'm logged in
# and set it to 100, always default that setting to 100."* On the artist
# ROW rather than in `localStorage`, because one account can own several
# acts -- browser storage would give a three-band account one radius for
# all three and lose it on the next device.

def test_an_unset_act_defaults_to_twenty(db, world):
    from backend.routes.artists import stored_calendar_radius
    assert stored_calendar_radius(db, 810) == 20, (
        "NULL means never chosen, not 'pin whatever it was first time'")


def test_a_saved_radius_becomes_the_default(db, world):
    """No `radius_miles` on the request: the server must answer with the
    act's own number, so the FIRST paint is already right."""
    db.execute(text("UPDATE artists SET calendar_radius_miles = 100 "
                    "WHERE id = 810"))
    db.commit()
    got = _ids(world, db, artist_id=810)
    assert 801 in got, "35 miles is inside the saved 100"
    assert 802 not in got, "1300 miles is outside any saved value"


def test_an_explicit_radius_still_wins_for_that_request(db, world):
    """The box sends what it shows; saving is a separate step."""
    db.execute(text("UPDATE artists SET calendar_radius_miles = 100 "
                    "WHERE id = 810"))
    db.commit()
    assert 801 not in _ids(world, db, artist_id=810, radius_miles=5)


def test_it_is_saved_per_artist_not_per_account(db, world):
    """The `_artist_for_user` trap in another costume: this account owns
    two acts and they must not share one number."""
    from backend.routes.artists import (set_calendar_radius,
                                        stored_calendar_radius)
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             latitude, longitude)
        VALUES (811, 800, 'Second Act', 'Thousand Oaks', 'CA', 'Live Band',
                :lat, :lon)"""), {"lat": HOME[0], "lon": HOME[1]})
    db.commit()
    set_calendar_radius(810, {"radius_miles": 100}, user=world, db=db)
    assert stored_calendar_radius(db, 810) == 100
    assert stored_calendar_radius(db, 811) == 20, (
        "the other act must keep its own default")


@pytest.mark.parametrize("sent,kept", [
    (0, 1), (-7, 1), (101, 100), (9999, 100), ("abc", 20), (None, 20),
])
def test_a_saved_radius_is_clamped_never_refused(db, world, sent, kept):
    """A number box is not worth a 400. 0 clamps UP to 1 -- it must
    never come to mean 'no limit' by the back door."""
    from backend.routes.artists import (set_calendar_radius,
                                        stored_calendar_radius)
    out = set_calendar_radius(810, {"radius_miles": sent}, user=world, db=db)
    assert out["radius_miles"] == kept
    assert stored_calendar_radius(db, 810) == kept


def test_another_account_cannot_read_or_set_it(db, world):
    from fastapi import HTTPException
    from backend.routes.artists import get_calendar_radius, set_calendar_radius
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (805, 'X', 'Other', 'x805@t.test', 'h')"""))
    db.commit()
    stranger = types.SimpleNamespace(id=805, is_admin='false')
    with pytest.raises(HTTPException):
        get_calendar_radius(810, user=stranger, db=db)
    with pytest.raises(HTTPException):
        set_calendar_radius(810, {"radius_miles": 100}, user=stranger, db=db)
