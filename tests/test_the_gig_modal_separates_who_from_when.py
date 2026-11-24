"""The gig modal draws a line between WHO and WHEN.

2026-11-23, the owner: *"on the Edit Gig modal, let's add an obvious
separator line just above the DATE field, so we can easily see the
available section and the gig details below it."*

Parsed rather than grepped, because the whole question is WHERE: a
substring search for the divider passes identically wherever it sits,
which is the mistake the sibling `_modal_top_order` tests in
`test_draft_gigs.py` exist to avoid.

What cannot be tested here, and is not pretended: whether the line is
visible. jsdom has no layout engine and this file does not even open one
-- so what is pinned is the structure (the divider is the section's first
child, above the Date row) and that the class it carries really is
styled in the page, which is the failure mode that would leave an
unstyled `<div>Gig Details</div>` floating there.
"""
import pathlib
import re
from html.parser import HTMLParser

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
HTML = (ROOT / "app/venue-create-gigs.html").read_text()
VCG_JS = (ROOT / "app/static/js/venue.create-gigs.js").read_text()

DIVIDER_ID = "gigDetailsDivider"
DIVIDER_CLASS = "modal-divider"


def _section_order():
    """Ids and markers inside the gig modal's first `.modal-section`, in
    document order, stopping at the Date row's own span.
    """

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.depth = 0
            self.in_modal = None
            self.in_section = False
            self.order = []
            self.done = False
            self.divider_classes = None

        def handle_starttag(self, tag, attrs):
            d = dict(attrs)
            classes = (d.get("class") or "").split()
            if not self.done:
                if d.get("id") == "gigModal":
                    self.in_modal = self.depth
                if self.in_modal is not None:
                    if "modal-section" in classes and not self.in_section:
                        self.in_section = True
                        self.order.append("SECTION-START")
                    elif self.in_section:
                        if d.get("id") == DIVIDER_ID:
                            self.divider_classes = classes
                            self.order.append(DIVIDER_ID)
                        elif d.get("id") == "gigDate":
                            self.order.append("gigDate")
                            self.done = True
                        elif "modal-row" in classes:
                            self.order.append("ROW")
            if tag not in ("input", "br", "img", "hr", "meta", "link"):
                self.depth += 1

        def handle_endtag(self, tag):
            self.depth -= 1
            if self.in_modal is not None and self.depth <= self.in_modal:
                self.in_modal = None

    p = P()
    p.feed(HTML)
    assert "SECTION-START" in p.order, (
        "no .modal-section inside #gigModal -- this test is stale")
    assert "gigDate" in p.order, (
        "the Date row's #gigDate was never reached -- this test is stale")
    return p.order, p.divider_classes


def test_the_divider_sits_above_the_date_field():
    order, _ = _section_order()
    assert DIVIDER_ID in order, (
        "no separator above the Date field; the availability panel and the "
        "gig's own fields run together")
    assert order.index(DIVIDER_ID) < order.index("gigDate"), (
        f"the separator is BELOW the Date field: {order}")


def test_nothing_sits_between_the_divider_and_the_date_row():
    """It is the section's first child, so the seam is where the roster
    panel actually ends -- not three rows into the gig's own fields.
    """
    order, _ = _section_order()
    before = order[order.index("SECTION-START") + 1:order.index(DIVIDER_ID)]
    assert before == [], (
        f"rows sit above the separator inside the section: {before}")
    between = order[order.index(DIVIDER_ID) + 1:order.index("gigDate")]
    assert between.count("ROW") <= 1, (
        f"more than the Date row sits between the separator and the date: "
        f"{between}")


def test_the_divider_carries_the_shared_class():
    _, classes = _section_order()
    assert classes is not None, "the divider was not parsed"
    assert DIVIDER_CLASS in classes, (
        f"the divider does not carry .{DIVIDER_CLASS}, so the page's style "
        f"does not reach it: {classes}")


