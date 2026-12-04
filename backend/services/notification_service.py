"""
Notification Service
=====================
Single source of truth for creating in-app notifications for gig events.
Replaces 16+ copy-pasted INSERT INTO notifications blocks in gigs.py.

Handles same-user deduplication (when artist and venue are owned by same user).
"""

import logging
from datetime import datetime, timezone
from sqlalchemy import text

logger = logging.getLogger("gigsfill.services.notifications")


def format_time_12hr(time_str):
    """Format 24h time string to 12h format."""
    if not time_str:
        return ""
    try:
        parts = time_str.split(":")
        h, m = int(parts[0]), int(parts[1])
        period = "AM" if h < 12 else "PM"
        h = h % 12 or 12
        return f"{h}:{m:02d} {period}"
    except (ValueError, IndexError):
        return time_str


def clear_actioned(db, notification_type, artist_id=None, venue_id=None,
                   gig_id=None, gig_is_null=False):
    """Take an ANSWERED prompt off everybody's Activity Center.

    2026-12-01, the owner, on a hold offer the act had already booked:
    *"we should auto remove the activity center notification as it's
    confusing and clutters up the actual messages that are important.
    artist user addressed this, no need to keep this notice as it is now
    irrelevant."*

    Three call sites already did this by hand, each correctly scoped to
    the thing decided rather than to a person -- `waitlist.
    _clear_waitlist_offer_notification` (gig + artist),
    `preferred_artists` (artist + venue) and `contracts` (gig +
    types). This is the same rule with one speller, because the scope is
    where it goes wrong: a DELETE narrowed to `user_id` clears the row
    for whoever pressed the button and leaves every teammate holding a
    live control for a settled question, which is exactly what
    `preferred_artists` did until it was scoped to the pair.

    At least one of `artist_id` / `venue_id` / `gig_id` is required: a
    bare `notification_type` would wipe that prompt for the whole
    platform.

    `gig_is_null=True` is for a SERIES offer. One token covers every night
    in a `recurring_group_id`, so `gig_hold` deliberately writes those
    rows with NO `gig_id` -- pointing the link at one night would offer a
    date the act was never offered alone. There is nothing else on the row
    to scope by, so the series case clears this act's gig-less rows of
    that type.

    Never raises: the answer is already recorded and the row is cosmetic.
    Returns the number of rows removed.
    """
    where = ["notification_type = :t"]
    params = {"t": notification_type}
    if artist_id is not None:
        where.append("artist_id = :aid")
        params["aid"] = int(artist_id)
    if venue_id is not None:
        where.append("venue_id = :vid")
        params["vid"] = int(venue_id)
    if gig_id is not None:
        where.append("gig_id = :gid")
        params["gid"] = int(gig_id)
    elif gig_is_null:
        where.append("gig_id IS NULL")
    if len(where) == 1:
        logger.warning("[NOTIFY] clear_actioned called with no scope for %r "
                       "-- refusing to clear it platform-wide",
                       notification_type)
        return 0
    try:
        res = db.execute(
            text("DELETE FROM notifications WHERE " + " AND ".join(where)),
            params)
        db.commit()
        return int(getattr(res, "rowcount", 0) or 0)
    except Exception as err:
        logger.warning("[NOTIFY] could not clear %r rows: %s",
                       notification_type, err)
        try:
            db.rollback()
        except Exception:
            pass
        return 0


