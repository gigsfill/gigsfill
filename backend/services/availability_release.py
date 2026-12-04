"""An act books one room; where does that leave the other rooms?

2026-12-04, the owner: *"if there are multiple venues getting
availability, if the artist clicks that they are available for multiple
venues, asking as soon as a venue offers them a spot and they book it and
accept it. We should automatically mark their availability as unavailable
for the other venues."*

Saying yes to three venues for one Friday is the FEATURE, not a mistake
-- it is how a hand-booking venue gets a choice at all. What was missing
is the other end: once one of them books the act, any venue whose night
the act can no longer play is planning around a name that cannot come,
and it finds out at `finalize`, when the offer bounces.

TIMES, NOT DATES, and this is the whole of the design
    The first version released every availability row at every other
    venue on the same DATE. The owner stopped it: *"technically, an
    artist could play two rooms in a day if the set times are far enough
    apart. some bands I know play a 1:48 PM gig and then they play again
    from 7 to 9 PM around town. So that shouldn't be an issue."*

    He is right, and the error ran in the expensive direction: a
    date-wide release DESTROYS an answer the act really gave, and the act
    has no way to know it happened. So a row is released only when the
    act genuinely cannot be in both places -- when the booked set
    OVERLAPS the other night.

    CONSERVATIVE WHERE IT IS UNSURE. A multi-slot night is released only
    if EVERY open slot on it overlaps the booked set: if even one does
    not, the act could still play that one and the venue's night is still
    live for them. Where a gig carries no usable times at all, nothing is
    released -- an unknown is not a conflict.

NOBODY IS TOLD, which is also the owner's call
    *"I don't think we should notify venues that the artist has another
    gig or is booked at another venue. That's for the artist to figure
    out."* So no venue notification, not even to a venue that had PICKED
    the act -- which is a real cost, and worth naming rather than
    hiding: that venue's pick disappears from its board with no
    explanation, and `finalize` is where it learns. `withdraw_availability`
    notifies in exactly that case for exactly that reason. This is a
    deliberate difference, not an oversight; reversing it is one call to
    `notify_venue_team` here.

    The ACT is told, when it is holding a live OFFER that now clashes --
    see `warn_artist_of_clashes`. That is not a venue being informed of
    the act's business; it is the act being handed the thing it has to
    decide, which is the same instruction read the other way round.

WHERE THIS IS CALLED FROM, and why it is one place
    `notification_service.notify_gig_booked`. All five booking doors
    reach it -- `book_gig`, `book_slot`, `book_with_contract`, the
    hold-offer token accept and the series accept -- so this is one hook
    rather than five. A data change in a dispatch function is not where
    it belongs on principle; the alternative was five call sites, and
    CLAUDE.md carries three separate entries about a sweep that covered
    four of five places.

NEVER RAISES. The booking is committed by the time this runs. Losing a
release costs a venue a stale plan; raising would surface as a failure on
a night that is in fact booked.
"""
import logging

from sqlalchemy import text

logger = logging.getLogger("gigsfill.availability_release")


def _mins(hhmm):
    """"19:30" -> 1170. None for anything unparseable."""
    s = str(hhmm or "").strip()
    if not s:
        return None
    parts = s.split(":")
    try:
        h = int(parts[0])
        m = int(parts[1]) if len(parts) > 1 else 0
    except (TypeError, ValueError):
        return None
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return None
    return h * 60 + m


def _window(start, end):
    """(start, end) in minutes, with an overnight end pushed past midnight.

    A set running 21:00-01:00 ends BEFORE it starts on a 24-hour clock,
    and comparing those raw makes every overnight set look like a
    zero-length one that overlaps nothing. Returns None when the start is
    unusable -- an unknown is not a conflict.
    """
    a = _mins(start)
    if a is None:
        return None
    b = _mins(end)
    if b is None:
        # No end time: treat the set as its start instant. Conservative --
        # it can only overlap something that straddles that minute.
        return (a, a)
    if b <= a:
        b += 24 * 60
    return (a, b)


def _overlaps(w1, w2):
    """Do two windows share any minute? Touching ends do not count.

    A 13:48-16:00 matinee and a 19:00-21:00 set do not overlap, which is
    the owner's own example and the case this function exists for. Nor
    does a set that ends exactly when the next begins -- back to back is
    tight, not impossible, and calling it a conflict would delete an
    answer the act chose to give.
    """
    if not w1 or not w2:
        return False
    return w1[0] < w2[1] and w2[0] < w1[1]


