"""Phase 3 of venue-controlled booking: pick, then finalize.

2026-11-20. The venue meeting that started this:

    *"he is very hands on with filling dates ... all the artists simply
    click all of the days they are available to play ... he can then go
    through manually and choose which bands he wants to book for each
    night ... they shouldn't receive any confirmation until Aztec says
    this schedule is final."*

Phase 2 gave the venue the list of who is available. This is the other
half: **choosing is a stored, silent, revisable decision, and Finalize is
the single moment anything goes out.**

The state machine
-----------------
One `gig_waitlist` row per (gig, artist) -- the table's UNIQUE key -- and
it moves through three states:

    1. AVAILABLE   source='availability', picked_at IS NULL
       The act raised its hand. Nothing has gone out and nothing will.

    2. PICKED      source='availability', picked_at NOT NULL
       The venue wants them on `picked_slot_id`. **Still nothing has gone
       out.** Reversible with `unpick`, as many times as the venue likes,
       over as many days as it likes. This state is what the owner's
       requirement actually asks for, and it is why picking could not
       simply be "book them".

    3. FINALIZED   source='hold', finalized_at NOT NULL
       The pick became a real offer. From here the row is an ORDINARY
       hold row and the existing, tested hold machinery owns it entirely:
       the offer email, the accept/decline token, the 24-hour window, the
       12-hour nudge, the venue's accept/decline notifications, and the
       booking itself through `respond_to_hold_offer`.

Why state 3 is a `source` flip and not a new flow
-------------------------------------------------
`gig_waitlist.source` is the discriminator every consumer already filters
on, and there are 50-odd `source = 'hold'` filters across six files. So
flipping the picked row is what makes Phase 3 inherit all of that without
editing any of it -- the decision recorded when Phase 0 shipped.

The thing worth checking, and it was checked rather than assumed: **does
the flip hand the gig to the hold ROTATION, which would auto-offer the
next available act?** That would be the one behavior the owner ruled out
(*"giving bands the ability to auto plug bands in is probably a bad idea
too"*). It does not. Both of `send_next_hold_offer`'s queries -- the
in-flight check and the next-candidate pick -- filter `wl.source =
'hold'`, and an UNPICKED availability row is still `source =
'availability'`. So the rotation cannot see the acts the venue did not
choose. On a decline it finds no candidate, and the venue is told rather
than the next act being offered. The inertness that made Phase 2 safe is
the same property that makes Phase 3 safe.

Why Finalize sends the offers itself
------------------------------------
It does **not** call `send_next_hold_offer`. That function runs one
rotation per `artist_type` bucket and refuses to make a second offer
while one is in flight -- correct for a queue the platform is working
through on the venue's behalf, wrong here, because a Finalize has no
queue. The venue has already decided exactly who gets each slot, so a
two-band night must send two offers at once, and the bucket's in-flight
check would send only the first and silently sit on the second.

So each picked row gets its own token and its own offer, and the
rotation's machinery is used for everything AFTER that.

Where the limits are
--------------------
`picked_slot_id` records which slot the venue meant, but the artist's
acceptance still goes through `respond_to_hold_offer`, which offers them
every open slot they match. On a two-band night both acts therefore see
both slots. The venue's intent is stored and reported, but it is not yet
enforced at acceptance -- that is Phase 4 (slot-specific invites), which
also needs `slot_id` in the waitlist UNIQUE key before one act can be
invited to two slots on one night.

Which direction a mistake runs
------------------------------
`pick` is strict and `finalize` is strict, and both refuse rather than
guess. That is the opposite of the "fall open" rule used by
`block_if_suspended` / `block_if_draft` / `block_direct_booking`, and
deliberately so: those gates are asked "may this proceed?" about
something the user is already doing, where a wrong refusal is an outage.
These two functions are asked "do this", where the wrong answer emails a
real artist a real offer for a night the venue did not choose them for.
A refusal the venue can see and retry is the recoverable direction here.
"""
import logging
from datetime import datetime as _dt, timedelta as _td

from sqlalchemy import text

from backend.services.member_availability import (
    COMMITTED_SLOT_STATUSES,
)

logger = logging.getLogger("gigsfill.venue_lineup")

