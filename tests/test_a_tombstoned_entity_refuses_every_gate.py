"""A tombstoned entity is refused by EVERY access gate, not just the shared two.

`backend.utils.check_venue_access` states the policy in its own docstring:

    Jul 2026: also rejects tombstoned venues (`deleted_at IS NOT NULL`).
    The row survives so historical joins render "[Deleted] X" correctly,
    but no write operation (edit, create gig, upload flyer, etc.) should
    ever succeed against a tombstoned venue.

`routes/flyers.py` used to keep its own copy of that gate without
`deleted_at IS NULL`, so all 13 of its gates accepted a tombstoned venue;
it was fixed by importing the real one, and its comment records the lesson.
Five more copies were never swept, and the way they were missed is the
transferable part.

`routes/tax.py`'s two helpers carry a 2026-11-18 audit comment that cites
`venue_emails._venue_access_ok` as its precedent -- and that function's
docstring says, in as many words, "`deleted_at IS NULL` matches utils: a
tombstoned venue sends no mail and changes no settings." So the audit read
the right precedent, copied its ARGUMENT-ORDER lesson, and left its
`deleted_at` one behind. `routes/media.py`'s pair and
`routes/artists.py:artist_access_check` had neither.

Why the existing sweep could not see them: `test_access_helper_signatures.py`
matches helper names on a regex that knows `check_*_access` and
`*_access_ok`, and `media.py` spells its two `user_can_access_artist` /
`user_can_access_venue`. A sweep reports full coverage of exactly the
spellings it can see -- the same blindness as the aliased imports in
`test_every_notification_knows_its_side.py` and the `smtp.get("password")`
spelling in `test_a_blank_password_is_not_a_broken_mailer.py`.

Severity, measured rather than assumed. The tombstone path has NULLed
`user_id` and deleted the `entity_users` rows since 2026-07-26, so for a
properly tombstoned entity BOTH arms of an inline gate already fail and the
missing clause changes nothing. Production holds exactly one row that
predates that migration with its owner intact -- venue 9, tombstoned
2026-07-21, owned by user 1, the platform owner -- so the live gap is one
row wide and it is the admin's own. What is fixed here is the next one: any
future path that tombstones without clearing the owner reopens all five at
once, and a local copy of a gate is correct exactly until the real one is
tightened.

The control case is the point of the behavioral half: a helper that refuses
EVERYTHING satisfies every tombstone assertion, so each one is paired with
a live entity it must still admit.

Division of labor with the two sibling sweeps, so none of the three reads as
redundant: `test_mutating_routes_are_gated.py` asks whether a route reaches
SOME gate, `test_access_helper_signatures.py` asks whether the gate's
parameters are in the shared order, and this file asks what the gate
actually TESTS. A route can satisfy both of the others and still admit a
deleted entity.
"""
import ast
import pathlib
import re

import pytest
from sqlalchemy import text

ROOT = pathlib.Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"

# Every function in the tree whose job is "may this user touch this entity".
# Spelled out rather than discovered by regex, because a regex is how the
# last two were missed; a new helper must be added here, and
# `test_the_roster_is_complete` fails if one appears that is not.
ACCESS_HELPERS = [
    ("backend/utils.py", "check_venue_access"),
    ("backend/utils.py", "check_artist_access"),
    ("backend/routes/venue_emails.py", "_venue_access_ok"),
    ("backend/routes/onboarding.py", "_check_entity_access"),
    ("backend/routes/tax.py", "_check_artist_access"),
    ("backend/routes/tax.py", "_check_venue_access"),
    ("backend/routes/media.py", "user_can_access_artist"),
    ("backend/routes/media.py", "user_can_access_venue"),
    ("backend/routes/artists.py", "artist_access_check"),
]

# Helpers that deliberately answer a narrower question than "has access".
# Named with the reason, so an exemption is a decision rather than a gap.
NOT_AN_ACCESS_GATE = {
    "is_artist_owner":
        "owner-only by design -- the payout-account pointer may only be "
        "moved by the owner, never by a bandmate (see utils docstring)",
    "_artist_for_user":
        "resolves WHICH act, not whether access is allowed; the documented "
        "'endpoint that guesses the entity' trap",
    "request_access":
        "the signup-side request-to-join flow, not a gate on an entity",
    "_block_direct_contract_pdf_access":
        "blocks a static download path and takes no entity id at all",
}


def _fn_source(rel, name):
    """The source of exactly one function, sliced by AST rather than by a
    fixed window or a def-to-def scan."""
    path = ROOT / rel
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return ast.get_source_segment(path.read_text(), node)
    raise AssertionError(f"{rel} no longer defines {name}() -- "
                         "if it was renamed, update ACCESS_HELPERS")


# ─── 1. the source rule ──────────────────────────────────────────────

@pytest.mark.parametrize("rel,name", ACCESS_HELPERS)
def test_every_access_helper_excludes_a_tombstoned_entity(rel, name):
    """The clause itself. A gate that omits it accepts a deleted entity the
    moment anything leaves an owner on the row."""
    src = _fn_source(rel, name)
    assert re.search(r"deleted_at\s+IS\s+NULL", src, re.I), (
        f"{rel}:{name}() decides entity access without "
        "`deleted_at IS NULL`. A tombstoned venue or artist must never pass "
        "a write gate -- see backend/utils.check_venue_access's docstring "
        "for the policy and routes/flyers.py for what it cost last time.")


