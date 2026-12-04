"""A blast about a laddered gig quotes the RANGE, not the flat figure.

2026-12-04, the owner, of a cancellation blast for gig 765: *"gig just
opened up email sent to artist, the pay says $200, when it is a range
depending on lineup, $200-400. make sure these email templates are using
proper pay."*

He is quoting the real gig: `pay = 200`, ladder Solo $200 / Duo $200 /
Trio $300 / Full Band $400, `band_formats = 'Solo,Duo,Trio,Full Band'`.
`$200` is the Solo rung presented as the whole night.

WHAT WAS WRONG, AND WHY EVERY LAYER LOOKED RIGHT
    `_build_slots_html` calls `gig_pay.quote_for_artist` for exactly this
    reason, and that function's docstring names the failure it exists to
    stop -- *"a full-band-only act got an email saying $200 for a gig that
    pays a full band $400"*. It was being handed a gig row selected
    WITHOUT the four rung columns, so `has_ladder` answered False and the
    quote came back `(None, None)` -- which the contract tells callers to
    read as *"this gig has no ladder, keep doing what you did"*. So the
    caller fell back to the flat `g.pay` and did so correctly.

    The missed-SELECT trap as CLAUDE.md states it: a resolver reading a
    column its query never asked for answers None, and None is a
    legitimate value here, so nothing fails. The SLOT query in the same
    function had the columns from the start, which is why this survived a
    year -- a gig whose ladder sits on a slot quoted the range properly,
    and every real gig in this database carries it on the GIG.

WHY THE QUERY IS READ OUT OF THE SOURCE
    A fixture that builds its own SELECT tests the fixture. These checks
    lift the sender's REAL query text out of `routes/gigs.py` and run it,
    so the thing under test is the column list that shipped. The two
    cheaper shapes both pass against the bug: asserting on
    `quote_for_artist` alone tests the formatter, which was never broken
    (CLAUDE.md: *"a test of this belongs on the FEED and not on the
    formatter"*), and asserting that the function's source mentions
    `pay_solo` anywhere passes on the slot query twenty lines down --
    function granularity is too coarse here, the same correction
    `test_modal_backdrop.py` and `test_the_act_is_a_team_everywhere.py`
    each had to make.

BOTH SENDERS, because one template has two roads to it.
`fire_cancelled_gig_blast` and `batch_blast` both send
`cancelled_gig_preferred_blast`; fixing one would leave the same email
quoting the flat figure down the other.
"""
import io
import pathlib
import re
import sqlite3

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = io.open(ROOT / "backend/routes/gigs.py", encoding="utf-8").read()

LADDER = ("pay_solo", "pay_duo", "pay_trio", "pay_full_band")

# The two gig SELECTs that feed `cancelled_gig_preferred_blast`, anchored on
# their first line rather than on a line number.
SENDERS = {
    "fire_cancelled_gig_blast":
        "SELECT g.id, g.date, g.start_time, g.end_time, g.pay, g.notes, "
        "g.artist_type",
    "batch_blast":
        "SELECT g.id, g.date, g.start_time, g.end_time, g.pay, g.title,\n",
}


def _query_from_source(anchor):
    """The sender's own SQL, from the opening SELECT to the closing quotes."""
    at = SRC.index(anchor)
    end = SRC.index('"""', at)
    return SRC[at:end]


def _strip_sql_comments(q):
    return "\n".join(ln.split("--")[0] for ln in q.splitlines())


# ── 1. the column list that shipped ──────────────────────────────────────

@pytest.mark.parametrize("sender,anchor", sorted(SENDERS.items()))
def test_the_senders_gig_query_asks_for_the_ladder(sender, anchor):
    """Named per sender so a failure says WHICH road still quotes flat."""
    sql = _strip_sql_comments(_query_from_source(anchor))
    missing = [c for c in LADDER if c not in sql]
    assert not missing, (
        f"{sender}'s gig SELECT omits {missing} -- gig_pay.has_ladder will "
        f"answer False for a laddered gig, quote_for_artist will return "
        f"(None, None), and the blast will email the flat pay as the whole "
        f"night's figure. This is the 2026-12-04 report."
    )


