"""A venue that drops an act off a night can ask it again.

2026-12-24, traced from the owner's report that Fifty Proof's cancelled
gig at Venue Demo blasted Test Artist and not Fridays Past. Fridays Past
was correct -- it had cancelled on gig 636 itself the night before, and
an act that walks away from a night is deliberately not re-offered it.
What the dig turned up was the row BESIDE it:

    artist 1  Fridays Past  2026-12-23 23:17  cancelled_by = 'artist'
    artist 3  Fifty Proof   2026-12-24 20:51  cancelled_by = 'venue'

`gig_cancelled_artists` **records both directions on purpose** -- the
venue-cancels branch of `cancel_gig` writes it so the immediate re-blast
does not reach the act just taken off the night. Three senders read it,
and none asked the direction:

    routes/gigs.py        the preferred blast
    routes/gigs.py        the radius blast
    services/gig_reminders.py  _SHARED_EXCLUSIONS (the venue-fired reminder)

So a venue that cancelled an act off a night could never tell that act
about the night again, permanently, with no way to undo it. That is the
same reading error `services/venue_artist_log` was built to avoid when
`cancelled_by` was added on 12-22 -- there it printed a false mark on a
real act's reliability record, here it silently withholds work.

TWO arguments make the direction safe to drop, and both matter:

  * The immediate case is covered by a DIFFERENT mechanism. The blast
    binds `:excl_aid` from `gigs.last_cancelled_artist_id`, which IS the
    artist on the request that just cancelled them -- the journal line
    `[BLAST] auto-excluding last_cancelled_artist_id=3`. So nothing
    starts mailing somebody about a night they were cut from seconds
    ago; only a LATER blast reaches them.
  * The venue already has a deliberate tool for "not this act":
    `venue_artist_bans`, checked two clauses above in the same query.
    Using a cancellation row as a second, implicit, permanent ban is the
    third implicit "nobody should see this" mechanism this codebase has
    grown, after `venues.is_live = 0` and `gigs.is_draft = 1` -- and the
    one `roster_only_sql` was deleted for being.

Which way it falls matters and is asymmetric. A blast is a BROADCAST to
the whole preferred roster, not a personal invitation, so re-including
an act costs one email about a real open night. Excluding one costs the
venue its night and the act its work. But a row with no attribution
(`cancelled_by IS NULL`, four such rows in production, written before
the column existed) cannot be proven either way, so it stays EXCLUDED --
falling closed, because re-offering a night somebody walked away from is
the louder of the two mistakes and a guess here is an accusation.
`COALESCE` is what makes that work: `cancelled_by != 'venue'` is NULL
for a NULL row, which in SQL is not true, so the row would not match the
subquery and the artist would NOT be excluded -- the exact inversion of
the intent, and invisible without a test that stages a NULL.

`expired` stays excluded too: the hold lapsed and the act never signed,
which is its own kind of not-answering and not the venue's decision.
"""
import re
from pathlib import Path

import pytest
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
GIGS = (ROOT / "backend/routes/gigs.py").read_text()
REM = (ROOT / "backend/services/gig_reminders.py").read_text()


# ── pulling the real clause out of each sender ─────────────────────────

def _clauses(src):
    """Every `gig_cancelled_artists` subquery in a file, as SQL.

    Read out of the source rather than restated here: a test carrying its
    own copy of the predicate passes while the shipped one drifts, which
    is the whole failure mode this file exists for.

    Comments are stripped FIRST -- the clause's own comment says both
    `cancelled_by` and `'venue'` in prose, so an unstripped slice reads
    the explanation as the predicate. This repo's standing trap.
    """
    out = []
    for m in re.finditer(r"SELECT artist_id FROM gig_cancelled_artists", src):
        # PAREN-MATCHED to the paren that closes the subquery, not to the
        # first `)` in the text: the predicate now contains
        # `COALESCE(cancelled_by, '')`, so a naive index landed inside it
        # and handed SQLite "incomplete input". The slice starts INSIDE
        # the subquery's own paren, so stop where depth would go below
        # zero.
        depth, j = 0, m.start()
        while j < len(src):
            if src[j] == "(":
                depth += 1
            elif src[j] == ")":
                if depth == 0:
                    break
                depth -= 1
            j += 1
        seg = src[m.start():j]
        seg = re.sub(r"--[^\n]*", " ", seg)
        out.append(" ".join(seg.split()))
    return out


ALL_CLAUSES = _clauses(GIGS) + _clauses(REM)


def test_all_three_senders_were_found():
    """Pinned by COUNT, so a fourth sender cannot appear unnoticed.

    A new reader of this table that asks only "did they cancel" puts the
    bug straight back, and nothing else in the suite would see it.
    """
    assert len(_clauses(GIGS)) == 2, (
        f"{len(_clauses(GIGS))} gig_cancelled_artists clauses in "
        "routes/gigs.py, expected 2 (the preferred blast and the radius "
        "blast)")
    assert len(_clauses(REM)) == 1, (
        f"{len(_clauses(REM))} in services/gig_reminders.py, expected 1")


def test_the_three_senders_agree():
    """One predicate, three copies, no shared constant.

    The two blast queries are plain `text(\"\"\"...\"\"\"\\u0029` strings, not
    f-strings, so splicing a shared fragment would mean converting a
    60-line query in a money-and-mail path into an f-string -- where a
    brace inside a SQL `--` comment has 500'd an endpoint twice. Three
    copies that a test forces to agree is the cheaper trade, but only
    while the test exists.
    """
    normalized = {c for c in ALL_CLAUSES}
    assert len(normalized) == 1, (
        "the three senders no longer spell the exclusion the same way, so "
        "one of them is reading the direction differently:\n  "
        + "\n  ".join(sorted(normalized)))


