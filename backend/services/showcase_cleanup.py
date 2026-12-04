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
import logging

from sqlalchemy import text

logger = logging.getLogger(__name__)


def _ids_for_external_gig(db, artist_id, ext_id):
    rows = db.execute(
        text("SELECT id FROM artist_showcases "
             "WHERE external_gig_id = :g AND artist_id = :a ORDER BY id"),
        {"g": ext_id, "a": artist_id}).all()
    return [int(r[0]) for r in rows]


def _asked_venues(db, artist_id, showcase_id):
    """Tell the venues this act asked, and take their buttons away.

    2026-12-01. `update_showcase`'s cancel branch has told the asked
    venues since 11-24; DELETING the same showcase told nobody, and the
    two are the same event to a venue -- the night it was asked about is
    gone. The owner deleted a Dec 3 showcase that a venue had said YES
    to, with a pay figure agreed, and that venue was never told: it kept
    the night on its calendar banner and a working reply link.

    Three constraints, and the first two are the ones that bite:

    IT RUNS BEFORE THE ROWS GO. Every variable in the notice is read off
    the pitch and the showcase (`notify_asked_venues_of_cancellation`
    INNER JOINs `artist_showcases`), so after the DELETE there is nothing
    to say. Same rule as `notify_offers_date_removed`.

    AN ALREADY-CANCELLED SHOWCASE IS NOT CANCELLED TWICE. The artist may
    cancel and then delete, and the cancel branch has already mailed
    every venue this one would. A second notice is a second email about
    one withdrawal.

    AND THE 12-01 FIX DID NOT ACTUALLY CLOSE THE CASE IT WAS WRITTEN
    FOR. The owner's report above was a venue that said YES to a cold
    pitch -- which is answered through `reply_token` and needs no account
    -- so the row had no `claimed_venue_id`, and the notice this function
    carefully calls filtered it straight back out. Reported again on
    12-03, same symptom, after the fix. The arm that mails an unclaimed
    YES lives in `notify_asked_venues_of_cancellation`, not here, so
    nothing on this path changed.

    IT NEVER RAISES. The artist pressed Delete; a notification problem
    must not leave the showcase half-removed.
    """
    from backend.services import venue_pitch as _vp
    try:
        status = str(db.execute(
            text("SELECT status FROM artist_showcases WHERE id = :i"),
            {"i": showcase_id}).scalar() or "").lower()
    except Exception:
        status = ""
    if status != "cancelled":
        try:
            _vp.notify_asked_venues_of_cancellation(db, showcase_id)
        except Exception as err:
            logger.warning("[ShowcaseCleanup] %s deleted but the asked "
                           "venues were not told: %s", showcase_id, err)
    # Belt and braces, and not redundant: the notice skips an UNANSWERED
    # cold ask (deliberately -- see
    # `notify_asked_venues_of_cancellation`), and it returns 0 without
    # clearing anything if its own read fails. An Approve pair left on a
    # deleted night is a dead button on the venue's Activity Center.
    try:
        for r in db.execute(
            text("SELECT reply_token FROM showcase_venue_pitches "
                 "WHERE showcase_id = :i AND artist_id = :a"),
                {"i": showcase_id, "a": artist_id}).all():
            if r[0]:
                _vp.clear_ask_notifications(db, r[0])
    except Exception as err:
        logger.warning("[ShowcaseCleanup] %s: could not clear the ask "
                       "prompts: %s", showcase_id, err)


def _delete(db, artist_id, showcase_id):
    """One showcase and its replies. No commit -- the caller owns the
    transaction, because every caller deletes something else too."""
    _asked_venues(db, artist_id, showcase_id)
    # Deleted one id at a time rather than with an IN list: the same raw
    # SQL runs on SQLite and Postgres through the `?`/`%s` shim in
    # backend/db.py, and an expanding IN clause is the one thing that
    # does not survive the translation. A showcase per calendar row means
    # this loop runs once.
    db.execute(text("DELETE FROM showcase_rsvps WHERE showcase_id = :i"),
               {"i": showcase_id})
    # The pitches go too, and this one is not housekeeping (2026-12-01).
    # `showcase_id` is NOT NULL on that table and every artist-facing
    # surface reads the pitches BY showcase, so an orphan is invisible to
    # the act -- but `reply_token` is still live, and the two readers of a
    # token (`routes/showcases._pitch_by_token`,
    # `showcase_booking._pitch`) do not join the showcase. Both then do
    # `sc = dict(sc) if sc else {}`, so the venue's reply page rendered
    # with a blank date and town, and a YES with a date typed into the
    # form would have driven `confirm` to create a REAL gig -- charge,
    # contract and the act booked -- off a showcase that no longer
    # exists. Two such rows were live when this was found.
    db.execute(
        text("DELETE FROM showcase_venue_pitches "
             "WHERE showcase_id = :i AND artist_id = :a"),
        {"i": showcase_id, "a": artist_id})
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
