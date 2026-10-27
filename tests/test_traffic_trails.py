"""Public Traffic drill-in: the visits behind the admin stat bubbles (2026-10-09).

The numbers on the Analytics tab were a dead end — 1,056 events with no way
to ask who they were or what they did. These tests pin the three things that
make the drill-in trustworthy rather than merely present:

1. **A filtered bubble still shows the whole visit.** The point of opening
   "Gig Clicks" is seeing what the visitor did *around* the click.
2. **Nothing identifying leaks.** Raw IPs were never stored and the endpoint
   must not start inventing them.
3. **The two referrers stay separate.** The `referrer` column is the page an
   event fired on; only `event_data.referrer` is a traffic source, and
   conflating them would fabricate acquisition data.
"""

import json
import sqlite3

import pytest

from backend.services import traffic_trails as tt
from backend.routes import analytics


# ── the describing layer ────────────────────────────────────────────────

def _row(event_type, data=None, **kw):
    row = {"event_type": event_type,
           "event_data": json.dumps(data) if data is not None else None}
    row.update(kw)
    return row


def test_filter_apply_reads_as_a_sentence():
    head, detail = tt.describe(_row("filter_apply", {
        "mile_radius": 20, "artist_types": ["Live Band", "DJ"],
        "results_count": 29}))
    assert head == "Filtered the search"
    assert "20 mi" in detail and "Live Band, DJ" in detail and "29 results" in detail


def test_zero_results_is_reported_not_swallowed():
    """A search that found no live music is the most actionable row here."""
    _, detail = tt.describe(_row("filter_apply", {"results_count": 0}))
    assert "0 results" in detail


def test_long_artist_type_lists_are_summarised():
    _, detail = tt.describe(_row("filter_apply", {
        "artist_types": ["Live Band", "DJ", "Comedian", "Trivia Host", "Karaoke MC"]}))
    assert "+2" in detail
    assert "Karaoke MC" not in detail


def test_gig_click_names_the_venue_and_date():
    head, detail = tt.describe(_row("gig_click", {
        "venue_name": "Sagebrush Cantina", "gig_date": "2026-10-31",
        "artist_type": "Live Band", "gig_status": "booked"}))
    assert head == "Opened Sagebrush Cantina"
    assert "Oct 31, 2026" in detail and "booked" in detail


def test_city_search_titles_the_city_and_keeps_the_state():
    head, _ = tt.describe(_row("city_search", {"source": "url_param"},
                               city="santa monica", state="ca"))
    assert head == "Searched Santa Monica, CA"


def test_page_view_surfaces_an_affiliate_ref_code():
    _, detail = tt.describe(_row("page_view", {"page": "homepage", "ref_code": "JB7"}))
    assert "JB7" in detail


def test_unknown_event_types_still_appear():
    """A tracking call added later must show up before anyone teaches
    describe() about it — silently dropping it would hide live data."""
    head, detail = tt.describe(_row("newsletter_signup", {"plan": "pro"}))
    assert head == "Newsletter signup"
    assert "plan=pro" in detail


def test_malformed_event_data_does_not_raise():
    head, _ = tt.describe({"event_type": "page_view", "event_data": "{not json"})
    assert head.startswith("Viewed")


# ── device and source labelling ─────────────────────────────────────────

def test_chrome_is_not_mistaken_for_safari():
    """Chrome's UA contains 'Safari/' too, so token order decides this."""
    ua = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36")
    assert tt.device_label(ua) == "Chrome / Mac"


def test_safari_on_iphone():
    ua = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
          "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")
    assert tt.device_label(ua) == "Safari / iPhone"


def test_ios_chrome_reports_chrome():
    ua = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
          "(KHTML, like Gecko) CriOS/141.0 Mobile/15E148 Safari/604.1")
    assert tt.device_label(ua).startswith("Chrome /")


def test_crawlers_are_flagged():
    assert tt.is_bot("Mozilla/5.0 (compatible; Googlebot/2.1)")
    assert not tt.is_bot("Mozilla/5.0 (Windows NT 10.0; rv:147.0) Gecko/20100101 Firefox/147.0")


