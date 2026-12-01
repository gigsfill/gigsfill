"""Mail to a demo account must not be sent — it can only bounce.

2026-11-13. Two reminders went out at 09:01 and both came straight back:

    550 - 5.4.4 DNS error:NXDOMAIN. Domain not found : demo.gigsfill.com

The cause was mine. `send_day_of_payment_reminders`, shipped the day
before, mails the VENUE on the morning of each booked gig. It skipped
free trials but not demo venues, and both demo venues are on
`@demo.gigsfill.com` — a domain with no DNS record at all. The addresses
are even marked `email_verified = 1`, so nothing downstream doubted them.

The earlier `demo_mail` redirect covered mail a demo venue sends TO
artists. It did not cover mail sent to the demo account itself.

Two fixes, because they answer different questions:
  * the reminder skips demo venues — a demo venue pays nobody, so there
    is nothing to remind it about, and redirecting it to the admin would
    just be a daily "don't forget to pay" for a gig that is not real;
  * the transport refuses to send to a demo address at all and redirects
    it, which covers every other path rather than the one that surfaced.
"""
import pytest
from email.mime.text import MIMEText
from sqlalchemy import text

import backend.email_service as es
from backend.services import demo_mail, dev_mail_hold


@pytest.fixture(autouse=True)
def _clear_cache():
    demo_mail.reset_cache()
    dev_mail_hold.reset_cache()
    yield
    demo_mail.reset_cache()
    dev_mail_hold.reset_cache()


@pytest.fixture(autouse=True)
def _mail_is_live(monkeypatch):
    """This file is about the DEMO redirect, so the development hold has to
    be out of the way or every assertion here reads the wrong guard's
    answer.

    Set explicitly rather than ignored: `automated_email_mode` defaults to
    `hold` (2026-12-01), which diverts EVERY automated send to the admin,
    and a test asserting "a real recipient is left alone" would otherwise
    fail for a reason that has nothing to do with demo addresses.
    """
    monkeypatch.setattr(dev_mail_hold, "redirect_for", lambda *a, **k: None)


