"""What the Analytics tabs count, and what they refuse to count.

2026-11-21, the owner: *"Venue Analytic tab, same with Artist Analytic
tab, let's make these bubbles do more, show more to the user. now they are
pretty useless. make this robust and fairly detailed...if a known artist or
venue is on their pages, tell them, etc...who is looking at them, etc..."*

"Pretty useless" was literal and had a cause: both tabs were built entirely
on `gig_click` events -- 28 rows in the entire production table -- while
the 710 `page_view` / `app_page_view` rows that carry a `venue_id` or an
`artist_id` went unread. Wolfe Canyon Taphouse showed 0, 0, 0, 0 against 33
real profile views.

The three rules in `services/profile_analytics.py` each exist because the
first draft got it wrong, and each is pinned below:

* **bots and this droplet are not visitors** -- `is_bot` is set at ingest
  and catches headless checks run from the server itself, which were being
  counted as visitors from Santa Clara;
* **a viewer is resolved with scalar subqueries, never a join** -- one user
  holds many entities here, and `LEFT JOIN artists ON user_id` multiplied
  every view by the number of acts that user owned, reporting 1,380 views
  of a page that had had a few dozen;
* **your own team is not an audience** -- the owner and `entity_users` are
  filtered, or the headline is mostly the account looking at itself.

Dates are injected, never asked of SQL: CLAUDE.md is explicit about it, and
every window here is relative to "today".
"""
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from backend.services.profile_analytics import profile_analytics

TODAY = date(2026, 11, 21)


def _conn(db):
    """The raw sqlite connection behind the fixture session, which is what
    `profile_analytics` takes (it uses `.cursor()`)."""
    return db.connection().connection


@pytest.fixture
def seeded(db):
    db.execute(text(
        "INSERT INTO users (id, email, password_hash) VALUES "
        "(1100, 'owner@x.test', 'x'),"      # the venue's owner
        "(1101, 'member@x.test', 'x'),"     # on the venue's team
        "(1102, 'act@x.test', 'x'),"        # an artist, a real viewer
        "(1103, 'room@x.test', 'x'),"       # another venue, a real viewer
        "(1104, 'nobody@x.test', 'x')"))    # signed in, no entity
    db.execute(text(
        "INSERT INTO venues (id, user_id, venue_name, city, state) VALUES "
        "(200, 1100, 'The Aztec Shawnee Theater', 'Shawnee', 'KS'),"
        "(201, 1103, 'Wolfe Canyon Taphouse', 'Westlake Village', 'CA')"))
    db.execute(text(
        "INSERT INTO artists (id, user_id, name, city, state) VALUES "
        "(210, 1102, 'Fridays Past', 'Shawnee', 'KS')"))
    db.execute(text(
        "INSERT INTO entity_users (user_id, entity_type, entity_id, role) "
        "VALUES (1101, 'venue', 200, 'member')"))
    db.commit()
    return db


def _view(db, *, venue_id=None, artist_id=None, user_id=None, days_ago=0,
          event="page_view", is_bot=0, is_internal=0, ip="h1",
          city="Shawnee", region="KS", referrer=None):
    when = (TODAY - timedelta(days=days_ago)).isoformat() + " 12:00:00"
    db.execute(text(
        "INSERT INTO public_activity (event_type, venue_id, artist_id, "
        "user_id, created_at, is_bot, is_internal, ip_hash, geo_city, "
        "geo_region, referrer) VALUES (:e, :v, :a, :u, :t, :b, :i, :h, "
        ":c, :r, :ref)"),
        {"e": event, "v": venue_id, "a": artist_id, "u": user_id,
         "t": when, "b": is_bot, "i": is_internal, "h": ip, "c": city,
         "r": region, "ref": referrer})
    db.commit()


# ── the counts ─────────────────────────────────────────────────────────
def test_profile_views_are_counted_not_just_gig_clicks(seeded):
    """The whole defect. These are the rows the old tabs ignored."""
    for i in range(5):
        _view(seeded, venue_id=200, days_ago=i, ip=f"h{i}")
    _view(seeded, venue_id=200, days_ago=1, event="app_page_view", ip="h9")
    d = profile_analytics(_conn(seeded), "venue", 200, today=TODAY)
    assert d["views_total"] == 6, d["views_total"]
    assert d["viewers_total"] == 6, "six distinct addresses"


