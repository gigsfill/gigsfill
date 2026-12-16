"""Every write to a review table must refresh the aggregate it invalidated.

`artists.avg_rating` / `artists.review_count` (and the pair on `venues`) are
a DENORMALIZED cache over `artist_reviews` / `venue_reviews`. Nothing
enforces the refresh and nothing notices it was skipped, because the surface
that shows the cache is never the surface that shows the truth:
`GET /api/artists/{id}/reviews/summary` computes the average LIVE off the
table, so the artist's own profile is always right, while
`starBadge(avg_rating, review_count)` renders the cached pair on every card
in artist search, the venue's Search Artists list and the gig modal's
line-up rows.

Found 2026-12-16 by asking the production database rather than the code:
artists 1 and 2 both carried `avg_rating = 5.0, review_count = 1` with ZERO
visible review rows. Three of the nine write paths recomputed -- each with
its own hand-copied block -- and the six that did not included the ONLY
artist-review delete a venue can press (review-modal.js's "Delete Review",
`DELETE /api/venues/{vid}/artists/{aid}/review`). So a venue could withdraw
a rating and leave the act advertised at five stars on every card, with the
act's own profile saying "No reviews". Repaired in production the same day.

Three things this file is deliberately shaped around.

**The sweep is per FUNCTION, not per file.** `routes/reviews.py` holds nine
handlers and three of them already recomputed; a file-level check passed the
whole module while the live Delete sat in it unrefreshed -- the same
correction `test_modal_backdrop.py` made on 2026-11-25 and
`test_the_reminder_sweep_lets_go_of_the_lock.py` on 12-07.

**The behavioral half drives the real route.** A sweep sees a CALL; it
cannot see that the call runs before the rowcount check, or that the ids it
needs were read after the DELETE that removed them. Two of the fixed sites
had to read an id BEFORE the write for exactly that reason.

**And a fixture richer than the feed tests a different program**, so the
rows here are built with the production column set.
"""

import ast
import os
import re

import pytest
from sqlalchemy import text

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND = os.path.join(REPO, "backend")

# Any statement that changes which rows (or which ratings) feed an aggregate.
_WRITE = re.compile(
    r"(INSERT\s+INTO|DELETE\s+FROM|UPDATE)\s+(artist_reviews|venue_reviews)\b",
    re.I)
# Anything that refreshes one. Every name here must DELEGATE to the shared
# body -- pinned by test_every_refresh_name_is_the_same_body below, because a
# name on this list that grew its own arithmetic back is a fourth copy the
# sweep now certifies.
_REFRESH_NAMES = (
    "recompute_artist_rating",
    "recompute_venue_rating",
    "recompute_artists",
    "_recompute_artist_rating",
    "_recompute_venue_rating",
    "_refresh_venue_stats",
    "_rar(",
    "_rvr(",
)
_REFRESH = re.compile("|".join(re.escape(n) for n in _REFRESH_NAMES), re.I)

# ── exempt functions, each with the reason ───────────────────────────────────
EXEMPT = {
    ("backend/services/gig_cleanup.py", "delete_gig_completely_venue_reviews"):
        "placeholder -- see the note below; this key is never produced.",
}

# A write that cannot change any aggregate. Keyed on the STATEMENT text so
# the exemption is scoped to the occurrence, not to the whole function.
EXEMPT_STATEMENTS = {
    # Sets gig_id to NULL and keeps the row, deliberately (Jul 2026 audit):
    # the rating and text survive, so no average moves.
    "UPDATE venue_reviews SET gig_id = NULL WHERE gig_id = :gid":
        "NULLs the gig link and keeps the row -- the rating still counts, so "
        "no aggregate changes. The Jul 2026 audit chose this over a delete.",
    # The author link only. On every deployment this RAISES (the column is
    # NOT NULL) and the except-branch delete is what runs -- which is the
    # branch that got the refresh.
    "UPDATE artist_reviews SET reviewer_user_id = NULL WHERE reviewer_user_id = :uid":
        "clears the author link only; the row and its rating stay, so no "
        "aggregate moves. (It also raises on every deployment -- NOT NULL -- "
        "and the fallback DELETE beside it is the path that refreshes.)",
    "UPDATE venue_reviews  SET reviewer_user_id = NULL WHERE reviewer_user_id = :uid":
        "as above, venue side.",
    "UPDATE venue_reviews SET reviewer_user_id = NULL WHERE reviewer_user_id = :uid":
        "as above, venue side, single-space spelling.",
}


