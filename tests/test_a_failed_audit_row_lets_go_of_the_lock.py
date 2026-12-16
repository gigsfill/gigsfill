"""A swallowed write still holds the write lock, and the next writer pays 10s.

2026-12-07 00:39, from the journal, one `POST /api/gig-contracts/132/
countersign`:

    00:39:31  [FREE_TRIAL] could not record audit row:
              UNIQUE constraint failed: transactions.gig_id, transactions.artist_id
    00:39:31  Sending to jcarta@gigsfill.com
    00:39:42  email_log write failed: database is locked      <- 10s, sent_at :32
    00:39:52  email_log write failed: database is locked      <- 10s, sent_at :42
    00:39:52  POST /api/gig-contracts/132/countersign 200 OK

The collision itself is the gig-790 bug and is fixed elsewhere
(`gig_cleanup._retire_free_trial_row`). What this file is about is the
SECOND fault underneath it, which outlives that fix and applies to any
failed write anywhere: **the `except` swallowed the IntegrityError without
rolling back.**

SQLAlchemy does NOT invalidate the transaction on a statement error. The
session stays usable for reads, a later `commit()` still succeeds, and the
request returns 200 with correct emails -- so nothing anywhere complains.
But SQLite made that transaction a WRITE transaction the moment the INSERT
was attempted, and it holds the write lock until commit or rollback. So the
lock was held for the rest of the request, across two SMTP sends, and
`_log_email`'s own short-lived session (deliberately separate, so a booking
that rolls back cannot erase the record of mail already sent) waited the
full `PRAGMA busy_timeout` -- 10000ms, `db.py:83` -- twice.

Cost: 21 seconds of the venue's Countersign press, and both email_log audit
rows lost. The only trace is a warning, which is why it sat there.

WHY THE `db` FIXTURE IS NOT USED HERE: it is `sqlite:///:memory:`, where a
second connection is a different, empty database -- there is nothing to
contend for, so a lock test written against it would pass against the bug.
This file builds a FILE-backed engine with the production pragmas instead.

The timeout is shortened to 1.5s so the suite does not pay 10 seconds a
case, and the assertion is on SUCCESS/FAILURE rather than on elapsed time:
with the bug the second writer does not merely go slow, it raises
OperationalError once the timeout expires.
"""
import time

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

GIG = 9401
VENUE = 941
ARTIST = 943
BUSY_MS = 1500

# Minimal schema: what the free-trial branch of _create_booking_transaction
# actually touches. `preferred_artists` is reached by _get_effective_pay;
# venue_payment_overrides is what puts us on the free-trial branch at all.
_TABLES = (
    "CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT)",
    "CREATE TABLE venues (id INTEGER PRIMARY KEY, user_id INTEGER)",
    "CREATE TABLE artists (id INTEGER PRIMARY KEY, user_id INTEGER)",
    """CREATE TABLE venue_payment_overrides (
           venue_id INTEGER, payments_suspended INTEGER, billing_mode TEXT)""",
    """CREATE TABLE preferred_artists (
           venue_id INTEGER, artist_id INTEGER, status TEXT,
           pay_dollars_override INTEGER, pay_cents_override INTEGER)""",
    """CREATE TABLE transactions (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           gig_id INTEGER, from_user_id INTEGER, to_user_id INTEGER,
           artist_id INTEGER, amount_cents INTEGER, venue_charge_cents INTEGER,
           artist_payout_cents INTEGER, commission_cents INTEGER,
           credit_card_fee_cents INTEGER, payment_method_type TEXT,
           status TEXT, created_at TIMESTAMP, notes TEXT,
           transaction_type TEXT)""",
    # Stands in for email_log: what _log_email writes on its own session
    # once the mail has gone out.
    "CREATE TABLE email_log (id INTEGER PRIMARY KEY AUTOINCREMENT, note TEXT)",
)

