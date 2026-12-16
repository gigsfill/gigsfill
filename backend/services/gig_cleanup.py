"""
Gig Cleanup Service
====================
Single source of truth for cleaning up all related records when a gig/slot
is cancelled or deleted. Eliminates the 5+ copy-pasted cleanup blocks that
existed across cancel_gig, delete_gig, cancel_slot, and delete_gig_with_slots.
"""

import logging
import os
import shutil
from datetime import datetime as _dt
from sqlalchemy import text

logger = logging.getLogger("gigsfill.services.cleanup")

# Notification types that are tied to contract/booking flow and should be
# removed when the booking is undone:
CONTRACT_NOTIFICATION_TYPES = (
    'contract_signed',
    'contract_countersign_needed',
    'contract_countersigned',
    'contract_artist_signed',
    'contract_pending',
    'gig_booked',
)

# Transaction statuses that mean real money has moved (or is in flight).
# Any cancel / delete that would discard a row in one of these statuses
# without first refunding/reversing through Stripe is a data-integrity
# bug — the audit trail of money already charged would simply vanish.
# Audit fix (May 2026 part 5): widen the tuple to include dispute and
# processing states. Without 'disputed' / 'dispute_won' / 'dispute_lost' /
# 'processing', a gig with an open chargeback or in-flight payment intent
# would pass the assert, then delete_gig_with_slots' bulk
# `DELETE FROM transactions WHERE gig_id=:gid` (gigs.py:4783) would wipe the
# dispute audit trail and the in-flight PI row.
CHARGED_TRANSACTION_STATUSES = (
    'charged', 'paid', 'transferred', 'transfer_failed', 'pending_transfer',
    'disputed', 'dispute_won', 'dispute_lost', 'processing'
)


def assert_no_charged_transactions(db, gig_id: int, artist_id: int = None):
    """Raise HTTPException(409, "CHARGED_TRANSACTION_EXISTS: ...") if any
    transaction tied to this gig (and optionally this artist) is in a
    money-moving state.

    Callers should run this BEFORE invoking ``cleanup_gig_records`` /
    ``delete_gig_completely`` so the venue/admin is forced through the
    explicit refund + transfer-reversal flow in admin_payments.py
    instead of silently dropping the audit trail.

    Door-deal extension (Jun 2026): also block cancellation when any of the
    gig's slots have been SETTLED (settled_at IS NOT NULL).

    Race-safety (Jul 2026 audit): the check + subsequent cleanup are not
    atomic against the payout_scheduler which atomically claims a
    'scheduled' row into 'processing'. Reduce the window by explicitly
    committing before returning (so any concurrent 'processing' transition
    is visible on our next read), and include 'processing' in the state
    set. Full atomicity would need SELECT FOR UPDATE / BEGIN IMMEDIATE
    which isn't portable across our SQLite/Postgres shim — the narrow
    window that remains is acceptable given the scheduler's own idempotency
    on the txn id.
    """
    from fastapi import HTTPException
    # Force any pending state changes to be visible before we assert.
    # Cheap on SQLite; on Postgres a no-op transaction boundary.
    try:
        db.commit()
    except Exception:
        try: db.rollback()
        except Exception: pass
    placeholders = ", ".join(f"'{s}'" for s in CHARGED_TRANSACTION_STATUSES)
    if artist_id is None:
        row = db.execute(
            text(f"""SELECT id, status FROM transactions
                     WHERE gig_id = :gid
                       AND status IN ({placeholders})
                     LIMIT 1"""),
            {"gid": gig_id}
        ).mappings().first()
    else:
        row = db.execute(
            text(f"""SELECT id, status FROM transactions
                     WHERE gig_id = :gid AND artist_id = :aid
                       AND status IN ({placeholders})
                     LIMIT 1"""),
            {"gid": gig_id, "aid": artist_id}
        ).mappings().first()
    if row:
        who = f"for this artist" if artist_id else "on this gig"
        raise HTTPException(
            409,
            f"CHARGED_TRANSACTION_EXISTS: Cannot proceed — a transaction {who} "
            f"is in status '{row['status']}'. Use the cancel-payment / refund "
            f"flow in Admin → Payments first."
        )

    # Door-settle guard: settled slots have a finalized payout amount
    # baked into the transaction. Cancelling without going through the
    # refund flow would leak money in either direction.
    if artist_id is None:
        settled = db.execute(
            text("""SELECT id FROM gig_slots
                    WHERE gig_id = :gid AND settled_at IS NOT NULL LIMIT 1"""),
            {"gid": gig_id}
        ).mappings().first()
    else:
        settled = db.execute(
            text("""SELECT id FROM gig_slots
                    WHERE gig_id = :gid AND artist_id = :aid
                      AND settled_at IS NOT NULL LIMIT 1"""),
            {"gid": gig_id, "aid": artist_id}
        ).mappings().first()
    if settled:
        who = f"for this artist" if artist_id else "on this gig"
        raise HTTPException(
            409,
            f"SETTLED_DOOR_DEAL_EXISTS: Cannot cancel — a door deal {who} "
            f"has already been settled. Use the refund/reversal flow in "
            f"Admin → Payments to reverse the settlement first."
        )


