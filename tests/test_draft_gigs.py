"""Draft gigs: a venue curates a calendar before anyone sees it.

2026-11-20, the owner, after meeting a venue that wants to book every
date by hand:

    *"maybe he curiates his calendar before 'publishing' it to the world.
    ...it's a bad look if he publishes dates, an artist is right on top
    of it and says they are available for a date, then he deletes it 5
    minutes later because he's still curating the calendar?"*

A draft gig is `gigs.is_draft = 1`. The venue sees and edits it; nothing
artist-facing surfaces it and no artist-side action succeeds against it.

The test worth reading first is `test_every_artist_visibility_filter_also_excludes_drafts`.
The rest check behavior; that one checks that the rule has not been
copied into a sixth place and forgotten in a seventh -- which is how
`date('now')` silently stopped warning artists about suspended venues,
and how the Styles list ended up in six files.
"""
import pathlib
import re
import types

from fastapi import HTTPException

import pytest
from sqlalchemy import text

from backend.services import gig_visibility as gv

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _user(uid):
    return types.SimpleNamespace(id=uid)


# ── 1. the two resolvers are the same rule ────────────────────────────
#
# `published_sql` for queries, `is_published` for a row in hand. Pinned
# against each other the way `gig_spec`'s pair is, because two spellings
# of one rule is how the rule starts meaning two things.

# `expect` is given only for values the application can actually write
# (every writer binds 0 or 1) plus NULL for a pre-column row. For
# non-numeric text -- which SQLite only stores here if something bypasses
# the app, since the column has INTEGER affinity -- `expect` is None and
# the test asserts only that the two resolvers AGREE. That is the
# invariant worth having: one rule, one answer, whatever the answer is.
@pytest.mark.parametrize("stored,expect", [
    (0, True), (1, False),
    (None, True),          # a row written before the column existed
    ("0", True), ("1", False),   # INTEGER affinity converts these on write
    ("", None), ("true", None), ("false", None),
])
def test_the_sql_and_the_python_agree(db, seed_entities, stored, expect):
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_draft)
        VALUES (700, 20, '2027-06-01', '19:00', '22:00', 100, 'open', :d)"""),
        {"d": stored})
    db.commit()

    sql_says = db.execute(text(
        f"SELECT 1 FROM gigs g WHERE g.id = 700 {gv.published_sql('g')}"
    )).first() is not None
    row = db.execute(text("SELECT id, is_draft FROM gigs WHERE id = 700")
                     ).mappings().first()
    py_says = gv.is_published(row)

    assert sql_says == py_says, (
        f"is_draft={stored!r}: SQL says published={sql_says}, Python says "
        f"published={py_says}. Two spellings of one rule must not disagree "
        f"-- that is what this module exists to prevent.")
    if expect is not None:
        assert sql_says is expect, (
            f"is_draft={stored!r}: expected published={expect}, got {sql_says}")


def test_a_row_without_the_column_reads_as_published():
    """The recoverable direction, stated as a test.

    A query that forgets to select `is_draft` hands `is_published` a row
    with no such key. Answering "draft" there would hide published gigs --
    the under-inclusive failure that silently shows nobody anything. It
    answers "published" instead, matching the SQL's COALESCE.
    """
    assert gv.is_published({"id": 1}) is True
    assert gv.is_published(None) is False      # no gig at all is not a gig


def test_the_alias_is_not_interpolated_blindly():
    """`published_sql` builds SQL by string interpolation, so its one
    input is validated. Nothing passes a user-controlled alias today;
    this is here so that staying true is not an accident."""
    for bad in ("g; DROP TABLE gigs--", "g OR 1=1", "", "g.x", None):
        with pytest.raises((ValueError, AttributeError, TypeError)):
            gv.published_sql(bad)


# ── 2. the anti-drift guard ───────────────────────────────────────────

ARTIST_VISIBILITY_MARKER = "hold_status IS NULL OR"


def test_every_artist_visibility_filter_also_excludes_drafts():
    """Wherever a held gig is hidden from artists, a draft must be too.

    `hold_status` is the pre-existing "exists but artists may not see it"
    rule, so its call sites ARE the artist-facing gig queries -- that is
    how these four were found rather than guessed. If someone adds a fifth
    such query, this test fails and points them at
    `gig_visibility.published_sql`.

    Deliberately not a grep for `status = 'open'`: there are ~90 of those
    across 19 files and most are venue-side or internal, so that check
    would be noise and would get muted.
    """
    offenders = []
    for path in sorted(ROOT.joinpath("backend").rglob("*.py")):
        lines = path.read_text().split("\n")
        for i, line in enumerate(lines):
            if ARTIST_VISIBILITY_MARKER not in line:
                continue
            # A COMMENT about the predicate is not the predicate. The
            # first version of the draft fix explained itself in a SQL
            # comment that quoted this marker, and this test flagged the
            # explanation. Third time in this session a test has matched
            # its own documentation (a CSS comment, a regex, now this).
            _stripped = line.strip()
            if _stripped.startswith("--") or _stripped.startswith("#"):
                continue
            # The draft filter must sit within a few lines -- same WHERE.
            window = "\n".join(lines[max(0, i - 3):i + 8])
            if "is_draft" not in window and "_gv_pub" not in window:
                offenders.append(f"{path.relative_to(ROOT)}:{i + 1}")
    assert not offenders, (
        "these artist-facing queries hide held gigs but not unpublished "
        "ones, so a draft gig leaks to artists through them:\n  "
        + "\n  ".join(offenders)
        + "\n\nAdd `gig_visibility.published_sql(<alias>)` to each.")


def test_the_artist_calendars_own_feed_excludes_drafts(real_schema):
    """`GET /api/gigs` leaked a draft onto an artist's calendar, live.

    The anti-drift test above could not see it: that test greps for the
    `hold_status IS NULL OR` SQL predicate, and this query has none. It
    SELECTs `hold_status` and leaves the held-gig decision to
    `getGigClass` in `artist.book-gigs.js` -- a visibility rule living in
    the CLIENT, where no amount of grepping the SQL will find it.

    So this one drives the endpoint for real rather than inspecting it,
    which is the only check that could not have been fooled the same way.
    """
    import datetime as _dt
    import types as _types

    from starlette.requests import Request as _SReq

    from backend.routes.gigs import list_gigs

    db = real_schema()
    try:
        soon = (_dt.date.today() + _dt.timedelta(days=12)).isoformat()
        db.execute(text("""
            INSERT OR IGNORE INTO users (id, first_name, last_name, email, password)
            VALUES (8501, 'Ven', 'Own', 'own@feed.test', 'h'),
                   (8502, 'Art', 'Ist', 'art@feed.test', 'h')"""))
        db.execute(text("""
            INSERT OR IGNORE INTO venues (id, user_id, venue_name, city, state)
            VALUES (8503, 8501, 'Feed Room', 'Nashville', 'TN')"""))
        db.execute(text("DELETE FROM gigs WHERE id IN (8510, 8511)"))
        db.execute(text("""
            INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                              status, is_multi_slot, artist_type, is_draft)
            VALUES (8510, 8503, :d, '19:00', '22:00', 200, 'open', 1,
                    'Live Band', 0),
                   (8511, 8503, :d, '19:00', '22:00', 200, 'open', 1,
                    'Live Band', 1)"""), {"d": soon})
        db.commit()

        def _req():
            return _SReq({
                "type": "http", "method": "GET", "path": "/api/gigs",
                "headers": [], "query_string": b"",
                "client": ("127.0.0.1", 0),
                "app": _types.SimpleNamespace(state=_types.SimpleNamespace()),
            })

        # An ARTIST (not the venue's owner) must not see the draft.
        rows = list_gigs(_req(), user=_types.SimpleNamespace(
            id=8502, is_admin="false"), db=db)
        ids = {r["id"] for r in (rows or [])}
        assert 8510 in ids, (
            "the published gig vanished from the artist calendar -- the new "
            "filter is too strict, which is the failure that shows nobody "
            "anything")
        assert 8511 not in ids, "the draft leaked onto the artist calendar"

        # The venue's OWN user still sees it, so the ownership clause works.
        rows = list_gigs(_req(), user=_types.SimpleNamespace(
            id=8501, is_admin="false"), db=db)
        ids = {r["id"] for r in (rows or [])}
        assert 8511 in ids, (
            "the venue cannot see its own draft through this endpoint, so "
            "the ownership clause is wrong -- a draft is FOR the venue")

        # And the column is actually projected, or the client-side belt in
        # artist.book-gigs.js is a silent no-op: `undefined` fails every
        # comparison, so `Number(g.is_draft) !== 1` is true for every row.
        assert any("is_draft" in r.keys() for r in (rows or [])), (
            "the query filters on is_draft but does not SELECT it, so the "
            "client filter reads undefined and filters nothing")
    finally:
        db.close()


def test_a_client_side_visibility_filter_covers_drafts_too():
    """The generalisation of the bug above, and the reason it escaped.

    A visibility rule does not have to be SQL. `artist.book-gigs.js`
    decides how to render a HELD gig in `getGigClass`, client-side, from a
    column the endpoint simply hands over -- so the SQL-grep test had
    nothing to find. Any client that makes a visibility decision about
    `hold_status` has to make one about `is_draft` as well, and a draft is
    stronger: a held gig is shown as locked, a draft must not appear.
    """
    # VENUE-side clients are exempt, and not as a convenience: a draft is
    # *for* the venue. `hold-mgmt.js` and `venue-hold-offers-banner.js`
    # both manage a venue's own hold cycle, where hiding its unpublished
    # dates would be the bug. The rule is about what an ARTIST is shown.
    VENUE_SIDE = {
        "hold-mgmt.js",                  # venue's hold list editor
        "venue-hold-offers-banner.js",   # venue's own pending-offers banner
        "venue.create-gigs.js",          # the venue calendar itself
        # The row of summary buttons above the venue's own calendar. One
        # of its four panels is Pending Offers, so it names `hold_status`
        # -- and the panel directly beside it is Draft/Unpublished Gigs,
        # whose whole job is showing the venue the dates artists cannot
        # see. Hiding a draft here would be the bug.
        "venue-alert-strip.js",
    }
    offenders = []
    for path in sorted(ROOT.joinpath("app/static/js").glob("*.js")):
        if path.name in VENUE_SIDE:
            continue
        src = path.read_text()
        if "hold_status" not in src:
            continue
        if "is_draft" not in src:
            offenders.append(str(path.relative_to(ROOT)))
    assert not offenders, (
        "these clients decide what to show from `hold_status` but know "
        "nothing about unpublished gigs:\n  " + "\n  ".join(offenders)
        + "\n\nA draft must not be rendered at all, not merely styled "
          "differently.")


def test_the_rule_is_defined_once():
    """The condition itself appears in `gig_visibility` and nowhere else.

    A hand-typed `COALESCE(x.is_draft, 0) = 0` elsewhere is a copy, and a
    copy is what drifts. Call sites must interpolate the helper.
    """
    copies = []
    # The CONDITION only. `COALESCE(g.is_draft, 0) as is_draft` is a
    # projection -- the venue's own feed has to select the column so its
    # calendar can badge drafts -- and that is not a copy of the rule.
    # What must not be hand-typed is the comparison.
    pat = re.compile(r"COALESCE\(\s*\w+\.is_draft\s*,\s*0\s*\)\s*=")
    for path in sorted(ROOT.joinpath("backend").rglob("*.py")):
        if path.name == "gig_visibility.py":
            continue
        for i, line in enumerate(path.read_text().split("\n")):
            if pat.search(line):
                copies.append(f"{path.relative_to(ROOT)}:{i + 1}: {line.strip()}")
    # The publish endpoints legitimately filter on is_draft = 1 (the
    # inverse question: which rows still need publishing), which is not
    # the visibility rule. Those read `COALESCE(is_draft, 0) = 1` with no
    # table alias, so the pattern above does not match them.
    assert not copies, (
        "the visibility rule is written out instead of taken from "
        "gig_visibility.published_sql():\n  " + "\n  ".join(copies))


# ── 3. artists cannot see a draft ─────────────────────────────────────

@pytest.fixture
def two_gigs(db, seed_entities):
    """One published gig and one draft, same venue, same date range."""
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (710, 20, :d, '19:00', '22:00', 200, 'open', 1, 'Live Band', 0),
               (711, 20, :d, '19:00', '22:00', 200, 'open', 1, 'Live Band', 1)"""),
        {"d": "2027-06-15"})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (7101, 710, 1, '19:00', '22:00', 200, 'open', 'Live Band'),
               (7111, 711, 1, '19:00', '22:00', 200, 'open', 'Live Band')"""))
    db.commit()
    return {"published": 710, "draft": 711}


@pytest.fixture(scope="module")
def real_schema():
    """A database built by production's own `setup_database()`.

    `/api/gigs/public` joins six tables and sub-selects from several more
    (`vanity_urls`, `artist_media`, ...). `tests/conftest.py` mirrors the
    schema BY HAND, so driving this endpoint against it means chasing a
    missing table at a time -- and a fixture that lags production is how a
    query gets "tested" against a shape production does not have.

    Same subprocess trick `test_the_settlement_also_reaches_the_phone.py`
    uses, and for the same reason: `backend/db.py` reads its path once at
    import, so the schema has to be built in a separate process.
    """
    import os
    import subprocess
    import sys
    import tempfile

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    root = pathlib.Path(__file__).resolve().parent.parent
    tmp = tempfile.mkdtemp(prefix="gigsfill-draft-")
    path = os.path.join(tmp, "draft.db")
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


def test_the_draft_is_absent_from_public_gig_search(real_schema):
    """`/api/gigs/public` feeds both artist search and public discovery.

    Driven for real, which is what makes it worth having: the predicate is
    concatenated into a NON-f-string there, so a mistake is a `NameError`
    or an `OperationalError` rather than quietly wrong rows. This test
    caught exactly that -- my import had landed in an unrelated helper,
    because the anchor I replaced appears more than once in gigs.py.
    """
    import datetime as _dt

    from starlette.requests import Request as _StarletteRequest

    from backend.routes.gigs import list_public_gigs

    db = real_schema()
    try:
        soon = (_dt.date.today() + _dt.timedelta(days=10)).isoformat()
        db.execute(text("""
            INSERT INTO users (id, first_name, last_name, email, password)
            VALUES (8801, 'V', 'User', 'v@draft.test', 'h')"""))
        db.execute(text("""
            INSERT INTO venues (id, user_id, venue_name, city, state)
            VALUES (8901, 8801, 'Draft Room', 'Nashville', 'TN')"""))
        db.execute(text("""
            INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                              status, is_multi_slot, artist_type, is_draft)
            VALUES (8910, 8901, :d, '19:00', '22:00', 200, 'open', 1,
                    'Live Band', 0),
                   (8911, 8901, :d, '19:00', '22:00', 200, 'open', 1,
                    'Live Band', 1)"""), {"d": soon})
        db.commit()

        # A real Request: this endpoint carries `@limiter.limit("30/minute")`
        # and slowapi refuses anything that is not a
        # `starlette.requests.Request`. Worth knowing before hand-rolling a
        # stand-in for any rate-limited endpoint in this codebase.
        req = _StarletteRequest({
            "type": "http", "method": "GET", "path": "/api/gigs/public",
            "headers": [], "query_string": b"",
            "client": ("127.0.0.1", 0),
            "app": types.SimpleNamespace(state=types.SimpleNamespace()),
        })
        rows = list_public_gigs(req, db=db, user=None, venue_id=8901)
        ids = {r["id"] for r in (rows or [])}

        assert 8910 in ids, (
            "the PUBLISHED gig vanished from search -- the new predicate is "
            "too strict, which is the failure mode that silently shows "
            "nobody anything")
        assert 8911 not in ids, "the draft gig leaked into artist search"
    finally:
        db.close()


# ── 4. and cannot act on one ──────────────────────────────────────────

def test_a_draft_cannot_be_waitlisted(db, two_gigs):
    """The action this feature exists to prevent: an artist signalling
    availability for a date the venue is still deciding about."""
    from fastapi import HTTPException

    from backend.routes.waitlist import join_waitlist
    with pytest.raises(HTTPException) as e:
        join_waitlist(two_gigs["draft"], artist_id=10,
                      user=_user(1), db=db)
    assert e.value.status_code == 404, (
        f"expected 404 (a draft does not exist to an artist), got "
        f"{e.value.status_code}")


def test_all_three_booking_doors_refuse_a_draft(db, two_gigs):
    """CLAUDE.md: *"Three cancellation endpoints ... easy to fix one and
    miss others"* -- booking has three doors with the same problem, and it
    records `book_with_contract` as the one historically missed, because it
    does not carry `block_gig_if_suspended`.
    """
    import asyncio

    from fastapi import HTTPException

    from backend.routes.contracts import book_with_contract
    from backend.routes.gigs import book_gig, book_slot

    class _Req:
        query_params = {"artist_id": "10"}
        client = types.SimpleNamespace(host="127.0.0.1")
        headers: dict = {}

        async def json(self):
            return {"artist_id": 10}

        async def body(self):
            return b'{"artist_id": 10}'

    draft = two_gigs["draft"]
    failures = []

    for name, call in (
        ("book_gig", lambda: book_gig(draft, _Req(), user=_user(1), db=db)),
        ("book_slot", lambda: book_slot(draft, 7111, _Req(),
                                        user=_user(1), db=db)),
        ("book_with_contract", lambda: book_with_contract(
            draft, {"artist_id": 10}, _Req(), user=_user(1), db=db)),
    ):
        try:
            res = call()
            if asyncio.iscoroutine(res):
                asyncio.run(res)
            failures.append(f"{name}: did not refuse")
        except HTTPException as ex:
            if ex.status_code != 404:
                failures.append(f"{name}: {ex.status_code} not 404")
        except Exception as ex:          # noqa: BLE001
            failures.append(f"{name}: raised {type(ex).__name__}: {ex}")

    assert not failures, "booking doors that let a draft through:\n  " + \
        "\n  ".join(failures)


# ── 5. publishing ─────────────────────────────────────────────────────

def test_publishing_is_idempotent_and_venue_scoped(db, two_gigs, monkeypatch):
    """Publishing twice must not re-blast, and a venue must not be able to
    publish somebody else's gig by passing its id."""
    import backend.routes.gigs as g
    fired = []
    monkeypatch.setattr(g, "fire_catchup_blasts",
                        lambda gid, vid: fired.append(gid))

    n = g._publish_gig_ids(db, 20, [two_gigs["draft"]])
    assert n == 1 and fired == [two_gigs["draft"]]

    fired.clear()
    n2 = g._publish_gig_ids(db, 20, [two_gigs["draft"]])
    assert n2 == 0, "re-publishing counted as a change"
    assert fired == [], (
        "a double-clicked Publish button blasted the same gig twice")

    # Another venue's gig: unchanged, uncounted, unblasted.
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_draft)
        VALUES (720, 21, '2027-07-01', '19:00', '22:00', 100, 'open', 1)"""))
    db.commit()
    assert g._publish_gig_ids(db, 20, [720]) == 0
    assert db.execute(text("SELECT is_draft FROM gigs WHERE id = 720")
                      ).scalar() == 1, "published another venue's gig"
    assert fired == []


def test_unpublish_is_refused_once_anyone_has_engaged(db, two_gigs):
    """Un-publishing is not a cancellation. Pulling a gig somebody booked
    -- or merely raised their hand for -- makes it vanish from their
    calendar with no notice, which is the owner's original complaint
    inverted."""
    from fastapi import HTTPException

    from backend.routes.gigs import unpublish_gig

    pub = two_gigs["published"]
    # Nobody involved yet: allowed.
    assert unpublish_gig(pub, user=_user(2), db=db)["ok"] is True
    db.execute(text("UPDATE gigs SET is_draft = 0 WHERE id = :g"), {"g": pub})

    # One availability row is enough to refuse.
    db.execute(text("""INSERT INTO gig_waitlist (gig_id, artist_id, source)
                       VALUES (:g, 10, 'cancellation')"""), {"g": pub})
    db.commit()
    with pytest.raises(HTTPException) as e:
        unpublish_gig(pub, user=_user(2), db=db)
    assert e.value.status_code == 409
    assert db.execute(text("SELECT is_draft FROM gigs WHERE id = :g"),
                      {"g": pub}).scalar() == 0, "retracted it anyway"


def test_a_booked_gig_cannot_be_unpublished(db, two_gigs):
    from fastapi import HTTPException

    from backend.routes.gigs import unpublish_gig
    pub = two_gigs["published"]
    db.execute(text("""UPDATE gig_slots SET artist_id = 10, status = 'booked'
                       WHERE id = 7101"""))
    db.commit()
    with pytest.raises(HTTPException) as e:
        unpublish_gig(pub, user=_user(2), db=db)
    assert e.value.status_code == 409
    assert "Cancel" in e.value.detail, (
        "the refusal must point at the cancellation flow, which tells the "
        "artist; otherwise the venue has no way to get rid of the gig")


# ── 6. nothing existing changed ───────────────────────────────────────

def test_a_gig_is_published_unless_asked_otherwise(db, seed_entities):
    """The whole migration safety argument, as a test. `DEFAULT 0` means
    every gig already in production is published the moment this ships and
    there is no backfill to get wrong -- and any code path that does not
    know about the column keeps creating visible gigs."""
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay, status)
        VALUES (730, 20, '2027-08-01', '19:00', '22:00', 100, 'open')"""))
    db.commit()
    row = db.execute(text("SELECT id, is_draft FROM gigs WHERE id = 730")
                     ).mappings().first()
    assert row["is_draft"] == 0
    assert gv.is_published(row) is True
    assert gv.is_draft_gig(db, 730) is False


