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
import io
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
    # The same FOUR questions, in the same order. `bookedFull` joined
    # them on 2026-12-02 and is the exact shape this test was written
    # for: a state added to one ternary and not the other.
    for cond in ("gig.is_draft", "bookedFull", "pickedActs.length",
                 "offersOut.length"):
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
    for hue in ("251,191,36", "239,68,68", "34,197,94", "6,182,212"):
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
    assert int(m.group(1)) >= 22, (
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


def _page_css():
    """Every selector the Line-Up tab's own page can actually resolve."""
    import re
    page = (ROOT / "app" / "venue-create-gigs.html").read_text(
        encoding="utf-8")
    css = ""
    for href in re.findall(r'href="(/app/static/css/[^"?]+)', page):
        f = ROOT / href.lstrip("/")
        if f.exists():
            css += f.read_text(encoding="utf-8")
    css += "\n".join(m.group(1) for m in
                      re.finditer(r"<style[^>]*>([\s\S]*?)</style>", page))
    assert css.strip(), "the page resolved no stylesheets at all"
    return css


def _lineup_buttons():
    """Every `<button>` this tab emits, as (classes, markup).

    Comments are blanked first, newlines kept: the file explains the old
    `btn-primary` bug in prose, and a sweep that reads its own
    explanation as code is the trap this repo has hit repeatedly.
    """
    import re
    js = JS.read_text(encoding="utf-8")
    js = re.sub(r"/\*[\s\S]*?\*/",
                lambda m: re.sub(r"[^\n]", " ", m.group(0)), js)
    js = re.sub(r"(?m)^\s*//.*$", "", js)
    out = []
    for m in re.finditer(r"<button\b", js):
        # To the closing `>` of the open tag, across the string
        # concatenation the markup is built from.
        #
        # Sliced to `</button>` rather than a fixed 700 characters: an
        # open tag built from six concatenated lines with a long tooltip
        # already runs past that, and when one did on 2026-12-04 the
        # `class=` fell outside the window and the button was reported as
        # having no class -- a windowing miss reading as a styling bug.
        # CLAUDE.md's rule about fixed windows, in its smallest form.
        _close = js.find("</button>", m.start())
        chunk = js[m.start():(_close if _close > 0 else m.start() + 4000)]
        end = chunk.find(">")
        tag = chunk[:end if end > 0 else len(chunk)]
        cm = re.search(r'class="([^"]+)"', tag)
        out.append((cm.group(1).split() if cm else [], tag))
    assert len(out) >= 8, (
        "only %d buttons found in venue-lineup.js; the scan is broken, "
        "not the file" % len(out))
    return out


def _style_helper_bodies():
    """Every `function _x(...) { ... }` in `venue-lineup.js` that RETURNS a
    style string, as name -> body text.

    Needed because a style may be composed rather than typed: 2026-12-05
    introduced `_tintBtn(accent, color)`, so two buttons carry
    `style="' + _tintBtn('6, 182, 212', '#67e8f9') + '"` and a reader
    looking only at the attribute's own text sees no `background` and no
    `border` and calls a correctly styled button bare.

    FOLLOWED ONE CALL DEEP, which is the convention
    `tests/test_modal_backdrop.py` settled on for exactly this shape --
    and brace-matched rather than sliced to the next `function`, per
    CLAUDE.md on fixed windows.
    """
    src = _code()
    out = {}
    for m in re.finditer(r"function\s+(_\w+)\s*\([^)]*\)\s*\{", src):
        i = src.index("{", m.end() - 1)
        depth, j = 0, i
        while j < len(src):
            if src[j] == "{":
                depth += 1
            elif src[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        body = src[i:j + 1]
        if "background" in body and "border" in body:
            out[m.group(1)] = body
    return out


def _lineup_buttons_with_style():
    """Every button, as (classes, inline style text).

    The style text is the attribute's own expression PLUS the body of any
    local helper it calls -- see `_style_helper_bodies`.
    """
    helpers = _style_helper_bodies()
    out = []
    for classes, tag in _lineup_buttons():
        sm = re.search(r"style=\"([\s\S]*?)\\?\"(?:\s*\+|\s*>|$)", tag)
        style = sm.group(1) if sm else ""
        for name, body in helpers.items():
            if re.search(r"\b" + re.escape(name) + r"\s*\(", style):
                style += body
        out.append((classes, tag, style))
    return out


def test_no_lineup_button_renders_as_a_bare_browser_control():
    """2026-12-02, the owner: *"gig lineup page, make other buttons same
    as we just changed, unpick, send offer etc"*.

    The reported failure is specific: a `<button>` that resolves NO
    background and NO border looks like the operating system's grey
    submit button dropped into a dark page. That happens two ways -- an
    undefined class (`btn-primary`, which no stylesheet here defines), or
    no styling at all.

    So this asks the property rather than the class list: every button
    either carries a site `.btn` class the page's own stylesheets define,
    or sets its own `background` and `border` inline. Both are legitimate
    -- this file's three disclosure bars and two text links are
    deliberately not site buttons -- and neither leaves a bare control.

    It reads the stylesheets instead of naming `.btn.primary`, so it
    survives a rename, and it fails on a NEW button added with nothing.
    """
    css = _page_css()
    bad = []
    for classes, tag, style in _lineup_buttons_with_style():
        site = [c for c in classes
                if not c.startswith("lineup-")
                and re.search(r"\." + re.escape(c) + r"(?![-\w])", css)]
        own = "background" in style and "border" in style
        if site or own:
            continue
        bad.append((classes or "no class", " ".join(tag.split())[:100]))
    assert not bad, (
        "%d button(s) on the Gig Line-Up tab resolve neither a site button "
        "style nor an inline one, so they render as the browser's own grey "
        "control on a dark page -- which is what the owner reported: %s"
        % (len(bad), bad))


def test_the_action_buttons_are_the_sites_own_two_modifiers():
    """The hierarchy each row was written with survives the rename.

    `btn-primary` became `btn primary` and `btn-secondary` became
    `btn ghost-outline` -- the site's standalone bordered secondary, the
    one `test_notes_to_artists.py` and `test_shared_payout_account.py`
    already pin elsewhere. Every row offers exactly one primary (Pick, or
    Ask, or Send) with its secondaries beside it (Unpick, Send Offer,
    Revoke, Reopen); this fails if a row is quietly promoted to two
    gradients, which is how a dense list stops saying which action is
    being offered.

    Checked per button, not per file -- the correction
    `tests/test_modal_backdrop.py` made on 11-25, where one correct
    handler anywhere in a file passed every handler in it.
    """
    seen = 0
    for classes, tag, _style in _lineup_buttons_with_style():
        if "btn" not in classes:
            continue
        seen += 1
        mods = [c for c in classes
                if c != "btn" and not c.startswith("lineup-")]
        assert len(mods) == 1, (
            "a button carries %d modifiers (%s); one "
            "primary-or-secondary answer per button" % (len(mods), classes))
        assert mods[0] in ("primary", "ghost-outline"), (
            "`%s` is not one of the two modifiers this tab uses" % mods[0])
    # NINE, not eleven (2026-12-03). Two `.btn`s left the tab that day
    # and neither is a regression:
    #
    #   * the second Pick. `pickState` had a `'one'` branch rendering a
    #     bare Pick when exactly one slot matched; the owner asked twice
    #     for single- and multi-slot nights to offer the same control
    #     (*"let's be consistent, even though there is only one slot
    #     open, show the pulldown"*), so there is now one Pick, beside a
    #     dropdown, in every case.
    #   * "Booked". It was a DISABLED `btn ghost-outline`, and a
    #     disabled button still reads as a control -- the owner's own
    #     rule from the day before: filled means pressable, hollow means
    #     "this is what is true", and a badge shaped like a button is a
    #     button to the eye. It is a `<span>` now, so it is no longer a
    #     button and correctly not counted here.
    #
    # A floor that still said eleven would be pinning the leftovers --
    # the shape `test_review_gate.py` had when it pinned `date('now')`.
    assert seen >= 9, (
        "only %d buttons are on the site's `.btn`; the owner asked for the "
        "row actions -- Pick, Unpick, Send Offer, Ask, Send, Revoke, "
        "Reopen and the two Finalize/Ask-dates sends" % seen)


def test_the_back_out_actions_stay_secondary():
    """Which button is the gradient is the row's whole message.

    `test_the_action_buttons_are_the_sites_own_two_modifiers` allows
    either modifier on any button, so promoting Unpick to a gradient
    would pass it -- and a row whose Unpick shouts as loudly as its Pick
    tells the venue to undo the thing it just did. These four are the
    back-out and the step beside a bigger one, so they are pinned
    secondary by name:

      * `lineup-pick-btn` in its UNPICK branch (the same class serves
        Pick, so this is matched on the `data-action="unpick"` beside it)
      * `lineup-offer-btn`  -- Send Offer, beside Ask
      * `lineup-revoke`     -- take a live offer back
      * `lineup-reopen`     -- try an act that already said no
    """
    js = JS.read_text(encoding="utf-8")
    js = re.sub(r"/\*[\s\S]*?\*/",
                lambda m: re.sub(r"[^\n]", " ", m.group(0)), js)
    for needle, label in (
            ('data-action=\\"unpick', "Unpick"),
            ("lineup-offer-btn", "Send Offer"),
            ("lineup-revoke", "Revoke"),
            ("lineup-reopen", "Reopen"),
    ):
        i = js.find(needle.replace("\\", ""))
        assert i > 0, "%s is gone from the tab" % label
        # Back to the `<button` that opens this tag.
        j = js.rfind("<button", 0, i + 200)
        assert j > 0, "%s is not inside a button" % label
        tag = js[j:i + 200]
        assert "ghost-outline" in tag, (
            "%s is not the site's secondary button -- a back-out action "
            "rendered as the row's gradient reads as the thing to press"
            % label)
        assert "btn primary" not in tag, (
            "%s was promoted to the row's primary gradient" % label)


def test_a_converted_button_dropped_its_hand_rolled_copy():
    """Revoke and Reopen each re-typed `.btn.ghost-outline` inline --
    `background: transparent`, a 1px `var(--border)` edge, a 7px radius
    and `--text-gray` -- minus its hover.

    Taking the class and KEEPING the inline copy would be the worse
    outcome: inline wins the cascade, so the button would look unchanged
    while reading as fixed. This fails if either copy comes back.
    """
    js = JS.read_text(encoding="utf-8")
    js = re.sub(r"/\*[\s\S]*?\*/",
                lambda m: re.sub(r"[^\n]", " ", m.group(0)), js)
    for cls in ("lineup-revoke", "lineup-reopen"):
        i = js.index(cls)
        tag = js[i:js.index("</button>", i)]
        assert "btn ghost-outline" in js[max(0, i - 120):i + 40], (
            "`%s` is no longer on the site's secondary class" % cls)
        assert "background:transparent" not in tag.replace(" ", ""), (
            "`%s` carries the class AND its old inline background, which "
            "wins the cascade -- the class does nothing" % cls)


def test_a_disabled_lineup_button_looks_disabled():
    """The roster's "Booked" button is rendered `disabled`, and until
    2026-12-02 `.btn` had no disabled state in ANY of the page's
    stylesheets -- so a disabled button kept its full background, its
    shadow, its hover lift and `cursor: pointer`.

    THE CASCADE IS THE SUBSTANCE HERE. `.btn:disabled` ties with
    `.btn.primary` and `.btn.ghost-outline` at (0,2,0), so only source
    order decides; and `.btn.primary:hover` is (0,2,1), which beats a
    bare `.btn:disabled`. Both are asserted, because a rule that is
    present but outranked is indistinguishable from no rule at all on
    screen while looking perfectly correct in the file.
    """
    import re
    css = (ROOT / "app" / "static" / "css" / "gigsfill.css").read_text(
        encoding="utf-8")
    bare = re.sub(r"/\*[\s\S]*?\*/", "", css)

    # NOT `bare.find(".btn:disabled")`: that string is a prefix of
    # `.btn:disabled:hover`, so deleting every plain arm and leaving only
    # the hover one -- a button that looks live until the mouse is on it --
    # satisfied the naive search. A mutation run caught exactly that. The
    # arm has to END at a comma or the brace.
    m_dis = re.search(r"\.btn(?::disabled|\[disabled\])\s*[,{]", bare)
    assert m_dis, (
        "`.btn` has no plain disabled arm -- only a `:hover` one would "
        "leave a disabled button looking live until the pointer is on it")
    i_dis = m_dis.start()
    assert i_dis > 0, (
        "`.btn` has no disabled state, so a disabled site button looks "
        "exactly like a live one -- the Line-Up tab's Booked button, the "
        "Email Center's Send Email and the contract pagination all ship "
        "that way")

    for mod in (".btn.primary", ".btn.ghost-outline"):
        i = bare.find(mod)
        assert 0 < i < i_dis, (
            "`%s` is defined at %d and `.btn:disabled` at %d -- they tie "
            "on specificity, so the disabled rule must come LAST or the "
            "modifier's background wins and nothing looks disabled"
            % (mod, i, i_dis))

    assert ".btn:disabled:hover" in bare or ".btn[disabled]:hover" in bare, (
        "`.btn.primary:hover` is (0,2,1) and outranks a plain "
        "`.btn:disabled`, so hovering a disabled primary button puts the "
        "gradient, the glow and the lift back")

    blk = bare[i_dis:bare.index("}", i_dis)]
    assert "not-allowed" in blk, (
        "a disabled button still shows the pointer cursor, which is the "
        "dead-button signal this repo keeps finding in other forms")


def test_the_shared_stylesheet_was_redeployed():
    """`gigsfill.css` is loaded by 26 pages and the cache-buster IS the
    deploy: a `.btn:disabled` rule nobody is served is not a rule.
    """
    import glob
    import re
    vs = set()
    for f in glob.glob(str(ROOT / "app" / "*.html")):
        t = io.open(f, encoding="utf-8").read()
        vs.update(re.findall(r"gigsfill\.css\?v=(\d+)", t))
    assert vs, "no page links gigsfill.css with a cache-buster"
    assert len(vs) == 1, (
        "pages disagree about which gigsfill.css to load (%s), so some "
        "are served the old file" % sorted(vs))
    assert int(vs.pop()) >= 24, (
        "gigsfill.css is still on an older ?v=, so the disabled-button "
        "rule is not being served to anyone with the old file cached")
