"""The whole site answers "what day is it?" from the user, not the droplet.

2026-11-30, the owner: *"yes fix clock issue...check entire site for utc
issues, make sure the site is correctly functioning in the users'
timezone!"*

`gigs.date`, `start_time` and `end_time` are **venue-local naive** text.
This droplet runs UTC, 5-8 hours AHEAD of every US venue, and
SQLite's `localtime` modifier reads the PROCESS timezone -- which is also
UTC here, so `DATE('now', 'localtime')` and `DATE('now')` are the same
wrong answer. From about 4pm Pacific the UTC date has already rolled over.

The 11-28 sweep fixed ten read paths and left `services/venue_clock.py`
as the one answer. This pass is the rest of the tree, and what it found
was worse than stale reads:

  * **A destructive one.** `scheduler._run_started_gig_waitlist_cleanup`
    DELETEd waitlist and `waitlist_offered` rows for gigs that "have
    started", on `date < date('now', 'localtime')` OR
    `start_time <= time('now', 'localtime')`. Both columns wrong: from
    4pm Pacific a gig dated TONIGHT satisfied the first, so its live
    waitlist -- offers included -- was deleted before it happened; and
    the second compared a venue-local clock time against a UTC one, a
    flat 5-8 hour error, so a 19:00 set read as under way at about 11am
    local. This ran every scheduler pass.
  * **The artist warning on venue suspension, a second time.** CLAUDE.md
    records that bug for 2026-11-19 in `payout_scheduler`; the copy in
    `stripe_connect.remove_venue_payment_method` / the no-card
    auto-suspend had the same filter, so the act playing soonest was
    again the one never told.
  * **A venue could delete its card without being suspended**, because
    the count of future booked gigs dropped tonight's.
  * **An account deletion left orphans.** `entity_delete` repeated
    `DATE('now','localtime')` in eight statements; the gig dated tonight
    was neither cancelled nor deleted, so the venue row went away and the
    gig stayed behind pointing at nothing -- with the act not notified,
    because the notice ran on the same clock. One bound date now drives
    the snapshot and every child DELETE off it.
  * The self-pay switch disclosure and `billing_mode._booked_at`
    under-counted bookings already committed.

**Every test here injects the clock**, and the gig dates are built from
the REAL UTC date so SQLite's own `date('now')` -- which no Python patch
can reach -- gives the wrong answer at any hour. CLAUDE.md records why:
three tests once failed only between 5pm and 1am Pacific, and a
vacuously-passing one is the same mistake inverted.
"""
import ast
import io
import os
import re
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: The real UTC date, which is what the UNFIXED code compares against.
UTC_TODAY = datetime.now(timezone.utc).date()

#: An instant at which UTC and US/Pacific disagree about the date: 02:00
#: UTC is 18:00 the previous day in Los Angeles. Injected, so the
#: disagreement is a fact of the test rather than of the hour it runs.
PACIFIC_IS_YESTERDAY = datetime(
    UTC_TODAY.year, UTC_TODAY.month, UTC_TODAY.day, 2, 0,
    tzinfo=timezone.utc)

#: Tonight, at a Pacific venue, while UTC already says tomorrow. The
#: unfixed `date >= DATE('now')` is FALSE for this at every hour of the
#: real day, and the fixed `date >= :venue_today` is TRUE.
TONIGHT_PACIFIC = (UTC_TODAY - timedelta(days=1)).isoformat()


