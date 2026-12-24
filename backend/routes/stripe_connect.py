"""
Stripe Connect Express - Payment System
Handles:
  - Venue: Save card via SetupIntent, charge at booking
  - Artist: Stripe Connect Express onboarding, receive payouts
  - Platform: Charge venue → hold funds → auto-payout to artist next day 5pm
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text, bindparam
from backend.services import notification_service as _nsvc_sc
from backend.services.venue_clock import VenueClock as _VenueClock
from backend.db import get_db
from backend.routes.auth import get_current_user
from datetime import datetime, timedelta
from backend.utils import utcnow_naive
import os
import logging
from backend.services.email_dispatch import format_email_date
def _needs_pw():
    """Does the live transport need an SMTP password? See
    email_service.transport_needs_password -- False whenever the
    Zoho Mail HTTPS API is configured, which is production."""
    try:
        from backend.email_service import transport_needs_password
        return transport_needs_password()
    except Exception:
        return True

logger = logging.getLogger("gigsfill.stripe")


def _resolve_site_url(db):
    """Public base URL for Stripe redirect targets.

    2026-09-29: extracted. A May 2026 audit fixed one AccountLink to read
    `site_url` from platform_settings but left the onboarding-redirect
    endpoint hardcoded to https://gigsfill.com. Both call sites now share
    this, so they can't drift apart again — a domain change or staging deploy
    would otherwise have sent artists to production mid-onboarding, silently
    and only for one of the two paths.

    Localhost is rejected on purpose: Stripe must be able to reach the URL,
    and a dev value leaking into a live AccountLink would dead-end the artist.
    """
    url = (
        db.execute(text("SELECT setting_value FROM platform_settings WHERE setting_key='site_url'")).scalar()
        or db.execute(text("SELECT setting_value FROM platform_settings WHERE setting_key='base_url'")).scalar()
        or "https://gigsfill.com"
    )
    url = url.rstrip("/") if url else "https://gigsfill.com"
    if "127.0.0.1" in url or "localhost" in url:
        url = "https://gigsfill.com"
    return url


# ── webhook event contract ───────────────────────────────────────────
# Every event the handler below implements. This must match what the Stripe
# endpoint is actually subscribed to, and nothing enforces that automatically:
# Stripe only delivers what you subscribe to, so a handler for an
# unsubscribed event is dead code that looks alive.
#
# 2026-09-29: found the live endpoint subscribed to only 4 of 9. ACH
# settlement (`payment_intent.succeeded`) was among the missing, so a
# bank-funded gig would have parked in `charge_processing` forever and never
# paid the artist. `charge.refunded`, `transfer.reversed` and
# `charge.dispute.closed` had been handled-but-unsubscribed for months, so
# refunds and dispute outcomes issued from the Stripe Dashboard never synced.
#
# Adding a new `elif event_type == "..."` branch means adding it here AND
# subscribing in Stripe. `GET /api/admin/payments/webhook-health` compares
# this list against the live subscription so the drift is visible.
STRIPE_WEBHOOK_EVENTS = [
    "account.updated",
    "charge.dispute.closed",
    "charge.dispute.created",
    "charge.refunded",
    "payment_intent.payment_failed",
    "payment_intent.succeeded",
    "setup_intent.succeeded",
    "transfer.created",
    "transfer.reversed",
]

from backend.services import statement_descriptor
from backend.services import ach

from backend.services import gig_pay as _gp

router = APIRouter()


# ── statement descriptors ────────────────────────────────────────────
# 2026-09-29. Venues saw a bare "GigsFill.com" on every card line with no
# way to tell which gig it was for. These put the gig date (and, for gig
# payments, the artist) on the statement instead.
#
# Only the venue side is controllable: `Transfer` has no
# `statement_descriptor` field, so artist payouts can't carry this. See
# backend/services/statement_descriptor.py for why.

def _descriptor_kwargs(suffix):
    """Wrap a suffix as PaymentIntent kwargs, or {} to leave it unset.

    Omitting the parameter entirely makes Stripe fall back to the account
    default, which is always better than sending something it rejects.
    """
    return {"statement_descriptor_suffix": suffix} if suffix else {}


def _fee_descriptor_kwargs(db, gig_id):
    """Descriptor for a platform/cancellation fee: date only, no artist.

    Best-effort — a failed lookup leaves the descriptor unset rather than
    breaking the charge.
    """
    try:
        row = db.execute(
            text("SELECT date FROM gigs WHERE id = :gid"), {"gid": gig_id}
        ).mappings().first()
        return _descriptor_kwargs(
            statement_descriptor.for_platform_fee(row["date"] if row else None)
        )
    except Exception:
        return {}



def get_stripe():
    """Get configured stripe module"""
    import stripe
    return stripe


def get_stripe_keys(db):
    """Load Stripe keys from platform_settings.
    Test Mode removed (Jul 1 2026): `payments_enabled` is no longer read;
    callers should treat this dict as if payments are always live. The
    `payments_enabled` key is retained as `True` for any legacy consumer
    that still branches on it — those branches now always take the live
    path."""
    rows = db.execute(
        text("SELECT setting_key, setting_value FROM platform_settings WHERE setting_key LIKE 'admin_stripe%' OR setting_key IN ('platform_fee_percent', 'platform_min_fee', 'platform_max_fee', 'platform_fee_split', 'platform_fee_venue_percent', 'platform_fee_artist_percent')")
    ).fetchall()
    keys = {r[0]: r[1] for r in rows}
    return {
        'secret_key': keys.get('admin_stripe_secret_key', ''),
        'publishable_key': keys.get('admin_stripe_publishable_key', ''),
        'webhook_secret': keys.get('admin_stripe_webhook_secret', ''),
        'platform_fee_percent': float(keys.get('platform_fee_percent', '10')),
        'platform_min_fee': float(keys.get('platform_min_fee', '20')),
        'platform_max_fee': float(keys.get('platform_max_fee', '0')),
        'platform_fee_split': keys.get('platform_fee_split', 'split'),
        # The SELECT above reads both per-side percentages but this dict used
        # to drop them, so `platform_fees.resolve_percents()` fell through to
        # the legacy percent+split path and reported 2.5%/2.5% on a platform
        # configured 5%/0% — /api/stripe/config told artists they pay a fee
        # they do not pay. Pass them through.
        'platform_fee_venue_percent': keys.get('platform_fee_venue_percent'),
        'platform_fee_artist_percent': keys.get('platform_fee_artist_percent'),
        'payments_enabled': True,
    }


def init_stripe(db):
    """Initialize stripe with platform secret key"""
    stripe = get_stripe()
    keys = get_stripe_keys(db)
    if not keys['secret_key']:
        raise HTTPException(500, "Stripe is not configured. Please add your Stripe API keys in Admin Settings.")
    stripe.api_key = keys['secret_key']
    return stripe, keys


# =====================================================
# VENUE: Card Management (Stripe Customer + SetupIntent)
# =====================================================

@router.get("/api/stripe/config")
def get_stripe_config(db=Depends(get_db)):
    """Return publishable key and platform fee for frontend"""
    keys = get_stripe_keys(db)
    from backend.services import platform_fees
    venue_fee_pct, artist_fee_pct = platform_fees.resolve_percents(keys)
    return {
        "publishable_key": keys['publishable_key'],
        "platform_fee_percent": venue_fee_pct,
        "artist_fee_percent": artist_fee_pct,
    }


@router.post("/api/stripe/venue/{venue_id}/setup-intent")
def create_venue_setup_intent(venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Create a SetupIntent for venue to save a card"""
    stripe, keys = init_stripe(db)
    
    # Verify venue ownership
    venue = db.execute(
        text("SELECT id, venue_name, user_id FROM venues WHERE id = :vid"),
        {"vid": venue_id}
    ).mappings().first()
    if not venue or venue["user_id"] != user.id:
        raise HTTPException(403, "Not your venue")
    
    # Get or create Stripe customer
    settings = db.execute(
        text("SELECT stripe_customer_id FROM entity_payment_settings WHERE entity_type = 'venue' AND entity_id = :vid"),
        {"vid": venue_id}
    ).mappings().first()
    
    customer_id = settings["stripe_customer_id"] if settings and settings.get("stripe_customer_id") else None
    
    if not customer_id:
        # Create Stripe Customer.
        # Audit fix (May 2026 part 8): idempotency key prevents orphan Customer
        # creation on concurrent setup-payment-method clicks.
        customer = stripe.Customer.create(
            name=venue["venue_name"],
            metadata={"venue_id": str(venue_id), "platform": "gigsfill"},
            idempotency_key=f"venue_customer_create_{venue_id}",
        )
        customer_id = customer.id
        
        # Upsert entity_payment_settings
        db.execute(
            text("""
                INSERT INTO entity_payment_settings (entity_type, entity_id, stripe_customer_id, created_at, updated_at)
                VALUES ('venue', :vid, :cid, :now, :now)
                ON CONFLICT(entity_type, entity_id) DO UPDATE SET stripe_customer_id = :cid, updated_at = :now
            """),
            {"vid": venue_id, "cid": customer_id, "now": utcnow_naive()}
        )
        db.commit()
    
    # 2026-09-29 (ACH): offer bank debit alongside card when the platform
    # has it enabled. Gated, because naming `us_bank_account` on a Stripe
    # account that hasn't enabled ACH makes SetupIntent.create raise — which
    # would take card setup down with it. Falls back to card-only on any
    # error for the same reason.
    pm_types = ach.payment_method_types(db)
    try:
        setup_intent = stripe.SetupIntent.create(
            customer=customer_id,
            payment_method_types=pm_types,
            metadata={"venue_id": str(venue_id)},
        )
    except Exception as e:
        if pm_types == ["card"]:
            raise
        logger.warning(
            f"SetupIntent with {pm_types} failed for venue {venue_id} "
            f"({e}) — retrying card-only. Check that ACH is enabled on the "
            f"Stripe account before turning on {ach.SETTING_KEY}."
        )
        pm_types = ["card"]
        setup_intent = stripe.SetupIntent.create(
            customer=customer_id,
            payment_method_types=pm_types,
            metadata={"venue_id": str(venue_id)},
        )

    # Stripe requires a billing name + email for us_bank_account. Resolved
    # here rather than in the browser: 2026-09-29, the frontend read them
    # from /api/venues/{id}, but `venues` has **no email column at all** —
    # a venue's contact email lives on the owning user (and entity_users
    # for multi-user accounts). So the client-side lookup always came back
    # empty and every venue hit the "add a name and email" guard.
    billing_name, billing_email = "", ""
    try:
        vrow = db.execute(
            text("SELECT venue_name FROM venues WHERE id = :vid"), {"vid": venue_id}
        ).mappings().first()
        billing_name = ((vrow or {}).get("venue_name") or "").strip()
        from backend.utils import get_all_entity_users
        for u in (get_all_entity_users(db, "venue", venue_id) or []):
            if u.get("email"):
                billing_email = u["email"].strip()
                break
    except Exception as e:
        logger.warning(f"Venue {venue_id}: could not resolve ACH billing identity: {e}")

    return {
        "client_secret": setup_intent.client_secret,
        "customer_id": customer_id,
        # Lets the frontend show/hide the bank-account option without
        # needing its own view of the platform setting.
        "payment_method_types": pm_types,
        "ach_enabled": ach.PM_TYPE in pm_types,
        "billing_name": billing_name,
        "billing_email": billing_email,
    }


@router.post("/api/stripe/venue/{venue_id}/save-payment-method")
def save_venue_payment_method(venue_id: int, data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    """Save the payment method after SetupIntent completes"""
    stripe, keys = init_stripe(db)
    payment_method_id = data.get("payment_method_id")
    
    if not payment_method_id:
        raise HTTPException(400, "payment_method_id required")
    
    # Verify venue ownership
    venue = db.execute(
        text("SELECT user_id FROM venues WHERE id = :vid"),
        {"vid": venue_id}
    ).mappings().first()
    if not venue or venue["user_id"] != user.id:
        raise HTTPException(403, "Not your venue")
    
    # Get customer ID
    settings = db.execute(
        text("SELECT stripe_customer_id FROM entity_payment_settings WHERE entity_type = 'venue' AND entity_id = :vid"),
        {"vid": venue_id}
    ).mappings().first()
    
    if not settings or not settings.get("stripe_customer_id"):
        raise HTTPException(400, "No Stripe customer found. Please try again.")
    
    # Set as default payment method on customer
    stripe.Customer.modify(
        settings["stripe_customer_id"],
        invoice_settings={"default_payment_method": payment_method_id}
    )
    
    # Save in our DB
    db.execute(
        text("""
            UPDATE entity_payment_settings 
            SET stripe_payment_method_id = :pmid, default_payment_method = 'stripe', updated_at = :now
            WHERE entity_type = 'venue' AND entity_id = :vid
        """),
        {"pmid": payment_method_id, "vid": venue_id, "now": utcnow_naive()}
    )
    
    # Reactivate the venue AND collect what it still owes.
    #
    # 2026-11-18: this lifted `payment_status` and stopped there. A
    # `payment_failed` transaction is terminal -- the hourly sweep reads
    # `('scheduled','charge_retry')` only -- so a venue could fail three
    # charges, get suspended, add a working card, get its whole site back,
    # and the artist who played was still never paid. Nobody was told to
    # press the manual admin re-fire, because nobody was told at all.
    from backend.services.venue_suspension import reinstate_for_payment_method
    _re = reinstate_for_payment_method(db, venue_id, "card saved")

    db.commit()

    return {"ok": True, "reactivated": True,
            "suspension_lifted": _re["lifted"],
            "charges_requeued": len(_re["requeued"])}


@router.post("/api/stripe/venue/{venue_id}/ach-pending-verification")
def record_ach_pending_verification(venue_id: int, data: dict,
                                    user=Depends(get_current_user), db=Depends(get_db)):
    """Park a bank account that still needs microdeposit confirmation.

    2026-09-29. When Financial Connections can't verify a bank instantly,
    Stripe falls back to microdeposits and the SetupIntent sits in
    `requires_action` until the venue confirms. Note there are **two
    variants**, given by `next_action.verify_with_microdeposits.microdeposit_type`:
    `amounts` (two deposits whose values they enter) or `descriptor_code`
    (one $0.01 deposit carrying a 6-character code in the statement
    description). Our copy therefore never states a count or what to type —
    Stripe's hosted page is authoritative, and guessing wrong sends the
    venue hunting for the wrong thing on their statement.

    A payment method exists at that point but **cannot be charged**, so it
    must NOT go into `stripe_payment_method_id` — doing that would make the
    venue look ready to book while every charge failed. We hold the
    SetupIntent here instead, and `setup_intent.succeeded` promotes it once
    the venue confirms. Stripe hosts the confirmation page, so we keep its
    URL rather than building our own amount-entry form.
    """
    setup_intent_id = (data or {}).get("setup_intent_id")
    if not setup_intent_id:
        raise HTTPException(400, "setup_intent_id required")

    # check_venue_access is (db, venue_id, user_id) and RAISES 403 — it does
    # not return a bool. These three ACH endpoints had it as
    # `if not check_venue_access(db, user, venue_id)`: wrong argument order,
    # wrong usage, and the name was never imported into this module at all, so
    # every one of them raised NameError on the first line. ACH venue setup
    # could never have worked.
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)

    stripe_mod, _keys = init_stripe(db)
    try:
        si = stripe_mod.SetupIntent.retrieve(setup_intent_id, expand=["payment_method"])
    except Exception as e:
        raise HTTPException(400, f"Could not read that setup: {str(e)[:160]}")

    # Trust Stripe's copy, never the client's claim about its own state.
    if si.get("status") != "requires_action":
        raise HTTPException(400, "That bank setup is not awaiting verification.")

    next_action = si.get("next_action") or {}
    if (next_action.get("type") or "") != "verify_with_microdeposits":
        raise HTTPException(400, "That bank setup is not awaiting microdeposits.")

    hosted_url = (next_action.get("verify_with_microdeposits") or {}).get(
        "hosted_verification_url") or ""

    last4 = ""
    pm = si.get("payment_method")
    if isinstance(pm, dict):
        last4 = ((pm.get("us_bank_account") or {}).get("last4") or "")

    # Which of the two flows Stripe picked. The form has to ask for the right
    # thing — two dollar amounts, or a 6-character descriptor code — and
    # guessing wrong means the venue cannot complete setup.
    md_type = (next_action.get("verify_with_microdeposits") or {}).get(
        "microdeposit_type") or ""

    db.execute(
        text("""
            UPDATE entity_payment_settings
            SET ach_pending_setup_intent_id = :sid,
                ach_pending_verification_url = :url,
                ach_pending_bank_last4 = :last4,
                ach_pending_microdeposit_type = :mdt,
                updated_at = :now
            WHERE entity_type = 'venue' AND entity_id = :vid
        """),
        {"sid": setup_intent_id, "url": hosted_url, "last4": last4,
         "mdt": md_type, "vid": venue_id, "now": utcnow_naive()},
    )
    db.commit()
    logger.info(f"Venue {venue_id}: ACH awaiting microdeposit verification ({setup_intent_id})")
    return {"status": "pending_verification",
            "verification_url": hosted_url,
            "bank_last4": last4}


@router.get("/api/stripe/venue/{venue_id}/ach-pending-verification")
def get_ach_pending_verification(venue_id: int,
                                 user=Depends(get_current_user), db=Depends(get_db)):
    """Whether this venue has a bank account still awaiting microdeposits."""
    # check_venue_access is (db, venue_id, user_id) and RAISES 403 — it does
    # not return a bool. These three ACH endpoints had it as
    # `if not check_venue_access(db, user, venue_id)`: wrong argument order,
    # wrong usage, and the name was never imported into this module at all, so
    # every one of them raised NameError on the first line. ACH venue setup
    # could never have worked.
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)
    row = db.execute(
        text("""SELECT ach_pending_setup_intent_id, ach_pending_verification_url,
                       ach_pending_bank_last4, ach_pending_microdeposit_type
                FROM entity_payment_settings
                WHERE entity_type = 'venue' AND entity_id = :vid"""),
        {"vid": venue_id},
    ).mappings().first()
    if not row or not row.get("ach_pending_setup_intent_id"):
        return {"pending": False}
    return {
        "pending": True,
        "verification_url": row.get("ach_pending_verification_url") or "",
        "bank_last4": row.get("ach_pending_bank_last4") or "",
        # "amounts" | "descriptor_code" | "" when an older row predates this.
        "microdeposit_type": row.get("ach_pending_microdeposit_type") or "",
    }


@router.post("/api/stripe/venue/{venue_id}/ach-verify")
def verify_ach_microdeposits(venue_id: int, data: dict,
                             user=Depends(get_current_user), db=Depends(get_db)):
    """Submit the microdeposit verification and finish bank setup.

    This was the missing step. A venue could start ACH setup and get parked in
    `requires_action`, but nothing in the app could complete it — the only way
    through was Stripe's hosted page, which we stored a link to and never
    showed. A venue that picked bank payment simply could not pay.

    Accepts either variant:
      amounts         — two deposit values in CENTS, e.g. [32, 45]
      descriptor_code — the 6-character code on a single $0.01 deposit

    On success the SetupIntent moves to `succeeded` and the existing
    `setup_intent.succeeded` webhook promotes the bank account to the venue's
    payment method, so there is deliberately no duplicate of that logic here.
    """
    # check_venue_access is (db, venue_id, user_id) and RAISES 403 — it does
    # not return a bool. These three ACH endpoints had it as
    # `if not check_venue_access(db, user, venue_id)`: wrong argument order,
    # wrong usage, and the name was never imported into this module at all, so
    # every one of them raised NameError on the first line. ACH venue setup
    # could never have worked.
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)

    row = db.execute(
        text("""SELECT ach_pending_setup_intent_id, ach_pending_microdeposit_type
                FROM entity_payment_settings
                WHERE entity_type = 'venue' AND entity_id = :vid"""),
        {"vid": venue_id},
    ).mappings().first()
    sid = row and row.get("ach_pending_setup_intent_id")
    if not sid:
        raise HTTPException(400, "No bank account is awaiting verification.")

    amounts = data.get("amounts")
    code = (data.get("descriptor_code") or "").strip()

    kwargs = {}
    if amounts is not None:
        if not isinstance(amounts, list) or len(amounts) != 2:
            raise HTTPException(400, "Enter both deposit amounts.")
        try:
            # Cents. A venue typing "0.32" means 32 cents; accept both rather
            # than failing on a reasonable reading of the form.
            vals = []
            for a in amounts:
                n = float(a)
                vals.append(int(round(n * 100)) if n < 1 else int(round(n)))
        except (TypeError, ValueError):
            raise HTTPException(400, "Amounts must be numbers.")
        if any(v <= 0 or v > 99 for v in vals):
            raise HTTPException(400, "Each amount should be between 1 and 99 cents.")
        kwargs["amounts"] = vals
    elif code:
        kwargs["descriptor_code"] = code
    else:
        raise HTTPException(400, "Enter the deposit amounts or the descriptor code.")

    # The module has no top-level `import stripe`; init_stripe() is how every
    # other endpoint here gets a client with the API key already set, and it
    # raises a clear 500 when Stripe is not configured rather than failing
    # obscurely inside the call below.
    stripe, _keys = init_stripe(db)
    try:
        si = stripe.SetupIntent.verify_microdeposits(sid, **kwargs)
    except stripe.error.CardError as e:
        raise HTTPException(400, str(getattr(e, "user_message", None) or e)[:200])
    except stripe.error.InvalidRequestError as e:
        # Stripe returns this for a wrong code or wrong amounts, and the
        # message is the only thing that tells the venue how many tries remain.
        raise HTTPException(400, str(getattr(e, "user_message", None) or e)[:200])
    except Exception as e:
        logger.exception("ACH verify failed for venue %s", venue_id)
        raise HTTPException(400, f"Could not verify that: {str(e)[:160]}")

    status = (si.get("status") if isinstance(si, dict) else getattr(si, "status", "")) or ""
    if status != "succeeded":
        # Still pending is not an error the venue caused; say what it is.
        return {"ok": False, "status": status,
                "message": "Stripe is still processing that. Try again shortly."}

    # Clear the parked state. The webhook attaches the payment method; if it
    # has not arrived yet the venue's card panel simply refreshes a moment
    # later, which is better than writing the same row from two places.
    db.execute(
        text("""UPDATE entity_payment_settings
                SET ach_pending_setup_intent_id = NULL,
                    ach_pending_verification_url = NULL,
                    ach_pending_microdeposit_type = NULL,
                    updated_at = :now
                WHERE entity_type = 'venue' AND entity_id = :vid"""),
        {"vid": venue_id, "now": utcnow_naive()},
    )
    db.commit()
    logger.info("Venue %s: ACH microdeposits verified (%s)", venue_id, sid)
    return {"ok": True, "status": "succeeded"}


@router.get("/api/stripe/venue/{venue_id}/payment-method")
def get_venue_payment_method(venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Get venue's saved card info.

    2026-11-18 audit. This had NO access check: `venue_id` came off the path
    and the only requirement was a session, so any logged-in account could
    read any venue's card brand, last four, expiry and `pm_` id -- the same
    hole that `connect-status` had on the artist side. `check_venue_access`
    covers the owner and every `entity_users` row, which is who the Payments
    tab is for.

    `init_stripe` moved below the early return for the same reason it did on
    the artist side: a venue with no payment method on file needs no Stripe
    call to be told so, and on an install whose keys are not entered yet
    (a fresh deploy) the eager call turned the Payments tab into a 500.
    """
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)

    settings = db.execute(
        text("SELECT stripe_customer_id, stripe_payment_method_id FROM entity_payment_settings WHERE entity_type = 'venue' AND entity_id = :vid"),
        {"vid": venue_id}
    ).mappings().first()
    
    if not settings or not settings.get("stripe_payment_method_id"):
        return {"has_card": False}

    stripe, keys = init_stripe(db)
    try:
        pm = stripe.PaymentMethod.retrieve(settings["stripe_payment_method_id"])
    except Exception as e:
        logger.warning(f"Venue {venue_id}: could not retrieve payment method: {e}")
        return {"has_card": False}

    # 2026-09-29: this used to read pm.card.* unconditionally. For a
    # us_bank_account, `pm.card` is None, so it raised AttributeError into a
    # bare `except` and returned has_card=False — a venue who had just
    # successfully linked a bank saw the "add a payment method" form as if
    # nothing had happened, while the charge path used the bank quite happily.
    pm_type = getattr(pm, "type", "") or ""

    if pm_type == "us_bank_account":
        bank = getattr(pm, "us_bank_account", None)
        return {
            "has_card": True,          # kept: older cached JS keys off this
            "type": "us_bank_account",
            "bank_name": getattr(bank, "bank_name", "") or "Bank account",
            "account_type": getattr(bank, "account_type", "") or "",
            "last4": getattr(bank, "last4", "") or "",
            "payment_method_id": pm.id,
        }

    if pm_type == "card" and getattr(pm, "card", None):
        return {
            "has_card": True,
            "type": "card",
            "brand": pm.card.brand,
            "last4": pm.card.last4,
            "exp_month": pm.card.exp_month,
            "exp_year": pm.card.exp_year,
            "payment_method_id": pm.id,
        }

    # A type we don't render yet. Say it exists rather than pretending the
    # venue has nothing on file — the charge path can still use it.
    logger.warning(f"Venue {venue_id}: unrendered payment method type {pm_type!r}")
    return {"has_card": True, "type": pm_type or "unknown",
            "last4": "", "payment_method_id": pm.id}


@router.delete("/api/stripe/venue/{venue_id}/payment-method")
def remove_venue_payment_method(venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Remove venue's saved card — triggers suspension if booked gigs exist"""
    stripe, keys = init_stripe(db)
    
    venue = db.execute(
        text("SELECT user_id, venue_name FROM venues WHERE id = :vid"),
        {"vid": venue_id}
    ).mappings().first()
    if not venue:
        raise HTTPException(404, "Venue not found")
    # Audit fix (Jul 2026): use check_venue_access so entity_users
    # co-managers can rotate the card too — previously owner-only,
    # forcing every card update to escalate. Matches the pattern used
    # for artist Connect onboarding at stripe_connect.py:310.
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)
    
    settings = db.execute(
        text("SELECT stripe_payment_method_id FROM entity_payment_settings WHERE entity_type = 'venue' AND entity_id = :vid"),
        {"vid": venue_id}
    ).mappings().first()
    
    if settings and settings.get("stripe_payment_method_id"):
        try:
            stripe.PaymentMethod.detach(settings["stripe_payment_method_id"])
        except Exception:
            pass
    
    db.execute(
        text("UPDATE entity_payment_settings SET stripe_payment_method_id = NULL, updated_at = :now WHERE entity_type = 'venue' AND entity_id = :vid"),
        {"vid": venue_id, "now": utcnow_naive()}
    )
    
    # This venue's today, bound rather than asked of SQL (2026-11-30).
    # `DATE('now', 'localtime')` is UTC on this droplet -- 5-8 hours AHEAD
    # of every US venue -- so from about 4pm Pacific the date has already
    # rolled over and `g.date >= DATE('now')` DROPS the night dated
    # tonight local. Under-inclusive, which is the expensive direction:
    # a venue with a gig TONIGHT removed its card and was not suspended,
    # because the only booking that mattered had already fallen out of
    # the count. One venue per call, so there is a single date to bind.
    _vtoday = _VenueClock(db=db).today(int(venue_id)).isoformat()

    # Check for future booked gigs — if any exist, suspend the venue
    booked_count = db.execute(
        text("""
            SELECT COUNT(*) as cnt FROM gigs g
            WHERE g.venue_id = :vid AND g.status = 'booked' AND g.date >= :today
        """),
        {"vid": venue_id, "today": _vtoday}
    ).mappings().first()
    
    booked_slot_count = db.execute(
        text("""
            SELECT COUNT(*) as cnt FROM gig_slots gs
            JOIN gigs g ON gs.gig_id = g.id
            WHERE g.venue_id = :vid AND gs.status = 'booked' AND g.date >= :today
        """),
        {"vid": venue_id, "today": _vtoday}
    ).mappings().first()
    
    total_booked = (booked_count["cnt"] if booked_count else 0) + (booked_slot_count["cnt"] if booked_slot_count else 0)
    
    if total_booked > 0:
        # Suspend the venue
        db.execute(
            text("""UPDATE venues SET payment_status = 'suspended', 
                    payment_suspended_at = :now, 
                    payment_suspension_reason = 'Payment card removed with booked gigs'
                    WHERE id = :vid"""),
            {"vid": venue_id, "now": utcnow_naive()}
        )
        
        # Notify all artists with booked gigs at this venue
        _notify_artists_payment_issue(db, venue_id, venue["venue_name"])
    else:
        # No booked gigs — just suspend (no public gigs shown without card)
        db.execute(
            text("""UPDATE venues SET payment_status = 'suspended', 
                    payment_suspended_at = :now, 
                    payment_suspension_reason = 'Payment card removed'
                    WHERE id = :vid"""),
            {"vid": venue_id, "now": utcnow_naive()}
        )
    
    db.commit()
    return {"ok": True, "suspended": True, "booked_gigs_affected": total_booked}