def test_every_sender_asks_the_direction():
    for c in ALL_CLAUSES:
        assert "cancelled_by" in c, (
            f"a sender still excludes every cancellation regardless of who "
            f"cancelled: {c}")
        assert "COALESCE" in c.upper(), (
            f"without COALESCE a NULL attribution stops excluding anybody, "
            f"which is the inversion of the intent: {c}")


# ── behavioral: run the shipped clause ──────────────────────────────────

@pytest.fixture
def staged(db):
    """Four acts, one per attribution, on one gig."""
    db.execute(text("CREATE TABLE IF NOT EXISTS _a (id INTEGER PRIMARY KEY)"))
    db.execute(text("DELETE FROM _a"))
    for i in (1, 2, 3, 4, 5):
        db.execute(text("INSERT INTO _a (id) VALUES (:i)"), {"i": i})
    rows = [
        (1, "artist"),   # walked away -> stays out
        (2, "venue"),    # the venue dropped them -> may be asked again
        (3, "expired"),  # never signed -> stays out
        (4, None),       # pre-column row -> cannot tell, stays out
        # 5 has no row at all
    ]
    for aid, by in rows:
        db.execute(text(
            "INSERT INTO gig_cancelled_artists (gig_id, artist_id, "
            "cancelled_by) VALUES (77, :a, :b)"), {"a": aid, "b": by})
    db.commit()
    return db


def _survivors(db, clause):
    sql = "SELECT a.id FROM _a a WHERE a.id NOT IN (" + clause + ")"
    return [r[0] for r in db.execute(text(sql), {"gid": 77}).fetchall()]


def test_the_venue_cancelled_act_can_be_asked_again(staged):
    """The whole point. Act 2 is reachable; 1, 3 and 4 are not."""
    for c in ALL_CLAUSES:
        got = _survivors(staged, c)
        assert 2 in got, (
            f"the act the VENUE dropped is still excluded, so the venue "
            f"cannot tell them about its own open night: survivors={got}")


def test_an_act_that_walked_away_stays_out(staged):
    """POSITIVE CONTROL. Without it, a clause excluding nobody at all --
    the predicate deleted outright -- satisfies the test above."""
    for c in ALL_CLAUSES:
        got = _survivors(staged, c)
        assert 1 not in got, (
            f"an act that cancelled on this gig is being re-offered it: "
            f"survivors={got}")
        assert 3 not in got, (
            f"a lapsed hold is being re-offered: survivors={got}")


def test_an_unattributed_row_falls_closed(staged):
    """The `COALESCE` half, and the one a test cannot see without a NULL.

    `cancelled_by != 'venue'` is NULL for a NULL row, which SQL does not
    treat as true -- so the row drops out of the subquery and the artist
    is NOT excluded. Four such rows exist in production, written before
    the column did.
    """
    for c in ALL_CLAUSES:
        got = _survivors(staged, c)
        assert 4 not in got, (
            f"a cancellation with no recorded direction is being treated "
            f"as the venue's, which is a guess, and here a guess re-offers "
            f"a night somebody may have walked away from: survivors={got}")


def test_an_act_with_no_row_is_untouched(staged):
    for c in ALL_CLAUSES:
        assert 5 in _survivors(staged, c), (
            "an act that never cancelled anything is being excluded")


# ── the immediate re-blast is still covered ────────────────────────────

def test_the_just_cancelled_act_is_still_excluded_by_the_other_bind():
    """`:excl_aid` is what covers the cancelling request itself.

    This is the load-bearing half of the argument for dropping the
    direction: without it, the change would start mailing an act about a
    night they were cut from seconds earlier. Both blasts must keep the
    bind, and the cancel path must keep setting
    `gigs.last_cancelled_artist_id`.
    """
    assert GIGS.count("AND (:excl_aid IS NULL OR a.id != :excl_aid)") == 2, (
        "a blast lost its excl_aid bind, so the act the venue just "
        "cancelled would be in the very next send")
    assert "last_cancelled_artist_id = :aid" in GIGS, (
        "nothing sets last_cancelled_artist_id any more, so excl_aid is "
        "always NULL and the immediate exclusion is gone")


def test_a_ban_is_still_the_way_to_say_never():
    """The deliberate tool, which is why the implicit one can go."""
    # Not pinned to an exact count: this clause legitimately appears in
    # more queries than the two blasts (4 today), and a number here would
    # redden on an unrelated addition.
    assert GIGS.count(
        "SELECT artist_id FROM venue_artist_bans WHERE venue_id = :vid") >= 2
    assert "venue_artist_bans" in REM


# ── the dead constant next door ────────────────────────────────────────

def test_the_decline_fragment_describes_itself_honestly():
    """`gig_reminders.DECLINE_EXCLUSION_SQL` is imported by NOTHING.

    Its own comment calls it *"the SQL fragment every recipient query
    needs"* and `tests/test_gig_reminders.py` said it *"is pasted into the
    recipient queries in routes/gigs.py"* -- it is not; all three senders
    carry their own copy. A tested constant that nothing uses is the
    `gfToday` shape: correct, green, and protecting nothing.

    Not deleted, because the three inline copies are what it documents
    and a reader comparing them wants it. The CLAIM is what was wrong, so
    the claim is what changed -- and this pins that the thing it mirrors
    really is still in those queries.
    """
    import backend.services.gig_reminders as GR
    frag = " ".join(re.sub(r"--[^\n]*", " ", GR.DECLINE_EXCLUSION_SQL).split())
    assert "gig_artist_declines" in frag
    # The shape it mirrors is present at all three senders.
    assert GIGS.count(
        "SELECT artist_id FROM gig_artist_declines WHERE gig_id = :gid") == 2
    assert "gig_artist_declines" in REM