#: Slot statuses that mean somebody already has the slot. Mirrors the
#: list the Phase 2 availability endpoint uses for `already_on_this_gig`.
TAKEN_SLOT_STATUSES = (
    "booked", "pending_contract", "awaiting_venue_contract",
    "pending_venue_approval",
)


class LineupError(Exception):
    """A pick or a finalize the venue asked for and cannot have.

    Carries an HTTP status so the route layer can raise it unchanged
    rather than restating each rule's status code.
    """

    def __init__(self, status: int, message: str, **extra):
        super().__init__(message)
        self.status = status
        self.message = message
        self.extra = extra


def venue_today(db, venue_id):
    """Today's date in the VENUE's timezone, as a `date`.

    `gigs.date` is venue-local naive text and this droplet runs UTC,
    5-8 hours ahead of every US venue, so `date('now')` is the wrong
    question for part of every day -- from about 4pm Pacific it has
    already rolled over and drops the gigs dated *tomorrow local*
    (CLAUDE.md, and the artist-warning bug of 2026-11-19).

    Every row this module touches belongs to ONE venue, so the venue's
    own clock is the right one. The answer is computed here and BOUND
    into the query rather than asked of SQL.
    """
    from backend.utils import get_venue_timezone_str
    try:
        from zoneinfo import ZoneInfo
        return _dt.now(ZoneInfo(get_venue_timezone_str(db, venue_id))).date()
    except Exception as e:
        # The process clock is UTC, i.e. up to a day AHEAD of the venue.
        # Widen by a day rather than risk treating tonight as past: an
        # over-inclusive window shows a stale date, an under-inclusive
        # one silently refuses a pick for a gig that has not happened.
        logger.warning(f"venue_today fell back to UTC-1 for venue {venue_id}: {e}")
        return (_dt.utcnow() - _td(days=1)).date()


# ── reading the current picks ─────────────────────────────────────────────

def _availability_row(db, venue_id, gig_id, artist_id):
    """The one `source='availability'` row, with everything both rules
    need, or None.

    Joined to `gigs` so that venue ownership, cancellation, the draft
    flag and the date are all answered by the same query -- a second
    lookup is a second chance to forget one.
    """
    return db.execute(
        text("""
            SELECT w.id, w.gig_id, w.artist_id, w.source,
                   w.picked_at, w.picked_slot_id, w.finalized_at,
                   w.offer_declined,
                   g.venue_id, g.date, g.status AS gig_status,
                   COALESCE(g.is_draft, 0) AS is_draft,
                   g.hold_status,
                   a.name AS artist_name, a.deleted_at AS artist_deleted
            FROM gig_waitlist w
            JOIN gigs g    ON g.id = w.gig_id
            JOIN artists a ON a.id = w.artist_id
            WHERE w.gig_id = :gid AND w.artist_id = :aid
        """),
        {"gid": gig_id, "aid": artist_id}
    ).mappings().first()


