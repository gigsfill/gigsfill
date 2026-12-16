"""Closing an account must not drop other people's ratings.

The Jul 2026 audit found that account deletion hard-deleted every review the
leaving user had WRITTEN, so a venue with twenty five-star reviews lost the
ones authored by any departing user and its public rating fell although the
venue had done nothing. The fix was to keep the row and clear the author
link: *"the review's text + rating survive (aggregated into
avg_rating/review_count as normal) and only the author link is cleared for
privacy."*

**It never once executed.** `reviewer_user_id` was declared `NOT NULL` in
`db.py` and was NOT NULL in production, so `UPDATE ... SET reviewer_user_id
= NULL` raised `IntegrityError` every single time and the `except` branch's
historical hard DELETE was the only path there has ever been. Found
2026-12-16 while checking whether anything else in that function leaves a
cached aggregate stale; the comment describing the policy had read as
settled for five months.

SQLite cannot relax a NOT NULL in place, so production's two review tables
were rebuilt by hand that day -- 1 and 2 rows, copied row-for-row with the
named indexes recreated and `PRAGMA integrity_check` / `foreign_key_check`
compared before and after -- and `db.py` now declares the column nullable so
a fresh database agrees with the live one. The owner's call on which way it
should go: *"it's ok if reviews stay when a user is erased. if it's not that
complicated to remove them, that's fine too."* Keeping them is what the code
already claimed to do and is the only one of the two that spares a third
party, so that is the one made real.

What this file pins is the SHAPE, because the behavior follows from it: the
column is nullable wherever `db.py` declares it, the delete paths still try
the preserve first, and the hard-delete fallback -- which stays, as the
safety net for an unmigrated database -- still refreshes the aggregates it
invalidates, since that is now the only thing it is for.
"""

import ast
import os
import re
import sqlite3

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PY = os.path.join(REPO, "backend", "db.py")
ME = os.path.join(REPO, "backend", "routes", "me.py")
ADMIN = os.path.join(REPO, "backend", "routes", "admin.py")

REVIEW_TABLES = ("artist_reviews", "venue_reviews")


def _create_sql(table):
    """The CREATE TABLE text `db.py` declares for `table`."""
    src = open(DB_PY, encoding="utf-8").read()
    m = re.search(r"CREATE TABLE IF NOT EXISTS " + table + r"\s*\((.*?)\n\s*\)",
                  src, re.S)
    assert m, f"db.py no longer declares {table}"
    return m.group(1)


@pytest.mark.parametrize("table", REVIEW_TABLES)
def test_the_author_column_is_nullable(table):
    """The one line the whole policy rests on.

    Asserted on the DECLARATION rather than on a database, because a test
    database here is built from production's columns -- so it would inherit
    whatever production happens to have and could never catch db.py drifting
    back.
    """
    body = _create_sql(table)
    line = [ln for ln in body.split("\n")
            if re.match(r"\s*reviewer_user_id\b", ln)]
    assert line, f"{table} no longer declares reviewer_user_id at all"
    assert "NOT NULL" not in line[0].upper(), (
        f"{table}.reviewer_user_id is NOT NULL again. That makes account "
        f"deletion's `SET reviewer_user_id = NULL` raise, which sends it down "
        f"the hard-delete fallback -- and THAT erases reviews about other "
        f"people's venues and artists, dropping a rating they did nothing to "
        f"lose. It is the Jul 2026 bug, and it hid for five months precisely "
        f"because the policy comment reads as though it works.")