def notify_venue_team(db, venue_id: int, notification_type: str, title: str,
                      message: str, gig_id: int = None, artist_id: int = None,
                      cancellation_reason: str = None,
                      exclude_user_id: int = None,
                      action_token: str = None):
    """One notification per user on the venue, not just its owner.

    2026-11-24, the owner: *"make sure all users of a Venue see
    everything, they are all one in the same. just double check! all
    emails, all site notifications, everything."*

    Found live: Wolfe Canyon is owned by the founder's account with the
    venue's own manager on it as a `member`. An artist asked to be
    preferred; she got the email and had ZERO notifications, because that
    path wrote one row for `venues.user_id`. An audit then found twelve
    more -- including both "Booking Approval Needed" notices and both
    "Countersign Needed" ones, which are **blocking actions**: the person
    who had to act was the person not told.

    A helper rather than twelve copies of the loop, for the reason
    CLAUDE.md gives about the access gates: a local copy of a rule is
    correct exactly until the real one is tightened. `get_all_entity_users`
    already returns the owner alongside the team, so this never needs a
    separate owner row.

    Returns the number of rows written. Never raises for a venue with no
    users -- that is a tombstoned venue, and a notification nobody can
    read is not worth an exception in a booking path.
    """
    from backend.utils import get_all_entity_users
    n = 0
    for u in get_all_entity_users(db, 'venue', venue_id):
        # `exclude_user_id` is for the money paths, where the row that
        # already exists is a RECEIPT addressed to whoever acted -- "You
        # cancelled payment to...". Fanning that sentence out would tell
        # the rest of the team they did something they did not, so those
        # sites keep the receipt and add this in the third person for
        # everybody else.
        if exclude_user_id is not None and int(u["user_id"]) == int(exclude_user_id):
            continue
        create_notification(
            db, u["user_id"], notification_type, title, message,
            gig_id=gig_id, venue_id=venue_id, artist_id=artist_id,
            cancellation_reason=cancellation_reason,
            # Whose side the row is written for, stamped here rather than
            # at the fourteen call sites: everything that reaches this
            # function is addressed to the venue by construction.
            entity_type="venue", entity_id=int(venue_id),
            # One token, every member of the team. A decision row that only
            # the owner could act on is the bug `notify_venue_team` exists
            # to end -- the token authorises the DECISION, not the person,
            # and the venue's people are one and the same.
            action_token=action_token)
        n += 1
    if not n:
        logger.warning("[Notify] venue %s has no users; %r told nobody",
                       venue_id, notification_type)
    return n


# ── step 3: and the other side of the same coin ────────────────────────

def notify_artist_team(db, artist_id: int, notification_type: str, title: str,
                       message: str, gig_id: int = None, venue_id: int = None,
                       cancellation_reason: str = None,
                       exclude_user_id: int = None):
    """One notification per user on the ACT, stamped as the act's.

    The mirror of `notify_venue_team`, and the reason it exists is the
    stamp. Twenty call sites rolled their own
    `for u in get_all_entity_users(db, "artist", aid)` loop and wrote the
    row through `create_notification` directly, so none of them said whose
    side it was -- and an unstamped row is not filtered by
    `activity-center.js`, which is how an act's second-person sentence
    ("the date is no longer held for YOU") ended up being read by the
    venue that withdrew the offer (2026-11-28).

    `venue_id` is still passed through as CONTEXT -- the Activity Center
    hyperlinks the venue's name off it -- which is exactly why the context
    ids cannot double as the audience: a row about a booking carries both.

    Returns the number of rows written. Never raises for an act with no
    users; that is a deleted artist, and a notification nobody can read is
    not worth an exception in a booking path.
    """
    from backend.utils import get_all_entity_users
    n = 0
    for u in (get_all_entity_users(db, 'artist', artist_id) or []):
        if exclude_user_id is not None and int(u["user_id"]) == int(exclude_user_id):
            continue
        create_notification(
            db, u["user_id"], notification_type, title, message,
            gig_id=gig_id, venue_id=venue_id, artist_id=int(artist_id),
            cancellation_reason=cancellation_reason,
            entity_type="artist", entity_id=int(artist_id))
        n += 1
    if not n:
        logger.warning("[Notify] artist %s has no users; %r told nobody",
                       artist_id, notification_type)
    return n


