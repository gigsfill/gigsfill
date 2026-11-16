"""The setup checklist must not promise a blockade it cannot enforce.

2026-11-16. The artist checklist header read "Complete these items before
booking gigs, requesting preferred artist status, or accepting invitations."
That sentence was written when `checkArtistPaymentMethod` demanded a W-9
from every artist at every venue and sat on the preferred-status button too.

Both of those went away the same day: the W-9 is per-venue
(`venue_tax_settings.require_w9`, read through `routes/tax.py:w9_gate_state`)
and nothing gates a preferred-status request any more. Of the artist's three
checklist rows only Payments still blocks anything.

That matters because the list is the one thing a new artist sees, and 16 of
20 real artists have no W-9 on file. A row badged "Need To Do" under a header
that overstates what it costs them is how a list gets dismissed on sight.

The venue arm is untouched — every venue task really does block.
"""

import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest
from sqlalchemy import text as sa_text

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "app" / "static" / "js" / "onboarding-checklist.js"
GATE = ROOT / "app" / "static" / "js" / "artist-stripe-payment.js"

NODE = shutil.which("node")


def _text():
    return SRC.read_text(encoding="utf-8")


def _subtitle_for(entity_type):
    """Run the real ternary out of the shipped file, rather than reading it."""
    src = _text()
    m = re.search(r"const _subtitle = entityType ===.*?;\n", src, re.S)
    assert m, "the subtitle is no longer a single `const _subtitle = ...;`"
    prog = textwrap.dedent("""
        const entityType = %r;
        %s
        console.log(_subtitle);
    """) % (entity_type, m.group(0))
    out = subprocess.run([NODE, "-e", prog], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


# ── the shipped ternary, actually executed ────────────────────────────

@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_artist_header_does_not_claim_every_row_blocks():
    sub = _subtitle_for("artist")
    assert "before" not in sub.lower(), (
        "the artist header promises these are prerequisites; only Payments "
        "is one. Got: " + sub
    )


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_artist_header_still_says_why_the_list_is_worth_finishing():
    sub = _subtitle_for("artist")
    assert "book gigs" in sub.lower()
    assert "preferred" in sub.lower()


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_venue_header_is_unchanged_because_venue_tasks_do_block():
    sub = _subtitle_for("venue")
    assert sub.lower().startswith("complete these items before")
    assert "posting gigs" in sub


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_two_arms_are_actually_different():
    """A refactor that collapses the ternary would silently restore the
    venue sentence for artists."""
    assert _subtitle_for("artist") != _subtitle_for("venue")


def test_the_header_renders_the_subtitle_variable():
    """The old `_blockedActions` interpolation must be gone from the
    template, not merely shadowed by a new unused const."""
    src = _text()
    assert "${_subtitle}" in src
    assert "_blockedActions" not in src


# ── the claim has to match the gate that would enforce it ─────────────

def test_no_header_may_promise_a_w9_blockade_the_gate_dropped():
    """`checkArtistPaymentMethod` is the only thing standing in front of
    Book and Ask-Preferred. It stopped asking for a W-9; the copy must not
    keep asking on its behalf."""
    gate = GATE.read_text(encoding="utf-8")
    body = gate[gate.index("function checkArtistPaymentMethod"):]
    body = body[:body.index("window.checkArtistPaymentMethod =")]
    assert "W-9" not in body and "w9" not in body.lower(), (
        "the global gate asks for a W-9 again — if that is deliberate, the "
        "per-venue warning in runBookingPrecheck is now redundant and this "
        "test's premise needs revisiting"
    )


# ── the checklist row itself ──────────────────────────────────────────

def test_the_w9_row_tells_the_artist_it_is_venue_specific():
    from backend.routes.onboarding import ARTIST_TASKS
    row = next(t for t in ARTIST_TASKS if t["key"] == "tax_info")
    assert "some venues" in row["description"].lower(), (
        "the row is the only place left that says the W-9 is not universal"
    )


def test_the_checklist_row_is_a_reminder_not_the_gate():
    """Completion is a plain 'is there a current W-9', with no venue in it.

    Deliberate: the checklist is asked on the artist's own page, where no
    venue is in scope, and filing early is what pre-fills Stripe Connect.
    It must not start consulting `require_w9` — that question belongs to
    `w9_gate_state`, which asks it per venue and in the VENUE's year."""
    import inspect
    from backend.routes import onboarding
    src = inspect.getsource(onboarding._check_artist_mandatory)
    assert "require_w9" not in src
    assert "venue_tax_settings" not in src
    assert "_current_tax_year" in src, (
        "the reminder is platform-year by design; the per-venue gate is the "
        "one that uses the venue's own year"
    )


def test_an_artist_with_no_w9_never_completes_the_checklist(db):
    """The flip side of 'it only reminds': it reminds forever. This is the
    behaviour to look at if artists report the popup is relentless."""
    from backend.routes.onboarding import _check_artist_mandatory
    from tests.conftest import create_real_table
    create_real_table(db, "w9_forms")
    assert _check_artist_mandatory(db, 9401, "tax_info") is False
