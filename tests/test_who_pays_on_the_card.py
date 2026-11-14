"""The artist's gig list prints a pay figure — it must say who pays it.

2026-11-13 put the full "who pays the artist" sentence in the gig modal,
sourced from `billing_mode.disclosure`. What it did not do was reach the
list the artist reads *first*.

The state before this: `/api/gigs/public` carried a `venue_pays_direct`
boolean whose own comment said it existed "so the booking UI can label the
gig rather than have the artist find out afterwards". Nothing rendered it,
and it could not have worked where it sat:

  * `/api/gigs/public` feeds the public city page and the venue profile,
    and neither shows a pay figure at all;
  * the artist's booking calendar loads `/gigs`, which had no such column;
  * and the flag was true for self-pay only, so a FREE TRIAL — where
    GigsFill is equally not paying the artist — reported as full service.

Now `billing_mode.mode_sql` on both endpoints, naming the arrangement, and
a pill on the card beside the pay.
"""
import pathlib
import re

import pytest
from sqlalchemy import text

from backend.services import billing_mode as bm

JS = pathlib.Path("app/static/js/artist.book-gigs.js")
GIGS = pathlib.Path("backend/routes/gigs.py")


# ── the column reaches the artist's own calendar ──────────────────────────

def test_the_artists_calendar_endpoint_selects_the_arrangement():
    """/gigs is the ONLY list that shows the artist a pay figure, and it is
    the one that had no flag."""
    src = GIGS.read_text()
    listing = src[src.index('@router.get("/gigs")'):]
    listing = listing[:listing.index("FROM gigs g")]
    assert "_billing_mode.mode_sql(" in listing, (
        "/gigs must carry the arrangement — it is where the pay is shown")


def test_the_public_feed_does_not_publish_the_arrangement():
    """It must NOT be on /api/gigs/public.

    That endpoint takes `get_optional_user`, so it answers anonymous
    callers. A gig's own pay is published there deliberately — it is an
    attribute of the offer. A venue's billing mode is not: it describes the
    venue's commercial relationship with GigsFill, and selecting it told
    anyone who could curl the URL which venues do not pay through the
    platform. No public surface ever displayed it.

    The disclosure belongs where an artist decides: `/gigs`, which requires
    a session, plus the full sentence in the modal.
    """
    src = GIGS.read_text()
    feed = src[src.index('@router.get("/api/gigs/public")'):]
    feed = feed[:feed.index("FROM gigs g")]
    assert "_billing_mode.mode_sql(" not in feed, (
        "the public feed must not publish a venue's billing arrangement")
    assert "as venue_pays_direct" not in feed.lower()


def test_the_column_is_aliased_the_way_the_card_reads_it():
    """A rename on one side only is silent: `undefined` is falsy, so the
    pill would simply never appear again."""
    assert "AS pays_mode" in bm.mode_sql()
    assert "g.pays_mode" in JS.read_text()


# ── the rule the pill follows ─────────────────────────────────────────────

def _pill_block():
    src = JS.read_text()
    start = src.index("const _paysPill")
    return src[start:src.index("})();", start)]


def test_full_service_shows_no_pill():
    """The normal case must stay silent, or the warning means nothing."""
    block = _pill_block()
    assert "'full_service'" in block and "return ''" in block


def test_a_past_gig_shows_no_pill():
    """`pays_mode` is the CURRENT arrangement. For a gig that has already
    ended, the one in force when it ended governs, and only `disclosure`
    reads that history — so the card must not assert anything about money
    it cannot know. This is the assertion that keeps the two consistent.
    """
    block = _pill_block()
    assert "_todayIso" in block, (
        "the pill must be suppressed on gigs that have already ended")
    assert re.search(r"g\.date\s*<\s*_todayIso", block), (
        "a gig dated before today must not be labelled from current state")


def test_free_trial_is_labelled_as_well_as_self_pay():
    """The bug in the old boolean: a free trial pays the artist directly
    too, and reported as full service."""
    block = _pill_block()
    assert "free_trial" not in block, (
        "the pill should label anything that is not full service rather "
        "than enumerate modes — a fourth mode would silently go unlabelled")


def test_today_is_built_from_local_parts_not_toisostring():
    """`toISOString()` is UTC: for anyone west of UTC it returns tomorrow's
    date through their whole evening, which would drop the pill from
    tonight's gigs — the ones that matter most."""
    src = JS.read_text()
    decl = src[src.index("const _todayIso"):]
    decl = decl[:decl.index("\n")]
    assert "toISOString" not in decl
    assert "getFullYear" in decl


# ── and it is wired into both card shapes ─────────────────────────────────

@pytest.mark.parametrize("shape", ["single", "multi"])
def test_both_card_shapes_render_the_pill(shape):
    """A multi-slot card shows pay per slot and a single-slot card shows one
    figure; the pill has to appear on both or half the gigs go unlabelled."""
    src = JS.read_text()
    assert src.count("${_paysPill}") >= 1
    assert "_isMultiSlot ? _paysPill" in src, "multi-slot header must carry it"


# ── the arrangement itself, end to end ────────────────────────────────────

def test_the_three_arrangements_round_trip(db):
    """One venue per arrangement, read back through the feed's own SQL."""
    sql = bm.mode_sql("g.venue_id").replace(" AS pays_mode", "")
    db.execute(text("INSERT INTO venue_payment_overrides (venue_id, payments_suspended, billing_mode) "
                    "VALUES (31, 1, 'self_pay')"))
    db.execute(text("INSERT INTO venue_payment_overrides (venue_id, payments_suspended) "
                    "VALUES (32, 1)"))
    db.commit()

    def mode(vid):
        return db.execute(text(f"SELECT {sql} FROM (SELECT :v AS venue_id) g"),
                          {"v": vid}).scalar()

    assert mode(31) == bm.SELF_PAY
    assert mode(32) == bm.FREE_TRIAL
    assert mode(33) == bm.FULL_SERVICE