def create_notification(db, user_id: int, notification_type: str, title: str,
                       message: str, gig_id: int = None, venue_id: int = None,
                       artist_id: int = None, cancellation_reason: str = None,
                       entity_type: str = None, entity_id: int = None,
                       action_token: str = None):
    """
    Insert a single notification row.

    Args:
        db: SQLAlchemy session
        user_id: User to notify
        notification_type: e.g. 'gig_booked', 'gig_cancelled'
        title: Notification title
        message: Notification body
        gig_id, venue_id, artist_id: Optional context IDs
        cancellation_reason: Optional reason text
        action_token: the token an Activity Center button acts on, for a
            row that carries a decision (`entity_invite` has used the
            column since Aug 2026 through a hand-rolled INSERT in
            `routes/entity_users.py`; `showcase_ask` is the first to come
            through this door, 2026-12-01). Omitted, the column stays NULL
            and the row is read-only, which is every other row.
        entity_type, entity_id: WHOSE SIDE this row is written for --
            'artist', 'venue' or 'admin'. See below; prefer
            `notify_artist_team` / `notify_venue_team`, which stamp it.

    **The audience is not the same question as the context ids.** A row
    carries `venue_id` AND `artist_id` whenever it is about a booking, so
    neither says who it was WRITTEN for -- and the message is in second
    person. 2026-11-28, the owner, reading the act's revoked-offer line in
    the VENUE's Activity Center:

        "The Aztec Shawnee Theater has withdrawn the offer ... The date is
        no longer held for you. The Aztec ... are still on their list as
        available for it"

    The stored sentence was right ("YOU are still on their list"); it was
    simply the artist's, read by the venue, where "you" and "their" swap
    places. Notifications are stored per `user_id`, and one account can
    own a venue and an act -- every demo does -- so both pages showed
    both sides' rows.

    `activity-center.js` has filtered on `entity_type`/`entity_id` since
    2026-11-17, when the same bug was found and fixed for ONE feature
    (`preferred_artists`, through its own raw INSERTs). This helper had no
    such parameter, so every other row was unstamped -- and an unstamped
    row is deliberately NOT filtered, which is why they all came through.

    Senders write 'artist' or 'venue' -- always one real side. 'admin'
    is the exception: an operator alert carries no `entity_id` at all and
    must not vanish because the admin happens to be looking at a venue
    page, so it is never filtered.

    'both' is tolerated by the renderer and written by NOTHING. It was
    `notify_gig_booked`'s merged row for a human who owns both sides,
    removed 2026-11-30 in favor of one properly-framed row per side: a
    merged row can only carry ONE side's second person, so on the other
    page it says the opposite of the truth -- the whole fault this column
    exists to end. `_wrongSide` still passes it, for rows already written
    into a database; `tests/test_every_notification_knows_its_side.py`
    fails if a sender writes it again.
    """
    params = {
        "user_id": user_id,
        "type": notification_type,
        "title": title,
        "message": message,
        "gig_id": gig_id,
        "venue_id": venue_id,
        "artist_id": artist_id,
        "created_at": datetime.now(timezone.utc),
        "reason": cancellation_reason or "",
        "entity_type": entity_type,
        "entity_id": int(entity_id) if entity_id is not None else None,
        "action_token": action_token,
    }
    
    if cancellation_reason is not None:
        db.execute(
            text("""
                INSERT INTO notifications
                    (user_id, notification_type, title, message, gig_id, venue_id, artist_id, is_read, created_at, cancellation_reason, entity_type, entity_id, action_token)
                VALUES
                    (:user_id, :type, :title, :message, :gig_id, :venue_id, :artist_id, FALSE, :created_at, :reason, :entity_type, :entity_id, :action_token)
            """),
            params
        )
    else:
        db.execute(
            text("""
                INSERT INTO notifications
                    (user_id, notification_type, title, message, gig_id, venue_id, artist_id, is_read, created_at, entity_type, entity_id, action_token)
                VALUES
                    (:user_id, :type, :title, :message, :gig_id, :venue_id, :artist_id, FALSE, :created_at, :entity_type, :entity_id, :action_token)
            """),
            params
        )


