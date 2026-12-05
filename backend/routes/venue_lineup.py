"""Phase 3 routes: the venue picks its line-up, then finalizes.

2026-11-20. Thin by design -- every rule lives in
`backend/services/venue_lineup.py`, and these four endpoints only
authorize, translate and report. That split is what lets the state
machine be tested without a request, and it is the convention the rest of
this feature follows (`gig_visibility`, `booking_mode`).

Its own file rather than more of `waitlist.py` because the waitlist
module is already three features deep -- the cancellation queue, the hold
rotation, and Phase 2's availability -- and the picking surface is the
venue's, not the artist's.

The suspension gate
-------------------
`finalize` carries it; the other three do not, and that is deliberate.
CLAUDE.md's rule is that the gate belongs on *"an endpoint that commits a
venue to paying"*. Picking commits nothing: it is a note the venue makes
to itself that sends nothing and can be undone. Finalize is the moment
the platform emails an artist an offer which, accepted, becomes a booking
the venue is charged for -- so a venue that is behind on its card must
not reach it, for the same reason it cannot post a gig. Picking stays
open so that a suspended venue can still do the planning it will finalize
once it has paid, exactly as cancelling and contract signing stay open.
"""
import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text

from backend.db import get_db
from backend.routes.auth import get_current_user
from backend.services import venue_lineup as vl
from backend.utils import check_venue_access

logger = logging.getLogger("gigsfill.routes.venue_lineup")

router = APIRouter()


def _unwrap(e: vl.LineupError):
    """A refused pick, as the HTTP answer it already knows it is.

    The service raises with its own status and a message written for the
    venue, so restating either here is a second place for them to drift.
    `extra` carries the slot candidates on an ambiguous pick, which the
    UI needs to ask the question.
    """
    return HTTPException(e.status, detail=e.message) if not e.extra else \
        HTTPException(e.status, detail={"message": e.message, **e.extra})


@router.get("/api/venues/{venue_id}/lineup/picks")
def get_picks(venue_id: int, user=Depends(get_current_user),
              db=Depends(get_db)):
    """What Finalize is about to send.

    The same function `finalize` reads, so the confirmation screen and
    the action cannot disagree about who is on the list -- the failure
    this feature cannot have is a venue pressing Finalize and finding out
    afterwards which nine of its twelve went out.
    """
    check_venue_access(db, venue_id, user.id)
    rows = vl.picks_for_venue(db, venue_id)
    out, index = [], {}
    for r in rows:
        gid = int(r["gig_id"])
        if gid not in index:
            index[gid] = {
                "gig_id": gid, "date": r["date"],
                "start_time": r["start_time"], "title": r["title"],
                # The night's SPAN, for the row's time column. `end_time`
                # alone is the first set's end on a multi-slot night, and
                # the panel reads `span_*` first -- see
                # `services/gig_span.py` for the midnight rule.
                "end_time": r["end_time"],
                "span_start": r["span_start"], "span_end": r["span_end"],
                "is_draft": bool(int(r["is_draft"] or 0)),
                "picks": [],
            }
            out.append(index[gid])
        index[gid]["picks"].append({
            "artist_id": int(r["artist_id"]),
            "artist_name": r["artist_name"],
            "slot_id": r["picked_slot_id"],
            "slot_number": r["slot_number"],
            "slot_start": r["slot_start"], "slot_end": r["slot_end"],
            "slot_status": r["slot_status"],
            "picked_at": r["picked_at"],
            # 2026-11-23: the Line-up tab's send dialog needs this to
            # grey a pick `finalize` would skip. `_why_not_sendable`
            # refuses a pick whose night changed after the act answered,
            # and without it here that refusal only ever appeared
            # afterwards, in the skipped half of the report.
            "needs_reaffirm": bool(r["reaffirm_needed_at"]),
        })
    return {
        "venue_id": venue_id,
        "gig_count": len(out),
        "pick_count": len(rows),
        # A draft among the picks is the one thing Finalize will refuse,
        # so the screen has to be able to say so BEFORE the venue presses
        # it rather than report it afterwards.
        "draft_gig_count": sum(1 for g in out if g["is_draft"]),
        "gigs": out,
    }


