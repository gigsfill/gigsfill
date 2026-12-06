"""Member availability — the single source of truth.

2026-10-05. Artist-level blackouts are gone. They were a hard block that
removed a band from bookings, preferred-artist blasts, the open-gig digest
and hold offers — and that turned out to be the wrong shape for a live-music
marketplace, because a four-piece whose drummer is away is still a trio, and
a trio whose bass player is away is still a duo. Suppressing the offer took
the decision away from the band.

What is left is one fact: which members have marked themselves off. Everything
else is derived from it.

  members_off()  — who cannot play on a date, and why.
  everyone_off() — nobody in the band is free.

2026-12-06 finished the job the 2026-10-05 pass started. `everyone_off` had
stayed a HARD BLOCK in three places, and the owner's reasoning for ending
that is the same reasoning as above, carried one step further: *"if one
member is marked off, the band still might have a different lineup they can
play with ... regardless, the band is notified and can make a decision"*, and
*"keep everything consistent period"*. So nothing refuses on it now. It still
DECIDES WORDING -- "nobody in your line-up is free" is a louder sentence than
"one member is away" and earns the stronger recommendation -- and it still
suppresses the venue's BULK ask, which is a mass send the venue is told about
by name rather than a gesture of the band's.

Note which way the old rule ran. The hard block sat on declaring
availability, which commits nothing and is reversible, and was absent from
booking, slot-booking and accepting an offer, which create a real obligation
-- all three lost theirs in the 2026-10-05 pass. Backwards, and invisible:
`finalize`'s copy made the venue's Offer Slot button log a pick, roll it back
and 409 with nothing on screen (gig 790).

  members_off_notice() — the one sentence every surface says about it, so
                   the dialog, the offer email and the in-app row cannot
                   come to describe one night three ways. Its JS twin is
                   `gfMembersOffNotice` in `gig-modal.js` and
                   `tests/js/a_member_off_is_a_warning.js` pins them.

`SQL_NO_MEMBER_FREE` is the same rule as a fragment, for the blast and digest
queries that filter thousands of rows in SQL and cannot call into Python per
artist. It is written once here so the two can never drift.
"""
import logging

from sqlalchemy import text

logger = logging.getLogger(__name__)


# Statuses that mean a slot is a real commitment rather than a browse. The
# same four _check_artist_time_conflict uses in routes/gigs.py — defined once
# here so the calendar and the booking guard cannot drift on what "booked"
# means.
COMMITTED_SLOT_STATUSES = (
    "('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')"
)


# Embedded in a WHERE as `AND NOT (...)` to keep a band that has anyone free.
# `{a}` is the alias of the artists row in the outer query; `{d}` is the name
# of the gig-date bind.
#
# "Nobody is free" is expressed as NOT EXISTS(a member with no day-off row)
# rather than "every member has a row", because the latter is false for a band
# with no members at all and would silently suppress nothing. The EXISTS guard
# makes the no-members case explicit instead: a band with no members is never
# treated as fully unavailable.
SQL_NO_MEMBER_FREE = """
    EXISTS (
        SELECT 1 FROM (
            SELECT user_id FROM artists WHERE id = {a}.id AND user_id IS NOT NULL
            UNION
            SELECT user_id FROM entity_users
            WHERE entity_type = 'artist' AND entity_id = {a}.id
        ) _any_m
    )
    AND NOT EXISTS (
        SELECT 1 FROM (
            SELECT user_id FROM artists WHERE id = {a}.id AND user_id IS NOT NULL
            UNION
            SELECT user_id FROM entity_users
            WHERE entity_type = 'artist' AND entity_id = {a}.id
        ) _free_m
        WHERE NOT EXISTS (
            SELECT 1 FROM member_days_off d
            WHERE d.user_id = _free_m.user_id
              AND (d.artist_id = 0 OR d.artist_id = {a}.id)
              AND date(d.day) = date({d})
        )
    )
"""


