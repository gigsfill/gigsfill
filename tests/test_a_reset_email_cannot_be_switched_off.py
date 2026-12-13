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

import pytest
from sqlalchemy import text

import backend.email_service as es
from backend.email_service import BLAST_OFF_DEFAULTS, MANDATORY_NOTIFICATIONS
from backend.services.dev_mail_hold import ALWAYS_LIVE

# Spelled out rather than taken from the constant: a test that reads the
# list it is checking agrees with any mutation of it.
RECOVERY = frozenset({"password_reset", "email_verification", "verify_email"})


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
