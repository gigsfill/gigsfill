"""A sweep that writes between sends holds the lock across the next send.

The sibling of `test_a_failed_audit_row_lets_go_of_the_lock.py`, found the
same way -- from the journal, the morning AFTER that fix was deployed:

    15:56:31  gigsfill-scheduler restarted (the free-trial rollback is live)
    ...
    20:56:54  Sending to <a real artist>  "Let your band know when you're free"
    20:57:04  email_log write failed: database is locked      <- 10s
    20:57:04  [AVAIL] availability reminders sent: 2

Two reminders sent, ONE email_log row lost, and the same thing again at
22:57. So the free-trial handler was not the only thing holding a write
lock across an SMTP send: `send_availability_reminders` does it by design.

THE SHAPE. The loop is `send_email(...)` then `mark_sent(cursor, ...)`, and
nothing in `availability_reminder.py` commits -- `_run` in `scheduler.py`
commits once the whole job returns. So member 1's `mark_sent` opens a write
transaction on the shared scheduler connection and holds it for the rest of
the loop, and member 2's `send_email` logs through `_log_email`'s own
short-lived session (deliberately separate, so a caller that rolls back
cannot erase the record of mail already sent) straight into it. That
session waits the full `PRAGMA busy_timeout` -- 10000ms, `db.py:83` -- and
then loses the row.

Which is why the count is always "n sent, n-1 logged": the FIRST send runs
before any write, so it logs fine. The mail itself was correct, so a
warning was the only trace.

Committing per member is also the more correct idempotency boundary, and
that is worth stating because it is the reason the fix is a commit rather
than a reordering: a crash later in the loop used to roll back the
`mark_sent` rows for mail already delivered, so the next tick would send it
all again.

WHY THE `db` FIXTURE IS NOT USED HERE, same as the sibling: it is
`sqlite:///:memory:`, where a second connection is a different, empty
database. There is nothing to contend for, so this test would pass against
the bug. This file builds a FILE-backed database with the production
pragmas and a shortened timeout, and asserts SUCCESS/FAILURE rather than
elapsed time -- with the bug the second writer does not go slow, it raises.
"""
import sqlite3
import time

import pytest

import backend.scheduler as sched
from backend.services import availability_reminder as ar

BUSY_MS = 1500

MEMBERS = [
    {"user_id": 801, "email": "one@test.invalid", "first_name": "One",
     "horizon": None},
    {"user_id": 802, "email": "two@test.invalid", "first_name": "Two",
     "horizon": None},
    {"user_id": 803, "email": "three@test.invalid", "first_name": "Three",
     "horizon": None},
]

_TABLES = (
    "CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT)",
    """CREATE TABLE availability_reminders (
           user_id INTEGER PRIMARY KEY,
           last_sent_at DATETIME,
           last_ack_at DATETIME,
           send_count INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE email_preferences (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           user_id INTEGER NOT NULL,
           notification_type TEXT NOT NULL,
           enabled BOOLEAN DEFAULT 1)""",
    # Stands in for email_log: what _log_email writes, on its own connection.
    "CREATE TABLE email_log (id INTEGER PRIMARY KEY AUTOINCREMENT, note TEXT)",
)


def _connect(path):
    """A connection with the pragmas production uses, and a short timeout."""
    conn = sqlite3.connect(str(path), timeout=BUSY_MS / 1000.0)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute(f"PRAGMA busy_timeout={BUSY_MS}")
    cur.close()
    return conn


@pytest.fixture
def sweep(tmp_path):
    path = tmp_path / "avail.db"
    conn = _connect(path)
    cur = conn.cursor()
    for stmt in _TABLES:
        cur.execute(stmt)
    for m in MEMBERS:
        cur.execute("INSERT INTO users (id, email) VALUES (?, ?)",
                    (m["user_id"], m["email"]))
    conn.commit()
    yield path, conn
    conn.close()