@router.get("/api/venues/{venue_id}/gigs/{gig_id}/availability")
def get_gig_roster(venue_id: int, gig_id: int, user=Depends(get_current_user),
                   db=Depends(get_db)):
    """Who said they can play ONE date, for that night's own modal.

    2026-11-21, the owner: *"i suppose clicking the gig bubble should also
    show the current results of the gig, like our waitlist view."*

    The shared gig modal gets this inside `modal-data`
    (`availability_roster`), but on the VENUE calendar an `open` gig does
    not open the shared modal at all -- it opens the edit form in
    `venue.create-gigs.js`, which is precisely the state where availability
    exists. Hence a small endpoint of its own for that form to call, rather
    than making the edit path fetch the whole modal payload.

    Deliberately NOT filtered by `gig_visibility`: a draft collects nothing,
    but a gig can be published, collect availability and then be
    unpublished while the venue decides -- `vl.pick` allows picking a draft
    for exactly that reason. Hiding the rows would read as the answers
    having been discarded. Ownership is established by `check_venue_access`
    plus the bound venue filter below.
    """
    check_venue_access(db, venue_id, user.id)
    own = db.execute(
        text("SELECT venue_id, COALESCE(is_draft, 0) AS is_draft "
             "FROM gigs WHERE id = :gid"),
        {"gid": gig_id}).mappings().first()
    if not own:
        raise HTTPException(404, "Gig not found")
    if int(own["venue_id"]) != int(venue_id):
        raise HTTPException(403, "That gig belongs to another venue.")
    # The MODE travels with the answer. An `artist_books` venue has no
    # availability rows at all, so without this the caller cannot tell "no
    # act has answered yet" from "this venue does not collect availability"
    # -- and would show the first message to a venue where artists book
    # themselves, which is a sentence about a feature it does not have.
    try:
        from backend.services import booking_mode as _bm
        _books = bool(_bm.venue_books(db, venue_id))
    except Exception as _me:
        logger.warning("get_gig_roster: mode lookup failed for venue %s: %s",
                       venue_id, _me)
        _books = False

    roster = vl.roster_for_gig(db, gig_id)

    # 2026-11-21: who has NOT answered. The panel could say who said yes and
    # had no way to say who never replied -- which is the list the venue
    # chases. "Nobody has answered" and "I asked four and heard from one" are
    # different situations and the screen showed them the same.
    #
    # Never fatal: an empty `awaiting` is the old behavior, while an error
    # here would take the roster down with it and the venue would read that
    # as nobody having answered at all.
    try:
        awaiting = vl.awaiting_reply(db, venue_id, gig_id)
    except Exception as _ae:
        logger.warning("get_gig_roster: awaiting_reply failed venue=%s "
                       "gig=%s: %s", venue_id, gig_id, _ae)
        awaiting = []

    # 2026-11-24: and what is already OUT. `finalize` moves a picked row to
    # `source='hold'`, which is exactly what `roster_for_gig` filters out --
    # so the act the venue had just sent an offer to vanished from this
    # panel and the empty state told it nobody had answered. Its own try for
    # the same reason as `awaiting`: the roster is what the venue came for.
    try:
        offers = vl.offers_for_gig(db, gig_id)
    except Exception as _oe:
        logger.warning("get_gig_roster: offers_for_gig failed venue=%s "
                       "gig=%s: %s", venue_id, gig_id, _oe)
        offers = []

    return {
        "gig_id": gig_id,
        "venue_id": venue_id,
        "venue_books": _books,
        "is_draft": bool(int(own["is_draft"] or 0)),
        "responded": len(roster),
        "picked": sum(1 for r in roster if r["picked"]),
        "roster": roster,
        "awaiting": awaiting,
        "awaiting_count": len(awaiting),
        "offers": offers,
        "offers_out": sum(1 for o in offers if o["state"] == "out"),
    }


@router.get("/api/venues/{venue_id}/lineup/mode-flip-impact")
def get_mode_flip_impact(venue_id: int, user=Depends(get_current_user),
                         db=Depends(get_db)):
    """Who is left waiting if this venue stops hand-booking its dates.

    Read-only, and it reads the same function the action does
    (`venue_lineup.mode_flip_impact`), so the confirmation the venue
    sees and the emails that go out cannot disagree about who is
    affected -- the pairing `get_picks` exists for, and the failure that
    feature cannot have.

    Safe to call in any mode: at an `artist_books` venue there is
    nothing outstanding, so it answers zeros rather than refusing. The
    Preferences toggle asks before every flip and decides from the
    numbers whether to say anything at all.
    """
    check_venue_access(db, venue_id, user.id)
    out = vl.mode_flip_impact(db, venue_id)
    # `_targets` carries the raw rows for the sender; the browser gets
    # the summary only.
    out.pop("_targets", None)
    return out