def test_the_comment_explaining_this_carries_no_braces():
    """CLAUDE.md, twice: a brace inside a SQL `--` comment 500s an f-string
    query, and the second time it was in the comment explaining the first.
    These two queries are plain non-f-string `text(...)` today, so a brace would be
    harmless -- and that is exactly the state the previous two bugs were
    written in. Cheap, and it fails before an f-string conversion can.
    """
    for anchor in SENDERS.values():
        q = _query_from_source(anchor)
        comments = [ln.split("--", 1)[1] for ln in q.splitlines() if "--" in ln]
        assert comments, "the explanation was dropped; keep the reason"
        for c in comments:
            assert "{" not in c and "}" not in c, (
                f"brace in a SQL comment: {c.strip()!r}"
            )


# ── 2. the real query, run, and the real resolver's answer ───────────────

LADDERED = dict(
    id=5001, date="2099-12-05", start_time="20:00", end_time="22:00",
    pay=200, pay_solo=20000, pay_duo=20000, pay_trio=30000,
    pay_full_band=40000, band_formats="Solo,Duo,Trio,Full Band",
    artist_type="Live Band", status="open",
)
FLAT = dict(
    id=5002, date="2099-12-06", start_time="20:00", end_time="22:00",
    pay=250, pay_solo=None, pay_duo=None, pay_trio=None,
    pay_full_band=None, band_formats="Solo,Duo,Trio,Full Band",
    artist_type="Live Band", status="open",
)


@pytest.fixture
def two_gigs():
    """The two gig shapes, in a table with every column the senders name.

    Built from the senders' own SQL rather than from a hand-written schema:
    a fixture whose table is narrower than the query fails as a missing
    column, and one that is wider is a payload the endpoint never sees --
    the mistake that let a broken `_nightTakenByOthers` ship on 12-02.
    """
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("""
        CREATE TABLE gigs (
            id INTEGER PRIMARY KEY, date TEXT, start_time TEXT, end_time TEXT,
            pay REAL, notes TEXT, artist_type TEXT, title TEXT,
            band_formats TEXT, styles TEXT, repertoire TEXT, status TEXT,
            venue_id INTEGER,
            pay_solo INTEGER, pay_duo INTEGER, pay_trio INTEGER,
            pay_full_band INTEGER)
    """)
    c.execute("""CREATE TABLE venues (id INTEGER PRIMARY KEY, venue_name TEXT,
                                      city TEXT, state TEXT)""")
    c.execute("INSERT INTO venues (id, venue_name, city, state) "
              "VALUES (77, 'Wolfe Canyon Taphouse', 'Shawnee', 'KS')")
    for g in (LADDERED, FLAT):
        cols = ", ".join(g)
        c.execute(f"INSERT INTO gigs ({cols}, venue_id) "
                  f"VALUES ({', '.join('?' * len(g))}, 77)",
                  list(g.values()))
    c.commit()
    return c


def _row_as_sender_sees_it(conn, anchor, gig_id):
    sql = _query_from_source(anchor)
    sql = sql.replace(":gid", str(gig_id)).replace(":vid", "77")
    return dict(conn.execute(sql).fetchone())


ACTS = {
    "all four lineups":  {"id": 1, "artist_type": "Live Band",
                          "band_formats": "Solo,Duo,Trio,Full Band"},
    "full band only":    {"id": 2, "artist_type": "Live Band",
                          "band_formats": "Full Band"},
    "solo only":         {"id": 3, "artist_type": "Live Band",
                          "band_formats": "Solo"},
}


@pytest.mark.parametrize("sender,anchor", sorted(SENDERS.items()))
def test_a_laddered_gig_quotes_the_range_through_the_real_query(
        two_gigs, sender, anchor):
    """The owner's own gig, his own numbers, the sender's own column list."""
    from backend.services import gig_pay as gp
    row = _row_as_sender_sees_it(two_gigs, anchor, 5001)

    assert gp.has_ladder(row), (
        f"{sender} reads this gig as having no ladder at all, so every "
        f"recipient is quoted the flat $200"
    )
    quote, lineups = gp.quote_for_artist(row, ACTS["all four lineups"])
    assert quote == "$200.00 – $400.00", (
        f"{sender} quotes {quote!r} to an act that can bring any lineup; "
        f"the owner's report is that this said '$200'"
    )
    assert lineups == ["Solo", "Duo", "Trio", "Full Band"]


