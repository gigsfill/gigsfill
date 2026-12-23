# backend/routes/onboarding.py — Setup Checklist API

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from backend.db import get_db
from backend.routes.auth import get_current_user
from datetime import datetime

router = APIRouter()


def _check_entity_access(db, user, entity_type, entity_id):
    """Verify user owns or has access to this entity.
    Jul 2026 audit: added deleted_at IS NULL — a tombstoned entity should
    never appear in a live onboarding checklist."""
    if entity_type == 'venue':
        row = db.execute(text("""
            SELECT v.id FROM venues v
            WHERE v.id = :eid AND v.deleted_at IS NULL AND (
                v.user_id = :uid
                OR EXISTS (SELECT 1 FROM entity_users eu WHERE eu.entity_type = 'venue'
                           AND eu.entity_id = :eid AND eu.user_id = :uid)
            )
        """), {"eid": entity_id, "uid": user.id}).fetchone()
    elif entity_type == 'affiliate':
        # Affiliates are users themselves — entity_id is the user_id and only
        # the user can access their own affiliate checklist.
        if int(entity_id) != int(user.id):
            raise HTTPException(403, "Access denied")
        return
    else:
        row = db.execute(text("""
            SELECT a.id FROM artists a
            WHERE a.id = :eid AND a.deleted_at IS NULL AND (
                a.user_id = :uid
                OR EXISTS (SELECT 1 FROM entity_users eu WHERE eu.entity_type = 'artist'
                           AND eu.entity_id = :eid AND eu.user_id = :uid)
            )
        """), {"eid": entity_id, "uid": user.id}).fetchone()
    if not row:
        raise HTTPException(403, "Access denied")


# ── Venue checklist items ─────────────────────────────────────────────

VENUE_TASKS = [
    {
        "key": "email_notifications",
        "title": "Email Notifications",
        "description": "Configure automated emails sent to your preferred artists.",
        "mandatory": False,
    },
    {
        "key": "payments",
        "title": "Payments",
        "description": "Enter your Venue's credit card with Stripe. Artists will be paid from this card.",
        "mandatory": True,
    },
    {
        "key": "contract_settings",
        "title": "Contract Settings",
        "description": "If Venue requires contracts, setup contract handling here.",
        "mandatory": False,
    },
    {
        "key": "tax_settings",
        "title": "Tax Settings",
        "description": "Does Venue require Artists to have an updated W-9 on file?",
        "mandatory": True,
    },
    # 2026-12-23, the owner: *"make sure a new venue the checklist they have
    # to complete routes to the correct page for PRO licensing since we moved
    # its location."* There was no such step before -- the panel sat on the
    # profile page, which the checklist reaches only as "Edit Venue Profile",
    # and it has moved to Settings -> PRO Licensing. A venue finishing this
    # list would never have been shown it.
    #
    # NOT mandatory, deliberately. A mandatory task that is not complete
    # sets `all_complete` false, which is what refuses the Add Gig modal --
    # so making this one mandatory would stop every venue posting a gig
    # until it opened a panel whose every field is optional. Visit-based,
    # like Email Notifications and Contract Settings.
    #
    # Existing venues are seeded as having visited it (see `db.py`'s
    # backfill), because adding a row to this list otherwise re-opens the
    # checklist popup for every venue that had already finished it.
    {
        "key": "pro_licensing",
        "title": "PRO Licensing",
        "description": "Record your ASCAP, BMI, SESAC and GMR license numbers, and choose whether to recover part of the annual fee from artist pay.",
        "mandatory": False,
    },
    {
        "key": "edit_profile",
        "title": "Edit Venue Profile",
        "description": "Finish your Venue's profile. A complete profile will limit Artist questions later.",
        "mandatory": False,
    },
]

# ── Artist checklist items ────────────────────────────────────────────

ARTIST_TASKS = [
    # Jul 2026: Tax Information moved AHEAD of Payments so filling out the W-9
    # first pre-fills the Stripe Connect onboarding (legal name / address / TIN),
    # saving the artist from re-typing the same fields. See
    # backend/routes/tax.py:build_stripe_individual_from_w9 for the pre-fill
    # helper wired into Account.create.
    {
        "key": "tax_info",
        "title": "Tax Information (do this first)",
        "description": "Complete your W-9. If you fill it out before setting up Payments below, we'll pre-fill your Stripe onboarding with your legal name, address, and TIN so you don't type them twice. Some venues also require an up-to-date W-9 to book you.",
        "mandatory": True,
    },
    {
        "key": "payments",
        "title": "Payments",
        "description": "Enter your Payout Account with Stripe. Your earnings will be paid to this account. If you completed the W-9 above first, Stripe onboarding starts already filled in.",
        "mandatory": True,
    },
    {
        "key": "edit_profile",
        "title": "Edit Artist Profile",
        "description": "Finish your Artist profile. A complete profile will help Venues approve your preferred artist request.",
        "mandatory": False,
    },
]

