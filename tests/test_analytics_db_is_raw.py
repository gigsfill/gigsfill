"""`backend/routes/analytics.py` shadows `get_db` with a RAW sqlite3 connection.

2026-10-15: a new endpoint in that module used `db.execute(text(...))`, the
SQLAlchemy idiom used nearly everywhere else in this codebase, and 500'd in
production with `TypeError: execute() argument 1 must be str, not TextClause`.
It had passed an in-process test, because the test handed the function a real
Session rather than the object FastAPI injects.

The shadowing is the trap: line ~20 imports the SQLAlchemy `get_db`, and line
~70 defines a local `get_db` returning a sqlite3 connection. Whichever is in
scope at the bottom of the file is the local one.
"""
import re
from pathlib import Path

SRC = (Path(__file__).resolve().parent.parent / "backend/routes/analytics.py").read_text()


def test_the_local_get_db_still_shadows_the_imported_one():
    """If this ever stops being true, the warning below is obsolete and the
    endpoints written around it should be revisited."""
    assert re.search(r"^def get_db\(\):", SRC, re.M), (
        "analytics.py no longer defines its own get_db; endpoints in this "
        "module were written for a raw sqlite3 connection and may now be "
        "receiving a SQLAlchemy Session")


def test_no_endpoint_in_this_module_mixes_the_two():
    """A `text(...)` call cannot be executed on the raw connection this
    module's get_db hands out."""
    offenders = []
    for m in re.finditer(r"def (\w+)\([^)]*Depends\(get_db\)", SRC):
        name = m.group(1)
        nxt = SRC.find("\n@router", m.end())
        body = SRC[m.end():nxt if nxt > 0 else len(SRC)]
        code = "\n".join(l.split("#")[0] for l in body.split("\n"))
        if re.search(r"\.execute\(\s*text\(", code):
            offenders.append(name)
    assert not offenders, (
        f"{offenders} call .execute(text(...)) on this module's raw sqlite3 "
        f"connection -- that raises TypeError at runtime. Use ? placeholders, "
        f"or open a Session explicitly.")