@pytest.fixture
def pacific(db):
    """A Los Angeles venue with a booked act on TONIGHT, local."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (61, 'V', 'Owner', 'v61@example.test', 'h'),
               (62, 'A', 'Owner', 'a62@example.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, timezone)
        VALUES (61, 61, 'The Late Room', 'Los Angeles', 'CA',
                'America/Los_Angeles')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state)
        VALUES (61, 62, 'Last Call', 'Los Angeles', 'CA')"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot)
        VALUES (61, 61, :d, '20:00', '23:00', 300, 'booked', 1)"""),
        {"d": TONIGHT_PACIFIC})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_id)
        VALUES (611, 61, 1, '20:00', '23:00', 300, 'booked', 61)"""))
    # `delete_venue` / `delete_artist` sweep ~35 tables, and this
    # conftest's schema is a subset of production's. Create whatever is
    # missing with a minimal shape, so the cascade runs for real instead
    # of being driven by a re-implementation in the test -- the mistake
    # the first draft of these two tests made, and the one
    # `a_green_suite_can_mean_untested_not_passing` records.
    import re as _re
    _ed_src = io.open(os.path.join(ROOT, "backend/services/entity_delete.py"),
                      encoding="utf-8").read()
    _touched = (set(_re.findall(r"DELETE FROM\s+(\w+)", _ed_src))
                | set(_re.findall(r"UPDATE\s+(\w+)\s+SET", _ed_src)))
    _have = {r[0] for r in db.execute(text(
        "SELECT name FROM sqlite_master WHERE type='table'")).fetchall()}
    for _t in sorted(_touched - _have):
        db.execute(text(
            f"CREATE TABLE {_t} (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            f"venue_id INTEGER, artist_id INTEGER, gig_id INTEGER, "
            f"user_id INTEGER, entity_type TEXT, entity_id INTEGER)"))
    db.commit()
    return {"venue": 61, "artist": 61, "gig": 61, "date": TONIGHT_PACIFIC,
            "created_tables": sorted(_touched - _have)}


def _pin_clock(monkeypatch, module):
    """Make `module`'s VenueClock answer at `PACIFIC_IS_YESTERDAY`.

    The production call sites construct their own clock with no `now`, so
    the instant is injected by substituting the class they construct.
    """
    from backend.services.venue_clock import VenueClock as _Real

    class _Pinned(_Real):
        def __init__(self, db=None, conn=None, now=None):
            super().__init__(db=db, conn=conn, now=PACIFIC_IS_YESTERDAY)

    monkeypatch.setattr(module, "_VenueClock", _Pinned, raising=False)
    return _Pinned



class _NoClose:
    """The session's own DBAPI connection, minus `close()`.

    `_run_started_gig_waitlist_cleanup` opens a connection, commits and
    CLOSES it. Handing it the test session's connection directly works
    until that close, which then kills the session the assertions need.
    Wrapping is better than refactoring the function for the test: what
    is under test is the real query, commit included.
    """

    def __init__(self, inner):
        self._inner = inner

    def close(self):
        pass

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _pin_scheduler_clock(monkeypatch, db):
    """Point the cleanup at the test DB, with the clock injected."""
    import backend.scheduler as sched
    import backend.services.venue_clock as vc
    from backend.services.venue_clock import VenueClock as _Real

    class _Pinned(_Real):
        def __init__(self, db=None, conn=None, now=None):
            super().__init__(db=db, conn=conn, now=PACIFIC_IS_YESTERDAY)

    monkeypatch.setattr(vc, "VenueClock", _Pinned)
    monkeypatch.setattr(sched, "_raw_db_conn",
                        lambda: _NoClose(db.connection().connection))
    return sched


# ── the premise, before anything that depends on it ──────────────────────

def test_the_fixture_disagrees_with_utc_about_what_day_it_is():
    """Without this, every test below could pass by accident on a tree
    that still asks SQL for the date."""
    from backend.services.venue_clock import VenueClock
    assert TONIGHT_PACIFIC < UTC_TODAY.isoformat(), (
        "the gig must be dated before the UTC date, or the unfixed "
        "comparison is not wrong")
    # ...and at the injected instant, Los Angeles agrees it is tonight.
    import types
    class _C(VenueClock):
        def _venue_row(self, venue_id):
            return ("America/Los_Angeles", "CA")
    c = _C(db=types.SimpleNamespace(), now=PACIFIC_IS_YESTERDAY)
    assert c.today(1).isoformat() == TONIGHT_PACIFIC, c.today(1)


def test_sqlite_localtime_is_not_a_venues_clock(db):
    """The premise of the whole file, asserted rather than assumed:
    `DATE('now', 'localtime')` on this droplet is the UTC date."""
    got = db.execute(text("SELECT DATE('now', 'localtime') AS d")
                     ).mappings().first()["d"]
    assert got == UTC_TODAY.isoformat(), (
        "this droplet's process timezone is no longer UTC (%s vs %s); the "
        "comparisons this file is about may behave differently" % (
            got, UTC_TODAY.isoformat()))


# ── the destructive one ──────────────────────────────────────────────────

def test_tonights_waitlist_is_not_deleted_before_the_gig(db, monkeypatch,
                                                          pacific):
    """The scheduler's cleanup, which ran every pass.

    A gig dated tonight-local with a live waitlist and a live offer. The
    unfixed query matched it on `date < date('now','localtime')` and
    deleted both rows; the act's offer link went dead before the night it
    was for.
    """
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source)
        VALUES (6101, 61, 61, 'cancellation')"""))
    db.execute(text("""
        INSERT INTO waitlist_offered (gig_id, artist_id, user_id,
                                      offer_token, offer_expires_at)
        VALUES (61, 61, 62, 'tok61', :exp)"""),
        {"exp": (datetime.now(timezone.utc)
                 + timedelta(hours=10)).strftime("%Y-%m-%d %H:%M:%S")})
    db.commit()

    sched = _pin_scheduler_clock(monkeypatch, db)
    sched._run_started_gig_waitlist_cleanup()

    left = db.execute(text(
        "SELECT COUNT(*) FROM gig_waitlist WHERE gig_id = 61")).scalar()
    offers = db.execute(text(
        "SELECT COUNT(*) FROM waitlist_offered WHERE gig_id = 61")).scalar()
    assert left == 1, (
        "tonight's waitlist was deleted before the gig; the cleanup is "
        "back on the UTC clock")
    assert offers == 1, "tonight's live offer was deleted before the gig"


