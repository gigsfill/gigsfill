"""A venue flagged `is_test` must never solicit a real artist.

`is_test` hid these venues from public gig search and nothing in the email
layer honoured it, so demo gigs were blasted anyway — which only looked
harmless while the single artist in range was the admin's own band. These
tests exist because the next person to build a venue mockup named after a
real business would otherwise email that venue's own artists about gigs
that do not exist.

The guard lives on the JOIN in three queries. Rather than re-implement them,
each test asserts the real source text still carries the filter, and then
proves the SQL behaves, so a rewrite that drops the clause fails here.
"""
import re
from pathlib import Path

import pytest
from sqlalchemy import text

ROOT = Path(__file__).resolve().parent.parent

SOLICITING = [
    ("backend/scheduler.py", "process_open_gig_notifications / open-gig blast"),
    ("backend/scheduler.py", "radius blast"),
    ("backend/services/open_gig_digest.py", "open-gig digest"),
]


def _joins(src):
    return re.findall(r"JOIN venues v ON v\.id = g\.venue_id[^\n]*", src)


def test_every_soliciting_join_filters_is_test():
    """The three artist-soliciting queries carry the guard."""
    sched = (ROOT / "backend/scheduler.py").read_text()
    digest = (ROOT / "backend/services/open_gig_digest.py").read_text()
    guarded = [j for j in _joins(sched) + _joins(digest) if "is_test" in j]
    assert len(guarded) == 3, (
        f"expected 3 guarded venue joins, found {len(guarded)}. A soliciting "
        f"query lost its `AND COALESCE(v.is_test, 0) = 0` guard:\n"
        + "\n".join(_joins(sched) + _joins(digest)))


def test_transactional_joins_are_not_filtered():
    """Booking confirmations and review requests must still reach both sides.

    If a gig at any venue does get booked, the people on it need to hear —
    so the guard belongs only on the soliciting queries. Asserted so that
    someone 'fixing' the inconsistency has to read this first.
    """
    sched = (ROOT / "backend/scheduler.py").read_text()
    digest = (ROOT / "backend/services/open_gig_digest.py").read_text()
    unguarded = [j for j in _joins(sched) + _joins(digest) if "is_test" not in j]
    assert len(unguarded) == 3, (
        "transactional queries changed; confirm deliberately before updating "
        f"this count:\n" + "\n".join(unguarded))


def test_blast_sql_excludes_a_test_venue(db):
    """End to end on the SQL itself: a test venue's open gig is not selected."""
    # The in-memory schema is built from a subset; `is_test` arrives via
    # db.py's additive `_add_columns`, which this fixture does not run.
    cols = [r[1] for r in db.execute(text("PRAGMA table_info(venues)")).fetchall()]
    if "is_test" not in cols:
        db.execute(text("ALTER TABLE venues ADD COLUMN is_test INTEGER DEFAULT 0"))

    db.execute(text("INSERT INTO users (id, email, password_hash) "
                    "VALUES (9001, 'demo@example.invalid', 'x')"))
    for vid, is_test in ((9001, 1), (9002, 0)):
        db.execute(text("INSERT INTO venues (id, user_id, venue_name, city, state, is_test) "
                        "VALUES (:v, 9001, :n, 'Thousand Oaks', 'CA', :t)"),
                   {"v": vid, "n": f"V{vid}", "t": is_test})
        db.execute(text(
            "INSERT INTO gigs (id, venue_id, date, status, pay) "
            "VALUES (:g, :v, date('now','+7 day'), 'open', 200)"),
            {"g": vid, "v": vid})

    sql = text("""
        SELECT g.id FROM gigs g
        JOIN venues v ON v.id = g.venue_id AND COALESCE(v.is_test, 0) = 0
        WHERE g.status = 'open' AND g.date >= date('now') AND g.venue_id IN (9001, 9002)
    """)
    picked = [r[0] for r in db.execute(sql).fetchall()]
    assert 9001 not in picked, "a test venue's open gig was selected for blasting"
    assert 9002 in picked, "a real venue's open gig was wrongly excluded"


def test_artist_directory_excludes_test_artists(db):
    """Placeholder bands exist as real rows but must not be browsable.

    A demo venue's calendar can only show a booked gig by joining `artists`
    for the name (routes/gigs.py:1491), so the fake acts have to be real
    rows. `artists.is_test` keeps them out of the directory real venues
    search. Without this filter a venue looking for a band would find
    "Taylor Swift (Fake Artist)".
    """
    cols = [r[1] for r in db.execute(text("PRAGMA table_info(artists)")).fetchall()]
    if "is_test" not in cols:
        db.execute(text("ALTER TABLE artists ADD COLUMN is_test INTEGER DEFAULT 0"))

    # The in-memory schema declares artists.user_id NOT NULL; the live SQLite
    # database has it nullable, which is why the real placeholder bands carry
    # no owner at all. Supply one here rather than depend on either shape.
    db.execute(text("INSERT INTO users (id, email, password_hash) "
                    "VALUES (9100, 'fake@example.invalid', 'x')"))
    db.execute(text("INSERT INTO artists (id, user_id, name, city, state, is_test) "
                    "VALUES (9101, 9100, 'Placeholder Band (Fake Artist)', 'X', 'CA', 1)"))
    db.execute(text("INSERT INTO artists (id, user_id, name, city, state, is_test) "
                    "VALUES (9102, 9100, 'A Real Band', 'X', 'CA', 0)"))

    # The query /api/artists/search runs.
    names = [r[0] for r in db.execute(text(
        "SELECT name FROM artists WHERE deleted_at IS NULL "
        "AND COALESCE(is_test, 0) = 0 AND id IN (9101, 9102)")).fetchall()]
    assert "Placeholder Band (Fake Artist)" not in names, \
        "a test artist is visible in the artist directory"
    assert "A Real Band" in names, "a real artist was wrongly excluded"


def test_artist_search_endpoint_filters_is_test():
    """The filter is in the endpoint's source, not only in this test's SQL."""
    src = (ROOT / "backend/routes/artists.py").read_text()
    i = src.find('@router.get("/api/artists/search")')
    assert i > 0, "artist search endpoint not found"
    body = src[i:i + 2000]
    assert "is_test" in body, (
        "/api/artists/search lost its is_test filter — placeholder bands from "
        "demo venues would appear in the directory real venues browse")
