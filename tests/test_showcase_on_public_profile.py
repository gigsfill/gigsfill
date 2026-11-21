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
    # The id, so a test can hang replies off it (2026-11-21). It returned
    # nothing before, which no caller noticed because none needed it.
    return db.execute(text("SELECT id FROM artist_showcases "
                           "ORDER BY id DESC LIMIT 1")).scalar()


def feed(db, artist_id):
    from backend.routes import artist_external_gigs as x
    return x.public_list_external_gigs(artist_id=artist_id, db=db)


def city(db, from_date="2026-12-01", to_date="2026-12-31"):
    """The city-wide feed, keyed by external-gig id.

    By id and not by date: the module's database is shared, every test
    here puts a row in Thousand Oaks, and this feed is every artist's,
    so two tests' rows land on one day and a date key hides one of them.
    """
    from backend.routes import artist_external_gigs as x
    return {r["id"]: r for r in x.public_list_all_external_gigs(
        from_date=from_date, to_date=to_date, db=db)}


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


def test_the_feed_still_publishes_no_slug(db):
    """The share link is the artist's to hand out.

    Half of what this test used to assert. The other half -- no headcount --
    was reversed on purpose on 2026-11-21: the owner asked for the tally on
    hover and a reply form in the day view, so the counts now ride along
    (see `test_the_feed_publishes_counts_but_never_people`). The slug does
    not, and nothing needs it to: the public reply door is gig-scoped, at
    `/api/public/artists/<id>/gigs/<gid>/rsvp`.
    """
    a = mk_artist(db)
    mk_showcase(db, a, mk_external(db, a))
    row = feed(db, a)[0]
    for leak in ("slug", "share_url"):
        assert not any(leak in k for k in row), (leak, sorted(row))


def test_the_feed_publishes_counts_but_never_people(db):
    """2026-11-21, the owner: *"when hovered or clicked on, show whocount
    tally"*. The counts are on the feed so a hover answers instantly --
    fetching per bubble would show an empty tooltip for as long as the
    round trip takes, which on the one surface whose job is a NUMBER reads
    as "nobody".

    The half of the 2026-11-11 rule that does NOT bend: the people on an
    artist's list are not public. A feed that carried an email or a name
    would be a mailing list anyone could scrape, so this asserts the
    counts are there AND that nothing identifying came with them.
    """
    import json as _json
    a = mk_artist(db)
    sc = mk_showcase(db, a, mk_external(db, a))
    from backend.routes import showcases as scm
    db.execute(text("""INSERT INTO showcase_rsvps
                         (showcase_id, name, email, answer, party_size)
                       VALUES (:s, 'Jo Public', 'jo@example.com', 'yes', 3)"""),
               {"s": sc})
    # TWO maybes against ONE yes, so every figure is a different number:
    # with 1 and 1, a maybe count that secretly answered 'yes' was
    # indistinguishable from the right one.
    db.execute(text("""INSERT INTO showcase_rsvps
                         (showcase_id, email, answer)
                       VALUES (:s, 'mb@example.com', 'maybe'),
                              (:s, 'mb2@example.com', 'maybe')"""),
               {"s": sc})
    db.execute(text("""INSERT INTO showcase_rsvps
                         (showcase_id, email, answer)
                       VALUES (:s, 'no@example.com', 'no')"""),
               {"s": sc})
    db.commit()

    row = feed(db, a)[0]
    assert row["showcase_yes_replies"] == 1, row
    assert row["showcase_yes_heads"] == 3, row
    assert row["showcase_maybe_replies"] == 2, row
    # Everyone who answered, a `no` included: the artist needs to know the
    # difference between silence and a decline.
    assert row["showcase_total_replies"] == 4, row

    blob = _json.dumps(row, default=str)
    assert "jo@example.com" not in blob, blob
    assert "Jo Public" not in blob, blob


def test_a_cancelled_showcases_replies_are_not_counted_on_the_date(db):
    """The status filter has to apply to the COUNTS too, not only to
    `showcase_status`. A cancelled showcase leaves the date alone, so a
    date still reporting its old headcount would be advertising demand for
    a night nobody is working on."""
    a = mk_artist(db)
    gid = mk_external(db, a)
    sc = mk_showcase(db, a, gid, status="cancelled")
    db.execute(text("""INSERT INTO showcase_rsvps
                         (showcase_id, email, answer, party_size)
                       VALUES (:s, 'x@example.com', 'yes', 4)"""),
               {"s": sc})
    db.commit()
    row = feed(db, a)[0]
    assert row["showcase_status"] is None, row
    assert row["showcase_yes_replies"] == 0, row
    assert row["showcase_yes_heads"] == 0, row