@router.post("/api/venues/{venue_id}/lineup/pick")
def post_pick(venue_id: int, data: dict, user=Depends(get_current_user),
              db=Depends(get_db)):
    """Record a pick. Sends nothing — see the service's state machine."""
    check_venue_access(db, venue_id, user.id)
    try:
        gig_id = int(data.get("gig_id"))
        artist_id = int(data.get("artist_id"))
    except (TypeError, ValueError):
        raise HTTPException(400, "gig_id and artist_id are required.")
    slot_id = data.get("slot_id")
    try:
        slot_id = int(slot_id) if slot_id not in (None, "") else None
    except (TypeError, ValueError):
        raise HTTPException(400, "slot_id must be a number.")
    try:
        out = vl.pick(db, venue_id, gig_id, artist_id, slot_id=slot_id)
    except vl.LineupError as e:
        db.rollback()
        raise _unwrap(e)
    db.commit()
    return out


@router.post("/api/venues/{venue_id}/lineup/unpick")
def post_unpick(venue_id: int, data: dict, user=Depends(get_current_user),
                db=Depends(get_db)):
    """Undo a pick. The act stays available and is told nothing."""
    check_venue_access(db, venue_id, user.id)
    try:
        gig_id = int(data.get("gig_id"))
        artist_id = int(data.get("artist_id"))
    except (TypeError, ValueError):
        raise HTTPException(400, "gig_id and artist_id are required.")
    try:
        out = vl.unpick(db, venue_id, gig_id, artist_id)
    except vl.LineupError as e:
        db.rollback()
        raise _unwrap(e)
    db.commit()
    return out


@router.post("/api/venues/{venue_id}/lineup/revoke-offer")
def post_revoke_offer(venue_id: int, data: dict, user=Depends(get_current_user),
                      db=Depends(get_db)):
    """Take back an offer that is still out, and tell the act.

    2026-11-24, the owner: *"There should be a revoke offer, etc..."* --
    said about a night whose only act had just been sent one.

    The notification is sent AFTER the commit, deliberately: the state
    change is what must not be lost, and `_dispatch_template` swallows its
    own transport failures. Same ordering as `post_nudge`'s sibling in the
    service, for the same reason.
    """
    check_venue_access(db, venue_id, user.id)
    try:
        gig_id = int(data.get("gig_id"))
        artist_id = int(data.get("artist_id"))
    except (TypeError, ValueError):
        raise HTTPException(400, "gig_id and artist_id are required.")
    try:
        out = vl.revoke_offer(db, venue_id, gig_id, artist_id)
    except vl.LineupError as e:
        db.rollback()
        raise _unwrap(e)
    db.commit()
    try:
        told = vl.notify_offer_revoked(db, gig_id, artist_id)
        out["emailed"] = told.get("emailed", 0)
    except Exception as e:
        logger.warning("revoke-offer: notify failed venue=%s gig=%s "
                       "artist=%s: %s", venue_id, gig_id, artist_id, e)
        out["emailed"] = 0
    out["message"] = (
        f"Offer to {out['artist_name']} withdrawn"
        + (f" and {out['artist_name']} told." if out.get("emailed")
           else ". They have no email on file, so nothing could be sent.")
    )
    return out


@router.post("/api/venues/{venue_id}/lineup/reopen-offer")
def post_reopen_offer(venue_id: int, data: dict, user=Depends(get_current_user),
                      db=Depends(get_db)):
    """Put a declined or lapsed offer back on the board. Sends nothing.

    No suspension gate, deliberately, for the same reason `unpick` has
    none: this creates no obligation -- it returns a row to AVAILABLE and
    the act is told nothing. The gate belongs on `finalize`, which is
    what actually commits the venue to paying, and which this makes
    reachable again rather than replacing.
    """
    check_venue_access(db, venue_id, user.id)
    try:
        gig_id = int(data.get("gig_id"))
        artist_id = int(data.get("artist_id"))
    except (TypeError, ValueError):
        raise HTTPException(400, "gig_id and artist_id are required.")
    try:
        out = vl.reopen_offer(db, venue_id, gig_id, artist_id)
    except vl.LineupError as e:
        db.rollback()
        raise _unwrap(e)
    db.commit()
    out["message"] = (
        f"{out['artist_name']} is back on this date as available. Pick a "
        f"slot and send the offer again when you are ready — nothing "
        f"has been sent to them.")
    return out