def _divider_css():
    """The `.modal-divider` rules in the page's own <style>."""
    blocks = re.findall(
        r"\.modal-clean\s+\.modal-divider(?:::after)?\s*\{([^}]*)\}", HTML)
    return blocks


def test_the_divider_is_actually_styled():
    """The failure this guards is an unstyled `<div>Gig Details</div>`
    floating above the Date field -- which looks like a bug, not a
    separator. Only the DECLARATIONS are asserted: whether a line is
    painted is a browser question and no test in this repo can answer it
    (CLAUDE.md, no layout engine).
    """
    blocks = _divider_css()
    assert len(blocks) >= 2, (
        f"expected a .modal-divider rule and its ::after line; "
        f"found {len(blocks)}")
    joined = " ".join(blocks)
    assert "flex" in joined, (
        "the divider is not laid out as a row, so the rule cannot fill the "
        "space beside its label")


def test_the_line_itself_is_drawn():
    after = [b for b in _divider_css() if "content" in b]
    assert after, "no ::after rule, so there is no line -- only a label"
    body = " ".join(after)
    assert re.search(r"height:\s*1px", body), (
        f"the line has no height: {body}")
    assert re.search(r"background:\s*rgba?\(", body), (
        f"the line has no color, so nothing is visible: {body}")
    assert re.search(r"flex:\s*1", body), (
        f"the line does not grow, so it will not reach across: {body}")


def test_the_divider_is_where_the_roster_panel_ends():
    """The load-bearing link, and the reason this is the right place for
    the line at all: `#venue-gig-roster` is inserted `beforebegin` of
    `.modal-section`. Move that mount below the section and the separator
    would be marking a seam that is no longer there.
    """
    m = re.search(
        r"_rosterBox\.id\s*=\s*'venue-gig-roster';(.{0,400}?)"
        r"insertAdjacentElement\(\s*'(\w+)'\s*,\s*_rosterBox\s*\)",
        VCG_JS, re.S)
    assert m, ("the roster mount could not be found in "
               "venue.create-gigs.js -- this test is stale")
    assert m.group(2) == "beforebegin", (
        f"the roster now mounts '{m.group(2)}' of the section, so the "
        f"separator above the Date field is in the wrong place")


def test_the_label_names_what_is_below_it_not_above():
    """*"so we can easily see the available section and the gig details
    below it"* -- the text belongs to the lower half. A divider reading
    "Availability" would point the wrong way.
    """
    m = re.search(
        r'<div class="modal-divider" id="' + DIVIDER_ID + r'">([^<]*)</div>',
        HTML)
    assert m, "the divider's text could not be read"
    text = m.group(1).strip().lower()
    assert text, "the divider has no label"
    assert "gig" in text and "detail" in text, (
        f"the divider should name the gig's own fields; it says {text!r}")
    for wrong in ("available", "availability", "responded", "artists"):
        assert wrong not in text, (
            f"the divider names the section ABOVE it ({wrong!r}), which "
            f"points the wrong way: {text!r}")


def test_the_divider_is_defined_once():
    """Two of them would mean two lines -- or one in create mode and one
    in edit, which is the drift `switchTab` and the Styles list both
    taught.

    (The first version of this was parametrized over the id and the
    class and was half vacuous: for the class the assertion read
    `... or ident != DIVIDER_ID`, which is `or True`.)
    """
    assert HTML.count('id="' + DIVIDER_ID + '"') == 1, (
        f"#{DIVIDER_ID} appears "
        f"{HTML.count('id=' + chr(34) + DIVIDER_ID + chr(34))} times")
    assert HTML.count('class="' + DIVIDER_CLASS + '"') == 1, (
        f".{DIVIDER_CLASS} is used "
        f"{HTML.count('class=' + chr(34) + DIVIDER_CLASS + chr(34))} times; "
        f"a second one is a second line")
    # No second copy of the markup anywhere on the page, under any
    # class spelling -- the id check above only catches an exact repeat.
    assert HTML.count(">Gig Details<") == 1, (
        f"the label appears {HTML.count('>Gig Details<')} times; a second "
        f"one is a second line")
