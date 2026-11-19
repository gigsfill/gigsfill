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


def test_hovering_a_section_opens_it_immediately():
    """2026-11-19, the owner: *"we have a delay when hovering over My
    Artists and My Venues. Get rid of the delay, just expand immediately
    when hovering over it. then, make it go away when you stop hovering,
    so auto expand/collapse, but keep showing arrow, that tells user
    there's stuff under it."*

    That reverses the one-second dwell asked for the day before, so the
    timer is gone entirely rather than shortened.
    """
    js = pathlib.Path(ROOT, "app/static/js/user-dropdown.js").read_text()
    assert 'onmouseenter="dropdownHoverOpen(' in js
    assert 'onmouseleave="dropdownHoverClose(' in js
    # No timer anywhere in the hover path.
    assert "dropdownDwell" not in js, "the dwell must be gone, not shortened"
    fn = js[js.index("function _gfSetSection(key, open)"):]
    fn = fn[:fn.index("\nwindow.dropdownHoverOpen")]
    assert "setTimeout" not in fn, "no delay"
    # It closes again, which the dwell deliberately never did.
    assert "toggle('open', open)" in fn
    # And the arrow follows, both ways.
    assert "caret.classList.toggle('open', open)" in fn
    assert "aria-expanded" in fn


def test_the_submenu_sits_inside_the_hover_target():
    """The trap. The submenu is a SIBLING of the row, so a `mouseleave`
    on the row fires the instant the pointer moves down into the list it
    just opened -- the list would vanish under the mouse on its way to
    the name it came for. Both handlers belong on a wrapper that contains
    the row AND the submenu.
    """
    js = pathlib.Path(ROOT, "app/static/js/user-dropdown.js").read_text()
    i = js.index("const hover = items.length > 1")
    block = js[i:js.index("return `<div class=\"gf-dd-group\"", i) + 400]
    assert 'class="gf-dd-group"' in block
    # The handlers are on the group, and the group wraps both.
    assert '<div class="gf-dd-group"${hover}>' in js
    assert '${label}</a>${caret}</div>${sub}</div>' in js, (
        "the submenu must be inside the group, not after it")
    # The row itself carries no hover handler any more.
    assert '<div class="gf-dd-row"${hover}' not in js


def test_the_arrow_stays_because_touch_has_no_hover():
    """The caret is the only affordance that says there is more under the
    row, and on a phone it is the only way in at all."""
    js = pathlib.Path(ROOT, "app/static/js/user-dropdown.js").read_text()
    assert 'class="gf-dd-caret"' in js
    assert 'onclick="toggleDropdownSection(' in js
    assert ".gf-dd-caret.open {\n      transform: rotate(90deg);" in js


def test_hover_is_only_offered_where_there_is_a_list():
    js = pathlib.Path(ROOT, "app/static/js/user-dropdown.js").read_text()
    block = js[js.index("const hover = items.length > 1"):]
    block = block[:block.index("\n      const sub")]
    assert "items.length > 1" in block, (
        "one act has no sub-list, so nothing to open")
