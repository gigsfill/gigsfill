"""Booked is red on the artist calendar too, and a booked night is public.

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

def test_the_artist_booked_bubble_uses_the_venues_gradient():
    mine = _rule(ARTIST_HTML, ".calendar .gig.booked-mine {")
    booked = _rule(VENUE_HTML, ".calendar .gig.booked {")
    for col in ("#ef4444", "#b91c1c"):
        assert col in mine, f"the artist bubble is missing {col}"
        assert col in booked, f"the venue bubble is missing {col} -- resync"
    assert "#00d9ff" not in mine and "#00a8cc" not in mine, (
        "the cyan gradient is back")


def test_the_two_shadows_match():
    mine = _rule(ARTIST_HTML, ".calendar .gig.booked-mine {")
    booked = _rule(VENUE_HTML, ".calendar .gig.booked {")
    pat = r"box-shadow:\s*([^;!]+)"
    assert re.search(pat, mine).group(1).strip() == \
        re.search(pat, booked).group(1).strip(), (
        "the glow no longer matches the venue's")


def test_the_black_text_went_with_the_cyan():
    """Black on #b91c1c is unreadable, and the venue's own rule sets no
    text colour at all -- it leaves the light default."""
    mine = _rule(ARTIST_HTML, ".calendar .gig.booked-mine {")
    assert "#000000" not in mine, "black text on a dark red bubble"
    booked = _rule(VENUE_HTML, ".calendar .gig.booked {")
    assert "color:" not in booked.replace("background:", ""), (
        "the venue rule now sets a text colour, so the artist one should "
        "copy it rather than omit one")
    assert ".gig-row.booked-mine {" not in ARTIST_HTML, (
        "the list row still forces black text")


def test_the_edge_matches_the_venues():
    i = ARTIST_HTML.index(".calendar .gig.booked-mine           { --gig-edge")
    assert "#fca5a5" in ARTIST_HTML[i:i + 80], ARTIST_HTML[i:i + 80]
    j = VENUE_HTML.index(".calendar .gig.booked,")
    assert "#fca5a5" in VENUE_HTML[j:j + 200], "the venue edge moved -- resync"


def test_a_different_state_kept_its_own_edge():
    """`pending-venue-approval` shared the cyan edge and is NOT booked --
    its bubble is still cyan, so moving it would have left an edge that
    matches nothing."""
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
    two disagreeing means one view is red and the other is not."""
    assert _accent_for("booked-mine") == "#ef4444"


def test_booked_by_anybody_is_now_one_colour():
    """The judgment this encodes: on the venue calendar booked is booked,
    so syncing means `booked-mine` and `booked-other` share a colour. The
    act's own name on the bubble is what distinguishes them now."""
    assert _accent_for("booked-mine") == _accent_for("booked-other") == "#ef4444"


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


def test_blue_is_the_shade_booked_mine_vacated():
    """Nothing new was invented and nothing is used twice: the artist
    calendar's booked-mine gave up this exact gradient when booked went
    red."""
    partial = _rule(PUBLIC_HTML, ".calendar .gig.partial {")
    mine = _rule(ARTIST_HTML, ".calendar .gig.booked-mine {")
    assert "#00d9ff" in partial and "#00d9ff" not in mine, (
        "both surfaces claim the cyan, or neither does")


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