@pytest.fixture
def wired(db, monkeypatch):
    import backend.db as bdb
    monkeypatch.setattr(bdb, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    db.execute(text(
        "INSERT INTO users (id, first_name, last_name, email, password_hash, is_admin) "
        "VALUES (99, 'P', 'A', 'admin@gigsfill.com', 'x', 'true')"))
    db.commit()
    return db


def msg(to):
    m = MIMEText("<p>hi</p>", "html")
    m["To"] = to
    m["From"] = "GigsFill <booking@gigsfill.com>"
    m["Subject"] = "Tonight: Fridays Past"
    return m


# ── recognising the address ───────────────────────────────────────────────

def test_the_demo_domain_is_recognized():
    doms = {"demo.gigsfill.com"}
    assert demo_mail.is_demo_address("wolfecanyon@demo.gigsfill.com", doms)
    assert demo_mail.is_demo_address("Wolfe <enegren@DEMO.GigsFill.com>", doms)


def test_a_real_address_is_not(db):
    doms = {"demo.gigsfill.com"}
    for addr in ("jcarta@gigsfill.com", "someone@gmail.com",
                 "x@notdemo.gigsfill.com", "", None, "no-at-sign"):
        assert not demo_mail.is_demo_address(addr, doms), addr


def test_the_domain_list_is_a_setting_not_a_constant(db):
    """So another placeholder domain can be added without a deploy."""
    assert demo_mail.demo_domains(db) == {"demo.gigsfill.com"}
    db.execute(text("INSERT INTO platform_settings (setting_key, setting_value) "
                    "VALUES ('demo_email_domains', 'demo.gigsfill.com, example.invalid')"))
    db.commit()
    assert demo_mail.demo_domains(db) == {"demo.gigsfill.com", "example.invalid"}


def test_it_fails_closed_with_no_admin(db, monkeypatch):
    import backend.db as bdb
    monkeypatch.setattr(bdb, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    assert demo_mail.redirect_for_address("x@demo.gigsfill.com") is False


def test_a_real_address_is_never_redirected(wired):
    assert demo_mail.redirect_for_address("someone@gmail.com") is None


# ── the transport ─────────────────────────────────────────────────────────

def test_the_transport_sends_a_demo_address_to_the_admin(wired, monkeypatch):
    sent = []
    from backend.services import zoho_mail
    monkeypatch.setattr(zoho_mail, "is_configured", lambda: True)
    monkeypatch.setattr(zoho_mail, "send_message", lambda m: sent.append(m) or True)
    es._smtp_send("h", 465, "u", "p", msg("wolfecanyon@demo.gigsfill.com"))
    assert len(sent) == 1
    assert sent[0]["To"] == "admin@gigsfill.com"
    assert "wolfecanyon@demo.gigsfill.com" in sent[0]["Subject"]
    assert "Tonight: Fridays Past" in sent[0]["Subject"]


def test_the_header_is_replaced_not_duplicated(wired, monkeypatch):
    """`msg['To'] = x` APPENDS a second header; the original has to be
    deleted or the message carries both addresses."""
    sent = []
    from backend.services import zoho_mail
    monkeypatch.setattr(zoho_mail, "is_configured", lambda: True)
    monkeypatch.setattr(zoho_mail, "send_message", lambda m: sent.append(m) or True)
    es._smtp_send("h", 465, "u", "p", msg("enegren@demo.gigsfill.com"))
    assert sent[0].get_all("To") == ["admin@gigsfill.com"]
    assert len(sent[0].get_all("Subject")) == 1


def test_a_real_recipient_is_left_alone(wired, monkeypatch):
    sent = []
    from backend.services import zoho_mail
    monkeypatch.setattr(zoho_mail, "is_configured", lambda: True)
    monkeypatch.setattr(zoho_mail, "send_message", lambda m: sent.append(m) or True)
    es._smtp_send("h", 465, "u", "p", msg("artist@gmail.com"))
    assert sent[0]["To"] == "artist@gmail.com"
    assert not sent[0]["Subject"].startswith("[DEMO")


def test_nothing_is_sent_when_there_is_no_admin_to_redirect_to(db, monkeypatch):
    import backend.db as bdb
    monkeypatch.setattr(bdb, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    sent = []
    from backend.services import zoho_mail
    monkeypatch.setattr(zoho_mail, "is_configured", lambda: True)
    monkeypatch.setattr(zoho_mail, "send_message", lambda m: sent.append(m) or True)
    es._smtp_send("h", 465, "u", "p", msg("wolfecanyon@demo.gigsfill.com"))
    assert sent == [], "a message that can only bounce was sent anyway"
    row = db.execute(text("SELECT status, transport FROM email_log")).mappings().first()
    assert row["status"] == "failed" and row["transport"] == "blocked"


# ── the reminder that caused it ───────────────────────────────────────────

def test_the_day_of_reminder_skips_a_demo_venue(db, seed_booked_gig, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo
    from backend.services import billing_mode as bm
    from backend.email_service import EmailService
    sent = []
    monkeypatch.setattr(EmailService, "send_notification_email",
                        lambda self, **kw: sent.append(kw) or True)
    db.execute(text("UPDATE venues SET timezone='America/New_York', is_test=1 WHERE id=20"))
    when = datetime.now(timezone.utc).replace(hour=20, minute=0, second=0,
                                              microsecond=0, tzinfo=None)
    today = when.replace(tzinfo=timezone.utc).astimezone(
        ZoneInfo("America/New_York")).date().isoformat()
    db.execute(text("UPDATE gigs SET date=:d WHERE id=100"), {"d": today})
    db.execute(text("INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, "
                    "pay, status, artist_id) VALUES (100,1,'20:00','23:00',300,'booked',10)"))
    db.commit()
    assert bm.send_day_of_payment_reminders(db, now_utc=when) == 0
    assert sent == []


def test_a_real_venue_still_gets_its_day_of_reminder(db, seed_booked_gig, monkeypatch):
    """The skip must not become a blanket mute once real venues exist."""
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    from backend.services import billing_mode as bm
    from backend.email_service import EmailService
    sent = []
    monkeypatch.setattr(EmailService, "send_notification_email",
                        lambda self, **kw: sent.append(kw) or True)
    db.execute(text("UPDATE venues SET timezone='America/New_York', is_test=0 WHERE id=20"))
    when = datetime.now(timezone.utc).replace(hour=20, minute=0, second=0,
                                              microsecond=0, tzinfo=None)
    today = when.replace(tzinfo=timezone.utc).astimezone(
        ZoneInfo("America/New_York")).date().isoformat()
    db.execute(text("UPDATE gigs SET date=:d WHERE id=100"), {"d": today})
    db.execute(text("INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, "
                    "pay, status, artist_id) VALUES (100,1,'20:00','23:00',300,'booked',10)"))
    db.commit()
    assert bm.send_day_of_payment_reminders(db, now_utc=when) > 0


# ── the pooled senders ────────────────────────────────────────────────────
#
# 2026-11-13, second pass. The redirect above lived inside `_smtp_send`,
# and three paths never call it: email_dispatch's cancellation batch,
# EmailService's batched notifications, and admin_payments' action mail all
# reuse one SMTP session for a whole batch and sent straight down it.
#
# In production that was harmless for one reason only -- pooling is
# switched off whenever the Zoho API is configured, so the pooled branch is
# dead on this droplet. Demo isolation on those three paths therefore rested
# on a transport being unavailable rather than on a guard, which is exactly
# how a demo venue's reminder came to be addressed to six real artists.
# `pooled_send` puts the redirect and the log row on every send path.

class FakePool:
    """Stands in for an open smtplib connection."""
    def __init__(self, raises=None):
        self.sent, self.raises = [], raises

    def send_message(self, m):
        if self.raises:
            raise self.raises
        self.sent.append(m)
        return {}


def test_a_pooled_send_redirects_a_demo_address(wired):
    pool = FakePool()
    assert es.pooled_send(pool, msg("wolfecanyon@demo.gigsfill.com")) is True
    assert len(pool.sent) == 1
    assert pool.sent[0]["To"] == "admin@gigsfill.com"
    assert "wolfecanyon@demo.gigsfill.com" in pool.sent[0]["Subject"]


def test_a_pooled_send_replaces_the_header_rather_than_adding_one(wired):
    pool = FakePool()
    es.pooled_send(pool, msg("enegren@demo.gigsfill.com"))
    assert pool.sent[0].get_all("To") == ["admin@gigsfill.com"]
    assert len(pool.sent[0].get_all("Subject")) == 1


def test_a_pooled_send_leaves_a_real_recipient_alone(wired):
    pool = FakePool()
    es.pooled_send(pool, msg("artist@gmail.com"))
    assert pool.sent[0]["To"] == "artist@gmail.com"
    assert not pool.sent[0]["Subject"].startswith("[DEMO")


def test_a_pooled_send_refuses_when_there_is_no_admin(db, monkeypatch):
    """Fails closed, like the transport: returns False so the caller does
    not then retry the same message down a per-call connection."""
    import backend.db as bdb
    monkeypatch.setattr(bdb, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    pool = FakePool()
    assert es.pooled_send(pool, msg("wolfecanyon@demo.gigsfill.com")) is False
    assert pool.sent == [], "a message that can only bounce was sent anyway"
    row = db.execute(text("SELECT status, transport FROM email_log")).mappings().first()
    assert row["status"] == "failed" and row["transport"] == "blocked"


def test_a_pooled_send_is_recorded_in_the_email_log(wired):
    es.pooled_send(FakePool(), msg("artist@gmail.com"), "gig_cancelled", 7)
    row = wired.execute(text(
        "SELECT to_email, template_key, user_id, status, transport "
        "FROM email_log")).mappings().first()
    assert row["to_email"] == "artist@gmail.com"
    assert row["template_key"] == "gig_cancelled"
    assert row["user_id"] == 7
    assert row["status"] == "sent" and row["transport"] == "smtp-pooled"


def test_a_failed_pooled_send_is_recorded_and_re_raised(wired):
    """The callers catch the exception and fall back to a per-call send, so
    it has to propagate — but the attempt must not vanish from the log."""
    with pytest.raises(RuntimeError):
        es.pooled_send(FakePool(raises=RuntimeError("pool died")),
                       msg("artist@gmail.com"), "gig_cancelled")
    row = wired.execute(text(
        "SELECT status, transport, error FROM email_log")).mappings().first()
    assert row["status"] == "failed" and row["transport"] == "smtp-pooled"
    assert "pool died" in row["error"]


def test_no_pooled_path_sends_down_a_connection_directly(db):
    """Structural, so a fourth pooled sender cannot quietly skip the guard.

    Each of these three used to call `.send_message` on its own pooled
    connection. If one reappears, mail to a demo address leaves the
    platform the moment SMTP is reachable.
    """
    import pathlib
    for rel, var in (("backend/services/email_dispatch.py", "_smtp"),
                     ("backend/routes/admin_payments.py", "_pool"),
                     ("backend/email_service.py", "_smtp_server")):
        src = pathlib.Path(rel).read_text()
        assert f"{var}.send_message(" not in src, (
            f"{rel} sends down {var} directly — it must go through "
            "email_service.pooled_send so the demo redirect applies")
