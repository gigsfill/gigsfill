"""Public performance licensing, and what a venue recovers from artist pay.

Some venues take their PRO license fees out of what they pay the act
(2026-12-23, the owner: *"some venues take these fees out of their artist
pay! We need to implement this."*). This module is the one place that
answers how much, for whom, and in what words.

THE SHAPE, and why it is this one.

The fee is annual. Prorating it as the year runs -- what is left to recover
divided by shows left -- is the obvious reading and is the thing to avoid:
the deduction on show #3 would differ from show #40, two bands playing the
same room three weeks apart would be charged differently, a contract signed
in January could not state a number, and a true-up would be impossible once
somebody had been paid in March. So the annual total, the recovery
percentage and the expected show count are a CALCULATOR, and what the
database stores is ONE per-show figure (`venues.pro_per_show_cents`). A
venue that does not want to think about it types a figure straight in; a
venue that books more shows than it expected simply over-recovers a little,
visibly, which is the venue's own problem.

HOW IT REACHES THE MONEY. The deduction reduces the act's pay, and nothing
else. `_create_booking_transaction` subtracts it before `amount_cents` is
computed, which makes it exactly equivalent to the venue having posted a
lower figure -- so the platform fee, the venue's charge, the payout, the
door settle, `_recompute_gig_fees` and the 1099 are all automatically
coherent with no second money path to get wrong. The alternative (keep the
fee on the gross and credit the venue back) needs the deduction threaded
through the parent charge AND every child, which is the shape that produces
ghost transactions.

THREE THINGS IT WILL NOT DO.

* A TBD night is skipped. `gigs.pay` NULL means the venue has not priced
  the night, `_create_booking_transaction` writes no row at all, and the
  venue settles with the act directly after the show -- so there is nothing
  to deduct from and no payout to show it on. Promising a deduction against
  a figure neither side has agreed is a sentence nobody can act on.
* A pure-door slot deducts at SETTLEMENT, not at booking: the guarantee is
  zero, so there is nothing to take at booking, and the real figure arrives
  with the receipts.
* It never takes more than `MAX_SHARE_OF_PAY` of an act's pay. A $14 share
  of a $20 open-mic slot has stopped being a cost recovery, and -- the
  mechanical half -- a deduction that reached the whole pay would make
  `amount_cents` zero, at which point `_create_booking_transaction` returns
  early and writes NO transaction, so the act would be booked with no payout
  row at all. The cap is stated on the venue's own screen rather than
  applied quietly.

EVERY LOOKUP FALLS CLOSED -- a failure means NO deduction. That is the
opposite of the blocking gates in this tree, which fall open, and the
reason is which way each one is wrong: a missed deduction costs the venue a
few dollars it can see, while a wrongly-applied one underpays a real
musician and nobody finds out.
"""

import logging

from sqlalchemy import text

logger = logging.getLogger("gigsfill.pro_license")

# The four PROs the licensing panel collects. Same list, same order, as
# `app/venue-create-gigs.html`'s rows and `upload_pro_license`'s whitelist.
PRO_NAMES = ("ASCAP", "BMI", "SESAC", "GMR")

# The platform's own guardrail on how much of one act's pay a licensing
# recovery may take. Not a venue setting: a venue that wants more than this
# is no longer recovering a cost. See the module docstring for the second,
# mechanical reason it cannot be removed.
MAX_SHARE_OF_PAY = 0.25

# What the deduction is called, everywhere. One string, because it appears
# on a contract, in an email, on two calendars and on the act's Payments
# tab, and four spellings of one charge read as four charges.
LABEL = "Public performance licensing"


# ── reading the venue's settings ──────────────────────────────────────────

def annual_total_cents(db, venue_id):
    """The venue's PRO fees for the year, summed across its licenses.

    Four PROs means four fees: a room carrying ASCAP and BMI pays two
    licenses, and recovering against one of them under-recovers by half.
    """
    try:
        rows = db.execute(text(
            "SELECT pro_name, annual_fee_cents FROM pro_licenses "
            "WHERE venue_id = :vid"), {"vid": venue_id}).mappings().all()
    except Exception as err:
        logger.warning("annual_total_cents failed for venue %s: %s", venue_id, err)
        return 0
    total = 0
    for r in rows:
        try:
            total += max(0, int(r["annual_fee_cents"] or 0))
        except (TypeError, ValueError):
            continue
    return total


def fees_by_pro(db, venue_id):
    """`{"ASCAP": cents, ...}` for the panel, zero-filled for every PRO."""
    out = {name: 0 for name in PRO_NAMES}
    try:
        rows = db.execute(text(
            "SELECT pro_name, annual_fee_cents FROM pro_licenses "
            "WHERE venue_id = :vid"), {"vid": venue_id}).mappings().all()
    except Exception as err:
        logger.warning("fees_by_pro failed for venue %s: %s", venue_id, err)
        return out
    for r in rows:
        key = (r["pro_name"] or "").strip().upper()
        if key in out:
            try:
                out[key] = max(0, int(r["annual_fee_cents"] or 0))
            except (TypeError, ValueError):
                pass
    return out