def notify_gig_booked(db, gig_details: dict, gig_id: int, venue_id: int, artist_id: int):
    """
    Create booking notifications for ALL artist and venue users (entity_users aware).

    TWO rows for a human who owns both the act and the venue -- one per
    side, each framed for the page it will be read on. See the note at the
    fan-out below for why the single merged row it used to write could not
    survive the side filter.

    Multi-slot disambiguation (May 2026): if the gig has more than one slot,
    append "Slot N" to the message so the venue can immediately tell which
    of their slots was just filled. Activity Center already splits messages
    on "Slot" into two lines so this renders nicely.
    """
    from backend.utils import get_all_entity_users
    from sqlalchemy import text as _t
    time_str = format_time_12hr(gig_details.get("start_time"))
    venue_name = gig_details.get("venue_name", "venue")
    artist_name = gig_details.get("artist_name", "artist")
    date = gig_details.get("date", "")

    # ── THE ACT IS NO LONGER FREE ELSEWHERE THAT NIGHT ──────────────────
    #
    # 2026-12-04, the owner: *"if there are multiple venues getting
    # availability, if the artist clicks that they are available for
    # multiple venues, asking as soon as a venue offers them a spot and
    # they book it and accept it. We should automatically mark their
    # availability as unavailable for the other venues."*
    #
    # HERE, in a notification function, because this is the ONE place all
    # five booking doors meet -- `book_gig`, `book_slot`,
    # `book_with_contract`, the hold-offer token accept and the series
    # accept. A data change does not belong in a dispatch function on
    # principle; the alternative was five call sites, and CLAUDE.md has
    # three separate entries about a sweep that covered four of five
    # places. Same reasoning as `delete_gig_completely` carrying the
    # date-removal notice for its eight callers.
    #
    # FIRST, before the notification work, and inside its OWN try: every
    # caller wraps this whole function in a bare `except` that logs, so a
    # failure in the rows below would otherwise skip the release silently
    # and leave two other venues planning around an act that cannot play.
    # And it never raises on its own account, because the booking is
    # already committed by the time we are here.
    try:
        from backend.services.availability_release import (
            release_other_venues, warn_artist_of_clashes)
        _rel = release_other_venues(db, artist_id, gig_id, venue_id, date)
        if _rel.get("clashing_offers"):
            warn_artist_of_clashes(db, artist_id, _rel["clashing_offers"],
                                   str(date or "")[:10], venue_name)
    except Exception as _re:
        logger.warning("[BOOKED] availability release failed artist=%s "
                       "gig=%s: %s", artist_id, gig_id, _re)

    # Look up slot_number for this artist on multi-slot gigs (best-effort).
    # Empty string for single-slot — keeps the legacy message phrasing intact.
    slot_suffix = ""
    try:
        total_slots = db.execute(
            _t("SELECT COUNT(*) FROM gig_slots WHERE gig_id = :gid"),
            {"gid": gig_id}
        ).scalar() or 0
        if total_slots > 1:
            # Audit fix (May 2026 part 6): include awaiting_venue_contract + pending_venue_approval
            sn = db.execute(_t(
                "SELECT slot_number FROM gig_slots "
                "WHERE gig_id = :gid AND artist_id = :aid "
                "AND status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval') "
                "ORDER BY slot_number LIMIT 1"
            ), {"gid": gig_id, "aid": artist_id}).scalar()
            if sn:
                slot_suffix = f". Slot {sn}"
    except Exception:
        pass

    # Far-away-booking notice (May 2026 part 10h). Mirrors the email notices in
    # email_dispatch.send_booking_emails — if the artist and venue are farther
    # apart than far_booking_alert_miles, append a heads-up to the Activity
    # Center notification for both sides. Booking is never blocked; this is
    # purely informational. Computed once and reused for all entity_users.
    far_artist_suffix = ""   # appended to the artist-side notification
    far_venue_suffix  = ""   # appended to the venue-side notification
    try:
        threshold = float(db.execute(_t(
            "SELECT COALESCE(setting_value,'50') FROM platform_settings WHERE setting_key='far_booking_alert_miles'"
        )).scalar() or 50)
        ag = db.execute(_t("SELECT latitude, longitude, city, state FROM artists WHERE id = :aid"),
                        {"aid": artist_id}).mappings().first()
        vg = db.execute(_t("SELECT latitude, longitude, city, state FROM venues WHERE id = :vid"),
                        {"vid": venue_id}).mappings().first()
        if ag and vg and None not in (ag["latitude"], ag["longitude"], vg["latitude"], vg["longitude"]):
            import math
            R = 3959.0
            p1, p2 = math.radians(ag["latitude"]), math.radians(vg["latitude"])
            dphi = math.radians(vg["latitude"] - ag["latitude"])
            dlmb = math.radians(vg["longitude"] - ag["longitude"])
            a = math.sin(dphi/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dlmb/2)**2
            dist = R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
            if dist > threshold:
                mi = int(round(dist))
                v_loc = ", ".join([p for p in [vg.get("city"), vg.get("state")] if p]) or "the venue area"
                a_loc = ", ".join([p for p in [ag.get("city"), ag.get("state")] if p]) or "out of the area"
                far_artist_suffix = (f" ⚠️ Note: this venue is in {v_loc}, ~{mi} mi away — "
                                     f"make sure you can perform in person.")
                far_venue_suffix  = (f" ⚠️ Note: {artist_name} is based in {a_loc}, ~{mi} mi away "
                                     f"(booked via your open-gig window). Cancel from the gig if this looks wrong.")
    except Exception:
        pass

    # ONE ROW PER SIDE, each in that side's second person and stamped with
    # that side's audience. 2026-11-30.
    #
    # Until then, a human who owns both the act and the venue got a single
    # MERGED row carrying the VENUE's sentence ("Your artist X booked your
    # venue Y"). The merge predates the side filter and had a real reason:
    # one action should not read as two events. It cannot survive the
    # filter, though, and it failed in both directions at once. The merged
    # row was stamped `entity_type='artist'`, which put the venue's
    # sentence on the ARTIST's page and dropped the booking from the
    # venue's altogether; the OTHER branch -- every venue user who is not
    # also this act -- was stamped `'both'`, which is never filtered, so
    # it showed the venue's sentence on the artist page of anyone who
    # manages this venue and some unrelated act. That is the same class of
    # fault as the Aztec line the owner reported, from the same cause:
    # `venue_id` and `artist_id` are context, not audience.
    #
    # Two rows, one per page, is what the merge was reaching for anyway.
    # Each page filters to its own side, and each page's unread count is
    # computed from its own filtered list (`activity-center.js` sets
    # `this.notifications` only after `_wrongSide`), so nobody sees the
    # booking twice and no badge double-counts it.
    for u in get_all_entity_users(db, "artist", artist_id):
        create_notification(db, u["user_id"], "gig_booked", "Gig Booked",
            f"{artist_name} booked a gig at {venue_name} on {date} at {time_str}{slot_suffix}{far_artist_suffix}",
            gig_id=gig_id, venue_id=venue_id, artist_id=artist_id,
            entity_type="artist", entity_id=artist_id)

    for u in get_all_entity_users(db, "venue", venue_id):
        create_notification(db, u["user_id"], "gig_booked", "Gig Booked",
            f"{artist_name} booked your gig on {date} at {time_str}{slot_suffix}{far_venue_suffix}",
            gig_id=gig_id, venue_id=venue_id, artist_id=artist_id,
            entity_type="venue", entity_id=venue_id)


