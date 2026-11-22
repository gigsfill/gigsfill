"""Is this gig visible to artists yet? One rule, one place.

2026-11-20. A venue can now build a calendar and curate it before anyone
sees it. The owner's reason is the whole feature:

    *"maybe he curiates his calendar before 'publishing' it to the world.
    ...it's a bad look if he publishes dates, an artist is right on top
    of it and says they are available for a date, then he deletes it 5
    minutes later because he's still curating the calendar?"*

A draft gig is `gigs.is_draft = 1`. It exists, the venue can see and edit
it, and **nothing artist-facing may surface it or let anyone act on it**.

Why this module exists at all
----------------------------
The same mistake has been made twice in this codebase with a rule that
decides what a query returns, and both times the write-up ended with
"put it in one place":

  * `date('now')` was pasted into query after query until the artist
    warning on venue suspension silently told nobody anything;
  * the Styles list lived in six files, and changing one word took six
    edits.

A visibility rule is the same shape and worse, because the failure is
invisible: the page renders, it is just missing rows. So the rule is
written once, as a SQL fragment for queries and a Python twin for rows
already in hand, and `tests/test_draft_gigs.py` fails if the two stop
agreeing.

Its sibling, and why they are separate
--------------------------------------
`gigs.hold_status` already hides a gig from artists ("active"/"exhausted"
holds are invisible until the venue resolves them). Draft is the same
*shape* -- exists, not visible yet -- and it was tempting to reuse it.
Kept separate on purpose: `hold_status` drives an offer rotation, a
48-hour clock and a venue triage UI, and overloading it would mean a
draft gig entering the hold state machine. The two rules therefore both
appear in the artist-facing queries, each defined in one place.

Which direction a mistake runs
------------------------------
`is_draft` defaults to 0, so a query that forgets the filter is
**over-inclusive**: it shows a draft that should have been hidden. That
is the recoverable direction, and it is the one this shape can produce.
The under-inclusive failure -- a filter so strict it shows nobody
anything -- is what cost this project the suspension-warning bug, and it
cannot happen here: a NULL or missing value still reads as 0 and the gig
stays visible.
"""
import logging

logger = logging.getLogger("gigsfill.gig_visibility")


def published_sql(alias: str = "g") -> str:
    """The published-only condition, as a chunk of SQL to paste into a WHERE.

    Returns a leading-`AND` fragment so it drops into an existing WHERE
    clause with no punctuation thinking at the call site:

        WHERE g.status = 'open'
          {published_sql('g')}

    `COALESCE` rather than `= 0`, because a row written before the column
    existed, or by a path that never set it, reads NULL -- and NULL = 0 is
    NULL, which is not true, which would hide a published gig. That is the
    under-inclusive failure this module's docstring is about.
    """
    if not alias or not alias.replace("_", "").isalnum():
        # Interpolated into SQL, so it is not allowed to be interesting.
        raise ValueError(f"bad table alias: {alias!r}")
    return f"AND COALESCE({alias}.is_draft, 0) = 0"


def published_or_owned_sql(alias: str = "g", venue_alias: str = "v",
                           uid_param: str = "uid",
                           eu_alias: str = "eu2") -> str:
    """Published, OR the asking user is on the venue that owns it.

    The variant for a query a venue might also call. `published_sql` is
    the plain rule; this one adds the escape hatch, because a draft is
    *for* the venue and hiding it from them is the one thing the feature
    must not do.

    Separate function rather than an argument to `published_sql`, so the
    simple call site stays simple and the ownership version is impossible
    to use by accident.

    Ownership is tested the way `check_venue_access` tests it --
    `venues.user_id` plus `entity_users` -- so a team member on a
    multi-user account counts. `eu_alias` exists because the caller may
    already have an `eu` in scope (`GET /api/gigs` does, for its
    `is_test` clause).

    Added 2026-11-20 after `GET /api/gigs` leaked a draft onto an
    artist's calendar: the rule was hand-written there, which is exactly
    the copy this module exists to prevent.
    """
    for a in (alias, venue_alias, eu_alias, uid_param):
        if not a or not str(a).replace("_", "").isalnum():
            raise ValueError(f"bad SQL identifier: {a!r}")
    return (
        f"AND (COALESCE({alias}.is_draft, 0) = 0\n"
        f"     OR (:{uid_param} IS NOT NULL AND (\n"
        f"           {venue_alias}.user_id = :{uid_param}\n"
        f"           OR EXISTS (SELECT 1 FROM entity_users {eu_alias}\n"
        f"                       WHERE {eu_alias}.entity_type = 'venue'\n"
        f"                         AND {eu_alias}.entity_id = {venue_alias}.id\n"
        f"                         AND {eu_alias}.user_id = :{uid_param}))))"
    )


