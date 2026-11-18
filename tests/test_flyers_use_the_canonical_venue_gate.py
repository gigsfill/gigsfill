"""A security gate with a local copy, and the copy had drifted.

`routes/flyers.py` defined its own `check_venue_access` — byte-for-byte the
canonical one in `backend/utils.py` apart from the single clause that
matters:

    AND v.deleted_at IS NULL

The canonical helper grew that clause in Jul 2026, deliberately: a deleted
venue's row SURVIVES so historical joins can render "[Deleted] X", so
without it a tombstoned venue still passes every gate. `flyers.py` never
got it, and all **thirteen** of its gates used the local copy — upload an
image, create a template, overwrite a flyer, delete one.

Fixed 2026-11-18 by deleting the copy and importing the real one. The
lesson is the shape, not the clause: a local copy of a gate is correct
exactly until the real one is tightened, and nothing tells you when that
happens.
"""
import ast
import pathlib

import pytest
from fastapi import HTTPException
from sqlalchemy import text


ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_flyers_does_not_define_its_own_gate():
    """The structural half: one definition, in `utils`."""
    defs = []
    for f in sorted((ROOT / "backend").rglob("*.py")):
        tree = ast.parse(f.read_text())
        for node in tree.body:                      # module level only
            if isinstance(node, ast.FunctionDef) and \
                    node.name in ("check_venue_access", "check_artist_access"):
                defs.append((str(f.relative_to(ROOT)), node.name))
    assert sorted(defs) == [
        ("backend/utils.py", "check_artist_access"),
        ("backend/utils.py", "check_venue_access"),
    ], defs


def test_the_canonical_gate_still_rejects_a_tombstoned_venue():
    """And the behavioural half, on the real helper — because deleting the
    copy only helps if the survivor actually carries the clause."""
    src = (ROOT / "backend/utils.py").read_text()
    body = src.partition("def check_venue_access")[2].partition("\ndef ")[0]
    assert "deleted_at IS NULL" in body


def test_a_deleted_venue_cannot_reach_its_flyers(db, seed_entities):
    """Through `flyers.check_venue_access` by name, so this fails if the
    module is ever pointed back at a copy of its own."""
    from backend.routes import flyers

    # The owner passes while the venue is live.
    flyers.check_venue_access(db, 20, 2)

    db.execute(text("UPDATE venues SET deleted_at = '2026-11-01 00:00:00' "
                    "WHERE id = 20"))
    db.commit()

    with pytest.raises(HTTPException) as e:
        flyers.check_venue_access(db, 20, 2)
    assert e.value.status_code == 403


def test_a_live_venue_is_still_let_through_and_a_stranger_is_not(db,
                                                                seed_entities):
    from backend.routes import flyers
    flyers.check_venue_access(db, 20, 2)            # owner
    with pytest.raises(HTTPException):
        flyers.check_venue_access(db, 20, 1)        # someone else's user


def test_a_team_member_still_gets_in(db, seed_entities):
    """The clause that was added must not have cost the entity_users half."""
    from backend.routes import flyers
    db.execute(text("INSERT INTO entity_users (user_id, entity_type, entity_id) "
                    "VALUES (3, 'venue', 20)"))
    db.commit()
    flyers.check_venue_access(db, 20, 3)
