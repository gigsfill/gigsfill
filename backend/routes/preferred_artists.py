from fastapi import (APIRouter, BackgroundTasks, Body, Depends,
                     HTTPException, Request)
import logging
from sqlalchemy import text
from backend.db import get_db
from backend.routes.auth import get_current_user
from backend.rate_limiter import limiter
from backend.utils import coerce_frequency_days
from backend.utils import get_all_entity_users
from backend.utils import utcnow_naive
from backend.services.venue_clock import VenueClock as _VenueClock
from backend.services import notification_service as _nsvc_pa
# Module-level, not function-local: this file's preferred-venues feed
# interpolates `venue_books_sql` into a query the artist calendar polls,
# and a local import there would be re-run on every call.
from backend.services import booking_mode as _bm_pa
logger = logging.getLogger("gigsfill.preferred_artists")

router = APIRouter()

# A note, not an essay. Long enough for context a venue would actually read.
MAX_REQUEST_NOTE = 1000

# ARTIST → REQUEST PREFERRED STATUS
@router.post("/api/venues/{venue_id}/preferred/request")
def request_preferred_artist(
    venue_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    # 2026-10-08: optional note to the venue. Both callers already POSTed a
    # body; it was simply never read. Optional on purpose — most artists just
    # want to book, and forcing a pitch would tax the common path.
    data: dict | None = Body(default=None),
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    # CRITICAL FIX: Get artist_id from query params
    artist_id = request.query_params.get('artist_id')
    request_note = str((data or {}).get("request_note") or "").strip()[:MAX_REQUEST_NOTE]
    
    if not artist_id:
        # Fallback - check both ownership and entity_users
        artist = db.execute(
            text("""
                SELECT DISTINCT a.id, a.name FROM artists a
                LEFT JOIN entity_users eu ON eu.entity_type = 'artist' AND eu.entity_id = a.id AND eu.user_id = :uid
                WHERE a.user_id = :uid OR eu.user_id = :uid
                LIMIT 1
            """),
            {"uid": user.id}
        ).mappings().first()

        if not artist:
            raise HTTPException(400, "Artist profile not found")
        artist_id = artist["id"]
        artist_name = artist["name"]
    else:
        # Verify ownership OR entity_users access
        artist = db.execute(
            text("""
                SELECT a.id, a.name FROM artists a
                LEFT JOIN entity_users eu ON eu.entity_type = 'artist' AND eu.entity_id = a.id AND eu.user_id = :uid
                WHERE a.id = :aid AND (a.user_id = :uid OR eu.user_id = :uid)
            """),
            {"aid": int(artist_id), "uid": user.id}
        ).mappings().first()
        
        if not artist:
            raise HTTPException(403, "Not your artist")
        artist_id = int(artist["id"])
        artist_name = artist["name"]

    # Check existing request
    existing = db.execute(
        text("""
            SELECT status
            FROM preferred_artists
            WHERE venue_id = :vid AND artist_id = :aid
        """),
        {"vid": venue_id, "aid": artist_id}
    ).mappings().first()

    if existing:
        raise HTTPException(
            400,
            f"Request already exists (status: {existing['status']})"
        )

    # Get venue info for notification
    venue_info = db.execute(
        text("""
            SELECT v.user_id, v.venue_name, u.email as venue_email
            FROM venues v
            LEFT JOIN users u ON v.user_id = u.id
            WHERE v.id = :vid
        """),
        {"vid": venue_id}
    ).mappings().first()

    # Insert request
    db.execute(
        text("""
            INSERT INTO preferred_artists (venue_id, artist_id, status, request_note)
            VALUES (:vid, :aid, 'pending', :note)
        """),
        {"vid": venue_id, "aid": artist_id, "note": request_note or None}
    )

    # Create notification for venue
    if venue_info:
        from datetime import datetime
        # EVERY user on the venue, not just the owner (2026-11-24).
        #
        # The EMAIL for this request already fans out through
        # `get_all_entity_users` (see `_send_request_emails` below), and so
        # do six other notifications in this file -- including the mirror
        # case at line ~960, where an artist answering an invitation
        # notifies the whole venue team. This one path, an artist ASKING a
        # venue, wrote a single row for `v.user_id`.
        #
        # Found live: Wolfe Canyon is owned by the founder's account with
        # the venue's own manager on it as a `member`. She got the email at
        # 19:44:39 and had ZERO notifications, so the bell was empty for
        # the one person who had to answer -- and the decision looked like
        # it belonged to somebody else.
        for _vu in get_all_entity_users(db, 'venue', venue_id):
            db.execute(
                text("""
                    INSERT INTO notifications
                        (user_id, notification_type, title, message, venue_id,
                         artist_id, entity_type, entity_id, is_read, created_at)
                    VALUES
                        (:user_id, :type, :title, :message, :venue_id,
                         :artist_id, 'venue', :venue_id, FALSE, :created_at)
                """),
                {
                    "user_id": _vu["user_id"],
                    "type": "preferred_request",
                    "title": "New Preferred Artist Request",
                    # The note is the whole point -- a venue deciding on a
                    # cold request needs the artist's case, not the name.
                    "message": (
                        f"{artist_name} has requested to become a preferred "
                        f"artist at {venue_info['venue_name']}."
                        + (f"\n\n\u201c{request_note}\u201d" if request_note else "")
                    ),
                    "venue_id": venue_id,
                    "artist_id": artist_id,
                    "created_at": utcnow_naive()
                }
            )
        
        # v73: Also notify the artist that their request was sent.
        #
        # 2026-11-17: both rows now carry `entity_type` + `entity_id`, which
        # is what tells the two Activity Centers apart. They share a
        # `notification_type` AND a `venue_id`, so the venue center's filter
        # -- which excluded artist-side rows by TYPE -- let this one through
        # and rendered Approve/Deny on it. A user who owns both sides (the
        # demo venue and a test artist) saw one action as two events, both
        # offering to approve. The artist-side filter had already hit this
        # and worked around it by matching the TITLE string.
        db.execute(
            text("""
                INSERT INTO notifications
                    (user_id, notification_type, title, message, venue_id,
                     artist_id, entity_type, entity_id, is_read, created_at)
                VALUES
                    (:user_id, :type, :title, :message, :venue_id,
                     :artist_id, 'artist', :artist_id, FALSE, :created_at)
            """),
            {
                "user_id": user.id,
                "type": "preferred_request",
                "title": "Preferred Status Requested",
                "message": f"You requested preferred status at {venue_info['venue_name']}.",
                "venue_id": venue_id,
                "artist_id": artist_id,
                "created_at": utcnow_naive()
            }
        )
        # ...and the rest of the ACT, in the third person (2026-11-30).
        # The row above is a receipt addressed to whoever asked; this is
        # for the other members, who are one act and must see that their
        # act has approached a venue. Same split as the venue side of
        # `approve_preferred_artist`, and the same reason the receipt is
        # not simply fanned out: "YOU requested" would tell a bandmate
        # they did something they did not.
        _nsvc_pa.notify_artist_team(
            db, artist_id, 'preferred_request',
            'Preferred Status Requested',
            f"{artist_name} requested preferred status at "
            f"{venue_info['venue_name']}.",
            venue_id=venue_id, exclude_user_id=user.id)

    db.commit()

    # v76/v97: the emails -- one per artist user, one per venue user -- used
    # to be sent HERE, inside the request.
    #
    # 2026-11-17, the owner: "asking for Preferred artists staus for Venue
    # Demo...stuck on 'Sending Request' for about 15 seconds before it
    # completed." The journal shows exactly why: the two sends landed 21
    # seconds apart (17:11:28 and 17:11:49), because each one opens its own
    # connection to the mail transport and waits for it. The artist was
    # watching a spinner for the platform's SMTP latency, and a venue with
    # several users would have waited a multiple of it.
    #
    # Nothing in the request depends on the sends, so they move behind the
    # response. The pattern is the one `gigs.batch_blast` uses: snapshot what
    # the task needs, then open a FRESH session inside it -- this request's
    # session is closed by the time it runs. The commit above is deliberately
    # before this, so the row the emails describe is already durable.
    _snap = {
        "venue_id": int(venue_id),
        "artist_id": int(artist_id),
        "artist_name": artist_name,
        "venue_name": (venue_info or {}).get("venue_name") or "",
    }

    def _send_request_emails():
        """Runs after the response. Fresh session; never raises at the caller."""
        from backend.db import SessionLocal as _SL
        _bg = _SL()
        try:
            from backend.email_service import EmailService
            _svc = EmailService(_bg)
            from backend.services import booking_mode as _bmode
            _vars = {
                "venue_name": _snap["venue_name"],
                "artist_name": _snap["artist_name"],
                "artist_id": str(_snap["artist_id"]),
                "venue_id": str(_snap["venue_id"]),
                # How this venue fills its dates, so the template can
                # say the true thing. Four of these emails promised
                # the artist they could "auto-book gigs at this
                # venue", which at a hand-booking venue is exactly
                # what `block_direct_booking` refuses. Conditional
                # wording in one template, not a second template --
                # see `booking_mode.booking_vars`.
                **_bmode.booking_vars(_bg, _snap["venue_id"]),
            }
            for _side, _tmpl in (("artist", "artist_preferred_request"),
                                 ("venue", "venue_preferred_request")):
                _eid = _snap["artist_id"] if _side == "artist" else _snap["venue_id"]
                for _u in get_all_entity_users(_bg, _side, _eid):
                    _svc.send_notification_email(
                        user_email=_u["email"],
                        user_id=_u["user_id"],
                        notification_type=_tmpl,
                        variables=_vars,
                    )
        except Exception as e:
            logger.error(f"[PREFERRED] request email failed for artist "
                         f"{_snap['artist_id']} -> venue {_snap['venue_id']}: {e}")
        finally:
            try:
                _bg.close()
            except Exception:
                pass

    background_tasks.add_task(_send_request_emails)

    return {"success": True, "queued_emails": True}

# ARTIST → CHECK PREFERRED STATUS
@router.get("/api/venues/{venue_id}/preferred/status")
def preferred_status(
    venue_id: int,
    request: Request,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    # CRITICAL FIX: Get artist_id from query params
    artist_id = request.query_params.get('artist_id')
    
    if not artist_id:
        # Check both ownership and entity_users access
        artist = db.execute(
            text("""
                SELECT DISTINCT a.id FROM artists a
                LEFT JOIN entity_users eu ON eu.entity_type = 'artist' AND eu.entity_id = a.id AND eu.user_id = :uid
                WHERE a.user_id = :uid OR eu.user_id = :uid
                LIMIT 1
            """),
            {"uid": user.id}
        ).mappings().first()

        if not artist:
            return {"status": None}
        artist_id = artist["id"]
    else:
        # Verify ownership OR entity_users access
        artist = db.execute(
            text("""
                SELECT a.id FROM artists a
                LEFT JOIN entity_users eu ON eu.entity_type = 'artist' AND eu.entity_id = a.id AND eu.user_id = :uid
                WHERE a.id = :aid AND (a.user_id = :uid OR eu.user_id = :uid)
            """),
            {"aid": int(artist_id), "uid": user.id}
        ).mappings().first()
        
        if not artist:
            return {"status": None}
        artist_id = int(artist_id)

    row = db.execute(
        text("""
            SELECT status
            FROM preferred_artists
            WHERE venue_id = :vid AND artist_id = :aid
        """),
        {"vid": venue_id, "aid": artist_id}
    ).mappings().first()

    # Check ban — overrides all other statuses. One gate; see
    # services/venue_bans.
    from backend.services.venue_bans import is_banned as _is_banned
    if _is_banned(db, venue_id, artist_id):
        return {"status": "banned"}

    return {"status": row["status"] if row else None}

# ARTIST → GET PREFERRED VENUES
@router.get("/api/artist/preferred-venues")
def artist_preferred_venues(
    request: Request,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    # CRITICAL FIX: Get artist_id from query params
    artist_id = request.query_params.get('artist_id')
    
    if not artist_id:
        # Check both ownership and entity_users access
        artist = db.execute(
            text("""
                SELECT DISTINCT a.id FROM artists a
                LEFT JOIN entity_users eu ON eu.entity_type = 'artist' AND eu.entity_id = a.id AND eu.user_id = :uid
                WHERE a.user_id = :uid OR eu.user_id = :uid
                LIMIT 1
            """),
            {"uid": user.id}
        ).mappings().first()

        if not artist:
            return []
        artist_id = artist["id"]
    else:
        # Verify ownership OR entity_users access
        artist = db.execute(
            text("""
                SELECT a.id FROM artists a
                LEFT JOIN entity_users eu ON eu.entity_type = 'artist' AND eu.entity_id = a.id AND eu.user_id = :uid
                WHERE a.id = :aid AND (a.user_id = :uid OR eu.user_id = :uid)
            """),
            {"aid": int(artist_id), "uid": user.id}
        ).mappings().first()
        
        if not artist:
            raise HTTPException(403, "Not your artist")
        artist_id = int(artist_id)

    rows = db.execute(
        text("""
            SELECT
                v.id AS venue_id,
                v.venue_name,
                pa.status,
                pa.frequency_days_override,
                pa.pay_dollars_override,
                pa.pay_cents_override,
                pa.created_at,
                -- Does this venue book its own line-up? (2026-12-02)
                --
                -- The artist calendar's "Mark Available Dates" button has
                -- to be decidable without a gig in hand -- the owner: *"if
                -- artist is a preferred artist of any venue that curates
                -- their own dates, this button should always be shown"* --
                -- and this is the feed that already knows which venues
                -- have approved this act.
                --
                -- Through `booking_mode.venue_books_sql`, never a bare
                -- `= 'venue_books'`: that would disagree with `normalize`
                -- on any stored value not already lower-case, and it is
                -- the blasts that read it.
                """ + _bm_pa.venue_books_sql("v") + """ AS venue_books
            FROM preferred_artists pa
            JOIN venues v ON v.id = pa.venue_id
            WHERE pa.artist_id = :aid
            ORDER BY
                CASE pa.status
                    WHEN 'pending' THEN 1
                    WHEN 'approved' THEN 2
                    WHEN 'denied' THEN 3
                END,
                pa.created_at DESC
        """),
        {"aid": artist_id}
    ).mappings().all()

    return rows
# v73: My Artists endpoints
@router.get("/api/venues/{venue_id}/preferred-artists-with-gigs")
def get_preferred_artists_with_gigs(venue_id: int, db=Depends(get_db), user=Depends(get_current_user)):
    """Get all preferred artists for a venue with their booked gigs"""
    # Authorization: only users with access to this venue may see its preferred-artist
    # roster, pay overrides, gig history, and private notes. Without this guard any
    # authenticated user could enumerate any venue's private data.
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)

    # Get venue defaults
    venue_defaults = db.execute(
        text("SELECT default_pay_dollars, default_pay_cents, artist_frequency_days FROM venues WHERE id = :vid"),
        {"vid": venue_id}
    ).mappings().first()
    
    default_pay_dollars = venue_defaults["default_pay_dollars"] if venue_defaults else 0
    default_pay_cents = venue_defaults["default_pay_cents"] if venue_defaults else 0
    default_freq_days = venue_defaults["artist_frequency_days"] if venue_defaults else 0
    
    # v97: First get all preferred artists with override fields
    # Sort by closest-gig-to-today (Jun 2026):
    #   1. Artists with an upcoming/today gig first, sorted by date ASC
    #      then earliest slot start_time (so the 7-9 PM artist beats the
    #      9-11 PM artist on the same day).
    #   2. Then artists with only past gigs, most-recent past first.
    #   3. Then artists with no booked history, alphabetical.
    artists_result = db.execute(
        text("""
            SELECT
                pa.id as preferred_id,
                pa.artist_id,
                pa.status as preferred_status,
                -- The note the artist wrote when they asked. My Artists is
                -- where Approve/Deny is clicked, so it is where the case
                -- for approving needs to be visible.
                pa.request_note,
                pa.pay_dollars_override,
                pa.pay_cents_override,
                pa.frequency_days_override,
                a.name as artist_name,
                a.city as artist_city,
                a.state as artist_state,
                -- Jul 2026 refactor: every 5-leg UNION here collapsed
                -- to slot-only reads. Post-backfill (db.setup_database),
                -- every gig has a `gig_slots` row and `gigs.artist_id`
                -- was a dupe of `gig_slots.artist_id` for single-slot
                -- gigs — the legacy legs were returning identical rows.
                -- MAX(latest booked slot date at this venue).
                (SELECT MAX(g2.date) FROM gig_slots gs
                    JOIN gigs g2 ON gs.gig_id = g2.id
                    WHERE gs.artist_id = pa.artist_id
                      AND g2.venue_id = pa.venue_id
                      AND gs.status = 'booked'
                ) as latest_gig_date,
                -- Earliest upcoming-or-today booked slot date. NULL if
                -- no future bookings (sorted to the bottom below).
                (SELECT MIN(g3.date) FROM gig_slots gs
                    JOIN gigs g3 ON gs.gig_id = g3.id
                    WHERE gs.artist_id = pa.artist_id
                      AND g3.venue_id = pa.venue_id
                      AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                      AND date(g3.date) >= date('now', 'localtime')
                ) as next_gig_date,
                -- Tiebreaker: earliest slot start_time on next_gig_date
                -- so a 7 PM set beats a 9 PM set on the same night.
                (SELECT MIN(gs4.start_time)
                    FROM gig_slots gs4
                    JOIN gigs g4 ON g4.id = gs4.gig_id
                    WHERE g4.venue_id = pa.venue_id
                      AND gs4.artist_id = pa.artist_id
                      AND gs4.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                      AND date(g4.date) = (
                        SELECT MIN(g5.date) FROM gig_slots gs5
                        JOIN gigs g5 ON gs5.gig_id = g5.id
                        WHERE gs5.artist_id = pa.artist_id
                          AND g5.venue_id = pa.venue_id
                          AND gs5.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                          AND date(g5.date) >= date('now', 'localtime')
                      )
                ) as next_gig_start_time
            FROM preferred_artists pa
            JOIN artists a ON pa.artist_id = a.id
            WHERE pa.venue_id = :venue_id
            ORDER BY
                -- Bucket 1: has upcoming gig. Bucket 2: only past gigs.
                -- Bucket 3: no booked history. Bucket index ascending.
                CASE
                  WHEN next_gig_date IS NOT NULL THEN 0
                  WHEN latest_gig_date IS NOT NULL THEN 1
                  ELSE 2
                END,
                -- Within bucket 1: closest upcoming gig first, then
                -- earliest start_time on that day.
                next_gig_date ASC,
                next_gig_start_time ASC,
                -- Within bucket 2: most recent past first.
                latest_gig_date DESC,
                a.name
        """),
        {"venue_id": venue_id}
    ).mappings().all()
    
    # v97: Then get all booked gigs for this venue (regular + slot bookings).
    # Door-deal terms live on gig_slots; LEFT JOIN by (gig_id, artist_id)
    # so my-artists.js can render the same "$X guarantee + Y% of door"
    # pay summary that every other surface uses. Single-slot bookings
    # also create a gig_slots row, so the JOIN finds the right deal row
    # for both shapes.
    gigs_result = db.execute(
        text("""
            SELECT
                g.id, g.artist_id, g.date,
                -- Slot times beat gig-umbrella times so the My Artists card
                -- shows the artist's actual set (e.g. 9-11 PM), not the
                -- whole evening's 7 PM – 1 AM range (Jun 2026 fix).
                COALESCE(gs.start_time, g.start_time) as start_time,
                COALESCE(gs.end_time, g.end_time) as end_time,
                g.status, g.title, g.pay, g.notes, g.artist_type, g.band_formats,
                COALESCE(g.is_multi_slot, 0) as is_multi_slot,
                gs.deal_type, gs.door_pct, gs.guarantee_cents,
                gs.door_receipts_cents, gs.settled_pay_cents, gs.settled_at
            FROM gigs g
            LEFT JOIN gig_slots gs ON gs.gig_id = g.id AND gs.artist_id = g.artist_id
            WHERE g.venue_id = :venue_id
                AND g.status = 'booked'
            ORDER BY g.date
        """),
        {"venue_id": venue_id}
    ).mappings().all()

    # Also get slot-booked gigs
    slot_gigs_result = db.execute(
        text("""
            SELECT DISTINCT
                g.id, gs.artist_id, g.date,
                -- Per-slot times for multi-slot gigs — gigs.start_time
                -- is the umbrella, gig_slots.start_time is this artist's
                -- actual set (Jun 2026 fix).
                gs.start_time, gs.end_time,
                'booked' as status, g.title, gs.pay, g.notes, g.artist_type, g.band_formats,
                COALESCE(g.is_multi_slot, 0) as is_multi_slot,
                gs.deal_type, gs.door_pct, gs.guarantee_cents,
                gs.door_receipts_cents, gs.settled_pay_cents, gs.settled_at
            FROM gig_slots gs
            JOIN gigs g ON gs.gig_id = g.id
            WHERE g.venue_id = :venue_id
                AND gs.status = 'booked'
            ORDER BY g.date
        """),
        {"venue_id": venue_id}
    ).mappings().all()
    
    # v97: Build a map of artist_id -> gigs
    gigs_by_artist = {}
    seen_gig_artist = set()  # Track (gig_id, artist_id) to avoid duplicates
    
    for gig in gigs_result:
        aid = gig["artist_id"]
        if aid and (gig["id"], aid) not in seen_gig_artist:
            if aid not in gigs_by_artist:
                gigs_by_artist[aid] = []
            gigs_by_artist[aid].append(dict(gig))
            seen_gig_artist.add((gig["id"], aid))
    
    for gig in slot_gigs_result:
        aid = gig["artist_id"]
        if aid and (gig["id"], aid) not in seen_gig_artist:
            if aid not in gigs_by_artist:
                gigs_by_artist[aid] = []
            gigs_by_artist[aid].append(dict(gig))
            seen_gig_artist.add((gig["id"], aid))
    
    # v97: Combine artists with their gigs; add effective_pay (venue override) per gig.
    # Override only applies when the artist is currently 'approved' at this venue —
    # revoked/denied/pending rows still carry the override columns from before, but
    # the per-artist negotiated rate no longer applies.
    # Jul 2026 audit (P-H8): hoist the venue timezone lookup + today
    # computation OUT of the per-artist loop. Was O(N artists) get_venue_timezone
    # calls, all against the SAME venue_id.
    try:
        from backend.utils import get_venue_timezone as _gvt
        from datetime import datetime as _pa_dt
        _venue_tz = _gvt(db, venue_id)
        _today_str = _pa_dt.now(_venue_tz).strftime("%Y-%m-%d")
    except Exception:
        from datetime import date as _date
        _today_str = _date.today().isoformat()
    result = []
    for artist in artists_result:
        artist_dict = dict(artist)
        artist_gigs = gigs_by_artist.get(artist["artist_id"], [])
        override_d = artist.get("pay_dollars_override")
        override_c = artist.get("pay_cents_override") or 0
        is_approved = (artist.get("preferred_status") == "approved")
        override_val = (float(override_d) + float(override_c) / 100) if (is_approved and override_d is not None) else None
        for g in artist_gigs:
            pay = float(g.get("pay") or 0)
            if override_val is not None and override_val > pay:
                pay = override_val
            g["effective_pay"] = round(pay, 2)
        # Stamp pay_summary ONLY for door deals — the flat-pay summary
        # would just be "$<listed pay>" and would mask any venue
        # override (frontend prefers pay_summary when present). Door
        # deals don't honor overrides (the guarantee is the contract),
        # so the door summary is always correct.
        try:
            from backend.routes.gigs import _enrich_pay_summary
            _door_only = [g for g in artist_gigs
                          if str(g.get('deal_type') or '').lower() == 'door']
            if _door_only:
                _enrich_pay_summary(_door_only)
        except Exception:
            pass
        artist_dict["gigs"] = artist_gigs
        artist_dict["gigs_count"] = len(artist_gigs)
        
        # Include venue defaults and effective values
        artist_dict["venue_default_pay_dollars"] = default_pay_dollars or 0
        artist_dict["venue_default_pay_cents"] = default_pay_cents or 0
        artist_dict["venue_default_freq_days"] = default_freq_days or 0
        
        # Calculate next_gig_date. Venue TZ + today hoisted above (P-H8).
        future_gigs = [g for g in artist_gigs if g["date"] >= _today_str]
        artist_dict["next_gig_date"] = future_gigs[0]["date"] if future_gigs else None
        
        result.append(artist_dict)
    
    # Sort: artists with gigs first (by most recent gig date DESC), then those without gigs alphabetically
    def artist_sort_key(a):
        if a["gigs"]:
            most_recent = max(g["date"] for g in a["gigs"])
            return (0, most_recent, "")  # 0 = has gigs, sort by date
        return (1, "", a["artist_name"].lower())  # 1 = no gigs, sort by name
    
    result.sort(key=artist_sort_key, reverse=False)
    # Reverse gig-date portion only (we want most recent first)
    with_gigs = [a for a in result if a["gigs"]]
    without_gigs = [a for a in result if not a["gigs"]]
    with_gigs.sort(key=lambda a: max(g["date"] for g in a["gigs"]), reverse=True)
    without_gigs.sort(key=lambda a: a["artist_name"].lower())
    result = with_gigs + without_gigs
    
    # Add waitlist data per artist for this venue's gigs
    waitlist_rows = db.execute(
        text("""
            SELECT
                w.artist_id,
                w.gig_id as waitlist_gig_id,
                ROW_NUMBER() OVER (PARTITION BY w.gig_id ORDER BY w.created_at) as waitlist_position,
                COUNT(*) OVER (PARTITION BY w.gig_id) as waitlist_total,
                g.date as waitlist_gig_date,
                COALESCE(
                    (SELECT gs.start_time FROM gig_slots gs WHERE gs.gig_id = g.id AND gs.status='open' ORDER BY gs.start_time LIMIT 1),
                    g.start_time
                ) as waitlist_gig_start,
                COALESCE(
                    (SELECT gs.end_time FROM gig_slots gs WHERE gs.gig_id = g.id AND gs.status='open' ORDER BY gs.start_time LIMIT 1),
                    g.end_time
                ) as waitlist_gig_end
            FROM gig_waitlist w
            JOIN gigs g ON g.id = w.gig_id
            WHERE g.venue_id = :venue_id
              -- Exclude hold-source rows (Jul 2026 fix). Hold offers
              -- are venue-initiated private invitations, NOT public
              -- waitlist entries. Surfacing them under the My Artists
              -- "Waitlisted" badge was misleading — the user reported
              -- two hold-invited artists showing as "1 of 2 / 2 of 2".
              AND COALESCE(w.source, 'cancellation') = 'cancellation'
        """),
        {"venue_id": venue_id}
    ).mappings().all()

    # Build waitlist lookup by artist_id (take first/earliest waitlist entry per artist)
    waitlist_by_artist = {}
    for row in waitlist_rows:
        aid = row["artist_id"]
        if aid not in waitlist_by_artist:
            waitlist_by_artist[aid] = dict(row)

    # Attach waitlist info to each artist
    for artist_dict in result:
        wl = waitlist_by_artist.get(artist_dict["artist_id"])
        if wl:
            artist_dict["waitlist_gig_id"] = wl["waitlist_gig_id"]
            artist_dict["waitlist_position"] = wl["waitlist_position"]
            artist_dict["waitlist_total"] = wl["waitlist_total"]
            artist_dict["waitlist_gig_date"] = wl["waitlist_gig_date"]
            artist_dict["waitlist_gig_start"] = wl["waitlist_gig_start"]
            artist_dict["waitlist_gig_end"] = wl["waitlist_gig_end"]
        else:
            artist_dict["waitlist_gig_id"] = None

    # Attach ban status
    banned_ids = {r[0] for r in db.execute(
        text("SELECT artist_id FROM venue_artist_bans WHERE venue_id = :vid"),
        {"vid": venue_id}
    ).all()}
    for artist_dict in result:
        artist_dict["is_banned"] = artist_dict["artist_id"] in banned_ids

    # Also fetch banned artists not in preferred_artists list
    banned_rows = db.execute(
        text("""SELECT vab.artist_id, a.name as artist_name, u.email,
                       vab.reason, vab.created_at
                FROM venue_artist_bans vab
                JOIN artists a ON a.id = vab.artist_id
                JOIN users u ON u.id = a.user_id
                WHERE vab.venue_id = :vid
                  AND vab.artist_id NOT IN (
                      SELECT artist_id FROM preferred_artists WHERE venue_id = :vid
                  )
                ORDER BY vab.created_at DESC"""),
        {"vid": venue_id}
    ).mappings().all()
    for br in banned_rows:
        result.append({
            "artist_id": br["artist_id"],
            "artist_name": br["artist_name"],
            "preferred_id": None,
            "preferred_status": "banned",
            "is_banned": True,
            "email": br["email"],
            "waitlist_gig_id": None,
        })

    # Part 10k: "Non-Preferred Artists" — artists who have gig history at this
    # venue (via gigs/slots/contracts/transactions) but have NO preferred_artists
    # row and are NOT banned. These are last-minute / blast-window bookings by
    # non-preferred artists; their history needs a home too.
    non_pref_rows = db.execute(text("""
        SELECT a.id AS artist_id, a.name AS artist_name, a.city AS artist_city, a.state AS artist_state,
               COUNT(DISTINCT g.id) AS gigs_count
        FROM artists a
        JOIN gigs g ON g.venue_id = :vid AND (
              EXISTS (SELECT 1 FROM gig_slots gs WHERE gs.gig_id = g.id AND gs.artist_id = a.id)
              OR EXISTS (SELECT 1 FROM gig_contracts gc WHERE gc.gig_id = g.id AND gc.artist_id = a.id)
              OR EXISTS (SELECT 1 FROM transactions t WHERE t.gig_id = g.id AND t.artist_id = a.id)
        )
        WHERE a.id NOT IN (SELECT artist_id FROM preferred_artists WHERE venue_id = :vid)
          AND a.id NOT IN (SELECT artist_id FROM venue_artist_bans WHERE venue_id = :vid)
        GROUP BY a.id
    """), {"vid": venue_id}).mappings().all()
    for npr in non_pref_rows:
        result.append({
            "artist_id": npr["artist_id"],
            "artist_name": npr["artist_name"],
            "artist_city": npr["artist_city"],
            "artist_state": npr["artist_state"],
            "preferred_id": None,
            "preferred_status": "non_preferred",
            "is_banned": False,
            "gigs_count": npr["gigs_count"],
            "gigs": [],
            "waitlist_gig_id": None,
            "venue_default_pay_dollars": default_pay_dollars or 0,
            "venue_default_pay_cents": default_pay_cents or 0,
            "venue_default_freq_days": default_freq_days or 0,
        })

    # Has this artist actually PLAYED here, on a night that has passed?
    #
    # 2026-11-17, the owner: "only allow artists that have completed a gig
    # successfully should be shown this button. Same on the Venue side for
    # Rate Artist." `latest_gig_date` cannot answer it -- a booking next
    # month is still the latest one -- and `gigs_count` counts bookings
    # whatever their date.
    #
    # Stamped here, after all THREE row shapes are in `result` (preferred,
    # banned, non-preferred). A column on the first query would have left
    # the other two without the flag, and a missing flag reads as
    # ineligible, which would have hidden the button from exactly the
    # artists who HAVE played and carry no preferred row.
    #
    # One query for the whole roster, and the same rule as
    # `reviews.has_completed_gig` -- a booked slot on a gig whose date has
    # passed -- because that function is what the POST enforces. Including
    # the clock: the venue's own date, bound, never `date('now')`, or this
    # list would mark an act as having played a night still in progress
    # while the gate itself said no.
    played = {r[0] for r in db.execute(
        text("""SELECT DISTINCT gs.artist_id
                  FROM gig_slots gs
                  JOIN gigs g ON g.id = gs.gig_id
                 WHERE g.venue_id = :vid
                   AND gs.status = 'booked'
                   AND g.date < :today"""),
        {"vid": venue_id,
         "today": _VenueClock(db=db).today(int(venue_id)).isoformat()}
    ).fetchall()}
    for artist_dict in result:
        artist_dict["has_completed_gig"] = artist_dict.get("artist_id") in played

    # How many notes this venue has typed about each act (2026-12-22).
    #
    # Stamped here for the same reason `has_completed_gig` is: all THREE row
    # shapes are in `result` by this line, and a column on the first query
    # would leave the banned and non-preferred rows without it -- which is
    # precisely where a venue's note about a difficult act is most likely to
    # be.
    #
    # One query for the whole roster. It is a COUNT of the venue's OWN notes
    # only: the derived half of the record is every act's gig history and
    # would put a number on every row, which says nothing.
    try:
        _note_counts = {r[0]: r[1] for r in db.execute(
            text("""SELECT artist_id, COUNT(*) FROM venue_artist_notes
                     WHERE venue_id = :vid GROUP BY artist_id"""),
            {"vid": venue_id}
        ).fetchall()}
    except Exception as _nce:
        # Absent reads as none, which hides a count and nothing else; the
        # link itself is always drawn.
        logger.warning("note count failed for venue %s: %s", venue_id, _nce)
        _note_counts = {}
    for artist_dict in result:
        artist_dict["note_count"] = int(
            _note_counts.get(artist_dict.get("artist_id"), 0))

    return result


@router.post("/api/venues/{venue_id}/artists/{artist_id}/make-preferred")
def make_artist_preferred(venue_id: int, artist_id: int,
                          data: dict = Body(default={}),
                          user=Depends(get_current_user), db=Depends(get_db)):
    """Venue invites an artist to become preferred. The artist must accept.

    2026-09-29: this used to set `status='approved'` outright — the artist
    was never asked and never told. That's wrong: preferred status is not
    a label, it changes real things for the artist. It bypasses the venue's
    booking-approval gate, and it can carry `pay_*_override` /
    `frequency_days_override` values the artist never agreed to. An artist
    could be "preferred" at a venue they had never heard of.

    Now it writes `status='invited'` and notifies the artist, who accepts
    (→ 'approved') or declines (→ 'denied') via
    /api/preferred-invitations/{id}/accept|decline.

    `invited` grants nothing. Every privilege check in the codebase tests
    `status = 'approved'` explicitly, so a row sitting at 'invited' is
    inert — verified across gigs.py, contracts.py, gig_hold.py,
    email_dispatch.py and open_gig_digest.py.

    Body (optional): {"message": "..."} — a short note from the venue,
    included in the artist's email so this doesn't read as a cold ping.

    Refuses if the artist is currently banned (must unban first).
    """
    from backend.utils import check_venue_access, get_all_entity_users
    from backend.services.notification_service import create_notification
    check_venue_access(db, venue_id, user.id)

    from backend.services.venue_bans import is_banned as _is_banned
    if _is_banned(db, venue_id, artist_id):
        raise HTTPException(400, "Artist is banned — remove the ban before making them preferred.")

    venue_info = db.execute(text(
        "SELECT venue_name FROM venues WHERE id = :vid"
    ), {"vid": venue_id}).mappings().first()
    artist_info = db.execute(text(
        "SELECT name FROM artists WHERE id = :aid"
    ), {"aid": artist_id}).mappings().first()
    if not venue_info or not artist_info:
        raise HTTPException(404, "Venue or artist not found")

    existing = db.execute(text(
        "SELECT id, status FROM preferred_artists WHERE venue_id = :vid AND artist_id = :aid"
    ), {"vid": venue_id, "aid": artist_id}).mappings().first()

    # Already approved — nothing to invite. Report it rather than
    # silently downgrading a live relationship back to 'invited'.
    if existing and existing["status"] == "approved":
        return {"ok": True, "status": "approved", "already": True}

    # Read BEFORE the write below, which now stores it. It used to sit
    # between the write and the send, which is fine while only the email
    # needs it and an UnboundLocalError the moment the row does.
    _message = (data.get("message") or "").strip()[:500] if isinstance(data, dict) else ""

    # THE NOTE IS STORED, not just mailed (2026-12-02). It went into the
    # email and the in-app row and nowhere else, so the splash page the
    # act decides on -- `app/preferred-invite.html` -- would have shown
    # less than the email that sent them there, which is the wrong way
    # round for the screen that carries the buttons. `request_note` is
    # the column for "the note attached to this relationship request";
    # `my-artists.js` renders it only for a `pending` row, so a venue's
    # own note cannot surface where an artist's request note belongs.
    if existing:
        db.execute(text("UPDATE preferred_artists SET status = 'invited', "
                        "request_note = :note WHERE id = :id"),
                   {"id": existing["id"], "note": _message or None})
        row_id = existing["id"]
    else:
        db.execute(text("""
            INSERT INTO preferred_artists (venue_id, artist_id, status,
                                           request_note)
            VALUES (:vid, :aid, 'invited', :note)
        """), {"vid": venue_id, "aid": artist_id, "note": _message or None})
        row_id = db.execute(text(
            "SELECT id FROM preferred_artists WHERE venue_id = :vid AND artist_id = :aid"
        ), {"vid": venue_id, "aid": artist_id}).scalar()

    # In-app notification + email to every artist user. Wrapped so a mail
    # failure can't roll back the invitation itself — the artist would
    # still see it in-app, and a silent DB rollback here would be worse.
    try:
        artist_users = get_all_entity_users(db, 'artist', artist_id)
        for au in artist_users:
            try:
                create_notification(
                    db,
                    user_id=au["user_id"],
                    notification_type='artist_preferred_invited',
                    title=f"{venue_info['venue_name']} invited you to be a Preferred Artist",
                    message=(_message or
                             f"{venue_info['venue_name']} would like you as a Preferred Artist. "
                             f"Review the venue and accept or decline."),
                    venue_id=venue_id,
                    artist_id=artist_id,
                    entity_type="artist", entity_id=artist_id
                )
            except Exception as _ne:
                logger.warning(f"[PREFERRED_INVITE] notification failed for user {au['user_id']}: {_ne}")

        # 2026-11-16: same W-9 notice as the approval email, at the earlier
        # moment — this is where the artist decides whether the venue is
        # worth pursuing, so it is the honest place to mention a tax form.
        try:
            from backend.routes.tax import w9_gate_state
            _w9_flag = '1' if w9_gate_state(db, venue_id, artist_id).get("blocked") else ''
        except Exception:
            _w9_flag = ''

        from backend.email_service import EmailService
        email_service = EmailService(db)

        # How this venue fills its dates, so the templates below can say the
        # true thing. Four of these emails promised the artist they could
        # "auto-book gigs at this venue", which at a hand-booking venue is
        # precisely what `block_direct_booking` refuses -- so the first
        # thing a VENUE_BOOKS venue's best artists were told about the
        # relationship was wrong about the one thing that matters.
        # Conditional wording in one template, not a second template; see
        # `booking_mode.booking_vars` for why.
        from backend.services import booking_mode as _bmode
        _bmode_vars = _bmode.booking_vars(db, venue_id)
        for au in artist_users:
            email_service.send_notification_email(
                user_email=au["email"],
                user_id=au["user_id"],
                notification_type='artist_preferred_invited',
                variables={
                    'venue_name':  venue_info['venue_name'],
                    'artist_name': artist_info['name'],
                    'artist_id':   str(artist_id),
                    'venue_id':    str(venue_id),
                    'message':     _message,
                    'has_message': 1 if _message else 0,
                    'requires_w9': _w9_flag,
                    # True wording for this venue's mode; see
                    # `booking_mode.booking_vars`.
                    **_bmode_vars,
                },
            )
    except Exception as e:
        logger.error(f"[PREFERRED_INVITE] notify failed venue={venue_id} artist={artist_id}: {e}")

    db.commit()
    logger.info(f"[PREFERRED_INVITE] venue {venue_id} invited artist {artist_id} (row {row_id})")
    return {"ok": True, "status": "invited", "preferred_id": row_id}


@router.post("/api/preferred-artists/{id}/withdraw-invitation")
def withdraw_preferred_invitation(id: int,
                                  user=Depends(get_current_user),
                                  db=Depends(get_db)):
    """The venue takes back an invitation the artist has not answered.

    2026-12-02, the owner, on an invited artist in My Artists: *"it should
    show the status, a Revoke button, etc"*, and, asked what withdrawing
    should do: **withdraw and email them**.

    WHY THIS IS NOT THE GENERIC DELETE. `DELETE /api/preferred-artists/{id}`
    refuses anything but a settled `revoked` / `denied` row, and its
    reasons are good ones: deleting a `pending` row drops a request the
    artist is waiting on, and deleting an `approved` one removes booking
    access without telling anybody. An `invited` row is a third case --
    there is no access to remove and nothing of the artist's to drop --
    but it has one thing the others do not: **the artist was emailed**.
    So this door exists to send that second email, and the generic DELETE
    stays as it is. A DELETE that quietly mails somebody is a surprise.

    WHY THE ROW IS REMOVED rather than parked in a new status. Every
    status value is read in a dozen places -- `statusBadge`, the My
    Artists filters, and `gig_modal`'s `preferred_status not in
    ('approved', None)` arm, which treats anything unrecognised as
    BLOCKED. A `withdrawn` status would therefore make an artist who was
    invited and un-invited worse off at an `artist_books` venue than one
    who was never invited at all. Deleting restores exactly the state
    before the invitation: they can be invited again, or ask. The
    `log_admin_action` call keeps the audit trail that the row itself no
    longer carries.
    """
    from backend.utils import check_venue_access, get_all_entity_users

    row = db.execute(
        text("""SELECT pa.id, pa.venue_id, pa.artist_id, pa.status,
                       a.name AS artist_name, v.venue_name
                  FROM preferred_artists pa
                  JOIN artists a ON a.id = pa.artist_id
                  JOIN venues  v ON v.id = pa.venue_id
                 WHERE pa.id = :id"""), {"id": id}).mappings().first()
    if not row:
        # Already gone. Idempotent on purpose: a double-click on the
        # trashcan must not raise a red modal at the venue, the same
        # reasoning the generic DELETE gives.
        return {"ok": True, "withdrawn": 0}

    check_venue_access(db, row["venue_id"], user.id)

    status = (row["status"] or "").lower()
    if status != "invited":
        # Each of the others has its own door, and saying which is the
        # difference between a dead button and an answer.
        _advice = {
            "approved": "They have already accepted. Use Revoke.",
            "pending":  "They asked YOU. Use Deny to turn the request down.",
            "denied":   "They already declined; there is nothing to withdraw.",
            "revoked":  "That status was already revoked.",
            "banned":   "That artist is banned from this venue.",
        }.get(status, "There is no invitation outstanding.")
        raise HTTPException(409, f"{row['artist_name']}: {_advice}")

    try:
        from backend.utils import log_admin_action
        log_admin_action(
            db, user, "preferred_invitation_withdrawn",
            target_table="preferred_artists", target_id=row["id"],
            before=dict(row),
            metadata={"venue_id": int(row["venue_id"]),
                      "artist_id": int(row["artist_id"]),
                      "artist_name": row["artist_name"]},
        )
    except Exception:
        pass

    db.execute(text("DELETE FROM preferred_artists WHERE id = :id"), {"id": id})
    db.commit()

    # TELL THE ACT. They were emailed "You've Been Invited" and their
    # Review Invitation link now answers 409, so silence here is the
    # dead-link failure `notify_offer_revoked` exists to end. Wrapped:
    # the withdrawal is committed above and a mail failure must not
    # un-withdraw it.
    try:
        from backend.email_service import EmailService
        from backend.services.notification_service import create_notification
        email_service = EmailService(db)
        for au in (get_all_entity_users(db, "artist", row["artist_id"]) or []):
            try:
                create_notification(
                    db, user_id=au["user_id"],
                    notification_type="artist_preferred_invite_withdrawn",
                    title=(f"{row['venue_name']} withdrew their Preferred "
                           f"Artist invitation"),
                    message=(f"{row['artist_name']} is no longer being asked "
                             f"to join {row['venue_name']}'s preferred list. "
                             f"Nothing else about your account changed, and "
                             f"you can still play their gigs."),
                    venue_id=int(row["venue_id"]),
                    artist_id=int(row["artist_id"]),
                    entity_type="artist", entity_id=int(row["artist_id"]),
                )
            except Exception as _ne:
                logger.warning("[PREFERRED_WITHDRAW] notification failed for "
                               "user %s: %s", au["user_id"], _ne)
            email_service.send_notification_email(
                user_email=au["email"], user_id=au["user_id"],
                notification_type="artist_preferred_invite_withdrawn",
                variables={
                    "venue_name": row["venue_name"],
                    "artist_name": row["artist_name"],
                    "venue_id": str(row["venue_id"]),
                    "artist_id": str(row["artist_id"]),
                },
            )
        db.commit()
    except Exception as e:
        logger.error("[PREFERRED_WITHDRAW] notify failed venue=%s artist=%s: %s",
                     row["venue_id"], row["artist_id"], e)

    logger.info("[PREFERRED_WITHDRAW] venue %s withdrew invitation to artist "
                "%s (row %s)", row["venue_id"], row["artist_id"], row["id"])
    return {"ok": True, "withdrawn": 1, "artist_id": row["artist_id"]}


@router.get("/api/artists/{artist_id}/preferred-invitations")
def list_preferred_invitations(artist_id: int,
                               user=Depends(get_current_user), db=Depends(get_db)):
    """Pending preferred invitations for this artist, with enough venue
    detail to decide without leaving the page."""
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)
    rows = db.execute(text("""
        SELECT pa.id, pa.venue_id, pa.created_at,
               -- The venue's own note, stored since 2026-12-02 so the
               -- splash page shows what the email showed.
               pa.request_note AS venue_note,
               v.venue_name, v.city, v.state, v.description,
               v.avg_rating, v.review_count,
               COALESCE(v.absorbs_artist_fee, 0) AS venue_absorbs_artist_fee
        FROM preferred_artists pa
        JOIN venues v ON v.id = pa.venue_id
        WHERE pa.artist_id = :aid AND pa.status = 'invited'
        ORDER BY pa.created_at DESC, pa.id DESC
    """), {"aid": artist_id}).mappings().all()
    # 2026-11-16: my-venues-redesign.js prints "covers all fees" off this
    # flag. It only means something while the admin split charges the artist
    # a share -- at 0% every artist keeps 100% of the listed pay, so the
    # label would mark this venue as different from every other one when it
    # is not. Same gate as the gig modal's "you keep 100%" badge; see
    # platform_fees.artist_pays_a_share.
    from backend.services import platform_fees as _pf
    from backend.services import booking_mode as _bmode
    _share = _pf.artist_share_exists(db) if rows else False
    out = []
    for r in rows:
        d = dict(r)
        d["venue_absorbs_artist_fee"] = bool(d.get("venue_absorbs_artist_fee")) and _share
        # HOW THIS VENUE FILLS ITS DATES, so the page can say the true
        # thing about what being preferred there means. The invitation
        # email already branches on it (`booking_vars`) -- four emails
        # once promised the act they could "auto-book gigs at this
        # venue", which is precisely what `block_direct_booking`
        # refuses at a hand-booking venue. The page that carries the
        # Accept button must not be the one that gets it wrong.
        try:
            d.update(_bmode.booking_vars(db, int(r["venue_id"])))
        except Exception as _be:
            logger.warning("booking_vars failed for venue %s: %s",
                           r["venue_id"], _be)
        out.append(d)
    return out


@router.post("/api/preferred-invitations/{preferred_id}/respond")
def respond_to_preferred_invitation(preferred_id: int,
                                    data: dict = Body(default={}),
                                    user=Depends(get_current_user), db=Depends(get_db)):
    """Artist accepts or declines a preferred invitation.

    accept  → status='approved' (privileges begin here, not at invite time)
    decline → status='denied'   (reuses the existing terminal status rather
                                 than adding a fourth; the venue can invite
                                 again later, which overwrites it)
    """
    from backend.utils import check_artist_access, get_all_entity_users
    from backend.services.notification_service import create_notification

    action = (data.get("action") or "").strip().lower()
    if action not in ("accept", "decline"):
        raise HTTPException(400, "action must be 'accept' or 'decline'")

    row = db.execute(text("""
        SELECT pa.id, pa.venue_id, pa.artist_id, pa.status,
               v.venue_name, a.name AS artist_name
        FROM preferred_artists pa
        JOIN venues v  ON v.id = pa.venue_id
        JOIN artists a ON a.id = pa.artist_id
        WHERE pa.id = :pid
    """), {"pid": preferred_id}).mappings().first()
    if not row:
        raise HTTPException(404, "Invitation not found")

    # Authorization is on the ARTIST side — only the invitee may answer.
    check_artist_access(db, row["artist_id"], user.id)

    if row["status"] != "invited":
        # Idempotent-ish: answering twice shouldn't 500, and shouldn't
        # let a decline reverse an acceptance that already took effect.
        raise HTTPException(409, f"This invitation is no longer pending (status: {row['status']}).")

    new_status = "approved" if action == "accept" else "denied"
    db.execute(text("UPDATE preferred_artists SET status = :s WHERE id = :pid"),
               {"s": new_status, "pid": preferred_id})

    # Tell the venue either way — a venue that invited someone should not
    # have to poll to find out whether it landed.
    try:
        for vu in get_all_entity_users(db, 'venue', row["venue_id"]):
            create_notification(
                db,
                user_id=vu["user_id"],
                notification_type=('venue_preferred_approved' if action == "accept"
                                   else 'venue_preferred_denied'),
                title=(f"{row['artist_name']} accepted your Preferred Artist invitation"
                       if action == "accept"
                       else f"{row['artist_name']} declined your Preferred Artist invitation"),
                message=(f"{row['artist_name']} is now a Preferred Artist at {row['venue_name']}."
                         if action == "accept"
                         else f"{row['artist_name']} declined the invitation from {row['venue_name']}."),
                venue_id=row["venue_id"],
                artist_id=row["artist_id"],
                entity_type="venue", entity_id=row["venue_id"]
            )
    except Exception as e:
        logger.warning(f"[PREFERRED_INVITE] venue notify failed for row {preferred_id}: {e}")

    db.commit()
    logger.info(f"[PREFERRED_INVITE] artist {row['artist_id']} {action}ed invitation {preferred_id} "
                f"from venue {row['venue_id']}")
    return {"ok": True, "status": new_status}


@router.get("/api/venues/{venue_id}/artists/{artist_id}/past-gigs")
def get_artist_past_gigs_at_venue(venue_id: int, artist_id: int,
                                  user=Depends(get_current_user), db=Depends(get_db)):
    """Past-gig history for one artist at one venue — powers the My Artists →
    Past Gigs modal (May 2026 part 10i).

    Returns every PAST-dated gig where this artist was involved through ANY
    channel (gigs.artist_id, gig_slots.artist_id, gig_contracts.artist_id,
    transactions.artist_id) so cancellations — where the live artist link is
    cleared but the contract/transaction record survives — still appear.
    Each row carries a derived display status (Booked / Cancelled / ...),
    the effective pay, the slot times, and the venue's private note.
    """
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)

    # Venue-local "today" so a gig earlier today counts as past once it's done.
    try:
        from backend.utils import get_venue_timezone as _gvt
        from datetime import datetime as _dt
        today = _dt.now(_gvt(db, venue_id)).strftime("%Y-%m-%d")
    except Exception:
        from datetime import date as _d
        today = _d.today().isoformat()

    # Pay override for this artist at this venue (for effective pay calc)
    ov = db.execute(text("""
        SELECT pay_dollars_override, pay_cents_override
        FROM preferred_artists WHERE venue_id = :vid AND artist_id = :aid
    """), {"vid": venue_id, "aid": artist_id}).mappings().first()
    override_val = None
    if ov and ov.get("pay_dollars_override") is not None:
        override_val = float(ov["pay_dollars_override"]) + float(ov.get("pay_cents_override") or 0) / 100

    # Collect candidate gig ids from all four linkage sources.
    rows = db.execute(text("""
        SELECT DISTINCT g.id AS gig_id, g.date, g.status AS gig_status,
               g.start_time AS gig_start, g.end_time AS gig_end, g.pay AS gig_pay,
               g.title, g.notes AS public_notes, g.artist_type
        FROM gigs g
        WHERE g.venue_id = :vid
          AND date(g.date) < date(:today)
          AND (
            EXISTS (SELECT 1 FROM gig_slots gs WHERE gs.gig_id = g.id AND gs.artist_id = :aid)
            OR EXISTS (SELECT 1 FROM gig_contracts gc WHERE gc.gig_id = g.id AND gc.artist_id = :aid)
            OR EXISTS (SELECT 1 FROM transactions t WHERE t.gig_id = g.id AND t.artist_id = :aid)
          )
        ORDER BY date(g.date) DESC
    """), {"vid": venue_id, "aid": artist_id, "today": today}).mappings().all()

    # Pre-fetch this artist's per-gig slot (for accurate times/pay on multi-slot)
    slot_map = {}
    for s in db.execute(text("""
        SELECT gs.gig_id, gs.start_time, gs.end_time, gs.pay, gs.status
        FROM gig_slots gs
        JOIN gigs g ON g.id = gs.gig_id
        WHERE g.venue_id = :vid AND gs.artist_id = :aid
    """), {"vid": venue_id, "aid": artist_id}).mappings().all():
        slot_map[s["gig_id"]] = s

    # Venue private notes
    note_map = {}
    for n in db.execute(text("""
        SELECT gig_id, notes FROM venue_gig_notes
        WHERE venue_id = :vid AND artist_id = :aid
    """), {"vid": venue_id, "aid": artist_id}).mappings().all():
        note_map[n["gig_id"]] = n["notes"]

    out = []
    for r in rows:
        gid = r["gig_id"]
        slot = slot_map.get(gid)
        start = (slot["start_time"] if slot else None) or r["gig_start"]
        end   = (slot["end_time"]   if slot else None) or r["gig_end"]
        base_pay = float((slot["pay"] if slot and slot.get("pay") is not None else r["gig_pay"]) or 0)
        pay = max(base_pay, override_val) if override_val is not None else base_pay

        # Derive display status. Currently-booked (gig or this artist's slot) → Booked.
        # Gig cancelled → Cancelled. Artist's slot cancelled but gig still open → Cancelled
        # (their involvement ended). Else fall back to the gig status, title-cased.
        gig_status = (r["gig_status"] or "").lower()
        slot_status = (slot["status"] if slot else "") or ""
        if gig_status == "cancelled":
            disp = "Cancelled"
        elif slot_status == "booked" or gig_status == "booked":
            disp = "Booked"
        elif slot_status == "cancelled":
            disp = "Cancelled"
        elif slot_status in ("pending_contract", "awaiting_venue_contract", "pending_venue_approval"):
            disp = "Contract Pending"
        else:
            disp = (gig_status or "unknown").replace("_", " ").title()

        out.append({
            "gig_id": gid,
            "date": r["date"],
            "start_time": start,
            "end_time": end,
            "pay": round(pay, 2),
            "status": disp,
            "title": r["title"] or "",
            "notes": note_map.get(gid, "") or "",
            "artist_type": r["artist_type"] or "",
        })

    artist_name = db.execute(text("SELECT name FROM artists WHERE id = :aid"), {"aid": artist_id}).scalar() or "Artist"
    return {"artist_id": artist_id, "artist_name": artist_name, "gigs": out}


@router.put("/api/venues/{venue_id}/gigs/{gig_id}/artist-note/{artist_id}")
async def save_venue_gig_note(venue_id: int, gig_id: int, artist_id: int,
                              request: Request, user=Depends(get_current_user), db=Depends(get_db)):
    """Save the venue's private note for a (gig, artist) pair. Upsert."""
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)
    data = await request.json()
    notes = (data.get("notes") or "").strip()[:4000]
    # Upsert on the UNIQUE(venue_id, gig_id, artist_id) constraint
    db.execute(text("""
        INSERT INTO venue_gig_notes (venue_id, gig_id, artist_id, notes, updated_at)
        VALUES (:vid, :gid, :aid, :notes, CURRENT_TIMESTAMP)
        ON CONFLICT(venue_id, gig_id, artist_id)
        DO UPDATE SET notes = :notes, updated_at = CURRENT_TIMESTAMP
    """), {"vid": venue_id, "gid": gig_id, "aid": artist_id, "notes": notes})
    db.commit()
    return {"ok": True}


# ── The venue's running record of one artist (2026-12-22) ───────────────
#
# `venue_gig_notes` above is a note per NIGHT. These four are the note per
# ACT, plus the merged record the screen reads. See
# `services/venue_artist_log` for why the automatic half is DERIVED rather
# than written at each event.
#
# Access is `check_venue_access`, imported and never restated. A local copy
# of a gate is correct exactly until the real one is tightened: six copies
# in this tree were missing `deleted_at IS NULL` and admitted a tombstoned
# venue until 2026-12-21.


