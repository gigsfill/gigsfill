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

#: The banners that still use the SHARED `.vb-*` grid.
#:
#: 2026-12-04: the picked panel left it. The owner, of what is now the
#: "Ready To Finalize" panel: *"make it look exactly like the Unpublished
#: Gigs banner, the text, colors, dashed outline, etc."* That panel is
#: `venue-lineup.js`'s `_draftStrip`, which is not a `.vb-*` card at all --
#: it is a dashed box with a flex row per date -- so matching it meant
#: dropping the three-column grid this file was written to protect.
#:
#: The grid's own reason has not been repealed and the hold banner keeps
#: it: *"these three columns of info should vertically align"*, between
#: TWO banners that sat one above the other. There is now only one card in
#: that family above the calendar, and the other summary is a different
#: shape by instruction, so there is nothing left for its columns to line
#: up with.
#:
#: Kept as a named list rather than deleting the three checks, because the
#: hold banner is still a `.vb-*` card and the drift those checks catch --
#: a width pasted inline, a title column moved before the info one -- is
#: still possible in it. `test_the_picked_panel_matches_the_drafts_panel`
#: below pins what replaced them.
GRID_BANNERS = {"hold": HOLD}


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


@pytest.mark.parametrize("name", sorted(GRID_BANNERS))
def test_each_banner_uses_the_shared_classes(name):
    code = _code(GRID_BANNERS[name])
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


@pytest.mark.parametrize("name", sorted(GRID_BANNERS))
def test_neither_banner_declares_its_own_column_widths(name):
    """The whole point. Two copies of a width align once and then drift.

    Checked against the ROW markup only: a chip inside the info column
    may still set its own padding, and the heading may set a font size.
    What must not appear is a width/flex-basis/grid-template on the row
    itself.
    """
    code = _code(GRID_BANNERS[name])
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


@pytest.mark.parametrize("name", sorted(GRID_BANNERS))
def test_the_title_column_comes_last(name):
    """The owner's own correction: the title is the longest column, so it
    goes after the info bubbles where nothing has to line up after it."""
    code = _code(GRID_BANNERS[name])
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

    # The border, which must not depend on a custom property resolving.
    base = re.search(r"border:\s*\d+px\s+solid\s+"
                     r"rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,"
                     r"\s*([\d.]+)\s*\)", body)
    assert base, (
        "the row's border is built from a custom property only, so it "
        "disappears entirely if that property does not resolve -- the "
        "exact failure reported: %s" % body)
    br, bg, bb, ba = (int(base.group(1)), int(base.group(2)),
                      int(base.group(3)), float(base.group(4)))
    # NOT AN ALPHA FLOOR. The first version of this demanded alpha >= 0.3,
    # which was written against a slate edge and silently measures the
    # wrong thing once the colour changes: white at 0.16 is a brighter
    # edge on this dark card than slate at 0.30. What makes an edge read
    # is that it is LIGHTER than what it sits on, so that is the check --
    # the same correction the fill assertion above needed.
    assert (br + bg + bb) / 3 >= 128, (
        "the row border is dark (%d,%d,%d) on a dark card, so the box has "
        "no visible edge" % (br, bg, bb))
    assert ba >= 0.12, (
        "the border is %s opaque, too faint to read as a section" % ba)

    # And the tint, as a separate declaration that can fail alone.
    # The row border must NOT be the accent any more, and that is the
    # whole of the fourth report: the top card PULSES its border between
    # 0.5 and 0.95 of that same green while the bottom card is static, so
    # a row edged at 0.6 of it was out-shone for most of every cycle and
    # stopped reading as a section. A nested box takes a neutral edge; the
    # colour-coding lives on the card.
    assert not re.search(r"border-color:\s*rgba\(var\(--vb-accent\)", body), (
        "the row border is back on the card's own hue, which is what made "
        "the top banner's rows disappear into a pulsing green card four "
        "times")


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
        "the slot-count chip is back in the Pending Offers rows")
    assert "booked ·" not in code and "booked &middot;" not in code, (
        "something is rendering a '0/1 booked - 1 open' style chip again")


def test_it_stacks_on_a_phone():
    """Three columns of these widths do not fit a phone, and the
    alternative to stacking is a sideways scroll."""
    css = _css()
    assert re.search(r"@media[^{]*max-width[^{]*\{[\s\S]*?\.vb-grid\s*\{"
                     r"[^}]*grid-template-columns:\s*1fr", css), (
        "the grid does not collapse to one column at phone width")


