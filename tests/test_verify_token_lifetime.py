"""The email-verification link lives for 30 days.

2026-11-06. It was 72 hours. Four artists who signed up in October never got
into the app at all, and the links resent to them around Oct 26 were dead by
Oct 29 — one was still trying on Nov 4, six days after hers expired. 72h is
fine for an audience that reads email daily; this one does not.

These tests assert the BEHAVIOUR (a two-week-old token still works), not
just the constant, and they pin the password-reset window separately so a
future "make the links last longer" change cannot quietly drag it along.
"""
import pytest
from itsdangerous import SignatureExpired
from itsdangerous.timed import TimestampSigner

from backend.routes import auth


def _token_aged(days):
    """A real verify token, signed `days` ago.

    The timestamp is stamped by `TimestampSigner.get_timestamp` — on the
    SIGNER, not the serializer. An earlier version of this helper overrode it
    on the serializer subclass, which itsdangerous never calls, so every
    "aged" token came out fresh and the age assertions below all passed
    without testing anything. Only the 31-day case failed, which is how the
    hole was found. Patch the signer.
    """
    real = TimestampSigner.get_timestamp
    try:
        TimestampSigner.get_timestamp = (
            lambda self, _r=real, _d=days: int(_r(self) - _d * 86400))
        return auth._verify_serializer.dumps(
            {"uid": 123, "email": "someone@example.com"})
    finally:
        TimestampSigner.get_timestamp = real


def _load(token):
    return auth._verify_serializer.loads(token, max_age=auth.VERIFY_TOKEN_MAX_AGE)


def test_a_link_two_weeks_old_still_verifies():
    """The case that was failing in production: somebody who gets round to
    it the following week."""
    payload = _load(_token_aged(14))
    assert payload["uid"] == 123


def test_a_link_four_days_old_still_verifies():
    """Dead under the old 72-hour window. This is the regression."""
    assert _load(_token_aged(4))["uid"] == 123


def test_a_link_twentynine_days_old_still_verifies():
    assert _load(_token_aged(29))["uid"] == 123


def test_a_link_older_than_thirty_days_is_refused():
    """It is longer, not unlimited — the token still expires."""
    with pytest.raises(SignatureExpired):
        _load(_token_aged(31))


def test_the_window_is_thirty_days():
    assert auth.VERIFY_TOKEN_MAX_AGE == 30 * 24 * 3600


def test_password_reset_stays_at_one_hour():
    """A verify link proves control of a mailbox and grants no access; a
    reset token grants access. Lengthening this one would be a real
    weakening, so it is pinned apart from the change above."""
    assert auth.RESET_TOKEN_MAX_AGE == 3600


def test_the_email_copy_cannot_disagree_with_the_constant():
    """The number used to appear in five places and drifted. The sentence in
    the inline verification email is derived from the constant now."""
    assert auth.VERIFY_TOKEN_MAX_AGE_HUMAN == "30 days"
    days = auth.VERIFY_TOKEN_MAX_AGE // 86400
    assert auth.VERIFY_TOKEN_MAX_AGE_HUMAN == f"{days} days"


def test_the_db_backed_templates_state_the_same_window():
    """`email_verify` and `welcome` are static strings in a dict, so they
    cannot derive it and must be edited by hand. If this fails, one of them
    is now lying to the recipient."""
    from backend.email_templates import TEMPLATES
    for key in ("email_verification", "welcome"):
        body = TEMPLATES[key]["body"]
        assert "72 hours" not in body, f"{key} still promises 72 hours"
        if "expires in" in body:
            assert "30 days" in body, f"{key} does not state the real window"
