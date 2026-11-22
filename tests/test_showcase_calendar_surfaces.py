"""A showcase gig must never read as a booked one.

The artist's calendar already spends green on open, red on booked, cyan
on booked-by-me, blue on a pending contract and amber on a blast. The
owner is colorblind, so a sixth hue on its own would be asking them to
tell violet from blue in a 0.65rem bubble.

Hence three signals, any one of which carries on its own:
  1. the bubble literally reads "SHOWCASE";
  2. the border is dashed, and nothing else on this calendar is;
  3. it pulses.

These tests pin all three, plus the banner and headcount on the hover
card and the view modal — the two other places the same gig appears.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXTJS = ROOT / "app" / "static" / "js" / "artist-external-gigs.js"
BOOK = ROOT / "app" / "artist-book-gigs.html"
# The PUBLIC profile's calendar, which is a different module and a
# different page from the artist's own booking calendar above.
EXTJS_PROFILE = ROOT / "app" / "static" / "js" / "artist-profile-v2.js"
BOOK_PROFILE = ROOT / "app" / "artist-profile.html"
HOVER_JS = ROOT / "app" / "static" / "js" / "gig-hover-card.js"
HOVER_CSS = ROOT / "app" / "static" / "css" / "gig-hover-card.css"


def _bubble_fn():
    src = EXTJS.read_text()
    return src[src.index("function _bubble(g)"):src.index("function _hoverPayload(")]


def test_a_gathering_showcase_gets_its_own_bubble_class():
    fn = _bubble_fn()
    assert "showcase-gathering" in fn
    # And only while it is still looking: once a room is locked in it is
    # an ordinary gig of the artist's and should look like one.
    assert "sc.status !== 'confirmed'" in fn


def test_the_bubble_says_the_word():
    """The one signal that survives both colorblindness and a reader who
    has never been told what violet means here."""
    assert "'SHOWCASE · '" in _bubble_fn()


def test_the_word_comes_before_the_town_so_truncation_cannot_eat_it():
    """Calendar cells are narrow and the bubble is a single ellipsised
    line. Whatever is cut has to be the town, never the label."""
    fn = _bubble_fn()
    seg = fn[fn.index("'SHOWCASE · '"):]
    assert seg.index("SHOWCASE") < seg.index("venue_city")


def test_the_bubble_is_dashed_and_pulses():
    css = BOOK.read_text()
    block = css[css.index(".calendar .gig.showcase-gathering {"):]
    block = block[:block.index("}")]
    assert "border-style: dashed" in block
    assert "gig-showcase-pulse" in block
    assert "@keyframes gig-showcase-pulse" in css


def test_the_bubble_is_exactly_the_size_of_every_other_one():
    """2026-11-11, the owner: "it's too high right now, should be the
    exact same size as all the other gig bubbles." The 2px border was
    adding a pixel top and bottom. The border stays -- the dash is one of
    the three cues -- and the padding gives the pixel back, so
    1px padding + 2px border == the base 2px padding + 1px border.
    Measured in Chromium afterwards: every bubble 21.61px tall."""
    css = BOOK.read_text()
    base = css[css.index("    .calendar .gig {"):]
    base = base[:base.index("}")]
    base_pad = re.search(r"padding:\s*(\d+)px (\d+)px", base)
    block = css[css.index(".calendar .gig.showcase-gathering {"):]
    block = block[:block.index("}")]
    sc_pad = re.search(r"padding:\s*(\d+)px (\d+)px", block)
    sc_bw = re.search(r"border-width:\s*(\d+)px", block)
    assert sc_pad, "the thicker border is not compensated at all"
    # The site-wide border is 1px (one rule, further down the sheet).
    base_bw = 1
    for axis in (1, 2):
        assert (int(base_pad.group(axis)) + base_bw
                == int(sc_pad.group(axis)) + int(sc_bw.group(1))), (
            f"axis {axis}: showcase bubbles are a different size")


def test_nothing_else_on_the_calendar_is_dashed():
    """The dash is a signal, not decoration. It only works while it is
    the only one."""
    css = BOOK.read_text()
    dashed = [ln.strip() for ln in css.splitlines()
              if "border-style" in ln and "dashed" in ln]
    assert len(dashed) == 1, dashed


def test_the_pulse_stops_for_anyone_who_asked_it_to():
    """A blinking element is a real problem for some people, and the
    dashes and the word still carry the meaning without it."""
    css = BOOK.read_text()
    assert "@media (prefers-reduced-motion: reduce)" in css
    block = css[css.index("@media (prefers-reduced-motion: reduce)"):]
    block = block[:block.index("\n    }\n") + 8]
    assert "showcase-gathering" in block
    assert "animation: none" in block


def test_the_hover_card_carries_the_badge_and_the_headcount():
    """The number is the question the artist is hovering to ask."""
    src = EXTJS.read_text()
    fn = src[src.index("function _hoverPayload("):]
    fn = fn[:fn.index("\n  }\n")]
    assert "bannerHtml" in fn
    assert "badgeHtml" in fn
    assert "tallyHtml" in fn


def test_the_hover_card_renders_that_banner_above_everything():
    src = HOVER_JS.read_text()
    assert "p.bannerHtml" in src
    assert src.index("p.bannerHtml") < src.index("gf-ghc-header")
    assert ".gf-ghc-banner" in HOVER_CSS.read_text()


def test_the_banner_is_the_one_unescaped_field_and_says_so():
    """It takes HTML by design, so the contract has to be written down
    next to it or the next caller passes a venue name through it."""
    src = HOVER_JS.read_text()
    note = src[max(0, src.index("if (p.bannerHtml)") - 700):src.index("if (p.bannerHtml)")]
    assert "escape" in note.lower()


def test_the_view_modal_banner_is_cleared_for_an_ordinary_gig():
    """One element, reused for every gig the artist clicks. Without the
    reset the last showcase's badge sits above a booked gig's details."""
    src = EXTJS.read_text()
    assert "_setShowcaseBanner" in src
    fn = src[src.index("window.openViewExternalGigModal = function (g) {"):]
    fn = fn[:fn.index("body.innerHTML")]
    assert "_setShowcaseBanner(" in fn
    # And the helper hides itself when handed nothing.
    helper = src[src.index("function _setShowcaseBanner(sc)"):]
    helper = helper[:helper.index("\n  }\n")]
    assert "display = 'none'" in helper


def test_the_modal_has_somewhere_to_put_it():
    html = BOOK.read_text()
    assert 'id="extGigViewBanner"' in html
    # Above the title, not beside it.
    assert html.index('id="extGigViewBanner"') < html.index('id="extGigViewTitle"')


def test_the_calendar_fetches_showcases_with_the_gigs():
    """Per-gig lookups at modal-open time are too late to color a bubble
    or fill a hover card."""
    src = EXTJS.read_text()
    fn = src[src.index("async function loadExternalGigs()"):]
    fn = fn[:fn.index("\n  }\n")]
    assert "Promise.all" in fn
    # 2026-11-21: the call carries `?artist_id=` now. The server used to
    # guess which of a user's artists was meant, and on a two-artist
    # account it guessed wrong -- the second artist's calendar got the
    # FIRST artist's showcases, so no bubble was coloured and the gig read
    # as an ordinary booking at a venue called "TBD".
    assert "/api/showcases?artist_id=" in fn, (
        "the calendar asks for showcases without saying whose")
    assert "_scByGig" in fn


def test_esc_is_defined_in_the_module_that_calls_it():
    """_renderExtGigBody() called a bare _esc() that was never defined
    anywhere -- not in this file, not globally. A ReferenceError on the
    first row of the body, so clicking an external gig threw before the
    modal was unhidden. Verified in a browser before and after.

    Asserted by COUNTING definitions rather than by grepping the name,
    which the 13 call sites would satisfy on their own."""
    src = EXTJS.read_text()
    defs = [ln for ln in src.splitlines()
            if ln.strip().startswith(("function _esc(", "const _esc ", "var _esc "))]
    assert len(defs) == 1, defs


# ── Hide calendar returns the section to its default state ───────────────
#
# 2026-11-21, the owner: *"when user clicks show Calendar and then clicks on
# a gig bubble it opens up the information at the top there. But clicking
# the Hyde calendar button does not work properly. It should simply hide
# everything as if we're in a default state. The show calendar button should
# go back to the calendar."*
#
# `#v2CalDay` and `#v2CalMain` are siblings with the same `.v2-cal-body`
# class, and `#sec-calendar.shut .v2-cal-body { display: none }` hides both
# -- but only while nothing has set an INLINE display on them, because an
# inline style outranks a stylesheet rule. That was fixed for `#v2CalMain`
# on 2026-10-24 and the fix stopped one element short.

def _js_fn(src, name):
    """One JS function, sliced to its own braces."""
    import re
    for pat in (r"window\.%s = async function" % re.escape(name),
                r"window\.%s = function" % re.escape(name),
                r"function %s\(" % re.escape(name)):
        m = re.search(pat, src)
        if m:
            at = m.start()
            break
    else:
        raise AssertionError("not found: %s" % name)
    i, depth = src.index("{", at), 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[at:j + 1]
    raise AssertionError("unbalanced braces in %s" % name)


def test_hide_undoes_every_inline_display_that_opening_a_day_sets():
    """The pairing, asserted rather than promised in a comment.

    `v2OpenDay` pins things open with inline `display` values; the hide path
    has to put every one of them back, or the stylesheet cannot collapse the
    section. The bug was ONE element missed out of two, so the guard that
    matters is not "does it clear #v2CalDay" -- it is "does it clear
    everything the opener touched", which keeps holding when the opener
    grows a third.
    """
    import re
    src = EXTJS_PROFILE.read_text()
    opener = _js_fn(src, "v2OpenDay")
    toggle = _js_fn(src, "v2ToggleCal")
    back = _js_fn(src, "v2BackToCal")
    undone = toggle + back

    # Every id the opener sets an inline display on.
    touched = set(re.findall(
        r'\$\("(\w+)"\)\.style\.display\s*=', opener))
    assert touched, "v2OpenDay no longer sets any inline display -- re-read this"
    assert "v2CalDay" in touched, sorted(touched)

    for el in sorted(touched):
        assert (re.search(r'\$\("%s"\)\.style\.display\s*=' % el, undone)
                or re.search(r'"%s"' % el, toggle)), (
            "v2OpenDay pins #%s open with an inline display and neither "
            "v2ToggleCal nor v2BackToCal puts it back -- the stylesheet "
            "cannot hide what an inline style is holding open" % el)


def test_hide_clears_the_two_bodies_rather_than_fighting_the_stylesheet():
    """`removeProperty`, not `display = "none"`.

    Setting none inline would also hide it, and would be wrong: the section
    is governed by `.shut`, and a second mechanism saying the same thing is
    one that can disagree later. `!important` in the stylesheet would be the
    same mistake from the other side.
    """
    src = EXTJS_PROFILE.read_text()
    toggle = _js_fn(src, "v2ToggleCal")
    assert "removeProperty(\"display\")" in toggle, toggle
    assert '"v2CalMain", "v2CalDay"' in toggle, (
        "both bodies have to be cleared; clearing one is the original bug")
    html = BOOK_PROFILE.read_text()
    assert "!important" not in html[html.index("#sec-calendar.shut"):
                                    html.index("#sec-calendar.shut") + 400]


def test_hide_resets_before_it_clears():
    """Order, not presence.

    `v2BackToCal()` SETS `display:block` on #v2CalMain, so clearing the
    inline styles before calling it would put one straight back and this
    would be the same bug again.
    """
    src = EXTJS_PROFILE.read_text()
    toggle = _js_fn(src, "v2ToggleCal")
    # Inside the else-branch, which is the hide path.
    tail = toggle[toggle.rindex("} else {"):]
    assert "v2BackToCal()" in tail, tail
    assert tail.index("v2BackToCal()") < tail.index("removeProperty"), (
        "the inline styles are cleared before the reset that re-adds one")


def test_the_calendar_hide_under_node():
    """Drives tests/js/calendar_hide_returns_to_default.js, which runs the
    REAL `v2ToggleCal` and `v2BackToCal` against the section's own markup:
    show, click a night, hide, show again."""
    import os
    import subprocess
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    res = subprocess.run(
        ["node", os.path.join("tests", "js",
                              "calendar_hide_returns_to_default.js")],
        cwd=root, capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout
