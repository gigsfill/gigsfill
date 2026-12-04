"""A hand-booking venue's calendar is NOT its roster's alone, and the
rule that said otherwise is gone.

2026-11-22, the owner, logged in as an artist with no relationship to a
`venue_books` venue: *"Aztec Shawnee Theatre is showing up and it
shouldn't. Fridays Past is not a preferred artist but we're still seeing
Aztec calendar. This shouldn't happen."*

`gig_visibility.roster_only_sql` was the answer, and it was the wrong
one. The report was about DISTANCE: Aztec is 1300 miles from the act that
saw it, and `GET /gigs` had no distance filter at all -- the radius
existed only for the blasts and the digest -- so that rule was standing
in for one, and the reported pair happened to differ on both axes.

`within_radius_sql` shipped on 2026-12-03 and the rule came off both
feeds the same day:

    *"Aztec shouldn't show up on Fridays Past calendar because it's 1300
    miles away. it should only appear when they search for gigs in that
    area, like we have it for everyone on the site now."*

    *"do all published gigs show up, but when clicked they get the 'need
    to be preferred artist to add availability banner on each gig modal'?
    ... this way Aztec doesn't ever show a blank calendar."*

    *"yes public city feed, display PUblished gigs for hand-booking
    venues, same as all other venues. Draft gigs are always hidden from
    everyone except that venue user until published."*

So this file no longer tests a filter. It tests THREE things, and the
first is why it was kept rather than deleted:

  1. **the helper stays dead.** `roster_only_sql` is gone and nothing
     calls it. A dead visibility rule with a long authoritative docstring
     and a green suite is exactly what a later reader reinstates, which
     is why `gig_visibility.py` carries a tombstone where it was and why
     the check below is an import-and-grep rather than a comment.
  2. **both feeds show the dates**, and the artist feed carries the
     refusal with them -- `can_declare_availability`, from the same
     `booking_mode.roster_block_reason` that `block_if_not_roster`
     raises, so no screen can offer what the door refuses.
  3. **drafts are still hidden from everyone**, which is the line the
     owner drew in the same breath. The public feed uses `published_sql`
     with NO owner escape, deliberately: a venue reads its own drafts on
     its own calendar, and a draft on the page strangers see is the one
     thing the draft feature exists to prevent.

Two separate rules are NOT affected and are pinned at the bottom so a
future sweep does not take them along: the 6am digest and the three
blasts still leave a `venue_books` venue out (`not_venue_books_sql`, the
owner's 11-21 call -- *"Since this venue is using the different process,
these blasts should not be sent out"*), because who gets EMAILED is a
different question from what a calendar shows.

THE LESSON, which outlived the rule: the modal's three `venue_books`
banners each promised *"You can still tell them you're available"* --
true when written on 11-21 and false from 11-23, when
`block_if_not_roster` went on `declare_availability`. Nothing noticed for
ten days, because this rule was hiding those dates from precisely the
acts the door refuses. A visibility filter can keep a false sentence
alive indefinitely by hiding the rows from the only people it is wrong
for.
"""
import types

import pytest
from sqlalchemy import text



# ── the rule is gone, and must stay gone ────────────────────────────────

def test_the_helper_no_longer_exists():
    """Removed rather than left unused (2026-12-03).

    An unused SQL visibility helper is worse than none: it reads as a
    live rule, it has a confident docstring, and the obvious thing for
    the next reader to do with it is call it again -- which would re-hide
    a calendar the owner has now twice asked to be visible. The tombstone
    comment in `gig_visibility.py` says so where the function was.
    """
    import backend.services.gig_visibility as gv
    assert not hasattr(gv, "roster_only_sql"), (
        "roster_only_sql is back. If a hand-booking venue's calendar "
        "needs hiding again, the tools are venues.is_live = 0 for the "
        "room and gigs.is_draft = 1 for one night -- read the tombstone "
        "in services/gig_visibility.py first")


def test_nothing_calls_it():
    """The grep, because `hasattr` alone would pass against a private
    copy pasted back into a route -- which is how this codebase got
    `flyers.py`'s own access gate missing `deleted_at IS NULL`.

    Comments and docstrings are stripped first: several modules discuss
    the rule by name on purpose, and the tombstone itself is 40 lines of
    it. That strip has bitten this repo twice on exactly this kind of
    assertion.
    """
    import ast
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent
    offenders = []
    for path in sorted((root / "backend").rglob("*.py")):
        src = path.read_text(encoding="utf-8")
        if "roster_only_sql" not in src:
            continue
        try:
            tree = ast.parse(src)
        except SyntaxError:                         # pragma: no cover
            continue
        # Every string literal in the file, docstrings included, plus
        # every `#` comment -- whatever is left is real code.
        spans = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                for ln in range(node.lineno, (node.end_lineno or node.lineno) + 1):
                    spans.add(ln)
        for i, line in enumerate(src.splitlines(), start=1):
            if i in spans:
                continue
            bare = line.split("#", 1)[0]
            if "roster_only_sql" in bare:
                offenders.append(f"{path.relative_to(root)}:{i}: {line.strip()}")
    assert not offenders, (
        "roster_only_sql is referenced in live code again:\n"
        + "\n".join(offenders))


