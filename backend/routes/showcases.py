"""Artist showcases — proving demand before anyone has a venue.

An artist announces "we want to play Ventura on Feb 22, who's in?",
shares one link with their own people, and collects named yes / no /
maybe answers. They then walk into a venue with a headcount instead of a
promise, which is the single most persuasive thing anyone can say to a
bar owner — and the artist does that work, not GigsFill.

WHAT THIS IS NOT
    Not ticketing. Nothing here charges anyone. GigsFill's venues make
    their money at the bar and want bodies, not a ticketed door; and
    taking money for a show that may not happen brings refunds,
    chargebacks and merchant-of-record duties that a headcount does not
    need in order to be useful.

THE NUMBER IS NOT A PROMISE
    A free RSVP converts to an actual body perhaps a third to a half of
    the time. Every surface here therefore says "N said yes", never
    "N are coming". If a venue is told 40 and sees 15, that venue never
    trusts GigsFill again — and with no real venues signed up yet, there
    is nothing to spare.

PUBLIC SURFACE
    The RSVP page requires no account, because requiring one kills the
    conversion this whole feature exists to produce. That makes three
    endpoints unauthenticated, so they are rate limited, they never
    disclose anything but what the artist chose to publish, and the slug
    is random rather than sequential — otherwise anyone could walk every
    artist's list of who is coming.
"""
import json
import logging
import re
import secrets
from datetime import date, datetime

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy import text

from backend.db import get_db
from backend.rate_limiter import limiter
from backend.routes.auth import get_current_user
from backend.services import artist_contacts as contacts
from backend.utils import check_artist_access

logger = logging.getLogger("gigsfill.showcases")

# Where a reply came from. One list, because the tally, the writer and the
# artist's own view all have to agree about the vocabulary -- and because a
# third value added in one place and not the others is how a reply stops
# being counted at all.
#
#   'list'   -- the artist asked them: a blast link, a one-tap email token,
#               or the share URL they handed out themselves
#   'public' -- a walk-up off the artist's public calendar
#
# Always written by the ENDPOINT, never taken from the request body: a
# client-supplied source is a claim the client makes about itself, and the
# entire value of the split is that it cannot be gamed into the number the
# artist shows a venue.
RSVP_SOURCES = ("list", "public")

router = APIRouter(tags=["showcases"])

ANSWERS = ("yes", "no", "maybe")
MAX_PARTY = 20


# ─── helpers ─────────────────────────────────────────────────────────────

def _slug():
    """Random and short enough to read out loud. 2^48 of space, which is
    not a security boundary on its own but makes enumeration pointless
    next to the rate limit."""
    return secrets.token_urlsafe(9).replace("-", "").replace("_", "")[:12].lower()


def _artist_for_user(db, user, artist_id=None):
    """The artist this request is acting as, and a 403 if it is not theirs.

    Pass `artist_id` wherever the request knows it. The fallback below is a
    GUESS, and on an account with more than one artist profile it was a
    silent wrong answer for every showcase endpoint (2026-11-21): the query
    had no ORDER BY and no LIMIT and was read with `.scalar()`, so it
    returned whichever row the engine happened to hand back first.

    What that cost: a showcase created under one artist while the calendar
    row it points at belonged to another, which breaks the
    `s.artist_id = e.artist_id` join both public endpoints use -- so the
    gig appeared on the wrong artist's public page as a booking at a venue
    called "TBD" -- and `_owned` 404ing a showcase the account really owns,
    locking the second artist out of editing, blasting or deleting it.

    Still a guess, because one artist is the overwhelming case and making
    it an error would break every page that does not send the id. But a
    DETERMINISTIC guess (lowest id, which is the account's first profile),
    and a logged one, so the next report of this comes with a breadcrumb
    instead of a shrug.
    """
    if artist_id is None:
        mine = db.execute(
            text("""SELECT id FROM artists
                     WHERE user_id = :u AND deleted_at IS NULL
                     ORDER BY id ASC"""),
            {"u": user.id}).scalars().all()
        if not mine:
            # A multi-user artist account: the owner row is someone else's.
            mine = db.execute(
                text("""SELECT entity_id FROM entity_users
                         WHERE user_id = :u AND entity_type = 'artist'
                         ORDER BY entity_id ASC"""),
                {"u": user.id}).scalars().all()
        if len(mine) > 1:
            logger.warning(
                "[Showcase] user %s has %d artist profiles and the request "
                "named none; acting as artist %s. Pass artist_id.",
                user.id, len(mine), mine[0])
        artist_id = mine[0] if mine else None
    if not artist_id:
        raise HTTPException(404, "No artist profile on this account")
    check_artist_access(db, int(artist_id), user.id)
    return int(artist_id)


def _owned_showcase(db, showcase_id, user):
    """`(artist_id, row)` for one showcase, from the SHOWCASE's own artist.

    The replacement for `_artist_for_user()` + `_owned()` at every per-id
    endpoint. The row already records which artist it belongs to, so there
    is nothing to guess: read it, then check that this user may act for
    that artist. `check_artist_access` is the same gate the old pair ended
    at, so nothing is loosened -- what goes away is the case where the
    guess disagreed with the row and the account was refused its own
    showcase.
    """
    row = db.execute(
        text("SELECT * FROM artist_showcases WHERE id = :i"),
        {"i": showcase_id}).mappings().first()
    if not row:
        raise HTTPException(404, "No such showcase")
    try:
        check_artist_access(db, int(row["artist_id"]), user.id)
    except HTTPException:
        # 404, not the gate's 403. Showcase ids are sequential and
        # guessable, and the old `WHERE id = :i AND artist_id = :a` pair
        # answered 404 for somebody else's -- so a 403 here would newly
        # confirm that an id is real to anyone who tried it.
        raise HTTPException(404, "No such showcase")
    return int(row["artist_id"]), row


def _past_deadline(row, today=None):
    """True once the reply window has closed.

    2026-11-21: this no longer REFUSES anything on the public side -- a late
    reply is still tallied. It is the artist's planning signal ("you hoped to
    know by now"), surfaced as `closed` in their own payload, and a softer
    note on the public page.

    Compared as date strings, which is safe for 'YYYY-MM-DD' and avoids
    pulling a timezone into something the artist thinks of as a day on a
    calendar. The deadline day itself still counts as open.
    """
    deadline = (row.get("rsvp_deadline") if hasattr(row, "get")
                else row["rsvp_deadline"])
    if not deadline:
        return False
    return str(deadline)[:10] < (today or date.today()).isoformat()


def share_url(db, artist_id, slug, base="https://gigsfill.com"):
    """The link an artist actually sends.

    gigsfill.com/fridayspast/sxnymggxddc, not /s/sxnymggxddc: a bare
    token says nothing about who is asking, and the one with the band's
    name on it is the one someone clicks out of a group chat. Falls back
    to /s/ when the artist has no vanity slug, and /s/ keeps working for
    ever either way.
    """
    try:
        v = db.execute(
            text("SELECT slug FROM vanity_urls "
                 "WHERE entity_type = 'artist' AND entity_id = :a"),
            {"a": artist_id}).scalar()
    except Exception:
        v = None
    return f"{base}/{v}/{slug}" if v else f"{base}/s/{slug}"


def _tally(db, showcase_id):
    """Counts the way they must always be presented: by answer, with the
    party sizes added up separately from the number of people who replied.

    Also split by WHERE the reply came from (2026-11-21). The totals keep
    their old shape and meaning, so every existing caller is unaffected;
    `by_source` is additive.

    The split is load-bearing rather than decorative. The number is the
    whole product here -- it is what an artist carries to a venue -- and
    once a stranger off the public calendar can add to it, one combined
    figure stops being a claim the artist can defend. *"40 from my list,
    12 from the public page"* is honest; *"52 replies"* is not.
    """
    rows = db.execute(
        text("SELECT answer, COALESCE(source, 'list') AS src, "
             "       COUNT(*) AS n, SUM(COALESCE(party_size, 1)) AS heads "
             "  FROM showcase_rsvps WHERE showcase_id = :s "
             " GROUP BY answer, COALESCE(source, 'list')"),
        {"s": showcase_id}).mappings().all()
    out = {a: {"replies": 0, "heads": 0} for a in ANSWERS}
    by_source = {s: {a: {"replies": 0, "heads": 0} for a in ANSWERS}
                 for s in RSVP_SOURCES}
    for r in rows:
        if r["answer"] not in out:
            continue
        n, heads = int(r["n"] or 0), int(r["heads"] or 0)
        out[r["answer"]]["replies"] += n
        out[r["answer"]]["heads"] += heads
        # An unknown source counts towards the artist's own list, which is
        # where every row written before this column existed came from.
        bucket = r["src"] if r["src"] in by_source else "list"
        by_source[bucket][r["answer"]]["replies"] += n
        by_source[bucket][r["answer"]]["heads"] += heads
    out["total_replies"] = sum(out[a]["replies"] for a in ANSWERS)
    for s in RSVP_SOURCES:
        by_source[s]["total_replies"] = sum(
            by_source[s][a]["replies"] for a in ANSWERS)
    out["by_source"] = by_source
    return out


