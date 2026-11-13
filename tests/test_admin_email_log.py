"""Every message that leaves is recorded, and admin can read it back.

2026-11-13, the owner: *"do we have a place where admin can see all
emails sent through system? we should add that if not, assuming we keep a
record of emails sent out. it would be good for me to easily see what
emails went out, when and to whom."*

There was no such place **and no record to build one from**.
`gig_email_log` is the scheduler's blast dedup, `venue_email_history`
covers only the Email Center, and everything else — booking
confirmations, payment notices, verification, reminders, holds — existed
solely as journald lines, which rotate away.

The row is written in `email_service._smtp_send`, the one function all 32
send sites pass through, so a new feature cannot send mail without
appearing here.
"""
import pytest
from email.mime.text import MIMEText
from sqlalchemy import text

import backend.email_service as es
from backend.routes import admin as ar


class FakeAdmin:
    id = 1


def msg(to="artist@example.com", subject="Your gig is booked"):
    m = MIMEText("<p>hi</p>", "html")
    m["To"] = to
    m["From"] = "GigsFill <booking@gigsfill.com>"
    m["Subject"] = subject
    return m


@pytest.fixture
def logdb(db, monkeypatch):
    """Point the logger's own session factory at this test's database."""
    import backend.db as bdb
    monkeypatch.setattr(bdb, "SessionLocal", lambda: db)
    # The session is shared with the test, so don't let the logger close it.
    monkeypatch.setattr(db, "close", lambda: None)
    return db


def rows(db):
    return db.execute(text(
        "SELECT to_email, subject, template_key, user_id, status, error, transport "
        "FROM email_log ORDER BY id")).mappings().all()


# ── the record ────────────────────────────────────────────────────────────

def test_a_sent_message_is_recorded(logdb):
    es._log_email(msg(), "sent", "zoho", None, "artist_gig_booked", 7)
    r = rows(logdb)[0]
    assert r["to_email"] == "artist@example.com"
    assert r["subject"] == "Your gig is booked"
    assert r["template_key"] == "artist_gig_booked"
    assert r["user_id"] == 7 and r["status"] == "sent"


def test_a_failure_is_recorded_with_its_reason(logdb):
    es._log_email(msg(), "failed", "zoho", RuntimeError("mailbox full"), None, None)
    r = rows(logdb)[0]
    assert r["status"] == "failed"
    assert "mailbox full" in r["error"]


def test_a_very_long_error_is_truncated_not_dropped(logdb):
    es._log_email(msg(), "failed", "smtp", "x" * 5000)
    assert len(rows(logdb)[0]["error"]) <= 500


def test_logging_never_breaks_sending(monkeypatch):
    """A message delivered but not recorded is a gap in an audit trail. A
    message not sent because the audit trail was unavailable is a broken
    product."""
    import backend.db as bdb

    def boom():
        raise RuntimeError("database is locked")
    monkeypatch.setattr(bdb, "SessionLocal", boom)
    es._log_email(msg(), "sent", "zoho")        # must not raise


def test_a_message_with_no_headers_still_records_something(logdb):
    from email.mime.text import MIMEText as _M
    es._log_email(_M("body"), "sent", "zoho")
    assert rows(logdb)[0]["to_email"] == ""


# ── the transport writes it ───────────────────────────────────────────────

def test_the_transport_logs_a_successful_send(logdb, monkeypatch):
    from backend.services import zoho_mail
    monkeypatch.setattr(zoho_mail, "is_configured", lambda: True)
    monkeypatch.setattr(zoho_mail, "send_message", lambda m: True)
    es._smtp_send("h", 465, "u", "p", msg(), template_key="venue_gig_booked",
                  user_id=3)
    r = rows(logdb)[0]
    assert r["status"] == "sent" and r["transport"] == "zoho"
    assert r["template_key"] == "venue_gig_booked"


def test_the_transport_logs_a_failed_send_and_still_raises(logdb, monkeypatch):
    from backend.services import zoho_mail
    monkeypatch.setattr(zoho_mail, "is_configured", lambda: True)

    def boom(m):
        raise RuntimeError("zoho 554")
    monkeypatch.setattr(zoho_mail, "send_message", boom)
    with pytest.raises(RuntimeError):
        es._smtp_send("h", 465, "u", "p", msg())
    r = rows(logdb)[0]
    assert r["status"] == "failed" and "zoho 554" in r["error"]


