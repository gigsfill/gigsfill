"""
Analytics routes for tracking public user activity
"""

from fastapi import APIRouter, Request, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional
import sqlite3
from backend.db import get_db_connection as _analytics_conn, get_db
from backend.routes.admin import check_admin
from backend.routes.auth import get_current_user, get_optional_user
from backend.utils import to_admin_bool
from backend.rate_limiter import limiter
from backend.services import traffic_trails, geoip
from sqlalchemy import text as _sql_text
import hashlib
import logging
import time as _t
import json
import os

# This module had no logger of its own: the two `logger.warning` calls
# added with the richer profile analytics would have raised NameError the
# first time a payload failed. `tests/test_no_undefined_names.py` caught
# it, which is exactly what that test is for.
logger = logging.getLogger("gigsfill.analytics")

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


def _require_entity_owner_or_admin(entity_type: str, entity_id: int, user) -> None:
    """Owner-or-team-member-or-admin gate for per-entity analytics endpoints.

    Jul 2026 audit fix: previously every /stats/* endpoint was open to any
    anonymous caller, letting competitors scrape per-venue click totals,
    visitor counts, and search patterns. This helper checks ownership on
    the entity row + entity_users membership + admin fallback.
    """
    from backend.utils import to_admin_bool
    if to_admin_bool(getattr(user, "is_admin", None)):
        return  # admin sees everything
    _sess = _analytics_conn()
    try:
        _sess.row_factory = sqlite3.Row
        _cur = _sess.cursor()
        table = "artists" if entity_type == "artist" else "venues"
        _cur.execute(
            f"SELECT user_id FROM {table} WHERE id = ? AND deleted_at IS NULL",
            (entity_id,)
        )
        row = _cur.fetchone()
        if not row:
            raise HTTPException(404, f"{entity_type} not found")
        if row["user_id"] == user.id:
            return
        _cur.execute(
            "SELECT 1 FROM entity_users WHERE entity_type = ? AND entity_id = ? AND user_id = ?",
            (entity_type, entity_id, user.id)
        )
        if _cur.fetchone():
            return
    finally:
        _sess.close()
    raise HTTPException(403, f"You don't have access to this {entity_type}'s analytics")

DATABASE_PATH = os.environ.get("DATABASE_PATH", "backend.db")

class TrackEventRequest(BaseModel):
    event_type: str  # 'city_search', 'venue_search', 'artist_search', 'gig_click', 'filter_apply', 'page_view'
    event_data: Optional[dict] = None
    city: Optional[str] = None
    state: Optional[str] = None
    venue_id: Optional[int] = None
    artist_id: Optional[int] = None
    gig_id: Optional[int] = None
    session_id: Optional[str] = None

def get_db():
    conn = _analytics_conn()
    conn.row_factory = sqlite3.Row
    return conn

def hash_ip(ip: str) -> str:
    """Hash IP address for privacy - can still count unique visitors"""
    if not ip:
        return None
    # Add a salt for extra privacy
    salted = f"gigsfill_salt_{ip}"
    return hashlib.sha256(salted.encode()).hexdigest()[:16]

def _is_bare_ip(host):
    """True when `host` is a literal IPv4/IPv6 address rather than a name."""
    h = (host or "").strip().strip("[]")
    if not h:
        return False
    try:
        import ipaddress
        ipaddress.ip_address(h)
        return True
    except ValueError:
        return False


def _referrer_host(url):
    try:
        from urllib.parse import urlsplit
        return (urlsplit(url or "").hostname or "")
    except Exception:
        return ""