def _venue_today(db, venue_id):
    """This venue's own today, for dating a note typed tonight.

    Never `date.today()`: this process runs in UTC, so from about 4pm
    Pacific a note written about tonight would be filed under tomorrow.
    """
    try:
        # `_VenueClock` is already imported at module level in this file.
        return str(_VenueClock(db=db).today(venue_id))[:10]
    except Exception:
        from datetime import date as _d
        return _d.today().isoformat()


@router.get("/api/venues/{venue_id}/artists/{artist_id}/log")
def get_venue_artist_log(venue_id: int, artist_id: int,
                         user=Depends(get_current_user), db=Depends(get_db)):
    """Everything this venue typed about this act, merged with what happened.

    `failed` names any part of the record that could not be read, so the
    screen can say so: quietly serving nine tenths of a reliability record
    reads as "nothing happened".
    """
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)

    from backend.services import venue_artist_log as _val
    all_entries, failed = _val.timeline(db, venue_id, artist_id)

    # A hidden line is sent SEPARATELY rather than withheld, so the screen
    # can say how many there are and offer them back. Delete on a derived
    # line hides it -- there is no source row it would be safe to remove --
    # and a hide nothing can undo turns a reliability record into whatever
    # the venue felt like keeping.
    entries = [e for e in all_entries if not e.get("hidden")]
    hidden = [e for e in all_entries if e.get("hidden")]

    artist_name = db.execute(
        text("SELECT name FROM artists WHERE id = :aid"), {"aid": artist_id}
    ).scalar() or "Artist"
    # Counts the venue's OWN writing, free-standing or attached to an event,
    # because that is what the roster link's number promises.
    note_count = sum(1 for e in all_entries
                     if e.get("source") == "note" or e.get("note_id"))
    return {"artist_id": artist_id, "artist_name": artist_name,
            "entries": entries, "hidden": hidden,
            "hidden_count": len(hidden), "note_count": note_count,
            "today": _venue_today(db, venue_id), "failed": failed}


