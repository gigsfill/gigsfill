"""What a gig pays, per lineup.

2026-11-15. A venue posts 7-10pm at $200 open to Solo/Duo/Trio/Full Band. A
full band will not play for $200, sees the number, and moves on -- even where
the venue would gladly have paid $400 for a full band. One published figure
was doing two incompatible jobs: it was both the **offer** and the **filter**.

It was the common case, not an edge. At the time this shipped, 62 of 67 gigs
carried `band_formats = 'Solo,Duo,Trio,Full Band'` -- the default -- at a
single price, while 10 of 27 artists only play as a full band. A third of the
roster was being shown gigs it structurally could not take.

Three pieces:

  * `venue_default_fees` -- the venue's standing rate card, one cell per
    (artist_type, lineup). It is a **source of defaults for new gigs only**.
    Nothing reads it at display or booking time.
  * `gigs.pay_solo` / `pay_duo` / `pay_trio` / `pay_full_band` -- the gig's
    OWN ladder, in cents, snapshotted from the rate card when the gig is
    created.
  * `gig_slots.booked_lineup` -- what the artist locked in, and the figure
    the contract then states.

**Why the gig carries its own copy** rather than resolving against the venue
live, which is what `gig_spec` would suggest: a posted gig is an offer. If the
ladder fell back to the venue's current rate card, a venue editing that card
would silently re-price every open gig it had already published -- including
gigs artists are looking at right now. `gig_spec` reasons its way to the same
answer from the other direction (see its `select_sql` docstring on why it is
all-or-nothing rather than per-field COALESCE).

**NULL means "not accepting that lineup"** -- but only on a gig that has a
ladder at all. A gig with all four NULL is a flat gig from before this
existed, or one a venue chose not to tier: its accepted lineups come from
`band_formats` and its price is the flat `pay`, exactly as before. That is
what makes this additive -- every existing gig resolves to the same number it
resolved to yesterday, which is the first thing the tests pin.

Everything that prices a lineup must come through here. The hazard this
module exists to prevent is a second copy of the fallback chain: pay already
has more than one shape (flat, and the door deals in `door_settle.py`), and
`_get_effective_pay_for_slot` already layers the approved-preferred-artist
override on top as a MAX. A second resolver is how two surfaces come to
disagree about what the same gig pays.
"""
import logging

from sqlalchemy import text
from backend.services.venue_clock import VenueClock as _VenueClock

logger = logging.getLogger("gigsfill.gig_pay")

#: What every surface says when a gig has no pay figure yet. 2026-11-20, the
#: owner: *"it should behave like any other pay. pay everywhere just says tbd
#: instead of dollar amt. this is an understanding between venue and artists.
#: aztec for example everyone knows uses ticjketing so no price set at
#: booking."*
#:
#: Three states on every pay column, and the two that look alike are the ones
#: that must stay apart: NULL is "no price set yet", 0 is a night both sides
#: agreed is free, and anything else is a figure. `float(x or 0)` is the
#: idiom that collapsed the first two for years, and it is why this constant
#: exists rather than each caller inventing its own word.
#:
#: Carries no "$". A gig with no figure has no amount, so "$TBD" would be a
#: currency with a name -- see `email_service.render_template`, which eats
#: the "$" in front of a placeholder whose value is exactly this.
#: `app/static/js/api-globals.js` holds the frontend's copy as
#: `window.GF_PAY_TBD`; `tests/test_pay_tbd.py` fails if the two drift.
PAY_TBD = "TBD"

# The lineup vocabulary, in ascending order of size. Order matters: it is the
# order the rate card renders in, and `best_for` relies on it to pick the
# highest-paying lineup an artist qualifies for.
LINEUPS = ("Solo", "Duo", "Trio", "Full Band")

# Only Live Band splits into lineups. The other five artist types are a
# single fee each, which is why the rate card is nine cells and not 24.
MULTI_LINEUP_TYPE = "Live Band"

ARTIST_TYPES = ("Live Band", "DJ", "Comedian", "Trivia Host",
                "Open Mic MC", "Karaoke MC")

# 2026-11-19. Whose songs they play, which is a different question from
# the genre (`styles`) and from how many of them there are (`band_formats`).
# The owner asked for it after noticing there was nowhere to say "Original",
# "Cover" or "Tribute".
#
# It is NOT a value in `styles`, deliberately. `styles` drives a real
# overlap filter in the gig blast (routes/gigs.py `_cb_slot_matches`), and
# mixing a repertoire value into a genre list breaks the overlap both ways:
# a cover band tagged only "Covers" stops matching a "Rock" gig it should
# get, and a gig tagged "Covers,Rock" starts matching any act with either,
# so a cover-only polka act gets blasted about a rock night.
#
# Multi-select, because most working bands play originals AND covers.
# `Tribute` carries a companion free-text (`artists.tribute_to`): a venue
# cannot book "a tribute act", only a tribute to somebody.
# Covers first: it is the most common answer, so it is the one most
# acts reach for (the owner, 2026-11-19: "Move Covers to the left of
# Originals"). The order is the display order on every surface, and
# `repertoire_list` sorts to it, so two acts who picked the same pair
# always read the same.
REPERTOIRE_OPTIONS = ("Covers", "Originals", "Tribute")

# The one value that unlocks the companion text box.
REPERTOIRE_TRIBUTE = "Tribute"


def repertoire_list(value):
    """A stored repertoire string as a clean, canonically-ordered list.

    Unknown values are dropped rather than carried: this is a closed set
    of three, and a stray value would silently never match anything on
    the other side of the filter. Order follows REPERTOIRE_OPTIONS so two
    artists who picked the same pair read the same on the page.
    """
    if not value:
        return []
    picked = {v.strip().lower() for v in str(value).split(",") if v.strip()}
    return [o for o in REPERTOIRE_OPTIONS if o.lower() in picked]


def repertoire_text(value):
    """`"Originals,Covers"` -> `"Originals, Covers"`, for display."""
    return ", ".join(repertoire_list(value))


def repertoire_text_with_tribute(value, tribute_to):
    """Display text with the tribute credit folded in: `Covers, Tribute
    (Tom Petty)`.

    2026-11-20, the owner: *"When Venues create gigs and click Tribute as
    an option, when a band that matches that, we can automatically put
    what they typed in for this. Artist never has to type it again, we
    have it on their Artist Edit or New Artist sign up."*

    Which is exactly right, and it is why the venue's gig editor has no
    tribute text box and should never grow one: a venue ticks Tribute to
    say what it is looking for, and the NAME is a fact about the act that
    got booked. The act types it once, on its own profile, and every
    description of the night it plays picks it up from there.

    Inline rather than a new detail row on purpose: `{{repertoire}}` is
    one row in the email templates, and a new row would need a place in
    `tools/normalize_template_rows.py` ORDER plus every template that
    carries the lineup block. The credit belongs to the word Tribute
    anyway.

    Degrades quietly. An act with no name yet reads plain `Tribute` --
    `_clean_repertoire` refuses to store that combination now, but rows
    written before this, and any future path that bypasses the route,
    must still render.
    """
    picked = repertoire_list(value)
    name = str(tribute_to or "").strip()
    if not name or REPERTOIRE_TRIBUTE not in picked:
        return ", ".join(picked)
    return ", ".join(
        f"{REPERTOIRE_TRIBUTE} ({name})" if p == REPERTOIRE_TRIBUTE else p
        for p in picked)


def repertoire_overlaps(gig_value, artist_value):
    """Does this act's repertoire satisfy what the gig asked for?

    Unasked is unfiltered: a gig with no repertoire set matches everybody,
    which is how `styles` and `band_formats` already behave and the only
    safe default for the ~every gig that predates this field. An act that
    has not said yet also matches, for the same reason -- silently
    excluding existing artists from blasts over a field they have never
    seen is the worse failure.
    """
    wanted = repertoire_list(gig_value)
    if not wanted:
        return True
    have = repertoire_list(artist_value)
    if not have:
        return True
    return bool(set(wanted) & set(have))

# gigs.<col>, in LINEUPS order.
LADDER_COLUMNS = ("pay_solo", "pay_duo", "pay_trio", "pay_full_band")

_COL_BY_LINEUP = dict(zip(LINEUPS, LADDER_COLUMNS))


def _norm(value):
    """Canonical form of a stored lineup string.

    `TRIM` as well as `LOWER`, on both the SQL and the Python side. The
    self-pay check shipped with `.strip().lower()` in Python and a bare
    `LOWER()` in SQL, so a hand-edited `'  SELF_PAY  '` read as self-pay on
    one surface and free trial on the other. Same trap, same fix.
    """
    return str(value or "").strip().lower()


_LINEUP_BY_NORM = {_norm(l): l for l in LINEUPS}


def canonical_lineup(value):
    """Map any stored spelling onto one of LINEUPS, or None."""
    return _LINEUP_BY_NORM.get(_norm(value))


def column_for(lineup):
    """The `gigs` column holding this lineup's price, or None."""
    canon = canonical_lineup(lineup)
    return _COL_BY_LINEUP.get(canon) if canon else None


