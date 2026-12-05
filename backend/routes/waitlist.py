"""
Waitlist for fully-booked gigs.

Sequential offer logic:
  1. When a gig re-opens, notify_waitlist() sends an offer to the #1 artist.
  2. They have 24 hours to click "Book" in the email (offer_token link).
  3. If they decline or time out, advance_waitlist_offer() is called, moves to #2, etc.
  4. <36 hrs before gig + venue has preferences → blast to all preferred artists within radius.
  5. Venue can always view the full waitlist.
"""

import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text

from backend.routes.auth import get_current_user
from backend.db import get_db
from backend.rate_limiter import limiter

from backend.services import booking_mode as _bm
from backend.services.gig_visibility import published_sql as _gv_published
logger = logging.getLogger("gigsfill.waitlist")

from backend.services import gig_pay as _gp
from backend.services import venue_lineup as _vl
from backend.services import gig_artists as _ga
from backend.services import notification_service as _nsvc_wl
from backend.services.venue_clock import VenueClock as _VenueClock

router = APIRouter(tags=["waitlist"])


def _artist_addresses(db, artist_id, fallback_email=None,
                      fallback_user_id=None):
    """Every address on an act, each paired with ITS OWN user id.

    Two things an email fan-out has to get right, and this file got one
    of each wrong before 2026-11-30.

    The addresses: a band's bookings are often read by somebody who did
    not register the act. The sequential offer had fanned these out
    since the Jun 2026 audit; its sibling "the gig is open" never had.

    The ids: `send_notification_email` passes `user_id` to
    `user_has_email_enabled(user_id, type)`, so the id is not a label on
    the log line -- it decides whether the mail is sent at all. One id
    reused across N recipients answers the preference question for
    people who were never asked, in both directions.

    De-duplicated by ADDRESS, since two users on the act can share an
    inbox; the first id wins, which is the owner's where they share.
    Returns the fallback pair rather than nothing when the lookup is
    empty or fails -- an offer with a deadline on it is not worth
    dropping over a join.
    """
    try:
        from backend.utils import get_all_entity_users as _gaeu
        by_addr = {}
        for u in (_gaeu(db, "artist", artist_id) or []):
            if u.get("email") and u["email"] not in by_addr:
                by_addr[u["email"]] = u.get("user_id")
        if by_addr:
            return [{"email": e, "user_id": i}
                    for e, i in sorted(by_addr.items())]
    except Exception as _e:
        logger.warning("[WAITLIST] artist address fan-out failed for "
                       "artist=%s: %s", artist_id, _e)
    if fallback_email:
        return [{"email": fallback_email, "user_id": fallback_user_id}]
    return []


# ─── HELPERS ─────────────────────────────────────────────────────────────────

def _get_platform_now(db=None):
    """Return current datetime in platform timezone (falls back to local time)."""
    try:
        import pytz as _pytz
        from sqlalchemy import text as _tx
        if db:
            _tz_str = db.execute(_tx(
                "SELECT setting_value FROM platform_settings WHERE setting_key='platform_timezone'"
            )).scalar() or "America/Los_Angeles"
        else:
            _tz_str = "America/Los_Angeles"
        _tz = _pytz.timezone(_tz_str)
        return datetime.now(_tz).replace(tzinfo=None)  # naive in platform tz
    except Exception:
        return datetime.now()  # fallback: server local time (UTC on DigitalOcean)


def _offer_hours_for_gig(hours_until: float) -> float:
    """Return offer window in hours based on how soon the gig is.
    > 1 week (168h) → 24 hours
    36h – 1 week    →  2 hours
    < 36h           →  0.5 hours (30 minutes)
    """
    if hours_until < 36:
        return 0.5
    elif hours_until <= 168:
        return 2
    else:
        return 24


def _format_deadline(expires_at_utc, db=None, venue_id=None):
    """Format offer expiry time in the VENUE's timezone (e.g. '2:43 PM PST').

    Audit fix (May 2026 part 9): previously always rendered in platform tz,
    so an artist receiving an offer for a CA gig saw the deadline in PT
    regardless of whether the gig was in NY or LA. Now uses venue tz when
    venue_id is provided, matching how gig times are displayed elsewhere.
    """
    try:
        from zoneinfo import ZoneInfo
        from sqlalchemy import text as _tx
        _tz_str = None
        if db and venue_id:
            try:
                from backend.utils import get_venue_timezone_str as _gvtz
                _tz_str = _gvtz(db, venue_id)
            except Exception:
                pass
        if not _tz_str:
            _tz_str = "America/Los_Angeles"
            if db:
                try:
                    _tz_str = db.execute(_tx(
                        "SELECT setting_value FROM platform_settings WHERE setting_key='platform_timezone'"
                    )).scalar() or "America/Los_Angeles"
                except Exception:
                    pass
        _tz = ZoneInfo(_tz_str)
        # Ensure expires_at_utc is timezone-aware
        if expires_at_utc.tzinfo is None:
            from datetime import timezone as _tz_mod
            expires_at_utc = expires_at_utc.replace(tzinfo=_tz_mod.utc)
        _local = expires_at_utc.astimezone(_tz)
        # Include timezone abbreviation so artists in other timezones know exactly what time this is
        _abbr = _local.strftime("%Z")  # e.g. "PST", "EST", "CDT"
        return _local.strftime("%-I:%M %p") + f" {_abbr}"
    except Exception:
        try:
            from zoneinfo import ZoneInfo as _ZI
            _local = expires_at_utc.astimezone(_ZI("America/Los_Angeles"))
            _abbr = _local.strftime("%Z")
            return _local.strftime("%-I:%M %p") + f" {_abbr}"
        except Exception:
            return ""

def _get_position(db, gig_id: int, row_id: int) -> int:
    """Return 1-based position of row_id in the waitlist for gig_id.

    Audit fix (May 2026 part 9): exclude declined rows from the count.
    Previously a row with offer_declined=1 still bumped everyone else's
    position by 1, so an artist behind 3 declines saw themselves as #4
    when they were really #1 in the queue.
    """
    our_row = db.execute(
        text("SELECT id FROM gig_waitlist WHERE gig_id = :gid AND id = :rid"),
        {"gid": gig_id, "rid": row_id}
    ).scalar()
    if not our_row:
        return 1
    pos = db.execute(
        text("""SELECT COUNT(*) FROM gig_waitlist
                WHERE gig_id = :gid AND id <= :rid
                  AND (offer_declined = 0 OR offer_declined IS NULL)"""),
        {"gid": gig_id, "rid": our_row}
    ).scalar()
    return pos or 1


def _clear_waitlist_offer_notification(db, gig_id: int, artist_id: int):
    """Delete the artist's "Waitlist Spot Available" Activity Center notification
    for this gig. Called when the offer is consumed (booked, declined, or
    timed-out) so the artist's feed doesn't keep showing a stale invitation.
    Targets all users of the artist (multi-user accounts) via artist_id."""
    try:
        db.execute(
            text("""DELETE FROM notifications
                    WHERE notification_type = 'waitlist_offer'
                      AND gig_id = :gid AND artist_id = :aid"""),
            {"gid": gig_id, "aid": artist_id}
        )
        db.commit()
    except Exception as _ne:
        logger.warning(f"_clear_waitlist_offer_notification gig={gig_id} artist={artist_id}: {_ne}")


def _has_active_waitlist(db, gig_id: int) -> bool:
    """Return True if there is anyone this gig's waitlist can actually offer to.

    **The filter is load-bearing and was missing until 2026-11-20.**

    This is a GATE: `fire_cancelled_gig_blast` asks it whether to blast or
    to work the waitlist instead. `_send_sequential_offer` is the sender
    it defers to, and that one filters
    `(source IS NULL OR source = 'cancellation')`. A gate that counts
    more than its sender will offer is not a conservative gate -- it is a
    loop:

        fire_cancelled_gig_blast
          _has_active_waitlist      -> True   (counted a row it cannot offer)
          notify_waitlist
            _send_sequential_offer  -> nobody
              "exhausted"           -> emails the venue
              fire_cancelled_gig_blast  -> round again

    Nothing in that cycle changes state, so it ran until Python's
    recursion limit: ~196 identical "Gig Unfilled" emails and Activity
    Center rows to the venue for ONE cancellation, the `RecursionError`
    swallowed by `notify_waitlist`'s except, and -- the part that costs
    the venue a booking -- **the cancellation blast never fired at all**,
    because every level returned early at the guard. The under-inclusive
    failure that silently contacts nobody, with a flood on top.

    It was always reachable with a `source='hold'` row, and never fired
    because `gig_waitlist` is empty in production. Phase 2 made it the
    normal case: at a hand-booking venue every published date carries
    availability rows, so every cancellation there would have hit it.

    So the general rule, which the `booking_mode` docstring got wrong by
    reasoning only about senders: **a new `source` value is inert in a
    sender that filters, and NOT inert in the gate that calls it.**
    """
    count = db.execute(
        text("""SELECT COUNT(*) FROM gig_waitlist
                WHERE gig_id = :gid
                  AND (offer_declined = 0 OR offer_declined IS NULL)
                  AND (source IS NULL OR source = 'cancellation')"""),
        {"gid": gig_id}
    ).scalar()
    if (count or 0) > 0:
        return True
    # Also check waitlist_offered — artist moved here when offer was sent
    offered = db.execute(
        text("SELECT COUNT(*) FROM waitlist_offered WHERE gig_id = :gid AND offer_expires_at > datetime('now')"),
        {"gid": gig_id}
    ).scalar()
    return (offered or 0) > 0


# ─── JOIN / LEAVE ─────────────────────────────────────────────────────────────