@router.post("/api/venues/{venue_id}/artists/{artist_id}/notes")
async def add_venue_artist_note(venue_id: int, artist_id: int, request: Request,
                                user=Depends(get_current_user), db=Depends(get_db)):
    """Add one entry to the running record."""
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)

    data = await request.json()
    body = (data.get("body") or "").strip()[:4000]
    if not body:
        raise HTTPException(400, "Write something first \u2014 an empty note saves nothing.")
    # The date the note is ABOUT. A venue writing up Saturday's show on
    # Monday files it under Saturday, so the record reads in the order
    # things happened rather than the order they were typed.
    note_date = (data.get("note_date") or "").strip()[:10] or _venue_today(db, venue_id)

    # The artist has to exist, or the note is about nobody. Not
    # `check_artist_access` -- a venue writes notes about acts it does not
    # own, which is the entire point of the screen.
    exists = db.execute(text("SELECT 1 FROM artists WHERE id = :aid AND deleted_at IS NULL"),
                        {"aid": artist_id}).first()
    if not exists:
        raise HTTPException(404, "Artist not found")

    # Attaching to a derived line (2026-12-22). The site's own sentence is a
    # fact and is never rewritten -- the venue's words go UNDER it -- so Edit
    # on an automatic entry lands here with its `key`, and pressing Edit
    # again re-opens the same note rather than stacking a second one.
    source_key = (data.get("source_key") or "").strip()[:120] or None

    if source_key:
        # UPDATE first: the SELECT-then-INSERT shape races a double click
        # into two notes under one event, and the unique index would then
        # 500 the second press rather than saving it.
        res = db.execute(text("""
            UPDATE venue_artist_notes
               SET body = :body, updated_at = CURRENT_TIMESTAMP
             WHERE venue_id = :vid AND artist_id = :aid AND source_key = :sk
        """), {"body": body, "vid": venue_id, "aid": artist_id, "sk": source_key})
        if res.rowcount:
            db.commit()
            return {"ok": True, "attached": True}

    try:
        db.execute(text("""
            INSERT INTO venue_artist_notes
                (venue_id, artist_id, note_date, body, author_user_id, source_key)
            VALUES (:vid, :aid, :nd, :body, :uid, :sk)
        """), {"vid": venue_id, "aid": artist_id, "nd": note_date,
               "body": body, "uid": user.id, "sk": source_key})
    except Exception:
        # Two presses landed together. The other one wrote the row, so this
        # one carries the later text.
        if not source_key:
            raise
        db.rollback()
        db.execute(text("""
            UPDATE venue_artist_notes
               SET body = :body, updated_at = CURRENT_TIMESTAMP
             WHERE venue_id = :vid AND artist_id = :aid AND source_key = :sk
        """), {"body": body, "vid": venue_id, "aid": artist_id, "sk": source_key})
    db.commit()
    return {"ok": True, "attached": bool(source_key)}