# The constraint IS the bug, so the test builds it rather than hoping for it.
# Same reason `test_a_cancelled_booking_frees_the_night.py` does, and the same
# reason its sibling asserts `PRAGMA foreign_keys` is on: with no UNIQUE index
# the INSERT succeeds, no transaction is left open, and every assertion below
# passes against the broken code.
_INDEX = """CREATE UNIQUE INDEX idx_transactions_gig_artist
            ON transactions(gig_id, artist_id)
            WHERE status NOT IN ('cancelled', 'payment_cancelled')"""


@pytest.fixture
def trial(tmp_path):
    """A file-backed engine with production's pragmas and a short timeout."""
    path = tmp_path / "lock.db"
    engine = create_engine(f"sqlite:///{path}",
                           connect_args={"check_same_thread": False},
                           pool_size=5, max_overflow=10)

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_connection, _record):          # noqa: ANN001
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute(f"PRAGMA busy_timeout={BUSY_MS}")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    setup = Session()
    for stmt in _TABLES:
        setup.execute(text(stmt))
    setup.execute(text(_INDEX))
    setup.execute(text("INSERT INTO users (id,email) VALUES (941,'v@test.invalid'),"
                       "(943,'a@test.invalid')"))
    setup.execute(text("INSERT INTO venues (id,user_id) VALUES (:v,941)"),
                  {"v": VENUE})
    setup.execute(text("INSERT INTO artists (id,user_id) VALUES (:a,943)"),
                  {"a": ARTIST})
    # payments_suspended + a non-self_pay billing mode == a free trial.
    setup.execute(text("""INSERT INTO venue_payment_overrides
                          (venue_id, payments_suspended, billing_mode)
                          VALUES (:v, 1, 'free_trial')"""), {"v": VENUE})
    setup.commit()
    setup.close()
    yield engine, Session
    engine.dispose()


def _stage_collision(Session):
    """The row a cancelled free-trial booking leaves behind, pre-fix."""
    s = Session()
    s.execute(text("""
        INSERT INTO transactions
            (gig_id, from_user_id, to_user_id, artist_id, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             credit_card_fee_cents, payment_method_type, status, notes,
             transaction_type)
        VALUES (:g,941,943,:a,0,0,0,0,0,'free_trial','free_trial',
                'Free-trial booking | Booking cancelled','free_trial')"""),
        {"g": GIG, "a": ARTIST})
    s.commit()
    s.close()


def _log_email_would_write(Session, note):
    """Stand in for _log_email: a SEPARATE short-lived session, as it uses.

    Returns (ok, seconds). With the lock held this raises once busy_timeout
    expires, which is the whole point -- the audit row is lost, not delayed.
    """
    log = Session()
    t0 = time.monotonic()
    try:
        log.execute(text("INSERT INTO email_log (note) VALUES (:n)"), {"n": note})
        log.commit()
        return True, time.monotonic() - t0
    except Exception:
        return False, time.monotonic() - t0
    finally:
        log.close()


# ── the harness first: can this file see the bug at all? ────────────────
#
# "Verify the harness before its verdict." If this control ever passes,
# every assertion in this file is vacuous -- the two sessions are not
# contending and nothing below is being measured.

def test_the_control_shows_an_unreleased_lock_really_does_block(trial):
    """No rollback => the next writer is refused. The bug, staged by hand."""
    _engine, Session = trial
    _stage_collision(Session)

    held = Session()
    with pytest.raises(Exception):
        held.execute(text("""
            INSERT INTO transactions (gig_id, artist_id, status, transaction_type)
            VALUES (:g,:a,'free_trial','free_trial')"""),
            {"g": GIG, "a": ARTIST})
        held.commit()
    # Deliberately NOT rolled back -- this is what routes/gigs.py did.
    ok, secs = _log_email_would_write(Session, "blocked")
    assert not ok, (
        "the control did not block, so this file cannot see the bug: the two "
        "sessions are not contending for one database")
    assert secs >= BUSY_MS / 1000.0 * 0.5, (
        f"refused in {secs:.2f}s, too fast to have waited on the lock -- "
        f"the failure is probably not the lock at all")
    held.rollback()
    held.close()


# ── the fix ─────────────────────────────────────────────────────────────