def test_internal_referrers_are_not_traffic_sources():
    """A click from one GigsFill page to another is navigation, not
    acquisition — showing it as a source makes internal traffic look like
    it arrived from outside."""
    assert tt.traffic_source("https://gigsfill.com/app/public-gigs.html?city=Ojai") is None
    assert tt.traffic_source("https://www.gigsfill.com/thousandoaks") is None
    assert tt.traffic_source("") is None
    assert tt.traffic_source("https://www.facebook.com/groups/bands") == "facebook.com/groups/bands"


# ── grouping into visits ────────────────────────────────────────────────

def _ev(session, at, event_type="page_view", ip="h1", **kw):
    base = {"session_id": session, "created_at": at, "event_type": event_type,
            "ip_hash": ip, "event_data": None, "city": None, "state": None,
            "user_agent": None, "referrer": None}
    base.update(kw)
    return base


def test_trails_newest_first_but_events_in_order():
    rows = [
        _ev("s1", "2026-10-01 10:00:00"),
        _ev("s1", "2026-10-01 10:01:00", "city_search"),
        _ev("s2", "2026-10-02 09:00:00"),
    ]
    trails = tt.build_trails(rows)
    assert [t["key"] for t in trails] == ["s2", "s1"]
    assert [e["at"] for e in trails[1]["events"]] == \
        ["2026-10-01 10:00:00", "2026-10-01 10:01:00"]


def test_a_visit_without_a_session_id_is_kept_not_dropped():
    """Storage-blocked browsers send no session id. The visit happened."""
    trails = tt.build_trails([_ev(None, "2026-10-01 10:00:00", ip="abc")])
    assert len(trails) == 1
    assert trails[0]["key"] == "ip:abc"


def test_location_comes_from_the_first_event_that_has_one():
    """A page_view carries no city; the city_search right after it does."""
    rows = [_ev("s1", "2026-10-01 10:00:00"),
            _ev("s1", "2026-10-01 10:00:05", "city_search", city="Ojai", state="CA")]
    assert tt.build_trails(rows)[0]["location"] == "Ojai, CA"


def test_page_the_event_fired_on_is_never_reported_as_the_source():
    rows = [_ev("s1", "2026-10-01 10:00:00",
                referrer="https://gigsfill.com/app/public-gigs.html",
                event_data=json.dumps({"referrer": "https://www.reddit.com/r/WeAreTheMusicMakers"}))]
    t = tt.build_trails(rows)[0]
    assert t["came_from"] == "reddit.com/r/WeAreTheMusicMakers"
    assert t["landed_on"] == "gigsfill.com/app/public-gigs.html"


def test_grouping_by_visitor_merges_that_visitors_sessions():
    rows = [_ev("s1", "2026-10-01 10:00:00", ip="same"),
            _ev("s2", "2026-10-03 10:00:00", ip="same")]
    trails = tt.build_trails(rows, group_key="ip_hash")
    assert len(trails) == 1
    assert trails[0]["event_count"] == 2


# ── the endpoint ────────────────────────────────────────────────────────