def is_published(row) -> bool:
    """The same rule, for a row already fetched.

    Pinned against `published_sql` by `tests/test_draft_gigs.py`, which
    runs both over the same rows and fails if they disagree.

    Accepts anything indexable by column name -- a `sqlite3.Row`, a
    SQLAlchemy mappings row, or a plain dict. Per CLAUDE.md a raw
    `conn.execute` row is a `sqlite3.Row` and has no `.get`, so this
    checks membership the way that type supports instead of assuming a
    dict. A row that does not carry the column at all is treated as
    published, matching the SQL's COALESCE and erring the recoverable way.
    """
    if row is None:
        return False
    try:
        keys = row.keys() if hasattr(row, "keys") else ()
        if "is_draft" not in keys:
            return True
        return _published_like_sql(row["is_draft"])
    except Exception:
        # Never let a visibility helper raise into a listing endpoint. The
        # recoverable answer is "visible", same as the COALESCE.
        logger.warning("is_published could not read is_draft; assuming published")
        return True


def _published_like_sql(v) -> bool:
    """Exactly what `COALESCE(x.is_draft, 0) = 0` answers, in Python.

    This is deliberately NOT `not _truthy(v)`, and the difference was
    found by the test that pins the two resolvers together. `_truthy`
    reads a value a *client* sent, where the string "false" plainly means
    false. SQL reads a value the *column* holds, and there
    `COALESCE('false', 0) = 0` is FALSE -- SQLite will not compare
    non-numeric text to an integer -- so SQL calls that row a draft while
    `_truthy` called it published. Two spellings of one rule, disagreeing,
    which is the whole thing `gig_visibility` exists to prevent.

    The column has INTEGER affinity, so SQLite converts '0'/'1' to
    integers on write and only genuinely non-numeric text survives as
    text. Nothing in the app writes that -- every writer binds 0 or 1 --
    so this branch exists to keep the two resolvers identical rather than
    to handle real data.
    """
    if v is None:
        return True
    if isinstance(v, bool):
        return not v
    try:
        return float(v) == 0
    except (TypeError, ValueError):
        # Non-numeric text: SQL's `= 0` is false, so the row is a draft.
        return False


def _truthy(v) -> bool:
    """Does a REQUEST mean "make this a draft"? 1 / '1' / 'true' / True.

    For request bodies and query strings only -- `is_published` reads
    stored rows and must mirror SQL instead (see `_published_like_sql`).

    Written out rather than `bool(v)` because `bool("0")` is True and
    `bool("false")` is True -- the same trap as `is_admin` being the TEXT
    `'false'`, which shipped an admin-gate bypass to production
    (CLAUDE.md, Changelog 2026-05-04).
    """
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    return str(v).strip().lower() in ("1", "true", "yes")


def is_draft_gig(db, gig_id: int) -> bool:
    """Look up one gig. False when it cannot be determined.

    Falls OPEN on a lookup failure, like `venue_suspension.block_if_suspended`
    and for the same reason: a gate that cannot read the database should not
    become an outage. The cost of being wrong here is one draft gig being
    bookable, not every booking refused.
    """
    from sqlalchemy import text
    try:
        row = db.execute(
            text("SELECT is_draft FROM gigs WHERE id = :gid"), {"gid": gig_id}
        ).mappings().first()
    except Exception as e:
        logger.warning(f"is_draft_gig lookup failed for gig {gig_id}: {e}")
        return False
    if not row:
        return False
    # `is_published`, NOT `_truthy`. 2026-11-20: this read a STORED
    # column with the request-side resolver, whose own docstring says
    # *"For request bodies and query strings only -- `is_published` reads
    # stored rows and must mirror SQL instead."* The two disagree for
    # `''`, `'false'` and `'no'`: SQL and `is_published` call those
    # drafts, `_truthy` calls them published and the gate opens.
    #
    # Unreachable with today's writers (the column has INTEGER affinity,
    # so every writer stores 0 or 1), which is exactly why it survived --
    # it was a third resolver using the wrong twin of a rule this module
    # exists to keep single, and `test_the_sql_and_the_python_agree`
    # pinned only the other two.
    return not is_published(row)


