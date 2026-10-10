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
from datetime import datetime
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
        SELECT id, tier, name, city, address, nights, fit, source, sort_order,
               phone, website, email, contact_name, status, note, updated_at
        FROM venue_prospects
        ORDER BY CASE tier WHEN 'inbound' THEN 0 WHEN 'cv' THEN 1 WHEN 'sm' THEN 2 WHEN 'vc' THEN 3 ELSE 4 END,
                 -- Dragged rows sit where they were put; everything still
                 -- untouched keeps its alphabetical place below them.
                 COALESCE(sort_order, 999999),
                 LOWER(COALESCE(city, '')), LOWER(name)
    """)).mappings().all()
    notes = db.execute(text("""
        SELECT id, prospect_id, note_date, body, created_at
        FROM venue_prospect_notes
        ORDER BY COALESCE(note_date, '') DESC, id DESC
    """)).mappings().all()
    by_prospect = {}
    for n in notes:
        by_prospect.setdefault(n["prospect_id"], []).append(dict(n))

    out = []
    for r in rows:
        row = dict(r)
        row["notes"] = by_prospect.get(row["id"], [])
        out.append(row)
    return {"prospects": out}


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
                                     phone, website, email, contact_name, status, note, source)
        VALUES (:tier, :name, :city, :address, :nights, :fit,
                :phone, :website, :email, :contact_name, '', :note, 'manual')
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


# ─── Public: a venue raising its hand ─────────────────────────────────────
#
# The only ways a venue could reach us were a full signup — name, password,
# payment details — or booking a demo. Both ask a bar manager to commit
# before they know what this is. This asks for four things and promises a
# phone call, and it lands in the same list the outreach is worked from, so
# an inbound lead and a cold one live side by side.

import re
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr

from fastapi import Request
from backend.rate_limiter import limiter

public_router = APIRouter(prefix="/api/venue-leads", tags=["venue-leads"])

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_ADMIN_EMAIL_DEFAULT = "jcarta@gigsfill.com"


def _lead_admin_email(db) -> str:
    """Goes to the demo/sales mailbox — an inbound venue is a sales signal,
    not a support question."""
    try:
        row = db.execute(text(
            "SELECT setting_value FROM platform_settings "
            "WHERE setting_key='demo_request_admin_email'"
        )).scalar()
        if row and _EMAIL_RE.match(str(row)):
            return str(row)
    except Exception:
        pass
    return _ADMIN_EMAIL_DEFAULT


def _notify_admin(db, lead: dict):
    """Tell John straight away. A venue that raised its hand goes cold fast,
    and the Venue Prospects page is only seen when someone opens it."""
    try:
        from backend.routes.contact import _get_smtp
        from backend.email_service import _smtp_send
        # Reuses the contact form's outbound session; the From name is
        # overridden below because this is a sales signal, not support.
        smtp = dict(_get_smtp() or {})
        smtp["from_name"] = "GigsFill"
    except Exception as e:
        logger.warning(f"[VENUE LEAD] no SMTP config, skipping notify: {e}")
        return

    try:
        contact_bits = " · ".join(
            [b for b in (lead.get("phone"), lead.get("email")) if b]) or "no contact given"
        html = f"""
        <div style="background:#0f1419;padding:28px 20px;font-family:system-ui,-apple-system,Segoe UI,sans-serif;">
          <div style="max-width:520px;margin:0 auto;background:#161b22;border:1px solid #2c3140;border-radius:12px;padding:24px;">
            <div style="font-size:11px;letter-spacing:.09em;text-transform:uppercase;color:#06b6d4;font-weight:700;">
              A venue raised its hand</div>
            <div style="font-size:20px;font-weight:700;color:#e9eaf0;margin:8px 0 2px;">
              {lead.get('name','(no name given)')}</div>
            <div style="font-size:14px;color:#959aab;">{lead.get('city') or 'city not given'}</div>
            <table style="width:100%;margin:18px 0 0;border-collapse:collapse;font-size:14px;color:#e9eaf0;">
              <tr><td style="padding:6px 0;color:#959aab;width:34%;">Who</td>
                  <td style="padding:6px 0;">{lead.get('contact_name') or '—'}</td></tr>
              <tr><td style="padding:6px 0;color:#959aab;">Contact</td>
                  <td style="padding:6px 0;">{contact_bits}</td></tr>
              <tr><td style="padding:6px 0;color:#959aab;vertical-align:top;">They said</td>
                  <td style="padding:6px 0;">{lead.get('note') or '—'}</td></tr>
            </table>
            <table style="margin:20px 0 0;border-collapse:collapse;"><tr>
              <td bgcolor="#8b5cf6" style="border-radius:8px;">
                <a href="{lead.get('site_url','https://gigsfill.com')}/app/venue-prospects.html"
                   style="display:inline-block;padding:11px 20px;color:#ffffff;text-decoration:none;
                          font-weight:700;font-size:14px;">Open Venue Prospects</a></td>
            </tr></table>
            <p style="font-size:12px;color:#6b7280;margin:18px 0 0;line-height:1.5;">
              They're already on the list under <b>Raised their hand</b>. Hit Reply to answer them directly.</p>
          </div>
        </div>"""

        mime = MIMEMultipart("alternative")
        mime["Subject"] = f"Venue interested: {lead.get('name','(unnamed)')}" + \
                          (f" — {lead['city']}" if lead.get("city") else "")
        mime["From"] = formataddr((smtp.get("from_name") or "GigsFill",
                                   smtp.get("from_email") or smtp.get("username")
                                   or "noreply@gigsfill.com"))
        mime["To"] = _lead_admin_email(db)
        if lead.get("email"):
            mime["Reply-To"] = lead["email"]
        mime.attach(MIMEText(html, "html"))
        _smtp_send(smtp.get("server") or "smtp.gmail.com", int(smtp.get("port") or 587),
                   smtp.get("username") or "", smtp.get("password") or "", mime)
    except Exception as e:
        logger.error(f"[VENUE LEAD] notify failed: {e}", exc_info=True)


@public_router.post("")
@limiter.limit("5/hour")
async def submit_venue_lead(request: Request, data: dict, db=Depends(get_db)):
    """Public. Four fields and a promise of a phone call.

    Deliberately forgiving: only the venue name and one way to reach them
    are required. A bar manager filling this in on their phone behind the
    bar should not be bounced for leaving the city blank.
    """
    if (data.get("_hp") or "").strip():
        return {"ok": True}                      # honeypot: silent success

    name = _clean("name", data.get("name"))
    if not name:
        raise HTTPException(400, "What's the venue called?")

    phone = _clean("phone", data.get("phone"))
    email = _clean("email", data.get("email"))
    if not phone and not email:
        raise HTTPException(400, "Leave a phone number or an email so we can reach you.")
    if email and not _EMAIL_RE.match(email):
        raise HTTPException(400, "That email doesn't look right — mind checking it?")

    city = _clean("city", data.get("city"))
    contact_name = _clean("contact_name", data.get("contact_name"))
    note = _clean("note", data.get("note"))

    db.execute(text("""
        INSERT INTO venue_prospects (tier, name, city, address, nights, fit,
                                     phone, email, contact_name, status, note, source)
        VALUES ('inbound', :name, :city, '', '', '',
                :phone, :email, :contact_name, '', :note, 'inbound')
    """), {"name": name, "city": city, "phone": phone, "email": email,
           "contact_name": contact_name, "note": note})
    db.commit()

    try:
        site_url = db.execute(text(
            "SELECT setting_value FROM platform_settings WHERE setting_key='site_url'"
        )).scalar() or "https://gigsfill.com"
    except Exception:
        site_url = "https://gigsfill.com"

    logger.info(f"[VENUE LEAD] {name} ({city or 'no city'}) — {phone or email}")
    _notify_admin(db, {"name": name, "city": city, "contact_name": contact_name,
                       "phone": phone, "email": email, "note": note,
                       "site_url": str(site_url).rstrip("/")})
    return {"ok": True, "name": name}


# ─── Contact log ──────────────────────────────────────────────────────────
#
# One row per conversation rather than one overwritable box. Working a venue
# is a sequence — called Tuesday, spoke to the manager Thursday, they want a
# look next week — and a single field means each entry erases the last.

MAX_NOTE = 2000


@router.post("/{prospect_id}/notes")
async def add_note(prospect_id: int, data: dict,
                   admin=Depends(check_admin), db=Depends(get_db)):
    """Append a dated entry to a venue's log."""
    body = (data.get("body") or "").strip()[:MAX_NOTE]
    if not body:
        raise HTTPException(400, "Write something first.")

    note_date = (data.get("note_date") or "").strip()[:10]
    if note_date and not re.match(r"^\d{4}-\d{2}-\d{2}$", note_date):
        raise HTTPException(400, "That date doesn't look right.")
    if not note_date:
        note_date = datetime.utcnow().date().isoformat()

    exists = db.execute(text("SELECT 1 FROM venue_prospects WHERE id = :id"),
                        {"id": prospect_id}).first()
    if not exists:
        raise HTTPException(404, "That venue is no longer on the list.")

    db.execute(text(
        "INSERT INTO venue_prospect_notes (prospect_id, note_date, body) "
        "VALUES (:p, :d, :b)"), {"p": prospect_id, "d": note_date, "b": body})
    # Touching the parent keeps "when did anything last happen here" honest.
    db.execute(text("UPDATE venue_prospects SET updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id"), {"id": prospect_id})
    db.commit()

    row = db.execute(text(
        "SELECT id, prospect_id, note_date, body, created_at "
        "FROM venue_prospect_notes WHERE prospect_id = :p ORDER BY id DESC LIMIT 1"
    ), {"p": prospect_id}).mappings().first()
    return {"ok": True, "note": dict(row)}


