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


def _live_roster_branch(venue_alias: str, suffix: str,
                        aid_param: str = None,
                        uid_param: str = None) -> str:
    """"...and this artist is one of the venue's own" -- one definition.

    2026-11-23, the owner answering what a hidden venue may still do:
    *"1 yes"* to hidden meaning *invisible to strangers, visible to my
    own artists*.

    The reason it is needed at all is measurable: a hidden `venue_books`
    venue showed 0 of its dates to its approved preferred roster while
    hidden and 3 while live. That venue fills its calendar by asking
    those artists which nights they can play, so "build your page,
    create gigs, get your calendar set, THEN go live" was impossible for
    the one mode that needs artists before it opens -- the venue would
    have had to go live, collect availability, and only then curate,
    which is the order the switch exists to avoid.

    **Scoped to hand-booking venues on purpose.** At an `artist_books`
    venue an open date is an advertisement and the only thing an artist
    does with it is BOOK it -- which a hidden venue now refuses
    (`block_booking_if_venue_hidden`, the owner's *"2 no shouldnt
    happen"*). Showing a roster artist a date whose only button is
    refused is worse than not showing it: it reads as a broken platform
    rather than a venue that is not open yet. At a `venue_books` venue
    nobody books anything, so there is no contradiction -- the artist
    marks availability and the venue picks.

    The mode test comes from `booking_mode`, never typed out here, for
    the reason `roster_only_sql` gives: a bare `= 'venue_books'` reads a
    venue saved as `'Venue_Books'` as artist-books.

    Two shapes, matching the two modes of `venue_live_sql`:

      * `aid_param` -- *is THIS artist on the roster*, the artist-facing
        form, no hop through `artists` because the parameter is the
        artist id;
      * `uid_param` -- *is any of this USER's artists on the roster*.
        Still not an owner hatch: roster membership is a real
        relationship the venue granted, unlike "you happen to own the
        place", which is the clause that made the same bug ship three
        times (see this module's `roster_only_sql`).
    """
    from backend.services.booking_mode import venue_books_sql
    vb = venue_books_sql(venue_alias)
    if aid_param is not None:
        return (
            f"({vb} = 1\n"
            f"            AND EXISTS (SELECT 1 FROM preferred_artists par_{suffix}\n"
            f"                         WHERE par_{suffix}.venue_id = {venue_alias}.id\n"
            f"                           AND par_{suffix}.artist_id = :{aid_param}\n"
            f"                           AND par_{suffix}.status = 'approved'))"
        )
    return (
        f"({vb} = 1\n"
        f"            AND EXISTS (SELECT 1 FROM preferred_artists par_{suffix}\n"
        f"                         JOIN artists mya_{suffix}\n"
        f"                           ON mya_{suffix}.id = par_{suffix}.artist_id\n"
        f"                        WHERE par_{suffix}.venue_id = {venue_alias}.id\n"
        f"                          AND par_{suffix}.status = 'approved'\n"
        f"                          AND mya_{suffix}.deleted_at IS NULL\n"
        f"                          AND (mya_{suffix}.user_id = :{uid_param}\n"
        f"                               OR EXISTS (\n"
        f"                                    SELECT 1 FROM entity_users ep_{suffix}\n"
        f"                                     WHERE ep_{suffix}.entity_type = 'artist'\n"
        f"                                       AND ep_{suffix}.entity_id = mya_{suffix}.id\n"
        f"                                       AND ep_{suffix}.user_id = :{uid_param}))))"
    )


def venue_live_or_roster_sql(venue_alias: str = "venues",
                             uid_param: str = "uid",
                             suffix: str = "lvl") -> str:
    """Live, or hand-booking-and-mine: for the artist-facing venue LIST.

    `venue_live_sql`'s account-level form keeps the venue-owner escape
    hatch, which `GET /api/venues/public` deliberately drops -- the
    owner's account holds both an artist and the venue they had just
    hidden, so "you own the place" put it straight back on an
    artist-facing list (reported twice on 2026-11-23). This is that
    endpoint's rule: the live test, plus the roster branch, and no
    ownership clause at all.

    Separate function rather than an argument, so the endpoint that must
    not have the hatch cannot acquire one by someone tidying a default.
    """
    for a in (venue_alias, uid_param, suffix):
        if not a or not str(a).replace("_", "").isalnum():
            raise ValueError(f"bad SQL identifier: {a!r}")
    return (
        f"AND (COALESCE({venue_alias}.is_live, 1) = 1\n"
        f"     OR (:{uid_param} IS NOT NULL AND\n"
        f"           " + _live_roster_branch(venue_alias, suffix,
                                             uid_param=uid_param) + "))"
    )