def sql_no_member_free(artist_alias: str = "a", date_bind: str = ":gdate") -> str:
    """The fragment above, bound to a query's own alias and date parameter."""
    return SQL_NO_MEMBER_FREE.format(a=artist_alias, d=date_bind)


def members_off(db, artist_id: int, day: str, current_user_id: int = None):
    """Who in this band cannot play on `day`.

    `current_user_id` marks the asker's own rows `is_self`, so a screen can
    say "you have marked that date off" rather than naming them in the third
    person. Left out, every row comes back `is_self: False`.

    Returns [{user_id, name, scope, is_self, with_artist, venue}], where scope is
    "all"  — marked off from their own profile, so every band they play in
    "band" — marked off on this band's calendar
    "gig"  — committed to a gig with another band (derived; see
             availability._other_band_commitments)

    Imported lazily to avoid a circular import: routes.availability already
    imports this module for the SQL fragment.
    """
    if not day:
        return []
    from backend.routes.availability import _member_blackouts_for_gig
    return _member_blackouts_for_gig(db, artist_id, str(day)[:10],
                                     current_user_id=current_user_id)


def everyone_off(db, artist_id: int, day: str) -> bool:
    """True when no member of this band is free on `day`.

    The one case that still suppresses an email. It cannot hurt a stripped-down
    line-up: if a duo could play, at least one member is free and the offer
    still goes out.
    """
    if not day:
        return False
    row = db.execute(text(f"""
        SELECT CASE WHEN {sql_no_member_free('a', ':gdate')} THEN 1 ELSE 0 END AS hit
        FROM artists a WHERE a.id = :aid
    """), {"aid": artist_id, "gdate": str(day)[:10]}).first()
    return bool(row and row[0])


def members_off_notice(names, all_off: bool, *, for_offer: bool = False):
    """The one sentence every surface says about members being away.

    Returns `("", "")` when nobody is off, so a caller can drop the block
    entirely rather than printing an empty heading. Otherwise
    `(headline, body)` -- two pieces because the dialog wants a title and
    the email wants a bold lead-in, and a single blob would be split two
    different ways by the two of them.

    `all_off` picks the SEVERITY, not whether to warn: everybody away is a
    louder sentence and earns the stronger recommendation, but neither
    refuses anything. `for_offer` switches the verb from booking to
    accepting, because an offer already names a date and a slot and
    "before you book this" reads as advice about a different gesture.

    The names are the act's own members, so they go in plain and are
    escaped by whichever renderer takes them -- never pre-escaped here, or
    the dialog shows `&amp;` (CLAUDE.md, on `sms_service.notify_entity`).
    """
    who = [str(n) for n in (names or []) if str(n or "").strip()]
    if not who:
        return ("", "")
    joined = who[0] if len(who) == 1 else (
        ", ".join(who[:-1]) + " and " + who[-1])
    verb = "accept" if for_offer else "book"
    if all_off:
        head = "Nobody in your line-up is free that night"
        body = (f"Every member of your line-up has marked that date off "
                f"({joined}). You can still {verb} this — you know your "
                f"line-up and we do not — but do not {verb} it unless you "
                f"are sure somebody can actually play. We recommend "
                f"clearing the date on your Availability calendar first, so "
                f"the rest of GigsFill stops telling people you are away.")
    else:
        head = "Someone in your line-up is away that night"
        body = (f"{joined} marked that date off. A four-piece without its "
                f"drummer is still a trio, so this is yours to judge — "
                f"just do not {verb} it unless you know the line-up works "
                f"without them. If it does not, clear the date on your "
                f"Availability calendar instead.")
    return (head, body)


def describe_for_email(db, artist_id: int, day: str) -> str:
    """One plain-text line naming who is away, for the gig emails.

    Empty string when everyone is free, so callers can drop the line entirely
    rather than printing "Unavailable: none".
    """
    off = members_off(db, artist_id, day)
    if not off:
        return ""
    # Names only. Why someone cannot play is their business — including when
    # the reason is a gig with another band — and it changes nothing about the
    # decision in front of the reader: that member is out.
    return ", ".join(m["name"] for m in off)