def test_the_real_booking_path_lets_go_of_the_lock(trial):
    """The REAL _create_booking_transaction, on the real collision."""
    from backend.routes.gigs import _create_booking_transaction

    _engine, Session = trial
    _stage_collision(Session)

    db = Session()
    # Same shape as the countersign call: no slot_id, a priced night.
    _create_booking_transaction(db, GIG, VENUE, ARTIST, 300.0, "2027-04-02")

    ok, secs = _log_email_would_write(Session, "after the swallow")
    assert ok, (
        f"email_log write was still refused after {secs:.2f}s -- the failed "
        f"audit INSERT is holding the write lock for the rest of the request. "
        f"Add db.rollback() to the [FREE_TRIAL] handler in routes/gigs.py.")
    assert secs < BUSY_MS / 1000.0 * 0.5, (
        f"the write took {secs:.2f}s: it was waiting on the lock, not free of it")
    db.close()


def test_the_rollback_does_not_break_the_rest_of_the_request(trial):
    """countersign_contract keeps using this session, and then commits.

    The fix must not leave the session unusable: `send_booking_emails`
    SELECTs on it and `contracts.py` commits at the end. A rollback that
    broke either would turn a 21-second 200 into a 500.
    """
    from backend.routes.gigs import _create_booking_transaction

    _engine, Session = trial
    _stage_collision(Session)

    db = Session()
    _create_booking_transaction(db, GIG, VENUE, ARTIST, 300.0, "2027-04-02")

    # What send_booking_emails does with it.
    assert db.execute(text("SELECT COUNT(*) FROM transactions")).scalar() == 1
    # What contracts.py:2306 does with it.
    db.execute(text("INSERT INTO email_log (note) VALUES ('later work')"))
    db.commit()
    assert db.execute(text(
        "SELECT COUNT(*) FROM email_log WHERE note='later work'")).scalar() == 1
    db.close()


def test_the_handler_rolls_back_rather_than_committing():
    """It must END the transaction, and not by COMMITTING it.

    Both release the lock, so no behavioral test in this file can tell them
    apart -- a mutation swapping `db.rollback()` for `db.commit()` passed
    every one of them. The difference only shows at a call site that has
    uncommitted work pending, and none of the six has today; but a handler
    on the money path that commits whatever happened to be in flight when
    something went wrong is the hazard, not the lock. So this half is
    asserted on the source, as the complement to the behavioral tests above
    and never as a substitute for them.
    """
    import inspect

    from backend.routes import gigs

    src = inspect.getsource(gigs._create_booking_transaction)
    assert "except Exception as _ft_err:" in src, (
        "the [FREE_TRIAL] handler was renamed -- repoint this test")
    handler = src.split("except Exception as _ft_err:", 1)[1]
    handler = handler.split("could not record audit row", 1)[0]
    assert "db.rollback()" in handler, (
        "the [FREE_TRIAL] handler must roll back before logging, or the "
        "failed INSERT holds the write lock for the rest of the request")
    assert "db.commit()" not in handler, (
        "it must ROLL BACK, not commit: committing here would commit "
        "whatever the caller had in flight when the write failed")


def test_the_collision_is_still_only_a_warning(trial):
    """It must not start raising: the slot is booked and the artist emailed.

    The swallow is deliberate (`[BOOK_GIG][TXN_MISSING]` says so). Only the
    lock behavior changes -- the live booking still ends up with no NEW
    financial row, which is the separate bug _retire_free_trial_row fixes.
    """
    from backend.routes.gigs import _create_booking_transaction

    _engine, Session = trial
    _stage_collision(Session)

    db = Session()
    _create_booking_transaction(db, GIG, VENUE, ARTIST, 300.0, "2027-04-02")
    rows = db.execute(text(
        "SELECT status, notes FROM transactions WHERE gig_id=:g"),
        {"g": GIG}).mappings().all()
    assert len(rows) == 1, "the pre-existing row should still be the only one"
    assert "Booking cancelled" in rows[0]["notes"]
    db.close()


# ── and the constraint itself is now declared, not just live ────────────

