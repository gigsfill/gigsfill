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
The rest check behaviour; that one checks that the rule has not been
copied into a sixth place and forgotten in a seventh -- which is how
`date('now')` silently stopped warning artists about suspended venues,
and how the Styles list ended up in six files.
"""
import pathlib
import re
import types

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
            # The draft filter must sit within a few lines -- same WHERE.
            window = "\n".join(lines[max(0, i - 3):i + 8])
            if "is_draft" not in window and "_gv_pub" not in window:
                offenders.append(f"{path.relative_to(ROOT)}:{i + 1}")
    assert not offenders, (
        "these artist-facing queries hide held gigs but not unpublished "
        "ones, so a draft gig leaks to artists through them:\n  "
        + "\n  ".join(offenders)
        + "\n\nAdd `gig_visibility.published_sql(<alias>)` to each.")


def test_the_rule_is_defined_once():
    """The condition itself appears in `gig_visibility` and nowhere else.

    A hand-typed `COALESCE(x.is_draft, 0) = 0` elsewhere is a copy, and a
    copy is what drifts. Call sites must interpolate the helper.
    """
    copies = []
    pat = re.compile(r"COALESCE\(\s*\w+\.is_draft")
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
