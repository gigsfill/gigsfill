"""One venue's broken row used to stop the whole sweep.

2026-11-18, the owner: *"yes do both, i have meeting tomorrow, want this
thing humming!"* — the first of the two.

`process_payouts_now` iterates `for txn in pending` over every venue due to
be charged, and its 300-line body had **no per-iteration handler**. Any
exception propagated to the function-level `except` at the bottom of the
function, so every remaining venue in that list was silently skipped for
the hour. The `sqlite3.Row.get` crash found the day before (known issue 42)
was an *instance* of this; fixing the `.get` closed the instance and left
the class wide open.

What the handler deliberately does not do:

  * **It does not change the transaction's status, and it does not touch
    `charge_attempts`.** The row stays at `processing`, and the
    stale-processing reaper at the top of the sweep returns anything stuck
    there for 15 minutes to `scheduled`. The idempotency key is scoped per
    (gig, txn, ATTEMPT) -- `gig_{g}_txn_{t}_charge_attempt_{n}` -- so
    leaving the counter alone is precisely what makes the retry reuse the
    key and collect Stripe's cached response. Bumping it would mint a new
    key and double-charge a card whose first PaymentIntent had in fact
    succeeded. (Corrected 2026-11-19: this used to say "deterministic per
    (gig, txn)", which omitted the attempt and would have licensed exactly
    that bump.) Reverting the status here would race a PaymentIntent
    already in flight whose outcome we cannot see.
  * **It does not catch payment failures.** A declined card is handled by
    `_handle_charge_failure` inside the body and never reaches it.
    Everything that does reach it is a defect, and is logged and alerted
    as one.
"""
import ast
import datetime as _dt
import io
import os
import pathlib
import sqlite3

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PS_SRC = (ROOT / "backend" / "payout_scheduler.py").read_text()


# ══ the shape of the loop ═════════════════════════════════════════════════

def _pending_loop():
    tree = ast.parse(PS_SRC)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "process_payouts_now")
    return next(n for n in ast.walk(fn)
                if isinstance(n, ast.For) and isinstance(n.iter, ast.Name)
                and n.iter.id == "pending")


def test_the_whole_loop_body_is_inside_one_try():
    """Not "most of it". A statement left outside the try is a statement
    that can still abort every other venue's charge."""
    loop = _pending_loop()
    assert len(loop.body) == 1, (
        "the loop body must be exactly one Try; found "
        + ", ".join(type(x).__name__ for x in loop.body))
    assert isinstance(loop.body[0], ast.Try)


def test_the_handler_isolates_and_continues():
    loop = _pending_loop()
    handlers = loop.body[0].handlers
    assert len(handlers) == 1
    h = handlers[0]
    # A bare `except:` would swallow KeyboardInterrupt and SystemExit too.
    assert isinstance(h.type, ast.Name) and h.type.id == "Exception"
    calls = [n.func.id for n in ast.walk(h)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
    assert "_isolate_txn_failure" in calls
    assert any(isinstance(n, ast.Continue) for n in ast.walk(h)), (
        "without `continue` the next venue is still processed, but the "
        "intent should be explicit")


def test_the_isolator_leaves_the_status_alone():
    """The reaper owns the recovery, because it is the only thing holding
    the deterministic idempotency key. An UPDATE here could race an
    in-flight PaymentIntent."""
    tree = ast.parse(PS_SRC)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "_isolate_txn_failure")
    src = ast.get_source_segment(PS_SRC, fn) or ""
    assert "UPDATE transactions" not in src, (
        "the isolator must not touch the row; the reaper reverts it safely")
    assert "status = 'scheduled'" not in src


def test_the_reaper_that_recovers_the_row_still_exists():
    """The isolator's whole correctness argument rests on this. If the
    reaper is ever removed, an isolated row sits at 'processing' forever,
    invisible to every later sweep."""
    assert "status = 'processing'" in PS_SRC
    assert "'-15 minutes'" in PS_SRC
    assert "[reaped from processing]" in PS_SRC
    # And the reaper must run BEFORE the loop, or a row isolated this tick
    # waits an extra full cycle.
    assert PS_SRC.index("[reaped from processing]") < PS_SRC.index("for txn in pending:")


