"""
GET /api/gigs/{gig_id}/modal-data?viewer_type=artist&viewer_id=3
GET /api/gigs/{gig_id}/modal-data?viewer_type=venue&viewer_id=1

Returns everything needed to render the unified gig modal in a single call.
No more N+1 fetches from the frontend.
"""
import logging
from datetime import datetime, timedelta, timezone
from backend.utils import utcnow_naive
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text

from backend.routes.auth import get_current_user
from backend.db import get_db
from backend.services.email_dispatch import format_pay_summary_with_sign, slot_has_door_terms
from backend.services import platform_fees as _pf

logger = logging.getLogger("gigsfill.gig_modal")
router = APIRouter(tags=["gig_modal"])


def _fmt_time(t):
    """Convert HH:MM to 12-hour display string."""
    if not t:
        return ""
    try:
        h, m = str(t)[:5].split(":")
        h, m = int(h), int(m)
        suffix = "AM" if h < 12 else "PM"
        h = h % 12 or 12
        return f"{h}:{m:02d} {suffix}"
    except Exception:
        return str(t)


def _slot_status_for_viewer(slot, viewer_type, viewer_id, contract_rows,
                             preferred_status, is_banned, freq_check,
                             waitlist_status, gig_is_blast_open, gig_freq_exempt,
                             has_active_waitlist, my_slots,
                             viewer_artist_row=None):
    """
    Compute the viewer's relationship to a single slot.
    Returns a dict with everything the modal row needs.
    """
    sid = slot["id"]
    s_status = slot["status"]       # open | booked | pending_contract | awaiting_venue_contract | pending_venue_approval
    s_artist = slot.get("artist_id")
    is_my_slot = (viewer_type == "artist" and s_artist and int(s_artist) == int(viewer_id))
    is_my_venue = (viewer_type == "venue")

    # Contract info for this slot
    contract = next((c for c in contract_rows if c.get("slot_id") == sid or
                     (not c.get("slot_id") and s_artist and c.get("artist_id") == s_artist)), None)
    if not contract:
        # Fall back to any contract for this gig+artist
        contract = next((c for c in contract_rows if s_artist and c.get("artist_id") == s_artist), None)

    contract_status = contract["status"] if contract else None
    contract_id     = contract["id"]     if contract else None
    contract_pdf    = contract.get("pdf_file_path") or contract.get("signed_pdf_path") if contract else None
    contract_type   = contract.get("contract_type") if contract else None
    hold_expires    = contract.get("hold_expires_at") if contract else None
    artist_sig_name = contract.get("artist_signature_name") if contract else None
    artist_sig_date = contract.get("artist_signature_date") if contract else None
    contract_body   = contract.get("rendered_body") or contract.get("contract_body", "") if contract else ""

    # Slot timing
    slotStarted = False
    slotEnded   = False

    # Determine viewer_relationship for this slot
    if is_my_slot or (is_my_venue and s_status in ("pending_contract", "awaiting_venue_contract", "booked", "pending_venue_approval")):
        if s_status == "booked":
            relationship = "mine_booked" if is_my_slot else "venue_booked"
        elif s_status == "pending_contract":
            relationship = "mine_pending_contract" if is_my_slot else "venue_pending_contract"
        elif s_status == "awaiting_venue_contract":
            # Bug fix (Jun 2026): `awaiting_venue_contract` can mean two
            # very different things depending on contract_type:
            #   - pdf_upload      → artist downloaded, signed, uploaded
            #     back; venue must now upload their countersigned PDF
            #     (the legacy "venue_awaiting_upload" UI).
            #   - auto_generated / custom_builder → artist clicked Sign
            #     on the digital contract; venue must COUNTERSIGN with
            #     ONE click (no PDF upload involved).
            # Routing both to venue_awaiting_upload caused the gig modal
            # to show "Upload Contract PDF" for digital contracts the
            # artist had already signed — confusing and wrong.
            if contract_type == "pdf_upload":
                relationship = "mine_awaiting_venue" if is_my_slot else "venue_awaiting_upload"
            else:
                # Digital flow — countersign UI lives inside the
                # venue_pending_contract branch (gig-modal.js renders
                # _countersignBlock when contract_status == 'artist_signed').
                relationship = "mine_awaiting_venue" if is_my_slot else "venue_pending_contract"
        elif s_status == "pending_venue_approval":
            relationship = "mine_pending_approval" if is_my_slot else "venue_pending_approval"
        else:
            relationship = "mine_open"
    elif s_status == "open":
        if viewer_type == "venue":
            relationship = "open"
        elif is_banned:
            relationship = "banned"
        elif preferred_status == "pending":
            relationship = "preferred_pending"
        elif preferred_status in ("revoked", "denied") and not gig_is_blast_open:
            relationship = "preferred_denied"
        elif preferred_status not in ("approved", None) and preferred_status is not None and preferred_status != "pending":
            relationship = "no_access"
        elif preferred_status is None and not gig_is_blast_open:
            # Audit fix (May 2026 part 10g): frequency_exempt was previously
            # part of this condition (`and not gig_freq_exempt`), which let
            # NON-PREFERRED artists book any frequency-exempt gig. But
            # frequency_exempt only waives the booking-FREQUENCY limit — it
            # must NOT bypass the preferred-status requirement. Only a valid
            # blast (gig_is_blast_open) opens a gig to non-preferred artists.
            relationship = "not_preferred"
        elif freq_check and freq_check.get("blocked") and not gig_is_blast_open and not gig_freq_exempt:
            relationship = "freq_blocked"
        else:
            # Type-match gate (Jun 2026): a Live Band artist viewing
            # a multi-slot gig that happens to contain a DJ slot must
            # NOT see that DJ slot as bookable. The reason the artist
            # can SEE the gig at all is that some OTHER slot matches
            # them — but this specific slot does not. Mirrors
            # _artist_matches_slot in services/gig_hold.py + the
            # frontend's _artistMatchesAnySlot. Without this, the
            # post-Open-to-All path (where the held gig becomes open
            # to all) would let any preferred Live Band artist click
            # Book on a DJ slot and only fail at the book endpoint.
            from backend.services.gig_hold import _artist_matches_slot as _ams
            if viewer_artist_row and not _ams(viewer_artist_row, slot):
                relationship = "wrong_type"
            else:
                relationship = "open_bookable"
    elif s_status in ("booked", "pending_contract", "awaiting_venue_contract"):
        relationship = "other_booked"
    elif s_status == "pending_venue_approval":
        relationship = "other_pending_approval"
    else:
        relationship = "open"

    # Already have a different slot on this gig
    already_have_slot = viewer_type == "artist" and any(
        ms.get("artist_id") and int(ms["artist_id"]) == int(viewer_id) and ms.get("id") != sid
        for ms in my_slots
    )
    if relationship == "open_bookable" and already_have_slot:
        relationship = "already_have_slot"

    return {
        "id":               sid,
        "slot_number":      slot.get("slot_number"),
        "start_time":       slot.get("start_time"),
        "end_time":         slot.get("end_time"),
        "start_time_fmt":   _fmt_time(slot.get("start_time")),
        "end_time_fmt":     _fmt_time(slot.get("end_time")),
        "pay":              slot.get("pay"),
        # The lineup this slot was booked as (2026-11-15). NULL on a flat
        # gig and on bookings that predate the ladder. Shown beside the pay
        # so a venue can see at a glance which rung each slot is on — and so
        # a manager who watched a duo arrive on a full-band booking knows
        # which slot to correct.
        "booked_lineup":    slot.get("booked_lineup"),
        # Door-deal fields surfaced so the modal can render "$X guarantee
        # + Y% of door" — without these the artist sees only the flat
        # guarantee on the booking-decision screen and misses the upside.
        "deal_type":        slot.get("deal_type"),
        "door_pct":         slot.get("door_pct"),
        "guarantee_cents":  slot.get("guarantee_cents"),
        "apply_override":   int(slot.get("apply_override") or 0),
        "pay_summary":      format_pay_summary_with_sign(slot),
        "is_door_deal":     slot_has_door_terms(slot),
        "status":           s_status,
        "artist_id":        s_artist,
        "artist_name":      slot.get("artist_name"),
        "artist_type":      slot.get("artist_type"),
        # This slot's own accepted lineups (2026-11-16). The modal was
        # narrowing every slot's rungs by the GIG's `band_formats`, so a
        # mixed night showed the band's lineups on the DJ's slot.
        "band_formats":     slot.get("band_formats"),
        "relationship":     relationship,
        "is_my_slot":       is_my_slot,
        "contract_id":      contract_id,
        "contract_status":  contract_status,
        "contract_type":    contract_type,
        "contract_pdf_url": contract_pdf,
        "contract_body":    contract_body,
        "artist_sig_name":  artist_sig_name,
        "artist_sig_date":  artist_sig_date,
        "hold_expires_at":  hold_expires,
    }