@router.post("/api/gigs/{gig_id}/waitlist")
@router.post("/api/gigs/{gig_id}/waitlist/join")
def join_waitlist(gig_id: int, artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Artist joins the waitlist for a booked gig."""
    # Audit fix (May 2026): use multi-user-aware access check so co-managers
    # of a multi-user artist account can join. Owner-only check rejected them.
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)

    # 2026-11-20: not for a gig the venue has not published. This matters
    # more here than on the booking doors, because signalling interest in a
    # date the venue is still deciding about is the exact thing the draft
    # feature exists to prevent -- the owner's *"an artist is right on top
    # of it and says they are available for a date, then he deletes it 5
    # minutes later"*.
    from backend.services.gig_visibility import block_if_draft
    block_if_draft(db, gig_id, audience="artist")

    artist = db.execute(
        text("SELECT id, name FROM artists WHERE id = :aid"),
        {"aid": artist_id}
    ).mappings().first()
    if not artist:
        raise HTTPException(404, "Artist not found")

    gig = db.execute(
        text("SELECT id, status, venue_id, date, start_time, end_time, pay, title, artist_type FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")
    # 2026-11-20 (Phase 1): at a venue that books its own line-up, an OPEN
    # gig is exactly what an artist should be able to raise their hand for
    # -- the refusal below ("you can book it directly") is the one thing
    # they cannot do there. So the gate inverts, and the row is written
    # with `source='availability'`, which every existing waitlist consumer
    # ignores: no offer email, no 24h clock, no rotation. That is what
    # makes *"they shouldn't receive any confirmation until Aztec says
    # this schedule is final"* true by construction.
    from backend.services import booking_mode as _bm
    _venue_books = _bm.venue_books(db, gig["venue_id"])

    if _venue_books:
        # Availability is the point here, so the booked/open distinction
        # does not apply -- but 2026-11-20: skipping the status branch
        # was skipping EVERY state check, and this branch had none of its
        # own. A cancelled gig, a date already past, and a suspended
        # venue's gig all accepted availability.
        #
        # Reachable only from a stale page or a direct POST today,
        # because the board filters cancelled and past dates. Gated
        # anyway, and the suspended one is the one that matters before
        # Phase 3 ships: a suspended venue would otherwise accumulate
        # availability rows and its picker would finalize bookings from
        # them -- `finalize` carries the suspension gate precisely so
        # that cannot happen, and letting the rows pile up invites the
        # venue to plan a calendar it will be refused.
        if (gig["status"] or "") == "cancelled":
            raise HTTPException(409, "This gig has been cancelled.")
        from backend.services.venue_lineup import venue_today as _v_today
        if str(gig["date"] or "") < _v_today(db, gig["venue_id"]).isoformat():
            # The venue's own clock, bound -- `date('now')` is UTC and
            # would call tonight's date yesterday for part of every day.
            raise HTTPException(409, "That date has already passed.")
        from backend.services.venue_suspension import block_if_suspended
        block_if_suspended(db, gig["venue_id"],
                           action="take availability", audience="artist")

        # 2026-11-21: the ban. This door checked the gig's state and the
        # venue's suspension and not this -- the modal early-returns for a
        # banned act so no button offered it, but a direct POST or a stale
        # page would have put a banned act on the venue's own picking list,
        # and `finalize` has no ban gate either. The sentence is about
        # PERFORMING, not booking: nobody is booking anything here.
        from backend.services.venue_bans import block_if_banned
        block_if_banned(db, gig["venue_id"], artist_id,
                        action="perform at this venue")

        # 2026-11-23, the owner: *"artists have to be preferred to add
        # their availability for venue calendar too."* Beside the ban for
        # the same reason it is here. `roster_only_sql` USED to hide these
        # dates from a stranger so no button offered this -- that helper
        # was deleted on 2026-12-03 and a nearby stranger now sees the
        # calendar, so this gate is the only thing between them and the
        # venue's picking list. Its sentence is `roster_block_reason`'s,
        # which the gig modal prints as `availability_block` so no control
        # offers what this refuses -- and `pick` does not check approval
        # either.
        _bm.block_if_not_roster(db, gig["venue_id"], artist_id)

        # 2026-11-21, the owner: *"we need to check availability with bands.
        # Bands override everything."*
        #
        # The band's own calendar beats the button. This refusal is harder
        # than the BOOKING doors, which only warn and let the act confirm
        # through (`member_blackouts` in `check_artist_conflict`), and that is
        # deliberate: a booking is decided in the moment by someone looking at
        # the warning, while an availability is an answer the venue PLANS on
        # for weeks before `finalize` turns it into anything.
        #
        # Only `everyone_off` -- the 2026-10-05 rule stands, that a four-piece
        # whose drummer is away is still a trio, so a partial absence is a
        # warning on the way in (see `date-conflicts`) and never a refusal.
        # Same resolver the blasts, the digest and the hold offers suppress
        # on, so the two can never disagree about what "nobody is free" means.
        from backend.services.member_availability import (
            everyone_off as _all_members_off, members_off as _which_off)
        if _all_members_off(db, artist_id, gig["date"]):
            # Names only decide the WORDING (a solo act reads the first
            # person), so a failure here must not turn a 409 into a 500 --
            # the refusal itself is already decided.
            try:
                _off = _which_off(db, artist_id, gig["date"])
            except Exception as _we:
                logger.warning("[AVAIL] refusal wording lookup failed "
                               "artist=%s: %s", artist_id, _we)
                _off = []
            if len(_off) == 1:
                raise HTTPException(
                    409,
                    "You have marked that date off on your availability "
                    "calendar. Clear it there first if you can play after "
                    "all."
                )
            raise HTTPException(
                409,
                "Every member of your line-up has marked that date off, so "
                "there is nobody free to play it. Clear the date on your "
                "availability calendar first if that has changed."
            )
    elif gig["status"] not in ("booked", "pending_contract", "awaiting_venue_contract", "pending_venue_approval"):
        # For multi-slot gigs, also allow waitlist join when some slots are taken
        has_taken_slot = db.execute(
            # Audit fix (May 2026 part 6): include awaiting_venue_contract + pending_venue_approval
            text("SELECT 1 FROM gig_slots WHERE gig_id=:gid AND status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval') LIMIT 1"),
            {"gid": gig_id}
        ).first()
        if not has_taken_slot:
            raise HTTPException(400, "This gig is not fully booked — you can book it directly")

    existing = db.execute(
        text("SELECT id, offer_declined, source FROM gig_waitlist WHERE gig_id = :gid AND artist_id = :aid"),
        {"gid": gig_id, "aid": artist_id}
    ).mappings().first()
    if existing:
        existing_source = (existing["source"] or "").lower()
        if existing["offer_declined"] or existing_source == "hold":
            # Previously declined OR existing row is a leftover from a
            # hold cycle (Jun 2026) — repurpose it as a cancellation-
            # waitlist row so the modal-data filter (which excludes
            # source='hold' rows from the standard waitlist UI) picks
            # it up. Without the source flip, modal-data showed
            # "Join Waitlist" forever after a successful join because
            # its wl_row query filtered out the hold row.
            # 2026-11-24: `finalized_at` was NOT cleared here, and that
            # was the whole flip undone. `roster_for_gig` selects
            # `source='availability' AND finalized_at IS NULL`, so an act
            # who declined (or whose offer ran out) and then marked itself
            # available again came back as a row no venue surface would
            # show: not in the roster (stamped), not in `offers_for_gig`
            # (no longer `'hold'`), not in `awaiting_reply` (it has a
            # row). Invisible on every screen, with the act believing it
            # had put its hand up. Found reviewing the offer feeds, not
            # reported -- which is this failure's whole character.
            #
            # The pick goes with it. A pick is the venue's choice of an
            # act for a slot, and the act has since declined it or let it
            # lapse; carrying it over would re-arm Finalize to send the
            # same offer to somebody whose answer was no. The venue
            # chooses again, which is what the row reappearing on the
            # roster is for. `offer_token` is cleared so the old Accept
            # link cannot book a night nobody is holding.
            db.execute(
                text("""UPDATE gig_waitlist
                        SET offer_declined = 0, offer_sent = 0,
                            offer_expires_at = NULL,
                            offer_sent_at = NULL,
                            offer_token = NULL,
                            reminder_sent_at = NULL,
                            finalized_at = NULL,
                            picked_at = NULL,
                            picked_slot_id = NULL,
                            source = :src
                        WHERE gig_id = :gid AND artist_id = :aid"""),
                {"gid": gig_id, "aid": artist_id,
                 # 2026-11-20: 'availability' at a hand-booking venue, so a
                 # re-join does not quietly promote the row into the
                 # auto-offer queue that 'cancellation' belongs to.
                 "src": (_bm.SOURCE_AVAILABILITY if _venue_books
                         else "cancellation")}
            )
            db.commit()
        else:
            return {"status": "already_on_waitlist"}
    else:
        db.execute(
            text("INSERT INTO gig_waitlist (gig_id, artist_id, source) "
                 "VALUES (:gid, :aid, :src)"),
            {"gid": gig_id, "aid": artist_id,
             "src": (_bm.SOURCE_AVAILABILITY if _venue_books
                     else "cancellation")}
        )
        db.commit()

    # THE OTHER DIRECTION OF THE SAME EXCLUSIVITY (2026-12-02).
    #
    # `mark_unavailable` withdraws any availability row before recording a
    # decline, so a no cannot coexist with a yes. This is the mirror, and
    # it was the hole: an act that said "can't play" and then changed its
    # mind to "I'm Available" would hold BOTH -- on the venue's roster and
    # on its declined list at once, with `awaiting_reply` reading `said_no`
    # true about an act sitting in the roster above it.
    #
    # It matters more since the owner collapsed the two controls (*"Un-
    # Available and 'Can't Play' are the same thing"*): the only way to
    # change a no into a yes is now this door, so it is the ONE path that
    # has to clear the other answer.
    #
    # Unconditional, and through `gig_reminders.clear_decline` rather than
    # a local DELETE -- that module owns the table. Nothing to clear is a
    # no-op, so there is no need to ask first.
    try:
        from backend.services import gig_reminders as _gr_j
        _gr_j.clear_decline(db, gig_id, artist_id)
    except Exception as _ce:
        # Never let this cost the artist their answer: the row above is
        # already committed. A stale decline shows as "can't play" on a
        # night the act has just said yes to, which the next press fixes;
        # a raise here would lose the yes entirely.
        logger.warning("[AVAIL] clear_decline failed gig=%s artist=%s: %s",
                       gig_id, artist_id, _ce)

    row_id = db.execute(
        text("SELECT id FROM gig_waitlist WHERE gig_id = :gid AND artist_id = :aid"),
        {"gid": gig_id, "aid": artist_id}
    ).scalar()
    pos = _get_position(db, gig_id, row_id)

    return {"status": "joined", "position": pos}


@router.delete("/api/gigs/{gig_id}/waitlist")
def leave_waitlist(gig_id: int, artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Artist leaves the waitlist or declines an active offer."""
    # Audit fix (May 2026): multi-user-aware access check.
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)

    # Check if this artist holds an active offer in waitlist_offered
    had_active_offer = db.execute(
        text("""SELECT id FROM waitlist_offered
                WHERE gig_id = :gid AND artist_id = :aid
                  AND offer_expires_at > datetime('now')"""),
        {"gid": gig_id, "aid": artist_id}
    ).first()

    # Delete from waitlist_offered always
    db.execute(
        text("DELETE FROM waitlist_offered WHERE gig_id = :gid AND artist_id = :aid"),
        {"gid": gig_id, "aid": artist_id}
    )
    if had_active_offer:
        # Artist is declining an active offer — mark as declined so blast emails exclude them
        # Keep the row with offer_declined=1 so fire_cancelled_gig_blast skips them
        existing = db.execute(
            text("SELECT id FROM gig_waitlist WHERE gig_id = :gid AND artist_id = :aid"),
            {"gid": gig_id, "aid": artist_id}
        ).first()
        if existing:
            db.execute(
                text("UPDATE gig_waitlist SET offer_declined = 1 WHERE gig_id = :gid AND artist_id = :aid"),
                {"gid": gig_id, "aid": artist_id}
            )
        else:
            # Insert a declined record so blast knows to skip this artist
            db.execute(
                text("INSERT INTO gig_waitlist (gig_id, artist_id, offer_declined, created_at) VALUES (:gid, :aid, 1, CURRENT_TIMESTAMP)"),
                {"gid": gig_id, "aid": artist_id}
            )
    else:
        # Just leaving waitlist (not declining an offer) — remove entirely
        db.execute(
            text("DELETE FROM gig_waitlist WHERE gig_id = :gid AND artist_id = :aid"),
            {"gid": gig_id, "aid": artist_id}
        )
    db.commit()
    # Either way (decline or plain leave), clear the in-app offer notification
    _clear_waitlist_offer_notification(db, gig_id, artist_id)

    # Always advance — whether they had an active offer or were just waiting.
    # If no more artists remain, this exhausts the waitlist and triggers the blast + venue email.
    logger.info(f"[WAITLIST] leave_waitlist: artist={artist_id} left gig={gig_id}, advancing")
    try:
        advance_waitlist_offer(db, gig_id)
    except Exception as _e:
        logger.warning(f"[WAITLIST] advance_waitlist_offer after leave: {_e}", exc_info=True)

    return {"status": "removed", "had_offer": bool(had_active_offer)}


# ── the act answers a changed night ─────────────────────────────────────
#
# 2026-11-23, the owner: *"i think we should make them choose yes the
# change is fine they can still play, or no now they cant play"* ... *"they
# can answer directly from email or in the gig modal on the calendar."*
#
# TWO doors, one decision. `venue_lineup.reaffirm` holds the rules and both
# of these are thin: the email link needs no session (it carries a signed
# token) and the in-app button needs no token (it carries a session). A
# copy of the rules in either would drift from the other within a month.


@router.get("/availability/reaffirm", include_in_schema=False)
def reaffirm_from_email(token: str, answer: str = "", db=Depends(get_db)):
    """The Yes / No buttons in the changed-night email.

    No login: the token IS the authorization, the way the hold offer's
    accept link works. It names the gig and the artist, so it cannot
    answer for anybody else.
    """
    from fastapi.responses import HTMLResponse
    from backend.routes.gigs import _hold_simple_page

    pair = _vl.verify_reaffirm_token(token)
    if not pair:
        return HTMLResponse(_hold_simple_page(
            "Link expired",
            "This link is too old or has been changed. Open the date on "
            "your GigsFill calendar and answer there instead.",
            color="#fbbf24"), status_code=400)
    gig_id, artist_id = pair
    said_yes = str(answer or "").strip().lower() in ("yes", "y", "1", "true")
    try:
        out = _vl.reaffirm(db, gig_id, artist_id, said_yes)
    except Exception as e:
        logger.error("[REAFFIRM] email answer failed gig=%s artist=%s: %s",
                     gig_id, artist_id, e, exc_info=True)
        return HTMLResponse(_hold_simple_page(
            "Something went wrong",
            "We could not record that. Please open the date on your "
            "calendar and answer there.", color="#fbbf24"), status_code=500)
    # Green for "still on", amber for "off the date" -- neither is an
    # error, and the owner is color-blind, so each page says it in words
    # first and the accent is the weaker channel.
    titles = {"confirmed": ("You are still available", "#10b981"),
              "withdrawn": ("Thanks for telling them", "#fbbf24"),
              "offered": ("You already have an offer", "#a78bfa"),
              "gone": ("Nothing to confirm", "#a78bfa")}
    title, color = titles.get(out.get("state"),
                              ("Thanks", "#a78bfa"))
    return HTMLResponse(_hold_simple_page(title, out.get("message") or "",
                                          color=color))


@router.post("/api/gigs/{gig_id}/availability/reaffirm")
def reaffirm_in_app(gig_id: int, artist_id: int, data: dict = None,
                    user=Depends(get_current_user), db=Depends(get_db)):
    """The same answer from the gig modal's own button.

    The modal shows *"I'm Still Available"* / *"No, Can't play now"* in
    place of the usual button while an answer is outstanding, so the act
    never has to go and find the email.
    """
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)
    still = bool((data or {}).get("still_available"))
    return _vl.reaffirm(db, gig_id, artist_id, still)


@router.delete("/api/gigs/{gig_id}/availability")
def withdraw_availability(gig_id: int, artist_id: int,
                          user=Depends(get_current_user), db=Depends(get_db)):
    """Take back "I can play this date".

    2026-11-21, the owner: *"the artist needs to be able to mark this as
    UnAvailable also. So, maybe instead of blackening out the I'm Available
    button, turn it into a RED 'Mark as Un-Available Now'."*

    Its own door, not `leave_waitlist`. That one is about the cancellation
    queue: it writes `waitlist_offered`, can leave an `offer_declined = 1`
    tombstone so a blast skips the artist, and ends by calling
    `advance_waitlist_offer`. None of those mean anything for an
    availability row, and the tombstone means the WRONG thing -- an act
    that changed its mind about one date would be marked as having
    declined an offer it was never made.

    **Scoped to `source = 'availability'` and `finalized_at IS NULL`.**
    Once the venue has finalized the line-up the row is a `'hold'` with a
    real offer behind it, and withdrawing is cancelling a booking -- which
    has a contract, possibly a charge, and its own endpoints. Refused with
    a 409 that says so rather than silently deleting half of a booking.

    `picked_at` is NOT a reason to refuse. Phase 1's rule is that nothing
    reaches the act until `finalize`, so a picked artist does not know they
    were picked and cannot be held to it; the pick is the venue's working
    note. But the venue HAS built a plan around them, so that one case
    notifies the venue -- see below.

    Idempotent: nothing to withdraw returns 200, because the button that
    calls this is drawn from a payload that may be a few seconds stale and
    "you were not available anyway" is not an error the artist can act on.
    """
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)

    from backend.services import booking_mode as _bm_w

    row = db.execute(
        text("""SELECT w.id, w.picked_at, g.venue_id, g.date,
                       v.venue_name
                  FROM gig_waitlist w
                  JOIN gigs g ON g.id = w.gig_id
                  LEFT JOIN venues v ON v.id = g.venue_id
                 WHERE w.gig_id = :gid
                   AND w.artist_id = :aid
                   AND w.source = :src
                   AND w.finalized_at IS NULL"""),
        {"gid": gig_id, "aid": artist_id, "src": _bm_w.SOURCE_AVAILABILITY}
    ).mappings().first()

    if not row:
        # Finalized, or never declared. Tell those two apart: the first
        # needs a different action from the artist, the second needs none.
        _final = db.execute(
            text("""SELECT 1 FROM gig_waitlist
                     WHERE gig_id = :gid AND artist_id = :aid
                       AND finalized_at IS NOT NULL"""),
            {"gid": gig_id, "aid": artist_id}
        ).first()
        if _final:
            raise HTTPException(
                409,
                "This venue has already confirmed you for this date, so it "
                "is a booking now rather than an availability. Cancel it "
                "from the gig itself if you cannot play."
            )
        logger.info("[AVAIL] withdraw: nothing to withdraw for artist=%s "
                    "gig=%s", artist_id, gig_id)
        return {"status": "not_declared"}

    was_picked = bool(row["picked_at"])

    db.execute(
        text("""DELETE FROM gig_waitlist
                 WHERE id = :rid AND source = :src AND finalized_at IS NULL"""),
        {"rid": row["id"], "src": _bm_w.SOURCE_AVAILABILITY}
    )
    db.commit()
    logger.info("[AVAIL] withdraw: artist=%s gig=%s (was_picked=%s)",
                artist_id, gig_id, was_picked)

    # Only when the venue had already picked them. An unpicked withdrawal
    # is nobody's news -- the venue has not acted on it, and a message per
    # change of mind would make the list noise instead of information.
    # A picked one is different: the venue's working line-up for that night
    # just lost a name, silently, and `finalize` would otherwise be the
    # moment it found out.
    #
    # In-app only, deliberately. The owner's standing rule is that every
    # EMAIL to a user is a template they can read in admin; this stays a
    # notification rather than becoming a template-shaped promise that the
    # date is in trouble, which it usually is not.
    if was_picked:
        try:
            from backend.services.notification_service import create_notification
            from backend.utils import get_all_entity_users
            _aname = db.execute(
                text("SELECT name FROM artists WHERE id = :aid"),
                {"aid": artist_id}
            ).scalar() or "An artist"
            for _u in get_all_entity_users(db, "venue", int(row["venue_id"])):
                create_notification(
                    db, _u["user_id"], "availability_withdrawn",
                    "Picked act is no longer available",
                    f"{_aname} has withdrawn their availability for "
                    f"{row['date']}, and you had picked them for that night. "
                    f"Open the date to pick someone else.",
                    gig_id=gig_id, venue_id=int(row["venue_id"]),
                    artist_id=artist_id,
                    entity_type="venue", entity_id=int(row["venue_id"]))
            db.commit()
        except Exception as _ne:
            # Never let the notification cost the artist their withdrawal:
            # the DELETE is already committed above.
            logger.warning("[AVAIL] withdraw notification failed gig=%s: %s",
                           gig_id, _ne)

    return {"status": "withdrawn", "was_picked": was_picked,
            "venue_name": row["venue_name"] or "the venue"}


# ─── "I CAN'T PLAY THIS ONE" ──────────────────────────────────────────────────
#
# 2026-12-02, the owner: *"artists don't have a way to say 'I'm Not
# Available', so nobody knows if the artist hasn't seen this date yet so
# hasn't responded or they have but can't play. It would make sense that we
# track this so we don't bug them later, hey you didn't respond to this and
# that date, when in fact they did look at it, but didn't mark anything
# because they can't play. We should know this."*
#
# **The store already existed.** `gig_artist_declines` has been in the
# schema since the venue-fired reminder shipped, written by that email's
# *"Can't play this one"* button, and it is already respected by the three
# automatic open-gig blasts, the 6am digest, the multi-date batch blast and
# the manual reminder's own cooldown. What was missing was a door the
# artist could reach from a screen -- the only one was a link in one
# email -- and anything on the VENUE's side reading it, which is the half
# the owner's complaint is actually about.
#
# Through `gig_reminders.record_decline` / `clear_decline`, never a local
# INSERT: that module owns the table, the email door already goes through
# those helpers, and a second writer is how `source` and the ON CONFLICT
# would drift.
#
# THREE STATES, NOT TWO. Available / nothing said / can't play are
# different facts, and the middle one is the whole point of the feature --
# "has not answered" and "answered no" were indistinguishable before. So
# the two doors are symmetrical: POST sets, DELETE clears back to silence.