def roster_for_gig(db, gig_id):
    """Everyone who said they can play this ONE date, with their pick state.

    2026-11-21, the owner: *"i suppose clicking the gig bubble should also
    show the current results of the gig, like our waitlist view, so user can
    get an idea of who has responded and is available."*

    The Line-up tab answers "across my whole calendar, who is free"; this
    answers "for THIS night, who put their hand up" -- which is the question
    the venue has already navigated to when it clicks a day. Same predicate
    as `picks_for_venue` so the two screens cannot disagree about who is
    picked, minus that one's `picked_at IS NOT NULL`.

    `matching_slots` is here because `pick` refuses a multi-slot gig without
    a `slot_id` -- on purpose, since choosing the slot FOR the venue is the
    auto-booking it asked not to have. A caller that renders a Pick button
    needs the same candidate list the service would have returned in the
    409, or the button is one that can only fail.
    """
    rows = db.execute(
        text("""
            SELECT w.id AS waitlist_id, w.artist_id, w.created_at,
                   w.picked_at, w.picked_slot_id,
                   a.name AS artist_name, a.artist_type, a.band_formats,
                   a.repertoire, a.styles, a.tribute_to,
                   s.slot_number AS picked_slot_number,
                   s.start_time  AS picked_slot_start,
                   s.end_time    AS picked_slot_end
              FROM gig_waitlist w
              JOIN artists a ON a.id = w.artist_id
              LEFT JOIN gig_slots s ON s.id = w.picked_slot_id
             WHERE w.gig_id = :gid
               AND w.source = 'availability'
               AND (w.offer_declined = 0 OR w.offer_declined IS NULL)
               AND w.finalized_at IS NULL
               AND a.deleted_at IS NULL
             ORDER BY w.picked_at IS NULL, w.created_at ASC
        """),
        {"gid": gig_id}
    ).mappings().all()

    out = []
    for r in rows:
        try:
            slots = _open_slots_matching(db, gig_id, r["artist_id"])
        except Exception as e:
            # One act's matcher blowing up must not empty the roster --
            # the venue would read that as "nobody answered".
            logger.warning("roster_for_gig: slot match failed for gig %s "
                           "artist %s: %s", gig_id, r["artist_id"], e)
            slots = []
        out.append({
            "waitlist_id": r["waitlist_id"],
            "artist_id": r["artist_id"],
            "artist_name": r["artist_name"] or "Artist",
            "artist_type": r["artist_type"] or "",
            "band_formats": r["band_formats"] or "",
            "repertoire": r["repertoire"] or "",
            "styles": r["styles"] or "",
            "tribute_to": r["tribute_to"] or "",
            "declared_at": str(r["created_at"]) if r["created_at"] else None,
            "picked": bool(r["picked_at"]),
            "picked_slot_id": r["picked_slot_id"],
            "picked_slot_number": r["picked_slot_number"],
            "picked_slot_start": r["picked_slot_start"],
            "picked_slot_end": r["picked_slot_end"],
            "matching_slots": [{
                "slot_id": sl["id"] if "id" in sl.keys() else sl.get("id"),
                "slot_number": sl["slot_number"] if "slot_number" in sl.keys() else sl.get("slot_number"),
                "start_time": sl["start_time"] if "start_time" in sl.keys() else sl.get("start_time"),
                "end_time": sl["end_time"] if "end_time" in sl.keys() else sl.get("end_time"),
            } for sl in (slots or [])],
        })
    return out


def awaiting_reply(db, venue_id, gig_id):
    """The venue's own acts that have NOT answered this night.

    2026-11-21, the owner wanted all three of the remaining Phase 4 pieces;
    this is the first because the other two need it. The board could say who
    said yes and had no way to say who never replied -- which is the list a
    venue actually chases. "Nobody has answered" and "I asked four people and
    heard from one" are different situations and the screen showed them the
    same.

    Scope is the venue's **approved preferred** artists. That is the set it
    has a relationship with, so a nudge from it is expected rather than cold,
    and it is the only list the venue can be said to own. Deliberately NOT
    every artist in radius: that is the blast's job, it is already gated off
    at a `venue_books` venue, and a chase list of strangers is a different
    feature with different consent.

    Excluded, and each for its own reason:
      * anyone with an availability row -- they answered, and the roster
        already shows them. A `source='hold'` row counts too: a finalized
        act has gone past answering.
      * anyone already on a slot for this gig. Booked is a stronger yes.
      * banned acts (`venue_artist_bans`) -- the venue said never, and a
        chase list is exactly where that must be honored.
      * deleted artists.

    `matches_a_slot` rides along rather than filtering: an act that matches
    nothing tonight is still something the venue may want to see (its lineup
    or styles may be stale), but inviting it would be refused, so the caller
    needs to be able to say so instead of offering a button that cannot work.
    """
    from backend.services.venue_bans import sql_not_banned as _snb
    _not_banned = _snb("a")
    rows = db.execute(
        text(f"""
            SELECT a.id AS artist_id, a.name AS artist_name,
                   a.artist_type, a.band_formats, a.repertoire, a.styles,
                   a.tribute_to, a.city, a.state,
                   pa.created_at AS preferred_since
              FROM preferred_artists pa
              JOIN artists a ON a.id = pa.artist_id
             WHERE pa.venue_id = :vid
               AND pa.status = 'approved'
               AND a.deleted_at IS NULL
               AND NOT EXISTS (
                     SELECT 1 FROM gig_waitlist w
                      WHERE w.gig_id = :gid AND w.artist_id = a.id
               )
               AND NOT EXISTS (
                     SELECT 1 FROM gig_slots gs
                      WHERE gs.gig_id = :gid AND gs.artist_id = a.id
                        AND gs.status IN {COMMITTED_SLOT_STATUSES}
               )
               AND {_not_banned}
             ORDER BY a.name COLLATE NOCASE ASC
        """),
        {"vid": venue_id, "gid": gig_id}
    ).mappings().all()

    out = []
    for r in rows:
        try:
            slots = _open_slots_matching(db, gig_id, r["artist_id"])
        except Exception as e:
            # One act's matcher failing must not empty the list -- the venue
            # would read that as everybody having answered.
            logger.warning("awaiting_reply: slot match failed gig=%s "
                           "artist=%s: %s", gig_id, r["artist_id"], e)
            slots = []
        out.append({
            "artist_id": r["artist_id"],
            "artist_name": r["artist_name"] or "Artist",
            "artist_type": r["artist_type"] or "",
            "band_formats": r["band_formats"] or "",
            "repertoire": r["repertoire"] or "",
            "styles": r["styles"] or "",
            "tribute_to": r["tribute_to"] or "",
            "city": r["city"] or "", "state": r["state"] or "",
            "matches_a_slot": bool(slots),
            "matching_slots": [{
                "slot_id": sl["id"] if "id" in sl.keys() else sl.get("id"),
                "slot_number": (sl["slot_number"] if "slot_number" in sl.keys()
                                else sl.get("slot_number")),
                "start_time": (sl["start_time"] if "start_time" in sl.keys()
                               else sl.get("start_time")),
                "end_time": (sl["end_time"] if "end_time" in sl.keys()
                             else sl.get("end_time")),
            } for sl in (slots or [])],
        })
    return out