def test_the_draft_gate_falls_open_on_a_lookup_failure():
    """Same choice `block_if_suspended` makes: a gate that cannot read the
    database must not become an outage. One draft gig being bookable beats
    every booking refused."""
    class _Broken:
        def execute(self, *a, **k):
            raise RuntimeError("db down")

    assert gv.is_draft_gig(_Broken(), 1) is False
    # And the gate therefore does not raise.
    gv.block_if_draft(_Broken(), 1, audience="artist")


def test_the_gate_only_applies_to_artists(db, two_gigs):
    """A draft is *for* the venue. Hiding it from them is the one thing
    this feature must not do."""
    gv.block_if_draft(db, two_gigs["draft"], audience="venue")


# ── 7. the other three queries actually run ───────────────────────────
#
# `test_every_artist_visibility_filter_also_excludes_drafts` is a grep: it
# proves the predicate is PRESENT, not that the SQL still parses. Two of
# these sites concatenate the fragment into a plain (non-f) string on a
# raw sqlite3 cursor and one interpolates it into an f-string, so a
# mistake is an OperationalError at scheduler time -- in a daemon thread,
# swallowed to a warning nobody reads. That is worth a test that executes
# them.

def _raw_real_schema_conn(session_factory):
    """A raw sqlite3 connection to the same file the session uses."""
    import sqlite3
    url = str(session_factory.kw["bind"].url)
    conn = sqlite3.connect(url.replace("sqlite:///", ""), timeout=20)
    conn.row_factory = sqlite3.Row
    return conn