def test_a_gig_that_really_has_started_is_still_cleaned_up(db, monkeypatch,
                                                            pacific):
    """The other direction, so the fix is not just "delete nothing". A
    night two days past at the same venue must still be swept."""
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot)
        VALUES (62, 61, :d, '20:00', '23:00', 300, 'booked', 1)"""),
        {"d": (UTC_TODAY - timedelta(days=3)).isoformat()})
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source)
        VALUES (6201, 62, 61, 'cancellation')"""))
    db.commit()

    sched = _pin_scheduler_clock(monkeypatch, db)
    sched._run_started_gig_waitlist_cleanup()
    assert db.execute(text(
        "SELECT COUNT(*) FROM gig_waitlist WHERE gig_id = 62")).scalar() == 0, (
        "a gig three days past kept its waitlist -- the fix stopped "
        "cleaning anything, which is the bug inverted")


def test_the_wall_clock_is_the_venues_not_the_droplets():
    """`start_time <= time('now','localtime')` was a flat 5-8 hour error.
    `wall_time` answers in the venue's own zone, and its no-zone fallback
    is '00:00' -- a time no set has reached, so "has it started" says NO
    rather than yes."""
    import types
    from backend.services.venue_clock import VenueClock

    class _LA(VenueClock):
        def _venue_row(self, venue_id):
            return ("America/Los_Angeles", "CA")

    class _Nowhere(VenueClock):
        def _venue_row(self, venue_id):
            return (None, None)

    la = _LA(db=types.SimpleNamespace(), now=PACIFIC_IS_YESTERDAY)
    assert la.wall_time(1) == "18:00", la.wall_time(1)
    assert _Nowhere(db=types.SimpleNamespace()).wall_time(1) == "00:00"


# ── the suspension paths ─────────────────────────────────────────────────