def parse_formats(raw):
    """`band_formats` is a comma-separated multi-select. Return canon names.

    Unknown entries are dropped rather than raising: the column is free text
    in the schema and a typo should narrow what an artist is offered, never
    500 a booking.
    """
    out = []
    for part in str(raw or "").split(","):
        canon = canonical_lineup(part)
        if canon and canon not in out:
            out.append(canon)
    return out


# ── the gig's ladder ──────────────────────────────────────────────────────

def _audit_gig_row(gig_row):
    """Log once per call site when a GIG row was selected too thin.

    The slot-row twin of this has existed since the rungs were added, and
    its absence here cost two blast senders (2026-12-04): a gig row with no
    ladder columns makes `has_ladder` answer False, so `quote_for_artist`
    returns `(None, None)`, so the caller -- correctly, per that function's
    contract -- quotes the flat `pay`. Every layer behaves as documented and
    the artist is emailed $200 for a night that pays a full band $400.

    Why a warning and not a raise: pricing must never 500 over a column
    list, and a thin row still gets the answer it got before these columns
    existed. But that answer is silently wrong about MONEY for exactly the
    gigs the columns were added for, so the query gets named.

    Only fires on a row that looks like a gig row and carries NONE of the
    four. A caller that has the columns and finds them all NULL is a gig
    with no ladder, which is most gigs and not a bug. A row with no `pay`
    and no `id` is not a gig row -- several internal callers pass a bare
    `{"band_formats": ...}` to ask a lineup question, and warning about
    those would be noise that teaches you to ignore the log.
    """
    if not isinstance(gig_row, dict) or not gig_row:
        return
    if "pay" not in gig_row and "id" not in gig_row:
        return
    if any(col in gig_row for col in LADDER_COLUMNS):
        return
    try:
        import traceback
        site = "unknown"
        # SKIP THE SHARED ENRICHER TOO (2026-12-07).
        #
        # This walked back to the first frame outside `gig_pay.py` and
        # stopped -- which is `routes/gigs.py:_enrich_pay_summary`, the
        # helper that calls `has_ladder` on every row it is handed. So
        # every warning from that path, whichever endpoint it came from,
        # reported the same line inside the helper and advised "add
        # gig_pay.LADDER_SELECT to that query" about a line that has no
        # query. Two of those were logged on 2026-12-07 and the endpoint
        # could not be identified from them; static analysis of the ten
        # call sites found nothing, because the queries that look thin
        # are not the ones at fault.
        #
        # The frame that matters is the first one outside BOTH this
        # module and that helper -- the endpoint whose SELECT is short.
        # The helper's own frame is kept as a fallback, so a caller
        # reached some other way still names something.
        _skip_fns = ("_enrich_pay_summary",)
        frames = [f for f in traceback.extract_stack()[:-1]
                  if not f.filename.endswith("gig_pay.py")]
        for frame in reversed(frames):
            if frame.name not in _skip_fns:
                site = f"{frame.filename}:{frame.lineno} (in {frame.name})"
                break
        else:
            if frames:
                site = f"{frames[-1].filename}:{frames[-1].lineno}"
    except Exception:
        site = "unknown"
    if site in _warned_gig_sites:
        return
    _warned_gig_sites.add(site)
    logger.warning(
        "[GIG PAY] gig row selected without %s at %s -- a lineup ladder on "
        "this gig is invisible, so it will be quoted at the flat pay. Add "
        "gig_pay.LADDER_SELECT to that query.",
        ", ".join(LADDER_COLUMNS), site)


def ladder_from_row(gig_row):
    """{lineup: cents} for the lineups this gig prices. Empty when flat.

    Empty dict is meaningful and distinct from "every lineup is free": it
    means this gig has no ladder, so `band_formats` and the flat `pay` govern.

    NULL is the absence of a price; ZERO is a price (2026-11-20, and this
    reverses a rule written earlier the same day). The owner:

        *"i think 0 should be a legitimate value. maybe charity gig so both
        agree on 0 gig fee... TBD means artist knows no price set yet, or
        venue uses ticket system so nobody lnows until show is over and
        they count the door"*

    So the three states are NULL -> unknown, 0 -> free, >0 -> a figure, and
    this function distinguishes them by looking only for NULL.

    The rule it replaces dropped a zero rung as "an absent price, not a free
    one". That was aimed at a real complaint -- a gig showing "$0 under Full
    Band" after the venue switched its rate card off -- but at the wrong
    level. The figure on that screen was never coming from the gig's stored
    rungs: `gig-pay-ladder.js` was reading `default_pay_cents` off a card the
    GET returns even while disabled, which is fixed where it happened. No gig
    in the database carries a zero rung, so this rule only ever had the power
    to mislabel a future charity night as unpriced.
    """
    gig_row = gig_row or {}
    out = {}
    for lineup, col in zip(LINEUPS, LADDER_COLUMNS):
        cents = gig_row.get(col)
        if cents is None:
            continue
        try:
            value = int(cents)
        except (TypeError, ValueError):
            continue
        # Negative is neither a price nor an absence -- nothing writes one,
        # and a ladder carrying one would quote a negative fee.
        if value < 0:
            continue
        out[lineup] = value
    return out


# The four rung columns, as a SELECT fragment. Pasted into every query
# whose row is later priced as a slot: a slot row selected WITHOUT them
# cannot say whether it prices itself, and `ladder_for` then silently falls
# back to the gig's ladder -- which is the bug this column set exists to
# fix, reappearing as a missing column list. `_slot_ladder` names any such
# query in the log rather than letting it pass.
LADDER_SELECT = ", ".join(LADDER_COLUMNS)

# Everything a slot row needs for pricing, as a SELECT fragment. Both
# halves matter and both were missing somewhere:
#   * the four rungs -- a row without them cannot say whether this slot
#     prices itself, so it falls back to the gig's ladder, which is the
#     exact bug the columns were added to fix,
#   * `artist_type` -- without it `lineups_apply` falls back to the GIG's
#     act type, so a DJ slot on a band's night is handed the band's
#     lineups again. `lineup-choices` was selecting `id, pay, band_formats`
#     and did precisely that, which is how yesterday's mixed-act-type fix
#     was still reachable through the booking menu.
SLOT_PRICING_SELECT = "artist_type, band_formats, pay, " + LADDER_SELECT

_warned_slot_sites = set()
_warned_gig_sites = set()


def _audit_slot_row(slot_row):
    """Log once per call site when a slot row was selected too thin.

    Pricing must never 500 over a column list, so a thin row still gets an
    answer -- the one it got before these columns existed. But that answer
    is silently wrong about money for exactly the slots they were added
    for, so the query gets named in the log rather than passing unnoticed.
    """
    missing = []
    if not any(col in slot_row for col in LADDER_COLUMNS):
        missing.extend(LADDER_COLUMNS)
    if "artist_type" not in slot_row:
        missing.append("artist_type")
    if not missing:
        return
    try:
        import traceback
        # The nearest frame OUTSIDE this module -- the query's own caller.
        # `extract_stack(limit=N)[0]` names whatever happened to be N frames
        # up, which under pytest is the test runner.
        site = "unknown"
        for frame in reversed(traceback.extract_stack()[:-1]):
            if not frame.filename.endswith("gig_pay.py"):
                site = f"{frame.filename}:{frame.lineno}"
                break
    except Exception:
        site = "unknown"
    if site in _warned_slot_sites:
        return
    _warned_slot_sites.add(site)
    logger.warning(
        "[GIG PAY] slot row selected without %s at %s -- priced off the gig "
        "instead of the slot. Add gig_pay.SLOT_PRICING_SELECT to that query.",
        ", ".join(missing), site)


def _slot_ladder(slot_row):
    """{lineup: cents} this SLOT prices itself at, or {} for "ask the gig".

    Distinguishes a slot with no ladder of its own (columns present and
    NULL) from a row never SELECTed with them at all. Both fall back to the
    gig; only the second is a bug, and `_audit_slot_row` is what names it.
    """
    if not slot_row or not any(col in slot_row for col in LADDER_COLUMNS):
        return {}
    return ladder_from_row(slot_row)


def is_door_slot(slot_row=None, gig_row=None):
    """Is the thing being booked a door deal rather than a fee?

    A guarantee plus a share of the door is not a lineup ladder, and the
    two cannot be layered: the figure that matters is settled after the
    show by `door_settle.py` from receipts the venue files.
    """
    for row in (slot_row, gig_row):
        if row and str((row or {}).get("deal_type") or "").strip().lower() == "door":
            return True
    return False