def notify_gig_edited(db, gig_id: int, venue_id: int, venue_name: str, date: str):
    """
    Notify all booked artists (and their entity users) that the gig has been edited.
    Creates a gig_edited notification with the gig_id stored so the frontend can
    render a clickable link to open the gig modal directly.
    """
    from backend.utils import get_all_entity_users
    from sqlalchemy import text

    # Find all booked artists on this gig (single-slot + multi-slot).
    # Audit fix (May 2026 part 8): include all in-flight contract states.
    # Previously only `gs.status='booked'` slot rows were notified — artists
    # mid-contract (pending_contract, awaiting_venue_contract, pending_venue_approval)
    # didn't get edited-gig notifications even though their booking was directly
    # affected by the venue's change.
    booked_artists = db.execute(text("""
        SELECT DISTINCT a.id as artist_id, a.name as artist_name
        FROM artists a
        WHERE a.id IN (
            SELECT artist_id FROM gigs WHERE id = :gid AND artist_id IS NOT NULL
            UNION
            SELECT artist_id FROM gig_slots
            WHERE gig_id = :gid
              AND status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
              AND artist_id IS NOT NULL
        )
    """), {"gid": gig_id}).mappings().all()

    # Check if multi-slot so we can include slot time per artist
    is_multi = True  # all gigs use slots

    # Audit fix (May 2026 part 4): dedupe by user_id across all booked
    # artists on this gig. A user who owns multiple booked acts (or who
    # owns both an artist AND the venue) used to receive one notification
    # per artist for a single edit. Now they get one combined notification.
    notified_user_ids = set()
    for row in booked_artists:
        slot_suffix = ""
        if is_multi:
            # Audit fix (May 2026 part 8): include in-flight states for slot lookup.
            slot = db.execute(text("""
                SELECT slot_number, start_time, end_time FROM gig_slots
                WHERE gig_id = :gid AND artist_id = :aid
                  AND status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                LIMIT 1
            """), {"gid": gig_id, "aid": row["artist_id"]}).mappings().first()
            if slot:
                from backend.services.email_dispatch import format_time_12hr
                slot_suffix = (
                    f" Updated Slot {slot['slot_number']}: "
                    f"{format_time_12hr(slot['start_time'])} \u2013 {format_time_12hr(slot['end_time'])}."
                )

        artist_users = get_all_entity_users(db, "artist", row["artist_id"])
        for u in artist_users:
            if u["user_id"] in notified_user_ids:
                continue
            notified_user_ids.add(u["user_id"])
            create_notification(
                db, u["user_id"], "gig_edited", "Gig Updated",
                f"{venue_name} updated your gig on {date}.{slot_suffix}",
                gig_id=gig_id, venue_id=venue_id, artist_id=row["artist_id"],
                entity_type="artist", entity_id=row["artist_id"]
            )


