"""What a venue suspension actually *does*, in one place.

2026-11-18. `venues.payment_status = 'suspended'` existed since the first
payout scheduler, and until today it was almost entirely cosmetic. It hid
the venue from the public list and dropped its gigs out of the artist
calendar, and `venue-payment-guard.js` put a modal over ONE venue page --
but no endpoint anywhere checked it. A venue whose card had failed three
times could close the modal, or open any other venue page, and keep
posting gigs, blasting artists and approving bookings that GigsFill had
already proved it could not collect for.

So the suspension is enforced here, server side, on the endpoints that
create a NEW financial obligation:

    create a gig · restore a cancelled gig · edit a gig or series ·
    book a gig or slot · accept a hold offer · approve a booking ·
    start a hold · send a blast

**What is deliberately NOT blocked**, because blocking it would strand the
other side rather than protect them:

  * cancelling anything. A suspended venue that cannot cancel is a venue
    whose artists find out at the door.
  * signing or countersigning a contract on a gig that is already booked.
  * editing a gig that is already booked (`booked_edit_gig`). That gig is
    an engagement in force; a venue that cannot fix a wrong set time
    leaves the artist with the wrong set time.
  * anything on the Payments tab, the profile, or messaging -- the venue
    has to be able to fix the card and talk to the artists it owes.
  * existing bookings themselves. The owner's decision (2026-11-18) is
    **freeze, never cancel**: a signed contract stays in force and nobody
    loses a date they already agreed to over an expired card. Both sides
    are warned instead.

Exempt entirely: a venue that owes GigsFill nothing. `billing_mode.card_required`
is the single answer to that -- a demo venue and a free trial are never
blocked, and self-pay IS, because self-pay still owes monthly booking fees.
"""
import logging

from fastapi import HTTPException
from sqlalchemy import bindparam, text

logger = logging.getLogger("gigsfill.venue_suspension")

# The charge states that still owe money and can be put back in front of the
# scheduler. Mirrors the charge half of `_REFIRABLE_STATUSES` in
# routes/admin_payments.py; transfer failures are the artist side and are
# never re-queued from here.
REQUEUABLE_STATUSES = ("payment_failed", "charge_retry")


def suspension_reason(db, venue_id):
    """The reason this venue may not take on new obligations, or None.

    None means "go ahead" and covers three different cases: the venue is
    active, the venue owes GigsFill nothing (demo / free trial), or we
    could not tell. The last one is deliberate -- a lookup failure must
    not lock a paying venue out of its own calendar.
    """
    if not venue_id:
        return None
    try:
        row = db.execute(
            text("SELECT payment_status, payment_suspension_reason "
                 "FROM venues WHERE id = :v"),
            {"v": venue_id},
        ).mappings().first()
        if not row or (row["payment_status"] or "active") != "suspended":
            return None
        from backend.services.billing_mode import card_required
        if not card_required(db, venue_id):
            return None
        return row["payment_suspension_reason"] or "a payment problem"
    except Exception as err:
        logger.warning("suspension check fell open for venue %s: %s", venue_id, err)
        return None


def venue_of_gig(db, gig_id):
    """The venue that owns this gig, for the gig-scoped gates."""
    try:
        return db.execute(text("SELECT venue_id FROM gigs WHERE id = :g"),
                          {"g": gig_id}).scalar()
    except Exception:
        return None


def block_if_suspended(db, venue_id, action="do that", audience="venue"):
    """Raise when this venue is suspended for a payment problem.

    `audience` shapes the message, because the same gate guards both sides
    of a booking. A VENUE is told what is wrong and how to fix it. An
    ARTIST is told the gig is unavailable and nothing about the venue's
    billing -- whether a business is behind on a card is not the artist's
    business. The gig is already out of their calendar, so this only fires
    on a stale page or a direct POST.
    """
    reason = suspension_reason(db, venue_id)
    if not reason:
        return
    if audience == "artist":
        raise HTTPException(
            409,
            "This gig is no longer available to book — the venue has an "
            "unresolved payment issue on their account."
        )
    raise HTTPException(
        403,
        f"Your venue is suspended ({reason}), so you cannot {action} until "
        f"it is resolved. Add a working payment method in your Payments tab "
        f"and everything is restored automatically — including paying any "
        f"artist still owed."
    )


def block_gig_if_suspended(db, gig_id, action="do that", audience="venue"):
    """`block_if_suspended` for an endpoint that only has the gig id."""
    block_if_suspended(db, venue_of_gig(db, gig_id), action=action, audience=audience)


def requeue_failed_charges(db, venue_id, note):
    """Put this venue's failed charges back in front of the scheduler.

    A `payment_failed` row is TERMINAL: the hourly sweep reads
    `status IN ('scheduled','charge_retry')` only
    (payout_scheduler.py:308), so until 2026-11-18 a venue could fix its
    card, get its site back, and the artist was still never paid. There
    was a manual admin re-fire and nothing that ever said to press it.

    Same shape as `POST /api/admin/payments/{id}/refire`, and for the same
    reason: this does NOT call Stripe. The scheduler is the only thing in
    the codebase that mints a Stripe charge, so a re-queue cannot
    double-charge. `charge_attempts` is left where it is -- the scheduler
    builds its idempotency key from the attempt number, so a stale key is
    never reused, and a venue whose fresh card also fails is suspended
    again on the first attempt instead of getting three more tries.

    `transactions` has no venue_id; the venue comes from the gig, exactly
    as the sweep's own SELECT resolves it.

    Returns the ids re-queued, oldest gig first.
    """
    from backend.utils import utcnow_naive
    rows = db.execute(
        text("""SELECT t.id FROM transactions t
                  JOIN gigs g ON g.id = t.gig_id
                  WHERE g.venue_id = :v
                    AND t.status IN :statuses
                    AND t.transaction_type IN ('venue_charge', 'single')
                  ORDER BY g.date ASC, t.id ASC""")
        .bindparams(bindparam("statuses", expanding=True)),
        {"v": venue_id, "statuses": list(REQUEUABLE_STATUSES)},
    ).mappings().all()
    ids = [r["id"] for r in rows]
    if not ids:
        return []
    db.execute(
        text("""UPDATE transactions
                   SET status = 'scheduled',
                       scheduled_process_at = :now,
                       charge_failure_reason = NULL,
                       notes = COALESCE(notes || ' | ', '') || :n
                 WHERE id IN :ids""")
        .bindparams(bindparam("ids", expanding=True)),
        {"now": utcnow_naive().strftime("%Y-%m-%d %H:%M:%S"),
         "n": note, "ids": ids},
    )
    logger.info("venue %s: re-queued %d failed charge(s) — %s",
                venue_id, len(ids), note)
    return ids


