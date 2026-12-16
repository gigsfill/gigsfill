"""
Review deep-link tokens.
POST /api/review-link/generate  → creates a signed token (used by scheduler)
GET  /api/review-link?token=XYZ → validates token, returns data for the review page
POST /api/review-link/submit    → submits the review via token (no login needed)
"""
import secrets
import logging
from datetime import datetime, timedelta
from backend.utils import utcnow_naive
from backend.services.review_rating import (
    recompute_artist_rating_raw,
    recompute_venue_rating_raw,
)
from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import text
from backend.db import get_db, get_db_connection
from fastapi import Depends

router = APIRouter()
logger = logging.getLogger("gigsfill.review_links")

def _ensure_review_tokens_table():
    import sqlite3 as _sq3
    conn = get_db_connection()
    conn.row_factory = _sq3.Row
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS review_link_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                token TEXT UNIQUE NOT NULL,
                direction TEXT NOT NULL,   -- 'venue_rates_artist' or 'artist_rates_venue'
                gig_id INTEGER NOT NULL,
                venue_id INTEGER,
                artist_id INTEGER,
                user_id INTEGER,           -- user who should submit (for context)
                expires_at DATETIME NOT NULL,
                used_at DATETIME,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.commit()
    finally:
        conn.close()

_ensure_review_tokens_table()