def _retire_free_trial_row(db, gig_id: int, artist_id: int = None,
                           note: str = "Cancelled"):
    """Close out a free-trial audit row without deleting it.

    THE 2026-08-21 POLICY, AND THE BUG IT CARRIED UNTIL 2026-12-06.

    A cancel keeps `status='free_trial'` rows so support can prove "yes,
    that artist was booked here under trial" -- the row is the only record
    that the booking ever existed, since the contract and the slot are
    both wiped. That part was right. What it did NOT do was take the row
    out of the live set, and `idx_transactions_gig_artist` is

        UNIQUE(gig_id, artist_id) WHERE status NOT IN
                                  ('cancelled', 'payment_cancelled')

    so the retired row went on occupying the slot. Re-book the same act on
    the same night and the new booking's audit row hit the constraint; the
    INSERT is wrapped, so it was swallowed as `[FREE_TRIAL] could not
    record audit row: UNIQUE constraint failed` and the SECOND booking --
    the live one -- ended up with no financial record at all. Reported off
    gig 790 on 2026-12-06, where the surviving row was stamped
    "| Booking cancelled" and dated the FIRST countersign.

    `payment_cancelled` rather than `cancelled`, deliberately. Both are
    excluded from that index, so either fixes the collision -- but
    `payment_cancelled` is the status this codebase already uses for a
    money row kept as a record (`stripe_connect` writes one explicitly
    "for audit (no charge was ever scheduled)"), it is already counted in
    the admin tally's cancelled bucket and in `analytics`'
    `cancelled_payments`, and it is already listed where
    `stripe_connect` enumerates settled-or-closed states. `cancelled`
    would have fallen into none of those and the row would have shown up
    in no column at all.

    `transaction_type` is LEFT ALONE, and that is what keeps the audit
    trail readable: `billing_mode.TXN_TYPES_SELF_PAID` and
    `recorded_payer` identify a trial night by its TYPE, never its
    status, so the row still answers "who paid for this night" correctly
    after being retired. The one reader that keys on
    `status='free_trial'` and should NOT see a cancelled booking is
    `admin.py`'s trial-cutover scan, which looks for upcoming trial gigs
    -- excluding a cancelled one there is a correction, not a loss.

    The note records WHEN, because "Gig cancelled" with no date is a
    record that something happened and not an audit trail.
    """
    try:
        stamp = _dt.utcnow().strftime("%Y-%m-%d %H:%M")
    except Exception:
        stamp = ""
    where = "gig_id = :gid AND status = 'free_trial'"
    params = {"gid": gig_id, "note": f"{note} {stamp}".strip()}
    if artist_id is not None:
        where += " AND artist_id = :aid"
        params["aid"] = int(artist_id)
    db.execute(
        text(f"""UPDATE transactions
                    SET notes = COALESCE(notes || ' | ', '') || :note,
                        status = 'payment_cancelled'
                  WHERE {where}"""),
        params)


