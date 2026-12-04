"""How a venue fills its dates. One rule, one place.

2026-11-20, Phase 1 of venue-controlled booking. A venue meeting:
*"he is very hands on with filling dates, so auto-booking is a no go for
him ... all the artists simply click all of the days they are available
to play ... he can then go through manually and choose which bands he
wants to book for each night."*

Two modes on `venues.booking_mode`:

  ARTIST_BOOKS (default, every existing venue)
      Today's behavior. Artists book open slots directly, subject to the
      approval / preferred / frequency gates that already exist.

  VENUE_BOOKS
      Artists cannot book. They mark themselves AVAILABLE for a date and
      the venue picks who plays. Availability is a `gig_waitlist` row with
      `source = 'availability'`.

Why `source` and not a new table
--------------------------------
`gig_waitlist.source` is already the discriminator between the two
existing kinds of waiting -- `'hold'` (the venue's private offer
rotation) and `'cancellation'` (the post-cancel queue) -- and every
consumer filters on it. There are **50-odd** `source = 'hold'` filters
across six files and a matching set of
`(source IS NULL OR source = 'cancellation')` ones.

So a third value is inert in all of **those**, without touching one: the
auto-offer sender (`routes/waitlist.py`), the 24-hour rotation and the
expiry sweep (`services/gig_hold.py`) all skip an `'availability'` row by
construction. That is what delivers the owner's hardest requirement --
*"they shouldn't receive any confirmation until Aztec says this schedule
is final"* -- for free, rather than as a flag each sender has to
remember to check.

**But "inert in every consumer" was too strong, and the correction is
the part to carry forward.** This paragraph originally said it, and it
was wrong: a sender is only ever reached through a GATE that decides
whether to call it, and the gates did not filter `source`. An unfiltered
gate in front of a filtered sender is not inertness -- it is a loop.

`_has_active_waitlist` counted availability rows, so
`fire_cancelled_gig_blast` deferred to a waitlist that could offer
nobody, which declared itself exhausted, emailed the venue and called
the blast again: ~196 identical "Gig Unfilled" emails for ONE
cancellation, and the blast that would have filled the date never fired.
`email_dispatch`'s cancellation paragraph counted them too and told the
venue offers had gone out to acts nobody would contact. Both are fixed
and pinned by `tests/test_booking_mode.py`.

So when adding a `source` value, read the **gates and the counts**, not
just the senders: anything shaped `COUNT(*) FROM gig_waitlist WHERE
gig_id = ?` is a question about who can be offered, and it has to agree
with whoever does the offering.

It also delivers the other one. *"if a date gets cancelled from artist,
he can go in and see who else is on waitlist for that night and reach out
to them"*: the rows persist and the venue-facing cancellation email
already counts them, while the artist-facing auto-offer does not touch
them.

Which direction a mistake runs
------------------------------
`block_direct_booking` falls **OPEN** on a lookup failure, matching
`venue_suspension.block_if_suspended` and `gig_visibility.block_if_draft`.
The cost of being wrong that way is one direct booking slipping through
at a hand-booking venue, which the venue can cancel. Falling closed would
refuse every booking on the platform the moment a query failed, which is
an outage. Neither is good; one is recoverable.
"""
import logging

logger = logging.getLogger("gigsfill.booking_mode")

ARTIST_BOOKS = "artist_books"
VENUE_BOOKS = "venue_books"
MODES = (ARTIST_BOOKS, VENUE_BOOKS)

#: `gig_waitlist.source` for "this act is available that night". Kept here
#: rather than in `waitlist.py` because this module owns the mode that
#: produces it, and the value's whole purpose is being unknown to the
#: other consumers of that column.
SOURCE_AVAILABILITY = "availability"


def normalize(value) -> str:
    """Any stored or submitted value, mapped onto a known mode.

    Anything unrecognized reads as `ARTIST_BOOKS`. That is the
    conservative answer: an unknown string must not silently switch a
    venue into a mode where its artists can no longer book, which would
    look to everyone involved like the platform had broken.
    """
    v = str(value or "").strip().lower()
    return v if v in MODES else ARTIST_BOOKS


def mode_of(db, venue_id) -> str:
    """This venue's mode. `ARTIST_BOOKS` when it cannot be determined."""
    from sqlalchemy import text
    if not venue_id:
        return ARTIST_BOOKS
    try:
        row = db.execute(
            text("SELECT booking_mode FROM venues WHERE id = :vid"),
            {"vid": venue_id}
        ).mappings().first()
    except Exception as e:
        # Raw DBAPI connection (the scheduler) or a missing column on an
        # un-migrated database.
        try:
            row = db.execute(
                "SELECT booking_mode FROM venues WHERE id = ?", (venue_id,)
            ).fetchone()
            return normalize(row[0] if row else None)
        except Exception:
            logger.warning(f"booking_mode lookup failed for venue {venue_id}: {e}")
            return ARTIST_BOOKS
    if not row:
        return ARTIST_BOOKS
    return normalize(row["booking_mode"])


