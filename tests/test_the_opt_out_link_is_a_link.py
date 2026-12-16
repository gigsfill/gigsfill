"""An unsubscribe link in a template body must be an unsubscribe link.

`EmailService.render_template` substitutes a placeholder only for keys PRESENT
in `variables`; anything else is left in the body AS WRITTEN. So a template
that declares `{{unsubscribe_url}}` and a sender that does not supply it
produce, in a real inbox, `<a href="{{unsubscribe_url}}">Turn these off</a>` --
a dead opt-out. (A `{{#var}}` SECTION is the opposite: an absent var deletes
the whole block. That asymmetry is why the variable worth sweeping is the
BARE one.)

Two live templates were in exactly that state until 2026-12-16 --
`artist_payment_arrangement_changed` (*"Email settings"*) and
`venue_payment_arrangement_reminder` (*"Turn these off"*), both sent from
`billing_mode`. They also got the appended footer, because the
already-has-one test looks for `/api/unsubscribe/` and an unsubstituted
placeholder is not that, so each carried a working opt-out and a broken one.

The fix mints the token BEFORE the render and supplies the variable in
`send_notification_email` -- the only place that knows both the recipient and
the notification type -- rather than at the two call sites, for the reason
`MANDATORY_NOTIFICATIONS` lives in the resolver: a carve-out at one call site
is one caller deep, and a third template using the variable would be broken
again.
"""

import re

import pytest
from sqlalchemy import text

import backend.email_service as es

TEMPLATES_USING_IT = (
    "artist_payment_arrangement_changed",
    "venue_payment_arrangement_reminder",
)


@pytest.fixture
def sent(monkeypatch):
    """Capture at the transport, never at the sender.

    Intercepting the sender cannot see this bug -- the bug is what the BODY
    says -- and a stub with a fixed signature raises TypeError, which the
    caller swallows as a send failure.
    """
    box = []
    monkeypatch.setattr(es, "_smtp_send",
                        lambda h, p, u, pw, msg, **kw: box.append(msg))
    return box


def _mail_settings(db):
    for k, v in (("platform_email", "booking@gigsfill.com"),
                 # Non-empty ONLY so EmailService considers itself enabled in
                 # the fixture: with no Zoho OAuth env here,
                 # transport_needs_password() is True and a blank password
                 # disables the service outright. In production the blank is
                 # the correct state -- see
                 # test_a_blank_password_is_not_a_broken_mailer.py. Nothing
                 # leaves the process either way: _smtp_send is intercepted.
                 ("platform_email_password", "fixture-only"),
                 ("smtp_server", "smtp.zoho.com"),
                 ("smtp_port", "465"),
                 ("automated_email_mode", "live")):
        db.execute(text("DELETE FROM platform_settings WHERE setting_key = :k"),
                   {"k": k})
        db.execute(text(
            "INSERT INTO platform_settings (setting_key, setting_value) "
            "VALUES (:k, :v)"), {"k": k, "v": v})
    db.commit()


def _body_of(msg):
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                return part.get_payload(decode=True).decode("utf-8", "replace")
    return msg.get_payload(decode=True).decode("utf-8", "replace")


def _install(db, key, body):
    # DELETE-then-INSERT, not ON CONFLICT: conftest builds the fixture
    # database from `PRAGMA table_info` alone, so no index or UNIQUE
    # constraint `setup_database()` creates ever reaches a test -- the same
    # divergence that makes the sibling suites build
    # idx_transactions_gig_artist by hand.
    db.execute(text("DELETE FROM email_templates WHERE template_key = :k"),
               {"k": key})
    db.execute(text(
        "INSERT INTO email_templates (template_key, subject, body) "
        "VALUES (:k, 'S', :b)"), {"k": key, "b": body})
    db.commit()