@pytest.mark.parametrize("table", REVIEW_TABLES)
def test_nulling_the_author_really_works_on_that_declaration(table):
    """Build the declared table and run the real statement against it.

    The assertion above is on source text; this one proves the text means
    what it says. A column declared `INTEGER` with a `CHECK` or a trigger
    could still refuse NULL, and the earlier version of this schema is the
    reminder that a policy can read correctly and never run.
    """
    conn = sqlite3.connect(":memory:")
    conn.execute(f"CREATE TABLE {table} ({_create_sql(table)}\n)")
    conn.execute(
        f"INSERT INTO {table} (gig_id, venue_id, artist_id, reviewer_user_id, "
        f"rating, review_text) VALUES (NULL, 1, 1, 7, 5, 'great room')")
    conn.commit()
    conn.execute(f"UPDATE {table} SET reviewer_user_id = NULL "
                 f"WHERE reviewer_user_id = 7")
    conn.commit()
    row = conn.execute(f"SELECT reviewer_user_id, rating, review_text "
                       f"FROM {table}").fetchone()
    assert row == (None, 5, "great room"), (
        f"{table}: clearing the author did not leave the review intact: {row}")
    assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 1, (
        "the row went away")
    conn.close()


def _fn_source(path, name):
    """The enclosing function's source, sliced by the AST rather than by a
    fixed window -- this repo's standing rule."""
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == name):
            return ast.get_source_segment(src, node) or ""
    raise AssertionError(f"{name} not found in {os.path.basename(path)}")


@pytest.mark.parametrize("path,fn", [(ME, "delete_account"),
                                     (ADMIN, "admin_delete_user")])
def test_both_delete_paths_try_to_preserve_first(path, fn):
    """Two doors into the same policy, and only one of them was ever fixed
    before -- the standing "count the doors" rule in this tree."""
    code = _fn_source(path, fn)
    for table in REVIEW_TABLES:
        assert re.search(r"UPDATE\s+" + table + r"\s+SET reviewer_user_id = NULL",
                         code), (
            f"{fn} no longer tries to clear the author on {table}; if it only "
            f"deletes, every departing user takes other people's reviews with "
            f"them")


@pytest.mark.parametrize("path,fn", [(ME, "delete_account"),
                                     (ADMIN, "admin_delete_user")])
def test_the_hard_delete_fallback_still_refreshes_the_aggregates(path, fn):
    """The fallback stays, and the recompute is the only thing it is for.

    On the preserve path no row goes away, so no average moves and the
    recompute is a no-op. It earns its place only when the fallback fires --
    on a database whose tables have not been rebuilt -- which is exactly the
    configuration where leaving it out would repeat the original bug.
    """
    code = _fn_source(path, fn)
    assert re.search(r"DELETE FROM artist_reviews WHERE reviewer_user_id",
                     code), f"{fn} dropped the fallback entirely"
    assert ("recompute_artist_rating" in code
            and "recompute_venue_rating" in code), (
        f"{fn}'s hard-delete fallback no longer refreshes the cached ratings "
        f"it invalidates. Those rows fed OTHER entities' avg_rating / "
        f"review_count -- see services/review_rating.py.")
    # And the ids must be read BEFORE the delete, or there is nothing left to
    # ask whose average moved.
    sel = code.find("SELECT DISTINCT artist_id FROM artist_reviews")
    dele = code.find("DELETE FROM artist_reviews WHERE reviewer_user_id")
    assert sel != -1 and sel < dele, (
        f"{fn} reads the affected artist ids after deleting the rows, which "
        f"can only ever return nothing")


def test_the_recompute_is_not_called_inside_the_transaction():
    """`delete_account` is ONE transaction until Step 4's commit.

    `recompute_artist_rating` commits its own write, so calling it mid-way
    would make a half-deleted account durable. The call sits after that
    commit for the same reason the filesystem cleanup below it does -- and
    getting this wrong is a mistake I made and caught in the same session, so
    it is pinned by POSITION rather than by presence.
    """
    code = _fn_source(ME, "delete_account")
    commit = code.find('db.execute(text("DELETE FROM users WHERE id = :uid")')
    call = code.find("_rar(db, _aid)")
    assert commit != -1, "the Step 4 user delete moved or was reworded"
    assert call != -1, "the rating recompute call is gone"
    assert call > commit, (
        "delete_account calls the rating recompute before its own commit. "
        "That helper commits, so everything the delete has done so far "
        "becomes durable mid-way and a later failure leaves a half-deleted "
        "account.")
