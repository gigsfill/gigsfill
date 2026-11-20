"""Adding a second artist from the profile page, and the fields around it.

2026-11-17, from a real user: *"Tried to add a third band under my profile
and kept 'Creating...' and never came back. Tried several times."*

The creates that reached the server worked. The journal shows one
`POST /api/artists` returning 200 against "several times", and the artist
was in the database — because the success path hid the modal, reset the
FIELDS, and left the submit button `disabled` reading "Creating...". The
modal is one node reused for the next create, so the second create was not
slow, it was impossible: the button was already dead when it reopened.

Same report, two more things: an outside click closed the modal and threw
the half-filled form away, and a name already taken in that city produced
"Artist Already Exists" wording that read as "it was created, and then
hidden" — the owner went looking for the row in the admin panel and in the
database. Nothing had been written.
"""
import os
import pathlib
import re
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Every page carrying its own copy of the `select option` rule.
PAGES_WITH_OPTION_RULE = (
    "app/user-profile.html",
    "app/signup-new.html",
    "app/venue-edit.html",
    "app/invited_user_create_user.html",
)


def test_the_modal_runs_against_the_real_page():
    """Drives tests/js/profile_create_modal_dom.js, which loads the REAL
    user-profile.html and the REAL user-profile.js: two creates in a row,
    the failure path, the backdrop, and the duplicate dialog."""
    if not shutil.which("node"):
        pytest.skip("node not available")
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "profile_create_modal_dom.js")],
        capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


def test_both_creation_modals_restore_their_button():
    """Structural, because the jsdom run can only prove the paths it takes.
    Both modals must put the button back on open AND on close — close
    covers the success path, Cancel and the X; open covers anything that
    hides the modal without going through close."""
    src = pathlib.Path(ROOT, "app/static/js/user-profile.js").read_text()
    for fn in ("openAddArtistModal", "closeAddArtistModal",
               "openAddVenueModal", "closeAddVenueModal"):
        body = src[src.index(fn + "("):]
        body = body[:body.index("\n}")]
        assert "resetCreateButton(" in body, f"{fn} leaves the button as it was"


def test_nothing_closes_a_half_filled_form_on_an_outside_click():
    """The listener that did this is gone, not narrowed: its third id
    (#deleteConfirmModal) does not exist on the page either."""
    src = pathlib.Path(ROOT, "app/static/js/user-profile.js").read_text()
    assert "closeAddArtistModal();" in src, "the X and Cancel still close it"
    for call in ("if (e.target === artistModal)",
                 "if (e.target === venueModal)"):
        assert call not in src, "an outside click must not discard the form"
    page = pathlib.Path(ROOT, "app/user-profile.html").read_text()
    assert 'id="deleteConfirmModal"' not in page


def test_the_duplicate_dialog_says_nothing_was_created():
    src = pathlib.Path(ROOT, "app/static/js/user-profile.js").read_text()
    assert "nothing was created" in src
    assert "another GigsFill account" in src
    assert "A ' + typeLabel.toLowerCase() + ' with this name already exists" \
        not in src, "the old copy read as 'created, then hidden'"


@pytest.mark.parametrize("page", PAGES_WITH_OPTION_RULE)
def test_a_select_is_left_aligned_like_every_other_field(page):
    """*"state is centered in field rather than left justified like all
    other fields."*

    Blink paints a closed select's value from the SELECTED OPTION's style,
    so `select option { text-align: center }` centered State while City,
    the field directly above it, stayed left. The deliberately centered
    dropdowns (.tight-select, .arrival-select) set text-align on the
    SELECT and are untouched.
    """
    css = pathlib.Path(ROOT, page).read_text()
    blocks = re.findall(r"select option\s*\{[^}]*\}", css)
    assert blocks, f"{page} no longer has the rule this test is about"
    for b in blocks:
        assert "text-align" not in b, f"{page}: {b}"


def test_the_deliberately_centered_dropdowns_are_still_centered():
    css = pathlib.Path(ROOT, "app/user-profile.html").read_text()
    for cls in (".tight-select", ".arrival-select"):
        block = re.search(re.escape(cls) + r"\s*\{[^}]*\}", css)
        assert block and "text-align: center" in block.group(0), cls