def _public_view(db, row):
    """What a stranger may see. Deliberately omits who replied: the people
    on an artist's list are not public, and an RSVP page that showed them
    would be a mailing list anyone could scrape."""
    artist = db.execute(
        text("SELECT name, city, state FROM artists WHERE id = :a"),
        {"a": row["artist_id"]}).mappings().first()
    t = _tally(db, row["id"])
    return {
        "slug": row["slug"],
        "share_url": share_url(db, row["artist_id"], row["slug"]),
        "title": row["title"],
        "pitch": row["pitch"],
        "city": row["city"],
        "state": row["state"],
        "target_date": row["target_date"],
        "start_time": row["start_time"],
        "end_time": row["end_time"],
        "window_text": row["window_text"],
        "venue_name": row["venue_name"],
        "status": row["status"],
        "rsvp_deadline": row["rsvp_deadline"],
        "closed": _past_deadline(row),
        "artist_name": (artist or {}).get("name") or "",
        "artist_city": (artist or {}).get("city") or "",
        "artist_state": (artist or {}).get("state") or "",
        "yes_count": t["yes"]["replies"],
        "yes_heads": t["yes"]["heads"],
        "target_headcount": row["target_headcount"],
    }


def _owned(db, artist_id, showcase_id):
    row = db.execute(
        text("SELECT * FROM artist_showcases WHERE id = :i AND artist_id = :a"),
        {"i": showcase_id, "a": artist_id}).mappings().first()
    if not row:
        raise HTTPException(404, "No such showcase")
    return row


# ─── artist-facing ───────────────────────────────────────────────────────

@router.get("/api/showcases")
def list_showcases(artist_id: int = None, user=Depends(get_current_user),
                   db=Depends(get_db)):
    """`?artist_id=` so a two-artist account can say which one it means.

    Without it this guessed, and the second artist's Showcases page showed
    the FIRST artist's showcases -- which reads as the artist's own work
    having been lost rather than as the wrong question being asked.
    """
    artist_id = _artist_for_user(db, user, artist_id)
    rows = db.execute(
        text("SELECT * FROM artist_showcases WHERE artist_id = :a "
             "ORDER BY COALESCE(target_date, '9999') DESC, id DESC"),
        {"a": artist_id}).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["tally"] = _tally(db, r["id"])
        d["share_url"] = share_url(db, artist_id, r["slug"])
        out.append(d)
    return {"showcases": out,
            "contact_count": contacts.count_contacts(db, artist_id),
            "mailable_count": contacts.count_contacts(db, artist_id, mailable_only=True)}


@router.post("/api/showcases")
def create_showcase(payload: dict = Body(...), user=Depends(get_current_user),
                    db=Depends(get_db)):
    # Whose showcase this is, in order of authority (2026-11-21):
    #
    #   1. the external gig it is attached to. That row already says which
    #      artist is playing, and the two MUST agree -- both public
    #      endpoints join on `s.artist_id = e.artist_id`, so a disagreement
    #      does not error, it silently stops the gig being recognized as a
    #      showcase and strands it on the other artist's public calendar as
    #      a booking at a venue called "TBD". That is how this was found.
    #   2. an explicit `artist_id` from the caller, for a showcase with no
    #      calendar row yet.
    #   3. the guess, for the one-artist account that is the normal case.
    _ext = int(payload.get("external_gig_id") or 0) or None
    _named = None
    if _ext:
        _named = db.execute(
            text("SELECT artist_id FROM artist_external_gigs WHERE id = :e"),
            {"e": _ext}).scalar()
        if _named is None:
            raise HTTPException(404, "That date is not on your calendar.")
    if _named is None:
        try:
            _named = int(payload.get("artist_id") or 0) or None
        except (TypeError, ValueError):
            _named = None
    artist_id = _artist_for_user(db, user, _named)

    title = (payload.get("title") or "").strip()[:140]
    target_date = (payload.get("target_date") or "").strip()[:10] or None
    window_text = (payload.get("window_text") or "").strip()[:120] or None
    if not target_date and not window_text:
        # The announce-before-a-date case is the point of the feature, but
        # "somewhere, sometime" is not something anyone can say yes to.
        raise HTTPException(400, "Give a date, or a rough window like "
                                 "'early July'")
    if target_date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", target_date):
        raise HTTPException(400, "target_date must be YYYY-MM-DD")

    city = (payload.get("city") or "").strip()[:80]
    if not city:
        raise HTTPException(400, "Which town? People answer 'is this near me' first")

    deadline = (payload.get("rsvp_deadline") or "").strip()[:10] or None
    if deadline:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", deadline):
            raise HTTPException(400, "rsvp_deadline must be YYYY-MM-DD")
        # A deadline after the gig is a reply that arrives too late to be
        # worth having: the artist needs the number to take to a venue.
        if target_date and deadline > target_date:
            raise HTTPException(400, "The reply-by date has to be on or "
                                     "before the date of the show")

    slug = _slug()
    for _ in range(5):
        if not db.execute(text("SELECT 1 FROM artist_showcases WHERE slug = :s"),
                          {"s": slug}).first():
            break
        slug = _slug()

    db.execute(
        text("""INSERT INTO artist_showcases
                   (artist_id, slug, title, pitch, city, state, target_date,
                    window_text, target_headcount, rsvp_deadline,
                    external_gig_id, start_time, end_time, status)
                VALUES (:a, :slug, :t, :p, :c, :st, :d, :w, :hc, :dl,
                        :ext, :s1, :s2, 'gathering')"""),
        {"a": artist_id, "slug": slug, "t": title or None,
         "p": (payload.get("pitch") or "").strip()[:2000] or None,
         "c": city, "st": (payload.get("state") or "").strip()[:2].upper() or None,
         "d": target_date, "w": window_text, "dl": deadline,
         "ext": int(payload.get("external_gig_id") or 0) or None,
         "s1": (payload.get("start_time") or "").strip()[:5] or None,
         "s2": (payload.get("end_time") or "").strip()[:5] or None,
         "hc": int(payload.get("target_headcount") or 0) or None})
    db.commit()
    row = db.execute(text("SELECT * FROM artist_showcases WHERE slug = :s"),
                     {"s": slug}).mappings().first()
    logger.info("[Showcase] artist %s created %s (%s)", artist_id, slug, city)
    out = dict(row)
    out["share_url"] = share_url(db, artist_id, slug)
    return out


@router.put("/api/showcases/{showcase_id}")
def update_showcase(showcase_id: int, payload: dict = Body(...),
                    user=Depends(get_current_user), db=Depends(get_db)):
    artist_id, _row = _owned_showcase(db, showcase_id, user)

    fields, params = [], {"i": showcase_id, "a": artist_id}
    for key, col, cap in (("title", "title", 140), ("pitch", "pitch", 2000),
                          ("city", "city", 80), ("state", "state", 2),
                          ("window_text", "window_text", 120),
                          ("start_time", "start_time", 5),
                          ("end_time", "end_time", 5),
                          ("venue_name", "venue_name", 160)):
        if key in payload:
            fields.append(f"{col} = :{col}")
            params[col] = (str(payload[key] or "").strip()[:cap]) or None
    if "target_date" in payload:
        d = (payload.get("target_date") or "").strip()[:10]
        if d and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
            raise HTTPException(400, "target_date must be YYYY-MM-DD")
        fields.append("target_date = :target_date")
        params["target_date"] = d or None
    if "rsvp_deadline" in payload:
        dl = (payload.get("rsvp_deadline") or "").strip()[:10]
        if dl and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", dl):
            raise HTTPException(400, "rsvp_deadline must be YYYY-MM-DD")
        fields.append("rsvp_deadline = :rsvp_deadline")
        params["rsvp_deadline"] = dl or None
    if "target_headcount" in payload:
        fields.append("target_headcount = :hc")
        params["hc"] = int(payload.get("target_headcount") or 0) or None
    if "status" in payload:
        st = str(payload["status"] or "").strip().lower()
        if st not in ("gathering", "confirmed", "cancelled", "past"):
            raise HTTPException(400, "Unknown status")
        fields.append("status = :status")
        params["status"] = st
        if st == "confirmed":
            fields.append("confirmed_at = COALESCE(confirmed_at, CURRENT_TIMESTAMP)")
    if not fields:
        raise HTTPException(400, "Nothing to update")

    # Was it already cancelled? Read BEFORE the update, or a second save
    # of an already-cancelled showcase mails every venue again.
    _was = ""
    if params.get("status") == "cancelled":
        _was = str(db.execute(
            text("SELECT status FROM artist_showcases WHERE id = :i"),
            {"i": showcase_id}).scalar() or "")

    fields.append("updated_at = CURRENT_TIMESTAMP")
    db.execute(text(f"UPDATE artist_showcases SET {', '.join(fields)} "
                    "WHERE id = :i AND artist_id = :a"), params)
    db.commit()

    # 2026-12-01, found on the dive. The act could withdraw a showcase and
    # no venue was told -- including one that had said YES and agreed a pay
    # figure, which kept the night on its calendar banner with a Confirm
    # button that refuses. The mirror of `notify_offers_date_removed`, and
    # it runs after the commit so the cancellation is real before anybody
    # is told it happened.
    if params.get("status") == "cancelled" and _was != "cancelled":
        try:
            from backend.services import venue_pitch as _vp
            _vp.notify_asked_venues_of_cancellation(db, showcase_id)
        except Exception as err:
            logger.warning("[Showcase] %s cancelled but the venues were not "
                           "told: %s", showcase_id, err)

    return dict(_owned(db, artist_id, showcase_id))