def ladder_for(gig_row, slot_row=None):
    """The ladder that prices this slot: its own where it has one.

    2026-11-16, found while auditing multi-slot gigs against the venue's fee
    options. A two-band night is the ordinary multi-slot shape -- an opener
    at 7 and a headliner at 10 -- and paying them differently is the whole
    reason the night is posted as two slots. The ladder was gig-level only,
    collected from the first slot that showed rungs, so the headliner's $400
    Full Band box was editable, prefilled and silently discarded: the gig
    stored the opener's $150 and the headliner was published, quoted, booked
    and paid at $150. Five of the six multi-slot gigs on record carry two
    distinct slot pays, so this is the shape venues actually post.

    All-or-nothing against the gig's, never a per-rung COALESCE, for the
    same reason `gig_spec.select_sql` is: a slot that prices Full Band at
    $400 and leaves Trio blank is saying "I pay a full band $400, and a trio
    gets the flat fee" -- exactly what an unpriced rung means on a gig. Half
    its own ladder and half the gig's would be a third set of numbers that
    neither the venue nor the artist ever saw.
    """
    if slot_row:
        _audit_slot_row(slot_row)
    # A door slot is priced by its guarantee and its share, never by a rung
    # (2026-11-16). This had to be central rather than per-caller: the
    # digest and the hold offer each guarded it themselves, so the surfaces
    # that did not -- the calendars, the booking menu, and
    # `resolve_for_booking`, which WRITES the figure into slot.pay -- read
    # the gig's ladder straight over the top of the deal. A venue with a
    # rate card gets a ladder on every Live Band gig whether it asked for
    # one or not (`save_ladder` snapshots the card when the payload is
    # silent), so "$50 guarantee + 30% of door" advertised, and would have
    # paid, a flat $150.
    if is_door_slot(slot_row, gig_row):
        return {}
    if not lineups_apply(gig_row, slot_row):
        return {}
    _slot = _slot_ladder(slot_row)
    if _slot:
        return _slot
    # The gig's ladder is now the whole answer, so a gig row selected
    # without the rungs is about to price this night off the flat figure.
    # Audited HERE and not in `ladder_from_row`, which `_slot_ladder` also
    # calls with slot rows and which several callers reach with rows that
    # legitimately have no ladder.
    _audit_gig_row(gig_row)
    return ladder_from_row(gig_row)


def governing_artist_type(gig_row=None, slot_row=None):
    """The act type that decides this booking.

    The slot's where it has one: on a multi-slot night the slot is the thing
    being booked, the same rule pay already follows.
    """
    return ((slot_row or {}).get("artist_type")
            or (gig_row or {}).get("artist_type") or "")


def lineups_apply(gig_row=None, slot_row=None):
    """Does this gig (or this slot of it) split into lineups?

    Only `Live Band` does -- the same rule `ladder_for_new_gig` uses when it
    writes a ladder in the first place, which is why it belongs here too.

    2026-11-16, found while checking multi-slot gigs against the fee
    options. A mixed night -- a band at 7, a DJ at 10 -- is a thing the
    create-gig modal can build, and for a non-Live-Band slot it sends
    `band_formats: ''` (venue.create-gigs.js:1747). Everything downstream
    then fell back to the GIG's lineups and the GIG's ladder, so the DJ slot
    advertised the band's "$200.00 - $400.00", offered a lineup picker, and
    -- through `resolve_for_booking` -- would have paid a DJ a Live Band
    rung instead of the slot's own flat fee. Nothing in production had that
    shape yet (every laddered gig and slot is Live Band), so this closes it
    before the first mixed gig rather than after.
    """
    atype = str(governing_artist_type(gig_row, slot_row) or "").strip()
    if not atype:
        # Nothing here SAYS what this is. Many callers pass a partial row --
        # the ladder columns alone, a slot row with only pay and formats --
        # and reading silence as "not a Live Band" would quietly flatten
        # every one of them to the single `pay`. Same trap `display_lineup`
        # fell into on 2026-11-15, caught by the same tests: distrust only
        # what the row actually states.
        return True
    return _norm(atype) == _norm(MULTI_LINEUP_TYPE)


def has_ladder(gig_row, slot_row=None):
    return bool(ladder_for(gig_row, slot_row))


def accepted_lineups(gig_row, slot_row=None):
    """Which lineups may book this gig (or this slot of it).

    Always `band_formats` -- the multi-select the venue actually ticked when
    it created the gig. The ladder only sets PRICES.

    2026-11-15, revised same day: the first cut had an unpriced rung mean
    "not accepting that lineup", so the fee field did double duty. The
    venue's objection was that this is confusing, and it is right -- it
    conflates "what I pay a full band" with "whether I'll book one", which
    are set in two different places and read naturally in neither. Worse, on
    the rate card the same rule would have meant a venue that left DJ blank
    was somehow refusing DJs, when in truth it just never creates a DJ gig
    and the fee is never consulted.

    So: what a gig accepts lives on the gig, where the venue set it. An
    unpriced rung on an accepted lineup falls back to the flat `pay`, which
    is the same answer that lineup got before any of this existed.

    The slot's own `band_formats` wins when it carries one, because a
    multi-slot night can want a duo at 7 and a full band at 9.
    """
    # A slot that is not a Live Band has no lineups, whatever the gig around
    # it accepts -- see lineups_apply.
    if not lineups_apply(gig_row, slot_row):
        return []
    raw = (slot_row or {}).get("band_formats") or (gig_row or {}).get("band_formats")
    return parse_formats(raw)


def choices_for_artist(gig_row, artist_row, slot_row=None):
    """The lineups this artist may actually pick, in ascending size order.

    The intersection of what the gig accepts and what the artist declares.
    This is the first line of defence against a solo act claiming Full Band
    to collect the full-band fee: a solo-only artist cannot select it at all.
    It leaves only genuinely flexible acts able to over-claim, which is what
    the contract term is for.

    An artist who declares nothing is treated as able to play anything the
    gig accepts, rather than nothing. `band_formats` has never been required
    and was decorative until now; reading a blank as "no lineups" would make
    every such artist unable to book, which is a worse failure than trusting
    a profile that was never asked to be complete.
    """
    accepted = accepted_lineups(gig_row, slot_row=slot_row)
    declared = parse_formats((artist_row or {}).get("band_formats"))
    if not declared:
        return list(accepted)
    return [l for l in accepted if l in declared]


def row_says_booked(slot_row):
    """Does this slot row STATE that an artist is on it?

    Only what the row actually says, the same rule `lineups_apply` and
    `display_lineup` follow: many callers pass a partial row (contracts
    selects deal terms plus `SLOT_PRICING_SELECT` and no booking columns at
    all), and reading silence as "booked" would reprice every one of them.
    A row that says neither keeps the answer it has always had.
    """
    s = slot_row or {}
    if s.get("artist_id"):
        return True
    return bool(str(s.get("booked_lineup") or "").strip())


# The name it had while this was private. `routes/gigs.py` needs the test
# too -- a booked slot must not be quoted a range -- so the public name is
# the real one now.
_row_says_booked = row_says_booked


def base_pay_cents(gig_row, lineup, slot_row=None):
    """What `lineup` is worth on this gig, in cents, before any override.

    Falls back to the flat figure so a gig with no ladder -- every gig that
    existed before this module -- resolves to exactly the number it always
    did. Slot pay wins over gig pay for the same reason it does everywhere
    else: on a multi-slot gig the slot is the thing that was booked.

    One exception, and it is the whole of the 2026-11-17 pay bug: on a
    BOOKED slot of a LADDERED gig, `slot.pay` is no longer a base figure at
    all. Booking writes the rung it settled on into that column
    (gigs.py:6012) and the preferred-artist override can raise it again on
    top, so reading it back as the fallback for an UNPRICED rung answers
    with the figure the caller is trying to replace. That is exactly what
    made the venue's post-show correction a no-op: a full band booked at
    $400, corrected to a duo the gig never priced, resolved the duo to...
    $400. The gig's own `pay` is the published base and no booking
    overwrites it, so on a laddered gig that is the honest answer; only
    where the gig states no base does the slot's figure remain the best
    available one, because answering $0 would be worse.

    Nothing changes for a flat gig (no ladder, so no fallback to reach) or
    for a gig whose ladder prices the lineup -- which, after
    `complete_ladder`, is every rung of every ladder written from now on.
    """
    ladder = ladder_for(gig_row, slot_row)
    canon = canonical_lineup(lineup)
    if ladder and canon in ladder:
        return int(ladder[canon])

    flat = (slot_row or {}).get("pay")
    if ladder and row_says_booked(slot_row):
        _gig_flat = (gig_row or {}).get("pay")
        try:
            if _gig_flat is not None and float(_gig_flat) > 0:
                flat = _gig_flat
        except (TypeError, ValueError):
            pass
    if flat is None:
        flat = (gig_row or {}).get("pay")
    try:
        return int(round(float(flat or 0) * 100))
    except (TypeError, ValueError):
        return 0


def override_cents(db, venue_id, artist_id):
    """An approved preferred-artist pay override, in cents, or 0.

    The canonical read. Three other copies of this SQL exist and each one
    layers it the same way -- as a MAX over the base figure, never as a
    replacement: `email_dispatch._get_effective_pay_for_slot` (which now
    calls this), `contracts._compute_pay_text`, and the booking path in
    gigs.py, which is door-aware and writes rather than reads. A fourth
    copy is how one surface comes to pay a preferred artist less than
    another one promised them, which is precisely what `relineup` did
    before 2026-11-17: it wrote `base_pay_cents` straight over a slot whose
    pay the override had raised, so merely re-filing the SAME lineup cut
    the artist's fee back to the rung.

    Only `status = 'approved'` counts: a pending, denied or revoked row
    still carries the override columns from whenever it was set.
    """
    try:
        row = db.execute(
            text("""SELECT COALESCE(pay_dollars_override, 0)
                           + COALESCE(pay_cents_override, 0) / 100.0 AS op
                      FROM preferred_artists
                     WHERE venue_id = :vid AND artist_id = :aid
                       AND status = 'approved'"""),
            {"vid": int(venue_id), "aid": int(artist_id)}
        ).mappings().first()
    except Exception as err:
        logger.warning("override_cents unavailable for venue %s artist %s: %s",
                       venue_id, artist_id, err)
        return 0
    if not row or not row["op"]:
        return 0
    try:
        return int(round(float(row["op"]) * 100))
    except (TypeError, ValueError):
        return 0