@router.delete("/{prospect_id}/notes/{note_id}")
async def delete_note(prospect_id: int, note_id: int,
                      admin=Depends(check_admin), db=Depends(get_db)):
    """Remove one entry. Scoped to its prospect so an id from elsewhere
    can't delete somebody else's log line."""
    result = db.execute(text(
        "DELETE FROM venue_prospect_notes WHERE id = :id AND prospect_id = :p"),
        {"id": note_id, "p": prospect_id})
    db.commit()
    if not result.rowcount:
        raise HTTPException(404, "That entry is already gone.")
    return {"ok": True}


@router.post("/reorder")
async def reorder_prospects(data: dict, admin=Depends(check_admin), db=Depends(get_db)):
    """Set the hand-made call order for a run of venues.

    Takes the ids in their new on-screen order and numbers them from 1.
    Only the ids sent are touched, so reordering one drive-time group
    leaves the others exactly as they were.
    """
    ids = data.get("ids")
    if not isinstance(ids, list) or not ids:
        raise HTTPException(400, "Nothing to reorder.")
    if len(ids) > 500:
        raise HTTPException(400, "Too many rows in one go.")

    clean = []
    for raw in ids:
        try:
            clean.append(int(raw))
        except (TypeError, ValueError):
            raise HTTPException(400, "That list contains something that isn't a venue.")

    for position, pid in enumerate(clean, start=1):
        db.execute(text("UPDATE venue_prospects SET sort_order = :o WHERE id = :id"),
                   {"o": position, "id": pid})
    db.commit()
    return {"ok": True, "count": len(clean)}


