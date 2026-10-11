"""Tell me when GigsFill reaches my town.

A search that finds nothing is the most common thing a first-time visitor
sees while the catalogue is thin, and until now it was a dead end — the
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

    # Normalised so "Thousand Oaks" and "thousand oaks" are one town on the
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