@router.get("/api/showcases/{showcase_id}/delete-impact")
def showcase_delete_impact(showcase_id: int, user=Depends(get_current_user),
                           db=Depends(get_db)):
    """Who is waiting on this night, for the confirmation before Delete.

    2026-12-01, the owner: *"deleting a showcase gig by artist, if offer
    is out to venue or venue agreed to it, we need to alert artist with a
    popup, youre deleting a gig that you asked abc venue about or that abc
    venue agreed to, are you sure you want to delete?"*

    Two states, because the owner named two:

      `agreed`  -- the venue said YES. The expensive one: a room has
                   committed a night and, on a member ask, has it on its
                   calendar banner with a Confirm button. Whether terms
                   were settled (`agreed_at`) is not a third state -- a
                   yes without a pay figure is still a room holding the
                   night, and a sentence per shade of yes is a warning
                   nobody reads.
      `waiting` -- the ask went out and has not been answered. The offer
                   is OUT, which is the owner's first case.

    A pitch that was answered NO is counted but named separately: nothing
    is being taken from that venue, so warning about it would train the
    artist to click through the warning that matters.

    `silent` is the THIRD state, added 2026-12-03, and it exists because
    the dialog's closing promise -- *"We will email them to say the night
    is off"* -- was not true of every room in the list.
    `venue_pitch.notify_asked_venues_of_cancellation` deliberately does
    not mail an UNANSWERED cold ask: nobody there agreed to anything,
    nobody is holding the date, and a second unsolicited email about a
    night they ignored is the pitch sending itself twice, which is the one
    thing this module is built to avoid. So an unanswered pitch with no
    `claimed_venue_id` is reported separately and the dialog tells the
    artist to say so themselves if they want to.

    Which means the split here is NOT "did they answer" -- it is "will
    GigsFill tell them", and the two differ on exactly one row: a venue
    that said YES through its `reply_token` without ever signing up. That
    room is the likeliest one to have agreed a pay figure and the one
    with no account at all, and until the same date it was the only party
    the withdrawal never reached. It is mailed now, so it belongs in
    `agreed` whether it claimed or not.

    `venue_name` is what the ARTIST typed into the ask dialog, falling
    back to the GigsFill venue's own name for a member ask (where the
    artist picked a room out of our search and the column is blank by
    design -- `send_member_ask` stores no address, because an artist must
    not be handed a venue person's email).

    Reads only. Deleting is still `DELETE /api/showcases/{id}`, which
    tells these venues itself -- the popup is so the artist is not
    surprised by that email going out.
    """
    artist_id, _row = _owned_showcase(db, showcase_id, user)
    rows = db.execute(text("""
        SELECT p.venue_name, p.reply, p.agreed_at, p.sent,
               p.claimed_venue_id, v.venue_name AS claimed_name
          FROM showcase_venue_pitches p
          LEFT JOIN venues v ON v.id = p.claimed_venue_id
         WHERE p.showcase_id = :s AND p.artist_id = :a
         ORDER BY p.id ASC"""),
        {"s": showcase_id, "a": artist_id}).mappings().all()

    asked, agreed, waiting, passed, silent = [], [], [], [], []
    for r in rows:
        name = ((r["venue_name"] or "").strip()
                or (r["claimed_name"] or "").strip()
                or "a venue")
        reply = (r["reply"] or "").strip().lower()
        if reply == "no":
            passed.append(name)
            continue
        # `sent = 0` is a send that FAILED -- the venue never saw it, so
        # there is nothing to withdraw and nothing to warn about.
        if reply != "yes" and not r["sent"]:
            continue
        asked.append(name)
        # Two states, because the owner named two: *"that you asked abc
        # venue about or that abc venue agreed to"*. `agreed_at` (the
        # terms settled on the YES screen) is deliberately NOT a third --
        # a yes without a pay figure is still a room holding the night,
        # and a sentence per shade of yes is a warning nobody reads.
        if reply == "yes":
            agreed.append(name)
        elif r["claimed_venue_id"]:
            waiting.append(name)
        else:
            # Asked, never answered, no account: the one group the
            # cancellation notice deliberately does not mail. Named
            # separately so the dialog's promise stays true of the rooms
            # it is made about.
            silent.append(name)

    def _uniq(seq):
        seen, out = set(), []
        for x in seq:
            if x not in seen:
                seen.add(x)
                out.append(x)
        return out

    return {"asked": _uniq(asked), "agreed": _uniq(agreed),
            "waiting": _uniq(waiting), "passed": _uniq(passed),
            "silent": _uniq(silent), "needs_warning": bool(asked)}


@router.delete("/api/showcases/{showcase_id}")
def delete_showcase(showcase_id: int, user=Depends(get_current_user),
                    db=Depends(get_db)):
    from backend.services import showcase_cleanup
    from backend.routes.artist_external_gigs import remove_flyer_files

    artist_id, row = _owned_showcase(db, showcase_id, user)
    # The RSVPs go too: they were given for this show, and keeping them
    # attached to nothing is a list nobody consented to. So does the date
    # this showcase put on the artist's calendar -- left behind, it read as
    # an ordinary gig at a venue called "TBD" (2026-11-11). A CONFIRMED
    # showcase is the exception: `announce_venue` wrote a real room and
    # street onto that row, so it is a gig the artist is playing and it
    # stays.
    gig_id = showcase_cleanup.purge_showcase(db, artist_id, row)
    db.commit()
    if gig_id:
        remove_flyer_files(artist_id, gig_id)
    return {"success": True, "external_gig_removed": gig_id}


@router.get("/api/showcases/{showcase_id}/rsvps")
def showcase_rsvps(showcase_id: int, user=Depends(get_current_user),
                   db=Depends(get_db)):
    """Who replied — the artist's own view, and what they show a venue."""
    artist_id, row = _owned_showcase(db, showcase_id, user)
    rsvps = db.execute(
        text("SELECT * FROM showcase_rsvps WHERE showcase_id = :s "
             "ORDER BY CASE answer WHEN 'yes' THEN 0 WHEN 'maybe' THEN 1 "
             "ELSE 2 END, created_at"),
        {"s": showcase_id}).mappings().all()
    sc = dict(row)
    sc["share_url"] = share_url(db, artist_id, row["slug"])
    return {"showcase": sc, "tally": _tally(db, showcase_id),
            "rsvps": [dict(r) for r in rsvps]}


@router.get("/api/showcases/for-external-gig/{external_gig_id}")
def showcase_for_external_gig(external_gig_id: int,
                              user=Depends(get_current_user), db=Depends(get_db)):
    """The showcase attached to a gig on the artist's own calendar.

    Clicking the gig is where an artist naturally looks for "how many said
    yes", so the answer has to be reachable from there and not only from
    the Showcases page. Returns `{"showcase": null}` rather than a 404 when
    there is none: the caller is asking a question, not fetching a thing
    it believes exists.

    The artist comes from the GIG row, not from a guess at which of the
    user's artists this is (2026-11-21). On a two-artist account the guess
    returned the wrong one and this answered `null` for a showcase that
    exists -- so the gig the artist clicked reported no tally at all, which
    is indistinguishable from "nobody has replied".
    """
    # The SHOWCASE's own artist is the authority, not a guess at which of
    # the user's artists this is and not the gig row either -- a showcase
    # whose calendar row was deleted is still the artist's to read.
    row = db.execute(
        text("SELECT * FROM artist_showcases WHERE external_gig_id = :e "
             "ORDER BY id DESC LIMIT 1"),
        {"e": external_gig_id}).mappings().first()
    if row:
        try:
            check_artist_access(db, int(row["artist_id"]), user.id)
        except HTTPException:
            # `{"showcase": None}`, not a 403. External gig ids are
            # sequential and guessable, and who replied to another
            # artist's showcase is nobody else's business -- including the
            # fact that there is one.
            row = None
    artist_id = int(row["artist_id"]) if row else 0
    if not row:
        return {"showcase": None}
    rsvps = db.execute(
        text("SELECT name, email, answer, party_size, note, created_at "
             "FROM showcase_rsvps WHERE showcase_id = :s "
             "ORDER BY CASE answer WHEN 'yes' THEN 0 WHEN 'maybe' THEN 1 "
             "ELSE 2 END, created_at"),
        {"s": row["id"]}).mappings().all()
    sc = dict(row)
    sc["share_url"] = share_url(db, artist_id, row["slug"])
    return {"showcase": sc, "tally": _tally(db, row["id"]),
            "closed": _past_deadline(row),
            "rsvps": [dict(r) for r in rsvps]}


# ─── pitching a venue with the headcount ─────────────────────────────────

@router.get("/api/showcases/{showcase_id}/venue-pitch")
def venue_pitch_draft(showcase_id: int, user=Depends(get_current_user),
                      db=Depends(get_db)):
    """The draft, the numbers, and who has already been asked."""
    from backend.services import venue_pitch

    artist_id, row = _owned_showcase(db, showcase_id, user)
    tally = _tally(db, showcase_id)
    artist_name = db.execute(
        text("SELECT name FROM artists WHERE id = :a"), {"a": artist_id}
    ).scalar() or "Your band"
    return {
        "showcase": dict(row),
        "tally": tally,
        "headcount_line": venue_pitch.headcount_line(tally),
        "message": venue_pitch.default_message(artist_name, dict(row), tally),
        "artist_name": artist_name,
        # Name, phone and email, shown in the modal so the artist can see
        # what the booker will see -- and spot a stale phone number before
        # it goes out rather than after.
        "contact": venue_pitch.artist_contact(db, artist_id),
        "already": venue_pitch.already_pitched(db, showcase_id),
        "sent_today": venue_pitch.sent_today(db, artist_id),
        "daily_limit": venue_pitch.MAX_PITCHES_PER_DAY,
    }


