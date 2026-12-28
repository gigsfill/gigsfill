"""
Entity Users Routes
Handles multi-user access for Artists and Venues
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
import logging
from sqlalchemy import text
from datetime import datetime
from backend.utils import utcnow_naive
from typing import Optional
import secrets
import json

from backend.db import get_db
from backend.routes.auth import get_current_user
from backend.email_service import EmailService
from backend.rate_limiter import limiter, rate_email_send_limit
logger = logging.getLogger("gigsfill.entity_users")

router = APIRouter()

# ============================================
# GET USERS FOR AN ENTITY
# ============================================
@router.get("/api/entity-users/artist/{artist_id}")
def get_artist_users(
    artist_id: int,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    """Get all users with access to this artist"""
    
    # Get artist owner
    artist_owner = db.execute(
        text("SELECT user_id FROM artists WHERE id = :aid"),
        {"aid": artist_id}
    ).scalar()
    
    if not artist_owner:
        raise HTTPException(404, "Artist not found")
    
    # Verify user has access to this artist
    access_check = db.execute(
        text("""
            SELECT 1 FROM entity_users 
            WHERE entity_type = 'artist' AND entity_id = :aid AND user_id = :uid
        """),
        {"aid": artist_id, "uid": user.id}
    ).scalar()
    
    # Check if user is owner or has entity_users access
    if not access_check and artist_owner != user.id:
        raise HTTPException(403, "You don't have access to this artist")
    
    # Get all users with access from entity_users
    users = db.execute(
        text("""
            SELECT 
                eu.id as entity_user_id,
                eu.user_id,
                eu.role,
                eu.created_at,
                u.first_name,
                u.last_name,
                u.email,
                u.phone,
                u.last_login
            FROM entity_users eu
            JOIN users u ON eu.user_id = u.id
            WHERE eu.entity_type = 'artist' AND eu.entity_id = :aid
            ORDER BY eu.created_at ASC
        """),
        {"aid": artist_id}
    ).mappings().all()
    
    users_list = [dict(u) for u in users]
    
    # Check if owner is already in the list
    owner_in_list = any(u['user_id'] == artist_owner for u in users_list)
    
    # If owner not in entity_users, add them (backwards compatibility for legacy artists)
    if not owner_in_list:
        owner_info = db.execute(
            text("""
                SELECT id as user_id, first_name, last_name, email, phone,
                       last_login
                FROM users WHERE id = :uid
            """),
            {"uid": artist_owner}
        ).mappings().first()
        
        if owner_info:
            users_list.insert(0, {
                "entity_user_id": None,
                "user_id": owner_info['user_id'],
                "role": "owner",
                "created_at": None,
                "first_name": owner_info['first_name'],
                "last_name": owner_info['last_name'],
                "email": owner_info['email'],
                "phone": owner_info['phone'],
                "last_login": owner_info['last_login'],
            })
    
    # Also include pending/declined invitations
    invitations = db.execute(
        text("""
            SELECT ei.id, ei.invited_email, ei.status, ei.token, ei.created_at,
                   -- 2026-11-16: did a browser open the invitation page?
                   ei.first_opened_at, ei.last_opened_at,
                   COALESCE(ei.open_count, 0) AS open_count,
                   u.first_name, u.last_name, u.phone, u.last_login
            FROM entity_invitations ei
            LEFT JOIN users u ON LOWER(u.email) = LOWER(ei.invited_email)
            WHERE ei.entity_type = 'artist' AND ei.entity_id = :aid
            AND ei.status IN ('pending', 'declined')
            ORDER BY ei.created_at DESC
        """),
        {"aid": artist_id}
    ).mappings().all()
    
    for inv in invitations:
        # Don't duplicate if user already accepted and is in the list
        if not any(u.get('email', '').lower() == inv['invited_email'].lower() for u in users_list):
            users_list.append({
                "entity_user_id": None,
                "user_id": None,
                "role": inv['status'],  # 'pending' or 'declined'
                "created_at": inv['created_at'],
                "first_name": inv['first_name'],
                "last_name":  inv['last_name'],
                "email": inv['invited_email'],
                "phone": inv['phone'],
                "last_login": inv['last_login'],
                "invitation_id": inv['id'],
                "invitation_token": inv['token'],
                # What the Users tab's "Email Clicked" column reads. It
                # says one thing only: a browser loaded the invitation
                # page. Not that the mail was opened (no pixel), and not
                # that they signed up.
                "first_opened_at": inv['first_opened_at'],
                "last_opened_at": inv['last_opened_at'],
                "open_count": inv['open_count']
            })
    
    return users_list

@router.get("/api/entity-users/venue/{venue_id}")
def get_venue_users(
    venue_id: int,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    """Get all users with access to this venue"""
    
    # Get venue owner
    venue_owner = db.execute(
        text("SELECT user_id FROM venues WHERE id = :vid"),
        {"vid": venue_id}
    ).scalar()
    
    if not venue_owner:
        raise HTTPException(404, "Venue not found")
    
    # Verify user has access to this venue
    access_check = db.execute(
        text("""
            SELECT 1 FROM entity_users 
            WHERE entity_type = 'venue' AND entity_id = :vid AND user_id = :uid
        """),
        {"vid": venue_id, "uid": user.id}
    ).scalar()
    
    # Check if user is owner or has entity_users access
    if not access_check and venue_owner != user.id:
        raise HTTPException(403, "You don't have access to this venue")
    
    # Get all users with access from entity_users
    users = db.execute(
        text("""
            SELECT 
                eu.id as entity_user_id,
                eu.user_id,
                eu.role,
                eu.created_at,
                u.first_name,
                u.last_name,
                u.email,
                u.phone,
                u.last_login
            FROM entity_users eu
            JOIN users u ON eu.user_id = u.id
            WHERE eu.entity_type = 'venue' AND eu.entity_id = :vid
            ORDER BY eu.created_at ASC
        """),
        {"vid": venue_id}
    ).mappings().all()
    
    users_list = [dict(u) for u in users]
    
    # Check if owner is already in the list
    owner_in_list = any(u['user_id'] == venue_owner for u in users_list)
    
    # If owner not in entity_users, add them (backwards compatibility for legacy venues)
    if not owner_in_list:
        owner_info = db.execute(
            text("""
                SELECT id as user_id, first_name, last_name, email, phone,
                       last_login
                FROM users WHERE id = :uid
            """),
            {"uid": venue_owner}
        ).mappings().first()
        
        if owner_info:
            users_list.insert(0, {
                "entity_user_id": None,
                "user_id": owner_info['user_id'],
                "role": "owner",
                "created_at": None,
                "first_name": owner_info['first_name'],
                "last_name": owner_info['last_name'],
                "email": owner_info['email'],
                "phone": owner_info['phone'],
                "last_login": owner_info['last_login'],
            })
    
    # Also include pending/declined invitations
    invitations = db.execute(
        text("""
            SELECT ei.id, ei.invited_email, ei.status, ei.token, ei.created_at,
                   -- 2026-11-16: did a browser open the invitation page?
                   ei.first_opened_at, ei.last_opened_at,
                   COALESCE(ei.open_count, 0) AS open_count,
                   u.first_name, u.last_name, u.phone, u.last_login
            FROM entity_invitations ei
            LEFT JOIN users u ON LOWER(u.email) = LOWER(ei.invited_email)
            WHERE ei.entity_type = 'venue' AND ei.entity_id = :vid
            AND ei.status IN ('pending', 'declined')
            ORDER BY ei.created_at DESC
        """),
        {"vid": venue_id}
    ).mappings().all()
    
    for inv in invitations:
        if not any(u.get('email', '').lower() == inv['invited_email'].lower() for u in users_list):
            users_list.append({
                "entity_user_id": None,
                "user_id": None,
                "role": inv['status'],
                "created_at": inv['created_at'],
                "first_name": inv['first_name'],
                "last_name":  inv['last_name'],
                "email": inv['invited_email'],
                "phone": inv['phone'],
                "last_login": inv['last_login'],
                "invitation_id": inv['id'],
                "invitation_token": inv['token'],
                # What the Users tab's "Email Clicked" column reads. It
                # says one thing only: a browser loaded the invitation
                # page. Not that the mail was opened (no pixel), and not
                # that they signed up.
                "first_opened_at": inv['first_opened_at'],
                "last_opened_at": inv['last_opened_at'],
                "open_count": inv['open_count']
            })
    
    return users_list

# ============================================
# LOOKUP USER BY EMAIL (for invite pre-fill)
# ============================================
@router.get("/api/users/lookup-by-email")
@limiter.limit("20/minute")
def lookup_user_by_email(
    request: Request,
    email: str,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    """Check if an email belongs to an existing GigsFill user and return safe public fields.

    Audit fix (Jun 2026): added 20/min rate limit. Pre-fix, any
    authenticated user could scrape (first_name, last_name, phone)
    for arbitrary emails at unlimited speed — easy PII harvesting
    given a credentials list of emails. 20/min keeps the legitimate
    invite-flow lookup (one call per blur on the email input) working
    while closing the bulk-scrape path.
    """
    if not email or '@' not in email:
        raise HTTPException(400, "Valid email required")
    found = db.execute(
        text("SELECT first_name, last_name, phone FROM users WHERE LOWER(email) = :email"),
        {"email": email.strip().lower()}
    ).mappings().first()
    if not found:
        return {"found": False}
    return {
        "found": True,
        "first_name": found["first_name"] or "",
        "last_name":  found["last_name"]  or "",
        "phone":      found["phone"]      or "",
    }


# ============================================
# INVITE USER TO ENTITY
# ============================================
@router.post("/api/entity-users/artist/{artist_id}/invite")
@limiter.limit(rate_email_send_limit)
async def invite_user_to_artist(
    request: Request,
    artist_id: int,
    data: dict,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    """Invite a user to have access to this artist. Rate-limited 10/min."""
    return await _invite_user_to_entity('artist', artist_id, data, user, db)

@router.post("/api/entity-users/venue/{venue_id}/invite")
@limiter.limit(rate_email_send_limit)
async def invite_user_to_venue(
    request: Request,
    venue_id: int,
    data: dict,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    """Invite a user to have access to this venue. Rate-limited 10/min."""
    return await _invite_user_to_entity('venue', venue_id, data, user, db)

# ─── Multi-invite (2026-07-25) ─────────────────────────────────────────────
# Sends one invitation email per parsed address, all sharing the same
# personal message. Emails that hit soft errors (already-member,
# already-pending, bad format) are counted into the summary but don't
# abort the batch — the modal shows a per-status breakdown.
@router.post("/api/entity-users/artist/{artist_id}/invite-multiple")
@limiter.limit(rate_email_send_limit)
async def invite_multiple_users_to_artist(
    request: Request,
    artist_id: int,
    data: dict,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    return await _invite_multiple_users_to_entity('artist', artist_id, data, user, db)


@router.post("/api/entity-users/venue/{venue_id}/invite-multiple")
@limiter.limit(rate_email_send_limit)
async def invite_multiple_users_to_venue(
    request: Request,
    venue_id: int,
    data: dict,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    return await _invite_multiple_users_to_entity('venue', venue_id, data, user, db)


async def _invite_multiple_users_to_entity(entity_type: str, entity_id: int, data: dict, user, db):
    """Parse emails from a single string (comma / space / newline / semicolon
    separated), invite each one via the shared single-invite path, and return
    aggregate counters. Personal message is passed to each recipient's email.
    """
    import re

    # 2026-11-18, found by the stranger sweep. This had no gate of its own:
    # it validated the email list, then looped into the single-invite path,
    # which checks access per address. So a caller with no access to the
    # entity got `200 {"ok": true}` with every address counted under
    # `other_errors_count` -- nothing was created and nothing was sent, but
    # the answer was a success and the only thing standing between a
    # stranger and the invite table was an error handler inside the loop.
    # Gated here, before any work, with the same check the single invite
    # makes. The per-address check stays: it is what catches an entity that
    # is tombstoned or changes hands mid-batch.
    entity = db.execute(
        text(("SELECT id, user_id FROM artists WHERE id = :eid"
              if entity_type == 'artist' else
              "SELECT id, user_id FROM venues WHERE id = :eid")),
        {"eid": entity_id}
    ).mappings().first()
    if not entity:
        raise HTTPException(404, f"{entity_type.capitalize()} not found")
    _has_access = db.execute(
        text("""SELECT 1 FROM entity_users
                 WHERE entity_type = :etype AND entity_id = :eid
                   AND user_id = :uid"""),
        {"etype": entity_type, "eid": entity_id, "uid": user.id}
    ).scalar()
    if not _has_access and entity['user_id'] != user.id:
        raise HTTPException(403, f"You don't have access to this {entity_type}")

    raw = str(data.get('emails', '') or '').strip()
    personal_message = str(data.get('personal_message', '') or '').strip()[:1000]
    if not raw:
        raise HTTPException(400, "Enter at least one email address")

    # Split on any run of comma / semicolon / whitespace / newline.
    # De-dupe case-insensitively while preserving first-seen order.
    tokens = [t.strip() for t in re.split(r'[,;\s]+', raw) if t.strip()]
    seen = set()
    emails = []
    invalid = []
    for t in tokens:
        lc = t.lower()
        if lc in seen:
            continue
        seen.add(lc)
        if '@' in t and '.' in t.split('@', 1)[-1]:
            emails.append(t)
        else:
            invalid.append(t)

    if not emails:
        raise HTTPException(400, "No valid email addresses found")

    results = {"sent": [], "already_member": [], "already_pending": [],
               "email_failed": [], "other_errors": [], "invalid": invalid}

    for email in emails:
        try:
            r = await _invite_user_to_entity(
                entity_type, entity_id,
                {"email": email, "personal_message": personal_message},
                user, db
            )
            # Single-invite returns either "sent" or "email failed" text —
            # bucket accordingly so the UI can surface soft failures.
            msg = str(r.get("message", "")).lower() if isinstance(r, dict) else ""
            if "email failed" in msg or "email delivery failed" in msg:
                results["email_failed"].append(email)
            else:
                results["sent"].append(email)
        except HTTPException as he:
            detail = str(he.detail or "").lower()
            if "already assigned" in detail or "already the owner" in detail:
                results["already_member"].append(email)
            elif "already pending" in detail:
                results["already_pending"].append(email)
            else:
                results["other_errors"].append({"email": email, "error": str(he.detail)})
        except Exception as e:
            logger.error(f"Multi-invite failed for {email}: {e}")
            results["other_errors"].append({"email": email, "error": "server error"})

    return {
        "ok": True,
        "sent_count": len(results["sent"]),
        "already_member_count": len(results["already_member"]),
        "already_pending_count": len(results["already_pending"]),
        "email_failed_count": len(results["email_failed"]),
        "invalid_count": len(results["invalid"]),
        "other_errors_count": len(results["other_errors"]),
        "details": results,
    }


@router.post("/api/entity-invitations/{invitation_id}/reinvite")
@limiter.limit(rate_email_send_limit)
async def reinvite_user(
    request: Request,
    invitation_id: int,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    """Re-send an invitation (for pending or declined invitations)"""
    # Get the invitation
    invitation = db.execute(
        text("SELECT * FROM entity_invitations WHERE id = :iid"),
        {"iid": invitation_id}
    ).mappings().first()
    
    if not invitation:
        raise HTTPException(404, "Invitation not found")
    
    # Verify user has access to this entity
    entity_type = invitation['entity_type']
    entity_id = invitation['entity_id']
    
    # Safe table selection — never interpolate user input into SQL identifiers
    if entity_type == 'artist':
        owner_id = db.execute(
            text("SELECT user_id FROM artists WHERE id = :eid"),
            {"eid": entity_id}
        ).scalar()
    elif entity_type == 'venue':
        owner_id = db.execute(
            text("SELECT user_id FROM venues WHERE id = :eid"),
            {"eid": entity_id}
        ).scalar()
    else:
        raise HTTPException(400, "Invalid entity type")
    
    access = db.execute(
        text("SELECT 1 FROM entity_users WHERE entity_type = :etype AND entity_id = :eid AND user_id = :uid"),
        {"etype": entity_type, "eid": entity_id, "uid": user.id}
    ).scalar()
    
    if not access and owner_id != user.id:
        raise HTTPException(403, "Access denied")
    
    # Generate new token
    new_token = secrets.token_urlsafe(32)
    
    # Update invitation: reset to pending, new token
    db.execute(
        text("""
            UPDATE entity_invitations 
            SET status = 'pending', token = :token, responded_at = NULL, created_at = CURRENT_TIMESTAMP
            WHERE id = :iid
        """),
        {"token": new_token, "iid": invitation_id}
    )
    db.commit()
    
    # Get inviter info
    inviter = db.execute(
        text("SELECT first_name, last_name FROM users WHERE id = :uid"),
        {"uid": user.id}
    ).mappings().first()
    
    inviter_name = f"{inviter['first_name']} {inviter['last_name']}"
    
    # Send email using template
    email_service = EmailService(db)
    _send_invitation_email(email_service, invitation['invited_email'], inviter_name, invitation['entity_name'], entity_type, new_token)
    
    # Also update notification for existing users
    existing_user = db.execute(
        text("SELECT id FROM users WHERE LOWER(email) = LOWER(:email)"),
        {"email": invitation['invited_email']}
    ).scalar()
    
    if existing_user:
        inviter_name = f"{inviter['first_name']} {inviter['last_name']}"
        try:
            db.execute(
                text("""
                    INSERT INTO notifications (user_id, notification_type, title, message, entity_type, entity_id, action_token, created_at)
                    VALUES (:uid, 'entity_invite', :title, :msg, :etype, :eid, :token, CURRENT_TIMESTAMP)
                """),
                {
                    "uid": existing_user,
                    "title": f"Invitation to manage {invitation['entity_name']}",
                    "msg": f"{inviter_name} has invited you to manage {entity_type} '{invitation['entity_name']}'",
                    "etype": entity_type,
                    "eid": entity_id,
                    "token": new_token
                }
            )
            db.commit()
        except Exception:
            db.rollback()
    
    return {"ok": True, "message": "Invitation re-sent successfully"}


def _site_base_url(db) -> str:
    """Look up the canonical site URL from platform_settings.
    Audit fix (May 2026 part 5): centralizes the lookup so invitation links
    don't hardcode gigsfill.com — staging/custom-domain deploys would otherwise
    point invitees at production."""
    try:
        row = db.execute(text("SELECT setting_value FROM platform_settings WHERE setting_key='site_url' LIMIT 1")).first()
        if row and row[0] and "127.0.0.1" not in row[0] and "localhost" not in row[0]:
            return row[0].strip().rstrip("/")
        row = db.execute(text("SELECT setting_value FROM platform_settings WHERE setting_key='base_url' LIMIT 1")).first()
        if row and row[0] and "127.0.0.1" not in row[0] and "localhost" not in row[0]:
            return row[0].strip().rstrip("/")
    except Exception:
        pass
    return "https://gigsfill.com"


def _send_invitation_email(email_service, to_email, inviter_name, entity_name, entity_type, token, personal_message: str = ""):
    """Send invitation email using the entity_invitation template.

    personal_message (added 2026-07-25) is an optional free-text note from the
    inviter — used by the multi-invite flow so the same message goes to every
    recipient. Rendered inside a callout block if non-empty; the block collapses
    to nothing when empty because the template uses {{personal_message_block}}.
    """
    import sys
    if not email_service.enabled:
        logger.info(f"Email service not enabled")
        return False

    template = email_service.get_template('entity_invitation')
    if not template:
        logger.info(f"entity_invitation template not found in DB")
        return False

    base_url = _site_base_url(email_service.db)
    msg = (personal_message or "").strip()
    if msg:
        # Escape HTML in the user-provided message so pasted <>&" don't break
        # the template. Newlines → <br> so multi-line messages render.
        import html as _html
        safe_msg = _html.escape(msg).replace('\n', '<br>')
        personal_block = (
            '<div style="margin:0 0 20px 0;padding:14px 18px;background:#f9fafb;'
            'border-left:3px solid #7c3aed;border-radius:4px;font-size:14px;'
            'line-height:1.55;color:#374151;font-style:italic;">'
            '<div style="font-size:11px;font-weight:600;text-transform:uppercase;'
            'letter-spacing:0.04em;color:#7c3aed;margin-bottom:6px;font-style:normal;">'
            'Personal note from ' + _html.escape(inviter_name) + '</div>'
            + safe_msg + '</div>'
        )
    else:
        personal_block = ''
    variables = {
        'inviter_name': inviter_name,
        'entity_name': entity_name,
        'entity_type': entity_type,
        'accept_url': f"{base_url}/app/invited_user_create_user.html?token={token}",
        'decline_url': f"{base_url}/app/invited_user_declined.html?token={token}",
        'personal_message_block': personal_block,
    }

    subject = email_service.render_template(template['subject'], variables)
    body = email_service.render_template(template['body'], variables)

    # Audit fix (May 2026 part 10e): route through EmailService._send_raw_email
    # (which uses the shared _smtp_send helper) instead of a hand-rolled SMTP
    # block. The inline version called starttls() unconditionally with no
    # preceding ehlo() and no fault tolerance — fragile against the production
    # SMTP server on port 26. _smtp_send does ehlo() + best-effort starttls,
    # the exact path the working recommend/notification emails use. This is
    # why invitations silently failed to deliver while other emails worked.
    try:
        return email_service._send_raw_email(
            to_email=to_email, subject=subject, html_body=body,
            template_key='entity_invitation')
    except Exception as e:
        logger.error(f"Invitation email send failed to {to_email}: {e}")
        return False


async def _invite_user_to_entity(entity_type: str, entity_id: int, data: dict, user, db):
    """Common logic for inviting a user to an entity.

    Optional data['personal_message'] (2026-07-25) is a free-text note the
    inviter typed into the multi-invite modal. Threaded through to the
    email template so every recipient in a batch sees the same note.
    """

    invited_email = data.get('email', '').strip().lower()
    personal_message = str(data.get('personal_message', '') or '').strip()[:1000]
    
    if not invited_email:
        raise HTTPException(400, "Email address is required")
    
    # Validate email format
    if '@' not in invited_email or '.' not in invited_email:
        raise HTTPException(400, "Invalid email address")
    
    # Get entity info (NOTE: venues use venue_name, artists use name)
    if entity_type == 'artist':
        entity = db.execute(
            text("SELECT id, name, user_id FROM artists WHERE id = :eid"),
            {"eid": entity_id}
        ).mappings().first()
    else:
        entity = db.execute(
            text("SELECT id, venue_name as name, user_id FROM venues WHERE id = :eid"),
            {"eid": entity_id}
        ).mappings().first()
    
    if not entity:
        raise HTTPException(404, f"{entity_type.capitalize()} not found")
    
    # Verify user has access to this entity
    access_check = db.execute(
        text("""
            SELECT 1 FROM entity_users 
            WHERE entity_type = :etype AND entity_id = :eid AND user_id = :uid
        """),
        {"etype": entity_type, "eid": entity_id, "uid": user.id}
    ).scalar()
    
    if not access_check and entity['user_id'] != user.id:
        raise HTTPException(403, f"You don't have access to this {entity_type}")
    
    # Check if the invited email is the entity owner
    owner_email = db.execute(
        text("SELECT email FROM users WHERE id = :uid"),
        {"uid": entity['user_id']}
    ).scalar()
    
    if owner_email and owner_email.lower() == invited_email:
        raise HTTPException(400, f"This user is already the owner of this {entity_type}")
    
    # Check if email already has access via entity_users
    existing_access = db.execute(
        text("""
            SELECT u.id, u.email FROM users u
            JOIN entity_users eu ON u.id = eu.user_id
            WHERE eu.entity_type = :etype AND eu.entity_id = :eid
            AND LOWER(u.email) = :email
        """),
        {"etype": entity_type, "eid": entity_id, "email": invited_email}
    ).mappings().first()
    
    if existing_access:
        raise HTTPException(400, f"This user is already assigned to this {entity_type}")
    
    # Check if the invited email is an existing GigsFill user
    existing_user = db.execute(
        text("SELECT id, first_name, last_name, email FROM users WHERE LOWER(email) = :email"),
        {"email": invited_email}
    ).mappings().first()
    
    # Get inviter info
    inviter = db.execute(
        text("SELECT first_name, last_name FROM users WHERE id = :uid"),
        {"uid": user.id}
    ).mappings().first()
    
    inviter_name = f"{inviter['first_name']} {inviter['last_name']}"
    
    if existing_user:
        # User exists in GigsFill - check for pending invitation first
        pending = db.execute(
            text("""
                SELECT id FROM entity_invitations 
                WHERE entity_type = :etype AND entity_id = :eid 
                AND LOWER(invited_email) = :email AND status = 'pending'
            """),
            {"etype": entity_type, "eid": entity_id, "email": invited_email}
        ).scalar()
        
        if pending:
            raise HTTPException(400, "An invitation is already pending for this user")
        
        # Generate token for email link
        token = secrets.token_urlsafe(32)
        
        # Create invitation record
        db.execute(
            text("""
                INSERT INTO entity_invitations 
                (entity_type, entity_id, entity_name, invited_email, invited_by_user_id,
                 inviter_first_name, inviter_last_name, token, status)
                VALUES (:etype, :eid, :ename, :email, :uid, :fname, :lname, :token, 'pending')
            """),
            {
                "etype": entity_type,
                "eid": entity_id,
                "ename": entity['name'],
                "email": invited_email,
                "uid": user.id,
                "fname": inviter['first_name'],
                "lname": inviter['last_name'],
                "token": token
            }
        )
        db.commit()
        
        # Initialize email service BEFORE notification insert (session is clean here)
        email_service = EmailService(db)
        
        # Create notification for existing user
        try:
            notification_message = f"{inviter_name} has invited you to manage {entity_type} '{entity['name']}'"
            db.execute(
                text("""
                    INSERT INTO notifications (user_id, notification_type, title, message, entity_type, entity_id, action_token, created_at)
                    VALUES (:uid, 'entity_invite', :title, :msg, :etype, :eid, :token, CURRENT_TIMESTAMP)
                """),
                {
                    "uid": existing_user['id'],
                    "title": f"Invitation to manage {entity['name']}",
                    "msg": notification_message,
                    "etype": entity_type,
                    "eid": entity_id,
                    "token": token
                }
            )
            db.commit()
        except Exception as e:
            db.rollback()
            # Columns might not exist yet - try simpler insert
            try:
                db.execute(
                    text("""
                        INSERT INTO notifications (user_id, notification_type, title, message, created_at, entity_type, entity_id)
                        VALUES (:uid, 'entity_invite', :title, :msg, CURRENT_TIMESTAMP, :etype, :eid)
                    """),
                    {
                        "uid": existing_user['id'],
                        "title": f"Invitation to manage {entity['name']}",
                        "msg": notification_message,
                        "etype": entity_type,
                        "eid": entity_id
                    }
                )
                db.commit()
            except Exception as e2:
                db.rollback()
                import sys
                logger.error(f"Notification insert failed: {e2}")
        
        # Send email using pre-initialized service.
        # Audit fix (May 2026 part 10e): surface the actual send result instead
        # of always claiming "sent via email". The existing user still gets the
        # in-app notification regardless, so the invite is never lost.
        sent = _send_invitation_email(email_service, invited_email, inviter_name, entity['name'], entity_type, token, personal_message)
        if sent:
            return {"ok": True, "message": "Invitation sent (user notified in app and via email)"}
        return {"ok": True, "message": "Invitation created and user notified in app; email delivery failed — they can still accept from their notifications."}
    
    else:
        # New user - create invitation and send email
        # Check for pending invitation
        pending = db.execute(
            text("""
                SELECT id FROM entity_invitations 
                WHERE entity_type = :etype AND entity_id = :eid 
                AND LOWER(invited_email) = :email AND status = 'pending'
            """),
            {"etype": entity_type, "eid": entity_id, "email": invited_email}
        ).scalar()
        
        if pending:
            raise HTTPException(400, "An invitation is already pending for this email")
        
        # Generate unique token
        token = secrets.token_urlsafe(32)
        
        # Create invitation record
        db.execute(
            text("""
                INSERT INTO entity_invitations 
                (entity_type, entity_id, entity_name, invited_email, invited_by_user_id,
                 inviter_first_name, inviter_last_name, token, status)
                VALUES (:etype, :eid, :ename, :email, :uid, :fname, :lname, :token, 'pending')
            """),
            {
                "etype": entity_type,
                "eid": entity_id,
                "ename": entity['name'],
                "email": invited_email,
                "uid": user.id,
                "fname": inviter['first_name'],
                "lname": inviter['last_name'],
                "token": token
            }
        )
        db.commit()
        
        # Send invitation email
        email_service = EmailService(db)
        sent = _send_invitation_email(email_service, invited_email, inviter_name, entity['name'], entity_type, token, personal_message)

        if sent:
            return {"ok": True, "message": "Invitation sent successfully"}
        elif not email_service.enabled:
            return {"ok": True, "message": "Invitation created (email service not configured)", "token": token}
        else:
            return {"ok": True, "message": "Invitation created but email failed to send", "token": token}

# ============================================
# REMOVE USER FROM ENTITY
# ============================================
@router.delete("/api/entity-users/artist/{artist_id}/remove/{target_user_id}")
def remove_user_from_artist(
    artist_id: int,
    target_user_id: int,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    """Remove a user's access to an artist"""
    return _remove_user_from_entity('artist', artist_id, target_user_id, user, db)