def test_the_placeholder_is_replaced_with_a_real_url(db, sent):
    """The fix. Delete the two added lines and this goes red."""
    _mail_settings(db)
    _install(db, "gig_booked",
             '<html><body><p>hi</p>'
             '<a href="{{unsubscribe_url}}">Turn these off</a></body></html>')
    svc = es.EmailService(db)
    svc.send_notification_email(user_email="a@b.c", user_id=1,
                                notification_type="gig_booked",
                                variables={"x": "1"})
    assert sent, "nothing reached the transport"
    body = _body_of(sent[0])
    assert "{{unsubscribe_url}}" not in body, (
        "the placeholder reached the inbox as literal braces:\n"
        + "\n".join(l for l in body.split("\n") if "unsubscribe_url" in l))
    m = re.search(r'href="([^"]*/api/unsubscribe/[^"]+)"', body)
    assert m, f"no real unsubscribe URL in the body:\n{body[:400]}"
    assert "{{" not in m.group(1)


def test_a_body_that_opts_out_itself_is_not_given_a_second_footer(db, sent):
    """The other half, and the reason this was invisible.

    Once the placeholder resolves to `/api/unsubscribe/...`, the existing
    idempotency test sees it and skips the appended footer -- which is what
    that test was written for ("templates that already have it"). Before the
    fix both appeared, so the reader got two opt-outs, one of them dead.
    """
    _mail_settings(db)
    _install(db, "gig_booked",
             '<html><body><p>hi</p>'
             '<a href="{{unsubscribe_url}}">Turn these off</a></body></html>')
    svc = es.EmailService(db)
    svc.send_notification_email(user_email="a@b.c", user_id=1,
                                notification_type="gig_booked",
                                variables={})
    body = _body_of(sent[0])
    assert body.count("/api/unsubscribe/") == 1, (
        f"{body.count('/api/unsubscribe/')} opt-out links in one body")
    assert "Unsubscribe from this type" not in body, (
        "the generic footer was appended on top of the template's own link")


def test_a_body_without_one_still_gets_the_footer(db, sent):
    """...or the change above would have quietly removed the opt-out from
    every one of the other 89 templates."""
    _mail_settings(db)
    _install(db, "gig_booked", '<html><body><p>hi</p></body></html>')
    svc = es.EmailService(db)
    svc.send_notification_email(user_email="a@b.c", user_id=1,
                                notification_type="gig_booked", variables={})
    body = _body_of(sent[0])
    assert "/api/unsubscribe/" in body
    assert "Unsubscribe from this type" in body


def test_the_senders_dict_is_not_mutated(db, sent):
    """A venue is a TEAM and `billing_mode` builds ONE variables dict for it.

    Writing the token into the caller's dict would hand every later recipient
    the FIRST one's link -- an opt-out that unsubscribes somebody else, which
    is worse than the dead link it replaced. This is why the renderer takes a
    copy.
    """
    _mail_settings(db)
    _install(db, "gig_booked",
             '<html><body><a href="{{unsubscribe_url}}">x</a></body></html>')
    svc = es.EmailService(db)
    shared = {"venue_name": "The Mint"}
    svc.send_notification_email(user_email="a@b.c", user_id=1,
                                notification_type="gig_booked",
                                variables=shared)
    assert "unsubscribe_url" not in shared, (
        "send_notification_email wrote into its caller's dict; the next user "
        "on this venue or band would be sent user 1's opt-out link")

    svc.send_notification_email(user_email="d@e.f", user_id=2,
                                notification_type="gig_booked",
                                variables=shared)
    urls = [re.search(r'href="([^"]+)"', _body_of(m)).group(1) for m in sent]
    assert len(urls) == 2 and urls[0] != urls[1], (
        f"two recipients were sent the same opt-out token: {urls}")


def test_both_live_templates_still_declare_it(db):
    """The regression this came from, pinned at the source.

    If a later edit drops `{{unsubscribe_url}}` from these bodies the fix
    above still passes while the emails lose their own opt-out line -- so the
    declaration is pinned, not just the substitution. Read out of the file,
    which is canonical; the DB is runtime.
    """
    from backend.email_templates import TEMPLATES
    for key in TEMPLATES_USING_IT:
        assert key in TEMPLATES, key
        body = TEMPLATES[key]["body"]
        assert "{{unsubscribe_url}}" in body, (
            f"{key} no longer carries its own opt-out link")
        assert 'href="{{unsubscribe_url}}"' in body, (
            f"{key} uses the variable somewhere other than an href")