def test_the_sql_and_python_agree_on_every_stored_spelling(db):
    """`is_free_trial` compares `.strip().lower()`. If the SQL does not,
    the modal and the card disagree about the same venue."""
    sql = bm.mode_sql("g.venue_id").replace(" AS pays_mode", "")
    for i, stored in enumerate(("self_pay", "Self_Pay", "  SELF_PAY  ")):
        vid = 40 + i
        db.execute(text("INSERT INTO venue_payment_overrides "
                        "(venue_id, payments_suspended, billing_mode) "
                        "VALUES (:v, 1, :m)"), {"v": vid, "m": stored})
        db.commit()
        from_sql = db.execute(
            text(f"SELECT {sql} FROM (SELECT :v AS venue_id) g"),
            {"v": vid}).scalar()
        assert from_sql == bm.SELF_PAY, f"SQL read {stored!r} as {from_sql}"
        assert not bm.is_free_trial(db, vid), (
            f"Python read {stored!r} as a free trial while SQL said self-pay")


# ── the composed query actually runs, and the row carries the field ───────

def _widen_schema_for_the_feed(db, call):
    """Run `call`, adding whatever columns the suite's schema is missing.

    `tests/conftest.py` mirrors production by hand and deliberately carries
    a subset -- the gigs table there has 19 of the 37 columns this endpoint
    selects, and the slots query wants more again. That is fine for
    service-level tests, but it means the real query cannot run, and that is
    the query most worth running: embedding a shared fragment into a
    120-column SELECT is the change that passes every unit test and then
    500s in production on one misplaced comma.

    So widen the throwaway in-memory schema until the endpoint runs, rather
    than grow conftest for every endpoint. Columns are added only when
    missing, so this keeps working as conftest catches up, and the loop is
    bounded so a genuine SQL error still surfaces as a failure.
    """
    import re as _re
    from sqlalchemy.exc import OperationalError

    src = pathlib.Path("backend/routes/gigs.py").read_text()
    alias_to_table = {a: t for t, a in _re.findall(
        r"(?:FROM|JOIN)\s+([a-z_][a-z0-9_]*)\s+([a-z][a-z0-9_]*)\b", src, _re.I)}
    tables = {r[0] for r in db.execute(text(
        "SELECT name FROM sqlite_master WHERE type='table'"))}

    for _ in range(80):
        try:
            return call()
        except Exception as err:
            msg = str(getattr(err, "orig", err)) + str(err)
            m = _re.search(r"no such column: ([a-z][a-z0-9_]*)\.([a-z_][a-z0-9_]*)", msg)
            if not m:
                raise
            alias, col = m.group(1), m.group(2)
            table = alias_to_table.get(alias)
            if not table or table not in tables:
                raise
            db.execute(text(f"ALTER TABLE {table} ADD COLUMN {col}"))
            db.commit()
    raise AssertionError("schema widening did not converge")


def _stub_request():
    from types import SimpleNamespace
    return SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={},
                           state=SimpleNamespace(), scope={"type": "http"},
                           url=SimpleNamespace(path="/gigs"), method="GET")


def _stub_user():
    from types import SimpleNamespace
    return SimpleNamespace(id=1, is_admin="false", email="a@example.com")


def test_the_gigs_endpoint_returns_pays_mode_for_each_arrangement(db):
    """Calls the route, not a reconstruction of it."""
    from backend.routes import gigs as gigs_route

    db.execute(text("INSERT INTO users (id, first_name, last_name, email, password_hash, is_admin) "
                    "VALUES (1, 'V', 'Owner', 'owner@example.com', 'x', 'false')"))
    for vid, nm in ((51, "Self Pay Room"), (52, "Trial Room"), (53, "Normal Room")):
        db.execute(text("INSERT INTO venues (id, user_id, venue_name, is_test) "
                        "VALUES (:v, 1, :n, 0)"), {"v": vid, "n": nm})
    db.execute(text("INSERT INTO venue_payment_overrides (venue_id, payments_suspended, billing_mode) "
                    "VALUES (51, 1, 'self_pay')"))
    db.execute(text("INSERT INTO venue_payment_overrides (venue_id, payments_suspended) "
                    "VALUES (52, 1)"))
    for gid, vid in ((501, 51), (502, 52), (503, 53)):
        db.execute(text(
            "INSERT INTO gigs (id, venue_id, date, start_time, end_time, status, pay) "
            "VALUES (:g, :v, '2099-06-01', '20:00', '23:00', 'open', 300)"),
            {"g": gid, "v": vid})
    db.commit()

    fn = getattr(gigs_route.list_gigs, "__wrapped__", gigs_route.list_gigs)
    rows = _widen_schema_for_the_feed(
        db, lambda: fn(_stub_request(), user=_stub_user(), db=db))

    by_id = {r["id"]: r for r in rows}
    for gid in (501, 502, 503):
        assert gid in by_id, f"gig {gid} missing from /gigs"
        assert "pays_mode" in by_id[gid], (
            "the artist's calendar row has no pays_mode — the pill can never show")
    assert by_id[501]["pays_mode"] == bm.SELF_PAY
    assert by_id[502]["pays_mode"] == bm.FREE_TRIAL, (
        "a free trial pays the artist directly too — this is the case the "
        "old venue_pays_direct boolean got wrong")
    assert by_id[503]["pays_mode"] == bm.FULL_SERVICE
