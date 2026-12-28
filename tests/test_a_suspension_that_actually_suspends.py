"""The suspension was a modal on one page, and nobody was ever told.

2026-11-18, the owner: *"what happens after the venue declines and they
don't fix it? that third attempt, if it fails, we should automatically turn
their site off... i think we alert the artist as well... And, Admin should
be notified also."*

Three separate holes, all of them here:

**1. `payment_status = 'suspended'` enforced nothing.** It hid the venue
from the public list and dropped its gigs out of the artist calendar, and
`venue-payment-guard.js` put a modal over `venue-create-gigs.html` -- but
no endpoint anywhere read the flag. A venue could close the modal, or open
any other venue page, and keep posting gigs, blasting artists and approving
bookings GigsFill had already proved it could not collect for. The gate now
lives in `services/venue_suspension.py` and runs server side.

**2. Admin was never told.** An artist *transfer* failing alerts admin; a
zero-pay booking notifies every admin; a venue's card dying three times,
the venue being suspended and an artist going unpaid alerted nobody. The
Payments Console's `needs_attention` counter did not even count
`payment_failed` -- the terminal state was the one it left out.

**3. `payment_failed` was terminal.** The hourly sweep reads
`('scheduled','charge_retry')`, so a venue could fix its card, get its
whole site back, and the artist who played was *still* never paid. Adding a
payment method now re-queues the charges, on both the card path and the ACH
microdeposit path -- which never lifted the suspension at all.

The shape of the enforcement is the owner's decision, 2026-11-18:
**freeze, never cancel.** A signed contract stays in force and nobody loses
a date they already agreed to over an expired card. What makes that safe is
that every act holding a future date there is told, and told now, rather
than the morning after they play.
"""
import ast
import datetime as _dt
import os
import pathlib
import sqlite3

import pytest
from fastapi import HTTPException


ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def fresh():
    """Production's own schema, built in a subprocess."""
    import subprocess
    import sys
    import tempfile

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    tmp = tempfile.mkdtemp(prefix="gigsfill-susp-")
    path = os.path.join(tmp, "susp.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); os.environ['GIGSFILL_DB_PATH'] = %r;"
         "from backend.db import setup_database; setup_database()" % (str(ROOT), path)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    # WAL + a real busy timeout. Production runs WAL; without it here the
    # SQLAlchemy session's read transaction blocks the raw connection the
    # scheduler functions write through, and the failure surfaces as
    # "database is locked" three tests later.
    _w = sqlite3.connect(path, timeout=30)
    _w.execute("PRAGMA journal_mode=WAL")
    _w.commit()
    _w.close()
    engine = create_engine("sqlite:///" + path,
                           connect_args={"timeout": 30})
    yield {"path": path, "Session": sessionmaker(bind=engine)}
    engine.dispose()


def _seed_cast(path):
    """Venues in every state the gate has to tell apart. Idempotent."""
    conn = sqlite3.connect(path, timeout=20)
    conn.executescript("""
        INSERT OR IGNORE INTO users (id, first_name, last_name, email, password, is_admin)
        VALUES (8801, 'Ac','Tive',  'active@susp.test',  'h', 'false'),
               (8802, 'Sus','Pended','susp@susp.test',   'h', 'false'),
               (8803, 'De', 'Mo',   'demo@susp.test',    'h', 'false'),
               (8804, 'Tri','Al',   'trial@susp.test',   'h', 'false'),
               (8805, 'Ar', 'Tist',  'artist@susp.test', 'h', 'false'),
               (8806, 'Ar2','Tist',  'artist2@susp.test','h', 'false'),
               (8807, 'Ad', 'Min',   'admin@susp.test',  'h', 'true');
        INSERT OR IGNORE INTO venues (id, user_id, venue_name, city, state, payment_status)
        VALUES (8901, 8801, 'Paying Room',  'Austin', 'TX', 'active');
        INSERT OR IGNORE INTO venues
            (id, user_id, venue_name, city, state, payment_status,
             payment_suspension_reason, payment_suspended_at)
        VALUES (8902, 8802, 'Bounced Room', 'Austin', 'TX', 'suspended',
                'Payment failed: Your card was declined.', '2026-11-17 10:00:00');
        INSERT OR IGNORE INTO venues
            (id, user_id, venue_name, city, state, payment_status,
             payment_suspension_reason, is_test)
        VALUES (8903, 8803, 'Demo Room', 'Austin', 'TX', 'suspended',
                'No payment card on file', 1);
        INSERT OR IGNORE INTO venues
            (id, user_id, venue_name, city, state, payment_status,
             payment_suspension_reason)
        VALUES (8904, 8804, 'Trial Room', 'Austin', 'TX', 'suspended',
                'No payment card on file');
        -- A free trial is payments_suspended with a NULL billing_mode.
        INSERT OR IGNORE INTO venue_payment_overrides
            (venue_id, payments_suspended, billing_mode, notes)
        VALUES (8904, 1, NULL, 'free trial');
        INSERT OR IGNORE INTO artists (id, user_id, name, city, state)
        VALUES (8951, 8805, 'Dry County',  'Austin', 'TX'),
               (8952, 8806, 'Low Ceiling', 'Austin', 'TX');
    """)
    conn.commit()
    conn.close()


@pytest.fixture
def db(fresh):
    _seed_cast(fresh["path"])
    # The schema is built once per module, so every test shares the file. The
    # notification feed and the dedup log are the two tables these tests
    # assert emptiness on, so they start each test empty -- otherwise
    # "nobody was told" passes or fails on what the last test left behind.
    c = sqlite3.connect(fresh["path"], timeout=20)
    c.executescript("DELETE FROM notifications; DELETE FROM gig_email_log;")
    c.commit()
    c.close()
    s = fresh["Session"]()
    yield s
    s.rollback()
    s.close()


def _raw(path):
    conn = sqlite3.connect(path, timeout=30)
    conn.execute("PRAGMA busy_timeout=30000")
    conn.row_factory = sqlite3.Row
    return conn


# ══ 1. the gate ═══════════════════════════════════════════════════════════

def test_a_paying_venue_is_never_blocked(db):
    from backend.services.venue_suspension import (block_if_suspended,
                                                   suspension_reason)
    assert suspension_reason(db, 8901) is None
    block_if_suspended(db, 8901, "post new gigs")   # does not raise


def test_a_bounced_venue_is_blocked_and_told_how_to_fix_it(db):
    from backend.services.venue_suspension import block_if_suspended
    with pytest.raises(HTTPException) as e:
        block_if_suspended(db, 8902, "post new gigs")
    assert e.value.status_code == 403
    d = e.value.detail
    assert "cannot post new gigs" in d
    assert "Your card was declined." in d       # the actual reason, not a code
    assert "Payments tab" in d
    # The fix is self-service and it pays the artists -- say both.
    assert "automatically" in d
    assert "artist still owed" in d


def test_the_artist_is_not_told_the_venues_billing_business(db):
    """Same gate guards both sides of a booking. Whether a business is
    behind on a card is not the artist's business, and leaking it into a
    booking error would put it in front of every artist who clicks a
    stale page."""
    from backend.services.venue_suspension import block_if_suspended
    with pytest.raises(HTTPException) as e:
        block_if_suspended(db, 8902, audience="artist")
    assert e.value.status_code == 409          # not 403: this is a conflict
    d = e.value.detail
    assert "no longer available" in d
    assert "declined" not in d
    assert "card" not in d.lower()
    assert "Bounced Room" not in d


def test_a_demo_venue_is_never_trouble(db):
    """`is_test` exists to be shown to a real business. "A mockup that
    opens on Venue Suspended is worse than no mockup" (2026-10-14), and
    the gate asks the same question every other payment surface asks."""
    from backend.services.venue_suspension import (block_if_suspended,
                                                   suspension_reason)
    assert suspension_reason(db, 8903) is None
    block_if_suspended(db, 8903, "post new gigs")


def test_a_free_trial_is_the_absence_of_billing_not_a_debt(db):
    """A free trial carries a no-card suspension and owes nothing. Blocking
    it would lock a venue out of the product it is trialling."""
    from backend.services.venue_suspension import (block_if_suspended,
                                                   suspension_reason)
    assert suspension_reason(db, 8904) is None
    block_if_suspended(db, 8904, "post new gigs")


def test_the_gate_falls_open_rather_than_shut(db, monkeypatch):
    """A lookup failure must not lock a paying venue out of its own
    calendar. Refusing on an error would turn one bad query into an
    outage for every venue."""
    import backend.services.venue_suspension as vs

    def boom(*a, **k):
        raise RuntimeError("db gone")

    monkeypatch.setattr(db, "execute", boom)
    assert vs.suspension_reason(db, 8902) is None
    vs.block_if_suspended(db, 8902, "post new gigs")


def test_no_venue_id_is_not_a_suspension(db):
    from backend.services.venue_suspension import suspension_reason
    assert suspension_reason(db, None) is None
    assert suspension_reason(db, 0) is None


def test_an_unknown_venue_is_not_a_suspension(db):
    from backend.services.venue_suspension import suspension_reason
    assert suspension_reason(db, 99999999) is None


# ══ 2. every obligation-creating endpoint is gated ════════════════════════

GATED = {
    "create_gig",                     # post a gig
    "post_series_hold_response",      # accept a WHOLE SERIES of offers
    "update_gig",                     # change pay / slots / dates
    "update_recurring_gigs",
    "update_recurring_series",
    "restore_cancelled_gig",          # un-cancel is a fresh obligation
    "book_gig",
    "book_slot",
    "hold_accept_slot",               # an offer sent before the suspension
    "approve_booking",
    "new_gig_blast",
    "batch_blast",
    "start_hold",
    "start_series_hold_endpoint",
    # 2026-12-01: approving a showcase ask creates the night and offers the
    # slot. It lives in `routes/showcases.py`, which the original sweep did
    # not cover -- the rule is about what an endpoint COMMITS, not which
    # file it is in.
    "venue_pitch_confirm",
    # 2026-12-01, the same dive, one step EARLIER in the same flow. The
    # gate on `venue_pitch_confirm` is at the LAST step, and the yes two
    # steps before it is where the ACT gets told: `public_pitch_reply`
    # recorded the yes and mailed the act *"they said yes"*, and Confirm
    # then refused. A promise GigsFill cannot keep. Gated on a YES from a
    # CLAIMED venue only -- a no must stay open (declining strands
    # nobody), and a cold pitch has no venue to ask about.
    "public_pitch_reply",
}

# Blocking these would strand the other side rather than protect them.
UNGATED = {
    "cancel_gig",                 # a venue that cannot cancel is a no-show
    "cancel_slot",
    "delete_gig_with_slots",      # the venue UI's own Cancel Gig button
    "delete_recurring_gigs",
    "deny_booking",               # must be able to clear the pending queue
    "booked_edit_gig",            # an engagement in force; fix the set time
}

_GATE_NAMES = {"block_if_suspended", "block_gig_if_suspended",
               "suspension_reason"}


#: Every route module that can hold an obligation-creating endpoint. It was
#: `gigs.py` alone until 2026-12-01, when the dive found
#: `venue_pitch_confirm` in `showcases.py` creating a night and offering the
#: slot with no gate at all -- the rule is about what an endpoint COMMITS,
#: not which file it happens to live in, and a sweep that reads one file
#: cannot see the endpoint somebody adds to another. Same correction
#: `tests/test_modal_backdrop.py` made per-handler and
#: `test_the_act_is_a_team_everywhere.py` made per-call-site.
_ROUTE_FILES = ("gigs.py", "showcases.py")


def _fn_calls_gate(trees, name):
    for rel, tree in trees.items():
        for node in ast.walk(tree):
            if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == name):
                for inner in ast.walk(node):
                    if isinstance(inner, ast.Call) and isinstance(inner.func,
                                                                  ast.Name):
                        if inner.func.id in _GATE_NAMES:
                            return True
                return False
    raise AssertionError(
        f"{name} is in none of {', '.join(_ROUTE_FILES)} any more")


@pytest.fixture(scope="module")
def gigs_tree():
    """Every route module in `_ROUTE_FILES`, keyed by name."""
    return {rel: ast.parse((ROOT / "backend" / "routes" / rel).read_text())
            for rel in _ROUTE_FILES}


@pytest.mark.parametrize("fn", sorted(GATED))
def test_this_endpoint_checks_the_suspension(gigs_tree, fn):
    assert _fn_calls_gate(gigs_tree, fn), (
        f"{fn} creates a new financial obligation and must call the "
        f"suspension gate — see services/venue_suspension.py")


@pytest.mark.parametrize("fn", sorted(UNGATED))
def test_this_endpoint_stays_open_on_purpose(gigs_tree, fn):
    assert not _fn_calls_gate(gigs_tree, fn), (
        f"{fn} must NOT be gated: blocking it strands the artist rather "
        f"than protecting them. See the docstring in venue_suspension.py")


def test_the_gate_is_defined_in_exactly_one_place():
    """The lesson from `flyers.check_venue_access` (2026-11-18): a second
    copy of an access rule drifts from the first and nothing notices."""
    found = []
    for p in (ROOT / "backend").rglob("*.py"):
        tree = ast.parse(p.read_text())
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and \
                    node.name in ("block_if_suspended", "suspension_reason"):
                found.append((p.name, node.name))
    assert sorted(found) == [("venue_suspension.py", "block_if_suspended"),
                             ("venue_suspension.py", "suspension_reason")], found


# ══ 3. the re-queue ══════════════════════════════════════════════════════