def suggested_per_show_cents(annual_cents, pct, shows):
    """The calculator: annual fees x recovery % / expected shows.

    Pure arithmetic with no database, so the browser and the server can
    agree without a round trip, and so a test can pin the rounding. Rounds
    DOWN -- a venue that over-recovers by a cent per show across a year
    would rather under-recover.
    """
    try:
        annual = max(0, int(annual_cents or 0))
        p = max(0, min(100, int(pct if pct is not None else 0)))
        n = int(shows or 0)
    except (TypeError, ValueError):
        return 0
    if annual <= 0 or p <= 0 or n <= 0:
        return 0
    return (annual * p) // (100 * n)


def settings(db, venue_id):
    """Everything the licensing panel and every discloser needs.

    `per_show_cents` is the STORED figure and `suggested_per_show_cents` is
    what the calculator would produce; they are deliberately separate,
    because the venue may type a figure the calculator did not suggest and
    the panel has to be able to say so.
    """
    row = None
    try:
        row = db.execute(text(
            "SELECT pro_recover_from_artist, pro_recover_pct, "
            "       pro_expected_shows, pro_per_show_cents "
            "FROM venues WHERE id = :vid"), {"vid": venue_id}).mappings().first()
    except Exception as err:
        logger.warning("pro recovery settings failed for venue %s: %s", venue_id, err)
    row = row or {}
    annual = annual_total_cents(db, venue_id)

    def _int(key):
        try:
            v = row.get(key)
            return None if v is None else int(v)
        except (TypeError, ValueError):
            return None

    pct = _int("pro_recover_pct")
    shows = _int("pro_expected_shows")
    per_show = _int("pro_per_show_cents") or 0
    enabled = bool(row.get("pro_recover_from_artist"))
    return {
        "enabled": enabled,
        "pct": pct,
        "expected_shows": shows,
        "per_show_cents": max(0, per_show),
        "annual_total_cents": annual,
        "fees": fees_by_pro(db, venue_id),
        "suggested_per_show_cents": suggested_per_show_cents(annual, pct, shows),
        "max_share_of_pay": MAX_SHARE_OF_PAY,
        # Live only when both halves are true. The checkbox alone recovers
        # nothing, and a figure alone is a calculation the venue has not
        # switched on -- and a surface that discloses a deduction nobody
        # is taking is worse than one that discloses none.
        "active": bool(enabled and per_show > 0),
    }


def per_show_cents(db, venue_id):
    """The venue's per-show figure, or 0 when it is not recovering."""
    try:
        s = settings(db, venue_id)
    except Exception as err:
        logger.warning("per_show_cents failed for venue %s: %s", venue_id, err)
        return 0
    return s["per_show_cents"] if s["active"] else 0


# ── the split across a night ──────────────────────────────────────────────

def acts_on_night(db, gig_id):
    """How many acts the license is being split between on this night.

    The SLOT COUNT, not the number booked, and that is the whole reason the
    split is stable. Bookings arrive one at a time: counting booked acts
    would charge the first act the whole figure and then have to re-cut it
    when the second signed, after the first act's contract had already
    stated a number. The slots are the venue's own statement of how many
    acts the night has, and they exist before anybody books.

    A cancelled slot is neither booked nor outstanding, so it is excluded --
    the same rule `get_venue_availability`'s slot strip uses. A legacy
    single-slot gig has NO `gig_slots` rows at all and answers 1.
    """
    try:
        n = db.execute(text(
            "SELECT COUNT(*) FROM gig_slots "
            "WHERE gig_id = :gid AND COALESCE(status,'') != 'cancelled'"),
            {"gid": gig_id}).scalar()
    except Exception as err:
        logger.warning("acts_on_night failed for gig %s: %s", gig_id, err)
        return 1
    return max(1, int(n or 0))


def deduction_cents(db, gig_id, venue_id, pay_cents):
    """What comes off THIS act's pay on THIS night, in cents.

    `pay_cents` is the act's resolved gross. None means TBD and returns 0 --
    see the module docstring. Zero pay returns 0 by the same arithmetic (a
    pure-door slot deducts at settlement instead, against the settled
    figure, which is where its pay actually appears).
    """
    try:
        if pay_cents is None:
            return 0
        gross = int(pay_cents)
        if gross <= 0:
            return 0
        share = per_show_cents(db, venue_id)
        if share <= 0:
            return 0
        acts = acts_on_night(db, gig_id)
        each = share // acts
        return min(each, int(gross * MAX_SHARE_OF_PAY))
    except Exception as err:
        logger.warning(
            "deduction_cents failed for gig %s venue %s: %s", gig_id, venue_id, err)
        return 0


# ── the words ─────────────────────────────────────────────────────────────

