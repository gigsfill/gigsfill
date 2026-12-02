"""The two banners above the venue calendar share one column grid.

2026-12-02, the owner: *"the two banners at the top of the venue calendar
page...In the top banner, let's put each line with a date in it's own
little section, exactly as you have the Pending Hold section below it...
And, Let's vertically line up the info in both banners. the Date area,
then line up the Gig Name so they start a little after the date, then,
the bubble with info after this, these three columns of info should
vertically align. so leave enough room for the longest possible in each
column. I don't want these space across the page however. and, the gig
title is probably the longest potential column, so let's move it after
the bubbles so they can all line up."*

Then: *"top banner, let's make this the same green color we use for gigs
in process like we do under Gig Line-Up...Hold gigs are blue, make these
ones green"* and *"make the lower banner the same blue we use in gig
Line-up page too, consistent"*.

WHY THIS FILE EXISTS. The alignment asked for is BETWEEN two banners
drawn by two different scripts, `venue-picked-banner.js` and
`venue-hold-offers-banner.js`. Column widths pasted into both would line
up on the day they were written and drift the first time either file was
touched, with nothing failing and nobody noticing until the page looked
wrong again. So the widths live in `app/static/css/venue-banners.css`,
both scripts emit the same class names, and this fails if either starts
declaring its own.

ORDER IS DATE -> INFO -> TITLE, which is the owner's own correction: the
title is the longest and least predictable column, so it goes last where
nothing has to line up after it.

NOT WHAT THIS CHECKS: how any of it looks. There is no browser here and
jsdom has no layout engine, so this reads declarations, class names and
DOM order -- see `no_browser_so_no_css_geometry`. It cannot tell you the
columns actually line up on screen; it can tell you both banners are
asking for the same ones from the same place.
"""

import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
CSS = ROOT / "app" / "static" / "css" / "venue-banners.css"
PICKED = ROOT / "app" / "static" / "js" / "venue-picked-banner.js"
HOLD = ROOT / "app" / "static" / "js" / "venue-hold-offers-banner.js"
PAGE = ROOT / "app" / "venue-create-gigs.html"

BANNERS = {"picked": PICKED, "hold": HOLD}


def _css():
    """The stylesheet with CSS comments blanked, newlines kept.

    Its header quotes the owner's request verbatim -- *"I don't want
    these space across the page"* -- and explains what
    `justify-content: space-between` used to do, so an unstripped search
    for that string finds the explanation and reports it as the bug. The
    first draft of this file did exactly that and failed against correct
    CSS, which is the same comments-are-not-code trap the JS reader
    below exists for.
    """
    src = CSS.read_text(encoding="utf-8")
    return re.sub(r"/\*[\s\S]*?\*/",
                  lambda m: re.sub(r"[^\n]", " ", m.group(0)), src)


def _code(path):
    """Comments blanked, newlines kept.

    Both scripts quote the owner's request and the old markup in their
    comments, so an unstripped search finds the explanation and calls it
    the code. That trap has bitten this repo repeatedly.
    """
    src = path.read_text(encoding="utf-8")
    src = re.sub(r"/\*[\s\S]*?\*/",
                 lambda m: re.sub(r"[^\n]", " ", m.group(0)), src)
    return re.sub(r"(^|[^:])//[^\n]*", r"\1", src)


def test_the_page_loads_the_shared_stylesheet():
    page = PAGE.read_text(encoding="utf-8")
    m = re.search(r"venue-banners\.css\?v=(\d+)", page)
    assert m, (
        "the page does not link venue-banners.css with a cache-buster, so "
        "the shared grid is either missing or not being served to anyone "
        "with the old file cached")


def test_the_grid_is_declared_once_and_has_three_columns():
    css = _css()
    m = re.search(r"\.vb-grid\s*\{([^}]*)\}", css)
    assert m, "the .vb-grid rule is gone"
    body = " ".join(m.group(1).split())
    assert "display: grid" in body, body
    cols = re.search(r"grid-template-columns:\s*([^;]+);", body)
    assert cols, "no grid-template-columns: %s" % body
    tracks = cols.group(1).split()
    assert len(tracks) == 3, (
        "the grid has %d columns, not the three the owner asked for: %s"
        % (len(tracks), tracks))
    # The first two are fixed so the rows agree; the last is the title and
    # may size to content.
    assert "var(--vb-col-date)" in tracks[0], tracks
    assert "var(--vb-col-info)" in tracks[1], tracks


