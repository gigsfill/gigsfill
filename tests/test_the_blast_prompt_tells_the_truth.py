"""The manual blast dialog does not claim a filter it does not apply.

2026-12-01, the owner, after clicking "Create Gig" and reaching the
blast prompt for a gig he had just made for April:

    "the text above says 'These gigs fall within your Email Center blast
    windows.' Not sure why this is here, i am creating another gig in
    April that is out of the 4 week blast window... radius blast is
    blank."

Both halves were copy, not logic. `_showNewGigBlastPrompt` shows EVERY
date the venue just created -- its own comment on `windowForGig` says so
("Manual blast - show ALL created gigs regardless of Email Center window
settings") -- and the Email Center windows govern only the automatic
reminders. The sentence had outlived the filter it described.

The blank Radius cell is deliberate and was simply unexplained: the
column is offered only inside 36h/1w, because a mail to every act within
the radius about a night months out is not something anyone can act on.

A sentence is not a code path and nothing fails when it lies, which is
why this one survived. Hence this file.

NOT what it checks: whether the automatic blasts are correctly gated for
a venue that books its own line-up. They are -- all four open-gig windows
and the 6am digest filter on `booking_mode.not_venue_books_sql`, and
`tests/test_hand_booked_venues_get_no_blasts.py` owns that.
"""

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
JS = ROOT / "app" / "static" / "js" / "venue.create-gigs.js"


def _code():
    """Comments blanked, newlines kept.

    The fix's own comment QUOTES the false sentence in full so the next
    reader knows what changed, so an unstripped search finds the
    explanation and calls it the bug. That trap has bitten this repo
    repeatedly; strip both comment forms.
    """
    src = JS.read_text(encoding="utf-8")
    src = re.sub(r"/\*[\s\S]*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group(0)),
                 src)
    src = re.sub(r"(^|[^:])//[^\n]*", r"\1", src)
    return src


def test_the_prompt_no_longer_claims_the_windows_filtered_it():
    code = _code()
    assert "fall within your Email Center blast windows" not in code, (
        "the blast prompt claims these gigs are inside the Email Center "
        "windows, but `_showNewGigBlastPrompt` lists every date just "
        "created regardless of them")


def test_it_still_names_the_windows_and_says_what_they_govern():
    """Deleting the sentence outright is the other wrong answer: the
    venue does have blast-window settings, and the dialog is where the
    relationship between them and this manual send is visible."""
    code = _code()
    assert "blast windows" in code, "the prompt no longer mentions them at all"
    assert re.search(r"AUTOMATIC|automatic", code), (
        "the prompt does not say the windows govern the automatic "
        "reminders, which is the distinction the old sentence got wrong")
    assert "manual send" in code


def test_the_blank_radius_cell_is_explained():
    """The owner read the bare em-dash as a fault. It is a real limit, so
    the dialog says what it is."""
    code = _code()
    assert "Radius Blast is offered only" in code, (
        "nothing explains why the Radius column is a dash on a date "
        "further out")
    # And the limit it describes is still the one in force. Matched as
    # the WHOLE predicate, not a substring: `win === '36h' || win ===
    # '1w'` is a prefix of the same expression widened with `|| win ===
    # '2w'`, so a substring search passes while the sentence above
    # ("within a week") becomes false. That mutant survived the first
    # draft of this test -- the same prefix trap as
    # `switchTab('showcases'` matching `switchTab('showcasesX'`.
    m = re.search(r"const showRadius\s*=\s*([^;]+);", code)
    assert m, "the showRadius predicate is gone"
    predicate = " ".join(m.group(1).split())
    assert predicate == "radiusEnabled && (win === '36h' || win === '1w')", (
        "the radius limit changed to %r, so the dialog's sentence about "
        "'within a week' now lies -- which is the exact failure this file "
        "exists for" % predicate)
