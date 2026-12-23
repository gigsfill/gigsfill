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
import math as _math
from datetime import datetime as _dt, timedelta as _td, date as _date

from sqlalchemy import bindparam, text

# The night's span, resolved in SQL for the two feeds that cannot send
# their slot rows. One definition, shared with the browser's own
# speller -- see the module docstring there for the midnight rule.
from backend.services.gig_span import select_sql as _span_sql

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
    # 2026-11-22: `city`, `state`, `is_preferred` and `already_on_this_gig`
    # are here because the VENUE-WIDE availability feed
    # (`routes/waitlist.get_venue_availability`) has always returned them and
    # this one did not -- so the Line-up tab could say "your artist" and
    # "Already booked" about an act and the gig bubble's modal, looking at
    # the same act on the same night, could not. The owner asked for the two
    # surfaces to function the same; four columns of that gap were here.
    #
    # `already_on_this_gig` cannot be inferred from the rows this query
    # already returns: it filters `finalized_at IS NULL`, so an act booked
    # by any other door (a direct hold, a cancellation-queue offer, an
    # earlier Offer Slot) is simply absent from the committed check unless
    # the slot table is asked.
    rows = db.execute(
        text(f"""
            SELECT w.id AS waitlist_id, w.artist_id, w.created_at,
                   w.picked_at, w.picked_slot_id,
                   w.reaffirm_needed_at, w.reaffirmed_at,
                   a.name AS artist_name, a.artist_type, a.band_formats,
                   a.repertoire, a.styles, a.tribute_to,
                   a.city, a.state,
                   s.slot_number AS picked_slot_number,
                   s.start_time  AS picked_slot_start,
                   s.end_time    AS picked_slot_end,
                   EXISTS (SELECT 1 FROM preferred_artists pa
                            WHERE pa.venue_id = g.venue_id
                              AND pa.artist_id = w.artist_id
                              AND pa.status = 'approved') AS is_preferred,
                   EXISTS (SELECT 1 FROM gig_slots gs
                            WHERE gs.gig_id = w.gig_id
                              AND gs.artist_id = w.artist_id
                              AND gs.status IN {COMMITTED_SLOT_STATUSES})
                     AS already_on_this_gig
              FROM gig_waitlist w
              JOIN artists a ON a.id = w.artist_id
              JOIN gigs g ON g.id = w.gig_id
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
        # The Pick button is drawn from `matching_slots`, and `pick` now
        # refuses a slot already out to somebody else -- so the list the
        # button is built from has to be the narrowed one, or the screen
        # offers a click the gate answers 409. `blocked_by_offer` is what
        # makes the resulting empty list say the true thing: promised
        # while that offer is open, not "nothing here fits this act".
        offerable = _offerable_slots(db, gig_id, r["artist_id"], slots)
        out.append({
            "waitlist_id": r["waitlist_id"],
            "artist_id": r["artist_id"],
            "artist_name": r["artist_name"] or "Artist",
            "artist_type": r["artist_type"] or "",
            "band_formats": r["band_formats"] or "",
            "repertoire": r["repertoire"] or "",
            "styles": r["styles"] or "",
            "tribute_to": r["tribute_to"] or "",
            "city": r["city"] or "", "state": r["state"] or "",
            "is_preferred": bool(r["is_preferred"]),
            "already_on_this_gig": bool(r["already_on_this_gig"]),
            "declared_at": str(r["created_at"]) if r["created_at"] else None,
            "picked": bool(r["picked_at"]),
            # 2026-11-23: the venue changed this night after the act
            # answered, and the act has not answered again. The board
            # shows the pick as unconfirmed and `finalize` refuses it.
            "needs_reaffirm": bool(r["reaffirm_needed_at"]),
            "reaffirmed_at": (str(r["reaffirmed_at"])
                              if r["reaffirmed_at"] else None),
            "picked_slot_id": r["picked_slot_id"],
            "picked_slot_number": r["picked_slot_number"],
            "picked_slot_start": r["picked_slot_start"],
            "picked_slot_end": r["picked_slot_end"],
            "blocked_by_offer": bool(slots) and not offerable,
            "matching_slots": [{
                "slot_id": sl["id"] if "id" in sl.keys() else sl.get("id"),
                "slot_number": sl["slot_number"] if "slot_number" in sl.keys() else sl.get("slot_number"),
                "start_time": sl["start_time"] if "start_time" in sl.keys() else sl.get("start_time"),
                "end_time": sl["end_time"] if "end_time" in sl.keys() else sl.get("end_time"),
            } for sl in (offerable or [])],
        })
    # Declines FIRST, then the committed pass -- which marks
    # `already_on_this_gig` on any row it finds, including one this just
    # added, and then does the single sort that covers all three
    # contributors. Reversing the order would sort before the last rows
    # arrived.
    _add_declined_acts(db, gig_id, out)
    _add_committed_acts(db, gig_id, out)
    return out


def _add_declined_acts(db, gig_id, out):
    """Fold the acts that answered NO into the same list.

    2026-12-04, the owner: *"on the venue page calendar when we click a gig
    at the top we show all of the artists that have responded with their
    availability and the user can assign slots. But we don't show the user
    all of the artists that said they cannot play ... instead of the slot
    assign button we could replace that with 'responded can't play' or
    something, so then you can easily see that, and then have those sort
    to the bottom of the list."*

    The same correction `awaiting_reply` got on 2026-12-02, one surface
    along. That list LISTS a declined act with `said_no` and
    `can_nudge: false` rather than dropping it, for the reason CLAUDE.md
    states: *"a chase list that silently shrinks makes a venue wonder where
    somebody went"*. This list never had the pass, so it answered a
    narrower question -- who said YES -- while reading as who had
    responded.

    THE THREE CONTRIBUTORS ARE NOW: `gig_waitlist` (said yes), `gig_slots`
    (booked, via `_add_committed_acts`), and this (said no). A UNION into
    one list rather than a second panel, for the same reason the committed
    pass is: the venue is reading one night's responses, and splitting them
    by which table they live in is a fact about the schema.

    EVERYONE WHO ANSWERED, not every preferred artist. The owner's first
    framing was *"always list all of the preferred artists"*; asked, he
    chose the narrower set -- an approved roster of forty would put forty
    rows above the slot pulldown on a night two people answered, and the
    never-responded ones are already behind the *"Show the N you could
    ask"* disclosure, which is where a chase list belongs.

    `declared_at` STAYS NONE. It means "declared available" and drives the
    response ordinal, so filling it here would print "#1 responded" beside
    a refusal and push the act that really answered first down to #2 --
    the same trap `_add_committed_acts` documents, where an empty
    timestamp sorts first and steals the ordinal. The decline's own time
    rides on `said_no_at` and is used only for sorting these rows among
    themselves.

    `matching_slots` is EMPTY whatever this act could have played. The
    controls are drawn from it, and a Pick on an act that has said no is a
    button whose only effect is to put a refusal in the line-up.
    """
    try:
        rows = db.execute(
            text("""
                SELECT d.artist_id, d.created_at AS said_no_at,
                       a.name AS artist_name, a.artist_type, a.band_formats,
                       a.repertoire, a.styles, a.tribute_to, a.city, a.state,
                       EXISTS (SELECT 1 FROM preferred_artists pa
                                WHERE pa.venue_id = g.venue_id
                                  AND pa.artist_id = d.artist_id
                                  AND pa.status = 'approved') AS is_preferred
                  FROM gig_artist_declines d
                  JOIN artists a ON a.id = d.artist_id
                  JOIN gigs g ON g.id = d.gig_id
                 WHERE d.gig_id = :gid
                   AND a.deleted_at IS NULL
                 ORDER BY d.created_at ASC
            """),
            {"gid": gig_id}
        ).mappings().all()
    except Exception as e:
        # An empty result costs the venue a row it would like to see; a
        # raise here would empty the WHOLE roster, which the venue reads
        # as "nobody answered" -- the failure this panel exists to end.
        logger.warning("_add_declined_acts: unreadable for gig %s: %s",
                       gig_id, e)
        return

    by_artist = {int(r["artist_id"]): r for r in out}
    for r in rows:
        aid = int(r["artist_id"])
        existing = by_artist.get(aid)
        if existing is not None:
            # The two answers are kept exclusive by `mark_unavailable`
            # (it withdraws the availability first), so this is a stale
            # pair rather than a state the UI can produce. Flag it and
            # keep the row it already has: `pickState` puts `booked`
            # above `saidno`, so an act the venue went on to book still
            # reads as booked.
            existing["said_no"] = True
            existing["said_no_at"] = (str(r["said_no_at"])
                                      if r["said_no_at"] else None)
            existing["matching_slots"] = []
            continue
        out.append({
            "waitlist_id": None,
            "artist_id": aid,
            "artist_name": r["artist_name"] or "Artist",
            "artist_type": r["artist_type"] or "",
            "band_formats": r["band_formats"] or "",
            "repertoire": r["repertoire"] or "",
            "styles": r["styles"] or "",
            "tribute_to": r["tribute_to"] or "",
            "city": r["city"] or "", "state": r["state"] or "",
            "is_preferred": bool(r["is_preferred"]),
            "already_on_this_gig": False,
            "said_no": True,
            "said_no_at": (str(r["said_no_at"])
                           if r["said_no_at"] else None),
            # Both spellings, None in both: see the docstring. This act
            # answered, but it did not DECLARE, and the ordinal counts
            # declarations.
            "declared_at": None,
            "marked_at": None,
            "picked": False,
            "needs_reaffirm": False,
            "reaffirmed_at": None,
            "picked_slot_id": None,
            "picked_slot_number": None,
            "picked_slot_start": None,
            "picked_slot_end": None,
            "blocked_by_offer": False,
            "matching_slots": [],
            # `can_nudge` false for the same reason `awaiting_reply` sets
            # it: the three automatic senders have skipped a declined act
            # for months, and Ask would be the one door that did not.
            "can_nudge": False,
        })


def _add_committed_acts(db, gig_id, out):
    """Fold the acts already ON this night into the same list.

    2026-12-03, the owner, of gig 780 -- slot 2 booked by Test Artist New,
    slot 1 open, and only Fifty Proof on screen above: *"it should always
    show ALL the artists that have responded as Available, in the order
    they responded ... Test Artist New should show -Booked for Slot 2 or
    something, instead of pulldown. Simple!"*

    The query above cannot see that act. It reads `gig_waitlist` with
    `source='availability'`, and an act booked by any other door -- a
    cancellation rotation, a direct hold, an invite whose rows were later
    swept -- has no row there at all. Gig 780 is exactly that: its only
    waitlist row belongs to somebody else.

    So this is a UNION and not a second panel. An act that declared AND
    was then booked already had a row (`already_on_this_gig`); it gains
    the slot NUMBER here, because *"Already booked"* on a multi-slot
    night never said which slot, which is the same thing that was wrong
    with the bare Pick button beside it.

    `declared_at` stays None for an act that never answered: it did not
    respond, so it takes no place in the response order and the row
    prints no ordinal rather than inventing a first one.

    Committed acts sort FIRST -- what is settled, then what is pencilled
    in, then who is merely available, the order both boards already use.
    """
    rows = db.execute(
        text(f"""
            SELECT gs.artist_id, gs.slot_number, gs.status AS slot_status,
                   a.name AS artist_name, a.artist_type, a.band_formats,
                   a.repertoire, a.styles, a.tribute_to, a.city, a.state,
                   EXISTS (SELECT 1 FROM preferred_artists pa
                            WHERE pa.venue_id = g.venue_id
                              AND pa.artist_id = gs.artist_id
                              AND pa.status = 'approved') AS is_preferred
              FROM gig_slots gs
              JOIN artists a ON a.id = gs.artist_id
              JOIN gigs g ON g.id = gs.gig_id
             WHERE gs.gig_id = :gid
               AND gs.artist_id IS NOT NULL
               AND gs.status IN {COMMITTED_SLOT_STATUSES}
               AND a.deleted_at IS NULL
             ORDER BY gs.slot_number ASC
        """),
        {"gid": gig_id}
    ).mappings().all()

    # A legacy single-slot gig keeps its act on `gigs.artist_id` and may
    # have NO `gig_slots` rows at all, so without this the night with the
    # least else on screen is the one that names nobody.
    if not rows:
        rows = db.execute(
            text(f"""
                SELECT g.artist_id, NULL AS slot_number,
                       g.status AS slot_status,
                       a.name AS artist_name, a.artist_type, a.band_formats,
                       a.repertoire, a.styles, a.tribute_to, a.city, a.state,
                       EXISTS (SELECT 1 FROM preferred_artists pa
                                WHERE pa.venue_id = g.venue_id
                                  AND pa.artist_id = g.artist_id
                                  AND pa.status = 'approved') AS is_preferred
                  FROM gigs g JOIN artists a ON a.id = g.artist_id
                 WHERE g.id = :gid
                   AND g.artist_id IS NOT NULL
                   AND g.status IN {COMMITTED_SLOT_STATUSES}
                   AND a.deleted_at IS NULL
            """),
            {"gid": gig_id}
        ).mappings().all()

    by_artist = {int(r["artist_id"]): r for r in out}
    for r in rows:
        aid = int(r["artist_id"])
        existing = by_artist.get(aid)
        if existing is not None:
            existing["already_on_this_gig"] = True
            existing["booked_slot_number"] = r["slot_number"]
            existing["booked_slot_status"] = r["slot_status"]
            continue
        row = {
            "waitlist_id": None,
            "artist_id": aid,
            "artist_name": r["artist_name"] or "Artist",
            "artist_type": r["artist_type"] or "",
            "band_formats": r["band_formats"] or "",
            "repertoire": r["repertoire"] or "",
            "styles": r["styles"] or "",
            "tribute_to": r["tribute_to"] or "",
            "city": r["city"] or "", "state": r["state"] or "",
            "is_preferred": bool(r["is_preferred"]),
            "already_on_this_gig": True,
            # Both spellings, so whichever feed this row joins reads it
            # the same way. None either way: the act never answered, so
            # it takes no place in the response order.
            "declared_at": None,
            "marked_at": None,
            "picked": False,
            "needs_reaffirm": False,
            "reaffirmed_at": None,
            "picked_slot_id": None,
            "picked_slot_number": None,
            "picked_slot_start": None,
            "picked_slot_end": None,
            "blocked_by_offer": False,
            "matching_slots": [],
            "booked_slot_number": r["slot_number"],
            "booked_slot_status": r["slot_status"],
        }
        out.append(row)
        by_artist[aid] = row

    # `roster_for_gig` spells the answer time `declared_at` and
    # `get_venue_availability` spells it `marked_at` -- both feeds call
    # this, and `gf-lineup-row.declaredAt` already normalizes the pair on
    # the way out. Reading only one of them here would leave the board
    # sorted by whatever the SQL happened to return.
    # FOUR TIERS since 2026-12-04: what is settled, what is pencilled in,
    # who is available, and -- last -- who has said no. The owner asked for
    # *"those sort to the bottom of the list"*, and the reason is the same
    # one that puts bookings at the top: the venue is working down this
    # list looking for somebody to put on the night, and an answer it
    # cannot use belongs after every answer it can.
    #
    # `said_no` is read with `.get`, so the OTHER feed that calls this
    # (`get_venue_availability`, which does not add declines) is unchanged:
    # absent reads as tier 0 exactly as before.
    out.sort(key=lambda r: (0 if r.get("already_on_this_gig") else 1,
                            0 if r.get("picked") else 1,
                            1 if r.get("said_no") else 0,
                            str(r.get("declared_at")
                                or r.get("marked_at")
                                or r.get("said_no_at") or "")))


# How long an offer stays open, when the venue says.
#
# 2026-11-23, the owner: *"24 hours is too fast. the user might be ok
# with 2 weeks! ... default to 7 days, but make it editable."* So the
# dialog offers these and pre-selects a week.
#
# `hold_offer_window_hours` on `gigs` is NOT where this is written. That
# column is read by the cancellation-waitlist rotation too (`gig_hold`,
# four sites), where a 7-day hold per act would mean three weeks to work
# through three acts. The window a venue picks here belongs to the send,
# and the send records its result as the row's own `offer_expires_at`,
# which is what every downstream reader actually uses.
OFFER_WINDOW_CHOICES_HOURS = (24, 48, 72, 168, 336, 720)
OFFER_WINDOW_DEFAULT_HOURS = 168          # a week
#: An offer has to be answerable for SOME time, even for a gig tonight.
MIN_OFFER_WINDOW_HOURS = 2
#: Nothing above a month, whatever the caller asks for.
MAX_OFFER_WINDOW_HOURS = 720


def clamp_offer_window(requested_hours, gig_date, venue_today_date,
                       fallback_hours):
    """How long this one gig's offer may stay open.

    Returns `(hours, capped_by_gig_date)`.

    The cap is the whole point: an offer that expires AFTER the night it
    is about leaves the venue holding a slot for an answer that can
    arrive once the show is over. Computed as whole days between the
    venue's today and the gig's date -- both plain dates in the venue's
    own clock, which is the only comparison that is safe here.
    `gigs.date` is venue-local naive text while `offer_expires_at` is
    UTC, so subtracting one from the other is exactly the three-clocks
    bug (CLAUDE.md).

    A gig today gives `days == 0`, which would be a zero-length offer,
    so the floor applies: a couple of hours is short but answerable, and
    the venue chose to send on the day.
    """
    try:
        want = int(requested_hours) if requested_hours else int(fallback_hours)
    except (TypeError, ValueError):
        want = int(fallback_hours)
    want = max(MIN_OFFER_WINDOW_HOURS, min(MAX_OFFER_WINDOW_HOURS, want))
    try:
        gd = _date.fromisoformat(str(gig_date)[:10])
    except (TypeError, ValueError):
        # No readable date: the caller's window stands. `_why_not_sendable`
        # is what refuses an unusable gig, not this.
        return want, False
    days = (gd - venue_today_date).days
    cap = max(MIN_OFFER_WINDOW_HOURS, days * 24)
    if want > cap:
        return cap, True
    return want, False


# How long before a venue may ask the same act about the same night again.
#
# Not "never": a venue works a calendar over weeks and a single unanswered
# ask is not a decision. Not "whenever" either -- the act said nothing, and
# repeating the question daily is how a preferred list becomes a spam
# complaint. One constant, because a number like this gets argued with.
NUDGE_COOLDOWN_HOURS = 48

NUDGE_KEY = "availability_nudge"


def _round_half_up(x) -> int:
    """`Math.round`, not Python's `round`.

    Python rounds a half to EVEN and JavaScript rounds it up, so the two
    spellers below would disagree at every exact half: 60 hours is
    2.5 days, which `round` makes 2 and `Math.round` makes 3 -- the
    browser saying "3 days" under a server refusal saying "2 days". The
    test compares them value by value and found it.
    """
    return int(_math.floor(float(x) + 0.5))


def cooldown_label(hours=None) -> str:
    """This window in the venue's words: "48 hours", "3 days".

    The twin of `gf-lineup-row.js`'s `cooldownText`, and
    `tests/js/the_ask_cooldown_is_one_number.js` compares the two value
    by value. They have to agree because the two halves of one exchange
    are drawn on opposite sides: the 429 refusing a second ask comes from
    here, and the sentence beside the greyed-out name that explains why
    comes from the browser. One window named two ways reads as two rules.

    Deliberately NOT `gig_hold._window_label`, which answers 48 with
    "2 days". That one spells the OFFER window, whose own options the
    venue picks from a list named in days and weeks; this is a short
    fixed gap the owner names in hours, and every sentence built on it
    reads "in the last N hours".

    Three senders interpolated the bare number, which is correct for 48
    and 72 and reads as "0.5 hours" the moment somebody shortens it.
    The ask response's `cooldown_hours` field is NOT one of them: that
    is the live number on its way to the browser, which spells it with
    the twin, and it stays a number.
    """
    h = float(NUDGE_COOLDOWN_HOURS if hours is None else hours)
    if h <= 0:
        h = float(NUDGE_COOLDOWN_HOURS)
    if h < 1:
        m = max(1, _round_half_up(h * 60))
        return f"{m} minute" if m == 1 else f"{m} minutes"
    # Hours up to two days, days beyond -- see the JS twin's note on why
    # 48 stays in hours.
    hh = _round_half_up(h)
    if hh <= 48:
        return f"{hh} hour" if hh == 1 else f"{hh} hours"
    d = _round_half_up(hh / 24)
    return f"{d} day" if d == 1 else f"{d} days"


def _nudge_wait_hours(nudged_at):
    """Hours until this act may be asked about this night again.

    `None` when there is no wait at all. Both halves of that are real:
    never asked, and asked longer ago than `NUDGE_COOLDOWN_HOURS`.

    The column is a naive UTC `CURRENT_TIMESTAMP`, so the comparison is
    made in UTC here rather than handed to the browser -- see the note at
    the field itself.
    """
    if not nudged_at:
        return None
    raw = str(nudged_at)[:19].replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            when = _dt.strptime(raw, fmt)
            break
        except ValueError:
            when = None
    if when is None:
        # An unparseable stamp must not read as "ask away": the row says
        # somebody was asked, and that is the half we are sure of.
        logger.warning("nudge cooldown: unparseable nudged_at %r", nudged_at)
        return float(NUDGE_COOLDOWN_HOURS)
    left = (when + _td(hours=NUDGE_COOLDOWN_HOURS)) - _dt.utcnow()
    secs = left.total_seconds()
    return round(secs / 3600.0, 2) if secs > 0 else None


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
                   pa.created_at AS preferred_since,
                   -- When this venue last asked this act about THIS night,
                   -- so the button can say "Asked" instead of offering a
                   -- click that answers 429. `gig_email_log` is the same
                   -- ledger `_claim_nudge` writes, read rather than
                   -- duplicated -- a second source for "have we asked" is
                   -- how a screen comes to disagree with the gate.
                   (SELECT l.sent_at FROM gig_email_log l
                     WHERE l.gig_id = :gid
                       AND l.notification_key = :nkey || a.id) AS nudged_at,
                   -- When this venue FIRST asked anybody about this night.
                   --
                   -- 2026-11-22, the owner: *"automtick new preferred
                   -- artists that missed initial ask"*. An act approved
                   -- after the venue had already worked through this date
                   -- shows up here looking exactly like an act that was
                   -- asked and stayed silent -- and those are opposite
                   -- situations: one is a non-answer, the other is a
                   -- question never put. Same ledger `_claim_nudge`
                   -- writes, read rather than duplicated.
                   (SELECT MIN(l2.sent_at) FROM gig_email_log l2
                     WHERE l2.gig_id = :gid
                       AND l2.notification_key LIKE :nkey_like) AS first_ask_at,
                   -- THEY ANSWERED, AND THE ANSWER WAS NO (2026-12-02).
                   --
                   -- The owner: *"artists don't have a way to say 'I'm Not
                   -- Available', so nobody knows if the artist hasn't seen
                   -- this date yet so hasn't responded or they have but
                   -- can't play. It would make sense that we track this so
                   -- we don't bug them later."*
                   --
                   -- `gig_artist_declines` has carried that fact since the
                   -- venue-fired reminder shipped and is already respected
                   -- by the three automatic blasts, the digest and the
                   -- batch blast -- but nothing in THIS file read it, so a
                   -- declined act sat in the venue's "you have not heard
                   -- from" list with a live Ask button beside it. The
                   -- venue's own screen was the last place still treating
                   -- a no as a silence.
                   EXISTS (SELECT 1 FROM gig_artist_declines d
                            WHERE d.gig_id = :gid
                              AND d.artist_id = a.id) AS said_no,
                   pa.created_at AS approved_at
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
        {"vid": venue_id, "gid": gig_id, "nkey": NUDGE_KEY + ":",
         "nkey_like": NUDGE_KEY + ":%"}
    ).mappings().all()

    # Bound rather than asked of SQL, and UTC rather than the venue's day,
    # because `_claim_nudge` writes `CURRENT_TIMESTAMP` -- the comparison
    # has to be in the same clock as the column (CLAUDE.md, three clocks).
    nudge_cutoff = (_dt.utcnow() - _td(hours=NUDGE_COOLDOWN_HOURS)) \
        .strftime("%Y-%m-%d %H:%M:%S")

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
        # 2026-12-02, the owner, looking at a night with an offer out:
        # *"below, for other artists, we still have the Offer Slot and Ask
        # button. I don't think these should be visible because we
        # currently have an offer out! However, the Ask button is just
        # letting the artist know about this date and for them to say if
        # they are available or not. So, maybe we keep the Ask button
        # visible"*.
        #
        # That split already had a name in this codebase.
        # `gf-lineup-row.askState`'s own comment: *"canOffer is separate
        # from kind on purpose: Offer Slot is offered whether or not Ask
        # is, because the two are refused for different reasons."*
        # `canOffer` reads `matching_slots`, so narrowing THAT is what
        # takes the Offer Slot button away; `matches_a_slot` and
        # `can_nudge` go on reading the unnarrowed list, so Ask survives.
        # Asking an act whether it is free is honest however the night is
        # promised -- the venue is gathering a fallback for a decline.
        offerable = _offerable_slots(db, gig_id, r["artist_id"], slots)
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
            "nudged_at": str(r["nudged_at"]) if r["nudged_at"] else None,
            # "The others were asked and this one never was." Both halves
            # matter: `never_asked` alone is true of every act on a night
            # the venue has not started, where there is nothing to catch up
            # WITH and the flag would be noise on the whole list.
            #
            # `joined_after_ask` says WHY, and is what makes the label
            # honest -- an act approved before the asks went out and
            # skipped on purpose is not a missed one. String compare, not
            # datetime: both columns are SQLite CURRENT_TIMESTAMP text in
            # the same UTC clock, and parsing them to compare them would
            # add a format to get wrong (CLAUDE.md, three clocks).
            #
            # CURRENT_TIMESTAMP has SECOND resolution, so an approval in
            # the same second as the ask compares as "not after". The tie
            # falls to False deliberately: that under-claims "late
            # addition" rather than labelling an act the venue skipped on
            # purpose as one it missed. `never_asked` is what the chip
            # reads and is unaffected.
            # Has this venue asked ANYBODY about this night yet? A
            # list-level fact, carried per row because both feeds return a
            # bare array and derived server-side so the two surfaces
            # cannot compute it differently.
            #
            # 2026-11-22, the owner, on a gig he had just created: *"it is
            # showing 'Show the 1 you have not heard from'...when no
            # artists have been notified yet"*. Right -- "not heard from"
            # claims a question was put. On a night nobody has been asked
            # about, the list is who the venue COULD ask, which is a
            # different sentence and a different thing to do about it.
            # LISTED, not dropped. A venue whose chase list silently
            # shrinks wonders where somebody went, and "they said no" is
            # information the venue wants when it is deciding who to ask
            # next -- it is the difference between a roster that is quiet
            # and one that is busy.
            "said_no": bool(r["said_no"]),
            "anyone_asked": bool(r["first_ask_at"]),
            "never_asked": bool(r["first_ask_at"]) and not r["nudged_at"],
            "joined_after_ask": bool(
                r["first_ask_at"] and r["approved_at"]
                and str(r["approved_at"])[:19] > str(r["first_ask_at"])[:19]),
            # The two reasons a nudge would be refused, answered here so the
            # button can be offered only where it would work. The server
            # decides again at click time -- this is the screen agreeing
            # with the gate, not replacing it.
            # An act that has said it cannot play must not be offered an
            # Ask -- which is the whole complaint: *"hey you didn't respond
            # to this and that date, when in fact they did look at it, but
            # didn't mark anything because they can't play."* The three
            # automatic senders have skipped them for months; this is the
            # manual one catching up.
            "can_nudge": bool(slots) and not r["said_no"] and (
                not r["nudged_at"]
                or str(r["nudged_at"])[:19] <= nudge_cutoff),
            # HOW LONG UNTIL THE VENUE MAY ASK AGAIN (2026-12-04).
            #
            # The owner, of the multi-date picker's "already asked": *"add
            # how much time user has to wait before sending again, 48
            # hours is default time, not sure if we count this down, if
            # so, put correct time to wait in here"*. We do count it down
            # -- `_claim_nudge` writes `CURRENT_TIMESTAMP` and the gate
            # compares against `NUDGE_COOLDOWN_HOURS` -- but no screen
            # had ever said so, so "already asked" read as permanent.
            #
            # Computed HERE, in UTC, for the reason `fmtRemaining`'s
            # comment gives about the offer window: `nudged_at` is a naive
            # UTC string and `new Date(str)` in the browser reads it as
            # LOCAL, which would tell a Pacific venue it has eight hours
            # less to wait than it does. The server knows which clock the
            # column is in; the browser does not.
            #
            # None means "no wait" -- either never asked or the cooldown
            # has lapsed -- which is a different fact from 0 and is what
            # keeps the UI from printing "0h left" on an askable act.
            "nudge_again_in_hours": _nudge_wait_hours(r["nudged_at"]),
            "blocked_by_offer": bool(slots) and not offerable,
            "matching_slots": [{
                "slot_id": sl["id"] if "id" in sl.keys() else sl.get("id"),
                "slot_number": (sl["slot_number"] if "slot_number" in sl.keys()
                                else sl.get("slot_number")),
                "start_time": (sl["start_time"] if "start_time" in sl.keys()
                               else sl.get("start_time")),
                "end_time": (sl["end_time"] if "end_time" in sl.keys()
                             else sl.get("end_time")),
            } for sl in (offerable or [])],
        })
    return out


class NudgeRefused(LineupError):
    """A nudge the venue may not send. Same shape as LineupError so the
    route unwraps it the way it already unwraps everything else."""


#: The sentence every refusal below shares, so the venue reads the same
#: reason whichever button it pressed.
NOT_LIVE_REASON = (
    "your venue is not live on GigsFill yet, so the act cannot see this "
    "date"
)


def venue_can_reach_artists(db, venue_id):
    """False while this venue is hidden.

    2026-11-24, the owner: *"no artists should get notifications about
    anything until venue is active."*

    Delegates to `gig_visibility.venue_is_live` rather than reading the
    column -- that helper is what every artist-facing READ already asks,
    so a send can never be allowed for a venue whose pages are refused.
    A local copy of a gate is correct exactly until the real one is
    tightened (CLAUDE.md).

    Falls back to ALLOWING on a lookup failure, matching
    `block_if_venue_hidden`, which falls open for the same reason: a
    transient database error must not silently stop a live venue's mail,
    and the read side fails open too, so the two stay consistent.
    """
    try:
        from backend.services.gig_visibility import venue_is_live
        return bool(venue_is_live(db, venue_id))
    except Exception as e:
        logger.warning("venue_can_reach_artists fell open for %s: %s",
                       venue_id, e)
        return True


def _reachable(db, venue_id, gig_id, artist_id, refuse, doing):
    """The gig and the act, or a refusal. Shared by nudge and invite.

    Both gestures reach OUT to one act about one night, so both have to
    answer the same questions, and the version of this that each one wrote
    for itself would answer them differently within a month. `doing` only
    shapes the draft sentence -- the two gestures fail it for the same
    reason but the venue is doing different things about it.

    Returns `(gig_row, act_row)`, the act row being `awaiting_reply`'s own
    entry: asking that function for membership is what makes banned,
    already-answered, already-booked, tombstoned, not-preferred and
    wrong-type unreachable here for free, rather than six conditions
    restated in two places and drifting from what the venue was shown.
    """
    gig = db.execute(
        text("""SELECT g.id, g.venue_id, g.date, g.status,
                       COALESCE(g.is_draft, 0) AS is_draft,
                       v.venue_name
                  FROM gigs g JOIN venues v ON v.id = g.venue_id
                 WHERE g.id = :gid"""),
        {"gid": gig_id}).mappings().first()
    if not gig:
        raise refuse(404, "That date no longer exists.")
    if int(gig["venue_id"]) != int(venue_id):
        raise refuse(403, "That date belongs to another venue.")
    if (gig["status"] or "") == "cancelled":
        raise refuse(409, "That date has been cancelled.")
    if str(gig["date"] or "") < venue_today(db, venue_id).isoformat():
        raise refuse(409, "That date has already passed.")
    if int(gig["is_draft"] or 0):
        # An artist cannot SEE a draft -- `block_if_draft` refuses every
        # artist-facing door for one -- so the email's own link would 404
        # on arrival.
        raise refuse(
            409, f"This date is still a draft, so the act cannot see it "
                 f"yet. Publish it first and you can {doing}.")
    # And the same thing one level up: a HIDDEN VENUE's gigs are refused
    # to every artist by `block_gig_if_venue_hidden`, published or not,
    # so this email would 404 on arrival exactly as a draft's would
    # (2026-11-24). Checked after the draft clause so a venue that is
    # both reads the more specific answer first.
    if not venue_can_reach_artists(db, venue_id):
        raise refuse(
            409, f"{NOT_LIVE_REASON.capitalize()}. Switch your venue live "
                 f"under Settings and you can {doing}.")

    # The suspension gate is on the ENDPOINTS (`routes.venue_lineup`), not
    # here, beside `post_finalize`'s and for the same reason: CLAUDE.md
    # puts it on "an endpoint that commits a venue to paying", and
    # `tests/test_a_suspension_that_actually_suspends.py` reads that
    # module's route list to decide whether every obligation door carries
    # one. A gate hidden one layer down answers the question correctly and
    # makes the registry unable to see it.
    candidates = {int(a["artist_id"]): a
                  for a in awaiting_reply(db, venue_id, gig_id)}
    act = candidates.get(int(artist_id))
    if act is None:
        # Covers every exclusion at once, and the message names the two
        # likely ones rather than guessing which applied.
        raise refuse(
            409, "That act is not waiting on this date any more -- they may "
                 "have answered already, or they are no longer on your "
                 "preferred list.")
    if not act.get("matches_a_slot"):
        raise refuse(
            409, "Nothing open on this date matches that act, so they could "
                 "not be picked even if they said yes.")
    return gig, act


def nudge_for_availability(db, venue_id, gig_id, artist_id):
    """Ask ONE act, by name, whether it can play ONE night.

    2026-11-21, the third of the Phase 4 pieces the owner wanted. The venue
    can see who has not answered (`awaiting_reply`); this is the asking.

    **Not the blast, and not `POST .../remind`.** Those say "this date is
    still open, book it now", which is false at a `venue_books` venue --
    every booking door answers 409 there, which is why that endpoint is
    gated off for these venues entirely. This says "can you play this
    night, mark yourself available", to one act the venue chose.

    Every gate is `awaiting_reply`'s, deliberately: this asks that function
    whether the act is on the chase list rather than restating six
    conditions. So a banned act, an act that already answered, one already
    booked on the night, a tombstoned one and an act of the wrong type are
    all unreachable here for free, and they cannot drift apart from what
    the venue was shown. The screen offered a button; this is the same
    question asked again at the moment it would act.

    Returns the claim result; the caller sends the email. Nothing is sent
    from here, so a transport failure cannot leave a claimed cooldown with
    no email behind it -- the caller clears the claim on its own failure.
    """
    gig, act = _reachable(db, venue_id, gig_id, artist_id, NudgeRefused,
                          "ask them about it")

    claimed = _claim_nudge(db, venue_id, gig_id, artist_id)
    if not claimed:
        raise NudgeRefused(
            429, f"You asked them about this date in the last "
                 f"{cooldown_label()}. Give them a little longer "
                 f"before asking again.")
    return {"artist": act, "gig": dict(gig)}


def _claim_nudge(db, venue_id, gig_id, artist_id) -> bool:
    """Take the cooldown slot, atomically. True if this caller got it.

    `gig_email_log` already exists for exactly this -- one row per (gig,
    notification_key) with a UNIQUE on the pair -- so the claim is the
    insert. `ON CONFLICT ... DO UPDATE ... WHERE` makes the re-ask decision
    part of the same statement rather than a read followed by a write, which
    two venue users clicking together would both pass.
    """
    key = f"{NUDGE_KEY}:{int(artist_id)}"
    cutoff = (_dt.utcnow() - _td(hours=NUDGE_COOLDOWN_HOURS)) \
        .strftime("%Y-%m-%d %H:%M:%S")
    res = db.execute(
        text("""INSERT INTO gig_email_log
                    (gig_id, venue_id, notification_key, recipient_count)
                VALUES (:gid, :vid, :key, 1)
                ON CONFLICT(gig_id, notification_key) DO UPDATE
                    SET sent_at = CURRENT_TIMESTAMP,
                        recipient_count = gig_email_log.recipient_count + 1
                  WHERE gig_email_log.sent_at <= :cutoff"""),
        {"gid": gig_id, "vid": venue_id, "key": key, "cutoff": cutoff})
    return bool(res.rowcount)


def release_nudge(db, gig_id, artist_id):
    """Give the cooldown slot back when the email did not go.

    Claim-then-send means a transport failure would otherwise lock the
    venue out for two days over an email nobody received. The row is
    deleted rather than back-dated: a nudge that was never delivered did
    not happen.
    """
    try:
        db.execute(
            text("""DELETE FROM gig_email_log
                     WHERE gig_id = :gid AND notification_key = :key"""),
            {"gid": gig_id, "key": f"{NUDGE_KEY}:{int(artist_id)}"})
    except Exception as e:
        logger.warning("release_nudge failed gig=%s artist=%s: %s",
                       gig_id, artist_id, e)


def send_availability_nudge(db, venue_id, gig_id, artist_id):
    """The whole gesture: refuse it, claim the cooldown, mail, notify.

    Order matters and is the opposite of the obvious one. The claim is
    committed BEFORE the email goes, because `gig_email_log` is what stops
    two venue users double-asking and a claim that is still in an open
    transaction stops nobody. The cost is that a send which then fails has
    taken a 48-hour slot for an email nobody received -- so the failure
    path calls `release_nudge`, which deletes the row outright: a nudge
    that was never delivered did not happen.

    `_dispatch_template` swallows its own transport failures (it logs them
    for the log-alert pipeline), which is the platform's standing choice
    everywhere else and not this function's to change. What the try/except
    here really covers is the vars-building above it -- a pay lookup or a
    timezone read raising would otherwise leave the claim behind.
    """
    claim = nudge_for_availability(db, venue_id, gig_id, artist_id)
    db.commit()
    try:
        pairs = _nudge_recipient_pairs(db, artist_id)
        if not pairs:
            raise LineupError(
                409, "That act has no email address on file, so there is "
                     "nothing to send.")
        emails = [em for em, _u in pairs]
        # PER RECIPIENT, because the two answer buttons are signed FOR a
        # user and `check_artist_access` is what the token path leans on.
        # Same reason `ask_dates` builds its vars inside the loop.
        from backend.services.gig_hold import _dispatch_template
        variables = None
        for to, uid in pairs:
            variables = _nudge_vars(db, claim["gig"], claim["artist"],
                                    user_id=uid)
            # ARTIST-facing: `venue_id` is the demo guard. See
            # `gig_hold._dispatch_template`.
            _dispatch_template(db, to_email=to,
                               template_key="venue_availability_nudge",
                               vars=variables, venue_id=venue_id)
        _nudge_notification(db, claim["gig"], claim["artist"],
                            variables["date"])
    except Exception:
        release_nudge(db, gig_id, artist_id)
        db.commit()
        raise
    logger.info("[LINEUP] venue=%s nudged artist=%s about gig=%s (%d inbox%s)",
                venue_id, artist_id, gig_id, len(emails),
                "" if len(emails) == 1 else "es")
    return {"ok": True, "gig_id": int(gig_id), "artist_id": int(artist_id),
            "artist_name": claim["artist"]["artist_name"],
            "emailed": len(emails),
            "cooldown_hours": NUDGE_COOLDOWN_HOURS}


def _nudge_recipient_pairs(db, artist_id):
    """Every inbox with access to this act, each WITH its own user id.

    The id is not decoration. An email that carries answer links has to
    sign them for somebody -- the recipient is not logged in when they
    click -- and `check_artist_access` is what the token path then passes
    through, so the id has to belong to a user who really has access to
    this act. Pairing them here is the same correction
    `waitlist._artist_addresses` made on 2026-11-30, where an address and
    an id that came from two different places silenced a bandmate's mail.

    Sorted by address so the order is stable across sends; the primary
    owner is the fallback when the entity lookup gives nothing.
    """
    out = []
    try:
        from backend.utils import get_all_entity_users
        seen = {}
        for u in (get_all_entity_users(db, "artist", artist_id) or []):
            em = (u.get("email") or "").strip()
            uid = u.get("user_id")
            if em and uid and em.lower() not in seen:
                seen[em.lower()] = (em, int(uid))
        out = [seen[k] for k in sorted(seen)]
    except Exception as e:
        logger.warning("nudge entity-user lookup failed artist=%s: %s",
                       artist_id, e)
    if out:
        return out
    row = db.execute(
        text("""SELECT u.id AS uid, u.email FROM artists a
                  JOIN users u ON u.id = a.user_id
                 WHERE a.id = :aid"""),
        {"aid": artist_id}).mappings().first()
    if row and row["email"]:
        return [(row["email"], int(row["uid"]))]
    return []


def _nudge_recipients(db, artist_id):
    """Just the addresses, for the seven senders that need no token."""
    return [em for em, _uid in _nudge_recipient_pairs(db, artist_id)]


def _nudge_vars(db, gig, act, user_id=None):
    """What the `venue_availability_nudge` body declares, and only that.

    Every variable here is named by the template, and every variable the
    template names is here -- a hint or a body naming one the sender does
    not supply mails as a literal `{{tag}}` (CLAUDE.md).

    Pay and time are per SLOT, and the act may match more than one, so
    both rows list what the act could play rather than the gig's flat
    figure. The pay figure comes from `gig_pay.quote_for_artist` with the
    preferred-artist override applied as a MAX -- the same resolution the
    hold offer uses, because this email and that one are about the same
    money and an act must not be quoted two numbers for one night.
    """
    from backend.services import gig_pay as _gp
    from backend.services.gig_hold import _fmt_time
    try:
        from backend.services.email_dispatch import format_email_date
        date_display = format_email_date(gig["date"])
    except Exception:
        date_display = str(gig["date"])

    gig_row = db.execute(
        text("""SELECT id, pay, artist_type, band_formats,
                       pay_solo, pay_duo, pay_trio, pay_full_band,
                       start_time, end_time
                  FROM gigs WHERE id = :gid"""),
        {"gid": gig["id"]}).mappings().first() or {}
    artist_row = db.execute(
        text("""SELECT id, artist_type, band_formats, styles
                  FROM artists WHERE id = :aid"""),
        {"aid": act["artist_id"]}).mappings().first() or {}
    ov_cents = _gp.override_cents(db, gig["venue_id"], act["artist_id"])

    slots = _open_slots_matching(db, gig["id"], act["artist_id"])
    rows = _nudge_slot_rows(db, gig_row, artist_row, slots, ov_cents)

    out = {
        "artist_name": act["artist_name"] or "there",
        "venue_name": gig["venue_name"] or "the venue",
        "date": date_display,
        "slots_table_rows": rows,
        "artist_id": int(act["artist_id"]),
        "gig_id": int(gig["id"]),
        # The two answers, signed for this recipient. The `_html` suffix
        # is what makes it a composed-HTML key -- `email_html_safe`'s
        # `is_safe_key()` reads the suffix, so there is nothing to add to
        # the named set and nothing to drift (CLAUDE.md: that set drifted
        # three times before the suffixes existed). Empty with no
        # `user_id`, which the template renders as nothing rather than a
        # literal tag.
        "answer_buttons_html": answer_buttons_html(
            int(gig["id"]), int(act["artist_id"]), user_id),
    }
    # The four axes on every gig email (CLAUDE.md): no `artist_id`, because
    # nobody is booked -- the answer is what the NIGHT accepts, not what
    # one act locked in.
    out.update(_gp.email_lineup_vars(db, gig["id"]))
    return out


def _nudge_slot_rows(db, gig_row, artist_row, slots, ov_cents,
                     with_lineup=True):
    """A slot's time and line-up on one row, its PAY on the next.

    2026-12-02, the owner, on an offer whose $400 had just been set back
    to TBD: *"the TBD is stuck at the end of the lineup, it should be its
    own line Pay TBD"*. The pay used to be appended to the time row as
    `9:00 PM - 11:00 PM | Solo, Duo | TBD`, and a figure survives that
    treatment only because `$400` carries its own marker. `TBD` is a
    WORD at the end of a list of words, so it read as a third line-up
    value. The ambiguity was always there; the dollar sign hid it.

    `gig_hold`'s own single-slot builder has rendered Time and Pay as
    two rows since it shipped, so this also ends a disagreement between
    two emails about the same night.

    `with_lineup=False` for a template that carries its own `Lineup`
    row -- otherwise the act is told the line-up twice, two rows apart.
    `venue_availability_nudge` has no such row, which is why its slot
    rows must keep carrying it and why this is a parameter rather than a
    removal.

    2026-11-22, the owner: *"it shows the two slots and times then for
    lineup shows slot 1 only. lets make this more useful and show each
    together, slot time with lineup, then next line slot 2 with its
    lineup"*.

    The old shape listed every matching slot in one Time row and put ONE
    line-up underneath it, from `email_lineup_vars` -- which answers for
    the gig, not for a slot. So a two-slot night read as two times
    followed by a line-up belonging to neither of them in particular.
    Slots differ in exactly the way that matters here: the 7pm set wants a
    duo and the 9:30 wants a full band, and that is the whole reason an
    act is being asked.

    Same `{{slots_table_rows}}` shape `hold_offer_artist` already uses, so
    the two per-slot emails on this platform read alike -- and
    `_detail_sequences` in the editor tests already understands that
    variable as a slot block.

    The line-up named is the SLOT's, falling back to the gig's: a slot
    that states no line-up is accepting the gig's list, and printing
    nothing there would read as "no line-up required".
    """
    from backend.services import gig_pay as _gp
    from backend.services.gig_hold import _fmt_time
    import html as _html

    def _cell(label, value):
        return (
            '<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;'
            ' vertical-align: top;">' + _html.escape(label) + '</td>'
            '<td style="padding: 6px 0; font-size: 14px; color: #111827;">'
            + value + '</td></tr>')

    out = []
    multi = len(slots or []) > 1
    for sl in (slots or []):
        srow = dict(sl)
        span = (f"{_fmt_time(srow.get('start_time'))} \u2013 "
                f"{_fmt_time(srow.get('end_time'))}").strip(" \u2013")
        pay = _nudge_pay_text(_gp, gig_row, artist_row, srow, ov_cents)
        # The slot's own list, or the gig's when the slot states none.
        raw = srow.get("band_formats") or gig_row.get("band_formats") or ""
        lineup = ", ".join(
            x.strip() for x in str(raw).split(",") if x.strip())
        bits = [b for b in (span, lineup if with_lineup else "") if b]
        body = ('<span style="font-weight: 600;">'
                + _html.escape(" \u00b7 ".join(bits)) + "</span>")
        out.append(_cell(
            f"Slot {srow.get('slot_number')}" if multi else "Time", body))
        # PAY ON ITS OWN ROW, directly under the slot it belongs to, so a
        # multi-slot night still reads as a pair of rows per slot rather
        # than a block of times followed by a block of figures.
        if pay:
            out.append(_cell(
                "Pay",
                '<span style="color: #059669; font-weight: 600;">'
                + _html.escape(_money(pay)) + "</span>"))

    if not out:
        # Unreachable -- `nudge_for_availability` refuses an act that
        # matches nothing -- but a blank table is worse than the night's
        # own hours.
        span = (f"{_fmt_time(gig_row.get('start_time'))} \u2013 "
                f"{_fmt_time(gig_row.get('end_time'))}").strip(" \u2013")
        out.append(_cell("Time", '<span style="font-weight: 600;">'
                         + _html.escape(span or "To be confirmed")
                         + "</span>"))
    return "\n".join(out)


def _money(pay_text):
    """`PAY_TBD` reads as a word, a figure reads as money.

    The template used to write the "$" itself (`${{pay}}`) and
    `strip_dollar_before_tbd` took it back off for TBD. These rows are
    built in Python, so the sign goes on here -- and must not go on TBD,
    which is the whole reason that helper exists.
    """
    from backend.services import gig_pay as _gp
    t = str(pay_text or "").strip()
    if not t or t == _gp.PAY_TBD:
        return t or _gp.PAY_TBD
    return t if t.startswith("$") else "$" + t


def _nudge_pay_text(_gp, gig_row, artist_row, slot_row, ov_cents):
    """One slot's figure for this act: their rung, raised by any override.

    Three states, in the order they have to be asked. An absent figure is
    TBD and an override cannot rescue it -- it is a MAX over a base and
    there is no base. A ladder quotes the act's own rung. A flat slot
    quotes the figure, raised by the override where that is higher.
    """
    ov_dollars = (ov_cents or 0) / 100.0
    if (_gp.flat_cents_or_none(dict(gig_row), slot_row) is None
            and not _gp.has_ladder(dict(gig_row), slot_row)):
        return _gp.PAY_TBD
    quoted, _ = _gp.quote_for_artist(
        dict(gig_row), dict(artist_row), slot_row=slot_row,
        override_dollars=(ov_dollars or None))
    if quoted:
        return quoted
    base = _gp.first_stated(slot_row.get("pay"), gig_row.get("pay"))
    if base is None:
        return _gp.PAY_TBD
    return _gp.pay_text(max(float(base), ov_dollars))


def _nudge_notification(db, gig, act, date_display):
    """An in-app line too, so the ask survives a spam folder.

    `availability_nudge` is not in `activity-center.js`'s type switch and
    does not need to be: the default branch renders the message and
    hyperlinks the venue name, which is all this one has to say. The venue
    name is passed verbatim for that reason -- the renderer matches on it.
    """
    venue = gig["venue_name"] or "A venue"
    try:
        from backend.services.notification_service import create_notification
        from backend.utils import get_all_entity_users
        title = f"{venue} asked about {date_display}"
        body = (f"{venue} is building its line-up and asked whether you can "
                f"play {date_display}. Open the date and mark yourself "
                f"available if you can.")
        for u in (get_all_entity_users(db, "artist", act["artist_id"]) or []):
            create_notification(db, u["user_id"], "availability_nudge",
                                title, body, gig_id=int(gig["id"]),
                                venue_id=int(gig["venue_id"]),
                                artist_id=int(act["artist_id"]),
                                entity_type="artist", entity_id=int(act["artist_id"]))
        db.commit()
    except Exception as e:
        # The email is the channel that matters; a notification failure
        # must not cost the venue its 48 hours.
        logger.warning("nudge notification failed artist=%s gig=%s: %s",
                       act["artist_id"], gig["id"], e)


def picks_for_venue(db, venue_id, gig_ids=None, artist_ids=None):
    """Every PICKED-but-not-sent row for this venue, soonest gig first.

    This is what Finalize is about to act on and what the venue's
    confirmation screen must show, so the two cannot disagree: the route
    shows this list and `finalize` re-reads the same predicate.

    `artist_ids` exists for `invite_to_slot` (2026-11-21), which sends to
    exactly one act. Without it an invite would have to either re-send
    every pick the venue happens to be sitting on -- turning one button
    into a calendar-wide Finalize nobody pressed -- or grow a second send
    path beside this one. An EMPTY list is treated as "no filter", the
    same as `gig_ids`, because a caller that computed an empty list and
    meant "nobody" must not silently get everybody; callers that mean one
    act always pass that act.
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
    if artist_ids:
        akeys = []
        for i, a in enumerate([int(x) for x in artist_ids]):
            params[f"a{i}"] = a
            akeys.append(f":a{i}")
        clause += f" AND w.artist_id IN ({', '.join(akeys)})"
    return db.execute(
        text(f"""
            SELECT w.id AS waitlist_id, w.gig_id, w.artist_id,
                   w.picked_at, w.picked_slot_id,
                   w.reaffirm_needed_at,
                   g.date, g.start_time, g.end_time, g.title,
                   -- THE NIGHT'S SPAN (2026-12-05). `g.end_time` alone is
                   -- the FIRST set's end on a multi-slot night, which is
                   -- what the Ready To Finalize rows were printing -- and
                   -- `g.end_time` was not even selected until today, so
                   -- that panel's row read `g.end_time` as undefined and
                   -- printed the bare start. One missing column, and the
                   -- symptom was a time that looked deliberate.
                   {_span_sql()}
                   ,
                   COALESCE(g.is_draft, 0) AS is_draft,
                   g.status AS gig_status,
                   a.name AS artist_name,
                   -- 2026-11-22: carried so Finalize can re-check it.
                   -- NOT filtered here: a vanished row on the
                   -- confirmation screen tells the venue nothing, and the
                   -- report naming the skip is the half that matters.
                   a.deleted_at AS artist_deleted_at,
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

def promised_slot_ids(db, gig_id, exclude_artist_id=None):
    """Slot ids on this gig that are already promised to somebody.

    A slot with a live offer out is `status='open'` -- acceptance is what
    books it -- so every "which slots are free" query in this tree reads
    it as open. That is right for the act holding the offer and wrong for
    everybody else, and until 2026-12-02 nothing narrowed it: the gig
    modal's chase list drew an Offer Slot button on a slot already out to
    another act, and `pick`'s own clash check could not see it either,
    because that check filters `source = 'availability'` and `finalize`
    flips the row to `source = 'hold'` -- the same blindness CLAUDE.md
    records for the four screens that read an offer out as "nobody has
    answered". Two acts could hold live offers for one slot; the first to
    accept booked it and the second met `offered_slots`' *"already
    filled"*.

    Derived from `offers_for_gig` rather than from a sixth copy of the
    four liveness conditions (sent, not declined, not expired, not
    tombstoned) -- that function is the one place `state == 'out'` is
    worked out, and a private copy here would drift the way the
    composed-HTML key sets did.

    A rotation hold carries no `picked_slot_id` ("you are next, choose a
    slot"), so it promises no particular slot and reserves nothing here;
    that night is held shut by `hold_status` instead.

    `exclude_artist_id` leaves that act's own offer out of the answer, so
    a caller asking on behalf of one artist is never told its own slot is
    taken.
    """
    try:
        offers = offers_for_gig(db, gig_id)
    except Exception as e:
        # Fall OPEN, loudly. The gate that matters is `pick`, which asks
        # again at click time; emptying a venue's offerable slots because
        # one read failed would read as "nothing fits this act" on every
        # row at once.
        logger.warning("promised_slot_ids: offer read failed on gig=%s: %s",
                       gig_id, e)
        return set()
    out = set()
    for o in offers:
        if o.get("state") != "out" or not o.get("slot_id"):
            continue
        if (exclude_artist_id is not None
                and int(o["artist_id"]) == int(exclude_artist_id)):
            continue
        out.add(int(o["slot_id"]))
    return out


def _offerable_slots(db, gig_id, artist_id, slots):
    """`slots` minus the ones already promised to another act.

    Separate from `_open_slots_matching` on purpose. "Could this act play
    it" and "may this act be offered it" are different questions, and the
    first one still has callers that need the wider answer -- the chase
    list keeps its Ask button alive off `matches_a_slot`, which is
    computed from the unnarrowed list, because asking an act whether it is
    free that night is honest however the night is currently promised.
    """
    promised = promised_slot_ids(db, gig_id, exclude_artist_id=artist_id)
    if not promised:
        return list(slots or [])
    return [s for s in (slots or []) if int(s["id"]) not in promised]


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

    # And the same question one state further on. The clash check above
    # filters `source = 'availability'`, and `finalize` flips a sent row
    # to `source = 'hold'` -- so a slot whose offer has already GONE OUT
    # was invisible to it. Pick, finalize, pick again on the same slot and
    # two acts held live offers for it; the first to accept booked it and
    # the second met `offered_slots`' *"already filled"*, about a slot the
    # venue had promised twice. This is the `source='availability'`
    # blindness CLAUDE.md records for the four screens that read an offer
    # out as "nobody has answered", in the one place it could mis-send.
    promised = promised_slot_ids(db, gig_id, exclude_artist_id=artist_id)
    if slot_id in promised:
        _who = db.execute(
            text("""SELECT a.name FROM gig_waitlist w
                     JOIN artists a ON a.id = w.artist_id
                    WHERE w.gig_id = :gid AND w.picked_slot_id = :sid
                      AND w.source = 'hold' AND w.offer_sent = 1
                      AND w.artist_id != :aid
                    LIMIT 1"""),
            {"gid": gig_id, "sid": slot_id, "aid": artist_id}).scalar()
        raise LineupError(
            409, f"That slot is already offered to "
                 f"{_who or 'another act'}, and they can still accept it. "
                 f"Revoke that offer first, or pick a different slot.")

    db.execute(
        text("""UPDATE gig_waitlist
                SET picked_at = CURRENT_TIMESTAMP, picked_slot_id = :sid
                WHERE id = :id"""),
        {"sid": slot_id, "id": row["id"]}
    )
    # PRE-COMMIT, and the caller decides whether it lasts. "(not sent)" is
    # about the OFFER, not about this row: `pick` does not commit, so the
    # direct Pick endpoint makes this true a line later while
    # `invite_to_slot` may roll it back entirely. It logs a matching
    # `invite ROLLED BACK` warning when it does, which is the half that was
    # missing when gig 790's journal read as a pick that never existed.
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

def _why_not_sendable(db, p, today_iso, venue_id=None):
    """Why this picked row cannot be sent right now, or None.

    Re-checked at Finalize rather than trusted from pick time, because a
    pick is a decision the venue may have made days ago: the slot can
    have been filled another way, the gig cancelled, the act's profile
    removed, the act banned, the date passed.

    **The two artist checks were missing until 2026-11-22**, and this
    docstring had claimed one of them ("the act's profile removed") the
    whole time -- a promise of a check that did not exist, which is worse
    than saying nothing. Found by auditing the feature end to end:

      * pick an act, then BAN it, then Finalize -> the banned act was
        emailed an offer it could accept, which books it. A ban is the
        strongest "no" a venue has, and `awaiting_reply` honors it
        everywhere else, so the one gesture that creates a booking was
        the only one that ignored it.
      * pick an act, then it deletes its account -> Finalize mailed a
        tombstoned artist, and an accepted offer would have booked one.

    Both live HERE rather than in `picks_for_venue`'s WHERE, so the
    report names the skip. A row that silently vanishes from Finalize
    leaves the venue believing it sent something it did not -- the
    failure this report exists to prevent. And both live in this one
    function rather than at the call sites, so `invite_to_slot` inherits
    them: it goes through `finalize`, which is the whole reason it does.
    """
    if (p["gig_status"] or "") == "cancelled":
        return "the gig was cancelled"
    # Bracket-indexed: these rows come from `picks_for_venue`'s
    # `.mappings()`, and bracket access is the form that also works if
    # this is ever handed a raw `sqlite3.Row` (CLAUDE.md).
    if p["artist_deleted_at"]:
        return "that act's profile has been removed"
    if venue_id is not None:
        try:
            # `venue_bans.is_banned`, never a local SELECT. A copy of a
            # gate is correct exactly until the real one is tightened
            # (CLAUDE.md, and `flyers.py` is the standing example) --
            # `tests/test_bands_override_availability.py` caught the first
            # draft of this check doing exactly that.
            from backend.services.venue_bans import is_banned
            banned = is_banned(db, int(venue_id), int(p["artist_id"]))
        except Exception as e:
            # Falls OPEN, like the suspension gate and the member lookup
            # below: not being able to read the ban list is no reason to
            # withhold an offer the venue decided to send. The ban is
            # re-read on every Finalize, so a transient failure costs one
            # pass, not the rule.
            logger.warning("_why_not_sendable: ban lookup failed venue=%s "
                           "artist=%s: %s", venue_id, p["artist_id"], e)
            banned = None
        if banned:
            return "you have banned that act since picking them"
    if int(p["is_draft"] or 0):
        # The whole point of a draft is that nothing about it has gone
        # out. Finalizing one would email an artist an offer for a gig
        # that does not exist for anybody -- and `block_if_draft` already
        # refuses every artist-facing route for it, so the offer link
        # itself would 404 on arrival.
        return "the gig is still a draft — publish it first"
    # 2026-11-24: and the same one level up. A hidden venue's gigs are
    # refused to every artist whether or not they are published, so an
    # offer emailed from one links nowhere. Reported as a SKIP rather
    # than raised, because Finalize's contract is that every row it does
    # not send names its reason -- a silent nothing is this feature's
    # worst failure.
    if venue_id is not None and not venue_can_reach_artists(db, venue_id):
        return NOT_LIVE_REASON
    if str(p["date"] or "") < today_iso:
        return "the date has passed"
    # NOT A SKIP ANY MORE (2026-12-06). This used to refuse the send when
    # every member of the act was marked off that night, and the refusal
    # was invisible: `invite_to_slot` goes through `finalize`, so pressing
    # Offer Slot logged a pick, rolled it back and 409'd, leaving the
    # venue's board exactly as it was. Reported on gig 790, where the act's
    # one member had marked the whole week off from his own profile
    # (`member_days_off.artist_id = 0`, every band he plays in).
    #
    # The owner's rule, and the reason it is the right one: *"the band is
    # notified and can make a decision ... they might have a different
    # lineup they can play with"*. A member's day off is information the
    # BAND owns and can change, and the band is the only party who knows
    # whether a different line-up covers the night. So it travels WITH the
    # offer instead of stopping it -- `members_off_notice` composes the
    # sentence, `gig_hold` puts it in the offer email and the in-app row,
    # and the act can clear the date or decline knowing why.
    #
    # Uniform on purpose. The hard block used to sit on the one gesture
    # that commits nothing (declaring availability) and was absent from the
    # three that create an obligation -- booking, slot-booking and
    # accepting an offer all lost theirs in the 2026-10-05 partial-absence
    # pass. One rule now: every surface warns, none refuses.
    # 2026-11-23. The venue changed the night after this act answered, so
    # the answer is about a different night until they say otherwise. The
    # owner's rule: *"i think we should make them choose yes the change is
    # fine they can still play, or no now they cant play."* Silence is not
    # consent here -- sending the offer anyway is how an act gets booked
    # for hours it never agreed to, which is the whole reason the change
    # notice exists. Named rather than filtered, like every skip in this
    # function: a row that vanishes from Finalize leaves the venue
    # believing it sent something it did not.
    if p["reaffirm_needed_at"]:
        return ("they have not confirmed they can still play since you "
                "changed that night")
    if not p["picked_slot_id"]:
        return "no slot was recorded for the pick"
    if (p["slot_status"] or "") != "open":
        return f"the slot is no longer open (it is {p['slot_status'] or 'gone'})"
    matching = _open_slots_matching(db, p["gig_id"], p["artist_id"])
    if int(p["picked_slot_id"]) not in {int(s["id"]) for s in matching}:
        return "the act no longer matches that slot"
    # Re-asked here for the reason every rule in this function is: a pick
    # is a decision the venue may have made days ago, and in between it
    # can have offered that slot to somebody else through the other door.
    # Its own sentence -- "no longer matches that slot" would be a false
    # explanation of a true refusal.
    if int(p["picked_slot_id"]) in promised_slot_ids(
            db, p["gig_id"], exclude_artist_id=p["artist_id"]):
        return "that slot is already offered to another act"
    return None


class InviteRefused(LineupError):
    """An invite the venue may not send. Same shape as LineupError so the
    route unwraps it the way it already unwraps everything else."""


def invite_to_slot(db, venue_id, gig_id, artist_id, slot_id):
    """Offer ONE act ONE slot, without waiting for them to raise a hand.

    2026-11-21, the last of the three Phase 4 pieces. The board could ask
    an act whether it was free (`nudge_for_availability`) and could send an
    offer to an act that had already said yes (`pick` then `finalize`).
    What it could not do is the thing a hand-booking venue does most: *"I
    want this band on December 1, second slot"*, without a round trip
    through a question the venue already knows the answer to.

    **It is pick-then-finalize, not a new send path.** The availability row
    the act never created is written here, then `pick` and `finalize` do
    the rest -- so the expiry window, the `hold_status` guard, the Accept
    and Decline links, the rotation on a decline and every notification
    come from code that already exists and is already tested. A second
    sender would be a second set of those, and the two would drift.

    **Scoped exactly like the nudge**, through `_reachable`: the venue's
    approved preferred roster, nobody already answering or booked, no
    banned or tombstoned act, nothing on a draft or a past date. An invite
    is a stronger gesture than a question -- it is an offer the act can
    accept -- so widening its reach beyond the nudge's would be the wrong
    way round. A cold invite is a different feature with different
    consent, and the blast, which is that feature, is gated off at a
    `venue_books` venue on purpose.

    **Nothing is left behind.** The row is created on the act's behalf, so
    if the send does not happen -- the slot filled between the gates and
    the send, a transport failure -- it is deleted again. Left in place it
    would sit on the venue's own board as a PICKED availability, which is
    the screen saying an act raised a hand when it never did.

    Caller does not commit; this commits as it goes, because `finalize`
    does (each offer is committed before it is emailed so a later failure
    cannot roll back an email already sent).
    """
    gig, act = _reachable(db, venue_id, gig_id, artist_id, InviteRefused,
                          "invite them")
    if slot_id in (None, "", 0):
        raise InviteRefused(
            400, "Say which slot you are offering them.")

    # Theirs already? Then this is an ordinary pick, and the venue should
    # see it as one -- the act opted in and the board already lists them.
    existing = db.execute(
        text("""SELECT id, source FROM gig_waitlist
                 WHERE gig_id = :gid AND artist_id = :aid"""),
        {"gid": gig_id, "aid": artist_id}).mappings().first()
    if existing:
        # DEFENSIVE ONLY, and worth saying so rather than leaving the next
        # reader to hunt for the test that holds it: `_reachable` excludes
        # anyone who already has a row on this gig, so the only way to
        # arrive here is a race between that read and this INSERT -- two
        # venue users inviting the same act at the same moment. Dropping
        # this branch is an EQUIVALENT mutant for every path a test can
        # construct; what it changes in production is whether that race
        # answers with this sentence or with a `UNIQUE(gig_id, artist_id)`
        # IntegrityError as a 500.
        raise InviteRefused(
            409, "That act already has a row on this date -- open it on the "
                 "Line-up board instead.")

    db.execute(
        text("""INSERT INTO gig_waitlist
                    (gig_id, artist_id, source, position, added_post_creation)
                VALUES (:gid, :aid, 'availability', 0, 1)"""),
        {"gid": gig_id, "aid": artist_id})
    db.commit()
    created_id = db.execute(
        text("""SELECT id FROM gig_waitlist
                 WHERE gig_id = :gid AND artist_id = :aid"""),
        {"gid": gig_id, "aid": artist_id}).scalar()

    try:
        # Every slot rule is `pick`'s: open, on this gig, one this act can
        # play, and not already promised to somebody else.
        pick(db, venue_id, gig_id, artist_id, slot_id=slot_id)
        db.commit()
        rep = finalize(db, venue_id, gig_ids=[int(gig_id)],
                       artist_ids=[int(artist_id)])
    except Exception as _ie:
        _drop_invite_row(db, created_id)
        # SAY THAT THE PICK ABOVE DID NOT PERSIST (2026-12-06).
        #
        # `pick` logs `[LINEUP] ... picked artist=N for gig=N (not sent)`
        # at INFO, and it logs it BEFORE any commit -- which is honest on
        # the direct Pick endpoint, where the caller commits immediately,
        # and a lie here, because this path may roll the whole thing back
        # a moment later. Reading that line and the 409 beside it in the
        # journal is what sent a real investigation of gig 790 looking for
        # a `gig_waitlist` row that had never existed.
        #
        # The log cannot be moved into `pick` without either losing it on
        # the path where it IS true or making `pick` commit, so the
        # correction is recorded here instead: the journal now denies the
        # claim on the next line rather than leaving it standing.
        logger.warning("[LINEUP] invite ROLLED BACK venue=%s artist=%s "
                       "gig=%s slot=%s (%s) -- the 'picked' line above it "
                       "did not persist", venue_id, artist_id, gig_id,
                       slot_id, _ie)
        raise

    if not rep.get("sent"):
        # Two different failures hide behind an empty `sent`, and they want
        # opposite things done about them.
        #
        # A SKIP happened before anything moved: `_why_not_sendable`
        # refused the row and it is still a bare picked availability, so
        # the row this call invented has to go.
        #
        # An ERROR may have happened AFTER `finalize` flipped the row to
        # `source='hold'` and committed it -- it commits each offer before
        # emailing it, precisely so a later failure cannot roll back an
        # email already sent. That row is a LIVE offer: it has a token, the
        # act's own offers banner shows it, and `respond_to_hold_offer`
        # will honor it. Deleting it would destroy an offer the venue made,
        # so `_drop_invite_row`'s guard refuses, and the venue is told the
        # truth rather than "it did not go out".
        _drop_invite_row(db, created_id)
        survived = db.execute(
            text("SELECT source, offer_token FROM gig_waitlist WHERE id = :id"),
            {"id": created_id}).mappings().first()
        reason = ((rep.get("skipped") or [{}])[0].get("reason")
                  or (rep.get("errors") or [{}])[0].get("error")
                  or "something changed on this date")
        if survived:
            # NOT rolled back: the row is a live offer and `_drop_invite_row`
            # refused it. Logged as such, because the venue is being told
            # not to invite again and the journal has to agree.
            logger.warning("[LINEUP] invite SENT BUT NOT DELIVERED venue=%s "
                           "artist=%s gig=%s slot=%s (%s) -- the offer row "
                           "survives and is live", venue_id, artist_id,
                           gig_id, slot_id, reason)
            raise InviteRefused(
                502, f"The offer was created but sending it failed "
                     f"({reason}). It is live either way -- the act can see "
                     f"it in their offers -- so do not invite them again "
                     f"until you have checked.")
        # Same correction as the `except` arm above: `pick` has already
        # logged a pick that this line undoes.
        logger.warning("[LINEUP] invite ROLLED BACK venue=%s artist=%s "
                       "gig=%s slot=%s (%s) -- the 'picked' line above it "
                       "did not persist", venue_id, artist_id, gig_id,
                       slot_id, reason)
        raise InviteRefused(409, f"The invite did not go out: {reason}.")

    logger.info("[LINEUP] venue=%s invited artist=%s to gig=%s slot=%s",
                venue_id, artist_id, gig_id, slot_id)
    out = dict(rep["sent"][0])
    out.update({"ok": True, "artist_name": act["artist_name"],
                "venue_name": gig["venue_name"]})
    return out


def _drop_invite_row(db, waitlist_id):
    """Undo the row an invite wrote on the act's behalf.

    Only ever the row THIS call created, by id -- never "the row for this
    gig and artist", which on a retry would delete a real availability the
    act had meanwhile declared. Guarded on `source='availability'` and
    `finalized_at IS NULL` so a row that did go out cannot be swept away
    by a later failure in the same call.
    """
    if not waitlist_id:
        return
    try:
        db.execute(
            text("""DELETE FROM gig_waitlist
                     WHERE id = :id AND source = 'availability'
                       AND finalized_at IS NULL"""),
            {"id": waitlist_id})
        db.commit()
    except Exception as e:
        logger.warning("could not undo invite row %s: %s", waitlist_id, e)


def finalize(db, venue_id, gig_ids=None, artist_ids=None,
             window_hours=None):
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

    `gig_ids` / `artist_ids` narrow it. `invite_to_slot` passes both, for
    one act on one night, so that an invite goes through the one send path
    this feature has rather than a parallel copy of it -- the expiry, the
    `hold_status` guard, the accept and decline links, the rotation and
    every notification come from here.

    `window_hours` is how long the offers stay open (2026-11-23, the
    owner: *"24 hours is too fast. the user might be ok with 2 weeks!"*).
    Omitted, each gig keeps its own `hold_offer_window_hours` -- so
    `invite_to_slot` and every caller that predates the setting behave
    exactly as before. Given, it is clamped PER GIG so an offer cannot
    outlive the night it is about; `clamp_offer_window` explains why that
    arithmetic is in the venue's clock. Each sent row reports the window
    it actually got and whether the gig's date shortened it.
    """
    import secrets
    from backend.services import gig_hold

    picks = picks_for_venue(db, venue_id, gig_ids, artist_ids)
    # Bound once, in the venue's clock, and reused for both the
    # past-date refusal and the offer-window clamp (CLAUDE.md: bind the
    # result rather than asking SQL for the time).
    today_date = venue_today(db, venue_id)
    today_iso = today_date.isoformat()

    sent, skipped, errors = [], [], []
    touched_gigs = set()

    for p in picks:
        label = {"gig_id": int(p["gig_id"]), "artist_id": int(p["artist_id"]),
                 "artist_name": p["artist_name"], "date": p["date"]}
        reason = _why_not_sendable(db, p, today_iso, venue_id=venue_id)
        if reason:
            skipped.append({**label, "reason": reason})
            continue
        try:
            # Window: what the venue asked for on THIS send, clamped so
            # the offer cannot expire after the show; the gig's own
            # setting when the caller named nothing.
            gig_win = db.execute(
                text("""SELECT COALESCE(hold_offer_window_hours, 24) AS win
                        FROM gigs WHERE id = :gid"""),
                {"gid": p["gig_id"]}
            ).scalar() or 24
            win, capped = clamp_offer_window(
                window_hours, p["date"], today_date, gig_win)
            label["window_hours"] = int(win)
            label["window_capped_by_date"] = bool(capped)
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


# ── an offer that is out ──────────────────────────────────────────────────
#
# 2026-11-24, the owner, having just pressed Send Offers for This Night:
#
#   *"the upper part of the Edit Gig modal only shows 'Available for this
#   date / No act has marked itself available for this date yet'... so, not
#   sure how this should work but this is wrong now. the user should now be
#   told they have an offer out to Test Artist New, they have 1 week or
#   whatever was selected to respond, maybe a countdown, how many days
#   left, etc... There should be a revoke offer, etc... AND, the
#   availability list should still be shown so user can always see who is
#   in line for this gig"*
#
# He was reading a true screen that said a false thing. `finalize` flips
# the picked row to `source = 'hold'` and stamps `finalized_at`, and
# `roster_for_gig` selects `source = 'availability' AND finalized_at IS
# NULL` -- correctly, because a finalized act has gone past answering. So
# the one act on that night vanished from the only panel that night has,
# and the panel's empty state then said nobody had answered. The venue
# pressed the button and the screen forgot the act.
#
# The same gap ran through the calendar: `has_active_waitlist` excludes
# `source = 'hold'` rows by design (Jun 2026), so the bubble stayed green
# and said OPEN while an offer was outstanding on it.
#
# So the offers are their own feed, read by the night's panel and the
# bubble, and `revoke_offer` is the way back out -- which `unpick` has
# been pointing at since Phase 3 ("Cancel the offer from the gig's hold
# panel instead, so they are told") without such a door existing for a
# lineup offer.

def offers_for_gig(db, gig_id):
    """Every offer this night has out, and how each one ended.

    Outstanding first, then answered -- which is the order the venue reads
    them in: what am I waiting on, then what did I hear.

    `state` is derived here rather than stored, from the same three flags
    every other hold surface reads:

      * `out`       -- sent, unanswered, not yet expired. `hours_left` is
                       how long the act still has.
      * `accepted`  -- the act holds a committed slot on this gig now.
                       Checked against `gig_slots` rather than inferred
                       from the waitlist row, because acceptance is
                       recorded on the SLOT (`respond_to_hold_offer`) and
                       the row keeps its sent flags either way.
      * `declined`  -- the act said no.
      * `expired`   -- the window closed with no answer.

    The clock: `offer_expires_at` is written by `finalize` from
    `datetime.utcnow()`, so it is UTC and is compared against UTC here.
    That is the one clock in this file that is NOT the venue's -- an
    offer's deadline is a duration from when it was sent, not a date in
    the venue's calendar (CLAUDE.md's three clocks: the gig's DATE is
    venue-local and nothing here touches it).
    """
    rows = db.execute(
        text("""
            SELECT w.id AS waitlist_id, w.artist_id, w.picked_slot_id,
                   w.offer_sent_at, w.offer_expires_at, w.offer_declined,
                   w.reminder_sent_at, w.finalized_at,
                   -- The act's own words when it said no (2026-12-07).
                   -- SELECTED here or the board cannot show it: the
                   -- `.get()`-returns-None trap `tests/test_repertoire.py`
                   -- exists for -- a filter reading a column its query
                   -- never selected looks correct and sees nothing.
                   w.decline_reason,
                   a.name AS artist_name, a.artist_type, a.band_formats,
                   a.repertoire, a.styles, a.tribute_to, a.city, a.state,
                   s.slot_number AS slot_number,
                   s.start_time  AS slot_start,
                   s.end_time    AS slot_end,
                   EXISTS (SELECT 1 FROM gig_slots gs
                            WHERE gs.gig_id = w.gig_id
                              AND gs.artist_id = w.artist_id
                              AND gs.status IN {COMMITTED}) AS accepted
              FROM gig_waitlist w
              JOIN artists a ON a.id = w.artist_id
              LEFT JOIN gig_slots s ON s.id = w.picked_slot_id
             WHERE w.gig_id = :gid
               AND w.source = 'hold'
               AND w.offer_sent = 1
               AND a.deleted_at IS NULL
             ORDER BY w.offer_sent_at DESC, w.id DESC
        """.replace("{COMMITTED}", COMMITTED_SLOT_STATUSES)),
        {"gid": gig_id}
    ).mappings().all()

    now = _dt.utcnow()
    out = []
    for r in rows:
        exp = _parse_utc(r["offer_expires_at"])
        accepted = bool(r["accepted"])
        declined = bool(r["offer_declined"])
        expired = bool(exp and not accepted and not declined and now > exp)
        state = ("accepted" if accepted else "declined" if declined
                 else "expired" if expired else "out")
        hours_left = None
        if state == "out" and exp:
            hours_left = round((exp - now).total_seconds() / 3600.0, 2)
        out.append({
            "waitlist_id": r["waitlist_id"],
            "artist_id": int(r["artist_id"]),
            "artist_name": r["artist_name"] or "Artist",
            "artist_type": r["artist_type"] or "",
            "band_formats": r["band_formats"] or "",
            "repertoire": r["repertoire"] or "",
            "styles": r["styles"] or "",
            "tribute_to": r["tribute_to"] or "",
            "city": r["city"] or "",
            "state_name": r["state"] or "",
            # Only on a DECLINE. An expired offer has no note (nobody
            # typed one), and carrying a stale one onto any other state
            # would caption a live offer with a refusal.
            "decline_reason": ((r["decline_reason"] or "").strip()
                               if state == "declined" else ""),
            "slot_id": int(r["picked_slot_id"]) if r["picked_slot_id"] else None,
            "slot_number": r["slot_number"],
            "slot_start": r["slot_start"] or "",
            "slot_end": r["slot_end"] or "",
            "sent_at": r["offer_sent_at"],
            "expires_at": r["offer_expires_at"],
            "reminder_sent": bool(r["reminder_sent_at"]),
            # A lineup offer carries `finalized_at`; a hold started at gig
            # creation does not. The panel says "offer out" either way --
            # the venue is owed the fact whichever door sent it -- but the
            # legacy hold panel keys off this to stay out of the way.
            "from_lineup": bool(r["finalized_at"]),
            "state": state,
            "hours_left": hours_left,
            # Why this offer cannot be accepted even though it is out:
            # None, or `filled` / `retyped` / `gone` from `offered_slots`
            # (2026-11-27). The hourly sweep withdraws these and tells
            # both sides, so this is a window of minutes rather than a
            # resting state -- but it is the window in which the venue is
            # looking at the night, and the panel used to spend it saying
            # "offer out, 24 hours left" with no slot named at all.
            "picked_unavailable": _picked_unavailable(
                db, gig_id, int(r["artist_id"]))
            if (state == "out" and r["picked_slot_id"]) else None,
        })
    # Outstanding first; `ORDER BY` already has the rest newest-first.
    out.sort(key=lambda o: 0 if o["state"] == "out" else 1)
    return out


def _picked_unavailable(db, gig_id, artist_id):
    """`offered_slots`' reason for one offer, or None. Never raises -- an
    unreadable reason must not cost the venue the whole panel."""
    try:
        from backend.services.gig_hold import offered_slots
        return offered_slots(db, int(gig_id), int(artist_id))[2]
    except Exception as e:
        logger.warning("offers panel: slot check failed gig=%s artist=%s: "
                       "%s", gig_id, artist_id, e)
        return None


def _parse_utc(val):
    """A stored UTC timestamp as a naive datetime, or None.

    Both engines and both writers end up here: `finalize` writes
    `"%Y-%m-%d %H:%M:%S"`, `CURRENT_TIMESTAMP` writes the same, and a
    driver may hand back a real `datetime`. A value this cannot read is
    None rather than an exception -- an unreadable deadline must not cost
    the venue the whole panel.
    """
    if not val:
        return None
    if isinstance(val, _dt):
        return val
    s = str(val).replace("T", " ").split(".")[0]
    try:
        return _dt.strptime(s, "%Y-%m-%d %H:%M:%S")
    except Exception:
        try:
            return _dt.strptime(s[:10], "%Y-%m-%d")
        except Exception:
            return None


def revoke_offer(db, venue_id, gig_id, artist_id):
    """Take back an offer that is still out, and tell the act.

    The act goes back to being available and still PICKED: `picked_at` and
    `picked_slot_id` survive, so the venue that revoked by mistake, or
    revoked to change the window, can press Send again without rebuilding
    its choice. `unpick` is the way to drop the act entirely.

    Refused once answered. An accepted offer is a booking and is cancelled
    through the booking's own door, which handles the money and the
    contract; a declined or expired one has nothing left to take back.

    The artist is TOLD, by email and in-app. That is the whole difference
    between this and the hold panel's Skip Current Artist, which marks the
    row declined and says nothing -- defensible for a rotation that
    immediately offers the next act, and not defensible here, where the
    act is holding a date for a venue that has gone quiet.

    Caller commits. The notification is sent after that commit, so a
    transport failure cannot roll the revoke back -- see the ordering note
    in `send_availability_nudge`, which has the same shape for the same
    reason.
    """
    row = db.execute(
        text("""SELECT w.id, w.artist_id, w.offer_declined, w.offer_expires_at,
                       w.picked_slot_id, w.finalized_at,
                       a.name AS artist_name, a.deleted_at AS artist_deleted,
                       g.venue_id, g.date, g.status AS gig_status,
                       v.venue_name
                  FROM gig_waitlist w
                  JOIN gigs g ON g.id = w.gig_id
                  JOIN venues v ON v.id = g.venue_id
                  LEFT JOIN artists a ON a.id = w.artist_id
                 WHERE w.gig_id = :gid AND w.artist_id = :aid
                   AND w.source = 'hold' AND w.offer_sent = 1
                 ORDER BY w.id DESC LIMIT 1"""),
        {"gid": gig_id, "aid": artist_id}
    ).mappings().first()
    if not row:
        raise LineupError(404, "There is no offer out to that act for this date.")
    if int(row["venue_id"]) != int(venue_id):
        raise LineupError(403, "That gig belongs to another venue.")

    accepted = db.execute(
        text(f"""SELECT 1 FROM gig_slots
                  WHERE gig_id = :gid AND artist_id = :aid
                    AND status IN {COMMITTED_SLOT_STATUSES}"""),
        {"gid": gig_id, "aid": artist_id}
    ).first()
    if accepted:
        raise LineupError(
            409, f"{row['artist_name'] or 'That act'} has already accepted "
                 f"this date. Cancel the booking instead, so the contract "
                 f"and any payment are cancelled with it.")
    if row["offer_declined"]:
        raise LineupError(409, "That act already declined this offer.")
    exp = _parse_utc(row["offer_expires_at"])
    if exp and _dt.utcnow() > exp:
        raise LineupError(
            409, "That offer has already expired, so there is nothing to "
                 "take back.")

    # A BUNDLED offer is not this door's to take back (2026-11-24).
    # `start_series_hold` sends one email covering every date in a
    # recurring series, and every one of those rows carries the SAME
    # `offer_token` -- that is how `respond_to_series_hold_offer` finds
    # the set. Nulling one row's token would leave the act holding an
    # email that still works and silently no longer covers the night it
    # names. Those gigs keep the hold panel (they have no `finalized_at`,
    # so `from_lineup` is false), which is where a series is managed.
    shared = db.execute(
        text("""SELECT COUNT(DISTINCT gig_id) FROM gig_waitlist
                 WHERE offer_token = (SELECT offer_token FROM gig_waitlist
                                       WHERE id = :id)
                   AND offer_token IS NOT NULL"""),
        {"id": row["id"]}
    ).scalar()
    if (shared or 0) > 1:
        raise LineupError(
            409, "That offer covers several dates in a recurring series, so "
                 "it has to be handled from the gig's hold panel \u2014 "
                 "taking back one night on its own would leave them holding "
                 "an email that no longer matches.")

    # Back to an availability, keeping the pick. Every offer flag is
    # cleared, the token included: a revoked offer's Accept link must stop
    # working, and `respond_to_hold_offer` finds the row by token alone.
    db.execute(
        text("""UPDATE gig_waitlist
                SET source = 'availability',
                    finalized_at = NULL,
                    offer_sent = 0,
                    offer_sent_at = NULL,
                    offer_expires_at = NULL,
                    offer_token = NULL,
                    offer_declined = 0,
                    reminder_sent_at = NULL,
                    notified = 0,
                    notified_at = NULL
                WHERE id = :id"""),
        {"id": row["id"]}
    )
    # `hold_status = 'active'` is what keeps the platform from broadcasting
    # a night whose line-up is being decided (six queries read it). With no
    # offer left out there is nothing to protect, and leaving it set keeps
    # the gig out of its own blasts for nothing -- so it is cleared, but
    # only when this was the LAST live offer on the night. A multi-slot gig
    # can have two offers out and revoking one must not unlock the other.
    others = db.execute(
        text("""SELECT COUNT(*) FROM gig_waitlist
                 WHERE gig_id = :gid AND source = 'hold' AND offer_sent = 1
                   AND (offer_declined = 0 OR offer_declined IS NULL)
                   AND id != :id"""),
        {"gid": gig_id, "id": row["id"]}
    ).scalar()
    if not (others or 0):
        db.execute(
            text("""UPDATE gigs SET hold_status = NULL
                     WHERE id = :gid AND hold_status = 'active'"""),
            {"gid": gig_id})

    # The act's PROMPT goes with the offer (2026-12-01). `notify_offer_
    # revoked` tells them it was withdrawn, and leaving the original row
    # beside that notice gives them a live "Respond to this offer" link
    # for an offer the server will now refuse -- which is the dead-button
    # shape, with a contradiction next to it.
    #
    # The caller commits, and this is a DELETE of a cosmetic row rather
    # than part of the revoke, so it is fine either side of that commit;
    # `clear_actioned` commits its own statement and never raises.
    try:
        from backend.services.notification_service import clear_actioned
        clear_actioned(db, "hold_offer", artist_id=int(artist_id),
                       gig_id=int(gig_id))
    except Exception as _ce:
        logger.warning("[LINEUP] offer revoked but the act's prompt stayed "
                       "(gig=%s artist=%s): %s", gig_id, artist_id, _ce)

    logger.info("[LINEUP] venue=%s revoked offer to artist=%s on gig=%s",
                venue_id, artist_id, gig_id)
    return {"ok": True, "gig_id": int(gig_id), "artist_id": int(artist_id),
            "artist_name": row["artist_name"] or "Artist",
            "slot_id": int(row["picked_slot_id"]) if row["picked_slot_id"] else None,
            "date": str(row["date"] or ""),
            "venue_name": row["venue_name"] or "",
            "still_picked": bool(row["picked_slot_id"])}


def reopen_offer(db, venue_id, gig_id, artist_id):
    """Put an answered-or-lapsed offer back on the board so it can be sent
    again. Tells the act nothing, because nothing has happened to them.

    2026-11-24, found reviewing this framework rather than reported. After
    a decline or an expiry the row stays `source='hold'` with its flags
    set, and that is a dead end for the VENUE: `pick` refuses a row that
    is not an availability, and `invite_to_slot` is scoped through
    `awaiting_reply`, which excludes anyone holding a row on the gig. So
    the night could never be offered to that act again, by any door.

    For a decline that is defensible -- the venue's next move is somebody
    else. For an EXPIRY it is not: an offer nobody answered is most often
    an email nobody saw, and "send it again with a longer window" is the
    obvious move and was impossible. (The ARTIST could always re-open it
    from their side by marking themselves available again; the venue had
    no equivalent.)

    What it does NOT do is send. The row returns to AVAILABLE and the
    venue presses Send Offers as usual, so the new offer gets a fresh
    window, a fresh token and the whole `finalize` path -- rather than a
    second sender that would drift from it.

    The pick is NOT carried over, for the same reason the artist-side
    re-join drops it: the act declined or ignored that slot, and re-arming
    Finalize to send the identical offer is not what "offer again" means.
    The venue picks again, on the board this puts the act back on.

    Caller commits.
    """
    row = db.execute(
        text("""SELECT w.id, w.offer_declined, w.offer_expires_at,
                       w.picked_slot_id, a.name AS artist_name,
                       g.venue_id, g.status AS gig_status, g.date
                  FROM gig_waitlist w
                  JOIN gigs g ON g.id = w.gig_id
                  LEFT JOIN artists a ON a.id = w.artist_id
                 WHERE w.gig_id = :gid AND w.artist_id = :aid
                   AND w.source = 'hold' AND w.offer_sent = 1
                 ORDER BY w.id DESC LIMIT 1"""),
        {"gid": gig_id, "aid": artist_id}
    ).mappings().first()
    if not row:
        raise LineupError(404, "There is no past offer to that act for this date.")
    if int(row["venue_id"]) != int(venue_id):
        raise LineupError(403, "That gig belongs to another venue.")
    if (row["gig_status"] or "") == "cancelled":
        raise LineupError(409, "That gig has been cancelled.")
    if str(row["date"] or "") < venue_today(db, venue_id).isoformat():
        raise LineupError(409, "That date has already passed.")

    accepted = db.execute(
        text(f"""SELECT 1 FROM gig_slots
                  WHERE gig_id = :gid AND artist_id = :aid
                    AND status IN {COMMITTED_SLOT_STATUSES}"""),
        {"gid": gig_id, "aid": artist_id}
    ).first()
    if accepted:
        raise LineupError(
            409, f"{row['artist_name'] or 'That act'} already accepted this "
                 f"date -- they are on the line-up.")

    exp = _parse_utc(row["offer_expires_at"])
    still_out = (not row["offer_declined"]
                 and (exp is None or _dt.utcnow() <= exp))
    if still_out:
        raise LineupError(
            409, "That offer is still open. Revoke it first if you want to "
                 "send a different one.")

    db.execute(
        text("""UPDATE gig_waitlist
                SET source = 'availability',
                    finalized_at = NULL,
                    offer_sent = 0,
                    offer_sent_at = NULL,
                    offer_expires_at = NULL,
                    offer_token = NULL,
                    offer_declined = 0,
                    reminder_sent_at = NULL,
                    notified = 0,
                    notified_at = NULL,
                    picked_at = NULL,
                    picked_slot_id = NULL
                WHERE id = :id"""),
        {"id": row["id"]}
    )
    # Same last-offer rule as `revoke_offer`: `hold_status='active'` is
    # protecting a night with an offer on it, and this night may no longer
    # have one.
    others = db.execute(
        text("""SELECT COUNT(*) FROM gig_waitlist
                 WHERE gig_id = :gid AND source = 'hold' AND offer_sent = 1
                   AND (offer_declined = 0 OR offer_declined IS NULL)
                   AND id != :id"""),
        {"gid": gig_id, "id": row["id"]}
    ).scalar()
    if not (others or 0):
        db.execute(
            text("""UPDATE gigs SET hold_status = NULL
                     WHERE id = :gid AND hold_status IN ('active', 'exhausted')"""),
            {"gid": gig_id})

    logger.info("[LINEUP] venue=%s re-opened artist=%s on gig=%s "
                "(available again, nothing sent)", venue_id, artist_id, gig_id)
    return {"ok": True, "gig_id": int(gig_id), "artist_id": int(artist_id),
            "artist_name": row["artist_name"] or "Artist",
            "sent": False}


def notify_offer_revoked(db, gig_id, artist_id):
    """Tell the act their offer was taken back. Email + in-app.

    Separate from `revoke_offer` and called after its commit: the state
    change is what must not be lost, and `_dispatch_template` swallows its
    own transport failures (the platform's standing choice), so a failure
    here leaves a revoked offer and a logged send error rather than a
    half-revoked row.
    """
    act = db.execute(
        text("""SELECT a.id, a.name, g.date, g.venue_id, v.venue_name
                  FROM artists a, gigs g JOIN venues v ON v.id = g.venue_id
                 WHERE a.id = :aid AND g.id = :gid"""),
        {"aid": artist_id, "gid": gig_id}
    ).mappings().first()
    if not act:
        return {"emailed": 0}
    try:
        from backend.services.email_dispatch import format_email_date
        date_display = format_email_date(act["date"])
    except Exception:
        date_display = str(act["date"])

    variables = {
        "artist_name": act["name"] or "there",
        "venue_name": act["venue_name"] or "the venue",
        "date": date_display,
        "artist_id": int(artist_id),
        "gig_id": int(gig_id),
    }
    # The four axes on every gig email (CLAUDE.md). No `artist_id` passed:
    # the night is no longer this act's, so what is described is what the
    # NIGHT accepts -- the same reading `_nudge_vars` gives.
    try:
        from backend.services import gig_pay as _gp
        variables.update(_gp.email_lineup_vars(db, gig_id))
    except Exception as e:
        logger.warning("revoke vars: lineup lookup failed gig=%s: %s",
                       gig_id, e)

    emails = _nudge_recipients(db, artist_id)
    from backend.services.gig_hold import _dispatch_template
    for to in emails:
        _dispatch_template(db, to_email=to,
                           template_key="venue_offer_revoked",
                           vars=variables, venue_id=act["venue_id"])

    try:
        from backend.services.notification_service import create_notification
        from backend.utils import get_all_entity_users
        venue = act["venue_name"] or "A venue"
        title = f"{venue} took back the offer for {date_display}"
        body = (f"{venue} has withdrawn the offer for {date_display}. The "
                f"date is no longer held for you. You are still on their "
                f"list as available for it, so they may come back to you.")
        for u in (get_all_entity_users(db, "artist", artist_id) or []):
            create_notification(db, u["user_id"], "offer_revoked",
                                title, body, gig_id=int(gig_id),
                                venue_id=int(act["venue_id"]),
                                artist_id=int(artist_id),
                                entity_type="artist", entity_id=int(artist_id))
        db.commit()
    except Exception as e:
        logger.warning("revoke notification failed artist=%s gig=%s: %s",
                       artist_id, gig_id, e)
    return {"emailed": len(emails)}


# ── asking the roster about several nights at once ──────────────────────
#
# 2026-11-22, the owner, looking at a night nobody had been asked about:
# *"this is where we need ability to send this out, or choose multiple new
# gigs to send out?"*
#
# `send_availability_nudge` is one act, one night, and its docstring says
# why that was right: *"nudge everybody is the blast wearing a different
# hat"*. That reasoning was about reaching STRANGERS, which the blast does
# and which is switched off at a hand-booking venue. This reaches the
# venue's own approved roster, which is the set every other gesture here is
# already scoped to -- so the objection does not apply, and the owner asked
# for the batch.
#
# What the volume forces, though, is the SHAPE. Thirty acts across ten
# nights is three hundred nudges if each pair gets its own email, and the
# owner had just had the digest cut down for exactly that reason. So this
# sends **one email per artist** listing the dates it could play. The
# claim stays per (gig, artist), because the ledger, the cooldown and
# `release_nudge` are all per pair and re-deriving them per batch would be
# a second idempotency rule.


def _ask_dates_targets(db, venue_id, gig_ids):
    """artist_id -> {act, gigs: [(gig_row, slots)]}, from one source.

    `awaiting_reply` per gig, which is the whole point: every gate --
    banned, already answered, already booked, tombstoned, not preferred,
    wrong type for this night -- is that function's, so a batch cannot
    reach somebody the single ask would refuse. An act that fits Friday
    and not Saturday appears under Friday only.
    """
    by_artist = {}
    for gid in gig_ids:
        try:
            rows = awaiting_reply(db, venue_id, gid)
        except Exception as e:
            logger.warning("ask_dates: awaiting_reply failed venue=%s "
                           "gig=%s: %s", venue_id, gid, e)
            continue
        gig = db.execute(
            text("""SELECT g.id, g.venue_id, g.date, g.start_time,
                           g.end_time, g.pay, g.title, g.artist_type,
                           g.band_formats, g.pay_solo, g.pay_duo,
                           g.pay_trio, g.pay_full_band,
                           v.venue_name
                      FROM gigs g JOIN venues v ON v.id = g.venue_id
                     WHERE g.id = :gid"""),
            {"gid": gid}).mappings().first()
        if not gig:
            continue
        for a in rows:
            # An act that fits no open slot tonight could not be picked
            # even if it answered, so asking it is a question with no
            # possible use. Same test the row's own button makes.
            if not a.get("matches_a_slot"):
                continue
            slot = by_artist.setdefault(
                int(a["artist_id"]), {"act": a, "gigs": []})
            slot["gigs"].append((dict(gig), a.get("matching_slots") or []))
    return by_artist


def ask_dates(db, venue_id, gig_ids, artist_ids=None):
    """Ask the roster about several nights. One email each.

    `artist_ids` narrows WHO is asked, not what they are asked about.
    2026-11-23, the owner, on the Publish All modal: *"so user can choose
    to send an email to all or whomever they choose from the list"*. The
    filter is applied to `_ask_dates_targets`' result rather than inside
    it, so every gate still comes from `awaiting_reply` and a named
    artist cannot be reached here that the single ask would refuse --
    naming somebody is a narrowing, never a license.

    Every night is validated the way `nudge_for_availability` validates
    one: published, open, upcoming, this venue's. A draft is refused
    rather than skipped quietly -- an artist cannot SEE an unpublished
    date, so the email would link them to a gig that does not exist for
    anybody, and the picker greys those out for the same reason.

    The report names every skip. A send that quietly covers eight of ten
    nights is this feature's worst failure, the same one `finalize`'s
    report exists to prevent.
    """
    ids = []
    for g in (gig_ids or []):
        try:
            ids.append(int(g))
        except (TypeError, ValueError):
            raise LineupError(400, "gig_ids must be a list of gig ids.")
    ids = sorted(set(ids))
    if not ids:
        raise LineupError(400, "Pick at least one date to ask about.")

    wanted = None
    if artist_ids is not None:
        wanted = set()
        for a in (artist_ids or []):
            try:
                wanted.add(int(a))
            except (TypeError, ValueError):
                raise LineupError(400,
                                  "artist_ids must be a list of artist ids.")
        if not wanted:
            raise LineupError(400, "Pick at least one artist to ask.")

    # 2026-11-24: venue-level, so it is asked once rather than per gig.
    # Every id below belongs to this venue or is skipped as another's, so
    # one answer covers the whole call -- and refusing the CALL rather
    # than every row keeps the venue from reading a list of twelve
    # identical reasons.
    if not venue_can_reach_artists(db, venue_id):
        raise LineupError(
            409, f"{NOT_LIVE_REASON.capitalize()}. Switch your venue live "
                 f"under Settings and you can ask your artists about "
                 f"these dates.")

    today = venue_today(db, venue_id).isoformat()
    rows = db.execute(
        text("""SELECT id, venue_id, date, status,
                       COALESCE(is_draft, 0) AS is_draft
                  FROM gigs
                 WHERE id IN :ids"""
             ).bindparams(bindparam("ids", expanding=True)),
        {"ids": ids}).mappings().all()
    found = {int(r["id"]): r for r in rows}

    askable, skipped = [], []
    for gid in ids:
        r = found.get(gid)
        if not r:
            skipped.append({"gig_id": gid, "reason": "that date no longer exists"})
        elif int(r["venue_id"]) != int(venue_id):
            # Not "not found": the caller named a gig it does not own, and
            # saying so is the honest answer to a request we refuse.
            skipped.append({"gig_id": gid,
                            "reason": "that date belongs to another venue"})
        elif int(r["is_draft"] or 0):
            skipped.append({"gig_id": gid, "date": r["date"],
                            "reason": "still a draft — publish it first"})
        elif (r["status"] or "") != "open":
            skipped.append({"gig_id": gid, "date": r["date"],
                            "reason": f"this date is {r['status']}"})
        elif str(r["date"])[:10] < today:
            skipped.append({"gig_id": gid, "date": r["date"],
                            "reason": "that date has passed"})
        else:
            askable.append(gid)

    if not askable:
        raise LineupError(
            409, "None of those dates can be asked about yet. "
                 + (skipped[0]["reason"] if skipped else ""))

    targets = _ask_dates_targets(db, venue_id, askable)
    if not targets:
        raise LineupError(
            409, "Nobody on your preferred list is waiting to be asked "
                 "about those dates. Approve some artists first, or they "
                 "have all answered already.")
    if wanted is not None:
        # Narrowing only. An id the venue named that `awaiting_reply` did
        # not return is dropped here rather than reached, and said so --
        # the alternative is a send that quietly covers three of the five
        # acts the venue ticked, which is this feature's worst failure
        # shape (see `finalize`'s report).
        missing = sorted(wanted - set(targets))
        targets = {a: t for a, t in targets.items() if a in wanted}
        if not targets:
            raise LineupError(
                409, "None of the artists you picked can be asked about "
                     "those dates -- they may have answered already, be "
                     "booked on them, or not match what any night needs.")
        for aid in missing:
            skipped.append({"artist_id": aid,
                            "reason": "not waiting on any of those dates"})

    sent, cooling, failed = [], [], []
    for aid, t in sorted(targets.items()):
        # Claim per (gig, artist), so the cooldown and `release_nudge`
        # keep working exactly as they do for the single ask.
        claimed = []
        for gig, slots in t["gigs"]:
            if _claim_nudge(db, venue_id, int(gig["id"]), aid):
                claimed.append((gig, slots))
        db.commit()
        if not claimed:
            cooling.append({"artist_id": aid,
                            "artist_name": t["act"]["artist_name"],
                            "reason": f"asked in the last "
                                      f"{cooldown_label()}"})
            continue
        try:
            pairs = _nudge_recipient_pairs(db, aid)
            if not pairs:
                raise LineupError(409, "no email address on file")
            # PER RECIPIENT, because the answer links are signed FOR a
            # user and `check_artist_access` is what the token path leans
            # on. One body shared across a band would attribute every
            # answer to whoever happened to sort first, and a member
            # removed from the act since the send would hold links that
            # no longer pass.
            from backend.services.gig_hold import _dispatch_template
            for to, uid in pairs:
                _dispatch_template(
                    db, to_email=to,
                    template_key="venue_availability_multi_ask",
                    vars=_multi_ask_vars(db, t["act"], claimed,
                                         user_id=uid),
                    venue_id=venue_id)
            emails = [em for em, _u in pairs]
            _multi_ask_notification(db, claimed, t["act"])
            sent.append({"artist_id": aid,
                         "artist_name": t["act"]["artist_name"],
                         "date_count": len(claimed),
                         "emailed": len(emails)})
        except Exception as e:
            # Every claim back, for the same reason the single ask gives
            # one back: a nudge nobody received did not happen, and
            # holding the slot would lock the venue out for two days.
            for gig, _s in claimed:
                release_nudge(db, int(gig["id"]), aid)
            db.commit()
            logger.warning("ask_dates: send failed venue=%s artist=%s: %s",
                           venue_id, aid, e)
            failed.append({"artist_id": aid,
                           "artist_name": t["act"]["artist_name"],
                           "reason": str(getattr(e, "message", e))})

    # Nothing sent and nothing even attempted means every act is inside
    # its cooldown on every night picked. Returning ok with asked_count 0
    # would read as the button not working -- the silent no-op this
    # feature keeps having to avoid. A FAILED send is different and still
    # returns its report, because the venue needs to see which acts to
    # retry rather than one sentence replacing the whole list.
    if not sent and not failed and cooling:
        raise LineupError(
            429,
            "You already asked everyone about "
            + ("that date" if len(askable) == 1 else "those dates")
            + f" in the last {cooldown_label()}. Give them a "
              "little longer, or pick dates you have not asked about yet.")

    logger.info("[LINEUP] venue=%s ask_dates nights=%d asked=%d cooling=%d "
                "failed=%d", venue_id, len(askable), len(sent), len(cooling),
                len(failed))
    return {
        "ok": True,
        "night_count": len(askable),
        "asked_count": len(sent),
        "asked": sent,
        "cooling": cooling,
        "cooling_count": len(cooling),
        "failed": failed,
        "failed_count": len(failed),
        "skipped": skipped,
        "skipped_count": len(skipped),
    }


# The artist's two answers, in the colours the website uses for them.
# CLAUDE.md: `#10b981` with BLACK text and `#ef4444` with WHITE -- the
# calendar's own pair, copied rather than picked again, because black on
# a dark red is unreadable and light text on this green is washed out.
# An email cannot ask a stylesheet, so the values are inline here and
# `tests/test_the_email_answers_without_a_login.py` pins them against
# the page that owns them.
ANSWER_YES = "#10b981"
ANSWER_NO = "#ef4444"
ON_YES = "#000000"
ON_NO = "#ffffff"

# The labels, which must be the ones on the website. 2026-12-04, the
# owner: *"we have a button 'I can play this date', but not a 'Can't
# Play' button. Make these two buttons the same as the website 'I'm
# Available' and 'Can't Play'"*. A third wording for the same gesture is
# how an artist ends up unsure whether the email and the site are asking
# the same question.
ANSWER_YES_LABEL = "I\u2019m Available"
ANSWER_NO_LABEL = "Can\u2019t Play"


def answer_buttons_html(gig_id, artist_id, user_id=None):
    """The two answer buttons for one date, as an email can render them.

    BOTH answers, because one was the whole of the owner's report: the
    row offered *"I can play this date"* and nothing else, so an act that
    could NOT play had no way to say so from the email -- and "has not
    answered" and "answered no" are two different states the venue reads
    differently (`gig_artist_declines`, CLAUDE.md).

    No login. The links are signed with `gig_reminders.sign_response_token`,
    the same token the venue-fired reminder's *"Can't play this one"* link
    has used for months, so there is one token type and one max-age for
    answering a gig from an inbox. With no `user_id` to sign for there are
    NO buttons rather than dead ones: an unsigned link cannot pass
    `check_artist_access`, and a button that 400s is worse than a button
    that is not there -- the *"Mark Your Available Dates"* link below
    still works, because that one goes through the login.

    The href lands on a CONFIRM page, never on a write. Mail clients and
    link scanners fetch every URL in a message before the recipient sees
    it, so a GET that recorded would answer for people who never clicked.
    `/api/gig-response/{token}` made that decision first and says so.
    """
    if not user_id:
        return ""
    try:
        from backend.services import gig_reminders as _gr
        tok = _gr.sign_response_token(int(gig_id), int(artist_id),
                                      int(user_id))
    except Exception as e:                      # pragma: no cover
        logger.warning("answer token failed gig=%s artist=%s: %s",
                       gig_id, artist_id, e)
        return ""
    base = f"https://gigsfill.com/api/availability-response/{tok}"
    btn = ("display:inline-block;margin-top:8px;margin-right:8px;"
           "padding:9px 16px;border-radius:6px;font-size:13px;"
           "font-weight:700;text-decoration:none;font-family:"
           "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,"
           "'Helvetica Neue',Arial,sans-serif;")
    return (
        f'<a href="{base}?a=yes" style="{btn}background-color:{ANSWER_YES};'
        f'border:1px solid {ANSWER_YES};color:{ON_YES};">'
        f'{ANSWER_YES_LABEL}</a>'
        f'<a href="{base}?a=no" style="{btn}background-color:{ANSWER_NO};'
        f'border:1px solid {ANSWER_NO};color:{ON_NO};">'
        f'{ANSWER_NO_LABEL}</a>')


def _multi_ask_vars(db, act, claimed, user_id=None):
    """What `venue_availability_multi_ask` declares, and only that.

    Every variable the template names is here and every variable here is
    named by it -- one the sender does not supply mails as a literal
    `{{tag}}` (CLAUDE.md), and a hint promising one is the same bug seen
    from the admin side.

    `dates_table_rows` is the body: one block per night, with that night's
    own slots, line-ups and pay. Built here rather than in the template
    because the number of nights is the venue's choice, and
    `email_template_sections_dont_nest` means a repeating block cannot be
    expressed in the template language at all.
    """
    import html as _html
    from backend.services import gig_pay as _gp
    from backend.services.gig_hold import _fmt_time

    venue_name = ""
    venue_id = 0
    rows = []
    for gig, slots in claimed:
        venue_name = venue_name or (gig.get("venue_name") or "A venue")
        venue_id = venue_id or int(gig.get("venue_id") or 0)
        try:
            from backend.services.email_dispatch import format_email_date
            when = format_email_date(gig["date"])
        except Exception:
            when = str(gig.get("date") or "")

        ov_cents = _gp.override_cents(db, int(gig.get("venue_id") or 0),
                                      int(act["artist_id"]))
        bits = []
        for sl in (slots or []):
            srow = dict(sl)
            span = (f"{_fmt_time(srow.get('start_time'))} – "
                    f"{_fmt_time(srow.get('end_time'))}").strip(" –")
            raw = srow.get("band_formats") or gig.get("band_formats") or ""
            lineup = ", ".join(x.strip() for x in str(raw).split(",")
                               if x.strip())
            pay = _nudge_pay_text(_gp, gig, act, srow, ov_cents)
            piece = " · ".join([b for b in (span, lineup) if b])
            if pay:
                piece += " · " + _money(pay)
            bits.append(piece)
        if not bits:
            span = (f"{_fmt_time(gig.get('start_time'))} – "
                    f"{_fmt_time(gig.get('end_time'))}").strip(" –")
            bits = [span or "Time to be confirmed"]

        title = gig.get("title")
        rows.append(
            '<tr><td style="padding: 10px 0; border-bottom: 1px solid '
            '#f3f4f6;">'
            '<div style="font-size: 15px; font-weight: 600; color: #111827;">'
            + _html.escape(when)
            + (' <span style="font-weight: 400; color: #6b7280;">&middot; '
               + _html.escape(str(title)) + '</span>' if title else '')
            + '</div>'
            '<div style="font-size: 13px; color: #4b5563; margin-top: 2px;">'
            + _html.escape("  |  ".join(bits)) + '</div>'
            + answer_buttons_html(int(gig["id"]), int(act["artist_id"]),
                                  user_id)
            + '</td></tr>')

    n = len(claimed)
    return {
        "artist_name": act["artist_name"],
        "artist_id": int(act["artist_id"]),
        "venue_name": venue_name,
        "venue_id": venue_id,
        "date_count": str(n),
        "date_word": "date" if n == 1 else "dates",
        "dates_table_rows": "\n".join(rows),
    }


def _multi_ask_notification(db, claimed, act):
    """One in-app line for the whole batch, not one per night.

    The email is one message; a notification per date would make the
    Activity Center read as ten separate requests and bury everything
    else the artist has. Same reason the email was shaped this way.
    """
    if not claimed:
        return
    gig, _slots = claimed[0]
    venue = gig.get("venue_name") or "A venue"
    n = len(claimed)
    try:
        from backend.services.notification_service import create_notification
        from backend.utils import get_all_entity_users
        title = (f"{venue} asked about {n} date" + ("" if n == 1 else "s"))
        body = (f"{venue} is building its calendar and asked whether you can "
                f"play {n} upcoming date" + ("" if n == 1 else "s")
                + ". Open your calendar and mark the ones you can play.")
        for u in (get_all_entity_users(db, "artist", act["artist_id"]) or []):
            create_notification(db, u["user_id"], "availability_nudge",
                                title, body, gig_id=int(gig["id"]),
                                venue_id=int(gig["venue_id"]),
                                artist_id=int(act["artist_id"]),
                                entity_type="artist", entity_id=int(act["artist_id"]))
        db.commit()
    except Exception as e:
        # The email is the channel that matters; a notification failure
        # must not cost the venue its cooldown slots.
        logger.warning("multi-ask notification failed artist=%s: %s",
                       act["artist_id"], e)


# ── a night that changed under the acts who said yes ────────────────────
#
# 2026-11-23, from the end-to-end audit of this feature. An act marks
# itself available for a night, the venue then EDITS that night, and the
# availability row survives pointing at something the act never agreed to.
# The owner's answer: *"yes, notify artists that date has changed ask them
# if still available."*
#
# One correction to the question, because it changes what this watches.
# **A gig's date cannot be edited at all** -- no endpoint in the codebase
# writes `gigs.date`, and the one editor that accepts a `date` in its
# payload (`update_gig`) ignores it. What a venue really changes after the
# fact is the TIMES: `update_gig` rewrites the gig's start/end and deletes
# and reinserts every open slot, `booked_edit_gig` re-times the slots of a
# part-booked night, and `update_recurring_gigs` re-times a whole series.
# So this fires on a change of date OR of times, and the date arm is
# written and tested even though nothing can reach it today -- it is two
# lines, and the day someone adds a reschedule door is not the day to
# remember this existed.
#
# What this deliberately does NOT do is withdraw the row. The venue may
# still pick that act, and the act may still be offered the night -- which
# is safe because Finalize sends an OFFER the act has to accept, carrying
# the night's current time, so the act's consent is taken again against
# the new shape. The gap the audit found was never that an act could be
# booked without agreeing; it was that it was never TOLD. This closes
# that, and leaves the venue's board alone.

MODE_FLIP_KEY = "lineup-mode-flip"

#: A flip-flop inside a day sends one notice, not two. Longer than the
#: 48-hour ask cooldown would be wrong: flipping BACK to hand-booking
#: makes the hands live again, and a venue that then flips away again
#: next week has to be able to tell them so.
MODE_FLIP_COOLDOWN_HOURS = 24


def mode_flip_impact(db, venue_id):
    """Who is left waiting if this venue stops hand-booking its dates.

    2026-11-23, the owner, on what should happen when `booking_mode`
    goes back to `artist_books` with availability outstanding: *"3, yes
    that sounds good"* -- to keeping the rows and telling the artists.

    Why anything has to happen at all. Until now, flipping the mode did
    nothing to the rows. The Line-up tab is mode-specific, so it simply
    disappeared -- and with it the venue's only way to see or act on
    them -- while the dates became directly bookable. Three things
    followed, none of them visible from either side:

      * an act that raised a hand sat waiting on an answer that could
        never come, because the screen that sends it was gone;
      * a pick the venue had already made was inert, and invisible;
      * a stranger could book the night out from under that pick.

    The rows **stay**. That is the half worth keeping: flipping the mode
    is then reversible with no data loss, and a venue that hit the wrong
    toggle loses nothing. What was missing is the other half -- the
    artists being told -- and that is what `notify_mode_flip` does.

    This is the read-only half, so the confirmation screen and the
    action cannot disagree about who is affected (the pairing
    `get_picks` exists for). Returns the acts, how many dates each
    offered, and how many of those the venue had already picked them
    for.

    Only FUTURE, open, published nights count. A past date is nobody's
    problem, a cancelled one is the cancellation email's business, and
    an act cannot have raised a hand on a draft because it cannot see
    one. `source = 'availability'` only: a row that has become a
    `'hold'` is a live offer the act has already been emailed about, and
    the mode changing underneath it does not un-send that offer.
    """
    today = venue_today(db, venue_id).isoformat()
    # The published rule comes from `gig_visibility`, never typed out:
    # that module exists because this one condition was pasted into
    # query after query until the copies drifted, and a sweep is where a
    # copy goes unnoticed longest.
    from backend.services.gig_visibility import published_sql as _gv_pub
    rows = db.execute(
        text("""SELECT w.gig_id, w.artist_id, w.picked_at,
                       g.date, g.start_time, g.title,
                       a.name AS artist_name
                  FROM gig_waitlist w
                  JOIN gigs g ON g.id = w.gig_id
                  JOIN artists a ON a.id = w.artist_id
                 WHERE g.venue_id = :vid
                   AND w.source = 'availability'
                   AND (w.offer_declined = 0 OR w.offer_declined IS NULL)
                   AND g.status = 'open'
                   AND a.deleted_at IS NULL
                   AND g.date >= :today
                   """ + _gv_pub("g") + """
                 ORDER BY g.date, g.start_time, a.name"""),
        {"vid": int(venue_id), "today": today}).mappings().all()

    by_artist, dates = {}, set()
    for r in rows:
        dates.add(str(r["date"])[:10])
        t = by_artist.setdefault(int(r["artist_id"]), {
            "artist_id": int(r["artist_id"]),
            "artist_name": r["artist_name"],
            "gigs": [], "picked_count": 0,
        })
        t["gigs"].append(dict(r))
        if r["picked_at"]:
            t["picked_count"] += 1

    acts = sorted(by_artist.values(), key=lambda a: (a["artist_name"] or ""))
    return {
        "venue_id": int(venue_id),
        "date_count": len(dates),
        "act_count": len(acts),
        "picked_count": sum(a["picked_count"] for a in acts),
        "acts": [{"artist_id": a["artist_id"],
                  "artist_name": a["artist_name"],
                  "date_count": len(a["gigs"]),
                  "picked_count": a["picked_count"]} for a in acts],
        "_targets": by_artist,
    }


def notify_mode_flip(db, venue_id):
    """Tell every act still waiting that this venue now takes bookings.

    Called AFTER the mode change has committed, so it swallows
    everything: the venue's save has already succeeded, and failing the
    request at this point would tell them it did not happen.

    The message is not an apology, it is an instruction: the date they
    offered to play is now theirs to book. That turns the worst outcome
    of the flip -- an act waiting forever on an answer nobody can send
    -- into the best one available, which is the act booking the night
    itself.

    Claims first, then sends, then writes the in-app rows. Not an
    ordering preference: `_claim_nudge`-style claims go through the raw
    connection while `create_notification` holds a `SessionLocal`
    transaction open, and interleaving them makes SQLite answer
    "database is locked" -- the claim then returns False and the work is
    silently skipped with only a WARNING (CLAUDE.md).
    """
    try:
        return _notify_mode_flip(db, venue_id)
    except Exception as e:
        logger.error("notify_mode_flip failed venue=%s: %s", venue_id, e,
                     exc_info=True)
        return {"notified": 0, "error": str(e)}


def _claim_mode_flip(db, venue_id, gig_id, artist_id) -> bool:
    """One claim per (gig, artist), the same shape as `_claim_nudge`.

    Keyed off its own prefix so it cannot consume the ASK cooldown: a
    venue that asked about Friday this morning and flips the mode this
    afternoon must still be able to tell that act, and must not have the
    flip notice suppressed by an unrelated cooldown.
    """
    key = f"{MODE_FLIP_KEY}:{int(artist_id)}"
    cutoff = (_dt.utcnow() - _td(hours=MODE_FLIP_COOLDOWN_HOURS)) \
        .strftime("%Y-%m-%d %H:%M:%S")
    res = db.execute(
        text("""INSERT INTO gig_email_log
                    (gig_id, venue_id, notification_key, recipient_count)
                VALUES (:gid, :vid, :key, 1)
                ON CONFLICT(gig_id, notification_key) DO UPDATE
                    SET sent_at = CURRENT_TIMESTAMP,
                        recipient_count = gig_email_log.recipient_count + 1
                  WHERE gig_email_log.sent_at <= :cutoff"""),
        {"gid": int(gig_id), "vid": int(venue_id), "key": key,
         "cutoff": cutoff})
    return bool(res.rowcount)


def _notify_mode_flip(db, venue_id):
    impact = mode_flip_impact(db, venue_id)
    if not impact["_targets"]:
        return {"notified": 0, "reason": "nobody was waiting"}

    venue_name = db.execute(
        text("SELECT venue_name FROM venues WHERE id = :v"),
        {"v": int(venue_id)}).scalar() or "The venue"

    # ── claim everything first ──────────────────────────────────────
    claimed = {}
    for aid, t in sorted(impact["_targets"].items()):
        mine = [g for g in t["gigs"]
                if _claim_mode_flip(db, venue_id, int(g["gig_id"]), aid)]
        if mine:
            claimed[aid] = (t, mine)
    db.commit()
    if not claimed:
        return {"notified": 0, "reason": "already told in the last "
                                        f"{MODE_FLIP_COOLDOWN_HOURS} hours"}

    from backend.services.gig_hold import _dispatch_template
    sent, failed = [], []
    for aid, (t, gigs) in sorted(claimed.items()):
        try:
            from backend.services.venue_bans import is_banned
            if is_banned(db, int(venue_id), aid):
                continue
        except Exception as e:
            # Falls OPEN, like every other ban read in this module. Not
            # being able to check is no reason to leave an act waiting
            # on an answer that is never coming.
            logger.warning("mode flip: ban lookup failed venue=%s "
                           "artist=%s: %s", venue_id, aid, e)
        emails = _nudge_recipients(db, aid)
        if not emails:
            failed.append({"artist_id": aid, "reason": "no email on file"})
            continue
        try:
            variables = _mode_flip_vars(db, venue_name, venue_id, t,
                                        gigs)
            for to in emails:
                _dispatch_template(
                    db, to_email=to,
                    template_key="venue_now_takes_direct_bookings",
                    vars=variables, venue_id=venue_id)
            sent.append({"artist_id": aid,
                         "artist_name": t["artist_name"],
                         "date_count": len(gigs)})
        except Exception as e:
            logger.warning("mode flip: send failed venue=%s artist=%s: %s",
                           venue_id, aid, e)
            failed.append({"artist_id": aid,
                           "reason": str(getattr(e, "message", e))})

    # ── and only now the ORM session ────────────────────────────────
    for aid, (t, gigs) in sorted(claimed.items()):
        if any(x["artist_id"] == aid for x in sent):
            _mode_flip_notification(db, venue_id, venue_name, t, gigs)

    logger.info("[LINEUP] venue=%s stopped hand-booking -- told %d act%s "
                "about %d night%s", venue_id, len(sent),
                "" if len(sent) == 1 else "s", impact["date_count"],
                "" if impact["date_count"] == 1 else "s")
    return {"notified": len(sent), "told": sent, "failed": failed,
            "date_count": impact["date_count"]}


def _mode_flip_vars(db, venue_name, venue_id, t, gigs):
    """What `venue_now_takes_direct_bookings` declares, and only that.

    Every variable the template names is here and every variable here is
    named by it: one the sender does not supply mails as a literal
    `{{tag}}`, and a `TEMPLATE_VARS` hint promising one is the same bug
    from the admin side (CLAUDE.md).

    Shaped like `_multi_ask_vars`, down to the per-date `open_gig` link,
    because it is the same gesture pointed the other way -- that email
    asks the act to raise a hand, this one tells it the hand is no
    longer how the night gets filled and the date is theirs to take.
    """
    import html as _html
    from backend.services.gig_hold import _fmt_time
    rows = []
    for g in gigs:
        try:
            from backend.services.email_dispatch import format_email_date
            when = format_email_date(g["date"])
        except Exception:
            when = str(g.get("date") or "")
        span = (f"{_fmt_time(g.get('start_time'))}").strip()
        title = g.get("title")
        href = ("https://gigsfill.com/app/artist-book-gigs.html?artist_id="
                f"{int(t['artist_id'])}&amp;open_gig={int(g['gig_id'])}")
        rows.append(
            '<tr><td style="padding: 10px 0; border-bottom: 1px solid '
            '#f3f4f6;">'
            '<div style="font-size: 15px; font-weight: 600; color: #111827;">'
            + _html.escape(when)
            + (' <span style="font-weight: 400; color: #6b7280;">&middot; '
               + _html.escape(str(title)) + '</span>' if title else '')
            + '</div>'
            + ('<div style="font-size: 13px; color: #4b5563; '
               'margin-top: 2px;">' + _html.escape(span) + '</div>'
               if span else '')
            + '<a href="' + href + '" style="display:inline-block;'
            'margin-top:6px;font-size:13px;font-weight:600;color:#06b6d4;'
            'text-decoration:none;">Book this date &rarr;</a>'
            '</td></tr>')
    n = len(gigs)
    return {
        "artist_name": t["artist_name"] or "there",
        "artist_id": int(t["artist_id"]),
        "venue_name": venue_name,
        "venue_id": int(venue_id),
        "date_count": str(n),
        "date_word": "date" if n == 1 else "dates",
        "dates_table_rows": "\n".join(rows),
    }


def _mode_flip_notification(db, venue_id, venue_name, t, gigs):
    """An in-app line too, same as the nudge's and for the same reason:
    an email is the only channel some of these acts read, and the badge
    is the only one others do."""
    try:
        from backend.services.notification_service import create_notification
        from backend.utils import get_all_entity_users
        n = len(gigs)
        title = f"{venue_name} now takes direct bookings"
        body = (f"You told {venue_name} you were free for {n} "
                f"{'date' if n == 1 else 'dates'}. They have switched to "
                f"taking bookings directly, so nobody is picking a line-up "
                f"any more \u2014 open their calendar and book the "
                f"{'night' if n == 1 else 'nights'} you want.")
        for u in (get_all_entity_users(db, "artist", t["artist_id"]) or []):
            create_notification(db, u["user_id"], "availability_nudge",
                                title, body,
                                gig_id=int(gigs[0]["gig_id"]),
                                venue_id=int(venue_id),
                                artist_id=int(t["artist_id"]),
                                entity_type="artist", entity_id=int(t["artist_id"]))
        db.commit()
    except Exception as e:
        logger.warning("mode flip notification failed artist=%s venue=%s: "
                       "%s", t["artist_id"], venue_id, e)


def edit_snapshot(db, gig_id):
    """The shape of this night, for comparing after an edit. Or None.

    None when nobody has raised a hand, which is the common case and the
    reason this is a separate call: every venue on the platform saves a
    gig edit, and all but a hand-booking one should pay a single COUNT for
    the privilege.

    Swallows everything. This runs in the middle of the venue's Save, and
    a snapshot that raises would turn a failure to describe an email into
    a failure to edit the gig.
    """
    try:
        n = db.execute(
            text("""SELECT COUNT(*) AS n FROM gig_waitlist
                     WHERE gig_id = :gid AND source = 'availability'
                       AND finalized_at IS NULL
                       AND (offer_declined = 0 OR offer_declined IS NULL)"""),
            {"gid": gig_id}).mappings().first()
        if not n or not int(n["n"] or 0):
            return None
        return _night_shape(db, gig_id)
    except Exception as e:
        logger.warning("edit_snapshot failed gig=%s: %s", gig_id, e)
        return None


def _night_shape(db, gig_id):
    """Date, the night's hours, and every open slot's hours.

    The slot list is in here because the parent gig's start/end is
    DERIVED from it (`update_gig` recomputes it as slot 1's start and the
    last slot's end), so two slots swapping their times, or a middle slot
    moving, changes what an act was asked about while leaving the envelope
    identical. Compared as a sorted list of pairs rather than by slot id,
    because `update_gig` deletes and reinserts every open slot on every
    save -- so every id is new whether anything moved or not, and keying
    on them would mail every act on every save.
    """
    g = db.execute(
        text("SELECT date, start_time, end_time FROM gigs WHERE id = :gid"),
        {"gid": gig_id}).mappings().first()
    if not g:
        return None
    slots = db.execute(
        text("""SELECT start_time, end_time FROM gig_slots
                 WHERE gig_id = :gid AND status = 'open'"""),
        {"gid": gig_id}).mappings().all()
    return {
        "date": str(g["date"] or "")[:10],
        "start_time": str(g["start_time"] or ""),
        "end_time": str(g["end_time"] or ""),
        "slots": sorted((str(s["start_time"] or ""), str(s["end_time"] or ""))
                        for s in slots),
    }


def _what_changed(before, after):
    """One sentence naming the change, or None when nothing moved.

    None is the idempotency rule for this whole gesture, and it is why
    there is no `gig_email_log` claim here. A venue double-clicking Save
    applies the change once; the second request compares the new shape
    against itself and sends nothing. A ledger row keyed on the change
    would do the same job and then suppress the venue's NEXT, real edit --
    and a ledger row keyed on anything looser would mail every act every
    time a venue touched a gig.
    """
    from backend.services.gig_hold import _fmt_time
    bits = []
    if before["date"] != after["date"]:
        def _d(iso):
            try:
                from backend.services.email_dispatch import format_email_date
                return format_email_date(iso)
            except Exception:
                return iso
        bits.append(f"the date moved from {_d(before['date'])} to "
                    f"{_d(after['date'])}")

    def _span(sh):
        # En dash, not the word "to": "moved from 8:00 PM to 11:00 PM to
        # 9:00 PM to 11:59 PM" was the first draft of this sentence and it
        # is not parseable by a human being.
        a, b = _fmt_time(sh["start_time"]), _fmt_time(sh["end_time"])
        return f"{a} \u2013 {b}" if a and b else (a or b or "")

    if (before["start_time"], before["end_time"]) != \
            (after["start_time"], after["end_time"]):
        was, now = _span(before), _span(after)
        if was and now:
            bits.append(f"the set time moved from {was} to {now}")
        elif now:
            bits.append(f"the set time is now {now}")
    elif before["slots"] != after["slots"]:
        # The envelope held but the sets inside it moved. Named vaguely on
        # purpose: the act is about to be shown each slot it could play,
        # with its current time, which says it better than a diff would.
        bits.append("the set times for the night changed")
    return " and ".join(bits) or None


def notify_availability_of_edit(db, gig_id, before):
    """Tell everyone who said they could play that the night has changed.

    Called after the edit has COMMITTED, with the snapshot taken before
    it. Everyone who raised a hand hears, picked or not -- a picked act
    does not know it is picked (nothing has gone out), so from its side
    there is one thing it said yes to and that thing has moved.

    Swallows everything, for the same reason `edit_snapshot` does: the
    venue's edit has already succeeded by the time this runs, and failing
    the request now would tell the venue its save did not happen.
    """
    try:
        return _notify_availability_of_edit(db, gig_id, before)
    except Exception as e:
        logger.error("notify_availability_of_edit failed gig=%s: %s",
                     gig_id, e, exc_info=True)
        return {"notified": 0, "error": str(e)}


def _notify_availability_of_edit(db, gig_id, before):
    if not before:
        return {"notified": 0, "reason": "nobody had raised a hand"}
    after = _night_shape(db, gig_id)
    if not after:
        return {"notified": 0, "reason": "the gig is gone"}
    what = _what_changed(before, after)
    if not what:
        return {"notified": 0, "reason": "nothing an act was told changed"}

    gig = db.execute(
        text("""SELECT g.id, g.venue_id, g.date, g.status,
                       COALESCE(g.is_draft, 0) AS is_draft,
                       v.venue_name
                  FROM gigs g JOIN venues v ON v.id = g.venue_id
                 WHERE g.id = :gid"""),
        {"gid": gig_id}).mappings().first()
    if not gig:
        return {"notified": 0, "reason": "the gig is gone"}
    # The same three refusals `_reachable` makes, for the same reasons: a
    # cancelled night is the cancellation email's business, a draft cannot
    # be opened by the artist the link would send them to, and a past one
    # is nobody's problem any more. Not routed through `_reachable`
    # because that one is per-act and raises; this is a sweep that must
    # not raise.
    if (gig["status"] or "") == "cancelled":
        return {"notified": 0, "reason": "the gig is cancelled"}
    if int(gig["is_draft"] or 0):
        return {"notified": 0, "reason": "the gig is a draft"}
    if str(gig["date"] or "")[:10] < venue_today(db, gig["venue_id"]).isoformat():
        return {"notified": 0, "reason": "the date has passed"}

    from backend.services.gig_hold import _dispatch_template
    sent = []
    # 2026-11-23, the owner: *"every act who said yes is marked stale...
    # only if nobody is selected for gig by user. if artist is already
    # picked, and user edits gig, only notify the artist that is
    # selected."*
    #
    # Right, and it is the difference between a notice and noise: once the
    # venue has decided, the acts it did not pick are not playing that
    # night and have nothing to re-confirm. Only when NOBODY is picked is
    # the whole hand-raised list still in the running.
    #
    # Note what this leaves deliberately un-flagged: an unpicked act's
    # answer is now about the old hours, and nobody asks them. That is
    # safe because of where consent is taken -- *"if they say no, the user
    # will pick another artist then theyll be notified with new edit gig
    # data"*. Finalize sends that act an OFFER carrying the night's
    # current time, which they accept or decline. The re-confirm exists
    # for the act the venue has already settled on, because that is the
    # one whose silence would otherwise read as agreement.
    _roster = [a for a in roster_for_gig(db, gig_id)
               if not a.get("already_on_this_gig")]
    _picked = [a for a in _roster if a.get("picked")]
    for act in (_picked or _roster):
        if act.get("already_on_this_gig"):
            # Booked on the night by some other door. They are not waiting
            # on an answer, and a booked act's edit email is
            # `send_gig_edited_emails`' job, not this one's.
            continue
        try:
            from backend.services.venue_bans import is_banned
            if is_banned(db, int(gig["venue_id"]), int(act["artist_id"])):
                continue
        except Exception as e:
            # Falls OPEN, like every other ban read in this module: not
            # being able to check is no reason to leave an act in the dark
            # about a night it offered to play.
            logger.warning("edit notice: ban lookup failed venue=%s "
                           "artist=%s: %s", gig["venue_id"],
                           act["artist_id"], e)
        emails = _nudge_recipients(db, act["artist_id"])
        if not emails:
            continue
        # The answer this act gave was about a DIFFERENT night, so it is
        # stale until they say otherwise (2026-11-23). Stamped before the
        # send: the mail carries the two links, and a mail that went out
        # against an unstamped row would hand the act buttons the server
        # would then refuse.
        mark_needs_reaffirm(db, gig_id, int(act["artist_id"]))
        variables = _nudge_vars(db, dict(gig), act)
        variables["what_changed"] = what
        variables.update(reaffirm_links(gig_id, int(act["artist_id"])))
        for to in emails:
            _dispatch_template(db, to_email=to,
                               template_key="venue_availability_changed",
                               vars=variables, venue_id=gig["venue_id"])
        _edit_notification(db, dict(gig), act, variables["date"], what)
        sent.append(int(act["artist_id"]))

    logger.info("[LINEUP] gig=%s changed (%s) -- told %d available act%s",
                gig_id, what, len(sent), "" if len(sent) == 1 else "s")
    return {"notified": len(sent), "artist_ids": sent, "what_changed": what}


def _edit_notification(db, gig, act, date_display, what):
    """An in-app line too, same as the nudge's and for the same reason."""
    venue = gig.get("venue_name") or "A venue"
    try:
        from backend.services.notification_service import create_notification
        from backend.utils import get_all_entity_users
        title = f"{venue} changed {date_display}"
        body = (f"You told {venue} you could play {date_display}, and "
                f"{what}. Open the date and check it still works -- you can "
                f"withdraw your availability if it does not.")
        for u in (get_all_entity_users(db, "artist", act["artist_id"]) or []):
            create_notification(db, u["user_id"], "availability_nudge",
                                title, body, gig_id=int(gig["id"]),
                                venue_id=int(gig["venue_id"]),
                                artist_id=int(act["artist_id"]),
                                entity_type="artist", entity_id=int(act["artist_id"]))
        db.commit()
    except Exception as e:
        logger.warning("edit notification failed artist=%s gig=%s: %s",
                       act["artist_id"], gig["id"], e)


def edit_snapshots(db, gig_ids):
    """`edit_snapshot` for a whole recurring series.

    The two series endpoints re-time every future open gig in the group in
    one UPDATE, so each night needs its own before-and-after: the acts
    waiting on the 6th and the acts waiting on the 13th are different
    people and were told different things. Returns only the nights
    somebody is waiting on, which at most venues is none of them.
    """
    out = {}
    for gid in (gig_ids or []):
        shape = edit_snapshot(db, int(gid))
        if shape:
            out[int(gid)] = shape
    return out


def notify_availability_of_edits(db, befores):
    """`notify_availability_of_edit` across a series. Never raises."""
    total = 0
    for gid, before in (befores or {}).items():
        total += int(notify_availability_of_edit(db, gid, before)
                     .get("notified") or 0)
    return {"notified": total}


# ── a pick survives the slot being rewritten ────────────────────────────
#
# 2026-11-23, the owner: *"venue calendar, when picking artists for gigs,
# after choosing, the calendar gig bubble still says Open and green."*
#
# The calendar was right. `picked_slot_id` pointed at a slot row that no
# longer existed: gig 776's pick named slot 1094 while the gig's slots
# were 1101 and 1102. `update_gig` DELETEs every open slot and re-INSERTs
# it on every save (the renumber-by-start_time pass needs them rebuilt),
# so a pick made before any later edit of that night dangles -- the name
# vanishes from the bubble, `roster_for_gig` stops reporting the pick, and
# Finalize would skip it with "no slot was recorded for the pick".
#
# Silent, and it looked like the pick had never been stored. One live row
# was in that state when this was found, on a venue actively using the
# feature.
#
# Re-pointed by **slot_number**, which is the only stable handle across a
# rebuild: the ids are all new whether anything moved or not, and
# `update_gig` renumbers by `start_time` at the end, so number N before
# and after is the same position in the night. Where the venue removed
# slots and the number is gone, the pick is dropped rather than left
# dangling -- a pick is "this act, on this slot", and that slot does not
# exist any more. The act goes back on the available list, which is where
# the venue can see it and pick again, on the night they are already
# looking at.

def picks_by_slot_number(db, gig_id):
    """`{artist_id: slot_number}` for this gig's picks, before an edit.

    None when nothing is picked, so the common case is one cheap read and
    the caller can skip the restore entirely.
    """
    try:
        rows = db.execute(
            text("""SELECT w.artist_id, s.slot_number
                      FROM gig_waitlist w
                      JOIN gig_slots s ON s.id = w.picked_slot_id
                     WHERE w.gig_id = :gid
                       AND w.source = 'availability'
                       AND w.picked_at IS NOT NULL
                       AND w.finalized_at IS NULL"""),
            {"gid": gig_id}).mappings().all()
    except Exception as e:
        logger.warning("picks_by_slot_number failed gig=%s: %s", gig_id, e)
        return None
    out = {int(r["artist_id"]): int(r["slot_number"])
           for r in rows if r["slot_number"] is not None}
    return out or None


def repoint_picks(db, gig_id, before):
    """Re-aim each pick at the slot now holding its number.

    Called after the slots have been rewritten AND renumbered. Never
    raises: it runs inside the venue's Save, where failing would report a
    successful edit as a failure.
    """
    if not before:
        return {"repointed": 0, "dropped": 0}
    try:
        now = {int(r["slot_number"]): int(r["id"]) for r in db.execute(
            text("""SELECT id, slot_number FROM gig_slots
                     WHERE gig_id = :gid"""),
            {"gid": gig_id}).mappings().all()}
        repointed, dropped = 0, 0
        for artist_id, number in before.items():
            sid = now.get(number)
            if sid:
                db.execute(
                    text("""UPDATE gig_waitlist SET picked_slot_id = :sid
                             WHERE gig_id = :gid AND artist_id = :aid
                               AND source = 'availability'
                               AND finalized_at IS NULL"""),
                    {"sid": sid, "gid": gig_id, "aid": artist_id})
                repointed += 1
            else:
                # The slot the venue had picked them for is gone. Drop the
                # pick rather than leave it aimed at nothing: the act stays
                # AVAILABLE, which is the state the venue can act on.
                db.execute(
                    text("""UPDATE gig_waitlist
                               SET picked_at = NULL, picked_slot_id = NULL
                             WHERE gig_id = :gid AND artist_id = :aid
                               AND source = 'availability'
                               AND finalized_at IS NULL"""),
                    {"gid": gig_id, "aid": artist_id})
                dropped += 1
        if repointed or dropped:
            logger.info("[LINEUP] gig=%s slots rewritten: %d pick(s) "
                        "re-pointed, %d dropped", gig_id, repointed, dropped)
        return {"repointed": repointed, "dropped": dropped}
    except Exception as e:
        logger.error("repoint_picks failed gig=%s: %s", gig_id, e,
                     exc_info=True)
        return {"repointed": 0, "dropped": 0, "error": str(e)}


# ── an offer that is OUT when the night changes ──────────────────────────
#
# 2026-11-27. `repoint_picks` above keeps a PICK aimed at its slot through
# the rewrite `update_gig` does on every save. It deliberately skipped the
# finalized rows -- the acts with an offer already out -- and two tests
# said why: *"the hold machinery owns it"*. It does not. Nothing in
# `gig_hold` looks at the picked slot again between `finalize` and the
# act's answer, so the handoff was to nobody, and this is what that cost:
#
#   * `update_gig` DELETEs every open slot and re-INSERTs it, so the live
#     offer's `picked_slot_id` pointed at a row that no longer existed.
#   * `respond_to_hold_offer` validates the acceptance against that id, so
#     the act could not accept ANY slot. The offer was dead and read as
#     live on both sides -- the venue's panel still said "offer out, 24
#     hours left", with no slot named.
#   * Every artist surface told the act *"the slot you were offered has
#     already been filled"*. Nothing was filled. The venue had moved the
#     set time by half an hour.
#   * The act holding the offer was told nothing at all. The acts who had
#     merely raised a hand all got the change email; the one with the
#     offer got silence, and `edit_snapshot` returns None on a night where
#     the offered act is the only one, so on that night nothing ran.
#
# Three things close it, and they are deliberately three: the pick FOLLOWS
# its slot (below), the act HEARS what moved on it, and an offer whose
# slot is genuinely gone is WITHDRAWN through the door that already exists
# rather than left pointing at nothing.
#
# Why the offer is not simply revoked on any edit: an offer is already a
# yes/no question with a deadline, so the act's consent is taken against
# the night as it stands when they answer -- provided they are TOLD. That
# is the same bet `notify_availability_of_edit` makes, and it is why there
# is no second reaffirm state here. Killing a live offer because the venue
# fixed a typo in the end time would be the worse failure.
#
# Why the shape carries PAY as well as the hours: the offer email states a
# figure, and a venue can cut a slot's pay while the offer is out. The
# availability notice has no pay in its snapshot because an availability
# is not about money. An offer is.


def live_offers_by_slot_number(db, gig_id):
    """The picked slot's shape, per act, for every offer out on this gig.

    `{artist_id: {"number", "start", "end", "pay"}}`, or None when no
    offer is out -- so the common save pays one indexed read and the
    caller skips the rest, exactly as `picks_by_slot_number` does.

    `picked_slot_id IS NOT NULL` is what makes this a hand-picked line-up
    offer rather than a rotation hold ("you are next, choose a slot",
    which must keep seeing every slot it matches) or a bundled series
    offer (one token across many gigs, and no pick on any of them).
    `finalized_at` is asserted too, belt and braces, because it is the
    other half of what `finalize` writes.
    """
    try:
        rows = db.execute(
            text("""SELECT w.artist_id, s.slot_number, s.start_time,
                           s.end_time, s.pay
                      FROM gig_waitlist w
                      JOIN gig_slots s ON s.id = w.picked_slot_id
                     WHERE w.gig_id = :gid
                       AND w.source = 'hold'
                       AND w.offer_sent = 1
                       AND COALESCE(w.offer_declined, 0) = 0
                       AND w.picked_slot_id IS NOT NULL
                       AND w.finalized_at IS NOT NULL"""),
            {"gid": gig_id}).mappings().all()
    except Exception as e:
        logger.warning("live_offers_by_slot_number failed gig=%s: %s",
                       gig_id, e)
        return None
    out = {int(r["artist_id"]): {"number": int(r["slot_number"]),
                                 "start": str(r["start_time"] or ""),
                                 "end": str(r["end_time"] or ""),
                                 "pay": r["pay"]}
           for r in rows if r["slot_number"] is not None}
    return out or None


def repoint_live_offers(db, gig_id, before):
    """Re-aim each live offer at the slot now holding its number.

    Called after the slots have been rewritten AND renumbered, beside
    `repoint_picks`. Never raises, for the same reason: it runs inside the
    venue's Save, where failing would report a successful edit as a
    failure.

    Where the number is gone it leaves the id alone rather than clearing
    it, which is the one real difference from `repoint_picks`. On a
    `source='hold'` row `picked_slot_id IS NULL` MEANS something -- it is
    the rotation hold, the kind that may choose any slot it matches -- so
    nulling it here would silently convert a hand-picked offer into an
    open one and hand the act every slot on the night. The stranded offer
    is reported instead, and `notify_offers_of_edit` ends it through
    `revoke_offer`, after the commit, with the act and the venue told.
    """
    if not before:
        return {"repointed": 0, "stranded": []}
    try:
        now = {int(r["slot_number"]): int(r["id"]) for r in db.execute(
            text("SELECT id, slot_number FROM gig_slots WHERE gig_id = :gid"),
            {"gid": gig_id}).mappings().all()}
        repointed, stranded = 0, []
        for artist_id, shape in before.items():
            sid = now.get(int(shape["number"]))
            if sid:
                db.execute(
                    text("""UPDATE gig_waitlist SET picked_slot_id = :sid
                             WHERE gig_id = :gid AND artist_id = :aid
                               AND source = 'hold'
                               AND finalized_at IS NOT NULL"""),
                    {"sid": sid, "gid": gig_id, "aid": int(artist_id)})
                repointed += 1
            else:
                stranded.append(int(artist_id))
        if repointed or stranded:
            logger.info("[LINEUP] gig=%s slots rewritten with offers out: "
                        "%d re-aimed, %d stranded", gig_id, repointed,
                        len(stranded))
        return {"repointed": repointed, "stranded": stranded}
    except Exception as e:
        logger.error("repoint_live_offers failed gig=%s: %s", gig_id, e,
                     exc_info=True)
        return {"repointed": 0, "stranded": [], "error": str(e)}


def _slot_pay_figure(v):
    """A slot's `pay` column as a figure, or None when it is not one.

    Named away from `_money` above, which takes already-resolved pay TEXT
    and only puts the dollar sign on. This one reads the raw column and
    may answer None, so defining it as `_money` SHADOWED that one for
    every caller in the module -- the availability nudge's slot rows went
    through `html.escape(None)` and the whole notice died. Caught by the
    probe for this change rather than by a test, which is the argument for
    running one.

    `pay` has three states and `float(x or 0)` collapses two of them
    (CLAUDE.md): NULL is "to be confirmed", 0 is a charity night, and a
    number is a number. A change between any two of those is worth a
    sentence, so None is returned rather than $0.
    """
    if v is None or str(v).strip() == "":
        return None
    try:
        f = float(v)
    except Exception:
        return None
    return f"${f:,.0f}" if f == int(f) else f"${f:,.2f}"


def _offer_slot_change(before_shape, now_row):
    """One sentence naming what moved on THIS act's slot, or None.

    Per act and per slot, not per night: `_what_changed` describes the
    envelope for an availability, which is the right grain for somebody
    who said "I could play that evening". An act holding an offer was
    offered one set, at one time, for one fee, and that is what it has to
    be told about. A venue that re-times slot 1 has changed nothing for
    the act holding slot 2, and mailing it anyway teaches both of them to
    ignore the next one.

    None is the idempotency rule, the same as `_what_changed`'s: a venue
    double-clicking Save compares the new shape with itself and nothing
    is sent.
    """
    from backend.services.gig_hold import _fmt_time
    bits = []
    b_start, b_end = before_shape.get("start") or "", before_shape.get("end") or ""
    n_start = str((now_row or {}).get("start_time") or "")
    n_end = str((now_row or {}).get("end_time") or "")
    if (b_start, b_end) != (n_start, n_end):
        def _span(a, b):
            fa, fb = _fmt_time(a), _fmt_time(b)
            return f"{fa} – {fb}" if fa and fb else (fa or fb or "")
        was, now = _span(b_start, b_end), _span(n_start, n_end)
        if was and now:
            bits.append(f"the set time moved from {was} to {now}")
        elif now:
            bits.append(f"the set time is now {now}")
    b_pay = _slot_pay_figure(before_shape.get("pay"))
    n_pay = _slot_pay_figure((now_row or {}).get("pay"))
    if b_pay != n_pay:
        if b_pay and n_pay:
            bits.append(f"the pay changed from {b_pay} to {n_pay}")
        elif n_pay:
            bits.append(f"the pay is now {n_pay}")
        else:
            bits.append("the pay is now to be confirmed")
    return " and ".join(bits) or None


def notify_offers_of_edit(db, gig_id, before):
    """The venue changed a night with offers out. Tell every act holding
    one what moved on its slot, and end any offer whose slot cannot be
    taken.

    Called after the edit has COMMITTED, with the snapshot
    `live_offers_by_slot_number` took before it -- the same before/after
    pairing `notify_availability_of_edit` uses, and wired at the same two
    call sites.

    Swallows everything. The venue's save has already succeeded by the
    time this runs, and failing the request now would tell the venue its
    edit did not happen.
    """
    try:
        return _notify_offers_of_edit(db, gig_id, before)
    except Exception as e:
        logger.error("notify_offers_of_edit failed gig=%s: %s", gig_id, e,
                     exc_info=True)
        return {"told": 0, "withdrawn": 0, "error": str(e)}


def _notify_offers_of_edit(db, gig_id, before):
    if not before:
        return {"told": 0, "withdrawn": 0, "reason": "no offer was out"}
    gig = db.execute(
        text("""SELECT g.id, g.venue_id, g.date, g.status,
                       g.title, g.notes,
                       COALESCE(g.is_draft, 0) AS is_draft, v.venue_name
                  FROM gigs g JOIN venues v ON v.id = g.venue_id
                 WHERE g.id = :gid"""),
        {"gid": gig_id}).mappings().first()
    if not gig:
        return {"told": 0, "withdrawn": 0, "reason": "the gig is gone"}
    # A cancelled night is the cancellation email's business and it ends
    # every offer on it anyway. A past one is nobody's problem. A DRAFT is
    # not refused here, unlike the availability notice: that one sends the
    # act to a page it cannot open, while an offer that is out is live
    # whatever the gig's draft flag says, and the act must not be left
    # holding it.
    if (gig["status"] or "") == "cancelled":
        return {"told": 0, "withdrawn": 0, "reason": "the gig is cancelled"}
    if str(gig["date"] or "")[:10] < venue_today(db, gig["venue_id"]).isoformat():
        return {"told": 0, "withdrawn": 0, "reason": "the date has passed"}

    from backend.services.gig_hold import offered_slots

    told, withdrawn = [], []
    for artist_id, shape in before.items():
        try:
            row = db.execute(
                text("""SELECT w.offer_token, w.offer_expires_at,
                               w.picked_slot_id, a.name AS artist_name
                          FROM gig_waitlist w
                          JOIN artists a ON a.id = w.artist_id
                         WHERE w.gig_id = :gid AND w.artist_id = :aid
                           AND w.source = 'hold' AND w.offer_sent = 1
                           AND COALESCE(w.offer_declined, 0) = 0
                           AND a.deleted_at IS NULL
                         ORDER BY w.id DESC LIMIT 1"""),
                {"gid": gig_id, "aid": int(artist_id)}).mappings().first()
            if not row:
                # Answered, revoked or the act is gone, between the save
                # and here. Nothing to tell.
                continue
            exp = _parse_utc(row["offer_expires_at"])
            if exp and _dt.utcnow() > exp:
                # Lapsed. The expiry sweep owns it and will decline and
                # advance it; a change email now would invite an answer
                # the server refuses.
                continue
            if not row["picked_slot_id"]:
                # A `source='hold'` row with no pick is the ROTATION hold,
                # which may take any slot it matches and has no pick to go
                # stale. It cannot be in `before` -- the snapshot requires
                # a pick -- so reaching this means the column was cleared
                # under us. Named rather than left to crash on `int(None)`
                # three lines down and be swallowed by the handler: a
                # silent skip is the whole failure this function exists to
                # end.
                logger.warning("[LINEUP] offer edit notice: gig=%s "
                               "artist=%s lost its pick between the save "
                               "and the notice", gig_id, artist_id)
                continue
            _slots, _picked, why = offered_slots(db, gig_id, int(artist_id))
            if why:
                if withdraw_stale_offer(db, gig_id, int(artist_id), why
                                        ).get("withdrawn"):
                    withdrawn.append(int(artist_id))
                continue
            now_row = db.execute(
                text("""SELECT slot_number, start_time, end_time, pay
                          FROM gig_slots WHERE id = :sid"""),
                {"sid": int(row["picked_slot_id"])}).mappings().first()
            what = _offer_slot_change(shape, now_row)
            if not what:
                continue
            _tell_act_the_offer_moved(db, dict(gig), int(artist_id),
                                      row["artist_name"], what,
                                      row["offer_token"], now_row)
            _tell_venue_the_offer_moved(db, dict(gig), int(artist_id),
                                        row["artist_name"], what)
            told.append(int(artist_id))
        except Exception as e:
            # Per-act isolation, the same rule `finalize` follows: one bad
            # row must not cost every other act on the night its notice.
            logger.exception("offer edit notice failed gig=%s artist=%s: %s",
                             gig_id, artist_id, e)
    if told or withdrawn:
        logger.info("[LINEUP] gig=%s changed with offers out -- told %d, "
                    "withdrew %d", gig_id, len(told), len(withdrawn))
    return {"told": len(told), "withdrawn": len(withdrawn),
            "artist_ids": told, "withdrawn_artist_ids": withdrawn}


def withdraw_stale_offer(db, gig_id, artist_id, reason):
    """End an offer whose slot cannot be taken, and tell both sides.

    The one door for it, called from the edit path and from the hourly
    sweep, because the two found the same state by different routes and a
    second copy of this would drift from the first.

    Through `revoke_offer` rather than its own UPDATE: that function
    clears every offer flag INCLUDING the token (so the act's Accept link
    stops working), decides whether the gig's `hold_status` may be
    released, refuses the races that must not be touched -- an accepted
    offer is a booking, a declined one has nothing to take back, an
    expired one is the sweep's -- and keeps the pick so the venue's board
    still shows its choice.

    The pick is then dropped only when the slot is GONE, and only after
    the revoke has made the row an availability again: `picked_slot_id IS
    NULL` is ambiguous on a `source='hold'` row and is not here, and a
    pick aimed at a deleted row would show the venue a choice it cannot
    send (`_why_not_sendable` would refuse it by name forever). The act
    goes back on the available list, which is the state the venue can act
    on -- `repoint_picks`' reasoning for the same case.
    """
    try:
        res = revoke_offer(db, venue_id=int(db.execute(
            text("SELECT venue_id FROM gigs WHERE id = :gid"),
            {"gid": gig_id}).scalar() or 0),
            gig_id=int(gig_id), artist_id=int(artist_id))
        db.commit()
    except LineupError as e:
        # The ordinary races, all of them already handled elsewhere.
        logger.info("[LINEUP] stale offer gig=%s artist=%s not withdrawn "
                    "(%s): %s", gig_id, artist_id, reason, e)
        return {"withdrawn": 0, "reason": str(e)}
    except Exception as e:
        logger.exception("withdraw_stale_offer failed gig=%s artist=%s: %s",
                         gig_id, artist_id, e)
        db.rollback()
        return {"withdrawn": 0, "error": str(e)}

    if reason == "gone":
        try:
            db.execute(
                text("""UPDATE gig_waitlist
                           SET picked_at = NULL, picked_slot_id = NULL
                         WHERE gig_id = :gid AND artist_id = :aid
                           AND source = 'availability'
                           AND finalized_at IS NULL"""),
                {"gid": gig_id, "aid": int(artist_id)})
            db.commit()
        except Exception as e:
            logger.warning("could not drop the gone pick gig=%s artist=%s: "
                           "%s", gig_id, artist_id, e)
            # 2026-12-17: release the write lock. The two notices below SEND,
            # and `_log_email` opens its own session to record each message --
            # with the lock still held it waits the full 10s busy_timeout and
            # loses the row. A plain rollback is available here, unlike most
            # of these sites: the revoke above committed on its own success
            # path, so this discards only this UPDATE. Worth the care because
            # this runs in the SCHEDULER unit, which is where one unreleased
            # lock cost a whole hourly sweep on 2026-12-07.
            db.rollback()
    logger.info("[LINEUP] withdrew stale offer gig=%s artist=%s reason=%s",
                gig_id, artist_id, reason)
    _tell_act_the_offer_is_off(db, gig_id, int(artist_id), reason)
    _tell_venue_the_offer_is_off(db, gig_id, int(artist_id), reason,
                                 res.get("artist_name"))
    return {"withdrawn": 1, "reason": reason,
            "artist_name": res.get("artist_name")}


def live_offers_by_slot_numbers(db, gig_ids):
    """`live_offers_by_slot_number` across a series. `{gig_id: shape}`."""
    out = {}
    for gid in (gig_ids or []):
        shape = live_offers_by_slot_number(db, int(gid))
        if shape:
            out[int(gid)] = shape
    return out


def repoint_live_offers_all(db, befores):
    """`repoint_live_offers` across a series. Never raises."""
    rep, stranded = 0, []
    for gid, before in (befores or {}).items():
        r = repoint_live_offers(db, int(gid), before)
        rep += int(r.get("repointed") or 0)
        stranded += [(int(gid), a) for a in (r.get("stranded") or [])]
    return {"repointed": rep, "stranded": stranded}


def notify_offers_of_edits(db, befores):
    """`notify_offers_of_edit` across a series. Never raises."""
    told, withdrawn = 0, 0
    for gid, before in (befores or {}).items():
        r = notify_offers_of_edit(db, int(gid), before)
        told += int(r.get("told") or 0)
        withdrawn += int(r.get("withdrawn") or 0)
    return {"told": told, "withdrawn": withdrawn}


def picks_by_slot_numbers(db, gig_ids):
    """`picks_by_slot_number` across a series.

    The two recurring editors never had this, so a venue editing a SERIES
    dangled every pick on it exactly as `update_gig` used to for one night
    (2026-11-27, found wiring the offer half beside it). One of them
    rewrites slots per gig in a loop, so the snapshot is taken for the
    whole set before any of it is written.
    """
    out = {}
    for gid in (gig_ids or []):
        before = picks_by_slot_number(db, int(gid))
        if before:
            out[int(gid)] = before
    return out


def repoint_picks_all(db, befores):
    """`repoint_picks` across a series. Never raises."""
    rep, dropped = 0, 0
    for gid, before in (befores or {}).items():
        r = repoint_picks(db, int(gid), before)
        rep += int(r.get("repointed") or 0)
        dropped += int(r.get("dropped") or 0)
    return {"repointed": rep, "dropped": dropped}


def _offer_slot_rows(db, gig, artist_id, slot_row):
    """The `{{slots_table_rows}}` block for ONE slot -- the one on offer.

    Through `_nudge_slot_rows`, the same builder the availability nudge and
    `hold_offer_artist` use, so the three per-slot emails on this platform
    render the same table and the editor tests' `_detail_sequences` keeps
    understanding the variable as a slot block.
    """
    from backend.services import gig_pay as _gp
    gig_row = db.execute(
        text("""SELECT id, pay, artist_type, band_formats,
                       pay_solo, pay_duo, pay_trio, pay_full_band,
                       start_time, end_time
                  FROM gigs WHERE id = :gid"""),
        {"gid": gig["id"]}).mappings().first() or {}
    artist_row = db.execute(
        text("""SELECT id, artist_type, band_formats, styles
                  FROM artists WHERE id = :aid"""),
        {"aid": artist_id}).mappings().first() or {}
    ov_cents = _gp.override_cents(db, gig["venue_id"], artist_id)
    # `with_lineup=False`: since 2026-12-02 this email carries the full
    # detail table `hold_offer_artist` uses, which has a `Lineup` row of
    # its own. Repeating it inside the Time row said the same thing twice.
    return _nudge_slot_rows(db, gig_row, artist_row, [slot_row], ov_cents,
                            with_lineup=False)


def _tell_act_the_offer_moved(db, gig, artist_id, artist_name, what, token,
                              slot_row):
    """The night moved and the act is still holding the offer for it.

    The offer stays live and its own Accept / Decline links ride along, so
    this IS the re-confirmation -- there is no second question to answer
    and no reaffirm state, because an offer already has a yes, a no and a
    deadline. What it did not have was the truth about the night.
    """
    from backend.services.gig_hold import (_dispatch_template,
                                           offer_deadline_vars)
    try:
        from backend.services.email_dispatch import format_email_date
        date_display = format_email_date(gig["date"])
    except Exception:
        date_display = str(gig["date"])

    variables = {
        "artist_name": artist_name or "there",
        "venue_name": gig.get("venue_name") or "the venue",
        "date": date_display,
        "what_changed": what,
        "slots_table_rows": _offer_slot_rows(db, gig, artist_id, slot_row),
        "accept_url": f"https://gigsfill.com/hold/respond/{token}",
        "decline_url": f"https://gigsfill.com/hold/decline/{token}",
        "artist_id": int(artist_id),
        "gig_id": int(gig["id"]),
    }
    # The deadline is the ROW's, in the one function that reads it. The
    # offer is mid-window by definition here, so what the act needs is
    # what is LEFT of it, not the window it was sent with.
    try:
        _dl = offer_deadline_vars(db, token, gig_id=int(gig["id"]),
                                  venue_id=int(gig["venue_id"]))
        variables["time_left_label"] = _dl["time_left_label"]
        variables["offer_expires_human"] = _dl["offer_expires_human"]
    except Exception as e:
        logger.warning("offer-moved deadline failed gig=%s artist=%s: %s",
                       gig["id"], artist_id, e)
        variables["time_left_label"] = "a little while"
        variables["offer_expires_human"] = "soon"
    # The four axes on every gig email (CLAUDE.md), per artist: this act
    # holds one specific slot, so what is described is that booking.
    try:
        from backend.services import gig_pay as _gp
        variables.update(_gp.email_lineup_vars(db, int(gig["id"]),
                                               artist_id=int(artist_id)))
    except Exception as e:
        logger.warning("offer-moved lineup vars failed gig=%s: %s",
                       gig["id"], e)

    # THE SAME DETAIL TABLE THE OFFER ITSELF CARRIED. 2026-12-02, the
    # owner, pasting the hold-offer email beside this one: *"let's format
    # this the same as the other emails... i like the text of the change
    # email though."* So the words are untouched and the card below them
    # is now `hold_offer_artist`'s: Venue, Address, Title, Date, Type,
    # Lineup, Repertoire, the slot rows, Notes, then the room.
    #
    # `gig_id=` IS LOAD-BEARING (CLAUDE.md): without it this returns the
    # venue's standing answers and silently ignores the gig's `ovr_*`
    # snapshot, so a night with its own PA would be described with the
    # room's. This email exists BECAUSE the night was just edited, which
    # is the worst possible moment to quote a stale spec.
    #
    # Every key below is named by the template, and a key the template
    # names that nothing supplies mails as a literal `{{tag}}` -- which
    # happened to the blast this same morning, from helpers that were
    # computed and then never used. Hence the hint in
    # `admin-templates.js` moving in step, and the test that reads the
    # body and the sender against each other.
    variables["title"] = gig.get("title") or ""
    try:
        from backend.services.email_dispatch import _fetch_venue_detail_vars
        _vv = _fetch_venue_detail_vars(
            db, gig["venue_id"], gig_notes=gig.get("notes") or "",
            gig_id=int(gig["id"]))
        if _vv:
            variables.update(_vv)
    except Exception as e:
        # Silent no-op, like the hold offer's own fetch: the act still
        # needs to be told the night moved, and a missing Capacity row
        # is a far smaller failure than not sending at all.
        logger.warning("offer-moved venue detail failed gig=%s: %s",
                       gig["id"], e)

    for to in _nudge_recipients(db, artist_id):
        _dispatch_template(db, to_email=to,
                           template_key="venue_offer_night_changed",
                           vars=variables, venue_id=gig["venue_id"])
    try:
        from backend.services.notification_service import create_notification
        from backend.utils import get_all_entity_users
        venue = gig.get("venue_name") or "A venue"
        title = f"{venue} changed {date_display} \u2014 your offer still stands"
        body = (f"You have an offer out for {date_display} and {what}. Your "
                f"offer is still open for {variables['time_left_label']}, so "
                f"accept or decline with the new details in front of you.")
        for u in (get_all_entity_users(db, "artist", artist_id) or []):
            create_notification(db, u["user_id"], "hold_offer",
                                title, body, gig_id=int(gig["id"]),
                                venue_id=int(gig["venue_id"]),
                                artist_id=int(artist_id),
                                entity_type="artist", entity_id=int(artist_id))
        db.commit()
    except Exception as e:
        logger.warning("offer-moved notification failed artist=%s gig=%s: %s",
                       artist_id, gig["id"], e)


def _tell_venue_the_offer_moved(db, gig, artist_id, artist_name, what):
    """In-app only, and deliberately: the venue is the one who just
    pressed Save, so an email to the person who caused it is noise. What
    it does need is to know the act was re-asked -- an offer it believed
    settled is now a question again, and that changes whether it waits.
    """
    try:
        from backend.services.email_dispatch import format_email_date
        date_display = format_email_date(gig["date"])
    except Exception:
        date_display = str(gig["date"])
    try:
        # `notify_venue_team`, not a loop of its own: every user on a venue
        # sees everything, and a local copy of that rule is correct exactly
        # until the real one is tightened (CLAUDE.md).
        from backend.services.notification_service import notify_venue_team
        title = f"{artist_name or 'An act'} was told {date_display} changed"
        body = (f"You changed {date_display} while an offer to "
                f"{artist_name or 'that act'} was out \u2014 {what}. They "
                f"have been emailed the new details and their offer is "
                f"still open, so they can still accept or decline.")
        notify_venue_team(db, int(gig["venue_id"]), "hold_offer", title, body,
                          gig_id=int(gig["id"]), artist_id=int(artist_id))
        db.commit()
    except Exception as e:
        logger.warning("offer-moved venue notification failed gig=%s: %s",
                       gig["id"], e)


#: What each reason reads as in a sentence about one slot. The act-facing
#: sentences are `gig_hold._PICKED_SLOT_MESSAGES`; these are the venue's
#: half, and the clause the act's own email uses to explain the withdrawal.
_STALE_CLAUSE = {
    "filled": "the slot it was for has been booked by somebody else",
    "retyped": "the slot it was for no longer matches that act",
    "gone": "the slot it was for is no longer part of that night",
}


def _tell_act_the_offer_is_off(db, gig_id, artist_id, reason):
    """The offer has ended because its slot cannot be taken.

    Not `notify_offer_revoked`, although it goes through `revoke_offer`:
    that email says the VENUE took the offer back and may well send it
    again with a different window, which is true of the button and false
    here. The act is owed the actual reason, and it is not the same news.
    """
    from backend.services.gig_hold import _dispatch_template
    act = db.execute(
        text("""SELECT a.name, g.date, g.venue_id, v.venue_name
                  FROM artists a, gigs g JOIN venues v ON v.id = g.venue_id
                 WHERE a.id = :aid AND g.id = :gid"""),
        {"aid": artist_id, "gid": gig_id}).mappings().first()
    if not act:
        return
    try:
        from backend.services.email_dispatch import format_email_date
        date_display = format_email_date(act["date"])
    except Exception:
        date_display = str(act["date"])
    variables = {
        "artist_name": act["name"] or "there",
        "venue_name": act["venue_name"] or "the venue",
        "date": date_display,
        "why_ended": _STALE_CLAUSE.get(reason or "", _STALE_CLAUSE["filled"]),
        "artist_id": int(artist_id),
        "gig_id": int(gig_id),
    }
    # No `artist_id`: the night is no longer this act's, so what is
    # described is what the NIGHT accepts -- `notify_offer_revoked`'s
    # reading, for the same reason.
    try:
        from backend.services import gig_pay as _gp
        variables.update(_gp.email_lineup_vars(db, int(gig_id)))
    except Exception as e:
        logger.warning("offer-off lineup vars failed gig=%s: %s", gig_id, e)
    for to in _nudge_recipients(db, artist_id):
        _dispatch_template(db, to_email=to,
                           template_key="venue_offer_slot_gone",
                           vars=variables, venue_id=act["venue_id"])
    try:
        from backend.services.notification_service import create_notification
        from backend.utils import get_all_entity_users
        venue = act["venue_name"] or "A venue"
        title = f"The offer for {date_display} has ended"
        body = (f"{venue}'s offer for {date_display} is no longer open \u2014 "
                f"{variables['why_ended']}. Nothing was booked, and you are "
                f"still on their list as available for that date.")
        for u in (get_all_entity_users(db, "artist", artist_id) or []):
            create_notification(db, u["user_id"], "offer_revoked",
                                title, body, gig_id=int(gig_id),
                                venue_id=int(act["venue_id"]),
                                artist_id=int(artist_id),
                                entity_type="artist", entity_id=int(artist_id))
        db.commit()
    except Exception as e:
        logger.warning("offer-off notification failed artist=%s gig=%s: %s",
                       artist_id, gig_id, e)


def _tell_venue_the_offer_is_off(db, gig_id, artist_id, reason, artist_name):
    """An offer the venue was waiting on has ended, and not because the
    act answered. Email AND in-app, unlike the moved-night notice.

    The venue is not necessarily the cause here: the hourly sweep finds
    this state when another door books the slot, days after the venue
    last looked at the night. An in-app badge alone would let a night the
    venue believes is settled run out with nobody on it.
    """
    from backend.services.gig_hold import _dispatch_template
    row = db.execute(
        text("""SELECT g.date, g.venue_id, v.venue_name,
                       a.name AS artist_name
                  FROM gigs g JOIN venues v ON v.id = g.venue_id
                  LEFT JOIN artists a ON a.id = :aid
                 WHERE g.id = :gid"""),
        {"gid": gig_id, "aid": artist_id}).mappings().first()
    if not row:
        return
    name = artist_name or row["artist_name"] or "That act"
    try:
        from backend.services.email_dispatch import format_email_date
        date_display = format_email_date(row["date"])
    except Exception:
        date_display = str(row["date"])
    variables = {
        "venue_name": row["venue_name"] or "your venue",
        "artist_name": name,
        "date": date_display,
        "why_ended": _STALE_CLAUSE.get(reason or "", _STALE_CLAUSE["filled"]),
        "venue_id": int(row["venue_id"]),
        "gig_id": int(gig_id),
    }
    try:
        from backend.services import gig_pay as _gp
        variables.update(_gp.email_lineup_vars(db, int(gig_id)))
    except Exception as e:
        logger.warning("offer-off venue vars failed gig=%s: %s", gig_id, e)
    from backend.services.gig_hold import _venue_emails
    for to in _venue_emails(db, int(row["venue_id"])):
        _dispatch_template(db, to_email=to,
                           template_key="hold_offer_slot_gone_venue",
                           vars=variables)
    try:
        from backend.services.notification_service import notify_venue_team
        title = f"{name}'s offer for {date_display} has ended"
        body = (f"The offer to {name} for {date_display} is no longer open "
                f"\u2014 {variables['why_ended']}. They have been told, and "
                f"nothing was booked. They are still on your list for that "
                f"date, so you can pick a slot and send again.")
        notify_venue_team(db, int(row["venue_id"]), "hold_offer", title, body,
                          gig_id=int(gig_id), artist_id=int(artist_id))
        db.commit()
    except Exception as e:
        logger.warning("offer-off venue notification failed gig=%s: %s",
                       gig_id, e)


# ── the venue took the whole date away ──────────────────────────────────
#
# 2026-11-27, the owner: *"yes if venue deletes date, artist needs to be
# notified"*.
#
# `cleanup_hold_records` has invalidated in-flight offers since the Jun
# 2026 audit, and its own docstring says why: *"In-flight email links
# stayed valid (an artist could click their old email Accept link and try
# to book a slot that no longer exists)"*. So the code already knew an
# offer was in flight and knew it was killing it. **It just never said so
# to the one person holding it.** Probed before fixing, on a night with a
# live offer:
#
#     EMAILS SENT TO ANYONE: []
#     WAITLIST ROWS LEFT:    0
#     ACCEPT LINK NOW SAYS:  "This offer link isn't valid. It may have
#                             been replaced by a newer offer."
#
# Nothing replaced it. The venue removed the date, and the act is left
# holding a dead link and a sentence that blames a newer offer that does
# not exist.
#
# Two doors reach this, and between them they are every way a venue can
# take a date away:
#
#   * `gig_cleanup.delete_gig_completely` — eight call sites, among them
#     the series shrink, Delete Recurring and the venue UI's Cancel Gig.
#     It never called `cleanup_hold_records` at all -- which is why
#     that function carried a `delete_rows=True` mode, documented for
#     "full-gig delete paths", that nothing had ever called. Removed
#     2026-11-28: this function does those same DELETEs itself.
#   * `gig_cleanup.cleanup_hold_records` — the two cancel paths, which
#     keep the gig row and wind the offers down.
#
# Hooked at the top of both rather than at the eight, for the reason
# CLAUDE.md gives about the three cancellation endpoints: a fix applied
# per-site is a fix that misses one.


def notify_offers_date_removed(db, gig_id, cancelled=False):
    """Tell every act holding a live offer that the date is gone.

    Called BEFORE the rows are invalidated or deleted, because everything
    the email says — the date, the venue, the act's own axes — is read off
    rows the caller is about to remove.

    Never raises. This runs inside a cancel or a delete that has already
    been decided, and an email that cannot be composed must not leave the
    venue with a half-deleted gig.

    Returns `{"told": n, "artist_ids": [...]}`.
    """
    try:
        return _notify_offers_date_removed(db, gig_id, cancelled)
    except Exception as e:
        logger.error("notify_offers_date_removed failed gig=%s: %s",
                     gig_id, e, exc_info=True)
        return {"told": 0, "error": str(e)}


def _notify_offers_date_removed(db, gig_id, cancelled):
    gig = db.execute(
        text("""SELECT g.id, g.venue_id, g.date, v.venue_name
                  FROM gigs g JOIN venues v ON v.id = g.venue_id
                 WHERE g.id = :gid"""),
        {"gid": gig_id}).mappings().first()
    if not gig:
        # Already gone. Nothing to read and nobody to describe it to.
        return {"told": 0, "reason": "the gig is gone"}

    rows = db.execute(
        text("""SELECT w.artist_id, a.name AS artist_name
                  FROM gig_waitlist w
                  JOIN artists a ON a.id = w.artist_id
                 WHERE w.gig_id = :gid
                   AND w.source = 'hold'
                   AND w.offer_sent = 1
                   AND COALESCE(w.offer_declined, 0) = 0
                   AND a.deleted_at IS NULL"""),
        {"gid": gig_id}).mappings().all()
    if not rows:
        return {"told": 0, "reason": "no offer was out"}

    # The four axes, read while the gig still exists.
    axes = {}
    try:
        from backend.services import gig_pay as _gp
        axes = _gp.email_lineup_vars(db, int(gig_id)) or {}
    except Exception as e:
        logger.warning("date-removed lineup vars failed gig=%s: %s", gig_id, e)
    try:
        from backend.services.email_dispatch import format_email_date
        date_display = format_email_date(gig["date"])
    except Exception:
        date_display = str(gig["date"])

    from backend.services.gig_hold import _dispatch_template
    told = []
    for r in rows:
        aid = int(r["artist_id"])
        try:
            # An act BOOKED on this same night is already getting the
            # cancellation email, which says the night is off. Two
            # messages saying that is one too many -- this one is for the
            # act whose only connection to the night is an offer nobody
            # has answered.
            booked = db.execute(
                text(f"""SELECT 1 FROM gig_slots
                          WHERE gig_id = :gid AND artist_id = :aid
                            AND status IN {COMMITTED_SLOT_STATUSES}"""),
                {"gid": gig_id, "aid": aid}).first()
            if booked:
                continue
            variables = {
                "artist_name": r["artist_name"] or "there",
                "venue_name": gig["venue_name"] or "the venue",
                "date": date_display,
                "why_ended": ("has cancelled that date" if cancelled
                              else "has taken that date off its calendar"),
                "artist_id": aid,
            }
            variables.update(axes)
            # NOTE: no `gig_id` and no per-gig link. The gig is being
            # deleted, so a "See This Date" button would 404 -- and a dead
            # link is the shape of the failure this email exists to end.
            for to in _nudge_recipients(db, aid):
                _dispatch_template(db, to_email=to,
                                   template_key="venue_offer_date_removed",
                                   vars=variables,
                                   venue_id=gig["venue_id"])
            _notify_act_date_removed(db, gig, aid, date_display,
                                     variables["why_ended"])
            told.append(aid)
        except Exception as e:
            # Per-act, the rule every fan-out here follows.
            logger.exception("date-removed notice failed gig=%s artist=%s: "
                             "%s", gig_id, aid, e)
    if told:
        logger.info("[LINEUP] gig=%s %s -- told %d act(s) holding an offer",
                    gig_id, "cancelled" if cancelled else "removed",
                    len(told))
    return {"told": len(told), "artist_ids": told}


def _notify_act_date_removed(db, gig, artist_id, date_display, why):
    """The in-app line beside the email.

    `gig_id` is deliberately NOT attached: `delete_gig_completely` DELETEs
    `notifications WHERE gig_id = :gid`, so a notification stamped with it
    would be written and then deleted microseconds later by the same call
    that triggered it. The venue is attached instead, which is what the
    Activity Center needs to hyperlink the name.
    """
    try:
        from backend.services.notification_service import create_notification
        from backend.utils import get_all_entity_users
        venue = gig["venue_name"] or "A venue"
        title = f"{date_display} is no longer available at {venue}"
        body = (f"{venue} {why}, so the offer you were sent for "
                f"{date_display} is no longer open. Nothing was booked and "
                f"there is nothing you need to do. Their other open dates "
                f"are still on your calendar.")
        for u in (get_all_entity_users(db, "artist", artist_id) or []):
            create_notification(db, u["user_id"], "offer_revoked",
                                title, body,
                                venue_id=int(gig["venue_id"]),
                                artist_id=int(artist_id),
                                entity_type="artist", entity_id=int(artist_id))
        db.commit()
    except Exception as e:
        logger.warning("date-removed notification failed artist=%s gig=%s: "
                       "%s", artist_id, gig["id"], e)


# ── the act answers the change ──────────────────────────────────────────
#
# 2026-11-23, the owner: *"i think we should make them choose yes the
# change is fine they can still play, or no now they cant play. if no,
# venue gets alerted and the gig goes back to green and Open."* And:
# *"they can answer directly from email or in the gig modal on the
# calendar, the Im Available button should show Im Still Available, or
# No, Cant play now."*
#
# Why silence cannot mean yes
# ---------------------------
# The act said it could play a night with different hours. Treating no
# reply as "still fine" books somebody into a night they never agreed to
# -- the trap the whole edit notice exists to close. So while
# `reaffirm_needed_at` is set the pick is NOT sendable: `finalize` skips
# it by name, exactly as it does for a ban or a vanished slot, and the
# venue's board shows the pick as unconfirmed rather than ready.
#
# The token is stateless (`itsdangerous`, its own salt) rather than a
# column, following `demo_requests`' prospect links: the row state
# decides what the answer DOES, so a replayed token cannot do anything
# the current state does not allow.

REAFFIRM_SALT = "availability-reaffirm"

#: A year, because a venue drafts a calendar months out and the act's
#: answer has to stay actionable for as long as the night is.
REAFFIRM_MAX_AGE = 60 * 60 * 24 * 400


def mark_needs_reaffirm(db, gig_id, artist_id):
    """The act's answer is stale until they confirm the new shape."""
    try:
        db.execute(
            text("""UPDATE gig_waitlist
                       SET reaffirm_needed_at = CURRENT_TIMESTAMP,
                           reaffirmed_at = NULL
                     WHERE gig_id = :gid AND artist_id = :aid
                       AND source = 'availability'
                       AND finalized_at IS NULL"""),
            {"gid": gig_id, "aid": artist_id})
        db.commit()
    except Exception as e:
        # The EMAIL is the channel that matters; a failed stamp must not
        # stop the act being told the night moved.
        logger.warning("mark_needs_reaffirm failed gig=%s artist=%s: %s",
                       gig_id, artist_id, e)
        # 2026-12-17: ...and that email is exactly the problem, because the
        # failed stamp still holds SQLite's write lock. `_log_email` opens
        # its own session to record the message, so without this the mail
        # this comment is protecting goes out unrecorded after a 10s stall.
        try:
            db.commit()
        except Exception:
            db.rollback()


def reaffirm_token(gig_id, artist_id) -> str:
    from itsdangerous import URLSafeTimedSerializer
    from backend.utils import signing_keys
    return URLSafeTimedSerializer(
        signing_keys()[0], salt=REAFFIRM_SALT).dumps(
            {"g": int(gig_id), "a": int(artist_id)})


def verify_reaffirm_token(token):
    """`(gig_id, artist_id)`, or None when the token does not check out."""
    from backend.utils import loads_rotating
    try:
        payload = loads_rotating(REAFFIRM_SALT, token, REAFFIRM_MAX_AGE)
        return int(payload["g"]), int(payload["a"])
    except Exception as e:
        logger.info("reaffirm token rejected: %s", e)
        return None


def reaffirm_links(gig_id, artist_id):
    """The two URLs the changed-night email puts behind its buttons.

    Same literal base as the hold offer's own links (`gig_hold` ~1285),
    which is the shape every token link on this platform uses.
    """
    base = "https://gigsfill.com"
    tok = reaffirm_token(gig_id, artist_id)
    return {
        "still_ok_url": f"{base}/availability/reaffirm?token={tok}&answer=yes",
        "cannot_play_url": f"{base}/availability/reaffirm?token={tok}&answer=no",
    }


def needs_reaffirm(db, gig_id, artist_id) -> bool:
    """Is this act's availability waiting on an answer to a change?"""
    try:
        row = db.execute(
            text("""SELECT 1 FROM gig_waitlist
                     WHERE gig_id = :gid AND artist_id = :aid
                       AND source = 'availability'
                       AND finalized_at IS NULL
                       AND reaffirm_needed_at IS NOT NULL LIMIT 1"""),
            {"gid": gig_id, "aid": artist_id}).first()
        return row is not None
    except Exception as e:
        logger.warning("needs_reaffirm lookup failed gig=%s artist=%s: %s",
                       gig_id, artist_id, e)
        return False


def reaffirm(db, gig_id, artist_id, still_available: bool):
    """The act's answer to a changed night. Both branches end here.

    YES clears the flag and keeps everything: the pick, if the venue made
    one, stands and becomes sendable again.

    NO withdraws the availability outright and drops any pick with it,
    which is what puts the night back to green and Open -- the owner's
    *"venue gets alerted and the gig goes back to green and Open. user has
    to choose another artist."* The row is deleted rather than flagged,
    because an act that cannot play is not waiting on anything, and a
    `source='availability'` row that means "no" would be read as "yes" by
    every consumer that counts them.
    """
    # NOT filtered on `source` here, deliberately. `gig_waitlist` is
    # UNIQUE(gig_id, artist_id), so this is THE row for this pair whatever
    # its source has become -- and `finalize` flips it to 'hold'. With the
    # filter on, a finalized row simply was not found and the act was told
    # "that date is no longer on your list" while an offer sat in their
    # inbox. The source is read below instead, so each state gets its own
    # sentence.
    row = db.execute(
        text("""SELECT w.id, w.picked_at, w.reaffirm_needed_at,
                       w.finalized_at, w.source, a.name AS artist_name,
                       g.venue_id, g.date, v.venue_name
                  FROM gig_waitlist w
                  JOIN artists a ON a.id = w.artist_id
                  JOIN gigs g ON g.id = w.gig_id
                  JOIN venues v ON v.id = g.venue_id
                 WHERE w.gig_id = :gid AND w.artist_id = :aid"""),
        {"gid": gig_id, "aid": artist_id}).mappings().first()
    if not row:
        # Already withdrawn, already finalized, or never there. Reported
        # as a state rather than an error: the act clicked a link in an
        # email and deserves a sentence, not a 404.
        return {"ok": True, "state": "gone",
                "message": "That date is no longer on your list, so there "
                           "is nothing to confirm."}
    if row["finalized_at"] or (row["source"] or "") == "hold":
        return {"ok": True, "state": "offered",
                "message": "The venue has already sent you an offer for "
                           "this date -- check your email for it and "
                           "accept or decline there."}
    if (row["source"] or "") != "availability":
        # A cancellation-queue row for the same pair. A reaffirm token is
        # only ever minted against an availability row, so reaching this
        # means the availability was withdrawn and something else took the
        # pair's one row -- not a question this function can answer.
        return {"ok": True, "state": "gone",
                "message": "That date is no longer on your list, so there "
                           "is nothing to confirm."}

    if still_available:
        db.execute(
            text("""UPDATE gig_waitlist
                       SET reaffirm_needed_at = NULL,
                           reaffirmed_at = CURRENT_TIMESTAMP
                     WHERE id = :id"""), {"id": row["id"]})
        db.commit()
        logger.info("[LINEUP] artist=%s re-confirmed gig=%s", artist_id,
                    gig_id)
        return {"ok": True, "state": "confirmed",
                "message": "Thanks -- you are still down as available for "
                           "this date."}

    was_picked = bool(row["picked_at"])
    db.execute(text("DELETE FROM gig_waitlist WHERE id = :id"),
               {"id": row["id"]})
    db.commit()
    _alert_venue_of_withdrawal(db, dict(row), gig_id, artist_id, was_picked)
    logger.info("[LINEUP] artist=%s withdrew from gig=%s after a change "
                "(was_picked=%s)", artist_id, gig_id, was_picked)
    return {"ok": True, "state": "withdrawn", "was_picked": was_picked,
            "message": "Thanks for letting them know -- you are off this "
                       "date and the venue has been told."}


def _alert_venue_of_withdrawal(db, row, gig_id, artist_id, was_picked):
    """Tell the venue, in-app, that the night is open again.

    In-app only, and deliberately: this fires when the venue has just
    edited its own calendar and is looking at it. A picked act dropping
    out is the louder case and says so, because that night went from
    decided back to needing a decision.
    """
    try:
        from backend.services.notification_service import create_notification
        from backend.utils import get_all_entity_users
        try:
            from backend.services.email_dispatch import format_email_date
            when = format_email_date(row.get("date"))
        except Exception:
            when = str(row.get("date") or "that date")
        who = row.get("artist_name") or "An artist"
        if was_picked:
            title = f"{who} can no longer play {when}"
            body = (f"You had picked {who} for {when}, but after your change "
                    f"to that night they say they can no longer play it. The "
                    f"slot is open again \u2014 open the date to pick "
                    f"somebody else.")
        else:
            title = f"{who} is no longer available {when}"
            body = (f"{who} has withdrawn their availability for {when} "
                    f"following your change to that night.")
        for u in (get_all_entity_users(db, "venue", row["venue_id"]) or []):
            create_notification(db, u["user_id"], "availability_withdrawn",
                                title, body, gig_id=int(gig_id),
                                venue_id=int(row["venue_id"]),
                                artist_id=int(artist_id),
                                entity_type="venue", entity_id=int(row["venue_id"]))
        db.commit()
    except Exception as e:
        logger.warning("withdrawal alert failed gig=%s artist=%s: %s",
                       gig_id, artist_id, e)
