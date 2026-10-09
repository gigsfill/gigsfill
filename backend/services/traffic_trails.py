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

# Internal pages people land on, named the way the founder thinks of them
# rather than the way the file is named.
PAGE_NAMES = {
    "homepage": "Homepage",
    "home": "Homepage",
    "public_gigs": "Gig search",
    "venue_profile": "Venue profile",
    "artist_profile": "Artist profile",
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
    u = (url or "").strip()
    if not u:
        return None
    u = re.sub(r"^https?://", "", u).rstrip("/")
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

    if et == "home_scroll":
        depth = str(data.get("depth") or "").replace("pct", "%")
        return "Scrolled the homepage", depth or None

    if et in ("venue_search", "artist_search"):
        term = data.get("query") or data.get("term") or data.get(et)
        label = "venue" if et == "venue_search" else "artist"
        return f"Searched for a {label}", (f'"{term}"' if term else None)

    # Unknown types still show up rather than vanishing — a tracking call
    # added later should appear in the trail before anyone remembers to
    # teach this function about it.
    pretty = et.replace("_", " ").strip().capitalize() or "Event"
    extra = ", ".join(f"{k}={v}" for k, v in list(data.items())[:3]) or None
    return pretty, extra


def build_trails(rows, group_key="session_id"):
    """Group event rows into visits, newest visit first.

    `rows` must be ordered oldest-first so each trail reads top-to-bottom in
    the order it happened. Rows with no key of their own are grouped by
    their IP hash instead of being dropped — a visit from a browser with
    storage blocked still happened.
    """
    groups = {}
    order = []
    for row in rows:
        key = (row.get(group_key) or "").strip() or f"ip:{row.get('ip_hash') or 'unknown'}"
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

    out = [groups[k] for k in order]
    for g in out:
        g["event_count"] = len(g["events"])
    out.sort(key=lambda g: g["last_at"] or "", reverse=True)
    return out
