"""A fallback gated on an exception cannot see a refusal that RETURNS.

2026-12-19, found while following the account-recovery thread upstream.

`/api/forgot-password` sent the reset through
`EmailService.send_notification_email` and, in an `except` arm, fell back
to `_send_reset_email_direct` -- a complete, working, hand-built reset
email sitting twenty lines below it. The comment on that arm read "Fall
back to direct SMTP send if email template doesn't exist".

It could not fire for that reason, or for any reason but a raise.
`send_notification_email` signals every refusal by RETURNING FALSE:

    if not self.enabled:                       -> False
    if not user_has_email_enabled(...):        -> False
    template = self.get_template(...)
    if not template:                           -> False   <- the named one

and `get_template` swallows its own query errors into a `None`, so even a
failing SELECT arrives as False rather than as an exception. The route
then returned its usual *"If an account exists with that email, a reset
link has been sent."* -- by design, to prevent enumeration -- having sent
nothing, with one INFO line as the only trace. That is precisely the
lockout the May 2026 audit comment in this same function was written to
stop: "user retried, hit rate limit, locked out, never knew why".

The proof that this is a defect rather than a reading is in the same
file. `_send_verification_email`, the sibling recovery sender, captures
the value and branches on it:

    sent = email_service.send_notification_email(...)
    ...
    if sent: return
    # Fallback: send directly via SMTP (template missing or send failed)

One of two call sites written correctly is this repo's standing shape for
such a defect -- the contract-resend idempotency key, the support-ticket
link, `routes/contracts.py`'s lone cleared dedup key. A sweep of the tree
found exactly ONE exception-gated fallback around this sender, which is
why this file is narrow.

Falling back on a false return is safe for THIS type and must not be read
as a general licence. `password_reset` is in `MANDATORY_NOTIFICATIONS`, so
the preference arm cannot be what returned False; and no `venue_id` is
passed, so neither can the demo-venue redirect. A false return here
therefore means nothing was sent -- never that somebody opted out. On a
type without both of those properties the same change would mail a person
who had asked not to be mailed, which is why the test below pins the
carve-out as well as the branch.

Both halves are needed. The behavioral one intercepts the TRANSPORT
rather than `_send_reset_email_direct`, so it fails both when the
fallback is never reached and when it is reached and refuses. The AST one
is here because reverting the fix -- moving the call back inside the
handler -- leaves every source-text assertion about "is the fallback
there?" perfectly green: both shapes contain the same call on the same
line. The property is WHERE it sits, not THAT it exists, the same reason
`tests/test_the_delete_commits_before_it_mails.py` pins a position.
"""
import ast
import inspect
import types

import pytest
from sqlalchemy import text

import backend.routes.auth as auth

# The route carries slowapi's rate-limit decorator, which refuses anything
# but a real starlette Request. The limiter is not what is under test, so
# these call the undecorated function; `functools.wraps` is also why
# `inspect.getsource` below reads the real body.
_forgot = auth.forgot_password.__wrapped__


# --------------------------------------------------------------------------
# behavioral: a reset with no template behind it must still go out
# --------------------------------------------------------------------------

def _seed_user(db, email="locked@example.com"):
    db.execute(text(
        "INSERT INTO users (first_name, last_name, email, password) "
        "VALUES ('Dana', 'Reyes', :e, 'x')"), {"e": email})
    db.commit()
    return email


def _wire(db, monkeypatch):
    """Point the route at the test session and capture the TRANSPORT.

    The route opens its own `SessionLocal()`, so the session has to be
    swapped rather than injected, and `close()` is neutered because the
    route closes it in a `finally` while the test still reads from it.

    `_needs_pw` is forced False to model production, where the Zoho Mail
    HTTPS API authenticates with OAuth and `platform_email_password` is
    legitimately BLANK. The password is left empty on purpose: a guard
    that refuses to send over an empty one is this repo's own recurring
    outage (five times now, the 40-hour one of 2026-10-14 among them), so
    the fallback is exercised in exactly the state production is in.
    """
    monkeypatch.setattr(auth, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None, raising=False)
    monkeypatch.setattr(auth, "_needs_pw", lambda: False)

    sent = []
    import backend.email_service as es
    monkeypatch.setattr(es, "_smtp_send",
                        lambda *a, **k: sent.append(a[4] if len(a) > 4 else None) or True)

    db.execute(text(
        "INSERT OR REPLACE INTO platform_settings (setting_key, setting_value) "
        "VALUES ('platform_email', 'booking@gigsfill.com')"))
    db.commit()
    return sent


def test_a_missing_template_still_sends_a_reset(db, monkeypatch):
    """The condition the old comment named, and the one it could not see.

    Nothing between the route and the transport is stubbed, so this fails
    both when the fallback is never reached and when it is reached and
    refuses -- a stub on `_send_reset_email_direct` could only see the
    first.
    """
    email = _seed_user(db)
    sent = _wire(db, monkeypatch)

    # No `password_reset` row: `get_template` returns None and
    # `send_notification_email` returns False WITHOUT raising.
    db.execute(text("DELETE FROM email_templates WHERE template_key = 'password_reset'"))
    db.commit()

    _forgot(types.SimpleNamespace(), {"email": email})

    assert sent, (
        "forgot_password sent nothing: with no password_reset template, "
        "send_notification_email returns False rather than raising, so a "
        "fallback in an `except` arm never runs -- and the route still "
        "answers 'If an account exists with that email, a reset link has "
        "been sent.', so nobody finds out"
    )
    msg = sent[-1]
    assert msg is not None and msg["To"] == email, \
        f"the fallback sent something, but not to {email}: {msg and msg['To']}"
    assert "reset" in (msg["Subject"] or "").lower(), \
        f"the fallback sent the wrong message: {msg['Subject']!r}"


