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
from backend.utils import check_venue_access, get_venue_timezone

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

@router.get("/api/rate-card/options")
def get_rate_card_options(user=Depends(get_current_user)):
    """The lineups and act types a rate card is made of, with no venue.

    Added 2026-11-20 for the venue-CREATION form, which needs these
    before a venue row exists. The owner: *"I thought on creation we
    capture all that, including the new pay fields for solo, duo,
    etc."* -- it did not, and the fields had to come from somewhere.

    Server-supplied rather than typed into the modal, because CLAUDE.md
    is explicit that these lists live in `services/gig_pay.py` and
    `gf-taxonomy.js` and nowhere else -- and `gf-taxonomy.js` carries
    only Styles and Repertoire, so a hand-written copy in the creation
    form would be a third home for them. The venue EDIT page already
    takes them from the server the same way (`lineups` / `artist_types`
    on the rate-card GET); this is that, minus the venue.
    """
    return {
        "lineups": list(gp.LINEUPS),
        "artist_types": list(gp.ARTIST_TYPES),
        "multi_lineup_type": gp.MULTI_LINEUP_TYPE,
        "single_types": [at for at in gp.ARTIST_TYPES
                         if at != gp.MULTI_LINEUP_TYPE],
    }


@router.get("/api/venues/{venue_id}/rate-card")
def get_rate_card(venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """The venue's standing fees. Shape mirrors what the form renders."""
    check_venue_access(db, venue_id, user.id)
    # `include_disabled`: the form must show a venue the figures it
    # stored even while the card is switched off -- that is the point of
    # "the values can be stored but we don't use them". Every other
    # consumer gets the gated default.
    card = gp.rate_card(db, venue_id, include_disabled=True)
    enabled = gp.rate_card_enabled(db, venue_id)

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
        # The SWITCH, not "are there any values". Those were the same
        # thing until 2026-11-20, which is why unchecking the box could
        # not be saved while the cells held figures: the save wrote the
        # cells, `bool(card)` came back true, and the box re-checked
        # itself on reload.
        "configured": enabled,
        "has_values": bool(card),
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

    # 2026-11-20: the switch is its own state now.
    #
    # When it is OFF the cells are deliberately NOT written: the venue
    # keeps whatever it priced and nothing uses it
    # (`rate_card()` returns {} while disabled). Writing them would be
    # harmless, but the form hides the inputs when unchecked, so what
    # arrives is blank -- and a blank cell DELETES a fee. That is exactly
    # the trap the owner hit from the other side: the only way to turn
    # the card off used to be to erase every figure first.
    _enabled = data.get("enabled")
    if _enabled is None:
        # An older client that does not send the flag. Its intent is
        # "save these cells", so the card stays on -- which is what
        # saving cells has always meant.
        _enabled = True
    _enabled = str(_enabled).strip().lower() not in ("0", "false", "no", "")

    gp.set_rate_card_enabled(db, venue_id, _enabled)
    if _enabled:
        gp.set_rate_card(db, venue_id, cells)
    # Apply it to the gigs that can still safely move: open, future, and with
    # no artist on any slot. A venue setting a rate card means it for the
    # board it already has up, not only for gigs it posts next — see
    # `apply_card_to_open_gigs` for exactly what is excluded and why.
    # Nothing to apply while the card is off -- and `ladder_for_new_gig`
    # would return {} anyway, so this is the honest version of the same
    # answer rather than a second rule.
    applied = gp.apply_card_to_open_gigs(db, venue_id) if _enabled else 0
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
    # 2026-11-20 draft sweep: the lineup menu for a gig the artist cannot book.
    from backend.services.gig_visibility import block_if_draft
    block_if_draft(db, gig_id, audience="artist")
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

def _payout_hour(db):
    """The hour the payout sweep charges the card, in the venue's own clock.

    Read from the same `platform_settings` keys the scheduler reads rather
    than calling `payout_scheduler.get_payout_time()`, which opens its own
    raw connection; this request already has a session. The 17 default
    matches it, so the two cannot disagree about the ordinary case.
    """
    try:
        rows = db.execute(
            text("""SELECT setting_key, setting_value FROM platform_settings
                     WHERE setting_key IN ('payment_processing_hour',
                                           'payout_time')""")
        ).mappings().all()
        vals = {r["setting_key"]: r["setting_value"] for r in rows}
        if vals.get("payment_processing_hour"):
            return int(vals["payment_processing_hour"]), 0
        if vals.get("payout_time"):
            parts = str(vals["payout_time"]).strip().split(":")
            return int(parts[0]), int(parts[1])
    except Exception:
        pass
    return 17, 0


def _window_text(db, venue_id, scheduled_process_at, gig_date):
    """When this correction stops being possible, in the venue's own clock.

    The venue put it as "before 5pm the next day", and that is exactly
    right: the sweep charges the card at `payment_processing_hour`
    venue-local the day after the gig, and the charge leaving 'scheduled'
    is the thing that closes the endpoint. So the GATE stays money-state
    (see `relineup_slot` for why a deadline in hours would be wrong) while
    the UI can still name the deadline, which is what the manager counting
    the till actually needs to know.

    Prefers the parent charge's own `scheduled_process_at` -- the real
    instant the sweep will act on, already adjusted for whatever that
    booking stored -- and only computes the day-after figure when no charge
    row exists yet.
    """
    from datetime import datetime, timedelta, timezone as _tz
    try:
        tz = get_venue_timezone(db, venue_id)
    except Exception:
        return None, ""

    dt = None
    if scheduled_process_at:
        raw = scheduled_process_at
        if isinstance(raw, str):
            try:
                dt = datetime.fromisoformat(raw.replace("Z", "").strip())
            except ValueError:
                dt = None
        else:
            dt = raw
        # Stored naive-UTC by convention (see utils.venue_local_to_utc_naive),
        # so it has to be stamped UTC before it can be read in venue time --
        # treating it as local would move the deadline by the offset.
        if dt is not None:
            dt = dt.replace(tzinfo=_tz.utc).astimezone(tz)

    if dt is None and gig_date:
        hour, minute = _payout_hour(db)
        try:
            y, m, d = (int(x) for x in str(gig_date)[:10].split("-"))
            dt = (datetime(y, m, d, hour, minute, tzinfo=tz)
                  + timedelta(days=1))
        except (TypeError, ValueError):
            return None, ""

    if dt is None:
        return None, ""
    # %-I is glibc; the droplet is Linux, and the tests pin the shape.
    return dt.isoformat(), dt.strftime("%-I:%M %p %a, %b %-d")


def _stored_pay_cents(slot_row):
    """A slot's own `pay`, in cents, or None when it carries none."""
    raw = (slot_row or {}).get("pay")
    if raw is None:
        return None
    try:
        return int(round(float(raw) * 100))
    except (TypeError, ValueError):
        return None


@router.get("/api/gigs/{gig_id}/slots/{slot_id}/relineup-options")
def relineup_options(gig_id: int, slot_id: int,
                     user=Depends(get_current_user), db=Depends(get_db)):
    """What the venue may correct this slot to, and what each one pays.

    Venue-facing, and deliberately NOT `/lineup-choices`: that one resolves
    against the signed-in artist's own `band_formats` and checks the caller
    owns that artist, so a venue calling it for its booked act gets a 403.
    The question here is a different one anyway -- not "what may this act
    book" but "what turned up, and what does the gig pay for it".

    Offers all four lineups, because the act that walked in is a fact and
    not a menu: a duo can turn up on a gig that only advertised Trio and
    Full Band, and the manager still has to be able to say so. `priced`
    marks the rungs the gig actually set, so the UI can say that an
    unpriced one pays the gig's base figure rather than a fee somebody
    chose -- it is a real figure either way, and picking it moves the money
    (which it did not before 2026-11-17; see `gig_pay.complete_ladder`).

    Every figure here comes from `settled_pay_cents`, the same call the
    POST writes, so what the venue is shown is what the artist is paid --
    including an approved preferred-artist override, which is a floor the
    venue has already promised that act.
    """
    gig = db.execute(
        text("""SELECT g.id, g.venue_id, g.date, g.pay, g.band_formats,
                       g.artist_type, g.pay_solo, g.pay_duo, g.pay_trio,
                       g.pay_full_band
                  FROM gigs g WHERE g.id = :gid"""),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, gig["venue_id"], user.id)

    # No join to `artists` here, deliberately. `SLOT_PRICING_SELECT` is a
    # list of UNQUALIFIED column names -- `artist_type, band_formats, pay,
    # pay_solo, ...` -- and `artists` carries a `band_formats` of its own, so
    # joining it makes the select ambiguous and SQLite refuses the whole
    # query. The artist's name is one more cheap lookup.
    slot = db.execute(
        text(f"""SELECT gs.id, gs.slot_number, gs.artist_id, gs.booked_lineup,
                        gs.status, gs.deal_type, {gp.SLOT_PRICING_SELECT}
                   FROM gig_slots gs
                  WHERE gs.id = :sid AND gs.gig_id = :gid"""),
        {"sid": slot_id, "gid": gig_id}
    ).mappings().first()
    if not slot:
        raise HTTPException(404, "Slot not found")

    gig_d, slot_d = dict(gig), dict(slot)
    slot_d["artist_name"] = db.execute(
        text("SELECT name FROM artists WHERE id = :aid"),
        {"aid": slot_d.get("artist_id")}
    ).scalar() if slot_d.get("artist_id") else None

    parent = db.execute(
        text("""SELECT status, scheduled_process_at FROM transactions
                 WHERE gig_id = :gid AND transaction_type = 'venue_charge'
                   AND status NOT IN ('payment_cancelled')
                 ORDER BY id DESC LIMIT 1"""),
        {"gid": gig_id}
    ).mappings().first()
    parent_status = parent["status"] if parent else None

    # The same money-state test `relineup_slot` enforces, so the button and
    # the endpoint cannot disagree about whether the window is open. Kept as
    # one expression in one module for that reason.
    editable, blocked = True, None
    if not slot_d.get("artist_id"):
        editable, blocked = False, "Nothing is booked on this slot."
    elif parent_status is not None and parent_status not in (
            "scheduled", "test", "free_trial"):
        editable = False
        blocked = (f"The venue charge has already moved past 'scheduled' "
                   f"(currently '{parent_status}') — contact admin to revise "
                   f"this booking.")

    ladder = gp.ladder_for(gig_d, slot_d)
    _vid, _aid = gig["venue_id"], slot_d.get("artist_id")
    _current = _stored_pay_cents(slot_d)
    if _current is None:
        _current = gp.settled_pay_cents(
            db, gig_d, slot_d.get("booked_lineup"), slot_row=slot_d,
            venue_id=_vid, artist_id=_aid)
    closes_at, closes_at_text = _window_text(
        db, gig["venue_id"],
        parent["scheduled_process_at"] if parent else None, gig["date"])

    return {
        "slot_number": slot_d.get("slot_number"),
        "artist_name": slot_d.get("artist_name") or "",
        "booked_lineup": slot_d.get("booked_lineup") or None,
        # The slot's OWN stored figure, not a re-resolution of it: this is
        # the "from" side of the delta, and what the artist is owed right
        # now is what the row says, whatever put it there (a rung, an
        # override, or an earlier correction). Re-resolving it would let
        # the dialog claim a change it is not making.
        "current_pay_cents": _current,
        # A gig that prices every lineup the same has nothing to correct
        # here -- the figure does not move -- so the UI can stay away
        # rather than offering a control that changes only a label.
        "has_ladder": gp.has_ladder(gig_d, slot_d),
        "choices": [
            {"lineup": l,
             "pay_cents": gp.settled_pay_cents(db, gig_d, l, slot_row=slot_d,
                                               venue_id=_vid, artist_id=_aid),
             "priced": l in ladder}
            for l in gp.LINEUPS
        ],
        "editable": editable,
        "blocked_reason": blocked,
        "closes_at": closes_at,
        "closes_at_text": closes_at_text,
    }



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

    # `settled_pay_cents`, not `base_pay_cents`: the figure this writes is
    # what an artist is PAID, and an approved preferred-artist override is
    # a floor the venue already promised them. Writing the bare rung here
    # meant a correction -- even re-filing the lineup already on the row --
    # silently cut an overridden artist back to the gig's rate. Booking
    # MAXes the override over the rung (gigs.py:6012-6052) and so must the
    # correction, or the two disagree about the same booking.
    new_cents = gp.settled_pay_cents(db, dict(gig), lineup,
                                     slot_row=dict(slot), venue_id=venue_id,
                                     artist_id=slot["artist_id"])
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

    # Tell the artist. Their pay just moved without their involvement --
    # they agreed to $400 as a full band and this can settle them at $200 --
    # and until this endpoint had a UI nobody could reach it, so no artist
    # was ever affected and the silence cost nothing. A button changes that
    # on the first use, which is why the dispatch lands with the button.
    #
    # Reuses the gig-edited pair rather than a new template: both already
    # read the slot's `booked_lineup` and `pay` off the row this function
    # just wrote (email_dispatch.py:1145), so the mail states the corrected
    # lineup and the corrected figure with nothing further to keep in sync.
    # door_settle.py mails both sides for the same reason -- a post-show
    # figure that changes what somebody is paid is not a silent edit.
    #
    # Only when something actually moved: re-filing the lineup already on
    # the row is a no-op the venue should not have to explain to the artist.
    if gp.canonical_lineup(old_lineup) != lineup:
        try:
            from backend.services.notification_service import notify_gig_edited
            from backend.services.email_dispatch import send_gig_edited_emails
            _v = db.execute(
                text("""SELECT v.venue_name, g.date FROM gigs g
                         JOIN venues v ON v.id = g.venue_id
                        WHERE g.id = :gid"""),
                {"gid": gig_id}
            ).mappings().first()
            if _v:
                notify_gig_edited(db, gig_id, venue_id, _v["venue_name"],
                                  str(_v["date"]))
                send_gig_edited_emails(db, gig_id)
        except Exception as err:
            # Best-effort, exactly as door_settle treats its summary mail:
            # the correction is committed and the books are right, and a
            # mail failure must not hand the venue a 500 that invites a
            # second attempt against an already-corrected slot.
            logger.warning("[RELINEUP] gig %s notify failed: %s", gig_id, err)

    return {"ok": True, "lineup": lineup, "pay_cents": new_cents,
            "previous_lineup": old_lineup}