def test_the_cards_pulse_does_not_animate_an_edge():
    """The fourth report's actual cause, which nothing pinned.

    2026-12-02, the owner, for the fourth time: *"top banner is still not
    the same as the lower banner...the lines of dates are not in there
    own section like the lower banner date is!"*

    The first three answers all measured the two banners and found them
    identical -- same markup, same class, same computed background,
    border, padding and parent, confirmed under the page's full cascade
    in a real browser. They ARE identical. The asymmetry was that the
    TOP card pulses and the bottom one (absent an exhausted hold) does
    not, and the pulse animated `border-color` from 0.5 to 0.95 of the
    same green the rows were bordered with at 0.6. For most of every
    cycle the card's own edge was brighter than its rows' edges, in the
    same hue, so they stopped reading as separate boxes.

    A STILL CANNOT SEE THIS, which is the whole lesson: three
    screenshots, a jsdom cascade dump and a computed-style comparison
    all reported no difference, because at any single instant there is
    none. So the rule is pinned as source text instead: a banner card's
    keyframes may animate a GLOW, never an EDGE.

    `box-shadow` is the signal -- it spreads outward into the page
    rather than competing with anything inside the card.
    """
    js = (ROOT / "app" / "static" / "js"
          / "venue-picked-banner.js").read_text(encoding="utf-8")
    i = js.index("@keyframes vpb-pulse")
    frames = js[i:js.index("'}',", i)]

    assert "border-color" not in frames, (
        "the card's pulse animates `border-color` again. The rows inside "
        "it are bordered in the same accent, so the card's edge outshines "
        "theirs for most of every cycle and they stop reading as their "
        "own sections -- reported four times and invisible in any still")
    # Per FRAME, not per keyframes block: a mutant that left the 0%/100%
    # `box-shadow` alone and emptied the 50% one -- a pulse that pulses
    # nothing -- satisfied a bare `"box-shadow" in frames`.
    rest = [ln for ln in frames.splitlines() if "%" in ln and "{" in ln]
    assert len(rest) >= 2, "the pulse no longer has two frames: %s" % frames
    assert all("box-shadow" in ln for ln in rest), (
        "a frame of the pulse sets no `box-shadow`, so the card either "
        "does not glow or snaps between a glow and nothing: %s" % frames)
    shadows = set(ln.split("box-shadow")[1] for ln in rest)
    assert len(shadows) > 1, (
        "every frame sets the SAME `box-shadow`, so nothing moves; this "
        "card is the one thing on the calendar waiting on the venue and "
        "the motion is the point")

    # And the rows must not be tinted with the card's own colour, so this
    # cannot come back by the other door.
    css = (ROOT / "app" / "static" / "css"
           / "venue-banners.css").read_text(encoding="utf-8")
    bare = re.sub(r"/\*[\s\S]*?\*/", "", css)
    start = bare.index(".vb-row {")
    row = bare[start:bare.index("}", start)]
    assert "--vb-accent" not in row, (
        "the row box is tinted with `--vb-accent` -- the same colour as "
        "the card around it. A nested box takes a neutral edge; the "
        "colour-coding belongs to the card")


def test_the_lower_banner_says_PENDING_OFFERS():
    """2026-12-02, the owner: *"venue calendar, banner say PENDING HOLDS,
    change to PENDING OFFERS"*.

    "Hold" is this codebase's INTERNAL word -- `hold_status`,
    `gig_waitlist`, `/hold/respond/{token}`, the rotation -- and it had
    leaked onto the one line a venue reads above its own calendar. A
    venue does not hold anything; it has made an offer and is waiting on
    an artist, which is also how the banner directly above this one is
    framed (*"...picked - no offer sent yet"*), so the two now read as
    one sentence about who owes whom a move.

    The label is uppercased by `.vb-head-label`'s `text-transform`, which
    is why the source says "pending offer" in lower case and the screen
    says PENDING OFFERS. Asserted on the SOURCE string rather than the
    rendered one for that reason, and comments are stripped first because
    the new block quotes the old wording and the owner's request.
    """
    code = _code(HOLD)
    assert "pending hold" not in code.lower(), (
        "the banner still calls them holds: %r"
        % re.findall(r"[^\n]*pending hold[^\n]*", code, re.I))
    # Both arms -- the plain count and the "N needs your call" one. A
    # mutant changing only one leaves the wording depending on whether
    # anything is exhausted, which is the hardest kind of copy bug to
    # notice because most of the time it reads correctly.
    arms = re.findall(r"pending offer\$\{", code)
    assert len(arms) == 2, (
        "expected both header arms to say 'pending offer', found %d: %r"
        % (len(arms), re.findall(r"[^\n]*pending[^\n]*", code)))
    assert "s' : ''" in code or "'' : 's'" in code, (
        "the label no longer pluralises, so one offer reads 'offers'")


