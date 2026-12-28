"""Tell me when GigsFill reaches my town.

A search that finds nothing is the most common thing a first-time visitor
sees while the catalog is thin, and until now it was a dead end — the
logs show people re-running the same empty search two and three times
before giving up. This captures them instead.

Two jobs, and the second is the more valuable one:

1. The visitor stops being a bounce and becomes someone who can be told
   when there is finally a reason to come back.
2. The rows add up to a **demand map**. Every one is a person who went
   looking for live music in a named town and found none — which is
   exactly the list of places worth going to sign up a venue, ranked by
   people who already want it.

Anonymous tracking already records that an empty search happened
(`empty_results` in `public_activity`); this is the opt-in half, where
somebody hands over an address on purpose.
"""

import logging

from fastapi import APIRouter, Request, Depends, HTTPException
from pydantic import BaseModel, EmailStr
from sqlalchemy import text
from typing import Optional
from urllib.parse import quote

from backend.db import get_db
from backend.rate_limiter import limiter
from backend.routes.admin import check_admin

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/coverage", tags=["coverage"])

MAX_CITY = 120
MAX_ROLE = 20


class CoverageRequest(BaseModel):
    email: EmailStr
    city: Optional[str] = None
    state: Optional[str] = None
    role: Optional[str] = None
    mile_radius: Optional[int] = None
    session_id: Optional[str] = None


def _clean(value, limit):
    v = (value or "").strip()
    return v[:limit] or None


@router.post("/notify")
@limiter.limit("10/minute")
async def request_coverage(request: Request, body: CoverageRequest, db=Depends(get_db)):
    """Public, anonymous-friendly. Records interest in a city.

    Rate-limited like every other unauthenticated write on this site: the
    table is a demand map, and a demand map an attacker can stuff is worse
    than no map at all, because it would send someone driving to the wrong
    town.
    """
    city = _clean(body.city, MAX_CITY)
    state = _clean(body.state, 8)
    role = _clean(body.role, MAX_ROLE)
    if role not in ("artist", "venue", None):
        role = None
    if not city:
        raise HTTPException(400, "Tell us which city you're looking in.")

    email = str(body.email).strip().lower()

    # Normalized so "Thousand Oaks" and "thousand oaks" are one town on the
    # map rather than two.
    existing = db.execute(text(
        "SELECT id FROM coverage_requests "
        "WHERE LOWER(email) = :e AND LOWER(COALESCE(city,'')) = :c "
        "AND LOWER(COALESCE(state,'')) = :s"
    ), {"e": email, "c": city.lower(), "s": (state or "").lower()}).first()
    if existing:
        return {"ok": True, "already": True, "city": city, "state": state}

    try:
        db.execute(text(
            "INSERT INTO coverage_requests (email, city, state, role, mile_radius, session_id) "
            "VALUES (:e, :c, :s, :r, :m, :sid)"
        ), {"e": email, "c": city, "s": state, "r": role,
            "m": body.mile_radius, "sid": _clean(body.session_id, 64)})
        db.commit()
    except Exception as e:
        db.rollback()
        # The unique index can still fire on a race between two submits.
        # Losing that race is not an error the visitor should ever see.
        logger.info(f"[COVERAGE] insert for {city}, {state} did not land: {e}")
        return {"ok": True, "already": True, "city": city, "state": state}

    logger.info(f"[COVERAGE] {role or 'someone'} wants GigsFill in {city}, {state}")
    return {"ok": True, "already": False, "city": city, "state": state}


@router.get("/requests")
async def list_coverage_requests(admin=Depends(check_admin), db=Depends(get_db)):
    """The demand map, grouped by town.

    Captured interest was write-only until now — the rows existed but the
    only way to read them was a SQL prompt. Grouped rather than listed flat
    because the actionable unit is a *place*: three people asking for Ojai
    is a reason to go to Ojai, which a chronological list buries.
    """
    towns = db.execute(text("""
        SELECT city, state, COUNT(*) AS people,
               SUM(CASE WHEN role = 'venue' THEN 1 ELSE 0 END) AS venues,
               SUM(CASE WHEN notified_at IS NULL THEN 1 ELSE 0 END) AS pending,
               SUM(CASE WHEN notified_at IS NOT NULL THEN 1 ELSE 0 END) AS notified,
               MAX(created_at) AS latest
        FROM coverage_requests
        GROUP BY LOWER(COALESCE(city, '')), LOWER(COALESCE(state, ''))
        ORDER BY people DESC, latest DESC
    """)).mappings().all()

    recent = db.execute(text("""
        SELECT id, email, city, state, role, created_at, notified_at
        FROM coverage_requests
        ORDER BY created_at DESC
        LIMIT 200
    """)).mappings().all()

    return {
        "towns": [dict(t) for t in towns],
        "requests": [dict(r) for r in recent],
        "total": len(recent),
    }