# ══════════════════════════════════════════════════════════════════════════════
# STANDING AVAILABILITY (2026-11-21)
# ══════════════════════════════════════════════════════════════════════════════
# The owner: *"we need to check availability with bands. Bands override
# everything."*
#
# "I'm available this date" at a `venue_books` venue is not a booking — it is
# an answer the venue PLANS on. The row sits in `gig_waitlist` with
# `source='availability'` until the venue finalizes, which can be weeks later.
# Nothing connected the two facts, so a member could mark Friday off the day
# after the band said it could play Friday, and the venue would keep building
# a schedule around an answer that was no longer true.
#
# The rule, after the 2026-12-06 pass collapsed the owner's three answers
# into one: **the row always stands and the band is always told.** Some
# members off or all of them changes only how loud the sentence is, never
# what happens to the answer. The everybody-off arm used to DELETE the row
# and tell everyone it had gone, which is the system retracting the band's
# own answer on its behalf -- *"regardless, the band is notified and can
# make a decision"*. A four-piece whose drummer is away is still a trio
# (2026-10-05), and only the band knows whether that is true tonight.
#
# `everyone_off` still decides the WORDING, and it is the one resolver
# rather than a count of the names in `members_off()`: that list also
# carries members DERIVED as busy with another band, which
# `SQL_NO_MEMBER_FREE` does not consider, so the two can disagree -- four
# names listed and `everyone_off` false. Keeping the severity on the one
# resolver means it cannot drift from what the venue's bulk ask suppresses
# on, which is now the only thing `everyone_off` still gates.
#
# Called by EVERY door that writes `member_days_off`, which is three:
# `_toggle_day` (both toggle endpoints), `set_weekday_occurrences` and
# `set_day_scope`. `tests/test_bands_override_availability.py` fails if a
# fourth appears without it.
#
# A FINALIZED row is deliberately untouched: by then it is a booking with a
# contract, possibly a charge, and its own cancellation rules. That gap is
# real and is logged rather than papered over here.

def _bands_marked_off(db, user_id: int, day: str):
    """Bands this user plays in that their day-off row on `day` covers.

    An `artist_id = 0` row covers every band; an `artist_id = N` row covers
    only that one. Reading it back from the table rather than from whatever
    the caller just wrote keeps the three write doors from each having to
    model scope a second time.
    """
    rows = db.execute(text("""
        SELECT a.id
          FROM artists a
         WHERE a.deleted_at IS NULL
           AND a.id IN (
                 SELECT id FROM artists WHERE user_id = :u
                 UNION
                 SELECT entity_id FROM entity_users
                  WHERE entity_type = 'artist' AND user_id = :u
           )
           AND EXISTS (
                 SELECT 1 FROM member_days_off d
                  WHERE d.user_id = :u
                    AND (d.artist_id = 0 OR d.artist_id = a.id)
                    AND date(d.day) = date(:d)
           )
    """), {"u": user_id, "d": str(day)[:10]}).fetchall()
    return [int(r[0]) for r in rows]


# The bands this user plays in, as a subquery. Spelled once: it appears in
# the precheck three times and in `_bands_marked_off`, and an `artists`-only
# version would silently exclude every member who is not the owner.
_MY_ARTISTS = """
    SELECT id FROM artists WHERE user_id = :u
    UNION
    SELECT entity_id FROM entity_users
     WHERE entity_type = 'artist' AND user_id = :u
"""