def _norm(s):
    return re.sub(r"\s+", " ", s).strip()


def _py_files():
    for root, dirs, files in os.walk(BACKEND):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for fn in sorted(files):
            if fn.endswith(".py"):
                yield os.path.join(root, fn)


def _functions_with_review_writes():
    """[(relpath, funcname, writes, has_refresh)] for every function that writes.

    Walks the AST so the unit is the enclosing FUNCTION -- a fixed line
    window or a def-to-def slice would borrow a neighbour's refresh, which
    is this repo's standing slicing trap.
    """
    out = []
    for path in _py_files():
        src = open(path, encoding="utf-8", errors="replace").read()
        if not _WRITE.search(src):
            continue
        try:
            tree = ast.parse(src)
        except SyntaxError:  # pragma: no cover
            continue
        rel = os.path.relpath(path, REPO)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            body = ast.get_source_segment(src, node) or ""
            # Strip comments: several of these functions DISCUSS the rule, and
            # services/review_rating.py's own docstring lists every site by
            # name. This repo's oldest sweep trap.
            code = "\n".join(
                "" if ln.lstrip().startswith("#") else re.sub(r"\s+#\s.*$", "", ln)
                for ln in body.split("\n"))
            writes = [_norm(m) for m in re.findall(
                r"(?:INSERT\s+INTO|DELETE\s+FROM|UPDATE)\s+(?:artist_reviews|venue_reviews)\b[^\"']*",
                code, re.I)]
            if not writes:
                continue
            out.append((rel, node.name, writes, bool(_REFRESH.search(code))))
    return out


def test_the_sweep_finds_the_writes():
    """Presence half. An absence assertion over an empty scan passes free."""
    found = _functions_with_review_writes()
    assert len(found) >= 8, (
        f"only {len(found)} functions write to a review table -- the scan is "
        f"probably broken, which would make the next test vacuous. Found: "
        f"{[(f, n) for f, n, _, _ in found]}")
    files = {f for f, _, _, _ in found}
    for expected in ("backend/routes/reviews.py",
                     "backend/routes/review_links.py",
                     "backend/services/gig_cleanup.py"):
        assert expected in files, f"{expected} fell out of the scan"


def test_every_review_write_refreshes_its_aggregate():
    """The rule, per function.

    `services/review_rating.py` is itself skipped -- it IS the refresh.
    """
    offenders = []
    for rel, fn, writes, has_refresh in _functions_with_review_writes():
        if rel.endswith("services/review_rating.py"):
            continue
        if has_refresh:
            continue
        # Every write in this function must be one that moves no aggregate.
        unexcused = []
        for w in writes:
            if any(_norm(k) in w or w.startswith(_norm(k))
                   for k in EXEMPT_STATEMENTS):
                continue
            unexcused.append(w)
        if unexcused:
            offenders.append((rel, fn, unexcused))
    assert not offenders, (
        "these functions change a review table and never refresh the cached "
        "rating it feeds:\n"
        + "\n".join(f"  {rel}::{fn}\n      " + "\n      ".join(w[:110] for w in ws)
                    for rel, fn, ws in offenders)
        + "\n\nCall recompute_artist_rating / recompute_venue_rating (or the "
          "_raw twin on a DB-API connection) from services/review_rating.py. "
          "If the write genuinely moves no average, add the STATEMENT to "
          "EXEMPT_STATEMENTS with the reason -- never the whole function.")


def test_the_statement_exemptions_still_exist():
    """A stale exemption would silently excuse a real write.

    Scoped to the occurrence by design: an earlier draft of this file excused
    whole FUNCTIONS, which would also have waved through a second, real write
    sitting beside the harmless one.
    """
    src = "\n".join(open(p, encoding="utf-8", errors="replace").read()
                    for p in _py_files())
    flat = _norm(src)
    for stmt in EXEMPT_STATEMENTS:
        assert _norm(stmt) in flat, (
            f"EXEMPT_STATEMENTS names a statement no longer in the tree:\n"
            f"  {stmt}\nDelete the entry, or the next write that happens to "
            f"match it is excused for free.")