@pytest.fixture
def activity(monkeypatch):
    """An in-memory public_activity standing in for the real table."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE public_activity (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT, event_data TEXT, city TEXT, state TEXT,
            venue_id INTEGER, artist_id INTEGER, gig_id INTEGER,
            ip_hash TEXT, user_agent TEXT, session_id TEXT, referrer TEXT,
            is_internal INTEGER DEFAULT 0,
            geo_city TEXT, geo_region TEXT, geo_country TEXT,
            geo_country_code TEXT, net_org TEXT,
            user_id INTEGER,
            created_at TEXT
        )""")
    # The trail panel names the account behind a visit, so the endpoint reads
    # these two as well. They mirror the real schema's relevant columns only.
    conn.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT,
                            first_name TEXT, last_name TEXT, is_admin TEXT);
        CREATE TABLE login_events (id INTEGER PRIMARY KEY, user_id INTEGER,
                                   email TEXT, ip_hash TEXT, created_at TEXT);
    """)

    class _Seed:
        """sqlite3.Connection rejects attribute assignment, so the seeding
        helpers live on a wrapper rather than on the connection."""
        def add(self, session, event_type, offset_days=0, ip="h1",
                ua="Firefox/147.0", data=None, user_id=None):
            conn.execute(
                "INSERT INTO public_activity (event_type, event_data, ip_hash, "
                "user_agent, session_id, user_id, created_at) VALUES (?,?,?,?,?,?, "
                f"datetime('now', '-{offset_days} days'))",
                (event_type, json.dumps(data) if data else None, ip, ua,
                 session, user_id))

        def user(self, uid, first, last, email, is_admin="false"):
            conn.execute("INSERT INTO users VALUES (?,?,?,?,?)",
                         (uid, email, first, last, is_admin))

        def commit(self):
            conn.commit()

    # `get_db` is closed over by every endpoint in the module, and callers
    # close the connection they are handed — so hand out a wrapper whose
    # close() is a no-op, or the second query in a request hits a dead
    # connection.
    class _Keep:
        def __init__(self, c): self._c = c
        def cursor(self): return self._c.cursor()
        def close(self): pass
        def __getattr__(self, n): return getattr(self._c, n)

    monkeypatch.setattr(analytics, "get_db", lambda: _Keep(conn))
    return _Seed()


def _trails(**kw):
    import asyncio
    return asyncio.run(analytics.get_traffic_trails(admin=object(), **kw))


def test_filtering_by_event_type_returns_the_whole_visit(activity):
    """Opening "Gig Clicks" must show the search that led to the click, not
    the click alone — the surrounding behaviour is the entire point."""
    activity.add("s1", "page_view")
    activity.add("s1", "city_search")
    activity.add("s1", "gig_click", data={"venue_name": "The Deck"})
    activity.add("s2", "page_view")          # no gig click — must not appear
    activity.commit()

    out = _trails(event_type="gig_click")
    assert out["total_groups"] == 1
    assert [t["key"] for t in out["trails"]] == ["s1"]
    assert [e["event_type"] for e in out["trails"][0]["events"]] == \
        ["page_view", "city_search", "gig_click"]


def test_period_windows_exclude_older_visits(activity):
    activity.add("recent", "page_view", offset_days=1)
    activity.add("old", "page_view", offset_days=20)
    activity.commit()
    assert [t["key"] for t in _trails(period="7d")["trails"]] == ["recent"]
    assert {t["key"] for t in _trails(period="30d")["trails"]} == {"recent", "old"}
    assert {t["key"] for t in _trails()["trails"]} == {"recent", "old"}


def test_total_is_counted_before_the_limit(activity):
    """"Showing 2 of 5" has to be true, or the panel implies 2 is all there is."""
    for i in range(5):
        activity.add(f"s{i}", "page_view", offset_days=i)
    activity.commit()
    out = _trails(limit=2)
    assert out["shown"] == 2
    assert out["total_groups"] == 5


def test_crawlers_are_hidden_by_default_but_still_reachable(activity):
    activity.add("human", "page_view", ua="Mozilla/5.0 (Windows NT 10.0) Firefox/147.0")
    activity.add("bot", "page_view", ua="Mozilla/5.0 (compatible; Googlebot/2.1)")
    activity.commit()

    default = _trails()
    assert [t["key"] for t in default["trails"]] == ["human"]
    assert default["bots_hidden"] == 1
    # Hidden, not deleted: the bubble's count must still be reconcilable.
    assert default["total_groups"] == 2
    assert {t["key"] for t in _trails(include_bots=True)["trails"]} == {"human", "bot"}


def test_unique_visitor_grouping_collapses_repeat_sessions(activity):
    activity.add("s1", "page_view", ip="same")
    activity.add("s2", "page_view", ip="same")
    activity.add("s3", "page_view", ip="other")
    activity.commit()
    out = _trails(group_by="visitor")
    assert out["total_groups"] == 2
    assert sorted(t["event_count"] for t in out["trails"]) == [1, 2]


def test_no_raw_ip_is_ever_returned(activity):
    """The address itself never leaves the server.

    2026-10-27: this test used to assert that NO identity appeared at all,
    which was right while naming a visitor was impossible. The panel now
    names a signed-in account on purpose (admin-only — see
    test_endpoint_is_admin_gated), so the invariant narrows to the part that
    is still absolute: the raw address is resolved at ingest and discarded,
    and only a one-way hash is kept. A new key appearing here is a
    deliberate decision, so the shape stays pinned.
    """
    activity.add("s1", "page_view", ip="deadbeefdeadbeef")
    activity.commit()
    out = _trails()
    blob = json.dumps(out)
    assert "ip_address" not in blob
    allowed = {"key", "session_id", "ip_hash", "started_at", "last_at", "device",
               "is_bot", "location", "came_from", "landed_on", "campaign",
               "device_class", "timezone", "locale_country", "session_count",
               "geo_place", "network", "events", "event_count",
               "visitor", "user_ids", "ip_hashes"}
    assert set(out["trails"][0]) == allowed


def test_an_anonymous_visit_carries_no_identity_at_all(activity):
    """Nobody signed in, nobody logged in from the address: nothing leaks.

    This is the half of the old guard that still holds absolutely — most
    traffic is signed out, and none of it may acquire a name.
    """
    activity.add("s1", "page_view", ip="deadbeefdeadbeef")
    activity.commit()
    out = _trails()
    assert out["trails"][0]["visitor"] is None
    assert out["trails"][0]["user_ids"] == []
    assert "email" not in json.dumps(out)


def test_a_signed_in_visit_is_named_end_to_end(activity):
    """The whole point, asserted through the endpoint rather than the helper.

    A real signed-up artist reading his own page used to render as a hashed
    address and a guessed metro.
    """
    activity.user(54, "Rozy", "Sutherland", "rozy@example.com")
    activity.add("s1", "app_page_view", ip="h9", user_id=54)
    activity.commit()
    v = _trails()["trails"][0]["visitor"]
    assert v["name"] == "Rozy Sutherland"
    assert v["email"] == "rozy@example.com"
    assert v["how"] == "signed_in"


def test_endpoint_is_admin_gated():
    """Jul 2026 audit: every /stats/* route is admin-only. This one is new,
    so the gate is asserted rather than assumed."""
    from backend.routes.admin import check_admin
    route = next(r for r in analytics.router.routes
                 if getattr(r, "path", "") == "/api/analytics/stats/trails")
    assert any(d.call is check_admin for d in route.dependant.dependencies)


def test_absurd_limits_are_clamped(activity):
    activity.add("s1", "page_view")
    activity.commit()
    for bad in (0, -5, 10 ** 9, "abc", None):
        assert _trails(limit=bad)["shown"] <= 300


def test_gig_dates_are_humanised():
    """Raw ISO dates read as database output; the admin tab shows dates the
    way the rest of the site does."""
    assert tt.pretty_date("2026-10-31") == "Oct 31, 2026"
    assert tt.pretty_date("whenever") == "whenever"
    assert tt.pretty_date(None) is None
    _, detail = tt.describe(_row("gig_click", {"venue_name": "The Deck",
                                               "gig_date": "2026-10-31"}))
    assert "Oct 31, 2026" in detail


# ── a visitor is not an IP address ──────────────────────────────────────

def test_one_session_across_two_addresses_is_one_visitor():
    """A forward proxy can answer two requests from one browsing session on
    two different addresses, and IPv6 privacy addresses rotate the same way.
    Keying on the address alone reported that single visit as two."""
    rows = [_ev("s1", "2026-10-09 22:26:38", ip="addr-one"),
            _ev("s1", "2026-10-09 22:27:12", "home_scroll", ip="addr-two")]
    trails = tt.build_trails(rows, group_key="ip_hash")
    assert len(trails) == 1
    assert trails[0]["event_count"] == 2


def test_unrelated_addresses_are_not_merged():
    """The stitch must only follow a shared session — otherwise two people
    on one office network collapse into a single visitor."""
    rows = [_ev("s1", "2026-10-09 10:00:00", ip="addr-one"),
            _ev("s2", "2026-10-09 10:05:00", ip="addr-two")]
    assert len(tt.build_trails(rows, group_key="ip_hash")) == 2


def test_repeat_visits_are_counted():
    rows = [_ev("s1", "2026-10-01 10:00:00", ip="same"),
            _ev("s2", "2026-10-05 10:00:00", ip="same")]
    assert tt.build_trails(rows, group_key="ip_hash")[0]["session_count"] == 2


# ── click ids and device size ───────────────────────────────────────────

def test_click_tracking_params_are_stripped_from_the_landing_url():
    """A click id is ~90 characters of noise that pushed the readable part
    of the URL off the end of the line."""
    url = "https://gigsfill.com/?fbclid=" + ("x" * 90)
    assert tt.short_url(url) == "gigsfill.com"
    assert tt.campaign_label(url) == "Facebook link"


def test_real_query_params_survive_stripping():
    kept = tt.short_url("https://gigsfill.com/app/public-gigs.html?city=Ojai&gclid=zz")
    assert "city=Ojai" in kept and "gclid" not in kept


def test_utm_campaign_is_named():
    assert tt.campaign_label("https://gigsfill.com/?utm_campaign=spring") == "utm: spring"
    assert tt.campaign_label("https://gigsfill.com/") is None


def test_device_class_from_viewport_width():
    assert tt.device_class(411) == "phone"
    assert tt.device_class(820) == "tablet"
    assert tt.device_class(1050) == "desktop"
    assert tt.device_class(None) is None
    assert tt.device_class("wide") is None


def test_campaign_and_device_reach_the_trail_header():
    rows = [_ev("s1", "2026-10-09 22:26:38",
                referrer="https://gigsfill.com/?fbclid=zzz",
                event_data=json.dumps({"page": "home", "screen_w": 411}))]
    t = tt.build_trails(rows)[0]
    assert t["campaign"] == "Facebook link"
    assert t["device_class"] == "phone"
    assert t["landed_on"] == "gigsfill.com"


def test_timezone_is_labelled_as_a_region_not_a_city():
    """A visitor in Bakersfield and one in Seattle both report Los Angeles.
    Calling that a location would be wrong, so the wording says timezone."""
    assert tt.timezone_label("America/Los_Angeles") == "Los Angeles timezone"
    assert tt.timezone_label("Europe/London") == "London timezone"
    assert tt.timezone_label("UTC") is None
    assert tt.timezone_label(None) is None


def test_country_read_from_the_browser_locale():
    assert tt.country_from_locale("en-GB") == "GB"
    assert tt.country_from_locale("es-419") is None
    assert tt.country_from_locale("en") is None
    assert tt.country_from_locale(None) is None


def test_a_searched_city_outranks_the_timezone():
    """Both can be present; the city is the better answer and wins."""
    rows = [_ev("s1", "2026-10-09 10:00:00",
                event_data=json.dumps({"page": "home", "tz": "America/Los_Angeles"})),
            _ev("s1", "2026-10-09 10:00:05", "city_search", city="Ojai", state="CA")]
    t = tt.build_trails(rows)[0]
    assert t["location"] == "Ojai, CA"
    assert t["timezone"] == "Los Angeles timezone"


def test_trailer_milestones_read_as_how_far_they_got():
    """"Started it" and "finished it" need different fixes, so each
    milestone is named rather than echoed back as an event type."""
    assert tt.describe(_row("trailer_play"))[0] == "Started the trailer"
    assert tt.describe(_row("trailer_progress_50"))[0] == "Watched half the trailer"
    head, detail = tt.describe(_row("trailer_finished", {"seconds": 94}))
    assert head == "Finished the trailer"
    assert detail == "94s in"
    # An unknown milestone still reads as a trailer event, not a raw slug.
    assert tt.describe(_row("trailer_progress_90"))[0].startswith("Trailer ")


def test_an_ipad_is_not_a_desktop():
    """iPadOS Safari asks for the desktop site, so a real iPad reported
    1024+ and came back labelled "desktop" with "iPad" in the column next
    to it. The user-agent knows better than the width."""
    ipad = ("Mozilla/5.0 (iPad; CPU OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
            "(KHTML, like Gecko) Version/18.0 Safari/604.1")
    assert tt.device_class(1024, ipad) == "tablet"
    assert tt.device_class(None, ipad) == "tablet"


def test_phones_are_trusted_from_the_user_agent():
    iphone = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Safari/604.1"
    android = "Mozilla/5.0 (Linux; Android 14; Pixel 8) Chrome/141.0 Mobile Safari/537.36"
    assert tt.device_class(9999, iphone) == "phone"
    assert tt.device_class(9999, android) == "phone"


def test_android_without_mobile_is_a_tablet():
    """Android omits the Mobile token on tablets — that absence is the
    documented way to tell the two apart."""
    tablet = "Mozilla/5.0 (Linux; Android 14; SM-X200) Chrome/141.0 Safari/537.36"
    assert tt.device_class(800, tablet) == "tablet"


def test_width_still_decides_when_the_agent_does_not_say():
    desktop = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/141.0 Safari/537.36"
    assert tt.device_class(1440, desktop) == "desktop"
    assert tt.device_class(400, desktop) == "phone"
    assert tt.device_class(None, desktop) is None


def test_an_empty_search_reads_as_a_finding_not_an_error():
    """A search that found no live music in a town is the most actionable
    row in the whole table — it has to name the town."""
    head, detail = tt.describe(_row("empty_results", {"mile_radius": 20},
                                    city="thousand oaks", state="ca"))
    assert head == "Found nothing in Thousand Oaks, CA"
    assert detail == "within 20 miles"
    # No city typed: still reported, just without a place.
    assert tt.describe(_row("empty_results", {}))[0] == "Found nothing matching"


def test_which_way_an_empty_search_sent_someone():
    assert tt.describe(_row("empty_results_click", {"target": "venue"})) == (
        "Clicked through from an empty search", "to list a venue")
    assert tt.describe(_row("empty_results_click", {"target": "artist"}))[1] == "as an artist"


# ── derived location, and what it must never become ─────────────────────

def test_a_searched_city_outranks_a_guessed_one():
    """`city` is what someone typed into the search — a statement of
    intent. `geo_city` is a guess from an address block. They must never
    collapse into one field that reads as equally certain."""
    rows = [_ev("s1", "2026-10-11 10:00:00", "city_search", city="Ojai", state="CA",
                **{"geo_city": "Oxnard", "geo_region": "CA"})]
    t = tt.build_trails(rows)[0]
    assert t["location"] == "Ojai, CA"
    assert t["geo_place"] == "Oxnard, CA"


def test_a_datacenter_network_marks_a_trail_as_a_bot():
    """A user-agent is a claim; a network is a fact. Facebook's forward
    proxy sent an ordinary Chrome UA and passed the user-agent filter."""
    rows = [_ev("s1", "2026-10-11 10:00:00",
                user_agent="Mozilla/5.0 (Windows NT 10.0) Chrome/141.0 Safari/537.36",
                **{"net_org": "Facebook, Inc."})]
    t = tt.build_trails(rows)[0]
    assert t["is_bot"] is True
    assert t["network"] == "Facebook, Inc."


def test_a_household_network_is_not_a_bot():
    rows = [_ev("s1", "2026-10-11 10:00:00",
                user_agent="Mozilla/5.0 (Windows NT 10.0) Firefox/147.0",
                **{"net_org": "Frontier Communications"})]
    t = tt.build_trails(rows)[0]
    assert t["is_bot"] is False


def test_no_coordinates_are_ever_returned():
    """geoip reads the city record but deliberately never its lat/long — a
    coordinate is a sharper claim about a person than anything else here."""
    from backend.services import geoip
    assert "latitude" not in geoip.EMPTY
    assert "longitude" not in geoip.EMPTY
    assert set(geoip.EMPTY) == {"city", "region", "country", "country_code",
                                "org", "is_datacenter"}