def test_the_tombstone_says_why():
    """A deletion with no explanation gets undone by whoever reads the
    git log and not the reasoning. Pinned on the two things a reader
    needs: that it was deliberate, and what to use instead."""
    import pathlib
    src = (pathlib.Path(__file__).resolve().parent.parent
           / "backend" / "services" / "gig_visibility.py").read_text()
    assert "roster_only_sql` USED TO LIVE HERE" in src
    assert "DO NOT REINSTATE" in src
    assert "is_live" in src and "is_draft" in src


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


def test_the_feed_shows_them_and_explains_them(feed):
    """Reversed on 2026-12-03, and this test is the record of it.

    It asserted `8630 not in ids` -- the hand-booking venue's date hidden
    from an unrelated act -- which was the owner's 11-22 request and is
    now the opposite of his 12-03 one. Repointed rather than deleted,
    because the pair of assertions is the decision: the date IS shown,
    and the row says the act cannot answer it.

    Neither artist here has coordinates, so `within_radius_sql` falls
    open and distance is not what is being tested. That is the point --
    with the radius filter doing its job, what is left of the old rule is
    only ever hiding a NEARBY room from a nearby act.
    """
    import types as _types
    from backend.routes.gigs import list_gigs
    rows = list_gigs(_req(), artist_id=8621,
                     user=_types.SimpleNamespace(id=8603, is_admin="false"),
                     db=feed)
    ids = _ids(rows)
    assert 8631 in ids, "the ordinary venue's gig vanished"
    assert 8630 in ids, (
        "the hand-booking venue's date is hidden again -- a blank calendar "
        "tells an act there is no work")
    by_id = {r["id"]: r for r in rows}
    assert by_id[8630].get("can_declare_availability") == 0, (
        "shown WITHOUT the refusal flag is the dead button: the bulk list "
        "would draw 'I'm Available' on every one of these dates and the "
        "door answers 403")


def test_the_feed_says_a_preferred_act_CAN_answer(feed):
    """The other half of the same flag, and the direction that fails
    expensively: a flag stuck at 0 would take the control away from the
    roster the venue is actually waiting on."""
    import types as _types
    from backend.routes.gigs import list_gigs
    rows = list_gigs(_req(), artist_id=8620,
                     user=_types.SimpleNamespace(id=8602, is_admin="false"),
                     db=feed)
    by_id = {r["id"]: r for r in rows}
    assert by_id[8630].get("can_declare_availability") == 1


