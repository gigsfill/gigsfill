"""Every index `db.py` declares must name columns `db.py` also declares.

`setup_database()` is one giant function that declares both the tables (a
`CREATE TABLE IF NOT EXISTS` each, plus ~40 additive `_add_columns()` calls)
and the ~160 indexes over them. So it can be checked against ITSELF: an index
naming a column no table in the same file declares is a statement about a
schema that does not exist.

Found 2026-12-16 by diffing the declared index names against production's
`sqlite_master`. Two of 161 were missing live:

    CREATE INDEX IF NOT EXISTS idx_artists_vanity_slug ON artists(vanity_slug)
    CREATE INDEX IF NOT EXISTS idx_venues_vanity_slug  ON venues(vanity_slug)

**No such column has ever existed on either table.** Vanity slugs live in
their own table -- `vanity_urls(slug PRIMARY KEY, entity_type, entity_id)` --
which is properly keyed for both shapes `routes/vanity.py` queries, so the
indexes were not merely absent but unnecessary. Each sat inside
`try: ... except Exception: pass`, so they failed silently on every boot
since Jun 2026, and the comment above them asserted that
*"users(vanity_slug) + artists(vanity_slug) + venues(vanity_slug) cover the
slug resolver"* -- three columns, none of which is real. They cost nothing,
which is exactly why nobody noticed; the comment is the part that would have
cost the next reader an afternoon.

**Why a swallowed `CREATE INDEX` is worth a test even though it is free.**
The same `try/except: pass` wrapper is on nearly every index in that
function, for a good reason -- an index over a table a later migration
creates must not abort the boot. That makes the wrapper blind in both
directions: a genuinely-needed index silently absent reads exactly like a
dead one. Nothing distinguishes them at runtime, so the distinction has to
be drawn here.

NOT a production-schema check. This compares `db.py` against `db.py`, so it
runs anywhere and needs no database. The live schema can and does diverge
(see `idx_transactions_gig_artist`, which production has and this file does
not create, and `idx_vanity_entity`, created by `routes/affiliate.py` and
`routes/vanity.py` rather than here) -- a divergence sweep needs the real
file and belongs in an operational check, not a unit test.
"""

import os
import re

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PY = os.path.join(REPO, "backend", "db.py")

# Columns SQLite gives every table for free, plus expression-index pieces that
# are not column names at all.
_IMPLICIT = {"rowid", "oid", "_rowid_"}
_SQL_NOISE = {"asc", "desc", "collate", "nocase", "binary", "rtrim"}


def _code():
    """db.py with `#` comment lines blanked, line count preserved.

    Load-bearing: the tombstone this test was written for QUOTES both dead
    statements, so a raw-text scan would find `artists(vanity_slug)` in the
    comment explaining its removal and report the bug as still present. That
    exact trap is recorded five times in CLAUDE.md and has bitten twice.
    """
    src = open(DB_PY, encoding="utf-8").read()
    return "\n".join("" if ln.lstrip().startswith("#")
                     else re.sub(r"\s+#\s.*$", "", ln)
                     for ln in src.split("\n"))


def _bracket_slice(code, open_idx):
    """Text inside the [...] starting at `open_idx`, by COUNTING brackets.

    A non-greedy `\\[(.*?)\\]` stops at the first `]`, and these lists
    contain one -- `transactions`' column list has a `"... [FREE_TRIAL] ..."`
    style literal in it, so the first draft read 933 of its 2,600 characters
    and then reported `parent_transaction_id` and `self_pay_invoice_id` as
    columns that do not exist. They do. Slice to brackets, never to the next
    delimiter: the same rule CLAUDE.md records for braces.
    """
    depth = 0
    for i in range(open_idx, len(code)):
        ch = code[i]
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return code[open_idx + 1:i]
    return code[open_idx + 1:]


def _declared_columns(code):
    """{table: {column, ...}} from every CREATE TABLE and _add_columns call."""
    cols = {}
    for m in re.finditer(
            r'CREATE TABLE (?:IF NOT EXISTS )?["`]?(\w+)["`]?\s*\((.*?)\n\s*\)\s*["\']',
            code, re.S | re.I):
        table, body = m.group(1), m.group(2)
        found = set()
        for line in body.split("\n"):
            line = line.strip().rstrip(",")
            if not line:
                continue
            first = line.split()[0].strip('"`[]')
            upper = first.upper()
            if upper in ("PRIMARY", "UNIQUE", "FOREIGN", "CHECK", "CONSTRAINT"):
                continue
            if re.match(r"^\w+$", first):
                found.add(first.lower())
        cols.setdefault(table.lower(), set()).update(found)

    # Additive migrations. `_add_columns` takes a list of plain strings in
    # the form "col TYPE DEFAULT ..." -- NOT ("col", "TYPE") tuples, which is
    # what the first draft of this parser assumed. It reported six real
    # columns as missing (users.calendar_token, users.affiliate_code,
    # transactions.parent_transaction_id, ...), every one of which exists in
    # production. The scanner was the bug.
    #
    # Read PER LINE, not with a quote-pair regex. These lists carry prose
    # comments containing apostrophes ("we cover fees", 'Slot {id}%'), and a
    # scan for quoted runs desynchronises on the first one -- it read 16 of
    # the `transactions` list's 21 columns and captured a bare comma as the
    # 17th, which is how `parent_transaction_id` came to be reported as a
    # column that does not exist. The file's format is one `"col TYPE",` per
    # line, so a line-anchored match is exact.
    _ITEM = re.compile(r"""^["'](\w+)[^"']*["']\s*,?\s*$""")
    for m in re.finditer(r'_add_columns\(\s*\w+\s*,\s*["\'](\w+)["\']\s*,\s*\[',
                         code, re.S):
        table = m.group(1)
        items = _bracket_slice(code, m.end() - 1)
        found = set()
        for line in items.split("\n"):
            lm = _ITEM.match(line.strip())
            if lm:
                found.add(lm.group(1).lower())
        cols.setdefault(table.lower(), set()).update(found)
    for m in re.finditer(r'ALTER TABLE ["`]?(\w+)["`]?\s+ADD COLUMN ["`]?(\w+)',
                         code, re.I):
        cols.setdefault(m.group(1).lower(), set()).add(m.group(2).lower())
    return cols