def test_not_spread_across_the_page():
    """*"I don't want these space across the page however."*

    `justify-content: space-between` is what the Pending Hold row used to
    do, and it pushed the status to the far right edge so no two rows
    started in the same place. Fixed-width columns are the replacement,
    and the old behaviour must not come back in either script.
    """
    css = _css()
    assert "space-between" not in css, (
        "the shared grid uses space-between, which spreads the columns to "
        "the page edges -- the thing the owner ruled out")
    for name, path in BANNERS.items():
        code = _code(path)
        assert "space-between" not in code, (
            "%s banner still spreads a row with space-between" % name)


@pytest.mark.parametrize("name", sorted(BANNERS))
def test_each_banner_uses_the_shared_classes(name):
    code = _code(BANNERS[name])
    for cls in ("vb-row", "vb-grid", "vb-date", "vb-info", "vb-title"):
        # As a WHOLE class token. `"vb-row" in code` is satisfied by
        # `class="vb-rows"`, the wrapper around the rows -- so a mutant
        # that removed the per-night section entirely survived the first
        # draft of this check. The same prefix trap as
        # `switchTab('showcases'` matching `switchTab('showcasesX'`.
        # A WHOLE token, anywhere in the code -- not only inside a
        # literal `class="..."`. The hold banner composes its class
        # (`const _rowCls = 'vb-row ' + bubbleCls`), so requiring the
        # literal attribute failed against correct code. The negative
        # lookahead is what matters: it rejects `vb-rows`, the wrapper,
        # which a plain `in` check accepted and let a real mutant
        # through.
        assert re.search(r"\b" + re.escape(cls) + r"(?![-\w])", code), (
            "the %s banner does not use the shared `%s` class, so its "
            "columns cannot line up with the other banner's" % (name, cls))


@pytest.mark.parametrize("name", sorted(BANNERS))
def test_neither_banner_declares_its_own_column_widths(name):
    """The whole point. Two copies of a width align once and then drift.

    Checked against the ROW markup only: a chip inside the info column
    may still set its own padding, and the heading may set a font size.
    What must not appear is a width/flex-basis/grid-template on the row
    itself.
    """
    code = _code(BANNERS[name])
    rows = re.findall(r"vb-grid[^`']*", code)
    assert rows, "no vb-grid markup found in the %s banner" % name
    for chunk in rows:
        bad = re.findall(
            r"(grid-template-columns|flex-basis|min-width|max-width|"
            r"width)\s*:\s*[^;\"']+", chunk)
        assert not bad, (
            "the %s banner sets its own column sizing inline (%s); the "
            "widths belong in venue-banners.css so both banners share "
            "them" % (name, bad))


@pytest.mark.parametrize("name", sorted(BANNERS))
def test_the_title_column_comes_last(name):
    """The owner's own correction: the title is the longest column, so it
    goes after the info bubbles where nothing has to line up after it."""
    code = _code(BANNERS[name])
    chunk = re.search(r"vb-grid[\s\S]{0,900}", code)
    assert chunk, "no vb-grid markup in the %s banner" % name
    body = chunk.group(0)
    pos = {c: body.find("vb-" + c) for c in ("date", "info", "title")}
    assert all(v >= 0 for v in pos.values()), (
        "the %s banner is missing a column: %s" % (name, pos))
    assert pos["date"] < pos["info"] < pos["title"], (
        "the %s banner's columns are in the order %s; the owner asked for "
        "date, then the info bubbles, then the title LAST"
        % (name, sorted(pos, key=pos.get)))


def test_the_accents_are_the_gig_line_up_tabs_own_colours():
    """Green for a pick nobody has sent, cyan for an offer that is out --
    the values `venue-lineup.js` already uses, so the banners and the tab
    they point at cannot disagree about what a colour means."""
    css = _css()
    lineup = (ROOT / "app" / "static" / "js"
              / "venue-lineup.js").read_text(encoding="utf-8")

    # What the tab uses, read from the tab rather than restated here.
    assert "rgba(34,197,94,0.8)" in lineup, (
        "the Gig Line-Up tab no longer paints a picked night green; the "
        "banner accent below was taken from it")
    assert "rgba(6,182,212,0.8)" in lineup, (
        "the Gig Line-Up tab no longer paints an offer-out night cyan")

    picked = re.search(r"--vb-accent-picked:\s*([\d,\s]+);", css)
    hold = re.search(r"--vb-accent-hold:\s*([\d,\s]+);", css)
    assert picked and hold, "the accent variables are gone"
    assert [x.strip() for x in picked.group(1).split(",")] == ["34", "197", "94"], (
        "the top banner is not the Gig Line-Up green: %s" % picked.group(1))
    assert [x.strip() for x in hold.group(1).split(",")] == ["6", "182", "212"], (
        "the bottom banner is not the Gig Line-Up cyan: %s" % hold.group(1))

    # And each banner is wired to its own accent, by id.
    assert re.search(r"#venuePickedBanner\s*\{[^}]*--vb-accent:\s*"
                     r"var\(--vb-accent-picked\)", css), (
        "the top banner is not wired to the green accent")
    assert re.search(r"#venueHoldOffersBanner\s*\{[^}]*--vb-accent:\s*"
                     r"var\(--vb-accent-hold\)", css), (
        "the bottom banner is not wired to the cyan accent")