class _Logger:
    """`_log_email`'s half: a SEPARATE connection, opened per send.

    Not a stub of the sender -- the point of this file is which CONNECTION
    the audit row is written on. `_log_email` deliberately uses its own
    short-lived session, so that is what has to contend here.
    """

    def __init__(self, path):
        self.path = path
        self.ok = []
        self.failed = []

    # `**_kw` because the real `send_email` grows keywords -- it gained
    # `template_key` on 2026-12-28. A stub with fixed arity turns every
    # such addition into a red suite that says nothing about the code,
    # which is the trap `_email_venue_cancellation` already taught here.
    def __call__(self, _smtp, to_email, _subject, _body, **_kw):
        log = _connect(self.path)
        t0 = time.monotonic()
        try:
            log.execute("INSERT INTO email_log (note) VALUES (?)", (to_email,))
            log.commit()
            self.ok.append(to_email)
        except Exception:
            self.failed.append((to_email, time.monotonic() - t0))
        finally:
            log.close()
        # The mail itself went out either way -- that is the whole reason a
        # lost audit row leaves nothing but a warning behind.
        return True


@pytest.fixture
def staged(sweep, monkeypatch):
    """The real loop, with only its inputs replaced.

    `mark_sent` and the commit under test are the REAL ones; what is stubbed
    is the row source, the band lookup and the template, none of which has
    anything to do with the lock.
    """
    path, conn = sweep
    logger = _Logger(path)

    monkeypatch.setattr(ar, "members_needing_reminder",
                        lambda _c, today=None: list(MEMBERS))
    monkeypatch.setattr(ar, "bands_for", lambda _c, uid: ["A Band"])
    monkeypatch.setattr(ar, "upcoming_ranges",
                        lambda _c, uid, today=None: ([], 0))
    monkeypatch.setattr(ar, "make_ack_token", lambda uid: "tok")
    monkeypatch.setattr(sched, "get_template",
                        lambda _c, _k: {"subject": "s", "body": "b"})
    monkeypatch.setattr(sched, "render_template", lambda t, _v: t)
    monkeypatch.setattr(sched, "send_email", logger)
    return path, conn, logger


# ── the harness first: can this file see the bug at all? ────────────────
#
# "Verify the harness before its verdict." If this control passes, the two
# connections are not contending and every assertion below is vacuous.

def test_the_control_shows_an_unreleased_lock_really_does_block(sweep):
    """An uncommitted mark_sent refuses the next connection's write."""
    path, conn = sweep
    ar.mark_sent(conn.cursor(), MEMBERS[0]["user_id"])   # no commit: the bug

    log = _connect(path)
    with pytest.raises(sqlite3.OperationalError) as exc:
        log.execute("INSERT INTO email_log (note) VALUES ('x')")
        log.commit()
    assert "locked" in str(exc.value).lower(), (
        f"expected a lock error, got {exc.value!r} -- this file is not "
        f"measuring contention")
    log.close()


def test_every_reminder_sent_also_gets_its_audit_row(staged):
    """The fix: three sends, three email_log rows, none refused.

    Pre-fix this was 3 sent and 1 logged -- the first before any write, the
    other two into member 1's still-open transaction.
    """
    _path, conn, logger = staged
    sent = ar.send_availability_reminders(conn.cursor(), {"username": "u"})

    assert sent == 3, f"expected 3 sends, got {sent}"
    assert logger.failed == [], (
        f"{len(logger.failed)} of 3 audit rows were refused: {logger.failed} "
        f"-- a write is being held across the next send, so the mail goes out "
        f"and the email_log row is lost (the 2026-12-07 20:57/22:57 bug)")
    assert len(logger.ok) == 3


def test_the_bookkeeping_is_committed_as_it_goes(staged):
    """A reader on another connection sees each mark_sent without waiting.

    The idempotency half: uncommitted, these rows would vanish if the loop
    raised later, and the next tick would re-send mail already delivered.
    """
    _path, conn, _logger = staged
    ar.send_availability_reminders(conn.cursor(), {"username": "u"})

    other = _connect(_path)
    rows = other.execute(
        "SELECT user_id, send_count FROM availability_reminders "
        "ORDER BY user_id").fetchall()
    other.close()

    assert [r["user_id"] for r in rows] == [801, 802, 803], (
        f"a second connection sees {[r['user_id'] for r in rows]} -- the "
        f"mark_sent rows are not committed as the loop goes")
    assert all(r["send_count"] == 1 for r in rows)