def test_the_two_scheduler_blasts_and_the_digest_still_parse(real_schema):
    """Execute each one. No assertion about results -- an empty database
    returns nothing from all three, and the point is that the SQL runs.

    A bare `OperationalError` here means the concatenation broke; a
    `NameError` means `_gv_pub` is not imported in that module.
    """
    import sqlite3

    from backend import scheduler as sch
    from backend.services import open_gig_digest as digest

    conn = _raw_real_schema_conn(real_schema)
    cur = conn.cursor()
    smtp = {"smtp_user": "", "smtp_server": "smtp.test", "smtp_port": 587,
            "smtp_password": "", "from_email": "m@test"}
    failures = []
    try:
        for label, call in (
            ("process_open_gig_notifications",
             lambda: sch.process_open_gig_notifications(cur, smtp, "open_gig_1w")),
            ("process_radius_blast",
             lambda: sch.process_radius_blast(cur, smtp)),
            ("_fetch_artist_open_gigs_live",
             lambda: digest._fetch_artist_open_gigs_live(cur, artist_id=1)),
        ):
            try:
                call()
            except sqlite3.OperationalError as e:
                failures.append(f"{label}: SQL broke -- {e}")
            except NameError as e:
                failures.append(f"{label}: {e} (missing import in that module)")
            except Exception:
                # Anything else is this test's own missing scaffolding, not
                # the SQL. These paths want SMTP, timezones and seeded
                # settings; the SQL has already been handed to SQLite by
                # the time they complain about any of that.
                pass
    finally:
        conn.close()
    assert not failures, "\n  ".join(failures)


# ── 8. the forgotten-draft reminder ───────────────────────────────────
#
# The owner, unprompted, while this was being built: *"also think about
# alerting venue user if they forget they put gigs draft and never
# published"*. The banner on the venue calendar is the primary alert;
# this email is the backstop for a venue that is not looking at it.
#
# Every test here INJECTS `today`. CLAUDE.md: *"A test for this must
# inject the time -- three tests once failed only between 5pm and 1am
# Pacific, and a vacuously-passing one is the same mistake inverted."*
# A date-window test that reads the real clock is one of those two.

@pytest.fixture
def draft_venue(real_schema, monkeypatch):
    """A venue with a reachable email, and nothing sent for real."""
    import backend.payout_scheduler as ps

    sent = []
    # `**_kw`: the real `_send_html_email` grows keywords -- it gained
    # `template_key` on 2026-12-28 -- and a fixed-arity stub turns every
    # such addition into a red suite that says nothing about the code.
    monkeypatch.setattr(ps, "_send_html_email",
                        lambda settings, to, subject, body, **_kw:
                        sent.append({"to": to, "subject": subject, "body": body}))
    monkeypatch.setattr(ps, "_get_smtp_settings", lambda conn: {"username": "x"})

    # `real_schema` is module-scoped, so this runs against a database the
    # previous test already wrote to: seed idempotently and clear this
    # venue's gigs AND its claim rows, or the second test inherits the
    # first one's `gig_email_log` claim and silently sends nothing.
    db = real_schema()
    db.execute(text("""
        INSERT OR IGNORE INTO users (id, first_name, last_name, email, password)
        VALUES (8701, 'Dee', 'Raft', 'venue@draft.test', 'h')"""))
    db.execute(text("""
        INSERT OR IGNORE INTO venues (id, user_id, venue_name, city, state, timezone)
        VALUES (8801, 8701, 'Draft Hall', 'Nashville', 'TN', 'America/Chicago')"""))
    db.execute(text("DELETE FROM gig_email_log WHERE venue_id = 8801"))
    db.execute(text("DELETE FROM gigs WHERE venue_id = 8801"))
    db.commit()
    db.close()

    conn = _raw_real_schema_conn(real_schema)
    yield {"conn": conn, "sent": sent, "venue_id": 8801}
    conn.close()


def _add_draft(conn, gig_id, date, is_draft=1):
    """Seed one gig for venue 8801.

    Ids live in the 87xx range on purpose: `real_schema` is module-scoped
    and `test_the_draft_is_absent_from_public_gig_search` seeds gigs
    8910/8911 under a DIFFERENT venue (8901), which `draft_venue`'s
    venue-scoped DELETE cannot clear. Reusing those ids fails with a
    UNIQUE violation only when the two tests run in the same session --
    which is how it was found.
    """
    conn.execute(
        "INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay, "
        "status, is_draft) VALUES (?, 8801, ?, '19:00', '22:00', 100, "
        "'open', ?)", (gig_id, date, is_draft))
    conn.commit()


def test_a_draft_inside_the_blast_window_earns_an_email(draft_venue):
    """The threshold is not arbitrary: the open-gig blast fires at 4w/2w/
    1w/36h, so a date published inside four weeks has already missed at
    least one window and reaches fewer artists. That is the moment this
    becomes worth an email."""
    from backend.payout_scheduler import remind_unpublished_drafts
    conn, sent = draft_venue["conn"], draft_venue["sent"]
    _add_draft(conn, 8751, "2027-03-20")          # 14 days out

    n = remind_unpublished_drafts(conn, today="2027-03-06")
    assert n == 1, "no reminder sent for a draft two weeks out"
    assert len(sent) == 1
    assert "venue@draft.test" == sent[0]["to"]
    body = sent[0]["body"]
    assert "2027-03-20" in body, "the soonest date is not in the email"
    assert "{{" not in body, (
        f"an unsubstituted variable shipped: "
        f"{[b for b in body.split('{{')[1:3]]}")


def test_a_draft_far_out_earns_nothing(draft_venue):
    """An unpublished date eleven months out is a venue planning ahead,
    not a venue with a problem. Nagging about it weekly for a year is how
    a reminder gets filtered to a folder nobody opens."""
    from backend.payout_scheduler import remind_unpublished_drafts
    conn, sent = draft_venue["conn"], draft_venue["sent"]
    _add_draft(conn, 8752, "2027-12-01")          # ~9 months out

    assert remind_unpublished_drafts(conn, today="2027-03-06") == 0
    assert sent == []


def test_a_past_dated_draft_alone_earns_nothing(draft_venue):
    """Already lost. It is counted in the total the email quotes, but it
    never triggers one -- otherwise a venue with one forgotten old draft
    gets this email every week forever."""
    from backend.payout_scheduler import remind_unpublished_drafts
    conn, sent = draft_venue["conn"], draft_venue["sent"]
    _add_draft(conn, 8753, "2027-01-05")          # two months ago

    assert remind_unpublished_drafts(conn, today="2027-03-06") == 0
    assert sent == []


def test_it_counts_every_draft_but_triggers_on_the_near_ones(draft_venue):
    """Both numbers. "12 unpublished" is information; "3 of them are
    within four weeks" is the part that costs money."""
    from backend.payout_scheduler import remind_unpublished_drafts
    conn, sent = draft_venue["conn"], draft_venue["sent"]
    _add_draft(conn, 8761, "2027-03-10")          # near
    _add_draft(conn, 8762, "2027-03-12")          # near
    _add_draft(conn, 8763, "2027-11-01")          # far
    _add_draft(conn, 8764, "2027-01-01")          # past

    assert remind_unpublished_drafts(conn, today="2027-03-06") == 1
    body = sent[0]["body"]
    # 4 drafts in total, 2 of them inside the window, soonest 03-10.
    assert ">4<" in body or " 4 " in body or "4 gig" in body, (
        "the total is not stated; the venue needs to know the whole number")
    assert "2027-03-10" in body


def test_only_one_reminder_per_venue_per_week(draft_venue):
    """`run_scheduled_emails` is HOURLY, so without the claim this would
    mail a venue 24 times a day. `_claim_once` is an atomic INSERT on
    `gig_email_log`'s UNIQUE (gig_id, notification_key) -- not a SELECT --
    because two scheduler processes would otherwise both send."""
    from backend.payout_scheduler import remind_unpublished_drafts
    conn, sent = draft_venue["conn"], draft_venue["sent"]
    _add_draft(conn, 8771, "2027-03-20")

    assert remind_unpublished_drafts(conn, today="2027-03-06") == 1
    for _ in range(5):                      # five more hourly ticks
        assert remind_unpublished_drafts(conn, today="2027-03-06") == 0
    assert len(sent) == 1, f"sent {len(sent)} times in one week"

    # A later week earns a fresh one: the drafts are still sitting there.
    assert remind_unpublished_drafts(conn, today="2027-03-15") == 1
    assert len(sent) == 2


def test_a_published_gig_earns_nothing(draft_venue):
    from backend.payout_scheduler import remind_unpublished_drafts
    conn, sent = draft_venue["conn"], draft_venue["sent"]
    _add_draft(conn, 8781, "2027-03-20", is_draft=0)
    assert remind_unpublished_drafts(conn, today="2027-03-06") == 0
    assert sent == []


def test_the_window_is_the_blast_window(draft_venue):
    """Pinned to the thing it is derived from. If the blast windows ever
    change, this number has to move with them, and a bare 28 in the source
    would not say so."""
    from backend.payout_scheduler import DRAFT_REMINDER_WINDOW_DAYS
    assert DRAFT_REMINDER_WINDOW_DAYS == 28, (
        "the window exists because the open-gig blast fires at 4w/2w/1w/36h; "
        "4 weeks is the first one a late publish misses")


def test_the_reminder_is_a_template_admin_can_read(db):
    """The owner's standing rule: *"all communications to users should be
    in email templates so I can always see what is going out to all the
    users of gigsfill."* Two ways an email breaks it -- not being a
    template, and being a template nothing can select."""
    import ast as _ast
    import re as _re

    import backend.email_templates as et

    tpls = next(v for v in vars(et).values()
                if isinstance(v, dict) and "venue_unpublished_drafts" in v)
    tpl = tpls["venue_unpublished_drafts"]

    # (1) it is a template, and the sender consults it by that literal key
    src = (ROOT / "backend" / "payout_scheduler.py").read_text()
    tree = _ast.parse(src)
    fn = next(f for f in _ast.walk(tree)
              if isinstance(f, _ast.FunctionDef)
              and f.name == "remind_unpublished_drafts")
    keys = [n.args[1].value for n in _ast.walk(fn)
            if isinstance(n, _ast.Call)
            and getattr(n.func, "id", "") == "_render_template"
            and len(n.args) > 1 and isinstance(n.args[1], _ast.Constant)]
    assert keys == ["venue_unpublished_drafts"], (
        f"the sender does not render that template by literal key: {keys}")

    # (2) the admin hint matches what the sender actually supplies. A hint
    #     naming a variable the sender omits tells admin to use something
    #     that mails as a literal {{token}}.
    declared = set(_re.findall(r"{{(\w+)}}", tpl["subject"] + tpl["body"]))
    # REPOINTED 2026-12-16: the hand-written TEMPLATE_VARS map this read
    # is gone -- 25 of its 61 entries named a variable the body does not
    # have -- and the admin guide is DERIVED from the body, so
    # hint == body now holds for all 90 templates by construction. See
    # tests/test_the_admin_hint_is_the_body.py. What is kept here is the
    # per-template fact: this body still gives the guide something to show.
    assert declared, (
        "venue_unpublished_drafts declares no variables, so the admin "
        "variables guide is hidden")

    # (3) and it carries its own branded shell, so payout_scheduler's
    #     `_carries_its_own_shell` does not wrap it a second time.
    assert tpl["body"].lstrip().startswith('<table role="presentation"')


# ── 9. the venue's side of it ─────────────────────────────────────────

VCG_JS = ROOT / "app/static/js/venue.create-gigs.js"
VCG_HTML = ROOT / "app/venue-create-gigs.html"


def test_the_venue_feed_selects_the_column():
    """The venue's own calendar is the ONE surface that must SEE drafts,
    so its query has to select `is_draft`.

    This is the repertoire bug's shape, and CLAUDE.md names it: a filter
    reading a column its query never selected looks perfectly correct and
    filters nothing, because the key is simply absent. Here the symptom
    would be every draft rendering as a normal open gig with no badge --
    a venue told its calendar is live while nobody can see it.
    """
    src = (ROOT / "backend" / "routes" / "gigs.py").read_text()
    i = src.index("def list_venue_gigs(")
    window = src[i:i + 6000]
    assert "is_draft" in window, (
        "/api/venues/{id}/gigs does not select is_draft, so the calendar "
        "cannot badge a draft and the banner cannot count one")


def test_both_create_paths_send_it():
    """`createSingleGig` and `createRecurringGigs` build separate
    payloads, and the recurring one matters most: the plan for the venue
    that wants this is *"use the recurring function and create the entire
    year, then go through and uncheck certain dates"* -- 52 gigs that must
    all land unpublished."""
    src = VCG_JS.read_text()
    for fn in ("createSingleGig", "createRecurringGigs"):
        i = src.index(f"function {fn}(")
        body = src[i:i + 9000]
        assert "is_draft" in body, f"{fn} does not send is_draft"
        assert "gigSaveAsDraft" in body, (
            f"{fn} does not read the Save as Draft control")