def test_an_ordinary_venue_carries_no_such_flag(feed):
    """It is a question about hand-booking venues only. Setting it on an
    `artist_books` row would invite a reader to gate a BOOKING on it, and
    the answer there is `block_direct_booking`'s, not this one's."""
    import types as _types
    from backend.routes.gigs import list_gigs
    rows = list_gigs(_req(), artist_id=8621,
                     user=_types.SimpleNamespace(id=8603, is_admin="false"),
                     db=feed)
    by_id = {r["id"]: r for r in rows}
    assert "can_declare_availability" not in by_id[8631], (
        "absent means 'yes' to the client, which is right for a venue "
        "where this question does not arise")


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
    """The per-artist property, now that there is no fragment to ask.

    This used to assert the hand-booking venue was hidden from an act
    whose ACCOUNT owns the venue -- the owner's own shape, and the
    mutation that survived every fragment test. The visibility half is
    reversed, but the SCOPING half still matters and moved to
    `can_declare_availability`: that answer must be about the artist
    named in the request, not about what the account owns elsewhere.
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
    row = {r["id"]: r for r in rows}[8630]
    assert row["can_declare_availability"] == 0, (
        "the account owns this venue, but the question was asked AS an "
        "artist that is not on its preferred list -- answering it from "
        "the account is the trap that left the original bug in place")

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


# ══ the public city feed ════════════════════════════════════════════════
#
# 2026-12-03, the owner: *"yes public city feed, display PUblished gigs
# for hand-booking venues, same as all other venues. Draft gigs are
# always hidden from everyone except that venue user until published."*
#
# `/api/gigs/public` is ANONYMOUS (`get_optional_user`), which is why it
# kept the rule for half a day after the artist calendar lost it: there
# is nobody there to ask a venue for preferred status. The owner's answer
# is that a town's listings are a town's listings, and a room that wants
# no audience has `is_live = 0`.

def _public(db, user=None, venue_id=None):
    from backend.routes.gigs import list_public_gigs
    return list_public_gigs(_req(), db=db, user=user, venue_id=venue_id)


def _in_window(db):
    """Two more nights, one per venue, INSIDE the public feed's window.

    That feed is capped at `date('now', '+90 days')` -- an anti-scraper
    limit from the May 2026 audit -- and the shared `feed` fixture dates
    its gigs 2099, which `list_gigs` is happy with because it has no such
    cap. A test written against the 2099 rows here passes for the wrong
    reason in one direction and fails for the wrong reason in the other,
    which is how the first draft of this block went.

    +14 days, deliberately nowhere near a boundary: that SQL asks for
    `date('now')`, which is UTC and so up to 8 hours ahead of every US
    venue, and a fixture dated tomorrow would pass or fail by the hour.
    """
    import datetime as _dt
    soon = (_dt.date.today() + _dt.timedelta(days=14)).isoformat()
    for gid, vid in ((8640, 8610), (8641, 8611)):
        db.execute(text("DELETE FROM gigs WHERE id = :i"), {"i": gid})
        db.execute(text("""
            INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                              status, is_multi_slot, artist_type, is_draft)
            VALUES (:i, :v, :d, '20:00', '23:00', 300, 'open', 1,
                    'Live Band', 0)"""), {"i": gid, "v": vid, "d": soon})
    db.commit()
    return {"hand": 8640, "open": 8641}


def _pub_ids(res):
    rows = res.get("gigs", res) if isinstance(res, dict) else res
    return {int(r["id"]) for r in (rows or [])}


def test_the_public_feed_lists_a_hand_booking_venues_published_night(feed):
    """The reversal, anonymously. `user=None` is the case that could not
    possibly have passed before: with `:uid` NULL every branch of the old
    rule was false, so a hand-booking venue simply had no public
    calendar.
    """
    ids = _in_window(feed)
    got = _pub_ids(_public(feed))
    assert ids["hand"] in got, (
        "the hand-booking venue's published night is still missing from "
        "the public city feed")
    assert ids["open"] in got, "the ordinary venue's night vanished too"


def test_a_draft_is_hidden_from_the_public_feed(feed):
    """The line the owner drew in the same breath. `published_sql` here
    carries NO owner escape -- unlike `list_gigs`, which uses
    `published_or_owned_sql` -- so a draft is invisible on this feed even
    to the venue's own people, who read their drafts on their own
    calendar. A draft on the page strangers see is the one thing the
    draft feature exists to prevent.
    """
    import types as _types
    ids = _in_window(feed)
    gid = ids["hand"]
    feed.execute(text("UPDATE gigs SET is_draft = 1 WHERE id = :i"),
                 {"i": gid})
    feed.commit()
    try:
        assert gid not in _pub_ids(_public(feed)), "anonymous sees a draft"
        # The venue's own owner, and with the only_venue escape engaged --
        # the two ways in that bypass the is_live clause. Neither may
        # bypass this one.
        owner = _types.SimpleNamespace(id=8601, is_admin="false")
        assert gid not in _pub_ids(_public(feed, user=owner))
        assert gid not in _pub_ids(_public(feed, user=owner, venue_id=8610))
        assert gid not in _pub_ids(_public(feed, venue_id=8610))
        # And the published sibling is still there, so the assertions
        # above are not passing on an empty feed.
        assert ids["open"] in _pub_ids(_public(feed))
    finally:
        feed.execute(text("UPDATE gigs SET is_draft = 0 WHERE id = :i"),
                     {"i": gid})
        feed.commit()


def test_a_venue_not_yet_live_still_has_no_public_calendar(feed):
    """`venue_live_sql` is what is LEFT of that clause, and it is the
    deliberate tool for "nobody should see this room". Removing the
    roster half must not have taken it along -- they were bundled in one
    `_gv_roster_pub()` helper, so a careless delete removes both.
    """
    ids = _in_window(feed)
    feed.execute(text("UPDATE venues SET is_live = 0 WHERE id = 8610"))
    feed.commit()
    try:
        assert ids["hand"] not in _pub_ids(_public(feed))
        assert ids["open"] in _pub_ids(_public(feed)), (
            "the other venue went with it -- the clause is too broad")
    finally:
        feed.execute(text("UPDATE venues SET is_live = 1 WHERE id = 8610"))
        feed.commit()


def test_the_public_feed_answers_nothing_about_availability(feed):
    """`can_declare_availability` is an artist-side answer that needs a
    named artist, and this feed has neither. Inventing one here would be
    a different rule in a second place -- the shape of the bug this whole
    change is about."""
    _in_window(feed)
    rows = _public(feed)
    rows = rows.get("gigs", rows) if isinstance(rows, dict) else rows
    assert rows, "nothing came back, so this asserts nothing"
    for r in rows:
        assert "can_declare_availability" not in r, r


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
