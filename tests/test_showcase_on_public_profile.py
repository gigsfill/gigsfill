"""A showcase on the artist's public page, and the way out of a day.

2026-11-11, the owner: "artist public profile page, the calendar should
show the showcase gigs also", and "clicking on a gig, shows the gig but
the header should be left justified".

The dates were already there -- the public external-gigs feed returns
every row the artist logged -- but a showcase came through as an
ordinary booking at a venue called "TBD", which tells a visitor nothing
and tells them it wrongly.

What this does NOT do, deliberately: publish the share slug or the
headcount. The slug is the artist's to hand out, and the public RSVP
page itself shows no counts for the same reason -- who has replied is
the band's business.
"""
import importlib
import os
import re
import tempfile
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "app/static/js/artist-profile-v2.js"
ARTIST_PAGE = ROOT / "app/artist-profile.html"
VENUE_PAGE = ROOT / "app/venue-profile.html"
PUBLIC = ROOT / "app/showcase.html"


# ── the feed ──────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def Session():
    import backend.db as bdb

    path = Path(tempfile.gettempdir()) / f"gigsfill-prof-{uuid.uuid4().hex[:8]}.db"
    previous = os.environ.get("GIGSFILL_DB_PATH")
    try:
        os.environ["GIGSFILL_DB_PATH"] = str(path)
        importlib.reload(bdb)
        bdb.setup_database()
    finally:
        if previous is None:
            os.environ.pop("GIGSFILL_DB_PATH", None)
        else:
            os.environ["GIGSFILL_DB_PATH"] = previous
        importlib.reload(bdb)

    yield sessionmaker(bind=create_engine(f"sqlite:///{path}"))
    try:
        path.unlink()
    except OSError:
        pass


@pytest.fixture
def db(Session):
    s = Session()
    yield s
    s.close()


def mk_artist(db, name="Fridays Past"):
    db.execute(text("INSERT INTO users (first_name, email, password) "
                    "VALUES (:n, :e, 'x')"),
               {"n": name, "e": f"{uuid.uuid4().hex[:8]}@example.com"})
    uid = db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(text("INSERT INTO artists (user_id, name, city, state) "
                    "VALUES (:u, :n, 'Thousand Oaks', 'CA')"), {"u": uid, "n": name})
    db.commit()
    return db.execute(text("SELECT id FROM artists ORDER BY id DESC LIMIT 1")).scalar()


def mk_external(db, artist_id, venue="TBD", date="2026-12-02"):
    db.execute(text(
        "INSERT INTO artist_external_gigs (artist_id, venue_name, venue_city, "
        "venue_state, venue_address, date, start_time, end_time) "
        "VALUES (:a, :v, 'Thousand Oaks', 'CA', '', :d, '19:00', '22:00')"),
        {"a": artist_id, "v": venue, "d": date})
    db.commit()
    return db.execute(text("SELECT id FROM artist_external_gigs "
                           "ORDER BY id DESC LIMIT 1")).scalar()


def mk_showcase(db, artist_id, ext_id, status="gathering"):
    db.execute(text(
        "INSERT INTO artist_showcases (artist_id, slug, title, city, state, "
        "external_gig_id, status) VALUES (:a, :s, 'Showcase', 'Thousand Oaks', "
        "'CA', :e, :st)"),
        {"a": artist_id, "s": uuid.uuid4().hex[:10], "e": ext_id, "st": status})
    db.commit()


def feed(db, artist_id):
    from backend.routes import artist_external_gigs as x
    return x.public_list_external_gigs(artist_id=artist_id, db=db)


def test_a_showcase_is_marked_in_the_public_feed(db):
    a = mk_artist(db)
    mk_showcase(db, a, mk_external(db, a))
    row = feed(db, a)[0]
    assert row["showcase_status"] == "gathering"


def test_an_ordinary_date_is_not(db):
    a = mk_artist(db)
    mk_external(db, a, venue="The Deck")
    assert feed(db, a)[0]["showcase_status"] is None


def test_a_confirmed_showcase_reports_that(db):
    a = mk_artist(db)
    mk_showcase(db, a, mk_external(db, a), status="confirmed")
    assert feed(db, a)[0]["showcase_status"] == "confirmed"


def test_a_cancelled_showcase_leaves_the_date_alone(db):
    a = mk_artist(db)
    mk_showcase(db, a, mk_external(db, a), status="cancelled")
    assert feed(db, a)[0]["showcase_status"] is None


