"""Every access helper takes `db` first, and so does every call to one.

2026-11-18 audit. Three functions in the tree were named
`check_venue_access`, with two different signatures and two different
contracts:

  * `backend/utils.py`            (db, venue_id, user_id) -> raises 403
  * `backend/routes/flyers.py`    (db, venue_id, user_id) -> raises 403
  * `backend/routes/venue_emails.py` (venue_id, user_id, db) -> bool

A "fix" in Jul 2026 rewrote one call site in `venue_emails.py` to the utils
ARGUMENT ORDER, correctly quoting the utils signature in its comment -- while
the function in scope at that line was the local one. So the Session landed
in `venue_id`, `user.id` landed in `db`, and the next statement called
`.execute()` on an int. `DELETE /api/venue-emails/history/{id}` returned 500
to every venue for four months, and the Email Center's Delete button said
"Could not delete: Internal Server Error".

The documentation of that trap was already there -- three copies of a comment
in `stripe_connect.py` warn about exactly this argument order. Comments did
not stop it. A uniform order does: when every helper takes `db` first, there
is no second convention to confuse.

What this file enforces:
  1. every access helper's first parameter is `db`,
  2. every call to one passes `db` (or a session-shaped name) first,
  3. two definitions of the same name cannot disagree about parameter order.
"""
import ast
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"

# The helpers this is about: a function whose job is to decide whether this
# user may touch this entity.
# 2026-12-21: `user_can_access_(artist|venue)` added. `routes/media.py`
# spells its two gates that way, so they matched none of the patterns here
# and were invisible to this sweep -- which is how they kept a gate copy
# with no `deleted_at IS NULL` through the 2026-11-18 audit that fixed the
# argument order everywhere else. A sweep reports full coverage of exactly
# the spellings it can see.
#
# Route HANDLERS are deliberately out (`artists.artist_access_check`):
# FastAPI fixes their parameter order from the URL and the Depends() chain,
# so they cannot take `db` first and the rule below does not apply to them.
# `tests/test_a_tombstoned_entity_refuses_every_gate.py` covers that one.
NAME = re.compile(r"^_?(check_(venue|artist|entity)_access"
                  r"|_?(venue|artist)_access_ok"
                  r"|user_can_access_(artist|venue)"
                  r"|check_artist_payout_owner)$")

# A first argument that is a database session, by the names this tree uses.
DB_ARG = re.compile(r"^(db|_db|_db_sess|_wdb|session|conn)$")


def _modules():
    for f in sorted(BACKEND.rglob("*.py")):
        if "__pycache__" in str(f) or f.suffix != ".py":
            continue
        yield f, ast.parse(f.read_text())


def _defs(tree):
    """{name: [param names]} for the access helpers defined in this module."""
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and NAME.match(node.name):
            out[node.name] = [a.arg for a in node.args.args]
    return out


def test_every_access_helper_takes_db_first():
    problems = []
    for f, tree in _modules():
        for name, params in _defs(tree).items():
            if not params:
                problems.append(f"{f.relative_to(ROOT)}:{name} takes no arguments")
            elif not DB_ARG.match(params[0]):
                problems.append(
                    f"{f.relative_to(ROOT)}:{name}{tuple(params)} -- first "
                    f"parameter is {params[0]!r}, not a session")
    assert not problems, (
        "an access helper with its own argument order is how the "
        "venue_emails 500 happened: " + "; ".join(problems))


def test_no_two_definitions_of_one_name_disagree():
    """Shadowing is allowed -- `flyers.py` has its own copy and that is fine
    -- but two helpers with one name must at least take their arguments in
    the same order, or a call site moved between modules changes meaning."""
    seen = {}
    for f, tree in _modules():
        for name, params in _defs(tree).items():
            seen.setdefault(name, []).append((str(f.relative_to(ROOT)), tuple(params)))
    problems = []
    for name, rows in sorted(seen.items()):
        orders = {params for _, params in rows}
        if len(orders) > 1:
            problems.append(f"{name}: " + " vs ".join(
                f"{where}{params}" for where, params in rows))
    assert not problems, "; ".join(problems)


def test_every_call_passes_the_session_first():
    """The call side of the same rule. A call whose first argument is a bare
    name that is not session-shaped is the shape of the bug: `user.id` or a
    `venue_id` in the slot the helper reads `db` from."""
    problems = []
    for f, tree in _modules():
        rel = str(f.relative_to(ROOT))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            called = None
            if isinstance(fn, ast.Name):
                called = fn.id
            elif isinstance(fn, ast.Attribute):
                called = fn.attr
            if not called or not NAME.match(called):
                continue
            if not node.args:
                # Keyword-only call: explicit, so it cannot be mis-ordered.
                if not node.keywords:
                    problems.append(f"{rel}: {called}() with no arguments")
                continue
            first = node.args[0]
            if isinstance(first, ast.Name) and DB_ARG.match(first.id):
                continue
            if isinstance(first, ast.Call) and isinstance(first.func, ast.Name) \
                    and DB_ARG.match(first.func.id):
                continue
            problems.append(
                f"{rel}:{node.lineno}: {called}("
                f"{ast.unparse(first)}, ...) -- first argument is not a session")
    assert not problems, (
        "these calls put something other than the session first: "
        + "; ".join(problems))


def test_the_email_history_delete_uses_the_raising_helper():
    """The endpoint that was broken, pinned by name. It has no refusal
    message of its own, so it wants the helper that raises -- and must not
    go back to the local boolean one, whose answer it would discard."""
    src = (BACKEND / "routes/venue_emails.py").read_text()
    fn = src[src.index("def delete_venue_email_history_item"):]
    fn = fn[:fn.index("\ndef ")]
    assert "check_venue_access as _require_venue" in fn
    assert "_require_venue(db, row[\"venue_id\"], user.id)" in fn
    code = "\n".join(l for l in fn.splitlines() if not l.lstrip().startswith("#"))
    assert "_venue_access_ok" not in code, (
        "a bool helper here would be a gate whose answer nobody reads")


def test_the_local_bool_helper_is_not_called_check_anything():
    """The name is the whole fix: a different contract gets a different
    name, so no call site can be moved between the two by eye."""
    src = (BACKEND / "routes/venue_emails.py").read_text()
    assert "def _venue_access_ok(db, venue_id" in src
    assert "def check_venue_access" not in src