@pytest.mark.parametrize("sender,anchor", sorted(SENDERS.items()))
def test_each_act_is_quoted_its_own_rung(two_gigs, sender, anchor):
    """A range is not the answer for everybody, and quoting one to an act
    with a single lineup would be the same fault inverted -- the full band
    told it might get $200, the solo act told it might get $400."""
    from backend.services import gig_pay as gp
    row = _row_as_sender_sees_it(two_gigs, anchor, 5001)
    assert gp.quote_for_artist(row, ACTS["full band only"])[0] == "$400.00"
    assert gp.quote_for_artist(row, ACTS["solo only"])[0] == "$200.00"


@pytest.mark.parametrize("sender,anchor", sorted(SENDERS.items()))
def test_a_flat_gig_still_quotes_its_flat_figure(two_gigs, sender, anchor):
    """The control, and it is load-bearing: without it every assertion
    above passes against a resolver that has started printing a range for
    everything. `(None, None)` is the contract for a gig with no ladder and
    the caller's own fallback is what must still run."""
    from backend.services import gig_pay as gp
    row = _row_as_sender_sees_it(two_gigs, anchor, 5002)
    assert gp.has_ladder(row) is False
    assert gp.quote_for_artist(row, ACTS["all four lineups"]) == (None, None)


# ── 3. the blind spot that let it through ────────────────────────────────

def test_a_thin_gig_row_names_its_own_query(caplog):
    """`_audit_slot_row` has named a thin SLOT row since the rungs were
    added; there was no gig twin, and its absence is what let two senders
    price off the flat figure in silence. A warning rather than a raise,
    because pricing must never 500 over a column list.
    """
    import logging
    from backend.services import gig_pay as gp
    gp._warned_gig_sites.clear()
    thin = {"id": 9, "pay": 200, "artist_type": "Live Band",
            "band_formats": "Solo,Duo,Trio,Full Band"}
    with caplog.at_level(logging.WARNING):
        assert gp.ladder_for(thin) == {}
    # `getMessage()`, not `r.message`: the logger is called with %s args,
    # so the raw template has no column names in it at all and a search of
    # it would pass against a warning that named nothing.
    assert any("pay_solo" in r.getMessage() for r in caplog.records), (
        "a gig row selected without the rungs went unremarked -- which is "
        "how the 12-04 bug reached email"
    )


def test_a_gig_that_simply_has_no_ladder_is_not_warned_about(caplog):
    """Columns PRESENT and NULL is most gigs on the platform. Warning about
    those is noise that teaches you to ignore the log, and would fire on
    every flat gig every time one is priced."""
    import logging
    from backend.services import gig_pay as gp
    gp._warned_gig_sites.clear()
    flat = dict(FLAT)
    with caplog.at_level(logging.WARNING):
        assert gp.ladder_for(flat) == {}
    assert not [r for r in caplog.records if "gig row selected" in r.getMessage()], (
        "a flat gig is being reported as a thin query"
    )


def test_a_lineup_question_is_not_a_thin_gig_row(caplog):
    """Several internal callers pass a bare `{"band_formats": ...}` to ask
    which lineups an act can bring. That is not a gig row and must not be
    warned about, or the signal drowns."""
    import logging
    from backend.services import gig_pay as gp
    gp._warned_gig_sites.clear()
    with caplog.at_level(logging.WARNING):
        gp.ladder_for({"band_formats": "Solo"})
    assert not [r for r in caplog.records if "gig row selected" in r.getMessage()]


def test_the_slot_ladder_still_wins_and_is_not_audited(caplog):
    """A slot that prices itself answers the question, so the gig row is
    never consulted and a thin one is not a bug there. `ladder_for`'s own
    rule: *"the ladder that prices this slot: its own where it has one."*
    """
    import logging
    from backend.services import gig_pay as gp
    gp._warned_gig_sites.clear()
    thin_gig = {"id": 9, "pay": 200, "artist_type": "Live Band",
                "band_formats": "Solo,Duo,Trio,Full Band"}
    slot = {"artist_type": "Live Band", "band_formats": "Full Band",
            "pay": 400, "pay_solo": None, "pay_duo": None,
            "pay_trio": None, "pay_full_band": 50000}
    with caplog.at_level(logging.WARNING):
        assert gp.ladder_for(thin_gig, slot) == {"Full Band": 50000}
    assert not [r for r in caplog.records if "gig row selected" in r.getMessage()], (
        "the gig row was audited although the slot answered"
    )