@router.post("/api/showcases/{showcase_id}/venue-pitch")
@limiter.limit("30/hour")
def send_venue_pitch(showcase_id: int, request: Request,
                     payload: dict = Body(...),
                     user=Depends(get_current_user), db=Depends(get_db)):
    """Email one venue's booker the headcount.

    One address, typed by the artist, one showcase at a time. There is no
    list and no import here on purpose: this is a cold email from a band
    to a room, and the moment it can take a pasted list it becomes
    something else.
    """
    from backend.services import venue_pitch

    artist_id, _row = _owned_showcase(db, showcase_id, user)
    try:
        return venue_pitch.send_pitch(
            db, artist_id, showcase_id,
            venue_email=payload.get("venue_email") or "",
            message=payload.get("message") or "",
            venue_name=payload.get("venue_name") or "",
            contact_name=payload.get("contact_name") or "",
            subject=payload.get("subject"),
            tally=_tally(db, showcase_id))
    except ValueError as e:
        raise HTTPException(400, str(e))


def _showcase_site_url():
    """The canonical site URL, for the reply link.

    `send_pitch` takes the hardcoded default, which is right in production
    and wrong anywhere else; this resolver is the one `site_url` lives in
    and has the strip-trailing-slash rule, so a second spelling of it is
    how the two drift.
    """
    try:
        from backend.email_service import site_base_url
        return site_base_url()
    except Exception:
        return "https://gigsfill.com"


@router.post("/api/showcases/{showcase_id}/venue-ask")
@limiter.limit("30/hour")
def ask_member_venue(showcase_id: int, request: Request,
                     payload: dict = Body(...),
                     user=Depends(get_current_user), db=Depends(get_db)):
    """Ask a venue that is ALREADY on GigsFill for the night, in-platform.

    2026-12-01, the owner: *"if venue is member of gigsfill it asks them
    for a gig, but non member venue does what we currently do, sends them
    an email asks them to signup etc"*.

    Same pitch, same `reply_token`, same YES-to-a-night path behind it
    (`services/showcase_booking.py`); what differs is delivery. The venue's
    whole team gets an Activity Center row carrying the token, so Approve
    is one click from the decision, plus an email with the same link for
    whoever is not looking at the site. No address is typed or stored,
    because none is needed and `already_pitched` shows the artist what it
    holds.

    Rate-limited the same as the cold pitch, and counted against the same
    daily cap -- a cap a second door walks around is not a cap.
    """
    from backend.services import venue_pitch

    artist_id, _row = _owned_showcase(db, showcase_id, user)
    try:
        venue_id = int(payload.get("venue_id") or 0)
    except (TypeError, ValueError):
        venue_id = 0
    if not venue_id:
        raise HTTPException(400, "Pick the venue from the list first.")
    try:
        return venue_pitch.send_member_ask(
            db, artist_id, showcase_id, venue_id,
            message=payload.get("message") or "",
            tally=_tally(db, showcase_id),
            base_url=_showcase_site_url())
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/showcases/{showcase_id}/announce-venue")
@limiter.limit("20/hour")
def announce_venue(showcase_id: int, request: Request, payload: dict = Body(...),
                   user=Depends(get_current_user), db=Depends(get_db)):
    """A room said yes: lock it in and tell everyone who said they'd come.

    Also writes the venue back onto the artist's own calendar row, so the
    gig stops saying TBD in the place they look at it.
    """
    from backend.services import venue_pitch

    artist_id, row = _owned_showcase(db, showcase_id, user)
    try:
        out = venue_pitch.announce_venue(
            db, artist_id, showcase_id,
            venue_name=payload.get("venue_name") or "",
            address=payload.get("address") or "",
            city=payload.get("city") or "",
            state=payload.get("state") or "",
            message=payload.get("message") or None,
            audience=payload.get("audience") or "replied",
            # None, not [], means "the whole pool": an empty list is the
            # artist unticking everybody, which must send to nobody
            # rather than quietly to everyone.
            emails=(list(payload["emails"])
                    if isinstance(payload.get("emails"), list) else None))
    except ValueError as e:
        raise HTTPException(400, str(e))

    if row["external_gig_id"]:
        # The artist's own calendar row stops saying TBD. city/state use
        # COALESCE because announce_venue defaults them to whatever the
        # showcase already held, and overwriting a town with a blank is
        # how a gig loses its location.
        db.execute(
            text("""UPDATE artist_external_gigs
                       SET venue_name = :v,
                           venue_address = :addr,
                           venue_city  = COALESCE(NULLIF(:city, ''), venue_city),
                           venue_state = COALESCE(NULLIF(:st, ''), venue_state),
                           updated_at = CURRENT_TIMESTAMP
                     WHERE id = :g AND artist_id = :a"""),
            {"v": out["venue_name"], "addr": out["address"],
             "city": out["city"], "st": out["state"],
             "g": row["external_gig_id"], "a": artist_id})
        db.commit()
    return out


# ─── the artist's contact list ───────────────────────────────────────────

CONTACTS_PAGE = 50


@router.get("/api/artist/contacts")
def get_contacts(q: str = None, limit: int = CONTACTS_PAGE, offset: int = 0,
                 artist_id: int = None,
                 user=Depends(get_current_user), db=Depends(get_db)):
    """One page of the artist's list, searchable.

    Paged because an artist with a real list has hundreds of addresses and
    the page used to render every one of them into a 280px scroller. The
    caps are belt and braces: `limit` is clamped here so a hand-made
    request cannot ask for the whole table, and `matched` is counted with
    the SAME predicate as the rows so the "showing 50 of 312" line and the
    rows underneath can never disagree.
    """
    artist_id = _artist_for_user(db, user, artist_id)
    try:
        limit = max(1, min(500, int(limit)))
    except (TypeError, ValueError):
        limit = CONTACTS_PAGE
    try:
        offset = max(0, int(offset))
    except (TypeError, ValueError):
        offset = 0
    q = (q or "").strip() or None
    return {
        "contacts": contacts.list_contacts(db, artist_id, query=q,
                                           limit=limit, offset=offset),
        "limit": limit,
        "offset": offset,
        # What this query matched, vs the whole list. Both, because the
        # page has to say "no matches" differently from "no contacts".
        "matched": contacts.count_contacts(db, artist_id, query=q),
        "total": contacts.count_contacts(db, artist_id),
        "mailable": contacts.count_contacts(db, artist_id, mailable_only=True),
        "max_import": contacts.MAX_IMPORT,
    }


@router.post("/api/artist/contacts")
@limiter.limit("20/hour")
def add_contacts(request: Request, payload: dict = Body(...),
                 artist_id: int = None,
                 user=Depends(get_current_user), db=Depends(get_db)):
    """Paste in a list. See services/artist_contacts.py for what it accepts.

    There is no "these are my own contacts" tick any more. It asked an
    honest artist to click something and asked a dishonest one nothing at
    all. The controls that do work are on the SEND side: per-send and
    per-day caps, a permanent unsubscribe, and an admin alert when a
    blast is unusually large.
    """
    # Scoped to the artist the CALLER names (2026-11-24). Without it this
    # guessed, and on a three-artist account the guess is the lowest id --
    # so addresses pasted into one act's blast dialog were filed under a
    # different act's list. The server answered "2 added", the dialog
    # re-read the list the SEND uses (which is scoped to the showcase's
    # own artist) and found nothing, and the send went to nobody. A write
    # that lands somewhere else and reports success is the worst shape
    # this bug can take, which is why this one is a body/query parameter
    # and not left to the fallback.
    artist_id = _artist_for_user(db, user, artist_id
                                or payload.get("artist_id"))
    # The "these are my own contacts" tick was removed 2026-11-10: it was
    # friction for an honest artist and no obstacle whatever to a
    # dishonest one, who would simply tick it. The real control is on the
    # SEND side -- caps, a permanent unsubscribe, and an admin alert on an
    # unusually large blast (services/artist_blast.py).
    blob = payload.get("contacts") or payload.get("blob") or ""
    if not str(blob).strip():
        raise HTTPException(400, "Nothing pasted")
    return contacts.import_contacts(db, artist_id, blob)


@router.delete("/api/artist/contacts/{contact_id}")
def remove_contact(contact_id: int, artist_id: int = None,
                   user=Depends(get_current_user),
                   db=Depends(get_db)):
    # Same reason as add_contacts. `delete_contact` is artist-scoped, so a
    # wrong guess here deleted nothing rather than somebody else's row --
    # it just made the x button do nothing at all on every artist but the
    # account's first.
    artist_id = _artist_for_user(db, user, artist_id)
    contacts.delete_contact(db, artist_id, contact_id)
    return {"success": True, "total": contacts.count_contacts(db, artist_id)}


# ─── public: no account, by design ───────────────────────────────────────

@router.get("/api/public/showcase/{slug}")
@limiter.limit("120/hour")
def public_showcase(slug: str, request: Request, db=Depends(get_db)):
    row = db.execute(
        text("SELECT * FROM artist_showcases WHERE slug = :s"),
        {"s": (slug or "").strip().lower()[:32]}).mappings().first()
    if not row or row["status"] == "cancelled":
        raise HTTPException(404, "This show isn't taking replies")
    # A closed showcase still RENDERS — someone following an old link
    # should be told the window shut, not shown a 404 that reads like the
    # band made it up. Only the POST refuses.
    return _public_view(db, row)