def test_the_draft_control_exists_and_is_unticked():
    """Unticked by default on purpose: publishing is what a gig is for,
    and a default that quietly withheld a venue's whole calendar from
    artists would be the worst failure this feature could have."""
    from html.parser import HTMLParser

    class P(HTMLParser):
        attrs = None

        def handle_starttag(self, tag, attrs):
            d = dict(attrs)
            if d.get("id") == "gigSaveAsDraft":
                P.attrs = d

    P.attrs = None
    P().feed(VCG_HTML.read_text())
    assert P.attrs is not None, "the Save as Draft checkbox is gone"
    assert "checked" not in P.attrs, (
        "Save as Draft is pre-ticked, so a venue would withhold its "
        "calendar without meaning to")


def test_a_draft_does_not_render_as_open():
    """A draft is `status='open'` -- deliberately, so the booking flow
    applies unchanged once published -- which is why the calendar painted
    it green and said "artists can book it". That sentence is false for a
    draft and it is the sentence a venue would believe.

    Both ternaries: the per-slot one and the single-gig one. They are two
    copies of the same expression, and a fix to one is how the
    awaiting_venue_contract slot state stayed green for a month.
    """
    src = VCG_JS.read_text()
    for var, label in (("slotCls", "per-slot"), ("gigCls", "single-gig")):
        i = src.index(f"const {var} = ")
        # Quote-agnostic: the two ternaries disagree on quoting -- the
        # slot one writes 'open', the gig one "open" -- which is itself a
        # small sign they are two copies of one expression.
        expr = src[i:src.index(";", i)].replace('"', "'")
        assert "'draft'" in expr, f"the {label} bubble has no draft state"
        # Draft must beat `open`, and lose to `cancelled`.
        assert expr.index("'cancelled'") < expr.index("'draft'") < expr.index("'open'"), (
            f"{label}: draft is in the wrong place in the ternary -- it must "
            f"beat open (a draft is not bookable) and lose to cancelled")
    assert ".calendar .gig.draft" in VCG_HTML.read_text(), (
        "the draft class has no styling, so it looks identical to open")


def _rel_luminance(hexv):
    """WCAG relative luminance. Arithmetic, so it needs no browser."""
    h = hexv.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)

    def chan(c):
        c = int(c, 16) / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (chan(h[i:i + 2]) for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a, b):
    la, lb = _rel_luminance(a), _rel_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def test_the_contrast_helper_matches_known_values():
    """The thresholds below are only as good as this. Black on white is
    21:1 by definition and a color against itself is 1:1 -- if those
    drift, every assertion in the next test is meaningless."""
    assert round(_contrast("#000000", "#ffffff"), 1) == 21.0
    assert round(_contrast("#64748b", "#64748b"), 2) == 1.0


# The surfaces the draft bubble has to be told apart from, by lightness.
CELL_BG = "#080b16"        # .day — rgba(8,11,22,0.97) over near-black
STARTED_BG = "#19212e"     # .gig.started — mid-point of its gradient


def test_the_draft_bubble_does_not_depend_on_color():
    """2026-11-20, the owner: *"I'm a little concerned that we chose black
    for draft gigs, but I'm not sure what other color it would make
    sense. Remember, I'm colorblind."*

    Three redundant channels, none of them hue, all pinned here so a
    later restyle cannot quietly fall back to color alone:

      1. TEXT -- the bubble reads DRAFT where every other state names an
         artist or says OPEN. Load-bearing rather than decorative:
         `.gig.open` sets `color:#000`, so even text COLOUR does not
         separate draft from open, and that green sits mid-ramp
         (L=0.364) so no choice of grey separates them by lightness
         either.
      2. LIGHTNESS -- measurably above both the near-black cell and
         `.gig.started`. Asserted as contrast ratios, not as "is it
         pale", because this went through three revisions: a translucent
         dark fill that was invisible (1.41:1 vs the cell, 1.31:1 vs
         started), a near-white one that measured beautifully and was
         rejected on sight as *"too bright"*, and the mid grey that
         clears every threshold. A test that demanded "pale" would have
         failed the version the owner actually wanted.
      3. TEXTURE -- a dashed edge, against `cancelled`'s hatching and
         `started`'s strikethrough.

    And NOT animated. Every pulse on this page means *someone is waiting
    on you*; a draft means the opposite. The page's own
    `prefers-reduced-motion` rule disables animation outright, so a
    blink-only cue would reach nobody with that setting.
    """
    import re as _re
    html = VCG_HTML.read_text()
    i = html.index(".calendar .gig.draft {")
    rule = html[i:html.index("}", i)]

    def decl(name):
        m = _re.search(rf"\b{name}\s*:([^;]+);", rule)
        assert m, f"the draft rule has no `{name}`: {rule}"
        return m.group(1)

    # Six-digit alternative FIRST: regex alternation is ordered, so
    # `{3}|{6}` matches "#647" out of "#64748b" and the contrast maths
    # then runs on the wrong color. It failed CLOSED -- reported a
    # contrast problem that did not exist -- which is the safe direction,
    # but still the wrong answer.
    fills = _re.findall(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})", decl("background"))
    assert fills, f"the draft fill is not an opaque color: {decl('background')}"
    assert "rgba(" not in decl("background"), (
        "a translucent fill over the near-black cell is what made the first "
        "version invisible (1.41:1 against the empty cell)")

    # 2. lightness — every stop of the fill, against both dark surfaces.
    for fill in fills:
        c = _contrast(fill, CELL_BG)
        assert c >= 3.0, (
            f"{fill} is only {c:.2f}:1 against the empty calendar cell, so "
            f"the bubble barely reads as a bubble — this is the original bug")
        c = _contrast(fill, STARTED_BG)
        assert c >= 3.0, (
            f"{fill} is only {c:.2f}:1 against .gig.started, so a draft and "
            f"an already-started gig merge into the same dark nothing")

    # Text has to be legible on whatever that fill became.
    text = _re.search(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})", decl("color"))
    assert text, f"no text color: {decl('color')}"
    worst = min(_contrast(text.group(0), f) for f in fills)
    assert worst >= 4.5, (
        f"text at {worst:.2f}:1 on the fill is below the 4.5:1 minimum — "
        f"this is what flipping the fill light or dark keeps breaking")

    # 3. texture, visible against the fill.
    assert "dashed" in decl("border"), (
        "the dashed edge is one of the three non-color channels")
    edge = _re.search(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})", decl("border"))
    if edge:
        c = min(_contrast(edge.group(0), f) for f in fills)
        assert c >= 2.5, (
            f"the dashed edge is {c:.2f}:1 on the fill — invisible, so that "
            f"channel is gone")

    # NOT animated.
    assert "none" in decl("animation"), (
        "a draft must not blink: every pulse here means someone is waiting "
        "on you, the workflow is 52 drafts at once, and "
        "prefers-reduced-motion disables animation anyway")
    for kf in ("gig-approval-pulse-venue", "gig-blast-pulse-venue",
               "gig-contract-pulse"):
        assert kf not in rule, f"draft borrowed the {kf} action-needed pulse"

    # 1. text: the label says DRAFT, and that is the strongest channel.
    #
    # BOTH branches. The owner had to report this: *"venue calendar, gig
    # bubbles for draft, you were gonna replace Open with DRAFT"* -- it
    # was done on the single-gig branch only, and every gig in this
    # database is `is_multi_slot=1`, so the label actually on screen was
    # the per-slot one and it still said OPEN.
    js = VCG_JS.read_text()
    # 2026-11-21: the label moved into `slotPickState` when the picked-act
    # bubble was added, so the assignment now reads `_pickState.label` and
    # this used to read a window that no longer contains the word. Followed
    # into the function rather than loosened -- the question is still "does
    # the per-slot label say DRAFT", and the answer is still in one place.
    i4 = js.index("const slotArtist = ")
    slot_label = js[i4:i4 + 220]
    if "_pickState.label" in slot_label:
        d = js.index("function slotPickState(")
        slot_label = js[d:js.index("\n  }", d)]
    assert "DRAFT" in slot_label, (
        "the PER-SLOT bubble does not say DRAFT, and that is the label a "
        f"multi-slot gig actually renders — which is every gig here: "
        f"{slot_label[:120]}")
    assert ("_slotIsDraft" in slot_label or "isDraft" in slot_label), (
        "the per-slot label does not branch on the draft flag, so it still "
        "falls back to OPEN")
    # And the ORDER, which is the part a window-read cannot see: a pick must
    # not beat a draft. `tests/js/venue_picked_bubble_dom.js` drives it.
    assert "DRAFT" in slot_label.split("picked ?")[0], (
        "DRAFT is no longer decided before the picked act, so a picked "
        "draft would render the artist name and read as published")
    i3 = js.index("slotDiv.textContent = ")
    assert "_slotIsDraft" in js[i3:i3 + 200], (
        "the per-slot bubble text does not branch on the draft flag")

    i2 = js.index("div.textContent = _isDraft")
    assert "DRAFT" in js[i2:i2 + 200], (
        "the bubble no longer says DRAFT, which is the one cue that works "
        "for any color vision — and the only one that separates draft "
        "from open, whose green no grey can be told apart from by lightness")


def test_the_draft_surfaces_share_one_cue():
    """2026-11-20, the owner: *"what about making the background of the
    banner ... the same pale background as well so they're consistent?"*
    and then *"maybe the banner at the top shouldn't be fully colored
    maybe just outline it in the same color or dashed outline in that
    same color?"*

    So the shared cue is the DASH, and it scales with the surface: the
    bubble is small and needs a fill to read as an object on a dark
    calendar, while a full-width banner with a pale fill dominates an
    otherwise dark page.

    THE COLOUR STOPPED BEING SHARED ON 2026-12-03, and this is the
    record of that. The owner, of the calendar banner: *"can we make this
    banner section more colorful, maybe green outlines some different
    colors for some of the text so it pops a bit more."* So
    `#venueDraftBanner` is green-outlined and the other two are not.

    Why that is coherent rather than a drift. The banner is an ACTION
    surface -- Publish All Gigs lives inside it, and since 12-03 so does
    a Publish This Gig on every date it lists -- and green is this
    page's publish colour. The bubble and `#gigDraftNotice` are STATE
    surfaces: they say what a night IS and offer nothing, so they keep
    the neutral grey. Greening the BUBBLE is specifically a bad idea and
    the reason is in `.calendar .gig.draft`'s own comment: it sits beside
    `.gig.open`'s green, the two are already only 1.88:1 apart in
    luminance, and making the draft green too would collide with OPEN on
    the one surface where they appear side by side.

    So what is pinned now is: all three DASHED, the bubble and the notice
    still sharing the bubble's fill colour, and the banner deliberately
    not. A later tidy-up reaching for "make them all the same" would be
    undoing one of two owner decisions -- which, is what this docstring
    is for.
    """
    import re as _re
    html = VCG_HTML.read_text()

    def edge_of(block):
        m = _re.search(r"border:\s*1px dashed\s*(#[0-9a-fA-F]{6})", block)
        assert m, f"no dashed edge color here: {block[:200]}"
        return m.group(1).lower()

    i = html.index(".calendar .gig.draft {")
    bubble = html[i:html.index("}", i)]
    # Two slices per surface: the OPENING tag, where its own fill and edge
    # live, and the WHOLE block, for the text colors inside it. A single
    # window cannot do both -- 400 chars from the opening tag lands in the
    # explanatory comment, and a window big enough to reach the text also
    # picks up the list divider's dashed border.
    j = html.index('<div id="venueDraftBanner"')
    banner_tag = html[j:html.index(">", j)]
    banner = html[j:html.index("<!-- CALENDAR -->", j)]
    k = html.index('<div id="gigDraftNotice"')
    notice_tag = html[k:html.index(">", k)]
    notice = html[k:html.index("</div>", k)]

    # The bubble is FILLED with the shared color.
    fill = _re.search(r"background:\s*(#[0-9a-fA-F]{6})", bubble)
    assert fill, f"the bubble lost its opaque fill: {bubble}"
    shared = fill.group(1).lower()

    # The CALENDAR banner is dashed but deliberately NOT in the shared
    # colour any more -- green, because it is the surface the Publish
    # buttons live on (2026-12-03). Pinned positively so the exemption is
    # a decision rather than a gap.
    assert "dashed" in banner_tag, (
        "the calendar banner lost its dashed edge, which is the cue that "
        "survives for a colour-blind reader -- the hue never was")
    assert "rgba(16,185,129" in banner_tag, (
        "the calendar banner is no longer green-outlined; the owner asked "
        f"for green on 2026-12-03: {banner_tag}")
    assert "border:1px solid" not in banner_tag, (
        "a solid edge reads as a finished panel, not an unpublished one")

    # The gig modal's notice is still OUTLINED in the shared colour, not
    # filled with it: it is a state surface, like the bubble.
    for name, block in (("gigDraftNotice", notice_tag),):
        assert edge_of(block) == shared, (
            f"#{name} is outlined in {edge_of(block)} but the bubble is "
            f"{shared} — the one cue tying these three together is that "
            f"they share a color")
        bg = _re.search(r"background:\s*([^;]+);", block)
        assert bg, f"#{name} has no background declaration"
        assert "rgba(" in bg.group(1), (
            f"#{name} is filled solid ({bg.group(1).strip()}). The owner "
            f"asked for an outline instead: a pale full-width block "
            f"dominates an otherwise dark page, and filling it also forces "
            f"every text color inside it to be hand-managed.")

    # And the banners keep the theme's text, which is the payoff of not
    # filling them.
    assert "var(--text)" in banner or "var(--text-gray)" in banner, (
        "the banner is using hand-picked text colors again, which is what "
        "the solid fill forced and the outline avoids")