def _declared_indexes(code):
    """[(name, table, [columns], is_expression)] for every CREATE INDEX."""
    out = []
    for m in re.finditer(
            r'CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?["`]?(\w+)["`]?'
            r'\s+ON\s+["`]?(\w+)["`]?\s*\((.*?)\)',
            code, re.I | re.S):
        name, table, cols_raw = m.group(1), m.group(2), m.group(3)
        parts = [p.strip() for p in cols_raw.split(",")]
        names, expr = [], False
        for p in parts:
            # strip a trailing ASC/DESC/COLLATE ...
            p = re.sub(r"\s+(ASC|DESC)$", "", p, flags=re.I).strip('"`[] ')
            if not re.match(r"^\w+$", p) or p.lower() in _SQL_NOISE:
                expr = True
                continue
            names.append(p.lower())
        out.append((name, table.lower(), names, expr))
    return out


@pytest.fixture(scope="module")
def schema():
    code = _code()
    cols = _declared_columns(code)
    idx = _declared_indexes(code)
    return code, cols, idx


def test_the_scan_found_the_schema(schema):
    """Presence half. Every assertion below is an ABSENCE, and an absence
    over an empty scan passes for free -- this repo's standing trap."""
    _, cols, idx = schema
    assert len(cols) >= 40, f"only {len(cols)} tables parsed out of db.py"
    assert len(idx) >= 100, f"only {len(idx)} CREATE INDEX statements parsed"
    # Landmarks, so a regex that silently matched something else fails loudly.
    assert "gigs" in cols and "date" in cols["gigs"], sorted(cols.get("gigs", []))[:8]
    assert "gig_slots" in cols and "slot_number" in cols["gig_slots"]
    assert any(n == "idx_transactions_gig_artist_status" for n, _, _, _ in idx), (
        "the index landmark is gone; the CREATE INDEX regex probably matched "
        "nothing it should have")


def test_every_index_names_a_column_that_exists(schema):
    """The rule.

    Skips a table `db.py` does not create -- a few indexes are declared over
    tables that other modules own -- because this file can only speak for the
    schema it declares. An index over a table it DOES create, naming a column
    it does not, is a contradiction inside one function.
    """
    _, cols, idx = schema
    bad = []
    for name, table, columns, is_expr in idx:
        if table not in cols:
            continue
        for col in columns:
            if col in _IMPLICIT or col in cols[table]:
                continue
            bad.append((name, table, col))
    assert not bad, (
        "these indexes name a column no CREATE TABLE or _add_columns in "
        "db.py declares, so they can only ever fail -- silently, because "
        "nearly every one of them sits in a `try: ... except: pass`:\n"
        + "\n".join(f"  {n}  ON {t}({c})  <- no such column" for n, t, c in bad)
        + "\n\nEither the column migration is missing or the index is aimed "
          "at the wrong table. `idx_artists_vanity_slug` was the latter: "
          "slugs live in vanity_urls, which is keyed already.")


def test_the_two_dead_vanity_indexes_stay_dead(schema):
    """A tombstone, because the comment that replaced them quotes their SQL.

    Asserted on COMMENT-STRIPPED source for that reason -- the tombstone
    names `artists(vanity_slug)` on purpose, so a raw-text check here would
    fail against the fix.
    """
    code, cols, _ = schema
    for table in ("artists", "venues", "users"):
        assert "vanity_slug" not in cols.get(table, set()), (
            f"db.py now declares {table}.vanity_slug. If that is real, the "
            f"slug resolver should be reading it instead of vanity_urls -- "
            f"and routes/vanity.py still reads vanity_urls, so one of the "
            f"two is now wrong.")
    assert "idx_artists_vanity_slug" not in code, (
        "idx_artists_vanity_slug is back. It indexes a column that has never "
        "existed; slugs live in vanity_urls(slug PRIMARY KEY, entity_type, "
        "entity_id), whose own keys already cover both of routes/vanity.py's "
        "query shapes.")
    assert "idx_venues_vanity_slug" not in code, "idx_venues_vanity_slug is back"


def test_the_comment_no_longer_names_columns_that_do_not_exist(schema):
    """The part that actually cost something.

    The dead indexes were free; the comment above them told the next reader
    that three `vanity_slug` columns cover the slug resolver. CLAUDE.md's own
    rule -- verify a named reference before writing it into a comment -- and
    this is the check for it in the one place it was broken.
    """
    src = open(DB_PY, encoding="utf-8").read()
    i = src.find("Perf indexes (Jun 2026")
    assert i != -1, "the perf-index comment block moved or was reworded"
    block = src[i:i + 2000]
    assert "vanity_urls" in block, (
        "the perf-index comment no longer names vanity_urls, which is where "
        "slugs actually live -- the correction is the point of this block")
    assert "users(vanity_slug)" not in block, (
        "the comment claims a users.vanity_slug column again; there is none")