def venue_live_sql(venue_alias: str = "v", uid_param: str = "uid",
                   suffix: str = "lv", alias: str = None,
                   aid_param: str = None) -> str:
    """A venue that has not switched itself live is nobody else's to see.

    2026-11-23, the owner: *"Master show/hide preference so when new venue
    is getting setup, they dont appear anywhere on gigsfill. so they can
    build their page, create gigs, get their calendar set, then when
    comfortable, the click this setting to Active and their venue goes
    live on the site."* And: *"i want venue to have complete control to
    fully setup their account and calendar, then the switch this setting
    and they are live to the world."*

    Visible to, in order:

      * every venue that IS live -- the normal case, and first so the
        common path is also the cheap one;
      * its own people (`venues.user_id` + `entity_users`), the same
        ownership test `check_venue_access` uses, so "complete control to
        fully setup" means the venue sees its own page, its own calendar
        and its own gigs exactly as it will look when it goes live.

      * an artist who is already BOOKED on the night. 2026-11-23, the
        owner: *"confirm what happens if venue has booked gigs but then
        hides their site ... maybe booked gigs still show and a pop comes
        up alerting venue user, your site is hidden but the following
        gigs still show up since the booked artists are booked and
        planning on playing these nights."*

        Right, and the first draft of this function got it wrong by
        hiding everything: a venue that books three acts and then flips
        the switch would have taken three gigs off three artists'
        calendars -- nights they hold a signed contract for and are
        planning around. A venue may stop advertising; it cannot
        un-tell somebody they are playing. `pending_contract`,
        `awaiting_venue_contract` and `pending_venue_approval` count the
        same way: each is a booking in flight, with the artist waiting
        on it.

    NOT an approved preferred artist merely on the roster, and not
    somebody holding an availability row -- unlike `roster_only_sql`,
    which admits both. That difference is the point: a hand-booking
    venue's dates are hidden from STRANGERS while the venue is open for
    business, while a venue still setting itself up is not open to
    anybody it has not already committed to.

    `alias` is the gig table, needed only for that clause; pass it when
    the query has gigs in scope. Without it the rule is venue-level --
    correct for a venue LIST, where there is no night to be booked on.

    Two modes, and the difference is the whole point
    ------------------------------------------------
    Pass `aid_param` and the question becomes *"may THIS ARTIST see
    it"*: the booked test is scoped to that one artist, and **the
    venue-owner escape hatch is dropped**.

    That is not a detail. 2026-11-23, the owner, twice: *"fridays past
    still sees wolfe canyon."* Their account holds Fridays Past (an
    artist) AND Wolfe Canyon (the venue they had just hidden), so the
    account-level rule answered "yes, you own the place" and left six
    open, unbooked Wolfe Canyon dates on the artist calendar. On an
    artist's calendar the viewer is acting AS an artist, the venue is not
    theirs in that capacity, and who the account happens to own elsewhere
    is not the question being asked.

    `roster_only_sql` carries this same pair for the same reason, from
    the day before, about the same account and the same artist. Two
    functions, one lesson: an artist-facing surface must not read an
    account-level answer.

    Without `aid_param` the rule is account-level and keeps the owner
    clause, which is what the venue's own lookups through these shared
    endpoints need -- the countersign modal fetches one of its OWN gigs
    through `GET /api/gigs`, and a hidden venue must not lose it.

    `COALESCE(..., 1)` is load-bearing twice over: the column is added by
    `_add_columns` with `DEFAULT 1` so existing venues stay live, and a
    row written before the column existed reads NULL, which must also
    mean live. A venue hidden by accident is worse than one shown by
    accident -- it cannot be found, cannot be booked, and nothing tells
    anybody why -- so every uncertain case here resolves to visible.

    **This is NOT `is_test`.** That flag means "not a real venue" and
    carries three more behaviors (mail redirected to the platform admin,
    no payment method possible, out of analytics). Both flags hide, and
    callers that want "hidden either way" apply this clause beside the
    `is_test` one rather than conflating them.

    Anonymous callers get the first clause only, which is the right
    answer for the public city calendar: with `:uid` NULL a venue that
    has not gone live simply is not public.

    `suffix` keeps the correlated alias unique, because a caller may
    already have `eu`/`eu2` in scope.
    """
    for a in (venue_alias, uid_param, suffix):
        if not a or not str(a).replace("_", "").isalnum():
            raise ValueError(f"bad SQL identifier: {a!r}")
    for a in (alias, aid_param):
        if a is not None and (
                not a or not str(a).replace("_", "").isalnum()):
            raise ValueError(f"bad SQL identifier: {a!r}")
    from backend.services.member_availability import COMMITTED_SLOT_STATUSES

    if aid_param is not None:
        # Per-ARTIST. No owner clause: see "Two modes" above. The booked
        # test needs no hop through `artists`, because the parameter IS
        # the artist id.
        _roster = _live_roster_branch(venue_alias, suffix,
                                      aid_param=aid_param)
        if alias is None:
            return (
                f"AND (COALESCE({venue_alias}.is_live, 1) = 1\n"
                f"     OR (:{aid_param} IS NOT NULL AND\n"
                f"           " + _roster + "))"
            )
        return (
            f"AND (COALESCE({venue_alias}.is_live, 1) = 1\n"
            f"     OR (:{aid_param} IS NOT NULL AND (\n"
            f"           {alias}.artist_id = :{aid_param}\n"
            f"           OR EXISTS (SELECT 1 FROM gig_slots gba_{suffix}\n"
            f"                       WHERE gba_{suffix}.gig_id = {alias}.id\n"
            f"                         AND gba_{suffix}.artist_id = :{aid_param}\n"
            f"                         AND gba_{suffix}.status IN "
            f"{COMMITTED_SLOT_STATUSES})\n"
            f"           OR " + _roster + ")))"
        )
    booked = ""
    if alias is not None:
        # Both shapes, because single-slot gigs carry the artist on the
        # GIG and multi-slot ones carry it per slot (CLAUDE.md). Checking
        # only one would drop half the bookings this clause exists to
        # protect.
        booked = (
            f"           OR EXISTS (SELECT 1 FROM artists ab_{suffix}\n"
            f"                       WHERE (ab_{suffix}.user_id = :{uid_param}\n"
            f"                              OR EXISTS (\n"
            f"                                   SELECT 1 FROM entity_users eb_{suffix}\n"
            f"                                    WHERE eb_{suffix}.entity_type = 'artist'\n"
            f"                                      AND eb_{suffix}.entity_id = ab_{suffix}.id\n"
            f"                                      AND eb_{suffix}.user_id = :{uid_param}))\n"
            f"                         AND (ab_{suffix}.id = {alias}.artist_id\n"
            f"                              OR EXISTS (\n"
            f"                                   SELECT 1 FROM gig_slots gb_{suffix}\n"
            f"                                    WHERE gb_{suffix}.gig_id = {alias}.id\n"
            f"                                      AND gb_{suffix}.artist_id = ab_{suffix}.id\n"
            f"                                      AND gb_{suffix}.status IN "
            f"{COMMITTED_SLOT_STATUSES})))\n"
        )
    return (
        f"AND (COALESCE({venue_alias}.is_live, 1) = 1\n"
        f"     OR (:{uid_param} IS NOT NULL AND (\n"
        f"           {venue_alias}.user_id = :{uid_param}\n"
        f"           OR EXISTS (SELECT 1 FROM entity_users eu_{suffix}\n"
        f"                       WHERE eu_{suffix}.entity_type = 'venue'\n"
        f"                         AND eu_{suffix}.entity_id = {venue_alias}.id\n"
        f"                         AND eu_{suffix}.user_id = :{uid_param})\n"
        + booked +
        f"           OR " + _live_roster_branch(venue_alias, suffix,
                                                uid_param=uid_param) + "\n"
        f"           )))"
    )


