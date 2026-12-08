"""A blank SMTP password is the CORRECT production state, so no sender
may refuse to send because of it.

2026-12-08, the owner: *"i just created a demo request on homepage. it
successfully went through, shows up on admin page. but i did not
receive an email alerting me of request"*.

The journal said it outright:

    WARNING:gigsfill.demo_requests:SMTP not configured
      - skipping demo-request email
    INFO:gigsfill.demo_requests:[DEMO_REQUEST] new #99010 ...

`platform_email_password` is EMPTY, and that is right: production sends
over the Zoho Mail HTTPS API because DigitalOcean blocks outbound SMTP,
and that path authenticates with OAuth from `.env` and never reads the
setting. Only the SMTP fallback does. So a guard demanding a password
refuses to send while the transport that would have worked is never
reached -- and the comment four lines below the offending guard already
said the production path was the Zoho API.

`email_service.transport_needs_password()` exists for exactly this and
the trap had already been found FOUR times (see its docstring, and the
40-hour outage of 2026-10-14). These were the fifth: one guard in
`demo_requests.py` gating ALL 21 of that module's senders, and three in
`contact.py` -- the contact-form admin alert, the prospect-reply admin
alert, and `_send_reply_email`, which is the admin's REPLY to whoever
wrote in. None of the four had ever delivered a message: `email_log`
began on 2026-11-13 and holds not one row from either module.

WHY THE EXISTING SWEEP MISSED THEM, which is the part worth keeping.
`test_per_lineup_pay.py` already sweeps for this and is careful about
two shapes -- but it matches LINES, with a pattern naming
`smtp_pass*` / `email_pass*` / `settings['password']` /
`self.smtp_password`. These four spell it `smtp.get("password")`, which
is none of those; and the CORRECT form spans two lines, with the
transport check on the first and the password test on the second, so a
line sweep cannot even see its own exemption. The sweep below reads the
AST and takes each `if`'s whole test expression as source, so the
spelling of the receiver and the line breaks both stop mattering.

Nothing here sends mail: the transport is intercepted.
"""
import ast
import pathlib
import re

import pytest

BACKEND = pathlib.Path(__file__).resolve().parent.parent / "backend"

# `smtp_pass`, `email_password`, `self.smtp_password`, `cfg['password']`,
# `smtp.get("password")` -- the receiver is deliberately not named, so a
# sixth copy cannot hide behind a new variable name.
PW_RE = re.compile(r"smtp_pass\w*|email_pass\w*|self\.smtp_password"
                   r"|(?:\[|\.get\(\s*)['\"]password['\"]")
CONSULTS = ("transport_needs_password", "_needs_pw()")
# Reading a mailbox genuinely needs a credential; sending does not.
IMAP_REASON = "IMAP needs a real password"


def _password_conditions():
    """Every `if` whose test mentions a mail password, as (file, line,
    source, consults_transport).

    A BARE truthiness test is skipped: `if settings.get('smtp_password'):`
    in `email_service` CHOOSES which stored value to use and its body
    assigns. An offender is a compound condition whose body returns or
    skips -- so requiring a BoolOp/UnaryOp is what separates "pick a
    value" from "refuse to send".
    """
    out = []
    for f in sorted(BACKEND.rglob("*.py")):
        src = f.read_text()
        try:
            tree = ast.parse(src)
        except SyntaxError:                      # pragma: no cover
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.If):
                continue
            if not isinstance(node.test, (ast.BoolOp, ast.UnaryOp)):
                continue
            seg = ast.get_source_segment(src, node.test) or ""
            if not PW_RE.search(seg):
                continue
            flat = " ".join(seg.split())
            # The IMAP exemption is a TRAILING COMMENT, which
            # `get_source_segment` of the test expression does not
            # include -- so the raw source lines the condition spans are
            # carried too, or the one legitimate guard in the tree reads
            # as an offender and the exemption can never be stated.
            lines = src.split("\n")[node.lineno - 1:(node.end_lineno or node.lineno)]
            raw = " ".join(" ".join(lines).split())
            out.append((str(f.relative_to(BACKEND.parent)), node.lineno, flat,
                        any(c in flat for c in CONSULTS), raw))
    return out