def test_setup_database_declares_the_unique_index_production_runs_on(trial):
    """`idx_transactions_gig_artist` was created by NO code in this repo.

    Production carried it by hand; `db.py` created `..._unique` and then
    DROPped it as a "redundant duplicate" of the non-unique composite beside
    it, which it is not -- a UNIQUE index is a constraint. So the gig-790
    collision was reproducible only in production. Fixed 2026-12-07 by
    declaring it under production's own name, which `IF NOT EXISTS` makes a
    no-op there.

    Asserted against the SOURCE because `setup_database()` runs on the shared
    temp database at import time and conftest copies only COLUMNS out of it
    (`_real_schema` reads `PRAGMA table_info`), so no index it creates ever
    reaches a test database -- which is exactly why this file and its sibling
    build the index themselves.
    """
    import inspect

    from backend.db import setup_database

    src = inspect.getsource(setup_database)
    assert "CREATE UNIQUE INDEX IF NOT EXISTS idx_transactions_gig_artist\n" in src, (
        "setup_database() must declare idx_transactions_gig_artist as UNIQUE, "
        "under production's exact name")
    # The predicate is what lets _retire_free_trial_row free a night.
    head = src.split("idx_transactions_gig_artist\n", 1)[1][:200]
    assert "status NOT IN ('cancelled', 'payment_cancelled')" in head, (
        "the partial predicate must match production's, or a retired "
        "payment_cancelled row goes on holding the night")
    # The old name must still be dropped: two indexes with the same columns
    # and predicate are real duplicates, which is what the DROP was for.
    assert "DROP INDEX IF EXISTS idx_transactions_gig_artist_unique" in src
    assert "DROP INDEX IF EXISTS idx_transactions_gig_artist\"" not in src
    assert "DROP INDEX IF EXISTS idx_transactions_gig_artist'" not in src


# ── the countersign path itself, 2026-12-16 ─────────────────────────────
#
# The 12-07 incident was traced to `_create_booking_transaction` and fixed
# at its handler. But the request that locked up was a COUNTERSIGN, and
# `countersign_contract` had two swallowed session writes of its own, one of
# them the `DELETE FROM gig_waitlist` immediately before
# `_create_booking_transaction` is reached -- whose own `db.commit()` sits at
# the END of that try, so a failed DELETE skipped it and the lock was still
# held on the way in.
#
# Neither could be fixed with a rollback as the function stood. On the normal
# path there was NO commit between the atomic countersign claim and those
# cleanup blocks, so five substantive booking writes -- the notification
# cleanup, both slot transitions, the gig status and the contract-hold clears
# -- were pending, and a rollback in either handler would have discarded the
# countersignature itself. The fix is therefore a COMMIT hoisted above them,
# which is also what `_create_booking_transaction`'s own contract already
# assumed ("all six call sites have committed or only read before reaching
# it").

def test_a_rollback_without_the_hoist_would_discard_the_booking(trial):
    """Why the commit had to move first: the control for the fix.

    Exactly the pre-fix shape -- an uncommitted booking write, then a failing
    write, then the rollback somebody would reach for. The booking is lost.
    This is the case that makes the hoist load-bearing rather than tidy, and
    without it the next person reads the `db.commit()` as noise and removes
    it.
    """
    engine, Session = trial
    _stage_collision(Session)
    s = Session()
    # Stands in for the countersign's own writes: real, wanted, uncommitted.
    s.execute(text("INSERT INTO email_log (note) VALUES ('the countersignature')"))
    try:
        s.execute(text("""
            INSERT INTO transactions
                (gig_id, from_user_id, to_user_id, artist_id, amount_cents,
                 venue_charge_cents, artist_payout_cents, commission_cents,
                 credit_card_fee_cents, payment_method_type, status, notes,
                 transaction_type)
            VALUES (:g,941,943,:a,0,0,0,0,0,'free_trial','free_trial',
                    'second booking','free_trial')"""),
            {"g": GIG, "a": ARTIST})
    except Exception:
        s.rollback()
    s.commit()
    s.close()

    check = Session()
    kept = check.execute(
        text("SELECT COUNT(*) FROM email_log WHERE note = 'the countersignature'")
    ).scalar()
    check.close()
    assert kept == 0, (
        "the control is not reproducing the hazard any more -- a rollback at "
        "a site with pending writes must discard them, which is the whole "
        "reason countersign_contract commits BEFORE its cleanup blocks")


