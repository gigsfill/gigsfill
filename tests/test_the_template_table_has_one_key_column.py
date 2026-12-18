"""`email_templates` has ONE key column, and five queries named a second.

Production's table is `(id, template_key, subject, body, updated_at)` --
`backend/db.py:1743` builds exactly that, and `setup_database()` runs on
every start of both units. There is no `notification_type` column and there
never was in any database this repo produces.

Five places named one anyway, each written as "try both column names for DB
compatibility":

  * `scheduler.get_template`         -- fallback after a `template_key` miss
  * `routes/gigs.py` (cancel blast)  -- the same fallback, copied
  * `routes/admin.py` GET templates  -- tried the phantom column FIRST
  * `routes/admin.py` PUT templates  -- `WHERE template_key = :k OR
                                         notification_type = :k`
  * `routes/admin.py` file export    -- fallback after the real query

What each one cost is the interesting part, because four of the five looked
harmless. The two fallbacks are unreachable while the template exists and
fire only when it does NOT -- so they turned the one case they were written
for, a missing template, from a clean `None` and a log line naming the fix
into `no such column`. The admin PUT's was worse and silent: it ran
UNCONDITIONALLY, raised every time, was swallowed by its own `except`, and
so the audit row's before-state for an email-template edit has been empty
since the day it was written. A capture that cannot observe the state it
was written for is inert.

And the GET tried the phantom column first, which is free on SQLite and is
not on Postgres: a failed statement aborts the transaction there, so the
"fallback" would have failed too, the outer `except: pass` would have
swallowed that, and the admin would have been shown the code defaults with
every customisation missing.

Why none of it showed: `tests/conftest.py` declared `notification_type` on
this table, so every one of these queries succeeded in the suite and
nowhere else. A fixture column the application has never heard of does not
merely fail to test something -- it makes broken production SQL green.

The legacy shape could still be born, which is why the CREATE is pinned
too: `backend/email_templates.py` carried a SECOND declaration of this
table, with `notification_type TEXT UNIQUE NOT NULL` and a nullable
`template_key` -- the reverse of db.py's. It is dead in a normal deploy
(db.py's CREATE runs first) and reachable by `python3
backend/email_templates.py`, which is exactly what the missing-template log
lines tell a developer to run. Two declarations of one table must agree;
this is the second instance of that rule after `entity_invitations`.

A third copy of `run_migration` lives as an f-string in `routes/admin.py`
that REWRITES `backend/email_templates.py` wholesale on every admin
template save. So the file is not the authority for its own code: a fix
applied only to the file is reverted by the next save. They are compared
here line by line.
"""
import ast
import inspect
import sqlite3
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"

# The one place the phantom column may still be named: an INSERT that fills
# it on a database an OLD copy of this code created, where it is NOT NULL.
LEGACY_INSERT = (
    "INSERT INTO email_templates (template_key, notification_type, subject, body)")


def _sql_literals_naming_both():
    """Every string literal in backend/ that names this table AND that column."""
    hits = []
    for path in sorted(BACKEND.rglob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:                     # pragma: no cover
            continue
        # Docstrings are prose, and the modules fixed here discuss the very
        # column they stopped querying. This repo has been bitten by that
        # twice before (CLAUDE.md), so the strings that ARE docstrings are
        # collected and skipped rather than matched.
        docs = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef,
                                 ast.FunctionDef, ast.AsyncFunctionDef)):
                body = getattr(node, "body", None)
                if (body and isinstance(body[0], ast.Expr)
                        and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)):
                    docs.add(id(body[0].value))
        for node in ast.walk(tree):
            if id(node) in docs:
                continue
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                v = node.value
                if "email_templates" in v and "notification_type" in v:
                    hits.append((path.relative_to(ROOT).as_posix(), node.lineno, v))
    return hits


def test_the_sweep_can_see_something():
    """Presence half: an absence assertion over an empty search proves nothing."""
    found = [h for h in _sql_literals_naming_both() if LEGACY_INSERT in h[2]]
    assert found, (
        "the legacy INSERT is not visible to this sweep, so the assertion "
        "below would pass however many phantom-column queries came back")