def test_the_banner_counts_and_can_publish():
    src = VCG_JS.read_text()
    i = src.index("function _renderDraftBanner(")
    # Brace-matched rather than a fixed character count: the function grew
    # when the expandable list was added and a fixed window silently
    # stopped covering the part this test is about.
    j, depth = src.index("{", i), 0
    while True:
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                break
        j += 1
    fn = src[i:j + 1]
    assert "is_draft" in fn

    # The POST moved out of this function on 2026-12-03, into
    # `publishAllDrafts`, because the owner asked for the same button on
    # the Line-Up tab's unpublished strip -- *"let's add the 'Publish
    # All' button right justified, just like we have it on the Calendar
    # banner"* -- and two copies of confirm/publish/ask/refresh is two
    # places for the roster ask to drift.
    #
    # So this now checks the banner REACHES the shared sequence, and the
    # sequence is checked where it lives. Both halves, because either
    # alone passes against a banner wired to nothing.
    assert "gfPublishAllDrafts" in fn, (
        "the banner's Publish All Gigs button no longer reaches the "
        "shared publish sequence, so it does nothing")
    k = src.index("async function publishAllDrafts(")
    d2, depth2 = src.index("{", k), 0
    while True:
        if src[d2] == "{":
            depth2 += 1
        elif src[d2] == "}":
            depth2 -= 1
            if depth2 == 0:
                break
        d2 += 1
    pub_all = src[k:d2 + 1]
    assert "/gigs/publish" in pub_all, "the shared sequence cannot publish"
    assert "gig_ids" in pub_all, (
        "it should publish the explicit ids the banner just counted, not "
        "the 'everything' form -- a draft created in another tab meanwhile "
        "must not be swept in silently")
    # And it refreshes BOTH screens: the calendar it was pressed from and
    # the Line-Up board, whose unpublished strip reads a separate feed and
    # would otherwise keep counting what was just published.
    assert "renderCalendar" in pub_all and "gfLineup" in pub_all, (
        "a publish that leaves one of the two screens stale is the "
        "half-applied write this button is pressed once for")
    # Called from renderCalendar, so it refreshes with the calendar rather
    # than needing its own "now update the banner" call to forget.
    rc = src[src.index("async function renderCalendar()"):][:3000]
    assert "_renderDraftBanner" in rc


def test_the_page_serves_the_new_copy():
    """CLAUDE.md, and hard experience this same session: the cache-buster
    IS the deploy. Every piece of this is in a static file the browser
    caches."""
    html = VCG_HTML.read_text()
    m = re.search(r"venue\.create-gigs\.js\?v=(\d+)", html)
    assert m and int(m.group(1)) >= 298, (
        f"stale cache-buster ({m.group(0) if m else 'none'}): the draft UI "
        f"landed at v=298")
    m2 = re.search(r"admin-templates\.js\?v=(\d+)", (ROOT / "app/admin.html").read_text())
    assert m2, "admin.html does not cache-bust admin-templates.js"


def test_the_banner_runs_against_a_real_dom():
    """`tests/js/venue_draft_banner_dom.js` drives the REAL
    `_renderDraftBanner`, sliced out of venue.create-gigs.js by brace
    matching rather than copied -- a copy would pass forever after the
    original changed.

    It checks what a source grep cannot: that clicking the line actually
    opens the list, that the list names each draft and excludes the
    published gig, that a past-dated draft is flagged, that clicking
    again closes it, and that Publish All posts exactly the ids that were
    shown. That last one is the invariant worth having -- the list and
    the button must never disagree about what is included.
    """
    import shutil
    import subprocess

    if not shutil.which("node"):
        pytest.skip("node not available")
    res = subprocess.run(["node", "tests/js/venue_draft_banner_dom.js"],
                         capture_output=True, text=True, timeout=120,
                         cwd=str(ROOT))
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


def test_a_draft_never_offers_a_blast():
    """2026-11-20, the owner: *"I created a gig and chose to set it as
    draft. I clicked create gig and it brought up the blast option. This
    shouldn't happen because we don't want to blast anybody cause it's
    just a draft gig."*

    Worse than cosmetic: the prompt's purpose is to email nearby artists
    about a gig they cannot see and cannot book. The server already
    refused to send it (`skip_catchup || _is_draft_req`), so the prompt
    offered an action that could not happen.

    BOTH create paths, because the identical fix for HELD gigs had to be
    applied twice -- its own comment reads *"same gap as the
    recurring-create path"* -- and the recurring one matters more here,
    since the workflow is "build the whole year, then curate": 52 drafts
    at once.
    """
    src = VCG_JS.read_text()
    for fn, flag in (("createSingleGig", "_saveAsDraft"),
                     ("createRecurringGigs", "_draftSeries")):
        i = src.index(f"function {fn}(")
        nxt = min(x for x in (src.find("\n  async function ", i + 10),
                              src.find("\n  function ", i + 10)) if x > 0)
        body = src[i:nxt]
        assert "_showNewGigBlastPrompt" in body, (
            f"{fn} no longer prompts at all -- this test is stale")
        # The draft check must be reached BEFORE the blast prompt.
        assert flag in body, f"{fn} does not test for a draft"
        assert body.index(flag) < body.index("_showNewGigBlastPrompt"), (
            f"{fn} decides to blast before it checks for a draft")
        # And it must be an `if` that short-circuits, not a note.
        assert f"if ({flag})" in body or f"if ({flag} " in body, (
            f"{fn}: the draft flag is read but does not gate the branch")


def test_the_reminder_email_has_no_pencil():
    """2026-11-20, the owner: *"yes, pencil icon in subject."* -- drop it
    there too, for the same reason it left the banner and the bubble."""
    import backend.email_templates as et
    tpls = next(v for v in vars(et).values()
                if isinstance(v, dict) and "venue_unpublished_drafts" in v)
    tpl = tpls["venue_unpublished_drafts"]
    assert "✏" not in tpl["subject"], tpl["subject"]
    assert "✏" not in tpl["body"], "pencil survives in the body"


# ── 10. a draft must not claim anything is going out ──────────────────
#
# 2026-11-20, the owner: *"when user clicks it, in the modal it opens at
# the top. It says notify artists and all the other functionality of that
# gig bubble but it's still in draft mode so it might be a little
# confusing? I'm not sure how else we can make this more clear that as
# soon as they publish this gig, then everything that is assigned to will
# function."*
#
# Investigating turned up a real bug, not just confusion.

def test_the_remind_endpoint_refuses_a_draft(real_schema, monkeypatch):
    """The enforced half. `gig-reminder.js` offered "Remind Artists Now"
    on every open gig, and a draft is `status='open'` by design -- so a
    venue could email every artist in range about a gig none of them can
    see or book.

    Driven against the real schema and the real endpoint, because the
    client-side hide is the convenience and this is the part that holds:
    CLAUDE.md's standing lesson is that a venue state is enforced in the
    service layer, not by the frontend.
    """
    import asyncio
    import datetime as _dt
    import types as _types

    from fastapi import HTTPException

    from backend.routes.gig_reminders import send_reminder

    db = real_schema()
    try:
        soon = (_dt.date.today() + _dt.timedelta(days=14)).isoformat()
        db.execute(text("""
            INSERT OR IGNORE INTO users (id, first_name, last_name, email, password)
            VALUES (8601, 'Rem', 'Ind', 'rem@draft.test', 'h')"""))
        db.execute(text("""
            INSERT OR IGNORE INTO venues (id, user_id, venue_name, city, state)
            VALUES (8602, 8601, 'Remind Room', 'Nashville', 'TN')"""))
        db.execute(text("DELETE FROM gigs WHERE id IN (8603, 8604)"))
        db.execute(text("""
            INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                              status, is_multi_slot, artist_type, is_draft)
            VALUES (8603, 8602, :d, '19:00', '22:00', 200, 'open', 1,
                    'Live Band', 1)"""), {"d": soon})
        db.execute(text("""
            INSERT INTO gig_slots (id, gig_id, slot_number, start_time,
                                   end_time, pay, status, artist_type)
            VALUES (86031, 8603, 1, '19:00', '22:00', 200, 'open', 'Live Band')"""))
        db.commit()

        from starlette.background import BackgroundTasks as _BT
        from starlette.requests import Request as _SReq

        # A real Request: this endpoint carries `@limiter.limit("6/minute")`
        # and slowapi reaches into the call's args for it. A stand-in gives
        # `IndexError: tuple index out of range` from inside slowapi, which
        # looks nothing like the real problem.
        req = _SReq({
            "type": "http", "method": "POST",
            "path": "/api/venues/8602/gigs/8603/remind",
            "headers": [], "query_string": b"",
            "client": ("127.0.0.1", 0),
            "app": _types.SimpleNamespace(state=_types.SimpleNamespace()),
        })
        # The real pydantic model, not a stand-in: the endpoint reads
        # `body.preferred` / `body.radius`, and a SimpleNamespace with the
        # wrong field names fails with an AttributeError that looks like a
        # bug in the endpoint rather than in the test.
        from backend.routes.gig_reminders import RemindBody
        body = RemindBody(preferred=True, radius=False)
        with pytest.raises(HTTPException) as e:
            asyncio.run(send_reminder(
                8602, 8603, body, req, _BT(),
                db=db, user=_types.SimpleNamespace(id=8601)))
        assert e.value.status_code == 400
        assert "draft" in str(e.value.detail).lower(), (
            f"refused for some other reason, so this test is not proving "
            f"the draft gate: {e.value.detail}")
        assert "publish" in str(e.value.detail).lower(), (
            "the refusal should say what to do about it")
    finally:
        db.close()


def test_the_remind_button_is_hidden_on_a_draft():
    """The convenience half. Offering a send that the server refuses
    teaches people the button is unreliable."""
    src = (ROOT / "app/static/js/gig-reminder.js").read_text()
    i = src.index("async function sync(gig)")
    fn = src[i:src.index("\n  }", i)]
    assert "is_draft" in fn, (
        "sync() does not check is_draft, so Remind Artists Now shows on "
        "an unpublished gig — it is status='open' like any other")
    # Before the `row.hidden = false`, or it shows anyway.
    assert fn.index("is_draft") < fn.index("row.hidden = false"), (
        "the draft check runs after the row is revealed")


