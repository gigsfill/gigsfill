"""Drives tests/js/user_dropdown_dom.js. See that file's header."""
import os
import pathlib
import re
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_the_header_menu_runs_against_a_real_dom():
    if not shutil.which("node"):
        pytest.skip("node not available")
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "user_dropdown_dom.js")],
        capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


def test_every_page_serves_the_same_version_of_the_menu():
    """The header is on ten pages. One left behind on an old cache-bust shows
    a different menu depending on where the person happens to be."""
    seen = {}
    for page in pathlib.Path(ROOT, "app").glob("*.html"):
        for m in re.finditer(r"user-dropdown\.js\?v=(\d+)", page.read_text()):
            seen.setdefault(int(m.group(1)), []).append(page.name)
    assert len(seen) == 1, seen
    assert next(iter(seen)) >= 31, seen


def test_the_admin_link_left_the_header():
    """2026-11-17, the owner: *"upper right corner, 'Admin' link, let's move
    this under the pulldown menu, put it at the very top with a separator
    line under it."* It was a header button on the profile page alone; in the
    menu it reaches every page that carries the header."""
    page = pathlib.Path(ROOT, "app/user-profile.html").read_text()
    assert 'id="adminButton"' not in page
    js = pathlib.Path(ROOT, "app/static/js/user-profile.js").read_text()
    assert "adminButton" not in js, "and nothing is left reaching for it"
    menu = pathlib.Path(ROOT, "app/static/js/user-dropdown.js").read_text()
    assert "/app/admin.html" in menu
    assert "${adminLink}<a href=\"/app/user-profile.html\">" in menu, (
        "first in the list, with its own divider after it")
    # Spelt out rather than tested for truthiness: the string 'false' is
    # truthy in JS, and would hand the link to everybody.
    assert "user.is_admin === 'true'" in menu
    assert "user.is_admin === '1'" in menu


def test_hovering_a_section_opens_it_after_a_beat():
    """2026-11-18, the owner: *"After one second or so of user hovering over
    either, auto expand them."* The caret stays for a deliberate click; a
    dwell on the ROW opens it too, because that is where a mouse heading for
    "My Artists" actually lands."""
    js = pathlib.Path(ROOT, "app/static/js/user-dropdown.js").read_text()
    assert 'onmouseenter="dropdownDwell(this,' in js
    assert 'onmouseleave="dropdownDwellOff()"' in js
    fn = js[js.index("function dropdownDwell(row, key)"):]
    fn = fn[:fn.index("\nfunction dropdownDwellOff")]
    assert ", 1000);" in fn, "one second"
    assert "row.matches(':hover')" in fn, (
        "re-checked when the timer fires: the pointer may have moved on, and "
        "a menu that opens behind it is worse than one that needs a click")
    assert "classList.contains('open')) return" in fn, "never re-opens"
    # It must not close on its own.
    assert "remove('open')" not in fn, (
        "a list that vanished while you were reading it would be worse")
    # A click cancels a pending dwell, or the timer fights the toggle.
    toggle = js[js.index("function toggleDropdownSection"):]
    toggle = toggle[:toggle.index("\nwindow.toggleDropdownSection")]
    assert "dropdownDwellOff();" in toggle


def test_the_dwell_is_only_offered_where_there_is_a_list():
    js = pathlib.Path(ROOT, "app/static/js/user-dropdown.js").read_text()
    block = js[js.index("const dwell = items.length > 1"):]
    block = block[:block.index("\n      const sub")]
    assert "items.length > 1" in block, (
        "one act has no sub-list, so nothing to open")
