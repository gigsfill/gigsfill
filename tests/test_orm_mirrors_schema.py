"""`models.py` has to describe the tables `db.py` actually creates.

CLAUDE.md: *"`backend/models.py` mirrors the schema as SQLAlchemy ORM but is
kept in sync **manually** — when adding/changing a column, update both."*

Kept by hand means it drifts by hand. The 2026-11-18 audit found four tables
added over two days with no model at all (`venue_artist_messages`,
`artist_gig_payment_status`, `artist_band_members`, `gig_band_splits`) —
nothing read them through the ORM, so nothing failed, and the file quietly
stopped being a picture of the database. This test is the thing that would
have said so.

Scoped to the tables that HAVE a model: the ORM has never covered every table
(some are admin-only or audit rows), and failing on all of them would make
this noise rather than a signal. What it enforces is that a model which
exists is right.
"""
import os
import pathlib
import re
import sqlite3
import tempfile

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Columns the ORM may legitimately not mention: SQLite lets `setup_database`
# add things no Python code reads, and a model is allowed to be a subset as
# long as what it DOES say is true. Extra columns on the model, pointing at
# nothing in the database, are the real error.
_SUBSET_OK = True


def _real_tables():
    """{table: {column: type}} from production's own setup_database(), built
    in a temp file -- never against the live database."""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "schema_probe.db")
        old = os.environ.get("GIGSFILL_DB_PATH")
        os.environ["GIGSFILL_DB_PATH"] = path
        try:
            import importlib

            import backend.db as bdb
            importlib.reload(bdb)
            bdb.setup_database()
            con = sqlite3.connect(path)
            try:
                out = {}
                for (name,) in con.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"):
                    out[name] = {r[1]: (r[2] or "").upper()
                                 for r in con.execute(f"PRAGMA table_info({name})")}
                return out
            finally:
                con.close()
        finally:
            if old is None:
                os.environ.pop("GIGSFILL_DB_PATH", None)
            else:
                os.environ["GIGSFILL_DB_PATH"] = old
            import importlib

            import backend.db as bdb2
            importlib.reload(bdb2)


@pytest.fixture(scope="module")
def real():
    return _real_tables()


def _models():
    import backend.models as m
    out = {}
    for name in dir(m):
        obj = getattr(m, name)
        tbl = getattr(obj, "__table__", None)
        if tbl is not None and getattr(obj, "__tablename__", None):
            out[obj.__tablename__] = (name, tbl)
    return out


def test_every_model_describes_a_real_table(real):
    missing = [t for t in _models() if t not in real]
    assert not missing, f"models for tables that do not exist: {missing}"


def test_no_model_invents_a_column(real):
    """The direction that actually breaks something: code reading
    `Model.column` against a database that has no such column."""
    problems = []
    for table, (cls, tbl) in sorted(_models().items()):
        if table not in real:
            continue
        for col in tbl.columns:
            if col.name not in real[table]:
                problems.append(f"{cls}.{col.name} ({table})")
    assert not problems, f"columns in models.py that the schema lacks: {problems}"


def test_the_tables_added_this_week_have_models(real):
    """The four the audit found, pinned by name so they cannot quietly lose
    their models again."""
    models = _models()
    for table in ("venue_artist_messages", "artist_gig_payment_status",
                  "artist_band_members", "gig_band_splits"):
        assert table in real, f"{table} is not created by setup_database()"
        assert table in models, f"{table} has no ORM model"


def test_the_audited_models_describe_every_column(real):
    """A model is allowed to be a subset of its table in general -- see the
    note at the top -- but not these four: they were written this week from
    the schema, so a missing column means somebody dropped one."""
    models = _models()
    for table in ("venue_artist_messages", "artist_gig_payment_status",
                  "artist_band_members", "gig_band_splits"):
        declared = {c.name for c in models[table][1].columns}
        actual = set(real[table])
        missing = sorted(actual - declared)
        assert not missing, f"{table}: model is missing {missing}"


def test_the_money_notes_table_carries_tips(real):
    """`tips_cents` arrived as an `_add_columns` addition, which is the kind
    of change that reaches the database and not the model."""
    assert "tips_cents" in real["artist_gig_payment_status"]
    cols = {c.name for c in _models()["artist_gig_payment_status"][1].columns}
    assert "tips_cents" in cols


def test_the_payout_pointer_history_column_is_mirrored(real):
    assert "previous_stripe_connect_account_id" in real["entity_payment_settings"]
    cols = {c.name for c in _models()["entity_payment_settings"][1].columns}
    assert "previous_stripe_connect_account_id" in cols