def test_the_sweep_can_see_a_password_guard_at_all():
    """The PRESENCE half. Four absence assertions below are worthless if
    the pattern or the AST walk silently stops matching -- this repo has
    shipped that twice."""
    found = _password_conditions()
    assert len(found) >= 15, (
        "the sweep found only %d password guards; it used to find ~24, so the "
        "pattern or the walk is broken and the checks below are vacuous"
        % len(found))
    # The four from this incident must be among them, by their own spelling.
    spellings = {f"{f}:{l}": seg for f, l, seg, _, _ in found}
    for mod in ("backend/routes/demo_requests.py", "backend/routes/contact.py"):
        assert any(k.startswith(mod) for k in spellings), (
            f"{mod}'s guard is not being seen by the sweep at all")
    # And the `smtp.get("password")` spelling specifically, which is the
    # one the older line-based sweep cannot match.
    assert any('.get("password")' in seg or ".get('password')" in seg
               for _, _, seg, _, _ in found), \
        "the .get(\"password\") spelling is no longer matched"


def test_no_sender_refuses_to_send_over_a_blank_password():
    offenders = [
        f"{f}:{l}: {seg[:110]}"
        for f, l, seg, consults, raw in _password_conditions()
        if not consults and IMAP_REASON not in raw
    ]
    assert not offenders, (
        "these refuse to send when the SMTP password is blank, which is the "
        "correct production state -- the Zoho HTTPS API authenticates with "
        "OAuth and never reads it. Call "
        "`email_service.transport_needs_password()` in the same condition, "
        "or state on the line why a real password is genuinely needed:\n  "
        + "\n  ".join(offenders))


def test_the_transport_check_follows_zoho(monkeypatch):
    """`transport_needs_password` is the whole hinge, so pin both answers."""
    from backend.services import zoho_mail
    import backend.email_service as es

    monkeypatch.setattr(zoho_mail, "is_configured", lambda: True)
    assert es.transport_needs_password() is False, \
        "with the Zoho API configured, no SMTP password is needed"

    monkeypatch.setattr(zoho_mail, "is_configured", lambda: False)
    assert es.transport_needs_password() is True, \
        "with Zoho unconfigured the SMTP fallback is live and does need one"


# ── the four senders, with the transport intercepted ─────────────────────
#
# A guard is only interesting if the thing behind it is reached. These
# call the real senders with a blank password and assert the message got
# as far as `_smtp_send`. Nothing leaves the machine.

@pytest.fixture
def intercept(monkeypatch):
    sent = []
    import backend.email_service as es
    monkeypatch.setattr(es, "_smtp_send",
                        lambda host, port, user, pw, msg, **k: sent.append(msg))
    monkeypatch.setattr(es, "transport_needs_password", lambda: False)
    return sent


BLANK = {"server": "smtp.zoho.com", "port": 587, "username": "booking@gigsfill.com",
         "password": "", "from_email": "booking@gigsfill.com", "from_name": "GigsFill"}


def test_the_demo_request_admin_alert_goes_out(intercept):
    from backend.routes import demo_requests as dr
    ok = dr._send_email_via_smtp(BLANK, "admin@gigsfill.com",
                                 "[Demo Request] J CartaTest", "<p>hi</p>")
    assert ok is True and len(intercept) == 1, \
        "the demo-request admin alert is still being skipped"
    assert intercept[0]["To"] == "admin@gigsfill.com"


def test_the_contact_form_admin_alert_goes_out(intercept):
    from backend.routes import contact
    msg = {"id": 1, "name": "A Person", "email": "p@example.com",
           "subject": "Hello", "message": "Body", "created_at": "2026-12-08 18:05:07"}
    assert contact._send_admin_notification(BLANK, "admin@gigsfill.com", msg,
                                            "https://gigsfill.com") is True
    assert len(intercept) == 1


def test_the_prospect_reply_admin_alert_goes_out(intercept):
    from backend.routes import contact
    row = {"id": 2, "name": "A Person", "email": "p@example.com",
           "subject": "Re: Hello", "message": "Body",
           "created_at": "2026-12-08 18:05:07"}
    assert contact._send_admin_prospect_reply_notification(
        BLANK, "admin@gigsfill.com", row, "their reply",
        "https://gigsfill.com") is True
    assert len(intercept) == 1


def test_the_admins_reply_reaches_the_person_who_wrote_in(intercept):
    """The one that is not an internal alert: somebody writes in, admin
    replies from the panel, and the reply was never delivered."""
    from backend.routes import contact
    row = {"id": 3, "name": "A Person", "email": "p@example.com",
           "subject": "Hello", "message": "Body",
           "created_at": "2026-12-08 18:05:07"}
    assert contact._send_reply_email(
        BLANK, row, "p@example.com", "A Person", "here is your answer",
        "admin@gigsfill.com", "https://gigsfill.com/r/abc") is True
    assert len(intercept) == 1
    assert intercept[0]["To"] == "p@example.com"