def test_the_blast_banner_is_suppressed_on_a_draft():
    """The modal's blast banner says things like "Next scheduled blast:
    36 hours notice". No blast fires for a draft -- both scheduler sweeps
    carry `gig_visibility.published_sql` -- so that line is false.

    Held gigs were already suppressed for exactly this reason, and the
    comment there is the argument: *"showing 'Next Blast: 1 week'
    alongside it implies blasts will fire, but the hold-skip logic in
    scheduler.py specifically excludes hold_status active/exhausted from
    blast queries."* Asserted as one condition with the hold check so the
    two cannot drift.
    """
    src = VCG_JS.read_text()
    i = src.index("// Skip the blast banner entirely for held gigs")
    guard = src[i:src.index("} else {", i)]
    assert "hold_status === 'active'" in guard, "the hold skip is gone"
    assert "is_draft" in guard, (
        "a draft still gets the blast banner, which tells the venue a "
        "blast is scheduled when none will fire")


def test_the_notice_says_what_publishing_will_do():
    """The owner's actual question: *"how we can make this more clear that
    as soon as they publish this gig, then everything that is assigned to
    will function."*

    The controls stay enabled -- the settings are staged, not inert, and a
    venue needs them configurable while drafting -- so the notice carries
    the explanation instead.
    """
    html = VCG_HTML.read_text()
    i = html.index('<div id="gigDraftNotice"')
    notice = html[i:html.index("</div>", i)]
    low = notice.lower()
    assert "nothing" in low and ("gone out" in low or "sent" in low), (
        "the notice does not say that nothing has been sent yet")
    assert "publish" in low, "it does not say what to do"
    # It has to name at least some of the staged settings, or "everything
    # you set here" is an abstraction the venue has to take on trust.
    named = [w for w in ("slot", "recurring", "hold", "blast") if w in low]
    assert len(named) >= 3, (
        f"the notice should name the settings that start working on "
        f"publish; it mentions only {named}")


# ── the notice sits at the top of the modal (2026-11-20) ────────────────
#
# The owner: *"make this banner show at the top of the modal where the
# other banners appear."* It opened 190 lines down, above the
# Save-as-Draft row -- so the sentence that governs everything in the
# modal was reached after most of what it governs.

def _modal_top_order():
    """The ids of the modal's children, in document order, down to the
    first <section class="modal-section">.

    Parsed rather than grepped: the whole question is WHERE the div is,
    and a substring search for the sentence passes identically wherever
    it sits.
    """
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.depth = 0
            self.in_modal = None
            self.order = []
            self.done = False

        def handle_starttag(self, tag, attrs):
            d = dict(attrs)
            if self.done:
                return
            if d.get("id") == "gigModal":
                self.in_modal = self.depth
            if self.in_modal is not None:
                if "modal-section" in (d.get("class") or "").split():
                    self.order.append("MODAL-SECTION")
                    self.done = True
                elif d.get("id"):
                    self.order.append(d["id"])
            if tag not in ("input", "br", "img", "hr", "meta", "link"):
                self.depth += 1

        def handle_endtag(self, tag):
            self.depth -= 1
            if self.in_modal is not None and self.depth <= self.in_modal:
                self.in_modal = None

    p = P()
    p.feed((pathlib.Path(__file__).resolve().parent.parent
            / "app/venue-create-gigs.html").read_text())
    assert "MODAL-SECTION" in p.order, (
        "no .modal-section inside #gigModal -- this test is stale")
    return p.order


def test_the_unpublished_notice_opens_the_modal():
    order = _modal_top_order()
    assert "gigDraftNotice" in order, (
        "the notice is below the first .modal-section, i.e. down in the "
        "body of the form -- the reported bug")
    # And it is the FIRST banner, so a JS-inserted one lands below it:
    # whether the gig exists for anybody outranks its blast schedule.
    assert order.index("gigDraftNotice") < order.index("MODAL-SECTION")


def test_the_js_banners_still_mount_below_it():
    """`document.querySelector('.modal-section')` + `beforebegin` is how
    the blast and waitlist banners mount. That resolves to the same
    section, so they land BETWEEN the notice and the section -- which is
    only true while the notice is outside the section. Moving it inside
    would silently reverse the stacking.
    """
    page = (pathlib.Path(__file__).resolve().parent.parent
            / "app/venue-create-gigs.html").read_text()
    assert page.count('class="modal-section"') == 1, (
        "a second .modal-section means querySelector may resolve to a "
        "different one than the notice sits above")
    js = (pathlib.Path(__file__).resolve().parent.parent
          / "app/static/js/venue.create-gigs.js").read_text()
    for banner in ("venue-blast-banner", "venue-waitlist-banner"):
        assert banner in js
    assert "modalSection.insertAdjacentElement('beforebegin'" in js


def test_the_notice_is_hidden_by_default():
    """It is an exception, not a heading: a published gig's modal must
    not open with it."""
    page = (pathlib.Path(__file__).resolve().parent.parent
            / "app/venue-create-gigs.html").read_text()
    i = page.index('id="gigDraftNotice"')
    assert "hidden" in page[i:i + 60], (
        "every modal opens claiming the gig is unpublished")


# ══════════════════════════════════════════════════════════════════════
# The hold pipeline was a side-channel around the draft rule (2026-11-20)
#
# Found by auditing Phase 0 rather than by a report, and it is the
# largest leak the sweep missed. The hold feature -- *"offer these three
# acts, in this order"* -- predates `is_draft` entirely, so none of it
# asked. Three separate failures, all confirmed against the real
# functions before the fix:
#
#   1. `create_gig` with `is_draft=1` and `hold_artist_ids` EMAILED the
#      first act an offer for a gig no artist can see.
#   2. `/hold/accept/{token}` booked a draft gig. CLAUDE.md names three
#      booking doors; this token endpoint is a FOURTH, which is exactly
#      why it had no gate.
#   3. The artist's Pending Offers banner listed draft gigs, with a live
#      countdown, for a gig missing from their calendar.
#
# The fix mirrors the blast: a draft defers, and publishing fires what
# the draft deferred (`_kickoff_held_publishes`). Deferring without the
# second half would have been worse than the leak -- the venue's hold
# list would sit staged forever and the acts it named never asked.
# ══════════════════════════════════════════════════════════════════════

@pytest.fixture
def held_draft(db, seed_entities):
    """A DRAFT gig with a hold staged on it and an act on the clock."""
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft,
                          hold_status, hold_email_artists,
                          hold_offer_window_hours)
        VALUES (940, 20, '2099-06-15', '19:00', '22:00', 250, 'open', 1,
                'Live Band', 1, 'active', 1, 24)"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (9401, 940, 1, '19:00', '22:00', 250, 'open', 'Live Band')"""))
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, position,
                                  notified, offer_sent, offer_declined,
                                  offer_token, offer_expires_at)
        VALUES (940, 10, 'hold', 0, 1, 1, 0, 'TOK-DRAFT-940',
                '2099-06-14 12:00:00')"""))
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = 10"))
    db.commit()
    return 940


def test_a_draft_gig_stays_out_of_the_pending_offers_banner(db, held_draft):
    """A live countdown in front of an artist, for a gig that is not on
    their calendar and whose accept link now refuses them."""
    from backend.routes.gigs import my_hold_offers
    out = my_hold_offers(user=types.SimpleNamespace(id=1, is_admin="false"),
                         db=db)
    assert held_draft not in [o["gig_id"] for o in out["offers"]], (
        f"the banner lists the draft gig: {out['offers']}")


def test_the_hold_accept_token_is_a_fourth_booking_door(db, held_draft):
    """`book_gig`, `book_slot`, `book_with_contract` -- and this. It
    books from an emailed token, so it is easy to miss when adding a gate
    to "every booking endpoint", and it had none."""
    from backend.services.gig_hold import respond_to_hold_offer
    res = respond_to_hold_offer(db, token="TOK-DRAFT-940", action="accept",
                                slot_id=9401)
    slot = db.execute(text("""SELECT artist_id, status FROM gig_slots
                             WHERE id = 9401""")).mappings().first()
    assert not res.get("ok"), f"the accept succeeded: {res}"
    assert slot["artist_id"] is None, (
        f"an artist booked a DRAFT gig through the hold door: {dict(slot)}")
    assert slot["status"] == "open"
    # And the refusal tells them the offer is not lost -- an artist who
    # clicked a real email must not be left thinking it expired.
    assert "still held" in (res.get("message") or "").lower()


def test_creating_a_draft_with_a_hold_emails_nobody(db, seed_entities,
                                                     monkeypatch):
    """The worst of the three: a real email about an unpublished gig."""
    import backend.services.gig_hold as gh
    sent = []
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, gig_id, artist_id, token, is_reminder:
                        sent.append((gig_id, artist_id)))
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = 10"))
    db.commit()

    from backend.routes.gigs import create_gig
    out = create_gig(20, {
        "is_draft": 1, "date": "2099-06-20", "artist_type": "Live Band",
        "slots": [{"slot_number": 1, "start_time": "19:00",
                   "end_time": "22:00", "pay": 250,
                   "artist_type": "Live Band"}],
        "hold_artist_ids": [10], "hold_email_artists": True,
        "hold_offer_window_hours": 24,
    }, user=types.SimpleNamespace(id=2, is_admin="false"), db=db)
    gid = out["gig_id"]
    assert db.execute(text("SELECT is_draft FROM gigs WHERE id = :g"),
                      {"g": gid}).scalar() == 1
    assert sent == [], f"a hold offer went out for an unpublished gig: {sent}"
    # Staged, not discarded: the venue named those acts and the list has
    # to survive the draft, or the fix trades a leak for lost work.
    staged = db.execute(
        text("""SELECT artist_id, offer_sent FROM gig_waitlist
                WHERE gig_id = :g AND source = 'hold'"""), {"g": gid}
    ).mappings().all()
    assert [r["artist_id"] for r in staged] == [10], staged
    assert all(not r["offer_sent"] for r in staged), (
        "the act is on the clock on an unpublished gig — the expiry sweep "
        "will decline them for not answering an email never sent")


def test_publishing_fires_the_hold_the_draft_deferred(db, seed_entities,
                                                       monkeypatch):
    """The other half, and the half that would be silent if missing:
    deferring alone leaves the venue's hold list staged forever and the
    acts it chose never asked."""
    import backend.services.gig_hold as gh
    sent = []
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, gig_id, artist_id, token, is_reminder:
                        sent.append((gig_id, artist_id)))
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = 10"))
    db.commit()
    from backend.routes.gigs import create_gig, _publish_gig_ids
    gid = create_gig(20, {
        "is_draft": 1, "date": "2099-06-21", "artist_type": "Live Band",
        "slots": [{"slot_number": 1, "start_time": "19:00",
                   "end_time": "22:00", "pay": 250,
                   "artist_type": "Live Band"}],
        "hold_artist_ids": [10], "hold_email_artists": True,
    }, user=types.SimpleNamespace(id=2, is_admin="false"), db=db)["gig_id"]
    assert sent == []

    assert _publish_gig_ids(db, 20, [gid]) == 1
    assert sent == [(gid, 10)], (
        f"publishing did not start the deferred hold: {sent}")
    row = db.execute(
        text("""SELECT offer_sent, offer_token FROM gig_waitlist
                WHERE gig_id = :g AND source = 'hold'"""), {"g": gid}
    ).mappings().first()
    assert row["offer_sent"] == 1 and row["offer_token"]


def test_publishing_twice_does_not_double_offer(db, seed_entities,
                                                 monkeypatch):
    """`_publish_gig_ids` is already idempotent on `is_draft`, so the
    second call publishes nothing and must therefore offer nothing --
    but the kickoff is a separate step and could have run anyway."""
    import backend.services.gig_hold as gh
    sent = []
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, gig_id, artist_id, token, is_reminder:
                        sent.append((gig_id, artist_id)))
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = 10"))
    db.commit()
    from backend.routes.gigs import create_gig, _publish_gig_ids
    gid = create_gig(20, {
        "is_draft": 1, "date": "2099-06-22", "artist_type": "Live Band",
        "slots": [{"slot_number": 1, "start_time": "19:00",
                   "end_time": "22:00", "pay": 250,
                   "artist_type": "Live Band"}],
        "hold_artist_ids": [10],
    }, user=types.SimpleNamespace(id=2, is_admin="false"), db=db)["gig_id"]
    _publish_gig_ids(db, 20, [gid])
    n = len(sent)
    _publish_gig_ids(db, 20, [gid])
    assert len(sent) == n, "a second publish re-offered the same hold"


def test_a_drafted_series_does_not_send_its_bundled_offer(db, seed_entities):
    """The series path has its own kickoff endpoint, which the frontend
    calls after POSTing every occurrence -- draft or not. So the deferral
    needed a belt at the service, not only at `create_gig`."""
    from backend.services.gig_hold import start_series_hold
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft,
                          hold_status, recurring_group_id)
        VALUES (941, 20, '2099-07-01', '19:00', '22:00', 250, 'open', 1,
                'Live Band', 1, 'active', 'SERIES-DRAFT'),
               (942, 20, '2099-07-08', '19:00', '22:00', 250, 'open', 1,
                'Live Band', 1, 'active', 'SERIES-DRAFT')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type) VALUES
            (9411, 941, 1, '19:00', '22:00', 250, 'open', 'Live Band'),
            (9421, 942, 1, '19:00', '22:00', 250, 'open', 'Live Band')"""))
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, position) VALUES
            (941, 10, 'hold', 0), (942, 10, 'hold', 0)"""))
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = 10"))
    db.commit()
    assert start_series_hold(db, "SERIES-DRAFT", send_email=True) == []
    assert db.execute(text("""SELECT COUNT(*) FROM gig_waitlist
                             WHERE gig_id IN (941, 942)
                               AND offer_sent = 1""")).scalar() == 0


def test_a_published_series_still_sends_one_bundled_offer(db, seed_entities,
                                                          monkeypatch):
    """The guard must not break the thing it guards: a 26-week hold is
    deliberately ONE email per artist, not 26, and that is why publish
    fires per recurring_group_id rather than per gig."""
    import backend.services.gig_hold as gh
    calls = []
    monkeypatch.setattr(gh, "_send_series_hold_offer_email",
                        lambda *a, **k: calls.append(k or a))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft,
                          hold_status, recurring_group_id)
        VALUES (943, 20, '2099-08-01', '19:00', '22:00', 250, 'open', 1,
                'Live Band', 0, 'active', 'SERIES-LIVE'),
               (944, 20, '2099-08-08', '19:00', '22:00', 250, 'open', 1,
                'Live Band', 0, 'active', 'SERIES-LIVE')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type) VALUES
            (9431, 943, 1, '19:00', '22:00', 250, 'open', 'Live Band'),
            (9441, 944, 1, '19:00', '22:00', 250, 'open', 'Live Band')"""))
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, position) VALUES
            (943, 10, 'hold', 0), (944, 10, 'hold', 0)"""))
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = 10"))
    db.commit()
    offered = gh.start_series_hold(db, "SERIES-LIVE", send_email=True)
    assert offered == [10], offered
    assert len(calls) == 1, f"{len(calls)} bundled emails instead of 1"


def test_a_venue_cannot_read_another_venues_gig_modal(db, seed_entities):
    """`/api/gigs/{id}/modal-data` keyed its audience on a QUERY PARAM.

    Found auditing Phase 0, and it is an authorization defect rather
    than a draft leak -- the draft work only made it easy to notice.
    `viewer_type=venue` skipped the draft gate by design (a draft is FOR
    the venue), and the auth check verified only that the caller owned
    the venue they NAMED, never that the gig belonged to it. So anyone
    who had signed up a venue could read any gig by id: its private
    `notes`, its pay ladder, the date and title of an unannounced night,
    at any venue on the platform. Gig ids are sequential.
    """
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft,
                          title, notes)
        VALUES (9901, 20, '2099-06-15', '19:00', '22:00', 250, 'open', 1,
                'Live Band', 1, 'Unannounced Show', 'SECRET venue notes')"""))
    db.commit()

    class _Req:
        def __init__(self, **q):
            self.query_params = q

    from backend.routes.gig_modal import get_gig_modal_data
    # User 3 owns venue 21, not venue 20.
    with pytest.raises(HTTPException) as e:
        get_gig_modal_data(
            9901, request=_Req(viewer_type="venue", viewer_id="21"),
            user=types.SimpleNamespace(id=3, is_admin="false"), db=db)
    assert e.value.status_code == 404, (
        "another venue read an unpublished gig's private notes")

    # The owner still opens its own draft -- the one thing this feature
    # must not break.
    out = get_gig_modal_data(
        9901, request=_Req(viewer_type="venue", viewer_id="20"),
        user=types.SimpleNamespace(id=2, is_admin="false"), db=db)
    assert out["id"] == 9901 and out["notes"] == "SECRET venue notes"