@router.put("/api/venues/{venue_id}/artist-notes/{note_id}")
async def edit_venue_artist_note(venue_id: int, note_id: int, request: Request,
                                 user=Depends(get_current_user), db=Depends(get_db)):
    """Edit one entry. Scoped by venue_id in the WHERE as well as the gate,
    so a note id from another venue cannot be reached by guessing."""
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)

    data = await request.json()
    body = (data.get("body") or "").strip()[:4000]
    if not body:
        raise HTTPException(400, "Write something first \u2014 an empty note saves nothing.")
    note_date = (data.get("note_date") or "").strip()[:10] or None

    res = db.execute(text("""
        UPDATE venue_artist_notes
           SET body = :body,
               note_date = COALESCE(:nd, note_date),
               updated_at = CURRENT_TIMESTAMP
         WHERE id = :nid AND venue_id = :vid
    """), {"body": body, "nd": note_date, "nid": note_id, "vid": venue_id})
    if not res.rowcount:
        raise HTTPException(404, "Note not found")
    db.commit()
    return {"ok": True}


@router.delete("/api/venues/{venue_id}/artist-notes/{note_id}")
def delete_venue_artist_note(venue_id: int, note_id: int,
                             user=Depends(get_current_user), db=Depends(get_db)):
    """Remove one entry the venue typed. Only the venue's OWN notes can be
    deleted here \u2014 the automatic half is derived from other tables and
    has nothing to remove, which is also why it cannot be edited away."""
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)
    res = db.execute(text("DELETE FROM venue_artist_notes "
                          "WHERE id = :nid AND venue_id = :vid"),
                     {"nid": note_id, "vid": venue_id})
    if not res.rowcount:
        raise HTTPException(404, "Note not found")
    db.commit()
    return {"ok": True}


@router.post("/api/venues/{venue_id}/artists/{artist_id}/log/hide")
async def hide_venue_artist_log_entry(venue_id: int, artist_id: int, request: Request,
                                      user=Depends(get_current_user), db=Depends(get_db)):
    """Remove one DERIVED line from this venue's copy of the record.

    Delete on an automatic entry cannot mean "delete the thing it describes":
    the night really was cancelled, the review really was left, and dropping
    a booking row to tidy a notepad would take the gig, its contract and its
    money with it. So it hides the LINE, scoped to this (venue, artist) pair,
    and `/log` keeps returning it under `hidden` so the screen can put it
    back. A note the venue typed is not hidden -- it is deleted outright
    through the note endpoints, because there it really is theirs to remove.
    """
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)

    data = await request.json()
    source_key = (data.get("source_key") or "").strip()[:120]
    if not source_key:
        raise HTTPException(400, "Nothing to hide \u2014 no entry was named.")
    if source_key.startswith("note:"):
        # A free-standing note has a real row; hiding it would leave the
        # venue's own words on the screen with no way to edit them.
        raise HTTPException(400, "Delete your own note from the note itself.")

    db.execute(text("""
        INSERT OR IGNORE INTO venue_artist_log_hides
            (venue_id, artist_id, source_key, author_user_id)
        VALUES (:vid, :aid, :sk, :uid)
    """), {"vid": venue_id, "aid": artist_id, "sk": source_key, "uid": user.id})
    db.commit()
    return {"ok": True}


@router.post("/api/venues/{venue_id}/artists/{artist_id}/log/unhide")
async def unhide_venue_artist_log_entry(venue_id: int, artist_id: int, request: Request,
                                        user=Depends(get_current_user), db=Depends(get_db)):
    """Put a hidden line back. Ungated beyond access: restoring a true line
    is always safe, the same reasoning as clearing an availability answer."""
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)

    data = await request.json()
    source_key = (data.get("source_key") or "").strip()[:120]
    if not source_key:
        raise HTTPException(400, "Nothing to restore \u2014 no entry was named.")
    db.execute(text("""
        DELETE FROM venue_artist_log_hides
         WHERE venue_id = :vid AND artist_id = :aid AND source_key = :sk
    """), {"vid": venue_id, "aid": artist_id, "sk": source_key})
    db.commit()
    return {"ok": True}


@router.delete("/api/venues/{venue_id}/gigs/{gig_id}/artist-note/{artist_id}")
def clear_venue_gig_note(venue_id: int, gig_id: int, artist_id: int,
                         user=Depends(get_current_user), db=Depends(get_db)):
    """Delete the venue's private note for one NIGHT.

    The running record folds these in, so the owner's "Edit and Delete on
    every entry" needs a delete for them too. It removes the row rather than
    blanking it: `venue_artist_log` filters on a non-empty body, so an empty
    string would vanish from this screen and sit on in Past Gigs as a note
    that looks saved. The PUT above is the editor, already owned by the
    per-night screen -- deliberately not a second editor here, which could
    disagree with the first.
    """
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)
    db.execute(text("""
        DELETE FROM venue_gig_notes
         WHERE venue_id = :vid AND gig_id = :gid AND artist_id = :aid
    """), {"vid": venue_id, "gid": gig_id, "aid": artist_id})
    db.commit()
    return {"ok": True}


@router.get("/api/artists/{artist_id}/venues/{venue_id}/past-gigs")
def get_venue_past_gigs_for_artist(artist_id: int, venue_id: int,
                                   user=Depends(get_current_user), db=Depends(get_db)):
    """Artist-side mirror of get_artist_past_gigs_at_venue (May 2026 part 10j).
    Past-gig history for one venue from the artist's perspective. Same linkage
    union (gigs/slots/contracts/transactions) so cancellations still appear.
    Notes come from artist_gig_notes (the artist's private notes)."""
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)

    try:
        from backend.utils import get_venue_timezone as _gvt
        from datetime import datetime as _dt
        today = _dt.now(_gvt(db, venue_id)).strftime("%Y-%m-%d")
    except Exception:
        from datetime import date as _d
        today = _d.today().isoformat()

    rows = db.execute(text("""
        SELECT DISTINCT g.id AS gig_id, g.date, g.status AS gig_status,
               g.start_time AS gig_start, g.end_time AS gig_end, g.pay AS gig_pay,
               g.title, g.artist_type
        FROM gigs g
        WHERE g.venue_id = :vid
          AND date(g.date) < date(:today)
          AND (
            EXISTS (SELECT 1 FROM gig_slots gs WHERE gs.gig_id = g.id AND gs.artist_id = :aid)
            OR EXISTS (SELECT 1 FROM gig_contracts gc WHERE gc.gig_id = g.id AND gc.artist_id = :aid)
            OR EXISTS (SELECT 1 FROM transactions t WHERE t.gig_id = g.id AND t.artist_id = :aid)
          )
        ORDER BY date(g.date) DESC
    """), {"vid": venue_id, "aid": artist_id, "today": today}).mappings().all()

    slot_map = {}
    for s in db.execute(text("""
        SELECT gs.gig_id, gs.start_time, gs.end_time, gs.pay, gs.status
        FROM gig_slots gs JOIN gigs g ON g.id = gs.gig_id
        WHERE g.venue_id = :vid AND gs.artist_id = :aid
    """), {"vid": venue_id, "aid": artist_id}).mappings().all():
        slot_map[s["gig_id"]] = s

    note_map = {}
    for n in db.execute(text("""
        SELECT gig_id, notes FROM artist_gig_notes
        WHERE artist_id = :aid AND venue_id = :vid
    """), {"aid": artist_id, "vid": venue_id}).mappings().all():
        note_map[n["gig_id"]] = n["notes"]

    out = []
    for r in rows:
        gid = r["gig_id"]
        slot = slot_map.get(gid)
        start = (slot["start_time"] if slot else None) or r["gig_start"]
        end   = (slot["end_time"]   if slot else None) or r["gig_end"]
        pay = float((slot["pay"] if slot and slot.get("pay") is not None else r["gig_pay"]) or 0)

        gig_status = (r["gig_status"] or "").lower()
        slot_status = (slot["status"] if slot else "") or ""
        if gig_status == "cancelled":
            disp = "Cancelled"
        elif slot_status == "booked" or gig_status == "booked":
            disp = "Booked"
        elif slot_status == "cancelled":
            disp = "Cancelled"
        elif slot_status in ("pending_contract", "awaiting_venue_contract", "pending_venue_approval"):
            disp = "Contract Pending"
        else:
            disp = (gig_status or "unknown").replace("_", " ").title()

        out.append({
            "gig_id": gid, "date": r["date"],
            "start_time": start, "end_time": end,
            "pay": round(pay, 2), "status": disp,
            "title": r["title"] or "", "notes": note_map.get(gid, "") or "",
            "artist_type": r["artist_type"] or "",
        })

    venue_name = db.execute(text("SELECT venue_name FROM venues WHERE id = :vid"), {"vid": venue_id}).scalar() or "Venue"
    return {"venue_id": venue_id, "venue_name": venue_name, "gigs": out}


