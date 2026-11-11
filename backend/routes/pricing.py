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
    tiers = _pf.parse_tiers(settings.get("platform_fee_tiers"))
    if tiers:
        headline_pct = float(tiers[0][1])
        steps_down = any(float(t[1]) < headline_pct for t in tiers[1:])
        first_threshold = (tiers[0][0] or 0) / 100.0
    else:
        headline_pct = (venue_pct or 0.0) + (artist_pct or 0.0)
        steps_down = False
        first_threshold = 0.0

    _denom = (venue_pct or 0.0) + (artist_pct or 0.0)
    _v_share = (venue_pct or 0.0) / _denom if _denom else 0.0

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
        "venue_rate_percent":     round(headline_pct * _v_share, 4),
        "artist_rate_percent":    round(headline_pct * (1.0 - _v_share), 4)
                                  if _denom else 0.0,
        "rate_steps_down":        steps_down,
        "rate_step_dollars":      first_threshold if steps_down else 0.0,
    }
