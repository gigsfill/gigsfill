"""The showcase PAGE does not dead-end the day after the deadline.

2026-11-21, the owner: *"deadline past, we should still tally responses if
people act. deadline is more for artist to have actionable data."*

The server refusing (a 410 from `public_rsvp`) was only half of it. This page
replaced the whole card with a "Replies have closed" screen before drawing a
single button, so even with the refusal gone nobody could have answered, and
the countdown said "Last day to reply" on a date three days gone.

**The endpoint half lives in `tests/test_showcases.py`**, which already owns
the showcase fixtures (`mk`, `rsvp`, `artists`) and disables the rate limiter
module-wide -- see `test_replies_are_still_taken_once_the_deadline_has_passed`
and `test_the_two_reply_doors_agree_after_the_deadline`. The first draft of
this file built a second harness beside it, with its own real Starlette
Request and a rotating client IP to dodge the `20/hour` limiter whose bucket
lives in Redis and outlives the test process. That worked, and it was a
second way of solving a solved problem. Everything here reads the page
source, so it needs no harness.
"""

# ── the page must not dead-end either ─────────────────────────────────────
# Refusing on the server was half of it. `app/showcase.html` replaced the
# whole card with a "Replies have closed" screen before drawing a single
# button, so even with the 410 gone nobody could have answered.

def _page():
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return open(os.path.join(root, "app", "showcase.html"), encoding="utf-8").read()


def _page_code():
    """The page with comments stripped.

    The note explaining the removal names `renderClosed()` and quotes
    "Replies have closed", so a check against the raw file matches its own
    prose -- which is what the first draft of this test did. The repo has
    been bitten by that enough times to have a rule about it.
    """
    import re
    src = _page()
    src = re.sub(r"<!--(?:.|\n)*?-->", "", src)
    src = re.sub(r"/\*(?:.|\n)*?\*/", "", src)
    src = re.sub(r"(?m)^\s*//[^\n]*$", "", src)
    return src


def test_this_check_does_not_read_its_own_comment():
    """Guarding the guard: the explanation must still be there (so the
    stripper is doing real work) and must not reach the assertions."""
    assert "renderClosed" in _page(), (
        "the note explaining the removal is gone, so this guard no longer "
        "guards anything")
    assert "renderClosed" not in _page_code(), "the stripper missed it"


def test_the_closed_screen_is_gone():
    code = _page_code()
    assert "renderClosed" not in code, (
        "the dead-end screen is back; it replaced the answer buttons the day "
        "after the deadline")
    assert "Replies have closed" not in code, (
        "the page still tells people replies are closed")


def test_the_late_state_is_a_note_on_the_ordinary_page():
    page = _page_code()
    assert "function lateNote(" in page, "no late-state note exists"
    # Defined is not enough -- it has to be rendered.
    assert "lateNote() +" in page, (
        "lateNote is defined but never rendered, so a late visitor sees "
        "nothing about the deadline at all")
    assert "a late yes still counts" in page, page[:0]


def test_the_countdown_handles_a_date_already_past():
    """It said "Last day to reply" for any `days <= 0`, which reads as a
    deadline you can still just make on a date three days gone."""
    page = _page()
    at = page.index("function deadlineText(")
    body = page[at:page.index("\n  }", at)]
    assert "days < 0" in body, (
        "deadlineText does not separate a past date from today: %s" % body)
    assert "you can still reply" in body, body
    assert "days === 0" in body, (
        "the real last day lost its own wording")


def test_the_answer_buttons_are_not_gated_on_the_deadline():
    """Whatever else changes, these three have to stay reachable."""
    page = _page()
    at = page.index("function render()")
    body = page[at:page.index("function ", at + 20)]
    assert 'data-a="yes"' in body and 'data-a="no"' in body, body[:200]
    assert "show.closed" not in body.replace("lateNote()", ""), (
        "render() branches on the deadline again")