@router.put("/{prospect_id}/notes/{note_id}")
async def update_note(prospect_id: int, note_id: int, data: dict,
                      admin=Depends(check_admin), db=Depends(get_db)):
    """Correct an entry after the fact — the wording or the date.

    A log is only trustworthy if a typo can be fixed without deleting the
    record of the conversation. Scoped to its prospect for the same reason
    the delete is: an id from elsewhere must not reach someone else's log.
    """
    sets, params = [], {"id": note_id, "p": prospect_id}

    if "body" in data:
        body = (data.get("body") or "").strip()[:MAX_NOTE]
        if not body:
            raise HTTPException(400, "An entry can't be empty — delete it instead.")
        sets.append("body = :body")
        params["body"] = body

    if "note_date" in data:
        note_date = (data.get("note_date") or "").strip()[:10]
        if note_date and not re.match(r"^\d{4}-\d{2}-\d{2}$", note_date):
            raise HTTPException(400, "That date doesn't look right.")
        sets.append("note_date = :nd")
        params["nd"] = note_date or None

    if not sets:
        raise HTTPException(400, "Nothing to change.")

    result = db.execute(text(
        f"UPDATE venue_prospect_notes SET {', '.join(sets)} "
        f"WHERE id = :id AND prospect_id = :p"), params)
    if not result.rowcount:
        db.rollback()
        raise HTTPException(404, "That entry is already gone.")
    db.commit()
    return {"ok": True}
