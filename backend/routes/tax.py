"""
Tax routes - W9 form management, venue tax settings, and 1099 generation/sending.
TIN (SSN/EIN) is encrypted at rest and only last 4 digits are returned to frontend.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text
from backend.db import get_db
from backend.routes.auth import get_current_user
import base64
import hashlib
import logging
import os
from datetime import datetime
from backend.utils import utcnow_naive, get_platform_timezone

router = APIRouter()


def _current_tax_year(db) -> int:
    """Return current calendar year in the platform's timezone (default
    America/Los_Angeles). Jul 2026: replaces the prior `datetime.now().year`
    calls that ran in server-local (UTC on prod), which flipped `current_year`
    early at Dec 31 UTC noon Pacific — meaning a W-9 saved on New Year's Eve
    at 6 PM PDT would land under the WRONG tax_year for a few hours. Cheap
    fix, real edge case. Falls back to naive datetime.now() if the DB
    lookup or ZoneInfo import fails so an outage doesn't break W-9 saves.
    """
    try:
        from zoneinfo import ZoneInfo
        tz_str = get_platform_timezone(db)
        return datetime.now(ZoneInfo(tz_str)).year
    except Exception:
        return datetime.now().year

# ==========================================
# TIN ENCRYPTION
# ==========================================
# Audit fix (May 2026 part 9c): replaced the previous XOR-with-SHA256-derived-
# key "encryption" with Fernet (AES-128-CBC + HMAC-SHA256), which provides
# authenticated encryption with random IVs. The old scheme was a repeating-
# key XOR — known-plaintext attacks against 9-digit TINs were trivial, and
# the default key string shipped in the repo. Existing rows are detected
# by the absence of the Fernet "gAAAAA" prefix and decrypted with the
# legacy XOR routine, then opportunistically re-encrypted on read.
#
# Key derivation: env var TIN_ENCRYPTION_KEY is hashed to 32 bytes via SHA-256
# and base64-encoded — that is the Fernet key. Operators set a real 32-byte
# secret in /opt/gigsfill/.env; the default is intentionally a known weak
# string so misconfigured deploys fail loudly on first attempt to read.
_TIN_KEY = os.environ.get("TIN_ENCRYPTION_KEY", "gigsfill-tin-key-change-in-production-2024")
_LEGACY_DEFAULT_KEY = "gigsfill-tin-key-change-in-production-2024"


def _assert_strong_tin_key():
    """Hard-fail in production if TIN_ENCRYPTION_KEY is missing or weak.
    Called from every encrypt/decrypt path so a misconfigured production
    deploy can't silently keep operating with the published-weak default
    (which is publicly known and trivially decrypts any TIN in the DB).
    In dev (GIGSFILL_ENV=development) we still tolerate the default so
    local testing without a real key works.
    """
    env = (os.environ.get("GIGSFILL_ENV") or "").lower()
    if env == "development":
        return
    if (not _TIN_KEY) or _TIN_KEY == _LEGACY_DEFAULT_KEY or len(_TIN_KEY) < 32:
        raise RuntimeError(
            "TIN_ENCRYPTION_KEY is missing, too short (<32 chars), or still set to "
            "the documented-weak default. Set a real random 32+ byte secret in "
            "/opt/gigsfill/.env before reading or writing any W-9 / TIN data. "
            "(Once W-9 data exists this key MUST NEVER be changed — set it before "
            "the first row is written.) Set GIGSFILL_ENV=development to bypass "
            "this check during local testing."
        )


def _fernet():
    _assert_strong_tin_key()
    from cryptography.fernet import Fernet
    digest = hashlib.sha256(_TIN_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))

def _legacy_xor_decrypt(encrypted: str) -> str:
    key = hashlib.sha256(_TIN_KEY.encode()).digest()
    encrypted_bytes = base64.b64decode(encrypted.encode())
    decrypted = bytes(b ^ key[i % len(key)] for i, b in enumerate(encrypted_bytes))
    return decrypted.decode()

def _encrypt_tin(tin: str) -> str:
    return _fernet().encrypt(tin.encode()).decode()

def _decrypt_tin(encrypted: str) -> str:
    # Fernet tokens start with the version byte 0x80 → base64 'gAAAAA' prefix.
    # Anything else is assumed to be a legacy XOR blob.
    if encrypted and encrypted.startswith("gAAAAA"):
        return _fernet().decrypt(encrypted.encode()).decode()
    return _legacy_xor_decrypt(encrypted)


def build_stripe_individual_from_w9(db, artist_id: int) -> dict | None:
    """Jul 2026: assemble a Stripe `individual` dict from the artist's saved W-9
    for use as a PRE-FILL when creating their Stripe Connect Express account.

    Important — this can ONLY be used at Account.create time. Stripe Express
    locks down `individual.*` on the platform side after account creation —
    verified empirically: even first_name/address updates return "does not have
    the required permissions for the parameter 'individual'". Post-creation
    edits must happen via the artist's own Stripe Express dashboard.

    Returns None when W-9 doesn't exist yet — caller should proceed with
    Account.create as before (Stripe collects the info during onboarding). The
    real value is when a venue requires W-9 upfront and the artist fills it
    BEFORE clicking "Connect to Stripe": we pre-fill so the artist doesn't
    re-enter the same data during Stripe's onboarding flow.

    Never raises — returns None on any decrypt / lookup failure.
    """
    try:
        row = db.execute(text("""
            SELECT tax_name, business_name, tin_encrypted, tin_type,
                   address_line_1, address_line_2, city, state, zip_code
            FROM w9_forms
            WHERE entity_type='artist' AND entity_id=:aid
            ORDER BY tax_year DESC LIMIT 1
        """), {"aid": artist_id}).mappings().first()
        if not row:
            return None

        try:
            tin = _decrypt_tin(row["tin_encrypted"])
        except Exception:
            tin = None
        if tin and (len(tin) != 9 or not tin.isdigit()):
            tin = None

        # Parse tax_name → first / last (best-effort). Connect Express US is
        # individual-only so we use the natural-person split even for LLC/S-Corp
        # W-9 filings.
        parts = row["tax_name"].strip().split()
        first_name = parts[0] if parts else row["tax_name"]
        last_name  = " ".join(parts[1:]) if len(parts) > 1 else "-"

        individual = {"first_name": first_name, "last_name": last_name}
        if tin:
            individual["id_number"] = tin
        if row.get("address_line_1"):
            individual["address"] = {
                "line1":       row["address_line_1"],
                "line2":       row.get("address_line_2") or "",
                "city":        row.get("city") or "",
                "state":       row.get("state") or "",
                "postal_code": row.get("zip_code") or "",
                "country":     "US",
            }
        return individual
    except Exception as e:
        try:
            import logging
            logging.getLogger("gigsfill.tax").warning(
                f"build_stripe_individual_from_w9 artist={artist_id}: {e}"
            )
        except Exception:
            pass
        return None


# Backwards-compat: keep the old name callable but repurpose it as a no-op that
# reports "pre-fill only" so anywhere still calling it doesn't crash.
def sync_w9_to_stripe_connect(db, artist_id: int) -> dict:
    """Deprecated Jul 2026: Express accounts don't accept post-create
    individual.* updates. Retained as a no-op that logs the intent so the W-9
    save + recertify flows don't need conditional import handling.
    """
    return {"synced": False, "reason": "express_locks_individual_updates",
            "note": "Stripe Express blocks platform-side individual.* modification "
                    "after Account.create. Pre-fill happens at Connect account "
                    "creation via build_stripe_individual_from_w9()."}


def _check_artist_access(db, artist_id, user_id):
    """Access to this act, as a bool.

    2026-11-18 audit: `db` moved to the front. It used to be last, which made
    this module the second argument convention in the tree for a name one
    character away from `backend.utils.check_artist_access(db, ...)`. The
    first convention cost four months of 500s on the Email Center's delete
    button (see venue_emails._venue_access_ok). Every access helper takes the
    session first now, and tests/test_access_helper_signatures.py says so.

    `deleted_at IS NULL` matches utils (added 2026-12-21). It was missing
    here for five months while the 2026-11-18 audit comment above cited
    `venue_emails._venue_access_ok` as its precedent -- whose own docstring
    says "a tombstoned venue sends no mail and changes no settings". The
    argument-order lesson was copied across and the tombstone one was not.
    W-9 and 1099 endpoints hang off these two, so a deleted entity must not
    reach them.
    """
    return db.execute(
        text("""SELECT 1 FROM artists a WHERE a.id = :aid AND a.deleted_at IS NULL AND (a.user_id = :uid
            OR EXISTS (SELECT 1 FROM entity_users eu WHERE eu.entity_type = 'artist' AND eu.entity_id = a.id AND eu.user_id = :uid))"""),
        {"aid": artist_id, "uid": user_id}
    ).first()


def _check_venue_access(db, venue_id, user_id):
    """Access to this venue, as a bool. See `_check_artist_access` for why
    `db` comes first and why `deleted_at IS NULL` is here."""
    return db.execute(
        text("""SELECT 1 FROM venues v WHERE v.id = :vid AND v.deleted_at IS NULL AND (v.user_id = :uid
            OR EXISTS (SELECT 1 FROM entity_users eu WHERE eu.entity_type = 'venue' AND eu.entity_id = v.id AND eu.user_id = :uid))"""),
        {"vid": venue_id, "uid": user_id}
    ).first()


# ==========================================
# ARTIST W9 - GET
# ==========================================
@router.get("/api/artists/{artist_id}/w9")
def get_artist_w9(artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    if not _check_artist_access(db, artist_id, user.id):
        raise HTTPException(403, "Access denied")

    current_year = _current_tax_year(db)
    w9 = db.execute(
        text("SELECT * FROM w9_forms WHERE entity_type = 'artist' AND entity_id = :eid ORDER BY tax_year DESC LIMIT 1"),
        {"eid": artist_id}
    ).mappings().first()

    if w9:
        # Aug 2026 audit fix: never return the decrypted TIN. Previously
        # this endpoint decrypted `tin_encrypted` and returned the
        # plaintext under `tin`, which any user with artist access
        # (owner + entity_users team members) could read — the display
        # UI on artist-book-gigs.html then rendered the full SSN as
        # "SSN: XXX-XX-XXXX". Only `tin_last4` (already public-safe)
        # goes over the wire now. The Edit form doesn't pre-fill the
        # TIN either: the artist re-types their 9 digits to confirm
        # identity, and the save path preserves the stored TIN when
        # the field is left blank on an existing row.
        result = dict(w9)
        result.pop("tin_encrypted", None)
        result.pop("tin", None)
        result["needs_recertification"] = (w9["tax_year"] or 0) < current_year
        return result
    else:
        artist = db.execute(text("SELECT name, city, state FROM artists WHERE id = :aid"), {"aid": artist_id}).mappings().first()
        user_data = db.execute(text("SELECT first_name, last_name FROM users WHERE id = :uid"), {"uid": user.id}).mappings().first()
        return {
            "status": "not_filed",
            "prefill": {
                "tax_name": f"{user_data['first_name'] or ''} {user_data['last_name'] or ''}".strip() if user_data else "",
                "city": artist["city"] if artist else "",
                "state": artist["state"] if artist else ""
            }
        }


# ==========================================
# ARTIST W9 - SAVE
# ==========================================
@router.put("/api/artists/{artist_id}/w9")
def save_artist_w9(artist_id: int, data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    if not _check_artist_access(db, artist_id, user.id):
        raise HTTPException(403, "Access denied")

    # Required-on-create fields — tin is validated separately below since
    # the UPDATE path allows blank (means "keep the stored TIN").
    required = ["tax_name", "tax_classification", "tin_type"]
    for field in required:
        if not data.get(field, "").strip():
            raise HTTPException(400, f"Missing required field: {field}")

    if not data.get("certified"):
        raise HTTPException(400, "You must certify the information is correct")

    current_year = _current_tax_year(db)
    now = utcnow_naive().isoformat()

    # Pull the existing row FIRST so we can decide: new tin submitted →
    # re-encrypt + update tin_last4; blank tin on an existing row → keep
    # the previously stored ciphertext + last4 untouched. This is what
    # lets the artist edit their address/name without re-typing SSN,
    # while still forcing SSN entry on first-time submission.
    existing = db.execute(
        text("SELECT id, tin_encrypted, tin_last4 FROM w9_forms WHERE entity_type = 'artist' AND entity_id = :eid AND tax_year = :year"),
        {"eid": artist_id, "year": current_year}
    ).mappings().first()

    tin_raw = (data.get("tin") or "").strip().replace("-", "").replace(" ", "")
    if tin_raw:
        if len(tin_raw) != 9 or not tin_raw.isdigit():
            raise HTTPException(400, "TIN must be exactly 9 digits")
        tin_encrypted = _encrypt_tin(tin_raw)
        tin_last4 = tin_raw[-4:]
    elif existing:
        # Blank TIN on an edit → preserve prior ciphertext + last4.
        tin_encrypted = existing["tin_encrypted"]
        tin_last4 = existing["tin_last4"]
    else:
        raise HTTPException(400, "TIN required on first W-9 submission")
    
    params = {
        "tax_name": data["tax_name"].strip(), "business_name": data.get("business_name", "").strip() or None,
        "tax_classification": data["tax_classification"], "other_classification": data.get("other_classification", "").strip() or None,
        "exempt_payee_code": data.get("exempt_payee_code", "").strip() or None,
        "fatca_exemption_code": data.get("fatca_exemption_code", "").strip() or None,
        "address_line_1": data.get("address_line_1", "").strip() or None, "address_line_2": data.get("address_line_2", "").strip() or None,
        "city": data.get("city", "").strip() or None, "state": data.get("state", "").strip() or None,
        "zip_code": data.get("zip_code", "").strip() or None,
        "tin_type": data["tin_type"], "tin_encrypted": tin_encrypted, "tin_last4": tin_last4,
        "certified_at": now, "updated_at": now
    }
    
    if existing:
        params["id"] = existing["id"]
        db.execute(text("""UPDATE w9_forms SET tax_name=:tax_name, business_name=:business_name, tax_classification=:tax_classification,
            other_classification=:other_classification, exempt_payee_code=:exempt_payee_code, fatca_exemption_code=:fatca_exemption_code,
            address_line_1=:address_line_1, address_line_2=:address_line_2, city=:city, state=:state, zip_code=:zip_code,
            tin_type=:tin_type, tin_encrypted=:tin_encrypted, tin_last4=:tin_last4, certified_at=:certified_at, updated_at=:updated_at
            WHERE id=:id"""), params)
    else:
        params["entity_id"] = artist_id
        params["tax_year"] = current_year
        db.execute(text("""INSERT INTO w9_forms (entity_type, entity_id, tax_name, business_name, tax_classification,
            other_classification, exempt_payee_code, fatca_exemption_code, address_line_1, address_line_2,
            city, state, zip_code, tin_type, tin_encrypted, tin_last4, certified_at, tax_year, updated_at)
            VALUES ('artist', :entity_id, :tax_name, :business_name, :tax_classification,
            :other_classification, :exempt_payee_code, :fatca_exemption_code, :address_line_1, :address_line_2,
            :city, :state, :zip_code, :tin_type, :tin_encrypted, :tin_last4, :certified_at, :tax_year, :updated_at)"""), params)
    
    db.commit()

    # Jul 2026: Stripe Express blocks post-create individual.* updates so we
    # can't push the W-9 onto an existing Connect account. Pre-fill only works
    # at Account.create time (see build_stripe_individual_from_w9). If the
    # artist ever needs to update the info in Stripe (address change, name
    # correction), they do it via the Stripe Express dashboard directly.
    return {"status": "saved", "tax_year": current_year, "tin_last4": tin_last4}


# ==========================================
# ARTIST W9 - RECERTIFY
# ==========================================
@router.post("/api/artists/{artist_id}/w9/recertify")
def recertify_artist_w9(artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    if not _check_artist_access(db, artist_id, user.id):
        raise HTTPException(403, "Access denied")
    
    current_year = _current_tax_year(db)
    latest = db.execute(
        text("SELECT * FROM w9_forms WHERE entity_type = 'artist' AND entity_id = :eid ORDER BY tax_year DESC LIMIT 1"),
        {"eid": artist_id}
    ).mappings().first()
    
    if not latest:
        raise HTTPException(404, "No existing W9 to recertify")
    if latest["tax_year"] == current_year:
        return {"status": "already_current", "tax_year": current_year}
    
    now = utcnow_naive().isoformat()
    db.execute(text("""INSERT OR REPLACE INTO w9_forms (entity_type, entity_id, tax_name, business_name, tax_classification,
        other_classification, exempt_payee_code, fatca_exemption_code, address_line_1, address_line_2,
        city, state, zip_code, tin_type, tin_encrypted, tin_last4, certified_at, tax_year, updated_at)
        VALUES ('artist', :eid, :tax_name, :business_name, :tax_classification, :other_classification,
        :exempt_payee_code, :fatca_exemption_code, :address_line_1, :address_line_2, :city, :state,
        :zip_code, :tin_type, :tin_encrypted, :tin_last4, :certified_at, :tax_year, :updated_at)"""), {
        "eid": artist_id, "tax_name": latest["tax_name"], "business_name": latest["business_name"],
        "tax_classification": latest["tax_classification"], "other_classification": latest["other_classification"],
        "exempt_payee_code": latest["exempt_payee_code"], "fatca_exemption_code": latest["fatca_exemption_code"],
        "address_line_1": latest["address_line_1"], "address_line_2": latest["address_line_2"],
        "city": latest["city"], "state": latest["state"], "zip_code": latest["zip_code"],
        "tin_type": latest["tin_type"], "tin_encrypted": latest["tin_encrypted"], "tin_last4": latest["tin_last4"],
        "certified_at": now, "tax_year": current_year, "updated_at": now
    })
    db.commit()
    return {"status": "recertified", "tax_year": current_year}


# ==========================================
# W-9 GATE STATE (read-only, shared)
# ==========================================
def w9_gate_state(db, venue_id: int, artist_id: int = None) -> dict:
    """Does this venue require a current W-9, and does this artist have one?

    Read-only. The five ENFORCING gates are unchanged and still live where
    they always did — routes/gigs.py (book_gig, book_slot,
    _run_prebooking_checks) and services/gig_hold.py (hold accept, series
    pick). Every surface that WARNS about the W-9 before a booking reads
    this instead of rolling its own query, so a warning and the 403 it is
    predicting can never disagree.

    Deliberately mirrors those gates rather than _current_tax_year(): they
    compare against the year in the VENUE's timezone, because the venue is
    the one issuing the 1099. _current_tax_year() uses the platform's
    timezone and answers a different question (is the artist's own filing
    current), which is what the onboarding checklist wants.

    `blocked` is the only field callers should branch on: it is True only
    when this venue requires a W-9 AND this artist's newest filing is
    older than the venue's current year.
    """
    row = db.execute(
        text("""SELECT v.venue_name,
                       COALESCE(t.require_w9, 0) AS require_w9
                FROM venues v
                LEFT JOIN venue_tax_settings t ON t.venue_id = v.id
                WHERE v.id = :vid"""),
        {"vid": venue_id}
    ).mappings().first()
    requires = bool(row and row["require_w9"])

    out = {"venue_requires": requires,
           "venue_name": (row["venue_name"] if row else None),
           "artist_has": False,
           "blocked": False, "tax_year": None, "venue_year": None}
    if artist_id is None:
        return out

    from backend.utils import get_venue_timezone
    venue_year = datetime.now(get_venue_timezone(db, venue_id)).year
    out["venue_year"] = venue_year

    w9row = db.execute(
        text("SELECT tax_year FROM w9_forms WHERE entity_type = 'artist' "
             "AND entity_id = :aid ORDER BY tax_year DESC LIMIT 1"),
        {"aid": artist_id}
    ).first()
    out["tax_year"] = w9row[0] if w9row else None
    out["artist_has"] = bool(w9row and w9row[0] >= venue_year)
    out["blocked"] = requires and not out["artist_has"]
    return out


# ==========================================
# ARTIST W9 STATUS CHECK (used by booking)
# ==========================================
@router.get("/api/artists/{artist_id}/w9-status")
def get_artist_w9_status(artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    # Audit fix (May 2026): was unauthenticated — any visitor could probe
    # whether an artist has filed a W9. Now require authentication; the
    # endpoint is consumed by venue-side W9-required gates and the artist's
    # own profile, both of which are logged-in flows.
    current_year = _current_tax_year(db)
    w9 = db.execute(
        text("SELECT tax_year FROM w9_forms WHERE entity_type = 'artist' AND entity_id = :eid ORDER BY tax_year DESC LIMIT 1"),
        {"eid": artist_id}
    ).first()
    if not w9:
        return {"has_w9": False, "current_year": False}
    return {"has_w9": True, "current_year": w9[0] == current_year}


# ==========================================
# VENUE TAX SETTINGS - GET
# ==========================================
@router.get("/api/venues/{venue_id}/tax-settings")
def get_venue_tax_settings(venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    if not _check_venue_access(db, venue_id, user.id):
        raise HTTPException(403, "Access denied")
    settings = db.execute(text("SELECT * FROM venue_tax_settings WHERE venue_id = :vid"), {"vid": venue_id}).mappings().first()
    return dict(settings) if settings else {"venue_id": venue_id, "require_w9": 0}


# ==========================================
# VENUE TAX SETTINGS - UPDATE
# ==========================================
@router.put("/api/venues/{venue_id}/tax-settings")
def update_venue_tax_settings(venue_id: int, data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    if not _check_venue_access(db, venue_id, user.id):
        raise HTTPException(403, "Access denied")
    
    require_w9 = 1 if data.get("require_w9") else 0
    now = utcnow_naive().isoformat()
    existing = db.execute(text("SELECT id FROM venue_tax_settings WHERE venue_id = :vid"), {"vid": venue_id}).first()
    if existing:
        db.execute(text("UPDATE venue_tax_settings SET require_w9 = :rw, updated_at = :now WHERE venue_id = :vid"),
                   {"rw": require_w9, "now": now, "vid": venue_id})
    else:
        db.execute(text("INSERT INTO venue_tax_settings (venue_id, require_w9, updated_at) VALUES (:vid, :rw, :now)"),
                   {"vid": venue_id, "rw": require_w9, "now": now})
    db.commit()
    return {"status": "saved", "require_w9": require_w9}


# ==========================================
# VENUE W9 REQUIREMENT CHECK (booking flow)
# ==========================================
@router.get("/api/venues/{venue_id}/requires-w9")
def venue_requires_w9(venue_id: int, db=Depends(get_db)):
    settings = db.execute(text("SELECT require_w9 FROM venue_tax_settings WHERE venue_id = :vid"), {"vid": venue_id}).first()
    return {"requires_w9": bool(settings and settings[0])}


# ==========================================
# 1099 GENERATION
# ==========================================
@router.post("/api/venues/{venue_id}/generate-1099s")
def generate_1099s(venue_id: int, data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    if not _check_venue_access(db, venue_id, user.id):
        raise HTTPException(403, "Access denied")
    
    tax_year = data.get("tax_year", _current_tax_year(db) - 1)
    
    venue = db.execute(text("SELECT name, city, state FROM venues WHERE id = :vid"), {"vid": venue_id}).mappings().first()
    if not venue:
        raise HTTPException(404, "Venue not found")
    
    venue_w9 = db.execute(
        text("SELECT tin_last4, address_line_1, city, state, zip_code FROM w9_forms WHERE entity_type = 'venue' AND entity_id = :vid ORDER BY tax_year DESC LIMIT 1"),
        {"vid": venue_id}
    ).mappings().first()
    
    venue_address = ""
    venue_tin_last4 = ""
    if venue_w9:
        venue_address = ", ".join(filter(None, [venue_w9["address_line_1"], venue_w9["city"], venue_w9["state"], venue_w9["zip_code"]]))
        venue_tin_last4 = venue_w9["tin_last4"] or ""
    
    # 1099 earnings = actual paid-out amount per artist for this venue this tax year.
    # Sum from `transactions` (the source of truth for money movement) — NOT
    # `gigs.pay` which is the listed pay and ignores per-artist overrides
    # plus completely missed multi-slot gigs (where g.artist_id IS NULL and
    # the booked artist lives on `gig_slots.artist_id`). Uses
    #   - transaction_type IN ('artist_payout', 'single'): the new model
    #     per-slot child rows + the legacy combined rows from before May 2026
    #   - status='paid': the row actually transferred to the artist's Stripe
    #     account; 'scheduled' rows haven't fired yet, 'pending_transfer' is
    #     awaiting retry, and we don't 1099 either of those
    # Filtering by `g.date` year matches the calendar-year basis the IRS expects.
    # COUNT(DISTINCT t.gig_id) so a multi-slot gig where one artist booked two
    # slots counts as one gig — not two — for the gig_count column.
    # 60000 cents = $600 threshold (IRS 1099-NEC reporting floor).
    earnings = db.execute(text("""
        SELECT t.artist_id, a.name as artist_name,
               SUM(t.amount_cents) as total_cents,
               COUNT(DISTINCT t.gig_id) as gig_count
        FROM transactions t
        JOIN artists a ON a.id = t.artist_id
        JOIN gigs g ON g.id = t.gig_id
        WHERE g.venue_id = :vid
          AND t.transaction_type IN ('artist_payout', 'single')
          AND t.status = 'paid'
          AND t.artist_id IS NOT NULL
          AND substr(g.date, 1, 4) = :year
        GROUP BY t.artist_id, a.name
        HAVING total_cents >= 60000
    """), {"vid": venue_id, "year": str(tax_year)}).mappings().fetchall()

    generated = []
    for e in earnings:
        artist_w9 = db.execute(
            text("SELECT tin_last4, address_line_1, city, state, zip_code FROM w9_forms WHERE entity_type = 'artist' AND entity_id = :aid ORDER BY tax_year DESC LIMIT 1"),
            {"aid": e["artist_id"]}
        ).mappings().first()

        artist_address = ""
        artist_tin_last4 = ""
        if artist_w9:
            artist_address = ", ".join(filter(None, [artist_w9["address_line_1"], artist_w9["city"], artist_w9["state"], artist_w9["zip_code"]]))
            artist_tin_last4 = artist_w9["tin_last4"] or ""

        # total_cents already in cents — store as-is, NO rounding/truncation.
        # The previous code did `int(total_pay) * 100` which lost any cents.
        earnings_cents = int(e["total_cents"])

        db.execute(text("""
            INSERT INTO tax_1099s (venue_id, artist_id, tax_year, total_earnings_cents, gig_count,
                artist_name, artist_tin_last4, artist_address, venue_name, venue_address, venue_tin_last4, status)
            VALUES (:vid, :aid, :year, :earnings, :gigs, :aname, :atin, :aaddr, :vname, :vaddr, :vtin, 'generated')
            ON CONFLICT(venue_id, artist_id, tax_year) DO UPDATE SET
                total_earnings_cents = :earnings, gig_count = :gigs, artist_name = :aname,
                artist_tin_last4 = :atin, artist_address = :aaddr, venue_name = :vname,
                venue_address = :vaddr, venue_tin_last4 = :vtin,
                status = CASE WHEN tax_1099s.status = 'sent' THEN 'sent' ELSE 'generated' END
        """), {
            "vid": venue_id, "aid": e["artist_id"], "year": tax_year,
            "earnings": earnings_cents, "gigs": e["gig_count"], "aname": e["artist_name"],
            "atin": artist_tin_last4, "aaddr": artist_address,
            "vname": venue["name"], "vaddr": venue_address, "vtin": venue_tin_last4
        })
        generated.append({"artist_id": e["artist_id"], "artist_name": e["artist_name"], "total_cents": earnings_cents})
    
    db.commit()
    return {"status": "generated", "tax_year": tax_year, "count": len(generated), "artists": generated}


# ==========================================
# 1099 LIST
# ==========================================
@router.get("/api/venues/{venue_id}/1099s")
def get_venue_1099s(venue_id: int, tax_year: int = None, user=Depends(get_current_user), db=Depends(get_db)):
    if not _check_venue_access(db, venue_id, user.id):
        raise HTTPException(403, "Access denied")
    if not tax_year:
        tax_year = _current_tax_year(db) - 1
    records = db.execute(text("""
        SELECT t.* FROM tax_1099s t WHERE t.venue_id = :vid AND t.tax_year = :year ORDER BY t.artist_name
    """), {"vid": venue_id, "year": tax_year}).mappings().fetchall()
    return {"tax_year": tax_year, "records": [dict(r) for r in records]}


# ==========================================
# VIEW 1099 DETAIL
# ==========================================
@router.get("/api/venues/{venue_id}/1099s/{record_id}")
def get_1099_detail(venue_id: int, record_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    if not _check_venue_access(db, venue_id, user.id):
        raise HTTPException(403, "Access denied")
    record = db.execute(text("SELECT * FROM tax_1099s WHERE id = :rid AND venue_id = :vid"), {"rid": record_id, "vid": venue_id}).mappings().first()
    if not record:
        raise HTTPException(404, "1099 not found")
    return dict(record)


# ==========================================
# SEND 1099
# ==========================================
@router.post("/api/venues/{venue_id}/1099s/{record_id}/send")
def send_1099(venue_id: int, record_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    if not _check_venue_access(db, venue_id, user.id):
        raise HTTPException(403, "Access denied")
    
    record = db.execute(text("SELECT * FROM tax_1099s WHERE id = :rid AND venue_id = :vid"), {"rid": record_id, "vid": venue_id}).mappings().first()
    if not record:
        raise HTTPException(404, "1099 not found")
    
    artist_user = db.execute(text("""
        SELECT u.id as user_id, u.email, a.name as artist_name
        FROM artists a JOIN users u ON u.id = a.user_id WHERE a.id = :aid
    """), {"aid": record["artist_id"]}).mappings().first()
    
    if not artist_user:
        raise HTTPException(404, "Artist user not found")
    
    earnings_dollars = record["total_earnings_cents"] / 100
    now = utcnow_naive().isoformat()

    # THE EMAIL, and the two things that were wrong with it until
    # 2026-12-24. It was an f-string built right here -- the only
    # user-facing message in `routes/` that was never a template, against
    # the owner's standing rule that every communication be one he can
    # read in the admin UI -- and the whole send sat inside
    # `except Exception: pass`, so the `status = 'sent'` write below ran
    # whether or not anything left the building. The audit comment
    # directly beneath this block has described that exact failure since
    # May 2026; it fixed the NOTIFICATION half and left the mail half
    # doing it. Nothing had ever been sent through here (`tax_1099s` is
    # empty), which is the usual reason such a defect is still present
    # rather than evidence it was not one.
    #
    # `venue_id=` IS THE DEMO GUARD and this is an artist-facing send:
    # the recipient is the artist, so a demo venue must not mail a real
    # musician a tax document. See
    # `tests/test_demo_venue_never_mails_real_artists.py`.
    #
    # There is deliberately NO fallback on a False return, unlike
    # `/api/forgot-password`. That carve-out is safe only for a type that
    # is BOTH mandatory and passes no `venue_id`; this one passes one, so
    # False can mean "demo venue, held" and a direct send would be the
    # leak the guard exists to stop. False here means the artist was not
    # mailed, for any reason, and the caller is told so.
    _mail_ok = False
    _mail_err = None
    try:
        from backend.email_service import EmailService
        email_service = EmailService(db)
        _mail_ok = bool(email_service.send_notification_email(
            artist_user["email"],
            artist_user["user_id"],
            "tax_1099_issued",
            {
                "artist_name": artist_user["artist_name"],
                # The form's own Recipient field is the name ON the
                # record, which is the legal/tax name and need not match
                # the act's display name in `artist_name` above.
                "recipient_name": record["artist_name"] or artist_user["artist_name"],
                "venue_name": record["venue_name"] or "",
                "tax_year": str(record["tax_year"]),
                "gig_count": str(record["gig_count"] or 0),
                "earnings": f"${earnings_dollars:,.2f}",
                "venue_tin_masked": f"***-**-{record['venue_tin_last4'] or 'N/A'}",
                "artist_tin_masked": f"***-**-{record['artist_tin_last4'] or 'N/A'}",
                # Carries artist_id: a calendar link that does not name
                # the act alerts "No artist selected" and aborts the page
                # before anything paints.
                "taxes_url": (
                    "https://gigsfill.com/app/artist-book-gigs.html"
                    f"?artist_id={record['artist_id']}&tab=taxes"
                ),
            },
            venue_id=venue_id,
        ))
    except Exception as _me:
        _mail_err = str(_me)
        logging.getLogger("gigsfill.tax").warning(
            f"1099 email failed for record {record_id}: {_me}")

    if not _mail_ok:
        # Raise BEFORE the notification fan-out and BEFORE the status
        # write. An unsent 1099 that is stamped `sent` is invisible to
        # the venue AND wrongly visible to the artist -- `get_artist_1099s`
        # filters `status = 'sent'`, so the in-app notification would
        # point at a document the artist can see while the copy they are
        # owed never arrived. `send_all_1099s` counts what this raises,
        # so its `sent_count` stops over-reporting too.
        logging.getLogger("gigsfill.tax").error(
            f"1099 record {record_id} NOT sent to artist "
            f"{record['artist_id']}; status left {record['status']!r}"
            + (f"; {_mail_err}" if _mail_err else
               " (the sender returned False: service disabled, no "
               "template, or a demo venue with no admin address)"))
        raise HTTPException(
            502,
            "The 1099 could not be emailed, so it has not been marked as "
            "sent. Nothing was lost — press Send again, and if it keeps "
            "failing contact support."
        )

    # Notification for artist (and all secondary entity_users on the artist).
    # Audit fix (May 2026): two bugs fixed in one pass.
    #   1. Column was `type` — actual schema is `notification_type`. Wrapped in
    #      try/except so it failed silently — venue saw "Send 1099" succeed
    #      but artists never saw the notification.
    #   2. Notified only `artist.user_id`. Multi-user artist co-managers
    #      missed the notification entirely. Fan out via get_all_entity_users.
    try:
        from backend.utils import get_all_entity_users
        from backend.services.notification_service import create_notification
        msg = f"Your 1099-NEC from {record['venue_name']} for {record['tax_year']} is ready. Total earnings: ${earnings_dollars:,.2f}"
        for u in get_all_entity_users(db, "artist", record["artist_id"]):
            create_notification(
                db, u["user_id"], "tax_1099", "1099-NEC Ready", msg,
                artist_id=record["artist_id"], venue_id=record["venue_id"],
                entity_type="artist", entity_id=record["artist_id"]
            )
    except Exception as _ne:
        logging.getLogger("gigsfill.tax").warning(f"1099 notification fanout error: {_ne}")
    
    db.execute(text("UPDATE tax_1099s SET status = 'sent', sent_at = :now WHERE id = :rid"), {"now": now, "rid": record_id})
    db.commit()
    return {"status": "sent", "artist_name": artist_user["artist_name"]}


# ==========================================
# SEND ALL 1099s
# ==========================================
@router.post("/api/venues/{venue_id}/1099s/send-all")
def send_all_1099s(venue_id: int, data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    if not _check_venue_access(db, venue_id, user.id):
        raise HTTPException(403, "Access denied")
    
    tax_year = data.get("tax_year", _current_tax_year(db) - 1)
    records = db.execute(
        text("SELECT id FROM tax_1099s WHERE venue_id = :vid AND tax_year = :year AND status != 'sent'"),
        {"vid": venue_id, "year": tax_year}
    ).fetchall()
    
    # Per-row handler, because one artist with no deliverable address
    # must not stop the rest of the year's forms going out. `send_1099`
    # raises on a mail failure since 2026-12-24 and leaves that row
    # unsent, so `sent_count` is now the number really mailed rather than
    # the number attempted -- and the failures are COUNTED and NAMED
    # instead of vanishing into a bare `pass`. A venue told "3 of 5" with
    # no indication which two is in the same position as the venue that
    # used to be told all five had gone.
    sent_count = 0
    failed = []
    for rec in records:
        try:
            send_1099(venue_id, rec[0], user, db)
            sent_count += 1
        except Exception as _se:
            failed.append(int(rec[0]))
            logging.getLogger("gigsfill.tax").warning(
                f"send-all: 1099 record {rec[0]} not sent: {_se}")

    return {"status": "complete", "sent_count": sent_count,
            "total": len(records), "failed_count": len(failed),
            "failed_ids": failed}


# ==========================================
# ARTIST VIEW THEIR 1099s
# ==========================================
@router.get("/api/artists/{artist_id}/1099s")
def get_artist_1099s(artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    if not _check_artist_access(db, artist_id, user.id):
        raise HTTPException(403, "Access denied")
    records = db.execute(text("""
        SELECT * FROM tax_1099s WHERE artist_id = :aid AND status = 'sent' ORDER BY tax_year DESC, venue_name
    """), {"aid": artist_id}).mappings().fetchall()
    return {"records": [dict(r) for r in records]}


# ==========================================
# USER (AFFILIATE) W9 — reuses entity_type='user'
# ==========================================

@router.get("/api/users/{user_id}/w9")
def get_user_w9(user_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Get current user's W9 for affiliate payouts."""
    if user.id != user_id:
        _check_admin(user)
    year = _current_tax_year(db)
    row = db.execute(text("""
        SELECT * FROM w9_forms WHERE entity_type = 'user' AND entity_id = :uid ORDER BY tax_year DESC LIMIT 1
    """), {"uid": user_id}).mappings().first()
    if not row:
        return {"w9": None, "tax_year": year}
    return {"w9": {
        "tax_name": row["tax_name"], "business_name": row["business_name"],
        "tax_classification": row["tax_classification"], "address_line_1": row["address_line_1"],
        "address_line_2": row["address_line_2"], "city": row["city"], "state": row["state"],
        "zip_code": row["zip_code"], "tin_type": row["tin_type"], "tin_last4": row["tin_last4"],
        "certified_at": row["certified_at"], "tax_year": row["tax_year"],
    }, "tax_year": row["tax_year"]}