def _money(cents):
    return f"${int(cents or 0) / 100:,.2f}"


def explain(db, gig_id, venue_id, pay_cents, viewer="artist", venue_name=None):
    """The deduction and every sentence anybody says about it.

    ONE speller, for the same reason `billing_mode.disclosure` is one: this
    line appears on the gig modal, in the booking email, on two contract
    builders and on the act's Payments tab, and a venue deducting one figure
    while four surfaces describe it four ways is the drift those surfaces
    exist to prevent.

    Returns `None` when there is nothing to say -- which every caller must
    treat as "render nothing", never as "render a zero". A $0.00 licensing
    line on a night with no deduction invents a charge.
    """
    try:
        cents = deduction_cents(db, gig_id, venue_id, pay_cents)
        if cents <= 0:
            return None
        gross = int(pay_cents or 0)
        acts = acts_on_night(db, gig_id)
        share = per_show_cents(db, venue_id)
        capped = (share // acts) > cents
        who = venue_name or "The venue"

        split = ""
        if acts > 1:
            split = (f" The license covers the night, so {_money(share)} is "
                     f"split between the {acts} acts on it.")
        cap = ""
        if capped:
            cap = (f" Capped at {int(MAX_SHARE_OF_PAY * 100)}% of your fee for "
                   f"this slot, so it is less than the venue's usual share.")

        if viewer == "venue":
            body = (f"You are recovering {_money(cents)} of your public "
                    f"performance license fees from this act's pay"
                    f" — {_money(gross)} becomes {_money(gross - cents)}.")
            if acts > 1:
                body += (f" Your per-show figure is {_money(share)}, split "
                         f"between the {acts} acts on this night.")
            if capped:
                body += (f" It is capped at {int(MAX_SHARE_OF_PAY * 100)}% of "
                         f"this act's pay, which is why it is lower than your "
                         f"per-show figure.")
        else:
            body = (f"{who} recovers {_money(cents)} of its public "
                    f"performance license fees (ASCAP, BMI and the like) from "
                    f"this booking, so your pay for it is "
                    f"{_money(gross - cents)} rather than {_money(gross)}."
                    f"{split}{cap}")

        return {
            "label": LABEL,
            "cents": cents,
            "gross_cents": gross,
            "net_cents": gross - cents,
            "acts": acts,
            "per_show_cents": share,
            "capped": capped,
            # The short form goes beside the figure; the long one is the
            # hover text and the email paragraph. Both from here, so a
            # tooltip cannot say something the contract does not.
            "short": f"less {_money(cents)} {LABEL.lower()}",
            "amount_text": _money(cents),
            "net_text": _money(gross - cents),
            "gross_text": _money(gross),
            "detail": body,
        }
    except Exception as err:
        logger.warning("explain failed for gig %s: %s", gig_id, err)
        return None


def contract_clause(cents, gross_cents, acts=1, venue_name=None):
    """Section 5's licensing sentence, in the contract's own third person.

    Third person and not the second-person screen wording, for the reason
    `billing_mode.contract_payment_clause` gives: a signed document says
    what the parties agree, not what "you" do. Returns '' when there is no
    deduction, so the caller appends nothing.
    """
    try:
        c = int(cents or 0)
        g = int(gross_cents or 0)
    except (TypeError, ValueError):
        return ""
    if c <= 0:
        return ""
    who = venue_name or "Venue"
    night = ""
    try:
        if int(acts or 1) > 1:
            night = (f" This amount is Performer's share of the per-performance "
                     f"figure, divided among the {int(acts)} acts engaged for "
                     f"this date.")
    except (TypeError, ValueError):
        pass
    return (f"{who} shall deduct {_money(c)} from the compensation stated "
            f"above as Performer's contribution toward {who}'s public "
            f"performance license fees payable to performing rights "
            f"organizations, leaving a net payable to Performer of "
            f"{_money(g - c)}.{night} Maintaining those licenses remains "
            f"solely the responsibility of {who}.")


def email_vars(db, gig_id, venue_id, pay_cents, venue_name=None, prefix="pro"):
    """`explain` flattened into email-template variables.

    `render_template` has no inverted section, so the flag is POSITIVE and
    absent means "no deduction" -- the same rule every other section tag in
    this tree follows.
    """
    try:
        e = explain(db, gig_id, venue_id, pay_cents, viewer="artist",
                    venue_name=venue_name)
    except Exception as err:
        logger.warning("email_vars failed for gig %s: %s", gig_id, err)
        e = None
    if not e:
        return {f"{prefix}_fee_applies": "", f"{prefix}_fee_line": ""}
    return {
        f"{prefix}_fee_applies": "1",
        f"{prefix}_fee_label": e["label"],
        f"{prefix}_fee_amount": e["amount_text"],
        f"{prefix}_fee_net": e["net_text"],
        f"{prefix}_fee_gross": e["gross_text"],
        f"{prefix}_fee_line": e["detail"],
    }
