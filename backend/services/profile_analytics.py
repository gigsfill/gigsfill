"""Who looked at a venue's or an artist's page, and when.

2026-11-21, the owner: *"Venue Analytic tab, same with Artist Analytic tab,
let's make these bubbles do more, show more to the user. now they are
pretty useless. make this robust and fairly detailed...if a known artist or
venue is on their pages, tell them, etc...who is looking at them, etc..."*

They were useless for a concrete reason, not a cosmetic one. Both tabs were
built entirely on `gig_click` events -- 28 rows in the whole table -- while
the 710 `page_view` / `app_page_view` rows that actually carry a
`venue_id` or an `artist_id` went unread. So a venue with a hundred profile
views saw four zeros.

Three rules this module applies that the old queries did not:

**Bots and the droplet are not visitors.** `is_bot` is set at ingest from
two signals (a self-identifying user-agent, and a datacenter-owning
network), and the second one catches THIS SERVER -- headless checks run
from the droplet arrive from DigitalOcean and were counted as visitors from
Santa Clara, 30 of one morning's 50. `is_internal` marks an admin browsing
their own site. Every count here excludes both, or the number is fiction.

**A viewer is resolved with scalar subqueries, never a join.** One user
holds many entities on this platform, so `LEFT JOIN artists ON user_id`
multiplies every view row by however many acts that user owns: the first
draft of this reported 1,380 views of a page that had had a few dozen.

**Your own team is not an audience.** The venue's owner and everyone in
`entity_users` for it are filtered out, or the headline number is mostly
the venue looking at itself -- which is exactly what the raw data showed
(`brittney@wolfecanyontaphouse.com`, four views of her own venue).

A word on what this exposes, since it is a product decision and not only a
query: it tells one user that another *identified* user looked at their
page. That is the ordinary "who viewed your profile" of a two-sided
marketplace, and on this one it is the useful signal -- a venue scouting an
act, an act checking a room before asking. It is limited to accounts, names
the entity rather than the person, and never shows an address, a user agent
or a session.
"""
import logging
from datetime import date, timedelta

logger = logging.getLogger("gigsfill.profile_analytics")

# The events that mean "somebody looked at this page". `app_page_view` is
# an in-app arrival (a signed-in user on a GigsFill page), `page_view` a
# public one. `gig_click` stays separate: it is an action, not a view, and
# the venue tab reports it on its own.
VIEW_EVENTS = ("page_view", "app_page_view")

# Shared by every count. Written once because leaving it off any one query
# is how the old numbers came to include the server itself.
REAL_TRAFFIC = "COALESCE(is_bot, 0) = 0 AND COALESCE(is_internal, 0) = 0"


def _rows(cur, sql, params=()):
    """Rows as dicts, built from `cursor.description` rather than from the
    connection's row factory.

    `dict(row)` only works when the caller set `row_factory =
    sqlite3.Row`, which production does and a test connection does not --
    on a plain tuple it raises "dictionary update sequence element #0 has
    length 10; 2 is required". Reading the column names off the cursor
    makes this module work the same whoever opened the connection, which
    is what a service should do.
    """
    cur.execute(sql, params)
    cols = [c[0] for c in (cur.description or [])]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _one(cur, sql, params=()):
    cur.execute(sql, params)
    row = cur.fetchone()
    if row is None:
        return None
    # sqlite3.Row: bracket-index it, never .get (CLAUDE.md).
    return row[0]


def _team_user_ids(cur, kind, entity_id):
    """The owner plus everyone in `entity_users`. Their views are not an
    audience, and before they were filtered the headline number was mostly
    an account looking at itself."""
    table = "venues" if kind == "venue" else "artists"
    ids = set()
    owner = _one(cur, f"SELECT user_id FROM {table} WHERE id = ?", (entity_id,))
    if owner:
        ids.add(int(owner))
    for r in _rows(cur, "SELECT user_id FROM entity_users WHERE "
                        "entity_type = ? AND entity_id = ?", (kind, entity_id)):
        if r.get("user_id"):
            ids.add(int(r["user_id"]))
    return ids