@router.put("/api/users/{user_id}/w9")
def save_user_w9(user_id: int, data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    """Save W9 info for a user (affiliate payouts)."""
    if user.id != user_id:
        _check_admin(user)
    year = _current_tax_year(db)
    tin_raw = (data.get("tin") or "").replace("-", "").replace(" ", "")
    if not tin_raw:
        raise HTTPException(400, "TIN required")
    tin_enc  = _encrypt_tin(tin_raw)
    tin_last4 = tin_raw[-4:]

    existing = db.execute(text(
        "SELECT id FROM w9_forms WHERE entity_type = 'user' AND entity_id = :uid AND tax_year = :yr"
    ), {"uid": user_id, "yr": year}).first()

    if existing:
        db.execute(text("""
            UPDATE w9_forms SET
                tax_name = :tax_name, business_name = :business_name,
                tax_classification = :tc, other_classification = :oc,
                address_line_1 = :a1, address_line_2 = :a2, city = :city,
                state = :state, zip_code = :zip,
                tin_type = :tt, tin_encrypted = :te, tin_last4 = :tl4,
                certified_at = :cat, updated_at = CURRENT_TIMESTAMP
            WHERE entity_type = 'user' AND entity_id = :uid AND tax_year = :yr
        """), {"tax_name": data.get("tax_name"), "business_name": data.get("business_name"),
               "tc": data.get("tax_classification"), "oc": data.get("other_classification"),
               "a1": data.get("address_line_1"), "a2": data.get("address_line_2"),
               "city": data.get("city"), "state": data.get("state"), "zip": data.get("zip_code"),
               "tt": data.get("tin_type", "ssn"), "te": tin_enc, "tl4": tin_last4,
               "cat": data.get("certified_at"), "uid": user_id, "yr": year})
    else:
        db.execute(text("""
            INSERT INTO w9_forms
                (entity_type, entity_id, tax_name, business_name, tax_classification, other_classification,
                 address_line_1, address_line_2, city, state, zip_code, tin_type, tin_encrypted, tin_last4,
                 certified_at, tax_year)
            VALUES ('user', :uid, :tax_name, :business_name, :tc, :oc, :a1, :a2, :city, :state, :zip,
                    :tt, :te, :tl4, :cat, :yr)
        """), {"uid": user_id, "tax_name": data.get("tax_name"), "business_name": data.get("business_name"),
               "tc": data.get("tax_classification"), "oc": data.get("other_classification"),
               "a1": data.get("address_line_1"), "a2": data.get("address_line_2"),
               "city": data.get("city"), "state": data.get("state"), "zip": data.get("zip_code"),
               "tt": data.get("tin_type", "ssn"), "te": tin_enc, "tl4": tin_last4,
               "cat": data.get("certified_at"), "yr": year})
    db.commit()
    return {"ok": True}


# ==========================================
# AFFILIATE 1099 GENERATION (end-of-year admin tool)
# ==========================================

def _check_admin(user):
    # Audit fix (May 2026): centralized via to_admin_bool helper.
    from backend.utils import to_admin_bool
    if not to_admin_bool(getattr(user, "is_admin", None)):
        raise HTTPException(403, "Admin only")


@router.post("/api/admin/affiliate/generate-1099s")
async def generate_affiliate_1099s(request: Request, user=Depends(get_current_user), db=Depends(get_db)):
    """
    Generate affiliate 1099s for users who earned over the threshold in a given calendar year.
    Called manually by admin at year-end (or automatically December 31).
    """
    _check_admin(user)
    data = await request.json()
    tax_year = int(data.get("tax_year", _current_tax_year(db)))

    threshold_cents = int(db.execute(text(
        "SELECT COALESCE(setting_value, '60000') FROM platform_settings WHERE setting_key = 'affiliate_1099_threshold_cents'"
    )).scalar() or 60000)

    # Find all affiliates with paid earnings over threshold for the year
    affiliates = db.execute(text("""
        SELECT
            ae.affiliate_user_id,
            u.first_name, u.last_name, u.email,
            SUM(ae.earned_cents) as total_cents,
            COUNT(ae.id) as txn_count
        FROM affiliate_earnings ae
        JOIN affiliate_payouts ap ON ap.id = ae.payout_id
        JOIN users u ON u.id = ae.affiliate_user_id
        WHERE ap.status = 'paid'
          AND strftime('%Y', ap.paid_at) = :yr
        GROUP BY ae.affiliate_user_id
        HAVING SUM(ae.earned_cents) >= :threshold
    """), {"yr": str(tax_year), "threshold": threshold_cents}).mappings().all()

    # Platform payer info (gigsfill's own 1099-NEC issuer block). Falls back
    # to settings keys; on misconfigured deploys, leave blank rather than
    # crash — admin can re-run after filling in platform_settings.
    payer_name = db.execute(text(
        "SELECT setting_value FROM platform_settings WHERE setting_key='platform_legal_name'"
    )).scalar() or "GigsFill"
    payer_tin_last4 = (db.execute(text(
        "SELECT setting_value FROM platform_settings WHERE setting_key='platform_ein_last4'"
    )).scalar() or "")[:4]
    payer_address = db.execute(text(
        "SELECT setting_value FROM platform_settings WHERE setting_key='platform_address'"
    )).scalar() or ""

    generated = []
    for aff in affiliates:
        uid = aff["affiliate_user_id"]
        # Get W9
        w9 = db.execute(text("""
            SELECT * FROM w9_forms WHERE entity_type = 'user' AND entity_id = :uid
            ORDER BY tax_year DESC LIMIT 1
        """), {"uid": uid}).mappings().first()

        full_name = f"{aff['first_name'] or ''} {aff['last_name'] or ''}".strip() or aff["email"]
        rec_tin_last4 = (w9["tin_last4"] if w9 else None) or ""
        rec_address = ""
        if w9:
            rec_address = ", ".join(filter(None, [
                w9["address_line_1"], w9["city"], w9["state"], w9["zip_code"]
            ]))

        # Audit fix (May 2026 part 9c): persist to affiliate_tax_1099s.
        # Previously this endpoint built an in-memory list and returned JSON
        # — nothing was archived. No proof of issuance for IRS audit, no
        # status tracking, no way to re-render the 1099 form later.
        db.execute(text("""
            INSERT INTO affiliate_tax_1099s
              (affiliate_user_id, tax_year, total_earnings_cents, payout_count,
               recipient_name, recipient_tin_last4, recipient_address,
               payer_name, payer_tin_last4, payer_address, status)
            VALUES (:uid, :year, :earnings, :pcount,
                    :rname, :rtin, :raddr,
                    :pname, :ptin, :paddr, 'generated')
            ON CONFLICT(affiliate_user_id, tax_year) DO UPDATE SET
              total_earnings_cents = :earnings,
              payout_count = :pcount,
              recipient_name = :rname,
              recipient_tin_last4 = :rtin,
              recipient_address = :raddr,
              payer_name = :pname,
              payer_tin_last4 = :ptin,
              payer_address = :paddr,
              status = CASE WHEN affiliate_tax_1099s.status = 'sent'
                            THEN 'sent' ELSE 'generated' END
        """), {
            "uid": uid, "year": tax_year,
            "earnings": int(aff["total_cents"]),
            "pcount": int(aff["txn_count"]),
            "rname": full_name, "rtin": rec_tin_last4, "raddr": rec_address,
            "pname": payer_name, "ptin": payer_tin_last4, "paddr": payer_address,
        })

        generated.append({
            "user_id": uid,
            "tax_year": tax_year,
            "full_name": full_name,
            "email": aff["email"],
            "total_earned_cents": aff["total_cents"],
            "txn_count": aff["txn_count"],
            "has_w9": bool(w9),
            "tin_last4": rec_tin_last4 or None,
            "address": rec_address or None,
        })

    db.commit()
    return {"tax_year": tax_year, "threshold_dollars": threshold_cents / 100,
            "records": generated, "count": len(generated)}


@router.get("/api/users/{user_id}/affiliate-1099s")
def get_user_affiliate_1099s(user_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """User views their own affiliate 1099 history.

    Audit fix (May 2026 part 9c): prefers the persisted `affiliate_tax_1099s`
    table (rows admin has generated) so the status/sent_at columns are
    accurate. Falls back to a live aggregation of paid earnings for the
    pre-persistence years (so existing affiliates don't lose their history).
    """
    if user.id != user_id:
        _check_admin(user)

    # Persisted 1099s — admin-generated records have a status (generated/sent)
    persisted = db.execute(text("""
        SELECT tax_year, total_earnings_cents AS total_cents,
               payout_count AS txn_count, status
        FROM affiliate_tax_1099s
        WHERE affiliate_user_id = :uid
        ORDER BY tax_year DESC
    """), {"uid": user_id}).mappings().all()
    persisted_years = {int(r["tax_year"]) for r in persisted}

    # Live fallback for years that haven't been admin-generated yet
    live = db.execute(text("""
        SELECT
            CAST(strftime('%Y', ap.paid_at) AS INTEGER) as tax_year,
            SUM(ae.earned_cents) as total_cents,
            COUNT(ae.id) as txn_count
        FROM affiliate_earnings ae
        JOIN affiliate_payouts ap ON ap.id = ae.payout_id
        WHERE ae.affiliate_user_id = :uid AND ap.status = 'paid'
        GROUP BY tax_year
        ORDER BY tax_year DESC
    """), {"uid": user_id}).mappings().all()

    records = [dict(r) for r in persisted]
    for r in live:
        if int(r["tax_year"]) not in persisted_years:
            records.append({"tax_year": r["tax_year"], "total_cents": r["total_cents"],
                            "txn_count": r["txn_count"], "status": "pending"})
    records.sort(key=lambda x: -int(x["tax_year"]))

    threshold = int(db.execute(text(
        "SELECT COALESCE(setting_value,'60000') FROM platform_settings WHERE setting_key='affiliate_1099_threshold_cents'"
    )).scalar() or 60000)

    return {"records": records, "threshold_cents": threshold}
