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
