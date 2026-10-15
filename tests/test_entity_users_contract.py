"""/api/entity-users/{type}/{id} returns a BARE ARRAY, and callers must read it.

2026-10-15: artist.edit.js read `body.users` from this endpoint. That key has
never existed — the route ends `return users_list` — so the guard always
failed and the Booking Contact dropdown silently fell back to the logged-in
user alone. A four-member band could not name anyone but the owner as its
booking contact, and the comment above the broken line claimed this exact bug
had been fixed in May.

The shape is asserted here rather than left to a comment, because two files
consume it and they disagreed for five months without anything failing.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROUTE = ROOT / "backend/routes/entity_users.py"


def test_endpoint_returns_a_bare_list():
    """Both handlers hand back the list itself, not an object wrapping it."""
    src = ROUTE.read_text()
    checked = 0
    for handler in ("def get_artist_users", "def get_venue_users"):
        i = src.find(handler)
        if i < 0:
            continue
        checked += 1
        nxt = src.find("\n@router", i)
        body = src[i:nxt if nxt > 0 else len(src)]
        assert "return users_list" in body, (
            f"{handler} no longer returns the bare list. Every caller unpacks "
            f"it as an array (entity-users.js, artist.edit.js) -- change them "
            f"too, or the Booking Contact dropdown silently shows one person.")
        assert not re.search(r"return\s*\{\s*[\"\']users[\"\']", body), (
            f"{handler} now wraps the list in a `users` key; callers read a "
            f"bare array")
    assert checked == 2, f"expected both handlers, found {checked}"


def test_no_caller_reads_a_users_key():
    """The bug, stated so it cannot come back."""
    for js in ("app/static/js/artist.edit.js", "app/static/js/entity-users.js"):
        src = (ROOT / js).read_text()
        i = src.find("/api/entity-users/")
        if i < 0:
            continue
        window = src[i:i + 1200]
        code = "\n".join(l.split("//")[0] for l in window.split("\n"))
        assert "body.users" not in code and "data.users" not in code, (
            f"{js} reads a `users` key off /api/entity-users, which returns a "
            f"bare array — the dropdown will silently show one person")


def test_pending_invitations_are_not_offered_as_a_contact():
    """The endpoint mixes in pending/declined invites with user_id = None.
    They have no account, so they must not be selectable as the person a
    venue is told to call."""
    src = (ROOT / "app/static/js/artist.edit.js").read_text()
    i = src.index("async function initBookingContact")
    body = src[i:i + 2600]
    assert "u.user_id" in body and "filter" in body, (
        "initBookingContact no longer filters out entries without a user_id; "
        "a pending invitation can be chosen as the booking contact")