def test_another_artists_showcase_does_not_mark_this_date(db):
    a = mk_artist(db)
    b = mk_artist(db, "Fifty Proof")
    mk_showcase(db, b, mk_external(db, a))
    assert feed(db, a)[0]["showcase_status"] is None


def test_the_feed_still_filters_by_date(db):
    """The where-clause had to be rewritten for the alias. An unaliased
    column would raise, but a clause silently dropped would not."""
    a = mk_artist(db)
    mk_external(db, a, date="2026-12-02")
    mk_external(db, a, date="2027-03-09")
    from backend.routes import artist_external_gigs as x
    got = x.public_list_external_gigs(artist_id=a, from_date="2027-01-01", db=db)
    assert [r["date"] for r in got] == ["2027-03-09"]
    got = x.public_list_external_gigs(artist_id=a, to_date="2026-12-31", db=db)
    assert [r["date"] for r in got] == ["2026-12-02"]


def test_the_feed_publishes_neither_the_slug_nor_the_headcount(db):
    a = mk_artist(db)
    mk_showcase(db, a, mk_external(db, a))
    row = feed(db, a)[0]
    for leak in ("slug", "share_url", "tally", "yes", "rsvp"):
        assert not any(leak in k for k in row), (leak, sorted(row))


# ── the page ──────────────────────────────────────────────────────────────

def test_the_cell_says_showcase(db):
    src = JS.read_text()
    fn = src[src.index("function calLabelExt("):src.index("// The public feed needs")]
    assert "SHOWCASE" in fn
    assert "venue_city" in fn


def test_only_a_gathering_showcase_gets_the_treatment(db):
    """Once a room is locked in it is a gig like any other -- which is
    exactly what the artist's own calendar does with it."""
    src = JS.read_text()
    fn = src[src.index("function isGathering("):src.index("function calLabelExt(")]
    assert '!== "confirmed"' in fn


def test_the_day_view_does_not_name_a_venue_that_does_not_exist(db):
    """It read "TBD" as if that were a room."""
    src = JS.read_text()
    assert "Venue to be confirmed" in src
    assert "v2-day-sc" in src


def test_the_cell_is_styled_but_not_resized(db):
    """Same border width and padding as its neighbours; only the colour
    and the dash change."""
    css = ARTIST_PAGE.read_text()
    block = css[css.index(".v2-cal-gig.showcase {"):]
    block = block[:block.index("}")]
    assert "dashed" in block
    assert "padding" not in block, block
    width = re.search(r"border:\s*(\d+)px", block)
    assert width and width.group(1) == "1", block


@pytest.mark.parametrize("page", [ARTIST_PAGE, VENUE_PAGE])
def test_the_day_header_is_left_justified(page):
    """`.v2-allbtn { margin-left: auto }` is written for the grid, where
    it pushes the controls right of the CALENDAR heading. In day view
    that heading is hidden, so the auto margin landed on the Back button
    and shoved it -- and the date after it -- to the right."""
    css = page.read_text()
    block = css[css.index(".v2-cal-head.day .v2-allbtn {"):]
    block = block[:block.index("}")]
    assert "margin-left: 0" in block
    assert ".v2-cal-head.day #v2ModalTitle { margin-right: auto; }" in css


def test_the_calendar_opens_on_the_current_month():
    """2026-11-11: an earlier pass opened it on the month of the next
    date, which the owner turned down -- "no, don't open it on next
    dates. show current date/month". The grid spills into the next month
    anyway, and that is where those dates show."""
    src = JS.read_text()
    assert "calCursor = new Date();" in src
    assert "firstBusyMonth" not in src


def test_the_spill_over_days_carry_their_gigs():
    """"November shows Dec 1-5 blackened out, like it should. show the
    bubbles in these blackened dates." They were a number and nothing
    else, so two December showcases were invisible in the November grid
    with the cells for them sitting right there."""
    src = JS.read_text()
    fn = src[src.index("function renderCal()"):src.index("function extAsGig(")]
    # One builder, used by all three loops -- leading, this month, trailing.
    assert fn.count("html += cell(") == 3
    assert "function cell(ds, num, other)" in fn
    # The neighbouring days get REAL dates, or they would look up gigs for
    # the wrong day: `new Date(y, m, -i)` is last month counting back,
    # `new Date(y, m + 1, k)` is next month counting on.
    assert "new Date(y, m, -i)" in fn
    assert "new Date(y, m + 1, k)" in fn


