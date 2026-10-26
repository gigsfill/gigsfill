"""Endpoints that read private data or send mail must require a session.

Audited 2026-10-26, prompted by real visitors arriving on the site. Three
holes, all found by listing routes whose signature declares no auth
dependency and then actually calling them:

  * GET  /api/venues/{id}/invitations — returned every invited artist's
    EMAIL ADDRESS, the inviter's name and their personal message, to anyone.
    An email-harvesting endpoint: walk venue ids, collect addresses.

  * POST /api/recommend — an open email relay. Recipient, message and even
    the claimed sender came from the request body; no session, no rate
    limit; it then sent mail from the platform address. Nothing had called
    it since Jun 2026, when the UI moved to the authenticated
    /api/affiliate/recommend. Retired with 410.

  * POST /api/venues/{id}/resend-invitation/{id} — no session. The
    recipient comes from the stored row so it was not a relay, but anyone
    could walk ids and repeatedly re-send real invitations to real artists.

The lesson generalises: a route added to main.py rather than a router is
easy to write without the `user=Depends(get_current_user)` that every
router module uses by habit. All three were in main.py.
"""

import inspect
import pytest

from backend.main import app


def _route(path, method="GET"):
    for r in app.routes:
        if getattr(r, "path", None) == path and method in (getattr(r, "methods", None) or ()):
            return r
    raise AssertionError(f"route not found: {method} {path}")


def _declares_auth(route):
    sig = inspect.signature(route.endpoint)
    return any(
        "Depends" in str(p.default)
        and any(k in str(p.default) for k in ("get_current_user", "check_admin"))
        for p in sig.parameters.values()
    )


def test_the_invitee_email_list_requires_a_session():
    assert _declares_auth(_route("/api/venues/{venue_id}/invitations")), \
        "this returns invited artists' email addresses"


def test_invitation_resend_requires_a_session():
    assert _declares_auth(
        _route("/api/venues/{venue_id}/resend-invitation/{invitation_id}", "POST")), \
        "this sends real email to a real person"


def test_the_open_email_relay_is_gone():
    """It must not merely be unused — an unauthenticated sender that still
    works is one forgotten frontend call away from being live again."""
    src = inspect.getsource(_route("/api/recommend", "POST").endpoint)
    assert "410" in src, "/api/recommend must refuse rather than send"
    assert "smtplib" not in src, "the routed handler must not retain a send path"


def test_venue_scoped_routes_in_main_use_the_shared_access_check():
    """check_venue_access also rejects tombstoned venues; a hand-rolled
    ownership test in main.py would miss that."""
    for path, method in (("/api/venues/{venue_id}/invitations", "GET"),
                         ("/api/venues/{venue_id}/resend-invitation/{invitation_id}", "POST")):
        src = inspect.getsource(_route(path, method).endpoint)
        assert "check_venue_access" in src, f"{method} {path} should use the shared helper"


# ── Constant-time token comparison ────────────────────────────────────────
#
# Audited 2026-10-26: five secret-token checks used a plain == / !=, and
# hmac.compare_digest appeared nowhere in the codebase. A plain compare
# returns as soon as two bytes differ, so its duration leaks how much of the
# token was correct.
#
# Honest about severity: against a 128-bit token over the public internet
# this is not realistically exploitable — network jitter dwarfs the signal.
# It is pinned because the next token added might be shorter, or compared
# somewhere tighter, and because the correct idiom costs one line.

from backend.utils import tokens_match


def test_tokens_match_is_constant_time():
    import inspect, backend.utils as u
    src = inspect.getsource(u.tokens_match)
    assert "compare_digest" in src


def test_tokens_match_rejects_empty_and_none_without_raising():
    """Call sites read it as a plain boolean; it must never throw."""
    for a, b in (("", "x"), (None, "x"), ("x", None), (None, None), ("", "")):
        assert tokens_match(a, b) is False


def test_tokens_match_accepts_only_an_exact_match():
    tok = "a" * 32
    assert tokens_match(tok, tok) is True
    assert tokens_match(tok[:-1] + "b", tok) is False
    assert tokens_match(tok[:-1], tok) is False          # truncated
    assert tokens_match(tok + "a", tok) is False         # extended


def test_no_secret_token_is_compared_with_a_plain_operator():
    """The whole point: a new == on a token should fail the build."""
    import re, pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / "backend"
    bad = []
    pat = re.compile(r"(token|signature|digest)\s*(==|!=)\s*(?!None)\w")
    for p in root.rglob("*.py"):
        for i, line in enumerate(p.read_text(errors="replace").split("\n"), 1):
            s = line.strip()
            if s.startswith("#") or "compare_digest" in s or "tokens_match" in s:
                continue
            if pat.search(s):
                bad.append(f"{p.relative_to(root)}:{i}  {s[:80]}")
    assert not bad, "compare secret tokens with tokens_match():\n  " + "\n  ".join(bad)