def test_a_failed_send_records_nothing(staged, monkeypatch):
    """No send, no mark_sent, no commit -- so a retry is still possible."""
    _path, conn, _logger = staged
    monkeypatch.setattr(sched, "send_email", lambda *a, **k: False)

    sent = ar.send_availability_reminders(conn.cursor(), {"username": "u"})

    assert sent == 0
    other = _connect(_path)
    n = other.execute("SELECT COUNT(*) FROM availability_reminders").fetchone()[0]
    other.close()
    assert n == 0, (
        "a send that failed must not be marked as sent, or the member is "
        "silenced for MIN_GAP_DAYS over mail they never got")


def test_an_opted_out_member_is_skipped_and_unmarked(staged):
    """The opt-out arm `continue`s before any write -- it must stay that way."""
    _path, conn, logger = staged
    conn.execute(
        "INSERT INTO email_preferences (user_id, notification_type, enabled) "
        "VALUES (?, 'member_availability_reminder', 0)", (802,))
    conn.commit()

    sent = ar.send_availability_reminders(conn.cursor(), {"username": "u"})

    assert sent == 2, f"expected 802 to be skipped, got {sent} sends"
    assert "two@test.invalid" not in logger.ok
    assert logger.failed == [], f"audit rows refused: {logger.failed}"


# ── the sweep, so the next sender somebody writes cannot reintroduce it ──
#
# One behavioral test protects one function. The shape is what recurs: a
# loop that WRITES through the shared raw cursor and then SENDS on the next
# turn, with the commit left to `_run` at the end of the whole job. Two
# senders had it (this one, observed; `process_gig_confirmation`, latent),
# and they were written years apart, so a rule is worth more than two tests.
#
# The rule is per LOOP BODY, not per function: a commit somewhere else in
# the function says nothing about the lock being released before the next
# iteration sends. That is the same correction `test_modal_backdrop.py`
# made on 2026-11-25, when one `closeAllModals` anywhere in a file passed
# every handler in it.

import ast as _ast
import pathlib as _pathlib
import re as _re

_WRITE_SQL = _re.compile(r'\b(INSERT|UPDATE|DELETE)\b', _re.I)
_SEND_NAMES = {"send_email", "send_notification_email", "_send_html_email"}
_RAW_HANDLES = {"cursor", "cur", "conn", "c"}

# A site may opt out, but the exemption is a decision recorded here with a
# reason -- never a bare skip.
_EXEMPT = {
    # Nothing yet. An entry is (file, function): "why".
}


def _is_send(node):
    return (isinstance(node, _ast.Call)
            and (getattr(node.func, "id", None) in _SEND_NAMES
                 or getattr(node.func, "attr", None) in _SEND_NAMES))


def _is_raw_write(node):
    if not (isinstance(node, _ast.Call)
            and getattr(node.func, "attr", None) == "execute"
            and isinstance(getattr(node.func, "value", None), _ast.Name)
            and node.func.value.id in _RAW_HANDLES
            and node.args):
        return False
    return bool(_WRITE_SQL.search(_ast.dump(node.args[0])))


def _is_commit(node):
    return (isinstance(node, _ast.Call)
            and getattr(node.func, "attr", None) == "commit")


def _writer_helpers(tree):
    """Functions in this file that write through a cursor they were PASSED
    and leave that write UNCOMMITTED.

    Following one call deep is not a refinement here, it is the difference
    between seeing the bug and not. The observed 2026-12-07 fault wrote
    through `mark_sent(cursor, ...)`, so a scan that only recognizes an
    inline `cursor.execute("UPDATE ...")` reports the function as clean --
    which is exactly what the first version of this sweep did: it caught
    the LATENT copy in scheduler.py and passed the one that had already
    lost audit rows in production.

    A helper that commits its OWN write is excluded, because it leaves no
    lock behind to collide with the next send. `_claim_once` is the one
    that matters -- it ends in
    `getattr(conn, "connection", conn).commit()`, and without this arm
    every `_claim_once` caller in `payout_scheduler.py` reads as an
    offender. The distinction is the whole point: `mark_sent` does not
    commit and `_claim_once` does, so they are the two sides of this rule
    rather than two instances of it.
    """
    writers = set()
    for fn in [n for n in _ast.walk(tree)
               if isinstance(n, (_ast.FunctionDef, _ast.AsyncFunctionDef))]:
        params = {a.arg for a in fn.args.args} | {a.arg for a in fn.args.kwonlyargs}
        if not (params & _RAW_HANDLES):
            continue
        if not any(_is_raw_write(n) for n in _ast.walk(fn)):
            continue
        if any(_is_commit(n) for n in _ast.walk(fn)):
            continue
        writers.add(fn.name)
    return writers