@pytest.mark.parametrize("js", ["app/static/js/artist-profile-v2.js",
                                "app/static/js/venue-profile-v2.js"])
def test_both_profile_grids_build_every_cell_the_same_way(js):
    """The artist and venue grids are near-copies, and a fix applied to
    one of them is exactly the kind of thing that drifts. Both draw the
    neighbouring months' days through the same builder as their own."""
    src = (ROOT / js).read_text()
    fn = src[src.index("function renderCal()"):]
    fn = fn[:fn.index("$(\"v2CalGrid\").innerHTML = html;")]
    assert "function cell(ds, num, other)" in fn, js
    assert fn.count("html += cell(") == 3, js
    assert '<div class="v2-cal-cell other"><div class="v2-cal-num">' not in fn, js


def test_a_spill_over_day_with_a_gig_opens_like_any_other():
    """A bubble you can see and cannot click is worse than no bubble."""
    src = JS.read_text()
    fn = src[src.index("function cell(ds, num, other)"):src.index("// Leading days carry")]
    assert "v2OpenDay(" in fn
    assert "busy ?" in fn


@pytest.mark.parametrize("page", [ARTIST_PAGE, VENUE_PAGE])
def test_the_blackened_days_stay_blackened(page):
    """"keep the days blackened". The dimming had to move from `opacity`
    to the colours: an opacity on the cell takes the bubble down with it
    and nothing can lift a child back out of it. The numbers below are
    what the dimmed cell composites to, so a cell with a gig is
    pixel-identical to the empty ones beside it -- confirmed by sampling
    both in Chromium: rgb(12, 17, 27) each."""
    css = page.read_text()
    block = css[css.index(".v2-cal-cell.other.booked {"):]
    block = block[:block.index("}")]
    assert "opacity: 1" in block
    assert "rgb(12, 17, 27)" in block         # the blackened background
    assert "rgb(16, 20, 31)" in block         # ...and its border
    # The date keeps the faded look the whole cell used to have.
    assert ".v2-cal-cell.other.booked .v2-cal-num { opacity: 0.32; }" in css


@pytest.mark.parametrize("page", [ARTIST_PAGE, VENUE_PAGE])
def test_those_colours_still_match_the_tokens_they_came_from(page):
    """They are a composite of three values on this page. If any of them
    changes, these two are wrong and nothing else would say so."""
    css = page.read_text()
    ground = re.search(r"--v2-ground:\s*#([0-9a-fA-F]{6})", css).group(1)
    raise2 = re.search(r"--v2-raise-2:\s*#([0-9a-fA-F]{6})", css).group(1)
    line = re.search(r"--v2-line-soft:\s*rgba\(([\d\s,]+),\s*([\d.]+)\)", css)
    rgb = lambda h: tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    g, c = rgb(ground), rgb(raise2)
    a = 0.32                                   # .v2-cal-cell.other
    bg = tuple(round(g[i] * (1 - a) + c[i] * a) for i in range(3))
    bc_rgb = tuple(int(x) for x in line.group(1).split(","))
    ba = float(line.group(2))
    over = tuple(c[i] * (1 - ba) + bc_rgb[i] * ba for i in range(3))
    bc = tuple(round(g[i] * (1 - a) + over[i] * a) for i in range(3))
    block = css[css.index(".v2-cal-cell.other.booked {"):]
    block = block[:block.index("}")]
    assert f"rgb({bg[0]}, {bg[1]}, {bg[2]})" in block, (
        f"the blackened background should composite to {bg}")
    assert f"rgb({bc[0]}, {bc[1]}, {bc[2]})" in block, (
        f"its border should composite to {bc}")


# ── the city calendar ─────────────────────────────────────────────────────

CITY_JS = ROOT / "app/static/js/public-gigs.js"
CITY_PAGE = ROOT / "app/public-gigs.html"