@router.put("/api/artists/{artist_id}/gigs/{gig_id}/venue-note/{venue_id}")
async def save_artist_gig_note(artist_id: int, gig_id: int, venue_id: int,
                               request: Request, user=Depends(get_current_user), db=Depends(get_db)):
    """Save the artist's private note for a (gig, venue) pair. Upsert."""
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)
    data = await request.json()
    notes = (data.get("notes") or "").strip()[:4000]
    db.execute(text("""
        INSERT INTO artist_gig_notes (artist_id, gig_id, venue_id, notes, updated_at)
        VALUES (:aid, :gid, :vid, :notes, CURRENT_TIMESTAMP)
        ON CONFLICT(artist_id, gig_id, venue_id)
        DO UPDATE SET notes = :notes, updated_at = CURRENT_TIMESTAMP
    """), {"aid": artist_id, "gid": gig_id, "vid": venue_id, "notes": notes})
    db.commit()
    return {"ok": True}


@router.get("/api/artists/{artist_id}/gigs-at-venue/{venue_id}")
def get_artist_gigs_at_venue(artist_id: int, venue_id: int, db=Depends(get_db)):
    """Get artist's gigs at a specific venue ordered by closest date first"""
    # Jul 2026 refactor: was two queries (single-slot via gigs.artist_id,
    # multi-slot via gig_slots.artist_id) merged with Python dedup. Post-
    # backfill every booked/pending slot carries artist_id, so one slot-only
    # query returns the same union. No status filter — this endpoint has
    # always included past/cancelled gigs so venues see full history.
    slot_gigs = db.execute(
        text("""
            SELECT DISTINCT g.id, g.date, gs.start_time, gs.end_time,
                            gs.status, g.title, gs.pay
            FROM gig_slots gs
            JOIN gigs g ON gs.gig_id = g.id
            WHERE gs.artist_id = :artist_id
                AND g.venue_id = :venue_id
            ORDER BY
                CASE WHEN g.date >= :today THEN 0 ELSE 1 END,
                ABS(JULIANDAY(g.date) - JULIANDAY(:today))
        """),
        {"artist_id": artist_id, "venue_id": venue_id,
         "today": _VenueClock(db=db).today(int(venue_id)).isoformat()}
    ).mappings().all()

    return [dict(r) for r in slot_gigs]

@router.put("/api/preferred-artists/{id}/approve")
@limiter.limit("10/minute")
def approve_preferred_artist(id: int, request: Request,
                            # 2026-10-08: optional note back to the artist. A denial with a
                            # reason is worth far more than a bare one.
                            data: dict | None = Body(default=None),
                            db=Depends(get_db), user=Depends(get_current_user)):
    """Approve a preferred artist request"""
    from datetime import datetime
    from backend.utils import check_venue_access
    decision_note = str((data or {}).get("decision_note") or "").strip()[:MAX_REQUEST_NOTE]

    # Get request details
    request_info = db.execute(
        text("""
            SELECT pa.artist_id, pa.venue_id,
                   a.name as artist_name,
                   v.venue_name, v.user_id as venue_user_id,
                   u_artist.email as artist_email
            FROM preferred_artists pa
            JOIN artists a ON pa.artist_id = a.id
            JOIN venues v ON pa.venue_id = v.id
            LEFT JOIN users u_artist ON a.user_id = u_artist.id
            WHERE pa.id = :id
        """),
        {"id": id}
    ).mappings().first()
    if not request_info:
        raise HTTPException(404, "Request not found")
    # Audit fix (May 2026): authorize the venue side. Without this any
    # authenticated user could approve themselves into preferred status at
    # any venue (frontend silently swallowed the response so the bug was
    # invisible during venue testing).
    check_venue_access(db, request_info["venue_id"], user.id)

    db.execute(
        text("UPDATE preferred_artists SET status = 'approved', decision_note = :note WHERE id = :id"),
        {"id": id, "note": decision_note or None}
    )
    
    if request_info:
        # v73: clear the pending "preferred_request" rows for this pair.
        #
        # EVERY copy, on both sides (2026-11-30). This was scoped to
        # `user_id = :artist_user_id`, which is one user on one side, and
        # the row it most needed to clear was on the other: the venue
        # team's copy is `notification_type='preferred_request'` too, and
        # `activity-center.js` draws APPROVE and DENY on it. So a decided
        # request left every venue user holding a live pair of buttons for
        # a decision already made -- and the artist's copy survived for
        # anyone on the act who was not its owner. A request has exactly
        # one pending state, so no copy of "this is waiting on you"
        # belongs anywhere once it is answered; the decision rows written
        # just below are what replaces them on both pages.
        db.execute(
            text("""
                DELETE FROM notifications
                WHERE notification_type = 'preferred_request'
                AND artist_id = :artist_id
                AND venue_id = :venue_id
            """),
            {
                "artist_id": request_info["artist_id"],
                "venue_id": request_info["venue_id"]
            }
        )
        
        # Notify artist
        # EVERY user on the ACT, not just whoever registered it
        # (2026-11-30). `notify_artist_team` stamps the audience itself,
        # which is why this is a helper call and not the single INSERT it
        # was: the sentence is the act's and reads in second person, so
        # without `entity_type='artist'` the Activity Center renders it on
        # the venue's page as well.
        _nsvc_pa.notify_artist_team(
            db, request_info["artist_id"], 'preferred_approved',
            'Preferred Status Approved!',
            f"{request_info['venue_name']} has approved you as a "
            f"preferred artist!"
            + (f"\n\n“{decision_note}”" if decision_note else ""),
            venue_id=request_info["venue_id"])

        # Notify venue
        # 2026-11-21, the owner: *"the activity center is showing duplicates
        # or similar notifications...on preferred status approvals"*.
        #
        # These two rows are NOT a double-send: one tells the artist "you
        # were approved", the other tells the venue "you approved X".
        # Different recipients, different sentences, both wanted. What he
        # saw came from one human owning both sides -- `entity_users` exists
        # for exactly that, and his own account holds venue 1 and artist 3
        # among others -- so both halves landed in one Activity Center, and
        # the REVOKE pair carries the identical title on both sides.
        #
        # The answer THEN was to drop this row. The answer now is the
        # audience stamp, which keeps each row off the other party's page
        # without either side losing its own; see below for why the change
        # was necessary rather than merely tidier.
        # The receipt to whoever pressed the button, and the same news in
        # the third person to everyone else on the venue -- the shape the
        # money paths in `stripe_connect.py` have used since 2026-11-24.
        # Two separate things were wrong here until 2026-11-30.
        #
        # It was addressed to `venues.user_id`, so a manager approving an
        # artist left the OWNER holding "You approved ..." for something
        # they had not done, and left the manager who did it with nothing.
        #
        # And it was SUPPRESSED whenever the venue's owner and the act's
        # owner are the same person, so that one human would not read one
        # action as two events. That was right while this Activity Center
        # told the two sides apart by `notification_type`; since
        # 2026-11-17 it filters on `entity_type`/`entity_id`, so the
        # artist-side row no longer reaches the venue page at all and
        # suppressing this one merely loses the event there. Same
        # correction as `contracts.py`'s contract-status pair and
        # `notify_gig_booked`'s merged row, both 2026-11-30: one framed
        # row per side, and let the filter do the hiding.
        _nsvc_pa.create_notification(
            db, user.id, 'preferred_approved', 'Preferred Artist Approved',
            f"You approved {request_info['artist_name']} as a preferred "
            f"artist.",
            venue_id=request_info["venue_id"],
            artist_id=request_info["artist_id"],
            entity_type='venue', entity_id=request_info["venue_id"])
        _nsvc_pa.notify_venue_team(
            db, request_info["venue_id"], 'preferred_approved',
            'Preferred Artist Approved',
            f"{request_info['artist_name']} was approved as a preferred "
            f"artist.",
            artist_id=request_info["artist_id"],
            exclude_user_id=user.id)

    
    # COMMIT BEFORE NOTIFYING (2026-11-20). The owner: *"trying to revoke
    # artist preferred status...the button doesn't do anything, then 10
    # seconds later get the popup 'Could not revoke preferred status.'"*
    #
    # The journal said `sqlite3.OperationalError: database is locked` on
    # this route's own UPDATE. SQLite takes ONE writer, and `db.commit()`
    # sat after the email loop -- so the transaction was held open across
    # several seconds of SMTP per recipient, while `EmailService` wrote
    # `email_log` on a different connection ("email_log write failed:
    # database is locked"). A second click then could not get the lock at
    # all, and four real artists were emailed "your preferred status ended"
    # for a change that never committed.
    #
    # This is the lesson CLAUDE.md records for `_claim_once`, one route
    # along: do the database work, COMMIT, and only then talk to the
    # outside world. The decision is durable before anyone is told about
    # it, the write lock is held for milliseconds instead of seconds, and a
    # mail failure can no longer roll back the thing it was announcing.
    db.commit()

    # v76: Send email notifications
    # v97: Send to ALL users with access to artist/venue
    try:
        from backend.email_service import EmailService
        email_service = EmailService(db)

        # How this venue fills its dates, so the templates below can say the
        # true thing. Four of these emails promised the artist they could
        # "auto-book gigs at this venue", which at a hand-booking venue is
        # precisely what `block_direct_booking` refuses -- so the first
        # thing a VENUE_BOOKS venue's best artists were told about the
        # relationship was wrong about the one thing that matters.
        # Conditional wording in one template, not a second template; see
        # `booking_mode.booking_vars` for why.
        from backend.services import booking_mode as _bmode
        _bmode_vars = _bmode.booking_vars(db, request_info["venue_id"])
        
        # 2026-11-16: tell the artist about the venue's W-9 requirement HERE,
        # in the approval email, instead of letting them discover it from a
        # 403 at the end of a booking. Rendered by the {{#requires_w9}} block
        # in the template, so an artist who already holds a current W-9 — or
        # a venue that doesn't ask for one — sees nothing. Computed once, not
        # per recipient: every user on the artist gets the same answer.
        try:
            from backend.routes.tax import w9_gate_state
            _w9_flag = '1' if w9_gate_state(
                db, request_info["venue_id"], request_info["artist_id"]
            ).get("blocked") else ''
        except Exception:
            _w9_flag = ''

        # Send notification email to ALL artist users
        artist_users = get_all_entity_users(db, 'artist', request_info["artist_id"])
        for au in artist_users:
            email_service.send_notification_email(
                user_email=au["email"],
                user_id=au["user_id"],
                notification_type='artist_preferred_approved',
                variables={
                    'artist_name': request_info['artist_name'],
                    'venue_name': request_info['venue_name'],
                    'artist_id': str(request_info['artist_id']),
                    'venue_id': str(request_info['venue_id']),
                    'requires_w9': _w9_flag,
                    # True wording for this venue's mode; see
                    # `booking_mode.booking_vars`.
                    **_bmode_vars,
                }
            )
        
        # Send confirmation email to ALL venue users
        venue_users = get_all_entity_users(db, 'venue', request_info["venue_id"])
        for vu in venue_users:
            email_service.send_notification_email(
                user_email=vu["email"],
                user_id=vu["user_id"],
                notification_type='venue_preferred_approved',
                variables={
                    'artist_name': request_info['artist_name'],
                    'venue_name': request_info['venue_name'],
                    'artist_id': str(request_info['artist_id']),
                    'venue_id': str(request_info['venue_id']),
                    # True wording for this venue's mode; see
                    # `booking_mode.booking_vars`.
                    **_bmode_vars,
                }
            )
    except Exception as e:
        # Jul 2026 audit (E-H4): don't silent-pass on SMTP failure — leave a log breadcrumb.
        import logging as _pa_log
        _pa_log.getLogger("gigsfill.preferred_artists").warning(
            f"preferred-artist email dispatch failed (silent-pass replaced by log): {e}"
        )

    # Audit trail (Jul 2026): every preferred_artists mutation writes to
    # admin_audit_log so if a row goes missing later we have a paper
    # trail — see incident 2026-07-13 where Fifty Proof's row at
    # 14 Cannons vanished with no reconstructable cause.
    try:
        from backend.utils import log_admin_action
        log_admin_action(
            db, user, "preferred_approve",
            target_table="preferred_artists", target_id=id,
            metadata={
                "venue_id": int(request_info["venue_id"]),
                "artist_id": int(request_info["artist_id"]),
                "artist_name": request_info["artist_name"],
                "venue_name": request_info["venue_name"],
            },
        )
    except Exception:
        pass

    db.commit()
    return {"ok": True}