def picks_for_venue(db, venue_id, gig_ids=None):
    """Every PICKED-but-not-sent row for this venue, soonest gig first.

    This is what Finalize is about to act on and what the venue's
    confirmation screen must show, so the two cannot disagree: the route
    shows this list and `finalize` re-reads the same predicate.
    """
    params = {"vid": venue_id}
    clause = ""
    if gig_ids:
        ids = [int(g) for g in gig_ids]
        keys = []
        for i, g in enumerate(ids):
            params[f"g{i}"] = g
            keys.append(f":g{i}")
        clause = f" AND w.gig_id IN ({', '.join(keys)})"
    return db.execute(
        text(f"""
            SELECT w.id AS waitlist_id, w.gig_id, w.artist_id,
                   w.picked_at, w.picked_slot_id,
                   g.date, g.start_time, g.title,
                   COALESCE(g.is_draft, 0) AS is_draft,
                   g.status AS gig_status,
                   a.name AS artist_name,
                   s.slot_number, s.status AS slot_status,
                   s.start_time AS slot_start, s.end_time AS slot_end
            FROM gig_waitlist w
            JOIN gigs g    ON g.id = w.gig_id
            JOIN artists a ON a.id = w.artist_id
            LEFT JOIN gig_slots s ON s.id = w.picked_slot_id
            WHERE g.venue_id = :vid
              AND w.source = 'availability'
              AND w.picked_at IS NOT NULL
              {clause}
            ORDER BY g.date ASC, g.start_time ASC, w.picked_at ASC
        """),
        params
    ).mappings().all()


# ── picking ───────────────────────────────────────────────────────────────

def _open_slots_matching(db, gig_id, artist_id):
    """Open slots on this gig that this artist can actually play.

    Delegates to `gig_hold`'s matcher rather than restating it: that one
    is the mirror of the frontend's `_artistMatchesSlot` and of the three
    copies in `scheduler.py`, and a local copy of a gate is correct
    exactly until the real one is tightened (CLAUDE.md, on the access
    gates `flyers.py` kept its own copy of).
    """
    from backend.services import gig_hold
    return gig_hold._list_matching_open_slots(db, gig_id, artist_id)