@router.get("/api/gigs/{gig_id}/modal-data")
def get_gig_modal_data(
    gig_id: int,
    request: Request,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    """
    Single endpoint that returns everything needed to render the gig modal.
    viewer_type: 'artist' or 'venue'
    viewer_id:   artist_id or venue_id
    """
    viewer_type = request.query_params.get("viewer_type", "artist")
    viewer_id   = request.query_params.get("viewer_id")
    if not viewer_id:
        raise HTTPException(400, "viewer_id required")
    viewer_id = int(viewer_id)

    # 2026-11-20 draft sweep. ARTIST viewers only: the venue opens this
    # same endpoint for its own modal, and a draft is FOR the venue --
    # hiding it from them is the one thing this feature must not do.
    # `block_if_draft` already no-ops for a non-artist audience, so the
    # audience is passed through rather than branched on here.
    from backend.services.gig_visibility import block_if_draft
    block_if_draft(db, gig_id,
                   audience=("artist" if viewer_type == "artist" else "venue"))

    # ── Auth check ────────────────────────────────────────────────────────
    if viewer_type == "artist":
        ok = db.execute(text("""
            SELECT 1 FROM artists a
            WHERE a.id = :aid AND (a.user_id = :uid
              OR EXISTS (SELECT 1 FROM entity_users eu WHERE eu.entity_type='artist' AND eu.entity_id=a.id AND eu.user_id=:uid))
        """), {"aid": viewer_id, "uid": user.id}).first()
        if not ok:
            raise HTTPException(403, "Not your artist")
    else:
        ok = db.execute(text("""
            SELECT 1 FROM venues v
            WHERE v.id = :vid AND (v.user_id = :uid
              OR EXISTS (SELECT 1 FROM entity_users eu WHERE eu.entity_type='venue' AND eu.entity_id=v.id AND eu.user_id=:uid))
        """), {"vid": viewer_id, "uid": user.id}).first()
        if not ok:
            raise HTTPException(403, "Not your venue")
        # ...and the GIG has to be that venue's. 2026-11-20: it did not
        # have to be, and the two checks together are the whole gate --
        # owning *a* venue is not owning *this* gig.
        #
        # `viewer_type` is a query parameter, so before this an artist
        # who had also signed up a venue could read any gig by id with
        # `?viewer_type=venue&viewer_id=<their own venue>`: the private
        # `notes`, the pay ladder, the title and date of an UNPUBLISHED
        # night, for any venue on the platform. Gig ids are sequential
        # and signing up a venue is self-service, so that was every
        # venue's unannounced calendar, enumerable. The honest call
        # (`viewer_type=artist`) correctly 404s on a draft, which is
        # what made the venue branch the way around it.
        #
        # This also closes the same hole for PUBLISHED gigs, where it is
        # an older authorization gap that the draft work only made
        # easier to notice: `notes` is venue-private either way.
        owns_gig = db.execute(
            text("SELECT 1 FROM gigs WHERE id = :gid AND venue_id = :vid"),
            {"gid": gig_id, "vid": viewer_id}
        ).first()
        if not owns_gig:
            # 404, not 403: a venue has no business learning whether a
            # gig id exists at another venue.
            raise HTTPException(404, "Gig not found")

    # ── Load gig ──────────────────────────────────────────────────────────
    gig = db.execute(text("""
        SELECT g.id, g.date, g.start_time, g.end_time, g.pay, g.title, g.notes,
               -- Per-lineup pay ladder (2026-11-15), in cents. The venue sees
               -- every rung; an artist sees the one that applies to them.
               g.pay_solo, g.pay_duo, g.pay_trio, g.pay_full_band,
               g.status, g.artist_id, g.venue_id, g.artist_type, g.band_formats, g.styles,
               g.is_multi_slot, g.frequency_exempt,
               g.radius_blast_token, g.contract_hold_artist_id, g.contract_hold_expires_at,
               g.recurring_group_id, g.is_recurring,
               g.hold_status, g.hold_offer_window_hours,
               CASE WHEN g.radius_blast_token IS NOT NULL AND g.status='open' THEN 1 ELSE 0 END as is_blast_open,
               -- has_active_waitlist excludes hold-source rows (Jun 2026).
               -- The legacy gig_modal 'Booking Locked' UI keyed off this
               -- and was firing for held gigs incorrectly.
               CASE WHEN (
                 EXISTS (SELECT 1 FROM gig_waitlist wl WHERE wl.gig_id=g.id AND wl.offer_sent=1
                   AND (wl.offer_declined=0 OR wl.offer_declined IS NULL)
                   AND (wl.offer_expires_at IS NULL OR wl.offer_expires_at > datetime('now'))
                   AND (wl.source IS NULL OR wl.source = 'cancellation'))
                 OR EXISTS (SELECT 1 FROM waitlist_offered wo WHERE wo.gig_id=g.id AND wo.offer_expires_at > datetime('now'))
               ) THEN 1 ELSE 0 END as has_active_waitlist,
               v.venue_name, v.address_line_1, v.address_line_2, v.city, v.state,
               v.latitude as venue_lat, v.longitude as venue_lon,
               -- Resolved per gig; this modal is what a venue and an
               -- artist both read before committing to a date.
               CASE WHEN COALESCE(g.ovr_enabled, 0) = 1 THEN g.ovr_has_stage ELSE v.has_stage END AS has_stage,
               CASE WHEN COALESCE(g.ovr_enabled, 0) = 1 THEN g.ovr_stage_width_ft ELSE v.stage_width_ft END AS stage_width_ft,
               CASE WHEN COALESCE(g.ovr_enabled, 0) = 1 THEN g.ovr_stage_depth_ft ELSE v.stage_depth_ft END AS stage_depth_ft,
               CASE WHEN COALESCE(g.ovr_enabled, 0) = 1 THEN g.ovr_setup_location_description ELSE v.setup_location_description END AS setup_location_description,
               CASE WHEN COALESCE(g.ovr_enabled, 0) = 1 THEN g.ovr_has_sound_equipment ELSE v.has_sound_equipment END AS has_sound_equipment,
               CASE WHEN COALESCE(g.ovr_enabled, 0) = 1 THEN g.ovr_sound_equipment_description ELSE v.sound_equipment_description END AS sound_equipment_description,
               CASE WHEN COALESCE(g.ovr_enabled, 0) = 1 THEN g.ovr_has_sound_engineer ELSE v.has_sound_engineer END AS has_sound_engineer,
               CASE WHEN COALESCE(g.ovr_enabled, 0) = 1 THEN g.ovr_sound_engineer_details ELSE v.sound_engineer_details END AS sound_engineer_details,
               CASE WHEN COALESCE(g.ovr_enabled, 0) = 1 THEN g.ovr_has_lighting ELSE v.has_lighting END AS has_lighting,
               CASE WHEN COALESCE(g.ovr_enabled, 0) = 1 THEN g.ovr_lighting_description ELSE v.lighting_description END AS lighting_description,
               CASE WHEN COALESCE(g.ovr_enabled, 0) = 1 THEN g.ovr_load_in_out_details ELSE v.load_in_out_details END AS load_in_out_details,
               CASE WHEN COALESCE(g.ovr_enabled, 0) = 1 THEN g.ovr_arrival_time_type ELSE v.arrival_time_type END AS arrival_time_type,
               CASE WHEN COALESCE(g.ovr_enabled, 0) = 1 THEN g.ovr_arrival_no_earlier_than_hour ELSE v.arrival_no_earlier_than_hour END AS arrival_no_earlier_than_hour,
               CASE WHEN COALESCE(g.ovr_enabled, 0) = 1 THEN g.ovr_arrival_no_earlier_than_period ELSE v.arrival_no_earlier_than_period END AS arrival_no_earlier_than_period,
               CASE WHEN COALESCE(g.ovr_enabled, 0) = 1 THEN g.ovr_bar_tab_details ELSE v.bar_tab_details END AS bar_tab_details,
               CASE WHEN COALESCE(g.ovr_enabled, 0) = 1 THEN g.ovr_food_tab_details ELSE v.food_tab_details END AS food_tab_details,
               COALESCE(v.absorbs_artist_fee, 0) as venue_absorbs_artist_fee,
               a.name as artist_name
        FROM gigs g
        JOIN venues v ON v.id = g.venue_id
        LEFT JOIN artists a ON a.id = g.artist_id
        WHERE g.id = :gid
    """), {"gid": gig_id}).mappings().first()

    if not gig:
        raise HTTPException(404, "Gig not found")
    gig = dict(gig)

    # ── Load slots ────────────────────────────────────────────────────────
    # Door-deal columns included so the gig modal can render the same
    # "$X guarantee + Y% of door" terms an artist sees in the booking email
    # / contract / dashboard. Enriched with pay_summary below.
    slot_rows = db.execute(text("""
        SELECT gs.id, gs.slot_number, gs.start_time, gs.end_time, gs.pay,
               gs.booked_lineup, gs.pay_solo, gs.pay_duo, gs.pay_trio, gs.pay_full_band,
               gs.status, gs.artist_id, gs.artist_type, gs.band_formats, gs.styles,
               gs.deal_type, gs.door_pct, gs.guarantee_cents,
               COALESCE(gs.apply_override, 0) as apply_override,
               gs.door_receipts_cents, gs.settled_pay_cents, gs.settled_at,
               a.name as artist_name
        FROM gig_slots gs
        LEFT JOIN artists a ON a.id = gs.artist_id
        WHERE gs.gig_id = :gid
        ORDER BY gs.slot_number ASC
    """), {"gid": gig_id}).mappings().all()
    slots = [dict(s) for s in slot_rows]

    # GO-LIVE FIX (May 15 2026): apply per-artist pay override on the slot's
    # `pay` value when the viewer is an artist who has an override at this
    # venue. Same logic the new-gig blast email uses (and that booking time
    # uses via _get_effective_pay). Without this the modal showed the raw
    # published pay (e.g. $10) while the email correctly showed the override
    # ($20) — confusing for the artist when deciding whether to book.
    if viewer_type == "artist" and viewer_id:
        try:
            _ov = db.execute(text(
                "SELECT pay_dollars_override, pay_cents_override "
                "FROM preferred_artists "
                "WHERE venue_id = :vid AND artist_id = :aid AND status = 'approved'"
            ), {"vid": gig["venue_id"], "aid": viewer_id}).mappings().first()
            if _ov and _ov.get("pay_dollars_override") is not None:
                _override_pay = float(_ov["pay_dollars_override"]) + float(_ov.get("pay_cents_override") or 0) / 100
                for _s in slots:
                    _is_door_slot = (_s.get("deal_type") or "flat").lower() == "door"
                    if _is_door_slot:
                        # Door slots only honor override when the venue
                        # checked 'Apply artist override' on the slot
                        # config UI (default OFF). When opted in, the
                        # override raises the guarantee floor; we surface
                        # it by bumping guarantee_cents in the response
                        # so formatPaySummary renders "$15 + 50% door".
                        if not int(_s.get("apply_override") or 0):
                            continue
                        _cur_gua_dollars = float(_s.get("guarantee_cents") or 0) / 100.0
                        if _override_pay > _cur_gua_dollars:
                            _s["guarantee_cents"] = int(round(_override_pay * 100))
                            _s["pay"] = _override_pay
                    else:
                        _slot_pay = float(_s.get("pay") or 0)
                        if _override_pay > _slot_pay:
                            _s["pay"] = _override_pay
        except Exception:
            # Non-fatal — fall back to published pay
            pass

    # ── Load contracts for this gig ───────────────────────────────────────
    contract_rows = db.execute(text("""
        SELECT gc.id, gc.artist_id, gc.contract_type, gc.status,
               gc.rendered_body,
               gc.artist_signature_name, gc.artist_signature_date,
               gc.hold_expires_at, gc.signed_pdf_path, gc.pdf_file_path
        FROM gig_contracts gc
        WHERE gc.gig_id = :gid
        ORDER BY gc.id DESC
    """), {"gid": gig_id}).mappings().all()
    contracts = [dict(c) for c in contract_rows]

    # ── Artist-specific checks ────────────────────────────────────────────
    preferred_status = None
    is_banned        = False
    freq_check       = None
    # freq_waiver: populated when the artist WOULD be frequency-blocked
    # at this venue but the venue's blast window (open_gig_36h /
    # open_gig_1w / frequency_exempt) is currently lifting that rule.
    # Surfaced in the artist gig modal as a soft notice so the artist
    # understands why this gig is bookable when nearby dates aren't.
    freq_waiver      = None
    waitlist_status  = {"on_waitlist": False, "position": None, "total": 0, "has_offer": False}
    # 2026-11-21 (Phase 1): the artist's OWN availability on this date, which
    # is a `source='availability'` row in `gig_waitlist` -- deliberately a
    # different thing from `waitlist_status` above, which is the
    # cancellation queue and carries offers, positions and a 24h clock that
    # availability has none of.
    #
    # The owner, reporting it: *"artist clicks 'I'm Available This Date',
    # and nothing happens... after artist clicks this, the gig bubble should
    # change colors for the artist so they know they responded."*
    #
    # The POST had worked every time. Three READS filtered the row back
    # out: `wl_row` below (`source IS NULL OR source = 'cancellation'`),
    # `GET /api/artists/{id}/waitlist` which feeds the bubble colour, and
    # the artist's My Waitlists list. So the artist clicked, the modal
    # re-opened unchanged, and the only honest reading of the screen was
    # that the click had done nothing. Same shape as the four silent no-ops
    # swept on 2026-11-21: the write lands and the read drops it.
    availability_status = {"declared": False, "declared_at": None,
                           "picked": False}
    # w9_info (2026-11-16): whether this venue requires a current W-9 and
    # whether this artist has one. The venue setting alone is shown to a
    # venue viewer; the artist's own standing is only filled in for the
    # artist whose modal this is. Before this the requirement was invisible
    # until the 403, so an artist could reach a signed contract preview
    # with no idea it would be refused.
    w9_info          = None
    artist_data      = None
    my_slots         = []
    venue_contract_required = False
    venue_contract_type     = None
    # hold_info defaulted here so the venue-viewer branch (which
    # never enters the artist block where the original definition
    # lived) still gets a value in the response. Without this,
    # rendering the venue's modal for a held gig raises
    # `UnboundLocalError: cannot access local variable 'hold_info'`
    # at the response-dict assembly (line ~772) and the modal fails
    # to load with a 500. Per audit Jun 2026. We also surface the
    # gig's hold_status to the venue so their modal can branch on
    # it (the hold-mgmt panel uses a separate endpoint for full
    # waitlist state, but is_held + hold_status here is enough for
    # quick frontend conditionals).
    hold_info = {
        "is_held": gig.get("hold_status") in ("active", "exhausted"),
        "hold_status": gig.get("hold_status"),
    }

    if viewer_type == "artist":
        # Artist info
        a_row = db.execute(text("""
            SELECT a.id, a.name, a.artist_type, a.band_formats, a.styles,
                   a.city, a.state, a.latitude, a.longitude
            FROM artists a WHERE a.id = :aid
        """), {"aid": viewer_id}).mappings().first()
        if a_row:
            artist_data = dict(a_row)

        # Ban check -- one gate; see services/venue_bans. A READ here, not
        # a block: this payload tells the modal what to draw, and the
        # enforcing gates live on the doors.
        from backend.services.venue_bans import is_banned as _is_banned
        is_banned = _is_banned(db, gig["venue_id"], viewer_id)

        # W-9 standing at this venue. Same helper the booking precheck and
        # the preferred-approved email read, so all three agree with the
        # enforcing gates in routes/gigs.py / services/gig_hold.py.
        try:
            from backend.routes.tax import w9_gate_state
            w9_info = w9_gate_state(db, gig["venue_id"], viewer_id)
        except Exception:
            w9_info = None

        # Preferred status
        if not is_banned:
            pref = db.execute(text(
                "SELECT status FROM preferred_artists WHERE venue_id=:vid AND artist_id=:aid"),
                {"vid": gig["venue_id"], "aid": viewer_id}).mappings().first()
            preferred_status = pref["status"] if pref else None

        # Frequency check
        # FIX (May 2026): the prior code read v.artist_frequency_days only and
        # then fetched pa.pay_dollars_override (the WRONG column) into a variable
        # that was never used. Result: per-artist frequency overrides set by the
        # venue (e.g. override=0 to allow unlimited bookings) were ignored —
        # artists saw the venue-default-based "Frequency Limitation" banner
        # despite having an override that should have unblocked them.
        # Now uses the same COALESCE pattern as book_gig at routes/gigs.py:1095.
        _freq_row = db.execute(text("""
            SELECT COALESCE(pa.frequency_days_override, v.artist_frequency_days) as freq_days
            FROM preferred_artists pa
            JOIN venues v ON v.id = pa.venue_id
            WHERE pa.venue_id = :vid AND pa.artist_id = :aid
        """), {"vid": gig["venue_id"], "aid": viewer_id}).mappings().first()
        if _freq_row:
            freq_days = _freq_row["freq_days"]
        else:
            # Artist isn't on the preferred list at this venue — fall back to venue default
            freq_days = db.execute(text(
                "SELECT artist_frequency_days FROM venues WHERE id=:vid"),
                {"vid": gig["venue_id"]}).scalar()

        # Check if blast window waives frequency (same logic as frontend isGigBlockedByFrequency)
        _blast_waives_freq = bool(gig.get("frequency_exempt")) or bool(gig.get("radius_blast_token"))
        if not _blast_waives_freq:
            # Check venue blast notification windows
            try:
                # Jul 2026 fix: gate on waive_frequency so the modal's "Frequency
                # Rule Lifted" banner only shows when the venue's chosen setting
                # actually waives frequency. Without this, the banner said
                # "lifted" for any enabled window, even when the venue had
                # turned waive_freq off — misleading the artist about what
                # would happen at book time (booking would 403). Now matches
                # book_gig / book_slot / _run_prebooking_checks.
                _blast_settings = db.execute(text("""
                    SELECT notification_key, time_value, time_unit, enabled, blast_all_enabled
                    FROM venue_email_notifications
                    WHERE venue_id=:vid AND notification_key IN ('open_gig_36h','open_gig_1w')
                      AND enabled=1 AND COALESCE(waive_frequency, 1) = 1
                """), {"vid": gig["venue_id"]}).mappings().all()
                _gig_date = datetime.strptime(str(gig["date"])[:10], "%Y-%m-%d").date()
                # Jul 2026 fix: use venue-local "today" so days_until matches
                # the venue's calendar day, not server UTC. Off-by-1 at UTC
                # midnight would mis-classify blast windows for west-coast
                # venues (e.g. 6:35 PM PDT Jul 3 = 01:35 UTC Jul 4; gig on
                # Jul 10 is 7 days away venue-local but only 6 in UTC —
                # crossing the 7-day boundary of the 1-week window).
                # Mirrors the fix already applied in book_gig at
                # routes/gigs.py:2488-2491 and book_slot at :4880-4882.
                from backend.utils import get_venue_timezone as _gvt
                _today = datetime.now(_gvt(db, gig["venue_id"])).date()
                _days_until = (_gig_date - _today).days
                for _bs in _blast_settings:
                    _tv = _bs["time_value"] or 1
                    _tu = _bs["time_unit"] or "weeks"
                    _window = _tv / 24 if _tu == "hours" else (_tv if _tu == "days" else _tv * 7)
                    if 0 <= _days_until <= _window:
                        _blast_waives_freq = True
                        break
            except Exception:
                pass

        # A HAND-BOOKED VENUE'S LIMIT GATES NOTHING, so the modal must
        # not warn about it either (2026-12-02). The owner's second
        # question was *"not sure why this error happens at all, since
        # we don't let the artist book a gig at all if they are within
        # their frequency limit"* -- this IS that pre-check, and it has
        # to ask the same question the server now asks or the two
        # disagree in whichever direction is left over. Same helper, so
        # they cannot.
        from backend.services import booking_mode as _bm_freq
        if _bm_freq.frequency_waived(db, gig["venue_id"]):
            freq_days = 0
        if freq_days and int(freq_days) > 0:
            # Find closest booked gig at same venue. Run this even when
            # the blast window has waived the rule — we want to tell the
            # artist *why* this gig is bookable when nearby dates aren't.
            booked_at_venue = db.execute(text("""
                SELECT g2.date FROM gigs g2
                JOIN gig_slots gs2 ON gs2.gig_id = g2.id
                WHERE g2.venue_id = :vid AND gs2.artist_id = :aid
                  -- Audit fix (May 2026 part 6): include awaiting_venue_contract + pending_venue_approval
                  AND gs2.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                  AND g2.id != :gid
                ORDER BY ABS(julianday(g2.date) - julianday(:date)) ASC
                LIMIT 1
            """), {"vid": gig["venue_id"], "aid": viewer_id,
                   "gid": gig_id, "date": gig["date"]}).mappings().first()
            if booked_at_venue:
                try:
                    d1 = datetime.strptime(str(gig["date"])[:10], "%Y-%m-%d").date()
                    d2 = datetime.strptime(str(booked_at_venue["date"])[:10], "%Y-%m-%d").date()
                    diff = (d1 - d2).days
                    would_block = abs(diff) <= int(freq_days)
                    if would_block and not _blast_waives_freq:
                        freq_check = {
                            "blocked": True,
                            "lastGigDate": str(booked_at_venue["date"])[:10],
                            "daysBetween": diff,
                            "absDaysBetween": abs(diff),
                            "daysRequired": int(freq_days),
                            "isBeforeBookedGig": diff < 0,
                            "artist_type": artist_data["artist_type"] if artist_data else "",
                        }
                    elif would_block and _blast_waives_freq:
                        # Frequency rule WOULD apply but is currently
                        # waived by frequency_exempt / radius_blast_token
                        # / blast notification window. Surface the
                        # context so the artist sees the rule + the
                        # waiver reason. `reason` matches the source so
                        # the UI can phrase it: 'window' = open_gig_36h
                        # or open_gig_1w fired; 'exempt' = venue marked
                        # this specific gig frequency-exempt (often via
                        # Hold-gig setup with an under-freq artist);
                        # 'blast' = radius blast email went out.
                        # Jul 2026: also emit the SPECIFIC window that's
                        # active (1w vs 36h) + days_until_gig so the
                        # frontend can phrase the banner unambiguously
                        # ("6 days from the gig date" vs the previous
                        # vague "last-minute" wording that conflated
                        # gap-between-gigs with time-until-this-gig).
                        _active_window_key = None
                        try:
                            for _bs in (_blast_settings or []):
                                _tv = _bs["time_value"] or 1
                                _tu = _bs["time_unit"] or "weeks"
                                _win = _tv / 24 if _tu == "hours" else (_tv if _tu == "days" else _tv * 7)
                                if 0 <= _days_until <= _win:
                                    _active_window_key = _bs["notification_key"]
                                    break
                        except Exception:
                            pass
                        if bool(gig.get("frequency_exempt")):
                            _waiver_reason = "exempt"
                        elif bool(gig.get("radius_blast_token")):
                            _waiver_reason = "blast"
                        else:
                            _waiver_reason = "window"
                        freq_waiver = {
                            "lastGigDate": str(booked_at_venue["date"])[:10],
                            "daysBetween": diff,
                            "absDaysBetween": abs(diff),
                            "daysRequired": int(freq_days),
                            "reason": _waiver_reason,
                            "activeWindow": _active_window_key,   # 'open_gig_1w' | 'open_gig_36h' | None
                            "daysUntilGig": _days_until if _waiver_reason == "window" else None,
                        }
                except Exception:
                    pass

        # Waitlist status — exclude hold-source rows (Jun 2026). Hold
        # offers are surfaced via the Pending Offers banner at the top
        # of artist-book-gigs and shouldn't trigger the OLD
        # 'You're next on the waitlist' / 'Not Available' UX in the
        # gig modal. (User report: clicking 'Not Available' on a held
        # gig declined it under confusing legacy labeling.)
        wl_row = db.execute(text("""
            SELECT id, offer_sent, offer_declined, offer_expires_at
            FROM gig_waitlist WHERE gig_id=:gid AND artist_id=:aid
            AND (offer_declined=0 OR offer_declined IS NULL)
            AND (source IS NULL OR source = 'cancellation')
        """), {"gid": gig_id, "aid": viewer_id}).mappings().first()

        offered_row = db.execute(text("""
            SELECT offer_expires_at FROM waitlist_offered
            WHERE gig_id=:gid AND artist_id=:aid AND offer_expires_at > datetime('now')
        """), {"gid": gig_id, "aid": viewer_id}).mappings().first()

        # The availability row, read on its own terms. NOT folded into
        # `waitlist_status`: `on_waitlist` drives "You're on the waitlist
        # and will be notified if they decline", a position out of a total
        # and a Leave button, none of which is true of an act that simply
        # said it can play. `picked` is the venue having chosen them but
        # not yet finalized -- still not a booking, and still nothing the
        # artist has been told, so the modal says only that they answered.
        try:
            _av = db.execute(text("""
                SELECT id, picked_at, created_at, reaffirm_needed_at
                  FROM gig_waitlist
                 WHERE gig_id = :gid AND artist_id = :aid
                   AND source = 'availability'
                   AND (offer_declined = 0 OR offer_declined IS NULL)
                   AND finalized_at IS NULL
            """), {"gid": gig_id, "aid": viewer_id}).mappings().first()
            if _av:
                availability_status = {
                    "declared": True,
                    "declared_at": str(_av["created_at"]) if _av["created_at"] else None,
                    "picked": bool(_av["picked_at"]),
                    # 2026-11-23: the venue changed this night after the
                    # act answered, so the modal asks again rather than
                    # showing the usual button. The owner: *"they can
                    # answer directly from email or in the gig modal on
                    # the calendar, the Im Available button should show Im
                    # Still Available, or No, Cant play now."*
                    #
                    # SELECTED as well as read -- a filter reading a
                    # column its query never selected looks perfectly
                    # correct and answers None, which here would mean
                    # "nothing to confirm" and hide the question entirely
                    # (CLAUDE.md, and `tests/test_repertoire.py` exists
                    # for that exact trap).
                    "needs_reaffirm": bool(_av["reaffirm_needed_at"]),
                }
        except Exception as _ae:
            logger.warning("availability_status lookup failed for gig %s "
                           "artist %s: %s", gig_id, viewer_id, _ae)

        if wl_row or offered_row:
            wl_total = db.execute(text(
                "SELECT COUNT(*) FROM gig_waitlist WHERE gig_id=:gid AND (offer_declined=0 OR offer_declined IS NULL)"),
                {"gid": gig_id}).scalar() or 1
            has_offer = bool(offered_row) or bool(wl_row and wl_row.get("offer_sent"))
            wl_expires = str(offered_row["offer_expires_at"]) if offered_row else (
                str(wl_row["offer_expires_at"]) if wl_row and wl_row.get("offer_expires_at") else None)
            # Compute actual queue position
            wl_position = None
            if wl_row:
                try:
                    wl_position = db.execute(text(
                        """SELECT COUNT(*) FROM gig_waitlist
                           WHERE gig_id=:gid AND id <= :wid
                             AND (offer_declined=0 OR offer_declined IS NULL)"""),
                        {"gid": gig_id, "wid": wl_row["id"]}).scalar() or 1
                except Exception:
                    wl_position = 1
            elif offered_row:
                wl_position = 1
            waitlist_status = {
                "on_waitlist": True,
                "has_offer": has_offer,
                "offer_expires_at": wl_expires,
                "position": wl_position,
                "total": wl_total,
            }

        # My slots on this gig
        my_slots = [s for s in slots if s.get("artist_id") == viewer_id]

        # Hold-feature state for the gig modal (Jun 2026). The artist
        # gig modal needs to know:
        #   - Is this a held gig?
        #   - What's my position in the hold waitlist?
        #   - If I'm the current offer holder, my token + expiry +
        #     filtered list of slots I can actually fill.
        # The frontend renders 'Pending Offer' + Book/Decline per slot
        # for current_offer state; 'in process' notice for queued; nothing
        # special for accepted/declined (normal flow).
        hold_info = {"is_held": False}
        if gig.get("hold_status") in ("active", "exhausted"):
            from backend.services.gig_hold import (
                _list_matching_open_slots as _hl, _fmt_time as _hfmt,
                effective_pay_or_none as _heff,
            )
            wl_hold = db.execute(text("""
                SELECT offer_sent, offer_declined, offer_token,
                       offer_expires_at, position,
                       -- 2026-11-25d. Selected, because the panel below
                       -- drew a Book button on every open slot the act's
                       -- TYPE matched, and a line-up offer is about one
                       -- slot. A filter reading a column its query never
                       -- selected is the worse failure here: `.get()`
                       -- answers None and None reads as "no pick".
                       picked_slot_id
                FROM gig_waitlist
                WHERE gig_id = :gid AND artist_id = :aid AND source = 'hold'
                LIMIT 1
            """), {"gid": gig_id, "aid": viewer_id}).mappings().first()
            my_state = None
            if wl_hold:
                # accepted = artist already claimed a slot. Includes
                # the contract states (pending_contract awaits the
                # artist's signature; awaiting_venue_contract sits
                # between artist-signed and venue-countersigned). The
                # waitlist row carries offer_declined=1 in all these
                # cases because we mark the offer consumed at sign /
                # accept time — so checking offer_declined alone would
                # mis-label the artist as "declined". Slot status is
                # the authoritative signal. (Jun 2026 user report —
                # gig modal said "You previously declined this offer"
                # to an artist who had just signed the contract and
                # was waiting on venue countersign.)
                if any(
                    s.get("artist_id") == viewer_id
                    and s.get("status") in ("booked", "pending_contract", "awaiting_venue_contract", "pending_venue_approval")
                    for s in slots
                ):
                    my_state = "accepted"
                elif wl_hold["offer_declined"]:
                    my_state = "declined"
                elif wl_hold["offer_sent"]:
                    my_state = "current_offer"
                else:
                    my_state = "queued"
            hold_info = {
                "is_held": True,
                "hold_status": gig["hold_status"],
                "my_state": my_state,
                "my_position": int(wl_hold["position"]) if wl_hold and wl_hold.get("position") is not None else None,
                "offer_token": wl_hold["offer_token"] if (wl_hold and my_state == "current_offer") else None,
                "offer_expires_at": str(wl_hold["offer_expires_at"]) if (wl_hold and my_state == "current_offer") else None,
            }
            # Series-hold flag (Jul 2026 Phase 5). If THIS gig has a
            # recurring_group_id AND the artist's offer token is shared
            # across multiple gigs in the series, this is a series
            # hold — the artist should see the bundled picker modal
            # (not the per-gig book/decline panel). Frontend uses
            # `series_offer_token` to route to openSeriesHoldModal.
            if my_state == "current_offer" and gig.get("recurring_group_id") and wl_hold and wl_hold.get("offer_token"):
                _tok = wl_hold["offer_token"]
                _shared_count = db.execute(text("""
                    SELECT COUNT(DISTINCT gig_id) FROM gig_waitlist
                    WHERE offer_token = :tok AND source = 'hold'
                """), {"tok": _tok}).scalar() or 0
                if int(_shared_count) > 1:
                    hold_info["is_series"] = True
                    hold_info["series_offer_token"] = _tok
                    hold_info["recurring_group_id"] = gig["recurring_group_id"]
            # Compute hours_remaining for current_offer
            if my_state == "current_offer" and hold_info["offer_expires_at"]:
                try:
                    from datetime import datetime as _dt
                    _exp = _dt.strptime(
                        hold_info["offer_expires_at"].replace("T", " ").split(".")[0],
                        "%Y-%m-%d %H:%M:%S",
                    )
                    _hr = max(0, round((_exp - _dt.utcnow()).total_seconds() / 3600, 1))
                    hold_info["hours_remaining"] = _hr
                except Exception:
                    hold_info["hours_remaining"] = None
                # Open slots on the gig — return ALL of them, not just
                # the artist-type matches, so the modal can show a row
                # per slot (matching ones with Book + Decline; non-
                # matching ones greyed out with the slot's type icon
                # and a "Live Band only" / "DJ only" hint). Per user
                # request (Jun 2026) — a Live Band artist offered a
                # 2× Live Band + 1× DJ multi-slot gig should see 3
                # rows in the Pending Offer panel: 2 actionable and
                # 1 greyed out — not just 2 rows that imply the gig
                # only has 2 slots.
                from backend.services.gig_hold import (
                    _list_open_hold_slots as _hall,
                    _artist_matches_slot as _amatch,
                )
                _all_open = _hall(db, gig_id)
                _viewer_artist_row = db.execute(
                    text("SELECT artist_type, band_formats, styles FROM artists WHERE id = :aid"),
                    {"aid": viewer_id},
                ).mappings().first() or {}
                # The slot the venue picked for this act, if it picked
                # one. Every other slot stays on screen -- seeing the whole
                # shape of the night was a deliberate ask (Jun 2026) -- but
                # only the offered one is bookable, and the chip says which
                # kind of "not yours" each row is.
                _picked_slot = (wl_hold or {}).get("picked_slot_id")
                _picked_slot = int(_picked_slot) if _picked_slot else None
                hold_info["picked_slot_id"] = _picked_slot
                # The REASON, not a bool. `offered_slots` owns the three
                # (filled / retyped / gone) and `picked_slot_message` owns
                # the sentence for each -- this panel used to compute a
                # bare "unavailable" and the banner then guessed "filled"
                # from it, which is how a re-timed night was reported as a
                # slot somebody else had taken (2026-11-27).
                hold_info["picked_slot_unavailable"] = None
                if _picked_slot:
                    try:
                        from backend.services.gig_hold import offered_slots
                        hold_info["picked_slot_unavailable"] = offered_slots(
                            db, gig_id, viewer_id)[2]
                    except Exception as _e:
                        # Falls to "nothing wrong", the direction every
                        # other read here falls: an unreadable reason must
                        # not put a scare on a slot that is fine.
                        logger.warning("[MODAL] picked-slot reason failed "
                                       "gig=%s artist=%s: %s",
                                       gig_id, viewer_id, _e)
                hold_info["my_matching_slots"] = []
                for s in _all_open:
                    is_match = _amatch(_viewer_artist_row, s)
                    _offered = (_picked_slot is None
                                or int(s["id"]) == _picked_slot)
                    _why = None
                    if not _offered:
                        _why = "not_offered"
                    elif not is_match:
                        _why = "wrong_type"
                    hold_info["my_matching_slots"].append({
                        "bookable_by_me": bool(is_match and _offered),
                        "not_bookable_reason": _why,
                        "id": int(s["id"]),
                        "slot_number": s["slot_number"],
                        "time": f"{_hfmt(s['start_time'])} – {_hfmt(s['end_time'])}",
                        # `effective_pay_or_none`, not
                        # `_effective_pay_for_artist` (2026-12-02): the
                        # latter ends in `float(slot.pay or 0)`, so this
                        # panel sent 0.0 for an unpriced night and
                        # `gig-modal.js:_payStr` -- which answers TBD for
                        # a null and was fixed to do so on 2026-12-02 --
                        # never saw one. The JS was right and inert.
                        "pay": _heff(db, s, gig["venue_id"], viewer_id,
                                     gig=dict(gig)),
                        "artist_type": s["artist_type"],
                        "deal_type": s.get("deal_type") or "flat",
                        "door_pct": s.get("door_pct") or 0,
                        "guarantee_cents": s.get("guarantee_cents") or 0,
                        "apply_override": int(s.get("apply_override") or 0),
                    })

        # Venue contract requirement
        vc = db.execute(text("""
            SELECT contract_type, require_for_booking
            FROM venue_contracts WHERE venue_id=:vid AND is_active=1 LIMIT 1
        """), {"vid": gig["venue_id"]}).mappings().first()
        if vc:
            venue_contract_required = bool(vc["require_for_booking"])
            venue_contract_type     = vc["contract_type"]

    # 2026-11-20 (Phase 1). Read through the one helper, never as a raw
    # string comparison: `normalize` is what decides that an unknown
    # value means artist_books.
    try:
        from backend.services.booking_mode import venue_books as _bm_vb
        _venue_books_mode = bool(_bm_vb(db, gig["venue_id"]))
    except Exception:
        # Same direction as the server-side gate: unknown reads as the
        # ordinary mode, so the modal shows Book and the SERVER decides.
        _venue_books_mode = False

    # ── Build per-slot viewer context ─────────────────────────────────────
    gig_is_blast_open = bool(gig.get("is_blast_open"))
    gig_freq_exempt   = bool(gig.get("frequency_exempt"))
    has_wl            = bool(gig.get("has_active_waitlist"))

    # Audit fix (May 2026 part 10g): the modal previously only treated a gig as
    # open-to-non-preferred when it had a live radius_blast_token (cancellation
    # blast). It missed the venue's open-gig "blast all nearby artists within
    # 36h/1week" feature, which is the SAME bypass the booking backend honors
    # via _open_blast_bypass_active. Without this, a non-preferred artist who
    # received the open-gig blast email saw "request preferred status" while
    # the backend would have happily accepted their booking. Fold the backend's
    # authoritative check into the modal so the two never disagree.
    try:
        from backend.routes.gigs import _open_blast_bypass_active
        if not gig_is_blast_open and _open_blast_bypass_active(db, gig["venue_id"], gig_id):
            gig_is_blast_open = True
    except Exception:
        pass

    slot_data = []
    for slot in slots:
        sd = _slot_status_for_viewer(
            slot, viewer_type, viewer_id, contracts,
            preferred_status, is_banned, freq_check,
            waitlist_status, gig_is_blast_open, gig_freq_exempt,
            has_wl, my_slots,
            viewer_artist_row=artist_data,
        )
        slot_data.append(sd)

    # ── Each slot's own rungs ─────────────────────────────────────────────
    # 2026-11-16. The modal carried ONE `pay_ladder` for the gig and
    # narrowed it per slot by `band_formats`, which is right for a night
    # whose slots share a ladder and wrong for the night that made this
    # necessary: an opener at $150 and a headliner at $400 both read $150.
    # A slot that prices itself carries its own list; one that does not
    # carries nothing and the gig-level list still applies.
    # The list is attached to EVERY slot, empty one included: a DJ slot and
    # a door slot both have no rungs at all, and an absent key would send
    # the browser back to the gig's list -- which is how the band's range
    # came to sit on the DJ's slot. An empty array is an answer.
    # ── Who answered, for the venue's own eyes ────────────────────────────
    availability_roster = []
    availability_awaiting = []
    availability_offers = []
    # Resolved here rather than inline in the payload so the name is bound
    # on every path through this function: a `NameError` in a dict literal
    # 500s the whole modal, and the venue viewer reaches that literal too.
    _availability_block = None
    if viewer_type == "artist" and _venue_books_mode and viewer_id:
        try:
            from backend.services.booking_mode import (
                roster_block_reason as _rbr)
            _availability_block = _rbr(db, gig["venue_id"], viewer_id)
        except Exception as _rbe:                   # pragma: no cover
            logger.warning("availability block lookup failed gig=%s: %s",
                           gig.get("id"), _rbe)
            _availability_block = None

    if viewer_type == "venue" and _venue_books_mode:
        try:
            from backend.services import venue_lineup as _vl_roster
            availability_roster = _vl_roster.roster_for_gig(db, gig_id)
        except Exception as _re:
            # The roster is additive; a failure here must not cost the
            # venue the rest of its own gig modal.
            logger.warning("availability_roster failed for gig %s: %s",
                           gig_id, _re)
        # 2026-11-21: and who has NOT answered. Its own try, because a
        # failure in the chase list must not cost the venue the roster --
        # the list of acts who DID answer is what it came to act on.
        try:
            from backend.services import venue_lineup as _vl_await
            availability_awaiting = _vl_await.awaiting_reply(
                db, gig["venue_id"], gig_id)
        except Exception as _ae:
            logger.warning("availability_awaiting failed for gig %s: %s",
                           gig_id, _ae)
        # 2026-11-24: and the offers already out. Third try for the third
        # feed, same reasoning -- these three answer three different
        # questions and one failing must not take the others with it.
        try:
            from backend.services import venue_lineup as _vl_off
            availability_offers = _vl_off.offers_for_gig(db, gig_id)
        except Exception as _oe:
            logger.warning("availability_offers failed for gig %s: %s",
                           gig_id, _oe)

    from backend.services import gig_pay as _gp_slots
    for _sd, _slot in zip(slot_data, slots):
        # `rung_cents_or_none`, not `base_pay_cents` (2026-11-20). The
        # latter ends in `float(flat or 0)` and must, since every charge
        # goes through it -- so an unpriced rung arrived as 0 and the modal
        # printed "$0.00" under three lineups while the blast, one click
        # away, said TBD about the same gig. `gig-modal.js` already has a
        # `cents === null` branch for this; it was dead code because no
        # null ever reached it.
        _sd["pay_ladder"] = [
            {"lineup": _lu, "pay_cents": _gp_slots.rung_cents_or_none(
                dict(gig), _lu, slot_row=dict(_slot))}
            for _lu in _gp_slots.accepted_lineups(dict(gig), dict(_slot))
        ] if _gp_slots.ladder_for(dict(gig), dict(_slot)) else []

    # ── What the venue's license recovery takes off each slot ────────────
    # 2026-12-23. Per SLOT and not per gig, because the cap is a share of
    # THIS slot's pay: an opener at $60 and a headliner at $400 on the same
    # night can land on different figures, and quoting one of them for both
    # is the headliner's-fee-on-the-opener's-contract fault in miniature.
    #
    # The number is attached for every viewer, not just an artist: the
    # venue's own modal should show what its acts are being charged.
    # Absent (None) means nothing is taken, which `gig-modal.js` renders as
    # nothing -- a "$0.00 licensing" line invents a charge.
    _pro_fee = None
    try:
        from backend.services import pro_license as _prol
        if _prol.per_show_cents(db, gig["venue_id"]) > 0:
            _pro_any = False
            for _sd, _slot in zip(slot_data, slots):
                _p = _gp_slots.first_stated(_slot.get("pay"), gig.get("pay"))
                _c = None if _p is None else int(round(float(_p) * 100))
                _ded = _prol.deduction_cents(db, gig_id, gig["venue_id"], _c)
                if _ded > 0:
                    _sd["pro_deduction_cents"] = _ded
                    _sd["pro_net_cents"] = max(0, (_c or 0) - _ded)
                    _pro_any = True
            _share_each = (_prol.per_show_cents(db, gig["venue_id"])
                           // max(1, _prol.acts_on_night(db, gig_id)))
            _pro_fee = {
                "label": _prol.LABEL,
                "per_act_cents": _share_each,
                "acts": _prol.acts_on_night(db, gig_id),
                "cap_pct": int(_prol.MAX_SHARE_OF_PAY * 100),
                "applies_to_a_slot": _pro_any,
                "venue_name": gig.get("venue_name") or "The venue",
            }
    except Exception as _pro_err:
        _pro_fee = None
        logger.warning("licensing block skipped for gig %s: %s", gig_id, _pro_err)

    # ── Gig-level status for header ───────────────────────────────────────
    # "gig_state" summarises the overall state for the viewer
    all_open      = all(s["status"] == "open" for s in slots)
    any_mine      = any(s["is_my_slot"] for s in slot_data)
    any_pending   = any(s["status"] in ("pending_contract","awaiting_venue_contract") for s in slots)
    any_booked    = any(s["status"] == "booked" for s in slots)
    all_booked    = all(s["status"] == "booked" for s in slots)

    if viewer_type == "artist":
        if any_mine:
            my_slot = next(s for s in slot_data if s["is_my_slot"])
            if my_slot["status"] == "booked":
                gig_state = "my_booked"
            elif my_slot["status"] in ("pending_contract", "awaiting_venue_contract"):
                gig_state = "my_pending_contract"
            elif my_slot["status"] == "pending_venue_approval":
                gig_state = "my_pending_approval"
            else:
                gig_state = "my_open"
        elif is_banned:
            gig_state = "banned"
        elif has_wl:
            gig_state = "waitlist_locked"
        elif all_booked:
            gig_state = "fully_booked"
        else:
            gig_state = "open"
    else:  # venue
        if any_pending:
            gig_state = "pending_contract"
        elif all_booked:
            gig_state = "fully_booked"
        elif any_booked:
            gig_state = "partially_booked"
        else:
            gig_state = "open"

    # ── Timing ────────────────────────────────────────────────────────────
    # TZ FIX (May 11 2026): use the VENUE's timezone, not platform tz. Gig
    # date/start_time/end_time are stored as venue-local strings; comparing
    # against platform-tz "now" is wrong whenever venue tz != platform tz
    # (e.g. a NY venue when platform tz is America/Los_Angeles would appear
    # in-progress 3h early). Use venue tz so gigs in any state correctly
    # transition past/in-progress in their own local time.
    try:
        from backend.utils import get_venue_timezone
        _tz = get_venue_timezone(db, gig["venue_id"])
        _now = datetime.now(_tz)
    except Exception:
        _now = datetime.now()

    # is_past must compare against the gig's actual END datetime, not
    # just its DATE. A gig ending at 11pm tonight was previously treated
    # as "not past" until midnight rolled over — so an artist clicking
    # their gig at 11:30pm saw the live/upcoming modal with "Cancel My
    # Slot", even though the show ended 30 min ago.
    # For multi-slot gigs we use the LAST slot's end so the modal stays
    # in "in progress" until every slot has finished.
    try:
        gig_date_obj = datetime.strptime(str(gig["date"])[:10], "%Y-%m-%d").date()
    except Exception:
        gig_date_obj = None

    is_past = False
    try:
        from datetime import time as _dt_time, timedelta as _dt_td
        _now_naive = _now.replace(tzinfo=None) if _now.tzinfo else _now
        _last_end_dt = None
        for s in slots:
            if not s.get("end_time"):
                continue
            try:
                _eh, _em = map(int, str(s["end_time"]).split(":")[:2])
                _end_dt = datetime.combine(gig_date_obj, _dt_time(hour=_eh, minute=_em))
                # Overnight slot — if end < start, end is the next day
                _sh, _sm = (None, None)
                if s.get("start_time"):
                    try:
                        _sh, _sm = map(int, str(s["start_time"]).split(":")[:2])
                    except Exception:
                        pass
                if _sh is not None and (_eh, _em) < (_sh, _sm):
                    _end_dt += _dt_td(days=1)
                if _last_end_dt is None or _end_dt > _last_end_dt:
                    _last_end_dt = _end_dt
            except Exception:
                continue
        # Fallback to gig.end_time when slots have no usable end_time
        if _last_end_dt is None and gig.get("end_time") and gig_date_obj:
            try:
                _eh, _em = map(int, str(gig["end_time"]).split(":")[:2])
                _last_end_dt = datetime.combine(gig_date_obj, _dt_time(hour=_eh, minute=_em))
                if gig.get("start_time"):
                    _sh, _sm = map(int, str(gig["start_time"]).split(":")[:2])
                    if (_eh, _em) < (_sh, _sm):
                        _last_end_dt += _dt_td(days=1)
            except Exception:
                pass
        if _last_end_dt is not None:
            is_past = _last_end_dt < _now_naive
        elif gig_date_obj is not None:
            # No usable end time — fall back to date-based check (legacy).
            is_past = gig_date_obj < _now.date()
    except Exception:
        is_past = gig_date_obj is not None and gig_date_obj < _now.date()

    # Is any slot currently in progress?
    is_in_progress = False
    try:
        _now_naive = _now.replace(tzinfo=None) if _now.tzinfo else _now
        for s in slots:
            if s.get("start_time") and s.get("end_time"):
                st = datetime.strptime(f"{gig['date']}T{str(s['start_time'])[:5]}", "%Y-%m-%dT%H:%M")
                et = datetime.strptime(f"{gig['date']}T{str(s['end_time'])[:5]}", "%Y-%m-%dT%H:%M")
                # Overnight slots: if end < start, end is next day
                if et < st:
                    et = et + timedelta(days=1)
                if st <= _now_naive <= et:
                    is_in_progress = True
                    break
    except Exception:
        pass

    # ── Blast window info ─────────────────────────────────────────────────
    blast_info = {}

    # Can artist message this venue? Yes if they have a slot or prior messages
    _can_message = False
    if viewer_type == 'artist':
        _has_slot = any(s.get("is_my_slot") for s in slots)
        _has_prior_msg = False
        if not _has_slot:
            try:
                _has_prior_msg = bool(db.execute(text(
                    "SELECT 1 FROM gig_messages WHERE gig_id=:gid AND sender_entity_id=:aid AND sender_type='artist' LIMIT 1"
                ), {"gid": gig_id, "aid": viewer_id}).first())
            except Exception:
                pass
        _can_message = _has_slot or _has_prior_msg
    else:
        _can_message = True
    if viewer_type == "artist":
        last_notif = db.execute(text("""
            SELECT notification_key FROM gig_email_log
            WHERE gig_id=:gid AND notification_key IN
              ('open_gig_4w','open_gig_2w','open_gig_1w','open_gig_36h','cancelled_blast','radius_blast')
            ORDER BY sent_at DESC LIMIT 1
        """), {"gid": gig_id}).scalar()
        blast_info["last_notification_key"] = last_notif

    # 2026-08-21: expose Free Trial state on the modal payload so the
    # gig-modal banner can tell the artist BEFORE they book that GigsFill
    # isn't processing payment. Reads the same venue_payment_overrides
    # source as _create_booking_transaction / payout_scheduler / the
    # email dispatch helper — single source of truth.
    # 2026-11-13: `payments_suspended` alone is set by BOTH a free trial
    # and self-pay, so this flag labelled every self-pay gig "Free Trial
    # Venue" — right instruction, wrong label, and for the venue
    # materially wrong, since "your card will not be charged" omitted the
    # booking fee that was accruing. The free-trial flag now means free
    # trial, and `pays` answers the real question for all three cases.
    _is_free_trial = False
    _pays = None
    try:
        from backend.services import billing_mode as _bm
        _is_free_trial = _bm.is_free_trial(db, gig["venue_id"])
        _pays = _bm.disclosure(db, gig["id"], gig["venue_id"], gig.get("venue_name"))
    except Exception:
        pass

    # 2026-08-23: expose same-day booking context so the modal can render
    # a "heads up — gig is today" banner.
    # 2026-09-16: also expose `will_require_venue_approval` — true when a
    # non-preferred artist viewing this gig would be routed to
    # pending_venue_approval on book. Previously only fired for same-day;
    # the broadened gate makes this true for ANY non-preferred booking on
    # a venue with the approval toggle on. `same_day_requires_approval`
    # kept as a back-compat alias for older clients but populated with
    # the same value.
    _is_same_day = False
    _will_require_venue_approval = False
    try:
        from backend.routes.gigs import _is_same_day_booking, _venue_requires_non_preferred_approval
        _is_same_day = bool(_is_same_day_booking(
            str(gig.get("date") or ""),
            gig.get("start_time") or None,
            venue_id=gig["venue_id"],
        ))
        _viewer_is_preferred = (preferred_status == "approved")
        if not _viewer_is_preferred:
            _will_require_venue_approval = bool(_venue_requires_non_preferred_approval(db, gig["venue_id"]))
    except Exception:
        pass
    _same_day_requires_approval = _will_require_venue_approval and _is_same_day

    # ── Per-lineup pay, resolved for whoever is asking ────────────────────
    from backend.services import gig_pay as _gp
    _pay_ladder_fields = {}
    if _gp.has_ladder(dict(gig)):
        _ladder = _gp.ladder_from_row(dict(gig))
        _accepted = _gp.accepted_lineups(dict(gig))
        _pay_ladder_fields = {
            # Every accepted lineup with its fee, in the order the rate card
            # renders. An accepted lineup the venue left unpriced resolves to
            # the flat `pay`, so the list is always complete.
            "pay_ladder": [
                {"lineup": l,
                 "pay_cents": _gp.rung_cents_or_none(dict(gig), l)}
                for l in _accepted
            ],
            "pay_lineups": _accepted,
        }
        if viewer_type == "artist" and viewer_id:
            _va = db.execute(text(
                "SELECT band_formats FROM artists WHERE id = :aid"),
                {"aid": viewer_id}).mappings().first()
            _best, _cents = _gp.best_for(dict(gig), dict(_va or {}))
            _pay_ladder_fields["pay_lineup"] = _best
            _pay_ladder_fields["pay_lineup_cents"] = _cents
            _pay_ladder_fields["pay_choices"] = _gp.choices_for_artist(
                dict(gig), dict(_va or {}))

    return {
        # Gig header
        "id":            gig["id"],
        "date":          gig["date"],
        "start_time":    gig["start_time"],
        "end_time":      gig["end_time"],
        "start_time_fmt": _fmt_time(gig["start_time"]),
        "end_time_fmt":  _fmt_time(gig["end_time"]),
        "title":         gig.get("title"),
        "notes":         gig.get("notes"),
        "status":        gig["status"],
        "artist_type":   gig.get("artist_type"),
        "band_formats":  gig.get("band_formats"),
        "styles":        gig.get("styles"),
        "pay":           gig.get("pay"),
        # What the gig pays, per lineup (2026-11-15). `pay_ladder` is only
        # present on a gig that prices by lineup, so the UI keeps rendering
        # the single `pay` figure for every gig that does not — which is
        # every gig from before this existed.
        #
        # The venue gets the whole ladder because the venue is the one
        # deciding, and "7-10pm, $300, any lineup" was the thing that made a
        # full band move on. An artist gets `pay_lineup` / `pay_lineup_cents`
        # — the single rung that applies to them — because showing them four
        # numbers, three of which they cannot take, is just the old problem
        # wearing a different hat.
        **_pay_ladder_fields,
        "is_multi_slot": bool(gig.get("is_multi_slot")),
        "is_blast_open": gig_is_blast_open,
        "frequency_exempt": gig_freq_exempt,
        "has_active_waitlist": has_wl,
        "recurring_group_id": gig.get("recurring_group_id"),
        "is_recurring":  bool(gig.get("is_recurring")),
        # Venue info
        "venue_id":      gig["venue_id"],
        "venue_name":    gig["venue_name"],
        "is_free_trial": _is_free_trial,
        # Who pays the artist, in one place for every surface that shows
        # it. Shaped by services/billing_mode.disclosure: the arrangement
        # in force when the gig ENDS governs it, so an upcoming gig says
        # what will happen and a finished one says what did.
        "pays": _pays,
        # The venue's public performance license recovery, when it takes
        # one out of artist pay (2026-12-23). None when it does not, which
        # every surface must render as nothing rather than as a zero. The
        # per-slot figures ride on `slots[].pro_deduction_cents`, because
        # the cap is a share of each slot's own pay.
        "pro_fee": _pro_fee,
        "is_same_day":                  _is_same_day,
        "same_day_requires_approval":   _same_day_requires_approval,
        "will_require_venue_approval":  _will_require_venue_approval,
        "address_line_1": gig.get("address_line_1"),
        "address_line_2": gig.get("address_line_2"),
        "city":          gig.get("city"),
        "state":         gig.get("state"),
        "venue_lat":     gig.get("venue_lat"),
        "venue_lon":     gig.get("venue_lon"),
        # 2026-09-29: venue has elected to cover the artist's share of the
        # platform fee. Surfaced so the artist can see it BEFORE booking —
        # the setting is worth nothing if it's invisible at decision time.
        #
        # 2026-11-16: ...and only while there IS an artist share. The admin
        # split charges the artist 0%, so every artist already keeps 100% of
        # the listed pay, and gig-modal.js renders a "you keep 100%" badge
        # off this flag — telling an artist that this venue is different
        # when it is not. Gated here rather than in the page so every
        # surface reading this payload agrees, and so it comes back on its
        # own if an artist share is ever reintroduced from Admin.
        "venue_absorbs_artist_fee": bool(gig.get("venue_absorbs_artist_fee"))
                                    and _pf.artist_share_exists(db),
        # Timing
        "is_past":       is_past,
        "is_in_progress": is_in_progress,
        # Viewer context
        "gig_state":     gig_state,
        "viewer_type":   viewer_type,
        "viewer_id":     viewer_id,
        # Artist checks (only populated for artist viewer)
        "preferred_status":   preferred_status,
        "w9_info":            w9_info,
        "is_banned":          is_banned,
        "freq_check":         freq_check,
        "freq_waiver":        freq_waiver,
        "waitlist_status":    waitlist_status,
        "availability_status": availability_status,
        # Who has said they can play this date, for a VENUE viewer at a
        # venue that books its own line-up (2026-11-21). The owner: *"i
        # suppose clicking the gig bubble should also show the current
        # results of the gig, like our waitlist view, so user can get an
        # idea of who has responded and is available."*
        #
        # Empty for an artist viewer, and not merely hidden by the client:
        # who else raised their hand for a night is the venue's business
        # while it is deciding, and an act that could read the list would
        # know it had been passed over before the venue had finished
        # choosing.
        "availability_roster": availability_roster,
        # 2026-11-24: what is already out. A finalized pick leaves the
        # roster by design (`source='hold'`), so without this the night's
        # panel could not say that an offer was outstanding -- and its
        # empty state said the opposite.
        "availability_offers": availability_offers,
        "availability_awaiting": availability_awaiting,
        "hold_info":          hold_info,
        "can_message":        _can_message,
        "artist_data":        artist_data,
        "venue_contract_required": venue_contract_required,
        "venue_contract_type":     venue_contract_type,
        # 2026-11-20 (Phase 1): does this venue book its own line-up? The
        # artist modal shows "I'm Available" instead of "Book" when it
        # does. A boolean rather than the raw mode string, because the
        # client has exactly one question and a string invites it to
        # re-implement `booking_mode.normalize` badly.
        "venue_books":             _venue_books_mode,
        # Why this act cannot declare availability here, in the door's own
        # words -- or None when it can (2026-12-03).
        #
        # `roster_only_sql` used to hide a hand-booking venue's dates from
        # everyone but its approved roster, so every act who could see the
        # "I'm Available" button was an act `block_if_not_roster` would
        # accept and the footer had nothing to ask. Dropping that hiding
        # -- the owner's *"Aztec doesn't ever show a blank calendar"* --
        # makes the non-roster act the common case, and the three
        # `venue_books` banners in `gig-modal.js` were promising it *"You
        # can still tell them you're available"* over a door that has
        # answered 403 since 2026-11-23.
        #
        # The SENTENCE comes from `roster_block_reason`, which the gate
        # itself now raises, so the screen cannot say something the server
        # will contradict. It falls open (None) on a lookup failure for
        # the same reason the gate does.
        "availability_block": _availability_block,
        # Slots with full per-viewer context
        "slots":         slot_data,
        # Blast info
        "blast_info":    blast_info,
    }