def test_the_city_feed_marks_showcases(db):
    """The city-wide listing is a second query in the same file as the
    per-artist one, and only the per-artist one had been taught about
    showcases -- so the same gig read SHOWCASE on the band's own page
    and "7:00 PM · TBD" on the city calendar."""
    a = mk_artist(db)
    mk_showcase(db, a, mk_external(db, a, date="2026-12-02"))
    mk_external(db, a, venue="The Deck", date="2026-12-03")
    from backend.routes import artist_external_gigs as x
    rows = {r["date"]: r for r in x.public_list_all_external_gigs(
        from_date="2026-12-01", to_date="2026-12-31", db=db)}
    assert rows["2026-12-02"]["showcase_status"] == "gathering"
    assert rows["2026-12-03"]["showcase_status"] is None


def test_the_merged_row_carries_the_flag():
    """The city page reshapes every external gig into its own gig shape
    before anything renders. A field left out there is a field the grid
    can never see."""
    src = CITY_JS.read_text()
    merge = src[src.index("const extResp = await fetch('/api/public/external-gigs')"):]
    merge = merge[:merge.index("gigs = [...allGigs];")]
    assert "showcase_status: e.showcase_status" in merge


def test_the_bubble_branches_on_it():
    src = CITY_JS.read_text()
    fn = src[src.index("dayGigs.forEach(g => {"):]
    fn = fn[:fn.index("gigsContainer.appendChild(div);")]
    assert "if (isGatheringShowcase(g)) {" in fn
    assert "div.className = 'gig showcase';" in fn


def test_the_city_calendar_says_the_word():
    src = CITY_JS.read_text()
    assert "SHOWCASE" in src
    assert "isGatheringShowcase" in src
    # The town stands in for the venue, which does not exist yet.
    assert "g.city || 'TBD'" in src


def test_the_city_calendar_does_not_name_a_venue_that_does_not_exist():
    """It was drawing a booked gig at a venue called "TBD" -- in the
    bubble and again in the modal behind it."""
    src = CITY_JS.read_text()
    assert "venue to be confirmed" in src


def test_only_a_gathering_showcase_gets_the_treatment_on_the_city_grid():
    src = CITY_JS.read_text()
    fn = src[src.index("function isGatheringShowcase("):src.index("function getGigClass(")]
    assert "!== 'confirmed'" in fn


def test_the_city_bubble_is_the_size_of_its_neighbours():
    """This page carries its own `.calendar .gig { padding ... !important }`
    and `border: 1px !important`, which beat a plain `.gig.showcase` rule
    outright -- the first attempt here silently did nothing. Scoped and
    !important to match, with the padding giving back the pixel the 2px
    border takes. Measured in Chromium: 21.61px either way."""
    css = CITY_PAGE.read_text()
    block = css[css.index(".calendar .gig.showcase {"):]
    block = block[:block.index("}")]
    assert "dashed" in block
    sc_pad = re.search(r"padding:\s*(\d+)px (\d+)px !important", block)
    sc_bw = re.search(r"border-width:\s*(\d+)px !important", block)
    assert sc_pad and sc_bw, block
    # The rule it is competing with, further down the same file.
    base = re.search(r"\.calendar \.gig \{(?:(?!\}).)*?padding:\s*(\d+)px (\d+)px"
                     r"\s*!important", css, re.S)
    assert base, "the page's own .calendar .gig padding rule has moved"
    for axis in (1, 2):
        assert (int(base.group(axis)) + 1
                == int(sc_pad.group(axis)) + int(sc_bw.group(1))), (
            f"axis {axis}: the showcase bubble is a different size")


def test_the_city_bubble_does_not_blink():
    """On the artist's own calendar the pulse earns its place among five
    other colours. On a public city grid it would be the one thing on the
    page demanding attention."""
    css = CITY_PAGE.read_text()
    block = css[css.index(".calendar .gig.showcase {"):]
    block = block[:block.index("}")]
    assert "animation" not in block


# ── the public RSVP page ──────────────────────────────────────────────────

def test_the_answer_buttons_are_title_case():
    """Every other button on the site capitalises each word."""
    src = PUBLIC.read_text()
    assert "I’m In" in src and "Can’t Go" in src
    assert "I’m in" not in src and "Can’t go" not in src


def test_the_change_your_mind_buttons_say_the_same_words():
    """Two lists of the same three answers, one for the form and one for
    the already-answered screen. They drifted once already."""
    src = PUBLIC.read_text()
    opts = src[src.index("var opts = ["):]
    opts = opts[:opts.index("]];") + 3]
    for word in ("I’m In", "Maybe", "Can’t Go"):
        assert word in opts, word
