"""The venue's running record of one artist: what they typed, and what happened.

2026-12-22, the owner: *"do we have a place where venue user can keep track
of notes about artist? ... a specific text box area where the user can just
keep a running notepad going with notes about artist. if they cancel a gig,
pain to deal with etc? ... auto fill info in here that we track in the site,
like messages, etc, if they cancel a gig we should auto add a line so user
see it, date and note"*.

Two halves, and the split is the whole design.

**The venue's own notes are ROWS** (`venue_artist_notes`), a dated log rather
than one overwritable box, for the reason `venue_prospect_notes` is a log:
working with an act is a sequence of things that happened and a single field
means each one erases the last.

**The site's own lines are DERIVED, never written.** Nothing in this module
inserts an "auto note" at the moment of an event, and that is deliberate:

  * A written copy starts at the deploy. Derived, the record reaches back to
    the first gig this venue ever booked — which is the half that makes the
    screen worth opening on day one.
  * A written copy needs a write at every site. Cancellation alone has FOUR
    (`cancel_gig` twice, `cancel_slot`, `delete_gig_with_slots`) plus the
    contract-hold lapse, and this repo's own note on them is that they are
    "easy to fix one and miss others" — a missed one is a silent gap in a
    reliability record, which is worse than no record.
  * A written copy can contradict its source. A derived line cannot: it IS
    the source.

So a caller gets one merged, chronological list and cannot tell from the
shape which half a line came from — only from `kind`, which the screen must
show in WORDS, because the owner is colour-blind and "the site said this" vs
"I wrote this" is the one distinction on this screen that must survive
without hue.

**Every sentence here is about a real act's reliability, so attribution is
load-bearing.** `gig_cancelled_artists` records both directions on purpose
(the venue-cancels branch writes it so the re-blast does not reach the act
just removed), so reading it as "they cancelled" would print a false mark
against an act for a night the venue itself called off. `cancelled_by` was
added the same day for that reason, and a row from before it says the
neutral thing rather than the likely one — a guess here is an accusation.

Each source is fetched in its own try. A source that fails costs ONE kind of
line; an exception that escaped would empty the screen, and an empty record
tells the venue this act has no history with them, which is the same class
of accurate-sounding falsehood.

**Every line can be edited and deleted, including the derived ones**
(2026-12-22, the owner: *"just always have an Edit and Delete button even on
the auto derived entries"*), and what those two words MEAN differs by half:

  * A note the venue typed is edited and deleted in place -- it is theirs.
  * A derived line has no row of its own to rewrite, so **Edit attaches the
    venue's own words to it** (a `venue_artist_notes` row carrying
    `source_key`). The site's sentence is a fact and stays; the venue's note
    sits under it. Letting the sentence itself be overwritten would let the
    record contradict the tables it is read from, which is the one failure
    deriving it was meant to rule out -- and on the line that carries the
    ACT's own words (a message, a preferred request) it would be rewriting
    something the venue did not say.
  * **Delete hides the LINE**, per (venue, artist), via
    `venue_artist_log_hides`. There is no source row it would be safe to
    remove: the night really was cancelled, the review really was left, and
    dropping the booking row to tidy a notepad is not a trade worth making.
    Hiding is REVERSIBLE and the count is reported, because this is a
    reliability record -- a venue that buried four cancellations and forgot
    is worse served than one that could not bury them.

Every entry therefore carries a stable `key`, which is the handle both of
those write paths use. A key must survive a rebuild of the screen, so it is
the SOURCE ROW's id and never the position in the list.
"""
from __future__ import annotations

import logging

from sqlalchemy import text

logger = logging.getLogger("gigsfill.venue_artist_log")

# How many of each automatic source to fold in. A notepad swamped by two
# hundred message lines is not a notepad; the venue's OWN notes are never
# capped, because those are the thing the screen is for.
MESSAGE_LIMIT = 40
EVENT_LIMIT = 200

# Public: what the screen prints for a cancellation it cannot attribute.
# Spelled once, because three call sites quoting it differently is how a
# neutral line becomes an accusation in one of them.
UNATTRIBUTED_CANCEL = "Came off this night"


