"""A venue's ban on an artist, asked in one place.

2026-11-21. There were **nine** identical point-checks of
`venue_artist_bans` spread across `routes/gigs.py` (three),
`routes/preferred_artists.py` (two), `services/gig_hold.py` (two),
`routes/contracts.py` and `routes/gig_modal.py` -- same SQL, same message,
copied. CLAUDE.md's rule about the access gates is the rule here too: *a
local copy of a gate is correct exactly until the real one is tightened*,
and `flyers.py` is the standing example of what that costs (its own copy of
`check_venue_access` was missing `deleted_at IS NULL`, so all thirteen of
its gates accepted a tombstoned venue).

The gap that prompted it: `join_waitlist`'s `venue_books` branch -- the door
an artist uses to say it can play a date -- checked the gig's state and the
venue's suspension and **not the ban**. The modal early-returns for a banned
act so no button offered it, but a direct POST or a stale page would have put
a banned act on the venue's own picking list.

**This gate falls CLOSED on a lookup error**, unlike `block_if_suspended`
which deliberately falls open. The two differ because the failures differ: a
suspension is about money the platform is owed and over-blocking a paying
venue is the worse outcome, while a ban is the venue's explicit statement
about one artist, and putting that artist in front of them because a SELECT
failed is the outcome nobody can accept.
"""
import logging

from fastapi import HTTPException
from sqlalchemy import text

logger = logging.getLogger(__name__)


# The same question as a SQL fragment, for queries that filter MANY artists
# and cannot call into Python per row.
#
# 2026-11-21: `venue_lineup.awaiting_reply` needed it and wrote its own
# `NOT EXISTS (SELECT 1 FROM venue_artist_bans ...)`, which the test pinning
# this module caught within the hour. Exempting it would have been the wrong
# fix: the risk the test names is real for a bulk filter too -- if a ban ever
# grows a condition (an expiry, a scope), a hand-written copy keeps answering
# the old question and the only symptom is a banned act back on a list.
#
# `{a}` is the alias of the artists row in the outer query. Written as
# NOT EXISTS rather than `NOT IN (SELECT ...)`: `NOT IN` against a NULL in
# the subquery returns UNKNOWN for every row and would silently filter the
# whole list away.
SQL_NOT_BANNED = """
    NOT EXISTS (
        SELECT artist_id FROM venue_artist_bans vab
         WHERE vab.venue_id = :vid AND vab.artist_id = {a}.id
    )
"""


def sql_not_banned(artist_alias: str = "a") -> str:
    """The fragment above, bound to a query's own alias.

    The venue is always the `:vid` bind, which every caller already has --
    taking it as a parameter name too would be one more thing to get wrong
    in a query that has it right next to this.
    """
    return SQL_NOT_BANNED.format(a=artist_alias)


def is_banned(db, venue_id, artist_id) -> bool:
    """Has this venue banned this artist? Raises on a lookup failure, so a
    caller cannot mistake "could not tell" for "no"."""
    if not venue_id or not artist_id:
        return False
    row = db.execute(
        text("""SELECT 1 FROM venue_artist_bans
                 WHERE venue_id = :vid AND artist_id = :aid LIMIT 1"""),
        {"vid": int(venue_id), "aid": int(artist_id)}
    ).first()
    return row is not None


def block_if_banned(db, venue_id, artist_id, *, action="book at this venue"):
    """403 if the venue has banned this artist.

    `action` completes the sentence, because the doors differ: booking,
    accepting a hold, signing a contract, and -- since 2026-11-21 -- telling
    a venue you are available for a date. "You are not permitted to book"
    is the wrong sentence on the last one; nobody is booking anything.

    Keeps the `BANNED:` prefix the nine copies carried. Nothing reads it (no
    JS or test matches it), but it is what shows up in server logs next to
    the 403, and changing it would make the old lines unsearchable.
    """
    try:
        banned = is_banned(db, venue_id, artist_id)
    except Exception as e:
        # Closed, for the reason in the module docstring.
        logger.warning("[BAN] lookup failed venue=%s artist=%s: %s",
                       venue_id, artist_id, e)
        raise HTTPException(
            503, "Could not check this venue's artist list just now. "
                 "Please try again in a moment.")
    if banned:
        raise HTTPException(403, "BANNED: You are not permitted to %s." % action)
