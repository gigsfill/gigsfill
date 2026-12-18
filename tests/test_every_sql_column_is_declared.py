"""Every `alias.column` in a SQL string must be a column that table has.

The sibling check, `test_every_index_names_a_real_column.py`, compares
`db.py`'s indexes against `db.py`'s tables. This one is wider: it reads
every SQL-looking string literal in `backend/`, resolves each `FROM`/`JOIN`/
`UPDATE`/`INTO` to its alias, and asks whether the columns referenced through
that alias exist in a schema `setup_database()` actually builds.

Written 2026-12-18, after `email_templates.notification_type` -- a column
production has never had, named by SIX queries, four of which were real
defects (a swallowed audit capture, a transaction-aborting "fallback" on
Postgres, and two fallbacks that turned a missing template into
`no such column` in the one case they existed for). It went unseen because
`tests/conftest.py` declared the column, so every one of those queries
succeeded in the suite and nowhere else.

This is the AST sweep that would have found all six without a fixture
involved at all, and it is deliberately checked against the schema this repo
BUILDS rather than against production: a reference that production tolerates
and a fresh deploy does not is still a bug, just one that waits.

What it cannot see, stated so the green is not read as more than it is:
a column name interpolated into the SQL at runtime (`f"... {key_column} ="`),
an unaliased single-table query (covered separately, and the shape is rarer),
and a literal assembled across statements. The `?X` substitution for an
f-string's expression slots keeps those literals readable to the parser
rather than skipping them.
"""
import ast
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"

# (file, table, column) -> why this reference is allowed to name a column the
# schema does not have. A reason, not a label.
EXEMPT = {
    ("backend/routes/admin.py", "gigs", "pay_dollars"):
        "guarded dead branch: `get_gigs` sets has_split_pay from a runtime "
        "`_column_info(db, 'gigs')` check, and no schema has ever given gigs "
        "a dollars/cents pair -- `venues.default_pay_dollars` and "
        "`preferred_artists.pay_dollars_override` are the shapes that exist",
    ("backend/routes/admin.py", "gigs", "pay_cents"):
        "the other half of the same guarded dead branch in `get_gigs`",
}

ALIAS = re.compile(
    r"\b(?:FROM|JOIN|UPDATE|INTO)\s+([a-z_][a-z_0-9]*)\s*(?:AS\s+)?([a-z_][a-z_0-9]*)?", re.I)
REF = re.compile(r"\b([a-z_][a-z_0-9]*)\.([a-z_][a-z_0-9]*)\b")
SQLISH = re.compile(r"\b(SELECT|UPDATE\s+\w+\s+SET|INSERT\s+INTO|DELETE\s+FROM)\b", re.I)
# words that follow a table name without being an alias
NOT_AN_ALIAS = {
    "on", "where", "set", "as", "left", "right", "inner", "outer", "join",
    "group", "order", "using", "values", "select", "limit", "and", "or",
    "cross", "natural", "returning", "having", "union",
}