def test_the_hoisted_commit_keeps_the_booking_and_frees_the_lock(trial):
    """The fix, both halves at once.

    Commit the booking, then let the cleanup write fail and roll back: the
    booking survives AND the next writer on its own connection gets through.
    Asserted on success rather than elapsed time -- with the lock held the
    second writer does not go slow, it raises once busy_timeout expires.
    """
    engine, Session = trial
    _stage_collision(Session)
    s = Session()
    s.execute(text("INSERT INTO email_log (note) VALUES ('the countersignature')"))
    s.commit()                                   # <- the hoist
    try:
        s.execute(text("""
            INSERT INTO transactions
                (gig_id, from_user_id, to_user_id, artist_id, amount_cents,
                 venue_charge_cents, artist_payout_cents, commission_cents,
                 credit_card_fee_cents, payment_method_type, status, notes,
                 transaction_type)
            VALUES (:g,941,943,:a,0,0,0,0,0,'free_trial','free_trial',
                    'second booking','free_trial')"""),
            {"g": GIG, "a": ARTIST})
    except Exception:
        s.rollback()

    ok, _secs = _log_email_would_write(Session, "mail that really went out")
    assert ok, (
        "the write lock is still held after the rollback, so the next "
        "writer -- on its own short-lived session, as _log_email uses -- "
        "lost its row")
    check = Session()
    kept = check.execute(
        text("SELECT COUNT(*) FROM email_log WHERE note = 'the countersignature'")
    ).scalar()
    check.close()
    s.close()
    assert kept == 1, "the hoisted commit did not survive the rollback"


def _countersign_src():
    """`countersign_contract`'s body, sliced by the AST, comments blanked.

    Both halves matter. The AST slice, because contracts.py is ~3.1k lines
    and a fixed window reaches into the next handler and borrows its commit.
    And the comment blanking, because the handlers this checks now EXPLAIN
    the rule in prose -- one of them says "the `db.commit()` at the end of
    this try never ran", which made the no-commit-before-rollback assertion
    fail against correct code on its first run. Five times in CLAUDE.md, and
    it still catches people.
    """
    import ast
    import os
    import re as _re
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "backend", "routes", "contracts.py")
    src = open(path, encoding="utf-8").read()
    for node in ast.walk(ast.parse(src)):
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == "countersign_contract"):
            body = ast.get_source_segment(src, node) or ""
            return "\n".join(
                "" if ln.lstrip().startswith("#")
                else _re.sub(r"\s+#\s.*$", "", ln)
                for ln in body.split("\n"))
    raise AssertionError("countersign_contract not found")