def _rows(db, sql, params):
    return db.execute(text(sql), params).mappings().all()


def _trim(s, n=240):
    s = (s or "").strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _day(value):
    """The date part of a stored timestamp or date, as YYYY-MM-DD."""
    return str(value or "")[:10] or None


def _key(source, ident):
    """The stable handle for one line: `cancellation:12`.

    Built from the SOURCE ROW's id, never from the line's position, because
    both writers that use it (the attached note and the hide) outlive the
    render that produced it -- a positional key would silently re-aim at
    whatever moved into that slot. A source whose row has no id of its own
    keys on the thing it is one-per: a booking on its gig, the relationship
    on its roster row.
    """
    return f"{source}:{ident}"


# ── the venue's own notes ────────────────────────────────────────────────
def _typed_notes(db, venue_id, artist_id):
    out = []
    for r in _rows(db, """
        -- `users` has first_name / last_name and NO `name` column; a
        -- `u.name` here parses, passes review and 500s in production.
        SELECT n.id, n.note_date, n.body, n.created_at, n.updated_at,
               n.source_key,
               TRIM(COALESCE(u.first_name, '') || ' ' || COALESCE(u.last_name, ''))
                   AS author_name,
               u.email AS author_email
        FROM venue_artist_notes n
        LEFT JOIN users u ON u.id = n.author_user_id
        WHERE n.venue_id = :vid AND n.artist_id = :aid
        ORDER BY n.id DESC
    """, {"vid": venue_id, "aid": artist_id}):
        if (r["source_key"] or "").strip():
            # Attached to a derived line. It is folded INTO that line by
            # `_attach_notes` rather than listed on its own, or the screen
            # would show the venue's comment twice: once under the event it
            # is about and once as a free-standing note with no context.
            continue
        out.append({
            "kind": "note",
            "source": "note",
            "key": _key("note", r["id"]),
            "note_id": r["id"],
            "date": _day(r["note_date"]) or _day(r["created_at"]),
            "at": str(r["created_at"] or ""),
            "title": "",
            "body": r["body"] or "",
            # A venue is a team, so "showed up late" is worth more when the
            # reader knows which of them wrote it. The email is the fallback
            # because `users.name` is not always filled in.
            "author": (r["author_name"] or r["author_email"] or "").strip(),
            "edited": bool(r["updated_at"]),
        })
    return out


def _gig_notes(db, venue_id, artist_id):
    """The per-NIGHT notes that already existed (`venue_gig_notes`).

    Folded in read-only: they are notes this venue wrote about this act, so
    leaving them out would make the one screen headed "everything about this
    act" the only place they are not. They stay editable where they live, in
    My Artists -> Past Gigs, rather than gaining a second editor here that
    could disagree with the first.
    """
    out = []
    for r in _rows(db, """
        SELECT vgn.gig_id, vgn.notes, vgn.updated_at, g.date AS gig_date
        FROM venue_gig_notes vgn
        LEFT JOIN gigs g ON g.id = vgn.gig_id
        WHERE vgn.venue_id = :vid AND vgn.artist_id = :aid
          AND COALESCE(vgn.notes, '') != ''
    """, {"vid": venue_id, "aid": artist_id}):
        out.append({
            "kind": "note",
            "source": "gig_note",
            # Edited and deleted through the per-night endpoint that already
            # owns this row, so the two screens cannot disagree about it.
            "key": _key("gig_note", r["gig_id"]),
            "gig_id": r["gig_id"],
            "date": _day(r["gig_date"]) or _day(r["updated_at"]),
            "at": str(r["updated_at"] or ""),
            "title": "Your note on this night",
            "body": r["notes"] or "",
        })
    return out


