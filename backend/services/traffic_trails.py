"""Turn raw `public_activity` rows into readable visitor trails.

The admin Analytics tab has always shown counts — "1,056 events, 200
sessions" — with no way to ask the obvious follow-up: *who were they and
what did they do?* This module answers that by grouping the rows into
visits and describing each event in a sentence, which is the whole point of
the drill-in: a number you can open.

**What it deliberately cannot show.** No name, no company, no IP address.
`public_activity` stores a salted truncated hash of the IP and nothing else
identifying, which is what keeps anonymous tracking out of personal-data
territory. A trail is "a browser in Thousand Oaks did these five things",
and that is the ceiling by design.

**Two different referrers, easy to confuse.** The `referrer` *column* is
filled server-side from the `Referer` header of the tracking POST, so it is
the page the event fired *on* — not where the visitor came from. The real
traffic source rides in `event_data.referrer`, set client-side from
`document.referrer` by `gf-track.js`. They are surfaced separately ("Page"
vs "Came from") because conflating them would invent traffic sources that
were never recorded.
"""

import json
import re

from backend.services import geoip as _geoip

# Internal pages people land on, named the way the founder thinks of them
# rather than the way the file is named.
PAGE_NAMES = {
    "homepage": "Homepage",
    "home": "Homepage",
    "public_gigs": "Gig search",
    "venue_profile": "Venue profile",
    "artist_profile": "Artist profile",
    "signup": "Signup",
    "contract_sign":  "Contract signing",
    "venue_interest": "Run a venue? (lead form)",
    "review":         "Leave a review",
    "support_ticket": "Support ticket",
    "legal":          "Terms & legal",
    "not_found":      "a page that does not exist",
    "reset_password": "Password reset",
    "invite_accept":  "a band invitation",
    # 2026-12-02. Lower case and indefinite like its neighbours: these
    # read inside a sentence about somebody's trail, so "a venue's
    # Preferred Artist invitation" fits where "Preferred Invite" would
    # not.
    "preferred_invite": "a venue's Preferred Artist invitation",
    "invite_declined":"a declined invitation",
    "showcase_rsvp":  "an artist's \"are you coming?\" page",
    "showcase_pitch_reply": "a venue answering an artist's pitch",
}

# Signed-in pages, keyed by the filename app-activity.js reports. Anything
# not listed is treated as a vanity profile URL (see the app_page_view
# branch), because that is what the unmapped values actually are.
APP_PAGE_NAMES = {
    "user-profile":      "their profile",
    "artist-book-gigs":  "the artist calendar",
    "artist-edit":       "their artist page editor",
    "artist-showcases":  "their showcases",
    "artist-profile":    "an artist profile",
    "venue-create-gigs": "the venue calendar",
    "venue-edit":        "their venue page editor",
    "venue-profile":     "a venue profile",
    "venue-discovery":   "venue discovery",
    "venue-email-center":"the Email Center",
    "notifications-all": "their notifications",
    "admin":             "the admin panel",
    # Not a page anyone chooses — auth.guard.js redirects here when an account
    # has not verified its email. Seeing it in a trail is the point: it is the
    # difference between "they looked around" and "they could not get in".
    "verify-email":      "the verify-your-email wall",
}

CLICK_TARGETS = {
    "trailer": "Played the trailer",
    "request_demo": "Clicked Request a demo",
    "for_venues": "Opened For Venues",
    "for_artists": "Opened For Artists",
    "sign_in": "Clicked Sign in",
    "create_account": "Clicked Create account",
}