def cleanup_gig_records(db, gig_id: int, artist_id: int = None):
    """
    Remove transactions, contracts, payment_cancellations, and contract-related
    notifications for a gig. If artist_id is provided, only removes records for
    that specific artist (for multi-slot cancellations).
    
    Args:
        db: SQLAlchemy session
        gig_id: The gig ID to clean up
        artist_id: Optional — if set, only clean up records for this artist
    """
    try:
        if artist_id is not None:
            # Slot-level cleanup: only this artist's records

            # ── Fix venue_charge parent row BEFORE deleting artist records ──
            # Get this artist's payout amount so we can subtract it from the
            # venue_charge row (which has artist_id=NULL and persists across slot changes)
            artist_payout_row = db.execute(
                text("""SELECT t.amount_cents, t.artist_payout_cents, t.commission_cents, t.parent_transaction_id
                        FROM transactions t
                        WHERE t.gig_id = :gid AND t.artist_id = :aid
                          AND t.transaction_type IN ('artist_payout', 'single')
                        LIMIT 1"""),
                {"gid": gig_id, "aid": artist_id}
            ).mappings().first()

            if artist_payout_row:
                slot_amount   = artist_payout_row["amount_cents"] or 0
                slot_fee      = artist_payout_row["commission_cents"] or 0
                parent_id     = artist_payout_row["parent_transaction_id"]

                if parent_id:
                    # Multi-slot: figure out whether this is the last booked artist.
                    # If yes, the parent venue_charge gets deleted here.
                    # If no, we leave the parent alone — the artist's payout child
                    # is deleted further below, and _recompute_gig_fees() at the end
                    # of this branch normalizes the remaining children's numbers.
                    remaining_payouts = db.execute(
                        text("""SELECT COUNT(*) FROM transactions
                                WHERE parent_transaction_id = :pid AND artist_id != :aid
                                AND transaction_type = 'artist_payout'
                                AND status NOT IN ('payment_cancelled')"""),
                        {"pid": parent_id, "aid": artist_id}
                    ).scalar() or 0
                    if remaining_payouts == 0:
                        # No other artists on this gig — delete the venue_charge entirely
                        db.execute(
                            text("DELETE FROM payment_cancellations WHERE transaction_id = :pid"),
                            {"pid": parent_id}
                        )
                        db.execute(
                            text("DELETE FROM transactions WHERE id = :pid"),
                            {"pid": parent_id}
                        )
                        logger.info(f"Deleted venue_charge txn {parent_id} (no remaining slots for gig {gig_id})")
                else:
                    # Single-slot gig ('single' type, no parent): delete it directly.
                    # Audit fix #12 (May 2026): scope to this artist (or NULL) so
                    # an unrelated single/venue_charge row doesn't get dropped if
                    # one ever exists with a different artist_id on the same gig.
                    db.execute(
                        text("""DELETE FROM payment_cancellations
                                WHERE transaction_id IN (
                                    SELECT id FROM transactions WHERE gig_id = :gid
                                    AND transaction_type IN ('venue_charge','single')
                                    AND (artist_id = :aid OR artist_id IS NULL)
                                )"""),
                        {"gid": gig_id, "aid": artist_id}
                    )
                    db.execute(
                        text("""DELETE FROM transactions
                                WHERE gig_id = :gid
                                  AND transaction_type IN ('venue_charge','single')
                                  AND (artist_id = :aid OR artist_id IS NULL)"""),
                        {"gid": gig_id, "aid": artist_id}
                    )
                    logger.info(f"Deleted single/venue_charge txn for gig {gig_id} (artist {artist_id} cancelled)")

            db.execute(
                text("""DELETE FROM payment_cancellations
                        WHERE transaction_id IN (
                            SELECT id FROM transactions WHERE gig_id = :gid AND artist_id = :aid
                        )"""),
                {"gid": gig_id, "aid": artist_id}
            )
            # 2026-08-21: preserve free_trial audit rows on cancel — they
            # carry no money but they DO carry the record that this booking
            # existed under a Free Trial. Losing them means we can't later
            # prove "yes, that artist was booked here under trial" for
            # dispute or support. Just stamp the notes column and leave the
            # row; if the gig itself gets hard-deleted, the row goes with
            # it via FK (acceptable — the gig is gone too).
            # THE DELETE GOES FIRST, and it is keyed on transaction_TYPE.
            #
            # Both halves matter. It used to read `status != 'free_trial'`,
            # which worked only while a retired row kept that status --
            # and retiring it to `payment_cancelled` (which is what takes
            # it out of the unique index) put it straight in this DELETE's
            # path, so the SECOND cancel on a night erased the FIRST
            # booking's audit row. Three bookings left one record. The
            # type never changes, so keying on it preserves every retired
            # row and the order below stops mattering for correctness --
            # it is kept because the retire step should not have to race
            # a delete.
            #
            # A self-pay row is `transaction_type='self_pay_fee'` and is
            # still removed: a cancelled booking must not go on accruing
            # a platform fee.
            db.execute(
                text("""DELETE FROM transactions
                         WHERE gig_id = :gid AND artist_id = :aid
                           AND COALESCE(transaction_type,'') != 'free_trial'"""),
                {"gid": gig_id, "aid": artist_id}
            )
            _retire_free_trial_row(db, gig_id, artist_id=artist_id,
                                   note="Booking cancelled")
            # Delete signed PDF files for this artist's contracts
            contracts = db.execute(
                text("SELECT signed_pdf_path, pdf_file_path FROM gig_contracts WHERE gig_id = :gid AND artist_id = :aid"),
                {"gid": gig_id, "aid": artist_id}
            ).mappings().all()
            for gc in contracts:
                for path_key in ("signed_pdf_path",):  # NEVER delete pdf_file_path — it is the venue template PDF shared across gigs
                    fpath = gc.get(path_key)
                    if fpath:
                        abs_path = fpath.lstrip("/")
                        if os.path.isfile(abs_path):
                            try:
                                os.remove(abs_path)
                                logger.debug(f"Deleted contract file: {abs_path}")
                            except OSError as fe:
                                logger.warning(f"Could not delete {abs_path}: {fe}")
            # Delete contract directory if empty
            contract_dir = os.path.join("app", "static", "uploads", "contracts", "signed", f"gig_{gig_id}")
            if os.path.isdir(contract_dir) and not os.listdir(contract_dir):
                try:
                    os.rmdir(contract_dir)
                except OSError:
                    pass

            db.execute(
                text("DELETE FROM gig_contracts WHERE gig_id = :gid AND artist_id = :aid"),
                {"gid": gig_id, "aid": artist_id}
            )

            # Re-normalize the parent venue_charge and any remaining children
            # under the gig-level fee model (no-op if parent was deleted above
            # or the gig is past 'scheduled'/'test' status).
            # Deferred import: avoids a circular import at module load time.
            from backend.routes.gigs import _recompute_gig_fees
            _recompute_gig_fees(db, gig_id)
        else:
            # Full gig cleanup: all artists
            db.execute(
                text("""DELETE FROM payment_cancellations
                        WHERE transaction_id IN (
                            SELECT id FROM transactions WHERE gig_id = :gid
                        )"""),
                {"gid": gig_id}
            )
            # 2026-08-21: same free-trial-audit-preservation policy as the
            # artist-scoped branch above — see comment there for rationale.
            # Delete first -- see the note in the artist-scoped branch.
            db.execute(
                text("DELETE FROM transactions WHERE gig_id = :gid "
                     "AND COALESCE(transaction_type,'') != 'free_trial'"),
                {"gid": gig_id}
            )
            _retire_free_trial_row(db, gig_id, note="Gig cancelled")
            # Delete signed PDF files for all contracts
            contracts = db.execute(
                text("SELECT signed_pdf_path, pdf_file_path FROM gig_contracts WHERE gig_id = :gid"),
                {"gid": gig_id}
            ).mappings().all()
            for gc in contracts:
                for path_key in ("signed_pdf_path",):  # NEVER delete pdf_file_path — it is the venue template PDF shared across gigs
                    fpath = gc.get(path_key)
                    if fpath:
                        abs_path = fpath.lstrip("/")
                        if os.path.isfile(abs_path):
                            try:
                                os.remove(abs_path)
                                logger.debug(f"Deleted contract file: {abs_path}")
                            except OSError as fe:
                                logger.warning(f"Could not delete {abs_path}: {fe}")
            # Delete contract directory if exists
            contract_dir = os.path.join("app", "static", "uploads", "contracts", "signed", f"gig_{gig_id}")
            if os.path.isdir(contract_dir):
                try:
                    shutil.rmtree(contract_dir)
                    logger.debug(f"Deleted contract dir: {contract_dir}")
                except OSError as fe:
                    logger.warning(f"Could not delete dir {contract_dir}: {fe}")

            db.execute(
                text("DELETE FROM gig_contracts WHERE gig_id = :gid"),
                {"gid": gig_id}
            )
        
        # Always remove contract-related notifications for the gig
        type_list = ", ".join(f"'{t}'" for t in CONTRACT_NOTIFICATION_TYPES)
        db.execute(
            text(f"""DELETE FROM notifications WHERE gig_id = :gid 
                     AND notification_type IN ({type_list})"""),
            {"gid": gig_id}
        )
        
        logger.debug(f"Cleaned up records for gig={gig_id}, artist={artist_id}")

    except Exception as e:
        # Audit fix (May 2026 part 2): previously this swallowed the
        # exception, called rollback, returned silently — callers kept
        # mutating (slot reset, emails, blasts) assuming cleanup
        # succeeded, leaving the DB in a half-cleaned state. Now we log
        # with the stack trace AND re-raise so the caller can react.
        logger.error(
            f"Cleanup failed for gig={gig_id}, artist={artist_id}: {e}",
            exc_info=True
        )
        try: db.rollback()
        except Exception: pass
        raise