def test_no_query_names_a_column_this_table_does_not_have():
    offenders = []
    for rel, lineno, v in _sql_literals_naming_both():
        if LEGACY_INSERT in v:
            continue
        offenders.append(f"{rel}:{lineno}: {' '.join(v.split())[:110]}")
    assert not offenders, (
        "these name `email_templates.notification_type`, which production "
        "does not have -- each one either raises or is swallowed:\n  "
        + "\n  ".join(offenders))


def test_the_two_declarations_of_this_table_agree():
    db_py = (BACKEND / "db.py").read_text(encoding="utf-8")
    i = db_py.index("CREATE TABLE IF NOT EXISTS email_templates (")
    authority = db_py[i:db_py.index(")", db_py.index("updated_at", i))]

    tpl_py = (BACKEND / "email_templates.py").read_text(encoding="utf-8")
    j = tpl_py.index("CREATE TABLE email_templates (")
    second = tpl_py[j:tpl_py.index(")", tpl_py.index("updated_at", j))]

    def cols(block):
        out = []
        for line in block.splitlines()[1:]:
            line = line.strip().rstrip(",")
            if line and not line.startswith("--"):
                out.append(" ".join(line.split()))
        return out

    assert cols(second) == cols(authority), (
        "backend/email_templates.py declares this table differently from "
        "backend/db.py. Whichever CREATE runs first wins, so a disagreement "
        "is a schema that depends on start order:\n"
        f"  db.py:            {cols(authority)}\n"
        f"  email_templates:  {cols(second)}")


def _run_migration_source(text, start, alias):
    i = text.index(start)
    return text[i:text.index('if __name__ == "__main__":', i)].replace(alias, "_conn")


def test_the_admin_export_writes_what_the_file_holds():
    """The file is rewritten by this generator on every admin template save,
    so a fix applied only to the file does not survive one."""
    file_src = (BACKEND / "email_templates.py").read_text(encoding="utf-8")
    gen_src = (BACKEND / "routes" / "admin.py").read_text(encoding="utf-8")

    a = _run_migration_source(
        file_src, "def run_migration():", "_get_conn")
    b = _run_migration_source(
        gen_src,
        'def run_migration():\n    """Populate email templates in database"""\n'
        "    from backend.db import get_db_connection as _admin_raw_conn",
        "_admin_raw_conn")
    # The generator is an f-string, so every literal brace in its output is
    # doubled in its source. The import alias is the one deliberate
    # difference: the generated file is read by humans as its own module.
    b = b.replace("{{", "{").replace("}}", "}")

    assert a == b, (
        "backend/email_templates.py's run_migration and the copy "
        "routes/admin.py writes over it have drifted -- the next admin "
        "template save reverts the file to the generator's version")


def test_a_missing_template_is_None_and_not_an_exception():
    """The case both fallbacks were written for, and the case they broke."""
    from backend.scheduler import get_template

    con = sqlite3.connect(":memory:")
    con.execute("""
        CREATE TABLE email_templates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            template_key TEXT NOT NULL UNIQUE,
            subject TEXT,
            body TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    con.execute("INSERT INTO email_templates (template_key, subject, body) "
                "VALUES ('welcome', 'S', 'B')")
    cur = con.cursor()
    try:
        assert get_template(cur, "welcome") == {"subject": "S", "body": "B"}
        assert get_template(cur, "no_such_template_key") is None, (
            "a key with no row must answer None so the caller can log the "
            "command that fixes it")
    finally:
        con.close()


def test_the_fixture_table_is_productions_shape(db):
    from sqlalchemy import text
    cols = [r[1] for r in db.execute(
        text("PRAGMA table_info(email_templates)")).fetchall()]
    assert "notification_type" not in cols, (
        "the test fixture has re-grown the phantom column, which makes "
        "every query above green here and broken in production")
    assert "template_key" in cols