@pytest.fixture(scope="module")
def schema():
    """{table: {columns}} from a real `setup_database()` run.

    A subprocess into a fresh file, for the reason
    `test_a_fresh_database_is_not_laxer.py` spells out: `backend/db.py` reads
    GIGSFILL_DB_PATH once at import, and conftest's shared
    `/tmp/gigsfill-test-backend.db` is a snapshot of whenever it was built.
    """
    path = Path(tempfile.gettempdir()) / f"gigsfill-sqlcols-{uuid.uuid4().hex}.db"
    env = dict(os.environ, GIGSFILL_DB_PATH=str(path))
    env.pop("DATABASE_URL", None)
    proc = subprocess.run(
        [sys.executable, "-c", "from backend.db import setup_database; setup_database()"],
        env=env, capture_output=True, text=True, timeout=600, cwd=str(ROOT))
    assert proc.returncode == 0, (
        f"setup_database() failed, so this test proves nothing:\n"
        f"{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}")
    con = sqlite3.connect(str(path))
    try:
        out = {t: {r[1] for r in con.execute(f'PRAGMA table_info("{t}")')}
               for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert len(out) > 50, f"only {len(out)} tables -- the schema did not build"
        return out
    finally:
        con.close()
        for sfx in ("", "-wal", "-shm"):
            try:
                Path(str(path) + sfx).unlink()
            except OSError:
                pass


def _sql_literals(path):
    """Every SQL-looking string in one module, docstrings excluded.

    Docstrings are prose and this repo's modules discuss the columns they
    query; counting them has produced a false finding three times.
    """
    # NOT `except SyntaxError: return`. A file this sweep cannot parse is a
    # file it silently reports as clean, and a sweep that answers "nothing
    # here" for a module it never read is worse than one that does not run.
    # (The first mutation test of this sweep DID come back green, for a
    # different reason worth knowing: the edit landed in a module docstring,
    # which this function deliberately skips. The mutation was invalid, not
    # the sweep -- verify the harness before believing its verdict.)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(n, "body", None)
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                docs.add(id(body[0].value))
    for n in ast.walk(tree):
        if id(n) in docs:
            continue
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            text = n.value
        elif isinstance(n, ast.JoinedStr):
            # keep the literal parts, stand in for each expression slot
            text = "".join(v.value if isinstance(v, ast.Constant) else " ?X "
                           for v in n.values)
        else:
            continue
        if SQLISH.search(text):
            yield n.lineno, text


def _suspects(schema):
    found, checked = [], 0
    for path in sorted(BACKEND.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        for lineno, raw in _sql_literals(path):
            body = re.sub(r"--[^\n]*", " ", raw)            # SQL line comments
            aliases = {}
            for m in ALIAS.finditer(body):
                tbl, al = m.group(1).lower(), m.group(2)
                if tbl not in schema:
                    continue
                aliases[tbl] = tbl
                if al and al.lower() not in NOT_AN_ALIAS:
                    aliases[al.lower()] = tbl
            if not aliases:
                continue
            checked += 1
            for m in REF.finditer(body):
                al, col = m.group(1).lower(), m.group(2)
                tbl = aliases.get(al)
                if tbl and col != "*" and col not in schema[tbl]:
                    found.append((rel, lineno, al, tbl, col))
    return checked, found


@pytest.fixture(scope="module")
def swept(schema):
    """Parsed once: the walk over backend/ is the expensive half."""
    return _suspects(schema)


def test_the_sweep_reads_the_real_queries(swept):
    """Presence half: an absence assertion over nothing proves nothing."""
    checked, _ = swept
    assert checked > 1000, (
        f"only {checked} aliased SQL literals parsed -- the sweep is not "
        "reaching this codebase's queries, so a clean result means nothing")


def test_no_query_names_a_column_the_schema_lacks(swept):
    _, found = swept
    offenders = []
    for rel, lineno, al, tbl, col in found:
        if (rel, tbl, col) in EXEMPT:
            continue
        offenders.append(f"{rel}:{lineno}: `{al}.{col}` -- {tbl} has no column {col}")
    assert not offenders, (
        "SQL naming columns no schema this repo builds declares:\n  "
        + "\n  ".join(sorted(set(offenders))))


def test_the_exemptions_still_apply(swept):
    """A stale exemption hides the next reference in the same file."""
    _, found = swept
    live = {(rel, tbl, col) for rel, _, _, tbl, col in found}
    stale = [f"{rel}: {tbl}.{col}" for (rel, tbl, col) in EXEMPT if (rel, tbl, col) not in live]
    assert not stale, (
        "these exemptions name references that are gone -- delete them:\n  "
        + "\n  ".join(stale))
    for key, why in EXEMPT.items():
        assert len(why) > 40, f"{key}: an exemption needs a reason, not a label"