# =====================================================
# ARTIST: Stripe Connect Express Onboarding
# =====================================================

# ── one payout account, several bands ────────────────────────────────────────
#
# 2026-11-17, the owner: *"user has multiple artists, when setting up band 2,
# let's give them the option to use the payment info from payment band 1 that
# they can use."*
#
# Legitimate with Stripe, and worth being clear why: a connected account is
# the RECIPIENT of the money, not the seller. One person playing in two bands
# is one recipient -- same legal name, same SSN, same bank -- so asking them
# to hand Stripe the same details twice collects nothing new. It also halves
# the thing artists actually balk at (see the Changelog entry on bank-detail
# reluctance) and avoids a second account quietly accruing Stripe's monthly
# per-account cost.
#
# The guardrails are the whole of the design, because this decides where money
# lands:
#
#   * **Only the owner.** `check_artist_payout_owner`, not
#     `check_artist_access`: see that helper for the reasoning. It covers the
#     cross-owner case too, since the caller must own the target act outright.
#   * **Same owning user on both artists.** Kept alongside the owner gate, not
#     replaced by it: the source act is named in the request body and is never
#     access-checked on its own, so this is the only thing standing between a
#     typo (or a probe) and another person's account.
#   * **The source must be finished.** Copying a half-onboarded account would
#     just move the unfinished state, and `stripe_connect_onboarding_complete`
#     is what the booking gate and the payout sweep read.
#   * **No money may be in flight.** 2026-11-17, second pass: the payout sweep
#     resolves the destination LATE (`backend/payout_scheduler.py` reads the
#     column when it runs), so moving the pointer while a payout is owed sends
#     already-earned money somewhere else, and clearing it leaves the sweep
#     with no destination. `services/money_in_flight.py` answers this and
#     fails closed.
#
# **Switching an act that already has an account** (2026-11-17, second pass)
# is allowed when nothing is in flight, and takes an explicit `switch: true`
# so it cannot happen through the plain link call. The first pass refused it
# outright, which read as the feature being broken: every multi-act user who
# set up each band separately -- which is all of them, before today -- saw no
# offer at all. The old `acct_...` is kept in
# `previous_stripe_connect_account_id` rather than forgotten, because it still
# exists on Stripe and may still hold a balance.
#
# What it does NOT do: anything on Stripe's side. No API call, no second
# account, nothing to undo there -- it is one column on one row.


def _artist_owner(db, artist_id: int):
    """The user who owns this artist, or None."""
    return db.execute(
        text("SELECT user_id FROM artists WHERE id = :aid"), {"aid": artist_id}
    ).scalar()


def _payout_settings(db, artist_id: int):
    """This act's payout row, or None."""
    return db.execute(
        text("""SELECT stripe_connect_account_id AS acct,
                       COALESCE(stripe_connect_onboarding_complete, 0) AS done
                  FROM entity_payment_settings
                 WHERE entity_type = 'artist' AND entity_id = :aid"""),
        {"aid": artist_id}
    ).mappings().first()


@router.get("/api/artists/{artist_id}/payout-account/reusable")
def reusable_payout_accounts(artist_id: int, user=Depends(get_current_user),
                             db=Depends(get_db)):
    """The caller's OTHER artists whose payout account this one could use.

    Readable by any co-manager -- it says nothing about a bank -- but
    `can_manage` tells the page whether this person may act on it, so a
    non-owner is told why instead of being handed a button that 403s.

    An empty list is the normal answer for a user with one act, and the UI
    then shows nothing at all.
    """
    from backend.utils import check_artist_access, is_artist_owner
    from backend.services.money_in_flight import unsent_artist_payouts
    check_artist_access(db, artist_id, user.id)
    owner = _artist_owner(db, artist_id)

    mine = db.execute(
        text("""SELECT a.id, a.name, eps.stripe_connect_account_id AS acct
                  FROM artists a
                  JOIN entity_payment_settings eps
                    ON eps.entity_type = 'artist' AND eps.entity_id = a.id
                 WHERE a.id != :aid
                   AND a.deleted_at IS NULL
                   AND a.user_id = :owner
                   AND eps.stripe_connect_account_id IS NOT NULL
                   AND TRIM(eps.stripe_connect_account_id) != ''
                   AND COALESCE(eps.stripe_connect_onboarding_complete, 0) = 1
                 ORDER BY a.name"""),
        {"aid": artist_id, "owner": owner}
    ).mappings().all()

    current = _payout_settings(db, artist_id)
    has_own = bool(current and current["acct"])
    # Already pointed at one of the accounts on the list: there is nothing to
    # offer, and saying "switch" would be nonsense.
    already_shared = bool(has_own and any(
        r["acct"] == current["acct"] for r in mine))
    can_manage = is_artist_owner(db, artist_id, user.id)
    in_flight = unsent_artist_payouts(db, artist_id) if has_own else 0

    options = [
        # The account id is NOT returned. The name is what the person picks
        # by, and an `acct_...` on screen is a credential-shaped string with
        # no use to them.
        {"artist_id": r["id"], "artist_name": r["name"],
         "shared_with_count": _shared_count(db, r["acct"]),
         "is_current": bool(has_own and r["acct"] == current["acct"])}
        for r in mine
    ]
    switchable = [o for o in options if not o["is_current"]]

    # Said on the page before Remove is clicked rather than after it fails.
    # It is about REMOVAL, not about switching: since 2026-11-17 the page
    # offers no switch control at all -- an act with an account shows Stripe
    # Dashboard and Remove, and changing accounts is Remove, then choose. So
    # this does not depend on there being anything to switch to.
    blocked_reason = None
    if has_own and can_manage and in_flight:
        blocked_reason = (
            "A payment on its way means this payout account can't be removed "
            "just yet. Once it has landed, Remove is available again.")

    return {
        "can_manage": can_manage,
        "has_own_account": has_own,
        "already_shared": already_shared,
        # First setup: no account of its own yet.
        "can_reuse": (not has_own) and bool(options) and can_manage,
        # Whether a direct switch WOULD be allowed. No page offers one since
        # 2026-11-17 (changing accounts is Remove, then choose), so this is
        # for API callers and for the tests that pin the `switch: true` path
        # on `/reuse` -- which stays, because that path is the guard that
        # stops a repoint happening by accident, not a feature of its own.
        "can_switch": (has_own and not already_shared and bool(switchable)
                       and can_manage and not in_flight),
        "blocked_reason": blocked_reason,
        "options": switchable,
    }


def _shared_count(db, acct_id):
    """How many of this user's artists already pay into that account."""
    try:
        return int(db.execute(
            text("""SELECT COUNT(*) FROM entity_payment_settings
                     WHERE entity_type = 'artist'
                       AND stripe_connect_account_id = :a"""),
            {"a": acct_id}).scalar() or 0)
    except Exception:
        return 1


@router.post("/api/artists/{artist_id}/payout-account/reuse")
def reuse_payout_account(artist_id: int, data: dict,
                         user=Depends(get_current_user), db=Depends(get_db)):
    """Point this artist's payouts at another of the owner's artists' account.

    `switch: true` in the body is required to move an act that already has an
    account of its own -- see the design note above.
    """
    from backend.utils import check_artist_payout_owner
    from backend.services.money_in_flight import unsent_artist_payouts
    check_artist_payout_owner(db, artist_id, user.id)

    try:
        source_id = int((data or {}).get("source_artist_id") or 0)
    except (TypeError, ValueError):
        source_id = 0
    if not source_id or source_id == artist_id:
        raise HTTPException(400, "Pick which band's payout account to use.")
    switch = bool((data or {}).get("switch"))

    owner = _artist_owner(db, artist_id)
    src_owner = _artist_owner(db, source_id)
    # The source act is named in the body and never access-checked on its own
    # -- see the design note above this endpoint.
    if not owner or owner != src_owner:
        raise HTTPException(
            403,
            "Both acts have to belong to the same account to share a payout "
            "account.")

    src = _payout_settings(db, source_id)
    if not src or not src["acct"]:
        raise HTTPException(400, "That act has no payout account yet.")
    if not int(src["done"] or 0):
        raise HTTPException(
            400,
            "That act's payout account isn't finished yet — complete it first "
            "and it can then be shared.")

    cur = _payout_settings(db, artist_id)
    previous = None
    if cur and cur["acct"]:
        if cur["acct"] == src["acct"]:
            return {"ok": True, "already": True}
        if not switch:
            raise HTTPException(
                409,
                "This act already has its own payout account. Switching it "
                "has to be confirmed.")
        if unsent_artist_payouts(db, artist_id):
            raise HTTPException(
                409,
                "This act has a payout that hasn't gone out yet. Wait until "
                "it lands, then switch — otherwise money already earned "
                "would go to the other account.")
        # Kept, not forgotten: the account still exists on Stripe and may
        # still hold a balance.
        previous = cur["acct"]

    # One row, one column pair. No Stripe call: the account already exists and
    # this changes nothing about it.
    if cur:
        db.execute(
            text("""UPDATE entity_payment_settings
                       SET stripe_connect_account_id = :acct,
                           stripe_connect_onboarding_complete = 1,
                           previous_stripe_connect_account_id =
                               COALESCE(:prev, previous_stripe_connect_account_id),
                           default_payment_method = 'stripe',
                           updated_at = :now
                     WHERE entity_type = 'artist' AND entity_id = :aid"""),
            {"acct": src["acct"], "aid": artist_id, "prev": previous,
             "now": utcnow_naive()})
    else:
        db.execute(
            text("""INSERT INTO entity_payment_settings
                        (entity_type, entity_id, stripe_connect_account_id,
                         stripe_connect_onboarding_complete,
                         default_payment_method, created_at, updated_at)
                    VALUES ('artist', :aid, :acct, 1, 'stripe', :now, :now)"""),
            {"acct": src["acct"], "aid": artist_id, "now": utcnow_naive()})
    db.commit()

    src_name = db.execute(text("SELECT name FROM artists WHERE id = :a"),
                          {"a": source_id}).scalar() or "your other act"
    logger.info("[CONNECT REUSE] artist %s now pays out to artist %s's account "
                "(user %s)%s", artist_id, source_id, user.id,
                " [switched, previous account kept on the row]" if previous
                else "")
    return {"ok": True, "shared_with": src_name, "switched": bool(previous),
            "message": f"Payouts for this act will go to the same account as "
                       f"{src_name}."}


@router.post("/api/artists/{artist_id}/payout-account/unlink")
def unlink_payout_account(artist_id: int, user=Depends(get_current_user),
                          db=Depends(get_db)):
    """Remove this act's payout account.

    2026-11-17, the owner: *"payment option, should also have remove payment
    option, this puts them back into the checklist popup, can't ask for
    preferred, book gigs, etc...though, if they have booked gigs, then they
    cannot remove payment option, until after the gig is finished and payments
    are completed"* -- refined the same day to: *"they can't remove payment
    option if they have booked gigs with venues that will pay them through
    gigsfill. if venues pay themselves, they can remove payment method."*

    So two refusals, both about money that is still coming:

      * an **unsent payout** -- the sweep reads this column when it runs, so
        an act with no account has nowhere for an owed payout to go, and the
        row would be skipped every hour, silently;
      * a **booked full-service gig** -- GigsFill is going to pay them for
        that night. A self-pay or free-trial venue hands the money over
        itself, so those bookings do not hold the account in place.

    Clearing it drops `stripe_connect_onboarding_complete`, which is what the
    booking gate and the onboarding checklist read -- so the act goes back
    behind the checklist and cannot book or ask for preferred status until a
    payout account is set up again. That is the intended effect.

    The `acct_...` is kept in `previous_stripe_connect_account_id`. Before
    that column existed this endpoint refused to detach an account no other
    act shared, because the row would have forgotten a Stripe account that
    still exists, still costs and may still hold money. Recording it is the
    better answer to the same problem.
    """
    from backend.utils import check_artist_payout_owner
    from backend.services.money_in_flight import (unsent_artist_payouts,
                                                  full_service_bookings_ahead)
    check_artist_payout_owner(db, artist_id, user.id)
    cur = _payout_settings(db, artist_id)
    if not cur or not cur["acct"]:
        return {"ok": True, "already": True}
    if unsent_artist_payouts(db, artist_id):
        raise HTTPException(
            409,
            "You have a payment on the way that hasn't gone out yet. You can "
            "remove your payout account once it has landed.")
    if full_service_bookings_ahead(db, artist_id):
        raise HTTPException(
            409,
            "You have a booked gig where the venue pays you through GigsFill. "
            "You can remove your payout account after that gig is finished "
            "and the payment has gone out.")
    shared = _shared_count(db, cur["acct"]) > 1
    db.execute(
        text("""UPDATE entity_payment_settings
                   SET stripe_connect_account_id = NULL,
                       stripe_connect_onboarding_complete = 0,
                       previous_stripe_connect_account_id = :prev,
                       updated_at = :now
                 WHERE entity_type = 'artist' AND entity_id = :aid"""),
        {"aid": artist_id, "prev": cur["acct"], "now": utcnow_naive()})
    db.commit()
    logger.info("[CONNECT REUSE] artist %s payout account removed (user %s); "
                "account %s", artist_id, user.id,
                "kept by the acts sharing it" if shared
                else "no longer used by any act, kept on the row")
    return {"ok": True, "removed": True, "was_shared": shared}


