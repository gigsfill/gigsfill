"""A hand-booking venue's dates are its preferred roster's to see.

2026-11-22, the owner, logged in as an artist with no relationship to a
`venue_books` venue: *"Aztec Shawnee Theatre is showing up and it
shouldn't. Fridays Past is not a preferred artist but we're still seeing
Aztec calendar. This shouldn't happen."*

At an `artist_books` venue an open date is an advertisement — anyone may see
it and book it. At a `venue_books` venue nobody books anything: the venue
hand-picks, and everything it does to reach out (`awaiting_reply`, Ask,
Offer Slot) is already scoped to its approved preferred artists. The blasts
about such a venue were switched off on 2026-11-21 for the same reason. So
a stranger seeing those dates was being shown a calendar they have no part
in.

**This rule fails in the dangerous direction**, unlike the draft rule next
to it. `is_draft` defaults to 0, so forgetting that filter shows one row too
many; here a wrong predicate shows the roster NOTHING and the venue sits
waiting for availability nobody was offered the chance to give — the shape
of the suspension-warning bug. So the positive direction is tested first and
hardest: *a preferred artist DOES see it*.

The second thing these tests pin is that the rule is per ARTIST, not per
account. The owner's own account holds three artists AND the hand-booking
venue, so an account-level answer said "you own the place" and left the
reported bug exactly as it was.
"""
import types

import pytest
from sqlalchemy import text

from backend.services.gig_visibility import roster_only_sql


@pytest.fixture
def world(db):
    """One hand-booking venue, one ordinary venue, and four artists."""
    from tests.conftest import create_real_table
    create_real_table(db, "preferred_artists")
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash) VALUES
            (700, 'Hand', 'Booker',  'hand@t.test', 'h'),
            (701, 'Pref',  'Artist', 'pref@t.test', 'h'),
            (702, 'Stray', 'Artist', 'stray@t.test', 'h'),
            (703, 'Both',  'Hats',   'both@t.test', 'h')"""))
    # 703 owns the hand-booking venue AND an artist, which is the owner's
    # own shape and the reason this rule is per-artist.
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, booking_mode,
                            timezone) VALUES
            (700, 703, 'The Hand Booked', 'Shawnee', 'KS', 'venue_books',
             'America/Chicago'),
            (701, 700, 'The Open Room',   'Shawnee', 'KS', 'artist_books',
             'America/Chicago')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles) VALUES
            (700, 701, 'Preferred Act', 'Shawnee', 'KS', 'Live Band',
             'Full Band', 'Rock'),
            (701, 702, 'Stray Act',     'Shawnee', 'KS', 'Live Band',
             'Full Band', 'Rock'),
            (702, 703, 'Owners Act',    'Shawnee', 'KS', 'Live Band',
             'Full Band', 'Rock'),
            (703, 702, 'Booked Act',    'Shawnee', 'KS', 'Live Band',
             'Full Band', 'Rock')"""))
    db.execute(text("""INSERT INTO preferred_artists (venue_id, artist_id, status)
                       VALUES (700, 700, 'approved')"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay, status,
                          artist_type, is_multi_slot, is_draft) VALUES
            (700, 700, '2099-07-01', '20:00', '23:00', 300, 'open',
             'Live Band', 1, 0),
            (701, 701, '2099-07-02', '20:00', '23:00', 300, 'open',
             'Live Band', 1, 0)"""))
    db.commit()
    return {"hand": 700, "open": 701, "pref": 700, "stray": 701,
            "owners": 702, "booked": 703,
            "u_pref": 701, "u_stray": 702, "u_both": 703, "u_other": 700}


def _visible(db, *, uid=None, aid=None):
    """Gig ids this viewer may see, through the real fragment."""
    frag = roster_only_sql(aid_param=("aid" if aid is not None else None))
    params = {"uid": uid}
    if aid is not None:
        params["aid"] = aid
    rows = db.execute(
        text("""SELECT g.id FROM gigs g JOIN venues v ON v.id = g.venue_id
                 WHERE g.status = 'open' """ + frag + " ORDER BY g.id"),
        params).mappings().all()
    return sorted(r["id"] for r in rows)