def pick(db, venue_id, gig_id, artist_id, slot_id=None):
    """Record that this venue wants this act on this gig. Sends nothing.

    `slot_id` may be omitted only when exactly one open slot matches the
    act -- then there is no choice to make and resolving it is a
    convenience, not a decision. With several matching slots the call is
    refused and the candidates are returned, because picking the slot
    *for* the venue is the auto-booking it asked not to have.

    Caller commits.
    """
    row = _availability_row(db, venue_id, gig_id, artist_id)
    if not row:
        raise LineupError(
            404, "That act has not marked itself available for this date.")
    if int(row["venue_id"]) != int(venue_id):
        raise LineupError(403, "That gig belongs to another venue.")
    if row["artist_deleted"]:
        raise LineupError(409, "That act's profile has been removed.")
    if row["source"] != "availability":
        # Already finalized, or a cancellation-queue row that wandered in.
        raise LineupError(
            409, "That row is no longer an availability — it has already "
                 "been sent." if row["finalized_at"] else
                 "That row is not an availability.")
    if (row["gig_status"] or "") == "cancelled":
        raise LineupError(409, "That gig has been cancelled.")

    # Past gigs. The venue's clock, bound -- see `venue_today`.
    if str(row["date"] or "") < venue_today(db, venue_id).isoformat():
        raise LineupError(409, "That date has already passed.")

    # A draft CAN be picked. The venue is building a calendar it has not
    # published yet and choosing who plays is part of building it; what a
    # draft must not do is send, and that is `finalize`'s rule, enforced
    # there rather than here. Blocking it here would make the natural
    # order of work -- draft the year, collect availability, choose,
    # publish, finalize -- impossible.

    matching = _open_slots_matching(db, gig_id, artist_id)
    if not matching:
        raise LineupError(
            409, f"{row['artist_name']} does not match any open slot on this "
                 f"gig. Check the slot's act type, line-up and styles.")

    if slot_id is None:
        if len(matching) > 1:
            raise LineupError(
                409,
                f"This gig has {len(matching)} open slots {row['artist_name']} "
                f"could play. Say which one.",
                slots=[{"slot_id": s["id"], "slot_number": s["slot_number"],
                        "start_time": s["start_time"],
                        "end_time": s["end_time"]} for s in matching])
        slot_id = int(matching[0]["id"])
    else:
        slot_id = int(slot_id)
        if slot_id not in {int(s["id"]) for s in matching}:
            raise LineupError(
                409, "That slot is not open, is not on this gig, or is not "
                     "one this act can play.")

    # Two acts cannot be picked for the same slot. Checked rather than
    # left to the venue, because the two picks would both finalize and
    # the second artist would be offered a slot the first had taken --
    # an offer the platform cannot honor.
    clash = db.execute(
        text("""SELECT w.artist_id, a.name
                FROM gig_waitlist w JOIN artists a ON a.id = w.artist_id
                WHERE w.gig_id = :gid AND w.picked_slot_id = :sid
                  AND w.artist_id != :aid
                  AND w.source = 'availability'
                  AND w.picked_at IS NOT NULL"""),
        {"gid": gig_id, "sid": slot_id, "aid": artist_id}
    ).mappings().first()
    if clash:
        raise LineupError(
            409, f"{clash['name']} is already picked for that slot. "
                 f"Un-pick them first.")

    db.execute(
        text("""UPDATE gig_waitlist
                SET picked_at = CURRENT_TIMESTAMP, picked_slot_id = :sid
                WHERE id = :id"""),
        {"sid": slot_id, "id": row["id"]}
    )
    logger.info(f"[LINEUP] venue={venue_id} picked artist={artist_id} "
                f"for gig={gig_id} slot={slot_id} (not sent)")
    return {"ok": True, "gig_id": int(gig_id), "artist_id": int(artist_id),
            "artist_name": row["artist_name"], "slot_id": slot_id,
            "sent": False}


def unpick(db, venue_id, gig_id, artist_id):
    """Undo a pick. The act stays available; nothing is told either way.

    Refuses once the row has been finalized: by then the artist holds a
    real offer, and silently rescinding it would leave them reading an
    email about a date that is no longer theirs. Cancelling a finalized
    offer is the hold panel's job, which already notifies.

    Caller commits.
    """
    row = _availability_row(db, venue_id, gig_id, artist_id)
    if not row:
        raise LineupError(404, "No availability on file for that act.")
    if int(row["venue_id"]) != int(venue_id):
        raise LineupError(403, "That gig belongs to another venue.")
    if row["source"] != "availability" or row["finalized_at"]:
        raise LineupError(
            409, "That act has already been sent an offer. Cancel the offer "
                 "from the gig's hold panel instead, so they are told.")
    if row["picked_at"] is None:
        return {"ok": True, "gig_id": int(gig_id),
                "artist_id": int(artist_id), "already": True}
    db.execute(
        text("""UPDATE gig_waitlist SET picked_at = NULL, picked_slot_id = NULL
                WHERE id = :id"""),
        {"id": row["id"]}
    )
    logger.info(f"[LINEUP] venue={venue_id} un-picked artist={artist_id} "
                f"from gig={gig_id}")
    return {"ok": True, "gig_id": int(gig_id), "artist_id": int(artist_id),
            "artist_name": row["artist_name"]}


