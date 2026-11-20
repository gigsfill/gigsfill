"""The tick is centred in its box, and `display` is left alone.

2026-11-20, the owner: *"make sure the checkmark is centered inside the
checkmark box, it's a little left justified now...do this for all
checkboxes."*

`modals-legacy.css` draws the tick itself -- its inputs are
`appearance:none`, so there is no native checkmark to rely on -- as a
4x8 box showing only its right and bottom borders, rotated 45 degrees.
It was placed with `top: 2px; left: 5px`, and `rotate()` turns about the
element's centre, so the tick sat centred on (7, 6) inside a box whose
centre is (8, 8).

The second test is the one worth keeping. The obvious way to centre a
pseudo-element is `display: inline-grid; place-content: center` on the
parent, which is how `gigsfill-modern.css` does it. Here that would be a
real bug: these selectors are `.modal-clean input[type="checkbox"]`, the
pill toggles on `venue-create-gigs.html` hide their real inputs with the
`hidden` attribute, and an author `display` declaration beats the UA
stylesheet's `[hidden] { display: none }`. So it would reveal a styled
16px box inside every lineup / repertoire / styles pill. That page is
armed against it; `artist-book-gigs.html` and `public-gigs.html` load
this stylesheet with no such guard.
"""
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
CSS = ROOT / "app/static/css/modals-legacy.css"
PAGES_LOADING_IT = ("artist-book-gigs", "venue-create-gigs", "public-gigs")


def _strip_comments(css):
    """Comments are not declarations.

    Worth stating because it bit this very test: the rule's comment quotes
    the offsets it replaced (`top: 2px; left: 5px`), so a check for
    leftover pixel offsets matched the explanation of why there are none.
    """
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _tick_rules():
    """Every `:checked::after` block in the file -- there are two, and a
    fix applied to one of them is the failure mode this guards."""
    src = _strip_comments(CSS.read_text())
    blocks = []
    for m in re.finditer(r":checked::after[^{]*\{(.*?)\}", src, re.S):
        blocks.append(m.group(1))
    return blocks


def test_both_ticks_exist():
    """The file defines the tick twice -- once for radio alone, again for
    checkbox+radio. If that stops being true this test is stale, not
    passing."""
    assert len(_tick_rules()) == 2, (
        f"expected two tick rules, found {len(_tick_rules())}")


@pytest.mark.parametrize("i", (0, 1))
def test_the_tick_is_centred_off_the_box_not_off_constants(i):
    body = _tick_rules()[i]
    assert "top: 50%" in body and "left: 50%" in body, (
        f"tick {i} is still placed with hardcoded offsets: {body}")
    assert "translate(-50%, -50%)" in body, (
        f"tick {i} offsets by 50% without pulling itself back by half its "
        f"own size, so it sits below and right of centre: {body}")
    assert "rotate(45deg)" in body, f"tick {i} lost its rotation"
    # The order matters: a transform list applies right to left, so the
    # rotation has to come LAST in the list to happen FIRST, leaving the
    # translates in screen space.
    assert body.index("translate(-50%, -50%)") < body.index("rotate(45deg)"), (
        f"tick {i}: rotate() precedes the translates, so the centring is "
        f"applied in the rotated frame and lands off-centre diagonally")
    # No stale absolute offsets left behind to fight the centring.
    assert not re.search(r"\b(top|left):\s*\d+px", body), (
        f"tick {i} still carries a pixel offset: {body}")


def test_display_is_not_touched_on_these_inputs():
    """The hazard, and why this file centres the awkward way.

    An author `display` on `.modal-clean input[type="checkbox"]` beats the
    UA stylesheet's `[hidden] { display: none }`, so it would reveal a
    styled box inside every pill that hides its real checkbox with the
    `hidden` attribute.
    """
    src = _strip_comments(CSS.read_text())
    for m in re.finditer(r"\.modal-clean input\[type=[^{]*\{(.*?)\}", src, re.S):
        body = m.group(1)
        assert not re.search(r"^\s*display\s*:", body, re.M), (
            "a `display` declaration on .modal-clean inputs overrides the "
            "UA's [hidden]{display:none} and unhides the pill checkboxes: "
            f"{body}")


def test_the_pages_that_load_it_ask_for_the_new_copy():
    """CLAUDE.md, and hard experience: the cache-buster IS the deploy. CSS
    is cached as aggressively as JS, so a tick fix with a stale `?v=` is
    not live on any page -- and this file sat at `?v=1` across three of
    them."""
    for page in PAGES_LOADING_IT:
        html = (ROOT / f"app/{page}.html").read_text()
        m = re.search(r"modals-legacy\.css\?v=(\d+)", html)
        assert m, f"{page}.html loads modals-legacy.css without a version"
        assert int(m.group(1)) >= 2, (
            f"{page}.html still asks for {m.group(0)}; the tick fix landed "
            f"at v=2 and the browser will keep serving what it has")


def test_the_page_with_hidden_pill_checkboxes_keeps_its_guard():
    """Independent of the above: that `display: none !important` block is
    what makes the pills safe against this stylesheet at all. Its own
    comment says so."""
    html = (ROOT / "app/venue-create-gigs.html").read_text()
    i = html.index('#slotList .slot-pill input[type="checkbox"]')
    block = html[i:html.index("}", i)]
    assert "display: none !important" in block, (
        "the pill checkboxes lost the guard that keeps modals-legacy.css "
        "from drawing a 16px box inside every pill")