def cleanup_hold_records(db, gig_id: int) -> None:
    """Cancellation-side cleanup for the Hold-Gig feature (Jun 2026 audit).

    Called whenever a gig is cancelled / deleted / has its booked artist
    cancelled. Three of the cancellation endpoints had no hold-aware
    cleanup, so:
      - hold_status stayed 'active'/'exhausted' (gig still hidden from
        public search forever)
      - In-flight email links stayed valid (an artist could click their
        old email Accept link and try to book a slot that no longer exists)
      - On a subsequent /hold/start the old hold_waitlist rows would be
        replayed, causing duplicate offer emails to artists who had
        already declined the previous cycle.

    What it does: tell every act holding a live offer (below), mark the
    in-flight offers consumed (offer_declined=1, offer_expires_at=now)
    and clear hold_status on the gig. The rows themselves SURVIVE, for
    audit history — this is the cancel path, where the gig row stays.

    There is deliberately no row-deleting mode. It had one until
    2026-11-28 (`delete_rows=True`, documented as being for "full-gig
    delete paths") and nothing had ever called it, because the full-gig
    path is `delete_gig_completely`, which does those same two DELETEs
    (gig_waitlist, waitlist_offered) inline and drops the gig row that
    hold_status lives on. A flag whose one described caller does the work
    itself is a reader's trap, not an option.

    Idempotent — safe to call on a gig with no hold history.

    2026-11-27: it now TELLS the act, before invalidating anything. This
    function has killed in-flight offers since the Jun 2026 audit and its
    own docstring above says why — the stale Accept link — so the code
    always knew an offer was in flight, and the one person holding it was
    the one person never told. The full-delete paths are hooked
    separately, at `delete_gig_completely`, for the same reason.
    """
    try:
        from backend.services.venue_lineup import notify_offers_date_removed
        notify_offers_date_removed(db, gig_id, cancelled=True)
    except Exception as e:
        # Never costs the cleanup. An email that cannot be composed must
        # not leave a cancelled gig with its offers still live.
        logger.warning(f"cleanup_hold_records notice skip gig={gig_id}: {e}")
    try:
        # Invalidate any in-flight offer first so a stale email click
        # hits respond_to_hold_offer's "no longer active" branch.
        db.execute(
            text("""UPDATE gig_waitlist
                    SET offer_declined = 1,
                        offer_expires_at = CURRENT_TIMESTAMP
                    WHERE gig_id = :gid
                      AND source = 'hold'
                      AND offer_sent = 1
                      AND offer_declined = 0"""),
            {"gid": gig_id}
        )
        # Clear hold state on the gig itself so the gig becomes
        # publicly visible again (or is fully wound down).
        db.execute(
            text("UPDATE gigs SET hold_status = NULL WHERE id = :gid"),
            {"gid": gig_id}
        )
    except Exception as e:
        logger.warning(f"cleanup_hold_records failed gig={gig_id}: {e}")