@router.post("/track")
@limiter.limit("30/minute")
async def track_event(event: TrackEventRequest, request: Request,
                      user=Depends(get_optional_user)):
    """
    Track a public user activity event.
    No authentication required - this is for anonymous tracking.
    Rate-limited (Jul 1 2026 audit fix): 30/min per IP prevents an
    anonymous attacker from bloating the analytics table by looping
    POSTs (each write inserts one row).
    """
    try:
        conn = get_db()
        cursor = conn.cursor()
        
        # Get request metadata
        ip = request.client.host if request.client else None
        ip_hash = hash_ip(ip)
        # Resolve the address to a coarse place and network NOW, while we
        # still have it, then let it fall out of scope. Nothing below writes
        # `ip` anywhere — only `ip_hash` and these derived values — so the
        # table still holds no reversible address. Doing it later is not an
        # option: the stored hash is one-way by design.
        geo = geoip.lookup(ip)
        # An admin browsing his own site is not traffic. The row is kept,
        # because "did my change work" is a real question, but marked so it
        # stays out of every count by default.
        is_internal = 1 if to_admin_bool(getattr(user, "is_admin", None)) else 0

        # In-app events (`app_*`) are recorded for EVERY account.
        #
        # They started demo-only, to answer whether a prospect had opened the
        # mockup built for them. Widened the same day by decision -- "turn it
        # all on, I want to know what people are doing" -- so the same page
        # arrivals and tab switches are kept for real venues and artists.
        #
        # What that means in practice, stated here because this is where the
        # decision lives: the table keeps which tabs an account opened and
        # when, against a one-way hash of their address. It holds no form
        # contents and no keystrokes -- app-activity.js sends neither. An
        # admin's own browsing is still flagged `is_internal` below and stays
        # out of the counts by default. 2026-10-15.
        user_agent = request.headers.get("user-agent", "")[:500]  # Limit length
        referrer = request.headers.get("referer", "")[:500]
        
        # Convert event_data dict to JSON string
        event_data_json = json.dumps(event.event_data) if event.event_data else None
        
        # Crawler or datacenter, decided here so every later query can filter
        # on one column instead of re-deriving it. Two independent signals:
        # a self-identifying bot user-agent, and an owning network that is a
        # datacenter -- which is the only thing that catches a crawler sending
        # an ordinary browser string, as a Facebook proxy did on 2026-10-09.
        #
        # The second signal also catches THIS SERVER: headless browser checks
        # run from the droplet arrive from DigitalOcean and were being counted
        # as visitors from Santa Clara -- 30 of one morning's 50. 2026-10-20.
        is_bot = 1 if (traffic_trails.is_bot(user_agent) or geoip.is_datacenter(geo.get("org"))) else 0

        # Third signal: the visit came in on a bare IP address rather than a
        # hostname. Nobody types 64.23.226.121 into a browser — reaching the
        # droplet that way means it was found by scanning the address space,
        # not by following a link to gigsfill.com.
        #
        # This is what the other two signals miss. On 2026-10-28 a "visitor
        # from Marseille" walked the signup form from step 1 to step 2 and
        # stopped, looking exactly like an abandoned signup worth chasing. Its
        # Referer was `https://64.23.226.121/app/signup-new.html` — the raw
        # address — and the page before it was `http://151.241.154.238:878/`.
        # The owning network (a hosting provider) was not in the datacenter
        # list and the user-agent was an ordinary Chrome string, so neither
        # existing check fired, and the funnel gained a fake abandonment.
        #
        # Checked on the Host header first, which nginx passes through, with
        # the Referer as a fallback for a beacon sent without one.
        if not is_bot:
            _host = (request.headers.get("host") or "").split(":")[0].strip()
            if not _host and referrer:
                try:
                    from urllib.parse import urlsplit
                    _host = (urlsplit(referrer).hostname or "").strip()
                except Exception:
                    _host = ""
            if _is_bare_ip(_host) or _is_bare_ip(_referrer_host(referrer)):
                is_bot = 1

        # Drop an identical event that arrives again within 5 seconds.
        #
        # 2026-10-26: one human visit was producing TWO page_view rows ~1s
        # apart. The cause is the service worker (sw-register.js): it serves a
        # cached copy, the network copy then arrives, and the main frame
        # navigates a second time — the browser reports one navigation entry
        # but two framenavigated events, so every top-level tracking call in
        # the document runs twice. Measured at 5% of all events, concentrated
        # on the profile page_views.
        #
        # Deduped HERE rather than in each tracker because there are three of
        # them (gf-track, gf-analytics, app-activity) and a client-side guard
        # cannot survive the second navigation anyway — it is a fresh document
        # with a fresh `window`. Keyed on the full payload, so two genuinely
        # different events (a scroll to 25% then 60%) are both kept, while a
        # repeated identical one is not. 5s is well inside the SW re-render
        # and well under any human repeat.
        if event.session_id:
            dupe = cursor.execute("""
                SELECT 1 FROM public_activity
                 WHERE session_id = ?
                   AND event_type = ?
                   AND IFNULL(event_data, '') = IFNULL(?, '')
                   AND created_at > datetime('now', '-5 seconds')
                 LIMIT 1
            """, (event.session_id, event.event_type, event_data_json)).fetchone()
            if dupe:
                conn.close()
                return {"status": "ok", "deduped": True}

        # The SELECT above loses a race between the two uvicorn workers when
        # both copies arrive in the same second — each reads before the other
        # commits. This key makes the DATABASE reject the second one: a UNIQUE
        # index over session|type|payload|5s-bucket, with INSERT OR IGNORE.
        # The two checks cover different cases, so both stay: the index cannot
        # catch a pair straddling a bucket boundary, the SELECT can.
        dedupe_key = None
        if event.session_id:
            bucket = int(_t.time()) // 5
            raw = f"{event.session_id}|{event.event_type}|{event_data_json or ''}|{bucket}"
            dedupe_key = hashlib.sha256(raw.encode()).hexdigest()[:32]

        cursor.execute("""
            INSERT OR IGNORE INTO public_activity 
            (event_type, event_data, city, state, venue_id, artist_id, gig_id, 
             ip_hash, user_agent, session_id, referrer, is_internal,
             geo_city, geo_region, geo_country, geo_country_code, net_org, is_bot,
             dedupe_key, user_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            event.event_type,
            event_data_json,
            event.city,
            event.state,
            event.venue_id,
            event.artist_id,
            event.gig_id,
            ip_hash,
            user_agent,
            event.session_id,
            referrer,
            is_internal,
            geo["city"],
            geo["region"],
            geo["country"],
            geo["country_code"],
            geo["org"],
            is_bot,
            dedupe_key,
            # The signed-in account, when there is one. Taken from the same
            # resolved session that decides `is_internal` above, so it costs
            # nothing extra and cannot disagree with it. NULL for anonymous
            # traffic, which is most page_views; every `app_*` event has one,
            # because those pages are behind the login.
            getattr(user, "id", None),
        ))
        
        conn.commit()
        conn.close()
        
        return {"status": "ok"}
    
    except Exception as e:
        # Don't fail the request if tracking fails
        return {"status": "error", "message": str(e)}

@router.get("/stats/cities")
async def get_city_stats(admin=Depends(check_admin)):
    """Get aggregated city search statistics (admin-only, Jul 2026 audit)."""
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute("""
        SELECT city, state, COUNT(*) as search_count,
               COUNT(DISTINCT ip_hash) as unique_visitors
        FROM public_activity
        WHERE COALESCE(is_internal, 0) = 0 AND event_type = 'city_search' AND city IS NOT NULL
        GROUP BY city, state
        ORDER BY search_count DESC
        LIMIT 50
    """)
    
    results = [dict(row) for row in cursor.fetchall()]
    conn.close()
    
    return results

@router.get("/stats/gigs")
async def get_gig_stats(admin=Depends(check_admin)):
    """Get aggregated gig click statistics (admin-only, Jul 2026 audit)."""
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute("""
        SELECT gig_id, venue_id, COUNT(*) as click_count,
               COUNT(DISTINCT ip_hash) as unique_visitors
        FROM public_activity
        WHERE event_type = 'gig_click' AND gig_id IS NOT NULL
        GROUP BY gig_id
        ORDER BY click_count DESC
        LIMIT 50
    """)
    
    results = [dict(row) for row in cursor.fetchall()]
    conn.close()
    
    return results

@router.get("/stats/summary")
async def get_summary_stats(admin=Depends(check_admin)):
    """Get overall activity summary (admin-only, Jul 2026 audit)."""
    conn = get_db()
    cursor = conn.cursor()
    
    # Total events by type
    cursor.execute("""
        SELECT event_type, COUNT(*) as count
        FROM public_activity
        WHERE COALESCE(is_internal, 0) = 0
        GROUP BY event_type
        ORDER BY count DESC
    """)
    events_by_type = {row['event_type']: row['count'] for row in cursor.fetchall()}
    
    # Unique visitors (by ip_hash)
    cursor.execute("""
        SELECT COUNT(DISTINCT ip_hash) as unique_visitors
        FROM public_activity
        WHERE ip_hash IS NOT NULL AND COALESCE(is_internal, 0) = 0
    """)
    unique_visitors = cursor.fetchone()['unique_visitors']
    
    # Activity last 24 hours
    cursor.execute("""
        SELECT COUNT(*) as count
        FROM public_activity
        WHERE created_at > datetime('now', '-1 day') AND COALESCE(is_internal, 0) = 0
    """)
    last_24h = cursor.fetchone()['count']
    
    # Activity last 7 days
    cursor.execute("""
        SELECT COUNT(*) as count
        FROM public_activity
        WHERE created_at > datetime('now', '-7 days') AND COALESCE(is_internal, 0) = 0
    """)
    last_7d = cursor.fetchone()['count']
    
    # Activity last 30 days
    cursor.execute("""
        SELECT COUNT(*) as count
        FROM public_activity
        WHERE created_at > datetime('now', '-30 days') AND COALESCE(is_internal, 0) = 0
    """)
    last_30d = cursor.fetchone()['count']
    
    # Top cities last 7 days
    cursor.execute("""
        SELECT city, state, COUNT(*) as searches
        FROM public_activity
        WHERE event_type = 'city_search' 
          AND city IS NOT NULL
          AND created_at > datetime('now', '-7 days')
        GROUP BY city, state
        ORDER BY searches DESC
        LIMIT 10
    """)
    top_cities = [dict(row) for row in cursor.fetchall()]
    
    # Top searched artist types
    cursor.execute("""
        SELECT json_extract(event_data, '$.artist_types') as artist_types, COUNT(*) as count
        FROM public_activity
        WHERE COALESCE(is_internal, 0) = 0 AND event_type = 'filter_apply' 
          AND event_data IS NOT NULL
          AND created_at > datetime('now', '-30 days')
        GROUP BY artist_types
        ORDER BY count DESC
        LIMIT 10
    """)
    top_artist_types = [dict(row) for row in cursor.fetchall()]
    
    # Recent activity (last 20 events)
    cursor.execute("""
        SELECT event_type, city, state, created_at,
               json_extract(event_data, '$.venue_name') as venue_name,
               json_extract(event_data, '$.artist_search') as artist_search
        FROM public_activity
        WHERE COALESCE(is_internal, 0) = 0
        ORDER BY created_at DESC
        LIMIT 20
    """)
    recent_activity = [dict(row) for row in cursor.fetchall()]
    
    conn.close()
    
    return {
        "events_by_type": events_by_type,
        "unique_visitors": unique_visitors,
        "activity_last_24h": last_24h,
        "activity_last_7d": last_7d,
        "activity_last_30d": last_30d,
        "top_cities_7d": top_cities,
        "top_artist_types": top_artist_types,
        "recent_activity": recent_activity
    }

@router.get("/stats/details")
async def get_detail_events(event_type: Optional[str] = None, period: Optional[str] = None,
                            admin=Depends(check_admin)):
    """Get detailed events filtered by type or time period (admin-only, Jul 2026 audit)."""
    conn = get_db()
    cursor = conn.cursor()
    
    conditions = []
    params = []
    
    if event_type:
        conditions.append("pa.event_type = ?")
        params.append(event_type)
    
    if period == '24h':
        conditions.append("pa.created_at > datetime('now', '-1 day')")
    elif period == '7d':
        conditions.append("pa.created_at > datetime('now', '-7 days')")
    elif period == '30d':
        conditions.append("pa.created_at > datetime('now', '-30 days')")
    
    where = "WHERE " + " AND ".join(conditions) if conditions else ""
    
    cursor.execute(f"""
        SELECT pa.id, pa.event_type, pa.city, pa.state, pa.created_at, pa.ip_hash, pa.session_id,
               json_extract(pa.event_data, '$.venue_name') as venue_name,
               json_extract(pa.event_data, '$.artist_search') as artist_search,
               json_extract(pa.event_data, '$.artist_types') as artist_types,
               pa.user_agent, pa.referrer,
               json_extract(pa.event_data, '$.page') as page_name,
               -- Every act on the gig, not `gigs.artist_id` (2026-11-18):
               -- that column is NULL on a gig booked slot by slot, so this
               -- drill-down labelled such events with no artist at all, and
               -- a multi-act gig with one of its acts. Slot list first,
               -- legacy column as the fallback -- same order as the admin
               -- Gigs list.
               COALESCE(
                   (SELECT GROUP_CONCAT(a2.name, ', ')
                      FROM gig_slots gs
                      JOIN artists a2 ON a2.id = gs.artist_id
                     WHERE gs.gig_id = g.id AND gs.status = 'booked'
                       AND gs.artist_id IS NOT NULL),
                   a.name
               ) as artist_name
        FROM public_activity pa
        LEFT JOIN gigs g ON g.id = pa.gig_id
        LEFT JOIN artists a ON a.id = g.artist_id
        {where}
        ORDER BY pa.created_at DESC
        LIMIT 500
    """, params)
    
    results = [dict(row) for row in cursor.fetchall()]
    conn.close()
    
    return results

@router.get("/stats/visitors")
async def get_visitor_details(admin=Depends(check_admin)):
    """Get unique visitor details with location info (admin-only, Jul 2026 audit)."""
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute("""
        SELECT ip_hash, 
               COUNT(*) as total_events,
               MIN(created_at) as first_seen,
               MAX(created_at) as last_seen,
               COUNT(DISTINCT event_type) as event_types,
               GROUP_CONCAT(DISTINCT event_type) as events,
               (SELECT pa2.city FROM public_activity pa2 WHERE pa2.ip_hash = public_activity.ip_hash AND pa2.city IS NOT NULL AND pa2.city != '' ORDER BY pa2.created_at DESC LIMIT 1) as city,
               (SELECT pa3.state FROM public_activity pa3 WHERE pa3.ip_hash = public_activity.ip_hash AND pa3.state IS NOT NULL AND pa3.state != '' ORDER BY pa3.created_at DESC LIMIT 1) as state
        FROM public_activity
        WHERE ip_hash IS NOT NULL
        GROUP BY ip_hash
        ORDER BY last_seen DESC
        LIMIT 200
    """)
    
    results = [dict(row) for row in cursor.fetchall()]
    conn.close()
    
    return results

def _visitor_identifier(cursor, rows):
    """Return a callable that names the account behind a finished trail.

    The trail panel used to describe a visit as a hashed address and a
    guessed metro — "~Frederick, OK · Charter · Safari / iPhone". That is
    unreadable when the visitor is a real signed-up artist reading his own
    page, which is the case worth knowing about. This resolves the account.

    Two signals, and the returned dict says which one was used, because they
    are not equally trustworthy:

    `signed_in` — a `public_activity.user_id`, written at ingest from the
      caller's own session cookie. This is the account, not a guess.

    `same_device` — no row carried a user_id (every row predates that
      column, or the visit was anonymous), but `login_events` holds a login
      from the same `ip_hash`. An address is not a person: a household, an
      office or a coffee shop shares one, so this can name the wrong member
      of the right building. It is still far better than a bare hash, and
      the UI labels it as a guess.

    Where two accounts logged in from one address — which happens on the
    founder's own, switching between his admin account and a demo venue —
    the latest login at or before the trail's last event wins. Picking
    arbitrarily would put a demo venue's name on his own browsing.
    """
    ids = set()
    ips = set()
    for row in rows:
        if row.get("user_id"):
            ids.add(int(row["user_id"]))
        if row.get("ip_hash"):
            ips.add(row["ip_hash"])

    # Logins from the addresses in this result set, newest first.
    logins = {}
    if ips:
        holes = ",".join("?" for _ in ips)
        cursor.execute(
            f"SELECT ip_hash, user_id, created_at FROM login_events "
            f"WHERE ip_hash IN ({holes}) ORDER BY created_at ASC",
            list(ips))
        for r in cursor.fetchall():
            logins.setdefault(r["ip_hash"], []).append(
                (r["created_at"], int(r["user_id"])))
            ids.add(int(r["user_id"]))

    people = {}
    if ids:
        holes = ",".join("?" for _ in ids)
        cursor.execute(
            f"SELECT id, first_name, last_name, email, is_admin "
            f"FROM users WHERE id IN ({holes})", list(ids))
        for r in cursor.fetchall():
            name = " ".join(
                x for x in [r["first_name"], r["last_name"]] if x).strip()
            people[int(r["id"])] = {
                "user_id": int(r["id"]),
                "name": name or None,
                "email": r["email"],
                "is_admin": to_admin_bool(r["is_admin"]),
            }

    def identify(trail):
        # An explicit user_id always wins. Two on one trail means a shared
        # browser signed in as both; show the one whose events came last,
        # which `user_ids` cannot tell us — so fall back to naming both.
        for uid in trail.get("user_ids") or []:
            who = people.get(uid)
            if who:
                out = dict(who, how="signed_in")
                others = [people[o]["name"] for o in trail["user_ids"]
                          if o != uid and o in people and people[o]["name"]]
                if others:
                    out["also"] = others
                return out

        # No account on any row: fall back to who logged in from this
        # address, nearest in time at or before the visit's last event.
        best = None
        for ip in trail.get("ip_hashes") or []:
            for at, uid in logins.get(ip, []):
                if uid not in people:
                    continue
                if trail.get("last_at") and at > trail["last_at"]:
                    continue
                if best is None or at > best[0]:
                    best = (at, uid)
        if best:
            return dict(people[best[1]], how="same_device", login_at=best[0])
        return None

    return identify


@router.get("/stats/trails")
async def get_traffic_trails(period: Optional[str] = None,
                             event_type: Optional[str] = None,
                             group_by: str = "session",
                             limit: int = 60,
                             include_bots: bool = False,
                             admin=Depends(check_admin)):
    """The click-through behind the Public Traffic numbers (admin-only).

    Each of the stat bubbles on the Analytics tab is a `COUNT(*)`; this is
    the same population opened up, grouped into visits with every event in
    the order it happened. `event_type` selects which *visits* qualify (the
    ones containing at least one such event) but never trims the trail —
    the interesting part of a gig click is what the visitor did before and
    after it.

    `group_by='visitor'` keys on the IP hash instead of the session so the
    Unique Visitors bubble opens to the same number of rows it reports; a
    visitor with three sessions is one row with all three sessions' events.
    """
    key_sql = ("COALESCE(NULLIF(ip_hash, ''), 'sess:' || COALESCE(session_id, 'unknown'))"
               if group_by == "visitor" else
               "COALESCE(NULLIF(session_id, ''), 'ip:' || COALESCE(ip_hash, 'unknown'))")

    windows = {"24h": "-1 day", "7d": "-7 days", "30d": "-30 days"}
    # The founder's own browsing is kept but never counted: one visitor row
    # held 315 of his own events and dominated the panel.
    where, params = ["COALESCE(is_internal, 0) = 0"], []
    if period in windows:
        where.append(f"created_at > datetime('now', '{windows[period]}')")
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""

    having_sql, having_params = "", []
    if event_type:
        having_sql = "HAVING SUM(CASE WHEN event_type = ? THEN 1 ELSE 0 END) > 0"
        having_params = [event_type]

    try:
        limit = max(1, min(int(limit), 300))
    except (TypeError, ValueError):
        limit = 60

    conn = get_db()
    cursor = conn.cursor()
    try:
        cursor.execute(f"""
            SELECT {key_sql} AS grp, MAX(created_at) AS last_at
            FROM public_activity
            {where_sql}
            GROUP BY grp
            {having_sql}
            ORDER BY last_at DESC
            LIMIT ?
        """, params + having_params + [limit])
        keys = [row["grp"] for row in cursor.fetchall()]

        # Total before the limit, so the panel can say "showing 60 of 212"
        # rather than implying 60 is all there ever was.
        cursor.execute(f"""
            SELECT COUNT(*) AS n FROM (
                SELECT {key_sql} AS grp
                FROM public_activity
                {where_sql}
                GROUP BY grp
                {having_sql}
            )
        """, params + having_params)
        total_groups = cursor.fetchone()["n"]

        rows = []
        if keys:
            holes = ",".join("?" for _ in keys)
            cursor.execute(f"""
                SELECT event_type, event_data, city, state, created_at,
                       ip_hash, session_id, user_agent, referrer, user_id,
                       geo_city, geo_region, geo_country, geo_country_code, net_org
                FROM public_activity
                {("WHERE " + " AND ".join(where + [f"{key_sql} IN ({holes})"]))}
                ORDER BY created_at ASC
            """, params + keys)
            rows = [dict(row) for row in cursor.fetchall()]
        # Built while the connection is still open, and only over the rows
        # actually being returned — two small lookups, not a join per event.
        identify = _visitor_identifier(cursor, rows)
    finally:
        conn.close()

    trails = traffic_trails.build_trails(
        rows, group_key="ip_hash" if group_by == "visitor" else "session_id",
        identify=identify)
    if not include_bots:
        # Crawlers inflate every number on the tab and answer none of the
        # questions behind it, but they are hidden rather than deleted so
        # the count can still be reconciled against the bubble.
        hidden = sum(1 for t in trails if t["is_bot"])
        trails = [t for t in trails if not t["is_bot"]]
    else:
        hidden = 0

    return {
        "group_by": group_by,
        "period": period or "all",
        "event_type": event_type,
        "total_groups": total_groups,
        "shown": len(trails),
        "bots_hidden": hidden,
        "trails": trails,
    }


@router.get("/stats/venue/{venue_id}")
async def get_venue_stats(venue_id: int, user=Depends(get_current_user)):
    """Get analytics for a specific venue. Jul 2026 audit: owner/team/admin only.
    Previously anonymous — competitors could scrape click stats."""
    _require_entity_owner_or_admin("venue", venue_id, user)
    conn = get_db()
    cursor = conn.cursor()
    
    # Total gig clicks for this venue
    cursor.execute("""
        SELECT COUNT(*) as total_clicks,
               COUNT(DISTINCT ip_hash) as unique_visitors
        FROM public_activity
        WHERE venue_id = ? AND event_type = 'gig_click'
    """, (venue_id,))
    row = cursor.fetchone()
    total_clicks = row['total_clicks']
    unique_visitors = row['unique_visitors']
    
    # Clicks last 7 days
    cursor.execute("""
        SELECT COUNT(*) as count
        FROM public_activity
        WHERE venue_id = ? AND event_type = 'gig_click'
          AND created_at > datetime('now', '-7 days')
    """, (venue_id,))
    clicks_7d = cursor.fetchone()['count']
    
    # Clicks last 30 days
    cursor.execute("""
        SELECT COUNT(*) as count
        FROM public_activity
        WHERE venue_id = ? AND event_type = 'gig_click'
          AND created_at > datetime('now', '-30 days')
    """, (venue_id,))
    clicks_30d = cursor.fetchone()['count']
    
    # Clicks by gig
    cursor.execute("""
        SELECT gig_id, 
               json_extract(event_data, '$.gig_date') as gig_date,
               json_extract(event_data, '$.gig_status') as gig_status,
               COUNT(*) as clicks,
               COUNT(DISTINCT ip_hash) as unique_clicks
        FROM public_activity
        WHERE venue_id = ? AND event_type = 'gig_click' AND gig_id IS NOT NULL
        GROUP BY gig_id
        ORDER BY clicks DESC
        LIMIT 20
    """, (venue_id,))
    clicks_by_gig = [dict(row) for row in cursor.fetchall()]
    
    # Cities where people searched and then clicked this venue's gigs
    cursor.execute("""
        SELECT city, state, COUNT(*) as count
        FROM public_activity
        WHERE venue_id = ? AND event_type = 'gig_click'
          AND city IS NOT NULL
        GROUP BY city, state
        ORDER BY count DESC
        LIMIT 10
    """, (venue_id,))
    visitor_cities = [dict(row) for row in cursor.fetchall()]
    
    # Recent clicks
    cursor.execute("""
        SELECT created_at, city, state,
               json_extract(event_data, '$.gig_date') as gig_date,
               json_extract(event_data, '$.gig_status') as gig_status
        FROM public_activity
        WHERE venue_id = ? AND event_type = 'gig_click'
        ORDER BY created_at DESC
        LIMIT 20
    """, (venue_id,))
    recent_clicks = [dict(row) for row in cursor.fetchall()]

    # A second handle for the richer payload below: the one above is closed
    # here, and `profile_analytics` opens its own cursor.
    conn.close()
    conn2 = get_db()

    out = {
        "total_clicks": total_clicks,
        "unique_visitors": unique_visitors,
        "clicks_last_7d": clicks_7d,
        "clicks_last_30d": clicks_30d,
        "clicks_by_gig": clicks_by_gig,
        "visitor_cities": visitor_cities,
        "recent_clicks": recent_clicks
    }
    # 2026-11-21, the owner: *"let's make these bubbles do more, show more
    # to the user. now they are pretty useless...who is looking at them"*
    #
    # Everything above counts `gig_click` ONLY -- 28 rows in the whole
    # table -- while the 710 page-view rows that carry a venue_id went
    # unread, so a venue with a hundred profile views saw four zeros. The
    # richer payload is merged in rather than replacing those keys: the old
    # ones are what the page reads until its JS is reloaded, and a deploy
    # is not atomic across a browser.
    #
    # Never fatal. An Analytics tab that fails to load is worse than one
    # showing the old four numbers.
    try:
        from backend.services.profile_analytics import profile_analytics
        out.update(profile_analytics(conn2, "venue", venue_id))
    except Exception as _e:
        logger.warning("profile analytics unavailable for venue %s: %s",
                       venue_id, _e)
    finally:
        try:
            conn2.close()
        except Exception:
            pass
    return out

@router.get("/stats/artist/{artist_id}")
async def get_artist_stats(artist_id: int, user=Depends(get_current_user)):
    """Get analytics for a specific artist. Jul 2026 audit: owner/team/admin only."""
    _require_entity_owner_or_admin("artist", artist_id, user)
    conn = get_db()
    cursor = conn.cursor()
    
    # Total gig clicks for booked gigs by this artist
    cursor.execute("""
        SELECT COUNT(*) as total_clicks,
               COUNT(DISTINCT ip_hash) as unique_visitors
        FROM public_activity
        WHERE artist_id = ? AND event_type = 'gig_click'
    """, (artist_id,))
    row = cursor.fetchone()
    total_clicks = row['total_clicks']
    unique_visitors = row['unique_visitors']
    
    # Clicks last 7 days
    cursor.execute("""
        SELECT COUNT(*) as count
        FROM public_activity
        WHERE artist_id = ? AND event_type = 'gig_click'
          AND created_at > datetime('now', '-7 days')
    """, (artist_id,))
    clicks_7d = cursor.fetchone()['count']
    
    # Clicks last 30 days
    cursor.execute("""
        SELECT COUNT(*) as count
        FROM public_activity
        WHERE artist_id = ? AND event_type = 'gig_click'
          AND created_at > datetime('now', '-30 days')
    """, (artist_id,))
    clicks_30d = cursor.fetchone()['count']
    
    # Clicks by gig
    cursor.execute("""
        SELECT gig_id,
               json_extract(event_data, '$.gig_date') as gig_date,
               json_extract(event_data, '$.venue_name') as venue_name,
               COUNT(*) as clicks,
               COUNT(DISTINCT ip_hash) as unique_clicks
        FROM public_activity
        WHERE artist_id = ? AND event_type = 'gig_click' AND gig_id IS NOT NULL
        GROUP BY gig_id
        ORDER BY clicks DESC
        LIMIT 20
    """, (artist_id,))
    clicks_by_gig = [dict(row) for row in cursor.fetchall()]
    
    # Cities where people are viewing this artist's booked gigs
    cursor.execute("""
        SELECT city, state, COUNT(*) as count
        FROM public_activity
        WHERE artist_id = ? AND event_type = 'gig_click'
          AND city IS NOT NULL
        GROUP BY city, state
        ORDER BY count DESC
        LIMIT 10
    """, (artist_id,))
    viewer_cities = [dict(row) for row in cursor.fetchall()]
    
    # Recent clicks
    cursor.execute("""
        SELECT created_at, city, state,
               json_extract(event_data, '$.gig_date') as gig_date,
               json_extract(event_data, '$.venue_name') as venue_name
        FROM public_activity
        WHERE artist_id = ? AND event_type = 'gig_click'
        ORDER BY created_at DESC
        LIMIT 20
    """, (artist_id,))
    recent_clicks = [dict(row) for row in cursor.fetchall()]

    conn.close()
    conn2 = get_db()

    out = {
        "total_clicks": total_clicks,
        "unique_visitors": unique_visitors,
        "clicks_last_7d": clicks_7d,
        "clicks_last_30d": clicks_30d,
        "clicks_by_gig": clicks_by_gig,
        "viewer_cities": viewer_cities,
        "recent_clicks": recent_clicks
    }
    # The artist side of the same change (see the venue endpoint above).
    # For an act the valuable half is which VENUES have been looking --
    # a room checking them out before asking is the signal worth having.
    try:
        from backend.services.profile_analytics import profile_analytics
        out.update(profile_analytics(conn2, "artist", artist_id))
    except Exception as _e:
        logger.warning("profile analytics unavailable for artist %s: %s",
                       artist_id, _e)
    finally:
        try:
            conn2.close()
        except Exception:
            pass
    return out


@router.get("/stats/admin-dashboard")
async def get_admin_dashboard_stats(admin=Depends(check_admin)):
    """Comprehensive admin analytics dashboard — all site activity in one call.

    Audit fix (May 2026): was unauthenticated. Anyone on the internet could
    pull total revenue, every signup email, recent bookings with names, top
    venues, top artists. Public BI + PII leak. Now gated via check_admin.
    """
    conn = get_db()
    c = conn.cursor()

    def q(sql, params=()):
        try:
            c.execute(sql, params)
            row = c.fetchone()
            return row[0] if row else 0
        except Exception:
            return 0

    def qa(sql, params=()):
        try:
            c.execute(sql, params)
            return [dict(r) for r in c.fetchall()]
        except Exception:
            return []

    # ── Platform totals ──────────────────────────────────────────────
    total_users      = q("SELECT COUNT(*) FROM users")
    total_artists    = q("SELECT COUNT(*) FROM artists")
    total_venues     = q("SELECT COUNT(*) FROM venues")
    total_gigs       = q("SELECT COUNT(*) FROM gigs")
    open_gigs        = q("SELECT COUNT(*) FROM gigs WHERE status='open' AND artist_id IS NULL")
    booked_gigs      = q("SELECT COUNT(*) FROM gigs WHERE status='booked' OR artist_id IS NOT NULL")
    cancelled_gigs   = q("SELECT COUNT(*) FROM gigs WHERE status IN ('cancelled','payment_cancelled')")
    try:
        import pytz as _an_pytz
        # This function runs on the module's RAW sqlite connection (`c`), and
        # the module imports `text as _sql_text`. The original line used the
        # SQLAlchemy idiom with neither name in scope, so it raised NameError,
        # was swallowed by the except below, and the platform timezone setting
        # was silently ignored in favour of the hardcoded default. 2026-10-26.
        _an_tz_row = c.execute(
            "SELECT setting_value FROM platform_settings WHERE setting_key='platform_timezone'"
        ).fetchone()
        _an_tz_str = (_an_tz_row[0] if _an_tz_row else None) or "America/Los_Angeles"
        _an_today = __import__('datetime').datetime.now(_an_pytz.timezone(_an_tz_str)).strftime("%Y-%m-%d")
    except Exception:
        _an_today = __import__('datetime').date.today().isoformat()
    past_gigs        = q(f"SELECT COUNT(*) FROM gigs WHERE date < '{_an_today}' AND (status='booked' OR artist_id IS NOT NULL)")
    upcoming_gigs    = q(f"SELECT COUNT(*) FROM gigs WHERE date >= '{_an_today}' AND (status='booked' OR artist_id IS NOT NULL)")

    # New this week / month
    new_users_7d     = q("SELECT COUNT(*) FROM users WHERE datetime(created_at,'localtime') > datetime('now','localtime','-7 days')")
    new_users_30d    = q("SELECT COUNT(*) FROM users WHERE datetime(created_at,'localtime') > datetime('now','localtime','-30 days')")
    new_artists_7d   = q("SELECT COUNT(*) FROM artists WHERE created_at > datetime('now','-7 days')")
    new_venues_7d    = q("SELECT COUNT(*) FROM venues WHERE created_at > datetime('now','-7 days')")
    new_gigs_7d      = q("SELECT COUNT(*) FROM gigs WHERE created_at > datetime('now','-7 days')")
    new_gigs_30d     = q("SELECT COUNT(*) FROM gigs WHERE created_at > datetime('now','-30 days')")
    bookings_7d      = q("SELECT COUNT(*) FROM gigs WHERE (status='booked' OR artist_id IS NOT NULL) AND created_at > datetime('now','-7 days')")
    bookings_30d     = q("SELECT COUNT(*) FROM gigs WHERE (status='booked' OR artist_id IS NOT NULL) AND created_at > datetime('now','-30 days')")

    # ── Revenue / Payments ───────────────────────────────────────────
    _pt = "AND COALESCE(transaction_type,'single') IN ('venue_charge','single')"  # parent rows only
    _cp = "AND COALESCE(transaction_type,'single') = 'artist_payout'"  # child rows for payouts
    total_revenue_cents      = q(f"SELECT COALESCE(SUM(venue_charge_cents),0) FROM transactions WHERE status IN ('paid','transferred','completed') {_pt}")
    total_payouts_cents      = q(f"SELECT COALESCE(SUM(artist_payout_cents),0) FROM transactions WHERE status IN ('paid','transferred','completed') {_cp}")
    total_commission_cents   = q(f"SELECT COALESCE(SUM(commission_cents),0) FROM transactions WHERE status IN ('paid','transferred','completed') {_pt}")
    pending_payments_cents   = q(f"SELECT COALESCE(SUM(venue_charge_cents),0) FROM transactions WHERE status IN ('pending','scheduled','charged') {_pt}")
    revenue_30d_cents        = q(f"SELECT COALESCE(SUM(venue_charge_cents),0) FROM transactions WHERE status IN ('paid','transferred','completed') AND created_at > datetime('now','-30 days') {_pt}")
    revenue_7d_cents         = q(f"SELECT COALESCE(SUM(venue_charge_cents),0) FROM transactions WHERE status IN ('paid','transferred','completed') AND created_at > datetime('now','-7 days') {_pt}")
    failed_payments          = q(f"SELECT COUNT(*) FROM transactions WHERE status IN ('failed','charge_failed') {_pt}")
    cancelled_payments       = q(f"SELECT COUNT(*) FROM transactions WHERE status IN ('cancelled','payment_cancelled') {_pt}")
    total_transactions       = q(f"SELECT COUNT(*) FROM transactions WHERE status IN ('paid','transferred','completed') {_pt}")

    # ── Contracts ────────────────────────────────────────────────────
    total_contracts          = q("SELECT COUNT(*) FROM gig_contracts")
    signed_contracts         = q("SELECT COUNT(*) FROM gig_contracts WHERE artist_signature_date IS NOT NULL AND venue_signature_date IS NOT NULL")
    pending_contracts        = q("SELECT COUNT(*) FROM gig_contracts WHERE artist_signature_date IS NOT NULL AND venue_signature_date IS NULL")

    # ── Support Tickets ──────────────────────────────────────────────
    open_tickets             = q("SELECT COUNT(*) FROM support_tickets WHERE status='open' OR status IS NULL")
    closed_tickets           = q("SELECT COUNT(*) FROM support_tickets WHERE status='closed'")
    tickets_7d               = q("SELECT COUNT(*) FROM support_tickets WHERE created_at > datetime('now','-7 days')")

    # ── Preferred Artists ────────────────────────────────────────────
    preferred_pairs          = q("SELECT COUNT(*) FROM preferred_artists WHERE status='approved'")
    pending_preferred        = q("SELECT COUNT(*) FROM preferred_artists WHERE status IN ('pending','scheduled','charged')")

    # ── Waitlist ─────────────────────────────────────────────────────
    active_waitlist          = q("SELECT COUNT(*) FROM gig_waitlist WHERE offer_declined=0 OR offer_declined IS NULL")

    # ── Public activity ──────────────────────────────────────────────
    # Crawlers and datacenter traffic are classified at ingest (see
    # track_event) and excluded from every public-traffic number here. The
    # server's own headless browser checks arrive from DigitalOcean and were
    # being counted as visitors. Internal (admin) browsing is NOT excluded
    # here -- these counters have always included it, and "did my change
    # register" is a real use of this panel. 2026-10-20.
    NOBOT = "COALESCE(is_bot, 0) = 0"

    unique_visitors          = q(f"SELECT COUNT(DISTINCT ip_hash) FROM public_activity WHERE ip_hash IS NOT NULL AND {NOBOT}")
    activity_24h             = q(f"SELECT COUNT(*) FROM public_activity WHERE {NOBOT} AND created_at > datetime('now','-1 day')")
    activity_7d              = q(f"SELECT COUNT(*) FROM public_activity WHERE {NOBOT} AND created_at > datetime('now','-7 days')")
    activity_30d             = q(f"SELECT COUNT(*) FROM public_activity WHERE {NOBOT} AND created_at > datetime('now','-30 days')")
    gig_clicks_total         = q(f"SELECT COUNT(*) FROM public_activity WHERE event_type='gig_click' AND {NOBOT}")
    gig_clicks_7d            = q(f"SELECT COUNT(*) FROM public_activity WHERE event_type='gig_click' AND {NOBOT} AND created_at > datetime('now','-7 days')")

    # ── Top lists ────────────────────────────────────────────────────
    # Jul 2026 refactor: dropped the legacy `gigs.artist_id` UNION leg —
    # it was counting single-slot bookings TWICE post-backfill (leg 1 hit
    # gigs.artist_id, leg 2 hit gig_slots.artist_id for the same booking).
    # Every booking now has a `gig_slots` row so the slot leg is
    # sufficient. Each booked slot = one commitment (a 3-slot gig with 2
    # booked artists = 2 bookings, not 1).
    top_venues_booked = qa("""
        SELECT v.venue_name, COUNT(*) as bookings
        FROM gig_slots gs
        JOIN gigs g ON g.id = gs.gig_id
        JOIN venues v ON v.id = g.venue_id
        WHERE gs.artist_id IS NOT NULL AND gs.status = 'booked'
        GROUP BY v.id ORDER BY bookings DESC LIMIT 8
    """)
    top_artists_booked = qa("""
        SELECT a.name, COUNT(*) as bookings
        FROM gig_slots gs
        JOIN artists a ON a.id = gs.artist_id
        WHERE gs.artist_id IS NOT NULL AND gs.status = 'booked'
        GROUP BY a.id ORDER BY bookings DESC LIMIT 8
    """)
    top_cities = qa("""
        SELECT city, state, COUNT(*) as searches
        FROM public_activity WHERE event_type='city_search' AND city IS NOT NULL
          AND COALESCE(is_bot, 0) = 0
          AND created_at > datetime('now','-30 days')
        GROUP BY city, state ORDER BY searches DESC LIMIT 8
    """)
    # Jul 2026 refactor: dropped legacy `gigs.artist_id` UNION leg (was
    # double-counting single-slot bookings post-backfill). One row per
    # booked slot. Orders by slot creation time — best-effort "recent",
    # same imprecision the original had. Pay column applies the venue's
    # per-artist pay override when status='approved' so admin sees what
    # the artist is actually being paid. CASE used for SQLite/PG parity.
    recent_bookings = qa("""
        SELECT g.id, g.date,
               CASE WHEN (COALESCE(pa.pay_dollars_override,0) + COALESCE(pa.pay_cents_override,0)/100.0) > COALESCE(gs.pay,0)
                    THEN (COALESCE(pa.pay_dollars_override,0) + COALESCE(pa.pay_cents_override,0)/100.0)
                    ELSE COALESCE(gs.pay,0)
               END as pay,
               a.name as artist_name, v.venue_name
        FROM gig_slots gs
        JOIN gigs g ON g.id = gs.gig_id
        JOIN artists a ON a.id = gs.artist_id
        JOIN venues v ON v.id = g.venue_id
        LEFT JOIN preferred_artists pa
            ON pa.venue_id = g.venue_id
           AND pa.artist_id = gs.artist_id
           AND pa.status = 'approved'
        WHERE gs.artist_id IS NOT NULL AND gs.status = 'booked'
        ORDER BY gs.created_at DESC LIMIT 10
    """)
    recent_signups = qa("""
        SELECT id, email, created_at,
               CASE WHEN EXISTS(SELECT 1 FROM artists WHERE user_id=users.id) THEN 'artist'
                    WHEN EXISTS(SELECT 1 FROM venues WHERE user_id=users.id) THEN 'venue'
                    ELSE 'user' END as role
        FROM users ORDER BY created_at DESC LIMIT 10
    """)
    events_by_type = qa("""
        SELECT event_type, COUNT(*) as count FROM public_activity
        WHERE COALESCE(is_bot, 0) = 0
        GROUP BY event_type ORDER BY count DESC
    """)

    # How long each of the truncated lists above actually is, so the card's
    # "view all" can name the real number instead of implying the eight or
    # ten rows it just drew are the whole story. 2026-10-15.
    bookings_total = q("""
        SELECT COUNT(*) FROM gig_slots
         WHERE artist_id IS NOT NULL AND status = 'booked'
    """)
    artists_booked_total = q("""
        SELECT COUNT(DISTINCT artist_id) FROM gig_slots
         WHERE artist_id IS NOT NULL AND status = 'booked'
    """)
    venues_booked_total = q("""
        SELECT COUNT(DISTINCT g.venue_id)
          FROM gig_slots gs JOIN gigs g ON g.id = gs.gig_id
         WHERE gs.artist_id IS NOT NULL AND gs.status = 'booked'
    """)
    cities_searched_total = q("""
        SELECT COUNT(*) FROM (
            SELECT 1 FROM public_activity
             WHERE event_type = 'city_search' AND city IS NOT NULL
               AND created_at > datetime('now','-30 days')
             GROUP BY city, state
        )
    """)
    gigs_by_status = qa("""
        SELECT COALESCE(status,'open') as status, COUNT(*) as count
        FROM gigs GROUP BY status ORDER BY count DESC
    """)
    revenue_by_month = qa("""
        SELECT strftime('%Y-%m', datetime(created_at,'localtime')) as month,
               ROUND(SUM(venue_charge_cents)/100.0,2) as total
        FROM transactions WHERE status IN ('paid','transferred','completed')
          AND COALESCE(transaction_type,'single') IN ('venue_charge','single')
          AND created_at > datetime('now','-12 months')
        GROUP BY month ORDER BY month ASC
    """)

    conn.close()

    return {
        # Totals
        "total_users": total_users, "total_artists": total_artists,
        "total_venues": total_venues, "total_gigs": total_gigs,
        "open_gigs": open_gigs, "booked_gigs": booked_gigs,
        "cancelled_gigs": cancelled_gigs, "past_gigs": past_gigs,
        "upcoming_gigs": upcoming_gigs,
        # Growth
        "new_users_7d": new_users_7d, "new_users_30d": new_users_30d,
        "new_artists_7d": new_artists_7d, "new_venues_7d": new_venues_7d,
        "new_gigs_7d": new_gigs_7d, "new_gigs_30d": new_gigs_30d,
        "bookings_7d": bookings_7d, "bookings_30d": bookings_30d,
        # Revenue (in dollars)
        "total_revenue": round(total_revenue_cents / 100, 2),
        "total_payouts": round(total_payouts_cents / 100, 2),
        "total_commission": round(total_commission_cents / 100, 2),
        "pending_payments": round(pending_payments_cents / 100, 2),
        "revenue_7d": round(revenue_7d_cents / 100, 2),
        "revenue_30d": round(revenue_30d_cents / 100, 2),
        "failed_payments": failed_payments, "cancelled_payments": cancelled_payments,
        "total_transactions": total_transactions,
        # Engagement
        "total_contracts": total_contracts, "signed_contracts": signed_contracts,
        "pending_contracts": pending_contracts,
        "open_tickets": open_tickets, "closed_tickets": closed_tickets,
        "tickets_7d": tickets_7d,
        "preferred_pairs": preferred_pairs, "pending_preferred": pending_preferred,
        "active_waitlist": active_waitlist,
        # Public traffic
        "unique_visitors": unique_visitors,
        "activity_24h": activity_24h, "activity_7d": activity_7d, "activity_30d": activity_30d,
        "gig_clicks_total": gig_clicks_total, "gig_clicks_7d": gig_clicks_7d,
        # Lists
        "top_venues_booked": top_venues_booked,
        "top_artists_booked": top_artists_booked,
        "top_cities": top_cities,
        "recent_bookings": recent_bookings,
        "recent_signups": recent_signups,
        "events_by_type": events_by_type,
        "bookings_total": bookings_total,
        "artists_booked_total": artists_booked_total,
        "venues_booked_total": venues_booked_total,
        "cities_searched_total": cities_searched_total,
        "gigs_by_status": gigs_by_status,
        "revenue_by_month": revenue_by_month,
    }


@router.get("/admin/app-activity")  # -> /api/analytics/admin/app-activity
def admin_app_activity(days: int = 14, limit: int = 100,
                       admin=Depends(check_admin)):
    """Who signed in, and what they opened once inside.

    Two sources, because neither answers it alone: `login_events` (every
    successful login, where `users.last_login` keeps only the latest) and the
    `app_*` rows in `public_activity` (page arrivals and tab switches).

    NOTE the raw connection and `?` placeholders. **This module defines its
    own `get_db()` at the top of the file** that returns a sqlite3 connection,
    shadowing the SQLAlchemy dependency of the same name imported two lines
    above it. Writing `db.execute(text(...))` here raises
    `TypeError: execute() argument 1 must be str, not TextClause` -- which it
    did, in production, after passing an in-process test that handed the
    function a real Session. Open the connection explicitly and close it.
    2026-10-15.
    """
    import json as _json
    days = max(1, min(int(days or 14), 365))
    # The cards show a preview; the popup asks for everything. One endpoint
    # rather than two, because the shapes are identical and a second one
    # would drift. 2026-10-15.
    limit = max(1, min(int(limit or 100), 5000))
    since = f"-{days} day"

    conn = _analytics_conn()
    try:
        cur = conn.cursor()

        logins = cur.execute("""
            SELECT le.created_at, le.user_id, le.email, le.user_agent,
                   COALESCE(u.first_name, '') AS first_name,
                   COALESCE(u.last_name, '')  AS last_name,
                   CASE WHEN LOWER(COALESCE(u.is_admin, 'false')) IN ('true', '1')
                        THEN 1 ELSE 0 END AS is_admin
              FROM login_events le LEFT JOIN users u ON u.id = le.user_id
             WHERE le.created_at > datetime('now', ?)
             ORDER BY le.created_at DESC LIMIT ?
        """, (since, limit)).fetchall()

        # One row per account per day. A venue owner who clicks six tabs is
        # one visit, and a flat event log buries that.
        sessions = cur.execute("""
            SELECT date(pa.created_at) AS day,
                   COALESCE(v.venue_name, a.name, '(no entity)') AS who,
                   pa.venue_id, pa.artist_id,
                   COUNT(*) AS events,
                   MIN(pa.created_at) AS first_seen,
                   MAX(pa.created_at) AS last_seen,
                   COALESCE(MAX(pa.is_internal), 0) AS is_internal
              FROM public_activity pa
              LEFT JOIN venues  v ON v.id = pa.venue_id
              LEFT JOIN artists a ON a.id = pa.artist_id
             WHERE pa.event_type LIKE 'app\\_%' ESCAPE '\\'
               AND pa.created_at > datetime('now', ?)
             GROUP BY date(pa.created_at), pa.venue_id, pa.artist_id
             ORDER BY MAX(pa.created_at) DESC LIMIT ?
        """, (since, limit)).fetchall()

        tabs = cur.execute("""
            SELECT event_data, COUNT(*) AS n
              FROM public_activity
             WHERE event_type = 'app_tab' AND created_at > datetime('now', ?)
               AND COALESCE(is_internal, 0) = 0
             GROUP BY event_data ORDER BY n DESC LIMIT ?
        """, (since, limit)).fetchall()
    finally:
        conn.close()

    def _tab(raw):
        try:
            return (_json.loads(raw or "{}") or {}).get("tab") or "(unnamed)"
        except Exception:
            return "(unnamed)"

    return {
        "days": days,
        "logins": [dict(r) for r in logins],
        "sessions": [dict(r) for r in sessions],
        "tabs": [{"tab": _tab(dict(r)["event_data"]), "n": dict(r)["n"]} for r in tabs],
    }


@router.get("/admin/top-lists")  # -> /api/analytics/admin/top-lists
def admin_top_lists(limit: int = 2000, admin=Depends(check_admin)):
    """The untruncated version of the dashboard's five top-list cards.

    The cards on /admin come from `get_admin_dashboard_stats`, where every
    one of these queries carries a `LIMIT 8` or `LIMIT 10`. That is right for
    a card and useless for a question like "has this venue booked anyone
    besides the two I know about". This endpoint runs the same queries with
    the limit lifted, and is called only when a "View all" popup opens, so
    the dashboard's own load stays the size it was.

    Each list keeps the *same definition* as its card -- one row per booked
    slot, the same 30-day window on city searches -- so the popup can never
    contradict the preview it was opened from. Extra columns are added
    (city/state, pay, booked-on, is_test) because the point is to make the
    data answerable, not just longer.

    NOTE the raw connection and `?` placeholders: this module shadows the
    SQLAlchemy `get_db` with its own sqlite3 one. See `admin_app_activity`.
    """
    limit = max(1, min(int(limit or 2000), 20000))

    conn = _analytics_conn()
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.cursor()

        def qa(sql, params=()):
            try:
                return [dict(r) for r in cur.execute(sql, params).fetchall()]
            except Exception:
                return []

        # One row per booked slot, matching the card's definition exactly
        # (a 3-slot gig with 2 artists is 2 bookings). `pay` applies the
        # venue's per-artist override the same way the card does.
        bookings = qa("""
            SELECT g.id AS gig_id, g.date,
                   CASE WHEN (COALESCE(pa.pay_dollars_override,0) + COALESCE(pa.pay_cents_override,0)/100.0)
                             > COALESCE(gs.pay,0)
                        THEN (COALESCE(pa.pay_dollars_override,0) + COALESCE(pa.pay_cents_override,0)/100.0)
                        ELSE COALESCE(gs.pay,0)
                   END AS pay,
                   a.name AS artist_name, v.venue_name,
                   v.city, v.state, gs.created_at AS booked_at,
                   COALESCE(v.is_test,0) AS is_test
              FROM gig_slots gs
              JOIN gigs   g ON g.id = gs.gig_id
              JOIN artists a ON a.id = gs.artist_id
              JOIN venues  v ON v.id = g.venue_id
              LEFT JOIN preferred_artists pa
                     ON pa.venue_id = g.venue_id
                    AND pa.artist_id = gs.artist_id
                    AND pa.status = 'approved'
             WHERE gs.artist_id IS NOT NULL AND gs.status = 'booked'
             ORDER BY gs.created_at DESC
             LIMIT ?
        """, (limit,))

        artists = qa("""
            SELECT a.name, a.city, a.state, COUNT(*) AS bookings,
                   MAX(g.date) AS last_gig, COALESCE(a.is_test,0) AS is_test
              FROM gig_slots gs
              JOIN artists a ON a.id = gs.artist_id
              JOIN gigs    g ON g.id = gs.gig_id
             WHERE gs.artist_id IS NOT NULL AND gs.status = 'booked'
             GROUP BY a.id ORDER BY bookings DESC, a.name ASC
             LIMIT ?
        """, (limit,))

        venues = qa("""
            SELECT v.venue_name, v.city, v.state, COUNT(*) AS bookings,
                   MAX(g.date) AS last_gig, COALESCE(v.is_test,0) AS is_test
              FROM gig_slots gs
              JOIN gigs   g ON g.id = gs.gig_id
              JOIN venues v ON v.id = g.venue_id
             WHERE gs.artist_id IS NOT NULL AND gs.status = 'booked'
             GROUP BY v.id ORDER BY bookings DESC, v.venue_name ASC
             LIMIT ?
        """, (limit,))

        # Same 30-day window as the card, so the counts agree with it.
        cities = qa("""
            SELECT city, state, COUNT(*) AS searches, MAX(created_at) AS last_search
              FROM public_activity
             WHERE event_type = 'city_search' AND city IS NOT NULL
               AND created_at > datetime('now','-30 days')
             GROUP BY city, state ORDER BY searches DESC, city ASC
             LIMIT ?
        """, (limit,))

        signups = qa("""
            SELECT id, email, created_at, last_login,
                   TRIM(COALESCE(first_name,'') || ' ' || COALESCE(last_name,'')) AS name,
                   COALESCE(email_verified,0) AS email_verified,
                   CASE WHEN EXISTS(SELECT 1 FROM artists WHERE user_id=users.id) THEN 'artist'
                        WHEN EXISTS(SELECT 1 FROM venues  WHERE user_id=users.id) THEN 'venue'
                        ELSE 'user' END AS role
              FROM users ORDER BY created_at DESC
             LIMIT ?
        """, (limit,))
    finally:
        conn.close()

    return {
        "bookings": bookings,
        "artists":  artists,
        "venues":   venues,
        "cities":   cities,
        "signups":  signups,
    }
