"""A booked night is public, and on the ARTIST calendar it is blue again.

2026-12-02, the owner reversed the colour half of this file the day after
asking for it: *"i fucked up the gig bubble colors earlier. Now I know why
we had Blue as this artist's booked gigs, so they stand out from Red that
show booked gigs with OTHER artists booked. So, let's change this back on
artist page. when they have an offer out to them, blinking blue, when they
book it, solid blue like before."*

The colour tests below now pin the REVERT, and the reason for it rather
than the numbers alone: on the venue calendar every booked night is the
venue's own, so one red means "filled"; on the artist calendar red versus
blue is the entire distinction between a night somebody else is playing
and a night THIS act is playing, and the bubble's text is an icon, a time
and a venue name. Syncing the two made an artist's own gigs
indistinguishable from everybody else's.

The `list_public_gigs` half of this file is untouched -- that was the
other, unrelated fault in the same message, and it is still correct.

Original header:

Booked is red on the artist calendar too, and a booked night is public.

2026-12-01, the owner, in one message: *"on venue public calendar, the gig
for tonight that is now booked, is not showing on the public calendar as a
red gig bubble. it isn't showing up at all! also thinking on the artist
calendar pages, we should also show booked gigs as Red gig bubbles instead
of blue currently. this keeps artist and venue colors in sync."*

Two separate faults in one sentence.

THE GIG WAS GONE, not merely the wrong colour. `list_public_gigs` carried
`AND (g.hold_status IS NULL OR g.hold_status NOT IN ('active','exhausted'))`.
That predicate is about BOOKABILITY -- a night offered privately to a hold
list must not read as open to all -- but `hold_status` is never cleared
when somebody accepts: `exhausted` means the rotation ended and it stays
on the row. So a gig booked THROUGH a hold was dropped from a page whose
own docstring says it returns gigs "open and booked", and the venue could
not see its own booked night.

THE COLOUR was the artist calendar's `booked-mine`, an electric cyan,
beside the venue's red `booked`. The numbers are now COPIED from the venue
page rather than chosen again.
"""
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
ARTIST_HTML = (ROOT / "app/artist-book-gigs.html").read_text()
VENUE_HTML = (ROOT / "app/venue-create-gigs.html").read_text()
ARTIST_JS = (ROOT / "app/static/js/artist.book-gigs.js").read_text()
GIGS_PY = (ROOT / "backend/routes/gigs.py").read_text()


def _rule(css, selector):
    i = css.index(selector)
    return css[i:css.index("}", i)]


def _decls(css):
    """`css` with every /* ... */ comment blanked, newlines kept.

    Every rule in these files explains itself in prose directly above
    itself, and several of those explanations quote OTHER rules' selectors
    and colours by name. A plain `in` against the raw file therefore finds
    the sentence and reads it as the code."""
    return re.sub(r"/\*[\s\S]*?\*/",
                  lambda m: re.sub(r"[^\n]", " ", m.group(0)), css)


# ── the night is public once somebody is on it ──────────────────────────

def test_a_booked_night_survives_the_hold_filter():
    i = GIGS_PY.index("def list_public_gigs")
    fn = GIGS_PY[i:i + 14000]
    j = fn.index("g.hold_status IS NULL")
    pred = fn[j:j + 700]
    assert "gs3.status IN" in pred or "artist_id IS NOT NULL" in pred, (
        "the hold filter drops a gig again without asking whether anybody "
        "is booked on it")
    assert "g.artist_id IS NOT NULL" in pred, "the single-slot shape is not covered"
    assert "gig_slots gs3" in pred, "the per-slot shape is not covered"


def test_the_filter_still_hides_an_unbooked_held_night():
    """The case it exists for. A night being offered privately to a list
    must not read as open to all."""
    i = GIGS_PY.index("def list_public_gigs")
    fn = GIGS_PY[i:i + 14000]
    j = fn.index("g.hold_status IS NULL")
    pred = fn[j:j + 700]
    assert "NOT IN ('active','exhausted')" in pred, (
        "the hold states are no longer excluded at all, so a night under a "
        "live private offer shows as publicly open")


def test_the_sql_comments_carry_no_braces():
    """This query is built as an f-string, and a brace inside a SQL `--`
    comment has 500'd one twice in this repo -- the second time in the
    comment explaining the first."""
    i = GIGS_PY.index("def list_public_gigs")
    fn = GIGS_PY[i:i + 14000]
    for line in fn.splitlines():
        if line.strip().startswith("--"):
            assert "{" not in line and "}" not in line, line


# ── and it is red, the same red ─────────────────────────────────────────

def test_my_booked_night_is_blue_and_not_the_venues_red():
    """THE REVERT. The artist bubble must NOT be the venue's red, because
    red on this calendar is reserved for a night another act is playing --
    which is the distinction the sync destroyed."""
    mine = _rule(ARTIST_HTML, ".calendar .gig.booked-mine {")
    for col in ("#00d9ff", "#00a8cc"):
        assert col in mine, f"the artist bubble is missing {col}"
    assert "#ef4444" not in mine and "#b91c1c" not in mine, (
        "booked-mine is red again, so an act's own gigs are "
        "indistinguishable from everybody else's")


