"""Who is on a gig — all of them.

2026-11-18. A multi-slot night has two, three, four acts. Every venue-facing
surface that asked "who is the artist on this gig?" got **one** answer, and
which one depended on where it asked:

  * `gigs.artist_id` — the legacy single-slot column. It is NULL on a gig
    booked slot-by-slot, so the venue's own iCal feed named nobody at all
    for gig 759 (two booked acts).
  * the first row of a slot query — the review-request email, which asked
    the venue "How was {first artist}?" and never mentioned the second.
  * the newest `gig_contracts` row — `list_venue_gigs`' COALESCE fallback,
    which names whichever act signed last.

Three different wrong answers to the same question. This module is the one
right answer: the slots in stage order, each with its artist, and formatters
for the places that need it as text, as email HTML, or as an iCal line.

**Naming.** "Lineup" is already taken. In this codebase a *lineup* is a band
format — Solo, Duo, Trio, Full Band — and `gig_pay.display_lineup` returns
one of those; the booking emails label `band_formats` as "Lineup". So the
bill of acts is "artists" here. (`flyer-editor.js` calls the same thing the
`bill`, which is the right word for a poster and the wrong one next to
`billing_mode` and `self_pay_billing`.)
"""

import logging

from sqlalchemy import text

logger = logging.getLogger("gigsfill.gig_artists")

# A slot that counts as somebody's. Mirrors the status set the booking email
# and the Activity Center use (see email_dispatch.send_booking_emails) —
# `pending_venue_approval` is on the bill because the venue is precisely the
# one who has to act on it, and an email that hid it would hide the decision.
TAKEN_STATUSES = ('booked', 'pending_contract', 'awaiting_venue_contract',
                  'pending_venue_approval')

# What each of those statuses is called when it is not a plain booking.
_STATUS_NOTE = {
    'pending_contract':         'contract pending',
    'awaiting_venue_contract':  'awaiting your signature',
    'pending_venue_approval':   'awaiting your approval',
}


def slots_on(db, gig_id, statuses=TAKEN_STATUSES, include_open=False):
    """Every taken slot on a gig, in stage order, with its artist's name.

    `include_open=True` also returns the slots nobody has booked, so a venue
    email can say "one slot still open" without a second query. Open rows
    come back with `artist_id` None.
    """
    try:
        rows = db.execute(text("""
            SELECT gs.id AS slot_id, gs.slot_number, gs.status,
                   gs.start_time, gs.end_time, gs.artist_id,
                   gs.artist_type, gs.booked_lineup,
                   a.name AS artist_name
            FROM gig_slots gs
            LEFT JOIN artists a ON a.id = gs.artist_id
            WHERE gs.gig_id = :gid
            ORDER BY gs.slot_number ASC, gs.id ASC
        """), {"gid": gig_id}).mappings().all()
    except Exception as e:
        logger.warning(f"slots_on({gig_id}) failed: {e}")
        return []

    return _select(rows, statuses, include_open)


