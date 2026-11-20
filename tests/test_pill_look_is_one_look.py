"""The option pill looks the same wherever it is used.

2026-11-20, the owner, about the Add New Artist modal:

    *"Let's use the same bubbles we use on the Gig modals, so user clicks
    and highlights each bubble, so the look is consistent, it'll look
    better on this page too."*

Consistency is the whole request, so it needs something holding it. There
are two definitions of this pill and there is a reason for both:

  * `#slotList .slot-pill` in `app/venue-create-gigs.html` -- the original.
    It shares one rule with the recurring day/end-type pills, is scoped to
    ids on that page, and carries `!important` resets aimed at
    `modals-legacy.css`. Moving it would mean re-testing the gig modal, the
    largest surface in the app.
  * `.gf-pill` in `app/static/css/gf-pills.css` -- the shared one, loaded
    by any page that wants it, with resets aimed at `gigsfill.css`'s
    `.field label` instead.

The RESETS differ by design, because the two pages inherit from different
stylesheets. The LOOK must not: height, radius, padding, type size and the
selected/hover colors are what the owner can see, and this pins those
figures against each other. CLAUDE.md's rule about one list in one place is
the same instinct; this is the version of it that a CSS file can have.

Note what this canNOT do: jsdom has no layout engine, so nothing here
proves the Styles row fits on one line at 700px -- that arithmetic is in
the comment on the modal and was checked in a browser. These are the
declared values, which is the part a future edit would change.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
SHARED = ROOT / "app/static/css/gf-pills.css"
GIG_PAGE = ROOT / "app/venue-create-gigs.html"

# The properties that ARE the look. Resets (`display`, `margin`, `width`,
# `text-transform`, …) are deliberately absent: they differ per page, which
# is why two definitions exist at all.
LOOK = (
    "height", "padding", "border-radius", "border",
    "background", "color", "font-size", "font-weight",
)


def _decls(block):
    """`prop: value` pairs from one CSS block, comments and !important
    stripped. Written by hand rather than with a parser because the only
    thing available here is the file."""
    block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
    out = {}
    for part in block.split(";"):
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        k = k.strip().lower()
        v = re.sub(r"\s+", " ", v.replace("!important", "")).strip().lower()
        if k:
            out[k] = v
    return out


def _block(text, selector):
    """The declarations of the rule whose selector list contains
    `selector`."""
    i = text.index(selector)
    # Back up to the start of this rule's selector list, forward to its
    # closing brace.
    start = text.rindex("}", 0, i) + 1 if "}" in text[:i] else 0
    open_brace = text.index("{", i)
    close = text.index("}", open_brace)
    return _decls(text[open_brace + 1:close])


def test_the_two_pill_definitions_describe_the_same_pill():
    shared = _block(SHARED.read_text(), ".gf-pill {")
    gig = _block(GIG_PAGE.read_text(), "#slotList .slot-pill,")

    missing = [p for p in LOOK if p not in shared or p not in gig]
    assert not missing, (
        "a look property is declared in only one of the two pill rules, so "
        "they cannot be compared: %s" % missing)

    for prop in LOOK:
        assert shared[prop] == gig[prop], (
            "the shared pill and the gig modal's pill disagree on %s:\n"
            "  gf-pills.css        %s: %s\n"
            "  venue-create-gigs   %s: %s\n"
            "The owner asked for one look. Change both, or neither."
            % (prop, prop, shared[prop], prop, gig[prop]))


def test_the_selected_state_is_the_same_purple():
    """The click-and-highlight IS the feature: *"so user clicks and
    highlights each bubble"*. A different highlight on one page is the most
    visible way this could drift."""
    sel_shared = _block(SHARED.read_text(), ".gf-pill:has(input:checked)")
    sel_gig = _block(GIG_PAGE.read_text(), "#slotList .slot-pill:has(input:checked),")
    for prop in ("background", "border-color", "color"):
        assert sel_shared[prop] == sel_gig[prop], (
            "the selected pill differs on %s: shared %s vs gig modal %s"
            % (prop, sel_shared[prop], sel_gig[prop]))

    hov_shared = _block(SHARED.read_text(), ".gf-pill:hover")
    hov_gig = _block(GIG_PAGE.read_text(), "#slotList .slot-pill:hover,")
    for prop in ("background", "border-color"):
        assert hov_shared[prop] == hov_gig[prop], (
            "the hover state differs on %s" % prop)


def test_the_shared_pill_undoes_what_its_own_page_would_do_to_it():
    """Not a copy of the gig modal's resets -- the opposite point. A pill is
    a `<label>` containing an `<input>`, and `gigsfill.css` styles every
    `.field label` as the uppercase caption above an input and every bare
    `input` at `width:100%`. Without these the pill renders as a full-width
    uppercase block with a checkbox leaking out of it, which is what the
    plain-checkbox version looked like."""
    css = SHARED.read_text()
    pill = _block(css, ".gf-pill {")
    assert pill.get("display", "").startswith("inline-flex"), pill.get("display")
    assert pill.get("text-transform") == "none", (
        "`.field label` is uppercase; the pill has to say otherwise")
    assert pill.get("letter-spacing") == "normal"
    assert pill.get("width") == "auto", (
        "a bare `input` is width:100%; the pill must not inherit it")
    assert pill.get("margin") == "0"

    # The nested input is hidden but FOCUSABLE -- the one deliberate
    # difference from the gig modal, where `display:none` means the field
    # cannot be tabbed to or toggled with Space at all. Plain checkboxes
    # could be, so this is the accessibility the pills must not cost.
    inp = _block(css, '.gf-pill input[type="checkbox"],')
    assert inp.get("position") == "absolute" and inp.get("opacity") == "0", inp
    assert "none" not in inp.get("display", ""), (
        "display:none would make the pill unreachable by keyboard")
    assert ":has(input:focus-visible)" in css, (
        "a keyboard user must see which pill they are on")


def test_the_add_artist_modal_is_wide_enough_to_ask_for_one_line():
    """*"If you need to widen this modal to fit the Styles on one line, do
    it."* Eight Styles pills measure ~540px; `.modal-content` spends 32px
    of padding per side, so 550px left 486px and wrapped. The number is
    pinned because a later edit nudging it back down would wrap the row
    again with nothing else looking wrong."""
    page = (ROOT / "app/user-profile.html").read_text()
    i = page.index('id="addArtistModal"')
    block = page[i:i + 900]
    m = re.search(r'class="modal-content" style="max-width:\s*(\d+)px', block)
    assert m, block[:400]
    assert int(m.group(1)) >= 680, (
        "the Add Artist modal is %spx; the Styles row needs ~540px plus "
        "64px of padding" % m.group(1))