def test_a_decline_never_reaches_the_isolator():
    """`_handle_charge_failure` is called inside the body and returns
    normally, so the isolation handler must never see a declined card. If
    it did, every decline would page an admin as a bug."""
    loop = _pending_loop()
    body_calls = [n.func.id for n in ast.walk(loop.body[0])
                  if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
    assert "_handle_charge_failure" in body_calls, (
        "declines are handled inside the try, not by the isolator")


# ══ it actually isolates ══════════════════════════════════════════════════

@pytest.fixture(scope="module")
def fresh():
    import subprocess
    import sys
    import tempfile

    tmp = tempfile.mkdtemp(prefix="gigsfill-isolate-")
    path = os.path.join(tmp, "iso.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); os.environ['GIGSFILL_DB_PATH'] = %r;"
         "from backend.db import setup_database; setup_database()" % (str(ROOT), path)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    c = sqlite3.connect(path, timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript("""
        INSERT OR IGNORE INTO users (id, first_name, last_name, email, password, is_admin)
        VALUES (7701, 'Vee', 'Nue', 'v@iso.test', 'h', 'false'),
               (7702, 'Ad', 'Min', 'a@iso.test', 'h', 'true');
        INSERT OR IGNORE INTO venues (id, user_id, venue_name, city, state)
        VALUES (7801, 7701, 'The Isolation Room', 'Austin', 'TX');
    """)
    c.commit()
    c.close()
    yield path


def _seed(path, gig_id, txn_id):
    d = (_dt.date.today() - _dt.timedelta(days=1)).isoformat()
    c = sqlite3.connect(path, timeout=30)
    c.executescript(f"""
        INSERT OR IGNORE INTO gigs (id, venue_id, date, start_time, end_time,
                                    pay, status, title, is_multi_slot)
        VALUES ({gig_id}, 7801, '{d}', '19:00', '22:00', 0, 'booked', 'Night', 1);
        DELETE FROM transactions WHERE id = {txn_id};
        INSERT INTO transactions
            (id, gig_id, artist_id, transaction_type, status, amount_cents,
             venue_charge_cents, artist_payout_cents, commission_cents)
        VALUES ({txn_id}, {gig_id}, NULL, 'venue_charge', 'scheduled',
                25000, 27500, 25000, 2500);
    """)
    c.commit()
    c.row_factory = sqlite3.Row
    return c


@pytest.fixture
def iso(fresh, monkeypatch):
    import backend.payout_scheduler as ps
    alerts = []
    monkeypatch.setattr(ps, "_get_smtp_settings", lambda conn: {"username": "x"})
    monkeypatch.setattr(ps, "_get_admin_emails", lambda conn: ["a@iso.test"])
    monkeypatch.setattr(ps, "_send_html_email",
                        lambda s, to, subj, body, **_kw: alerts.append(
                            {"to": to, "subject": subj, "body": body}))
    conns = []

    def go(gig_id, txn_id, err):
        c = _seed(fresh["path"] if isinstance(fresh, dict) else fresh, gig_id, txn_id)
        conns.append(c)
        txn = c.execute(
            "SELECT t.*, g.venue_id FROM transactions t JOIN gigs g ON g.id = t.gig_id "
            "WHERE t.id = ?", (txn_id,)).fetchone()
        ps._isolate_txn_failure(c, txn, err)
        return c

    go.alerts = alerts
    yield go
    for c in conns:
        c.close()


def test_a_defect_pages_an_admin_as_a_bug_not_a_decline(iso):
    conn = iso(7901, 79001, AttributeError("'sqlite3.Row' object has no attribute 'get'"))
    assert iso.alerts, "nobody was told"
    a = iso.alerts[-1]
    assert "BUG in the payout sweep" in a["subject"]
    assert "The Isolation Room" in a["subject"]
    body = a["body"]
    assert "#79001" in body
    assert "$275.00" in body
    assert "AttributeError" in body
    assert "has no attribute" in body
    # It must say plainly that this is not a payment problem, or it reads
    # as one and gets triaged as one.
    assert "not a declined card" in body
    assert "This is a defect" in body
    # And it must say what happens next, so nobody re-fires it by hand.
    assert "reaper" in body
    assert "scheduled" in body
    assert "TXN_ISOLATED" in body


def test_the_row_is_left_for_the_reaper(iso):
    """Not reverted here: the isolator cannot see whether a PaymentIntent
    was created before the crash."""
    conn = iso(7902, 79002, RuntimeError("boom"))
    st = conn.execute("SELECT status FROM transactions WHERE id = 79002").fetchone()["status"]
    assert st == "scheduled", (
        "the seeded status must be untouched by the isolator — it is the "
        "LOOP that sets 'processing' before the body runs")


def test_a_deterministic_defect_does_not_mail_every_hour(iso):
    """Claimed once per gig. A bug that reproduces would otherwise send the
    same alert on every sweep for as long as the row stays due."""
    conn = iso(7903, 79003, RuntimeError("same every time"))
    first = len(iso.alerts)
    txn = conn.execute(
        "SELECT t.*, g.venue_id FROM transactions t JOIN gigs g ON g.id = t.gig_id "
        "WHERE t.id = 79003").fetchone()
    import backend.payout_scheduler as ps
    ps._isolate_txn_failure(conn, txn, RuntimeError("same every time"))
    ps._isolate_txn_failure(conn, txn, RuntimeError("same every time"))
    assert len(iso.alerts) == first, "the claim should have held"


def test_it_never_raises_even_on_a_row_it_cannot_read(iso, fresh):
    """The isolator is the last line of defence. If it can throw, it
    recreates the exact problem it exists to prevent."""
    import backend.payout_scheduler as ps
    path = fresh["path"] if isinstance(fresh, dict) else fresh
    c = sqlite3.connect(path, timeout=30)
    c.row_factory = sqlite3.Row
    try:
        for bad in (None, object(), {}, []):
            ps._isolate_txn_failure(c, bad, RuntimeError("x"))   # must not raise
    finally:
        c.close()


def test_a_dead_smtp_does_not_break_the_isolation(fresh, monkeypatch):
    """SMTP being down must not turn a contained defect into an aborted
    sweep. Caught by `_send_admin_alert`'s own handler, one layer in."""
    import backend.payout_scheduler as ps
    monkeypatch.setattr(ps, "_get_smtp_settings",
                        lambda conn: (_ for _ in ()).throw(RuntimeError("no smtp")))
    path = fresh["path"] if isinstance(fresh, dict) else fresh
    c = _seed(path, 7904, 79004)
    try:
        txn = c.execute(
            "SELECT t.*, g.venue_id FROM transactions t JOIN gigs g ON g.id = t.gig_id "
            "WHERE t.id = 79004").fetchone()
        ps._isolate_txn_failure(c, txn, RuntimeError("boom"))    # must not raise
    finally:
        c.close()


def test_the_isolator_holds_even_if_the_alert_helper_itself_throws(fresh, monkeypatch):
    """The isolator's OWN outer handler, which the test above does not
    reach.

    Mutation escape: narrowing `except Exception` to `except ValueError`
    in `_isolate_txn_failure` changed nothing, because the only failure
    the suite injected was an SMTP one and `_send_admin_alert` catches
    that itself. So the test was proving the inner guard twice and the
    outer guard never. Patching the helper is what actually reaches it.

    This matters because the isolator is the last line of defence: a
    throw here recreates the exact problem it exists to prevent, and it
    recreates it at the worst moment, when something is already wrong.
    """
    import backend.payout_scheduler as ps

    def explode(*a, **k):
        raise RuntimeError("alert helper is broken")

    monkeypatch.setattr(ps, "_send_admin_alert", explode)
    path = fresh["path"] if isinstance(fresh, dict) else fresh
    c = _seed(path, 7905, 79005)
    try:
        txn = c.execute(
            "SELECT t.*, g.venue_id FROM transactions t JOIN gigs g ON g.id = t.gig_id "
            "WHERE t.id = 79005").fetchone()
        ps._isolate_txn_failure(c, txn, RuntimeError("boom"))    # must not raise
    finally:
        c.close()