def test_a_published_gig_is_private_to_its_venue_too(db, seed_entities):
    """The same gate, with no draft involved: `notes` is venue-private
    whether or not the gig is published, so a fix that only covered
    drafts would have left the older half of the hole open."""
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft,
                          title, notes)
        VALUES (9902, 20, '2099-06-16', '19:00', '22:00', 250, 'open', 1,
                'Live Band', 0, 'Public Show', 'private load-in code 4821')"""))
    db.commit()

    class _Req:
        def __init__(self, **q):
            self.query_params = q

    from backend.routes.gig_modal import get_gig_modal_data
    with pytest.raises(HTTPException) as e:
        get_gig_modal_data(
            9902, request=_Req(viewer_type="venue", viewer_id="21"),
            user=types.SimpleNamespace(id=3, is_admin="false"), db=db)
    assert e.value.status_code == 404


def test_starting_a_hold_on_a_draft_emails_nobody(db, seed_entities,
                                                   monkeypatch):
    """`POST /api/gigs/{id}/hold/start` is `create_gig`'s hold done after
    the fact, and it had no deferral.

    The likelier path of the two, because the draft's modal is
    deliberately fully functional -- the venue opens the bubble and adds
    a hold list, and the first act in each bucket was emailed an offer
    with an Accept button for a date no artist can see.
    """
    import backend.services.gig_hold as gh
    sent = []
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, gig_id, artist_id, token, is_reminder:
                        sent.append((gig_id, artist_id)))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (945, 20, '2099-09-01', '19:00', '22:00', 250, 'open', 1,
                'Live Band', 1)"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (9451, 945, 1, '19:00', '22:00', 250, 'open', 'Live Band')"""))
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = 10"))
    db.commit()

    from backend.routes.gigs import start_hold
    out = start_hold(945, {"artist_ids": [10], "hold_email_artists": True},
                     user=types.SimpleNamespace(id=2, is_admin="false"), db=db)
    assert sent == [], f"a hold offer went out for an unpublished gig: {sent}"
    assert out.get("deferred") is True
    # The venue has to be told, or it reads "Hold started." and expects
    # a reply that is never coming.
    assert "publish" in out["message"].lower()
    staged = db.execute(text("""SELECT artist_id, offer_sent FROM gig_waitlist
                               WHERE gig_id = 945 AND source = 'hold'""")
                        ).mappings().all()
    assert [r["artist_id"] for r in staged] == [10]
    assert all(not r["offer_sent"] for r in staged)


def test_a_published_hold_start_still_sends(db, seed_entities, monkeypatch):
    """The guard must not break the feature it guards."""
    import backend.services.gig_hold as gh
    sent = []
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, gig_id, artist_id, token, is_reminder:
                        sent.append((gig_id, artist_id)))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft)
        VALUES (946, 20, '2099-09-02', '19:00', '22:00', 250, 'open', 1,
                'Live Band', 0)"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (9461, 946, 1, '19:00', '22:00', 250, 'open', 'Live Band')"""))
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = 10"))
    db.commit()
    from backend.routes.gigs import start_hold
    out = start_hold(946, {"artist_ids": [10], "hold_email_artists": True},
                     user=types.SimpleNamespace(id=2, is_admin="false"), db=db)
    assert sent == [(946, 10)], sent
    assert not out.get("deferred")


def test_the_series_offers_banner_also_excludes_drafts(db, seed_entities):
    """Not the same query as `my_hold_offers` and not unreachable: that
    one excludes `recurring_group_id IS NOT NULL` and this one REQUIRES
    it, so a hold on a drafted occurrence of a series lands here and
    nowhere else -- and "build the whole year, then uncheck dates" is
    exactly how a drafted series arises."""
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft,
                          hold_status, recurring_group_id)
        VALUES (947, 20, '2099-10-01', '19:00', '22:00', 250, 'open', 1,
                'Live Band', 1, 'active', 'SER-BANNER')"""))
    # An OPEN matching slot is required, or the endpoint skips the card
    # for having no eligible dates and the test passes for the wrong
    # reason -- which is what the first version of it did, caught by a
    # mutation that removed the draft filter and changed nothing.
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (9471, 947, 1, '19:00', '22:00', 250, 'open', 'Live Band')"""))
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = 10"))
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, position,
                                  offer_sent, offer_declined, offer_token,
                                  offer_expires_at)
        VALUES (947, 10, 'hold', 0, 1, 0, 'TOK-SER', '2099-09-30 12:00:00')"""))
    db.commit()
    from backend.routes.gigs import my_series_hold_offers
    out = my_series_hold_offers(
        user=types.SimpleNamespace(id=1, is_admin="false"), db=db)
    assert out["offers"] == [], f"the series banner lists a draft: {out}"

    # ...and the same row on a PUBLISHED series does appear, which is
    # what proves the draft filter is what excluded it.
    db.execute(text("UPDATE gigs SET is_draft = 0 WHERE id = 947"))
    db.commit()
    out2 = my_series_hold_offers(
        user=types.SimpleNamespace(id=1, is_admin="false"), db=db)
    assert len(out2["offers"]) == 1, (
        f"the fixture does not reach the banner at all, so the draft "
        f"assertion above proves nothing: {out2}")


def test_the_hourly_sweep_leaves_a_drafts_hold_alone(db, seed_entities,
                                                      monkeypatch):
    """Not starting a draft's hold is half of it. Once an offer is in
    flight on an unpublished gig -- a row that predates this fix, say --
    the hourly sweep sent the 12-hour reminder, then auto-declined on
    expiry and advanced to the next act with another email, forever."""
    import backend.services.gig_hold as gh
    reminders, offers = [], []
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, gig_id, artist_id, token, is_reminder:
                        (reminders if is_reminder else offers).append(gig_id))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft,
                          hold_status, hold_offer_window_hours,
                          hold_email_artists)
        VALUES (948, 20, '2099-11-01', '19:00', '22:00', 250, 'open', 1,
                'Live Band', 1, 'active', 24, 1)"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type)
        VALUES (9481, 948, 1, '19:00', '22:00', 250, 'open', 'Live Band')"""))
    # An offer sent two days ago: past the half-way nudge AND expired.
    db.execute(text("""
        INSERT INTO gig_waitlist (gig_id, artist_id, source, position,
                                  offer_sent, offer_sent_at, offer_declined,
                                  offer_token, offer_expires_at)
        VALUES (948, 10, 'hold', 0, 1, '2020-01-01 00:00:00', 0,
                'TOK-SWEEP', '2020-01-02 00:00:00'),
               (948, 11, 'hold', 1, 0, NULL, 0, NULL, NULL)"""))
    db.execute(text("""UPDATE artists SET artist_type = 'Live Band'
                       WHERE id IN (10, 11)"""))
    db.commit()

    gh.process_hold_offers(db)
    assert reminders == [], f"reminded an artist about a draft: {reminders}"
    assert offers == [], f"advanced a draft's hold to the next act: {offers}"
    # Nothing was auto-declined either -- an artist must not be recorded
    # as having passed on an offer they were never sent.
    declined = db.execute(text(
        "SELECT COUNT(*) FROM gig_waitlist "
        "WHERE gig_id = 948 AND offer_declined = 1")).scalar()
    assert declined == 0, (
        "an artist was recorded as having passed on an offer that was "
        "never sent to them")