def test_somebody_elses_booked_night_is_still_red():
    """The other half of the pair, and the half that did not move. With
    only one of the two correct the distinction is still gone."""
    other = _rule(ARTIST_HTML, ".calendar .gig.booked-other {")
    booked = _rule(VENUE_HTML, ".calendar .gig.booked {")
    for col in ("#ef4444", "#b91c1c"):
        assert col in other, f"booked-other is missing {col}"
        assert col in booked, f"the venue bubble is missing {col}"


def test_the_glow_follows_its_own_fill():
    """A red glow under a cyan bubble is the leftover this revert is most
    likely to leave: the gradient and the box-shadow are separate
    declarations and only one of them names the hue obviously."""
    mine = _rule(ARTIST_HTML, ".calendar .gig.booked-mine {")
    m = re.search(r"box-shadow:\s*([^;!]+)", mine)
    assert m, mine
    assert "0, 217, 255" in m.group(1), m.group(1)
    other = _rule(ARTIST_HTML, ".calendar .gig.booked-other {")
    m2 = re.search(r"box-shadow:\s*([^;!]+)", other)
    assert "239, 68, 68" in m2.group(1), m2.group(1)


def test_the_black_text_came_back_with_the_cyan():
    """It is a LIGHT cyan: the default light text is unreadable on it.
    Black was dropped only because black on #b91c1c is unreadable, so it
    has to return with the fill or the bubble's own label disappears."""
    mine = _rule(ARTIST_HTML, ".calendar .gig.booked-mine {")
    assert "#000000" in mine, "light text on a light cyan bubble"
    other = _rule(ARTIST_HTML, ".calendar .gig.booked-other {")
    assert "#000000" not in other, "black text on a dark red bubble"


def test_the_edge_follows_the_fill_too():
    i = ARTIST_HTML.index(".calendar .gig.booked-mine           { --gig-edge")
    assert "#a5f3fc" in ARTIST_HTML[i:i + 80], ARTIST_HTML[i:i + 80]
    j = ARTIST_HTML.index(".calendar .gig.booked-other,")
    assert "#fca5a5" in ARTIST_HTML[j:j + 200], ARTIST_HTML[j:j + 200]


def test_pending_venue_approval_kept_its_edge():
    """It shares the cyan edge with `booked-mine` again, which is where it
    started -- its bubble is cyan too. Pinned so a later pass does not
    "fix" an edge that matches on purpose."""
    i = ARTIST_HTML.index(".calendar .gig.pending-venue-approval{ --gig-edge")
    assert "#a5f3fc" in ARTIST_HTML[i:i + 80]


def _accent_for(cls):
    """The colour the ACCENT MAP gives a class.

    Anchored on the map's own line shape, not on the first mention of the
    class: `booked-mine` appears five times in this file -- for the bubble
    label, the time, the pay cell -- and `index()` finds the earliest,
    which is 200 lines above the map and carries no colour. The first
    draft of this test did exactly that and failed on correct code.
    """
    m = re.search(r"gigClass === '" + re.escape(cls) + r"'\s*\?\s*'(#[0-9a-fA-F]{3,8})'",
                  ARTIST_JS)
    assert m, f"no accent-map entry for {cls}"
    return m.group(1).lower()


def test_the_js_accent_agrees_with_the_css():
    """The bubble is painted by CSS and the list row by this map, so the
    two disagreeing means the calendar is blue and the day list is red.
    This is the half a colour revert forgets, because the map is 1000
    lines away from the stylesheet and in another file."""
    assert _accent_for("booked-mine") == "#00d9ff"


def test_the_two_booked_states_are_two_colours():
    """The judgment the revert restored: mine and somebody else's are the
    one distinction this calendar cannot afford to lose, because the
    bubble text is an icon, a time and a venue name -- it never says who
    is playing."""
    assert _accent_for("booked-mine") != _accent_for("booked-other")
    assert _accent_for("booked-other") == "#ef4444"


def test_the_other_booked_mine_sites_carry_no_colour():
    """Four of the five mentions are about the TIME and the PAY shown on
    the bubble, not its paint. If one ever grows a colour, this map stops
    being the single answer and the two views can drift again."""
    hits = [m.start() for m in re.finditer(r"gigClass === 'booked-mine'", ARTIST_JS)]
    assert len(hits) >= 2, hits
    coloured = [h for h in hits
                if re.search(r"#[0-9a-fA-F]{6}", ARTIST_JS[h:h + 80])]
    assert len(coloured) == 1, (
        f"{len(coloured)} of the booked-mine sites name a colour; the "
        f"accent map should be the only one")


# ── a partially booked night is red, and says a slot is open ────────────
#
# 2026-12-01, the owner: *"yes partially booked red too"*.
#
# It was AMBER for a documented reason. The May 2026 audit (part 9) found
# a half-booked night painted red *"making it look fully sold to artists
# who could still book the open slots"*, and this bubble's text is only an
# icon, a time and the venue name -- so the COLOUR was its entire
# availability signal. Red on its own reproduces that bug exactly.
#
# So: red as asked, with the open slot said out loud on the bubble and in
# its title, and the amber EDGE kept so a partial night is still tellable
# from a full one at a glance.