@router.post("/api/stripe/artist/{artist_id}/create-connect-account")
def create_artist_connect_account(artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Create Stripe Connect Express account and return onboarding URL"""
    # Owner-only (2026-11-17), and BEFORE init_stripe: authorization should
    # not depend on whether Stripe happens to be configured. The May 2026
    # audit widened this to any entity_user because co-managers were blocked
    # from starting onboarding; the account being created carries the OWNER's
    # legal name, DOB, SSN and bank, so it is theirs to create. See
    # `check_artist_payout_owner`.
    from backend.utils import check_artist_payout_owner
    check_artist_payout_owner(db, artist_id, user.id)
    stripe, keys = init_stripe(db)
    artist = db.execute(
        text("SELECT id, name, user_id FROM artists WHERE id = :aid"),
        {"aid": artist_id}
    ).mappings().first()
    if not artist:
        raise HTTPException(404, "Artist not found")

    # Get user email
    user_row = db.execute(
        text("SELECT email FROM users WHERE id = :uid"),
        {"uid": user.id}
    ).mappings().first()

    # Check if they already have a connect account
    settings = db.execute(
        text("SELECT stripe_connect_account_id FROM entity_payment_settings WHERE entity_type = 'artist' AND entity_id = :aid"),
        {"aid": artist_id}
    ).mappings().first()
    
    account_id = settings["stripe_connect_account_id"] if settings and settings.get("stripe_connect_account_id") else None

    if not account_id:
        # Jul 2026: if the artist filed a W-9 BEFORE clicking Connect (venue-
        # required-W-9 flow), pre-fill Stripe's individual.* fields so they
        # don't have to re-enter the same legal name + address + SSN during
        # onboarding. Express blocks post-create updates so this is the ONLY
        # window we get.
        _create_params = dict(
            type="express",
            country="US",
            email=user_row["email"] if user_row else None,
            capabilities={
                "card_payments": {"requested": True},
                "transfers": {"requested": True},
            },
            business_type="individual",
            metadata={"artist_id": str(artist_id), "platform": "gigsfill"},
        )
        try:
            from backend.routes.tax import build_stripe_individual_from_w9
            _individual = build_stripe_individual_from_w9(db, artist_id)
            if _individual:
                _create_params["individual"] = _individual
        except Exception as _ind_e:
            # Non-blocking — Account.create must succeed even if the W-9
            # pre-fill assembly fails; Stripe will just collect the data
            # during onboarding.
            import logging
            logging.getLogger("gigsfill.stripe_connect").warning(
                f"W-9 pre-fill assembly failed for artist {artist_id}: {_ind_e}"
            )

        # Audit fix (May 2026 part 8) + retry fix (2026-08-23): pass an
        # idempotency key to Stripe so two concurrent "Connect" clicks
        # (multi-tab, double-click) don't create two Express accounts
        # (KYC-quota-burning + orphan in Stripe if only one persists).
        # The KEY used to be `artist_connect_create_{artist_id}` — pure
        # artist-scoped, which meant a first attempt that failed at Stripe
        # (e.g. Invalid Tax ID from a placeholder SSN) poisoned the key.
        # The retry with corrected data hit the same key + different
        # params → Stripe returned "Keys for idempotent requests can only
        # be used with the same parameters they were first used with."
        # Now: hash the params that actually vary between attempts
        # (individual — legal name / dob / address / SSN — plus email)
        # into the key so a data-corrected retry gets a fresh key while
        # a double-click with identical data still shares the key.
        import hashlib as _hash_lib, json as _json_lib
        _idem_source = _json_lib.dumps({
            "individual": _create_params.get("individual") or {},
            "email":      _create_params.get("email") or "",
        }, sort_keys=True, default=str)
        _idem_hash = _hash_lib.sha1(_idem_source.encode("utf-8")).hexdigest()[:12]
        _create_params["idempotency_key"] = f"artist_connect_create_{artist_id}_{_idem_hash}"

        # 2026-08-23: catch Stripe API errors and surface the real reason.
        # Previously any Stripe.Account.create failure (e.g. "Invalid Tax
        # ID. 123123123 is not an allowed value" from a placeholder SSN
        # on the W-9) bubbled as a raw 500 with body {"detail":"Internal
        # Server Error"} — the frontend then aggressively rewrote it to
        # "Stripe is not configured yet," which sent people down a
        # false-positive path debugging admin keys.
        try:
            account = stripe.Account.create(**_create_params)
        except Exception as _sc_e:
            _msg = str(getattr(_sc_e, "user_message", None) or _sc_e or "").strip()
            import logging as _sc_log
            _sc_log.getLogger("gigsfill.stripe_connect").warning(
                f"[STRIPE CONNECT] Account.create failed for artist {artist_id}: {_msg}"
            )
            # Strip the noisy "Request req_xxx: " prefix Stripe adds so the
            # user just sees the actionable reason.
            import re as _sc_re
            _clean = _sc_re.sub(r"^Request req_[A-Za-z0-9]+:\s*", "", _msg)
            if not _clean:
                _clean = "Stripe rejected the account creation request. Please check your W-9 fields and try again."
            raise HTTPException(400, f"Could not create Stripe account: {_clean}")
        account_id = account.id

        # Upsert entity_payment_settings
        db.execute(
            text("""
                INSERT INTO entity_payment_settings (entity_type, entity_id, stripe_connect_account_id, created_at, updated_at)
                VALUES ('artist', :aid, :acid, :now, :now)
                ON CONFLICT(entity_type, entity_id) DO UPDATE SET stripe_connect_account_id = :acid, updated_at = :now
            """),
            {"aid": artist_id, "acid": account_id, "now": utcnow_naive()}
        )
        db.commit()

        # Pre-fill happened at Account.create above via the `individual` param.
        # Post-create edits aren't supported on Express (verified: Stripe
        # returns "does not have the required permissions for the parameter
        # 'individual'" for both first_name/last_name/address AND id_number).
        # If W-9 is filled AFTER Connect exists, the artist enters info via
        # the Stripe Express onboarding UI directly.
    
    # Create onboarding link.
    # Audit fix (May 2026 part 5): pull from platform_settings.site_url with
    # legacy base_url fallback so staging / custom-domain deploys route
    # artists back to themselves after onboarding instead of production.
    _su = _resolve_site_url(db)
    account_link = stripe.AccountLink.create(
        account=account_id,
        refresh_url=f"{_su}/app/artist-book-gigs.html?artist_id={artist_id}&tab=payments&stripe_refresh=1",
        return_url=f"{_su}/app/artist-book-gigs.html?artist_id={artist_id}&tab=payments&stripe_return=1",
        type="account_onboarding",
    )
    
    return {"url": account_link.url, "account_id": account_id}


def _get_or_create_onboarding_token(db, artist_id: int) -> str:
    """Mint a per-artist persistent token for the email-link redirect.
    Stored on entity_payment_settings.stripe_onboarding_token. Unlike
    Stripe AccountLinks (single-use, ~10 min lifetime), this token
    survives clicks and time — each click hits /api/stripe/onboarding/
    <token> which mints a FRESH AccountLink and redirects."""
    import secrets
    row = db.execute(
        text("SELECT stripe_onboarding_token FROM entity_payment_settings "
             "WHERE entity_type='artist' AND entity_id=:aid"),
        {"aid": artist_id}
    ).mappings().first()
    if row and row.get("stripe_onboarding_token"):
        return row["stripe_onboarding_token"]
    tok = secrets.token_urlsafe(24)
    db.execute(
        text("""UPDATE entity_payment_settings
                SET stripe_onboarding_token = :t, updated_at = datetime('now')
                WHERE entity_type='artist' AND entity_id=:aid"""),
        {"t": tok, "aid": artist_id}
    )
    db.commit()
    return tok


@router.get("/api/stripe/onboarding/{token}")
def stripe_onboarding_redirect(token: str, db=Depends(get_db)):
    """Public redirect — the URL we embed in artist emails. Looks up
    the artist by their persistent token, mints a fresh single-use
    Stripe AccountLink, redirects to it.

    Why this isn't gated behind auth:
      - The user just clicked a link in THEIR email; forcing a login
        first defeats the purpose (the original bug we're fixing)
      - The token is unguessable (secrets.token_urlsafe(24) = 192 bits)
        and only enables Stripe-side onboarding for ONE specific
        Connect account — an attacker with the token can't redirect
        money, only help the artist set up
      - Stripe's onboarding page is itself secured
    """
    from fastapi.responses import RedirectResponse
    row = db.execute(
        text("""SELECT entity_id as artist_id, stripe_connect_account_id
                FROM entity_payment_settings
                WHERE entity_type='artist' AND stripe_onboarding_token=:t"""),
        {"t": token}
    ).mappings().first()
    if not row or not row.get("stripe_connect_account_id"):
        raise HTTPException(404, "Onboarding link not valid")
    stripe_keys = db.execute(
        text("SELECT setting_value FROM platform_settings WHERE setting_key='admin_stripe_secret_key'")
    ).scalar()
    if not stripe_keys:
        raise HTTPException(503, "Stripe not configured")
    try:
        import stripe as stripe_lib
        stripe_lib.api_key = stripe_keys
        link = stripe_lib.AccountLink.create(
            account=row["stripe_connect_account_id"],
            type="account_onboarding",
            # Stripe redirects here when the artist needs a NEW link
            # (e.g., the one they were given expired before they
            # finished). Pointing it BACK at this redirect endpoint
            # makes the loop self-repair — they get a fresh link and
            # never hit our login page.
            refresh_url=f"{_resolve_site_url(db)}/api/stripe/onboarding/{token}",
            return_url=f"{_resolve_site_url(db)}/app/user-profile.html",
        )
        return RedirectResponse(url=link.url, status_code=302)
    except Exception as e:
        logger.error(f"[ONBOARDING_REDIRECT] failed for token={token[:8]}...: {e}")
        raise HTTPException(502, "Could not generate Stripe onboarding link — please try again or contact support")


@router.get("/api/stripe/artist/{artist_id}/connect-status")
def get_artist_connect_status(artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Check artist's Stripe Connect onboarding status.

    2026-11-17: this had NO access check — any signed-in user could read any
    act's `acct_...` id, bank name and last 4 by walking artist ids. Now
    access-checked, and the account id is no longer returned at all (nothing
    in the app read it; the admin Connect Health panel reads the DB).

    `can_manage` is the owner flag, so the page can explain itself to a
    co-manager instead of showing buttons that 403.
    """
    from backend.utils import check_artist_access, is_artist_owner
    check_artist_access(db, artist_id, user.id)
    can_manage = is_artist_owner(db, artist_id, user.id)

    settings = db.execute(
        text("SELECT stripe_connect_account_id, stripe_connect_onboarding_complete FROM entity_payment_settings WHERE entity_type = 'artist' AND entity_id = :aid"),
        {"aid": artist_id}
    ).mappings().first()

    if not settings or not settings.get("stripe_connect_account_id"):
        # Answered without touching Stripe: an act with no account needs no
        # API call, and the page still renders where Stripe is unconfigured
        # instead of taking a 500 out of init_stripe.
        return {"connected": False, "onboarding_complete": False,
                "can_manage": can_manage}

    stripe, keys = init_stripe(db)

    try:
        account = stripe.Account.retrieve(settings["stripe_connect_account_id"])
        onboarding_complete = account.charges_enabled and account.payouts_enabled
        
        # Update our DB if status changed
        if onboarding_complete and not settings.get("stripe_connect_onboarding_complete"):
            db.execute(
                text("UPDATE entity_payment_settings SET stripe_connect_onboarding_complete = 1, updated_at = :now WHERE entity_type = 'artist' AND entity_id = :aid"),
                {"aid": artist_id, "now": utcnow_naive()}
            )
            db.commit()
        
        result = {
            "connected": True,
            "onboarding_complete": onboarding_complete,
            "charges_enabled": account.charges_enabled,
            "payouts_enabled": account.payouts_enabled,
            "can_manage": can_manage,
        }
        
        # Get bank info if available
        if account.external_accounts and account.external_accounts.data:
            bank = account.external_accounts.data[0]
            result["bank_last4"] = bank.get("last4", "")
            result["bank_name"] = bank.get("bank_name", "")
        
        return result
    except Exception as e:
        return {"connected": False, "onboarding_complete": False,
                "can_manage": can_manage, "error": str(e)}


@router.post("/api/stripe/artist/{artist_id}/dashboard-link")
def create_artist_dashboard_link(artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Create a link to the Stripe Express dashboard for the artist"""
    # Owner-only (2026-11-17), narrowing the May 2026 audit change that opened
    # this to co-managers. The Express dashboard is not a read-only view: it
    # can change the bank account the payouts land in, which makes it the
    # widest payment-settings control we hand out. See
    # `check_artist_payout_owner`.
    from backend.utils import check_artist_payout_owner
    check_artist_payout_owner(db, artist_id, user.id)
    stripe, keys = init_stripe(db)

    settings = db.execute(
        text("SELECT stripe_connect_account_id FROM entity_payment_settings WHERE entity_type = 'artist' AND entity_id = :aid"),
        {"aid": artist_id}
    ).mappings().first()
    
    if not settings or not settings.get("stripe_connect_account_id"):
        raise HTTPException(400, "No Stripe Connect account found")
    
    login_link = stripe.Account.create_login_link(settings["stripe_connect_account_id"])
    return {"url": login_link.url}


# =====================================================
# CHARGE: Venue charged when an artist books the gig
# =====================================================

@router.post("/api/stripe/charge-booking", deprecated=True)
def charge_booking(data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    """DEAD ENDPOINT — kept as a 410 stub for safety.

    Audit fix (Jun 2026): grep across backend/ and app/static/js/
    showed zero callers. The booking flow charges venues via
    _create_booking_transaction in routes/gigs.py; this orphan
    duplicated that work without verifying the caller owns the
    venue. Removing the body closes a small IDOR surface (any
    authenticated user could trigger a charge against an already-
    booked venue) and prevents accidental future use.
    """
    raise HTTPException(
        410,
        "This endpoint has been removed. Booking charges are handled "
        "automatically by the booking flow (gigs.book_gig / book_slot)."
    )



# =====================================================
# PAYOUT: Auto-release to artist (called by cron)
# =====================================================

@router.post("/api/stripe/process-payouts")
def process_payouts(user=Depends(get_current_user), db=Depends(get_db)):
    """
    Manually trigger payout processing — admin only.
    Delegates to payout_scheduler which handles charge + transfer + retries.
    """
    # Only admins can manually trigger payouts
    # Audit fix (May 2026): centralized via to_admin_bool helper.
    from backend.utils import to_admin_bool
    user_row = db.execute(
        text("SELECT is_admin FROM users WHERE id = :uid"),
        {"uid": user.id}
    ).mappings().first()
    if not user_row or not to_admin_bool(user_row.get("is_admin")):
        raise HTTPException(403, "Admin access required")
    try:
        from backend.payout_scheduler import process_payouts_now
        process_payouts_now()
        return {"ok": True, "message": "Payout processing triggered"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# =====================================================
# CANCEL / REINSTATE GIG PAYMENT
# =====================================================

@router.post("/api/stripe/cancel-gig-payment")
def cancel_gig_payment(data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    """
    Venue cancels an artist's gig payment before payout processes.
    - Charges venue ONLY the platform fee (GigsFill's share)
    - Marks transaction as payment_cancelled
    - Sends notifications + emails to both parties

    DEPRECATED for multi-slot gigs (June 2026). The venue UI now uses
    /api/stripe/cancel-slot-payment per slot. This endpoint had a
    latent multi-slot bug — the LIMIT 1 transaction lookup returned
    whichever child sorted first, cancelling only one slot's payout
    even when the caller wanted the whole gig dead.

    Behavior preserved for single-slot gigs (and legacy callers).
    Multi-slot calls now return 400 with a clear migration hint.
    """
    stripe_mod, keys = init_stripe(db)
    gig_id = data.get("gig_id")
    reason = (data.get("reason") or "").strip()

    if not gig_id:
        raise HTTPException(400, "Missing gig_id")
    if not reason:
        raise HTTPException(400, "A reason is required")

    # AUDIT FIX (Jun 2026): refuse the legacy whole-gig cancel on
    # multi-slot gigs. The endpoint's LIMIT 1 + single-reason model
    # never worked correctly for them — it would cancel one child
    # and leave the others scheduled, charging the venue at 5pm.
    _slot_count = db.execute(
        text("""SELECT COUNT(*) FROM gig_slots
                WHERE gig_id = :gid AND status = 'booked' AND artist_id IS NOT NULL"""),
        {"gid": gig_id}
    ).scalar() or 0
    if _slot_count > 1:
        raise HTTPException(
            400,
            "This gig has multiple booked slots. Use /api/stripe/cancel-slot-payment "
            "per slot instead — the legacy whole-gig endpoint can't represent "
            "per-slot reasons or slot-scoped fee charges."
        )

    # Get transaction (scheduled or test = cancellable). Prefer the
    # parent venue_charge row when present so we don't accidentally
    # grab a child first (the LIMIT 1 + no ordering meant whichever
    # row the planner returned). Falls back to any cancellable txn
    # for legacy single rows.
    txn = db.execute(
        text("""
            SELECT t.*, g.venue_id, g.date as gig_date, g.title as gig_title,
                   v.venue_name, a.name as artist_name, a.id as aid
            FROM transactions t
            JOIN gigs g ON t.gig_id = g.id
            JOIN venues v ON g.venue_id = v.id
            LEFT JOIN artists a ON a.id = COALESCE(t.artist_id, g.artist_id)
            WHERE t.gig_id = :gid AND t.status = 'scheduled'
              AND COALESCE(t.transaction_type, 'single') IN ('venue_charge', 'single')
            ORDER BY
              CASE WHEN COALESCE(t.transaction_type,'single')='venue_charge' THEN 0 ELSE 1 END,
              t.id ASC
            LIMIT 1
        """),
        {"gid": gig_id}
    ).mappings().first()
    # Final fallback — original LIMIT 1 behavior for any historical
    # rows that don't carry transaction_type at all (very old data).
    if not txn:
        txn = db.execute(
            text("""
                SELECT t.*, g.venue_id, g.date as gig_date, g.title as gig_title,
                       v.venue_name, a.name as artist_name, a.id as aid
                FROM transactions t
                JOIN gigs g ON t.gig_id = g.id
                JOIN venues v ON g.venue_id = v.id
                LEFT JOIN artists a ON a.id = COALESCE(t.artist_id, g.artist_id)
                WHERE t.gig_id = :gid AND t.status = 'scheduled'
                ORDER BY t.id ASC
                LIMIT 1
            """),
            {"gid": gig_id}
        ).mappings().first()
    
    # If no transaction exists (e.g. gig booked before transaction flow), record cancellation from booked slot
    if not txn:
        gig_row = db.execute(
            text("""
                SELECT g.venue_id, g.date as gig_date, g.title as gig_title,
                       v.venue_name, v.user_id as venue_user_id
                FROM gigs g
                JOIN venues v ON g.venue_id = v.id
                WHERE g.id = :gid
            """),
            {"gid": gig_id}
        ).mappings().first()
        if not gig_row:
            raise HTTPException(404, "Gig not found")
        venue_id = gig_row["venue_id"]
        venue_check = db.execute(
            text("""SELECT 1 FROM venues v WHERE v.id = :vid AND (
                v.user_id = :uid OR EXISTS (
                    SELECT 1 FROM entity_users eu WHERE eu.entity_type='venue' AND eu.entity_id=v.id AND eu.user_id=:uid
                ))"""),
            {"vid": venue_id, "uid": user.id}
        ).first()
        if not venue_check:
            raise HTTPException(403, "Not authorized")
        # Get first booked slot for this gig (artist + pay)
        slot_row = db.execute(
            text("""
                SELECT gs.artist_id, gs.pay
                FROM gig_slots gs
                WHERE gs.gig_id = :gid AND gs.status = 'booked'
                ORDER BY gs.slot_number ASC LIMIT 1
            """),
            {"gid": gig_id}
        ).mappings().first()
        if not slot_row:
            # Single-slot gig: artist_id and pay may be on gigs table
            slot_row = db.execute(
                text("SELECT artist_id, pay FROM gigs WHERE id = :gid AND status = 'booked'"),
                {"gid": gig_id}
            ).mappings().first()
        if not slot_row or not slot_row.get("artist_id"):
            raise HTTPException(404, "No booked artist or slot found for this gig")
        artist_id = slot_row["artist_id"]
        pay_dollars = float(slot_row.get("pay") or 0)
        # Apply venue's preferred-artist pay override (My Artists tab).
        # Override only applies when the artist is currently 'approved' — a revoked
        # or denied row still carries the old override columns, but shouldn't change
        # the amount we book a cancellation transaction for.
        override_row = db.execute(
            text("SELECT pay_dollars_override, pay_cents_override FROM preferred_artists WHERE venue_id = :vid AND artist_id = :aid AND status = 'approved'"),
            {"vid": venue_id, "aid": artist_id}
        ).mappings().first()
        if override_row and override_row.get("pay_dollars_override") is not None:
            override_pay = float(override_row["pay_dollars_override"]) + float(override_row.get("pay_cents_override") or 0) / 100
            if override_pay > pay_dollars:
                pay_dollars = override_pay
        amount_cents = int(round(pay_dollars * 100))
        artist_user = db.execute(
            text("SELECT user_id FROM artists WHERE id = :aid"), {"aid": artist_id}
        ).mappings().first()
        if not artist_user:
            raise HTTPException(404, "Artist not found")
        # Calculate platform fee so it shows correctly on billing page
        _fee_settings = {}
        for _r in db.execute(text("SELECT setting_key, setting_value FROM platform_settings WHERE setting_key IN ('platform_fee_venue_percent', 'platform_fee_artist_percent', 'platform_fee_percent','platform_fee_split','platform_min_fee', 'platform_max_fee', 'platform_fee_tiers', 'platform_fee_min_margin', 'stripe_processing_fee_percent', 'stripe_per_transaction_fee', 'stripe_connect_fee_percent', 'stripe_connect_per_payout_fee')")).fetchall():
            _fee_settings[_r[0]] = _r[1]
        from backend.services import platform_fees as _pf_mod
        # Same entry point as booking, or the billing page quotes a number
        # the venue is never actually charged.
        _commission = _pf_mod.gross_fee_cents(amount_cents, _fee_settings)
        _fee_split = _fee_settings.get('platform_fee_split', 'split')
        from backend.services import platform_fees as _pf
        _vp2, _ap2 = _pf.resolve_percents(_fee_settings)
        _venue_charge = amount_cents + _pf.split_total(_commission, _vp2, _ap2)[0]

        # Insert a payment_cancelled transaction for audit (no charge was ever scheduled)
        db.execute(
            text("""
                INSERT INTO transactions
                    (gig_id, from_user_id, to_user_id, artist_id, amount_cents, venue_charge_cents,
                     artist_payout_cents, commission_cents, credit_card_fee_cents,
                     payment_method_type, status, cancel_reason, cancelled_at, created_at, notes)
                VALUES
                    (:gig_id, :from_uid, :to_uid, :artist_id, :amount, :venue_charge, 0, :commission, 0,
                     'stripe', 'payment_cancelled', :reason, :now, :now, :notes)
            """),
            {
                "gig_id": gig_id,
                "from_uid": gig_row["venue_user_id"],
                "to_uid": artist_user["user_id"],
                "artist_id": artist_id,
                "amount": amount_cents,
                "venue_charge": _venue_charge,
                "commission": _commission,
                "reason": reason,
                "now": utcnow_naive().isoformat(),
                "notes": "No scheduled charge; venue recorded cancellation (legacy or missing txn)."
            }
        )
        artist_name = db.execute(
            text("SELECT name FROM artists WHERE id = :aid"), {"aid": artist_id}
        ).scalar() or "Artist"
        gig_label = gig_row.get("gig_title") or str(gig_row.get("gig_date") or "a gig")
        venue_name = gig_row.get("venue_name") or "Venue"
        # Notify venue and artist
        _nsvc_sc.create_notification(
            db, user.id, 'payment_cancelled', 'Payment Cancelled',
            f"You recorded cancellation of payment to {artist_name} for "
            f"{gig_label}. No charge was scheduled.",
            gig_id=gig_id, venue_id=venue_id, artist_id=artist_id,
            entity_type='venue', entity_id=venue_id)
        # ...and the SAME news to the rest of the venue's team, in
        # the third person (2026-11-24). The row above is a receipt
        # addressed to whoever acted; this is for everybody else on
        # the venue, who are "all one in the same" and must see a
        # payment change on their own calendar.
        #
        # Both of those ids are `user.id`, the person who pressed the
        # button -- NOT `venues.user_id` (2026-11-30). Until then the
        # receipt was addressed to the OWNER and the owner was the one
        # excluded from the fan-out, so a manager cancelling a payment
        # left the owner holding "You cancelled payment to ..." for
        # something they had not done, while the manager who did it got
        # the third-person row. The same defect, found and fixed in
        # `preferred_artists.py` on the same day: a receipt that does
        # not reach the actor is not a receipt, it is a false statement
        # addressed to somebody else. All four routes carrying this
        # comment gate on `user.id` passing a venue access check
        # first, so the actor is always on this venue's team.
        try:
            _nsvc_sc.notify_venue_team(
                db, venue_id, 'payment_update', 'Payment Updated',
                f"Payment to {artist_name} for {gig_label} was cancelled. No charge was scheduled.",
                gig_id=gig_id, artist_id=artist_id,
                exclude_user_id=user.id)
        except Exception as _tne:
            logger.warning(f"[PAYMENT] team notify skipped: {_tne}")
        # The whole ACT, not just whoever registered it (2026-11-30) --
        # the artist-side half of the 2026-11-24 Wolfe Canyon finding,
        # where the row went to `artists.user_id` alone and a bandmate on
        # the act saw nothing. Note the asymmetry with the venue rows
        # above and why it is not an oversight: those are a RECEIPT
        # addressed to whoever acted (a sentence opening "You ..."), so they keep a
        # single INSERT plus a third-person fan-out. This sentence is the
        # venue's action described TO the act, which reads correctly to
        # every member, so it needs no twin and no `exclude_user_id`.
        # Wrapped because the money has already moved by this line: a
        # notification that raises here rolls the recorded payment change
        # back and leaves the Stripe side standing -- the disaster the
        # 2026-08-08 note in `reinstate_gig_payment` describes.
        try:
            _nsvc_sc.notify_artist_team(
                db, artist_id, 'payment_cancelled', 'Payment Cancelled',
                f"{venue_name} has cancelled your payment for {gig_label}. Reason: {reason}. Please contact the venue directly to resolve.",
                gig_id=gig_id, venue_id=venue_id)
        except Exception as _ane:
            logger.warning(f"[PAYMENT] artist notify skipped: {_ane}")
        db.commit()
        return {
            "ok": True,
            "message": "Payment intent recorded as cancelled. No charge was scheduled for this gig.",
            "platform_fee_charged": 0,
        }
    
    txn = dict(txn)
    
    # Verify venue access
    venue_id = txn["venue_id"]
    venue_check = db.execute(
        text("""SELECT 1 FROM venues v WHERE v.id = :vid AND (
            v.user_id = :uid OR EXISTS (
                SELECT 1 FROM entity_users eu WHERE eu.entity_type='venue' AND eu.entity_id=v.id AND eu.user_id=:uid
            ))"""),
        {"vid": venue_id, "uid": user.id}
    ).first()
    if not venue_check:
        raise HTTPException(403, "Not authorized")
    
    # Check timing: must be before payout processing time
    from zoneinfo import ZoneInfo
    try:
        tz_row = db.execute(text("SELECT setting_value FROM platform_settings WHERE setting_key = 'platform_timezone'")).mappings().first()
        tz = ZoneInfo(tz_row["setting_value"]) if tz_row and tz_row["setting_value"] else ZoneInfo("America/Los_Angeles")
    except Exception:
        tz = ZoneInfo("America/Los_Angeles")
    
    now_local = datetime.now(tz)
    
    if txn.get("scheduled_process_at"):
        sched_str = str(txn["scheduled_process_at"])
        try:
            sched_naive = datetime.fromisoformat(sched_str.replace("Z", ""))
            sched_local = sched_naive.replace(tzinfo=tz)
            if now_local >= sched_local:
                raise HTTPException(400, "Payment cancellation window has closed. The payout has already been processed or is being processed.")
        except (ValueError, TypeError):
            pass
    
    # Calculate venue's share of platform fee
    fee_split = keys.get('platform_fee_split', 'split')
    commission = txn["commission_cents"] or 0
    from backend.services import platform_fees
    _vp, _ap = platform_fees.resolve_percents(keys)
    venue_fee_cents, _ = platform_fees.split_total(commission, _vp, _ap)
    
    # Charge venue's card for platform fee only. Test Mode removed
    # (Jul 1 2026) — always live.
    platform_fee_pi_id = None
    if venue_fee_cents > 0:
        venue_settings = db.execute(
            text("SELECT stripe_customer_id, stripe_payment_method_id FROM entity_payment_settings WHERE entity_type = 'venue' AND entity_id = :vid"),
            {"vid": venue_id}
        ).mappings().first()
        
        if venue_settings and venue_settings.get("stripe_payment_method_id"):
            try:
                # Idempotency key on the gig-cancellation fee — if the venue
                # double-clicks "Cancel Payment", they're charged the
                # platform fee once, not twice.
                # Fee charges carry the date but deliberately NOT the artist
                # name — this is billed by the platform, not paid to the
                # artist, and naming them would misread on the statement.
                _fee_desc = _fee_descriptor_kwargs(db, gig_id)
                pi = stripe_mod.PaymentIntent.create(
                    amount=venue_fee_cents,
                    currency="usd",
                    customer=venue_settings["stripe_customer_id"],
                    payment_method=venue_settings["stripe_payment_method_id"],
                    # 2026-11-20: the rails a venue is allowed to SET UP must be
                    # the rails we can CHARGE. Omitting this defaulted the
                    # intent to card-only, so an attached bank account was
                    # refused: "The PaymentMethod provided (us_bank_account) is
                    # not allowed for this PaymentIntent." Returns ["card"]
                    # when ACH is off, which is Stripe's own default.
                    payment_method_types=ach.payment_method_types(db),
                    off_session=True,
                    confirm=True,
                    idempotency_key=f"gig_{gig_id}_cancel_fee",
                    metadata={
                        "gig_id": str(gig_id),
                        "type": "payment_cancellation_platform_fee",
                        "platform": "gigsfill"
                    },
                    description=f"GigsFill platform fee - Gig #{gig_id} (payment cancelled by venue)",
                    **_fee_desc,
                )
                platform_fee_pi_id = pi.id
            except Exception as e:
                logging.error(f"[CancelPayment] Platform fee charge failed for gig {gig_id}: {e}")
    
    # Update transaction
    db.execute(
        text("""UPDATE transactions SET
            status = 'payment_cancelled',
            cancel_reason = :reason,
            cancelled_at = :now,
            platform_fee_charged_cents = :fee,
            stripe_payment_intent_id = COALESCE(:pi_id, stripe_payment_intent_id),
            notes = :notes
        WHERE id = :tid"""),
        {
            "reason": reason,
            "now": utcnow_naive().isoformat(),
            "fee": venue_fee_cents,
            "pi_id": platform_fee_pi_id,
            "notes": f"Payment cancelled by venue. Reason: {reason}",
            "tid": txn["id"]
        }
    )

    # Audit fix (Jun 2026): also cancel any artist_payout child rows still
    # 'scheduled' for this gig. cancel_slot_payment already operates per
    # child; the legacy whole-gig path was only flipping the row it found
    # (parent or single), so on a parent+child setup the child stayed
    # 'scheduled' indefinitely and showed up in the artist's "upcoming
    # payouts" forever even though no money would ever move (the parent-
    # status guard in payout_scheduler.py blocks transfer once parent is
    # 'payment_cancelled', so this is state-cleanup, not money-saving).
    db.execute(
        text("""UPDATE transactions
                SET status = 'payment_cancelled',
                    cancel_reason = :reason,
                    cancelled_at = :now,
                    notes = COALESCE(notes, '') || :note
                WHERE gig_id = :gid
                  AND transaction_type = 'artist_payout'
                  AND status = 'scheduled'
                  AND id != :tid"""),
        {
            "reason": reason,
            "now": utcnow_naive().isoformat(),
            "note": f" [parent cancelled by venue: {reason[:80]}]",
            "gid": gig_id,
            "tid": txn["id"],
        }
    )

    # Create notifications
    gig_label = txn.get("gig_title") or str(txn.get("gig_date") or "a gig")
    venue_name = txn.get("venue_name") or "Venue"
    artist_name = txn.get("artist_name") or "Artist"
    
    # Venue notification
    _nsvc_sc.create_notification(
        db, user.id, 'payment_cancelled', 'Payment Cancelled',
        f"You cancelled payment to {artist_name} for {gig_label}. "
        f"Platform fee of ${venue_fee_cents/100:.2f} has been charged.",
        gig_id=gig_id, venue_id=venue_id, artist_id=txn.get("aid"),
        entity_type='venue', entity_id=venue_id)
    # ...and the SAME news to the rest of the venue's team, in
    # the third person (2026-11-24). The row above is a receipt
    # addressed to whoever acted; this is for everybody else on
    # the venue, who are "all one in the same" and must see a
    # payment change on their own calendar.
    #
    # Both ids are `user.id`, whoever pressed the button --
    # not `venues.user_id` (2026-11-30): a receipt addressed to
    # the owner tells the owner they did something a manager
    # did, and leaves the manager with the third-person row.
    # See `cancel_gig_payment` for the long version.
    try:
        _nsvc_sc.notify_venue_team(
            db, venue_id, 'payment_update', 'Payment Updated',
            f"Payment to {artist_name} for {gig_label} was cancelled. Platform fee of ${venue_fee_cents/100:.2f} has been charged.",
            gig_id=gig_id, artist_id=txn.get("aid"),
            exclude_user_id=user.id)
    except Exception as _tne:
        logger.warning(f"[PAYMENT] team notify skipped: {_tne}")
    
    # Artist notification
    # The whole ACT, not just whoever registered it (2026-11-30) --
    # the artist-side half of the 2026-11-24 Wolfe Canyon finding,
    # where the row went to `artists.user_id` alone and a bandmate on
    # the act saw nothing. Note the asymmetry with the venue rows
    # above and why it is not an oversight: those are a RECEIPT
    # addressed to whoever acted (a sentence opening "You ..."), so they keep a
    # single INSERT plus a third-person fan-out. This sentence is the
    # venue's action described TO the act, which reads correctly to
    # every member, so it needs no twin and no `exclude_user_id`.
    # Wrapped because the money has already moved by this line: a
    # notification that raises here rolls the recorded payment change
    # back and leaves the Stripe side standing -- the disaster the
    # 2026-08-08 note in `reinstate_gig_payment` describes.
    try:
        _nsvc_sc.notify_artist_team(
            db, txn.get("aid"), 'payment_cancelled', 'Payment Cancelled',
            f"{venue_name} has cancelled your payment for {gig_label}. Reason: {reason}. Please contact the venue directly to resolve.",
            gig_id=gig_id, venue_id=venue_id)
    except Exception as _ane:
        logger.warning(f"[PAYMENT] artist notify skipped: {_ane}")
    
    db.commit()
    
    # Send emails
    try:
        from backend.email_service import EmailService
        email_svc = EmailService(db)
        
        # Helper to get all user emails for an entity
        def _get_emails(entity_type, entity_id):
            if entity_type == 'venue':
                rows = db.execute(text("""
                    SELECT u.email, u.id as user_id FROM users u JOIN venues v ON v.user_id = u.id WHERE v.id = :eid
                    UNION SELECT u.email, u.id as user_id FROM users u JOIN entity_users eu ON u.id = eu.user_id
                    WHERE eu.entity_type = 'venue' AND eu.entity_id = :eid
                """), {"eid": entity_id}).mappings().all()
            else:
                rows = db.execute(text("""
                    SELECT u.email, u.id as user_id FROM users u JOIN artists a ON a.user_id = u.id WHERE a.id = :eid
                    UNION SELECT u.email, u.id as user_id FROM users u JOIN entity_users eu ON u.id = eu.user_id
                    WHERE eu.entity_type = 'artist' AND eu.entity_id = :eid
                """), {"eid": entity_id}).mappings().all()
            return [dict(r) for r in rows]
        
        gig_date_str = str(txn.get("gig_date") or "")
        artist_pay = f"${txn['amount_cents']/100:.2f}" if txn.get("amount_cents") else "$0.00"
        fee_str = f"${venue_fee_cents/100:.2f}"
        
        # Email to venue
        venue_html = f"""<p>This confirms that you have cancelled the artist payment for the following gig:</p>
        <p><strong>Gig:</strong> {gig_label}<br>
        <strong>Date:</strong> {gig_date_str}<br>
        <strong>Artist:</strong> {artist_name}<br>
        <strong>Amount Cancelled:</strong> {artist_pay}</p>
        <p><strong>Your reason:</strong> {reason}</p>
        <p>The GigsFill platform fee of <strong>{fee_str}</strong> has been charged to your card on file.</p>
        <p style="font-size:12px;color:#666;margin-top:20px;border-top:1px solid #eee;padding-top:12px;">
        <em>Disclaimer: Payment disputes are between the Venue and Artist. GigsFill is not involved in resolving disputes 
        and is not responsible for the outcome. The artist may contact you directly regarding this matter.</em></p>
        <p>— The GigsFill Team</p>"""
        
        for vu in _get_emails('venue', venue_id):
            try:
                email_svc._send_raw_email(vu["email"], f"Payment Cancelled — {gig_label}", venue_html)
            except Exception:
                pass
        
        # Email to artist
        artist_html = f"""<p>We're writing to let you know that <strong>{venue_name}</strong> has cancelled the payment for your gig:</p>
        <p><strong>Gig:</strong> {gig_label}<br>
        <strong>Date:</strong> {gig_date_str}<br>
        <strong>Amount:</strong> {artist_pay}</p>
        <p><strong>Venue's reason:</strong> <em>{reason}</em></p>
        <p>Please contact the venue directly to discuss or resolve this matter.</p>
        <p style="font-size:12px;color:#666;margin-top:20px;border-top:1px solid #eee;padding-top:12px;">
        <em>Disclaimer: Payment disputes are between the Venue and Artist. GigsFill is not involved in resolving disputes 
        and is not responsible for the outcome.</em></p>
        <p>— The GigsFill Team</p>"""
        
        for au in _get_emails('artist', txn.get("aid")):
            try:
                email_svc._send_raw_email(au["email"], f"Payment Cancelled by {venue_name} — {gig_label}", artist_html)
            except Exception:
                pass
    except Exception as e:
        logging.error(f"[CancelPayment] Email error: {e}")
    
    return {
        "ok": True,
        "platform_fee_charged": venue_fee_cents,
        "platform_fee_pi_id": platform_fee_pi_id
    }


@router.post("/api/stripe/cancel-slot-payment")
def cancel_slot_payment(data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    """
    Cancel ONE artist's payout on a multi-slot gig (or a single-slot
    gig, which the new modal also targets through this endpoint).

    Body: {slot_id: int, reason: str}

    Behavior parallels cancel_gig_payment but scoped to one slot's
    artist_payout child:
      - Marks THAT child transaction status='payment_cancelled'
      - Charges the venue's card immediately for THAT slot's share of
        the platform fee (idempotency_key = gig_{gid}_slot_{sid}_cancel_fee)
      - Calls _recompute_gig_fees so the remaining LIVE children +
        the parent's venue_charge total reflect "one fewer artist to
        pay" — venue won't be charged at 5pm for the cancelled slot's
        gig amount, only for the remaining slots.
      - Sends notifications + emails to both the venue and the
        cancelled artist.

    Per-slot scoping fixes a pre-existing bug: cancel_gig_payment
    used LIMIT 1 on the transaction lookup, so on a multi-slot gig
    it only cancelled ONE of the children — the others stayed
    'scheduled' and the venue still got charged for them at 5pm.
    Frontends calling cancel_gig_payment on a multi-slot gig should
    migrate to looping cancel_slot_payment over each selected slot.
    """
    stripe_mod, keys = init_stripe(db)
    slot_id = data.get("slot_id")
    reason = (data.get("reason") or "").strip()
    if not slot_id:
        raise HTTPException(400, "Missing slot_id")
    if not reason:
        raise HTTPException(400, "A reason is required")

    # Look up the slot, its gig, venue, artist, and the child
    # artist_payout transaction. Filter the txn lookup by `notes
    # LIKE 'Slot {sid}%'` to disambiguate when the same artist has
    # multiple slots on the gig (the booking flow writes
    # notes='Slot {slot_id}' — mirrors the door-settle filter).
    slot = db.execute(
        text("""SELECT gs.id, gs.gig_id, gs.slot_number, gs.artist_id, gs.status,
                       g.venue_id, g.date as gig_date, g.title as gig_title,
                       v.venue_name, a.name as artist_name
                FROM gig_slots gs
                JOIN gigs g ON g.id = gs.gig_id
                JOIN venues v ON v.id = g.venue_id
                LEFT JOIN artists a ON a.id = gs.artist_id
                WHERE gs.id = :sid"""),
        {"sid": slot_id}
    ).mappings().first()
    if not slot:
        raise HTTPException(404, "Slot not found")
    if not slot.get("artist_id"):
        raise HTTPException(400, "Slot has no booked artist to cancel")

    venue_id = slot["venue_id"]
    venue_check = db.execute(
        text("""SELECT 1 FROM venues v WHERE v.id = :vid AND (
            v.user_id = :uid OR EXISTS (
                SELECT 1 FROM entity_users eu WHERE eu.entity_type='venue' AND eu.entity_id=v.id AND eu.user_id=:uid
            ))"""),
        {"vid": venue_id, "uid": user.id}
    ).first()
    if not venue_check:
        raise HTTPException(403, "Not authorized")

    # Find the artist_payout transaction for THIS slot. Prefer the
    # transactions.slot_id FK (Jun 2026 audit); legacy rows fall back
    # to the notes-LIKE pattern via OR. Both filters guard against
    # same-artist-multiple-slots.
    txn = db.execute(
        text("""SELECT id, gig_id, artist_id, amount_cents, commission_cents,
                       scheduled_process_at, status, parent_transaction_id, notes
                FROM transactions
                WHERE gig_id = :gid AND artist_id = :aid
                  AND status = 'scheduled'
                  AND (transaction_type IS NULL
                       OR transaction_type IN ('artist_payout', 'single'))
                  AND (
                    slot_id = :sid
                    OR (slot_id IS NULL
                        AND (notes LIKE :slot_like OR notes LIKE :slot_like_mid))
                  )
                LIMIT 1"""),
        {"gid": slot["gig_id"], "aid": slot["artist_id"],
         "sid": int(slot_id),
         "slot_like": f"Slot {int(slot_id)}%",
         "slot_like_mid": f"%Slot {int(slot_id)} %"}
    ).mappings().first()
    # Legacy fallback for single-slot rows without a Slot prefix.
    if not txn:
        txn = db.execute(
            text("""SELECT id, gig_id, artist_id, amount_cents, commission_cents,
                           scheduled_process_at, status, parent_transaction_id, notes
                    FROM transactions
                    WHERE gig_id = :gid AND artist_id = :aid
                      AND status = 'scheduled'
                      AND (transaction_type IS NULL
                           OR transaction_type IN ('artist_payout', 'single'))
                      AND (notes IS NULL OR notes NOT LIKE 'Slot %')
                    LIMIT 1"""),
            {"gid": slot["gig_id"], "aid": slot["artist_id"]}
        ).mappings().first()
    if not txn:
        raise HTTPException(400, "No cancellable payout found for this slot (already paid, transferred, or cancelled).")
    txn = dict(txn)

    # Timing gate — must be BEFORE the scheduler's payout window.
    from zoneinfo import ZoneInfo
    try:
        tz_row = db.execute(text("SELECT setting_value FROM platform_settings WHERE setting_key = 'platform_timezone'")).mappings().first()
        tz = ZoneInfo(tz_row["setting_value"]) if tz_row and tz_row["setting_value"] else ZoneInfo("America/Los_Angeles")
    except Exception:
        tz = ZoneInfo("America/Los_Angeles")
    now_local = datetime.now(tz)
    if txn.get("scheduled_process_at"):
        sched_str = str(txn["scheduled_process_at"])
        try:
            sched_naive = datetime.fromisoformat(sched_str.replace("Z", ""))
            sched_local = sched_naive.replace(tzinfo=tz)
            if now_local >= sched_local:
                raise HTTPException(400, "Payment cancellation window has closed for this slot.")
        except (ValueError, TypeError):
            pass

    # Venue's share of the platform fee for THIS slot only.
    fee_split = keys.get('platform_fee_split', 'split')
    commission = int(txn.get("commission_cents") or 0)
    from backend.services import platform_fees
    _vp, _ap = platform_fees.resolve_percents(keys)
    venue_fee_cents, _ = platform_fees.split_total(commission, _vp, _ap)

    # Charge the platform fee immediately. Idempotency key carries
    # both gig_id and slot_id so a double-click never double-charges
    # and cancelling slot 1 doesn't collide with cancelling slot 2.
    # On Stripe error, we surface the message + still mark the txn
    # cancelled (the venue's INTENT is recorded; admin can retry the
    # fee charge via the Payments console). The response carries a
    # fee_charge_error so the modal can warn the venue that their
    # card wasn't actually debited.
    # Test Mode removed (Jul 1 2026) — always live.
    platform_fee_pi_id = None
    fee_charge_error = None
    if venue_fee_cents > 0:
        venue_settings = db.execute(
            text("SELECT stripe_customer_id, stripe_payment_method_id FROM entity_payment_settings WHERE entity_type='venue' AND entity_id=:vid"),
            {"vid": venue_id}
        ).mappings().first()
        if not (venue_settings and venue_settings.get("stripe_payment_method_id")):
            fee_charge_error = "Venue has no card on file — fee not collected. Add a card to charge the cancellation fee."
        else:
            try:
                pi = stripe_mod.PaymentIntent.create(
                    amount=venue_fee_cents,
                    currency="usd",
                    customer=venue_settings["stripe_customer_id"],
                    payment_method=venue_settings["stripe_payment_method_id"],
                    # 2026-11-20: the rails a venue is allowed to SET UP must be
                    # the rails we can CHARGE. Omitting this defaulted the
                    # intent to card-only, so an attached bank account was
                    # refused: "The PaymentMethod provided (us_bank_account) is
                    # not allowed for this PaymentIntent." Returns ["card"]
                    # when ACH is off, which is Stripe's own default.
                    payment_method_types=ach.payment_method_types(db),
                    off_session=True,
                    confirm=True,
                    idempotency_key=f"gig_{slot['gig_id']}_slot_{slot_id}_cancel_fee",
                    metadata={
                        "gig_id": str(slot["gig_id"]),
                        "slot_id": str(slot_id),
                        "type": "slot_payment_cancellation_platform_fee",
                        "platform": "gigsfill"
                    },
                    description=f"GigsFill platform fee — Gig #{slot['gig_id']} slot #{slot_id} (payment cancelled by venue)",
                    **_fee_descriptor_kwargs(db, slot["gig_id"]),
                )
                platform_fee_pi_id = pi.id
            except Exception as e:
                logging.error(f"[CancelSlotPayment] Platform fee charge failed for gig {slot['gig_id']} slot {slot_id}: {e}")
                fee_charge_error = str(e)[:160]

    # Mark the child cancelled. The audit note suffix carries the
    # money picture as of cancel time — invaluable when reconciling
    # post-hoc. For door deals we record BOTH the cancelled amount
    # and the underlying terms so the audit trail distinguishes
    # "cancelled the settled $20" from "cancelled the $10 guarantee
    # floor while never settling."
    _settled_door = db.execute(
        text("""SELECT deal_type, guarantee_cents, door_pct,
                       door_receipts_cents, settled_pay_cents, settled_at
                FROM gig_slots WHERE id = :sid"""),
        {"sid": slot_id}
    ).mappings().first()
    _audit_money = f"amount={int(txn.get('amount_cents') or 0)}c fee={venue_fee_cents}c"
    if _settled_door and (_settled_door.get("deal_type") or "").lower() == "door":
        _g = int(_settled_door.get("guarantee_cents") or 0)
        _p = int(_settled_door.get("door_pct") or 0)
        if _settled_door.get("settled_at"):
            _r = int(_settled_door.get("door_receipts_cents") or 0)
            _audit_money += f" door[settled g={_g}c +{_p}% receipts={_r}c]"
        else:
            _audit_money += f" door[unsettled g={_g}c +{_p}%]"
    db.execute(
        text("""UPDATE transactions SET
                  status = 'payment_cancelled',
                  cancel_reason = :reason,
                  cancelled_at = :now,
                  platform_fee_charged_cents = :fee,
                  stripe_payment_intent_id = COALESCE(:pi_id, stripe_payment_intent_id),
                  notes = COALESCE(notes, '') || :note_suffix
                WHERE id = :tid"""),
        {"reason": reason, "now": utcnow_naive().isoformat(),
         "fee": venue_fee_cents, "pi_id": platform_fee_pi_id,
         "note_suffix": f" [slot-cancelled by user {user.id}: {reason[:80]} {_audit_money}]",
         "tid": txn["id"]}
    )
    # Also log so ops can grep across cancellations without parsing
    # the notes string.
    logging.getLogger("gigsfill.slot_cancel").info(
        "[SLOT_CANCEL] gig=%s slot=%s artist=%s by_user=%s %s reason=%r",
        slot["gig_id"], slot_id, slot["artist_id"], user.id,
        _audit_money, reason[:120]
    )

    # Redistribute fees among remaining LIVE children + rewrite
    # parent venue_charge total. _recompute filters out
    # 'payment_cancelled' rows so the cancelled slot drops out
    # cleanly. If ALL children are now cancelled, _recompute is a
    # no-op (no live children) — mark parent cancelled directly.
    try:
        from backend.routes.gigs import _recompute_gig_fees
        _recompute_gig_fees(db, slot["gig_id"])
    except Exception as _e:
        logging.warning(f"[CancelSlotPayment] _recompute_gig_fees failed for gig {slot['gig_id']}: {_e}")
    _live_count = db.execute(
        text("""SELECT COUNT(*) FROM transactions
                WHERE gig_id = :gid AND transaction_type = 'artist_payout'
                  AND status NOT IN ('payment_cancelled')"""),
        {"gid": slot["gig_id"]}
    ).scalar() or 0
    if _live_count == 0:
        db.execute(
            text("""UPDATE transactions SET status='payment_cancelled',
                       cancel_reason=:reason, cancelled_at=:now
                    WHERE gig_id=:gid AND transaction_type='venue_charge'
                      AND status = 'scheduled'"""),
            {"reason": "All slots cancelled", "now": utcnow_naive().isoformat(),
             "gid": slot["gig_id"]}
        )

    # Notifications — venue + cancelled artist.
    gig_label = slot.get("gig_title") or str(slot.get("gig_date") or "a gig")
    venue_name = slot.get("venue_name") or "Venue"
    artist_name = slot.get("artist_name") or "Artist"
    _nsvc_sc.create_notification(
        db, user.id, 'payment_cancelled', 'Payment Cancelled',
        f"You cancelled payment to {artist_name} "
        f"(Slot {slot['slot_number']}) for {gig_label}. Platform fee of "
        f"${venue_fee_cents/100:.2f} charged.",
        gig_id=slot["gig_id"], venue_id=venue_id, artist_id=slot["artist_id"],
        entity_type='venue', entity_id=venue_id)
    # ...and the SAME news to the rest of the venue's team, in
    # the third person (2026-11-24). The row above is a receipt
    # addressed to whoever acted; this is for everybody else on
    # the venue, who are "all one in the same" and must see a
    # payment change on their own calendar.
    #
    # Both ids are `user.id`, whoever pressed the button --
    # not `venues.user_id` (2026-11-30): a receipt addressed to
    # the owner tells the owner they did something a manager
    # did, and leaves the manager with the third-person row.
    # See `cancel_gig_payment` for the long version.
    try:
        _nsvc_sc.notify_venue_team(
            db, venue_id, 'payment_update', 'Payment Updated',
            f"Payment to {artist_name} (Slot {slot['slot_number']}) for {gig_label} was cancelled. Platform fee of ${venue_fee_cents/100:.2f} charged.",
            gig_id=slot["gig_id"], artist_id=slot["artist_id"],
            exclude_user_id=user.id)
    except Exception as _tne:
        logger.warning(f"[PAYMENT] team notify skipped: {_tne}")
    # The whole ACT, not just whoever registered it (2026-11-30) --
    # the artist-side half of the 2026-11-24 Wolfe Canyon finding,
    # where the row went to `artists.user_id` alone and a bandmate on
    # the act saw nothing. Note the asymmetry with the venue rows
    # above and why it is not an oversight: those are a RECEIPT
    # addressed to whoever acted (a sentence opening "You ..."), so they keep a
    # single INSERT plus a third-person fan-out. This sentence is the
    # venue's action described TO the act, which reads correctly to
    # every member, so it needs no twin and no `exclude_user_id`.
    # Wrapped because the money has already moved by this line: a
    # notification that raises here rolls the recorded payment change
    # back and leaves the Stripe side standing -- the disaster the
    # 2026-08-08 note in `reinstate_gig_payment` describes.
    try:
        _nsvc_sc.notify_artist_team(
            db, slot["artist_id"], 'payment_cancelled', 'Payment Cancelled',
            f"{venue_name} has cancelled your payment for {gig_label} (Slot {slot['slot_number']}). Reason: {reason}. Please contact the venue directly.",
            gig_id=slot["gig_id"], venue_id=venue_id)
    except Exception as _ane:
        logger.warning(f"[PAYMENT] artist notify skipped: {_ane}")
    db.commit()

    # Emails to both parties — parity with cancel_gig_payment.
    try:
        from backend.email_service import EmailService
        email_svc = EmailService(db)

        def _get_user_emails(entity_type, entity_id):
            if entity_type == 'venue':
                rows = db.execute(text("""
                    SELECT u.email FROM users u JOIN venues v ON v.user_id = u.id WHERE v.id = :eid
                    UNION SELECT u.email FROM users u JOIN entity_users eu ON u.id = eu.user_id
                    WHERE eu.entity_type = 'venue' AND eu.entity_id = :eid
                """), {"eid": entity_id}).mappings().all()
            else:
                rows = db.execute(text("""
                    SELECT u.email FROM users u JOIN artists a ON a.user_id = u.id WHERE a.id = :eid
                    UNION SELECT u.email FROM users u JOIN entity_users eu ON u.id = eu.user_id
                    WHERE eu.entity_type = 'artist' AND eu.entity_id = :eid
                """), {"eid": entity_id}).mappings().all()
            return [r["email"] for r in rows if r.get("email")]

        gig_date_str = str(slot.get("gig_date") or "")
        slot_label = f"Slot {slot['slot_number']}"
        amount_str = f"${int(txn.get('amount_cents') or 0) / 100:.2f}"
        fee_str = f"${venue_fee_cents/100:.2f}"
        fee_note = (
            f"<p>⚠️ <strong>Note:</strong> Stripe could not charge your card for the platform fee "
            f"({fee_str}). Reason: {fee_charge_error}. GigsFill staff will reach out to resolve.</p>"
            if fee_charge_error else
            f"<p>The GigsFill platform fee of <strong>{fee_str}</strong> has been charged to your card on file.</p>"
        )
        venue_html = f"""<p>This confirms that you have cancelled the artist payment for the following slot:</p>
            <p><strong>Gig:</strong> {gig_label}<br>
            <strong>Date:</strong> {gig_date_str}<br>
            <strong>Slot:</strong> {slot_label} — {artist_name}<br>
            <strong>Amount cancelled:</strong> {amount_str}</p>
            <p><strong>Your reason:</strong> {reason}</p>
            {fee_note}
            <p style="font-size:12px;color:#666;margin-top:18px;border-top:1px solid #eee;padding-top:10px;">
            <em>Disclaimer: Payment disputes are between the venue and artist. GigsFill is not
            involved in resolving disputes and is not responsible for the outcome.</em></p>
            <p>— The GigsFill Team</p>"""
        artist_html = f"""<p>We're writing to let you know that <strong>{venue_name}</strong> has cancelled the payment for your gig slot:</p>
            <p><strong>Gig:</strong> {gig_label}<br>
            <strong>Date:</strong> {gig_date_str}<br>
            <strong>Slot:</strong> {slot_label}<br>
            <strong>Amount:</strong> {amount_str}</p>
            <p><strong>Venue's reason:</strong> <em>{reason}</em></p>
            <p>Please contact the venue directly to resolve this. GigsFill is not a party to
            payment disputes.</p>
            <p>— The GigsFill Team</p>"""
        subject_venue = f"Slot payment cancelled — {gig_label}"
        subject_artist = f"{venue_name} cancelled your payment — {gig_label}"
        for em in _get_user_emails('venue', venue_id):
            try: email_svc._send_raw_email(em, subject_venue, venue_html)
            except Exception: pass
        for em in _get_user_emails('artist', slot["artist_id"]):
            try: email_svc._send_raw_email(em, subject_artist, artist_html)
            except Exception: pass
    except Exception as _ee:
        logging.error(f"[CancelSlotPayment] Email dispatch error: {_ee}")

    return {
        "ok": True,
        "slot_id": slot_id,
        "slot_number": slot["slot_number"],
        "artist_name": artist_name,
        "platform_fee_charged": venue_fee_cents if not fee_charge_error else 0,
        "platform_fee_pi_id": platform_fee_pi_id,
        "fee_charge_error": fee_charge_error,
        "remaining_live_children": _live_count,
    }


@router.post("/api/stripe/reinstate-slot-payment")
def reinstate_slot_payment(data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    """Reverse a per-slot cancel done via /api/stripe/cancel-slot-payment.

    Body: {slot_id: int}

    Safe-only within the pre-5pm window — the parent venue_charge
    must still be 'scheduled'. If the parent has already
    been charged (the rest of the gig has already paid), the venue
    needs to use Admin → Payments to manually reinstate via the
    full charge+transfer flow.

    Behavior:
      - Refund the platform fee that was collected at cancel time.
      - Flip the child txn back to 'scheduled' and clear cancel_reason,
        cancelled_at, platform_fee_charged_cents.
      - Call _recompute_gig_fees so the parent venue_charge total
        and fee distribution restore to "this slot is paying again."
      - Notifications + emails to venue + reinstated artist.
    """
    stripe_mod, keys = init_stripe(db)
    slot_id = data.get("slot_id")
    if not slot_id:
        raise HTTPException(400, "Missing slot_id")

    # Look up the slot and the cancelled child txn.
    slot = db.execute(
        text("""SELECT gs.id, gs.gig_id, gs.slot_number, gs.artist_id,
                       g.venue_id, g.date as gig_date, g.title as gig_title,
                       v.venue_name, a.name as artist_name
                FROM gig_slots gs
                JOIN gigs g ON g.id = gs.gig_id
                JOIN venues v ON v.id = g.venue_id
                LEFT JOIN artists a ON a.id = gs.artist_id
                WHERE gs.id = :sid"""),
        {"sid": slot_id}
    ).mappings().first()
    if not slot:
        raise HTTPException(404, "Slot not found")
    if not slot.get("artist_id"):
        raise HTTPException(400, "Slot has no artist to reinstate")

    venue_id = slot["venue_id"]
    venue_check = db.execute(
        text("""SELECT 1 FROM venues v WHERE v.id = :vid AND (
            v.user_id = :uid OR EXISTS (
                SELECT 1 FROM entity_users eu WHERE eu.entity_type='venue' AND eu.entity_id=v.id AND eu.user_id=:uid
            ))"""),
        {"vid": venue_id, "uid": user.id}
    ).first()
    if not venue_check:
        raise HTTPException(403, "Not authorized")

    # Find the cancelled child for this slot. Prefer transactions.slot_id
    # FK; legacy rows fall back to notes-LIKE.
    #
    # Audit fix (Jun 2026): drop the `OR notes NOT LIKE 'Slot %'` fallback —
    # on a multi-slot gig with multiple legacy cancelled rows for the same
    # artist (both slot_id=NULL, neither note mentioning a slot), the
    # ORDER BY id DESC LIMIT 1 would silently reinstate whichever row was
    # most recent instead of the one the venue clicked. The narrowed query
    # still catches: (a) new-format rows via slot_id FK, and (b) legacy
    # rows whose notes explicitly name the slot. Legacy rows with no
    # disambiguator are refused — admin must reinstate those manually.
    txn = db.execute(
        text("""SELECT id, amount_cents, commission_cents, platform_fee_charged_cents,
                       stripe_payment_intent_id, notes
                FROM transactions
                WHERE gig_id = :gid AND artist_id = :aid
                  AND status = 'payment_cancelled'
                  AND (transaction_type IS NULL
                       OR transaction_type IN ('artist_payout', 'single'))
                  AND (
                    slot_id = :sid
                    OR (slot_id IS NULL
                        AND (notes LIKE :slot_like OR notes LIKE :slot_like_mid))
                  )
                ORDER BY id DESC LIMIT 1"""),
        {"gid": slot["gig_id"], "aid": slot["artist_id"],
         "sid": int(slot_id),
         "slot_like": f"Slot {int(slot_id)}%",
         "slot_like_mid": f"%Slot {int(slot_id)} %"}
    ).mappings().first()
    if not txn:
        raise HTTPException(400, "No cancelled payment found for this slot.")
    txn = dict(txn)

    # Pre-5pm gate — parent must still be cancellable / live for the
    # scheduler to pick it up. After the parent fires we can't just
    # rewind the books; admin has to manually charge.
    parent = db.execute(
        text("""SELECT id, status FROM transactions
                WHERE gig_id = :gid AND transaction_type = 'venue_charge'
                ORDER BY id DESC LIMIT 1"""),
        {"gid": slot["gig_id"]}
    ).mappings().first()
    if not parent:
        raise HTTPException(400, "Parent venue charge missing — admin reinstate required.")
    if parent["status"] not in ("scheduled", "payment_cancelled"):
        raise HTTPException(400,
            f"Parent has been charged (status='{parent['status']}'). "
            "Use Admin → Payments to reinstate this slot manually.")

    # Refund the cancellation platform fee if we charged one.
    refund_id = None
    refund_error = None
    fee_to_refund = int(txn.get("platform_fee_charged_cents") or 0)
    # Test Mode removed (Jul 1 2026) — always live.
    if fee_to_refund > 0 and txn.get("stripe_payment_intent_id"):
        try:
            refund = stripe_mod.Refund.create(
                payment_intent=txn["stripe_payment_intent_id"],
                amount=fee_to_refund,
                metadata={
                    "gig_id": str(slot["gig_id"]),
                    "slot_id": str(slot_id),
                    "type": "slot_reinstate_fee_refund",
                    "platform": "gigsfill"
                },
                # Audit fix (Jul 2026 full-site audit — M-H1): every
                # other Stripe write in this file has a deterministic
                # idempotency key; this one did not. On network retry
                # / double-clicked "Reinstate" the endpoint re-entered
                # and refunded the cancel fee twice. Slot+fee-scoped
                # key so retries fold together but a re-cancel →
                # reinstate cycle at a DIFFERENT fee amount gets its
                # own key.
                idempotency_key=f"reinstate_slot_{slot_id}_fee_refund_{fee_to_refund}",
            )
            refund_id = refund.id
        except Exception as e:
            logging.error(f"[ReinstateSlotPayment] Refund failed for gig {slot['gig_id']} slot {slot_id}: {e}")
            refund_error = str(e)[:160]

    # Flip the child back to scheduled. Clear cancel fields so the
    # row reads as "live again" everywhere. Keep amount_cents — it's
    # the original pre-cancel value; recompute uses it.
    db.execute(
        text("""UPDATE transactions SET
                  status = 'scheduled',
                  cancel_reason = NULL,
                  cancelled_at = NULL,
                  platform_fee_charged_cents = 0,
                  notes = COALESCE(notes, '') || :note_suffix
                WHERE id = :tid"""),
        {"note_suffix": f" [slot-reinstated by user {user.id}; refund={refund_id or 'none'}]",
         "tid": txn["id"]}
    )

    # If the parent was also cancelled (all-children-cancelled cleanup
    # in cancel_slot_payment), flip it back to scheduled so the
    # scheduler picks it up.
    if parent["status"] == 'payment_cancelled':
        db.execute(
            text("""UPDATE transactions SET status='scheduled',
                       cancel_reason=NULL, cancelled_at=NULL
                    WHERE id=:pid"""),
            {"pid": parent["id"]}
        )

    # Re-rate the gig fees now that this child is back in the mix.
    try:
        from backend.routes.gigs import _recompute_gig_fees
        _recompute_gig_fees(db, slot["gig_id"])
    except Exception as _e:
        logging.warning(f"[ReinstateSlotPayment] _recompute_gig_fees failed: {_e}")

    # Notifications.
    gig_label = slot.get("gig_title") or str(slot.get("gig_date") or "a gig")
    venue_name = slot.get("venue_name") or "Venue"
    artist_name = slot.get("artist_name") or "Artist"
    refund_note = (f" Refund of ${fee_to_refund/100:.2f} for the cancellation fee {('processed' if refund_id else 'failed — admin will follow up')}." if fee_to_refund > 0 else "")
    _nsvc_sc.create_notification(
        db, user.id, 'payment_reinstated', 'Payment Reinstated',
        f"You reinstated payment to {artist_name} "
        f"(Slot {slot['slot_number']}) for {gig_label}.{refund_note}",
        gig_id=slot["gig_id"], venue_id=venue_id, artist_id=slot["artist_id"],
        entity_type='venue', entity_id=venue_id)
    # ...and the SAME news to the rest of the venue's team, in
    # the third person (2026-11-24). The row above is a receipt
    # addressed to whoever acted; this is for everybody else on
    # the venue, who are "all one in the same" and must see a
    # payment change on their own calendar.
    #
    # Both ids are `user.id`, whoever pressed the button --
    # not `venues.user_id` (2026-11-30): a receipt addressed to
    # the owner tells the owner they did something a manager
    # did, and leaves the manager with the third-person row.
    # See `cancel_gig_payment` for the long version.
    try:
        _nsvc_sc.notify_venue_team(
            db, venue_id, 'payment_update', 'Payment Updated',
            f"Payment to {artist_name} (Slot {slot['slot_number']}) for {gig_label} was reinstated.{refund_note}",
            gig_id=slot["gig_id"], artist_id=slot["artist_id"],
            exclude_user_id=user.id)
    except Exception as _tne:
        logger.warning(f"[PAYMENT] team notify skipped: {_tne}")
    # The whole ACT, not just whoever registered it (2026-11-30) --
    # the artist-side half of the 2026-11-24 Wolfe Canyon finding,
    # where the row went to `artists.user_id` alone and a bandmate on
    # the act saw nothing. Note the asymmetry with the venue rows
    # above and why it is not an oversight: those are a RECEIPT
    # addressed to whoever acted (a sentence opening "You ..."), so they keep a
    # single INSERT plus a third-person fan-out. This sentence is the
    # venue's action described TO the act, which reads correctly to
    # every member, so it needs no twin and no `exclude_user_id`.
    # Wrapped because the money has already moved by this line: a
    # notification that raises here rolls the recorded payment change
    # back and leaves the Stripe side standing -- the disaster the
    # 2026-08-08 note in `reinstate_gig_payment` describes.
    try:
        _nsvc_sc.notify_artist_team(
            db, slot["artist_id"], 'payment_reinstated', 'Payment Reinstated',
            f"{venue_name} reinstated your payment for {gig_label} (Slot {slot['slot_number']}). You'll be paid as originally scheduled.",
            gig_id=slot["gig_id"], venue_id=venue_id)
    except Exception as _ane:
        logger.warning(f"[PAYMENT] artist notify skipped: {_ane}")
    db.commit()
    return {
        "ok": True,
        "slot_id": slot_id,
        "slot_number": slot["slot_number"],
        "artist_name": artist_name,
        "refund_id": refund_id,
        "refund_error": refund_error,
        "fee_refunded_cents": fee_to_refund if refund_id else 0,
    }


@router.post("/api/stripe/reinstate-gig-payment")
def reinstate_gig_payment(data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    """
    Venue reinstates a previously cancelled payment.
    - Charges venue for gig pay (artist amount) ONLY — platform fee already collected
    - Transfers to artist
    - Updates transaction to 'paid'
    """
    stripe_mod, keys = init_stripe(db)
    txn_id = data.get("transaction_id")
    
    if not txn_id:
        raise HTTPException(400, "Missing transaction_id")
    
    txn = db.execute(
        text("""
            SELECT t.*, g.venue_id, g.date as gig_date, g.title as gig_title,
                   v.venue_name, a.name as artist_name, a.id as aid
            FROM transactions t
            JOIN gigs g ON t.gig_id = g.id
            JOIN venues v ON g.venue_id = v.id
            LEFT JOIN artists a ON a.id = COALESCE(t.artist_id, g.artist_id)
            WHERE t.id = :tid AND t.status = 'payment_cancelled'
        """),
        {"tid": txn_id}
    ).mappings().first()
    
    if not txn:
        raise HTTPException(404, "No cancelled payment found")
    txn = dict(txn)

    # 2026-08-08 audit fix (finding #2): reject reinstate on a
    # multi-slot venue_charge parent. On a multi-slot gig, the parent
    # venue_charge row has artist_id=NULL and its gig has gigs.artist_id=NULL
    # (artists live on gig_slots, not the parent). If we fall through
    # to the charge below, aid=COALESCE(t.artist_id, g.artist_id)=NULL,
    # Stripe charges the card, but the Transfer.create is silently
    # skipped (entity_id=NULL matches no artist_settings) AND the
    # notification INSERT with user_id=NULL raises IntegrityError,
    # rolling back the DB while leaving the Stripe charge intact.
    # The correct reinstate path for multi-slot gigs is per-slot via
    # /api/stripe/reinstate-slot-payment — refuse here and tell the
    # venue what to do.
    is_venue_charge_parent = (
        (txn.get("transaction_type") == "venue_charge")
        and (txn.get("parent_transaction_id") is None)
    )
    if is_venue_charge_parent:
        raise HTTPException(
            400,
            "This is a multi-slot gig's parent payment record — reinstate "
            "each slot individually from the Payments panel."
        )

    # 2026-08-08 audit fix (finding #2, defense-in-depth): even in the
    # single-artist branch, refuse to proceed if we somehow lack an
    # artist to transfer to. Without this guard, a bad row shape (data
    # migration leftover, cancelled artist row, etc.) would charge the
    # venue and orphan the funds on the platform balance.
    aid = txn.get("aid") or txn.get("artist_id")
    if not aid:
        raise HTTPException(
            400,
            "Cannot reinstate payment: no artist recipient on this transaction."
        )

    venue_id = txn["venue_id"]
    venue_check = db.execute(
        text("""SELECT 1 FROM venues v WHERE v.id = :vid AND (
            v.user_id = :uid OR EXISTS (
                SELECT 1 FROM entity_users eu WHERE eu.entity_type='venue' AND eu.entity_id=v.id AND eu.user_id=:uid
            ))"""),
        {"vid": venue_id, "uid": user.id}
    ).first()
    if not venue_check:
        raise HTTPException(403, "Not authorized")
    
    # Effective pay: use venue's preferred-artist pay override (My Artists) if higher than stored amount.
    # Only apply override when relationship is 'approved'.
    amount_cents = txn.get("amount_cents") or 0
    override_row = db.execute(
        text("SELECT pay_dollars_override, pay_cents_override FROM preferred_artists WHERE venue_id = :vid AND artist_id = :aid AND status = 'approved'"),
        {"vid": venue_id, "aid": aid}
    ).mappings().first()
    if override_row and override_row.get("pay_dollars_override") is not None:
        override_pay = float(override_row["pay_dollars_override"]) + float(override_row.get("pay_cents_override") or 0) / 100
        override_cents = int(round(override_pay * 100))
        if override_cents > amount_cents:
            amount_cents = override_cents
    # Recalculate fees from current Admin platform settings (Platform Fee & Payout Schedule)
    settings = {}
    for r in db.execute(text("SELECT setting_key, setting_value FROM platform_settings WHERE setting_key IN ('platform_fee_venue_percent', 'platform_fee_artist_percent', 'platform_fee_percent', 'platform_fee_split', 'platform_min_fee', 'platform_max_fee', 'platform_fee_tiers', 'platform_fee_min_margin', 'stripe_processing_fee_percent', 'stripe_per_transaction_fee', 'stripe_connect_fee_percent', 'stripe_connect_per_payout_fee')")).fetchall():
        settings[r[0]] = r[1]
    fee_split = settings.get('platform_fee_split', 'split')
    from backend.services import platform_fees
    # Same single entry point as the booking path, so settle cannot price a
    # gig differently from how it was booked. No per-venue override is read
    # here — this path recomputes from platform settings only.
    total_fee_cents = platform_fees.gross_fee_cents(amount_cents, settings)
    _vp, _ap = platform_fees.resolve_percents(settings)
    venue_fee_cents, artist_fee_cents = platform_fees.split_total(
        total_fee_cents, _vp, _ap)
    venue_charge_cents = amount_cents + venue_fee_cents
    artist_payout_cents = amount_cents - artist_fee_cents

    # Charge venue: full venue_charge minus any platform fee already collected at cancel
    already_charged = txn.get("platform_fee_charged_cents") or 0
    reinstate_charge_cents = venue_charge_cents - already_charged
    
    # Test Mode removed (Jul 1 2026) — always live.
    payment_intent_id = None

    if reinstate_charge_cents > 0:
        venue_settings = db.execute(
            text("SELECT stripe_customer_id, stripe_payment_method_id FROM entity_payment_settings WHERE entity_type = 'venue' AND entity_id = :vid"),
            {"vid": venue_id}
        ).mappings().first()
        
        if not venue_settings or not venue_settings.get("stripe_payment_method_id"):
            raise HTTPException(400, "No payment card on file")
        
        try:
            # Idempotency key on the reinstatement charge — guards against
            # the venue accidentally being charged twice if the request is
            # retried after a network blip.
            pi = stripe_mod.PaymentIntent.create(
                amount=reinstate_charge_cents,
                currency="usd",
                customer=venue_settings["stripe_customer_id"],
                payment_method=venue_settings["stripe_payment_method_id"],
                # See services/ach.payment_method_types (2026-11-20).
                payment_method_types=ach.payment_method_types(db),
                off_session=True,
                confirm=True,
                idempotency_key=f"txn_{txn['id']}_reinstate",
                metadata={
                    "gig_id": str(txn["gig_id"]),
                    "type": "payment_reinstatement",
                    "platform": "gigsfill"
                },
                description=f"GigsFill Gig #{txn['gig_id']} - reinstated payment",
                **_descriptor_kwargs(statement_descriptor.for_gig_charge(
                    txn.get("gig_date"), txn.get("artist_name"))),
            )
            payment_intent_id = pi.id
        except Exception as e:
            logger.error(f"Card charge failed: {e}"); raise HTTPException(402, "Card charge failed. Please check your payment method.")

    # Pull the charge_id for source_transaction on the Connect transfer.
    # Without source_transaction, Stripe treats the artist's incoming funds
    # as immediately available and the artist's bank receives them before
    # the venue's card payment has finished settling (~3 business days),
    # leaving the platform exposed if the venue then chargebacks.
    # Mirrors the scheduler pattern at payout_scheduler.py:946-947.
    reinstate_charge_id = None
    if payment_intent_id:
        try:
            _pi_obj = stripe_mod.PaymentIntent.retrieve(payment_intent_id)
            _latest = getattr(_pi_obj, "latest_charge", None)
            if _latest:
                reinstate_charge_id = _latest if isinstance(_latest, str) else getattr(_latest, "id", None)
        except Exception as _pe:
            logger.warning(f"[ReinstatePayment] charge_id retrieve failed for pi={payment_intent_id}: {_pe}")

    # Transfer to artist
    transfer_id = None
    artist_settings = db.execute(
        text("""SELECT eps.stripe_connect_account_id, eps.stripe_connect_onboarding_complete
            FROM entity_payment_settings eps WHERE eps.entity_type = 'artist' AND eps.entity_id = :aid"""),
        {"aid": aid}
    ).mappings().first()

    if artist_settings and artist_settings.get("stripe_connect_account_id") and artist_settings.get("stripe_connect_onboarding_complete"):
        try:
            # Audit fix (Jun 2026): idempotency_key prevents a network
            # retry from paying the artist twice. source_transaction
            # links the transfer to the just-completed reinstate
            # charge so funds are gated on the parent settling.
            _transfer_kwargs = dict(
                amount=artist_payout_cents,
                currency="usd",
                destination=artist_settings["stripe_connect_account_id"],
                metadata={
                    "gig_id": str(txn["gig_id"]),
                    "transaction_id": str(txn_id),
                    "type": "reinstated_payment",
                    "platform": "gigsfill"
                },
                description=f"GigsFill Gig #{txn['gig_id']} - reinstated payout"
            )
            if reinstate_charge_id:
                _transfer_kwargs["source_transaction"] = reinstate_charge_id
            transfer = stripe_mod.Transfer.create(
                idempotency_key=f"reinstate_{txn_id}_transfer",
                **_transfer_kwargs,
            )
            transfer_id = transfer.id
        except Exception as e:
            logging.error(f"[ReinstatePayment] Transfer failed: {e}")

    # 'transferred' = Stripe accepted the transfer, awaiting bank settle.
    # 'paid' is reserved for "money landed in the artist's bank" and is
    # set by payout_scheduler's transfer-poll loop, NOT here.
    # Test Mode removed (Jul 1 2026).
    new_status = 'transferred' if transfer_id else 'charged'
    db.execute(
        text("""UPDATE transactions SET 
            status = :status,
            venue_charge_cents = :venue_charge,
            artist_payout_cents = :artist_payout,
            commission_cents = :commission,
            stripe_payment_intent_id = COALESCE(:pi_id, stripe_payment_intent_id),
            stripe_transfer_id = :xfer_id,
            processed_at = :now,
            notes = :notes
        WHERE id = :tid"""),
        {
            "status": new_status,
            "venue_charge": venue_charge_cents,
            "artist_payout": artist_payout_cents,
            "commission": total_fee_cents,
            "pi_id": payment_intent_id,
            "xfer_id": transfer_id,
            "now": utcnow_naive().isoformat(),
            "notes": f"Payment reinstated by venue after earlier cancellation.",
            "tid": txn_id
        }
    )

    # Audit fix (Jun 2026): accrue affiliate commission on the reinstated
    # charge. The original cancel called clawback_affiliate_earnings —
    # without this re-accrual the inviting artist permanently lost their
    # commission when the venue restored the booking. Mirrors the
    # scheduler's transfer-success path at payout_scheduler.py:962-968.
    if new_status == 'transferred':
        try:
            from backend.routes.affiliate import accrue_affiliate_earnings
            accrue_affiliate_earnings(db, txn_id)
        except Exception as _ae:
            logger.warning(f"[ReinstatePayment] affiliate accrual failed for txn {txn_id}: {_ae}")

    # Notifications
    gig_label = txn.get("gig_title") or str(txn.get("gig_date") or "a gig")
    venue_name = txn.get("venue_name") or "Venue"
    artist_name = txn.get("artist_name") or "Artist"
    artist_payout = f"${artist_payout_cents/100:.2f}"
    
    _nsvc_sc.create_notification(
        db, user.id, 'payment_reinstated', 'Payment Reinstated',
        f"You reinstated payment of {artist_payout} to {artist_name} for "
        f"{gig_label}. The charge has been processed.",
        gig_id=txn["gig_id"], venue_id=venue_id, artist_id=txn.get("aid"),
        entity_type='venue', entity_id=venue_id)
    # ...and the SAME news to the rest of the venue's team, in
    # the third person (2026-11-24). The row above is a receipt
    # addressed to whoever acted; this is for everybody else on
    # the venue, who are "all one in the same" and must see a
    # payment change on their own calendar.
    #
    # Both ids are `user.id`, whoever pressed the button --
    # not `venues.user_id` (2026-11-30): a receipt addressed to
    # the owner tells the owner they did something a manager
    # did, and leaves the manager with the third-person row.
    # See `cancel_gig_payment` for the long version.
    try:
        _nsvc_sc.notify_venue_team(
            db, venue_id, 'payment_update', 'Payment Updated',
            f"Payment of {artist_payout} to {artist_name} for {gig_label} has been processed.",
            gig_id=txn["gig_id"], artist_id=txn.get("aid"),
            exclude_user_id=user.id)
    except Exception as _tne:
        logger.warning(f"[PAYMENT] team notify skipped: {_tne}")
    
    # The whole ACT, not just whoever registered it (2026-11-30) --
    # the artist-side half of the 2026-11-24 Wolfe Canyon finding,
    # where the row went to `artists.user_id` alone and a bandmate on
    # the act saw nothing. Note the asymmetry with the venue rows
    # above and why it is not an oversight: those are a RECEIPT
    # addressed to whoever acted (a sentence opening "You ..."), so they keep a
    # single INSERT plus a third-person fan-out. This sentence is the
    # venue's action described TO the act, which reads correctly to
    # every member, so it needs no twin and no `exclude_user_id`.
    # Wrapped because the money has already moved by this line: a
    # notification that raises here rolls the recorded payment change
    # back and leaves the Stripe side standing -- the disaster the
    # 2026-08-08 note in `reinstate_gig_payment` describes.
    try:
        _nsvc_sc.notify_artist_team(
            db, aid, 'payment_reinstated', 'Payment Received!',
            f"{venue_name} has reinstated your payment of {artist_payout} for {gig_label}.",
            gig_id=txn["gig_id"], venue_id=venue_id)
    except Exception as _ane:
        logger.warning(f"[PAYMENT] artist notify skipped: {_ane}")
    
    db.commit()
    
    # Send emails
    try:
        from backend.email_service import EmailService
        email_svc = EmailService(db)
        
        def _get_emails(entity_type, entity_id):
            if entity_type == 'venue':
                rows = db.execute(text("""
                    SELECT u.email FROM users u JOIN venues v ON v.user_id = u.id WHERE v.id = :eid
                    UNION SELECT u.email FROM users u JOIN entity_users eu ON u.id = eu.user_id
                    WHERE eu.entity_type = 'venue' AND eu.entity_id = :eid
                """), {"eid": entity_id}).mappings().all()
            else:
                rows = db.execute(text("""
                    SELECT u.email FROM users u JOIN artists a ON a.user_id = u.id WHERE a.id = :eid
                    UNION SELECT u.email FROM users u JOIN entity_users eu ON u.id = eu.user_id
                    WHERE eu.entity_type = 'artist' AND eu.entity_id = :eid
                """), {"eid": entity_id}).mappings().all()
            return [dict(r) for r in rows]
        
        for au in _get_emails('artist', txn.get("aid")):
            try:
                email_svc._send_raw_email(au["email"], 
                    f"Payment Received — {gig_label}",
                    f"""<p>Great news! <strong>{venue_name}</strong> has reinstated your payment for:</p>
                    <p><strong>Gig:</strong> {gig_label}<br>
                    <strong>Date:</strong> {txn.get('gig_date')}<br>
                    <strong>Payout:</strong> <span style="color:#10b981;font-size:18px;font-weight:700;">{artist_payout}</span></p>
                    <p>The funds will appear in your connected Stripe account shortly.</p>
                    <p>— The GigsFill Team</p>""")
            except Exception:
                pass
    except Exception as e:
        logging.error(f"[ReinstatePayment] Email error: {e}")
    
    return {
        "ok": True,
        "status": new_status,
        "artist_payout": artist_payout_cents,
        "charged": reinstate_charge_cents
    }


@router.get("/api/stripe/gig/{gig_id}/transaction-status")
def get_gig_transaction_status(gig_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Get the transaction status for a gig (for cancel payment button visibility).

    Now multi-slot aware:
      - Prefers the parent venue_charge row's status + scheduled_process_at
        for the "deadline" question (all children fire on the same tick).
      - Adds `cancellable_count`: how many artist_payout children are still
        in 'scheduled' state (i.e. cancel button has work to do).
        0 → frontend hides the button entirely.

    2026-11-18 audit: gated. It took `gig_id` off the path and asked only for
    a session, and what it answers is money -- the charge amount, the status,
    the free-text cancel reason somebody typed, and the minute the sweep
    fires. Every caller is a venue page (`venue.create-gigs.js`, three of
    them) deciding whether to show Cancel Payment, so the gate is the
    venue's: owner or staff, via `entity_users`. The artist's side of the
    same money is `/api/stripe/artist/{id}/transactions`, which has always
    been gated on the act.

    A gig that does not exist answers the same "nothing scheduled" as a gig
    with no transaction, rather than 404 -- it is the same answer the caller
    already handles, and it tells a stranger nothing about which ids exist.
    """
    _row = db.execute(
        text("SELECT venue_id FROM gigs WHERE id = :gid"), {"gid": gig_id}
    ).mappings().first()
    if not _row:
        return {"has_transaction": False, "cancellable_count": 0}
    from backend.utils import check_venue_access
    check_venue_access(db, int(_row["venue_id"]), user.id)

    # Parent venue_charge: drives the deadline + already-cancelled banner.
    parent = db.execute(
        text("""SELECT id, status, scheduled_process_at, amount_cents, cancel_reason
                FROM transactions
                WHERE gig_id = :gid AND transaction_type = 'venue_charge'
                ORDER BY id DESC LIMIT 1"""),
        {"gid": gig_id}
    ).mappings().first()
    # Legacy single-slot / pre-split rows: fall back to "any txn for this
    # gig" so we don't regress on old rows that don't carry transaction_type.
    if not parent:
        parent = db.execute(
            text("""SELECT id, status, scheduled_process_at, amount_cents, cancel_reason
                    FROM transactions WHERE gig_id = :gid ORDER BY id DESC LIMIT 1"""),
            {"gid": gig_id}
        ).mappings().first()
    if not parent:
        return {"has_transaction": False, "cancellable_count": 0}

    cancellable_count = db.execute(
        text("""SELECT COUNT(*) FROM transactions
                WHERE gig_id = :gid
                  AND (transaction_type IS NULL
                       OR transaction_type IN ('artist_payout', 'single'))
                  AND status = 'scheduled'"""),
        {"gid": gig_id}
    ).scalar() or 0

    out = dict(parent)
    sched = out.get("scheduled_process_at")
    if sched is not None:
        if hasattr(sched, "isoformat"):
            out["scheduled_process_at"] = sched.isoformat()
        else:
            out["scheduled_process_at"] = str(sched).replace(" ", "T", 1)
    out["has_transaction"] = True
    out["cancellable_count"] = int(cancellable_count)
    return out


# =====================================================
# PAYMENT INFO (for venue/artist notice banners)
# =====================================================

def _get_platform_setting(db, key: str, default=None):
    """Helper to get a platform setting value"""
    result = db.execute(
        text("SELECT setting_value FROM platform_settings WHERE setting_key = :key"),
        {"key": key}
    ).mappings().first()
    return result["setting_value"] if result else default

@router.get("/api/payment-info")
def get_payment_info(venue_id: int = 0, user=Depends(get_current_user), db=Depends(get_db)):
    """Get payment processing info and free trial status for a venue"""
    delay_days = _get_platform_setting(db, "payment_processing_delay_days", "1")
    processing_hour = _get_platform_setting(db, "payment_processing_hour", "17")
    
    hour_int = int(processing_hour)
    if hour_int == 0:
        time_str = "12:00 AM"
    elif hour_int < 12:
        time_str = f"{hour_int}:00 AM"
    elif hour_int == 12:
        time_str = "12:00 PM"
    else:
        time_str = f"{hour_int - 12}:00 PM"
    
    result = {
        "delay_days": int(delay_days),
        "processing_hour": hour_int,
        "processing_time_display": time_str,
        "free_trial": False
    }
    
    if venue_id:
        override = db.execute(
            text("SELECT payments_suspended FROM venue_payment_overrides WHERE venue_id = :vid AND payments_suspended = 1"),
            {"vid": venue_id}
        ).first()
        if override:
            result["free_trial"] = True
    
    return result


# =====================================================
# TRANSACTION HISTORY
# =====================================================

@router.get("/api/stripe/venue/{venue_id}/transactions")
def get_venue_transactions(venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Get venue's payment history"""
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)
    venue = db.execute(text("SELECT user_id FROM venues WHERE id = :vid"), {"vid": venue_id}).mappings().first()
    if not venue:
        raise HTTPException(404, "Venue not found")
    
    txns = db.execute(
        text("""
            SELECT t.*,
                   g.date as gig_date, g.start_time as gig_time,
                   g.end_time as gig_end_time,
                   g.title as gig_title,
                   -- Multi-slot: comma-separated list of all booked artists.
                   -- Single-slot or no-slots: fall back to the gig's resolved artist name.
                   COALESCE(
                     (SELECT GROUP_CONCAT(a_slot.name, ', ')
                      FROM gig_slots gs
                      JOIN artists a_slot ON a_slot.id = gs.artist_id
                      WHERE gs.gig_id = g.id AND gs.status IN ('booked','pending_contract','pending_venue_approval')),
                     a.name, a2.name
                   ) as artist_name,
                   COALESCE(
                     (SELECT gs.artist_id FROM gig_slots gs
                      WHERE gs.gig_id = g.id AND gs.status IN ('booked','pending_contract','pending_venue_approval')
                      LIMIT 1),
                     t.artist_id, g.artist_id
                   ) as resolved_artist_id,
                   -- Effective status from the VENUE's perspective: the
                   -- moment their card is charged, the venue has paid in
                   -- full. The artists' onward Connect→bank settlement is
                   -- a separate downstream concern that doesn't affect the
                   -- venue's transactional state.
                   --
                   -- PROD FIX (May 11 2026): the previous logic delayed
                   -- "paid" until every child artist_payout was fully bank-
                   -- settled, so the venue saw "Processing" for days after
                   -- their card cleared. That's misleading — from the
                   -- venue's perspective they're done. Map venue_charge
                   -- 'charged' → 'paid' directly. Artist-side Payments tab
                   -- still uses transactions.status raw, so they still see
                   -- "Processing" until the actual bank deposit clears.
                   CASE
                     WHEN COALESCE(t.transaction_type, 'single') = 'venue_charge'
                          AND t.status = 'charged'
                       THEN 'paid'
                     ELSE t.status
                   END as effective_status,
                   -- Cancelled artist_payout rows: surface the slot
                   -- id so the Payments page Reinstate click can
                   -- route through the per-slot endpoint. Prefer
                   -- transactions.slot_id (FK column, Jun 2026
                   -- audit); fall back to parsing the notes prefix
                   -- "Slot N" for rows from before the migration.
                   CASE
                     WHEN COALESCE(t.transaction_type, '') = 'artist_payout'
                          AND t.status = 'payment_cancelled'
                       THEN COALESCE(
                              t.slot_id,
                              CASE
                                WHEN t.notes LIKE 'Slot %'
                                  THEN CAST(SUBSTR(
                                         t.notes,
                                         6,
                                         CASE WHEN INSTR(SUBSTR(t.notes, 6), ' ') > 0
                                              THEN INSTR(SUBSTR(t.notes, 6), ' ') - 1
                                              ELSE LENGTH(SUBSTR(t.notes, 6))
                                         END
                                       ) AS INTEGER)
                                ELSE NULL
                              END
                            )
                     ELSE NULL
                   END as cancelled_slot_id
            FROM transactions t
            JOIN gigs g ON t.gig_id = g.id
            LEFT JOIN artists a ON a.id = t.artist_id
            LEFT JOIN artists a2 ON a2.id = g.artist_id
            WHERE g.venue_id = :vid
              AND (
                COALESCE(t.transaction_type, 'single') IN ('venue_charge', 'single', 'payment_cancelled', 'free_trial')
                -- Per-slot cancellations create an artist_payout row with
                -- status='payment_cancelled'. Surface those too so the venue
                -- can reinstate via the Payments page. Without this, a
                -- cancelled slot's cancel + reinstate UI was completely
                -- invisible — only the parent venue_charge showed up.
                OR (COALESCE(t.transaction_type, '') = 'artist_payout' AND t.status = 'payment_cancelled')
              )
              AND (
                -- Only show transactions for gigs that are actually booked/in-progress
                g.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval','started','completed','paid')
                -- OR historical paid/cancelled / free-trial audit transactions regardless of gig status
                OR t.status IN ('paid','transferred','payment_cancelled','suspended','free_trial')
                -- Jul 2026 fix: multi-slot gigs stay g.status='open' until every
                -- slot is booked, so a real venue_charge with booked slots on an
                -- otherwise-open gig was invisible on the Payments tab. Surface
                -- any gig with at least one booked/pending slot.
                OR EXISTS (
                  SELECT 1 FROM gig_slots gs
                  WHERE gs.gig_id = g.id
                    AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval','started','completed','paid')
                )
              )
            ORDER BY g.date DESC, t.id DESC
            LIMIT 50
        """),
        {"vid": venue_id}
    ).mappings().all()

    out = [dict(t) for t in txns]
    # Pay-detail enrichment — each venue_charge row covers one gig.
    # We attach a `slot_details` list (one entry per BOOKED slot on the
    # gig) so the frontend can render a per-slot breakdown line under
    # the row's Gig Fee total. Frontend only renders breakdown rows
    # for slots with deal_type='door'; flat-pay slots fold into the
    # gig-level totals already shown.
    try:
        _enrich_venue_txns_with_slot_details(db, out)
    except Exception as _ee:
        logger.warning(f"[venue_txns] slot-detail enrich failed: {_ee}")
    # Its own `try`, not folded into the one above: a failure here would
    # otherwise take `slot_details` with it, and the whole per-slot
    # breakdown is the more important of the two.
    try:
        _enrich_venue_txns_with_pro_deduction(db, out)
    except Exception as _ee:
        logger.warning(f"[venue_txns] pro-deduction enrich failed: {_ee}")
    return out


def _enrich_venue_txns_with_pro_deduction(db, txns):
    """Stamp `pro_deduction_cents` on each row: this gig's total public
    performance license recovery (2026-12-24).

    The venue's Total Paid hover breaks the charge into gig fee plus
    platform fee, and the gig fee it names is already NET of the
    recovery -- `_create_booking_transaction` reduces `pay_amount`
    itself, which is the whole design (one money path, no second
    ledger). So the venue read "$199.00 gig fee" on a night it had
    posted at $200.00 with nothing on screen saying where the dollar
    went.

    Two sources, because the deduction is on the CHILD rows and the
    feed's rows are the PARENTS:

      * a `venue_charge` / `single` parent -> the sum of its
        `artist_payout` children, scoped exactly as
        `_recompute_gig_fees` scopes them (same parent id, same type,
        cancelled rows excluded) so the two cannot disagree about what
        the night recovered;
      * a `free_trial` audit row -> its own column, since that row IS
        the record and has no children.

    `slot_details` is deliberately not the source even though it
    carries the per-slot figure already: it is built from `gig_slots`,
    and a legacy single-slot gig keeps its act on `gigs.artist_id`
    with no slot rows at all -- there the list is empty while the
    deduction is real.
    """
    if not txns:
        return
    parent_ids = [
        int(t["id"]) for t in txns
        if t.get("id") is not None
        and (t.get("transaction_type") or "single") in ("venue_charge", "single")
    ]
    sums = {}
    if parent_ids:
        rows = db.execute(
            text("""SELECT parent_transaction_id AS pid,
                           SUM(COALESCE(pro_license_deduction_cents, 0)) AS ded
                      FROM transactions
                     WHERE parent_transaction_id IN :pids
                       AND transaction_type = 'artist_payout'
                       AND status NOT IN ('payment_cancelled')
                     GROUP BY parent_transaction_id""")
            .bindparams(bindparam("pids", expanding=True)),
            {"pids": parent_ids}
        ).mappings().all()
        sums = {int(r["pid"]): int(r["ded"] or 0) for r in rows}
    for t in txns:
        own = int(t.get("pro_license_deduction_cents") or 0)
        t["pro_deduction_cents"] = own or sums.get(int(t.get("id") or 0), 0)


def _enrich_venue_txns_with_slot_details(db, txns):
    """Mutates each txn dict in `txns`, adding a `slot_details` list
    of dicts {slot_number, artist_name, pay, deal_type, door_pct,
    guarantee_cents, door_receipts_cents, settled_pay_cents,
    settled_at, payout_status, bank_settlement_status,
    payout_expected_at} — one entry per booked/pending slot on the gig.

    Jun 2026: extended to also surface per-slot artist_payout state
    so the venue Payments-tab tooltip can show a "payment status"
    column alongside the pay breakdown ("Paid ✓" / "At Stripe
    (hold)" / "Payout queued Jun 24"). The LEFT JOIN to transactions
    is filtered to (gig_id, slot_id) on the slot_id column added in
    May 2026; rows that pre-date that column won't match and the
    fields stay NULL — frontend treats that as "—".

    Single batched query for all gig_ids in the result.
    """
    if not txns:
        return
    gig_ids = list({int(t.get("gig_id") or 0) for t in txns if t.get("gig_id")})
    if not gig_ids:
        return
    rows = db.execute(
        text("""
            SELECT gs.gig_id, gs.id as slot_id, gs.slot_number, gs.pay,
                   gs.deal_type, gs.door_pct, gs.guarantee_cents,
                   gs.door_receipts_cents, gs.settled_pay_cents, gs.settled_at,
                   a.name as artist_name,
                   ap.status as payout_status,
                   ap.bank_settlement_status,
                   ap.payout_expected_at,
                   -- What this venue recovered from the act for its public
                   -- performance licenses (2026-12-23). On the payout row,
                   -- because the booking already netted it off
                   -- `amount_cents` -- so without it the venue's own
                   -- breakdown shows a figure lower than the pay it set and
                   -- nothing saying the difference is its own license share.
                   ap.pro_license_deduction_cents
            FROM gig_slots gs
            LEFT JOIN artists a ON a.id = gs.artist_id
            LEFT JOIN transactions ap
              ON ap.gig_id = gs.gig_id
             AND (
                ap.slot_id = gs.id
                OR (ap.slot_id IS NULL AND ap.artist_id = gs.artist_id)
             )
             AND ap.transaction_type = 'artist_payout'
             AND ap.status NOT IN ('payment_cancelled')
            WHERE gs.gig_id IN :gids
              AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
            ORDER BY gs.gig_id ASC, gs.slot_number ASC
        """).bindparams(bindparam("gids", expanding=True)),
        {"gids": gig_ids}
    ).mappings().all()
    by_gig = {}
    for r in rows:
        by_gig.setdefault(int(r["gig_id"]), []).append(dict(r))
    for t in txns:
        t["slot_details"] = by_gig.get(int(t.get("gig_id") or 0), [])


def _correct_transaction_amount_if_needed(db, txn, venue_id, artist_id, gig_pay):
    """If txn is scheduled/test and effective pay > stored amount, update transaction to effective pay (venue override).

    FIX (May 21 2026): this corrector was originally designed for single-slot
    gigs where gig.pay = slot.pay. For MULTI-SLOT gigs the parent gig.pay
    is MAX(slot pays) — so calling _get_effective_pay with gig.pay would
    bump ANY non-max artist's amount to the max slot pay (e.g. Fridays Past
    at $10 got "corrected" to $15 because Fifty Proof's slot was $15).
    Multi-slot child rows have their amount locked to their slot.pay at
    booking time (which already reflects any per-artist override), so the
    corrector is a no-op for them.
    """
    if txn.get("status") not in ("scheduled",):
        return
    if (txn.get("transaction_type") or "").lower() == "artist_payout":
        # Multi-slot child — amount is authoritatively the slot's pay,
        # set at booking time. Don't try to second-guess it.
        return
    from backend.routes.gigs import _get_effective_pay
    effective = _get_effective_pay(db, venue_id, artist_id, gig_pay)
    amount_cents = int(round(effective * 100))
    if amount_cents <= txn.get("amount_cents", 0):
        return
    settings = {}
    for r in db.execute(text("SELECT setting_key, setting_value FROM platform_settings WHERE setting_key IN ('platform_fee_venue_percent', 'platform_fee_artist_percent', 'platform_fee_percent', 'platform_fee_split', 'platform_min_fee', 'platform_max_fee', 'platform_fee_tiers', 'platform_fee_min_margin', 'stripe_processing_fee_percent', 'stripe_per_transaction_fee', 'stripe_connect_fee_percent', 'stripe_connect_per_payout_fee')")).fetchall():
        settings[r[0]] = r[1]
    fee_split = settings.get("platform_fee_split", "split")
    from backend.services import platform_fees as _pf3
    # A pay increase re-prices the gig, so it must re-price it the same way
    # booking did — including the tier schedule and the cost backstop.
    total_fee_cents = _pf3.gross_fee_cents(amount_cents, settings)
    # Was a hand-rolled copy of the pre-2026-10-06 split modes, so on a
    # platform configured venue 5% / artist 0% with the legacy mode still
    # reading 'split' it halved the fee and deducted half from an artist who
    # pays nothing. Raising a gig's pay must use the same split as booking it.
    _vp4, _ap4 = _pf3.resolve_percents(settings)
    venue_fee, artist_fee = _pf3.split_total(total_fee_cents, _vp4, _ap4)
    venue_charge_cents = amount_cents + venue_fee
    artist_payout_cents = amount_cents - artist_fee
    db.execute(
        text("""UPDATE transactions SET amount_cents = :amt, venue_charge_cents = :vch, artist_payout_cents = :ap, commission_cents = :comm WHERE id = :tid"""),
        {"amt": amount_cents, "vch": venue_charge_cents, "ap": artist_payout_cents, "comm": total_fee_cents, "tid": txn["id"]}
    )
    db.commit()
    txn["amount_cents"] = amount_cents
    txn["venue_charge_cents"] = venue_charge_cents
    txn["artist_payout_cents"] = artist_payout_cents
    txn["commission_cents"] = total_fee_cents


@router.get("/api/stripe/artist/{artist_id}/transactions")
def get_artist_transactions(artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Get artist's earnings history. Corrects scheduled/test txns to use venue pay override if stored amount was wrong."""
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)
    artist = db.execute(text("SELECT user_id FROM artists WHERE id = :aid"), {"aid": artist_id}).mappings().first()
    if not artist:
        raise HTTPException(404, "Artist not found")
    
    txns = db.execute(
        text("""
            SELECT t.*, g.date as gig_date,
                   -- FIX (May 2026): for multi-slot gigs, use THIS artist's slot start_time.
                   -- Without this, an artist booked on slot 2 (9pm-11pm) sees the parent
                   -- gig's start_time (7pm) which is actually slot 1's time. Earnings
                   -- History should show the time the artist is performing.
                   COALESCE(
                     (SELECT gs.start_time FROM gig_slots gs
                      WHERE gs.gig_id = g.id AND gs.artist_id = t.artist_id
                      ORDER BY gs.slot_number LIMIT 1),
                     g.start_time
                   ) as gig_time,
                   g.title as gig_title,
                   v.venue_name, g.venue_id as resolved_venue_id, g.pay as gig_pay
            FROM transactions t
            JOIN gigs g ON t.gig_id = g.id
            LEFT JOIN venues v ON v.id = g.venue_id
            WHERE t.artist_id = :aid
              -- 'self_pay_fee' rows (2026-11-17): a gig at a venue on Venue
              -- Pays. The row was being written and then filtered out by
              -- BOTH this list and the status list below, so the gig was
              -- invisible to the artist -- no row, no money, no record it
              -- happened. The figures need no special casing: a self-pay
              -- booking stores the gig pay in `amount_cents` AND
              -- `artist_payout_cents`, so Gig Pay is the pay, Platform Fee
              -- is zero by subtraction, and Total Paid is the whole fee.
              AND t.transaction_type IN ('artist_payout', 'single',
                                         'free_trial', 'self_pay_fee')
              -- Include the failure states (transfer_failed, payment_failed)
              -- so artists can see their stalled payouts and know to contact
              -- support. The frontend's status map renders these as red
              -- "Issue" rows. Hiding them caused gigs to silently vanish
              -- from the artist's earnings history when a transfer crashed.
              -- 'free_trial' rows are audit records for gigs at venues GigsFill
              -- is comping — the venue pays the artist directly; this row is
              -- displayed as 🎟 Free Trial so the artist sees the booking on
              -- their Earnings History even though no platform money moved.
              AND t.status IN ('paid','transferred','payment_cancelled','suspended',
                               'scheduled','test','pending_transfer','charged','charge_retry',
                               'transfer_failed','payment_failed','free_trial',
                               'fee_accrued')
            ORDER BY g.date DESC
            LIMIT 50
        """),
        {"aid": artist_id}
    ).mappings().all()
    
    txns = [dict(t) for t in txns]
    for t in txns:
        vid = t.get("resolved_venue_id")
        aid = t.get("artist_id")
        if vid is not None and aid is not None:
            _correct_transaction_amount_if_needed(db, t, vid, aid, t.get("gig_pay"))

    # Who is paying, and what the artist says about it (2026-11-17). On a
    # free-trial or Venue Pays gig GigsFill moves nothing, so the only status
    # worth showing is the one the act keeps itself -- Pending until they say
    # the venue paid. `self_paid` marks those rows; `tracked_status` is their
    # own answer. For a full-service gig both are absent and the transaction's
    # own status stands.
    try:
        _attach_self_pay_status(db, txns, artist_id)
    except Exception as _se:
        logger.warning(f"[artist_txns] self-pay status enrich failed: {_se}")

    # Pay-detail enrichment — surface the door-deal breakdown on each
    # artist payment row. Artist sees ONE payout per gig/slot, so we
    # fetch just THIS artist's slot's deal columns. Powers the
    # "$10 guarantee + 50% door · $15 receipts" sub-line under Gig Fee.
    try:
        _enrich_artist_txns_with_deal_info(db, txns)
    except Exception as _ee:
        logger.warning(f"[artist_txns] deal-info enrich failed: {_ee}")
    return txns


def _attach_self_pay_status(db, txns, artist_id: int):
    """Mark the rows GigsFill does not pay, and attach the act's own status.

    The transaction row itself is the signal, so this needs no billing-mode
    lookup per row and cannot disagree with what was booked.

    **TYPE and STATUS, through `billing_mode.row_is_self_paid`** -- not a
    type list here, and not a type list at all. `self_pay_fee` /
    `free_trial` are the booking-time answer; a gig the venue self-paid at
    GIG END leaves the artist an `artist_payout` row in `suspended`,
    because `convert_to_self_pay` retypes only the parent and a parent
    carries no `artist_id`. Reading the type alone drew no dropdown for
    exactly the nights the dropdown exists for, and the row then fell
    through this module's own status map to "Processing" -- a claim that
    GigsFill was doing something with money it never touched.

    The predicate is shared with `band_splits.gigsfill_is_paying`, which
    gates writing to the dropdown this draws, because the two answered
    differently for six weeks (2026-12-01): a page that offers a control
    the server then refuses is worse than a page that offers nothing, and
    one predicate is the only thing that stops the next divergence.
    """
    if not txns:
        return
    from backend.services.billing_mode import row_is_self_paid
    # How far along the band's own split is for each gig -- Pending until
    # every member line is ticked. Owned by routes/band_splits.py, which owns
    # the table.
    try:
        from backend.routes.band_splits import splits_states
        splits = splits_states(db, artist_id)
    except Exception as e:
        logger.warning("[artist_txns] split states unreadable: %s", e)
        splits = {}

    tracked = {}
    try:
        for r in db.execute(
            text("""SELECT gig_id, status FROM artist_gig_payment_status
                     WHERE artist_id = :aid"""),
            {"aid": artist_id}
        ).mappings().all():
            tracked[int(r["gig_id"])] = r["status"]
    except Exception as e:
        # The table arrives with the next schema run; until then every row
        # simply reads Pending, which is its default anyway.
        logger.warning("[artist_txns] payment-status table unreadable: %s", e)
    for t in txns:
        # TYPE **and** STATUS, through the one predicate the gate uses.
        # A gig the venue self-paid AT GIG END leaves the artist an
        # `artist_payout` row in `suspended`: the `self_pay_fee` row is
        # the PARENT and carries no `artist_id`, so it never reaches this
        # list. Reading the type alone drew no dropdown for exactly the
        # nights the dropdown exists for.
        self_paid = row_is_self_paid(t.get("transaction_type"),
                                     t.get("status"))
        t["self_paid"] = bool(self_paid)
        t["splits_state"] = splits.get(int(t.get("gig_id") or 0), "pending")
        if self_paid:
            t["tracked_status"] = tracked.get(int(t.get("gig_id") or 0),
                                              "pending")
            t["payer"] = ("free_trial"
                          if t.get("transaction_type") == "free_trial"
                          else "self_pay")


def _enrich_artist_txns_with_deal_info(db, txns):
    """Mutates each txn in `txns`, adding a `slot_detail` dict with
    deal_type / door_pct / guarantee_cents / door_receipts_cents /
    settled_pay_cents / settled_at when the artist's slot has door
    terms. Flat-pay rows get slot_detail=None so the frontend can
    short-circuit. Single-query — fetches all (gig_id, artist_id)
    slot rows in one shot.
    """
    if not txns:
        return
    pairs = [(int(t.get("gig_id") or 0), int(t.get("artist_id") or 0))
             for t in txns
             if t.get("gig_id") and t.get("artist_id")]
    if not pairs:
        return
    # Pull slot rows for each (gig_id, artist_id) pair. There may be
    # more than one slot per pair (an artist could book multiple slots
    # on the same gig — though uncommon); we key by gig_id+artist_id
    # and let the frontend pick the door-deal entry if any.
    # SQLite + Postgres both support tuple IN, but expanding bindparam
    # over tuples is finicky — easier to fetch all rows for the artist
    # ids in scope and filter in Python.
    gig_ids = list({p[0] for p in pairs})
    rows = db.execute(
        text("""SELECT gig_id, artist_id, slot_number, pay,
                       deal_type, door_pct, guarantee_cents,
                       door_receipts_cents, settled_pay_cents, settled_at
                FROM gig_slots
                WHERE gig_id IN :gids AND artist_id IS NOT NULL"""
            ).bindparams(bindparam("gids", expanding=True)),
        {"gids": gig_ids}
    ).mappings().all()
    by_pair = {}
    for r in rows:
        by_pair.setdefault((int(r["gig_id"]), int(r["artist_id"])), []).append(dict(r))
    for t in txns:
        gid = int(t.get("gig_id") or 0)
        aid = int(t.get("artist_id") or 0)
        candidates = by_pair.get((gid, aid), [])
        # Prefer the door slot if any; else first row.
        door = next((c for c in candidates
                     if (c.get("deal_type") or "").lower() == "door"), None)
        _sd = door or (candidates[0] if candidates else None)
        # Carry the license deduction from the TRANSACTION onto the slot
        # detail (2026-12-23). The shared `buildPaySlotTooltip` reads it off
        # the slot entry -- it is the one builder both Payments tables use --
        # but the figure lives on the payout row, where it was snapshotted
        # at booking, not on `gig_slots`.
        if _sd is not None:
            _sd = dict(_sd)
            _sd["pro_license_deduction_cents"] = t.get("pro_license_deduction_cents")
        t["slot_detail"] = _sd


@router.get("/api/stripe/venue/{venue_id}/upcoming-charges")
def get_venue_upcoming_charges(venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Get venue's upcoming/pending charges"""
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)
    venue = db.execute(text("SELECT user_id FROM venues WHERE id = :vid"), {"vid": venue_id}).mappings().first()
    if not venue:
        raise HTTPException(404, "Venue not found")
    
    # GO-LIVE AUDIT FIX (May 13 2026): the previous COALESCE fallbacks used
    # `WHERE a3.user_id = t.to_user_id LIMIT 1` — for multi-artist users this
    # picks whichever artist had the lowest id, displaying the wrong artist
    # name on the venue's upcoming-charges row. The primary JOINs on
    # a.id = t.artist_id and a2.id = g.artist_id already cover every txn
    # written by the current code; the user_id fallback is dead defensive
    # code that was actively misleading. Removed.
    txns = db.execute(
        text("""
            SELECT t.*, g.date as gig_date, g.title as gig_title,
                   COALESCE(a.name, a2.name) as artist_name,
                   COALESCE(t.artist_id, g.artist_id) as resolved_artist_id
            FROM transactions t
            JOIN gigs g ON t.gig_id = g.id
            LEFT JOIN artists a ON a.id = t.artist_id
            LEFT JOIN artists a2 ON a2.id = g.artist_id
            WHERE g.venue_id = :vid AND t.status IN ('scheduled', 'charged', 'pending')
              AND g.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval','started','completed')
            ORDER BY t.scheduled_process_at ASC
        """),
        {"vid": venue_id}
    ).mappings().all()
    
    return [dict(t) for t in txns]


@router.get("/api/stripe/artist/{artist_id}/upcoming-payouts")
def get_artist_upcoming_payouts(artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Get artist's upcoming payouts"""
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)
    artist = db.execute(text("SELECT user_id FROM artists WHERE id = :aid"), {"aid": artist_id}).mappings().first()
    if not artist:
        raise HTTPException(404, "Artist not found")
    
    # Jul 2026 refactor: dropped `OR g.artist_id = :aid` belt-and-suspenders
    # leg. `t.artist_id` is authoritative on transactions (set by
    # _create_booking_transaction to the booked-slot artist). The g.artist_id
    # fallback was covering legacy single-slot bookings that pre-dated the
    # transaction schema — irrelevant post-backfill.
    txns = db.execute(
        text("""
            SELECT t.*, g.date as gig_date, g.title as gig_title,
                   v.venue_name, g.venue_id as resolved_venue_id
            FROM transactions t
            JOIN gigs g ON t.gig_id = g.id
            LEFT JOIN venues v ON v.id = g.venue_id
            WHERE t.artist_id = :aid
              AND t.status IN ('scheduled', 'charged', 'pending')
            ORDER BY t.scheduled_process_at ASC
        """),
        {"aid": artist_id}
    ).mappings().all()

    return [dict(t) for t in txns]


# =====================================================
# VENUE PAYMENT STATUS & SUSPENSION
# =====================================================

@router.get("/api/stripe/venue/{venue_id}/payment-status")
def get_venue_payment_status(venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Check venue payment status — used by frontend to show suspension modal"""
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)
    venue = db.execute(
        text("""SELECT id, venue_name, payment_status, payment_suspended_at,
                       payment_suspension_reason, COALESCE(is_test, 0) AS is_test
                FROM venues WHERE id = :vid"""),
        {"vid": venue_id}
    ).mappings().first()
    if not venue:
        raise HTTPException(404, "Venue not found")
    
    # Also check if card is on file
    card = db.execute(
        text("SELECT stripe_payment_method_id FROM entity_payment_settings WHERE entity_type = 'venue' AND entity_id = :vid"),
        {"vid": venue_id}
    ).mappings().first()
    has_card = card and card.get("stripe_payment_method_id")
    
    # Count affected booked slots. Jul 2026: was UNION ALL of
    # (single-slot gigs via g.status='booked') + (slots via gs.status='booked').
    # Post-backfill every booked single-slot gig ALSO has gs.status='booked'
    # on its 1 slot, so the UNION double-counted single-slot bookings.
    # Semantic is "artists whose payments would be affected by suspension" —
    # one per booked slot.
    # This venue's today, bound rather than asked of SQL (2026-11-30).
    # `DATE('now', 'localtime')` is UTC on this droplet -- 5-8 hours AHEAD
    # of every US venue -- so from about 4pm Pacific the date has already
    # rolled over and `g.date >= DATE('now')` DROPS the night dated
    # tonight local. Under-inclusive, which is the expensive direction:
    # the count that decides a suspension missed the act playing soonest.
    booked_count = db.execute(
        text("""
            SELECT COUNT(*) as cnt
            FROM gig_slots gs JOIN gigs g ON gs.gig_id = g.id
            WHERE g.venue_id = :vid
              AND gs.status = 'booked'
              AND g.date >= :today
        """),
        {"vid": venue_id,
         "today": _VenueClock(db=db).today(int(venue_id)).isoformat()}
    ).mappings().first()
    
    # Auto-suspend if no card and status is active — but only where a card
    # is actually required.
    #
    # Never a demo venue. These exist to be shown to a real business, and a
    # mockup that opens on "Venue Suspended — you cannot create new gigs" is
    # worse than no mockup. Nothing can be charged on one anyway: a demo has
    # no payment method attached, every gig on it is ours, and `is_test`
    # keeps it out of search and out of every artist-facing email. 2026-10-14.
    #
    # And never a FREE TRIAL. 2026-11-15, the owner's rule: "ideally, free
    # trial bypasses card." A suspension is not cosmetic — it hides the
    # venue from public gig search and from the open-gig digest — so a
    # trial venue was being hidden for owing nothing. An existing no-card
    # suspension is lifted too, or starting a trial would leave the venue
    # invisible with nothing on screen to explain it. `card_required`
    # covers both cases; self-pay is NOT one of them, because GigsFill
    # still bills it monthly. See services/billing_mode.py.
    from backend.services import billing_mode as _bm
    card_required = _bm.card_required(db, venue_id)

    status = venue["payment_status"] or "active"
    if not card_required:
        if _bm.clear_no_card_suspension(db, venue_id):
            db.commit()
            status = "active"
        elif status == "suspended":
            # Suspended for a real finance reason (a failed charge, unpaid
            # self-pay fees, a chargeback). A trial does not wipe that.
            pass
        else:
            status = "active"
    elif not has_card and status == "active":
        db.execute(
            text("""UPDATE venues SET payment_status = 'suspended', 
                    payment_suspended_at = :now, payment_suspension_reason = 'No payment card on file'
                    WHERE id = :vid"""),
            {"vid": venue_id, "now": utcnow_naive()}
        )
        db.commit()
        status = "suspended"
    
    return {
        "payment_status": status,
        # The page uses this to skip the "add a card before creating gigs"
        # gate, which a demo venue can never satisfy.
        "is_test": bool(venue["is_test"]),
        # ...and this to skip it for a free trial too, which is a real
        # venue that simply owes nothing yet. One answer from the server,
        # so the page never has to work out who gets billed.
        "card_required": bool(card_required),
        "has_card": bool(has_card),
        "suspended_at": str(venue["payment_suspended_at"]) if venue["payment_suspended_at"] else None,
        "suspension_reason": venue["payment_suspension_reason"],
        "booked_gigs_affected": booked_count["cnt"] if booked_count else 0
    }


def _notify_artists_payment_issue(db, venue_id, venue_name):
    """Send email notifications to all artists with booked gigs at a suspended venue"""
    try:
        from backend.email_service import EmailService
        from backend.utils import get_all_entity_users
        email_service = EmailService(db)
        
        # The act playing SOONEST is the one a UTC date drops, and this
        # is the list of acts told their venue is suspended -- the exact
        # failure CLAUDE.md records for 2026-11-19, in a second file
        # (2026-11-30). One venue, so bind its own today.
        booked_artists = db.execute(
            text("""
                SELECT DISTINCT g.id as gig_id, COALESCE(g.artist_id, gs.artist_id) as artist_id, g.date
                FROM gigs g
                LEFT JOIN gig_slots gs ON gs.gig_id = g.id AND gs.status = 'booked'
                WHERE g.venue_id = :vid AND g.date >= :today
                AND (g.status = 'booked' OR gs.status = 'booked')
            """),
            {"vid": venue_id,
             "today": _VenueClock(db=db).today(int(venue_id)).isoformat()}
        ).mappings().all()

        from backend.services.email_dispatch import compute_slot_times

        for row in booked_artists:
            if not row["artist_id"]:
                continue
            artist_users = get_all_entity_users(db, 'artist', row["artist_id"])
            slot_times = compute_slot_times(db, row["gig_id"], artist_id=row["artist_id"])
            for au in artist_users:
                email_service.send_notification_email(
                    user_email=au["email"],
                    user_id=au["user_id"],
                    notification_type='artist_venue_payment_issue',
                    variables={
                        # Act type + lineup, like every other gig email.
                        **_gp.email_lineup_vars(db, row["gig_id"],
                                                artist_id=row["artist_id"]),
                        'venue_name': venue_name,
                        'date': format_email_date(row["date"]),
                        'artist_name': au.get("first_name", "Artist"),
                        'slot_times': slot_times,
                    }
                )
    except Exception as e:
        logger.error(f"Error notifying artists: {e}")



# =====================================================
# STRIPE WEBHOOK
# Handles: transfer.created, charge.dispute.created,
#          payment_intent.payment_failed, account.updated
# =====================================================

def _webhook_get_secret(db):
    """Fetch webhook secret from platform_settings"""
    try:
        row = db.execute(
            text("SELECT setting_value FROM platform_settings WHERE setting_key = 'admin_stripe_webhook_secret'")
        ).mappings().first()
        return (row["setting_value"] if row else "") or ""
    except Exception:
        return ""

def _webhook_get_event_obj(event):
    """Safely extract data.object from a Stripe event (dict or object)"""
    data = event.get("data", {}) if isinstance(event, dict) else getattr(event, "data", {})
    obj = data.get("object", {}) if isinstance(data, dict) else getattr(data, "object", {})
    return obj

def _webhook_get(obj, key):
    """Safely get a field from a Stripe object (dict or object)"""
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)

def _webhook_sqlite_conn():
    """Open a direct database connection for webhook handlers — works with SQLite and PostgreSQL."""
    from backend.db import get_db_connection as _wh_raw_conn
    return _wh_raw_conn()

def _wh_smtp_settings(conn):
    """Get SMTP settings from platform_settings — mirrors payout_scheduler"""
    settings = {}
    for row in conn.execute(
        "SELECT setting_key, setting_value FROM platform_settings WHERE setting_key IN "
        "('platform_email', 'platform_email_password', 'platform_smtp_server', 'platform_smtp_port')"
    ).fetchall():
        settings[row["setting_key"]] = row["setting_value"]
    return settings

def _wh_send_email(settings, to_email, subject, html_body):
    """Send a single email — mirrors payout_scheduler._send_html_email"""
    try:
        import smtplib
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText
        from_email  = settings.get("platform_email", "")
        email_pass  = settings.get("platform_email_password", "")
        smtp_server = settings.get("platform_smtp_server", "")
        smtp_port   = int(settings.get("platform_smtp_port", "587") or 587)
        # 2026-11-15: transport-aware, like email_service.py:440 and
        # scheduler.py:332. This path sends through
        # email_service._smtp_send, which uses the Zoho Mail HTTPS API
        # (OAuth from .env) and never reads this password -- so
        # requiring it here meant a blank `platform_email_password`,
        # which is the correct production state, skipped the send and
        # logged one INFO line. See the 2026-10-13/14 outage.
        if not from_email or (_needs_pw() and not email_pass):
            return
        styled = (
            "<!DOCTYPE html><html><body style=\"margin:0;padding:0;background:#f8f9fa;"
            "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;\">"
            "<div style=\"max-width:600px;margin:20px auto;background:#ffffff;border-radius:8px;"
            "overflow:hidden;box-shadow:0 2px 8px rgba(0,0,0,0.1);\">"
            "<div style=\"background:#1a1f2e;padding:24px;text-align:center;\">"
            "<span style=\"color:#fff;font-size:20px;font-weight:700;letter-spacing:4px;\">GIGSFILL</span></div>"
            "<div style=\"padding:32px 24px;font-size:14px;color:#333;line-height:1.6;\">"
            + html_body +
            "</div></div></body></html>"
        )
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        _sc_from_name = settings.get("platform_email_from_name", "")
        if _sc_from_name:
            from email.utils import formataddr
            msg["From"] = formataddr((_sc_from_name, from_email))
        else:
            msg["From"] = from_email
        msg["To"] = to_email
        msg.attach(MIMEText(styled, "html"))
        # Shared transport (Zoho HTTPS API in prod; DO blocks outbound SMTP).
        from backend.email_service import _smtp_send
        _smtp_send(smtp_server, smtp_port, from_email, email_pass, msg)
    except Exception as e:
        logger.error(f"Webhook email send error to {to_email}: {e}")
def _wh_admin_emails(conn):
    """Get admin alert email — uses admin_alert_email setting, falls back to is_admin users"""
    try:
        # Prefer explicit admin_alert_email setting
        row = conn.execute(
            "SELECT setting_value FROM platform_settings WHERE setting_key = 'admin_alert_email'"
        ).fetchone()
        if row and row["setting_value"] and row["setting_value"].strip():
            return [row["setting_value"].strip()]
    except Exception:
        pass
    # Fallback: all admin users. Normalize TEXT vs INTEGER is_admin so
    # both legacy 'true'/'false' rows and newer 1/0 rows are matched.
    try:
        rows = conn.execute(
            "SELECT email FROM users WHERE LOWER(COALESCE(CAST(is_admin AS TEXT), 'false')) IN ('true', '1') AND email IS NOT NULL"
        ).fetchall()
        return [r["email"] for r in rows if r["email"]]
    except Exception:
        return []

def _wh_send_email(settings, to_email, subject, html_body):
    """Send a single email via SMTP"""
    try:
        import smtplib
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText
        host = settings.get("smtp_host", "")
        port = int(settings.get("smtp_port", 587))
        user = settings.get("smtp_username", "")
        pw   = settings.get("smtp_password", "")
        from_addr = settings.get("smtp_from_email", user)
        if not host or not user:
            return
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = from_addr
        msg["To"] = to_email
        msg.attach(MIMEText(html_body, "html"))
        # Shared transport (Zoho HTTPS API in prod; DO blocks outbound SMTP).
        from backend.email_service import _smtp_send
        _smtp_send(host, port, user, pw, msg)
    except Exception as e:
        logger.error(f"Webhook email send error: {e}")

def _wh_admin_alert(conn, subject, html_body):
    """Send admin alert email from webhook handler"""
    try:
        settings = _wh_smtp_settings(conn)
        admins = _wh_admin_emails(conn)
        if not admins:
            logger.error(f"Webhook admin alert (no emails): {subject}")
            return
        for email in admins:
            _wh_send_email(settings, email, f"🚨 GigsFill Alert: {subject}", html_body)
    except Exception as e:
        logger.error(f"Webhook admin alert error: {e}")


@router.post("/api/stripe/webhook")
async def stripe_webhook(request: Request, db=Depends(get_db)):
    """
    Handle Stripe webhook events:
      - transfer.created           → flip 'transferred' → 'paid' (transfer initiated to artist)
      - charge.dispute.created     → flag transaction, suspend venue, alert admin + artist
      - payment_intent.payment_failed → catch async card failures missed by scheduler
      - account.updated            → detect restricted/deactivated artist Connect accounts
    """
    import json
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature", "")

    # --- Verify signature ---
    # construct_event also enforces replay protection: it checks the
    # timestamp on the Stripe-Signature header and rejects payloads older
    # than ~5 minutes, so an attacker can't capture a real webhook and
    # replay it later.
    #
    # SECURITY (May 2026 audit): the previous code had an `else` branch
    # that fell through to `json.loads(payload)` when webhook_secret was
    # empty — meaning if the secret was ever cleared (admin mistake,
    # migration bug, env var unset), the endpoint silently accepted
    # unsigned webhooks. An attacker could then forge a
    # `payment_intent.succeeded` event to falsely mark a charge as paid.
    # Now: refuse to process any webhook if the secret isn't configured.
    # The fallback was dev-only convenience and is no longer worth the
    # production risk.
    webhook_secret = _webhook_get_secret(db)
    if not webhook_secret:
        logger.error("Stripe webhook hit with NO admin_stripe_webhook_secret configured — refusing to process")
        raise HTTPException(503, "Webhook signature verification not configured")
    try:
        import stripe as stripe_lib
        event = stripe_lib.Webhook.construct_event(payload, sig_header, webhook_secret)
    except Exception as e:
        # Audit fix (Jun 2026): the prior single-line WARNING was easy to
        # miss in journalctl when the failure ran for days. This block
        # now also logs an ERROR with full diagnostic context — the
        # configured-secret prefix (to compare against Stripe dashboard
        # without exposing the full value), the inbound sig-header
        # prefix, payload size, and a remediation pointer.
        _secret_fp = (webhook_secret[:10] + "...") if webhook_secret else "<empty>"
        _sig_fp = (sig_header[:32] + "...") if sig_header else "<missing>"
        logger.warning(f"Stripe webhook signature failed: {e}")
        logger.error(
            "[STRIPE WEBHOOK] Signature verification failed. "
            f"Configured-secret prefix={_secret_fp} "
            f"sig-header prefix={_sig_fp} "
            f"payload-size={len(payload)}B. "
            "ACTION: verify admin_stripe_webhook_secret in platform_settings "
            "matches the Signing secret on Stripe Dashboard → Developers → "
            "Webhooks for endpoint /api/stripe/webhook. The most common cause "
            "is a rotated/regenerated secret on Stripe's side."
        )
        # Surface to admin UI via system_alerts so it doesn't get buried
        # in journalctl. The banner clears automatically the next time
        # a webhook verifies successfully.
        try:
            from backend.services.system_alerts import record_alert, SEVERITY_CRITICAL
            _alert_conn = _webhook_sqlite_conn()
            record_alert(
                _alert_conn,
                alert_type="stripe_webhook_signature",
                severity=SEVERITY_CRITICAL,
                message="Stripe webhooks are failing signature verification — events are being dropped",
                details=(
                    f"Configured secret prefix: {_secret_fp}. "
                    f"Likely cause: secret rotated on Stripe Dashboard but our DB still has the old one. "
                    "Fix: Stripe Dashboard → Developers → Webhooks → /api/stripe/webhook → Reveal "
                    "Signing secret → update admin_stripe_webhook_secret in Platform Settings."
                ),
            )
            _alert_conn.close()
        except Exception as _ae:
            logger.warning(f"system_alerts record failed: {_ae}")
        raise HTTPException(400, "Invalid webhook signature")

    event_type = _webhook_get(event, "type")
    event_id   = _webhook_get(event, "id")
    logger.info(f"Stripe webhook: {event_type} (id={event_id})")
    # Signature succeeded — auto-resolve any active webhook-signature
    # alerts so the admin banner clears without manual acknowledgement.
    try:
        from backend.services.system_alerts import resolve_alert
        _ar_conn = _webhook_sqlite_conn()
        resolve_alert(_ar_conn, alert_type="stripe_webhook_signature", resolved_by="auto-success")
        _ar_conn.close()
    except Exception:
        pass

    # Use direct SQLite for writes (same pattern as payout_scheduler)
    conn = _webhook_sqlite_conn()

    # Audit fix (May 2026 part 5+6): idempotency by event_id. Stripe documents
    # webhooks as at-least-once — every redelivery used to re-run the full
    # handler: charge.refunded re-appended notes, charge.dispute.created
    # re-suspended the venue + re-alerted admin, account.updated re-zeroed
    # the artist's onboarding flag while they were mid-recovery. We
    # short-circuit on duplicate event_id.
    #
    # Audit fix (May 2026 part 6): ORDER FIX — we now only CHECK for the
    # duplicate row up front. The INSERT happens AFTER the handler block
    # below commits successfully. Previously the INSERT happened before
    # the handler ran, so if the handler crashed mid-flight Stripe's retry
    # delivered the same event_id, our check found it, short-circuited as
    # "duplicate", and the event was permanently dropped (venue never
    # suspended, admin never alerted, etc.).
    # Audit fix (May 2026 part 9): race-free dedup via atomic INSERT OR IGNORE.
    # The earlier "SELECT-then-INSERT-at-end" pattern had a window where two
    # concurrent retries of the same event_id (Stripe's at-least-once delivery
    # under net hiccups) both passed the SELECT check and both ran the handler
    # before either INSERT landed — leading to double-applied side effects
    # (double refund, double dispute notification, double payout-cancel).
    # Now: INSERT first; only proceed if WE created the row. If the handler
    # raises, DELETE our row so Stripe's retry can re-process. If the row
    # already existed, short-circuit.
    _webhook_dedup_skip = False
    _webhook_event_owned = False
    if event_id:
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS stripe_webhook_events (
                    id TEXT PRIMARY KEY,
                    event_type TEXT,
                    received_at TEXT
                )
            """)
            conn.commit()
            _res = conn.execute(
                "INSERT OR IGNORE INTO stripe_webhook_events (id, event_type, received_at) "
                "VALUES (?, ?, datetime('now'))",
                (event_id, event_type)
            )
            conn.commit()
            _rc = 0
            try:
                _rc = _res.rowcount or 0
            except Exception:
                _rc = 0
            if _rc == 0:
                logger.info(f"Webhook duplicate event_id {event_id} — short-circuit OK")
                return {"received": True, "duplicate": True}
            _webhook_event_owned = True
        except Exception as _ie:
            # Audit fix (Jul 2026 full-site audit — M-H3): previously we
            # set `_webhook_dedup_skip=True` and processed the event
            # anyway, on the theory that "better to double-apply once
            # than to drop a critical webhook." But that means any
            # transient sqlite lock during a Stripe redelivery re-runs
            # full side effects (re-suspend venue, re-refund artist,
            # re-clawback, re-alert). Stripe retries with exponential
            # backoff for 3 days on 5xx — refusing here with 503 lets
            # Stripe redeliver later when the DB is unlocked, WITH the
            # dedup guard intact. Zero-drop, zero-duplicate.
            logger.error(
                f"Webhook idempotency check failed for event_id={event_id} "
                f"type={event_type} — refusing with 503 so Stripe retries "
                f"under the dedup guard: {_ie}",
                exc_info=True,
            )
            from fastapi import HTTPException as _HE
            raise _HE(503, "Webhook idempotency store unavailable — retry later")

    try:

        # ----------------------------------------------------------------
        # transfer.created — Stripe acknowledged the transfer was created
        # ----------------------------------------------------------------
        # PROD BUG FIX (May 11 2026): the previous handler marked
        # `status='paid'` here, but `transfer.created` fires the moment we
        # call stripe.Transfer.create — confirming creation, NOT bank
        # settlement. Marking 'paid' here was premature; the artist's
        # money was still in their Connect balance (status=available), not
        # in their bank yet. The correct signal is the connected account's
        # `payout.paid` event, which requires a separate connect-webhook
        # subscription. Until that's wired up, the hourly poll in
        # payout_scheduler._poll_transferred_for_bank_settlement is the
        # authoritative source for the paid transition. Here we just log.
        if event_type == "transfer.created":
            try:
                obj = _webhook_get_event_obj(event)
                transfer_id = _webhook_get(obj, "id")
                logger.info(f"Webhook transfer.created: {transfer_id} (no DB change — bank settlement tracked by hourly poll)")
            except Exception as e:
                logger.error(f"Webhook transfer.created error: {e}")

        # ----------------------------------------------------------------
        # charge.dispute.created — Venue filed a chargeback with their bank
        # ----------------------------------------------------------------
        elif event_type == "charge.dispute.created":
            try:
                obj = _webhook_get_event_obj(event)
                dispute_id   = _webhook_get(obj, "id")
                charge_id    = _webhook_get(obj, "charge")
                pi_from_evt  = _webhook_get(obj, "payment_intent")  # may be None on older API versions
                amount_cents = _webhook_get(obj, "amount") or 0
                reason       = _webhook_get(obj, "reason") or "unknown"

                # Resolve the PaymentIntent id. Audit fix (May 2026): the
                # previous WHERE clause `IN (SELECT payment_intent FROM ...)`
                # referenced a non-existent column and threw on every dispute
                # — chargebacks always fell to the "Transaction Not Found"
                # branch, txn was never flagged disputed, venue was never
                # suspended, admin alert always misleading.
                pi_id = pi_from_evt
                if not pi_id and charge_id:
                    try:
                        # This module has no top-level `import stripe` (see the comment at
                        # init_stripe): every other call site binds one locally. These three
                        # used a bare `stripe` that was never bound, so the lookup raised
                        # NameError, the surrounding except swallowed it, and pi_id stayed
                        # None -- leaving a DISPUTE unable to resolve its charge to a payment
                        # intent, and so potentially unmatched to its transaction. 2026-10-26.
                        _stripe_for_dispute, _ = init_stripe(db)
                        ch = _stripe_for_dispute.Charge.retrieve(charge_id)
                        pi_id = getattr(ch, "payment_intent", None)
                    except Exception as _ce:
                        logger.warning(f"Webhook dispute: charge {charge_id} retrieve failed: {_ce}")

                # Prefer the parent venue_charge row (multi-slot has artist_id=NULL
                # on parent, child rows on artist_payout). Match by either PI or
                # the dispute's charge id mapped to our transfer id (artist
                # payout chargeback path).
                txn = conn.execute("""
                    SELECT t.id, t.gig_id, t.artist_id, t.venue_charge_cents, t.artist_payout_cents,
                           t.transaction_type,
                           g.venue_id, g.date, v.venue_name,
                           a.name as artist_name, a.id as aid
                    FROM transactions t
                    JOIN gigs g ON t.gig_id = g.id
                    LEFT JOIN venues v ON v.id = g.venue_id
                    LEFT JOIN artists a ON a.id = t.artist_id
                    WHERE (:pi IS NOT NULL AND t.stripe_payment_intent_id = :pi)
                       OR (:ch IS NOT NULL AND t.stripe_transfer_id = :ch)
                    ORDER BY
                        CASE WHEN t.transaction_type = 'venue_charge' THEN 0 ELSE 1 END,
                        t.id DESC
                    LIMIT 1
                """, {"pi": pi_id, "ch": charge_id}).fetchone()

                # For a venue_charge parent, sum the children's payouts so the
                # admin alert reports real claw-back exposure (parent's own
                # artist_payout_cents is 0 by design on multi-slot).
                clawback_cents = 0
                if txn:
                    if txn["transaction_type"] == "venue_charge":
                        _row = conn.execute(
                            "SELECT COALESCE(SUM(artist_payout_cents),0) AS s "
                            "FROM transactions WHERE parent_transaction_id = ? "
                            "AND transaction_type = 'artist_payout' "
                            "AND status NOT IN ('payment_cancelled','account_deleted')",
                            (txn["id"],)
                        ).fetchone()
                        clawback_cents = (_row and _row["s"]) or 0
                    else:
                        clawback_cents = txn["artist_payout_cents"] or 0

                # Flag the transaction
                if txn:
                    conn.execute("""
                        UPDATE transactions
                        SET status = 'disputed',
                            notes = COALESCE(notes || ' | ', '') || ?
                        WHERE id = ?
                    """, (f"Dispute filed: {dispute_id} reason={reason}", txn["id"]))

                    # Suspend the venue
                    conn.execute("""
                        UPDATE venues SET payment_status = 'suspended',
                        payment_suspended_at = datetime('now'),
                        payment_suspension_reason = ?
                        WHERE id = ?
                    """, (f"Chargeback filed (dispute {dispute_id})", txn["venue_id"]))

                    conn.commit()
                    logger.warning(f"Webhook dispute: txn {txn['id']} flagged, venue {txn['venue_id']} suspended")

                    # Alert admin
                    _wh_admin_alert(conn, f"Chargeback Filed — {txn['venue_name']}",
                        f"""<p>A chargeback has been filed by <strong>{txn['venue_name']}</strong>.</p>
                        <ul>
                        <li><strong>Dispute ID:</strong> {dispute_id}</li>
                        <li><strong>Amount:</strong> ${amount_cents/100:.2f}</li>
                        <li><strong>Reason:</strong> {reason}</li>
                        <li><strong>Gig Date:</strong> {txn['date']}</li>
                        <li><strong>Artist:</strong> {txn['artist_name']}</li>
                        </ul>
                        <p>⚠️ The venue has been <strong>suspended</strong>.
                        The artist payout of <strong>${clawback_cents/100:.2f}</strong>
                        may be clawed back by Stripe. Review immediately in the Stripe dashboard.</p>
                        <p><a href="https://dashboard.stripe.com/disputes/{dispute_id}">View dispute in Stripe →</a></p>""")

                    # Audit fix (May 2026 part 9): notify venue + artist via
                    # in-app notification. Both parties have skin in the
                    # dispute outcome — silently flagging the txn while
                    # leaving them in the dark caused support escalations.
                    # Fans out across entity_users (multi-user accounts).
                    try:
                        from backend.db import SessionLocal as _SLD
                        _ndb = _SLD()
                        try:
                            if txn["artist_id"]:
                                _nsvc_sc.notify_artist_team(
                                    _ndb, txn["artist_id"], 'dispute_opened',
                                    f"Dispute opened — {txn['venue_name']}",
                                    (f"The venue {txn['venue_name']} has opened a payment "
                                     f"dispute on your {txn['date']} gig. Your payout of "
                                     f"${clawback_cents/100:.2f} may be reversed depending "
                                     f"on the dispute outcome. We'll notify you when resolved."),
                                    gig_id=txn["gig_id"], venue_id=txn["venue_id"])
                            _nsvc_sc.notify_venue_team(
                                _ndb, txn["venue_id"], 'dispute_opened',
                                "Payment dispute received",
                                (f"We received a chargeback notification on your gig on "
                                 f"{txn['date']}. Your account is suspended pending "
                                 f"resolution. Reach out to support if this was filed in error."),
                                gig_id=txn["gig_id"])
                            _ndb.commit()
                        finally:
                            _ndb.close()
                    except Exception as _dne:
                        logger.warning(f"Dispute notification fan-out failed for txn {txn['id']}: {_dne}")
                else:
                    conn.commit()
                    _wh_admin_alert(conn, f"Chargeback Filed — Transaction Not Found",
                        f"""<p>A chargeback was filed (dispute {dispute_id}) but no matching transaction was found.</p>
                        <p><strong>Charge ID:</strong> {charge_id}<br>
                        <strong>Amount:</strong> ${amount_cents/100:.2f}<br>
                        <strong>Reason:</strong> {reason}</p>
                        <p><a href="https://dashboard.stripe.com/disputes/{dispute_id}">View in Stripe →</a></p>""")

            except Exception as e:
                logger.error(f"Webhook dispute handler error: {e}")

        # ----------------------------------------------------------------
        # payment_intent.payment_failed — async card failure
        # (catches bank-side declines that come back after scheduler runs)
        # ----------------------------------------------------------------
        # ----------------------------------------------------------------
        # payment_intent.succeeded — an ACH debit finished settling
        # ----------------------------------------------------------------
        # 2026-09-29 (ACH). Card charges never reach here in a way that
        # matters: they're already 'charged' by the time the scheduler
        # returns, and the guard below only matches rows parked in
        # `charge_processing`, so a card's succeeded event is a no-op.
        #
        # For ACH this is the event that releases the artist's money. The
        # parent flips to 'charged', and the existing hourly stalled-transfer
        # sweep — which already picks up 'scheduled' children under a
        # 'charged' parent — sends the payouts on its next run. Nothing new
        # schedules the transfer; that machinery was already there.
        # ----------------------------------------------------------------
        # setup_intent.succeeded — a microdeposit-verified bank is now usable
        # ----------------------------------------------------------------
        # 2026-09-29 (ACH). Only fires for us here after a venue confirms the
        # a microdeposit. Until then the payment method existed but could
        # not be charged, so it was parked in ach_pending_setup_intent_id
        # rather than made active. This promotes it.
        elif event_type == "setup_intent.succeeded":
            try:
                obj = _webhook_get_event_obj(event)
                si_id = _webhook_get(obj, "id")
                pm_id = _webhook_get(obj, "payment_method")
                if isinstance(pm_id, dict):
                    pm_id = pm_id.get("id")

                row = conn.execute("""
                    SELECT entity_id, stripe_customer_id, ach_pending_bank_last4
                    FROM entity_payment_settings
                    WHERE entity_type = 'venue' AND ach_pending_setup_intent_id = ?
                    LIMIT 1
                """, (si_id,)).fetchone()

                if not row:
                    logger.info(
                        f"Webhook setup_intent.succeeded: {si_id} — no venue awaiting "
                        f"verification (instant-verified bank or a card setup)"
                    )
                elif not pm_id:
                    logger.warning(f"Webhook setup_intent.succeeded: {si_id} carried no payment_method")
                else:
                    venue_id = row["entity_id"]
                    # Make it the customer's default so off-session charges use it.
                    try:
                        stripe_mod, _k = init_stripe(db)
                        if row["stripe_customer_id"]:
                            stripe_mod.Customer.modify(
                                row["stripe_customer_id"],
                                invoice_settings={"default_payment_method": pm_id},
                            )
                    except Exception as _ce:
                        logger.error(f"Venue {venue_id}: could not set default PM after ACH verify: {_ce}")

                    conn.execute("""
                        UPDATE entity_payment_settings
                        SET stripe_payment_method_id = ?,
                            default_payment_method = 'stripe',
                            ach_pending_setup_intent_id = NULL,
                            ach_pending_verification_url = NULL,
                            ach_pending_bank_last4 = NULL
                        WHERE entity_type = 'venue' AND entity_id = ?
                    """, (pm_id, venue_id))
                    conn.commit()
                    logger.info(
                        f"Webhook setup_intent.succeeded: venue {venue_id} bank account "
                        f"verified via microdeposits — {pm_id} is now the active method"
                    )

                    # 2026-11-18: this path never lifted the suspension. The
                    # only `payment_status = 'active'` write in this file was
                    # in `save_venue_payment_method`, so a venue suspended for
                    # a failed charge that then set up a bank account through
                    # microdeposits had a working payment method and stayed
                    # suspended forever. Same call as the card path, so both
                    # also re-queue the charges the artists are waiting on.
                    try:
                        from backend.services.venue_suspension import (
                            reinstate_for_payment_method)
                        _rr = reinstate_for_payment_method(
                            db, venue_id, "bank account verified")
                        db.commit()
                        if _rr["lifted"] or _rr["requeued"]:
                            logger.info(
                                f"Venue {venue_id}: ACH verify lifted="
                                f"{_rr['lifted']} requeued={len(_rr['requeued'])}"
                            )
                    except Exception as _re:
                        logger.error(
                            f"Venue {venue_id}: reinstate after ACH verify failed: {_re}")

                    # Tell them they can book. Without this the venue is left
                    # watching a Stripe page with no word from us.
                    try:
                        smtp_settings = _wh_smtp_settings(conn)
                        vrow = conn.execute(
                            "SELECT venue_name FROM venues WHERE id = ?", (venue_id,)
                        ).fetchone()
                        vname = (vrow["venue_name"] if vrow else "") or "your venue"
                        # The debit window is stated once, in services/ach.
                        # Imported HERE because the body below is an f-string
                        # and a missing name in one raises at send time, not
                        # at import -- `tests/test_no_undefined_names.py`
                        # exists because exactly that cost a venue its only
                        # notice once already.
                        from backend.services import ach as _ach_mod
                        _erows = conn.execute("""
                            SELECT u.email FROM users u JOIN venues v ON v.user_id = u.id
                            WHERE v.id = ?
                            UNION SELECT u.email FROM users u
                            JOIN entity_users eu ON u.id = eu.user_id
                            WHERE eu.entity_type = 'venue' AND eu.entity_id = ?
                        """, (venue_id, venue_id)).fetchall()
                        for em in [r[0] for r in _erows if r and r[0]]:
                            _wh_send_email(smtp_settings, em,
                                f"Bank account verified — {vname}",
                                f"""<p>Hi,</p>
                                <p>The bank account for <strong>{vname}</strong> is verified and
                                ready to use. Gig payments will be debited from it the day after
                                each gig.</p>
                                <p>Each debit shows as <strong>in process</strong> first: the
                                funds are withdrawn from your account in {_ach_mod.SETTLEMENT_WINDOW},
                                and the artist is paid once they clear — so please keep the
                                account funded.</p>
                                <p>— The GigsFill Team</p>""")
                    except Exception as _ne:
                        logger.warning(f"ACH verified email skipped for venue {venue_id}: {_ne}")

            except Exception as e:
                logger.error(f"Webhook setup_intent.succeeded error: {e}")

        elif event_type == "payment_intent.succeeded":
            try:
                obj = _webhook_get_event_obj(event)
                pi_id = _webhook_get(obj, "id")

                txn = conn.execute("""
                    SELECT t.id, t.gig_id, t.status, g.venue_id, g.date,
                           v.venue_name, a.name as artist_name
                    FROM transactions t
                    JOIN gigs g ON t.gig_id = g.id
                    LEFT JOIN venues v ON v.id = g.venue_id
                    LEFT JOIN artists a ON a.id = t.artist_id
                    WHERE t.stripe_payment_intent_id = ?
                      AND t.status = 'charge_processing'
                    LIMIT 1
                """, (pi_id,)).fetchone()

                if not txn:
                    logger.info(
                        f"Webhook payment_intent.succeeded: PI {pi_id} — no "
                        f"'charge_processing' transaction (card charge or already settled)"
                    )
                else:
                    # Capture the real settled fee. ACH pricing (0.8% capped at
                    # $5) differs sharply from the card formula the accounting
                    # page falls back to, so an unfetched fee would misreport.
                    real_fee_cents = 0
                    try:
                        stripe_mod, _keys = init_stripe(db)
                        pi_obj = stripe_mod.PaymentIntent.retrieve(
                            pi_id, expand=["latest_charge.balance_transaction"]
                        )
                        latest = getattr(pi_obj, "latest_charge", None)
                        bt = getattr(latest, "balance_transaction", None) if latest else None
                        if bt is not None and getattr(bt, "fee", None) is not None:
                            real_fee_cents = int(bt.fee)
                    except Exception as _fe:
                        logger.warning(f"ACH settle: could not read fee for {pi_id}: {_fe}")

                    conn.execute("""
                        UPDATE transactions
                        SET status = 'charged',
                            credit_card_fee_cents = CASE WHEN ? > 0 THEN ?
                                                         ELSE credit_card_fee_cents END,
                            notes = COALESCE(notes || ' | ', '') || ?
                        WHERE id = ?
                    """, (real_fee_cents, real_fee_cents,
                          'ACH settled — artist payout released', txn["id"]))
                    conn.commit()
                    logger.info(
                        f"Webhook payment_intent.succeeded: txn {txn['id']} (PI {pi_id}) "
                        f"charge_processing -> charged; artist payout released to the "
                        f"next transfer sweep"
                    )

                    # Tell the venue the bank payment cleared (2026-11-18).
                    # Until now this settled silently: the status flipped,
                    # the artists got paid by the transfer sweep, and the
                    # venue heard NOTHING -- after `venue_ach_processing`
                    # had promised "We'll email you again once it clears."
                    #
                    # It also swallowed the venue's review ask, which rides
                    # this email. The sweep backstop only looks at gigs
                    # inside their own 7 days, and an ACH debit over a
                    # holiday weekend can clear after that, so on those
                    # nights nobody was ever asked to rate anyone.
                    #
                    # Same function the card path uses, so the venue gets
                    # the identical receipt, per-act breakdown, rate
                    # buttons, text message and activity row -- only the
                    # one sentence differs. Re-read in full: the SELECT
                    # above projects a handful of columns and it needs the
                    # money ones. Safe against Stripe's at-least-once
                    # delivery because the UPDATE above matches only
                    # `charge_processing`, so a redelivery finds no row and
                    # never reaches this block.
                    try:
                        from backend.payout_scheduler import (
                            _send_venue_charged_email as _ach_settled_email)
                        _full = conn.execute(
                            "SELECT * FROM transactions WHERE id = ?",
                            (txn["id"],)).fetchone()
                        if _full and txn["venue_id"]:
                            _ach_settled_email(conn, _full, txn["venue_id"],
                                               via_ach=True)
                    except Exception as _se:
                        logger.error(
                            f"ACH settled: venue notice failed for txn "
                            f"{txn['id']}: {_se}")

            except Exception as e:
                logger.error(f"Webhook payment_intent.succeeded error: {e}")

        elif event_type == "payment_intent.payment_failed":
            try:
                obj = _webhook_get_event_obj(event)
                pi_id  = _webhook_get(obj, "id")
                err    = _webhook_get(obj, "last_payment_error") or {}
                _pm_types = _webhook_get(obj, "payment_method_types") or []
                _is_ach = "us_bank_account" in list(_pm_types)
                _default_reason = ("Bank payment returned" if _is_ach else "Card declined")
                reason = (err.get("message") if isinstance(err, dict) else getattr(err, "message", "")) or _default_reason

                # Only act if transaction is still in a pre-charged state
                # (avoid double-handling what the scheduler already caught)
                txn = conn.execute("""
                    SELECT t.id, t.gig_id, t.status, g.venue_id, g.date,
                           v.venue_name, a.name as artist_name
                    FROM transactions t
                    JOIN gigs g ON t.gig_id = g.id
                    LEFT JOIN venues v ON v.id = g.venue_id
                    LEFT JOIN artists a ON a.id = t.artist_id
                    WHERE t.stripe_payment_intent_id = ?
                      AND t.status IN ('processing', 'scheduled', 'charge_retry',
                                       'charge_processing')
                    LIMIT 1
                """, (pi_id,)).fetchone()

                if txn:
                    conn.execute("""
                        UPDATE transactions SET status = 'charge_retry',
                        notes = COALESCE(notes || ' | ', '') || ?
                        WHERE id = ?
                    """, (f"Async payment failed: {reason}", txn["id"]))
                    conn.commit()
                    logger.warning(f"Webhook payment_intent.payment_failed: txn {txn['id']} (PI {pi_id}) → charge_retry")

                    # The venue's activity row (2026-11-18). An ACH return
                    # arrives ONLY here -- days after the debit started,
                    # asynchronously -- so without this call a bank payment
                    # that bounced left no trace in the feed at all, and a
                    # card decline caught asynchronously left none either.
                    # `_notify_venue_charge_failed` claims an atomic
                    # once-only key in `gig_email_log`, so this and the
                    # scheduler's own retry cannot both write a copy.
                    try:
                        from backend.payout_scheduler import (
                            _notify_venue_charge_failed as _wh_charge_failed)
                        _full_f = conn.execute(
                            "SELECT * FROM transactions WHERE id = ?",
                            (txn["id"],)).fetchone()
                        if _full_f and txn["venue_id"]:
                            _wh_charge_failed(conn, _full_f, txn["venue_id"],
                                              reason, final=False)
                    except Exception as _nfe:
                        logger.error(
                            f"async charge-failure notice failed for txn "
                            f"{txn['id']}: {_nfe}")

                    _wh_admin_alert(conn, f"Async Payment Failed — {txn['venue_name']}",
                        f"""<p>A card charge failed asynchronously (caught via webhook).</p>
                        <ul>
                        <li><strong>Venue:</strong> {txn['venue_name']}</li>
                        <li><strong>Gig Date:</strong> {txn['date']}</li>
                        <li><strong>Reason:</strong> {reason}</li>
                        <li><strong>Payment Intent:</strong> {pi_id}</li>
                        </ul>
                        <p>The transaction has been marked for retry. The scheduler will retry on the next run.</p>""")

                    # Audit fix (May 2026): also notify the venue. Synchronous
                    # declines are handled by the scheduler's _handle_charge_failure
                    # (which emails the venue); async webhook-caught declines were
                    # admin-only, so the venue had no idea their card had failed
                    # until the next charge attempt also bounced.
                    try:
                        smtp_settings = _wh_smtp_settings(conn)
                        if smtp_settings and smtp_settings.get("smtp_username"):
                            venue_emails = conn.execute("""
                                SELECT u.email FROM users u
                                JOIN venues v ON v.user_id = u.id
                                WHERE v.id = ?
                                UNION
                                SELECT u.email FROM users u
                                JOIN entity_users eu ON eu.user_id = u.id
                                WHERE eu.entity_type = 'venue' AND eu.entity_id = ?
                            """, (txn["venue_id"], txn["venue_id"])).fetchall()
                            for row in venue_emails:
                                if row and row[0]:
                                    # An ACH return is not a decline, and it has a
                                    # consequence a card retry doesn't: the artist
                                    # has been waiting on this payment and is still
                                    # unpaid. Say so plainly.
                                    if _is_ach:
                                        _subj = f"Bank payment returned — {txn['venue_name']} gig on {txn['date']}"
                                        _body = f"""<p>Hi,</p>
                                        <p>The bank payment for <strong>{txn['venue_name']}</strong>'s gig on <strong>{txn['date']}</strong> was returned by your bank and did not go through.</p>
                                        <p><strong>Reason:</strong> {reason}</p>
                                        <p><strong>The artist has not been paid.</strong> Their payout was waiting on this payment to clear, so please resolve this promptly.</p>
                                        <p>We'll retry automatically on the next scheduled run. If the account has insufficient funds or was closed, update your payment method in your venue's Payments tab at <a href="https://gigsfill.com/app/venue-create-gigs.html">gigsfill.com</a>.</p>
                                        <p>— The GigsFill Team</p>"""
                                    else:
                                        _subj = f"Card declined — {txn['venue_name']} gig on {txn['date']}"
                                        _body = f"""<p>Hi,</p>
                                        <p>The credit card on file for <strong>{txn['venue_name']}</strong> was declined for the gig on <strong>{txn['date']}</strong>.</p>
                                        <p><strong>Reason:</strong> {reason}</p>
                                        <p>The system will retry the charge automatically on the next scheduled run. To avoid further failures, please update your card in your venue's Payments tab at <a href="https://gigsfill.com/app/venue-create-gigs.html">gigsfill.com</a>.</p>
                                        <p>— The GigsFill Team</p>"""
                                    _wh_send_email(smtp_settings, row[0], _subj, _body)
                    except Exception as _ne:
                        logger.warning(f"Webhook payment_intent.payment_failed: venue-notify error: {_ne}")
                else:
                    logger.info(f"Webhook payment_intent.payment_failed: PI {pi_id} — no actionable transaction found (likely already handled)")

            except Exception as e:
                logger.error(f"Webhook payment_intent.payment_failed error: {e}")

        # ----------------------------------------------------------------
        # account.updated — Artist's Stripe Connect account status changed
        # (catches Stripe-side restrictions/deactivations)
        # ----------------------------------------------------------------
        elif event_type == "account.updated":
            try:
                obj = _webhook_get_event_obj(event)
                connect_account_id = _webhook_get(obj, "id")
                requirements = _webhook_get(obj, "requirements") or {}
                disabled_reason = (
                    requirements.get("disabled_reason") if isinstance(requirements, dict)
                    else getattr(requirements, "disabled_reason", None)
                )
                charges_enabled  = _webhook_get(obj, "charges_enabled")
                payouts_enabled  = _webhook_get(obj, "payouts_enabled")

                # Only act if payouts got disabled
                if payouts_enabled is False or disabled_reason:
                    # Find the artist
                    artist_row = conn.execute("""
                        SELECT a.id, a.name, u.email
                        FROM entity_payment_settings eps
                        JOIN artists a ON a.id = eps.entity_id AND eps.entity_type = 'artist'
                        LEFT JOIN users u ON u.id = a.user_id
                        WHERE eps.stripe_connect_account_id = ?
                        LIMIT 1
                    """, (connect_account_id,)).fetchone()

                    if artist_row:
                        logger.warning(f"Webhook account.updated: Connect account {connect_account_id} payouts disabled (reason: {disabled_reason}) — artist {artist_row['id']} {artist_row['name']}")

                        # Flag in entity_payment_settings
                        conn.execute("""
                            UPDATE entity_payment_settings
                            SET stripe_connect_onboarding_complete = 0,
                                updated_at = datetime('now')
                            WHERE stripe_connect_account_id = ?
                        """, (connect_account_id,))
                        conn.commit()

                        _wh_admin_alert(conn, f"Artist Stripe Account Restricted — {artist_row['name']}",
                            f"""<p>An artist's Stripe Connect account has been restricted or deactivated by Stripe.</p>
                            <ul>
                            <li><strong>Artist:</strong> {artist_row['name']}</li>
                            <li><strong>Connect Account:</strong> {connect_account_id}</li>
                            <li><strong>Payouts Enabled:</strong> {payouts_enabled}</li>
                            <li><strong>Disabled Reason:</strong> {disabled_reason or 'N/A'}</li>
                            </ul>
                            <p>⚠️ Future payouts to this artist will fail.
                            They need to resolve the issue in their Stripe dashboard.
                            Their onboarding status has been reset so they'll be prompted to fix it.</p>
                            <p><a href="https://dashboard.stripe.com/connect/accounts/{connect_account_id}">View account in Stripe →</a></p>""")

                        # Audit fix (May 2026): also notify the artist directly.
                        # Previously only admin was alerted — the artist would
                        # discover the restriction only when their next payout
                        # silently failed. Email them with reconnect guidance.
                        try:
                            smtp_settings = _wh_smtp_settings(conn)
                            if smtp_settings and smtp_settings.get("smtp_username"):
                                artist_emails = conn.execute("""
                                    SELECT u.email FROM users u
                                    JOIN artists a ON a.user_id = u.id
                                    WHERE a.id = ?
                                    UNION
                                    SELECT u.email FROM users u
                                    JOIN entity_users eu ON eu.user_id = u.id
                                    WHERE eu.entity_type = 'artist' AND eu.entity_id = ?
                                """, (artist_row["id"], artist_row["id"])).fetchall()
                                for row in artist_emails:
                                    if row and row[0]:
                                        _wh_send_email(smtp_settings, row[0],
                                            "Action needed — your Stripe payout account is restricted",
                                            f"""<p>Hi {artist_row['name']},</p>
                                            <p>Stripe has placed a restriction on your payout account, which means GigsFill can't send your earnings until it's resolved.</p>
                                            <p><strong>Reason:</strong> {disabled_reason or 'See Stripe dashboard for details'}</p>
                                            <p>To fix this, please reconnect your payout account from your artist profile's Payments tab. You'll be guided through any verification Stripe is requiring.</p>
                                            <p><a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={artist_row['id']}&tab=payments">Update Stripe account →</a></p>
                                            <p>If you don't fix this, payouts for upcoming gigs will fail.</p>
                                            <p>— The GigsFill Team</p>""")
                        except Exception as _ane:
                            logger.warning(f"Webhook account.updated: artist-notify error: {_ane}")
                    else:
                        # Audit fix (May 2026 part 6): the prior code only
                        # looked for artist Connect accounts. Affiliate Connect
                        # accounts live in the same entity_payment_settings
                        # table but under `affiliate_stripe_connect_account_id`
                        # with entity_type='user'. Without this branch, a
                        # restricted affiliate account silently kept
                        # `affiliate_stripe_connect_onboarding_complete=1` and
                        # the next quarterly sweep fired Transfer.create against
                        # a dead destination.
                        aff_row = conn.execute("""
                            SELECT eps.entity_id as user_id, u.email,
                                   u.first_name, u.last_name
                            FROM entity_payment_settings eps
                            LEFT JOIN users u ON u.id = eps.entity_id
                            WHERE eps.entity_type = 'user'
                              AND eps.affiliate_stripe_connect_account_id = ?
                            LIMIT 1
                        """, (connect_account_id,)).fetchone()
                        if aff_row:
                            aff_name = f"{aff_row['first_name'] or ''} {aff_row['last_name'] or ''}".strip() or aff_row["email"] or "Affiliate"
                            logger.warning(f"Webhook account.updated: AFFILIATE Connect account {connect_account_id} payouts disabled (reason: {disabled_reason}) — user {aff_row['user_id']} {aff_name}")
                            conn.execute("""
                                UPDATE entity_payment_settings
                                SET affiliate_stripe_connect_onboarding_complete = 0,
                                    updated_at = datetime('now')
                                WHERE entity_type = 'user'
                                  AND affiliate_stripe_connect_account_id = ?
                            """, (connect_account_id,))
                            conn.commit()
                            _wh_admin_alert(conn, f"Affiliate Stripe Account Restricted — {aff_name}",
                                f"""<p>An affiliate's Stripe Connect account has been restricted or deactivated by Stripe.</p>
                                <ul>
                                <li><strong>Affiliate:</strong> {aff_name} (user_id {aff_row['user_id']})</li>
                                <li><strong>Connect Account:</strong> {connect_account_id}</li>
                                <li><strong>Payouts Enabled:</strong> {payouts_enabled}</li>
                                <li><strong>Disabled Reason:</strong> {disabled_reason or 'N/A'}</li>
                                </ul>
                                <p>⚠️ The next quarterly affiliate payout sweep will fail for this affiliate until they reconnect.
                                Their onboarding flag has been reset so the Payments tab will re-prompt.</p>
                                <p><a href="https://dashboard.stripe.com/connect/accounts/{connect_account_id}">View account in Stripe →</a></p>""")
                            try:
                                smtp_settings = _wh_smtp_settings(conn)
                                if smtp_settings and smtp_settings.get("smtp_username") and aff_row["email"]:
                                    _wh_send_email(smtp_settings, aff_row["email"],
                                        "Action needed — your GigsFill affiliate payout account is restricted",
                                        f"""<p>Hi {aff_name},</p>
                                        <p>Stripe has placed a restriction on your affiliate payout account, which means GigsFill can't send your referral earnings until it's resolved.</p>
                                        <p><strong>Reason:</strong> {disabled_reason or 'See Stripe dashboard for details'}</p>
                                        <p>To fix this, please reconnect your affiliate payout account from your User Profile's Affiliates tab. You'll be guided through any verification Stripe is requiring.</p>
                                        <p>If you don't fix this, your next quarterly payout will fail.</p>
                                        <p>— The GigsFill Team</p>""")
                            except Exception as _afne:
                                logger.warning(f"Webhook account.updated: affiliate-notify error: {_afne}")
                        else:
                            logger.info(f"Webhook account.updated: Connect account {connect_account_id} not matched to any artist or affiliate (may be a venue or platform account)")

            except Exception as e:
                logger.error(f"Webhook account.updated error: {e}")

        # ----------------------------------------------------------------
        # charge.refunded — admin (or system) refunded a charge via Stripe
        # Dashboard or API. Sync our DB so the row stops looking 'paid'.
        # ----------------------------------------------------------------
        elif event_type == "charge.refunded":
            try:
                obj = _webhook_get_event_obj(event)
                charge_id = _webhook_get(obj, "id")
                pi_id     = _webhook_get(obj, "payment_intent")
                amount_total       = _webhook_get(obj, "amount") or 0
                amount_refunded    = _webhook_get(obj, "amount_refunded") or 0
                is_full = amount_refunded >= amount_total and amount_total > 0

                # Resolve PI if missing
                if not pi_id and charge_id:
                    try:
                        # This module has no top-level `import stripe` (see the comment at
                        # init_stripe): every other call site binds one locally. These three
                        # used a bare `stripe` that was never bound, so the lookup raised
                        # NameError, the surrounding except swallowed it, and pi_id stayed
                        # None -- leaving a DISPUTE unable to resolve its charge to a payment
                        # intent, and so potentially unmatched to its transaction. 2026-10-26.
                        _stripe_for_dispute, _ = init_stripe(db)
                        ch = _stripe_for_dispute.Charge.retrieve(charge_id)
                        pi_id = getattr(ch, "payment_intent", None)
                    except Exception:
                        pass

                if not pi_id:
                    logger.warning(f"Webhook charge.refunded: charge {charge_id} — no PI resolved")
                else:
                    txn = conn.execute("""
                        SELECT t.id, t.gig_id, t.status, g.venue_id, g.date,
                               v.venue_name
                        FROM transactions t
                        JOIN gigs g ON t.gig_id = g.id
                        LEFT JOIN venues v ON v.id = g.venue_id
                        WHERE t.stripe_payment_intent_id = ?
                        LIMIT 1
                    """, (pi_id,)).fetchone()
                    if txn:
                        new_status = 'payment_cancelled' if is_full else txn["status"]
                        note = (
                            f"Stripe refund {('FULL' if is_full else 'PARTIAL')} ${amount_refunded/100:.2f} of ${amount_total/100:.2f} "
                            f"(charge {charge_id}) — synced from webhook"
                        )
                        conn.execute("""
                            UPDATE transactions SET status = ?,
                                notes = COALESCE(notes || ' | ', '') || ?
                            WHERE id = ?
                        """, (new_status, note, txn["id"]))
                        # Audit fix (May 2026 part 5): on FULL refund, cancel
                        # any still-scheduled artist_payout children.
                        # Previously this only flipped the parent — the next
                        # hourly payout sweep would then transfer artist
                        # payouts on a charge that was already refunded.
                        # Mirrors the in-process cancel loop in
                        # admin_payments.refund_payment.
                        cancelled_kids = 0
                        if is_full:
                            _kid_note = f"Auto-cancelled by webhook (parent refund {charge_id} synced)"
                            # Audit fix (May 2026 part 7): widen status filter
                            # beyond 'scheduled' — children stuck in
                            # pending_transfer / charge_retry / test on a
                            # full-refunded parent must also be cancelled,
                            # otherwise admin reconcile views show "pending
                            # payout" rows for already-refunded charges.
                            _res = conn.execute("""
                                UPDATE transactions
                                SET status = 'payment_cancelled',
                                    notes = COALESCE(notes || ' | ', '') || ?
                                WHERE parent_transaction_id = ?
                                  AND status IN ('scheduled','pending_transfer','charge_retry')
                            """, (_kid_note, txn["id"]))
                            try:
                                cancelled_kids = _res.rowcount or 0
                            except Exception:
                                cancelled_kids = 0
                        conn.commit()
                        logger.info(f"Webhook charge.refunded: txn {txn['id']} synced ({'full' if is_full else 'partial'}), cancelled_kids={cancelled_kids}")
                        # Audit fix (May 2026 part 9): on FULL refund claw back any
                        # affiliate earnings that already accrued from this txn.
                        # Partial refunds leave the accrual intact (the platform still
                        # earned commission on the un-refunded portion).
                        if is_full:
                            try:
                                from backend.routes.affiliate import claw_back_affiliate_earnings
                                from backend.db import SessionLocal as _SL
                                _aff_db = _SL()
                                try:
                                    claw_back_affiliate_earnings(_aff_db, txn["id"], reason="charge.refunded webhook")
                                finally:
                                    _aff_db.close()
                            except Exception as _ace:
                                logger.warning(f"Affiliate clawback (refund webhook) error txn {txn['id']}: {_ace}")
                        _wh_admin_alert(conn,
                            f"Refund synced — {txn['venue_name']}",
                            f"<p>Stripe refund detected and DB synced.</p>"
                            f"<ul><li>Txn: #{txn['id']}</li>"
                            f"<li>Venue: {txn['venue_name']}</li>"
                            f"<li>Refunded: ${amount_refunded/100:.2f} of ${amount_total/100:.2f}</li>"
                            f"<li>New status: {new_status}</li>"
                            f"<li>Child payouts cancelled: {cancelled_kids}</li></ul>")
                    else:
                        logger.info(f"Webhook charge.refunded: PI {pi_id} — no matching transaction (may be unrelated)")
            except Exception as e:
                logger.error(f"Webhook charge.refunded error: {e}")

        # ----------------------------------------------------------------
        # transfer.reversed — admin reversed a Connect transfer in Stripe
        # Dashboard. Sync the matching artist_payout row to cancelled state.
        # ----------------------------------------------------------------
        elif event_type == "transfer.reversed":
            try:
                obj = _webhook_get_event_obj(event)
                transfer_id    = _webhook_get(obj, "id")
                amount_reversed = _webhook_get(obj, "amount_reversed") or 0
                amount_total    = _webhook_get(obj, "amount") or 0

                txn = conn.execute("""
                    SELECT t.id, t.gig_id, t.status, t.artist_id, g.venue_id,
                           v.venue_name, a.name as artist_name
                    FROM transactions t
                    JOIN gigs g ON t.gig_id = g.id
                    LEFT JOIN venues v ON v.id = g.venue_id
                    LEFT JOIN artists a ON a.id = t.artist_id
                    WHERE t.stripe_transfer_id = ?
                    LIMIT 1
                """, (transfer_id,)).fetchone()
                if txn:
                    is_full = amount_reversed >= amount_total and amount_total > 0
                    new_status = 'payment_cancelled' if is_full else txn["status"]
                    note = (
                        f"Stripe transfer {('FULL' if is_full else 'PARTIAL')} reversal "
                        f"${amount_reversed/100:.2f} of ${amount_total/100:.2f} "
                        f"({transfer_id}) — synced from webhook"
                    )
                    conn.execute("""
                        UPDATE transactions SET status = ?,
                            notes = COALESCE(notes || ' | ', '') || ?
                        WHERE id = ?
                    """, (new_status, note, txn["id"]))
                    conn.commit()
                    logger.info(f"Webhook transfer.reversed: txn {txn['id']} synced")
                    _wh_admin_alert(conn,
                        f"Transfer reversed — {txn['artist_name'] or 'artist'}",
                        f"<p>Stripe transfer reversal detected and DB synced.</p>"
                        f"<ul><li>Txn: #{txn['id']}</li>"
                        f"<li>Artist: {txn['artist_name']}</li>"
                        f"<li>Reversed: ${amount_reversed/100:.2f} of ${amount_total/100:.2f}</li>"
                        f"<li>New status: {new_status}</li></ul>")
                else:
                    logger.info(f"Webhook transfer.reversed: transfer {transfer_id} — no matching transaction")
            except Exception as e:
                logger.error(f"Webhook transfer.reversed error: {e}")

        # ----------------------------------------------------------------
        # charge.dispute.closed — chargeback resolved (won/lost/warning_closed)
        # ----------------------------------------------------------------
        elif event_type == "charge.dispute.closed":
            try:
                obj = _webhook_get_event_obj(event)
                dispute_status = _webhook_get(obj, "status") or "unknown"
                charge_id    = _webhook_get(obj, "charge")
                pi_from_evt  = _webhook_get(obj, "payment_intent")
                pi_id = pi_from_evt
                if not pi_id and charge_id:
                    try:
                        # This module has no top-level `import stripe` (see the comment at
                        # init_stripe): every other call site binds one locally. These three
                        # used a bare `stripe` that was never bound, so the lookup raised
                        # NameError, the surrounding except swallowed it, and pi_id stayed
                        # None -- leaving a DISPUTE unable to resolve its charge to a payment
                        # intent, and so potentially unmatched to its transaction. 2026-10-26.
                        _stripe_for_dispute, _ = init_stripe(db)
                        ch = _stripe_for_dispute.Charge.retrieve(charge_id)
                        pi_id = getattr(ch, "payment_intent", None)
                    except Exception:
                        pass

                if pi_id:
                    txn = conn.execute("""
                        SELECT t.id, t.gig_id, t.status, g.venue_id,
                               v.venue_name
                        FROM transactions t
                        JOIN gigs g ON t.gig_id = g.id
                        LEFT JOIN venues v ON v.id = g.venue_id
                        WHERE t.stripe_payment_intent_id = ?
                        LIMIT 1
                    """, (pi_id,)).fetchone()
                    if txn:
                        # Map Stripe dispute status → our internal status
                        # won           → dispute_won (we keep the charge)
                        # lost          → dispute_lost (venue won, charge reversed)
                        # warning_closed/warning_needs_response/warning_under_review → leave as disputed
                        if dispute_status == "won":
                            new_status = "dispute_won"
                        elif dispute_status == "lost":
                            new_status = "dispute_lost"
                        else:
                            new_status = txn["status"]
                        conn.execute("""
                            UPDATE transactions SET status = ?,
                                notes = COALESCE(notes || ' | ', '') || ?
                            WHERE id = ?
                        """, (new_status, f"Dispute closed: {dispute_status} — synced from webhook", txn["id"]))
                        # Audit fix (May 2026 part 9): on DISPUTE LOST the venue's
                        # bank reversed the charge — claw back affiliate earnings
                        # AND cancel any child artist_payout rows that haven't
                        # transferred yet. Children already in 'transferred'/'paid'
                        # are money out the door — admin must reverse_transfer
                        # individually via Tier-3.
                        clawback_children = 0
                        if new_status == "dispute_lost":
                            _kid_note = f"Auto-cancelled: parent txn #{txn['id']} dispute lost"
                            _res = conn.execute("""
                                UPDATE transactions
                                SET status = 'payment_cancelled',
                                    notes = COALESCE(notes || ' | ', '') || ?
                                WHERE parent_transaction_id = ?
                                  AND status IN ('scheduled','pending_transfer','charge_retry')
                            """, (_kid_note, txn["id"]))
                            try:
                                clawback_children = _res.rowcount or 0
                            except Exception:
                                clawback_children = 0
                        conn.commit()
                        if new_status == "dispute_lost":
                            try:
                                from backend.routes.affiliate import claw_back_affiliate_earnings
                                from backend.db import SessionLocal as _SL
                                _aff_db = _SL()
                                try:
                                    claw_back_affiliate_earnings(_aff_db, txn["id"], reason="charge.dispute.closed lost")
                                finally:
                                    _aff_db.close()
                            except Exception as _ace:
                                logger.warning(f"Affiliate clawback (dispute lost) error txn {txn['id']}: {_ace}")
                        logger.info(f"Webhook charge.dispute.closed: txn {txn['id']} → {new_status} (children cancelled={clawback_children})")
                        _wh_admin_alert(conn,
                            f"Dispute closed — {txn['venue_name']} ({dispute_status})",
                            f"<p>Stripe dispute on txn #{txn['id']} closed: <strong>{dispute_status}</strong>.</p>"
                            f"<p>Status updated to <code>{new_status}</code>.</p>"
                            + (f"<p>Cancelled <strong>{clawback_children}</strong> pending child payout(s).</p>" if clawback_children else "")
                            + ("<p>Any already-transferred child payouts need manual reverse_transfer in Admin → Payments.</p>" if new_status == "dispute_lost" else ""))
            except Exception as e:
                logger.error(f"Webhook charge.dispute.closed error: {e}")

        else:
            logger.info(f"Stripe webhook: unhandled event type '{event_type}' — ignored")

        # Audit fix (May 2026 part 9): event_id is now INSERTed atomically at
        # the TOP of the handler (race-free). The post-block insert was for
        # the older SELECT-then-INSERT pattern and is no longer needed — left
        # as a defensive no-op for safety if upfront insert was skipped due
        # to a sqlite hiccup.
        if event_id and _webhook_dedup_skip:
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO stripe_webhook_events (id, event_type, received_at) VALUES (?, ?, datetime('now'))",
                    (event_id, event_type)
                )
                conn.commit()
            except Exception as _wde:
                logger.warning(f"Webhook idempotency post-insert failed (Stripe may retry): {_wde}")

    except Exception as _herr:
        # Audit fix (May 2026 part 9): if the handler block raised AND we
        # claimed the event_id at the top, release it so Stripe's retry can
        # actually re-process — otherwise the row blocks future retries and
        # the event silently dies (the very bug part-6 was trying to fix).
        if event_id and _webhook_event_owned:
            try:
                conn.execute(
                    "DELETE FROM stripe_webhook_events WHERE id = ?",
                    (event_id,)
                )
                conn.commit()
            except Exception:
                pass
        raise
    finally:
        conn.close()

    return {"status": "ok"}


@router.get("/api/stripe/artist/{artist_id}/earnings-summary")
def get_artist_earnings_summary(artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Earnings summary: KPI totals + per-venue breakdown."""
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)
    artist = db.execute(text("SELECT user_id FROM artists WHERE id = :aid"), {"aid": artist_id}).mappings().first()
    if not artist:
        raise HTTPException(404, "Artist not found")
    uid = artist["user_id"]

    # Jul 2026 refactor: `t.artist_id` is authoritative on transactions —
    # dropped the `OR g.artist_id = :aid` fallback (legacy single-slot
    # pre-transaction-schema safety net, now unnecessary post-backfill).
    base_where = "t.artist_id = :aid AND t.status NOT IN ('payment_cancelled')"

    # All-time total paid out
    row = db.execute(text(f"""
        SELECT COALESCE(SUM(t.artist_payout_cents),0) as total
        FROM transactions t JOIN gigs g ON t.gig_id = g.id
        WHERE {base_where} AND t.status IN ('paid','transferred')
    """), {"aid": artist_id}).mappings().first()
    total_earned = (row["total"] or 0) / 100

    # This month
    row = db.execute(text(f"""
        SELECT COALESCE(SUM(t.artist_payout_cents),0) as total
        FROM transactions t JOIN gigs g ON t.gig_id = g.id
        WHERE {base_where} AND t.status IN ('paid','transferred')
          AND strftime('%Y-%m', g.date) = strftime('%Y-%m', 'now')
          -- clock-ok: an artist's own timezone is not modelled, so there
          -- is no better clock here than the platform's. The 5-8 hour
          -- skew can only move a gig on the 1st or the last of a month,
          -- between two totals the artist sees side by side.
    """), {"aid": artist_id}).mappings().first()
    earned_this_month = (row["total"] or 0) / 100

    # This year
    row = db.execute(text(f"""
        SELECT COALESCE(SUM(t.artist_payout_cents),0) as total
        FROM transactions t JOIN gigs g ON t.gig_id = g.id
        WHERE {base_where} AND t.status IN ('paid','transferred')
          AND strftime('%Y', g.date) = strftime('%Y', 'now')
          -- clock-ok: same as the month above, and a year boundary moves
          -- at most a few hours of one night.
    """), {"aid": artist_id}).mappings().first()
    earned_this_year = (row["total"] or 0) / 100

    # Pending (upcoming)
    # Audit fix (May 2026 part 9): 'transferred' previously appeared in BOTH
    # total_earned (above, paid+transferred) AND pending_payout — every
    # in-flight payout double-counted in the KPI tiles. Since 'transferred'
    # now means "dest_payment succeeded on Stripe" (the artist sees Paid in
    # their Express dashboard), it belongs in earned, not pending.
    row = db.execute(text(f"""
        SELECT COALESCE(SUM(t.artist_payout_cents),0) as total
        FROM transactions t JOIN gigs g ON t.gig_id = g.id
        WHERE {base_where} AND t.status IN ('scheduled','charged','pending','pending_transfer')
    """), {"aid": artist_id}).mappings().first()
    pending_payout = (row["total"] or 0) / 100

    # Gig count — use DISTINCT t.gig_id so multi-slot gigs where the artist
    # took multiple slots count as one gig (each slot creates its own
    # artist_payout transaction). Without DISTINCT, a 2-slot booking by the
    # same artist on one gig inflates the count to 2.
    row = db.execute(text(f"""
        SELECT COUNT(DISTINCT t.gig_id) as n FROM transactions t JOIN gigs g ON t.gig_id = g.id
        WHERE {base_where} AND t.status IN ('paid','transferred')
    """), {"aid": artist_id}).mappings().first()
    gigs_completed = row["n"] or 0

    # Per-venue breakdown — same DISTINCT t.gig_id treatment so a venue
    # where the artist booked two slots on one gig shows gig_count=1, not 2.
    # The total_payout_cents SUM is correct as-is (sum across all transactions
    # is the right earnings figure).
    rows = db.execute(text(f"""
        SELECT v.venue_name, v.id as venue_id,
               COUNT(DISTINCT t.gig_id) as gig_count,
               COALESCE(SUM(t.artist_payout_cents),0) as total_payout_cents,
               MAX(g.date) as last_gig
        FROM transactions t
        JOIN gigs g ON t.gig_id = g.id
        LEFT JOIN venues v ON v.id = g.venue_id
        WHERE {base_where} AND t.status IN ('paid','transferred')
        GROUP BY g.venue_id
        ORDER BY total_payout_cents DESC
    """), {"aid": artist_id}).mappings().all()
    per_venue = [{"venue_name": r["venue_name"] or "Unknown Venue", "venue_id": r["venue_id"],
                  "gig_count": r["gig_count"], "total_earned": (r["total_payout_cents"] or 0) / 100,
                  "last_gig": r["last_gig"]} for r in rows]

    # Earnings by month (last 12)
    rows = db.execute(text(f"""
        SELECT strftime('%Y-%m', g.date) as month,
               COUNT(*) as gigs,
               COALESCE(SUM(t.artist_payout_cents),0) as payout_cents
        FROM transactions t JOIN gigs g ON t.gig_id = g.id
        WHERE {base_where} AND t.status IN ('paid','transferred')
          AND g.date >= date('now','-12 months')   -- clock-ok: a
          -- twelve-month reporting window, where the 5-8 hour UTC skew
          -- cannot move a gig between months except on the very edge of
          -- the oldest one, which is already falling out of the chart.
          -- An artist's own timezone is not modelled, so there is no
          -- better clock to use here than the platform's.
        GROUP BY month ORDER BY month ASC
    """), {"aid": artist_id}).mappings().all()
    by_month = [{"month": r["month"], "gigs": r["gigs"], "earned": (r["payout_cents"] or 0) / 100} for r in rows]

    return {
        "total_earned": total_earned,
        "earned_this_month": earned_this_month,
        "earned_this_year": earned_this_year,
        "pending_payout": pending_payout,
        "gigs_completed": gigs_completed,
        "per_venue": per_venue,
        "by_month": by_month,
    }