def test_a_disabled_service_still_sends_a_reset(db, monkeypatch):
    """`self.enabled` False is the second RETURNING refusal, not a raise."""
    email = _seed_user(db, "off@example.com")
    _wire(db, monkeypatch)

    import backend.email_service as es
    monkeypatch.setattr(es.EmailService, "send_notification_email",
                        lambda self, **k: False)

    called = []
    monkeypatch.setattr(auth, "_send_reset_email_direct",
                        lambda *a, **k: called.append(a))

    _forgot(types.SimpleNamespace(), {"email": email})
    assert called, "a False return from the template path must reach the fallback"


def test_a_successful_template_send_does_not_also_fall_back(db, monkeypatch):
    """Or every reset mails twice -- the opposite failure, equally bad."""
    email = _seed_user(db, "fine@example.com")
    _wire(db, monkeypatch)

    import backend.email_service as es
    monkeypatch.setattr(es.EmailService, "send_notification_email",
                        lambda self, **k: True)

    called = []
    monkeypatch.setattr(auth, "_send_reset_email_direct",
                        lambda *a, **k: called.append(a))

    _forgot(types.SimpleNamespace(), {"email": email})
    assert not called, (
        "the fallback ran after a successful templated send -- the user gets "
        "two reset emails with two different links"
    )


def test_a_raise_still_reaches_the_fallback(db, monkeypatch):
    """The arm that always worked must keep working."""
    email = _seed_user(db, "boom@example.com")
    _wire(db, monkeypatch)

    import backend.email_service as es

    def _boom(self, **k):
        raise RuntimeError("smtp exploded")

    monkeypatch.setattr(es.EmailService, "send_notification_email", _boom)

    called = []
    monkeypatch.setattr(auth, "_send_reset_email_direct",
                        lambda *a, **k: called.append(a))

    _forgot(types.SimpleNamespace(), {"email": email})
    assert called, "an exception must still reach the fallback"


# --------------------------------------------------------------------------
# structural: the fallback must not be INSIDE the handler again
# --------------------------------------------------------------------------

def _fallback_calls(fn):
    """Every `_send_reset_email_direct(...)` call, with whether it sits in
    an `except` arm of the function."""
    tree = ast.parse(inspect.getsource(fn).lstrip())
    out = []

    def walk(node, in_handler):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Call):
                f = child.func
                name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
                if name == "_send_reset_email_direct":
                    out.append(in_handler)
            if isinstance(node, ast.Try) and child in node.handlers:
                walk(child, True)
            else:
                walk(child, in_handler)

    walk(tree, False)
    return out


def test_the_fallback_is_not_gated_on_an_exception():
    calls = _fallback_calls(auth.forgot_password)
    assert calls, "forgot_password no longer calls _send_reset_email_direct at all"
    assert not any(calls), (
        "the reset fallback is back inside an `except` arm. Every refusal "
        "send_notification_email makes -- service disabled, no template, a "
        "swallowed query error -- RETURNS False rather than raising, so from "
        "there the fallback cannot fire for any of the reasons it exists for. "
        "Branch on the returned value, as _send_verification_email does."
    )


def test_the_return_value_is_actually_read():
    """A captured value nobody tests is the same inert fix."""
    src = inspect.getsource(auth.forgot_password)
    tree = ast.parse(src.lstrip())
    captured = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call):
            f = n.value.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if name == "send_notification_email":
                for t in n.targets:
                    if isinstance(t, ast.Name):
                        captured.add(t.id)
        # `_sent = bool(send_notification_email(...))`
        if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and \
                getattr(n.value.func, "id", "") == "bool" and n.value.args:
            inner = n.value.args[0]
            if isinstance(inner, ast.Call):
                f = inner.func
                name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
                if name == "send_notification_email":
                    for t in n.targets:
                        if isinstance(t, ast.Name):
                            captured.add(t.id)
    assert captured, (
        "forgot_password discards send_notification_email's return value; a "
        "fallback cannot be reached from a value nobody kept"
    )
    tested = {n.id for n in ast.walk(tree)
              if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    assert captured & tested, (
        f"{captured} is assigned and never read -- the same inertness as a "
        "stale ?v= or a typeof guard that never resolves"
    )


def test_the_type_it_falls_back_for_may_not_be_switched_off():
    """The carve-out is what makes falling back on False safe here.

    If `password_reset` ever left MANDATORY_NOTIFICATIONS, a stored
    `enabled = 0` row would return False from the preference arm and this
    route would then mail the person anyway, over their own choice. The
    branch and the carve-out are one decision.
    """
    from backend.email_service import MANDATORY_NOTIFICATIONS
    assert "password_reset" in MANDATORY_NOTIFICATIONS, (
        "forgot_password falls back on a False return, which is only safe "
        "while the preference arm cannot be the thing that returned False"
    )