def test_the_banner_keeps_hold_as_its_ADDRESS():
    """The label changed; the address did not.

    `#venueHoldOffersBanner` and `/api/me/venue-hold-offers` are what the
    page and the server agree on -- the same split as `lineup` the tab
    versus "Gig Line-Up" the label, settled earlier the same day. A sweep
    that renamed the word everywhere would break the element lookup and
    404 the feed, and the banner would simply never appear: the failure
    this pins is a silent one.
    """
    code = _code(HOLD)
    assert "venueHoldOffersBanner" in code, (
        "the banner element id was renamed with the label; the page's own "
        "div is `venueHoldOffersBanner` and nothing would be found")
    assert "/api/me/venue-hold-offers" in code, (
        "the feed URL was renamed with the label; that endpoint is "
        "`/api/me/venue-hold-offers` and this would 404 into an empty "
        "banner")
    page = PAGE.read_text(encoding="utf-8")
    assert 'id="venueHoldOffersBanner"' in page, (
        "the page's banner div was renamed too")
    assert "refreshVenueHoldOffersBanner" in code, (
        "the global other scripts call after a hold action is gone")


def test_both_banner_assets_were_redeployed():
    """The cache-buster IS the deploy. A row-box fix nobody is served is
    not a fix -- and this one has been reported four times, so a stale
    copy is the single most expensive thing that could happen to it.
    """
    page = (ROOT / "app" / "venue-create-gigs.html").read_text(
        encoding="utf-8")
    for name, floor in (("venue-banners.css", 5),
                        ("venue-picked-banner.js", 4),
                        ("venue-hold-offers-banner.js", 25)):
        m = re.search(re.escape(name) + r"\?v=(\d+)", page)
        assert m, "%s is loaded with no cache-buster" % name
        assert int(m.group(1)) >= floor, (
            "%s is still on ?v=%s (needs >= %d), so this change is not "
            "being served to anyone with the old file cached"
            % (name, m.group(1), floor))


def test_the_picked_panel_matches_the_drafts_panel():
    """What replaced the shared grid, and why it is worth pinning.

    2026-12-04, the owner: *"Ready To Finalize button, the banner that
    shows, make it look exactly like the Unpublished Gigs banner, the
    text, colors, dashed outline, etc."*

    So the picked panel is now `venue-lineup.js:_draftStrip`'s shape --
    the dashed tinted card, a headline of a big number plus words with the
    action button right-justified beside it, one explanatory line, then a
    dashed rule over a scrolling list of rows. GREEN where that one is
    amber, the one deliberate difference: the words and the button tell
    the two states apart, and a venue with both open needs to know which
    list it has scrolled to.

    Pinned as a RELATIONSHIP between the two files, not as literal
    numbers. The thing that breaks here is one panel being restyled and
    the other not, which is exactly how the "make them match" instruction
    gets quietly undone.
    """
    picked = _code(PICKED)
    strip = _code(ROOT / "app" / "static" / "js" / "venue-lineup.js")

    assert "1px dashed" in picked, (
        "the picked panel lost its dashed outline, which is the shape the "
        "owner asked it to share with the Unpublished Gigs panel")
    assert "1px dashed" in strip, (
        "the drafts strip lost its dashed outline -- the picked panel was "
        "made to match THIS, so the pair has drifted")

    # The same structural numbers, read out of each file rather than typed.
    for token in ("border-radius:10px", "padding:10px 12px",
                  "font-size:1.02rem", "margin-right:4px",
                  "max-height:220px"):
        assert token in picked.replace(" ", " "), (
            "the picked panel does not use `%s`, which the drafts panel "
            "does -- the two no longer have the same shape" % token)
        assert token in strip, (
            "the drafts panel no longer uses `%s`; it is the original and "
            "the picked panel was matched to it" % token)

    # The accent is the ONE thing that differs, on purpose.
    assert "34, 197, 94" in picked or "34,197,94" in picked, (
        "the picked panel is not green")
    assert "251,191,36" in strip or "251, 191, 36" in strip, (
        "the drafts panel is not amber; if both are one colour, a venue "
        "with both open cannot tell which list it is reading")

    # And it no longer claims the shared grid it left.
    for cls in ("vb-grid", "vb-date", "vb-info", "vb-title"):
        assert not re.search(r"\b" + re.escape(cls) + r"(?![-\w])", picked), (
            "the picked panel still carries `%s`; `venue-banners.css` "
            "would lay it out as a three-column table again and undo the "
            "match with the drafts panel" % cls)