# ── Affiliate checklist items ─────────────────────────────────────────
# Triggered when a user has at least one affiliate_referrals row pointing at
# them (i.e. a venue signed up via their link or was manually linked).
#
# 2026-10-15: the `w9_filed` task was removed along with the per-user W-9 UI.
# A W-9 is now filed per ARTIST, on that artist's Legal/Taxes tab, which is
# the only copy any payout or 1099 actually reads. Leaving the task here
# would have put an uncompletable "File W-9" item on the checklist, since
# the form it pointed at no longer exists. `_check_affiliate_mandatory`
# still answers for the key so any stored row stays readable.

AFFILIATE_TASKS = [
    {
        "key": "stripe_setup",
        "title": "Set up Stripe",
        "description": "Connect Stripe so we can pay your quarterly affiliate commissions directly to your bank account.",
        "mandatory": True,
    },
]


def _venue_payments_description(db, venue_id, default):
    """The Payments task, in the venue's own arrangement.

    2026-11-15, converting the first demo venue into a real one. The task
    read "Enter your Venue's credit card with Stripe. Artists will be paid
    from this card." — which is the OPPOSITE of what happens on self-pay,
    where the venue settles with the artist on the night and the card is
    only billed for the monthly booking fee. This is the first screen a new
    venue meets, and getting a venue's own money backwards on it is not a
    wording quibble.

    The card stays mandatory in every arrangement, so only the sentence
    changes. Wording follows venue-billing-mode.js, which is where a venue
    reads about the two arrangements.
    """
    from backend.services import billing_mode as bm
    mode = bm.current_mode(db, venue_id)
    if mode == bm.SELF_PAY:
        return ("Enter your Venue's credit card with Stripe. You pay your "
                "artists directly, so this card is only billed for your "
                "monthly GigsFill booking fee.")
    if mode == bm.FREE_TRIAL:
        # Nothing to do, not "do this but it won't be charged": on a free
        # trial this task is already satisfied (see _check_venue_mandatory),
        # and it becomes outstanding the moment the trial is turned off.
        return ("Nothing to do while your free trial runs — GigsFill charges "
                "you nothing at all. We'll ask for a card when the trial ends.")
    return default


def _check_venue_mandatory(db, entity_id, task_key):
    """Check if a mandatory venue task is actually complete"""
    if task_key == "payments":
        # 2026-11-15, found on the first real venue. This used to test
        # `stripe_customer_id`, which Stripe creates the moment the Payments
        # tab is opened — so the mandatory task read "done" for a venue with
        # NO CARD (`cus_…` present, `pm_…` empty), the Add Gig gate let them
        # through, and `/payment-status` then suspended them and hid their
        # listings from search. What the charge path actually needs is a
        # usable payment method, which a card and a verified bank account
        # both land in.
        from backend.services import billing_mode as bm
        if not bm.card_required(db, entity_id):
            # A demo venue can never have one; a free trial is the absence
            # of billing. Turning the trial off makes this task outstanding
            # again, which is what pops the checklist.
            return True
        row = db.execute(text("""
            SELECT stripe_payment_method_id FROM entity_payment_settings
            WHERE entity_type = 'venue' AND entity_id = :eid
            AND stripe_payment_method_id IS NOT NULL
            AND stripe_payment_method_id != ''
        """), {"eid": entity_id}).fetchone()
        return row is not None

    if task_key == "tax_settings":
        row = db.execute(text("""
            SELECT id FROM venue_tax_settings WHERE venue_id = :vid
        """), {"vid": entity_id}).fetchone()
        return row is not None

    return False


def _check_artist_mandatory(db, entity_id, task_key):
    """Check if a mandatory artist task is actually complete"""
    if task_key == "payments":
        row = db.execute(text("""
            SELECT stripe_connect_account_id, stripe_connect_onboarding_complete
            FROM entity_payment_settings
            WHERE entity_type = 'artist' AND entity_id = :eid
            AND stripe_connect_account_id IS NOT NULL
            AND stripe_connect_onboarding_complete = 1
        """), {"eid": entity_id}).fetchone()
        return row is not None

    if task_key == "tax_info":
        # Jul 2026: use tax.py's TZ-aware helper so the "current tax year" flip
        # happens at midnight in the platform's timezone, not UTC. Otherwise a
        # west-coast venue whose New Year's Eve W-9 was saved just after 4 PM
        # PDT would show as "current" ~8 hours before the calendar year actually
        # changed in their local time.
        from backend.routes.tax import _current_tax_year
        current_year = _current_tax_year(db)
        row = db.execute(text("""
            SELECT id FROM w9_forms
            WHERE entity_type = 'artist' AND entity_id = :eid
            AND tax_year >= :yr
        """), {"eid": entity_id, "yr": current_year}).fetchone()
        return row is not None

    return False


