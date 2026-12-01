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
    """Point the logger's own session factory at this test's database.

    Also stands the development hold down. This file is about what the
    email LOG records, and `automated_email_mode` defaults to `hold`
    (2026-12-01), which diverts every automated send to the admin -- and
    with no admin user in this fixture it refuses the send outright and
    writes a `held` row. Every assertion here about `sent` / `failed`
    would then be reading the wrong guard's answer.
    """
    import backend.db as bdb
    from backend.services import dev_mail_hold
    monkeypatch.setattr(bdb, "SessionLocal", lambda: db)
    # The session is shared with the test, so don't let the logger close it.
    monkeypatch.setattr(db, "close", lambda: None)
    monkeypatch.setattr(dev_mail_hold, "redirect_for", lambda *a, **k: None)
    dev_mail_hold.reset_cache()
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
    sends would otherwise be the one thing missing from the record.

    2026-11-13: the logging moved into `pooled_send`, which also applies the
    demo-address redirect the pooled paths were missing. Either spelling
    satisfies the requirement — what must not happen is the bare
    `.send_message()` this test was written to catch.
    """
    from pathlib import Path
    src = (Path(es.__file__)).read_text()
    fn = src[src.index("# Send email — reuse connection if provided"):]
    fn = fn[:fn.index("logger.info(f\"SUCCESS")]
    assert "_log_email(msg" in fn or "pooled_send(" in fn
    assert "_smtp_server.send_message(" not in fn, (
        "a pooled send that skips pooled_send reaches neither the log "
        "nor the demo-address redirect")


def test_every_send_site_goes_through_the_logged_transport():
    """If this drops, some feature is sending mail off the record."""
    import pathlib
    root = pathlib.Path(es.__file__).resolve().parents[1]
    # Application code only. Scanning the whole checkout also swept up the
    # test suite, where a test that asserts ".send_message(" does not appear
    # in a module reads as a send site itself (2026-11-13).
    scan_root = root / "backend"
    direct = []
    for f in scan_root.rglob("*.py"):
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


# ── labels ────────────────────────────────────────────────────────────────
#
# 2026-11-13. Messages that are hand-assembled rather than rendered from a
# template row reached the log with `template_key = NULL`, so the admin
# filter showed them all as "—" and a showcase blast could not be told
# from an open-gig digest. Blast deliverability is the part of the
# showcase feature most worth watching, and "which of these went out, to
# whom, and did any fail" is the question the log exists to answer.


def test_the_scheduler_sender_can_label_its_messages():
    import inspect
    from backend.scheduler import send_email
    assert "template_key" in inspect.signature(send_email).parameters


def _labelled_sends(rel):
    """Every mail-sending call in a module, and whether it names a label.

    Parsed, not grepped. The first version of this asserted the label
    string appeared *somewhere* in the file — and `showcase_venue_pitch`
    occurs four times in venue_pitch.py, so deleting it from the send call
    left three and the test still passed. A mutant caught that
    (2026-11-13).
    """
    import ast
    from pathlib import Path
    tree = ast.parse((Path(__file__).resolve().parents[1] / rel).read_text())
    senders = {"_send", "send_email", "_smtp_send"}
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = getattr(fn, "id", None) or getattr(fn, "attr", None)
        if name not in senders:
            continue
        kw = {k.arg: k.value for k in node.keywords if k.arg}
        val = kw.get("template_key")
        named = val is not None and not (
            isinstance(val, ast.Constant) and val.value is None)
        out.append((name, node.lineno, named))
    return out


@pytest.mark.parametrize("rel", [
    "backend/services/artist_blast.py",
    "backend/services/venue_pitch.py",
    "backend/services/open_gig_digest.py",
    "backend/services/gig_reminders.py",
])
def test_every_hand_built_send_names_a_label(rel):
    """These build their own message instead of rendering a template row,
    so the label is the only thing identifying them in the admin log."""
    calls = _labelled_sends(rel)
    assert calls, f"no send call found in {rel} — has it moved?"
    unlabelled = [(n, ln) for n, ln, ok in calls if not ok]
    assert unlabelled == [], f"{rel} sends without a label at {unlabelled}"


def test_the_scheduler_passes_the_label_on_to_the_transport():
    """send_email accepting the argument is not the same as forwarding it."""
    calls = _labelled_sends("backend/scheduler.py")
    smtp = [c for c in calls if c[0] == "_smtp_send"]
    assert smtp, "scheduler no longer calls the transport"
    assert all(ok for _, _, ok in smtp), "the label is dropped before the transport"


def test_the_confirmation_mail_is_labelled_separately_from_the_pitch():
    """Two messages, two audiences: the pitch goes to a venue, the
    confirmation to the people who replied."""
    import ast
    from pathlib import Path
    tree = ast.parse((Path(__file__).resolve().parents[1]
                      / "backend/services/venue_pitch.py").read_text())
    labels = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for k in node.keywords:
                if k.arg == "template_key" and isinstance(k.value, ast.Constant) \
                        and isinstance(k.value.value, str):
                    labels.add(k.value.value)
    # `showcase_member_ask` joined them on 2026-12-01: the in-platform ask
    # to a venue that is already on GigsFill. A separate label for the same
    # reason the other two have separate labels -- the Email Log's whole
    # job here is telling these apart, and a cold pitch and a member ask
    # are different enough that counting them together would hide which
    # one the platform is actually sending.
    # `showcase_cancelled_venue` joined on the same day's dive: the act
    # withdrawing a night it had asked about. Its own label because it is
    # the only one of the four that is NOT the platform reaching out --
    # counting it with the asks would read as outbound volume the platform
    # never generated.
    assert labels == {"showcase_venue_pitch", "showcase_venue_confirmed",
                      "showcase_member_ask",
                      "showcase_cancelled_venue"}, labels


def test_a_label_reaches_the_log_row(logdb, monkeypatch):
    from backend.services import zoho_mail
    monkeypatch.setattr(zoho_mail, "is_configured", lambda: True)
    monkeypatch.setattr(zoho_mail, "send_message", lambda m: True)
    es._smtp_send("h", 465, "u", "p", msg(),
                  template_key="artist_showcase_blast", user_id=12)
    r = rows(logdb)[0]
    assert r["template_key"] == "artist_showcase_blast" and r["user_id"] == 12