@router.post("/api/public/showcase/{slug}/rsvp")
@limiter.limit("20/hour")
def public_rsvp(slug: str, request: Request, payload: dict = Body(...),
                db=Depends(get_db)):
    """Say yes, no or maybe. No account, by design.

    Changing your mind updates the row rather than adding one: someone who
    said maybe in January and yes in February is one person.

    Two ways in. The page's own form sends an email address. A one-tap
    button in an email sends `token` instead, signed, so somebody who was
    already asked does not have to type an address the artist already has
    — see services/showcase_rsvp_links.py. The token is checked against
    THIS showcase: a signed token for one showcase must not be able to
    record an answer against another.
    """
    row = db.execute(
        text("SELECT * FROM artist_showcases WHERE slug = :s"),
        {"s": (slug or "").strip().lower()[:32]}).mappings().first()
    if not row or row["status"] in ("cancelled", "past"):
        raise HTTPException(404, "This show isn't taking replies")
    # 2026-11-21, the owner: *"deadline past, we should still tally responses
    # if people act. deadline is more for artist to have actionable data"*.
    #
    # This used to 410 once the day passed, so a late reply was REFUSED --
    # someone who finally opened the group chat on Thursday was told replies
    # had closed and their yes was never counted. That is the opposite of
    # what the feature is for: the whole premise is proving demand to a
    # venue, and a head is a head whenever it arrives.
    #
    # The deadline stays, and still means something: it is the date the
    # artist plans around and the `closed` flag their own dashboard reads.
    # It is advisory to the PUBLIC and a milestone for the ARTIST. The one
    # thing that still refuses is a cancelled or finished showcase, above.

    token_name = ""
    if payload.get("token"):
        from backend.services.showcase_rsvp_links import read_rsvp_token
        tok_showcase, email, token_name = read_rsvp_token(payload.get("token"))
        if not email or tok_showcase != row["id"]:
            raise HTTPException(400, "That link doesn't look right. Open the "
                                     "page and answer there instead.")
    else:
        email = contacts.normalise_email(payload.get("email"))
        if not email or "@" not in email:
            raise HTTPException(400, "We need an email so the artist can tell "
                                     "you where and when")
    answer = str(payload.get("answer") or "yes").strip().lower()
    if answer not in ANSWERS:
        raise HTTPException(400, "Answer must be yes, no or maybe")
    # Absent, not zero. A one-tap button carries no party size, and
    # silently resetting someone who said "yes, three of us" back to one
    # would quietly shrink the headcount the artist takes to a venue.
    party = None
    if payload.get("party_size") is not None:
        try:
            party = max(1, min(MAX_PARTY, int(payload.get("party_size"))))
        except (TypeError, ValueError):
            party = 1
    name = contacts.clean_name(payload.get("name")) or \
        contacts.clean_name(token_name)

    existing = db.execute(
        text("SELECT id FROM showcase_rsvps WHERE showcase_id = :s AND email = :e"),
        {"s": row["id"], "e": email}).mappings().first()
    if existing:
        db.execute(
            text("""UPDATE showcase_rsvps
                       SET answer = :ans,
                           party_size = COALESCE(:p, party_size, 1),
                           name = COALESCE(NULLIF(:n, ''), name),
                           zip = COALESCE(NULLIF(:z, ''), zip),
                           note = COALESCE(NULLIF(:note, ''), note),
                           updated_at = CURRENT_TIMESTAMP
                     WHERE id = :i"""),
            {"ans": answer, "p": party, "n": name,
             "z": (payload.get("zip") or "").strip()[:12],
             "note": (payload.get("note") or "").strip()[:400],
             "i": existing["id"]})
    else:
        db.execute(
            text("""INSERT INTO showcase_rsvps
                       (showcase_id, name, email, answer, party_size, zip, note)
                    VALUES (:s, :n, :e, :ans, :p, :z, :note)"""),
            {"s": row["id"], "n": name or None, "e": email, "ans": answer,
             "p": party if party is not None else 1, "z": (payload.get("zip") or "").strip()[:12] or None,
             "note": (payload.get("note") or "").strip()[:400] or None})
    db.commit()

    # Answering on the artist's own page is the clearest opt-in there is,
    # so they join that artist's list — but a previous unsubscribe still
    # wins, inside upsert_from_rsvp.
    if answer in ("yes", "maybe"):
        contacts.upsert_from_rsvp(db, row["artist_id"], email, name=name,
                                  city=row["city"], state=row["state"])

    t = _tally(db, row["id"])
    logger.info("[Showcase] %s rsvp %s (party %s) — now %d yes",
                row["slug"], answer, party, t["yes"]["replies"])
    return {"success": True, "answer": answer, "name": name or "",
            "yes_count": t["yes"]["replies"], "yes_heads": t["yes"]["heads"]}


def _pitch_by_token(db, token):
    """The pitch behind a public reply link, or a refusal.

    `venue_pitch.pitch_by_token` is the shared reader -- an orphaned
    pitch (its showcase deleted) used to render a reply page with a blank
    date, because this function did not join the showcase and the view
    below treats a missing one as `{}`.
    """
    from backend.services import venue_pitch as _vp
    row, problem = _vp.pitch_by_token(db, token)
    if problem == "orphaned":
        raise HTTPException(410, _vp.ORPHANED_PITCH_MESSAGE)
    if problem:
        raise HTTPException(404, "That link has expired or was never sent")
    return row


def _venue_for_email(db, email):
    """The GigsFill venue belonging to the address we pitched, if any.

    Owner row OR `entity_users`, the pair every other surface treats as
    "this venue's people" -- a booker invited onto the team is as much
    the venue as the account that created it. Tombstoned venues do not
    count, and a hidden one does: its own team can still reach it.

    A BLANK ADDRESS MATCHES NOTHING (2026-12-01, found on the dive).
    `send_member_ask` stores `venue_email = ''` on purpose -- an artist
    must not be handed a venue person's address, and the column is NOT
    NULL -- so every member ask on the platform carries the same empty
    string AND a `claimed_venue_id`. Without this, the claim query below
    matched them all and `ORDER BY p.id DESC` returned the newest ONE: the
    most recent member ask anywhere, by anybody, to anybody. That resolved
    a member ask's reply screen to somebody else's venue, which drove the
    next-step URL and prefilled the pay field from that venue's rate card.
    The guard sits above BOTH queries, because the first one would equally
    match a user row whose own email is empty.
    """
    if not (email or "").strip():
        return None
    row = db.execute(text("""
        SELECT v.id, v.venue_name
          FROM users u
          JOIN venues v
            ON v.user_id = u.id
            OR EXISTS (SELECT 1 FROM entity_users eu
                        WHERE eu.entity_type = 'venue'
                          AND eu.entity_id = v.id
                          AND eu.user_id = u.id)
         WHERE LOWER(u.email) = LOWER(:e)
           AND v.deleted_at IS NULL
         ORDER BY v.id ASC LIMIT 1"""), {"e": (email or "").strip()}
    ).mappings().first()
    if row:
        return {"id": row["id"], "name": row["venue_name"]}

    # ── the booking address that is not a login address ──────────────
    #
    # 2026-11-24, the owner: *"i used a new email to send the gig pitch to
    # the venue...so maybe that was the issue...but we should account for
    # that."*
    #
    # A venue's booking inbox is routinely not the address its GigsFill
    # account was opened with -- bookings@ versus a person's own mailbox --
    # so the lookup above misses and every pitch to that address takes the
    # long way round through sign-in, every time.
    #
    # This remembers the answer, and takes it from the VENUE's own prior
    # action rather than inferring an identity: `claimed_venue_id` is
    # written when somebody authenticated as that venue opened a pitch
    # sent to this address and chose that venue for it. That is the venue
    # saying "that inbox is ours". Nothing else writes it, a cold pitch
    # nobody has claimed finds nothing here, and the claim itself is still
    # `check_venue_access`-gated.
    #
    # The `claimed_venue_id IS NOT NULL` line below states the intent and
    # is NOT load-bearing: the `JOIN venues v ON v.id = p.claimed_venue_id`
    # above it already drops a NULL claim, so deleting it is an EQUIVALENT
    # mutant (it survives the suite because there is no observable
    # difference, not because the tests are thin -- 2026-11-24, same note
    # as the `hold_status` guard in `venue_lineup.finalize`). It stays
    # because an unclaimed cold pitch resolving to someone else's venue is
    # the failure here, and a LEFT JOIN added later would make it
    # load-bearing again.
    row = db.execute(text("""
        SELECT v.id, v.venue_name
          FROM showcase_venue_pitches p
          JOIN venues v ON v.id = p.claimed_venue_id
         WHERE LOWER(p.venue_email) = LOWER(:e)
           AND p.claimed_venue_id IS NOT NULL
           AND v.deleted_at IS NULL
         ORDER BY p.id DESC LIMIT 1"""), {"e": (email or "").strip()}
    ).mappings().first()
    return {"id": row["id"], "name": row["venue_name"]} if row else None


def _venue_by_id(db, venue_id):
    """The claimed venue, in `_venue_for_email`'s shape.

    Same `deleted_at IS NULL` rule: a tombstoned venue is nobody's, and a
    hidden one is still its own team's.
    """
    if not venue_id:
        return None
    row = db.execute(
        text("SELECT id, venue_name FROM venues "
             "WHERE id = :v AND deleted_at IS NULL"),
        {"v": int(venue_id)}).mappings().first()
    return {"id": row["id"], "name": row["venue_name"]} if row else None


