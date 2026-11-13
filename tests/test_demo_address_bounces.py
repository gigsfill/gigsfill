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
from backend.services import demo_mail


@pytest.fixture(autouse=True)
def _clear_cache():
    demo_mail.reset_cache()
    yield
    demo_mail.reset_cache()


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

def test_the_demo_domain_is_recognised():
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