@router.post("/api/venues/{venue_id}/lineup/finalize")
def post_finalize(venue_id: int, data: dict = None,
                  user=Depends(get_current_user), db=Depends(get_db)):
    """Send the offers. The one call in this feature that reaches a user.

    `gig_ids` limits it to some nights; omitted, it finalizes everything
    picked, which is the *"Finalize Calendar"* button. `artist_ids`
    narrows it further, which is what the confirmation's tick list
    sends: the venue may have picked four acts and want to offer two of
    them today.

    `window_hours` is how long the offers stay open (2026-11-23, the
    owner: *"24 hours is too fast. the user might be ok with 2 weeks!
    ... default to 7 days, but make it editable"*). Omitted, each gig
    keeps its own `hold_offer_window_hours`, so nothing that predates
    the setting changes. `finalize` clamps it per gig so an offer cannot
    expire after the show, and the report says which rows were
    shortened.

    The report is returned whole, skipped rows included, because a
    Finalize that quietly sends nine of twelve is this feature's worst
    failure and the venue has to see it in the same response.
    """
    check_venue_access(db, venue_id, user.id)

    # Obligation-creating: an accepted offer is a booking the venue is
    # charged for. Same gate as posting a gig -- see the module docstring
    # for why picking is not gated and this is.
    from backend.services.venue_suspension import block_if_suspended
    block_if_suspended(db, venue_id, action="finalize a line-up")

    gig_ids = (data or {}).get("gig_ids") or None
    if gig_ids is not None:
        # A bare string iterates CHARACTER BY CHARACTER: "900" becomes
        # [9, 0, 0], three gig ids nobody has, and the send then reports
        # "0 offers sent" with no reason. Silent-wrong, so the type is
        # checked rather than coerced.
        if isinstance(gig_ids, (str, bytes)) or not isinstance(gig_ids, list):
            raise HTTPException(400, "gig_ids must be a list of gig ids.")
        try:
            gig_ids = [int(g) for g in gig_ids]
        except (TypeError, ValueError):
            raise HTTPException(400, "gig_ids must be a list of gig ids.")
        if not gig_ids:
            gig_ids = None

    # An empty list means "nobody", which `finalize` would read as
    # "everybody" if it arrived as None -- the same `or None` trap the
    # gig_ids branch above guards. Distinguished explicitly: a tick list
    # the venue emptied must send nothing, not everything.
    artist_ids = (data or {}).get("artist_ids")
    if artist_ids is not None:
        # Same trap as `gig_ids` above: "410" would become [4, 1, 0].
        if (isinstance(artist_ids, (str, bytes))
                or not isinstance(artist_ids, list)):
            raise HTTPException(400,
                                "artist_ids must be a list of artist ids.")
        try:
            artist_ids = [int(a) for a in artist_ids]
        except (TypeError, ValueError):
            raise HTTPException(400,
                                "artist_ids must be a list of artist ids.")
        if not artist_ids:
            return {"ok": True, "sent": [], "sent_count": 0,
                    "skipped": [], "skipped_count": 0,
                    "errors": [], "error_count": 0,
                    "message": "Nobody was ticked, so no offers were sent."}

    window_hours = (data or {}).get("window_hours")
    if window_hours is not None:
        try:
            window_hours = int(window_hours)
        except (TypeError, ValueError):
            raise HTTPException(400, "window_hours must be a whole number "
                                     "of hours.")
        if not (vl.MIN_OFFER_WINDOW_HOURS <= window_hours
                <= vl.MAX_OFFER_WINDOW_HOURS):
            raise HTTPException(
                400, f"How long an offer stays open must be between "
                     f"{vl.MIN_OFFER_WINDOW_HOURS} and "
                     f"{vl.MAX_OFFER_WINDOW_HOURS} hours.")

    rep = vl.finalize(db, venue_id, gig_ids=gig_ids, artist_ids=artist_ids,
                      window_hours=window_hours)
    logger.info(f"[LINEUP] venue={venue_id} finalize sent={rep['sent_count']} "
                f"skipped={rep['skipped_count']} errors={rep['error_count']}")
    return rep


@router.post("/api/venues/{venue_id}/lineup/nudge")
def post_nudge(venue_id: int, data: dict, user=Depends(get_current_user),
               db=Depends(get_db)):
    """Ask one act, by name, whether it can play one night.

    2026-11-21. The board can show who has not answered; this is the
    asking. Deliberately NOT a batch: "nudge everybody" is the blast
    wearing a different hat, and the blast is gated off at a hand-booking
    venue because every booking door there answers 409. One act, chosen,
    is the gesture the venue actually makes.

    The 429 is the cooldown, not a rate limiter: `NudgeRefused` carries it
    and `_unwrap` passes it through with the venue-facing sentence the
    service wrote.
    """
    check_venue_access(db, venue_id, user.id)

    # Obligation-shaped: asking an act to hold a night this venue cannot
    # finalize is worse than saying nothing, and `post_finalize` carries
    # the same gate. Here rather than in the service so the registry in
    # `tests/test_a_suspension_that_actually_suspends.py` can see it.
    from backend.services.venue_suspension import block_if_suspended
    block_if_suspended(db, venue_id, action="ask artists about a date")

    try:
        gig_id = int(data.get("gig_id"))
        artist_id = int(data.get("artist_id"))
    except (TypeError, ValueError):
        raise HTTPException(400, "gig_id and artist_id are required.")
    try:
        out = vl.send_availability_nudge(db, venue_id, gig_id, artist_id)
    except vl.LineupError as e:
        # No rollback: `send_availability_nudge` commits its claim before it
        # sends and releases it itself on failure, so there is nothing of
        # ours left open -- and a rollback here would undo that release.
        raise _unwrap(e)
    return out