def _pitch_default_pay(db, venue, artist_id):
    """{line-up: dollars} this venue normally pays, or {} when unknown.

    Empty for a venue with no GigsFill account, which is the common case
    on a cold pitch -- there is no row to read a default from, and a
    guessed figure on a form about money is worse than a blank one. That
    is also why the placeholder it replaces is gone: "350" was a number
    nobody chose.

    Read through `gig_pay.rate_card`, never from `venue_default_fees`
    directly, so a card that is switched off cannot price this.
    """
    if not venue or not venue.get("id"):
        return {}
    from backend.services import gig_pay as _gp
    try:
        flat = db.execute(
            text("SELECT COALESCE(default_pay_dollars, 0) FROM venues "
                 "WHERE id = :v"), {"v": int(venue["id"])}).scalar() or 0
        flat = float(flat)
    except Exception:
        flat = 0.0
    out = {"": flat} if flat > 0 else {}

    try:
        a_type = db.execute(
            text("SELECT artist_type FROM artists WHERE id = :a"),
            {"a": artist_id}).scalar() or ""
        card = _gp.rate_card(db, int(venue["id"])).get(a_type) or {}
    except Exception:
        return out
    for lineup, cents in card.items():
        if cents is None:
            continue
        # `rate_card` keys a single-fee act type under None, which is this
        # act's flat figure and belongs on the "" key, not on a line-up.
        out["" if lineup is None else str(lineup)] = round(float(cents) / 100.0, 2)
    return out


def _pitch_reply_view(db, row):
    from backend.services import venue_pitch

    sc = db.execute(text("SELECT * FROM artist_showcases WHERE id = :i"),
                    {"i": row["showcase_id"]}).mappings().first()
    artist = db.execute(
        text("""SELECT name, artist_type, band_formats FROM artists
                 WHERE id = :a"""),
        {"a": row["artist_id"]}).mappings().first()
    sc = dict(sc) if sc else {}
    # The CLAIM outranks the address. `claimed_venue_id` is the venue that
    # opened this token (or, on a member ask, the one the artist picked out
    # of our own search); the email match is the older question, for a cold
    # pitch nobody has claimed yet, and it answers by guessing which
    # account owns an address. Asking it first is what made the blank-email
    # collision above reachable at all.
    venue = (_venue_by_id(db, row["claimed_venue_id"])
             if row["claimed_venue_id"]
             else _venue_for_email(db, row["venue_email"]))
    return {
        "artist_name": (artist["name"] if artist else None) or "The band",
        "artist_id": row["artist_id"],
        "contact_name": row["contact_name"] or "",
        # What the artist typed in the dialog, which is how the booker
        # knows the email was meant for them.
        "venue_name": row["venue_name"] or "",
        "date_label": venue_pitch._pretty_date(sc.get("target_date"))
                      or (sc.get("window_text") or ""),
        "time_label": venue_pitch.time_range(sc),
        "town": ", ".join(x for x in (sc.get("city"), sc.get("state")) if x),
        "yes_count": row["yes_count"] or 0,
        "maybe_count": row["maybe_count"] or 0,
        # What they already said, so a second visit shows their answer
        # back rather than asking again as though nothing happened.
        # The artist's own message. 2026-12-01: the reply page never showed
        # it, which the COLD path got away with because the venue had just
        # read it in the email they clicked from -- and the new member path
        # did not, because its notification carries a generated sentence.
        # So an artist typed words that reached nobody. Shown on the
        # decision screen now, which also lets a venue coming back to the
        # link a week later re-read what was actually asked.
        "message": row["body"] or "",
        "already": row["reply"] or None,
        "already_note": row["reply_note"] or "",
        "venue": venue,
        # ── the gig form on the YES screen (2026-11-24) ──────────────
        #
        # The owner: *"have the full gig creation fields here so the
        # venue user fills in pay, can edit the times if they want,
        # choose the lineup they want (present the lineups the artist has
        # only), make this complete so when Yes is clicked, the gig is
        # actually created on the site."*
        #
        # The RAW times, not just the pretty label, because the venue is
        # allowed to change them -- and the artist's OWN type and
        # lineups, because offering a venue "Full Band" for a solo act
        # invents a booking neither of them agreed to.
        "date": sc.get("target_date") or "",
        "start_time": sc.get("start_time") or "",
        "end_time": sc.get("end_time") or "",
        "artist_type": (artist["artist_type"] if artist else "") or "",
        "lineups": [x for x in
                    str((artist["band_formats"] if artist else "") or "")
                    .split(",") if x.strip()],
        # What this venue normally pays (2026-11-24, the owner: *"For Pay,
        # default enter their default pay, right now you have suggested
        # text of 350"*). Only ARTISTS have no pay on file in this
        # codebase -- `default_pay_dollars` and the rate card are the
        # VENUE's -- so "their default pay" is the venue's, which is also
        # the only sensible default on a form the venue is filling in.
        #
        # Keyed by line-up because a rate card prices Solo differently
        # from Full Band, and the line-up is chosen on this very screen;
        # "" is the flat fallback for "no preference" and for the five
        # single-fee act types.
        "default_pay": _pitch_default_pay(db, venue, row["artist_id"]),
        # What was already agreed, so a second visit shows it back rather
        # than asking the venue to type their own terms again.
        "agreed": ({
            "pay": row["agreed_pay"],
            "start_time": row["agreed_start_time"] or "",
            "end_time": row["agreed_end_time"] or "",
            "band_formats": row["agreed_band_formats"] or "",
        } if row["agreed_at"] else None),
    }


@router.get("/api/public/showcase-pitch/{token}")
@limiter.limit("120/hour")
def public_pitch_reply_view(token: str, request: Request, db=Depends(get_db)):
    """What the reply page shows. Reads only."""
    return _pitch_reply_view(db, _pitch_by_token(db, token))


@router.post("/api/public/showcase-pitch/{token}")
@limiter.limit("20/hour")
def public_pitch_reply(token: str, request: Request, payload: dict = Body(...),
                       db=Depends(get_db)):
    """Record the venue's answer and tell the artist, now.

    Changing the answer is allowed and re-notifies: somebody who clicked
    the wrong button has no other way back to the band, which is the
    whole complaint this endpoint exists to answer.
    """
    from backend.services import venue_pitch

    row = _pitch_by_token(db, token)
    reply = str(payload.get("reply") or "").strip().lower()
    if reply not in ("yes", "no"):
        raise HTTPException(400, "Answer yes or no")
    note = str(payload.get("note") or "").strip()[:2000]

    # A YES from a SUSPENDED venue is a promise GigsFill cannot keep.
    #
    # 2026-12-01, found on the dive, and the sequence is the realistic one:
    # the ask goes out while the venue is active (`/api/venues/public`
    # already hides a suspended venue from the artist's search), its card
    # then fails three times, and it presses Approve. This endpoint would
    # record the yes and `notify_artist_of_reply` would mail the act *"they
    # said yes"* -- and the very next step, `venue_pitch_confirm`, refuses
    # with the suspension. The act has been told yes about a night that
    # cannot be created.
    #
    # Only on a YES, and only for a CLAIMED pitch. A no must stay open for
    # the reason the UNGATED list gives: declining strands nobody, while a
    # venue that cannot decline is a venue that never answers. A cold pitch
    # has no venue to ask about -- an email is not an identity.
    if reply == "yes" and row["claimed_venue_id"]:
        from backend.services.venue_suspension import block_if_suspended
        block_if_suspended(db, int(row["claimed_venue_id"]),
                           action="say yes to this night")

    # Changing the answer is allowed on purpose (see above) -- right up
    # until the night exists. Past that a NO is not a correction, it is a
    # cancellation, and this endpoint cannot do one: the gig, its slot and
    # the live offer to the act would all stand while
    # `notify_artist_of_reply` mailed them that the venue had passed. The
    # act would be told no about a date it is holding an offer for.
    #
    # 2026-12-01, found on the dive. The member ask makes it reachable in
    # one click: the Activity Center keeps its Approve / Not-this-one pair
    # until the ask is answered, and nothing used to clear it when the
    # answer came from the email instead.
    if reply == "no":
        _booked = db.execute(text(
            "SELECT gig_id FROM artist_showcases WHERE id = :i"),
            {"i": row["showcase_id"]}).scalar()
        if _booked:
            raise HTTPException(
                409, "This night is already on your calendar, so passing on "
                     "it here would leave the act holding an offer for it. "
                     "Cancel the gig from your calendar instead.")

    # ── the gig form, on a YES ───────────────────────────────────────
    #
    # The owner chose "collect terms first, then send the yes", so the
    # terms are validated BEFORE the answer is recorded: a refusal has to
    # leave the venue on their own form with what they typed, not having
    # already told the artist yes with no terms attached.
    #
    # Only when the form was shown, which is only to a venue answering
    # yes for the first time. Changing an answer, or a NO, carries no
    # terms and must not wipe any already agreed.
    terms = None
    if reply == "yes" and "pay" in payload:
        try:
            terms = venue_pitch.agree_terms(
                db, dict(row), pay=payload.get("pay"),
                start_time=payload.get("start_time"),
                end_time=payload.get("end_time"),
                band_formats=payload.get("band_formats"))
        except venue_pitch.TermsRefused as e:
            raise HTTPException(400, str(e))

    # Whether this says anything the artist does not already know. A
    # booker who taps YES, loses the page and taps it again from the email
    # has told them nothing new, and the rate limit would allow twenty of
    # those an hour -- mail that repeats itself is how an artist learns to
    # ignore it. A changed note counts, because that is the venue talking.
    is_news = (reply != (row["reply"] or "")
               or note != (row["reply_note"] or ""))

    db.execute(text("""UPDATE showcase_venue_pitches
                          SET reply = :r, replied_at = CURRENT_TIMESTAMP,
                              reply_note = NULLIF(:n, '')
                        WHERE reply_token = :t"""),
               {"r": reply, "n": note, "t": row["reply_token"]})
    db.commit()

    # The agreed night lands on the artist's own calendar before the mail
    # goes, so the email and the calendar cannot disagree about it. A
    # failure here must not lose the answer already committed above.
    if terms:
        try:
            venue_pitch.write_pending_gig(db, dict(row), terms)
        except Exception as err:
            logger.warning("[VenuePitch] terms agreed but the artist's "
                           "calendar row was not updated (pitch %s): %s",
                           row["id"], err)

    # The artist hears within seconds, which is the point. A failure here
    # must not lose the answer that is already committed above.
    if is_news:
        try:
            # RE-READ: `row` was loaded before the terms were stored, so
            # mailing from it would send an email with no pay figure on
            # the one path where a figure was just agreed.
            venue_pitch.notify_artist_of_reply(
                db, dict(_pitch_by_token(db, token)), reply, note)
        except Exception as err:
            logger.warning("[VenuePitch] reply recorded but artist not mailed "
                           "(pitch %s): %s", row["id"], err)
    else:
        logger.info("[VenuePitch] pitch %s answered %s again; the artist was "
                    "not mailed twice", row["id"], reply)

    # A yes taken back takes the venue's name off the act's calendar with
    # it. `write_pending_gig` put it there and nothing reversed it, so the
    # act was emailed "they passed" while their own calendar still said the
    # night was at that room -- and a calendar is what somebody drives to.
    if reply == "no" and (row["reply"] or "") == "yes":
        venue_pitch.clear_pending_gig(db, dict(row))

    # The ask is answered, so its buttons come off the whole venue team's
    # Activity Center -- not just the row of whoever pressed one, and not
    # only when the answer arrives through the in-app button.
    venue_pitch.clear_ask_notifications(db, row["reply_token"])

    view = _pitch_reply_view(db, _pitch_by_token(db, token))
    if reply == "no":
        view["next"] = None
    elif view["venue"]:
        view["next"] = {
            "kind": "venue",
            # The token rides along: without it the venue lands on their
            # calendar with no idea which night they just said yes to,
            # which is the half-loop this whole change exists to close.
            "url": (f"/app/venue-create-gigs.html"
                    f"?venue_id={view['venue']['id']}"
                    f"&pitch={row['reply_token']}"),
            "label": "Open " + (view["venue"]["name"] or "your venue"),
        }
    else:
        # The pitch token rides along so the next pass can pick this
        # thread back up on the other side of signup.
        view["next"] = {
            "kind": "signup",
            "url": f"/app/signup-new.html?role=venue&pitch={row['reply_token']}",
            "label": "Set up your venue on GigsFill",
        }
    return view


