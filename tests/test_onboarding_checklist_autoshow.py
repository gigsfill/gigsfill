"""The artist setup checklist has to open by itself.

Reported 2026-10-21: 12 of 15 real artists had no Stripe payout account.
The checklist that asks for it had never once opened on its own.

`window._artistAccessDenied` is set to `true` SYNCHRONOUSLY on an artist
page (artist.book-gigs.js, plus an inline block in artist-book-gigs.html)
so other scripts hold off until an async access check confirms the viewer,
and only flips to `false` when that fetch returns. The checklist's
auto-init was a flat `setTimeout(..., 300)` guarded by
`if (!window._artistAccessDenied)`, so it read the flag while it was still
`true`, skipped `init()`, and nothing re-armed it. Clicking "Book" still
surfaced the checklist, because that path calls `showOnboardingChecklist()`
directly — which is why the bug looked like artists ignoring the popup
rather than never being shown one.

Venue pages never set the flag, which is why the venue checklist worked
and this stayed hidden.
"""

import re

import pytest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "app" / "static" / "js" / "onboarding-checklist.js"


def _text():
    return SRC.read_text(encoding="utf-8")


def test_auto_init_is_not_gated_on_a_fixed_delay():
    """A bare `if (!window._artistAccessDenied) init()` inside a setTimeout is
    the exact shape of the bug: it samples a flag that is still pending."""
    bad = re.compile(
        r"setTimeout\(\s*\(\)\s*=>\s*\{\s*if\s*\(\s*!\s*window\._artistAccessDenied\s*\)\s*init\(\)"
    )
    assert not bad.search(_text()), (
        "auto-init samples _artistAccessDenied once after a fixed delay; "
        "it must wait for the flag to resolve instead"
    )


def test_it_waits_for_the_access_check_to_resolve():
    """It must re-check rather than sample once — the access fetch routinely
    takes longer than any delay worth hard-coding."""
    src = _text()
    assert "window._artistAccessDenied === true" in src, (
        "the pending state must be matched explicitly, so that `undefined` "
        "(a venue page, which never sets the flag) is not mistaken for it"
    )
    assert re.search(r"setTimeout\(\s*poll\s*,", src), \
        "it must poll until the access check settles"


def test_the_poll_gives_up_rather_than_spinning_forever():
    """A genuinely denied artist leaves the flag `true` permanently."""
    src = _text()
    assert re.search(r"waited\s*>\s*\d+", src), \
        "the poll needs a bound; a denied artist never clears the flag"


def test_init_is_still_reachable_by_hand():
    """artist-stripe-payment.js calls this when Book is clicked before setup
    is complete; that entry point must survive.

    2026-11-16: was `assert "window.showOnboardingChecklist = init" in src`.
    The export became a wrapper — it clears the "you were sent here, stop
    popping up" marker before delegating, so a gate the USER triggered still
    opens the list while the automatic callers stay quiet. The entry point
    survived; the string did not. Checked by driving it now:
    tests/js/onboarding_no_renag.js asserts "a gate that ASKS for it still
    opens it", which is the thing this test is actually about."""
    import shutil
    import subprocess
    src = _text()
    assert "window.showOnboardingChecklist" in src, "the entry point is gone"

    if not shutil.which("node"):
        pytest.skip("node not available")
    root = Path(__file__).resolve().parents[1]
    res = subprocess.run(
        ["node", str(root / "tests" / "js" / "onboarding_no_renag.js")],
        capture_output=True, text=True, timeout=60, cwd=str(root))
    assert res.returncode == 0, res.stdout + res.stderr
    assert "ok    a gate that ASKS for it still opens it" in res.stdout
