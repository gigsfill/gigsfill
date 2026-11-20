"""The modal's checkmark is centered by the browser, not by arithmetic.

2026-11-20, the owner: *"make sure the checkmark is centered inside the
checkmark box, it's a little left justified now...do this for all
checkboxes."* Then, after my first attempt: *"the checkbox is a white
vertical line, not a checkbox."* Then, after the revert: *"it's a
checkbox again, but it's not centered in the button area, the same as
when we started this process!"*

`modals-legacy.css` has to draw the mark itself -- its inputs are
`appearance:none`, so there is no native checkmark. It used to be a 4x8
element showing only its right and bottom borders, rotated 45 degrees,
placed with absolute `top: 2px; left: 5px`. Centring that by hand means
getting four interacting things right at once:

  * `gigsfill.css` has `* { box-sizing: border-box }`, and `*` does NOT
    match pseudo-elements -- so the input is border-box (16x16 outer,
    14x14 padding box) while the ::after stayed content-box (4x8 content
    plus 2px right/bottom borders = a 6x10 border box);
  * the containing block for the absolute ::after is the input's PADDING
    box, not its border box;
  * `rotate()` turns about the element's own center, so the offsets place
    the pivot, not the mark;
  * and the mark is not centered in its own box -- the ink is an L, so
    after rotating, its span sits low and right of the box center.

The mark is now an inline SVG background with `background-position:
center`, which is *defined* to center the image in the positioning area.
Nothing is computed here.

**Why this file does not assert pixels.** There is no browser in this
environment -- jsdom has no layout engine -- so nothing here can evaluate
a transform, resolve a percentage against a containing block, or tell a
checkmark from a sliver. My careful arithmetic shipped a broken checkbox
to a live site and no text-reading test could have caught it. What IS
decidable from the source is asserted below; the pixels are left to the
only instrument that can judge them.
"""
import pathlib
import re
import urllib.parse
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parent.parent
CSS = ROOT / "app/static/css/modals-legacy.css"
PAGES_LOADING_IT = ("artist-book-gigs", "venue-create-gigs", "public-gigs")


def _strip_comments(css):
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _checked_rules():
    src = _strip_comments(CSS.read_text())
    return [m.group(1) for m in
            re.finditer(r"\.modal-clean input\[type=[^{]*:checked[^{]*\{(.*?)\}",
                        src, re.S)]


def test_the_mark_is_centered_by_the_browser():
    """Both `:checked` rules -- the file defines one for radio alone and
    one for checkbox+radio -- and neither may go back to placing the mark
    itself."""
    rules = _checked_rules()
    assert len(rules) == 2, f"expected two :checked rules, found {len(rules)}"
    for i, body in enumerate(rules):
        assert "background-position: center" in body, (
            f"rule {i} no longer lets the browser center the mark: {body}")
        assert "background-repeat: no-repeat" in body, f"rule {i}"
        assert not re.search(r"\b(top|left)\s*:", body), (
            f"rule {i} is placing the mark by hand again: {body}")


def test_nothing_draws_the_mark_by_hand_any_more():
    """The rotated-border pseudo-element is gone from the whole file, both
    copies. A fix applied to one of the two is how this gets half-done."""
    src = _strip_comments(CSS.read_text())
    assert ":checked::after" not in src, (
        "a hand-placed ::after tick is back")
    assert "rotate(45deg)" not in src, "a rotated tick is back"


def test_the_svg_viewbox_is_tight_around_the_ink():
    """This is what makes `background-position: center` center the MARK
    rather than some padded box around it. Computed rather than trusted,
    because it is the one piece of geometry that still has to be right --
    and it is geometry that does not need a browser: round caps extend
    half the stroke width beyond every endpoint, so the stroked bounds
    follow from the path alone.
    """
    css = CSS.read_text()
    uris = set(re.findall(r'url\("data:image/svg\+xml,([^"]*)"\)', css))
    assert len(uris) == 1, (
        f"{len(uris)} distinct mark images -- the checkbox and the radio "
        f"must draw the same one")
    svg = urllib.parse.unquote(uris.pop())
    root = ET.fromstring(svg)          # also asserts it is well-formed XML

    path = root[0]
    d = path.get("d")
    half = float(path.get("stroke-width")) / 2
    assert path.get("stroke-linecap") == "round", (
        "the bounds computed below assume round caps")

    pts, cur = [], (0.0, 0.0)
    for cmd, x, y in re.findall(r"([MLl])\s*(-?[\d.]+)[ ,]*(-?[\d.]+)", d):
        x, y = float(x), float(y)
        cur = (x, y) if cmd in "ML" else (cur[0] + x, cur[1] + y)
        pts.append(cur)
    assert len(pts) >= 3, f"not a checkmark: {d}"

    x0 = min(p[0] for p in pts) - half
    y0 = min(p[1] for p in pts) - half
    x1 = max(p[0] for p in pts) + half
    y1 = max(p[1] for p in pts) + half
    expected = [x0, y0, x1 - x0, y1 - y0]
    actual = [float(v) for v in root.get("viewBox").split()]
    assert actual == expected, (
        f"viewBox {actual} is not tight around the stroked path "
        f"(should be {expected}), so centring the image does not center "
        f"the mark")


def test_display_is_not_touched_on_these_inputs():
    """A different hazard, still decidable without rendering.

    `display: inline-grid; place-content: center` on the input would be
    the tidy way to center a pseudo-element, and is how
    `gigsfill-modern.css` does its own. Here it is a bug: these selectors
    are `.modal-clean input[type="checkbox"]`, the pill toggles on
    `venue-create-gigs.html` hide their real inputs with the `hidden`
    attribute, and an author `display` beats the UA stylesheet's
    `[hidden] { display: none }` -- so it would draw a styled 16px box
    inside every lineup / repertoire / styles pill. That page is armed
    against it; `artist-book-gigs.html` and `public-gigs.html` are not.
    """
    src = _strip_comments(CSS.read_text())
    for m in re.finditer(r"\.modal-clean input\[type=[^{]*\{(.*?)\}", src, re.S):
        body = m.group(1)
        assert not re.search(r"^\s*display\s*:", body, re.M), (
            "a `display` declaration on .modal-clean inputs overrides the "
            f"UA's [hidden]{{display:none}} and unhides pill checkboxes: {body}")


def test_the_unchecked_background_is_not_reset_by_a_shorthand():
    """The base rule sets `background: #0f1116` for the unchecked box. The
    `:checked` rules use longhands so they override only the color and
    add the image -- a `background:` shorthand there would be fine for the
    color and silently blow away `background-image` depending on order.
    """
    for body in _checked_rules():
        assert not re.search(r"^\s*background\s*:", body, re.M), (
            f"a background shorthand in a :checked rule: {body}")
        assert "background-color:" in body, f"no checked fill color: {body}"


def test_the_pages_that_load_it_ask_for_the_new_copy():
    """CLAUDE.md, and hard experience: the cache-buster IS the deploy. CSS
    caches as hard as JS. This file sat at `?v=1` on all three pages; v=2
    was the broken tick and v=3 the revert, so a browser left behind on
    either shows the wrong thing.
    """
    for page in PAGES_LOADING_IT:
        html = (ROOT / f"app/{page}.html").read_text()
        m = re.search(r"modals-legacy\.css\?v=(\d+)", html)
        assert m, f"{page}.html loads modals-legacy.css without a version"
        assert int(m.group(1)) >= 4, (
            f"{page}.html still asks for {m.group(0)}; the centered mark "
            f"landed at v=4")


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