def venue_live_only_sql(venue_alias: str = "v") -> str:
    """`venue_live_sql` with no viewer: for the sweeps.

    A scheduler run has no logged-in user, so there is no owner clause to
    apply and no `:uid` to bind -- and binding one would break the raw
    DBAPI connections the sweeps use. What is left is the rule itself.

    2026-11-23. The venue-facing copy for this switch promises *"no
    email, blast or digest goes out about you"*, and that promise lives
    here: `process_open_gig_notifications` (which is also the only thing
    that enqueues the daily digest), `process_radius_blast`, and the two
    digest queries. Without it a venue could set itself hidden and still
    have GigsFill advertising its dates to every artist in range.
    """
    if not venue_alias or not str(venue_alias).replace("_", "").isalnum():
        raise ValueError(f"bad SQL identifier: {venue_alias!r}")
    return f"AND COALESCE({venue_alias}.is_live, 1) = 1"


def venue_is_live(db, venue_id) -> bool:
    """The Python side of `venue_live_sql`, for the per-venue endpoints.

    Falls OPEN (True) on anything it cannot answer, for the reason that
    function's docstring gives: a venue wrongly hidden is unfindable with
    no explanation, while one wrongly shown is a half-built page its
    owner can hide again.
    """
    from sqlalchemy import text
    if not venue_id:
        return True
    try:
        row = db.execute(
            text("SELECT COALESCE(is_live, 1) FROM venues WHERE id = :vid"),
            {"vid": int(venue_id)}).first()
    except Exception as e:
        logger.warning(f"venue_is_live lookup failed for {venue_id}: {e}")
        return True
    if not row:
        return True
    return bool(int(row[0] or 0))