def settled_pay_cents(db, gig_row, lineup, slot_row=None, venue_id=None,
                      artist_id=None):
    """What a booking of `lineup` on this slot actually PAYS, in cents.

    `base_pay_cents` is the gig's figure; this is the artist's. The
    difference is the approved preferred-artist override, which is a floor
    the venue has already promised that act and is applied as a MAX
    everywhere a figure is quoted, written or contracted.

    The invariant worth holding onto, and what the tests pin: correcting a
    slot to lineup L must produce the same number as booking that slot as L
    in the first place. Booking resolves the rung and then MAXes the
    override over it (gigs.py:6012-6052); so does this.

    Falls back to the base figure when no venue/artist is given, so a
    caller that only wants the gig's rates can pass neither.
    """
    base = base_pay_cents(gig_row, lineup, slot_row=slot_row)
    if not venue_id or not artist_id:
        return base
    return max(base, override_cents(db, venue_id, artist_id))


def best_for(gig_row, artist_row, slot_row=None):
    """The (lineup, cents) an artist should be shown, or (None, cents).

    The highest-paying lineup they qualify for, because the artist chooses
    what to bring -- showing the lowest would recreate the bounce this exists
    to stop. Returns the flat figure with a None lineup when the gig has no
    ladder, so a caller can render "$200" with no lineup label exactly as
    before.
    """
    choices = choices_for_artist(gig_row, artist_row, slot_row=slot_row)
    if not has_ladder(gig_row, slot_row):
        return None, base_pay_cents(gig_row, None, slot_row=slot_row)
    if not choices:
        return None, base_pay_cents(gig_row, None, slot_row=slot_row)
    best = max(choices, key=lambda l: base_pay_cents(gig_row, l, slot_row=slot_row))
    return best, base_pay_cents(gig_row, best, slot_row=slot_row)


def pay_text(dollars):
    """A raw pay figure as a human reads it: TBD, $0.00, or $N.NN.

    The three-state rule in one place, for the callers that format a bare
    float themselves instead of handing a row to
    `email_dispatch.format_pay_summary_with_sign`. There were a dozen, each
    written as `f"${float(x or 0):,.2f}"`, and that `or 0` is what printed
    "$0.00" for a gig nobody had priced.

    Takes DOLLARS (what `gigs.pay` and `gig_slots.pay` hold), not cents --
    `pay_text_cents` is the other one. Returns PAY_TBD with no "$" on it;
    see that constant for why, and for what `render_template` does about
    templates that write their own.

    NOT for settled money. "charged $0.00" is a true receipt, and
    `payout_scheduler`'s figures all come from amounts that actually moved.
    """
    # The explicit check is belt-and-braces and says so, rather than
    # leaving a reader to hunt for the test that holds it: `float(None)`
    # raises TypeError and `float("")` raises ValueError, so the `except`
    # below already answers PAY_TBD for every case this line catches.
    # Removing it is an EQUIVALENT mutant -- it survives the suite because
    # there is no observable difference, not because the suite is thin. It
    # stays because the three states are the whole point of this function
    # and an explicit absence check is how the next reader learns that.
    if dollars is None or (isinstance(dollars, str) and not dollars.strip()):
        return PAY_TBD
    try:
        return f"${float(dollars):,.2f}"
    except (TypeError, ValueError):
        return PAY_TBD


def pay_text_cents(cents):
    """`pay_text` for a figure already in cents."""
    if cents is None or (isinstance(cents, str) and not cents.strip()):
        return PAY_TBD
    try:
        return f"${int(cents) / 100:,.2f}"
    except (TypeError, ValueError):
        return PAY_TBD


def first_stated(*values):
    """The first value that states a figure, or None when none does.

    Replaces the `float(a or b or 0)` chain, which had two faults at once:
    the `or 0` turned "nobody said" into "free", and an earlier ZERO fell
    through to a later figure -- so a charity slot on a $200 gig quoted
    $200. Both appeared in the booking, gig-edited and approval emails.
    """
    for v in values:
        if v is None:
            continue
        if isinstance(v, str) and not v.strip():
            continue
        try:
            float(v)
        except (TypeError, ValueError):
            continue
        return v
    return None


def flat_cents_or_none(gig_row, slot_row=None):
    """The flat figure in cents, or None when neither row states one.

    `base_pay_cents` answers the same question with `float(flat or 0)`, and
    that `or 0` is the line that has always turned "no price set" into
    "free". It cannot change: every money path calls it and a None would
    propagate into a Stripe amount. So the distinction lives here, in a
    function only DISPLAY calls, and the three states stay apart without
    putting a None anywhere near a charge.
    """
    for row in (slot_row, gig_row):
        if not row:
            continue
        v = row.get("pay") if hasattr(row, "get") else None
        if v is None:
            continue
        try:
            return int(round(float(v) * 100))
        except (TypeError, ValueError):
            continue
    return None


def rung_cents_or_none(gig_row, lineup, slot_row=None):
    """What `lineup` is worth here, or None when nothing states a figure.

    The display-side twin of `base_pay_cents`, and the case it exists for is
    narrow but reachable: a venue with no Default Pay who prices ONE lineup.
    The editor's other boxes stay blank, so the gig carries a partial ladder
    and no flat figure -- and `base_pay_cents` resolved the blank rungs to
    $0.00, quoting "free" for three lineups whose price nobody had set.
    """
    ladder = ladder_for(gig_row, slot_row)
    canon = canonical_lineup(lineup)
    if ladder and canon in ladder:
        return int(ladder[canon])
    return flat_cents_or_none(gig_row, slot_row)


def published_range_cents(gig_row, slot_row=None):
    """(low, high) for a caller with no viewer to resolve against.

    The anonymous public feed has no artist, and publishing a lone "$200"
    there recreates the bounce. Equal low and high mean a single figure.
    """
    ladder = ladder_for(gig_row, slot_row)
    if not ladder:
        flat = base_pay_cents(gig_row, None, slot_row=slot_row)
        return flat, flat
    vals = list(ladder.values())
    return min(vals), max(vals)


# ── the venue's rate card ─────────────────────────────────────────────────

def rate_card_enabled(db, venue_id) -> bool:
    """Always True. The switch is gone (2026-11-20).

    It existed for about twelve hours, to let a venue park stored fees
    without using them:

        *"if they do have values in here, but the uncheck the option, the
        option should be off. the values can be stored but we don't use
        them."*

    The owner then asked the better question:

        *"why did we implement the option ... why not just always have this
        available, Default pay is fine, but the user always has the
        individual pay areas available if they want to use them"*

    Right, and the duplication was the whole problem. A blank cell already
    means "use Default Pay" -- the form says so -- so the switch was a
    SECOND way to say the same thing, and two ways to say one thing is what
    produced the "$0 under Full Band" bug: the checkbox was derived from
    `bool(rate_card)`, so "off" and "empty" were one state.

    One rule per field now: a cell with a figure prices that lineup, a
    blank cell falls back to Default Pay, and a blank Default Pay is TBD.
    To stop using a fee you clear it.

    Kept as a function returning True, rather than deleted, because
    `rate_card()` and the rate-card GET both read it and a stub is one
    line of indirection against a rewrite of their call sites. The
    `venues.rate_card_enabled` column is likewise left in place and
    ignored -- dropping a column means rebuilding the table on SQLite, and
    nothing reads it any more.
    """
    return True


def set_rate_card_enabled(db, venue_id, enabled):
    """No-op. See `rate_card_enabled` for why the switch is gone.

    Kept so `set_rate_card` and the rate-card PUT need no edit at their
    call sites, and so a future caller that reaches for it is told rather
    than silently writing a column nothing reads.
    """
    return None


def rate_card(db, venue_id, include_disabled=False):
    """{artist_type: {lineup_or_None: cents}} for a venue.

    Only read when creating a gig, to prefill the ladder. Never at display
    or booking time -- see the module docstring on why a posted gig carries
    its own copy.

    **Empty when the card is switched off**, unless `include_disabled`.
    The default is the safe one on purpose: every consumer that PRICES
    something -- `ladder_for_new_gig`, and `apply_card_to_open_gigs`
    through it, and the venue profile's published pay range -- gets {}
    without having to remember a flag. Only the rate-card FORM passes
    `include_disabled=True`, because it has to show a venue the figures
    it stored even while they are not in use.

    One gate rather than a check at each consumer: this is the shape that
    bit this codebase as `date('now')` and as the Styles list, and the
    cost of missing one site here is a venue being priced by a card it
    switched off.
    """
    out = {}
    # No gate: `rate_card_enabled` is always True now and `include_disabled`
    # is vestigial. Left in the signature because four callers pass it and
    # the parameter is harmless; see `rate_card_enabled`.

    try:
        rows = db.execute(
            text("""SELECT artist_type, lineup, pay_cents
                      FROM venue_default_fees WHERE venue_id = :vid"""),
            {"vid": int(venue_id)}
        ).mappings().all()
    except Exception as err:
        logger.warning("rate_card unavailable for venue %s: %s", venue_id, err)
        return out
    for r in rows:
        at = r["artist_type"]
        out.setdefault(at, {})[canonical_lineup(r["lineup"])] = int(r["pay_cents"] or 0)
    return out


