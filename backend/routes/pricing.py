"""
Public pricing endpoint — surfaces the platform fee settings so the
marketing homepage (and any other public page) can render current
pricing without hard-coding it.

Aug 12 2026: added so the "For Artists" / "For Venues" homepage
modals can pull the actual admin-configured fee % / min fee, instead
of the pre-launch hard-coded "5%" that would silently drift if admin
changed the platform_fee_percent in Admin → Platform Settings.

Endpoint is intentionally unauthenticated + cheap (single 3-row
platform_settings SELECT, no per-user data). Response is safe to
cache aggressively client-side.
"""

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text

from backend.db import get_db
from backend.rate_limiter import limiter

router = APIRouter()


def _self_pay_block(db, fee_settings):
    """What the public panel says about paying the artist directly.

    Both halves come from the code that owns them:
    `self_pay_billing.read_settings` for whether it is offered and when
    it is billed, `platform_fees.self_pay_summary` for the one sentence
    that states the price. Neither is restated here -- a second copy of a
    price on a public page is how the page and the invoice drift apart.
    """
    from backend.services import platform_fees as _pf
    try:
        from backend.services import self_pay_billing as _spb
        cfg = _spb.read_settings(db)
    except Exception:
        # A failed read must not blank the whole pricing panel.
        cfg = {"enabled": False, "billing_day": 1}
    return {
        "self_pay_enabled": bool(cfg.get("enabled")),
        "self_pay_fee_type": (fee_settings.get("self_pay_fee_type")
                              or "flat").strip().lower(),
        "self_pay_summary": _pf.self_pay_summary(fee_settings),
        "self_pay_billing_day": cfg.get("billing_day", 1),
    }