def delete_gig_completely(db, gig_id: int):
    """
    Delete a gig and ALL related records: slots, transactions, contracts,
    notifications. Used by venue-initiated delete operations.
    
    Args:
        db: SQLAlchemy session
        gig_id: The gig to delete
    """
    # FIRST, while the gig, the venue and the artist rows still exist:
    # everything the email says is read off rows this function is about to
    # delete (2026-11-27, the owner: *"yes if venue deletes date, artist
    # needs to be notified"*). Eight call sites reach here — the series
    # shrink, Delete Recurring, the venue UI's Cancel Gig among them — and
    # hooking the one function rather than the eight is the lesson
    # CLAUDE.md draws from the three cancellation endpoints.
    try:
        from backend.services.venue_lineup import notify_offers_date_removed
        notify_offers_date_removed(db, gig_id, cancelled=False)
    except Exception as e:
        logger.warning(f"delete_gig_completely notice skip gig={gig_id}: {e}")
    cleanup_gig_records(db, gig_id)
    # Clean up tables that cleanup_gig_records doesn't cover — wrapped for safety
    # Optional tables — commit each separately
    for _sql, _p in [
        ("DELETE FROM gig_email_log WHERE gig_id = :gid", {"gid": gig_id}),
        ("DELETE FROM public_activity WHERE gig_id = :gid", {"gid": gig_id}),
    ]:
        try:
            db.execute(text(_sql), _p)
            db.commit()
        except Exception as _de:
            logger.warning(f"delete_gig_completely optional skip ({_sql[:40]}): {_de}")
            db.rollback()
    # Core deletes — ALL tables with FK to gigs must be cleared first
    db.execute(text("DELETE FROM notifications WHERE gig_id = :gid"), {"gid": gig_id})
    db.execute(text("DELETE FROM gig_messages WHERE gig_id = :gid"), {"gid": gig_id})
    db.execute(text("DELETE FROM gig_waitlist WHERE gig_id = :gid"), {"gid": gig_id})
    # waitlist_offered persists tokens after row deletion — must also clean on gig delete
    try:
        db.execute(text("DELETE FROM waitlist_offered WHERE gig_id = :gid"), {"gid": gig_id})
    except Exception as _woe:
        logger.warning(f"delete_gig_completely waitlist_offered skip: {_woe}")
    # Audit YELLOW fix (Jul 1 2026): gig_cancelled_artists was left behind
    # on gig delete. If a gig id ever recycles (Postgres serial gap +
    # admin manual reset), a stale row could exclude an artist from a
    # totally unrelated future gig's blast. Optional table — wrapped.
    try:
        db.execute(text("DELETE FROM gig_cancelled_artists WHERE gig_id = :gid"), {"gid": gig_id})
    except Exception as _gcae:
        logger.warning(f"delete_gig_completely gig_cancelled_artists skip: {_gcae}")
    # Same reasoning for the reminder tables (2026-10-12, and
    # venue_payment_reminder_log added by the 2026-11-18 audit). All three
    # declare ON DELETE CASCADE, but every sibling here is deleted explicitly
    # and the cascade only fires while PRAGMA foreign_keys is on — relying on
    # it where nothing else does is how orphans accumulate unnoticed.
    for _tbl in ("gig_artist_declines", "gig_reminder_log",
                 "venue_payment_reminder_log"):
        try:
            db.execute(text(f"DELETE FROM {_tbl} WHERE gig_id = :gid"), {"gid": gig_id})
        except Exception as _gre:
            logger.warning(f"delete_gig_completely {_tbl} skip: {_gre}")
    # pending_approval_tokens carries per-(gig, artist) email approval
    # tokens that never expire on their own — clear on gig delete so a
    # recycled id can't replay.
    try:
        db.execute(text("DELETE FROM pending_approval_tokens WHERE gig_id = :gid"), {"gid": gig_id})
    except Exception as _pate:
        logger.warning(f"delete_gig_completely pending_approval_tokens skip: {_pate}")
    # Whose cached rating this delete invalidates has to be read BEFORE the
    # rows go: `artists.avg_rating` / `review_count` are a cache over
    # `artist_reviews`, and afterwards there is nothing left to ask. Skipping
    # it left two production artists advertising a 5.0 with no review behind
    # it -- see services/review_rating.py. Imported locally, like the two
    # venue_lineup calls below: this module is reached from routes/gigs.py.
    from backend.services.review_rating import recompute_artists as _recompute_artists
    try:
        _rated_artists = [r[0] for r in db.execute(
            text("SELECT DISTINCT artist_id FROM artist_reviews WHERE gig_id = :gid"),
            {"gid": gig_id}).fetchall()]
    except Exception:
        _rated_artists = []
    db.execute(text("DELETE FROM artist_reviews WHERE gig_id = :gid"), {"gid": gig_id})
    # BUG FIX (Jul 2026 audit): venue_reviews.gig_id is nullable, so a stale
    # row was left behind pointing at the deleted gig. The public
    # list_venue_reviews payload then exposed a dead gig_id. NULL the FK
    # instead of deleting so the review (rating + text) survives — that's
    # the same policy user-account delete now uses for authored reviews.
    try:
        db.execute(text("UPDATE venue_reviews SET gig_id = NULL WHERE gig_id = :gid"), {"gid": gig_id})
    except Exception as _vre:
        logger.warning(f"delete_gig_completely venue_reviews.gig_id NULL skip: {_vre}")
    # The band's own ledger for this night (2026-11-17). Both tables carry a
    # FOREIGN KEY to gigs, and PRAGMA foreign_keys is ON for every
    # connection, so leaving them made `DELETE FROM gigs` fail outright --
    # the venue's Cancel Gig died on a constraint the moment any artist had
    # split the night. Found by the 2026-11-18 audit.
    #
    # The ROSTER (`artist_band_members`) is deliberately not touched: it
    # belongs to the act, not to the gig, and survives every gig on it.
    for _ledger in ("gig_band_splits", "artist_gig_payment_status"):
        try:
            db.execute(text(f"DELETE FROM {_ledger} WHERE gig_id = :gid"),
                       {"gid": gig_id})
        except Exception as _le:
            logger.warning("delete_gig_completely %s skip: %s", _ledger, _le)

    # ── transactions, which this function never cleaned up ──────────────
    #
    # 2026-12-02, the owner, pressing Delete Gig on Aztec's cancelled
    # Dec 1 night: *"Failed to cancel gig: Delete failed:
    # (sqlite3.IntegrityError) FOREIGN KEY constraint failed [SQL: DELETE
    # FROM gigs WHERE id = ?] [parameters: (776,)]"*.
    #
    # `transactions.gig_id` carries a FOREIGN KEY to gigs AND is NOT
    # NULL, and `PRAGMA foreign_keys` is ON for every connection here --
    # so any surviving row makes `DELETE FROM gigs` fail outright, and
    # this function had no transactions cleanup of any kind. Exactly the
    # shape the 2026-11-18 audit found for `gig_band_splits` below, one
    # table over.
    #
    # WHY THE ROW WAS THERE. `cleanup_gig_records` keeps
    # `status='free_trial'` rows on purpose (the 2026-08-21 audit policy)
    # and stamps "Gig cancelled" into their notes instead of removing
    # them. That is right for a CANCEL, where the gig row survives and
    # the note still has something to point at. On a hard delete it left
    # the one row that blocks the delete -- so a venue could cancel a
    # night and then never be rid of it. It only ever showed on a
    # free-trial booked gig, which is every demo and no charged one.
    #
    # WHY DELETED AND NOT DETACHED. The first fix NULLed `gig_id`, the
    # same move `venue_reviews` gets twenty lines above -- and the column
    # is NOT NULL, so it threw. Keeping the row therefore means keeping
    # the gig. The choice is delete the row or refuse the delete, and the
    # owner asked to be able to delete. A free-trial row is the safe one
    # to lose: `amount_cents` is 0, there is no payment intent and no
    # transfer, so nothing here records money that moved.
    #
    # WHAT REACHES THIS LINE, precisely -- the first draft of the comment
    # here claimed more than the code can deliver. `delete_gig_completely`
    # calls `cleanup_gig_records` at the top, and THAT already runs
    # `DELETE FROM transactions WHERE gig_id = :gid AND status !=
    # 'free_trial'`. So every non-free-trial row is gone before this
    # statement, and the rows below are free-trial ones by construction.
    #
    # Money is protected a step earlier, by
    # `assert_no_charged_transactions`, which both callers run on the way
    # in (its own docstring says to) and which 409s rather than letting a
    # charged gig be cancelled at all. The `_money` check below is a
    # tripwire for a future in which a free-trial row could carry a
    # figure -- cheap to keep, and it has never fired. It is NOT the
    # thing standing between a venue and a deleted payment record.
    try:
        _txns = db.execute(
            text("SELECT id, status FROM transactions WHERE gig_id = :gid"),
            {"gid": gig_id}).mappings().all()
        if _txns:
            _money = [r["id"] for r in _txns
                      if str(r["status"] or "").lower()
                      in ("charged", "paid", "transferred", "processing")]
            if _money:
                logger.error(
                    "delete_gig_completely gig %s: transaction(s) %s look "
                    "CHARGED and are about to be deleted -- "
                    "assert_no_charged_transactions should have refused "
                    "this delete", gig_id, _money)
            # NOTHING IS NEEDED FOR `payment_cancellations` HERE, and
            # that was checked rather than assumed. It carries NO ACTION
            # foreign keys to `transactions` AND to `gigs`, so a row
            # there blocks this delete twice over -- but
            # `cleanup_gig_records`, which runs at the top of this
            # function, already clears it on every branch. Two defensive
            # DELETEs were written here first and both proved DEAD: with
            # a real `payment_cancellations` row in the fixture, removing
            # either one changed nothing (mutation-tested 2026-12-02).
            # Unexercised cleanup is worse than none -- it reads as the
            # thing keeping the delete working, so the next person
            # changing `cleanup_gig_records` thinks this covers them.
            db.execute(text("DELETE FROM transactions WHERE gig_id = :gid"),
                       {"gid": gig_id})
            logger.info(
                "delete_gig_completely gig %s: removed %d transaction(s) %s",
                gig_id, len(_txns), [r["id"] for r in _txns])
    except Exception as _txe:
        # Not swallowed silently: if this fails the `DELETE FROM gigs`
        # below fails too, and the caller surfaces that to the venue.
        logger.warning(
            "delete_gig_completely transactions cleanup failed for gig "
            "%s: %s", gig_id, _txe)

    db.execute(text("DELETE FROM gig_slots WHERE gig_id = :gid"), {"gid": gig_id})
    # Jul 1 2026: capture the recurring_group_id BEFORE deleting so we
    # can clean up an orphaned singleton series after the row is gone.
    try:
        _rgid_row = db.execute(
            text("SELECT recurring_group_id FROM gigs WHERE id = :gid"),
            {"gid": gig_id}
        ).mappings().first()
        _rgid = (_rgid_row or {}).get("recurring_group_id")
    except Exception:
        _rgid = None
    db.execute(text("DELETE FROM gigs WHERE id = :gid"), {"gid": gig_id})
    # Series-shrink cleanup (Jul 1 2026): if this delete leaves the
    # recurring group with fewer than 2 members, the survivor(s) aren't
    # really a "series" anymore — a series-of-one is just a standalone
    # gig. Null out the recurring_* fields on the survivors so the
    # frontend doesn't render "🔁 This gig is part of a recurring
    # series" for a lone gig. User-visible case: venue deletes all
    # other members of a series; the last one still claims series
    # membership in the modal.
    if _rgid:
        try:
            _remaining = db.execute(
                text("SELECT COUNT(*) FROM gigs WHERE recurring_group_id = :rgid"),
                {"rgid": _rgid}
            ).scalar() or 0
            if int(_remaining) < 2:
                db.execute(
                    text("""UPDATE gigs SET
                                recurring_group_id = NULL,
                                is_recurring = 0,
                                recurring_interval_weeks = NULL,
                                recurring_days_of_week = NULL,
                                recurring_end_type = NULL,
                                recurring_end_after = NULL,
                                recurring_end_by_date = NULL
                            WHERE recurring_group_id = :rgid"""),
                    {"rgid": _rgid}
                )
                logger.info(f"[SERIES_CLEANUP] delete_gig_completely: recurring group {_rgid[:12] if isinstance(_rgid,str) else _rgid} shrank to {int(_remaining)} member(s); cleared recurring fields on survivor(s).")
        except Exception as _sce:
            logger.warning(f"delete_gig_completely series-shrink cleanup skip for rgid={_rgid}: {_sce}")
    # The cached ratings those deleted reviews fed. LAST, because
    # `recompute_artists` commits its own write and this function does not
    # commit at the end -- its callers do. Placing it beside the DELETE would
    # make everything up to that point durable before the rest of the
    # function ran. (Line ~511 already commits mid-way, deliberately, for the
    # optional tables; this keeps the extra commit at the end instead of
    # adding a second one in the middle.)
    _recompute_artists(db, _rated_artists)
    logger.debug(f"Deleted gig={gig_id} and all related records")
