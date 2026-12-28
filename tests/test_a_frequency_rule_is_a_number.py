"""`artist_frequency_days` is INTEGER in name only, so the door must coerce.

SQLite's type affinity converts `"30"` to the integer 30 and is a silent
NO-OP on `"Weekly"`, which it stores as TEXT in a column declared INTEGER.
So a bad value is accepted at the write door without complaint and every
READER crashes on it afterwards: `gig_modal`'s `int(freq_days)` 500s the
gig modal for EVERY artist at that venue, not only the one whose booking
triggered it, and `open_gig_digest`'s `freq_days > 0` raises mid-sweep.

Found while filming the demo (2026-12-28): the video seed wrote the word
`"Weekly"` into that column and the artist gig modal 500'd. Production
holds only 28/30/60/90, and both number inputs are
`<input type="number" min="0" max="365">`, so no venue can do this through
the UI -- but none of the four doors is typed by FastAPI (each takes a bare
`dict`), so an API client could.

Section 2 is the half a behavioral test cannot see: every assertion in
section 1 calls the helper directly, so deleting its one use in a route
leaves them all green. That is the `_resolve_booking_contact` lesson --
the call site is the property, so it is read out of the AST.
"""

import ast
import sqlite3
from pathlib import Path

import pytest

from backend.utils import (FREQUENCY_DAYS_MAX, FREQUENCY_DAYS_MIN,
                           coerce_frequency_days)

ROOT = Path(__file__).resolve().parent.parent

# The four spellings one column family arrives under. They differ per door,
# which is exactly why the guard cannot live in a per-route Pydantic model.
KEYS = ("performance_frequency", "performance_frequency_days",
        "artist_frequency_days", "frequency_days_override")

HELPER_NAMES = ("coerce_frequency_days", "_cfd")

# Every door that writes one of these columns. Held against discovery in
# section 2 so a fifth cannot be added unnoticed.
DOORS = {
    "backend/routes/auth.py": 1,              # signup
    "backend/routes/venues.py": 3,            # create, PUT, respond-to-request
    "backend/routes/preferred_artists.py": 1,  # per-artist override PATCH
}


# ---------------------------------------------------------------- section 1
# What the helper does. A table, because the interesting cases are all
# different arms of one parse.

@pytest.mark.parametrize("raw,expected", [
    # A real answer survives, in every shape a form or client sends it.
    (30, 30), ("30", 30), (" 30 ", 30), (30.0, 30), ("30.9", 30), (30.9, 30),
    # ZERO IS AN ANSWER: it is this field's spelling of "unlimited", and a
    # coercer that read it as absent would silently impose a 30-day rule on
    # every venue that chose no limit at all.
    (0, 0), ("0", 0),
    # Unreadable means NOT TOLD, so it lands on the caller's default.
    ("Weekly", None), ("weekly", None), ("", None), ("   ", None),
    (None, None), ([], None), ({}, None),
    # `float()` takes these and `int()` then raises OverflowError, which a
    # bare ValueError guard does not catch -- so "inf" 500s the write door.
    ("inf", None), ("-inf", None), ("Infinity", None), ("1e400", None),
    ("nan", None),
    # A bool would otherwise read as a ONE-DAY rule, which is the strictest
    # value the field has; the `is_admin` trap, one column over.
    (True, None), (False, None),
    # Out of range CLAMPS rather than falling back: a number we can read is
    # an intention we can honor. Negative means no limit, which is what 0
    # already spells and what every reader's `> 0` test already does.
    (1000, FREQUENCY_DAYS_MAX), ("1e3", FREQUENCY_DAYS_MAX),
    (-5, FREQUENCY_DAYS_MIN), ("-5", FREQUENCY_DAYS_MIN),
])
def test_the_helper_reads_what_it_can_and_refuses_the_rest(raw, expected):
    assert coerce_frequency_days(raw) == expected


def test_the_default_belongs_to_the_caller():
    """The two create paths pass 30; both update paths pass None.

    An unreadable value on a PUT must leave the stored rule ALONE rather
    than reset it to a figure the venue never typed -- so the fallback
    cannot be baked into the helper.
    """
    assert coerce_frequency_days("Weekly", default=30) == 30
    assert coerce_frequency_days("Weekly") is None
    assert coerce_frequency_days(None, default=30) == 30
    assert coerce_frequency_days(None) is None
    # A readable value ignores the default in both directions.
    assert coerce_frequency_days("14", default=30) == 14
    assert coerce_frequency_days(0, default=30) == 0