# ── the direction that must not break ────────────────────────────────────

def test_a_preferred_artist_still_sees_the_dates(db, world):
    """FIRST, because it is the failure that costs the venue its calendar:
    a predicate that is merely too strict shows the roster nothing and the
    venue waits for availability nobody could give."""
    got = _visible(db, uid=world["u_pref"], aid=world["pref"])
    assert world["hand"] in got, got
    assert world["open"] in got, got


def test_an_ordinary_venues_dates_are_unaffected(db, world):
    """Only `venue_books` venues are scoped. An open date at an ordinary
    venue is an advertisement and stays one for everybody."""
    for uid, aid in ((world["u_stray"], world["stray"]),
                     (world["u_pref"], world["pref"]),
                     (None, None)):
        got = _visible(db, uid=uid, aid=aid)
        assert world["open"] in got, (uid, aid, got)


# ── the reported bug ─────────────────────────────────────────────────────

def test_an_artist_with_no_relationship_does_not_see_them(db, world):
    got = _visible(db, uid=world["u_stray"], aid=world["stray"])
    assert world["hand"] not in got, got
    assert got == [world["open"]], got


def test_owning_the_venue_does_not_show_it_on_an_artists_calendar(db, world):
    """The reported bug, and the reason the rule is per ARTIST.

    User 703 owns the hand-booking venue AND an artist. Asked at account
    level the answer is "yes, you own the place" -- which is true and
    beside the point: on an artist's calendar the viewer is acting as an
    artist, the gig is not bookable by that artist, and who the account
    owns elsewhere is not the question. This is the same mistake the
    showcase endpoints made the day before, one layer over.
    """
    as_artist = _visible(db, uid=world["u_both"], aid=world["owners"])
    assert world["hand"] not in as_artist, (
        "the venue's own dates are on an unrelated artist's calendar "
        "because the same account owns the venue: %s" % as_artist)

    # And the account-level form still answers yes, which is what the
    # venue's own countersign lookup needs.
    account = _visible(db, uid=world["u_both"])
    assert world["hand"] in account, account


def test_an_unapproved_request_is_not_a_relationship(db, world):
    """A pending or denied row carries the same columns as an approved
    one. Only `approved` is a relationship."""
    for status in ("pending", "denied", "revoked"):
        db.execute(text("""UPDATE preferred_artists SET status = :s
                            WHERE venue_id = 700 AND artist_id = 700"""),
                   {"s": status})
        db.commit()
        got = _visible(db, uid=world["u_pref"], aid=world["pref"])
        assert world["hand"] not in got, (status, got)


def test_another_venues_approval_is_not_a_key_to_this_one(db, world):
    """Over-filtering is not the only way to get this wrong: dropping the
    venue from the predicate would make one approval open every
    hand-booking venue on the platform."""
    db.execute(text("""INSERT INTO venues (id, user_id, venue_name, city, state,
                                           booking_mode)
                       VALUES (702, 700, 'Another Hand', 'Tulsa', 'OK',
                               'venue_books')"""))
    db.execute(text("""INSERT INTO gigs (id, venue_id, date, start_time,
                                         end_time, pay, status, artist_type,
                                         is_multi_slot, is_draft)
                       VALUES (702, 702, '2099-07-03', '20:00', '23:00', 300,
                               'open', 'Live Band', 1, 0)"""))
    db.commit()
    got = _visible(db, uid=world["u_pref"], aid=world["pref"])
    assert 702 not in got, (
        "an approval at one hand-booking venue opened another's calendar: %s"
        % got)
    assert world["hand"] in got, got


# ── nobody loses work they already did ──────────────────────────────────