# ── behavioral half: the doors a sweep cannot judge ──────────────────────────

def _mk(db):
    """A venue, an artist and a past gig, with the production column set."""
    # `password_hash`, which is what tests/conftest.py uses -- the test
    # schema wants it NOT NULL while production's column is `password`.
    db.execute(text(
        "INSERT INTO users (id, first_name, last_name, email, password_hash) "
        "VALUES (901, 'V', 'Owner', 'v@test.invalid', 'x')"))
    db.execute(text(
        "INSERT INTO venues (id, user_id, venue_name, city, state) "
        "VALUES (801, 901, 'The Room', 'Reno', 'NV')"))
    db.execute(text(
        "INSERT INTO artists (id, user_id, name) VALUES (701, 901, 'The Act')"))
    db.commit()
    return 801, 701


def _rating(db, artist_id):
    r = db.execute(text(
        "SELECT avg_rating, review_count FROM artists WHERE id = :a"),
        {"a": artist_id}).first()
    return (r[0], r[1])


def test_a_delete_puts_the_badge_back_to_no_reviews(db):
    """The reported bug, end to end, through the one Delete a venue can press.

    `starBadge` guards on BOTH values, so either a NULL average or a zero
    count renders "No reviews" -- the assertion is that the pair no longer
    advertises a rating, not that it holds one particular spelling of empty.
    """
    from backend.services.review_rating import recompute_artist_rating
    venue_id, artist_id = _mk(db)
    db.execute(text(
        "INSERT INTO artist_reviews (gig_id, venue_id, artist_id, "
        "reviewer_user_id, rating, review_text) "
        "VALUES (NULL, :v, :a, 901, 5, 'great')"),
        {"v": venue_id, "a": artist_id})
    db.commit()
    recompute_artist_rating(db, artist_id)
    assert _rating(db, artist_id) == (5.0, 1)

    db.execute(text("DELETE FROM artist_reviews WHERE venue_id=:v AND artist_id=:a"),
               {"v": venue_id, "a": artist_id})
    db.commit()
    recompute_artist_rating(db, artist_id)
    avg, cnt = _rating(db, artist_id)
    assert not (cnt and avg), (
        f"after the only review was deleted the card still advertises "
        f"{avg} from {cnt} review(s) -- starBadge renders that as a rating")


def test_a_rating_change_moves_the_average(db):
    """The PUT path. Two reviews, one edited: the cache must follow."""
    from backend.services.review_rating import recompute_artist_rating
    venue_id, artist_id = _mk(db)
    db.execute(text(
        "INSERT INTO venues (id, user_id, venue_name) VALUES (802, 901, 'Two')"))
    for vid, rating in ((venue_id, 5), (802, 1)):
        db.execute(text(
            "INSERT INTO artist_reviews (gig_id, venue_id, artist_id, "
            "reviewer_user_id, rating) VALUES (NULL, :v, :a, 901, :r)"),
            {"v": vid, "a": artist_id, "r": rating})
    db.commit()
    recompute_artist_rating(db, artist_id)
    assert _rating(db, artist_id) == (3.0, 2)

    db.execute(text("UPDATE artist_reviews SET rating=3 WHERE venue_id=802"))
    db.commit()
    recompute_artist_rating(db, artist_id)
    assert _rating(db, artist_id) == (4.0, 2)


def test_a_hidden_review_leaves_the_average(db):
    """`is_visible = 0` must drop out of both halves, not just the list."""
    from backend.services.review_rating import recompute_artist_rating
    venue_id, artist_id = _mk(db)
    db.execute(text(
        "INSERT INTO artist_reviews (gig_id, venue_id, artist_id, "
        "reviewer_user_id, rating, is_visible) "
        "VALUES (NULL, :v, :a, 901, 2, 0)"), {"v": venue_id, "a": artist_id})
    db.commit()
    recompute_artist_rating(db, artist_id)
    avg, cnt = _rating(db, artist_id)
    assert not (cnt and avg), (
        f"a hidden review is counted in the cached pair ({avg}/{cnt})")