def venue_books(db, venue_id) -> bool:
    """True when this venue fills its own dates by hand."""
    return mode_of(db, venue_id) == VENUE_BOOKS


def frequency_waived(db, venue_id) -> bool:
    """Does this venue's artist-frequency limit gate a booking at all?

    2026-12-02, the owner, after an act signed a contract and was then
    refused: *"This venue requires more than 90 days between
    performances. You have a gig before this one on Dec 05, 2026 ...
    Not sure why this error happens at all ... in this particular case,
    the venue curates own calendar so frequency limits don't apply"*.

    THE LIMIT PROTECTS AGAINST A BOOKING THE VENUE DID NOT MAKE. It
    stops an artist self-booking the same room every week, which is
    why every gate that enforces it already waives it for a BLAST
    token -- a booking the venue invited is a booking the venue chose.
    At a `venue_books` venue the venue chooses every single one: the
    act cannot self-book at all (`block_direct_booking` 409s all three
    doors), the automatic blasts and the digest are gated off, and the
    only way onto the calendar is an offer the venue picked and sent.
    So the rule has nothing left to protect against, and the night it
    refused was one the venue had hand-picked this act for and pressed
    Send on.

    Scoped to the MODE, not to a venue id, because that is the reason:
    the owner's *"curates own calendar"* is what `venue_books` means.
    A venue that switches back to `artist_books` gets its limit back
    with no further change.

    Deliberately NOT a waiver for a hold offer at an `artist_books`
    venue. Those come from the cancellation ROTATION, which is
    automatic -- the venue set 90 days and nobody overrode it for that
    night -- so the limit is still doing its job there. If the owner
    wants a hand-picked offer to waive it everywhere, that is
    `gig_waitlist.finalized_at` and a separate decision.
    """
    try:
        return venue_books(db, venue_id)
    except Exception as e:
        # Fall CLOSED: an unreadable mode must not quietly disable a
        # venue's booking rule. The sibling gates fall open on a lookup
        # error because they BLOCK; this one waives, so the safe
        # direction is the opposite one.
        logger.warning(f"frequency_waived lookup failed for venue {venue_id}: {e}")
        return False


def venue_books_for_gig(db, gig_id) -> bool:
    """Same question, from a gig id."""
    from sqlalchemy import text
    if not gig_id:
        return False
    try:
        row = db.execute(
            text("SELECT venue_id FROM gigs WHERE id = :gid"), {"gid": gig_id}
        ).mappings().first()
    except Exception as e:
        logger.warning(f"venue lookup failed for gig {gig_id}: {e}")
        return False
    if not row:
        return False
    return venue_books(db, row["venue_id"])


def booking_vars(db, venue_id) -> dict:
    """Template variables describing how this venue fills its dates.

    2026-11-20, the owner: *"emails sent when artist asking for preferred
    status from venue. they say you can 'auto-book' gigs, etc...do we need
    new templates for when the venue chooses in their preferences the
    option 'I book my own line-up'...Because, this does not allow the
    artist to auto-book, we use the 'waitlist' feature and the venue user
    picks the final gigs."*

    Four preferred-status emails promised the artist they could "auto-book
    gigs at this venue", which at a VENUE_BOOKS venue is simply false --
    `block_direct_booking` refuses them and tells them to mark themselves
    available instead. So the first thing a hand-booking venue's best
    artists were told about the relationship was wrong about the one thing
    that matters.

    **Conditional wording, not new templates.** The renderer already
    supports `{{#var}}...{{/var}}` sections, so one template carries both
    sentences and the admin UI still shows the whole body -- which is the
    owner's standing rule (*"all communications to users should be in
    email templates so I can always see what is going out"*). A second
    template per email would double what has to stay in step, and that
    dropdown has already drifted once.

    Two variables rather than one, because the renderer has no inverse
    section (`{{^var}}`): `artist_books` is the complement of
    `venue_books`, so each sentence sits in its own `{{#...}}` block.

    Values are `"1"` / `""` because the section test is truthiness on the
    substituted string, and `"0"` is a non-empty string.
    """
    try:
        vb = venue_books(db, venue_id)
    except Exception as e:        # pragma: no cover - defensive
        # Fall back to ARTIST_BOOKS wording, matching `normalize`: it is
        # what every existing venue is, so an unreadable mode must not
        # start telling artists they cannot book.
        logger.warning(f"booking_vars lookup failed for venue {venue_id}: {e}")
        vb = False
    return {"venue_books": "1" if vb else "",
            "artist_books": "" if vb else "1"}