def test_the_pooled_path_is_logged_too():
    """A pooled SMTP connection bypasses the transport function, so batched
    sends would otherwise be the one thing missing from the record."""
    from pathlib import Path
    src = (Path(es.__file__)).read_text()
    fn = src[src.index("# Send email — reuse connection if provided"):]
    fn = fn[:fn.index("logger.info(f\"SUCCESS")]
    assert "_log_email(msg" in fn


def test_every_send_site_goes_through_the_logged_transport():
    """If this drops, some feature is sending mail off the record."""
    import pathlib
    root = pathlib.Path(es.__file__).resolve().parents[1]
    direct = []
    for f in root.rglob("*.py"):
        if ".bak" in f.name or f.name in ("email_service.py", "zoho_mail.py"):
            continue
        for i, line in enumerate(f.read_text().splitlines(), 1):
            # Actual SENDING, not opening a connection: both pooled call
            # sites legitimately construct an smtplib connection and then
            # hand it to send_notification_email, which logs. What must
            # never happen is a message going out unlogged.
            if (".send_message(" in line or ".sendmail(" in line) \
                    and "_log_email(" not in line:
                direct.append(f"{f.relative_to(root)}:{i}")
    # Each remaining site must log within a few lines of sending.
    unlogged = []
    for hit in direct:
        rel, ln = hit.rsplit(":", 1)
        lines = (root / rel).read_text().splitlines()
        window = "\n".join(lines[int(ln) - 1:int(ln) + 6])
        # The CALL, not the name: an `import _log_email` line sitting in the
        # window satisfied this and let a mutant through that deleted the
        # actual logging (2026-11-13).
        if "_log_email(" not in window:
            unlogged.append(hit)
    assert unlogged == [], f"mail sent without a log row: {unlogged}"


# ── reading it back ───────────────────────────────────────────────────────

def seed(db, n=5):
    for i in range(n):
        es._log_email(msg(to=f"a{i}@example.com", subject=f"Subject {i}"),
                      "sent", "zoho", None, "artist_gig_booked" if i % 2 else
                      "venue_gig_booked", i)


def test_admin_sees_the_log_newest_first(logdb):
    seed(logdb)
    out = ar.admin_email_log(None, admin=FakeAdmin(), db=logdb)
    assert out["total"] == 5
    assert out["rows"][0]["to_email"] == "a4@example.com"


def test_admin_can_search_by_recipient_or_subject(logdb):
    seed(logdb)
    assert ar.admin_email_log(None, admin=FakeAdmin(), db=logdb,
                              q="a3@example")["total"] == 1
    assert ar.admin_email_log(None, admin=FakeAdmin(), db=logdb,
                              q="subject 2")["total"] == 1, "case-insensitive"


def test_admin_can_filter_by_template_and_status(logdb):
    seed(logdb)
    es._log_email(msg(), "failed", "zoho", "nope", "artist_gig_booked", 9)
    assert ar.admin_email_log(None, admin=FakeAdmin(), db=logdb,
                              status="failed")["total"] == 1
    out = ar.admin_email_log(None, admin=FakeAdmin(), db=logdb,
                             template="venue_gig_booked")
    assert out["total"] == 3


def test_it_pages(logdb):
    seed(logdb, 7)
    out = ar.admin_email_log(None, admin=FakeAdmin(), db=logdb, per_page=3)
    assert out["pages"] == 3 and len(out["rows"]) == 3
    last = ar.admin_email_log(None, admin=FakeAdmin(), db=logdb, per_page=3, page=3)
    assert len(last["rows"]) == 1


def test_the_template_filter_offers_only_what_has_been_sent(logdb):
    """Not all 69 templates, most of which have never fired."""
    seed(logdb)
    assert ar.admin_email_log(None, admin=FakeAdmin(), db=logdb)["templates"] == [
        "artist_gig_booked", "venue_gig_booked"]


def test_recent_failures_are_counted_for_the_header(logdb):
    seed(logdb)
    es._log_email(msg(), "failed", "zoho", "nope")
    assert ar.admin_email_log(None, admin=FakeAdmin(), db=logdb)["failed_recent"] == 1