class NotifyTown(BaseModel):
    city: str
    state: Optional[str] = None


@router.post("/notify-town")
async def notify_town(body: NotifyTown, admin=Depends(check_admin), db=Depends(get_db)):
    """Email everyone still waiting on one town, and stamp `notified_at`.

    **Deliberately manual, and the reason matters.** The empty-search panel
    promises "we'll email you when GigsFill reaches {city}", and until
    2026-10-14 nothing kept that promise — `notified_at` existed and no code
    ever wrote to it. The obvious fix is a nightly sweep that mails everyone
    the moment a gig appears within their radius. That is the wrong trigger
    at this stage: one gig three weeks out, which may yet be cancelled, is
    not "GigsFill reached your town", and the promise can only be kept once
    per person. Spending it on a single listing that evaporates is worse
    than being a week late. So a human looks at the town and decides.

    Idempotent by construction: rows already stamped are skipped, so a second
    press mails nobody twice. A send that fails leaves `notified_at` NULL,
    which puts that person back in the queue for the next press rather than
    silently dropping them.
    """
    from backend.db import get_db_connection
    from backend.scheduler import get_smtp_settings, get_template, render_template, send_email

    city = _clean(body.city, MAX_CITY)
    state = _clean(body.state, 8)
    if not city:
        raise HTTPException(400, "Which town?")

    rows = db.execute(text(
        "SELECT id, email, city, state FROM coverage_requests "
        "WHERE LOWER(COALESCE(city,'')) = :c AND LOWER(COALESCE(state,'')) = :s "
        "AND notified_at IS NULL ORDER BY created_at"
    ), {"c": city.lower(), "s": (state or "").lower()}).mappings().all()

    if not rows:
        return {"ok": True, "sent": 0, "failed": 0,
                "message": "Everyone in that town has already been told."}

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        smtp = get_smtp_settings(cur)
        template = get_template(cur, "coverage_town_live")
    finally:
        conn.close()
    if not template:
        raise HTTPException(500, "The coverage_town_live email template is missing.")

    # Display name comes from the STORED row, never from what the caller
    # typed: the lookup is deliberately case-insensitive, so a request for
    # "placentia" would otherwise put a lowercase town into a customer-facing
    # subject line. Caught in rehearsal, 2026-10-14.
    city = (rows[0]["city"] or city).strip()
    state = (rows[0]["state"] or state or "").strip() or None
    place = f"{city}, {state.upper()}" if state else city
    # The town's own page. public-gigs.js reads ?city= on load, so this lands
    # on their search already run rather than on an empty box they have to
    # retype the town into.
    gigs_url = f"https://gigsfill.com/app/public-gigs.html?city={quote(city)}"

    sent, failed = 0, []
    for r in rows:
        variables = {"city": city, "place": place, "gigs_url": gigs_url,
                     "email": r["email"]}
        try:
            ok = send_email(smtp, r["email"],
                            render_template(template["subject"], variables),
                            render_template(template["body"], variables),
                            template_key="coverage_town_live")
        except Exception as e:
            logger.warning(f"[COVERAGE] send to {r['email']} raised: {e}")
            ok = False
        if ok:
            # Stamped only on a confirmed send. A failure stays NULL so the
            # next press retries that person instead of losing them.
            db.execute(text("UPDATE coverage_requests SET notified_at = CURRENT_TIMESTAMP "
                            "WHERE id = :i"), {"i": r["id"]})
            sent += 1
        else:
            failed.append(r["email"])
    db.commit()

    logger.info(f"[COVERAGE] notified {sent}/{len(rows)} for {place}"
                + (f"; failed: {', '.join(failed)}" if failed else ""))
    return {"ok": True, "sent": sent, "failed": len(failed),
            "failed_emails": failed, "place": place}


@router.delete("/requests/{request_id}")
async def delete_coverage_request(request_id: int, admin=Depends(check_admin),
                                  db=Depends(get_db)):
    """Remove one captured address from the demand map.

    The table is a list of real people who asked to be told when GigsFill
    reaches their town, so it needs a way out: a test entry, a typo, or
    somebody asking to be forgotten. Deleting is the honest implementation of
    the last one -- the row holds an email address and nothing else worth
    keeping. 2026-10-15.
    """
    row = db.execute(text("SELECT email, city, state FROM coverage_requests "
                          "WHERE id = :i"), {"i": request_id}).mappings().first()
    if not row:
        raise HTTPException(404, "That request is already gone.")
    db.execute(text("DELETE FROM coverage_requests WHERE id = :i"), {"i": request_id})
    db.commit()
    where = f"{row['city']}, {row['state']}" if row["state"] else (row["city"] or "")
    logger.info(f"[COVERAGE] deleted request #{request_id} ({row['email']} / {where})")
    return {"ok": True, "deleted": request_id, "email": row["email"], "place": where}