def test_a_bot_is_not_a_visitor(seeded):
    _view(seeded, venue_id=200, ip="real")
    _view(seeded, venue_id=200, ip="crawler", is_bot=1)
    _view(seeded, venue_id=200, ip="crawler2", is_bot=1)
    d = profile_analytics(_conn(seeded), "venue", 200, today=TODAY)
    assert d["views_total"] == 1, (
        "bot traffic is in the numbers again -- this is how 30 of one "
        "morning's 50 'visitors' turned out to be the droplet itself")


def test_an_admin_browsing_the_site_is_not_a_visitor(seeded):
    _view(seeded, venue_id=200, ip="real")
    _view(seeded, venue_id=200, ip="admin", is_internal=1)
    d = profile_analytics(_conn(seeded), "venue", 200, today=TODAY)
    assert d["views_total"] == 1


def test_the_windows_are_relative_to_the_date_passed_in(seeded):
    """Injected, not asked of SQL. A `date('now')` here would make the
    assertion below pass or fail depending on the hour the suite runs --
    the defect CLAUDE.md records three tests falling into."""
    _view(seeded, venue_id=200, days_ago=1, ip="a")
    _view(seeded, venue_id=200, days_ago=10, ip="b")
    _view(seeded, venue_id=200, days_ago=45, ip="c")
    d = profile_analytics(_conn(seeded), "venue", 200, today=TODAY)
    assert d["views_7d"] == 1
    assert d["views_30d"] == 2
    assert d["views_90d"] == 3
    assert d["views_total"] == 3


def test_the_trend_compares_the_two_weeks(seeded):
    for i in (1, 2, 3, 4):
        _view(seeded, venue_id=200, days_ago=i, ip=f"n{i}")
    for i in (8, 9):
        _view(seeded, venue_id=200, days_ago=i, ip=f"o{i}")
    d = profile_analytics(_conn(seeded), "venue", 200, today=TODAY)
    assert d["views_7d"] == 4 and d["views_prev_7d"] == 2
    assert d["trend_pct"] == 100, d["trend_pct"]


def test_no_previous_week_means_no_percentage(seeded):
    """`None`, not 0. Zero would render as "flat", which is a claim about
    a comparison that cannot be made."""
    _view(seeded, venue_id=200, days_ago=1)
    d = profile_analytics(_conn(seeded), "venue", 200, today=TODAY)
    assert d["trend_pct"] is None


def test_the_daily_series_includes_the_quiet_days(seeded):
    """A sparkline built only from days that had traffic draws a flat line
    and lies about it."""
    _view(seeded, venue_id=200, days_ago=0)
    _view(seeded, venue_id=200, days_ago=20)
    d = profile_analytics(_conn(seeded), "venue", 200, today=TODAY)
    assert len(d["views_by_day"]) == 30
    assert d["views_by_day"][-1]["date"] == TODAY.isoformat()
    assert sum(x["views"] for x in d["views_by_day"]) == 2
    assert any(x["views"] == 0 for x in d["views_by_day"])


# ── who is looking ─────────────────────────────────────────────────────
def test_a_known_artist_is_named(seeded):
    """The feature the owner asked for: *"if a known artist or venue is on
    their pages, tell them"*."""
    _view(seeded, venue_id=200, user_id=1102, days_ago=1, ip="x1")
    _view(seeded, venue_id=200, user_id=1102, days_ago=2, ip="x2")
    d = profile_analytics(_conn(seeded), "venue", 200, today=TODAY)
    assert d["known_viewer_count"] == 1
    v = d["known_viewers"][0]
    assert v["kind"] == "artist" and v["name"] == "Fridays Past"
    assert v["id"] == 210 and v["views"] == 2
    assert v["city"] == "Shawnee"


