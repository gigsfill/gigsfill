"""The venue's rate card, and correcting a lineup after the show.

2026-11-15. See backend/services/gig_pay.py for why this exists and why a
posted gig carries its own copy of the ladder rather than resolving against
the card live.

Endpoints:
    GET  /api/venues/{venue_id}/rate-card      -> the nine cells
    PUT  /api/venues/{venue_id}/rate-card      -> replace them
    GET  /api/gigs/{gig_id}/lineup-choices     -> what THIS artist may pick
    POST /api/gigs/{gig_id}/slots/{slot_id}/relineup
                                               -> venue corrects what showed up
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text

from backend.db import get_db
from backend.routes.auth import get_current_user
from backend.services import gig_pay as gp
from backend.utils import check_venue_access

logger = logging.getLogger("gigsfill.lineup_fees")
router = APIRouter()


def _cents(raw):
    """Dollars (or cents) from a form field -> int cents, or None.

    Blank means "not offering this lineup", which is a real answer and must
    not collapse to 0 — a $0 gig is a different thing, and the platform fee
    floor already treats it as one.
    """
    if raw is None:
        return None
    s = str(raw).strip().replace("$", "").replace(",", "")
    if s == "":
        return None
    try:
        return int(round(float(s) * 100))
    except (TypeError, ValueError):
        return None


# ── the venue's rate card ─────────────────────────────────────────────────

@router.get("/api/venues/{venue_id}/rate-card")
def get_rate_card(venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """The venue's standing fees. Shape mirrors what the form renders."""
    check_venue_access(db, venue_id, user.id)
    card = gp.rate_card(db, venue_id)

    # Blank cells come back blank -- no prefilling from `default_pay_dollars`.
    # Blank MEANS "use Default Pay" now, so seeding every cell with that same
    # figure would say nothing while looking like a decision, and the first
    # blur would write nine identical fees nobody asked for. The form's own
    # hint carries the fallback rule instead.
    live = card.get(gp.MULTI_LINEUP_TYPE) or {}
    return {
        "lineups": list(gp.LINEUPS),
        "artist_types": list(gp.ARTIST_TYPES),
        "multi_lineup_type": gp.MULTI_LINEUP_TYPE,
        "live_band": {l: live.get(l) for l in gp.LINEUPS},
        "single": {at: (card.get(at) or {}).get(None)
                   for at in gp.ARTIST_TYPES if at != gp.MULTI_LINEUP_TYPE},
        "default_pay_cents": gp.default_pay_cents(db, venue_id),
        "configured": bool(card),
        # How many open gigs are not yet using these fees. A card saved
        # before the apply-on-save existed stored its nine fees and reached
        # none of the venue's gigs, with nothing on screen to say so --
        # Wolfe Canyon sat like that for hours looking "broken" beside a
        # venue that worked. Counted by the same function that does the
        # applying, in dry-run, so the number and the button cannot drift.
        "unapplied_gigs": gp.apply_card_to_open_gigs(db, venue_id,
                                                     dry_run=True),
    }


@router.put("/api/venues/{venue_id}/rate-card")
def put_rate_card(venue_id: int, data: dict,
                  user=Depends(get_current_user), db=Depends(get_db)):
    """Replace the rate card.

    A cell left blank is removed, so clearing a lineup's price really does
    stop it being offered on future gigs rather than leaving a stale figure
    behind that no longer shows in the form.

    This never touches an existing gig. Gigs snapshot the card at creation
    precisely so that editing it here cannot re-price anything already
    published — see the gig_pay module docstring.
    """
    check_venue_access(db, venue_id, user.id)

    cells = []
    live = data.get("live_band") or {}
    for lineup in gp.LINEUPS:
        c = _cents(live.get(lineup))
        if c is not None:
            cells.append((gp.MULTI_LINEUP_TYPE, lineup, c))

    single = data.get("single") or {}
    for at in gp.ARTIST_TYPES:
        if at == gp.MULTI_LINEUP_TYPE:
            continue
        c = _cents(single.get(at))
        if c is not None:
            cells.append((at, None, c))

    gp.set_rate_card(db, venue_id, cells)
    # Apply it to the gigs that can still safely move: open, future, and with
    # no artist on any slot. A venue setting a rate card means it for the
    # board it already has up, not only for gigs it posts next — see
    # `apply_card_to_open_gigs` for exactly what is excluded and why.
    applied = gp.apply_card_to_open_gigs(db, venue_id)
    db.commit()
    logger.info("[RATE CARD] venue %s saved %d cells, applied to %d open gigs",
                venue_id, len(cells), applied)
    return {"ok": True, "cells": len(cells), "applied": applied}


