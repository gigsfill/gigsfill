"""The venue outreach list — admin-only CRUD behind /app/venue-prospects.html.

A working list, not site content: every room within driving distance that
already publishes a live-music schedule, plus where we are with each one.
It lives in the app rather than in a spreadsheet for one reason — it gets
worked from a phone, in a car park, between venues.

Admin-gated on every verb, same as the rest of /api/admin surface. The rows
name real businesses and carry notes about conversations with real people,
so nothing here is public.
"""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text

from backend.db import get_db
from backend.routes.admin import check_admin

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/venue-prospects", tags=["venue-prospects"])

# Every column a human is allowed to change from the page. `tier` and `fit`
# are included because a venue can move (a new room opens closer) or turn
# out to be agency-booked once you call it.
EDITABLE = (
    "name", "city", "address", "nights", "tier", "fit",
    "phone", "website", "email", "contact_name", "status", "note",
)

STATUSES = ("", "emailed", "called", "visited", "replied", "signed", "no")

LIMITS = {
    "name": 160, "city": 80, "address": 200, "nights": 300,
    "tier": 8, "fit": 8, "phone": 40, "website": 300,
    "email": 160, "contact_name": 120, "status": 20, "note": 2000,
}


class ProspectPatch(BaseModel):
    name: Optional[str] = None
    city: Optional[str] = None
    address: Optional[str] = None
    nights: Optional[str] = None
    tier: Optional[str] = None
    fit: Optional[str] = None
    phone: Optional[str] = None
    website: Optional[str] = None
    email: Optional[str] = None
    contact_name: Optional[str] = None
    status: Optional[str] = None
    note: Optional[str] = None


def _clean(field, value):
    if value is None:
        return None
    return str(value).strip()[: LIMITS.get(field, 200)]


@router.get("")
async def list_prospects(admin=Depends(check_admin), db=Depends(get_db)):
    """The whole list, ordered the way it gets worked.

    Nearest tier first, then alphabetically by city and venue inside it —
    so the rows for one town sit together and a name can be found without
    reading the whole column.
    """
    rows = db.execute(text("""
        SELECT id, tier, name, city, address, nights, fit,
               phone, website, email, contact_name, status, note, updated_at
        FROM venue_prospects
        ORDER BY CASE tier WHEN 'cv' THEN 0 WHEN 'sm' THEN 1 WHEN 'vc' THEN 2 ELSE 3 END,
                 LOWER(COALESCE(city, '')), LOWER(name)
    """)).mappings().all()
    return {"prospects": [dict(r) for r in rows]}


@router.put("/{prospect_id}")
async def update_prospect(prospect_id: int, patch: ProspectPatch,
                          admin=Depends(check_admin), db=Depends(get_db)):
    """Change one or more fields. Absent fields are left alone.

    Partial by design: the page saves a status the moment it changes and a
    note a beat after typing stops, and neither should clobber the other.
    """
    data = patch.model_dump(exclude_unset=True) if hasattr(patch, "model_dump") \
        else patch.dict(exclude_unset=True)
    sets, params = [], {"id": prospect_id}
    for field in EDITABLE:
        if field not in data:
            continue
        value = _clean(field, data[field])
        if field == "status" and value not in STATUSES:
            raise HTTPException(400, f"Unknown status '{value}'.")
        sets.append(f"{field} = :{field}")
        params[field] = value
    if not sets:
        raise HTTPException(400, "Nothing to update.")

    sets.append("updated_at = CURRENT_TIMESTAMP")
    result = db.execute(text(
        f"UPDATE venue_prospects SET {', '.join(sets)} WHERE id = :id"), params)
    if not result.rowcount:
        db.rollback()
        raise HTTPException(404, "That venue is no longer on the list.")
    db.commit()
    return {"ok": True, "id": prospect_id}


@router.post("")
async def add_prospect(patch: ProspectPatch, admin=Depends(check_admin), db=Depends(get_db)):
    """Add a venue found out in the world rather than on a listings site."""
    name = _clean("name", patch.name)
    if not name:
        raise HTTPException(400, "A venue needs a name.")
    db.execute(text("""
        INSERT INTO venue_prospects (tier, name, city, address, nights, fit,
                                     phone, website, email, contact_name, status, note)
        VALUES (:tier, :name, :city, :address, :nights, :fit,
                :phone, :website, :email, :contact_name, '', :note)
    """), {
        "tier": _clean("tier", patch.tier) or "cv",
        "name": name,
        "city": _clean("city", patch.city),
        "address": _clean("address", patch.address),
        "nights": _clean("nights", patch.nights),
        "fit": _clean("fit", patch.fit) or "",
        "phone": _clean("phone", patch.phone),
        "website": _clean("website", patch.website),
        "email": _clean("email", patch.email),
        "contact_name": _clean("contact_name", patch.contact_name),
        "note": _clean("note", patch.note),
    })
    db.commit()
    new_id = db.execute(text(
        "SELECT id FROM venue_prospects WHERE name = :n ORDER BY id DESC LIMIT 1"
    ), {"n": name}).scalar()
    logger.info(f"[PROSPECTS] added {name}")
    return {"ok": True, "id": new_id}


@router.delete("/{prospect_id}")
async def delete_prospect(prospect_id: int, admin=Depends(check_admin), db=Depends(get_db)):
    """Remove a venue for good. The seed never puts it back — it only ever
    plants a list into an empty table."""
    result = db.execute(text("DELETE FROM venue_prospects WHERE id = :id"),
                        {"id": prospect_id})
    db.commit()
    if not result.rowcount:
        raise HTTPException(404, "That venue is no longer on the list.")
    return {"ok": True}