def _viewer_identity(cur, user_id):
    """What this viewer IS, resolved one scalar at a time.

    Deliberately not a join: a user who owns three acts would otherwise
    multiply their own view count by three. An artist identity is preferred
    over a venue one only because an act looking at a room is the commoner
    direction; a user who holds both is labeled by whichever has a name.
    """
    art = _rows(cur, "SELECT id, name, city, state FROM artists "
                     "WHERE user_id = ? AND deleted_at IS NULL "
                     "ORDER BY id LIMIT 1", (user_id,))
    if art:
        a = art[0]
        return {"kind": "artist", "id": a["id"], "name": a["name"],
                "city": a.get("city"), "state": a.get("state")}
    ven = _rows(cur, "SELECT id, venue_name, city, state FROM venues "
                     "WHERE user_id = ? AND deleted_at IS NULL "
                     "ORDER BY id LIMIT 1", (user_id,))
    if ven:
        v = ven[0]
        return {"kind": "venue", "id": v["id"], "name": v["venue_name"],
                "city": v.get("city"), "state": v.get("state")}
    # A signed-in account with no entity yet -- someone mid-signup, most
    # often. Counted, never named: there is no name to show, and an email
    # address is not one.
    return {"kind": "account", "id": None, "name": None,
            "city": None, "state": None}


def _target_clause(kind):
    return "venue_id = ?" if kind == "venue" else "artist_id = ?"


