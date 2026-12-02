"""Each date on the Gig Line-Up tab is enclosed in its own colour.

2026-12-02, the owner, looking at the tab: *"add a separator line in
between each date so user can easily distinguish between days, it's a
little crowded now...i like the color bars on the left of each date
section, maybe use that color to surround each date"*.

Each night already carried a 3px colour bar on its left, meaning what has
been decided about it: amber for a draft, green when an act is picked,
cyan when an offer is out, and the plain card border when nothing is
settled. That bar now runs all the way round, and the cards sit further
apart.

THE SURROUND IS THE SEPARATOR. Once every date is enclosed, a rule
between two cards is a third line doing the second one's job -- so there
is no separate divider, which is the shape the owner's own second
sentence suggested.

TWO ALPHAS, NOT ONE. `edge` is tuned to be read as a 3px bar against the
page; the same value stretched round four sides reads as a box shouting,
and fifty of them is worse than the crowding it was meant to fix. So
`edgeSoft` is the same hue much quieter, and the left bar keeps its full
strength.

NOT WHAT THIS CHECKS: how any of it looks. There is no browser here and
jsdom has no layout engine, so this reads the declarations and that the
two colour sets agree about which state is which -- see
`no_browser_so_no_css_geometry`. It does not measure a rendered pixel.
"""

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
JS = ROOT / "app" / "static" / "js" / "venue-lineup.js"


def _code():
    """Comments blanked, newlines kept.

    The new code's comments quote the old `border-left:3px solid` markup
    and the owner's request verbatim, so an unstripped search finds the
    explanation instead of the declaration.
    """
    src = JS.read_text(encoding="utf-8")
    src = re.sub(r"/\*[\s\S]*?\*/",
                 lambda m: re.sub(r"[^\n]", " ", m.group(0)), src)
    return re.sub(r"(^|[^:])//[^\n]*", r"\1", src)


def test_each_night_is_bordered_all_the_way_round():
    code = _code()
    assert re.search(r"'border:1px solid '\s*\+\s*edgeSoft", code), (
        "the date card is no longer surrounded; the owner asked for the "
        "left bar's colour to go round each date")


def test_the_left_bar_keeps_its_full_strength():
    """The surround is additional, not a replacement. The bar at full
    alpha is what makes the state readable while scanning a long
    calendar; the surround is the separation."""
    code = _code()
    assert re.search(r"'border-left:3px solid '\s*\+\s*edge\b", code), (
        "the full-strength left bar is gone, so every night now reads at "
        "the quieter surround weight")


def test_the_two_colour_sets_agree_about_every_state():
    """`edgeSoft` must branch on the same conditions as `edge`.

    This is the half that would drift: a new state added to one ternary
    and not the other gives a card whose border and whose bar disagree
    about what has been decided, which is worse than either colour alone.
    """
    code = _code()
    def _ternary(name):
        m = re.search(r"var %s = ([\s\S]*?);\n" % name, code)
        assert m, "%s is gone" % name
        return m.group(1)

    hard, soft = _ternary("edge"), _ternary("edgeSoft")
    # The same three questions, in the same order.
    for cond in ("gig.is_draft", "pickedActs.length", "offersOut.length"):
        assert cond in hard, "edge no longer asks about %s" % cond
        assert cond in soft, (
            "edgeSoft does not ask about %s, so its border will disagree "
            "with the left bar for that state" % cond)
    assert hard.count("?") == soft.count("?"), (
        "edge and edgeSoft branch a different number of times, so one "
        "state resolves to the wrong colour: %r vs %r"
        % (" ".join(hard.split()), " ".join(soft.split())))
    # Same hues, different weights. A soft value that reused the bar's
    # own alpha is the thing this was written to avoid.
    for hue in ("251,191,36", "34,197,94", "6,182,212"):
        assert hue in soft, "edgeSoft lost the %s hue" % hue
    assert "0.8)" not in soft, (
        "edgeSoft is using the bar's full alpha, which is what made fifty "
        "bordered cards shout: %r" % " ".join(soft.split()))
    # An undecided night stays on the ordinary card border in BOTH, so
    # colour still means "something has been decided here".
    # Matched as the LAST branch, not by a literal paren count -- the
    # first draft spelled out three closing parens and the expression has
    # two, so it failed against correct code.
    assert re.search(r":\s*'var\(--border,#334155\)'\s*\)*\s*$",
                     soft.rstrip()), (
        "an undecided night no longer falls back to the plain border: %r"
        % " ".join(soft.split()))
    assert re.search(r":\s*'var\(--border,#334155\)'\s*\)*\s*$",
                     hard.rstrip()), (
        "and the left bar's fallback changed too: %r" % " ".join(hard.split()))


