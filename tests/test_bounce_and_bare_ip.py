"""Two trails that lied, and the scanner that looked like a prospect.

2026-10-29. A visitor from Rochester, NY showed as "Opened their profile"
followed by "Viewed Homepage". Neither was true: they opened an app URL with
no session, `app-activity.js` fired before `auth.guard.js` could decide, and
the "homepage" was the sign-in screen they were redirected to. Nobody could
tell that from the trail, and the obvious conclusion — "they have a profile,
so we should know who they are" — was wrong.
"""
from backend.services.traffic_trails import describe
from backend.routes.analytics import _is_bare_ip, _referrer_host


# ── the bounce is now its own event ───────────────────────────────────────

def test_being_turned_away_is_recorded_as_itself():
    head, detail = describe({
        "event_type": "auth_bounce",
        "event_data": '{"to":"login","why":"no_session","from":"user-profile.html"}',
    })
    assert head == "Turned away to the sign-in screen"
    assert "not signed in" in detail
    assert "their profile" in detail


def test_the_verify_wall_is_distinguished_from_the_login_wall():
    """An unverified account and a missing session are different problems:
    one needs a resend, the other needs a password."""
    head, detail = describe({
        "event_type": "auth_bounce",
        "event_data": '{"to":"verify_email","why":"unverified","from":"user-profile.html"}',
    })
    assert "verify-your-email wall" in head
    assert "email never verified" in detail


def test_a_timed_out_session_check_is_not_a_logged_out_user():
    """The 12s guard timeout also redirects, but it means a slow network or a
    broken backend — not that the visitor had no account."""
    _, detail = describe({
        "event_type": "auth_bounce",
        "event_data": '{"to":"login","why":"timeout","from":"artist-book-gigs.html"}',
    })
    assert "session check timed out" in detail


# ── the sign-in screen stops claiming to be the homepage ──────────────────

def test_the_login_redirect_is_not_the_homepage():
    """`/app/index.html?redirect=...` is the sign-in screen. It reports
    page=home, so these rows read "Viewed Homepage" and hid the only
    interesting fact: they were asked to log in."""
    head, detail = describe({
        "event_type": "page_view",
        "event_data": '{"page":"home"}',
        "referrer": "https://gigsfill.com/app/index.html"
                    "?redirect=%2Fapp%2Fuser-profile.html",
    })
    assert head == "Hit the sign-in screen"
    assert "their profile" in detail


def test_the_intended_destination_survives_a_query_string():
    """The return URL keeps `?artist_id=11`, which missed every page-name
    key and printed a raw filename."""
    _, detail = describe({
        "event_type": "page_view",
        "event_data": '{"page":"home"}',
        "referrer": "https://gigsfill.com/app/index.html"
                    "?redirect=%2Fapp%2Fartist-book-gigs.html%3Fartist_id%3D11",
    })
    assert "the artist calendar" in detail
    assert "artist_id" not in detail


def test_a_real_homepage_view_is_untouched():
    """The common case must not be relabelled."""
    for ref in ["https://gigsfill.com/", "https://gigsfill.com/app/index.html", None]:
        head, _ = describe({"event_type": "page_view",
                            "event_data": '{"page":"home"}', "referrer": ref})
        assert head == "Viewed Homepage", ref


# ── arriving on a bare IP is never a person ───────────────────────────────

def test_a_literal_address_is_recognised():
    for host in ["64.23.226.121", "151.241.154.238", "127.0.0.1",
                 "::1", "[2001:db8::1]"]:
        assert _is_bare_ip(host), host


def test_a_hostname_is_not_an_address():
    """The guard must never fire on real traffic: nginx passes the true Host
    through (`proxy_set_header Host $host`), so every genuine visit arrives
    as a name. Flagging these would mark the whole audience as crawlers."""
    for host in ["gigsfill.com", "www.gigsfill.com", "not.an.ip", "", None]:
        assert not _is_bare_ip(host), host


def test_the_referrer_host_is_extracted_for_a_beacon_without_a_host():
    assert _referrer_host("https://64.23.226.121/app/signup-new.html") \
        == "64.23.226.121"
    assert _referrer_host("https://gigsfill.com/app/signup-new.html") \
        == "gigsfill.com"
    assert _referrer_host(None) == ""
    assert _referrer_host("not a url") == ""


# ── and the same decision through the real endpoint ───────────────────────

def test_ingest_flags_a_bare_ip_visit_but_not_a_real_one(tmp_path, monkeypatch):
    """The branch that matters, exercised through `track_event` itself.

    Stubs geo to a residential-looking network so `is_datacenter` cannot
    fire: otherwise this passes for the wrong reason. (Every request sent
    from the droplet itself is datacenter traffic, which is exactly how the
    first attempt at verifying this fooled itself.)
    """
    import asyncio
    import sqlite3
    import types
    from starlette.requests import Request
    from backend.routes import analytics

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE public_activity (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT, event_data TEXT, city TEXT, state TEXT,
            venue_id INTEGER, artist_id INTEGER, gig_id INTEGER,
            ip_hash TEXT, user_agent TEXT, session_id TEXT, referrer TEXT,
            is_internal INTEGER DEFAULT 0, geo_city TEXT, geo_region TEXT,
            geo_country TEXT, geo_country_code TEXT, net_org TEXT,
            is_bot INTEGER DEFAULT 0, dedupe_key TEXT, user_id INTEGER,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")

    class Keep:
        def cursor(self): return conn.cursor()
        def close(self): pass
        def __getattr__(self, n): return getattr(conn, n)

    monkeypatch.setattr(analytics, "get_db", lambda: Keep())
    monkeypatch.setattr(analytics, "geoip", types.SimpleNamespace(
        lookup=lambda ip: {"city": None, "region": None, "country": None,
                           "country_code": None, "org": "Stellar Group SAS"},
        is_datacenter=lambda org: False))

    ua = (b"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          b"(KHTML, like Gecko) Chrome/141.0 Safari/537.36")

    def send(host, sid, referer=""):
        hdrs = [(b"host", host.encode()), (b"user-agent", ua)]
        if referer:
            hdrs.append((b"referer", referer.encode()))
        req = Request({"type": "http", "http_version": "1.1", "method": "POST",
                       "path": "/api/analytics/track", "query_string": b"",
                       "headers": hdrs, "client": ("203.0.113.9", 51234),
                       "scheme": "https", "server": ("gigsfill.com", 443),
                       "app": None})
        ev = analytics.TrackEventRequest(event_type="page_view", session_id=sid,
                                         event_data={"page": "signup"})
        asyncio.run(analytics.track_event(ev, req, user=None))
        return conn.execute(
            "SELECT is_bot FROM public_activity WHERE session_id = ?",
            (sid,)).fetchone()["is_bot"]

    # Real traffic is untouched — the expensive half of this guarantee.
    assert send("gigsfill.com", "a") == 0
    assert send("www.gigsfill.com", "b") == 0
    # A bare address, with or without a port, is never a person.
    assert send("64.23.226.121", "c") == 1
    assert send("64.23.226.121:443", "d") == 1
    # And a beacon whose Host looks fine but whose page was on a bare IP.
    assert send("gigsfill.com", "e",
                "https://64.23.226.121/app/signup-new.html") == 1