def slots_on_raw(conn, gig_id, statuses=TAKEN_STATUSES, include_open=False):
    """`slots_on` for a raw DB-API connection.

    `scheduler.py` and `payout_scheduler.py` hold a sqlite3/_PgCompatConn
    cursor, not a SQLAlchemy session. Same shape out, so every formatter
    below works on either. `?` placeholders are translated for Postgres by
    the `_PgCompatConn` shim in backend/db.py.
    """
    try:
        cur = conn.execute("""
            SELECT gs.id AS slot_id, gs.slot_number, gs.status,
                   gs.start_time, gs.end_time, gs.artist_id,
                   gs.artist_type, gs.booked_lineup,
                   a.name AS artist_name
            FROM gig_slots gs
            LEFT JOIN artists a ON a.id = gs.artist_id
            WHERE gs.gig_id = ?
            ORDER BY gs.slot_number ASC, gs.id ASC
        """, (gig_id,))
        cols = [c[0] for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    except Exception as e:
        logger.warning(f"slots_on_raw({gig_id}) failed: {e}")
        return []
    return _select(rows, statuses, include_open)


def _select(rows, statuses, include_open):
    out = []
    wanted = tuple(statuses or ())
    for d in rows:
        d = dict(d)
        if d.get("artist_id") and d.get("status") in wanted:
            d["is_open"] = False
            out.append(d)
        elif include_open and not d.get("artist_id"):
            d["is_open"] = True
            out.append(d)
    return out


def taken(slots):
    """The taken slots out of ANY slot list, e.g. rows a route already loaded.

    Lets a route that has its own slot query reuse the same definition of
    "somebody's slot" rather than reinventing the status set inline, which
    is how `list_venue_gigs` ended up with one answer and the gig modal
    another.
    """
    return _select(slots, TAKEN_STATUSES, False)


def names(slots):
    """Just the artist names, in stage order, open slots dropped."""
    return [s.get("artist_name") or "an artist"
            for s in slots if not s.get("is_open")]


def name_list(slots, empty=""):
    """"A", "A and B", "A, B and C" — for a subject line or a sentence."""
    n = names(slots)
    if not n:
        return empty
    if len(n) == 1:
        return n[0]
    if len(n) == 2:
        return f"{n[0]} and {n[1]}"
    return ", ".join(n[:-1]) + f" and {n[-1]}"


def _time_range(slot):
    from backend.services.notification_service import format_time_12hr
    a = format_time_12hr(slot.get("start_time")) or ""
    b = format_time_12hr(slot.get("end_time")) or ""
    if a and b:
        return f"{a} – {b}"
    return a or b or ""


def text_list(slots):
    """One line per act, plain text: "Fridays Past (7:00 PM – 9:00 PM)"."""
    parts = []
    for s in slots:
        who = "Open slot" if s.get("is_open") else (s.get("artist_name") or "An artist")
        when = _time_range(s)
        parts.append(f"{who} ({when})" if when else who)
    return ", ".join(parts)


def ics_line(slots):
    """The artists for an iCal DESCRIPTION line.

    One act reads "Artist: Fridays Past"; more than one reads
    "Artists: Slot 1 Fridays Past (7:00 PM – 9:00 PM); Slot 2 ...", because
    a venue scanning its phone calendar needs the order and the times.
    """
    taken = [s for s in slots if not s.get("is_open")]
    if not taken:
        return ""
    if len(taken) == 1:
        return f"Artist: {taken[0].get('artist_name') or 'An artist'}"
    bits = []
    for s in taken:
        when = _time_range(s)
        label = f"Slot {s.get('slot_number')}" if s.get("slot_number") else "Slot"
        who = s.get("artist_name") or "An artist"
        bits.append(f"{label} {who}" + (f" ({when})" if when else ""))
    return "Artists: " + "; ".join(bits)


def artists_block(slots, highlight_artist_id=None, heading=None):
    """The whole bill as an email-ready HTML table, or "" for a one-act gig.

    Returns "" when there is nothing a one-artist email does not already
    say — a single taken slot and no open ones — so every caller can hand
    this to a `{{#artists_block}}` section and the one-act email stays
    exactly as it reads today. The key must be on
    `email_service._HTML_SAFE_KEYS` or the recipient sees the markup.
    """
    import html as _h

    taken = [s for s in slots if not s.get("is_open")]
    open_slots = [s for s in slots if s.get("is_open")]
    if len(taken) <= 1 and not open_slots:
        return ""
    if not taken and not open_slots:
        return ""

    if heading is None:
        # Not "lineup": these emails already carry a row labelled Lineup,
        # and it means Solo / Duo / Trio / Full Band. See the module docstring.
        heading = "Who's playing this date" if taken else "Slots on this date"

    rows = []
    for s in slots:
        when = _h.escape(_time_range(s))
        if s.get("is_open"):
            who = '<span style="color:#9ca3af;font-style:italic;">Open — not yet booked</span>'
            note = ""
        else:
            who = f'<strong>{_h.escape(s.get("artist_name") or "An artist")}</strong>'
            if highlight_artist_id is not None and s.get("artist_id") is not None \
                    and int(s["artist_id"]) == int(highlight_artist_id):
                who += ' <span style="color:#059669;font-size:12px;font-weight:600;">&#9679; this booking</span>'
            _rate = s.get("rate_url")
            if _rate:
                who += (
                    f' <a href="{_h.escape(str(_rate), quote=True)}" '
                    f'style="color:#7c3aed;font-size:12px;font-weight:600;'
                    f'text-decoration:none;white-space:nowrap;">'
                    f'&#11088; Rate Artist</a>')
            n = _STATUS_NOTE.get(s.get("status"))
            note = (f'<br><span style="color:#b45309;font-size:12px;">{_h.escape(n)}</span>'
                    if n else "")
        label = f'Slot {s.get("slot_number")}' if s.get("slot_number") else "Slot"
        # `note_text` is an optional per-slot figure the caller supplies --
        # the venue charge email puts each act's pay here, so the receipt
        # says who got what instead of one combined total.
        extra = s.get("note_text")
        extra_cell = (
            f'<td style="padding:6px 0 6px 12px;font-size:13px;color:#059669;'
            f'font-weight:600;white-space:nowrap;vertical-align:top;'
            f'text-align:right;">{_h.escape(str(extra))}</td>'
        ) if extra else ""

        # An optional "Rate Artist" link per row, from `rate_url` on the
        # slot.
        #
        # 2026-11-21, the owner, about the settlement receipt: *"let's
        # remove the Rate Fridays Past button, and instead put the Rate
        # Fridays Past in the Slot area. Slot 1 Fridays Past Rate Artist
        # 7:00 PM - 9:00 PM $5.00...keep this simple."*
        #
        # Which is better than the footer block it replaces: on a two-act
        # night that block was two stacked buttons naming acts the reader
        # then had to match back to the slots above. Here the ask sits next
        # to the act it is about.
        #
        # Each URL is its own signed token (`review_links`), so the link
        # opens the review page on the right artist. A slot with no URL --
        # already rated, already asked, or an open slot -- renders nothing,
        # which is why this is per slot and not a column heading.
        rows.append(
            f'<tr>'
            f'<td style="padding:6px 10px 6px 0;font-size:13px;color:#6b7280;'
            f'white-space:nowrap;vertical-align:top;">{_h.escape(label)}</td>'
            f'<td style="padding:6px 10px 6px 0;font-size:14px;color:#111827;'
            f'vertical-align:top;">{who}{note}</td>'
            f'<td style="padding:6px 0;font-size:13px;color:#6b7280;'
            f'white-space:nowrap;vertical-align:top;">{when}</td>'
            f'{extra_cell}'
            f'</tr>'
        )

    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="margin:0 0 20px 0;"><tr><td style="background:#f9fafb;'
        'border-left:3px solid #06b6d4;border-radius:4px;padding:14px 16px;">'
        f'<div style="font-size:12px;font-weight:600;letter-spacing:0.04em;'
        f'text-transform:uppercase;color:#1a1a2e;margin:0 0 8px 0;">{_h.escape(heading)}</div>'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0">'
        + "".join(rows) +
        '</table></td></tr></table>'
    )


def email_vars(db, gig_id, highlight_artist_id=None, include_open=True,
               heading=None, min_taken=0):
    """The three variables every venue-facing gig email wants.

    `artists_block` (HTML), `artist_names` ("A and B") and `artist_count`.
    Named `artist_names` rather than `artist_name` on purpose: the existing
    `artist_name` means "the one act this email is about" in 40-odd
    templates and must keep meaning that.

    `min_taken` suppresses the block unless at least that many acts are
    still on the gig. The cancellation email passes 1: cancelling the last
    act leaves nothing but open slots, and "Slots on this date: Open, Open"
    under a Gig Cancelled headline tells the venue nothing it did not just
    do itself.
    """
    slots = slots_on(db, gig_id, include_open=include_open)
    taken = [s for s in slots if not s.get("is_open")]
    block = ("" if len(taken) < min_taken
             else artists_block(slots, highlight_artist_id=highlight_artist_id,
                                heading=heading))
    return {
        "artists_block": block,
        "artist_names":  name_list(slots),
        "artist_count":  str(len(taken)) if len(taken) > 1 else "",
    }
