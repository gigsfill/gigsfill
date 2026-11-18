"""A column some endpoint adds by hand must also be in the schema.

2026-11-18 audit. Three columns existed on the live database only because
somebody had once opened the screen that creates them:

  * `users.sms_carrier` — created lazily by `routes/me.py` (reading SMS
    preferences) and `routes/emails.py` (saving a carrier). But
    `email_service.py` reads `SELECT phone, sms_carrier FROM users` on EVERY
    notification email, so on a fresh install every send logged an SMS
    dispatch error and SMS could never work until someone visited that page.
  * `gig_messages.sender_entity_id` and `.target_artist_id` — created by
    `routes/messages.py:_ensure_gig_messages_table`, which four of its own
    endpoints call. `routes/gig_modal.py` reads `sender_entity_id` without
    calling it, inside a try/except, so a new database quietly told every
    artist they had no prior messages with a venue.

A lazy `ALTER TABLE ... ADD COLUMN` is fine as a belt — it repairs an old
database mid-flight — but it cannot be the only declaration, because
whether the column exists then depends on which screen a user opened first.
`setup_database()` is where the schema lives (CLAUDE.md), and this test is
what keeps the two in step.

Related: tests/test_orm_mirrors_schema.py, which found the
`venue_email_notifications` ALTERs ordered before their own CREATE the same
day. Same family — a column that the live database has and a fresh one does
not.
"""
import os
import pathlib
import re
import sqlite3
import tempfile

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"

ALTER = re.compile(r"ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+(\w+)", re.I)

# Columns a lazy ALTER adds that setup_database() deliberately does not, each
# with the reason. Empty on purpose: there is no good reason today, and a
# future entry should have to be argued for in this list.
EXEMPT: dict = {}


def _fresh_schema():
    """{table: {columns}} from production's own setup_database(), in a temp
    file -- never against the live database."""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "declared.db")
        old = os.environ.get("GIGSFILL_DB_PATH")
        os.environ["GIGSFILL_DB_PATH"] = path
        try:
            import importlib

            import backend.db as bdb
            importlib.reload(bdb)
            bdb.setup_database()
            con = sqlite3.connect(path)
            try:
                return {name: {r[1] for r in con.execute(f"PRAGMA table_info({name})")}
                        for (name,) in con.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'")}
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
def fresh():
    return _fresh_schema()


def _lazy_alters():
    """Every (table, column) an ALTER outside db.py adds. db.py's own ALTERs
    go through `_add_columns`, which IS the declaration."""
    found = {}
    for f in sorted(BACKEND.rglob("*.py")):
        if "__pycache__" in str(f) or f.name == "db.py":
            continue
        for table, col in ALTER.findall(f.read_text()):
            # `ALTER TABLE venues ADD COLUMN {col}` — an f-string loop, not a
            # literal column name. Those are checked by their own tests.
            if col.startswith("{"):
                continue
            found.setdefault((table, col), []).append(str(f.relative_to(ROOT)))
    return found


def test_the_scan_finds_the_lazy_alters_it_is_meant_to():
    """If this file stops finding any, the test above has become a no-op and
    would pass against a schema missing everything."""
    found = _lazy_alters()
    assert len(found) >= 8, f"only found {len(found)}: {sorted(found)}"
    assert ("users", "sms_carrier") in found
    assert ("gig_messages", "sender_entity_id") in found


def test_every_lazily_added_column_is_also_declared(fresh):
    missing = []
    for (table, col), where in sorted(_lazy_alters().items()):
        if (table, col) in EXEMPT:
            continue
        if table not in fresh:
            missing.append(f"{table} is not created by setup_database() at all "
                           f"(ALTERed in {', '.join(where)})")
        elif col not in fresh[table]:
            missing.append(f"{table}.{col} (added lazily in {', '.join(where)})")
    assert not missing, (
        "a fresh install would not have these columns, and whether they "
        "appear depends on which screen somebody opens first: "
        + "; ".join(missing))


def test_the_three_from_the_audit_are_pinned(fresh):
    """By name, so they cannot quietly go back to being lazy-only."""
    assert "sms_carrier" in fresh["users"]
    assert "sender_entity_id" in fresh["gig_messages"]
    assert "target_artist_id" in fresh["gig_messages"]


def test_the_email_path_can_read_the_carrier_on_a_fresh_install(fresh):
    """The reason `users.sms_carrier` mattered: this query runs on every
    notification email, not only when SMS is configured."""
    src = (BACKEND / "email_service.py").read_text()
    assert "SELECT phone, sms_carrier FROM users" in src
    for col in ("phone", "sms_carrier"):
        assert col in fresh["users"], col