# ── what an artist may pick on a given gig ────────────────────────────────

@router.get("/api/gigs/{gig_id}/lineup-choices")
def lineup_choices(gig_id: int, request: Request,
                   user=Depends(get_current_user), db=Depends(get_db)):
    """The lineups this artist may book, with the fee each one locks in.

    The booking UI calls this to decide whether to ask at all: one choice
    means auto-select and stay one-click, which is the common case (every
    full-band-only and solo-only act). Returns `ask: false` then.
    """
    slot_id = request.query_params.get("slot_id")
    artist_id = request.query_params.get("artist_id")

    gig = db.execute(
        text("""SELECT id, pay, band_formats, artist_type,
                       pay_solo, pay_duo, pay_trio, pay_full_band
                  FROM gigs WHERE id = :gid"""),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")

    if artist_id:
        artist = db.execute(
            text("""SELECT a.id, a.band_formats FROM artists a
                     WHERE a.id = :aid AND a.deleted_at IS NULL
                       AND (a.user_id = :uid OR EXISTS (
                             SELECT 1 FROM entity_users eu
                              WHERE eu.entity_type = 'artist'
                                AND eu.entity_id = a.id AND eu.user_id = :uid))"""),
            {"aid": int(artist_id), "uid": user.id}
        ).mappings().first()
    else:
        artist = db.execute(
            text("""SELECT id, band_formats FROM artists
                     WHERE user_id = :uid AND deleted_at IS NULL LIMIT 1"""),
            {"uid": user.id}
        ).mappings().first()
    if not artist:
        raise HTTPException(403, "No artist profile found")

    slot = None
    if slot_id:
        slot = db.execute(
            # gp.SLOT_PRICING_SELECT, not `id, pay, band_formats`: this
            # row has to be able to say that it is a DJ slot and that it
            # prices itself, or the booking menu quotes the gig's ladder
            # back at it.
            text(f"""SELECT id, {gp.SLOT_PRICING_SELECT} FROM gig_slots
                      WHERE id = :sid AND gig_id = :gid"""),
            {"sid": int(slot_id), "gid": gig_id}
        ).mappings().first()

    gig_d = dict(gig)
    slot_d = dict(slot) if slot else None
    choices = gp.choices_for_artist(gig_d, dict(artist), slot_row=slot_d)
    best, best_cents = gp.best_for(gig_d, dict(artist), slot_row=slot_d)

    # slot_d, not just the gig: a DJ slot on a mixed night must answer
    # "no lineup to pick" even though the gig around it has a ladder.
    _has_ladder = gp.has_ladder(gig_d, slot_d)
    return {
        "has_ladder": _has_ladder,
        # Only ask when the answer changes the money. A flat gig open to all
        # four lineups gives four choices at one price, and prompting there
        # would put a dialog in front of every ordinary booking to collect an
        # answer nothing uses. `has_ladder` is the whole reason to ask.
        "ask": _has_ladder and len(choices) > 1,
        "choices": [
            {"lineup": l,
             "pay_cents": gp.base_pay_cents(gig_d, l, slot_row=slot_d)}
            for l in choices
        ],
        "recommended": best,
        "recommended_pay_cents": best_cents,
    }


# ── the venue's post-show correction ──────────────────────────────────────

@router.post("/api/gigs/{gig_id}/slots/{slot_id}/relineup")
def relineup_slot(gig_id: int, slot_id: int, data: dict,
                  user=Depends(get_current_user), db=Depends(get_db)):
    """A full band was booked and a duo turned up — correct the pay.

    Where a venue uses contracts the booked lineup is a term of the
    agreement and under-delivering is a breach. Where it does not, this is
    the only control, and the manager on the night is the one who sees it.

    Deliberately the same shape as `door_settle.py`: both are a venue filing
    a post-show figure that has to reach the payout before it fires. In
    particular the gate is **money-state, not time-state** — the parent
    venue_charge must still be 'scheduled'. That stays correct whether the
    charge runs early or late, which a deadline in hours would not.
    """
    venue_id = db.execute(
        text("SELECT venue_id FROM gigs WHERE id = :gid"), {"gid": gig_id}
    ).scalar()
    if not venue_id:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, venue_id, user.id)

    lineup = gp.canonical_lineup(data.get("lineup"))
    if not lineup:
        raise HTTPException(400, f"lineup must be one of {', '.join(gp.LINEUPS)}")

    slot = db.execute(
        text(f"""SELECT gs.id, gs.artist_id, gs.booked_lineup, gs.status,
                        {gp.SLOT_PRICING_SELECT}
                   FROM gig_slots gs WHERE gs.id = :sid AND gs.gig_id = :gid"""),
        {"sid": slot_id, "gid": gig_id}
    ).mappings().first()
    if not slot:
        raise HTTPException(404, "Slot not found")
    if not slot["artist_id"]:
        raise HTTPException(400, "Nothing booked on this slot")

    gig = db.execute(
        text("""SELECT id, pay, band_formats, artist_type,
                       pay_solo, pay_duo, pay_trio, pay_full_band
                  FROM gigs WHERE id = :gid"""),
        {"gid": gig_id}
    ).mappings().first()

    # Money-state gate, mirroring door_settle.py. Past 'scheduled' the
    # charge has moved and rebalancing would corrupt the books.
    parent = db.execute(
        text("""SELECT status FROM transactions
                 WHERE gig_id = :gid AND transaction_type = 'venue_charge'
                   AND status NOT IN ('payment_cancelled')
                 ORDER BY id DESC LIMIT 1"""),
        {"gid": gig_id}
    ).scalar()
    if parent is not None and parent not in ("scheduled", "test", "free_trial"):
        raise HTTPException(
            400,
            f"The venue charge has moved past 'scheduled' (currently "
            f"'{parent}') — contact admin to revise this booking."
        )

    new_cents = gp.base_pay_cents(dict(gig), lineup, slot_row=dict(slot))
    old_lineup = slot["booked_lineup"]

    db.execute(
        text("""UPDATE gig_slots
                   SET booked_lineup = :lu, pay = :dollars
                 WHERE id = :sid"""),
        {"lu": lineup, "dollars": new_cents / 100.0, "sid": slot_id}
    )

    # Only amount_cents, plus an audit note. Writing artist_payout_cents or
    # venue_charge_cents directly here is the documented bug in
    # door_settle.py:127 — it left the artist on the full gross with no
    # platform fee taken and the parent stuck at the booking amount.
    # _recompute_gig_fees re-derives all of it.
    _note = (f"lineup corrected {old_lineup or 'unset'} -> {lineup} "
             f"by user {user.id}")
    db.execute(
        text("""UPDATE transactions
                   SET amount_cents = :amt,
                       notes = COALESCE(notes || ' | ', '') || :note
                 WHERE gig_id = :gid AND artist_id = :aid
                   AND transaction_type = 'artist_payout'
                   AND status NOT IN ('payment_cancelled')"""),
        {"amt": new_cents, "note": _note, "gid": gig_id,
         "aid": slot["artist_id"]}
    )

    try:
        from backend.routes.gigs import _recompute_gig_fees
        _recompute_gig_fees(db, gig_id)
    except Exception as err:
        logger.warning("[RELINEUP] fee recompute failed for gig %s: %s",
                       gig_id, err)

    db.commit()
    logger.info("[RELINEUP] gig %s slot %s: %s", gig_id, slot_id, _note)
    return {"ok": True, "lineup": lineup, "pay_cents": new_cents,
            "previous_lineup": old_lineup}