@router.put("/api/preferred-artists/{id}/deny")
@limiter.limit("10/minute")
def deny_preferred_artist(id: int, request: Request,
                         # 2026-10-08: optional note back to the artist. A denial with a
                         # reason is worth far more than a bare one.
                         data: dict | None = Body(default=None),
                         db=Depends(get_db), user=Depends(get_current_user)):
    """Deny a preferred artist request"""
    from datetime import datetime
    from backend.utils import check_venue_access
    decision_note = str((data or {}).get("decision_note") or "").strip()[:MAX_REQUEST_NOTE]

    # Get request details
    request_info = db.execute(
        text("""
            SELECT pa.artist_id, pa.venue_id,
                   a.name as artist_name,
                   v.venue_name, v.user_id as venue_user_id,
                   u_artist.email as artist_email
            FROM preferred_artists pa
            JOIN artists a ON pa.artist_id = a.id
            JOIN venues v ON pa.venue_id = v.id
            LEFT JOIN users u_artist ON a.user_id = u_artist.id
            WHERE pa.id = :id
        """),
        {"id": id}
    ).mappings().first()
    if not request_info:
        raise HTTPException(404, "Request not found")
    # Audit fix (May 2026): authorize the venue side.
    check_venue_access(db, request_info["venue_id"], user.id)

    db.execute(
        text("UPDATE preferred_artists SET status = 'denied', decision_note = :note WHERE id = :id"),
        {"id": id, "note": decision_note or None}
    )
    
    if request_info:
        # v73: clear the pending "preferred_request" rows for this pair.
        #
        # EVERY copy, on both sides (2026-11-30). This was scoped to
        # `user_id = :artist_user_id`, which is one user on one side, and
        # the row it most needed to clear was on the other: the venue
        # team's copy is `notification_type='preferred_request'` too, and
        # `activity-center.js` draws APPROVE and DENY on it. So a decided
        # request left every venue user holding a live pair of buttons for
        # a decision already made -- and the artist's copy survived for
        # anyone on the act who was not its owner. A request has exactly
        # one pending state, so no copy of "this is waiting on you"
        # belongs anywhere once it is answered; the decision rows written
        # just below are what replaces them on both pages.
        db.execute(
            text("""
                DELETE FROM notifications
                WHERE notification_type = 'preferred_request'
                AND artist_id = :artist_id
                AND venue_id = :venue_id
            """),
            {
                "artist_id": request_info["artist_id"],
                "venue_id": request_info["venue_id"]
            }
        )
        
        # Notify artist
        # EVERY user on the ACT -- see the note in
        # `approve_preferred_artist`. A reason turns a flat rejection into
        # something an artist can act on: "try us in spring" is a
        # different message from silence.
        _nsvc_pa.notify_artist_team(
            db, request_info["artist_id"], 'preferred_denied',
            'Preferred Status Denied',
            f"{request_info['venue_name']} has denied your preferred "
            f"artist request."
            + (f"\n\n“{decision_note}”" if decision_note else ""),
            venue_id=request_info["venue_id"])

        # Notify venue
        # 2026-11-21, the owner: *"the activity center is showing duplicates
        # or similar notifications...on preferred status approvals"*.
        #
        # These two rows are NOT a double-send: one tells the artist "you
        # were approved", the other tells the venue "you approved X".
        # Different recipients, different sentences, both wanted. What he
        # saw came from one human owning both sides -- `entity_users` exists
        # for exactly that, and his own account holds venue 1 and artist 3
        # among others -- so both halves landed in one Activity Center, and
        # the REVOKE pair carries the identical title on both sides.
        #
        # The answer THEN was to drop this row. The answer now is the
        # audience stamp, which keeps each row off the other party's page
        # without either side losing its own; see below for why the change
        # was necessary rather than merely tidier.
        # Receipt to whoever pressed it, third person to the rest of the
        # venue, and no suppression when one human owns both sides -- see
        # the note in `approve_preferred_artist` for all three reasons.
        _nsvc_pa.create_notification(
            db, user.id, 'preferred_denied', 'Preferred Artist Denied',
            f"You denied {request_info['artist_name']}'s preferred artist "
            f"request.",
            venue_id=request_info["venue_id"],
            artist_id=request_info["artist_id"],
            entity_type='venue', entity_id=request_info["venue_id"])
        _nsvc_pa.notify_venue_team(
            db, request_info["venue_id"], 'preferred_denied',
            'Preferred Artist Denied',
            f"{request_info['artist_name']}'s preferred artist request "
            f"was denied.",
            artist_id=request_info["artist_id"],
            exclude_user_id=user.id)

    
    # COMMIT BEFORE NOTIFYING (2026-11-20). The owner: *"trying to revoke
    # artist preferred status...the button doesn't do anything, then 10
    # seconds later get the popup 'Could not revoke preferred status.'"*
    #
    # The journal said `sqlite3.OperationalError: database is locked` on
    # this route's own UPDATE. SQLite takes ONE writer, and `db.commit()`
    # sat after the email loop -- so the transaction was held open across
    # several seconds of SMTP per recipient, while `EmailService` wrote
    # `email_log` on a different connection ("email_log write failed:
    # database is locked"). A second click then could not get the lock at
    # all, and four real artists were emailed "your preferred status ended"
    # for a change that never committed.
    #
    # This is the lesson CLAUDE.md records for `_claim_once`, one route
    # along: do the database work, COMMIT, and only then talk to the
    # outside world. The decision is durable before anyone is told about
    # it, the write lock is held for milliseconds instead of seconds, and a
    # mail failure can no longer roll back the thing it was announcing.
    db.commit()

    # v76: Send email notifications
    # v97: Send to ALL users with access to artist/venue
    try:
        from backend.email_service import EmailService
        email_service = EmailService(db)

        # How this venue fills its dates, so the templates below can say the
        # true thing. Four of these emails promised the artist they could
        # "auto-book gigs at this venue", which at a hand-booking venue is
        # precisely what `block_direct_booking` refuses -- so the first
        # thing a VENUE_BOOKS venue's best artists were told about the
        # relationship was wrong about the one thing that matters.
        # Conditional wording in one template, not a second template; see
        # `booking_mode.booking_vars` for why.
        from backend.services import booking_mode as _bmode
        _bmode_vars = _bmode.booking_vars(db, request_info["venue_id"])
        
        # Send notification email to ALL artist users
        artist_users = get_all_entity_users(db, 'artist', request_info["artist_id"])
        for au in artist_users:
            email_service.send_notification_email(
                user_email=au["email"],
                user_id=au["user_id"],
                notification_type='artist_preferred_denied',
                variables={
                    'artist_name': request_info['artist_name'],
                    'venue_name': request_info['venue_name'],
                    'artist_id': str(request_info['artist_id']),
                    'venue_id': str(request_info['venue_id']),
                    # The deny block computed these and then never passed
                    # them, so both mode sections collapsed and the email
                    # lost the sentence saying what preferred status means
                    # at this venue (2026-11-21).
                    **_bmode_vars,
                }
            )
        
        # Send confirmation email to ALL venue users
        venue_users = get_all_entity_users(db, 'venue', request_info["venue_id"])
        for vu in venue_users:
            email_service.send_notification_email(
                user_email=vu["email"],
                user_id=vu["user_id"],
                notification_type='venue_preferred_denied',
                variables={
                    'artist_name': request_info['artist_name'],
                    'venue_name': request_info['venue_name'],
                    'artist_id': str(request_info['artist_id']),
                    'venue_id': str(request_info['venue_id']),
                    **_bmode_vars,
                }
            )
    except Exception as e:
        # Jul 2026 audit (E-H4): don't silent-pass on SMTP failure — leave a log breadcrumb.
        import logging as _pa_log
        _pa_log.getLogger("gigsfill.preferred_artists").warning(
            f"preferred-artist email dispatch failed (silent-pass replaced by log): {e}"
        )

    try:
        from backend.utils import log_admin_action
        log_admin_action(
            db, user, "preferred_deny",
            target_table="preferred_artists", target_id=id,
            metadata={
                "venue_id": int(request_info["venue_id"]),
                "artist_id": int(request_info["artist_id"]),
                "artist_name": request_info["artist_name"],
                "venue_name": request_info["venue_name"],
            },
        )
    except Exception:
        pass

    db.commit()
    return {"ok": True}

@router.put("/api/preferred-artists/{id}/revoke")
@limiter.limit("10/minute")
def revoke_preferred_artist(id: int, request: Request, db=Depends(get_db), user=Depends(get_current_user)):
    """
    v73: Revoke preferred status for an artist
    - Changes status from 'approved' to 'revoked'
    - Existing gigs remain untouched
    - Artist cannot book future gigs at this venue
    v97: Added email notifications
    """
    from datetime import datetime
    
    # v97: Get request details INCLUDING email addresses
    request_info = db.execute(
        text("""
            SELECT pa.artist_id, pa.venue_id,
                   a.name as artist_name,
                   v.venue_name, v.user_id as venue_user_id,
                   u_artist.email as artist_email,
                   u_venue.email as venue_email
            FROM preferred_artists pa
            JOIN artists a ON pa.artist_id = a.id
            JOIN venues v ON pa.venue_id = v.id
            LEFT JOIN users u_artist ON a.user_id = u_artist.id
            LEFT JOIN users u_venue ON v.user_id = u_venue.id
            WHERE pa.id = :id AND pa.status = 'approved'
        """),
        {"id": id}
    ).mappings().first()
    
    if not request_info:
        raise HTTPException(404, "Preferred artist relationship not found or not approved")

    # Audit fix (May 2026): authorize the venue side.
    from backend.utils import check_venue_access
    check_venue_access(db, request_info["venue_id"], user.id)

    # v73: Update status to 'revoked'
    db.execute(
        text("UPDATE preferred_artists SET status = 'revoked' WHERE id = :id"),
        {"id": id}
    )
    
    # Notify artist
    # EVERY user on the ACT -- see the note in
    # `approve_preferred_artist`.
    _nsvc_pa.notify_artist_team(
        db, request_info["artist_id"], 'preferred_revoked',
        'Preferred Status Revoked',
        f"{request_info['venue_name']} has revoked your preferred artist "
        f"status. You can no longer book future gigs at this venue.",
        venue_id=request_info["venue_id"])

    # Notify venue
    # 2026-11-21, the owner: *"the activity center is showing duplicates
    # or similar notifications...on preferred status approvals"*.
    #
    # These two rows are NOT a double-send: one tells the artist "you
    # were approved", the other tells the venue "you approved X".
    # Different recipients, different sentences, both wanted. What he
    # saw came from one human owning both sides -- `entity_users` exists
    # for exactly that, and his own account holds venue 1 and artist 3
    # among others -- so both halves landed in one Activity Center, and
    # the REVOKE pair carries the identical title on both sides.
    #
    # The answer THEN was to drop this row. The answer now is the
    # audience stamp, which keeps each row off the other party's page
    # without either side losing its own; see below for why the change
    # was necessary rather than merely tidier.
    # Receipt to whoever pressed it, third person to the rest of the
    # venue, and no suppression when one human owns both sides -- see
    # the note in `approve_preferred_artist` for all three reasons.
    _nsvc_pa.create_notification(
        db, user.id, 'preferred_revoked', 'Preferred Status Revoked',
        f"You revoked preferred status for {request_info['artist_name']}.",
        venue_id=request_info["venue_id"],
        artist_id=request_info["artist_id"],
        entity_type='venue', entity_id=request_info["venue_id"])
    _nsvc_pa.notify_venue_team(
        db, request_info["venue_id"], 'preferred_revoked',
        'Preferred Status Revoked',
        f"Preferred status for {request_info['artist_name']} was revoked.",
        artist_id=request_info["artist_id"],
        exclude_user_id=user.id)

    
    # COMMIT BEFORE NOTIFYING (2026-11-20). The owner: *"trying to revoke
    # artist preferred status...the button doesn't do anything, then 10
    # seconds later get the popup 'Could not revoke preferred status.'"*
    #
    # The journal said `sqlite3.OperationalError: database is locked` on
    # this route's own UPDATE. SQLite takes ONE writer, and `db.commit()`
    # sat after the email loop -- so the transaction was held open across
    # several seconds of SMTP per recipient, while `EmailService` wrote
    # `email_log` on a different connection ("email_log write failed:
    # database is locked"). A second click then could not get the lock at
    # all, and four real artists were emailed "your preferred status ended"
    # for a change that never committed.
    #
    # This is the lesson CLAUDE.md records for `_claim_once`, one route
    # along: do the database work, COMMIT, and only then talk to the
    # outside world. The decision is durable before anyone is told about
    # it, the write lock is held for milliseconds instead of seconds, and a
    # mail failure can no longer roll back the thing it was announcing.
    db.commit()

    # v97: Send email notifications to ALL users with access
    try:
        from backend.email_service import EmailService
        email_service = EmailService(db)

        # How this venue fills its dates, so the templates below can say the
        # true thing. Four of these emails promised the artist they could
        # "auto-book gigs at this venue", which at a hand-booking venue is
        # precisely what `block_direct_booking` refuses -- so the first
        # thing a VENUE_BOOKS venue's best artists were told about the
        # relationship was wrong about the one thing that matters.
        # Conditional wording in one template, not a second template; see
        # `booking_mode.booking_vars` for why.
        from backend.services import booking_mode as _bmode
        _bmode_vars = _bmode.booking_vars(db, request_info["venue_id"])
        
        # Send notification email to ALL artist users
        artist_users = get_all_entity_users(db, 'artist', request_info["artist_id"])
        for au in artist_users:
            email_service.send_notification_email(
                user_email=au["email"],
                user_id=au["user_id"],
                notification_type='artist_preferred_revoked',
                variables={
                    'artist_name': request_info['artist_name'],
                    'venue_name': request_info['venue_name'],
                    'artist_id': str(request_info['artist_id']),
                    'venue_id': str(request_info['venue_id']),
                    # True wording for this venue's mode; see
                    # `booking_mode.booking_vars`.
                    **_bmode_vars,
                }
            )
        
        # Send confirmation email to ALL venue users
        venue_users = get_all_entity_users(db, 'venue', request_info["venue_id"])
        for vu in venue_users:
            email_service.send_notification_email(
                user_email=vu["email"],
                user_id=vu["user_id"],
                notification_type='venue_preferred_revoked',
                variables={
                    'artist_name': request_info['artist_name'],
                    'venue_name': request_info['venue_name'],
                    'artist_id': str(request_info['artist_id']),
                    'venue_id': str(request_info['venue_id']),
                    # True wording for this venue's mode; see
                    # `booking_mode.booking_vars`.
                    **_bmode_vars,
                }
            )
    except Exception as e:
        # Jul 2026 audit (E-H4): don't silent-pass on SMTP failure — leave a log breadcrumb.
        import logging as _pa_log
        _pa_log.getLogger("gigsfill.preferred_artists").warning(
            f"preferred-artist email dispatch failed (silent-pass replaced by log): {e}"
        )

    try:
        from backend.utils import log_admin_action
        log_admin_action(
            db, user, "preferred_revoke",
            target_table="preferred_artists", target_id=id,
            metadata={
                "venue_id": int(request_info["venue_id"]),
                "artist_id": int(request_info["artist_id"]),
                "artist_name": request_info["artist_name"],
                "venue_name": request_info["venue_name"],
            },
        )
    except Exception:
        pass

    db.commit()
    return {"ok": True}