# ── what happened ───────────────────────────────────────────────────────
def _cancellations(db, venue_id, artist_id):
    """Who came off which night, and — where it is known — who ended it."""
    out = []
    for r in _rows(db, """
        SELECT gca.id, gca.gig_id, gca.cancelled_at, gca.cancelled_by,
               g.date AS gig_date, g.title
        FROM gig_cancelled_artists gca
        JOIN gigs g ON g.id = gca.gig_id
        WHERE g.venue_id = :vid AND gca.artist_id = :aid
        ORDER BY gca.id DESC
    """, {"vid": venue_id, "aid": artist_id}):
        by = (r["cancelled_by"] or "").lower()
        if by == "artist":
            title = "They cancelled this booking"
        elif by == "venue":
            title = "You cancelled this booking"
        elif by == "expired":
            title = "Contract hold expired — they never signed"
        else:
            # Pre-2026-12-22 row. Say the thing that is true of every
            # value the column could have held.
            title = UNATTRIBUTED_CANCEL
        out.append({
            "kind": "event",
            "source": "cancellation",
            "key": _key("cancellation", r["id"]),
            "gig_id": r["gig_id"],
            # Dated by when the cancellation happened, not by the night: the
            # question this log answers is "when did they do that", and a
            # cancellation three weeks out and one the morning of the show
            # are very different facts about an act.
            "date": _day(r["cancelled_at"]) or _day(r["gig_date"]),
            "at": str(r["cancelled_at"] or ""),
            "title": title,
            "body": _gig_label(r["gig_date"], r["title"]),
        })
    return out


def _gig_label(gig_date, title):
    d = _day(gig_date) or ""
    t = (title or "").strip()
    return f"Gig of {d}" + (f" — {t}" if t else "") if d else t


def _bookings(db, venue_id, artist_id, cancelled_gig_ids):
    """Nights this act was actually on.

    The same four-way linkage `get_artist_past_gigs_at_venue` uses, so a
    booking whose slot row was later cleared still counts. Gigs already
    reported as a cancellation are skipped rather than listed twice — the
    cancellation line names the night itself.

    Played or still to come is decided on the VENUE's clock, never the
    droplet's: `gigs.date` is venue-local naive and this process runs in
    UTC, so from about 4pm Pacific `date.today()` reports tomorrow and
    tonight's gig would read as already played. One venue's rows, so bind
    `VenueClock.today` — and fall back to printing the neutral
    "Booked" rather than guessing, since a wrong tense on a reliability
    record is the kind of accurate-sounding falsehood this module exists
    to avoid.
    """
    try:
        from backend.services.venue_clock import VenueClock
        today = VenueClock(db=db).today(venue_id)
        today = str(today)[:10] if today else None
    except Exception as e:  # pragma: no cover - defensive
        logger.warning("venue_artist_log clock failed v=%s: %s", venue_id, e)
        today = None
    out = []
    for r in _rows(db, """
        SELECT DISTINCT g.id AS gig_id, g.date, g.title, g.status AS gig_status
        FROM gigs g
        WHERE g.venue_id = :vid
          AND (
            EXISTS (SELECT 1 FROM gig_slots gs
                     WHERE gs.gig_id = g.id AND gs.artist_id = :aid)
            OR g.artist_id = :aid
            OR EXISTS (SELECT 1 FROM gig_contracts gc
                        WHERE gc.gig_id = g.id AND gc.artist_id = :aid)
            OR EXISTS (SELECT 1 FROM transactions t
                        WHERE t.gig_id = g.id AND t.artist_id = :aid)
          )
        ORDER BY date(g.date) DESC
    """, {"vid": venue_id, "aid": artist_id}):
        if r["gig_id"] in cancelled_gig_ids:
            continue
        day = _day(r["date"])
        if (r["gig_status"] or "").lower() == "cancelled":
            # The night itself was called off and no per-artist
            # cancellation row survived to say by whom. Neutral, for the
            # same reason an unattributed row is.
            title = "This night was cancelled"
        elif today and day and day < today:
            title = "Played at your venue"
        else:
            title = "Booked at your venue"
        out.append({
            "kind": "event",
            "source": "booking",
            "key": _key("booking", r["gig_id"]),
            "gig_id": r["gig_id"],
            "date": day,
            "at": "",
            "title": title,
            "body": _gig_label(r["date"], r["title"]),
        })
    return out