@router.post("/api/venues/{venue_id}/lineup/invite")
def post_invite(venue_id: int, data: dict, user=Depends(get_current_user),
                db=Depends(get_db)):
    """Offer one act one slot, without waiting for them to raise a hand.

    2026-11-21, the last Phase 4 piece and the thing a hand-booking venue
    does most: *"I want this band on December 1, second slot"*. It is
    `pick` then `finalize` for exactly one act, so the offer it sends is
    the same offer Finalize sends -- same expiry, same Accept and Decline
    links, same rotation on a decline.

    `slot_id` is required and never inferred. `pick` resolves an omitted
    slot when exactly one matches, which is a convenience on a decision
    the venue has already made; here the whole gesture IS the slot, and
    guessing it would book an act into a set the venue did not choose.

    Gated, and the gate matters more here than on `post_nudge`: an
    accepted invite is a booking the venue is charged for, which is
    `post_finalize`'s own obligation.
    """
    check_venue_access(db, venue_id, user.id)

    from backend.services.venue_suspension import block_if_suspended
    block_if_suspended(db, venue_id, action="invite an act to a date")

    try:
        gig_id = int(data.get("gig_id"))
        artist_id = int(data.get("artist_id"))
        slot_id = int(data.get("slot_id"))
    except (TypeError, ValueError):
        raise HTTPException(
            400, "gig_id, artist_id and slot_id are required.")
    try:
        out = vl.invite_to_slot(db, venue_id, gig_id, artist_id, slot_id)
    except vl.LineupError as e:
        # No rollback: `invite_to_slot` commits as it goes and undoes its
        # own row on failure, so there is nothing of ours left open -- and
        # a rollback here could undo that undo.
        raise _unwrap(e)
    return out


@router.post("/api/venues/{venue_id}/lineup/ask-dates")
def post_ask_dates(venue_id: int, data: dict, user=Depends(get_current_user),
                   db=Depends(get_db)):
    """Ask the roster about several nights, one email each.

    2026-11-22, the owner, on a night nobody had been asked about: *"this
    is where we need ability to send this out, or choose multiple new gigs
    to send out?"*

    `post_nudge` says it is deliberately NOT a batch, and the reasoning
    there was about reaching STRANGERS -- which is the blast's job and is
    switched off at a hand-booking venue. This reaches the venue's own
    approved roster, the set every gesture in this module is already
    scoped to, so that objection does not apply.

    What the volume forces is the shape: ONE email per artist listing the
    dates it could play, not one per (artist, night). Thirty acts across
    ten nights would otherwise be three hundred emails.

    Gated like `post_nudge`, and for the same reason: asking acts to hold
    nights this venue cannot finalize is worse than saying nothing.
    """
    check_venue_access(db, venue_id, user.id)

    from backend.services.venue_suspension import block_if_suspended
    block_if_suspended(db, venue_id, action="ask artists about dates")

    gig_ids = (data or {}).get("gig_ids")
    if not isinstance(gig_ids, list):
        raise HTTPException(400, "gig_ids must be a list of gig ids.")
    # 2026-11-23: optional, and absent means "everyone awaiting", which is
    # what every existing caller sends. Present means the venue ticked a
    # subset in the Publish All dialog.
    artist_ids = (data or {}).get("artist_ids")
    if artist_ids is not None and not isinstance(artist_ids, list):
        raise HTTPException(400, "artist_ids must be a list of artist ids.")
    try:
        rep = vl.ask_dates(db, venue_id, gig_ids, artist_ids=artist_ids)
    except vl.LineupError as e:
        # No rollback: `ask_dates` commits each claim as it goes and
        # releases its own on a failed send, so there is nothing of ours
        # left open -- and a rollback here could undo those releases.
        raise _unwrap(e)
    return rep