def _booked_window(db, gig_id, artist_id):
    """What the act just committed to: its own slot, else the gig."""
    try:
        row = db.execute(
            text("""SELECT gs.start_time AS s, gs.end_time AS e
                      FROM gig_slots gs
                     WHERE gs.gig_id = :g AND gs.artist_id = :a
                     ORDER BY gs.slot_number ASC LIMIT 1"""),
            {"g": int(gig_id), "a": int(artist_id)}).mappings().first()
        if row and _window(row["s"], row["e"]):
            return _window(row["s"], row["e"])
        # A single-slot gig keeps its act on `gigs.artist_id` and may have
        # no slot rows at all (CLAUDE.md), so the gig's own window is the
        # fallback and not a nicety.
        g = db.execute(
            text("SELECT start_time AS s, end_time AS e FROM gigs WHERE id = :g"),
            {"g": int(gig_id)}).mappings().first()
        return _window(g["s"], g["e"]) if g else None
    except Exception as err:
        logger.warning("[AVAIL_RELEASE] booked window unreadable gig=%s: %s",
                       gig_id, err)
        return None


def _night_is_blocked(db, gig_id, booked):
    """Can the act no longer play ANY of this night's open slots?

    True only when every open slot overlaps the booked set. One slot that
    does not is a slot the act could still take, so the venue's night
    stays live for them and the row stays.
    """
    try:
        slots = db.execute(
            text("""SELECT start_time AS s, end_time AS e
                      FROM gig_slots
                     WHERE gig_id = :g
                       AND status NOT IN ('cancelled')"""),
            {"g": int(gig_id)}).mappings().all()
    except Exception as err:
        logger.warning("[AVAIL_RELEASE] slots unreadable gig=%s: %s",
                       gig_id, err)
        return False

    windows = [_window(r["s"], r["e"]) for r in slots]
    windows = [w for w in windows if w]
    if not windows:
        # No slot times to go on: fall back to the gig's own window.
        try:
            g = db.execute(
                text("SELECT start_time AS s, end_time AS e "
                     "FROM gigs WHERE id = :g"),
                {"g": int(gig_id)}).mappings().first()
            w = _window(g["s"], g["e"]) if g else None
        except Exception:
            w = None
        # An unknown is not a conflict.
        return bool(w) and _overlaps(w, booked)
    return all(_overlaps(w, booked) for w in windows)


# ── the same question, asked BEFORE the booking ──────────────────────────
#
# The booking dialog needs to know which of the act's other answers that
# night it can no longer honour -- and it must get that from the SAME
# predicate this module releases on, or the two drift and the screen offers
# a choice the automatic rule overrides a second later. That is exactly what
# happened on 2026-12-04: the dialog listed other venues by DATE with no
# overlap test, so "Book & Keep It" on a genuinely clashing night was taken
# back by `release_other_venues` immediately afterwards. The owner's fix,
# asked and answered the same day: *"yes first option"* -- do not offer
# "Keep It" for a night whose times clash, because "I can play both" is not
# true there.
#
# Thin wrappers rather than making the privates public: the names say what
# a caller outside this module is allowed to ask, and the internals stay
# free to change shape.


def window_for(start, end):
    """(start, end) in minutes for one set, overnight ends pushed past
    midnight. None when the start is unusable -- and an unknown is not a
    conflict, so every caller must read None as "do not claim a clash"."""
    return _window(start, end)


def night_is_blocked(db, gig_id, window):
    """Can the act no longer play ANY open slot of `gig_id`, given `window`?

    The public face of the rule `release_other_venues` acts on. Conservative
    in the same direction: every open slot must overlap, one slot that does
    not is a slot the act could still take, and a night with no usable times
    answers False.
    """
    if not window:
        return False
    return _night_is_blocked(db, gig_id, window)