def lift_suspension(db, venue_id, source, note=None):
    """Undo a suspension COMPLETELY: the flag *and* the money.

    "Completely" is the part that kept being missed. Lifting
    `payment_status` gave the venue its site back and left the artists
    unpaid, because a `payment_failed` row is terminal and the sweep never
    looks at it again. So every caller that decides a venue may trade
    again comes through here, and nothing anywhere sets
    `payment_status = 'active'` on its own.

    Lifting is idempotent and safe on an already-active venue: the UPDATE
    is guarded on `payment_status = 'suspended'`, and the re-queue is
    worth running regardless — an admin may be clearing charges for a
    venue that was never suspended at all.

    `charge_attempts` is deliberately NOT reset. A venue coming back with
    the same dead card is suspended again on the first failure instead of
    getting three more tries at it, and the scheduler builds its
    idempotency key from the attempt number, so a stale key is never
    reused. An admin who genuinely wants to give a venue a clean run says
    so explicitly through the refire endpoint.

    The artists are NOT told here. They were warned that a night might not
    be paid, and the honest moment to tell them otherwise is when the
    money actually moves — the re-queued charge has not cleared yet, and
    "all sorted" ahead of the charge is a promise this function cannot
    keep. The settlement email is the one that closes that loop.

    Returns {"lifted": bool, "requeued": [txn ids], "was_reason": str|None}.
    The caller commits.
    """
    was = db.execute(
        text("SELECT payment_status, payment_suspension_reason "
             "FROM venues WHERE id = :v"),
        {"v": venue_id},
    ).mappings().first()
    was_reason = was and was["payment_suspension_reason"] or None
    lifted = False
    if was and (was["payment_status"] or "active") == "suspended":
        db.execute(
            text("""UPDATE venues SET payment_status = 'active',
                       payment_suspended_at = NULL,
                       payment_suspension_reason = NULL
                     WHERE id = :v AND payment_status = 'suspended'"""),
            {"v": venue_id},
        )
        lifted = True
        logger.info("venue %s: suspension lifted (%s) — was: %s",
                    venue_id, source, was_reason)

    requeued = requeue_failed_charges(
        db, venue_id, note or f"Auto re-queue: {source}")
    if requeued:
        _notify_admins_of_requeue(db, venue_id, requeued, source)
    return {"lifted": lifted, "requeued": requeued, "was_reason": was_reason}


def reinstate_for_payment_method(db, venue_id, source):
    """A usable payment method arrived. Undo the suspension completely.

    The payment-method-shaped door into `lift_suspension`; both Stripe
    paths (`save_venue_payment_method` for a card, the
    `setup_intent.succeeded` webhook for ACH microdeposits) come through
    here, and the wording of the re-queue note is what shows up in the
    transaction's `notes`.
    """
    return lift_suspension(
        db, venue_id, source,
        note=f"Auto re-queue: payment method added ({source})")


def _notify_admins_of_requeue(db, venue_id, txn_ids, source):
    """Tell admin that money is moving again, and how much.

    Not an alert -- nothing is wrong. But a venue coming back from
    suspension is the moment several artists get paid at once, and an
    operator watching the charges land wants to know why.
    """
    try:
        from backend.services.notification_service import create_notification
        row = db.execute(text("SELECT venue_name FROM venues WHERE id = :v"),
                         {"v": venue_id}).mappings().first()
        vname = (row and row["venue_name"]) or f"Venue #{venue_id}"
        total = db.execute(
            text("SELECT COALESCE(SUM(COALESCE(venue_charge_cents, amount_cents)), 0) "
                 "FROM transactions WHERE id IN :ids")
            .bindparams(bindparam("ids", expanding=True)),
            {"ids": txn_ids},
        ).scalar() or 0
        admins = db.execute(text(
            "SELECT id FROM users "
            "WHERE LOWER(COALESCE(CAST(is_admin AS TEXT), 'false')) IN ('true','1')"
        )).mappings().all()
        for au in admins:
            create_notification(
                db, user_id=au["id"],
                notification_type="admin_venue_reinstated",
                title=f"✅ {vname} is paying again",
                message=(
                    f"{vname} added a payment method ({source}). "
                    f"{len(txn_ids)} failed charge(s) totalling "
                    f"${total/100:,.2f} were re-queued, so the next hourly "
                    f"sweep collects them and the artists who were waiting "
                    f"get paid."),
                venue_id=venue_id,
                entity_type="admin"
            )
    except Exception as err:
        logger.warning("re-queue admin notice skipped for venue %s: %s", venue_id, err)