PUBLIC_HTML = (ROOT / "app/public-gigs.html").read_text()
PUBLIC_JS = (ROOT / "app/static/js/public-gigs.js").read_text()


def test_the_three_states_are_three_colours():
    """GREEN nobody booked, BLUE somebody booked and a slot still free,
    RED the night is full (2026-12-01: *"half booked gig, make blue now?
    we just flipped the colors"*). The point is that no two of them share
    a fill -- a half-booked night reading as either extreme is the bug."""
    partial = _rule(PUBLIC_HTML, ".calendar .gig.partial {")
    booked = _rule(PUBLIC_HTML, ".calendar .gig.booked {")
    assert "#00d9ff" in partial and "#00a8cc" in partial, partial
    assert "#ef4444" not in partial, "half booked reads as full again"
    assert "#f59e0b" not in partial, "amber is back"
    assert "#ef4444" in booked or "#dc3545" in booked, (
        "a FULL night is no longer red, so the pair no longer contrasts")


def test_the_public_partial_keeps_the_cyan_it_was_given():
    """It was handed this gradient on 2026-12-01 as the one `booked-mine`
    had vacated, and `booked-mine` took it back on 2026-12-02 -- so the
    pair is now shared ACROSS the two pages, deliberately.

    Not a clash: `partial` does not exist on the artist calendar (a
    half-booked night resolves to `open` there) and `booked-mine` does not
    exist on the public one, so no bubble ever carries both meanings and
    no single screen shows the hue twice. Pinned with the reason, because
    the obvious "fix" is to move one of them and neither page wants it
    moved."""
    partial = _rule(PUBLIC_HTML, ".calendar .gig.partial {")
    assert "#00d9ff" in partial and "#00a8cc" in partial, partial
    # COMMENTS STRIPPED FIRST. The `booked-mine` rule's own prose names
    # `.calendar .gig.partial` to explain why the two pages share the
    # gradient, so an unstripped search finds the explanation and calls it
    # a declaration -- the tenth time a check in this repo has read its
    # own comment (CLAUDE.md).
    assert ".gig.partial" not in _decls(ARTIST_HTML), (
        "the artist calendar grew a `partial` state, so the two pages now "
        "DO show this gradient side by side -- pick a new hue for one")
    assert ".gig.booked-mine" not in _decls(PUBLIC_HTML), (
        "the public calendar grew `booked-mine`, same problem")


def test_the_light_fill_keeps_its_black_text():
    """It is a light cyan, as it was on the artist calendar. Light text on
    it is what the red rule needed, not this one."""
    rule = _rule(PUBLIC_HTML, ".calendar .gig.partial {")
    assert "#000000" in rule, "light-on-light text"


def test_the_open_slot_is_named_on_the_bubble():
    """It was what made RED safe; with blue it is no longer load-bearing
    and is kept because "· 1 open" is useful to somebody scanning for
    work. The May 2026 audit is the reason to keep caring: colour plus
    this count are the only availability signals this bubble has."""
    assert "' open'" in PUBLIC_JS or "` open`" in PUBLIC_JS or "open`" in PUBLIC_JS, (
        "the partial bubble no longer says how many slots are open")
    i = PUBLIC_JS.index("_cls === 'partial'")
    block = PUBLIC_JS[i:i + 700]
    assert "total_slots_count" in block and "booked_slots_count" in block, (
        "the count is not derived from the slot counts")
    assert "div.title" in block, (
        "no tooltip -- a bare count could read as '1 booked'")
    assert "can book one" in block, (
        "the tooltip does not say the slot is bookable")


def test_only_a_partial_night_gets_that_label():
    """A fully booked night must not advertise an open slot, and an open
    night does not need telling."""
    i = PUBLIC_JS.index("_cls === 'partial'")
    block = PUBLIC_JS[i:i + 700]
    assert "_open > 0" in block, (
        "a zero count would print ' · 0 open' on a full night")


def test_every_edge_on_the_page_is_its_own():
    """The edge paired with the amber fill and would clash with cyan, so
    it moved too. Asserted as a SET so no two states share one -- the
    edge is the fallback signal when two fills are close."""
    edges = dict(re.findall(
        r"\.calendar \.gig\.(\w+)\s*\{ --gig-edge:(#[0-9a-fA-F]{3,8})",
        PUBLIC_HTML))
    assert edges.get("partial") == "#a5f3fc", edges
    assert len(set(edges.values())) == len(edges), (
        f"two states share an edge colour: {edges}")


def test_the_class_is_computed_once():
    """`getGigClass` was called for the class and would have been called
    again for the label. One call, one answer -- the two cannot disagree
    about whether this night is partial."""
    i = PUBLIC_JS.index("const _cls = getGigClass(g);")
    block = PUBLIC_JS[i:i + 900]
    assert block.count("getGigClass(g)") == 1, (
        "getGigClass is called more than once per bubble")
    assert "div.className = `gig ${_cls}`" in block