def test_an_act_already_on_the_night_keeps_seeing_it(db, world):
    """Booked, and then preferred status is revoked. Hiding the date would
    take away a gig they are playing."""
    db.execute(text("""INSERT INTO gig_slots (id, gig_id, slot_number,
                              start_time, end_time, pay, status, artist_type,
                              band_formats, artist_id)
                       VALUES (7000, 700, 1, '20:00', '23:00', 300, 'booked',
                               'Live Band', 'Full Band', :a)"""),
               {"a": world["booked"]})
    db.commit()
    got = _visible(db, uid=world["u_stray"], aid=world["booked"])
    assert world["hand"] in got, got


def test_an_act_that_already_answered_keeps_seeing_it(db, world):
    """They raised a hand before the rule existed, or before losing
    preferred status. The date must not vanish from under a declaration
    they already made."""
    db.execute(text("""INSERT INTO gig_waitlist (gig_id, artist_id, source,
                                                 position)
                       VALUES (700, :a, 'availability', 0)"""),
               {"a": world["stray"]})
    db.commit()
    got = _visible(db, uid=world["u_stray"], aid=world["stray"])
    assert world["hand"] in got, got


def test_a_single_slot_booking_counts_too(db, world):
    """`gigs.artist_id` on a single-slot gig, `gig_slots.artist_id` on a
    multi-slot one -- CLAUDE.md's rule, and a check that reads only one of
    them hides a gig from the act playing it."""
    db.execute(text("""INSERT INTO gigs (id, venue_id, date, start_time,
                                         end_time, pay, status, artist_type,
                                         is_multi_slot, is_draft, artist_id)
                       VALUES (703, 700, '2099-07-04', '20:00', '23:00', 300,
                               'booked', 'Live Band', 0, 0, :a)"""),
               {"a": world["booked"]})
    db.commit()
    rows = db.execute(
        text("""SELECT g.id FROM gigs g JOIN venues v ON v.id = g.venue_id
                 WHERE g.id = 703 """
             + roster_only_sql(aid_param="aid")),
        {"uid": world["u_stray"], "aid": world["booked"]}).mappings().all()
    assert [r["id"] for r in rows] == [703], (
        "the act booked on this single-slot gig cannot see it")


# ── anonymous ───────────────────────────────────────────────────────────

def test_the_dates_are_not_public(db, world):
    """With no viewer every branch but the mode test is false, which is the
    right answer for the city-wide calendar and needs no second rule."""
    got = _visible(db, uid=None)
    assert got == [world["open"]], got


# ── the venue's own people, at account level ────────────────────────────

def test_a_team_member_on_the_venue_sees_them_at_account_level(db, world):
    """`entity_users`, the same ownership test `check_venue_access` uses --
    so a multi-user venue account is not locked out of its own gigs."""
    db.execute(text("""INSERT INTO entity_users (user_id, entity_type,
                                                 entity_id, role)
                       VALUES (:u, 'venue', 700, 'member')"""),
               {"u": world["u_other"]})
    db.commit()
    got = _visible(db, uid=world["u_other"])
    assert world["hand"] in got, got


def test_a_team_member_on_a_preferred_artist_sees_them(db, world):
    """The band's second booker holds no `artists.user_id` row, and a check
    that reads only that column would hide the venue from them."""
    db.execute(text("""INSERT INTO entity_users (user_id, entity_type,
                                                 entity_id, role)
                       VALUES (:u, 'artist', 700, 'member')"""),
               {"u": world["u_other"]})
    db.commit()
    got = _visible(db, uid=world["u_other"], aid=None)
    assert world["hand"] in got, got


# ── the mode test itself ────────────────────────────────────────────────