def test_countersign_commits_before_its_cleanup_blocks():
    """The statement immediately before the first cleanup block is a commit.

    Checked through the AST, as a STATEMENT ADJACENCY, and the two weaker
    forms this replaced are the lesson. Anchoring on the explaining comment
    passed a mutation that deleted the commit and kept the comment. Then a
    text span from the countersign claim to the first cleanup write ALSO
    passed it -- because that span contains the `db.commit()` inside
    `if _cs_res.rowcount == 0: ... return`, the already-countersigned early
    exit, which never runs on the path in question. A text window cannot see
    a branch; that is the identical fault that made a line-order classifier
    of this very question report `book_gig` as clean, and it is worth
    knowing that it bites inside the test as readily as inside the tool.
    """
    import ast
    import os
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "backend", "routes", "contracts.py")
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src)
    fn = next((n for n in ast.walk(tree)
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
               and n.name == "countersign_contract"), None)
    assert fn is not None, "countersign_contract not found"

    def _sql(node):
        return " ".join(c.value for c in ast.walk(node)
                        if isinstance(c, ast.Constant)
                        and isinstance(c.value, str))

    def _is_commit(node):
        return (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Attribute)
                and node.value.func.attr == "commit")

    # Find the block that holds the first cleanup try, and its position in it.
    for parent in ast.walk(fn):
        body = getattr(parent, "body", None)
        if not isinstance(body, list):
            continue
        for i, stmt in enumerate(body):
            if (isinstance(stmt, ast.Try)
                    and "last_cancelled_artist_id" in _sql(stmt)
                    and "UPDATE gigs SET" in _sql(stmt)):
                assert i > 0, (
                    "the first cleanup block is the first statement in its "
                    "block, so nothing commits the booking before it")
                prev = body[i - 1]
                assert _is_commit(prev), (
                    "the statement before countersign_contract's first "
                    "cleanup block is not a commit, it is "
                    f"{type(prev).__name__} at line {prev.lineno}. Without an "
                    "unconditional commit there, the five booking writes "
                    "above -- the notification cleanup, both slot "
                    "transitions, the gig status and the contract-hold "
                    "clears -- are still pending, so the rollback in either "
                    "cleanup handler discards the countersignature itself. "
                    "See test_a_rollback_without_the_hoist_would_discard_"
                    "the_booking in this file.")
                return
    raise AssertionError(
        "the last_cancelled_artist_id cleanup block was not found in "
        "countersign_contract -- it moved, or its SQL was reworded")


def test_both_countersign_handlers_roll_back_rather_than_pass():
    """`except Exception: pass` beside a session write is the shape itself."""
    code = _countersign_src()
    # PER HANDLER, in a bounded slice after each one's own log line. Counting
    # `db.rollback()` across the rest of the function passed a mutation that
    # removed one of the two, because later handlers have rollbacks of their
    # own -- the same per-handler correction test_modal_backdrop.py made on
    # 2026-11-25 and the reminder sweep made on 12-07.
    handlers = {
        "last_cancelled_artist_id": '[COUNTERSIGN] clearing last_cancelled_artist_id',
        "waitlist cleanup": 'Waitlist cleanup on countersign failed',
    }
    for label, anchor in handlers.items():
        i = code.find(anchor)
        assert i != -1, f"the {label} handler moved or was reworded"
        window = code[i:i + 600]
        assert "db.rollback()" in window, (
            f"countersign_contract's {label} handler no longer rolls back. It "
            f"sits after the hoisted commit, so a rollback there costs "
            f"nothing and NOT rolling back holds SQLite's write lock for the "
            f"rest of the request -- across the booking transaction and both "
            f"emails, which is the 2026-12-07 incident exactly.")
        assert "db.commit()" not in window.split("db.rollback()")[0], (
            f"the {label} handler commits before rolling back. Both release "
            f"the lock, so no behavioral test can tell them apart -- and a "
            f"commit in an error handler commits whatever the caller had in "
            f"flight.")


def test_the_dead_email_log_clear_stays_out_of_upload_signed_pdf():
    """A swallowed write best fixed by not doing it.

    `upload_signed_pdf` cleared `contract_sign_needed_{artist_id}` so the
    venue would be prompted afresh. That key stopped being the live one on
    2026-12-06, when the guard moved inside the sender and became
    contract-scoped so no caller has to clear anything -- this was the one
    call site of four that had been patched by hand, which is exactly what
    left the shared guard wrong for the other three. It ran with the
    contract-hold deadline and both notification fan-outs uncommitted, so
    there was no safe rollback to add; removing it was the fix.
    """
    import os
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "backend", "routes", "contracts.py")
    code = "\n".join(
        "" if ln.lstrip().startswith("#") else ln
        for ln in open(path, encoding="utf-8").read().split("\n"))
    assert "DELETE FROM gig_email_log" not in code, (
        "a caller is clearing the contract-sign idempotency key again. The "
        "key names the contract now (..._c{id}) and is resolved inside "
        "send_contract_sign_email; a caller that clears the old per-gig "
        "spelling deletes nothing and holds the write lock if it fails.")