def test_removing_a_card_with_a_gig_tonight_suspends_the_venue(db,
                                                               monkeypatch,
                                                               pacific):
    """The count of future booked gigs decides the suspension, and
    tonight's was the one it dropped."""
    import backend.routes.stripe_connect as sc
    _pin_clock(monkeypatch, sc)
    monkeypatch.setattr(sc, "init_stripe", lambda _db: (None, {}))
    db.execute(text("""
        INSERT INTO entity_payment_settings (entity_type, entity_id,
                                             stripe_payment_method_id)
        VALUES ('venue', 61, 'pm_x')"""))
    db.commit()

    # `_notify_artists_payment_issue` is EMAIL-only -- it writes no
    # Activity Center row -- so the email transport is what has to be
    # watched. Asserting on a notification row would have been asserting
    # on a mechanism that does not exist, which passes for the wrong
    # reason whichever clock is in use.
    import backend.email_service as _es
    mailed = []

    class _Rec:
        def __init__(self, *a, **k):
            self.enabled = True

        def send_notification_email(self, **kw):
            mailed.append(kw.get("user_email"))
            return True

        def send_email(self, *a, **k):
            return True

    monkeypatch.setattr(_es, "EmailService", _Rec)

    import types
    out = sc.remove_venue_payment_method(
        61, user=types.SimpleNamespace(id=61, is_admin="false"), db=db)

    # NOT `payment_status == 'suspended'`: both branches suspend, so that
    # assertion passed against the unfixed code and proved nothing. What
    # the count decides is whether this is the "with booked gigs" branch
    # -- the one that TELLS THE ACTS -- so that is what is asserted.
    assert out["booked_gigs_affected"] >= 1, (
        "the gig tonight was not counted, so the venue takes the "
        "no-bookings branch and the act playing tonight is never told: %r"
        % out)   # >= because the production count adds the gig row and
                 # its slot; what matters is that it is not zero.
    reason = db.execute(text(
        "SELECT payment_suspension_reason FROM venues WHERE id = 61")
    ).scalar()
    assert "booked gigs" in (reason or ""), reason
    assert "a62@example.test" in mailed, (
        "the act playing TONIGHT was not mailed that its venue lost its "
        "card -- the 2026-11-19 failure arriving in a second file. "
        "Mailed: %r" % mailed)


# ── the account-deletion cascade ─────────────────────────────────────────

def test_deleting_a_venue_takes_tonights_gig_with_it(db, monkeypatch,
                                                      pacific):
    """The gig dated tonight was neither cancelled nor deleted, so the
    venue row went away and the gig stayed behind pointing at nothing."""
    import backend.services.entity_delete as ed
    _pin_clock(monkeypatch, ed)
    # Drives the REAL `delete_venue`. The first version of this test
    # re-ran the snapshot query itself and asserted on its own SQL, which
    # passed against the unfixed module -- coverage theatre of exactly
    # the kind `a_green_suite_can_mean_untested_not_passing` records.
    ed.delete_venue(db, 61, 61)
    db.commit()

    left = db.execute(text(
        "SELECT COUNT(*) FROM gigs WHERE id = 61")).scalar()
    assert left == 0, (
        "tonight's gig survived the venue's deletion, so it is now an "
        "orphan pointing at a venue row that is gone -- and the act was "
        "not told either, because the notice ran on the same clock")


def test_an_acts_slot_on_tonight_is_released_when_it_deletes(db, monkeypatch,
                                                              pacific):
    """The artist side of the same cascade, whose gigs span venues: the
    slot on tonight stayed `booked` for an account that no longer exists,
    on the one night the venue could least afford to rebook."""
    import backend.services.entity_delete as ed
    _pin_clock(monkeypatch, ed)
    ed.delete_artist(db, 61, 62)
    db.commit()

    slot = db.execute(text(
        "SELECT status, artist_id FROM gig_slots WHERE id = 611")
    ).mappings().first()
    assert slot is not None, "the slot row itself should survive"
    assert slot["status"] == "open" and slot["artist_id"] is None, (
        "the act's slot on TONIGHT was not released, so the venue is "
        "holding a booked slot for an account that no longer exists, on "
        "the one night it could least afford to rebook: %r" % dict(slot))


