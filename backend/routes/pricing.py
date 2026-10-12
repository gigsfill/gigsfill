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
    settings = {}
    try:
        for r in db.execute(text(
            "SELECT setting_key, setting_value FROM platform_settings "
            "WHERE setting_key IN ('platform_fee_percent', "
            "'platform_fee_split', 'platform_min_fee', 'platform_max_fee', "
            "'platform_fee_venue_percent', 'platform_fee_artist_percent')"
        )).fetchall():
            settings[r[0]] = r[1]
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
    from backend.services import platform_fees as _pf
    venue_pct, artist_pct = _pf.resolve_percents(settings)
    if venue_absorbs:
        venue_pct, artist_pct = (venue_pct or 0.0) + (artist_pct or 0.0), 0.0
    _min_cents = int(round(min_fee_dollars * 100))
    _v_min_cents, _a_min_cents = _pf.split_total(_min_cents, venue_pct, artist_pct)
    venue_min = _v_min_cents / 100.0
    artist_min = _a_min_cents / 100.0
    max_fee_dollars = _f("platform_max_fee", 0.0)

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
    }