def default_pay_cents(db, venue_id):
    """The venue's single Default Pay, in cents, or None.

    What a blank rung falls back to. Returned to the rate-card form so it can
    show the fallback rather than silently prefilling every cell with it.
    """
    try:
        raw = db.execute(
            text("SELECT default_pay_dollars FROM venues WHERE id = :v"),
            {"v": int(venue_id)}
        ).scalar()
    except Exception:
        return None
    if raw is None:
        return None
    try:
        return int(round(float(raw) * 100))
    except (TypeError, ValueError):
        return None


def ladder_for_new_gig(db, venue_id, artist_type, fallback_pay_dollars=None):
    """{column: cents} to write onto a new Live Band gig, or {} for none.

    Returns {} for the five single-fee artist types and for a venue with no
    rate card at all, so an untiered venue keeps posting flat gigs exactly
    as it does today.

    A venue that filled in only SOME rungs gets a complete ladder, with the
    blanks taken from its Default Pay. That is the reading a venue expects
    from "full bands cost me $400": full bands cost $400 and everyone else
    costs the usual. The alternative -- pricing only the rungs that were
    typed -- would have made a half-filled card quietly change which acts
    could book, which is the confusion this revision removes.
    """
    if _norm(artist_type) != _norm(MULTI_LINEUP_TYPE):
        return {}
    card = rate_card(db, venue_id).get(MULTI_LINEUP_TYPE) or {}
    if not card:
        return {}

    fallback = fallback_pay_dollars
    if fallback is None:
        try:
            fallback = db.execute(
                text("SELECT COALESCE(default_pay_dollars, 0) FROM venues WHERE id = :v"),
                {"v": int(venue_id)}
            ).scalar()
        except Exception:
            fallback = None
    try:
        fallback_cents = int(round(float(fallback or 0) * 100))
    except (TypeError, ValueError):
        fallback_cents = 0

    out = {}
    for lineup, col in zip(LINEUPS, LADDER_COLUMNS):
        cents = card.get(lineup)
        if cents is None:
            cents = fallback_cents
        out[col] = int(cents)
    return out


class LineupError(ValueError):
    """A booking named a lineup it may not have, or named none when the gig
    needed one. Carries the message the route returns verbatim."""

    def __init__(self, detail):
        super().__init__(detail)
        self.detail = detail


def resolve_for_booking(db, gig_row, artist_id, slot_row=None, requested=None):
    """(lineup, cents) to lock in for this booking, or (None, None) if flat.

    Both booking endpoints call this -- `/gigs/{id}/book` and
    `/gigs/{id}/slots/{sid}/book`, the latter twice counting the same-day
    approval path. A second copy of this validation is how one path comes to
    accept a lineup the other refuses, which on this feature means paying a
    solo act a full band's fee.

    Raises LineupError for the three refusals; returns (None, None) on a gig
    with no ladder so every pre-existing booking is unaffected.
    """
    gig_row = dict(gig_row or {})
    # slot_row matters here: on a mixed multi-slot night the DJ slot must
    # resolve flat, not against the band's ladder.
    if not has_ladder(gig_row, slot_row):
        return None, None

    artist_row = db.execute(
        text("SELECT band_formats FROM artists WHERE id = :aid"),
        {"aid": int(artist_id)}
    ).mappings().first()
    choices = choices_for_artist(gig_row, dict(artist_row or {}),
                                 slot_row=slot_row)
    if not choices:
        raise LineupError(
            "LINEUP_NOT_ACCEPTED: this gig isn't accepting any of the lineups "
            "on your profile. Update your lineups or pick another gig."
        )

    if requested:
        canon = canonical_lineup(requested)
        if canon not in choices:
            raise LineupError(
                f"LINEUP_NOT_ALLOWED: choose one of {', '.join(choices)}.")
        lineup = canon
    elif len(choices) == 1:
        # The common case. A full-band-only or solo-only act has exactly one
        # valid answer, so booking stays one click and the UI never asks.
        lineup = choices[0]
    else:
        raise LineupError(
            f"LINEUP_REQUIRED: this gig pays by lineup — choose one of "
            f"{', '.join(choices)}.")

    return lineup, base_pay_cents(gig_row, lineup, slot_row=slot_row)


def quote_for_artist(gig_row, artist_row, slot_row=None,
                     override_dollars=None):
    """What to QUOTE one artist about one gig: `(pay_text, lineups)`.

    2026-11-15, Phase 2. A blast is the main way an artist hears about a
    gig, and it quoted the flat `pay` -- so a full-band-only act got an
    email saying **$200** for a gig that pays a full band **$400**, under a
    Lineup row listing all four. That is the exact bounce this whole feature
    exists to stop, on the one channel where it costs a booking.

    `pay_text` carries its own "$" (and both of them on a range), because a
    caller that prepends one cannot render "$200.00 - $400.00". `lineups` is
    what to NAME: only the ones this artist can actually play, so the email
    does not list three they cannot.

    Returns `(None, None)` on a gig with no ladder, which is every gig that
    predates this. Callers must treat that as "keep doing what you did" --
    that is what makes wiring this into five senders safe.

    The preferred-artist override still wins where it is higher, applied per
    rung, because it is a `MAX` and against the flat figure a $250 override
    would silently undercut a $400 full-band rung.
    """
    if not has_ladder(gig_row or {}, slot_row):
        return None, None
    choices = choices_for_artist(gig_row, artist_row or {}, slot_row=slot_row)
    if not choices:
        # No overlap, or no profile to compare: quote the whole range rather
        # than nothing. An artist who cannot play any of it is better served
        # by a true range than by a figure that is wrong for every lineup.
        choices = accepted_lineups(gig_row, slot_row=slot_row)
    if not choices:
        return None, None
    try:
        ov = int(round(float(override_dollars or 0) * 100))
    except (TypeError, ValueError):
        ov = 0
    # TBD is per-ARTIST here, and that precision is the point: on a gig that
    # prices only Full Band and states no flat figure, a full band gets
    # "$500.00" and a solo act gets "TBD" -- because for the solo act that
    # is the true answer, and "$0.00" was the old one. An override cannot
    # rescue an absent rung: it is a MAX over a base figure, and there is no
    # base figure to raise.
    raw = [rung_cents_or_none(gig_row, l, slot_row=slot_row) for l in choices]
    if any(c is None for c in raw):
        return PAY_TBD, list(choices)
    cents = [max(c, ov) for c in raw]
    lo, hi = min(cents), max(cents)

    def _d(c):
        return f"${c / 100:,.2f}"

    return (_d(lo) if lo == hi else f"{_d(lo)} – {_d(hi)}"), list(choices)


def range_text(gig_row, slot_row=None):
    """"$200.00 – $400.00" for a surface with NO artist to resolve against.

    The venue-facing emails (a waitlist that ran out, say) and anything else
    addressed to no particular artist. Returns None on a gig with no ladder,
    so the caller keeps its own single figure.

    **Also None once a slot says it is booked** (2026-11-18). A range is a
    statement about what a slot COULD settle at; the moment an artist is on
    it, it HAS settled and `slot.pay` is the figure. Every caller already
    falls back to that figure when this returns None, so refusing here is
    what makes the waitlist-exhausted notice stop printing "$5.00 - $10.00"
    beside a slot booked at $15.00. Reads only what the row STATES, per
    `row_says_booked`, so a partial row keeps the answer it always had.
    """
    if not has_ladder(gig_row or {}, slot_row):
        return None
    if slot_row is not None and row_says_booked(slot_row):
        return None
    # With no artist to resolve against, a range is a claim about the WHOLE
    # gig -- so one unpriced lineup makes the whole claim untrue. A gig
    # pricing only Full Band, with no flat figure, published "$500.00" as
    # though that were the answer for a solo act too. `published_range_cents`
    # cannot see this: `ladder_for` drops the absent rungs, so the range is
    # built from the priced ones and looks complete.
    if any(rung_cents_or_none(gig_row, l, slot_row=slot_row) is None
           for l in accepted_lineups(gig_row, slot_row=slot_row)):
        return PAY_TBD
    lo, hi = published_range_cents(gig_row, slot_row=slot_row)
    if lo == hi:
        return f"${lo / 100:,.2f}"
    return f"${lo / 100:,.2f} – ${hi / 100:,.2f}"


def _reader(db):
    """One row-reader for both DB handles this codebase passes around.

    Most senders hold a SQLAlchemy session; the payout scheduler holds a raw
    DBAPI connection from `db.get_db_connection` (`conn = _raw_db_conn()`)
    and has no `db` in scope at all. A helper that assumed a session would
    have raised NameError inside the payout emails -- worse than useless,
    since the email itself would fail. `?` placeholders work on both: the
    `_PgCompatConn` shim rewrites them for Postgres.
    """
    def read(sql, params, columns):
        if hasattr(db, "execute") and not hasattr(db, "cursor"):
            from sqlalchemy import text as _text
            named = sql
            for i in range(len(params)):
                named = named.replace("?", f":p{i}", 1)
            row = db.execute(_text(named),
                             {f"p{i}": v for i, v in enumerate(params)}
                             ).mappings().first()
            return dict(row) if row else None
        cur = db.cursor()
        cur.execute(sql, params)
        row = cur.fetchone()
        if row is None:
            return None
        return {c: row[i] for i, c in enumerate(columns)}
    return read


