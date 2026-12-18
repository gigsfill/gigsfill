"""A fresh database must not be LAXER than production.

`setup_database()` is what a new deploy gets. Production is what actually
runs. When the two disagree about a constraint, the dangerous direction is
production being STRICTER -- then an INSERT that omits a column passes every
test and 500s live, because nothing in the suite can see the constraint.

Nothing here can read production, which is the point: these are the
constraints production relies on, asserted against the schema this repo
BUILDS, so the drift cannot come back silently.

Why the suite is blind to this on its own. `conftest._real_schema()` reads
`PRAGMA table_info` and composes each column's declaration from its TYPE and
DEFAULT -- it discards the `notnull` flag -- so no NOT NULL that
`setup_database()` declares has ever reached a test database. Same family as
`PRAGMA foreign_keys` being off in a fixture, or an index the fixture never
creates: the constraint IS the bug, so a test that cannot see it passes
against broken code.

Found 2026-12-18 by diffing a freshly-built schema against production. Three
columns were NOT NULL in production and nullable in `backend/db.py`, and one
of those also carried a DEFAULT (`'email'`) that is not among the values the
column accepts at all.
"""
import os
import subprocess
import sqlite3
import sys
import tempfile
import uuid
from pathlib import Path

import pytest


# (table, column) -> why production requires it. A reason, not a label: the
# next person has to be able to tell a decision from an accident.
REQUIRED_NOT_NULL = {
    ("affiliate_payouts", "status"):
        "every retry reads this row's status to decide whether Stripe was "
        "already asked; a NULL status matches none of the arms and parks the "
        "payout for ever",
    ("affiliate_referrals", "link_method"):
        "how a venue came to be attributed is the whole audit trail of an "
        "affiliate credit; a NULL cannot be reconstructed later",
    ("entity_invitations", "invited_by_user_id"):
        "declared NOT NULL in production AND in main.py's copy of this "
        "CREATE; routes/me.py DELETEs these rows on account delete precisely "
        "because the column cannot be NULLed",
}

# Columns whose DEFAULT is load-bearing, with the value production uses.
REQUIRED_DEFAULT = {
    ("affiliate_referrals", "link_method"): "cookie",
    ("affiliate_payouts", "status"): "processing",
}

# Divergences from production that were LOOKED AT and accepted. Each names
# why, so a future diff does not re-raise them -- and each is checked to
# still exist, or the exemption is stale and hiding something.
ACCEPTED_DIVERGENCE = {
    ("users", "is_admin"):
        "prod VARCHAR vs fresh INTEGER -- deliberate. to_admin_bool() in "
        "backend/utils.py handles every historical representation ('true'/"
        "'false', '1'/'0', 1/0, None) and its docstring names INTEGER as the "
        "post-2026-05-08 shape for new deploys",
    ("venues", "review_count"):
        "prod REAL vs fresh INTEGER -- inert. The writer binds a COUNT(), and "
        "a JSON 2.0 parses to the JS Number 2, so nothing renders '2.0'. "
        "artists.review_count is INTEGER on both sides",
    ("onboarding_visits", "visited_at"):
        "prod TIMESTAMP vs fresh DATETIME -- both carry NUMERIC affinity in "
        "SQLite, so this is a spelling difference with no behavior",
}


@pytest.fixture(scope="module")
def built_schema():
    """{table: {column: (type, notnull, default)}} from setup_database().

    Built into a FRESH file of its own, in a subprocess, and that is the
    whole point of this fixture.

    `conftest` points GIGSFILL_DB_PATH at a shared
    `/tmp/gigsfill-test-backend.db` and deliberately leaves it on disk,
    reasoning that *"a stale copy is harmless because the schema is
    additive"*. That is true of the additive parts and false of everything
    else. `_add_columns()` ALTERs new columns in, and each
    `CREATE INDEX IF NOT EXISTS` is its own statement that runs against an
    existing database -- so columns and indexes do reach a stale file. A
    CREATE TABLE's own NOT NULLs, types, defaults and UNIQUEs never do,
    because `CREATE TABLE IF NOT EXISTS` is a no-op the moment the table
    exists. Reading that shared file would therefore test a snapshot of
    whenever it was first created (on 2026-12-18 it still carried a
    declaration two edits old), which is the stale-cache-buster shape: a
    correct assertion with nothing current behind it.

    A subprocess because `backend/db.py` reads GIGSFILL_DB_PATH once, at
    import time, so it cannot be repointed in-process after conftest has
    imported it.
    """
    path = Path(tempfile.gettempdir()) / f"gigsfill-schema-{uuid.uuid4().hex}.db"
    env = dict(os.environ, GIGSFILL_DB_PATH=str(path))
    env.pop("DATABASE_URL", None)
    proc = subprocess.run(
        [sys.executable, "-c",
         "from backend.db import setup_database; setup_database()"],
        env=env, capture_output=True, text=True, timeout=600,
        cwd=str(Path(__file__).resolve().parent.parent),
    )
    assert proc.returncode == 0, (
        f"setup_database() failed, so this test proves nothing:\n"
        f"{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}")
    assert path.exists(), f"setup_database() wrote no database at {path}"
    con = sqlite3.connect(str(path))
    try:
        out = {}
        for (t,) in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            out[t] = {
                r[1]: (r[2], r[3], r[4])
                for r in con.execute(f'PRAGMA table_info("{t}")')
            }
        assert len(out) > 50, (
            f"only {len(out)} tables built -- the schema did not really "
            "build, so every assertion below would be vacuous")
        return out
    finally:
        con.close()
        for suffix in ("", "-wal", "-shm"):
            try:
                Path(str(path) + suffix).unlink()
            except OSError:
                pass


