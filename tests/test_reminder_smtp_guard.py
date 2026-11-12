"""\"Remind Artists Now\" reported success and sent nothing.

2026-11-12, reported by the owner on gig 629: the modal's reminder button
returned 200, the log read

    [REMIND] SMTP not configured — nothing sent
    [REMIND] gig=629 venue=1 audience=both sent=0/6

so six artists were resolved and none were mailed.

`gig_reminders._smtp()` kept its own copy of the mail-configuration check
and required a password. **There is no password.** DigitalOcean blocks
outbound SMTP from this droplet, so production sends through the Zoho
Mail HTTPS API (`email_service._smtp_send` → `zoho_mail.send_message`),
which ignores these credentials entirely; `platform_email_password` is
legitimately empty and the running service has three Zoho accounts
configured.

This is the same guard that took ALL platform mail down for forty hours
on 2026-10-14, reintroduced in one feature because the check was copied
rather than shared.
"""
import pytest
from sqlalchemy import text

from backend.services import gig_reminders as gr


@pytest.fixture
def settings(db):
    def _set(**kv):
        for k, v in kv.items():
            db.execute(text(
                "INSERT OR REPLACE INTO platform_settings (setting_key, setting_value) "
                "VALUES (:k, :v)"), {"k": k, "v": v})
        db.commit()
    return _set


def test_an_empty_password_is_fine_when_zoho_is_configured(db, settings, monkeypatch):
    """Production's exact shape: a from-address, no password, Zoho up."""
    settings(platform_email="booking@gigsfill.com", platform_email_password="",
             platform_smtp_server="smtp.zoho.com", platform_smtp_port="465")
    from backend.services import zoho_mail
    monkeypatch.setattr(zoho_mail, "is_configured", lambda: True)
    cfg = gr._smtp(db)
    assert cfg, "mail was refused with a working transport"
    assert cfg["from_email"] == "booking@gigsfill.com"


def test_no_from_address_is_still_unconfigured(db, settings, monkeypatch):
    """The address identifies the sender; without it there is nothing to
    send as, Zoho or not."""
    settings(platform_email="", platform_email_password="")
    from backend.services import zoho_mail
    monkeypatch.setattr(zoho_mail, "is_configured", lambda: True)
    assert gr._smtp(db) == {}


def test_without_zoho_a_password_is_still_required(db, settings, monkeypatch):
    """Local dev against a real SMTP server: there the credentials are
    used, so an empty password really is unconfigured."""
    settings(platform_email="dev@example.com", platform_email_password="")
    from backend.services import zoho_mail
    monkeypatch.setattr(zoho_mail, "is_configured", lambda: False)
    assert gr._smtp(db) == {}

    settings(platform_email_password="hunter2")
    assert gr._smtp(db)["password"] == "hunter2"


def test_a_broken_zoho_import_does_not_take_the_reminder_down(db, settings, monkeypatch):
    """`is_configured` reaches credentials and can raise. A reminder that
    dies on the transport check is worse than one that falls back to the
    password rule."""
    settings(platform_email="booking@gigsfill.com", platform_email_password="pw")
    from backend.services import zoho_mail

    def boom():
        raise RuntimeError("token endpoint down")
    monkeypatch.setattr(zoho_mail, "is_configured", boom)
    assert gr._smtp(db)["from_email"] == "booking@gigsfill.com"


def test_the_check_is_not_duplicated_anywhere_else():
    """This bug exists because the condition was copied. If it is copied
    again, this fails."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / "backend"
    hits = []
    for f in root.rglob("*.py"):
        if ".bak" in f.name:
            continue
        for i, line in enumerate(f.read_text().splitlines(), 1):
            if "not user or not pwd" in line or "not pwd or not user" in line:
                hits.append(f"{f.relative_to(root)}:{i}")
    assert hits == [], f"the password guard is back: {hits}"