def release_other_venues(db, artist_id, gig_id, venue_id, date):
    """Flip this act's answer to "can't play" on nights it can no longer play.

    The availability row goes AND a decline is recorded, so the night reads
    as the act's own no rather than as a night it never looked at -- see the
    loop below for why the difference matters to the venue.

    Returns {"released": int, "declined": int, "kept": int,
    "clashing_offers": [...]} -- `kept` being rows left alone because the
    times do not clash, and the last being live offers elsewhere that clash
    and were deliberately left standing for the act to answer.
    """
    from backend.services import gig_reminders as _gr
    # `declined` is a subset of `released`: the row went in both cases, and
    # the two differ only when recording the answer failed. Counted apart
    # so the log can say which happened.
    out = {"released": 0, "declined": 0, "kept": 0, "clashing_offers": []}
    try:
        aid, vid = int(artist_id), int(venue_id)
        day = str(date or "")[:10]
    except (TypeError, ValueError):
        return out
    if not aid or not vid or not day:
        return out

    booked = _booked_window(db, gig_id, aid)
    if not booked:
        # Nothing to measure against. Releasing on a date match alone is
        # the behaviour the owner rejected, so this does nothing.
        logger.info("[AVAIL_RELEASE] artist=%s gig=%s has no usable set "
                    "time; nothing released", aid, gig_id)
        return out

    try:
        rows = db.execute(
            text("""SELECT w.id, w.picked_at, g.id AS gig_id, g.venue_id,
                           v.venue_name
                      FROM gig_waitlist w
                      JOIN gigs g  ON g.id = w.gig_id
                      LEFT JOIN venues v ON v.id = g.venue_id
                     WHERE w.artist_id = :aid
                       AND w.source = 'availability'
                       AND w.finalized_at IS NULL
                       AND g.venue_id != :vid
                       AND substr(g.date, 1, 10) = :day
                       AND g.status != 'cancelled'"""),
            {"aid": aid, "vid": vid, "day": day}).mappings().all()
    except Exception as err:
        logger.warning("[AVAIL_RELEASE] could not read artist=%s day=%s: %s",
                       aid, day, err)
        return out

    for r in rows:
        if not _night_is_blocked(db, r["gig_id"], booked):
            # The owner's matinee case: a 1:48 PM booking leaves a 7 PM
            # night alone.
            out["kept"] += 1
            continue
        try:
            db.execute(
                text("""DELETE FROM gig_waitlist
                         WHERE id = :rid
                           AND source = 'availability'
                           AND finalized_at IS NULL"""),
                {"rid": int(r["id"])})
            db.commit()
            # REVERSED, NOT ERASED (2026-12-04). The owner, having watched
            # a withdrawal leave the night blank: *"it deletes my prior
            # response so it's blank when we really wanted to say that I
            # clicked 'I'm not available now' ... instead of having to go
            # blank, just have it reverse my selection. I'm not available
            # now because I booked a gig at another venue."*
            #
            # He is right, and the difference is what the VENUE can do
            # with it. The three states are available / said nothing /
            # can't play, and the middle one means *"this act has not
            # looked at the date"* -- so deleting the row did not return
            # the night to neutral, it told the venue something false.
            # Worse, it is the one state with no explanation: the act
            # simply disappears off the picking list and the venue is left
            # wondering where it went. "Can't play" is information; a
            # blank is an absence that reads as a bug.
            #
            # `record_decline` and not a second INSERT: `gig_reminders` is
            # the only writer of this table (CLAUDE.md), the write is
            # ON CONFLICT DO NOTHING so a re-run is safe, and
            # `join_waitlist` calls `clear_decline` unconditionally, which
            # is what makes this reversible -- declaring availability
            # again is the way back.
            #
            # `source` records WHY. Nothing reads that column yet, so this
            # is for whoever next asks why an act went quiet on a date;
            # it costs nothing and the answer is unrecoverable later.
            #
            # Still no email, which is the owner's standing call --
            # *"I don't think we should notify venues that the artist has
            # another gig or is booked at another venue"*. The venue reads
            # it off its own board, where `awaiting_reply` now shows
            # `said_no` instead of dropping the act, so the honest state
            # arrives without naming the other room.
            try:
                _gr.record_decline(db, int(r["gig_id"]), aid,
                                   user_id=None, source="booked_elsewhere")
                out["declined"] += 1
            except Exception as derr:
                # The row is already gone, so the night reads as "said
                # nothing" -- the old behaviour. Worth a warning and not a
                # rollback: re-adding the availability would tell the
                # venue the act is free for a set it cannot play.
                logger.warning(
                    "[AVAIL_RELEASE] released gig=%s for artist=%s but could "
                    "not record the decline, so that night now reads as no "
                    "answer rather than as unavailable: %s",
                    r["gig_id"], aid, derr)
            out["released"] += 1
        except Exception as err:
            # Per row, like `process_payouts_now`'s loop: one bad row must
            # not stop the venues after it.
            logger.warning("[AVAIL_RELEASE] row %s failed: %s", r["id"], err)
            try:
                db.rollback()
            except Exception:
                pass

    out["clashing_offers"] = _live_offers_elsewhere(db, aid, vid, day, booked)
    if out["released"] or out["clashing_offers"]:
        logger.info("[AVAIL_RELEASE] artist=%s booked venue=%s on %s "
                    "(%s): %d night(s) flipped to can't-play (%d recorded), "
                    "kept %d that do not clash, "
                    "%d live offer(s) left standing",
                    aid, vid, day, booked, out["released"], out["declined"],
                    out["kept"], len(out["clashing_offers"]))
    return out