def _declines(db, venue_id, artist_id):
    """"Can't play this one" — an answer, not a silence."""
    out = []
    for r in _rows(db, """
        SELECT d.gig_id, d.created_at, g.date AS gig_date, g.title
        FROM gig_artist_declines d
        JOIN gigs g ON g.id = d.gig_id
        WHERE g.venue_id = :vid AND d.artist_id = :aid
    """, {"vid": venue_id, "aid": artist_id}):
        out.append({
            "kind": "event",
            "source": "decline",
            # One decline per (gig, artist) and the screen is already scoped
            # to the artist, so the gig is the stable handle.
            "key": _key("decline", r["gig_id"]),
            "gig_id": r["gig_id"],
            "date": _day(r["created_at"]) or _day(r["gig_date"]),
            "at": str(r["created_at"] or ""),
            "title": "They said they could not play this night",
            "body": _gig_label(r["gig_date"], r["title"]),
        })
    return out


def _offers(db, venue_id, artist_id):
    """Offers this venue sent, and what came back.

    Dated by the SEND, because a declined offer has no timestamp of its own
    (`gig_waitlist` carries `offer_declined` as a flag) and inventing one
    would put a made-up date on the screen. One line per offer, its outcome
    in the title.
    """
    out = []
    for r in _rows(db, """
        SELECT wl.id, wl.gig_id, wl.offer_sent_at, wl.offer_declined,
               wl.decline_reason, g.date AS gig_date, g.title
        FROM gig_waitlist wl
        JOIN gigs g ON g.id = wl.gig_id
        WHERE g.venue_id = :vid AND wl.artist_id = :aid
          AND COALESCE(wl.offer_sent, 0) = 1
    """, {"vid": venue_id, "aid": artist_id}):
        declined = bool(r["offer_declined"])
        title = ("They turned down this offer" if declined
                 else "You offered them this night")
        body = _gig_label(r["gig_date"], r["title"])
        if declined and (r["decline_reason"] or "").strip():
            body = f"{body} — {_trim(r['decline_reason'], 160)}" if body \
                else _trim(r["decline_reason"], 160)
        out.append({
            "kind": "event",
            "source": "offer",
            "key": _key("offer", r["id"]),
            "gig_id": r["gig_id"],
            "date": _day(r["offer_sent_at"]) or _day(r["gig_date"]),
            "at": str(r["offer_sent_at"] or ""),
            "title": title,
            "body": body,
        })
    return out


def _messages(db, venue_id, artist_id):
    """Both message tables. See the note in CLAUDE.md: `gig_messages` is the
    per-booking thread and `venue_artist_messages` the pre-booking pair
    thread, and both feed the unread badge — so reading only one of them
    would make the record disagree with the badge."""
    out = []
    for r in _rows(db, """
        SELECT id, sender_type, sender_name, body, created_at
        FROM venue_artist_messages
        WHERE venue_id = :vid AND artist_id = :aid
        ORDER BY id DESC LIMIT :lim
    """, {"vid": venue_id, "aid": artist_id, "lim": MESSAGE_LIMIT}):
        who = "They wrote" if (r["sender_type"] or "") == "artist" else "You wrote"
        out.append({
            "kind": "event",
            "source": "message",
            "key": _key("vamsg", r["id"]),
            "date": _day(r["created_at"]),
            "at": str(r["created_at"] or ""),
            "title": who,
            "body": _trim(r["body"]),
            "sender": (r["sender_name"] or "").strip(),
        })
    for r in _rows(db, """
        SELECT m.id, m.gig_id, m.sender_type, m.sender_name, m.body, m.created_at,
               g.date AS gig_date
        FROM gig_messages m
        JOIN gigs g ON g.id = m.gig_id
        WHERE g.venue_id = :vid
          AND (m.target_artist_id = :aid
               OR (m.target_artist_id IS NULL AND (
                     g.artist_id = :aid
                     OR EXISTS (SELECT 1 FROM gig_slots gs
                                 WHERE gs.gig_id = g.id AND gs.artist_id = :aid))))
        ORDER BY m.id DESC LIMIT :lim
    """, {"vid": venue_id, "aid": artist_id, "lim": MESSAGE_LIMIT}):
        who = "They wrote" if (r["sender_type"] or "") == "artist" else "You wrote"
        out.append({
            "kind": "event",
            "source": "message",
            "key": _key("gigmsg", r["id"]),
            "gig_id": r["gig_id"],
            "date": _day(r["created_at"]),
            "at": str(r["created_at"] or ""),
            "title": f"{who} about the gig of {_day(r['gig_date'])}",
            "body": _trim(r["body"]),
            "sender": (r["sender_name"] or "").strip(),
        })
    return out