def settled_pay_text(gig_row, slots=None):
    """What a FULLY BOOKED gig settled at, or None while anything is open.

    2026-11-15. The companion to `gig_display_lineups`, and the same bug one
    column over: a gig with every slot booked was still publishing
    "$200.00 – $400.00" on the public calendars, because the no-viewer
    branch of `_enrich_pay_summary` resolves the gig's ladder and has no
    idea the price is settled. The lineup is "Full Band" and the pay is
    $400 -- advertising a range next to it contradicts it.

    Returns None when any slot is still open (the range is then true), when
    there are no slots, or when no booked slot carries a figure.
    """
    rows = list(slots or [])
    if not rows:
        return None
    booked = []
    for s in rows:
        if not s.get("artist_id"):
            return None                     # still on offer at every rung
        # A booked slot's ZERO is a settled figure and belongs in the span
        # (2026-11-20). `if v > 0` dropped it, so a fully booked night of
        # $0 + $200 reported "$200.00" instead of "$0.00 - $200.00" -- the
        # free act vanished from the gig's own summary. Only an ABSENT
        # figure is skipped, and if every booked slot is absent this still
        # returns None and the caller keeps its own answer.
        v = flat_cents_or_none({}, s)
        if v is not None:
            booked.append(v / 100.0)
    if not booked:
        return None
    lo, hi = min(booked), max(booked)
    if lo == hi:
        return f"${lo:,.2f}"
    return f"${lo:,.2f} – ${hi:,.2f}"


def gig_display_lineups(gig_row, slots=None, mine_artist_id=None):
    """The lineups to NAME for a whole gig, which can hold several slots.

    2026-11-15. The public calendars -- artist, venue and city -- render a
    gig row and had no slot data to hand, so they printed the gig's full
    accepted list on gigs that were booked months ago. This is the server's
    single answer to that, and the twin of `gfGigLineups` in
    app/static/js/gig-lineup-text.js.

    The rule is not simply "show the booked one":
      * `mine_artist_id` -> that artist's own slot, which is what their own
        profile calendar should say,
      * no open slots left -> the distinct lineups that were booked,
      * any slot still open -> the gig's accepted list, because that slot
        really is still on offer at every lineup.
    """
    rows = list(slots or [])
    def _csv(v):
        return [x.strip() for x in str(v or "").split(",") if x.strip()]

    accepted = _csv((gig_row or {}).get("band_formats"))

    def _for(slot):
        """One booked slot's lineup, with a fallback for legacy bookings.

        Every booking made before 2026-11-15 has `booked_lineup = NULL` --
        there was nothing to record it in -- so the honest best answer is
        the gig's accepted lineups narrowed to what that artist declares
        they can bring. It is an APPROXIMATION: a band declaring all four
        still shows all four, because nothing in the data says which one
        turned up. It is the same narrowing the hover card has used since
        2026-09, and it beats listing four lineups on a gig one act played.
        """
        b = str(slot.get("booked_lineup") or "").strip()
        if b:
            return [b]
        own = _csv(slot.get("artist_band_formats"))
        if not own:
            return []
        pool = _csv(slot.get("band_formats")) or accepted
        if not pool:
            return own
        lc = {x.lower() for x in own}
        return [x for x in pool if x.lower() in lc] or own

    if mine_artist_id:
        for s in rows:
            if s.get("artist_id") and int(s["artist_id"]) == int(mine_artist_id):
                got = _for(s)
                if got:
                    return got

    booked, any_open = [], False
    for s in rows:
        if s.get("artist_id"):
            for b in _for(s):
                if b not in booked:
                    booked.append(b)
        else:
            any_open = True
    if booked and not any_open:
        return booked
    return accepted


def _repertoire_for_email(_q, gig_id, gig_d, slot_d, artist_id):
    """What the Repertoire row says, which depends on who is reading.

    2026-11-19. Two different facts share one row, and the distinction is
    the same one `display_lineup` already makes:

      * A BOOKING email names an artist, so the honest answer is what that
        act actually plays -- `artists.repertoire`. The gig's own column
        holds what the venue *asked for*, which is a filter, not a fact
        about the night that was booked.
      * A BLAST about an open gig has no artist, so the answer is what the
        venue is asking for, from the slot or the gig.

    Never raises: an email must not fail over a lineup lookup.
    """
    try:
        if artist_id:
            # `tribute_to` comes along, so a booked tribute act names who
            # it is a tribute TO without the venue ever typing it (the
            # owner, 2026-11-20). Both columns or neither: selecting one
            # and reading the other is the `.get()`-returns-None trap
            # CLAUDE.md names, and it would read as "no tribute credit".
            row = _q("SELECT repertoire, tribute_to FROM artists WHERE id = ?",
                     (int(artist_id),), ("repertoire", "tribute_to"))
            picked = repertoire_text_with_tribute(
                (row or {}).get("repertoire"), (row or {}).get("tribute_to"))
            if picked:
                return picked
            # Fall through: an act that has not answered yet still gets a
            # row if the venue asked for something.
        asked = (slot_d or {}).get("repertoire") or gig_d.get("repertoire")
        return repertoire_text(asked)
    except Exception:
        return ""


def artist_lineup_vars(db, artist_id):
    """Type, Lineup and Repertoire from the ACT, not from a gig.

    `email_lineup_vars` is the one to use whenever there is a gig: what a
    booking locked in beats what the act generally is. Three keys, not
    two, because a `{{#band_formats}}` row obliges a `{{#repertoire}}`
    one -- the three are one description of an act. This is for the
    emails where there is no gig to read -- a showcase is demand gathered
    BEFORE a venue, so `artist_showcases` has no artist_type or
    band_formats and no `gigs` row exists to carry them.

    Same contract as its sibling: never raises, never returns partial
    junk, and omits a key it has no answer for so the template's
    `{{#artist_type}}` row simply does not render.
    """
    try:
        _q = _reader(db)
        # `repertoire` is SELECTed as well as read: a column a query never
        # fetched returns None from `.get()`, and None reads as "not
        # answered" -- which is the trap `tests/test_repertoire.py` exists
        # for, and which hit `email_lineup_vars` for real.
        row = _q("SELECT artist_type, band_formats, repertoire "
                 "FROM artists WHERE id = ?",
                 (int(artist_id),),
                 ("artist_type", "band_formats", "repertoire"))
        if not row:
            return {}
        out = {}
        for k in ("artist_type", "band_formats", "repertoire"):
            v = (row.get(k) or "").strip() if hasattr(row, "get") else ""
            if v:
                out[k] = v
        return out
    except Exception as err:                        # pragma: no cover
        logger.warning("artist_lineup_vars fell back for artist %s: %s",
                       artist_id, err)
        return {}


def email_lineup_vars(db, gig_id, artist_id=None, slot_id=None):
    """`{"artist_type": ..., "band_formats": ...}` for any gig email.

    2026-11-15, the venue: "just make sure all emails contain artist type
    and lineup for gig". Thirty-seven templates mention a gig; four named
    the lineup. The rows are gated on these two variables, so a template
    renders them only where its sender supplies them -- which is what this
    is for, in one place instead of eight slightly different copies.

    With an artist (or a slot), the answer is what THAT booking locked in:
    `display_lineup` prefers `booked_lineup`, so a confirmation names "Full
    Band" and not the four lineups the gig advertised. With neither, it is
    the gig's accepted list, which is right for a blast about an open gig.

    Never raises and never returns partial junk: an email must not fail
    because a lineup could not be looked up.
    """
    try:
        _q = _reader(db)
        # `repertoire` is selected on both sides or the blast-side
        # fallback in `_repertoire_for_email` is a silent no-op: `.get()`
        # on a row that never fetched the column returns None, and None
        # reads as "nothing asked for".
        gig = _q("SELECT artist_type, band_formats, repertoire FROM gigs WHERE id = ?",
                 (int(gig_id),), ("artist_type", "band_formats", "repertoire"))
        if not gig:
            return {}
        slot = None
        # artist_id + status so `display_lineup` can tell a held slot from
        # one that was released and kept a stale lineup.
        _cols = ("artist_type", "band_formats", "booked_lineup",
                 "artist_id", "status", "repertoire")
        if slot_id:
            slot = _q("""SELECT artist_type, band_formats, booked_lineup,
                                artist_id, status, repertoire
                           FROM gig_slots WHERE id = ?""",
                      (int(slot_id),), _cols)
        elif artist_id:
            slot = _q("""SELECT artist_type, band_formats, booked_lineup,
                                artist_id, status, repertoire
                           FROM gig_slots
                          WHERE gig_id = ? AND artist_id = ?
                          ORDER BY slot_number ASC LIMIT 1""",
                      (int(gig_id), int(artist_id)), _cols)
        slot_d = slot
        gig_d = gig
        out = {
            "artist_type": ((slot_d or {}).get("artist_type")
                            or gig_d.get("artist_type") or ""),
            "band_formats": display_lineup(slot_d, gig_d),
            "repertoire": _repertoire_for_email(_q, gig_id, gig_d, slot_d,
                                                artist_id),
        }
        # The Lineup row belongs to Live Band. A DJ has no lineup, and
        # repeating the act type on both rows reads like a bug. Repertoire
        # goes with it for the same reason -- "Covers" is meaningless on a
        # trivia host.
        if _norm(out["artist_type"]) != _norm(MULTI_LINEUP_TYPE):
            out["band_formats"] = ""
            out["repertoire"] = ""
        return out
    except Exception:
        return {}