@router.get("/api/venues/{venue_id}/showcase-pitch/{token}")
def venue_pitch_proposal(venue_id: int, token: str,
                         user=Depends(get_current_user), db=Depends(get_db)):
    """The confirm screen: the night as the act asked for it, and whether
    this venue is ready to offer it."""
    from backend.utils import check_venue_access
    from backend.services import showcase_booking as sb

    check_venue_access(db, venue_id, user.id)
    try:
        return sb.proposal(db, venue_id, token, user_id=user.id)
    except sb.ConfirmRefused as e:
        raise HTTPException(e.status, e.message)


@router.get("/api/venues/{venue_id}/showcase-pitches/pending")
def venue_pending_pitches(venue_id: int, user=Depends(get_current_user),
                          db=Depends(get_db)):
    """Nights this venue said yes to and has not put on its calendar.

    2026-11-24, the owner: *"i chose Venue Demo, it took me to the
    calendar and that's it. so, i don't see the gig, or anything."*

    The `?pitch=` link was the only route to an agreed night, so one
    dismissed dialog -- or one browser that ate it -- left the venue with
    nothing to click and the artist waiting. This is the standing route:
    the calendar banner reads it on every load.
    """
    from backend.services import showcase_booking as sb
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)
    return {"pending": sb.pending_for_venue(db, venue_id)}


@router.post("/api/venues/{venue_id}/showcase-pitch/{token}/confirm")
@limiter.limit("30/hour")
def venue_pitch_confirm(venue_id: int, token: str, request: Request,
                        payload: dict = Body(...),
                        user=Depends(get_current_user), db=Depends(get_db)):
    """Create the night and offer it to the act.

    Rate limited because each call can create a gig and send an email.
    """
    from backend.utils import check_venue_access
    from backend.services import showcase_booking as sb

    check_venue_access(db, venue_id, user.id)
    # 2026-12-01, found on the dive. This creates a gig and offers the slot
    # -- an obligation to pay -- and had no suspension gate, so a venue
    # whose card has failed three times could approve a showcase ask and
    # commit GigsFill to a payout it has already proved it cannot collect.
    # CLAUDE.md's rule: *"When adding an endpoint that commits a venue to
    # paying, add the gate and add it to GATED in that test."* This one
    # predates the rule's sweep, which only covered `routes/gigs.py`.
    from backend.services.venue_suspension import block_if_suspended
    block_if_suspended(db, venue_id, action="put this night on your calendar")
    try:
        return sb.confirm(db, venue_id, token, user,
                          pay=payload.get("pay"),
                          start_time=payload.get("start_time"),
                          end_time=payload.get("end_time"),
                          date=payload.get("date"))
    except sb.ConfirmRefused as e:
        raise HTTPException(e.status, e.message)


@router.get("/api/public/showcase-unsubscribe")
@limiter.limit("60/hour")
def public_unsubscribe(request: Request, t: str = None, db=Depends(get_db)):
    """One-click unsubscribe from an artist's list.

    The token is signed, so this cannot be used to unsubscribe somebody
    else out of spite, and it never expires — an opt-out link that has
    expired is a spam complaint instead of an opt-out.

    Always answers the same way whether or not the address was on the
    list: this endpoint is public, and a different answer would turn it
    into a way to ask who an artist has.
    """
    from backend.services.artist_blast import read_unsubscribe_token
    artist_id, email = read_unsubscribe_token(t)
    if artist_id and email:
        contacts.unsubscribe(db, artist_id, email, reason="link")
    return {"success": True,
            "message": "You're unsubscribed. You won't hear from this artist again."}


@router.post("/api/showcases/{showcase_id}/blast")
@limiter.limit("6/hour")
def blast_showcase(showcase_id: int, request: Request, payload: dict = Body(...),
                   user=Depends(get_current_user), db=Depends(get_db)):
    """Email the artist's own list the "are you coming?" ask.

    The limits and the reasoning live in services/artist_blast.py; what
    matters here is that a limit comes back as a sentence the artist can
    act on, not a 500.
    """
    from backend.services import artist_blast

    artist_id, _row = _owned_showcase(db, showcase_id, user)
    try:
        ids = payload.get("contact_ids")
        return artist_blast.send_blast(
            db, artist_id, showcase_id,
            message=payload.get("message") or "",
            subject=payload.get("subject"),
            contact_ids=(list(ids) if isinstance(ids, list) else None))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/api/showcases/{showcase_id}/announce-preview")
def announce_preview(showcase_id: int, user=Depends(get_current_user),
                     db=Depends(get_db)):
    """Who "We Got A Venue" would tell, by name, before it is pressed.

    2026-11-24, the owner: *"who does this message go out to? we need to
    be clear, i think we should list all the people that responded and
    will receive this message"*.

    Both pools in ONE payload, so toggling between them cannot re-fetch a
    list that disagrees with the count beside it, and each person carries
    their answer and -- if they cannot be mailed -- the reason, rather
    than being left out of a list that claims to be everyone.
    """
    from backend.services import venue_pitch

    artist_id, row = _owned_showcase(db, showcase_id, user)
    out = {"artist_id": artist_id}
    for aud in venue_pitch.ANNOUNCE_AUDIENCES:
        pool = venue_pitch.announce_recipients(db, artist_id, showcase_id, aud)
        mailable = venue_pitch.announce_mailable(pool)
        out[aud] = {
            "people": pool,
            "count": len(mailable),
            "blocked": len(pool) - len(mailable),
            "refusal": venue_pitch.check_announce_allowed(
                db, artist_id, len(mailable)),
        }
    return out