def test_another_artists_replies_never_land_on_this_date(db):
    """The counts are scoped by the same gig/artist agreement
    `showcase_status` is. Without it, a showcase whose artist disagrees
    with its calendar row -- the production bug fixed this same day --
    would publish its headcount onto the wrong artist's date."""
    a = mk_artist(db)
    b = mk_artist(db, "Fifty Proof")
    gid = mk_external(db, a)
    sc = mk_showcase(db, b, gid)
    db.execute(text("""INSERT INTO showcase_rsvps
                         (showcase_id, email, answer, party_size)
                       VALUES (:s, 'y@example.com', 'yes', 9)"""),
               {"s": sc})
    db.commit()
    row = feed(db, a)[0]
    assert row["showcase_status"] is None, row
    assert row["showcase_yes_heads"] == 0, row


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
    """Same border width and padding as its neighbours; only the color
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
    to the colors: an opacity on the cell takes the bubble down with it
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
def test_those_colors_still_match_the_tokens_they_came_from(page):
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


def test_the_city_feed_leaves_out_a_showcase_with_no_room(db):
    """2026-11-11, the owner, after seeing them drawn here: "random people
    clicking Yes, could mislead an artist and conflate their attendance
    when they contact venues, so i'm leaning towards not having them on
    the city public calendar. only on artist calendar."

    The objection is not how it looked -- it was violet, dashed and marked
    SHOWCASE -- but who is looking: strangers browsing a town. Either they
    can RSVP, and the headcount the artist carries to a venue is padded
    with people who have never heard of the band, or they cannot, and the
    entry advertises a gig that may never happen. The count is the whole
    product, and it is only worth anything while it comes from the
    artist's own list."""
    a = mk_artist(db)
    hidden = mk_external(db, a, date="2026-12-02")
    mk_showcase(db, a, hidden)
    shown = mk_external(db, a, venue="The Deck", date="2026-12-03")
    rows = city(db)
    assert hidden not in rows
    assert rows[shown]["showcase_status"] is None


def test_a_confirmed_showcase_is_an_ordinary_gig_again(db):
    """`announce_venue` writes the room and the street onto this very row,
    so there is nothing provisional left to hide -- and hiding it would
    lose the artist a real gig off the city calendar."""
    a = mk_artist(db)
    ext = mk_external(db, a, venue="The Mint", date="2026-12-04")
    mk_showcase(db, a, ext, status="confirmed")
    assert city(db)[ext]["venue_name"] == "The Mint"


def test_a_cancelled_showcase_does_not_hide_the_date(db):
    """The gig row outlives the showcase; a date the artist keeps on their
    calendar after calling the showcase off is still their gig."""
    a = mk_artist(db)
    ext = mk_external(db, a, date="2026-12-05")
    mk_showcase(db, a, ext, status="cancelled")
    assert ext in city(db)


def test_another_artists_showcase_does_not_hide_this_gig(db):
    """The suppressing subquery is correlated on artist_id as well as the
    gig id; without that, one artist's showcase could take another
    artist's gig off the public calendar."""
    a, b = mk_artist(db), mk_artist(db)
    ext = mk_external(db, a, venue="The Deck", date="2026-12-06")
    mk_showcase(db, b, ext)
    assert ext in city(db)


def test_the_artists_own_public_page_still_shows_it(db):
    """Asked for in the same breath -- "only on artist calendar" -- and the
    audience is the difference: the band's own page is read by people who
    came looking for the band. It still publishes no slug and no tally,
    so nobody can RSVP from there either."""
    a = mk_artist(db)
    mk_showcase(db, a, mk_external(db, a, date="2026-12-07"))
    rows = feed(db, a)
    assert rows[0]["showcase_status"] == "gathering"
    assert "slug" not in rows[0] and "tally" not in rows[0]


def test_the_page_does_not_draw_showcases():
    """The bubble, the word, the violet CSS and the modal's "venue to be
    confirmed" all go. A page that still knows how to draw one is a page
    one relaxed WHERE clause away from drawing it."""
    src = CITY_JS.read_text()
    css = re.sub(r"/\*.*?\*/", "", CITY_PAGE.read_text(), flags=re.S)
    assert "SHOWCASE" not in src
    assert "gig showcase" not in src
    assert "venue to be confirmed" not in src
    assert ".gig.showcase" not in css


def test_the_page_refuses_one_that_reaches_it_anyway():
    """Two places enforce this: the endpoint drops the rows, and the merge
    skips any that arrive. The endpoint is the rule; this is the second
    line, so a change there cannot quietly put a fake booking back on a
    public grid."""
    src = CITY_JS.read_text()
    merge = src[src.index("const extResp = await fetch('/api/public/external-gigs')"):]
    merge = merge[:merge.index("gigs = [...allGigs];")]
    assert "if (isUnconfirmedShowcase(e)) return;" in merge
    fn = src[src.index("function isUnconfirmedShowcase("):]
    fn = fn[:fn.index("\n  }")]
    assert "!== 'confirmed'" in fn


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


def test_the_reply_form_under_node():
    """Drives tests/js/showcase_rsvp_on_the_public_profile.js, which slices
    the REAL `showcaseCount`, `calTitleExt`, `showcaseBlock` and
    `v2ShowcaseReply` out of artist-profile-v2.js and runs them in jsdom.

    2026-11-21, the owner: *"when hovered or clicked on, show whocount
    tally, on gig modal allow random people to enter name email and choose
    yes/maybe/no"*.

    Covers the half the Python tests cannot see: that the hover text names
    HEADS rather than replies, that all three answers are reachable, that
    the request goes to the gig-scoped public door (which is what files the
    reply as a walk-up rather than as somebody the artist asked), and that
    the tally repaints from the server's answer instead of a local guess.
    """
    import os
    import subprocess
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    res = subprocess.run(
        ["node", os.path.join("tests", "js",
                              "showcase_rsvp_on_the_public_profile.js")],
        cwd=root, capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout
