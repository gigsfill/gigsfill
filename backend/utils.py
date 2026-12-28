"""
Shared utility functions for GigsFill backend
"""
from sqlalchemy import text
from fastapi import HTTPException
from datetime import datetime, timezone as _dt_tz
from zoneinfo import ZoneInfo

# The policy a new venue starts with, written for it rather than left to a
# blank box (2026-11-16, at the owner's request). Live from the moment the
# venue is created, and switchable off in one click -- `notes_to_artists`
# holds it, `notes_to_artists_visible` is the switch, and Show/Hide is what
# makes offering a default defensible: a venue that reads this and finds it
# too blunt turns it off instead of having to clear the box.
#
# It lives here because three places need the SAME words -- venue signup,
# `POST /api/venues`, and the editor's prefill for venues that predate the
# column (served to the browser as `notes_to_artists_default`, so the page
# carries no copy of its own). The wording changed twice on the day it was
# written; a second copy would still be saying something else.
DEFAULT_NOTES_TO_ARTISTS = (
    "We expect our artists to help bring people out to their shows. "
    "We reserve the right to revoke preferred status if we feel an "
    "artist isn't the right fit for our room."
)



def log_admin_action(db, admin_user, action: str, *,
                     target_table: str = None, target_id=None,
                     before: dict = None, after: dict = None,
                     metadata: dict = None, request=None) -> None:
    """Write an admin audit row. Best-effort — must NEVER raise.

    Audit fix (May 2026): every admin mutation that touches user / financial
    state should call this so future incidents can reconstruct manual
    interventions. `before` / `after` are JSON-serializable dicts capturing
    the row(s) before and after. Use `metadata` for flow-specific context
    (reason, target_user_id, etc.).
    """
    try:
        import json
        from sqlalchemy import text as _t
        ip = ""
        if request is not None:
            try:
                xff = request.headers.get("x-forwarded-for") if hasattr(request, "headers") else None
                if xff:
                    ip = xff.split(",")[0].strip()
                elif getattr(request, "client", None):
                    ip = request.client.host
            except Exception:
                pass

        def _json_safe(o):
            try:
                return json.dumps(o, default=str)
            except Exception:
                return None

        db.execute(_t("""
            INSERT INTO admin_audit_log
                (admin_user_id, admin_email, action, target_table, target_id,
                 before_json, after_json, metadata_json, ip_address)
            VALUES (:uid, :email, :action, :tt, :tid, :before, :after, :meta, :ip)
        """), {
            "uid":    getattr(admin_user, "id", None) if admin_user is not None else None,
            "email":  getattr(admin_user, "email", None) if admin_user is not None else None,
            "action": action,
            "tt":     target_table,
            "tid":    str(target_id) if target_id is not None else None,
            "before": _json_safe(before)   if before   is not None else None,
            "after":  _json_safe(after)    if after    is not None else None,
            "meta":   _json_safe(metadata) if metadata is not None else None,
            "ip":     ip,
        })
        db.commit()
    except Exception as _e:
        import logging
        logging.getLogger("gigsfill.admin.audit").warning(f"audit log write failed: {_e}")


def signing_keys():
    """Keys valid for VERIFYING signed tokens, current one first.

    Signing always uses the first entry. `GIGSFILL_SECRET_KEY_PREVIOUS`
    exists so a rotated-out key can keep verifying tokens already in the
    wild during a grace period.

    This matters because `GIGSFILL_SECRET_KEY` signs far more than session
    cookies. One-click unsubscribe tokens carry a 90-day TTL and are
    verified by signature alone (no DB lookup), and they are embedded in
    the List-Unsubscribe header of every email already sent. A hard
    cutover would break one-click unsubscribe for Gmail/Yahoo bulk-sender
    compliance and leave recipients hitting "mark as spam" instead —
    exactly the outcome that header exists to prevent. Contact-reply
    (90d) and demo prospect links (60d) have the same problem.

    Sessions deliberately do NOT use this: invalidating them is the point
    of a rotation.

    Drop `GIGSFILL_SECRET_KEY_PREVIOUS` once the longest TTL (90 days)
    has elapsed since the rotation. **Done for the 2026-09-22 rotation on
    2026-12-28**, 97 days in -- the variable is gone from the `secret.conf`
    drop-in on BOTH units and from both running processes, and this
    function now returns a single key. The mechanism stays, because the
    next rotation needs it; what must not linger is the retired KEY.

    Finishing it is the half that is easy to skip. Until the old key is
    actually out of the environment it is still a working key, so a
    rotation left in this state has paid the inconvenience and bought
    none of the security -- and the usual reason to rotate is that the
    old key may be compromised. The check that it took is not that the
    file was edited: it is that a token signed with a foreign key is now
    REJECTED, and that `systemctl daemon-reload` ran, without which
    systemd keeps serving the old drop-in while the file reads correctly.
    """
    import os
    keys = []
    for var in ("GIGSFILL_SECRET_KEY", "GIGSFILL_SECRET_KEY_PREVIOUS"):
        val = (os.environ.get(var) or "").strip()
        if val:
            keys.append(val)
    return keys


def loads_rotating(salt, token, max_age, **kwargs):
    """`URLSafeTimedSerializer.loads` that accepts the previous signing key.

    Tries each key from `signing_keys()` in order. Raises the most
    informative failure: a `SignatureExpired` from any key beats a
    `BadSignature`, since "valid signature, too old" tells the caller
    something different from "forged".
    """
    from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
    expired = bad = None
    for key in signing_keys():
        try:
            return URLSafeTimedSerializer(key, salt=salt).loads(
                token, max_age=max_age, **kwargs
            )
        except SignatureExpired as e:
            expired = e
        except BadSignature as e:
            bad = e
    raise expired or bad or BadSignature("no signing key configured")


def utcnow_naive():
    """Drop-in replacement for the deprecated `datetime.utcnow()`.

    Returns a naive UTC datetime (timezone-stripped). Storage everywhere in
    this codebase is naive UTC — we keep that semantics and just stop tripping
    Python 3.12's deprecation warning."""
    return datetime.now(_dt_tz.utc).replace(tzinfo=None)


def to_admin_bool(v):
    """Coerce a stored `is_admin` value to a real Python bool.

    Tolerates every form the column has had over the codebase's history:
      - VARCHAR with literal `'true'`/`'false'` (legacy, pre-2026-05-08)
      - VARCHAR with `'1'`/`'0'` (post-migration values; SQLite stored
        them as TEXT due to VARCHAR column affinity even when written
        as ints)
      - INTEGER `1`/`0` (new deploys after 2026-05-08 migration)
      - Python `bool` (when read via SQLAlchemy `Column(Boolean)`)
      - `None` → False
    Use this anywhere `is_admin` is serialized to JSON or compared in
    Python — `not user.is_admin` is unsafe on the raw value because the
    string `'false'` is truthy.
    """
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v != 0
    if isinstance(v, str):
        return v.strip().lower() in ('true', '1')
    return bool(v)


# Both number inputs that write this field declare `min="0" max="365"`
# (`app/signup-new.html`, `app/user-profile.html`), and 0 means unlimited.
FREQUENCY_DAYS_MIN = 0
FREQUENCY_DAYS_MAX = 365


def coerce_frequency_days(raw, default=None):
    """A frequency-days value as a real integer, or `default`.

    Covers `venues.artist_frequency_days` and
    `preferred_artists.frequency_days_override` -- the same number, read
    through one `COALESCE` in a dozen queries. Call it at every write
    door; never restate the parse inline, the `to_admin_bool` rule and for
    the same reason.

    **Why a column declared INTEGER needs this.** SQLite's type affinity
    converts `"30"` to the integer 30 and is a silent NO-OP on `"Weekly"`,
    which it stores as TEXT in an INTEGER column -- so the bad value is
    accepted at the door and every READER then crashes on it:
    `gig_modal`'s `int(freq_days)` 500s the gig modal for EVERY artist at
    that venue, not just the one whose booking triggered it, and
    `open_gig_digest`'s `freq_days > 0` raises `TypeError` mid-sweep.
    None of the four doors is typed by FastAPI (each takes a bare `dict`),
    and each spells the key differently (`performance_frequency`,
    `performance_frequency_days`, `artist_frequency_days`,
    `frequency_days_override`), which is why the guard belongs here rather
    than in a Pydantic model per route.

    **An unreadable value means "not told"**, which is why `default`
    belongs to the caller: the two create paths pass 30, the figure the
    signup form itself offers, while both update paths pass `None` so a
    junk value leaves the stored rule ALONE instead of silently resetting
    it to something the venue never typed.

    Out of range CLAMPS rather than falling back, because a number we can
    read is an intention we can honor: 1000 means "a very long time" and
    `FREQUENCY_DAYS_MAX` is the nearest thing to it, while a negative
    means no limit, which is what 0 already spells and what every reader's
    `> 0` test already does with it. A fraction truncates -- the column is
    whole days.

    A ZERO IS AN ANSWER and survives: it is this field's own spelling of
    "unlimited", so a guard written `if not raw` would impose a 30-day
    rule on every venue that deliberately chose no limit -- which is the
    one mutation of this function that is silently destructive.

    There is deliberately NO `isinstance(raw, bool)` guard, though `True`
    reaching `int()` would read as a one-day rule: the parse goes through
    `str()` first, so a JSON `true` arrives as `"True"`, which `float()`
    refuses on its own. A mutation removing such a guard SURVIVES every
    test here, because it is an equivalent mutant rather than a gap, and
    an unexercised branch reads as the thing keeping `True` out.
    """
    if raw is None:
        return default
    txt = str(raw).strip()
    if txt == "":
        return default
    try:
        days = int(float(txt))
    except (TypeError, ValueError, OverflowError):
        # OverflowError is not decoration: `float("inf")` parses and then
        # `int()` of it raises, so a bare ValueError guard 500s the write
        # door on the literal string "inf". `"nan"` raises ValueError.
        return default
    return max(FREQUENCY_DAYS_MIN, min(FREQUENCY_DAYS_MAX, days))


# ─── Per-venue timezone support ────────────────────────────────────────────────
#
# Each venue has its own IANA timezone (column `venues.timezone`). Used for:
#   - Computing payout `scheduled_process_at` (5pm in venue's local time, then
#     converted to UTC for storage)
#   - Any other "do this at X o'clock local time for this venue" logic
#
# If a venue doesn't have a timezone set yet, it's auto-derived from `venues.state`
# using the US state → IANA mapping below. The result is then persisted to the
# venue row so subsequent calls are O(1) lookups.
#
# This is US-only for now. International expansion later would need either
# proper lat/lng-based lookup (timezonefinder library) or country-aware
# mapping. Both are easy upgrades when needed.

# US state → IANA timezone. For states that span multiple zones, picks the
# dominant/capital zone. Edge cases (parts of FL, IN, KY, MI, ND, NE, OR, SD,
# TN, TX) are < 0.1% of population and may need manual override on the venue.
US_STATE_TIMEZONES = {
    'AL': 'America/Chicago',     'AK': 'America/Anchorage',
    'AZ': 'America/Phoenix',     'AR': 'America/Chicago',
    'CA': 'America/Los_Angeles', 'CO': 'America/Denver',
    'CT': 'America/New_York',    'DE': 'America/New_York',
    'DC': 'America/New_York',    'FL': 'America/New_York',     # most of FL is Eastern
    'GA': 'America/New_York',    'HI': 'Pacific/Honolulu',
    'ID': 'America/Boise',       'IL': 'America/Chicago',
    'IN': 'America/Indiana/Indianapolis',
    'IA': 'America/Chicago',     'KS': 'America/Chicago',
    'KY': 'America/New_York',    'LA': 'America/Chicago',
    'ME': 'America/New_York',    'MD': 'America/New_York',
    'MA': 'America/New_York',    'MI': 'America/Detroit',
    'MN': 'America/Chicago',     'MS': 'America/Chicago',
    'MO': 'America/Chicago',     'MT': 'America/Denver',
    'NE': 'America/Chicago',     'NV': 'America/Los_Angeles',
    'NH': 'America/New_York',    'NJ': 'America/New_York',
    'NM': 'America/Denver',      'NY': 'America/New_York',
    'NC': 'America/New_York',    'ND': 'America/Chicago',
    'OH': 'America/New_York',    'OK': 'America/Chicago',
    'OR': 'America/Los_Angeles', 'PA': 'America/New_York',
    'RI': 'America/New_York',    'SC': 'America/New_York',
    'SD': 'America/Chicago',     'TN': 'America/Chicago',     # most of TN is Central
    'TX': 'America/Chicago',     'UT': 'America/Denver',
    'VT': 'America/New_York',    'VA': 'America/New_York',
    'WA': 'America/Los_Angeles', 'WV': 'America/New_York',
    'WI': 'America/Chicago',     'WY': 'America/Denver',
    # US territories
    'PR': 'America/Puerto_Rico', 'VI': 'America/Puerto_Rico',
    'GU': 'Pacific/Guam',        'AS': 'Pacific/Pago_Pago',
    'MP': 'Pacific/Saipan',
}


def get_platform_timezone(db) -> str:
    """Return platform-wide IANA timezone string from platform_settings (default America/Los_Angeles)."""
    row = db.execute(text(
        "SELECT setting_value FROM platform_settings WHERE setting_key = 'platform_timezone'"
    )).scalar()
    return row or 'America/Los_Angeles'


def venue_zone_name(timezone_value, state_value):
    """The IANA zone for a venue, from its two columns. Pure, no I/O.

    The *rule* lives here once; each caller reads the row whichever way it
    can. `get_venue_timezone_str` below resolves through a SQLAlchemy
    session and persists what it derives; `payout_scheduler.venue_today`
    has only a raw sqlite connection and must not write at all (a
    `SessionLocal` opened in that path caused the "database is locked"
    interleaving that silently swallowed an artist's warning). Two readers,
    one rule -- which is the point, because a second copy of a resolution
    order is correct exactly until the first one is tightened.

    Returns None when the venue gives us nothing to go on; the caller then
    decides its own fallback.
    """
    if timezone_value:
        return str(timezone_value)
    state = (str(state_value or "")).strip().upper()
    return US_STATE_TIMEZONES.get(state) or None


def get_venue_timezone_str(db, venue_id: int) -> str:
    """Return the IANA timezone string for a venue.

    Resolution order:
      1. venues.timezone column if set
      2. Derived from venues.state via US_STATE_TIMEZONES (and persisted back
         to the row so subsequent lookups are direct)
      3. Platform timezone fallback
    """
    row = db.execute(text(
        "SELECT timezone, state FROM venues WHERE id = :vid"
    ), {"vid": venue_id}).mappings().first()

    if row and row.get("timezone"):
        return row["timezone"]

    state = (row.get("state") if row else "") or ""
    state = state.strip().upper()
    derived = US_STATE_TIMEZONES.get(state)

    if derived:
        # Persist the derived value so we don't have to re-derive every call
        try:
            db.execute(text(
                "UPDATE venues SET timezone = :tz WHERE id = :vid AND (timezone IS NULL OR timezone = '')"
            ), {"tz": derived, "vid": venue_id})
            db.commit()
        except Exception:
            # Non-fatal — the derivation still works, we just didn't cache it
            pass
        return derived

    return get_platform_timezone(db)


def get_artist_timezone_str(db, artist_id: int) -> str:
    """Return the IANA timezone string for an artist.

    Resolution order (same model as get_venue_timezone_str):
      1. artists.timezone column if set (artist can override in profile)
      2. Derived from artists.state via US_STATE_TIMEZONES (and persisted
         back if the column exists)
      3. Platform timezone fallback

    Used by the daily open-gig digest job to send each artist's email
    at 6 AM in their LOCAL time, not a single platform-wide send time
    that would land in the middle of the night for some users.
    """
    row = db.execute(text(
        "SELECT state FROM artists WHERE id = :aid"
    ), {"aid": artist_id}).mappings().first()
    state = ((row.get("state") if row else "") or "").strip().upper()
    derived = US_STATE_TIMEZONES.get(state)
    if derived:
        return derived
    return get_platform_timezone(db)


def get_venue_timezone(db, venue_id: int) -> ZoneInfo:
    """Return the venue's timezone as a ZoneInfo object (ready to use with datetime.replace(tzinfo=...))."""
    return ZoneInfo(get_venue_timezone_str(db, venue_id))


def venue_local_to_utc_naive(local_year: int, local_month: int, local_day: int,
                              local_hour: int, local_minute: int,
                              venue_tz: ZoneInfo) -> datetime:
    """Build a TZ-aware datetime in venue's local time, convert to UTC, return as naive UTC datetime
    (because the DB stores naive ISO strings; the entire codebase treats `scheduled_process_at`
    as naive-UTC).

    Example: venue in Pacific, want 5pm local on May 5
      → tz-aware (2026-05-05 17:00:00-07:00)
      → UTC (2026-05-06 00:00:00+00:00)
      → returned naive (2026-05-06 00:00:00) — this is what gets stored.
    """
    local_dt = datetime(local_year, local_month, local_day, local_hour, local_minute, tzinfo=venue_tz)
    utc_dt = local_dt.astimezone(_dt_tz.utc)
    # Strip tzinfo for storage as naive UTC
    return utc_dt.replace(tzinfo=None)


def check_venue_access(db, venue_id: int, user_id: int):
    """Verify user has access to this venue (owner or entity_user). Raises HTTPException 403 if not.

    Jul 2026: also rejects tombstoned venues (`deleted_at IS NOT NULL`).
    The row survives so historical joins render "[Deleted] X" correctly,
    but no write operation (edit, create gig, upload flyer, etc.) should
    ever succeed against a tombstoned venue.
    """
    row = db.execute(
        text("""
            SELECT 1 FROM venues v
            WHERE v.id = :vid
              AND v.deleted_at IS NULL
              AND (
                v.user_id = :uid
                OR EXISTS (
                    SELECT 1 FROM entity_users eu
                    WHERE eu.entity_type = 'venue' AND eu.entity_id = v.id AND eu.user_id = :uid
                )
              )
        """),
        {"vid": venue_id, "uid": user_id}
    ).first()
    if not row:
        raise HTTPException(403, "You don't have access to this venue")


def check_artist_access(db, artist_id: int, user_id: int):
    """Verify user has access to this artist (owner or entity_user). Raises HTTPException 403 if not.

    Jul 2026: also rejects tombstoned artists (see check_venue_access).
    """
    row = db.execute(
        text("""
            SELECT 1 FROM artists a
            WHERE a.id = :aid
              AND a.deleted_at IS NULL
              AND (
                a.user_id = :uid
                OR EXISTS (
                    SELECT 1 FROM entity_users eu
                    WHERE eu.entity_type = 'artist' AND eu.entity_id = a.id AND eu.user_id = :uid
                )
              )
        """),
        {"aid": artist_id, "uid": user_id}
    ).first()
    if not row:
        raise HTTPException(403, "You don't have access to this artist")


