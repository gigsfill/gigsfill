"""Deleting a showcase, from whichever end the artist reaches for.

A showcase is two rows: the `artist_showcases` record that holds the
pitch, the share slug and the replies, and the `artist_external_gigs`
row that puts the date on the artist's own calendar (created together --
see `create_showcase`). Until 2026-11-11 each delete button knew about
only its own half:

  * deleting the gig off the calendar left the showcase listed on the
    Showcases page, pointing at a calendar row that no longer existed.
    That is what the owner hit: "i deleted a showcase gig. it's not
    showing on calendar, but it is showing on showcases page, not sure
    why."
  * deleting it from the Showcases page left the date on the calendar,
    now with nothing behind it -- so it read as an ordinary gig at a
    venue called "TBD", which is the bug the whole violet-bubble pass
    was about.

Both buttons come through here instead, so one gesture removes one
thing. The replies go with the showcase, as they already did on the
Showcases page: they were given for this show, and a list of addresses
attached to nothing is a list nobody consented to.

The one asymmetry is deliberate. A CONFIRMED showcase has a real room
and a real street address written onto the calendar row by
`announce_venue`, so that row has stopped being scaffolding and is a gig
the artist is playing. Deleting the headcount record must not take a
booked gig off their calendar with it.
"""
from sqlalchemy import text


def _ids_for_external_gig(db, artist_id, ext_id):
    rows = db.execute(
        text("SELECT id FROM artist_showcases "
             "WHERE external_gig_id = :g AND artist_id = :a ORDER BY id"),
        {"g": ext_id, "a": artist_id}).all()
    return [int(r[0]) for r in rows]


def _delete(db, artist_id, showcase_id):
    """One showcase and its replies. No commit -- the caller owns the
    transaction, because every caller deletes something else too."""
    # Deleted one id at a time rather than with an IN list: the same raw
    # SQL runs on SQLite and Postgres through the `?`/`%s` shim in
    # backend/db.py, and an expanding IN clause is the one thing that
    # does not survive the translation. A showcase per calendar row means
    # this loop runs once.
    db.execute(text("DELETE FROM showcase_rsvps WHERE showcase_id = :i"),
               {"i": showcase_id})
    db.execute(
        text("DELETE FROM artist_showcases WHERE id = :i AND artist_id = :a"),
        {"i": showcase_id, "a": artist_id})


def purge_for_external_gig(db, artist_id, ext_id):
    """The calendar end: the artist deleted the date, so the showcase it
    was holding goes too. Returns the showcase ids removed.

    Confirmed or not: the date they deleted is the show the replies were
    given for, and there is nothing left to gather heads for.
    """
    ids = _ids_for_external_gig(db, artist_id, ext_id)
    for i in ids:
        _delete(db, artist_id, i)
    return ids


def purge_showcase(db, artist_id, row):
    """The Showcases-page end: the showcase, its replies, and the calendar
    hold it made. `row` is the already-ownership-checked showcase.

    Returns the external-gig id removed, or None -- a showcase with no
    date never made one, and a confirmed one's row is a real gig.
    """
    showcase_id = int(row["id"])
    ext_id = row["external_gig_id"]
    confirmed = str(row["status"] or "").lower() == "confirmed"
    _delete(db, artist_id, showcase_id)
    if ext_id and not confirmed:
        db.execute(
            text("DELETE FROM artist_external_gigs "
                 "WHERE id = :g AND artist_id = :a"),
            {"g": ext_id, "a": artist_id})
        return int(ext_id)
    return None