def _offenders():
    """Loop bodies that write through a raw cursor and send without committing."""
    out = []
    for path in sorted(_pathlib.Path("/opt/gigsfill/backend").rglob("*.py")):
        try:
            src = path.read_text(encoding="utf-8")
            tree = _ast.parse(src)
        except Exception:
            continue
        rel = path.relative_to("/opt/gigsfill").as_posix()
        writers = _writer_helpers(tree)

        def _writes(node):
            if _is_raw_write(node):
                return True
            # ...or a call to a helper in this file that writes through the
            # cursor handed to it. One level only: deeper than that and the
            # false-positive rate buys nothing.
            return (isinstance(node, _ast.Call)
                    and getattr(node.func, "id", None) in writers
                    and any(isinstance(a, _ast.Name) and a.id in _RAW_HANDLES
                            for a in node.args))

        for fn in [n for n in _ast.walk(tree)
                   if isinstance(n, (_ast.FunctionDef, _ast.AsyncFunctionDef))]:
            # Only senders can lose an email_log row.
            if not any(_is_send(n) for n in _ast.walk(fn)):
                continue
            if (rel, fn.name) in _EXEMPT:
                continue
            for loop in [n for n in _ast.walk(fn)
                         if isinstance(n, (_ast.For, _ast.While))]:
                marks = []
                for n in _ast.walk(loop):
                    if _writes(n):
                        marks.append((n.lineno, "W"))
                    elif _is_commit(n):
                        marks.append((n.lineno, "C"))
                    elif _is_send(n):
                        marks.append((n.lineno, "S"))
                if not marks:
                    continue
                kinds = {k for _, k in marks}
                if not ({"W", "S"} <= kinds):
                    continue
                # A write with no commit after it inside this loop body is
                # still held when control returns to the top and sends again.
                marks.sort()
                last_write = max(ln for ln, k in marks if k == "W")
                if not any(ln > last_write for ln, k in marks if k == "C"):
                    out.append((rel, fn.name, loop.lineno, last_write))
    return out


def test_the_sweep_can_see_a_sender_at_all():
    """Four absence assertions are vacuous if the scan finds no senders.

    A rename of send_email, or an AST shape this misses, must redden here
    rather than pass quietly as "no violations found".
    """
    found = []
    for path in _pathlib.Path("/opt/gigsfill/backend").rglob("*.py"):
        try:
            tree = _ast.parse(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        for fn in [n for n in _ast.walk(tree)
                   if isinstance(n, (_ast.FunctionDef, _ast.AsyncFunctionDef))]:
            if any(_is_send(n) for n in _ast.walk(fn)):
                found.append(fn.name)
    assert len(found) >= 10, (
        f"only {len(found)} mail-sending functions found in backend/ -- the "
        f"scan is broken, so the assertion below means nothing")
    for expected in ("send_availability_reminders", "process_gig_confirmation"):
        assert expected in found, f"the scan lost {expected}()"


def test_no_sender_holds_a_raw_write_across_its_next_send():
    """The rule both 2026-12-07 bugs broke.

    `_log_email` writes the audit row on its OWN short-lived session, so an
    uncommitted raw-cursor write in the same process refuses it for the full
    busy_timeout and the row is lost. The mail still goes out, so the only
    trace is a warning -- which is exactly why this needs a test and not a
    log review.
    """
    bad = _offenders()
    assert bad == [], "\n".join(
        [f"{len(bad)} loop(s) write through the shared cursor and then send "
         f"again without committing -- each later send loses its email_log "
         f"row after burning the full busy_timeout:"]
        + [f"  {rel}:{fn}()  loop at line {lp}, last uncommitted write at "
           f"line {w}" for rel, fn, lp, w in bad]
        + ["Commit after the write, inside the loop. It is also the right "
           "idempotency boundary -- see availability_reminder.py."])