def generate_review_token(direction: str, gig_id: int, venue_id: int,
                          artist_id: int, user_id: int, conn=None) -> str:
    """Create a 30-day token for a review email link.

    `conn` is the connection to write it on. Pass it whenever you have one:
    this function USED to open its own unconditionally, from the global
    `DB_PATH`, and that made it write somewhere other than where its caller
    was working. A helper handed a scratch or per-request connection still
    reached past it into the process's default database -- so calling
    `pending_venue_reviews(scratch_conn, ...)` minted live tokens in the
    PRODUCTION file (ten of them, 2026-11-18, cleaned up by id). A token is
    a credential; it has to land in the same database as the gig it names,
    or it is both useless there and valid somewhere nobody meant.

    Still opens its own when given nothing, for the endpoint path.
    """
    import sqlite3 as _sq3
    token = secrets.token_urlsafe(32)
    expires = (utcnow_naive() + timedelta(days=30)).isoformat()
    own = conn is None
    c = get_db_connection() if own else conn
    if own:
        c.row_factory = _sq3.Row
    try:
        c.execute("""
            INSERT INTO review_link_tokens
                (token, direction, gig_id, venue_id, artist_id, user_id, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (token, direction, gig_id, venue_id, artist_id, user_id, expires))
        # A cursor has no commit; scheduler.py passes one. See record_asked.
        getattr(c, "connection", c).commit()
    finally:
        if own:
            c.close()
    return token


# ── The ask itself, shared by every sender ────────────────────────────────
#
# 2026-11-18. The review request used to be its own email on its own clock:
# a sweep 12 hours after the gig ended, which for a 10pm show is 10am the
# next morning -- SEVEN HOURS BEFORE the venue is charged and the artists
# are paid (`payout_time`, default 17:00 the day after). So the platform
# asked "how was the show?" before it had taken the money for it, in an
# email of its own, and then sent the payment emails separately later.
#
# The settlement emails carry the ask now. The renderer and the
# "who still owes one" query live here, with the tokens, so the sweep and
# the two payment emails cannot drift into asking different things.

_BTN = ("display:inline-block;background-color:#8b5cf6;"
        "background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);"
        "border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;"
        "border-radius:6px;font-size:15px;font-weight:600;"
        "text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,"
        "'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;")


def rate_buttons_html(items, heading=None):
    """One "Rate <name>" button per (label, url), heading included.

    A two-act night gets two buttons on separate tokens -- it cannot be
    collapsed into one that rates whichever act a query returned first,
    which is what the old single-button email did.

    The heading is built INTO the returned block rather than wrapped around
    `{{review_buttons}}` in the template, because `_send_payout_email`
    substitutes with a plain `str.replace` and never runs the
    `{{#var}}...{{/var}}` conditional renderer -- a section tag there would
    reach the artist as literal text. An empty list returns the empty
    string, so a template that has nothing to ask renders nothing.
    """
    import html as _h

    rows = "".join(
        '<tr><td style="padding-bottom:12px;">'
        f'<a href="{_h.escape(url, quote=True)}" style="{_BTN}">'
        f'&#11088; Rate {_h.escape(label)}</a></td></tr>'
        for label, url in items
    )
    if not rows:
        return ""
    head = ""
    if heading:
        head = (f'<p style="margin:24px 0 12px 0;font-size:15px;line-height:1.6;'
                f'color:#4b5563;">{_h.escape(heading)}</p>')
    return (head + '<table role="presentation" cellspacing="0" cellpadding="0" '
            'border="0" style="margin-bottom:8px;">' + rows + '</table>')


def site_url(conn):
    """The base for a review link, from platform_settings rather than a
    hard-coded gigsfill.com -- staging and custom domains both exist."""
    try:
        row = conn.execute(
            "SELECT setting_value FROM platform_settings "
            "WHERE setting_key IN ('site_url', 'base_url') "
            "ORDER BY CASE setting_key WHEN 'site_url' THEN 0 ELSE 1 END LIMIT 1"
        ).fetchone()
        base = (str(row[0]) if row and row[0] else "").strip().rstrip("/")
        if not base or "127.0.0.1" in base or "localhost" in base:
            return "https://gigsfill.com"
        return base
    except Exception:
        return "https://gigsfill.com"


def platform_now(conn):
    """Now, in the platform's own timezone, as "YYYY-MM-DD HH:MM".

    Gig dates and times are stored in platform-local time, so a UTC `now`
    would be comparing two different clocks.
    """
    from datetime import datetime
    tzname = "America/Los_Angeles"
    try:
        row = conn.execute("SELECT setting_value FROM platform_settings "
                           "WHERE setting_key = 'platform_timezone'").fetchone()
        if row and row[0]:
            tzname = str(row[0]).strip()
    except Exception:
        pass
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(tzname)).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return datetime.now().strftime("%Y-%m-%d %H:%M")


def gig_has_ended(conn, gig_id):
    """Has this gig actually been played?

    **A review token is proof that a gig happened.** That is the whole
    reason `submit_review_via_token` is not gated a second time -- the
    token itself is the evidence, so nothing may mint one for a night that
    has not been played yet. `tests/test_review_gate.py` guards it.

    It used to be guaranteed by WHERE the minting happened: only the
    scheduler minted, and only inside a query that required a booked slot
    and a past end time. Moving the minting in here (so the settlement
    emails could carry the ask) would have left that guarantee resting on
    which caller happened to call -- true today, one careless call site
    from false. So the requirement lives with the minting now, and holds
    wherever these helpers are used.

    Falls back to start_time + 2h when a gig states no end time, and
    **rolls an overnight gig onto the next day**. Returns False if the gig
    cannot be read: a missing answer must not mint a credential.

    **It compares two clocks, and that is safe only because of the
    delays.** A gig's `date`/`start_time`/`end_time` are the VENUE's local
    wall clock, stored naive; `platform_now` is the platform timezone. For
    an East-coast venue those differ by three hours, so for three hours
    after an ET gig really ends this still answers False. Every path that
    asks waits far longer than that -- the sweep by at least 12 hours, the
    settlement emails by ~19 (the charge is the day after at 17:00 in the
    venue's own zone) -- so the gap never suppresses a real ask. It only
    ever errs toward refusing, which is the right direction for something
    that gates a credential. Do not "fix" it by comparing against UTC:
    UTC is AHEAD of every US zone, which would err the other way.

    The overnight case is why this is computed here rather than in SQL.
    The sweep's own query builds the end as `g.date || ' ' || g.end_time`,
    so a gig running 23:00 to 01:00 reads as having ended at 01:00 on its
    START date -- twenty-three hours BEFORE it began. Seven gigs in this
    database have that shape, and for each of them the sweep's "ended at
    least 12 hours ago" test passes on the afternoon of the gig itself,
    hours before the first act goes on. The SQL stays a coarse prefilter;
    this is the decision.
    """
    from datetime import datetime, timedelta
    try:
        row = conn.execute(
            "SELECT date, start_time, end_time FROM gigs WHERE id = ?",
            (gig_id,)).fetchone()
    except Exception as e:
        logger.warning(f"gig_has_ended({gig_id}) failed: {e}")
        return False
    if not row or not row[0] or not row[1]:
        return False
    date_s, start_s, end_s = str(row[0])[:10], str(row[1])[:5], row[2]
    try:
        start = datetime.strptime(f"{date_s} {start_s}", "%Y-%m-%d %H:%M")
    except ValueError:
        return False
    if end_s:
        try:
            end = datetime.strptime(f"{date_s} {str(end_s)[:5]}", "%Y-%m-%d %H:%M")
        except ValueError:
            return False
        if end <= start:                 # 23:00 -> 01:00 is the NEXT day
            end += timedelta(days=1)
    else:
        end = start + timedelta(hours=2)
    return end.strftime("%Y-%m-%d %H:%M") <= platform_now(conn)


def _already_asked(conn, gig_id, key):
    return bool(conn.execute(
        "SELECT 1 FROM gig_email_log WHERE gig_id = ? AND notification_key = ?",
        (gig_id, key)).fetchone())


def pending_venue_reviews(conn, gig_id, venue_id, venue_user_id, base_url=None):
    """The acts on this gig the venue has neither been asked about nor rated.

    `[(log_key, artist_name, review_url)]`, one entry per act, each on its
    own signed token so the review page opens on the right artist. Empty
    when there is nothing left to ask -- the caller then renders no block.

    A legacy unsuffixed `venue_review_request` row means this gig's venue
    ask already went out under the old one-per-gig scheme; it is honoured
    for the whole gig rather than re-asked, or every act on every gig still
    inside the sweep's window would be re-mailed.
    """
    if _already_asked(conn, gig_id, "venue_review_request"):
        return []
    if not gig_has_ended(conn, gig_id):
        return []
    base_url = base_url or site_url(conn)
    out = []
    rows = conn.execute("""
        SELECT gs.artist_id, a.name AS artist_name
        FROM gig_slots gs
        JOIN artists a ON a.id = gs.artist_id
        WHERE gs.gig_id = ? AND gs.status = 'booked'
        ORDER BY gs.slot_number, gs.id
    """, (gig_id,)).fetchall()
    for r in rows:
        aid, name = r[0], r[1] or "the artist"
        key = f"venue_review_request:{aid}"
        if _already_asked(conn, gig_id, key):
            continue
        if conn.execute("SELECT 1 FROM artist_reviews WHERE venue_id = ? AND artist_id = ?",
                        (venue_id, aid)).fetchone():
            continue
        out.append((key, name, _url(base_url, "venue_rates_artist", gig_id,
                                    venue_id, aid, venue_user_id, conn=conn)))
    return out


def pending_artist_review(conn, gig_id, venue_id, artist_id, artist_user_id,
                          venue_name=None, base_url=None):
    """Whether this artist still owes the venue a review, as a one-item list.

    Same shape as `pending_venue_reviews` so one renderer serves both.
    """
    key = f"artist_review_request:{artist_id}"
    if _already_asked(conn, gig_id, key):
        return []
    # Both halves of the invariant, stated here rather than assumed of the
    # caller: the gig has been played, and this artist was ON it. The venue
    # side gets the second half from its own query (it only ever walks
    # `status = 'booked'` slots); this side is handed an artist_id.
    if not gig_has_ended(conn, gig_id):
        return []
    if not conn.execute(
        "SELECT 1 FROM gig_slots WHERE gig_id = ? AND artist_id = ? "
        "AND status = 'booked' LIMIT 1", (gig_id, artist_id)
    ).fetchone():
        logger.warning(f"review ask refused: artist {artist_id} holds no booked "
                       f"slot on gig {gig_id}")
        return []
    try:
        if conn.execute("SELECT 1 FROM venue_reviews WHERE venue_id = ? AND artist_id = ?",
                        (venue_id, artist_id)).fetchone():
            return []
    except Exception:
        pass        # table may not exist on an old database
    if not venue_name:
        row = conn.execute("SELECT venue_name FROM venues WHERE id = ?",
                           (venue_id,)).fetchone()
        venue_name = (row[0] if row else None) or "the venue"
    base_url = base_url or site_url(conn)
    return [(key, venue_name, _url(base_url, "artist_rates_venue", gig_id,
                                   venue_id, artist_id, artist_user_id,
                                   conn=conn))]


def _url(base_url, direction, gig_id, venue_id, artist_id, user_id, conn=None):
    """A signed review link, or the in-app fallback if signing fails.

    A failure here must not cost the email: the recipient can still rate
    from the app, and `generate_review_token` writes a row, so it can fail
    on a database the caller does not own.
    """
    try:
        return (f"{base_url}/app/review.html?token="
                + generate_review_token(direction=direction, gig_id=gig_id,
                                        venue_id=venue_id, artist_id=artist_id,
                                        user_id=user_id, conn=conn))
    except Exception as e:
        logger.warning(f"review token failed (gig {gig_id}, artist {artist_id}): {e}")
        # The fallback when minting a token throws. It used to add
        # `&tab=reviews&review_gig=<id>`, and NEITHER page has a
        # `reviews` tab -- `switchTab` bails on a name it cannot resolve
        # -- while `review_gig` is read by nothing at all (2026-12-05).
        # So both halves were decoration on a link that always landed on
        # the default tab. What makes the link work is the entity id, and
        # that is all it claims now: you are signed in, on your own
        # calendar. The real ask is the token link above.
        if direction == "venue_rates_artist":
            return f"{base_url}/app/venue-create-gigs.html?venue_id={venue_id}"
        return f"{base_url}/app/artist-book-gigs.html?artist_id={artist_id}"


def record_asked(conn, gig_id, venue_id, keys):
    """Mark these asks as sent. Called ONLY after a send succeeded.

    Writing the row before the send would mean a transport failure buried
    the ask for good: the sweep would see the key and never retry.

    `conn` may be a connection (payout_scheduler holds one) or a CURSOR
    (scheduler.py passes `cursor` throughout). Both execute; only the
    connection commits, which is why this reaches through `.connection`
    when it is there -- the first cut called `conn.commit()` outright and
    the sweep's venue ask died on `'sqlite3.Cursor' object has no
    attribute 'commit'` for every gig.
    """
    for key in keys:
        conn.execute(
            "INSERT OR IGNORE INTO gig_email_log (gig_id, venue_id, notification_key, sent_at) "
            "VALUES (?, ?, ?, datetime('now'))", (gig_id, venue_id, key))
    getattr(conn, "connection", conn).commit()


def money_still_pending(conn, gig_id):
    """True while a venue charge for this gig is still expected to fire.

    The settlement emails carry the review ask, so the time-based sweep
    must not beat them to it. A free-trial gig (rows of type `free_trial`)
    and a self-pay gig (`self_pay_fee`) have no such row and are never
    held -- the sweep is the ONLY thing that asks them, because no money
    moves through the platform on those nights and no payment email ever
    fires.
    """
    return bool(conn.execute(
        "SELECT 1 FROM transactions WHERE gig_id = ? "
        "AND transaction_type IN ('venue_charge', 'single') "
        "AND status IN ('scheduled', 'processing', 'charge_retry', 'charge_processing') "
        "LIMIT 1", (gig_id,)).fetchone())


@router.get("/api/review-link")
def get_review_link(token: str):
    """Validate token and return context data for the review.html page."""
    conn = get_db_connection()
    conn.row_factory = __import__('sqlite3').Row
    try:
        row = conn.execute("""
            SELECT rlt.*,
                   g.title as gig_title, g.date as gig_date,
                   a.name as artist_name,
                   v.venue_name
            FROM review_link_tokens rlt
            JOIN gigs g ON g.id = rlt.gig_id
            JOIN artists a ON a.id = rlt.artist_id
            JOIN venues v ON v.id = rlt.venue_id
            WHERE rlt.token = ?
        """, (token,)).fetchone()

        if not row:
            raise HTTPException(404, "Invalid or expired review link")
        if row["used_at"]:
            raise HTTPException(410, "This review link has already been used")
        if datetime.fromisoformat(row["expires_at"]) < utcnow_naive():
            raise HTTPException(410, "This review link has expired")

        return {
            "direction":   row["direction"],
            "gig_id":      row["gig_id"],
            "venue_id":    row["venue_id"],
            "artist_id":   row["artist_id"],
            "gig_title":   row["gig_title"],
            "gig_date":    str(row["gig_date"] or "")[:10],
            "artist_name": row["artist_name"],
            "venue_name":  row["venue_name"],
        }
    finally:
        conn.close()


@router.post("/api/review-link/submit")
def submit_review_via_token(data: dict, db=Depends(get_db)):
    """Submit a review using a token (no login required)."""
    token   = data.get("token", "").strip()
    rating  = int(data.get("rating", 0))
    review_text = (data.get("review_text") or "").strip()

    if not token:
        raise HTTPException(400, "Token required")
    if not (1 <= rating <= 5):
        raise HTTPException(400, "Rating must be 1–5")

    import sqlite3 as _sq3
    conn = get_db_connection()
    conn.row_factory = _sq3.Row
    try:
        row = conn.execute("""
            SELECT * FROM review_link_tokens WHERE token = ?
        """, (token,)).fetchone()

        if not row:
            raise HTTPException(404, "Invalid or expired review link")
        if row["used_at"]:
            raise HTTPException(410, "This review link has already been used")
        if datetime.fromisoformat(row["expires_at"]) < utcnow_naive():
            raise HTTPException(410, "This review link has expired")

        gig_id    = row["gig_id"]
        venue_id  = row["venue_id"]
        artist_id = row["artist_id"]
        user_id   = row["user_id"]
        direction = row["direction"]

        if direction == "venue_rates_artist":
            # INSERT OR REPLACE so re-submission updates existing
            conn.execute("""
                INSERT INTO artist_reviews
                    (gig_id, venue_id, artist_id, reviewer_user_id, rating, review_text)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(gig_id, venue_id, artist_id) DO UPDATE
                SET rating=excluded.rating, review_text=excluded.review_text
            """, (gig_id, venue_id, artist_id, user_id, rating, review_text))

        elif direction == "artist_rates_venue":
            # Ensure venue_reviews table exists
            conn.execute("""
                CREATE TABLE IF NOT EXISTS venue_reviews (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    gig_id INTEGER,
                    venue_id INTEGER NOT NULL,
                    artist_id INTEGER NOT NULL,
                    reviewer_user_id INTEGER NOT NULL,
                    rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
                    review_text TEXT DEFAULT '',
                    is_visible INTEGER DEFAULT 1,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(gig_id, venue_id, artist_id)
                )
            """)
            conn.execute("""
                INSERT INTO venue_reviews
                    (gig_id, venue_id, artist_id, reviewer_user_id, rating, review_text)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(gig_id, venue_id, artist_id) DO UPDATE
                SET rating=excluded.rating, review_text=excluded.review_text
            """, (gig_id, venue_id, artist_id, user_id, rating, review_text))
        else:
            raise HTTPException(400, "Unknown review direction")

        # Mark token used
        conn.execute(
            "UPDATE review_link_tokens SET used_at = ? WHERE token = ?",
            (utcnow_naive().isoformat(), token)
        )
        conn.commit()

        # Refresh the cached aggregate the write just invalidated. This path
        # never did, in either direction, so a review submitted from a
        # settlement email never reached a single star badge: the profile
        # showed it (that summary is computed live) and every card did not.
        # The RAW resolver, because this whole handler works on a DB-API
        # connection -- never mix a session in here.
        if direction == "venue_rates_artist":
            recompute_artist_rating_raw(conn, artist_id)
        else:
            recompute_venue_rating_raw(conn, venue_id)

        return {"ok": True}

    finally:
        conn.close()