def _reviews(db, venue_id, artist_id):
    out = []
    for r in _rows(db, """
        SELECT id, gig_id, rating, review_text, created_at
        FROM artist_reviews
        WHERE venue_id = :vid AND artist_id = :aid
    """, {"vid": venue_id, "aid": artist_id}):
        stars = int(r["rating"] or 0)
        out.append({
            "kind": "event",
            "source": "review",
            "key": _key("review", r["id"]),
            "gig_id": r["gig_id"],
            "date": _day(r["created_at"]),
            "at": str(r["created_at"] or ""),
            "title": f"You rated them {stars} out of 5",
            "body": _trim(r["review_text"] or "", 400),
        })
    return out


def _bans(db, venue_id, artist_id):
    out = []
    for r in _rows(db, """
        SELECT id, reason, created_at FROM venue_artist_bans
        WHERE venue_id = :vid AND artist_id = :aid
    """, {"vid": venue_id, "aid": artist_id}):
        out.append({
            "kind": "event",
            "source": "ban",
            "key": _key("ban", r["id"]),
            "date": _day(r["created_at"]),
            "at": str(r["created_at"] or ""),
            "title": "You banned them from your venue",
            "body": _trim(r["reason"] or "", 300),
        })
    return out


def _relationship(db, venue_id, artist_id):
    """One line for how this act got onto the list.

    Only `created_at` is stored, so only the event that row's creation really
    WAS can be dated. A later approval or revocation has no timestamp
    anywhere, and inventing one would date a decision wrongly — the
    current status is on the roster row itself, which is where it belongs.
    """
    r = db.execute(text("""
        SELECT id, status, created_at, request_note, decision_note
        FROM preferred_artists WHERE venue_id = :vid AND artist_id = :aid
    """), {"vid": venue_id, "aid": artist_id}).mappings().first()
    if not r:
        return []
    status = (r["status"] or "").lower()
    if status == "pending":
        title = "They asked you for preferred status"
    elif status == "invited":
        title = "You invited them to be a preferred artist"
    else:
        title = "Added to your artist list"
    body = _trim(r["request_note"] or r["decision_note"] or "", 400)
    return [{
        "kind": "event",
        "source": "relationship",
        "key": _key("relationship", r["id"]),
        "date": _day(r["created_at"]),
        "at": str(r["created_at"] or ""),
        "title": title,
        "body": body,
    }]


# ── what the venue has done to the derived half ─────────────────────────
def _attached_notes(db, venue_id, artist_id):
    """The venue's own words on derived lines, keyed by `source_key`.

    Read as its own source so a failure here costs the annotations and not
    the record: an exception escaping would empty the screen, and an empty
    reliability record reads as "nothing happened".
    """
    out = {}
    for r in _rows(db, """
        SELECT n.id, n.source_key, n.body, n.created_at, n.updated_at,
               TRIM(COALESCE(u.first_name, '') || ' ' || COALESCE(u.last_name, ''))
                   AS author_name,
               u.email AS author_email
        FROM venue_artist_notes n
        LEFT JOIN users u ON u.id = n.author_user_id
        WHERE n.venue_id = :vid AND n.artist_id = :aid
          AND COALESCE(n.source_key, '') != ''
        ORDER BY n.id ASC
    """, {"vid": venue_id, "aid": artist_id}):
        out[r["source_key"]] = {
            "note_id": r["id"],
            "note_at": str(r["created_at"] or ""),
            "note_body": r["body"] or "",
            "note_author": (r["author_name"] or r["author_email"] or "").strip(),
            "note_edited": bool(r["updated_at"]),
        }
    return out