def hold_invited(db, gig_id, hold_token, artist_id=None) -> bool:
    """True when this token is a real, live hold offer on this gig.

    The venue chose this act, so the booking that follows is the
    VENUE's, not a direct booking -- which is why it has to be exempt
    from `block_direct_booking`. Verified rather than trusted: a token
    that does not match an undeclined `source='hold'` row on this gig
    exempts nothing, or the parameter would just be a bypass.

    `artist_id` narrows it to "the venue invited THIS act", which is what
    a caller asking about authorization needs -- `_run_prebooking_checks`
    uses it that way. Optional because `block_direct_booking` asks the
    weaker question ("is this gig's booking the venue's own doing?") on
    behalf of three doors, only one of which knows the artist at the time
    it calls. One definition either way: a second copy of this SELECT is
    how the ban check ended up in nine places (CLAUDE.md).
    """
    from sqlalchemy import text
    if not hold_token:
        return False
    try:
        row = db.execute(
            text("""SELECT 1 FROM gig_waitlist
                    WHERE gig_id = :gid
                      AND offer_token = :tok
                      AND source = 'hold'
                      AND (offer_declined = 0 OR offer_declined IS NULL)
                      AND (:aid IS NULL OR artist_id = :aid)
                    LIMIT 1"""),
            {"gid": gig_id, "tok": str(hold_token),
             "aid": int(artist_id) if artist_id else None}
        ).first()
    except Exception as e:
        # Falls CLOSED here, unlike the gate itself: this function only
        # ever widens what is allowed, so being unable to answer must
        # not hand out an exemption.
        logger.warning(f"hold_invited lookup failed gig={gig_id}: {e}")
        return False
    return bool(row)


def roster_member(db, venue_id, artist_id) -> bool:
    """Is this act on the venue's APPROVED preferred list?

    One definition, here rather than a 39th copy of the SELECT, because
    this one is a GATE -- and a local copy of a gate is correct exactly
    until the real one is tightened (CLAUDE.md, with `flyers.py` as the
    standing example).

    Deliberately NARROWER than `gig_visibility.roster_only_sql` was,
    which also admitted anyone already engaged with the night. That was
    right for SEEING a date -- an act that answered before losing its
    approval must not watch the date vanish -- and wrong for ADDING one:
    an existing row is not a licence to put yourself on the venue's
    calendar for a night you were never invited to. That rule is gone
    (2026-12-03, both feeds; the tombstone in `gig_visibility.py` says
    why), so seeing a date is no longer gated at all and this is the only
    place the distinction still lives.
    """
    from sqlalchemy import text
    if not venue_id or not artist_id:
        return False
    row = db.execute(
        text("""SELECT 1 FROM preferred_artists
                 WHERE venue_id = :vid AND artist_id = :aid
                   AND status = 'approved' LIMIT 1"""),
        {"vid": int(venue_id), "aid": int(artist_id)}
    ).first()
    return row is not None


def roster_block_reason(db, venue_id, artist_id,
                        action="mark yourself available"):
    """The sentence this venue would refuse that act with, or None.

    Split out of `block_if_not_roster` on 2026-12-03, when a SCREEN
    needed the same answer. Until then the gate was the only thing that
    knew: `roster_only_sql` hid a hand-booking venue's dates from
    everyone but its roster, so the only act who could see the "I'm
    Available" button was an act the door would accept, and the modal
    had no reason to ask. (That helper has since been deleted outright --
    the artist calendar first, the public city feed the same day.)

    Removing that hiding -- the nearby non-roster act now sees the
    calendar and is told how to get on it -- makes this a question the
    footer has to ask before it draws a control. A refusal the UI
    contradicts reads as a dead button, and the gig modal's own
    `venue_books` banners were promising *"You can still tell them
    you're available"* over a door that has answered 403 since
    2026-11-23. One copy of the sentence, so they cannot drift.

    Falls OPEN (returns None) exactly as the gate does, and for the same
    reason: see below.
    """
    try:
        if not venue_books(db, venue_id):
            return None
        if roster_member(db, venue_id, artist_id):
            return None
    except Exception as e:
        logger.warning(
            f"roster_block_reason fell open venue={venue_id} "
            f"artist={artist_id}: {e}")
        return None
    return ("This venue picks its line-up from its own list of artists, so "
            f"you need to be one of theirs before you can {action} for "
            "their dates. Ask them to add you as a preferred artist.")