def _check_affiliate_mandatory(db, entity_id, task_key):
    """Check if a mandatory affiliate task is complete.
    entity_id is the user's id (affiliates are users, not separate entities).
    Stripe Connect account for affiliate payouts lives on entity_payment_settings
    with entity_type='user' (see affiliate.py:341 etc). W-9 lives in w9_forms with
    entity_type='user' (the per-user W-9 used for affiliate 1099s)."""
    if task_key == "stripe_setup":
        row = db.execute(text("""
            SELECT 1 FROM entity_payment_settings
            WHERE entity_type = 'user' AND entity_id = :uid
              AND affiliate_stripe_connect_account_id IS NOT NULL
              AND affiliate_stripe_connect_account_id != ''
              AND COALESCE(affiliate_stripe_connect_onboarding_complete, 0) = 1
        """), {"uid": entity_id}).fetchone()
        return row is not None

    if task_key == "w9_filed":
        # Jul 2026: use tax.py's TZ-aware helper so the "current tax year" flip
        # happens at midnight in the platform's timezone, not UTC. Otherwise a
        # west-coast venue whose New Year's Eve W-9 was saved just after 4 PM
        # PDT would show as "current" ~8 hours before the calendar year actually
        # changed in their local time.
        from backend.routes.tax import _current_tax_year
        current_year = _current_tax_year(db)
        # User-level W-9 (entity_type='user') is the canonical record for
        # affiliate payouts — see tax.py:save_user_w9.
        row = db.execute(text("""
            SELECT id FROM w9_forms
            WHERE entity_type = 'user'
              AND entity_id = :uid
              AND tax_year >= :yr
        """), {"uid": entity_id, "yr": current_year}).fetchone()
        return row is not None

    return False


def _user_is_affiliate(db, user_id):
    """A user becomes an affiliate the moment at least one venue is linked
    to them via affiliate_referrals. We use this gate to suppress the
    checklist for users who haven't yet had a referral land."""
    row = db.execute(text(
        "SELECT 1 FROM affiliate_referrals WHERE affiliate_user_id = :uid LIMIT 1"
    ), {"uid": user_id}).fetchone()
    return row is not None


_VALID_ENTITY_TYPES = ("venue", "artist", "affiliate")

_TASK_BY_TYPE = {
    "venue":     (VENUE_TASKS,     _check_venue_mandatory),
    "artist":    (ARTIST_TASKS,    _check_artist_mandatory),
    "affiliate": (AFFILIATE_TASKS, _check_affiliate_mandatory),
}


@router.get("/api/onboarding/{entity_type}/{entity_id}")
def get_onboarding_checklist(entity_type: str, entity_id: int,
                              user=Depends(get_current_user), db=Depends(get_db)):
    """Get onboarding checklist with completion statuses"""
    if entity_type not in _VALID_ENTITY_TYPES:
        raise HTTPException(400, "Invalid entity type")

    _check_entity_access(db, user, entity_type, entity_id)

    # Affiliate checklist is only relevant once at least one referral exists —
    # for users with no linked venues yet, return an empty list so the
    # frontend doesn't pop a useless modal.
    if entity_type == "affiliate" and not _user_is_affiliate(db, entity_id):
        return {"tasks": [], "all_complete": True, "is_affiliate": False}

    # Get visit-based completions
    visits = db.execute(text("""
        SELECT task_key FROM onboarding_visits
        WHERE entity_type = :etype AND entity_id = :eid
    """), {"etype": entity_type, "eid": entity_id}).fetchall()
    visited_keys = {r[0] for r in visits}

    tasks, check_fn = _TASK_BY_TYPE[entity_type]

    result = []
    all_complete = True
    for task in tasks:
        if task["mandatory"]:
            completed = check_fn(db, entity_id, task["key"])
        else:
            completed = task["key"] in visited_keys

        if not completed:
            all_complete = False

        description = task["description"]
        if entity_type == "venue" and task["key"] == "payments":
            description = _venue_payments_description(db, entity_id, description)

        result.append({
            "key": task["key"],
            "title": task["title"],
            "description": description,
            "mandatory": task["mandatory"],
            "completed": completed,
        })

    return {"tasks": result, "all_complete": all_complete, "is_affiliate": True if entity_type == "affiliate" else None}


@router.post("/api/onboarding/{entity_type}/{entity_id}/{task_key}/visit")
def mark_task_visited(entity_type: str, entity_id: int, task_key: str,
                      user=Depends(get_current_user), db=Depends(get_db)):
    """Mark a visit-based task as completed"""
    if entity_type not in _VALID_ENTITY_TYPES:
        raise HTTPException(400, "Invalid entity type")

    _check_entity_access(db, user, entity_type, entity_id)

    db.execute(text("""
        INSERT OR IGNORE INTO onboarding_visits (entity_type, entity_id, task_key, visited_at)
        VALUES (:etype, :eid, :tkey, CURRENT_TIMESTAMP)
    """), {"etype": entity_type, "eid": entity_id, "tkey": task_key})
    db.commit()

    return {"ok": True}
