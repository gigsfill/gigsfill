"""ACH (us_bank_account) support for venue payments.

Why this module exists: a card charge is synchronous — `PaymentIntent.create`
either succeeds or raises `CardError`, so `status='charged'` genuinely means
the money is secured. ACH is not. An ACH PaymentIntent returns `processing`
and settles over 3-5 business days, and it can still *return* afterwards
(insufficient funds, closed account, unauthorized debit).

That breaks the payout invariant. Artist payouts gate on the parent venue
charge being in `('charged','paid','transferred')`, so marking an ACH charge
`charged` while it's merely `processing` would transfer money to the artist
that GigsFill has not actually received — and an ACH return days later would
leave the platform eating the payout with no way to recover it.

**The policy is: artists are paid only after the ACH settles.** Chosen
deliberately over paying on the normal next-day schedule; it costs artists a
few days when a venue pays by bank, and costs the platform nothing.

The mechanism reuses machinery that already existed rather than adding a
scheduler. An ACH charge parks the parent in `CHARGE_PROCESSING`, which is
NOT in the payout gate's allowed set, so the child payout rows simply stay
`scheduled` and no transfer fires. When Stripe confirms settlement, the
`payment_intent.succeeded` webhook flips the parent to `charged`, and the
existing hourly stalled-transfer sweep — which already picks up `scheduled`
children whose parent has reached `charged` — pays the artists on its next
run. See `payout_scheduler.py`, the `stalled` query.

Fee note, since it drove the decision to support ACH at all: ACH is 0.8%
capped at $5, against 2.9% + 30c for cards. On a $200 gig that's ~$1.60
instead of ~$6.10.
"""

import logging

logger = logging.getLogger("gigsfill.ach")

# Parent venue_charge status while an ACH debit is in flight. Deliberately
# NOT one of ('charged','paid','transferred') — that's what holds the
# artist payout back, without needing any change to the payout gate.
CHARGE_PROCESSING = "charge_processing"

# Stripe's payment method type for US bank debits.
PM_TYPE = "us_bank_account"

# Platform setting gating the whole feature. Off unless explicitly enabled,
# because offering `us_bank_account` on a Stripe account that hasn't enabled
# ACH makes SetupIntent.create raise — which would break card setup too.
SETTING_KEY = "ach_payments_enabled"

# How long a debit takes to leave the venue's account, stated ONCE.
#
# 2026-11-21, the owner, after checking his bank statement for a $25 debit
# our own notification had told him was already charged: *"change wording so
# venue user knows its in process, funds removed from account in 2-4 days or
# whatever"*.
#
# 3-5, not 2-4: this module's own docstring, the payout-gate reasoning above
# it and `payout_scheduler`'s comments are all built on 3-5 business days,
# and a number in money-facing copy that contradicts the code's own
# assumption is worse than a vague one. One constant, so changing the figure
# is a one-line edit rather than a hunt through five files -- which is how
# this came to be written four different ways ("a few business days", "3-5",
# "~3", "5-7") in the first place.
SETTLEMENT_WINDOW = "3-5 business days"


def debit_timing_sentence(amount_text=None) -> str:
    """What a VENUE needs to know while a bank debit is in flight.

    Three facts, in the order a person asks them: it is in process, nothing
    has been taken yet, and here is when it will be. The third is what was
    missing -- the old copy said only that bank payments "take a few business
    days to clear", which answers when the ARTIST gets paid, not when the
    venue's own account is debited.
    """
    lead = ("Your %s bank payment is in process." % amount_text
            if amount_text else "Your bank payment is in process.")
    return ("%s The funds have not left your account yet \u2014 they will be "
            "withdrawn in %s." % (lead, SETTLEMENT_WINDOW))


def is_enabled(db) -> bool:
    """Whether ACH is turned on for this platform.

    Accepts either a SQLAlchemy session or a raw DBAPI connection, since
    this is read from both the request path and the scheduler. Any failure
    reads as disabled — never enable a payment rail by accident.
    """
    try:
        from sqlalchemy import text as _t
        row = db.execute(
            _t("SELECT setting_value FROM platform_settings WHERE setting_key = :k"),
            {"k": SETTING_KEY},
        ).mappings().first()
        value = row["setting_value"] if row else None
    except Exception:
        try:
            row = db.execute(
                "SELECT setting_value FROM platform_settings WHERE setting_key = ?",
                (SETTING_KEY,),
            ).fetchone()
            value = row["setting_value"] if row else None
        except Exception as e:
            logger.warning("[ACH] could not read %s, treating as disabled: %s", SETTING_KEY, e)
            return False
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def payment_method_types(db) -> list:
    """Payment method types a venue may pay with.

    Used for BOTH ends of the rail, and that is the point.

    2026-11-20: this was documented as "to offer a venue on a SetupIntent"
    and was called from exactly one place -- the SetupIntent. Every
    `PaymentIntent.create` in the codebase (five of them) passed no
    `payment_method_types` at all, and Stripe defaults that to `["card"]`.

    So setup let a venue attach a bank account and the charge then refused
    it: *"The PaymentMethod provided (us_bank_account) is not allowed for
    this PaymentIntent."* No ACH venue could ever be charged by any path,
    which is why this surfaced the first time a real one tried --
    everything downstream of the charge (the `charge_processing` hold, the
    settlement webhook, the payout gate) had been built and tested, and
    the charge itself had never been reached.

    One list for both ends is what stops that recurring. When ACH is off
    this returns `["card"]`, which is byte-identical to Stripe's default,
    so passing it explicitly changes nothing for a card-only platform.
    """
    return ["card", PM_TYPE] if is_enabled(db) else ["card"]


def classify_intent_status(pi_status):
    """Map a PaymentIntent status onto what it means for our books.

    Returns one of:
      "charged"    — funds secured, safe to pay the artist
      "processing" — ACH in flight; hold the payout until it settles
      "failed"     — did not go through
      "unknown"    — anything unrecognized; callers treat it as not-charged

    `requires_action` and `requires_payment_method` both count as failures
    here: an off-session charge that needs the customer back at the keyboard
    hasn't taken the money, and our scheduler has no way to prompt them.
    """
    status = str(pi_status or "").strip().lower()
    if status == "succeeded":
        return "charged"
    if status == "processing":
        return "processing"
    if status in ("requires_payment_method", "requires_action", "requires_confirmation",
                  "canceled", "cancelled"):
        return "failed"
    if not status:
        return "unknown"
    return "unknown"


def is_ach_intent(payment_intent) -> bool:
    """Whether a PaymentIntent (object or dict) was paid by bank debit."""
    if payment_intent is None:
        return False
    try:
        types = (payment_intent.get("payment_method_types")
                 if isinstance(payment_intent, dict)
                 else getattr(payment_intent, "payment_method_types", None)) or []
        if PM_TYPE in list(types):
            return True
    except Exception:
        pass
    # Fall back to the charge's own payment_method_details, which is what a
    # webhook payload carries once a charge exists.
    try:
        charge = (payment_intent.get("latest_charge")
                  if isinstance(payment_intent, dict)
                  else getattr(payment_intent, "latest_charge", None))
        if isinstance(charge, dict):
            details = charge.get("payment_method_details") or {}
            return PM_TYPE in details
    except Exception:
        pass
    return False


def settlement_note(gig_date=None) -> str:
    """Human wording for why a payout is waiting. Used in emails and the UI."""
    return (
        "This venue paid by bank transfer (ACH), which takes %s to clear. "
        "Your payout is scheduled and will be sent automatically as soon as "
        "it does." % SETTLEMENT_WINDOW
    )