def recheck_standing_availability(db, user_id: int, days):
    """React to a member marking themselves off on `days`.

    Returns {"withdrawn": [...], "warned": [...], "booked": [...]} —
    (artist_id, gig_id) pairs, for the tests; all three callers discard it.
    Never raises: a day off is the member's own record and must be saved
    whatever happens downstream.

    `withdrawn` is always EMPTY since 2026-12-06 and the key is kept so the
    shape is stable: nothing here deletes an availability row any more, and
    a test asserting that list is empty is asserting the current rule.

    The caller commits its own write FIRST. This reads `member_days_off` back,
    so an uncommitted mark would be invisible and the recheck would silently
    do nothing.
    """
    out = {"withdrawn": [], "warned": [], "booked": []}
    try:
        wanted = [str(d)[:10] for d in (days or []) if d]
    except TypeError:
        return out
    if not wanted:
        return out

    from backend.services import booking_mode as _bm

    # One query to leave early. "Repeat weekly" can hand this a year of
    # Saturdays, and the overwhelmingly common case is a member who has given
    # no venue a standing answer at all -- without this that costs ~250
    # queries to conclude nothing. Deliberately NOT scoped to the bands the
    # mark covers: that is the expensive part, and this only has to be cheap
    # and over-inclusive, since the loop below re-decides everything.
    days_sorted = sorted(set(wanted))
    binds = {"src": _bm.SOURCE_AVAILABILITY, "u": user_id}
    binds.update({"d%d" % i: d for i, d in enumerate(days_sorted)})
    in_days = ", ".join("date(:d%d)" % i for i in range(len(days_sorted)))
    try:
        # Availability OR a booking. 2026-11-21: the first version asked
        # only about availability and returned early, which would have
        # skipped the booked-gig notice below entirely -- a shortcut that
        # silently disables the work it is meant to speed up.
        any_standing = db.execute(text("""
            SELECT 1
              FROM gig_waitlist w
              JOIN gigs g ON g.id = w.gig_id
             WHERE w.source = :src
               AND w.finalized_at IS NULL
               AND date(g.date) IN (%(d)s)
               AND w.artist_id IN (%(mine)s)
             LIMIT 1""" % {"d": in_days, "mine": _MY_ARTISTS}), binds).first()
        if not any_standing:
            any_standing = db.execute(text("""
                SELECT 1 FROM gig_slots s JOIN gigs g ON g.id = s.gig_id
                 WHERE s.artist_id IN (%(mine)s)
                   AND s.status IN %(st)s
                   AND date(g.date) IN (%(d)s)
                 LIMIT 1""" % {"d": in_days, "mine": _MY_ARTISTS,
                                "st": COMMITTED_SLOT_STATUSES}),
                binds).first()
        if not any_standing:
            any_standing = db.execute(text("""
                SELECT 1 FROM gigs g
                 WHERE g.artist_id IN (%(mine)s)
                   AND COALESCE(g.is_multi_slot, 0) = 0
                   AND date(g.date) IN (%(d)s)
                 LIMIT 1""" % {"d": in_days, "mine": _MY_ARTISTS}),
                binds).first()
    except Exception as e:
        # Fall through to the slow path rather than skipping the work: a
        # failed shortcut must not be able to leave an answer stale.
        logger.warning("[AVAIL] recheck: standing-answer precheck failed "
                       "user=%s: %s", user_id, e)
        any_standing = True
    if not any_standing:
        return out

    for day in days_sorted:
        try:
            band_ids = _bands_marked_off(db, user_id, day)
        except Exception as e:
            logger.warning("[AVAIL] recheck: band lookup failed user=%s "
                           "day=%s: %s", user_id, day, e)
            continue
        for artist_id in band_ids:
            try:
                rows = db.execute(text("""
                    SELECT w.id, w.gig_id, w.picked_at,
                           g.venue_id, g.date,
                           v.venue_name
                      FROM gig_waitlist w
                      JOIN gigs g ON g.id = w.gig_id
                      LEFT JOIN venues v ON v.id = g.venue_id
                     WHERE w.artist_id = :aid
                       AND w.source = :src
                       AND w.finalized_at IS NULL
                       AND (w.offer_declined = 0 OR w.offer_declined IS NULL)
                       AND date(g.date) = date(:d)
                       AND COALESCE(g.status, '') != 'cancelled'
                """), {"aid": artist_id, "src": _bm.SOURCE_AVAILABILITY,
                       "d": day}).mappings().all()
            except Exception as e:
                logger.warning("[AVAIL] recheck: row lookup failed artist=%s "
                               "day=%s: %s", artist_id, day, e)
                continue
            try:
                all_off = everyone_off(db, artist_id, day)
            except Exception as e:
                # Not knowing is a reason to leave the row alone, never to
                # delete it.
                logger.warning("[AVAIL] recheck: everyone_off failed "
                               "artist=%s day=%s: %s", artist_id, day, e)
                continue

            # A BOOKING on the same date (2026-11-21). Separate from the
            # availability rows above and never destructive -- see
            # `_warn_booked`.
            try:
                for b in _booked_on(db, artist_id, day):
                    try:
                        _warn_booked(db, user_id, artist_id, b, all_off)
                        out.setdefault("booked", []).append(
                            (artist_id, int(b["gig_id"])))
                    except Exception as e:
                        logger.warning("[AVAIL] recheck: booked gig=%s "
                                       "artist=%s: %s", b["gig_id"],
                                       artist_id, e, exc_info=True)
            except Exception as e:
                logger.warning("[AVAIL] recheck: booked lookup artist=%s "
                               "day=%s: %s", artist_id, day, e)
            for r in rows:
                try:
                    # NOTHING IS WITHDRAWN HERE ANY MORE (2026-12-06).
                    # `_withdraw_stale` DELETEd the availability row when
                    # everybody went off, which is the system retracting
                    # the band's own answer on its behalf -- the most
                    # destructive form of the hard block the owner ended:
                    # *"regardless, the band is notified and can make a
                    # decision"*. It is told loudly instead, and the way
                    # out is the withdraw control it already has.
                    _warn_members_off(db, user_id, artist_id, r, all_off)
                    out["warned"].append((artist_id, int(r["gig_id"])))
                except Exception as e:
                    logger.warning("[AVAIL] recheck: gig=%s artist=%s: %s",
                                   r["gig_id"], artist_id, e, exc_info=True)
    return out