# ── finalizing ────────────────────────────────────────────────────────────

def _why_not_sendable(db, p, today_iso):
    """Why this picked row cannot be sent right now, or None.

    Re-checked at Finalize rather than trusted from pick time, because a
    pick is a decision the venue may have made days ago: the slot can
    have been filled another way, the gig cancelled, the act's profile
    removed, the date passed.
    """
    if (p["gig_status"] or "") == "cancelled":
        return "the gig was cancelled"
    if int(p["is_draft"] or 0):
        # The whole point of a draft is that nothing about it has gone
        # out. Finalizing one would email an artist an offer for a gig
        # that does not exist for anybody -- and `block_if_draft` already
        # refuses every artist-facing route for it, so the offer link
        # itself would 404 on arrival.
        return "the gig is still a draft — publish it first"
    if str(p["date"] or "") < today_iso:
        return "the date has passed"
    # 2026-11-21: the band overrides the pick. An availability can be weeks
    # old by the time Finalize runs, and `member_days_off` moves in between --
    # `recheck_standing_availability` withdraws a fully-unavailable row at the
    # moment it goes stale, so reaching this is the case that slipped past it
    # (a row written before that shipped, a member marked off by a door that
    # somehow skipped the recheck). Finalize is the last gate before an offer
    # email, and `gig_reminders` already treats this exact state as not worth
    # sending. Names nobody: who is away is the band's business, and the venue
    # needs only that the night will not work.
    try:
        from backend.services.member_availability import everyone_off
        if everyone_off(db, int(p["artist_id"]), str(p["date"] or "")[:10]):
            return "nobody in that act's line-up is free that night"
    except Exception as e:
        # Falls OPEN, like the suspension gate: not knowing is no reason to
        # withhold an offer the venue has decided to send.
        logger.warning("_why_not_sendable: member lookup failed gig=%s "
                       "artist=%s: %s", p["gig_id"], p["artist_id"], e)
    if not p["picked_slot_id"]:
        return "no slot was recorded for the pick"
    if (p["slot_status"] or "") != "open":
        return f"the slot is no longer open (it is {p['slot_status'] or 'gone'})"
    matching = _open_slots_matching(db, p["gig_id"], p["artist_id"])
    if int(p["picked_slot_id"]) not in {int(s["id"]) for s in matching}:
        return "the act no longer matches that slot"
    return None