def test_neither_banner_hardcodes_the_old_violet():
    """Both cards were violet before. A leftover `124,107,255` or
    `139,92,246` on a card or row means one part of a banner kept the old
    colour while the rest moved."""
    for name, path in BANNERS.items():
        code = _code(path)
        card = re.search(r"vb-card[\s\S]{0,400}", code)
        if not card:
            continue
        for old in ("124,107,255", "139,92,246", "a78bfa"):
            assert old not in card.group(0), (
                "the %s banner's card still carries the old violet %s"
                % (name, old))


def test_a_long_title_cannot_break_the_alignment():
    """One row growing taller than its neighbours undoes the alignment the
    title was moved to the end to preserve, and an unbreakable string in
    a grid track makes the row wider than the card and scrolls the page
    sideways.

    Asserted over the UNION of every rule whose selector mentions the
    class, which is what the browser applies. Two earlier drafts each
    read ONE rule and failed against correct CSS: a bare
    `\.vb-title\s*\{` matched the combined
    `.vb-date, .vb-info, .vb-title { min-width: 0 }`, and anchoring it to
    the start of a line matched that same rule again, because its
    selector list puts `.vb-title {` on a line of its own.
    """
    css = _css()

    def decls(cls):
        """Every declaration that lands on `cls`, from any rule."""
        out = []
        for m in re.finditer(r"([^{}]+)\{([^}]*)\}", css):
            sel = m.group(1)
            if re.search(r"\." + re.escape(cls) + r"(?![-\w])", sel):
                out.append(" ".join(m.group(2).split()))
        return " ".join(out)

    title = decls("vb-title")
    assert title, "nothing styles .vb-title at all"
    for need in ("text-overflow: ellipsis", "white-space: nowrap",
                 "overflow: hidden"):
        assert need in title, (
            "`%s` is missing from .vb-title, so a long gig title will "
            "wrap and make its row taller than the ones above and below "
            "it: %s" % (need, title))
    for cls in ("vb-date", "vb-info", "vb-title"):
        assert "min-width: 0" in decls(cls), (
            ".%s has no `min-width: 0`, so a long unbroken title or "
            "artist name will refuse to shrink and push the row wider "
            "than the page" % cls)


def test_the_type_is_small_and_declared_once():
    """*"you changed the font sizes, i liked the smaller fonts so more
    info fits."*

    Moving the rows onto shared classes dropped the inline `font-size`
    each one used to carry (0.88rem on the hold date, 0.82rem on its
    status), so every cell inherited the page's larger body size --
    bigger than before, the opposite of what these banners are for. The
    size now lives on `.vb-grid`, one number for both banners.

    Two halves, and the second is the one that regressed: the size has to
    be SMALL, and neither script may restate it.
    """
    css = _css()
    grid = re.search(r"\.vb-grid\s*\{([^}]*)\}", css)
    assert grid, "the .vb-grid rule is gone"
    size = re.search(r"font-size:\s*([\d.]+)rem", grid.group(1))
    assert size, (
        "the shared grid declares no font-size, so every cell inherits "
        "the page's body size -- which is how this regressed: %s"
        % " ".join(grid.group(1).split()))
    assert float(size.group(1)) <= 0.8, (
        "the row type is %srem; these banners are a scan of what needs "
        "attention, so more rows visible beats bigger text. It was 0.82 "
        "and 0.88 inline before, and the owner asked for smaller."
        % size.group(1))

    for name, path in BANNERS.items():
        code = _code(path)
        rows = re.findall(r"vb-(?:date|info|title)\"[^>]*", code)
        for chunk in rows:
            assert "font-size" not in chunk, (
                "the %s banner sets its own font-size on a shared column "
                "(%s); the size belongs on .vb-grid so both banners "
                "agree" % (name, chunk[:70]))