@router.delete("/api/entity-users/venue/{venue_id}/remove/{target_user_id}")
def remove_user_from_venue(
    venue_id: int,
    target_user_id: int,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    """Remove a user's access to a venue"""
    return _remove_user_from_entity('venue', venue_id, target_user_id, user, db)

def _remove_user_from_entity(entity_type: str, entity_id: int, target_user_id: int, user, db):
    """Common logic for removing a user from an entity"""
    
    # Get original ownership
    if entity_type == 'artist':
        owner_id = db.execute(
            text("SELECT user_id FROM artists WHERE id = :eid"),
            {"eid": entity_id}
        ).scalar()
    else:
        owner_id = db.execute(
            text("SELECT user_id FROM venues WHERE id = :eid"),
            {"eid": entity_id}
        ).scalar()
    
    # Cannot remove the original owner
    if target_user_id == owner_id:
        raise HTTPException(400, "Cannot remove the original owner")
    
    # If removing yourself (and you're not the owner), allow it
    if target_user_id == user.id:
        # Just remove and return
        result = db.execute(
            text("""
                DELETE FROM entity_users 
                WHERE entity_type = :etype AND entity_id = :eid AND user_id = :target_uid
            """),
            {"etype": entity_type, "eid": entity_id, "target_uid": target_user_id}
        )
        db.commit()
        
        if result.rowcount == 0:
            raise HTTPException(404, "User not found in this entity")
        
        return {"ok": True, "message": "You have been removed from this " + entity_type, "removed_self": True}
    
    # Otherwise, verify current user has access to remove others.
    # Audit fix (Jul 2026): previous check accepted ANY entity_users
    # row as authorization, which meant a low-tier team member (e.g.
    # role='staff') could kick out other team members. Now: only the
    # original owner OR an entity_users row with role='owner'/'admin'
    # can remove OTHER users.
    access_check = db.execute(
        text("""
            SELECT role FROM entity_users
            WHERE entity_type = :etype AND entity_id = :eid AND user_id = :uid
        """),
        {"etype": entity_type, "eid": entity_id, "uid": user.id}
    ).scalar()

    _requester_role = (access_check or "").strip().lower()
    _is_manager_role = _requester_role in ("owner", "admin", "manager")
    if owner_id != user.id and not _is_manager_role:
        raise HTTPException(403,
            f"You don't have permission to remove users from this {entity_type}. "
            f"Only the original owner or a manager-level team member can remove others.")
    
    # Remove user access
    result = db.execute(
        text("""
            DELETE FROM entity_users 
            WHERE entity_type = :etype AND entity_id = :eid AND user_id = :target_uid
        """),
        {"etype": entity_type, "eid": entity_id, "target_uid": target_user_id}
    )
    db.commit()
    
    if result.rowcount == 0:
        raise HTTPException(404, "User not found in this entity")
    
    return {"ok": True, "message": "User removed successfully"}


# ============================================
# REVOKE PENDING/DECLINED INVITATION
# ============================================
# Jul 22 2026: Users tab trash icon on non-accepted rows fires this
# endpoint. Same auth model as remove_user: original owner OR a
# manager-level entity_users row can revoke. Deletes the invitation
# row so any link in the invited email stops resolving (frontend of
# the invite-accept flow returns 404 for missing tokens).
@router.delete("/api/entity-users/artist/{artist_id}/invitations/{invitation_id}")
def revoke_artist_invitation(artist_id: int, invitation_id: int,
                              user=Depends(get_current_user), db=Depends(get_db)):
    return _revoke_invitation('artist', artist_id, invitation_id, user, db)

@router.delete("/api/entity-users/venue/{venue_id}/invitations/{invitation_id}")
def revoke_venue_invitation(venue_id: int, invitation_id: int,
                             user=Depends(get_current_user), db=Depends(get_db)):
    return _revoke_invitation('venue', venue_id, invitation_id, user, db)

def _revoke_invitation(entity_type: str, entity_id: int, invitation_id: int, user, db):
    """Delete a pending or declined invitation row after verifying the
    requester has manager-level access to the entity."""
    # Owner check (same pattern as remove_user)
    if entity_type == 'artist':
        owner_id = db.execute(
            text("SELECT user_id FROM artists WHERE id = :eid"),
            {"eid": entity_id}
        ).scalar()
    else:
        owner_id = db.execute(
            text("SELECT user_id FROM venues WHERE id = :eid"),
            {"eid": entity_id}
        ).scalar()
    _role = (db.execute(
        text("""
            SELECT role FROM entity_users
            WHERE entity_type = :etype AND entity_id = :eid AND user_id = :uid
        """),
        {"etype": entity_type, "eid": entity_id, "uid": user.id}
    ).scalar() or "").strip().lower()
    _is_manager = _role in ("owner", "admin", "manager")
    if owner_id != user.id and not _is_manager:
        raise HTTPException(403,
            f"You don't have permission to revoke invitations for this {entity_type}.")

    # Verify the invitation belongs to this entity (defense in depth —
    # can't revoke invitations from other entities by guessing IDs).
    inv = db.execute(
        text("""
            SELECT id, invited_email FROM entity_invitations
             WHERE id = :iid AND entity_type = :etype AND entity_id = :eid
        """),
        {"iid": invitation_id, "etype": entity_type, "eid": entity_id}
    ).mappings().first()
    if not inv:
        raise HTTPException(404, "Invitation not found for this entity")

    db.execute(text("DELETE FROM entity_invitations WHERE id = :iid"),
               {"iid": invitation_id})
    db.commit()
    return {"ok": True, "message": f"Revoked invitation for {inv['invited_email']}"}


# ============================================
# TRANSFER OWNERSHIP
# ============================================
# Jul 22 2026: two paths — owner self-serve (must transfer TO an existing
# team member) and admin override (can pick ANY user). Both wrap the same
# helper so behavior stays identical: entity row's user_id flips, old
# owner keeps access as `admin` team member, new owner shown as `owner`.
#
# Historical rows (transactions, reviews, tax_1099s, invoices) are NOT
# reassigned — they reflect who owned the entity AT THE TIME. Only the
# live ownership pointer moves.

def _clear_payment_settings(db, entity_type: str, entity_id: int,
                            actor_user_id: int):
    """Drop the entity's payment setting as part of an ownership transfer.

    2026-11-17, the owner: *"transferring, it's fine to keep payment settings.
    maybe we can add that as an option when transferring... default to leave
    as is?"* -- so this runs only when the box is ticked, and leaving it alone
    stays the default.

    Keeping them is the right default because the settings describe the act or
    the venue, not the person: a band whose manager hands the account over is
    still paid into the same bank. But handing over an act whose payouts land
    in YOUR bank is the one case where carrying them across is wrong, and
    until today there was no way to say so.

    Refuses outright, changing nothing, if money is still moving -- the sweeps
    read these columns when they run, so clearing one mid-flight strands a
    payout or fails a charge. The transfer itself is never blocked: untick the
    box and it goes through.
    """
    from backend.services.money_in_flight import (unsent_artist_payouts,
                                                  uncharged_venue_charges)
    if entity_type == 'artist':
        if unsent_artist_payouts(db, entity_id):
            raise HTTPException(
                409,
                "This act has a payout that hasn't gone out yet, so its "
                "payout account can't be cleared — transfer without clearing "
                "it, or wait until the payout lands.")
        db.execute(text("""
            UPDATE entity_payment_settings
               SET stripe_connect_account_id = NULL,
                   stripe_connect_onboarding_complete = 0,
                   previous_stripe_connect_account_id =
                       COALESCE(stripe_connect_account_id,
                                previous_stripe_connect_account_id),
                   updated_at = :now
             WHERE entity_type = 'artist' AND entity_id = :ei"""),
            {"ei": entity_id, "now": utcnow_naive()})
        logger.info("[TRANSFER] artist %s payout account cleared by user %s; "
                    "previous account kept on the row", entity_id,
                    actor_user_id)
        return "The payout account was cleared — the new owner sets up their own."

    if uncharged_venue_charges(db, entity_id):
        raise HTTPException(
            409,
            "This venue has a charge that hasn't been taken yet, so its card "
            "can't be removed — transfer without clearing it, or wait until "
            "the charge goes through.")
    db.execute(text("""
        UPDATE entity_payment_settings
           SET stripe_payment_method_id = NULL, updated_at = :now
         WHERE entity_type = 'venue' AND entity_id = :ei"""),
        {"ei": entity_id, "now": utcnow_naive()})
    # A venue with no card is hidden from public search — but only where a
    # card is actually required of it, so a demo or free-trial venue is not
    # quietly taken off the map. The reason string is one of
    # NO_CARD_SUSPENSION_REASONS so `clear_no_card_suspension` can lift it.
    try:
        from backend.services.billing_mode import card_required
        if card_required(db, entity_id):
            # `WHERE payment_status != 'suspended'` is the whole of it
            # (2026-11-18 audit): a venue can already be suspended for
            # something STRONGER -- "Payment failed: ..." from the charge
            # sweep, or "Self-pay platform fees unpaid: ..." from the
            # monthly billing. Neither is in NO_CARD_SUSPENSION_REASONS, so
            # neither can be lifted by `clear_no_card_suspension`. Writing
            # 'Payment card removed' over one of them would hand it a reason
            # it IS allowed to lift, and a venue that owes money would come
            # back to life the next time a trial started. The stronger
            # reason stays; the card is gone either way.
            db.execute(text("""
                UPDATE venues
                   SET payment_status = 'suspended',
                       payment_suspended_at = :now,
                       payment_suspension_reason = 'Payment card removed'
                 WHERE id = :ei
                   AND COALESCE(payment_status, 'active') != 'suspended'"""),
                {"ei": entity_id, "now": utcnow_naive()})
    except Exception as e:
        logger.warning("[TRANSFER] venue %s suspension after card clear: %s",
                       entity_id, e)
    logger.info("[TRANSFER] venue %s card cleared by user %s", entity_id,
                actor_user_id)
    return "The saved card was removed — the new owner adds their own."


def _do_transfer_owner(db, entity_type: str, entity_id: int,
                        new_owner_user_id: int, actor_user_id: int,
                        clear_payment_settings: bool = False):
    """Shared transfer logic. Caller must have already auth'd the actor."""
    if entity_type not in ('artist', 'venue'):
        raise HTTPException(400, "entity_type must be 'artist' or 'venue'")

    # Fetch current state
    if entity_type == 'artist':
        row = db.execute(
            text("SELECT id, user_id, name FROM artists WHERE id = :i AND deleted_at IS NULL"),
            {"i": entity_id}
        ).mappings().first()
    else:
        row = db.execute(
            text("SELECT id, user_id, venue_name AS name FROM venues WHERE id = :i AND deleted_at IS NULL"),
            {"i": entity_id}
        ).mappings().first()
    if not row:
        raise HTTPException(404, f"{entity_type.title()} not found")
    old_owner_id = row["user_id"]
    if old_owner_id == new_owner_user_id:
        raise HTTPException(400, "That user is already the owner.")

    # Confirm the new owner exists (defense — user may have been deleted
    # between the picker rendering and the submit).
    new_owner = db.execute(
        text("SELECT id, email FROM users WHERE id = :u"),
        {"u": new_owner_user_id}
    ).mappings().first()
    if not new_owner:
        raise HTTPException(404, "New owner user not found")

    # 0) Payment settings, if asked for. FIRST, because it is the only step
    # that can refuse: it raises before writing anything, so a refusal leaves
    # the transfer undone rather than half done.
    payment_note = None
    if clear_payment_settings:
        payment_note = _clear_payment_settings(db, entity_type, entity_id,
                                               actor_user_id)

    # 1) Move the ownership pointer
    if entity_type == 'artist':
        db.execute(text("UPDATE artists SET user_id = :u WHERE id = :i"),
                   {"u": new_owner_user_id, "i": entity_id})
    else:
        db.execute(text("UPDATE venues  SET user_id = :u WHERE id = :i"),
                   {"u": new_owner_user_id, "i": entity_id})

    # 2) Demote the old owner in entity_users to `admin` (or insert them
    # as admin if they weren't already listed). Preserves their access
    # so they don't get locked out of an entity they built.
    if old_owner_id and old_owner_id != new_owner_user_id:
        _existing_old = db.execute(text("""
            SELECT id FROM entity_users
             WHERE entity_type = :et AND entity_id = :ei AND user_id = :uid
        """), {"et": entity_type, "ei": entity_id, "uid": old_owner_id}).scalar()
        if _existing_old:
            db.execute(text("""
                UPDATE entity_users SET role = 'admin'
                 WHERE entity_type = :et AND entity_id = :ei AND user_id = :uid
            """), {"et": entity_type, "ei": entity_id, "uid": old_owner_id})
        else:
            db.execute(text("""
                INSERT INTO entity_users (entity_type, entity_id, user_id, role, added_by_user_id, created_at)
                VALUES (:et, :ei, :uid, 'admin', :actor, CURRENT_TIMESTAMP)
            """), {"et": entity_type, "ei": entity_id, "uid": old_owner_id, "actor": actor_user_id})

    # 3) Promote the new owner to 'owner' in entity_users (upsert). Their
    # access via venues.user_id is already live from step 1; this is
    # cosmetic (the "Owner" badge in the Users tab reads from role).
    _existing_new = db.execute(text("""
        SELECT id FROM entity_users
         WHERE entity_type = :et AND entity_id = :ei AND user_id = :uid
    """), {"et": entity_type, "ei": entity_id, "uid": new_owner_user_id}).scalar()
    if _existing_new:
        db.execute(text("""
            UPDATE entity_users SET role = 'owner'
             WHERE entity_type = :et AND entity_id = :ei AND user_id = :uid
        """), {"et": entity_type, "ei": entity_id, "uid": new_owner_user_id})
    else:
        db.execute(text("""
            INSERT INTO entity_users (entity_type, entity_id, user_id, role, added_by_user_id, created_at)
            VALUES (:et, :ei, :uid, 'owner', :actor, CURRENT_TIMESTAMP)
        """), {"et": entity_type, "ei": entity_id, "uid": new_owner_user_id, "actor": actor_user_id})

    db.commit()
    message = f"Ownership of {row['name']} transferred to {new_owner['email']}."
    if payment_note:
        message += " " + payment_note
    return {
        "ok": True,
        "message": message,
        "payment_settings_cleared": bool(payment_note),
        "entity_type": entity_type, "entity_id": entity_id,
        "old_owner_id": old_owner_id, "new_owner_id": new_owner_user_id,
    }


# Owner-only self-serve. The requester must be the CURRENT owner
# (venues.user_id / artists.user_id). Target user MUST be an existing
# entity_users team member — prevents owner from accidentally handing
# their entity to a random user id.
@router.post("/api/entity-users/artist/{artist_id}/transfer-owner")
def transfer_artist_owner_self(artist_id: int, data: dict,
                                user=Depends(get_current_user), db=Depends(get_db)):
    return _transfer_owner_self('artist', artist_id, data, user, db)

@router.post("/api/entity-users/venue/{venue_id}/transfer-owner")
def transfer_venue_owner_self(venue_id: int, data: dict,
                               user=Depends(get_current_user), db=Depends(get_db)):
    return _transfer_owner_self('venue', venue_id, data, user, db)

def _transfer_owner_self(entity_type: str, entity_id: int, data: dict, user, db):
    new_owner_id = int(data.get("new_owner_user_id") or 0)
    if not new_owner_id:
        raise HTTPException(400, "new_owner_user_id required")
    # Requester must be the current owner
    if entity_type == 'artist':
        cur_owner = db.execute(
            text("SELECT user_id FROM artists WHERE id = :i AND deleted_at IS NULL"),
            {"i": entity_id}).scalar()
    else:
        cur_owner = db.execute(
            text("SELECT user_id FROM venues WHERE id = :i AND deleted_at IS NULL"),
            {"i": entity_id}).scalar()
    if cur_owner != user.id:
        raise HTTPException(403, "Only the current owner can transfer ownership.")
    # Target must already be a team member (safety guard against typos)
    is_team = db.execute(text("""
        SELECT 1 FROM entity_users
         WHERE entity_type = :et AND entity_id = :ei AND user_id = :uid
    """), {"et": entity_type, "ei": entity_id, "uid": new_owner_id}).scalar()
    if not is_team:
        raise HTTPException(400,
            f"New owner must already be a team member on this {entity_type}. "
            f"Invite them first, then transfer.")
    return _do_transfer_owner(
        db, entity_type, entity_id, new_owner_id, user.id,
        clear_payment_settings=bool(data.get("clear_payment_settings")))


# ============================================
# HANDLE INVITATION RESPONSES
# ============================================
def _record_invitation_open(db, invitation_id, request):
    """Note that a browser opened this invitation page.

    2026-11-16, so the Users tab can show who is looking without having
    signed up yet. The owner: "so user can see who is poking around if
    they haven't officially logged in and created an account".

    **Why this endpoint is the right place.** The accept URL points at a
    static page, `invited_user_create_user.html`, which calls this from
    JavaScript. A mail client prefetching the link, or a corporate link
    scanner following it, fetches that HTML and never runs the script --
    so it never arrives here. A bot-shaped user agent is dropped as well,
    belt and braces.

    Three columns rather than a flag: a single open is someone reading it,
    and five opens over two days is the thing the owner actually wants to
    see. Never raises -- a failure to count a view must not break the page
    the invitation is trying to open.
    """
    try:
        from backend.services import traffic_trails
        ua = ""
        try:
            ua = request.headers.get("user-agent", "") if request else ""
        except Exception:
            ua = ""
        if traffic_trails.is_bot(ua):
            return
        now = utcnow_naive()
        db.execute(text("""
            UPDATE entity_invitations
               SET first_opened_at = COALESCE(first_opened_at, :now),
                   last_opened_at = :now,
                   open_count = COALESCE(open_count, 0) + 1
             WHERE id = :iid"""), {"now": now, "iid": invitation_id})
        db.commit()
    except Exception as err:
        logger.warning(f"could not record invitation open for {invitation_id}: {err}")
        try:
            db.rollback()
        except Exception:
            pass


@router.get("/api/invitations/{token}")
def get_invitation_details(token: str, request: Request = None, db=Depends(get_db)):
    """Get invitation details by token"""
    
    invitation = db.execute(
        text("""
            SELECT 
                id, entity_type, entity_id, entity_name, invited_email,
                inviter_first_name, inviter_last_name, status, created_at
            FROM entity_invitations 
            WHERE token = :token
        """),
        {"token": token}
    ).mappings().first()
    
    if not invitation:
        raise HTTPException(404, "Invitation not found")

    _record_invitation_open(db, invitation["id"], request)

    result = dict(invitation)
    
    # Check if invited email already has an account
    existing_user = db.execute(
        text("SELECT id FROM users WHERE LOWER(email) = :email"),
        {"email": invitation['invited_email'].lower()}
    ).scalar()
    
    result['user_exists'] = existing_user is not None
    
    return result

def _check_invitation_fresh(invitation):
    """Audit fix (May 2026 part 5): invitations older than 14 days are expired.
    Reject acceptance so a leaked token from an old email archive can't be
    redeemed years later."""
    from datetime import timedelta
    _created = invitation.get('created_at')
    if _created:
        if isinstance(_created, str):
            try:
                _created = datetime.fromisoformat(_created.replace('Z', '+00:00'))
            except Exception:
                _created = None
        if _created and (utcnow_naive() - _created.replace(tzinfo=None)) > timedelta(days=14):
            raise HTTPException(410, "Invitation has expired. Ask the inviter to send a new one.")


def _verify_entity_exists(db, etype, eid):
    """Audit fix (May 2026 part 5): if the entity (artist/venue) was deleted
    while the invitation was pending, reject acceptance so we don't insert
    orphan entity_users rows that point at non-existent entities."""
    _table = "artists" if etype == "artist" else "venues"
    _exists = db.execute(text(f"SELECT 1 FROM {_table} WHERE id = :eid"), {"eid": eid}).scalar()
    if not _exists:
        raise HTTPException(410, f"The {etype} this invitation was for no longer exists.")


@router.post("/api/invitations/{token}/accept")
@limiter.limit("10/hour")
def accept_invitation(
    request: Request,
    token: str,
    data: dict,
    db=Depends(get_db)
):
    """Accept an invitation and create user account"""

    # Get invitation
    invitation = db.execute(
        text("SELECT * FROM entity_invitations WHERE token = :token"),
        {"token": token}
    ).mappings().first()

    if not invitation:
        raise HTTPException(404, "Invitation not found")

    if invitation['status'] != 'pending':
        raise HTTPException(400, f"Invitation already {invitation['status']}")

    # Audit fix (May 2026 part 5): reject expired tokens and deleted entities.
    _check_invitation_fresh(invitation)
    _verify_entity_exists(db, invitation['entity_type'], invitation['entity_id'])

    # Validate required fields
    first_name = data.get('first_name', '').strip()
    last_name = data.get('last_name', '').strip()
    # Audit fix (May 2026 part 5): IGNORE any email supplied in the request body.
    # Previously the body's `email` was trusted, letting anyone with a leaked
    # invitation token sign up with their own email and silently grant
    # themselves member access to the entity. The token binds the invitation
    # to a specific invited_email — that's the canonical address.
    email = (invitation.get('invited_email') or '').strip().lower()
    phone = data.get('phone', '').strip()
    password = data.get('password', '')

    if not all([first_name, last_name, email, password]):
        raise HTTPException(400, "Missing required fields")

    from backend.routes.auth import validate_password_or_raise
    validate_password_or_raise(password)
    
    # Check if email already exists
    existing = db.execute(
        text("SELECT id FROM users WHERE LOWER(email) = :email"),
        {"email": email}
    ).scalar()
    
    if existing:
        raise HTTPException(400, "An account with this email already exists. Please login instead.")
    
    # Create user account - use bcrypt to match auth.py
    import bcrypt
    salt = bcrypt.gensalt()
    hashed_password = bcrypt.hashpw(password.encode('utf-8'), salt).decode('utf-8')
    
    db.execute(
        text("""
            INSERT INTO users (first_name, last_name, email, phone, password, created_at)
            VALUES (:fname, :lname, :email, :phone, :pw, :created)
        """),
        {
            "fname": first_name,
            "lname": last_name,
            "email": email,
            "phone": phone,
            "pw": hashed_password,
            "created": utcnow_naive()
        }
    )
    db.commit()
    
    # Get new user ID
    new_user_id = db.execute(
        text("SELECT id FROM users WHERE LOWER(email) = :email"),
        {"email": email}
    ).scalar()
    
    # Add user to entity_users
    db.execute(
        text("""
            INSERT INTO entity_users (entity_type, entity_id, user_id, role, added_by_user_id)
            VALUES (:etype, :eid, :uid, 'member', :added_by)
        """),
        {
            "etype": invitation['entity_type'],
            "eid": invitation['entity_id'],
            "uid": new_user_id,
            "added_by": invitation['invited_by_user_id']
        }
    )
    
    # Update invitation status
    db.execute(
        text("""
            UPDATE entity_invitations 
            SET status = 'accepted', responded_at = :now
            WHERE token = :token
        """),
        {"token": token, "now": utcnow_naive()}
    )
    
    # Delete ALL entity_invite notifications for this entity+user
    try:
        db.execute(
            text("""
                DELETE FROM notifications 
                WHERE user_id = :uid AND notification_type = 'entity_invite'
                AND entity_type = :etype AND entity_id = :eid
            """),
            {"uid": new_user_id, "etype": invitation['entity_type'], "eid": invitation['entity_id']}
        )
    except Exception:
        pass
    
    db.commit()
    
    return {
        "ok": True,
        "message": "Account created successfully! You can now login.",
        "entity_type": invitation['entity_type'],
        "entity_name": invitation['entity_name']
    }

@router.post("/api/invitations/{token}/accept-existing")
@limiter.limit("10/hour")
def accept_invitation_existing_user(
    request: Request,
    token: str,
    db=Depends(get_db),
    user=Depends(get_current_user),
):
    """Accept an invitation for a user who already has an account.

    Audit fix (May 2026 part 6): require authentication AND verify the caller's
    email matches the invited address. Previously the endpoint was anonymous
    and bound to whichever account the email pointed at — anyone with the token
    (forwarded email, archive leak) could complete the bind silently without
    consent or audit. Now the legitimate invitee must be logged in.
    """

    # Get invitation
    invitation = db.execute(
        text("SELECT * FROM entity_invitations WHERE token = :token"),
        {"token": token}
    ).mappings().first()

    if not invitation:
        raise HTTPException(404, "Invitation not found")

    # Audit fix (May 2026 part 6): verify caller owns the invited email.
    _invited = (invitation.get("invited_email") or "").strip().lower()
    _caller_email = (getattr(user, "email", "") or "").strip().lower()
    if not _invited or _caller_email != _invited:
        raise HTTPException(
            403,
            "INVITATION_EMAIL_MISMATCH: This invitation was sent to a different "
            "email address. Please log in with the invited account."
        )

    if invitation['status'] != 'pending':
        raise HTTPException(400, f"Invitation already {invitation['status']}")

    # Audit fix (May 2026 part 5): expiry + entity-existence guards.
    _check_invitation_fresh(invitation)
    _verify_entity_exists(db, invitation['entity_type'], invitation['entity_id'])

    # Find the user by the invited email
    existing_user = db.execute(
        text("SELECT id FROM users WHERE LOWER(email) = :email"),
        {"email": invitation['invited_email'].lower()}
    ).scalar()
    
    if not existing_user:
        raise HTTPException(400, "No account found with this email. Please create an account first.")
    
    # Check if user already has access
    existing_access = db.execute(
        text("""
            SELECT 1 FROM entity_users 
            WHERE entity_type = :etype AND entity_id = :eid AND user_id = :uid
        """),
        {"etype": invitation['entity_type'], "eid": invitation['entity_id'], "uid": existing_user}
    ).scalar()
    
    if existing_access:
        raise HTTPException(400, f"You already have access to this {invitation['entity_type']}")
    
    # Add user to entity_users
    db.execute(
        text("""
            INSERT INTO entity_users (entity_type, entity_id, user_id, role, added_by_user_id)
            VALUES (:etype, :eid, :uid, 'member', :added_by)
        """),
        {
            "etype": invitation['entity_type'],
            "eid": invitation['entity_id'],
            "uid": existing_user,
            "added_by": invitation['invited_by_user_id']
        }
    )
    
    # Update invitation status
    db.execute(
        text("""
            UPDATE entity_invitations 
            SET status = 'accepted', responded_at = :now
            WHERE token = :token
        """),
        {"token": token, "now": utcnow_naive()}
    )
    
    # Delete ALL entity_invite notifications for this entity+user (cleans up old re-invite notifications too)
    try:
        db.execute(
            text("""
                DELETE FROM notifications 
                WHERE user_id = :uid AND notification_type = 'entity_invite'
                AND entity_type = :etype AND entity_id = :eid
            """),
            {"uid": existing_user, "etype": invitation['entity_type'], "eid": invitation['entity_id']}
        )
    except Exception:
        pass
    
    db.commit()
    
    return {
        "ok": True,
        "message": f"You now have access to {invitation['entity_name']}!",
        "entity_type": invitation['entity_type'],
        "entity_name": invitation['entity_name'],
        "entity_id": invitation['entity_id']
    }

@router.post("/api/invitations/{token}/decline")
@limiter.limit("10/hour")
def decline_invitation(request: Request, token: str, db=Depends(get_db)):
    """Decline an invitation"""

    # Get invitation
    invitation = db.execute(
        text("SELECT * FROM entity_invitations WHERE token = :token"),
        {"token": token}
    ).mappings().first()

    if not invitation:
        raise HTTPException(404, "Invitation not found")

    if invitation['status'] != 'pending':
        raise HTTPException(400, f"Invitation already {invitation['status']}")
    
    # Update invitation status
    db.execute(
        text("""
            UPDATE entity_invitations 
            SET status = 'declined', responded_at = :now
            WHERE token = :token
        """),
        {"token": token, "now": utcnow_naive()}
    )
    
    # Delete ALL entity_invite notifications for this entity+user (cleans up old re-invite notifications too)
    try:
        invited_user = db.execute(
            text("SELECT id FROM users WHERE LOWER(email) = LOWER(:email)"),
            {"email": invitation['invited_email']}
        ).scalar()
        if invited_user:
            db.execute(
                text("""
                    DELETE FROM notifications 
                    WHERE user_id = :uid AND notification_type = 'entity_invite'
                    AND entity_type = :etype AND entity_id = :eid
                """),
                {"uid": invited_user, "etype": invitation['entity_type'], "eid": invitation['entity_id']}
            )
    except Exception:
        pass
    
    db.commit()
    
    return {
        "ok": True,
        "inviter_first_name": invitation['inviter_first_name'],
        "inviter_last_name": invitation['inviter_last_name'],
        "entity_name": invitation['entity_name']
    }

# ============================================
# EMAIL TEMPLATE
# ============================================
def create_invitation_email_html_from_template(body_text: str, entity_name: str, accept_url: str, decline_url: str) -> str:
    """Wrap template body text in branded HTML email"""
    
    # Convert newlines to <br> for HTML, and escape HTML special chars
    import html
    body_html = html.escape(body_text).replace('\n', '<br>\n')
    
    # Replace URLs with clickable links
    body_html = body_html.replace(
        html.escape(accept_url), 
        f'<a href="{accept_url}" style="color: #10F7CF;">{accept_url}</a>'
    )
    body_html = body_html.replace(
        html.escape(decline_url),
        f'<a href="{decline_url}" style="color: #ef4444;">{decline_url}</a>'
    )
    
    return f'''<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="margin: 0; padding: 0; font-family: Arial, sans-serif; background-color: #0a0a0a;">
    <table cellpadding="0" cellspacing="0" border="0" width="100%" style="background-color: #0a0a0a;">
        <tr>
            <td align="center" style="padding: 40px 20px;">
                <table cellpadding="0" cellspacing="0" border="0" width="600" style="max-width: 600px; background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%); border-radius: 12px; overflow: hidden; box-shadow: 0 10px 40px rgba(0,0,0,0.3);">
                    
                    <!-- Header -->
                    <tr>
                        <td style="background: linear-gradient(135deg, #7B2CBF 0%, #9D4EDD 100%); padding: 40px 30px; text-align: center;">
                            <h1 style="margin: 0; color: #ffffff; font-size: 32px; font-weight: bold;">🎸 GigsFill</h1>
                            <p style="margin: 10px 0 0 0; color: #E0E0E0; font-size: 14px;">You've been invited!</p>
                        </td>
                    </tr>
                    
                    <!-- Main content -->
                    <tr>
                        <td style="padding: 40px 30px;">
                            <div style="color: #E0E0E0; font-size: 16px; line-height: 1.8;">
                                {body_html}
                            </div>
                            
                            <!-- Accept/Decline Buttons -->
                            <table cellpadding="0" cellspacing="0" border="0" width="100%" style="margin: 30px 0;">
                                <tr>
                                    <td align="center" style="padding: 10px;">
                                        <a href="{accept_url}" style="display: inline-block; padding: 16px 50px; background: linear-gradient(135deg, #10b981 0%, #22c55e 100%); color: #ffffff; text-decoration: none; border-radius: 8px; font-size: 18px; font-weight: bold; box-shadow: 0 4px 15px rgba(16, 185, 129, 0.4);">
                                            ✓ ACCEPT
                                        </a>
                                    </td>
                                </tr>
                                <tr>
                                    <td align="center" style="padding: 10px;">
                                        <a href="{decline_url}" style="display: inline-block; padding: 12px 40px; background: transparent; border: 2px solid #ef4444; color: #ef4444; text-decoration: none; border-radius: 8px; font-size: 14px; font-weight: bold;">
                                            ✕ Decline
                                        </a>
                                    </td>
                                </tr>
                            </table>
                        </td>
                    </tr>
                    
                    <!-- Footer -->
                    <tr>
                        <td style="background: rgba(10, 10, 10, 0.6); padding: 30px; text-align: center; border-top: 1px solid rgba(255,255,255,0.1);">
                            <p style="margin: 0 0 20px 0; color: #808080; font-size: 12px;">
                                © 2026 GigsFill. Connecting artists with venues.
                            </p>
                        </td>
                    </tr>
                </table>
            </td>
        </tr>
    </table>
</body>
</html>'''

def create_invitation_email_html(inviter_first: str, inviter_last: str, entity_name: str, entity_type: str, token: str, db=None) -> str:
    """Create branded invitation email HTML (legacy fallback)"""

    # Audit fix (May 2026 part 5): pull from platform_settings when a db handle
    # is provided. Hardcoded domain stays as the last-resort fallback so the
    # legacy callsites that don't pass db still work.
    base_url = _site_base_url(db) if db is not None else "https://gigsfill.com"
    accept_url = f"{base_url}/app/invited_user_create_user.html?token={token}"
    decline_url = f"{base_url}/app/invited_user_declined.html?token={token}"

    # Audit fix (May 2026 part 5): HTML-escape every user-supplied value before
    # interpolating into the email body. inviter_first/last and entity_name
    # come straight from form input — a venue named '<script>alert(1)</script>'
    # or a user with "<img onerror" in their name would otherwise inject markup
    # (and in some email clients, executable scripts) into every invite they
    # touched. The token is from secrets.token_urlsafe so it's URL-safe already.
    import html as _html
    inviter_first = _html.escape(inviter_first or "")
    inviter_last = _html.escape(inviter_last or "")
    entity_name = _html.escape(entity_name or "")

    entity_label = "artist" if entity_type == "artist" else "venue"
    
    return f'''<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="margin: 0; padding: 0; font-family: Arial, sans-serif; background-color: #0a0a0a;">
    <table cellpadding="0" cellspacing="0" border="0" width="100%" style="background-color: #0a0a0a;">
        <tr>
            <td align="center" style="padding: 40px 20px;">
                <table cellpadding="0" cellspacing="0" border="0" width="600" style="max-width: 600px; background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%); border-radius: 12px; overflow: hidden; box-shadow: 0 10px 40px rgba(0,0,0,0.3);">
                    
                    <!-- Header -->
                    <tr>
                        <td style="background: linear-gradient(135deg, #7B2CBF 0%, #9D4EDD 100%); padding: 40px 30px; text-align: center;">
                            <h1 style="margin: 0; color: #ffffff; font-size: 32px; font-weight: bold;">🎸 GigsFill</h1>
                            <p style="margin: 10px 0 0 0; color: #E0E0E0; font-size: 14px;">You've been invited!</p>
                        </td>
                    </tr>
                    
                    <!-- Main content -->
                    <tr>
                        <td style="padding: 40px 30px;">
                            <h2 style="margin: 0 0 20px 0; color: #10F7CF; font-size: 24px; font-weight: bold; text-align: center;">
                                {inviter_first} {inviter_last} has invited you to join GigsFill!
                            </h2>
                            
                            <table cellpadding="0" cellspacing="0" border="0" width="100%" style="background: rgba(123, 44, 191, 0.1); border-left: 4px solid #7B2CBF; border-radius: 8px; margin: 30px 0;">
                                <tr>
                                    <td style="padding: 25px;">
                                        <p style="margin: 0; color: #E0E0E0; font-size: 16px; line-height: 1.6; text-align: center;">
                                            If you accept, you will have full access to manage the {entity_label}:<br>
                                            <strong style="color: #9D4EDD; font-size: 20px;">{entity_name}</strong>
                                        </p>
                                    </td>
                                </tr>
                            </table>
                            
                            <!-- Accept/Decline Buttons -->
                            <table cellpadding="0" cellspacing="0" border="0" width="100%" style="margin: 30px 0;">
                                <tr>
                                    <td align="center" style="padding: 10px;">
                                        <a href="{accept_url}" style="display: inline-block; padding: 16px 50px; background: linear-gradient(135deg, #10b981 0%, #22c55e 100%); color: #ffffff; text-decoration: none; border-radius: 8px; font-size: 18px; font-weight: bold; box-shadow: 0 4px 15px rgba(16, 185, 129, 0.4);">
                                            ✓ ACCEPT
                                        </a>
                                    </td>
                                </tr>
                                <tr>
                                    <td align="center" style="padding: 10px;">
                                        <a href="{decline_url}" style="display: inline-block; padding: 12px 40px; background: transparent; border: 2px solid #ef4444; color: #ef4444; text-decoration: none; border-radius: 8px; font-size: 14px; font-weight: bold;">
                                            ✕ Decline
                                        </a>
                                    </td>
                                </tr>
                            </table>
                            
                            <p style="margin: 20px 0; color: #B0B0B0; font-size: 14px; line-height: 1.6; text-align: center;">
                                By accepting, you'll be able to create, edit, and manage gigs for <strong style="color: #9D4EDD;">{entity_name}</strong>.
                            </p>
                        </td>
                    </tr>
                    
                    <!-- Footer -->
                    <tr>
                        <td style="background: rgba(10, 10, 10, 0.6); padding: 30px; text-align: center; border-top: 1px solid rgba(255,255,255,0.1);">
                            <p style="margin: 0 0 10px 0; color: #B0B0B0; font-size: 14px;">
                                Questions? Reply to this email or contact support.
                            </p>
                            <p style="margin: 0 0 20px 0; color: #808080; font-size: 12px;">
                                © 2026 GigsFill. Connecting artists with venues.
                            </p>
                            <p style="margin: 0; color: #606060; font-size: 11px;">
                                If you didn't expect this invitation, you can safely ignore this email.
                            </p>
                        </td>
                    </tr>
                </table>
            </td>
        </tr>
    </table>
</body>
</html>'''