def _booked_on(db, artist_id: int, day: str):
    """Gigs this act is COMMITTED to on `day` -- both gig shapes.

    Single-slot gigs store the booked artist on `gigs.artist_id`; multi-slot
    gigs store one per row in `gig_slots` (CLAUDE.md). A query that checked
    only one shape would find nothing for most of this database, which is
    `is_multi_slot = 1` throughout -- and the failure would be silence, not
    an error.
    """
    return db.execute(text(f"""
        SELECT g.id AS gig_id, g.date, v.venue_name
          FROM gig_slots s
          JOIN gigs g ON g.id = s.gig_id
          LEFT JOIN venues v ON v.id = g.venue_id
         WHERE s.artist_id = :aid
           AND s.status IN {COMMITTED_SLOT_STATUSES}
           AND date(g.date) = date(:d)
           AND COALESCE(g.status, '') != 'cancelled'
        UNION
        SELECT g.id AS gig_id, g.date, v.venue_name
          FROM gigs g
          LEFT JOIN venues v ON v.id = g.venue_id
         WHERE g.artist_id = :aid
           AND COALESCE(g.is_multi_slot, 0) = 0
           AND date(g.date) = date(:d)
           AND COALESCE(g.status, '') != 'cancelled'
    """), {"aid": artist_id, "d": str(day)[:10]}).mappings().all()