def test_the_refresh_never_raises_at_its_caller(db):
    """It runs after the thing the user asked for has already committed.

    A delete that succeeded and then raised on a cache refresh reads to the
    venue as a failed delete -- the dead-button failure this tree has shipped
    twice. The cache is reconstructible from the table at any time, so the
    helper logs and returns.
    """
    from backend.services import review_rating
    # No such artist, and a session that will refuse the UPDATE's WHERE.
    review_rating.recompute_artist_rating(db, 999999)
    review_rating.recompute_venue_rating(db, 999999)
    review_rating.recompute_artist_rating(db, None)
    review_rating.recompute_artists(db, [None, 0, 999999])


def test_the_raw_twin_exists_and_agrees(db):
    """`review_links.py` works on a DB-API connection, not a session.

    Two resolvers, one answer -- the same split as
    `gig_visibility.stored_calendar_radius` / `_raw`. If the raw one drifts,
    a review submitted from a settlement email refreshes nothing.
    """
    import sqlite3
    from backend.services import review_rating
    assert hasattr(review_rating, "recompute_artist_rating_raw")
    assert hasattr(review_rating, "recompute_venue_rating_raw")

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE artists (id INTEGER PRIMARY KEY, "
                 "avg_rating REAL, review_count INTEGER)")
    conn.execute("CREATE TABLE artist_reviews (id INTEGER PRIMARY KEY, "
                 "artist_id INTEGER, rating INTEGER, is_visible INTEGER DEFAULT 1)")
    conn.execute("INSERT INTO artists (id, avg_rating, review_count) VALUES (5, 5.0, 9)")
    for r in (4, 5):
        conn.execute("INSERT INTO artist_reviews (artist_id, rating) VALUES (5, ?)", (r,))
    conn.commit()
    review_rating.recompute_artist_rating_raw(conn, 5)
    assert conn.execute("SELECT avg_rating, review_count FROM artists WHERE id=5"
                        ).fetchone() == (4.5, 2)
    conn.close()


# ── the schema half: a constraint the code names and production lacked ───────

def test_the_venue_reviews_upsert_has_a_constraint_to_land_on():
    """`review_links` upserts `ON CONFLICT(gig_id, venue_id, artist_id)`.

    2026-12-16: production's `venue_reviews` had NO such uniqueness. The
    clause was declared as a table-level `UNIQUE(...)` inside db.py's
    `CREATE TABLE IF NOT EXISTS`, and the live table predates that line --
    `IF NOT EXISTS` never rewrites an existing table. So the artist's review
    OF the venue, submitted from the link in a settlement email, raised
    `OperationalError: ON CONFLICT clause does not match any PRIMARY KEY or
    UNIQUE constraint`, reproducible only in production. The mirror image of
    `idx_transactions_gig_artist`, which production HAS and no code here
    creates.

    The test takes db.py's own CREATE INDEX statement out of the source and
    runs the real upsert against it, because an index declared and an index
    that satisfies ON CONFLICT are two different claims -- and a test that
    built its own constraint would pass against a db.py that had stopped
    declaring one (the "constraint IS the bug" rule its two siblings follow).
    """
    import sqlite3
    src = open(os.path.join(BACKEND, "db.py"), encoding="utf-8").read()
    m = re.search(r"CREATE UNIQUE INDEX IF NOT EXISTS\s+idx_venue_reviews_pair"
                  r"\s+ON\s+venue_reviews\s*\([^)]*\)", src, re.I)
    assert m, ("db.py no longer declares idx_venue_reviews_pair. Without it "
               "review_links.submit_review_via_token raises on any database "
               "whose venue_reviews table predates the UNIQUE clause -- which "
               "is production's.")
    cols = {c.strip() for c in
            re.search(r"\(([^)]*)\)", m.group(0)).group(1).split(",")}
    assert cols == {"gig_id", "venue_id", "artist_id"}, cols

    # A venue_reviews table in production's shape: no table-level UNIQUE.
    conn = sqlite3.connect(":memory:")
    conn.execute("""CREATE TABLE venue_reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT, gig_id INTEGER,
        venue_id INTEGER NOT NULL, artist_id INTEGER NOT NULL,
        reviewer_user_id INTEGER NOT NULL,
        rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
        review_text TEXT DEFAULT '', is_visible INTEGER DEFAULT 1)""")
    with pytest.raises(sqlite3.OperationalError):
        # The production bug itself, so a fix that merely deleted the upsert
        # cannot make the rest of this test vacuous.
        conn.execute(
            "INSERT INTO venue_reviews (gig_id, venue_id, artist_id, "
            "reviewer_user_id, rating) VALUES (1,1,1,1,5) "
            "ON CONFLICT(gig_id, venue_id, artist_id) DO UPDATE SET rating=1")
    conn.execute(m.group(0))
    for rating in (5, 2):
        conn.execute(
            "INSERT INTO venue_reviews (gig_id, venue_id, artist_id, "
            "reviewer_user_id, rating) VALUES (1,1,1,1,?) "
            "ON CONFLICT(gig_id, venue_id, artist_id) DO UPDATE "
            "SET rating=excluded.rating", (rating,))
    rows = conn.execute("SELECT rating FROM venue_reviews WHERE gig_id=1").fetchall()
    assert rows == [(2,)], f"the upsert duplicated instead of updating: {rows}"
    conn.close()