def _hidden_keys(db, venue_id, artist_id):
    """Lines this venue has removed from its own copy of the record."""
    return {r["source_key"] for r in _rows(db, """
        SELECT source_key FROM venue_artist_log_hides
        WHERE venue_id = :vid AND artist_id = :aid
    """, {"vid": venue_id, "aid": artist_id})}


_SOURCES = (
    ("notes", _typed_notes),
    ("gig_notes", _gig_notes),
    ("declines", _declines),
    ("offers", _offers),
    ("messages", _messages),
    ("reviews", _reviews),
    ("bans", _bans),
    ("relationship", _relationship),
)


def timeline(db, venue_id, artist_id):
    """Everything this venue has typed about this act, and everything the
    site knows happened between them, newest first.

    Returns `(entries, failed_sources)`. A failed source is REPORTED rather
    than hidden: the screen says a part of the record could not be read,
    because silently showing nine tenths of a reliability record reads as
    "nothing happened".
    """
    entries, failed = [], []

    # Cancellations first: `_bookings` needs to know which nights they
    # already cover, or a cancelled night is listed twice.
    cancelled_ids = set()
    try:
        cx = _cancellations(db, venue_id, artist_id)
        cancelled_ids = {e["gig_id"] for e in cx if e.get("gig_id")}
        entries.extend(cx)
    except Exception as e:  # pragma: no cover - defensive
        logger.warning("venue_artist_log cancellations failed v=%s a=%s: %s",
                       venue_id, artist_id, e)
        failed.append("cancellations")
    try:
        entries.extend(_bookings(db, venue_id, artist_id, cancelled_ids))
    except Exception as e:  # pragma: no cover - defensive
        logger.warning("venue_artist_log bookings failed v=%s a=%s: %s",
                       venue_id, artist_id, e)
        failed.append("bookings")

    for name, fn in _SOURCES:
        try:
            entries.extend(fn(db, venue_id, artist_id))
        except Exception as e:  # pragma: no cover - defensive
            logger.warning("venue_artist_log %s failed v=%s a=%s: %s",
                           name, venue_id, artist_id, e)
            failed.append(name)

    # The venue's own words on a derived line, folded into that line rather
    # than listed beside it. A note whose line is gone (the gig was deleted,
    # the offer row swept) is kept as a free-standing entry instead of being
    # dropped -- the site's sentence may vanish with its row, but the
    # venue typed this and losing it silently is the one outcome a notepad
    # may not have.
    attached = {}
    try:
        attached = _attached_notes(db, venue_id, artist_id)
    except Exception as e:  # pragma: no cover - defensive
        logger.warning("venue_artist_log attached notes failed v=%s a=%s: %s",
                       venue_id, artist_id, e)
        failed.append("notes_on_events")
    if attached:
        for e in entries:
            extra = attached.pop(e.get("key") or "", None)
            if extra:
                e.update(extra)
        for key, orphan in attached.items():
            entries.append({
                "kind": "note", "source": "note",
                "key": _key("note", orphan["note_id"]),
                "note_id": orphan["note_id"],
                "date": _day(orphan.get("note_at")) or None,
                "at": str(orphan.get("note_at") or ""),
                "title": "Your note (the event it was on is gone)",
                "body": orphan["note_body"],
                "author": orphan["note_author"],
                "edited": orphan["note_edited"],
            })

    # Hidden lines are MARKED, never dropped here: the screen offers them
    # back, and a count it cannot see is a count it cannot offer.
    try:
        hidden = _hidden_keys(db, venue_id, artist_id)
    except Exception as e:  # pragma: no cover - defensive
        logger.warning("venue_artist_log hides failed v=%s a=%s: %s",
                       venue_id, artist_id, e)
        failed.append("hidden")
        hidden = set()
    if hidden:
        for e in entries:
            if (e.get("key") or "") in hidden:
                e["hidden"] = True

    # Newest first. A row with no date at all sorts last rather than first:
    # an empty sort key would otherwise put an unreadable row at the top of
    # the record.
    entries.sort(key=lambda e: (e.get("date") or "", e.get("at") or ""),
                 reverse=True)
    return entries[:EVENT_LIMIT + MESSAGE_LIMIT], failed