def test_a_known_venue_is_named_on_an_artists_page(seeded):
    """The direction that matters most for an act -- a room checking them
    out before asking."""
    _view(seeded, artist_id=210, user_id=1103, days_ago=1, ip="y1")
    d = profile_analytics(_conn(seeded), "artist", 210, today=TODAY)
    assert d["known_viewer_count"] == 1
    assert d["known_viewers"][0]["kind"] == "venue"
    assert d["known_viewers"][0]["name"] == "Wolfe Canyon Taphouse"


def test_a_viewer_is_counted_once_however_many_entities_they_own(seeded):
    """The join bug, pinned. This user owns two venues and an artist; a
    `LEFT JOIN` on user_id reported their single view three times, which
    is how a page with a few dozen views showed 1,380."""
    seeded.execute(text(
        "INSERT INTO venues (id, user_id, venue_name) VALUES "
        "(202, 1102, 'Second Room'), (203, 1102, 'Third Room')"))
    seeded.execute(text(
        "INSERT INTO artists (id, user_id, name) VALUES "
        "(211, 1102, 'Another Act')"))
    seeded.commit()
    _view(seeded, venue_id=200, user_id=1102, days_ago=1, ip="z1")
    d = profile_analytics(_conn(seeded), "venue", 200, today=TODAY)
    assert d["known_viewer_count"] == 1, d["known_viewers"]
    assert d["known_viewers"][0]["views"] == 1, (
        "one view counted more than once: the identity lookup has become "
        "a join again")


def test_your_own_team_is_not_your_audience(seeded):
    """The owner and everyone in `entity_users`. Before this, the headline
    number was mostly the account looking at itself -- which is what the
    raw table showed for Wolfe Canyon."""
    _view(seeded, venue_id=200, user_id=1100, days_ago=1, ip="own")
    _view(seeded, venue_id=200, user_id=1101, days_ago=1, ip="team")
    _view(seeded, venue_id=200, user_id=1102, days_ago=1, ip="real")
    d = profile_analytics(_conn(seeded), "venue", 200, today=TODAY)
    names = [v["name"] for v in d["known_viewers"]]
    assert names == ["Fridays Past"], names


def test_a_signed_in_account_with_no_entity_is_counted_but_not_named(seeded):
    """There is no name to show, and an email address is not one."""
    _view(seeded, venue_id=200, user_id=1104, days_ago=1, ip="q")
    d = profile_analytics(_conn(seeded), "venue", 200, today=TODAY)
    assert d["known_viewer_count"] == 0
    assert d["signed_in_views_90d"] == 1, (
        "the view still counts toward the signed-in total, which is what "
        "makes the empty list readable")


def test_a_preferred_artist_is_flagged_not_filtered(seeded):
    _view(seeded, venue_id=200, user_id=1102, days_ago=1, ip="p1")
    seeded.execute(text(
        "INSERT INTO preferred_artists (venue_id, artist_id, status) "
        "VALUES (200, 210, 'approved')"))
    seeded.commit()
    d = profile_analytics(_conn(seeded), "venue", 200, today=TODAY)
    assert d["known_viewers"][0]["is_preferred"] is True


def test_the_signed_in_and_anonymous_split_is_reported(seeded):
    _view(seeded, venue_id=200, user_id=1102, days_ago=1, ip="s")
    for i in range(3):
        _view(seeded, venue_id=200, days_ago=i, ip=f"a{i}")
    d = profile_analytics(_conn(seeded), "venue", 200, today=TODAY)
    assert d["signed_in_views_90d"] == 1
    assert d["anonymous_views_90d"] == 3


# ── where from ─────────────────────────────────────────────────────────
def test_cities_come_from_the_geo_columns(seeded):
    _view(seeded, venue_id=200, days_ago=1, ip="c1", city="Shawnee", region="KS")
    _view(seeded, venue_id=200, days_ago=1, ip="c2", city="Shawnee", region="KS")
    _view(seeded, venue_id=200, days_ago=1, ip="c3", city="Topeka", region="KS")
    d = profile_analytics(_conn(seeded), "venue", 200, today=TODAY)
    assert d["cities"][0] == {"city": "Shawnee", "state": "KS", "views": 2}