def test_the_cards_are_further_apart():
    """A border with nothing around it reads as one tall box divided up
    rather than a stack of nights."""
    code = _code()
    m = re.search(r"'style=\"margin-bottom:(\d+)px;padding:", code)
    assert m, "the card's margin is gone"
    assert int(m.group(1)) >= 14, (
        "the date cards are %spx apart; they were 10 and that was the "
        "crowding the owner reported" % m.group(1))


def test_the_cache_buster_moved():
    """A JS fix is not live until every page's `?v=` moves."""
    page = (ROOT / "app" / "venue-create-gigs.html").read_text(encoding="utf-8")
    m = re.search(r"venue-lineup\.js\?v=(\d+)", page)
    assert m, "venue-lineup.js is loaded without a cache-buster"
    assert int(m.group(1)) >= 19, (
        "venue-lineup.js is still on ?v=%s, so this change is not being "
        "served to anyone with the old file cached" % m.group(1))


def test_the_finalize_button_uses_a_class_the_site_defines():
    """2026-12-02, the owner: *"gig line-up tab, the button 'Finalize
    Calendar', let's make this button look like the rest of the site
    buttons."*

    It said `class="btn-primary"`, hyphenated, and `.btn-primary` is
    defined in NONE of the stylesheets `venue-create-gigs.html` loads.
    The site's button is `.btn` plus a modifier, so the hyphenated name
    matched nothing and the button rendered as a bare browser control.

    This asserts the class is one the page can actually resolve, by
    reading the stylesheets rather than hardcoding a name -- a test that
    simply required the string "btn primary" would pass just as happily
    if `.btn` were renamed tomorrow.
    """
    import re
    page = (ROOT / "app" / "venue-create-gigs.html").read_text(
        encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    js = re.sub(r"/\*[\s\S]*?\*/",
                lambda m: re.sub(r"[^\n]", " ", m.group(0)), js)

    m = re.search(r'id="lineupFinalizeBtn"\s*\+?\s*class="([^"]+)"', js) \
        or re.search(r'class="([^"]+)"[^>]*id="lineupFinalizeBtn"', js)
    assert m, "the Finalize Calendar button is gone or lost its id"
    classes = m.group(1).split()

    # Gather every selector the page's own stylesheets define.
    sheets = re.findall(r'href="(/app/static/css/[^"?]+)', page)
    assert sheets, "the page links no stylesheets at all"
    css = ""
    for href in sheets:
        f = ROOT / href.lstrip("/").replace("app/", "app/", 1)
        if f.exists():
            css += f.read_text(encoding="utf-8")
    css += "\n".join(mm.group(1) for mm in
                     re.finditer(r"<style[^>]*>([\s\S]*?)</style>", page))

    defined = [c for c in classes
               if re.search(r"\." + re.escape(c) + r"(?![-\w])", css)]
    assert defined, (
        "the Finalize Calendar button's class(es) %s are defined in none "
        "of the page's stylesheets, so it renders as a bare browser "
        "button -- which is what the owner reported" % classes)
    assert "btn" in classes, (
        "the button does not carry the base `.btn` class, so it gets "
        "none of the site's button shape: %s" % classes)