def block_if_not_roster(db, venue_id, artist_id,
                        action="mark yourself available"):
    """Refuse an act that is not on a hand-booking venue's own roster.

    2026-11-23, the owner: *"artists have to be preferred to add their
    availability for venue calendar too."*

    `roster_only_sql` used to hide a `venue_books` venue's dates from a
    stranger, so no button offered this -- but a direct POST or a page
    left open from before an approval was revoked would have put a
    non-roster act on the venue's own picking list, and `pick` does not
    check approval either. Exactly the shape of the ban gap closed at
    this same door on 2026-11-21.

    That helper was deleted on 2026-12-03, so this is no longer a
    belt-and-braces gate: it is the only thing standing between a nearby
    stranger and a hand-booking venue's picking list, and the act CAN now
    see the date. Which is why the sentence lives in
    `roster_block_reason` and the screen reads it -- the gate refusing
    something no control offers is harmless; a gate refusing something a
    control DOES offer is a dead button.

    Falls **OPEN** on a lookup failure, and the direction is the
    important part: refusing wrongly loses an answer the venue is
    waiting for and leaves it staring at a calendar nobody could fill --
    the failure `gig_visibility`'s docstring calls the dangerous one.
    One unexpected name on a picking list is recoverable; the venue can
    ignore it or ban them.
    """
    from fastapi import HTTPException
    reason = roster_block_reason(db, venue_id, artist_id, action=action)
    if reason:
        raise HTTPException(403, reason)


def block_direct_booking(db, gig_id, hold_token=None):
    """Refuse an artist's attempt to book a hand-booked venue's gig.

    `hold_token`, when it checks out, means the venue INVITED this act --
    so the gate stands aside. Without that, 2026-11-20: at a
    hand-booking venue that also requires a contract, the hold flow is
    the only way the venue can book anyone, and it runs through
    `book_with_contract` -- where this gate fired first and told the act
    the venue had hand-picked, *after they had signed*, to "mark yourself
    available for this date". The venue's own pick, refused by the gate
    meant to protect its right to pick.
    
    The exemption lives here rather than at the call site because this
    gate is on all three doors and the next one added should inherit it.

    409 rather than 403: nothing is wrong with who they are or what they
    asked for, it is the state of this venue that makes the request
    inapplicable. The message has to say what to do instead, or an artist
    who wanted the date is simply turned away with no route forward.

    Call this from every door into booking. CLAUDE.md names three --
    `book_gig`, `book_slot` and `book_with_contract` -- and records that
    the third is the one this kind of gate has historically missed,
    because it does not carry `block_gig_if_suspended` the way the other
    two do. Hence one shared function rather than three copies.

    Falls OPEN on failure; see the module docstring for why.
    """
    from fastapi import HTTPException
    if hold_invited(db, gig_id, hold_token):
        return
    try:
        blocked = venue_books_for_gig(db, gig_id)
    except Exception as e:
        logger.warning(f"block_direct_booking fell open for gig {gig_id}: {e}")
        return
    if blocked:
        raise HTTPException(
            409,
            "This venue books its own line-up rather than taking bookings "
            "directly. Mark yourself available for this date and the venue "
            "will be in touch if they pick you."
        )


def venue_books_sql(alias: str = "v") -> str:
    """`1` / `0` for the venue joined as `alias`, as a SQL expression.

    For the payloads a page branches on, and for the sweeps that must
    skip these venues wholesale. `mode_of` is a second query per venue,
    which a list endpoint or an hourly sweep over every venue cannot
    afford -- but the RULE has to stay in one place, so the expression
    is built here and not typed into each query.

    It is `normalize` in SQL, and only agrees with it because of the
    `LOWER(TRIM(...))`: a venue saved as `'Venue_Books'` is VENUE_BOOKS
    to Python and would be `artist_books` to a bare `=` comparison --
    which is the direction that hurts, since it would blast a
    hand-booking venue's artists after the UI had stopped offering to.
    """
    a = str(alias or "v").strip() or "v"
    return ("CASE WHEN LOWER(TRIM(COALESCE({a}.booking_mode, ''))) = '{m}' "
            "THEN 1 ELSE 0 END").format(a=a, m=VENUE_BOOKS)


def not_venue_books_sql(alias: str = "v") -> str:
    """The predicate form: true for every venue that is NOT hand-booked.

    A sweep that mails artists "come book this gig" has no business at a
    hand-booking venue -- 2026-11-21, the owner: *"Since this venue is
    using the different process, these blasts should not be sent out."*
    Written as its own function rather than `NOT (venue_books_sql())` so
    the sweeps read as what they are and so one grep finds every gated
    one.
    """
    a = str(alias or "v").strip() or "v"
    return "LOWER(TRIM(COALESCE({a}.booking_mode, ''))) != '{m}'".format(
        a=a, m=VENUE_BOOKS)