def _warn_booked(db, user_id: int, artist_id: int, row, all_off: bool):
    """A member marked off on a date this act is BOOKED for.

    2026-11-21. The availability half of this shipped first and this gap was
    logged with it: a member could mark off a night the band had a signed
    booking on, and nothing noticed.

    **Nothing is cancelled here, ever.** A booking has a contract behind it
    and often a charge, it has its own cancellation endpoints with their own
    rules, and this is a calendar click. Deleting half a booking as a side
    effect of one is the worst thing this code could do -- which is exactly
    why the availability path refuses to touch a `finalized_at` row.

    The VENUE is not told either, on purpose. A trio playing as a duo is the
    band's call (2026-10-05), and if the night really cannot happen the band
    has to cancel through the door that notifies the venue, refunds and
    frees the slot. A notice from us saying "your booked act may have a
    problem" would start that conversation without any of that happening.
    """
    venue = row["venue_name"] or "a venue"
    name = _artist_name(db, artist_id)
    if all_off:
        _notify_band(
            db, artist_id, None,
            ntype="booked_gig_nobody_free",
            title="Nobody can play a gig you are booked for",
            message=(f"Every member of {name} is now marked off for "
                     f"{row['date']}, and you are BOOKED at {venue} that "
                     f"night. This will not cancel itself \u2014 open the "
                     f"gig and cancel it if you cannot play, so {venue} can "
                     f"find someone else."),
            gig_id=int(row["gig_id"]))
    else:
        _notify_band(
            db, artist_id, user_id,
            ntype="booked_gig_member_off",
            title="A member is away on a gig you are booked for",
            message=(f"Someone in {name} has marked {row['date']} off, and "
                     f"you are booked at {venue} that night. Fine if the "
                     f"line-up works without them \u2014 if it does not, "
                     f"cancel from the gig itself so {venue} knows."),
            gig_id=int(row["gig_id"]))
    db.commit()


def _artist_name(db, artist_id: int) -> str:
    return db.execute(text("SELECT name FROM artists WHERE id = :aid"),
                      {"aid": artist_id}).scalar() or "Your act"


def _notify_band(db, artist_id: int, skip_user_id, *, ntype, title, message,
                 gig_id=None, venue_id=None):
    """In-app only, deliberately — the same call the owner's every-email-is-a-
    template rule leaves alone, because this is a nudge about a date rather
    than a promise about one. `skip_user_id` is the member who just clicked:
    telling them what they themselves did is noise.
    """
    from backend.services.notification_service import create_notification
    from backend.utils import get_all_entity_users
    for u in get_all_entity_users(db, "artist", int(artist_id)):
        if skip_user_id is not None and int(u["user_id"]) == int(skip_user_id):
            continue
        create_notification(db, u["user_id"], ntype, title, message,
                            gig_id=gig_id, venue_id=venue_id,
                            artist_id=int(artist_id),
                            entity_type="artist", entity_id=int(artist_id))


def _warn_members_off(db, user_id: int, artist_id: int, row, all_off: bool):
    """Somebody in the band is away on a date this act has offered.

    ONE function since 2026-12-06, where there were two. `_withdraw_stale`
    used to handle the everybody-away case by DELETEing the availability
    row and telling everyone it had gone -- the system retracting the
    band's own answer on its behalf, which is the most destructive form of
    the hard block the owner ended: *"regardless, the band is notified and
    can make a decision"*. Nothing is deleted now; `all_off` picks the
    SEVERITY of the sentence and nothing else, which is the same division
    of labour `members_off_notice` has everywhere else.

    The venue is deliberately NOT told. While the row stands the band's
    answer stands, and a note to the venue saying the act "may not be
    available" would be the screen second-guessing a decision the band has
    not made. If the band decides the night will not work it withdraws,
    and that path already tells the venue.

    In-app only, per `_notify_band`: this is a nudge about a date, not a
    promise about one.
    """
    venue = row["venue_name"] or "a venue"
    try:
        off = members_off(db, int(artist_id), str(row["date"] or "")[:10])
    except Exception as e:
        # The names only decide the wording; losing them must not lose the
        # warning, which is the whole point of this pass.
        logger.warning("[AVAIL] recheck: names lookup failed artist=%s "
                       "day=%s: %s", artist_id, row["date"], e)
        off = []
    head, body = members_off_notice([m["name"] for m in off], all_off)
    if not head:
        # Nobody is actually off (a derived commitment cleared between the
        # two reads). Say nothing rather than send an empty warning.
        return
    _notify_band(
        db, artist_id, user_id,
        ntype="availability_member_off",
        title=head,
        message=(f"You have told {venue} {_artist_name(db, artist_id)} can "
                 f"play {row['date']}. {body}"),
        gig_id=int(row["gig_id"]), venue_id=row["venue_id"])
    db.commit()
