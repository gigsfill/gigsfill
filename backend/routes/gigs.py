from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from sqlalchemy import text, bindparam
from backend.db import get_db
from datetime import date, timedelta, datetime, timezone
from backend.routes.auth import get_current_user, get_optional_user
import logging


# Audit fix (May 2026): canonical `utcnow_naive` lives in backend.utils now.
# Local alias kept so existing call sites in this file continue to work
# without a global rename pass.
from backend.utils import utcnow_naive as _utcnow_naive, to_admin_bool, tokens_match

# Services — centralized logic replacing copy-pasted blocks
from backend.services.gig_cleanup import cleanup_gig_records, delete_gig_completely, cleanup_hold_records
from backend.services.notification_service import (
    format_time_12hr, notify_gig_booked, notify_gig_cancelled,
    notify_all_entity_users_cancelled, create_notification, notify_venue_team,
    notify_artist_team
)
from backend.services.email_dispatch import (
    send_booking_emails, send_cancellation_emails, format_email_date,
    send_approval_request_emails, send_approval_decision_emails,
    format_pay_summary_with_sign, slot_has_door_terms,
)
# Who pays the artist. Imported as a module so the feed queries can embed
# `mode_sql` — one definition of the rule, shared with the modal, the
# emails and the contract rather than a second copy in raw SQL.
from backend.services import billing_mode as _billing_mode
# Module level because `list_gigs` builds its SELECT at call time from
# `venue_books_sql` -- a function-local import there would be re-run on
# every calendar load, and the sweeps that gate on the same rule need the
# one definition of it. See `services/booking_mode`.
from backend.services import booking_mode as _booking_mode
from backend.rate_limiter import limiter


def _enrich_pay_summary(rows, viewer_formats=None, gig_row=None):
    """Mutate each dict in `rows` (or a single dict) so it carries a
    `pay_summary` key — door-aware "$X guarantee + Y% of door" or flat
    "$X.XX". Idempotent: existing pay_summary is left alone. Accepts a
    list, a single dict, or None (returns input unchanged in odd cases).
    Use to enrich slot / gig dicts before returning from a route.

    2026-11-15: also resolves the per-lineup pay ladder, because this is the
    one place both the artist calendar and the public feed pass their rows
    through. A gig with no ladder is untouched, which is every gig from
    before the ladder existed.

    `viewer_formats` is the asking artist's `band_formats`. Given one, the
    row carries the best rung that artist qualifies for — they choose what to
    bring, so showing the lowest would recreate the bounce the ladder exists
    to stop. Given None (the anonymous public feed has no artist to resolve
    against) the row carries the range instead: publishing a lone "$200"
    there is exactly the number that makes a full band move on.
    """
    if rows is None:
        return rows
    items = rows if isinstance(rows, list) else [rows]
    from backend.services import gig_pay as _gp
    # 2026-11-15: the ladder lives on the GIG, so `has_ladder` was False for
    # every SLOT row and slot-level enrichment quietly did nothing on a
    # laddered gig. The artist's calendar card, which reads slot pay, then
    # showed the flat $200 while the modal one click later showed their $400.
    # Pass the gig and each slot is priced against the same ladder.
    _ladder_src = None
    if gig_row and _gp.has_ladder(gig_row):
        _ladder_src = {c: gig_row.get(c) for c in _gp.LADDER_COLUMNS}
    for r in items:
        if not isinstance(r, dict):
            continue
        # 2026-11-16: `setdefault` was right while a slot row never had
        # these columns; now every slot row carries them, NULL included, so
        # the key is always present and setdefault filled nothing -- the
        # calendars lost their ranges entirely. A slot takes the gig's
        # ladder only when it has no rung of its own, which is the same
        # all-or-nothing rule as `gig_pay.ladder_for`.
        _own = any(r.get(_c) is not None for _c in _gp.LADDER_COLUMNS)
        if _ladder_src and not _own:
            r.update(_ladder_src)
        if _gp.has_ladder(r):
            low, high = _gp.published_range_cents(r)
            r['pay_low_cents'], r['pay_high_cents'] = low, high
            r['pay_lineups'] = _gp.accepted_lineups(r)
            # 2026-11-18: a slot with somebody ON it has a SETTLED figure,
            # and the range stopped being true of it at the moment it was
            # booked. This branch quoted the range regardless, so gig 759 --
            # two acts booked at $15.00 and $10.00 on a ladder of
            # $5/$5/$10/$10 -- rendered "$5.00 - $10.00" in the gig details
            # modal for BOTH of them: a range that does not even contain
            # what either act is being paid, because the preferred-artist
            # override had raised one of them above every rung.
            #
            # `gig-modal.js` already refuses to compute a client-side range
            # over a booked slot, but `window.formatPaySummary` returns a
            # backend `pay_summary` verbatim, so the string built here beat
            # that guard on every surface at once.
            #
            # Booking writes the rung it settled on into `slot.pay`, the
            # override included, so the slot's own figure is the answer --
            # which is what `format_pay_summary_with_sign` renders, door
            # terms and all. See gig_pay.row_says_booked for why this reads
            # only what the row STATES: a partial row that mentions neither
            # artist nor lineup keeps the answer it has always had.
            if _gp.row_says_booked(r):
                r['pay_summary'] = format_pay_summary_with_sign(r)
                r['is_door_deal'] = slot_has_door_terms(r)
                continue
            if viewer_formats is not None:
                lineup, cents = _gp.best_for(r, {"band_formats": viewer_formats})
                r['pay_lineup'] = lineup
                r['pay_lineup_cents'] = cents
                if lineup:
                    # TBD for a lineup nothing prices (2026-11-20). On a gig
                    # that prices only Full Band and states no flat figure,
                    # `best_for` answers 0 for a solo act -- because
                    # `base_pay_cents` ends in `float(flat or 0)` and must,
                    # since every charge goes through it. `rung_cents_or_none`
                    # is the display-side twin that can say "nothing states
                    # this", and the card then matches what the blast and the
                    # modal say about the same gig.
                    _c = _gp.rung_cents_or_none(r, lineup)
                    if _c is None:
                        r['pay_summary'] = _gp.PAY_TBD
                    else:
                        r['pay'] = cents / 100.0
                        r['pay_summary'] = f"${cents / 100.0:,.2f}"
            else:
                # One formatting of a range for the whole product:
                # gig_pay.range_text. This branch used to render
                # "$200–$400" -- no decimals, no spaces -- while the modal
                # and the emails rendered "$200.00 – $400.00", so the same
                # gig quoted two different-looking figures depending on
                # which surface you were standing on.
                r['pay_summary'] = _gp.range_text(r) or f"${low / 100.0:,.2f}"
            r['is_door_deal'] = slot_has_door_terms(r)
            continue
        if r.get('pay_summary'):
            continue
        r['pay_summary'] = format_pay_summary_with_sign(r)
        # Convenience boolean for frontend
        if 'is_door_deal' not in r:
            r['is_door_deal'] = slot_has_door_terms(r)
    return rows


def _get_flyer_helpers():
    """Lazy import to avoid circular/load-order issues"""
    try:
        from backend.routes.flyers import auto_create_flyer, auto_update_flyer_artist
        return auto_create_flyer, auto_update_flyer_artist
    except Exception:
        return (lambda *a, **kw: None), (lambda *a, **kw: None)


def _delete_flyer_if_no_bookings_remain(db, gig_id: int, cancelled_artist_id=None):
    """Delete the gig-specific flyer ONLY if the gig has zero booked artists left.

    Rationale: for multi-slot gigs, the venue may have invested time creating a
    custom flyer with multiple artist images/details. If only ONE slot is
    cancelled (other slots still booked), we preserve the flyer so the venue
    doesn't lose that work. We only delete when the gig is fully open again.

    When the flyer is PRESERVED and `cancelled_artist_id` is provided, also
    strip any logo objects tagged with that artist's id — leaves the rest of
    the venue's design work intact.

    Called from all cancel paths in this file. Single-slot gigs naturally hit
    this when their one booked slot is cancelled (count drops to zero).
    """
    try:
        # Count slots that still have an artist booked
        # (status='booked' is the canonical "an artist is committed" state).
        booked_count = db.execute(
            text("""
                SELECT COUNT(*) FROM gig_slots
                WHERE gig_id = :gid
                  AND artist_id IS NOT NULL
                  AND status = 'booked'
            """),
            {"gid": gig_id}
        ).scalar() or 0

        if booked_count == 0:
            db.execute(
                text("DELETE FROM flyers WHERE gig_id = :gid AND is_template = 0"),
                {"gid": gig_id}
            )
            db.commit()
            logger.info(f"[FLYER] Deleted gig-specific flyer for gig {gig_id} (no bookings remain)")
        else:
            logger.info(f"[FLYER] Preserved flyer for gig {gig_id} ({booked_count} booked slot(s) remain)")
            # FIX (May 2026): strip the cancelled artist's logo from the preserved flyer.
            if cancelled_artist_id:
                _remove_artist_logo_from_flyer(db, gig_id, int(cancelled_artist_id))
    except Exception as _fe:
        logger.warning(f"[FLYER] _delete_flyer_if_no_bookings_remain failed for gig {gig_id}: {_fe}")
        # 2026-12-17: let the write lock go. This helper returns into
        # `cancel_slot` / `cancel_gig` / `delete_gig_with_slots`, every one of
        # which then SENDS -- and `_log_email` opens its own SessionLocal per
        # message, so a lock still held here blocks it for the full 10s
        # busy_timeout and loses the row. The window escaping into the CALLER
        # is why a sweep scoped to one function cannot see this shape.
        #
        # Commit first, rollback only as the fallback: the success path above
        # commits unconditionally, so it already makes the caller's pending
        # work durable. Rolling back here would discard what succeeding would
        # have kept -- an asymmetry between the two paths is its own bug.
        try:
            db.commit()
        except Exception:
            db.rollback()


def _remove_artist_logo_from_flyer(db, gig_id: int, artist_id: int):
    """Remove a specific artist's logo objects from the gig's flyer canvas.

    FIX (May 2026): when a multi-slot gig has one slot cancelled and the flyer
    is preserved (because other slots remain booked), the cancelled artist's
    logo would otherwise still appear on the flyer. The frontend tags each
    artist-specific logo with `_tplArtistId` when added via the picker. This
    helper strips out objects matching the cancelled artist_id, leaving the
    rest of the venue's design work intact.

    No-op if no flyer exists for this gig, or if the flyer's canvas_data has
    no objects tagged with this artist_id.
    """
    try:
        row = db.execute(
            text("SELECT id, canvas_data FROM flyers WHERE gig_id = :gid AND is_template = 0 LIMIT 1"),
            {"gid": gig_id}
        ).mappings().first()
        if not row or not row["canvas_data"]:
            return  # No flyer, nothing to strip

        import json as _json
        try:
            canvas = _json.loads(row["canvas_data"])
        except Exception:
            return  # Malformed JSON — leave alone

        objects = canvas.get("objects") if isinstance(canvas, dict) else None
        if not isinstance(objects, list):
            return

        before = len(objects)
        # Keep objects that are NOT tagged with this artist_id
        kept = [o for o in objects if not (
            isinstance(o, dict)
            and o.get("_tplArtistId") is not None
            and int(o.get("_tplArtistId")) == int(artist_id)
        )]
        removed = before - len(kept)
        if removed == 0:
            return  # Nothing to remove

        canvas["objects"] = kept
        # Also clear thumbnail_data: it's a JPEG snapshot taken at the venue's last
        # save, so it still contains the cancelled artist's logo. The public flyer
        # endpoint (gigs.py:4920) prefers thumbnail_data over canvas_data — leaving
        # the stale JPEG would render the cancelled artist on every public view
        # until the venue manually re-saves. Clearing it forces the endpoint to
        # fall through to canvas_data live rendering, which is now correct.
        db.execute(
            text("UPDATE flyers SET canvas_data = :cd, thumbnail_data = '', updated_at = CURRENT_TIMESTAMP WHERE id = :fid"),
            {"cd": _json.dumps(canvas), "fid": row["id"]}
        )
        db.commit()
        logger.info(f"[FLYER] Removed {removed} object(s) tagged artist_id={artist_id} from gig {gig_id}'s flyer (thumbnail invalidated)")
    except Exception as _e:
        logger.warning(f"[FLYER] _remove_artist_logo_from_flyer failed for gig {gig_id} artist {artist_id}: {_e}")
        # Same as the helper above: this returns into cancel paths that send.
        try:
            db.commit()
        except Exception:
            db.rollback()

def _needs_pw():
    """Does the live transport need an SMTP password? See
    email_service.transport_needs_password -- False whenever the
    Zoho Mail HTTPS API is configured, which is production."""
    try:
        from backend.email_service import transport_needs_password
        return transport_needs_password()
    except Exception:
        return True

logger = logging.getLogger("gigsfill.gigs")

# Who is on a gig -- all of them. See services/gig_artists.py.
from backend.services import gig_artists as _ga

def _record_artist_cancellation(db, gig_id, artist_id, cancelled_by=None):
    """Audit fix (May 2026 part 9): track every cancellation in gig_cancelled_artists
    so the blast filter can exclude ALL previously-cancelled artists. Also writes the
    legacy gigs.last_cancelled_artist_id (which only retains the most-recent canceller —
    insufficient for multi-slot gigs where multiple artists may have cancelled the same gig).

    `cancelled_by` ('artist' | 'venue' | 'expired' | None) — 2026-12-22. This table
    records BOTH directions on purpose: the venue-cancels branch below
    writes it so the re-blast does not reach the act just taken off the
    night. For the blast filter that is exactly right and the direction
    does not matter; for anything that puts a SENTENCE on screen it is
    the whole question, because "the artist cancelled" about a night the
    venue called off is a false mark on a real act's reliability. Every
    call site passes it; None is reserved for a row written before the
    column existed, and `services/venue_artist_log` words those
    neutrally rather than guessing.
    """
    if not gig_id or not artist_id:
        return
    # 'expired' is the contract-hold lapse in
    # `contracts._cleanup_expired_holds_impl`: the act was never booked
    # and never cancelled, the hold simply ran out. It is kept apart from
    # 'artist' because "they cancelled on me" and "they never got round
    # to signing" are different complaints, and the venue's notes screen
    # prints both.
    if cancelled_by not in ("artist", "venue", "expired", None):
        cancelled_by = None
    try:
        db.execute(
            text("UPDATE gigs SET last_cancelled_artist_id = :aid WHERE id = :gid"),
            {"aid": artist_id, "gid": gig_id}
        )
        # Idempotent insert — UNIQUE(gig_id, artist_id) blocks duplicates.
        # A second cancellation of the same pair keeps the FIRST row's
        # attribution; that is the honest answer, since the earlier event
        # is the one the row is dated by.
        try:
            db.execute(
                text("INSERT INTO gig_cancelled_artists (gig_id, artist_id, cancelled_by) "
                     "VALUES (:gid, :aid, :by)"),
                {"gid": gig_id, "aid": artist_id, "by": cancelled_by}
            )
        except Exception:
            # Duplicate or backfill conflict — safe to ignore
            pass
    except Exception as _rae:
        logger.warning(f"_record_artist_cancellation failed for gig {gig_id} artist {artist_id}: {_rae}")


def _get_effective_pay(db, venue_id, artist_id, published_pay):
    """Return effective pay: published pay or the venue's per-artist preferred override
    (whichever is higher when an override is set).

    The override only applies when the relationship is 'approved' — a pending request,
    a denied row, a revoked row (which still carries the old override columns), or no
    row at all all fall back to published_pay.
    """
    pay = float(published_pay or 0)
    if not artist_id:
        return pay
    override = db.execute(
        text("SELECT pay_dollars_override, pay_cents_override FROM preferred_artists WHERE venue_id = :vid AND artist_id = :aid AND status = 'approved'"),
        {"vid": venue_id, "aid": artist_id}
    ).mappings().first()
    if override and override.get("pay_dollars_override") is not None:
        override_pay = float(override["pay_dollars_override"]) + float(override.get("pay_cents_override") or 0) / 100
        if override_pay > pay:
            pay = override_pay
    return pay


def _venue_absorbs_artist_fee(db, venue_id) -> bool:
    """Has this venue opted to cover the artist's share of the platform fee?

    Venue-elected (venues.absorbs_artist_fee), unlike
    venue_payment_overrides.fee_pct_override which is an admin tool for
    RAISING a venue's rate. This one only ever moves cost off the artist:
    when on, the effective split for this venue becomes 'venue_only'
    regardless of the platform-wide platform_fee_split. The platform's
    total take is unchanged — only who pays it moves.

    Defaults to False on any error: failing closed here means the artist
    pays their normal share rather than the venue being silently billed
    for something they didn't elect.
    """
    if not venue_id:
        return False
    try:
        row = db.execute(
            text("SELECT absorbs_artist_fee FROM venues WHERE id = :vid"),
            {"vid": venue_id},
        ).mappings().first()
        return bool(row and int(row.get("absorbs_artist_fee") or 0))
    except Exception:
        return False


def _apply_fee_split(total_fee_cents: int, fee_split: str, venue_absorbs: bool,
                     _settings: dict = None):
    """Split a total fee into (venue_fee, artist_fee) in integer cents.

    Single source of truth for the split so the booking path and the
    recompute path can't drift apart. `venue_absorbs` wins over whatever
    the platform-wide split says — a venue that elected to cover the
    artist's share covers it even if the platform default later changes.

    Integer division with the remainder going to the venue matches the
    existing production behavior (`total // 2` then `total - venue`).
    """
    from backend.services import platform_fees
    # Callers that hand over the live settings get the two-sided percentages.
    # Callers that only know the legacy mode still get the legacy behavior:
    # split_total cares about the ratio, so venue_only resolves to (10, 0) and
    # puts everything on the venue exactly as before.
    settings_for_split = _settings if _settings else {"platform_fee_split": fee_split}
    venue_pct, artist_pct = platform_fees.resolve_percents(settings_for_split)
    return platform_fees.split_total(total_fee_cents, venue_pct, artist_pct,
                                     venue_absorbs)


def _recompute_gig_fees(db, gig_id):
    """
    Recompute the parent venue_charge and all artist_payout children for a gig
    based on currently-booked slots and current platform settings.

    Fee model (gig-level, not per-slot):
      - total_fee = max(SUM(slot pays) * platform_fee_percent, platform_min_fee)
        — applied ONCE for the gig, not separately for each slot
      - Split per platform_fee_split into venue_fee + artist_fee
      - artist_fee distributed PROPORTIONALLY by each artist's pay (so every
        artist nets the same % of their gig pay)
      - Integer-cents math; rounding remainder absorbed by the last child so
        sums tie exactly

    Guards:
      - No-op if parent is past 'scheduled' status (real money has moved
        or is committed — recomputing would corrupt accounting)
      - No-op if no active children (caller is expected to delete the parent)

    Caller is responsible for db.commit().
    """
    parent = db.execute(
        text("""SELECT id, status, COALESCE(venue_absorbed_artist_fee, 0) AS absorbs
                FROM transactions
                WHERE gig_id = :gid
                  AND transaction_type = 'venue_charge'
                  AND status NOT IN ('payment_cancelled')"""),
        {"gid": gig_id}
    ).mappings().first()
    if not parent:
        return
    if parent["status"] != "scheduled":
        # Audit fix #13 (May 2026): log the skip so future incidents leave a
        # trail. Silent skip is intentional safety (real money has moved or is
        # committed) but if a recompute is REQUESTED on a charged/paid parent,
        # something upstream may be wrong (e.g. cancel triggered after charge).
        logger.warning(
            f"[FEES] _recompute_gig_fees skipped for gig {gig_id}: parent txn {parent['id']} "
            f"status={parent['status']!r} (only 'scheduled' is recomputable)"
        )
        return

    children = db.execute(
        text("""SELECT id, artist_id, amount_cents,
                       COALESCE(pro_license_deduction_cents, 0) AS pro_ded
                FROM transactions
                WHERE parent_transaction_id = :pid
                  AND transaction_type = 'artist_payout'
                  AND status NOT IN ('payment_cancelled')
                ORDER BY id"""),
        {"pid": parent["id"]}
    ).mappings().all()
    if not children:
        return

    total_amount = sum(c["amount_cents"] or 0 for c in children)
    if total_amount <= 0:
        return
    # The fee rate applies to the night's posted pay. Each child's
    # `amount_cents` is already NET of the venue's PRO license recovery, so
    # the snapshot beside it is added back here -- which is the whole
    # reason that column is on the row and not merely in a tooltip. This
    # path also serves the DOOR settle, where the deduction is taken
    # against the settled gross, so both routes agree without a second
    # copy of the rule.
    total_pro_deduction = sum(int(c["pro_ded"] or 0) for c in children)

    settings = {}
    for r in db.execute(
        text("SELECT setting_key, setting_value FROM platform_settings WHERE setting_key IN ('platform_fee_venue_percent', 'platform_fee_artist_percent', 'platform_fee_percent', 'platform_fee_split', 'platform_min_fee', 'platform_max_fee', 'platform_fee_tiers', 'platform_fee_min_margin', 'stripe_processing_fee_percent', 'stripe_per_transaction_fee', 'stripe_connect_fee_percent', 'stripe_connect_per_payout_fee')")
    ).fetchall():
        settings[r[0]] = r[1]
    # None = use the configured schedule (tiers, else the flat percent).
    # Only a per-venue override replaces it, below.
    fee_pct       = None
    # Per-venue fee_pct override — must mirror _create_booking_transaction
    # so settle/recompute uses the same rate as booking. Look up the venue
    # from the parent transaction's gig.
    try:
        _vid_row = db.execute(
            text("SELECT venue_id FROM gigs WHERE id = :gid"), {"gid": gig_id}
        ).mappings().first()
        if _vid_row:
            _ov = db.execute(
                text("SELECT fee_pct_override FROM venue_payment_overrides WHERE venue_id = :vid"),
                {"vid": _vid_row["venue_id"]}
            ).mappings().first()
            if _ov and _ov.get("fee_pct_override") is not None:
                fee_pct = float(_ov["fee_pct_override"]) / 100
    except Exception:
        pass
    fee_split     = settings.get('platform_fee_split', 'split')
    from backend.services import platform_fees

    # Single entry point: tier schedule (or flat percent) -> min/max
    # bounds -> the cost backstop that stops a booking losing money.
    # See the module docstring in services/platform_fees.py.
    total_fee = platform_fees.gross_fee_cents(
        total_amount, settings, fee_pct=fee_pct,
        basis_cents=total_amount + total_pro_deduction)
    # Read the venue's fee-absorption election from the PARENT ROW's
    # snapshot, not from venues.absorbs_artist_fee. Adding a slot to an
    # existing gig recomputes the whole gig's fees — if we re-read the live
    # flag here, a venue that toggled it off after the first booking would
    # retroactively push the fee back onto artists who were already booked
    # under the "venue covers it" promise.
    venue_fee_total, artist_fee_total = _apply_fee_split(
        total_fee, fee_split, bool(parent["absorbs"]), settings
    )

    venue_charge_total = total_amount + venue_fee_total

    db.execute(
        text("""UPDATE transactions
                SET amount_cents = :am,
                    venue_charge_cents = :vc,
                    commission_cents = :cm
                WHERE id = :pid"""),
        {"am": total_amount, "vc": venue_charge_total, "cm": total_fee, "pid": parent["id"]}
    )

    # Snapshot pre-existing child amounts so we can log any material changes
    # for audit visibility (May 2026 part 9 audit). A new slot booking on an
    # existing gig recomputes the whole-gig fee proportionally; existing
    # artists may see their netted payout shift by a few cents from rounding,
    # or by a non-trivial amount if min-fee crossed a threshold. Log so we
    # can answer "why did my pay change" from a single grep.
    _prior_children = {c["id"]: int(c["amount_cents"] or 0) for c in children}
    _prior_payouts = {}
    for _pc in db.execute(
        text("""SELECT id, artist_payout_cents, commission_cents FROM transactions
                WHERE parent_transaction_id = :pid AND transaction_type = 'artist_payout'"""),
        {"pid": parent["id"]}
    ).mappings().all():
        _prior_payouts[_pc["id"]] = (int(_pc["artist_payout_cents"] or 0),
                                     int(_pc["commission_cents"] or 0))

    # Distribute artist_fee_total proportionally by pay; remainder lands on the last child
    # so the children's commission_cents and artist_fee allocations sum exactly.
    artist_fee_assigned = 0
    commission_assigned = 0
    n = len(children)
    for i, c in enumerate(children):
        if i < n - 1:
            this_artist_fee  = (artist_fee_total * c["amount_cents"]) // total_amount
            this_commission  = (total_fee        * c["amount_cents"]) // total_amount
        else:
            this_artist_fee  = artist_fee_total - artist_fee_assigned
            this_commission  = total_fee        - commission_assigned
        artist_fee_assigned += this_artist_fee
        commission_assigned += this_commission
        artist_payout = max(0, c["amount_cents"] - this_artist_fee)
        prior = _prior_payouts.get(c["id"], (None, None))
        if prior[0] is not None and (prior[0] != artist_payout or prior[1] != this_commission):
            logger.info(
                f"[FEES] gig {gig_id} child txn {c['id']} (artist {c['artist_id']}) re-rated: "
                f"payout ${prior[0]/100:.2f}→${artist_payout/100:.2f}, "
                f"commission ${prior[1]/100:.2f}→${this_commission/100:.2f}"
            )
        db.execute(
            text("UPDATE transactions SET commission_cents = :cm, artist_payout_cents = :ap WHERE id = :cid"),
            {"cm": this_commission, "ap": artist_payout, "cid": c["id"]}
        )

    logger.info(
        f"[gig {gig_id}] recomputed fees: pay=${total_amount/100:.2f}, "
        f"fee=${total_fee/100:.2f}, venue charged=${venue_charge_total/100:.2f}, "
        f"artists={n}"
    )


def _flag_zero_pay_booking(db, venue_id, gig_id, artist_id, slot_id, reason):
    """Record a $0-pay booking event for off-platform-pay detection.

    Triggered when a venue books an artist with amount_cents=0 — either
    flat-pay $0 or a pure-door deal (guarantee_cents=0, door_pct>0)
    that may never be settled (so the artist's real pay is happening
    off-platform via cash at the gig).

    GigsFill still earns the platform_min_fee, so this isn't blocked —
    but repeated $0 bookings from the same venue suggest the venue is
    routing real pay off-site, and admin should know. We:
      1. Bump the venue's zero_pay_booking_count + last_zero_pay_at.
      2. Insert one in-app notification per admin user so the activity
         shows up in their notifications feed.
      3. logger.info for the audit trail.
    Admin can then bump venue_payment_overrides.fee_pct_override to
    recoup the lost percentage on this venue's future bookings.

    Caller is responsible for db.commit().
    """
    try:
        # Upsert the override row's counter — venue_payment_overrides has
        # a UNIQUE(venue_id) constraint. Try update first, then insert if
        # no row exists (portable across SQLite + Postgres without needing
        # ON CONFLICT syntax differences).
        from datetime import datetime as _dt
        _now = _dt.utcnow()
        _r = db.execute(
            text("""UPDATE venue_payment_overrides
                    SET zero_pay_booking_count = COALESCE(zero_pay_booking_count, 0) + 1,
                        last_zero_pay_at = :now
                    WHERE venue_id = :vid"""),
            {"vid": venue_id, "now": _now}
        )
        if (_r.rowcount or 0) == 0:
            db.execute(
                text("""INSERT INTO venue_payment_overrides
                        (venue_id, payments_suspended, zero_pay_booking_count, last_zero_pay_at, notes)
                        VALUES (:vid, 0, 1, :now, :note)"""),
                {"vid": venue_id, "now": _now,
                 "note": "Auto-created on first zero-pay booking flag"}
            )

        # Look up venue name + artist name for the notification body.
        _v = db.execute(
            text("SELECT venue_name FROM venues WHERE id = :vid"), {"vid": venue_id}
        ).mappings().first()
        _a = db.execute(
            text("SELECT name FROM artists WHERE id = :aid"), {"aid": artist_id}
        ).mappings().first()
        _vname = (_v and _v.get("venue_name")) or f"Venue #{venue_id}"
        _aname = (_a and _a.get("name")) or f"Artist #{artist_id}"

        # Get current count for the notification message.
        _cnt = db.execute(
            text("SELECT zero_pay_booking_count FROM venue_payment_overrides WHERE venue_id = :vid"),
            {"vid": venue_id}
        ).scalar() or 1

        # Notify every admin user (is_admin is TEXT in this codebase).
        # Use the canonical check: LOWER(is_admin) IN ('true','1').
        _admins = db.execute(
            text("""SELECT id FROM users
                    WHERE LOWER(COALESCE(CAST(is_admin AS TEXT), 'false')) IN ('true','1')""")
        ).mappings().all()
        try:
            from backend.services.notification_service import create_notification
            for _au in _admins:
                create_notification(
                    db,
                    user_id=_au["id"],
                    notification_type="admin_zero_pay_booking",
                    title=f"⚠ Zero-pay booking at {_vname}",
                    message=(
                        f"{_vname} just booked {_aname} for ${0.00:.2f} "
                        f"({reason}). This venue's running count: {_cnt}. "
                        f"GigsFill will still collect the platform minimum fee, "
                        f"but real pay may be flowing off-platform. "
                        f"Consider raising this venue's fee_pct_override."
                    ),
                    gig_id=gig_id,
                    venue_id=venue_id,
                    artist_id=artist_id,
                    entity_type="admin"
                )
        except Exception as _ne:
            logger.warning(f"[ZERO_PAY_FLAG] notification dispatch failed: {_ne}")

        logger.info(
            "[ZERO_PAY_FLAG] venue=%s artist=%s gig=%s slot=%s reason=%s count=%d",
            venue_id, artist_id, gig_id, slot_id, reason, _cnt
        )
    except Exception as e:
        # Never block the booking itself if the flagging plumbing fails.
        logger.warning(f"[ZERO_PAY_FLAG] tracking failed for venue {venue_id}: {e}", exc_info=True)


def _create_booking_transaction(db, gig_id, venue_id, artist_id, pay_amount, gig_date,
                                slot_id=None, assume_full_service=False):
    """
    Create/update transaction records when a slot is booked.

    MODEL:
    - Multi-slot gig: one 'venue_charge' parent transaction, plus one
      'artist_payout' child per booked artist. After insert/update, the parent
      and ALL children are normalized by _recompute_gig_fees() so the platform
      fee is computed once at the gig level and split proportionally — not
      per-slot (which double-applied the min-fee).
    - Single-slot gig: same shape (parent + 1 child); recompute is a no-op
      since the gig-level math equals the per-slot math when there's one slot.
    """
    try:
        # Door-deal defensive: if this slot is a door deal, the canonical
        # booking-time charge is the GUARANTEE in cents, regardless of
        # what pay_amount the caller passed or what gs.pay happens to be.
        # The door % share gets added at /settle (door_settle.py) by
        # bumping this scheduled transaction's amount_cents before the
        # payout scheduler actually runs the Stripe charge. Without this
        # check, a stale gs.pay (or a wrong pay_amount handed in) could
        # over- or under-charge for door deals; this anchors the booking
        # row to the deal's intent.
        _is_door_booking = False
        if slot_id:
            _deal_row = db.execute(
                text("SELECT deal_type, guarantee_cents FROM gig_slots WHERE id = :sid"),
                {"sid": slot_id}
            ).mappings().first()
            if _deal_row and (_deal_row.get("deal_type") or "").lower() == "door":
                _is_door_booking = True
                _g_cents = int(_deal_row.get("guarantee_cents") or 0)
                pay_amount = _g_cents / 100.0
                # Skip override application for door deals — overrides are
                # for raising flat pay; the door guarantee is the contract.
            else:
                pay_amount = _get_effective_pay(db, venue_id, artist_id, pay_amount)
        else:
            pay_amount = _get_effective_pay(db, venue_id, artist_id, pay_amount)

        # ── Public performance licensing recovery (2026-12-23) ───────────
        # The venue's PRO license share comes off the act's pay HERE, after
        # the preferred-artist override has raised the floor and before
        # `amount_cents` is computed -- which makes it exactly equivalent to
        # the venue having posted a lower figure, so the platform fee, the
        # venue's charge, the payout, `_recompute_gig_fees` and the 1099 are
        # all coherent with no second money path. See
        # `services/pro_license.py` for why it is not routed as a credit.
        #
        # A door slot takes nothing here: its guarantee is the booking
        # figure and its real pay arrives with the receipts, so the
        # deduction belongs to `/settle`. `pro_license` falls CLOSED, so a
        # failed lookup leaves the pay alone.
        _pro_deduction_cents = 0
        try:
            if not _is_door_booking:
                from backend.services import pro_license as _prol
                _pro_deduction_cents = _prol.deduction_cents(
                    db, gig_id, venue_id, int(round(float(pay_amount or 0) * 100))
                )
                if _pro_deduction_cents > 0:
                    pay_amount = (
                        int(round(float(pay_amount) * 100)) - _pro_deduction_cents
                    ) / 100.0
                    logger.info(
                        "[PRO_LICENSE] gig=%s artist=%s venue=%s deduction=%sc "
                        "net_pay=%.2f", gig_id, artist_id, venue_id,
                        _pro_deduction_cents, pay_amount
                    )
        except Exception as _pro_err:
            _pro_deduction_cents = 0
            logger.warning(
                "[PRO_LICENSE] deduction skipped for gig %s artist %s: %s",
                gig_id, artist_id, _pro_err
            )

        # Check if venue is on free trial — Stripe charge is skipped (free trial
        # venues pay artists directly), but we still record a 'free_trial' audit
        # row so analytics joining gigs ⨝ transactions don't treat free-trial
        # gigs as missing data. The row carries amount_cents so reporting can
        # still show "what would have been charged" for free-trial bookings.
        free_trial = db.execute(
            text("SELECT payments_suspended, billing_mode "
                 "FROM venue_payment_overrides WHERE venue_id = :vid"),
            {"vid": venue_id}
        ).mappings().first()
        # `assume_full_service` is set by the reconciliation sweep, which
        # rebuilds a booking whose venue was self-pay when it was booked and
        # full service by the time the gig ended (2026-11-12: the arrangement
        # in force at gig END governs, so a switch during the day has to be
        # honoured in both directions). It must NOT consult the override row,
        # because the override row is exactly what has changed.
        if not assume_full_service and free_trial and free_trial["payments_suspended"]:
            try:
                _ft_amt = int(float(pay_amount or 0) * 100)
                # Self-pay venues sit on this same branch — no money moves for
                # the gig — but unlike a free trial they owe a platform fee for
                # the booking tools. Accrue it on the audit row rather than
                # charging a card, so the fees can be billed in one go instead
                # of paying Stripe's 30c fixed fee once per booking.
                _self_pay = (free_trial["billing_mode"] or "").strip().lower() == "self_pay"
                _sp_fee = 0
                if _self_pay:
                    from backend.services import platform_fees as _spf
                    _sp_settings = {}
                    for _r in db.execute(text(
                        "SELECT setting_key, setting_value FROM platform_settings "
                        "WHERE setting_key IN ('self_pay_fee_type','self_pay_flat_fee',"
                        "'self_pay_fee_percent','platform_min_fee')")).fetchall():
                        _sp_settings[_r[0]] = _r[1]
                    # On the posted pay, not the net -- same rule as the
                    # full-service fee above. A percentage self-pay fee
                    # would otherwise shrink because the venue recovered
                    # its own license cost from the act.
                    _sp_fee = _spf.self_pay_fee_cents(
                        _ft_amt + (_pro_deduction_cents or 0), _sp_settings)
                _venue_user = db.execute(text("SELECT user_id FROM venues WHERE id = :vid"), {"vid": venue_id}).mappings().first()
                _artist_user = db.execute(text("SELECT user_id FROM artists WHERE id = :aid"), {"aid": artist_id}).mappings().first()
                if _venue_user and _artist_user:
                    db.execute(
                        text("""
                            INSERT INTO transactions
                                (gig_id, from_user_id, to_user_id, artist_id,
                                 amount_cents, venue_charge_cents, artist_payout_cents, commission_cents,
                                 credit_card_fee_cents, payment_method_type, status,
                                 created_at, notes, transaction_type,
                                 pro_license_deduction_cents)
                            VALUES
                                (:gig_id, :from_uid, :to_uid, :artist_id,
                                 :amount, :vcharge, :amount, :fee,
                                 0, :pmethod, :status,
                                 :now, :notes, :ttype,
                                 :pro_deduction)
                        """),
                        {
                            "gig_id": gig_id,
                            "from_uid": _venue_user["user_id"],
                            "to_uid": _artist_user["user_id"],
                            "artist_id": artist_id,
                            "amount": _ft_amt,
                            # venue_charge_cents is what will eventually be
                            # billed — for self-pay that is the FEE ALONE,
                            # never the gig pay, which the venue hands over
                            # itself. A free trial accrues nothing.
                            "vcharge": _sp_fee if _self_pay else 0,
                            "fee": _sp_fee,
                            "pmethod": "self_pay" if _self_pay else "free_trial",
                            "status": "fee_accrued" if _self_pay else "free_trial",
                            "ttype": "self_pay_fee" if _self_pay else "free_trial",
                            "now": _utcnow_naive(),
                            "notes": (
                                f"Self-pay booking — venue {venue_id} pays artist "
                                f"directly; platform fee ${_sp_fee / 100:.2f} accrued"
                                if _self_pay else
                                f"Free-trial booking — venue {venue_id} pays artist directly"
                            ),
                            # The venue pays the act directly on this
                            # branch, so the deduction is between the two of
                            # them -- but `_ft_amt` above is already net of
                            # it and the act's Payments tab reads this row,
                            # so the figure still has to be explainable.
                            "pro_deduction": _pro_deduction_cents or None,
                        }
                    )
                    db.commit()
            except Exception as _ft_err:
                # Release the SQLite write lock the failed INSERT is still
                # holding. SQLAlchemy does NOT invalidate the transaction on a
                # statement error — the session stays usable for reads and a
                # later commit() still succeeds — so without this rollback the
                # write lock is held for the REST of the request, and every
                # subsequent write on another connection burns the full
                # busy_timeout (10s, db.py:83) and then fails. On the
                # countersign path the two booking emails follow, each logging
                # through _log_email's own short-lived session: 2026-12-07
                # 00:39 cost the venue 21 seconds and lost both email_log rows.
                # Nothing of the caller's is discarded — all six
                # _create_booking_transaction call sites have committed (or
                # only read) before reaching here, and this function already
                # commits on its success paths.
                try:
                    db.rollback()
                except Exception:
                    pass
                logger.warning(f"[FREE_TRIAL] could not record audit row: {_ft_err}")
            if (free_trial["billing_mode"] or "").strip().lower() == "self_pay":
                logger.info(
                    f"SKIPPED Stripe transaction: venue {venue_id} is SELF-PAY — pays "
                    f"artist directly; platform fee accrued (audit row inserted)")
            else:
                logger.info(f"SKIPPED Stripe transaction: venue {venue_id} is on free trial — direct payment (audit row inserted)")
            return

        # Read platform settings (Test Mode removed Jul 1 2026 — no longer
        # reads `payments_enabled`; every booking writes status='scheduled').
        settings = {}
        for r in db.execute(
            text("SELECT setting_key, setting_value FROM platform_settings WHERE setting_key IN ('platform_fee_venue_percent', 'platform_fee_artist_percent', 'platform_fee_percent', 'platform_fee_split', 'platform_min_fee', 'platform_max_fee', 'platform_fee_tiers', 'platform_fee_min_margin', 'stripe_processing_fee_percent', 'stripe_per_transaction_fee', 'stripe_connect_fee_percent', 'stripe_connect_per_payout_fee', 'payment_processing_hour')")
        ).fetchall():
            settings[r[0]] = r[1]

        # None = use the configured schedule (tiers, else flat percent).
        # Only a per-venue override replaces it, below.
        fee_pct       = None
        # Per-venue fee_pct override — admin tool. When set, the venue
        # pays the override rate instead of the platform default. Used
        # to recoup lost revenue from venues that route real pay off-
        # platform via $0 listings ($0 flat / $0-guarantee door deals
        # are flagged by _flag_zero_pay_booking below; admin can then
        # bump THIS venue's percentage in venue_payment_overrides.fee_pct_override).
        try:
            _ov = db.execute(
                text("SELECT fee_pct_override FROM venue_payment_overrides WHERE venue_id = :vid"),
                {"vid": venue_id}
            ).mappings().first()
            if _ov and _ov.get("fee_pct_override") is not None:
                fee_pct = float(_ov["fee_pct_override"]) / 100
        except Exception:
            pass
        fee_split     = settings.get('platform_fee_split', 'split')
        tx_status     = 'scheduled'
        from backend.services import platform_fees

        amount_cents = int(float(pay_amount or 0) * 100)
        # Pure-door deals (guarantee_cents=0, door_pct>0) legitimately
        # book at $0 — the artist's pay is determined entirely by door
        # receipts settled after the show. Without this carve-out the
        # `<= 0` short-circuit would skip transaction creation, and
        # /api/gigs/{id}/slots/{sid}/settle would later find no row to
        # bump → the artist would receive no platform payout.
        # Detect by re-reading the slot's deal columns when slot_id is
        # known. Flat-pay $0 rows are still skipped (no booking should
        # truly be free for the venue under flat terms).
        _is_door_zero = False
        if slot_id and amount_cents <= 0:
            try:
                _dz = db.execute(
                    text("SELECT deal_type, door_pct FROM gig_slots WHERE id = :sid"),
                    {"sid": slot_id}
                ).mappings().first()
                if _dz and (_dz.get("deal_type") or "").lower() == "door" and int(_dz.get("door_pct") or 0) > 0:
                    _is_door_zero = True
            except Exception:
                pass
        if amount_cents < 0 or (amount_cents == 0 and not _is_door_zero):
            return

        # Flag $0 bookings — flat-pay $0 OR pure-door (no guarantee, % door)
        # both leave GigsFill collecting only the platform minimum fee. Real
        # pay may be flowing off-platform via cash at the gig. The flag
        # bumps a per-venue counter and pings admin so persistent offenders
        # can have their fee_pct_override raised manually.
        if amount_cents == 0:
            _reason = "pure-door, no guarantee" if _is_door_zero else "flat $0 pay"
            _flag_zero_pay_booking(db, venue_id, gig_id, artist_id, slot_id, _reason)

        # Per-artist fee calculation. The venue's "we cover the artist's
        # share" election is resolved HERE, at booking time, and snapshotted
        # onto the transaction below — never re-read at payout, or a venue
        # could advertise it, win the booking, then toggle it off before
        # the payout fires.
        _venue_absorbs = _venue_absorbs_artist_fee(db, venue_id)
        # The RATE applies to the night's posted pay, not to what is left
        # after the venue recovers its PRO license share (2026-12-23, the
        # owner: *"fix the platform fee, this should be taken from entire
        # gig pay, not less their license fees"*). That deduction is an
        # arrangement between the venue and the act about who carries a
        # cost the venue already owed -- it is not a discount on the
        # booking. `amount_cents` is still the money that moves, which is
        # what the payout, the charge and the cost backstop all read.
        total_fee_cents = platform_fees.gross_fee_cents(
            amount_cents, settings, fee_pct=fee_pct,
            basis_cents=amount_cents + (_pro_deduction_cents or 0))
        venue_fee, artist_fee = _apply_fee_split(total_fee_cents, fee_split,
                                                 _venue_absorbs, settings)

        artist_payout_cents = max(0, amount_cents - artist_fee)  # never negative

        # User IDs
        venue_user  = db.execute(text("SELECT user_id FROM venues WHERE id = :vid"),   {"vid": venue_id}).mappings().first()
        artist_user = db.execute(text("SELECT user_id FROM artists WHERE id = :aid"),  {"aid": artist_id}).mappings().first()
        if not venue_user or not artist_user:
            logger.info(f"SKIPPED no user: gig={gig_id}, venue_id={venue_id}, artist_id={artist_id}")
            return

        # Payout date: day after gig at platform_payout_hour, in venue's local tz, stored as naive UTC.
        # Per-venue tz is required so a NY venue's 5pm fires at 21:00 UTC and a CA venue's 5pm
        # fires at 00:00 UTC, instead of all venues firing at 17:00 in the platform tz.
        # See doc Changelog 2026-05-04 (original fix) and 2026-05-07 (regression + re-fix).
        if gig_date:
            from backend.utils import get_venue_timezone_str
            from zoneinfo import ZoneInfo
            payout_hour = int(settings.get('payment_processing_hour') or 17)
            venue_tz_str = get_venue_timezone_str(db, venue_id)
            gig_date_obj = datetime.strptime(str(gig_date)[:10], "%Y-%m-%d").date()
            local_dt = datetime.combine(
                gig_date_obj + timedelta(days=1),
                datetime.min.time().replace(hour=payout_hour),
            ).replace(tzinfo=ZoneInfo(venue_tz_str))
            payout_date = local_dt.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
        else:
            payout_date  = _utcnow_naive() + timedelta(days=2)

        # Check whether other slots on this gig already have transactions
        existing_charge = db.execute(
            text("SELECT id, amount_cents, venue_charge_cents, commission_cents FROM transactions WHERE gig_id = :gid AND transaction_type = 'venue_charge' AND status NOT IN ('payment_cancelled')"),
            {"gid": gig_id}
        ).mappings().first()

        # Check for duplicate artist payout
        existing_payout = db.execute(
            text("SELECT id FROM transactions WHERE gig_id = :gid AND artist_id = :aid AND transaction_type IN ('artist_payout', 'single') AND status NOT IN ('payment_cancelled')"),
            {"gid": gig_id, "aid": artist_id}
        ).mappings().first()
        if existing_payout:
            logger.info(f"SKIPPED duplicate payout: gig={gig_id}, artist={artist_id}")
            return

        if existing_charge:
            # ── Multi-slot: parent already exists; values will be normalized by
            # _recompute_gig_fees() after the new child is inserted below. ──
            #
            # Audit fix (Jun 2026): refuse to add a child to a parent that's
            # already past 'scheduled'/'test'. _recompute_gig_fees would
            # silently no-op for a 'charged'/'paid'/'transferred' parent
            # (it has to — money has moved), leaving the parent's total
            # short by this artist's pay AND the new child stranded outside
            # both the pending-charge and stalled-transfer queries. If the
            # stalled-transfer loop ever picks the child up it transfers
            # money the parent never raised, eating into the platform's
            # Connect balance. Bail out early with a clear error so the
            # booking gate surfaces it instead of silently ghosting.
            _parent_status = db.execute(
                text("SELECT status FROM transactions WHERE id = :pid"),
                {"pid": existing_charge["id"]}
            ).scalar()
            if _parent_status not in ("scheduled",):
                logger.error(
                    f"[BOOKING] gig {gig_id} artist {artist_id}: parent venue_charge "
                    f"#{existing_charge['id']} already in status {_parent_status!r} — "
                    f"refusing new payout child to prevent ghost transaction"
                )
                from fastapi import HTTPException as _HE
                raise _HE(409, (
                    "This gig's payment has already been processed. "
                    "Contact support to add this artist — a new charge needs to be "
                    "raised separately."
                ))
            parent_id = existing_charge["id"]
        else:
            # Check if there are already other booked slots (means this is a multi-slot gig
            # and we're adding the first transaction — or it truly is a single-slot gig).
            # We'll create a venue_charge parent regardless; if it ends up being single-slot
            # the type is updated to 'single' at the end if there's only 1 artist.
            # Jul 2026 audit fix: wrap the INSERT to catch IntegrityError
            # from the uidx_transactions_venue_charge_per_gig partial UNIQUE
            # (added in db.py). Under Postgres the post-INSERT race-loser
            # cleanup below was not atomic — two concurrent bookings could
            # both pass the existing_charge SELECT and both INSERT before
            # either committed. The UNIQUE now makes the second INSERT
            # fail; here we catch, re-read the winner, and reuse it.
            from sqlalchemy.exc import IntegrityError
            try:
                # 2026-07-25: RETURNING id inline (was: separate
                # last_insert_rowid, per-connection and vulnerable to pool
                # swaps returning a stale id from another connection).
                our_parent_id = db.execute(
                    text("""
                        INSERT INTO transactions
                            (gig_id, from_user_id, to_user_id, artist_id,
                             amount_cents, venue_charge_cents, artist_payout_cents, commission_cents,
                             credit_card_fee_cents, payment_method_type, status,
                             scheduled_process_at, created_at, notes, transaction_type,
                             venue_absorbed_artist_fee)
                        VALUES
                            (:gig_id, :from_uid, :from_uid, NULL,
                             :amount, :venue_charge, 0, :commission,
                             0, 'stripe', :status,
                             :scheduled, :now, :notes, 'venue_charge',
                             :absorbs) RETURNING id
                    """),
                    {
                        "gig_id":       gig_id,
                        "from_uid":     venue_user["user_id"],
                        "amount":       amount_cents,
                        "venue_charge": amount_cents + venue_fee,
                        "commission":   total_fee_cents,
                        "status":       tx_status,
                        "scheduled":    payout_date,
                        "now":          _utcnow_naive(),
                        "notes":        f"Gig {gig_id} — consolidated venue charge",
                        # Snapshot, not a live lookup — see the column comment
                        # in db.py. _recompute_gig_fees reads this back.
                        "absorbs":      1 if _venue_absorbs else 0,
                    }
                ).scalar()
            except IntegrityError as _uv:
                # Another concurrent booking beat us to the parent INSERT.
                # Roll back this session's dirty state and grab the winner.
                logger.warning(f"[BOOKING_RACE] gig {gig_id}: uidx blocked duplicate parent INSERT — reading winner")
                try: db.rollback()
                except Exception: pass
                _winner = db.execute(
                    text("SELECT id FROM transactions WHERE gig_id = :gid AND transaction_type = 'venue_charge' AND status NOT IN ('payment_cancelled') ORDER BY id ASC LIMIT 1"),
                    {"gid": gig_id}
                ).mappings().first()
                if not _winner:
                    logger.error(f"[BOOKING_RACE] gig {gig_id}: IntegrityError but no winner found — surfacing")
                    raise
                our_parent_id = _winner["id"]
            # Audit fix (May 2026 part 5): post-insert race-loser cleanup.
            # Two concurrent bookings on different slots of the same multi-slot
            # gig can both pass the existing_charge SELECT above and both INSERT
            # a parent venue_charge — the scheduler would then double-charge the
            # venue. Now we re-SELECT for ALL non-cancelled venue_charge rows on
            # this gig and keep only the lowest id; if our INSERT wasn't the
            # winner, we delete it and reuse the established parent.
            _all_parents = db.execute(
                text("SELECT id FROM transactions WHERE gig_id = :gid AND transaction_type = 'venue_charge' AND status NOT IN ('payment_cancelled') ORDER BY id ASC"),
                {"gid": gig_id}
            ).fetchall()
            if _all_parents and len(_all_parents) > 1:
                _canonical = _all_parents[0][0]
                if our_parent_id != _canonical:
                    logger.warning(f"[BOOKING_RACE] gig {gig_id}: lost venue_charge parent race — keeping #{_canonical}, deleting our #{our_parent_id}")
                    db.execute(text("DELETE FROM transactions WHERE id = :id AND transaction_type = 'venue_charge'"), {"id": our_parent_id})
                    parent_id = _canonical
                else:
                    parent_id = our_parent_id
            else:
                parent_id = our_parent_id
            logger.info(f"Created venue_charge txn {parent_id}: ${(amount_cents + venue_fee)/100:.2f}")

        # ── Always create an artist_payout child row ──
        # FIX (May 2026): Initial status MUST be 'scheduled', NOT 'pending_transfer'.
        # Previously this used 'pending_transfer' which is the same status the
        # scheduler's retry-stalled-transfers query looks for. Result: brand-new
        # children would get treated as "stalled" and transfer immediately on the
        # next scheduler tick — paying the artist BEFORE the venue was charged.
        # 'scheduled' = "waiting for normal processing flow"
        # 'pending_transfer' = "transfer was attempted and is awaiting retry"
        # The post-charge transfer flow (_transfer_to_artists) accepts both.
        db.execute(
            text("""
                INSERT INTO transactions
                    (gig_id, from_user_id, to_user_id, artist_id,
                     amount_cents, venue_charge_cents, artist_payout_cents, commission_cents,
                     credit_card_fee_cents, payment_method_type, status,
                     scheduled_process_at, created_at, notes,
                     transaction_type, parent_transaction_id, slot_id,
                     pro_license_deduction_cents)
                VALUES
                    (:gig_id, :from_uid, :to_uid, :artist_id,
                     :amount, 0, :artist_payout, :commission,
                     0, 'stripe', 'scheduled',
                     :scheduled, :now, :notes,
                     'artist_payout', :parent_id, :slot_id,
                     :pro_deduction)
            """),
            {
                "gig_id":        gig_id,
                "from_uid":      venue_user["user_id"],
                "to_uid":        artist_user["user_id"],
                "artist_id":     artist_id,
                "amount":        amount_cents,
                "artist_payout": artist_payout_cents,
                "commission":    total_fee_cents,
                "scheduled":     payout_date,
                "now":           _utcnow_naive(),
                "notes":         f"Slot {slot_id}" if slot_id else f"Artist {artist_id}",
                "parent_id":     parent_id,
                "slot_id":       slot_id,
                # Snapshot, so the act's Payments tab can still explain the
                # figure after the venue's settings move on. `amount_cents`
                # above is already NET, so nothing downstream subtracts this
                # a second time.
                "pro_deduction": _pro_deduction_cents or None,
            }
        )
        logger.info(f"Created artist_payout txn: gig={gig_id}, artist={artist_id}, payout=${artist_payout_cents/100:.2f}")

        # Normalize parent + all children to the gig-level fee model.
        # This is the single source of truth for fee math on multi-slot gigs;
        # the per-slot values written above are placeholders that get overwritten.
        _recompute_gig_fees(db, gig_id)

        db.commit()

    except Exception as e:
        logger.error(f"Error creating transaction: {e}", exc_info=True)

router = APIRouter()


def _ensure_approval_columns(db):
    """Add approval_requested_at and approval_token columns if not present.
    Only commits when a column is actually added to avoid disrupting caller transactions.

    Audit fix (May 2026 part 6): the previous implementation used SQLite-only
    `PRAGMA table_info(...)`, which silently failed on Postgres — so the
    columns were never added AND the `pending_approval_tokens` CREATE TABLE
    inside the same try-block also never ran. Now branches on the engine,
    and the canonical schema declarations live in `db.py:setup_database()`
    so this function is a defensive backstop for in-flight live deploys."""
    try:
        from backend.db import _IS_POSTGRES
        if _IS_POSTGRES:
            cols = [r[0] for r in db.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name='gigs'"
            )).fetchall()]
            slot_cols = [r[0] for r in db.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name='gig_slots'"
            )).fetchall()]
        else:
            cols = [r[1] for r in db.execute(text("PRAGMA table_info(gigs)")).fetchall()]
            slot_cols = [r[1] for r in db.execute(text("PRAGMA table_info(gig_slots)")).fetchall()]
        if 'approval_requested_at' not in cols:
            db.execute(text("ALTER TABLE gigs ADD COLUMN approval_requested_at TEXT"))
            db.commit()
        if 'approval_token' not in cols:
            db.execute(text("ALTER TABLE gigs ADD COLUMN approval_token TEXT"))
            db.commit()
        if 'approval_requested_at' not in slot_cols:
            db.execute(text("ALTER TABLE gig_slots ADD COLUMN approval_requested_at TEXT"))
            db.commit()
        # Backstop create — setup_database() is the canonical declaration site.
        # Jul 2026 audit (B-C2): added `expires_at` so a replayable approval
        # token can't sit valid forever. All approve/deny endpoints check
        # this on read; expired tokens 410.
        try:
            db.execute(text("""
                CREATE TABLE IF NOT EXISTS pending_approval_tokens (
                    token TEXT PRIMARY KEY,
                    gig_id INTEGER NOT NULL,
                    artist_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT
                )
            """))
            # Additive migration for existing installs.
            try:
                _cols = {r[1] for r in db.execute(text("PRAGMA table_info(pending_approval_tokens)")).fetchall()}
                if "expires_at" not in _cols:
                    db.execute(text("ALTER TABLE pending_approval_tokens ADD COLUMN expires_at TEXT"))
            except Exception:
                pass
            db.execute(text("CREATE INDEX IF NOT EXISTS idx_pending_approval_gig_artist ON pending_approval_tokens(gig_id, artist_id)"))
            db.commit()
        except Exception as _te:
            logger.warning(f"_ensure_approval_columns: pending_approval_tokens setup: {_te}")
    except Exception as e:
        logger.warning(f"_ensure_approval_columns: {e}")


def _is_same_day_booking(gig_date_str: str, gig_start_time: str = None,
                         venue_id: int = None) -> bool:
    """Return True if gig start is within 36 hours from now (requires venue approval).

    Audit fix (May 2026 part 9): when a venue_id is provided, evaluate
    "same day / within 36h" in the VENUE's timezone — not the platform's.
    A Hawaii venue's 11 PM gig is the day before a 7 AM "tomorrow" in NY,
    and treating it in NY-local time was producing wrong answers for venues
    far from the platform tz. Falls back to platform tz / server local when
    venue_id is missing or the venue has no derivable timezone.
    """
    try:
        from datetime import datetime as _dt
        from backend.db import SessionLocal as _SL
        _tz_str = None
        if venue_id:
            try:
                from backend.utils import get_venue_timezone_str
                _db = _SL()
                try:
                    _tz_str = get_venue_timezone_str(_db, venue_id)
                finally:
                    _db.close()
            except Exception:
                _tz_str = None
        if not _tz_str:
            try:
                _db = _SL()
                try:
                    _tz_str = _db.execute(text(
                        "SELECT setting_value FROM platform_settings WHERE setting_key='platform_timezone'"
                    )).scalar() or "America/Los_Angeles"
                finally:
                    _db.close()
            except Exception:
                _tz_str = "America/Los_Angeles"

        try:
            import pytz as _pytz
            _tz = _pytz.timezone(_tz_str)
            _now = _dt.now(_tz)
        except Exception:
            _now = _dt.now()

        gig_date = str(gig_date_str)[:10]
        gig_time = str(gig_start_time or "00:00")[:5]
        gig_dt_str = f"{gig_date}T{gig_time}"
        try:
            if hasattr(_now, 'tzinfo') and _now.tzinfo:
                import pytz as _pytz2
                gig_dt = _pytz2.timezone(str(_now.tzinfo)).localize(
                    _dt.fromisoformat(gig_dt_str)
                )
            else:
                gig_dt = _dt.fromisoformat(gig_dt_str)
        except Exception:
            gig_dt = _dt.fromisoformat(gig_dt_str)

        hours_until = (gig_dt - _now).total_seconds() / 3600
        return 0 <= hours_until <= 36
    except Exception:
        # Fallback: same-day check
        try:
            from datetime import date as _d
            return str(gig_date_str)[:10] == _d.today().isoformat()
        except Exception:
            return False


def _venue_requires_non_preferred_approval(db, venue_id: int) -> bool:
    """Return True if the venue wants to gatekeep bookings by non-preferred
    artists (i.e. force pending_venue_approval before the artist is confirmed).

    2026-08-10 (moved from user-level to venue-level): previously read the
    venue OWNER's `email_preferences.venue_booking_approval_request` row,
    which conflated policy with notification and forced multi-venue
    owners into a single global setting. Split into per-venue policy on
    `venues.require_same_day_approval` and per-user opt-out on
    `email_preferences.venue_booking_approval_request`.

    2026-09-16 (broadened semantic): the toggle used to gate ONLY same-day
    bookings; now it gates every non-preferred booking regardless of how
    far out. The DB column name kept its old `require_same_day_approval`
    identifier to avoid a schema migration (and preserve the one-shot
    backfill from Aug), but every read now treats it as "require approval
    for non-preferred artists, period." The user-facing toggle label was
    updated to match.

    Nothing auto-approves. An earlier version of this docstring claimed the
    scheduler auto-approved imminent gigs as an artist-limbo safeguard —
    that code (`_auto_approve_stale_bookings`) was deleted on 2026-09-16
    because booking unvetted artists on the venue's behalf defeated the
    point of the gate. A pending request now sits pending until the venue
    acts or the gig starts; the scheduler only sends 3d/2d/1d reminders.

    Defaults to True (safe): venue not found OR column NULL → require approval.
    """
    # 2026-11-23, the owner: *"same day approval doesnt apply when venue
    # books themselves."* At a `venue_books` venue the only way anybody is
    # booked is the venue picking them and pressing Finalize, so routing
    # that to `pending_venue_approval` asks the venue to approve its own
    # decision -- and nothing auto-approves, so the act sat waiting on a
    # rubber stamp. Checked FIRST and short-circuited, rather than added
    # to the COALESCE: the venue's toggle is about strangers booking
    # themselves, which cannot happen in that mode at all.
    #
    # On a lookup failure this falls through to the existing read, which
    # defaults to requiring approval -- the direction this function has
    # always failed in, and not one to invert from inside a mode check.
    try:
        if _booking_mode.venue_books(db, venue_id):
            return False
    except Exception as _vbe:
        logger.warning("[APPROVAL] booking_mode check fell through for "
                       "venue %s: %s", venue_id, _vbe)
    try:
        row = db.execute(text("""
            SELECT COALESCE(require_same_day_approval, 1) as req
              FROM venues
             WHERE id = :vid
        """), {"vid": venue_id}).first()
        if not row:
            return True  # Venue not found → default to safer behavior
        return bool(int(row[0] or 0))
    except Exception:
        # If anything goes wrong reading the pref, default to the pre-fix
        # behavior (require approval) so we never silently lose the gate.
        return True


# Back-compat alias: several call sites and imports still use the old
# name from before the 2026-09-16 broadening. Both names read the same
# column and evaluate the same policy.
_venue_requires_same_day_approval = _venue_requires_non_preferred_approval


# CREATE GIG (VENUE)
def _validate_door_slots(slots: list) -> None:
    """Door slots must carry BOTH a positive guarantee_cents AND a
    positive door_pct (Jun 2026 — tightened from 'at least one' to
    'both required'). Raise HTTPException(400) with a per-slot message
    on the first offender so the frontend can surface it inline."""
    for i, s in enumerate(slots or []):
        if (s.get("deal_type") or "flat").lower() != "door":
            continue
        gua = int(s.get("guarantee_cents") or 0)
        pct = int(s.get("door_pct") or 0)
        if gua <= 0 or pct <= 0:
            raise HTTPException(400,
                f"Slot {i + 1}: Door Split needs BOTH a Guarantee Pay and a % of door. Enter both, or switch back to flat pay.")


def _repertoire_overlaps(gig_value, artist_value):
    """`gig_pay.repertoire_overlaps`, imported lazily like its siblings.

    Named here rather than called inline so the blast's three filter
    sites cannot drift: the rule about who an unanswered repertoire
    matches lives in exactly one place.
    """
    from backend.services.gig_pay import repertoire_overlaps

    return repertoire_overlaps(gig_value, artist_value)


def _rep_of(slot):
    """This slot's requested repertoire, canonicalised, or None.

    2026-11-19. `None` rather than `""` when the venue did not ask, so the
    column stays NULL and `gig_pay.repertoire_overlaps` reads it as "no
    preference" -- which is what every gig predating this field is.
    """
    from backend.services.gig_pay import repertoire_list

    if slot is None:
        return None
    picked = repertoire_list(slot.get("repertoire"))
    return ",".join(picked) or None



def fire_catchup_blasts(gig_id: int, venue_id: int):
    """Fire any open-gig blast window that has already passed, in a thread.

    Lifted out of `create_gig` unchanged (2026-11-20) so PUBLISHING a
    draft can run it too. A gig drafted and published inside one of the
    1w/2w/4w windows would otherwise never get that blast: the scheduler
    only fires windows still ahead of it, and the catch-up used to exist
    only on the creation path. That is the under-notification failure
    CLAUDE.md warns about -- it tells nobody anything and raises nothing.

    The body is the original closure verbatim; only its two captured
    names became parameters. Daemon thread, own SQLite connection, every
    failure swallowed to a warning -- a blast must never fail the write
    that triggered it.
    """
    import threading as _th

    def _catchup_notifications():
        try:
            from backend.db import DB_PATH as _DB
            from backend.scheduler import process_open_gig_notifications, get_smtp_settings
            from backend.db import get_db_connection as _gigs_raw_conn
            from datetime import date as _date, datetime as _dt
            conn = _gigs_raw_conn()
            cur = conn.cursor()
            smtp = get_smtp_settings(cur)
            if not smtp.get("smtp_user"):
                conn.close(); return
            gig_row = conn.execute(
                "SELECT date FROM gigs WHERE id=?", (gig_id,)
            ).fetchone()
            if not gig_row: conn.close(); return
            # TZ FIX: use the VENUE's timezone (gig.date is venue-local).
            # Falls back to platform tz, then to a UTC date as last resort.
            try:
                from zoneinfo import ZoneInfo as _cup_zi
                _vrow = conn.execute("SELECT timezone, state FROM venues WHERE id=?", (venue_id,)).fetchone()
                _vtz_str = (_vrow[0] if _vrow and _vrow[0] else None)
                if not _vtz_str:
                    from backend.utils import US_STATE_TIMEZONES as _ust
                    _st = (_vrow[1] if _vrow and _vrow[1] else '').strip().upper()
                    _vtz_str = _ust.get(_st)
                if not _vtz_str:
                    _pf = conn.execute("SELECT setting_value FROM platform_settings WHERE setting_key='platform_timezone'").fetchone()
                    _vtz_str = (_pf[0] if _pf else None) or "America/Los_Angeles"
                _cup_today = __import__('datetime').datetime.now(_cup_zi(_vtz_str)).date()
            except Exception:
                _cup_today = _date.today()
            days_until = (_dt.strptime(gig_row["date"], "%Y-%m-%d").date() - _cup_today).days
            # For each window that has already closed, fire now if not already sent
            # 2026-08-24: added open_gig_36h to the catch-up. A venue creating a
            # gig for tonight (or tomorrow) was missing the same-day blast until
            # the next hourly scheduler tick — up to 60 min of dead air on a gig
            # the venue clearly wants filled now. 36h window = today or tomorrow.
            for notif_key, window_days in [("open_gig_4w",28),("open_gig_2w",14),("open_gig_1w",7),("open_gig_36h",1)]:
                if days_until <= window_days:
                    already = conn.execute(
                        "SELECT 1 FROM gig_email_log WHERE gig_id=? AND notification_key=?",
                        (gig_id, notif_key)
                    ).fetchone()
                    if not already:
                        process_open_gig_notifications(cur, smtp, notif_key)
            conn.close()
        except Exception as _ce:
            logger.warning(f"Catch-up notification error: {_ce}")
    _th.Thread(target=_catchup_notifications, daemon=True).start()

@router.post("/venues/{venue_id}/gigs")
def create_gig(venue_id: int, data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)

    # 2026-11-20: create this gig unpublished. Read once, here, because two
    # places downstream need the same answer -- the INSERT and the
    # catch-up-blast skip -- and a draft that blasts is the whole feature
    # defeated. Absent means published, which keeps every existing caller
    # (and every cached copy of the venue page) behaving exactly as before.
    from backend.services.gig_visibility import _truthy as _gv_truthy
    _is_draft_req = _gv_truthy(data.get("is_draft"))

    from backend.services.venue_suspension import block_if_suspended
    # The suspension is enforced server side, not just by the modal on
    # venue-create-gigs.html. See services/venue_suspension.py for what
    # is blocked and, more importantly, what deliberately is not.
    block_if_suspended(db, venue_id, "post new gigs")
    # PDF + Hold + Recurring incompatibility (Jul 2026 Phase 5).
    # PDF contracts (pdf_upload / per_gig_pdf) can't be bulk-signed:
    # each gig is a separate document the artist must download + sign +
    # upload individually. Bundling N dates into one signature on a
    # multi-date contract isn't a thing in the existing PDF pipeline.
    # Refuse the combo at create-time so the venue gets an actionable
    # error before staging the series — vs. the artist hitting it when
    # they try to sign 30 minutes later.
    if (data.get("hold_artist_ids") or []) and data.get("is_recurring"):
        _pdf_ct = db.execute(
            text("""SELECT contract_type FROM venue_contracts
                    WHERE venue_id = :vid AND is_active = 1
                      AND require_for_booking = 1
                      AND contract_type IN ('pdf_upload', 'per_gig_pdf')
                    LIMIT 1"""),
            {"vid": venue_id}
        ).first()
        if _pdf_ct:
            raise HTTPException(
                400,
                "Hold + Recurring isn't supported for PDF contracts. PDFs can't "
                "be bulk-signed across many dates in one step. To use this combo, "
                "switch your venue contract to digital (Custom Builder or "
                "Auto-Generated) in Venue Settings → Contracts. Or create this "
                "series without Hold, and artists will sign each PDF individually "
                "when they book."
            )
    try:
        slots = data.get("slots", [])
        _validate_door_slots(slots)

        # Derive gig start/end from slots.
        # PROD BUG (May 10 2026): the original sorted slots by string
        # start_time. For overnight gigs (slot 1: 23:00-01:00, slot 2:
        # 01:00-03:00) the lexical sort puts "01:00" before "23:00", so
        # slot 2 became "first" and parent gigs.start_time was set to the
        # later slot's start — breaking every overnight-slot heuristic
        # in the frontend.
        # Fix: respect the venue-defined slot_number ordering (chronological
        # by construction). slot 1 is always the earliest; the last
        # slot_number's end is always the gig's chronological end.
        if slots:
            ordered = sorted(slots, key=lambda s: int(s.get("slot_number") or 0) or 0)
            # slot_number is 1-indexed; if missing, fall back to incoming
            # array order (which the venue-create-gigs UI guarantees is
            # chronological as the user added rows).
            if not any((s.get("slot_number") or 0) for s in slots):
                ordered = slots
            start_time = ordered[0].get("start_time")
            end_time = ordered[-1].get("end_time")
        else:
            start_time = data.get("start_time")
            end_time = data.get("end_time")

        # ── Overlap check ────────────────────────────────────────────────────
        windows_to_check = []
        for sl in slots:
            st, et = sl.get("start_time"), sl.get("end_time")
            if st and et:
                windows_to_check.append((st, et))
        if not windows_to_check and start_time and end_time:
            windows_to_check.append((start_time, end_time))

        if windows_to_check:
            gig_date = data.get("date")
            existing = db.execute(
                text("""
                    SELECT g.id, g.start_time, g.end_time, g.title,
                           gs.start_time as slot_start, gs.end_time as slot_end
                    FROM gigs g
                    LEFT JOIN gig_slots gs ON gs.gig_id = g.id
                    WHERE g.venue_id = :vid AND g.date = :date
                      AND g.status NOT IN ('cancelled','deleted')
                """),
                {"vid": venue_id, "date": gig_date}
            ).mappings().all()

            def overlaps(s1, e1, s2, e2):
                """True if (s1,e1) overlaps (s2,e2). 4pm–7pm vs 7pm–9pm is NOT an overlap."""
                # Treat as strings HH:MM — works for same-day times
                return s1 < e2 and e1 > s2

            existing_windows = set()
            for row in existing:
                if row["slot_start"] and row["slot_end"]:
                    existing_windows.add((row["slot_start"], row["slot_end"]))
                elif row["start_time"] and row["end_time"]:
                    existing_windows.add((row["start_time"], row["end_time"]))

            for (ns, ne) in windows_to_check:
                for (es, ee) in existing_windows:
                    if overlaps(ns, ne, es, ee):
                        raise HTTPException(
                            409,
                            f"This gig's time ({ns}–{ne}) overlaps with an existing gig "
                            f"at this venue on the same day ({es}–{ee}). "
                            "Please choose a different time."
                        )
        # ────────────────────────────────────────────────────────────────────

        # 2026-07-25: RETURNING id inline (was: separate last_insert_rowid,
        # per-connection and vulnerable to pool swaps returning a stale
        # id from another pool connection).
        gig_id = db.execute(
            text("""
                INSERT INTO gigs
                    (venue_id, artist_id, date, start_time, end_time, title, pay, notes, status, artist_type, band_formats, styles, repertoire,
                     is_recurring, recurring_group_id, recurring_interval_weeks, recurring_days_of_week,
                     recurring_end_type, recurring_end_after, recurring_end_by_date, is_multi_slot, is_draft)
                VALUES
                    (:venue_id, NULL, :date, :start_time, :end_time, :title, :pay, :notes, 'open', :artist_type, :band_formats, :styles, :repertoire,
                     :is_recurring, :recurring_group_id, :recurring_interval_weeks, :recurring_days_of_week,
                     :recurring_end_type, :recurring_end_after, :recurring_end_by_date, 1, :is_draft) RETURNING id
            """),
            {
                "venue_id": venue_id,
                "is_draft": 1 if _is_draft_req else 0,
                "date": data["date"],
                "start_time": start_time,
                "end_time": end_time,
                "title": data.get("title"),
                "pay": data.get("pay", 0),
                "notes": data.get("notes"),
                "artist_type": data.get("artist_type"),
                "band_formats": data.get("band_formats"),
                "styles": data.get("styles"),
                "repertoire": _rep_of(data),
                "is_recurring": data.get("is_recurring", 0),
                "recurring_group_id": data.get("recurring_group_id"),
                "recurring_interval_weeks": data.get("recurring_interval_weeks"),
                "recurring_days_of_week": data.get("recurring_days_of_week"),
                "recurring_end_type": data.get("recurring_end_type"),
                "recurring_end_after": data.get("recurring_end_after"),
                "recurring_end_by_date": data.get("recurring_end_by_date"),
                "is_multi_slot": 1
            }
        ).scalar()

        # Per-gig spec overrides (2026-10-07). Written separately rather than
        # folded into the INSERT: creation already has several statement
        # shapes, and sixteen more columns on each is how one path quietly
        # misses them. No-op when the payload carries no override keys.
        from backend.services.gig_spec import save_overrides as _save_spec
        _save_spec(db, gig_id, data)

        # Per-lineup pay ladder (2026-11-15). Written separately for the same
        # reason the spec overrides are. Takes an explicit `pay_ladder` from
        # the payload, else snapshots the venue's rate card, else writes
        # nothing and the gig stays flat.
        from backend.services.gig_pay import save_ladder as _save_ladder
        _save_ladder(db, gig_id, venue_id, data,
                     artist_type=data.get("artist_type"))

        # Always create slots (every gig uses slots)
        if slots:
            for i, slot in enumerate(slots):
                db.execute(
                    text("""
                        INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, pay, status,
                                               artist_type, band_formats, styles, repertoire, deal_type, door_pct, guarantee_cents, apply_override, requires_equipment)
                        VALUES (:gig_id, :slot_number, :start_time, :end_time, :pay, 'open',
                                :artist_type, :band_formats, :styles, :repertoire, COALESCE(:deal_type, 'flat'), COALESCE(:door_pct, 0), COALESCE(:guarantee_cents, 0), COALESCE(:apply_override, 0), :requires_equipment)
                    """),
                    {
                        "gig_id": gig_id,
                        "slot_number": i + 1,
                        "start_time": slot.get("start_time"),
                        "end_time": slot.get("end_time"),
                        "pay": slot.get("pay", 0),
                        "artist_type": slot.get("artist_type"),
                        "band_formats": slot.get("band_formats"),
                        "styles": slot.get("styles"),
                        "repertoire": _rep_of(slot),
                    "deal_type": slot.get("deal_type"),
                    "door_pct": slot.get("door_pct"),
                    "guarantee_cents": slot.get("guarantee_cents"),
                    "apply_override": 1 if slot.get("apply_override") else 0,
                    # Jul 1 2026: MC-type equipment gate. None = venue
                    # left it unspecified → no filter.
                    "requires_equipment": (1 if bool(slot.get("requires_equipment")) else 0) if slot.get("requires_equipment") is not None else None,
                    }
                )
                # This slot's own rungs, where the venue typed something
                # other than the gig's. A two-band night pays its headliner
                # more than its opener; one ladder per gig could not hold
                # that. No-op for every slot that matches the gig.
                from backend.services.gig_pay import save_slot_ladder as _sl
                _sl(db, gig_id, i + 1, slot)
        
        db.commit()
        
        # Auto-create flyer if venue has auto_flyers enabled
        try:
            _acf, _ = _get_flyer_helpers()
            _acf(db, gig_id, venue_id)
        except Exception:
            pass  # Don't fail gig creation if flyer creation fails

        # Catch-up: fire any open-gig blast windows that have already passed
        # e.g. gig created today for a date within the 1w/2w/4w window
        # Those windows will never fire from the scheduler (target date already past)
        #
        # Audit fix (May 2026 part 10): skip the catch-up thread for recurring
        # series children except the first/nearest one. A 104-week series
        # used to spawn 104 daemon threads in a 30-second window — most of
        # which immediately exited (days_until > 28) but each opened its
        # own SQLite connection. Now: only the first occurrence (the one
        # closest to today) fires catch-up; the rest will be picked up by
        # the regular hourly scheduler.
        is_recurring_child = bool(data.get("is_recurring") and data.get("recurring_group_id"))
        skip_catchup = False
        if is_recurring_child:
            try:
                _gd = data.get("date") or ""
                _existing_sooner = db.execute(text("""
                    SELECT 1 FROM gigs
                    WHERE recurring_group_id = :rgid
                      AND venue_id = :vid
                      AND id != :gid
                      AND date <= :gd
                    LIMIT 1
                """), {"rgid": data.get("recurring_group_id"),
                       "vid": venue_id, "gid": gig_id, "gd": _gd}).first()
                if _existing_sooner:
                    skip_catchup = True
            except Exception:
                pass

        # 2026-11-20: body lifted to `fire_catchup_blasts` so publish can
        # reuse it. A draft fires nothing -- that is the point of a draft.
        # 2026-11-24: `skip_blast` is the showcase-pitch path. That night
        # was agreed with ONE act before it existed, so soliciting the
        # roster would let a regular book it out from under the act who
        # brought the venue in. Same mechanism as `skip_catchup`, which
        # recurring children set for a different reason.
        _no_blast = _gv_truthy(data.get("skip_blast"))
        try:
            if skip_catchup or _is_draft_req or _no_blast:
                raise StopIteration  # skip the thread entirely
            fire_catchup_blasts(gig_id, venue_id)
        except StopIteration:
            pass  # intentionally skipped for recurring children
        except Exception:
            pass

        # ── Hold feature (Jun 2026 / series Jul 2026) ──
        # Venue can mark a gig as held at creation time with an ordered
        # list of preferred-artist IDs.
        #   - Single gig: first artist receives the offer immediately (if
        #     `hold_email_artists` is true). Same UX as before.
        #   - Recurring gig: every instance gets the same waitlist staged
        #     but DOES NOT auto-fire its rotation. The frontend POSTs one
        #     gig per occurrence; after the loop finishes it calls
        #     /api/series/{recurring_group_id}/hold/start once which fires
        #     a single bundled offer per artist (all dates in one email).
        #     This avoids 26 separate emails to the same artist for a 26-
        #     week series.
        _hold_artist_ids = data.get("hold_artist_ids") or []
        if _hold_artist_ids:
            try:
                from backend.services.gig_hold import create_hold_waitlist
                create_hold_waitlist(
                    db,
                    gig_id=gig_id,
                    artist_ids=_hold_artist_ids,
                    send_email_now=bool(data.get("hold_email_artists", True)),
                    offer_window_hours=int(data.get("hold_offer_window_hours") or 24),
                    # Recurring → defer rotation kickoff. Per-instance
                    # waitlist rows are still inserted + hold_status set
                    # to 'active' so the gig is hidden from public search
                    # while staging. The series-start endpoint generates
                    # the shared offer token and fires the bundled email.
                    #
                    # 2026-11-20: a DRAFT defers for the same reason it
                    # fires no blast. The hold pipeline was a side-channel
                    # around the draft rule -- `create_hold_waitlist` put
                    # the first artist "on the clock" and emailed them an
                    # offer for a gig no artist can see, whose accept link
                    # `block_if_draft` then refuses. The rows are still
                    # staged, so the venue's hold list survives the draft;
                    # `_publish_gig_ids` fires the rotation on publish,
                    # exactly as it fires the catch-up blast.
                    defer_kickoff=bool(data.get("is_recurring"))
                                  or bool(_is_draft_req),
                )
            except Exception as _he:
                # Hold setup failure shouldn't kill the gig creation —
                # log and let admin set it up manually.
                logger.error(f"[HOLD] create_hold_waitlist failed for gig {gig_id}: {_he}")

        return {"ok": True, "gig_id": gig_id}

    except Exception as e:
        logger.error(f"create_gig error for venue {venue_id}: {e}", exc_info=True)
        raise HTTPException(500, f"Failed to create gig: {str(e)}")

# LIST ALL GIGS (AUTHENTICATED — used by artist book-gigs calendar and
# venue create-gigs countersign lookup). Historically anonymous — the
# 2026-08-08 audit surfaced that anonymous callers could scrape the
# entire gig catalog including venue notes and per-slot door-deal
# economics. Both frontend callers are authenticated pages, so
# requiring get_current_user closes the exposure without changing the
# UI. Rate-limited (100/min) as defense-in-depth against authenticated
# enumeration. The hardened anonymous-safe view lives at
# /api/gigs/public (30/min, 7d…+90d window, notes/door-terms stripped).
@router.get("/gigs")
@limiter.limit("100/minute")
def list_gigs(request: Request, artist_id: int = None,
              radius_miles: int = None,
              user=Depends(get_current_user), db=Depends(get_db)):
    from backend.services.gig_visibility import published_or_owned_sql as _gv_pub_owned
    from backend.services.gig_visibility import published_sql as _gv_pub_only
    from backend.services.gig_visibility import within_radius_sql as _gv_near
    # 2026-11-23: a venue that has not switched itself live is nobody
    # else's to see, its gigs included. Beside the draft and roster
    # clauses rather than instead of them -- the three hide different
    # things and a venue can be all three at once.
    from backend.services.gig_visibility import venue_live_sql as _gv_live

    # `?artist_id=` makes the hand-booking rule ask about THAT artist
    # rather than about the account (2026-11-22). The artist calendar
    # sends it; the venue's countersign modal, which looks one of its own
    # gigs up through this same endpoint, does not -- and must not lose a
    # hand-booking gig it owns.
    #
    # Access-checked, because an unchecked id would let anyone widen their
    # own view by naming somebody else's artist. `check_artist_access`
    # raises, which is right: a request naming an artist you cannot act
    # for is a bug in the caller, not a reason to answer with a different
    # artist's calendar.
    _aid = None
    if artist_id:
        from backend.utils import check_artist_access
        check_artist_access(db, int(artist_id), user.id)
        _aid = int(artist_id)

    # HOW FAR IS TOO FAR (2026-12-03). Only ever applied to an artist's
    # own calendar: `?artist_id=` is what makes this a question about a
    # place, and the venue's countersign modal looks its own gig up
    # through this same endpoint with no artist and must not lose it to
    # a distance test it never asked for.
    #
    # Clamped to the range the field offers rather than rejected: a
    # calendar is not the place to 400 somebody over a query string, and
    # the field is `min=1 max=100`. Below 1 clamps UP to 1, never out to
    # unfiltered -- the owner: *"make sure 0 doesn't make the limit
    # unlimited so every venue across country shows up"*. The only thing
    # that disables the filter is having nothing to measure with, which
    # `within_radius_sql` documents.
    _vlat = _vlon = None
    _radius = None
    if _aid:
        # The ACT's own saved radius is the default, not a constant
        # (2026-12-03): *"make it stick to that artist, if i'm logged in
        # and set it to 100, always default that setting to 100."* An
        # act that has never chosen gets 20. Resolved server-side so the
        # first paint is already right -- reading it in the browser and
        # re-fetching would render the calendar at 20 and then jump.
        from backend.routes.artists import (
            stored_calendar_radius as _stored_radius,
            clamp_calendar_radius as _clamp_radius)
        _radius = (_stored_radius(db, _aid) if radius_miles is None
                   else _clamp_radius(radius_miles))
        _loc = db.execute(
            text("SELECT latitude, longitude FROM artists WHERE id = :aid"),
            {"aid": _aid}
        ).mappings().first()
        if _loc:
            _vlat, _vlon = _loc["latitude"], _loc["longitude"]
        if _vlat is None or _vlon is None:
            # An act with no coordinates cannot be measured from, so it
            # sees everything rather than nothing.
            logger.info(
                "list_gigs: artist %s has no coordinates; radius "
                "filter not applied", _aid)
            _radius = None
    try:
        rows = db.execute(
            text("""
                SELECT
                    g.id,
                    g.venue_id,
                    g.artist_id,
                    g.date,
                    g.start_time,
                    g.end_time,
                    g.status,
                    -- 2026-11-20: selected, not just filtered on. The client
                    -- belt in artist.book-gigs.js reads `g.is_draft`, and a
                    -- filter reading a column its query never selected is the
                    -- silent no-op CLAUDE.md names: `undefined` fails every
                    -- comparison, so `Number(g.is_draft) !== 1` is true for
                    -- every row and nothing is filtered. Caught by writing the
                    -- filter first and then checking, which is the only reason
                    -- it is not live right now.
                    COALESCE(g.is_draft, 0) as is_draft,
                    g.title,
                    g.pay,
                    -- The per-lineup ladder (2026-11-15). `_enrich_pay_summary`
                    -- decides what to do with it: given the asking artist's
                    -- formats it shows the rung THEY qualify for; with no
                    -- viewer (the anonymous feed) it publishes the range,
                    -- because a lone "$200" there is the figure that makes a
                    -- full band move on.
                    g.pay_solo,
                    g.pay_duo,
                    g.pay_trio,
                    g.pay_full_band,
                    g.notes,
                    g.artist_type,
                    g.band_formats, g.styles,
                    COALESCE(g.is_multi_slot, 0) as is_multi_slot,
                    g.contract_hold_expires_at,
                    g.contract_hold_artist_id,
                    g.hold_status,
                    g.hold_offer_window_hours,
                    -- Raw overrides alongside the resolved values: the venue's
                    -- edit panel needs to know which fields this gig actually
                    -- overrides, which the resolved value cannot tell it (an
                    -- override that matches the default looks identical).
                    COALESCE(g.ovr_enabled, 0) AS ovr_enabled,
                    g.ovr_has_stage,
                    g.ovr_stage_width_ft,
                    g.ovr_stage_depth_ft,
                    g.ovr_setup_location_description,
                    g.ovr_has_sound_equipment,
                    g.ovr_sound_equipment_description,
                    g.ovr_has_sound_engineer,
                    g.ovr_sound_engineer_details,
                    g.ovr_has_lighting,
                    g.ovr_lighting_description,
                    g.ovr_load_in_out_details,
                    g.ovr_arrival_time_type,
                    g.ovr_arrival_no_earlier_than_hour,
                    g.ovr_arrival_no_earlier_than_period,
                    g.ovr_bar_tab_details,
                    g.ovr_food_tab_details,
                    (SELECT gc.artist_id FROM gig_contracts gc WHERE gc.gig_id = g.id ORDER BY gc.id DESC LIMIT 1) as contract_artist_id,
                    (SELECT gc.status FROM gig_contracts gc WHERE gc.gig_id = g.id ORDER BY gc.id DESC LIMIT 1) as contract_status,
                    CASE WHEN g.radius_blast_token IS NOT NULL AND g.status = 'open' THEN 1 ELSE 0 END as is_blast_open,
                    COALESCE(ven.radius_miles, 20) as blast_radius_miles,
                    COALESCE(g.frequency_exempt, 0) as frequency_exempt,
                    -- has_active_waitlist drives the old 'WAITLIST IN PROGRESS'
                    -- purple banner. Filter out hold-source rows (Jun 2026) —
                    -- hold gigs render the new amber hold-management panel
                    -- via window._renderHoldMgmtPanel instead.
                    CASE WHEN (
                        EXISTS (SELECT 1 FROM gig_waitlist wl WHERE wl.gig_id = g.id AND wl.offer_sent = 1 AND (wl.offer_declined = 0 OR wl.offer_declined IS NULL) AND (wl.offer_expires_at IS NULL OR wl.offer_expires_at > datetime('now')) AND (wl.source IS NULL OR wl.source = 'cancellation'))
                        OR EXISTS (SELECT 1 FROM waitlist_offered wo WHERE wo.gig_id = g.id AND wo.offer_expires_at > datetime('now'))
                    ) THEN 1 ELSE 0 END as has_active_waitlist,
                    (SELECT el.notification_key FROM gig_email_log el
                     WHERE el.gig_id = g.id
                     AND el.notification_key IN ('open_gig_4w','open_gig_2w','open_gig_1w','open_gig_36h','cancelled_blast','radius_blast','new_gig_blast')
                     ORDER BY el.sent_at DESC LIMIT 1) as last_notification_key,
                    (SELECT el.recipient_count FROM gig_email_log el
                     WHERE el.gig_id = g.id
                     AND el.notification_key IN ('open_gig_4w','open_gig_2w','open_gig_1w','open_gig_36h','cancelled_blast','radius_blast','new_gig_blast')
                     ORDER BY el.sent_at DESC LIMIT 1) as last_notification_recipient_count,
                    v.venue_name,
                    v.address_line_1,
                    v.address_line_2,
                    v.city,
                    v.state,
                    v.latitude as venue_lat,
                    v.longitude as venue_lon,
                    -- How this venue fills its dates (2026-11-21). The artist
                    -- calendar needs it SYNCHRONOUSLY: the bulk "mark my
                    -- available dates" list has to know which venues take
                    -- availability rather than bookings, and a second fetch
                    -- would race the first bubble click. The rule comes from
                    -- `booking_mode.venue_books_sql` and is never typed out
                    -- here -- a bare `= 'venue_books'` would disagree with
                    -- `normalize` on any stored value that is not already
                    -- lower-case, and it is the blasts that read it.
                    """ + _booking_mode.venue_books_sql("v") + """ AS venue_books,
                    -- Resolved per gig: an override wins over the venue
                    -- default. Artist search filters on these, so reading
                    -- v.* directly drops overridden gigs from results.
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
                    COALESCE(a.name,
                        (SELECT a2.name FROM artists a2
                         JOIN gig_contracts gc2 ON gc2.artist_id = a2.id
                         WHERE gc2.gig_id = g.id
                         ORDER BY gc2.id DESC LIMIT 1)
                    ) as artist_name,
                    -- Who pays the artist. This is the one artist-facing list
                    -- that prints a pay figure, and until 2026-11-14 it did
                    -- so with no hint that on some venues GigsFill is not the
                    -- one paying it. The card labels anything that is not
                    -- full service; the modal gives the full sentence from
                    -- `disclosure`, which is also the authority on gigs that
                    -- have already ended (see mode_sql's docstring).
                    """ + _billing_mode.mode_sql("g.venue_id") + """
                FROM gigs g
                JOIN venues v ON g.venue_id = v.id
                LEFT JOIN artists a ON g.artist_id = a.id
                LEFT JOIN venue_email_notifications ven ON ven.venue_id = g.venue_id AND ven.notification_key = 'radius_blast'
                -- Test venues are invisible to everyone but an admin, who
                -- still needs them bookable to exercise the real flow.
                WHERE (:show_test = 1
                       OR COALESCE(v.is_test, 0) = 0
                       -- ...and to the demo venue's OWN people. A private
                       -- mockup built to show a real business is useless if
                       -- its own public page shows an empty calendar, which is
                       -- exactly what happened on 2026-10-14. Ownership is
                       -- checked the same way check_venue_access does it, so
                       -- team members on a multi-user account count too.
                       OR (:uid IS NOT NULL AND (
                             v.user_id = :uid
                             OR EXISTS (SELECT 1 FROM entity_users eu
                                         WHERE eu.entity_type = 'venue'
                                           AND eu.entity_id = v.id
                                           AND eu.user_id = :uid))))
                -- 2026-11-20: and unpublished gigs, to everyone but the
                -- venue's own people.
                --
                -- This endpoint leaked a draft onto an artist's calendar and
                -- the anti-drift test did not catch it, because that test
                -- greps the SQL for the held-gig predicate and THIS query
                -- has none: it SELECTs the hold column and leaves the
                -- decision to `getGigClass` in artist.book-gigs.js. A
                -- visibility rule living in the CLIENT is invisible to a
                -- grep of the queries, which is the real lesson.
                --
                -- Taken from the helper, not written out: the first fix
                -- typed this clause here by hand and `test_the_rule_is_
                -- defined_once` correctly objected.
                --
                -- TWO MODES, AND THE OWNER ESCAPE IS DROPPED WHEN THE
                -- CALLER NAMES AN ARTIST (2026-12-04).
                --
                -- `published_or_owned_sql` lets the asking USER see a
                -- draft at a venue they are on, which is right -- *"a
                -- draft is *for* the venue and hiding it from them is the
                -- one thing the feature must not do"*. But that bind is
                -- an ACCOUNT id -- written without its colon, because a
                -- bind parameter inside a SQL comment is counted by
                -- SQLAlchemy and ignored by SQLite, which is the
                -- "statement uses 18, there are 19 supplied" error the NB
                -- further down this same query warns about. It cost a
                -- round trip here on 2026-12-04.
                --
                -- One account owns a venue AND an act: the
                -- owner's own does. So Aztec's unpublished dates were on
                -- Fridays Past's calendar, and the owner's instruction is
                -- flat: *"Draft gigs should NOT show up on Artist
                -- calendars, period. ... make sure we do not show Draft
                -- gigs to anyone."*
                --
                -- This is the SAME trap `roster_only_sql` documented at
                -- length and solved with exactly this split: on an
                -- artist-facing surface the viewer is acting AS an
                -- artist, and who their account happens to own elsewhere
                -- is not the question being asked. The draft rule never
                -- got the same treatment, so it kept the hole its
                -- sibling had already closed.
                --
                -- Nothing is lost: a venue reads its drafts on its own
                -- calendar (`list_venue_gigs`), where they are the point.
                -- `artist_id` absent means the VENUE's countersign modal,
                -- which looks one of its own gigs up through here and
                -- must keep the escape.
                """ + (_gv_pub_only("g") if _aid else _gv_pub_owned()) + """
                -- NO ROSTER CLAUSE HERE ANY MORE (2026-12-03).
                --
                -- `roster_only_sql` hid a hand-booking venue's dates from
                -- everyone outside its approved preferred list, on the
                -- owner's 2026-11-22 report: *"Aztec Shawnee Theatre is
                -- showing up and it shouldn't."* The reasoning was that
                -- nobody books anything at such a venue, so a stranger was
                -- being shown a calendar they have no part in.
                --
                -- What the report was really about was DISTANCE. Aztec is
                -- 1300 miles from the act that saw it, and this feed had no
                -- distance filter at all -- the radius existed only for the
                -- blasts and the digest -- so the roster rule was the only
                -- thing standing in for one, and the reported pair happened
                -- to differ on both axes. The owner, once that was traced:
                -- *"Aztec shouldn't show up on Fridays Past calendar
                -- because it's 1300 miles away. it should only appear when
                -- they search for gigs in that area, like we have it for
                -- everyone on the site now."*
                --
                -- `within_radius_sql` below is that filter, and it is the
                -- honest one. With it in place the roster rule only hides a
                -- NEARBY venue's calendar from a nearby act -- which is the
                -- opposite of what the owner wants, since a blank calendar
                -- tells an act there is no work: *"this way Aztec doesn't
                -- ever show a blank calendar."*
                --
                -- The act still cannot DO anything on those dates --
                -- `block_direct_booking` 409s all three booking doors and
                -- `block_if_not_roster` refuses availability -- so the
                -- refusal had to become a sentence before the rows could be
                -- shown. That is `booking_mode.roster_block_reason`, which
                -- the gate raises and the gig modal reads
                -- (`availability_block`), plus the per-row
                -- `can_declare_availability` below for the bulk list.
                --
                -- A venue that genuinely wants no audience has `is_live = 0`
                -- (`venue_live_sql`, directly below) and a per-date one has
                -- `is_draft`. Those are the deliberate tools; this was a
                -- third, implicit one nobody chose.
                """ + _gv_live("v", alias="g",
                               aid_param=("aid" if _aid else None)) + """
                """ + (_gv_near(aid_param="aid") if _aid else "") + """
                ORDER BY g.date ASC
            """),
            # `aid` only when the fragment actually references it.
            # SQLAlchemy's `text()` refuses a param the statement does not
            # use -- "Incorrect number of bindings supplied. The current
            # statement uses 15, and there are 16 supplied" -- which names
            # neither the parameter nor the query.
            dict({"show_test": 1 if to_admin_bool(getattr(user, "is_admin", None)) else 0,
                  "uid": getattr(user, "id", None)},
                 **({"aid": _aid} if _aid else {}),
                 **({"vlat": _vlat, "vlon": _vlon, "vradius": _radius}
                    if _aid else {}))
        ).mappings().all()

        # The asking artist's lineups, resolved ONCE rather than per row, so
        # a laddered gig can show them the rung they qualify for (2026-11-15).
        # None for a venue-side viewer, which makes `_enrich_pay_summary`
        # publish the range instead of picking someone's rung for them.
        _viewer_formats = None
        try:
            _va = db.execute(
                text("""SELECT a.band_formats FROM artists a
                         WHERE a.deleted_at IS NULL
                           AND (a.user_id = :uid OR EXISTS (
                                 SELECT 1 FROM entity_users eu
                                  WHERE eu.entity_type = 'artist'
                                    AND eu.entity_id = a.id
                                    AND eu.user_id = :uid))
                         LIMIT 1"""),
                {"uid": getattr(user, "id", None)}
            ).mappings().first()
            if _va:
                _viewer_formats = _va["band_formats"] or ""
        except Exception as _vfe:
            logger.warning(f"[GIG PAY] viewer lineup lookup failed: {_vfe}")

        # Can this act put its hand up at a hand-booking venue?
        #
        # The bulk availability list (`artist-availability-bulk.js`) is
        # built entirely from THESE rows -- it never fetches again -- and
        # it draws an "I'm Available" button per date. Since the roster
        # clause came off this query, a nearby non-roster act gets those
        # rows, and every one of those buttons would 403 through
        # `block_if_not_roster`. A dead button on fifty rows at once.
        #
        # Resolved once PER VENUE and not per gig: it is a property of the
        # pair, a calendar is dozens of dates at a handful of rooms, and
        # the gate itself falls open on a lookup failure, so a cached True
        # is the same answer the door would give.
        _avail_ok_cache = {}

        def _can_declare(venue_id):
            if not _aid or not venue_id:
                return None
            key = int(venue_id)
            if key not in _avail_ok_cache:
                try:
                    _avail_ok_cache[key] = not _booking_mode.roster_block_reason(
                        db, key, _aid)
                except Exception as _ce:
                    # Open, like the gate: a button that 409s is recoverable,
                    # a calendar an act cannot answer is the failure this
                    # whole module calls the dangerous direction.
                    logger.warning(
                        f"[GIGS] roster check fell open venue={venue_id} "
                        f"artist={_aid}: {_ce}")
                    _avail_ok_cache[key] = True
            return _avail_ok_cache[key]

        # Enrich all gigs with their slots
        result = []
        for row in rows:
            gig = dict(row)
            if gig.get("venue_books"):
                _cd = _can_declare(gig.get("venue_id"))
                if _cd is not None:
                    gig["can_declare_availability"] = 1 if _cd else 0
            slots = db.execute(
                text("""
                    SELECT gs.id as slot_id, gs.slot_number, gs.start_time, gs.end_time,
                           gs.pay, gs.status, gs.artist_id, gs.booked_lineup, gs.pay_solo, gs.pay_duo, gs.pay_trio, gs.pay_full_band,
                           gs.artist_type, gs.band_formats, gs.styles, gs.repertoire,
                           gs.deal_type, gs.door_pct, gs.guarantee_cents, COALESCE(gs.apply_override,0) as apply_override, gs.requires_equipment,
                           a.name as artist_name,
                           -- Booked artist's actual profile attributes — used
                           -- by the hover card to filter the lineup/style
                           -- chips to just the booked artist's matches. NULL
                           -- on open slots; falls back to gig requirements then.
                           a.band_formats as artist_band_formats,
                           a.styles      as artist_styles,
                           -- IS AN OFFER OUT ON THIS SLOT, AND IS IT MINE?
                           -- 2026-12-02, the owner, on the hover card:
                           -- *"do the same for Artist Calendar also, make
                           -- it consistent"*.
                           --
                           -- The venue's own feed (`/venues/{id}/gigs`)
                           -- selects `offered_artist_name` and the hover
                           -- card names the act there, because it is that
                           -- venue's own business. This feed is
                           -- ARTIST-facing and deliberately answers only
                           -- YES/NO: a private invitation to another act
                           -- is not this viewer's to read, and naming it
                           -- would also tell every artist in radius who
                           -- they are competing with. The card says
                           -- "Pending Offer" with no name unless the
                           -- offer is the viewer's own.
                           --
                           -- Same four conditions as the venue feed's
                           -- subquery, so the two cannot disagree about
                           -- whether an offer is live: sent, not
                           -- declined, not expired, artist not
                           -- tombstoned. `datetime('now')` is correct
                           -- here -- `offer_expires_at` is naive UTC
                           -- written by `finalize` from `utcnow()`, and
                           -- an offer's deadline is a duration, not a
                           -- date on anybody's calendar.
                           EXISTS (SELECT 1 FROM gig_waitlist ow
                                     JOIN artists oa ON oa.id = ow.artist_id
                                    WHERE ow.picked_slot_id = gs.id
                                      AND ow.source = 'hold'
                                      AND ow.offer_sent = 1
                                      AND (ow.offer_declined = 0
                                           OR ow.offer_declined IS NULL)
                                      AND (ow.offer_expires_at IS NULL
                                           OR ow.offer_expires_at
                                              > datetime('now'))
                                      AND oa.deleted_at IS NULL
                           ) AS offer_out,
                           EXISTS (SELECT 1 FROM gig_waitlist ow2
                                    WHERE ow2.picked_slot_id = gs.id
                                      AND ow2.source = 'hold'
                                      AND ow2.offer_sent = 1
                                      AND (ow2.offer_declined = 0
                                           OR ow2.offer_declined IS NULL)
                                      AND (ow2.offer_expires_at IS NULL
                                           OR ow2.offer_expires_at
                                              > datetime('now'))
                                      AND ow2.artist_id = :aid
                           ) AS offer_is_mine
                    FROM gig_slots gs
                    LEFT JOIN artists a ON gs.artist_id = a.id
                    WHERE gs.gig_id = :gid
                    ORDER BY gs.slot_number ASC
                """),
                {"gid": gig["id"], "aid": artist_id}
            ).mappings().all()
            gig["slots"] = _enrich_pay_summary([dict(s) for s in slots],
                                               viewer_formats=_viewer_formats,
                                               gig_row=gig)
            _enrich_pay_summary(gig, viewer_formats=_viewer_formats)
            result.append(gig)
        return result

    except Exception as e:
        logger.error(f"Failed to load gigs. Please try again.: {e}", exc_info=True)
        raise HTTPException(500, f"Failed to load gigs. Please try again.: {str(e)}")

# v96: PUBLIC GIGS ENDPOINT for public-gigs.html
@router.get("/api/artists/{artist_id}/gigs/public")
@limiter.limit("60/minute")
def list_artist_gigs_public(artist_id: int, request: Request, db=Depends(get_db),
                            user=Depends(get_optional_user)):
    """Get all booked gigs for an artist (public view) - including slot bookings.
    Rate-limited (Jul 1 2026 audit fix): 60/min per IP prevents anonymous
    scraping of every artist's gig history."""
    from backend.services import gig_pay as _gp

    try:
        # Jul 2026 refactor: collapsed the "regular gigs" + "slot bookings"
        # two-query merge into a single slot-only read. Post-backfill every
        # gig has ≥1 `gig_slots` row so slot-only covers both shapes.
        # Removes an extra DB round-trip + the Python-side seen_ids dedup.
        slot_gigs = db.execute(
            text("""
                SELECT DISTINCT g.id, g.venue_id, g.date, gs.start_time, gs.end_time,
                       'booked' as status, g.title, gs.pay, g.artist_type, g.band_formats,
                       COALESCE(g.is_multi_slot, 0) as is_multi_slot,
                       v.venue_name, v.address_line_1, v.address_line_2, v.city, v.state,
                       a.name as artist_name, a.artist_type as artist_actual_type, a.band_formats as artist_band_formats, a.styles as artist_styles,
                       (SELECT COUNT(*) FROM gig_slots gs2 WHERE gs2.gig_id = g.id
                          AND gs2.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')) as booked_slots_count,
                       (SELECT COUNT(*) FROM gig_slots gs3 WHERE gs3.gig_id = g.id) as total_slots_count
                FROM gig_slots gs
                JOIN gigs g ON gs.gig_id = g.id
                JOIN venues v ON g.venue_id = v.id
                JOIN artists a ON a.id = :aid
                WHERE gs.artist_id = :aid AND gs.status = 'booked'
                  -- Same rule as every other public surface: a booking at a
                  -- test venue is not part of an artist's public history.
                  -- Without this the gig list went empty while the artist
                  -- profile still advertised 18 shows at "Venue Demo".
                  AND (:show_test = 1
                       OR COALESCE(v.is_test, 0) = 0
                       -- ...and to the demo venue's OWN people. A private
                       -- mockup built to show a real business is useless if
                       -- its own public page shows an empty calendar, which is
                       -- exactly what happened on 2026-10-14. Ownership is
                       -- checked the same way check_venue_access does it, so
                       -- team members on a multi-user account count too.
                       OR (:uid IS NOT NULL AND (
                             v.user_id = :uid
                             OR EXISTS (SELECT 1 FROM entity_users eu
                                         WHERE eu.entity_type = 'venue'
                                           AND eu.entity_id = v.id
                                           AND eu.user_id = :uid))))
                ORDER BY g.date ASC
            """),
            {"aid": artist_id,
             "show_test": 1 if to_admin_bool(getattr(user, "is_admin", None)) else 0,
             "uid": getattr(user, "id", None)}
        ).mappings().all()

        result = [dict(r) for r in slot_gigs]
        result.sort(key=lambda x: x.get('date', ''))

        # Attach per-slot data to multi-slot gigs in ONE batched query so
        # the artist-profile hover card / day modal can render per-slot
        # breakdowns without an N+1 fan-out. Same redacted shape as
        # /api/gigs/{id}/slots/public.
        # 2026-09-10: dropped the `if r.get("is_multi_slot")` filter —
        # post-backfill every gig is slot-shaped, so the guard was a
        # no-op and just made the code look conditional.
        gig_ids = [r["id"] for r in result]
        if gig_ids:
            placeholders = ",".join([f":id{i}" for i, _ in enumerate(gig_ids)])
            params = {f"id{i}": gid for i, gid in enumerate(gig_ids)}
            slot_rows = db.execute(
                text(f"""
                    SELECT gs.id, gs.gig_id, gs.slot_number, gs.start_time, gs.end_time,
                           gs.artist_id, gs.status,
                           gs.artist_type, gs.band_formats, gs.styles, gs.repertoire,
                           gs.booked_lineup, gs.pay_solo, gs.pay_duo, gs.pay_trio, gs.pay_full_band,
                           gs.deal_type, gs.requires_equipment,
                           a.name as artist_name,
                           -- What the booked artist declares they can bring.
                           -- Without it `gig_display_lineups` has nothing to
                           -- narrow a legacy booking (booked_lineup NULL)
                           -- with, and falls through to the gig's whole
                           -- accepted list -- which is the bug being fixed.
                           a.band_formats as artist_band_formats
                    FROM gig_slots gs
                    LEFT JOIN artists a ON gs.artist_id = a.id
                    WHERE gs.gig_id IN ({placeholders})
                    ORDER BY gs.gig_id, gs.slot_number ASC
                """),
                params,
            ).mappings().all()
            by_gig = {}
            for s in slot_rows:
                by_gig.setdefault(s["gig_id"], []).append(dict(s))
            for r in result:
                r["slots"] = by_gig.get(r["id"], [])

        # 2026-11-15: the lineups to NAME on this gig, resolved server side.
        # The public artist calendar renders a gig row with no slot data in
        # hand, so it printed the gig's whole accepted list on gigs booked
        # months ago. `mine_artist_id` is this profile's artist, so their
        # own calendar says what THEY are bringing.
        for r in result:
            _lu = _gp.gig_display_lineups(r, r.get("slots"),
                                          mine_artist_id=artist_id)
            r["display_lineups"] = _lu
            r["display_lineup_text"] = ", ".join(_lu)
            # A settled gig publishes what it settled at. The no-viewer
            # branch of _enrich_pay_summary resolves the ladder and cannot
            # know the price is fixed, so a fully booked gig was still
            # advertising "$200.00 - $400.00" beside "Full Band".
            _st = _gp.settled_pay_text(r, r.get("slots"))
            if _st:
                r["pay_summary"] = _st

        return result
    except Exception as e:
        logger.error(f"Failed to load gigs. Please try again.: {e}", exc_info=True)
        raise HTTPException(500, f"Failed to load gigs. Please try again.: {str(e)}")

@router.get("/api/gigs/public")
@limiter.limit("30/minute")
def list_public_gigs(request: Request, db=Depends(get_db),
                     user=Depends(get_optional_user),
                     venue_id: int = None):
    """Get all gigs (open and booked) for public discovery page.

    Audit fix (May 2026 part 5): added a date filter so this only returns
    today + the next 90 days (plus 7 days of recent past for "just-cancelled"
    indicators). Previously the endpoint returned every gig in the database
    — a scraper could pull the entire historical catalog in one request.
    Also rate-limited to 30 req/min per IP since the endpoint is anonymous.
    """
    from backend.services import gig_pay as _gp
    from backend.services.gig_visibility import published_sql as _gv_pub
    from backend.services.gig_visibility import venue_live_sql as _gv_live

    def _gv_roster_pub():
        # Named for what it used to bundle. The roster clause is GONE
        # (2026-12-03, second half) and `venue_live_sql` is what is left,
        # which is the only one of the two that could ever be true with
        # `:uid` NULL anyway.
        return _gv_live("v", suffix="lvp", alias="g")

    try:
        rows = db.execute(
            text("""
                SELECT
                    g.id,
                    g.venue_id,
                    g.artist_id,
                    g.date,
                    g.start_time,
                    g.end_time,
                    g.status,
                    g.title,
                    g.pay,
                    -- The per-lineup ladder (2026-11-15). `_enrich_pay_summary`
                    -- decides what to do with it: given the asking artist's
                    -- formats it shows the rung THEY qualify for; with no
                    -- viewer (the anonymous feed) it publishes the range,
                    -- because a lone "$200" there is the figure that makes a
                    -- full band move on.
                    g.pay_solo,
                    g.pay_duo,
                    g.pay_trio,
                    g.pay_full_band,
                    g.notes,
                    g.artist_type,
                    g.band_formats, g.styles,
                    COALESCE(g.is_multi_slot, 0) as is_multi_slot,
                    v.venue_name,
                    v.address_line_1,
                    v.address_line_2,
                    v.city,
                    v.state,
                    v.latitude as venue_lat,
                    v.longitude as venue_lon,
                    -- Resolved per gig: an override wins over the venue
                    -- default. Artist search filters on these, so reading
                    -- v.* directly drops overridden gigs from results.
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
                    -- Single-slot gigs carry the artist on g.artist_id;
                    -- multi-slot ones carry it per gig_slots row, so `a` is
                    -- NULL there and `sa` (the first booked slot's artist)
                    -- fills in. Without that join a booked multi-slot gig
                    -- reported no artist at all on every public page.
                    COALESCE(a.name, sa.name,
                        (SELECT a2.name FROM artists a2
                         JOIN gig_contracts gc2 ON gc2.artist_id = a2.id
                         WHERE gc2.gig_id = g.id
                         ORDER BY gc2.id DESC LIMIT 1)
                    ) as artist_name,
                    -- Enough to render that artist as a link with their
                    -- picture, without a second request per gig.
                    (SELECT vu.slug FROM vanity_urls vu
                      WHERE vu.entity_type = 'artist'
                        AND vu.entity_id = COALESCE(a.id, sa.id)) as artist_slug,
                    COALESCE(
                      (SELECT am.file_path FROM artist_media am
                        WHERE am.artist_id = COALESCE(a.id, sa.id)
                          AND am.media_type = 'profile' AND am.file_path IS NOT NULL
                        ORDER BY am.display_order, am.id LIMIT 1),
                      (SELECT am.file_path FROM artist_media am
                        WHERE am.artist_id = COALESCE(a.id, sa.id)
                          AND am.media_type = 'picture' AND am.file_path IS NOT NULL
                        ORDER BY am.display_order, am.id LIMIT 1)
                    ) as artist_image,
                    COALESCE(a.id, sa.id) as booked_artist_id,
                    (SELECT COUNT(*) FROM gig_slots gs WHERE gs.gig_id = g.id AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')) as booked_slots_count,
                    (SELECT COUNT(*) FROM gig_slots gs WHERE gs.gig_id = g.id) as total_slots_count
                    -- NOTE: who pays the artist is deliberately NOT selected
                    -- here, though it was from 2026-11-09 to 2026-11-14 as
                    -- `venue_pays_direct`, rendered by nothing.
                    --
                    -- This endpoint takes `get_optional_user`, so it answers
                    -- anonymous callers. A gig's own pay IS published here on
                    -- purpose (see the `_enrich_pay_summary` note below) --
                    -- that is an attribute of the offer. A venue's billing
                    -- mode is not: it describes the venue's commercial
                    -- relationship with GigsFill, and publishing it told
                    -- anyone who could curl this URL which venues do not pay
                    -- through the platform. No public surface displayed it.
                    --
                    -- The disclosure belongs where an artist decides: `/gigs`
                    -- (session required) feeds the booking calendar, and the
                    -- gig modal gets the full sentence from `disclosure`.
                FROM gigs g
                JOIN venues v ON g.venue_id = v.id
                LEFT JOIN artists a ON g.artist_id = a.id AND a.deleted_at IS NULL
                LEFT JOIN artists sa ON sa.deleted_at IS NULL AND sa.id = (
                    SELECT gs2.artist_id FROM gig_slots gs2
                     WHERE gs2.gig_id = g.id
                       AND gs2.artist_id IS NOT NULL
                       AND gs2.status IN ('booked','pending_contract',
                                          'awaiting_venue_contract','pending_venue_approval')
                     ORDER BY gs2.slot_number ASC LIMIT 1)
                WHERE COALESCE(v.payment_status, 'active') != 'suspended'
                  AND v.deleted_at IS NULL
                  -- Test venues never reach a stranger. An admin who is
                  -- signed in does see them, on every surface — flagging a
                  -- venue must not blind the one person testing with it.
                  AND (:show_test = 1
                       OR COALESCE(v.is_test, 0) = 0
                       -- ...and to the demo venue's OWN people. A private
                       -- mockup built to show a real business is useless if
                       -- its own public page shows an empty calendar, which is
                       -- exactly what happened on 2026-10-14. Ownership is
                       -- checked the same way check_venue_access does it, so
                       -- team members on a multi-user account count too.
                       OR (:uid IS NOT NULL AND (
                             v.user_id = :uid
                             OR EXISTS (SELECT 1 FROM entity_users eu
                                         WHERE eu.entity_type = 'venue'
                                           AND eu.entity_id = v.id
                                           AND eu.user_id = :uid)))
                       -- ...and to anyone who asked for this ONE venue by id, which
                       -- is the "special link" case. Never in the site-wide listing,
                       -- where only_venue is NULL. NOTE the names in these
                       -- comments carry no leading colon on purpose:
                       -- SQLAlchemy's text() treats a colon-prefixed word as a
                       -- bind parameter even inside a SQL comment, so writing
                       -- one here invents a parameter nobody supplies. That
                       -- mistake 500'd this endpoint twice on 2026-10-14 --
                       -- the second time in the comment explaining the first.
                       OR :only_venue IS NOT NULL)
                  AND (:only_venue IS NULL OR g.venue_id = :only_venue)
                  AND g.date >= date('now', '-7 days')
                  AND g.date <= date('now', '+90 days')
                  -- Hide active/exhausted holds from artist search.
                  -- They become visible (and bookable) only after the
                  -- venue resolves the hold (accept → 'booked', open → NULL).
                  -- A HOLD HIDES AN UNBOOKED NIGHT, NOT A BOOKED ONE
                  -- (2026-12-01, the owner: *"the gig for tonight that is
                  -- now booked, is not showing on the public calendar as a
                  -- red gig bubble. it isn't showing up at all!"*).
                  --
                  -- The hold filter is about BOOKABILITY: while a night is
                  -- offered privately to a list it must not appear as open
                  -- to all. But `hold_status` is not cleared when somebody
                  -- accepts -- `exhausted` means the rotation ended, and it
                  -- stays on the row -- so a gig booked THROUGH a hold was
                  -- dropped from a page whose own docstring says it returns
                  -- gigs "open and booked". The venue could not see its own
                  -- booked night, and neither could anybody else.
                  --
                  -- So: anybody booked on the night makes it public again,
                  -- single-slot (`g.artist_id`) or per-slot. An UNBOOKED
                  -- night under a live or spent hold stays hidden, which is
                  -- the case this predicate was added for.
                  AND (g.hold_status IS NULL
                       OR g.hold_status NOT IN ('active','exhausted')
                       OR g.artist_id IS NOT NULL
                       OR EXISTS (SELECT 1 FROM gig_slots gs3
                                   WHERE gs3.gig_id = g.id
                                     AND gs3.status IN ('booked','pending_contract',
                                          'awaiting_venue_contract','pending_venue_approval')))
                  -- Drafts too (2026-11-20). Same reason the line
                  -- above exists: a gig the venue has not published yet
                  -- must not reach an artist. One definition, in
                  -- services/gig_visibility.py.
                  """ + _gv_pub("g") + """
                  -- NB: never write a bind parameter with its colon
                  -- inside a SQL comment here. SQLAlchemy's `text()`
                  -- parses the whole string and supplies a value for it;
                  -- SQLite ignores the comment and counts one placeholder
                  -- fewer, so it raises "Incorrect number of bindings
                  -- supplied. The current statement uses 15, and there are
                  -- 16 supplied" -- which names neither the parameter nor
                  -- the comment. Second time in two days a COMMENT broke a
                  -- query: the other was a brace in an f-string one.
                  --
                  -- A VENUE STILL SETTING ITSELF UP has no public
                  -- calendar (`venue_live_sql`). That is all this clause
                  -- does now.
                  --
                  -- It also excluded hand-booking venues from
                  -- city-wide discovery, from 2026-11-22 until
                  -- 2026-12-03, on the reasoning that nobody books
                  -- anything at a `venue_books` venue so a stranger
                  -- browsing a town was being shown a calendar they have
                  -- no part in. The owner reversed it the same day he
                  -- reversed it on the artist calendar: *"yes public city
                  -- feed, display PUblished gigs for hand-booking venues,
                  -- same as all other venues."* A town's listings are a
                  -- town's listings, and a room that wants no audience
                  -- has `is_live = 0`.
                  --
                  -- DRAFTS ARE UNTOUCHED BY ANY OF THAT, and they are the
                  -- line the owner drew in the same breath: *"Draft gigs
                  -- are always hidden from everyone except that venue
                  -- user until published."* `published_sql` above is that
                  -- rule, and here it carries NO owner escape -- unlike
                  -- `list_gigs`, which uses `published_or_owned_sql`.
                  -- Deliberate: this is the public shop window, a venue
                  -- reads its own drafts on its own calendar, and a draft
                  -- surfacing on the page strangers see is the one thing
                  -- the draft feature exists to prevent.
                  --
                  -- The only_venue escape above keeps the venue's OWN
                  -- page working, which is the "special link" case the
                  -- `is_test` clause above treats the same way. It
                  -- bypasses the is_live clause and NOT the draft one,
                  -- which is the right way round.
                  AND (:only_venue IS NOT NULL
                       OR (1 = 1 """ + _gv_roster_pub() + """))
                -- 2026-09-10: cancelled gigs ARE returned here so the venue's
                -- public calendar can render them with a CANCELLED badge.
                -- Artist search filters status='open' on its side, so
                -- cancelled ones naturally don't clutter their booking view.
                ORDER BY g.date ASC
            """),
            {"show_test": 1 if to_admin_bool(getattr(user, "is_admin", None)) else 0,
             "uid": getattr(user, "id", None),
             "only_venue": int(venue_id) if venue_id else None}
        ).mappings().all()

        # Public listing is gig-level only (door deals are per-slot). Enrich
        # each row so pay_summary is present in a consistent shape — for
        # vanilla gig rows this is just "$X.XX", matching what the artist /
        # venue dashboards return for door-less slots.
        rows = _enrich_pay_summary([dict(r) for r in rows])

        # Attach per-slot data to every gig in ONE batched query so
        # public calendar consumers (venue-profile, artist-profile, public-
        # gigs) can render per-slot bubble colors + hover breakdowns without
        # an N+1 fan-out. Financial fields are excluded — same redaction as
        # /api/gigs/{id}/slots/public above. (2026-09-10 cleanup: dropped
        # the `if r.get('is_multi_slot')` filter; post-backfill every gig
        # is slot-shaped.)
        gig_ids = [r["id"] for r in rows]
        if gig_ids:
            placeholders = ",".join([f":id{i}" for i, _ in enumerate(gig_ids)])
            params = {f"id{i}": gid for i, gid in enumerate(gig_ids)}
            slot_rows = db.execute(
                text(f"""
                    SELECT gs.id, gs.gig_id, gs.slot_number, gs.start_time, gs.end_time,
                           gs.artist_id, gs.status,
                           gs.artist_type, gs.band_formats, gs.styles, gs.repertoire,
                           gs.booked_lineup, gs.pay_solo, gs.pay_duo, gs.pay_trio, gs.pay_full_band,
                           gs.deal_type, gs.requires_equipment,
                           a.name as artist_name,
                           -- What the booked artist declares they can bring.
                           -- Without it `gig_display_lineups` has nothing to
                           -- narrow a legacy booking (booked_lineup NULL)
                           -- with, and falls through to the gig's whole
                           -- accepted list -- which is the bug being fixed.
                           a.band_formats as artist_band_formats
                    FROM gig_slots gs
                    LEFT JOIN artists a ON gs.artist_id = a.id
                    WHERE gs.gig_id IN ({placeholders})
                    ORDER BY gs.gig_id, gs.slot_number ASC
                """),
                params,
            ).mappings().all()
            by_gig = {}
            for s in slot_rows:
                by_gig.setdefault(s["gig_id"], []).append(dict(s))
            for r in rows:
                r["slots"] = by_gig.get(r["id"], [])

        # 2026-11-15: the lineups to NAME, resolved server side. Both the
        # venue's public calendar and the city calendar render these rows,
        # and a booked gig still listing all four lineups contradicts the
        # booking it is describing.
        for r in rows:
            _lu = _gp.gig_display_lineups(r, r.get("slots"))
            r["display_lineups"] = _lu
            r["display_lineup_text"] = ", ".join(_lu)
            _st = _gp.settled_pay_text(r, r.get("slots"))
            if _st:
                r["pay_summary"] = _st

        return rows

    except Exception as e:
        logger.error(f"Failed to load gigs. Please try again.: {e}", exc_info=True)
        raise HTTPException(500, f"Failed to load gigs. Please try again.: {str(e)}")

# LIST GIGS FOR A VENUE (VENUE DASHBOARD)
@router.get("/venues/{venue_id}/gigs")
def list_venue_gigs(venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)
    from backend.services import gig_pay as _gp

    try:
        rows = db.execute(
            text("""
                SELECT
                    g.id,
                    g.venue_id,
                    g.date,
                    g.start_time,
                    g.end_time,
                    g.status,
                    -- 2026-11-20: the venue's own calendar is the ONE surface
                    -- that must see drafts, so it has to select the column.
                    -- CLAUDE.md on the repertoire bug: a filter reading a
                    -- column its query never selected looks perfectly correct
                    -- and filters nothing, because the key is simply absent.
                    -- Here the symptom would be every draft rendering as a
                    -- normal gig with no badge -- a venue told its calendar
                    -- is live when nobody can see it.
                    COALESCE(g.is_draft, 0) as is_draft,
                    g.artist_id,
                    g.title,
                    g.pay,
                     -- The ladder (2026-11-15), so the venue's gig editor can
                     -- show what each lineup actually pays when an existing
                     -- tiered gig is opened. The gig carries its own snapshot,
                     -- so this is the only truthful source for that form.
                     g.pay_solo, g.pay_duo, g.pay_trio, g.pay_full_band,
                    g.notes,
                    g.artist_type,
                    g.band_formats, g.styles,
                    g.recurring_group_id,
                    g.is_recurring,
                    g.recurring_interval_weeks,
                    g.recurring_days_of_week,
                    g.recurring_end_type,
                    g.recurring_end_after,
                    g.recurring_end_by_date,
                    COALESCE(g.is_multi_slot, 0) as is_multi_slot,
                    -- Hold status (Jun 2026) drives the Hold-mgmt panel
                    -- + suppresses the legacy blast banner. Without this
                    -- column the frontend can't tell held gigs apart.
                    g.hold_status,
                    g.hold_offer_window_hours,
                    -- Raw overrides alongside the resolved values: the venue's
                    -- edit panel needs to know which fields this gig actually
                    -- overrides, which the resolved value cannot tell it (an
                    -- override that matches the default looks identical).
                    COALESCE(g.ovr_enabled, 0) AS ovr_enabled,
                    g.ovr_has_stage,
                    g.ovr_stage_width_ft,
                    g.ovr_stage_depth_ft,
                    g.ovr_setup_location_description,
                    g.ovr_has_sound_equipment,
                    g.ovr_sound_equipment_description,
                    g.ovr_has_sound_engineer,
                    g.ovr_sound_engineer_details,
                    g.ovr_has_lighting,
                    g.ovr_lighting_description,
                    g.ovr_load_in_out_details,
                    g.ovr_arrival_time_type,
                    g.ovr_arrival_no_earlier_than_hour,
                    g.ovr_arrival_no_earlier_than_period,
                    g.ovr_bar_tab_details,
                    g.ovr_food_tab_details,
                    CASE WHEN g.radius_blast_token IS NOT NULL AND g.status = 'open' THEN 1 ELSE 0 END as is_blast_open,
                    COALESCE(g.frequency_exempt, 0) as frequency_exempt,
                    -- has_active_waitlist drives the old 'WAITLIST IN PROGRESS'
                    -- purple banner. Filter out hold-source rows (Jun 2026) —
                    -- hold gigs render the new amber hold-management panel
                    -- via window._renderHoldMgmtPanel instead.
                    CASE WHEN (
                        EXISTS (SELECT 1 FROM gig_waitlist wl WHERE wl.gig_id = g.id AND wl.offer_sent = 1 AND (wl.offer_declined = 0 OR wl.offer_declined IS NULL) AND (wl.offer_expires_at IS NULL OR wl.offer_expires_at > datetime('now')) AND (wl.source IS NULL OR wl.source = 'cancellation'))
                        OR EXISTS (SELECT 1 FROM waitlist_offered wo WHERE wo.gig_id = g.id AND wo.offer_expires_at > datetime('now'))
                    ) THEN 1 ELSE 0 END as has_active_waitlist,
                    -- 2026-11-24: an offer that is OUT on this night.
                    -- `has_active_waitlist` just above deliberately excludes
                    -- `source='hold'` rows, so after Send Offers the bubble
                    -- had nothing to read and stayed green, labelled OPEN,
                    -- on a night the venue had just offered to an act. The
                    -- owner, reading one: *"the gig bubble also shows Green
                    -- and OPEN and should show artist offered and something
                    -- to differentiate from the rest"*.
                    --
                    -- `datetime('now')` is right here and is not the
                    -- three-clocks trap: `offer_expires_at` is written from
                    -- `datetime.utcnow()`, so both sides are UTC. The gig's
                    -- DATE is the venue-local value and this does not read
                    -- it. An offer the act has already accepted is excluded
                    -- -- the slot is booked and the bubble says so itself.
                    (SELECT COUNT(*) FROM gig_waitlist wo
                      WHERE wo.gig_id = g.id AND wo.source = 'hold'
                        AND wo.offer_sent = 1
                        AND (wo.offer_declined = 0 OR wo.offer_declined IS NULL)
                        AND (wo.offer_expires_at IS NULL
                             OR wo.offer_expires_at > datetime('now'))
                        AND NOT EXISTS (SELECT 1 FROM gig_slots gso
                                         WHERE gso.gig_id = g.id
                                           AND gso.artist_id = wo.artist_id
                                           AND gso.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval'))
                    ) as offers_out_count,
                    (SELECT a4.name FROM gig_waitlist wo2
                      JOIN artists a4 ON a4.id = wo2.artist_id
                      WHERE wo2.gig_id = g.id AND wo2.source = 'hold'
                        AND wo2.offer_sent = 1
                        AND (wo2.offer_declined = 0 OR wo2.offer_declined IS NULL)
                        AND (wo2.offer_expires_at IS NULL
                             OR wo2.offer_expires_at > datetime('now'))
                      ORDER BY wo2.offer_expires_at ASC LIMIT 1
                    ) as offer_artist_name,
                    (SELECT MIN(wo3.offer_expires_at) FROM gig_waitlist wo3
                      WHERE wo3.gig_id = g.id AND wo3.source = 'hold'
                        AND wo3.offer_sent = 1
                        AND (wo3.offer_declined = 0 OR wo3.offer_declined IS NULL)
                        AND (wo3.offer_expires_at IS NULL
                             OR wo3.offer_expires_at > datetime('now'))
                    ) as offer_expires_at,
                    (SELECT el.notification_key FROM gig_email_log el
                     WHERE el.gig_id = g.id
                     AND el.notification_key IN ('open_gig_4w','open_gig_2w','open_gig_1w','open_gig_36h','cancelled_blast','radius_blast','new_gig_blast')
                     ORDER BY el.sent_at DESC LIMIT 1) as last_notification_key,
                    (SELECT el.recipient_count FROM gig_email_log el
                     WHERE el.gig_id = g.id
                     AND el.notification_key IN ('open_gig_4w','open_gig_2w','open_gig_1w','open_gig_36h','cancelled_blast','radius_blast','new_gig_blast')
                     ORDER BY el.sent_at DESC LIMIT 1) as last_notification_recipient_count,
                    v.venue_name,
                    COALESCE(a.name,
                        (SELECT a2.name FROM artists a2
                         JOIN gig_contracts gc2 ON gc2.artist_id = a2.id
                         WHERE gc2.gig_id = g.id
                         ORDER BY gc2.id DESC LIMIT 1)
                    ) as artist_name,
                    a.artist_type as artist_actual_type,
                    a.band_formats as artist_band_formats, a.styles as artist_styles,
                    (SELECT COUNT(*) FROM gig_slots gs WHERE gs.gig_id = g.id AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')) as booked_slots_count,
                    (SELECT COUNT(*) FROM gig_slots gs WHERE gs.gig_id = g.id) as total_slots_count,
                    (SELECT gc.status FROM gig_contracts gc WHERE gc.gig_id = g.id ORDER BY gc.id DESC LIMIT 1) as contract_status,
                    -- WHO HAS ANSWERED THIS NIGHT (2026-12-05, the owner,
                    -- of the Open Gigs panel: *"if venue cultivates
                    -- calendar like Aztec, add the availability results
                    -- in here too ... use Green For '4 Available', Red
                    -- for '3 Can't Play'"*).
                    --
                    -- Two counts, because they are two answers and not
                    -- two halves of one. A night with nobody available
                    -- and nobody refusing has been seen by nobody; a
                    -- night with nobody available and three refusals has
                    -- been worked and is empty. The panel's whole job is
                    -- telling those apart, and until now it could not.
                    --
                    -- DISTINCT on the artist: one act can hold more than
                    -- one `gig_waitlist` row for a night (the rotation
                    -- and its own availability), and a count of rows
                    -- would report two acts where there is one.
                    --
                    -- `source = 'availability'` only -- the deliberate
                    -- narrowing, not the 2026-11-24 blindness: this
                    -- counts who said "I can play", and a `source='hold'`
                    -- row is an offer the VENUE sent. The acts an offer
                    -- is out to are already on this row as
                    -- `offers_out_count`.
                    (SELECT COUNT(DISTINCT wa.artist_id) FROM gig_waitlist wa
                       JOIN artists aa ON aa.id = wa.artist_id
                      WHERE wa.gig_id = g.id
                        AND wa.source = 'availability'
                        AND (wa.offer_declined = 0 OR wa.offer_declined IS NULL)
                        AND aa.deleted_at IS NULL
                    ) as available_count,
                    -- And the acts that ANSWERED NO. `gig_artist_declines`
                    -- is the one writer of that fact (CLAUDE.md), and it
                    -- is counted here for the WHOLE night rather than
                    -- scoped to the preferred roster the way
                    -- `venue_lineup.awaiting_reply` scopes its `said_no`:
                    -- that function is building a chase list, so it only
                    -- cares about acts it could still chase, while this
                    -- is a tally of answers received and a refusal from
                    -- any act is one.
                    (SELECT COUNT(DISTINCT dd.artist_id)
                       FROM gig_artist_declines dd
                       JOIN artists ad ON ad.id = dd.artist_id
                      WHERE dd.gig_id = g.id
                        AND ad.deleted_at IS NULL
                    ) as said_no_count
                FROM gigs g
                JOIN venues v ON g.venue_id = v.id
                LEFT JOIN artists a ON g.artist_id = a.id
                WHERE g.venue_id = :venue_id
                ORDER BY g.date ASC
            """),
            {"venue_id": venue_id}
        ).mappings().all()

        # Enrich all gigs with slot details.
        # Audit fix (May 2026): fetch all slots in ONE query and group in
        # Python instead of issuing one SELECT per gig (N+1). At a venue
        # with a 100-occurrence recurring series this dropped 100 queries
        # off every calendar render.
        gig_ids = [r["id"] for r in rows]
        slots_by_gig = {gid: [] for gid in gig_ids}
        if gig_ids:
            slot_rows = db.execute(
                text("""
                    SELECT gs.gig_id, gs.id as slot_id, gs.slot_number, gs.start_time, gs.end_time, gs.pay, gs.status, gs.artist_id,
                           gs.artist_type, gs.band_formats, gs.styles, gs.repertoire, gs.booked_lineup, gs.pay_solo, gs.pay_duo, gs.pay_trio, gs.pay_full_band,
                           gs.deal_type, gs.door_pct, gs.guarantee_cents, COALESCE(gs.apply_override,0) as apply_override, gs.requires_equipment,
                           gs.door_receipts_cents, gs.settled_pay_cents, gs.settled_at,
                           a.name as artist_name,
                           a.band_formats as artist_band_formats,
                           a.styles      as artist_styles,
                           -- 2026-11-21, the owner: *"venue calendar, when
                           -- user picks artist, the gig bubble should change
                           -- color and show the artist name instead of
                           -- Open"*. A pick is silent to the ARTIST (Phase
                           -- 1's whole rule) -- it was never meant to be
                           -- invisible to the venue that made it, which
                           -- until now it was: the only place a pick showed
                           -- was inside the gig's own modal.
                           --
                           -- `finalized_at IS NULL` because a finalized row
                           -- is a booking; the slot's own status paints that.
                           -- LIMIT 1 rather than trusting one row per slot:
                           -- `pick`'s clash guard is blind to a finalized
                           -- pick (a known defect this doc records), so a
                           -- slot CAN carry two rows, and a calendar must
                           -- not depend on a bug staying fixed.
                           (SELECT pa.name FROM gig_waitlist pw
                              JOIN artists pa ON pa.id = pw.artist_id
                             WHERE pw.picked_slot_id = gs.id
                               AND pw.source = 'availability'
                               AND pw.picked_at IS NOT NULL
                               AND pw.finalized_at IS NULL
                               AND pa.deleted_at IS NULL
                             ORDER BY pw.picked_at DESC LIMIT 1
                           ) as picked_artist_name,
                           (SELECT pw.artist_id FROM gig_waitlist pw
                              JOIN artists pa ON pa.id = pw.artist_id
                             WHERE pw.picked_slot_id = gs.id
                               AND pw.source = 'availability'
                               AND pw.picked_at IS NOT NULL
                               AND pw.finalized_at IS NULL
                               AND pa.deleted_at IS NULL
                             ORDER BY pw.picked_at DESC LIMIT 1
                           ) as picked_artist_id,
                           -- 2026-11-24: and the slot whose offer is OUT.
                           -- The mirror image of the pick above: same row,
                           -- after `finalize` flipped it to `source='hold'`
                           -- and stamped `finalized_at`. So the moment the
                           -- venue pressed Send Offers the pick vanished
                           -- from the bubble and the slot went back to
                           -- reading OPEN, green -- the owner: *"the gig
                           -- bubble also shows Green and OPEN and should
                           -- show artist offered and something to
                           -- differentiate from the rest"*.
                           --
                           -- Per SLOT, because that is what an offer is
                           -- about: `finalize` sends one act one slot, and
                           -- a multi-slot night can have one offered and
                           -- one still open. Every gig in this database is
                           -- multi-slot, so this is the branch the venue
                           -- actually sees (the note on the DRAFT label in
                           -- `venue.create-gigs.js` learned that the hard
                           -- way).
                           --
                           -- `offer_expires_at > datetime('now')`: both
                           -- sides UTC, since `finalize` writes it from
                           -- `datetime.utcnow()`. Not the venue's clock,
                           -- and not meant to be -- an offer's deadline is
                           -- a duration, not a date on the calendar.
                           (SELECT oa.name FROM gig_waitlist ow
                              JOIN artists oa ON oa.id = ow.artist_id
                             WHERE ow.picked_slot_id = gs.id
                               AND ow.source = 'hold'
                               AND ow.offer_sent = 1
                               AND (ow.offer_declined = 0 OR ow.offer_declined IS NULL)
                               AND (ow.offer_expires_at IS NULL
                                    OR ow.offer_expires_at > datetime('now'))
                               AND oa.deleted_at IS NULL
                             ORDER BY ow.offer_sent_at DESC LIMIT 1
                           ) as offered_artist_name,
                           (SELECT ow.artist_id FROM gig_waitlist ow
                             WHERE ow.picked_slot_id = gs.id
                               AND ow.source = 'hold'
                               AND ow.offer_sent = 1
                               AND (ow.offer_declined = 0 OR ow.offer_declined IS NULL)
                               AND (ow.offer_expires_at IS NULL
                                    OR ow.offer_expires_at > datetime('now'))
                             ORDER BY ow.offer_sent_at DESC LIMIT 1
                           ) as offered_artist_id,
                           (SELECT ow.offer_expires_at FROM gig_waitlist ow
                             WHERE ow.picked_slot_id = gs.id
                               AND ow.source = 'hold'
                               AND ow.offer_sent = 1
                               AND (ow.offer_declined = 0 OR ow.offer_declined IS NULL)
                               AND (ow.offer_expires_at IS NULL
                                    OR ow.offer_expires_at > datetime('now'))
                             ORDER BY ow.offer_sent_at DESC LIMIT 1
                           ) as offer_expires_at
                    FROM gig_slots gs
                    LEFT JOIN artists a ON gs.artist_id = a.id
                    WHERE gs.gig_id IN :gids
                    ORDER BY gs.gig_id ASC, gs.slot_number ASC
                """).bindparams(bindparam("gids", expanding=True)),
                {"gids": gig_ids}
            ).mappings().all()
            for s in slot_rows:
                slots_by_gig.setdefault(s["gig_id"], []).append(dict(s))

        # One lookup for the whole list -- every row here belongs to the
        # same venue. Stamped on each gig rather than returned beside them
        # because the consumers are per-gig: `GigReminder.sync(gig)` and
        # the blast banner each decide from the gig object they are handed,
        # and the venue calendar paints bubbles before any page-level fetch
        # of the mode could have resolved. 2026-11-21, the owner: *"Still
        # seeing the 'Remind Artists Now' button at the top, and the Next
        # Blast: 1 week notice banner."*
        try:
            _vbooks = 1 if _booking_mode.venue_books(db, venue_id) else 0
        except Exception as _bme:          # pragma: no cover - defensive
            # Falls to 0 = artist_books, matching `normalize`. The cost that
            # way is a banner shown where it should not be; the other way a
            # venue that does take bookings loses the controls it uses.
            logger.warning("booking_mode lookup failed for venue %s: %s",
                           venue_id, _bme)
            _vbooks = 0

        result = []
        for row in rows:
            gig = dict(row)
            gig["venue_books"] = _vbooks
            gig["slots"] = _enrich_pay_summary(slots_by_gig.get(gig["id"], []),
                                               gig_row=gig)
            # The lineups to NAME, resolved server side: the venue's public
            # calendar and the city calendar both render these rows, and a
            # booked gig that still lists all four lineups contradicts the
            # booking. See gig_pay.gig_display_lineups.
            _lu = _gp.gig_display_lineups(gig, gig.get("slots"))
            gig["display_lineups"] = _lu
            gig["display_lineup_text"] = ", ".join(_lu)
            # AFTER the enrichment, not before (2026-11-18). The ladder
            # branch of `_enrich_pay_summary` assigns `pay_summary`
            # unconditionally, so computing the settled figure first meant
            # the range overwrote it and this call undid the 2026-11-15 fix
            # for every laddered gig -- measured on gig 759: settled
            # "$10.00 - $15.00" in, published "$5.00 - $10.00" out. The
            # other two callers of `settled_pay_text` already run in this
            # order, which is why only this one was wrong.
            _enrich_pay_summary(gig)
            _st = _gp.settled_pay_text(gig, gig.get("slots"))
            if _st:
                gig["pay_summary"] = _st
            # EVERY act on this gig as one string (2026-11-18). `artist_name`
            # above is `gigs.artist_id` -- NULL on a gig booked slot by slot --
            # COALESCEd to whichever act signed a contract last. It is one
            # name on a night that has two, and any surface that reads it
            # gets that one name. This is the string to read instead.
            gig["artist_names"] = _ga.name_list(_ga.taken(gig.get("slots") or []))
            result.append(gig)

        return result

    except Exception as e:
        logger.error(f"Failed to load gigs. Please try again.: {e}", exc_info=True)
        raise HTTPException(500, f"Failed to load gigs. Please try again.: {str(e)}")


@router.get("/api/gigs/{gig_id}/detail")
def get_gig_detail(gig_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Return full gig detail for deep-link fallback when gig isn't in artist's calendar view."""
    # 2026-11-20 draft sweep: artist-facing only (artist.book-gigs.js is its sole caller).
    from backend.services.gig_visibility import block_if_draft
    block_if_draft(db, gig_id, audience="artist")
    row = db.execute(text("""
        SELECT g.id, g.date, g.start_time, g.end_time, g.pay, g.notes,
               -- See my_gigs: the ladder is the GIG's, so a slot with no rung
               -- of its own is priced against these four or not at all.
               g.pay_solo, g.pay_duo, g.pay_trio, g.pay_full_band,
               g.title, g.artist_type, g.band_formats, g.styles, g.repertoire,
               g.status, g.artist_id, g.venue_id,
               COALESCE(g.is_multi_slot, 0) as is_multi_slot,
               CASE WHEN g.radius_blast_token IS NOT NULL AND g.status = 'open' THEN 1 ELSE 0 END as is_blast_open,
               COALESCE(ven.radius_miles, 20) as blast_radius_miles,
               COALESCE(g.frequency_exempt, 0) as frequency_exempt,
               CASE WHEN (
                        EXISTS (SELECT 1 FROM gig_waitlist wl WHERE wl.gig_id = g.id AND wl.offer_sent = 1 AND (wl.offer_declined = 0 OR wl.offer_declined IS NULL) AND (wl.offer_expires_at IS NULL OR wl.offer_expires_at > datetime('now')))
                        OR EXISTS (SELECT 1 FROM waitlist_offered wo WHERE wo.gig_id = g.id AND wo.offer_expires_at > datetime('now'))
                    ) THEN 1 ELSE 0 END as has_active_waitlist,
               (SELECT el.notification_key FROM gig_email_log el
                WHERE el.gig_id = g.id
                AND el.notification_key IN ('open_gig_4w','open_gig_2w','open_gig_1w','open_gig_36h','cancelled_blast','radius_blast','new_gig_blast')
                ORDER BY el.sent_at DESC LIMIT 1) as last_notification_key,
               (SELECT el.recipient_count FROM gig_email_log el
                WHERE el.gig_id = g.id
                AND el.notification_key IN ('open_gig_4w','open_gig_2w','open_gig_1w','open_gig_36h','cancelled_blast','radius_blast','new_gig_blast')
                ORDER BY el.sent_at DESC LIMIT 1) as last_notification_recipient_count,
               v.venue_name, v.address_line_1, v.address_line_2, v.city, v.state,
               v.latitude as venue_lat, v.longitude as venue_lon,
               a.name as artist_name
        FROM gigs g
        JOIN venues v ON g.venue_id = v.id
        LEFT JOIN artists a ON g.artist_id = a.id
        LEFT JOIN venue_email_notifications ven ON ven.venue_id = g.venue_id AND ven.notification_key = 'radius_blast'
        WHERE g.id = :gid
    """), {"gid": gig_id}).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="Gig not found")
    result = dict(row)
    slots = db.execute(text("""
        SELECT gs.id as slot_id, gs.slot_number, gs.start_time, gs.end_time, gs.pay,
               gs.artist_id, a.name as artist_name, gs.status,
               gs.artist_type, gs.band_formats, gs.styles, gs.repertoire,
               gs.booked_lineup, gs.pay_solo, gs.pay_duo, gs.pay_trio, gs.pay_full_band,
               gs.deal_type, gs.door_pct, gs.guarantee_cents, COALESCE(gs.apply_override,0) as apply_override,
               gs.requires_equipment
        FROM gig_slots gs LEFT JOIN artists a ON gs.artist_id = a.id
        WHERE gs.gig_id = :gid ORDER BY gs.slot_number
    """), {"gid": gig_id}).fetchall()
    result["slots"] = _enrich_pay_summary([dict(s._mapping) for s in slots],
                                          gig_row=result)
    # Gig-level pay_summary too (single-slot gigs don't have door deals yet
    # but this keeps the response shape consistent for the frontend).
    _enrich_pay_summary(result)
    from backend.services import gig_pay as _gp
    # ...and the settled figure on top, for the same reason the calendars
    # need it: this endpoint is the deep-link fallback for a gig the
    # artist's calendar does not hold, so it was the one place a booked
    # laddered gig still answered with a range at the gig level.
    _st = _gp.settled_pay_text(result, result.get("slots"))
    if _st:
        result["pay_summary"] = _st
    # See list_venue_gigs: `artist_name` names at most one act.
    result["artist_names"] = _ga.name_list(_ga.taken(result["slots"]))
    return result


@router.get("/api/gigs/{gig_id}/effective-pay")
def get_gig_effective_pay(gig_id: int, artist_id: int = None, user=Depends(get_current_user), db=Depends(get_db)):
    """Return effective pay for a gig (published pay or venue override for artist). Requires venue access."""
    # 2026-11-20 draft sweep: the pay for a night that has not been announced.
    from backend.services.gig_visibility import block_if_draft
    block_if_draft(db, gig_id, audience="artist")
    from backend.utils import check_venue_access
    gig = db.execute(
        text("SELECT id, venue_id, artist_id, pay FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, gig["venue_id"], user.id)
    aid = artist_id or gig.get("artist_id")
    # `null` when the gig states no figure (2026-11-20). This returned
    # `round(float(None or 0), 2)` = 0.0, so the pending-approval modal
    # showed "$0.00" for a night nobody had priced -- and it OVERWROTE the
    # client's own (correct) "Not specified" to do it. An override is a MAX
    # over a figure and cannot rescue an absent base.
    from backend.services import gig_pay as _gp_ep
    if _gp_ep.first_stated(gig.get("pay")) is None:
        return {"pay": None}
    pay = _get_effective_pay(db, gig["venue_id"], aid, gig.get("pay"))
    return {"pay": round(pay, 2)}


# Mapping of open-gig blast notification keys to their time window in hours.
# Used by _open_blast_bypass_active() to determine if a venue's "blast-all" setting
# for any of these blasts has activated for a given gig date.
_OPEN_GIG_BLAST_WINDOWS = {
    'open_gig_36h': 36,
    'open_gig_1w':  168,    # 7 * 24
    'open_gig_2w':  336,    # 14 * 24
    'open_gig_4w':  672,    # 28 * 24
}


def _open_blast_bypass_active(db, venue_id: int, gig_id: int) -> bool:
    """Return True if the venue's open-gig "blast all nearby artists" has fired
    (or is about to fire) for this gig — meaning non-preferred artists in the
    radius are expected to be able to book.

    Conditions for True:
      - Venue has at least one open-gig blast notification with `blast_all_enabled=1`
        (e.g. open_gig_36h.blast_all_enabled=1)
      - Gig is within or past that notification's time window (so the blast has
        either already gone out, or is currently in its window).

    Without this bypass, a non-preferred artist who received an open-gig blast
    email saying "any artist can book this gig" would hit a 403 "Artist is not
    approved for this venue" — because the existing `radius_blast_token` bypass
    is only set by cancellation blasts, not open-gig blasts.

    See May 2026 changelog for context.
    """
    from sqlalchemy import text as _t
    try:
        # Get the gig's start datetime and the venue's blast-all flags
        gig_row = db.execute(
            _t("SELECT date, start_time FROM gigs WHERE id = :gid AND venue_id = :vid"),
            {"gid": gig_id, "vid": venue_id}
        ).mappings().first()
        if not gig_row or not gig_row.get("date"):
            return False

        # Compute hours until gig (naive interpretation is fine here — we're
        # checking "is now within X hours of gig?" which is tz-independent
        # to within a few hours).
        from datetime import datetime as _dt
        try:
            gig_start = _dt.strptime(
                f"{str(gig_row['date'])[:10]} {(gig_row.get('start_time') or '00:00')[:5]}",
                "%Y-%m-%d %H:%M"
            )
        except Exception:
            return False
        hours_until = (gig_start - _dt.utcnow()).total_seconds() / 3600.0
        if hours_until < 0:
            # Gig already started — no bypass; let other checks (e.g. past-gig) handle.
            return False

        # Look up venue's blast-all flags for each open-gig notification.
        rows = db.execute(
            _t("""
                SELECT notification_key,
                       COALESCE(blast_all_enabled, 0) AS blast_all_enabled,
                       COALESCE(time_value, 0) AS time_value,
                       COALESCE(time_unit, '') AS time_unit
                FROM venue_email_notifications
                WHERE venue_id = :vid
                  AND notification_key IN ('open_gig_36h','open_gig_1w','open_gig_2w','open_gig_4w')
            """),
            {"vid": venue_id}
        ).mappings().all()

        for r in rows:
            if not r["blast_all_enabled"]:
                continue
            # Compute the window-in-hours for this notification key.
            # Prefer the venue-configured time_value/time_unit if set; otherwise
            # fall back to the default mapping above.
            window_h = _OPEN_GIG_BLAST_WINDOWS.get(r["notification_key"], 0)
            tv, tu = r["time_value"], (r["time_unit"] or "").lower()
            if tv and tu:
                try:
                    if tu.startswith("hour"):
                        window_h = int(tv)
                    elif tu.startswith("day"):
                        window_h = int(tv) * 24
                    elif tu.startswith("week"):
                        window_h = int(tv) * 24 * 7
                    elif tu.startswith("month"):
                        window_h = int(tv) * 24 * 30
                except (ValueError, TypeError):
                    pass

            # Audit fix #15 (May 2026): require evidence the blast email
            # actually fired (gig_email_log row) before granting the bypass.
            # Previously the bypass activated on time-window alone, so a
            # non-preferred artist could book the moment the gig entered the
            # window — even before any email had gone out.
            #
            # Audit fix (May 2026 part 10g): accept ANY blast-type email as
            # that evidence, not just the exact open_gig_* key. A recurring
            # gig created INSIDE an already-passed window gets a `new_gig_blast`
            # (which itself sends to non-preferred nearby artists within radius
            # when blast_all is on — see batch_blast at gigs.py:6252) but never
            # an `open_gig_1w` row, because the scheduled 1-week send already
            # passed by creation time. Tying the bypass strictly to the
            # open_gig_* key meant those gigs stayed un-bookable for the very
            # non-preferred artists the venue intended to reach. All of these
            # keys mean "this gig was advertised to non-preferred artists."
            if window_h > 0 and hours_until <= window_h:
                fired = db.execute(
                    _t("""SELECT 1 FROM gig_email_log
                          WHERE gig_id = :gid
                            AND notification_key IN
                                ('open_gig_36h','open_gig_1w','open_gig_2w','open_gig_4w',
                                 'new_gig_blast','radius_blast','cancelled_blast')
                          LIMIT 1"""),
                    {"gid": gig_id}
                ).first()
                if fired:
                    return True

        return False
    except Exception:
        # Any failure → deny bypass; existing preferred-only flow applies.
        return False


PROXIMITY_HOURS = 3  # warn (but don't block) if another booking is within this window


@router.get("/api/gigs/{gig_id}/booking-precheck")
def booking_precheck(gig_id: int, artist_id: int, slot_id: int = None,
                     user=Depends(get_current_user), db=Depends(get_db)):
    """Pre-booking conflict check for the frontend's confirm flow.
    Returns {'overlap': bool, 'within_window': bool, 'minutes_apart': N,
    'other': {gig info}}. Frontend uses 'overlap' to hard-stop the booking
    and 'within_window' to confirm the user wants to proceed despite proximity.

    Does NOT mutate any state — purely informational. The real overlap
    enforcement happens inside the book_gig / book_slot / book_with_contract
    endpoints, so a malicious caller can't skip the precheck."""
    # 2026-11-20 draft sweep: it answers 'may I book this?' for a gig that is not bookable.
    from backend.services.gig_visibility import block_if_draft
    block_if_draft(db, gig_id, audience="artist")
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)

    gig = db.execute(
        text("SELECT id, venue_id, date, start_time, end_time FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")

    if slot_id:
        slot = db.execute(
            text("SELECT start_time, end_time FROM gig_slots WHERE id = :sid AND gig_id = :gid"),
            {"sid": slot_id, "gid": gig_id}
        ).mappings().first()
        if not slot:
            raise HTTPException(404, "Slot not found")
        new_dt = _parse_gig_slot_dt(db, gig["venue_id"], gig["date"],
                                     slot["start_time"], slot["end_time"])
    else:
        new_dt = _parse_gig_slot_dt(db, gig["venue_id"], gig["date"],
                                     gig.get("start_time"), gig.get("end_time"))

    # W-9 (2026-11-16). The five enforcing gates 403 at the moment of
    # booking; until now nothing told the artist beforehand, so the first
    # news of a venue's W-9 requirement arrived after they had already
    # signed a contract preview. Read-only, and from the same helper the
    # gig modal and the preferred-approved email use, so the warning and
    # the 403 cannot disagree.
    try:
        from backend.routes.tax import w9_gate_state
        _w9 = w9_gate_state(db, gig["venue_id"], artist_id)
    except Exception:
        _w9 = None

    if not new_dt:
        return {"overlap": False, "within_window": False,
                "member_blackouts": [], "w9": _w9}

    new_start, new_end = new_dt
    result = _check_artist_time_conflict(db, artist_id, gig_id, new_start, new_end)

    # ALSO surface member-level (user_availability) blackouts that fall on
    # this gig date. These are SOFT warnings — the booking artist confirms
    # through them (band might perform without the unavailable member).
    # (2026-10-05) There is no band-level hard block any more. This warning is
    # the whole mechanism: it names who is away — including anyone booked with
    # another band that night — and the band decides whether the line-up still
    # works.
    try:
        from backend.routes.availability import _member_blackouts_for_gig
        result["member_blackouts"] = _member_blackouts_for_gig(
            db, artist_id, gig.get("date"), current_user_id=user.id
        )
    except Exception:
        result["member_blackouts"] = []
    result["w9"] = _w9

    # Availability this act has already given ANOTHER venue that night
    # (2026-11-21). The owner: *"should be alerted when booking that they
    # already marked available for another gig, then the popup can allow
    # them to unmark them as available."*
    #
    # A warning, never a block. An act can genuinely play 7-9 in one room
    # and 10-12 in another, and the real time collision is refused by
    # `_check_artist_time_conflict` above whatever this says. What makes it
    # worth saying: an availability the act forgets about can still be
    # picked and finalized by the other venue, which is how a double
    # booking arrives without anybody doing anything wrong.
    try:
        from backend.routes.waitlist import _artist_date_conflicts
        _bk, _av = _artist_date_conflicts(db, artist_id, str(gig.get("date") or "")[:10],
                                          exclude_gig_id=gig_id)
        # DOES THIS ONE ACTUALLY CLASH? (2026-12-04)
        #
        # The list above is matched on DATE alone, and the act may well be
        # able to play both -- *"some bands I know play a 1:48 PM gig and
        # then they play again from 7 to 9 PM around town"*. So the dialog
        # used to offer "Book & Keep It" for every row, and for a row whose
        # times really do overlap that choice was taken straight back by
        # `release_other_venues` a moment later. The owner chose to stop
        # offering it there rather than let the automatic rule lose: *"yes
        # first option"*.
        #
        # Asked through `availability_release`'s OWN predicate, never a
        # second copy of the overlap arithmetic. Two copies of this rule is
        # how the screen and the sweep came to disagree in the first place,
        # and the failure is invisible -- both answers look reasonable
        # alone. Fails the same way too: an unusable time answers False, so
        # the dialog offers the choice and the sweep leaves the row be.
        try:
            from backend.services import availability_release as _ar
            _mine = (_ar.window_for(slot["start_time"], slot["end_time"])
                     if slot_id and slot else None) \
                or _ar.window_for(gig.get("start_time"), gig.get("end_time"))
            for _row in _av:
                _row["clashes"] = _ar.night_is_blocked(
                    db, _row["gig_id"], _mine)
        except Exception as _xe:
            # No flag at all reads as "nothing clashes" in the browser,
            # which offers Keep It everywhere -- the pre-fix behaviour, and
            # the safe direction: the act keeps a choice it may not need
            # rather than losing one it does.
            logger.warning("booking-precheck clash flags failed artist=%s "
                           "gig=%s: %s", artist_id, gig_id, _xe)
        result["availability_elsewhere"] = _av
    except Exception as _ce:
        logger.warning("booking-precheck availability lookup failed for "
                       "artist %s gig %s: %s", artist_id, gig_id, _ce)
        result["availability_elsewhere"] = []
    return result


def _check_artist_time_conflict(db, artist_id: int, gig_id: int,
                                 new_start_dt, new_end_dt):
    """Check if booking this slot would conflict with the artist's other bookings.
    Returns dict:
      {'overlap': True,  'other': {gig info}}            → HARD BLOCK
      {'overlap': False, 'within_window': True,  ...}    → WARN ONLY (caller decides)
      {'overlap': False, 'within_window': False}         → CLEAR

    new_start_dt / new_end_dt are timezone-aware datetimes (or both naive in
    the same reference). Caller is responsible for tz-normalizing.
    """
    from sqlalchemy import text as _t
    from datetime import datetime as _dt, timedelta as _td
    from backend.utils import get_venue_timezone_str
    from zoneinfo import ZoneInfo

    # Pull every gig+slot the artist is committed to (booked, pending_contract,
    # pending_venue_approval, awaiting_venue_contract) EXCEPT this one.
    # Jul 2026 refactor: dropped the "single-slot: g.artist_id" leg. Post-
    # backfill every booking has a `gig_slots` row so the slot leg alone
    # covers both shapes. Changed LEFT JOIN → INNER JOIN so the WHERE is
    # simpler.
    rows = db.execute(_t("""
        SELECT g.id as gig_id, g.venue_id, g.date as gig_date,
               g.start_time as g_start, g.end_time as g_end,
               g.title, v.venue_name,
               gs.start_time as s_start, gs.end_time as s_end,
               gs.slot_number, gs.status as slot_status,
               g.status as gig_status
        FROM gigs g
        JOIN venues v ON v.id = g.venue_id
        JOIN gig_slots gs ON gs.gig_id = g.id AND gs.artist_id = :aid
        WHERE g.id != :gid
          AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
    """), {"aid": artist_id, "gid": gig_id}).mappings().all()

    if not rows:
        return {"overlap": False, "within_window": False}

    closest = None
    closest_minutes = None
    overlap_row = None

    for r in rows:
        # Prefer slot times if present (multi-slot), else gig-level times
        st_str = r["s_start"] or r["g_start"]
        et_str = r["s_end"]   or r["g_end"]
        if not st_str or not et_str or not r["gig_date"]:
            continue
        try:
            venue_tz = ZoneInfo(get_venue_timezone_str(db, r["venue_id"]))
            other_start = _dt.strptime(f"{str(r['gig_date'])[:10]} {st_str}", "%Y-%m-%d %H:%M").replace(tzinfo=venue_tz)
            other_end   = _dt.strptime(f"{str(r['gig_date'])[:10]} {et_str}", "%Y-%m-%d %H:%M").replace(tzinfo=venue_tz)
            # Overnight roll: if end <= start, the slot ends after midnight
            if other_end <= other_start:
                other_end = other_end + _td(days=1)
        except Exception:
            continue

        # Overlap: max(starts) < min(ends)
        latest_start  = max(new_start_dt, other_start)
        earliest_end  = min(new_end_dt, other_end)
        if latest_start < earliest_end:
            overlap_row = r
            break  # hard block, no need to look further

        # Proximity: closest distance between this booking and the new one
        if other_end <= new_start_dt:
            gap = (new_start_dt - other_end).total_seconds() / 60.0
            direction = "before"
        elif new_end_dt <= other_start:
            gap = (other_start - new_end_dt).total_seconds() / 60.0
            direction = "after"
        else:
            gap = 0.0
            direction = "overlap"  # caught above
        if closest_minutes is None or gap < closest_minutes:
            closest_minutes = gap
            closest = {"row": r, "direction": direction,
                       "other_start": other_start, "other_end": other_end}

    def _fmt(r):
        return {
            "gig_id": r["gig_id"],
            "venue_name": r["venue_name"],
            "gig_date": str(r["gig_date"])[:10],
            "start_time": r["s_start"] or r["g_start"],
            "end_time":   r["s_end"]   or r["g_end"],
            "title": r["title"] or "",
            "slot_number": r["slot_number"],
        }

    if overlap_row is not None:
        return {"overlap": True, "other": _fmt(overlap_row)}

    if closest_minutes is not None and closest_minutes <= PROXIMITY_HOURS * 60:
        r = closest["row"]
        return {
            "overlap": False,
            "within_window": True,
            "minutes_apart": int(closest_minutes),
            "direction": closest["direction"],  # 'before' = other ends before new starts
            "other": _fmt(r),
        }

    return {"overlap": False, "within_window": False}


def _enforce_no_artist_time_overlap(db, artist_id: int, gig_id: int, venue_id: int,
                                     gig_date, start_time, end_time):
    """Raise HTTPException(403, 'TIME_OVERLAP: ...') if the artist is already
    committed to another gig that overlaps this slot's time window. No-op
    when slot times are missing or the artist has no conflict."""
    dt_pair = _parse_gig_slot_dt(db, venue_id, gig_date, start_time, end_time)
    if not dt_pair:
        return
    new_start, new_end = dt_pair
    conflict = _check_artist_time_conflict(db, artist_id, gig_id, new_start, new_end)
    if conflict.get("overlap"):
        other = conflict["other"]
        raise HTTPException(403,
            f"TIME_OVERLAP: You're already booked at {other['venue_name']} "
            f"on {other['gig_date']} from {other['start_time']} to {other['end_time']}. "
            f"Cancel that booking first if you want to take this one instead.")


def _parse_gig_slot_dt(db, venue_id: int, gig_date, start_time, end_time):
    """Build timezone-aware (start_dt, end_dt) for a gig/slot in the venue's tz.
    Handles overnight (end <= start → end is next day). Returns None on bad input."""
    from datetime import datetime as _dt, timedelta as _td
    from backend.utils import get_venue_timezone_str
    from zoneinfo import ZoneInfo
    if not gig_date or not start_time or not end_time:
        return None
    try:
        tz = ZoneInfo(get_venue_timezone_str(db, venue_id))
        s = _dt.strptime(f"{str(gig_date)[:10]} {start_time}", "%Y-%m-%d %H:%M").replace(tzinfo=tz)
        e = _dt.strptime(f"{str(gig_date)[:10]} {end_time}",   "%Y-%m-%d %H:%M").replace(tzinfo=tz)
        if e <= s:
            e = e + _td(days=1)
        return (s, e)
    except Exception:
        return None


# BOOK GIG (ARTIST) - COMPLETELY REWRITTEN

def _check_artist_matches_gig(db, gig: dict, artist_id: int, slot_id: int = None) -> None:
    """Hard-block bookings where the artist's type or lineup doesn't match
    what the gig (or specific slot) requires.

    Mirrors the artist.book-gigs.js frontend 'blocked' classification
    (lines 604-612) — the UI hides the Book button on a mismatch, but a
    direct API call would otherwise still go through. This server-side
    gate closes that gap so the rules apply at the only layer that
    matters: artist.book-gigs.js doing the UI, this function doing
    the contract.

    Rules:
      - If the requirement has artist_type set, artist.artist_type must
        equal it. A Comedian cannot book a Live Band gig.
      - If the requirement is 'Live Band' AND band_formats is set AND
        the artist's profile has band_formats, require at least one
        overlap. A Full-Band-only artist cannot book a Solo-only gig.
      - Styles (Country, Hip-Hop, etc.) are NOT gated — venues set
        styles as guidance, not a hard filter. A country band playing
        a rock-listed gig is a venue/artist decision, not a system one.

    slot_id: when provided, prefer the slot's per-slot artist_type +
    band_formats (multi-slot gigs can require different lineups per
    slot). Falls back to gig-level when slot has no per-slot override.
    """
    artist = db.execute(
        text("SELECT artist_type, band_formats FROM artists WHERE id = :aid"),
        {"aid": artist_id}
    ).mappings().first()
    if not artist:
        return  # auth check is elsewhere; nothing to compare against

    # Pull the requirement — slot-level when slot_id provided (multi-slot
    # gigs can override per slot), else gig-level.
    req_type = (gig.get("artist_type") or "").strip()
    req_fmts = gig.get("band_formats") or ""
    if slot_id:
        _slot = db.execute(
            text("SELECT artist_type, band_formats FROM gig_slots WHERE id = :sid"),
            {"sid": slot_id}
        ).mappings().first()
        if _slot:
            _st = (_slot.get("artist_type") or "").strip()
            _sf = _slot.get("band_formats") or ""
            if _st: req_type = _st
            if _sf: req_fmts = _sf

    a_type = (artist.get("artist_type") or "").strip()
    if req_type and a_type and req_type != a_type:
        raise HTTPException(
            400,
            f"ARTIST_TYPE_MISMATCH: This gig requires {req_type}; your artist "
            f"is registered as {a_type}. Switch to a matching artist account "
            f"or skip this gig."
        )

    if req_type == "Live Band":
        req_set = {f.strip() for f in str(req_fmts).split(",") if f.strip()}
        artist_set = {f.strip() for f in str(artist.get("band_formats") or "").split(",") if f.strip()}
        if req_set and artist_set and not (req_set & artist_set):
            req_str = ", ".join(sorted(req_set))
            yours_str = ", ".join(sorted(artist_set)) or "none on file"
            raise HTTPException(
                400,
                f"LINEUP_MISMATCH: This gig requires lineup {req_str}; your "
                f"artist offers {yours_str}. At least one option must overlap."
            )


def _run_prebooking_checks(db, gig_id: int, artist_id: int, venue_id: int,
                           gig_date: str, blast_token: str = "",
                           hold_token: str = "") -> dict:
    """
    Run ALL pre-booking checks for any booking path.
    Returns dict with check results (pref, token_valid, etc).
    Raises HTTPException on any failure.
    """
    from sqlalchemy import text as _t

    # 1. Ban check — always blocks. One gate (2026-11-21): there were nine
    #    copies of this SELECT, and a local copy of a gate is correct exactly
    #    until the real one is tightened.
    from backend.services.venue_bans import block_if_banned as _block_banned
    _block_banned(db, venue_id, artist_id)

    # 2. Blast token / preferred check
    gig_token = db.execute(_t("SELECT radius_blast_token FROM gigs WHERE id=:gid"),
                           {"gid": gig_id}).scalar()
    token_valid = bool(gig_token) and (not blast_token or tokens_match(blast_token, gig_token))

    if not token_valid:
        pref = db.execute(_t("""SELECT status, frequency_days_override
                                FROM preferred_artists
                                WHERE venue_id=:vid AND artist_id=:aid"""),
                          {"vid": venue_id, "aid": artist_id}).mappings().first()
        if not pref or pref["status"] != "approved":
            # FIX (May 2026): also bypass preferred-status check if the venue has
            # `blast_all_enabled=1` for an open-gig notification whose window has
            # been reached. Otherwise non-preferred artists who received the
            # "any artist can book this gig" email would hit this 403.
            if _open_blast_bypass_active(db, venue_id, gig_id):
                pref = {"status": "blast", "frequency_days_override": None}
            elif _booking_mode.hold_invited(db, gig_id, hold_token,
                                            artist_id=artist_id):
                # 2026-11-23: a hold offer the VENUE sent is the venue's own
                # authorization, exactly as a blast token is -- and the
                # bypass is placed beside that one so both widen the same
                # gate in the same way and keep every check below.
                #
                # Found verifying the two booking models end to end. Without
                # this the SAME offer books or 403s depending on whether the
                # venue has contracts switched on: `respond_to_hold_offer`
                # (no contract) has no preferred gate and books it, while
                # `book_with_contract` runs this function and answered
                # "Artist is not approved for this venue" -- AFTER the act
                # had signed. At a `venue_books` venue every booking arrives
                # through an offer, so there it refused the act the venue
                # had hand-picked; the hold rotation at an ordinary venue
                # hits it too, which is why the fix is here and not in the
                # hand-booking module.
                #
                # `hold_invited` verifies the token against an undeclined
                # `source='hold'` row for THIS gig and THIS artist. A bare
                # truthiness test would turn a product fix into an
                # authorization bypass.
                pref = {"status": "hold", "frequency_days_override": None}
            else:
                raise HTTPException(403, "Artist is not approved for this venue")
    else:
        pref = {"status": "approved", "frequency_days_override": None}

    # 3. W9 check
    vtax = db.execute(_t("SELECT require_w9 FROM venue_tax_settings WHERE venue_id=:vid"),
                      {"vid": venue_id}).first()
    if vtax and vtax[0]:
        # TZ FIX (May 21 2026): venue-local year, not server UTC date.
        from datetime import datetime as _dt
        from backend.utils import get_venue_timezone as _gvt
        _current_year = _dt.now(_gvt(db, venue_id)).year
        w9 = db.execute(_t("SELECT tax_year FROM w9_forms WHERE entity_type='artist' AND entity_id=:aid ORDER BY tax_year DESC LIMIT 1"),
                        {"aid": artist_id}).first()
        if not w9 or w9[0] < _current_year:
            raise HTTPException(403, "W9_REQUIRED: This venue requires an up-to-date W-9 on file before booking.")

    # 4. Frequency check (waived on blast token or blast window)
    # TZ FIX (May 21 2026): use venue-local "today" so days_until matches the
    # venue's calendar day, not server UTC. Same bug pattern fixed in
    # book_slot on 2026-05-11 (commit a932ea8) — _run_prebooking_checks
    # was missed at the time, so book-with-contract still 403'd a TONIGHT
    # multi-slot booking when the server (UTC) had already rolled to
    # tomorrow but the venue (Pacific) hadn't.
    _blast_waives = token_valid
    if not _blast_waives:
        try:
            from datetime import date as _dc, datetime as _dt
            from backend.utils import get_venue_timezone as _gvt
            _today = _dt.now(_gvt(db, venue_id)).date()
            _gig_d = _dc.fromisoformat(str(gig_date)[:10])
            _days = (_gig_d - _today).days
            if _days >= 0:
                # Jul 2026 fix: also require waive_frequency=1 on the row. When
                # the venue enables a reminder but explicitly turns waive_freq
                # OFF, we should NOT lift the frequency limit — send the email
                # but respect the venue's cadence policy. Prior version treated
                # every enabled window as auto-waive, which contradicted the
                # per-row toggle we shipped in the July 3 consolidation.
                _brows = db.execute(_t("""SELECT time_value, time_unit FROM venue_email_notifications
                                         WHERE venue_id=:vid AND notification_key IN ('open_gig_36h','open_gig_1w')
                                           AND enabled=1 AND COALESCE(waive_frequency, 1) = 1"""),
                                    {"vid": venue_id}).mappings().all()
                for _br in _brows:
                    _tv, _tu = _br["time_value"], _br["time_unit"]
                    _w = _tv/24 if _tu == "hours" else (_tv if _tu == "days" else _tv*7)
                    if _days <= _w:
                        _blast_waives = True
                        break
        except Exception:
            pass

    # Venue-set frequency-exempt waiver — mirrors book_gig at line ~2407.
    # Without this branch, multi-slot bookings via book_with_contract +
    # contract-required venues silently 403'd freq-exempt artists.
    _exempt_row = db.execute(_t("SELECT COALESCE(frequency_exempt,0) as fx FROM gigs WHERE id=:gid"),
                              {"gid": gig_id}).mappings().first()
    if _exempt_row and _exempt_row.get("fx"):
        _blast_waives = True

    if not _blast_waives:
        freq = db.execute(_t("""SELECT COALESCE(pa.frequency_days_override, v.artist_frequency_days) as freq_days
                                FROM preferred_artists pa JOIN venues v ON v.id=pa.venue_id
                                WHERE pa.venue_id=:vid AND pa.artist_id=:aid"""),
                          {"vid": venue_id, "aid": artist_id}).mappings().first()
        if (freq and (freq["freq_days"] or 0) > 0
                and not _booking_mode.frequency_waived(db, venue_id)):
            # A HAND-BOOKED VENUE CHOSE THIS NIGHT ITSELF, so the limit
            # has nothing left to protect against (2026-12-02). Named
            # once in `booking_mode.frequency_waived`; see it for why
            # the MODE is the right scope and why a rotation hold at an
            # artist-books venue deliberately keeps its limit.
            # Jul 2026 refactor: dropped `g.artist_id=:aid OR` leg — slot-
            # only covers both shapes post-backfill.
            # 2026-08-08 audit fix (same class as #5-7): outer `g.status IN`
            # excluded partial multi-slot gigs at this venue where the
            # artist held a booked slot but the parent was still 'open'.
            # An artist could then book too frequently. Slot-side status
            # filter alone is correct — a booked slot at the venue counts
            # against the freq policy regardless of parent status.
            close = db.execute(_t("""SELECT g.date FROM gigs g
                                     JOIN gig_slots gs ON gs.gig_id=g.id AND gs.artist_id=:aid
                                     WHERE g.venue_id=:vid AND g.id!=:gid
                                       AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                                     ORDER BY ABS(JULIANDAY(g.date)-JULIANDAY(:d)) LIMIT 1"""),
                               {"vid": venue_id, "aid": artist_id, "gid": gig_id, "d": gig_date}).mappings().first()
            if close:
                from datetime import datetime as _dt
                d1 = _dt.strptime(str(gig_date)[:10], "%Y-%m-%d")
                d2 = _dt.strptime(str(close["date"])[:10], "%Y-%m-%d")
                apart = abs((d1-d2).days)
                if apart <= freq["freq_days"]:
                    needed = freq["freq_days"] + 1 - apart
                    dir_msg = f"You have a gig {'before' if d2>d1 else 'after'} this one on {d2.strftime('%b %d, %Y')}."
                    raise HTTPException(403,
                        f"This venue requires more than {freq['freq_days']} days between performances. "
                        f"{dir_msg} Gigs must be at least {needed} more day{'s' if needed!=1 else ''} apart.")

    # 5. Waitlist lock
    active_offer = db.execute(_t("""SELECT artist_id FROM gig_waitlist
                                    WHERE gig_id=:gid AND offer_sent=1
                                    AND (offer_declined=0 OR offer_declined IS NULL)
                                    AND (offer_expires_at IS NULL OR offer_expires_at > datetime('now'))
                                    ORDER BY id ASC LIMIT 1"""), {"gid": gig_id}).mappings().first()
    if not active_offer:
        active_offer = db.execute(_t("""SELECT artist_id FROM waitlist_offered
                                        WHERE gig_id=:gid AND offer_expires_at>datetime('now')
                                        ORDER BY id ASC LIMIT 1"""), {"gid": gig_id}).mappings().first()
    if active_offer and active_offer["artist_id"] != artist_id:
        raise HTTPException(403, "WAITLIST_LOCKED: This gig has an active waitlist offer to another artist.")

    # 6. (2026-10-05) The artist-level blackout block that used to sit here is
    #    gone, along with the table behind it. It refused the booking outright,
    #    which is the wrong call for a band: a four-piece whose drummer is away
    #    is still a trio. Whoever is booking is a band member and already sees
    #    the member-availability warning naming who is out, so the decision
    #    belongs to them. See services/member_availability.py.

    # 7. Stripe Connect onboarding gate (Audit fix May 2026).
    #    Frontend `artist-stripe-payment.js:checkArtistPaymentMethod` already
    #    blocks the Book button when onboarding isn't complete, but a direct
    #    API call (or stale frontend state) could still book the gig — and
    #    the payout would silently `transfer_failed` the day after.
    # Test Mode removed (Jul 1 2026): this now hard-blocks unconditionally.
    try:
        _eps = db.execute(_t("""SELECT COALESCE(stripe_connect_onboarding_complete, 0) as ok
                                 FROM entity_payment_settings
                                 WHERE entity_type = 'artist' AND entity_id = :aid"""),
                          {"aid": artist_id}).mappings().first()
        if not _eps or not int(_eps["ok"] or 0):
            raise HTTPException(
                402,
                "STRIPE_ONBOARDING_INCOMPLETE: Connect your payout account in your artist Payments tab before booking."
            )
    except HTTPException:
        raise
    except Exception:
        # Defensive: if the settings table or column is missing, fall through
        # rather than blocking bookings. The scheduler is the real backstop.
        pass

    # Artist type + lineup match — hard gate. Frontend already hides the
    # Book button for mismatches, but a curl-direct caller would skip
    # that. Pulled here so every booking path that uses _run_prebooking_
    # checks (book_with_contract today, future ones tomorrow) gets it
    # for free. book_gig / book_slot, which inline their own pref check,
    # call _check_artist_matches_gig directly below.
    try:
        _gig_for_check = db.execute(
            text("SELECT artist_type, band_formats FROM gigs WHERE id = :gid"),
            {"gid": gig_id}
        ).mappings().first()
        if _gig_for_check:
            _check_artist_matches_gig(db, dict(_gig_for_check), artist_id)
    except HTTPException:
        raise

    return {"token_valid": token_valid, "pref": pref}


@router.post("/api/gigs/{gig_id}/book")
def book_gig(
    gig_id: int,
    request: Request,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    # A suspended venue cannot take a new booking, from either side. The
    # gig is already out of the artist calendar, so this fires on a stale
    # page or a direct POST.
    from backend.services.venue_suspension import block_gig_if_suspended
    block_gig_if_suspended(db, gig_id, audience="artist")
    # 2026-11-20: and refuse a gig the venue has not published.
    # Beside the suspension gate deliberately -- these two answer the
    # same question (may this artist commit to this gig at all?) and
    # keeping them adjacent is what stops the next one being added to
    # only some of the doors.
    from backend.services.gig_visibility import block_if_draft
    block_if_draft(db, gig_id, audience="artist")
    # 2026-11-20 (Phase 1): and refuse it outright at a venue that books
    # its own line-up. There the artist marks availability instead, and
    # the venue picks -- so a direct booking would hand them a night they
    # never chose.
    from backend.services.booking_mode import block_direct_booking
    block_direct_booking(db, gig_id)
    # 2026-11-23: and not at a venue that has not gone live. The owner,
    # asked whether a stale link should still be able to book one:
    # *"2 no shouldnt happen."* AFTER `block_direct_booking`, so a
    # hand-booking venue's own roster -- the only artists who can
    # legitimately see a hidden venue's dates -- get that gate's answer
    # in the venue's terms rather than a bare 404.
    from backend.services.gig_visibility import block_booking_if_venue_hidden
    block_booking_if_venue_hidden(db, gig_id)

    # CRITICAL FIX: Get artist_id from query params
    artist_id = request.query_params.get('artist_id')
    
    if not artist_id:
        # Fallback: try to get from user's artists
        artist = db.execute(
            text("SELECT id FROM artists WHERE user_id = :uid LIMIT 1"),
            {"uid": user.id}
        ).mappings().first()
        
        if not artist:
            raise HTTPException(403, "No artist profile found")
        artist_id = artist["id"]
    else:
        # v97: Check BOTH direct ownership AND entity_users access.
        # Jul 2026: also exclude tombstoned artists (deleted_at IS NOT NULL)
        # so a deleted artist can't be re-attached to a new booking. The
        # row survives for historical joins but is inert for future actions.
        artist = db.execute(
            text("""
                SELECT a.id FROM artists a
                WHERE a.id = :aid
                AND a.deleted_at IS NULL
                AND (
                    a.user_id = :uid
                    OR EXISTS (
                        SELECT 1 FROM entity_users eu
                        WHERE eu.entity_type = 'artist'
                        AND eu.entity_id = a.id
                        AND eu.user_id = :uid
                    )
                )
            """),
            {"aid": int(artist_id), "uid": user.id}
        ).mappings().first()

        if not artist:
            raise HTTPException(403, "Artist does not belong to you or has been deleted")
        artist_id = int(artist_id)

    # Load gig — also pull artist_type + band_formats so the match-gate
    # below can run without a second SELECT.
    gig = db.execute(
        text("""
            SELECT id, venue_id, status, hold_status, date, start_time, artist_id, artist_type, band_formats,
                   pay, pay_solo, pay_duo, pay_trio, pay_full_band,
                   COALESCE(frequency_exempt, 0) as frequency_exempt
            FROM gigs
            WHERE id = :gid
        """),
        {"gid": gig_id}
    ).mappings().first()

    if not gig:
        raise HTTPException(404, "Gig not found")

    # 2026-08-08 audit fix (finding #12): mirror book_slot's hold_status
    # guard (routes/gigs.py:5003). The current frontend routes all
    # held-gig bookings through /book-with-contract with a hold_token,
    # so this is not reachable via the UI — but a curl-direct call by
    # the currently-offered artist would claim the slot AND freeze the
    # hold rotation (no re-offer to the next artist, hold_status stays
    # 'active', gig hidden from public search). Defense-in-depth.
    _hold_token = (request.query_params.get("hold_token") or "").strip()
    if gig.get("hold_status") in ("active", "exhausted") and not _hold_token:
        raise HTTPException(
            403,
            "This gig is currently held for another artist and cannot be booked directly."
        )

    # Artist type + lineup match gate — see _check_artist_matches_gig
    # docstring. Hard 400 on mismatch. Mirrors the frontend's "blocked"
    # state so curl-direct callers can't slip past.
    _check_artist_matches_gig(db, dict(gig), artist_id)

    # ── Waitlist lock ────────────────────────────────────────────────────────
    # If an exclusive sequential offer is active for this gig, ONLY the artist
    # who received that offer may book. Everyone else is blocked until the offer
    # expires or is declined, then the next artist gets their turn.
    active_offer = db.execute(
        text("""
            SELECT artist_id, offer_expires_at
            FROM gig_waitlist
            WHERE gig_id = :gid
              AND offer_sent = 1
              AND (offer_declined = 0 OR offer_declined IS NULL)
              AND (offer_expires_at IS NULL OR offer_expires_at > datetime('now'))
            ORDER BY id ASC LIMIT 1
        """),
        {"gid": gig_id}
    ).mappings().first()

    if not active_offer:
        # Also check waitlist_offered (row deleted from gig_waitlist on notification)
        active_offer = db.execute(
            text("""SELECT artist_id, offer_expires_at FROM waitlist_offered
                     WHERE gig_id = :gid AND offer_expires_at > datetime('now')
                     ORDER BY id ASC LIMIT 1"""),
            {"gid": gig_id}
        ).mappings().first()

    if active_offer and active_offer["artist_id"] != artist_id:
        raise HTTPException(403, "WAITLIST_LOCKED: This gig has an active waitlist offer to another artist. Please wait for their response before booking.")

    # Allow re-booking if this artist already has a pending_venue_approval on this gig
    if gig["status"] == "pending_venue_approval" and gig.get("artist_id") == artist_id:
        pass  # Artist re-submitting their own pending gig — allow through
    elif gig["status"] != "open":
        raise HTTPException(403, "Gig is not open")

    # FIX (May 21 2026): hard-block if booking this gig would overlap the
    # artist's other commitments at ANY venue. Proximity warning (within 3h)
    # is surfaced by the precheck endpoint — frontend handles confirm flow.
    _enforce_no_artist_time_overlap(db, artist_id, gig_id, gig["venue_id"],
                                    gig.get("date"), gig.get("start_time"), gig.get("end_time"))

    # Check preferred approval — bypass if:
    #   a) a valid radius_blast_token is presented (email deep-link path), OR
    #   b) gig.is_blast_open (calendar direct path — token already stamped on gig)
    blast_token_param = request.query_params.get('blast_token') or ''
    gig_token_row = db.execute(
        text("SELECT radius_blast_token FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    token_valid = (
        # Email token match
        (
            blast_token_param
            and gig_token_row
            and gig_token_row["radius_blast_token"]
            and blast_token_param == gig_token_row["radius_blast_token"]
        )
        # OR calendar direct — gig simply has blast token set (is_blast_open)
        or (gig_token_row and gig_token_row["radius_blast_token"] is not None)
    )

    # Ban check — always blocks, even on blast. One gate; see venue_bans.
    from backend.services.venue_bans import block_if_banned as _block_banned
    _block_banned(db, gig["venue_id"], artist_id)

    if not token_valid:
        pref = db.execute(
            text("""
                SELECT status, frequency_days_override
                FROM preferred_artists
                WHERE venue_id = :vid
                  AND artist_id = :aid
            """),
            {
                "vid": gig["venue_id"],
                "aid": artist_id
            }
        ).mappings().first()

        if not pref or pref["status"] not in ("approved",):
            # FIX (May 2026): same bypass as elsewhere — if the venue has
            # blast_all_enabled=1 for an open-gig blast whose window has been
            # reached, allow non-preferred artists to book.
            if _open_blast_bypass_active(db, gig["venue_id"], gig_id):
                logger.info(f"[BOOK_GIG] open-blast-all bypass — artist {artist_id} booking gig {gig_id}")
                pref = {"status": "blast", "frequency_days_override": None}
            else:
                raise HTTPException(403, "Artist is not approved for this venue")
    else:
        logger.info(f"[BOOK_GIG] blast bypass — artist {artist_id} booking open blast gig {gig_id}")
        pref = {"status": "approved", "frequency_days_override": None}

    # Check if venue requires W9
    venue_tax = db.execute(
        text("SELECT require_w9 FROM venue_tax_settings WHERE venue_id = :vid"),
        {"vid": gig["venue_id"]}
    ).first()
    if venue_tax and venue_tax[0]:
        # TZ FIX: use venue-local "today" so year boundary follows the venue's
        # clock, not server UTC. Otherwise a Pacific venue at 11pm Dec 31 would
        # see UTC = Jan 1 and fail a Dec 31 booking on W-9 grounds.
        from backend.utils import get_venue_timezone
        _w9_tz = get_venue_timezone(db, gig["venue_id"])
        current_year = datetime.now(_w9_tz).year
        w9 = db.execute(
            text("SELECT tax_year FROM w9_forms WHERE entity_type = 'artist' AND entity_id = :aid ORDER BY tax_year DESC LIMIT 1"),
            {"aid": artist_id}
        ).first()
        if not w9 or w9[0] < current_year:
            raise HTTPException(403, "W9_REQUIRED: This venue requires an up-to-date W-9 on file before booking. Please complete your W-9 in the Taxes tab.")

    # Check frequency limitation (skip if gig is frequency_exempt OR valid blast token OR within blast window)
    # Blast window: if the venue has open_gig_36h/open_gig_1w enabled and the gig is within
    # that window, preferred artists have frequency limits waived (they should be able to book).
    _within_blast_window = False
    if not gig["frequency_exempt"] and not token_valid:
        try:
            from datetime import date as _date_cls
            # TZ FIX: use venue-local "today" so days_until matches the venue's
            # calendar day, not server UTC. Off-by-1 near UTC midnight would
            # mis-classify blast windows for west-coast venues.
            from backend.utils import get_venue_timezone as _gvt
            _today = datetime.now(_gvt(db, gig["venue_id"])).date()
            _gig_date = _date_cls.fromisoformat(str(gig["date"])[:10])
            _days_until = (_gig_date - _today).days
            if _days_until >= 0:
                # Jul 2026 fix: gate on waive_frequency — see explanation in
                # _run_prebooking_checks. Venue that disables waive on 1w wants
                # reminders sent but NOT freq waived — respect that here.
                _blast_rows = db.execute(
                    text("""SELECT notification_key, time_value, time_unit
                            FROM venue_email_notifications
                            WHERE venue_id = :vid
                              AND notification_key IN ('open_gig_36h','open_gig_1w')
                              AND enabled = 1
                              AND COALESCE(waive_frequency, 1) = 1"""),
                    {"vid": gig["venue_id"]}
                ).mappings().all()
                for _br in _blast_rows:
                    _tv, _tu = _br["time_value"], _br["time_unit"]
                    _window_days = _tv / 24 if _tu == "hours" else (_tv if _tu == "days" else _tv * 7)
                    if _days_until <= _window_days:
                        _within_blast_window = True
                        break
        except Exception:
            pass

    if not gig["frequency_exempt"] and not token_valid and not _within_blast_window:
        freq_limit = db.execute(
            text("""
                SELECT 
                    COALESCE(pa.frequency_days_override, v.artist_frequency_days) as freq_days
                FROM preferred_artists pa
                JOIN venues v ON v.id = pa.venue_id
                WHERE pa.venue_id = :vid AND pa.artist_id = :aid
            """),
            {"vid": gig["venue_id"], "aid": artist_id}
        ).mappings().first()
        
        # 0 = no restriction (venue override allows any booking)
        if (freq_limit and (freq_limit["freq_days"] or 0) > 0
                and not _booking_mode.frequency_waived(db, gig["venue_id"])):
            # A HAND-BOOKED VENUE CHOSE THIS NIGHT ITSELF, so the limit
            # has nothing left to protect against (2026-12-02). Named
            # once in `booking_mode.frequency_waived`; see it for why
            # the MODE is the right scope and why a rotation hold at an
            # artist-books venue deliberately keeps its limit.
            # Find closest booked gig in EITHER direction (past or future)
            # Check both gigs.artist_id (legacy) AND gig_slots.artist_id (slot-based)
            # gigs.artist_id is NULL for slot-based gigs until all slots booked
            closest_gig = db.execute(
                text("""
                    SELECT g.date
                    FROM gigs g
                    WHERE g.venue_id = :vid
                      AND g.id != :current_gig_id
                      -- Audit fix (May 2026 part 8): include in-flight states
                      -- so an artist with a contract-pending booking can't
                      -- bypass the venue's frequency policy.
                      AND g.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                      AND (
                          g.artist_id = :aid
                          OR EXISTS (
                              SELECT 1 FROM gig_slots gs
                              WHERE gs.gig_id = g.id AND gs.artist_id = :aid
                                AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                          )
                      )
                    ORDER BY ABS(JULIANDAY(g.date) - JULIANDAY(:gig_date))
                    LIMIT 1
                """),
                {"vid": gig["venue_id"], "aid": artist_id, "current_gig_id": gig_id, "gig_date": gig["date"]}
            ).mappings().first()
            
            if closest_gig:
                closest_date = datetime.strptime(closest_gig["date"], "%Y-%m-%d")
                current_date = datetime.strptime(gig["date"], "%Y-%m-%d")
                
                days_apart = abs((current_date - closest_date).days)
                
                if days_apart <= freq_limit["freq_days"]:
                    days_needed = freq_limit["freq_days"] + 1 - days_apart
                    if closest_date > current_date:
                        direction_msg = f"You have a gig booked {days_apart} days later on {closest_date.strftime('%b %d, %Y')}."
                    else:
                        direction_msg = f"You last performed {days_apart} days ago on {closest_date.strftime('%b %d, %Y')}."
                    raise HTTPException(
                        403,
                        f"This venue requires more than {freq_limit['freq_days']} days between performances. "
                        f"{direction_msg} "
                        f"Gigs must be at least {days_needed} more day{'s' if days_needed != 1 else ''} apart."
                    )

    # FIX (May 2026 audit #5): block booking if the artist has a blackout
    # covering the gig date. book_slot already enforces this (~line 3091); the
    # single-slot path was missing it, so an artist with a blackout could still
    # book single-slot gigs through this endpoint.
    # (2026-10-05) Artist-level blackout check removed. It refused the booking
    # outright; a band missing one member is still a smaller band, and the
    # member-availability warning already names who is out so the person
    # booking — always a band member — can decide. See
    # services/member_availability.py.

    # Audit fix (May 2026): Stripe Connect onboarding gate. Frontend already
    # blocks the Book button, but a direct API call would otherwise produce
    # a confirmed booking whose payout silently transfer_fails next day.
    # Test Mode removed (Jul 1 2026): this hard-blocks unconditionally.
    try:
        _eps = db.execute(
            text("""SELECT COALESCE(stripe_connect_onboarding_complete, 0) as ok
                    FROM entity_payment_settings
                    WHERE entity_type = 'artist' AND entity_id = :aid"""),
            {"aid": artist_id}
        ).mappings().first()
        if not _eps or not int(_eps["ok"] or 0):
            raise HTTPException(
                402,
                "STRIPE_ONBOARDING_INCOMPLETE: Connect your payout account in your artist Payments tab before booking."
            )
    except HTTPException:
        raise
    except Exception:
        pass

    # (Dead code removed Jun 2026: an unused override query lived here
    # — the real override is applied later at line ~2561 against the
    # OPEN SLOT, not the parent gig.pay. Keeping a leftover query
    # invited the bug of someone reading the wrong-status value.)

    # Same-day booking: only require approval for non-preferred (radius) artists.
    # Preferred artists book directly even on same-day.
    #
    # Audit fix (May 2026 part 2): the previous check inspected `pref`, which
    # may have been REPLACED above with a synthetic `{"status":"approved"}`
    # dict when a blast token was used (line 1741) or with `{"status":"blast"}`
    # for an open-blast bypass (line 1736). A blast-bypassed non-preferred
    # artist would then incorrectly skip the venue-approval flow on a
    # same-day booking. Re-read the underlying preferred_artists row so the
    # check reflects real preferred status, not the synthetic bypass value.
    _real_pref_status_row = db.execute(
        text("""SELECT status FROM preferred_artists
                WHERE venue_id = :vid AND artist_id = :aid"""),
        {"vid": gig["venue_id"], "aid": artist_id}
    ).first()
    _is_preferred_artist = bool(
        _real_pref_status_row and _real_pref_status_row[0] == "approved"
    )
    _ensure_approval_columns(db)

    # Per-lineup pay (2026-11-15). Resolved HERE, above the approval branch,
    # because that branch claims a slot of its own and returns early — a
    # lineup resolved after it would never reach an approval-gated booking,
    # and the contract for it would name no lineup. Same helper the
    # slot-level path uses; (None, None) on a flat gig.
    from backend.services import gig_pay as _gp
    try:
        _booked_lineup, _rung = _gp.resolve_for_booking(
            db, gig, artist_id,
            requested=request.query_params.get("lineup"))
    except _gp.LineupError as _le:
        raise HTTPException(400, _le.detail)

    # 2026-09-16: gate broadened from "same-day only" to "any non-preferred
    # booking" when the venue has the approval toggle on. Preferred artists
    # still auto-book. Toggle off → auto-book for everyone. See
    # `_venue_requires_non_preferred_approval` for the policy details.
    if (not _is_preferred_artist
            and _venue_requires_non_preferred_approval(db, gig.get("venue_id"))):
        db.execute(
            text("""
                UPDATE gigs
                SET artist_id = :aid,
                    status = 'pending_venue_approval',
                    approval_requested_at = :now
                WHERE id = :gid
            """),
            {"aid": artist_id, "now": _utcnow_naive().isoformat(), "gid": gig_id}
        )
        # FIX (May 2026 audit #3): also mark the open slot as pending_venue_approval
        # with the requesting artist's id. Previously only the gigs row was updated,
        # leaving gig_slots in 'open' with artist_id=NULL. On approval, the gig-level
        # branch in approve_booking would only flip gigs.status to 'booked' without
        # touching the slot — slot stayed open, transactions were created with
        # slot_id=None, and later cancel paths matching by gig_slots.artist_id
        # couldn't find the booking.
        _open_slot_for_approval = db.execute(
            text("SELECT id FROM gig_slots WHERE gig_id = :gid AND status = 'open' ORDER BY slot_number ASC LIMIT 1"),
            {"gid": gig_id}
        ).mappings().first()
        if _open_slot_for_approval:
            # Audit RED fix (Jul 1 2026): the same-day-approval slot claim
            # was missing the `WHERE status='open'` + rowcount race guard
            # that every other slot-promotion path uses. Two artists
            # racing "Book" on the same open slot would both pass the
            # SELECT above and both UPDATE — last write wins, but the
            # loser still got a {ok:True, pending_approval:True} response.
            # Now the loser gets 409 SLOT_TAKEN so their UI knows.
            _sd_claim = db.execute(
                text("""UPDATE gig_slots
                        SET artist_id = :aid, status = 'pending_venue_approval',
                            approval_requested_at = :now,
                            booked_lineup = COALESCE(:lineup, booked_lineup),
                            pay = COALESCE(:rung, pay)
                        WHERE id = :sid AND status = 'open'"""),
                {"aid": artist_id, "now": _utcnow_naive().isoformat(),
                 "sid": _open_slot_for_approval["id"],
                 "lineup": _booked_lineup,
                 "rung": (_rung / 100.0) if _booked_lineup else None}
            )
            if (_sd_claim.rowcount or 0) == 0:
                db.commit()
                raise HTTPException(409, "SLOT_TAKEN: This slot was just claimed by another artist. Please refresh and try again.")
        gig_details = db.execute(
            text("""
                SELECT g.id, g.date, g.title, g.start_time, g.end_time, g.pay, g.notes,
                       g.artist_type, g.venue_id, g.artist_id,
                       v.venue_name, v.user_id as venue_user_id,
                       a.name as artist_name, a.user_id as artist_user_id
                FROM gigs g
                JOIN venues v ON g.venue_id = v.id
                JOIN artists a ON g.artist_id = a.id
                WHERE g.id = :gid
            """),
            {"gid": gig_id}
        ).mappings().first()
        if gig_details:
            try:
                send_approval_request_emails(db, dict(gig_details), artist_id)
            except Exception as e:
                logger.error(f"[BOOK_GIG] approval request email error: {e}")
        db.commit()  # Commit after email func so approval_token flush is included
        if gig_details:
            # In-app notification to venue
            try:
                # EVERY user on the venue (2026-11-24). This is a
                # BLOCKING action -- somebody has to approve -- and it
                # went to `venues.user_id` alone, so on a venue whose
                # manager is an `entity_users` member the person who had
                # to act was the one not told.
                notify_venue_team(
                    db,
                    gig['venue_id'],
                    "booking_approval_request",
                    "⏳ Booking Approval Needed",
                    f"{gig_details['artist_name']} is requesting approval to book this gig.",
                    gig_id=gig_id,
                    artist_id=artist_id
                )
                db.commit()
            except Exception as e:
                logger.error(f"[BOOK_GIG] approval notification error: {e}")
        return {"ok": True, "pending_approval": True}

    # Find the open slot for this gig (there should be exactly one for single-artist gigs)
    open_slot = db.execute(
        text("SELECT id FROM gig_slots WHERE gig_id = :gid AND status = 'open' ORDER BY slot_number ASC LIMIT 1"),
        {"gid": gig_id}
    ).mappings().first()

    if not open_slot:
        raise HTTPException(403, "No open slots available for this gig")

    # Write the resolved rung into the slot BEFORE the preferred-artist
    # override below, so that override still MAXes against the right base —
    # applied to the flat figure instead, a $250 override would silently
    # undercut a $400 full-band fee. `_booked_lineup` was resolved above the
    # approval branch; see there for why.
    if _booked_lineup:
        db.execute(
            text("UPDATE gig_slots SET pay = :pay WHERE id = :sid"),
            {"pay": _rung / 100.0, "sid": open_slot["id"]}
        )

    # Apply pay override on the slot. Rule (Jun 2026):
    #   - Flat: bump slot.pay to override if higher (always).
    #   - Door: bump guarantee_cents AND mirror into pay ONLY when
    #           slot.apply_override = 1. Default 0 means the door
    #           guarantee floor is final regardless of override —
    #           venue's per-slot opt-in toggle on the door config UI.
    pay_override = db.execute(
        text("""
            SELECT pa.pay_dollars_override, pa.pay_cents_override,
                   gs.pay, gs.deal_type, gs.guarantee_cents,
                   COALESCE(gs.apply_override, 0) as apply_override
            FROM preferred_artists pa
            JOIN gig_slots gs ON gs.gig_id = :gid AND gs.id = :sid
            WHERE pa.venue_id = :vid AND pa.artist_id = :aid
              AND pa.status = 'approved'
        """),
        {"gid": gig_id, "sid": open_slot["id"], "vid": gig["venue_id"], "aid": artist_id}
    ).mappings().first()

    if pay_override and pay_override["pay_dollars_override"] is not None:
        override_pay = float(pay_override["pay_dollars_override"]) + float(pay_override["pay_cents_override"] or 0) / 100
        is_door = (pay_override.get("deal_type") or "").lower() == "door"
        door_opted_in = is_door and int(pay_override.get("apply_override") or 0) == 1
        if is_door and door_opted_in:
            cur_gua_dollars = float(pay_override.get("guarantee_cents") or 0) / 100.0
            if override_pay > cur_gua_dollars:
                db.execute(
                    text("UPDATE gig_slots SET guarantee_cents = :gc, pay = :pay WHERE id = :sid"),
                    {"gc": int(round(override_pay * 100)), "pay": override_pay, "sid": open_slot["id"]}
                )
        elif not is_door:
            if override_pay > float(pay_override["pay"] or 0):
                db.execute(
                    text("UPDATE gig_slots SET pay = :pay WHERE id = :sid"),
                    {"pay": override_pay, "sid": open_slot["id"]}
                )

    # Book the slot — atomic claim guarded by status='open'.
    # Audit fix (May 2026): without the status guard, two artists hitting
    # "Book this slot" within the same few ms could both pass the prior
    # status check and both UPDATE — last write wins, but the first artist
    # would already have a confirmation email + transaction row pointing at
    # a slot that was reassigned to someone else. The conditional UPDATE +
    # rowcount check ensures only one booking can win the race.
    # booked_lineup rides inside the claim (2026-11-15) — it is what the fee
    # was derived from and what the contract states, so it must land if and
    # only if the claim wins. A follow-up UPDATE could stamp a lineup onto a
    # slot this artist lost the race for.
    _claim = db.execute(
        text("""UPDATE gig_slots
                SET artist_id = :aid, status = 'booked',
                    booked_lineup = COALESCE(:lineup, booked_lineup)
                WHERE id = :sid AND status = 'open'"""),
        {"aid": artist_id, "sid": open_slot["id"], "lineup": _booked_lineup}
    )
    if (_claim.rowcount or 0) == 0:
        # Slot was taken in flight (race lost) or status changed.
        raise HTTPException(409, "SLOT_TAKEN: This slot was just booked by someone else. Please refresh and try a different slot.")
    # Clear cancelled-artist exclusion now that the booking is committed
    db.execute(
        text("UPDATE gigs SET last_cancelled_artist_id = NULL WHERE id = :gid"),
        {"gid": gig_id}
    )

    # Remove artist from waitlist — they booked, no longer waiting
    try:
        db.execute(text("DELETE FROM gig_waitlist WHERE gig_id = :gid AND artist_id = :aid"),
                   {"gid": gig_id, "aid": artist_id})
        db.execute(text("DELETE FROM waitlist_offered WHERE gig_id = :gid AND artist_id = :aid"),
                   {"gid": gig_id, "aid": artist_id})
        # Clear the in-app "Waitlist Spot Available" Activity Center notification.
        from backend.routes.waitlist import _clear_waitlist_offer_notification as _cwon
        _cwon(db, gig_id, artist_id)
    except Exception as _wlr:
        logger.warning(f"[BOOK_GIG] waitlist remove on book error: {_wlr}")

    # Check if all slots now booked → update parent gig status
    open_count = db.execute(
        text("SELECT COUNT(*) FROM gig_slots WHERE gig_id = :gid AND status = 'open'"),
        {"gid": gig_id}
    ).scalar()
    if open_count == 0:
        db.execute(
            text("UPDATE gigs SET status = 'booked', artist_id = :aid WHERE id = :gid"),
            {"aid": artist_id, "gid": gig_id}
        )

    # Remove ONLY the booking artist from waitlist — keep remaining artists on list
    # The waitlist stays active until gig start time passes or all artists are worked through
    try:
        from sqlalchemy import text as _t2
        db.execute(_t2("DELETE FROM gig_waitlist WHERE gig_id = :gid AND artist_id = :aid"), {"gid": gig_id, "aid": artist_id})
        db.execute(_t2("DELETE FROM waitlist_offered WHERE gig_id = :gid AND artist_id = :aid"), {"gid": gig_id, "aid": artist_id})
        db.commit()
    except Exception as _we:
        logger.warning(f"[BOOK_GIG] waitlist cleanup error: {_we}")

    db.commit()

    # Notifications and email — use the unified send_booking_emails
    try:
        # Jul 2026 fix: pull venue_name, artist_name, and the artist's slot
        # start_time so the in-app notification renders "ACT booked a gig at
        # V on DATE at 8:00 PM" instead of "at " (empty time). Previously the
        # book_gig hot path passed an empty stub dict here — book_slot's
        # equivalent call (gigs.py:5117) already fetched the full details.
        _bg_ctx = db.execute(
            text("""SELECT v.venue_name, a.name as artist_name, gs.start_time
                    FROM gigs g
                    JOIN venues v ON v.id = g.venue_id
                    LEFT JOIN artists a ON a.id = :aid
                    LEFT JOIN gig_slots gs ON gs.id = :sid
                    WHERE g.id = :gid"""),
            {"gid": gig_id, "aid": artist_id, "sid": open_slot["id"]}
        ).mappings().first()
        _bg_details = {
            "venue_name":  (_bg_ctx or {}).get("venue_name") or "",
            "artist_name": (_bg_ctx or {}).get("artist_name") or "",
            "date":        gig["date"],
            "start_time":  (_bg_ctx or {}).get("start_time"),
        }
        notify_gig_booked(db, _bg_details, gig_id, gig["venue_id"], artist_id)
    except Exception as e:
        logger.error(f"[BOOK_GIG] notify error: {e}")
    try:
        send_booking_emails(db, gig_id, slot_id=open_slot["id"])
    except Exception as e:
        logger.error(f"[BOOK_GIG] email error: {e}")

    # Create transaction. A failure here is dangerous: the slot is already
    # booked (atomic UPDATE above) and the artist's confirmation email has
    # fired, but no transaction row → scheduler will never charge the venue
    # or transfer the artist. We swallow rather than re-raise because
    # rolling back the booking would create more confusion (artist already
    # got their confirmation email). Instead: log with FULL context at
    # ERROR level + exc_info so an admin can grep + fix manually via the
    # Payments console (Mark Resolved or manual transaction insert).
    try:
        slot_pay = db.execute(
            text("SELECT pay FROM gig_slots WHERE id = :sid"), {"sid": open_slot["id"]}
        ).scalar()
        _create_booking_transaction(db, gig_id, gig["venue_id"], artist_id, slot_pay, gig["date"], slot_id=open_slot["id"])
    except Exception as e:
        logger.error(
            f"[BOOK_GIG][TXN_MISSING] _create_booking_transaction FAILED — "
            f"gig_id={gig_id} venue_id={gig['venue_id']} artist_id={artist_id} "
            f"slot_id={open_slot['id']} pay={slot_pay if 'slot_pay' in dir() else '?'} "
            f"date={gig.get('date')}. Booking + email already landed; admin must "
            f"create the missing transaction row manually. Error: {e}",
            exc_info=True,
        )

    # Auto-update flyer
    try:
        _, _auf = _get_flyer_helpers()
        _auf(db, gig_id, artist_id)
    except Exception:
        pass

    return {"ok": True}

@router.delete("/api/gigs/{gig_id}/cancel")
async def cancel_gig(gig_id: int, request: Request, db=Depends(get_db), user=Depends(get_current_user)):
    """Cancel a gig (from venue or artist) with optional reason. Body is read explicitly because many clients/servers do not inject DELETE body into a dict param."""
    data = {}
    try:
        body = await request.body()
        if body:
            import json
            data = json.loads(body)
    except Exception:
        pass
    cancelled_by = data.get("cancelled_by", "venue")  # "venue" or "artist"
    cancellation_reason = data.get("cancellation_reason", "")
    keep_open = data.get("keep_open", False)  # If True, reset to open instead of deleting
    # 2026-09-10: keep_cancelled — new "mark as cancelled but keep on
    # calendar" path. Mutually exclusive with keep_open (if both slip
    # through, keep_cancelled wins as the more explicit intent).
    keep_cancelled = data.get("keep_cancelled", False)
    if keep_cancelled:
        keep_open = False
    request_artist_id = data.get("artist_id")  # For slot bookings where gig.artist_id is NULL

    result = db.execute(
        text("""
            SELECT g.id, g.status, g.artist_id, g.venue_id, g.date, g.title,
                   g.start_time, g.end_time,
                   COALESCE(g.is_multi_slot, 0) as is_multi_slot,
                   v.venue_name, v.user_id as venue_user_id,
                   a.name as artist_name, a.user_id as artist_user_id,
                   u_artist.email as artist_email,
                   u_venue.email as venue_email
            FROM gigs g
            LEFT JOIN venues v ON g.venue_id = v.id
            LEFT JOIN artists a ON g.artist_id = a.id
            LEFT JOIN users u_artist ON a.user_id = u_artist.id
            LEFT JOIN users u_venue ON v.user_id = u_venue.id
            WHERE g.id = :gid
        """),
        {"gid": gig_id}
    ).mappings().first()

    if not result:
        raise HTTPException(404, "Gig not found")

    # ── AUTHORIZATION: verify caller owns the venue or artist, AND force
    # `cancelled_by` to match the caller's real role. Without this a
    # venue user could pass `cancelled_by="artist"` (or vice versa),
    # passing either access check but then firing the wrong email
    # subject + notification copy. `cancel_slot` was hardened earlier;
    # this sibling endpoint hadn't been. Audit fix (May 2026 part 3).
    aid_for_role = result.get("artist_id") or (int(request_artist_id) if request_artist_id else None)
    has_venue_access = bool(db.execute(
        text("""
            SELECT 1 FROM venues v WHERE v.id = :vid AND (
                v.user_id = :uid
                OR EXISTS (SELECT 1 FROM entity_users eu WHERE eu.entity_type='venue' AND eu.entity_id=v.id AND eu.user_id=:uid)
            )
        """),
        {"vid": result["venue_id"], "uid": user.id}
    ).first())
    has_artist_access = False
    if aid_for_role:
        has_artist_access = bool(db.execute(
            text("""
                SELECT 1 FROM artists a WHERE a.id = :aid AND (
                    a.user_id = :uid
                    OR EXISTS (SELECT 1 FROM entity_users eu WHERE eu.entity_type='artist' AND eu.entity_id=a.id AND eu.user_id=:uid)
                )
            """),
            {"aid": aid_for_role, "uid": user.id}
        ).first())
    if not has_venue_access and not has_artist_access:
        raise HTTPException(403, "You don't have access to cancel this gig")
    if cancelled_by == "artist" and not has_artist_access:
        cancelled_by = "venue"
    elif cancelled_by == "venue" and not has_venue_access:
        cancelled_by = "artist"

    # BUG FIX (Jul 2026 audit): refuse cancellation on already-past gigs.
    # A gig that already ended can't be "cancelled" — the show either
    # happened or was a no-show. Firing cancellation emails to venue and
    # artist after the fact is confusing (they may have already played
    # and been paid) and can trigger the transaction cleanup helper
    # against past-settled txns. Compare against the venue's local
    # timezone so we don't false-block a gig that's still upcoming in
    # its own tz.
    try:
        from backend.utils import get_venue_timezone
        _vtz = get_venue_timezone(db, result["venue_id"])
        _end_str = result.get("end_time") or "23:59"
        _gig_end_naive = datetime.strptime(
            f"{str(result['date'])[:10]} {_end_str}",
            "%Y-%m-%d %H:%M"
        )
        _gig_end = _gig_end_naive.replace(tzinfo=_vtz)
        if datetime.now(_vtz) >= _gig_end:
            raise HTTPException(
                409,
                "GIG_ALREADY_ENDED: This gig has already ended — it can't be "
                "cancelled. If the artist was a no-show or the show didn't "
                "happen, contact GigsFill to resolve the payment."
            )
    except HTTPException:
        raise
    except Exception:
        # Malformed date/time — fall through and let downstream handle.
        pass

    # For multi-slot gigs where gig.artist_id is NULL, resolve from request or slot
    effective_artist_id = result.get("artist_id") or request_artist_id
    effective_result = dict(result)
    
    if not result.get("artist_id") and effective_artist_id:
        # Look up artist info from artists table
        artist_info = db.execute(
            text("""
                SELECT a.id as artist_id, a.name as artist_name, a.user_id as artist_user_id,
                       u.email as artist_email
                FROM artists a LEFT JOIN users u ON a.user_id = u.id
                WHERE a.id = :aid
            """),
            {"aid": int(effective_artist_id)}
        ).mappings().first()
        if artist_info:
            effective_result["artist_id"] = artist_info["artist_id"]
            effective_result["artist_name"] = artist_info["artist_name"]
            effective_result["artist_user_id"] = artist_info["artist_user_id"]
            effective_result["artist_email"] = artist_info["artist_email"]

    # Artist cancels: cleanup transactions and contracts.
    # Audit fix (May 2026 part 2): refuse to silently DELETE rows whose
    # money has already moved. The artist needs to coordinate with the
    # venue + admin for a refund instead.
    from backend.services.gig_cleanup import assert_no_charged_transactions
    if cancelled_by == "artist":
        aid = int(effective_artist_id) if effective_artist_id else None
        if aid:
            assert_no_charged_transactions(db, gig_id, aid)
            cleanup_gig_records(db, gig_id, aid)
        else:
            assert_no_charged_transactions(db, gig_id)
            cleanup_gig_records(db, gig_id)

    # Update gig/slot status
    if cancelled_by == "artist":
        aid = int(effective_artist_id) if effective_artist_id else None
        if aid:
            # BUG FIX (Jul 2026 audit): snapshot whether the artist held an
            # active slot BEFORE we reset it. Used below at ~line 3183 to
            # decide whether to fire notify_gig_cancelled. Previously the
            # check ran AFTER this reset, so for a partially-booked multi-slot
            # gig (parent status='open') the reset cleared the slot artist_id
            # to NULL → later check found nothing → venue never got the in-app
            # notification (only the email fired).
            effective_result['_artist_had_active_slot'] = bool(db.execute(
                text("SELECT 1 FROM gig_slots WHERE gig_id=:gid AND artist_id=:aid AND status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval') LIMIT 1"),
                {"gid": gig_id, "aid": aid}
            ).first())
            # Clear this artist's slot(s), reopen them and restore original gig pay
            db.execute(
                text("""UPDATE gig_slots
                        SET status = 'open', artist_id = NULL,
                            -- 2026-11-15: release the lineup with the slot. A
                            -- cancelled slot that keeps `booked_lineup`
                            -- advertises one lineup on a slot that is open to
                            -- every lineup; two such rows were already live.
                            booked_lineup = NULL,
                            pay = (SELECT g.pay FROM gigs g WHERE g.id = gig_id)
                        WHERE gig_id = :gid AND artist_id = :aid"""),
                {"gid": gig_id, "aid": aid}
            )
            # Track who cancelled so blast emails can exclude them
            _record_artist_cancellation(db, gig_id, aid, cancelled_by=cancelled_by)
            # Remove any stale waitlist_offered for the cancelling artist
            db.execute(
                text("DELETE FROM waitlist_offered WHERE gig_id = :gid AND artist_id = :aid"),
                {"gid": gig_id, "aid": aid}
            )
            db.execute(
                text("""UPDATE gig_waitlist SET offer_declined = 1
                        WHERE gig_id = :gid AND artist_id = :aid
                          -- 2026-11-20: NOT an availability row.
                          -- An act can hold both a booking and an
                          -- availability row on one gig, so this
                          -- was flagging "available" as "declined"
                          -- -- and the board, the blasts and the
                          -- reminders all filter `offer_declined`,
                          -- so the act vanished with no trace.
                          -- Wrong above all when the VENUE cancels
                          -- its own pick to choose someone else, a
                          -- plainly expected hand-booking move: the
                          -- act it just un-picked disappears from
                          -- the list it would re-pick from.
                          AND (source IS NULL OR source = 'cancellation')"""),
                {"gid": gig_id, "aid": aid}
            )
        # Reopen parent gig if it was booked/pending (includes pending_venue_approval from same-day bookings).
        # Audit fix (May 2026 part 5): NULL `gigs.artist_id` only when it actually points at the
        # cancelling artist. Multi-slot gigs with other slots still booked would otherwise lose the
        # link to whichever artist gigs.artist_id was already pointing at (typically the first booked
        # artist on the gig). Mirrors the venue-cancel keep_open branch below.
        db.execute(
            text("""UPDATE gigs
                    SET status = 'open',
                        artist_id = CASE WHEN artist_id = :aid OR :aid IS NULL THEN NULL ELSE artist_id END,
                        radius_blast_token = NULL,
                        contract_hold_artist_id = NULL,
                        contract_hold_expires_at = NULL,
                        approval_token = NULL,
                        approval_requested_at = NULL
                    WHERE id = :gid
                      AND status IN ('booked', 'pending_contract', 'awaiting_venue_contract', 'open', 'pending_venue_approval')"""),
            {"gid": gig_id, "aid": aid}
        )
        db.commit()
        # FIX (May 2026): delete flyer ONLY if no bookings remain. Multi-slot gigs
        # with other slots still booked keep their custom flyer (the venue's design work).
        # When preserved, also strip just this artist's logo from the canvas.
        _delete_flyer_if_no_bookings_remain(db, gig_id, cancelled_artist_id=aid)
    else:
        # Venue cancels: notify artist, then either reset to open or delete entirely
        if effective_result.get("artist_id"):
            # FIX (May 2026): scope cleanup to JUST the cancelled artist's records.
            # Previously this passed no artist_id, which deletes ALL transactions
            # for the gig — wiping other booked artists' transaction rows on a
            # multi-slot gig before the keep_open safety check at line ~1812
            # forces multi-slot to take the keep-open branch. The "delete entire
            # gig" branch below still runs full cleanup via delete_gig_completely.
            #
            # Audit fix (May 2026 part 2): refuse if the artist's payout already
            # moved money — caller must refund/reverse through Admin → Payments
            # first or the audit trail vanishes.
            assert_no_charged_transactions(db, gig_id, int(effective_result["artist_id"]))
            cleanup_gig_records(db, gig_id, int(effective_result["artist_id"]))
            # FIX (May 2026): record last_cancelled_artist_id so the subsequent
            # cancellation blast excludes this artist. Previously this was only
            # done in the artist-cancels branch, so a venue-cancelled gig would
            # blast back to the artist whose booking was just cancelled — they
            # received "🎵 Gig just opened up" for the gig they were just on.
            _record_artist_cancellation(db, gig_id, effective_result["artist_id"], cancelled_by=cancelled_by)
            db.commit()
            try:
                notify_all_entity_users_cancelled(
                    db, effective_result, gig_id,
                    effective_result["venue_id"], effective_result["artist_id"],
                    cancelled_by="venue",
                    cancellation_reason=cancellation_reason
                )
                db.commit()
            except Exception as e:
                logger.error(f"Venue cancel notification error: {e}")

        # Safety guard: if other slots in this gig are still booked by OTHER artists,
        # we must NOT delete the whole gig — force keep_open so only the target slot is cleared.
        # Audit fix (May 2026 part 8): include all in-flight states. Previously
        # only 'booked' slots blocked the full-delete path — a slot mid-contract
        # (pending_contract, awaiting_venue_contract) or pending venue approval
        # would be silently destroyed when one artist's booking was venue-cancelled.
        if not keep_open:
            other_booked = db.execute(
                text("""SELECT COUNT(*) FROM gig_slots
                        WHERE gig_id = :gid
                          AND status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                          AND (artist_id != :aid OR :aid IS NULL)"""),
                {"gid": gig_id, "aid": effective_result.get("artist_id")}
            ).scalar() or 0
            if other_booked > 0:
                # If other slots are still booked and the venue chose
                # keep_cancelled, we still can't wipe the whole gig —
                # force keep_open behavior instead (this cancel is
                # per-artist within a multi-slot gig; only the caller's
                # slots reset). keep_cancelled applies gig-wide, so it
                # only makes sense when no other bookings remain.
                logger.info(f"[CANCEL_GIG] venue cancel: {other_booked} other in-flight slot(s) remain — forcing keep_open for gig {gig_id}")
                keep_open = True
                keep_cancelled = False

        if keep_open or keep_cancelled:
            # Reset + keep gig on calendar. Two variants:
            #   keep_open       → status='open', slots reopen, artists can book
            #   keep_cancelled  → status='cancelled', slots frozen open but
            #                     excluded from search / digest / blast /
            #                     public open-gig listings, rendered with a
            #                     CANCELLED badge everywhere
            _target_status = 'cancelled' if keep_cancelled else 'open'
            # Reset to target status — keep gig on calendar, clear artist/contract
            # Only reset slots belonging to the cancelled artist (leaves other booked slots intact)
            if effective_result.get("artist_id"):
                db.execute(
                    text("""UPDATE gig_slots
                            SET status = :st, artist_id = NULL,
                                booked_lineup = NULL,   -- released with the slot
                                pay = (SELECT g.pay FROM gigs g WHERE g.id = :gid)
                            WHERE gig_id = :gid AND artist_id = :aid"""),
                    {"gid": gig_id, "aid": effective_result["artist_id"], "st": _target_status}
                )
            else:
                # No specific artist — reset all slots
                db.execute(
                    text("""UPDATE gig_slots
                            SET status = :st, artist_id = NULL,
                                booked_lineup = NULL,   -- released with the slot
                                pay = (SELECT g.pay FROM gigs g WHERE g.id = :gid)
                            WHERE gig_id = :gid"""),
                    {"gid": gig_id, "st": _target_status}
                )
            # Audit fix (May 2026 part 3): NULL `gigs.artist_id` only when
            # it actually points at the cancelling artist. Multi-slot
            # gigs with other slots still booked would otherwise lose
            # the link to whichever artist `gigs.artist_id` was already
            # pointing at (typically the first booked artist on the gig).
            _cancelled_aid_for_clear = effective_result.get("artist_id")
            db.execute(
                text("""UPDATE gigs
                        SET status = :st,
                            artist_id = CASE WHEN artist_id = :aid OR :aid IS NULL THEN NULL ELSE artist_id END,
                            radius_blast_token = NULL,
                            contract_hold_artist_id = NULL,
                            contract_hold_expires_at = NULL
                        WHERE id = :gid"""),
                {"gid": gig_id, "aid": _cancelled_aid_for_clear, "st": _target_status}
            )
            # 2026-12-17: commit the slot release and the gig reset BEFORE the
            # two best-effort cleanups below. Both of them swallow their
            # errors, and a swallowed write holds SQLite's WRITE LOCK until
            # the next commit or rollback -- while `cleanup_hold_records`,
            # four lines further down, sends the date-removed notice, whose
            # `_log_email` opens its OWN SessionLocal and would then block for
            # the full 10s busy_timeout and lose the row (the 2026-12-07
            # countersign incident, which also took out a scheduler sweep).
            # A rollback in those handlers is NOT available: everything above
            # is the cancellation itself. Hoisting is free -- the commit at
            # the end of this branch committed all of it anyway.
            db.commit()
            # BUG FIX (Jul 2026 audit): mirror the artist-cancel and cancel_slot
            # branches' waitlist cleanup here. Without it, the cancelled
            # artist's stale gig_waitlist row (created by any previous
            # waitlist-join that silently succeeded on top of an active
            # booking) would let notify_waitlist re-offer them the very slot
            # they just lost.
            if _cancelled_aid_for_clear:
                try:
                    db.execute(
                        text("DELETE FROM waitlist_offered WHERE gig_id = :gid AND artist_id = :aid"),
                        {"gid": gig_id, "aid": _cancelled_aid_for_clear}
                    )
                    db.execute(
                        text("""UPDATE gig_waitlist SET offer_declined = 1
                        WHERE gig_id = :gid AND artist_id = :aid
                          -- 2026-11-20: NOT an availability row.
                          -- An act can hold both a booking and an
                          -- availability row on one gig, so this
                          -- was flagging "available" as "declined"
                          -- -- and the board, the blasts and the
                          -- reminders all filter `offer_declined`,
                          -- so the act vanished with no trace.
                          -- Wrong above all when the VENUE cancels
                          -- its own pick to choose someone else, a
                          -- plainly expected hand-booking move: the
                          -- act it just un-picked disappears from
                          -- the list it would re-pick from.
                          AND (source IS NULL OR source = 'cancellation')"""),
                        {"gid": gig_id, "aid": _cancelled_aid_for_clear}
                    )
                except Exception as _wl_e:
                    logger.warning(f"cancel_gig venue keep_open waitlist cleanup skip: {_wl_e}")
                    # Release the write lock. Safe now that the commit above
                    # is hoisted: this discards only this cleanup's own
                    # partial work, never the cancellation.
                    db.rollback()
            # Hold cleanup (Jun 2026): if the gig had an active or
            # exhausted hold cycle, wind it down so the gig actually
            # becomes publicly bookable. Without this, hold_status
            # stayed 'active'/'exhausted' and the gig remained hidden
            # from /api/gigs/public + blasts. Mark in-flight offers
            # consumed (no email-link revival) but keep the rows for
            # audit history.
            cleanup_hold_records(db, gig_id)
            # Audit fix (Jun 2026): also kill the cancelled artist's
            # pending_approval_tokens. The full-delete branch already
            # nukes them gig-wide (line 2990) — the keep_open branch
            # was missing this, so the artist could click a stale
            # email-approval link after their slot was reopened.
            try:
                _aid_for_tok = effective_result.get("artist_id")
                if _aid_for_tok:
                    db.execute(
                        text("DELETE FROM pending_approval_tokens WHERE gig_id = :gid AND artist_id = :aid"),
                        {"gid": gig_id, "aid": _aid_for_tok}
                    )
                else:
                    db.execute(
                        text("DELETE FROM pending_approval_tokens WHERE gig_id = :gid"),
                        {"gid": gig_id}
                    )
            except Exception as _ptke:
                logger.warning(f"cancel_gig keep_open: pending_approval_tokens cleanup failed for gig {gig_id}: {_ptke}")
                db.rollback()
            db.commit()
            # FIX (May 2026): delete flyer ONLY if no bookings remain. Multi-slot gigs
            # with other slots still booked keep their custom flyer. When preserved,
            # also strip just this artist's logo from the canvas.
            _delete_flyer_if_no_bookings_remain(db, gig_id, cancelled_artist_id=effective_result.get("artist_id"))
        else:
            # Delete entirely.
            # Audit fix (May 2026 part 6): re-assert at GIG scope (artist_id=None)
            # before delete_gig_completely. The earlier artist-scope assert above
            # only covers transactions tied to a specific artist; the parent
            # venue_charge row has artist_id=NULL on multi-slot gigs, so a
            # charged parent could slip past and get wiped by the full-gig
            # cleanup below.
            assert_no_charged_transactions(db, gig_id)
            # Audit fix (May 2026 part 4): each cleanup was silently
            # swallowing all errors, which hid table-doesn't-exist /
            # FK-violation problems alike. Now we log with the stack
            # trace; the cleanups themselves are still best-effort so
            # one missing table doesn't block the rest.
            # 2026-12-17: each of these five commits its own DELETE and rolls
            # back its own failure. They run immediately before
            # delete_gig_completely, which sends the date-removed notice --
            # and _log_email opens a SEPARATE session, so a swallowed write
            # still holding the lock here blocks that INSERT for the full
            # busy_timeout and loses the record of mail already sent. One
            # commit for the group would mean a failure in #4 discarding #1-#3;
            # per-cleanup is the same shape as the reminder-sweep loop.
            try:
                db.execute(text("DELETE FROM flyers WHERE gig_id = :gid AND is_template = 0"), {"gid": gig_id})
                db.commit()
            except Exception as _e:
                logger.warning(f"cancel_gig: flyers cleanup failed for gig {gig_id}: {_e}", exc_info=True)
                db.rollback()
            try:
                db.execute(text("DELETE FROM notification_sent_log WHERE gig_id = :gid"), {"gid": gig_id})
                db.commit()
            except Exception as _e:
                logger.warning(f"cancel_gig: notification_sent_log cleanup failed for gig {gig_id}: {_e}", exc_info=True)
                db.rollback()
            try:
                db.execute(text("DELETE FROM public_activity WHERE gig_id = :gid"), {"gid": gig_id})
                db.commit()
            except Exception as _e:
                logger.warning(f"cancel_gig: public_activity cleanup failed for gig {gig_id}: {_e}", exc_info=True)
                db.rollback()
            try:
                db.execute(text("DELETE FROM notifications WHERE gig_id = :gid"), {"gid": gig_id})
                db.commit()
            except Exception as _e:
                logger.warning(f"cancel_gig: notifications cleanup failed for gig {gig_id}: {_e}", exc_info=True)
                db.rollback()
            # Audit fix (May 2026 part 7): drop pending_approval_tokens for the
            # cancelled gig so future email-link clicks land on the friendly
            # "Already Cancelled" page instead of "no pending approval" + 404.
            try:
                db.execute(text("DELETE FROM pending_approval_tokens WHERE gig_id = :gid"), {"gid": gig_id})
                db.commit()
            except Exception as _e:
                logger.warning(f"cancel_gig: pending_approval_tokens cleanup failed for gig {gig_id}: {_e}", exc_info=True)
                db.rollback()
            delete_gig_completely(db, gig_id)
            db.commit()

    # If gig was booked OR in contract flow (and artist cancel path), notify BOTH parties
    # pending_contract / awaiting_venue_contract = contract was signed but not yet countersigned
    # For multi-slot: gig.status may be 'open' even when a slot was booked/pending
    # BUG FIX (Jul 2026 audit): prefer the pre-reset snapshot when available.
    # For the artist-cancel branch the snapshot was taken before slot mutation
    # (see effective_result['_artist_had_active_slot'] set above); for
    # venue-cancel we still run the post-hoc query. The old code always did
    # the post-hoc query and mis-reported "not active" for partial multi-slot
    # gigs, silently skipping the in-app notification to venue.
    _slot_was_active = bool(effective_result.get('_artist_had_active_slot'))
    if not _slot_was_active and effective_result.get("artist_id"):
        try:
            _slot_was_active = bool(db.execute(
                text("SELECT 1 FROM gig_slots WHERE gig_id=:gid AND artist_id=:aid AND status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval') LIMIT 1"),
                {"gid": gig_id, "aid": effective_result["artist_id"]}
            ).first())
        except Exception:
            pass
    _was_active = effective_result["status"] in ("booked", "pending_contract", "awaiting_venue_contract") or _slot_was_active
    try:
      if _was_active and effective_result.get("artist_id") and cancelled_by == "artist":
        notify_gig_cancelled(
            db, effective_result, gig_id,
            effective_result["venue_id"], effective_result["artist_id"],
            cancelled_by="artist", cancellation_reason=cancellation_reason
        )
        db.commit()
    except Exception as e:
        logger.error(f"Cancel notification error: {e}")

    # Send cancellation emails in background thread so cancel returns fast
    # Also fire for contract cancellations (pending_contract / awaiting_venue_contract)
    _email_artist_id = effective_result.get("artist_id") or (int(request_artist_id) if request_artist_id else None)
    if _email_artist_id:
        import threading as _threading
        import copy as _copy
        _details = dict(effective_result)
        # Ensure artist_id is always populated — may be None on contract gigs
        if not _details.get("artist_id"):
            _details["artist_id"] = _email_artist_id
        # Ensure artist_name is populated if missing
        if not _details.get("artist_name") and _email_artist_id:
            try:
                _a = db.execute(
                    text("SELECT name FROM artists WHERE id = :aid"),
                    {"aid": _email_artist_id}
                ).mappings().first()
                if _a:
                    _details["artist_name"] = _a["name"]
            except Exception:
                pass
        # For gigs with per-slot times: use the cancelled SLOT's time, not
        # parent gig time — parent gig start/end spans ALL slots
        # (e.g. 7pm-11pm for two slots). Every gig has slots post-backfill
        # so this fires whenever we know which artist was on which slot.
        if request_artist_id:
            try:
                _slot = db.execute(
                    text("""SELECT start_time, end_time, pay FROM gig_slots
                            WHERE gig_id = :gid AND artist_id = :aid
                            ORDER BY id DESC LIMIT 1"""),
                    {"gid": gig_id, "aid": int(request_artist_id)}
                ).mappings().first()
                if _slot:
                    if _slot["start_time"]: _details["start_time"] = _slot["start_time"]
                    if _slot["end_time"]:   _details["end_time"]   = _slot["end_time"]
                    if _slot["pay"]:        _details["pay"]        = _slot["pay"]
            except Exception:
                pass
        _reason  = cancellation_reason
        _cancelled_by = cancelled_by
        def _send_cancel_emails_bg():
            try:
                from backend.db import SessionLocal as _SL
                _db2 = _SL()
                try:
                    logger.info(f"[CANCEL EMAIL] thread: gig={_details.get('id')}, artist_id={_details.get('artist_id')}, venue_id={_details.get('venue_id')}, cancelled_by={_cancelled_by}")
                    send_cancellation_emails(_db2, _details, cancellation_reason=_reason, cancelled_by=_cancelled_by)
                finally:
                    _db2.close()
            except Exception as _e:
                logger.error(f"[CANCEL EMAIL] thread exception: {_e}", exc_info=True)
        _threading.Thread(target=_send_cancel_emails_bg, daemon=True).start()

    # Fire cancelled-gig preferred blast if: gig is now open (keep_open or artist cancel) AND within 7 days
    # keep_cancelled explicitly excluded — the gig is NOT open in that mode
    # (it's frozen with status='cancelled') so blasting artists to book a
    # gig that's now marked cancelled would be a bug.
    gig_is_now_open = (keep_open and not keep_cancelled) or (cancelled_by == "artist")
    logger.info(f"[BLAST] cancel_gig: keep_open={keep_open}, keep_cancelled={keep_cancelled}, cancelled_by={cancelled_by}, gig_is_now_open={gig_is_now_open}, gig_id={gig_id}, venue_id={effective_result.get('venue_id')}")
    if gig_is_now_open:
        _gig_id_bg  = gig_id
        _venue_id_bg = effective_result.get("venue_id")
        # Run notify_waitlist SYNCHRONOUSLY so offer_sent=1 is written to DB before we
        # return — the frontend immediately refetches /gigs and must see has_active_waitlist=1
        try:
            from backend.routes.waitlist import notify_waitlist, _has_active_waitlist
            db.expire_all()
            if _has_active_waitlist(db, _gig_id_bg):
                notify_waitlist(db, _gig_id_bg)
                # Blast (if needed) runs in background after waitlist is handled
                return {"ok": True}
        except Exception as _wle:
            logger.error(f"notify_waitlist sync error: {_wle}", exc_info=True)
        # No waitlist — run blast then send venue summary email
        import threading as _threading2
        def _blast_bg():
            try:
                from backend.db import SessionLocal as _SL2
                _db3 = _SL2()
                try:
                    fire_cancelled_gig_blast(_db3, _gig_id_bg, _venue_id_bg)
                    # Send venue summary email explaining what blast was sent
                    # Guard: only send if gig is still open/unbooked
                    try:
                        _gig_still_open = _db3.execute(
                            __import__('sqlalchemy').text("SELECT status FROM gigs WHERE id=:gid"),
                            {"gid": _gig_id_bg}
                        ).scalar()
                        if _gig_still_open not in ('open', 'pending_contract', 'awaiting_venue_contract'):
                            logger.info(f"[BLAST] Skipping venue summary — gig {_gig_id_bg} is now {_gig_still_open}")
                            return
                    except Exception:
                        pass
                    try:
                        from backend.routes.waitlist import _send_waitlist_exhausted_email, _get_platform_now
                        from datetime import datetime
                        gig_row = _db3.execute(
                            __import__('sqlalchemy').text("""
                                SELECT g.*, v.venue_name, v.id as venue_id, v.city, v.state,
                                       v.latitude as venue_lat, v.longitude as venue_lng,
                                       COALESCE(ven.radius_miles, 20) as blast_radius_miles
                                FROM gigs g
                                LEFT JOIN venues v ON v.id = g.venue_id
                                LEFT JOIN venue_email_notifications ven ON ven.venue_id = g.venue_id AND ven.notification_key = 'radius_blast'
                                WHERE g.id = :gid
                            """),
                            {"gid": _gig_id_bg}
                        ).mappings().first()
                        if gig_row:
                            gig_date_str = str(gig_row.get("date", ""))[:10]
                            start_time_str = str(gig_row.get("start_time", "00:00"))
                            try:
                                gig_dt = datetime.fromisoformat(f"{gig_date_str}T{start_time_str[:5]}")
                                _now_p = _get_platform_now(_db3).replace(tzinfo=None)
                                hours_until = max(0.0, (gig_dt - _now_p).total_seconds() / 3600)
                                _days_away = (gig_dt.date() - _now_p.date()).days
                            except Exception:
                                hours_until = 0.0
                                _days_away = 0
                            if -1 <= _days_away <= 14:
                                radius_notif = _db3.execute(
                                    __import__('sqlalchemy').text("SELECT enabled, radius_miles FROM venue_email_notifications WHERE venue_id = :vid AND notification_key = 'radius_blast'"),
                                    {"vid": _venue_id_bg}
                                ).mappings().first()
                                radius_enabled = (radius_notif is None) or bool(radius_notif.get("enabled", True))
                                radius_miles = int((radius_notif and radius_notif.get("radius_miles")) or 20) if radius_enabled else 0
                                _send_waitlist_exhausted_email(_db3, _gig_id_bg, dict(gig_row),
                                                               hours_until, radius_enabled=radius_enabled,
                                                               radius_miles=radius_miles)
                                logger.info(f"[BLAST] Sent venue summary email for gig {_gig_id_bg}")
                    except Exception as _vse:
                        logger.error(f"[BLAST] Venue summary email error: {_vse}", exc_info=True)
                finally:
                    _db3.close()
            except Exception as _e:
                logger.error(f"Background blast error: {_e}", exc_info=True)
        _threading2.Thread(target=_blast_bg, daemon=True).start()

    # Audit trail — cancel_gig deletes money-adjacent state
    # (transactions, contracts, flyers). Log so a future incident can
    # reconstruct what was cancelled by whom. (Jul 2026 delete-audit.)
    try:
        from backend.utils import log_admin_action
        log_admin_action(
            db, user, "gig_cancel",
            target_table="gigs", target_id=gig_id,
            metadata={
                "endpoint": "cancel_gig",
                "keep_open": bool(data.get("keep_open", False)),
                "cancellation_reason": (data.get("cancellation_reason") or "")[:200],
            },
        )
    except Exception:
        pass

    return {"ok": True}

@router.delete("/gigs/{gig_id}")
def delete_gig(gig_id: int, db=Depends(get_db), user=Depends(get_current_user)):
    from backend.utils import check_venue_access
    result = db.execute(
        text("""
            SELECT g.status, g.artist_id, g.venue_id, g.date, g.title,
                   g.start_time, g.end_time,
                   v.venue_name, a.name as artist_name, a.user_id as artist_user_id
            FROM gigs g
            LEFT JOIN venues v ON g.venue_id = v.id
            LEFT JOIN artists a ON g.artist_id = a.id
            WHERE g.id = :gid
        """),
        {"gid": gig_id}
    ).mappings().first()

    if not result:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, result["venue_id"], user.id)

    # Audit fix #14 (May 2026): refuse if a charged/paid transaction exists.
    # Previously delete_gig_completely silently DELETEd transactions of any
    # status — wiping the audit trail of money already moved. Use the
    # cancel-payment refund flow for charged gigs instead.
    # Audit fix (May 2026 part 6): use the canonical helper so the tuple stays
    # in sync with services/gig_cleanup.CHARGED_TRANSACTION_STATUSES (which
    # now includes dispute / processing states).
    from backend.services.gig_cleanup import assert_no_charged_transactions as _assert_no_charged
    _assert_no_charged(db, gig_id)

    # Audit fix #14 (May 2026): fan out cancellation to ALL artist/venue
    # users and send proper cancellation emails. Previously only the primary
    # artist_user_id got an in-app notification and no email was sent.
    #
    # Audit fix (Jul 2026 delete-audit): enumerate EVERY booked slot's
    # artist across every in-flight status (booked / pending_contract /
    # awaiting_venue_contract / pending_venue_approval), not just the
    # legacy parent `result["artist_id"]` at status='booked'. Multi-slot
    # gigs stored the booked artist on `gig_slots.artist_id` — the old
    # branch here silently missed them and mid-contract artists.
    try:
        _booked_slots = db.execute(
            text("""
                SELECT DISTINCT gs.artist_id, a.name as artist_name
                FROM gig_slots gs
                JOIN artists a ON a.id = gs.artist_id
                WHERE gs.gig_id = :gid
                  AND gs.artist_id IS NOT NULL
                  AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
            """),
            {"gid": gig_id}
        ).mappings().all()
    except Exception:
        _booked_slots = []
    for _bs in _booked_slots:
        try:
            notify_gig_cancelled(
                db, dict(result), gig_id, result["venue_id"], _bs["artist_id"],
                cancelled_by="venue", cancellation_reason=""
            )
        except Exception as _ne:
            logger.warning(f"delete_gig notify_gig_cancelled error (artist={_bs['artist_id']}): {_ne}")
        try:
            send_cancellation_emails(
                db,
                {
                    "id": gig_id,
                    "artist_name": _bs["artist_name"] or result.get("artist_name", "Artist"),
                    "venue_name": result.get("venue_name", ""),
                    "artist_id": _bs["artist_id"],
                    "venue_id": result["venue_id"],
                    "date": result["date"],
                    "start_time": result.get("start_time"),
                    "end_time": result.get("end_time"),
                },
                cancellation_reason="",
                cancelled_by="venue",
            )
        except Exception as _ee:
            logger.warning(f"delete_gig send_cancellation_emails error (artist={_bs['artist_id']}): {_ee}")

    # If gig is in waitlist mode, notify the artist who holds the active offer
    try:
        offered = db.execute(
            text("""SELECT wo.artist_id, wo.user_id, a.name as artist_name
                    FROM waitlist_offered wo
                    JOIN artists a ON a.id = wo.artist_id
                    WHERE wo.gig_id = :gid
                      AND wo.offer_expires_at > datetime('now')
                    LIMIT 1"""),
            {"gid": gig_id}
        ).mappings().first()
        if offered:
            _date_str = format_email_date(str(result["date"])) if result["date"] else "your upcoming date"
            # `waitlist_offered.user_id` is whoever the offer was
            # recorded against, i.e. the act's owner -- and the offer
            # EMAIL fans out over the act's entity_users, so the person
            # who read "you have 24 hours to book it" was not always the
            # person told it had gone away (2026-11-30).
            notify_artist_team(
                db, offered["artist_id"], "gig_cancelled", "Waitlist Offer Cancelled",
                f"Sorry — the gig at {result['venue_name']} on {_date_str} that you were offered "
                f"has been deleted by the venue. The offer is no longer valid.",
                gig_id=gig_id, venue_id=result["venue_id"])
    except Exception as _we:
        logger.warning(f"Could not notify waitlist artist on gig delete: {_we}")

    # Clean up all related records and delete the gig
    try:
        # 2026-12-17: each cleanup commits its own DELETE and rolls back its
        # own failure. A swallowed write holds SQLite's write lock until the
        # next commit or rollback, and `delete_gig_completely` just below
        # sends the date-removed notice -- whose `_log_email` opens a SEPARATE
        # session, so it would block for the full 10s busy_timeout and lose
        # the record of mail already sent (and, in the other process, stall a
        # scheduler sweep: the 2026-12-07 incident).
        #
        # Per-cleanup rather than one commit for the group, and committing
        # rather than only rolling back, for two different reasons. A single
        # rollback here would discard the siblings that already succeeded --
        # and a lingering `flyers` row can then block `DELETE FROM gigs`, so
        # the tidy-looking fix turns a logged warning into a failed delete.
        # Committing each is recoverable instead: the DELETEs are idempotent,
        # so a retry of this endpoint re-runs them cleanly.
        try:
            db.execute(text("DELETE FROM flyers WHERE gig_id = :gid AND is_template = 0"), {"gid": gig_id})
            db.commit()
        except Exception as _ce:
            logger.warning(f"delete_gig: flyers cleanup failed for gig {gig_id}: {_ce}")
            db.rollback()
        try:
            # Audit fix (May 2026 part 5): bind-param key was "gig_id" but the
            # placeholder is :gid — SQLAlchemy raised, the surrounding bare
            # except: pass swallowed it, so notification_sent_log was never
            # cleaned. Stale rows persisted and suppressed emails when a gig
            # was re-created with the same id.
            db.execute(text("DELETE FROM notification_sent_log WHERE gig_id = :gid"), {"gid": gig_id})
            db.commit()
        except Exception as _ce:  # table may not exist on all deployments
            logger.warning(f"delete_gig: notification_sent_log cleanup failed for gig {gig_id}: {_ce}")
            db.rollback()
        # Audit fix (May 2026 part 7): drop pending_approval_tokens for this gig.
        try:
            db.execute(text("DELETE FROM pending_approval_tokens WHERE gig_id = :gid"), {"gid": gig_id})
            db.commit()
        except Exception as _ce:
            logger.warning(f"delete_gig: pending_approval_tokens cleanup failed for gig {gig_id}: {_ce}")
            db.rollback()
        try:
            db.execute(text("DELETE FROM public_activity WHERE gig_id = :gid"), {"gid": gig_id})
            db.commit()
        except Exception as _ce:
            logger.warning(f"delete_gig: public_activity cleanup failed for gig {gig_id}: {_ce}")
            db.rollback()
        try:
            db.execute(text("DELETE FROM notifications WHERE gig_id = :gid"), {"gid": gig_id})
            db.commit()
        except Exception as _ce:
            logger.warning(f"delete_gig: notifications cleanup failed for gig {gig_id}: {_ce}")
            db.rollback()
        delete_gig_completely(db, gig_id)
        db.commit()
    except Exception as e:
        logger.error(f"Failed to delete gig {gig_id}: {e}", exc_info=True)
        db.rollback()
        raise HTTPException(500, f"Delete failed: {str(e)}")
    
    return {"ok": True}

@router.put("/gigs/{gig_id}")
def update_gig(gig_id: int, data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    from backend.utils import check_venue_access
    _validate_door_slots(data.get("slots", []))
    gig = db.execute(
        text("SELECT venue_id, date, start_time, end_time FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, gig["venue_id"], user.id)
    from backend.services.venue_suspension import block_if_suspended
    block_if_suspended(db, gig["venue_id"], "edit gigs")

    # FIX (May 2026 audit #10): backend in-progress guard.
    # The frontend hides Save Changes when a gig is mid-window (Changelog
    # 2026-05-08), but a direct API call or a stale browser tab can still
    # corrupt an in-progress gig — overwrite pay/times, delete open slots,
    # renumber. Refuse the edit if the gig has already started.
    #
    # TZ FIX (May 11 2026): the prod server runs UTC but gig.start_time is
    # stored as venue-local (e.g. "19:00" = 7pm Pacific). Naive datetime.now()
    # returns UTC, so a gig 6 hours before its actual start was being flagged
    # in-progress and the venue's Save click was 409'd silently. Compare in
    # the venue's timezone instead.
    if gig.get("date") and gig.get("start_time"):
        try:
            from backend.utils import get_venue_timezone
            _venue_tz = get_venue_timezone(db, gig["venue_id"])
            _start_naive = datetime.strptime(
                f"{str(gig['date'])[:10]} {gig['start_time']}",
                "%Y-%m-%d %H:%M"
            )
            _start = _start_naive.replace(tzinfo=_venue_tz)
            if datetime.now(_venue_tz) >= _start:
                raise HTTPException(409, "GIG_IN_PROGRESS: Cannot edit a gig that has already started.")
        except ValueError:
            # Malformed time string — fall through; the rest of the endpoint
            # has its own validators and will reject if the data is broken.
            pass
    # Normal gig update — check for time overlap with OTHER gigs at same venue/date first
    new_start = data.get("start_time")
    new_end   = data.get("end_time")
    new_date  = data.get("date")

    if new_start and new_end and new_date:
        # 2026-11-18: `gig` is a RowMapping (`.mappings().first()`, used as
        # `gig["venue_id"]` twenty lines up), so `gig[0]` raised
        # NoSuchColumnError and this endpoint returned 500 for any request
        # carrying date + start_time + end_time together. The venue UI's
        # ordinary gig edit sends no `date`, which is why it never showed --
        # but "convert this gig to a recurring series" does
        # (`venue.create-gigs.js`: `{...gigData, date}` on the gig's own
        # date), so that one date failed while the rest of the series was
        # created, leaving the original gig unconverted.
        venue_id_for_check = gig["venue_id"]
        conflict = db.execute(
            text("""
                SELECT g.id, g.start_time, g.end_time
                FROM gigs g
                WHERE g.venue_id = :vid AND g.date = :date
                  AND g.id != :gid
                  AND g.status NOT IN ('cancelled','deleted')
                  AND g.start_time < :new_end
                  AND g.end_time > :new_start
            """),
            {"vid": venue_id_for_check, "date": new_date, "gid": gig_id,
             "new_start": new_start, "new_end": new_end}
        ).first()
        if conflict:
            raise HTTPException(
                409,
                f"Updated time ({new_start}–{new_end}) overlaps with an existing gig "
                f"at this venue on the same day. Please choose a different time."
            )

    # Who said they could play this night, and what they were told about
    # it (2026-11-23). Taken BEFORE the edit so the notice afterwards can
    # name what moved; None -- and free -- at every venue where nobody has
    # raised a hand. See `venue_lineup.notify_availability_of_edit`.
    from backend.services import venue_lineup as _vl
    _avail_before = _vl.edit_snapshot(db, gig_id)
    # Which SLOT NUMBER each pick was for, because the slot rewrite below
    # deletes and re-inserts every open row and the ids all change
    # (2026-11-23). Without this the pick dangles and the night reads as
    # Open again -- one live row was in that state when it was found.
    _picks_before = _vl.picks_by_slot_number(db, gig_id)
    # And the shape of the slot each OFFER OUT is for, which is a
    # different question: a pick only needs its id re-aimed, while an act
    # holding an offer was offered one set, at one time, for one fee, and
    # has to be TOLD when any of that moves (2026-11-27). The finalized
    # rows were skipped by the line above on the theory that the hold
    # machinery owned them; nothing in it looks at the slot again between
    # the send and the answer, so the offer died pointing at a deleted row
    # while every surface told the act its slot had been "filled".
    _offers_before = _vl.live_offers_by_slot_number(db, gig_id)

    db.execute(
        text("""
            UPDATE gigs
            SET
              title = :title,
              start_time = :start_time,
              end_time = :end_time,
              pay = :pay,
              notes = :notes,
              artist_type = :artist_type,
              band_formats = :band_formats,
              styles = :styles,
              repertoire = :repertoire
            WHERE id = :gid AND status NOT IN ('cancelled', 'deleted')
        """),
        {
            "gid": gig_id,
            "title": data.get("title"),
            "start_time": data.get("start_time"),
            "end_time": data.get("end_time"),
            "pay": data.get("pay"),
            "notes": data.get("notes"),
            "artist_type": data.get("artist_type"),
            "band_formats": data.get("band_formats"),
            "styles": data.get("styles"),
            "repertoire": _rep_of(data),
        }
    )
    
    # Handle slots update if provided
    slots = data.get("slots")
    if slots is not None:
        
        # Delete only OPEN (unbooked) slots
        db.execute(
            text("DELETE FROM gig_slots WHERE gig_id = :gid AND status = 'open'"),
            {"gid": gig_id}
        )
        
        # Get max slot_number from remaining booked slots
        row = db.execute(
            text("SELECT COALESCE(MAX(slot_number), 0) as max_num FROM gig_slots WHERE gig_id = :gid"),
            {"gid": gig_id}
        ).fetchone()
        next_num = row[0] + 1
        
        # Insert new open slots
        for s in slots:
            db.execute(
                text("""
                    INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, pay, status,
                                           artist_type, band_formats, styles, repertoire, deal_type, door_pct, guarantee_cents, apply_override, requires_equipment)
                    VALUES (:gig_id, :slot_number, :start_time, :end_time, :pay, 'open',
                            :artist_type, :band_formats, :styles, :repertoire, COALESCE(:deal_type, 'flat'), COALESCE(:door_pct, 0), COALESCE(:guarantee_cents, 0), COALESCE(:apply_override, 0), :requires_equipment)
                """),
                {
                    "gig_id": gig_id,
                    "slot_number": next_num,
                    "start_time": s["start_time"],
                    "end_time": s["end_time"],
                    "pay": s.get("pay", 0),
                    "artist_type": s.get("artist_type"),
                    "band_formats": s.get("band_formats"),
                    "styles": s.get("styles"),
                    "repertoire": _rep_of(s),
                    "deal_type": s.get("deal_type"),
                    "door_pct": s.get("door_pct"),
                    "guarantee_cents": s.get("guarantee_cents"),
                    "apply_override": 1 if s.get("apply_override") else 0,
                    "requires_equipment": (1 if bool(s.get("requires_equipment")) else 0) if s.get("requires_equipment") is not None else None,
                }
            )
            from backend.services.gig_pay import save_slot_ladder as _sl
            _sl(db, gig_id, next_num, s)
            next_num += 1
        
        # Renumber all slots by start_time
        all_slots = db.execute(
            text("SELECT id FROM gig_slots WHERE gig_id = :gid ORDER BY start_time ASC"),
            {"gid": gig_id}
        ).fetchall()
        for i, slot_row in enumerate(all_slots, 1):
            db.execute(
                text("UPDATE gig_slots SET slot_number = :num WHERE id = :sid"),
                {"num": i, "sid": slot_row[0]}
            )
        # AFTER the renumber, so a pick lands on the slot that now holds
        # its number rather than on whatever id happened to be reused.
        _vl.repoint_picks(db, gig_id, _picks_before)
        _vl.repoint_live_offers(db, gig_id, _offers_before)
        
        # Update parent gig start/end + pay from all slots so other endpoints
        # (gig list, modal, effective-pay, scheduler) read the correct values.
        # FIX (May 2026): pay was previously NOT synced — only start/end. Result:
        # editing a slot's pay would update emails (which read slot.pay) but the
        # venue's gig details modal still showed the stale parent gig.pay value.
        # PROD BUG (May 10 2026): MIN(start_time)/MAX(end_time) string-sorts
        # times, which breaks overnight gigs ("01:00" < "23:00" lexically).
        # Use slot_number ordering — slot 1's start = chronological start,
        # last slot's end = chronological end.
        times = db.execute(
            text("""
                SELECT
                  (SELECT start_time FROM gig_slots WHERE gig_id = :gid ORDER BY slot_number ASC  LIMIT 1) as st,
                  (SELECT end_time   FROM gig_slots WHERE gig_id = :gid ORDER BY slot_number DESC LIMIT 1) as et,
                  (SELECT MAX(pay)   FROM gig_slots WHERE gig_id = :gid)                                  as max_pay
            """),
            {"gid": gig_id}
        ).fetchone()
        if times and times[0]:
            db.execute(
                text("UPDATE gigs SET start_time = :st, end_time = :et, pay = :pay WHERE id = :gid"),
                # `MAX(pay)` is NULL only when EVERY slot is unpriced, which is a
                # TBD gig -- so it rides through as NULL (2026-11-20). Coercing
                # it to 0 here turned "no price set" into "agreed free" on the
                # one path the venue cannot see: a slot-time edit.
                {"gid": gig_id, "st": times[0], "et": times[1], "pay": times[2]}
            )

    # Spec overrides for this gig. Sent only when the venue actually changed
    # one, and an explicit null returns the field to the venue default — a
    # venue has to be able to undo an override, not just set one.
    from backend.services.gig_spec import save_overrides as _save_spec
    _save_spec(db, gig_id, data)

    # The per-lineup pay ladder, same treatment (2026-11-15). A venue
    # editing an open gig must be able to change what each lineup pays, and
    # to clear the ladder back to a flat figure — otherwise the only way to
    # re-price a gig is to delete and repost it.
    from backend.services.gig_pay import save_ladder as _save_ladder
    _save_ladder(db, gig_id, gig["venue_id"], data,
                 artist_type=data.get("artist_type"))

    db.commit()

    # The acts that told this venue they were free on this night have just
    # had it moved under them. They are asked again rather than withdrawn
    # (2026-11-23) -- nothing here changes who the venue may pick.
    _vl.notify_availability_of_edit(db, gig_id, _avail_before)
    _vl.notify_offers_of_edit(db, gig_id, _offers_before)

    return {"ok": True}


@router.post("/api/gigs/{gig_id}/restore")
def restore_cancelled_gig(gig_id: int,
                          user=Depends(get_current_user),
                          db=Depends(get_db)):
    """Un-cancel a gig — flip status='cancelled' back to 'open'.

    Only meaningful for gigs the venue previously cancelled with
    keep_cancelled=True (they appear on the calendar with the
    CANCELLED marker). Slots reopen too. Money already refunded
    stays refunded; venue re-collects when the gig is re-booked.
    """
    from backend.utils import check_venue_access
    gig = db.execute(text(
        "SELECT venue_id, status FROM gigs WHERE id = :gid"
    ), {"gid": gig_id}).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, gig["venue_id"], user.id)
    from backend.services.venue_suspension import block_if_suspended
    block_if_suspended(db, gig["venue_id"], "restore a cancelled gig")
    if gig["status"] != 'cancelled':
        # Not an error state — the venue may have double-clicked or
        # opened a stale modal. Just report the current state.
        return {"ok": True, "already_active": True, "status": gig["status"]}
    db.execute(text(
        "UPDATE gigs SET status = 'open' WHERE id = :gid"
    ), {"gid": gig_id})
    db.execute(text(
        "UPDATE gig_slots SET status = 'open' WHERE gig_id = :gid AND status = 'cancelled'"
    ), {"gid": gig_id})
    db.commit()
    # Audit trail so incident review can trace restores separately
    # from creates (they're not the same thing operationally).
    try:
        from backend.utils import log_admin_action
        log_admin_action(
            db, user, "gig_restore",
            target_table="gigs", target_id=gig_id,
            metadata={"venue_id": int(gig["venue_id"])},
        )
    except Exception:
        pass
    return {"ok": True, "status": "open"}


@router.post("/api/gigs/{gig_id}/detach-series")
def detach_from_series(gig_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Remove a single gig from its recurring series, making it a standalone gig."""
    from backend.utils import check_venue_access
    gig = db.execute(text("SELECT venue_id FROM gigs WHERE id = :gid"), {"gid": gig_id}).first()
    if not gig:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, gig[0], user.id)
    db.execute(
        text("UPDATE gigs SET recurring_group_id = NULL, is_recurring = 0 WHERE id = :gid"),
        {"gid": gig_id}
    )
    db.commit()
    return {"ok": True}


@router.put("/api/gigs/{gig_id}/booked-edit")
def booked_edit_gig(gig_id: int, data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    """Update a booked gig: title, notes, slot times/pay. Does NOT change artist type/styles/lineup."""
    from backend.utils import check_venue_access
    gig = db.execute(text("SELECT venue_id FROM gigs WHERE id = :gid"), {"gid": gig_id}).first()
    if not gig:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, gig[0], user.id)

    # Same availability snapshot `update_gig` takes (2026-11-23): a
    # part-booked night still has OPEN slots, this endpoint re-times and
    # deletes them, and the acts waiting on those slots are told nothing
    # by `send_gig_edited_emails` -- which mails the artists who are
    # BOOKED.
    from backend.services import venue_lineup as _vl
    _avail_before = _vl.edit_snapshot(db, gig_id)
    # This endpoint keeps a slot's row (it UPDATEs by slot_number) but
    # DELETEs the open slots the venue removed, so a pick on a removed
    # slot would dangle. Same capture, same restore: the kept slots
    # re-point to themselves and a removed one drops the pick.
    _picks_before = _vl.picks_by_slot_number(db, gig_id)
    # The same for an offer that is OUT, which is a different question:
    # a pick needs its id re-aimed, an act holding an offer needs TELLING
    # when the set it was offered moves (2026-11-27).
    _offers_before = _vl.live_offers_by_slot_number(db, gig_id)

    # Update title, notes on the gig (any status)
    db.execute(
        text("""
            UPDATE gigs
            SET title = :title, notes = :notes
            WHERE id = :gid
        """),
        {"gid": gig_id, "title": data.get("title"), "notes": data.get("notes")}
    )

    # Update each slot: times and pay only (preserve status, artist, etc.)
    slots = data.get("slots", [])
    for s in slots:
        slot_num = s.get("slot_number")
        if slot_num is None:
            continue
        db.execute(
            text("""
                UPDATE gig_slots
                SET start_time = :start_time,
                    end_time   = :end_time,
                    pay        = :pay,
                    deal_type        = COALESCE(:deal_type, deal_type),
                    door_pct         = COALESCE(:door_pct, door_pct),
                    guarantee_cents  = COALESCE(:guarantee_cents, guarantee_cents),
                    apply_override   = COALESCE(:apply_override, apply_override)
                WHERE gig_id = :gig_id AND slot_number = :slot_number
            """),
            {
                "gig_id":     gig_id,
                "slot_number": slot_num,
                "start_time": s.get("start_time"),
                "end_time":   s.get("end_time"),
                "pay":        s.get("pay", 0),
                "deal_type":       s.get("deal_type"),
                "door_pct":        s.get("door_pct"),
                "guarantee_cents": s.get("guarantee_cents"),
                "apply_override":  (1 if s.get("apply_override") else 0) if s.get("apply_override") is not None else None,
            }
        )

    # Delete OPEN slots that were removed in the UI (not present in submitted list)
    submitted_nums = [int(s.get("slot_number")) for s in slots if s.get("slot_number") is not None]
    if submitted_nums:
        # Build parameterized placeholders to avoid any SQL injection risk
        param_keys = {f"sn{i}": n for i, n in enumerate(submitted_nums)}
        ph = ", ".join(f":{k}" for k in param_keys)
        params = {"gid": gig_id, **param_keys}
        db.execute(
            text(f"DELETE FROM gig_slots WHERE gig_id = :gid AND status = \'open\' AND slot_number NOT IN ({ph})"),
            params
        )
    else:
        # No slots submitted — delete all open slots
        db.execute(
            text("DELETE FROM gig_slots WHERE gig_id = :gid AND status = 'open'"),
            {"gid": gig_id}
        )

    # Add any NEW open slots (slot_number not yet in DB)
    existing_nums = set(
        r[0] for r in db.execute(
            text("SELECT slot_number FROM gig_slots WHERE gig_id = :gid"),
            {"gid": gig_id}
        ).fetchall()
    )
    for s in slots:
        slot_num = s.get("slot_number")
        if slot_num not in existing_nums:
            db.execute(
                text("""
                    INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, pay, status,
                                           artist_type, band_formats, styles, repertoire, deal_type, door_pct, guarantee_cents, apply_override, requires_equipment)
                    VALUES (:gig_id, :slot_number, :start_time, :end_time, :pay, 'open',
                            :artist_type, :band_formats, :styles, :repertoire, COALESCE(:deal_type, 'flat'), COALESCE(:door_pct, 0), COALESCE(:guarantee_cents, 0), COALESCE(:apply_override, 0), :requires_equipment)
                """),
                {
                    "gig_id":      gig_id,
                    "slot_number": slot_num,
                    "start_time":  s.get("start_time"),
                    "end_time":    s.get("end_time"),
                    "pay":         s.get("pay", 0),
                    "artist_type": s.get("artist_type"),
                    "band_formats":s.get("band_formats"),
                    "styles":      s.get("styles"),
                    "repertoire":  _rep_of(s),
                    "deal_type": s.get("deal_type"),
                    "door_pct": s.get("door_pct"),
                    "guarantee_cents": s.get("guarantee_cents"),
                    # 2026-11-16: this site and the series one below had
                    # drifted and lost `apply_override`, so a door slot
                    # added by an edit forgot the venue's per-slot opt-in
                    # and silently stopped honouring pay overrides.
                    "apply_override": 1 if s.get("apply_override") else 0,
                    "requires_equipment": (1 if bool(s.get("requires_equipment")) else 0) if s.get("requires_equipment") is not None else None,
                }
            )
            from backend.services.gig_pay import save_slot_ladder as _sl
            _sl(db, gig_id, slot_num, s)

    # After the slot set is settled: a pick on a slot this edit removed
    # would otherwise point at a deleted row (2026-11-23).
    _vl.repoint_picks(db, gig_id, _picks_before)
    _vl.repoint_live_offers(db, gig_id, _offers_before)

    # Update parent gig start/end + pay from all slots so other endpoints
    # (gig list, modal, effective-pay, scheduler) read the correct values.
    # FIX (May 2026): pay was previously NOT synced — only start/end. Result:
    # editing a slot's pay would update emails (which read slot.pay) but the
    # venue's gig details modal still showed the stale parent gig.pay value.
    # PROD BUG (May 10 2026): see comment on the sibling site — overnight
    # gigs break string-time MIN/MAX. Use slot_number ordering.
    times = db.execute(
        text("""
            SELECT
              (SELECT start_time FROM gig_slots WHERE gig_id = :gid ORDER BY slot_number ASC  LIMIT 1) as st,
              (SELECT end_time   FROM gig_slots WHERE gig_id = :gid ORDER BY slot_number DESC LIMIT 1) as et,
              (SELECT MAX(pay)   FROM gig_slots WHERE gig_id = :gid)                                  as max_pay
        """),
        {"gid": gig_id}
    ).fetchone()
    if times and times[0]:
        db.execute(
            text("UPDATE gigs SET start_time = :st, end_time = :et, pay = :pay WHERE id = :gid"),
            # `MAX(pay)` is NULL only when EVERY slot is unpriced, which is a
                # TBD gig -- so it rides through as NULL (2026-11-20). Coercing
                # it to 0 here turned "no price set" into "agreed free" on the
                # one path the venue cannot see: a slot-time edit.
                {"gid": gig_id, "st": times[0], "et": times[1], "pay": times[2]}
        )

    # Audit fix (May 2026 part 9): when slot pay changes, the artist_payout
    # child txn's amount_cents must follow so fee recomputation is correct.
    # Without this, _recompute_gig_fees reads stale child amounts and the
    # parent venue_charge / artist fee distribution drift from slot.pay.
    # Only safe while parent is still 'scheduled'/'test' — past that, money
    # has moved and rebalancing would corrupt accounting (the same guard
    # _recompute_gig_fees enforces).
    try:
        parent_status = db.execute(
            text("""SELECT status FROM transactions
                    WHERE gig_id = :gid AND transaction_type = 'venue_charge'
                      AND status NOT IN ('payment_cancelled')
                    ORDER BY id DESC LIMIT 1"""),
            {"gid": gig_id}
        ).scalar()
        if parent_status in ("scheduled",):
            booked_slots = db.execute(
                text("""SELECT artist_id, COALESCE(SUM(pay), 0) AS pay_sum
                        FROM gig_slots
                        WHERE gig_id = :gid AND status = 'booked' AND artist_id IS NOT NULL
                        GROUP BY artist_id"""),
                {"gid": gig_id}
            ).mappings().all()
            for r in booked_slots:
                _new_cents = int(float(r["pay_sum"] or 0) * 100)
                db.execute(
                    text("""UPDATE transactions
                            SET amount_cents = :amt
                            WHERE gig_id = :gid AND artist_id = :aid
                              AND transaction_type = 'artist_payout'
                              AND status NOT IN ('payment_cancelled')"""),
                    {"amt": _new_cents, "gid": gig_id, "aid": r["artist_id"]}
                )
            _recompute_gig_fees(db, gig_id)
        elif parent_status is not None:
            logger.warning(
                f"[booked_edit_gig] gig {gig_id}: parent venue_charge status={parent_status!r} — "
                f"slot.pay edits made but transaction amounts NOT recomputed (real money moved)"
            )
    except Exception as _rce:
        logger.warning(f"[booked_edit_gig] fee recompute failed for gig {gig_id}: {_rce}")

    # A venue can decide to bring the PA after a gig is booked; the artist
    # still needs to see it. Same resolution path, so search, the gig
    # modal and the contract all agree.
    from backend.services.gig_spec import save_overrides as _save_spec
    _save_spec(db, gig_id, data)

    db.commit()

    # Notify all booked artists that the gig has been edited
    try:
        from backend.services.notification_service import notify_gig_edited
        from backend.services.email_dispatch import send_gig_edited_emails
        gig_info = db.execute(text("""
            SELECT g.date, v.venue_name, v.id as venue_id
            FROM gigs g JOIN venues v ON g.venue_id = v.id WHERE g.id = :gid
        """), {"gid": gig_id}).mappings().first()
        if gig_info:
            notify_gig_edited(db, gig_id, gig_info["venue_id"], gig_info["venue_name"], str(gig_info["date"]))
            db.commit()
        send_gig_edited_emails(db, gig_id)
    except Exception as e:
        logger.error(f"[BOOKED_EDIT] gig-edited notify/email error: {e}", exc_info=True)

    _vl.notify_availability_of_edit(db, gig_id, _avail_before)
    _vl.notify_offers_of_edit(db, gig_id, _offers_before)

    return {"ok": True}
@router.put("/venues/{venue_id}/gigs/recurring/{recurring_group_id}")
def update_recurring_gigs(venue_id: int, recurring_group_id: str, data: dict, request: Request, user=Depends(get_current_user), db=Depends(get_db)):
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)
    from backend.services.venue_suspension import block_if_suspended
    block_if_suspended(db, venue_id, "edit gigs")
    from_date = request.query_params.get('from_date')

    # Audit fix (Jul 2026 audit — B-H2): bulk time update was skipping
    # the per-date overlap check that both `create_gig` and `update_gig`
    # enforce. A venue re-timing a recurring series could produce
    # overlapping OPEN gigs on the same date. Validate first, fail 409
    # with the conflicting dates listed.
    _new_start = data.get("start_time")
    _new_end   = data.get("end_time")
    if _new_start and _new_end and from_date:
        _conflicts = db.execute(
            text("""
                WITH affected AS (
                    SELECT id, date FROM gigs
                    WHERE recurring_group_id = :group_id
                      AND venue_id = :venue_id
                      AND date >= :from_date
                      AND status = 'open'
                )
                SELECT a.date, g.id AS other_id,
                       g.start_time AS other_start, g.end_time AS other_end
                FROM affected a
                JOIN gigs g
                  ON g.venue_id = :venue_id
                 AND g.date = a.date
                 AND g.id != a.id
                WHERE
                  -- overlap: NOT (new_end <= other_start OR new_start >= other_end)
                  NOT (
                    time(:new_end)   <= time(g.start_time)
                    OR
                    time(:new_start) >= time(g.end_time)
                  )
                ORDER BY a.date
                LIMIT 8
            """),
            {
                "group_id": recurring_group_id,
                "venue_id": venue_id,
                "from_date": from_date,
                "new_start": _new_start,
                "new_end": _new_end,
            }
        ).mappings().all()
        if _conflicts:
            _dates = [f"{c['date']} ({c['other_start']}–{c['other_end']})" for c in _conflicts]
            raise HTTPException(
                409,
                "Time change would overlap existing gigs on: " + ", ".join(_dates) +
                ". Adjust the time or edit those gigs first."
            )

    # Every night in the series gets its own before-shape (2026-11-23):
    # the acts waiting on the 6th and the acts waiting on the 13th are
    # different people. Same WHERE as the UPDATE below, so the two cannot
    # disagree about which nights were touched.
    from backend.services import venue_lineup as _vl
    _touched_gig_ids = [
        r[0] for r in db.execute(
            text("""SELECT id FROM gigs
                     WHERE recurring_group_id = :group_id
                       AND venue_id = :venue_id
                       AND date >= :from_date
                       AND status = 'open'"""),
            {"group_id": recurring_group_id, "venue_id": venue_id,
             "from_date": from_date}).fetchall()]
    _avail_before = _vl.edit_snapshots(db, _touched_gig_ids)
    # And the offers out on those nights. This editor UPDATEs slot rows in
    # place rather than rebuilding them, so no pick dangles here and there
    # is nothing to re-aim -- but an act holding an offer still has to be
    # told that the set it was offered moved, which until 2026-11-27 no
    # editor did.
    #
    # Off the gig-id list, NOT off `_avail_before`'s keys: that mapping
    # holds only the nights where somebody had raised a hand, so keying
    # off it would skip exactly the night whose only waiting act is the
    # one holding the offer.
    _offers_before = _vl.live_offers_by_slot_numbers(db, _touched_gig_ids)

    result = db.execute(
        text("""
            UPDATE gigs
            SET
              title = :title,
              start_time = :start_time,
              end_time = :end_time,
              pay = :pay,
              notes = :notes,
              artist_type = :artist_type,
              band_formats = :band_formats,
              styles = :styles,
              repertoire = :repertoire
            WHERE recurring_group_id = :group_id
              AND venue_id = :venue_id
              AND date >= :from_date
              AND status = 'open'
        """),
        {
            "group_id": recurring_group_id,
            "venue_id": venue_id,
            "from_date": from_date,
            "title": data.get("title"),
            "start_time": data.get("start_time"),
            "end_time": data.get("end_time"),
            "pay": data.get("pay"),
            "notes": data.get("notes"),
            "artist_type": data.get("artist_type"),
            "band_formats": data.get("band_formats"),
            "styles": data.get("styles"),
            "repertoire": _rep_of(data)
        }
    )
    # Audit fix #16 (May 2026): also propagate the new times/pay to gig_slots
    # rows on the affected open gigs. Previously only the gigs row was updated,
    # leaving slot rows with stale start_time/end_time/pay — every downstream
    # query that reads slots (gig list, public flyer, slot booking) would
    # display the OLD values until something else mutated the slots.
    try:
        # Door-deal fields are propagated alongside times/pay so a recurring
        # series edited with new door split terms updates ALL future open
        # slots in the series — not just the gig-level fields. COALESCE
        # preserves existing slot values when the payload doesn't carry
        # door config (e.g. edits that leave deal_type out).
        db.execute(
            text("""
                UPDATE gig_slots
                SET start_time = :st,
                    end_time   = :et,
                    pay        = :pay,
                    deal_type        = COALESCE(:deal_type, deal_type),
                    door_pct         = COALESCE(:door_pct, door_pct),
                    guarantee_cents  = COALESCE(:guarantee_cents, guarantee_cents)
                WHERE gig_id IN (
                    SELECT id FROM gigs
                    WHERE recurring_group_id = :group_id
                      AND venue_id = :venue_id
                      AND date >= :from_date
                      AND status = 'open'
                )
                  AND status = 'open'
            """),
            {
                "group_id": recurring_group_id, "venue_id": venue_id, "from_date": from_date,
                "st": data.get("start_time"), "et": data.get("end_time"), "pay": data.get("pay"),
                "deal_type":       data.get("deal_type"),
                "door_pct":        data.get("door_pct"),
                "guarantee_cents": data.get("guarantee_cents"),
            }
        )
    except Exception as _se:
        logger.warning(f"update_recurring_gigs slot sync skipped: {_se}")

    db.commit()

    _vl.notify_availability_of_edits(db, _avail_before)
    _vl.notify_offers_of_edits(db, _offers_before)

    return {"ok": True, "updated": result.rowcount}

# v97: UPDATE RECURRING SERIES WITH ADD/REMOVE GIGS
@router.put("/venues/{venue_id}/gigs/recurring/{recurring_group_id}/update-series")
def update_recurring_series(venue_id: int, recurring_group_id: str, data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    """
    Update a recurring series: update fields AND add/remove gigs based on new settings.
    - New gigs added if occurrences increased or new days selected
    - Non-booked gigs removed if occurrences decreased
    - Booked gigs are NEVER deleted
    """
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)
    from backend.services.venue_suspension import block_if_suspended
    block_if_suspended(db, venue_id, "edit gigs")
    from_date = data.get('from_date')
    
    
    # 1. Get existing gigs in the series (from this date forward)
    existing_gigs = db.execute(
        text("""
            SELECT id, date, status
            FROM gigs
            WHERE recurring_group_id = :group_id
              AND venue_id = :venue_id
              AND date >= :from_date
            ORDER BY date
        """),
        {"group_id": recurring_group_id, "venue_id": venue_id, "from_date": from_date}
    ).mappings().all()
    
    existing_dates = {g['date']: {'id': g['id'], 'status': g['status']} for g in existing_gigs}

    # Same availability snapshot the other three editors take
    # (2026-11-23). `existing_gigs` is already every future occurrence
    # this call may re-time.
    from backend.services import venue_lineup as _vl
    _avail_before = _vl.edit_snapshots(db, [g['id'] for g in existing_gigs])
    # Picks and offers, for every night this call may rewrite. Neither was
    # captured here: both recurring editors were wired for the
    # availability notice in 2026-11-23 and for nothing else, so a venue
    # editing a SERIES dangled every pick on it -- the same defect
    # `repoint_picks` was written for, on the two call sites it never
    # reached (found 2026-11-27, wiring the offer half beside it). The
    # slots are re-inserted with explicit numbers 1..N here, so a number
    # is as stable a handle as it is under `update_gig`'s renumber.
    _picks_before = _vl.picks_by_slot_numbers(
        db, [g['id'] for g in existing_gigs])
    _offers_before = _vl.live_offers_by_slot_numbers(
        db, [g['id'] for g in existing_gigs])

    # Spec overrides apply to every future occurrence in the series, which is
    # what "we're bringing the PA for this residency" means. Past gigs are
    # already excluded by the `date >= :from_date` filter above — rewriting
    # the spec on a gig that has happened would change what it said after the
    # fact, including on a signed contract.
    from backend.services.gig_spec import save_overrides as _save_spec
    _save_spec(db, [g['id'] for g in existing_gigs], data)

    # The ladder applies to every future occurrence too — that is what
    # "full bands get $400 at this residency" means. Past gigs are already
    # excluded by the date filter above; re-pricing a gig that has happened
    # would change what it said after the fact, contract included.
    from backend.services.gig_pay import save_ladder as _save_ladder
    for _g in existing_gigs:
        _save_ladder(db, _g['id'], _g.get('venue_id') or venue_id, data,
                     artist_type=data.get("artist_type"))
    
    # 2. Calculate target dates ONLY if recurring schedule settings were provided
    # If days_of_week is empty/null, skip add/delete — just update field values
    days_of_week_raw = data.get('recurring_days_of_week', '') or ''
    skip_schedule_recalc = not days_of_week_raw.strip()

    target_dates = []
    if not skip_schedule_recalc:
        target_dates = generate_recurring_dates_backend(
            start_date=from_date,
            interval_weeks=data.get('recurring_interval_weeks', 1),
            days_of_week=days_of_week_raw,
            end_type=data.get('recurring_end_type', 'never'),
            end_after=data.get('recurring_end_after'),
            end_by_date=data.get('recurring_end_by_date')
        )
    
    # 3. Add missing gigs (only when schedule was provided)
    gigs_added = 0
    conflicts = []  # dates where another gig already exists at overlapping time
    skip_dates = set(data.get('skip_dates', []) or [])
    force_overlap = bool(data.get('force_overlap', False))

    # Detect series-hold so we can propagate it to any newly inserted
    # instances (Jul 2026 audit fix #12). If ANY existing gig in this
    # series has hold_status='active' AND hold-source waitlist rows,
    # the venue is mid-rotation — the new dates need to join the hold
    # so the venue doesn't get a confusing mix of publicly-bookable
    # extensions and privately-held originals.
    _series_hold_artist_ids = []
    _series_hold_window = 24
    _series_hold_email_pref = True
    try:
        _h_check = db.execute(
            text("""SELECT 1 FROM gigs g
                    WHERE g.recurring_group_id = :rgid
                      AND g.hold_status = 'active'
                      AND EXISTS (SELECT 1 FROM gig_waitlist wl
                                  WHERE wl.gig_id = g.id AND wl.source = 'hold')
                    LIMIT 1"""),
            {"rgid": recurring_group_id}
        ).first()
        if _h_check:
            # Pull the canonical hold artist list from the earliest gig
            # in the series — positions are the same across instances.
            _src_gig = db.execute(
                text("""SELECT id, hold_offer_window_hours, hold_email_artists
                        FROM gigs
                        WHERE recurring_group_id = :rgid AND hold_status = 'active'
                        ORDER BY date ASC LIMIT 1"""),
                {"rgid": recurring_group_id}
            ).mappings().first()
            if _src_gig:
                _series_hold_window = int(_src_gig["hold_offer_window_hours"] or 24)
                _series_hold_email_pref = bool(int(_src_gig["hold_email_artists"] or 1))
                _ar_rows = db.execute(
                    text("""SELECT artist_id FROM gig_waitlist
                            WHERE gig_id = :gid AND source = 'hold'
                            ORDER BY position ASC"""),
                    {"gid": _src_gig["id"]}
                ).fetchall()
                _series_hold_artist_ids = [r[0] for r in _ar_rows]
    except Exception as _hxe:
        logger.warning(f"[SERIES_EXTEND] hold-detect failed rgid={recurring_group_id}: {_hxe}")

    if not skip_schedule_recalc:
      new_start = data.get('start_time')
      new_end   = data.get('end_time')
      # 2026-09-17 safety net: when the venue adds a new weekday to a
      # recurring series (e.g. tacks Fridays onto a Wed/Sat series),
      # inherit artist_type / band_formats / styles from the earliest
      # existing gig in the series whenever the payload didn't carry
      # them. Without this fallback, an edit path that omitted these
      # fields left the freshly-inserted Friday gigs with NULL type,
      # which then rendered as "Type not set" on the artist calendar
      # and blocked the artist_matches gate. Existing gigs on the
      # existing weekdays kept their fields, so the mixed-type state
      # was silently created.
      # 2026-11-20: a date added to an existing series inherits whether that
      # series is published. MAX, so if ANY gig in the series is still a
      # draft the new dates are drafts too -- the venue then publishes them
      # deliberately. That is the recoverable direction: the alternative
      # leaks a date from a calendar the venue is still curating, which is
      # the exact thing the feature exists to stop.
      #
      # NOT read through `_fld`/`_series_defaults` below, for two reasons:
      # that lookup is filtered to rows with a non-empty `artist_type` and
      # can return nothing (which would read as published), and `_fld`
      # treats a legitimate 0 as "missing".
      _series_is_draft = db.execute(
          text("""SELECT COALESCE(MAX(is_draft), 0) FROM gigs
                  WHERE recurring_group_id = :rgid"""),
          {"rgid": recurring_group_id}
      ).scalar() or 0

      _series_defaults = db.execute(
          text("""SELECT artist_type, band_formats, styles, repertoire
                  FROM gigs
                  WHERE recurring_group_id = :rgid
                    AND (artist_type IS NOT NULL AND artist_type != '')
                  ORDER BY date ASC LIMIT 1"""),
          {"rgid": recurring_group_id}
      ).mappings().first() or {}
      def _fld(key):
          v = data.get(key)
          if v not in (None, ''):
              return v
          return _series_defaults.get(key)
      for date_str in target_dates:
        if date_str in existing_dates:
            continue
        if date_str in skip_dates:
            continue
        # Check for time overlap with any other gig at this venue on this date
        if new_start and new_end and not force_overlap:
            conflict_row = db.execute(text("""
                SELECT g.id, g.title, g.start_time, g.end_time
                FROM gigs g
                WHERE g.venue_id = :vid AND g.date = :date
                  AND g.id NOT IN (
                      SELECT id FROM gigs WHERE recurring_group_id = :group_id
                  )
                  AND g.status NOT IN ('cancelled','deleted')
                  AND g.start_time < :new_end
                  AND g.end_time > :new_start
            """), {
                "vid": venue_id, "date": date_str,
                "group_id": recurring_group_id,
                "new_start": new_start, "new_end": new_end
            }).mappings().first()
            if conflict_row:
                def _fmt(t):
                    if not t: return ''
                    h, m = int(t[:2]), int(t[3:5])
                    ampm = 'PM' if h >= 12 else 'AM'
                    h12 = h % 12 or 12
                    return f"{h12}:{m:02d} {ampm}"
                conflicts.append({
                    "date": date_str,
                    "existing_title": conflict_row["title"] or "Existing Gig",
                    "existing_times": f"{_fmt(conflict_row['start_time'])}–{_fmt(conflict_row['end_time'])}",
                    "new_times": f"{_fmt(new_start)}–{_fmt(new_end)}"
                })
                continue  # Don't insert this one yet

        # 2026-07-25: RETURNING id inline (pool-swap safety).
        new_gig_id = db.execute(
            text("""
                    INSERT INTO gigs
                        (venue_id, date, start_time, end_time, title, pay, notes, status,
                         artist_type, band_formats, styles, repertoire, is_recurring, is_multi_slot,
                         recurring_group_id,
                         recurring_interval_weeks, recurring_days_of_week,
                         recurring_end_type, recurring_end_after, recurring_end_by_date, is_draft)
                    VALUES
                        (:venue_id, :date, :start_time, :end_time, :title, :pay, :notes, 'open',
                         :artist_type, :band_formats, :styles, :repertoire, 1, 1,
                         :recurring_group_id,
                         :recurring_interval_weeks, :recurring_days_of_week,
                         :recurring_end_type, :recurring_end_after, :recurring_end_by_date, :is_draft) RETURNING id
            """),
            {
                "venue_id": venue_id,
                "is_draft": int(_series_is_draft or 0),
                "date": date_str,
                "start_time": data.get("start_time"),
                "end_time": data.get("end_time"),
                "title": data.get("title"),
                "pay": data.get("pay", 0),
                "notes": data.get("notes"),
                "artist_type": _fld("artist_type"),
                "band_formats": _fld("band_formats"),
                "styles": _fld("styles"),
                "repertoire": _fld("repertoire"),
                "recurring_group_id": recurring_group_id,
                "recurring_interval_weeks": data.get("recurring_interval_weeks"),
                "recurring_days_of_week": data.get("recurring_days_of_week"),
                "recurring_end_type": data.get("recurring_end_type"),
                "recurring_end_after": data.get("recurring_end_after"),
                "recurring_end_by_date": data.get("recurring_end_by_date")
            }
        ).scalar()

        # BUG FIX (Jul 2026 audit): create the slot-1 row so this gig satisfies
        # the "every gig has ≥1 gig_slots row" invariant. Without it the gig
        # rendered as empty in gig_modal, was skipped by every slot-only
        # reader, and the single-slot contract-upload path silently corrupted
        # the parent status. Mirrors the slot-insert pattern in create_gig.
        try:
            db.execute(text("""
                INSERT INTO gig_slots
                    (gig_id, slot_number, start_time, end_time, pay, status,
                     artist_type, band_formats, styles, deal_type,
                     door_pct, guarantee_cents, apply_override)
                VALUES
                    (:gid, 1, :st, :et, :pay, 'open',
                     :atype, :bf, :styles, 'flat',
                     0, 0, 0)
            """), {
                "gid": new_gig_id,
                "st": data.get("start_time"),
                "et": data.get("end_time"),
                "pay": data.get("pay", 0),
                "atype": _fld("artist_type"),
                "bf":    _fld("band_formats"),
                "styles": _fld("styles"),
                "repertoire": _fld("repertoire"),
            })
            # The new instance's gig ladder is copied from the series
            # template above, so slot 1 matching it stores nothing -- but
            # call through the one helper anyway, so a later change to what
            # a slot stores reaches this path too.
            from backend.services.gig_pay import save_slot_ladder as _sl
            _sl(db, new_gig_id, 1, data)
        except Exception as _slot_e:
            logger.warning(f"[SERIES_EXTEND] slot-1 insert failed for gig {new_gig_id}: {_slot_e}")

        try:
            _acf, _ = _get_flyer_helpers()
            _acf(db, new_gig_id, venue_id)
        except Exception:
            pass
        # 2026-12-17: commit this instance before the hold propagation below,
        # which MAILS the offer. Everything above -- the gigs INSERT, slot 1,
        # the ladder, the flyer -- is uncommitted at this point, and an
        # uncommitted write holds SQLite's write lock, so `_log_email`'s own
        # SessionLocal would block for the full 10s busy_timeout and lose the
        # record of mail already sent. Note this is NOT only the error path:
        # the swallowed slot-1 failure above leaves the lock held, but so does
        # the success path, since neither commits. Per iteration, which is
        # also what keeps a crash later in the loop from re-sending the offers
        # this instance already made.
        db.commit()
        # Audit fix #12 (Jul 2026): if this series already has a live
        # hold rotation, propagate it to the new instance so the new
        # date isn't publicly bookable while the rest of the series is
        # privately held. defer_kickoff=True — new dates get staged but
        # don't fire a fresh per-gig rotation; in-flight artists pick
        # them up automatically via _list_series_eligible_gigs on next
        # modal refresh, and the next-in-line artist sees them in
        # their bundled email.
        if _series_hold_artist_ids:
            try:
                from backend.services.gig_hold import create_hold_waitlist
                create_hold_waitlist(
                    db, gig_id=new_gig_id,
                    artist_ids=_series_hold_artist_ids,
                    send_email_now=_series_hold_email_pref,
                    offer_window_hours=_series_hold_window,
                    defer_kickoff=True,
                )
                logger.info(
                    f"[SERIES_EXTEND] propagated hold to new gig={new_gig_id} "
                    f"({len(_series_hold_artist_ids)} artists)"
                )
            except Exception as _he:
                logger.error(f"[SERIES_EXTEND] hold propagation failed for new gig {new_gig_id}: {_he}")
        gigs_added += 1
    
    # 4. Delete extra gigs that shouldn't exist (only if NOT in any in-flight state,
    #    only when schedule was provided).
    # Audit fix (May 2026 part 5): previously the filter was just `status != 'booked'`,
    # which silently destroyed gigs in `pending_contract`, `awaiting_venue_contract`,
    # `pending_venue_approval`, AND their contracts/transactions/notifications.
    # Now we keep the gig (and surface a count so the venue UI can warn) for any
    # in-flight state — only purely `open` or `cancelled` gigs are removed.
    # Also check gig_slots so a parent with status='open' but slots in-flight is
    # protected (multi-slot gigs where one slot is mid-contract).
    _SAFE_TO_DELETE_PARENT = ('open', 'cancelled')
    _INFLIGHT_SLOT_STATUSES = ('booked', 'pending_contract', 'awaiting_venue_contract', 'pending_venue_approval')
    gigs_deleted = 0
    gigs_skipped_inflight = 0
    if not skip_schedule_recalc:
        target_dates_set = set(target_dates)
        for date_str, gig_info in existing_dates.items():
            if date_str in target_dates_set:
                continue
            if gig_info['status'] not in _SAFE_TO_DELETE_PARENT:
                gigs_skipped_inflight += 1
                continue
            # Even when parent is 'open', any slot in an in-flight state means a
            # contract/approval is being worked — refuse to delete that gig.
            _slot_inflight = db.execute(
                text(f"SELECT 1 FROM gig_slots WHERE gig_id = :gid AND status IN ({','.join(repr(s) for s in _INFLIGHT_SLOT_STATUSES)}) LIMIT 1"),
                {"gid": gig_info['id']}
            ).first()
            if _slot_inflight:
                gigs_skipped_inflight += 1
                continue
            # Audit fix Y1 (Jun 30 2026): the bespoke 3-statement delete
            # left orphan rows in gig_contracts, notifications, gig_email_log,
            # public_activity, gig_messages, waitlist_offered, etc. The
            # parent gig is guaranteed to be in `_SAFE_TO_DELETE_PARENT`
            # (open / cancelled — no in-flight money) and no slot is in
            # an in-flight state, so the canonical cleanup helper is
            # safe here. Flyer cleanup (template-aware) stays explicit.
            #
            # Payment YELLOW fix (Jul 1 2026): also run the charged-txn
            # guard before delete_gig_completely so an unexpected orphan
            # payment_cancelled / free_trial audit row (or any FUTURE
            # money-state we forget to exclude from _SAFE_TO_DELETE_PARENT)
            # can't be silently dropped. Matches the guard already in place
            # in cancel_gig / cancel_slot / delete_gig_with_slots.
            try:
                from backend.services.gig_cleanup import assert_no_charged_transactions
                assert_no_charged_transactions(db, gig_info['id'])
            except Exception as _acte:
                logger.warning(
                    f"update_recurring_series: shrink skipped gig={gig_info['id']} — "
                    f"charged-txn guard raised: {_acte}"
                )
                gigs_skipped_inflight += 1
                continue
            # 2026-12-17: commit/rollback this cleanup. delete_gig_completely
            # immediately below sends the date-removed notice, and a swallowed
            # (or merely uncommitted) write here holds the write lock across
            # that send -- `_log_email` opens its own session and would block.
            # Committing rather than only rolling back: a surviving `flyers`
            # row can block `DELETE FROM gigs`, so discarding this DELETE
            # would turn a logged warning into a failed shrink.
            try:
                db.execute(text("DELETE FROM flyers WHERE gig_id = :gid AND is_template = 0"), {"gid": gig_info['id']})
                db.commit()
            except Exception as _ce:
                logger.warning(f"update_recurring_series: flyer cleanup failed for gig={gig_info['id']}: {_ce}")
                db.rollback()
            try:
                from backend.services.gig_cleanup import delete_gig_completely
                delete_gig_completely(db, gig_info['id'])
            except Exception as _del_e:
                # Last-resort fallback — keep the shrink moving even if
                # cleanup encounters an unexpected ancillary-table miss.
                logger.warning(f"update_recurring_series: delete_gig_completely failed for gig={gig_info['id']}: {_del_e}")
                try:
                    from backend.routes.waitlist import cleanup_gig_waitlist
                    cleanup_gig_waitlist(db, gig_info['id'])
                except Exception: pass
                db.execute(text("DELETE FROM gig_slots WHERE gig_id = :gid"), {"gid": gig_info['id']})
                db.execute(text("DELETE FROM gigs WHERE id = :gid"), {"gid": gig_info['id']})
            gigs_deleted += 1
    
    # 5. Update all remaining OPEN gigs with new field values
    update_result = db.execute(
        text("""
            UPDATE gigs
            SET
              title = :title,
              start_time = :start_time,
              end_time = :end_time,
              pay = :pay,
              notes = :notes,
              artist_type = :artist_type,
              band_formats = :band_formats,
              styles = :styles,
              repertoire = :repertoire,
              recurring_interval_weeks = :recurring_interval_weeks,
              recurring_days_of_week = :recurring_days_of_week,
              recurring_end_type = :recurring_end_type,
              recurring_end_after = :recurring_end_after,
              recurring_end_by_date = :recurring_end_by_date
            WHERE recurring_group_id = :group_id
              AND venue_id = :venue_id
              AND date >= :from_date
              AND status = 'open'
        """),
        {
            "group_id": recurring_group_id,
            "venue_id": venue_id,
            "from_date": from_date,
            "title": data.get("title"),
            "start_time": data.get("start_time"),
            "end_time": data.get("end_time"),
            "pay": data.get("pay"),
            "notes": data.get("notes"),
            "artist_type": data.get("artist_type"),
            "band_formats": data.get("band_formats"),
            "styles": data.get("styles"),
            "repertoire": _rep_of(data),
            "recurring_interval_weeks": data.get("recurring_interval_weeks"),
            "recurring_days_of_week": data.get("recurring_days_of_week"),
            "recurring_end_type": data.get("recurring_end_type"),
            "recurring_end_after": data.get("recurring_end_after"),
            "recurring_end_by_date": data.get("recurring_end_by_date")
        }
    )

    # 6. Update slots for all open gigs in series.
    # Audit fix (May 2026 part 10): also sync slot times/pay on booked
    # slots when the gig-level UPDATE above pushed new values. Otherwise
    # the parent gig says 7-10pm $200 but a booked slot still says
    # 8-11pm $150 — artist shows up at the wrong time. Mirrors what
    # `booked_edit_gig` does for single-gig edits.
    slots = data.get("slots", [])
    if slots:
        open_gig_ids = db.execute(
            text("""
                SELECT id FROM gigs
                WHERE recurring_group_id = :group_id
                  AND venue_id = :venue_id
                  AND date >= :from_date
                  AND status = 'open'
            """),
            {"group_id": recurring_group_id, "venue_id": venue_id, "from_date": from_date}
        ).fetchall()
        for (og_id,) in open_gig_ids:
            # First, UPDATE the existing booked/in-flight slots so their
            # times/pay stay synced with the parent gig values. Pay change
            # on already-booked slots will be picked up by _recompute_gig_fees
            # only if parent txn is still 'scheduled'/'test' (real money
            # not committed) — same guard as booked_edit_gig.
            for i, s in enumerate(slots, 1):
                db.execute(text("""
                    UPDATE gig_slots
                    SET start_time = :start_time, end_time = :end_time, pay = :pay
                    WHERE gig_id = :gid AND slot_number = :sn
                """), {"gid": og_id, "sn": i,
                       "start_time": s.get("start_time"),
                       "end_time": s.get("end_time"),
                       "pay": s.get("pay", 0)})
            # Then drop and re-create the OPEN slots only (in case slot count changed)
            db.execute(text("DELETE FROM gig_slots WHERE gig_id = :gid AND status = 'open'"), {"gid": og_id})
            for i, s in enumerate(slots, 1):
                # Skip if a non-open slot already exists with this slot_number
                existing = db.execute(text(
                    "SELECT 1 FROM gig_slots WHERE gig_id = :gid AND slot_number = :sn"
                ), {"gid": og_id, "sn": i}).first()
                if existing:
                    continue
                db.execute(
                    text("""
                        INSERT INTO gig_slots (gig_id, slot_number, start_time, end_time, pay, status,
                                               artist_type, band_formats, styles, repertoire, deal_type, door_pct, guarantee_cents, apply_override, requires_equipment)
                        VALUES (:gig_id, :slot_number, :start_time, :end_time, :pay, 'open',
                                :artist_type, :band_formats, :styles, :repertoire, COALESCE(:deal_type, 'flat'), COALESCE(:door_pct, 0), COALESCE(:guarantee_cents, 0), COALESCE(:apply_override, 0), :requires_equipment)
                    """),
                    {
                        "gig_id": og_id, "slot_number": i,
                        "start_time": s.get("start_time"), "end_time": s.get("end_time"),
                        "pay": s.get("pay", 0), "artist_type": s.get("artist_type"),
                        "band_formats": s.get("band_formats"), "styles": s.get("styles"),
                    "repertoire": _rep_of(s),
                    "deal_type": s.get("deal_type"),
                    "door_pct": s.get("door_pct"),
                    "guarantee_cents": s.get("guarantee_cents"),
                    "apply_override": 1 if s.get("apply_override") else 0,
                    "requires_equipment": (1 if bool(s.get("requires_equipment")) else 0) if s.get("requires_equipment") is not None else None,
                    }
                )
                from backend.services.gig_pay import save_slot_ladder as _sl
                _sl(db, og_id, i, s)
        # Every gig's open slots have new ids now. Re-aim what pointed at
        # the old ones, by slot number, before the commit.
        _vl.repoint_picks_all(db, _picks_before)
        _vl.repoint_live_offers_all(db, _offers_before)
    
    db.commit()

    _vl.notify_availability_of_edits(db, _avail_before)
    _vl.notify_offers_of_edits(db, _offers_before)

    return {
        "ok": True,
        "added": gigs_added,
        "deleted": gigs_deleted,
        # Audit fix (May 2026 part 6): surface the in-flight-skip count so the
        # venue UI can warn "We preserved N gigs that already had bookings or
        # contracts in progress." Previously this counter incremented but the
        # response shape only mentioned `deleted`, so the venue thought the
        # series was rebuilt cleanly when some in-flight gigs were preserved.
        "skipped_inflight": gigs_skipped_inflight,
        "updated": update_result.rowcount,
        "conflicts": conflicts
    }

def generate_recurring_dates_backend(start_date, interval_weeks, days_of_week, end_type, end_after, end_by_date):
    """
    Generate recurring dates based on settings.
    v97: end_after counts WEEKS, not total gigs (matches frontend behavior)
    """
    from datetime import datetime, timedelta
    
    if not days_of_week:
        return []
    
    # Parse days (0=Sunday, 1=Monday, ..., 6=Saturday)
    selected_days = [int(d) for d in days_of_week.split(',') if d.strip()]
    if not selected_days:
        return []
    selected_days.sort()
    
    # Parse start date
    start = datetime.strptime(start_date, '%Y-%m-%d')
    start_day_of_week = start.weekday()  # Monday=0, Sunday=6
    # Convert to our format (Sunday=0)
    start_day_of_week = (start_day_of_week + 1) % 7
    
    # Determine max weeks. Audit fix (May 2026 part 10): hard cap at 104
    # weeks (~2 years) even if a caller passes a larger end_after. A
    # malicious / stale client previously could pass 500 with 7 days/week
    # and create 3,500 rows in one call. The frontend caps at 104 but a
    # direct API caller bypasses that.
    _HARD_CAP_WEEKS = 104
    max_weeks = None
    if end_type == 'after' and end_after:
        try:
            req = int(end_after)
        except (TypeError, ValueError):
            req = _HARD_CAP_WEEKS
        max_weeks = max(0, min(req, _HARD_CAP_WEEKS))
    elif end_type in ('never', None, ''):
        max_weeks = 52  # No open-ended series — cap at 1 year
    
    # Parse end by date
    end_date = None
    if end_type == 'by' and end_by_date:
        end_date = datetime.strptime(end_by_date, '%Y-%m-%d')
    
    dates = []
    week_offset = 0
    weeks_generated = 0
    
    while weeks_generated < 500:  # Safety limit
        if max_weeks and weeks_generated >= max_weeks:
            break
        
        added_this_week = False
        
        for target_day in selected_days:
            # Calculate date for this target day
            days_from_start = target_day - start_day_of_week
            weeks_to_add = week_offset * interval_weeks
            total_days = (weeks_to_add * 7) + days_from_start
            
            gig_date = start + timedelta(days=total_days)
            
            # Skip if before start date
            if gig_date < start:
                continue
            
            # Check end by date
            if end_date and gig_date > end_date:
                return dates
            
            dates.append(gig_date.strftime('%Y-%m-%d'))
            added_this_week = True
        
        if added_this_week:
            weeks_generated += 1
        
        week_offset += 1
        
        if week_offset > 520:  # 10 year safety limit
            break
    
    return dates

# DELETE ALL GIGS IN RECURRING SERIES (FUTURE GIGS ONLY)
@router.delete("/venues/{venue_id}/gigs/recurring/{recurring_group_id}")
def delete_recurring_gigs(venue_id: int, recurring_group_id: str, request: Request, user=Depends(get_current_user), db=Depends(get_db)):
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)
    from_date = request.query_params.get('from_date')
    
    # Audit fix (May 2026 part 10): refuse to delete gigs that have ANY
    # in-flight slot (booked / pending_contract / awaiting_venue_contract /
    # pending_venue_approval). Parent gig.status='open' is NOT a sufficient
    # gate — every multi-slot gig stays 'open' until all slots fill, so a
    # series occurrence with 1 of 3 slots booked previously passed this
    # filter and got hard-deleted along with the booked artist's contract +
    # signed PDF + transaction row. No refund, no notification, just silent
    # data loss. Also call assert_no_charged_transactions per gig.
    _IN_FLIGHT_SLOTS = ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
    candidate_rows = db.execute(
        text("""
            SELECT g.id, g.date,
                   (SELECT COUNT(*) FROM gig_slots gs
                    WHERE gs.gig_id = g.id AND gs.status IN
                      ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                   ) AS in_flight_slots,
                   (SELECT COUNT(*) FROM transactions t
                    WHERE t.gig_id = g.id
                      AND t.status IN ('charged','paid','transferred','pending_transfer')
                   ) AS charged_txns
            FROM gigs g
            WHERE g.recurring_group_id = :group_id
              AND g.venue_id = :venue_id
              AND g.date >= :from_date
              AND g.status = 'open'
        """),
        {"group_id": recurring_group_id, "venue_id": venue_id, "from_date": from_date}
    ).mappings().all()

    safe_to_delete = []
    additional_skips = []
    for r in candidate_rows:
        if r["in_flight_slots"] > 0 or r["charged_txns"] > 0:
            additional_skips.append(r["date"])
        else:
            safe_to_delete.append(r["id"])

    deleted_count = 0
    for gig_id in safe_to_delete:
        # Optional tables — commit each separately so failure doesn't block core deletes.
        # Audit fix (May 2026 part 10c): also clean notification_sent_log so if
        # a recurring child's id is later reused (post-VACUUM, e.g.), stale
        # notification suppression doesn't bleed into the new gig.
        for _sql, _p in [
            ("DELETE FROM gig_email_log WHERE gig_id = :gid", {"gid": gig_id}),
            ("DELETE FROM public_activity WHERE gig_id = :gid", {"gid": gig_id}),
            ("DELETE FROM flyers WHERE gig_id = :gid AND is_template = 0", {"gid": gig_id}),
            ("DELETE FROM notification_sent_log WHERE gig_id = :gid", {"gid": gig_id}),
        ]:
            try:
                db.execute(text(_sql), _p)
                db.commit()
            except Exception as _de:
                logger.warning(f"delete_recurring_gigs optional skip ({_sql[:40]}): {_de}")
                db.rollback()
        # Core deletes — must succeed
        try:
            db.execute(text("DELETE FROM payment_cancellations WHERE transaction_id IN (SELECT id FROM transactions WHERE gig_id = :gid)"), {"gid": gig_id})
        except Exception: db.rollback()
        db.execute(text("DELETE FROM transactions WHERE gig_id = :gid"), {"gid": gig_id})
        # Audit fix (May 2026 part 5): unlink signed PDF files on disk before
        # dropping the gig_contracts rows. Previously the DB rows vanished but
        # the actual PDF files persisted under app/static/uploads/contracts/signed/
        # forever — disk-leak grew unbounded and old PDFs stayed world-readable.
        # NEVER touch pdf_file_path here — that's the venue template PDF
        # shared across many gigs.
        try:
            import os as _os
            _pdf_rows = db.execute(
                text("SELECT signed_pdf_path FROM gig_contracts WHERE gig_id = :gid"),
                {"gid": gig_id}
            ).mappings().all()
            for _gc in _pdf_rows:
                _pdf = _gc.get("signed_pdf_path")
                if _pdf:
                    _abs = _pdf.lstrip("/")
                    if _os.path.isfile(_abs):
                        try:
                            _os.remove(_abs)
                        except OSError:
                            pass
        except Exception as _pe:
            logger.warning(f"delete_recurring_gigs: signed-PDF unlink failed for gig {gig_id}: {_pe}")
        db.execute(text("DELETE FROM gig_contracts WHERE gig_id = :gid"), {"gid": gig_id})
        db.execute(text("DELETE FROM notifications WHERE gig_id = :gid"), {"gid": gig_id})
        db.execute(text("DELETE FROM gig_messages WHERE gig_id = :gid"), {"gid": gig_id})
        db.execute(text("DELETE FROM gig_waitlist WHERE gig_id = :gid"), {"gid": gig_id})
        try: db.execute(text("DELETE FROM waitlist_offered WHERE gig_id = :gid"), {"gid": gig_id})
        except Exception: pass
        # Read before the delete -- `artists.avg_rating` is a cache over
        # `artist_reviews`, and once the rows go there is nothing left to ask
        # whose average changed. See services/review_rating.py.
        from backend.services.review_rating import recompute_artists as _recompute_artists
        try:
            _rated_artists = [r[0] for r in db.execute(
                text("SELECT DISTINCT artist_id FROM artist_reviews WHERE gig_id = :gid"),
                {"gid": gig_id}).fetchall()]
        except Exception:
            _rated_artists = []
        db.execute(text("DELETE FROM artist_reviews WHERE gig_id = :gid"), {"gid": gig_id})
        db.execute(text("DELETE FROM gig_slots WHERE gig_id = :gid"), {"gid": gig_id})
        db.execute(text("DELETE FROM gigs WHERE id = :gid"), {"gid": gig_id})
        db.commit()
        _recompute_artists(db, _rated_artists)
        deleted_count += 1
    
    # Find booked gigs that were skipped (not deleted) — includes both the
    # legacy status != 'open' case AND the new "parent open but slots booked
    # / charged txns" case (audit fix May 2026 part 10).
    skipped_gigs = db.execute(
        text("""
            SELECT date FROM gigs
            WHERE recurring_group_id = :group_id
              AND venue_id = :venue_id
              AND date >= :from_date
              AND status != 'open'
            ORDER BY date ASC
        """),
        {"group_id": recurring_group_id, "venue_id": venue_id, "from_date": from_date}
    ).fetchall()
    skipped_dates = sorted({row[0] for row in skipped_gigs} | set(additional_skips))

    db.commit()

    return {"ok": True, "deleted": deleted_count, "skipped_dates": skipped_dates}

# MY GIGS - CRITICAL FIX FOR ARTIST INDEPENDENCE
@router.get("/api/my/gigs")
def my_gigs(
    request: Request,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    # CRITICAL FIX: Get artist_id from query params
    artist_id = request.query_params.get('artist_id')
    
    if not artist_id:
        # Fallback to first artist (but this shouldn't happen with proper frontend)
        artist = db.execute(
            text("SELECT id FROM artists WHERE user_id = :uid LIMIT 1"),
            {"uid": user.id}
        ).mappings().first()

        if not artist:
            return []
        artist_id = artist["id"]
    else:
        # v97: Check BOTH direct ownership AND entity_users access
        artist = db.execute(
            text("""
                SELECT a.id FROM artists a
                WHERE a.id = :aid 
                AND (
                    a.user_id = :uid
                    OR EXISTS (
                        SELECT 1 FROM entity_users eu 
                        WHERE eu.entity_type = 'artist' 
                        AND eu.entity_id = a.id 
                        AND eu.user_id = :uid
                    )
                )
            """),
            {"aid": int(artist_id), "uid": user.id}
        ).mappings().first()
        
        if not artist:
            raise HTTPException(403, "Not your artist")
        artist_id = int(artist_id)

    rows = db.execute(
        text("""
            SELECT DISTINCT
                g.id, g.venue_id, g.date, g.start_time, g.end_time,
                g.status, g.artist_id, g.title, g.pay, g.notes,
                -- The ladder lives on the GIG. Without these four the gig
                -- row reads as flat, `_enrich_pay_summary` builds no
                -- `_ladder_src`, and a slot with no rung of its own cannot
                -- inherit one -- so a laddered night was quoted at the flat
                -- pay on the artist's own gig list. Same fault as 2026-11-15,
                -- found 2026-12-07 from gig_pay's runtime warning.
                g.pay_solo, g.pay_duo, g.pay_trio, g.pay_full_band,
                g.artist_type, g.band_formats, g.styles, g.repertoire,
                g.recurring_group_id, g.is_recurring,
                COALESCE(g.is_multi_slot, 0) as is_multi_slot,
                v.venue_name,
                v.address_line_1,
                v.address_line_2,
                v.city,
                v.state,
                v.postal_code
            FROM gigs g
            JOIN venues v ON v.id = g.venue_id
            LEFT JOIN gig_slots gs ON gs.gig_id = g.id AND gs.artist_id = :aid
            WHERE g.artist_id = :aid
               OR g.contract_hold_artist_id = :aid
               OR (gs.artist_id = :aid AND gs.status IN ('booked', 'pending_contract', 'pending_venue_approval', 'awaiting_venue_contract'))
            ORDER BY g.date ASC
        """),
        {"aid": artist_id}
    ).mappings().all()

    # Enrich with slots so frontend can find artist's slot.
    # Perf fix (Jun 2026): batch all slots in ONE query instead of issuing
    # one SELECT per gig. At 20 gigs in My Gigs view this drops 20 round
    # trips to 1; at 100 concurrent users on calendar load that's a 2000x
    # query reduction. Mirrors the same pattern used by list_venue_gigs.
    gig_ids = [row["id"] for row in rows]
    slots_by_gig = {gid: [] for gid in gig_ids}
    if gig_ids:
        slot_rows = db.execute(
            text("""
                SELECT gs.gig_id, gs.id as slot_id, gs.slot_number, gs.start_time, gs.end_time,
                       gs.pay, gs.status, gs.artist_id, gs.booked_lineup, gs.pay_solo, gs.pay_duo, gs.pay_trio, gs.pay_full_band,
                       gs.artist_type, gs.band_formats, gs.styles, gs.repertoire,
                       gs.deal_type, gs.door_pct, gs.guarantee_cents, COALESCE(gs.apply_override,0) as apply_override, gs.requires_equipment,
                       a.name as artist_name
                FROM gig_slots gs
                LEFT JOIN artists a ON gs.artist_id = a.id
                WHERE gs.gig_id IN :gids
                ORDER BY gs.gig_id ASC, gs.slot_number ASC
            """).bindparams(bindparam("gids", expanding=True)),
            {"gids": gig_ids}
        ).mappings().all()
        for s in slot_rows:
            slots_by_gig.setdefault(s["gig_id"], []).append(dict(s))

    result = []
    for row in rows:
        gig = dict(row)
        gig["slots"] = _enrich_pay_summary(slots_by_gig.get(gig["id"], []),
                                           gig_row=gig)
        _enrich_pay_summary(gig)
        result.append(gig)
    return result

# ==========================================
# GIG SLOTS ENDPOINTS (Multi-slot Events)
# ==========================================

@router.get("/api/gigs/{gig_id}/slots/public")
@limiter.limit("60/minute")
def get_gig_slots_public(gig_id: int, request: Request,
                         user=Depends(get_optional_user), db=Depends(get_db)):
    """Public slot list — used by anonymous calendar pages
    (artist-profile, venue-profile, public-gigs) to render per-slot
    hover breakdowns. REDACTS internal financial fields that the
    authenticated endpoint exposes to venues/artists:
      - pay, guarantee_cents, door_pct, door_receipts_cents,
        settled_pay_cents, settled_at are excluded.
    Anonymous viewers should never see actual cash receipts from a
    venue's door.
    """
    # 2026-11-23: and never a venue that has not gone live. The venue
    # lists were gated and this was not, so a direct gig id still
    # returned a hidden venue's per-slot breakdown.
    # 2026-11-23: `user_id` passed, because a hidden venue now has
    # viewers who are allowed in -- its own approved roster at a
    # hand-booking venue (the owner's *"1 yes"*). The date shows on
    # their calendar and this is what the modal behind it reads, so a
    # bare 404 here would leave every bubble with a dead breakdown.
    # Anonymous callers are unaffected: with no user the gate answers
    # exactly as it did before.
    from backend.services.gig_visibility import block_gig_if_venue_hidden
    block_gig_if_venue_hidden(db, gig_id,
                              user_id=(getattr(user, "id", None)
                                       if user else None))
    # 2026-11-20 draft sweep: anonymous. Per-slot times and pay for a gig nobody should know of.
    from backend.services.gig_visibility import block_if_draft
    block_if_draft(db, gig_id, audience="artist")
    try:
        slots = db.execute(
            text("""
                SELECT gs.id, gs.gig_id, gs.slot_number, gs.start_time, gs.end_time,
                       gs.artist_id, gs.status,
                       gs.artist_type, gs.band_formats, gs.styles, gs.repertoire,
                       gs.booked_lineup, gs.pay_solo, gs.pay_duo, gs.pay_trio, gs.pay_full_band,
                       gs.deal_type, gs.requires_equipment,
                           a.name as artist_name,
                       -- 2026-10-05: enough to render a booked slot as a link
                       -- to the artist. Public pages had the name but nothing
                       -- to link to, so a venue's upcoming gigs listed who was
                       -- playing as plain text.
                       (SELECT vu.slug FROM vanity_urls vu
                         WHERE vu.entity_type = 'artist'
                           AND vu.entity_id = a.id) as artist_slug,
                       -- Their profile picture, else their first photo --
                       -- the same order the artist's own profile hero uses.
                       COALESCE(
                         (SELECT am.file_path FROM artist_media am
                           WHERE am.artist_id = a.id AND am.media_type = 'profile'
                             AND am.file_path IS NOT NULL
                           ORDER BY am.display_order, am.id LIMIT 1),
                         (SELECT am.file_path FROM artist_media am
                           WHERE am.artist_id = a.id AND am.media_type = 'picture'
                             AND am.file_path IS NOT NULL
                           ORDER BY am.display_order, am.id LIMIT 1)
                       ) as artist_image
                FROM gig_slots gs
                LEFT JOIN artists a ON gs.artist_id = a.id AND a.deleted_at IS NULL
                WHERE gs.gig_id = :gig_id
                ORDER BY gs.slot_number ASC
            """),
            {"gig_id": gig_id}
        ).mappings().all()
        return [dict(s) for s in slots]
    except Exception as e:
        logger.error(f"Failed to load public slots: {e}", exc_info=True)
        raise HTTPException(500, "Failed to load slots")

# GET SLOTS FOR A GIG
@router.get("/api/gigs/{gig_id}/slots")
def get_gig_slots(gig_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Get all slots for a multi-slot gig"""
    try:
        slots = db.execute(
            text("""
                SELECT gs.id, gs.gig_id, gs.slot_number, gs.start_time, gs.end_time,
                       gs.pay, gs.artist_id, gs.status,
                       gs.artist_type, gs.band_formats, gs.styles, gs.repertoire,
                       gs.booked_lineup, gs.pay_solo, gs.pay_duo, gs.pay_trio, gs.pay_full_band,
                       gs.deal_type, gs.door_pct, gs.guarantee_cents, COALESCE(gs.apply_override,0) as apply_override, gs.requires_equipment,
                       gs.door_receipts_cents, gs.settled_pay_cents, gs.settled_at,
                       a.name as artist_name
                FROM gig_slots gs
                LEFT JOIN artists a ON gs.artist_id = a.id
                WHERE gs.gig_id = :gig_id
                ORDER BY gs.slot_number ASC
            """),
            {"gig_id": gig_id}
        ).mappings().all()
        # This endpoint selects only slots, so the gig's rungs are fetched
        # on purpose rather than added to the SELECT above: a slot with no
        # rung of its own is priced against the GIG's ladder, the same
        # all-or-nothing rule as `gig_pay.ladder_for`. Without it this
        # endpoint quoted the flat pay for a laddered night while
        # `list_gigs` quoted the range for the very same slot.
        from backend.services import gig_pay as _gp_slots
        _gig_ladder = db.execute(
            text(f"SELECT {_gp_slots.LADDER_SELECT} FROM gigs WHERE id = :gid"),
            {"gid": gig_id}
        ).mappings().first()
        return _enrich_pay_summary(
            [dict(s) for s in slots],
            gig_row=dict(_gig_ladder) if _gig_ladder else None)
    except Exception as e:
        logger.error(f"Failed to load slots. Please try again.: {e}", exc_info=True)
        raise HTTPException(500, f"Failed to load slots. Please try again.: {str(e)}")

# BOOK A SPECIFIC SLOT (ARTIST)
@router.post("/api/gigs/{gig_id}/slots/{slot_id}/book")
def book_slot(
    gig_id: int,
    slot_id: int,
    request: Request,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    """Book a specific slot within a multi-slot gig"""
    from backend.services.venue_suspension import block_gig_if_suspended
    block_gig_if_suspended(db, gig_id, audience="artist")
    # 2026-11-20: and refuse a gig the venue has not published.
    # Beside the suspension gate deliberately -- these two answer the
    # same question (may this artist commit to this gig at all?) and
    # keeping them adjacent is what stops the next one being added to
    # only some of the doors.
    from backend.services.gig_visibility import block_if_draft
    block_if_draft(db, gig_id, audience="artist")
    # 2026-11-20 (Phase 1): and refuse it outright at a venue that books
    # its own line-up. There the artist marks availability instead, and
    # the venue picks -- so a direct booking would hand them a night they
    # never chose.
    from backend.services.booking_mode import block_direct_booking
    block_direct_booking(db, gig_id)
    # 2026-11-23: and not at a venue that has not gone live. The owner,
    # asked whether a stale link should still be able to book one:
    # *"2 no shouldnt happen."* AFTER `block_direct_booking`, so a
    # hand-booking venue's own roster -- the only artists who can
    # legitimately see a hidden venue's dates -- get that gate's answer
    # in the venue's terms rather than a bare 404.
    from backend.services.gig_visibility import block_booking_if_venue_hidden
    block_booking_if_venue_hidden(db, gig_id)
    artist_id = request.query_params.get('artist_id')
    
    if not artist_id:
        artist = db.execute(
            text("SELECT id FROM artists WHERE user_id = :uid LIMIT 1"),
            {"uid": user.id}
        ).mappings().first()
        if not artist:
            raise HTTPException(403, "No artist profile found")
        artist_id = artist["id"]
    else:
        # Verify ownership + exclude tombstoned (Jul 2026, same as book_gig).
        artist = db.execute(
            text("""
                SELECT a.id FROM artists a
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
            {"aid": int(artist_id), "uid": user.id}
        ).mappings().first()
        if not artist:
            raise HTTPException(403, "Artist does not belong to you or has been deleted")
        artist_id = int(artist_id)

    # Load slot
    slot = db.execute(
        text("SELECT * FROM gig_slots WHERE id = :sid AND gig_id = :gid"),
        {"sid": slot_id, "gid": gig_id}
    ).mappings().first()

    if not slot:
        raise HTTPException(404, "Slot not found")

    # Artist type + lineup match gate — slot-aware version so a multi-
    # slot gig with per-slot lineup overrides enforces what THIS slot
    # requires, not the gig umbrella. Hard 400 on mismatch. See
    # _check_artist_matches_gig docstring for the rules.
    _gig_for_check = db.execute(
        text("SELECT artist_type, band_formats FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    if _gig_for_check:
        _check_artist_matches_gig(db, dict(_gig_for_check), artist_id, slot_id=slot_id)

    # Allow re-booking a slot the artist already has pending approval on
    if slot["status"] == "pending_venue_approval" and slot.get("artist_id") == artist_id:
        pass  # Artist re-submitting their own pending slot — allow through
    elif slot["status"] != "open":
        raise HTTPException(403, "Slot is not open")

    # Load parent gig for venue info. The pay ladder and band_formats come
    # along because the booking resolves which rung applies (2026-11-15) —
    # without them `has_ladder` reads False and every gig books flat.
    gig = db.execute(
        text("""SELECT id, venue_id, date, status, hold_status, pay,
                       band_formats, artist_type,
                       pay_solo, pay_duo, pay_trio, pay_full_band
                  FROM gigs WHERE id = :gid"""),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")

    # Held-gig guard (Jun 2026): a gig with hold_status='active' or
    # 'exhausted' is privately offered to an ordered list of artists.
    # Bookings must flow through the Hold pipeline (respond_to_hold_offer)
    # to consume the waitlist row + advance rotation. Hitting book_slot
    # directly would book the slot but leave the hold state inconsistent
    # — the offered artist's email link would still appear valid, the
    # rotation wouldn't advance, and venue notifications would miss
    # the hold-specific email template. Block it.
    if gig.get("hold_status") in ("active", "exhausted"):
        raise HTTPException(403,
            "This gig is currently held — bookings must come through your "
            "Pending Offers banner (or the email offer link). Open this gig "
            "from your calendar to see the Pending Offer panel.")

    # FIX (May 21 2026): hard-block on time-overlap with another booking.
    _enforce_no_artist_time_overlap(db, artist_id, gig_id, gig["venue_id"],
                                    gig.get("date"), slot.get("start_time"), slot.get("end_time"))

    # ── Waitlist lock — same rule as single-slot booking ────────────────────
    slot_active_offer = db.execute(
        text("""
            SELECT artist_id FROM gig_waitlist
            WHERE gig_id = :gid
              AND offer_sent = 1
              AND (offer_declined = 0 OR offer_declined IS NULL)
              AND (offer_expires_at IS NULL OR offer_expires_at > datetime('now'))
            ORDER BY id ASC LIMIT 1
        """),
        {"gid": gig_id}
    ).mappings().first()

    if not slot_active_offer:
        slot_active_offer = db.execute(
            text("""SELECT artist_id FROM waitlist_offered
                     WHERE gig_id = :gid AND offer_expires_at > datetime('now')
                     ORDER BY id ASC LIMIT 1"""),
            {"gid": gig_id}
        ).mappings().first()

    if slot_active_offer and slot_active_offer["artist_id"] != artist_id:
        raise HTTPException(403, "WAITLIST_LOCKED: This gig has an active waitlist offer to another artist. Please wait for their response before booking.")

    # Check preferred approval — bypass if valid blast token OR gig is blast-open
    slot_blast_token = request.query_params.get('blast_token') or ''
    slot_gig_token_row = db.execute(
        text("SELECT radius_blast_token FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    slot_token_valid = (
        (
            slot_blast_token
            and slot_gig_token_row
            and slot_gig_token_row["radius_blast_token"]
            and tokens_match(slot_blast_token, slot_gig_token_row["radius_blast_token"])
        )
        or (slot_gig_token_row and slot_gig_token_row["radius_blast_token"] is not None)
    )
    # Ban check — always blocks, even on blast. One gate; see venue_bans.
    from backend.services.venue_bans import block_if_banned as _block_banned
    _block_banned(db, gig["venue_id"], artist_id)

    if not slot_token_valid:
        pref = db.execute(
            text("SELECT status FROM preferred_artists WHERE venue_id = :vid AND artist_id = :aid"),
            {"vid": gig["venue_id"], "aid": artist_id}
        ).mappings().first()
        if not pref or pref["status"] not in ("approved",):
            # FIX (May 2026): bypass preferred-status check if the venue has
            # blast_all_enabled=1 for an open-gig blast whose window has been
            # reached. Without this, non-preferred artists who got the "any
            # artist can book" email would hit a confusing 403 here.
            if _open_blast_bypass_active(db, gig["venue_id"], gig_id):
                logger.info(f"[BOOK_SLOT] open-blast-all bypass — artist {artist_id} booking slot on gig {gig_id}")
                pref = {"status": "blast"}
            else:
                raise HTTPException(403, "Artist is not approved for this venue")
    else:
        logger.info(f"[BOOK_SLOT] blast bypass — artist {artist_id} booking open blast slot on gig {gig_id}")
        pref = db.execute(
            text("SELECT status, frequency_days_override FROM preferred_artists WHERE venue_id = :vid AND artist_id = :aid"),
            {"vid": gig["venue_id"], "aid": artist_id}
        ).mappings().first() or {"status": "blast", "frequency_days_override": None}

    # Check if venue requires W9
    venue_tax = db.execute(
        text("SELECT require_w9 FROM venue_tax_settings WHERE venue_id = :vid"),
        {"vid": gig["venue_id"]}
    ).first()
    if venue_tax and venue_tax[0]:
        # TZ FIX: venue-local year (see W-9 fix in book_slot above).
        from backend.utils import get_venue_timezone
        current_year = datetime.now(get_venue_timezone(db, gig["venue_id"])).year
        w9 = db.execute(
            text("SELECT tax_year FROM w9_forms WHERE entity_type = 'artist' AND entity_id = :aid ORDER BY tax_year DESC LIMIT 1"),
            {"aid": artist_id}
        ).first()
        if not w9 or w9[0] < current_year:
            raise HTTPException(403, "W9_REQUIRED: This venue requires an up-to-date W-9 on file before booking.")

    # Check artist hasn't already booked another slot in this gig.
    # FIX (May 2026 audit #8): widen status filter beyond 'booked' to include
    # in-transit states. Previously an artist with a 'pending_venue_approval' /
    # 'pending_contract' / 'awaiting_venue_contract' slot could request a
    # second slot on the same gig. On approval, _create_booking_transaction's
    # existing-payout guard would silently refuse the second insert, leaving
    # a slot marked booked without an artist_payout child → fee imbalance.
    # Allow re-booking the SAME slot the artist is already pending on (the
    # caller's slot_id), since book_slot supports re-submitting that case.
    existing_slot = db.execute(
        text("""SELECT id FROM gig_slots
                WHERE gig_id = :gid AND artist_id = :aid AND id != :sid
                  AND status IN ('booked','pending_venue_approval','pending_contract','awaiting_venue_contract')"""),
        {"gid": gig_id, "aid": artist_id, "sid": slot_id}
    ).mappings().first()
    if existing_slot:
        raise HTTPException(403, "You already have a slot booked or pending on this gig. Each artist can only hold one slot per event.")

    # (2026-10-05) Artist-level blackout check removed here too — see the note
    # in _run_prebooking_checks. The member-availability warning covers it
    # without refusing a line-up that could still play.

    # ── Frequency check (FIX 2026-05-22 audit): venue's policy on how many
    # days between performances by the same artist. Was previously enforced
    # in book_gig + book_with_contract via _run_prebooking_checks, but the
    # multi-slot path here skipped it entirely — `pref.frequency_days_override`
    # was fetched at line ~3590 and then never used. So a venue saying "1 gig
    # per artist every 30 days" was a polite suggestion to multi-slot artists.
    # Same waiver rules as _run_prebooking_checks: blast-token or in-blast-window
    # bypasses the limit (blast = "venue is desperate to fill this gig").
    _freq_blast_waives = slot_token_valid
    # `gig_date_str` was referenced here (and three times below) but never
    # defined in this function — a NameError, not a logic slip.
    #
    # It crashed every booking that reached it. Python short-circuits
    # `not _freq_blast_waives and gig_date_str`, so the name was only
    # evaluated when there was NO valid blast token — which is the ordinary
    # path: an artist clicking "Book this slot" on the calendar rather than
    # arriving from a blast email. Blast-link bookings skipped the frequency
    # check entirely and so never touched it, which is why this survived.
    # Every other booking returned 500 Internal Server Error.
    #
    # `gig` is SELECTed at the top of this function and carries `date`.
    # Derived the same way as everywhere else in this file. 2026-10-26.
    gig_date_str = str(gig["date"])[:10] if gig and gig["date"] else ""
    if not _freq_blast_waives and gig_date_str:
        try:
            from datetime import date as _dc, datetime as _dt
            from backend.utils import get_venue_timezone as _gvt
            _today = _dt.now(_gvt(db, gig["venue_id"])).date()
            _gig_d = _dc.fromisoformat(str(gig_date_str)[:10])
            _days = (_gig_d - _today).days
            if _days >= 0:
                # Jul 2026 fix: also gate on waive_frequency — the multi-slot
                # book_slot path was silently waiving frequency inside any
                # enabled window regardless of the venue's waive-toggle. Now
                # matches the single-slot book_gig behavior.
                _brows = db.execute(text("""SELECT time_value, time_unit FROM venue_email_notifications
                                            WHERE venue_id=:vid AND notification_key IN ('open_gig_36h','open_gig_1w')
                                              AND enabled=1 AND COALESCE(waive_frequency, 1) = 1"""),
                                    {"vid": gig["venue_id"]}).mappings().all()
                for _br in _brows:
                    _tv, _tu = _br["time_value"], _br["time_unit"]
                    _w = _tv/24 if _tu == "hours" else (_tv if _tu == "days" else _tv*7)
                    if _days <= _w:
                        _freq_blast_waives = True
                        break
        except Exception:
            pass
    # Venue-set frequency-exempt waiver — mirrors book_gig at line 2447.
    # Without this, the multi-slot path silently 403'd exempt artists even
    # though the venue had explicitly waived the policy for them.
    if not _freq_blast_waives:
        _exempt_row2 = db.execute(text("SELECT COALESCE(frequency_exempt,0) as fx FROM gigs WHERE id=:gid"),
                                   {"gid": gig_id}).mappings().first()
        if _exempt_row2 and _exempt_row2.get("fx"):
            _freq_blast_waives = True
    if not _freq_blast_waives and gig_date_str:
        freq = db.execute(text("""SELECT COALESCE(pa.frequency_days_override, v.artist_frequency_days) as freq_days
                                  FROM preferred_artists pa JOIN venues v ON v.id=pa.venue_id
                                  WHERE pa.venue_id=:vid AND pa.artist_id=:aid"""),
                          {"vid": gig["venue_id"], "aid": artist_id}).mappings().first()
        if not freq:
            # No preferred_artists row — fall back to venue default.
            _vf = db.execute(text("SELECT artist_frequency_days FROM venues WHERE id=:vid"),
                             {"vid": gig["venue_id"]}).mappings().first()
            freq = {"freq_days": (_vf or {}).get("artist_frequency_days")}
        if (freq and (freq["freq_days"] or 0) > 0
                and not _booking_mode.frequency_waived(db, gig["venue_id"])):
            # A HAND-BOOKED VENUE CHOSE THIS NIGHT ITSELF, so the limit
            # has nothing left to protect against (2026-12-02). Named
            # once in `booking_mode.frequency_waived`; see it for why
            # the MODE is the right scope and why a rotation hold at an
            # artist-books venue deliberately keeps its limit.
            # Jul 2026 refactor: dropped `g.artist_id=:aid OR` leg — slot-
            # only covers both shapes post-backfill.
            # 2026-08-08 audit fix (same class as #5-7): see gigs.py:2275
            # comment. Outer g.status filter dropped partial multi-slot
            # gigs from the freq check.
            close = db.execute(text("""SELECT g.date FROM gigs g
                                       JOIN gig_slots gs ON gs.gig_id=g.id AND gs.artist_id=:aid
                                       WHERE g.venue_id=:vid AND g.id!=:gid
                                         AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                                       ORDER BY ABS(JULIANDAY(g.date)-JULIANDAY(:d)) LIMIT 1"""),
                              {"vid": gig["venue_id"], "aid": artist_id, "gid": gig_id, "d": gig_date_str}).mappings().first()
            if close:
                from datetime import datetime as _dt2
                d1 = _dt2.strptime(str(gig_date_str)[:10], "%Y-%m-%d")
                d2 = _dt2.strptime(str(close["date"])[:10], "%Y-%m-%d")
                apart = abs((d1 - d2).days)
                if apart <= freq["freq_days"]:
                    needed = freq["freq_days"] + 1 - apart
                    dir_msg = f"You have a gig {'before' if d2 > d1 else 'after'} this one on {d2.strftime('%b %d, %Y')}."
                    raise HTTPException(403,
                        f"This venue requires more than {freq['freq_days']} days between performances. "
                        f"{dir_msg} Gigs must be at least {needed} more day{'s' if needed != 1 else ''} apart.")

    # Audit fix (May 2026): Stripe Connect onboarding gate (same as book_gig).
    # Test Mode removed (Jul 1 2026): hard-blocks unconditionally.
    try:
        _eps = db.execute(
            text("""SELECT COALESCE(stripe_connect_onboarding_complete, 0) as ok
                    FROM entity_payment_settings
                    WHERE entity_type = 'artist' AND entity_id = :aid"""),
            {"aid": artist_id}
        ).mappings().first()
        if not _eps or not int(_eps["ok"] or 0):
            raise HTTPException(
                402,
                "STRIPE_ONBOARDING_INCOMPLETE: Connect your payout account in your artist Payments tab before booking."
            )
    except HTTPException:
        raise
    except Exception:
        pass

    # Per-lineup pay (2026-11-15). Resolve the booked lineup and write its
    # rung into slot.pay BEFORE the preferred-artist override below, so the
    # override still MAXes on top of the right base rather than on top of
    # the flat figure. On a flat gig this is a no-op and `_booked_lineup`
    # stays None, which is every gig from before the ladder existed.
    #
    # The artist names the lineup; the menu they were offered is the
    # intersection of what the gig prices and what the artist declares, so
    # a solo-only act cannot claim the full-band fee. A flexible act still
    # can, which is what the contract term and the venue's post-show
    # /relineup correction are for.
    from backend.services import gig_pay as _gp
    try:
        _booked_lineup, _rung = _gp.resolve_for_booking(
            db, gig, artist_id, slot_row=dict(slot),
            requested=request.query_params.get("lineup"))
    except _gp.LineupError as _le:
        raise HTTPException(400, _le.detail)
    if _booked_lineup:
        db.execute(
            text("UPDATE gig_slots SET pay = :pay WHERE id = :sid"),
            {"pay": _rung / 100.0, "sid": slot_id}
        )
        slot = dict(slot)
        slot["pay"] = _rung / 100.0

    # Apply pay override. Rule (Jun 2026):
    #   - Flat: bump slot.pay to override if higher (always).
    #   - Door: bump guarantee + mirror into pay ONLY when
    #           slot.apply_override = 1 (venue's per-slot opt-in).
    slot_pay_override = db.execute(
        text("""
            SELECT pa.pay_dollars_override, pa.pay_cents_override
            FROM preferred_artists pa
            WHERE pa.venue_id = :vid AND pa.artist_id = :aid
              AND pa.status = 'approved'
        """),
        {"vid": gig["venue_id"], "aid": artist_id}
    ).mappings().first()

    _slot_deal_type = (slot.get("deal_type") or "").lower() if isinstance(slot, dict) or hasattr(slot, "get") else ""
    _slot_apply_override = int((slot.get("apply_override") if hasattr(slot, "get") else 0) or 0)
    if slot_pay_override and slot_pay_override["pay_dollars_override"] is not None:
        override_pay = float(slot_pay_override["pay_dollars_override"]) + float(slot_pay_override["pay_cents_override"] or 0) / 100
        if _slot_deal_type == "door" and _slot_apply_override == 1:
            cur_gua_dollars = float(slot.get("guarantee_cents") or 0) / 100.0
            if override_pay > cur_gua_dollars:
                db.execute(
                    text("UPDATE gig_slots SET guarantee_cents = :gc, pay = :pay WHERE id = :sid"),
                    {"gc": int(round(override_pay * 100)), "pay": override_pay, "sid": slot_id}
                )
        elif _slot_deal_type != "door":
            slot_pay = float(slot.get("pay") or 0)
            if override_pay > slot_pay:
                db.execute(
                    text("UPDATE gig_slots SET pay = :pay WHERE id = :sid"),
                    {"pay": override_pay, "sid": slot_id}
                )

    # Same-day booking: only require approval for non-preferred (radius) artists.
    # Jul 21 2026: also skip when the venue owner has opted out of the
    # `venue_booking_approval_request` preference — same reasoning as the
    # gig-level book path above.
    _is_preferred_slot = pref and pref.get("status") == "approved"
    _ensure_approval_columns(db)
    # 2026-09-16: gate broadened from "same-day only" to "any non-preferred
    # booking" when the venue's approval toggle is on. Same-day timing
    # data is no longer part of the decision — preferred status +
    # venue policy is the whole story. Nothing auto-approves: the request
    # sits pending until the venue acts or the gig starts. The scheduler's
    # only involvement is 3d/2d/1d reminder emails to the venue.
    if (not _is_preferred_slot
            and _venue_requires_non_preferred_approval(db, gig.get("venue_id"))):
        # Audit fix (May 2026 part 5): atomic claim guard — without
        # `AND status='open'` two concurrent same-day book_slot requests
        # would both pass and both UPDATE. Rowcount check raises SLOT_TAKEN.
        _claim_ss = db.execute(
            text("UPDATE gig_slots SET artist_id = :aid, status = 'pending_venue_approval', approval_requested_at = :now "
                 "WHERE id = :sid AND status = 'open'"),
            {"aid": artist_id, "sid": slot_id, "now": _utcnow_naive().isoformat()}
        )
        if (_claim_ss.rowcount or 0) == 0:
            raise HTTPException(409, "SLOT_TAKEN: Another booking just claimed this slot. Please refresh.")
        # For single-slot gigs: update parent gig status so calendar bubble shows correctly.
        # For multi-slot: leave gig.status='open' so other slots stay bookable.
        _other_open = db.execute(
            text("SELECT COUNT(*) FROM gig_slots WHERE gig_id=:gid AND id!=:sid AND status='open'"),
            {"gid": gig_id, "sid": slot_id}
        ).scalar()
        if not _other_open:
            # No other open slots — safe to mark whole gig pending
            db.execute(
                text("UPDATE gigs SET artist_id = :aid, status = 'pending_venue_approval', approval_requested_at = :now WHERE id = :gid"),
                {"aid": artist_id, "gid": gig_id, "now": _utcnow_naive().isoformat()}
            )
        # else: gig stays 'open', other slots remain bookable
        gig_details_approval = db.execute(
            text("""
                SELECT g.id, g.date, g.title, g.start_time, g.end_time, g.pay,
                       g.venue_id, v.venue_name, v.user_id as venue_user_id,
                       a.name as artist_name, a.user_id as artist_user_id
                FROM gigs g
                JOIN venues v ON g.venue_id = v.id
                JOIN artists a ON a.id = :aid
                WHERE g.id = :gid
            """),
            {"gid": gig_id, "aid": artist_id}
        ).mappings().first()
        if gig_details_approval:
            slot_info_str = f"Slot {slot['slot_number']}: {format_time_12hr(slot['start_time'])} – {format_time_12hr(slot['end_time'])}"
            try:
                send_approval_request_emails(db, dict(gig_details_approval), artist_id,
                                             slot_info=slot_info_str)
            except Exception as e:
                logger.error(f"[BOOK_SLOT] approval request email error: {e}")
        db.commit()  # Commit after email func so approval_token flush is included
        if gig_details_approval:
            try:
                # EVERY user on the venue -- see book_gig above.
                notify_venue_team(
                    db,
                    gig['venue_id'],
                    "booking_approval_request",
                    "⏳ Booking Approval Needed",
                    f"{gig_details_approval['artist_name']} is requesting approval to book this slot.",
                    gig_id=gig_id,
                    artist_id=artist_id
                )
                db.commit()
            except Exception as e:
                logger.error(f"[BOOK_SLOT] approval notification error: {e}")
        return {"ok": True, "pending_approval": True}

    # Book the slot — atomic claim guarded by status='open' (or this artist's
    # own pending_venue_approval row, since book_slot supports re-submitting
    # a pending slot — see line ~2971). Audit fix (May 2026): the prior UPDATE
    # had no status guard, so two artists hitting "Book this slot" within the
    # same few ms could both pass the prior SELECT-status check and both
    # write — last write wins, first artist already had a confirmation email
    # and transaction row pointing at a slot reassigned to someone else.
    # 2026-11-15: booked_lineup rides along inside the atomic claim rather
    # than a follow-up UPDATE. It is what the contract states and what the
    # pay was derived from, so it must land if and only if the claim wins —
    # a separate write could stamp a lineup onto a slot the artist lost.
    _claim = db.execute(
        text("""UPDATE gig_slots
                SET artist_id = :aid, status = 'booked',
                    booked_lineup = COALESCE(:lineup, booked_lineup)
                WHERE id = :sid AND (
                    status = 'open'
                    OR (status = 'pending_venue_approval' AND artist_id = :aid)
                )"""),
        {"aid": artist_id, "sid": slot_id, "lineup": _booked_lineup}
    )
    if (_claim.rowcount or 0) == 0:
        raise HTTPException(409, "SLOT_TAKEN: This slot was just booked by someone else. Please refresh and try a different slot.")

    # FIX (May 2026 audit #4): clear last_cancelled_artist_id when a new booking
    # lands. book_gig already does this at line ~1586. Without it, a multi-slot
    # gig that previously had an artist cancel keeps that artist's id pinned —
    # any future cancellation that triggers a blast on this gig will silently
    # filter the original canceller out of the recipient list forever.
    db.execute(
        text("UPDATE gigs SET last_cancelled_artist_id = NULL WHERE id = :gid"),
        {"gid": gig_id}
    )

    # Remove artist from waitlist for this gig — they booked a slot, no longer waiting
    try:
        db.execute(text("DELETE FROM gig_waitlist WHERE gig_id = :gid AND artist_id = :aid"),
                   {"gid": gig_id, "aid": artist_id})
        db.execute(text("DELETE FROM waitlist_offered WHERE gig_id = :gid AND artist_id = :aid"),
                   {"gid": gig_id, "aid": artist_id})
        # Clear the in-app "Waitlist Spot Available" Activity Center notification
        # so the artist's feed doesn't keep showing a stale invitation after they book.
        from backend.routes.waitlist import _clear_waitlist_offer_notification as _cwon
        _cwon(db, gig_id, artist_id)
    except Exception as _wlr:
        logger.warning(f"[BOOK_SLOT] waitlist remove on book error: {_wlr}")

    # Clear radius_blast_token — gig no longer needs blasting once a slot is booked
    db.execute(text("UPDATE gigs SET radius_blast_token = NULL WHERE id = :gid"),
               {"gid": gig_id})

    # Check if ALL slots are now booked → update parent gig status
    open_slots = db.execute(
        text("SELECT COUNT(*) FROM gig_slots WHERE gig_id = :gid AND status = 'open'"),
        {"gid": gig_id}
    ).scalar()
    
    if open_slots == 0:
        db.execute(
            text("UPDATE gigs SET status = 'booked', radius_blast_token = NULL WHERE id = :gid"),
            {"gid": gig_id}
        )

    # Create notifications
    gig_details = db.execute(
        text("""
            SELECT g.date, g.title, g.artist_type, g.band_formats, g.styles, g.repertoire, v.venue_name, v.user_id as venue_user_id,
                   a.name as artist_name, a.user_id as artist_user_id
            FROM gigs g
            JOIN venues v ON g.venue_id = v.id
            JOIN artists a ON a.id = :aid
            WHERE g.id = :gid
        """),
        {"gid": gig_id, "aid": artist_id}
    ).mappings().first()

    if gig_details:
        # FIX (May 2026 audit #6): use notify_gig_booked which fans out to ALL
        # entity users on multi-user artist/venue accounts. The previous raw
        # INSERTs only notified the primary artist_user_id and venue_user_id,
        # so secondary users got booking emails but no in-app notification.
        # book_gig already uses this helper (line ~1623); book_slot now matches.
        try:
            # Pass slot's start_time so the notification message includes the
            # right time (slot may differ from the gig's overall start).
            _gd = dict(gig_details)
            _gd["start_time"] = slot.get("start_time") or _gd.get("start_time")
            notify_gig_booked(db, _gd, gig_id, gig["venue_id"], artist_id)
        except Exception as _ne:
            logger.error(f"BookSlot notify_gig_booked error: {_ne}")

    db.commit()
    
    # Send booking emails via unified function — pass slot_id so only this slot is emailed
    try:
        send_booking_emails(db, gig_id, slot_id=slot_id)
    except Exception as e:
        logger.error(f"BookSlot email error: {e}")
    
    # Create transaction record for payment tracking. See [BOOK_GIG][TXN_MISSING]
    # comment above — same swallow-and-log pattern. The slot is already booked,
    # confirmation email already sent, so re-raising would surprise the artist.
    # Loud ERROR log with full context lets admin spot + fix via Payments console.
    try:
        slot_pay_txn = db.execute(
            text("SELECT pay FROM gig_slots WHERE id = :sid"), {"sid": slot_id}
        ).mappings().first()
        _create_booking_transaction(
            db, gig_id, gig["venue_id"], artist_id,
            slot_pay_txn["pay"] if slot_pay_txn else 0, gig.get("date"), slot_id=slot_id
        )
        db.commit()
    except Exception as e:
        logger.error(
            f"[BOOK_SLOT][TXN_MISSING] _create_booking_transaction FAILED — "
            f"gig_id={gig_id} venue_id={gig['venue_id']} artist_id={artist_id} "
            f"slot_id={slot_id} pay={(slot_pay_txn or {}).get('pay') if 'slot_pay_txn' in dir() else '?'} "
            f"date={gig.get('date')}. Booking + email already landed; admin must "
            f"create the missing transaction row manually. Error: {e}",
            exc_info=True,
        )
    
    return {"ok": True, "all_booked": open_slots == 0}


# SAME-DAY BOOKING APPROVAL / DENIAL
# Audit fix (May 2026 part 5): the @router.get decorator here used to
# bind to `_styled_page` (next function below) because of the blank line
# — the GET email-link approval endpoint was completely broken, every
# venue-approval click from email returned 422. The GET is now declared
# alongside the POST decorator on the real `approve_booking` handler
# further down the file.

def _styled_page(icon: str, color: str, title: str, body: str,
                 cta_href: str = "/app/venue-create-gigs.html",
                 cta_label: str = "View Calendar") -> str:
    """The landing page an emailed venue link renders.

    `cta_href`/`cta_label` default to the calendar, so every pre-existing
    call is unchanged. They exist because a refusal should point at the
    thing that resolves it -- a suspended venue sent to its calendar can
    only read the same no again.
    """
    return f'''<html>
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} — GigsFill</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ background: linear-gradient(135deg, #0f1419 0%, #1a1f2e 100%); min-height: 100vh;
         font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
         display: flex; align-items: center; justify-content: center; padding: 20px; }}
  .card {{ background: linear-gradient(135deg, #1a1f2e, #0f1419); border: 2px solid {color}66;
           border-radius: 16px; padding: 48px 40px; max-width: 420px; width: 100%;
           text-align: center; box-shadow: 0 8px 32px {color}26; }}
  .icon {{ font-size: 3rem; margin-bottom: 20px; }}
  h2 {{ color: {color}; font-size: 1.6rem; font-weight: 700; margin-bottom: 12px; }}
  p {{ color: #9ca3af; font-size: 1rem; line-height: 1.6; margin-bottom: 28px; }}
  a {{ display: inline-block; background: linear-gradient(135deg, #7c6bff, #06b6d4);
       color: #fff; text-decoration: none; padding: 12px 28px; border-radius: 8px;
       font-weight: 600; font-size: 0.95rem; }}
  .logo {{ color: #7c6bff; font-size: 1.1rem; font-weight: 700; margin-bottom: 32px; }}
</style></head>
<body><div class="card">
  <div class="logo">🎵 GigsFill</div>
  <div class="icon">{icon}</div>
  <h2>{title}</h2>
  <p>{body}</p>
  <a href="{cta_href}">{cta_label}</a>
</div></body></html>'''


@router.get("/api/gigs/{gig_id}/approve-booking")
@router.post("/api/gigs/{gig_id}/approve-booking")
def approve_booking(gig_id: int, request: Request, db=Depends(get_db), user=Depends(get_optional_user)):
    """Venue approves a pending_venue_approval booking. Accessible via email link (token) or logged-in venue user."""
    token = request.query_params.get('token')
    artist_id = request.query_params.get('artist_id')
    if not artist_id:
        raise HTTPException(400, "artist_id required")
    artist_id = int(artist_id)

    # Suspension check first, ahead of the GET confirmation page: a venue
    # that cannot approve should never be shown the form. Answers in the
    # shape the caller arrived in -- an emailed link (`token`) lands on the
    # same styled page every other outcome of this endpoint uses, pointed
    # at the Payments tab rather than the calendar, because the calendar
    # can only tell them no again. The in-app POST gets the JSON refusal
    # its caller reads out of `detail`.
    from backend.services.venue_suspension import (suspension_reason,
                                                   venue_of_gig)
    _sus_vid = venue_of_gig(db, gig_id)
    _sus = suspension_reason(db, _sus_vid)
    if _sus:
        _sus_body = (
            f"We could not collect payment from you ({_h_esc(_sus)}), so this "
            f"venue is suspended and cannot approve new bookings yet. "
            f"<strong>Nothing has been booked and nothing has been "
            f"cancelled</strong> — this artist is still waiting on an answer, "
            f"and your existing gigs are untouched. Add a working payment "
            f"method and approving works again straight away, along with "
            f"paying any artist still owed."
        )
        if token:
            from fastapi.responses import HTMLResponse
            return HTMLResponse(_styled_page(
                '🚫', '#ef4444', 'Venue Suspended', _sus_body,
                # `?tab=` is this app's convention for a deep link into a
                # tab (artist page, 11-17), and the venue page was taught it
                # the same day as this. `#payments` would have been a dead
                # fragment. venue_id is carried through because the page
                # requires it and logs an error without it.
                cta_href=(f"/app/venue-create-gigs.html"
                          f"?venue_id={int(_sus_vid)}&tab=payments"),
                cta_label="Go to Payments"), status_code=403)
        raise HTTPException(
            403,
            f"Your venue is suspended ({_sus}), so you cannot approve a "
            f"booking until it is resolved. Nothing has been booked and "
            f"nothing has been cancelled. Add a working payment method in "
            f"your Payments tab and everything is restored automatically — "
            f"including paying any artist still owed.")

    # Prefetch defense (Jul 1 2026): Gmail/Outlook/Slack link prefetchers
    # auto-GET URLs in incoming mail. A one-click GET-that-mutates would
    # approve the booking (and auto-execute a contract) before the venue
    # ever clicked. If this is a GET with an email token, render a
    # confirmation page whose form POST fires the actual approval.
    # Deny-booking has the same shape at line 5448.
    if request.method == "GET" and token:
        from fastapi.responses import HTMLResponse
        _t = _h_esc(token)
        _aid = int(artist_id)
        _gid = int(gig_id)
        html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>Approve booking · GigsFill</title>
<style>
  body {{ font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;
         background:#0f1419; margin:0; padding:40px 20px; color:#e4e7eb; }}
  .card {{ max-width:480px; margin:60px auto; background:#1a1f2e;
         border:1px solid #2d3548; border-radius:12px; padding:32px 36px;
         text-align:center; }}
  h1 {{ font-size:1.5rem; margin:0 0 12px;
       background:linear-gradient(135deg,#7c6bff,#06b6d4);
       background-clip:text; -webkit-background-clip:text;
       -webkit-text-fill-color:transparent; }}
  p {{ color:#9ca3af; line-height:1.55; }}
  .btn {{ display:inline-block; padding:12px 28px; border:none;
        border-radius:6px; font-size:0.95rem; font-weight:600;
        cursor:pointer; text-decoration:none; margin:6px 4px; }}
  .btn-approve {{ background:#22c55e; color:#fff; }}
  .btn-back {{ background:#374151; color:#fff; }}
</style></head><body>
<div class="card">
  <div style="font-size:2.6rem;margin-bottom:8px;">✅</div>
  <h1>Approve this booking?</h1>
  <p>Clicking <strong>Approve</strong> will confirm the artist's request,
  book the slot, and email them the decision.</p>
  <form method="POST" action="/api/gigs/{_gid}/approve-booking?token={_t}&amp;artist_id={_aid}"
        style="margin-top:18px;">
    <button class="btn btn-approve" type="submit">Yes, approve</button>
    <a class="btn btn-back" href="/app/venue-create-gigs.html">Cancel</a>
  </form>
</div></body></html>"""
        return HTMLResponse(content=html)

    _ensure_approval_columns(db)

    gig = db.execute(
        text("SELECT id, venue_id, status, date, start_time, end_time, pay, title, artist_id, approval_token FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")

    # (The suspension gate runs at the top of this function, ahead of the
    # GET confirmation page. DENYING stays open throughout -- a suspended
    # venue has to be able to clear its pending queue rather than leave
    # artists waiting on an answer it cannot give.)

    # Verify token OR logged-in venue user
    if token:
        # Audit fix (May 2026 part 5): look up by per-(gig, artist) token in
        # pending_approval_tokens FIRST. The legacy single-column gigs.approval_token
        # remains as a fallback so links emailed before this deploy still work.
        # Jul 2026 audit (B-C2): also enforce expires_at so a replayable
        # token can't sit valid forever. NULL expires_at = pre-migration
        # row, treat as valid.
        _per_artist = None
        try:
            _per_artist = db.execute(
                text("SELECT artist_id, expires_at FROM pending_approval_tokens WHERE token = :tok AND gig_id = :gid"),
                {"tok": token, "gid": gig_id}
            ).mappings().first()
        except Exception:
            _per_artist = None
        _token_matches_per_artist = False
        if _per_artist and int(_per_artist["artist_id"]) == artist_id:
            _exp = _per_artist.get("expires_at")
            if _exp:
                try:
                    from datetime import datetime as _dt
                    _exp_naive = str(_exp).split(".")[0].split("+")[0].replace("T", " ").strip()
                    _exp_dt = _dt.strptime(_exp_naive, "%Y-%m-%d %H:%M:%S")
                    if _exp_dt >= _dt.utcnow():
                        _token_matches_per_artist = True
                except Exception:
                    _token_matches_per_artist = True  # unparseable → treat as legacy
            else:
                _token_matches_per_artist = True
        _token_matches_legacy = tokens_match(token, gig["approval_token"])
        if not (_token_matches_per_artist or _token_matches_legacy):
            # Token is gone — check if already actioned (already approved or denied)
            from fastapi.responses import HTMLResponse
            slot_booked = db.execute(
                text("SELECT id FROM gig_slots WHERE gig_id = :gid AND artist_id = :aid AND status = 'booked'"),
                {"gid": gig_id, "aid": artist_id}
            ).first()
            if slot_booked or gig["status"] == "booked":
                return HTMLResponse(_styled_page('✅', '#22c55e', 'Already Approved', 'This booking was already approved. The artist has been notified.'))
            return HTMLResponse(_styled_page('⏱️', '#d97706', 'Link Expired', 'This approval link has already been used or expired. Please manage bookings from your calendar.'))
    else:
        if not user:
            raise HTTPException(403, "Authentication required")
        # Audit fix (May 2026 part 2): use check_venue_access so entity_users
        # (bookers / managers) can approve from the in-UI path. The old
        # owner-only `venues.user_id = :uid` lookup blocked them with 403.
        from backend.utils import check_venue_access
        check_venue_access(db, gig["venue_id"], user.id)

    # Check gig itself is pending OR a slot for this artist is pending
    slot = db.execute(
        text("SELECT id, slot_number, start_time, end_time, pay FROM gig_slots WHERE gig_id = :gid AND artist_id = :aid AND status = 'pending_venue_approval'"),
        {"gid": gig_id, "aid": artist_id}
    ).mappings().first()

    # Audit fix (May 2026 part 10 → finalized in part 10b): when the
    # contract-required venue approves a same-day non-preferred booking,
    # auto-execute a digital contract record using BOTH the artist's
    # "Book Now" click (recorded as artist_signature) AND the venue's
    # "Approve" click (recorded as venue_signature). Both parties
    # affirmatively agreed via discrete UI actions; the contract row
    # captures both signatures with timestamps + IPs for legal audit trail.
    # Without this, the same-day path silently skipped the venue's
    # `require_for_booking=1` setting — bookings happened that were
    # contractually unenforceable.
    _venue_requires_contract_now = False
    try:
        _vc_check = db.execute(text("""
            SELECT vc.id, vc.contract_type, vc.contract_body
            FROM venue_contracts vc
            WHERE vc.venue_id = :vid AND vc.is_active = 1 AND vc.require_for_booking = 1
            LIMIT 1
        """), {"vid": gig["venue_id"]}).mappings().first()
        _pref_check = db.execute(
            text("SELECT status FROM preferred_artists WHERE venue_id=:vid AND artist_id=:aid"),
            {"vid": gig["venue_id"], "aid": artist_id}
        ).first()
        if _vc_check and not (_pref_check and _pref_check[0] == "approved"):
            _venue_requires_contract_now = True
            # Create the auto-executed contract record. Both signatures are
            # the user's IPs at the moment of their respective clicks; the
            # body notes that this was a same-day-approval flow.
            try:
                _client_ip = request.client.host if request.client else "unknown"
                _fwd = request.headers.get("x-forwarded-for", "")
                if _fwd:
                    _client_ip = _fwd.split(",")[0].strip()
                _existing_contract = db.execute(text(
                    "SELECT 1 FROM gig_contracts WHERE gig_id=:gid AND artist_id=:aid"
                ), {"gid": gig_id, "aid": artist_id}).first()
                if not _existing_contract:
                    _now_iso = _utcnow_naive().isoformat() + 'Z'
                    _body = (_vc_check.get("contract_body") or
                             "Auto-executed via same-day approval flow.")
                    db.execute(text("""
                        INSERT INTO gig_contracts
                            (gig_id, venue_contract_id, venue_id, artist_id, contract_type,
                             rendered_body, filled_fields, status,
                             artist_signature_name, artist_signature_date, artist_signature_ip,
                             venue_signature_name, venue_signature_date, venue_signature_ip,
                             created_at)
                        VALUES (:gid, :vcid, :vid, :aid, 'digital',
                                :body, '{}', 'fully_signed',
                                :asig, :asig_date, :asig_ip,
                                :vsig, :vsig_date, :vsig_ip,
                                CURRENT_TIMESTAMP)
                    """), {
                        "gid": gig_id, "vcid": _vc_check["id"],
                        "vid": gig["venue_id"], "aid": artist_id,
                        "body": _body,
                        "asig": "Implied by 'Book Now' click (same-day approval flow)",
                        "asig_date": _now_iso, "asig_ip": _client_ip,
                        "vsig": "Implied by 'Approve' click (same-day approval flow)",
                        "vsig_date": _now_iso, "vsig_ip": _client_ip,
                    })
                    db.commit()
                    logger.info(
                        f"[CONTRACT_AUTOEXEC] Same-day approval auto-executed digital "
                        f"contract for gig {gig_id} artist {artist_id} venue {gig['venue_id']}."
                    )
            except Exception as _ce:
                logger.warning(f"Auto-contract create on same-day approval failed for gig {gig_id}: {_ce}")
    except Exception:
        pass

    if slot:
        # Audit YELLOW fix (Jul 1 2026): approvals can fire hours after the
        # artist's original "Book" click. In the gap the artist may have
        # booked a conflicting gig elsewhere — re-run the cross-venue
        # time-overlap check at approval time. If it raises, the pending
        # slot stays pending (venue can deny it explicitly).
        try:
            _enforce_no_artist_time_overlap(
                db, artist_id, gig_id, gig["venue_id"],
                str(gig["date"])[:10],
                slot.get("start_time"), slot.get("end_time")
            )
        except HTTPException as _overlap_exc:
            # Surface the overlap message so the venue sees WHY the
            # approval was blocked. Slot stays pending.
            _detail = getattr(_overlap_exc, "detail", None) or "Artist booked elsewhere in this time window."
            raise HTTPException(_overlap_exc.status_code, _detail)

        # Audit fix (May 2026): atomic-claim guard. The previous unconditional
        # UPDATE meant a double-clicked email link or a refresh would re-fire
        # the entire post-block — venue + artist got duplicate booking emails
        # and notifications. Conditional UPDATE + rowcount check ensures the
        # second request finds rowcount=0 and returns idempotently.
        _claim = db.execute(
            text("UPDATE gig_slots SET status = 'booked' "
                 "WHERE id = :sid AND status = 'pending_venue_approval'"),
            {"sid": slot["id"]}
        )
        if (_claim.rowcount or 0) == 0:
            # Already approved by an earlier in-flight request.
            db.commit()
            return {"ok": True, "already_approved": True}
        # Audit YELLOW fix (Jul 1 2026): clear last_cancelled_artist_id
        # so the cancelled artist isn't permanently excluded from future
        # cancellation blasts on this gig. book_slot at line 5039 does
        # the same at booking commit time; approve was missed.
        db.execute(
            text("UPDATE gigs SET last_cancelled_artist_id = NULL WHERE id = :gid"),
            {"gid": gig_id}
        )
        # Clear token (also conditional so a token-replay race is a no-op).
        # Audit fix (May 2026 part 5): also delete this artist's row from
        # pending_approval_tokens so the email link can't be reused.
        db.execute(
            text("UPDATE gigs SET approval_token = NULL "
                 "WHERE id = :gid AND approval_token IS NOT NULL"),
            {"gid": gig_id}
        )
        try:
            db.execute(
                text("DELETE FROM pending_approval_tokens WHERE gig_id = :gid AND artist_id = :aid"),
                {"gid": gig_id, "aid": artist_id}
            )
        except Exception as _ptcleanup_err:
            # Audit fix (Jun 2026): was silently swallowed. If the row
            # stays, the approval link can be replayed. Log loudly so
            # the failure surfaces in journalctl instead of vanishing.
            logger.warning(
                f"[APPROVE] pending_approval_tokens cleanup failed for "
                f"gig={gig_id} artist={artist_id}: {_ptcleanup_err} — "
                f"approval link MAY be replayable until cleanup succeeds"
            )
        # Check if all slots booked → mark gig booked; otherwise reset to 'open'
        # (parent gig was set to pending_venue_approval during slot booking — must reset it)
        open_slots = db.execute(
            text("SELECT COUNT(*) FROM gig_slots WHERE gig_id = :gid AND status = 'open'"),
            {"gid": gig_id}
        ).scalar()
        if open_slots == 0:
            db.execute(text("UPDATE gigs SET status = 'booked' WHERE id = :gid"), {"gid": gig_id})
        else:
            # Slots still open — reset parent gig to 'open' so other artists can book them
            db.execute(text("UPDATE gigs SET status = 'open', artist_id = NULL WHERE id = :gid"), {"gid": gig_id})
        db.commit()
        # Create transaction
        effective_pay = float(slot.get("pay") or gig.get("pay") or 0)
        _create_booking_transaction(db, gig_id, gig["venue_id"], artist_id, effective_pay, gig["date"], slot_id=slot["id"])
        # Remove booking artist from waitlist; clean all if gig fully booked
        try:
            from sqlalchemy import text as _t3
            db.execute(_t3("DELETE FROM gig_waitlist WHERE gig_id = :gid AND artist_id = :aid"), {"gid": gig_id, "aid": artist_id})
            db.commit()
        except Exception as _we2:
            logger.warning(f"[BOOK_SLOT] waitlist cleanup error: {_we2}")
        db.commit()
        slot_info_str = f"Slot {slot['slot_number']}: {format_time_12hr(slot['start_time'])} – {format_time_12hr(slot['end_time'])}"
    elif gig["status"] == "pending_venue_approval" and gig["artist_id"] == artist_id:
        # Backstop branch: gig flagged pending_venue_approval but no matching
        # gig_slots row (e.g., legacy bookings made under the pre-2026-05-08 fix
        # where book_gig only stamped the gigs row). Promote the open slot too
        # so transactions get the right slot_id and downstream cancel paths
        # that match by gig_slots.artist_id can find the booking.
        # Audit fix (May 2026): conditional gigs UPDATE so a token-replay race
        # short-circuits before re-firing emails/notifications.
        _gig_claim = db.execute(
            text("""UPDATE gigs SET status = 'booked', approval_token = NULL
                    WHERE id = :gid AND status = 'pending_venue_approval'"""),
            {"gid": gig_id}
        )
        if (_gig_claim.rowcount or 0) == 0:
            db.commit()
            return {"ok": True, "already_approved": True}
        _backstop_open_slot = db.execute(
            text("SELECT id FROM gig_slots WHERE gig_id = :gid AND status = 'open' ORDER BY slot_number ASC LIMIT 1"),
            {"gid": gig_id}
        ).mappings().first()
        if _backstop_open_slot:
            # 2026-11-15: this backstop promotes an OPEN slot straight to
            # booked, so it is the one artist-assigning claim that never ran
            # the booking-time lineup resolution. Resolve what we can: with
            # one valid lineup it records it, and on a genuine ambiguity
            # there is nobody to ask at venue-approval time, so leave it
            # NULL and say so loudly rather than guess a fee. Flat gigs —
            # which is what reaches this legacy repair path in practice —
            # return (None, None) and behave exactly as before.
            from backend.services import gig_pay as _gp_bs
            _bs_lineup, _bs_rung = None, None
            try:
                _bs_lineup, _bs_rung = _gp_bs.resolve_for_booking(
                    db, gig, artist_id)
            except _gp_bs.LineupError as _bs_err:
                logger.warning(
                    f"[APPROVE] gig {gig_id} backstop slot promotion could not "
                    f"resolve a lineup for artist {artist_id} ({_bs_err.detail}) "
                    f"— slot booked with the gig's base pay and no lineup term "
                    f"on its contract. The venue can fix this with Correct "
                    f"Lineup on the slot row (relineup_slot), until the "
                    f"payout sweep charges the card."
                )
            db.execute(
                text("""UPDATE gig_slots
                        SET artist_id = :aid, status = 'booked',
                            approval_requested_at = NULL,
                            booked_lineup = COALESCE(:lineup, booked_lineup),
                            pay = COALESCE(:rung, pay)
                        WHERE id = :sid AND status = 'open'"""),
                {"aid": artist_id, "sid": _backstop_open_slot["id"],
                 "lineup": _bs_lineup,
                 "rung": (_bs_rung / 100.0) if _bs_lineup else None}
            )
        db.commit()
        _create_booking_transaction(
            db, gig_id, gig["venue_id"], artist_id, gig.get("pay"), gig["date"],
            slot_id=(_backstop_open_slot["id"] if _backstop_open_slot else None)
        )
        db.commit()
        slot_info_str = ""
    else:
        return {"ok": False, "message": "No pending approval found for this artist"}

    # Fetch names for emails
    # 2026-08-24: added g.id + g.notes so send_approval_decision_emails'
    # enrichment guard (`if approved and gig_id:`) actually fires and
    # populates venue_address_link, capacity, arrival, tabs, stage, etc.
    # Without g.id the guard was False, leaving all placeholders unreplaced.
    names = db.execute(
        text("""
            SELECT g.id, g.date, g.start_time, g.end_time, g.pay, g.title, g.notes,
                   g.venue_id, v.venue_name, a.name as artist_name
            FROM gigs g JOIN venues v ON g.venue_id=v.id JOIN artists a ON a.id=:aid
            WHERE g.id=:gid
        """),
        {"gid": gig_id, "aid": artist_id}
    ).mappings().first()
    if names:
        try:
            send_approval_decision_emails(db, dict(names), artist_id, approved=True, slot_info=slot_info_str)
            notify_gig_booked(db, dict(names), gig_id, gig["venue_id"], artist_id)
            # Send the standard booking confirmation email to BOTH artist
            # and venue. Audit YELLOW fix (Jul 1 2026): thread the just-
            # approved slot's id through so send_booking_emails only fires
            # for THIS slot on multi-slot gigs — otherwise every previously-
            # booked slot on the same gig re-emails on each approval.
            try:
                # Audit fix (Jul 1 2026 regression sweep): the `dir()` idiom
                # for detecting the backstop-path variable was fragile —
                # a nested refactor would break it silently. locals() gives
                # a definite answer inside the function scope.
                _bs = locals().get("_backstop_open_slot")
                _approved_slot_id = slot["id"] if slot else (_bs["id"] if _bs else None)
                # 2026-08-24: skip artist recipient — the artist just
                # received the enriched artist_booking_approved email
                # (via send_approval_decision_emails a few lines above)
                # which now carries the full venue+gig detail bag. Venue
                # still gets venue_gig_booked so they have a permanent
                # inbox record of the confirmed booking.
                send_booking_emails(db, gig_id, slot_id=_approved_slot_id, skip_artist=True)
            except Exception as _be:
                logger.error(f"[APPROVE_BOOKING] send_booking_emails error: {_be}")
        except Exception as e:
            logger.error(f"[APPROVE_BOOKING] email error: {e}")

    from fastapi.responses import HTMLResponse
    if token:
        return HTMLResponse('<html>\n<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">\n<title>Booking Approved — GigsFill</title>\n<style>\n  * { box-sizing: border-box; margin: 0; padding: 0; }\n  body { background: linear-gradient(135deg, #0f1419 0%, #1a1f2e 100%); min-height: 100vh;\n         font-family: -apple-system, BlinkMacSystemFont, \'Segoe UI\', sans-serif;\n         display: flex; align-items: center; justify-content: center; padding: 20px; }\n  .card { background: linear-gradient(135deg, #1a1f2e, #0f1419); border: 2px solid rgba(34,197,94,0.4);\n           border-radius: 16px; padding: 48px 40px; max-width: 420px; width: 100%;\n           text-align: center; box-shadow: 0 8px 32px rgba(34,197,94,0.15); }\n  .icon { font-size: 3rem; margin-bottom: 20px; }\n  h2 { color: #22c55e; font-size: 1.6rem; font-weight: 700; margin-bottom: 12px; }\n  p { color: #9ca3af; font-size: 1rem; line-height: 1.6; margin-bottom: 28px; }\n  a { display: inline-block; background: linear-gradient(135deg, #7c6bff, #06b6d4);\n       color: #fff; text-decoration: none; padding: 12px 28px; border-radius: 8px;\n       font-weight: 600; font-size: 0.95rem; transition: opacity 0.2s; }\n  a:hover { opacity: 0.85; }\n  .logo { color: #7c6bff; font-size: 1.1rem; font-weight: 700; margin-bottom: 32px; letter-spacing: 0.5px; }\n</style></head>\n<body><div class="card">\n  <div class="logo">🎵 GigsFill</div>\n  <div class="icon">✅</div>\n  <h2>Booking Approved!</h2>\n  <p>The artist has been notified and their booking is confirmed. You\'ll both receive a confirmation email shortly.</p>\n  <a href="/app/venue-create-gigs.html">View Calendar</a>\n</div></body></html>')
    return {"ok": True}


@router.get("/api/gigs/{gig_id}/deny-booking")
@router.post("/api/gigs/{gig_id}/deny-booking")
def deny_booking(gig_id: int, request: Request, db=Depends(get_db), user=Depends(get_optional_user)):
    """Venue denies a pending_venue_approval booking.

    Audit fix (May 2026 part 5): the GET path used to mutate state directly,
    which meant:
      • Corporate email-scanner pre-fetches accidentally denied bookings.
      • Forwarded URLs let a third party torpedo the booking using only the
        token in the URL.
    Token-based GET now renders an "Are you sure?" confirmation page that
    POSTs back to this same endpoint to actually deny. UI/auth path (no
    token) still works normally — they're already logged in, no scanner
    can spoof their session.
    """
    token = request.query_params.get('token')
    artist_id = request.query_params.get('artist_id')
    if not artist_id:
        raise HTTPException(400, "artist_id required")
    artist_id = int(artist_id)

    # GET + token → confirmation page (only POST mutates from email link).
    if request.method == "GET" and token:
        from fastapi.responses import HTMLResponse
        html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>Deny booking · GigsFill</title>
<style>
  body {{ font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;
         background:#0f1419; margin:0; padding:40px 20px; color:#e4e7eb; }}
  .card {{ max-width:480px; margin:60px auto; background:#1a1f2e;
         border:1px solid #2d3548; border-radius:12px; padding:32px 36px;
         text-align:center; }}
  h1 {{ font-size:1.5rem; margin:0 0 12px;
       background:linear-gradient(135deg,#7c6bff,#06b6d4);
       background-clip:text; -webkit-background-clip:text;
       -webkit-text-fill-color:transparent; }}
  p {{ color:#9ca3af; line-height:1.55; }}
  .btn {{ display:inline-block; padding:12px 28px; border:none;
        border-radius:6px; font-size:0.95rem; font-weight:600;
        cursor:pointer; text-decoration:none; margin:6px 4px; }}
  .btn-deny {{ background:#dc2626; color:#fff; }}
  .btn-back {{ background:#374151; color:#fff; }}
</style></head><body>
<div class="card">
  <div style="font-size:2.6rem;margin-bottom:8px;">⏸️</div>
  <h1>Deny this booking?</h1>
  <p>Clicking <strong>Deny</strong> will reject the artist's request, reopen
  the gig, and email them the decision.</p>
  <form method="POST" action="/api/gigs/{gig_id}/deny-booking?token={token}&artist_id={artist_id}"
        style="margin-top:18px;">
    <button class="btn btn-deny" type="submit">Yes, deny</button>
    <a class="btn btn-back" href="/app/venue-create-gigs.html">Cancel</a>
  </form>
</div></body></html>"""
        return HTMLResponse(content=html)

    _ensure_approval_columns(db)

    gig = db.execute(
        text("SELECT id, venue_id, status, date, start_time, end_time, pay, title, artist_id, approval_token FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")

    if token:
        # Audit fix (May 2026 part 5): prefer per-(gig, artist) token lookup,
        # fall back to legacy single-column token (for in-flight pre-deploy emails).
        # Jul 2026 audit (B-C2): enforce expires_at — same treatment as approve.
        _per_artist = None
        try:
            _per_artist = db.execute(
                text("SELECT artist_id, expires_at FROM pending_approval_tokens WHERE token = :tok AND gig_id = :gid"),
                {"tok": token, "gid": gig_id}
            ).mappings().first()
        except Exception:
            _per_artist = None
        _token_matches_per_artist = False
        if _per_artist and int(_per_artist["artist_id"]) == artist_id:
            _exp = _per_artist.get("expires_at")
            if _exp:
                try:
                    from datetime import datetime as _dt
                    _exp_naive = str(_exp).split(".")[0].split("+")[0].replace("T", " ").strip()
                    _exp_dt = _dt.strptime(_exp_naive, "%Y-%m-%d %H:%M:%S")
                    if _exp_dt >= _dt.utcnow():
                        _token_matches_per_artist = True
                except Exception:
                    _token_matches_per_artist = True
            else:
                _token_matches_per_artist = True
        _token_matches_legacy = tokens_match(token, gig["approval_token"])
        if not (_token_matches_per_artist or _token_matches_legacy):
            from fastapi.responses import HTMLResponse
            # Check if already denied (slot open, no artist) or approved (booked)
            slot_booked = db.execute(
                text("SELECT id FROM gig_slots WHERE gig_id = :gid AND artist_id = :aid AND status = 'booked'"),
                {"gid": gig_id, "aid": artist_id}
            ).first()
            if slot_booked or gig["status"] == "booked":
                return HTMLResponse(_styled_page('✅', '#22c55e', 'Already Approved', 'This booking was already approved. The artist has been notified.'))
            return HTMLResponse(_styled_page('❌', '#ef4444', 'Already Denied', 'This booking request was already denied. The artist has been notified.'))
    else:
        if not user:
            raise HTTPException(403, "Authentication required")
        # Audit fix (May 2026 part 2): use check_venue_access so entity_users
        # can deny from the in-UI path. Same fix as approve_booking above.
        from backend.utils import check_venue_access
        check_venue_access(db, gig["venue_id"], user.id)

    slot = db.execute(
        text("SELECT id, slot_number, start_time, end_time FROM gig_slots WHERE gig_id = :gid AND artist_id = :aid AND status = 'pending_venue_approval'"),
        {"gid": gig_id, "aid": artist_id}
    ).mappings().first()

    slot_info_str = ""
    if slot:
        # Audit fix (May 2026): atomic-claim guard so a double-clicked email
        # link or refresh doesn't fire two "denied" emails + double waitlist
        # ping. Conditional UPDATE returns rowcount=0 on the second attempt.
        _claim = db.execute(
            text("UPDATE gig_slots SET artist_id = NULL, booked_lineup = NULL, "
                 "status = 'open', approval_requested_at = NULL "
                 "WHERE id = :sid AND status = 'pending_venue_approval'"),
            {"sid": slot["id"]}
        )
        if (_claim.rowcount or 0) == 0:
            db.commit()
            return {"ok": True, "already_denied": True}
        db.execute(
            text("UPDATE gigs SET status = 'open', artist_id = NULL, approval_token = NULL, approval_requested_at = NULL "
                 "WHERE id = :gid"),
            {"gid": gig_id}
        )
        # Audit fix (May 2026 part 5): also drop the per-artist token row.
        try:
            db.execute(
                text("DELETE FROM pending_approval_tokens WHERE gig_id = :gid AND artist_id = :aid"),
                {"gid": gig_id, "aid": artist_id}
            )
        except Exception as _ptcleanup_err:
            # Audit fix (Jun 2026): was silently swallowed. If the row
            # stays, the approval link can be replayed. Log loudly so
            # the failure surfaces in journalctl instead of vanishing.
            logger.warning(
                f"[APPROVE] pending_approval_tokens cleanup failed for "
                f"gig={gig_id} artist={artist_id}: {_ptcleanup_err} — "
                f"approval link MAY be replayable until cleanup succeeds"
            )
        slot_info_str = f"Slot {slot['slot_number']}: {format_time_12hr(slot['start_time'])} – {format_time_12hr(slot['end_time'])}"
    elif gig["status"] == "pending_venue_approval" and gig["artist_id"] == artist_id:
        # Audit fix (May 2026): conditional UPDATE so a token-replay race
        # short-circuits the second pass.
        _gig_claim = db.execute(
            text("UPDATE gigs SET status = 'open', artist_id = NULL, approval_token = NULL, approval_requested_at = NULL "
                 "WHERE id = :gid AND status = 'pending_venue_approval'"),
            {"gid": gig_id}
        )
        if (_gig_claim.rowcount or 0) == 0:
            db.commit()
            return {"ok": True, "already_denied": True}
    else:
        return {"ok": False, "message": "No pending approval found for this artist"}

    db.commit()

    # Notify waitlist — gig is now open again, send sequential offer to next artist
    try:
        from backend.routes.waitlist import notify_waitlist, _has_active_waitlist
        db.expire_all()
        if _has_active_waitlist(db, gig_id):
            notify_waitlist(db, gig_id)
    except Exception as _wle:
        logger.error(f"[DENY_BOOKING] notify_waitlist error: {_wle}")

    names = db.execute(
        text("""
            SELECT g.date, g.start_time, g.end_time, g.pay, g.title,
                   g.venue_id, v.venue_name, a.name as artist_name
            FROM gigs g JOIN venues v ON g.venue_id=v.id JOIN artists a ON a.id=:aid
            WHERE g.id=:gid
        """),
        {"gid": gig_id, "aid": artist_id}
    ).mappings().first()
    if names:
        try:
            send_approval_decision_emails(db, dict(names), artist_id, approved=False, slot_info=slot_info_str)
        except Exception as e:
            logger.error(f"[DENY_BOOKING] email error: {e}")

    from fastapi.responses import HTMLResponse
    if token:
        return HTMLResponse('<html>\n<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">\n<title>Booking Denied — GigsFill</title>\n<style>\n  * { box-sizing: border-box; margin: 0; padding: 0; }\n  body { background: linear-gradient(135deg, #0f1419 0%, #1a1f2e 100%); min-height: 100vh;\n         font-family: -apple-system, BlinkMacSystemFont, \'Segoe UI\', sans-serif;\n         display: flex; align-items: center; justify-content: center; padding: 20px; }\n  .card { background: linear-gradient(135deg, #1a1f2e, #0f1419); border: 2px solid rgba(239,68,68,0.4);\n           border-radius: 16px; padding: 48px 40px; max-width: 420px; width: 100%;\n           text-align: center; box-shadow: 0 8px 32px rgba(239,68,68,0.15); }\n  .icon { font-size: 3rem; margin-bottom: 20px; }\n  h2 { color: #ef4444; font-size: 1.6rem; font-weight: 700; margin-bottom: 12px; }\n  p { color: #9ca3af; font-size: 1rem; line-height: 1.6; margin-bottom: 28px; }\n  a { display: inline-block; background: linear-gradient(135deg, #7c6bff, #06b6d4);\n       color: #fff; text-decoration: none; padding: 12px 28px; border-radius: 8px;\n       font-weight: 600; font-size: 0.95rem; transition: opacity 0.2s; }\n  a:hover { opacity: 0.85; }\n  .logo { color: #7c6bff; font-size: 1.1rem; font-weight: 700; margin-bottom: 32px; letter-spacing: 0.5px; }\n</style></head>\n<body><div class="card">\n  <div class="logo">🎵 GigsFill</div>\n  <div class="icon">❌</div>\n  <h2>Booking Denied</h2>\n  <p>The artist has been notified. The gig slot is now open again for other artists to book.</p>\n  <a href="/app/venue-create-gigs.html">View Calendar</a>\n</div></body></html>')
    return {"ok": True}


# CANCEL A SLOT BOOKING (ARTIST OR VENUE)
@router.delete("/api/gigs/{gig_id}/slots/{slot_id}/cancel")
def cancel_slot(
    gig_id: int,
    slot_id: int,
    data: dict,
    db=Depends(get_db),
    user=Depends(get_current_user)
):
    """Cancel a slot booking.

    Two modes:
      - default (remove_slot=False): reset the slot to 'open' so it can be rebooked.
      - remove_slot=True:           after cleanup + cancellation emails, DELETE the
        slot row from the gig and renumber the remaining slots so they stay
        contiguous (1, 2, 3, ...).

    Both modes run the same notification + email + flyer + transaction cleanup
    so the artist is properly notified either way.
    """
    cancelled_by = data.get("cancelled_by", "venue")
    cancellation_reason = data.get("cancellation_reason", "")
    remove_slot = bool(data.get("remove_slot", False))

    slot = db.execute(
        text("""
            SELECT gs.*, a.name as artist_name, a.user_id as artist_user_id
            FROM gig_slots gs
            LEFT JOIN artists a ON gs.artist_id = a.id
            WHERE gs.id = :sid AND gs.gig_id = :gid
        """),
        {"sid": slot_id, "gid": gig_id}
    ).mappings().first()

    if not slot:
        raise HTTPException(404, "Slot not found")

    gig = db.execute(
        text("""
            SELECT g.date, g.venue_id, v.venue_name, v.user_id as venue_user_id
            FROM gigs g JOIN venues v ON g.venue_id = v.id WHERE g.id = :gid
        """),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")

    # ── AUTHORIZATION ──
    # Caller must have access to either the venue or the slot's booked artist.
    # Mirrors cancel_gig's authz pattern (lines 1699-1718). Without this any
    # authenticated user can DELETE any slot booking, wipe transactions, fire
    # cancellation emails, and (with remove_slot=True) delete the slot row or
    # the entire gig.
    has_venue_access = db.execute(
        text("""
            SELECT 1 FROM venues v WHERE v.id = :vid AND (
                v.user_id = :uid
                OR EXISTS (SELECT 1 FROM entity_users eu WHERE eu.entity_type='venue' AND eu.entity_id=v.id AND eu.user_id=:uid)
            )
        """),
        {"vid": gig["venue_id"], "uid": user.id}
    ).first()
    has_artist_access = False
    if slot.get("artist_id"):
        has_artist_access = bool(db.execute(
            text("""
                SELECT 1 FROM artists a WHERE a.id = :aid AND (
                    a.user_id = :uid
                    OR EXISTS (SELECT 1 FROM entity_users eu WHERE eu.entity_type='artist' AND eu.entity_id=a.id AND eu.user_id=:uid)
                )
            """),
            {"aid": int(slot["artist_id"]), "uid": user.id}
        ).first())
    if not has_venue_access and not has_artist_access:
        raise HTTPException(403, "You don't have access to cancel this slot")

    # Force cancelled_by to match the caller's actual access. Without this a
    # venue user could mislabel a cancellation as artist-initiated (or vice
    # versa) and trigger the wrong email subject template + notification copy.
    if cancelled_by == "artist" and not has_artist_access:
        cancelled_by = "venue"
    elif cancelled_by == "venue" and not has_venue_access:
        cancelled_by = "artist"

    # Clean up transactions/contracts for this artist's slot.
    # Audit fix (May 2026 part 2): refuse if this artist's payout has
    # already moved money (paid / transferred / pending_transfer / etc.).
    # cleanup_gig_records would otherwise raw-DELETE the audit trail.
    # Caller must route through Admin → Payments refund/reverse first.
    if slot.get("artist_id"):
        from backend.services.gig_cleanup import assert_no_charged_transactions
        assert_no_charged_transactions(db, gig_id, int(slot["artist_id"]))
        # Audit fix (May 2026 part 7): mark in-flight gig_contracts rows as
        # 'cancelled' before cleanup_gig_records DELETEs them, so analytics
        # / contract-history queries can see what happened (history was
        # silently dropped without the explicit cancel-status transition).
        try:
            db.execute(
                text("""UPDATE gig_contracts SET status = 'cancelled'
                        WHERE gig_id = :gid AND artist_id = :aid
                          AND status IN ('pending','awaiting_venue_upload','artist_signed')"""),
                {"gid": gig_id, "aid": int(slot["artist_id"])}
            )
        except Exception:
            pass
        cleanup_gig_records(db, gig_id, int(slot["artist_id"]))

    # Reset slot to open — restore pay to gig's original listed pay (clear any override)
    db.execute(
        text("""UPDATE gig_slots
                SET artist_id = NULL, status = 'open', approval_requested_at = NULL,
                    booked_lineup = NULL,   -- released with the slot
                    pay = (SELECT g.pay FROM gigs g WHERE g.id = :gid)
                WHERE id = :sid"""),
        {"sid": slot_id, "gid": gig_id}
    )
    
    # Audit fix (Jul 2026 delete-audit): when the slot had no artist
    # (e.g. cancel-with-remove_slot on an already-open slot), the old
    # `slot.get("artist_id") or 0` fallback wrote `last_cancelled_
    # artist_id = 0` on the gig. The blast-cancellation code at
    # `fire_cancelled_gig_blast` reads that as a valid artist to exclude
    # (artist_id=0 doesn't exist so it just no-op'd, but the CASE-WHEN
    # branch on `artist_id = 0` matched no rows anyway). Now use NULL
    # so the CASE-WHEN is a real no-op and `last_cancelled_artist_id`
    # only records real artist cancellations.
    _cancel_aid = slot.get("artist_id")
    # 2026-08-24: no longer clearing radius_blast_token on slot-cancel.
    # A gig that was blasted stays "in the blast zone" — the whole
    # point of the blast is that this gig is open to non-preferred
    # artists. An artist booking + cancelling shouldn't undo the venue's
    # blast decision. fire_cancelled_gig_blast below will re-blast (or
    # skip if already covered by the window logic) but the underlying
    # blast context on the gig row survives.
    # Re-open parent gig if it was fully booked OR pending_contract/awaiting_venue_contract/pending_venue_approval
    db.execute(
        text("""UPDATE gigs SET status = 'open',
                    artist_id = CASE WHEN artist_id = :aid THEN NULL ELSE artist_id END,
                    contract_hold_artist_id = NULL, contract_hold_expires_at = NULL,
                    approval_token = NULL, approval_requested_at = NULL,
                    last_cancelled_artist_id = CASE WHEN :aid IS NOT NULL THEN :aid ELSE last_cancelled_artist_id END
                WHERE id = :gid AND status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')"""),
        {"gid": gig_id, "aid": _cancel_aid}
    )
    # For multi-slot gigs: gig.status stays 'open' so above WHERE won't match.
    # Clear contract_hold and artist_id for the cancelling artist. Blast
    # token intentionally preserved (see 2026-08-24 comment above).
    db.execute(
        text("""UPDATE gigs SET
                    contract_hold_artist_id = NULL, contract_hold_expires_at = NULL,
                    artist_id = CASE WHEN artist_id = :aid THEN NULL ELSE artist_id END
                WHERE id = :gid AND status = 'open'"""),
        {"gid": gig_id, "aid": _cancel_aid}
    )
    # Always record last_cancelled_artist_id so blast emails exclude the canceller
    if slot.get("artist_id"):
        _record_artist_cancellation(db, gig_id, slot["artist_id"], cancelled_by=cancelled_by)
    # Remove any stale waitlist_offered row for the cancelling artist
    # (they cannot be offered their own cancelled gig)
    if slot.get("artist_id"):
        db.execute(
            text("DELETE FROM waitlist_offered WHERE gig_id = :gid AND artist_id = :aid"),
            {"gid": gig_id, "aid": slot["artist_id"]}
        )
        db.execute(
            text("""UPDATE gig_waitlist SET offer_declined = 1
                        WHERE gig_id = :gid AND artist_id = :aid
                          -- 2026-11-20: NOT an availability row.
                          -- An act can hold both a booking and an
                          -- availability row on one gig, so this
                          -- was flagging "available" as "declined"
                          -- -- and the board, the blasts and the
                          -- reminders all filter `offer_declined`,
                          -- so the act vanished with no trace.
                          -- Wrong above all when the VENUE cancels
                          -- its own pick to choose someone else, a
                          -- plainly expected hand-booking move: the
                          -- act it just un-picked disappears from
                          -- the list it would re-pick from.
                          AND (source IS NULL OR source = 'cancellation')"""),
            {"gid": gig_id, "aid": slot["artist_id"]}
        )

    # Notifications via service
    if slot["artist_id"] and gig:
        slot_time = f"{format_time_12hr(slot['start_time'])} - {format_time_12hr(slot['end_time'])}"
        slot_info = f"Slot {slot['slot_number']} ({slot_time})"
        
        cancel_details = {
            "venue_name": gig["venue_name"],
            "artist_name": slot.get("artist_name", "Artist"),
            "date": gig["date"],  # notify uses raw date - format_email_date applied in send_cancellation_emails
            "artist_user_id": slot.get("artist_user_id"),
            "venue_user_id": gig.get("venue_user_id"),
        }
        notify_gig_cancelled(
            db, cancel_details, gig_id, gig["venue_id"], slot["artist_id"],
            cancelled_by=cancelled_by, cancellation_reason=cancellation_reason,
            slot_info=slot_info
        )

    db.commit()

    # FIX (May 2026): delete flyer ONLY if no bookings remain. Critical for
    # multi-slot gigs: cancelling one slot shouldn't wipe a flyer the venue
    # custom-designed with the other artists' info. When preserved, also
    # strip just this artist's logo from the canvas.
    _delete_flyer_if_no_bookings_remain(db, gig_id, cancelled_artist_id=slot.get("artist_id"))
    
    # Send cancellation emails
    logger.info(f"[CANCEL EMAIL] cancel_slot: slot_artist_id={slot.get('artist_id')}, gig_id={gig_id}")
    if slot["artist_id"] and gig:
        slot_time = f"{format_time_12hr(slot['start_time'])} - {format_time_12hr(slot['end_time'])}"
        email_details = {
            "id": gig_id,
            "artist_name": slot.get("artist_name", "Artist"),
            "venue_name": gig["venue_name"],
            "artist_id": slot["artist_id"],
            "venue_id": gig["venue_id"],
            "date": gig["date"],
            # Include slot times so send_cancellation_emails can compute the correct
            # waitlist offer deadline (defaults to midnight if omitted).
            "start_time": slot.get("start_time") or gig.get("start_time"),
            "end_time": slot.get("end_time") or gig.get("end_time"),
        }
        # Always send venue cancellation email — venue needs to know who cancelled.
        # The blast summary is separate and additional, not a replacement.
        send_cancellation_emails(db, email_details, cancellation_reason=cancellation_reason,
                                 skip_venue_email=False, cancelled_by=cancelled_by)
    else:
        logger.warning(f"[CANCEL EMAIL] skipped — slot artist_id={slot.get('artist_id')} gig={bool(gig)}")

    # Notify waitlisted artists synchronously so has_active_waitlist=1 before API returns.
    # Blast runs in background only if no waitlist.
    try:
        from backend.routes.waitlist import notify_waitlist, _has_active_waitlist
        db.expire_all()
        if _has_active_waitlist(db, gig_id):
            notify_waitlist(db, gig_id)
        else:
            _gid, _vid = gig_id, gig["venue_id"]
            import threading as _th
            def _blast():
                try:
                    from backend.db import SessionLocal as _SL
                    _db = _SL()
                    try: fire_cancelled_gig_blast(_db, _gid, _vid)
                    finally: _db.close()
                except Exception as _e:
                    logger.error(f"Slot cancel blast error: {_e}")
            _th.Thread(target=_blast, daemon=True).start()
    except Exception as e:
        logger.error(f"Slot cancel waitlist/blast error: {e}", exc_info=True)

    # remove_slot mode: after the cancel cleanup + emails have run, delete the
    # slot row entirely and renumber the remaining slots. The "keep open" mode
    # is the default behavior above (slot reset to status='open' for rebooking).
    if remove_slot:
        db.execute(
            text("DELETE FROM gig_slots WHERE id = :sid AND gig_id = :gid"),
            {"sid": slot_id, "gid": gig_id}
        )
        remaining = db.execute(
            text("SELECT id FROM gig_slots WHERE gig_id = :gid ORDER BY start_time ASC, id ASC"),
            {"gid": gig_id}
        ).fetchall()
        for i, row in enumerate(remaining, 1):
            db.execute(
                text("UPDATE gig_slots SET slot_number = :n WHERE id = :sid"),
                {"n": i, "sid": row[0]}
            )
        if not remaining:
            # All slots removed — the gig is empty, delete it completely.
            # BUG FIX (Jul 2026 audit): use delete_gig_completely instead of
            # cleanup_gig_records + raw DELETE FROM gigs. cleanup_gig_records
            # only removes contract-typed notification rows, leaving the
            # `gig_cancelled` row that notify_gig_cancelled just inserted at
            # line 5898 dangling — and the notifications FK to gigs has no
            # ON DELETE CASCADE, so DELETE FROM gigs raised IntegrityError
            # → 500 → rollback → email already fired but nothing persisted.
            # delete_gig_completely handles notifications, gig_messages,
            # gig_waitlist, waitlist_offered, artist_reviews,
            # gig_cancelled_artists, pending_approval_tokens, and the
            # recurring-group survivor cleanup in the right order.
            from backend.services.gig_cleanup import assert_no_charged_transactions, delete_gig_completely
            assert_no_charged_transactions(db, gig_id)
            delete_gig_completely(db, gig_id)
            logger.info(f"cancel_slot: deleted gig {gig_id} (last slot removed)")
        else:
            logger.info(f"cancel_slot: removed slot {slot_id} from gig {gig_id}; {len(remaining)} slots remain")
        db.commit()

    # Audit trail (Jul 2026 delete-audit) — cancel_slot touches money-
    # adjacent state (transactions, contracts). Log so a future incident
    # can reconstruct what was cancelled by whom.
    try:
        from backend.utils import log_admin_action
        log_admin_action(
            db, user, "gig_slot_cancel",
            target_table="gig_slots", target_id=slot_id,
            metadata={
                "gig_id": int(gig_id),
                "artist_id": _cancel_aid,
                "remove_slot": bool(remove_slot),
            },
        )
    except Exception:
        pass

    return {"ok": True, "removed": remove_slot}


# DELETE A MULTI-SLOT GIG (cascade deletes slots)
@router.delete("/api/gigs/{gig_id}/with-slots")
async def delete_gig_with_slots(gig_id: int, request: Request, db=Depends(get_db), user=Depends(get_current_user)):
    """Delete a multi-slot gig and all its slots, with cancel notifications for booked slots"""
    try:
        from backend.utils import check_venue_access
        gig_row = db.execute(
            text("SELECT venue_id FROM gigs WHERE id = :gid"),
            {"gid": gig_id}
        ).mappings().first()
        if not gig_row:
            raise HTTPException(404, "Gig not found")
        check_venue_access(db, gig_row["venue_id"], user.id)

        # Audit fix (May 2026 part 2): refuse to wipe charged/paid/transferred
        # transactions. Same guard delete_gig got earlier — was missing here
        # even though this is the venue UI's primary "Cancel Gig" target.
        # The bulk DELETE below would silently destroy the audit trail of
        # money already moved. Force the user through the refund flow.
        from backend.services.gig_cleanup import assert_no_charged_transactions
        assert_no_charged_transactions(db, gig_id)

        cancellation_reason = ""
        keep_open = False
        keep_cancelled = False  # 2026-09-10: new "mark cancelled but keep on calendar" path
        content_type = request.headers.get("content-type", "")
        if "application/json" in content_type:
            try:
                body = await request.body()
            except Exception:
                body = None
            if body:
                import json as _json
                try:
                    body_data = _json.loads(body)
                except Exception:
                    # 2026-11-16: this used to `pass`, and every default
                    # below is the destructive one -- `keep_open = False`
                    # means DELETE THE GIG. So a body the venue sent and we
                    # could not read was silently read as "delete it
                    # permanently", on the endpoint CLAUDE.md names as the
                    # venue UI's own Cancel Gig button. A body nobody sent
                    # still takes the defaults (the hold-offer banner
                    # deliberately sends none and does mean delete); a body
                    # we cannot parse is now refused.
                    raise HTTPException(
                        400,
                        "Could not read the cancellation options from the "
                        "request body. Nothing was changed — try again."
                    )
                cancellation_reason = body_data.get("cancellation_reason", "")
                keep_open = body_data.get("keep_open", False)
                keep_cancelled = body_data.get("keep_cancelled", False)
                # keep_open and keep_cancelled are mutually exclusive.
                # If both slip through (frontend bug), keep_cancelled wins
                # since it's the more explicit "keep on calendar" intent.
                if keep_cancelled:
                    keep_open = False

        # Snapshot booked slots and gig info BEFORE deleting anything.
        # Audit fix (May 2026 part 8): include all in-flight states. Previously
        # only `status='booked'` was snapshotted — artists in pending_contract,
        # awaiting_venue_contract, or pending_venue_approval got NO cancellation
        # email, NO in-app notification, and NO transaction cleanup when venue
        # pressed "Cancel Gig". Silent contract abandonment + dangling money rows.
        try:
            booked_slots = db.execute(
                text("""
                    SELECT gs.slot_number, gs.start_time, gs.end_time, gs.artist_id,
                           a.name as artist_name, a.user_id as artist_user_id
                    FROM gig_slots gs
                    JOIN artists a ON a.id = gs.artist_id
                    WHERE gs.gig_id = :gid
                      AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                """),
                {"gid": gig_id}
            ).mappings().all()
            booked_slots = [dict(s) for s in booked_slots]
        except Exception:
            booked_slots = []

        # Was anybody actually on this gig? Decided HERE, before anything
        # is deleted, because the rows it reads are about to go.
        #
        # 2026-11-19, the owner: *"i deleted a gig i was creating before i
        # actually saved it, it deleted it but the Activity Center showed i
        # cancelled a gig, shouldn't do that."* The venue-team notification
        # further down was unconditional, so deleting an EMPTY gig told the
        # venue's own users that it "has cancelled the Gig" -- a sentence
        # that is false twice: nothing was cancelled, and there was nobody
        # to cancel on. A notification exists to tell someone something
        # they do not already know, and with nobody booked the only
        # recipients are the people who just pressed the button.
        #
        # `booked_slots` is the same snapshot the artist notifications and
        # the cancellation emails are driven from, so this gate cannot
        # silence a venue-side notice about a cancellation an artist DID
        # hear about. `gigs.artist_id` is consulted as well: every gig in
        # this database is slot-shaped today, but a single-slot gig carries
        # its artist on the gig row (CLAUDE.md), and a gate that answers
        # "nobody" for a shape that could come back would suppress a real
        # cancellation rather than a phantom one.
        anybody_was_booked = bool(booked_slots)
        if not anybody_was_booked:
            try:
                anybody_was_booked = bool(db.execute(
                    text("SELECT 1 FROM gigs WHERE id = :gid AND artist_id IS NOT NULL"),
                    {"gid": gig_id}
                ).first())
            except Exception:
                # Fall OPEN, like the suspension gate: a failed lookup must
                # cost a redundant notification, never a missing one.
                anybody_was_booked = True

        # FIX (May 2026 audit #9): load gig info OUTSIDE try/except so a DB
        # failure here surfaces to the caller (500) BEFORE any data is mutated.
        # Previously the swallow meant we could proceed with `gig=None`, mutate
        # slots/transactions in the keep_open or delete path, then skip the
        # entire post-cleanup block guarded by `if gig:` — cancelled artists
        # got no email, no notification, no waitlist/blast.
        # Audit fix (May 2026 part 3): include start_time / end_time so the
        # cancellation email's "Time" field and the waitlist deadline math
        # don't fall back to None / midnight when slot rows lack times.
        gig = db.execute(
            text("""
                SELECT g.date, g.title, g.artist_type, g.venue_id,
                       g.start_time, g.end_time,
                       v.venue_name
                FROM gigs g JOIN venues v ON g.venue_id = v.id WHERE g.id = :gid
            """),
            {"gid": gig_id}
        ).mappings().first()
        if not gig:
            raise HTTPException(404, "Gig not found")
        gig = dict(gig)

        if keep_open or keep_cancelled:
            # Reset slots + keep gig on calendar. Two variants:
            #   keep_open       — status='open' → visible to artists, bookable
            #   keep_cancelled  — status='cancelled' → visible everywhere with
            #                     a CANCELLED marker but NOT bookable, excluded
            #                     from open-gig searches / digests / blasts
            _target_status = 'cancelled' if keep_cancelled else 'open'
            try:
                db.execute(text("""UPDATE gig_slots SET status=:st, artist_id=NULL,
                    booked_lineup = NULL,   -- released with the slot
                    pay=(SELECT g.pay FROM gigs g WHERE g.id=:gid) WHERE gig_id=:gid"""),
                    {"gid": gig_id, "st": _target_status})
                db.execute(text("""UPDATE gigs SET status=:st, artist_id=NULL,
                    contract_hold_artist_id=NULL, contract_hold_expires_at=NULL,
                    radius_blast_token=NULL WHERE id=:gid"""),
                    {"gid": gig_id, "st": _target_status})
                db.commit()

                # FIX (May 2026): the cleanup that was missing from this endpoint.
                # delete_gig_with_slots is the venue UI's primary cancel path. Without
                # these, transactions persist (artist still sees gig in earnings),
                # flyer persists (custom art remains showing cancelled artist),
                # and last_cancelled_artist_id stays NULL (cancelled artist gets
                # blasted on the re-opened gig).

                # 1. Run cleanup_gig_records per cancelled artist. Audit fix #19
                #    (May 2026): the previous raw `DELETE FROM transactions
                #    WHERE gig_id = :gid` skipped payment_cancellations rows,
                #    contract PDF files on disk, gig_contracts rows, and
                #    contract-related notifications. cleanup_gig_records is
                #    the canonical helper that handles all of those AND fires
                #    _recompute_gig_fees on the parent venue_charge.
                try:
                    if booked_slots:
                        for _bs in booked_slots:
                            _aid_clean = _bs.get("artist_id")
                            if _aid_clean:
                                cleanup_gig_records(db, gig_id, int(_aid_clean))
                    else:
                        # No booked slots — clean any orphan transactions / contracts
                        # at the gig level (e.g., free_trial audit rows).
                        cleanup_gig_records(db, gig_id)
                    db.commit()
                except HTTPException:
                    # Audit fix (May 2026 part 5): re-raise authorization/charged-
                    # transaction guard errors so the caller sees the real failure
                    # instead of a half-cancelled gig (slots open, transactions stuck).
                    raise
                except Exception as _txe:
                    # Audit fix (May 2026 part 5): log with stack trace so FK
                    # violations and table-missing errors surface in journalctl
                    # rather than vanishing into a generic warning line.
                    logger.warning(f"[CANCEL_WITH_SLOTS] cleanup_gig_records failed for gig {gig_id}: {_txe}", exc_info=True)

                # 2. Set last_cancelled_artist_id from the booked slots so the
                #    subsequent blast excludes them. For single-slot, this is
                #    the one cancelled artist. For multi-slot with all slots
                #    cancelled, take the first (best-effort exclusion).
                try:
                    # Audit fix (May 2026 part 9): record EVERY cancelled artist on
                    # this gig, not just the first. Multi-slot venue cancels affect
                    # every booked artist; the legacy single-int column only tracked
                    # one, so blasts re-included the others. Helper writes to the
                    # new gig_cancelled_artists table for set-based exclusion.
                    if booked_slots:
                        for _bs in booked_slots:
                            _aid = _bs.get("artist_id")
                            if _aid:
                                _record_artist_cancellation(db, gig_id, int(_aid), cancelled_by="venue")
                        db.commit()
                except Exception as _lce:
                    logger.warning(f"[CANCEL_WITH_SLOTS] last_cancelled_artist_id set failed for gig {gig_id}: {_lce}")

                # 3. Delete the gig-specific flyer if no bookings remain.
                #    Multi-slot gigs with surviving bookings keep their flyer.
                #    FIX (May 2026): when preserved, strip ALL the cancelled artists'
                #    logos. delete_gig_with_slots cancels every artist in `booked_slots`
                #    in one shot (unlike cancel_slot which is per-slot).
                _delete_flyer_if_no_bookings_remain(db, gig_id)
                try:
                    if booked_slots:
                        for _bs in booked_slots:
                            _aid_strip = _bs.get("artist_id")
                            if _aid_strip:
                                _remove_artist_logo_from_flyer(db, gig_id, int(_aid_strip))
                except Exception as _le:
                    logger.warning(f"[CANCEL_WITH_SLOTS] flyer logo strip loop failed for gig {gig_id}: {_le}")

                # 2026-12-17: commit before the hold cleanup, which MAILS the
                # date-removed notice. The flyer delete and the logo-strip
                # loop just above are uncommitted here, and an uncommitted
                # write holds SQLite's write lock -- so `_log_email`, which
                # opens its OWN SessionLocal, would block for the full 10s
                # busy_timeout and lose the record of mail already sent. This
                # branch already commits three times above, so this is its
                # existing shape rather than a new boundary.
                db.commit()
                # Hold cleanup (Jun 2026): venue-UI "Cancel Gig" (keep_open
                # branch) needs to wind down the hold cycle too, or the gig
                # stays hidden from public search and a stale offer email
                # link can still book a slot that was just reset.
                cleanup_hold_records(db, gig_id)
                # Audit fix (Jun 2026): drop pending_approval_tokens for
                # the cancelled gig. Mirrors cancel_gig's full-delete
                # branch (line 2990) and the keep_open patch above.
                # Without this, an artist whose slot was reopened via
                # the venue-UI Cancel Gig button could still click a
                # stale email-approval link.
                try:
                    db.execute(
                        text("DELETE FROM pending_approval_tokens WHERE gig_id = :gid"),
                        {"gid": gig_id}
                    )
                    db.commit()
                except Exception as _ptke:
                    logger.warning(f"[CANCEL_WITH_SLOTS] pending_approval_tokens cleanup failed for gig {gig_id}: {_ptke}")
                    # The cancellation emails and the waitlist blast all run
                    # below with no commit between them, so this handler is
                    # the last chance to let the lock go.
                    db.rollback()

            except HTTPException:
                # Audit fix (May 2026 part 5): bubble up HTTPException raised by
                # cleanup helpers so the venue gets the real reason (charged
                # transaction, authz, etc) instead of a silent half-cancel.
                db.rollback()
                raise
            except Exception as e:
                # Audit fix (May 2026 part 5): include stack trace so the error
                # is debuggable from journalctl. Rollback so the partial state
                # doesn't leak into subsequent statements on this connection.
                logger.error(f"keep_open reset failed: {e}", exc_info=True)
                db.rollback()
        else:
            # Audit fix (Jul 2026 delete-audit): consolidate the inline
            # cleanup below into a single call to the canonical
            # `delete_gig_completely` helper. Prior inline version
            # missed `gig_cancelled_artists`, `notification_sent_log`,
            # `venue_reviews.gig_id` NULL-out, recurring-series survivor
            # cleanup, and `_recompute_gig_fees` — all of which the
            # helper handles. Two small extras stay inline because they
            # aren't in the helper: gig-scoped flyers + email log +
            # public_activity + payment_cancellations.
            for _s in [
                "DELETE FROM gig_email_log WHERE gig_id = :gid",
                "DELETE FROM public_activity WHERE gig_id = :gid",
                "DELETE FROM flyers WHERE gig_id = :gid AND is_template = 0",
                "DELETE FROM payment_cancellations WHERE transaction_id IN (SELECT id FROM transactions WHERE gig_id=:gid)",
            ]:
                try:
                    db.execute(text(_s), {"gid": gig_id})
                    # 2026-12-17: per-statement commit. delete_gig_completely
                    # immediately below sends the date-removed notice, and an
                    # uncommitted or swallowed write holds SQLite's write lock
                    # across that send -- `_log_email` opens its own session
                    # and would block the full 10s busy_timeout. Committing
                    # rather than only rolling back, because a surviving
                    # `flyers` or `payment_cancellations` row can block
                    # `DELETE FROM gigs` and turn a logged warning into a
                    # failed cancellation.
                    db.commit()
                except Exception as _ce:
                    logger.warning(
                        f"[CANCEL_WITH_SLOTS] cleanup failed for gig {gig_id}: "
                        f"{_s.split()[2] if len(_s.split()) > 2 else _s}: {_ce}")
                    db.rollback()
            try:
                from backend.services.gig_cleanup import delete_gig_completely
                delete_gig_completely(db, gig_id)
            except Exception as e:
                logger.error(f"Core delete failed for gig {gig_id}: {e}")
                db.rollback()
                raise HTTPException(500, f"Delete failed: {e}")

        # 2026-12-17: COMMIT THE CANCELLATION BEFORE ANYBODY IS TOLD.
        #
        # Confirmed in production, not theoretical: on 2026-12-15 20:23:45
        # `DELETE /api/gigs/794/with-slots` -- this endpoint, at a real venue
        # -- took 31 SECONDS and lost all three of its `email_log` rows, one
        # per recipient, each wait exactly the 10s `busy_timeout`. An
        # uncommitted write holds SQLite's write lock, `_log_email` opens its
        # OWN SessionLocal to record each message, and so every send below
        # contended with this request's own transaction.
        #
        # The deeper fault this exposed: in the full-delete branch NOTHING
        # here committed. `delete_gig_completely` commits once near its top
        # (gig_cleanup.py:511) and then runs every core DELETE after it, and
        # `get_db` only closes -- which ROLLS BACK. The gig was persisted by
        # `log_admin_action`, an audit helper at the very end of this
        # function whose own commit happens to flush everything above it, and
        # which is wrapped in `except Exception: pass`. So a failed audit
        # INSERT would silently un-delete the gig while this still answered
        # `{"ok": True}`. An accidental commit boundary is not one.
        #
        # Both branches: by here the cancellation is decided and the only
        # work left is telling people about it.
        try:
            db.commit()
        except Exception as _ce:
            logger.error(f"delete_gig_with_slots: commit before notifications failed for gig {gig_id}: {_ce}", exc_info=True)
            db.rollback()
            raise HTTPException(500, f"Delete failed: {_ce}")

        # Send notifications (best-effort — never fail the response)
        # BUG FIX (Jul 2026 audit): pass gig_id=None in the delete branch
        # (keep_open=False AND keep_cancelled=False). notifications.gig_id
        # FKs to gigs(id) with no ON DELETE CASCADE, and the gig row was
        # DELETEd in the else-branch above. Without this fix, every
        # create_notification call raised IntegrityError caught by the
        # outer try/except → every in-app cancellation notification
        # silently dropped. keep_cancelled preserves the gig row (just
        # flipped to status='cancelled'), so gig_id is safe to attach.
        _notif_gig_id = gig_id if (keep_open or keep_cancelled) else None
        if gig:
            event_label = gig.get("artist_type") or gig.get("title") or "Event"
            for s in booked_slots:
                try:
                    if s.get("artist_user_id"):
                        st = s.get("start_time") or ""
                        et = s.get("end_time") or ""
                        slot_time = f"{format_time_12hr(st)} - {format_time_12hr(et)}" if st else ""
                        slot_info = f"Slot {s.get('slot_number','')} ({slot_time}) for {event_label}" if slot_time else event_label
                        reason_suffix = f" - Reason: {cancellation_reason}" if cancellation_reason else ""
                        # The whole ACT (2026-11-30). The venue loop
                        # twenty lines below has fanned out over
                        # `get_all_entity_users` since 11-24 while this
                        # wrote ONE row for `artists.user_id` -- so on the
                        # button the venue UI actually uses for "Cancel
                        # Gig", every person at the venue was told and one
                        # person on the act was. The email beside it
                        # (`send_cancellation_emails`) already reached
                        # them all, which is why nobody noticed.
                        notify_artist_team(
                            db, s["artist_id"], "gig_cancelled", "Gig Cancelled",
                            f"Gig at {gig['venue_name']} on {gig['date']} has been cancelled. {slot_info}{reason_suffix}",
                            gig_id=_notif_gig_id, venue_id=gig["venue_id"])
                except Exception as e:
                    logger.warning(f"Artist notification failed for slot: {e}")

            # Only when somebody was on it -- see `anybody_was_booked`.
            if anybody_was_booked:
                try:
                    from backend.utils import get_all_entity_users
                    venue_users = get_all_entity_users(db, "venue", gig["venue_id"])
                    reason = cancellation_reason or "No reason provided"
                    venue_msg = f"{gig['venue_name']} has cancelled the Gig on {gig['date']}. Reason: {reason}"
                    for vu in venue_users:
                        if vu.get("user_id"):
                            create_notification(db, vu["user_id"], "gig_cancelled", "Gig Cancelled",
                                venue_msg, gig_id=_notif_gig_id, venue_id=gig["venue_id"],
                                entity_type="venue", entity_id=gig["venue_id"])
                except Exception as e:
                    logger.warning(f"Venue notification failed: {e}")

            # Cancellation emails
            for s in booked_slots:
                try:
                    if s.get("artist_id"):
                        email_details = {
                            "id": gig_id,
                            "artist_name": s.get("artist_name", "Artist"),
                            "venue_name": gig["venue_name"],
                            "artist_id": s["artist_id"],
                            "venue_id": gig["venue_id"],
                            "date": gig["date"],
                            # Use the cancelled slot's times so email shows the right slot
                            "start_time": s.get("start_time") or gig.get("start_time"),
                            "end_time":   s.get("end_time")   or gig.get("end_time"),
                        }
                        send_cancellation_emails(db, email_details, cancellation_reason=cancellation_reason, cancelled_by="venue")
                except Exception as e:
                    logger.warning(f"Cancellation email failed: {e}")

            # Blast / waitlist ONLY when the gig is reopening for
            # bookings — keep_cancelled explicitly excluded because
            # a cancelled gig can't be booked.
            if keep_open:
                try:
                    from backend.routes.waitlist import notify_waitlist, _has_active_waitlist
                    if _has_active_waitlist(db, gig_id):
                        notify_waitlist(db, gig_id)
                    else:
                        fire_cancelled_gig_blast(db, gig_id, gig["venue_id"])
                except Exception as e:
                    logger.warning(f"Waitlist/blast error (keep_open): {e}")

        # Audit trail — this is the venue UI's primary Cancel Gig
        # button. Log so incident review can trace who cancelled what.
        # (Jul 2026 delete-audit.)
        try:
            from backend.utils import log_admin_action
            log_admin_action(
                db, user, "gig_delete_with_slots",
                target_table="gigs", target_id=gig_id,
                metadata={
                    "keep_open": bool(keep_open),
                    "keep_cancelled": bool(keep_cancelled),
                    "booked_artist_ids": [int(s["artist_id"]) for s in (booked_slots or []) if s.get("artist_id")],
                    "cancellation_reason": (cancellation_reason or "")[:200],
                },
            )
        except Exception:
            pass

        return {"ok": True}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"delete_gig_with_slots unexpected error gig {gig_id}: {e}", exc_info=True)
        raise HTTPException(500, f"Delete failed: {e}")



def _get_effective_pay_for_artist(db, gig_id: int, venue_id: int, artist_id: int, base_pay: float) -> float:
    """Return max(base_pay, artist's pay override) for a given artist at a venue.

    The override only applies for `status='approved'` preferred-artist
    rows — a pending/denied/revoked row still carries the historical
    override columns but should NOT influence pay. Without the guard,
    a venue who set $20 then revoked the relationship would still send
    blast emails showing $20.

    KNOWN GAP (audit Jun 2026): this helper takes a flat `base_pay` and
    has NO slot/door-deal awareness. All three callers (blast emails at
    lines ~6170/6268/6441) pass `gig.pay` which is the GIG-level pay
    (slot-1 pay for multi-slot gigs). For door-deal slots the override
    is gated by `gig_slots.apply_override` which we can't see at the
    gig level. Net: if a venue blasts a gig whose first slot is a door
    deal, the email will quote the gig-level guarantee dollars without
    "+ Y% door" terms. Acceptable for now — blasts are usually flat-pay
    gigs and the slot terms are visible when the artist opens the gig
    modal. Proper fix: make blast emails slot-aware.
    """
    try:
        row = db.execute(
            text("""SELECT COALESCE(pay_dollars_override,0) + COALESCE(pay_cents_override,0)/100.0 as override_pay
                    FROM preferred_artists
                    WHERE venue_id=:vid AND artist_id=:aid AND status='approved'"""),
            {"vid": venue_id, "aid": artist_id}
        ).mappings().first()
        if row and row["override_pay"] and float(row["override_pay"]) > base_pay:
            return float(row["override_pay"])
    except Exception:
        pass
    return base_pay


def fire_cancelled_gig_blast(db, gig_id: int, venue_id: int, skip_waitlist_check: bool = False,
                              exclude_artist_id: int = None):
    """Immediately email all preferred artists matching gig type if gig is within 7 days and venue has cancelled_blast enabled.
    exclude_artist_id: artist who originally had the gig (canceller) — excluded from blast."""
    from backend.services import gig_pay as _gp
    import smtplib
    import secrets
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart

    logger.info(f"[BLAST] fire_cancelled_gig_blast called: gig_id={gig_id}, venue_id={venue_id}, skip_waitlist_check={skip_waitlist_check}")
    # 2026-11-21, the owner: *"Since this venue is using the different
    # process, these blasts should not be sent out."* The blast's whole
    # message is "this date just opened -- book it now", and at a
    # hand-booking venue nobody can: `block_direct_booking` refuses them
    # and the date is filled from availability rows the venue already has.
    #
    # FIRST, before the waitlist check. `_has_active_waitlist` excludes
    # availability rows on purpose (see `services/booking_mode`), so
    # without this gate a cancellation at a venue_books venue fell
    # straight through to the blast rather than to `notify_waitlist` --
    # the acts who had said they were free got nothing, and every
    # preferred artist in range got an invitation to book.
    # 2026-11-24, the owner: *"makeing sure if a venue is Hidden, that
    # all the blasts don't go out regarding gigs etc...no artists should
    # get notifications about anything until venue is active."* Every
    # one of these emails links to a gig, and
    # `block_gig_if_venue_hidden` refuses an artist-facing read of a
    # hidden venue's gig whether or not it is published -- so the mail
    # would be a dead link on arrival.
    #
    # Falls OPEN on a lookup error, like the booking-mode gate and
    # `block_if_venue_hidden` itself: one blast too many is recoverable,
    # a lookup failure silencing every blast on the platform is an
    # outage.
    try:
        from backend.services.gig_visibility import venue_is_live as _gv_vil
        if not _gv_vil(db, venue_id):
            logger.info("[BLAST] venue %s is not live; no blast -- "
                        "nothing about it is visible to an artist yet",
                        venue_id)
            return
    except Exception as _live_err:
        logger.warning("[BLAST] live check fell open for venue %s: %s",
                       venue_id, _live_err)
    try:
        if _booking_mode.venue_books(db, venue_id):
            logger.info("[BLAST] gig %s is at a venue_books venue "
                        "(%s); no blast -- the venue picks from its "
                        "availability list", gig_id, venue_id)
            return
    except Exception as _bme:
        # Falls OPEN, like `block_direct_booking`: one blast too many at a
        # hand-booking venue is recoverable, a lookup failure silencing
        # every cancellation blast on the platform is an outage.
        logger.warning("[BLAST] booking_mode check fell open for gig %s: %s",
                       gig_id, _bme)
    # Wording vars for the two blast templates, resolved ONCE rather than
    # per recipient -- a blast fans out to every preferred artist and every
    # artist in the radius. Normally this is `artist_books`, because the
    # gate above returned for the other mode; it is here for the case the
    # gate FELL OPEN, where the mail must at least not promise a booking
    # the venue does not offer. Both keys are always supplied: a template
    # section whose variable is missing renders EMPTY, so an unsupplied
    # `artist_books` would silently delete the sentence it wraps.
    _blast_mode_vars = _booking_mode.booking_vars(db, venue_id)
    # Always read last_cancelled_artist_id from the gig — excludes canceller from ALL blast paths
    if exclude_artist_id is None:
        try:
            _excl = db.execute(
                text("SELECT last_cancelled_artist_id FROM gigs WHERE id = :gid"),
                {"gid": gig_id}
            ).scalar()
            if _excl:
                exclude_artist_id = int(_excl)
                logger.info(f"[BLAST] auto-excluding last_cancelled_artist_id={exclude_artist_id}")
        except Exception:
            pass

    # Safety guard: never blast when there are waitlisted artists to contact first
    # (skip_waitlist_check=True when called from _blast_waitlist_and_nearby which already handled waitlist)
    if not skip_waitlist_check:
        try:
            from backend.routes.waitlist import _has_active_waitlist
            if _has_active_waitlist(db, gig_id):
                logger.info(f"[BLAST] Gig {gig_id} has active waitlist — skipping blast, notifying waitlist instead")
                try:
                    from backend.routes.waitlist import notify_waitlist
                    notify_waitlist(db, gig_id)
                except Exception as _nwe:
                    logger.error(f"[BLAST] notify_waitlist fallback failed: {_nwe}")
                return
        except Exception as _wce:
            logger.warning(f"[BLAST] waitlist check failed: {_wce}")

    # Jul 2026: cancellation blast is now sourced from per-window cancel_notify_*
    # fields on the open_gig_4w/2w/1w/36h rows. Rule: find the SMALLEST window
    # whose remaining-days threshold still covers the gig AND which has either
    # cancel_notify_preferred=1 or cancel_notify_all_enabled=1. That row's
    # cancel_notify_* + waive_frequency drive this send. Each cancellation
    # fires exactly one blast.

    # Load gig date to compute days_until in platform timezone
    _gig_date_raw = db.execute(
        text("SELECT date FROM gigs WHERE id = :gid AND status = 'open'"),
        {"gid": gig_id}
    ).scalar()
    if not _gig_date_raw:
        logger.warning(f"[BLAST] Gig {gig_id} not found or not 'open' — skipping blast")
        return
    try:
        gig_date = datetime.strptime(_gig_date_raw, "%Y-%m-%d").date()
        # Jul 2026 audit (B-H1): use the VENUE's timezone, not the
        # platform's. A Hawaii venue near local midnight can otherwise
        # land in the wrong owning window (36h vs 1w) → wrong
        # cancel_notify_preferred/all/waive_frequency behavior and
        # possibly wrong recipient set.
        try:
            import pytz as _blast_pytz
            from backend.utils import get_venue_timezone_str
            _blast_tz_str = get_venue_timezone_str(db, int(venue_id))
            _today_local = datetime.now(_blast_pytz.timezone(_blast_tz_str)).date()
        except Exception:
            from datetime import date as _local_date
            _today_local = _local_date.today()
        days_until = (gig_date - _today_local).days
    except Exception as e:
        logger.error(f"[BLAST] Date parse error: {e}")
        return

    if days_until < 0:
        logger.info(f"[BLAST] Gig {gig_id} already past ({days_until}d) — skipping")
        return

    # Windows smallest→largest so first match is the tightest owning window.
    # (36h ≈ 1.5 days as a float boundary.)
    _WINDOWS = [('open_gig_36h', 1.5), ('open_gig_1w', 7), ('open_gig_2w', 14), ('open_gig_4w', 28)]

    _cancel_rows = db.execute(text("""
        SELECT notification_key,
               COALESCE(cancel_notify_preferred, 0)   as cnp,
               COALESCE(cancel_notify_all_enabled, 0) as cnae,
               COALESCE(cancel_notify_all_radius, 20) as cnar,
               COALESCE(waive_frequency, 1)           as wf
        FROM venue_email_notifications
        WHERE venue_id = :vid
          AND notification_key IN ('open_gig_36h','open_gig_1w','open_gig_2w','open_gig_4w')
    """), {"vid": venue_id}).mappings().all()
    _row_by_key = {r["notification_key"]: r for r in _cancel_rows}

    # Per-key defaults for venues that never saved the row (mirrors
    # NOTIFICATION_DEFAULTS in routes/venue_emails.py).
    _DEFAULT_CANCEL = {
        'open_gig_4w':  {'cnp': 0, 'cnae': 0, 'cnar': 20, 'wf': 0},
        'open_gig_2w':  {'cnp': 0, 'cnae': 0, 'cnar': 20, 'wf': 0},
        'open_gig_1w':  {'cnp': 1, 'cnae': 0, 'cnar': 20, 'wf': 1},
        'open_gig_36h': {'cnp': 1, 'cnae': 1, 'cnar': 20, 'wf': 1},
    }

    _owning = None
    for _wkey, _wdays in _WINDOWS:
        if days_until > _wdays:
            continue
        _r = _row_by_key.get(_wkey) or _DEFAULT_CANCEL[_wkey]
        if _r.get("cnp") or _r.get("cnae"):
            _owning = (_wkey, _r)
            break

    if not _owning:
        logger.info(f"[BLAST] Gig {gig_id} at {days_until}d — no covering window has cancel_notify_* enabled, skipping")
        return

    _owning_key, _owning_row = _owning
    cancel_pref    = bool(_owning_row.get("cnp"))
    blast_all_en   = bool(_owning_row.get("cnae"))
    blast_all_mi   = int(_owning_row.get("cnar") or 20)
    waive_freq_own = bool(_owning_row.get("wf", 1))
    logger.info(f"[BLAST] Gig {gig_id} at {days_until}d → owning='{_owning_key}' pref={cancel_pref} all={blast_all_en}@{blast_all_mi}mi waive={waive_freq_own}")

    # Load gig details (venue name / city / state used downstream in template)
    gig = db.execute(text("""
        SELECT g.id, g.date, g.start_time, g.end_time, g.pay, g.notes, g.artist_type,
               g.title, g.band_formats, g.styles, g.repertoire, g.status,
               -- THE LADDER, missing here until 2026-12-04. The owner, of a
               -- blast for gig 765: *"the pay says $200, when it is a range
               -- depending on lineup, $200-400. make sure these email
               -- templates are using proper pay."*
               --
               -- `_build_slots_html` below calls `gig_pay.quote_for_artist`
               -- precisely so each recipient is quoted the rung THEY would be
               -- paid, and its own docstring names the bug it exists to stop.
               -- It was being handed a gig row with no rungs on it, so
               -- `has_ladder` answered False, the quote came back
               -- `(None, None)` -- which every caller is told to read as
               -- "this gig has no ladder, keep doing what you did" -- and the
               -- Pay row printed the flat `g.pay`. $200 for a night that pays
               -- a full band $400.
               --
               -- The missed-SELECT trap exactly as CLAUDE.md states it: a
               -- resolver reading a column its query never asked for looks
               -- correct and quietly answers None, and None is a legitimate
               -- value here. The slot query twenty lines down had the four
               -- columns from the start, which is why this survived -- a gig
               -- whose ladder sits on a SLOT quoted the range correctly, and
               -- every real gig in this database carries it on the GIG.
               g.pay_solo, g.pay_duo, g.pay_trio, g.pay_full_band,
               v.venue_name, v.city, v.state
        FROM gigs g JOIN venues v ON v.id = g.venue_id
        WHERE g.id = :gid AND g.status = 'open'
    """), {"gid": gig_id}).mappings().first()
    if not gig:
        logger.warning(f"[BLAST] Gig {gig_id} not found or not 'open' — skipping blast")
        return

    logger.info(f"[BLAST] Gig found: date={gig['date']}, artist_type={gig['artist_type']}, venue={gig['venue_name']}")

    # Stamp blast token so calendar updates immediately. frequency_exempt is
    # gated on the owning window's waive_frequency setting.
    blast_token = secrets.token_urlsafe(32)
    if waive_freq_own:
        db.execute(
            text("UPDATE gigs SET radius_blast_token = :token, frequency_exempt = 1 WHERE id = :gid"),
            {"token": blast_token, "gid": gig_id}
        )
    else:
        db.execute(
            text("UPDATE gigs SET radius_blast_token = :token WHERE id = :gid"),
            {"token": blast_token, "gid": gig_id}
        )
    db.commit()
    logger.info(f"[BLAST] radius_blast_token{' + frequency_exempt' if waive_freq_own else ''} set for gig {gig_id}")

    # Don't re-email the same list about the same gig.
    #
    # This function had no pre-send check at all: it touches gig_email_log
    # exactly once, at the very end, and only to stop the startup cleanup
    # wiping the token — the unique-constraint collision is swallowed. So
    # N cancellations on one gig meant N identical blasts to the same
    # artists, and a multi-slot Saturday could fire several in an hour.
    #
    # A cooldown rather than a once-ever key, because a gig that re-opens
    # weeks later really is news and the room still needs filling. The
    # token and the calendar blink above are deliberately left in place
    # when this trips: the venue's own calendar should still show the gig
    # re-opened, and that costs nobody an email.
    from backend.services.gig_reminders import (
        cancellation_blast_allowed, log_send as _log_gig_blast,
        CANCELLATION_COOLDOWN_HOURS as _CBC)
    if not cancellation_blast_allowed(db, gig_id):
        logger.info(f"[BLAST] Gig {gig_id} already blasted within {_CBC}h — "
                    f"token stamped, emails skipped")
        return

    # Load SMTP settings — emails are best-effort after token is stamped
    smtp_row = db.execute(text("""
        SELECT setting_key, setting_value FROM platform_settings
        WHERE setting_key LIKE '%smtp%' OR setting_key LIKE '%email%'
    """)).mappings().all()
    smtp = {r["setting_key"]: r["setting_value"] for r in smtp_row}
    logger.info(f"[BLAST] SMTP keys found: {list(smtp.keys())}")

    smtp_user = smtp.get("platform_email") or smtp.get("smtp_email") or ""
    smtp_pass = smtp.get("platform_email_password") or smtp.get("smtp_password") or ""
    logger.info(f"[BLAST] smtp_user={'SET' if smtp_user else 'MISSING'}, smtp_pass={'SET' if smtp_pass else 'MISSING'}")
    # 2026-11-15: transport-aware, like email_service.py:440 and
    # scheduler.py:332. This path sends through
    # email_service._smtp_send, which uses the Zoho Mail HTTPS API
    # (OAuth from .env) and never reads this password -- so
    # requiring it here meant a blank `platform_email_password`,
    # which is the correct production state, skipped the send and
    # logged one INFO line. See the 2026-10-13/14 outage.
    if not smtp_user or (_needs_pw() and not smtp_pass):
        logger.info(f"[BLAST] SMTP not configured — amber is set, emails skipped")
        return

    smtp_server = smtp.get("platform_smtp_server") or smtp.get("smtp_server") or "smtp.gmail.com"
    smtp_port   = int(smtp.get("platform_smtp_port") or smtp.get("smtp_port") or 587)
    logger.info(f"[BLAST] SMTP server={smtp_server}:{smtp_port}")
    _ngb_from_name = smtp.get("platform_email_from_name") or ""
    from email.utils import formataddr as _ngb_formataddr
    smtp_from = _ngb_formataddr((_ngb_from_name, smtp_user)) if _ngb_from_name else smtp_user

    # `template_key` is the only key column on this table. The second
    # lookup that used to sit here, on `notification_type`, named a column
    # production does not have -- so the missing-template branch below,
    # whose whole job is to print the command that fixes it, raised
    # `no such column` instead of running. See scheduler.get_template.
    tpl = db.execute(text(
        "SELECT subject, body FROM email_templates WHERE template_key = 'cancelled_gig_preferred_blast' LIMIT 1"
    )).mappings().first()
    if not tpl:
        logger.error(f"[BLAST] Template 'cancelled_gig_preferred_blast' not found in DB — run: python3 backend/email_templates.py")
        return

    logger.info(f"[BLAST] Template loaded: subject={tpl['subject'][:60]}")

    # Fetch venue detail vars for template
    # Resolved for THIS gig, not the venue's standing answer — the blast is
    # how artists decide whether to apply, so advertising a PA the venue is
    # not bringing (or hiding one it is) lands on the night.
    _vd = db.execute(text("""
        SELECT v.venue_size, v.address_line_1, v.address_line_2, v.city, v.state, v.postal_code,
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
               CASE WHEN COALESCE(g.ovr_enabled, 0) = 1 THEN g.ovr_food_tab_details ELSE v.food_tab_details END AS food_tab_details
        FROM venues v
        JOIN gigs g ON g.id = :gig_for_spec
        WHERE v.id = :vid
    """), {"vid": venue_id, "gig_for_spec": gig_id}).mappings().first() or {}

    # Fetch venue detail vars using shared helper
    from backend.services.email_dispatch import _fetch_venue_detail_vars, format_email_date
    # This call site already resolved the spec by hand into `gig` above;
    # without gig_id the helper then re-read the venue and quietly undid
    # it for every var the email actually renders.
    _venue_vars = _fetch_venue_detail_vars(
        db, venue_id, gig_notes=gig.get("notes"), gig_id=gig_id)
    _venue_address      = _venue_vars.get('venue_address', 'Not provided')
    _venue_address_link = _venue_vars.get('venue_address_link', _venue_address)
    _venue_capacity     = _venue_vars.get('venue_capacity', 'Not specified')
    _arrival_info       = _venue_vars.get('arrival_info', 'Flexible')
    _stage_info         = _venue_vars.get('stage_info', 'Not specified')
    _sound_info         = _venue_vars.get('sound_info', 'Not provided')
    _engineer_info      = _venue_vars.get('engineer_info', 'Not provided')
    _lighting_info      = _venue_vars.get('lighting_info', 'Not provided')
    _bar_tab            = _venue_vars.get('bar_tab', 'None')
    _food_tab           = _venue_vars.get('food_tab', 'None')


    # ── Build per-slot rows for multi-slot gigs ──────────────────────────────
    def _build_slots_html(slots, gig_pay, gig_artist_type, gig_band_formats, gig_styles, artist_override_pay=None, artist_row=None):
        """Return HTML rows for each slot (or single-gig fallback).
        artist_override_pay: if set, use max(slot_pay, artist_override_pay) for display.
        artist_row: the RECIPIENT. On a gig that prices per lineup this
        decides the figure quoted and the lineups named -- see
        gig_pay.quote_for_artist. Without it a full-band-only act was
        emailed "$200" for a gig that pays a full band $400, which is the
        bounce this feature exists to stop, on the channel that matters."""
        ROW = '<tr><td style="padding:6px 0;font-size:14px;color:#6b7280;width:130px;">{label}</td><td style="padding:6px 0;font-size:14px;color:{color};font-weight:{weight};">{value}</td></tr>'
        SEP = '<tr><td colspan="2" style="padding:6px 0;border-top:1px solid #e5e7eb;"></td></tr>'
        HDR = '<tr><td colspan="2" style="padding:8px 0 4px 0;font-size:13px;font-weight:700;color:#374151;">Slot {num}</td></tr>'
        html = ""
        for i, s in enumerate(slots):
            if i > 0:
                html += SEP
            if len(slots) > 1:
                num = s.get("slot_number") or (i + 1)
                html += HDR.format(num=num)
            t_start = format_time_12hr(s.get("start_time") or "")
            t_end   = format_time_12hr(s.get("end_time") or "")
            time_str = f"{t_start} – {t_end}" if t_end else t_start
            base_pay = float(s.get("pay") or gig_pay or 0)
            if artist_override_pay is not None:
                pay_val = str(max(base_pay, artist_override_pay))
                # Format nicely: remove trailing .0 if whole number
                try:
                    pf = float(pay_val)
                    pay_val = f"{pf:,.2f}"
                except Exception:
                    pass
            else:
                # `first_stated`, not `a or b or "0"`: that chain printed
                # "$0" for a night nobody had priced AND let a slot's real
                # zero fall through to the gig's figure, so a charity slot
                # on a $200 gig advertised $200 (2026-11-20).
                pay_val = _gp.first_stated(s.get("pay"), gig_pay)
            atype    = s.get("artist_type") or gig_artist_type or ""
            lineup   = ", ".join(x.strip() for x in (s.get("band_formats") or gig_band_formats or "").split(",") if x.strip())
            styles   = ", ".join(x.strip() for x in (s.get("styles") or gig_styles or "").split(",") if x.strip())
            # Per-lineup pricing: quote what THIS recipient would be paid and
            # name only the lineups they can bring. Returns (None, None) on a
            # gig with no ladder, so everything above stands unchanged there.
            _q_pay, _q_lineups = _gp.quote_for_artist(
                dict(gig), artist_row or {}, slot_row=s,
                override_dollars=artist_override_pay)
            # `pay_text` carries its own "$" and answers TBD for an
            # absent figure; `_q_pay` already does both when the gig has a
            # ladder.
            _pay_cell = _q_pay if _q_pay else _gp.pay_text(pay_val)
            if _q_lineups:
                lineup = ", ".join(_q_lineups)
            html += ROW.format(label="Time",  color="#111827", weight="500", value=time_str)
            html += ROW.format(label="Pay",   color="#059669", weight="600", value=_pay_cell)
            html += ROW.format(label="Type",  color="#111827", weight="500", value=atype)
            if lineup:
                html += ROW.format(label="Lineup", color="#111827", weight="500", value=lineup)
            if styles:
                html += ROW.format(label="Styles", color="#111827", weight="500", value=styles)
        return html

    _slots = db.execute(text("""
        SELECT start_time, end_time, pay, artist_type, band_formats, styles, status, slot_number,
               pay_solo, pay_duo, pay_trio, pay_full_band
        FROM gig_slots WHERE gig_id = :gid ORDER BY start_time
    """), {"gid": gig_id}).mappings().all()

    # Only show OPEN slots in blast email — booked slots are not available
    _slot_dicts = [dict(s) for s in _slots if s.get("status") == "open"] if _slots else []
    # Fallback to all slots if none are open (shouldn't happen but safety net)
    if not _slot_dicts and _slots:
        _slot_dicts = [dict(s) for s in _slots]
    _gig_pay_base = float(gig.get("pay") or 0)
    _bf_base = ", ".join(x.strip() for x in (gig.get("band_formats") or "").split(",") if x.strip())
    _st_base = ", ".join(x.strip() for x in (gig.get("styles") or "").split(",") if x.strip())
    _end_base = (" – " + format_time_12hr(gig.get("end_time"))) if gig.get("end_time") else ""

    def _build_artist_slots_html(artist_id_for_html):
        """Build slots_html for a specific artist, applying their pay override."""
        effective = _get_effective_pay_for_artist(db, gig_id, venue_id, artist_id_for_html, _gig_pay_base)
        override = effective if effective > _gig_pay_base else None
        # The recipient's declared lineups, for the per-lineup quote. One
        # small read per recipient, on a path that already does several.
        _ar = db.execute(
            text("SELECT id, band_formats FROM artists WHERE id = :aid"),
            {"aid": artist_id_for_html}
        ).mappings().first() if artist_id_for_html else None
        _ar = dict(_ar) if _ar else {}
        if _slot_dicts:
            return _build_slots_html(
                _slot_dicts,
                gig.get("pay"), gig.get("artist_type"),
                gig.get("band_formats"), gig.get("styles"),
                artist_override_pay=override, artist_row=_ar
            )
        else:
            _q_pay, _q_lineups = _gp.quote_for_artist(
                dict(gig), _ar, override_dollars=override)
            pay_display = _gp.pay_text(_gp.first_stated(effective, gig.get("pay")))
            html  = f'<tr><td style="padding:6px 0;font-size:14px;color:#6b7280;width:130px;">Time</td><td style="padding:6px 0;font-size:14px;color:#111827;font-weight:500;">{format_time_12hr(gig.get("start_time"))}{_end_base}</td></tr>'
            html += f'<tr><td style="padding:6px 0;font-size:14px;color:#6b7280;">Pay</td><td style="padding:6px 0;font-size:14px;color:#059669;font-weight:600;">{_q_pay or pay_display}</td></tr>'
            html += f'<tr><td style="padding:6px 0;font-size:14px;color:#6b7280;">Type</td><td style="padding:6px 0;font-size:14px;color:#111827;font-weight:500;">{gig.get("artist_type") or ""}</td></tr>'
            _bf_show = ", ".join(_q_lineups) if _q_lineups else _bf_base
            if _bf_show:
                html += f'<tr><td style="padding:6px 0;font-size:14px;color:#6b7280;">Lineup</td><td style="padding:6px 0;font-size:14px;color:#111827;font-weight:500;">{_bf_show}</td></tr>'
            if _st_base:
                html += f'<tr><td style="padding:6px 0;font-size:14px;color:#6b7280;">Styles</td><td style="padding:6px 0;font-size:14px;color:#111827;font-weight:500;">{_st_base}</td></tr>'
            return html


    # Get preferred artists — exclude banned and waitlist-declined/timed-out
    # FIX (May 2026): also exclude artists with a blackout date covering this gig.
    artists = db.execute(text("""
        SELECT a.id, a.name, a.artist_type, u.email, u.id as user_id,
               a.band_formats, a.styles, a.repertoire,
               COALESCE(a.has_own_equipment, 0) as has_own_equipment
        FROM preferred_artists pa
        JOIN artists a ON a.id = pa.artist_id AND a.deleted_at IS NULL
        JOIN users u ON u.id = a.user_id
        WHERE pa.venue_id = :vid AND pa.status = 'approved'
          AND a.id NOT IN (
              SELECT artist_id FROM venue_artist_bans WHERE venue_id = :vid
          )
          AND a.id NOT IN (
              SELECT artist_id FROM gig_waitlist
              WHERE gig_id = :gid AND offer_declined = 1
          )
          -- An artist who answered "can't play that night" from a reminder
          -- email never hears about this gig again, from any path. See
          -- backend/services/gig_reminders.py.
          AND a.id NOT IN (
              SELECT artist_id FROM gig_artist_declines WHERE gig_id = :gid
          )
          AND a.id NOT IN (
              -- Audit fix (May 2026 part 6): include awaiting_venue_contract +
              -- pending_venue_approval so an artist who already signed (or is
              -- pending venue approval) on one slot isn't blasted as a candidate
              -- for another slot on the same gig.
              SELECT artist_id FROM gig_slots
              WHERE gig_id = :gid
                AND status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                AND artist_id IS NOT NULL
          )
          AND (:excl_aid IS NULL OR a.id != :excl_aid)
          AND a.id NOT IN (
              -- Audit fix (May 2026 part 9): exclude ALL artists who have ever
              -- cancelled a slot on this gig, not just the most recent (which
              -- is what gigs.last_cancelled_artist_id / the excl_aid bind above
              -- tracks). NOTE do not write bind-style tokens (colon + name)
              -- inside comments; SQLAlchemy text() treats them as real
              -- bindparams and injects an extra binding, causing runtime error.
              --
              -- 2026-12-24: but NOT the ones the VENUE took off the night.
              -- This table records both directions on purpose, so reading it
              -- as "they cancelled" excluded an act the venue itself dropped,
              -- permanently and with no way to undo it -- while the venue
              -- already has a deliberate tool for "not this act", the
              -- venue_artist_bans clause above. The immediate re-blast is
              -- still covered: the excl_aid bind is last_cancelled_artist_id,
              -- which IS that artist on the cancelling request. COALESCE
              -- because a pre-column row is NULL and cannot be proven either
              -- way, so it stays excluded -- falling closed, since this is a
              -- broadcast and re-offering a night somebody walked away from
              -- is the louder mistake.
              SELECT artist_id FROM gig_cancelled_artists
               WHERE gig_id = :gid
                 AND COALESCE(cancelled_by, '') != 'venue'
          )
          -- 2026-10-05: artist-level blackouts are gone. Skip the band only when
          -- NO member is free: a four-piece missing its drummer is still a
          -- trio, and suppressing the offer took that decision away from them.
          AND NOT (
    EXISTS (
        SELECT 1 FROM (
            SELECT user_id FROM artists WHERE id = a.id AND user_id IS NOT NULL
            UNION
            SELECT user_id FROM entity_users
            WHERE entity_type = 'artist' AND entity_id = a.id
        ) _any_m
    )
    AND NOT EXISTS (
        SELECT 1 FROM (
            SELECT user_id FROM artists WHERE id = a.id AND user_id IS NOT NULL
            UNION
            SELECT user_id FROM entity_users
            WHERE entity_type = 'artist' AND entity_id = a.id
        ) _free_m
        WHERE NOT EXISTS (
            SELECT 1 FROM member_days_off d
            WHERE d.user_id = _free_m.user_id
              AND (d.artist_id = 0 OR d.artist_id = a.id)
              AND date(d.day) = date(:gdate)
        )
    )
          )
    """), {"vid": venue_id, "gig": gig_id, "gid": gig_id,
           "excl_aid": exclude_artist_id, "gdate": str(gig_date)[:10]}).mappings().all()

    logger.info(f"[BLAST] Found {len(artists)} approved preferred artists for venue {venue_id}")

    # Jul 2026: cancel_notify_preferred=0 on the owning window means the venue
    # wants the "blast to ALL in radius" side to fire (if enabled) WITHOUT
    # emailing preferred artists for this cancellation. Empty the list so the
    # per-artist loop below is a no-op; the blast_all branch downstream still runs.
    if not cancel_pref:
        logger.info(f"[BLAST] Owning window has cancel_notify_preferred=0 — skipping preferred send")
        artists = []

    def render(s, vars_):
        import re as _re
        def _block(m):
            k = m.group(1); inner = m.group(2)
            return inner if vars_.get(k) else ''
        s = _re.sub(r'\{\{#(\w+)\}\}(.*?)\{\{/\1\}\}', _block, s, flags=_re.DOTALL)
        for k, v in vars_.items():
            s = s.replace(f"{{{{{k}}}}}", str(v or ""))
        return s

    # FIX (Jul 2026, revised Jul 1 2026): accepted-types must reflect
    # what the artist could actually BOOK. If any open slot has an
    # explicit artist_type, only those types are accepted (gig-level is
    # ignored — it may match a BOOKED slot but that slot isn't bookable).
    # If open slots are all NULL/empty (or no slot rows), fall back to
    # gig-level type.
    _accepted_types_blast = set()
    _open_slot_types_explicit = db.execute(
        text("""SELECT DISTINCT artist_type FROM gig_slots
                WHERE gig_id = :gid AND status = 'open'
                  AND artist_type IS NOT NULL AND TRIM(artist_type) != ''"""),
        {"gid": gig_id}
    ).fetchall()
    _explicit = [(_st[0] or "").strip().lower() for _st in _open_slot_types_explicit if _st[0]]
    if _explicit:
        _accepted_types_blast.update(_explicit)
        # Also include gig-level type if any open slot inherits (NULL/empty type).
        _has_inherit = db.execute(
            text("""SELECT 1 FROM gig_slots WHERE gig_id = :gid AND status = 'open'
                    AND (artist_type IS NULL OR TRIM(artist_type) = '') LIMIT 1"""),
            {"gid": gig_id}
        ).first()
        if _has_inherit and gig["artist_type"]:
            _accepted_types_blast.add(gig["artist_type"].strip().lower())
    else:
        if gig["artist_type"]:
            _accepted_types_blast.add(gig["artist_type"].strip().lower())

    # Jul 1 2026: pull each open slot's band_formats/styles/equipment
    # so we can require the artist to overlap on at least one open slot
    # they can actually book. Mirrors `_artist_matches_slot` semantics.
    _cb_open_slots = db.execute(text("""
        SELECT artist_type, band_formats, styles, repertoire, requires_equipment
        FROM gig_slots WHERE gig_id = :gid AND status = 'open'
    """), {"gid": gig_id}).mappings().all()
    _CB_MC = {"open mic mc", "karaoke mc"}

    def _cb_csv_set(_s):
        if not _s:
            return set()
        return {t.strip().lower() for t in str(_s).replace(";", ",").split(",") if t.strip()}

    def _cb_slot_matches(_a_type, _a_fmts, _a_styles, _a_has_equip, _slot,
                         _a_rep=None):
        _st = (_slot.get("artist_type") or "").strip().lower() or (gig["artist_type"] or "").strip().lower()
        if _a_type and _st and _st != _a_type.strip().lower():
            return False
        if _st not in _CB_MC:
            _sf = _cb_csv_set(_slot.get("band_formats")) or _cb_csv_set(gig.get("band_formats"))
            if _sf and not (_sf & _cb_csv_set(_a_fmts)):
                return False
            _ss = _cb_csv_set(_slot.get("styles")) or _cb_csv_set(gig.get("styles"))
            if _ss and not (_ss & _cb_csv_set(_a_styles)):
                return False
            # 2026-11-19: whose songs they play. Deliberately NOT the same
            # rule as styles above: `repertoire_overlaps` also passes an
            # artist who has not answered yet, because this field is new
            # and every existing artist has it NULL. Excluding them from
            # blasts over a box they have never seen is the worse failure
            # -- a venue asking for covers would rather hear from an act
            # that has not said than from nobody at all.
            _sr = _slot.get("repertoire") or gig.get("repertoire")
            if not _repertoire_overlaps(_sr, _a_rep):
                return False
        _req = _slot.get("requires_equipment")
        if _req in (1, True, "1", "true", "True") and not _a_has_equip:
            return False
        return True

    # 2026-08-10: when the owning window has waive_frequency=OFF,
    # preferred artists currently inside their frequency window at this
    # venue CANNOT book this gig anyway (the freq gate would reject
    # them). Filtering them out here means they don't get an email they
    # can't act on. When waive_frequency=ON, everyone can book, so no
    # filter needed. Pre-load the venue default once; per-artist
    # override still checked in the loop.
    _venue_default_freq_days = 0
    if not waive_freq_own:
        _vfd_row = db.execute(
            text("SELECT COALESCE(artist_frequency_days, 0) as fd FROM venues WHERE id = :vid"),
            {"vid": venue_id}
        ).mappings().first()
        _venue_default_freq_days = int((_vfd_row or {}).get("fd") or 0)

    def _artist_under_freq_limit(artist_id_local):
        """Returns True when this artist has a booked slot at this
        venue within the freq-days window of the gig's date, so they
        should be filtered out when waive_frequency is OFF."""
        # Per-artist override wins over venue default.
        _fd_row = db.execute(
            text("""SELECT COALESCE(pa.frequency_days_override, v.artist_frequency_days) as fd
                    FROM preferred_artists pa
                    JOIN venues v ON v.id = pa.venue_id
                    WHERE pa.venue_id = :vid AND pa.artist_id = :aid"""),
            {"vid": venue_id, "aid": artist_id_local}
        ).mappings().first()
        _fd = int((_fd_row or {}).get("fd") or _venue_default_freq_days or 0)
        if _fd <= 0:
            return False
        _close = db.execute(text("""
            SELECT g2.date FROM gigs g2
            JOIN gig_slots gs2 ON gs2.gig_id = g2.id AND gs2.artist_id = :aid
            WHERE g2.venue_id = :vid AND g2.id != :gid
              AND gs2.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
            ORDER BY ABS(JULIANDAY(g2.date) - JULIANDAY(:d)) LIMIT 1
        """), {"vid": venue_id, "aid": artist_id_local, "gid": gig_id,
               "d": str(gig["date"])[:10]}).mappings().first()
        if not _close:
            return False
        try:
            from datetime import datetime as _dt_fq
            _d1 = _dt_fq.strptime(str(gig["date"])[:10], "%Y-%m-%d")
            _d2 = _dt_fq.strptime(str(_close["date"])[:10], "%Y-%m-%d")
            return abs((_d1 - _d2).days) <= _fd
        except Exception:
            return False

    # WHERE A DEMO VENUE'S BLAST ACTUALLY GETS DELIVERED (2026-12-04).
    #
    # Both halves of this function build their own MIME and call
    # `_smtp_send` directly, so neither ever passed the one check that
    # asks whose venue this is. `services/demo_mail` has existed since
    # 2026-11-12 for exactly this -- the owner's rule, verbatim: *"only
    # admin user gets emails from these sites"* -- and it was wired into
    # the venue-fired reminder, the Email Center blast and the recipient
    # dialog, and into neither blast here.
    #
    # The cost was real, not theoretical. 2026-12-04 04:16, a cancel on
    # gig 632 at Venue Demo (`is_test = 1`): the preferred half happened
    # to reach only the owner's own two acts, and the radius half mailed
    # a real musician in Los Angeles a "last-minute gig available near
    # you" about a venue that does not exist. The two guards that DO
    # cover this elsewhere are `is_test` exclusion in the scheduler
    # sweeps and the digest, and this redirect in the three senders
    # above -- a cancellation blast is on neither list.
    #
    # Resolved ONCE, here, and read by both loops: the radius send sits
    # two hundred lines below the preferred one, and a second lookup
    # down there is the half-fix this kind of split invites. Deliberately
    # NOT a recipient filter -- recipient resolution stays honest, so the
    # counts and the log still name the artists in range and the owner
    # can read what would have gone out. Delivery is what changes.
    #
    # `False` means demo venue with no admin address: send NOTHING rather
    # than fall through to the real list. That is the one direction this
    # may not fail.
    from backend.services import demo_mail as _blast_demo
    _blast_to = _blast_demo.redirect_for_venue(db, venue_id)
    if _blast_to is False:
        logger.error("[BLAST] venue %s is a demo and there is no admin "
                     "address to redirect to - sending nothing", venue_id)
        return
    if _blast_to:
        logger.info("[BLAST] venue %s is a demo - delivering to %s instead "
                    "of the artists named", venue_id, _blast_to)

    sent_count = 0
    for artist in artists:
        # Match artist type — accepted types include gig-level + any
        # open slot type. Skip if artist has no type set, OR if their
        # type isn't in the accepted set.
        if not artist["artist_type"]:
            logger.info(f"[BLAST] Skipping {artist['name']}: artist has no type set")
            continue
        if _accepted_types_blast and artist["artist_type"].strip().lower() not in _accepted_types_blast:
            logger.info(f"[BLAST] Skipping {artist['name']}: type mismatch (accepted={_accepted_types_blast}, artist={artist['artist_type']})")
            continue
        # Jul 1 2026: band_formats + styles + equipment overlap filter.
        if _cb_open_slots:
            if not any(_cb_slot_matches(artist["artist_type"], artist.get("band_formats"),
                                          artist.get("styles"),
                                          bool(artist.get("has_own_equipment")), s,
                                          artist.get("repertoire"))
                        for s in _cb_open_slots):
                logger.info(f"[BLAST] Skipping {artist['name']}: no open slot matches band_formats/styles/repertoire/equipment")
                continue
        else:
            _sf = _cb_csv_set(gig.get("band_formats"))
            if _sf and not (_sf & _cb_csv_set(artist.get("band_formats"))):
                logger.info(f"[BLAST] Skipping {artist['name']}: band_formats mismatch (gig-level)")
                continue
            _ss = _cb_csv_set(gig.get("styles"))
            if _ss and not (_ss & _cb_csv_set(artist.get("styles"))):
                logger.info(f"[BLAST] Skipping {artist['name']}: styles mismatch (gig-level)")
                continue
            if not _repertoire_overlaps(gig.get("repertoire"),
                                        artist.get("repertoire")):
                logger.info(f"[BLAST] Skipping {artist['name']}: repertoire mismatch (gig-level)")
                continue

        # 2026-08-10: skip preferred artists who couldn't book anyway.
        # When the owning window has waive_frequency=OFF and this artist
        # is currently inside the venue's frequency window, they'd be
        # rejected at the book gate — sending them an email they can't
        # act on is worse than not sending. Skip silently.
        if not waive_freq_own and _artist_under_freq_limit(artist["id"]):
            logger.info(f"[BLAST] Skipping {artist['name']}: inside freq window at this venue and window's waive_frequency is off")
            continue

        # Check email preference — only skip if explicitly disabled
        pref = db.execute(text(
            "SELECT enabled FROM email_preferences WHERE user_id = :uid AND notification_type = 'cancelled_gig_preferred_blast'"
        ), {"uid": artist["user_id"]}).mappings().first()
        if pref and not pref["enabled"]:
            logger.info(f"[BLAST] Skipping {artist['name']}: opted out of this notification type")
            continue

        variables = {
            **_blast_mode_vars,
            "artist_name": artist["name"],
            "artist_id": str(artist["id"]),
            "venue_name": gig["venue_name"],
            "date": format_email_date(gig["date"]),
            "start_time": format_time_12hr(gig["start_time"]),
            "end_time":   format_time_12hr(gig["end_time"]),
            # FIX (May 2026): use {:,.2f} so $200 displays as "200.00" not "200.0".
            # The template wraps with "$" prefix so we just format the number.
            "pay": f"{_get_effective_pay_for_artist(db, gig_id, venue_id, artist['id'], float(gig['pay'] or 0)):,.2f}",
            "artist_type": gig["artist_type"] or "",
            "title": gig["title"] or "",
            "band_formats": ", ".join(x.strip() for x in (gig["band_formats"] or "").split(",") if x.strip()),
            "styles": ", ".join(x.strip() for x in (gig["styles"] or "").split(",") if x.strip()),
            "city": gig["city"] or "",
            "state": gig["state"] or "",
            "gig_id": str(gig_id),
            "blast_token": blast_token,
            # 2026-08-10: template conditionally shows the "frequency waived"
            # sentence only when the owning open-gig window actually has
            # waive_frequency enabled. Previously the "no frequency
            # limitation" language was hardcoded, which confused artists
            # who wouldn't have hit a freq conflict anyway. "1" is truthy;
            # empty string is falsy for render_template's {{#var}}...{{/var}}.
            # AND-ed with the mode (2026-11-21). The sentence this flag
            # unwraps is "...so you can book even inside your usual
            # frequency window", which is now its own sibling section
            # rather than nested inside {{#artist_books}} -- both
            # renderers do a single pass over {{#k}}...{{/k}}, so a
            # nested section would have been delivered as literal
            # {{#waive_frequency}} text. Flat sections mean this one
            # needs the mode applied here instead.
            "waive_frequency": ("1" if (waive_freq_own
                                        and _blast_mode_vars.get("artist_books"))
                                else ""),
            # Venue detail fields
            "venue_address":        _venue_address,
            "venue_address_link":   _venue_address_link,
            "venue_capacity":  _venue_capacity,
            "arrival_info":    _arrival_info,
            "stage_info":      _stage_info,
            "sound_info":      _sound_info,
            "engineer_info":   _engineer_info,
            "lighting_info":   _lighting_info,
            "bar_tab":         _bar_tab,
            "food_tab":        _food_tab,
            "notes_to_artist": gig.get("notes") or "",
            "slots_html":      _build_artist_slots_html(artist["id"]),
            "title":           gig.get("title") or "",
        }
        subject = render(tpl["subject"], variables)
        body    = render(tpl["body"], variables)

        try:
            msg = MIMEMultipart("alternative")
            msg["From"] = smtp_from
            # `_blast_to` is set only for a demo venue; the subject then
            # names who it was really for, so a redirected inbox reads as
            # a list rather than a pile of identical messages.
            msg["To"]   = _blast_to or artist["email"]
            msg["Subject"] = (
                _blast_demo.label(artist.get("name"), artist.get("email"))
                + subject) if _blast_to else subject
            # These are unsolicited notices about a gig the artist never
            # asked about — exactly the class of mail Gmail and Yahoo
            # require an unsubscribe on. The blasts build their own MIME,
            # so they never passed through EmailService, which was the
            # only place that added it.
            from backend.email_service import decorate_unsubscribe
            body = decorate_unsubscribe(msg, body, artist.get("user_id"),
                                        "cancelled_gig_preferred_blast", smtp_from)
            msg.attach(MIMEText(body, "html"))
            # Shared transport (Zoho HTTPS API in prod; DO blocks outbound SMTP).
            from backend.email_service import _smtp_send
            # Filed in `email_log` under the template it was rendered from;
            # the blasts logged NULL until 2026-12-28.
            _smtp_send(smtp_server, smtp_port, smtp_user, smtp_pass, msg,
                       template_key="cancelled_gig_preferred_blast")
            logger.info(f"[BLAST] ✅ Sent to {artist['name']} <{artist['email']}>")
            sent_count += 1
        except Exception as e:
            logger.error(f"[BLAST] ❌ Failed to send to {artist['email']}: {e}")

    logger.info(f"[BLAST] Done (preferred) — sent to {sent_count}/{len(artists)} preferred artists for gig {gig_id}")

    # ── Radius blast: non-preferred artists within radius ──────────────────
    # Jul 2026: gated by the OWNING WINDOW's cancel_notify_all_enabled +
    # cancel_notify_all_radius (already loaded above as blast_all_en / blast_all_mi).
    # Was previously reading the legacy `radius_blast` row — which meant the new
    # per-window UI toggle was silently ignored and a brand-new venue (no legacy
    # row) fired non-preferred blasts on every cancellation regardless of intent.
    if not blast_all_en:
        logger.info(f"[BLAST] Owning window has cancel_notify_all_enabled=0 — skipping radius blast")
        return

    radius_miles = blast_all_mi

    # Get venue coordinates
    venue_coords = db.execute(
        text("SELECT latitude, longitude FROM venues WHERE id = :vid"),
        {"vid": venue_id}
    ).mappings().first()

    if not venue_coords or not venue_coords["latitude"] or not venue_coords["longitude"]:
        logger.info(f"[BLAST] Venue {venue_id} has no coordinates — skipping radius blast")
        return

    vlat, vlon = venue_coords["latitude"], venue_coords["longitude"]

    # Get IDs of preferred artists already emailed — don't double-send
    preferred_ids = {a["id"] for a in artists}

    # Load radius blast template
    radius_tpl = db.execute(text(
        "SELECT subject, body FROM email_templates WHERE template_key = 'cancelled_gig_radius_blast' LIMIT 1"
    )).mappings().first()
    if not radius_tpl:
        logger.warning(f"[BLAST] No 'cancelled_gig_radius_blast' template found — skipping radius blast")
        return

    # Bounding-box pre-filter in SQL — eliminates ~99% of rows before Python haversine.
    # 1 degree lat  ≈ 69 miles;  1 degree lon ≈ 69 * cos(lat) miles
    import math
    lat_delta = radius_miles / 69.0
    lon_delta = radius_miles / (69.0 * math.cos(math.radians(vlat))) if vlat else lat_delta

    lat_min, lat_max = vlat - lat_delta, vlat + lat_delta
    lon_min, lon_max = vlon - lon_delta, vlon + lon_delta

    candidate_artists = db.execute(text("""
        SELECT a.id, a.name, a.artist_type, a.latitude, a.longitude, u.email, u.id as user_id,
               a.band_formats, a.styles, a.repertoire,
               COALESCE(a.has_own_equipment, 0) as has_own_equipment
        FROM artists a
        JOIN users u ON u.id = a.user_id
        WHERE a.deleted_at IS NULL
          AND a.latitude  BETWEEN :lat_min AND :lat_max
          AND a.longitude BETWEEN :lon_min AND :lon_max
          AND a.latitude  IS NOT NULL
          AND a.longitude IS NOT NULL
          AND a.id NOT IN (
              SELECT artist_id FROM venue_artist_bans WHERE venue_id = :vid
          )
          AND a.id NOT IN (
              SELECT artist_id FROM gig_waitlist
              WHERE gig_id = :gid AND offer_declined = 1
          )
          -- An artist who answered "can't play that night" from a reminder
          -- email never hears about this gig again, from any path. See
          -- backend/services/gig_reminders.py.
          AND a.id NOT IN (
              SELECT artist_id FROM gig_artist_declines WHERE gig_id = :gid
          )
          AND a.id NOT IN (
              -- Audit fix (May 2026 part 6): include awaiting_venue_contract +
              -- pending_venue_approval so an artist who already signed (or is
              -- pending venue approval) on one slot isn't blasted as a candidate
              -- for another slot on the same gig.
              SELECT artist_id FROM gig_slots
              WHERE gig_id = :gid
                AND status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                AND artist_id IS NOT NULL
          )
          AND (:excl_aid IS NULL OR a.id != :excl_aid)
          AND a.id NOT IN (
              -- Audit fix (May 2026 part 9): exclude every artist who has cancelled a slot
              -- on this gig, not just the most recent — see gig_cancelled_artists in db.py.
              -- 2026-12-24: the venue-cancelled direction is NOT excluded; the
              -- sibling clause in the preferred blast above carries the whole
              -- reason, and tests/test_a_venue_can_ask_again.py requires the
              -- two to agree.
              SELECT artist_id FROM gig_cancelled_artists
               WHERE gig_id = :gid
                 AND COALESCE(cancelled_by, '') != 'venue'
          )
          -- 2026-10-05: artist-level blackouts are gone. Skip the band only when
          -- NO member is free: a four-piece missing its drummer is still a
          -- trio, and suppressing the offer took that decision away from them.
          AND NOT (
    EXISTS (
        SELECT 1 FROM (
            SELECT user_id FROM artists WHERE id = a.id AND user_id IS NOT NULL
            UNION
            SELECT user_id FROM entity_users
            WHERE entity_type = 'artist' AND entity_id = a.id
        ) _any_m
    )
    AND NOT EXISTS (
        SELECT 1 FROM (
            SELECT user_id FROM artists WHERE id = a.id AND user_id IS NOT NULL
            UNION
            SELECT user_id FROM entity_users
            WHERE entity_type = 'artist' AND entity_id = a.id
        ) _free_m
        WHERE NOT EXISTS (
            SELECT 1 FROM member_days_off d
            WHERE d.user_id = _free_m.user_id
              AND (d.artist_id = 0 OR d.artist_id = a.id)
              AND date(d.day) = date(:gdate)
        )
    )
          )
    """), {
        "lat_min": lat_min, "lat_max": lat_max,
        "lon_min": lon_min, "lon_max": lon_max,
        "vid": venue_id, "gid": gig_id, "excl_aid": exclude_artist_id,
        "gdate": str(gig_date)[:10],
    }).mappings().all()

    radius_sent = 0
    for ra in candidate_artists:
        # Skip preferred artists — they already got the preferred blast
        if ra["id"] in preferred_ids:
            continue

        # FIX (Jul 2026): Artist type match — accepted set is gig-level
        # OR any open slot's type (handles multi-slot mixed gigs).
        # Reuses _accepted_types_blast computed at the top of this fn.
        if not ra["artist_type"]:
            continue
        if _accepted_types_blast and ra["artist_type"].strip().lower() not in _accepted_types_blast:
            continue
        # Jul 1 2026: band_formats + styles + equipment overlap filter.
        # Reuses the _cb_open_slots + _cb_slot_matches helpers from the
        # preferred branch above.
        if _cb_open_slots:
            if not any(_cb_slot_matches(ra["artist_type"], ra.get("band_formats"),
                                          ra.get("styles"),
                                          bool(ra.get("has_own_equipment")), s,
                                          ra.get("repertoire"))
                        for s in _cb_open_slots):
                continue
        else:
            _sf = _cb_csv_set(gig.get("band_formats"))
            if _sf and not (_sf & _cb_csv_set(ra.get("band_formats"))):
                continue
            _ss = _cb_csv_set(gig.get("styles"))
            if _ss and not (_ss & _cb_csv_set(ra.get("styles"))):
                continue
            if not _repertoire_overlaps(gig.get("repertoire"),
                                        ra.get("repertoire")):
                continue

        # Precise haversine check on the small candidate set
        R = 3958.8
        lat1, lon1 = math.radians(vlat), math.radians(vlon)
        lat2, lon2 = math.radians(ra["latitude"]), math.radians(ra["longitude"])
        dlat, dlon = lat2 - lat1, lon2 - lon1
        a_val = math.sin(dlat/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(dlon/2)**2
        dist = R * 2 * math.asin(math.sqrt(a_val))
        if dist > radius_miles:
            continue

        # Check email preference
        pref = db.execute(text(
            "SELECT enabled FROM email_preferences WHERE user_id = :uid AND notification_type = 'cancelled_gig_radius_blast'"
        ), {"uid": ra["user_id"]}).mappings().first()
        if pref and not pref["enabled"]:
            continue

        variables = {
            **_blast_mode_vars,
            "artist_name":    ra["name"],
            "artist_id":      str(ra["id"]),
            "venue_name":     gig["venue_name"],
            "date":           format_email_date(gig["date"]),
            "start_time":     format_time_12hr(gig["start_time"]),
            "end_time":       format_time_12hr(gig["end_time"]),
            # FIX (May 2026): use {:,.2f} for proper $XX.XX formatting (was showing $200.0)
            "pay":            f"{_get_effective_pay_for_artist(db, gig_id, venue_id, ra['id'], float(gig['pay'] or 0)):,.2f}",
            "artist_type":    gig["artist_type"] or "",
            "city":           gig["city"] or "",
            "state":          gig["state"] or "",
            "radius_miles":   str(radius_miles),
            "gig_id":         str(gig_id),
            "blast_token":    blast_token,
            "venue_address":      _venue_address,
            "venue_address_link": _venue_address_link,
            "venue_capacity": _venue_capacity,
            "arrival_info":   _arrival_info,
            "stage_info":     _stage_info,
            "sound_info":     _sound_info,
            "engineer_info":  _engineer_info,
            "lighting_info":  _lighting_info,
            "bar_tab":        _bar_tab,
            "food_tab":       _food_tab,
            "notes_to_artist": gig.get("notes") or "",
            "slots_html":      _build_artist_slots_html(ra["id"]),
            "title":           gig.get("title") or "",
        }
        subject = render(radius_tpl["subject"], variables)
        body    = render(radius_tpl["body"], variables)

        try:
            msg = MIMEMultipart("alternative")
            msg["From"]    = smtp_from
            msg["To"]      = _blast_to or ra["email"]
            msg["Subject"] = (
                _blast_demo.label(ra.get("name"), ra.get("email"))
                + subject) if _blast_to else subject
            from backend.email_service import decorate_unsubscribe
            body = decorate_unsubscribe(msg, body, ra.get("user_id"),
                                        "cancelled_gig_radius_blast", smtp_from)
            msg.attach(MIMEText(body, "html"))
            # Shared transport (Zoho HTTPS API in prod; DO blocks outbound SMTP).
            from backend.email_service import _smtp_send
            # Filed in `email_log` under the template it was rendered from;
            # the blasts logged NULL until 2026-12-28.
            _smtp_send(smtp_server, smtp_port, smtp_user, smtp_pass, msg,
                       template_key="cancelled_gig_radius_blast")
            logger.info(f"[BLAST] ✅ Radius sent to {ra['name']} <{ra['email']}> ({dist:.1f}mi away)")
            radius_sent += 1
        except Exception as e:
            logger.error(f"[BLAST] ❌ Radius failed to send to {ra['email']}: {e}")

    logger.info(f"[BLAST] Done (radius) — sent to {radius_sent} non-preferred artists within {radius_miles}mi for gig {gig_id}")

    # 2026-08-24: log a cancelled_blast row so the startup DB cleanup at
    # db.py:2081 doesn't wipe the blast token+frequency_exempt on the
    # next API restart. That cleanup treats "no radius_blast / cancelled_
    # blast log row = not a blast gig" and would nuke perfectly valid
    # blast state — which is exactly what happened for gig 591 today.
    # Idempotent: unique(gig_id, notification_key) means the second call
    # for the same gig collides harmlessly (caught in except below).
    try:
        db.execute(text("""
            INSERT INTO gig_email_log (gig_id, venue_id, notification_key, sent_at, recipient_count)
            VALUES (:gid, :vid, 'cancelled_blast', CURRENT_TIMESTAMP, :rc)
        """), {"gid": gig_id, "vid": venue_id, "rc": (sent_count + radius_sent)})
        db.commit()
    except Exception:
        # unique(gig_id, key) collision → row already there, safe to ignore
        try: db.rollback()
        except Exception: pass

    # And a row with a timestamp, which gig_email_log cannot give us: it is
    # UNIQUE(gig_id, notification_key), so after the first cancellation its
    # sent_at never moves again. The cooldown above needs the real history,
    # and logging it here also means a venue's manual "Remind Artists"
    # respects the fact that these artists were just emailed — the two
    # systems share one frequency budget rather than taking turns.
    try:
        _log_gig_blast(db, gig_id, venue_id, None, "both",
                       sent_count + radius_sent, source="cancellation")
    except Exception as _e:
        logger.warning(f"[BLAST] reminder-log write failed for gig {gig_id}: {_e}")


@router.post("/api/gigs/{gig_id}/new-gig-blast")
@limiter.limit("10/minute")
def new_gig_blast(request: Request, gig_id: int, data: dict = None, user=Depends(get_current_user), db=Depends(get_db)):
    """Sets radius_blast_token so the calendar blinks. Actual emails sent via /batch-blast.
    Audit fix (May 2026 part 8): rate-limited 10/min so a click-loop doesn't spam blast tokens."""
    import secrets as _secrets
    from backend.utils import check_venue_access
    if data is None:
        data = {}
    gig = db.execute(text("SELECT venue_id, status FROM gigs WHERE id = :gid"), {"gid": gig_id}).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, gig["venue_id"], user.id)
    from backend.services.venue_suspension import block_if_suspended
    block_if_suspended(db, gig["venue_id"], "blast artists")
    # This endpoint sends no mail -- it sets the token `/batch-blast`
    # reads -- but refusing HERE tells the venue at the first gesture
    # rather than letting it arm a blast that the sender will refuse.
    try:
        from backend.services.gig_visibility import venue_is_live as _gv_vil
        _nb_live = _gv_vil(db, gig["venue_id"])
    except Exception as _nb_err:
        logger.warning("[BLAST] live check fell open for venue %s: %s",
                       gig["venue_id"], _nb_err)
        _nb_live = True
    if not _nb_live:
        raise HTTPException(
            409, "Your venue is not live on GigsFill yet, so artists "
                 "cannot see this date. Switch your venue live under "
                 "Settings and you can blast it.")
    if gig["status"] != "open":
        raise HTTPException(400, "Gig is not open")
    blast_token = _secrets.token_urlsafe(32)
    db.execute(text("UPDATE gigs SET radius_blast_token = :token, frequency_exempt = 1 WHERE id = :gid"),
               {"token": blast_token, "gid": gig_id})
    db.commit()
    return {"ok": True, "sent": 0}


@router.post("/api/venues/{venue_id}/batch-blast")
@limiter.limit("4/minute")
def batch_blast(request: Request, venue_id: int, data: dict, background_tasks: BackgroundTasks,
                user=Depends(get_current_user), db=Depends(get_db)):
    """
    Send one combined email per artist listing all their relevant new gig dates.
    data: {
      gigs: [{id, blast_preferred, blast_all, blast_radius}]
    }

    Audit fix (May 2026 part 8): rate-limited 4/minute per venue. Previously
    unthrottled — a double-click or buggy client could fan out 200+ emails per
    second to artists in the radius. The frontend only fires this once per
    bulk-create, but defense-in-depth.
    """
    import secrets as _secrets, smtplib, re as _re
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart
    from backend.utils import check_venue_access
    from backend.services.email_dispatch import format_email_date, format_time_12hr
    from backend.services.email_dispatch import _fetch_venue_detail_vars

    check_venue_access(db, venue_id, user.id)
    from backend.services.venue_suspension import block_if_suspended
    block_if_suspended(db, venue_id, "blast artists")
    # 2026-11-24, the owner: *"makeing sure if a venue is Hidden, that
    # all the blasts don't go out regarding gigs etc...no artists should
    # get notifications about anything until venue is active."*
    #
    # Refused rather than silently dropped, because this one is a button
    # the venue just pressed and an endpoint that answers "ok, sent 0"
    # teaches them the blast is broken. The sweeps drop silently because
    # nobody is watching them.
    #
    # Falls OPEN on a lookup error, like `block_if_suspended` above it.
    try:
        from backend.services.gig_visibility import venue_is_live as _gv_vil
        _is_live = _gv_vil(db, venue_id)
    except Exception as _live_err:
        logger.warning("[BATCH_BLAST] live check fell open for venue %s: %s",
                       venue_id, _live_err)
        _is_live = True
    if not _is_live:
        raise HTTPException(
            409, "Your venue is not live on GigsFill yet, so artists "
                 "cannot see these dates \u2014 a blast would link them to "
                 "a page they cannot open. Switch your venue live under "
                 "Settings and you can blast these dates.")
    gig_requests = data.get("gigs", [])
    if not gig_requests:
        logger.warning("[BATCH_BLAST] No gig_requests received")
        return {"ok": True, "sent": 0}

    # Load SMTP
    smtp_rows = db.execute(text(
        "SELECT setting_key, setting_value FROM platform_settings WHERE setting_key LIKE '%smtp%' OR setting_key LIKE '%email%'"
    )).mappings().all()
    smtp = {r["setting_key"]: r["setting_value"] for r in smtp_rows}
    smtp_user = smtp.get("platform_email") or smtp.get("smtp_email") or ""
    smtp_pass = smtp.get("platform_email_password") or smtp.get("smtp_password") or ""
    # 2026-11-15: transport-aware, like email_service.py:440 and
    # scheduler.py:332. This path sends through
    # email_service._smtp_send, which uses the Zoho Mail HTTPS API
    # (OAuth from .env) and never reads this password -- so
    # requiring it here meant a blank `platform_email_password`,
    # which is the correct production state, skipped the send and
    # logged one INFO line. See the 2026-10-13/14 outage.
    if not smtp_user or (_needs_pw() and not smtp_pass):
            return {"ok": True, "sent": 0, "note": "SMTP not configured"}
    smtp_server = smtp.get("platform_smtp_server") or "smtp.gmail.com"
    smtp_port   = int(smtp.get("platform_smtp_port") or 587)
    smtp_from_name = smtp.get("platform_email_from_name") or ""
    from email.utils import formataddr as _formataddr
    smtp_from = _formataddr((smtp_from_name, smtp_user)) if smtp_from_name else smtp_user

    # Load template — try new batch template first, fall back to preferred blast template
    tpl = db.execute(text(
        "SELECT subject, body FROM email_templates WHERE template_key = 'new_gigs_batch_blast' LIMIT 1"
    )).mappings().first()
    if not tpl:
        # Fallback to existing preferred blast template
        tpl = db.execute(text(
            "SELECT subject, body FROM email_templates WHERE template_key = 'cancelled_gig_preferred_blast' LIMIT 1"
        )).mappings().first()
    if not tpl:
        logger.error("[BATCH_BLAST] No email template found — run email_templates migration")
        return {"ok": True, "sent": 0, "note": "Template not found"}

    # Load venue info
    venue = db.execute(text(
        "SELECT id, venue_name, latitude, longitude FROM venues WHERE id = :vid"
    ), {"vid": venue_id}).mappings().first()
    if not venue:
        raise HTTPException(404, "Venue not found")

    base_url = db.execute(text(
        "SELECT setting_value FROM platform_settings WHERE setting_key = 'site_url'"
    )).scalar() or "https://gigsfill.com"

    venue_vars = _fetch_venue_detail_vars(db, venue_id)
    booking_url = f"{base_url}/app/artist-book-gigs.html"

    # How this venue fills its dates, for the template's wording. One
    # lookup for the whole fan-out. Both keys always present: a section
    # whose variable is missing renders empty, so omitting `artist_books`
    # would delete the sentence it wraps for every ordinary venue.
    _bb_mode_vars = _booking_mode.booking_vars(db, venue_id)

    # A blast email lists SEVERAL dates under one venue-detail block, so
    # there is no single gig to resolve the room spec against -- the block
    # describes the room, and `venue_vars` above is right for that. But a
    # venue blasting ONE new gig is the common case, and there the gig's own
    # "this gig differs from my usual setup" answers are the truthful ones.
    # Memoised per gig: a blast fans out to every artist in the radius and
    # must not re-query the spec for each of them.
    _spec_cache = {}

    def _venue_vars_for(gig_subset):
        if not gig_subset or len(gig_subset) != 1:
            return venue_vars
        _gid = (gig_subset[0] or {}).get("id")
        if not _gid:
            return venue_vars
        if _gid not in _spec_cache:
            _spec_cache[_gid] = _fetch_venue_detail_vars(
                db, venue_id, gig_id=_gid) or venue_vars
        return _spec_cache[_gid]

    # Build per-gig info and set blast tokens
    # Venue-local today, for the past-date guard below. Venue rather than
    # platform for the same reason the cancellation blast uses it: a venue
    # a few timezones over would otherwise be told its gig is yesterday's
    # while it is still tonight's.
    try:
        import pytz as _bb_pytz
        from backend.utils import get_venue_timezone_str as _bb_tz
        _bb_today = datetime.now(_bb_pytz.timezone(_bb_tz(db, int(venue_id)))).strftime("%Y-%m-%d")
    except Exception:
        _bb_today = datetime.now().strftime("%Y-%m-%d")
    gig_infos = []
    for gr in gig_requests:
        gig_id = gr.get("id")
        gig = db.execute(text("""
            SELECT g.id, g.date, g.start_time, g.end_time, g.pay, g.title,
                   g.artist_type, g.band_formats, g.styles, g.repertoire,
                   g.notes, g.status,
                   -- The ladder, same omission and same template as
                   -- `fire_cancelled_gig_blast` (2026-12-04). The BATCH blast
                   -- sends `cancelled_gig_preferred_blast` too, so fixing one
                   -- sender and not the other leaves the same email quoting
                   -- the flat figure down the other road -- which is the
                   -- shape of half the entries in CLAUDE.md.
                   g.pay_solo, g.pay_duo, g.pay_trio, g.pay_full_band
            FROM gigs g WHERE g.id = :gid AND g.venue_id = :vid
        """), {"gid": gig_id, "vid": venue_id}).mappings().first()
        # `status='open'` alone does not mean "still fillable": a gig
        # nobody booked keeps that status until the scheduler prunes it
        # two days after the date. Without the date check this endpoint
        # would happily email every artist in range about a night that
        # has already been and gone. (2026-10-12)
        if gig and str(gig["date"])[:10] < _bb_today:
            logger.info(f"[BATCH_BLAST] gig {gig_id} is in the past ({gig['date']}) — skipped")
            continue
        if not gig or gig["status"] != "open":
            continue
        # Only set blast token if venue actually chose to blast this gig
        do_blast = gr.get("blast_preferred", False) or gr.get("blast_all", False)
        if do_blast:
            blast_token = _secrets.token_urlsafe(32)
            db.execute(text("UPDATE gigs SET radius_blast_token = :tok, frequency_exempt = 1 WHERE id = :gid"),
                       {"tok": blast_token, "gid": gig_id})
        gig_infos.append({
            "id": gig_id,
            "date": gig["date"],
            "start_time": gig["start_time"],
            "end_time": gig["end_time"],
            "pay": gig["pay"],
            "title": gig["title"],
            "artist_type": gig["artist_type"],
            "band_formats": gig["band_formats"],
            "styles": gig["styles"],
            "notes": gig["notes"],
            "blast_preferred": gr.get("blast_preferred", True),
            "blast_all": gr.get("blast_all", False),
            "blast_radius": int(gr.get("blast_radius", 20)),
        })
    db.commit()

    if not gig_infos:
            return {"ok": True, "sent": 0}

    def _render(s, vars_):
        def _block(m):
            k = m.group(1); inner = m.group(2)
            return inner if vars_.get(k) else ""
        s = _re.sub(r'\{\{#(\w+)\}\}(.*?)\{\{/\1\}\}', _block, s, flags=_re.DOTALL)
        for k, v in vars_.items():
            s = s.replace("{{" + k + "}}", str(v or ""))
        return s

    def _row(label, val, color="#111827", weight="500", indent=0):
        # indent = left padding (px) on the label cell, creating the
        # Date → Slot → slot-fields visual hierarchy in the email. The
        # label column width shrinks as indent grows so the value column
        # doesn't drift too far right. (May 2026 part 10d formatting fix.)
        lpad = f"padding:5px 0 5px {indent}px;" if indent else "padding:5px 0;"
        lw = max(70, 120 - indent)
        return (f'<tr><td style="{lpad}font-size:13px;color:#6b7280;'
                f'width:{lw}px;vertical-align:top;">{label}</td>'
                f'<td style="padding:5px 0;font-size:13px;color:{color};'
                f'font-weight:{weight};vertical-align:top;">{val}</td></tr>')

    def _build_gigs_html(gig_subset, pay_overrides=None):
        """pay_overrides: optional dict of {gig_id: effective_pay_float}

        FIX (May 15 2026): mirror the per-slot rendering used by
        scheduler.py:_build_slots_html_for_scheduler (the helper that
        powers the open_gig_*w / open_gig_36h blast emails). For
        multi-slot gigs, each slot can have its own artist_type, lineup,
        styles, and pay — show all of them stacked per slot with a
        separator between slots, then a thicker separator between gigs.
        Single-slot gigs render exactly as before.
        """
        slot_sep = '<tr><td colspan="2" style="padding:4px 0;border-top:1px solid #e5e7eb;"></td></tr>'
        gig_sep  = '<tr><td colspan="2" style="padding:8px 0;border-top:1px solid #fde68a;"></td></tr>'

        def _commas(s):
            return ', '.join(x.strip() for x in (s or '').split(',') if x.strip())

        # Door-deal aware pay formatter. For slots with deal_type='door'
        # this returns "$10.00 guarantee + 50% of door"; for flat slots
        # the legacy "$15.00" format. Mirrors what the scheduler blast
        # builder does in _build_slots_html_for_scheduler — both blast
        # paths need the same door-aware output for consistency.
        from backend.services.email_dispatch import format_pay_summary_with_sign as _door_pay_fmt
        # One formatter, three states (2026-11-20). This returned "$abc"
        # for anything unparseable and "$0.00" for an absent figure.
        # Imported locally: this module binds `_gp` inside the functions
        # that use it, not at module scope, and `tests/test_no_undefined_
        # names.py` caught the four references this left dangling.
        from backend.services import gig_pay as _gp
        _fmt_pay = _gp.pay_text

        parts = []
        for i, g in enumerate(gig_subset):
            if i > 0:
                parts.append(gig_sep)

            # Pull this gig's open slots with their per-slot artist_type,
            # band_formats, styles, and pay. status='open' only — booked
            # slots aren't bookable so they're omitted from the email.
            slots = db.execute(
                text("""SELECT start_time, end_time, pay, artist_type,
                               band_formats, styles,
                               deal_type, door_pct, guarantee_cents,
                               pay_solo, pay_duo, pay_trio, pay_full_band
                        FROM gig_slots
                        WHERE gig_id = :gid AND status = 'open'
                        ORDER BY slot_number ASC"""),
                {"gid": g["id"]}
            ).mappings().all()

            # Indentation hierarchy (May 2026 part 10d):
            #   Date / Event  → base (indent 0)
            #   Slot N header  → indent 16px under Date
            #   slot fields    → indent 32px under Slot header
            # Single-slot gigs put their fields at indent 16 (one level under
            # Date) since there's no Slot header to nest beneath.
            parts.append(_row("Date", format_email_date(g["date"]), "#d97706", "700"))
            if g.get("title"):
                parts.append(_row("Event", g["title"]))

            override_pay = (pay_overrides or {}).get(g["id"])

            if slots:
                _multi = len(slots) > 1
                field_indent = 32 if _multi else 16
                for j, sl in enumerate(slots):
                    if j > 0:
                        parts.append(slot_sep)
                    if _multi:
                        # Slot N header row, full-width, indented one level under Date.
                        parts.append(
                            '<tr><td colspan="2" style="padding:8px 0 4px 16px;font-size:14px;'
                            'color:#7c6bff;font-weight:700;">'
                            f"Slot {j + 1}"
                            '</td></tr>'
                        )
                    t = format_time_12hr(sl["start_time"] or "")
                    if sl.get("end_time"):
                        t += " – " + format_time_12hr(sl["end_time"])
                    parts.append(_row("Time", t, indent=field_indent))
                    # Door-aware Pay row. When this slot is a door
                    # split (deal_type='door' with non-zero terms), render
                    # "$X guarantee + Y% of door". Otherwise fall back to
                    # flat formatting + the preferred-artist override.
                    if (sl.get("deal_type") or "").lower() == "door":
                        pay_str = _door_pay_fmt({
                            "pay": sl.get("pay"),
                            "deal_type": sl.get("deal_type"),
                            "door_pct": sl.get("door_pct"),
                            "guarantee_cents": sl.get("guarantee_cents"),
                        }, fallback_pay=g.get("pay"))
                        parts.append(_row("Pay", pay_str, "#059669", "600", indent=field_indent))
                    else:
                        # The Pay row always renders now. Omitting it
                        # left the artist to guess, and "$0.00" was the
                        # other wrong answer; TBD is the true one.
                        sl_pay = _gp.first_stated(override_pay, sl.get("pay"),
                                                  g.get("pay"))
                        parts.append(_row("Pay", _gp.pay_text(sl_pay),
                                          "#059669", "600",
                                          indent=field_indent))
                    atype  = sl.get("artist_type") or g.get("artist_type")
                    lineup = _commas(sl.get("band_formats") or g.get("band_formats"))
                    styles = _commas(sl.get("styles") or g.get("styles"))
                    if atype:  parts.append(_row("Type",   atype,  indent=field_indent))
                    if lineup: parts.append(_row("Lineup", lineup, indent=field_indent))
                    if styles: parts.append(_row("Styles", styles, indent=field_indent))
            else:
                # Legacy gigs (no gig_slots rows) — umbrella time + parent
                # pay/type, indented one level under Date.
                t = format_time_12hr(g["start_time"] or "")
                if g.get("end_time"):
                    t += " – " + format_time_12hr(g["end_time"])
                parts.append(_row("Time", t, indent=16))
                # Always rendered: omitting the row left the artist to
                # guess, and "$0.00" was the other wrong answer.
                effective_pay = _gp.first_stated(override_pay, g.get("pay"))
                parts.append(_row("Pay", _fmt_pay(effective_pay),
                                  "#059669", "600", indent=16))
                if g.get("artist_type"):
                    parts.append(_row("Type", g["artist_type"], indent=16))

            # Per-gig Notes row (after the slots — notes are gig-level,
            # not slot-level, and the user wants them surfaced in the
            # email like the cancelled_blast / open_gig blast emails do).
            if g.get("notes"):
                parts.append(_row("Notes", g["notes"]))
        return f'<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%"><tbody>{"".join(parts)}</tbody></table>'

    def _send(artist_email, artist_name, artist_id, gig_subset, pay_overrides=None,
              artist_user_id=None):
        gigs_html = _build_gigs_html(gig_subset, pay_overrides=pay_overrides)
        artist_booking_url = f"{booking_url}?artist_id={artist_id}"
        variables = {
            # THE ROOM SPEC, and it had never been passed (2026-12-01).
            # `venue_vars` / `_venue_vars_for` were computed ~230 lines
            # above, with a comment explaining the per-gig override, and
            # then used by nothing -- so the ten variables the template's
            # venue-detail block declares (`venue_capacity`,
            # `arrival_info`, `bar_tab`, `food_tab`, `stage_info`,
            # `sound_info`, `engineer_info`, `lighting_info`,
            # `venue_address`, `venue_address_link`) had no values and
            # `_render` leaves an unknown `{{key}}` ALONE. The owner got
            # a real preferred-artist alert reading "Capacity
            # {{venue_capacity}}". Spread FIRST so the hand-set keys
            # below always win a future name collision.
            #
            # `_venue_vars_for`, not `venue_vars`: a blast listing ONE
            # gig must describe that gig's `ovr_*` overrides rather than
            # the venue's standing answers, which is the whole point of
            # resolving the spec through `services/gig_spec`.
            **_venue_vars_for(gig_subset),
            "artist_name": artist_name,
            "artist_id": str(artist_id),
            "venue_name": venue["venue_name"],
            "venue_id": str(venue_id),
            "gigs_list_html": gigs_html,
            "booking_url": artist_booking_url,
            # 2026-11-21, the owner: *"get rid of the book this gig now
            # language when it doesn't make sense."* This is the one blast
            # a hand-booking venue still sends -- the automatic three are
            # gated on the mode, but this one the venue presses itself
            # when it bulk-creates dates, so gating it would take away a
            # tool the venue chose to use. Wording, not a gate: the
            # template carries both sentences behind {{#artist_books}} /
            # {{#venue_books}}. Resolved once above, not per recipient.
            **_bb_mode_vars,
        }
        subject = _render(tpl["subject"], variables)
        body    = _render(tpl["body"], variables)
        try:
            msg = MIMEMultipart("alternative")
            msg["From"] = smtp_from
            msg["To"]   = artist_email
            msg["Subject"] = subject
            from backend.email_service import decorate_unsubscribe
            # Must match the key this sender actually checks a few lines
            # below (`cancelled_gig_preferred_blast` — the batch blast has
            # always been governed by that pref, oddly named as it is for
            # a new-gigs mail). Minting 'new_gig_blast' here wrote a row
            # nothing reads, so the unsubscribe looked like it worked and
            # the mail kept coming.
            body = decorate_unsubscribe(msg, body, artist_user_id,
                                        "cancelled_gig_preferred_blast", smtp_from)
            msg.attach(MIMEText(body, "html"))
            # Shared transport (Zoho HTTPS API in prod; DO blocks outbound SMTP).
            from backend.email_service import _smtp_send
            # Filed in `email_log` under the template it was rendered from;
            # the blasts logged NULL until 2026-12-28.
            _smtp_send(smtp_server, smtp_port, smtp_user, smtp_pass, msg,
                       template_key="cancelled_gig_preferred_blast")
        except Exception as e:
            logger.error(f"[BATCH_BLAST] Send error: {e}")
    # Collect gigs per artist (preferred)
    artist_gigs: dict = {}  # artist_id -> {info, gigs:[]}

    preferred_gigs = [g for g in gig_infos if g["blast_preferred"]]
    if preferred_gigs:
        preferred = db.execute(text("""
            SELECT a.id, a.name, u.email, u.id as user_id
            FROM preferred_artists pa
            JOIN artists a ON a.id = pa.artist_id AND a.deleted_at IS NULL
            JOIN users u ON u.id = a.user_id
            WHERE pa.venue_id = :vid AND pa.status = 'approved'
              AND a.id NOT IN (
                  SELECT artist_id FROM venue_artist_bans WHERE venue_id = :vid
              )
        """), {"vid": venue_id}).mappings().all()
        for p in preferred:
            pref = db.execute(text(
                "SELECT enabled FROM email_preferences WHERE user_id = :uid AND notification_type = 'cancelled_gig_preferred_blast'"
            ), {"uid": p["user_id"]}).scalar()
            if pref is not None and not pref:
                continue
            if p["id"] not in artist_gigs:
                artist_gigs[p["id"]] = {"email": p["email"], "name": p["name"],
                                        "user_id": p.get("user_id"),
                                        "gigs": [], "pay_overrides": {}}
            # Look up this artist's pay override for this venue
            override_row = db.execute(text(
                "SELECT pay_dollars_override, pay_cents_override FROM preferred_artists WHERE venue_id = :vid AND artist_id = :aid AND status = 'approved'"
            ), {"vid": venue_id, "aid": p["id"]}).mappings().first()
            if override_row and override_row["pay_dollars_override"] is not None:
                override_pay = float(override_row["pay_dollars_override"]) + float(override_row["pay_cents_override"] or 0) / 100
                # Apply override: effective pay = max(override, published gig pay)
                for pg in preferred_gigs:
                    pub_pay = float(pg["pay"] or 0)
                    artist_gigs[p["id"]]["pay_overrides"][pg["id"]] = max(override_pay, pub_pay)
            # Add all preferred gigs for this artist
            artist_gigs[p["id"]]["gigs"].extend(preferred_gigs)

    # Collect radius-blast gigs per nearby artist
    radius_gigs = [g for g in gig_infos if g["blast_all"]]
    if radius_gigs and venue["latitude"] and venue["longitude"]:
        # Use the smallest radius among radius-blast gigs (most conservative)
        radius = min(g["blast_radius"] for g in radius_gigs)
        nearby = db.execute(text("""
            SELECT DISTINCT a.id, a.name, u.email, u.id as user_id
            FROM artists a
            JOIN users u ON u.id = a.user_id
            WHERE a.id NOT IN (
                SELECT artist_id FROM preferred_artists WHERE venue_id = :vid AND status = 'approved'
            )
            AND a.id NOT IN (
                SELECT artist_id FROM venue_artist_bans WHERE venue_id = :vid
            )
            AND (a.latitude IS NULL OR a.longitude IS NULL OR (
                3959 * acos(
                    min(1.0, max(-1.0,
                        cos(radians(:lat)) * cos(radians(a.latitude)) *
                        cos(radians(a.longitude) - radians(:lng)) +
                        sin(radians(:lat)) * sin(radians(a.latitude))
                    ))
                )) <= :radius)
        """), {"vid": venue_id, "lat": venue["latitude"], "lng": venue["longitude"], "radius": radius}).mappings().all()
        for a in nearby:
            if a["id"] not in artist_gigs:
                artist_gigs[a["id"]] = {"email": a["email"], "name": a["name"],
                                        "user_id": a.get("user_id"),
                                        "gigs": [], "pay_overrides": {}}
            # Only add radius gigs they don't already have from preferred
            existing_ids = {g["id"] for g in artist_gigs[a["id"]]["gigs"]}
            for rg in radius_gigs:
                if rg["id"] not in existing_ids:
                    artist_gigs[a["id"]]["gigs"].append(rg)

    # Capture artist_gigs snapshot for background task (db session cannot be reused)
    artist_gigs_snapshot = dict(artist_gigs)
    gig_infos_snapshot   = list(gig_infos)
    _venue_id_snap       = venue_id

    def _do_send_emails():
        """Runs outside the request cycle — db session is fresh."""
        from backend.db import SessionLocal as _SL
        _bg_db = _SL()
        _sent = 0
        try:
            for _aid, _info in artist_gigs_snapshot.items():
                if not _info["gigs"]:
                    continue
                _subset = sorted(_info["gigs"], key=lambda g: g["date"])
                _seen = set()
                _subset = [g for g in _subset if g["id"] not in _seen and not _seen.add(g["id"])]
                # This email lists several gigs, so a per-gig decline drops
                # the gig from this artist's list rather than the artist from
                # the send — they said no to one Tuesday, not to the venue.
                _declined = {r[0] for r in _bg_db.execute(text(
                    "SELECT gig_id FROM gig_artist_declines WHERE artist_id = :a"
                ), {"a": _aid}).fetchall()}
                if _declined:
                    _subset = [g for g in _subset if g["id"] not in _declined]
                if not _subset:
                    continue
                _send(_info["email"], _info["name"], _aid, _subset,
                      pay_overrides=_info.get("pay_overrides"),
                      artist_user_id=_info.get("user_id"))
                _sent += 1
            # Log blast
            for _g in gig_infos_snapshot:
                try:
                    _bg_db.execute(text("""
                        INSERT OR IGNORE INTO gig_email_log (gig_id, venue_id, notification_key, recipient_count)
                        VALUES (:gid, :vid, 'new_gig_blast', :cnt)
                    """), {"gid": _g["id"], "vid": _venue_id_snap, "cnt": _sent})
                except Exception:
                    pass
            _bg_db.commit()
            logger.info(f"[BATCH_BLAST] Background send complete: {_sent} emails")
        except Exception as _e:
            logger.error(f"[BATCH_BLAST] Background send error: {_e}")
        finally:
            _bg_db.close()

    background_tasks.add_task(_do_send_emails)
    return {"ok": True, "queued": True, "recipient_count": len(artist_gigs_snapshot)}


# ── GIG INFO FOR FLYER EDITOR (duplicated from flyers.py so it works even if flyers module not loaded) ──
# ── FLYER ENDPOINTS IN GIGS.PY (so flyer display works even if flyers.py not registered) ──

@router.get("/api/gigs/{gig_id}/flyer")
def get_flyer_for_gig(gig_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Check if a flyer exists for this gig (used by flyer editor)."""
    try:
        row = db.execute(text("""
            SELECT f.id, f.name, f.thumbnail_data, f.updated_at, f.venue_id
            FROM flyers f WHERE f.gig_id = :gid AND f.is_template = 0
            ORDER BY f.updated_at DESC LIMIT 1
        """), {"gid": gig_id}).fetchone()
    except Exception:
        return {"exists": False}
    if not row:
        return {"exists": False}
    d = dict(row._mapping)
    d["exists"] = True
    return d

@router.get("/api/gigs/{gig_id}/flyer/public")
def get_public_flyer(gig_id: int, user=Depends(get_optional_user),
                     db=Depends(get_db)):
    """Public flyer endpoint — no auth required.
    Priority: thumbnail_data > canvas_data from saved flyer > canvas_data from venue template
    Always returns canvas_data + gig_info when no thumbnail so client can render live.
    """
    # 2026-11-20 draft sweep: anonymous. A flyer for an unannounced date is the date, announced.
    from backend.services.gig_visibility import block_if_draft
    block_if_draft(db, gig_id, audience="artist")
    # 2026-11-23: and the same sentence applies one level up -- a flyer
    # for a venue that has not gone live is that venue, announced.
    # 2026-11-23: with the viewer, for the reason on the slots endpoint
    # above -- the artist calendar fetches this flyer for every bubble it
    # draws, so a roster artist at a hidden hand-booking venue would see
    # the date and no flyer on it.
    from backend.services.gig_visibility import block_gig_if_venue_hidden
    block_gig_if_venue_hidden(db, gig_id,
                              user_id=(getattr(user, "id", None)
                                       if user else None))
    def get_gig_info(gid):
        row = db.execute(text("""
            SELECT g.id, g.date, g.start_time, g.end_time,
                   COALESCE(g.is_multi_slot, 0) as is_multi_slot,
                   v.venue_name, v.address_line_1, v.address_line_2, v.city, v.state,
                   a.id as artist_id, a.name as artist_name,
                   (SELECT am.file_path FROM artist_media am
                    WHERE am.artist_id = g.artist_id
                    AND am.media_type IN ('profile','logo')
                    ORDER BY CASE am.media_type WHEN 'profile' THEN 0 ELSE 1 END LIMIT 1
                   ) as artist_picture_url,
                   (SELECT vm.file_path FROM venue_media vm
                    WHERE vm.venue_id = v.id AND vm.media_type = 'profile' LIMIT 1
                   ) as venue_picture_url
            FROM gigs g JOIN venues v ON g.venue_id = v.id
            LEFT JOIN artists a ON a.id = g.artist_id
            WHERE g.id = :gid
        """), {"gid": gid}).fetchone()
        if not row:
            return {}
        info = dict(row._mapping)
        # Always fetch booked slots — needed for multi-slot AND single-slot gigs
        # where g.artist_id may be NULL (open/unbooked slot on the root gig row)
        slots_rows = db.execute(text("""
            SELECT gs.artist_id, a.name as artist_name,
                   (SELECT am.file_path FROM artist_media am
                    WHERE am.artist_id = gs.artist_id
                    AND am.media_type IN ('profile','logo')
                    ORDER BY CASE am.media_type WHEN 'profile' THEN 0 ELSE 1 END LIMIT 1
                   ) as artist_picture_url
            FROM gig_slots gs JOIN artists a ON a.id = gs.artist_id
            WHERE gs.gig_id = :gid AND gs.status = 'booked'
            ORDER BY gs.slot_number
        """), {"gid": gid}).fetchall()
        if slots_rows:
            slots_list = [dict(s._mapping) for s in slots_rows]
            info["slots"] = slots_list
            # Hoist first booked artist to root if not already set
            if not info.get("artist_name"):
                info["artist_name"] = slots_list[0].get("artist_name")
                info["artist_id"] = slots_list[0].get("artist_id")
                info["artist_picture_url"] = slots_list[0].get("artist_picture_url") or info.get("artist_picture_url")
        return info

    def get_template_canvas(venue_id, default_template_id=None, auto_flyers=0):
        """Fetch canvas_data respecting venue's chosen template setting.
        Priority:
        1. If default_template_id set: load that specific template
        2. If auto_flyers=1 but default_template_id=NULL: user chose site-wide Default — skip to step 3
           (do NOT fall through to VenueName_Default Template by name)
        3. Site-wide Default Template (venue_id IS NULL)
        VenueName_Default Template by name is ONLY used as a last resort when auto_flyers is not set.
        """
        # 1. Explicit template chosen
        if default_template_id:
            try:
                row = db.execute(text("""
                    SELECT canvas_data FROM flyers
                    WHERE id = :tid AND is_template = 1
                """), {"tid": int(default_template_id)}).fetchone()
                if row:
                    cd = row._mapping.get("canvas_data")
                    if cd and cd not in ("{}", '{"objects":[]}'):
                        return cd
            except Exception:
                pass
        # 2. auto_flyers=1 but no explicit ID = user picked "Default Template" → skip name-based lookup
        if not auto_flyers:
            # auto_flyers not set: try VenueName_Default Template by name as convenience fallback
            row1 = db.execute(text("""
                SELECT f.canvas_data FROM flyers f
                JOIN venues v ON f.venue_id = v.id
                WHERE f.venue_id = :vid AND f.is_template = 1
                AND f.name = v.venue_name || '_Default Template'
                ORDER BY f.updated_at DESC LIMIT 1
            """), {"vid": venue_id}).fetchone()
            if row1:
                cd = row1._mapping.get("canvas_data")
                if cd and cd not in ("{}", '{"objects":[]}'):
                    return cd
        # 3. Site-wide Default Template
        row2 = db.execute(text("""
            SELECT canvas_data FROM flyers
            WHERE venue_id IS NULL AND is_template = 1
            AND LOWER(name) = 'default template'
            ORDER BY updated_at DESC LIMIT 1
        """)).fetchone()
        if row2:
            cd = row2._mapping.get("canvas_data")
            if cd and cd not in ("{}", '{"objects":[]}'):
                return cd
        return None

    flyer_row = None
    try:
        flyer_row = db.execute(text("""
            SELECT f.id, f.name, f.thumbnail_data, f.canvas_data,
                   f.venue_id, v.default_flyer_template_id,
                   COALESCE(v.auto_flyers, 0) as auto_flyers,
                   g.status as gig_status,
                   (SELECT COUNT(*) FROM gig_slots gs WHERE gs.gig_id = g.id AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')) as booked_slots_count
            FROM flyers f
            JOIN venues v ON f.venue_id = v.id
            JOIN gigs g ON f.gig_id = g.id
            WHERE f.gig_id = :gid AND f.is_template = 0
            ORDER BY
                CASE WHEN f.thumbnail_data IS NOT NULL AND f.thumbnail_data != '' THEN 0 ELSE 1 END,
                CASE WHEN f.canvas_data IS NOT NULL AND f.canvas_data NOT IN ('{}','{"objects":[]}') THEN 0 ELSE 1 END,
                f.updated_at DESC
            LIMIT 1
        """), {"gid": gig_id}).fetchone()
    except Exception:
        pass  # Fall through to venue-only path

    if flyer_row:
        f = dict(flyer_row._mapping)
        gig_status = f.get("gig_status", "")
        booked_slots = f.get("booked_slots_count", 0)
        gig_is_booked = (gig_status == "booked") or (booked_slots > 0)

        # Best case: manually saved thumbnail — always show regardless of open/booked
        if f.get("thumbnail_data"):
            return {"exists": True, "thumbnail_data": f["thumbnail_data"], "name": f.get("name")}
        # Has real canvas_data saved directly on the flyer record — always show (venue put effort in)
        cd = f.get("canvas_data") or ""
        if cd and cd not in ("{}", '{"objects":[]}'):
            return {"exists": True, "canvas_data": cd, "gig_info": get_gig_info(gig_id), "name": f.get("name")}
        # Empty/auto-created flyer record — only serve template for booked gigs
        if not gig_is_booked:
            return {"exists": False}
        # Gig is booked: cascade through template chain regardless of auto_flyers flag
        # (auto_flyers only gates auto-creation of placeholder records, not public rendering)
        canvas_data = get_template_canvas(f["venue_id"], f.get("default_flyer_template_id"), f.get("auto_flyers", 0))
        if canvas_data:
            return {"exists": True, "canvas_data": canvas_data, "gig_info": get_gig_info(gig_id), "name": f.get("name")}
        return {"exists": True, "use_builtin": True, "gig_info": get_gig_info(gig_id)}

    # No flyer record at all — check venue template cascade for booked gigs
    try:
        venue_row = db.execute(text("""
            SELECT v.id as venue_id, COALESCE(v.auto_flyers, 0) as auto_flyers,
                   v.default_flyer_template_id, g.status as gig_status,
                   (SELECT COUNT(*) FROM gig_slots gs WHERE gs.gig_id = g.id AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')) as booked_slots_count
            FROM gigs g JOIN venues v ON g.venue_id = v.id
            WHERE g.id = :gid
        """), {"gid": gig_id}).fetchone()
        if venue_row:
            v = venue_row._mapping
            gig_status = v.get("gig_status", "")
            booked_slots = v.get("booked_slots_count", 0)
            gig_is_booked = (gig_status == "booked") or (booked_slots > 0)
            # Only show flyer for booked gigs
            if not gig_is_booked:
                return {"exists": False}
            # Booked gig: cascade through template chain
            canvas_data = get_template_canvas(v["venue_id"], v.get("default_flyer_template_id"), v.get("auto_flyers", 0))
            if canvas_data:
                return {"exists": True, "canvas_data": canvas_data, "gig_info": get_gig_info(gig_id)}
            return {"exists": True, "use_builtin": True, "gig_info": get_gig_info(gig_id)}
    except Exception:
        pass
    return {"exists": False}

@router.get("/api/flyers/site-default-template")
def get_site_default_template_public(db=Depends(get_db)):
    """Public endpoint — no auth required. Returns the admin site-wide Default Template.
    Used by venue flyer editor and public renderers so non-admin users can load it."""
    try:
        row = db.execute(text("""
            SELECT id, name, canvas_data, thumbnail_data, size_preset, width, height
            FROM flyers
            WHERE venue_id IS NULL AND is_template = 1 AND LOWER(name) = 'default template'
            ORDER BY updated_at DESC LIMIT 1
        """)).fetchone()
    except Exception:
        return {"canvas_data": "{}", "name": "Default Template", "id": None}
    if not row:
        return {"canvas_data": "{}", "name": "Default Template", "id": None}
    return dict(row._mapping)


@router.get("/api/flyers/{flyer_id}/detail")
def get_flyer_detail(flyer_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Get full flyer data including canvas_data (fallback if flyers.py not registered)."""
    try:
        row = db.execute(text("SELECT * FROM flyers WHERE id = :fid"), {"fid": flyer_id}).fetchone()
    except Exception:
        raise HTTPException(404, "Flyer not found")
    if not row:
        raise HTTPException(404, "Flyer not found")
    return dict(row._mapping)

@router.get("/api/gig-info-for-flyer/{gig_id}")
def get_gig_info_for_flyer_fallback(gig_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Return gig + venue + artist info needed by the flyer editor."""
    row = db.execute(text("""
        SELECT g.id, g.date, g.start_time, g.end_time, g.pay, g.status,
               g.artist_id, g.venue_id, COALESCE(g.is_multi_slot, 0) as is_multi_slot,
               a.name as artist_name,
               (SELECT am.file_path FROM artist_media am 
                WHERE am.artist_id = g.artist_id AND am.media_type IN ('profile', 'logo')
                ORDER BY CASE am.media_type WHEN 'profile' THEN 0 ELSE 1 END LIMIT 1) as artist_picture_url,
               v.venue_name, v.address_line_1, v.address_line_2, v.city, v.state, v.postal_code,
               (SELECT vm.file_path FROM venue_media vm 
                WHERE vm.venue_id = v.id AND vm.media_type = 'profile' 
                LIMIT 1) as venue_picture_url
        FROM gigs g JOIN venues v ON g.venue_id = v.id
        LEFT JOIN artists a ON g.artist_id = a.id
        WHERE g.id = :gid
    """), {"gid": gig_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Gig not found")
    result = dict(row._mapping)
    slots = db.execute(text("""
        SELECT gs.slot_number, gs.start_time, gs.end_time, gs.pay,
               gs.artist_id, a.name as artist_name,
               (SELECT am.file_path FROM artist_media am
                WHERE am.artist_id = gs.artist_id AND am.media_type IN ('profile', 'logo')
                ORDER BY CASE am.media_type WHEN 'profile' THEN 0 ELSE 1 END LIMIT 1) as artist_picture_url
        FROM gig_slots gs LEFT JOIN artists a ON gs.artist_id = a.id
        WHERE gs.gig_id = :gid ORDER BY gs.slot_number
    """), {"gid": gig_id}).fetchall()
    result["slots"] = [dict(s._mapping) for s in slots]
    return result


# ══════════════════════════════════════════════════════════════════════════════
# iCAL EXPORT ENDPOINTS
# Returns RFC 5545-compliant .ics files for calendar apps (Google, Apple, Outlook).
# ══════════════════════════════════════════════════════════════════════════════

from fastapi.responses import Response as _Response
import re as _re
from datetime import datetime as _dt, date as _date


def _ical_escape(text: str) -> str:
    """Escape special characters per RFC 5545 §3.3.11."""
    if not text:
        return ""
    text = str(text)
    text = text.replace("\\", "\\\\")
    text = text.replace(";", "\\;")
    text = text.replace(",", "\\,")
    text = text.replace("\n", "\\n")
    text = text.replace("\r", "")
    return text


def _ical_fold(line: str) -> str:
    """Fold long lines at 75 octets per RFC 5545 §3.1."""
    if len(line.encode("utf-8")) <= 75:
        return line
    result = []
    while len(line.encode("utf-8")) > 75:
        # Cut at 75 bytes, being careful not to split a multi-byte char
        chunk = line.encode("utf-8")[:75].decode("utf-8", errors="ignore")
        result.append(chunk)
        line = line[len(chunk):]
    result.append(line)
    return "\r\n ".join(result)


def _ical_summary(artist_name, venue_name) -> str:
    """Event title for an artist's calendar: the band first, then the room.

    Someone subscribed to four bands sees these side by side in a month
    view, where often only the first word or two is visible -- a title of
    just the venue tells them a gig is happening but not whose, which is the
    one thing they subscribed to find out.
    """
    artist = (artist_name or "").strip()
    venue = (venue_name or "").strip()
    if artist and venue:
        return f"{artist} @ {venue}"
    return artist or venue or "Gig"


def _ical_tz(timezone_col, state) -> str:
    """IANA zone for an event: the venue's own column, else its state.

    Returns "" when neither resolves, which makes the event floating rather
    than guessing — a wrong zone is worse than no zone, because the calendar
    shows a confidently incorrect time instead of the one that was typed.
    """
    if timezone_col:
        return str(timezone_col)
    from backend.utils import US_STATE_TIMEZONES
    return US_STATE_TIMEZONES.get(str(state or "").strip().upper(), "")


def _build_dt(date_str: str, time_str: str, tz: str = "") -> str:
    """Build an iCal DTSTART/DTEND value.

    With a zone, the local wall time is converted to UTC and returned with a
    `Z` suffix. That is the only form every calendar client renders correctly
    for a viewer in a different timezone: a 7pm gig in Los Angeles has to show
    as 10pm to someone subscribed in New York.

    Previously these were emitted floating (no suffix) under a hardcoded
    `X-WR-TIMEZONE:America/New_York`, so Google read every gig in the country
    as Eastern and a Pacific gig landed three hours early.

    Without a zone it stays floating, which is what the stored wall time
    actually means when we cannot place it.
    """
    try:
        d = str(date_str)[:10].replace("-", "")
        if time_str:
            t = str(time_str)[:5].replace(":", "") + "00"
        else:
            t = "000000"
        if not tz:
            return f"{d}T{t}"
        from zoneinfo import ZoneInfo
        from datetime import datetime as _datetime, timezone as _timezone
        naive = _datetime.strptime(f"{d}T{t}", "%Y%m%dT%H%M%S")
        # ZoneInfo resolves DST for the actual date, so a gig either side of
        # a changeover converts with the offset in force that night.
        aware = naive.replace(tzinfo=ZoneInfo(tz))
        return aware.astimezone(_timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    except Exception:
        # Unknown zone name, bad date — fall back to floating rather than
        # dropping the event.
        try:
            d = str(date_str)[:10].replace("-", "")
            t = (str(time_str)[:5].replace(":", "") + "00") if time_str else "000000"
            return f"{d}T{t}"
        except Exception:
            return ""


def _make_uid(gig_id: int, suffix: str = "") -> str:
    return f"gig-{gig_id}{suffix}@gigsfill.com"


def _build_ical(events: list[dict], calendar_name: str) -> str:
    """Assemble a VCALENDAR string from a list of event dicts."""
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//GigsFill//GigsFill Calendar//EN",
        f"X-WR-CALNAME:{_ical_escape(calendar_name)}",
        # No X-WR-TIMEZONE. It declared the whole calendar Eastern, which is
        # what made Google show a Los Angeles gig at the wrong hour and give
        # the subscriber no way to correct it. Events now carry UTC instants,
        # so each client renders them in the viewer's own zone.
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]
    now_str = _dt.utcnow().strftime("%Y%m%dT%H%M%SZ")
    for ev in events:
        ev_tz   = ev.get("tz") or ""
        dtstart = _build_dt(ev.get("date"), ev.get("start_time"), ev_tz)
        dtend   = _build_dt(ev.get("date"), ev.get("end_time"), ev_tz) or dtstart
        if not dtstart:
            continue
        summary  = _ical_escape(ev.get("summary", "Gig"))
        location = _ical_escape(ev.get("location", ""))
        desc     = _ical_escape(ev.get("description", ""))
        uid      = ev.get("uid", f"gig-{ev.get('id', 'x')}@gigsfill.com")
        lines += [
            "BEGIN:VEVENT",
            _ical_fold(f"UID:{uid}"),
            f"DTSTAMP:{now_str}",
            _ical_fold(f"DTSTART:{dtstart}"),
            _ical_fold(f"DTEND:{dtend}"),
            _ical_fold(f"SUMMARY:{summary}"),
        ]
        if location:
            lines.append(_ical_fold(f"LOCATION:{location}"))
        if desc:
            lines.append(_ical_fold(f"DESCRIPTION:{desc}"))
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


# ---------------------------------------------------------------------------
# Subscribable calendar feeds
# ---------------------------------------------------------------------------
def _feed_payload(request, kind, entity_id, rev, db=None):
    """The same link in the three forms people need to use it.

    The host comes from the `site_url` platform setting, the way every other
    absolute link in the app is built (see email_service). `request.base_url`
    is derived from proxy headers, so a misconfigured deploy would hand out a
    127.0.0.1 URL that the user's calendar app silently cannot reach -- and
    the only symptom would be a vague "check URL" from Google.
    """
    from backend.services import calendar_feed
    token = calendar_feed.make_token(kind, entity_id, rev)
    path = f"/api/{'artists' if kind == 'artist' else 'venues'}/{entity_id}/calendar.ics?token={token}"
    base = ""
    if db is not None:
        try:
            row = db.execute(text(
                "SELECT setting_value FROM platform_settings WHERE setting_key='site_url'"
            )).scalar()
            if row:
                base = str(row).rstrip("/")
        except Exception:
            base = ""
    if not base:
        base = str(request.base_url).rstrip("/")
    url = base + path
    return {
        "url": url,
        # Google Calendar takes an https URL; Apple and Outlook take webcal://
        # and will open their own app from a click.
        "webcal": url.replace("https://", "webcal://").replace("http://", "webcal://"),
        "rev": rev,
    }


@router.get("/api/artists/{artist_id}/calendar-feed")
def artist_calendar_feed(artist_id: int, request: Request,
                         user=Depends(get_current_user), db=Depends(get_db)):
    """The artist's private subscribe link. Owner only — it is a credential."""
    from backend.utils import check_artist_access
    from backend.services import calendar_feed
    check_artist_access(db, artist_id, user.id)
    rev = calendar_feed.current_rev(db, "artist", artist_id)
    if rev is None:
        raise HTTPException(404, "Artist not found")
    return _feed_payload(request, "artist", artist_id, rev, db)


@router.post("/api/artists/{artist_id}/calendar-feed/reset")
def artist_calendar_feed_reset(artist_id: int, request: Request,
                               user=Depends(get_current_user), db=Depends(get_db)):
    """Revoke every link issued so far and return a fresh one."""
    from backend.utils import check_artist_access
    from backend.services import calendar_feed
    check_artist_access(db, artist_id, user.id)
    db.execute(text(
        "UPDATE artists SET calendar_feed_rev = COALESCE(calendar_feed_rev, 0) + 1 "
        "WHERE id = :id"), {"id": artist_id})
    db.commit()
    return _feed_payload(request, "artist", artist_id,
                         calendar_feed.current_rev(db, "artist", artist_id), db)


@router.get("/api/venues/{venue_id}/calendar-feed")
def venue_calendar_feed(venue_id: int, request: Request,
                        user=Depends(get_current_user), db=Depends(get_db)):
    from backend.utils import check_venue_access
    from backend.services import calendar_feed
    check_venue_access(db, venue_id, user.id)
    rev = calendar_feed.current_rev(db, "venue", venue_id)
    if rev is None:
        raise HTTPException(404, "Venue not found")
    return _feed_payload(request, "venue", venue_id, rev, db)


@router.post("/api/venues/{venue_id}/calendar-feed/reset")
def venue_calendar_feed_reset(venue_id: int, request: Request,
                              user=Depends(get_current_user), db=Depends(get_db)):
    from backend.utils import check_venue_access
    from backend.services import calendar_feed
    check_venue_access(db, venue_id, user.id)
    db.execute(text(
        "UPDATE venues SET calendar_feed_rev = COALESCE(calendar_feed_rev, 0) + 1 "
        "WHERE id = :id"), {"id": venue_id})
    db.commit()
    return _feed_payload(request, "venue", venue_id,
                         calendar_feed.current_rev(db, "venue", venue_id), db)


@router.get("/api/artists/{artist_id}/calendar/public.ics")
@limiter.limit("30/minute")
def artist_ical_public(artist_id: int, request: Request, db=Depends(get_db)):
    """The artist's public date list, as a subscribable calendar.

    No token. Everything in here is already on their public profile — the
    same bookings, the same venue and address the day view shows — so a
    credential would protect nothing while stopping fans subscribing, which
    is the entire point.

    What it must NOT carry is anything the public profile withholds:
    **no pay** (the private feed puts pay and door-split terms in the
    description) and no gig notes, which carry load-in and contact details.
    The SELECT therefore lists public columns explicitly rather than
    reusing the private query -- a `SELECT *` here would leak money the
    first time someone added a column.
    """
    artist = db.execute(
        text("SELECT name FROM artists WHERE id = :aid AND deleted_at IS NULL"),
        {"aid": artist_id}
    ).mappings().first()
    if not artist:
        raise HTTPException(404, "Artist not found")
    artist_name = artist["name"] or "Artist"

    _BOOKED = ('booked', 'pending_contract', 'awaiting_venue_contract',
               'pending_venue_approval')
    rows = db.execute(
        text("""
            SELECT DISTINCT
                g.id, g.date, g.start_time, g.end_time, g.title,
                v.venue_name, v.address_line_1, v.city, v.state, v.postal_code,
                v.timezone AS venue_timezone
            FROM gigs g
            JOIN venues v ON v.id = g.venue_id
            LEFT JOIN gig_slots gs ON gs.gig_id = g.id AND gs.artist_id = :aid
            WHERE (
                (g.artist_id = :aid AND g.status IN :booked)
                OR (gs.artist_id = :aid AND gs.status IN :booked)
            )
              AND v.deleted_at IS NULL
              AND g.date >= date('now', '-1 day')
            ORDER BY g.date ASC
        """).bindparams(bindparam("booked", expanding=True)),
        {"aid": artist_id, "booked": list(_BOOKED)}
    ).mappings().all()

    events = []
    for r in rows:
        events.append({
            "id": r["id"],
            "uid": _make_uid(r["id"], f"-pub-{artist_id}"),
            "date": r["date"],
            "start_time": r["start_time"],
            "end_time": r["end_time"],
            "summary": _ical_summary(artist_name, r["venue_name"] or r["title"]),
            "location": ", ".join(filter(None, [
                r["address_line_1"], r["city"], r["state"], r["postal_code"]
            ])),
            # The gig happens in the venue's timezone, not the artist's and
            # not the subscriber's.
            "tz": _ical_tz(r["venue_timezone"], r["state"]),
            "description": f"{artist_name} at {r['venue_name']}" if r["venue_name"] else artist_name,
        })

    # Dates the artist entered themselves. They show on the public profile
    # exactly like GigsFill bookings (Changelog 2026-10-05e), so a feed that
    # left them out would disagree with the page it is offered from.
    ext = db.execute(
        text("""
            SELECT id, venue_name, venue_address, venue_city, venue_state,
                   date, start_time, end_time
            FROM artist_external_gigs
            WHERE artist_id = :aid AND date >= date('now', '-1 day')
            ORDER BY date ASC
        """),
        {"aid": artist_id}
    ).mappings().all()
    for r in ext:
        events.append({
            "id": r["id"],
            # Namespaced so a self-reported row can never collide with a gig
            # id and silently replace it in someone's calendar.
            "uid": f"extgig-{r['id']}-pub-{artist_id}@gigsfill.com",
            "date": r["date"],
            "start_time": r["start_time"],
            "end_time": r["end_time"],
            "summary": _ical_summary(artist_name, r["venue_name"]),
            "location": ", ".join(filter(None, [
                r["venue_address"], r["venue_city"], r["venue_state"]
            ])),
            # No venue record behind these, so the state is all we have.
            "tz": _ical_tz(None, r["venue_state"]),
            "description": f"{artist_name} at {r['venue_name']}" if r["venue_name"] else artist_name,
        })

    events.sort(key=lambda e: (str(e["date"]), str(e["start_time"] or "")))
    ics = _build_ical(events, f"{artist_name} – Live Dates")
    return _Response(
        content=ics,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Content-Disposition": 'inline; filename="gigsfill-dates.ics"',
            # Fans' calendar apps poll this; an hour is plenty fresh for a
            # date list and keeps a popular artist from hammering the DB.
            "Cache-Control": "public, max-age=3600",
        },
    )


@router.get("/api/artists/{artist_id}/calendar.ics")
def artist_ical(artist_id: int, token: str = None,
                user=Depends(get_optional_user), db=Depends(get_db)):
    """iCal of an artist's booked/pending gigs.

    Two ways in. A logged-in owner gets it as a download, which is the
    original behavior. A signed `token` gets it without a session, which
    is what makes it subscribable: a calendar app polls this URL on its own
    schedule and sends no cookies.
    """
    from backend.services import calendar_feed
    subscribed = bool(token) and calendar_feed.authorize(db, "artist", artist_id, token)
    if not subscribed:
        if token:
            # A token that was presented and rejected is revoked or forged.
            # Saying "log in" would be misleading to a calendar app.
            raise HTTPException(403, "This calendar link is no longer valid")
        if user is None:
            raise HTTPException(401, "Not logged in")
        from backend.utils import check_artist_access
        check_artist_access(db, artist_id, user.id)

    artist = db.execute(
        text("SELECT name FROM artists WHERE id = :aid"),
        {"aid": artist_id}
    ).mappings().first()
    artist_name = artist["name"] if artist else "Artist"

    # Door-aware: pull this artist's slot row alongside the gig so the
    # Pay line in the iCal description renders door split terms
    # ("$X guarantee + Y% of door") when the slot has deal_type='door'.
    # gs.* fields are NULL for single-slot legacy gigs that booked via
    # gigs.artist_id directly — the helper falls back to gigs.pay then.
    # 2026-08-08 audit fix (finding #5): the previous outer-level
    # `AND g.status IN ('booked','pending_contract','awaiting_venue_contract')`
    # dropped every multi-slot booking whose parent gig still had open
    # sibling slots (parent stays g.status='open' until the last slot
    # fills — see book_slot). Move the status check inside each OR
    # branch so single-slot uses g.status and multi-slot uses gs.status.
    # Also add 'pending_venue_approval' for consistency with the digest
    # renderer at open_gig_digest.py:204-224.
    _BOOKED_STATUSES = ('booked', 'pending_contract', 'awaiting_venue_contract', 'pending_venue_approval')
    rows = db.execute(
        text("""
            SELECT DISTINCT
                g.id, g.date, g.start_time, g.end_time, g.title, g.notes,
                g.pay, g.status,
                gs.pay              as slot_pay,
                gs.deal_type        as slot_deal_type,
                gs.door_pct         as slot_door_pct,
                gs.guarantee_cents  as slot_guarantee_cents,
                v.venue_name, v.address_line_1, v.city, v.state, v.postal_code,
                v.timezone AS venue_timezone
            FROM gigs g
            JOIN venues v ON v.id = g.venue_id
            LEFT JOIN gig_slots gs ON gs.gig_id = g.id AND gs.artist_id = :aid
            WHERE (
                (g.artist_id = :aid AND g.status IN :booked)
                OR (gs.artist_id = :aid AND gs.status IN :booked)
            )
              AND g.date >= date('now', '-1 day')
            ORDER BY g.date ASC
        """).bindparams(bindparam("booked", expanding=True)),
        {"aid": artist_id, "booked": list(_BOOKED_STATUSES)}
    ).mappings().all()

    from backend.services.email_dispatch import format_pay_summary_with_sign

    events = []
    for r in rows:
        parts = []
        if r["venue_name"]:
            parts.append(f"Venue: {r['venue_name']}")
        # The gig title used to be the event summary. It is the venue's own
        # name for the night ("Test Gig Saturdays"), which says nothing about
        # who is playing, so the summary now leads with the band -- but the
        # title is still how a venue refers to the booking, so keep it here.
        if r["title"] and r["title"] != r["venue_name"]:
            parts.append(f"Gig: {r['title']}")
        # Build a probe dict pointing the helper at whichever pay source
        # actually has data — slot_* when this artist has a slot row,
        # gig-level pay otherwise.
        pay_probe = {
            "pay":             r["slot_pay"] if r["slot_pay"] is not None else r["pay"],
            "deal_type":       r["slot_deal_type"],
            "door_pct":        r["slot_door_pct"],
            "guarantee_cents": r["slot_guarantee_cents"],
        }
        # The Pay line always renders (2026-11-20). `> 0` dropped a
        # charity night AND an unpriced one, so a calendar subscriber saw
        # no Pay line at all and could not tell which. The helper answers
        # TBD / $0.00 / $N.NN.
        parts.append(f"Pay: {format_pay_summary_with_sign(pay_probe)}")
        if r["notes"]:
            parts.append(f"Notes: {r['notes']}")
        events.append({
            "id": r["id"],
            "uid": _make_uid(r["id"], f"-{artist_id}"),
            "date": r["date"],
            "start_time": r["start_time"],
            "end_time": r["end_time"],
            "summary": _ical_summary(artist_name, r["venue_name"] or r["title"]),
            "location": ", ".join(filter(None, [
                r["address_line_1"], r["city"], r["state"], r["postal_code"]
            ])),
            # The gig happens in the venue's timezone, not the artist's and
            # not the subscriber's.
            "tz": _ical_tz(r["venue_timezone"], r["state"]),
            "description": "\n".join(parts),
        })

    # 2026-10-05: the artist's own self-reported dates. This is their diary,
    # so a feed that showed only the gigs GigsFill brokered told them they
    # were free on nights they are playing -- the one thing a calendar must
    # never get wrong. Same rows the public feed carries, plus the notes they
    # wrote, which are theirs to see.
    ext_rows = db.execute(
        text("""
            SELECT id, venue_name, venue_address, venue_city, venue_state,
                   date, start_time, end_time, notes
            FROM artist_external_gigs
            WHERE artist_id = :aid AND date >= date('now', '-1 day')
            ORDER BY date ASC
        """),
        {"aid": artist_id}
    ).mappings().all()
    for r in ext_rows:
        parts = []
        if r["venue_name"]:
            parts.append(f"Venue: {r['venue_name']}")
        if r["notes"]:
            parts.append(f"Notes: {r['notes']}")
        events.append({
            "id": r["id"],
            # Namespaced so a self-reported row can never collide with a gig
            # id and silently replace it in the subscriber's calendar.
            "uid": f"extgig-{r['id']}-{artist_id}@gigsfill.com",
            "date": r["date"],
            "start_time": r["start_time"],
            "end_time": r["end_time"],
            "summary": _ical_summary(artist_name, r["venue_name"]),
            "location": ", ".join(filter(None, [
                r["venue_address"], r["venue_city"], r["venue_state"]
            ])),
            # No venue record behind these, so the state is all we have.
            "tz": _ical_tz(None, r["venue_state"]),
            "description": "\n".join(parts),
        })

    events.sort(key=lambda e: (str(e["date"]), str(e["start_time"] or "")))
    ics = _build_ical(events, f"{artist_name} – GigsFill Calendar")
    filename = f"gigsfill-{artist_name.lower().replace(' ', '-')}.ics"
    return _Response(
        content=ics,
        media_type="text/calendar; charset=utf-8",
        # A subscription is fetched by a calendar app, not saved by a person,
        # so it is served inline. The download button still gets `attachment`.
        headers={"Content-Disposition": (
            f'inline; filename="{filename}"' if subscribed
            else f'attachment; filename="{filename}"')}
    )


@router.get("/api/venues/{venue_id}/calendar.ics")
def venue_ical(venue_id: int, token: str = None,
               user=Depends(get_optional_user), db=Depends(get_db)):
    """iCal of a venue's upcoming gigs. Session or signed token (see artist_ical)."""
    from backend.services import calendar_feed
    subscribed = bool(token) and calendar_feed.authorize(db, "venue", venue_id, token)
    if not subscribed:
        if token:
            raise HTTPException(403, "This calendar link is no longer valid")
        if user is None:
            raise HTTPException(401, "Not logged in")
        from backend.utils import check_venue_access
        check_venue_access(db, venue_id, user.id)

    venue = db.execute(
        text("SELECT venue_name, address_line_1, city, state, postal_code, timezone "
             "FROM venues WHERE id = :vid"),
        {"vid": venue_id}
    ).mappings().first()
    venue_name = venue["venue_name"] if venue else "Venue"
    venue_tz = _ical_tz(venue.get("timezone") if venue else None,
                        venue.get("state") if venue else None)
    venue_addr = ", ".join(filter(None, [
        venue["address_line_1"], venue["city"], venue["state"], venue["postal_code"]
    ])) if venue else ""

    rows = db.execute(
        text("""
            SELECT g.id, g.date, g.start_time, g.end_time, g.title, g.notes,
                   g.pay, g.status, g.artist_type, g.is_multi_slot,
                   a.name as artist_name
            FROM gigs g
            LEFT JOIN artists a ON g.artist_id = a.id
            WHERE g.venue_id = :vid
              AND g.status NOT IN ('cancelled', 'deleted')
              AND g.date >= date('now', '-1 day')
            ORDER BY g.date ASC
        """),
        {"vid": venue_id}
    ).mappings().all()

    from backend.services.email_dispatch import format_pay_summary_with_sign

    # Door-aware: multi-slot gigs can have different deal terms per slot
    # (one slot flat, another door). Fetch every booked/pending slot
    # in one round-trip then group per gig — one round trip beats N+1
    # SELECTs even when the venue has many gigs. For single-slot gigs
    # this stays a no-op (the helper falls back to gigs.pay below).
    gig_ids = [r["id"] for r in rows]
    slots_by_gig = {}
    if gig_ids:
        slot_rows = db.execute(
            text("""
                SELECT gs.gig_id, gs.slot_number, gs.pay, gs.deal_type,
                       gs.door_pct, gs.guarantee_cents,
                       gs.start_time, gs.end_time, gs.artist_id,
                       a.name AS artist_name
                FROM gig_slots gs
                LEFT JOIN artists a ON a.id = gs.artist_id
                WHERE gs.gig_id IN :gids
                  AND gs.status IN ('booked','pending_contract','awaiting_venue_contract')
                ORDER BY gs.gig_id, gs.slot_number
            """).bindparams(__import__('sqlalchemy').bindparam("gids", expanding=True)),
            {"gids": gig_ids}
        ).mappings().all()
        for s in slot_rows:
            slots_by_gig.setdefault(s["gig_id"], []).append(dict(s))

    events = []
    for r in rows:
        parts = []
        slots = slots_by_gig.get(r["id"]) or []
        # EVERY act on the date (2026-11-18). This read `gigs.artist_id`,
        # the legacy single-slot column, so a venue's own calendar named
        # one artist on a two-act night -- and nobody at all on a gig
        # booked slot-by-slot, where that column stays NULL. The slots
        # are already in hand; name them from there.
        _who = _ga.ics_line(slots)
        if _who:
            parts.append(_who)
        elif r["artist_type"]:
            parts.append(f"Type: {r['artist_type']}")

        # Pay line(s) — multi-slot gigs render per-slot terms so a
        # mixed flat+door gig shows both: "Pay: Slot 1 $50.00; Slot 2
        # $25.00 guarantee + 20% of door". Single-slot uses the gig.pay
        # fallback inside the helper.
        # 2026-09-10: switched the branch from is_multi_slot to the actual
        # semantic — does this gig have multiple slots worth breaking out
        # separately? Post-backfill every gig is is_multi_slot=1, so the
        # old flag no longer distinguished "1 slot" from "2+ slots".
        if len(slots) > 1:
            pay_lines = []
            for s in slots:
                # `!= "$0.00"` dropped a charity slot from the line --
                # comparing a FORMATTED string to decide whether a figure
                # exists, which cannot tell "free" from "unset" either.
                pay_str = format_pay_summary_with_sign(s)
                if pay_str:
                    pay_lines.append(f"Slot {s['slot_number']} {pay_str}")
            if pay_lines:
                parts.append("Pay: " + "; ".join(pay_lines))
        else:
            # Single-slot: use the one slot's terms if booked, else the
            # gig-level pay column for the legacy / not-yet-booked case.
            probe = slots[0] if slots else {"pay": r["pay"]}
            parts.append(
                f"Pay: {format_pay_summary_with_sign(probe, fallback_pay=r['pay'])}")
        if r["notes"]:
            parts.append(f"Notes: {r['notes']}")
        status_label = {"open": "Open", "booked": "Booked", "pending_contract": "Pending Contract"}.get(r["status"], r["status"].title())
        parts.append(f"Status: {status_label}")

        # Same fix on the SUMMARY, which is the only line most calendar
        # apps show in a month view: name every act, not gigs.artist_id.
        _names = _ga.name_list(slots) or r["artist_name"]
        summary = r["title"] or (f"{_names} @ {venue_name}" if _names
                                 else f"{r['artist_type'] or 'Event'} @ {venue_name}")
        events.append({
            "id": r["id"],
            "uid": _make_uid(r["id"], f"-venue{venue_id}"),
            "date": r["date"],
            "start_time": r["start_time"],
            "end_time": r["end_time"],
            "summary": summary,
            "location": venue_addr,
            "description": "\n".join(parts),
            # One venue, so one zone for every event in this calendar.
            "tz": venue_tz,
        })

    ics = _build_ical(events, f"{venue_name} – GigsFill Calendar")
    filename = f"gigsfill-{venue_name.lower().replace(' ', '-')}.ics"
    return _Response(
        content=ics,
        media_type="text/calendar; charset=utf-8",
        # A subscription is fetched by a calendar app, not saved by a person,
        # so it is served inline. The download button still gets `attachment`.
        headers={"Content-Disposition": (
            f'inline; filename="{filename}"' if subscribed
            else f'attachment; filename="{filename}"')}
    )


# ============================================================
# HOLD GIG — Phase 2: artist-facing accept/decline endpoints
# ============================================================
# Token-based public endpoints (no auth) so the artist can act from
# their email without logging in. Tokens are 24-byte URL-safe random
# (~192 bits entropy), one-use semantics (offer_declined=1 set on
# both accept + decline), expire 24h after the offer is sent.

def _venue_requires_contract_for_booking(db, venue_id: int, artist_id: int) -> bool:
    """True when the venue has an active contract that requires signing
    on booking. Mirrors the check in artist.book-gigs.js Book flow:
    `/api/venues/{vid}/contracts/active` returns has_contract + require_for_booking.
    Used by the email-link Hold-accept endpoints to detect whether a
    booking needs to flow through contract signing (in which case we
    redirect to the in-app calendar where the existing signing modal
    runs) vs. fast-path direct book.
    """
    try:
        row = db.execute(
            text("""SELECT COALESCE(require_for_booking, 0) as require_for_booking
                    FROM venue_contracts
                    WHERE venue_id = :vid AND is_active = 1
                    LIMIT 1"""),
            {"vid": venue_id}
        ).first()
        return bool(row and int(row[0] or 0))
    except Exception as _ce:
        logger.warning(f"[HOLD] contract-required check failed venue={venue_id}: {_ce}")
        return False


def _hold_redirect_to_contract_landing(token: str, gig_id: int, slot_id, venue_name: str,
                                        gig_date: str, artist_id=None) -> str:
    """Render an HTML landing page that points the artist to the in-app
    contract signing flow. Used when the email-link path would have
    booked directly but the venue requires a contract.

    The deep link includes `hold_book=<token>:<slot_id>` so the artist
    calendar page can auto-trigger the in-app Book flow (which already
    handles contract signing).

    IT MUST ALSO CARRY `artist_id`, and for six months it did not
    (2026-12-05, the owner: *"I sign in to the site, but get No Artist
    Selected error, then just back to sign in page"*). This docstring
    used to claim the page derived the act from the session and the
    calendar selector; it does not and never has --
    `artist.book-gigs.js` reads `artist_id` off `location.search` as its
    THIRD statement and, finding none, alerts "No artist selected" and
    `return`s, which aborts the whole module before anything paints. So
    the one link out of the contract wall was a dead end for every
    offer at a venue that requires a contract on booking.

    The hash is not the problem and is left alone: `hold-offers-banner.
    js` really does read `#hold_book=`, and `auth.guard.js` carries
    `pathname + search + hash` through the login bounce, so the act
    survives the sign-in this page tells the artist to do. The query
    goes BEFORE the fragment, and `_autoTriggerHoldBookFromHash`
    rewrites only the hash (`pathname + search`), so `artist_id`
    survives that too.

    `artist_id` is optional in the signature only so a future caller
    without one still renders a page; every live caller passes it, and
    `tests/test_an_offer_out_is_visible.py` fails if the act goes
    missing from the link again.
    """
    sid_part = f":{int(slot_id)}" if slot_id else ""
    aid_part = f"?artist_id={int(artist_id)}" if artist_id else ""
    # Audit fix (Jul 1 2026 regression sweep): venue_name is venue-controlled
    # input and was previously interpolated raw — same XSS class the Jul 1
    # frontend batch closed. gig_date is a canonical YYYY-MM-DD string but
    # escape defensively.
    safe_venue = _h_esc(venue_name or 'The venue')
    safe_date = _h_esc(str(gig_date or '')[:10])
    safe_link = _h_esc(
        f"/app/artist-book-gigs.html{aid_part}#hold_book={token}{sid_part}")
    inner = f"""<h1 style="color:#a78bfa;">Sign your contract to confirm</h1>
<p style="margin:0 0 16px 0;color:#cbd5e1;font-size:0.95rem;">
  <b>{safe_venue}</b> requires a contract on booking for the gig on <b>{safe_date}</b>.
  We've taken you out of the email flow so you can review and sign it inside GigsFill.
</p>
<p style="margin:0 0 20px 0;color:#94a3b8;font-size:0.86rem;">
  Sign in (if you aren't already), then click the gig on your calendar — the contract opens
  automatically. Your hold offer is still in flight; nothing's been booked yet.
</p>
<a href="{safe_link}" style="display:inline-block;background:#7c6bff;color:#fff;text-decoration:none;
   padding:11px 22px;border-radius:6px;font-size:0.92rem;font-weight:600;">
  Open My Calendar to Sign &amp; Book
</a>
<p style="margin:18px 0 0 0;color:#94a3b8;font-size:0.78rem;">
  Or, if you'd rather decline, you can do that from your inbox — the email's red Decline button
  still works.
</p>"""
    return _hold_page_shell(title="Sign your contract to confirm", inner_html=inner, accent="#a78bfa")


@router.get("/hold/respond/{token}", include_in_schema=False)
def hold_respond_landing(token: str, db=Depends(get_db)):
    """Artist clicks the green Accept button in the email. Two flows:
       - Single open slot: book it immediately + show a confirmation page
       - Multi-slot: show a slot picker page so the artist chooses

    Returns HTML directly (not a JSON response) since this is a public
    email-link endpoint, not a JS-driven page.
    """
    from sqlalchemy import text
    from fastapi.responses import HTMLResponse
    from backend.services.gig_hold import (
        respond_to_hold_offer, _list_open_hold_slots,
        offered_slots, _fmt_time,
    )

    # Look up the offer to see how many slots are open
    row = db.execute(
        text("""SELECT wl.gig_id, wl.artist_id, wl.offer_expires_at, wl.offer_declined,
                       g.hold_status, g.date, g.title, g.is_multi_slot,
                       -- `g.pay` SELECTED for `effective_pay_or_none`'s
                       -- slot-then-gig fallback below. Without it a slot
                       -- with no figure of its own, on a gig that HAS
                       -- one, would quote TBD -- `.get()` answers None
                       -- and None reads as "nobody priced it".
                       g.pay,
                       g.venue_id, v.venue_name
                FROM gig_waitlist wl
                JOIN gigs g ON g.id = wl.gig_id
                JOIN venues v ON v.id = g.venue_id
                WHERE wl.offer_token = :tok AND wl.source = 'hold'
                LIMIT 1"""),
        {"tok": token}
    ).mappings().first()
    if not row:
        return HTMLResponse(_hold_simple_page(
            "Link no longer valid",
            "This offer link isn't valid. It may have been replaced by a newer one — check your inbox for the latest."
        ))
    if row["offer_declined"]:
        return HTMLResponse(_hold_simple_page(
            "Already responded",
            "Thanks — you've already responded to this offer."
        ))
    if row["hold_status"] != "active":
        return HTMLResponse(_hold_simple_page(
            "Offer no longer active",
            "This hold is no longer active. The venue may have cancelled or opened the gig already."
        ))
    # Show ONLY the slots this act is being offered: the type filter (a DJ
    # offered a Live Band + DJ night sees the DJ slot) narrowed to the slot
    # the venue picked, when it picked one.
    #
    # This page matters most of the four. `respond_to_hold_offer` refuses a
    # slot the act was not offered and tells it to *"open the link in your
    # email again to accept the one the venue picked for you"* -- and until
    # 2026-11-25d that link landed here, on a picker offering both. The
    # advice was a loop.
    open_slots, _picked_slot, _picked_gone = offered_slots(
        db, row["gig_id"], row["artist_id"], token=token)
    if _picked_slot and _picked_gone:
        # Its own page, not the "no matching slots" one below, which talks
        # about moving on to the next artist -- there is no queue behind a
        # hand-picked offer, and the venue has to decide again.
        # Heading and sentence both from `gig_hold`, which owns the three
        # reasons. This page had its own copy of two of them and no third
        # (2026-11-27) -- so a night the venue had rewritten was announced
        # here as a slot somebody else had taken.
        from backend.services.gig_hold import (picked_slot_heading,
                                               picked_slot_message)
        return HTMLResponse(_hold_simple_page(
            picked_slot_heading(_picked_gone),
            picked_slot_message(_picked_gone)))
    if not open_slots:
        any_open = _list_open_hold_slots(db, row["gig_id"])
        if not any_open:
            return HTMLResponse(_hold_simple_page(
                "All slots booked",
                "Every slot on this gig has already been booked. Thanks for the quick response — sorry we missed you on this one."
            ))
        return HTMLResponse(_hold_simple_page(
            "No matching slots",
            "None of the open slots match your artist type. We've let the venue know — they'll move on to the next artist on their list."
        ))

    # Contract-required redirect (Jun 2026): if the venue requires a
    # contract on booking, the email-link path can't sign one — punt
    # the artist to the in-app calendar where the existing signing
    # modal runs. Done BEFORE the single-slot fast-book to avoid
    # booking before the contract is signed.
    if _venue_requires_contract_for_booking(db, row["venue_id"], row["artist_id"]):
        # Single-slot: pass the slot id in the deep link so the calendar
        # can auto-trigger the right Book button. Multi-slot: omit the
        # slot id and let the artist pick from the in-app Pending Offer
        # panel (which shows all matching slots).
        slot_for_link = int(open_slots[0]["id"]) if len(open_slots) == 1 else None
        return HTMLResponse(_hold_redirect_to_contract_landing(
            token, row["gig_id"], slot_for_link,
            row["venue_name"], str(row["date"]),
            artist_id=row["artist_id"]
        ))

    # Single-slot path: book + confirm in one shot.
    #
    # This books on a bare GET, which is why the sibling decline route has
    # prefetch defense -- mail clients and Slack follow links to unfurl
    # them. The repo accepts that for a gig with ONE bookable slot ("no
    # choice to make"), and narrowing to `picked_slot_id` must not quietly
    # extend it to every hand-picked offer on a multi-slot night: that
    # would be a booking the act never clicked for. So the gate asks the
    # pre-narrowing question, and a narrowed offer goes to the picker
    # below, whose Book button is a POST (2026-11-25d).
    _fast_book = len(open_slots) == 1
    if _fast_book and _picked_slot:
        from backend.services.gig_hold import _list_matching_open_slots as _lm
        if len(_lm(db, row["gig_id"], row["artist_id"])) > 1:
            _fast_book = False
    if _fast_book:
        result = respond_to_hold_offer(db, token=token, action="accept", slot_id=int(open_slots[0]["id"]))
        if result.get("ok"):
            s = open_slots[0]
            return HTMLResponse(_hold_simple_page(
                "Booked!",
                f"You're confirmed for <b>{row['venue_name']}</b> on <b>{row['date']}</b> ({_fmt_time(s['start_time'])} – {_fmt_time(s['end_time'])}). The venue's been notified.",
                color="#059669"
            ))
        return HTMLResponse(_hold_simple_page("Something went wrong", result.get("message") or "Please try again or contact support."))

    # Multi-slot: show a picker — precompute effective pay (override
    # for flat slots) so the picker renders what the artist will actually
    # be paid.
    # `effective_pay_or_none`, not `_effective_pay_for_artist`
    # (2026-12-02). `_hold_slot_picker_page` reads
    # `effective_pay if ... is not None else s["pay"]` and then formats
    # with `gig_pay.pay_text` -- correct code whose guard could never
    # fire, because the old helper ends in `float(slot.pay or 0)` and
    # always returned a float. The TBD fix of 2026-12-01 was inert here
    # for exactly the case it was written for.
    from backend.services.gig_hold import effective_pay_or_none as _heff
    slots_for_picker = []
    for s in open_slots:
        d = dict(s)
        d["effective_pay"] = _heff(db, s, row["venue_id"], row["artist_id"],
                                   gig=dict(row) if row else None)
        slots_for_picker.append(d)
    return HTMLResponse(_hold_slot_picker_page(
        token, row, slots_for_picker, picked=bool(_picked_slot)))


def _resolve_hold_token(db, token: str):
    """Look up a per-gig hold offer-token's artist + venue + date without
    firing the decline. Returns a mapping or None."""
    return db.execute(
        text("""SELECT wl.artist_id, wl.gig_id, wl.offer_declined,
                       g.date, g.venue_id,
                       v.venue_name,
                       a.name as artist_name,
                       a.user_id as artist_user_id
                FROM gig_waitlist wl
                JOIN gigs g ON g.id = wl.gig_id
                JOIN venues v ON v.id = g.venue_id
                JOIN artists a ON a.id = wl.artist_id
                WHERE wl.offer_token = :tok AND wl.source = 'hold'
                LIMIT 1"""),
        {"tok": token}
    ).mappings().first()


def _decline_reason_max() -> int:
    """The server's cap, so the textarea and the truncation agree.

    Imported lazily and defaulted, for the reason every other import in
    this module is lazy: `routes/gigs.py` and `services/gig_hold.py`
    import each other, and a module-level import here is a cycle. The
    fallback only matters if that import breaks, in which case a form
    that accepts a little too much is better than one that raises.
    """
    try:
        from backend.services.gig_hold import DECLINE_REASON_MAX
        return int(DECLINE_REASON_MAX)
    except Exception:
        return 1000


def _hold_decline_form(token: str, info, action: str = "/hold/decline/",
                       many: int = 0) -> str:
    """The decline page: why, then Submit Decline.

    2026-12-07, the owner: *"let's make the decline offers go to a splash
    page with a text input for Reason and a final Submit Decline
    button."*

    THE REASON IS OPTIONAL and the button says so. A required field here
    is a decline that does not get submitted -- the person is on a phone,
    in an email, turning work down -- and the venue needs the NO far more
    than it needs the why. The Submit button is therefore the plain
    action, not a second step gated on the textarea.

    `_hold_page_shell` rather than `_hold_simple_page` because the body
    holds a <form>, which cannot nest inside the shell's <p>. The shell
    is already the site's dark card.

    `many` is the number of nights a series decline covers, so that page
    can say what is being turned down without a second template.
    """
    safe_venue = _h_esc(info.get("venue_name") or "the venue")
    safe_artist = _h_esc(info.get("artist_name") or "you")
    safe_date = _h_esc(str(info.get("date") or "")[:10])
    what = (f"all <strong>{int(many)}</strong> remaining nights"
            if many and int(many) > 1 else f"<strong>{safe_date}</strong>")
    return _hold_page_shell(
        title="Decline this offer",
        accent="#ef4444",
        inner_html=(
            f"<h1 style='color:#f8fafc;'>Decline this offer?</h1>"
            f"<p style='margin:0 0 18px;color:#cbd5e1;font-size:0.95rem;"
            f"line-height:1.6;'>You're about to decline {safe_venue}'s "
            f"offer for {what} on behalf of <strong>{safe_artist}</strong>."
            f"</p>"
            f"<form method='POST' action='{action}{_h_esc(token)}'>"
            f"<label for='declineReason' style='display:block;margin:0 0 6px;"
            f"font-size:0.82rem;font-weight:600;color:#cbd5e1;'>"
            f"Reason <span style='font-weight:400;color:#94a3b8;'>"
            f"(optional \u2014 the venue will see this)</span></label>"
            f"<textarea id='declineReason' name='reason' rows='4' "
            f"maxlength='{_decline_reason_max()}' "
            f"placeholder='Already booked that night, pay is below our "
            f"rate, too far to travel\u2026' "
            f"style='width:100%;box-sizing:border-box;padding:11px 13px;"
            f"background:#0f1419;color:#f8fafc;border:1px solid "
            f"rgba(148,163,184,0.25);border-radius:8px;font-size:15px;"
            f"font-family:inherit;line-height:1.5;resize:vertical;'>"
            f"</textarea>"
            f"<p style='margin:8px 0 0;font-size:12.5px;color:#94a3b8;"
            f"line-height:1.6;'>Saying why helps them offer you something "
            f"that fits next time. Leave it blank if you'd rather not.</p>"
            f"<button type='submit' style='margin-top:18px;width:100%;"
            f"box-sizing:border-box;padding:14px 26px;background:#ef4444;"
            f"color:#ffffff;border:0;border-radius:10px;font-weight:700;"
            f"cursor:pointer;font-size:16px;font-family:inherit;"
            f"min-height:48px;'>Submit Decline</button>"
            f"</form>"
            f"<p style='margin-top:16px;font-size:13px;color:#6b7280;'>"
            f"If this wasn't you, close this tab \u2014 nothing has been "
            f"declined yet.</p>"
        ),
    )


@router.get("/hold/decline/{token}", include_in_schema=False)
def hold_decline_landing(token: str,
                         user=Depends(get_optional_user),
                         db=Depends(get_db)):
    """Email-link landing for per-gig hold decline.

    Prefetch defense (Jul 1 2026, mirrors the series-hold Y3 fix): Gmail/
    Outlook/Slack auto-GET links in incoming mail to render previews. A
    one-click GET-that-mutates would fire the decline before the artist
    ever clicked. Behavior:

      - Logged-in caller who owns the token's artist → execute decline
        immediately (one-click as before).
      - Anyone else → render a confirmation page whose POST form performs
        the actual decline. GET no longer mutates state in the un-auth'd
        case, so prefetchers can't trigger anything.
    """
    from fastapi.responses import HTMLResponse
    from backend.services.gig_hold import respond_to_hold_offer
    info = _resolve_hold_token(db, token)
    if not info:
        return HTMLResponse(_hold_simple_page(
            "Offer not found",
            "This hold link is invalid or has already been cleaned up.",
        ), status_code=404)
    if int(info["offer_declined"] or 0) == 1:
        return HTMLResponse(_hold_simple_page(
            "Already responded",
            "This offer has already been handled.",
        ), status_code=410)

    artist_owns_caller = bool(user) and int(user.id) == int(info["artist_user_id"] or 0)
    if not artist_owns_caller and user:
        # entity_users fallback (managed-artist users)
        try:
            _euser = db.execute(
                text("""SELECT 1 FROM entity_users
                        WHERE entity_type='artist' AND entity_id=:aid AND user_id=:uid"""),
                {"aid": info["artist_id"], "uid": user.id}
            ).first()
            artist_owns_caller = bool(_euser)
        except Exception:
            pass

    # EVERY caller gets the form now (2026-12-07), signed in or not.
    #
    # A logged-in owner used to decline in one click, straight off this
    # GET -- which left nowhere to say WHY. The owner: *"when artist
    # declines offer, the splash page just confirms it, but we don't let
    # them enter a reason that the venue will see... let's make the
    # decline offers go to a splash page with a text input for Reason and
    # a final Submit Decline button."*
    #
    # It also closes the last GET-that-mutates on this route for good.
    # The prefetch defense below used to apply to un-auth'd callers only,
    # so a signed-in artist whose mail client prefetched the link
    # declined the offer without ever seeing it -- the one case the Jul
    # 2026 fix did not cover, because it reasoned about who the caller
    # was rather than about which verb was doing the writing.
    return HTMLResponse(_hold_decline_form(token, info))


@router.post("/hold/decline/{token}", include_in_schema=False)
async def hold_decline_submit(token: str, request: Request, db=Depends(get_db)):
    """Form-POST target for the decline page. Fires the actual decline
    only after the artist explicitly submits it — GET prefetchers cannot
    reach this path.

    `reason` is the act's own words and is OPTIONAL: a decline that
    cannot be submitted without filling a box is worse than a decline
    with no reason, because the venue needs the NO far more than the why
    and a blocked form leaves the night held.
    """
    from fastapi.responses import HTMLResponse
    from backend.services.gig_hold import respond_to_hold_offer
    try:
        _form = await request.form()
        _why = str(_form.get("reason") or "")
    except Exception:
        # A body we cannot read must not cost the decline itself.
        _why = ""
    result = respond_to_hold_offer(db, token=token, action="decline",
                                   decline_reason=_why)
    if result.get("ok"):
        return HTMLResponse(_hold_simple_page(
            "Thanks for letting us know",
            ("We've passed your note on to the venue."
             if _why.strip() else
             "We've told the venue.")
            + " Catch you on the next one.",
            color="#6b7280"
        ))
    return HTMLResponse(_hold_simple_page(
        "Already responded",
        result.get("message") or "This offer has already been handled."
    ))


@router.post("/hold/accept/{token}", include_in_schema=False)
def hold_accept_slot(token: str, request: Request,
                     slot_id: int = Query(...), db=Depends(get_db)):
    """Accept a hold offer for a specific slot.

    Dual-mode response based on Accept header:
      - Accept: application/json  → JSON {ok, message} (used by the
        artist banner so it can surface backend error messages like
        "Stripe not set up" / "Frequency conflict" rather than the
        generic "✗ Failed" toast).
      - Anything else → HTML landing page (used by the email link's
        multi-slot picker form which expects a rendered confirmation
        on the next request).
    """
    from fastapi.responses import HTMLResponse, JSONResponse
    from backend.services.gig_hold import respond_to_hold_offer
    wants_json = "application/json" in (request.headers.get("accept") or "").lower()

    # Contract-required redirect (Jun 2026): the multi-slot picker
    # form submits here. Before booking, check if the venue requires
    # a contract on booking. If so:
    #   - JSON caller (in-app banner): the banner already does its
    #     own contract check + signing modal upstream, so it should
    #     never reach this branch. We still respond with a clear
    #     error so any future caller surfaces it.
    #   - HTML caller (email-link picker): redirect to the in-app
    #     calendar so the artist can sign + book through the existing
    #     flow.
    ctx_row = db.execute(
        text("""SELECT wl.gig_id, wl.artist_id,
                       g.venue_id, g.date, v.venue_name
                FROM gig_waitlist wl
                JOIN gigs g ON g.id = wl.gig_id
                JOIN venues v ON v.id = g.venue_id
                WHERE wl.offer_token = :tok AND wl.source = 'hold'
                LIMIT 1"""),
        {"tok": token}
    ).mappings().first()
    # A hold offer sent before the venue was suspended must not turn into a
    # booking afterwards. Mirrors the contract branch's dual-mode reply so
    # an email-link click lands on a page, not raw JSON.
    from backend.services.venue_suspension import suspension_reason
    if ctx_row and suspension_reason(db, ctx_row["venue_id"]):
        _sus_msg = ("This gig is on hold — the venue has an unresolved "
                    "payment issue on their account. Nothing has been booked.")
        if wants_json:
            return JSONResponse(
                content={"ok": False, "venue_suspended": True, "message": _sus_msg},
                status_code=409,
            )
        # Amber, not the default purple: the offer is paused, not gone, and
        # the page should not read like a hard error the artist caused.
        return HTMLResponse(_hold_simple_page(
            "This offer is on hold",
            "The venue has an unresolved payment issue on their account, so "
            "we have paused bookings for them. <strong>Nothing has been "
            "booked and you have not lost your place</strong> — if they "
            "sort their payment method out the offer is live again and we "
            "will email you. Nothing you need to do in the meantime.",
            color="#fbbf24"))

    if ctx_row and _venue_requires_contract_for_booking(db, ctx_row["venue_id"], ctx_row["artist_id"]):
        if wants_json:
            return JSONResponse(
                content={"ok": False, "requires_contract": True,
                         "message": "This venue requires a contract on booking. Use the in-app Pending Offer panel to sign."},
                status_code=409,
            )
        return HTMLResponse(_hold_redirect_to_contract_landing(
            token, ctx_row["gig_id"], int(slot_id),
            ctx_row["venue_name"], str(ctx_row["date"]),
            artist_id=ctx_row["artist_id"]
        ))

    result = respond_to_hold_offer(db, token=token, action="accept", slot_id=int(slot_id))
    if wants_json:
        # Use the 4xx range on failures so the banner's res.ok branch
        # also flips false (defense-in-depth alongside the explicit
        # {ok: false} body check on the frontend).
        status_code = 200 if result.get("ok") else 400
        return JSONResponse(content=result, status_code=status_code)
    if result.get("ok"):
        return HTMLResponse(_hold_simple_page(
            "Booked!",
            "You're confirmed. The venue's been notified.",
            color="#059669"
        ))
    return HTMLResponse(_hold_simple_page("Could not book", result.get("message") or "Please try again."))


def _hold_page_shell(title: str, inner_html: str, accent: str = "#a78bfa") -> str:
    """Dark-themed landing page matching the site (bg #0a0e17, card
    #151b28, purple accent). Replaced the prior white-on-grey email
    look (Jun 2026) since clicking an email link should land on a
    page that feels like GigsFill, not a transactional-email card."""
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><title>{title} — GigsFill</title>
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<style>
  body{{margin:0;padding:0;background:#0a0e17;color:#f8fafc;font-family:'Inter',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;line-height:1.5;}}
  a{{color:{accent};}}
  .hold-card{{max-width:580px;margin:48px auto;background:#151b28;border:1px solid rgba(148,163,184,0.12);border-radius:12px;overflow:hidden;}}
  .hold-card-header{{padding:24px 32px;border-bottom:1px solid rgba(148,163,184,0.12);}}
  .hold-card-body{{padding:28px 32px;}}
  .hold-card-footer{{padding:18px 32px;border-top:1px solid rgba(148,163,184,0.10);text-align:center;}}
  .hold-card-footer p{{margin:0;color:#94a3b8;font-size:12px;}}
  .hold-card-footer a{{color:#a78bfa;text-decoration:none;}}
  h1{{margin:0 0 12px 0;font-size:1.4rem;font-weight:700;color:#f8fafc;}}
  .accent{{color:{accent};font-weight:700;}}
  .muted{{color:#94a3b8;font-size:0.86rem;}}
</style>
</head>
<body>
<div class="hold-card">
  <div class="hold-card-header">
    <img src="https://gigsfill.com/app/static/img/gigsfill-logo.png" alt="GigsFill" width="160" style="display:block;height:auto;">
  </div>
  <div class="hold-card-body">
    {inner_html}
  </div>
  <div class="hold-card-footer">
    <p>&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com">gigsfill.com</a></p>
  </div>
</div>
</body></html>"""


def _hold_simple_page(title: str, body_html: str, color: str = "#a78bfa") -> str:
    """Simple confirmation page in the dark site theme."""
    inner = f"""<h1 style="color:{color};">{title}</h1>
<p style="margin:0;color:#cbd5e1;font-size:0.95rem;line-height:1.6;">{body_html}</p>"""
    return _hold_page_shell(title=title, inner_html=inner, accent=color)


def _hold_slot_picker_page(token: str, row, open_slots, picked: bool = False) -> str:
    """Multi-slot landing page in the dark site theme. Each slot is a
    purple-bordered card with one 'Book' button + a Decline link at
    the bottom.

    `picked` means the venue chose this slot for this act, so `open_slots`
    is the one it chose rather than everything the act could play. Three
    sentences here are false in that case and each one matters: there is
    nothing to "pick", the count is not the night's open slots, and there
    is no rotation to "move on to" behind a hand-picked offer."""
    from backend.services.gig_hold import _fmt_time
    def _esc(s):
        return str(s or '').replace("&","&amp;").replace("<","&lt;").replace(">","&gt;").replace('"',"&quot;")
    venue_name = _esc(row["venue_name"] or "the venue")
    # Hyperlink the venue name to their public profile so the artist
    # can size up the venue before accepting (per user request).
    venue_id = None
    try:
        from sqlalchemy import text as _vt
        venue_id = row["venue_id"] if "venue_id" in row.keys() else None
    except Exception:
        pass
    if venue_id:
        venue = (f'<a href="https://gigsfill.com/app/venue-profile.html?venue_id={int(venue_id)}" '
                 f'target="_blank" rel="noopener" '
                 f'style="color:#a78bfa;text-decoration:none;border-bottom:1px dashed rgba(167,139,250,0.45);font-weight:700;">'
                 f'{venue_name}</a>')
    else:
        venue = venue_name
    date = _esc(str(row["date"]))
    title_html = ""
    if row.get("title"):
        title_html = f'<div class="muted" style="margin-bottom:4px;">"{_esc(row["title"])}"</div>'
    rows_html = ""
    for s in open_slots:
        time_str = f"{_fmt_time(s['start_time'])} – {_fmt_time(s['end_time'])}"
        # Unified override rule (Jun 2026): use the precomputed
        # effective_pay (which already applies the override to both
        # flat and door slots) as the dollar amount. Door slots
        # additionally append the door%.
        # Imported HERE, not relied on from module scope: every `_gp` in
        # this file is a LOCAL import inside its own function, and this
        # one had none -- `_gp.pay_text` would have raised NameError and
        # 500'd the page an artist reaches from their offer email, which
        # is worse than the figure it was added to fix.
        from backend.services import gig_pay as _gp
        # THREE STATES, ONE FORMATTER (2026-12-01, the owner on the
        # Confirm-your-slot page: *"the pay is TBD, so it should say that
        # instead of $0"*). `(s.get("pay") or 0)` is the collapse
        # `gig_pay.pay_text` exists to end: NULL means nobody has priced
        # the night, 0 means a charity night somebody chose, and `or 0`
        # turned the first into the second -- telling an act deciding
        # whether to take a booking that it paid nothing.
        #
        # `pay_text` carries its own "$" for a figure and answers "TBD"
        # WITHOUT one, which is why the trimming it replaces is gone too:
        # "$TBD" is not a thing, and every other gig-detail surface on
        # the platform already reads "$300.00" from this same helper.
        _raw = (s.get("effective_pay") if s.get("effective_pay") is not None
                else s.get("pay"))
        eff_fmt = _gp.pay_text(_raw)
        if (s.get("deal_type") or "flat").lower() == "door":
            pay_html = f"{eff_fmt} + {int(s.get('door_pct') or 0)}% door"
        else:
            pay_html = eff_fmt
        rows_html += f"""
<form method="POST" action="/hold/accept/{token}?slot_id={int(s['id'])}" style="margin:0 0 10px 0;">
  <div style="display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;background:rgba(124,107,255,0.08);border:1px solid rgba(124,107,255,0.35);border-radius:8px;padding:14px 16px;">
    <div>
      <div style="font-size:0.95rem;font-weight:600;color:#f8fafc;">Slot {s['slot_number']}</div>
      <div style="font-size:0.86rem;color:#cbd5e1;margin-top:2px;">{time_str}  ·  <span style="color:#22c55e;font-weight:700;">{pay_html}</span></div>
    </div>
    <button type="submit"
      title="Book this slot now."
      style="background:#7c6bff;color:#fff;border:none;padding:9px 18px;border-radius:6px;font-size:0.86rem;font-weight:600;cursor:pointer;">Book this slot</button>
  </div>
</form>"""
    _one = open_slots[0] if len(open_slots) == 1 else None
    if picked and _one is not None:
        heading = "Confirm your slot"
        lede = (f"The venue picked <b style=\"color:#f8fafc;\">Slot "
                f"{_one['slot_number']}</b> for you. Booking it confirms "
                f"the night.")
        decline_tail = "and we'll let the venue know."
    else:
        heading = "Pick the slot you want"
        lede = (f"{len(open_slots)} open slot"
                f"{'s' if len(open_slots) != 1 else ''} — pick the one "
                f"you want.")
        decline_tail = "and we'll move on to the next artist."
    inner = f"""<h1 style="color:#fcd34d;">{heading}</h1>
<p style="margin:0 0 14px 0;color:#cbd5e1;font-size:0.95rem;">
  <span class="accent">{venue}</span> &middot; <span style="color:#f8fafc;font-weight:600;">{date}</span>
</p>
{title_html}
<div class="muted" style="margin-bottom:18px;">{lede}</div>
{rows_html}
<p style="margin:18px 0 0 0;font-size:0.84rem;color:#94a3b8;">
  Or <a href="/hold/decline/{token}" style="color:#f87171;text-decoration:underline;font-weight:600;"
      title="Decline if you are unable to perform on this day.">decline this offer</a>
  {decline_tail}
</p>"""
    return _hold_page_shell(title=heading, inner_html=inner, accent="#fcd34d")


# ============================================================
# HOLD GIG — Phase 4: venue management endpoints
# ============================================================
# Venue sees the live state of the hold + can intervene mid-cycle.
# All require check_venue_access (state-changing — only the venue
# that created the gig can touch the hold).

@router.get("/api/gigs/{gig_id}/hold-status")
def get_hold_status(gig_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Returns the live hold state + waitlist for venue UI rendering.
    Read-only; safe to poll. Per-row state derived from gig_waitlist
    flags + open slot count, so the venue sees who's been offered,
    who declined/expired, who's still queued, who accepted (and into
    which slot)."""
    from backend.utils import check_venue_access
    gig = db.execute(
        text("""SELECT id, venue_id, hold_status, hold_offer_window_hours,
                       date, status, recurring_group_id
                FROM gigs WHERE id = :gid"""),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, gig["venue_id"], user.id)
    if not gig["hold_status"]:
        return {"is_held": False}

    # Waitlist with per-row state derivation
    rows = db.execute(
        text("""SELECT wl.artist_id, wl.position, wl.offer_sent,
                       wl.offer_sent_at, wl.offer_expires_at,
                       wl.offer_declined, wl.reminder_sent_at,
                       COALESCE(wl.added_post_creation, 0) as added_post_creation,
                       a.name as artist_name
                FROM gig_waitlist wl
                LEFT JOIN artists a ON a.id = wl.artist_id
                WHERE wl.gig_id = :gid AND wl.source = 'hold'
                ORDER BY wl.position ASC"""),
        {"gid": gig_id}
    ).mappings().all()

    # Which artists actually booked a slot via the hold? Cross-reference
    # gig_slots — any booked slot whose artist_id is in our waitlist
    # was an acceptance.
    slot_rows = db.execute(
        text("""SELECT gs.id, gs.slot_number, gs.start_time, gs.end_time,
                       gs.pay, gs.status, gs.artist_id,
                       a.name as artist_name
                FROM gig_slots gs LEFT JOIN artists a ON a.id = gs.artist_id
                WHERE gs.gig_id = :gid ORDER BY gs.slot_number"""),
        {"gid": gig_id}
    ).mappings().all()
    accepted_artist_ids = set(
        s["artist_id"] for s in slot_rows
        if s["status"] == "booked" and s["artist_id"]
    )

    from datetime import datetime as _dt
    now = _dt.utcnow()
    window_h = int(gig.get("hold_offer_window_hours") or 24)
    # For series gigs, gather every artist who booked ANOTHER gig in the
    # same series so we can label declined rows as "booked elsewhere"
    # (the artist accepted the series, just not THIS specific date).
    series_booked_by_artist = set()
    if gig.get("recurring_group_id"):
        for r in db.execute(
            text("""SELECT DISTINCT gs.artist_id, g2.id as g2_id, g2.date
                    FROM gig_slots gs JOIN gigs g2 ON g2.id = gs.gig_id
                    WHERE g2.recurring_group_id = :rgid
                      AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                      AND gs.artist_id IS NOT NULL
                      AND g2.id != :gid"""),
            {"rgid": gig["recurring_group_id"], "gid": gig_id}
        ).mappings().all():
            series_booked_by_artist.add((int(r["artist_id"]), int(r["g2_id"]), str(r["date"])[:10]))
    waitlist_out = []
    current_offer = None
    for r in rows:
        state = None
        state_reason = None
        if r["artist_id"] in accepted_artist_ids:
            state = "accepted"
        elif not r["offer_sent"]:
            state = "queued"
            # Frequency check for queued artists: compute closest existing
            # booking at this venue (any direction). If within freq_days,
            # surface so the venue knows this artist can't accept even
            # when their position comes up.
            try:
                _fr = db.execute(
                    text("""SELECT COALESCE(pa.frequency_days_override, v.artist_frequency_days) AS fd
                            FROM venues v
                            LEFT JOIN preferred_artists pa
                              ON pa.venue_id = v.id AND pa.artist_id = :aid
                            WHERE v.id = :vid"""),
                    {"aid": r["artist_id"], "vid": gig["venue_id"]}
                ).scalar() or 0
                if int(_fr) > 0:
                    _cb = db.execute(
                        text("""SELECT g3.date
                                FROM gigs g3 LEFT JOIN gig_slots gs2 ON gs2.gig_id = g3.id
                                WHERE g3.venue_id = :vid AND g3.id != :gid
                                  AND (g3.artist_id = :aid
                                       OR (gs2.artist_id = :aid
                                           AND gs2.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')))
                                ORDER BY ABS(julianday(g3.date) - julianday(:gdate)) ASC LIMIT 1"""),
                        {"vid": gig["venue_id"], "gid": gig_id, "aid": r["artist_id"],
                         "gdate": str(gig["date"])[:10]}
                    ).mappings().first()
                    if _cb:
                        _d1 = _dt.strptime(str(gig["date"])[:10], "%Y-%m-%d").date()
                        _d2 = _dt.strptime(str(_cb["date"])[:10], "%Y-%m-%d").date()
                        _diff = (_d1 - _d2).days
                        if abs(_diff) <= int(_fr):
                            state_reason = {
                                "kind": "freq_blocked",
                                "days_apart": int(abs(_diff)),
                                "direction": "before" if _diff > 0 else "after",
                                "other_date": str(_cb["date"])[:10],
                                "required": int(_fr),
                            }
            except Exception:
                pass
        elif r["offer_declined"]:
            # Distinguish actual decline / expiry / series-accept-elsewhere.
            # Series first: if the artist booked another gig in the same
            # series, this is "Booked another date" — not a real decline.
            _series_other = None
            if gig.get("recurring_group_id"):
                _other = [(g2id, d) for (aid, g2id, d) in series_booked_by_artist
                          if aid == int(r["artist_id"])]
                if _other:
                    _series_other = _other[0]
            if _series_other:
                state = "booked_elsewhere"
                state_reason = {
                    "kind": "booked_elsewhere",
                    "other_gig_id": _series_other[0],
                    "other_date": _series_other[1],
                }
            else:
                # Expiry vs explicit decline. offer_sent_at + window_h is
                # the original natural expiry. If offer_expires_at is at
                # least 95% of that window from offer_sent_at, it's the
                # natural-expiry case (sweep marked it). Otherwise the
                # artist (or backend cleanup) explicitly consumed it
                # earlier.
                _natural_expiry = False
                try:
                    _sent = _dt.strptime(str(r["offer_sent_at"]).replace("T"," ").split(".")[0], "%Y-%m-%d %H:%M:%S")
                    _exp = _dt.strptime(str(r["offer_expires_at"]).replace("T"," ").split(".")[0], "%Y-%m-%d %H:%M:%S")
                    _gap_h = (_exp - _sent).total_seconds() / 3600
                    if _gap_h >= window_h * 0.95:
                        _natural_expiry = True
                except Exception:
                    pass
                if _natural_expiry:
                    state = "expired"
                else:
                    state = "declined"
        else:
            state = "current_offer"
        hours_remaining = None
        if r["offer_expires_at"] and state == "current_offer":
            try:
                exp = _dt.strptime(str(r["offer_expires_at"]).replace("T"," ").split(".")[0], "%Y-%m-%d %H:%M:%S")
                hours_remaining = max(0, round((exp - now).total_seconds() / 3600, 1))
            except Exception:
                pass
        row_out = {
            "artist_id": r["artist_id"],
            "artist_name": r["artist_name"],
            "position": r["position"],
            "state": state,
            "state_reason": state_reason,
            "offer_sent_at": str(r["offer_sent_at"]) if r["offer_sent_at"] else None,
            "offer_expires_at": str(r["offer_expires_at"]) if r["offer_expires_at"] else None,
            "hours_remaining": hours_remaining,
            "reminder_sent": bool(r["reminder_sent_at"]),
            "added_post_creation": bool(r["added_post_creation"]),
        }
        if state == "current_offer":
            current_offer = row_out
        waitlist_out.append(row_out)

    open_slots = [s for s in slot_rows if s["status"] == "open"]
    booked_slots = [s for s in slot_rows if s["status"] == "booked"]

    # Per-bucket state (Jun 2026 — parallel-per-type rotation, Option A).
    # One bucket per distinct open-slot artist_type. Each bucket's state:
    #   'active'        : has an in-flight offer OR remaining candidates
    #   'exhausted'     : at least one artist of this type WAS queued but
    #                     all of them either declined / expired
    #   'no_candidates' : NO artist of this type was ever queued (venue
    #                     forgot to add anyone of that type)
    # Frontend renders a per-bucket notice for non-active buckets so the
    # venue can act on the dead bucket without waiting for the rest of
    # the rotation to finish.
    buckets = []
    _open_types = sorted({s["artist_type"] for s in open_slots if s.get("artist_type")})
    for _t in _open_types:
        _bucket_slots = [s for s in open_slots if s.get("artist_type") == _t]
        # In-flight offer to an artist of this type, if any
        _in_flight_row = db.execute(
            text("""SELECT wl.artist_id, wl.offer_sent_at, wl.offer_expires_at,
                           wl.reminder_sent_at, a.name as artist_name
                    FROM gig_waitlist wl
                    JOIN artists a ON a.id = wl.artist_id
                    WHERE wl.gig_id = :gid AND wl.source = 'hold'
                      AND wl.offer_sent = 1 AND wl.offer_declined = 0
                      AND a.artist_type = :t
                    LIMIT 1"""),
            {"gid": gig_id, "t": _t}
        ).mappings().first()
        _in_flight = None
        if _in_flight_row:
            _ifh_remaining = None
            if _in_flight_row["offer_expires_at"]:
                try:
                    _exp = _dt.strptime(
                        str(_in_flight_row["offer_expires_at"]).replace("T"," ").split(".")[0],
                        "%Y-%m-%d %H:%M:%S"
                    )
                    _ifh_remaining = max(0, round((_exp - now).total_seconds() / 3600, 1))
                except Exception:
                    pass
            _in_flight = {
                "artist_id": _in_flight_row["artist_id"],
                "artist_name": _in_flight_row["artist_name"],
                "offer_expires_at": str(_in_flight_row["offer_expires_at"]) if _in_flight_row["offer_expires_at"] else None,
                "hours_remaining": _ifh_remaining,
                "reminder_sent": bool(_in_flight_row["reminder_sent_at"]),
            }
        # Remaining (un-offered, un-declined) candidates for this type
        _remaining_cnt = db.execute(
            text("""SELECT COUNT(*) FROM gig_waitlist wl
                    JOIN artists a ON a.id = wl.artist_id
                    WHERE wl.gig_id = :gid AND wl.source = 'hold'
                      AND wl.offer_sent = 0 AND wl.offer_declined = 0
                      AND a.artist_type = :t"""),
            {"gid": gig_id, "t": _t}
        ).scalar() or 0
        # Has any artist of this type ever been queued?
        _ever_queued = db.execute(
            text("""SELECT 1 FROM gig_waitlist wl
                    JOIN artists a ON a.id = wl.artist_id
                    WHERE wl.gig_id = :gid AND wl.source = 'hold'
                      AND a.artist_type = :t LIMIT 1"""),
            {"gid": gig_id, "t": _t}
        ).first()
        if _in_flight or _remaining_cnt > 0:
            _state = "active"
        elif _ever_queued:
            _state = "exhausted"
        else:
            _state = "no_candidates"
        buckets.append({
            "artist_type": _t,
            "slot_count": len(_bucket_slots),
            "slot_ids": [s["id"] for s in _bucket_slots],
            "in_flight": _in_flight,
            "remaining_candidates": int(_remaining_cnt),
            "state": _state,
        })

    # 2026-11-24: whose hold is this? A row `venue_lineup.finalize` sent
    # carries `finalized_at`; one `create_hold_waitlist` staged at gig
    # creation does not. The two want different panels, and this panel's
    # whole vocabulary belongs to the second: "Waitlist", "Skip Current
    # Artist", and a Release Hold button that opens the night to ALL
    # artists -- which at a venue that books its own line-up is the one
    # thing it asked not to have. So the flag travels and `hold-mgmt.js`
    # stands down for a line-up offer, which the night's own availability
    # panel now shows, with a Revoke that tells the act.
    _lineup_rows = db.execute(
        text("""SELECT COUNT(*) AS n,
                       SUM(CASE WHEN finalized_at IS NOT NULL THEN 1 ELSE 0 END) AS fin
                  FROM gig_waitlist
                 WHERE gig_id = :gid AND source = 'hold'"""),
        {"gid": gig_id}
    ).mappings().first() or {}
    _n = int(_lineup_rows.get("n") or 0)
    _fin = int(_lineup_rows.get("fin") or 0)

    # 2026-12-03: whether this venue books its own line-up, so the panel
    # can stop promising something the server will refuse. `open_all`
    # does exactly one thing -- `UPDATE gigs SET hold_status = NULL` --
    # which at an `artist_books` venue really does open the empty slots
    # (`book_gig` / `book_slot` 403 a held gig), and at a `venue_books`
    # one changes nothing an artist can see, because
    # `block_direct_booking` 409s all three doors on the MODE regardless
    # of `hold_status`. Same action, two truths: "Open Empty Slots To
    # All" is simply false at a hand-booking venue, where the honest
    # name for it is "Leave Slot Un-Filled".
    #
    # Falls to False on a lookup failure to match what the booking gate
    # itself does -- `mode_of` returns ARTIST_BOOKS and
    # `block_direct_booking` falls open -- so the label and the gate
    # agree even when neither can read the mode. Promising a venue the
    # slot stays un-filled and then letting an artist book it is the
    # worse direction to be wrong in.
    try:
        from backend.services import booking_mode as _bm_hold
        _hold_venue_books = bool(_bm_hold.venue_books_for_gig(db, gig_id))
    except Exception as _bme:
        logger.warning(
            f"hold-status booking-mode lookup failed for gig {gig_id}: {_bme}")
        _hold_venue_books = False

    return {
        "is_held": True,
        # True only when EVERY hold row came from Finalize. A gig that has
        # both -- a staged hold list plus a later line-up offer -- keeps
        # this panel, because the rotation it describes is still real.
        #
        # Note `_n == 0` makes this False, so a gig whose hold rows have
        # been swept keeps the panel too (gig 780, 2026-12-03: an Aztec
        # night with hold_status='exhausted' and no rows left). That is
        # why the panel's own copy cannot assume a hold list declined --
        # see `waitlist` being empty in the exhausted state.
        "from_lineup": bool(_n and _n == _fin),
        "venue_books": _hold_venue_books,
        "hold_status": gig["hold_status"],
        "offer_window_hours": gig["hold_offer_window_hours"] or 24,
        "current_offer": current_offer,
        "waitlist": waitlist_out,
        "buckets": buckets,
        "open_slot_count": len(open_slots),
        "booked_slot_count": len(booked_slots),
        "open_slots": [dict(s) for s in open_slots],
        "booked_slots": [dict(s) for s in booked_slots],
        "venue_id": gig["venue_id"],
        # gig date so the venue picker can request the preferred-artists
        # endpoint with for_gig_date and surface per-artist freq status
        # (Jun 2026 — Hold-Gig add-artist UX).
        "date": str(gig["date"])[:10] if gig.get("date") else None,
        # Series membership so the post-create add-artist picker in
        # hold-mgmt.js can render the correct freq disclaimer: in
        # series mode the freq rule is NOT waived (bundled-offer modal
        # greys out conflicting dates), so the "waive for this gig only"
        # copy would be wrong. Truthy = part of a recurring series.
        "recurring_group_id": gig.get("recurring_group_id") or None,
    }


@router.post("/api/gigs/{gig_id}/hold/start")
def start_hold(gig_id: int, data: dict,
               user=Depends(get_current_user), db=Depends(get_db)):
    """Add a Hold to an existing gig the venue created without one.

    Body:
      artist_ids: ordered list of preferred-artist ids (top of list
                  goes first). Required, non-empty.
      hold_email_artists: bool (default True) — send the first offer
                          immediately vs. just stage the waitlist.
      hold_offer_window_hours: int (default 24).

    Refuses if the gig is already held, fully booked, or has no open
    slots. Otherwise delegates to create_hold_waitlist (same code path
    as create-time hold setup).
    """
    from backend.utils import check_venue_access
    from backend.services.gig_hold import create_hold_waitlist
    gig = db.execute(
        text("SELECT id, venue_id, hold_status, status FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, gig["venue_id"], user.id)
    from backend.services.venue_suspension import block_if_suspended
    block_if_suspended(db, gig["venue_id"], "offer gigs to artists")
    if gig["hold_status"]:
        raise HTTPException(400, "This gig already has a hold in progress.")
    if gig["status"] in ("booked", "cancelled"):
        raise HTTPException(400, f"Can't start a hold on a {gig['status']} gig.")

    # Must have at least one OPEN slot — hold offers slots to artists,
    # nothing to offer if every slot is already booked.
    open_count = db.execute(
        text("SELECT COUNT(*) FROM gig_slots WHERE gig_id = :gid AND status = 'open'"),
        {"gid": gig_id}
    ).scalar() or 0
    if open_count == 0:
        raise HTTPException(400, "This gig has no open slots to hold.")

    artist_ids = data.get("artist_ids") or []
    if not artist_ids:
        raise HTTPException(400, "Pick at least one artist for the hold list.")
    try:
        artist_ids = [int(a) for a in artist_ids]
    except (TypeError, ValueError):
        raise HTTPException(400, "Invalid artist id in hold list.")

    # Refuse to add an artist who's ALREADY booked into one of this
    # gig's slots — accepting a hold offer for an additional slot
    # would put the same artist on two slots of the same gig (and
    # the per-slot pre-book gates can't catch this since the second
    # slot is genuinely open). Catch it up-front with a clear message.
    already_booked = db.execute(
        text("""SELECT DISTINCT gs.artist_id, a.name
                FROM gig_slots gs
                LEFT JOIN artists a ON a.id = gs.artist_id
                WHERE gs.gig_id = :gid
                  AND gs.status IN ('booked', 'pending_contract', 'awaiting_venue_contract', 'pending_venue_approval')
                  AND gs.artist_id IS NOT NULL"""),
        {"gid": gig_id}
    ).mappings().all()
    booked_ids = {int(r["artist_id"]) for r in already_booked}
    conflicting = [int(a) for a in artist_ids if int(a) in booked_ids]
    if conflicting:
        names = {int(r["artist_id"]): (r["name"] or f"Artist #{r['artist_id']}") for r in already_booked}
        nlist = ", ".join(names.get(a, f"Artist #{a}") for a in conflicting)
        raise HTTPException(400,
            f"Can't add {nlist} to the hold — they're already booked on a slot of this gig.")

    # 2026-11-20: the same deferral `create_gig` makes, for the same
    # reason. This is that path done after the fact -- the venue opens a
    # draft's bubble (deliberately fully functional, so the settings can
    # be staged) and adds a hold list. Without this the first act in each
    # bucket is emailed an offer, with an Accept button, for a date no
    # artist can see and whose accept link now refuses them.
    #
    # `_kickoff_held_publishes` starts it on publish, so the venue's
    # choice is kept rather than dropped.
    from backend.services.gig_visibility import is_draft_gig as _gv_is_draft
    _held_draft = _gv_is_draft(db, gig_id)
    create_hold_waitlist(
        db,
        gig_id=gig_id,
        artist_ids=artist_ids,
        send_email_now=bool(data.get("hold_email_artists", True)),
        offer_window_hours=int(data.get("hold_offer_window_hours") or 24),
        defer_kickoff=_held_draft,
    )
    logger.info(f"[HOLD] gig={gig_id} hold STARTED post-creation by user={user.id} "
                f"with {len(artist_ids)} artist(s)"
                + (" (DRAFT — staged, nothing sent)" if _held_draft else ""))
    return {"ok": True,
            "message": ("Hold list saved. Nothing goes out until you publish "
                        "this gig." if _held_draft else "Hold started."),
            "deferred": bool(_held_draft),
            "artist_count": len(artist_ids)}


@router.post("/api/gigs/{gig_id}/hold/release")
def release_hold(gig_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Venue chooses to abandon the hold and open the gig to all.
    Used from BOTH the active-hold state (early release) and the
    exhausted state (post-waitlist 'Open to All' button). Cancels
    any in-flight offer + clears hold_status. Existing booking flow
    handles the now-open gig from here.
    """
    from backend.utils import check_venue_access
    gig = db.execute(
        text("SELECT venue_id, hold_status FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, gig["venue_id"], user.id)
    if not gig["hold_status"]:
        return {"ok": True, "noop": True, "message": "This gig isn't held."}
    # Mark all in-flight offers as declined so the scheduler doesn't
    # try to advance after release.
    db.execute(
        text("""UPDATE gig_waitlist SET offer_declined = 1
                WHERE gig_id = :gid AND source = 'hold' AND offer_declined = 0"""),
        {"gid": gig_id}
    )
    db.execute(
        text("UPDATE gigs SET hold_status = NULL WHERE id = :gid"),
        {"gid": gig_id}
    )
    db.commit()
    logger.info(f"[HOLD] gig={gig_id} released to open by venue user={user.id}")
    # Same mode split as `resolve-exhausted`'s `open_all` below: clearing
    # `hold_status` opens the night at an `artist_books` venue and opens
    # nothing at a `venue_books` one, where `block_direct_booking` 409s
    # every door on the MODE. This is the sibling copy of that sentence
    # and was the same falsehood (2026-12-03).
    try:
        from backend.services import booking_mode as _bm_rel
        _vb = bool(_bm_rel.venue_books_for_gig(db, gig_id))
    except Exception as _e:
        logger.warning(f"release_hold mode lookup failed gig={gig_id}: {_e}")
        _vb = False
    return {"ok": True, "venue_books": _vb,
            "message": (
                "Hold ended. Because you book your own line-up, the date does "
                "not open to other artists \u2014 you stay the only one who can "
                "fill it."
            ) if _vb else "Hold released. Gig is now open to all artists."}


@router.post("/api/gigs/{gig_id}/hold/skip-current")
def skip_current_offer(gig_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Force-advance: mark the current in-flight offer as declined +
    immediately offer to next artist. Useful when venue talks to the
    current artist offline ('hey can you confirm?' → 'no'), saves the
    24h wait."""
    from backend.utils import check_venue_access
    from backend.services.gig_hold import send_next_hold_offer
    gig = db.execute(
        text("SELECT venue_id, hold_status FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, gig["venue_id"], user.id)
    if gig["hold_status"] != "active":
        raise HTTPException(400, "No active offer to skip")
    db.execute(
        text("""UPDATE gig_waitlist SET offer_declined = 1
                WHERE gig_id = :gid AND source = 'hold'
                  AND offer_sent = 1 AND offer_declined = 0"""),
        {"gid": gig_id}
    )
    db.commit()
    # Jun 2026: send_next_hold_offer now returns a LIST (parallel-per-type
    # rotation). Multiple artists may have been offered in one call when
    # the gig has multiple open slot types. For the legacy single-id
    # response shape, surface the first one if any fired.
    next_ids = send_next_hold_offer(db, gig_id) or []
    return {"ok": True,
            "next_artist_id": next_ids[0] if next_ids else None,
            "next_artist_ids": next_ids,
            "message": ("Moved on to next artist." if next_ids
                        else "Waitlist exhausted — see the gig modal for next steps.")}


@router.post("/api/gigs/{gig_id}/hold/reorder")
def reorder_hold_waitlist(gig_id: int, data: dict,
                          user=Depends(get_current_user), db=Depends(get_db)):
    """Sync the venue-added portion of the hold waitlist.

    Originally-locked rows (added_post_creation=0, set at gig
    creation) are NEVER touched — venue picked the initial order
    and it stays put. This endpoint only manages the rows added
    AFTER creation via the '+ Add artist' affordance:

      - For each artist_id in body.queued_ids that already exists
        with added_post_creation=1 → UPDATE position (reorder).
      - For each artist_id NOT yet on the list → INSERT with
        added_post_creation=1 (add).
      - For each existing added_post_creation=1 row NOT in
        queued_ids → DELETE (remove).

    Body: {"queued_ids": [artist_id, artist_id, ...]}  — the desired
    full ordered list of POST-CREATION artists (in their new order).
    """
    from backend.utils import check_venue_access
    gig = db.execute(
        text("SELECT venue_id, hold_status FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, gig["venue_id"], user.id)
    if gig["hold_status"] != "active":
        raise HTTPException(400, "Hold not active")
    new_ids = [int(x) for x in (data.get("queued_ids") or [])]

    # All artist IDs already on this gig's hold waitlist (any state).
    # Used to (a) prevent duplicating an originally-locked artist,
    # (b) decide whether each new_id is already in our added pool.
    existing = db.execute(
        text("""SELECT artist_id, added_post_creation, id
                FROM gig_waitlist
                WHERE gig_id = :gid AND source = 'hold'"""),
        {"gid": gig_id}
    ).mappings().all()
    locked_ids = {r["artist_id"] for r in existing if not r["added_post_creation"]}
    added_existing = {r["artist_id"]: r["id"] for r in existing if r["added_post_creation"]}

    # Strip out originally-locked artists from new_ids (they can't be
    # in the post-creation pool by definition).
    new_ids = [aid for aid in new_ids if aid not in locked_ids]

    # Compute the position offset — added rows always live AFTER the
    # locked positions so the offer cycle hits locked first.
    max_locked_pos = db.execute(
        text("""SELECT COALESCE(MAX(position), -1) FROM gig_waitlist
                WHERE gig_id = :gid AND source = 'hold'
                  AND added_post_creation = 0"""),
        {"gid": gig_id}
    ).scalar()
    base_pos = (max_locked_pos or -1) + 1

    # Apply the diff
    seen_added = set()
    for i, aid in enumerate(new_ids):
        seen_added.add(aid)
        new_pos = base_pos + i
        if aid in added_existing:
            # Reorder: just update position
            db.execute(
                text("UPDATE gig_waitlist SET position = :p WHERE id = :id"),
                {"p": new_pos, "id": added_existing[aid]}
            )
        else:
            # Add: new row with added_post_creation=1
            try:
                db.execute(
                    text("""INSERT INTO gig_waitlist
                            (gig_id, artist_id, source, position, notified, added_post_creation)
                            VALUES (:gid, :aid, 'hold', :pos, 0, 1)"""),
                    {"gid": gig_id, "aid": aid, "pos": new_pos}
                )
            except Exception as e:
                logger.warning(f"[HOLD] add skip duplicate gig={gig_id} artist={aid}: {e}")
    # Remove: any added row not in the new list.
    # If the row being removed has an offer IN FLIGHT (offer_sent=1,
    # offer_declined=0, not yet expired) the artist's email link stays
    # valid for the offer window — they could click it and end up
    # booking a slot the venue thought they'd been pulled from. Mark
    # the offer declined first so respond_to_hold_offer's offer-state
    # check (services/gig_hold.py:~160) rejects the click cleanly,
    # then advance the rotation to the next artist.
    to_remove = [aid for aid in added_existing if aid not in seen_added]
    advanced_after_remove = False
    for aid in to_remove:
        _in_flight = db.execute(
            text("""SELECT id FROM gig_waitlist
                    WHERE gig_id = :gid AND artist_id = :aid
                      AND source = 'hold' AND added_post_creation = 1
                      AND offer_sent = 1 AND offer_declined = 0
                      AND offer_expires_at > CURRENT_TIMESTAMP"""),
            {"gid": gig_id, "aid": aid}
        ).first()
        if _in_flight:
            # Soft-invalidate the in-flight offer BEFORE the DELETE so
            # any concurrent /hold/respond click for this token hits
            # the offer-no-longer-active branch in respond_to_hold_offer.
            db.execute(
                text("""UPDATE gig_waitlist
                        SET offer_declined = 1,
                            offer_expires_at = CURRENT_TIMESTAMP
                        WHERE gig_id = :gid AND artist_id = :aid
                          AND source = 'hold'"""),
                {"gid": gig_id, "aid": aid}
            )
            advanced_after_remove = True
        db.execute(
            text("""DELETE FROM gig_waitlist
                    WHERE gig_id = :gid AND artist_id = :aid
                      AND source = 'hold' AND added_post_creation = 1"""),
            {"gid": gig_id, "aid": aid}
        )
    db.commit()
    if advanced_after_remove:
        # Hand the offer to the next artist on the list (idempotent — if
        # no next eligible row exists this just marks the hold exhausted).
        try:
            from backend.services.gig_hold import send_next_hold_offer
            send_next_hold_offer(db, gig_id)
        except Exception as _ne:
            logger.warning(f"[HOLD] reorder→advance failed gig={gig_id}: {_ne}")
    return {"ok": True, "added_count": len(new_ids), "removed_count": len(to_remove)}


@router.post("/api/gigs/{gig_id}/hold/cancel-slots-by-type")
def cancel_hold_slots_by_type(gig_id: int, data: dict,
                              user=Depends(get_current_user), db=Depends(get_db)):
    """Cancel every OPEN slot of a given artist_type on a held gig
    (Jun 2026 — parallel-per-type rotation, Option A).

    Surfaces in the venue hold-management panel for "dead" buckets:
    artist_types where the venue forgot to add anyone of that type, or
    where the whole rotation of that type declined/expired. Booked
    slots of the same type are untouched.

    If cancelling these slots leaves NO open slots of any type, the
    gig becomes fully booked or fully cancelled — and `hold_status`
    clears. Otherwise the other-type rotations keep running.

    Body: `{artist_type: 'Live Band' | 'DJ' | ...}`.
    """
    from backend.utils import check_venue_access
    artist_type = (data.get("artist_type") or "").strip()
    if not artist_type:
        raise HTTPException(400, "artist_type required")

    gig = db.execute(
        text("SELECT venue_id, hold_status, status FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, gig["venue_id"], user.id)
    if not gig["hold_status"]:
        raise HTTPException(400, "Gig is not held")

    cancelled_slot_ids = [r[0] for r in db.execute(
        text("""SELECT id FROM gig_slots
                WHERE gig_id = :gid AND status = 'open' AND artist_type = :t"""),
        {"gid": gig_id, "t": artist_type}
    ).fetchall()]
    if not cancelled_slot_ids:
        return {"ok": True, "cancelled_count": 0,
                "message": f"No open {artist_type} slots to cancel."}
    db.execute(
        text("""UPDATE gig_slots SET status = 'cancelled'
                WHERE gig_id = :gid AND status = 'open' AND artist_type = :t"""),
        {"gid": gig_id, "t": artist_type}
    )

    # If no open slots remain across any type, the gig is done — flip
    # gig.status appropriately and clear hold_status (the remaining
    # buckets are also empty, so the rotation has nothing left to do).
    remaining_open = db.execute(
        text("SELECT COUNT(*) FROM gig_slots WHERE gig_id = :gid AND status = 'open'"),
        {"gid": gig_id}
    ).scalar() or 0
    booked = db.execute(
        text("SELECT COUNT(*) FROM gig_slots WHERE gig_id = :gid AND status = 'booked'"),
        {"gid": gig_id}
    ).scalar() or 0
    if remaining_open == 0:
        new_status = "booked" if booked else "cancelled"
        db.execute(
            text("UPDATE gigs SET status = :s, hold_status = NULL WHERE id = :gid"),
            {"s": new_status, "gid": gig_id}
        )
    # If open slots still exist, hold_status stays as-is — other type
    # buckets are still running.

    db.commit()
    logger.info(f"[HOLD] gig={gig_id} cancelled {len(cancelled_slot_ids)} open '{artist_type}' slot(s) via bucket-resolve")
    return {"ok": True,
            "cancelled_count": len(cancelled_slot_ids),
            "cancelled_slot_ids": cancelled_slot_ids,
            "message": f"Cancelled {len(cancelled_slot_ids)} empty {artist_type} slot(s)."}


@router.post("/api/series/{recurring_group_id}/hold/start")
def start_series_hold_endpoint(recurring_group_id: str,
                               user=Depends(get_current_user), db=Depends(get_db)):
    """Kickoff for a series-wide hold (Jul 2026 — Phase 5).

    Called once by the venue's create-gig frontend after every recurring
    occurrence has been POSTed (each with hold_artist_ids set + the
    deferred-kickoff flag). Fires the FIRST round of bundled offers:
    one parallel offer per artist_type bucket. Each artist gets ONE
    email listing every gig in the series they could fill, with a
    shared offer_token covering all their rows.

    Idempotent — calling on a series whose holds are already in flight
    returns the offered artist_ids without re-firing.
    """
    from backend.utils import check_venue_access
    from backend.services.gig_hold import start_series_hold
    # Authorize: any gig in the series tells us the venue.
    row = db.execute(
        text("""SELECT g.venue_id FROM gigs g
                WHERE g.recurring_group_id = :rgid LIMIT 1"""),
        {"rgid": recurring_group_id}
    ).mappings().first()
    if not row:
        raise HTTPException(404, "Series not found")
    check_venue_access(db, row["venue_id"], user.id)
    from backend.services.venue_suspension import block_if_suspended
    block_if_suspended(db, row["venue_id"], "offer gigs to artists")
    offered = start_series_hold(db, recurring_group_id) or []
    return {"ok": True, "offered_artist_ids": offered,
            "message": f"Series hold started — {len(offered)} bundled offer(s) sent."}


@router.get("/series-hold/respond/{token}", include_in_schema=False)
def series_hold_landing(token: str, request: Request, db=Depends(get_db)):
    """Landing page for the email-link click. Redirects to the artist
    book-gigs page with a hash that opens the series-hold modal."""
    # Look up the artist + series so the redirect can target the
    # right calendar.
    row = db.execute(
        text("""SELECT wl.artist_id, g.recurring_group_id
                FROM gig_waitlist wl
                JOIN gigs g ON g.id = wl.gig_id
                WHERE wl.offer_token = :tok AND wl.source = 'hold'
                  AND wl.offer_declined = 0
                LIMIT 1"""),
        {"tok": token}
    ).mappings().first()
    if not row:
        from fastapi.responses import HTMLResponse
        return HTMLResponse(
            "<html><body style='font-family:sans-serif;padding:40px;text-align:center;'>"
            "<h2>Offer No Longer Active</h2>"
            "<p>This series-hold offer has expired or already been responded to.</p>"
            "</body></html>",
            status_code=410
        )
    from fastapi.responses import RedirectResponse
    # `artist_id` as well as the hash, for the same reason as the
    # contract landing above: the calendar page refuses to guess the act
    # and bounces a visitor who arrives without one. This handler had
    # already SELECTed it -- "so the redirect can target the right
    # calendar" -- and then left it out of the URL (2026-12-05).
    _aid = int(row["artist_id"] or 0)
    _aid_q = f"?artist_id={_aid}" if _aid else ""
    return RedirectResponse(
        f"/app/artist-book-gigs.html{_aid_q}#series-hold={token}",
        status_code=302
    )


def _h_esc(s) -> str:
    """Defensive HTML-escape for venue/artist names embedded in landing
    page templates. Returns empty string for None."""
    import html as _html
    return _html.escape("" if s is None else str(s), quote=True)


def _series_hold_landing_html(title: str, body_html: str, color: str = "#111", status: int = 200,
                              artist_id=None):
    """`artist_id` decides whether "Back to your calendar" is offered.

    The artist calendar reads `artist_id` off the query string and, with
    none, alerts "No artist selected" and aborts before painting
    (2026-12-05) -- so a bare link here sent the artist nowhere from the
    one page they see after answering. Every caller that resolved the
    token knows the act; the "Offer not found" arm cannot, and there the
    link is DROPPED rather than pointed somewhere that bounces.
    """
    # THE DARK SHELL (2026-12-07), and this page was WHITE -- worse than
    # the three light cards swept on 12-06, because its `<body>` declared
    # no background at all and simply inherited the browser default. That
    # is also why the sweep missed it: a page with no background cannot be
    # found by looking for a light one. `tests/test_every_landing_page_is
    # _dark.py` now requires a landing `<body>` to DECLARE one.
    from backend.services import splash_page as _sp
    _back = (
        f"<p style='margin-top:20px;'><a href='/app/artist-book-gigs.html"
        f"?artist_id={int(artist_id)}'>Back to your calendar</a></p>"
    ) if artist_id else ""
    # The caller's `color` was a light-theme heading colour (#111 by
    # default, which is invisible here). Mapped onto the dark palette
    # rather than passed through, so no call site has to change.
    _heads = {"#ef4444": "#fca5a5", "#22c55e": "#86efac",
              "#94a3b8": _sp.TEXT_GRAY}
    _head = _heads.get(color, _sp.TEXT)
    return _sp.page(
        title,
        f"<h1 style='color:{_head};'>{title}</h1>{body_html}{_back}",
        status=status,
    )


def _resolve_series_hold_token(db, token: str):
    """Look up a series-hold offer-token's artist + venue + date span
    without firing the decline. Returns a mapping or None."""
    return db.execute(
        text("""SELECT wl.artist_id, wl.offer_declined,
                       MIN(g.date) as first_date,
                       MAX(g.date) as last_date,
                       COUNT(DISTINCT g.id) as gig_count,
                       MAX(g.recurring_group_id) as recurring_group_id,
                       MAX(v.venue_name) as venue_name,
                       MAX(a.name) as artist_name,
                       MAX(a.user_id) as artist_user_id
                FROM gig_waitlist wl
                JOIN gigs g ON g.id = wl.gig_id
                JOIN venues v ON v.id = g.venue_id
                JOIN artists a ON a.id = wl.artist_id
                WHERE wl.offer_token = :tok AND wl.source = 'hold'
                GROUP BY wl.artist_id"""),
        {"tok": token}
    ).mappings().first()


@router.get("/series-hold/decline/{token}", include_in_schema=False)
def series_hold_decline_landing(token: str, request: Request,
                                user=Depends(get_optional_user),
                                db=Depends(get_db)):
    """Email-link landing for "Decline All".

    Y3 audit fix (Jun 30 2026): defend against link prefetchers (Gmail/
    Outlook/Slack auto-GET URLs in emails to render previews — that would
    silently fire the decline before the artist sees it) and forwarded-
    email recipients. Behavior:

      - Logged-in caller who owns the token's artist → execute decline
        immediately (one-click as before).
      - Anyone else (anonymous OR logged-in-but-wrong-artist) → render a
        confirmation page with a POST form that performs the actual
        decline. GET no longer mutates state in the un-auth'd case.
    """
    info = _resolve_series_hold_token(db, token)
    if not info:
        return _series_hold_landing_html(
            "Offer not found",
            "<p>This series-hold link is invalid or has already been cleaned up.</p>",
            color="#ef4444", status=404,
        )
    if int(info["offer_declined"] or 0) == 1:
        return _series_hold_landing_html(
            "Already responded",
            "<p>This series offer has already been handled.</p>",
            color="#94a3b8", status=410, artist_id=info["artist_id"],
        )

    artist_owns_caller = bool(user) and int(user.id) == int(info["artist_user_id"] or 0)
    if not artist_owns_caller:
        try:
            from backend.utils import check_artist_access
            check_artist_access(db, int(info["artist_id"]), user.id) if user else None
            artist_owns_caller = bool(user)
        except Exception:
            artist_owns_caller = False

    # EVERY caller gets the form (2026-12-07), signed in or not -- the
    # same change the per-gig decline got, and for both of its reasons:
    # there was nowhere to say WHY, and the prefetch defense reasoned
    # about who the caller was rather than which verb writes, so a
    # signed-in artist whose mail client previewed the link declined 26
    # dates without seeing the page.
    from fastapi.responses import HTMLResponse
    return HTMLResponse(_hold_decline_form(
        token,
        {"venue_name": info.get("venue_name"),
         "artist_name": info.get("artist_name"),
         "date": str(info.get("first_date") or "")[:10]},
        action="/series-hold/decline/",
        many=int(info.get("gig_count") or 0),
    ))


@router.post("/series-hold/decline/{token}", include_in_schema=False)
async def series_hold_decline_submit(token: str, request: Request,
                                     db=Depends(get_db)):
    """Form-POST target for the decline page above. Performs the actual
    decline only after the artist explicitly submits it — GET
    prefetchers can't reach this path.

    `reason` is optional, for the reason the per-gig door records: a
    decline that cannot be submitted without filling a box is worse than
    one with no reason."""
    from backend.services.gig_hold import respond_to_series_hold_offer
    try:
        _form = await request.form()
        _why = str(_form.get("reason") or "")
    except Exception:
        _why = ""
    # Resolved BEFORE the decline and only for the link back: the row
    # survives a decline (it flips `offer_declined`, it does not vanish),
    # but reading it first means a cleanup between the two cannot cost
    # the artist their way out of this page.
    _si = _resolve_series_hold_token(db, token)
    _said = _si["artist_id"] if _si else None
    try:
        result = respond_to_series_hold_offer(db, token=token, action="decline",
                                              decline_reason=_why)
    except Exception as e:
        logger.error(f"[SERIES_HOLD] decline-submit failed for token={token[:8]}: {e}")
        result = {"ok": False, "message": "Could not process — please try again."}
    if result.get("ok"):
        return _series_hold_landing_html(
            "Declined — thanks for letting the venue know",
            "<p>The venue has been notified and the next artist on their hold list will be offered the series.</p>",
            color="#22c55e", artist_id=_said,
        )
    return _series_hold_landing_html(
        "Couldn't process",
        f"<p>{result.get('message', 'The offer may have expired or already been responded to.')}</p>",
        color="#ef4444", status=410, artist_id=_said,
    )


@router.get("/api/series-hold/offer/{token}")
def get_series_hold_offer(token: str, user=Depends(get_current_user), db=Depends(get_db)):
    """Detail endpoint for the series-hold modal. Returns the offer's
    artist + venue + eligible gigs (open + matching the artist's type)
    + the artist's existing bookings at this venue OUTSIDE the series
    (so the modal can grey dates that would conflict with the venue's
    frequency rule against the artist's pre-existing one-offs).

    Auth (Jul 2026 audit fix #19): caller must own the artist (or be
    an entity_user of the artist) the token resolves to. Was unauth
    before — anyone with the URL could enumerate venue/artist/pay info.
    """
    from backend.services.gig_hold import (
        _list_series_eligible_gigs, _list_artist_other_bookings_at_venue
    )
    row = db.execute(
        text("""SELECT wl.artist_id, wl.offer_expires_at,
                       wl.offer_declined,
                       g.recurring_group_id, g.venue_id,
                       v.venue_name, v.artist_frequency_days,
                       a.name as artist_name
                FROM gig_waitlist wl
                JOIN gigs g ON g.id = wl.gig_id
                JOIN venues v ON v.id = g.venue_id
                JOIN artists a ON a.id = wl.artist_id
                WHERE wl.offer_token = :tok AND wl.source = 'hold'
                LIMIT 1"""),
        {"tok": token}
    ).mappings().first()
    if not row:
        raise HTTPException(404, "Offer not found")
    if int(row["offer_declined"] or 0) == 1:
        raise HTTPException(410, "Offer already responded to")
    # Auth: caller must own this artist
    auth_ok = db.execute(
        text("""SELECT 1 FROM artists a
                WHERE a.id = :aid AND (a.user_id = :uid OR EXISTS (
                  SELECT 1 FROM entity_users eu
                  WHERE eu.entity_type='artist' AND eu.entity_id=a.id AND eu.user_id=:uid
                ))"""),
        {"aid": row["artist_id"], "uid": user.id}
    ).first()
    if not auth_ok:
        raise HTTPException(403, "Not your offer")
    # Venue contract requirement
    vc = db.execute(
        text("""SELECT id, contract_type FROM venue_contracts
                WHERE venue_id = :vid AND is_active = 1 AND require_for_booking = 1
                LIMIT 1"""),
        {"vid": row["venue_id"]}
    ).mappings().first()
    eligible = _list_series_eligible_gigs(
        db, row["recurring_group_id"], row["artist_id"]
    )
    # Out-of-series existing bookings for freq greying (#11 fix).
    existing_bookings = _list_artist_other_bookings_at_venue(
        db, row["venue_id"], row["artist_id"],
        exclude_recurring_group_id=row["recurring_group_id"]
    )
    return {
        "ok": True,
        "artist_id": row["artist_id"],
        "artist_name": row["artist_name"],
        "venue_id": row["venue_id"],
        "venue_name": row["venue_name"],
        "recurring_group_id": row["recurring_group_id"],
        "offer_expires_at": str(row["offer_expires_at"]) if row["offer_expires_at"] else None,
        # ZERO AT A HAND-BOOKING VENUE (2026-12-07), which switches the
        # modal's greying and its amber banner off together.
        #
        # The SIXTH door the 2026-12-02 frequency sweep missed. That pass
        # found five places asking the artist-frequency question and
        # waived them all at a `venue_books` venue -- the rule stops an
        # ARTIST self-booking the same room every week, and a venue that
        # picks its own line-up chose every one of these nights itself.
        # This page was not in it, so the series offer the venue had just
        # sent greyed out all eight of its own dates and told the act the
        # venue needed 90 days between them (reported live).
        #
        # Server-side, not in the modal: `series-hold-modal.js` sees only
        # this payload, and a branch written there would be a sixth copy
        # of a rule that already lives in one place. Sending 0 needs no
        # frontend change at all -- every `freqDays > 0` test goes false.
        #
        # Nothing is lost by it: the series ACCEPT path has no frequency
        # gate of its own, so this greying was advisory, and leaving it
        # on was the UI refusing what the server would have allowed.
        "frequency_days": (
            0 if _booking_mode.frequency_waived(db, row["venue_id"])
            else int(row["artist_frequency_days"] or 0)),
        # The same facts as INFORMATION rather than a rule (2026-12-07,
        # the owner: *"it would be nice to tell the venue user when the
        # last time the artist played and when the next booked one is so
        # they can easily see it, but it shouldn't restrict anything"*).
        # `existing_bookings` already carries every date; the modal picks
        # the nearest on each side of today.
        "frequency_waived": bool(
            _booking_mode.frequency_waived(db, row["venue_id"])),
        "requires_contract": bool(vc),
        "contract_type": vc["contract_type"] if vc else None,
        "eligible": eligible,
        "existing_bookings": existing_bookings,
    }


@router.post("/api/series-hold/respond/{token}")
def post_series_hold_response(token: str, data: dict, request: Request,
                              user=Depends(get_current_user), db=Depends(get_db)):
    """Bulk-accept (with picks) or decline-all a series hold offer.

    Body: `{action: 'accept' | 'decline', slot_picks?: [{gig_id, slot_id}],
            signature_name?: str}`.
    """
    from backend.services.gig_hold import respond_to_series_hold_offer
    # Auth: token already binds to a specific artist; verify caller
    # owns that artist or is an entity_user.
    row = db.execute(
        text("""SELECT wl.artist_id FROM gig_waitlist wl
                WHERE wl.offer_token = :tok AND wl.source = 'hold' LIMIT 1"""),
        {"tok": token}
    ).first()
    if not row:
        raise HTTPException(404, "Offer not found")
    artist_id = int(row[0])
    auth = db.execute(
        text("""SELECT 1 FROM artists a
                WHERE a.id = :aid AND (a.user_id = :uid OR EXISTS (
                  SELECT 1 FROM entity_users eu
                  WHERE eu.entity_type = 'artist' AND eu.entity_id = a.id AND eu.user_id = :uid
                ))"""),
        {"aid": artist_id, "uid": user.id}
    ).first()
    if not auth:
        raise HTTPException(403, "Not your offer")
    action = (data.get("action") or "").lower()
    picks = data.get("slot_picks") or []
    sig = data.get("signature_name")
    # Accepting commits the venue to paying for every date in the series,
    # so it is gated exactly like its single-gig twin `hold_accept_slot`.
    # DECLINING stays open: an artist must always be able to say no.
    if action == "accept":
        _v = db.execute(
            text("""SELECT g.venue_id FROM gig_waitlist wl
                     JOIN gigs g ON g.id = wl.gig_id
                    WHERE wl.offer_token = :tok AND wl.source = 'hold'
                    LIMIT 1"""),
            {"tok": token}
        ).scalar()
        from backend.services.venue_suspension import block_if_suspended
        block_if_suspended(db, _v, audience="artist")
    ip = request.client.host if request.client else None
    result = respond_to_series_hold_offer(
        db, token=token, action=action,
        slot_picks=picks, signature_name=sig, signature_ip=ip
    )
    if not result.get("ok"):
        # 4xx-friendly: surface message back to client
        return result
    return result


@router.post("/api/gigs/{gig_id}/hold/resolve-exhausted")
def resolve_exhausted_hold(gig_id: int, data: dict,
                           user=Depends(get_current_user), db=Depends(get_db)):
    """Venue's response to the hold_exhausted state. Body action:
       'open_all'     — clear hold_status, gig opens to public for the
                         remaining empty slots (existing booked slots
                         stay booked). Gig.status stays 'open'.
       'cancel_empty' — cancel each empty slot individually via the
                         existing slot cancel path. Booked slots
                         survive. (Note: full-gig cancel uses the
                         existing /cancel endpoint, not this one.)
    """
    from backend.utils import check_venue_access
    gig = db.execute(
        text("SELECT venue_id, hold_status FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, gig["venue_id"], user.id)
    if gig["hold_status"] != "exhausted":
        raise HTTPException(400, "Hold is not in exhausted state")
    action = (data.get("action") or "").lower()

    if action == "open_all":
        db.execute(
            text("UPDATE gigs SET hold_status = NULL WHERE id = :gid"),
            {"gid": gig_id}
        )
        db.commit()
        # 2026-12-03: one UPDATE, two truths. Clearing `hold_status` lets
        # any matching artist book the empty slots at an `artist_books`
        # venue (`book_gig` / `book_slot` 403 a held gig), and changes
        # nothing an artist can do at a `venue_books` one, where
        # `block_direct_booking` 409s all three doors on the MODE. So the
        # old flat "open to all artists" was simply false for a
        # hand-booking venue. The sentence lives here rather than in
        # `hold-mgmt.js` because that handler only sees this response,
        # which carries no mode -- a branch there would always take the
        # artist_books arm.
        try:
            from backend.services import booking_mode as _bm_res
            _vb = bool(_bm_res.venue_books_for_gig(db, gig_id))
        except Exception as _e:
            logger.warning(f"resolve-exhausted mode lookup failed gig={gig_id}: {_e}")
            _vb = False
        return {"ok": True, "venue_books": _vb,
                "message": (
                    "Left un-filled. The empty slots stay on the gig and "
                    "nothing was sent to any artist \u2014 you book your own "
                    "line-up, so you can offer them from the Gig Line-Up tab "
                    "whenever you are ready."
                ) if _vb else "Empty slots are now open to all artists."}

    if action == "cancel_empty":
        # Jul 2026 spec rewrite: DELETE empty slot rows. If the gig has
        # no booked / in-flight slots after the deletion, DELETE the
        # whole gig (via delete_gig_completely so flyers / waitlist /
        # tokens are cleaned up too). If at least one booked slot
        # remains, keep the gig and just clear hold_status.
        from backend.services.gig_cleanup import delete_gig_completely
        open_slot_ids = [r[0] for r in db.execute(
            text("SELECT id FROM gig_slots WHERE gig_id = :gid AND status = 'open'"),
            {"gid": gig_id}
        ).fetchall()]
        booked_or_inflight = db.execute(
            text("""SELECT COUNT(*) FROM gig_slots
                    WHERE gig_id = :gid
                      AND status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')"""),
            {"gid": gig_id}
        ).scalar() or 0
        if booked_or_inflight == 0:
            delete_gig_completely(db, gig_id)
            return {"ok": True,
                    "deleted_count": len(open_slot_ids),
                    "gig_deleted": True,
                    "message": f"Gig deleted (no booked slots; removed {len(open_slot_ids)} empty slot(s))."}
        for sid in open_slot_ids:
            db.execute(text("DELETE FROM gig_slots WHERE id = :sid"), {"sid": sid})
        db.execute(
            text("UPDATE gigs SET hold_status = NULL WHERE id = :gid"),
            {"gid": gig_id}
        )
        db.commit()
        return {"ok": True,
                "deleted_count": len(open_slot_ids),
                "gig_deleted": False,
                "message": f"Deleted {len(open_slot_ids)} empty slot(s); kept the gig with its booked slot(s)."}

    raise HTTPException(400, "Unknown action — expected 'open_all' or 'cancel_empty'")


# ============================================================
# HOLD GIG — Phase 3: artist-facing pending-offers endpoint
# ============================================================
# Powers the "Pending Offers" banner at the top of artist-book-gigs.html.
# Returns active hold offers across ALL artists the user owns or has
# entity_user access to. Each offer carries enough info to render the
# banner card without a second fetch: venue name, gig date, slot list,
# token (for the accept/decline links), expiry.

@router.get("/api/me/hold-offers")
def my_hold_offers(user=Depends(get_current_user), db=Depends(get_db)):
    """Active hold offers for every artist this user has access to.
    Excludes already-responded (declined/expired) offers; only rows
    in flight + not yet expired.

    Includes the per-artist matching-slot filter so a DJ user with
    an offer on a Live Band + DJ multi-slot gig only sees the DJ
    slot in the banner."""
    from backend.services.gig_hold import (offered_slots, _fmt_time,
                                           effective_pay_or_none)
    # One rule, one place: the draft predicate comes from
    # `gig_visibility.published_sql` rather than being written out, which
    # is what `tests/test_draft_gigs.py::test_the_rule_is_defined_once`
    # enforces -- a hand-written copy is correct exactly until the real
    # one changes.
    from backend.services.gig_visibility import published_sql as _gv_pub_sql
    _gv_pub_hold = _gv_pub_sql('g')
    # Series-hold rows (Jul 2026 audit RED #8): exclude rows whose
    # offer_token is shared across multiple gigs — those are the
    # bundled series offers. Their sole entry point is the email
    # link → bundled-modal hash deep-link, NOT this banner. Letting
    # them surface here would render 26 banner cards for a 26-week
    # series and clicking any one card would route to the legacy
    # per-gig accept (which only books a single random slot and
    # leaves the other 25 rows orphaned).
    rows = db.execute(
        text(f"""SELECT wl.artist_id, wl.gig_id, wl.offer_token,
                       wl.offer_sent_at, wl.offer_expires_at,
                       a.name as artist_name,
                       g.date as gig_date, g.title as gig_title,
                       g.is_multi_slot, g.venue_id,
                       -- SELECTED for `effective_pay_or_none`'s
                       -- slot-then-gig fallback. Missing it is the worse
                       -- failure (CLAUDE.md): `.get()` answers None and
                       -- None reads as "nobody priced it", so a slot with
                       -- no figure on a PRICED gig would quote TBD.
                       g.pay as gig_pay,
                       v.venue_name
                FROM gig_waitlist wl
                JOIN artists a ON a.id = wl.artist_id
                JOIN gigs g ON g.id = wl.gig_id
                JOIN venues v ON v.id = g.venue_id
                WHERE wl.source = 'hold'
                  AND wl.offer_sent = 1
                  AND wl.offer_declined = 0
                  AND wl.offer_expires_at > CURRENT_TIMESTAMP
                  -- 2026-11-20: an artist's Pending Offers banner listed
                  -- DRAFT gigs. The hold pipeline predates the draft flag
                  -- and nothing here filtered it, so a venue staging a
                  -- hold on an unpublished night put a live countdown in
                  -- front of an artist for a gig they cannot otherwise
                  -- see and whose accept link now refuses them.
                  {_gv_pub_hold}
                  AND g.hold_status = 'active'
                  AND (a.user_id = :uid
                       OR EXISTS (SELECT 1 FROM entity_users eu
                                  WHERE eu.entity_type = 'artist'
                                    AND eu.entity_id = a.id
                                    AND eu.user_id = :uid))
                  AND g.recurring_group_id IS NULL
                ORDER BY wl.offer_expires_at ASC"""),
        {"uid": user.id}
    ).mappings().all()

    from datetime import datetime as _dt
    now = _dt.utcnow()
    offers = []
    for r in rows:
        # Hours remaining
        hours_remaining = None
        if r["offer_expires_at"]:
            try:
                exp = _dt.strptime(str(r["offer_expires_at"]).replace("T", " ").split(".")[0], "%Y-%m-%d %H:%M:%S")
                hours_remaining = max(0, round((exp - now).total_seconds() / 3600, 1))
            except Exception:
                pass
        # What this act is being OFFERED -- the type filter narrowed to
        # the slot the venue picked, which is the whole difference between
        # this banner and a list of slots the act could play. Every bubble
        # below carries a Book button, so a slot listed here that the act
        # was not offered is a button `respond_to_hold_offer` refuses
        # (2026-11-25d: the venue picked slot 2 and this showed both).
        matching, _picked_slot, _picked_gone = offered_slots(
            db, r["gig_id"], r["artist_id"], token=r["offer_token"])
        slots_out = []
        for s in matching:
            # Apply per-artist pay override for flat slots so the banner
            # shows the same amount the artist will actually be paid.
            # Door slots are intentionally NOT overridden — guarantee
            # floor is final (see _effective_pay_for_artist docstring).
            #
            # `effective_pay_or_none`, NOT `_effective_pay_for_artist`
            # (2026-12-02): the latter ends in `float(slot.pay or 0)`, so
            # this feed sent 0.0 for a night nobody has priced and the
            # banner's Book confirmation read *"... for $0.00"*. The
            # banner's own formatter already answers TBD for a null --
            # it simply never received one. None here, a figure when
            # there is one, and 0.0 only for a genuine charity night.
            effective_pay = effective_pay_or_none(
                db, s, r["venue_id"], r["artist_id"],
                gig={"pay": r["gig_pay"]})
            slots_out.append({
                "id": int(s["id"]),
                "slot_number": s["slot_number"],
                "time": f"{_fmt_time(s['start_time'])} – {_fmt_time(s['end_time'])}",
                "pay": effective_pay,
                "artist_type": s["artist_type"],
                # Deal info — lets the artist banner render door deals
                # correctly when the venue mid-cycle swaps a slot's
                # deal_type. Without these the banner could only show
                # a flat $ amount.
                "deal_type": s.get("deal_type") or "flat",
                "door_pct": s.get("door_pct") or 0,
                "guarantee_cents": s.get("guarantee_cents") or 0,
                "apply_override": int(s.get("apply_override") or 0),
            })
        offers.append({
            "artist_id": r["artist_id"],
            "artist_name": r["artist_name"],
            "gig_id": r["gig_id"],
            "gig_date": str(r["gig_date"]),
            "gig_title": r["gig_title"],
            "venue_id": r["venue_id"],
            "venue_name": r["venue_name"],
            "is_multi_slot": bool(r["is_multi_slot"]),
            "offer_token": r["offer_token"],
            "offer_expires_at": str(r["offer_expires_at"]) if r["offer_expires_at"] else None,
            "hours_remaining": hours_remaining,
            "slots": slots_out,
            # So the banner can say WHY it has no bubbles to show. Without
            # it the empty state reads "No slots match your artist type",
            # which on a picked offer whose slot was filled underneath it
            # is both wrong and unactionable.
            "picked_slot_id": _picked_slot,
            "picked_slot_unavailable": _picked_gone,
        })
    return {"offers": offers}


@router.get("/api/me/series-hold-offers")
def my_series_hold_offers(user=Depends(get_current_user), db=Depends(get_db)):
    """Active series-hold offers for every artist this user can access.
    Sibling to /api/me/hold-offers (which surfaces single-gig offers).
    Series offers are one bundled offer per (token, artist) group;
    clicking opens the series-hold modal via the shared offer_token.
    Added Jul 2026 (audit fix #8 — replaces the per-gig fan-out in
    the legacy banner with a single collapsed entry per series).
    """
    from backend.services.gig_visibility import published_sql as _gv_ps
    _gv_pub_series = _gv_ps('g')
    rows = db.execute(
        text(f"""SELECT wl.artist_id, wl.offer_token,
                       MIN(wl.offer_expires_at) as expires_at,
                       a.name as artist_name,
                       v.id as venue_id, v.venue_name,
                       g.recurring_group_id
                FROM gig_waitlist wl
                JOIN artists a ON a.id = wl.artist_id
                JOIN gigs g ON g.id = wl.gig_id
                JOIN venues v ON v.id = g.venue_id
                WHERE wl.source = 'hold'
                  -- 2026-11-20: the sibling of the bug fixed in
                  -- `my_hold_offers`, and NOT unreachable -- that one
                  -- excludes `recurring_group_id IS NOT NULL` and this
                  -- one requires it, so a hold on a drafted occurrence
                  -- of a recurring series lands here and nowhere else.
                  -- The "build the whole year then uncheck dates"
                  -- workflow is exactly how a drafted series arises.
                  {_gv_pub_series}
                  AND wl.offer_sent = 1
                  AND wl.offer_declined = 0
                  AND wl.offer_expires_at > CURRENT_TIMESTAMP
                  AND g.recurring_group_id IS NOT NULL
                  AND (a.user_id = :uid
                       OR EXISTS (SELECT 1 FROM entity_users eu
                                  WHERE eu.entity_type = 'artist'
                                    AND eu.entity_id = a.id
                                    AND eu.user_id = :uid))
                GROUP BY wl.offer_token, wl.artist_id
                ORDER BY MIN(wl.offer_expires_at) ASC"""),
        {"uid": user.id}
    ).mappings().all()
    from datetime import datetime as _dt
    from backend.services.gig_hold import _list_series_eligible_gigs
    now = _dt.utcnow()
    out = []
    for r in rows:
        hours_remaining = None
        if r["expires_at"]:
            try:
                exp = _dt.strptime(str(r["expires_at"]).replace("T"," ").split(".")[0],
                                    "%Y-%m-%d %H:%M:%S")
                hours_remaining = max(0, round((exp - now).total_seconds() / 3600, 1))
            except Exception:
                pass
        # Use the canonical eligible-gigs computation so the banner count
        # matches what the artist sees when they open the picker. A static
        # COUNT(DISTINCT gig_id) would show 8 dates available for a series
        # even after another artist booked a slot — the bundled-modal would
        # then surface only 7. (Jul 2026 user report.)
        eligible = _list_series_eligible_gigs(db, r["recurring_group_id"], r["artist_id"])
        eligible_gig_count = len({e["gig_id"] for e in eligible})
        if eligible_gig_count == 0:
            # No eligible slots left — the artist will see "no matching
            # dates" if they click into the modal. Skip the banner card
            # entirely so they don't get a confusing dead end.
            continue
        out.append({
            "artist_id": r["artist_id"],
            "artist_name": r["artist_name"],
            "venue_id": r["venue_id"],
            "venue_name": r["venue_name"],
            "recurring_group_id": r["recurring_group_id"],
            "offer_token": r["offer_token"],
            "gig_count": eligible_gig_count,
            "expires_at": str(r["expires_at"]) if r["expires_at"] else None,
            "hours_remaining": hours_remaining,
        })
    return {"offers": out}


@router.get("/api/me/venue-hold-offers")
def my_venue_hold_offers(user=Depends(get_current_user), db=Depends(get_db)):
    """Snapshot of every held gig across every venue this user can manage.
    Powers the venue-side Pending Offers banner — mirrors the artist
    banner but from the venue perspective. Includes current offer
    (artist + countdown), queued/declined/accepted counts, and a
    `needs_action` flag for exhausted gigs that need the venue to
    pick 'Open to All' or 'Cancel Gig'.
    """
    from datetime import datetime as _dt, timedelta as _timedelta
    from backend.services.venue_lineup import venue_today as _vl_venue_today
    from backend.services.gig_span import select_sql as _span_sql
    # Held gigs across every venue this user has access to (primary +
    # secondary via entity_users). Filtered to today-or-later — a held
    # gig in the past is stale and shouldn't clutter the banner.
    #
    # "Today" is the venue's, not UTC's. `gigs.date` is venue-local naive
    # text and this droplet runs UTC, 5-8 hours AHEAD of every US venue,
    # so `AND g.date >= date('now')` — what this asked until 2026-11-28 —
    # was wrong for part of every single day: from about 4pm Pacific the
    # UTC date has already rolled over, and a night dated TODAY
    # venue-local fell off the venue's own Pending Offers banner while a
    # live offer was still out on it. Note the direction, which is the one
    # CLAUDE.md singles out: under-inclusive, so the banner said nothing
    # at all rather than showing something stale.
    #
    # These rows span every venue the user manages, each on its own clock,
    # so there is no single date to bind. The SQL floor is widened by a
    # day — over-inclusive on purpose, since no US zone is more than a day
    # behind UTC — and every surviving row is then measured against ITS
    # OWN venue's today, resolved once per venue rather than once per gig.
    _floor = (_dt.utcnow() - _timedelta(days=1)).strftime("%Y-%m-%d")
    rows = db.execute(
        text(f"""SELECT g.id as gig_id, g.date as gig_date, g.title as gig_title,
                       g.hold_status, g.venue_id, v.venue_name,
                       g.recurring_group_id,
                       -- THE NIGHT'S SPAN (2026-12-05), for the row's
                       -- time column. This banner printed no time at
                       -- all; the other three panels print one, so the
                       -- one list a venue reads about dates in flight
                       -- was the one that did not say when they run.
                       -- `services/gig_span.py` owns the midnight rule.
{_span_sql('g')}
                FROM gigs g JOIN venues v ON v.id = g.venue_id
                WHERE g.hold_status IN ('active', 'exhausted')
                  AND g.date >= :floor
                  AND (v.user_id = :uid
                       OR EXISTS (SELECT 1 FROM entity_users eu
                                  WHERE eu.entity_type = 'venue'
                                    AND eu.entity_id = v.id
                                    AND eu.user_id = :uid))
                ORDER BY g.date ASC, g.id ASC"""),
        {"uid": user.id, "floor": _floor}
    ).mappings().all()
    _today_by_venue = {}

    def _venue_today_cached(vid):
        vid = int(vid)
        if vid not in _today_by_venue:
            _today_by_venue[vid] = _vl_venue_today(db, vid).isoformat()
        return _today_by_venue[vid]

    rows = [r for r in rows
            if str(r["gig_date"])[:10] >= _venue_today_cached(r["venue_id"])]

    # The same three-condition rule `hold-mgmt.js` drops its panel on
    # (2026-12-03), so the banner cannot send a venue to a modal whose
    # panel is no longer there. A finished hold, at a venue that books
    # its own line-up, on a night that already has somebody on it is a
    # record of something over -- it arrived here as `needs_action` with
    # an empty artist list, rendering as "No artists left ... needs your
    # call" about a night where neither clearing the hold nor leaving it
    # changes one thing, since `block_direct_booking` 409s every booking
    # door on the MODE whatever `hold_status` says.
    #
    # Each condition is carrying weight: ACTIVE holds are live offers and
    # this banner is where a venue reads them; at an `artist_books` venue
    # the hold is what shuts the date; and with nothing booked the panel
    # is still the venue's only door to leaving the slots alone.
    #
    # Resolved once per venue, like `_venue_today_cached` above, because
    # these rows span every venue the user manages.
    _vb_by_venue = {}

    def _venue_books_cached(vid):
        if vid not in _vb_by_venue:
            try:
                from backend.services import booking_mode as _bm_banner
                _vb_by_venue[vid] = bool(_bm_banner.venue_books(db, vid))
            except Exception as _e:
                # Fall OPEN, like every other read-side gate here: a
                # lookup failure should leave the banner as it was, not
                # silently empty a venue's pending offers.
                logger.warning(
                    "venue-hold-offers: booking-mode lookup failed for "
                    f"venue {vid}: {_e}")
                _vb_by_venue[vid] = False
        return _vb_by_venue[vid]

    now = _dt.utcnow()
    offers = []
    # For series-aware "booked elsewhere" detection — group by rgid once.
    series_bookings = {}  # rgid -> {aid -> [(gig_id, date)]}
    series_rgids = sorted({r["recurring_group_id"] for r in rows if r["recurring_group_id"]})
    for _rgid in series_rgids:
        series_bookings[_rgid] = {}
        for _rr in db.execute(text("""
            SELECT gs.artist_id, g.id as gig_id, g.date
            FROM gig_slots gs JOIN gigs g ON g.id = gs.gig_id
            WHERE g.recurring_group_id = :rgid
              AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
              AND gs.artist_id IS NOT NULL
        """), {"rgid": _rgid}).mappings().all():
            series_bookings[_rgid].setdefault(int(_rr["artist_id"]), []).append(
                (int(_rr["gig_id"]), str(_rr["date"])[:10])
            )
    for r in rows:
        gid = r["gig_id"]
        rgid = r.get("recurring_group_id")
        venue_id_local = r["venue_id"]
        gig_date_str = str(r["gig_date"])[:10]
        # Window hours for this gig (heuristic for natural-expiry vs decline).
        _winh_row = db.execute(
            text("SELECT COALESCE(hold_offer_window_hours, 24) AS h FROM gigs WHERE id = :gid"),
            {"gid": gid}
        ).scalar()
        win_h = int(_winh_row or 24)
        # Per-gig waitlist snapshot
        wl_rows = db.execute(
            text("""SELECT wl.artist_id, wl.position, wl.offer_sent,
                           wl.offer_sent_at, wl.offer_expires_at, wl.offer_declined,
                           a.name as artist_name, a.artist_type
                    FROM gig_waitlist wl
                    LEFT JOIN artists a ON a.id = wl.artist_id
                    WHERE wl.gig_id = :gid AND wl.source = 'hold'
                    ORDER BY wl.position ASC"""),
            {"gid": gid}
        ).mappings().all()
        # Booked artists via gig_slots — used to derive 'accepted' state
        slot_rows = db.execute(
            text("""SELECT artist_id, status FROM gig_slots WHERE gig_id = :gid"""),
            {"gid": gid}
        ).mappings().all()
        accepted_aids = set(s["artist_id"] for s in slot_rows
                            if s["status"] == "booked" and s["artist_id"])

        queued_count = 0
        declined_count = 0
        accepted_count = 0
        # Per-state artist name lists for truthful hover tooltips
        # (Jul 2026 — replace the misleading "all N declined" summary).
        declined_artists = []
        expired_artists = []
        booked_elsewhere_artists = []
        freq_blocked_artists = []
        current_offer = None
        for w in wl_rows:
            if w["artist_id"] in accepted_aids:
                accepted_count += 1
                continue
            if not w["offer_sent"]:
                queued_count += 1
                # Frequency check for queued artists at this venue
                try:
                    _fd = db.execute(
                        text("""SELECT COALESCE(pa.frequency_days_override, v.artist_frequency_days)
                                FROM venues v LEFT JOIN preferred_artists pa
                                  ON pa.venue_id = v.id AND pa.artist_id = :aid
                                WHERE v.id = :vid"""),
                        {"aid": w["artist_id"], "vid": venue_id_local}
                    ).scalar() or 0
                    if int(_fd) > 0:
                        _cb = db.execute(text("""
                            SELECT g3.date FROM gigs g3
                            LEFT JOIN gig_slots gs2 ON gs2.gig_id = g3.id
                            WHERE g3.venue_id = :vid AND g3.id != :gid
                              AND (g3.artist_id = :aid
                                   OR (gs2.artist_id = :aid AND gs2.status IN
                                       ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')))
                            ORDER BY ABS(julianday(g3.date) - julianday(:gd)) ASC LIMIT 1
                        """), {"vid": venue_id_local, "gid": gid,
                               "aid": w["artist_id"], "gd": gig_date_str}).mappings().first()
                        if _cb:
                            _d1 = _dt.strptime(gig_date_str, "%Y-%m-%d").date()
                            _d2 = _dt.strptime(str(_cb["date"])[:10], "%Y-%m-%d").date()
                            _diff = (_d1 - _d2).days
                            if abs(_diff) <= int(_fd):
                                freq_blocked_artists.append({
                                    "artist_id": w["artist_id"],
                                    "artist_name": w["artist_name"],
                                    "days_apart": int(abs(_diff)),
                                    "direction": "before" if _diff > 0 else "after",
                                    "other_date": str(_cb["date"])[:10],
                                    "required": int(_fd),
                                })
                except Exception:
                    pass
                continue
            if w["offer_declined"]:
                declined_count += 1
                # Series first — did they book another date in the same series?
                if rgid and series_bookings.get(rgid, {}).get(int(w["artist_id"])):
                    other = [(g2, d) for (g2, d) in series_bookings[rgid][int(w["artist_id"])] if g2 != gid]
                    if other:
                        booked_elsewhere_artists.append({
                            "artist_id": w["artist_id"],
                            "artist_name": w["artist_name"],
                            "other_date": other[0][1],
                        })
                        continue
                # Natural expiry vs explicit decline
                natural_expiry = False
                try:
                    _sent = _dt.strptime(str(w["offer_sent_at"]).replace("T"," ").split(".")[0], "%Y-%m-%d %H:%M:%S")
                    _exp = _dt.strptime(str(w["offer_expires_at"]).replace("T"," ").split(".")[0], "%Y-%m-%d %H:%M:%S")
                    _gap_h = (_exp - _sent).total_seconds() / 3600
                    if _gap_h >= win_h * 0.95:
                        natural_expiry = True
                except Exception:
                    pass
                target = expired_artists if natural_expiry else declined_artists
                target.append({"artist_id": w["artist_id"], "artist_name": w["artist_name"]})
                continue
            # Active offer in flight
            hours_remaining = None
            if w["offer_expires_at"]:
                try:
                    exp = _dt.strptime(str(w["offer_expires_at"]).replace("T", " ").split(".")[0], "%Y-%m-%d %H:%M:%S")
                    hours_remaining = max(0, round((exp - now).total_seconds() / 3600, 1))
                except Exception:
                    pass
            current_offer = {
                "artist_id": w["artist_id"],
                "artist_name": w["artist_name"],
                "offer_expires_at": str(w["offer_expires_at"]) if w["offer_expires_at"] else None,
                "hours_remaining": hours_remaining,
            }

        # Slot counts surface in the banner row so the venue sees
        # 'X open / Y booked' next to the date at a glance.
        open_slot_count = sum(1 for s in slot_rows if s["status"] == "open")
        booked_slot_count = sum(1 for s in slot_rows if s["status"] == "booked")
        # Settled, hand-booked and finished: nothing to decide. See the
        # note above `_venue_books_cached`.
        if (r["hold_status"] == "exhausted" and booked_slot_count > 0
                and _venue_books_cached(venue_id_local)):
            continue
        total_slots = len(slot_rows)

        offers.append({
            "gig_id": gid,
            "gig_date": str(r["gig_date"]),
            "gig_title": r["gig_title"],
            # When the night RUNS (2026-12-05), for the row's time
            # column. `services/gig_span.py` resolved it in the query
            # above; `gf-lineup-row.js:timeSpan` is the one formatter.
            "span_start": r["span_start"],
            "span_end": r["span_end"],
            "venue_id": r["venue_id"],
            "venue_name": r["venue_name"],
            "hold_status": r["hold_status"],
            # The banner's own buttons need the MODE, for the same reason
            # `GET /hold-status` carries it: "Open to All" is a promise
            # `block_direct_booking` refuses at a `venue_books` venue, and
            # the handler that draws the button sees only this payload.
            "venue_books": _venue_books_cached(venue_id_local),
            "recurring_group_id": r["recurring_group_id"],
            "current_offer": current_offer,
            "queued_count": queued_count,
            "declined_count": declined_count,
            "accepted_count": accepted_count,
            "total_artists": len(wl_rows),
            "open_slot_count": open_slot_count,
            "booked_slot_count": booked_slot_count,
            "total_slot_count": total_slots,
            # Truthful per-state artist lists (Jul 2026). Powers the
            # per-gig row breakdown + hover tooltips so the venue sees
            # WHICH artists declined / expired / freq-blocked instead of
            # the misleading "all N declined" summary.
            "declined_artists": declined_artists,
            "expired_artists": expired_artists,
            "booked_elsewhere_artists": booked_elsewhere_artists,
            "freq_blocked_artists": freq_blocked_artists,
            # Exhausted = every artist responded (declined/expired) AND
            # at least one slot is still open. Venue needs to act.
            "needs_action": r["hold_status"] == "exhausted",
        })

    return {"offers": offers}


@router.post("/api/series/{recurring_group_id}/hold/resolve-exhausted")
def resolve_exhausted_series_hold(
    recurring_group_id: str, data: dict,
    user=Depends(get_current_user), db=Depends(get_db),
):
    """Bulk resolve every held gig in a recurring series in ONE call.

    Mirrors the per-gig `/api/gigs/{gig_id}/hold/resolve-exhausted`
    endpoint but iterates across every gig in the series. Lets the
    venue "Open to All" or "Cancel empty slots" across 50 dates with
    one click instead of 50 individual API calls (Jul 2026 — Pending
    Holds banner series-grouping).

    Body:
      action: 'open_all' | 'cancel_empty' (required)

    Returns: {ok, gig_count, results: [{gig_id, ok, message}], message}
    """
    from backend.utils import check_venue_access
    action = (data.get("action") or "").lower()
    if action not in ("open_all", "cancel_empty"):
        raise HTTPException(400, "Unknown action — expected 'open_all' or 'cancel_empty'")
    # Authorize the venue (any gig in the series tells us which venue).
    venue_row = db.execute(
        text("""SELECT DISTINCT venue_id FROM gigs
                WHERE recurring_group_id = :rgid LIMIT 1"""),
        {"rgid": recurring_group_id}
    ).mappings().first()
    if not venue_row:
        raise HTTPException(404, "Series not found")
    check_venue_access(db, venue_row["venue_id"], user.id)

    # Find every gig in the series with an active or exhausted hold.
    gig_ids = [r[0] for r in db.execute(
        text("""SELECT id FROM gigs
                WHERE recurring_group_id = :rgid
                  AND hold_status IN ('active', 'exhausted')"""),
        {"rgid": recurring_group_id}
    ).fetchall()]
    if not gig_ids:
        return {"ok": True, "gig_count": 0, "results": [],
                "message": "No held gigs in this series."}

    results = []
    if action == "open_all":
        # Just clear hold_status on every gig — the existing per-gig
        # logic for 'open_all' is one UPDATE. Batch into a single
        # statement.
        db.execute(
            text("""UPDATE gigs SET hold_status = NULL
                    WHERE recurring_group_id = :rgid
                      AND hold_status IN ('active', 'exhausted')"""),
            {"rgid": recurring_group_id}
        )
        db.commit()
        for gid in gig_ids:
            results.append({"gig_id": gid, "ok": True, "message": "Opened to all"})
        return {"ok": True, "gig_count": len(gig_ids), "results": results,
                "message": f"Opened {len(gig_ids)} gig(s) to all artists."}

    # cancel_empty (Jul 2026 spec rewrite): DELETE empty slot rows from
    # gig_slots. If the gig has NO booked / in-flight slots remaining
    # after the deletion, DELETE the whole gig via the canonical
    # delete_gig_completely helper (which cleans up flyers, waitlist,
    # tokens, etc). If at least one booked slot remains, keep the gig
    # and just clear its hold_status.
    from backend.services.gig_cleanup import delete_gig_completely
    total_slots_deleted = 0
    full_gig_deletes = 0
    partial_slot_deletes = 0
    for gid in gig_ids:
        try:
            open_slot_ids = [r[0] for r in db.execute(
                text("SELECT id FROM gig_slots WHERE gig_id = :gid AND status = 'open'"),
                {"gid": gid}
            ).fetchall()]
            booked_or_inflight = db.execute(
                text("""SELECT COUNT(*) FROM gig_slots
                        WHERE gig_id = :gid
                          AND status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')"""),
                {"gid": gid}
            ).scalar() or 0
            if booked_or_inflight == 0:
                # No booked/in-flight slots → delete the gig entirely
                # (and its slots, waitlist, flyers, etc.)
                delete_gig_completely(db, gid)
                total_slots_deleted += len(open_slot_ids)
                full_gig_deletes += 1
                results.append({"gig_id": gid, "ok": True,
                                "deleted": "gig",
                                "message": f"Gig deleted (no booked slots; removed {len(open_slot_ids)} empty slot(s))"})
            else:
                # Multi-slot gig with booked slot(s) — delete just the
                # empty slot rows; keep the gig with the booked ones.
                for sid in open_slot_ids:
                    db.execute(text("DELETE FROM gig_slots WHERE id = :sid"), {"sid": sid})
                # Clear hold_status; gig.status reflects the booked
                # slots' state already.
                db.execute(
                    text("UPDATE gigs SET hold_status = NULL WHERE id = :gid"),
                    {"gid": gid}
                )
                total_slots_deleted += len(open_slot_ids)
                partial_slot_deletes += 1
                results.append({"gig_id": gid, "ok": True,
                                "deleted": "slots",
                                "message": f"Deleted {len(open_slot_ids)} empty slot(s); kept the gig with its booked slot(s)"})
        except Exception as e:
            logger.error(f"[SERIES_RESOLVE] cancel_empty failed gig={gid}: {e}")
            results.append({"gig_id": gid, "ok": False, "message": str(e)})
    db.commit()
    # Build a human-readable summary describing what actually happened.
    bits = []
    if full_gig_deletes:
        bits.append(f"deleted {full_gig_deletes} gig{'s' if full_gig_deletes != 1 else ''} entirely")
    if partial_slot_deletes:
        bits.append(f"removed empty slots from {partial_slot_deletes} gig{'s' if partial_slot_deletes != 1 else ''} with booked slots")
    summary = "; ".join(bits) if bits else "no slots to remove"
    return {"ok": True, "gig_count": len(gig_ids), "results": results,
            "slots_deleted": total_slots_deleted,
            "gigs_deleted": full_gig_deletes,
            "gigs_partial": partial_slot_deletes,
            "message": f"Removed {total_slots_deleted} empty slot(s) — {summary}."}


# ── Gigs that carry their own room-spec copy (2026-10-08) ───────────────────
# A venue editing its room settings needs to know which upcoming gigs will not
# pick the changes up. The snapshot is deliberate, but silent drift is not:
# leaving a venue to find out when an artist turns up expecting the old setup
# is the failure this prevents.

@router.get("/api/venues/{venue_id}/gigs-with-own-setup")
def list_gigs_with_own_setup(venue_id: int,
                             user=Depends(get_current_user), db=Depends(get_db)):
    from backend.utils import check_venue_access
    from backend.services.gig_spec import gigs_with_own_setup
    check_venue_access(db, venue_id, user.id)
    gigs = gigs_with_own_setup(db, venue_id)
    # `stale` is the subset the venue probably cares about: a gig pinned only
    # for its PA, at a venue that just edited its bar tab, needs no action.
    return {"gigs": gigs, "count": len(gigs),
            "stale": [g for g in gigs if g["differs"]]}


@router.post("/api/venues/{venue_id}/gigs-with-own-setup/sync")
def sync_venue_defaults_to_gigs(venue_id: int, payload: dict,
                                user=Depends(get_current_user), db=Depends(get_db)):
    """Re-base the named gigs on the venue's current settings.

    Keeps each gig pinned — it was marked different for a reason — and simply
    copies today's venue answers over its stored copy. A venue that wants a
    gig to follow the venue from now on unticks the box on that gig instead.
    """
    from backend.utils import check_venue_access
    from backend.services.gig_spec import copy_venue_defaults_to
    check_venue_access(db, venue_id, user.id)
    ids = payload.get("gig_ids") or []
    if not isinstance(ids, list):
        raise HTTPException(400, "gig_ids must be a list")
    if len(ids) > 500:
        raise HTTPException(400, "Too many gigs in one request")
    n = copy_venue_defaults_to(db, venue_id, ids)
    db.commit()
    return {"ok": True, "updated": n}


# ══════════════════════════════════════════════════════════════════════
# Draft → Publish (2026-11-20)
#
# The owner, after a venue meeting: *"maybe he curiates his calendar
# before 'publishing' it to the world. ...it's a bad look if he publishes
# dates, an artist is right on top of it and says they are available for
# a date, then he deletes it 5 minutes later because he's still curating
# the calendar?"*
#
# A draft gig is `gigs.is_draft = 1`: the venue sees and edits it, and
# nothing artist-facing surfaces it or lets anyone act on it. The rule
# lives in `services/gig_visibility.py`; these two endpoints are the only
# way a gig leaves that state.
# ══════════════════════════════════════════════════════════════════════


def _publish_gig_ids(db, venue_id: int, gig_ids: list) -> int:
    """Flip the given drafts to published and fire their catch-up blasts.

    Returns how many rows actually changed.

    Scoped to `venue_id` in the UPDATE itself, not just by a prior access
    check, so a caller passing another venue's gig ids changes nothing
    rather than being trusted to have passed its own.

    `AND COALESCE(is_draft, 0) = 1` makes it idempotent and makes the
    count meaningful: publishing an already-published gig is a no-op, so a
    double-clicked Publish button cannot re-blast.

    The blast matters and is easy to miss. `create_gig` fires a catch-up
    for any blast window already in the past, and a draft deliberately
    fires nothing -- so a gig drafted and published inside the 1w/2w/4w
    window would never get that blast at all, because the scheduler only
    fires windows still ahead of it. It runs here instead, per gig, after
    the commit.
    """
    from backend.services.gig_visibility import published_sql  # noqa: F401
    if not gig_ids:
        return 0
    changed = []
    for gid in gig_ids:
        res = db.execute(
            text("""UPDATE gigs SET is_draft = 0
                     WHERE id = :gid AND venue_id = :vid
                       AND COALESCE(is_draft, 0) = 1"""),
            {"gid": int(gid), "vid": venue_id}
        )
        if (res.rowcount or 0) > 0:
            changed.append(int(gid))
    if changed:
        db.commit()
    # After the commit, never inside the loop: the blast opens its own
    # connection and would not see uncommitted rows.
    for gid in changed:
        try:
            fire_catchup_blasts(gid, venue_id)
        except Exception as e:
            logger.warning(f"[PUBLISH] catch-up blast failed gig={gid}: {e}")
    _kickoff_held_publishes(db, changed)
    return len(changed)


def _kickoff_held_publishes(db, gig_ids: list):
    """Start the hold rotations that being a draft deferred.

    A venue can set up a hold at creation -- *"offer these three acts in
    this order"* -- and until 2026-11-20 that fired immediately even on a
    draft, emailing an artist an offer for a gig that does not exist for
    them. `create_gig` now defers it, which means publishing is what has
    to start it, or the venue's hold list sits staged forever and the
    acts it named are never asked. Same reasoning as the catch-up blast
    directly above: a draft fires nothing, so publish fires what was
    missed.

    Per-gig isolation, and a series fires ONCE for the whole group: the
    series path exists so a 26-week hold is one bundled email per artist
    rather than 26, and publishing the group gig-by-gig must not undo
    that.
    """
    if not gig_ids:
        return
    from backend.services import gig_hold
    _series_done = set()
    for gid in gig_ids:
        try:
            row = db.execute(
                text("""SELECT g.recurring_group_id,
                               COALESCE(g.hold_email_artists, 1) AS email_on,
                               (SELECT COUNT(*) FROM gig_waitlist w
                                 WHERE w.gig_id = g.id
                                   AND w.source = 'hold'
                                   AND w.offer_sent = 0
                                   AND w.offer_declined = 0) AS staged,
                               (SELECT COUNT(*) FROM gig_waitlist w2
                                 WHERE w2.gig_id = g.id
                                   AND w2.source = 'hold'
                                   AND w2.offer_sent = 1) AS in_flight
                        FROM gigs g WHERE g.id = :gid"""),
                {"gid": int(gid)}
            ).mappings().first()
            if not row or not int(row["staged"] or 0):
                continue
            if int(row["in_flight"] or 0):
                # Something is already on the clock for this gig -- a
                # Phase 3 finalize, or a hold started by hand while the
                # gig was drafted. Advancing would double-offer.
                continue
            _email = bool(int(row["email_on"] or 0))
            rgid = row["recurring_group_id"]
            if rgid:
                if rgid in _series_done:
                    continue
                _series_done.add(rgid)
                gig_hold.start_series_hold(db, rgid, send_email=_email)
            else:
                gig_hold.send_next_hold_offer(db, int(gid), send_email=_email)
        except Exception as e:
            logger.warning(f"[PUBLISH] hold kickoff failed gig={gid}: {e}")


@router.post("/api/gigs/{gig_id}/publish")
def publish_gig(gig_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Publish one draft gig."""
    from backend.utils import check_venue_access
    row = db.execute(
        text("SELECT venue_id FROM gigs WHERE id = :gid"), {"gid": gig_id}
    ).mappings().first()
    if not row:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, row["venue_id"], user.id)

    # Publishing is what makes a gig solicit artists, so it is gated like
    # posting one. A suspended venue must not be able to route around
    # `create_gig`'s gate by drafting while suspended and publishing later.
    from backend.services.venue_suspension import block_if_suspended
    block_if_suspended(db, row["venue_id"], "publish gigs")

    n = _publish_gig_ids(db, row["venue_id"], [gig_id])
    return {"ok": True, "published": n,
            "already_published": n == 0}


@router.post("/api/venues/{venue_id}/gigs/publish")
def publish_venue_gigs(venue_id: int, data: dict = None,
                       user=Depends(get_current_user), db=Depends(get_db)):
    """Publish a venue's drafts -- the "Publish Calendar" action.

    With `{"gig_ids": [...]}` publishes exactly those; with no body,
    every draft the venue has. The explicit-ids form is what the UI
    should send, because "every draft" is ambiguous the moment a venue
    starts a second calendar while the first is still unpublished.

    Capped at 500 ids per call, matching `copy_venue_defaults_to` above.
    A year of weekly dates is 52, so the cap is generous; it exists so one
    request cannot spawn an unbounded number of blast threads.
    """
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)
    from backend.services.venue_suspension import block_if_suspended
    block_if_suspended(db, venue_id, "publish gigs")

    data = data or {}
    ids = data.get("gig_ids")
    if ids is None:
        ids = [r["id"] for r in db.execute(
            text("""SELECT id FROM gigs
                     WHERE venue_id = :vid AND COALESCE(is_draft, 0) = 1
                     ORDER BY date ASC"""),
            {"vid": venue_id}
        ).mappings().all()]
    if not isinstance(ids, list):
        raise HTTPException(400, "gig_ids must be a list")
    if len(ids) > 500:
        raise HTTPException(400, "Too many gigs in one request")
    try:
        ids = [int(i) for i in ids]
    except (TypeError, ValueError):
        raise HTTPException(400, "gig_ids must be integers")

    n = _publish_gig_ids(db, venue_id, ids)
    return {"ok": True, "published": n}


@router.post("/api/gigs/{gig_id}/unpublish")
def unpublish_gig(gig_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Pull a published gig back to draft -- only while nobody has engaged.

    Refused once an artist is involved, because un-publishing is not a
    cancellation: it would make a gig vanish from the calendar of someone
    who had booked or signalled availability for it, with no notice and no
    cancellation email. A venue that wants a booked gig gone has three
    cancellation endpoints for that, all of which tell the artist.

    "Engaged" is any slot held in a committed state, a single-slot winner
    on `gigs.artist_id`, or any `gig_waitlist` row -- the last because
    availability rows are the whole point of the new booking mode, and
    silently retracting a date somebody raised their hand for is the
    original complaint in reverse.
    """
    from backend.utils import check_venue_access
    row = db.execute(
        text("SELECT venue_id, artist_id FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    if not row:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, row["venue_id"], user.id)

    blocked = unpublish_block_reason(db, gig_id)
    if blocked:
        raise HTTPException(409, blocked)

    db.execute(
        text("UPDATE gigs SET is_draft = 1 WHERE id = :gid AND venue_id = :vid"),
        {"gid": gig_id, "vid": row["venue_id"]}
    )
    db.commit()
    return {"ok": True}


def unpublish_block_reason(db, gig_id: int):
    """Why this gig may NOT be pulled back to draft, or None.

    Extracted 2026-12-03 so the SCREEN and the door give one answer.
    The owner, of the Edit Gig modal: *"the button 'Save as Draft' has
    hover text saying this gig is already published ... the user should
    be able to un-publish it if they want to."* He was right that the
    control was a dead end -- this endpoint has existed since drafts
    shipped and **nothing in the frontend ever called it** -- and the
    fix is to wire it up, not to loosen it.

    So the reason has to reach the UI, and a second copy of these three
    tests written in JavaScript is the drift this codebase keeps paying
    for (CLAUDE.md, on local copies of a gate). The modal asks
    `GET /api/gigs/{id}/unpublish-impact`, which calls this; the POST
    calls it again at the moment of the write, because a screen opened
    two minutes ago is not an authority on what is true now.

    Returns the sentence shown to the venue, so it is written for them
    and not for a log.
    """
    row = db.execute(
        text("SELECT artist_id FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    if not row:
        return "Gig not found"
    if row["artist_id"]:
        return ("This gig has a booked artist. Cancel it instead, so the "
                "artist is told -- un-publishing would just make it "
                "disappear from their calendar.")
    taken = db.execute(
        text("""SELECT 1 FROM gig_slots
                 WHERE gig_id = :gid AND artist_id IS NOT NULL
                   AND status IN ('booked','pending_contract',
                                  'awaiting_venue_contract',
                                  'pending_venue_approval')
                 LIMIT 1"""),
        {"gid": gig_id}
    ).first()
    if taken:
        return ("An artist is already on this gig. Cancel it instead, so "
                "they are told.")
    waiting = db.execute(
        text("SELECT COUNT(*) FROM gig_waitlist WHERE gig_id = :gid"),
        {"gid": gig_id}
    ).scalar() or 0
    if waiting:
        return (f"{waiting} artist(s) have already responded to this gig. "
                f"Un-publishing would remove it from their calendar with "
                f"no explanation \u2014 cancel it instead.")
    return None


@router.get("/api/gigs/{gig_id}/unpublish-impact")
def unpublish_impact(gig_id: int, user=Depends(get_current_user),
                     db=Depends(get_db)):
    """May this gig be pulled back to draft, and if not, why not.

    A read, so the Edit Gig modal can show the control as live or as
    refused-with-a-reason rather than offering a press that 409s. Same
    helper as the POST, so the sentence on the screen is the sentence
    the door would have said.

    It does NOT fail open. A lookup that breaks leaves the control
    disabled with the honest "could not check" wording: un-publishing
    is reversible, so an unnecessary refusal costs a click, while a
    wrongly-offered one that then 409s is the dead button the owner
    reported in the first place.
    """
    from backend.utils import check_venue_access
    row = db.execute(
        text("SELECT venue_id, COALESCE(is_draft, 0) AS is_draft "
             "FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    if not row:
        raise HTTPException(404, "Gig not found")
    check_venue_access(db, row["venue_id"], user.id)
    if int(row["is_draft"] or 0) == 1:
        return {"can_unpublish": False, "already_draft": True, "reason": None}
    reason = unpublish_block_reason(db, gig_id)
    return {"can_unpublish": reason is None, "already_draft": False,
            "reason": reason}