def _decline_blockers(db, gig_id: int, artist_id: int):
    """Why this act may not simply say "can't play", or None.

    Each of these is a state where the honest answer is a different
    control, and offering this one would either lie or half-undo
    something with a contract behind it.
    """
    gig = db.execute(
        text("""SELECT g.id, g.status, g.date, g.venue_id
                  FROM gigs g WHERE g.id = :gid"""),
        {"gid": gig_id}).mappings().first()
    if not gig:
        return 404, "That gig no longer exists."
    if (gig["status"] or "") == "cancelled":
        return 409, "That gig has been cancelled, so there is nothing to answer."

    # The VENUE's clock, bound. `date('now')` is UTC and would call
    # tonight's date yesterday for part of every evening (CLAUDE.md).
    from backend.services.venue_lineup import venue_today as _v_today
    try:
        _today = _v_today(db, int(gig["venue_id"])).isoformat()
    except Exception as _ce:
        logger.warning("[AVAIL] venue_today failed gig=%s: %s", gig_id, _ce)
        _today = None
    if _today and str(gig["date"] or "") < _today:
        return 409, "That date has already passed."

    # Already on the night. "I can't play" about a gig you are booked for
    # is a cancellation, which has a contract and possibly a charge behind
    # it and its own endpoint.
    # The one definition of what "booked" means, shared with the calendar
    # and the four `_check_artist_time_conflict` sites -- never a local
    # list, which is how two surfaces come to disagree about whether a
    # pending contract counts.
    from backend.services.member_availability import \
        COMMITTED_SLOT_STATUSES as _COMMITTED
    _on = db.execute(
        text(f"""SELECT 1 FROM gig_slots
                  WHERE gig_id = :gid AND artist_id = :aid
                    AND status IN {_COMMITTED}
                 UNION ALL
                 SELECT 1 FROM gigs
                  WHERE id = :gid AND artist_id = :aid"""),
        {"gid": gig_id, "aid": artist_id}).first()
    if _on:
        return 409, ("You are booked on this date. Cancel your slot from the "
                     "gig itself if you cannot play it.")

    # A live offer is a yes/no with a deadline on it, and declining it
    # advances the rotation and tells the venue. Saying "can't play" here
    # instead would leave the offer open and the venue waiting.
    _offer = db.execute(
        text("""SELECT 1 FROM gig_waitlist
                 WHERE gig_id = :gid AND artist_id = :aid
                   AND source = 'hold' AND offer_sent = 1
                   AND (offer_declined = 0 OR offer_declined IS NULL)
                   AND (offer_expires_at IS NULL
                        OR offer_expires_at > datetime('now'))"""),
        {"gid": gig_id, "aid": artist_id}).first()
    if _offer:
        return 409, ("You have an offer out for this date. Decline that "
                     "offer instead \u2014 it tells the venue and frees the "
                     "slot.")
    return None


@router.post("/api/gigs/{gig_id}/unavailable")
def mark_unavailable(gig_id: int, artist_id: int,
                     user=Depends(get_current_user), db=Depends(get_db)):
    """Record that this act cannot play this date.

    **Mutually exclusive with availability**, because they are two answers
    to one question and holding both would put the act on the venue's
    roster and on its declined list at once. So any availability row is
    withdrawn FIRST, through `withdraw_availability` rather than a local
    DELETE -- that door already refuses a finalized row, is idempotent,
    and notifies the venue when the act had been PICKED, which is exactly
    the case where this change costs the venue its working line-up.

    Idempotent, like its sibling: `record_decline` is ON CONFLICT DO
    NOTHING, and the button that calls this is drawn from a payload that
    may be seconds stale.
    """
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)

    blocked = _decline_blockers(db, gig_id, artist_id)
    if blocked:
        raise HTTPException(blocked[0], blocked[1])

    # Order matters: withdraw, then record. The reverse would leave the
    # act declined AND available for the moment between, and the venue's
    # board reads both.
    withdrew = None
    try:
        withdrew = withdraw_availability(gig_id=gig_id, artist_id=artist_id,
                                         user=user, db=db)
    except HTTPException as _he:
        # The only refusal that door gives is "already finalized", which
        # `_decline_blockers` should have caught as a live offer or a
        # booked slot. Pass it through rather than recording a decline
        # against a night the act is committed to.
        raise

    from backend.services import gig_reminders as _gr
    _gr.record_decline(db, gig_id, artist_id, user_id=user.id,
                       source="calendar")
    logger.info("[AVAIL] unavailable: artist=%s gig=%s (withdrew=%s)",
                artist_id, gig_id,
                (withdrew or {}).get("status") if withdrew else None)
    return {"status": "unavailable",
            "withdrew": bool(withdrew
                             and withdrew.get("status") == "withdrawn")}


@router.delete("/api/gigs/{gig_id}/unavailable")
def clear_unavailable(gig_id: int, artist_id: int,
                      user=Depends(get_current_user), db=Depends(get_db)):
    """Back to having said nothing.

    NOT back to available: the three states are distinct and pressing the
    lit button returns to the middle one. Deliberately ungated beyond
    access -- un-saying "I can't play" is always safe, and a past or
    cancelled gig is one where it changes nothing, so a refusal there
    would be a dead button for no gain.
    """
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)
    from backend.services import gig_reminders as _gr
    _gr.clear_decline(db, gig_id, artist_id)
    logger.info("[AVAIL] un-decline: artist=%s gig=%s", artist_id, gig_id)
    return {"status": "cleared"}


# ─── STATUS ───────────────────────────────────────────────────────────────────

@router.get("/api/gigs/{gig_id}/waitlist/status")
def get_waitlist_status(gig_id: int, artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    # Audit fix (May 2026): multi-user-aware access check.
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)
    row = db.execute(
        text("""SELECT id, offer_sent, offer_declined, offer_expires_at
                FROM gig_waitlist WHERE gig_id = :gid AND artist_id = :aid
                  AND (offer_declined = 0 OR offer_declined IS NULL)"""),
        {"gid": gig_id, "aid": artist_id}
    ).mappings().first()

    # Also check waitlist_offered — row is deleted from gig_waitlist on notification
    # Only count as active if not yet expired
    offered_row = db.execute(
        text("""SELECT offer_expires_at FROM waitlist_offered
                WHERE gig_id = :gid AND artist_id = :aid
                  AND offer_expires_at > datetime('now')"""),
        {"gid": gig_id, "aid": artist_id}
    ).mappings().first()

    if not row and not offered_row:
        return {"on_waitlist": False, "position": None, "has_offer": False}

    if offered_row:
        # Artist was notified and removed from visible waitlist — they hold an active offer
        now_iso = datetime.now(timezone.utc).isoformat()[:19]
        exp = str(offered_row["offer_expires_at"])
        has_offer = exp > now_iso if exp else True
        return {"on_waitlist": True, "position": 1, "total": 1, "has_offer": has_offer,
                "offer_expires_at": exp}

    pos = _get_position(db, gig_id, row["id"])
    total = db.execute(
        text("SELECT COUNT(*) FROM gig_waitlist WHERE gig_id = :gid AND (offer_declined = 0 OR offer_declined IS NULL)"),
        {"gid": gig_id}
    ).scalar()
    has_offer = bool(
        row["offer_sent"] == 1
        and not row["offer_declined"]
        and (row["offer_expires_at"] is None or str(row["offer_expires_at"]) > datetime.now(timezone.utc).isoformat()[:19])
    )
    return {"on_waitlist": True, "position": pos, "total": total, "has_offer": has_offer,
            "offer_expires_at": str(row["offer_expires_at"]) if row["offer_expires_at"] else None}


# ─── VENUE: VIEW WAITLIST ─────────────────────────────────────────────────────

