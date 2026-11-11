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


def test_the_calendar_opens_on_a_month_that_has_something_in_it():
    """2026-11-11: "artist public calendar is not showing the showcase gig
    bubble". It was -- in December, while the grid opened on November,
    which held one past date. A visitor reading a band's diary wants the
    next thing they are playing, not a page of empty cells to click past.
    Confirmed in Chromium afterwards: the page opens on December 2026 with
    both showcase bubbles on screen."""
    src = JS.read_text()
    fn = src[src.index("function firstBusyMonth("):src.index("function renderCal(")]
    # Upcoming only -- a diary full of last year is not where to open.
    assert ">= today" in fn
    # This month wins when it has anything, so a band playing on the 30th
    # does not get skipped past on the 2nd. The guard itself, not the
    # variable it reads -- deleting the line leaves the variable behind.
    assert ('if (dates.some(function (d) { return d.slice(0, 7) === thisMonth; }))'
            in fn)
    # And an artist with nothing coming up still opens on today.
    assert "if (!dates.length) return now;" in fn
    assert "calCursor = firstBusyMonth();" in src


def test_the_month_is_chosen_from_both_kinds_of_date():
    """Showcases are external gigs; a calendar that only looked at GigsFill
    bookings would skip straight past the very dates this is about."""
    src = JS.read_text()
    fn = src[src.index("function firstBusyMonth("):src.index("function renderCal(")]
    assert "calGigs.concat(calExternal)" in fn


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