def test_each_night_reads_as_its_own_area():
    """*"the top banner, you didn't put each line its own area like the
    Pending Hold date line."*

    Reported twice, the second time with a screenshot showing the
    Pending Hold row correctly boxed and the two rows above it not --
    from IDENTICAL markup. Running the real banner and dumping the DOM
    confirmed both emit `class="vb-row"` with no inline style, so the
    only thing that differed was `rgba(var(--vb-accent), ...)`: a custom
    property that fails to resolve makes the whole declaration invalid
    and the browser DROPS it, leaving no border at all.

    So the box is built from values that always resolve and the accent
    only TINTS it afterwards. Both halves are asserted, because the
    point is that the row survives the tint being unavailable.
    """
    css = _css()

    decls = []
    for m in re.finditer(r"([^{}]+)\{([^}]*)\}", css):
        if re.search(r"(?<![-\w])\.vb-row(?![-\w])", m.group(1)):
            decls.append(" ".join(m.group(2).split()))
    assert decls, "nothing styles .vb-row at all"
    body = " ".join(decls)

    # A fill that CONTRASTS with the card, which on a dark UI means a
    # translucent WHITE one -- `rgba(255,255,255,0.055)` reads as a
    # raised panel where `rgba(0,0,0,0.35)` was dark-on-dark and barely
    # separated. An earlier draft of this test required alpha >= 0.3,
    # which had the relationship backwards: it would now reject the fill
    # that works and accept the one that did not.
    fill = re.search(r"background:\s*rgba\(\s*(\d+)\s*,\s*(\d+)\s*,"
                     r"\s*(\d+)\s*,\s*([\d.]+)\s*\)", body)
    assert fill, "the row has no background fill at all: %s" % body
    r, g, b, a = (int(fill.group(1)), int(fill.group(2)),
                  int(fill.group(3)), float(fill.group(4)))
    light = (r + g + b) / 3 >= 128
    assert light, (
        "the row fill is dark (%d,%d,%d) on an already-dark tinted card, "
        "so it barely separates -- the thing reported three times. A "
        "translucent white fill is how a panel reads here." % (r, g, b))
    assert a > 0, "the fill is fully transparent: %s" % body

    # The border that does NOT depend on the accent. `[^)]` on purpose:
    # this must be the plain rgba, not the var() one.
    base = re.search(r"border:\s*\d+px\s+solid\s+rgba\(\s*[\d\s,]+?"
                     r"([\d.]+)\s*\)", body)
    assert base, (
        "the row's border is built from a custom property only, so it "
        "disappears entirely if that property does not resolve -- the "
        "exact failure reported: %s" % body)
    assert float(base.group(1)) >= 0.3, (
        "the always-resolving border is %s opaque, too faint to read as "
        "a section" % base.group(1))

    # And the tint, as a separate declaration that can fail alone.
    assert re.search(r"border-color:\s*rgba\(var\(--vb-accent\)", body), (
        "the row no longer takes its banner's colour; it should still "
        "TINT with the accent, just not depend on it")
    assert "border-radius" in body and "padding" in body, body


def test_the_lower_banner_has_no_slot_count_chip():
    """*"lower banner, lets lose the bubble '0/1 booked · 1 open'...no
    need for this as this entire banner will go away when they are all
    finalized."*

    The chip answered "how much of this night is still open", and the
    banner's existence already answers it: a night appears here only
    while an offer is out and unanswered. It was a second, noisier way
    of saying the same thing, in the column that has to stay narrow for
    the two banners to line up.

    The COUNTS are still returned by the endpoint and used elsewhere;
    only the chip is gone, so this checks the rendered string rather
    than the field names.
    """
    code = _code(HOLD)
    assert "slotChip" not in code, (
        "the slot-count chip is back in the Pending Hold rows")
    assert "booked ·" not in code and "booked &middot;" not in code, (
        "something is rendering a '0/1 booked - 1 open' style chip again")


def test_it_stacks_on_a_phone():
    """Three columns of these widths do not fit a phone, and the
    alternative to stacking is a sideways scroll."""
    css = _css()
    assert re.search(r"@media[^{]*max-width[^{]*\{[\s\S]*?\.vb-grid\s*\{"
                     r"[^}]*grid-template-columns:\s*1fr", css), (
        "the grid does not collapse to one column at phone width")