def quote_without_leading_sign(quote):
    """A `quote_for_artist` figure for a template that prepends its own "$".

    Several email templates render `${{pay}}`, so the variable must not
    carry the first dollar sign -- but a RANGE has two, and only the first
    one belongs to the template. Stripping exactly the leading character
    leaves "200.00 – $400.00", which renders correctly as
    "$200.00 – $400.00". Returns None unchanged so callers can fall back.
    """
    if not quote:
        return quote
    return quote[1:] if quote.startswith("$") else quote


def display_lineup(slot_row=None, gig_row=None):
    """What to NAME as the lineup on a surface about a gig.

    2026-11-15, the venue: "after booked, everywhere this gig is mentioned
    should not show all 4 lineups, it should only show what the artist
    booked."

    Once a slot is booked the lineup is settled -- it set the fee and it is a
    term of the agreement -- so an email or a card still reading "Solo, Duo,
    Trio, Full Band" describes the advert, not the booking, and on a contract
    gig it contradicts the contract. Before booking the full list is right
    and is returned unchanged.

    The stored value is used as-is rather than run through
    `canonical_lineup`, which returns None for anything unrecognized: a
    lineup nobody expected is still what the artist agreed to, and dropping
    it silently back to all four would be the bug this exists to fix.
    """
    _slot = slot_row or {}
    booked = str(_slot.get("booked_lineup") or "").strip()
    # A lineup belongs to a BOOKING. 2026-11-15: cancelling a slot left
    # `booked_lineup` behind, so two open slots in production still claimed
    # one ("Full Band" on gig 630, "Trio" on 727) and would have advertised
    # a single lineup on a gig open to all four. The cancel paths clear it
    # now; this makes the display right even where they already have not.
    # Distrust it only when the row SAYS the slot is unheld. Many callers
    # pass a partial row with neither key, and treating that as "open" made
    # every email fall back to the accepted list -- caught by the existing
    # tests the moment the stricter version went in.
    _says_open = (str(_slot.get("status") or "").lower() in ("open", "cancelled")
                  or ("artist_id" in _slot and not _slot.get("artist_id")))
    if booked and not _says_open:
        return booked
    # A lineup belongs to Live Band. 2026-11-16: on a mixed multi-slot night
    # the DJ slot carries `band_formats = ''` (the modal sends it that way),
    # so this fell back to the GIG's list and a DJ's own booking email read
    # "Type: DJ" above "Lineup: Solo, Duo, Trio, Full Band". The guard used
    # to live only in `email_lineup_vars`, and `send_booking_emails` calls
    # this function directly -- so it belongs here, where every caller gets
    # it, rather than in one of them.
    if not lineups_apply(gig_row, slot_row):
        return ""
    raw = ((slot_row or {}).get("band_formats")
           or (gig_row or {}).get("band_formats") or "")
    return ", ".join(x.strip() for x in str(raw).split(",") if x.strip())


def clean_payload(data):
    """{column: cents} from an API payload, or {} when it says nothing.

    Accepts `pay_ladder` as {lineup: dollars}. A lineup present with a blank
    or null value is dropped -- distinct from 0, which would be a real $0
    offer.

    A dropped rung does NOT mean "not accepting this lineup": that reading
    was removed on 2026-11-15 (see `accepted_lineups`) and `band_formats`
    decides what a gig accepts. It means "price this lineup at the flat
    base", and `complete_ladder` is what then writes that figure down
    instead of leaving it to be recomputed later from a column a booking
    overwrites.
    """
    src = data.get("pay_ladder") if isinstance(data, dict) else None
    if not isinstance(src, dict):
        return {}
    out = {}
    for lineup, col in zip(LINEUPS, LADDER_COLUMNS):
        if lineup not in src:
            # tolerate the column name as a key too, so a client can echo
            # back exactly what it was given
            if col not in src:
                continue
            raw = src.get(col)
        else:
            raw = src.get(lineup)
        if raw is None or str(raw).strip() == "":
            continue
        s = str(raw).strip().replace("$", "").replace(",", "")
        try:
            out[col] = int(round(float(s) * 100))
        except (TypeError, ValueError):
            continue
    return out


def complete_ladder(cols, base_cents=None):
    """{column: cents} with every rung priced, blanks taking the flat base.

    2026-11-17. A ladder that prices only some lineups left the rest to
    `base_pay_cents`'s fallback, which reads the slot's `pay` -- and a
    booking overwrites that column with the figure it settled on. So the
    fallback was computed from a number that stopped being the base the
    moment an artist booked, and the venue's post-show correction resolved
    a duo to the full band's fee. Writing the figure down at save time is
    the fix: it is the SAME number the fallback produced a moment earlier,
    recorded while the column it comes from still means what it says.

    Behavior-preserving by construction on every surface -- the editor
    already keeps the hidden pay field equal to the lowest rung
    (gig-pay-ladder.js `syncRangePill`), so a blank rung resolved to that
    figure before and resolves to it now, and `published_range_cents` spans
    the same two ends. What changes is only that the answer survives a
    booking.

    All four rungs are filled, including lineups the gig does not accept:
    `band_formats` is what decides who may book, and an unaccepted lineup
    is exactly the one a venue needs a figure for when it turns up anyway.
    A base of 0 or less fills nothing -- there is no figure to write.

    **The base comes from the ladder itself** -- the lowest rung typed --
    rather than from the flat `pay` column. The editor already keeps the
    two equal (`syncRangePill` writes the lowest rung into the hidden pay
    field, "falling back to the cheapest rung cannot over-promise"), but
    only the payload says what the venue just typed: a slot's STORED `pay`
    is the previous state, and reading it here made moving a headliner back
    onto the house rates store a per-slot ladder of the old figures instead
    of clearing it -- which is the shadowing that breaks
    `apply_card_to_open_gigs`. Caught by test_two_band_night.
    """
    if not cols:
        return {}
    out = dict(cols)
    if base_cents is None:
        _typed = [v for v in out.values() if v is not None]
        base_cents = min(_typed) if _typed else 0
    try:
        base = int(base_cents)
    except (TypeError, ValueError):
        return out
    if base <= 0:
        return out
    for col in LADDER_COLUMNS:
        if out.get(col) is None:
            out[col] = base
    return out


def save_ladder(db, gig_id, venue_id, data, artist_type=None):
    """Write a new gig's ladder. Caller commits.

    Written separately from the INSERT for the same reason
    `gig_spec.save_overrides` is: gig creation already has several statement
    shapes, and four more columns on each is how one path quietly misses
    them. Both insert sites call this.

    Precedence: an explicit `pay_ladder` in the payload, else a snapshot of
    the venue's rate card, else nothing at all -- which leaves a flat gig
    priced by `pay`, exactly as before this existed.

    **An explicitly EMPTY `pay_ladder` CLEARS the rungs** (2026-11-20). The
    owner: *"Draft gig on Dec 1, can't change pay to TBD, doesn't save
    values when reopening..."* -- and the ladder was the half of that no
    amount of work on the pay field could have fixed. This function
    early-returned on an empty ladder, so emptying every fee box ran no
    UPDATE at all: a silent no-op, and the gig kept rungs it had been given
    by an earlier version of the editor. Gig 775 sat on four $800 rungs with
    `pay IS NULL`, so `has_ladder` was true and `range_text` answered
    "$800.00" for a night the venue had cleared.

    The key's PRESENCE is the signal, not its truthiness:
      * absent  -> "I am not talking about the ladder", so a create
                   snapshots the rate card and an edit leaves it alone.
      * {}      -> "there is no ladder", so all four rungs go to NULL.
    `gig-pay-ladder.js:payload()` sends the empty dict only when the form
    is SHOWING fee boxes that price nothing; a form with no boxes at all
    (not a Live Band slot, or Door Split) still says nothing.
    """
    explicit = isinstance(data, dict) and "pay_ladder" in data
    ladder = clean_payload(data if isinstance(data, dict) else {})
    if ladder:
        # Every rung priced, so no lineup has to be re-derived later from a
        # column a booking overwrites. `ladder_for_new_gig` already returns
        # a complete ladder (blanks from the venue's Default Pay), which is
        # the same reading applied one layer up.
        ladder = complete_ladder(ladder)
    elif explicit:
        # Clear. NULL and not 0: NULL is the absence of a price, 0 is a
        # charity night, and writing zeros here would leave the gig
        # claiming to price every lineup at free.
        ladder = {col: None for col in LADDER_COLUMNS}
    else:
        at = artist_type
        if at is None and isinstance(data, dict):
            at = data.get("artist_type")
        ladder = ladder_for_new_gig(db, venue_id, at)
    if not ladder:
        return {}

    sets = ", ".join(f"{col} = :{col}" for col in ladder)
    params = dict(ladder)
    params["gid"] = int(gig_id)
    db.execute(text(f"UPDATE gigs SET {sets} WHERE id = :gid"), params)
    logger.info("[GIG PAY] gig %s ladder %s", gig_id, ladder)
    return ladder


