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
    ("backend/services/open_gig_digest.py",
     "hand-booking availability call (2026-11-22)"),
]


def _joins(src):
    """Each `JOIN venues v ...` with the clause that follows it.

    A one-line regex was used here and broke on 2026-10-15, when the digest's
    guard grew a condition and wrapped onto a second line: the join looked
    unguarded because the guard was on the next line down. Take a window
    after each join instead, up to the WHERE, so the shape of the whitespace
    stops mattering.
    """
    out = []
    for m in re.finditer(r"JOIN venues v ON v\.id = g\.venue_id", src):
        tail = src[m.start():m.start() + 400]
        cut = tail.find("WHERE")
        out.append(tail[:cut] if cut > 0 else tail)
    return out


def test_every_soliciting_join_filters_is_test():
    """EVERY artist-soliciting venue join in these two files carries the
    guard.

    The count comes from `SOLICITING`, which NAMES each one -- the registry
    shape this repo uses for rules like this (`GATED` in
    `tests/test_a_suspension_that_actually_suspends.py`). Adding a
    soliciting query means adding a line there, which is the point: the
    author has to say what they added and why it solicits.

    Not "every venue join in these files is guarded", which was tried on
    2026-11-22 and is a different and wrong rule: both files also join
    venues for gigs already BOOKED, to remind the people on them, and a
    demo booking's reminder reaching the admin's own band is how the
    mockups get exercised. Only the queries that go looking for an artist
    to fill a gig carry this guard.
    """
    sched = (ROOT / "backend/scheduler.py").read_text()
    digest = (ROOT / "backend/services/open_gig_digest.py").read_text()
    guarded = [j for j in _joins(sched) + _joins(digest) if "is_test" in j]
    assert len(guarded) == len(SOLICITING), (
        f"expected {len(SOLICITING)} guarded venue joins (one per entry in "
        f"SOLICITING), found {len(guarded)}. Either a soliciting query lost "
        f"its is_test guard, or a new one was added without a line in "
        f"SOLICITING saying what it is:\n"
        + "\n---\n".join(_joins(sched) + _joins(digest)))


def test_the_digest_guard_defaults_to_excluding_test_venues():
    """The digest's guard is conditional as of 2026-10-15 -- the platform
    owner's own bands DO see demo venues, so the mockups can be driven end to
    end. The condition must default to OFF, and must be decided per RECIPIENT
    from `is_admin`, never from anything the caller can simply omit."""
    src = (ROOT / "backend/services/open_gig_digest.py").read_text()
    assert "show_test: bool = False" in src, (
        "the digest's show_test flag no longer defaults to False -- every "
        "artist would be shown demo venues")
    i = src.index("def build_digest_for_user")
    body = src[i:]
    assert "is_admin" in body and "_show_test" in body, (
        "build_digest_for_user no longer decides show_test from the "
        "recipient's admin flag")
    # CLAUDE.md: is_admin is TEXT; `not user.is_admin` passes for 'false'.
    assert '("true", "1")' in body or "('true', '1')" in body, (
        "the admin check is not the canonical one -- the literal string "
        "'false' is truthy in Python")


def test_transactional_joins_are_not_filtered():
    """Booking confirmations and review requests must still reach both sides.

    If a gig at any venue does get booked, the people on it need to hear —
    so the guard belongs only on the soliciting queries. Asserted so that
    someone 'fixing' the inconsistency has to read this first.
    """
    sched = (ROOT / "backend/scheduler.py").read_text()
    digest = (ROOT / "backend/services/open_gig_digest.py").read_text()
    unguarded = [j for j in _joins(sched) + _joins(digest) if "is_test" not in j]
    # Four since 2026-11-30. The new one is in
    # `_run_started_gig_waitlist_cleanup`, which joins `venues` only to
    # read `timezone`/`state` -- it asks each gig's own venue whether the
    # night has started, instead of SQLite's UTC clock, which was
    # deleting the live waitlist for gigs dated TONIGHT. It must stay
    # unguarded for the same reason the other three are: housekeeping and
    # confirmations are not SOLICITING, and a demo venue's started gig
    # still needs its waitlist swept. The tripwire works -- this count
    # caught the change and sent a reader here, which is its whole job.
    assert len(unguarded) == 4, (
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