# ── the money disclosures ────────────────────────────────────────────────

def test_the_self_pay_switch_counts_tonights_booking(db, monkeypatch,
                                                      pacific):
    """These two numbers are what the switch confirmation states out loud
    about money already committed."""
    import backend.routes.venues as vr
    _pin_clock(monkeypatch, vr)
    db.execute(text("""
        INSERT INTO transactions (id, gig_id, artist_id, amount_cents,
            venue_charge_cents, artist_payout_cents, commission_cents,
            status, transaction_type)
        VALUES (6100, 61, 61, 30000, 31500, 27000, 3000, 'scheduled',
                'venue_charge')"""))
    db.commit()
    # Named outright rather than guarded by `hasattr` + skip: a skip is
    # indistinguishable from coverage in a green run, and this is the
    # number a venue reads before changing who pays its artists.
    got = vr._mid_flight(db, 61)
    assert got["gigsfill_pays_gigs"] == 1, (
        "the booking on tonight was not counted, so the switch "
        "confirmation under-states what is already committed: %r" % got)
    assert got["gigsfill_pays_cents"] == 27000, got


def test_booked_at_sees_tonight(db, monkeypatch, pacific):
    """`billing_mode._booked_at(upcoming_only=True)` feeds the self-pay
    disclosure to the artist, where a missing booking is a missing
    statement about who pays."""
    import backend.services.billing_mode as bm
    from backend.services.venue_clock import VenueClock as _Real

    class _Pinned(_Real):
        def __init__(self, db=None, conn=None, now=None):
            super().__init__(db=db, conn=conn, now=PACIFIC_IS_YESTERDAY)
    import backend.services.venue_clock as vc
    monkeypatch.setattr(vc, "VenueClock", _Pinned)

    rows = bm._booked_at(db, 61, upcoming_only=True)
    assert [r["gig_id"] for r in rows] == [61], (
        "tonight's booking is missing from `_booked_at`: %r"
        % [dict(r) for r in rows])


# ── the rule, so a new query cannot ask SQL for the date ────────────────

_CODE_CACHE = {}


def _code_only(path):
    """Source with docstrings and `#` comments blanked. Memoised: the
    tree-wide sweeps below each walk every backend module.

    Load-bearing here: the fix LEFT comments quoting
    `DATE('now', 'localtime')` to explain what was wrong, and CLAUDE.md
    records that a `date('now') not in src` assertion has been fooled by
    exactly that prose twice.
    """
    if path in _CODE_CACHE:
        return _CODE_CACHE[path]
    src = io.open(path, encoding="utf-8").read()
    out = list(src)
    try:
        tree = ast.parse(src)
    except SyntaxError:                                  # pragma: no cover
        return src
    starts = [0]
    for line in src.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            n = node.value
            a = starts[n.lineno - 1] + n.col_offset
            b = starts[n.end_lineno - 1] + n.end_col_offset
            for k in range(a, b):
                if out[k] != "\n":
                    out[k] = " "
    _CODE_CACHE[path] = re.sub(r"(?m)#[^\n]*",
                               lambda m: " " * len(m.group(0)),
                               "".join(out))
    return _CODE_CACHE[path]


def test_the_prose_stripper_keeps_the_sql_and_drops_the_comment():
    """Without this the sweep below could pass against nothing."""
    sample = ('"""A docstring naming DATE(\'now\') here."""\n'
              'q = text("WHERE date >= DATE(\'now\')")\n'
              '# a comment naming DATE(\'now\')\n')
    got = _code_only_text(sample)
    assert got.count("DATE('now')") == 1, got
    assert len(got) == len(sample)


