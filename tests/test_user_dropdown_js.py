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


def test_hovering_a_section_opens_it_after_half_a_second():
    """This setting has now been wrong in both directions, so the history
    is the test's reason for existing:

      * 2026-11-18 — *"After one second or so of user hovering over
        either, auto expand them."*
      * 2026-11-19 — *"Get rid of the delay, just expand immediately."*
      * 2026-11-19, after trying it — *"add a slight delay, now it's too
        jumpy, not sure what it was before. but .5 seconds maybe?"*

    What "jumpy" was: dragging the pointer down the menu toward Sign Out
    crosses both section rows, and an instant open/close snapped each
    submenu out and back, shoving every row below it around.
    """
    js = pathlib.Path(ROOT, "app/static/js/user-dropdown.js").read_text()
    assert 'onmouseenter="dropdownHoverOpen(' in js
    assert 'onmouseleave="dropdownHoverClose(' in js
    # The number lives in exactly one named place, because it has moved
    # three times and a literal in two handlers would drift.
    assert re.search(r"var GF_DD_HOVER_DELAY_MS = 500;", js), "500ms, named"
    assert js.count("GF_DD_HOVER_DELAY_MS") == 2, (
        "one definition, one use — a second literal is how this drifts")
    assert ", 1000)" not in js, "the one-second dwell must not come back"

    fn = js[js.index("function dropdownHoverOpen(key)"):]
    fn = fn[:fn.index("\nfunction dropdownHoverClose")]
    assert "setTimeout" in fn
    assert "GF_DD_HOVER_DELAY_MS" in fn
    # Re-checked when it fires, or a section opens behind a pointer that
    # has already moved on — which is the jump this delay prevents.
    assert "matches(':hover')" in fn


def test_leaving_cancels_a_pending_open():
    """Otherwise brushing past still expands the section half a second
    later, with the pointer somewhere else entirely."""
    js = pathlib.Path(ROOT, "app/static/js/user-dropdown.js").read_text()
    fn = js[js.index("function dropdownHoverClose(key)"):]
    fn = fn[:fn.index("\nwindow.dropdownHoverOpen")]
    assert "clearTimeout(_gfHoverTimer)" in fn
    assert "_gfSetSection(key, false)" in fn, "and it closes immediately"


def test_closing_is_immediate_not_delayed():
    """There is nothing to protect against on the way out, and a section
    left open is what makes the menu look stuck."""
    js = pathlib.Path(ROOT, "app/static/js/user-dropdown.js").read_text()
    fn = js[js.index("function dropdownHoverClose(key)"):]
    fn = fn[:fn.index("\nwindow.dropdownHoverOpen")]
    assert "setTimeout" not in fn


def test_a_click_cancels_a_pending_open():
    """A deliberate close must not be undone half a second later."""
    js = pathlib.Path(ROOT, "app/static/js/user-dropdown.js").read_text()
    fn = js[js.index("function toggleDropdownSection"):]
    fn = fn[:fn.index("\nwindow.toggleDropdownSection")]
    assert "clearTimeout(_gfHoverTimer)" in fn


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


def test_the_menu_width_does_not_jump_when_a_section_opens():
    """2026-11-19, the owner: *"make it wide enough to show the longest
    name in artists/venues, so it doesn't auto expand when a longer name
    is shown. now it is jumpy this way, nicer if it just locks into that
    width no matter what is shown."*

    The menu is shrink-to-fit between a min and max width, so its width
    came from whatever was VISIBLE. A collapsed submenu was
    `display: none`, which takes it out of layout entirely -- so opening
    one with a long band name widened the whole menu under the pointer.

    Collapsed is now zero HEIGHT instead, which keeps the names in the
    width calculation while hiding them. There is no layout engine here
    to measure, so what is pinned is the mechanism: the collapsed
    submenu must not be removed from flow.
    """
    js = pathlib.Path(ROOT, "app/static/js/user-dropdown.js").read_text()
    i = js.index(".user-dropdown-menu .gf-dd-sub {")
    block = js[i:js.index("}", i)]
    assert "display: none" not in block, (
        "a display:none submenu contributes no width, so the menu grows "
        "when it opens -- which is the jump being fixed")
    assert "max-height: 0" in block, "collapsed by height, so it stays in flow"
    assert "overflow: hidden" in block, "or the collapsed names would show"

    # And the open state must actually reveal it.
    j = js.index(".user-dropdown-menu .gf-dd-sub.open {")
    open_block = js[j:js.index("}", j)]
    assert "max-height: none" in open_block

    # The menu sizes to its content, with room for a real band name.
    k = js.index(".user-dropdown-menu {")
    menu = js[k:js.index("}", k)]
    assert "width: max-content" in menu
    assert "min-width" in menu and "max-width" in menu
    m = re.search(r"max-width: min\((\d+)px", menu)
    assert m and int(m.group(1)) >= 320, (
        "280px ellipsised real band names; the ask was to fit the longest")


def test_the_collapsed_submenu_is_not_reachable_by_keyboard_or_mouse():
    """Zero height with overflow hidden hides it visually, but the links
    are still in the document. The clip is what stops a stray click, so
    the overflow must be on the collapsed state and released on open."""
    js = pathlib.Path(ROOT, "app/static/js/user-dropdown.js").read_text()
    i = js.index(".user-dropdown-menu .gf-dd-sub {")
    assert "overflow: hidden" in js[i:js.index("}", i)]


def test_the_menu_can_scroll_to_what_max_height_cuts_off():
    """A blanket `overflow: hidden` silently overrode the `overflow-y:
    auto` declared above it, so `max-height: 78vh` clipped the menu with
    no way to reach what was cut off. Latent until expanding a section
    started adding height to it -- on a short window that is Sign Out
    behind a clip.
    """
    js = pathlib.Path(ROOT, "app/static/js/user-dropdown.js").read_text()
    i = js.index(".user-dropdown-menu {")
    menu = js[i:js.index("}", i)]
    assert "max-height:" in menu, "there is a cap, so scrolling must work"
    assert "overflow-y: auto" in menu
    # The killer: a later blanket rule beats the axis-specific one.
    assert not re.search(r"^\s*overflow: hidden;", menu, re.M), (
        "a blanket overflow overrides overflow-y and the menu cannot scroll")
    assert "overflow-x: hidden" in menu, "still clipped to the border radius"