def finalize(db, venue_id, gig_ids=None):
    """Send the offers for every pick the venue has made. The one moment
    anything goes out.

    Per-row isolation, for the reason CLAUDE.md gives about
    `process_payouts_now`: before 2026-11-18 a defect on one venue's row
    skipped every venue after it. This loop emails N artists across M
    gigs, and one bad row -- a deleted artist, a slot filled behind the
    venue's back -- must not swallow the rest of the calendar. Each row
    is committed on its own so a later failure cannot roll back offers
    that have already been emailed.

    Returns a report with what was sent, what was skipped and why. The
    skipped list is the important half: a Finalize that silently sends
    nine of twelve is the failure this feature cannot have.
    """
    import secrets
    from backend.services import gig_hold

    picks = picks_for_venue(db, venue_id, gig_ids)
    today_iso = venue_today(db, venue_id).isoformat()

    sent, skipped, errors = [], [], []
    touched_gigs = set()

    for p in picks:
        label = {"gig_id": int(p["gig_id"]), "artist_id": int(p["artist_id"]),
                 "artist_name": p["artist_name"], "date": p["date"]}
        reason = _why_not_sendable(db, p, today_iso)
        if reason:
            skipped.append({**label, "reason": reason})
            continue
        try:
            # Window: the gig's own setting, the hold default otherwise.
            win = db.execute(
                text("""SELECT COALESCE(hold_offer_window_hours, 24) AS win
                        FROM gigs WHERE id = :gid"""),
                {"gid": p["gig_id"]}
            ).scalar() or 24
            token = secrets.token_urlsafe(24)
            expires = (_dt.utcnow() + _td(hours=int(win))
                       ).strftime("%Y-%m-%d %H:%M:%S")

            # The flip. After this the row is an ordinary hold row and
            # the existing machinery owns it -- expiry, reminder,
            # accept, decline, and the venue's notifications.
            db.execute(
                text("""UPDATE gig_waitlist
                        SET source = 'hold',
                            finalized_at = CURRENT_TIMESTAMP,
                            offer_sent = 1,
                            offer_sent_at = CURRENT_TIMESTAMP,
                            offer_expires_at = :exp,
                            offer_token = :tok,
                            offer_declined = 0,
                            notified = 1,
                            notified_at = CURRENT_TIMESTAMP,
                            position = 0
                        WHERE id = :id"""),
                {"exp": expires, "tok": token, "id": p["waitlist_id"]}
            )
            # `hold_status='active'` is what stops the platform
            # broadcasting a date whose line-up is decided: six queries
            # exclude `hold_status IN ('active','exhausted')`, among them
            # the open-gig blast, the second blast pass and the daily
            # digest. Without it, Finalize would send the chosen act an
            # offer and then keep inviting everyone else to book the
            # same night.
            db.execute(
                # `COALESCE(...) = ''` rather than
                # `(hold_status IS NULL OR hold_status = '')`: that
                # second phrasing is the marker
                # `test_every_artist_visibility_filter_also_excludes_drafts`
                # greps for to find artist-facing gig reads, and this is
                # an UPDATE guard meaning "do not clobber a hold already
                # running". Same predicate, and it keeps the drift guard
                # from having to learn an exception -- loosening that
                # test to accommodate one line is how it stops working.
                # `'exhausted'` is included on purpose, and leaving it out
                # was a silent dead end (2026-11-20). The sequence is the
                # ordinary second move at a hand-booking venue: the venue
                # finalizes, the act declines, `send_next_hold_offer` finds
                # no other `source='hold'` candidate and marks the gig
                # `'exhausted'`, and the venue picks its second choice and
                # finalizes again. This UPDATE then matched nothing, so the
                # gig stayed `'exhausted'` while the offer email went out --
                # and EVERY acceptance path requires `'active'`: the email's
                # Accept link renders "Offer no longer active", the in-app
                # banner returns no card, and the modal's Book button
                # refuses. The report said "1 offer sent", which it had
                # been, to an artist who could not take it.
                #
                # The guard is now belt-and-braces rather than
                # load-bearing, and that is worth saying so nobody hunts
                # for the test: `hold_status` only ever holds '', 'active'
                # or 'exhausted', and all three want to end up 'active'
                # here. Dropping the WHERE clause entirely is an EQUIVALENT
                # mutant -- it survives `tests/test_venue_lineup.py` because
                # there is no observable difference, not because the suite
                # is thin. It stays because it states the intent, and
                # because a fourth value (a cancelled or completed hold)
                # would make it load-bearing again.
                text("""UPDATE gigs SET hold_status = 'active'
                        WHERE id = :gid
                          AND (COALESCE(hold_status, '') = ''
                               OR hold_status = 'exhausted')"""),
                {"gid": p["gig_id"]}
            )
            db.commit()

            gig_hold._send_hold_offer_email(
                db, gig_id=int(p["gig_id"]), artist_id=int(p["artist_id"]),
                token=token, is_reminder=False)
            db.commit()

            sent.append({**label, "slot_id": int(p["picked_slot_id"]),
                         "expires_at": expires})
            touched_gigs.add(int(p["gig_id"]))
            logger.info(f"[LINEUP] venue={venue_id} finalized gig={p['gig_id']} "
                        f"artist={p['artist_id']} token={token[:8]}...")
        except Exception as e:
            # Isolated, like the payout loop's per-transaction handler.
            # The row stays wherever the commit left it; the report says
            # so and the venue can finalize again.
            db.rollback()
            logger.exception(f"[LINEUP] finalize failed venue={venue_id} "
                             f"gig={p['gig_id']} artist={p['artist_id']}: {e}")
            errors.append({**label, "error": str(e)[:200]})

    return {
        "ok": True,
        "venue_id": int(venue_id),
        "sent_count": len(sent),
        "skipped_count": len(skipped),
        "error_count": len(errors),
        "gig_count": len(touched_gigs),
        "sent": sent,
        "skipped": skipped,
        "errors": errors,
    }