def block_if_draft(db, gig_id: int, audience: str = "artist"):
    """Refuse an artist-side action on an unpublished gig.

    **404, not 403.** A draft gig appears in no listing, so to an artist it
    does not exist -- and saying "this is a draft" would confirm the venue
    has dates it has not announced, which is precisely the privacy the
    feature is for. It also means an id-enumerating client cannot tell a
    draft from a deleted gig.

    Call this from everything that lets an artist commit to or engage with
    a gig. There are three doors into booking in this codebase --
    `book_gig`, `book_slot` and `book_with_contract` -- and CLAUDE.md
    records that the third has been missed before by exactly this kind of
    gate, so it is one shared function rather than three copies.
    """
    from fastapi import HTTPException
    if audience != "artist":
        return
    if is_draft_gig(db, gig_id):
        raise HTTPException(404, "Gig not found")


def roster_only_sql(alias: str = "g", venue_alias: str = "v",
                    uid_param: str = "uid", suffix: str = "ro",
                    aid_param: str = None) -> str:
    """A hand-booking venue's dates are its preferred roster's to see.

    2026-11-22, the owner, logged in as an artist with no relationship to
    a `venue_books` venue: *"Aztec Shawnee Theatre is showing up and it
    shouldn't. Fridays Past is not a preferred artist but we're still
    seeing Aztec calendar. This shouldn't happen."*

    At an `artist_books` venue an open date is an advertisement -- anyone
    may see it and book it, which is what the platform is for. At a
    `venue_books` venue nobody books anything: the venue hand-picks, and
    everything it does to reach out (`awaiting_reply`, the Ask, the
    Invite) is already scoped to its approved preferred artists. So a
    stranger seeing those dates is being shown a calendar they have no
    part in, and the blasts about such a venue were switched off on
    2026-11-21 for the same reason (`booking_mode.not_venue_books_sql`).

    Visible to, in order:

      * every venue that is NOT hand-booking -- the normal case, and the
        first clause so the common path is also the cheap one;
      * the venue's own people (`venues.user_id` + `entity_users`), the
        same ownership test `check_venue_access` uses;
      * an artist on the venue's APPROVED preferred list, reached through
        whichever of the asking user's artists holds the row;
      * anyone already engaged with the night -- booked on it, or holding
        a waitlist/availability row. Someone who answered before losing
        preferred status must not watch the date disappear, and that is
        the one case where hiding it would destroy work already done.

    **This rule fails in the dangerous direction**, unlike the rest of
    this module. `is_draft` defaults to 0, so forgetting that filter
    shows one row too many; here a predicate that is wrong shows a
    hand-booking venue's roster NOTHING, and the venue then sits waiting
    for availability that no artist was ever offered the chance to give.
    That is the shape of the suspension-warning bug this module's
    docstring is about. So the tests pin both directions, and the
    positive one -- *a preferred artist DOES see it* -- is the one that
    matters more.

    Anonymous callers get the first clause only, which is the right
    answer for the public city calendar with no second rule to maintain:
    with `:uid` NULL every other branch is false, so a hand-booking
    venue's dates simply are not public.

    `suffix` keeps the correlated aliases unique, because a caller may
    already have `eu`/`eu2`/`a`/`pa` in scope -- `GET /api/gigs` has
    three of those.

    Two modes, and the difference is the whole point
    ------------------------------------------------
    Pass `aid_param` and the question becomes *"may THIS ARTIST see it"*:
    the preferred row and the engagement test are scoped to that one
    artist, and **the venue-owner escape hatch is dropped**.

    That is not a detail. The owner's own account holds three artists AND
    the hand-booking venue, so the account-level rule answered "yes, you
    own the place" and left the reported bug exactly as it was -- Aztec
    still on Fridays Past's calendar. On an artist's calendar the viewer is
    acting AS an artist, the gig is not bookable by that artist, and who
    the account happens to own elsewhere is not the question being asked.
    It is the same mistake the showcase endpoints made the day before:
    deriving an answer from the user when the request is about one of
    their several entities.

    Without `aid_param` the rule is account-level and keeps the owner
    clause, which is what `GET /api/gigs`'s other caller needs -- the
    venue's countersign modal looks one of its OWN gigs up through that
    endpoint, and a hand-booking venue must not lose it.
    """
    for a in (alias, venue_alias, uid_param, suffix):
        if not a or not str(a).replace("_", "").isalnum():
            raise ValueError(f"bad SQL identifier: {a!r}")
    if aid_param is not None and (
            not aid_param or not str(aid_param).replace("_", "").isalnum()):
        raise ValueError(f"bad SQL identifier: {aid_param!r}")
    from backend.services.booking_mode import not_venue_books_sql
    # The mode test comes from `booking_mode`, never typed out here: it
    # LOWER(TRIM())s the column, and a bare `= 'venue_books'` would read
    # a venue saved as 'Venue_Books' as artist-books -- publishing exactly
    # the calendar this function exists to hide.
    if aid_param is not None:
        # Per-ARTIST. No owner clause: see "Two modes" above.
        return (
            f"AND ({not_venue_books_sql(venue_alias)}\n"
            f"     OR (:{aid_param} IS NOT NULL AND (\n"
            f"           EXISTS (SELECT 1 FROM preferred_artists pa_{suffix}\n"
            f"                    WHERE pa_{suffix}.venue_id = {venue_alias}.id\n"
            f"                      AND pa_{suffix}.artist_id = :{aid_param}\n"
            f"                      AND pa_{suffix}.status = 'approved')\n"
            f"           OR {alias}.artist_id = :{aid_param}\n"
            f"           OR EXISTS (SELECT 1 FROM gig_slots gs_{suffix}\n"
            f"                       WHERE gs_{suffix}.gig_id = {alias}.id\n"
            f"                         AND gs_{suffix}.artist_id = :{aid_param})\n"
            f"           OR EXISTS (SELECT 1 FROM gig_waitlist gw_{suffix}\n"
            f"                       WHERE gw_{suffix}.gig_id = {alias}.id\n"
            f"                         AND gw_{suffix}.artist_id = :{aid_param}))))"
        )
    return (
        f"AND ({not_venue_books_sql(venue_alias)}\n"
        f"     OR (:{uid_param} IS NOT NULL AND (\n"
        f"           {venue_alias}.user_id = :{uid_param}\n"
        f"           OR EXISTS (SELECT 1 FROM entity_users eu_{suffix}\n"
        f"                       WHERE eu_{suffix}.entity_type = 'venue'\n"
        f"                         AND eu_{suffix}.entity_id = {venue_alias}.id\n"
        f"                         AND eu_{suffix}.user_id = :{uid_param})\n"
        f"           OR EXISTS (SELECT 1 FROM preferred_artists pa_{suffix}\n"
        f"                       JOIN artists a_{suffix}\n"
        f"                         ON a_{suffix}.id = pa_{suffix}.artist_id\n"
        f"                      WHERE pa_{suffix}.venue_id = {venue_alias}.id\n"
        f"                        AND pa_{suffix}.status = 'approved'\n"
        f"                        AND a_{suffix}.deleted_at IS NULL\n"
        f"                        AND (a_{suffix}.user_id = :{uid_param}\n"
        f"                             OR EXISTS (\n"
        f"                                  SELECT 1 FROM entity_users ea_{suffix}\n"
        f"                                   WHERE ea_{suffix}.entity_type = 'artist'\n"
        f"                                     AND ea_{suffix}.entity_id = a_{suffix}.id\n"
        f"                                     AND ea_{suffix}.user_id = :{uid_param})))\n"
        f"           OR EXISTS (SELECT 1 FROM artists mine_{suffix}\n"
        f"                      WHERE (mine_{suffix}.user_id = :{uid_param}\n"
        f"                             OR EXISTS (\n"
        f"                                  SELECT 1 FROM entity_users em_{suffix}\n"
        f"                                   WHERE em_{suffix}.entity_type = 'artist'\n"
        f"                                     AND em_{suffix}.entity_id = mine_{suffix}.id\n"
        f"                                     AND em_{suffix}.user_id = :{uid_param}))\n"
        f"                        AND ({alias}.artist_id = mine_{suffix}.id\n"
        f"                             OR EXISTS (SELECT 1 FROM gig_slots gs_{suffix}\n"
        f"                                         WHERE gs_{suffix}.gig_id = {alias}.id\n"
        f"                                           AND gs_{suffix}.artist_id = mine_{suffix}.id)\n"
        f"                             OR EXISTS (SELECT 1 FROM gig_waitlist gw_{suffix}\n"
        f"                                         WHERE gw_{suffix}.gig_id = {alias}.id\n"
        # Six closes, and counted rather than eyeballed: the first version
        # had five and SQLite answered `near "ORDER": syntax error`, which
        # names the next token and not the missing paren. The opens are
        # `AND (`, then `OR (` and the `AND (` inside it, then the three
        # this clause itself opened.
        f"                                           AND gw_{suffix}.artist_id = mine_{suffix}.id))))))"
    )