def save_slot_ladder(db, gig_id, slot_number, slot):
    """Write ONE slot's own rungs, by (gig_id, slot_number). Caller commits.

    Separate from the slot INSERT, and keyed by slot_number rather than a
    returned id, because there are five `INSERT INTO gig_slots` sites across
    gigs.py with five different column lists -- two of which had already
    drifted and lost `apply_override`. Four more columns on each is how the
    sixth quietly misses them, which is the same argument `save_ladder` and
    `gig_spec.save_overrides` make for themselves.

    **Only what DIFFERS from the gig's ladder is stored.** A slot whose
    rungs match the gig keeps all four columns NULL and is priced by the gig
    -- which is what makes `apply_card_to_open_gigs` keep working. Store a
    copy on every band slot instead and a venue saving its rate card would
    be told "applied to 15 open gigs" while every slot went on quoting the
    old figures from behind. So a per-slot ladder exists only where the
    venue actually typed something else, and that is also the only place
    worth protecting from a later card push.

    Writes NULLs when the two agree, rather than skipping: an edit that
    moves a headliner's rungs back onto the gig's has to clear the override
    it set last time, not leave it behind.
    """
    ladder = clean_payload(slot if isinstance(slot, dict) else {})
    if ladder:
        ladder = complete_ladder(ladder)
    try:
        row = db.execute(
            text(f"SELECT {LADDER_SELECT} FROM gigs WHERE id = :gid"),
            {"gid": int(gig_id)}
        ).mappings().first()
    except Exception as err:          # pragma: no cover - defensive
        logger.warning("save_slot_ladder: gig %s ladder unreadable: %s",
                       gig_id, err)
        return {}

    def _cents(v):
        try:
            return None if v is None else int(v)
        except (TypeError, ValueError):
            return None

    # Both sides keyed by COLUMN. `clean_payload` is column-keyed and
    # `ladder_from_row` is lineup-keyed, and comparing one against the other
    # made every slot look different from its gig -- so every band slot
    # stored a copy and the rate-card push went back to being shadowed.
    want = {col: ladder.get(col) for col in LADDER_COLUMNS}
    have = {col: _cents((row or {}).get(col)) for col in LADDER_COLUMNS}
    if want == have or not ladder:
        sets = ", ".join(f"{c} = NULL" for c in LADDER_COLUMNS)
        db.execute(text(f"UPDATE gig_slots SET {sets} "
                        f"WHERE gig_id = :gid AND slot_number = :sn"),
                   {"gid": int(gig_id), "sn": int(slot_number)})
        return {}

    sets = ", ".join(f"{col} = :{col}" for col in LADDER_COLUMNS)
    params = dict(want)
    params["gid"] = int(gig_id)
    params["sn"] = int(slot_number)
    db.execute(text(f"UPDATE gig_slots SET {sets} "
                    f"WHERE gig_id = :gid AND slot_number = :sn"), params)
    logger.info("[GIG PAY] gig %s slot %s prices itself: %s",
                gig_id, slot_number, ladder)
    return ladder


def apply_card_to_open_gigs(db, venue_id, dry_run=False):
    """Push the venue's rate card onto its gigs that can still safely move.

    2026-11-15. The snapshot rule -- a gig carries its own ladder so editing
    the card cannot re-price what is already published -- protected booked
    gigs correctly and then left every EXISTING gig showing nothing at all,
    which is not what a venue means when it sets a rate card. The venue's
    own words: "existing gigs don't show this? don't see why not, use
    settings in venue edit."

    So the card is applied, but only where nothing is riding on the old
    figure:

      * `status = 'open'`,
      * **no artist on any slot** -- not booked, not pending approval, not
        mid-contract. An artist who has committed agreed to a number, and on
        a contract gig that number is in a signed document,
      * and the gig is in the future. Re-pricing a gig that has happened
        would change what it said after the fact.

    Everything else keeps the figure it was published with. Returns how many
    gigs moved, so the form can say so rather than change 15 gigs silently.

    `dry_run=True` counts without writing, and the count is what the form
    uses to offer "apply to N open gigs". Both answers come from this one
    function on purpose: a separate counting query would be free to disagree
    with what the button then does. Wolfe Canyon is why the offer exists --
    its rate card was saved three hours before this function existed, so its
    nine fees were stored and not one of its sixteen gigs showed them, with
    nothing on screen to say why.
    """
    ladder = ladder_for_new_gig(db, venue_id, MULTI_LINEUP_TYPE)
    _cols = ", ".join(LADDER_COLUMNS)
    rows = db.execute(
        text(f"""SELECT g.id, {_cols} FROM gigs g
                 WHERE g.venue_id = :vid
                   AND g.status = 'open'
                   -- NB: `gigs` carries NO `deleted_at`. Venues and artists
                   -- are tombstoned; gigs are hard-deleted by
                   -- `gig_cleanup.delete_gig_completely`. A `g.deleted_at IS
                   -- NULL` here raised "no such column" on every rate-card
                   -- save, so NOTHING saved -- not the ladder and not the
                   -- single-fee act types either.
                   -- The venue's own date, bound. `date('now')` is UTC
                   -- and so hours AHEAD of the venue, which dropped
                   -- TONIGHT's open gig from a rate-card re-apply for the
                   -- last part of every day -- the under-inclusive
                   -- direction, where nothing is applied and nothing says
                   -- so (CLAUDE.md, "three clocks").
                   AND g.date >= :today
                   AND LOWER(TRIM(COALESCE(g.artist_type, ''))) = :lb
                   AND NOT EXISTS (
                         SELECT 1 FROM gig_slots s
                          WHERE s.gig_id = g.id AND s.artist_id IS NOT NULL)"""),
        {"vid": int(venue_id), "lb": _norm(MULTI_LINEUP_TYPE),
         "today": _VenueClock(db=db).today(int(venue_id)).isoformat()}
    ).fetchall()
    # Only the gigs whose ladder is not already what the card says. Without
    # this, saving an unchanged card reported "applied to 15 open gigs" and
    # the offer below would never clear.
    _want = tuple((ladder or {}).get(c) for c in LADDER_COLUMNS)
    gig_ids = [r[0] for r in rows if tuple(r[1:]) != _want]
    if not gig_ids:
        return 0
    if dry_run:
        return len(gig_ids)

    if not ladder:
        # The card was cleared. Put those gigs back to flat rather than
        # leaving a stale ladder behind that no longer shows in the form.
        sets = ", ".join(f"{c} = NULL" for c in LADDER_COLUMNS)
    else:
        sets = ", ".join(f"{c} = :{c}" for c in LADDER_COLUMNS)

    for gid in gig_ids:
        params = dict(ladder) if ladder else {}
        params["gid"] = gid
        db.execute(text(f"UPDATE gigs SET {sets} WHERE id = :gid"), params)
    logger.info("[GIG PAY] venue %s rate card applied to %d open gigs",
                venue_id, len(gig_ids))
    return len(gig_ids)


def set_rate_card_enabled(db, venue_id, enabled):
    """Switch the card on or off without touching its values.

    Separate from `set_rate_card` precisely so that turning the card off
    does NOT delete the venue's prices -- which is the whole of the
    owner's request. Caller commits.
    """
    db.execute(
        text("UPDATE venues SET rate_card_enabled = :e WHERE id = :v"),
        {"e": 1 if enabled else 0, "v": int(venue_id)}
    )


def set_rate_card(db, venue_id, cells):
    """Replace a venue's rate card.

    `cells` is an iterable of (artist_type, lineup_or_None, cents). A cell
    left out is removed, so clearing a lineup's price in the form really
    does stop that lineup being offered on future gigs rather than leaving a
    stale figure behind. Caller commits.

    **There is no switch to set.** For about twelve hours on 2026-11-20
    this function also turned the card ON when it wrote a cell, because
    otherwise `create_venue` stored a signup venue's rungs and priced from
    none of them. The switch is gone now -- a blank cell already means
    "use Default Pay", so it was a second way to say the same thing --
    which makes that whole class of half-written state impossible rather
    than handled.
    """
    vid = int(venue_id)
    _wrote = False
    db.execute(text("DELETE FROM venue_default_fees WHERE venue_id = :vid"),
               {"vid": vid})
    for artist_type, lineup, cents in cells:
        if cents is None:
            continue
        at = str(artist_type or "").strip()
        if not at:
            continue
        canon = canonical_lineup(lineup)
        if _norm(at) == _norm(MULTI_LINEUP_TYPE):
            if not canon:
                continue                    # Live Band must name a lineup
        else:
            canon = None                    # single-fee types carry no lineup
        db.execute(
            text("""INSERT INTO venue_default_fees
                        (venue_id, artist_type, lineup, pay_cents)
                    VALUES (:vid, :at, :lu, :c)"""),
            {"vid": vid, "at": at, "lu": canon, "c": int(cents)}
        )
        _wrote = True

    # `_wrote` is kept because callers read nothing from it but a future one
    # might want to know whether anything landed; it no longer flips a flag.
    return _wrote