def notify_gig_cancelled(db, gig_details: dict, gig_id: int, venue_id: int,
                         artist_id: int, cancelled_by: str = "venue",
                         cancellation_reason: str = "", slot_info: str = ""):
    """
    Create cancellation notifications for artist and venue users.
    
    Args:
        db: SQLAlchemy session
        gig_details: Dict with venue_name, artist_name, date, start_time, end_time,
                     artist_user_id, venue_user_id
        gig_id, venue_id, artist_id: Context IDs
        cancelled_by: "venue" or "artist"
        cancellation_reason: Optional reason text
        slot_info: Optional slot descriptor e.g. "9:00 PM – 10:00 PM"
    """
    venue_name = gig_details.get("venue_name", "venue")
    artist_name = gig_details.get("artist_name", "artist")
    date = gig_details.get("date", "")
    
    artist_user_id = gig_details.get("artist_user_id")
    venue_user_id = gig_details.get("venue_user_id")
    
    # Build messages
    slot_suffix = f" {slot_info}" if slot_info else ""
    reason_suffix = f" Reason: {cancellation_reason}" if cancellation_reason else ""
    
    if cancelled_by == "venue":
        artist_msg = f"Your gig at {venue_name.upper() if venue_name else venue_name} on {date} has been cancelled by the venue.{slot_suffix}{reason_suffix}"
        venue_msg = f"{venue_name} has cancelled the Gig on {date}.{slot_suffix}{reason_suffix}"
    else:
        artist_msg = f"You cancelled your gig at {venue_name} on {date}.{slot_suffix}"
        venue_msg = f"{artist_name} cancelled gig at {venue_name} on {date}.{slot_suffix}"
    
    # Audit fix (May 2026 part 5): fan out to ALL entity_users (owner + team
    # members) on both sides instead of just the primary user_id. Previously
    # multi-user artist/venue accounts only delivered notifications to the
    # owner — team members managing the booking would miss the cancellation.
    # Dedupe in case the same user_id appears on both sides (owns artist AND
    # has access to venue).
    from backend.utils import get_all_entity_users
    try:
        artist_users = get_all_entity_users(db, 'artist', artist_id) if artist_id else []
    except Exception:
        artist_users = [{"user_id": artist_user_id}] if artist_user_id else []
    try:
        venue_users = get_all_entity_users(db, 'venue', venue_id) if venue_id else []
    except Exception:
        venue_users = [{"user_id": venue_user_id}] if venue_user_id else []
    artist_uids = {u["user_id"] for u in artist_users if u.get("user_id")}
    venue_uids = {u["user_id"] for u in venue_users if u.get("user_id")}

    # ONE ROW PER SIDE -- see the same note in `notify_gig_booked`.
    # 2026-11-30. This one merged too, and the merged sentence was worse
    # than mis-framed: a user who owns both sides got
    # *"{artist} cancelled gig at {venue}"* no matter who had cancelled,
    # so a venue that cancelled its own gig was told its ARTIST had
    # walked away. Each side now gets the sentence written for it, and
    # `cancelled_by` decides what that sentence says.
    for uid in artist_uids:
        create_notification(
            db, uid, "gig_cancelled", "Gig Cancelled",
            artist_msg,
            gig_id=gig_id, venue_id=venue_id, artist_id=artist_id,
            cancellation_reason=cancellation_reason,
            entity_type="artist", entity_id=artist_id
        )
    for uid in venue_uids:
        create_notification(
            db, uid, "gig_cancelled", "Gig Cancelled",
            venue_msg,
            gig_id=gig_id, venue_id=venue_id, artist_id=artist_id,
            cancellation_reason=cancellation_reason,
            entity_type="venue", entity_id=venue_id
        )