def _code_only_text(src):
    out = list(src)
    tree = ast.parse(src)
    starts = [0]
    for line in src.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            n = node.value
            a = starts[n.lineno - 1] + n.col_offset
            b = starts[n.end_lineno - 1] + n.end_col_offset
            for k in range(a, b):
                if out[k] != "\n":
                    out[k] = " "
    return re.sub(r"(?m)#[^\n]*", lambda m: " " * len(m.group(0)),
                  "".join(out))


#: Swept across the WHOLE backend, not a list of files. The first draft
#: named six, which is the shape of a rule that guards what was just
#: fixed and nothing else -- a new query in `routes/gigs.py` could have
#: reintroduced the bug unwatched.
#:
#: What is forbidden is the UN-WIDENED comparison: a gig date against
#: `date('now')` or `date('now','localtime')` with no offset, or a
#: `strftime(...)` equality against `'now'`. Those are always wrong,
#: because the question they ask ("is this today or later") is exactly
#: the one a UTC date answers wrongly for the last hours of every day.
#:
#: A comparison with an OFFSET (`-1 day`, `-7 days`, `-30 days`,
#: `+90 days`, `-12 months`) is a deliberately widened window and is
#: judged separately: over-inclusive, so it shows a stale row rather
#: than losing tonight. Where such a floor stands in for "upcoming", the
#: narrowing half belongs beside it in Python -- `keep_upcoming` -- and
#: the two artist-facing waitlist lists got exactly that on 2026-11-30.
UNWIDENED = re.compile(
    # date('now') / DATE('now', 'localtime') -- no +/- offset
    r"(?:\bg\.date\b|\bgigs\.date\b|(?<![_.])\bdate\b)\s*(?:>=|<=|<|>|=)\s*"
    r"[^\n]*?\bdate\s*\(\s*'now'\s*(?:,\s*'localtime'\s*)?\)"
    # ...or strftime(fmt, g.date) = strftime(fmt, 'now')
    r"|strftime\s*\([^)]*\b(?:g\.date|gigs\.date)\b[^)]*\)\s*=\s*"
    r"strftime\s*\([^)]*'now'[^)]*\)",
    re.I)

#: A statement may carry `-- clock-ok:` INSIDE its SQL, with the reason,
#: when the window is wide enough that a 5-8 hour skew cannot matter.
#: A SQL comment and not a `#` one, deliberately: `_code_only` blanks `#`
#: comments before this runs, so a Python-comment marker would vanish
#: with the prose it is meant to survive alongside. No braces in it
#: either -- CLAUDE.md records a brace in a SQL `--` comment 500ing an
#: f-string query twice.
CLOCK_OK = re.compile(r"--\s*clock-ok", re.I)

#: `services/venue_clock.py` is where the right answer is DEFINED, and
#: its docstrings quote the wrong one to explain itself.
CLOCK_SWEEP_SKIP = {"backend/services/venue_clock.py"}


def _backend_py():
    for dp, _d, fs in os.walk(os.path.join(ROOT, "backend")):
        if "__pycache__" in dp:
            continue
        for f in sorted(fs):
            if f.endswith(".py"):
                p = os.path.join(dp, f)
                rel = os.path.relpath(p, ROOT).replace(os.sep, "/")
                if rel not in CLOCK_SWEEP_SKIP:
                    yield rel, p


def test_no_gig_date_is_compared_against_sqlites_clock():
    """Tree-wide. The acute shape, with no exemptions needed beyond the
    markers -- which is the point: if this needed a file list, it would
    be documenting the fix rather than enforcing the rule."""
    offenders = []
    for rel, path in _backend_py():
        code = _code_only(path)
        for m in UNWIDENED.finditer(code):
            if CLOCK_OK.search(code[m.start():m.start() + 400]):
                continue
            offenders.append("%s:%s" % (rel, code[:m.start()].count("\n") + 1))
    assert not offenders, (
        "these compare a venue-local gig date against SQLite's own clock, "
        "which is UTC here and so wrong for the last hours of every day. "
        "Bind the date instead: VenueClock(db=db).today(vid) for one "
        "venue, utc_floor() + keep_upcoming for many:\n  "
        + "\n  ".join(offenders))


