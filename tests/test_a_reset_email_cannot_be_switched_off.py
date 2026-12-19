"""A preference may not lock somebody out of their own account.

2026-12-13. A real artist hit the sign-in screen repeatedly over two weeks
with no failed login attempts and no reset ever requested, which sent me
through the recovery path looking for what could stop it. Nothing was
stopping it -- but one thing could, silently, for ever.

`send_notification_email` asks `user_has_email_enabled(user_id, type)`
BEFORE it looks for a template, and returns False on a stored
`enabled = 0` row. `/api/forgot-password` answers *"If an account exists
with that email, a reset link has been sent."* either way, by design, so
it cannot report the drop -- and the only trace is an INFO line. One row
in `email_preferences` and the account is unrecoverable by its owner AND
by support.

Nobody has one switched off today; the hole is one row wide and was never
closed. `MANDATORY_NOTIFICATIONS` closes it in the RESOLVER rather than at
the one call site, because `backend/scheduler.py` carries inline gates
reading these same constants -- a carve-out at the call site is a
carve-out one caller deep.

Why not reuse `dev_mail_hold.ALWAYS_LIVE`, which holds the same three keys:
the two answer different questions that happen to agree today. ALWAYS_LIVE
is "do not divert this to the admin while the dev hold is on"; this is "a
user may not turn this off". A send urgent enough to escape the hold is not
therefore one a person may never decline, so a single list would make the
next addition to either silently rewrite the other. What must stay true of
BOTH is pinned below.
"""
import inspect
import re

import pytest
from sqlalchemy import text

import backend.email_service as es
from backend.email_service import BLAST_OFF_DEFAULTS, MANDATORY_NOTIFICATIONS
from backend.services.dev_mail_hold import ALWAYS_LIVE

# Spelled out rather than taken from the constant: a test that reads the
# list it is checking agrees with any mutation of it.
RECOVERY = frozenset({"password_reset", "welcome", "email_verification",
                      "verify_email"})

# Keys on those lists that name no template, each with why it is there
# anyway. `verify_email` has never been a template key -- it is the PAGE key
# in `services/traffic_trails.py` and the handler name in `routes/auth.py` --
# so a reader counting the list was counting one thing that protects
# nothing. Named here rather than deleted, so the exemption is a decision.
ALIAS_ONLY = {
    "verify_email":
        "defensive alias for the verify flow; matches no template_key and "
        "never has, so it protects nothing and costs nothing",
}


def _off(db, user_id, key):
    db.execute(
        text("INSERT INTO email_preferences (user_id, notification_type, enabled) "
             "VALUES (:u, :t, 0)"),
        {"u": user_id, "t": key})
    db.commit()


def test_a_stored_off_row_cannot_suppress_account_recovery(db):
    """The fix. Delete the early return and every one of these flips."""
    svc = es.EmailService(db)
    for key in sorted(RECOVERY):
        _off(db, 1, key)
        assert svc.user_has_email_enabled(1, key) is True, (
            f"{key} was suppressed by a preference row -- that account is "
            f"now unrecoverable, and /api/forgot-password still reports success")


def test_an_ordinary_notification_still_honours_the_switch(db):
    """...or the carve-out is a blanket repeal of email preferences."""
    svc = es.EmailService(db)
    _off(db, 1, "gig_booked")
    assert svc.user_has_email_enabled(1, "gig_booked") is False


def test_the_blast_default_is_unchanged(db):
    """The one subtle behavior in this resolver: no row means ON, except
    for the long-lead blasts. Pinned because the early return is inserted
    directly above it."""
    svc = es.EmailService(db)
    for key in sorted(BLAST_OFF_DEFAULTS):
        assert svc.user_has_email_enabled(1, key) is False, key
    assert svc.user_has_email_enabled(1, "gig_booked") is True


def test_every_recovery_key_is_on_both_lists():
    """The overlap that matters, pinned without merging the lists."""
    assert RECOVERY <= MANDATORY_NOTIFICATIONS, (
        sorted(RECOVERY - MANDATORY_NOTIFICATIONS))
    assert RECOVERY <= ALWAYS_LIVE, sorted(RECOVERY - ALWAYS_LIVE)


def test_the_two_lists_are_not_the_same_object():
    """Separate on purpose -- see the module docstring. Aliasing one to the
    other would make this pass while re-coupling two policies that are free
    to diverge."""
    assert MANDATORY_NOTIFICATIONS is not ALWAYS_LIVE


def test_the_reset_route_sends_a_type_the_list_covers():
    """The join between the fix and the thing it protects. Renaming the key
    in the route alone puts the hole straight back."""
    import backend.routes.auth as auth
    src = inspect.getsource(auth.forgot_password)
    sent = [k for k in MANDATORY_NOTIFICATIONS
            if f'notification_type="{k}"' in src or f"notification_type='{k}'" in src]
    assert sent, (
        "forgot_password does not send any notification_type in "
        f"MANDATORY_NOTIFICATIONS; it sends: {src!r}"[:400])


def test_the_signup_route_sends_a_type_both_lists_cover():
    """The half `RECOVERY` could not see, and the reason `welcome` was
    missing from both lists until 2026-12-19.

    `RECOVERY` above is spelled out so a mutation of the constants cannot
    launder itself -- but that makes it a second copy of the same BELIEF
    about which mail is recovery mail, so it could not notice a recovery
    email nobody had thought of. This reads the type out of the route
    instead. Since the 2026-08-15 merge a new signup receives exactly ONE
    email, `welcome`, and the verify link is its primary CTA;
    `email_verification` is only the re-send. So the lists covered the
    recovery mail a user can ASK for and not the one they are given.
    """
    import backend.routes.auth as auth
    src = inspect.getsource(auth.signup)
    sent = {m for m in re.findall(r'notification_type\s*=\s*["\']([a-z_]+)["\']', src)}
    assert sent, "signup sends no notification_type at all -- read the route"
    for key in sorted(sent):
        assert key in MANDATORY_NOTIFICATIONS, (
            f"signup sends `{key}`, which a stored `enabled = 0` row can "
            "suppress -- that is the only verification link a new account "
            "ever gets")
        assert key in ALWAYS_LIVE, (
            f"signup sends `{key}`, which the dev mail hold would divert to "
            "the admin -- a real signup could then never verify")


def test_every_key_on_those_lists_names_a_template_or_is_a_named_alias():
    """A key that matches no template protects nothing.

    Reading the count as coverage is the mistake: both lists held
    `verify_email`, which has never been a `template_key`. The authority is
    `email_templates.TEMPLATES`, not either list.
    """
    from backend.email_templates import TEMPLATES
    for name, lst in (("MANDATORY_NOTIFICATIONS", MANDATORY_NOTIFICATIONS),
                      ("ALWAYS_LIVE", ALWAYS_LIVE)):
        for key in sorted(lst):
            if key in TEMPLATES:
                continue
            assert key in ALIAS_ONLY, (
                f"{name} carries `{key}`, which matches no template in "
                "email_templates.TEMPLATES. Either the sender renamed it -- "
                "in which case the carve-out is now protecting nothing -- or "
                "it is a deliberate alias and belongs in ALIAS_ONLY with a "
                "reason")
            assert len(ALIAS_ONLY[key]) > 40, f"{key}: a reason, not a label"

    for key in ALIAS_ONLY:
        assert key in MANDATORY_NOTIFICATIONS or key in ALWAYS_LIVE, (
            f"ALIAS_ONLY names `{key}`, which is on neither list -- a stale "
            "exemption hides the next phantom key")