def notify_all_entity_users_cancelled(db, gig_details: dict, gig_id: int,
                                      venue_id: int, artist_id: int,
                                      cancelled_by: str = "venue",
                                      cancellation_reason: str = "",
                                      slot_info: str = ""):
    """
    Create cancellation notifications for ALL entity users (owner + team members)
    of both the artist and venue. Used for venue-initiated cancellations.
    """
    from backend.utils import get_all_entity_users
    
    venue_name = gig_details.get("venue_name", "venue")
    artist_name = gig_details.get("artist_name", "artist")
    date = gig_details.get("date", "")
    
    slot_suffix = f" {slot_info}" if slot_info else ""
    reason = cancellation_reason or "No reason provided"
    
    artist_msg = f"Your gig at {venue_name} on {date} has been cancelled by the venue.{slot_suffix}"
    venue_msg = f"{venue_name} has cancelled the Gig on {date}.{slot_suffix} - Reason: {reason}"
    
    now = datetime.now(timezone.utc)
    
    # Notify ALL artist entity users
    try:
        artist_users = get_all_entity_users(db, "artist", artist_id)
        for au in artist_users:
            if au.get("user_id"):
                create_notification(
                    db, au["user_id"], "gig_cancelled", "Gig Cancelled",
                    artist_msg,
                    gig_id=gig_id, venue_id=venue_id, artist_id=artist_id,
                    cancellation_reason=cancellation_reason,
                    entity_type="artist", entity_id=artist_id
                )
    except Exception as e:
        logger.error(f"Failed to notify artist entity users: {e}")
    
    # Notify ALL venue entity users
    try:
        venue_users = get_all_entity_users(db, "venue", venue_id)
        for vu in venue_users:
            if vu.get("user_id"):
                create_notification(
                    db, vu["user_id"], "gig_cancelled", "Gig Cancelled",
                    venue_msg,
                    gig_id=gig_id, venue_id=venue_id, artist_id=artist_id,
                    cancellation_reason=cancellation_reason,
                    entity_type="artist", entity_id=artist_id
                )
    except Exception as e:
        logger.error(f"Failed to notify venue entity users: {e}")