def test_the_range_is_the_one_the_inputs_declare():
    """`min="0" max="365"` on both number inputs is the contract."""
    assert (FREQUENCY_DAYS_MIN, FREQUENCY_DAYS_MAX) == (0, 365)
    for page in ("app/signup-new.html", "app/user-profile.html"):
        src = (ROOT / page).read_text()
        assert 'min="0"' in src and 'max="365"' in src, (
            f"{page} no longer declares the range the server clamps to")


# ---------------------------------------------------------------- section 2
# The call sites. Deleting the helper from a route leaves section 1 green.

def _wrapped_and_raw(path):
    """(reads inside a helper call, reads outside one) for one file."""
    tree = ast.parse((ROOT / path).read_text())

    def key_reads(node):
        """Every read of a frequency key off the REQUEST BODY under `node`.

        Scoped to a receiver literally named `data`, which is the bare
        `dict` every one of these routes takes as its body. A read off a
        DB ROW -- `(_vf or {}).get("artist_frequency_days")`,
        `pref.get("frequency_days_override")` -- is correctly uncoerced
        and must not be swept: the guard belongs at the door, and a sweep
        that cannot tell a row from a body reports six false offenders
        and hides itself behind them.
        """
        out = []
        for n in ast.walk(node):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr == "get" and n.args
                    and isinstance(n.func.value, ast.Name)
                    and n.func.value.id == "data"
                    and isinstance(n.args[0], ast.Constant)
                    and n.args[0].value in KEYS):
                out.append(n.args[0].value)
            elif (isinstance(n, ast.Subscript)
                  and isinstance(n.value, ast.Name) and n.value.id == "data"
                  and isinstance(n.slice, ast.Constant)
                  and n.slice.value in KEYS):
                out.append(n.slice.value)
        return out

    # Names assigned a key read, scoped to the function they are assigned
    # in. Module-wide resolution is the trap `test_the_act_is_a_team_
    # everywhere.py` records: a common name like `val` is assigned in many
    # functions and would borrow a helper call from an unrelated one.
    _funcs = [n for n in ast.walk(tree)
              if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    # Innermost first (ast.walk is breadth-first, so reversing deepens it),
    # module last. `done` is what keeps a call from being counted once per
    # enclosing scope -- without it every door reads as two.
    scopes = list(reversed(_funcs)) + [tree]

    wrapped, seen, done = [], [], set()
    for scope in scopes:
        names = {}           # local name -> the key it was assigned
        for n in ast.walk(scope):
            if isinstance(n, ast.Assign) and len(n.targets) == 1 \
                    and isinstance(n.targets[0], ast.Name):
                got = key_reads(n.value)
                if len(got) == 1:
                    names[n.targets[0].id] = got[0]
        for n in ast.walk(scope):
            if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                    and n.func.id in HELPER_NAMES) or id(n) in done:
                continue
            done.add(id(n))
            direct = key_reads(n)
            by_name = [names[a.id] for a in n.args
                       if isinstance(a, ast.Name) and a.id in names]
            keys = direct + by_name
            if not keys:
                raise AssertionError(
                    f"{path}: a {n.func.id}() call at line {n.lineno} is not "
                    f"reading a frequency key off the request body -- the "
                    f"sweep cannot tell whether that door is covered.")
            wrapped.extend(keys)
            seen.extend(keys)

    raw = list(key_reads(tree))
    for k in seen:
        if k in raw:
            raw.remove(k)
    return wrapped, raw


@pytest.mark.parametrize("path,expected_doors", sorted(DOORS.items()))
def test_every_door_coerces_before_it_binds(path, expected_doors):
    wrapped, raw = _wrapped_and_raw(path)
    assert not raw, (
        f"{path} reads {raw} and binds it RAW. SQLite accepts a string in "
        f"this INTEGER column and every reader then crashes on it.")
    assert len(wrapped) == expected_doors, (
        f"{path}: {len(wrapped)} coerced doors, expected {expected_doors}. "
        f"A door added here needs coerce_frequency_days and a count bump.")