def block_gig_if_venue_hidden(db, gig_id, user_id=None):
    """`block_if_venue_hidden` for an endpoint that only knows a gig id.

    Shaped like `block_if_draft(db, gig_id)` so the anonymous per-gig
    endpoints can carry both with one line each. 2026-11-23: found
    auditing the switch after the owner reported a hidden venue twice --
    the LISTS were gated and the per-gig public endpoints were not, so a
    direct gig id still returned a hidden venue's slot breakdown and its
    flyer. `get_public_flyer`'s own comment had already made the
    argument: *"A flyer for an unannounced date is the date,
    announced."*
    """
    from sqlalchemy import text
    try:
        vid = db.execute(text("SELECT venue_id FROM gigs WHERE id = :g"),
                         {"g": gig_id}).scalar()
    except Exception as e:
        logger.warning(f"block_gig_if_venue_hidden fell open for gig "
                       f"{gig_id}: {e}")
        return
    if vid:
        block_if_venue_hidden(db, vid, user_id=user_id)


def block_booking_if_venue_hidden(db, gig_id, hold_token=None,
                                  artist_id=None):
    """No artist may book a night at a venue that has not gone live.

    2026-11-23, the owner, asked whether booking at a hidden venue
    should be possible: *"2 no shouldnt happen."*

    It could. The lists stopped showing a hidden venue's dates and the
    per-gig public endpoints stopped serving them, but the three doors
    into booking never looked at `is_live` -- so a page left open from
    before the venue hid itself, a bookmarked gig link, or a direct POST
    still produced a real booking, with a contract and a charge behind
    it, at a venue that believes it is invisible.

    **The hold exemption is the whole reason this is a shared function
    and not three copies of an `if`.** A hidden venue still books its
    own line-up: it is the only thing it CAN do while hidden, and at a
    hand-booking venue that also requires a contract the pick runs
    through `book_with_contract`. Gate that without the exemption and a
    hidden venue cannot finalize the picks it hid itself to make -- the
    same failure `block_direct_booking` shipped on 2026-11-20, where the
    act the venue had chosen was refused *after signing* and told to
    mark itself available. `hold_invited` is the verification, the same
    one that gate uses; a token that does not match a live offer on this
    gig exempts nothing.

    `/hold/accept/{token}` deliberately does NOT carry this gate: there
    the token IS the request, so there is nothing left to authorize.

    **404, not 403 or 409**, matching `block_if_draft`. To anybody who
    is not the venue, a gig at a venue that has not gone live does not
    exist -- and a distinct status would confirm that a hidden venue is
    there to be found by walking ids. The one caller who legitimately
    sees such a gig is an approved preferred artist at a hand-booking
    venue (`_live_roster_branch`), and they reach `block_direct_booking`
    first, which refuses them in that venue's own terms and tells them
    to mark themselves available instead. So order matters at the call
    sites: this gate goes AFTER that one.

    Falls OPEN on a lookup failure, like every other gate in this
    module: a venue that cannot be read must not become an outage on
    the booking path.
    """
    from fastapi import HTTPException
    from sqlalchemy import text
    try:
        from backend.services.booking_mode import hold_invited
        if hold_invited(db, gig_id, hold_token, artist_id=artist_id):
            return
    except Exception as e:
        # `hold_invited` already falls closed internally; this catches an
        # import or signature problem, and it must not refuse a booking.
        logger.warning(f"block_booking_if_venue_hidden could not check the "
                       f"hold for gig {gig_id}: {e}")
    try:
        vid = db.execute(text("SELECT venue_id FROM gigs WHERE id = :g"),
                         {"g": gig_id}).scalar()
        if not vid or venue_is_live(db, vid):
            return
    except Exception as e:
        logger.warning(f"block_booking_if_venue_hidden fell open for gig "
                       f"{gig_id}: {e}")
        return
    raise HTTPException(404, "Gig not found")