def test_referrers_are_grouped_to_a_host(seeded):
    """The full URL is noise in a list and can carry a query string
    somebody did not mean to share."""
    _view(seeded, venue_id=200, days_ago=1, ip="r1",
          referrer="https://www.facebook.com/groups/123?ref=share")
    _view(seeded, venue_id=200, days_ago=1, ip="r2",
          referrer="https://facebook.com/other")
    _view(seeded, venue_id=200, days_ago=1, ip="r3",
          referrer="https://gigsfill.com/app/venue-discovery.html")
    d = profile_analytics(_conn(seeded), "venue", 200, today=TODAY)
    byname = {r["source"]: r["views"] for r in d["referrers"]}
    assert byname.get("facebook.com") == 2, byname
    assert byname.get("GigsFill") == 1, byname
    assert not any("?" in r["source"] for r in d["referrers"])


# ── a page with no traffic is not an error ─────────────────────────────
def test_an_untouched_page_returns_zeros_rather_than_raising(seeded):
    d = profile_analytics(_conn(seeded), "venue", 201, today=TODAY)
    assert d["views_total"] == 0 and d["known_viewers"] == []
    assert len(d["views_by_day"]) == 30
    assert d["trend_pct"] is None


# ── the tab the payload becomes ────────────────────────────────────────
def test_the_rendered_tab_runs_against_the_real_file():
    """`tests/js/profile_analytics_dom.js` -- 28 checks on the markup:
    that the bubbles carry the numbers, that a known artist is named and
    linked, that an EMPTY list accounts for itself instead of showing four
    zeros with no explanation (which is what made the old tab useless),
    and that a viewer's name is escaped rather than parsed."""
    import os
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not available")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "profile_analytics_dom.js")],
        capture_output=True, text=True, timeout=120, cwd=root)
    if "Cannot find module 'jsdom'" in (res.stderr or ""):
        pytest.skip("jsdom not installed (npm install jsdom)")
    assert res.returncode == 0, res.stdout[-4000:] + res.stderr[-2000:]
    assert "FAIL" not in res.stdout, res.stdout
    assert "it says so and gives the numbers" in res.stdout
    assert "escaped, not parsed" in res.stdout


def test_both_pages_load_the_shared_renderer():
    """One renderer for two tabs. They were near-copies and had already
    drifted (different empty-state wording, a bubble the artist page never
    got), which is the reason this is shared at all."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    for page in ("app/venue-create-gigs.html", "app/artist-book-gigs.html"):
        html = (root / page).read_text()
        assert "profile-analytics.js" in html, f"{page} does not load it"
    for js, panel in (("app/static/js/venue-create-gigs-init.js",
                       "venueAnalyticsPanel"),
                      ("app/static/js/artist-book-gigs-init.js",
                       "artistAnalyticsPanel")):
        src = (root / js).read_text()
        assert "gfRenderProfileAnalytics" in src, f"{js} never calls it"
        assert panel in src, f"{js} does not target its container"
    # The dead per-page switcher is gone, not merely unused: a global whose
    # callers have all been removed is a trap for the next person to grep.
    for js in ("app/static/js/venue-create-gigs-init.js",
               "app/static/js/artist-book-gigs-init.js"):
        src = (root / js).read_text()
        code = "\n".join(l for l in src.split("\n")
                         if not l.strip().startswith(("//", "*", "/*")))
        assert "function switchAnalyticsBubble" not in code, js


def test_the_analytics_tab_is_the_last_one_on_the_venue_page():
    """*"Venue page, move the Analytics tab to the far right, after
    Legal/Taxes tab."*"""
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parent.parent
    html = (root / "app/venue-create-gigs.html").read_text()
    tabs = re.findall(r"switchTab\('([a-z]+)'", html)
    assert "analytics" in tabs and "taxes" in tabs, tabs
    assert tabs.index("analytics") > tabs.index("taxes"), (
        "Analytics must sit after Legal/Taxes: %s" % tabs)