def _live_offers_elsewhere(db, artist_id, venue_id, day, booked):
    """Offers this act holds at other venues whose times now clash.

    Left standing on purpose (*"Leave it, tell the artist"*). The four
    liveness conditions are `gig_hold`'s: sent, not declined, not
    expired, gig not cancelled.
    """
    try:
        rows = db.execute(
            text("""SELECT g.id AS gig_id, g.date, v.venue_name
                      FROM gig_waitlist w
                      JOIN gigs g  ON g.id = w.gig_id
                      LEFT JOIN venues v ON v.id = g.venue_id
                     WHERE w.artist_id = :aid
                       AND w.source = 'hold'
                       AND w.offer_sent = 1
                       AND (w.offer_declined = 0 OR w.offer_declined IS NULL)
                       AND (w.offer_expires_at IS NULL
                            OR w.offer_expires_at > datetime('now'))
                       AND g.venue_id != :vid
                       AND substr(g.date, 1, 10) = :day
                       AND g.status != 'cancelled'"""),
            {"aid": int(artist_id), "vid": int(venue_id), "day": day}
        ).mappings().all()
    except Exception as err:
        logger.warning("[AVAIL_RELEASE] offer scan failed artist=%s: %s",
                       artist_id, err)
        return []
    out = []
    for r in rows:
        # Same time test as the release: a matinee booking does not clash
        # with an evening offer, and warning about one would be noise.
        if _night_is_blocked(db, r["gig_id"], booked):
            out.append({"gig_id": int(r["gig_id"]),
                        "venue_name": r["venue_name"] or "another venue",
                        "date": r["date"]})
    return out


def warn_artist_of_clashes(db, artist_id, clashes, day, booked_venue_name):
    """Tell the ACT it holds an offer for a set it can no longer play.

    The owner chose this over auto-declining: *"Leave it, tell the
    artist."* Two reasons it is the right way round. An automatic no is
    GigsFill speaking for the act to a venue that is waiting; and the act
    may intend to cancel the booking it just made rather than refuse the
    offer -- it cannot know which until it looks.

    It is also the one notification this module sends, and it is
    consistent with *"that's for the artist to figure out"*: the act is
    handed the decision, nobody else is handed its business.

    Carries the OTHER gig's id, because the offer is the thing to act on.
    One row per clash rather than a summary: each is a separate decision
    at a separate venue, and a merged row could link to only one.

    In-app only. The act already gets a booking email for the night that
    caused this, and a second email saying "by the way" is the automated
    mail the template rule exists to keep countable.
    """
    told = 0
    for c in (clashes or []):
        try:
            from backend.services.notification_service import notify_artist_team
            notify_artist_team(
                db, int(artist_id), "offer_clashes_with_booking",
                f"You hold an offer that clashes with {day}",
                f"You are now booked at {booked_venue_name} on {day}, and "
                f"{c['venue_name']} still has an offer out to you for a set "
                f"that overlaps it. Nothing has been declined for you — "
                f"open that offer and decline it if you are keeping this "
                f"booking, or cancel this booking if you would rather take "
                f"theirs.",
                gig_id=int(c["gig_id"]))
            db.commit()
            told += 1
        except Exception as err:
            logger.warning("[AVAIL_RELEASE] could not warn artist %s about "
                           "gig %s: %s", artist_id, c.get("gig_id"), err)
    return told