def test_the_roster_is_complete():
    """A helper nobody added to ACCESS_HELPERS is a helper nobody checked.

    This is the half that would have caught `media.py`: its two are named
    `user_can_access_*`, which the sibling signature sweep's regex does not
    match, so they were invisible to the only check that looked.
    """
    listed = {n for _, n in ACCESS_HELPERS}
    found = {}
    for f in sorted(BACKEND.rglob("*.py")):
        if "__pycache__" in str(f):
            continue
        tree = ast.parse(f.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            n = node.name
            if not re.search(r"access|can_access", n, re.I):
                continue
            params = [a.arg for a in node.args.args]
            # an entity gate takes an entity id
            if not any(p in ("venue_id", "artist_id", "entity_id") for p in params):
                continue
            found[n] = str(f.relative_to(ROOT))

    unknown = {n: p for n, p in found.items()
               if n not in listed and n not in NOT_AN_ACCESS_GATE}
    assert not unknown, (
        f"access-shaped helper(s) not on the roster: {unknown}. Add each to "
        "ACCESS_HELPERS so the tombstone rule covers it, or to "
        "NOT_AN_ACCESS_GATE with a reason.")

    for n, why in NOT_AN_ACCESS_GATE.items():
        assert len(why) > 40, f"{n}: a reason, not a label"


# ─── 2. the behavioral rule ──────────────────────────────────────────

def _entities(db):
    """A live venue/artist and a tombstoned one that KEPT its owner.

    Keeping the owner is the whole point: the current tombstone path NULLs
    `user_id`, which is why the missing clause is invisible in production.
    Production's venue 9 predates that migration and still has one.
    """
    db.execute(text("INSERT INTO users (id, first_name, last_name, email, password) "
                    "VALUES (1, 'Owner', 'One', 'o@test.com', 'h')"))
    db.execute(text("INSERT INTO venues (id, user_id, venue_name, deleted_at) VALUES "
                    "(20, 1, 'Live Room', NULL), "
                    "(21, 1, '[Deleted] Old Room', '2026-07-21 19:03:39')"))
    db.execute(text("INSERT INTO artists (id, user_id, name, deleted_at) VALUES "
                    "(30, 1, 'Live Act', NULL), "
                    "(31, 1, '[Deleted] Old Act', '2026-07-21 19:03:39')"))
    db.commit()
    return {"live_venue": 20, "dead_venue": 21, "live_artist": 30, "dead_artist": 31}


def test_tax_helpers_refuse_a_tombstoned_entity(db):
    from backend.routes.tax import _check_artist_access, _check_venue_access
    e = _entities(db)
    assert _check_venue_access(db, e["live_venue"], 1), \
        "control: the owner must still reach a LIVE venue"
    assert _check_artist_access(db, e["live_artist"], 1), \
        "control: the owner must still reach a LIVE act"
    assert not _check_venue_access(db, e["dead_venue"], 1), \
        "a tombstoned venue passed tax.py's gate -- W-9 and 1099 endpoints"
    assert not _check_artist_access(db, e["dead_artist"], 1), \
        "a tombstoned act passed tax.py's gate -- W-9 endpoints"


def test_media_helpers_refuse_a_tombstoned_entity(db):
    from backend.routes.media import user_can_access_artist, user_can_access_venue
    e = _entities(db)
    assert user_can_access_venue(db, e["live_venue"], 1), \
        "control: the owner must still reach a LIVE venue"
    assert user_can_access_artist(db, e["live_artist"], 1), \
        "control: the owner must still reach a LIVE act"
    assert not user_can_access_venue(db, e["dead_venue"], 1), \
        "a tombstoned venue passed media.py's gate -- photo/video upload"
    assert not user_can_access_artist(db, e["dead_artist"], 1), \
        "a tombstoned act passed media.py's gate -- photo/video upload"


def test_the_shared_gates_already_refuse_it(db):
    """The two that were right. Pinned so a later tidy-up cannot level them
    DOWN to the copies rather than the copies up to them."""
    from fastapi import HTTPException
    from backend.utils import check_artist_access, check_venue_access
    e = _entities(db)
    check_venue_access(db, e["live_venue"], 1)      # control: does not raise
    check_artist_access(db, e["live_artist"], 1)
    with pytest.raises(HTTPException):
        check_venue_access(db, e["dead_venue"], 1)
    with pytest.raises(HTTPException):
        check_artist_access(db, e["dead_artist"], 1)


def test_the_access_probe_refuses_a_tombstoned_act(db):
    """`GET /api/artists/{id}/access-check` behaviorally, not by source.

    It is a route handler rather than a helper, so the parametrized source
    assertion above is all that covered it at first -- and a source
    assertion is exactly what this tree has twice found to be inert. The
    frontend gates the artist edit pages on this answer, so a 200 here
    offers controls that `check_artist_access` then refuses.
    """
    from fastapi import HTTPException
    from backend.routes.artists import artist_access_check
    e = _entities(db)

    class _U:
        id = 1

    assert artist_access_check(e["live_artist"], _U(), db) == {"ok": True}, \
        "control: the owner must still pass the probe for a LIVE act"
    with pytest.raises(HTTPException) as got:
        artist_access_check(e["dead_artist"], _U(), db)
    assert got.value.status_code == 403