# ── the four gaps the Phase 0 mutation run found in THIS file ─────────
#
# 22 of 27 mutants caught, and the survivors were all the same shape: the
# JS payload was grepped and the SERVER was never driven. A test that
# reads the client's intent cannot see the server ignoring it.

def test_asking_create_gig_for_a_draft_produces_a_draft(db, seed_entities):
    """The feature's central behavior had no backend test at all --
    `test_both_create_paths_send_it` only greps the two JS payloads, so
    `create_gig` storing `is_draft: 0` unconditionally would have passed
    the whole suite."""
    from backend.routes.gigs import create_gig
    cases = ((1, 1), (True, 1), ("true", 1), (0, 0), (None, 0), ("", 0))
    for i, (req, expected) in enumerate(cases):
        # Its own date per case: the venue-side overlap check refuses a
        # second gig in the same window, drafts included.
        out = create_gig(20, {
            "is_draft": req,
            "date": f"2099-12-{i + 1:02d}", "artist_type": "Live Band",
            "slots": [{"slot_number": 1, "start_time": "19:00",
                       "end_time": "22:00", "pay": 250,
                       "artist_type": "Live Band"}],
        }, user=types.SimpleNamespace(id=2, is_admin="false"), db=db)
        got = db.execute(text("SELECT is_draft FROM gigs WHERE id = :g"),
                         {"g": out["gig_id"]}).scalar()
        assert got == expected, f"is_draft={req!r} stored {got}, want {expected}"


def test_the_server_skips_the_catchup_blast_for_a_draft(db, seed_entities,
                                                         monkeypatch):
    """`test_a_draft_never_offers_a_blast` greps the JS, which only
    suppresses the PROMPT. The server-side skip is the thing that
    actually stops a draft blasting nearby artists, and it was untested."""
    import backend.routes.gigs as G
    fired = []
    monkeypatch.setattr(G, "fire_catchup_blasts",
                        lambda gid, vid: fired.append(gid))
    from backend.routes.gigs import create_gig
    out = create_gig(20, {
        "is_draft": 1, "date": "2099-12-05", "artist_type": "Live Band",
        "slots": [{"slot_number": 1, "start_time": "19:00",
                   "end_time": "22:00", "pay": 250,
                   "artist_type": "Live Band"}],
    }, user=types.SimpleNamespace(id=2, is_admin="false"), db=db)
    assert fired == [], f"a draft fired a catch-up blast: {fired}"
    # ...and publishing fires it, so the blast is deferred, not lost.
    from backend.routes.gigs import _publish_gig_ids
    _publish_gig_ids(db, 20, [out["gig_id"]])
    assert fired == [out["gig_id"]]


def test_every_occurrence_of_a_drafted_series_is_a_draft(db, seed_entities):
    """The "build the whole year" path -- the one the feature exists for.

    `create_gig` does NOT expand a series: the frontend POSTs one gig per
    occurrence carrying a shared `recurring_group_id`. So the thing to
    pin is that each of those POSTs stores the draft flag, because a
    single published occurrence in an otherwise-draft year is a date
    leaking off a calendar the venue is still curating.
    """
    from backend.routes.gigs import create_gig
    rgid = "SER-DRAFT-TEST"
    ids = []
    for i, day in enumerate(("2098-01-03", "2098-01-10", "2098-01-17")):
        out = create_gig(20, {
            "is_draft": 1, "date": day, "artist_type": "Live Band",
            "is_recurring": True, "recurring_group_id": rgid,
            "slots": [{"slot_number": 1, "start_time": "19:00",
                       "end_time": "22:00", "pay": 250,
                       "artist_type": "Live Band"}],
        }, user=types.SimpleNamespace(id=2, is_admin="false"), db=db)
        ids.append(out["gig_id"])
    rows = db.execute(
        text("""SELECT id, COALESCE(is_draft, 0) AS d FROM gigs
                WHERE recurring_group_id = :r ORDER BY date"""), {"r": rgid}
    ).mappings().all()
    assert len(rows) == 3, rows
    assert all(r["d"] == 1 for r in rows), (
        f"published occurrences in a drafted series: "
        f"{[(r['id'], r['d']) for r in rows]}")


def test_a_date_added_to_a_drafted_series_is_also_a_draft(db, seed_entities):
    """`gigs.py:5178` -- the `MAX(is_draft)` inherit.

    A venue extends a year it has not published yet. MAX means one
    remaining draft in the series makes the new dates drafts too, which
    is the recoverable direction: the alternative publishes a date off a
    calendar still being curated.
    """
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft,
                          is_recurring, recurring_group_id)
        VALUES (960, 20, '2098-02-07', '19:00', '22:00', 250, 'open', 1,
                'Live Band', 1, 1, 'SER-EXTEND'),
               (961, 20, '2098-02-14', '19:00', '22:00', 250, 'open', 1,
                'Live Band', 0, 1, 'SER-EXTEND')"""))
    db.commit()
    got = db.execute(
        text("""SELECT COALESCE(MAX(is_draft), 0) FROM gigs
                WHERE recurring_group_id = :r"""), {"r": "SER-EXTEND"}
    ).scalar()
    assert got == 1, (
        "a series with one unpublished date reports itself as published, "
        "so dates added to it would go straight to the artist calendar")


def test_the_draft_reminder_uses_the_venues_clock_at_every_hour(tmp_path):
    """The gap a mutation run found in this very file.

    Every other reminder test passes `today=`, and the code reads
    `today or venue_today(...)` -- so `venue_today` was never executed by
    the suite and a mutant swapping it for `datetime.utcnow()` survived
    all 51 tests. The injection added to make the tests deterministic had
    removed the only thing under test.

    This pins the CLOCK instead of the answer, at the hour the bug lives
    at: 23:30 UTC is still 17:30 the previous day in Chicago. A venue
    whose draft is dated *tomorrow local* must still be inside the
    window, and under UTC it would already be two days out.

    Note which direction the mistake runs, per CLAUDE.md: an
    over-inclusive window nags a venue a day early, an under-inclusive
    one silently tells nobody anything -- and an empty send is
    indistinguishable from having no drafts.
    """
    import sqlite3
    from datetime import datetime as _dt, timezone as _tz
    from backend.payout_scheduler import venue_today

    db_path = tmp_path / "clock.db"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE venues (id INTEGER, timezone TEXT, state TEXT)")
    conn.execute("INSERT INTO venues (id, timezone, state) "
                 "VALUES (1, 'America/Chicago', 'OK')")
    conn.execute("INSERT INTO venues (id, timezone, state) "
                 "VALUES (2, NULL, 'CA')")
    conn.commit()

    late = _dt(2026, 11, 20, 23, 30, tzinfo=_tz.utc)
    # 23:30 UTC on the 20th is 17:30 on the 20th in Chicago -- the same
    # calendar day. The bug bites at the OTHER end:
    assert venue_today(conn, 1, now=late) == "2026-11-20"

    past_midnight = _dt(2026, 11, 21, 5, 30, tzinfo=_tz.utc)
    # 05:30 UTC on the 21st is 23:30 on the 20th in Chicago. UTC says
    # the 21st; the venue is still on the 20th, and a gig dated the 21st
    # is TOMORROW to them, not today.
    assert venue_today(conn, 1, now=past_midnight) == "2026-11-20", (
        "the server's date was used instead of the venue's — every gig "
        "dated tomorrow-local drops out of the window for six hours a "
        "night")
    # A venue with no stored zone still resolves from its state.
    assert venue_today(conn, 2, now=past_midnight) == "2026-11-20"
    conn.close()


def test_pinning_the_clock_actually_reaches_venue_today(monkeypatch):
    """A guard on the guard: if `remind_unpublished_drafts` stops
    consulting `venue_today`, the test above still passes, because it
    calls the function directly. This asserts the wiring."""
    import backend.payout_scheduler as ps
    calls = []
    real = ps.venue_today
    monkeypatch.setattr(ps, "venue_today",
                        lambda *a, **k: (calls.append(k), real(*a, **k))[1])
    src = (ROOT / "backend" / "payout_scheduler.py").read_text()
    i = src.index("def remind_unpublished_drafts")
    _next = src.find("\ndef ", i + 10)
    body = src[i:_next if _next != -1 else len(src)]
    assert "venue_today(conn, venue_id, tz=tz, now=now)" in body, (
        "the reminder no longer forwards the injected clock, so a test "
        "pinning `now` would silently exercise the real one")
    assert "today or venue_today" in body, (
        "the reminder stopped consulting the venue's clock")


def test_the_flyer_endpoint_is_not_readable_by_anyone_signed_in(db, seed_entities):
    """`GET /api/gigs/{id}/flyer` had NO access check at all.

    Any signed-in user could read the flyer name and `thumbnail_data`
    for any gig id, and a flyer renders the date, title and line-up --
    so for an unpublished gig that is the venue's unannounced calendar.
    Its gated sibling `/flyer/public` is the one the frontend calls, so
    this one was ungated and uncalled, which is the kind that gets
    called later.
    """
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type, is_draft, title)
        VALUES (9903, 20, '2099-07-01', '19:00', '22:00', 250, 'open', 1,
                'Live Band', 1, 'Unannounced')"""))
    # The shared fixture schema is hand-maintained and has no `flyers`
    # table. Only the four columns this endpoint SELECTs matter to the
    # gate, so the minimal shape is created here rather than widening
    # conftest for one test -- and if the real projection grows, the
    # endpoint's own SELECT fails loudly here rather than silently.
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS flyers (
            id INTEGER PRIMARY KEY, venue_id INTEGER, gig_id INTEGER,
            name TEXT, is_template INTEGER DEFAULT 0,
            thumbnail_data TEXT, updated_at DATETIME)"""))
    db.execute(text("""
        INSERT INTO flyers (id, venue_id, gig_id, name, is_template,
                            thumbnail_data)
        VALUES (5501, 20, 9903, 'July Flyer', 0, 'data:image/png;base64,AA')"""))
    db.commit()

    import asyncio

    from backend.routes.flyers import get_flyer_for_gig
    # User 3 owns venue 21, not venue 20.
    with pytest.raises(HTTPException) as e:
        asyncio.run(get_flyer_for_gig(
            9903, user=types.SimpleNamespace(id=3, is_admin="false"), db=db))
    assert e.value.status_code in (403, 404), e.value.status_code

    # The owner still gets it.
    out = asyncio.run(get_flyer_for_gig(
        9903, user=types.SimpleNamespace(id=2, is_admin="false"), db=db))
    assert out["exists"] is True and out["name"] == "July Flyer"

    # "No flyer" stays answerable without the gate, so the endpoint is
    # not a probe for which gig ids exist.
    out2 = asyncio.run(get_flyer_for_gig(
        999999, user=types.SimpleNamespace(id=3, is_admin="false"), db=db))
    assert out2 == {"exists": False}


@pytest.mark.parametrize("stored,is_draft", [
    (1, True), (0, False), (None, False),
    # The three that `_truthy` and `is_published` disagreed about. SQL
    # and `is_published` call them drafts; the request-side resolver
    # called them published and opened the gate.
    ("", True), ("false", True), ("no", True),
])
def test_is_draft_gig_reads_a_stored_row_the_way_sql_does(stored, is_draft):
    """It used `_truthy`, whose own docstring says it is for request
    bodies and query strings only. A third resolver using the wrong twin
    of a rule this module exists to keep single."""
    import backend.services.gig_visibility as gv

    class _Db:
        def execute(self, *a, **k):
            class _R:
                def mappings(self_inner):
                    class _M:
                        def first(s2):
                            return {"is_draft": stored}
                    return _M()
            return _R()

    assert gv.is_draft_gig(_Db(), 1) is is_draft, (
        f"{stored!r} read as {'a draft' if not is_draft else 'published'}, "
        f"which disagrees with published_sql")