@router.delete("/api/preferred-artists/{id}")
@limiter.limit("20/minute")
def forget_preferred_artist(id: int, request: Request, db=Depends(get_db),
                            user=Depends(get_current_user)):
    """Remove a settled preferred-artist record from the venue's list.

    2026-11-20, the owner: *"maybe on venue page, My Artists tab, under
    'preferred status revoked/banned', on each row we should give the venue
    user a delete/trashcan button so they can remove artists they don't
    want to see there anymore?"*

    Only a **settled** row can go: `revoked` or `denied`. The other two
    states are refused on purpose, and the refusal says which and why:

      * `pending` is a question waiting on this venue. Sweeping it would
        leave the artist waiting forever on an answer that no longer exists
        anywhere -- Deny is the way to say no, and it tells them.
      * `approved` is a live permission. Deleting the row silently strips
        booking access with no notice to the artist; Revoke is the door,
        and it emails them.

    The row is really gone, not tombstoned, which is the point: the artist
    may ask again afterwards, and the venue sees a fresh request rather
    than a resurrected argument. Nothing else is touched -- past gigs,
    contracts and the artist's own notifications are their history, and a
    venue tidying its own list does not get to edit it.
    """
    row = db.execute(
        text("""SELECT pa.id, pa.venue_id, pa.artist_id, pa.status,
                       a.name AS artist_name
                  FROM preferred_artists pa
                  JOIN artists a ON a.id = pa.artist_id
                 WHERE pa.id = :id"""),
        {"id": id}
    ).mappings().first()
    if not row:
        # Already gone. Idempotent on purpose: a double-click on a
        # trashcan must not raise a red modal at the venue.
        return {"ok": True, "deleted": 0}

    from backend.utils import check_venue_access
    check_venue_access(db, row["venue_id"], user.id)

    status = (row["status"] or "").lower()
    if status == "pending":
        raise HTTPException(
            409, f"{row['artist_name']} is still waiting on your answer. "
                 f"Use Deny to turn the request down — that tells them.")
    if status == "approved":
        raise HTTPException(
            409, f"{row['artist_name']} is currently a preferred artist. "
                 f"Use Revoke first; deleting the record would remove "
                 f"their booking access without telling them.")
    if status not in ("revoked", "denied"):
        raise HTTPException(409, f"Cannot remove a '{status}' record.")

    # Audit trail. This is the second code path that hard-deletes a
    # preferred_artists row (ban_artist is the other), so log it with the
    # `before` payload for the same reason.
    try:
        from backend.utils import log_admin_action
        log_admin_action(
            db, user, "preferred_delete_by_venue",
            target_table="preferred_artists", target_id=row["id"],
            before=dict(row),
            metadata={"venue_id": int(row["venue_id"]),
                      "artist_id": int(row["artist_id"]),
                      "artist_name": row["artist_name"],
                      "status": status},
        )
    except Exception:
        pass

    db.execute(text("DELETE FROM preferred_artists WHERE id = :id"), {"id": id})
    db.commit()
    logger.info("[PREFERRED] venue %s removed %s record #%s (artist %s)",
                row["venue_id"], status, row["id"], row["artist_id"])
    return {"ok": True, "deleted": 1, "artist_id": row["artist_id"]}


@router.put("/api/preferred-artists/{id}/override")
async def update_preferred_artist_override(id: int, request: Request, db=Depends(get_db), user=Depends(get_current_user)):
    """Update pay/frequency overrides for a preferred artist"""
    data = await request.json()
    
    # Verify the preferred artist record exists
    record = db.execute(
        text("""
            SELECT pa.id, pa.venue_id, v.user_id
            FROM preferred_artists pa
            JOIN venues v ON pa.venue_id = v.id
            WHERE pa.id = :id
        """),
        {"id": id}
    ).mappings().first()
    
    if not record:
        raise HTTPException(404, "Preferred artist not found")

    # Audit fix (May 2026): authorize the venue side. Without this any
    # authenticated user could rewrite pay overrides on any preferred-artist
    # record at any venue, silently inflating future payouts.
    from backend.utils import check_venue_access
    check_venue_access(db, record["venue_id"], user.id)

    # Update override fields
    updates = []
    params = {"id": id}
    
    if "pay_dollars_override" in data:
        val = data["pay_dollars_override"]
        updates.append("pay_dollars_override = :pay_d")
        params["pay_d"] = int(val) if val is not None and val != '' else None
    
    if "pay_cents_override" in data:
        val = data["pay_cents_override"]
        updates.append("pay_cents_override = :pay_c")
        params["pay_c"] = int(val) if val is not None and val != '' else None
    
    if "frequency_days_override" in data:
        val = data["frequency_days_override"]
        updates.append("frequency_days_override = :freq")
        # `int(val)` raised a bare 500 on anything non-numeric; the
        # helper lands it on None instead, which is this column's own
        # spelling of "no override, use the venue default".
        params["freq"] = coerce_frequency_days(val)
    
    if updates:
        # Snapshot the row before so the audit log captures the
        # original pay/frequency values, not just the new ones.
        _before = db.execute(
            text("SELECT pay_dollars_override, pay_cents_override, "
                 "frequency_days_override FROM preferred_artists WHERE id = :id"),
            {"id": id}
        ).mappings().first()
        # Safe: `updates` list only contains hardcoded column assignment strings
        db.execute(
            text(f"UPDATE preferred_artists SET {', '.join(updates)} WHERE id = :id"),
            params
        )
        try:
            from backend.utils import log_admin_action
            log_admin_action(
                db, user, "preferred_override_update",
                target_table="preferred_artists", target_id=id,
                before=dict(_before) if _before else None,
                after={k: v for k, v in params.items() if k != "id"},
                metadata={"venue_id": int(record["venue_id"])},
                request=request,
            )
        except Exception:
            pass
        db.commit()

    return {"ok": True}


# ─── BAN ARTIST ──────────────────────────────────────────────────────────────

@router.post("/api/venues/{venue_id}/ban-artist/{artist_id}")
def ban_artist(venue_id: int, artist_id: int, data: dict = {},
               user=Depends(get_current_user), db=Depends(get_db)):
    """Permanently ban an artist from a venue. Removes preferred status too."""
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)

    # Verify artist exists
    artist = db.execute(
        text("SELECT id, name, user_id FROM artists WHERE id = :aid"),
        {"aid": artist_id}
    ).mappings().first()
    if not artist:
        raise HTTPException(404, "Artist not found")

    reason = (data.get("reason") or "").strip()

    # Insert ban (ignore if already banned)
    db.execute(
        text("""INSERT OR IGNORE INTO venue_artist_bans
                (venue_id, artist_id, banned_by, reason)
                VALUES (:vid, :aid, :uid, :reason)"""),
        {"vid": venue_id, "aid": artist_id, "uid": user.id, "reason": reason}
    )

    # Snapshot the row we're about to nuke so the audit log has a
    # `before` payload — the DELETE below is destructive and this is
    # the last chance to record what existed.
    _pa_before = db.execute(
        text("SELECT id, status, pay_dollars_override, pay_cents_override, "
             "frequency_days_override, created_at "
             "FROM preferred_artists WHERE venue_id = :vid AND artist_id = :aid"),
        {"vid": venue_id, "aid": artist_id}
    ).mappings().first()

    # Remove from preferred_artists entirely
    db.execute(
        text("DELETE FROM preferred_artists WHERE venue_id = :vid AND artist_id = :aid"),
        {"vid": venue_id, "aid": artist_id}
    )

    # Remove from waitlists at this venue
    db.execute(
        text("""DELETE FROM gig_waitlist WHERE artist_id = :aid
                AND gig_id IN (SELECT id FROM gigs WHERE venue_id = :vid)"""),
        {"aid": artist_id, "vid": venue_id}
    )
    db.execute(
        text("""DELETE FROM waitlist_offered WHERE artist_id = :aid
                AND gig_id IN (SELECT id FROM gigs WHERE venue_id = :vid)"""),
        {"aid": artist_id, "vid": venue_id}
    )

    # Audit trail — this is the ONLY code path that hard-deletes a
    # preferred_artists row, so log it aggressively. Includes the row
    # snapshot in `before_json` for full forensic reconstruction.
    try:
        from backend.utils import log_admin_action
        log_admin_action(
            db, user, "preferred_delete_by_ban",
            target_table="preferred_artists",
            target_id=(_pa_before["id"] if _pa_before else None),
            before=dict(_pa_before) if _pa_before else None,
            metadata={
                "venue_id": int(venue_id),
                "artist_id": int(artist_id),
                "artist_name": artist["name"] if artist else None,
                "reason": reason,
            },
        )
    except Exception:
        pass

    db.commit()

    # Notify artist via Activity Center + email
    venue = db.execute(
        text("SELECT venue_name FROM venues WHERE id = :vid"), {"vid": venue_id}
    ).mappings().first()
    venue_name = venue["venue_name"] if venue else "A venue"
    try:
        # The whole ACT (2026-11-30). The EMAIL below already fans out
        # over `get_all_entity_users` -- its own comment says so -- while
        # this row went to `artists.user_id` alone. That is the Wolfe
        # Canyon finding exactly inverted: the inbox reached everybody and
        # the Activity Center reached one person, so checking that the
        # notice "went out" confirmed nothing about the row. This is also
        # the sentence the owner reported from the wrong page on 11-21,
        # which is how we know it is read.
        _nsvc_pa.notify_artist_team(
            db, artist_id, "preferred_revoked", "Booking Access Removed",
            f"You are no longer able to book gigs at {venue_name}.",
            venue_id=venue_id)
        db.commit()
    except Exception as _e:
        pass

    # Audit fix (May 2026 part 10g): email the artist about the access removal.
    # Previously only an in-app notification fired; the artist had no idea
    # unless they happened to open the app. Tone is neutral ("access removed")
    # rather than punitive. Fans out to all of the artist's entity_users.
    try:
        from backend.email_service import EmailService
        from backend.utils import get_all_entity_users
        es = EmailService(db)
        if es.enabled:
            logo = "https://gigsfill.com/app/static/img/gigsfill-logo_light.png"
            html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"></head>
<body style="margin:0;padding:0;background:#f8f9fa;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f8f9fa;"><tr><td style="padding:40px 20px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;margin:0 auto;background:#fff;border-radius:8px;box-shadow:0 1px 3px rgba(0,0,0,0.08);">
<tr><td style="padding:32px 40px 24px;border-bottom:1px solid #eee;">
<img src="{logo}" alt="GigsFill" width="160" height="40" style="display:block;border:0;">
</td></tr>
<tr><td style="padding:32px 40px;">
<h1 style="margin:0 0 16px;font-size:20px;font-weight:600;color:#111827;">Booking access updated</h1>
<p style="margin:0 0 16px;font-size:15px;line-height:1.6;color:#4b5563;">
Hi {artist['name']}, <strong>{venue_name}</strong> has removed your access to book gigs at their venue,
and you are no longer one of their preferred artists.</p>
<p style="margin:0 0 16px;font-size:14px;line-height:1.6;color:#6b7280;">
You can still discover and book gigs at other venues on GigsFill. If you believe this was a mistake,
you're welcome to reach out to the venue directly.</p>
</td></tr>
<tr><td style="padding:24px 40px;background:#f8f9fa;border-top:1px solid #eee;">
<p style="margin:0;color:#9ca3af;font-size:12px;text-align:center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color:#9ca3af;text-decoration:none;">gigsfill.com</a></p>
</td></tr>
</table></td></tr></table></body></html>"""
            subject = f"Your booking access at {venue_name} has been removed"
            # Email every user on the artist account (owner + team members)
            sent_to = set()
            for u in get_all_entity_users(db, "artist", artist_id):
                _em = db.execute(text("SELECT email FROM users WHERE id = :uid"), {"uid": u["user_id"]}).scalar()
                if _em and _em not in sent_to:
                    es._send_raw_email(to_email=_em, subject=subject, html_body=html)
                    sent_to.add(_em)
    except Exception as _e:
        logger.warning(f"Ban-notification email failed for artist {artist_id}: {_e}")

    return {"ok": True, "banned": True}


@router.delete("/api/venues/{venue_id}/ban-artist/{artist_id}")
def unban_artist(venue_id: int, artist_id: int,
                 user=Depends(get_current_user), db=Depends(get_db)):
    """Remove a ban — artist returns to 'revoked' status (they were preferred-
    capable before the ban; lifting the ban doesn't auto-restore Preferred, but
    it shouldn't erase their history either).

    Part 10j: on unban, if the artist has ANY gig history at this venue, restore
    a preferred_artists row with status='revoked' so they land in the
    "Preferred Revoked" bubble (their past gigs stay reachable). Artists with no
    history get no row — nothing to surface. Only inserts if no row exists.
    """
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)
    db.execute(
        text("DELETE FROM venue_artist_bans WHERE venue_id = :vid AND artist_id = :aid"),
        {"vid": venue_id, "aid": artist_id}
    )

    # Does the artist have gig history at this venue?
    has_history = db.execute(text("""
        SELECT 1 FROM gigs g
        WHERE g.venue_id = :vid AND (
            EXISTS (SELECT 1 FROM gig_slots gs WHERE gs.gig_id = g.id AND gs.artist_id = :aid)
            OR EXISTS (SELECT 1 FROM gig_contracts gc WHERE gc.gig_id = g.id AND gc.artist_id = :aid)
            OR EXISTS (SELECT 1 FROM transactions t WHERE t.gig_id = g.id AND t.artist_id = :aid)
        ) LIMIT 1
    """), {"vid": venue_id, "aid": artist_id}).first()

    if has_history:
        existing = db.execute(text(
            "SELECT id FROM preferred_artists WHERE venue_id = :vid AND artist_id = :aid"
        ), {"vid": venue_id, "aid": artist_id}).first()
        if not existing:
            db.execute(text("""
                INSERT INTO preferred_artists (venue_id, artist_id, status)
                VALUES (:vid, :aid, 'revoked')
            """), {"vid": venue_id, "aid": artist_id})
    db.commit()
    return {"ok": True, "unbanned": True}


@router.get("/api/venues/{venue_id}/banned-artists")
def get_banned_artists(venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Get list of banned artists for a venue."""
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)
    rows = db.execute(
        text("""SELECT vab.artist_id, a.name as artist_name, vab.reason, vab.created_at
                FROM venue_artist_bans vab
                JOIN artists a ON a.id = vab.artist_id
                WHERE vab.venue_id = :vid
                ORDER BY vab.created_at DESC"""),
        {"vid": venue_id}
    ).mappings().all()
    return [dict(r) for r in rows]