def profile_analytics(conn, kind, entity_id, today=None):
    """The payload behind one Analytics tab. `kind` is 'venue' or 'artist'.

    `today` is injectable because every window here is relative to it, and
    CLAUDE.md is explicit that a test for anything date-shaped has to pass
    the date in rather than ask SQL for it -- three tests once failed only
    between 5pm and 1am Pacific.
    """
    cur = conn.cursor()
    tgt = _target_clause(kind)
    ev = ",".join("?" for _ in VIEW_EVENTS)
    d0 = today or date.today()

    def _since(days):
        return (d0 - timedelta(days=days)).isoformat()

    base = (f"FROM public_activity WHERE {tgt} AND event_type IN ({ev}) "
            f"AND {REAL_TRAFFIC}")
    p = (entity_id,) + VIEW_EVENTS

    out = {"kind": kind, "entity_id": int(entity_id), "as_of": d0.isoformat()}

    # ── the headline numbers ────────────────────────────────────────────
    out["views_total"] = _one(cur, f"SELECT COUNT(*) {base}", p) or 0
    out["viewers_total"] = _one(
        cur, f"SELECT COUNT(DISTINCT ip_hash) {base}", p) or 0
    for label, days in (("7d", 7), ("30d", 30), ("90d", 90)):
        out[f"views_{label}"] = _one(
            cur, f"SELECT COUNT(*) {base} AND date(created_at) >= ?",
            p + (_since(days),)) or 0
        out[f"viewers_{label}"] = _one(
            cur, f"SELECT COUNT(DISTINCT ip_hash) {base} "
                 f"AND date(created_at) >= ?", p + (_since(days),)) or 0

    # The previous week, so the 7-day figure can say which way it is going.
    # A bare count answers "how many"; nobody asks that without then asking
    # "more or fewer than before".
    out["views_prev_7d"] = _one(
        cur, f"SELECT COUNT(*) {base} AND date(created_at) >= ? "
             f"AND date(created_at) < ?",
        p + (_since(14), _since(7))) or 0
    prev = out["views_prev_7d"]
    out["trend_pct"] = (
        None if not prev else round((out["views_7d"] - prev) * 100.0 / prev))

    # ── the shape of the last 30 days ───────────────────────────────────
    # One row per day INCLUDING the quiet ones: a sparkline built from
    # only the days that had traffic draws a flat line and lies about it.
    seen = {r["d"]: r["n"] for r in _rows(
        cur, f"SELECT date(created_at) AS d, COUNT(*) AS n {base} "
             f"AND date(created_at) >= ? GROUP BY date(created_at)",
        p + (_since(29),))}
    out["views_by_day"] = [
        {"date": (d0 - timedelta(days=i)).isoformat(),
         "views": seen.get((d0 - timedelta(days=i)).isoformat(), 0)}
        for i in range(29, -1, -1)]

    # ── who ─────────────────────────────────────────────────────────────
    team = _team_user_ids(cur, kind, entity_id)
    rows = _rows(
        cur, f"SELECT user_id, COUNT(*) AS views, "
             f"       MAX(created_at) AS last_seen, "
             f"       MIN(created_at) AS first_seen {base} "
             f"AND user_id IS NOT NULL AND date(created_at) >= ? "
             f"GROUP BY user_id ORDER BY views DESC",
        p + (_since(90),))
    known = []
    for r in rows:
        uid = int(r["user_id"])
        if uid in team:
            continue
        who = _viewer_identity(cur, uid)
        if not who["name"]:
            continue          # an account with nothing to name yet
        known.append({**who, "views": r["views"],
                      "last_seen": r["last_seen"],
                      "first_seen": r["first_seen"]})
    out["known_viewers"] = known[:25]
    out["known_viewer_count"] = len(known)

    # How much of the audience is identified at all, so the list above can
    # be read in proportion. Most public traffic is signed out.
    out["signed_in_views_90d"] = _one(
        cur, f"SELECT COUNT(*) {base} AND user_id IS NOT NULL "
             f"AND date(created_at) >= ?", p + (_since(90),)) or 0
    out["anonymous_views_90d"] = _one(
        cur, f"SELECT COUNT(*) {base} AND user_id IS NULL "
             f"AND date(created_at) >= ?", p + (_since(90),)) or 0

    # A venue wants to know which of its PREFERRED artists have been
    # looking, and an artist which venues have. Flagged rather than
    # filtered, so the list stays whole.
    if kind == "venue":
        pref = {int(r["artist_id"]) for r in _rows(
            cur, "SELECT artist_id FROM preferred_artists "
                 "WHERE venue_id = ? AND status = 'approved'", (entity_id,))}
        for k in out["known_viewers"]:
            k["is_preferred"] = (k["kind"] == "artist" and k["id"] in pref)
    else:
        pref = {int(r["venue_id"]) for r in _rows(
            cur, "SELECT venue_id FROM preferred_artists "
                 "WHERE artist_id = ? AND status = 'approved'", (entity_id,))}
        for k in out["known_viewers"]:
            k["is_preferred"] = (k["kind"] == "venue" and k["id"] in pref)

    # ── where from ──────────────────────────────────────────────────────
    out["cities"] = _rows(
        cur, f"SELECT COALESCE(geo_city, city) AS city, "
             f"       COALESCE(geo_region, state) AS state, COUNT(*) AS views "
             f"{base} AND date(created_at) >= ? "
             f"AND COALESCE(geo_city, city) IS NOT NULL "
             f"GROUP BY 1, 2 ORDER BY views DESC LIMIT 10",
        p + (_since(90),))

    # Referrers, grouped to a host. The full URL is noise in a list and
    # occasionally carries a query string somebody did not mean to share.
    refs = _rows(
        cur, f"SELECT referrer, COUNT(*) AS views {base} "
             f"AND referrer IS NOT NULL AND referrer <> '' "
             f"AND date(created_at) >= ? GROUP BY referrer",
        p + (_since(90),))
    hosts = {}
    for r in refs:
        raw = str(r["referrer"] or "")
        host = raw.split("//", 1)[-1].split("/", 1)[0].lower()
        if not host:
            continue
        if host.startswith("www."):
            host = host[4:]
        label = "GigsFill" if "gigsfill" in host else host
        hosts[label] = hosts.get(label, 0) + r["views"]
    out["referrers"] = sorted(
        ({"source": k, "views": v} for k, v in hosts.items()),
        key=lambda x: -x["views"])[:10]

    return out