def _seed_charges(path):
    """One venue with every charge state, so the re-queue has to choose.

    Plain INSERT, not INSERT OR IGNORE. `transactions` has five NOT NULL
    columns (gig_id, amount_cents, venue_charge_cents, artist_payout_cents,
    commission_cents) and `INSERT OR IGNORE` swallows the violation -- the
    row just never appears and the test fails somewhere else entirely.
    """
    d = (_dt.date.today() - _dt.timedelta(days=3)).isoformat()
    d2 = (_dt.date.today() - _dt.timedelta(days=2)).isoformat()
    conn = sqlite3.connect(path, timeout=20)
    conn.executescript(f"""
        INSERT OR IGNORE INTO gigs (id, venue_id, date, start_time, end_time,
                                    pay, status, title, is_multi_slot)
        VALUES (8701, 8902, '{d}',  '19:00', '22:00', 0, 'booked', 'Night 1', 1),
               (8702, 8902, '{d2}', '19:00', '22:00', 0, 'booked', 'Night 2', 1),
               (8703, 8901, '{d}',  '19:00', '22:00', 0, 'booked', 'Other venue', 1),
               (8704, 8902, '{d}',  '19:00', '22:00', 0, 'booked', 'Night 0 (paid)', 1);
        INSERT OR IGNORE INTO gig_slots (id, gig_id, slot_number, start_time,
                                         end_time, pay, status, artist_id)
        VALUES (87011, 8701, 1, '19:00', '22:00', 200.00, 'booked', 8951),
               (87021, 8702, 1, '19:00', '22:00', 150.00, 'booked', 8952),
               (87031, 8703, 1, '19:00', '22:00', 100.00, 'booked', 8951);
        DELETE FROM transactions WHERE id IN
            (87101, 87102, 87103, 87104, 87105, 87106);
        INSERT INTO transactions
            (id, gig_id, artist_id, transaction_type, status, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             charge_attempts, scheduled_process_at, parent_transaction_id)
        VALUES
          -- the terminal one: three strikes, venue suspended
          (87101, 8701, NULL, 'venue_charge', 'payment_failed',
           20000, 22000, 20000, 2000, 3, '2026-11-15 09:00:00', NULL),
          -- mid-retry
          (87102, 8702, NULL, 'venue_charge', 'charge_retry',
           15000, 16500, 15000, 1500, 1, '2026-11-19 09:00:00', NULL),
          -- another venue entirely: must not be touched
          (87103, 8703, NULL, 'venue_charge', 'payment_failed',
           10000, 11000, 10000, 1000, 3, '2026-11-15 09:00:00', NULL),
          -- a CHILD payout row: moves on the transfer path, never re-queued
          (87104, 8701, 8951, 'artist_payout', 'scheduled',
           20000, 0, 20000, 0, 0, NULL, 87101),
          -- settled and cancelled: nothing left to collect. The settled one
          -- needs its OWN gig: `uidx_transactions_venue_charge_per_gig` allows
          -- exactly one non-cancelled venue_charge per gig, which is itself
          -- the invariant that keeps a gig from being charged twice. The
          -- cancelled row is excluded from that index, so it can share 8702.
          (87105, 8704, NULL, 'venue_charge', 'paid',
           20000, 22000, 20000, 2000, 1, NULL, NULL),
          (87106, 8702, NULL, 'venue_charge', 'payment_cancelled',
           15000, 16500, 15000, 1500, 0, NULL, NULL);
        -- And put 8902 BACK to suspended. Without this the fixture reseeds
        -- the transactions but not the venue, so the first test to lift the
        -- suspension silently changed the starting state for every test
        -- after it -- the suite passed only in the order it happened to be
        -- written in. Found 2026-11-19 while adding the admin lift, whose
        -- tests ran last and so inherited an already-active venue.
        UPDATE venues
           SET payment_status = 'suspended',
               payment_suspended_at = '2026-11-17 10:00:00',
               payment_suspension_reason =
                   'Payment failed: Your card was declined.'
         WHERE id = 8902;
    """)
    conn.commit()
    conn.close()


@pytest.fixture
def charges(fresh, db):
    _seed_charges(fresh["path"])
    return db


def _status(db, tid):
    from sqlalchemy import text
    return db.execute(text("SELECT status, charge_attempts, scheduled_process_at "
                           "FROM transactions WHERE id = :t"),
                      {"t": tid}).mappings().first()


def test_a_failed_charge_goes_back_in_front_of_the_scheduler(charges):
    from backend.services.venue_suspension import requeue_failed_charges
    ids = requeue_failed_charges(charges, 8902, "test")
    charges.commit()
    assert ids == [87101, 87102]          # oldest gig first
    assert _status(charges, 87101)["status"] == "scheduled"
    assert _status(charges, 87102)["status"] == "scheduled"


def test_the_requeued_status_is_one_the_sweep_actually_selects():
    """The whole bug was a status the sweep does not read. Assert against
    the scheduler's own SQL, not a constant that could drift from it."""
    src = (ROOT / "backend" / "payout_scheduler.py").read_text()
    assert "t.status IN ('scheduled', 'charge_retry')" in src
    vs = (ROOT / "backend" / "services" / "venue_suspension.py").read_text()
    assert "SET status = 'scheduled'" in vs


def test_the_attempt_count_is_left_alone(charges):
    """The scheduler builds its Stripe idempotency key from the attempt
    number, so a stale key can never be reused -- and a venue whose fresh
    card also fails is suspended again on the first attempt instead of
    getting three more tries at it."""
    from backend.services.venue_suspension import requeue_failed_charges
    requeue_failed_charges(charges, 8902, "test")
    charges.commit()
    assert _status(charges, 87101)["charge_attempts"] == 3


def test_another_venues_money_is_not_touched(charges):
    from backend.services.venue_suspension import requeue_failed_charges
    requeue_failed_charges(charges, 8902, "test")
    charges.commit()
    assert _status(charges, 87103)["status"] == "payment_failed"


def test_settled_and_cancelled_charges_are_left_where_they_are(charges):
    from backend.services.venue_suspension import requeue_failed_charges
    requeue_failed_charges(charges, 8902, "test")
    charges.commit()
    assert _status(charges, 87105)["status"] == "paid"
    assert _status(charges, 87106)["status"] == "payment_cancelled"


def test_a_payout_child_is_never_re_queued_as_a_charge(charges):
    """`artist_payout` children move on the transfer path. Re-queuing one
    as a charge would ask Stripe to debit the venue for the artist's own
    payout row.

    The child is put into a REQUEUEABLE status first, deliberately. With
    the child left 'scheduled' this test passed with the
    `transaction_type` filter deleted -- the status filter was doing all
    the work and the assertion proved nothing. Mutation caught it.
    """
    from sqlalchemy import text

    from backend.services.venue_suspension import requeue_failed_charges
    charges.execute(text("UPDATE transactions SET status = 'payment_failed' "
                         "WHERE id = 87104"))
    charges.commit()
    ids = requeue_failed_charges(charges, 8902, "test")
    assert 87104 not in ids, "a payout child was re-queued as a venue charge"
    assert ids == [87101, 87102]


def test_a_venue_with_nothing_owed_requeues_nothing(charges):
    from backend.services.venue_suspension import requeue_failed_charges
    assert requeue_failed_charges(charges, 99999999, "test") == []


def test_the_requeue_says_why_in_the_notes(charges):
    from sqlalchemy import text

    from backend.services.venue_suspension import requeue_failed_charges
    requeue_failed_charges(charges, 8902, "Auto re-queue: payment method added (card saved)")
    charges.commit()
    notes = charges.execute(text("SELECT notes FROM transactions WHERE id = 87101"),
                            ).scalar()
    assert "payment method added" in (notes or "")


def test_the_failure_reason_is_cleared_so_the_old_decline_does_not_stick(charges):
    from sqlalchemy import text

    from backend.services.venue_suspension import requeue_failed_charges
    charges.execute(text("UPDATE transactions SET charge_failure_reason = 'old decline' "
                         "WHERE id = 87101"))
    requeue_failed_charges(charges, 8902, "test")
    charges.commit()
    assert charges.execute(
        text("SELECT charge_failure_reason FROM transactions WHERE id = 87101")
    ).scalar() is None


# ══ 4. adding a payment method undoes the whole thing ════════════════════

def test_a_payment_method_lifts_the_suspension_and_pays_the_artists(charges):
    from sqlalchemy import text

    from backend.services.venue_suspension import reinstate_for_payment_method
    out = reinstate_for_payment_method(charges, 8902, "card saved")
    charges.commit()
    assert out["lifted"] is True
    assert out["requeued"] == [87101, 87102]
    v = charges.execute(text("SELECT payment_status, payment_suspended_at, "
                             "payment_suspension_reason FROM venues WHERE id = 8902"),
                        ).mappings().first()
    assert v["payment_status"] == "active"
    assert v["payment_suspended_at"] is None
    assert v["payment_suspension_reason"] is None


def test_admin_is_told_that_money_is_moving_again(charges):
    from sqlalchemy import text

    from backend.services.venue_suspension import reinstate_for_payment_method
    reinstate_for_payment_method(charges, 8902, "bank account verified")
    charges.commit()
    rows = charges.execute(text(
        "SELECT user_id, title, message FROM notifications "
        "WHERE notification_type = 'admin_venue_reinstated'")).mappings().all()
    assert [r["user_id"] for r in rows] == [8807]      # the admin, nobody else
    assert "Bounced Room" in rows[0]["title"]
    msg = rows[0]["message"]
    assert "bank account verified" in msg
    assert "2 failed charge(s)" in msg
    assert "$385.00" in msg                            # 22000 + 16500 cents
    assert "artists who were waiting" in msg


def test_an_active_venue_adding_a_card_is_not_announced(charges):
    """A venue that was never suspended and owes nothing produces no
    notification at all -- adding a card is an everyday act."""
    from sqlalchemy import text

    from backend.services.venue_suspension import reinstate_for_payment_method
    charges.execute(text("DELETE FROM transactions WHERE id = 87103"))
    charges.commit()
    out = reinstate_for_payment_method(charges, 8901, "card saved")
    charges.commit()
    # `was_reason` joined the contract on 2026-11-19 so the admin lift can
    # report what it cleared. Asserted key by key rather than as a whole
    # dict: a new informational key should not fail this test, but a change
    # to either of the two that callers branch on must.
    assert out["lifted"] is False
    assert out["requeued"] == []
    assert out["was_reason"] is None
    assert charges.execute(text(
        "SELECT COUNT(*) FROM notifications "
        "WHERE notification_type = 'admin_venue_reinstated'")).scalar() == 0


