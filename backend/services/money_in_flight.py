"""Is there money still moving for this act / this venue?

Two questions, asked before anything repoints or clears a payment setting:

* **Unsent payouts** for an artist. The payout sweep resolves the destination
  LATE -- `backend/payout_scheduler.py` reads
  `entity_payment_settings.stripe_connect_account_id` at transfer time, not at
  booking time -- so changing that column changes where an already-earned,
  not-yet-sent payout lands, and clearing it makes the sweep skip the row with
  no destination at all. A row that is already `transferred` is past this
  point: the money left to the old account and has a `stripe_transfer_id` to
  prove it, so it is NOT in flight for our purposes.

* **Uncharged venue charges.** Same shape on the other side: the charge sweep
  reads the venue's `stripe_payment_method_id` when it runs, so removing the
  card while a charge is scheduled means the charge fails and an artist who
  played does not get paid.

Both fail CLOSED. On any error they answer "yes, there is money moving",
because the cost of a false yes is a refusal the owner can retry later, and
the cost of a false no is a stranded payout.
"""
import logging

from sqlalchemy import text

logger = logging.getLogger("gigsfill.money_in_flight")

# Everything before the transfer actually leaves. `charge_retry` and
# `transfer_failed` are included deliberately: those rows are still owed and
# the hourly sweep will pick them up again.
UNSENT_PAYOUT_STATUSES = ('pending', 'scheduled', 'charge_retry',
                          'pending_transfer', 'transfer_failed')
UNCHARGED_VENUE_STATUSES = ('pending', 'scheduled', 'charge_retry')


def _lit(statuses):
    """A SQL literal list. These tuples are module constants, never input --
    inlined because the `?`-to-`%s` shim in `backend/db.py` cannot expand a
    bound tuple."""
    return "(" + ", ".join("'" + s + "'" for s in statuses) + ")"


_UNSENT_OWN = """
    SELECT COUNT(*) FROM transactions
     WHERE artist_id = :aid
       AND transaction_type IN ('artist_payout', 'single')
       AND status IN """ + _lit(UNSENT_PAYOUT_STATUSES)

# Legacy rows carry no `artist_id` and the sweep falls back to `to_user_id` --
# which fans out across every act the user owns, so any such row could be
# routed to this act. Counted for the same fail-closed reason.
_UNSENT_LEGACY = """
    SELECT COUNT(*) FROM transactions t
     WHERE t.artist_id IS NULL
       AND t.transaction_type IN ('artist_payout', 'single')
       AND t.to_user_id = (SELECT user_id FROM artists WHERE id = :aid)
       AND t.status IN """ + _lit(UNSENT_PAYOUT_STATUSES)

_UNCHARGED_VENUE = """
    SELECT COUNT(*) FROM transactions t
      JOIN gigs g ON g.id = t.gig_id
     WHERE g.venue_id = :vid
       AND t.transaction_type IN ('venue_charge', 'single')
       AND t.status IN """ + _lit(UNCHARGED_VENUE_STATUSES)


def unsent_artist_payouts(db, artist_id: int) -> int:
    """How many payouts this act is owed that have not been sent yet."""
    try:
        own = int(db.execute(text(_UNSENT_OWN), {"aid": artist_id}).scalar() or 0)
        legacy = int(db.execute(text(_UNSENT_LEGACY),
                                {"aid": artist_id}).scalar() or 0)
        return own + legacy
    except Exception as e:
        logger.warning("[MONEY IN FLIGHT] artist %s: %s -- failing closed",
                       artist_id, e)
        return 1


def uncharged_venue_charges(db, venue_id: int) -> int:
    """How many charges this venue owes that have not been taken yet."""
    try:
        return int(db.execute(text(_UNCHARGED_VENUE),
                              {"vid": venue_id}).scalar() or 0)
    except Exception as e:
        logger.warning("[MONEY IN FLIGHT] venue %s: %s -- failing closed",
                       venue_id, e)
        return 1


# ── bookings that still need a payout account ────────────────────────────────
#
# 2026-11-17, the owner, on removing a payout account: *"they can't remove
# payment option if they have booked gigs with venues that will pay them
# through gigsfill. if venues pay themselves, they can remove payment method.
# but any booked gig with venue that needs to pay them, can't remove until
# after gig is finished and payment is finalized."*
#
# `unsent_artist_payouts` above answers most of this on its own, because a
# full-service booking writes its `artist_payout`/`single` row at booking time
# in `scheduled`, while a self-pay or free-trial booking writes an audit row
# (`fee_accrued` / `free_trial`) that is not a payout at all. This function
# states the rule directly as well, so a booking whose transaction row never
# landed still holds the account in place.

_BOOKED_AHEAD = """
    SELECT DISTINCT g.id AS gig_id, g.venue_id AS venue_id
      FROM gig_slots gs
      JOIN gigs g ON g.id = gs.gig_id
     WHERE gs.artist_id = :aid
       AND gs.status = 'booked'
       AND COALESCE(g.status, '') != 'cancelled'
       AND g.date >= date('now', '-1 day')
    UNION
    SELECT DISTINCT g.id AS gig_id, g.venue_id AS venue_id
      FROM gigs g
     WHERE g.artist_id = :aid
       AND g.status = 'booked'
       AND g.date >= date('now', '-1 day')
"""


def full_service_bookings_ahead(db, artist_id: int) -> int:
    """Booked gigs, not yet done, where GIGSFILL pays this act.

    Both gig shapes are counted -- single-slot gigs carry the artist on
    `gigs.artist_id`, multi-slot ones on `gig_slots` -- and the window reaches
    one day back because a gig is charged the day after it ends; anything
    older is covered by `unsent_artist_payouts`.

    A venue that pays its artists itself (self-pay) or is on a free trial does
    not count: no money moves through GigsFill for that night, so the act does
    not need a payout account to play it. Fails CLOSED.
    """
    try:
        from backend.services.billing_mode import mode_for_gig, FULL_SERVICE
        rows = db.execute(text(_BOOKED_AHEAD), {"aid": artist_id}).mappings().all()
        return sum(
            1 for r in rows
            if mode_for_gig(db, r["gig_id"], r["venue_id"]) == FULL_SERVICE)
    except Exception as e:
        logger.warning("[MONEY IN FLIGHT] bookings for artist %s: %s -- "
                       "failing closed", artist_id, e)
        return 1