def test_the_band_roster_holds_no_bank_details(real):
    """A standing rule, enforced where the columns are declared: these tables
    hold payment HANDLES, never an account somebody could be drained
    through."""
    for table in ("artist_band_members", "gig_band_splits"):
        for col in real[table]:
            assert not re.search(r"(routing|account_number|iban|card|cvv|ssn)",
                                 col), f"{table}.{col}"


def test_the_per_gig_cleanup_only_names_per_gig_tables(real):
    """The ledger loop in `delete_gig_completely` deletes `WHERE gig_id =
    :gid`, so a table without a `gig_id` column could never be emptied by it
    -- it would raise "no such column" into the warning log and be skipped.

    That is why the act's ROSTER is structurally safe from the gig cleanup,
    and this test is what makes it a guarantee rather than an accident: a
    mutation that adds `artist_band_members` to that loop is harmless today,
    and this says so out loud instead of leaving the next reader to work it
    out. Anything genuinely per-gig that lands in the loop must carry the
    column the loop keys on.
    """
    src = (ROOT / "backend/services/gig_cleanup.py").read_text()
    block = src[src.index("for _ledger in ("):]
    block = block[:block.index(")")]
    named = re.findall(r'"(\w+)"', block)
    assert named, "the ledger loop names no tables at all"
    for table in named:
        assert "gig_id" in real.get(table, {}), (
            f"{table} is cleared WHERE gig_id, but has no gig_id column")
    assert "gig_id" not in real["artist_band_members"], (
        "the roster is per-ACT: if it ever grows a gig_id, the cleanup loop "
        "could empty it and this test should be re-read")


# ── everything that points at a gig has to be cleaned when one is deleted ──

def test_every_table_with_a_gig_fk_is_cleared_on_gig_delete(real):
    """2026-11-18 audit, after `gig_band_splits` and
    `artist_gig_payment_status` were added with a FOREIGN KEY to gigs and not
    added to `delete_gig_completely`. `PRAGMA foreign_keys` is ON for every
    connection, so `DELETE FROM gigs` failed on a constraint -- the venue's
    Cancel Gig stopped working the moment any artist split that night.

    The comment in that function already says "ALL tables with FK to gigs
    must be cleared first". This is that sentence, enforced.
    """
    import os
    import sqlite3
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "fk_probe.db")
        old = os.environ.get("GIGSFILL_DB_PATH")
        os.environ["GIGSFILL_DB_PATH"] = path
        try:
            import importlib

            import backend.db as bdb
            importlib.reload(bdb)
            bdb.setup_database()
            con = sqlite3.connect(path)
            referencing = set()
            try:
                for (name,) in con.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"):
                    for row in con.execute(f"PRAGMA foreign_key_list({name})"):
                        # row: id, seq, table, from, to, on_update, on_delete
                        if row[2] == "gigs":
                            referencing.add((name, (row[6] or "").upper()))
            finally:
                con.close()
        finally:
            if old is None:
                os.environ.pop("GIGSFILL_DB_PATH", None)
            else:
                os.environ["GIGSFILL_DB_PATH"] = old
            import importlib

            import backend.db as bdb2
            importlib.reload(bdb2)

    cleanup_src = (ROOT / "backend/services/gig_cleanup.py").read_text()
    # Comments are not code: `venue_payment_reminder_log` appears in a note
    # explaining why it is cleared, and that alone used to satisfy this test.
    cleanup = re.sub(r"(?m)^\s*#.*$", "", cleanup_src)
    # Tables handled some other way, each for a stated reason.
    EXEMPT = {
        # The gig row itself.
        "gigs",
        # NULLed rather than deleted, so the rating survives the gig.
        "venue_reviews",
    }
    # A CASCADE deletes itself, so it cannot fail the gig delete -- but the
    # file's own policy (2026-10-12) is to clear siblings explicitly anyway,
    # because the cascade only fires while PRAGMA foreign_keys is on. So a
    # cascading table is reported, not required.
    blocking = sorted(t for t, on_delete in referencing
                      if t not in EXEMPT and t not in cleanup
                      and on_delete != "CASCADE")
    assert not blocking, (
        "tables with a FOREIGN KEY to gigs that delete_gig_completely never "
        f"clears -- DELETE FROM gigs will fail on each: {blocking}")
    cascading = sorted(t for t, on_delete in referencing
                       if t not in EXEMPT and t not in cleanup
                       and on_delete == "CASCADE")
    assert not cascading, (
        "cascading, so the delete works, but left to the pragma rather than "
        f"cleared like its siblings: {cascading}")
    referencing = {t for t, _ in referencing}
    # And the two from this week are there by name, not by accident.
    for t in ("gig_band_splits", "artist_gig_payment_status"):
        assert t in referencing, f"{t} should declare its FK to gigs"
        assert t in cleanup, f"{t} is not cleared on gig delete"
