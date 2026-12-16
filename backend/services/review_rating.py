"""The one place a review write refreshes the aggregate it changed.

`artists.avg_rating` / `artists.review_count` and the matching pair on
`venues` are DENORMALIZED: the truth lives in `artist_reviews` /
`venue_reviews`, and these columns are a cache that something has to
refresh. Nothing enforces that, and nothing notices when it is skipped,
because the surface that shows the cache is never the surface that shows
the truth -- `GET /api/artists/{id}/reviews/summary` computes the average
LIVE off the table (so the artist's own profile is always right), while
`starBadge(avg_rating, review_count)` renders the cached pair on every
card in artist search, the venue's Search Artists list and the gig modal's
line-up rows. A stale cache therefore advertises a star rating on the
cards and denies it on the profile, with no error anywhere.

Found 2026-12-16 by comparing the two in production: artists 1 and 2 both
carried `avg_rating = 5.0, review_count = 1` with **zero** visible review
rows. The recompute had been hand-copied into three of the write paths and
was missing from the rest -- and the missing ones include the only DELETE
a venue can actually press.

Who refreshed and who did not, before this module:

  recomputed    reviews.submit_gig_review          (inline copy)
  recomputed    reviews.submit_general_review      (inline copy)
  recomputed    reviews.toggle_review_visibility   (inline copy)
  SKIPPED       reviews.delete_artist_review       <- the LIVE Delete Review
                                                      button in review-modal.js
  SKIPPED       reviews.update_artist_review       (PUT)
  SKIPPED       reviews.delete_review_by_id
  SKIPPED       review_links.submit_review_via_token (both directions)
  SKIPPED       gig_cleanup.delete_gig_completely
  SKIPPED       gigs.delete_recurring_gigs

The three inline copies also disagreed with each other: two wrote the bare
`AVG()`, which is NULL when no rows survive, and the third wrote
`avg or 0`. Both read the same on screen -- `starBadge` guards on BOTH
values and `No reviews` is what either produces -- so this module keeps
NULL, the value the two LIVE senders were already writing, rather than
changing what production holds for no gain.

**Two resolvers, because there are two handles.** `reviews.py` works on a
SQLAlchemy session; `review_links.py` works on a raw DB-API connection
(its whole token path does). Same split as
`gig_visibility.stored_calendar_radius` / `_raw`. Do not make one call the
other -- interleaving a raw write with an open ORM session is this tree's
"database is locked" bug.

Every function here SWALLOWS its own failure, loudly. The caller has
already committed the thing the user asked for: a delete that succeeded
and then raised on a cache refresh would read to the venue as a failed
delete, and the cache is reconstructible from the table at any time.
"""

import logging

logger = logging.getLogger("gigsfill.review_rating")

# (review table, entity table, entity key column) -- the only two shapes.
_ARTIST = ("artist_reviews", "artists", "artist_id")
_VENUE = ("venue_reviews", "venues", "venue_id")


def _sql(spec):
    reviews, entity, key = spec
    return (
        f"SELECT ROUND(AVG(rating),1) AS avg, COUNT(*) AS cnt "
        f"FROM {reviews} WHERE {key} = :eid AND is_visible = 1",
        f"UPDATE {entity} SET avg_rating = :avg, review_count = :cnt WHERE id = :eid",
    )


def _recompute(db, spec, entity_id):
    """SQLAlchemy-session half. Commits its own write."""
    if not entity_id:
        return
    from sqlalchemy import text
    select_sql, update_sql = _sql(spec)
    try:
        row = db.execute(text(select_sql), {"eid": entity_id}).mappings().first()
        if not row:
            return
        db.execute(text(update_sql),
                   {"avg": row["avg"], "cnt": row["cnt"] or 0, "eid": entity_id})
        db.commit()
    except Exception as e:
        # Never re-raise: see the module docstring. Logged, because a cache
        # that silently stops refreshing is exactly how this was missed.
        logger.warning(
            f"{spec[1]} rating recompute failed for id {entity_id}: "
            f"{type(e).__name__}: {e}")


def _recompute_raw(conn, spec, entity_id):
    """DB-API half, for callers that never open a session."""
    if not entity_id:
        return
    select_sql, update_sql = _sql(spec)
    select_sql = select_sql.replace(":eid", "?")
    update_sql = update_sql.replace(":avg", "?").replace(":cnt", "?").replace(":eid", "?")
    try:
        row = conn.execute(select_sql, (entity_id,)).fetchone()
        if row is None:
            return
        # A raw row here is a sqlite3.Row or a plain tuple depending on the
        # caller's row_factory -- index it, never .get() it.
        avg, cnt = row[0], row[1] or 0
        conn.execute(update_sql, (avg, cnt, entity_id))
        getattr(conn, "connection", conn).commit()
    except Exception as e:
        logger.warning(
            f"{spec[1]} rating recompute (raw) failed for id {entity_id}: "
            f"{type(e).__name__}: {e}")


def recompute_artist_rating(db, artist_id):
    """Refresh artists.avg_rating / review_count after any artist_reviews write."""
    _recompute(db, _ARTIST, artist_id)


def recompute_venue_rating(db, venue_id):
    """Refresh venues.avg_rating / review_count after any venue_reviews write."""
    _recompute(db, _VENUE, venue_id)


def recompute_artist_rating_raw(conn, artist_id):
    """`recompute_artist_rating` for a raw DB-API connection or cursor."""
    _recompute_raw(conn, _ARTIST, artist_id)


def recompute_venue_rating_raw(conn, venue_id):
    """`recompute_venue_rating` for a raw DB-API connection or cursor."""
    _recompute_raw(conn, _VENUE, venue_id)


def recompute_artists(db, artist_ids):
    """Several artists at once -- for a gig delete, which takes a whole night.

    The ids must be collected BEFORE the DELETE: once the rows are gone
    there is nothing left to ask whose rating changed, which is why the
    two gig-delete paths could not simply have a call appended.
    """
    for aid in {a for a in (artist_ids or []) if a}:
        recompute_artist_rating(db, aid)
