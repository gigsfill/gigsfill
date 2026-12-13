"""Every reason the guard can give has to be a sentence in the trail.

2026-12-13, the owner, reading the user log: *"i see lots of these entries
from other people...concerning that something is wrong?"* The entries read
*"Turned away to the sign-in screen - not signed in"*, and that clause was
printed for EVERY failure, because `auth.guard.js` reported `no_session`
whatever had gone wrong. A 502 while the API restarts, and a phone losing
signal mid-navigation, both filed as somebody not logged in -- about a
session that was very probably intact, `session_token` being httpOnly.

The guard now distinguishes them. This is the half that keeps the two
files in step: `describe()` renders an unmapped `why` as **no clause at
all**, so a reason added in the browser and not here does not fail, it
just silently stops explaining itself -- the same inert shape as a stale
`?v=`.

The JS half is `tests/js/a_bounce_says_why_it_bounced.js`, which drives
the real guard and asserts which reason each failure produces. This one
asserts every such reason ARRIVES somewhere readable, and that they do
not collapse back into one sentence -- a renderer that mapped `network`
to "not signed in" would undo the fix downstream of it while every
browser-side test stayed green.
"""
import re
from pathlib import Path

import pytest

from backend.services.traffic_trails import describe

GUARD = Path(__file__).resolve().parents[1] / "app/static/js/auth.guard.js"


def _code():
    """Comments stripped -- this file's own prose names these reasons."""
    src = GUARD.read_text(encoding="utf-8")
    src = re.sub(r"/\*[\s\S]*?\*/", "", src)
    return "\n".join(l for l in src.split("\n") if not l.lstrip().startswith("//"))


def _statements(code, anchor, enders=";"):
    """From each `anchor` to the end of its statement.

    Not a line scan: the guard assigns through a ternary split across two
    lines, so `_why =` and the literal it picks are not on the same one --
    which is exactly how the first draft of this sweep reported that
    `no_session` had disappeared.
    """
    out, at = [], code.find(anchor)
    while at != -1:
        end = len(code)
        for ch in enders:
            j = code.find(ch, at)
            if j != -1:
                end = min(end, j)
        out.append(code[at:end])
        at = code.find(anchor, at + 1)
    return out


def _reasons():
    """Every `why` the guard can emit, read out of the guard itself."""
    code = _code()
    found = set()
    for stmt in _statements(code, "_why") + _statements(code, "__gfAuthBounce("):
        for lit in re.findall(r"""['"]([a-z][a-z_]*)['"]""", stmt):
            if not lit.endswith("_"):          # `'server_'` is a prefix
                found.add(lit)
    # `'server_' + res.status` is a family, not a literal. Represent it.
    if re.search(r"""['"]server_['"]\s*\+""", code):
        found.add("server_502")
    found.discard("login")                     # the DESTINATION, not a reason
    found.discard("verify_email")
    return found


def _row(why, page="not-a-real-page.html"):
    """`page` defaults to one `APP_PAGE_NAMES` does not know, so the detail
    is the REASON CLAUSE ALONE.

    With a real page the detail reads "tried their profile - not signed
    in", and a bare `assert detail` then passes on the page half even when
    the reason renders as nothing -- a mutation deleting the `server_*`
    arm survived exactly that way."""
    return {"event_type": "auth_bounce",
            "event_data": '{"to": "login", "why": "%s", "from": "%s"}' % (why, page)}


def test_the_guard_still_gives_several_reasons():
    """A sweep that finds nothing passes everything below it."""
    found = _reasons()
    assert len(found) >= 5, sorted(found)
    assert "no_session" in found
    assert "server_502" in found, (
        "the server_* family vanished from auth.guard.js -- a 5xx is back to "
        "reading as 'not signed in'")


@pytest.mark.parametrize("why", sorted(_reasons()))
def test_every_reason_renders_a_clause(why):
    head, detail = describe(_row(why))
    assert head, why
    assert detail, (
        f"`{why}` renders no reason at all -- describe() drops an unmapped "
        f"value silently, so the trail just stops explaining itself")
    assert why not in detail, (
        f"`{why}` is being printed raw; it needs a sentence")


def test_only_a_real_401_says_not_signed_in():
    """The whole point. If a second reason says this, the fix is undone in
    the renderer while the browser-side tests stay green."""
    says = [w for w in sorted(_reasons())
            if "not signed in" in (describe(_row(w))[1] or "")]
    assert says == ["no_session"], says


def test_the_reasons_do_not_collapse_into_one_sentence():
    seen = {}
    for w in sorted(_reasons()):
        detail = describe(_row(w))[1]
        assert detail not in seen, (
            f"`{w}` and `{seen.get(detail)}` render identically: {detail!r}")
        seen[detail] = w


def test_a_server_error_names_the_status():
    detail = describe(_row("server_502"))[1]
    assert "502" in detail, detail


def test_the_page_they_tried_is_still_named():
    """The other half of the detail, which the default row above drops."""
    head, detail = describe(_row("no_session", page="user-profile.html"))
    assert detail and "not signed in" in detail
    assert "tried" in detail, detail


def test_an_unknown_reason_still_renders_the_event():
    """Degrade, never raise: an older row, or one from a newer guard, is
    still a bounce worth showing."""
    head, detail = describe(_row("something_new"))
    assert head and "sign-in screen" in head
    assert detail is None or "something_new" not in detail
