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
behavioral gain.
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
    # 2026-11-06, see "The schedule" below.
    "platform_fee_tiers",
    "platform_fee_min_margin",
    "stripe_processing_fee_percent",
    "stripe_per_transaction_fee",
    "stripe_connect_fee_percent",
    "stripe_connect_per_payout_fee",
    # Self-pay venues — see self_pay_fee_cents below.
    "self_pay_fee_type",
    "self_pay_flat_fee",
    "self_pay_fee_percent",
)

# Fallbacks only — the live values come from platform_settings so they can be
# changed without a deploy. These match Stripe's published US pricing as of
# 2026-11: 2.9% + 30c on a card charge, 0.25% + 25c on an Express payout.
DEFAULT_CARD_PCT = 2.9
DEFAULT_CARD_FIXED = 0.30
DEFAULT_CONNECT_PCT = 0.25
DEFAULT_CONNECT_FIXED = 0.25
DEFAULT_MIN_MARGIN = 0.50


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
    `total // 2` / `total - venue` behavior this replaces, so a 50/50 config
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
    """Flat-percent commission. NOT the entry point — use `gross_fee_cents`.

    Kept because it expresses the flat-percent rule on its own and is useful
    for reasoning about it, but it knows nothing about the tier schedule and
    nothing about the cost backstop. Calling it directly is how the billing
    page ends up quoting a fee the booking path will not charge.

    Commission on `amount_cents`, floored by the platform minimum.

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
    """One call: amount + settings → (venue_fee_cents, artist_fee_cents).

    2026-11-07: this used to compute its own total via `total_fee_cents`,
    which predates the tier schedule — so with tiers configured it returned a
    split of the OLD flat-percent total and disagreed with what bookings
    actually charge. On a $1,000 gig under `500:10,1500:7,0:5` the real fee is
    $85, and this returned a venue share of $50; at venue 10% / artist 0% it
    returned $100, a share larger than the whole fee.

    Nothing in the payment path called it — the five live sites all call
    `gross_fee_cents` — but it is the function whose name and docstring invite
    use, so it was a trap rather than a bug. It now delegates, which is the
    only way "one source of truth" is true.
    """
    total = gross_fee_cents(amount_cents, settings)
    venue_pct, artist_pct = resolve_percents(settings)
    return split_total(total, venue_pct, artist_pct, venue_absorbs)


# ── The schedule ────────────────────────────────────────────────────────
#
# Until 2026-11-06 the fee was a flat percent with a fixed-dollar cap
# (`platform_max_fee`, $50). That is structurally unsound: the fee stops
# growing but the cost of collecting it does not. Stripe takes a percentage
# of the whole charge plus a percentage of the payout, so past some gig size
# the cap is smaller than the cost and the platform pays to process a
# booking. With 5% / $50 the crossover was **$1,523.81** of gig pay — a
# $2,000 gig lost $15.00 and a $5,000 gig lost $109.50. Raising the cap only
# moves the crossover; any fixed cap has one.
#
# A cap that has to keep moving is not a cap, so it is replaced by an honest
# declining schedule: marginal tiers, like tax brackets. The rate genuinely
# falls as a gig gets bigger — which is the discount the cap was trying to
# express — while the fee keeps growing, so it never falls under cost.
#
# `platform_fee_tiers` is "upto:percent" pairs, cheapest-first, where an
# `upto` of 0 (or the last entry) means "and everything above":
#
#     "500:10, 1500:7, 0:5"
#       → 10% on the first $500, 7% on $500-$1,500, 5% beyond
#       → a $300 gig pays 10%; a $2,000 gig pays 7.2% overall; $5,000 pays 5.9%
#
# Leave it blank to go back to a single flat percentage from
# `platform_fee_venue_percent` + `platform_fee_artist_percent`. A flat rate
# is therefore just a one-tier schedule ("0:10" is "10% of everything"), so
# the pricing model is configuration, not code.
#
# `platform_max_fee` still works and is still honoured, for a deliberate
# promotional cap. It is no longer load-bearing, and `assert_profitable`
# below stops it — or any other misconfiguration — from costing money.


def parse_tiers(spec):
    """"500:10,1500:7,0:5" → [(50000, 10.0), (150000, 7.0), (None, 5.0)].

    Thresholds are returned in CENTS. A threshold of 0, empty, or the final
    entry means unbounded. Anything unparseable yields [] so the caller falls
    back to the flat percentage rather than charging a number nobody chose.
    """
    if not spec or not str(spec).strip():
        return []
    out = []
    try:
        for part in str(spec).split(","):
            part = part.strip()
            if not part:
                continue
            upto_s, _, pct_s = part.partition(":")
            if not _:
                return []
            pct = float(pct_s)
            upto = float(upto_s)
            out.append((None if upto <= 0 else int(round(upto * 100)), pct))
    except (TypeError, ValueError):
        return []
    if not out:
        return []
    # Cheapest-first, unbounded last. A caller writing them out of order gets
    # the order they meant rather than a silently different price.
    bounded = sorted((t for t in out if t[0] is not None), key=lambda t: t[0])
    unbounded = [t for t in out if t[0] is None]
    tiers = bounded + unbounded[:1]
    # The top tier must be unbounded or a gig above the last threshold pays
    # nothing on the excess.
    if tiers and tiers[-1][0] is not None:
        tiers[-1] = (None, tiers[-1][1])
    return tiers


def tiered_fee_cents(amount_cents, tiers):
    """Marginal fee over `tiers`. Each band charges only its own slice."""
    amount_cents = int(amount_cents or 0)
    if amount_cents <= 0 or not tiers:
        return 0
    fee = 0.0
    prev = 0
    for upto, pct in tiers:
        if amount_cents <= prev:
            break
        top = amount_cents if upto is None else min(amount_cents, upto)
        fee += (top - prev) * (pct / 100.0)
        prev = top if upto is None else upto
    return int(fee)


# ── Cost, and the guarantee that a booking never loses money ───────────


def processing_cost_cents(amount_cents, fee_cents, settings):
    """What Stripe takes to collect `amount + fee` and pay out `amount`.

    Two charges, not one, and this is the part that made the old cap unsafe:
    the card fee applies to the WHOLE amount the venue is charged — the gig
    pay plus our own fee — while the Connect fee applies to the payout. Both
    have a percentage component, so both grow without limit.
    """
    amount_cents = max(0, int(amount_cents or 0))
    fee_cents = max(0, int(fee_cents or 0))
    charged = amount_cents + fee_cents

    card_pct = _f(settings, "stripe_processing_fee_percent", DEFAULT_CARD_PCT) / 100.0
    card_fixed = _f(settings, "stripe_per_transaction_fee", DEFAULT_CARD_FIXED) * 100
    conn_pct = _f(settings, "stripe_connect_fee_percent", DEFAULT_CONNECT_PCT) / 100.0
    conn_fixed = _f(settings, "stripe_connect_per_payout_fee", DEFAULT_CONNECT_FIXED) * 100

    return int(round(charged * card_pct + card_fixed
                     + amount_cents * conn_pct + conn_fixed))


def assert_profitable(fee_cents, amount_cents, settings):
    """Raise `fee_cents` so the booking cannot cost more than it earns.

    The backstop for the whole module. Whatever the tiers, the cap or a
    per-venue override say, a booking that moves real money must at least
    cover what the processor takes, plus `platform_fee_min_margin`.

    Deliberately does NOT resurrect a fee on a configuration that charges
    nothing: 0 means free, for free-trial and promo venues, and the same rule
    already governs `platform_min_fee`. A free booking is a choice; a
    *negative* one is an accident.

    Solving it needs one step of algebra, because raising the fee raises the
    card fee on it too — the fee is charged to the venue, so Stripe takes a
    cut of our own cut:

        fee = cost(amount, fee) + margin,  cost including card_pct * fee
        =>  fee = (base_cost + margin) / (1 - card_pct)
    """
    fee_cents = int(fee_cents or 0)
    if fee_cents <= 0:
        return 0
    margin = int(_f(settings, "platform_fee_min_margin", DEFAULT_MIN_MARGIN) * 100)
    card_pct = _f(settings, "stripe_processing_fee_percent", DEFAULT_CARD_PCT) / 100.0
    base = processing_cost_cents(amount_cents, 0, settings)
    if card_pct >= 1:          # nonsense config; do not divide by <= 0
        return max(fee_cents, base + margin)
    floor = int(round((base + margin) / (1.0 - card_pct)))
    return max(fee_cents, floor)


def gross_fee_cents(amount_cents, settings, fee_pct=None, basis_cents=None):
    """The total platform fee for a booking, in cents. One entry point.

    `fee_pct` is a FRACTION (0.05, not 5) for a per-venue override, which
    bypasses the tier schedule because an override is an explicit deal. The
    profitability backstop still applies to it.

    Order matters: tiers (or the flat percent) → min/max bounds → cost
    backstop. The backstop runs last so it can override the cap, which is
    the entire point of having it.

    `basis_cents` is the figure the RATE applies to, for the one case where
    it differs from the money moving: a venue recovering its PRO license
    fee out of artist pay (2026-12-23, the owner: *"fix the platform fee,
    this should be taken from entire gig pay, not less their license
    fees"*). The deduction is an arrangement between the venue and the act
    about who carries a cost the venue already owed; it is not a discount
    on the booking, so a $200 night is a $200 night here whatever the two
    of them settle between themselves. It also decides which TIER the
    booking lands in, for the same reason.

    `amount_cents` stays what it has always been -- the money that actually
    moves -- and that is deliberately what `assert_profitable` still reads,
    because the processor's cut is taken from what is really charged. Pass
    the gross to both and the cost backstop quietly over-estimates its own
    costs. Omitted, the two are the same figure and nothing changes.
    """
    amount_cents = int(amount_cents or 0)
    rate_base = amount_cents if basis_cents is None else int(basis_cents or 0)
    min_cents, max_cents = bounds_cents(settings)

    if fee_pct is not None:
        raw = int(rate_base * fee_pct)
    else:
        tiers = parse_tiers(settings.get("platform_fee_tiers"))
        if tiers:
            raw = tiered_fee_cents(rate_base, tiers)
        else:
            venue_pct, artist_pct = resolve_percents(settings)
            denom = (venue_pct or 0.0) + (artist_pct or 0.0)
            if denom <= 0:
                return 0
            raw = int(rate_base * denom / 100.0)

    bounded = apply_bounds(raw, min_cents, max_cents)
    return assert_profitable(bounded, amount_cents, settings)


# ── Self-pay venues ────────────────────────────────────────────────────
#
# A self-pay venue uses GigsFill to find artists, hold the calendar, run
# contracts and send the blasts, but pays its artists DIRECTLY. GigsFill
# never touches the gig money, so:
#
#   * None of the per-gig Stripe cost applies. There is no card charge on
#     the gig amount and no Connect payout, so `processing_cost_cents` and
#     `assert_profitable` are irrelevant here — the only cost is whatever it
#     takes to collect the platform fee itself, which is why this is a
#     far higher-margin arrangement than it looks. A $300 gig billed at a
#     flat $5 keeps ~$4.85 of it; the same $300 gig on full service at 10%
#     charges $30 and keeps $19.13.
#
#   * The fee cannot be verified against anything. On full service the pay
#     figure must be real because the card gets charged for it; here the
#     venue types in a number and nobody checks. That is the argument for
#     the FLAT default: a flat fee has no base to misreport.
#
# Deliberately NOT routed through `gross_fee_cents`: that function exists to
# price a gig GigsFill is processing, and bolting a second meaning onto it
# would make the tier schedule mean two different things.


def headline_rates(settings, venue_absorbs=False):
    """What a gig is charged, split by who pays it.

    Two numbers get confused here and the homepage printed the wrong one
    for months. `platform_fee_venue_percent` is a SHARE of the fee -- 100,
    because artists are free -- while the RATE comes from
    `platform_fee_tiers`, which is what `gross_fee_cents` charges whenever
    it is set. This returns the rate each side pays.

    The headline is the FIRST tier: the schedule is progressive, so a gig
    pays it on its first dollars and real gigs ($200-$500) pay it on all
    of them. `steps_down` says whether later tiers are cheaper, so a
    caller can avoid quoting a rate that silently improves.

    One function because two callers -- the public pricing panel and a
    venue's own billing preference -- must quote the same price, and the
    way that goes wrong is a second copy of this arithmetic.
    """
    venue_pct, artist_pct = resolve_percents(settings)
    if venue_absorbs:
        venue_pct, artist_pct = (venue_pct or 0.0) + (artist_pct or 0.0), 0.0

    tiers = parse_tiers(settings.get("platform_fee_tiers"))
    if tiers:
        headline = float(tiers[0][1])
        steps_down = any(float(t[1]) < headline for t in tiers[1:])
        first_threshold = (tiers[0][0] or 0) / 100.0
    else:
        headline = (venue_pct or 0.0) + (artist_pct or 0.0)
        steps_down = False
        first_threshold = 0.0

    denom = (venue_pct or 0.0) + (artist_pct or 0.0)
    v_share = (venue_pct or 0.0) / denom if denom else 0.0
    return {
        "venue_pct": venue_pct,
        "artist_pct": artist_pct,
        "venue_rate_percent": round(headline * v_share, 4),
        "artist_rate_percent": round(headline * (1.0 - v_share), 4) if denom else 0.0,
        "steps_down": steps_down,
        "step_dollars": first_threshold if steps_down else 0.0,
    }


def artist_pays_a_share(settings):
    """Is any part of the platform fee charged to the ARTIST?

    2026-11-15. A venue preference, "Cover the artist's share of the
    GigsFill fee", has been offered since 2026-09-29, and it advertises
    itself to artists with a "you keep 100%" badge. Since artists were
    made free — `platform_fee_artist_percent = 0`, the admin setting —
    there has been no artist share to cover: every artist already keeps
    100% of the listed pay, whatever a venue elects. So the toggle buys
    nothing, its own copy is wrong ("When OFF: the fee is split between
    you and the artist, the platform default" describes a split that no
    longer exists), and the badge tells an artist this venue is
    different when it is not.

    The owner, finding it: *"don't think this should be a preference
    since we now have the admin setting that venue's pay full fee. So,
    maybe this preference should be hidden or shown depending how admin
    sets the overall split of site?"*

    So the preference and the badges are shown only while this is True.
    Nothing stored changes: a venue that elected it keeps the election,
    and if an artist share is ever reintroduced from Admin, the toggle
    and the badge mean something again on the next page load.
    """
    return (headline_rates(settings) or {}).get("artist_rate_percent", 0) > 0


def artist_share_exists(db):
    """`artist_pays_a_share` for a caller holding a database session.

    Fails CLOSED. If the fee split cannot be read, the honest answer is
    not to advertise a distinction we cannot confirm exists.
    """
    try:
        from sqlalchemy import text as _text
        # SETTING_KEYS is a module constant, never caller input.
        keys = ", ".join(f"'{k}'" for k in SETTING_KEYS)
        rows = db.execute(_text(
            "SELECT setting_key, setting_value FROM platform_settings "
            f" WHERE setting_key IN ({keys})")).fetchall()
        return artist_pays_a_share({r[0]: r[1] for r in rows})
    except Exception:
        return False


DEFAULT_SELF_PAY_FLAT = 5.0
DEFAULT_SELF_PAY_PCT = 5.0


def self_pay_fee_cents(amount_cents, settings):
    """The platform fee for a booking at a self-pay venue, in cents.

    Flat by default. A percentage is offered because a venue still has to
    publish a believable pay figure to attract artists at all, so it is
    defensible — just not self-policing.

    The platform minimum still applies, so a self-pay venue can never be
    billed less for a booking than anyone else.
    """
    mode = (settings.get("self_pay_fee_type") or "flat").strip().lower()
    if mode == "percent":
        pct = _f(settings, "self_pay_fee_percent", DEFAULT_SELF_PAY_PCT)
        fee = int(int(amount_cents or 0) * pct / 100.0)
    else:
        fee = int(_f(settings, "self_pay_flat_fee", DEFAULT_SELF_PAY_FLAT) * 100)
    min_cents, _ = bounds_cents(settings)
    return max(fee, int(min_cents or 0))


def self_pay_summary(settings):
    """One line describing the current self-pay price, for admin display."""
    mode = (settings.get("self_pay_fee_type") or "flat").strip().lower()
    if mode == "percent":
        return f"{_f(settings, 'self_pay_fee_percent', DEFAULT_SELF_PAY_PCT):g}% of gig pay"
    return f"${_f(settings, 'self_pay_flat_fee', DEFAULT_SELF_PAY_FLAT):,.2f} per booking"