def test_a_capitalised_mode_is_still_hand_booking(db, world):
    """The predicate comes from `booking_mode.not_venue_books_sql`, which
    LOWER(TRIM())s the column. A bare `!= 'venue_books'` would read
    'Venue_Books' as artist-books and publish the calendar."""
    db.execute(text("""UPDATE venues SET booking_mode = ' Venue_Books '
                        WHERE id = 700"""))
    db.commit()
    got = _visible(db, uid=world["u_stray"], aid=world["stray"])
    assert world["hand"] not in got, got


def test_a_blank_mode_is_an_ordinary_venue(db, world):
    """The recoverable direction: a venue that never set a mode is an
    ordinary one and its dates stay visible."""
    for blank in (None, "", "artist_books"):
        db.execute(text("UPDATE venues SET booking_mode = :m WHERE id = 700"),
                   {"m": blank})
        db.commit()
        got = _visible(db, uid=world["u_stray"], aid=world["stray"])
        assert world["hand"] in got, (blank, got)


def test_the_fragment_refuses_an_interesting_alias():
    """It is interpolated into SQL."""
    for bad in ("g; DROP TABLE gigs", "", None, "a b"):
        with pytest.raises(ValueError):
            roster_only_sql(alias=bad)
    with pytest.raises(ValueError):
        roster_only_sql(aid_param="1; DROP TABLE gigs")


# ══ the endpoint, driven for real ═══════════════════════════════════════
#
# Everything above tests the SQL fragment. That proves the RULE and nothing
# about whether `GET /api/gigs` uses it -- and three mutations of the wiring
# (dropping the rule, dropping the per-artist scoping, dropping the access
# check on `artist_id`) all survived the fragment tests untouched. So this
# half drives the endpoint, the way `test_draft_gigs.py` does for the same
# query and for the same reason.

@pytest.fixture(scope="module")
def real_schema():
    """A database built by production's own `setup_database()`.

    `GET /api/gigs` joins and sub-selects across a dozen tables, and
    `tests/conftest.py` mirrors the schema by hand -- so driving this
    endpoint against the hand-written fixture means chasing a missing
    table at a time. Same subprocess trick `test_draft_gigs.py` uses:
    `backend/db.py` reads its path once at import, so the schema has to be
    built in another process.
    """
    import os
    import pathlib
    import subprocess
    import sys
    import tempfile

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    root = pathlib.Path(__file__).resolve().parent.parent
    tmp = tempfile.mkdtemp(prefix="gigsfill-roster-")
    path = os.path.join(tmp, "roster.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); "
         "os.environ['GIGSFILL_DB_PATH'] = %r; "
         "from backend.db import setup_database; setup_database()"
         % (str(root), path)],
        cwd=str(root), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    engine = create_engine("sqlite:///" + path)
    yield sessionmaker(bind=engine)
    engine.dispose()


def _req():
    import types as _types

    from starlette.requests import Request as _SReq
    return _SReq({
        "type": "http", "method": "GET", "path": "/api/gigs",
        "headers": [], "query_string": b"", "client": ("127.0.0.1", 0),
        "app": _types.SimpleNamespace(state=_types.SimpleNamespace()),
    })