@router.get("/api/venues/{venue_id}/gigs/{gig_id}/waitlist")
def get_gig_waitlist(venue_id: int, gig_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Venue sees who is waitlisted for one of their gigs."""
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)

    # Exclude hold-source rows (Jun 2026). The venue's "View Waitlist"
    # button on the gig modal is for the cancellation-waitlist UX
    # (artists who joined because a slot was booked); hold-cycle history
    # is a separate concern surfaced through the hold-mgmt panel. Without
    # this filter, an exhausted hold leaves stale "View Waitlist (N)"
    # bubbles on the venue's gig modal pointing at artists who already
    # declined / let the offer expire — meaningless and confusing.
    rows = db.execute(
        text("""
            SELECT w.id, w.artist_id, w.created_at, w.notified, w.notified_at,
                   w.offer_sent, w.offer_expires_at, w.offer_declined,
                   a.name as artist_name, a.artist_type,
                   (SELECT COUNT(*) FROM gig_waitlist w2
                    WHERE w2.gig_id = w.gig_id AND w2.id <= w.id
                      AND (w2.offer_declined = 0 OR w2.offer_declined IS NULL)
                      AND (w2.source IS NULL OR w2.source = 'cancellation')) as position
            FROM gig_waitlist w
            JOIN artists a ON a.id = w.artist_id
            WHERE w.gig_id = :gid
              AND (w.source IS NULL OR w.source = 'cancellation')
            ORDER BY w.id ASC
        """),
        {"gid": gig_id}
    ).mappings().all()

    return [dict(r) for r in rows]


# ─── ARTIST: LIST MY WAITLISTS ────────────────────────────────────────────────

@router.get("/api/artists/{artist_id}/availability")
def get_artist_availability(artist_id: int, user=Depends(get_current_user),
                            db=Depends(get_db)):
    """Every upcoming date this act has told a venue it can play.

    2026-11-21, the owner: *"after artist clicks this, the gig bubble should
    change colors for the artist so they know they responded."*

    It could not. The bubble reads `window._myAvailabilityGigIds`, which had
    no source: `GET /api/artists/{id}/waitlist` is the CANCELLATION queue and
    filters `source IS NULL OR source = 'cancellation'`, so an availability
    row was invisible to it by design -- and should stay that way. Mixing
    them would put an availability on the artist's "My Waitlists" list with a
    position, a total and a Leave button, none of which it has.

    So: its own endpoint, its own list. Deliberately NOT filtered by
    `published_sql`: a venue may collect availability and then unpublish the
    date while it decides (`venue_lineup.pick` allows picking a draft on
    purpose), and an artist who answered has a right to keep seeing that they
    answered. Hiding it would read as the answer having been thrown away.
    """
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)

    from backend.services import booking_mode as _bm
    from backend.payout_scheduler import platform_today as _p_today

    # Bound, not `date('now')`: UTC is hours ahead of every US venue, so
    # asking SQL for the date drops tonight's gig for part of every day
    # (CLAUDE.md, the three clocks).
    #
    # `platform_today` returns the STRING 'YYYY-MM-DD' already -- note the
    # trap: `venue_lineup.venue_today` returns a `date` and its callers
    # write `.isoformat()`. Calling that on this one raises, and the first
    # draft of this function did, inside a try/except that would have
    # silently fallen back to UTC and reintroduced the very bug the bound
    # date is here to avoid.
    try:
        today = _p_today()
    except Exception as _te:
        logger.warning("platform_today failed, falling back to UTC: %s", _te)
        from datetime import datetime as _d
        today = _d.utcnow().strftime("%Y-%m-%d")

    rows = db.execute(
        text("""
            SELECT w.id AS waitlist_id, w.gig_id, w.created_at,
                   w.picked_at,
                   g.date, g.start_time, g.end_time, g.pay, g.title,
                   g.status AS gig_status, COALESCE(g.is_draft, 0) AS is_draft,
                   v.id AS venue_id, v.venue_name, v.city, v.state
              FROM gig_waitlist w
              JOIN gigs g   ON g.id = w.gig_id
              LEFT JOIN venues v ON v.id = g.venue_id
             WHERE w.artist_id = :aid
               AND w.source = :src
               AND (w.offer_declined = 0 OR w.offer_declined IS NULL)
               AND w.finalized_at IS NULL
               AND g.status != 'cancelled'
               AND g.date >= :today
             ORDER BY g.date ASC, g.start_time ASC
        """),
        {"aid": artist_id, "src": _bm.SOURCE_AVAILABILITY, "today": today}
    ).mappings().all()

    # The THIRD state, on the same feed and the same lifecycle (2026-12-02).
    #
    # "Available", "said nothing" and "can't play" are three facts, and the
    # middle one is what this feature is for -- before `gig_artist_declines`
    # reached a screen, a venue could not tell an act that had not looked at
    # a date from one that had and could not play it.
    #
    # Here rather than on `/gigs` because it is the same question this
    # endpoint already answers, from the same act's point of view, and one
    # fetch cannot leave the two sets disagreeing about the same night. Same
    # date floor and the same cancelled filter, so a row cannot outlive the
    # night it is about.
    try:
        _unavail = [int(r[0]) for r in db.execute(
            text("""SELECT d.gig_id
                      FROM gig_artist_declines d
                      JOIN gigs g ON g.id = d.gig_id
                     WHERE d.artist_id = :aid
                       AND g.status != 'cancelled'
                       AND g.date >= :today"""),
            {"aid": artist_id, "today": today}).fetchall()]
    except Exception as _ue:
        # An empty list loses a button state; guessing would tell the act it
        # had said no to a night it had not. Same direction as the set above.
        logger.warning("[AVAIL] decline list failed artist=%s: %s",
                       artist_id, _ue)
        _unavail = []

    return {
        "gig_ids": [int(r["gig_id"]) for r in rows],
        "unavailable_gig_ids": _unavail,
        "items": [{
            "gig_id": int(r["gig_id"]),
            "venue_id": r["venue_id"],
            "venue_name": r["venue_name"] or "Venue",
            # For the artist's own "All Booked Gigs" table, which shows a
            # City / State column and would otherwise print an availability
            # row with it blank beside booked rows that have it.
            "city": r["city"],
            "state": r["state"],
            "date": r["date"],
            "start_time": r["start_time"],
            "end_time": r["end_time"],
            "pay": r["pay"],
            "title": r["title"],
            "declared_at": str(r["created_at"]) if r["created_at"] else None,
            # The venue has chosen them but not confirmed the line-up. NOT
            # surfaced to the artist as good news -- Phase 1's rule is that
            # nothing reaches the act until `finalize`. It is here so the
            # artist-side UI never has to guess, and so a future screen does
            # not have to re-derive it.
            "picked": bool(r["picked_at"]),
        } for r in rows],
    }


def _artist_date_conflicts(db, artist_id: int, day: str, exclude_gig_id=None):
    """Everything this act has already said about ONE date.

    Two lists, because they mean different things and the UI offers
    different ways out of each:

      `booked`     -- a real commitment. Includes the single-slot shape
                      (`gigs.artist_id`) and the multi-slot one
                      (`gig_slots.artist_id`), per CLAUDE.md: a query that
                      handles one shape silently misses half the platform.
      `available`  -- an answer given to another venue that has not been
                      acted on. Withdrawable.

    Read-only, and it names the venue because "you are booked that night"
    is not actionable without saying where.
    """
    from backend.services import booking_mode as _bm
    ex = int(exclude_gig_id) if exclude_gig_id else -1

    booked = db.execute(
        text("""
            SELECT g.id AS gig_id, g.venue_id, v.venue_name,
                   COALESCE(s.start_time, g.start_time) AS start_time,
                   COALESCE(s.end_time, g.end_time)     AS end_time,
                   s.slot_number
              FROM gigs g
              LEFT JOIN venues v ON v.id = g.venue_id
              LEFT JOIN gig_slots s
                     ON s.gig_id = g.id AND s.artist_id = :aid
                    AND s.status IN ('booked','pending_contract',
                                     'awaiting_venue_contract',
                                     'pending_venue_approval')
             WHERE g.date = :d
               AND g.id != :ex
               AND g.status != 'cancelled'
               AND (s.id IS NOT NULL OR g.artist_id = :aid)
             ORDER BY COALESCE(s.start_time, g.start_time) ASC
        """), {"aid": artist_id, "d": day, "ex": ex}).mappings().all()

    available = db.execute(
        text("""
            SELECT g.id AS gig_id, g.venue_id, v.venue_name,
                   g.start_time, g.end_time,
                   w.picked_at
              FROM gig_waitlist w
              JOIN gigs g   ON g.id = w.gig_id
              LEFT JOIN venues v ON v.id = g.venue_id
             WHERE w.artist_id = :aid
               AND w.source = :src
               AND (w.offer_declined = 0 OR w.offer_declined IS NULL)
               AND w.finalized_at IS NULL
               AND g.date = :d
               AND g.id != :ex
               AND g.status != 'cancelled'
             ORDER BY g.start_time ASC
        """), {"aid": artist_id, "d": day, "ex": ex,
               "src": _bm.SOURCE_AVAILABILITY}).mappings().all()

    def _row(r, kind):
        out = {
            "gig_id": int(r["gig_id"]),
            "venue_id": r["venue_id"],
            "venue_name": r["venue_name"] or "another venue",
            "start_time": r["start_time"],
            "end_time": r["end_time"],
        }
        if kind == "booked":
            out["slot_number"] = r["slot_number"]
        else:
            # The venue has pencilled them in. Still nothing the act has
            # been told -- Phase 1's rule -- so it is NOT shown to them as
            # "you're in"; it is here so a future screen need not re-derive
            # it, and so withdrawing can warn more firmly if we choose to.
            out["picked"] = bool(r["picked_at"])
        return out

    return ([_row(r, "booked") for r in booked],
            [_row(r, "available") for r in available])


@router.get("/api/artists/{artist_id}/date-conflicts")
def get_artist_date_conflicts(artist_id: int, date: str,
                              exclude_gig_id: int = None,
                              user=Depends(get_current_user),
                              db=Depends(get_db)):
    """What else this act has on a given night.

    2026-11-21, the owner: *"then we get into an artist that is preferred
    for both types of venues. If they marked themselves available for Venue
    A's gig, should they be able to book a gig at another venue that night.
    Yes they should, but should be alerted when booking that they already
    marked available for another gig, then the popup can allow them to
    unmark them as available. Or vice versa..."*

    Informational only, both ways. Nothing here BLOCKS: an act can
    genuinely play 7-9 at one room and 10-12 at another, and a hard rule
    would be wrong for every DJ on the platform. The real overlap block
    still lives in the booking endpoints (`_check_artist_time_conflict`),
    which refuses an actual time collision whatever this says.
    """
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)
    day = str(date or "")[:10]
    if len(day) != 10:
        raise HTTPException(400, "date must be YYYY-MM-DD")
    booked, available = _artist_date_conflicts(db, artist_id, day,
                                               exclude_gig_id)

    # 2026-11-21: who in the band cannot play that night, and whether that
    # leaves anybody at all. One endpoint for both availability surfaces --
    # the gig modal's button and the bulk list, which calls the same
    # `_gmMarkAvailable` -- so neither can be fixed without the other.
    #
    # `members_off` is the richer list (it also names members derived as busy
    # with another band, which `everyone_off`'s SQL does not consider), so the
    # two keys can disagree: four names listed and `everyone_off` false. That
    # is the safe direction -- the dialog warns, the server allows -- and it
    # keeps the refusal on the one resolver the blasts and the digest use.
    #
    # Two guards, not one: `members_off` reaches further (it derives members
    # busy with another band), and folding them together would let its
    # failure take `everyone_off` down with it -- and that key is the one
    # deciding whether the dialog offers an "available anyway" button at all.
    # Not knowing is a reason to say nothing, never to refuse: the real gate
    # is the 409 in `join_waitlist`.
    from backend.services.member_availability import (
        everyone_off as _all_off, members_off as _off)
    try:
        members = [{"name": m.get("name") or "A member",
                    "scope": m.get("scope") or "band",
                    "is_self": bool(m.get("is_self")),
                    "locked": bool(m.get("locked"))}
                   for m in _off(db, artist_id, day,
                                 current_user_id=user.id)]
    except Exception as _me:
        logger.warning("[AVAIL] date-conflicts members_off failed "
                       "artist=%s day=%s: %s", artist_id, day, _me)
        members = []
    try:
        nobody = bool(_all_off(db, artist_id, day))
    except Exception as _ne:
        logger.warning("[AVAIL] date-conflicts everyone_off failed "
                       "artist=%s day=%s: %s", artist_id, day, _ne)
        nobody = False

    return {"date": day, "booked": booked, "available": available,
            "members_off": members, "everyone_off": nobody}


@router.get("/api/artists/{artist_id}/waitlist")
def get_artist_waitlists(artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    # Audit fix (May 2026): multi-user-aware access check.
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)

    # Rows from gig_waitlist (waiting or declined).
    # Position + total scoped to cancellation-waitlist rows only —
    # hold-cycle history must not inflate counts on the artist's
    # "My Waitlists" view (Jun 2026 fix).
    rows = db.execute(
        text("""
            SELECT w.id, w.gig_id, w.created_at, w.notified,
                   w.offer_sent, w.offer_expires_at,
                   g.date, g.start_time, g.end_time, g.pay, g.title, g.artist_type, g.status,
                   v.venue_name, v.id as venue_id,
                   (SELECT COUNT(*) FROM gig_waitlist w2
                    WHERE w2.gig_id = w.gig_id AND w2.id <= w.id
                      AND (w2.offer_declined = 0 OR w2.offer_declined IS NULL)
                      AND (w2.source IS NULL OR w2.source = 'cancellation')) as position,
                   (SELECT COUNT(*) FROM gig_waitlist w3
                    WHERE w3.gig_id = w.gig_id
                      AND (w3.offer_declined = 0 OR w3.offer_declined IS NULL)
                      AND (w3.source IS NULL OR w3.source = 'cancellation')) as total_waiting,
                   0 as has_offer
            FROM gig_waitlist w
            JOIN gigs g ON g.id = w.gig_id
            LEFT JOIN venues v ON v.id = g.venue_id
            WHERE w.artist_id = :aid
              AND (w.source IS NULL OR w.source = 'cancellation')
              AND (w.offer_declined = 0 OR w.offer_declined IS NULL)
              AND g.date >= date('now', '-1 day')
            ORDER BY g.date ASC
        """),
        {"aid": artist_id}
    ).mappings().all()

    # Also include active offers from waitlist_offered (row moved here on notification)
    offered_rows = db.execute(
        text("""
            SELECT wo.id, wo.gig_id, wo.created_at, 0 as notified,
                   1 as offer_sent, wo.offer_expires_at,
                   g.date, g.start_time, g.end_time, g.pay, g.title, g.artist_type, g.status,
                   v.venue_name, v.id as venue_id,
                   1 as position, 1 as total_waiting,
                   1 as has_offer
            FROM waitlist_offered wo
            JOIN gigs g ON g.id = wo.gig_id
            LEFT JOIN venues v ON v.id = g.venue_id
            WHERE wo.artist_id = :aid
              AND g.date >= date('now', '-1 day')
              AND wo.offer_expires_at > datetime('now')
            ORDER BY g.date ASC
        """),
        {"aid": artist_id}
    ).mappings().all()

    # The `-1 day` floors above are the widened half of the clock fix and
    # need their other half (2026-11-30; CLAUDE.md, `venue_clock`). These
    # rows span every venue the act is waitlisted at, each on its own
    # clock, so there is no single date to bind: the SQL bound is
    # deliberately over-inclusive and each row is measured against its
    # OWN venue's today here. A widened bound on its own does not lose
    # tonight -- it adds a stale yesterday, which is the gentler failure
    # and still a waitlist position for a night already played.
    #
    # `offer_expires_at > datetime('now')` on the second query is
    # CORRECT and deliberately untouched: that column is naive UTC.
    _wl_clock = _VenueClock(db=db)
    rows = _wl_clock.keep_upcoming(rows, "date", venue_key="venue_id")
    offered_rows = _wl_clock.keep_upcoming(offered_rows, "date",
                                           venue_key="venue_id")

    # Combine, dedup by gig_id (offered takes priority)
    seen_gig_ids = set()
    result = []
    for r in list(offered_rows) + list(rows):
        if r["gig_id"] not in seen_gig_ids:
            seen_gig_ids.add(r["gig_id"])
            result.append(dict(r))
    return sorted(result, key=lambda x: x["date"])


# ─── OFFER RESPONSE (email deep-link) ─────────────────────────────────────────

@router.api_route("/api/waitlist/respond", methods=["GET", "POST"])
@limiter.limit("20/minute")
def respond_to_offer(request: Request, token: str, action: str, db=Depends(get_db)):
    """
    Artist clicks Book or Decline in their email.
    action = "book" or "decline"

    Audit fix (May 2026 part 3): the decline path used to mutate on GET,
    which meant:
      - Corporate / antivirus email-scanner pre-fetches accidentally
        declined offers.
      - An email forwarded to a malicious party let them torpedo the
        artist's offer (32-byte token = the only auth).
    Decline now requires an explicit POST confirmation. A GET without
    `confirmed=1` renders an "Are you sure?" page; clicking the button
    POSTs back to this same endpoint to actually execute. Book remains
    a GET → 302 since it just redirects to a login-gated booking page,
    so it can't mutate without auth.
    """
    from fastapi.responses import HTMLResponse, RedirectResponse

    def _splash(icon: str, heading: str, message: str, base_url: str = "https://gigsfill.com",
                artist_id=None) -> HTMLResponse:
        """`artist_id` decides whether the primary button exists at all.

        The artist calendar reads `artist_id` off the query string as its
        third statement and, finding none, alerts "No artist selected"
        and `return`s, aborting the page before it paints -- so a bare
        "View My Calendar" was a dead end, on precisely the pages an
        artist only reaches when something has already gone wrong
        (2026-12-05). Where the token resolved we know the act; where it
        did not we cannot know it, and then the button is DROPPED rather
        than pointed somewhere that bounces -- the "Log in" line below it
        already works and is the honest way on.
        """
        _cal_btn = (
            f'<a href="{base_url}/app/artist-book-gigs.html'
            f'?artist_id={int(artist_id)}" class="btn">View My Calendar</a>'
        ) if artist_id else ""
        html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>GigsFill</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{ background: #0a0e1a; color: #e2e8f0; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
           min-height: 100vh; display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 24px; }}
    .card {{ background: #111827; border: 1px solid rgba(255,255,255,0.08); border-radius: 16px;
             padding: 40px 48px; max-width: 480px; width: 100%; text-align: center; box-shadow: 0 20px 60px rgba(0,0,0,0.6); }}
    .icon {{ font-size: 3.5rem; margin-bottom: 20px; }}
    h1 {{ font-size: 1.5rem; font-weight: 700; color: #f1f5f9; margin-bottom: 12px; }}
    p {{ font-size: 0.95rem; color: #94a3b8; line-height: 1.6; margin-bottom: 24px; }}
    a.btn {{ display: inline-block; background: linear-gradient(135deg,#06b6d4,#0891b2);
             color: #000; font-weight: 700; font-size: 0.9rem; padding: 12px 28px;
             border-radius: 8px; text-decoration: none; transition: opacity 0.2s; }}
    a.btn:hover {{ opacity: 0.85; }}
    .logo {{ font-size: 1.1rem; font-weight: 800; color: #06b6d4; letter-spacing: 0.04em; margin-bottom: 32px; }}
  </style>
</head>
<body>
  <div class="logo">
    <img src="{base_url}/app/static/img/gigsfill-logo.png" alt="GigsFill" style="height:40px;width:auto;">
  </div>
  <div class="card">
    <div class="icon">{icon}</div>
    <h1>{heading}</h1>
    <p>{message}</p>
    {_cal_btn}
    <p style="margin-top:16px;font-size:0.82rem;color:#64748b;">
      <a href="{base_url}/login" style="color:#06b6d4;">Log in</a> to manage your gigs and waitlists.
    </p>
  </div>
</body>
</html>"""
        return HTMLResponse(content=html)

    base_url = db.execute(
        text("SELECT setting_value FROM platform_settings WHERE setting_key = 'site_url'")
    ).scalar() or "https://gigsfill.com"

    # Check gig_waitlist first (legacy), then waitlist_offered (new: row deleted on notification)
    row = db.execute(
        text("SELECT * FROM gig_waitlist WHERE offer_token = :tok"),
        {"tok": token}
    ).mappings().first()

    _from_offered_table = False
    if not row:
        # Check waitlist_offered — artist was already removed from waitlist on notification
        offered = db.execute(
            text("SELECT * FROM waitlist_offered WHERE offer_token = :tok"),
            {"tok": token}
        ).mappings().first()
        if offered:
            # Reconstruct a minimal row-like dict for the rest of the handler
            row = {
                "id": None,
                "gig_id": offered["gig_id"],
                "artist_id": offered["artist_id"],
                "user_id": offered["user_id"],
                "offer_token": token,
                "offer_expires_at": offered["offer_expires_at"],
            }
            _from_offered_table = True

    if not row:
        return _splash("🔗", "Link No Longer Valid", "This offer link has already been used or has expired.", base_url)

    now_utc = datetime.now(timezone.utc)

    # Check expiry
    if row["offer_expires_at"]:
        expires = datetime.fromisoformat(str(row["offer_expires_at"])).replace(tzinfo=timezone.utc) \
            if not str(row["offer_expires_at"]).endswith("+00:00") and "+" not in str(row["offer_expires_at"]) \
            else datetime.fromisoformat(str(row["offer_expires_at"]))
        if now_utc > expires.replace(tzinfo=timezone.utc) if expires.tzinfo is None else now_utc > expires:
            return _splash("⏰", "Offer Expired", "Sorry, this offer has expired. The next artist on the waitlist has been contacted.", base_url,
                          artist_id=row["artist_id"])

    gig = db.execute(
        text("SELECT * FROM gigs WHERE id = :gid"),
        {"gid": row["gig_id"]}
    ).mappings().first()

    if not gig or gig["status"] not in ("open",):
        return _splash("🎸", "Gig No Longer Available", "Sorry, this gig has already been filled. Keep an eye out for future openings!", base_url,
                      artist_id=row["artist_id"])

    if action == "decline":
        # If the request is a GET, show a confirmation page that POSTs
        # back to this same endpoint. Email-scanner pre-fetches and
        # forwarded URLs hit this page, not the mutation path.
        if request.method == "GET":
            decline_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Decline waitlist offer · GigsFill</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            background: #f8f9fa; margin: 0; padding: 40px 20px; color: #1a1a2e; }}
    .card {{ max-width: 480px; margin: 60px auto; background: #fff; border-radius: 12px;
            padding: 32px 36px; box-shadow: 0 1px 3px rgba(0,0,0,0.08); text-align: center; }}
    h1 {{ font-size: 1.5rem; margin: 0 0 12px; }}
    p {{ color: #4b5563; line-height: 1.55; }}
    .btn {{ display: inline-block; padding: 12px 28px; border: none; border-radius: 6px;
           font-size: 0.95rem; font-weight: 600; cursor: pointer; text-decoration: none;
           margin: 6px 4px; }}
    .btn-decline {{ background: #dc2626; color: #fff; }}
    .btn-back {{ background: #e5e7eb; color: #1a1a2e; }}
  </style>
</head>
<body>
  <div class="card">
    <div style="font-size: 2.6rem; margin-bottom: 8px;">⏸️</div>
    <h1>Decline this offer?</h1>
    <p>Clicking <strong>Decline</strong> will remove you from this waitlist and let the next artist on the list know.</p>
    <form method="POST" action="/api/waitlist/respond?token={token}&action=decline" style="margin-top: 18px;">
      <button class="btn btn-decline" type="submit">Yes, decline</button>
      <a class="btn btn-back" href="{base_url}/app/artist-book-gigs.html?artist_id={row['artist_id']}">Cancel</a>
    </form>
  </div>
</body>
</html>"""
            return HTMLResponse(content=decline_html)
        # POST → execute the decline below.
        # BUG FIX (May 11 2026): previously this path DELETEd the row. Compare
        # to the in-app DELETE /api/gigs/{id}/waitlist which sets offer_declined=1
        # and explicitly comments "so fire_cancelled_gig_blast skips them."
        # When the row was deleted here, the subsequent advance_waitlist_offer
        # → blast saw no declined-row and emailed the artist back. We must
        # preserve a row with offer_declined=1 in gig_waitlist so the blast
        # exclusion subquery finds them.
        if _from_offered_table:
            # Active offer lived in waitlist_offered; tear it down, then
            # insert/upsert a declined marker into gig_waitlist.
            db.execute(text("DELETE FROM waitlist_offered WHERE offer_token = :tok"), {"tok": token})
            _existing = db.execute(
                text("SELECT id FROM gig_waitlist WHERE gig_id = :gid AND artist_id = :aid"),
                {"gid": row["gig_id"], "aid": row["artist_id"]}
            ).first()
            if _existing:
                db.execute(
                    text("UPDATE gig_waitlist SET offer_declined = 1 WHERE id = :wid"),
                    {"wid": _existing[0]}
                )
            else:
                db.execute(
                    text("INSERT INTO gig_waitlist (gig_id, artist_id, offer_declined, created_at) VALUES (:gid, :aid, 1, CURRENT_TIMESTAMP)"),
                    {"gid": row["gig_id"], "aid": row["artist_id"]}
                )
        elif row["id"]:
            # Row still in gig_waitlist — flag declined instead of deleting.
            db.execute(
                text("UPDATE gig_waitlist SET offer_declined = 1, offer_sent = 0, offer_expires_at = NULL WHERE id = :wid"),
                {"wid": row["id"]}
            )
        db.commit()
        # Clear the in-app "Waitlist Spot Available" notification for this artist
        _clear_waitlist_offer_notification(db, row["gig_id"], row["artist_id"])
        advance_waitlist_offer(db, row["gig_id"])
        return _splash(
            "👋", "No Problem!",
            "You've been removed from this waitlist. We'll keep you in mind for future gigs at this venue.",
            base_url, artist_id=row["artist_id"]
        )

    if action == "book":
        # DO NOT delete waitlist_offered yet — keep the row so:
        # 1. _has_active_waitlist remains true (venue calendar stays in waitlist mode, not amber blast)
        # 2. The decline link in the email stays valid if artist changes their mind
        # 3. The artist can still be shown the correct modal on the calendar
        # Cleanup happens in the booking endpoint when artist actually completes the booking.
        artist_id = row["artist_id"]
        # Clear the "Waitlist Spot Available" Activity Center notification —
        # they've consumed the offer (by accepting). Whether or not they
        # complete the booking flow, the notification has served its purpose.
        _clear_waitlist_offer_notification(db, row["gig_id"], artist_id)
        url = f"{base_url}/app/artist-book-gigs.html?artist_id={artist_id}&open_gig={row['gig_id']}&waitlist_token={token}"
        return RedirectResponse(url=url, status_code=302)

    return _splash("❓", "Unknown Action", "Something went wrong. Please return to your calendar.", base_url,
                   artist_id=row["artist_id"])


# ─── NOTIFY WAITLIST (called internally when gig re-opens) ───────────────────

def cleanup_gig_waitlist(db, gig_id: int):
    """Remove all waitlist entries for a gig (called when gig is deleted or fully cancelled)."""
    try:
        db.execute(
            text("DELETE FROM gig_waitlist WHERE gig_id = :gid"),
            {"gid": gig_id}
        )
        db.commit()
        logger.info(f"Cleared waitlist for deleted/cancelled gig {gig_id}")
    except Exception as e:
        logger.error(f"cleanup_gig_waitlist error for gig {gig_id}: {e}")


def notify_waitlist(db, gig_id: int):
    """
    When a gig opens up, send sequential offers to waitlisted artists.
    Within 36h: 2-hour window per artist. Otherwise: 24-hour window.
    Blast fires only after all waitlisted artists have passed.
    """
    # 2026-11-24, the owner: *"no artists should get notifications about
    # anything until venue is active."* Every offer here carries an
    # accept link to the gig, and `block_gig_if_venue_hidden` refuses an
    # artist-facing read of a hidden venue's gig -- so the mail would
    # land on a page the act cannot open.
    #
    # Rows CAN exist at a hidden venue: an artist joins a waitlist while
    # the venue is live, the venue then switches itself off. The rows are
    # left alone -- they are the act's own standing interest and the
    # rotation resumes when the venue comes back -- but nothing goes out
    # meanwhile.
    #
    # Falls OPEN on a lookup error, like every other gate on this rule.
    try:
        from backend.services.gig_visibility import venue_is_live as _gv_vil
        _vrow = db.execute(
            text("SELECT venue_id FROM gigs WHERE id = :g"),
            {"g": gig_id}).first()
        if _vrow and not _gv_vil(db, int(_vrow[0])):
            logger.info("[WAITLIST] gig %s is at a venue that is not live; "
                        "no offer goes out", gig_id)
            return None
    except Exception as _live_err:
        logger.warning("[WAITLIST] live check fell open for gig %s: %s",
                       gig_id, _live_err)

    try:
        # Reset offer cycle state so offers can be re-sent after a new cancellation.
        # Only reset offer_sent/token/expiry — NOT offer_declined.
        # Artists who explicitly said "Not Available" stay excluded from future offers.
        db.execute(
            text("""UPDATE gig_waitlist
                     SET offer_sent=0, offer_token=NULL, offer_expires_at=NULL
                     WHERE gig_id=:gid AND (offer_declined=0 OR offer_declined IS NULL)"""),
            {"gid": gig_id}
        )
        db.commit()
        # Verify reset worked
        _check = db.execute(text("SELECT COUNT(*) FROM gig_waitlist WHERE gig_id=:gid AND offer_sent=0"), {"gid": gig_id}).scalar()
        logger.info(f"[NOTIFY_WAITLIST] After reset: {_check} entries with offer_sent=0 for gig {gig_id}")

        gig = db.execute(
            text("""
                SELECT g.*, v.venue_name, v.id as venue_id, v.city, v.state,
                       v.latitude as venue_lat, v.longitude as venue_lng,
                       COALESCE(ven.radius_miles, 20) as blast_radius_miles
                FROM gigs g
                LEFT JOIN venues v ON v.id = g.venue_id
                LEFT JOIN venue_email_notifications ven ON ven.venue_id = g.venue_id AND ven.notification_key = 'radius_blast'
                WHERE g.id = :gid
            """),
            {"gid": gig_id}
        ).mappings().first()

        if not gig:
            return

        # Decide: sequential offer vs. immediate blast
        gig_date_str = str(gig.get("date", ""))
        start_time_str = str(gig.get("start_time", "00:00"))
        try:
            gig_dt = datetime.fromisoformat(f"{gig_date_str}T{start_time_str}")
        except Exception:
            gig_dt = _get_platform_now(db) + timedelta(days=7)

        hours_until = (gig_dt - _get_platform_now(db)).total_seconds() / 3600

        # Always send sequential offer to waitlisted artists first.
        # If within 36h, use a 2-hour window per artist instead of 24h.
        # The blast fires only after all waitlist artists have passed.
        _send_sequential_offer(db, gig_id, gig, hours_until=hours_until)

    except Exception as e:
        logger.error(f"notify_waitlist error for gig {gig_id}: {e}")


def _build_open_slots_html(db, gig_id: int, gig: dict) -> str:
    """Build HTML rows for open slots only — used in waitlist offer emails."""
    try:
        from sqlalchemy import text as _st
        from backend.services.notification_service import format_time_12hr as _fmt
        slots = db.execute(_st("""
            SELECT slot_number, start_time, end_time, pay, artist_type,
                   deal_type, door_pct, guarantee_cents, band_formats,
                   pay_solo, pay_duo, pay_trio, pay_full_band
            FROM gig_slots WHERE gig_id=:gid AND status='open' ORDER BY slot_number
        """), {"gid": gig_id}).mappings().all()
        if not slots:
            return ""
        sl = [dict(s) for s in slots]
        # RAW, not `float(... or 0)` (2026-11-20). This is the only one of
        # eight `fallback_pay=` call sites that pre-coerced, and a zero
        # fallback makes `format_slot_pay_summary`'s `pay_raw is None` test
        # unreachable -- so the chokepoint that answers TBD could never
        # answer it here.
        gp = gig.get("pay")
        ROW = '<tr><td style="padding:6px 0;font-size:14px;color:#6b7280;width:130px;">{label}</td><td style="padding:6px 0;font-size:14px;color:{color};font-weight:{weight};">{value}</td></tr>'
        SEP = '<tr><td colspan="2" style="padding:6px 0;border-top:1px solid #e5e7eb;"></td></tr>'
        HDR = '<tr><td colspan="2" style="padding:8px 0 4px 0;font-size:13px;font-weight:700;color:#374151;">Slot {num}</td></tr>'
        html = ""
        for i, s in enumerate(sl):
            if i > 0: html += SEP
            if len(sl) > 1: html += HDR.format(num=s.get("slot_number") or (i+1))
            t0 = _fmt(s.get("start_time") or "")
            t1 = _fmt(s.get("end_time") or "")
            html += ROW.format(label="Time", color="#111827", weight="500", value=f"{t0} \u2013 {t1}" if t1 else t0)
            # Door-deal aware: "$50 guarantee + 20% of door" for door slots,
            # "$60.00" for flat. format_pay_summary_with_sign returns the
            # right string and includes the leading "$".
            from backend.services.email_dispatch import format_pay_summary_with_sign as _fpay
            pay_display = _fpay(s, fallback_pay=gp)
            # Per-lineup pricing: this table is built with no particular
            # artist in scope, so it shows the RANGE the gig can settle at.
            # A lone "$200" here is the figure that makes a full band move
            # on, which is the whole reason the ladder exists.
            if (s.get("deal_type") or "flat").lower() != "door":
                _rng = _gp.range_text(gig, slot_row=s)
                if _rng:
                    pay_display = _rng
            html += ROW.format(label="Pay", color="#059669", weight="600", value=pay_display)
            at = s.get("artist_type") or gig.get("artist_type") or ""
            if at: html += ROW.format(label="Type", color="#111827", weight="500", value=at)
        return html
    except Exception as e:
        logger.warning(f"_build_open_slots_html error gig {gig_id}: {e}")
        return ""


def _send_sequential_offer(db, gig_id: int, gig, hours_until: float = 999):
    """Send an exclusive offer to the top unnotified artist on the waitlist.
    Offer window is tiered: >36h=24h, 36h-4h=2h, <4h=30min.

    Defense-in-depth (Jun 2026): excludes source='hold' rows so the
    legacy cancellation-waitlist email + 'waitlist_offer' Activity
    Center notification never fire for hold-feature rows. Hold
    advancement runs through services/gig_hold.send_next_hold_offer
    which uses the proper 'hold_offer_artist' template.
    """
    try:
        # Find the top artist who hasn't been offered yet and hasn't declined
        entry = db.execute(
            text("""
                SELECT w.id, w.artist_id, a.name as artist_name, u.email, u.id as user_id
                FROM gig_waitlist w
                JOIN artists a ON a.id = w.artist_id
                JOIN users u ON u.id = a.user_id
                WHERE w.gig_id = :gid
                  AND (w.offer_sent = 0 OR w.offer_sent IS NULL)
                  AND (w.offer_declined = 0 OR w.offer_declined IS NULL)
                  AND (w.source IS NULL OR w.source = 'cancellation')
                ORDER BY w.id ASC
                LIMIT 1
            """),
            {"gid": gig_id}
        ).mappings().first()

        if not entry:
            logger.info(f"[WAITLIST] No more waitlisted artists for gig {gig_id} — exhausted, firing blast")

            # Check venue's radius blast setting BEFORE firing, so email can report accurately
            venue_id = gig.get("venue_id")
            radius_notif = db.execute(
                text("SELECT enabled, radius_miles FROM venue_email_notifications WHERE venue_id = :vid AND notification_key = 'radius_blast'"),
                {"vid": venue_id}
            ).mappings().first()
            radius_enabled = (radius_notif is None) or bool(radius_notif.get("enabled", True))
            radius_miles = int((radius_notif and radius_notif.get("radius_miles")) or 20) if radius_enabled else 0
            logger.info(f"[WAITLIST] radius_enabled={radius_enabled}, radius_miles={radius_miles}, venue_id={venue_id}")

            # Find the artist who cancelled — stored directly on the gig row
            try:
                cancelled_artist_id = db.execute(
                    text("SELECT last_cancelled_artist_id FROM gigs WHERE id = :gid"),
                    {"gid": gig_id}
                ).scalar()
            except Exception:
                cancelled_artist_id = None  # column may not exist yet on older deployments
            logger.info(f"[WAITLIST] cancelled_artist_id={cancelled_artist_id} (excluded from blast)")

            try:
                from backend.routes.gigs import fire_cancelled_gig_blast
                # `skip_waitlist_check=True`: we are HERE because the
                # waitlist was just found exhausted, so asking again is
                # both redundant and the back-edge of the loop described
                # in `_has_active_waitlist`. Independently sufficient to
                # break that cycle; both fixes are in because each is
                # right on its own terms.
                fire_cancelled_gig_blast(db, gig_id, venue_id,
                                         exclude_artist_id=cancelled_artist_id,
                                         skip_waitlist_check=True)
            except Exception as blast_err:
                logger.error(f"[WAITLIST] Post-waitlist-exhausted blast error: {blast_err}", exc_info=True)

            # Email the venue explaining what happened (within 14 days of gig date)
            try:
                gig_date_str = str(gig.get("date", ""))[:10]
                start_time_str = str(gig.get("start_time", "00:00"))
                # Use platform now (correct timezone) for all comparisons
                _now_platform = _get_platform_now(db).replace(tzinfo=None)
                gig_dt = datetime.fromisoformat(f"{gig_date_str}T{start_time_str[:5]}")
                # days_away from platform perspective (not raw UTC server date)
                _days_away = (gig_dt.date() - _now_platform.date()).days
                hours_until = max(0.0, (gig_dt - _now_platform).total_seconds() / 3600)
                # Send for gigs up to 14 days away OR same day (even if start time just passed)
                logger.info(f"[WAITLIST] gig_dt={gig_dt}, now_platform={_now_platform}, days_away={_days_away}, hours_until={hours_until:.1f}, will_email={-1 <= _days_away <= 14}")
                if -1 <= _days_away <= 14:
                    _send_waitlist_exhausted_email(db, gig_id, gig, hours_until,
                                                   radius_enabled=radius_enabled,
                                                   radius_miles=radius_miles)
            except Exception as _wee:
                logger.warning(f"[WAITLIST] waitlist_exhausted_email error: {_wee}", exc_info=True)
            return

        from backend.email_service import EmailService
        from backend.services.email_dispatch import format_email_date
        from backend.services.notification_service import format_time_12hr

        token = secrets.token_urlsafe(32)
        offer_hours = _offer_hours_for_gig(hours_until)
        expires_at = datetime.now(timezone.utc) + timedelta(hours=offer_hours)

        db.execute(
            text("""UPDATE gig_waitlist
                    SET offer_sent = 1, offer_sent_at = CURRENT_TIMESTAMP,
                        offer_expires_at = :exp, offer_token = :tok, notified = 1, notified_at = CURRENT_TIMESTAMP
                    WHERE id = :wid"""),
            {"exp": expires_at.isoformat(), "tok": token, "wid": entry["id"]}
        )
        db.commit()

        base_url = db.execute(
            text("SELECT setting_value FROM platform_settings WHERE setting_key = 'site_url'")
        ).scalar() or "https://gigsfill.com"

        # Use the highest open-slot pay as the base (for multi-slot gigs where slots may
        # have different pay rates than the gig-level pay field).
        try:
            _slot_pay = db.execute(
                text("SELECT MAX(pay) FROM gig_slots WHERE gig_id=:gid AND status='open'"),
                {"gid": gig_id}
            ).scalar()
            # `first_stated`: the old `float(a or 0) or float(b or 0)`
            # chain let a slot's real ZERO fall through to the gig's figure
            # AND printed "$0.00" when neither stated anything.
            gig_base_pay = _gp.first_stated(_slot_pay, gig.get("pay"))
        except Exception:
            gig_base_pay = _gp.first_stated(gig.get("pay"))
        # Apply per-artist pay override: use MAX(slot_pay, override) only when override is actually set
        # AND the relationship is approved (revoked/denied still carry the old override columns).
        # If pay_dollars_override IS NULL the venue has not set an override — use slot pay as-is.
        try:
            _ov = db.execute(
                text("""SELECT pay_dollars_override, pay_cents_override
                        FROM preferred_artists WHERE venue_id=:vid AND artist_id=:aid AND status='approved'"""),
                {"vid": gig.get("venue_id"), "aid": entry["artist_id"]}
            ).mappings().first()
            if (_ov and _ov["pay_dollars_override"] is not None
                    and gig_base_pay is not None):
                override_pay = float(_ov["pay_dollars_override"]) + float(_ov["pay_cents_override"] or 0) / 100
                pay = max(float(gig_base_pay), override_pay)
            else:
                pay = gig_base_pay
        except Exception:
            pay = gig_base_pay
        end_time_str = format_time_12hr(gig.get("end_time")) if gig.get("end_time") else ""
        book_url = f"{base_url}/api/waitlist/respond?token={token}&action=book"
        decline_url = f"{base_url}/api/waitlist/respond?token={token}&action=decline"

        _wl_slots_html = _build_open_slots_html(db, gig_id, gig)
        logger.info(f"[OFFER] gig_id={gig_id} slots_html_len={len(_wl_slots_html)} preview={_wl_slots_html[:80] if _wl_slots_html else 'EMPTY'}")

        email_service = EmailService(db)
        variables = {
            **_gp.email_lineup_vars(db, gig_id, artist_id=entry["artist_id"]),
            "artist_name": entry["artist_name"] or "Artist",
            "venue_name": gig.get("venue_name") or "the venue",
            "date": format_email_date(gig.get("date", "")),
            "start_time": format_time_12hr(gig.get("start_time")),
            "end_time": end_time_str,
            # TBD when nothing states a figure; the template prepends the
            # "$" and `strip_dollar_before_tbd` removes it for this value.
            "pay": (_gp.PAY_TBD if pay is None else f"{float(pay):,.2f}"),
            "title": gig.get("title") or "",
            "artist_type": gig.get("artist_type") or "",
            "book_url": book_url,
            "decline_url": decline_url,
            "expires_hours": "30 minutes" if offer_hours < 1 else f"{int(offer_hours)} hour{'s' if offer_hours != 1 else ''}",
            "offer_deadline": _format_deadline(expires_at, db, venue_id=gig.get("venue_id")),
            "booking_url": book_url,
            "slots_html": _wl_slots_html,
        }
        # Every address on the act, each with its own user id -- see
        # `_artist_addresses`, which holds both halves of this and the
        # reasons they are easy to get wrong (Jun 2026 audit for the
        # addresses, 2026-11-30 for the ids).
        _wl_emails = _artist_addresses(db, entry["artist_id"],
                                       entry["email"], entry["user_id"])
        for _wto in _wl_emails:
            # `user_id` is not bookkeeping: `send_notification_email` calls
            # `user_has_email_enabled(user_id, type)` with it. Passing
            # `entry["user_id"]` -- the act's owner -- for every copy meant
            # one person's preference answered for the whole act, in both
            # directions: an owner who had switched waitlist offers off
            # silenced the offer for bandmates who had not, and a bandmate
            # who had switched them off was mailed anyway (2026-11-30). The
            # recipient's own id is the only one that can answer.
            email_service.send_notification_email(
                user_email=_wto["email"],
                user_id=_wto["user_id"],
                notification_type="waitlist_offer",
                variables=variables,
                # ARTIST-facing: the demo guard. A demo venue's
                # cancellation must not offer a real act a slot at a room
                # that does not exist. See `services/demo_mail`.
                venue_id=gig.get("venue_id"),
            )

        # Preserve token so respond_to_offer still works after row deletion
        db.execute(
            text("""INSERT OR IGNORE INTO waitlist_offered
                    (gig_id, artist_id, user_id, offer_token, offer_expires_at)
                    VALUES (:gig, :aid, :uid, :tok, :exp)"""),
            {"gig": gig_id, "aid": entry["artist_id"],
             "uid": entry["user_id"], "tok": token, "exp": expires_at.isoformat()}
        )

        # Remove from visible waitlist immediately — artist has been notified
        db.execute(
            text("DELETE FROM gig_waitlist WHERE id = :wid"),
            {"wid": entry["id"]}
        )
        db.commit()

        # Add Activity Center notification for the artist
        try:
            from backend.services.email_dispatch import format_email_date
            _deadline_display = _format_deadline(expires_at, db, venue_id=gig.get("venue_id"))
            _deadline_phrase = (
                f"You have until {_deadline_display} to book it!"
                if _deadline_display else f"You have {offer_hours} hours to book it!"
            )
            _gig_date = format_email_date(gig.get("date", ""))
            _venue = gig.get("venue_name") or "the venue"
            # The whole ACT (2026-11-30). The email above has fanned out
            # over the act's entity_users since the Jun 2026 audit and
            # this row went to `gig_waitlist.user_id`, the owner -- so the
            # bandmate who was mailed "you have 24 hours" had nothing on
            # the page they would book it from.
            _nsvc_wl.notify_artist_team(
                db, entry["artist_id"], "waitlist_offer",
                f"⚡ Waitlist Spot Available — {_venue}",
                (f"You're next on the waitlist for a gig at {_venue} on {_gig_date}. "
                 f"{_deadline_phrase} "
                 f"Check your email for the Book / Decline links."),
                gig_id=gig_id, venue_id=gig.get("venue_id"))
            db.commit()
        except Exception as _ne:
            logger.warning(f"Could not create waitlist notification: {_ne}")

        logger.info(f"Sent sequential waitlist offer to artist {entry['artist_id']} for gig {gig_id}, expires {expires_at}")

    except Exception as e:
        logger.error(f"_send_sequential_offer error for gig {gig_id}: {e}")


def _send_waitlist_exhausted_email(db, gig_id: int, gig, hours_until: float,
                                    radius_enabled: bool = False, radius_miles: int = 20):
    """Email the venue + create Activity Center notification when waitlist exhausted.
    Explains what was automatically done (preferred blasted, radius blasted if enabled)."""
    try:
        from backend.email_service import EmailService
        from backend.services.email_dispatch import format_email_date
        from backend.services.notification_service import format_time_12hr, create_notification
        from backend.utils import get_all_entity_users

        venue_id = gig.get("venue_id")
        venue_name = gig.get("venue_name") or "Your Venue"
        gig_date = format_email_date(str(gig.get("date", "")))
        # BUG FIX (Jul 2026 audit): pull the times from the FIRST OPEN slot,
        # not the gig-umbrella window. Waitlist-exhausted fires because the
        # venue still has ≥1 unfilled slot; showing "7-11pm" (umbrella) when
        # the actual unfilled slot is "9-11pm" was misleading. Fall back to
        # gig-level times if no open slot found (defensive — this callback
        # shouldn't fire in that case anyway).
        try:
            from sqlalchemy import text as _wt_time
            _open_slot = db.execute(_wt_time("""
                SELECT start_time, end_time FROM gig_slots
                WHERE gig_id = :gid AND status = 'open'
                ORDER BY slot_number ASC LIMIT 1
            """), {"gid": gig_id}).mappings().first()
        except Exception:
            _open_slot = None
        _st_src = (_open_slot or {}).get("start_time") or gig.get("start_time", "")
        _et_src = (_open_slot or {}).get("end_time")   or gig.get("end_time")
        start_time = format_time_12hr(_st_src)
        end_time = _et_src
        end_time_str = f" – {format_time_12hr(end_time)}" if end_time else ""
        # FIX (May 2026): format hours_until as human-readable "X hours and Y minutes"
        # instead of "3.9 hours". Handles edge cases (<1hr → just minutes, exact hours → no minutes).
        # Template was updated to remove the trailing " hours" — this string is now self-contained.
        _h_total_minutes = max(0, int(round(hours_until * 60)))
        _h_hrs  = _h_total_minutes // 60
        _h_mins = _h_total_minutes % 60
        if _h_hrs <= 0:
            hours_display = f"{_h_mins} minute{'s' if _h_mins != 1 else ''}"
        elif _h_mins <= 0:
            hours_display = f"{_h_hrs} hour{'s' if _h_hrs != 1 else ''}"
        else:
            hours_display = f"{_h_hrs} hour{'s' if _h_hrs != 1 else ''} and {_h_mins} minute{'s' if _h_mins != 1 else ''}"

        # Build blast summary for email
        if radius_enabled:
            blast_summary = f"We've already notified all of your preferred artists and all artists within {radius_miles} miles of your venue."
            radius_line = f"✅ All artists within {radius_miles} miles notified"
        else:
            blast_summary = "We've already notified all of your preferred artists. Radius blasting is not enabled for your venue."
            radius_line = "ℹ️ Radius blast not enabled (update in Email Settings)"

        # Build slots_html for multi-slot gigs
        try:
            from sqlalchemy import text as _wt
            # artist_id + booked_lineup so a BOOKED slot can say so: this
            # list is every slot, not just the open ones, and `range_text`
            # has to be able to tell. Without them the row says nothing and
            # a slot booked at $15.00 printed the gig's "$5.00 - $10.00".
            _open_slots = db.execute(_wt("""
                SELECT slot_number, start_time, end_time, pay, artist_type, band_formats, styles, status,
                       artist_id, booked_lineup,
                       pay_solo, pay_duo, pay_trio, pay_full_band
                FROM gig_slots WHERE gig_id=:gid ORDER BY slot_number
            """), {"gid": gig_id}).mappings().all()
            _slot_list = [dict(s) for s in _open_slots] if _open_slots else []
            _gig_pay = float(gig.get("pay") or 0)
            _at = gig.get("artist_type") or ""
            _slots_html = ""
            ROW = '<tr><td style="padding:6px 0;font-size:14px;color:#6b7280;width:130px;">{label}</td><td style="padding:6px 0;font-size:14px;color:{color};font-weight:{weight};">{value}</td></tr>'
            SEP = '<tr><td colspan="2" style="padding:6px 0;border-top:1px solid #e5e7eb;"></td></tr>'
            HDR = '<tr><td colspan="2" style="padding:8px 0 4px 0;font-size:13px;font-weight:700;color:#374151;">Slot {num}</td></tr>'
            for i, s in enumerate(_slot_list):
                if i > 0: _slots_html += SEP
                if len(_slot_list) > 1:
                    _slots_html += HDR.format(num=s.get("slot_number") or (i+1))
                t0 = format_time_12hr(s.get("start_time") or "")
                t1 = format_time_12hr(s.get("end_time") or "")
                _slots_html += ROW.format(label="Time", color="#111827", weight="500", value=f"{t0} \u2013 {t1}" if t1 else t0)
                _pay_txt = (_gp.range_text(gig, slot_row=s)
                            or _gp.pay_text(_gp.first_stated(
                                s.get("pay"), _gig_pay)))
                _slots_html += ROW.format(label="Pay", color="#059669", weight="600", value=_pay_txt)
        except Exception as _she:
            _slots_html = ""
            logger.warning(f"slots_html build failed in exhausted email: {_she}")

        email_service = EmailService(db)
        venue_users = get_all_entity_users(db, "venue", venue_id)
        _exhausted_sent = set()
        for vu in venue_users:
            if not vu.get("email") or vu["email"] in _exhausted_sent:
                continue
            _exhausted_sent.add(vu["email"])
            try:
                # Bypass preferences — venue must always receive this summary
                from backend.email_service import _smtp_send as _we_smtp
                from email.mime.multipart import MIMEMultipart as _WM
                from email.mime.text import MIMEText as _WT
                from email.utils import formataddr as _wefa

                _we_vars = {
                    # Act type + lineup, like every other gig email.
                    # No artist here: the hold ran out, so this names
                    # the lineups the gig is still open to.
                    **_gp.email_lineup_vars(db, gig_id),
                    "venue_name":    venue_name,
                    "venue_id":      str(venue_id),
                    "gig_id":        str(gig_id),
                    "date":          gig_date,
                    "start_time":    start_time,
                    "end_time_str":  end_time_str,
                    "hours_until":   hours_display,
                    "blast_summary": blast_summary,
                    "radius_line":   radius_line,
                    "slots_html":    _slots_html,
                }
                tpl = email_service.get_template("waitlist_exhausted_venue")
                if tpl and email_service.enabled:
                    subj = email_service.render_template(tpl['subject'], _we_vars)
                    body = email_service.render_template(tpl['body'], _we_vars)
                    msg = _WM("alternative")
                    msg['Subject'] = subj
                    msg['From'] = _wefa((email_service.from_name, email_service.from_email)) if email_service.from_name else email_service.from_email
                    msg['To'] = vu["email"]
                    msg['X-Mailer'] = 'GigsFill'
                    msg.attach(_WT(body, 'html'))
                    _we_smtp(email_service.smtp_server, email_service.smtp_port,
                             email_service.smtp_username, email_service.smtp_password, msg)
                else:
                    email_service.send_notification_email(
                        user_email=vu["email"], user_id=vu["user_id"],
                        notification_type="waitlist_exhausted_venue", variables=_we_vars)
                logger.info(f"Sent waitlist_exhausted_venue email to {vu['email']} for gig {gig_id}")
            except Exception as _se:
                logger.warning(f"waitlist_exhausted send failed for {vu.get('email')}: {_se}")

            # Activity Center notification — inform venue what happened, no action needed
            ac_message = (
                f"Your {start_time}{end_time_str} gig on {gig_date} had a cancellation and the waitlist "
                f"was exhausted. {blast_summary} The gig is still open."
            )
            try:
                # Verify gig_id exists before inserting (FK constraint)
                _gig_exists = db.execute(
                    text("SELECT 1 FROM gigs WHERE id = :gid"), {"gid": gig_id}
                ).first()
                create_notification(
                    db,
                    user_id=vu["user_id"],
                    notification_type="waitlist_exhausted_venue",
                    title="⚠️ Gig Unfilled — Artists Notified",
                    message=ac_message,
                    gig_id=gig_id if _gig_exists else None,
                    venue_id=venue_id,
                    entity_type="venue", entity_id=venue_id
                )
            except Exception as _ne:
                try:
                    db.rollback()
                except Exception:
                    pass
                logger.warning(f"Activity Center notification failed for venue {venue_id}: {_ne}")

    except Exception as e:
        logger.error(f"_send_waitlist_exhausted_email error gig {gig_id}: {e}")


def advance_waitlist_offer(db, gig_id: int):
    """Called when the current offer is declined or expires. Moves to next artist."""
    logger.info(f"[WAITLIST] advance_waitlist_offer called for gig {gig_id}")
    try:
        gig = db.execute(
            text("""
                SELECT g.*, v.venue_name, v.city, v.state,
                       v.latitude as venue_lat, v.longitude as venue_lng
                FROM gigs g LEFT JOIN venues v ON v.id = g.venue_id
                WHERE g.id = :gid
            """),
            {"gid": gig_id}
        ).mappings().first()
        if not gig:
            logger.warning(f"[WAITLIST] advance_waitlist_offer: gig {gig_id} not found")
            return

        # A venue that books its own line-up has no offer rotation to
        # advance (2026-11-21). The gate goes HERE rather than only on the
        # two candidate queries below, because an empty candidate set does
        # not mean "nothing to do" in this function -- it means EXHAUSTED,
        # which mails the venue "Gig Unfilled - Artists Notified" and fires
        # the cancellation blast. Filtering the queries alone would have
        # swapped a wrong offer email for a wrong exhausted email plus a
        # blast, which is the shape of the ~196-email loop recorded in
        # `services/booking_mode`'s docstring.
        #
        # Reached from `leave_waitlist`: an act withdrawing its own
        # availability called this on every mode.
        try:
            from backend.services import booking_mode as _bm_adv
            if _bm_adv.venue_books(db, gig.get("venue_id")):
                logger.info("[WAITLIST] advance_waitlist_offer: gig %s is at "
                            "a venue_books venue; no rotation to advance",
                            gig_id)
                return
        except Exception as _me:
            # Falls through to the normal rotation on a lookup failure, the
            # same direction `block_direct_booking` falls. The candidate
            # queries below also exclude availability rows, so the worst
            # case here is the exhausted branch, not an offer to an act
            # that only said it was free.
            logger.warning("[WAITLIST] advance_waitlist_offer: mode lookup "
                           "failed for gig %s: %s", gig_id, _me)
        logger.info(f"[WAITLIST] advance_waitlist_offer: gig {gig_id} date={gig.get('date')} status={gig.get('status')}")
        gig_date_str = str(gig.get("date", ""))
        start_time_str = str(gig.get("start_time", "00:00"))
        try:
            gig_dt = datetime.fromisoformat(f"{gig_date_str}T{start_time_str}")
        except Exception:
            gig_dt = _get_platform_now(db) + timedelta(days=7)
        hours_until = (gig_dt - _get_platform_now(db)).total_seconds() / 3600
        logger.info(f"[WAITLIST] advance_waitlist_offer: hours_until={hours_until:.1f}")
        _send_sequential_offer(db, gig_id, gig, hours_until=hours_until)
    except Exception as e:
        logger.error(f"[WAITLIST] advance_waitlist_offer error: {e}", exc_info=True)


def _blast_waitlist_and_nearby(db, gig_id: int, gig, hours_until: float):
    """<36hrs: Send sequential offer to waitlisted artist (tiered: 2h or 30min window) AND blast preferred/nearby artists."""
    try:
        from backend.email_service import EmailService
        from backend.services.email_dispatch import format_email_date
        from backend.services.notification_service import format_time_12hr

        email_service = EmailService(db)
        base_url = db.execute(
            text("SELECT setting_value FROM platform_settings WHERE setting_key = 'site_url'")
        ).scalar() or "https://gigsfill.com"
        # Raw: the senders below decide what an absence means, and
        # `float(... or 0)` here made every one of them say "$0.00".
        gig_base_pay = gig.get("pay")
        end_time_str = format_time_12hr(gig.get("end_time")) if gig.get("end_time") else ""

        notified_ids = set()

        def _get_effective_pay(artist_id):
            # Override only applies when status='approved' (revoked/denied rows still
            # carry the override columns from before they lost preferred status).
            try:
                _ov = db.execute(
                    text("""SELECT COALESCE(pay_dollars_override,0) + COALESCE(pay_cents_override,0)/100.0 as op
                            FROM preferred_artists WHERE venue_id=:vid AND artist_id=:aid AND status='approved'"""),
                    {"vid": gig.get("venue_id"), "aid": artist_id}
                ).mappings().first()
                # An override is a MAX over a figure, so it cannot rescue
                # an absent base -- `_get_pay_display` answers TBD before
                # reaching here when nothing is stated.
                _b = float(_gp.first_stated(gig_base_pay) or 0)
                return max(_b, float(_ov["op"] or 0)) if _ov else _b
            except Exception:
                return float(_gp.first_stated(gig_base_pay) or 0)

        def _get_pay_display(artist_id):
            """Return a template-ready pay string (no leading "$" — template
            prepends one). Returns door deal terms when the first open slot
            uses door split, otherwise the override-aware flat pay."""
            try:
                from backend.services.email_dispatch import format_slot_pay_summary as _fpa
                _slot = db.execute(
                    text("""SELECT pay, deal_type, door_pct, guarantee_cents,
                                   artist_type, band_formats,
                                   pay_solo, pay_duo, pay_trio, pay_full_band
                            FROM gig_slots
                            WHERE gig_id = :gid AND status = 'open'
                            ORDER BY slot_number ASC LIMIT 1"""),
                    {"gid": gig_id}
                ).mappings().first()
                if _slot and (_slot.get("deal_type") or "").lower() == "door":
                    return _fpa(dict(_slot), fallback_pay=gig_base_pay)
                # Per-lineup pricing: a waitlist offer is addressed to ONE
                # artist, so quote the rung they would be paid. Needs the
                # gig's ladder and the artist's declared lineups; both are
                # one small read on a path that already does several.
                _g = db.execute(
                    text("""SELECT id, pay, artist_type, band_formats,
                                   pay_solo, pay_duo, pay_trio, pay_full_band
                              FROM gigs WHERE id = :gid"""),
                    {"gid": gig_id}).mappings().first()
                _a = db.execute(
                    text("SELECT id, band_formats FROM artists WHERE id = :aid"),
                    {"aid": artist_id}).mappings().first()
                if _g:
                    _eff = _get_effective_pay(artist_id)
                    _base = float(_g.get("pay") or 0)
                    _q, _ = _gp.quote_for_artist(
                        dict(_g), dict(_a or {}), slot_row=dict(_slot or {}),
                        override_dollars=(_eff if _eff > _base else None))
                    if _q:
                        return _gp.quote_without_leading_sign(_q)
            except Exception:
                pass
            # TBD, with no "$": the template prepends one, and
            # `email_service.strip_dollar_before_tbd` removes it for this
            # value. `_get_effective_pay` ends in a coercion, so the
            # absence has to be detected before it.
            if _gp.first_stated(gig_base_pay) is None:
                return _gp.PAY_TBD
            return f"{_get_effective_pay(artist_id):,.2f}"

        # Step 1: Send sequential OFFER (with 24hr book/decline links) to the top waitlisted artist
        # This sets offer_sent=1 so has_active_waitlist=1 → red blinking bubble on calendar
        waitlist_entry = db.execute(
            text("""
                SELECT w.id, w.artist_id, a.name as artist_name, u.email, u.id as user_id
                FROM gig_waitlist w
                JOIN artists a ON a.id = w.artist_id
                JOIN users u ON u.id = a.user_id
                WHERE w.gig_id = :gid
                  AND (w.offer_sent = 0 OR w.offer_sent IS NULL)
                  AND (w.offer_declined = 0 OR w.offer_declined IS NULL)
                  -- 2026-11-21: NOT an availability row. `booking_mode`'s
                  -- own docstring claimed "the auto-offer sender
                  -- (routes/waitlist.py) ... skips an 'availability' row
                  -- by construction" -- it did not. This is that sender,
                  -- and it had no source filter at all, so at a
                  -- `venue_books` venue the FIRST act to say "I can play"
                  -- was the top candidate here.
                  --
                  -- Reachable in two clicks and live until today: two acts
                  -- mark themselves available, one changes their mind, and
                  -- `leave_waitlist` calls `advance_waitlist_offer`. The
                  -- other act would have been emailed "You're next on the
                  -- waitlist" with a 24-hour book-it-yourself link, at a
                  -- venue whose whole mode is that artists cannot book --
                  -- and `offer_sent = 1` would have been written onto the
                  -- availability row, so the venue's own availability
                  -- board would then show it as an offer in flight.
                  AND COALESCE(w.source, '') != 'availability'
                ORDER BY w.id ASC
                LIMIT 1
            """),
            {"gid": gig_id}
        ).mappings().first()

        if waitlist_entry:
            import secrets
            token = secrets.token_urlsafe(32)
            _blast_offer_hours = _offer_hours_for_gig(hours_until)
            expires_at = datetime.now(timezone.utc) + timedelta(hours=_blast_offer_hours)
            db.execute(
                text("""UPDATE gig_waitlist
                        SET offer_sent = 1, offer_sent_at = CURRENT_TIMESTAMP,
                            offer_expires_at = :exp, offer_token = :tok,
                            notified = 1, notified_at = CURRENT_TIMESTAMP
                        WHERE id = :wid"""),
                {"exp": expires_at.isoformat(), "tok": token, "wid": waitlist_entry["id"]}
            )
            db.commit()

            pay_display = _get_pay_display(waitlist_entry["artist_id"])
            book_url = f"{base_url}/api/waitlist/respond?token={token}&action=book"
            decline_url = f"{base_url}/api/waitlist/respond?token={token}&action=decline"

            email_service.send_notification_email(
                user_email=waitlist_entry["email"],
                user_id=waitlist_entry["user_id"],
                notification_type="waitlist_offer",
                variables={
                    **_gp.email_lineup_vars(db, gig_id,
                                            artist_id=waitlist_entry["artist_id"]),
                    "artist_name": waitlist_entry["artist_name"] or "Artist",
                    "venue_name": gig.get("venue_name") or "the venue",
                    "date": format_email_date(gig.get("date", "")),
                    "start_time": format_time_12hr(gig.get("start_time")),
                    "end_time": end_time_str,
                    "pay": pay_display,
                    "title": gig.get("title") or "",
                    "artist_type": gig.get("artist_type") or "",
                    "book_url": book_url,
                    "decline_url": decline_url,
                    "expires_hours": "30 minutes" if _blast_offer_hours < 1 else f"{int(_blast_offer_hours)} hour{'s' if _blast_offer_hours != 1 else ''}",
                    "offer_deadline": _format_deadline(expires_at, db, venue_id=gig.get("venue_id")),
                    "booking_url": book_url,
                    "slots_html": _build_open_slots_html(db, gig_id, gig),
                },
                venue_id=gig.get("venue_id"),
            )
            notified_ids.add(waitlist_entry["artist_id"])
            logger.info(f"Sent urgent waitlist offer to artist {waitlist_entry['artist_id']} for gig {gig_id}")

        # Also notify any other waitlisted artists (not yet offered) with generic available email
        other_waitlisted = db.execute(
            text("""
                SELECT w.id, w.artist_id, a.name as artist_name, u.email, u.id as user_id
                FROM gig_waitlist w
                JOIN artists a ON a.id = w.artist_id
                JOIN users u ON u.id = a.user_id
                WHERE w.gig_id = :gid AND w.notified = 0
                  -- Same reason as the offer query above: this one mails
                  -- `waitlist_gig_available` ("this gig is open, book it")
                  -- to everyone else on the row set, which at a
                  -- `venue_books` venue is every act that marked itself
                  -- available -- an invitation to do the one thing that
                  -- mode forbids.
                  AND COALESCE(w.source, '') != 'availability'
            """),
            {"gid": gig_id}
        ).mappings().all()

        for entry in other_waitlisted:
            if entry["artist_id"] in notified_ids:
                continue
            try:
                booking_url = f"{base_url}/app/artist-book-gigs.html?artist_id={entry['artist_id']}"
                pay_display = _get_pay_display(entry["artist_id"])
                _wl_vars = {
                    **_gp.email_lineup_vars(db, gig_id,
                                            artist_id=entry["artist_id"]),
                    "artist_name": entry["artist_name"] or "Artist",
                    "venue_name": gig.get("venue_name") or "the venue",
                    "date": format_email_date(gig.get("date", "")),
                    "start_time": format_time_12hr(gig.get("start_time")),
                    "end_time": end_time_str,
                    "pay": pay_display,
                    "title": gig.get("title") or "",
                    "artist_type": gig.get("artist_type") or "",
                    "booking_url": booking_url,
                }
                # Every address on the ACT, not just the row's stored
                # user (2026-11-30). The sequential OFFER above has fanned
                # out since the Jun 2026 audit; this sibling -- "that gig
                # is open, go book it" -- never did, so on a band only
                # whoever registered it heard that the date had reopened.
                # The `notified = 1` write below stays OUTSIDE this loop:
                # it records that the ACT was told, once.
                for _ap in _artist_addresses(db, entry["artist_id"],
                                             entry["email"],
                                             entry["user_id"]):
                    email_service.send_notification_email(
                        user_email=_ap["email"],
                        user_id=_ap["user_id"],
                        notification_type="waitlist_gig_available",
                        variables=_wl_vars,
                        venue_id=gig.get("venue_id"),
                    )
                db.execute(
                    text("UPDATE gig_waitlist SET notified = 1, notified_at = CURRENT_TIMESTAMP WHERE id = :wid"),
                    {"wid": entry["id"]}
                )
                notified_ids.add(entry["artist_id"])
            except Exception as e:
                logger.error(f"Blast waitlist notify failed for artist {entry['artist_id']}: {e}")

        # Step 2: ALSO blast preferred artists via fire_cancelled_gig_blast
        # Since time is short (<36hrs), preferred artists get notified in parallel with the waitlist offer
        # fire_cancelled_gig_blast will skip artists already notified (notified_ids)
        try:
            from backend.routes.gigs import fire_cancelled_gig_blast as _fcgb
            _fcgb(db, gig_id, gig.get("venue_id"), skip_waitlist_check=True)
        except Exception as blast_err:
            logger.error(f"Urgent blast after waitlist offer failed: {blast_err}")

        db.commit()
        logger.info(f"Urgent blast+offer notified {len(notified_ids)} waitlist artists for gig {gig_id} ({hours_until:.1f}hrs out)")

    except Exception as e:
        logger.error(f"_blast_waitlist_and_nearby error for gig {gig_id}: {e}")



# ══════════════════════════════════════════════════════════════════════
# VENUE: WHO IS AVAILABLE (Phase 2, 2026-11-20)
#
# For the hand-booking mode. The owner, after the venue meeting: *"he
# then needs to go through each date and select which band for each
# night."* This is the read half -- the venue sees every upcoming date
# with the acts that raised their hand for it. Picking and finalising
# come in Phase 3.
#
# Separate from `get_gig_waitlist` above on purpose. That endpoint
# deliberately serves only `source = 'cancellation'` rows (its own
# comment explains why hold history must not leak into it), and
# availability is a third kind of waiting. Widening it would have put
# availability rows into the venue's "View Waitlist (N)" bubbles, which
# are about something else.
# ══════════════════════════════════════════════════════════════════════


@router.get("/api/venues/{venue_id}/availability")
def get_venue_availability(venue_id: int, days: int = 400,
                           user=Depends(get_current_user), db=Depends(get_db)):
    """Every upcoming gig of this venue, with who said they can play it.

    Read-only. Returns **every** upcoming date, soonest first, each with
    its acts -- `available` is an empty list for a night nobody has
    answered (2026-11-21: it used to INNER JOIN the availability rows, so
    a silent night was missing from the one screen the venue plans on, and
    "nobody is free that Friday" was indistinguishable from "I never
    posted that Friday").

    **The clock.** `gigs.date` is venue-local naive text and this server
    runs UTC, 5-8 hours ahead of every US venue -- so `date('now')` would
    drop the gigs dated *tomorrow local* for part of every day. All the
    rows here belong to ONE venue, so the venue's own clock is the
    correct one (CLAUDE.md), and today is computed in Python and BOUND
    rather than asked of SQL. Note the direction: an under-inclusive
    window silently shows a venue fewer dates than it has, and an empty
    list is indistinguishable from nobody being available.

    `days` is wide by default because the whole premise is a venue
    publishing a year at once.
    """
    from backend.utils import check_venue_access, get_venue_timezone_str
    check_venue_access(db, venue_id, user.id)

    try:
        days = max(1, min(800, int(days)))
    except (TypeError, ValueError):
        days = 400

    from datetime import timedelta as _td
    # 2026-11-20: this was a THIRD hand-rolled copy of the same clock
    # (`payout_scheduler.venue_today`, `venue_lineup.venue_today`, and
    # here), written with a function-local `from datetime import ...` --
    # so it could not be monkeypatched at module level and therefore
    # could not be tested the way its sibling already is. A mutant
    # replacing both branches with `utcnow().date()` -- the exact
    # under-inclusive UTC bug CLAUDE.md warns about -- survived the whole
    # suite. One copy, in the module that owns this feature.
    from backend.services.venue_lineup import venue_today as _v_today
    today = _v_today(db, venue_id)
    start, end = today.isoformat(), (today + _td(days=days)).isoformat()

    rows = db.execute(
        text(f"""
            SELECT g.id   AS gig_id,
                   g.date, g.start_time, g.end_time, g.title, g.pay,
                   g.artist_type AS gig_artist_type,
                   -- 2026-12-03: THIS COLUMN WAS MISSING, and three
                   -- things downstream had been reading it as false ever
                   -- since. `venue-lineup.js` tests `gig.is_draft` FIRST
                   -- in every colour chain, prints the word DRAFT beside
                   -- the title, and draws the amber edge -- none of which
                   -- had ever fired on this board, because the feed never
                   -- sent the column. Exactly the failure CLAUDE.md names
                   -- under the taxonomy write sites: *"miss a SELECT and
                   -- you get the worse failure -- a filter reading a
                   -- column its query never selected looks perfectly
                   -- correct and filters nothing."*
                   --
                   -- Found while adding the unpublished-dates strip the
                   -- owner asked for, which would have been inert for the
                   -- same reason. The picks feed
                   -- (`venue_lineup.picks_for_venue`) has always selected
                   -- it, which is why Finalize correctly skips a draft
                   -- while the board it is pressed from showed no sign
                   -- one was there.
                   COALESCE(g.is_draft, 0) AS is_draft,
                   COALESCE(g.is_multi_slot, 0) AS is_multi_slot,
                   -- 2026-12-02, for the BOOKED state below. This is
                   -- NOT the answer to "who is on this gig" -- it is
                   -- NULL on every slot-booked night, which is what
                   -- `services/gig_artists` exists to fix -- and is read
                   -- here only as the fallback for a single-slot gig
                   -- that has no `gig_slots` rows at all.
                   g.artist_id AS gig_artist_id,
                   w.waitlist_id,
                   w.artist_id, w.marked_at,
                   w.artist_name,
                   w.artist_type, w.band_formats, w.styles, w.repertoire,
                   w.tribute_to,
                   w.city, w.state,
                   -- Useful at the moment of choosing, and cheap here.
                   EXISTS (SELECT 1 FROM preferred_artists pa
                            WHERE pa.venue_id = :vid
                              AND pa.artist_id = w.artist_id
                              AND pa.status = 'approved') AS is_preferred,
                   -- Has this act already got a slot on this gig? A venue
                   -- picking from the list should not be offered someone
                   -- it has already booked.
                   EXISTS (SELECT 1 FROM gig_slots gs
                            WHERE gs.gig_id = g.id
                              AND gs.artist_id = w.artist_id
                              AND gs.status IN ('booked','pending_contract',
                                                'awaiting_venue_contract',
                                                'pending_venue_approval'))
                     AS already_on_this_gig,
                   (SELECT COUNT(*) FROM gig_slots gs2
                     WHERE gs2.gig_id = g.id AND gs2.status = 'open')
                     AS open_slots
            -- 2026-11-21, the owner: *"lineup tab, all gigs should show
            -- here even if no artists have marked available"*.
            --
            -- This was an INNER JOIN from `gig_waitlist`, so a night nobody
            -- had answered did not exist on the one screen the venue plans
            -- the month on. It could not tell "nobody is free that Friday"
            -- from "I never posted that Friday" -- and the first is the
            -- case it needs to act on.
            --
            -- A LEFT JOIN to a SUBQUERY rather than two left joins: the
            -- act's own filters (source, declined, tombstoned) have to be
            -- part of the join condition, not the WHERE, or a gig whose
            -- only availability is a declined or deleted act gets dropped
            -- again by exactly the clause meant to drop the ACT. Keeping
            -- them inside one derived table means they cannot migrate out
            -- to the WHERE by accident, which is the shape of that bug.
            FROM gigs g
            LEFT JOIN (
                SELECT w2.id AS waitlist_id, w2.gig_id, w2.artist_id,
                       w2.created_at AS marked_at,
                       a.name AS artist_name, a.artist_type, a.band_formats,
                       a.styles, a.repertoire, a.tribute_to,
                       a.city, a.state
                  FROM gig_waitlist w2
                  JOIN artists a ON a.id = w2.artist_id
                 WHERE w2.source = :src
                   AND (w2.offer_declined = 0 OR w2.offer_declined IS NULL)
                   AND a.deleted_at IS NULL
            ) w ON w.gig_id = g.id
            WHERE g.venue_id = :vid
              AND g.date >= :start
              AND g.date <= :end
              AND g.status != 'cancelled'
              -- 2026-11-20: NO visibility filter here, deliberately.
              --
              -- This had `published_sql('g')` -- the ARTIST-facing rule,
              -- on the VENUE's own board -- so it hid the venue's own
              -- unpublished dates from the venue. Reachable: a gig can
              -- be published, collect availability and then be
              -- unpublished, and `venue_lineup.pick` explicitly allows
              -- picking for a draft because the natural order of work is
              -- draft the year, collect availability, choose, publish,
              -- finalize. Those rows would have been invisible on the
              -- one screen that exists to show them.
              --
              -- Not replaced with `published_or_owned_sql` either,
              -- because the ownership half is already established twice
              -- over: `check_venue_access` above, and the bound
              -- `g.venue_id` clause in this very WHERE. (Spelling the
              -- bind parameter out in a comment is not free -- SQLAlchemy
              -- parses a colon-word inside a `--` comment as a real
              -- placeholder, which is how the first draft of this comment
              -- broke the query.) Every row here
              -- belongs to a venue this user may see, so a filter asking
              -- the same question again would only be a place to get it
              -- wrong. `finalize` is what refuses to SEND for a draft.
            ORDER BY g.date ASC, g.start_time ASC, w.waitlist_id ASC
        """),
        {"vid": venue_id, "src": _bm.SOURCE_AVAILABILITY,
         "start": start, "end": end}
    ).mappings().all()

    # Grouped by gig, because that is the unit the venue decides in.
    out, index = [], {}
    # gig_id -> `gigs.artist_id`, kept OUT of the payload on purpose: it
    # is the legacy single-slot column and a surface that reads it to
    # name the act gets NULL on every slot-booked night. Used below only
    # where `gig_slots` has nothing to say.
    legacy_artist = {}
    for r in rows:
        gid = r["gig_id"]
        if gid not in index:
            index[gid] = {
                "gig_id": gid, "date": r["date"],
                "start_time": r["start_time"], "end_time": r["end_time"],
                "title": r["title"], "pay": r["pay"],
                "artist_type": r["gig_artist_type"],
                # Selected but never forwarded is the same inert fix one
                # layer along, so both halves land together.
                "is_draft": bool(r["is_draft"]),
                "is_multi_slot": bool(r["is_multi_slot"]),
                "open_slots": r["open_slots"],
                "available": [],
                # WHO IS ON THE NIGHT (2026-12-02, the owner: *"dec 5 gig
                # is booked. gig lineup tab, this gig should be colored
                # red, so user sees its booked, and we should show the
                # artist in a bubble like the other pending dates
                # shown"*).
                #
                # Before this the board had no idea: a fully booked night
                # arrived with `available` empty (a booked act's waitlist
                # row is `source='hold'`, not `'availability'`), `offers`
                # empty (`offers_for_gig` reports an accepted offer as
                # `accepted`, not `out`) and `open_slots` 0 -- so it drew
                # the plain undecided card and the counts line read
                # *"Nobody available yet / nobody on your list to ask /
                # 0 open slots"* about a night that was settled. The
                # worst shape of this failure: an accurate query stating
                # the opposite of the truth.
                #
                # Filled per gig below from `gig_artists.slots_on`, the
                # one right answer to that question (CLAUDE.md), so the
                # bubble on this board and the name on the calendar
                # cannot disagree about who is playing.
                #
                # Deliberately NOT accompanied by `gigs.status`. "Is this
                # night done" is answered here by `booked` and
                # `open_slots` together, which cannot redden a night
                # nobody is on; `gigs.status` is a second definition of
                # the same thing and the two drift (it stays `open` while
                # every slot sits in `pending_venue_approval`).
                "booked": [],
                # 2026-11-21: who has NOT answered this night. Filled in
                # below, once, per gig -- `awaiting_reply` runs a query per
                # gig and this loop sees one row per (gig, act), so doing it
                # here would run it N times for the same night.
                "awaiting": [],
                # 2026-11-24: and who already has an offer out. Same gap
                # as the gig modal's, in the venue's across-the-calendar
                # view: the join above filters `source='availability'`, so
                # `finalize` moving a picked row to `source='hold'` took
                # the act off this board too. A night with an offer out
                # read as a night nobody had answered -- on the one screen
                # the venue plans a season from. Filled per gig below.
                "offers": [],
            }
            out.append(index[gid])
            legacy_artist[gid] = r["gig_artist_id"]
        # A night nobody has answered arrives as ONE row with every `w.*`
        # column NULL (the LEFT JOIN above). The gig is already in `out` by
        # here, which is the point -- it shows with an empty `available`.
        if r["waitlist_id"] is None:
            continue
        # 2026-11-21, the owner: *"clicking pick button, user needs which
        # slot option...just add the same slot pulldown we use on the gig
        # modal now, keep it consistent"*.
        #
        # The Line-up tab had no slot information at all, so it POSTed a
        # pick with no `slot_id`, caught the 409 `vl.pick` answers with on a
        # multi-slot night, and tried to ask from the error. That never
        # worked: `apiPostSafe` throws `new Error(message)` and drops the
        # structured `detail`, so the `slots` array never arrived and the
        # venue just read *"This gig has 2 open slots ... Say which one."*
        # as a dead-end alert.
        #
        # Same key and same shape as `roster_for_gig`'s, from the same
        # matcher, so the dropdown on this screen and the one in the gig
        # modal cannot disagree about which slots an act can play.
        try:
            _ms = _vl._open_slots_matching(db, gid, r["artist_id"])
        except Exception as _e:
            # A broken matcher must not empty the board: the venue would
            # read that as nobody being available. The row renders without
            # a dropdown and `vl.pick` still refuses an impossible slot.
            logger.warning("[AVAIL] slot match failed gig=%s artist=%s: %s",
                           gid, r["artist_id"], _e)
            _ms = []
        index[gid]["available"].append({
            "waitlist_id": r["waitlist_id"],
            "artist_id": r["artist_id"],
            "artist_name": r["artist_name"],
            "artist_type": r["artist_type"],
            "band_formats": r["band_formats"],
            "repertoire": r["repertoire"],
            "styles": r["styles"],
            # 2026-11-22: Tribute's companion name. Without it this feed's
            # axes line read "Tribute" where the gig modal's read
            # "Tribute (Petty)" for the same act -- the shared speller
            # (`gf-lineup-row.axes`) can only spell what it is given.
            "tribute_to": r["tribute_to"],
            "city": r["city"], "state": r["state"],
            "marked_at": r["marked_at"],
            "is_preferred": bool(r["is_preferred"]),
            "already_on_this_gig": bool(r["already_on_this_gig"]),
            "matching_slots": [{
                "slot_id": _s["id"] if "id" in _s.keys() else _s.get("id"),
                "slot_number": (_s["slot_number"] if "slot_number" in _s.keys()
                                else _s.get("slot_number")),
                "start_time": (_s["start_time"] if "start_time" in _s.keys()
                               else _s.get("start_time")),
                "end_time": (_s["end_time"] if "end_time" in _s.keys()
                             else _s.get("end_time")),
            } for _s in (_ms or [])],
        })

    # EVERYONE ON THE NIGHT, here too (2026-12-03, the owner, of an
    # opened date on this tab: *"show booked acts at the top, then list
    # all other artists in order from earliest first"*).
    #
    # `available` is built from `source='availability'` rows, so an act
    # booked by any other door is absent -- the same hole the gig modal's
    # roster had, and closed with the same helper rather than a second
    # union that would drift from it. `_add_committed_acts` also does the
    # ordering: committed first, then picked, then by answer time.
    for _g in out:
        try:
            _vl._add_committed_acts(db, _g["gig_id"], _g["available"])
        except Exception as _ce:
            # Never fatal: without it the board is what it was yesterday,
            # while an exception here blanks a board the venue plans on.
            logger.warning("[AVAIL] committed union failed venue=%s gig=%s: "
                           "%s", venue_id, _g["gig_id"], _ce)

    # One pass per gig for the not-answered list. Outside the row loop on
    # purpose: that loop runs once per (gig, act) and this is per gig.
    # Never fatal -- an empty list is the behavior the board had before it,
    # while an exception here would blank a board the venue plans on.
    for _g in out:
        try:
            _g["awaiting"] = _vl.awaiting_reply(db, venue_id, _g["gig_id"])
        except Exception as _ae:
            logger.warning("[AVAIL] awaiting_reply failed venue=%s gig=%s: %s",
                           venue_id, _g["gig_id"], _ae)
            _g["awaiting"] = []
        # Its own try for the same reason: three feeds answer three
        # different questions and one failing must not blank the board.
        try:
            _g["offers"] = _vl.offers_for_gig(db, _g["gig_id"])
        except Exception as _oe:
            logger.warning("[AVAIL] offers_for_gig failed venue=%s gig=%s: %s",
                           venue_id, _g["gig_id"], _oe)
            _g["offers"] = []
        # And who is BOOKED on it (2026-12-02). A fourth question, a
        # fourth try: a night that is settled must not be able to blank
        # a board the venue plans on.
        #
        # `gig_artists.slots_on` rather than a query of our own, because
        # "who is on this gig" had three different wrong answers in this
        # tree before that module existed, and the name in this bubble
        # has to be the name on the calendar.
        try:
            _bk = _ga.slots_on(db, _g["gig_id"])
            _g["booked"] = [{
                "artist_id": _b.get("artist_id"),
                "artist_name": _b.get("artist_name") or "Unknown Artist",
                "slot_id": _b.get("slot_id"),
                "slot_number": _b.get("slot_number"),
                # Not every taken slot is a plain booking --
                # `pending_contract`, `awaiting_venue_contract` and
                # `pending_venue_approval` are on the bill too, and the
                # last one is waiting on the VENUE. The board says which
                # it is rather than calling all four "booked".
                "slot_status": _b.get("status"),
                "start_time": _b.get("start_time"),
                "end_time": _b.get("end_time"),
            } for _b in _bk]
            # THE SINGLE-SLOT FALLBACK. A single-slot gig keeps its act
            # on `gigs.artist_id` and may have no `gig_slots` rows at
            # all (creation writes them only when the payload carries
            # slots), so `slots_on` answers "nobody" for a night that is
            # booked. Without this the card would go red off `status`
            # with no act named in it -- the half-fix, and the one shape
            # of this bug that looks like a rendering failure.
            if not _g["booked"] and legacy_artist.get(_g["gig_id"]):
                _aid = legacy_artist[_g["gig_id"]]
                _nm = db.execute(
                    text("SELECT name FROM artists "
                         "WHERE id = :aid AND deleted_at IS NULL"),
                    {"aid": _aid}).scalar()
                if _nm:
                    _g["booked"] = [{
                        "artist_id": _aid, "artist_name": _nm,
                        "slot_id": None, "slot_number": None,
                        "slot_status": "booked",
                        "start_time": _g.get("start_time"),
                        "end_time": _g.get("end_time"),
                    }]
        except Exception as _be:
            logger.warning("[AVAIL] booked lookup failed venue=%s gig=%s: %s",
                           venue_id, _g["gig_id"], _be)
            _g["booked"] = []

        # EVERY SLOT, not just the taken ones (2026-12-03, the owner:
        # *"maybe on this page, we can show all the slots as well, so
        # it's easy for user to see gig to gig what still needs to
        # happen"* -- and, of the header reading "7:00 PM" on a
        # two-slot night, *"7:00 PM is weird, since there are two
        # slots"*).
        #
        # `open_slots` is a COUNT, so the board could say how many were
        # free and never which ones, and `booked` covers only the taken
        # half. Neither answers "what still needs to happen on this
        # night", which is the question this tab exists for.
        #
        # Cancelled rows are left out: a cancelled slot is not something
        # that still needs doing and not something that is done, so
        # listing it would add a line the venue cannot act on.
        try:
            _g["slots"] = [{
                "slot_number": _s["slot_number"],
                "start_time": _s["start_time"],
                "end_time": _s["end_time"],
                "status": _s["status"],
                "artist_id": _s["artist_id"],
                "artist_name": _s["artist_name"],
            } for _s in db.execute(
                text("""SELECT gs.slot_number, gs.start_time, gs.end_time,
                               gs.status, gs.artist_id, a.name AS artist_name
                          FROM gig_slots gs
                          LEFT JOIN artists a ON a.id = gs.artist_id
                         WHERE gs.gig_id = :gid
                           AND gs.status != 'cancelled'
                         ORDER BY gs.slot_number ASC"""),
                {"gid": _g["gig_id"]}).mappings().all()]
        except Exception as _se:
            # A slot list that cannot be read must not empty the card:
            # the counts line and the colour are computed from `booked`
            # and `open_slots`, which are already here.
            logger.warning("[AVAIL] slot list failed venue=%s gig=%s: %s",
                           venue_id, _g["gig_id"], _se)
            _g["slots"] = []

    return {
        "venue_id": venue_id,
        "mode": _bm.mode_of(db, venue_id),
        "from": start, "to": end,
        "gig_count": len(out),
        # Only real acts. The LEFT JOIN emits a NULL-artist row per empty
        # night, and counting those would report a venue with ten silent
        # dates as having an artist available.
        "artist_count": len({r["artist_id"] for r in rows
                             if r["artist_id"] is not None}),
        "gigs": out,
    }
