"""A link in an email must reach a PAGE, carrying what that page reads.

`support_ticket_received` is the email EVERY support ticket sends, and the
first one -- the confirmation for whoever just pressed Help or Send Feedback
in the user menu. Its "View My Ticket" button was built as

    f"{base_url}/api/support/ticket/{ticket_id}"

which is the API endpoint rather than the page, and carries no `token`, so
`_validate_support_token` refused it and the button landed on a raw
`{"detail": "Invalid or expired link"}`.

`routes/admin.py`'s reply sender has always built the right shape,

    f"{_base}/app/support-ticket.html?id={ticket_id}&token={ticket_token}"

which is the shape of this defect rather than an accident: one of two call
sites fixed, the other left, the same asymmetry as the contract-resend
idempotency key (CLAUDE.md). The broken one is the one on the path a user
reaches first, and the working one only fires if an admin replies.

Nothing had hit it: `support_tickets` holds zero rows. That is the usual
reason a defect like this is still here, not evidence it was not one -- the
Help and Send Feedback buttons sit in the user menu on nine pages.

Two properties, and the second is the one that cannot be faked. The URL has
to name the page and carry every parameter the page reads -- read OUT of
`support-ticket-init.js` rather than listed here, so a parameter added there
fails this instead of being silently absent from the mail. And the token in
it has to be one `_validate_support_token` accepts, which is the half a
source assertion cannot see: a URL with a `token=` computed from the wrong
email is perfectly well-formed and refused at the door.
"""
import inspect
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException

from backend.main import (
    _support_token,
    _validate_support_token,
    submit_support_ticket,
)

APP = Path(__file__).resolve().parents[1] / "app"
PAGE = "/app/support-ticket.html"


def _params_the_page_reads():
    """The query parameters `support-ticket-init.js` requires, from the JS."""
    js = (APP / "static" / "js" / "support-ticket-init.js").read_text(encoding="utf-8")
    js = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
    js = re.sub(r"(?m)^\s*//.*$", "", js)
    names = set(re.findall(r"params\.get\(['\"](\w+)['\"]\)", js))
    assert names, "read no params out of support-ticket-init.js -- the sweep is blind"
    return names


def test_the_page_reads_id_and_token():
    """Presence half: the set this test measures against is not empty."""
    assert _params_the_page_reads() == {"id", "token"}


def test_the_confirmation_email_links_to_the_page_not_the_endpoint():
    src = inspect.getsource(submit_support_ticket)
    assert PAGE in src, (
        "the ticket confirmation email does not build a link to "
        f"{PAGE} -- a button that opens an API endpoint shows a user raw JSON")
    assert "/api/support/ticket/{ticket_id}\"" not in src.replace(" ", ""), (
        "the bare API path is still being used as a link")


def test_that_link_carries_every_parameter_the_page_reads():
    src = inspect.getsource(submit_support_ticket)
    url = src[src.index(PAGE):]
    url = url[:url.index("\n\n")] if "\n\n" in url else url
    for name in sorted(_params_the_page_reads()):
        assert f"{name}=" in url, (
            f"the link omits `{name}=`, which support-ticket.html requires -- "
            "the page renders 'Invalid link' and never calls the API")


def test_the_token_in_that_link_is_one_the_door_accepts():
    """The half no source assertion reaches.

    A `token=` built from the wrong inputs is a well-formed URL that 403s.
    The sender and the validator must agree on (ticket id, stored email).
    """
    tid, email = 100001, "Someone@Example.com"
    ticket = (tid, email, "Someone", "help", "subj", "body", "open",
              datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"))
    _validate_support_token(ticket, _support_token(tid, email))  # must not raise

    with pytest.raises(HTTPException) as e:
        _validate_support_token(ticket, _support_token(tid, "other@example.com"))
    assert e.value.status_code == 403

    with pytest.raises(HTTPException) as e:
        _validate_support_token(ticket, "")
    assert e.value.status_code == 403, "an empty token must not open a ticket"


def test_an_expired_ticket_is_still_refused():
    """The 30-day TTL, so a fix to the link cannot quietly widen access."""
    tid, email = 100002, "a@b.test"
    old = (datetime.utcnow() - timedelta(days=31)).strftime("%Y-%m-%d %H:%M:%S")
    ticket = (tid, email, "A", "help", "s", "b", "open", old)
    with pytest.raises(HTTPException) as e:
        _validate_support_token(ticket, _support_token(tid, email))
    assert e.value.status_code == 403


def test_the_admin_reply_sender_still_builds_the_same_shape():
    """The reference this fix was written against."""
    from backend.routes import admin as admin_mod
    src = Path(inspect.getsourcefile(admin_mod)).read_text(encoding="utf-8")
    hits = [ln for ln in src.splitlines() if PAGE in ln]
    assert hits, f"{PAGE} is no longer built in routes/admin.py"
    for ln in hits:
        assert "id=" in ln and "token=" in ln, (
            f"admin.py builds a {PAGE} link missing id= or token=: {ln.strip()}")