def test_no_fifth_door_writes_these_columns_uncoerced():
    """Discovery, so the roster above cannot go stale silently."""
    offenders = {}
    for py in (ROOT / "backend").rglob("*.py"):
        rel = str(py.relative_to(ROOT))
        _, raw = _wrapped_and_raw(rel)
        if raw:
            offenders[rel] = raw
    assert not offenders, (
        f"uncoerced reads of a frequency key: {offenders}. Wrap each in "
        f"coerce_frequency_days and add the file to DOORS.")


# ---------------------------------------------------------------- section 3
# The premise. The constraint IS the bug, so prove the column really does
# accept a string -- a test that assumed otherwise would pass against a
# door with no guard at all.

def test_an_integer_column_really_does_hold_a_word():
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE venues (id INTEGER, artist_frequency_days INTEGER)")
    con.execute("INSERT INTO venues VALUES (1, 'Weekly')")
    con.execute("INSERT INTO venues VALUES (2, '30')")

    kept = con.execute(
        "SELECT typeof(artist_frequency_days), artist_frequency_days "
        "FROM venues ORDER BY id").fetchall()
    # Affinity converted the numeric string and left the word alone.
    assert kept == [("text", "Weekly"), ("integer", 30)], kept

    # And that survivor is what every reader crashes on.
    with pytest.raises(ValueError):
        int(kept[0][1])
    with pytest.raises(TypeError):
        kept[0][1] > 0           # open_gig_digest's own test

    # The door is the fix: nothing unreadable reaches the bind.
    assert coerce_frequency_days("Weekly", default=30) == 30
    con.close()


# ---------------------------------------------------------------- section 4
# WHICH default each door passes. This survived the first draft: dropping
# `default=30` from signup leaves every other assertion here green and
# `test_fresh_signup.py` green too (its venue sends the field), while a
# signup that OMITS it silently stores NULL instead of 30 -- so the figure
# lives only in the keyword, and the keyword is the thing to pin.
#
# The two directions are opposite on purpose and neither tolerates the
# other's value: a create path with no default writes NULL where the form
# promises 30, and an update path given 30 RESETS a rule the venue never
# retyped, which is the destructive half.
EXPECTED_DEFAULT = {
    ("backend/routes/auth.py", "performance_frequency"): 30,
    ("backend/routes/venues.py", "performance_frequency_days"): 30,
    ("backend/routes/venues.py", "artist_frequency_days"): None,
    ("backend/routes/venues.py", "frequency_days_override"): None,
    ("backend/routes/preferred_artists.py", "frequency_days_override"): None,
}


def _defaults(path):
    """{key: the default this door passes} read out of the AST."""
    tree = ast.parse((ROOT / path).read_text())
    found = {}

    def one_key(node):
        for n in ast.walk(node):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr == "get" and n.args
                    and isinstance(n.func.value, ast.Name)
                    and n.func.value.id == "data"
                    and isinstance(n.args[0], ast.Constant)
                    and n.args[0].value in KEYS):
                return n.args[0].value
            if (isinstance(n, ast.Subscript)
                    and isinstance(n.value, ast.Name) and n.value.id == "data"
                    and isinstance(n.slice, ast.Constant)
                    and n.slice.value in KEYS):
                return n.slice.value
        return None

    for fn in [n for n in ast.walk(tree)
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        names = {}
        for n in ast.walk(fn):
            if (isinstance(n, ast.Assign) and len(n.targets) == 1
                    and isinstance(n.targets[0], ast.Name)):
                k = one_key(n.value)
                if k:
                    names[n.targets[0].id] = k
        for n in ast.walk(fn):
            if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                    and n.func.id in HELPER_NAMES):
                continue
            key = one_key(n)
            if key is None:
                key = next((names[a.id] for a in n.args
                            if isinstance(a, ast.Name) and a.id in names), None)
            if key is None:
                continue
            # Positional second arg or `default=`; absent means None.
            dflt = None
            if len(n.args) > 1 and isinstance(n.args[1], ast.Constant):
                dflt = n.args[1].value
            for kw in n.keywords:
                if kw.arg == "default" and isinstance(kw.value, ast.Constant):
                    dflt = kw.value.value
            found[key] = dflt
    return found


@pytest.mark.parametrize("path", sorted(DOORS))
def test_each_door_passes_its_own_fallback(path):
    got = _defaults(path)
    want = {k: v for (p, k), v in EXPECTED_DEFAULT.items() if p == path}
    assert got == want, (
        f"{path} defaults are {got}, expected {want}. A create door with no "
        f"default stores NULL where the form promises 30; an update door "
        f"given one resets a rule the venue never retyped.")