@router.get("/api/showcases/{showcase_id}/blast-preview")
def blast_preview(showcase_id: int, user=Depends(get_current_user),
                  db=Depends(get_db)):
    """Who it would go to, and what stands in the way — before sending.

    An artist pressing send on an email to 300 people should know the
    number first.
    """
    from backend.services import artist_blast

    artist_id, row = _owned_showcase(db, showcase_id, user)
    people = contacts.mailable_contacts(db, artist_id)
    blocked = artist_blast.check_allowed(db, artist_id, len(people))
    return {
        # Whose list this is. `_owned_showcase` resolved it from the
        # showcase row itself, which is the only authority that cannot be
        # wrong here, so the dialog scopes its own writes to this rather
        # than letting /api/artist/contacts guess a different artist.
        "artist_id": artist_id,
        "recipients": len(people),
        "total_contacts": contacts.count_contacts(db, artist_id),
        "sent_today": artist_blast.sent_today(db, artist_id),
        "daily_limit": artist_blast.MAX_PER_DAY,
        # What send_blast would use if the artist leaves the box empty, so
        # the placeholder is the real subject and not a paraphrase of it.
        "default_subject": artist_blast.default_subject(
            db.execute(text("SELECT name FROM artists WHERE id = :a"),
                       {"a": artist_id}).scalar() or "The band"),
        "blocked": blocked,
        # Whether that block is one the artist can clear from inside the
        # dialog. An empty list is: the dialog has a paste box, and
        # refusing to open it is refusing to show the only thing that
        # fixes it. A rate limit is not -- nothing typed in there makes
        # the clock run faster -- so that one still stops at the door.
        "blocked_fixable": bool(blocked) and blocked == artist_blast.EMPTY_LIST,
        # What was said last time, so "email my list" does not ask the
        # artist to write the same thing twice. Falls back to the pitch
        # they wrote when they created the showcase.
        "last_message": db.execute(
            text("""SELECT body FROM artist_blasts
                     WHERE artist_id = :a AND showcase_id = :s AND body != ''
                     ORDER BY id DESC LIMIT 1"""),
            {"a": artist_id, "s": showcase_id}).scalar()
            or (row["pitch"] if "pitch" in row.keys() else None) or "",
        "last_subject": db.execute(
            text("""SELECT subject FROM artist_blasts
                     WHERE artist_id = :a AND showcase_id = :s
                     ORDER BY id DESC LIMIT 1"""),
            {"a": artist_id, "s": showcase_id}).scalar() or "",
        "history": [dict(r) for r in db.execute(
            text("""SELECT id, subject, recipient_count, sent_count,
                           failed_count, sent_at
                      FROM artist_blasts
                     WHERE artist_id = :a AND showcase_id = :s
                     ORDER BY id DESC LIMIT 10"""),
            {"a": artist_id, "s": showcase_id}).mappings().all()],
        # WHO it went to last time. null = everyone, which is not the
        # same as a list that happens to name everybody: a list that has
        # grown since must come back offering the new people too.
        # Intersected with the mailable list on the way out as well as on
        # the way in, so an address that unsubscribed since cannot come
        # back pre-ticked.
        "last_recipient_ids": _last_recipient_ids(db, artist_id, showcase_id,
                                                  people),
        # The list itself, so the picker does not need a second request
        # and cannot show a different set from the one being counted.
        "contacts": [{"id": p["id"], "email": p["email"],
                      "name": p.get("name") or ""} for p in people],
    }


def _last_recipient_ids(db, artist_id, showcase_id, mailable):
    """The ids picked on the last send of THIS showcase, or None for
    "everyone". Anything no longer mailable is dropped."""
    raw = db.execute(
        text("""SELECT recipient_ids FROM artist_blasts
                 WHERE artist_id = :a AND showcase_id = :s
                 ORDER BY id DESC LIMIT 1"""),
        {"a": artist_id, "s": showcase_id}).scalar()
    if not raw:
        return None
    try:
        ids = set(int(i) for i in json.loads(raw))
    except (ValueError, TypeError):
        return None
    live = [p["id"] for p in mailable if p["id"] in ids]
    # Everybody picked has since gone. Offering an empty picker would be
    # a dialog with nothing to send to; "everyone" is the honest default.
    return live or None


# ─── public: the artist's own calendar ───────────────────────────────────
#
# 2026-11-21, the owner: *"artist public calendar, show if a gig is a
# showcase... when hovered or clicked on, show whocount tally, on gig modal
# allow random people to enter name email and choose yes/maybe/no"*.
#
# This REVERSES part of a decision from 2026-11-11, and the reversal is
# deliberate and scoped. That day unconfirmed showcases came OFF the
# city-wide public calendar and the tally stayed off the public page, for
# one reason: *who would be looking*. A stranger browsing a town either
# pads the headcount an artist carries to a venue or reads an advert for a
# gig that may never happen.
#
# What has changed is not that reasoning but where it applies. These two
# endpoints are reachable only from ONE artist's own public page, which a
# visitor arrives at from a link that artist handed out -- someone who came
# looking for this band, not someone browsing a map. The city-wide calendar
# still excludes unconfirmed showcases, and nothing here is reachable from
# it.
#
# The padding objection is answered rather than ignored: a reply from here
# is written `source='public'` BY THE ENDPOINT, and `_tally` keeps the two
# apart for good, so the artist shows a venue "40 from my list, 12 from the
# public page" rather than one figure a stranger can inflate.

def _showcase_for_public_gig(db, artist_id, external_gig_id):
    """The showcase on one of this artist's calendar gigs, or None.

    Scoped by BOTH ids, and the artist id comes from the URL the visitor is
    already on. External gig ids are sequential and guessable, so without
    the artist in the predicate this would be a way to walk every artist's
    showcases from any artist's page.
    """
    return db.execute(
        text("""SELECT s.* FROM artist_showcases s
                  JOIN artist_external_gigs e
                    ON e.id = s.external_gig_id AND e.artist_id = s.artist_id
                 WHERE s.external_gig_id = :e AND s.artist_id = :a
                   AND s.status != 'cancelled'
                 ORDER BY s.id DESC LIMIT 1"""),
        {"e": external_gig_id, "a": artist_id}).mappings().first()


def _public_gig_showcase_payload(db, row):
    """What a visitor to the artist's page may see about a showcase.

    `_public_view` plus the split, minus nothing: it already omits who
    replied, because the people on an artist's list are not public and a
    page that showed them would be a mailing list anyone could scrape.
    That holds here too -- this returns COUNTS, never a name or an address.
    """
    t = _tally(db, row["id"])
    out = _public_view(db, row)
    # `_public_view` serves the showcase's OWN page, which is reached by
    # the slug and so may as well name it. Here the visitor arrived at the
    # artist's profile, and the share link is the artist's to hand out --
    # republishing it to every passer-by makes a channel they chose to
    # distribute into one anybody can forward. The feed leaves it out for
    # the same reason, and the two public surfaces must not disagree.
    #
    # Nothing here needs it: the reply door is gig-scoped, under
    # /api/public/artists/<id>/gigs/<gid>/rsvp.
    out.pop("slug", None)
    out.pop("share_url", None)
    out["tally"] = {
        a: {"replies": t[a]["replies"], "heads": t[a]["heads"]}
        for a in ANSWERS
    }
    out["tally"]["total_replies"] = t["total_replies"]
    # The split, so the page can show what the artist can defend. Public
    # walk-ups are named as such on the artist's own surfaces; a visitor
    # does not need the breakdown, but it costs nothing and showing it is
    # more honest than a single number that hides where it came from.
    out["from_list"] = t["by_source"]["list"]
    out["from_public"] = t["by_source"]["public"]
    out["external_gig_id"] = row["external_gig_id"]
    return out


@router.get("/api/public/artists/{artist_id}/gigs/{external_gig_id}/showcase")
@limiter.limit("240/hour")
def public_gig_showcase(artist_id: int, external_gig_id: int,
                        request: Request, db=Depends(get_db)):
    """Is this date a showcase, and how many have said yes?

    `{"showcase": null}` when it is not, because every bubble on the
    calendar asks and most are ordinary gigs -- the caller is asking a
    question, not fetching a thing it believes exists.
    """
    row = _showcase_for_public_gig(db, artist_id, external_gig_id)
    if not row:
        return {"showcase": None}
    return {"showcase": _public_gig_showcase_payload(db, row)}


@router.post("/api/public/artists/{artist_id}/gigs/{external_gig_id}/rsvp")
@limiter.limit("20/hour")
def public_gig_rsvp(artist_id: int, external_gig_id: int, request: Request,
                    payload: dict = Body(...), db=Depends(get_db)):
    """A walk-up reply, from the artist's own public calendar.

    Its own endpoint rather than a `source` field on `public_rsvp`, and
    that is the whole design: the source is what keeps the artist's number
    defensible, so it must be decided by WHICH DOOR the reply came through
    and never by what the request says about itself. A client-supplied
    `source` is a claim the client makes, and this one would be worth
    lying about.

    Everything else -- the answer vocabulary, one row per person,
    changing your mind, the party size, joining the artist's list, the
    deadline being advisory -- is `public_rsvp`'s, by delegation. A second
    copy of those rules is how a reply comes to be counted on one surface
    and not the other.
    """
    row = _showcase_for_public_gig(db, artist_id, external_gig_id)
    if not row:
        raise HTTPException(404, "This date isn't taking replies")

    # Whether this person is NEW has to be decided before delegating,
    # because `public_rsvp` upserts: afterwards there is a row either way
    # and no way to tell which. The column defaults to 'list', so a
    # post-hoc `WHERE source IS NULL` would match nothing and every
    # walk-up would be filed as somebody the artist had asked -- the exact
    # inflation the split exists to prevent.
    #
    # Someone the artist DID ask keeps their 'list' source when they
    # happen to answer here: they do not become a stranger by using a
    # different page, and re-filing them would quietly shrink the number
    # the artist can defend.
    email = contacts.normalise_email(payload.get("email")) or ""
    was_known = bool(email) and bool(db.execute(
        text("""SELECT 1 FROM showcase_rsvps
                 WHERE showcase_id = :s AND email = :e"""),
        {"s": row["id"], "e": email}).first())

    out = public_rsvp(slug=row["slug"], request=request, payload=payload,
                      db=db)

    if email and not was_known:
        db.execute(
            text("""UPDATE showcase_rsvps SET source = 'public'
                     WHERE showcase_id = :s AND email = :e"""),
            {"s": row["id"], "e": email})
        db.commit()
    fresh = _showcase_for_public_gig(db, artist_id, external_gig_id)
    out["showcase"] = _public_gig_showcase_payload(db, fresh) if fresh else None
    return out