@router.get("/api/pricing")
@limiter.limit("120/minute")
def get_public_pricing(request: Request, venue_id: int | None = None, db=Depends(get_db)):
    """Return the current platform fee settings + per-side computed
    breakdown so the homepage doesn't have to duplicate the fee-split
    math. Keeps display in perfect sync with the payout math in
    routes/stripe_connect.py / payout_scheduler.py.

    Response shape:
      {
        "fee_percent":         5,            // total platform fee %
        "min_fee_dollars":     5.0,          // total minimum fee $
        "max_fee_dollars":     30.0,         // per-gig cap, 0 = none
        "fee_split":           "split",      // legacy mode, kept for callers
        "venue_fee_percent":   5,            // what the venue actually pays
        "artist_fee_percent":  0,            // what the artist actually pays
        "venue_min_fee_dollars": 5.0,
        "artist_min_fee_dollars": 0.0,
      }
    """
    # Every key the fee code reads, not a hand-written subset: this page
    # quotes what a booking is charged, so it has to see what the charge
    # sees. `platform_fee_tiers` was missing from the old list, which is
    # how the panel came to print the venue's SHARE of the fee (100%) as
    # though it were the rate.
    from backend.services import platform_fees as _pf

    settings = {}
    try:
        rows = db.execute(text(
            "SELECT setting_key, setting_value FROM platform_settings"
        )).fetchall()
        wanted = set(_pf.SETTING_KEYS)
        settings = {r[0]: r[1] for r in rows if r[0] in wanted}
    except Exception:
        pass

    def _f(k, default):
        try:
            return float(settings.get(k, default))
        except Exception:
            return default

    fee_percent = _f("platform_fee_percent", 10.0)
    min_fee_dollars = _f("platform_min_fee", 0.0)
    fee_split = settings.get("platform_fee_split") or "split"

    # 2026-09-29: optional ?venue_id= makes this venue-specific. A venue
    # that elected to cover the artist's share behaves as 'venue_only'
    # for its own bookings, so the marketing//modal display must reflect
    # that rather than the platform default — otherwise an artist looking
    # at a fee-absorbing venue's gig sees a deduction that won't happen.
    venue_absorbs = False
    if venue_id:
        try:
            _row = db.execute(
                text("SELECT absorbs_artist_fee FROM venues WHERE id = :vid"),
                {"vid": venue_id},
            ).mappings().first()
            venue_absorbs = bool(_row and int(_row.get("absorbs_artist_fee") or 0))
        except Exception:
            venue_absorbs = False
    if venue_absorbs:
        fee_split = "venue_only"

    # 2026-10-12: this used to re-derive the two sides from `fee_percent`
    # and the legacy three-way `platform_fee_split`, which stopped being the
    # truth on 2026-10-06 when the venue and artist percentages became
    # independent. With venue 5% / artist 0% it reported 2.5% each — this
    # page told artists they pay a fee they do not pay. It now asks the same
    # module production charges from, and splits the minimum with the same
    # function, so marketing copy cannot drift from the invoice again.
    venue_pct, artist_pct = _pf.resolve_percents(settings)
    if venue_absorbs:
        venue_pct, artist_pct = (venue_pct or 0.0) + (artist_pct or 0.0), 0.0
    _min_cents = int(round(min_fee_dollars * 100))
    _v_min_cents, _a_min_cents = _pf.split_total(_min_cents, venue_pct, artist_pct)
    venue_min = _v_min_cents / 100.0
    artist_min = _a_min_cents / 100.0
    max_fee_dollars = _f("platform_max_fee", 0.0)

    # ── what a booking is actually charged ──────────────────────────────
    #
    # 2026-11-11. `venue_fee_percent` is the venue's SHARE of the fee, and
    # with the artist free that share is 100 — so the homepage was printing
    # "100% per booked gig" at anyone reading the pricing panel. The rate
    # itself comes from `platform_fee_tiers`, which is what
    # `gross_fee_cents` charges whenever it is set, and the flat percents
    # only decide who pays. Two numbers, and the panel had the wrong one.
    #
    # The headline is the FIRST tier: progressive, so a gig pays it on its
    # first dollars and real gigs ($200-$500) pay it on all of them. When
    # later tiers are cheaper the page says so rather than quoting a rate
    # that silently improves.
    # One copy of this arithmetic, in platform_fees, because a venue's own
    # billing panel quotes the same price and a second copy is how the two
    # drift apart.
    _rates = _pf.headline_rates(settings, venue_absorbs=venue_absorbs)

    return {
        "fee_percent":            fee_percent,
        "min_fee_dollars":        min_fee_dollars,
        "max_fee_dollars":        max_fee_dollars,
        "fee_split":              fee_split,
        "venue_fee_percent":      venue_pct,
        "artist_fee_percent":     artist_pct,
        "venue_min_fee_dollars":  venue_min,
        "artist_min_fee_dollars": artist_min,
        "venue_absorbs_artist_fee": venue_absorbs,
        # The rate each side pays on a gig, as opposed to their share of
        # the fee. This is what the pricing panels print.
        "venue_rate_percent":     _rates["venue_rate_percent"],
        "artist_rate_percent":    _rates["artist_rate_percent"],
        "rate_steps_down":        _rates["steps_down"],
        "rate_step_dollars":      _rates["step_dollars"],
        # ── the second way a venue can pay (2026-11-24) ──────────────
        #
        # The owner: *"Pricing, we need to tweak since there are two
        # options now...use admin setup to put actual numbers here."*
        #
        # A venue either lets GigsFill process the money -- the per-gig
        # rate above -- or pays the artist directly and is billed for the
        # booking. The public panel described only the first, so the
        # second had no price anywhere a prospect could see it.
        #
        # Read from the SAME functions the admin screen and the billing
        # sweep read, never restated: `self_pay_summary` is the one
        # sentence that describes this price, and a second copy of it on
        # the homepage is how the two come to disagree.
        # `settings` here is FILTERED to `platform_fees.SETTING_KEYS`, and
        # the enabled flag and the billing day are not in it -- reading
        # them from this dict returned False and 1 for a venue the sweep
        # considers enabled on day 1. `self_pay_billing.read_settings` is
        # the function the SWEEP itself uses, so the panel and the biller
        # cannot disagree about whether this option is even offered.
        **_self_pay_block(db, settings),
    }