def test_the_sweep_is_looking_at_the_whole_backend():
    """A positive control: the walk has to be finding files, or the rule
    above passes against nothing."""
    files = list(_backend_py())
    assert len(files) >= 40, len(files)
    assert any(r.endswith("routes/gigs.py") for r, _ in files), (
        "the biggest route module is not being swept")


def test_the_sweep_catches_the_comparisons_it_is_looking_for():
    """The harness, both shapes, and the widened one it must NOT flag."""
    bad = [
        "q = text(\"SELECT 1 FROM gigs WHERE date >= DATE('now', 'localtime')\")\n",
        "q = text(\"SELECT 1 FROM gigs g WHERE g.date < date('now')\")\n",
        "q = text(\"SELECT 1 FROM gigs g WHERE strftime('%Y-%m-%d', g.date) = strftime('%Y-%m-%d', 'now')\")\n",
    ]
    for src in bad:
        assert UNWIDENED.search(_code_only_text(src)), src
    ok = [
        "q = text('SELECT 1 FROM gigs WHERE date >= :today')\n",
        "q = text(\"SELECT 1 FROM gigs g WHERE g.date >= date('now', '-1 day')\")\n",
        "q = text(\"SELECT 1 FROM t WHERE offer_expires_at > datetime('now')\")\n",
        "q = text(\"SELECT 1 FROM t WHERE created_at < datetime('now', '-1 hour')\")\n",
    ]
    for src in ok:
        assert not UNWIDENED.search(_code_only_text(src)), src


def test_the_clock_ok_marker_is_used_sparingly_and_says_why():
    """An exemption nobody reads is a hole. Each marker carries a reason,
    and there are few of them -- a tree full of `clock-ok` is the sweep
    switched off one line at a time."""
    marked = []
    for rel, path in _backend_py():
        code = _code_only(path)
        for m in CLOCK_OK.finditer(code):
            marked.append((rel, code[:m.start()].count("\n") + 1,
                           code[m.end():m.end() + 300].strip()[:40]))
    assert len(marked) <= 5, (
        "too many clock exemptions; the rule is being switched off line "
        "by line: %r" % marked)
    for rel, line, reason in marked:
        assert len(reason) > 10, (
            "%s:%s is marked clock-ok with no reason given" % (rel, line))


def test_the_naive_utc_columns_are_deliberately_left_alone():
    """`offer_expires_at`, `created_at` and `updated_at` ARE naive UTC, so
    comparing them against `datetime('now')` is correct -- and that is
    most of the clock reads in the tree. A sweep that "fixed" those would
    break every expiry on the site, so the exemption is pinned."""
    code = _code_only(os.path.join(ROOT, "backend/routes/waitlist.py"))  # noqa
    assert "offer_expires_at > datetime('now')" in code, (
        "the waitlist offer expiry no longer compares against "
        "datetime('now'); if that was changed, check it was not mistaken "
        "for a venue-local date")


# ── the browser half ─────────────────────────────────────────────────────

def test_the_viewers_clock_is_the_one_the_page_uses():
    """Drives `tests/js/every_clock_is_the_viewers.js`.

    A jsdom suite that nothing in pytest runs is a suite that does not
    run, so this driver is not a formality -- it is what puts the browser
    half of this sweep in front of the full-suite gate. The node file
    pins `process.env.TZ` itself rather than trusting this process's, for
    the reason the Python tests inject their instant: under UTC,
    `gfToday()` and `toISOString()` agree and every assertion in it would
    pass without testing anything.
    """
    import subprocess
    res = subprocess.run(["node", "tests/js/every_clock_is_the_viewers.js"],
                         cwd=ROOT, capture_output=True, text=True,
                         timeout=120)
    assert res.returncode == 0, (
        (res.stdout or "") + (res.stderr or ""))
    assert "0 failing" in res.stdout, res.stdout