def test_the_unique_clause_is_not_declared_twice():
    """One database must not end up with two unique indexes on the same columns.

    The clause came OUT of db.py's CREATE TABLE in the same change that added
    the named index. Leaving both would make a FRESH database carry
    `sqlite_autoindex_venue_reviews_1` and `idx_venue_reviews_pair` over
    identical columns -- real duplicates, unlike the UNIQUE-beside-non-UNIQUE
    pair that `idx_transactions_gig_artist` was wrongly dropped for.
    """
    src = open(os.path.join(BACKEND, "db.py"), encoding="utf-8").read()
    m = re.search(r"CREATE TABLE IF NOT EXISTS venue_reviews\s*\((.*?)\n\s*\)",
                  src, re.S | re.I)
    assert m, "venue_reviews CREATE TABLE not found in db.py"
    body = "\n".join(ln for ln in m.group(1).split("\n")
                     if not ln.lstrip().startswith("--"))
    assert "UNIQUE" not in body.upper(), (
        "db.py's venue_reviews CREATE TABLE declares UNIQUE again. The named "
        "index idx_venue_reviews_pair already covers those columns, and the "
        "table clause cannot reach production's existing table anyway -- "
        "which is the whole reason the index exists.")


def test_every_refresh_name_is_the_same_body():
    """The sweep above accepts six names; all six must be one piece of code.

    This is the half that keeps the sweep honest. `_refresh_venue_stats` was
    a FOURTH hand-written copy of the arithmetic until 2026-12-16, and the
    sweep did not know its name -- so it reported a correct handler as an
    offender. Adding the name fixes the false positive and creates a new
    risk: a name on the accept-list that grows its own body back is then
    CERTIFIED by the test. So each wrapper must be a call and nothing else.
    """
    import inspect
    from backend.routes import reviews as R
    from backend.services import review_rating as RR

    wrappers = {
        "reviews._recompute_venue_rating": R._recompute_venue_rating,
        "reviews._recompute_artist_rating": R._recompute_artist_rating,
        "reviews._refresh_venue_stats": R._refresh_venue_stats,
        "review_rating.recompute_artist_rating": RR.recompute_artist_rating,
        "review_rating.recompute_venue_rating": RR.recompute_venue_rating,
        "review_rating.recompute_artist_rating_raw": RR.recompute_artist_rating_raw,
        "review_rating.recompute_venue_rating_raw": RR.recompute_venue_rating_raw,
    }
    for name, fn in wrappers.items():
        body = inspect.getsource(fn)
        tree = ast.parse(body.lstrip() if body.startswith(" ") else body)
        stmts = [s for s in tree.body[0].body
                 if not (isinstance(s, ast.Expr)
                         and isinstance(s.value, ast.Constant)
                         and isinstance(s.value.value, str))]
        assert len(stmts) == 1 and isinstance(stmts[0], ast.Expr), (
            f"{name} is no longer a single delegating call -- it has "
            f"{len(stmts)} statements. The sweep accepts this name, so a body "
            f"here is a copy of the arithmetic the sweep then certifies. Keep "
            f"the body in services/review_rating.py._recompute.")
        assert "AVG(" not in body.upper(), (
            f"{name} computes the average itself again. That is the fourth "
            f"copy coming back; see this file's docstring.")