@pytest.fixture
def feed(real_schema):
    """The same shape as `world`, in a production-schema database."""
    db = real_schema()
    db.execute(text("""
        INSERT OR IGNORE INTO users (id, first_name, last_name, email, password)
        VALUES (8601, 'Hand', 'Booker', 'hand@feed.test', 'h'),
               (8602, 'Pref', 'Act',    'pref@feed.test', 'h'),
               (8603, 'Stray', 'Act',   'stray@feed.test', 'h')"""))
    db.execute(text("""
        INSERT OR IGNORE INTO venues (id, user_id, venue_name, city, state,
                                      booking_mode)
        VALUES (8610, 8601, 'Hand Feed Room', 'Shawnee', 'KS', 'venue_books'),
               (8611, 8601, 'Open Feed Room', 'Shawnee', 'KS', 'artist_books')"""))
    db.execute(text("""
        INSERT OR IGNORE INTO artists (id, user_id, name, city, state,
                                       artist_type, band_formats)
        VALUES (8620, 8602, 'Pref Feed Act',  'Shawnee', 'KS', 'Live Band',
                'Full Band'),
               (8621, 8603, 'Stray Feed Act', 'Shawnee', 'KS', 'Live Band',
                'Full Band')"""))
    db.execute(text("""INSERT OR IGNORE INTO preferred_artists
                          (venue_id, artist_id, status)
                       VALUES (8610, 8620, 'approved')"""))
    db.execute(text("DELETE FROM gigs WHERE id IN (8630, 8631)"))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (8630, 8610, '2099-08-01', '20:00', '23:00', 300, 'open', 1,
                'Live Band', 0),
               (8631, 8611, '2099-08-02', '20:00', '23:00', 300, 'open', 1,
                'Live Band', 0)"""))
    db.commit()
    yield db
    db.close()


def _ids(rows):
    return {r["id"] for r in (rows or [])}


def test_the_feed_hides_them_from_an_unrelated_artist(feed):
    """The reported bug, through the endpoint the calendar actually calls."""
    import types as _types
    from backend.routes.gigs import list_gigs
    rows = list_gigs(_req(), artist_id=8621,
                     user=_types.SimpleNamespace(id=8603, is_admin="false"),
                     db=feed)
    ids = _ids(rows)
    assert 8631 in ids, (
        "the ordinary venue's gig vanished too -- the filter is too strict, "
        "which is the failure that shows nobody anything")
    assert 8630 not in ids, "the hand-booking venue's date is still visible"


def test_the_feed_keeps_them_for_a_preferred_artist(feed):
    import types as _types
    from backend.routes.gigs import list_gigs
    rows = list_gigs(_req(), artist_id=8620,
                     user=_types.SimpleNamespace(id=8602, is_admin="false"),
                     db=feed)
    ids = _ids(rows)
    assert 8630 in ids, "the preferred roster lost the venue's calendar"
    assert 8631 in ids, ids


def test_the_feed_scopes_by_artist_and_not_by_account(feed):
    """The mutation that survived the fragment tests: calling the helper
    WITHOUT `aid_param` so the answer is account-level again.

    The venue's own user also holds an artist here, which is the owner's
    shape. Asked as that artist the answer must be no, even though the
    account owns the venue.
    """
    import types as _types
    from backend.routes.gigs import list_gigs
    feed.execute(text("""INSERT OR IGNORE INTO artists
                            (id, user_id, name, city, state, artist_type,
                             band_formats)
                         VALUES (8622, 8601, 'Owners Feed Act', 'Shawnee',
                                 'KS', 'Live Band', 'Full Band')"""))
    feed.commit()
    rows = list_gigs(_req(), artist_id=8622,
                     user=_types.SimpleNamespace(id=8601, is_admin="false"),
                     db=feed)
    assert 8630 not in _ids(rows), (
        "the venue's own dates are on an unrelated artist's calendar "
        "because the same account owns the venue")

    # With no artist named, the account-level answer stands -- the venue's
    # countersign modal looks its own gigs up through this endpoint.
    rows = list_gigs(_req(), artist_id=None,
                     user=_types.SimpleNamespace(id=8601, is_admin="false"),
                     db=feed)
    assert 8630 in _ids(rows), (
        "the venue cannot find its own hand-booking gig through this "
        "endpoint, which is what the countersign modal does")


def test_naming_someone_elses_artist_is_refused(feed):
    """`artist_id` is a request parameter. Unchecked, it would let anyone
    widen their own view by naming an artist preferred somewhere they are
    not."""
    import types as _types

    from fastapi import HTTPException
    from backend.routes.gigs import list_gigs
    with pytest.raises(HTTPException) as e:
        list_gigs(_req(), artist_id=8620,          # the preferred act...
                  user=_types.SimpleNamespace(id=8603, is_admin="false"),
                  db=feed)                          # ...asked for by a stranger
    assert e.value.status_code in (403, 404), e.value.status_code


# ══ the daily digest ════════════════════════════════════════════════════
#
# The blasts in `scheduler.py` were gated on 2026-11-21 -- the owner:
# *"Since this venue is using the different process, these blasts should
# not be sent out."* -- and `open_gig_digest` was missed. It had ZERO
# references to `booking_mode`, so it was still mailing artists "come book
# this gig" about a venue where every booking door answers 409.
#
# Driven for real, against the production schema, because a source grep
# would pass on the word `not_venue_books_sql` appearing in a comment.

def test_the_digest_leaves_a_hand_booked_venue_out(real_schema):
    import sqlite3

    from backend.services import open_gig_digest as digest

    sess = real_schema()
    path = sess.get_bind().url.database
    sess.close()
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    try:
        import datetime as _dt
        soon = (_dt.date.today() + _dt.timedelta(days=7)).isoformat()
        cur.execute("""INSERT OR IGNORE INTO users
                         (id, first_name, last_name, email, password)
                       VALUES (8701, 'D', 'Ig', 'dig@t.test', 'h')""")
        cur.execute("""INSERT OR IGNORE INTO artists
                         (id, user_id, name, city, state, artist_type,
                          band_formats, latitude, longitude)
                       VALUES (8710, 8701, 'Digest Act', 'Shawnee', 'KS',
                               'Live Band', 'Full Band', 39.0175, -94.8058)""")
        # Two venues a mile apart, identical but for the booking mode, so
        # the ONLY thing that can separate them in the result is the gate.
        cur.execute("""INSERT OR IGNORE INTO venues
                         (id, user_id, venue_name, city, state, booking_mode,
                          latitude, longitude)
                       VALUES (8720, 8701, 'Digest Hand', 'Shawnee', 'KS',
                               'venue_books', 39.0175, -94.8058),
                              (8721, 8701, 'Digest Open', 'Shawnee', 'KS',
                               'artist_books', 39.0175, -94.8058)""")
        for vid in (8720, 8721):
            cur.execute("""INSERT OR IGNORE INTO preferred_artists
                             (venue_id, artist_id, status)
                           VALUES (?, 8710, 'approved')""", (vid,))
        cur.execute("DELETE FROM gigs WHERE id IN (8730, 8731)")
        cur.execute("""INSERT INTO gigs
                         (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, band_formats,
                          is_draft)
                       VALUES (8730, 8720, ?, '20:00', '23:00', 300, 'open',
                               1, 'Live Band', 'Full Band', 0),
                              (8731, 8721, ?, '20:00', '23:00', 300, 'open',
                               1, 'Live Band', 'Full Band', 0)""",
                    (soon, soon))
        for gid in (8730, 8731):
            cur.execute("""INSERT INTO gig_slots
                             (gig_id, slot_number, start_time, end_time, pay,
                              status, artist_type, band_formats)
                           VALUES (?, 1, '20:00', '23:00', 300, 'open',
                                   'Live Band', 'Full Band')""", (gid,))
        conn.commit()

        rows = digest._fetch_artist_open_gigs_live(cur, artist_id=8710)
        # `gig_id`, not `id` -- asked of the function rather than assumed.
        # A guessed key raises KeyError, which at least fails loudly; the
        # worse version is a `.get("id")` returning None for every row, so
        # the set is `{None}` and both assertions below pass vacuously.
        ids = {r["gig_id"] for r in (rows or [])}
        assert None not in ids, "the digest row key changed; re-read this"
        assert 8731 in ids, (
            "the ordinary venue's gig is missing from the digest too, so the "
            "gate is too strict -- this artist is preferred at both")
        assert 8730 not in ids, (
            "the digest still mails about a hand-booking venue, where every "
            "booking door answers 409")
    finally:
        conn.close()