def test_the_columns_production_requires_not_null_are_declared_not_null(built_schema):
    lax = []
    for (table, col), why in REQUIRED_NOT_NULL.items():
        notnull = built_schema[table][col][1]
        if not notnull:
            lax.append(f"{table}.{col} is nullable in setup_database() but "
                       f"NOT NULL in production -- {why}")
    assert not lax, (
        "a fresh database would accept rows production rejects:\n  "
        + "\n  ".join(lax))


def test_those_columns_still_exist(built_schema):
    """The presence half. A rename makes every assertion above vacuous."""
    missing = [f"{t}.{c}" for (t, c) in REQUIRED_NOT_NULL
               if t not in built_schema or c not in built_schema[t]]
    assert not missing, (
        "named in REQUIRED_NOT_NULL but not in the built schema (renamed or "
        f"dropped -- repoint this test, do not delete the entry): {missing}")


def test_the_load_bearing_defaults_match_production(built_schema):
    wrong = []
    for (table, col), want in REQUIRED_DEFAULT.items():
        got = built_schema[table][col][2]
        got_clean = (got or "").strip().strip("'\"")
        if got_clean != want:
            wrong.append(f"{table}.{col} defaults to {got!r}, production uses "
                         f"'{want}'")
    assert not wrong, (
        "a fresh deploy would write a different value than production:\n  "
        + "\n  ".join(wrong))


def test_accepted_divergences_are_named_with_a_reason(built_schema):
    """A stale exemption is worse than none -- it reads as a decision."""
    stale = [f"{t}.{c}" for (t, c) in ACCEPTED_DIVERGENCE
             if t not in built_schema or c not in built_schema[t]]
    assert not stale, (
        f"ACCEPTED_DIVERGENCE names columns that no longer exist: {stale}")
    thin = [f"{t}.{c}" for (t, c), why in ACCEPTED_DIVERGENCE.items()
            if len(why) < 40]
    assert not thin, f"these exemptions need a real reason, not a label: {thin}"


# ── the other direction: a column the APPLICATION has never heard of ───────
#
# `users.password_hash` was declared NOT NULL by `tests/conftest.py` and
# appeared nowhere in `backend/` -- production and `models.py` both carry
# `password`. So the fixture REJECTED a production-shaped insert and
# demanded a column no code has ever written, which is the laxness rule
# above inverted: the fixture was stricter than production, about a
# different column, and 141 references across 85 test files had grown
# around it. Renamed 2026-12-18.
#
# Three more came out of the same diff and were deleted with it --
# `users.role`, `users.account_locked`, `users.failed_login_attempts` -- all
# three absent from production and from `backend/` entirely. `gigs` carried
# a `blast_radius` too, under a comment calling it one of "the blast
# columns": the real one is `radius_blast_token`, and the radius comes from
# `COALESCE(ven.blast_all_radius, 20)` on `venue_email_notifications`. That
# one is the dangerous shape of this bug -- a query selecting
# `g.blast_radius` would have passed every test here and 500'd in
# production.
#
# Only columns conftest HAND-WRITES can be wrong this way:
# `_mirror_production_columns` copies the rest out of a database
# `setup_database()` built, so those are production's by construction.

FIXTURE_COLUMN_EXEMPTIONS = {
    # (table, column): why the fixture may carry what production does not.
}


def test_the_fixture_invents_no_column_the_schema_lacks(db, built_schema):
    from sqlalchemy import text as _t
    tables = [r[0] for r in db.execute(_t(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%'")).fetchall()]
    assert len(tables) > 20, (
        f"only {len(tables)} tables in the fixture -- it did not build, so "
        "every assertion here would be vacuous")

    invented = []
    for t in tables:
        if t not in built_schema:
            invented.append(f"{t} (whole table) is in the test fixture and "
                            "not in setup_database()")
            continue
        for c in [r[1] for r in db.execute(_t(f'PRAGMA table_info("{t}")')).fetchall()]:
            if c in built_schema[t]:
                continue
            if (t, c) in FIXTURE_COLUMN_EXEMPTIONS:
                continue
            invented.append(
                f"{t}.{c} exists in the test fixture and in no schema this "
                "repo builds -- a query naming it passes here and 500s live")
    assert not invented, (
        "the test fixture is not production's shape:\n  " + "\n  ".join(invented))


def test_those_exemptions_are_not_stale(db, built_schema):
    """Presence half. An exemption for a column that is now correct hides
    the next one, the same way a per-file test exemption waves through
    every future site in that file."""
    from sqlalchemy import text as _t
    stale = []
    for (t, c), why in FIXTURE_COLUMN_EXEMPTIONS.items():
        cols = [r[1] for r in db.execute(_t(f'PRAGMA table_info("{t}")')).fetchall()]
        if c not in cols:
            stale.append(f"{t}.{c} is no longer in the fixture at all")
        elif c in built_schema.get(t, {}):
            stale.append(f"{t}.{c} is in setup_database() now -- not an exemption")
        assert len(why) > 40, f"{t}.{c}: an exemption needs a reason, not a label"
    assert not stale, "stale fixture exemptions:\n  " + "\n  ".join(stale)