def test_both_payment_method_paths_reinstate():
    """The card path lifted the suspension and left the artists unpaid.
    The ACH microdeposit path -- `setup_intent.succeeded` -- never lifted
    it at all: the only `payment_status = 'active'` write in the whole
    file was in the card handler, so a venue that fixed its billing with
    a bank account stayed suspended forever."""
    src = (ROOT / "backend" / "routes" / "stripe_connect.py").read_text()

    # The card path.
    tree = ast.parse(src)
    node = next(n for n in ast.walk(tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                and n.name == "save_venue_payment_method")
    assert "reinstate_for_payment_method" in ast.dump(node)

    # The ACH path. The webhook is one giant handler, so assert on its own
    # branch rather than the function.
    i = src.index('elif event_type == "setup_intent.succeeded":')
    j = src.index('elif event_type == "payment_intent.succeeded":', i)
    branch = src[i:j]
    # The CALL, not the import. Asserting the bare name passed with the
    # call replaced by a literal, because the `from ... import` line two
    # lines above still carried the name. Mutation caught it.
    assert "= reinstate_for_payment_method(" in branch
    assert "db, venue_id," in branch


# ══ 5. admin hears about the suspension ══════════════════════════════════

def _seed_failing_gig(path, gig_id, parent_id, venue_id=8902):
    """A two-act night whose venue charge is on its third strike."""
    d = (_dt.date.today() - _dt.timedelta(days=1)).isoformat()
    conn = sqlite3.connect(path, timeout=20)
    conn.executescript(f"""
        INSERT OR IGNORE INTO gigs (id, venue_id, date, start_time, end_time,
                                    pay, status, title, is_multi_slot)
        VALUES ({gig_id}, {venue_id}, '{d}', '19:00', '22:00', 0, 'booked', 'The Night', 1);
        INSERT OR IGNORE INTO gig_slots (id, gig_id, slot_number, start_time,
                                         end_time, pay, status, artist_id)
        VALUES ({gig_id * 10 + 1}, {gig_id}, 1, '19:00', '20:30', 200.00, 'booked', 8951),
               ({gig_id * 10 + 2}, {gig_id}, 2, '20:30', '22:00', 150.00, 'booked', 8952);
        DELETE FROM transactions WHERE id = {parent_id};
        INSERT INTO transactions
            (id, gig_id, artist_id, transaction_type, status, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             charge_attempts)
        VALUES ({parent_id}, {gig_id}, NULL, 'venue_charge', 'scheduled',
                35000, 38500, 35000, 3500, 2);
    """)
    conn.commit()
    conn.close()


def _clear_venue_money(path, venue_id):
    """Every test shares the module's db file, so one venue's running total
    otherwise depends on which tests ran first."""
    conn = sqlite3.connect(path, timeout=30)
    conn.execute("""DELETE FROM transactions WHERE gig_id IN
                    (SELECT id FROM gigs WHERE venue_id = ?)""", (venue_id,))
    conn.commit()
    conn.close()


def _seed_other_owed_gig(path, gig_id, txn_id, cents, venue_id=8902):
    """A second night this venue also owes for."""
    d = (_dt.date.today() - _dt.timedelta(days=4)).isoformat()
    conn = sqlite3.connect(path, timeout=30)
    conn.executescript(f"""
        INSERT OR IGNORE INTO gigs (id, venue_id, date, start_time, end_time,
                                    pay, status, title, is_multi_slot)
        VALUES ({gig_id}, {venue_id}, '{d}', '19:00', '22:00', 0, 'booked', 'Earlier', 1);
        INSERT OR IGNORE INTO gig_slots (id, gig_id, slot_number, start_time,
                                         end_time, pay, status, artist_id)
        VALUES ({gig_id * 10 + 1}, {gig_id}, 1, '19:00', '22:00', 100.00, 'booked', 8951);
        DELETE FROM transactions WHERE id = {txn_id};
        INSERT INTO transactions
            (id, gig_id, artist_id, transaction_type, status, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents,
             charge_attempts)
        VALUES ({txn_id}, {gig_id}, NULL, 'venue_charge', 'payment_failed',
                {cents}, {cents}, {cents}, 0, 3);
    """)
    conn.commit()
    conn.close()


@pytest.fixture
def suspending(fresh, db, monkeypatch):
    """Drive a real final failure with every outbound call intercepted."""
    import backend.db as bdb
    import backend.payout_scheduler as ps

    monkeypatch.setattr(bdb, "SessionLocal", fresh["Session"])
    mails = []
    monkeypatch.setattr(ps, "_get_smtp_settings", lambda conn: {"username": "x"})
    # `**_kw`: the real `_send_html_email` grows keywords -- it gained
    # `template_key` on 2026-12-28 -- and a fixed-arity stub turns every
    # such addition into a red suite that says nothing about the code.
    monkeypatch.setattr(ps, "_send_html_email",
                        lambda s, to, subj, body, **_kw: mails.append(
                            {"to": to, "subject": subj, "body": body}))
    monkeypatch.setattr(ps, "_get_admin_emails", lambda conn: ["admin@susp.test"])
    monkeypatch.setattr(ps, "_pref_enabled", lambda *a, **k: True)

    opened = []

    def go(gig_id, parent_id, attempts=2, reason="Your card was declined."):
        # Let go of anything held before a second handle starts writing.
        db.rollback()
        for c in opened:
            try:
                c.close()
            except Exception:
                pass
        opened.clear()
        _seed_failing_gig(fresh["path"], gig_id, parent_id)
        conn = _raw(fresh["path"])
        opened.append(conn)
        txn = conn.execute("SELECT * FROM transactions WHERE id = ?",
                           (parent_id,)).fetchone()
        ps._handle_charge_failure(conn, txn, 8902, attempts, reason, None)
        return conn

    go.mails = mails
    yield go
    for c in opened:
        c.close()


def _notes(conn, ntype):
    return conn.execute(
        "SELECT user_id, title, message FROM notifications "
        "WHERE notification_type = ? ORDER BY user_id, id", (ntype,)).fetchall()


def test_the_third_failure_reaches_admin(suspending):
    conn = suspending(8601, 86001)
    rows = _notes(conn, "admin_venue_payment_failed")
    assert [r["user_id"] for r in rows] == [8807]
    assert "Bounced Room" in rows[0]["title"]
    assert "unpaid" in rows[0]["title"]
    msg = rows[0]["message"]
    assert "$385.00" in msg                       # this gig's charge
    assert "Dry County and Low Ceiling" in msg    # both acts, named
    assert "have been emailed" in msg             # plural, two acts
    assert "Your card was declined." in msg
    # Say the fix is self-service so nobody chases what resolves itself.
    assert "no admin action needed" in msg


def test_the_admin_email_shows_the_whole_exposure_not_one_gig(suspending, fresh):
    """One expired card and a venue walking away look identical at one
    gig. The venue's total is what tells them apart.

    The second owed charge is the point: with only this gig owing, the
    total EQUALS the gig amount and deleting the total from the message
    still left a matching figure behind. Mutation caught that too.
    """
    _clear_venue_money(fresh["path"], 8902)
    _seed_other_owed_gig(fresh["path"], 8680, 86800, cents=12345)
    conn = suspending(8602, 86002)
    msg = _notes(conn, "admin_venue_payment_failed")[0]["message"]
    assert "$385.00" in msg            # this gig
    assert "2 charge(s)" in msg
    assert "$508.45" in msg            # 38500 + 12345 cents: the real exposure
    alerts = [m for m in suspending.mails if "Venue Suspended" in m["subject"]]
    assert alerts, [m["subject"] for m in suspending.mails]
    body = alerts[-1]["body"]
    assert "Bounced Room" in body
    assert "Austin, TX" in body
    assert "Dry County and Low Ceiling" in body
    assert "Venue owes" in body
    assert "re-queued automatically" in body
    assert "Venue Flags" in body            # where to go look
    # Freeze, never cancel -- state it so nobody "helpfully" cancels them.
    assert "not</strong> cancelled" in body


def test_admin_hears_once_per_unpaid_gig_not_once_per_attempt(suspending):
    """Deduped through `gig_email_log`, which is atomic -- the scheduler's
    retry and the `payment_intent.payment_failed` webhook both reach this
    path, from two different processes."""
    conn = suspending(8603, 86003)
    txn = conn.execute("SELECT * FROM transactions WHERE id = 86003").fetchone()
    import backend.payout_scheduler as ps
    ps._handle_charge_failure(conn, txn, 8902, 2, "Your card was declined.", None)
    rows = [r for r in _notes(conn, "admin_venue_payment_failed")]
    per_gig = [r for r in rows if "Bounced Room" in r["title"]]
    assert len(per_gig) == len({r["message"] for r in per_gig})


def test_the_first_failure_does_not_wake_admin(suspending):
    """Attempt 1 of 3 is not an incident -- it is a card that will very
    likely work tomorrow. The retry state already shows in the Payments
    Console's needs-attention counter."""
    conn = suspending(8604, 86004, attempts=0)
    assert _notes(conn, "admin_venue_payment_failed") == []
    assert not [m for m in suspending.mails if "Venue Suspended" in m["subject"]]


def test_the_terminal_state_is_counted_in_needs_attention():
    """`payment_failed` was the one status the counter left out, so the
    worst case -- three strikes, venue suspended, artist unpaid -- was
    also the invisible one."""
    src = (ROOT / "backend" / "routes" / "admin_payments.py").read_text()
    i = src.index("as needs_attention")
    line = src[src.rindex("\n", 0, i):i]
    for s in ("payment_failed", "transfer_failed", "charge_retry", "pending_transfer"):
        assert s in line, s


# ══ 6. freeze, never cancel — so the acts have to be told ════════════════

def _seed_future(path, gig_id, artist_id=8951, venue_id=8902, days=10,
                 slot_status="booked"):
    d = (_dt.date.today() + _dt.timedelta(days=days)).isoformat()
    aid = "NULL" if artist_id is None else str(int(artist_id))
    conn = sqlite3.connect(path, timeout=20)
    conn.executescript(f"""
        INSERT OR IGNORE INTO gigs (id, venue_id, date, start_time, end_time,
                                    pay, status, title, is_multi_slot)
        VALUES ({gig_id}, {venue_id}, '{d}', '20:00', '23:00', 0, 'open', 'Later', 1);
        INSERT OR IGNORE INTO gig_slots (id, gig_id, slot_number, start_time,
                                         end_time, pay, status, artist_id)
        VALUES ({gig_id * 10 + 1}, {gig_id}, 1, '20:00', '23:00', 300.00,
                '{slot_status}', {aid});
    """)
    conn.commit()
    conn.close()
    return d


def _seed_fixed_date(path, gig_id, date_str, artist_id=8951, venue_id=8902,
                     slot_status="booked"):
    """`_seed_future` but with the date stated outright, so a test can pin
    the clock instead of being at its mercy."""
    aid = "NULL" if artist_id is None else str(int(artist_id))
    conn = sqlite3.connect(path, timeout=20)
    conn.executescript(f"""
        INSERT OR IGNORE INTO gigs (id, venue_id, date, start_time, end_time,
                                    pay, status, title, is_multi_slot)
        VALUES ({gig_id}, {venue_id}, '{date_str}', '20:00', '23:00', 0,
                'open', 'Pinned', 1);
        INSERT OR IGNORE INTO gig_slots (id, gig_id, slot_number, start_time,
                                         end_time, pay, status, artist_id)
        VALUES ({gig_id * 10 + 1}, {gig_id}, 1, '20:00', '23:00', 300.00,
                '{slot_status}', {aid});
    """)
    conn.commit()
    conn.close()
    return date_str


def test_an_act_holding_a_future_date_is_warned_now(suspending, fresh):
    """Not the morning after they play, when their own gig's charge fails
    and the per-gig notice finally goes out."""
    when = _seed_future(fresh["path"], 8611, artist_id=8951)
    conn = suspending(8605, 86005)
    rows = _notes(conn, "venue_suspended_upcoming")
    assert [r["user_id"] for r in rows] == [8805]
    assert "Bounced Room" in rows[0]["title"]
    msg = rows[0]["message"]
    assert "NOT cancelled" in msg
    assert "your agreement" in msg
    assert "confirm directly with the venue" in msg
    # And the email, which is the one they will actually see.
    heads = [m for m in suspending.mails if "Heads up about your" in m["subject"]]
    assert heads, [m["subject"] for m in suspending.mails]
    assert "not been cancelled" in heads[-1]["body"]
    assert "without penalty" in heads[-1]["body"]


def test_the_gig_that_failed_is_not_warned_about_twice(suspending, fresh):
    """Its own acts already got the stronger `_send_charge_failed_email`
    plus a `contract_charge_failed` row. A second, softer notice about the
    same night reads as a system that does not know what it just said.

    Note which guard actually does this: a charge runs the day AFTER the
    gig, so the failed gig is always in the past and the
    `date(g.date) > date('now')` filter excludes it on its own.
    `exclude_gig_id` is belt-and-braces, and deleting it changes nothing
    on this path -- mutation says so. The parameter itself is pinned by
    `test_the_excluded_gig_is_skipped_even_when_it_is_in_the_future`.
    """
    conn = suspending(8606, 86006)
    gids = [g["gig_id"] for g in conn.execute(
        "SELECT DISTINCT gig_id FROM notifications "
        "WHERE notification_type = 'venue_suspended_upcoming'").fetchall()]
    assert 8606 not in gids


def test_the_excluded_gig_is_skipped_even_when_it_is_in_the_future(fresh, db,
                                                                   monkeypatch):
    """Call the warning directly with a FUTURE gig as `exclude_gig_id`,
    which is the only arrangement where that argument is load-bearing. The
    real caller can never produce it, so without this the parameter could
    be deleted and no test would notice."""
    import backend.db as bdb
    import backend.payout_scheduler as ps

    monkeypatch.setattr(bdb, "SessionLocal", fresh["Session"])
    monkeypatch.setattr(ps, "_get_smtp_settings", lambda conn: {"username": "x"})
    monkeypatch.setattr(ps, "_send_html_email", lambda *a, **k: None)

    _seed_future(fresh["path"], 8690, artist_id=8951, days=9)
    _seed_future(fresh["path"], 8691, artist_id=8952, days=11)
    db.rollback()
    conn = _raw(fresh["path"])
    try:
        ps._warn_artists_on_upcoming_gigs(conn, 8902, exclude_gig_id=8690)
        gids = [g["gig_id"] for g in conn.execute(
            "SELECT DISTINCT gig_id FROM notifications "
            "WHERE notification_type = 'venue_suspended_upcoming'").fetchall()]
    finally:
        conn.close()
    assert 8690 not in gids, "exclude_gig_id was ignored"
    assert 8691 in gids, "the other future date should still be warned"


def test_a_past_gig_is_not_a_future_date(suspending, fresh):
    _seed_future(fresh["path"], 8612, artist_id=8952, days=-5)
    conn = suspending(8607, 86007)
    gids = [g["gig_id"] for g in conn.execute(
        "SELECT DISTINCT gig_id FROM notifications "
        "WHERE notification_type = 'venue_suspended_upcoming'").fetchall()]
    assert 8612 not in gids


def test_an_open_slot_has_nobody_to_warn_and_keeps_its_claim(suspending, fresh):
    """Nobody to tell, so nothing is sent -- and, the part that matters,
    the gig's claim is NOT consumed.

    `_claim_once` is once per (gig, key) forever. Claiming a gig with only
    open slots would burn it on nothing, so when an artist books that date
    later and the venue's next charge fails, the warning would be silently
    skipped. Dropping the `if not acts` guard produced exactly that and no
    test noticed, because the empty-list check further down still stopped
    the notification. Mutation caught it.
    """
    _seed_future(fresh["path"], 8613, artist_id=None, days=12,
                 slot_status="open")
    conn = suspending(8608, 86008)
    gids = [g["gig_id"] for g in conn.execute(
        "SELECT DISTINCT gig_id FROM notifications "
        "WHERE notification_type = 'venue_suspended_upcoming'").fetchall()]
    assert 8613 not in gids
    claimed = conn.execute(
        "SELECT COUNT(*) FROM gig_email_log WHERE gig_id = 8613 "
        "AND notification_key = 'venue_suspended_upcoming'").fetchone()[0]
    assert claimed == 0, "the claim was burnt on a gig with nobody on it"


def test_the_warning_does_not_repeat_on_the_next_failed_charge(suspending, fresh):
    """A venue with three unpaid nights fails three charges. The act with
    a date in December must not hear about it three times."""
    _seed_future(fresh["path"], 8614, artist_id=8951, days=20)
    conn = suspending(8609, 86009)
    before = len(_notes(conn, "venue_suspended_upcoming"))
    conn2 = suspending(8610, 86010)
    after = len(_notes(conn2, "venue_suspended_upcoming"))
    assert after == before, "the per-gig claim should have held"


def test_a_cancelled_future_gig_is_not_warned_about(suspending, fresh):
    import sqlite3 as s3
    _seed_future(fresh["path"], 8615, artist_id=8952, days=15)
    c = s3.connect(fresh["path"], timeout=20)
    c.execute("UPDATE gigs SET status = 'cancelled' WHERE id = 8615")
    c.commit()
    c.close()
    conn = suspending(8616, 86016)
    gids = [g["gig_id"] for g in conn.execute(
        "SELECT DISTINCT gig_id FROM notifications "
        "WHERE notification_type = 'venue_suspended_upcoming'").fetchall()]
    assert 8615 not in gids


# ══ 7. what the two sides are told ═══════════════════════════════════════
#
# These used to pick their email out of the outbox by a hardcoded subject
# string. Since 2026-11-19 every one of these subjects is an
# admin-editable template, so a literal match here would mean "the test
# passes until someone edits the wording in the admin UI" -- which is the
# wording a test about *what we tell people* has no business freezing.
# `_mails_for` derives the match from the template's own subject instead,
# so editing `email_templates.py` moves the test with it, while the
# assertions below still pin the sentences that carry a promise.

def _mails_for(mails, key):
    """The mails a sender produced from template `key`.

    Matched on the longest literal run in that template's own subject --
    the part between the `{{vars}}` -- which is stable under a rename of
    the venue or a change of date, and follows the file if the subject is
    rewritten.
    """
    import re

    from backend.email_templates import TEMPLATES
    parts = [p.strip() for p in
             re.split(r"\{\{[^}]*\}\}", TEMPLATES[key]["subject"])]
    head = max(parts, key=len)
    assert len(head) >= 8, f"{key}: subject has no literal run to match on"
    return [m for m in mails if head in m["subject"]]


def test_the_artist_is_told_the_amount_and_to_chase_the_venue(suspending, fresh):
    """It never named a number, which is the first thing an unpaid
    musician needs in order to chase it, and it never said to contact the
    venue -- only the in-app row did."""
    import sqlite3 as s3
    _seed_failing_gig(fresh["path"], 8620, 86020)
    c = s3.connect(fresh["path"], timeout=20)
    c.execute("""INSERT INTO transactions
                 (id, gig_id, artist_id, transaction_type, status,
                  amount_cents, venue_charge_cents, artist_payout_cents,
                  commission_cents, parent_transaction_id)
                 VALUES (86991, 8620, 8951, 'artist_payout', 'scheduled',
                         20000, 0, 20000, 0, 86020)""")
    c.commit()
    c.close()
    suspending(8620, 86020)
    issues = _mails_for(suspending.mails, "artist_venue_charge_failed")
    assert issues
    body = issues[0]["body"]
    assert "$200.00" in body
    assert "reach out to the venue directly" in body
    assert "retried automatically" in body


def test_the_venue_is_told_what_it_can_and_cannot_still_do(suspending):
    suspending(8621, 86021)
    sus = [m for m in _mails_for(suspending.mails, "venue_suspended_payment")
           if "Admin Alert" not in m["subject"]]
    assert sus
    body = sus[-1]["body"]
    assert "cannot post new gigs" in body
    assert "Cancelling and messaging stay available" in body
    assert "not cancelled" in body
    assert "retried automatically" in body


# ══ 8. a refusal a human reaches by email gets a page, not raw JSON ══════
#
# "everything should always look good, no skipping corners" — the owner,
# 2026-11-18. Three of the gated endpoints are reachable by clicking a link
# in an email, where a bare `{"detail": "..."}` is what a broken site looks
# like. Each renders the house landing page its own endpoint already uses
# for every other outcome.

def test_the_venue_gets_a_page_when_it_clicks_approve_from_email():
    from backend.routes.gigs import _styled_page
    body = "We could not collect payment from you (Payment failed: declined)."
    html = _styled_page('🚫', '#ef4444', 'Venue Suspended', body,
                        cta_href="/app/venue-create-gigs.html?venue_id=7&tab=payments",
                        cta_label="Go to Payments")
    assert "<html" in html and "</html>" in html
    assert "Venue Suspended" in html
    assert "#ef4444" in html                      # the refusal accent
    assert "🎵 GigsFill" in html                  # the house header
    # The CTA must point at the only place the venue can fix this. Sending
    # them to the calendar lets the page only tell them no again.
    assert 'href="/app/venue-create-gigs.html?venue_id=7&tab=payments"' in html
    assert "Go to Payments" in html
    assert "View Calendar" not in html


def test_the_cta_default_is_unchanged_for_every_other_outcome():
    """`_styled_page` is shared with Already Approved / Link Expired. The
    new parameters must be invisible to them."""
    from backend.routes.gigs import _styled_page
    html = _styled_page('✅', '#22c55e', 'Already Approved', 'Already done.')
    assert 'href="/app/venue-create-gigs.html"' in html
    assert "View Calendar" in html


def test_the_emailed_refusal_says_nothing_was_booked_or_cancelled():
    """The two things a venue will assume went wrong. Freeze-never-cancel
    is invisible unless the page says it."""
    src = (ROOT / "backend" / "routes" / "gigs.py").read_text()
    i = src.index("_sus_vid = venue_of_gig(db, gig_id)")
    block = src[i:i + 2600]
    assert "Nothing has been booked and nothing has been" in block
    assert "still waiting on an answer" in block
    assert "existing gigs are untouched" in block


def test_the_suspension_is_checked_before_the_confirmation_form_renders():
    """A venue that cannot approve must never be shown the form. The gate
    sits ahead of the GET prefetch-defence page, not after it."""
    src = (ROOT / "backend" / "routes" / "gigs.py").read_text()
    fn = src.index("def approve_booking(")
    gate = src.index("_sus_vid = venue_of_gig(db, gig_id)", fn)
    form = src.index('if request.method == "GET" and token:', fn)
    assert gate < form, "the gate must run before the confirmation page"


def test_the_artist_gets_a_page_too_and_it_does_not_read_like_their_fault():
    from backend.routes.gigs import _hold_simple_page
    html = _hold_simple_page(
        "This offer is on hold",
        "The venue has an unresolved payment issue on their account, so we "
        "have paused bookings for them. <strong>Nothing has been booked and "
        "you have not lost your place</strong>.",
        color="#fbbf24")
    assert "<html" in html
    assert "This offer is on hold" in html
    assert "#fbbf24" in html            # amber: paused, not a hard error
    assert "not lost your place" in html
    # Still nothing about the venue's billing arrangements. Asserted as the
    # words a leak would carry -- a bare "card" matches the page theme's own
    # `.hold-card` class, which is how this assertion first failed.
    for leak in ("declined", "Payment failed:", "expired", "insufficient",
                 "suspended"):
        assert leak not in html.lower(), leak


def test_the_artist_refusal_is_dual_mode():
    """The in-app banner reads JSON; the email link needs a page. Both, from
    one branch."""
    src = (ROOT / "backend" / "routes" / "gigs.py").read_text()
    i = src.index('if ctx_row and suspension_reason(db, ctx_row["venue_id"]):')
    block = src[i:i + 1400]
    assert "if wants_json:" in block
    assert "JSONResponse(" in block
    assert "_hold_simple_page(" in block
    assert 'color="#fbbf24"' in block


# ══ 9. the venue page's own switchTab, and the deep link that needs it ═══

def test_the_venue_switchtab_survives_being_called_without_a_button():
    """The artist page was fixed for this on 2026-11-17 after a blank page
    on a Stripe return; the venue page's own copy of the function never
    got the fix. Called with no button it cleared `active` from every tab
    and panel and THEN dereferenced `button`, so the page kept its header
    and showed no content at all — and nothing was wrong on the server, so
    nothing was in the logs.

    Asserted on the source because the ORDER is the fix: resolve the panel
    first, bail on an unknown name, find the button from the tab name, and
    only then move `active`.
    """
    src = (ROOT / "app" / "static" / "js" / "venue-create-gigs-init.js").read_text()
    # BRACE-MATCHED, not a 700-character window. The window silently
    # stopped covering the part this test is about on 2026-12-04, when
    # `switchTab` grew a `lineup` redirect at the top (the Gig Line-Up tab
    # became a section, and old `?tab=lineup` links still have to land
    # somewhere) -- `body.index` then raised `substring not found` about a
    # function that was fine. CLAUDE.md's standing rule: slice to braces,
    # never to a fixed window.
    i = src.index("function switchTab(tabName, button) {")
    _j, _d = src.index("{", i), 0
    for _k in range(_j, len(src)):
        if src[_k] == "{":
            _d += 1
        elif src[_k] == "}":
            _d -= 1
            if _d == 0:
                break
    body = src[i:_k + 1]
    resolve = body.index("getElementById(tabName + '-tab')")
    bail = body.index("if (!_content) return;")
    clear = body.index("querySelectorAll('.tab')")
    use = body.index("_btn.classList.add('active')")
    assert resolve < bail < clear < use, "the order IS the fix"
    # The `lineup` arm returns BEFORE any of that, which is its own kind
    # of safety: it never reaches the `active`-clearing at all.
    assert body.index("tabName === 'lineup'") < resolve, (
        "the lineup redirect must return before the panel work, or an old "
        "link clears every tab and then bails on a missing #lineup-tab")
    assert "button ||" in body, "the button must be optional"
    assert "if (_btn)" in body, "a missing button must not be dereferenced"
    assert "button.classList.add" not in body, "the unguarded deref is back"


def test_the_venue_page_honours_the_tab_deep_link():
    """`?tab=payments` is what the emailed refusal promises. Without this
    the venue lands on the Calendar and the link looks broken."""
    src = (ROOT / "app" / "static" / "js" / "venue-create-gigs-init.js").read_text()
    assert "params.get('tab')" in src
    assert "switchTab(_tabParam)" in src
    # And an explicit deep link must beat the unread-activity auto-switch,
    # or Payments opens and is immediately yanked to Activity.
    assert "window._activityAutoSwitchDone = Boolean(_tabParam);" in src
    assert "window._activityAutoSwitchDone = false;" not in src


def test_the_emailed_cta_target_is_a_link_the_page_can_follow():
    """A `#payments` fragment would have been inert: the venue page has no
    hash handling, only `?tab=`. Pin the pair together so a change to
    either one fails here."""
    gigs_src = (ROOT / "backend" / "routes" / "gigs.py").read_text()
    # Just the cta_href expression. A wider slice picks up the comment that
    # explains why `#payments` was rejected, which is how this first failed.
    i = gigs_src.index("cta_href=(")
    cta = gigs_src[i:gigs_src.index("cta_label=", i)]
    assert "tab=payments" in cta
    assert "#payments" not in cta
    assert "venue_id=" in cta, "the page errors out without venue_id"
    js = (ROOT / "app" / "static" / "js" / "venue-create-gigs-init.js").read_text()
    assert "params.get('tab')" in js, "the CTA promises a feature the page lacks"


def test_the_series_gate_is_on_accept_only_so_declining_stays_open():
    """`post_series_hold_response` handles both actions, so the GATED /
    UNGATED lists above cannot tell them apart — the gate has to be inside
    the accept branch, and that is what this asserts.

    Declining is never blocked anywhere in this codebase. An artist must
    always be able to say no, and an offer they cannot answer either way
    sits in the venue's queue forever.
    """
    src = (ROOT / "backend" / "routes" / "gigs.py").read_text()
    fn = src.index("def post_series_hold_response(")
    gate = src.index("block_if_suspended(db, _v", fn)
    branch = src.index('if action == "accept":', fn)
    responder = src.index("result = respond_to_series_hold_offer(", fn)
    assert branch < gate < responder, (
        "the gate must sit inside the accept branch, before the responder")
    # Indented deeper than the branch, i.e. actually inside it.
    line = src[src.rindex("\n", 0, gate) + 1:gate]
    assert line == "        ", f"gate is not inside the branch: {line!r}"
    # And it refuses as an artist: the venue's billing is not their business.
    assert 'audience="artist"' in src[gate:gate + 120]


def test_the_token_path_is_what_chooses_the_page_over_json():
    """Two callers, two shapes, and `token` is the discriminator.

    Mutation escape: with `if token:` forced false the whole suite still
    passed, because the page tests call `_styled_page` directly and the
    ordering test only checks where the gate sits. Nothing asserted that
    the ENDPOINT picks the page when the caller arrived from an email.

    A structural assertion rather than an HTTP one on purpose: there is no
    HTTP-level harness in this suite that can be stood up without
    `backend.main` running `ensure_database()` against the real database at
    import, and a presentation detail is not worth that risk.
    """
    src = (ROOT / "backend" / "routes" / "gigs.py").read_text()
    i = src.index("_sus_vid = venue_of_gig(db, gig_id)")
    block = src[i:src.index("# Prefetch defense", i)]

    # The emailed caller gets a page...
    tok = block.index("if token:")
    page = block.index("HTMLResponse(_styled_page(", tok)
    # To the end of the branch, not a fixed window: the explanatory comment
    # inside the call is longer than the window I first guessed at.
    assert "status_code=403" in block[page:], "the page must still be a 403"

    # ...and the in-app caller gets the JSON its `detail` reader expects,
    # AFTER the token branch, so one cannot shadow the other.
    raise_at = block.index("raise HTTPException(")
    assert tok < page < raise_at, (
        "the token branch must come first and return the page")
    assert "403," in block[raise_at:raise_at + 60]


def test_the_artist_page_title_comes_from_the_endpoint_not_just_the_helper():
    """Mutation escape, same shape as the one above: the helper test passed
    its own friendly title in, so swapping the endpoint's title back to the
    blunt "Could not book" changed nothing that was asserted."""
    src = (ROOT / "backend" / "routes" / "gigs.py").read_text()
    i = src.index('if ctx_row and suspension_reason(db, ctx_row["venue_id"]):')
    block = src[i:i + 1400]
    assert '"This offer is on hold"' in block, (
        "the endpoint must pass the paused-not-gone title")
    assert '"Could not book"' not in block
    # Paused, not lost -- the artist has done nothing wrong.
    assert "not lost your place" in block
    assert "Nothing you need to do" in block


def _code_of(fn_name, module="payout_scheduler"):
    """A function's body with its DOCSTRING REMOVED, as an AST.

    Negative source assertions in this session have been fooled FIVE times
    by the comment that explains the choice: a docstring saying "we no
    longer use `date('now')`" matches a test asserting `date('now')` is
    absent. The explanation of a decision is not the decision. Every
    source-level assertion in this file goes through here.
    """
    import ast as _a

    # `module` may be a nested path like "routes/admin".
    tree = _a.parse((ROOT / "backend" / f"{module}.py").read_text())
    fn = next(n for n in _a.walk(tree)
              if isinstance(n, _a.FunctionDef) and n.name == fn_name)
    body = list(fn.body)
    if body and isinstance(body[0], _a.Expr) and isinstance(
            getattr(body[0], "value", None), _a.Constant) and isinstance(
            body[0].value.value, str):
        body = body[1:]
    assert body, f"{fn_name} is nothing but a docstring"
    return _a.Module(body=body, type_ignores=[])


def _strings_in(fn_name, module="payout_scheduler"):
    import ast as _a
    return " ".join(n.value for n in _a.walk(_code_of(fn_name, module))
                    if isinstance(n, _a.Constant) and isinstance(n.value, str))


# ══ 10. which clock decides that a date is still "upcoming" ══════════════
#
# Found by the 2026-11-19 line-by-line re-read. `_warn_artists_on_upcoming_gigs`
# selected `date(g.date) > date('now')`. `gigs.date` is venue-local naive;
# SQLite's `date('now')` is UTC, which is 5-8 hours AHEAD of every US
# venue. So from about 4pm Pacific the UTC date has already rolled over,
# and the filter dropped the gigs dated TOMORROW local -- the act playing
# soonest, the one the whole warning exists for.
#
# Charges process at 5pm venue-local, so a real suspension lands squarely
# inside that window. This was not a corner case; it was most of them.


def test_platform_today_never_answers_in_utc():
    """Pinned at all 24 hours, because the bug it guards is an
    8-hour-a-night one that a daytime suite run would never see.

    This is the lesson from the `date.today()` tests that failed only
    between 5pm and 1am Pacific: a time-dependent assertion must inject
    the time, not hope for it.
    """
    import datetime as dtm
    from zoneinfo import ZoneInfo

    import backend.payout_scheduler as ps

    la = ZoneInfo("America/Los_Angeles")
    disagreed = 0
    for hour in range(24):
        now = dtm.datetime(2026, 11, 19, hour, 30, tzinfo=dtm.timezone.utc)
        got = ps.platform_today(la, now=now)
        want = now.astimezone(la).strftime("%Y-%m-%d")
        assert got == want, f"{hour:02d}:30 UTC -> {got}, wanted {want}"
        if want != now.strftime("%Y-%m-%d"):
            disagreed += 1
    # 00:00-07:59 UTC is 16:00-23:59 Pacific the day before: eight hours a
    # night where the UTC answer is simply the wrong day.
    assert disagreed == 8, disagreed


def test_platform_today_treats_a_naive_now_as_utc():
    """The scheduler stores naive UTC everywhere (`utcnow_naive`), so a
    naive datetime arriving here is UTC, not local. Reading it as local
    would re-introduce the same off-by-a-day in the opposite direction."""
    import datetime as dtm
    from zoneinfo import ZoneInfo

    import backend.payout_scheduler as ps

    naive = dtm.datetime(2026, 11, 19, 3, 0)
    assert ps.platform_today(ZoneInfo("America/Los_Angeles"),
                             now=naive) == "2026-11-18"


def test_tomorrows_gig_is_warned_about_on_the_platform_clock(fresh, db,
                                                             monkeypatch):
    """The regression test proper, and it discriminates at every hour.

    `platform_today` is pinned to a fixed day and the gig is seeded one day
    after it. That date is in the PAST by the real UTC clock, so the old
    `date(g.date) > date('now')` filter excludes it outright while the
    corrected filter includes it. No wall-clock luck either way.
    """
    import backend.db as bdb
    import backend.payout_scheduler as ps

    monkeypatch.setattr(bdb, "SessionLocal", fresh["Session"])
    monkeypatch.setattr(ps, "_get_smtp_settings", lambda conn: {"username": "x"})
    monkeypatch.setattr(ps, "_send_html_email", lambda *a, **k: None)
    monkeypatch.setattr(ps, "venue_today",
                        lambda conn, venue_id, tz=None: "2026-01-01")

    _seed_fixed_date(fresh["path"], 8695, "2026-01-02", artist_id=8951)
    _seed_fixed_date(fresh["path"], 8696, "2025-12-31", artist_id=8952)
    db.rollback()
    conn = _raw(fresh["path"])
    try:
        ps._warn_artists_on_upcoming_gigs(conn, 8902)
        gids = [g["gig_id"] for g in conn.execute(
            "SELECT DISTINCT gig_id FROM notifications "
            "WHERE notification_type = 'venue_suspended_upcoming'").fetchall()]
    finally:
        conn.close()
    assert 8695 in gids, (
        "the day after the platform's today is upcoming; the UTC clock "
        "called it the past")
    assert 8696 not in gids, (
        "the day before is still the past -- the comparison must be live, "
        "not merely present")


def test_the_artists_warning_says_it_is_the_artists(fresh, db, monkeypatch):
    """The row has to carry its audience, or it lands on both pages.

    This sentence is written to the act -- *"you have a booking there"* --
    and `notifications` is keyed on `user_id`, so the one human who owns
    this venue and some act read it on the venue's page too, where "you"
    is the suspended venue itself.

    It went unstamped two days longer than the rest because the helper was
    imported here as `_cnw`, and the sweep in
    `tests/test_every_notification_knows_its_side.py` matched the literal
    name. Nine money-path rows were in that blind spot. Pinned by
    BEHAVIOR as well as by that sweep, because a source scan for an
    argument name cannot tell a stamp that is passed from one that is
    passed as None.
    """
    import backend.db as bdb
    import backend.payout_scheduler as ps

    monkeypatch.setattr(bdb, "SessionLocal", fresh["Session"])
    monkeypatch.setattr(ps, "_get_smtp_settings", lambda conn: {"username": "x"})
    monkeypatch.setattr(ps, "_send_html_email", lambda *a, **k: None)
    monkeypatch.setattr(ps, "venue_today",
                        lambda conn, venue_id, tz=None: "2026-01-01")

    _seed_fixed_date(fresh["path"], 8697, "2026-01-02", artist_id=8951)
    db.rollback()
    conn = _raw(fresh["path"])
    try:
        ps._warn_artists_on_upcoming_gigs(conn, 8902)
        rows = conn.execute(
            "SELECT entity_type, entity_id, artist_id FROM notifications "
            "WHERE notification_type = 'venue_suspended_upcoming'").fetchall()
    finally:
        conn.close()
    assert rows, "the warning wrote nothing -- re-check this test"
    for r in rows:
        assert r["entity_type"] == "artist", (
            "the act's own sentence is unstamped, so the venue that was "
            "suspended reads it as being about them: %s" % dict(r))
        assert r["entity_id"] == r["artist_id"], dict(r)


def test_the_warning_query_does_not_ask_sqlite_for_the_time():
    """A `date('now')` anywhere in this function is the bug returning.
    Asserted on the source because the behavioral test above can only
    prove the comparison it does make, not the absence of the other one.
    """
    import ast as _ast

    sql = _strings_in("_warn_artists_on_upcoming_gigs")
    assert "SELECT g.id" in sql, "the SELECT went missing from the scan"
    assert "date('now')" not in sql, "back on the UTC clock"
    assert "date(?)" in sql, "the cutoff must be a bound parameter"
    # And it must be fed from the venue's clock.
    assert any(isinstance(n, _ast.Call) and getattr(n.func, "id", "") == "venue_today"
               for n in _ast.walk(_code_of("_warn_artists_on_upcoming_gigs"))), \
        "venue_today is not called"


def test_the_caller_hands_the_timezone_down():
    """`_handle_charge_failure` already holds the resolved `tz`. Letting
    the warning re-read it from `platform_settings` would be a second
    source of truth for the same answer inside one failure."""
    import ast as _ast

    call = next(n for n in _ast.walk(_code_of("_handle_charge_failure"))
                if isinstance(n, _ast.Call)
                and getattr(n.func, "id", "") == "_warn_artists_on_upcoming_gigs")
    assert "tz" in [k.arg for k in call.keywords], (
        "the resolved timezone must be passed down")


def test_the_cutoff_uses_the_venues_own_clock_not_the_platforms():
    """A venue three zones east of the platform must be measured in its own
    time -- the same reason the radius blast resolves its past-date guard
    per venue. `venue_today` falls back to the platform zone only when the
    venue has neither a timezone nor a recognisable state."""
    import sqlite3 as s3

    import backend.payout_scheduler as ps

    c = s3.connect(":memory:")
    c.row_factory = s3.Row
    c.execute("CREATE TABLE venues (id INTEGER PRIMARY KEY, timezone TEXT, state TEXT)")
    c.execute("INSERT INTO venues (id, timezone, state) VALUES (1, 'Pacific/Kiritimati', NULL)")
    c.execute("INSERT INTO venues (id, timezone, state) VALUES (2, NULL, 'ny')")
    c.execute("INSERT INTO venues (id, timezone, state) VALUES (3, NULL, NULL)")
    c.commit()

    from zoneinfo import ZoneInfo
    import datetime as dtm

    # 1: explicit timezone column wins.
    assert ps.venue_today(c, 1) == dtm.datetime.now(
        ZoneInfo("Pacific/Kiritimati")).strftime("%Y-%m-%d")
    # 2: derived from the state, case-insensitively, like the ORM helper.
    assert ps.venue_today(c, 2) == dtm.datetime.now(
        ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
    # 3: nothing to go on -> the zone the caller already resolved.
    far = ZoneInfo("Pacific/Kiritimati")
    assert ps.venue_today(c, 3, far) == dtm.datetime.now(far).strftime("%Y-%m-%d")
    c.close()


def test_the_venue_clock_never_writes_to_the_database():
    """`utils.get_venue_timezone_str` persists the derived zone and commits.
    Doing that here would open a write transaction inside the failure path
    and re-create the "database is locked" interleaving that silently
    swallowed the second act's warning -- the bug this suite's two-phase
    claim exists to prevent."""
    import ast as _ast

    sql = _strings_in("venue_today")
    assert "SELECT timezone" in sql, "the lookup went missing from the scan"
    for forbidden in ("UPDATE ", "INSERT ", "DELETE "):
        assert forbidden not in sql.upper(), forbidden
    assert "get_venue_timezone_str" not in _ast.dump(_code_of("venue_today")), (
        "the ORM helper commits; this path must stay read-only")
    assert "SessionLocal" not in _ast.dump(_code_of("venue_today"))


# ══ 11. the admin lift ═══════════════════════════════════════════════════
#
# 2026-11-19, the owner: *"yes add the admin button"*. Until now the only
# exit from a suspension was the venue adding a payment method, so a venue
# suspended by a decline that turned out to be ours stayed locked out until
# it re-entered a card it had already entered.
#
# The rule the endpoint exists to respect is the one in CLAUDE.md: lifting
# is lift AND re-queue, never lift alone, because `payment_failed` is
# terminal and clearing the flag by itself hands the venue its site back
# and leaves the artist unpaid for good.


def test_the_admin_lift_lifts_and_requeues_together(charges):
    from sqlalchemy import text

    from backend.services.venue_suspension import lift_suspension
    out = lift_suspension(charges, 8902, "admin lift (a@b.c)")
    charges.commit()
    assert out["lifted"] is True
    # A superset, not an exact list: other tests in this module seed their
    # own failing charges on 8902, so pinning the exact set would just be
    # pinning the order this file is written in. What matters is that BOTH
    # owed rows came back and the other venue's did not.
    assert {87101, 87102} <= set(out["requeued"]), (
        "lifting without re-queuing is the bug this is built to avoid")
    assert 87103 not in out["requeued"], "that is a different venue's charge"
    assert _status(charges, 87101)["status"] == "scheduled"
    assert _status(charges, 87102)["status"] == "scheduled"
    assert _status(charges, 87103)["status"] == "payment_failed"
    # Terminal -> scheduled, but the attempt counter rides along untouched.
    assert _status(charges, 87101)["charge_attempts"] == 3
    assert out["was_reason"], "the old reason should be reported back"
    v = charges.execute(text(
        "SELECT payment_status, payment_suspended_at, payment_suspension_reason "
        "FROM venues WHERE id = 8902")).mappings().first()
    assert v["payment_status"] == "active"
    assert v["payment_suspended_at"] is None
    assert v["payment_suspension_reason"] is None


def test_the_lift_does_not_reset_the_attempt_counter(charges):
    """A venue coming back with the same dead card is suspended again on the
    first failure, not given three fresh tries at it. The scheduler also
    builds its idempotency key from the attempt number, so a stale key is
    never reused."""
    from sqlalchemy import text

    from backend.services.venue_suspension import lift_suspension
    before = charges.execute(text(
        "SELECT charge_attempts FROM transactions WHERE id = 87101")).scalar()
    lift_suspension(charges, 8902, "admin lift")
    charges.commit()
    after = charges.execute(text(
        "SELECT charge_attempts FROM transactions WHERE id = 87101")).scalar()
    assert after == before, "charge_attempts must survive a lift untouched"


def test_the_lift_is_idempotent_on_an_already_active_venue(charges):
    """Pressing it twice, or on a venue that recovered by itself a moment
    earlier, must not raise and must not invent a second notification."""
    from sqlalchemy import text

    from backend.services.venue_suspension import lift_suspension
    first = lift_suspension(charges, 8902, "admin lift")
    charges.commit()
    second = lift_suspension(charges, 8902, "admin lift")
    charges.commit()
    assert first["lifted"] is True
    assert second["lifted"] is False, "the second press lifted nothing"
    assert second["requeued"] == [], "and had nothing left to re-queue"
    assert charges.execute(text(
        "SELECT payment_status FROM venues WHERE id = 8902")).scalar() == "active"


def test_the_note_reaches_the_transaction_notes(charges):
    """So the reason a charge was put back is readable on the row itself,
    months later, next to the decline that preceded it."""
    from sqlalchemy import text

    from backend.services.venue_suspension import lift_suspension
    lift_suspension(charges, 8902, "admin lift (boss@gigsfill.com)",
                    note="Admin lift (boss@gigsfill.com) — our bug, not theirs")
    charges.commit()
    notes = charges.execute(text(
        "SELECT notes FROM transactions WHERE id = 87101")).scalar() or ""
    assert "boss@gigsfill.com" in notes
    assert "our bug, not theirs" in notes


def test_reinstate_for_payment_method_still_routes_through_the_lift():
    """The card and ACH paths must not grow their own copy of "lifting".
    A second implementation is how one of them ends up lifting the flag
    without re-queuing -- the exact half-fix this module exists to stop."""
    import ast as _ast

    tree = _ast.parse((ROOT / "backend" / "services"
                       / "venue_suspension.py").read_text())
    fn = next(n for n in _ast.walk(tree)
              if isinstance(n, _ast.FunctionDef)
              and n.name == "reinstate_for_payment_method")
    body = [n for n in fn.body
            if not (isinstance(n, _ast.Expr)
                    and isinstance(getattr(n, "value", None), _ast.Constant))]
    assert len(body) == 1 and isinstance(body[0], _ast.Return), (
        "it should do nothing but delegate")
    assert any(isinstance(n, _ast.Call)
               and getattr(n.func, "id", "") == "lift_suspension"
               for n in _ast.walk(body[0]))


# The two places outside `lift_suspension` that set a venue active, and the
# reason each is safe. Both are scoped by `payment_suspension_reason` so
# neither can clear a suspension caused by a FAILED CHARGE -- which is the
# only kind with an unpaid artist behind it:
#
#   billing_mode.clear_no_card_suspension  -- whitelisted to the three
#       card-ABSENCE reasons. A venue that never had a card was never
#       charged, so there is nothing to re-queue, and it only runs when
#       `card_required` has become false anyway (demo / free trial).
#   self_pay_billing                       -- `LIKE 'Self-pay%'`, so only a
#       suspension its own monthly invoice caused.
#
# `_handle_charge_failure` stores its reason as `"Payment failed: {reason}"`,
# and that prefix is what keeps it outside both filters -- including for the
# no-card charge failure, whose bare text would otherwise match the
# whitelist exactly.
_REASON_SCOPED_REACTIVATORS = {
    "services/billing_mode.py",
    "services/self_pay_billing.py",
}


def test_nothing_new_reactivates_a_venue_without_scoping_the_reason():
    """Setting `payment_status = 'active'` outside `lift_suspension` hands a
    venue its site back with its charges still terminal. The two existing
    sites are allowed because each restricts `payment_suspension_reason`;
    a third site, or either of these losing its filter, fails here."""
    found = {}
    for path in sorted((ROOT / "backend").rglob("*.py")):
        if path.name == "venue_suspension.py":
            continue
        rel = str(path.relative_to(ROOT / "backend"))
        src = path.read_text()
        for i, line in enumerate(src.splitlines(), start=1):
            # Strip comments: a line EXPLAINING that this is the only
            # reactivation site is not a reactivation site. Six separate
            # assertions in this session have been fooled by exactly that.
            bare = line.split("#")[0]
            if "payment_status = 'active'" in bare or \
               'payment_status = "active"' in bare:
                found.setdefault(rel, []).append(i)

    assert set(found) == _REASON_SCOPED_REACTIVATORS, (
        f"unexpected reactivation site(s): {sorted(set(found) - _REASON_SCOPED_REACTIVATORS)}; "
        f"missing: {sorted(_REASON_SCOPED_REACTIVATORS - set(found))}")

    # ...and each must still constrain which suspension it may clear.
    for rel in found:
        src = (ROOT / "backend" / rel).read_text()
        i = src.index("payment_status = 'active'")
        stmt = src[i:i + 700]
        assert "payment_suspension_reason" in stmt, (
            f"{rel} reactivates a venue without scoping the reason, so it "
            f"can now clear a failed-charge suspension and leave the artist "
            f"unpaid")
        assert ("LIKE" in stmt or "IN (" in stmt), (
            f"{rel} mentions the reason but does not restrict on it")


def test_the_failed_charge_reason_cannot_match_the_no_card_whitelist():
    """The behavioral half of the test above, and the part that is easy to
    get wrong: the scheduler calls `_handle_charge_failure` with the literal
    reason "No payment card on file", which IS in
    `NO_CARD_SUSPENSION_REASONS`. It is only the stored `"Payment failed: "`
    prefix that keeps a real charge failure out of the no-card filter. Drop
    the prefix and `clear_no_card_suspension` starts lifting suspensions
    that have unpaid artists behind them."""
    from backend.services.billing_mode import NO_CARD_SUSPENSION_REASONS

    src = (ROOT / "backend" / "payout_scheduler.py").read_text()
    assert 'f"Payment failed: {reason}"' in src, (
        "the stored reason must stay prefixed")
    for bare in NO_CARD_SUSPENSION_REASONS:
        assert f"Payment failed: {bare}" not in NO_CARD_SUSPENSION_REASONS


# ── the endpoint around it ───────────────────────────────────────────────

def test_the_lift_endpoint_is_admin_gated():
    """The whole point of the button is that only an admin may press it.
    A venue that could lift its own suspension would make the gate
    decorative again."""
    from backend.routes.admin import check_admin, router
    route = next(r for r in router.routes
                 if getattr(r, "path", "")
                 == "/api/admin/venues/{venue_id}/lift-suspension")
    assert "POST" in route.methods, "lifting is a state change, not a GET"
    assert any(d.call is check_admin for d in route.dependant.dependencies), (
        "not admin-gated")


def test_the_requeue_endpoint_is_admin_gated_too():
    """Its sibling, asserted here because the two are easy to add in a
    pair and gate only one."""
    from backend.routes.admin import check_admin, router
    route = next(r for r in router.routes
                 if getattr(r, "path", "")
                 == "/api/admin/venues/{venue_id}/requeue-failed-charges")
    assert "POST" in route.methods
    assert any(d.call is check_admin for d in route.dependant.dependencies)


class _FakeRequest:
    client = None
    headers = {}


def test_the_endpoint_reports_whether_the_venue_can_actually_pay(charges):
    """`payment_method_on_file` is the one thing the admin cannot see from
    the row they just cleared, and the case that matters: a lifted venue
    with no card walks away able to book artists it cannot be charged for.
    """
    from types import SimpleNamespace

    from backend.routes.admin import lift_venue_suspension
    out = lift_venue_suspension(
        8902, _FakeRequest(), {"reason": "our bug"},
        admin=SimpleNamespace(id=8807, email="boss@gigsfill.com"), db=charges)
    assert out["ok"] is True
    assert out["lifted"] is True
    assert out["already_active"] is False
    assert out["requeued"] >= 2
    assert out["payment_method_on_file"] is False, (
        "this seeded venue has no payment method, and the endpoint must say so")
    assert "declined" in (out["was_reason"] or "")


def test_the_endpoint_404s_on_a_venue_that_is_not_there(charges):
    from types import SimpleNamespace

    import pytest as _pt
    from fastapi import HTTPException

    from backend.routes.admin import lift_venue_suspension
    with _pt.raises(HTTPException) as e:
        lift_venue_suspension(
            999777, _FakeRequest(), {},
            admin=SimpleNamespace(id=8807, email="a@b.c"), db=charges)
    assert e.value.status_code == 404


def test_the_endpoint_tells_the_venue_and_warns_about_the_missing_card(charges):
    """The venue's own feed, because a reactivation only the admin can see
    leaves the venue staring at a site that silently started working."""
    from types import SimpleNamespace

    from sqlalchemy import text

    from backend.routes.admin import lift_venue_suspension
    lift_venue_suspension(
        8902, _FakeRequest(), {"reason": "our bug, not yours"},
        admin=SimpleNamespace(id=8807, email="boss@gigsfill.com"), db=charges)
    rows = charges.execute(text(
        "SELECT user_id, title, message FROM notifications "
        "WHERE notification_type = 'venue_payment_reactivated'")).mappings().all()
    assert [r["user_id"] for r in rows] == [8802], "the venue's owner, nobody else"
    msg = rows[0]["message"]
    assert "our bug, not yours" in msg
    assert "re-queued" in msg
    assert "no payment method on file" in msg, (
        "the one warning that must survive a lift without a card")


def test_an_already_active_venue_is_reported_not_announced(charges):
    """Pressing Lift on a venue that recovered a moment earlier must say so
    plainly and must NOT tell the venue it was just reactivated."""
    from types import SimpleNamespace

    from sqlalchemy import text

    from backend.routes.admin import lift_venue_suspension
    admin = SimpleNamespace(id=8807, email="boss@gigsfill.com")
    lift_venue_suspension(8902, _FakeRequest(), {}, admin=admin, db=charges)
    before = charges.execute(text(
        "SELECT COUNT(*) FROM notifications "
        "WHERE notification_type = 'venue_payment_reactivated'")).scalar()
    out = lift_venue_suspension(8902, _FakeRequest(), {}, admin=admin, db=charges)
    after = charges.execute(text(
        "SELECT COUNT(*) FROM notifications "
        "WHERE notification_type = 'venue_payment_reactivated'")).scalar()
    assert out["lifted"] is False
    assert out["already_active"] is True
    assert after == before, "the second press announced a reactivation twice"


# ── the button ───────────────────────────────────────────────────────────

def _flags_js():
    return (ROOT / "app" / "static" / "js" / "admin-flags.js").read_text()


def _flags_code():
    """admin-flags.js with comments stripped. The seventh time in this
    session that a negative assertion would otherwise have matched the
    comment explaining the choice."""
    import re as _re
    src = _flags_js()
    src = _re.sub(r"/\*.*?\*/", "", src, flags=_re.S)
    return "\n".join(l.split("//")[0] for l in src.splitlines())


def test_the_lift_button_exists_and_calls_the_right_endpoint():
    code = _flags_code()
    assert "payFlagsLiftBtn" in code
    assert "/lift-suspension" in code
    assert "method: 'POST'" in code


def test_the_lift_button_is_only_offered_on_a_suspended_row():
    """A RETRYING venue has nothing to lift, and offering the button there
    would imply the retry is a punishment rather than the normal path."""
    code = _flags_code()
    i = code.index("payFlagsLiftBtn")
    # The button is inside a `${suspended ? ... : ''}` arm.
    before = code[max(0, i - 400):i]
    assert "${suspended ?" in before, (
        "the Lift button must be conditional on the row being suspended")


def test_the_button_warns_when_there_is_no_card_on_file():
    """The case where lifting hands a venue the ability to book artists it
    cannot be charged for. The admin has to be told before they press it,
    not after."""
    code = _flags_code()
    assert "data-haspm" in code, "the row must carry whether a card exists"
    assert "NO PAYMENT METHOD ON FILE" in code
    # And the server's answer is what the result line reports, not the
    # stale value the row was rendered with.
    assert "j.payment_method_on_file" in code


def test_the_button_says_it_requeues_as_well_as_lifts():
    """An admin who believes this only un-hides the venue will not realise
    it also puts money back in front of the scheduler."""
    code = _flags_code()
    i = code.index("payFlagsLiftBtn")
    block = code[i:i + 2600]
    assert "re-queues" in block or "re-queue" in block
    assert "does not reset" in block, (
        "the attempt counter behavior is the surprising part and belongs "
        "in the confirmation")


def test_the_cancel_path_does_nothing():
    """`window.prompt` returns null on Cancel and '' on an empty OK. Testing
    truthiness instead of `=== null` would make Cancel-with-no-note fire
    the lift anyway."""
    code = _flags_code()
    i = code.index("payFlagsLiftBtn")
    block = code[i:i + 2600]
    assert "=== null" in block, (
        "Cancel must be distinguished from an empty note")


def test_admin_flags_js_is_cache_busted_past_the_build_without_the_button():
    import re as _re
    html = (ROOT / "app" / "admin.html").read_text()
    m = _re.search(r"admin-flags\.js\?v=(\d+)", html)
    assert m, "admin-flags.js must carry a cache-buster"
    assert int(m.group(1)) >= 5, (
        f"v={m.group(1)} is the build without the Lift button; a fix nobody "
        f"receives is not a fix")


# ── the Venue Flags count is on the venue's clock too ────────────────────

def test_the_upcoming_dates_count_is_not_on_the_utc_clock():
    """The count sits directly beneath a tooltip saying freeze-never-cancel
    and that those artists have been warned. It was reading
    `date(g.date) > date('now')` -- the same UTC comparison that made the
    warning itself miss tomorrow's gig -- so the number and the claim could
    disagree in exactly the window where it mattered."""
    sql = _strings_in("list_payment_flagged_venues", module="routes/admin")
    assert "COUNT(DISTINCT g.id)" in sql, "scanned the wrong function"
    assert "date('now')" not in sql, "back on the UTC clock"
    assert "date(:today)" in sql, "the cutoff must be a bound parameter"


def test_the_flags_query_selects_what_the_clock_needs():
    """`venue_zone_name` reads `timezone` then falls back to `state`. The
    SELECT has to carry both, or every venue silently lands on the
    platform default and the fix above does nothing."""
    sql = _strings_in("list_payment_flagged_venues", module="routes/admin")
    assert "v.timezone" in sql
    assert "v.state" in sql


def test_the_zone_resolution_rule_lives_in_exactly_one_place():
    """Two readers -- a SQLAlchemy session and a raw sqlite connection --
    but one rule. A local copy of a resolution order is correct exactly
    until the real one is tightened, which is the lesson from
    `flyers.check_venue_access`."""
    import ast as _ast

    for module, fn in (("payout_scheduler", "venue_today"),
                       ("routes/admin", "list_payment_flagged_venues")):
        code = _code_of(fn, module=module)
        assert any(isinstance(n, _ast.Call)
                   and getattr(n.func, "id", "") == "venue_zone_name"
                   for n in _ast.walk(code)), f"{module}.{fn} rolls its own"
        # And neither reimplements the state lookup inline.
        assert "US_STATE_TIMEZONES" not in _ast.dump(code), (
            f"{module}.{fn} has its own copy of the state map")


# ══ 12. every word of this goes out of a template ════════════════════════
#
# 2026-11-19, the owner: *"all communications to users should be in email
# templates so I can always see what is going out to all the users of
# gigsfill."*
#
# The payment-failure conversation was the exception, and the worst one to
# have: five f-strings buried in a scheduler, deciding whether an artist
# gets paid and whether a venue keeps trading, and admin could read none of
# them. They are templates now. These tests hold that open two ways --
# every sender renders a template, and no sender may go back to an inline
# body.

_PAYMENT_TROUBLE_TEMPLATES = (
    "venue_charge_failed_retry",
    "venue_suspended_payment",
    "artist_venue_charge_failed",
    "artist_venue_suspended_upcoming",
    "artist_payout_onboarding_required",
)

# `_send_admin_alert` mails the operator -- the person reading
# email_templates.py -- so it is deliberately not templated, and it is the
# one sender allowed an inline body.
_INLINE_BODY_ALLOWED = {"_send_admin_alert"}


@pytest.fixture
def _outbox(fresh, db, monkeypatch):
    """A raw connection on the seeded db, with the transport intercepted."""
    import backend.payout_scheduler as ps

    mails = []
    monkeypatch.setattr(ps, "_get_smtp_settings", lambda conn: {"username": "x"})
    # `**_kw`: the real `_send_html_email` grows keywords -- it gained
    # `template_key` on 2026-12-28 -- and a fixed-arity stub turns every
    # such addition into a red suite that says nothing about the code.
    monkeypatch.setattr(ps, "_send_html_email",
                        lambda s, to, subj, body, **_kw: mails.append(
                            {"to": to, "subject": subj, "body": body}))
    monkeypatch.setattr(ps, "_pref_enabled", lambda *a, **k: True)
    db.rollback()
    conn = _raw(fresh["path"])
    yield {"conn": conn, "mails": mails, "ps": ps, "path": fresh["path"]}
    conn.close()


def test_all_five_are_in_the_file_admin_reads():
    from backend.email_templates import TEMPLATES
    missing = [k for k in _PAYMENT_TROUBLE_TEMPLATES if k not in TEMPLATES]
    assert not missing, f"not editable in the admin UI: {missing}"


def test_the_admin_ui_would_list_them(db):
    """`GET /api/email-templates` merges the file over the DB rows, so a
    key that exists in neither is a template admin cannot see."""
    from sqlalchemy import text as _t
    rows = {r[0] for r in db.execute(
        _t("SELECT template_key FROM email_templates")).fetchall()}
    for key in _PAYMENT_TROUBLE_TEMPLATES:
        assert key in rows, f"{key} never reached the email_templates table"


def test_no_email_in_this_module_is_invisible_to_admin():
    """The regression that matters: someone adds a sixth email next year,
    writes it as an f-string, and it is unreadable in the admin UI again.

    The invariant is not "no inline body" -- a fallback for a missing or
    blanked template is legitimately inline, and `_render_template` and
    `_send_payout_email` both carry one. It is that every function which
    mails a USER must consult `email_templates` for what it says. A
    sender that never looks up a template has no admin-editable copy at
    all, and that is the invisible email.
    """
    import ast as _ast

    tree = _ast.parse((ROOT / "backend" / "payout_scheduler.py").read_text())
    offenders = []
    for fn in _ast.walk(tree):
        if not isinstance(fn, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
            continue
        if fn.name in _INLINE_BODY_ALLOWED:
            continue
        sends = [n for n in _ast.walk(fn)
                 if isinstance(n, _ast.Call)
                 and getattr(n.func, "id", "") == "_send_html_email"]
        if not sends:
            continue
        body = _ast.dump(fn)
        templated = ("email_templates" in body) or ("_render_template" in body)
        if not templated:
            offenders.append(f"{fn.name} (line {fn.lineno})")
    assert not offenders, (
        "these senders mail users copy admin cannot read or edit:\n  "
        + "\n  ".join(offenders))


def test_the_senders_that_mail_a_user_are_a_known_set():
    """Pins the list, so a new sender is a deliberate decision rather
    than something that slips in behind the guard above. A new entry here
    needs a template in `email_templates.py` -- or, if it really mails the
    operator rather than a user, a place in `_INLINE_BODY_ALLOWED`."""
    import ast as _ast

    expected = {
        # the payment-trouble five, templated 2026-11-19
        "_send_venue_payment_warning",
        "_send_venue_suspended_email",
        "_send_charge_failed_email",
        "_warn_artists_on_upcoming_gigs",
        "_transfer_to_artists",
        # templated before that, each with an inline fallback
        "_send_payout_email",
        "_send_transfer_failed_emails",
        # `_send_venue_ach_processing_email` was here. Removed
        # 2026-11-21: the owner wanted only the settlement email
        # ("venue got two emails, only need the final payment
        # processed one"). What is left of it,
        # `_record_ach_processing_activity`, writes an Activity
        # Center row and mails nobody -- so it does not belong in
        # this list, which is the set of senders that mail a USER.
        "_notify_artists_payout_pending",
        "_send_venue_charged_email",
        # 2026-11-20: the forgotten-draft reminder. Not money, but it
        # lives here because every helper it needs does -- the templated
        # `_render_template`, `_claim_once`'s atomic claim, `venue_today`
        # and `_get_entity_emails`' session-free recipient read. Precedent:
        # `_warn_artists_on_upcoming_gigs` above is not money either.
        # Template key: `venue_unpublished_drafts`.
        "remind_unpublished_drafts",
        # 2026-12-23: the PRO license expiry reminder, added beside the
        # licenses a venue can now add for itself. Same precedent as the
        # draft reminder above -- not money, but every helper it needs
        # lives here: `_render_template`, `venue_today`, and
        # `_get_entity_emails`' session-free recipient read. Its rate limit
        # is its own claim table rather than `_claim_once`, which needs an
        # anchor gig and a license has none.
        # Template key: `venue_pro_license_expiring`.
        "remind_expiring_pro_licenses",
        # mails the operator, not a user
        "_send_admin_alert",
    }
    found = set()
    for fn in _ast.walk(_ast.parse(
            (ROOT / "backend" / "payout_scheduler.py").read_text())):
        if isinstance(fn, (_ast.FunctionDef, _ast.AsyncFunctionDef)) and any(
                isinstance(n, _ast.Call)
                and getattr(n.func, "id", "") == "_send_html_email"
                for n in _ast.walk(fn)):
            found.add(fn.name)
    assert found == expected, (
        f"new senders: {sorted(found - expected)}; "
        f"gone: {sorted(expected - found)}")


def test_every_sender_names_the_template_it_uses():
    """Each templated sender must call `_render_template` with a literal key, so
    the key can be grepped from the sender and read in the admin UI."""
    import ast as _ast

    tree = _ast.parse((ROOT / "backend" / "payout_scheduler.py").read_text())
    keys = set()
    for node in _ast.walk(tree):
        if (isinstance(node, _ast.Call)
                and getattr(node.func, "id", "") == "_render_template"):
            assert isinstance(node.args[1], _ast.Constant), (
                f"line {node.lineno}: template key is not a literal")
            keys.add(node.args[1].value)
    for key in _PAYMENT_TROUBLE_TEMPLATES:
        assert key in keys, f"{key} is defined but nothing sends it"


def test_the_venue_retry_warning_renders_from_the_template(_outbox, fresh):
    _seed_failing_gig(fresh["path"], 8660, 86600)
    conn, ps = _outbox["conn"], _outbox["ps"]
    txn = conn.execute("SELECT * FROM transactions WHERE id = 86600").fetchone()
    ps._send_venue_payment_warning(conn, txn, 8902, 1)
    sent = _mails_for(_outbox["mails"], "venue_charge_failed_retry")
    assert sent, "the venue was told nothing"
    m = sent[0]
    assert m["to"] == "susp@susp.test"
    # The figure the old hardcoded body never named.
    assert "385.00" in m["body"]
    assert "Attempt 1 of 3" in m["body"]
    assert "retry tomorrow" in m["body"]
    assert "Bounced Room" in m["body"]


def test_the_retry_warning_never_claims_to_be_the_last_one(_outbox, fresh):
    """It is only ever sent from the non-final branch. The hardcoded body
    carried "This was the final attempt" and "Your venue has been
    suspended" behind a `remaining > 0` conditional that could not be
    false -- two wordings admin could edit and never send."""
    from backend.email_templates import TEMPLATES

    t = TEMPLATES["venue_charge_failed_retry"]
    whole = t["subject"] + t["body"]
    assert "final attempt" not in whole.lower()
    assert "has been suspended" not in whole.lower()
    # But it must still say what happens if the retries run out.
    assert "suspended" in whole.lower()


def test_the_venue_suspension_email_renders_from_the_template(_outbox):
    conn, ps = _outbox["conn"], _outbox["ps"]
    ps._send_venue_suspended_email(conn, 8902, "Your card was declined.")
    sent = _mails_for(_outbox["mails"], "venue_suspended_payment")
    assert sent
    body = sent[0]["body"]
    assert "Bounced Room" in body
    assert "Your card was declined." in body
    # freeze-never-cancel, stated to the venue
    assert "not cancelled" in body
    assert "cannot post new gigs" in body
    assert "Cancelling and messaging stay available" in body


def test_the_artist_emails_render_from_their_templates(suspending, fresh):
    """Both artist-facing halves of one suspension, through the real
    `_handle_charge_failure`."""
    _seed_failing_gig(fresh["path"], 8661, 86601)
    _seed_future(fresh["path"], 8662)
    import sqlite3 as s3
    c = s3.connect(fresh["path"], timeout=20)
    c.execute("""INSERT OR REPLACE INTO transactions
                 (id, gig_id, artist_id, transaction_type, status,
                  amount_cents, venue_charge_cents, artist_payout_cents,
                  commission_cents, parent_transaction_id)
                 VALUES (86992, 8661, 8951, 'artist_payout', 'scheduled',
                         20000, 0, 20000, 0, 86601)""")
    c.commit()
    c.close()
    suspending(8661, 86601)

    owed = _mails_for(suspending.mails, "artist_venue_charge_failed")
    assert owed, "the act that played was told nothing"
    assert "$200.00" in owed[0]["body"]
    assert "reach out to the venue directly" in owed[0]["body"]

    ahead = _mails_for(suspending.mails, "artist_venue_suspended_upcoming")
    assert ahead, "the act holding a future date was told nothing"
    assert "has not been cancelled" in ahead[0]["body"]
    assert "without penalty" in ahead[0]["body"]


def test_the_owed_figure_is_a_number_not_markup(suspending, fresh):
    """`_owed` used to be built as " of <strong>$25.00</strong>" and
    spliced into a sentence. The template puts it in its own money row, so
    the sender must hand over a plain figure -- markup there would be
    escaped into view or would break the row."""
    import ast as _ast

    code = _code_of("_send_charge_failed_email")
    for node in _ast.walk(code):
        if isinstance(node, _ast.JoinedStr):
            txt = "".join(v.value for v in node.values
                          if isinstance(v, _ast.Constant))
            if "strong" in txt:
                raise AssertionError(
                    "_send_charge_failed_email still builds markup into a "
                    "value it passes to a template")


def test_a_missing_payout_row_hides_the_money_line(_outbox, fresh):
    """A legacy transaction with no `artist_payout` child leaves
    `owed_amount` blank. The row must disappear, not print a bare "$"."""
    from backend.email_templates import TEMPLATES

    body = TEMPLATES["artist_venue_charge_failed"]["body"]
    assert "{{#owed_amount}}" in body and "{{/owed_amount}}" in body
    # And the section really does wrap the row, not just sit near it.
    inner = body.split("{{#owed_amount}}", 1)[1].split("{{/owed_amount}}", 1)[0]
    assert "Your Payout" in inner
    assert inner.count("<tr") == inner.count("</tr>") == 1


# What each helper a sender spreads into its variables dict contributes.
# `**` is invisible to a literal-key scan, and a template variable that
# arrives that way is still supplied -- so the scan has to know.
_SPREAD_KEYS = {
    # `repertoire` joined it on 2026-11-19, when the Repertoire row was
    # added to every template that names a lineup. This list is what
    # tells the placeholder guard below that a `**`-spread supplies the
    # variable, so it has to follow the function.
    "email_lineup_vars": {"artist_type", "band_formats", "repertoire"},
}


def _keys_of(dict_node):
    """The variable names a dict literal supplies, `**spreads` included."""
    import ast as _ast

    out = set()
    for k, v in zip(dict_node.keys, dict_node.values):
        if isinstance(k, _ast.Constant):
            out.add(k.value)
        elif k is None:                       # a ** spread
            fn = v.func if isinstance(v, _ast.Call) else None
            name = getattr(fn, "attr", None) or getattr(fn, "id", None)
            assert name in _SPREAD_KEYS, (
                f"unknown ** spread of {name!r} in a template variables "
                f"dict -- add what it supplies to _SPREAD_KEYS")
            out |= _SPREAD_KEYS[name]
    return out


@pytest.mark.parametrize("key", _PAYMENT_TROUBLE_TEMPLATES)
def test_nothing_renders_a_leftover_placeholder(key, fresh):
    """A variable the template declares and the sender does not pass goes
    out to the recipient as the literal text `{{venue_name}}`. So every
    variable each template declares must be in the dict its sender
    builds."""
    import ast as _ast
    import re

    from backend.email_templates import TEMPLATES

    declared = set(re.findall(r"\{\{#?/?(\w+)\}\}",
                              TEMPLATES[key]["subject"] + TEMPLATES[key]["body"]))
    # The dict literal passed to `_render_template` alongside this key.
    tree = _ast.parse((ROOT / "backend" / "payout_scheduler.py").read_text())
    supplied = None
    for node in _ast.walk(tree):
        if (isinstance(node, _ast.Call)
                and getattr(node.func, "id", "") == "_render_template"
                and isinstance(node.args[1], _ast.Constant)
                and node.args[1].value == key):
            var_node = node.args[2]
            if isinstance(var_node, _ast.Dict):
                supplied = _keys_of(var_node)
            else:
                # A name: resolve the nearest assignment of that dict.
                target = var_node.id
                fn = next(f for f in _ast.walk(tree)
                          if isinstance(f, (_ast.FunctionDef, _ast.AsyncFunctionDef))
                          and any(n is node for n in _ast.walk(f)))
                for a in _ast.walk(fn):
                    if (isinstance(a, _ast.Assign)
                            and any(getattr(t, "id", "") == target for t in a.targets)
                            and isinstance(a.value, _ast.Dict)):
                        supplied = _keys_of(a.value)
            break
    assert supplied is not None, f"no _render_template call found for {key}"
    assert not (declared - supplied), (
        f"{key} would mail these as literal text: "
        f"{sorted(declared - supplied)}")


@pytest.mark.parametrize("key", _PAYMENT_TROUBLE_TEMPLATES)
def test_the_fallback_declares_the_same_variables(key):
    """The fallback renders through `_render_vars` with the same dict, so
    a variable it uses and the template does not is fine -- but one the
    template supplies and the fallback spells differently mails a
    placeholder on a fresh database, before the templates are populated.
    """
    import ast as _ast
    import re

    tree = _ast.parse((ROOT / "backend" / "payout_scheduler.py").read_text())
    for node in _ast.walk(tree):
        if (isinstance(node, _ast.Call)
                and getattr(node.func, "id", "") == "_render_template"
                and isinstance(node.args[1], _ast.Constant)
                and node.args[1].value == key):
            fb = "".join(a.value for a in node.args[3:5]
                         if isinstance(a, _ast.Constant))
            used = set(re.findall(r"\{\{#?/?(\w+)\}\}", fb))
            # Whatever the fallback mentions must be a real variable name,
            # which is what a typo'd `{{venue}}` would fail on.
            tmpl_vars = set()
            var_node = node.args[2]
            if isinstance(var_node, _ast.Dict):
                tmpl_vars = _keys_of(var_node)
            if tmpl_vars:
                assert not (used - tmpl_vars), (
                    f"{key} fallback mails literal "
                    f"{sorted(used - tmpl_vars)}")
            return
    raise AssertionError(f"no _render_template call for {key}")


def test_a_blank_template_falls_back_instead_of_mailing_an_empty_page(_outbox, fresh):
    """An admin who clears a template's body must not silently turn the
    email into a blank page."""
    conn, ps = _outbox["conn"], _outbox["ps"]
    conn.execute("UPDATE email_templates SET body = '' "
                 "WHERE template_key = 'venue_suspended_payment'")
    conn.commit()
    try:
        ps._send_venue_suspended_email(conn, 8902, "Your card was declined.")
        sent = [m for m in _outbox["mails"] if m["to"] == "susp@susp.test"]
        assert sent
        body = sent[0]["body"]
        assert "Bounced Room" in body
        assert "cannot post new gigs" in body          # the fallback's own copy
        assert "{{" not in body
    finally:
        from backend.email_templates import TEMPLATES
        conn.execute("UPDATE email_templates SET body = ? "
                     "WHERE template_key = 'venue_suspended_payment'",
                     (TEMPLATES["venue_suspended_payment"]["body"],))
        conn.commit()


def test_no_rendered_email_leaks_a_placeholder(suspending, fresh):
    """The end-to-end version of the two source checks above: drive a real
    suspension and read every byte that would have been sent."""
    _seed_failing_gig(fresh["path"], 8663, 86603)
    _seed_future(fresh["path"], 8664)
    suspending(8663, 86603)
    assert suspending.mails
    for m in suspending.mails:
        for field in ("subject", "body"):
            assert "{{" not in m[field], f"{m['subject']}: {field} has {{{{"
            assert "}}" not in m[field], f"{m['subject']}: {field} has }}}}"


# ── the shell, which was being applied twice ─────────────────────────────
#
# Every template in email_templates.py opens with the full branded
# `<table role="presentation">`: logo, white card, footer. `EmailService`,
# which sends the other ~80, attaches that body with no wrapper. This
# module wrapped everything it sent in a second shell, so the five
# templates it already rendered -- transfer_failed_artist/venue,
# artist_payment_sent, venue_ach_processing,
# artist_payout_pending_settlement -- went out with two headers and two
# cards stacked on each other.

def test_every_template_in_the_file_carries_its_own_shell():
    from backend.email_templates import TEMPLATES
    from backend.payout_scheduler import _carries_its_own_shell

    bare = [k for k, t in TEMPLATES.items()
            if not _carries_its_own_shell(t["body"])]
    assert not bare, f"these would be sent unwrapped: {bare}"


def test_a_template_is_not_wrapped_a_second_time():
    """The branch in `_send_html_email` is pure, so test it as such: a
    template body is passed through, a fragment is wrapped. The
    double-wrap signature was two logos and two footers in one email."""
    import backend.payout_scheduler as ps
    from backend.email_templates import TEMPLATES

    body = TEMPLATES["venue_suspended_payment"]["body"]
    assert ps._carries_its_own_shell(body) is True
    assert ps._carries_its_own_shell("<p>Hi there,</p>") is False
    assert body.count("gigsfill-logo") == 1
    assert body.count("&copy; 2026 GigsFill") == 1


def test_the_fragment_fallbacks_still_get_the_shell():
    """The fallbacks are `<p>` fragments. If the branch above ever treats
    them as complete, they go out as unstyled bare paragraphs."""
    import ast as _ast

    from backend.payout_scheduler import _carries_its_own_shell

    tree = _ast.parse((ROOT / "backend" / "payout_scheduler.py").read_text())
    checked = 0
    for node in _ast.walk(tree):
        if (isinstance(node, _ast.Call)
                and getattr(node.func, "id", "") == "_render_template"
                and len(node.args) >= 5
                and isinstance(node.args[4], _ast.Constant)):
            assert not _carries_its_own_shell(node.args[4].value), (
                f"line {node.lineno}: fallback looks like a full template")
            checked += 1
    assert checked == len(_PAYMENT_TROUBLE_TEMPLATES)


# ══════════════════════════════════════════════════════════════════════
# 13. Phase 3 of venue-controlled booking (2026-11-20)
#
# `GATED` above parses `routes/gigs.py`, so the line-up routes need
# their own pin rather than a name in that set. Same rule applied:
# the gate belongs on the endpoint that commits the venue to paying.
# ══════════════════════════════════════════════════════════════════════

LINEUP_GATED = {
    # An accepted offer is a booking the venue is charged for, so this
    # is the same obligation `create_gig` carries.
    "post_finalize",
    # Asking an act to hold a night (2026-11-21). It sends nothing the act
    # can accept, so it is not `finalize` -- but it asks somebody to keep a
    # date free for a venue that cannot currently finalize it, and the act
    # would hear nothing more. Closer to posting a gig than to picking.
    "post_nudge",
    # Inviting one act to one slot (2026-11-21). This one is `finalize`
    # itself, for a single act: it sends a real offer the act can accept,
    # and an accepted offer is a booking the venue is charged for.
    "post_invite",
    # Asking the roster about several nights at once (2026-11-22). Same
    # obligation as `post_nudge`, multiplied: it asks a group of acts to
    # keep dates free for a venue that cannot currently finalize any of
    # them, and a batch makes that worse rather than better.
    "post_ask_dates",
}

LINEUP_UNGATED = {
    # A pick sends nothing and can be undone -- it is a note the venue
    # makes to itself. Gating it would stop a suspended venue doing the
    # planning it will finalize once it has paid, which is the same
    # reasoning that keeps cancelling and contract signing open.
    "post_pick",
    "post_unpick",
    "get_picks",
    # Reading who said they can play one date (2026-11-21). A read commits
    # the venue to nothing, and hiding its own roster behind the suspension
    # would mean a venue that pays its bill discovers it missed a month of
    # answers it was never shown. Same reasoning as `get_picks`.
    "get_gig_roster",
    # What is outstanding if this venue stops hand-booking (2026-11-23).
    # A read, and specifically a read the venue needs BEFORE it changes
    # a preference -- the same reasoning that keeps every preference
    # open while suspended. Gating it would refuse the warning and let
    # the flip go through unexplained, which is the worse of the two.
    "get_mode_flip_impact",
    # Taking an offer back, and putting a lapsed one back on the board
    # (2026-11-24). Both REMOVE an obligation rather than create one, so
    # they belong with cancelling, which CLAUDE.md keeps open on purpose:
    # a suspended venue must always be able to undo what it owes, and a
    # venue that cannot withdraw an offer it can no longer honor leaves
    # an act holding a date for nothing. `reopen_offer` sends nothing
    # either -- it returns a row to AVAILABLE, and the send is still
    # `post_finalize`, which is gated.
    "post_revoke_offer",
    "post_reopen_offer",
}


@pytest.fixture(scope="module")
def lineup_tree():
    return ast.parse(
        (ROOT / "backend" / "routes" / "venue_lineup.py").read_text())


def _lineup_fn_calls_gate(tree, name):
    """`_fn_calls_gate` for the line-up module.

    A near-copy, and the reason is in its error message: the shared one
    reports *"not in routes/gigs.py any more"*, which would send the next
    reader to the wrong file.
    """
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and node.name == name:
            for inner in ast.walk(node):
                if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name):
                    if inner.func.id in _GATE_NAMES:
                        return True
            return False
    raise AssertionError(f"{name} is not in routes/venue_lineup.py any more")


@pytest.mark.parametrize("fn", sorted(LINEUP_GATED))
def test_the_lineup_endpoint_checks_the_suspension(lineup_tree, fn):
    assert _lineup_fn_calls_gate(lineup_tree, fn), (
        f"{fn} commits the venue to paying and does not check the "
        f"suspension")


@pytest.mark.parametrize("fn", sorted(LINEUP_UNGATED))
def test_the_lineup_planning_endpoints_stay_open(lineup_tree, fn):
    assert not _lineup_fn_calls_gate(lineup_tree, fn), (
        f"{fn} sends nothing and commits nothing; gating it walls off "
        f"planning a suspended venue is allowed to do")


def test_every_lineup_route_is_accounted_for(lineup_tree):
    """The drift guard. A fifth endpoint added to that module lands in
    neither set and fails here, which is the only thing that makes the
    two lists above mean anything."""
    named = LINEUP_GATED | LINEUP_UNGATED
    found = set()
    for node in ast.walk(lineup_tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                src = ast.dump(dec)
                if "router" in src and ("api/venues" in src or "lineup" in src):
                    found.add(node.name)
    assert found, "no routes found — this test is stale"
    assert found == named, (
        f"unaccounted line-up routes: {sorted(found - named)}; "
        f"stale entries: {sorted(named - found)}")


def test_a_pick_cannot_reach_a_user(lineup_tree):
    """The owner's requirement, asserted at the layer that could break
    it: *"they shouldn't receive any confirmation until Aztec says this
    schedule is final."*

    `post_pick` and `post_unpick` must not reach a sender. Checked by
    name rather than by behavior here because the behavioral version
    lives in `tests/test_venue_lineup.py::test_picking_sends_nothing`;
    this one catches someone wiring a notification into the route
    instead of the service, where that test would not look.
    """
    senders = {"send_booking_emails", "send_cancellation_emails",
               "notify_entity", "create_notification", "_send_html_email",
               "_send_hold_offer_email", "send_next_hold_offer",
               "notify_gig_booked", "notify_gig_edited"}
    for fn in ("post_pick", "post_unpick"):
        for node in ast.walk(lineup_tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                    and node.name == fn:
                for inner in ast.walk(node):
                    if isinstance(inner, ast.Call):
                        nm = getattr(inner.func, "id", None) or \
                             getattr(inner.func, "attr", None)
                        assert nm not in senders, (
                            f"{fn} calls {nm} — picking is supposed to be "
                            f"silent")