def block_if_venue_hidden(db, venue_id, user_id=None,
                          audience: str = "artist"):
    """404 a hidden venue's page for everyone but its own people.

    404 rather than 403, matching `block_if_draft`: a venue that has not
    gone live should not be confirmable as existing by a stranger poking
    at ids, and "not found" is the honest answer to "is there a venue
    here" when there is not one yet, publicly.
    """
    from fastapi import HTTPException
    from sqlalchemy import text
    try:
        if venue_is_live(db, venue_id):
            return
        if user_id:
            owns = db.execute(
                text("""SELECT 1 FROM venues v
                         WHERE v.id = :vid AND (
                               v.user_id = :uid
                               OR EXISTS (SELECT 1 FROM entity_users eu
                                           WHERE eu.entity_type = 'venue'
                                             AND eu.entity_id = v.id
                                             AND eu.user_id = :uid))
                         LIMIT 1"""),
                {"vid": int(venue_id), "uid": int(user_id)}).first()
            if owns:
                return
            # ...and the venue's own roster, at a hand-booking venue.
            # 2026-11-23, the owner's *"1 yes"*: hidden means invisible
            # to strangers, not to the artists this venue picks from.
            # Without this the dates show on the roster artist's
            # calendar (`venue_live_sql`) and the Venue Gig Details
            # modal behind them 404s -- `GET /api/venues/{id}/public`
            # is what that modal reads. Same rule as the SQL branch,
            # reached through whichever of this user's artists holds
            # the row; see `_live_roster_branch` for why this is not an
            # ownership hatch.
            on_roster = db.execute(
                text("""SELECT 1 FROM venues v
                         WHERE v.id = :vid
                           AND LOWER(TRIM(COALESCE(v.booking_mode, '')))
                               = 'venue_books'
                           AND EXISTS (
                                 SELECT 1 FROM preferred_artists pa
                                   JOIN artists a ON a.id = pa.artist_id
                                  WHERE pa.venue_id = v.id
                                    AND pa.status = 'approved'
                                    AND a.deleted_at IS NULL
                                    AND (a.user_id = :uid
                                         OR EXISTS (
                                              SELECT 1 FROM entity_users eu
                                               WHERE eu.entity_type = 'artist'
                                                 AND eu.entity_id = a.id
                                                 AND eu.user_id = :uid)))
                         LIMIT 1"""),
                {"vid": int(venue_id), "uid": int(user_id)}).first()
            if on_roster:
                return
    except HTTPException:
        raise
    except Exception as e:
        # Falls OPEN, like the gate above and for the same reason.
        logger.warning(f"block_if_venue_hidden fell open for {venue_id}: {e}")
        return
    raise HTTPException(404, "Venue not found")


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