def is_artist_owner(db, artist_id: int, user_id: int) -> bool:
    """Is this user the OWNER of the act -- `artists.user_id` itself?

    Deliberately narrower than `check_artist_access`, which passes for every
    `entity_users` row. See `check_artist_payout_owner` for why.
    """
    return bool(db.execute(
        text("""SELECT 1 FROM artists
                 WHERE id = :aid AND deleted_at IS NULL AND user_id = :uid"""),
        {"aid": artist_id, "uid": user_id}
    ).first())


def check_artist_payout_owner(db, artist_id: int, user_id: int):
    """Only the owning user may set or change where an act's money lands.

    2026-11-17, the owner's question: *"wondering if only Managing member can
    change the Payment settings instead?"* -- yes, and this is the gate.

    A payout account is a Stripe **connected account**: the owner's legal
    name, date of birth, SSN and bank account. A co-manager invited to help
    run the calendar has no business pointing the band's money at a different
    bank, and `check_artist_access` cannot tell the two apart -- it passes for
    anyone with an `entity_users` row. Roles are not consulted either: the old
    owner is demoted to `admin` on an ownership transfer, and someone who has
    just handed an act over must not keep control of its bank details.

    This narrows a May 2026 audit change that widened the Connect endpoints
    from owner-only to any entity user, because co-managers were blocked from
    *starting* onboarding. Reading status and earnings is still open to them;
    only the money destination is not.
    """
    check_artist_access(db, artist_id, user_id)   # 403s on no access at all
    if not is_artist_owner(db, artist_id, user_id):
        raise HTTPException(
            403,
            "Only the account owner can set up or change this act's payout "
            "account. Ask the owner (shown under the Users tab) to do it.")


def get_all_entity_users(db, entity_type: str, entity_id: int):
    """
    Get ALL users who have access to an entity (owner + entity_users).
    Returns list of dicts with user_id, email, phone, sms_carrier.
    """
    if entity_type == 'artist':
        owner = db.execute(
            text("""
                SELECT a.user_id, u.email, u.phone, u.sms_carrier
                FROM artists a 
                JOIN users u ON a.user_id = u.id 
                WHERE a.id = :eid
            """),
            {"eid": entity_id}
        ).mappings().first()
    else:  # venue
        owner = db.execute(
            text("""
                SELECT v.user_id, u.email, u.phone, u.sms_carrier
                FROM venues v 
                JOIN users u ON v.user_id = u.id 
                WHERE v.id = :eid
            """),
            {"eid": entity_id}
        ).mappings().first()
    
    users = []
    if owner:
        users.append(dict(owner))
    
    # Get entity_users
    entity_users = db.execute(
        text("""
            SELECT eu.user_id, u.email, u.phone, u.sms_carrier
            FROM entity_users eu
            JOIN users u ON eu.user_id = u.id
            WHERE eu.entity_type = :etype AND eu.entity_id = :eid
        """),
        {"etype": entity_type, "eid": entity_id}
    ).mappings().all()
    
    for eu in entity_users:
        if not any(u["user_id"] == eu["user_id"] for u in users):
            users.append(dict(eu))
    
    return users


def tokens_match(supplied, expected) -> bool:
    """Constant-time comparison for secret tokens.

    Added 2026-10-26. Five token checks used a plain `==` / `!=`, and
    `hmac.compare_digest` appeared nowhere in the codebase. A plain compare
    returns as soon as two bytes differ, so how long it takes leaks how much
    of the token was right.

    Honest about the risk: against a 128-bit token over the public internet
    this is not realistically exploitable — network jitter dwarfs the signal,
    and these tokens are not oracle-queryable at the rate an attack would
    need. It is fixed because it costs one line and because the next token
    added might be shorter or compared somewhere tighter, not because anybody
    was getting in this way.

    Returns False for None/empty on either side rather than raising, so the
    call sites keep reading as a plain boolean test.
    """
    import hmac
    if not supplied or not expected:
        return False
    try:
        return hmac.compare_digest(str(supplied), str(expected))
    except (TypeError, ValueError):
        return False