# Only the shapes worth distinguishing. Version numbers are noise here —
# "Firefox / Windows" is the useful granularity for "is this a real person
# on a phone or me on my desktop?".
_BROWSERS = (
    ("Edg/", "Edge"), ("OPR/", "Opera"), ("Chrome/", "Chrome"),
    ("Firefox/", "Firefox"), ("Safari/", "Safari"),
)
_PLATFORMS = (
    ("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
    ("Macintosh", "Mac"), ("Windows", "Windows"),
    ("Linux", "Linux"), ("CrOS", "ChromeOS"),
)

_BOT_RE = re.compile(r"bot|crawl|spider|slurp|headless|curl|wget|python-requests|facebookexternalhit",
                     re.I)


def parse_data(raw):
    """`event_data` as a dict, whatever state it is in on the row."""
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        out = json.loads(raw)
        return out if isinstance(out, dict) else {}
    except (ValueError, TypeError):
        return {}


def device_label(user_agent):
    """'Firefox / Windows' — browser and platform, no version noise."""
    ua = user_agent or ""
    if not ua:
        return "Unknown"
    if _BOT_RE.search(ua):
        return "Bot / crawler"
    browser = next((name for token, name in _BROWSERS if token in ua), None)
    platform = next((name for token, name in _PLATFORMS if token in ua), None)
    # Chrome's UA contains "Safari/" too, so order matters above; iOS Chrome
    # identifies itself with CriOS and would otherwise read as Safari.
    if "CriOS/" in ua:
        browser = "Chrome"
    if not browser and not platform:
        return "Unknown"
    return " / ".join(p for p in (browser, platform) if p)


def is_bot(user_agent):
    return bool(_BOT_RE.search(user_agent or ""))


def short_url(url, max_len=60):
    """A URL trimmed to something that fits on one line of a trail."""
    u = strip_tracking((url or "").strip())
    if not u:
        return None
    u = re.sub(r"^https?://", "", u).rstrip("/").rstrip("?")
    u = re.sub(r"^www\.", "", u)
    try:
        from urllib.parse import unquote
        u = unquote(u)
    except Exception:
        pass
    return u if len(u) <= max_len else u[: max_len - 1] + "…"


def traffic_source(referrer):
    """Where a visitor came from, or None when the browser didn't say.

    Same-site referrers are dropped: a click from one GigsFill page to
    another is navigation, not acquisition, and showing it as a source makes
    internal traffic look like it arrived from somewhere.
    """
    r = (referrer or "").strip()
    if not r:
        return None
    host = re.sub(r"^https?://", "", r).split("/")[0].lower()
    host = re.sub(r"^www\.", "", host)
    if not host or host.endswith("gigsfill.com") or host in ("localhost", "127.0.0.1"):
        return None
    return short_url(r, 48)


def pretty_date(value):
    """'2026-10-31' → 'Oct 31, 2026'. Anything else is passed through."""
    v = str(value or "").strip()[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        return str(value or "") or None
    from datetime import date
    try:
        d = date.fromisoformat(v)
    except ValueError:
        return v
    return f"{d.strftime('%b')} {d.day}, {d.year}"


# Params that identify a click, not a page. They make a landing URL
# unreadable (Facebook's fbclid alone is ~90 characters) and say nothing a
# trail needs, so they are stripped for display and reported as a campaign.
_TRACKING_PARAMS = ("fbclid", "gclid", "msclkid", "ttclid", "igshid", "mc_eid",
                    "utm_source", "utm_medium", "utm_campaign", "utm_term",
                    "utm_content", "_ga", "ref_src", "ref_url")

_CLICK_ID_SOURCES = {
    "fbclid": "Facebook link",
    "igshid": "Instagram link",
    "gclid": "Google Ads link",
    "msclkid": "Bing Ads link",
    "ttclid": "TikTok link",
}


def _params(url):
    try:
        from urllib.parse import urlsplit, parse_qs
        return parse_qs(urlsplit(url or "").query)
    except Exception:
        return {}


def strip_tracking(url):
    """A URL with click-tracking params removed, for display."""
    u = (url or "").strip()
    if not u or "?" not in u:
        return u
    try:
        from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
        parts = urlsplit(u)
        kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                if k.lower() not in _TRACKING_PARAMS]
        return urlunsplit((parts.scheme, parts.netloc, parts.path,
                           urlencode(kept), ""))
    except Exception:
        return u


def campaign_label(url):
    """'Facebook link', or 'utm: spring-launch' — how this URL was shared.

    A click id is proof the visitor arrived through that platform's link
    wrapper, which the referrer alone doesn't always survive to tell you.
    """
    params = _params(url)
    for key, label in _CLICK_ID_SOURCES.items():
        if key in params:
            return label
    campaign = params.get("utm_campaign") or params.get("utm_source")
    if campaign and campaign[0]:
        return "utm: " + str(campaign[0])[:40]
    return None


def timezone_label(tz):
    """'America/Los_Angeles' → 'Los Angeles timezone'.

    The browser reports its own timezone, which costs nothing, needs no IP
    lookup and is never wrong about itself. It is a *region*, not a city —
    a visitor in Bakersfield and one in Seattle both report Los Angeles —
    so it is labelled as a timezone rather than dressed up as a location.
    """
    t = (tz or "").strip()
    if not t or "/" not in t:
        return None
    place = t.split("/")[-1].replace("_", " ")
    return f"{place} timezone"


def country_from_locale(lang):
    """'en-GB' → 'GB'. The browser's language tag often carries a region."""
    l = (lang or "").strip()
    m = re.search(r"^[A-Za-z]{2,3}[-_]([A-Za-z]{2})\b", l)
    return m.group(1).upper() if m else None


def device_class(screen_w, user_agent=None):
    """Phone / tablet / desktop — the user-agent first, the width after.

    Width alone was wrong about tablets: iPadOS Safari asks for the desktop
    site, so a real iPad reported 1024+ and came back labelled "desktop"
    while the device column beside it said iPad. When the user-agent names
    the hardware it is believed; width is only the fallback for the devices
    that don't say.

    An iPad in desktop mode identifies itself as a Macintosh and is
    genuinely indistinguishable from one here — it falls through to width
    and reads as a desktop, which is the best this can honestly do.
    """
    ua = user_agent or ""
    if re.search(r"iPhone|iPod", ua):
        return "phone"
    if "iPad" in ua:
        return "tablet"
    if "Android" in ua:
        # Android puts "Mobile" in the token only on phones; its absence is
        # the documented way to tell an Android tablet from a phone.
        return "phone" if "Mobile" in ua else "tablet"

    try:
        w = int(screen_w)
    except (TypeError, ValueError):
        return None
    if w <= 0:
        return None
    if w < 768:
        return "phone"
    if w < 1024:
        return "tablet"
    return "desktop"


def geo_place(row):
    """The approximate place derived from the address at ingest, if any.

    Kept separate from the `city`/`state` columns on purpose: those hold
    what a visitor typed into the gig search, which is a statement of
    intent and exactly right. This is a guess from an address block — good
    about the metro area, routinely wrong about the suburb — so the two
    must never collapse into one field that reads as equally certain.
    """
    return _geoip.place({
        "city": row.get("geo_city"),
        "region": row.get("geo_region"),
        "country": row.get("geo_country"),
        "country_code": row.get("geo_country_code"),
    })


def _city(row, data):
    city = (row.get("city") or data.get("city") or "").strip()
    state = (row.get("state") or data.get("state") or "").strip()
    if city and state:
        return f"{city.title()}, {state.upper()}"
    return city.title() or state.upper() or None


def describe(row):
    """One readable line for a single event.

    Returns (headline, detail). The headline says what happened; the detail
    carries the specifics worth reading — the filters that were applied, the
    gig that was clicked — and is None when there are none.
    """
    data = parse_data(row.get("event_data"))
    et = (row.get("event_type") or "").strip()

    if et == "page_view":
        # `/app/index.html?redirect=...` IS the sign-in screen: the guard
        # sends people there when they open an app URL without a session.
        # `index.html` reports itself as page=home, so these rows read
        # "Viewed Homepage" — which hid the single most useful fact about
        # the visit, that they were asked to log in and did not. Decided from
        # the referrer, so it also fixes every row already recorded.
        if (data.get("page") or "") == "home" and "redirect=" in (row.get("referrer") or ""):
            # `_params` wraps parse_qs, so each value is a list. The param is
            # already decoded by parse_qs — unquoting again would mangle a
            # path containing a literal %.
            wanted = (_params(row.get("referrer")).get("redirect") or [""])[0]
            # Strip the query first: the return URL keeps `?artist_id=11`,
            # which would miss every APP_PAGE_NAMES key and print the raw
            # filename instead of "the artist calendar".
            leaf = wanted.rsplit("/", 1)[-1].split("?")[0].split("#")[0] or None
            name = APP_PAGE_NAMES.get((leaf or "").replace(".html", ""), leaf)
            return ("Hit the sign-in screen",
                    f"was trying to reach {name}" if name else None)
        page = PAGE_NAMES.get(data.get("page") or "", None)
        if not page:
            page = PAGE_NAMES["public_gigs"] if data.get("has_city_param") else "Page view"
        bits = []
        if data.get("ref_code"):
            bits.append(f"affiliate ref {data['ref_code']}")
        where = _city(row, data)
        if where:
            bits.append(where)
        return f"Viewed {page}", " · ".join(bits) or None

    if et == "auth_bounce":
        # The event that was missing entirely. `app-activity.js` fires on
        # script execution and the guard decides afterwards, so a visit to a
        # page somebody could not open still recorded an `app_page_view` —
        # the trail said "Opened their profile" for a stranger who was bounced
        # straight to the login screen.
        where = APP_PAGE_NAMES.get(
            (data.get("from") or "").replace(".html", ""), None)
        target = {"login": "the sign-in screen",
                  "verify_email": "the verify-your-email wall"}.get(
                      data.get("to"), "a wall")
        # Why the guard gave up, and these are NOT interchangeable: only
        # `no_session` means the visitor was not logged in. Until
        # 2026-12-13 every failure reported that one, so a 502 during an
        # API restart and a phone losing signal both read here as "not
        # signed in" -- which is how a page of mostly-bot traffic came to
        # look like real people locked out of their accounts. An unmapped
        # reason renders as no clause at all, so a new value added to
        # `auth.guard.js` belongs here too.
        _why_raw = (data.get("why") or "")
        why = {"no_session": "not signed in",
               "network": "couldn't reach the server",
               "timeout": "session check timed out",
               "bad_payload": "server sent an unusable reply",
               "unverified": "email never verified"}.get(_why_raw)
        if why is None and _why_raw.startswith("server_"):
            # The session may have been perfectly good -- say so plainly
            # rather than letting it read as a sign-in failure.
            why = "server error (" + _why_raw[7:] + ")"
        head = f"Turned away to {target}"
        bits = [b for b in [f"tried {where}" if where else None, why] if b]
        return head, " · ".join(bits) or None

    if et == "city_search":
        where = _city(row, data) or "somewhere"
        src = data.get("source")
        how = {"url_param": "from a city link",
               "typed": "typed it in",
               "autocomplete": "picked from suggestions"}.get(src)
        return f"Searched {where}", how

    if et == "filter_apply":
        bits = []
        if data.get("mile_radius"):
            bits.append(f"{data['mile_radius']} mi")
        types = data.get("artist_types")
        if isinstance(types, list) and types:
            bits.append(", ".join(str(t) for t in types[:3])
                        + (f" +{len(types) - 3}" if len(types) > 3 else ""))
        fmts = data.get("band_formats")
        if isinstance(fmts, list) and 0 < len(fmts) < 4:
            bits.append(", ".join(str(f) for f in fmts))
        for key, lbl in (("artist_search", "artist"), ("venue_search", "venue")):
            if data.get(key):
                bits.append(f'{lbl} "{data[key]}"')
        n = data.get("results_count")
        # Zero results is the single most actionable row in this whole table:
        # someone looked for live music in a city and GigsFill had none.
        tail = f"{n} result{'' if n == 1 else 's'}" if n is not None else None
        return "Filtered the search", " · ".join(bits + ([tail] if tail else [])) or None

    if et == "gig_click":
        venue = data.get("venue_name") or "a gig"
        bits = []
        if data.get("gig_date"):
            bits.append(pretty_date(data["gig_date"]))
        if data.get("artist_type"):
            bits.append(str(data["artist_type"]))
        if data.get("gig_status"):
            bits.append(str(data["gig_status"]))
        if data.get("is_external"):
            bits.append("self-reported date")
        return f"Opened {venue}", " · ".join(bits) or None

    if et == "home_click":
        target = data.get("target") or ""
        return CLICK_TARGETS.get(target, f"Clicked {target or 'something'}"), None

    if et == "empty_results":
        where = _city(row, data)
        radius = data.get("mile_radius")
        return (f"Found nothing in {where}" if where else "Found nothing matching"), \
               (f"within {radius} miles" if radius else None)

    if et == "empty_results_click":
        target = data.get("target")
        return ("Clicked through from an empty search",
                {"venue": "to list a venue", "artist": "as an artist"}.get(target))

    if et.startswith("trailer_"):
        # Where someone stopped watching is the useful part, so each
        # milestone reads as a point reached rather than a bare event name.
        stage = et[len("trailer_"):]
        label = {
            "play": "Started the trailer",
            "progress_25": "Watched a quarter of the trailer",
            "progress_50": "Watched half the trailer",
            "progress_75": "Watched three quarters of the trailer",
            "finished": "Finished the trailer",
        }.get(stage, "Trailer " + stage.replace("_", " "))
        secs = data.get("seconds")
        return label, (f"{int(secs)}s in" if isinstance(secs, (int, float)) else None)

    if et == "home_scroll":
        depth = str(data.get("depth") or "").replace("pct", "%")
        return "Scrolled the homepage", depth or None

    if et == "contract_action":
        act = str(data.get("action") or "")
        return {"artist_sign":      "Signed a contract",
                "venue_countersign":"Countersigned a contract"}.get(act, "Acted on a contract"), None

    if et == "venue_lead_submit":
        return "Submitted the venue interest form", None

    if et == "signup_role":
        role = str(data.get("role") or "").strip()
        return (f"Chose to sign up as {'an artist' if role == 'artist' else 'a venue'}"
                if role in ("artist", "venue") else "Picked a signup role"), None

    if et == "signup_step":
        frm = data.get("from_step")
        role = data.get("role")
        return (f"Moved on from signup step {frm}" if frm else "Moved through signup"), \
               (f"as {role}" if role else None)

    if et in ("venue_search", "artist_search"):
        term = data.get("query") or data.get("term") or data.get(et)
        label = "venue" if et == "venue_search" else "artist"
        return f"Searched for a {label}", (f'"{term}"' if term else None)

    # ── Signed-in app activity ───────────────────────────────────────────
    #
    # These come from app-activity.js and used to fall through to the generic
    # branch below, printing "App page view — page=user-profile". The page
    # name is the whole point of the row, so it is spelled out. A vanity slug
    # (app-activity.js derives `page` from the path, so gigsfill.com/fridayspast
    # arrives as "fridayspast") is not in the map and reads as a public
    # profile rather than as a mystery. 2026-10-21.
    if et == "app_page_view":
        page = str(data.get("page") or "")
        name = APP_PAGE_NAMES.get(page)
        if not name:
            # Anything unmapped is a vanity URL, i.e. somebody's public page.
            name = f"the {page} page" if page else "a page"
        tab = data.get("tab")
        return f"Opened {name}", (f"{tab} tab" if tab else None)

    if et == "app_tab":
        tab = str(data.get("tab") or "").strip()
        # The counts in a tab label ("My Artists (2)") are live UI state, not
        # part of the name, and they make the same tab look like three.
        tab = re.sub(r"\s*\(\d+\)\s*$", "", tab)
        return (f"Opened the {tab} tab" if tab else "Switched tabs"), None

    if et == "app_leave":
        secs = data.get("seconds")
        try:
            secs = int(float(secs))
        except (TypeError, ValueError):
            return "Left the page", None
        if secs < 60:
            spent = f"{secs}s"
        elif secs < 3600:
            spent = f"{secs // 60}m {secs % 60}s"
        else:
            spent = f"{secs // 3600}h {(secs % 3600) // 60}m"
        return "Left the page", f"after {spent}"

    # Unknown types still show up rather than vanishing — a tracking call
    # added later should appear in the trail before anyone remembers to
    # teach this function about it.
    pretty = et.replace("_", " ").strip().capitalize() or "Event"
    extra = ", ".join(f"{k}={v}" for k, v in list(data.items())[:3]) or None
    return pretty, extra


def _visitor_resolver(rows):
    """Stitch together IP hashes that a single session moved between.

    An IP hash is not a visitor. A forward proxy can answer two requests
    from one browsing session on two different addresses, and IPv6 privacy
    addresses rotate the same way. A session id appearing on two hashes
    proves they are one visitor, so the hashes are merged. Without this,
    one visit is reported as two — which is exactly how it looked in the
    Unique Visitors panel.
    """
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    seen = {}
    for row in rows:
        sess = (row.get("session_id") or "").strip()
        ip = (row.get("ip_hash") or "").strip()
        if not sess or not ip:
            continue
        if sess in seen:
            a, b = find(seen[sess]), find(ip)
            if a != b:
                parent[a] = b
        else:
            seen[sess] = ip
            find(ip)
    return find


def build_trails(rows, group_key="session_id", identify=None):
    """Group event rows into visits, newest visit first.

    `rows` must be ordered oldest-first so each trail reads top-to-bottom in
    the order it happened. Rows with no key of their own are grouped by
    their IP hash instead of being dropped — a visit from a browser with
    storage blocked still happened.

    `identify`, when given, is called once per finished trail and returns the
    account behind it (or None). It lives in the caller because naming a
    visitor needs the database and this module is deliberately pure — every
    other function here turns one row into display text and is testable with
    a dict. The trail carries the raw signals (`user_ids`, `ip_hashes`,
    timestamps) and the caller decides what they are worth.
    """
    resolve = _visitor_resolver(rows) if group_key == "ip_hash" else None

    groups = {}
    order = []
    for row in rows:
        key = (row.get(group_key) or "").strip() or f"ip:{row.get('ip_hash') or 'unknown'}"
        if resolve is not None and (row.get("ip_hash") or "").strip():
            key = resolve((row.get("ip_hash") or "").strip())
        g = groups.get(key)
        if g is None:
            g = groups[key] = {
                "key": key,
                "session_id": row.get("session_id") or None,
                "ip_hash": row.get("ip_hash") or None,
                "started_at": row.get("created_at"),
                "last_at": row.get("created_at"),
                "device": device_label(row.get("user_agent")),
                "is_bot": is_bot(row.get("user_agent")),
                "location": None,
                "came_from": None,
                "landed_on": None,
                "campaign": None,
                "device_class": None,
                "timezone": None,
                "locale_country": None,
                "geo_place": None,
                "network": None,
                "sessions": set(),
                # Identity signals, kept as sets because one trail can span
                # more than one of each: a merged visitor moved between two
                # IP hashes, and a shared browser can sign in as two accounts.
                "user_ids": set(),
                "ip_hashes": set(),
                "events": [],
            }
            order.append(key)

        data = parse_data(row.get("event_data"))
        headline, detail = describe(row)
        g["events"].append({
            "at": row.get("created_at"),
            "event_type": row.get("event_type"),
            "headline": headline,
            "detail": detail,
        })
        g["last_at"] = row.get("created_at")

        # Location and source come from the first row that actually has one:
        # a page_view often has neither, and the city_search right after it
        # is what names the town.
        if not g["location"]:
            g["location"] = _city(row, data)
        if not g["came_from"]:
            g["came_from"] = traffic_source(data.get("referrer"))
        if not g["landed_on"]:
            g["landed_on"] = short_url(row.get("referrer"))
        if not g["campaign"]:
            g["campaign"] = campaign_label(row.get("referrer"))
        if not g["device_class"]:
            g["device_class"] = device_class(data.get("screen_w"), row.get("user_agent"))
        if not g["timezone"]:
            g["timezone"] = timezone_label(data.get("tz"))
        if not g["locale_country"]:
            g["locale_country"] = country_from_locale(data.get("lang"))
        if not g["geo_place"]:
            g["geo_place"] = geo_place(row)
        if not g["network"]:
            g["network"] = (row.get("net_org") or "").strip() or None
        # A user-agent is a claim; a network is a fact. Facebook's forward
        # proxy sends an ordinary Chrome UA and would otherwise be counted
        # as a visitor.
        if row.get("net_org") and _geoip.is_datacenter(row["net_org"]):
            g["is_bot"] = True
        if row.get("session_id"):
            g["sessions"].add(row["session_id"])
        if row.get("user_id"):
            g["user_ids"].add(int(row["user_id"]))
        if row.get("ip_hash"):
            g["ip_hashes"].add(row["ip_hash"])

    out = [groups[k] for k in order]
    for g in out:
        g["event_count"] = len(g["events"])
        # A visitor who came back is a different signal from one who didn't.
        g["session_count"] = len(g["sessions"])
        del g["sessions"]
        g["user_ids"] = sorted(g["user_ids"])
        g["ip_hashes"] = sorted(g["ip_hashes"])
        # Always present, so the UI never has to test for the key — a trail
        # nobody can name carries None rather than a missing field.
        g["visitor"] = identify(g) if identify else None
    out.sort(key=lambda g: g["last_at"] or "", reverse=True)
    return out
