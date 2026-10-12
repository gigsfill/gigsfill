"""Who pays the platform fee, and how much.

One source of truth. The split used to live in five places — `_apply_fee_split`
in routes/gigs.py plus four hand-rolled copies in routes/stripe_connect.py —
which is exactly the shape of bug that charges a venue one number and pays an
artist against another.

**The model.** `platform_fee_venue_percent` and `platform_fee_artist_percent`
are independent and are the source of truth. The total commission is their
sum, floored by `platform_min_fee`, and that total is divided between the two
sides in proportion to the percentages. Money then moves as:

    venue is charged  = gig pay + venue_fee
    artist receives   = gig pay - artist_fee

Before 2026-10-06 this was a single `platform_fee_percent` plus a three-way
`platform_fee_split` mode (venue_only / artist_only / 50-50), which could not
express something like 7% venue and 3% artist. The old keys are still written
— `platform_fee_percent` is maintained as the sum — because roughly twenty
call sites legitimately only want "what is the total fee", and rewriting them
all would have been a much larger blast radius across payment code for no
behavioural gain.
"""

DEFAULT_VENUE_PCT = 5.0
DEFAULT_ARTIST_PCT = 5.0

SETTING_KEYS = (
    "platform_fee_venue_percent",
    "platform_fee_artist_percent",
    "platform_fee_percent",
    "platform_fee_split",
    "platform_min_fee",
    "platform_max_fee",
)


def _f(settings, key, default):
    try:
        v = settings.get(key)
        if v is None or str(v).strip() == "":
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def resolve_percents(settings):
    """(venue_pct, artist_pct) from a settings dict.

    Falls back to the pre-2026-10-06 keys when the new ones are absent, so a
    database that has not been migrated yet keeps charging exactly what it
    charged yesterday rather than silently dropping to a default.
    """
    if settings.get("platform_fee_venue_percent") not in (None, "") or \
       settings.get("platform_fee_artist_percent") not in (None, ""):
        return (_f(settings, "platform_fee_venue_percent", 0.0),
                _f(settings, "platform_fee_artist_percent", 0.0))

    total = _f(settings, "platform_fee_percent", DEFAULT_VENUE_PCT + DEFAULT_ARTIST_PCT)
    mode = (settings.get("platform_fee_split") or "split").strip()
    if mode == "venue_only":
        return total, 0.0
    if mode == "artist_only":
        return 0.0, total
    return total / 2.0, total / 2.0


def split_total(total_fee_cents, venue_pct, artist_pct, venue_absorbs=False):
    """Divide an already-computed total between the two sides, in whole cents.

    `venue_absorbs` wins over the configured split: a venue that elected to
    cover the artist's share covers it even if the platform default changes
    afterwards. At booking time this is read from the transaction's own
    snapshot, never from the live venue flag — see the note on
    `transactions.venue_absorbed_artist_fee`.

    The venue side floors and the artist absorbs the remainder, matching the
    `total // 2` / `total - venue` behaviour this replaces, so a 50/50 config
    produces byte-identical numbers to the old code.
    """
    total_fee_cents = int(total_fee_cents or 0)
    if total_fee_cents <= 0:
        return 0, 0
    if venue_absorbs:
        return total_fee_cents, 0

    denom = (venue_pct or 0.0) + (artist_pct or 0.0)
    if denom <= 0:
        # Both sides zero but a minimum fee still produced a total: there is
        # no configured payer, so charge nobody rather than inventing one.
        return 0, 0
    venue_fee = int(total_fee_cents * (venue_pct or 0.0) / denom)
    return venue_fee, total_fee_cents - venue_fee


def apply_bounds(total_cents, min_fee_cents=0, max_fee_cents=0):
    """Floor a computed total by the minimum, then ceiling it by the cap.

    Exists because five call sites compute their own total — booking, settle,
    reinstate, cancel-audit and the pay-increase path — each with its own
    percentage handling (one applies a per-venue `fee_pct_override`).
    Centralising the *bounds* rather than the whole calculation keeps those
    differences intact while making the cap impossible to apply in four
    places and forget in the fifth, which is how a venue ends up charged one
    number while the transaction records another.

    A `max_fee_cents` of 0 or absent means no cap, so an un-migrated database
    keeps charging exactly what it charged yesterday.
    """
    total = max(int(total_cents or 0), int(min_fee_cents or 0))
    if max_fee_cents and int(max_fee_cents) > 0:
        total = min(total, int(max_fee_cents))
    return total


def bounds_cents(settings):
    """(min_fee_cents, max_fee_cents) from a settings dict."""
    return (int(_f(settings, "platform_min_fee", 0.0) * 100),
            int(_f(settings, "platform_max_fee", 0.0) * 100))


def total_fee_cents(amount_cents, venue_pct, artist_pct, min_fee_cents=0,
                    max_fee_cents=0):
    """Commission on `amount_cents`, floored by the platform minimum.

    A configuration charging nothing charges nothing — the minimum must not
    resurrect a fee on a platform deliberately set to 0%, which is how
    free-trial and promo venues are run.
    """
    denom = (venue_pct or 0.0) + (artist_pct or 0.0)
    if denom <= 0:
        return 0
    return apply_bounds(int(int(amount_cents or 0) * denom / 100.0),
                        min_fee_cents, max_fee_cents)


def compute(amount_cents, settings, venue_absorbs=False):
    """One call: amount + settings → (venue_fee_cents, artist_fee_cents)."""
    venue_pct, artist_pct = resolve_percents(settings)
    min_cents, max_cents = bounds_cents(settings)
    total = total_fee_cents(amount_cents, venue_pct, artist_pct, min_cents, max_cents)
    return split_total(total, venue_pct, artist_pct, venue_absorbs)
